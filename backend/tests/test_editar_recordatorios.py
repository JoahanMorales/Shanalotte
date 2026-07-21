"""Edición de recordatorios: cambiar el evento y tocar sus avisos uno a uno.

Existe porque el 3b se equivoca con las fechas y hasta ahora la única salida
era borrar y volver a pedirlo.
"""
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from app import config, db, notes, reminders

U = "prueba"


class BaseRec(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self._orig = config.DATA_DIR
        config.DATA_DIR = Path(self._dir.name)
        db._RUTA = config.DATA_DIR / "shana.db"
        db.inicializar()

    def tearDown(self):
        config.DATA_DIR = self._orig
        db._RUTA = self._orig / "shana.db"
        self._dir.cleanup()

    def crear(self, texto="Reunión", cuando="en 5 días a las 11"):
        return reminders.crear(U, texto, cuando)["grupo"]


class TestVerAvisos(BaseRec):
    def test_devuelve_todos_los_avisos(self):
        ev = reminders.obtener(U, self.crear())
        self.assertGreater(len(ev["avisos"]), 1)
        self.assertTrue(all("vence_en" in a and "aviso" in a for a in ev["avisos"]))

    def test_marca_cual_es_el_evento(self):
        ev = reminders.obtener(U, self.crear())
        principales = [a for a in ev["avisos"] if a["es_evento"]]
        self.assertEqual(len(principales), 1)

    def test_grupo_inexistente(self):
        self.assertIsNone(reminders.obtener(U, "no-existe"))


class TestEditar(BaseRec):
    def test_cambiar_solo_el_texto_conserva_las_fechas(self):
        g = self.crear()
        antes = [a["vence_en"] for a in reminders.obtener(U, g)["avisos"]]
        reminders.editar(U, g, texto="Reunión con Santander")
        despues = reminders.obtener(U, g)
        self.assertEqual(despues["texto"], "Reunión con Santander")
        self.assertEqual([a["vence_en"] for a in despues["avisos"]], antes)

    def test_cambiar_la_fecha_rehace_la_escalera(self):
        """Los avisos previos son relativos al evento: dejarlos donde estaban
        no tendría ningún sentido."""
        g = self.crear(cuando="en 5 días a las 11")
        antes = {a["vence_en"] for a in reminders.obtener(U, g)["avisos"]}
        reminders.editar(U, g, cuando="en 20 días a las 16")
        despues = reminders.obtener(U, g)
        self.assertTrue(antes.isdisjoint({a["vence_en"] for a in despues["avisos"]}))
        # Más lejos = más avisos.
        self.assertGreater(len(despues["avisos"]), len(antes))

    def test_fecha_pasada_se_rechaza(self):
        g = self.crear()
        res = reminders.editar(U, g, cuando="el 3 de enero de 2020 a las 9")
        self.assertFalse(res["ok"])

    def test_fecha_ilegible_se_rechaza_sin_tocar_nada(self):
        g = self.crear()
        antes = reminders.obtener(U, g)["avisos"]
        self.assertFalse(reminders.editar(U, g, cuando="cuando pueda")["ok"])
        self.assertEqual(len(reminders.obtener(U, g)["avisos"]), len(antes))

    def test_texto_vacio_se_rechaza(self):
        self.assertFalse(reminders.editar(U, self.crear(), texto="   ")["ok"])

    def test_conserva_si_estaba_silenciado(self):
        g = self.crear()
        reminders.activar(U, g, False)
        reminders.editar(U, g, cuando="en 10 días a las 12")
        self.assertFalse(reminders.obtener(U, g)["activo"])

    def test_no_reescribe_los_avisos_que_ya_sonaron(self):
        g = self.crear()
        with db.conectar() as cx:
            fila = cx.execute(
                "SELECT id FROM recordatorios WHERE grupo = ? ORDER BY vence_en LIMIT 1", (g,)
            ).fetchone()
            cx.execute(
                "UPDATE recordatorios SET notificado_en = ? WHERE id = ?",
                ("2026-07-20T10:00:00+00:00", fila[0]),
            )
        reminders.editar(U, g, cuando="en 15 días a las 10")
        with db.conectar() as cx:
            sigue = cx.execute(
                "SELECT COUNT(*) FROM recordatorios WHERE id = ?", (fila[0],)
            ).fetchone()[0]
        self.assertEqual(sigue, 1, "un aviso ya disparado no se borra: es historia")


class TestAvisosSueltos(BaseRec):
    def test_anadir_un_aviso(self):
        g = self.crear(cuando="en 5 días a las 11")
        antes = len(reminders.obtener(U, g)["avisos"])
        res = reminders.anadir_aviso(U, g, "en 2 días a las 10")
        self.assertTrue(res["ok"])
        self.assertEqual(len(reminders.obtener(U, g)["avisos"]), antes + 1)

    def test_no_se_puede_avisar_despues_del_evento(self):
        g = self.crear(cuando="en 5 días a las 11")
        self.assertFalse(reminders.anadir_aviso(U, g, "en 9 días a las 11")["ok"])

    def test_no_se_puede_avisar_en_el_pasado(self):
        g = self.crear()
        self.assertFalse(reminders.anadir_aviso(U, g, "el 3 de enero de 2020 a las 9")["ok"])

    def test_no_duplica_la_misma_hora(self):
        g = self.crear(cuando="en 5 días a las 11")
        reminders.anadir_aviso(U, g, "en 2 días a las 10")
        self.assertFalse(reminders.anadir_aviso(U, g, "en 2 días a las 10")["ok"])

    def test_borrar_un_aviso_previo(self):
        g = self.crear()
        ev = reminders.obtener(U, g)
        previo = next(a for a in ev["avisos"] if not a["es_evento"])
        self.assertTrue(reminders.borrar_aviso(U, previo["id"])["ok"])
        self.assertEqual(len(reminders.obtener(U, g)["avisos"]), len(ev["avisos"]) - 1)

    def test_no_se_puede_borrar_el_evento_como_si_fuera_un_aviso(self):
        """Quitarlo dejaría un recordatorio que nunca suena a su hora."""
        g = self.crear()
        evento = next(a for a in reminders.obtener(U, g)["avisos"] if a["es_evento"])
        self.assertFalse(reminders.borrar_aviso(U, evento["id"])["ok"])


class TestNotasYRecordatorios(BaseRec):
    def test_recordatorio_atado_a_una_nota(self):
        nota_id = notes.crear(U, "Melanie cumple el 27 de febrero", "Cumpleaños Melanie")["id"]
        g = reminders.crear(U, "Felicitar a Melanie", "en 10 días a las 10", nota_id)["grupo"]
        self.assertEqual(reminders.obtener(U, g)["nota_id"], nota_id)
        self.assertEqual([e["grupo"] for e in reminders.por_nota(U, nota_id)], [g])

    def test_un_recordatorio_suelto_no_aparece_en_ninguna_nota(self):
        nota_id = notes.crear(U, "algo", "Nota")["id"]
        reminders.crear(U, "Suelto", "en 3 días a las 10")
        self.assertEqual(reminders.por_nota(U, nota_id), [])

    def test_editar_conserva_el_enlace_con_la_nota(self):
        nota_id = notes.crear(U, "algo", "Nota")["id"]
        g = reminders.crear(U, "Aviso", "en 5 días a las 10", nota_id)["grupo"]
        reminders.editar(U, g, cuando="en 12 días a las 18")
        self.assertEqual(reminders.obtener(U, g)["nota_id"], nota_id)

    def test_desatar(self):
        nota_id = notes.crear(U, "algo", "Nota")["id"]
        g = reminders.crear(U, "Aviso", "en 5 días a las 10", nota_id)["grupo"]
        reminders.enlazar_nota(U, g, None)
        self.assertIsNone(reminders.obtener(U, g)["nota_id"])


if __name__ == "__main__":
    unittest.main()
