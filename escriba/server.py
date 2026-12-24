"""Servidor web local de Escriba (FastAPI + WebSocket).

Sirve la interfaz (escriba/web) y una API JSON. El WebSocket `/ws` reenvía en
tiempo real todos los eventos del bus (`eventos.py`): segmentos de transcripción,
sugerencias del copiloto, resúmenes, avisos, etc.

Los módulos que dependen de audio o de Claude (`sesion`, `brain`, `calendario`,
`cursos`) se importan de forma perezosa dentro de cada endpoint: si no están
disponibles (dependencia faltante, error de importación) se responde 503 con un
mensaje en español en lugar de tumbar el servidor.
"""
from __future__ import annotations

import asyncio
import importlib
import json
import queue
import re
import threading
import webbrowser
from pathlib import Path
from typing import Any, Callable

from fastapi import Body, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import eventos, idiomas, storage
from .config import settings

WEB_DIR = Path(__file__).resolve().parent / "web"
MODOS = ("normal", "dinamica", "entrevista", "clase")
TIPOS = ("reunion", "entrevista", "clase")


# ---------------------------------------------------------------- utilidades
def _modulo(nombre: str):
    """Importa `escriba.<nombre>` de forma perezosa; 503 si no se puede."""
    try:
        return importlib.import_module(f"{__package__}.{nombre}")
    except Exception as e:  # noqa: BLE001 - cualquier fallo de import => 503
        raise HTTPException(
            status_code=503,
            detail=f"El módulo «{nombre}» no está disponible: {type(e).__name__}: {e}",
        ) from e


def _sesion():
    mod = _modulo("sesion")
    s = getattr(mod, "sesion", None)
    if s is None:
        raise HTTPException(503, "El gestor de sesión no está disponible (falta `sesion.sesion`).")
    return s


async def _en_hilo(fn: Callable[..., Any], *args: Any, contexto: str = "la operación", **kwargs: Any) -> Any:
    """Ejecuta una función bloqueante (Claude, audio, disco) en un hilo aparte."""
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"Error en {contexto}: {type(e).__name__}: {e}") from e


def _estado_seguro() -> dict[str, Any]:
    """Estado actual; si `sesion` no está disponible devuelve uno mínimo desde la BD."""
    try:
        from . import sesion as _ses  # noqa: PLC0415
        return _ses.sesion.estado()
    except Exception:  # noqa: BLE001
        return {
            "grabando": False,
            "reunion": storage.reunion_en_curso(),
            "modo": "normal",
            "auto": False,
            "disponible": False,
        }


def _reunion_actual_id(explicito: int | None = None) -> int:
    if explicito:
        return int(explicito)
    est = _estado_seguro()
    reunion = est.get("reunion") if isinstance(est, dict) else None
    if isinstance(reunion, dict) and reunion.get("id"):
        return int(reunion["id"])
    r = storage.reunion_en_curso()
    if r:
        return int(r["id"])
    raise HTTPException(409, "No hay ninguna reunión en curso.")


def _fts_seguro(q: str) -> str:
    """Convierte texto libre en una consulta FTS5 segura (cada palabra entre comillas)."""
    palabras = re.findall(r"\w+", q, flags=re.UNICODE)
    return " ".join(f'"{p}"' for p in palabras)


def _a_json(evento: Any) -> str:
    return json.dumps(evento, ensure_ascii=False, default=str)


# ---------------------------------------------------------------- cuerpos
class IniciarIn(BaseModel):
    titulo: str = Field("", max_length=300)
    tipo: str = "reunion"
    curso_id: int | None = None
    plataforma: str | None = None
    evento_uid: str | None = None


class DetenerIn(BaseModel):
    generar_minuta: bool = True


class ModoIn(BaseModel):
    modo: str


class IdiomaIn(BaseModel):
    idioma: str = Field(..., max_length=20)


class AutoIn(BaseModel):
    activo: bool


class ResolverIn(BaseModel):
    minutos: float = Field(4, gt=0, le=60)
    texto: str = ""


class ResumirIn(BaseModel):
    minutos: float = Field(5, gt=0, le=240)
    reunion_id: int | None = None


