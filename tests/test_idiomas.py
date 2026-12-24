"""Pruebas del idioma por reunión (sin Whisper ni Claude reales): python -m unittest discover tests"""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from escriba.config import settings

_tmp = tempfile.TemporaryDirectory()
settings.data_dir = Path(_tmp.name)

import numpy as np  # noqa: E402

from escriba import brain, cli, idiomas, storage, transcribe  # noqa: E402

storage.init_db()

AUDIO = np.zeros(16000 * 4, dtype=np.float32)


class ModeloFalso:
    """Imita WhisperModel: `detecta` es la lista de (idioma, probabilidad) de cada bloque."""

    def __init__(self, detecta):
        self.detecta = list(detecta)
        self.usados = []

    def transcribe(self, audio, language=None, **_):
        if language is None:
            idioma, prob = self.detecta.pop(0)
        else:
            idioma, prob = language, 1
        info = SimpleNamespace(language=idioma, language_probability=prob, duration_after_vad=4.0)

        def generar():
            self.usados.append(idioma)
            yield SimpleNamespace(start=0, end=1, text=f"texto {len(self.usados)} {idioma}")

        return generar(), info


def correr(modelo, idioma, bloques, cambiar=None):
    rid = storage.crear_reunion("Prueba")
    with mock.patch.object(transcribe, "_cargar_modelo", lambda *a, **k: (modelo, "cpu")):
        motor = transcribe.MotorTranscripcion(rid, transcribe.Transcriptor(), idioma=idioma)
        for i in range(bloques):
            if cambiar and i == cambiar[0]:
                motor.idioma = cambiar[1]
            motor.cola.put((AUDIO, "ellos", i * 20.0))
            motor.iniciar()
            while motor.procesados <= i:
                motor._hilo.join(0.005)
        motor.detener()
    return rid


class Motor(unittest.TestCase):
    def test_idioma_fijo(self):
        m = ModeloFalso([])
        rid = correr(m, "de", 2)
        self.assertEqual(m.usados, ["de", "de"])
        self.assertEqual(storage.obtener_reunion(rid)["idioma"], "de")

    def test_auto_corrige_bloque_dudoso_y_acepta_cambio_claro(self):
        m = ModeloFalso([("en", .95), ("en", .9), ("cy", .4), ("es", .97)])
        rid = correr(m, "auto", 4)
        self.assertEqual(m.usados, ["en", "en", "en", "es"])
        self.assertEqual(storage.obtener_reunion(rid)["idioma"], "en")

    def test_auto_sigue_un_cambio_sostenido_aunque_sea_dudoso(self):
        m = ModeloFalso([("es", .7)] + [("pt", .7)] * 4)
        correr(m, "auto", 5)
        self.assertEqual(m.usados[-1], "pt")

    def test_cambio_a_mitad(self):
        m = ModeloFalso([("es", .99)])
        rid = correr(m, "auto", 2, cambiar=(1, "en"))
        self.assertEqual(m.usados, ["es", "en"])
        self.assertEqual(storage.obtener_reunion(rid)["idioma"], "en")


class Catalogo(unittest.TestCase):
    def test_normalizar(self):
        for entra, sale in ((None, "auto"), ("", "auto"), ("AUTO", "auto"), ("es-MX", "es"), (False, "no")):
            self.assertEqual(idiomas.normalizar(entra), sale)
        with self.assertRaises(ValueError):
            idiomas.normalizar("klingon")

    def test_preferencia_manda_sobre_config(self):
        with mock.patch.object(settings, "idioma", "es"):
            self.assertEqual(idiomas.preferido(), "es")
            idiomas.guardar_preferido("en")
            self.assertEqual(idiomas.preferido(), "en")
        (settings.data_dir / "preferencias.json").unlink()

    def test_filtro_respeta_otros_alfabetos(self):
        for texto in ("Добрый день, коллеги", "今日の会議を始めます", "مرحبا بكم في الاجتماع"):
            self.assertFalse(transcribe.es_alucinacion(texto), texto)
        self.assertTrue(transcribe.es_alucinacion("♪♪ ..."))
        self.assertTrue(transcribe.es_alucinacion("Untertitel im Auftrag des ZDF, 2020"))


