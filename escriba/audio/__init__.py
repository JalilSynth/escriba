"""Captura de audio de Escriba (sistema = "ellos", micrófono = "yo")."""
from .capture import CapturaAudio, Remuestreador, Segmentador, listar_dispositivos

__all__ = ["CapturaAudio", "Remuestreador", "Segmentador", "listar_dispositivos"]
