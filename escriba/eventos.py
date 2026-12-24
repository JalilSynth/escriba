"""Bus de eventos en memoria (pub/sub) entre hilos.

Los productores (captura, transcripción, copiloto) llaman `publicar(tipo, datos)`.
El servidor web se suscribe con `suscribir()` y reenvía todo por WebSocket.

Tipos de evento usados en el proyecto:
  estado       {"grabando": bool, "reunion": dict|None, "modo": str}
  segmento     dict de storage.segmentos (id, reunion_id, t_inicio, t_fin, hablante, texto)
  copiloto     dict devuelto por brain.copiloto_en_vivo (+ "reunion_id", "copiloto_id")
  resumen      {"reunion_id", "minutos", "markdown"}
  respuesta    {"pregunta", "markdown"}
  minuta       {"reunion_id", "markdown"}
  preparacion  {"titulo", "markdown"}
  aviso        {"nivel": "info"|"error", "texto"}
"""
from __future__ import annotations

import queue
import threading
from typing import Any

_lock = threading.Lock()
_suscriptores: list[queue.Queue] = []


def suscribir(maximo: int = 1000) -> queue.Queue:
    q: queue.Queue = queue.Queue(maxsize=maximo)
    with _lock:
        _suscriptores.append(q)
    return q


def desuscribir(q: queue.Queue) -> None:
    with _lock:
        if q in _suscriptores:
            _suscriptores.remove(q)


def publicar(tipo: str, datos: Any) -> None:
    evento = {"tipo": tipo, "datos": datos}
    with _lock:
        subs = list(_suscriptores)
    for q in subs:
        try:
            q.put_nowait(evento)
        except queue.Full:
            pass


def aviso(texto: str, nivel: str = "info") -> None:
    publicar("aviso", {"nivel": nivel, "texto": texto})
