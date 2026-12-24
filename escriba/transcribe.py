"""Transcripción local con faster-whisper.

* `Transcriptor`: envuelve el modelo (carga perezosa y compartida entre hilos). Dispositivo
  automático: CUDA (float16) si hay GPU NVIDIA usable; si no, CPU int8. Si CUDA falla al
  transcribir (p. ej. faltan cuBLAS/cuDNN en Windows) se recarga en CPU y se reintenta.
* `MotorTranscripcion(reunion_id)`: hilo con cola; guarda cada texto con
  `storage.agregar_segmento` y publica `eventos.publicar("segmento", seg)`.
* `transcribir_archivo(ruta)`: importa una grabación (wav/mp3/m4a/...) como reunión.

faster-whisper se importa de forma perezosa (el módulo se puede importar sin tenerlo).
"""
from __future__ import annotations

import difflib
import logging
import queue
import re
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import eventos, idiomas, storage
from .config import settings

log = logging.getLogger(__name__)

SR = 16000

# =====================================================================
#  Filtro de alucinaciones de Whisper
# =====================================================================
# Frases que Whisper suele inventar en silencio/ruido (en varios idiomas), ya normalizadas
# (minúsculas, sin acentos ni puntuación). Se comparan por contención.
_ALUCINACIONES = [
    "gracias por ver el video",
    "gracias por ver",
    "gracias por mirar",
    "gracias por su atencion y hasta la proxima",
    "subtitulos realizados por la comunidad de amara org",
    "subtitulado por la comunidad de amara org",
    "subtitulos por la comunidad de amara org",
    "amara org",
    "subtitulos en espanol",
    "subtitulos hechos por",
    "subtitulado por",
    "subtitulos por",
    "no olvides suscribirte",
    "like y suscribete",
    "suscribete al canal",
    "activa la campanita",
    "nos vemos en el proximo video",
    "hasta el proximo video",
    "transcripcion por",
    "thanks for watching",
    "thank you for watching",
    "please subscribe",
    "subtitles by the amara org community",
    "transcribed by",
    "untertitel im auftrag des zdf",
    "untertitelung des zdf",
    "vielen dank furs zuschauen",
    "vielen dank fur s zuschauen",
    "obrigado por assistir",
    "obrigada por assistir",
    "legendas pela comunidade",
    "inscreva se no canal",
    "merci d avoir regarde",
    "sous titres realises par",
    "sous titrage st 501",
    "sottotitoli creati dalla comunita",
    "grazie per aver guardato",
]
# Textos que son alucinación solo si son el texto completo.
_EXACTAS = {
    "musica", "musica de fondo", "aplausos", "risas", "suscribete", "dale like",
    "subtitulos", "nos vemos en la proxima", "www", "silencio", "sin audio",
    "music", "applause", "laughter", "musik", "applaus", "musique", "applaudissements", "aplauso",
}
# Textos cortos que solo son alucinación si el modelo dudaba de que hubiera voz.
_SOSPECHOSOS_CORTOS = {
    "gracias", "muchas gracias", "adios", "chao", "bye", "you", "thank you", "thanks",
    "ok", "okay", "si", "no", "mmm", "eh", "ah", "um", "hmm", "bueno", "y", "a",
    "danke", "vielen dank", "tschuss", "ja", "nein", "obrigado", "obrigada", "merci", "grazie",
}


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _repetitivo(norm: str) -> bool:
    """Detecta bucles tipo 'gracias gracias gracias…' o la misma frase repetida."""
    palabras = norm.split()
    if len(palabras) >= 6:
        unicas = len(set(palabras))
        if unicas / len(palabras) < 0.25:
            return True
    # misma n-grama (1..6 palabras) repetida 4+ veces seguidas
    for n in range(1, 7):
        if len(palabras) < n * 4:
            break
        for i in range(0, len(palabras) - n * 4 + 1):
            g = palabras[i:i + n]
            if all(palabras[i + k * n:i + (k + 1) * n] == g for k in range(1, 4)):
                return True
    return False


