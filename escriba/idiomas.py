"""Idioma de la reunión: catálogo, preferencia guardada y detección automática.

El idioma se elige en el panel (o con `--idioma` en la consola) y vale para la transcripción y para
todo lo que Claude escribe. `AUTO` deja que Whisper lo detecte. La última elección se guarda en
`datos/preferencias.json`; mientras no haya ninguna, manda `idioma` de `config.yaml`.
"""
from __future__ import annotations

import json
import logging
import threading
from collections import Counter, deque
from typing import Any

from .config import settings

log = logging.getLogger(__name__)

AUTO = "auto"
FRECUENTES = ("es", "en", "de", "pt", "fr", "it")

# Idiomas que entienden todos los modelos multilingües de Whisper (código -> nombre).
IDIOMAS: dict[str, str] = {
    "af": "Afrikáans", "sq": "Albanés", "de": "Alemán", "am": "Amárico", "ar": "Árabe", "hy": "Armenio",
    "as": "Asamés", "az": "Azerbaiyano", "ba": "Baskir", "bn": "Bengalí", "be": "Bielorruso", "my": "Birmano",
    "bs": "Bosnio", "br": "Bretón", "bg": "Búlgaro", "km": "Camboyano", "kn": "Canarés", "ca": "Catalán",
    "cs": "Checo", "zh": "Chino", "si": "Cingalés", "ko": "Coreano", "ht": "Criollo haitiano", "hr": "Croata",
    "da": "Danés", "sk": "Eslovaco", "sl": "Esloveno", "es": "Español", "et": "Estonio", "eu": "Euskera",
    "fo": "Feroés", "fi": "Finés", "fr": "Francés", "gl": "Gallego", "cy": "Galés", "ka": "Georgiano",
    "el": "Griego", "gu": "Guyaratí", "ha": "Hausa", "haw": "Hawaiano", "he": "Hebreo", "hi": "Hindi",
    "hu": "Húngaro", "id": "Indonesio", "en": "Inglés", "is": "Islandés", "it": "Italiano", "ja": "Japonés",
    "jw": "Javanés", "kk": "Kazajo", "lo": "Lao", "la": "Latín", "lv": "Letón", "ln": "Lingala",
    "lt": "Lituano", "lb": "Luxemburgués", "mk": "Macedonio", "ml": "Malayalam", "ms": "Malayo",
    "mg": "Malgache", "mt": "Maltés", "mi": "Maorí", "mr": "Maratí", "mn": "Mongol", "nl": "Neerlandés",
    "ne": "Nepalí", "no": "Noruego", "nn": "Noruego nynorsk", "oc": "Occitano", "pa": "Panyabí",
    "ps": "Pastún", "fa": "Persa", "pl": "Polaco", "pt": "Portugués", "ro": "Rumano", "ru": "Ruso",
    "sa": "Sánscrito", "sr": "Serbio", "sn": "Shona", "sd": "Sindhi", "so": "Somalí", "sw": "Suajili",
    "sv": "Sueco", "su": "Sundanés", "tl": "Tagalo", "th": "Tailandés", "ta": "Tamil", "tt": "Tártaro",
    "tg": "Tayiko", "te": "Telugu", "bo": "Tibetano", "tr": "Turco", "tk": "Turcomano", "uk": "Ucraniano",
    "ur": "Urdu", "uz": "Uzbeko", "vi": "Vietnamita", "yi": "Yidis", "yo": "Yoruba",
}


def normalizar(valor: Any) -> str:
    """Devuelve un código de `IDIOMAS` o `AUTO`; ValueError si no se reconoce."""
    if valor is False:  # YAML lee `idioma: no` (noruego) como False
        return "no"
    v = str(valor or AUTO).strip().lower()
    if v in (AUTO, "null", "none"):
        return AUTO
    base = v.replace("_", "-").split("-")[0]  # es-MX -> es
    if base not in IDIOMAS:
        raise ValueError(f"Idioma no reconocido: {valor!r}. Usa «auto» o un código como es, en, de o pt.")
    return base


def nombre(codigo: str | None) -> str | None:
    return IDIOMAS.get(codigo or "")


def opciones() -> dict[str, Any]:
    """Catálogo para el selector del panel."""
    return {"frecuentes": [{"codigo": c, "nombre": IDIOMAS[c]} for c in FRECUENTES],
            "todos": [{"codigo": c, "nombre": n} for c, n in IDIOMAS.items() if c not in FRECUENTES]}


# ---------------------------------------------------------------- preferencia guardada
def _ruta_preferencias():
    return settings.data_dir / "preferencias.json"


def _leer_preferencias() -> dict[str, Any]:
    try:
        datos = json.loads(_ruta_preferencias().read_text(encoding="utf-8"))
        return datos if isinstance(datos, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        log.warning("No se pudo leer preferencias.json: %s", e)
        return {}


def preferido() -> str:
    """Último idioma elegido; si no hay, el de config.yaml."""
    valor = _leer_preferencias().get("idioma")
    try:
        return normalizar(settings.idioma if valor is None else valor)
    except ValueError as e:
        log.warning("%s Se detectará automáticamente.", e)
        return AUTO


def guardar_preferido(codigo: str) -> None:
    datos = _leer_preferencias()
    datos["idioma"] = normalizar(codigo)
    _ruta_preferencias().write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- detección automática
class DetectorIdioma:
    """Decide el idioma de una reunión a partir de lo que Whisper detecta en cada bloque.

    Los bloques duran pocos segundos y Whisper se equivoca con los cortos o ruidosos, así que un
    bloque dudoso se transcribe en el idioma que domina la reunión; solo una detección clara cambia.
    """

    PROB_CLARA = 0.8
    SEG_CLAROS = 1.5
    PESO_YO = 0.5  # quien marca el idioma de la reunión son sobre todo los demás

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._recientes: deque[tuple[str, float]] = deque(maxlen=20)
        self._total: Counter[str] = Counter()

    def elegir(self, detectado: str, prob: float, segundos: float) -> str:
        """Idioma con el que conviene transcribir este bloque."""
        actual = self.actual
        if actual is None or detectado == actual:
            return detectado
        return detectado if prob >= self.PROB_CLARA and segundos >= self.SEG_CLAROS else actual

    def registrar(self, idioma: str, prob: float, segundos: float, hablante: str = "ellos") -> None:
        peso = max(prob, 0.05) * max(segundos, 0.1) * (self.PESO_YO if hablante == "yo" else 1.0)
        with self._lock:
            self._recientes.append((idioma, peso))
            self._total[idioma] += peso

    @property
    def actual(self) -> str | None:
        """Idioma dominante en los últimos bloques."""
        with self._lock:
            c: Counter[str] = Counter()
            for idioma, peso in self._recientes:
                c[idioma] += peso
        return c.most_common(1)[0][0] if c else None

    @property
    def global_(self) -> str | None:
        """Idioma dominante en toda la reunión."""
        with self._lock:
            return self._total.most_common(1)[0][0] if self._total else None
