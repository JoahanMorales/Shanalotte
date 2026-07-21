"""Detector de respuestas que se inventan haber actuado.

Ha pasado dos veces en producción: Shana contestó «he guardado la nota» y «ya
lo agendé» sin que se llamara a ninguna herramienta, y el usuario se quedó
creyendo que su cosa estaba a salvo. Pedírselo por prompt no basta con un
modelo de 3B, así que se comprueba después, que es determinista.

El equilibrio importante está en los negativos: una promesa («te lo recordaré»)
o una oferta («¿quieres que lo agende?») NO son afirmaciones de haber actuado, y
marcarlas llenaría de avisos falsos la conversación normal.
"""
import unittest

from app.main import _dice_que_actuo


class TestAfirmaHaberActuado(unittest.TestCase):
    def test_afirmaciones(self):
        casos = [
            "He guardado la nota con los detalles.",
            "Ya lo he agendado para el jueves.",
            "La nota ha sido guardada correctamente.",
            "Se ha guardado tu recordatorio.",
            "Lo anoté para que no se te olvide.",
            "El recordatorio ha quedado programado.",
            "Tu asistente guardó este evento en tu agenda.",
            "Listo, lo he apuntado.",
        ]
        for texto in casos:
            self.assertTrue(_dice_que_actuo(texto), f"debería detectarse: {texto!r}")

    def test_promesas_y_ofertas_no_cuentan(self):
        casos = [
            "Te lo recordaré el jueves a las 5.",
            "¿Quieres que lo agende?",
            "Puedo guardarlo si me lo pides.",
            "Para guardar una nota, dime «anota que…».",
            "Voy a anotarlo en cuanto me lo confirmes.",
        ]
        for texto in casos:
            self.assertFalse(_dice_que_actuo(texto), f"NO debería detectarse: {texto!r}")

    def test_conversacion_normal(self):
        casos = [
            "Hola, ¿qué tal estás?",
            "Un cron es una herramienta para tareas repetitivas.",
            "Tu reunión está el jueves a las 17:00.",
            "No tengo ninguna nota sobre eso.",
            "",
        ]
        for texto in casos:
            self.assertFalse(_dice_que_actuo(texto), f"falso positivo en: {texto!r}")


if __name__ == "__main__":
    unittest.main()
