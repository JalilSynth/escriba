"""Configuración central de Escriba.

Lee `config.yaml` (en la raíz del proyecto) y variables de entorno / `.env`.
Todos los módulos importan `settings` desde aquí.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")


@dataclass
class Settings:
    # Rutas
    data_dir: Path = ROOT / "datos"
    perfil_path: Path = ROOT / "perfil" / "perfil.md"
    cursos_path: Path = ROOT / "perfil" / "cursos.yaml"

    # Audio
    sample_rate: int = 16000
    capturar_sistema: bool = True      # audio de la reunión (lo que oyes)
    capturar_microfono: bool = True    # tu voz
    microfono_nombre: str | None = None  # None = predeterminado
    chunk_segundos: float = 8.0        # tamaño de bloque enviado a Whisper

    # Transcripción (faster-whisper, local)
    whisper_modelo: str = "small"      # tiny/base/small/medium/large-v3
    whisper_dispositivo: str = "auto"  # auto/cuda/cpu
    idioma: str | None = "auto"        # "auto" o código (es, en, de…); el panel tiene prioridad

    # Claude
    # backend_claude: "auto" (API si hay ANTHROPIC_API_KEY; si no, tu plan vía Claude Code),
    # "api" (siempre API, se paga por uso) o "claude_code" (siempre tu plan Pro/Max con `claude -p`)
    backend_claude: str = "auto"
    modelo_claude: str = "claude-opus-5-5"
    modelo_rapido: str = "claude-haiku-5-5"   # copiloto en vivo (barato y rápido)
    copiloto_cada_segundos: int = 45

    # Detección automática de reuniones
    auto_detectar: bool = True
    detectar_cada_segundos: int = 5

    # Calendarios (URL secretas iCal de Google / Outlook)
    calendarios_ics: list[str] = field(default_factory=list)
    preparar_minutos_antes: int = 60

    # Servidor web
    host: str = "127.0.0.1"
    puerto: int = 8765

    @property
    def db_path(self) -> Path:
        return self.data_dir / "escriba.db"

    @property
    def notas_dir(self) -> Path:
        return self.data_dir / "notas"


def load_settings() -> Settings:
    s = Settings()
    cfg = ROOT / "config.yaml"
    if cfg.exists():
        data = yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
        for k, v in data.items():
            if not hasattr(s, k):
                continue
            if k.endswith("_dir") or k.endswith("_path"):
                v = Path(v) if Path(v).is_absolute() else ROOT / v
            setattr(s, k, v)
    s.data_dir.mkdir(parents=True, exist_ok=True)
    s.notas_dir.mkdir(parents=True, exist_ok=True)
    return s


settings = load_settings()
