"""Detección automática de reuniones (Teams, Google Meet, Zoom) en Windows.

Se enumeran las ventanas visibles (ctypes EnumWindows, sin pywin32) con su título y el
ejecutable del proceso, y se clasifican con `clasificar_ventana` (función pura, probable en
Linux). Opcionalmente se usa `pycaw` para saber qué procesos tienen una sesión de audio
activa: sirve para confirmar ventanas ambiguas de Teams y para no dar por terminada una
reunión de Meet solo porque cambiaste de pestaña (el navegador solo expone en el título de
la ventana la pestaña activa).

En otros sistemas `detectar_reunion()` devuelve None.
"""
from __future__ import annotations

import logging
import os
import re
import sys
import threading
import time
from typing import Any, Callable

from .config import settings

log = logging.getLogger(__name__)

ES_WINDOWS = sys.platform == "win32"

PROC_TEAMS = {"ms-teams.exe", "teams.exe", "msteams.exe", "msteamsupdate.exe"}
PROC_ZOOM = {"zoom.exe", "zoom"}
PROC_NAVEGADORES = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe",
                    "vivaldi.exe", "arc.exe", "chromium.exe"}

# Secciones de la ventana principal de Teams (no son reuniones).
_TEAMS_NO_REUNION = {
    "microsoft teams", "chat", "actividad", "activity", "calendario", "calendar", "equipos", "teams",
    "llamadas", "calls", "archivos", "files", "aplicaciones", "apps", "tareas", "assignments",
    "onedrive", "comunidades", "communities", "copilot", "personas", "people", "notificacion",
    "microsoft teams notification", "notificación de microsoft teams", "configuracion", "settings",
    "inicio", "home", "", "planner", "aprobaciones", "approvals", "turnos", "shifts", "wiki",
    "vista previa", "preview", "visio", "mensajes", "messages", "fuentes", "feeds",
}
_TEAMS_PALABRAS_REUNION = re.compile(
    r"\b(reuni[oó]n|meeting|llamada|call|junta|en curso|in progress|sala de reuniones|"
    r"compartiendo|sharing|webinar|seminario|town hall|ayuntamiento|evento en directo|live event)\b",
    re.IGNORECASE)
_TEAMS_SUFIJO = re.compile(r"\s*[|\-–]\s*Microsoft Teams(\s*\(.*\))?\s*$", re.IGNORECASE)

# Sufijos que agregan los navegadores al título de la pestaña.
_SUFIJO_NAVEGADOR = re.compile(
    r"\s+[-–—]\s+(Google Chrome|Microsoft\u200b? ?Edge|Brave|Mozilla Firefox|Firefox|Opera|Vivaldi|"
    r"Arc|Chromium)\s*$", re.IGNORECASE)
# Edge agrega además el perfil: "Título - Personal - Microsoft Edge".
_SEGMENTO_FINAL = re.compile(r"\s+[-–—]\s+[^-–—]+$")
_MEET = re.compile(r"^\s*(?:\(\d+\)\s*)?Meet\s*[-:–]\s*(?P<t>.+)$", re.IGNORECASE)
_MEET_CODIGO = re.compile(r"\b[a-z]{3}-[a-z]{4}-[a-z]{3}\b")

_ZOOM = re.compile(r"(Zoom Meeting|Reuni[oó]n de Zoom|Zoom Webinar|Seminario web de Zoom|"
                   r"Reuni[oó]n Zoom|Zoom Workplace - Reuni[oó]n)", re.IGNORECASE)


def _limpiar_navegador(titulo: str, proceso: str = "") -> str:
    limpio = _SUFIJO_NAVEGADOR.sub("", titulo).strip()
    es_edge = proceso == "msedge.exe" or re.search(r"Edge\s*$", titulo, re.IGNORECASE)
    if es_edge and limpio != titulo.strip() and len(re.findall(r"\s[-–—]\s", limpio)) >= 2:
        limpio = _SEGMENTO_FINAL.sub("", limpio).strip()
    return limpio