def es_alucinacion(texto: str, no_speech_prob: float = 0.0, avg_logprob: float = 0.0,
                   compression_ratio: float = 1.0) -> bool:
    """True si el texto parece una alucinación típica de Whisper o está vacío."""
    if not texto or not texto.strip():
        return True
    norm = normalizar(texto)
    if not any(c.isalnum() for c in norm):  # letras de cualquier alfabeto
        return True  # solo símbolos: "♪♪", "...", "*"
    if re.fullmatch(r"[\[\(].*[\]\)]", texto.strip()):
        return True  # "[Música]", "(aplausos)"
    if norm in _EXACTAS:
        return True
    t = f" {norm} "
    for frase in _ALUCINACIONES:
        if f" {frase} " in t and len(norm) <= len(frase) + 25:
            # la frase domina el texto (no es una oración larga que la menciona de pasada)
            return True
    if norm in _SOSPECHOSOS_CORTOS and (no_speech_prob > 0.3 or avg_logprob < -0.8):
        return True
    if compression_ratio > 2.4 or _repetitivo(norm):
        return True
    if no_speech_prob > 0.7 and avg_logprob < -0.6:
        return True
    return False


# =====================================================================
#  Modelo (singleton perezoso)
# =====================================================================
_modelo_lock = threading.Lock()
_modelo: Any = None
_modelo_disp: str | None = None
_uso_lock = threading.Lock()  # serializa transcripciones (una GPU/CPU compartida)


def _cuda_disponible() -> bool:
    try:
        import ctranslate2  # type: ignore

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:  # noqa: BLE001
        return False


def _cargar_modelo(forzar_cpu: bool = False) -> tuple[Any, str]:
    global _modelo, _modelo_disp
    with _modelo_lock:
        if _modelo is not None and not (forzar_cpu and _modelo_disp != "cpu"):
            return _modelo, _modelo_disp  # type: ignore[return-value]
        from faster_whisper import WhisperModel  # type: ignore

        pref = (settings.whisper_dispositivo or "auto").lower()
        intentos: list[tuple[str, str]] = []
        if not forzar_cpu and (pref == "cuda" or (pref == "auto" and _cuda_disponible())):
            intentos += [("cuda", "float16"), ("cuda", "int8_float16")]
        intentos.append(("cpu", "int8"))
        ultimo: Exception | None = None
        for disp, ctype in intentos:
            try:
                t = time.time()
                m = WhisperModel(settings.whisper_modelo, device=disp, compute_type=ctype)
                log.info("Whisper '%s' cargado en %s/%s (%.1fs)", settings.whisper_modelo, disp, ctype,
                         time.time() - t)
                _modelo, _modelo_disp = m, disp
                return m, disp
            except Exception as e:  # noqa: BLE001
                ultimo = e
                log.warning("No se pudo cargar Whisper en %s/%s: %s", disp, ctype, e)
        raise RuntimeError(f"No se pudo cargar el modelo de Whisper: {ultimo}")


def dispositivo_whisper() -> str | None:
    """'cuda' | 'cpu' | None (aún no cargado)."""
    return _modelo_disp


def _es_error_cuda(e: Exception) -> bool:
    s = str(e).lower()
    return any(k in s for k in ("cuda", "cublas", "cudnn", "cufft", "gpu"))


class Transcriptor:
    """Transcriptor compartido. `transcribir(audio, idioma) -> [(inicio, fin, texto)]` (segundos
    relativos al inicio del audio). El idioma va en cada llamada (`idiomas.AUTO` = detectarlo)
    porque cada reunión puede tener el suyo."""

    def cargar(self) -> str:
        return _cargar_modelo()[1]

    def _segmentos(self, audio: np.ndarray | str, largo: bool, idioma: str,
                   detector: idiomas.DetectorIdioma | None) -> tuple[list[Any], Any]:
        modelo, disp = _cargar_modelo()
        kwargs = dict(
            language=None if idioma == idiomas.AUTO else idioma,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500},
            beam_size=5 if disp == "cuda" else 2,
            # En vivo no condicionar en el texto previo reduce bucles/alucinaciones.
            condition_on_previous_text=largo,
            no_speech_threshold=0.6,
        )
        with _uso_lock:
            segs, info = modelo.transcribe(audio, **kwargs)
            if idioma == idiomas.AUTO and detector is not None:
                mejor = detector.elegir(info.language, info.language_probability, info.duration_after_vad)
                if mejor != info.language:  # aún no se ha decodificado nada: repetir es barato
                    segs, _ = modelo.transcribe(audio, **{**kwargs, "language": mejor})
            return list(segs), info  # el generador hace el trabajo real aquí; info = lo detectado

    def transcribir_segmentos(self, audio: np.ndarray | str, largo: bool = False,
                              idioma: str = idiomas.AUTO,
                              detector: idiomas.DetectorIdioma | None = None) -> tuple[list[Any], Any]:
        """(segmentos ya filtrados, info de faster-whisper), con fallback CUDA -> CPU."""
        if isinstance(audio, np.ndarray):
            audio = np.ascontiguousarray(audio, dtype=np.float32)
            if audio.size < SR * 0.2:
                return [], None
        try:
            segs, info = self._segmentos(audio, largo, idioma, detector)
        except Exception as e:  # noqa: BLE001
            if _modelo_disp == "cuda" and _es_error_cuda(e):
                eventos.aviso(f"Whisper falló en GPU ({e}); usando CPU (más lento).", "error")
                _cargar_modelo(forzar_cpu=True)
                segs, info = self._segmentos(audio, largo, idioma, detector)
            else:
                raise
        return [s for s in segs if not es_alucinacion(
            s.text, getattr(s, "no_speech_prob", 0.0), getattr(s, "avg_logprob", 0.0),
            getattr(s, "compression_ratio", 1.0))], info

    def transcribir(self, audio: np.ndarray, idioma: str = idiomas.AUTO,
                    detector: idiomas.DetectorIdioma | None = None,
                    hablante: str = "ellos") -> list[tuple[float, float, str]]:
        segs, info = self.transcribir_segmentos(audio, idioma=idioma, detector=detector)
        if segs and detector is not None and idioma == idiomas.AUTO:
            detector.registrar(info.language, info.language_probability, info.duration_after_vad, hablante)
        return [(float(s.start), float(s.end), s.text.strip()) for s in segs]


