"""Escalera de avisos de los recordatorios.

Un recordatorio no es un aviso, son varios que se van acercando. Las reglas
sutiles (franja nocturna, etiquetas) salieron de fallos concretos y por eso
están fijadas aquí.
"""
import unittest
from datetime import datetime, timedelta

from app import reminders

# Lunes 20 de julio de 2026, 20:00, con la zona local del sistema.
AHORA = datetime(2026, 7, 20, 20, 0).astimezone()


def avisos(vence):
    return reminders.planificar_avisos(vence, AHORA)


def horas_locales(plan):
    return [dt.astimezone().strftime("%d/%m %H:%M") for dt, _ in plan]


class TestEscalera(unittest.TestCase):
    def test_corto_plazo_no_se_escalona(self):
        """Para «en 45 minutos» ya lo tienes presente: sobra avisar antes."""
        plan = avisos(AHORA + timedelta(minutes=45))
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0][1], "ahora")

    def test_siempre_incluye_la_hora_exacta(self):
        for delta in (timedelta(hours=5), timedelta(days=2), timedelta(days=90)):
            plan = avisos(AHORA + delta)
            self.assertEqual(plan[-1][1], "ahora")
            self.assertEqual(plan[-1][0], AHORA + delta)

    def test_cuanto_mas_lejos_mas_avisos(self):
        cerca = len(avisos(AHORA + timedelta(hours=6)))
        medio = len(avisos(AHORA + timedelta(days=5)))
        lejos = len(avisos(AHORA + timedelta(days=60)))
        self.assertLess(cerca, medio)
        self.assertLess(medio, lejos)

    def test_examen_lejano_empieza_a_avisar_con_semanas(self):
        """El caso que motivó todo: saber del examen con tiempo de estudiar."""
        plan = avisos(AHORA + timedelta(days=60))
        primero = plan[0][0]
        self.assertGreater((AHORA + timedelta(days=60)) - primero, timedelta(days=20))

    def test_ningun_aviso_en_el_pasado_ni_despues_del_evento(self):
        vence = AHORA + timedelta(days=3)
        for cuando, _ in avisos(vence):
            self.assertGreater(cuando, AHORA)
            self.assertLessEqual(cuando, vence)

    def test_sin_avisos_repetidos(self):
        plan = avisos(AHORA + timedelta(days=30))
        momentos = [c for c, _ in plan]
        self.assertEqual(len(momentos), len(set(momentos)))

    def test_orden_cronologico(self):
        plan = avisos(AHORA + timedelta(days=10))
        self.assertEqual([c for c, _ in plan], sorted(c for c, _ in plan))


class TestFranjaNocturna(unittest.TestCase):
    def test_no_suena_de_madrugada(self):
        """Ningún aviso previo entre las 22:00 y las 08:00."""
        plan = avisos(AHORA + timedelta(days=5))
        for cuando, etiqueta in plan[:-1]:  # el último es la hora que eligió el usuario
            hora = cuando.astimezone().hour
            self.assertFalse(
                hora >= reminders.NOCHE_DESDE or hora < reminders.NOCHE_HASTA,
                f"aviso nocturno a las {hora}:00 ({etiqueta})",
            )

    def test_evento_de_madrugada_avisa_la_tarde_anterior(self):
        """Un vuelo a las 06:00 se quedaba con UN solo aviso: los previos caían
        de noche y empujarlos a las 08:00 los dejaba después del vuelo."""
        vuelo = (AHORA + timedelta(days=1)).replace(hour=6, minute=0)
        plan = avisos(vuelo)
        self.assertGreater(len(plan), 1, "un vuelo de madrugada necesita aviso previo")
        previo = plan[0][0].astimezone()
        self.assertLess(previo, vuelo)
        self.assertGreater(previo, AHORA)

    def test_la_hora_exacta_se_respeta_aunque_sea_de_noche(self):
        """La eligió el usuario: no se mueve."""
        vuelo = (AHORA + timedelta(days=1)).replace(hour=6, minute=0)
        self.assertEqual(avisos(vuelo)[-1][0], vuelo)


class TestEtiquetas(unittest.TestCase):
    def test_la_etiqueta_dice_la_verdad(self):
        """Se calculaban antes de mover los avisos nocturnos, así que uno
        empujado de las 05:00 a las 08:00 seguía diciendo «en 6 horas»."""
        vence = AHORA + timedelta(days=5)
        for cuando, etiqueta in avisos(vence):
            esperada = reminders._etiqueta_restante(vence - cuando)
            self.assertEqual(etiqueta, esperada)

    def test_formato_en_espanol(self):
        casos = [
            (timedelta(0), "ahora"),
            (timedelta(minutes=30), "en 30 minutos"),
            (timedelta(hours=1), "en 1 hora"),
            (timedelta(hours=2), "en 2 horas"),
            (timedelta(days=1), "mañana"),
            (timedelta(days=3), "en 3 días"),
            (timedelta(days=7), "en 1 semana"),
        ]
        for delta, texto in casos:
            self.assertEqual(reminders._etiqueta_restante(delta), texto)


class TestLegible(unittest.TestCase):
    def test_dias_y_meses_en_espanol(self):
        """Con `strftime` salía «Friday 24 de July»: el locale del sistema está
        en inglés y no se puede dar por hecho que exista el español."""
        texto = reminders.legible(datetime(2026, 7, 24, 18, 0).astimezone())
        self.assertIn("viernes", texto)
        self.assertIn("julio", texto)
        self.assertIn("18:00", texto)


if __name__ == "__main__":
    unittest.main()
