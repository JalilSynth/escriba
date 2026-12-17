"""Lectura de calendarios por URL secreta iCal (Google Calendar, Outlook/Teams).

- `proximos(horas=48)` -> lista de eventos (dict) que aún no terminan y empiezan dentro de `horas`.
- `evento_actual(margen_min=10)` -> evento que está ocurriendo ahora (o empieza en <= margen_min).
- `ProgramadorPreparacion` -> hilo que prepara automáticamente las reuniones próximas con Claude.

Formato de cada evento:
    {uid, titulo, inicio, fin, descripcion, ubicacion, asistentes, enlace, plataforma}
`inicio` y `fin` son cadenas ISO 8601 con zona horaria local (fáciles de pasar a JSON).
`uid` es único por ocurrencia (en eventos recurrentes se le agrega la fecha/hora de inicio).

Si `settings.calendarios_ics` está vacío todo devuelve [] / None sin error.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timedelta, tzinfo
from typing import Any

from .config import settings

log = logging.getLogger(__name__)

CACHE_SEGUNDOS = 5 * 60
_cache: dict[str, tuple[float, Any]] = {}
_cache_lock = threading.Lock()

# Enlaces de videollamada que reconocemos (el orden importa poco: se toma el primero encontrado).
_RE_ENLACE = re.compile(
    r"https?://(?:[\w-]+\.)*(?:teams\.microsoft\.com|teams\.live\.com|meet\.google\.com|zoom\.us)"
    r"/[^\s\"'<>\\)\]]+",
    re.IGNORECASE,
)


# ---------------------------------------------------------------- utilidades
def zona_local() -> tzinfo:
    """Zona horaria local (tzlocal -> ZoneInfo; si falla, la del sistema)."""
    try:
        from tzlocal import get_localzone

        return get_localzone()
    except Exception:  # pragma: no cover - respaldo
        return datetime.now().astimezone().tzinfo  # type: ignore[return-value]


def _ahora() -> datetime:
    return datetime.now(zona_local())


def _a_local(valor: Any) -> datetime | None:
    """Convierte DTSTART/DTEND a datetime local con zona. Devuelve None para fechas sin hora."""
    if valor is None:
        return None
    if hasattr(valor, "dt"):
        valor = valor.dt
    if isinstance(valor, datetime):
        if valor.tzinfo is None:  # hora "flotante": se interpreta como local
            valor = valor.replace(tzinfo=zona_local())
        return valor.astimezone(zona_local())
    return None  # date => evento de todo el día


def _texto(valor: Any) -> str:
    if valor is None:
        return ""
    if isinstance(valor, list):
        return "\n".join(_texto(v) for v in valor)
    return str(valor).strip()


def _normalizar_url(url: str) -> str:
    url = url.strip()
    if url.lower().startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    return url


def url_oculta(url: str) -> str:
    """Versión segura para mostrar en pantalla (la URL iCal es secreta)."""
    m = re.match(r"^(\w+://[^/]+)", _normalizar_url(url))
    return (m.group(1) if m else "calendario") + "/…"


def plataforma_de_enlace(enlace: str | None) -> str | None:
    if not enlace:
        return None
    e = enlace.lower()
    if "teams.microsoft.com" in e or "teams.live.com" in e:
        return "teams"
    if "meet.google.com" in e:
        return "meet"
    if "zoom.us" in e:
        return "zoom"
    return None


def extraer_enlace(*textos: str) -> str | None:
    for t in textos:
        if not t:
            continue
        m = _RE_ENLACE.search(t)
        if m:
            return m.group(0).rstrip(".,;")
    return None


# ---------------------------------------------------------------- descarga y caché
def _descargar(url: str) -> Any:
    """Descarga y parsea un .ics (con caché de 5 min). Lanza excepción si falla."""
    import requests
    from icalendar import Calendar

    url = _normalizar_url(url)
    with _cache_lock:
        hit = _cache.get(url)
        if hit and time.time() - hit[0] < CACHE_SEGUNDOS:
            return hit[1]
    resp = requests.get(url, timeout=20, headers={"User-Agent": "Escriba/0.1 (calendario)"})
    resp.raise_for_status()
    cal = Calendar.from_ical(resp.content)
    with _cache_lock:
        _cache[url] = (time.time(), cal)
    return cal


def limpiar_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _calendarios() -> list[str]:
    urls = settings.calendarios_ics or []
    if isinstance(urls, str):
        urls = [urls]
    return [u for u in urls if isinstance(u, str) and u.strip()]


def _asistentes(comp: Any) -> list[str]:
    crudos = comp.get("ATTENDEE")
    if crudos is None:
        return []
    if not isinstance(crudos, list):
        crudos = [crudos]
    res = []
    for a in crudos:
        correo = str(a)
        if correo.lower().startswith("mailto:"):
            correo = correo[7:]
        nombre = ""
        params = getattr(a, "params", None)
        if params:
            nombre = str(params.get("CN", "")).strip().strip('"')
        if nombre and correo and nombre.lower() != correo.lower():
            res.append(f"{nombre} <{correo}>")
        else:
            res.append(nombre or correo)
    return [r for r in res if r]


def _evento_a_dict(comp: Any) -> dict[str, Any] | None:
    inicio = _a_local(comp.get("DTSTART"))
    if inicio is None:  # todo el día o sin fecha => ignorar
        return None
    fin = _a_local(comp.get("DTEND"))
    if fin is None:
        dur = comp.get("DURATION")
        fin = inicio + (dur.dt if dur is not None and hasattr(dur, "dt") else timedelta(hours=1))
    if str(comp.get("STATUS", "")).upper() == "CANCELLED":
        return None

    titulo = _texto(comp.get("SUMMARY")) or "(sin título)"
    descripcion = _texto(comp.get("DESCRIPTION"))
    ubicacion = _texto(comp.get("LOCATION"))
    extras = [_texto(comp.get("URL"))]
    for clave, valor in comp.items():
        if str(clave).upper().startswith("X-"):
            extras.append(_texto(valor))
    enlace = extraer_enlace(ubicacion, descripcion, *extras)
    plataforma = plataforma_de_enlace(enlace)
    if plataforma is None:
        todo = f"{ubicacion}\n{descripcion}".lower()
        if "microsoft teams" in todo:
            plataforma = "teams"
        elif "google meet" in todo:
            plataforma = "meet"

    uid_base = _texto(comp.get("UID")) or f"{titulo}"
    uid = f"{uid_base}::{inicio.strftime('%Y%m%dT%H%M')}"
    return {
        "uid": uid,
        "titulo": titulo,
        "inicio": inicio.isoformat(timespec="seconds"),
        "fin": fin.isoformat(timespec="seconds"),
        "descripcion": descripcion,
        "ubicacion": ubicacion,
        "asistentes": _asistentes(comp),
        "enlace": enlace,
        "plataforma": plataforma,
    }


def _eventos_entre(desde: datetime, hasta: datetime) -> list[dict[str, Any]]:
    import recurring_ical_events

    eventos: dict[str, dict[str, Any]] = {}
    for url in _calendarios():
        try:
            cal = _descargar(url)
            comps = recurring_ical_events.of(cal).between(desde, hasta)
        except Exception as e:  # un calendario roto no debe tumbar a los demás
            log.warning("No se pudo leer el calendario %s: %s", url_oculta(url), e)
            continue
        for comp in comps:
            if getattr(comp, "name", "VEVENT") != "VEVENT":
                continue
            try:
                ev = _evento_a_dict(comp)
            except Exception as e:  # pragma: no cover - evento malformado
                log.debug("Evento ignorado: %s", e)
                continue
            if ev:
                eventos.setdefault(ev["uid"], ev)
    return sorted(eventos.values(), key=lambda e: e["inicio"])


# ---------------------------------------------------------------- API pública
def proximos(horas: float = 48) -> list[dict[str, Any]]:
    """Eventos que no han terminado y empiezan en las próximas `horas` (incluye los que están en curso)."""
    if not _calendarios():
        return []
    ahora = _ahora()
    hasta = ahora + timedelta(hours=horas)
    res = []
    for ev in _eventos_entre(ahora - timedelta(days=1), hasta):
        ini, fin = datetime.fromisoformat(ev["inicio"]), datetime.fromisoformat(ev["fin"])
        if fin > ahora and ini <= hasta:
            res.append(ev)
    return res


def evento_actual(margen_min: int = 10) -> dict[str, Any] | None:
    """Evento en curso ahora, o que empieza en <= `margen_min` minutos (o terminó hace <= margen_min)."""
    if not _calendarios():
        return None
    ahora = _ahora()
    margen = timedelta(minutes=margen_min)
    candidatos = []
    for ev in proximos(horas=max(1.0, margen_min / 60 + 1)):
        ini, fin = datetime.fromisoformat(ev["inicio"]), datetime.fromisoformat(ev["fin"])
        if ini - margen <= ahora <= fin + margen:
            candidatos.append((abs((ini - ahora).total_seconds()), ev))
    if not candidatos:
        return None
    candidatos.sort(key=lambda c: c[0])
    return candidatos[0][1]


def probar_calendarios() -> list[dict[str, Any]]:
    """Para diagnóstico: intenta leer cada calendario. [{url, ok, eventos|error}]."""
    res = []
    for url in _calendarios():
        try:
            import recurring_ical_events

            cal = _descargar(url)
            ahora = _ahora()
            n = sum(1 for c in recurring_ical_events.of(cal).between(ahora, ahora + timedelta(days=7))
                    if getattr(c, "name", "VEVENT") == "VEVENT" and _evento_a_dict(c))
            res.append({"url": url_oculta(url), "ok": True, "eventos": n})
        except Exception as e:
            res.append({"url": url_oculta(url), "ok": False, "error": str(e)[:200]})
    return res


class ProgramadorPreparacion(threading.Thread):
    """Cada `intervalo` segundos revisa el calendario y prepara las reuniones que empiezan
    en menos de `settings.preparar_minutos_antes` minutos y aún no tienen preparación."""

    def __init__(self, intervalo: int = 300) -> None:
        super().__init__(name="ProgramadorPreparacion", daemon=True)
        self.intervalo = intervalo
        self._parar = threading.Event()
        self._intentados: set[str] = set()

    def run(self) -> None:
        # Pequeña espera inicial para no competir con el arranque del servidor.
        if self._parar.wait(5):
            return
        while not self._parar.is_set():
            try:
                self.revisar()
            except Exception as e:
                log.warning("Programador de preparación: %s", e)
            self._parar.wait(self.intervalo)

    def detener(self) -> None:
        self._parar.set()

    def revisar(self) -> list[str]:
        """Una pasada. Devuelve los títulos preparados."""
        from . import eventos, storage

        preparados: list[str] = []
        antes = timedelta(minutes=settings.preparar_minutos_antes)
        ahora = _ahora()
        for ev in proximos(horas=settings.preparar_minutos_antes / 60 + 1):
            if self._parar.is_set():
                break
            ini = datetime.fromisoformat(ev["inicio"])
            if not (ahora - timedelta(minutes=5) <= ini <= ahora + antes):
                continue
            uid = ev["uid"]
            if uid in self._intentados or storage.preparacion_de_evento(uid):
                continue
            self._intentados.add(uid)  # aunque falle, no reintentar en bucle (cuesta dinero)
            extra = ""
            try:
                from . import cursos

                tipo, _ = cursos.clasificar(ev["titulo"], ini)
                extra = f"Tipo de evento detectado: {tipo}."
            except Exception:
                pass
            if ev.get("enlace"):
                extra += f" Enlace: {ev['enlace']} ({ev.get('plataforma') or 'desconocida'})."
            try:
                from . import brain

                brain.preparar_evento(
                    ev["titulo"], descripcion=ev.get("descripcion") or "", inicio=ev["inicio"],
                    asistentes=ev.get("asistentes") or [], evento_uid=uid, extra=extra.strip(),
                )
                if not storage.preparacion_de_evento(uid):
                    continue  # brain ya avisó del error
                preparados.append(ev["titulo"])
                eventos.aviso(f"Preparación lista para «{ev['titulo']}» ({ini.strftime('%H:%M')}). "
                              "Revísala en la pestaña Prepararme.")
            except Exception as e:
                eventos.aviso(f"No pude preparar «{ev['titulo']}»: {e}", "error")
        return preparados
