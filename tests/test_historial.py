"""Pruebas del historial de sugerencias (sin Claude real): python -m unittest discover tests"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from escriba import brain, eventos, storage
from escriba.config import settings


class Historial(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        parche = mock.patch.object(settings, "data_dir", Path(tmp.name))
        parche.start()
        self.addCleanup(parche.stop)
        storage.init_db()

    def test_conserva_todas_en_orden_y_por_reunion(self):
        a, b = storage.crear_reunion("A"), storage.crear_reunion("B")
        for rid, texto in ((a, "uno"), (b, "ajena"), (a, "dos")):
            storage.guardar_copiloto(rid, {"sugerencias_participacion": [{"texto": texto}]})
        historial = storage.historial_copiloto(a)
        self.assertEqual([h["sugerencias_participacion"][0]["texto"] for h in historial], ["uno", "dos"])
        self.assertEqual(historial[0]["preguntas_para_mi"], [])

    def test_el_evento_lleva_el_mismo_id_que_el_historial(self):
        rid = storage.crear_reunion("A")
        cola = eventos.suscribir()
        self.addCleanup(eventos.desuscribir, cola)
        with mock.patch.object(brain, "copiloto_en_vivo", return_value={"sugerencias_participacion": []}):
            brain.actualizar_copiloto(rid)
        self.assertEqual(cola.get_nowait()["datos"]["copiloto_id"],
                         storage.historial_copiloto(rid)[0]["copiloto_id"])


if __name__ == "__main__":
    unittest.main()
