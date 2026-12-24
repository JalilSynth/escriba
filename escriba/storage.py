"""Almacenamiento en SQLite (un solo archivo: datos/escriba.db).

Todas las funciones abren su propia conexión, así que son seguras de llamar
desde distintos hilos (captura, transcripción, servidor web).
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import Any, Iterator

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS reuniones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    titulo TEXT NOT NULL,
    tipo TEXT NOT NULL DEFAULT 'reunion',      -- entrevista | clase | reunion
    plataforma TEXT,                           -- teams | meet | zoom | otro
    curso_id INTEGER,
    evento_uid TEXT,
    inicio TEXT NOT NULL,
    fin TEXT,
    estado TEXT NOT NULL DEFAULT 'en_curso',   -- en_curso | terminada
    resumen_md TEXT,
    minuta_json TEXT,
    idioma TEXT                                -- código (es, en…); NULL = sin detectar
);
CREATE TABLE IF NOT EXISTS segmentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reunion_id INTEGER NOT NULL,
    t_inicio REAL NOT NULL,
    t_fin REAL NOT NULL,
    hablante TEXT NOT NULL,                    -- yo | ellos
    texto TEXT NOT NULL,
    creado TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS segmentos_fts USING fts5(
    texto, content='segmentos', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS segmentos_ai AFTER INSERT ON segmentos BEGIN
    INSERT INTO segmentos_fts(rowid, texto) VALUES (new.id, new.texto);
END;
CREATE TABLE IF NOT EXISTS copiloto (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reunion_id INTEGER NOT NULL,
    creado TEXT NOT NULL,
    datos_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cursos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT UNIQUE NOT NULL,
    profesor TEXT,
    palabras_clave_json TEXT NOT NULL DEFAULT '[]',
    horario_json TEXT NOT NULL DEFAULT '[]',
    objetivo TEXT
);
CREATE TABLE IF NOT EXISTS tareas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    descripcion TEXT NOT NULL,
    curso_id INTEGER,
    reunion_id INTEGER,
    responsable TEXT,
    fecha_limite TEXT,
    estado TEXT NOT NULL DEFAULT 'pendiente',  -- pendiente | hecha
    creado TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tarjetas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    curso_id INTEGER,
    reunion_id INTEGER,
    pregunta TEXT NOT NULL,
    respuesta TEXT NOT NULL,
    intervalo_dias REAL NOT NULL DEFAULT 1,
    facilidad REAL NOT NULL DEFAULT 2.5,
    siguiente_repaso TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS preparaciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    evento_uid TEXT,
    titulo TEXT NOT NULL,
    inicio TEXT,
    contenido_md TEXT NOT NULL,
    creado TEXT NOT NULL
);
"""