class PreguntarIn(BaseModel):
    pregunta: str = Field(..., min_length=1, max_length=4000)
    reunion_id: int | None = None


class TareaIn(BaseModel):
    descripcion: str = Field(..., min_length=1, max_length=1000)
    curso_id: int | None = None
    reunion_id: int | None = None
    responsable: str | None = "yo"
    fecha_limite: str | None = None


class HechaIn(BaseModel):
    hecha: bool = True


class CalificarIn(BaseModel):
    calidad: int = Field(..., ge=0, le=5)


class PrepararIn(BaseModel):
    titulo: str = Field(..., min_length=1, max_length=300)
    descripcion: str = ""
    extra: str = ""
    inicio: str | None = None
    asistentes: list[str] | None = None
    evento_uid: str | None = None


# ---------------------------------------------------------------- app
def crear_app() -> FastAPI:
    app = FastAPI(title="Escriba", docs_url="/api/docs", redoc_url=None)

    # ---------- interfaz
    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    # ---------- sesión
    @app.get("/api/estado")
    async def api_estado() -> Any:
        s = _sesion()
        return await _en_hilo(s.estado, contexto="la lectura del estado")

    @app.post("/api/sesion/iniciar")
    async def api_iniciar(datos: IniciarIn = Body(default_factory=IniciarIn)) -> Any:
        s = _sesion()
        tipo = datos.tipo if datos.tipo in TIPOS else "reunion"
        titulo = datos.titulo.strip() or f"Sesión {storage.ahora()[11:16]}"
        rid = await _en_hilo(
            s.iniciar, titulo, tipo=tipo, plataforma=datos.plataforma,
            curso_id=datos.curso_id, evento_uid=datos.evento_uid, contexto="el inicio de la sesión",
        )
        return {"reunion_id": rid, "estado": await _en_hilo(s.estado)}

    @app.post("/api/sesion/detener")
    async def api_detener(datos: DetenerIn = Body(default_factory=DetenerIn)) -> Any:
        s = _sesion()
        await _en_hilo(s.detener, generar_minuta=datos.generar_minuta, contexto="la detención de la sesión")
        return {"ok": True, "estado": await _en_hilo(s.estado)}

    @app.post("/api/modo")
    async def api_modo(datos: ModoIn) -> Any:
        if datos.modo not in MODOS:
            raise HTTPException(422, f"Modo inválido. Usa uno de: {', '.join(MODOS)}.")
        s = _sesion()

        def _cambiar() -> None:
            s.modo = datos.modo

        await _en_hilo(_cambiar, contexto="el cambio de modo")
        return {"modo": datos.modo}

    @app.get("/api/idiomas")
    async def api_idiomas() -> Any:
        return idiomas.opciones()

    @app.post("/api/idioma")
    async def api_idioma(datos: IdiomaIn) -> Any:
        try:
            codigo = idiomas.normalizar(datos.idioma)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        s = _sesion()

        def _cambiar() -> None:
            s.idioma = codigo

        await _en_hilo(_cambiar, contexto="el cambio de idioma")
        return {"idioma": codigo}

    @app.post("/api/auto")
    async def api_auto(datos: AutoIn) -> Any:
        s = _sesion()
        nombre = "activar_auto" if datos.activo else "desactivar_auto"
        fn = getattr(s, nombre, None)
        if fn is None:
            raise HTTPException(501, f"La sesión no soporta «{nombre}» todavía.")
        await _en_hilo(fn, contexto="el cambio de auto-detección")
        return {"auto": datos.activo}

    @app.post("/api/copiloto/ahora")
    async def api_copiloto_ahora() -> Any:
        s = _sesion()
        fn = getattr(s, "forzar_copiloto", None) or getattr(s, "copiloto_forzar", None)
        if fn is None:
            copiloto = getattr(s, "copiloto", None) or getattr(s, "_copiloto", None)
            fn = getattr(copiloto, "forzar", None) if copiloto is not None else None
        if fn is None:
            raise HTTPException(409, "El copiloto no está activo: inicia una sesión primero.")
        ok = await _en_hilo(fn, contexto="la petición al copiloto")
        if ok is False:
            raise HTTPException(409, "El copiloto no está activo: inicia una sesión primero.")
        return {"ok": True}

    # ---------- Claude (bloqueante → hilo)
    @app.post("/api/resumir")
    async def api_resumir(datos: ResumirIn = Body(default_factory=ResumirIn)) -> Any:
        brain = _modulo("brain")
        rid = _reunion_actual_id(datos.reunion_id)
        md = await _en_hilo(brain.resumir_ultimos, rid, datos.minutos, contexto="el resumen")
        return {"reunion_id": rid, "minutos": datos.minutos, "markdown": md}

    @app.post("/api/resolver")
    async def api_resolver(datos: ResolverIn = Body(default_factory=ResolverIn)) -> Any:
        brain = _modulo("brain")
        try:
            rid = _reunion_actual_id()
        except HTTPException:
            rid = None
        if rid is None and not datos.texto.strip():
            raise HTTPException(409, "No hay reunión en curso: escribe el problema en la caja de preguntas.")
        md = await _en_hilo(brain.resolver_problema, rid, datos.minutos, datos.texto, contexto="resolver el problema")
        return {"reunion_id": rid, "markdown": md}

    @app.post("/api/preguntar")
    async def api_preguntar(datos: PreguntarIn) -> Any:
        brain = _modulo("brain")
        rid = datos.reunion_id
        if rid is None:
            try:
                rid = _reunion_actual_id()
            except HTTPException:
                rid = None
        md = await _en_hilo(brain.preguntar, datos.pregunta, reunion_id=rid, contexto="la pregunta")
        return {"pregunta": datos.pregunta, "reunion_id": rid, "markdown": md}

    @app.get("/api/plan")
    async def api_plan() -> Any:
        brain = _modulo("brain")
        md = await _en_hilo(brain.plan_de_estudio, contexto="el plan de estudio")
        return {"markdown": md}

    @app.post("/api/preparar")
    async def api_preparar(datos: PrepararIn) -> Any:
        brain = _modulo("brain")
        md = await _en_hilo(
            brain.preparar_evento, datos.titulo, descripcion=datos.descripcion, inicio=datos.inicio,
            asistentes=datos.asistentes, evento_uid=datos.evento_uid, extra=datos.extra,
            contexto="la preparación",
        )
        return {"titulo": datos.titulo, "markdown": md}

    # ---------- historial
    @app.get("/api/reuniones")
    async def api_reuniones(limite: int = Query(100, ge=1, le=1000), tipo: str | None = None,
                            curso_id: int | None = None) -> Any:
        return await _en_hilo(storage.listar_reuniones, limite=limite, tipo=tipo, curso_id=curso_id)

    @app.get("/api/reuniones/{reunion_id}")
    async def api_reunion(reunion_id: int) -> Any:
        def _cargar() -> dict[str, Any] | None:
            r = storage.obtener_reunion(reunion_id)
            if not r:
                return None
            minuta = None
            if r.get("minuta_json"):
                try:
                    minuta = json.loads(r["minuta_json"])
                except (TypeError, ValueError):
                    minuta = None
            r["minuta"] = minuta
            r["segmentos"] = storage.segmentos(reunion_id)
            r["copiloto"] = storage.ultimo_copiloto(reunion_id)
            r["copiloto_historial"] = storage.historial_copiloto(reunion_id)
            return r

        r = await _en_hilo(_cargar, contexto="la lectura de la reunión")
        if r is None:
            raise HTTPException(404, "No encontré esa reunión.")
        return r

    @app.get("/api/buscar")
    async def api_buscar(q: str = Query("", max_length=300)) -> Any:
        consulta = _fts_seguro(q)
        if not consulta:
            return []
        return await _en_hilo(storage.buscar, consulta, contexto="la búsqueda")

    # ---------- clases
    @app.get("/api/tareas")
    async def api_tareas(estado: str | None = "pendiente", curso_id: int | None = None) -> Any:
        est = None if estado in (None, "", "todas") else estado
        return await _en_hilo(storage.listar_tareas, estado=est, curso_id=curso_id)

    @app.post("/api/tareas")
    async def api_tarea_nueva(datos: TareaIn) -> Any:
        tid = await _en_hilo(
            storage.agregar_tarea, datos.descripcion.strip(), curso_id=datos.curso_id,
            reunion_id=datos.reunion_id, responsable=datos.responsable,
            fecha_limite=datos.fecha_limite or None,
        )
        return {"id": tid}

    @app.post("/api/tareas/{tarea_id}/hecha")
    async def api_tarea_hecha(tarea_id: int, datos: HechaIn = Body(default_factory=HechaIn)) -> Any:
        estado = "hecha" if datos.hecha else "pendiente"
        await _en_hilo(storage.marcar_tarea, tarea_id, estado)
        return {"id": tarea_id, "estado": estado}

    @app.get("/api/tarjetas/hoy")
    async def api_tarjetas_hoy(curso_id: int | None = None, limite: int = Query(50, ge=1, le=500)) -> Any:
        return await _en_hilo(storage.tarjetas_para_hoy, curso_id=curso_id, limite=limite)

    @app.post("/api/tarjetas/{tarjeta_id}/calificar")
    async def api_calificar(tarjeta_id: int, datos: CalificarIn) -> Any:
        await _en_hilo(storage.calificar_tarjeta, tarjeta_id, datos.calidad)
        return {"id": tarjeta_id, "calidad": datos.calidad}

    @app.get("/api/cursos")
    async def api_cursos() -> Any:
        return await _en_hilo(storage.listar_cursos)

    # ---------- preparación / calendario
    @app.get("/api/preparaciones")
    async def api_preparaciones(limite: int = Query(30, ge=1, le=500)) -> Any:
        return await _en_hilo(storage.listar_preparaciones, limite)

    @app.get("/api/calendario/proximos")
    async def api_proximos(horas: int = Query(48, ge=1, le=24 * 31)) -> Any:
        cal = _modulo("calendario")
        eventos_cal = await _en_hilo(cal.proximos, horas=horas, contexto="la lectura del calendario")
        return jsonable_encoder(eventos_cal or [])

    # ---------- tiempo real
    @app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        await websocket.accept()
        q = eventos.suscribir()
        try:
            estado = await asyncio.to_thread(_estado_seguro)
            await websocket.send_text(_a_json({"tipo": "estado", "datos": estado}))

            async def _leer() -> None:
                # Mantiene viva la conexión y detecta el cierre del cliente.
                while True:
                    msg = await websocket.receive_text()
                    if msg == "ping":
                        await websocket.send_text(_a_json({"tipo": "pong", "datos": None}))

            async def _reenviar() -> None:
                while True:
                    try:
                        ev = await asyncio.to_thread(q.get, True, 1.0)
                    except queue.Empty:
                        continue
                    await websocket.send_text(_a_json(ev))

            tareas = [asyncio.create_task(_leer()), asyncio.create_task(_reenviar())]
            _hechas, pendientes = await asyncio.wait(tareas, return_when=asyncio.FIRST_COMPLETED)
            for t in pendientes:
                t.cancel()
            for t in tareas:
                try:
                    await t
                except (asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
                    pass
                except Exception:  # noqa: BLE001
                    pass
        except WebSocketDisconnect:
            pass
        finally:
            eventos.desuscribir(q)
            try:
                await websocket.close()
            except Exception:  # noqa: BLE001
                pass

    return app


def url_base() -> str:
    host = "127.0.0.1" if settings.host in ("0.0.0.0", "::", "") else settings.host
    return f"http://{host}:{settings.puerto}"


def servir(abrir_navegador: bool = False) -> None:
    """Arranca uvicorn en settings.host:settings.puerto (bloquea)."""
    import uvicorn  # noqa: PLC0415

    if abrir_navegador:
        threading.Timer(1.5, lambda: webbrowser.open(url_base())).start()
    uvicorn.run(crear_app(), host=settings.host, port=settings.puerto, log_level="warning")


if __name__ == "__main__":
    servir(abrir_navegador=True)
