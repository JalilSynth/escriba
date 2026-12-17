"""Cursos/clases: carga `perfil/cursos.yaml` a la BD y clasifica reuniones.

`clasificar(titulo, inicio=None) -> (tipo, curso_id)` donde tipo es "clase" | "entrevista" | "reunion".

Reglas (en este orden):
1. Si el título contiene el nombre completo de un curso => ("clase", id).
2. Si contiene palabras de entrevista (entrevista, interview, reclutamiento, RH, HR, technical,
   screening, ...) => ("entrevista", None).
3. Si contiene una palabra clave de un curso => ("clase", id).
4. Si la reunión empieza dentro del horario de un curso (±15 min) => ("clase", id).
5. Si no => ("reunion", None).

Formato de cursos.yaml:
    cursos:
      - nombre: Estadística
        profesor: Dra. López
        palabras_clave: [estadistica, probabilidad]
        horario:
          - {dia: lunes, inicio: "18:00", fin: "20:00"}
        objetivo: Aprobar con 9
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta
from typing import Any

from .config import settings

MARGEN_MIN = 15

DIAS = {
    "lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3, "viernes": 4, "sabado": 5, "domingo": 6,
    "lun": 0, "mar": 1, "mie": 2, "jue": 3, "vie": 4, "sab": 5, "dom": 6,
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
}

PALABRAS_ENTREVISTA = [
    "entrevista", "entrevistas", "interview", "interviews", "reclutamiento", "reclutador", "reclutadora",
    "recruiter", "recruiting", "recruitment", "rh", "hr", "rrhh", "talento", "talent", "technical",
    "tecnica", "screening", "phone screen", "assessment", "assessment center", "dinamica grupal",
    "dinamica", "hiring", "candidato", "candidata", "vacante", "proceso de seleccion",
    "panel interview", "onsite", "case interview", "caso practico", "prueba tecnica", "culture fit",
]


def normalizar(texto: str) -> str:
    """Minúsculas, sin acentos, solo letras/números separados por un espacio."""
    t = unicodedata.normalize("NFKD", texto or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return " ".join(re.findall(r"[a-z0-9ñ+#]+", t))


def _contiene(titulo_norm: str, frase: str) -> bool:
    f = normalizar(frase)
    if not f:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(f)}(?![a-z0-9])", titulo_norm) is not None


# ---------------------------------------------------------------- carga
def cargar_yaml() -> list[dict[str, Any]]:
    import yaml

    ruta = settings.cursos_path
    if not ruta.exists():
        return []
    data = yaml.safe_load(ruta.read_text(encoding="utf-8")) or {}
    cursos = data.get("cursos", []) if isinstance(data, dict) else data
    return [c for c in (cursos or []) if isinstance(c, dict) and c.get("nombre")]


def sincronizar() -> int:
    """Carga cursos.yaml en la BD (insertar/actualizar). Devuelve cuántos cursos se cargaron."""
    from . import storage

    n = 0
    for c in cargar_yaml():
        palabras = c.get("palabras_clave") or []
        if isinstance(palabras, str):
            palabras = [p.strip() for p in palabras.split(",") if p.strip()]
        horario = c.get("horario") or []
        if isinstance(horario, dict):
            horario = [horario]
        storage.upsert_curso(
            str(c["nombre"]).strip(),
            profesor=c.get("profesor"),
            palabras_clave=[str(p) for p in palabras],
            horario=[{k: str(v) for k, v in h.items()} for h in horario if isinstance(h, dict)],
            objetivo=c.get("objetivo"),
        )
        n += 1
    return n


def _listar() -> list[dict[str, Any]]:
    from . import storage

    cursos = storage.listar_cursos()
    if not cursos and settings.cursos_path.exists():
        try:
            sincronizar()
            cursos = storage.listar_cursos()
        except Exception:
            pass
    return cursos


# ---------------------------------------------------------------- horario
def _hora(texto: str) -> tuple[int, int] | None:
    m = re.match(r"^\s*(\d{1,2})(?::(\d{2}))?\s*$", str(texto))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2) or 0)


def _a_datetime(inicio: Any) -> datetime:
    if inicio is None:
        return datetime.now()
    if isinstance(inicio, str):
        inicio = datetime.fromisoformat(inicio)
    if isinstance(inicio, datetime):
        if inicio.tzinfo is not None:  # pasar a hora local "de pared"
            inicio = inicio.astimezone().replace(tzinfo=None)
        return inicio
    raise TypeError(f"inicio no válido: {inicio!r}")


def en_horario(horario: list[dict[str, Any]], inicio: datetime, margen_min: int = MARGEN_MIN) -> bool:
    """True si `inicio` cae dentro de algún bloque del horario (con margen antes del inicio y después del fin)."""
    margen = timedelta(minutes=margen_min)
    for bloque in horario or []:
        dia = DIAS.get(normalizar(str(bloque.get("dia", ""))))
        hi, hf = _hora(bloque.get("inicio", "")), _hora(bloque.get("fin", ""))
        if dia is None or hi is None:
            continue
        # Probar el bloque del mismo día (y el del día anterior por si cruza medianoche).
        for delta in (0, -1):
            base = (inicio + timedelta(days=delta)).replace(second=0, microsecond=0)
            if base.weekday() != dia:
                continue
            b_ini = base.replace(hour=hi[0], minute=hi[1])
            b_fin = base.replace(hour=hf[0], minute=hf[1]) if hf else b_ini + timedelta(hours=1)
            if b_fin <= b_ini:
                b_fin += timedelta(days=1)
            if b_ini - margen <= inicio <= b_fin + margen:
                return True
    return False


# ---------------------------------------------------------------- clasificación
def clasificar(titulo: str, inicio: Any = None) -> tuple[str, int | None]:
    """Devuelve (tipo, curso_id). `inicio` puede ser datetime, ISO str o None (= ahora)."""
    t = normalizar(titulo)
    try:
        cursos = _listar()
    except Exception:
        cursos = []

    # 1. Nombre completo del curso
    for c in cursos:
        if _contiene(t, str(c.get("nombre", ""))):
            return "clase", c["id"]

    # 2. Entrevista (antes que las palabras clave: "Entrevista técnica Python" no es la clase de Python)
    if any(_contiene(t, p) for p in PALABRAS_ENTREVISTA):
        return "entrevista", None

    # 3. Palabras clave del curso
    for c in cursos:
        if any(_contiene(t, str(frase)) for frase in c.get("palabras_clave") or []):
            return "clase", c["id"]

    # 4. Horario
    try:
        cuando = _a_datetime(inicio)
    except Exception:
        cuando = datetime.now()
    for c in cursos:
        if en_horario(c.get("horario") or [], cuando):
            return "clase", c["id"]

    return "reunion", None
