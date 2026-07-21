"""Horario de clases: el cruce con la hora, que es lo que no puede fallar.

Todo esto existe para no dejarle al modelo la pregunta «¿qué clase tengo
ahora?». Un 3B no sabe qué día es hoy — devolvía el día de la semana
equivocado, y por eso existe `fechas.py` — y un salón inventado te manda al
edificio que no es con total seguridad. Aquí el cruce es un SELECT, así que se
puede probar exhaustivamente, y eso es justo lo que hace este fichero.

El caso que motivó el módulo está en TestSituarDespues: dictar el horario un
día y decir dónde es la clase una semana después.
"""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from app import config, db

U = "joahan"


class BaseHorario(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self._original = config.DATA_DIR
        config.DATA_DIR = Path(self._dir.name)
        db._RUTA = config.DATA_DIR / "shana.db"
        db.inicializar()
        # Se importa después de redirigir la base.
        from app import horario
        self.h = horario

    def tearDown(self):
        config.DATA_DIR = self._original
        db._RUTA = self._original / "shana.db"
        self._dir.cleanup()

    def poblar(self):
        """Un horario pequeño pero con los bordes que importan."""
        self.h.guardar(U, "Matemáticas", "martes", "11:00", "13:00", "A-204", "Edificio 3")
        self.h.guardar(U, "Física", "martes", "15:00", "17:00", "B-101", "Edificio 1")
        self.h.guardar(U, "Química", "jueves", "09:00", "11:00")
        self.h.guardar(U, "Historia", "lunes", "08:00", "10:00", "C-2", "Edificio 2")


class TestGuardar(BaseHorario):
    def test_dia_por_nombre_o_numero(self):
        self.assertTrue(self.h.guardar(U, "Mates", "martes", "11:00")["ok"])
        self.assertTrue(self.h.guardar(U, "Mates", 3, "11:00")["ok"])
        self.assertTrue(self.h.guardar(U, "Mates", "Miércoles", "11:00")["ok"])

    def test_dia_ilegible_se_rechaza(self):
        """Mejor rechazar que guardar la clase el día equivocado."""
        for malo in ("cuando sea", "", "9", None, "monday"):
            self.assertFalse(self.h.guardar(U, "Mates", malo, "11:00")["ok"],
                             f"{malo!r} no debería colar como día")

    def test_hora_se_rellena_a_dos_digitos(self):
        """Sin el cero, '9:00' > '11:00' al comparar como texto."""
        self.h.guardar(U, "Mates", "lunes", "9:00")
        self.assertEqual(self.h.semana(U)[0]["inicio"], "09:00")

    def test_fin_ausente_o_absurdo_se_inventa_una_hora(self):
        """Dictar «mates el martes a las 11» sin fin es lo normal."""
        self.h.guardar(U, "Mates", "martes", "11:00")
        self.assertEqual(self.h.semana(U)[0]["fin"], "12:00")
        self.h.guardar(U, "Física", "martes", "15:00", "14:00")  # fin antes del inicio
        fisica = [c for c in self.h.semana(U) if c["materia"] == "Física"][0]
        self.assertEqual(fisica["fin"], "16:00")

    def test_repetir_no_duplica(self):
        """Se va a dictar a trozos y corrigiéndose; no puede duplicar filas."""
        self.h.guardar(U, "Mates", "martes", "11:00", "13:00")
        self.h.guardar(U, "mates", "martes", "11:00", "13:00", "A-204")
        self.assertEqual(len(self.h.semana(U)), 1)
        self.assertEqual(self.h.semana(U)[0]["salon"], "A-204")

    def test_actualizar_no_borra_lo_que_ya_habia(self):
        """Repetir sin salón no puede dejar en blanco el salón ya sabido."""
        self.h.guardar(U, "Mates", "martes", "11:00", "13:00", "A-204", "Edificio 3")
        self.h.guardar(U, "Mates", "martes", "11:00", "13:00")
        c = self.h.semana(U)[0]
        self.assertEqual((c["salon"], c["edificio"]), ("A-204", "Edificio 3"))

    def test_ordena_por_dia_y_hora(self):
        self.poblar()
        orden = [(c["dia"], c["inicio"]) for c in self.h.semana(U)]
        self.assertEqual(orden, sorted(orden))


class TestSituarDespues(BaseHorario):
    """El caso que motivó todo: el horario hoy, el salón la semana que viene."""

    def test_rellena_todas_las_sesiones(self):
        self.h.guardar(U, "Mates", "martes", "11:00", "13:00")
        self.h.guardar(U, "Mates", "jueves", "11:00", "13:00")
        r = self.h.situar(U, "mates", salon="A-204", edificio="Edificio 3")
        self.assertTrue(r["ok"])
        self.assertEqual(r["sesiones"], 2, "una materia está siempre en el mismo sitio")
        for c in self.h.semana(U):
            self.assertEqual(c["salon"], "A-204")

    def test_sin_tildes_encuentra_la_materia(self):
        self.h.guardar(U, "Matemáticas", "martes", "11:00")
        self.assertTrue(self.h.situar(U, "matematicas", salon="A-204")["ok"])

    def test_apodo_encuentra_la_materia(self):
        """La gente dice «mates», no «Matemáticas». Es la frase real del usuario."""
        self.h.guardar(U, "Matemáticas", "martes", "11:00")
        r = self.h.situar(U, "mates", salon="A-204", edificio="Edificio 3")
        self.assertTrue(r["ok"], r["mensaje"])
        self.assertEqual(self.h.semana(U)[0]["salon"], "A-204")

    def test_abreviatura_por_prefijo(self):
        self.h.guardar(U, "Programación", "lunes", "08:00")
        self.assertTrue(self.h.situar(U, "progra", salon="Lab 2")["ok"])


class TestNoConfundirMaterias(BaseHorario):
    """Medido: las parejas peligrosas se parecen MÁS que los apodos buenos.

    «mates»/«matemáticas» puntúa 0.62; «física»/«filosofía» 0.67 y
    «historia»/«historieta» 0.89. No hay umbral que separe una cosa de la otra,
    así que la seguridad no la da el parecido sino plantarse cuando hay dudas.
    Poner el salón en la materia equivocada te manda al edificio que no es.
    """

    def test_exacta_gana_aunque_haya_parecidas(self):
        self.h.guardar(U, "Física", "martes", "11:00")
        self.h.guardar(U, "Filosofía", "jueves", "11:00")
        self.assertTrue(self.h.situar(U, "física", salon="B-101")["ok"])
        porsi = {c["materia"]: c["salon"] for c in self.h.semana(U)}
        self.assertEqual(porsi["Física"], "B-101")
        self.assertEqual(porsi["Filosofía"], "", "no debe tocar la otra materia")

    def test_ambiguo_no_escribe_nada(self):
        self.h.guardar(U, "Historia Universal", "martes", "11:00")
        self.h.guardar(U, "Historieta", "jueves", "11:00")
        r = self.h.situar(U, "historia", salon="C-2")
        self.assertFalse(r["ok"])
        self.assertIn("ambiguo", r)
        for c in self.h.semana(U):
            self.assertEqual(c["salon"], "", "ante la duda no se escribe nada")

    def test_ambiguo_dice_cuales(self):
        self.h.guardar(U, "Cálculo", "martes", "11:00")
        self.h.guardar(U, "Cálculo 2", "jueves", "11:00")
        r = self.h.situar(U, "calculo 2", salon="A-1")
        # "calculo 2" coincide exactamente con una: no debe dudar.
        self.assertTrue(r["ok"], r["mensaje"])

    def test_materia_desconocida_avisa(self):
        """Callar aquí haría creer al usuario que quedó guardado."""
        self.h.guardar(U, "Mates", "martes", "11:00")
        r = self.h.situar(U, "Biología", salon="Z-9")
        self.assertFalse(r["ok"])
        self.assertIn("Biología", r["mensaje"])

    def test_situar_solo_el_profesor(self):
        self.h.guardar(U, "Mates", "martes", "11:00")
        self.assertTrue(self.h.situar(U, "Mates", profesor="Ramón")["ok"])
        self.assertEqual(self.h.semana(U)[0]["profesor"], "Ramón")


class TestConsultar(BaseHorario):
    """Martes 21 de julio de 2026. Los bordes de los intervalos importan."""

    def martes(self, hh, mm=0):
        return datetime(2026, 7, 21, hh, mm).astimezone()

    def test_en_mitad_de_una_clase(self):
        self.poblar()
        r = self.h.consultar(U, self.martes(12))
        self.assertEqual(r["ahora"]["materia"], "Matemáticas")
        self.assertEqual(r["ahora"]["salon"], "A-204")

    def test_el_inicio_cuenta_como_dentro(self):
        self.poblar()
        self.assertIsNotNone(self.h.consultar(U, self.martes(11, 0))["ahora"])

    def test_el_fin_cuenta_como_fuera(self):
        """A las 13:00 la clase de 11 a 13 ya terminó."""
        self.poblar()
        r = self.h.consultar(U, self.martes(13, 0))
        self.assertIsNone(r["ahora"])
        self.assertEqual(r["siguiente"]["materia"], "Física")

    def test_entre_clases_da_la_siguiente(self):
        self.poblar()
        r = self.h.consultar(U, self.martes(14))
        self.assertIsNone(r["ahora"])
        self.assertEqual(r["siguiente"]["materia"], "Física")
        self.assertEqual(r["faltan_min"], 60)

    def test_despues_de_la_ultima_salta_al_dia_siguiente(self):
        self.poblar()
        r = self.h.consultar(U, self.martes(20))
        self.assertEqual(r["siguiente"]["materia"], "Química")

    def test_fin_de_semana_da_la_vuelta_a_la_semana(self):
        """El sábado, la siguiente clase es la del lunes."""
        self.poblar()
        sabado = datetime(2026, 7, 25, 12, 0).astimezone()
        r = self.h.consultar(U, sabado)
        self.assertIsNone(r["ahora"])
        self.assertEqual(r["siguiente"]["materia"], "Historia")

    def test_horario_vacio_no_revienta(self):
        r = self.h.consultar(U, self.martes(12))
        self.assertTrue(r["vacio"])
        self.assertIsNone(r["ahora"])

    def test_del_dia(self):
        self.poblar()
        self.assertEqual([c["materia"] for c in self.h.del_dia(U, "martes")],
                         ["Matemáticas", "Física"])
        self.assertEqual(self.h.del_dia(U, "domingo"), [])


class TestResumen(BaseHorario):
    """Lo que se le pasa al modelo. Se le da masticado, no la tabla entera."""

    def martes(self, hh, mm=0):
        return datetime(2026, 7, 21, hh, mm).astimezone()

    def test_incluye_salon_y_edificio(self):
        self.poblar()
        texto = self.h.resumen(U, self.martes(12))
        self.assertIn("Matemáticas", texto)
        self.assertIn("A-204", texto)
        self.assertIn("Edificio 3", texto)

    def test_avisa_de_que_no_sabe_el_salon(self):
        """Sin esto el 3B se inventa un salón: es el fallo caro de todo esto."""
        self.h.guardar(U, "Química", "martes", "11:00", "13:00")
        texto = self.h.resumen(U, self.martes(12))
        self.assertIn("No se sabe el salón", texto)
        self.assertIn("NO te lo inventes", texto)

    def test_sin_horario_lo_dice(self):
        self.assertIn("no tiene horario", self.h.resumen(U, self.martes(12)).lower())

    def test_no_vuelca_la_tabla_entera(self):
        """Con 4096 de contexto, volcar 30 filas es pedirle que se equivoque."""
        for d in ("lunes", "martes", "miercoles", "jueves", "viernes"):
            for hh in ("08:00", "10:00", "12:00", "14:00", "16:00"):
                self.h.guardar(U, f"Materia {d}{hh}", d, hh)
        texto = self.h.resumen(U, self.martes(12))
        self.assertLess(len(texto.splitlines()), 5, "el resumen debe ser corto")


class TestPreguntaOAfirmacion(unittest.TestCase):
    """Separa «cuéntame tu horario» de «pregúntame por él», sin modelo.

    Esto sustituye a una intención entera del clasificador: tenerlas separadas
    hacía que el modelo confundiera una con otra 5 veces de 8. Aquí es un signo
    de interrogación o la primera palabra, y por eso se puede probar.
    """

    def test_preguntas(self):
        from app.router import _es_pregunta
        for t in ("¿qué clase tengo ahora?", "que me toca el jueves",
                  "dónde tengo la siguiente?", "dime qué clases tengo hoy",
                  "a qué hora es mi próxima clase", "tengo clases mañana?",
                  "cuándo tengo física"):
            self.assertTrue(_es_pregunta(t), f"debería ser pregunta: {t!r}")

    def test_afirmaciones(self):
        from app.router import _es_pregunta
        for t in ("los martes tengo matemáticas de 11 a 13",
                  "mates me toca en el A-204",
                  "química es en el laboratorio 2",
                  "el profesor de cálculo es Ramón",
                  "agrega programación los jueves a las 4",
                  "este semestre llevo historia los viernes"):
            self.assertFalse(_es_pregunta(t), f"NO debería ser pregunta: {t!r}")

    def test_tengo_a_media_frase_no_es_pregunta(self):
        """«tengo» abre pregunta solo al principio: en «los martes tengo mates»
        está a mitad y la frase es una afirmación."""
        from app.router import _es_pregunta
        self.assertFalse(_es_pregunta("los lunes tengo física de 7 a 9"))
        self.assertTrue(_es_pregunta("tengo clase ahora"))

    def test_vacio(self):
        from app.router import _es_pregunta
        self.assertFalse(_es_pregunta(""))
        self.assertFalse(_es_pregunta("   "))


class TestBorrar(BaseHorario):
    def test_borrar_una(self):
        self.poblar()
        cid = self.h.semana(U)[0]["id"]
        self.assertTrue(self.h.borrar(U, cid)["ok"])
        self.assertEqual(len(self.h.semana(U)), 3)

    def test_borrar_inexistente(self):
        self.assertFalse(self.h.borrar(U, 999)["ok"])

    def test_vaciar(self):
        self.poblar()
        self.assertEqual(self.h.vaciar(U), 4)
        self.assertEqual(self.h.semana(U), [])


if __name__ == "__main__":
    unittest.main()