def clasificar_ventana(titulo: str, proceso: str, con_audio: bool = False) -> dict | None:
    """Devuelve {"plataforma", "titulo", "proceso"} si la ventana parece una reunión.

    `con_audio`: el proceso tiene una sesión de audio activa (confirma casos ambiguos).
    """
    if not titulo:
        return None
    proc = (proceso or "").lower()
    titulo = titulo.strip()

    # ---------------- Google Meet (en navegador)
    if proc in PROC_NAVEGADORES or not proc:
        limpio = _limpiar_navegador(titulo, proc)
        m = _MEET.match(limpio)
        if m:
            t = m.group("t").strip()
            if t.lower() not in {"google meet", ""}:
                if _MEET_CODIGO.fullmatch(t):
                    t = f"Google Meet {t}"
                return {"plataforma": "meet", "titulo": t, "proceso": proc}
        # Teams web (teams.microsoft.com)
        if _TEAMS_SUFIJO.search(limpio):
            base = _TEAMS_SUFIJO.sub("", limpio).strip()
            if "|" in base and base.split("|")[0].strip().lower() in _TEAMS_NO_REUNION:
                return None
            if _TEAMS_PALABRAS_REUNION.search(base) or (con_audio and base.lower() not in _TEAMS_NO_REUNION):
                return {"plataforma": "teams", "titulo": base or "Reunión de Teams", "proceso": proc}
        if proc:
            return None

    # ---------------- Microsoft Teams (clásico y nuevo)
    if proc in PROC_TEAMS:
        tl = titulo.lower()
        if "notification" in tl or "notificación" in tl or "notificacion" in tl:
            return None
        base = _TEAMS_SUFIJO.sub("", titulo).strip()
        if base.lower() in _TEAMS_NO_REUNION:
            return None
        # Ventana principal del Teams nuevo: "Chat | Reunión semanal | Microsoft Teams" es
        # solo el chat de la reunión, no la llamada.
        if "|" in base and base.split("|")[0].strip().lower() in _TEAMS_NO_REUNION:
            return None
        # Ej.: "Reunión con Ana | Microsoft Teams", "Meeting in "General" | Microsoft Teams",
        # "Llamada con Juan | Microsoft Teams" o la ventana flotante de la reunión.
        if _TEAMS_PALABRAS_REUNION.search(base):
            return {"plataforma": "teams", "titulo": base, "proceso": proc}
        # Ventana con título propio (p. ej. el asunto de la reunión) y audio activo.
        if con_audio and "|" not in base:
            return {"plataforma": "teams", "titulo": base, "proceso": proc}
        return None

    # ---------------- Zoom
    if proc in PROC_ZOOM or _ZOOM.search(titulo):
        if _ZOOM.search(titulo):
            return {"plataforma": "zoom", "titulo": "Reunión de Zoom", "proceso": proc}
        return None
    return None


# =====================================================================
#  Enumeración de ventanas (Windows, ctypes)
# =====================================================================
def _ventanas() -> list[tuple[str, str]]:
    """[(titulo, proceso.exe)] de las ventanas visibles con título."""
    if not ES_WINDOWS:
        return []
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    resultado: list[tuple[str, str]] = []
    nombres: dict[int, str] = {}

    def nombre_proceso(pid: int) -> str:
        if pid in nombres:
            return nombres[pid]
        nombre = ""
        h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if h:
            try:
                buf = ctypes.create_unicode_buffer(1024)
                n = wintypes.DWORD(1024)
                if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                    nombre = os.path.basename(buf.value).lower()
            finally:
                kernel32.CloseHandle(h)
        nombres[pid] = nombre
        return nombre

    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            largo = user32.GetWindowTextLengthW(hwnd)
            if largo <= 0:
                return True
            buf = ctypes.create_unicode_buffer(largo + 1)
            user32.GetWindowTextW(hwnd, buf, largo + 1)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            resultado.append((buf.value, nombre_proceso(pid.value)))
        except Exception:  # noqa: BLE001
            pass
        return True

    user32.EnumWindows(EnumProc(cb), 0)
    return resultado


def procesos_con_audio() -> set[str]:
    """Nombres de procesos con una sesión de audio activa (pycaw opcional; vacío si no hay)."""
    if not ES_WINDOWS:
        return set()
    try:
        import comtypes  # type: ignore
        from pycaw.pycaw import AudioUtilities  # type: ignore

        try:
            comtypes.CoInitialize()
        except Exception:  # noqa: BLE001
            pass
        activos: set[str] = set()
        for s in AudioUtilities.GetAllSessions():
            try:
                estado = getattr(s, "State", None)
                if estado is None:
                    estado = s._ctl.GetState()
                if estado == 1 and s.Process is not None:  # AudioSessionStateActive
                    activos.add(s.Process.name().lower())
            except Exception:  # noqa: BLE001
                continue
        return activos
    except Exception:  # noqa: BLE001
        return set()


_PRIORIDAD = {"teams": 0, "meet": 1, "zoom": 2}