def ahora() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def conectar() -> Iterator[sqlite3.Connection]:
    con = sqlite3.connect(settings.db_path, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init_db() -> None:
    with conectar() as con:
        con.executescript(SCHEMA)
        columnas = {r["name"] for r in con.execute("PRAGMA table_info(reuniones)")}
        if "idioma" not in columnas:  # bases creadas antes de poder elegir idioma
            con.execute("ALTER TABLE reuniones ADD COLUMN idioma TEXT")


def _rows(cur: sqlite3.Cursor) -> list[dict[str, Any]]:
    return [dict(r) for r in cur.fetchall()]


# ---------------------------------------------------------------- reuniones
def crear_reunion(titulo: str, tipo: str = "reunion", plataforma: str | None = None,
                  curso_id: int | None = None, evento_uid: str | None = None) -> int:
    with conectar() as con:
        cur = con.execute(
            "INSERT INTO reuniones(titulo,tipo,plataforma,curso_id,evento_uid,inicio) VALUES (?,?,?,?,?,?)",
            (titulo, tipo, plataforma, curso_id, evento_uid, ahora()),
        )
        return int(cur.lastrowid)


def actualizar_reunion(reunion_id: int, **campos: Any) -> None:
    if not campos:
        return
    cols = ", ".join(f"{k}=?" for k in campos)
    with conectar() as con:
        con.execute(f"UPDATE reuniones SET {cols} WHERE id=?", (*campos.values(), reunion_id))


def terminar_reunion(reunion_id: int) -> None:
    actualizar_reunion(reunion_id, fin=ahora(), estado="terminada")


def obtener_reunion(reunion_id: int) -> dict[str, Any] | None:
    with conectar() as con:
        r = con.execute("SELECT * FROM reuniones WHERE id=?", (reunion_id,)).fetchone()
        return dict(r) if r else None


def listar_reuniones(limite: int = 50, tipo: str | None = None,
                     curso_id: int | None = None) -> list[dict[str, Any]]:
    q, p = "SELECT * FROM reuniones WHERE 1=1", []
    if tipo:
        q += " AND tipo=?"; p.append(tipo)
    if curso_id is not None:
        q += " AND curso_id=?"; p.append(curso_id)
    q += " ORDER BY inicio DESC LIMIT ?"; p.append(limite)
    with conectar() as con:
        return _rows(con.execute(q, p))


def reunion_en_curso() -> dict[str, Any] | None:
    with conectar() as con:
        r = con.execute("SELECT * FROM reuniones WHERE estado='en_curso' ORDER BY inicio DESC LIMIT 1").fetchone()
        return dict(r) if r else None


# ---------------------------------------------------------------- segmentos
def agregar_segmento(reunion_id: int, t_inicio: float, t_fin: float, hablante: str, texto: str) -> int:
    with conectar() as con:
        cur = con.execute(
            "INSERT INTO segmentos(reunion_id,t_inicio,t_fin,hablante,texto,creado) VALUES (?,?,?,?,?,?)",
            (reunion_id, t_inicio, t_fin, hablante, texto, ahora()),
        )
        return int(cur.lastrowid)


def segmentos(reunion_id: int, desde_id: int = 0) -> list[dict[str, Any]]:
    with conectar() as con:
        return _rows(con.execute(
            "SELECT * FROM segmentos WHERE reunion_id=? AND id>? ORDER BY t_inicio, id",
            (reunion_id, desde_id)))


def transcripcion_texto(reunion_id: int, ultimos_segundos: float | None = None) -> str:
    """Transcripción como texto plano: '[mm:ss] Yo: ...' / '[mm:ss] Ellos: ...'."""
    segs = segmentos(reunion_id)
    if ultimos_segundos is not None and segs:
        limite = segs[-1]["t_fin"] - ultimos_segundos
        segs = [s for s in segs if s["t_fin"] >= limite]
    lineas = []
    for s in segs:
        m, sec = divmod(int(s["t_inicio"]), 60)
        quien = "Yo" if s["hablante"] == "yo" else "Ellos"
        lineas.append(f"[{m:02d}:{sec:02d}] {quien}: {s['texto']}")
    return "\n".join(lineas)


def buscar(texto: str, limite: int = 30) -> list[dict[str, Any]]:
    """Búsqueda de texto completo en todas las transcripciones."""
    with conectar() as con:
        return _rows(con.execute(
            """SELECT s.*, r.titulo, r.inicio AS reunion_inicio
               FROM segmentos_fts f JOIN segmentos s ON s.id=f.rowid
               JOIN reuniones r ON r.id=s.reunion_id
               WHERE segmentos_fts MATCH ? ORDER BY rank LIMIT ?""",
            (texto, limite)))


# ---------------------------------------------------------------- copiloto
def guardar_copiloto(reunion_id: int, datos: dict[str, Any]) -> int:
    with conectar() as con:
        cur = con.execute("INSERT INTO copiloto(reunion_id,creado,datos_json) VALUES (?,?,?)",
                          (reunion_id, ahora(), json.dumps(datos, ensure_ascii=False)))
        return int(cur.lastrowid)


def ultimo_copiloto(reunion_id: int) -> dict[str, Any] | None:
    with conectar() as con:
        r = con.execute("SELECT datos_json FROM copiloto WHERE reunion_id=? ORDER BY id DESC LIMIT 1",
                        (reunion_id,)).fetchone()
        return json.loads(r["datos_json"]) if r else None


def historial_copiloto(reunion_id: int) -> list[dict[str, Any]]:
    """Sugerencias y respuestas de toda la reunión, de la más antigua a la más reciente."""
    with conectar() as con:
        filas = _rows(con.execute("SELECT id,creado,datos_json FROM copiloto WHERE reunion_id=? ORDER BY id",
                                  (reunion_id,)))
    historial = []
    for f in filas:
        datos = json.loads(f["datos_json"])
        historial.append({"copiloto_id": f["id"], "creado": f["creado"],
                          "preguntas_para_mi": datos.get("preguntas_para_mi") or [],
                          "sugerencias_participacion": datos.get("sugerencias_participacion") or []})
    return historial


# ---------------------------------------------------------------- cursos
def upsert_curso(nombre: str, profesor: str | None = None, palabras_clave: list[str] | None = None,
                 horario: list[dict] | None = None, objetivo: str | None = None) -> int:
    with conectar() as con:
        con.execute(
            """INSERT INTO cursos(nombre,profesor,palabras_clave_json,horario_json,objetivo)
               VALUES (?,?,?,?,?)
               ON CONFLICT(nombre) DO UPDATE SET profesor=excluded.profesor,
                 palabras_clave_json=excluded.palabras_clave_json,
                 horario_json=excluded.horario_json, objetivo=excluded.objetivo""",
            (nombre, profesor, json.dumps(palabras_clave or [], ensure_ascii=False),
             json.dumps(horario or [], ensure_ascii=False), objetivo))
        return int(con.execute("SELECT id FROM cursos WHERE nombre=?", (nombre,)).fetchone()["id"])


def listar_cursos() -> list[dict[str, Any]]:
    with conectar() as con:
        cursos = _rows(con.execute("SELECT * FROM cursos ORDER BY nombre"))
    for c in cursos:
        c["palabras_clave"] = json.loads(c.pop("palabras_clave_json"))
        c["horario"] = json.loads(c.pop("horario_json"))
    return cursos


# ---------------------------------------------------------------- tareas
def agregar_tarea(descripcion: str, curso_id: int | None = None, reunion_id: int | None = None,
                  responsable: str | None = None, fecha_limite: str | None = None) -> int:
    with conectar() as con:
        cur = con.execute(
            "INSERT INTO tareas(descripcion,curso_id,reunion_id,responsable,fecha_limite,creado) VALUES (?,?,?,?,?,?)",
            (descripcion, curso_id, reunion_id, responsable, fecha_limite, ahora()))
        return int(cur.lastrowid)


def listar_tareas(estado: str | None = "pendiente", curso_id: int | None = None) -> list[dict[str, Any]]:
    q, p = "SELECT * FROM tareas WHERE 1=1", []
    if estado:
        q += " AND estado=?"; p.append(estado)
    if curso_id is not None:
        q += " AND curso_id=?"; p.append(curso_id)
    q += " ORDER BY fecha_limite IS NULL, fecha_limite, id"
    with conectar() as con:
        return _rows(con.execute(q, p))


def marcar_tarea(tarea_id: int, estado: str = "hecha") -> None:
    with conectar() as con:
        con.execute("UPDATE tareas SET estado=? WHERE id=?", (estado, tarea_id))


# ---------------------------------------------------------------- tarjetas (repaso espaciado SM-2 simple)
def agregar_tarjeta(pregunta: str, respuesta: str, curso_id: int | None = None,
                    reunion_id: int | None = None) -> int:
    with conectar() as con:
        cur = con.execute(
            "INSERT INTO tarjetas(curso_id,reunion_id,pregunta,respuesta,siguiente_repaso) VALUES (?,?,?,?,?)",
            (curso_id, reunion_id, pregunta, respuesta, date.today().isoformat()))
        return int(cur.lastrowid)


def tarjetas_para_hoy(curso_id: int | None = None, limite: int = 30) -> list[dict[str, Any]]:
    q, p = "SELECT * FROM tarjetas WHERE siguiente_repaso<=?", [date.today().isoformat()]
    if curso_id is not None:
        q += " AND curso_id=?"; p.append(curso_id)
    q += " ORDER BY siguiente_repaso LIMIT ?"; p.append(limite)
    with conectar() as con:
        return _rows(con.execute(q, p))


def calificar_tarjeta(tarjeta_id: int, calidad: int) -> None:
    """calidad 0-5 (0 = no me la sé, 5 = perfecta)."""
    with conectar() as con:
        t = con.execute("SELECT * FROM tarjetas WHERE id=?", (tarjeta_id,)).fetchone()
        if not t:
            return
        fac = max(1.3, t["facilidad"] + 0.1 - (5 - calidad) * (0.08 + (5 - calidad) * 0.02))
        intervalo = 1 if calidad < 3 else max(1.0, t["intervalo_dias"] * fac)
        sig = (date.today() + timedelta(days=round(intervalo))).isoformat()
        con.execute("UPDATE tarjetas SET facilidad=?, intervalo_dias=?, siguiente_repaso=? WHERE id=?",
                    (fac, intervalo, sig, tarjeta_id))


# ---------------------------------------------------------------- preparaciones
def guardar_preparacion(titulo: str, contenido_md: str, evento_uid: str | None = None,
                        inicio: str | None = None) -> int:
    with conectar() as con:
        cur = con.execute(
            "INSERT INTO preparaciones(evento_uid,titulo,inicio,contenido_md,creado) VALUES (?,?,?,?,?)",
            (evento_uid, titulo, inicio, contenido_md, ahora()))
        return int(cur.lastrowid)


def preparacion_de_evento(evento_uid: str) -> dict[str, Any] | None:
    with conectar() as con:
        r = con.execute("SELECT * FROM preparaciones WHERE evento_uid=? ORDER BY id DESC LIMIT 1",
                        (evento_uid,)).fetchone()
        return dict(r) if r else None


def listar_preparaciones(limite: int = 30) -> list[dict[str, Any]]:
    with conectar() as con:
        return _rows(con.execute("SELECT * FROM preparaciones ORDER BY id DESC LIMIT ?", (limite,)))


init_db()
