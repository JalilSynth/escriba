"""Ventana flotante (siempre encima) con la vista compacta del copiloto.

Abre `http://host:puerto/?compacto=1` en una ventana angosta de pywebview para
tenerla al lado de Teams/Meet. El servidor (`server.servir`) debe estar corriendo.

pywebview es opcional:  pip install pywebview
"""
from __future__ import annotations

from .config import settings


def url_compacta() -> str:
    host = "127.0.0.1" if settings.host in ("0.0.0.0", "::", "") else settings.host
    return f"http://{host}:{settings.puerto}/?compacto=1"


def abrir_overlay(ancho: int = 380, alto: int = 700) -> bool:
    """Abre la ventana flotante. Bloquea hasta que se cierre. Devuelve False si no se pudo."""
    try:
        import webview  # type: ignore[import-not-found]  # noqa: PLC0415
    except ImportError:
        print(
            "La ventana flotante necesita pywebview, que no está instalado.\n"
            "  Instálalo con:   pip install pywebview\n"
            f"  Mientras tanto puedes abrir en el navegador: {url_compacta()}"
        )
        return False

    try:
        webview.create_window(
            "Escriba — copiloto",
            url_compacta(),
            width=ancho,
            height=alto,
            min_size=(300, 400),
            resizable=True,
            on_top=True,
            background_color="#0f1115",
        )
        webview.start()
        return True
    except Exception as e:  # noqa: BLE001
        print(f"No pude abrir la ventana flotante: {e}\nAbre en el navegador: {url_compacta()}")
        return False


if __name__ == "__main__":
    abrir_overlay()