_transcriptor: Transcriptor | None = None


def transcriptor() -> Transcriptor:
    global _transcriptor
    if _transcriptor is None:
        _transcriptor = Transcriptor()
    return _transcriptor


# =====================================================================
#  Motor en vivo
# =====================================================================
class MotorTranscripcion:
    """Hilo que transcribe bloques de audio de una reunión y los guarda/publica.

    Anti-eco: si no hay audífonos, el micrófono capta lo que suena por los altavoces; un
    segmento "yo" muy parecido (≥ 80 %) a un segmento "ellos" de los últimos ~15 s se descarta.

    `idioma` se puede cambiar con la reunión en marcha. El idioma vigente (elegido o detectado) se
    guarda en `reuniones.idioma`, de donde lo lee brain; `on_idioma` avisa cuando cambia.
    """

    def __init__(self, reunion_id: int, transcriptor_: Transcriptor | None = None,
                 idioma: str | None = None, on_idioma: Callable[[], None] | None = None):
        self.reunion_id = reunion_id
        self._idioma = idiomas.preferido() if idioma is None else idiomas.normalizar(idioma)
        self._detector = idiomas.DetectorIdioma()
        self._on_idioma = on_idioma
        self._idioma_guardado: str | None = None
        self._lock_idioma = threading.Lock()
        self.tr = transcriptor_ or transcriptor()
        self.cola: queue.Queue = queue.Queue()
        self._hilo: threading.Thread | None = None
        self._lock = threading.Lock()
        self._recientes: list[tuple[float, str, str]] = []  # (t_fin, hablante, texto_norm)
        self._aviso_atraso = 0.0
        self.procesados = 0

    # ------------------------------------------------------------ idioma
    @property
    def idioma(self) -> str:
        return self._idioma

    @idioma.setter
    def idioma(self, valor: str) -> None:
        self._idioma = idiomas.normalizar(valor)
        self._sincronizar_idioma()

    @property
    def idioma_actual(self) -> str | None:
        """Código del idioma vigente; None si está en automático y aún no se detecta."""
        return self._detector.actual if self._idioma == idiomas.AUTO else self._idioma

    def _sincronizar_idioma(self, final: bool = False) -> None:
        with self._lock_idioma:
            codigo = self.idioma_actual
            if final and self._idioma == idiomas.AUTO:
                codigo = self._detector.global_  # la minuta va en el idioma de toda la reunión
            if codigo == self._idioma_guardado:
                return
            try:
                storage.actualizar_reunion(self.reunion_id, idioma=codigo)
            except Exception:  # noqa: BLE001 — se reintenta en el siguiente bloque
                log.exception("No se pudo guardar el idioma de la reunión")
                return
            self._idioma_guardado = codigo
        if self._on_idioma and not final:
            self._on_idioma()

    # ------------------------------------------------------------ control
    def iniciar(self) -> None:
        with self._lock:
            if self._hilo and self._hilo.is_alive():
                return
            self._hilo = threading.Thread(target=self._bucle, name=f"whisper-{self.reunion_id}",
                                          daemon=True)
            self._hilo.start()

    def encolar(self, audio: np.ndarray, hablante: str, t_inicio: float) -> None:
        if self._hilo is None:
            self.iniciar()
        self.cola.put((audio, hablante, float(t_inicio)))
        pend = self.cola.qsize()
        if pend > 12 and time.monotonic() - self._aviso_atraso > 120:
            self._aviso_atraso = time.monotonic()
            eventos.aviso(f"La transcripción va atrasada ({pend} bloques en cola). "
                          "Considera un modelo de Whisper más pequeño o usar GPU.", "error")

    def detener(self, esperar: bool = True, timeout: float | None = None) -> None:
        """Termina el hilo. Con `esperar=True` procesa antes todo lo que quede en cola."""
        if not esperar:
            try:
                while True:
                    self.cola.get_nowait()
            except queue.Empty:
                pass
        self.cola.put(None)
        if self._hilo:
            self._hilo.join(timeout=timeout)

    @property
    def pendientes(self) -> int:
        return self.cola.qsize()

    # ------------------------------------------------------------ internos
    def _bucle(self) -> None:
        self._sincronizar_idioma()
        try:
            self.tr.cargar()
        except Exception as e:  # noqa: BLE001
            log.exception("No se pudo cargar Whisper")
            eventos.aviso(f"No se pudo cargar Whisper: {e}", "error")
        while True:
            item = self.cola.get()
            if item is None:
                break
            audio, hablante, t0 = item
            try:
                textos = self.tr.transcribir(audio, self._idioma, self._detector, hablante)
                self._sincronizar_idioma()
                for ini, fin, texto in textos:
                    self._guardar(t0 + ini, t0 + fin, hablante, texto)
                self.procesados += 1
            except Exception as e:  # noqa: BLE001
                log.exception("Error transcribiendo")
                eventos.aviso(f"Error al transcribir: {e}", "error")
        self._sincronizar_idioma(final=True)

    def es_duplicado(self, t_fin: float, hablante: str, texto: str) -> bool:
        norm = normalizar(texto)
        self._recientes = [r for r in self._recientes if t_fin - r[0] < 15.0]
        for t, h, n in self._recientes:
            if h == hablante and n == norm:
                return True  # Whisper repitió exactamente lo mismo
            if hablante == "yo" and h == "ellos" and len(norm) > 8 and \
                    difflib.SequenceMatcher(None, n, norm).ratio() >= 0.8:
                return True  # eco de los altavoces captado por el micrófono
        self._recientes.append((t_fin, hablante, norm))
        return False

    def _guardar(self, t_ini: float, t_fin: float, hablante: str, texto: str) -> None:
        texto = texto.strip()
        if not texto or self.es_duplicado(t_fin, hablante, texto):
            return
        sid = storage.agregar_segmento(self.reunion_id, round(t_ini, 2), round(t_fin, 2), hablante, texto)
        eventos.publicar("segmento", {"id": sid, "reunion_id": self.reunion_id, "t_inicio": round(t_ini, 2),
                                      "t_fin": round(t_fin, 2), "hablante": hablante, "texto": texto})


