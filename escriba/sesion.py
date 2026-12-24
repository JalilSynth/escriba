"""Orquestador de sesiones de grabación (singleton `sesion`).

Una sesión = una reunión en curso: captura de audio -> MotorTranscripcion -> CopilotoLoop.
Thread-safe: la UI web, la CLI y el Vigilante (auto-detección) pueden llamarlo a la vez.
Publica el evento "estado" en cada cambio.

brain, cursos y calendario se importan de forma perezosa (los escriben otros módulos y
pueden fallar o no existir: la grabación debe seguir funcionando igual).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

from . import eventos, idiomas, storage

log = logging.getLogger(__name__)

MODOS = ("normal", "dinamica", "entrevista", "clase")


class GestorSesion:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._reunion_id: int | None = None
        self._captura: Any = None
        self._motor: Any = None
        self._copiloto: Any = None
        self._modo = "normal"
        self._idioma = idiomas.preferido()     # elegido: "auto" o código
        self._origen: str | None = None        # "manual" | "auto"
        self._inicio_mono: float | None = None
        self._vigilante: Any = None
        self._huerfanas_cerradas = False
        self._hilos_cierre: list[threading.Thread] = []

    # ------------------------------------------------------------ propiedades
    @property
    def activa(self) -> bool:
        return self._reunion_id is not None

    @property
    def reunion_id(self) -> int | None:
        return self._reunion_id

    @property
    def modo(self) -> str:
        return self._modo

    @modo.setter
    def modo(self, valor: str) -> None:
        valor = (valor or "normal").strip().lower()
        if valor == "dinámica":
            valor = "dinamica"
        if valor not in MODOS:
            raise ValueError(f"Modo inválido: {valor!r}. Opciones: {', '.join(MODOS)}")
        with self._lock:
            cambio = valor != self._modo
            self._modo = valor
            copiloto = self._copiloto
        if cambio:
            self._publicar_estado()
            if copiloto is not None:  # nueva sugerencia acorde al modo cuanto antes
                try:
                    copiloto.forzar()
                except Exception:  # noqa: BLE001
                    pass

    @property
    def idioma(self) -> str:
        return self._idioma

    @idioma.setter
    def idioma(self, valor: str) -> None:
        """Cambia el idioma de la reunión en curso y lo recuerda para las siguientes."""
        valor = idiomas.normalizar(valor)
        with self._lock:
            if valor == self._idioma:
                return
            self._idioma = valor
            motor, copiloto = self._motor, self._copiloto
        try:
            idiomas.guardar_preferido(valor)
        except OSError as e:
            eventos.aviso(f"No se pudo guardar el idioma elegido: {e}", "error")
        if motor is not None:
            motor.idioma = valor
        self._publicar_estado()
        if copiloto is not None:  # sugerencias en el idioma nuevo cuanto antes
            copiloto.forzar()

    def _get_modo(self) -> str:
        return self._modo

    # ------------------------------------------------------------ iniciar
    def iniciar(self, titulo: str, tipo: str = "reunion", plataforma: str | None = None,
                curso_id: int | None = None, evento_uid: str | None = None,
                origen: str = "manual") -> int:
        """Crea la reunión y arranca captura + transcripción + copiloto.

        Si ya hay una sesión activa devuelve su id sin crear otra.
        """
        with self._lock:
            if self._reunion_id is not None:
                return self._reunion_id
            self._cerrar_huerfanas()
            titulo = (titulo or "").strip() or f"Reunión {time.strftime('%Y-%m-%d %H:%M')}"
            tipo = tipo if tipo in ("reunion", "entrevista", "clase") else "reunion"
            rid = storage.crear_reunion(titulo, tipo=tipo, plataforma=plataforma, curso_id=curso_id,
                                        evento_uid=evento_uid)
            self._reunion_id = rid
            self._origen = origen
            self._inicio_mono = time.monotonic()
            # Modo por tipo; "dinamica" elegida a mano se respeta en reuniones normales.
            titulo_norm = titulo.lower().replace("á", "a")
            if "dinamica" in titulo_norm or "assessment" in titulo_norm:
                self._modo = "dinamica"
            elif tipo == "entrevista" and self._modo == "dinamica":
                pass  # dinámica elegida a mano gana: los procesos de selección también usan dinámicas
            elif tipo in ("entrevista", "clase"):
                self._modo = tipo
            elif self._modo in ("entrevista", "clase"):
                self._modo = "normal"

            # Transcripción
            from .transcribe import MotorTranscripcion

            motor = MotorTranscripcion(rid, idioma=self._idioma, on_idioma=self._publicar_estado)
            motor.iniciar()
            self._motor = motor

            # Captura (los timestamps parten del mismo instante que la reunión)
            try:
                from .audio.capture import CapturaAudio

                captura = CapturaAudio(motor.encolar, t0=self._inicio_mono)
                captura.iniciar()
                self._captura = captura
            except Exception as e:  # noqa: BLE001
                log.exception("No se pudo iniciar la captura")
                eventos.aviso(f"No se pudo iniciar la captura de audio: {e}", "error")
                self._captura = None

            # Copiloto en vivo
            try:
                from . import brain

                cop = brain.CopilotoLoop(rid, self._get_modo)
                cop.iniciar()
                self._copiloto = cop
            except Exception as e:  # noqa: BLE001
                log.exception("No se pudo iniciar el copiloto")
                eventos.aviso(f"Copiloto no disponible: {e}", "error")
                self._copiloto = None

        eventos.aviso(f"Grabando: {titulo}. Recuerda avisar a los participantes que estás "
                      "tomando notas/transcribiendo.")
        self._publicar_estado()
        return rid

    def _cerrar_huerfanas(self) -> None:
        """Marca como terminadas reuniones 'en_curso' que quedaron de una ejecución anterior."""
        if self._huerfanas_cerradas:
            return
        self._huerfanas_cerradas = True
        try:
            for _ in range(100):
                r = storage.reunion_en_curso()
                if not r:
                    break
                storage.terminar_reunion(r["id"])
        except Exception:  # noqa: BLE001
            log.exception("No se pudieron cerrar reuniones huérfanas")

    # ------------------------------------------------------------ detener
    def detener(self, generar_minuta: bool = True) -> int | None:
        """Detiene la sesión activa. La minuta se genera en un hilo aparte, después de
        terminar de transcribir el audio pendiente. Devuelve el id de la reunión (o None)."""
        with self._lock:
            rid = self._reunion_id
            if rid is None:
                return None
            captura, motor, copiloto = self._captura, self._motor, self._copiloto
            origen = self._origen
            self._reunion_id = None
            self._captura = self._motor = self._copiloto = None
            self._origen = None
            self._inicio_mono = None
            if self._modo in ("entrevista", "clase"):
                self._modo = "normal"
            vig = self._vigilante
        if origen == "manual" and vig is not None:
            # Si el usuario la detuvo a mano, que el vigilante no la reinicie enseguida.
            try:
                vig.ignorar_actual()
            except Exception:  # noqa: BLE001
                pass
        elif origen == "auto" and vig is not None and getattr(vig, "actual", None) is not None:
            try:
                vig.ignorar_actual()
            except Exception:  # noqa: BLE001
                pass

        for nombre, obj in (("copiloto", copiloto), ("captura", captura)):
            if obj is None:
                continue
            try:
                obj.detener()
            except Exception as e:  # noqa: BLE001
                log.exception("Error deteniendo %s", nombre)
                eventos.aviso(f"Error al detener {nombre}: {e}", "error")
        try:
            storage.terminar_reunion(rid)
        except Exception:  # noqa: BLE001
            log.exception("No se pudo marcar la reunión como terminada")
        self._publicar_estado()

        h = threading.Thread(target=self._cerrar, args=(rid, motor, generar_minuta),
                             name=f"cierre-{rid}", daemon=True)
        self._hilos_cierre = [x for x in self._hilos_cierre if x.is_alive()] + [h]
        h.start()
        return rid

    def _cerrar(self, rid: int, motor: Any, generar_minuta: bool) -> None:
        if motor is not None:
            if motor.pendientes:
                eventos.aviso(f"Terminando de transcribir ({motor.pendientes} bloques pendientes)…")
            try:
                motor.detener(esperar=True)
            except Exception:  # noqa: BLE001
                log.exception("Error deteniendo la transcripción")
        if not generar_minuta:
            return
        try:
            if not storage.segmentos(rid):
                eventos.aviso("La reunión no tiene transcripción; no se generó minuta.")
                return
            from . import brain

            eventos.aviso("Generando minuta…")
            brain.minuta_final(rid)
        except Exception as e:  # noqa: BLE001
            log.exception("Error generando minuta")
            eventos.aviso(f"No se pudo generar la minuta: {e}", "error")

    def esperar_cierres(self, timeout: float | None = None) -> None:
        """Espera a que terminen transcripciones pendientes y minutas (útil en la CLI)."""
        for h in list(self._hilos_cierre):
            h.join(timeout)

    # ------------------------------------------------------------ utilidades
    def forzar_copiloto(self) -> bool:
        """Pide una actualización inmediata del copiloto ("Sugerir ya")."""
        cop = self._copiloto
        if cop is None:
            return False
        try:
            cop.forzar()
            return True
        except Exception as e:  # noqa: BLE001
            eventos.aviso(f"No se pudo actualizar el copiloto: {e}", "error")
            return False

    def estado(self) -> dict[str, Any]:
        with self._lock:
            rid = self._reunion_id
            reunion = None
            if rid is not None:
                try:
                    reunion = storage.obtener_reunion(rid)
                except Exception:  # noqa: BLE001
                    reunion = {"id": rid}
            return {
                "grabando": rid is not None,
                "reunion": reunion,
                "modo": self._modo,
                "idioma": self._idioma,
                "idioma_actual": idiomas.nombre(self._motor.idioma_actual) if self._motor is not None else None,
                "origen": self._origen,
                "auto": self._vigilante is not None and bool(getattr(self._vigilante, "activo", False)),
                "duracion_s": round(time.monotonic() - self._inicio_mono, 1) if self._inicio_mono else 0,
                "fuentes": self._captura.fuentes() if self._captura is not None else {},
                "pendientes_transcripcion": self._motor.pendientes if self._motor is not None else 0,
            }

    def _publicar_estado(self) -> None:
        try:
            eventos.publicar("estado", self.estado())
        except Exception:  # noqa: BLE001
            log.exception("No se pudo publicar el estado")

    # ------------------------------------------------------------ auto-detección
    def activar_auto(self) -> None:
        """Arranca el Vigilante que inicia/detiene sesiones al detectar Teams/Meet/Zoom."""
        with self._lock:
            if self._vigilante is not None and getattr(self._vigilante, "activo", False):
                return
            from .detect import Vigilante

            self._vigilante = Vigilante(self._auto_inicio, self._auto_fin)
            self._vigilante.iniciar()
        self._publicar_estado()

    def desactivar_auto(self) -> None:
        """Detiene la auto-detección (no detiene la sesión en curso)."""
        with self._lock:
            vig, self._vigilante = self._vigilante, None
        if vig is not None:
            vig.detener()
        self._publicar_estado()

    def _auto_inicio(self, info: dict) -> None:
        if self.activa:
            return  # ya hay una sesión (manual o automática)
        titulo = info.get("titulo") or "Reunión"
        plataforma = info.get("plataforma")
        evento_uid = None
        try:
            from . import calendario

            ev = calendario.evento_actual()
            if ev:
                evento_uid = ev.get("uid")
                # El título del calendario suele ser más descriptivo que el de la ventana.
                titulo = ev.get("titulo") or titulo
        except Exception as e:  # noqa: BLE001
            log.debug("Calendario no disponible: %s", e)
        tipo, curso_id = "reunion", None
        try:
            from . import cursos

            tipo, curso_id = cursos.clasificar(titulo)
        except Exception as e:  # noqa: BLE001
            log.debug("Clasificación de cursos no disponible: %s", e)
        eventos.aviso(f"Reunión detectada ({plataforma}): {titulo}")
        self.iniciar(titulo, tipo=tipo, plataforma=plataforma, curso_id=curso_id,
                     evento_uid=evento_uid, origen="auto")

    def _auto_fin(self, info: dict) -> None:
        with self._lock:
            es_auto = self._origen == "auto"
        if es_auto:
            eventos.aviso(f"La reunión de {info.get('plataforma')} terminó; deteniendo la grabación.")
            self.detener(generar_minuta=True)


sesion = GestorSesion()
