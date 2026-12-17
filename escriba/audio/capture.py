"""Captura de audio para Escriba.

Dos fuentes independientes:
  * Sistema ("ellos"): WASAPI loopback del dispositivo de salida predeterminado con
    `pyaudiowpatch`. Graba lo que suena por altavoces O audífonos (es el dispositivo de
    salida predeterminado de Windows, sea cual sea), así que funciona con audífonos.
  * Micrófono ("yo"): `sounddevice` (micrófono predeterminado o `settings.microfono_nombre`).

Cada fuente pasa por:  mezcla a mono -> remuestreo continuo a 16 kHz (sin clics entre
bloques) -> segmentador con VAD por energía que corta bloques de ~`settings.chunk_segundos`
en un silencio (para no partir palabras) y descarta bloques casi silenciosos -> `on_chunk`.

Sobre el eco: si el usuario NO usa audífonos, el micrófono también capta lo que sale por
los altavoces, así que la voz de "ellos" puede aparecer además como "yo". Es aceptable:
el `MotorTranscripcion` descarta segmentos de "yo" casi idénticos a un segmento reciente de
"ellos" (ver transcribe.py). Con audífonos no hay eco.

Robustez: si el loopback falla o cambia el dispositivo predeterminado (p. ej. se conectan
audífonos Bluetooth), se publica `eventos.aviso` y se reintenta en segundo plano; el
micrófono sigue funcionando de forma independiente (y viceversa).

Todos los imports específicos (pyaudiowpatch, sounddevice, pycaw) son perezosos, para que
este módulo se pueda importar en Linux.
"""
from __future__ import annotations

import logging
import math
import queue
import threading
import time
from math import gcd
from typing import Any, Callable

import numpy as np

from .. import eventos
from ..config import settings

log = logging.getLogger(__name__)

SR_DESTINO = 16000

OnChunk = Callable[[np.ndarray, str, float], None]