# =====================================================================
#  Importar grabaciones
# =====================================================================
def transcribir_archivo(ruta: str | Path, titulo: str | None = None, tipo: str = "reunion",
                        curso_id: int | None = None, hablante: str = "ellos",
                        idioma: str | None = None) -> int:
    """Transcribe un archivo de audio/video (wav, mp3, m4a, mp4...) como una reunión nueva.

    Devuelve el `reunion_id`. La decodificación la hace faster-whisper (PyAV), no requiere
    ffmpeg instalado aparte.
    """
    ruta = Path(ruta)
    if not ruta.exists():
        raise FileNotFoundError(ruta)
    idioma = idiomas.preferido() if idioma is None else idiomas.normalizar(idioma)
    from faster_whisper.audio import decode_audio  # type: ignore

    audio = decode_audio(str(ruta), sampling_rate=SR)
    rid = storage.crear_reunion(titulo or ruta.stem, tipo=tipo, plataforma="archivo", curso_id=curso_id)
    eventos.aviso(f"Transcribiendo '{ruta.name}' ({len(audio) / SR / 60:.1f} min)…")
    n = 0
    try:
        segs, info = transcriptor().transcribir_segmentos(audio, largo=True, idioma=idioma)
        if info is not None:
            storage.actualizar_reunion(rid, idioma=info.language)
        for s in segs:
            texto = s.text.strip()
            if texto:
                storage.agregar_segmento(rid, round(float(s.start), 2), round(float(s.end), 2), hablante, texto)
                n += 1
    finally:
        storage.terminar_reunion(rid)
    eventos.aviso(f"Importación lista: {n} segmentos en la reunión #{rid}.")
    return rid