def detectar_reunion() -> dict | None:
    """{"plataforma": "teams"|"meet"|"zoom", "titulo": str} de la reunión visible, o None."""
    if not ES_WINDOWS:
        return None
    try:
        ventanas = _ventanas()
    except Exception as e:  # noqa: BLE001
        log.debug("No se pudieron enumerar ventanas: %s", e)
        return None
    audio = procesos_con_audio()
    candidatos = []
    for titulo, proc in ventanas:
        r = clasificar_ventana(titulo, proc, con_audio=proc in audio)
        if r:
            r["con_audio"] = proc in audio
            candidatos.append(r)
    if not candidatos:
        return None
    candidatos.sort(key=lambda r: (not r["con_audio"], _PRIORIDAD.get(r["plataforma"], 9)))
    r = candidatos[0]
    return {"plataforma": r["plataforma"], "titulo": r["titulo"], "proceso": r["proceso"]}


# =====================================================================
#  Vigilante
# =====================================================================
class Vigilante:
    """Hilo que sondea `detectar_reunion()` y llama `on_inicio(info)` / `on_fin(info)`.

    * Inicio: tras `confirmaciones` sondeos seguidos con detección (evita parpadeos).
    * Fin (histéresis): solo tras `gracia_fin_s` (~30 s) sin detectar la reunión. Mientras el
      proceso de la reunión siga reproduciendo audio, no se da por terminada (p. ej. cambiaste
      de pestaña en el navegador y el título de la ventana ya no dice "Meet").
    * `ignorar_actual()`: si el usuario detuvo la sesión a mano, no reiniciarla mientras siga
      abierta la misma reunión.
    """

    def __init__(self, on_inicio: Callable[[dict], Any], on_fin: Callable[[dict], Any],
                 intervalo_s: float | None = None, gracia_fin_s: float = 30.0, confirmaciones: int = 2,
                 detector: Callable[[], dict | None] | None = None):
        self.on_inicio = on_inicio
        self.on_fin = on_fin
        self.intervalo = float(intervalo_s or settings.detectar_cada_segundos or 5)
        self.gracia_fin = gracia_fin_s
        self.confirmaciones = max(1, confirmaciones)
        self.detector = detector or detectar_reunion
        self.actual: dict | None = None
        self._ultima_vez = 0.0
        self._seguidas = 0
        self._ignorada: dict | None = None
        self._parar = threading.Event()
        self._hilo: threading.Thread | None = None

    @property
    def activo(self) -> bool:
        return self._hilo is not None and self._hilo.is_alive()

    def iniciar(self) -> None:
        if self.activo:
            return
        self._parar.clear()
        self._hilo = threading.Thread(target=self._bucle, name="vigilante", daemon=True)
        self._hilo.start()

    def detener(self) -> None:
        self._parar.set()
        if self._hilo and self._hilo is not threading.current_thread():
            self._hilo.join(timeout=self.intervalo + 2)
        self._hilo = None

    def ignorar_actual(self) -> None:
        """No volver a disparar `on_inicio` hasta que la reunión actual desaparezca."""
        self._ignorada = self.actual or self._ignorada or {"plataforma": "*"}
        self.actual = None

    def paso(self, ahora: float | None = None) -> None:
        """Un sondeo (público para pruebas)."""
        ahora = time.monotonic() if ahora is None else ahora
        try:
            info = self.detector()
        except Exception as e:  # noqa: BLE001
            log.debug("Error detectando reunión: %s", e)
            info = None
        if info is None and self.actual is not None:
            proc = self.actual.get("proceso")
            if proc and proc in procesos_con_audio():
                info = self.actual  # sigue sonando: la reunión continúa
        if info:
            self._ultima_vez = ahora
            self._seguidas += 1
            if self._ignorada is not None:
                return
            if self.actual is None and self._seguidas >= self.confirmaciones:
                self.actual = dict(info)
                self._llamar(self.on_inicio, self.actual)
            elif self.actual is not None and info.get("titulo") and info is not self.actual:
                self.actual["titulo_visto"] = info["titulo"]
            return
        self._seguidas = 0
        if ahora - self._ultima_vez >= self.gracia_fin:
            self._ignorada = None
            if self.actual is not None:
                fin, self.actual = self.actual, None
                self._llamar(self.on_fin, fin)

    @staticmethod
    def _llamar(f: Callable[[dict], Any], info: dict) -> None:
        try:
            f(info)
        except Exception:  # noqa: BLE001
            log.exception("Error en callback del vigilante")

    def _bucle(self) -> None:
        while not self._parar.is_set():
            self.paso()
            self._parar.wait(self.intervalo)
