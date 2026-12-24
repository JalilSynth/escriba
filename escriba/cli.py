"""Línea de comandos de Escriba: `python -m escriba <comando>`.

Comandos:
  iniciar      (por defecto) panel web + auto-detección de reuniones + preparación automática
  grabar       sesión manual en la consola (Ctrl+C para terminar y generar la minuta)
  prep         prepara una reunión/entrevista con Claude
  clases       plan de estudio (cursos, tareas, repaso)
  buscar       busca en todas las transcripciones
  preguntar    pregúntale a Escriba (usa reunión actual + historial + perfil)
  importar     transcribe una grabación (wav/mp3/m4a/mp4) y genera su minuta
  proximos     muestra los próximos eventos del calendario
  dispositivos lista los dispositivos de audio
  diagnostico  revisa que todo esté listo
  overlay      abre la ventana compacta siempre encima (requiere `iniciar` corriendo)

Los módulos pesados se importan dentro de cada comando para que `--help` sea instantáneo.
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import __version__

OK, MAL, OPC = "✔", "✘", "·"
TIPOS = ["reunion", "entrevista", "clase"]


# ---------------------------------------------------------------- utilidades
def _utf8_consola() -> None:
    """En Windows la consola puede no ser UTF-8: evita errores con ✔/✘ y acentos."""
    for flujo in (sys.stdout, sys.stderr):
        try:
            flujo.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def _rutas_cuda() -> None:
    """Windows: hace visibles las DLL de CUDA instaladas con pip (nvidia-cublas-cu12, nvidia-cudnn-cu12)."""
    if sys.platform != "win32":
        return
    import site

    bases = [Path(p) for p in site.getsitepackages()] + [Path(sys.prefix) / "Lib" / "site-packages"]
    for base in bases:
        for sub in ("cublas", "cudnn"):
            carpeta = base / "nvidia" / sub / "bin"
            if carpeta.is_dir() and str(carpeta) not in os.environ.get("PATH", ""):
                os.environ["PATH"] = str(carpeta) + os.pathsep + os.environ.get("PATH", "")
                try:
                    os.add_dll_directory(str(carpeta))  # type: ignore[attr-defined]
                except Exception:
                    pass


def _url_panel(compacto: bool = False) -> str:
    from .config import settings

    host = "127.0.0.1" if settings.host in ("0.0.0.0", "::", "") else settings.host
    return f"http://{host}:{settings.puerto}/" + ("?compacto=1" if compacto else "")


def _id_reunion_actual() -> int | None:
    """Id de la reunión que se está grabando (según la sesión o la BD)."""
    try:
        from .sesion import sesion

        est = sesion.estado() or {}
        if est.get("grabando") and est.get("reunion"):
            return int(est["reunion"]["id"])
    except Exception:
        pass
    try:
        from . import storage

        r = storage.reunion_en_curso()
        return int(r["id"]) if r else None
    except Exception:
        return None


def _detener_sesion(generar_minuta: bool = True, imprimir: bool = True) -> None:
    """Detiene la sesión activa (si la hay) y espera a que termine la transcripción pendiente
    y la minuta, para que no se pierdan al cerrar el proceso."""
    try:
        from .sesion import sesion
    except Exception:
        return
    rid = _id_reunion_actual()
    try:
        grabando = bool((sesion.estado() or {}).get("grabando"))
    except Exception:
        grabando = False
    if grabando:
        print("\nDeteniendo la grabación…")
        if generar_minuta:
            print("Terminando la transcripción y generando la minuta con Claude (Ctrl+C otra vez para omitirla)…")
        try:
            sesion.detener(generar_minuta=generar_minuta)
        except Exception as e:
            print(f"{MAL} Error al detener la sesión: {e}")
            return
    try:
        esperar = getattr(sesion, "esperar_cierres", None)
        if esperar:
            esperar()
    except KeyboardInterrupt:
        print("Minuta omitida. Puedes generarla después desde el Historial.")
        return
    if grabando and generar_minuta and rid is not None:
        try:
            from . import storage

            md = (storage.obtener_reunion(rid) or {}).get("resumen_md")
            if md:
                if imprimir:
                    print("\n" + md)
                print(f"\n{OK} Minuta guardada (reunión #{rid}).")
        except Exception:
            pass


def _imprimir_segmentos_hasta_ctrl_c() -> None:
    """Muestra en consola la transcripción y alertas del copiloto hasta Ctrl+C."""
    from . import eventos

    q = eventos.suscribir()
    try:
        while True:
            try:
                ev = q.get(timeout=0.5)
            except Exception:
                continue
            tipo, d = ev.get("tipo"), ev.get("datos") or {}
            if tipo == "segmento":
                quien = "Yo   " if d.get("hablante") == "yo" else "Ellos"
                m, s = divmod(int(d.get("t_inicio", 0)), 60)
                print(f"[{m:02d}:{s:02d}] {quien}: {d.get('texto', '')}")
            elif tipo == "copiloto":
                if d.get("alerta"):
                    print(f"  >> ALERTA: {d['alerta']}")
                for sug in (d.get("sugerencias_participacion") or [])[:2]:
                    print(f"  >> Sugerencia: {sug.get('texto', '')}")
            elif tipo == "aviso":
                print(f"  [{d.get('nivel', 'info')}] {d.get('texto', '')}")
    finally:
        eventos.desuscribir(q)


def _api_abierta(ruta: str, cuerpo: dict | None = None, espera: float = 3) -> dict | None:
    """Llama a la API del Escriba que ya esté abierto en el puerto; None si no responde."""
    import json
    import urllib.request

    datos = None if cuerpo is None else json.dumps(cuerpo).encode()
    pet = urllib.request.Request(_url_panel().rstrip("/") + ruta, data=datos,
                                 headers={"Content-Type": "application/json"})
    abridor = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with abridor.open(pet, timeout=espera) as r:
            res = json.loads(r.read())
        return res if isinstance(res, dict) else None
    except (OSError, ValueError):
        return None


def _pid_en_puerto(netstat: str, puerto: int) -> int | None:
    """PID que escucha en `puerto` según `netstat -ano` (no depende del idioma de Windows)."""
    for linea in netstat.splitlines():
        c = linea.split()
        if len(c) >= 5 and c[0] == "TCP" and c[1].endswith(f":{puerto}") and c[2].endswith(":0"):
            return int(c[-1])
    return None


def _cerrar_escriba_abierto() -> bool:
    """Si ya hay un Escriba abierto, ofrece cerrarlo. Devuelve True si se puede arrancar.

    Sin esto, el nuevo no puede usar el puerto y el navegador muestra el panel del anterior, que
    puede tener una versión vieja del código.
    """
    import subprocess

    from .config import settings

    estado = _api_abierta("/api/estado")
    if estado is None or "grabando" not in estado:
        return True
    grabando = bool(estado.get("grabando"))
    print(f"{OPC} Ya hay un Escriba abierto" + (" y está GRABANDO una reunión." if grabando else "."))
    if sys.platform != "win32":
        print("Ciérralo antes de abrir otro.")
        return False
    pregunta = "¿Detener la grabación, guardar y abrir el nuevo?" if grabando else "¿Cerrarlo y abrir el nuevo?"
    try:
        if input(f"{pregunta} [s/N] ").strip().lower() not in ("s", "si", "sí", "y"):
            print("Se queda abierto el anterior.")
            return False
    except EOFError:
        return False
    if grabando:
        rid = (estado.get("reunion") or {}).get("id")
        _api_abierta("/api/sesion/detener", {"generar_minuta": True}, espera=30)
        print("Guardando la reunión y su minuta (hasta 3 min)…")
        limite = time.monotonic() + 180
        while rid and time.monotonic() < limite:
            if (_api_abierta(f"/api/reuniones/{rid}") or {}).get("resumen_md"):
                break
            time.sleep(3)
        else:
            print(f"{MAL} La minuta no terminó a tiempo; la transcripción sí quedó guardada.")
    salida = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, errors="replace").stdout
    pid = _pid_en_puerto(salida, settings.puerto)
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
    for _ in range(20):
        if _api_abierta("/api/estado", espera=1) is None:
            print(f"{OK} Escriba anterior cerrado.")
            return True
        time.sleep(0.5)
    print(f"{MAL} No pude cerrarlo. Cierra su ventana negra (o reinicia la PC) y vuelve a abrir Escriba.")
    return False


AYUDA_IDIOMA = "auto o código (es, en, de, pt…); por defecto, el último que elegiste"


def _idioma(valor: str) -> str:
    from . import idiomas

    try:
        return idiomas.normalizar(valor)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e


# ---------------------------------------------------------------- comandos
def cmd_iniciar(args: argparse.Namespace) -> int:
    if not _cerrar_escriba_abierto():
        return 1

    from . import calendario, cursos, storage
    from .config import settings

    storage.init_db()
    try:
        n = cursos.sincronizar()
        if n:
            print(f"{OK} {n} curso(s) cargados de {settings.cursos_path.name}")
    except Exception as e:
        print(f"{MAL} No se pudo leer cursos.yaml: {e}")

    from .sesion import sesion

    if settings.auto_detectar and not args.sin_auto:
        try:
            sesion.activar_auto()
            print(f"{OK} Auto-detección de reuniones activa (Teams / Meet / Zoom)")
        except Exception as e:
            print(f"{MAL} No se pudo activar la auto-detección: {e}")

    programador = None
    if settings.calendarios_ics:
        programador = calendario.ProgramadorPreparacion()
        programador.start()
        print(f"{OK} Preparación automática: {settings.preparar_minutos_antes} min antes de cada evento")

    url = _url_panel()
    print(f"\nEscriba {__version__} — panel: {url}")
    print("Recuerda: avisa a los participantes que estás transcribiendo la reunión.\n")
    if not args.no_navegador:
        import webbrowser

        threading.Timer(1.5, lambda: webbrowser.open(url)).start()

    from .server import servir

    try:
        servir(abrir_navegador=False)
    except KeyboardInterrupt:
        pass
    finally:
        if programador:
            programador.detener()
        try:
            sesion.desactivar_auto()  # que no arranque otra sesión mientras cerramos
        except Exception:
            pass
        _detener_sesion(generar_minuta=True, imprimir=False)
        print("Hasta luego.")
    return 0


def cmd_grabar(args: argparse.Namespace) -> int:
    from . import cursos, storage

    storage.init_db()
    tipo, curso_id = args.tipo, None
    try:
        tipo_auto, curso_auto = cursos.clasificar(args.titulo)
        if tipo is None:
            tipo = tipo_auto
        if tipo == "clase":
            curso_id = curso_auto
    except Exception:
        pass
    tipo = tipo or "reunion"

    from .sesion import sesion

    if args.idioma:
        sesion.idioma = args.idioma
    rid = sesion.iniciar(args.titulo, tipo=tipo, plataforma=args.plataforma, curso_id=curso_id)
    if args.modo:
        try:
            sesion.modo = args.modo
        except Exception:
            pass
    print(f"{OK} Grabando «{args.titulo}» ({tipo}) — reunión #{rid}. Ctrl+C para terminar.")
    print("Recuerda avisar a los participantes que estás transcribiendo.\n")
    try:
        _imprimir_segmentos_hasta_ctrl_c()
    except KeyboardInterrupt:
        pass
    finally:
        _detener_sesion(generar_minuta=not args.sin_minuta)
    return 0


def cmd_prep(args: argparse.Namespace) -> int:
    from . import brain, calendario, cursos

    titulo, descripcion, inicio, asistentes, uid = args.titulo, args.descripcion or "", None, None, None
    # Si coincide con un evento del calendario (próximos 7 días), usar sus datos.
    try:
        from .cursos import normalizar

        buscado = normalizar(titulo)
        for ev in calendario.proximos(horas=24 * 7):
            if buscado and buscado in normalizar(ev["titulo"]):
                titulo, inicio, asistentes, uid = ev["titulo"], ev["inicio"], ev["asistentes"], ev["uid"]
                descripcion = descripcion or ev.get("descripcion") or ""
                print(f"(Usando el evento del calendario «{titulo}» del {inicio[:16].replace('T', ' ')})")
                break
    except Exception:
        pass
    extra = args.extra or ""
    try:
        tipo, _ = cursos.clasificar(titulo, inicio)
        extra = (f"Tipo de evento detectado: {tipo}. " + extra).strip()
    except Exception:
        pass
    print("Preparando con Claude…\n")
    md = brain.preparar_evento(titulo, descripcion=descripcion, inicio=inicio, asistentes=asistentes,
                               evento_uid=uid, extra=extra)
    print(md)
    return 0


def cmd_clases(args: argparse.Namespace) -> int:
    from . import brain, cursos

    try:
        cursos.sincronizar()
    except Exception:
        pass
    print(brain.plan_de_estudio())
    return 0


def cmd_buscar(args: argparse.Namespace) -> int:
    from . import storage

    texto = " ".join(args.texto)
    try:
        res = storage.buscar(texto, limite=args.limite)
    except sqlite3.OperationalError:
        # La sintaxis FTS5 falla con algunos signos: buscar como frase literal.
        res = storage.buscar('"' + texto.replace('"', " ") + '"', limite=args.limite)
    if not res:
        print("Sin resultados.")
        return 1
    for r in res:
        quien = "Yo" if r.get("hablante") == "yo" else "Ellos"
        fecha = (r.get("reunion_inicio") or "")[:16].replace("T", " ")
        print(f"[{fecha}] #{r['reunion_id']} {r.get('titulo', '')} — {quien}: {r['texto']}")
    return 0


def cmd_preguntar(args: argparse.Namespace) -> int:
    from . import brain

    print(brain.preguntar(" ".join(args.texto), reunion_id=args.reunion))
    return 0


def cmd_importar(args: argparse.Namespace) -> int:
    from . import cursos, storage

    ruta = Path(args.archivo)
    if not ruta.exists():
        print(f"{MAL} No existe el archivo: {ruta}")
        return 1
    storage.init_db()
    titulo = args.titulo or ruta.stem
    tipo = args.tipo
    if tipo is None:
        try:
            tipo, _ = cursos.clasificar(titulo)
        except Exception:
            tipo = "reunion"
    from .transcribe import transcribir_archivo

    print(f"Transcribiendo {ruta.name} localmente (puede tardar)…")
    rid = transcribir_archivo(str(ruta), titulo=titulo, tipo=tipo, idioma=args.idioma)
    print(f"{OK} Transcripción guardada como reunión #{rid}.")
    if not args.sin_minuta:
        print("Generando la minuta con Claude…")
        from . import brain

        print("\n" + (brain.minuta_final(rid) or ""))
    return 0


def cmd_proximos(args: argparse.Namespace) -> int:
    from . import calendario
    from .config import settings

    if not settings.calendarios_ics:
        print("No hay calendarios configurados (calendarios_ics en config.yaml).")
        return 1
    evs = calendario.proximos(horas=args.horas)
    if not evs:
        print("Sin eventos próximos.")
    for ev in evs:
        plat = f" [{ev['plataforma']}]" if ev.get("plataforma") else ""
        print(f"{ev['inicio'][:16].replace('T', ' ')} – {ev['fin'][11:16]}  {ev['titulo']}{plat}")
    return 0


def _nombre_disp(d: dict[str, Any]) -> str:
    return str(d.get("nombre") or d.get("name") or d.get("dispositivo") or d)


def _es_loopback(d: dict[str, Any]) -> bool:
    tipo = str(d.get("tipo") or d.get("type") or "").lower()
    return bool(d.get("loopback") or d.get("isLoopbackDevice")) or "loopback" in tipo \
        or "sistema" in tipo or "[loopback]" in _nombre_disp(d).lower()


def _es_microfono(d: dict[str, Any]) -> bool:
    if _es_loopback(d):
        return False
    tipo = str(d.get("tipo") or d.get("type") or "").lower()
    if any(k in tipo for k in ("micro", "entrada", "input", "mic")):
        return True
    canales = d.get("max_input_channels") or d.get("canales_entrada") or d.get("canales") or 0
    try:
        return int(canales) > 0 and not tipo
    except (TypeError, ValueError):
        return False


def _dispositivos() -> dict[str, Any]:
    """Normaliza la salida de audio.capture.listar_dispositivos() (dict por categorías o lista)."""
    from .audio.capture import listar_dispositivos

    crudo = listar_dispositivos() or {}
    if isinstance(crudo, dict):
        return {
            "loopback": list(crudo.get("loopback") or []),
            "microfonos": list(crudo.get("microfonos") or []),
            "loopback_predeterminado": crudo.get("loopback_predeterminado"),
            "microfono_predeterminado": crudo.get("microfono_predeterminado"),
            "errores": list(crudo.get("errores") or []),
        }
    lista = [d for d in crudo if isinstance(d, dict)]
    return {"loopback": [d for d in lista if _es_loopback(d)],
            "microfonos": [d for d in lista if _es_microfono(d)],
            "loopback_predeterminado": None, "microfono_predeterminado": None, "errores": []}


def cmd_dispositivos(args: argparse.Namespace) -> int:
    disp = _dispositivos()

    def _detalle(d: dict[str, Any]) -> str:
        resto = ", ".join(f"{k}={v}" for k, v in d.items() if k not in ("nombre", "name"))
        return f"  - {_nombre_disp(d)}" + (f"  ({resto})" if resto else "")

    print(f"Audio del sistema (loopback) — predeterminado: {disp['loopback_predeterminado'] or 'ninguno'}")
    for d in disp["loopback"]:
        print(_detalle(d))
    print(f"\nMicrófonos — predeterminado: {disp['microfono_predeterminado'] or 'ninguno'}")
    for d in disp["microfonos"]:
        print(_detalle(d))
    for err in disp["errores"]:
        print(f"{MAL} {err}")
    return 0 if (disp["loopback"] or disp["microfonos"]) else 1


def cmd_overlay(args: argparse.Namespace) -> int:
    url = _url_panel()
    try:
        import requests

        requests.get(url + "api/estado", timeout=2)
    except Exception:
        print(f"{MAL} Escriba no parece estar corriendo en {url}. Abre primero iniciar.bat "
              "(o `python -m escriba iniciar`) y luego el overlay.")
        return 1
    try:
        from .overlay import abrir_overlay
    except ModuleNotFoundError as e:
        print(f"{MAL} Falta un módulo para el overlay ({e.name}). Instala pywebview: pip install pywebview")
        print(f"   Mientras tanto abre en el navegador: {_url_panel(compacto=True)}")
        return 1
    return 0 if abrir_overlay() is not False else 1


# ---------------------------------------------------------------- diagnóstico
def _directorio_ant() -> Path:
    if os.environ.get("ANTHROPIC_CONFIG_DIR"):
        return Path(os.environ["ANTHROPIC_CONFIG_DIR"])
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "Anthropic"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "anthropic"


def cmd_diagnostico(args: argparse.Namespace) -> int:
    criticos = 0

    def linea(ok: bool, texto: str, opcional: bool = False, ayuda: str = "") -> None:
        nonlocal criticos
        simbolo = OK if ok else MAL
        if not ok and not opcional:
            criticos += 1
        print(f" {simbolo} {texto}" + (" (opcional)" if opcional and not ok else ""))
        if ayuda and not ok:
            print(f"     → {ayuda}")

    print(f"Escriba {__version__} — diagnóstico\n")
    es_win = sys.platform == "win32"

    # Python
    v = sys.version_info
    linea(v >= (3, 10), f"Python {platform.python_version()} ({sys.executable})",
          ayuda="Instala Python 3.11 o 3.12 de python.org")
    if v >= (3, 13):
        print(f"     {OPC} Recomendado 3.11/3.12: algunos paquetes de audio tardan en tener ruedas para 3.13+")
    if not es_win:
        print(f"     {OPC} Sistema {platform.system()}: la captura de audio y la detección están pensadas para Windows")

    # Paquetes
    paquetes: list[tuple[str, str, bool, bool]] = [  # (módulo, pip, opcional, solo_windows)
        ("yaml", "pyyaml", False, False), ("requests", "requests", False, False),
        ("numpy", "numpy", False, False), ("scipy", "scipy", False, False),
        ("sounddevice", "sounddevice", False, False), ("faster_whisper", "faster-whisper", False, False),
        ("anthropic", "anthropic", False, False), ("pydantic", "pydantic", False, False),
        ("fastapi", "fastapi", False, False), ("uvicorn", "uvicorn[standard]", False, False),
        ("icalendar", "icalendar", False, False), ("recurring_ical_events", "recurring-ical-events", False, False),
        ("tzlocal", "tzlocal", False, False),
        ("pyaudiowpatch", "PyAudioWPatch", False, True), ("win32gui", "pywin32", False, True),
        ("pycaw", "pycaw", True, True), ("webview", "pywebview", True, False),
    ]
    import importlib

    faltan = []
    for mod, pip, opcional, solo_win in paquetes:
        if solo_win and not es_win:
            continue
        try:
            m = importlib.import_module(mod)
            ver = getattr(m, "__version__", "")
            linea(True, f"{pip} {ver}".strip())
        except Exception as e:
            if not opcional:
                faltan.append(pip)
            linea(False, f"{pip}: {type(e).__name__}: {str(e)[:120]}", opcional=opcional,
                  ayuda=f"pip install {pip}" + ("  (solo para la ventana compacta)" if mod == "webview" else ""))
    if faltan:
        print("     → Instala todo con: pip install -r requirements.txt")

    # ffmpeg
    ff = shutil.which("ffmpeg")
    linea(bool(ff), f"ffmpeg en PATH{': ' + ff if ff else ''}", opcional=True,
          ayuda="Solo hace falta para importar algunos formatos raros. winget install Gyan.FFmpeg")

    # CUDA
    try:
        import ctranslate2

        n = ctranslate2.get_cuda_device_count() if hasattr(ctranslate2, "get_cuda_device_count") else 0
        linea(n > 0, f"GPU CUDA: {n} dispositivo(s)" if n else "GPU CUDA no disponible: se usará CPU (int8)",
              opcional=True,
              ayuda="Con NVIDIA: pip install nvidia-cublas-cu12 nvidia-cudnn-cu12 (ver README). "
                    "En CPU usa whisper_modelo: small o base.")
    except Exception as e:
        linea(False, f"ctranslate2 (motor de faster-whisper): {e}", ayuda="pip install faster-whisper")

    # Credenciales de Claude
    try:
        from .config import ROOT  # carga .env
    except Exception:
        ROOT = Path.cwd()
    clave = os.environ.get("ANTHROPIC_API_KEY")
    token = os.environ.get("ANTHROPIC_AUTH_TOKEN")
    dir_ant = _directorio_ant()
    perfiles = list((dir_ant / "credentials").glob("*.json")) if (dir_ant / "credentials").is_dir() else []
    if clave is not None and not clave.strip():
        linea(False, "ANTHROPIC_API_KEY está definida pero vacía (tapa el inicio de sesión de `ant`)",
              ayuda="Bórrala del .env o de las variables de entorno")
    elif clave:
        linea(True, f"Credenciales de Claude: ANTHROPIC_API_KEY (…{clave.strip()[-4:]})")
    elif token:
        linea(True, "Credenciales de Claude: ANTHROPIC_AUTH_TOKEN")
    elif perfiles:
        linea(True, f"Credenciales de Claude: perfil de `ant auth login` en {dir_ant}")
    elif shutil.which("claude") and str(getattr(__import__("escriba.config", fromlist=["settings"]).settings, "backend_claude", "auto")).lower() != "api":
        print(f"     {OPC} Sin API key: se usará tu plan de Claude vía Claude Code (ver abajo)")
    else:
        linea(False, "Sin credenciales de Claude",
              ayuda="Ejecuta `ant auth login` (cuenta de Claude Console) o pon ANTHROPIC_API_KEY en .env")
    if shutil.which("ant"):
        print(f"     {OPC} CLI `ant` encontrado (puedes revisar con `ant auth status`)")
    try:
        from . import brain as _brain
        if _brain.usa_claude_code():
            linea(True, f"Backend de Claude: tu plan vía Claude Code ({shutil.which('claude')}). "
                        "Si falla, abre `claude` en una terminal y usa /login")
        else:
            linea(True, "Backend de Claude: API (pago por uso)")
    except Exception as e:  # noqa: BLE001
        linea(False, f"No se pudo determinar el backend de Claude: {e}")

    # Configuración
    from . import idiomas
    from .config import settings

    linea((ROOT / "config.yaml").exists(), "config.yaml", opcional=True,
          ayuda="copy config.example.yaml config.yaml (se usan valores por defecto)")
    print(f"     {OPC} Whisper: {settings.whisper_modelo} ({settings.whisper_dispositivo}), idioma: "
          f"{idiomas.preferido()} | Claude: {settings.modelo_claude} / en vivo: {settings.modelo_rapido}")

    # Audio
    try:
        disp = _dispositivos()
        loop = disp["loopback_predeterminado"] or (_nombre_disp(disp["loopback"][0]) if disp["loopback"] else None)
        mic = disp["microfono_predeterminado"] or (_nombre_disp(disp["microfonos"][0]) if disp["microfonos"] else None)
        linea(bool(loop), f"Audio del sistema (loopback): {loop or 'no encontrado'}",
              ayuda="Verifica tu salida de audio predeterminada en Windows; requiere PyAudioWPatch")
        linea(bool(mic), f"Micrófono: {mic or 'no encontrado'}",
              ayuda="Conecta/habilita un micrófono y da permiso en Configuración > Privacidad > Micrófono")
        for err in disp["errores"]:
            print(f"     {OPC} {err[:160]}")
    except Exception as e:
        linea(False, f"Dispositivos de audio: {type(e).__name__}: {str(e)[:150]}",
              ayuda="Ejecuta `python -m escriba dispositivos` para más detalle")

    # Calendarios
    if not settings.calendarios_ics:
        linea(False, "Calendarios: ninguno configurado", opcional=True,
              ayuda="Agrega tus URL iCal secretas en calendarios_ics de config.yaml (ver README)")
    else:
        try:
            from . import calendario

            for r in calendario.probar_calendarios():
                if r["ok"]:
                    linea(True, f"Calendario {r['url']}: {r['eventos']} evento(s) en 7 días")
                else:
                    linea(False, f"Calendario {r['url']}: {r['error']}",
                          ayuda="Revisa que la URL secreta esté completa y vigente")
        except Exception as e:
            linea(False, f"Calendarios: {e}")

    # Perfil
    linea(settings.perfil_path.exists(), f"Perfil: {settings.perfil_path}",
          ayuda="copy perfil\\perfil.example.md perfil\\perfil.md y llénalo (mejora mucho las sugerencias)")
    linea(settings.cursos_path.exists(), f"Cursos: {settings.cursos_path}", opcional=True,
          ayuda="copy perfil\\cursos.example.yaml perfil\\cursos.yaml")

    print()
    if criticos:
        print(f"{MAL} {criticos} problema(s) por resolver.")
        return 1
    print(f"{OK} Todo listo. Ejecuta iniciar.bat (o `python -m escriba`).")
    return 0


# ---------------------------------------------------------------- parser
def construir_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="escriba",
        description="Escriba: copiloto local de reuniones (Teams / Google Meet) y clases.",
        epilog="Sin comando se ejecuta `iniciar`. Ejemplo: python -m escriba grabar --titulo \"Entrevista Acme\"",
    )
    p.add_argument("--version", action="version", version=f"escriba {__version__}")
    sub = p.add_subparsers(dest="comando", metavar="<comando>")

    s = sub.add_parser("iniciar", help="panel web + auto-detección + preparación automática (por defecto)")
    s.add_argument("--no-navegador", action="store_true", help="no abrir el navegador")
    s.add_argument("--sin-auto", action="store_true", help="no detectar reuniones automáticamente")
    s.set_defaults(func=cmd_iniciar)

    s = sub.add_parser("grabar", help="sesión manual en consola (Ctrl+C para terminar)")
    s.add_argument("--titulo", "-t", required=True, help="título de la reunión")
    s.add_argument("--tipo", choices=TIPOS, default=None, help="por defecto se deduce del título")
    s.add_argument("--modo", choices=["normal", "dinamica", "entrevista", "clase"], default=None,
                   help="modo del copiloto (dinamica = sugerencias constantes)")
    s.add_argument("--idioma", type=_idioma, default=None, help=AYUDA_IDIOMA)
    s.add_argument("--plataforma", choices=["teams", "meet", "zoom", "otro"], default=None)
    s.add_argument("--sin-minuta", action="store_true", help="no generar la minuta al terminar")
    s.set_defaults(func=cmd_grabar)

    s = sub.add_parser("prep", help="prepara una reunión o entrevista")
    s.add_argument("titulo", help='título, p. ej. "Entrevista Acme - Analista de datos"')
    s.add_argument("--descripcion", "-d", default="", help="descripción, vacante, notas…")
    s.add_argument("--extra", "-e", default="", help="contexto adicional")
    s.set_defaults(func=cmd_prep)

    s = sub.add_parser("clases", help="plan de estudio: cursos, tareas y repaso")
    s.set_defaults(func=cmd_clases)

    s = sub.add_parser("buscar", help="busca en todas las transcripciones")
    s.add_argument("texto", nargs="+")
    s.add_argument("--limite", type=int, default=30)
    s.set_defaults(func=cmd_buscar)

    s = sub.add_parser("preguntar", help="pregúntale a Escriba sobre tus reuniones")
    s.add_argument("texto", nargs="+")
    s.add_argument("--reunion", type=int, default=None, help="id de reunión a usar como contexto")
    s.set_defaults(func=cmd_preguntar)

    s = sub.add_parser("importar", help="transcribe una grabación y genera su minuta")
    s.add_argument("archivo", help="wav/mp3/m4a/mp4")
    s.add_argument("--titulo", "-t", default=None)
    s.add_argument("--idioma", type=_idioma, default=None, help=AYUDA_IDIOMA)
    s.add_argument("--tipo", choices=TIPOS, default=None)
    s.add_argument("--sin-minuta", action="store_true")
    s.set_defaults(func=cmd_importar)

    s = sub.add_parser("proximos", help="próximos eventos del calendario")
    s.add_argument("--horas", type=float, default=48)
    s.set_defaults(func=cmd_proximos)

    s = sub.add_parser("dispositivos", help="lista los dispositivos de audio")
    s.set_defaults(func=cmd_dispositivos)

    s = sub.add_parser("diagnostico", help="revisa Python, paquetes, GPU, credenciales, audio y calendarios")
    s.set_defaults(func=cmd_diagnostico)

    s = sub.add_parser("overlay", help="ventana compacta siempre encima (requiere `iniciar` corriendo)")
    s.set_defaults(func=cmd_overlay)
    return p


def main(argv: list[str] | None = None) -> int:
    _utf8_consola()
    _rutas_cuda()
    parser = construir_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version")):
        argv = ["iniciar", *argv]  # `python -m escriba [--no-navegador]` => iniciar
    args = parser.parse_args(argv)
    func: Callable[[argparse.Namespace], int] = args.func
    try:
        return int(func(args) or 0)
    except KeyboardInterrupt:
        print("\nCancelado.")
        return 130
    except ModuleNotFoundError as e:
        print(f"{MAL} Falta el módulo «{e.name}». Ejecuta instalar.bat o: pip install -r requirements.txt")
        return 2
    except Exception as e:  # errores de API, red, etc.: mensaje claro sin traza larga
        if os.environ.get("ESCRIBA_DEBUG"):
            raise
        print(f"{MAL} Error: {type(e).__name__}: {e}")
        print("   (Define ESCRIBA_DEBUG=1 para ver la traza completa)")
        return 1