# =====================================================================
#  Utilidades de señal (puras, probables con numpy)
# =====================================================================
def a_mono(datos: np.ndarray, canales: int = 1) -> np.ndarray:
    """Convierte bytes/arrays int16 o float a float32 mono en [-1, 1]."""
    x = np.asarray(datos)
    if x.dtype == np.int16:
        x = x.astype(np.float32) / 32768.0
    elif x.dtype == np.int32:
        x = x.astype(np.float32) / 2147483648.0
    else:
        x = x.astype(np.float32, copy=False)
    if x.ndim == 1 and canales > 1:
        n = (x.size // canales) * canales
        x = x[:n].reshape(-1, canales)
    if x.ndim == 2:
        x = x.mean(axis=1) if x.shape[1] > 1 else x[:, 0]
    return np.ascontiguousarray(x, dtype=np.float32)


def rms_por_marco(audio: np.ndarray, marco: int) -> np.ndarray:
    """RMS de cada marco consecutivo de `marco` muestras (se ignora la cola incompleta)."""
    n = audio.size // marco
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    m = audio[: n * marco].reshape(n, marco)
    return np.sqrt(np.mean(m * m, axis=1) + 1e-12).astype(np.float32)


class Remuestreador:
    """Remuestreo polifásico en flujo continuo (overlap-save sobre `resample_poly`).

    Remuestrear cada bloquecito del callback por separado mete artefactos en los bordes;
    aquí se conserva contexto entre llamadas para que la salida sea continua.
    La salida va retrasada `pad` muestras de entrada (unos pocos ms).
    """

    def __init__(self, sr_origen: int, sr_destino: int = SR_DESTINO):
        self.sr_origen = int(sr_origen)
        self.sr_destino = int(sr_destino)
        g = gcd(self.sr_origen, self.sr_destino)
        self.up = self.sr_destino // g
        self.down = self.sr_origen // g
        self.identidad = self.up == self.down
        # Semilongitud del filtro de resample_poly en muestras de entrada (~10*max/up) + margen.
        necesario = math.ceil(10 * max(self.up, self.down) / self.up) + 8
        self.pad = self.down * math.ceil(necesario / self.down)
        self._hist = np.zeros(self.pad, dtype=np.float32)   # contexto ya emitido
        self._pend = np.zeros(0, dtype=np.float32)          # entrada aún sin emitir

    @property
    def retraso_s(self) -> float:
        return 0.0 if self.identidad else self.pad / self.sr_origen

    def procesar(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        if self.identidad:
            return x
        from scipy.signal import resample_poly

        self._pend = np.concatenate([self._pend, x])
        buf = np.concatenate([self._hist, self._pend])
        # Longitud procesable: múltiplo de `down` y con `pad` de mirada hacia adelante.
        L = (buf.size // self.down) * self.down
        if L < 2 * self.pad + self.down:
            return np.zeros(0, dtype=np.float32)
        y = resample_poly(buf[:L], self.up, self.down).astype(np.float32)
        ini = self.pad * self.up // self.down
        fin = (L - self.pad) * self.up // self.down
        salida = y[ini:fin]
        # Lo siguiente a emitir empieza en buf[L - pad]; guardamos pad de contexto antes.
        nuevo_hist_ini = L - 2 * self.pad
        self._hist = buf[nuevo_hist_ini: L - self.pad].copy()
        self._pend = buf[L - self.pad:].copy()
        return salida


class Segmentador:
    """Acumula audio de 16 kHz y lo corta en bloques de ~chunk_s segundos en un silencio.

    * `agregar(audio, t_fin)` → lista de (bloque, t_inicio). `t_fin` es el tiempo (s desde
      el inicio de la reunión) de la última muestra de `audio`.
    * Busca cortes en silencios (racha de marcos con RMS bajo) entre `min_s` y el tamaño
      actual; si no hay silencio y se llega a `max_s`, corta en el marco más silencioso.
    * Si entre dos entradas hay un hueco (el loopback WASAPI no entrega nada cuando no suena
      nada), se emite lo acumulado y se reinicia la referencia de tiempo.
    * Descarta bloques con menos de `min_voz_s` segundos de voz (VAD por energía).
    """

    def __init__(self, sr: int = SR_DESTINO, chunk_s: float | None = None,
                 umbral_rms: float = 0.006, marco_ms: int = 30, min_voz_s: float = 0.3,
                 silencio_min_ms: int = 240, hueco_s: float = 0.6):
        self.sr = sr
        self.chunk_s = float(chunk_s or settings.chunk_segundos or 8.0)
        self.min_s = max(1.0, self.chunk_s * 0.5)
        self.max_s = self.chunk_s * 1.6
        self.umbral_rms = umbral_rms
        self.marco = int(sr * marco_ms / 1000)
        self.min_voz_s = min_voz_s
        self.silencio_marcos = max(1, int(silencio_min_ms / marco_ms))
        self.hueco_s = hueco_s
        self.piso_ruido = 0.0          # estimación adaptativa del ruido de fondo
        self._buf: list[np.ndarray] = []
        self._n = 0
        self._t0: float | None = None  # tiempo de la primera muestra del buffer
        self.descartados = 0

    # ------------------------------------------------------------ estado
    @property
    def duracion(self) -> float:
        return self._n / self.sr

    @property
    def t_fin_buffer(self) -> float | None:
        return None if self._t0 is None else self._t0 + self._n / self.sr

    def _umbral(self) -> float:
        return max(self.umbral_rms, 2.5 * self.piso_ruido)

    def _concat(self) -> np.ndarray:
        if len(self._buf) > 1:
            self._buf = [np.concatenate(self._buf)]
        return self._buf[0] if self._buf else np.zeros(0, dtype=np.float32)

    # ------------------------------------------------------------ API
    def agregar(self, audio: np.ndarray, t_fin: float) -> list[tuple[np.ndarray, float]]:
        salida: list[tuple[np.ndarray, float]] = []
        audio = np.asarray(audio, dtype=np.float32)
        if audio.size == 0:
            return salida
        t_ini_audio = t_fin - audio.size / self.sr
        if self._t0 is not None and t_ini_audio - self.t_fin_buffer > self.hueco_s:
            salida.extend(self.vaciar())
        if self._t0 is None:
            self._t0 = t_ini_audio
        self._buf.append(audio)
        self._n += audio.size
        while self.duracion >= self.chunk_s:
            corte = self._buscar_corte()
            if corte is None:
                break
            salida.extend(self._emitir(corte))
        return salida

    def revisar_inactividad(self, t_ahora: float, max_inactivo_s: float = 1.2) -> list[tuple[np.ndarray, float]]:
        """Emite lo acumulado si no llega audio desde hace rato (silencio del loopback)."""
        fin = self.t_fin_buffer
        if fin is not None and t_ahora - fin > max_inactivo_s:
            return self.vaciar()
        return []

    def vaciar(self) -> list[tuple[np.ndarray, float]]:
        if self._n == 0:
            self._buf, self._t0 = [], None
            return []
        return self._emitir(self._n)

    # ------------------------------------------------------------ internos
    def _buscar_corte(self) -> int | None:
        audio = self._concat()
        rms = rms_por_marco(audio, self.marco)
        if rms.size == 0:
            return None
        umbral = self._umbral()
        i_min = int(self.min_s * self.sr) // self.marco
        silencio = rms < umbral
        # Rachas de silencio dentro de [min_s, final]
        mejor: tuple[int, int] | None = None  # (longitud, centro)
        i = i_min
        while i < rms.size:
            if silencio[i]:
                j = i
                while j < rms.size and silencio[j]:
                    j += 1
                largo = j - i
                if largo >= self.silencio_marcos and (mejor is None or largo >= mejor[0]):
                    mejor = (largo, (i + j) // 2)
                i = j
            else:
                i += 1
        if mejor is not None:
            return mejor[1] * self.marco
        if self.duracion >= self.max_s:
            # Sin silencio claro: cortar en el marco más tranquilo entre min_s y max_s.
            i_max = min(rms.size, int(self.max_s * self.sr) // self.marco)
            k = i_min + int(np.argmin(rms[i_min:i_max])) if i_max > i_min else rms.size - 1
            return max(self.marco, (k + 1) * self.marco - self.marco // 2)
        return None

    def _emitir(self, corte: int) -> list[tuple[np.ndarray, float]]:
        audio = self._concat()
        corte = int(min(max(corte, 1), audio.size))
        bloque, resto = audio[:corte], audio[corte:]
        t_ini = self._t0 if self._t0 is not None else 0.0
        if resto.size:
            self._buf = [resto.copy()]
            self._n = resto.size
            self._t0 = t_ini + corte / self.sr
        else:
            self._buf, self._n, self._t0 = [], 0, None
        if self.tiene_voz(bloque):
            return [(bloque.copy(), float(t_ini))]
        self.descartados += 1
        return []

    def tiene_voz(self, bloque: np.ndarray) -> bool:
        rms = rms_por_marco(bloque, self.marco)
        if rms.size == 0:
            return False
        # Piso de ruido adaptativo (micrófonos con ruido de fondo). Solo baja rápido o sube
        # muy lento, para que un bloque de habla continua no lo infle; con tope de 0.02.
        p10 = float(np.percentile(rms, 10))
        if self.piso_ruido == 0 or p10 < self.piso_ruido:
            self.piso_ruido = p10
        else:
            self.piso_ruido = min(p10, self.piso_ruido * 1.1)
        self.piso_ruido = min(self.piso_ruido, 0.02)
        voz = float(np.sum(rms > self._umbral())) * self.marco / self.sr
        return voz >= self.min_voz_s


# =====================================================================
#  Procesador por fuente (hilo: remuestreo + segmentación + callback)
# =====================================================================
class _Procesador:
    def __init__(self, hablante: str, on_chunk: OnChunk, reloj: Callable[[], float]):
        self.hablante = hablante
        self.on_chunk = on_chunk
        self.reloj = reloj
        self.cola: queue.Queue = queue.Queue(maxsize=2000)
        self.seg = Segmentador()
        self._rem: Remuestreador | None = None
        self._hilo: threading.Thread | None = None
        self._activo = False
        self.ultimo_dato = 0.0   # reloj de la última entrada (para vigilar la fuente)

    def iniciar(self) -> None:
        self._activo = True
        self._hilo = threading.Thread(target=self._bucle, name=f"audio-{self.hablante}", daemon=True)
        self._hilo.start()

    def alimentar(self, mono: np.ndarray, sr: int) -> None:
        """Llamado desde el callback de audio: rápido, solo encola."""
        t = self.reloj()
        self.ultimo_dato = t
        try:
            self.cola.put_nowait((mono, int(sr), t))
        except queue.Full:
            pass  # si el hilo se atrasa mucho, perder audio es mejor que bloquear el driver

    def detener(self) -> None:
        self._activo = False
        self.cola.put(None)
        if self._hilo:
            self._hilo.join(timeout=5)

    def _entregar(self, bloques: list[tuple[np.ndarray, float]]) -> None:
        for audio, t_ini in bloques:
            try:
                self.on_chunk(audio, self.hablante, max(0.0, t_ini))
            except Exception as e:  # noqa: BLE001
                log.exception("Error en on_chunk (%s)", self.hablante)
                eventos.aviso(f"Error procesando audio ({self.hablante}): {e}", "error")

    def _bucle(self) -> None:
        while True:
            try:
                item = self.cola.get(timeout=0.4)
            except queue.Empty:
                self._entregar(self.seg.revisar_inactividad(self.reloj()))
                continue
            if item is None:
                break
            mono, sr, t = item
            try:
                if self._rem is None or self._rem.sr_origen != sr:
                    # Cambió el dispositivo/sample rate: cerrar lo pendiente y reiniciar.
                    self._entregar(self.seg.vaciar())
                    self._rem = Remuestreador(sr, SR_DESTINO)
                y = self._rem.procesar(mono)
                if y.size:
                    self._entregar(self.seg.agregar(y, t - self._rem.retraso_s))
            except Exception as e:  # noqa: BLE001
                log.exception("Error en el procesador de audio")
                eventos.aviso(f"Error de audio ({self.hablante}): {e}", "error")
        self._entregar(self.seg.vaciar())


# =====================================================================
#  Fuentes específicas
# =====================================================================
def _id_salida_predeterminada() -> str | None:
    """Id del dispositivo de salida predeterminado vía pycaw (opcional). None si no se puede."""
    try:
        import comtypes  # type: ignore
        from pycaw.pycaw import AudioUtilities  # type: ignore

        try:
            comtypes.CoInitialize()
        except Exception:  # noqa: BLE001
            pass
        dev = AudioUtilities.GetSpeakers()
        did = getattr(dev, "id", None)
        if did is None and hasattr(dev, "GetId"):
            did = dev.GetId()
        return str(did) if did else None
    except Exception:  # noqa: BLE001
        return None


def _buscar_loopback(p: Any, pyaudio: Any) -> dict:
    """Dispositivo loopback correspondiente a la salida WASAPI predeterminada."""
    try:
        return p.get_default_wasapi_loopback()
    except Exception:  # noqa: BLE001
        pass
    wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
    salida = p.get_device_info_by_index(wasapi["defaultOutputDevice"])
    if salida.get("isLoopbackDevice"):
        return salida
    for lb in p.get_loopback_device_info_generator():
        if salida["name"] in lb["name"]:
            return lb
    raise RuntimeError(f"No se encontró dispositivo loopback para '{salida['name']}'")


class _FuenteSistema:
    """WASAPI loopback con pyaudiowpatch, con reconexión automática."""

    REINTENTO_S = 10.0
    INACTIVO_REABRIR_S = 20.0  # sin datos tanto tiempo: reabrir por si cambió la salida

    def __init__(self, proc: _Procesador):
        self.proc = proc
        self._activo = False
        self._hilo: threading.Thread | None = None
        self.dispositivo: str | None = None
        self.ok = False

    def iniciar(self) -> None:
        self._activo = True
        self._hilo = threading.Thread(target=self._vigilar, name="loopback", daemon=True)
        self._hilo.start()

    def detener(self) -> None:
        self._activo = False
        if self._hilo:
            self._hilo.join(timeout=5)

    def _abrir(self):
        import pyaudiowpatch as pyaudio  # type: ignore

        p = pyaudio.PyAudio()
        try:
            info = _buscar_loopback(p, pyaudio)
            sr = int(info["defaultSampleRate"])
            canales = max(1, int(info.get("maxInputChannels") or 2))
            proc = self.proc

            def cb(in_data, frame_count, time_info, status):  # noqa: ARG001
                try:
                    datos = np.frombuffer(in_data, dtype=np.int16)
                    proc.alimentar(a_mono(datos, canales), sr)
                except Exception:  # noqa: BLE001
                    pass
                return (None, pyaudio.paContinue)

            stream = p.open(format=pyaudio.paInt16, channels=canales, rate=sr, input=True,
                            input_device_index=int(info["index"]),
                            frames_per_buffer=int(sr * 0.05), stream_callback=cb)
            stream.start_stream()
            return p, stream, f"{info['name']} ({sr} Hz, {canales} canales)"
        except Exception:
            p.terminate()
            raise

    @staticmethod
    def _cerrar(p, stream) -> None:
        for f in (lambda: stream.stop_stream(), lambda: stream.close(), lambda: p.terminate()):
            try:
                f()
            except Exception:  # noqa: BLE001
                pass

    def _vigilar(self) -> None:
        p = stream = None
        id_pred = None
        fallos = 0
        abierto_en = 0.0
        ultimo_chequeo = 0.0
        while self._activo:
            if stream is None:
                try:
                    p, stream, self.dispositivo = self._abrir()
                    id_pred = _id_salida_predeterminada()
                    abierto_en = time.monotonic()
                    if fallos:
                        eventos.aviso(f"Audio del sistema recuperado: {self.dispositivo}")
                    log.info("Loopback abierto: %s", self.dispositivo)
                    self.ok, fallos = True, 0
                except Exception as e:  # noqa: BLE001
                    self.ok = False
                    if fallos == 0:
                        eventos.aviso(
                            f"No se pudo capturar el audio del sistema ({e}). "
                            "Sigo solo con el micrófono y reintento en segundo plano.", "error")
                    fallos += 1
                    p = stream = None
                    self._dormir(self.REINTENTO_S)
                    continue
            self._dormir(1.0)
            ahora = time.monotonic()
            if ahora - ultimo_chequeo < 3.0:
                continue
            ultimo_chequeo = ahora
            motivo = None
            try:
                if not stream.is_active():
                    motivo = "el flujo de loopback se detuvo"
            except Exception as e:  # noqa: BLE001
                motivo = f"error del flujo ({e})"
            nuevo_id = _id_salida_predeterminada() if motivo is None else None
            if motivo is None and nuevo_id and id_pred and nuevo_id != id_pred:
                motivo = "cambió el dispositivo de salida predeterminado"
            # El loopback WASAPI no entrega datos cuando no suena nada; si lleva mucho sin
            # datos se reabre (barato) por si cambió la salida y no tenemos pycaw.
            sin_datos = ahora - max(abierto_en, self._ultimo_dato_monotonic())
            if motivo is None and nuevo_id is None and sin_datos > self.INACTIVO_REABRIR_S:
                motivo = "reapertura preventiva"
            if motivo:
                self._cerrar(p, stream)
                p = stream = None
                if motivo != "reapertura preventiva":
                    eventos.aviso(f"Audio del sistema: {motivo}; reconectando…")
        if stream is not None:
            self._cerrar(p, stream)
        self.ok = False

    def _ultimo_dato_monotonic(self) -> float:
        # proc.ultimo_dato usa el reloj de la reunión; lo convertimos a monotonic.
        return self.proc.ultimo_dato + (time.monotonic() - self.proc.reloj())

    def _dormir(self, s: float) -> None:
        fin = time.monotonic() + s
        while self._activo and time.monotonic() < fin:
            time.sleep(0.2)


class _FuenteMicrofono:
    """Micrófono con sounddevice, con reconexión si el dispositivo desaparece."""

    REINTENTO_S = 10.0

    def __init__(self, proc: _Procesador, dispositivo: str | int | None = None):
        self.proc = proc
        self.dispositivo_pedido = dispositivo
        self._activo = False
        self._hilo: threading.Thread | None = None
        self.dispositivo: str | None = None
        self.ok = False
        self._error_flujo = False

    def iniciar(self) -> None:
        self._activo = True
        self._hilo = threading.Thread(target=self._vigilar, name="microfono", daemon=True)
        self._hilo.start()

    def detener(self) -> None:
        self._activo = False
        if self._hilo:
            self._hilo.join(timeout=5)

    def _abrir(self, refrescar: bool):
        import sounddevice as sd  # type: ignore

        if refrescar:
            try:  # refresca la lista de dispositivos de PortAudio
                sd._terminate()
                sd._initialize()
            except Exception:  # noqa: BLE001
                pass
        info = sd.query_devices(self.dispositivo_pedido, "input")
        sr = int(info["default_samplerate"])
        proc = self.proc
        ultimo_error: Exception | None = None
        for canales in sorted({1, max(1, int(info["max_input_channels"]))}):
            def cb(indata, frames, time_info, status, _c=canales):  # noqa: ARG001
                proc.alimentar(a_mono(indata, _c), sr)

            try:
                st = sd.InputStream(device=self.dispositivo_pedido, channels=canales, samplerate=sr,
                                    dtype="float32", blocksize=int(sr * 0.05), callback=cb,
                                    finished_callback=self._al_terminar)
                st.start()
                return st, f"{info['name']} ({sr} Hz, {canales} canales)"
            except Exception as e:  # noqa: BLE001
                ultimo_error = e
        raise RuntimeError(str(ultimo_error))

    def _al_terminar(self) -> None:
        self._error_flujo = True

    def _vigilar(self) -> None:
        st = None
        fallos = 0
        while self._activo:
            if st is None:
                try:
                    self._error_flujo = False
                    st, self.dispositivo = self._abrir(refrescar=fallos > 0)
                    if fallos:
                        eventos.aviso(f"Micrófono recuperado: {self.dispositivo}")
                    log.info("Micrófono abierto: %s", self.dispositivo)
                    self.ok, fallos = True, 0
                except Exception as e:  # noqa: BLE001
                    self.ok = False
                    if fallos == 0:
                        eventos.aviso(f"No se pudo abrir el micrófono ({e}). Reintento en segundo plano.",
                                      "error")
                    fallos += 1
                    st = None
                    self._dormir(self.REINTENTO_S)
                    continue
            self._dormir(1.0)
            if self._activo and (self._error_flujo or not st.active):
                eventos.aviso("El micrófono se desconectó; reconectando…", "error")
                try:
                    st.close()
                except Exception:  # noqa: BLE001
                    pass
                st, fallos = None, 1
        if st is not None:
            try:
                st.stop()
                st.close()
            except Exception:  # noqa: BLE001
                pass
        self.ok = False

    def _dormir(self, s: float) -> None:
        fin = time.monotonic() + s
        while self._activo and time.monotonic() < fin:
            time.sleep(0.2)


# =====================================================================
#  API pública
# =====================================================================
class CapturaAudio:
    """Captura sistema ("ellos") y micrófono ("yo") y entrega bloques de 16 kHz mono.

    `on_chunk(audio: np.ndarray float32, hablante: "yo"|"ellos", t_inicio: float)` donde
    `t_inicio` son segundos desde `iniciar()` (o desde `t0`, un `time.monotonic()` dado).
    Se llama desde hilos internos: debe ser rápido (p. ej. encolar).
    """

    def __init__(self, on_chunk: OnChunk, t0: float | None = None,
                 capturar_sistema: bool | None = None, capturar_microfono: bool | None = None,
                 microfono: str | int | None = None):
        self.on_chunk = on_chunk
        self._t0 = t0
        self.capturar_sistema = settings.capturar_sistema if capturar_sistema is None else capturar_sistema
        self.capturar_microfono = settings.capturar_microfono if capturar_microfono is None else capturar_microfono
        self.microfono = settings.microfono_nombre if microfono is None else microfono
        self._procs: list[_Procesador] = []
        self._fuentes: list[Any] = []
        self._lock = threading.Lock()
        self.activa = False

    def tiempo(self) -> float:
        """Segundos desde el inicio de la captura/reunión."""
        return time.monotonic() - (self._t0 or time.monotonic())

    def iniciar(self) -> None:
        with self._lock:
            if self.activa:
                return
            if self._t0 is None:
                self._t0 = time.monotonic()
            if self.capturar_sistema:
                p = _Procesador("ellos", self.on_chunk, self.tiempo)
                self._procs.append(p)
                self._fuentes.append(_FuenteSistema(p))
            if self.capturar_microfono:
                p = _Procesador("yo", self.on_chunk, self.tiempo)
                self._procs.append(p)
                self._fuentes.append(_FuenteMicrofono(p, self.microfono))
            for p in self._procs:
                p.iniciar()
            for f in self._fuentes:
                f.iniciar()
            self.activa = True
            if not self._fuentes:
                eventos.aviso("Captura desactivada en la configuración (ni sistema ni micrófono).", "error")

    def detener(self) -> None:
        """Detiene las fuentes y entrega el último bloque pendiente de cada una."""
        with self._lock:
            if not self.activa:
                return
            for f in self._fuentes:
                f.detener()
            for p in self._procs:
                p.detener()
            self._fuentes, self._procs = [], []
            self.activa = False

    def fuentes(self) -> dict[str, Any]:
        """Estado de cada fuente para la UI/diagnóstico."""
        res: dict[str, Any] = {}
        for f in self._fuentes:
            nombre = "sistema" if isinstance(f, _FuenteSistema) else "microfono"
            res[nombre] = {"ok": f.ok, "dispositivo": f.dispositivo}
        return res


def listar_dispositivos() -> dict[str, Any]:
    """Dispositivos disponibles para diagnóstico (`python -m escriba dispositivos`)."""
    res: dict[str, Any] = {"microfonos": [], "microfono_predeterminado": None,
                           "loopback": [], "loopback_predeterminado": None, "errores": []}
    try:
        import sounddevice as sd  # type: ignore

        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0:
                api = sd.query_hostapis(d["hostapi"])["name"]
                res["microfonos"].append({"indice": i, "nombre": d["name"], "api": api,
                                          "canales": d["max_input_channels"],
                                          "sample_rate": d["default_samplerate"]})
        try:
            res["microfono_predeterminado"] = sd.query_devices(kind="input")["name"]
        except Exception:  # noqa: BLE001
            pass
    except Exception as e:  # noqa: BLE001
        res["errores"].append(f"sounddevice: {e}")
    try:
        import pyaudiowpatch as pyaudio  # type: ignore

        p = pyaudio.PyAudio()
        try:
            for d in p.get_loopback_device_info_generator():
                res["loopback"].append({"indice": d["index"], "nombre": d["name"],
                                        "canales": d["maxInputChannels"],
                                        "sample_rate": d["defaultSampleRate"]})
            try:
                res["loopback_predeterminado"] = _buscar_loopback(p, pyaudio)["name"]
            except Exception as e:  # noqa: BLE001
                res["errores"].append(f"loopback predeterminado: {e}")
        finally:
            p.terminate()
    except Exception as e:  # noqa: BLE001
        res["errores"].append(f"pyaudiowpatch (solo Windows): {e}")
    return res
