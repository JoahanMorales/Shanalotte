"""Interpretación de fechas en español.

Todas las fechas se resuelven aquí y nunca en el modelo: qwen2.5:3b devolvía el
día de la semana equivocado, y un recordatorio con la fecha mal se guarda sin
protestar y suena cuando no toca. Los casos raros de aquí salieron de fallos
reales vistos en producción, no de imaginación.
"""
import unittest
from datetime import datetime, timedelta

from app import fechas

# Lunes 20 de julio de 2026, 20:00. Fijo, para que las pruebas no dependan de
# cuándo se ejecuten.
AHORA = datetime(2026, 7, 20, 20, 0).astimezone()


def parsear(texto):
    return fechas.parsear(texto, AHORA)


class TestRelativas(unittest.TestCase):
    def test_en_minutos(self):
        self.assertEqual(parsear("en 10 minutos"), AHORA + timedelta(minutes=10))

    def test_sin_preposicion(self):
        """El modelo manda a menudo «10 minutos» a secas; rechazarlo hacía
        fallar recordatorios que estaban bien pedidos."""
        self.assertEqual(parsear("10 minutos"), AHORA + timedelta(minutes=10))

    def test_dentro_de(self):
        self.assertEqual(parsear("dentro de 2 horas"), AHORA + timedelta(hours=2))

    def test_numero_en_palabra(self):
        self.assertEqual(parsear("en dos horas"), AHORA + timedelta(hours=2))


class TestDias(unittest.TestCase):
    def test_manana(self):
        r = parsear("mañana a las 8")
        self.assertEqual((r.day, r.hour), (21, 8))

    def test_manana_periodo_y_dia_a_la_vez(self):
        """«mañana por la mañana» son las dos cosas: día siguiente y franja."""
        r = parsear("mañana por la mañana a las 7")
        self.assertEqual((r.day, r.hour), (21, 7))

    def test_pasado_manana(self):
        self.assertEqual(parsear("pasado mañana a las 10").day, 22)

    def test_dia_de_la_semana(self):
        """AHORA es lunes; «el viernes» es el 24."""
        r = parsear("el viernes a las 6 de la tarde")
        self.assertEqual((r.day, r.hour), (24, 18))

    def test_mismo_dia_va_a_la_semana_siguiente(self):
        """«el lunes» dicho un lunes por la noche es el lunes que viene."""
        self.assertEqual(parsear("el lunes a las 9").day, 27)

    def test_dia_y_mes(self):
        r = parsear("el 3 de agosto a las 11")
        self.assertEqual((r.day, r.month, r.hour), (3, 8, 11))

    def test_fecha_pasada_salta_al_ano_siguiente(self):
        """Sin año explícito, una fecha ya pasada es la del año que viene."""
        self.assertEqual(parsear("el 3 de febrero a las 9").year, 2027)

    def test_barras(self):
        r = parsear("24/07 a las 15:30")
        self.assertEqual((r.day, r.month, r.hour, r.minute), (24, 7, 15, 30))


class TestHoras(unittest.TestCase):
    def test_24h_explicita_no_se_toca(self):
        """«18:00» ya es notación de 24h: no hay que adivinar nada."""
        self.assertEqual(parsear("mañana a las 18:00").hour, 18)

    def test_medianoche_no_se_convierte_en_mediodia(self):
        """Regresión: «00:00» se convertía en las 12:00."""
        self.assertEqual(parsear("mañana a las 00:00").hour, 0)

    def test_hora_baja_se_asume_tarde(self):
        """«a las 6» rara vez son las 6 de la mañana."""
        self.assertEqual(parsear("mañana a las 6").hour, 18)

    def test_de_la_manana_manda(self):
        self.assertEqual(parsear("mañana a las 6 de la mañana").hour, 6)

    def test_y_media(self):
        self.assertEqual(parsear("mañana a las 5 y media").minute, 30)

    def test_mediodia(self):
        self.assertEqual(parsear("mañana al mediodía").hour, 12)

    def test_solo_hora_ya_pasada_es_manana(self):
        """A las 20:00, «a las 9 de la mañana» es mañana, no hoy."""
        self.assertEqual(parsear("a las 9 de la mañana").day, 21)


class TestDesplazamientoConHora(unittest.TestCase):
    """«en N días a las H» tiene que respetar la H.

    Se tiraba la hora y el aviso caía a la hora en que hablaste con Shana:
    pedirle «recuérdame el examen en 5 días a las 11» a la una de la tarde
    avisaba a la una. Lo raro es que «mañana a las 8» sí funcionaba, así que
    parecía cosa de la hora cuando era del «en N días».
    """

    AHORA = datetime(2026, 7, 21, 13, 12)

    def test_dias_con_hora(self):
        d = fechas.parsear("en 5 días a las 11", self.AHORA)
        self.assertEqual((d.day, d.hour, d.minute), (26, 11, 0))

    def test_semanas_con_hora(self):
        d = fechas.parsear("dentro de 2 semanas a las 8:30", self.AHORA)
        self.assertEqual((d.day, d.hour, d.minute), (4, 8, 30))

    def test_sin_hora_conserva_la_actual(self):
        """Sin «a las», «en 2 días» sigue siendo dentro de 48 horas exactas."""
        d = fechas.parsear("en 2 días", self.AHORA)
        self.assertEqual((d.day, d.hour, d.minute), (23, 13, 12))

    def test_horas_y_minutos_ignoran_la_hora_suelta(self):
        """«en 3 horas a las 5» se contradice; manda el desplazamiento."""
        d = fechas.parsear("en 3 horas a las 5", self.AHORA)
        self.assertEqual((d.hour, d.minute), (16, 12))

    def test_minutos_no_se_rompen(self):
        d = fechas.parsear("en 10 minutos", self.AHORA)
        self.assertEqual((d.hour, d.minute), (13, 22))


class TestNoSeEntiende(unittest.TestCase):
    def test_devuelve_none(self):
        """Mejor None que una fecha inventada: reminders.crear lo convierte en
        un error que el modelo puede leer y corregir."""
        for texto in ("", "pronto", "cuando puedas", "ahí luego"):
            self.assertIsNone(parsear(texto), f"{texto!r} debería ser None")

    def test_ingles_no_cuela_como_fecha_valida(self):
        """El 3b devolvía 'in 10 minutes'. Que falle es correcto: así el
        reintento con el mensaje original entra en juego."""
        self.assertIsNone(parsear("in 10 minutes"))


if __name__ == "__main__":
    unittest.main()