class Prompts(unittest.TestCase):
    def test_todo_va_en_el_idioma_de_la_reunion(self):
        rid = storage.crear_reunion("Interview", tipo="entrevista")
        storage.actualizar_reunion(rid, idioma="en")
        storage.agregar_segmento(rid, 0, 2, "ellos", "Tell me about yourself.")
        vistos = []

        def falso(modelo, system, usuario, *a, **k):
            vistos.append(system[-1]["text"])
            raise brain.ErrorClaude("simulado")

        with mock.patch.object(brain, "_llamar_json", falso), mock.patch.object(brain, "_llamar_texto", falso):
            brain.copiloto_en_vivo(rid, "entrevista")
            brain.resumir_ultimos(rid)
            brain.resolver_problema(rid)
            brain.minuta_final(rid)
            brain.preguntar("¿Qué digo?", rid)
        self.assertEqual(len(vistos), 5)
        for v in vistos:
            self.assertIn("inglés", v)


class YaAbierto(unittest.TestCase):
    NETSTAT = """
  Proto  Dirección local        Dirección remota       Estado           PID
  TCP    127.0.0.1:8765         127.0.0.1:51000        ESTABLISHED      999
  TCP    127.0.0.1:8765         0.0.0.0:0              LISTENING        4321
"""

    def probar(self, estados, respuesta):
        llamadas = []

        def api(ruta, cuerpo=None, espera=3):
            llamadas.append(ruta)
            if ruta == "/api/estado":
                return estados.pop(0)
            return {"resumen_md": "ok"}

        with mock.patch.object(cli, "_api_abierta", api), mock.patch("builtins.input", return_value=respuesta), \
                mock.patch.object(cli.sys, "platform", "win32"), mock.patch("builtins.print"), \
                mock.patch("subprocess.run", return_value=SimpleNamespace(stdout=self.NETSTAT)) as run:
            return cli._cerrar_escriba_abierto(), llamadas, [c.args[0] for c in run.call_args_list]

    def test_puerto_libre(self):
        self.assertEqual(self.probar([None], "")[::2], (True, []))

    def test_no_toca_nada_sin_confirmar(self):
        self.assertEqual(self.probar([{"grabando": True}], ""), (False, ["/api/estado"], []))

    def test_guarda_la_reunion_y_cierra_el_anterior(self):
        ok, llamadas, comandos = self.probar([{"grabando": True, "reunion": {"id": 7}}, None], "s")
        self.assertTrue(ok)
        self.assertEqual(llamadas[1:3], ["/api/sesion/detener", "/api/reuniones/7"])
        self.assertEqual(comandos[-1], ["taskkill", "/PID", "4321", "/F"])


class Migracion(unittest.TestCase):
    def test_base_anterior(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(settings, "data_dir", Path(d)):
            con = sqlite3.connect(settings.db_path)
            con.execute("CREATE TABLE reuniones (id INTEGER PRIMARY KEY AUTOINCREMENT, titulo TEXT NOT NULL, "
                        "tipo TEXT, plataforma TEXT, curso_id INTEGER, evento_uid TEXT, inicio TEXT, fin TEXT, "
                        "estado TEXT DEFAULT 'en_curso', resumen_md TEXT, minuta_json TEXT)")
            con.execute("INSERT INTO reuniones(titulo, inicio) VALUES ('Vieja', '2026-12-17')")
            con.commit()
            con.close()
            storage.init_db()
            storage.init_db()
            r = storage.obtener_reunion(1)
            self.assertEqual((r["titulo"], r["idioma"]), ("Vieja", None))


if __name__ == "__main__":
    unittest.main()
