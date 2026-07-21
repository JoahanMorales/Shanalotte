"""Suscripciones push: que un teléfono cuente como un teléfono.

Existe por un fallo que llegó a producción y que la escalera de avisos volvía
especialmente molesto: el mismo iPhone acabó con **cuatro** suscripciones y una
sola reunión disparó tres notificaciones idénticas.

La causa era que `guardar_suscripcion` hacía `ON CONFLICT(endpoint)`, y el
endpoint no identifica al aparato: al reinstalar la PWA el navegador emite uno
nuevo, así que cada reinstalación dejaba una fila más y ninguna se iba nunca
(Apple no caduca las viejas, siguen aceptando entregas, y por eso la limpieza
por 404/410 tampoco las veía).

Se arregla en dos capas, y las dos se prueban aquí porque ninguna basta sola:
el `dispositivo` cubre la reinstalación normal, y la poda por antigüedad cubre
justo el caso que el `dispositivo` no puede cubrir — reinstalar borra el
localStorage y con él el identificador.
"""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import config, db, push


def _sub(endpoint: str) -> dict:
    return {"endpoint": endpoint, "keys": {"p256dh": "clave", "auth": "auth"}}


def _cuantas() -> int:
    with db.conectar() as cx:
        return cx.execute("SELECT COUNT(*) FROM suscripciones").fetchone()[0]


class BasePush(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self._original = config.DATA_DIR
        config.DATA_DIR = Path(self._dir.name)
        db._RUTA = config.DATA_DIR / "shana.db"
        db.inicializar()

    def tearDown(self):
        config.DATA_DIR = self._original
        db._RUTA = self._original / "shana.db"
        self._dir.cleanup()


class TestUnAparatoUnaSuscripcion(BasePush):
    def test_reinstalar_no_duplica(self):
        """El caso exacto de producción: mismo teléfono, endpoint nuevo."""
        push.guardar_suscripcion(_sub("https://web.push.apple.com/AAA"), "tel-1")
        push.guardar_suscripcion(_sub("https://web.push.apple.com/BBB"), "tel-1")
        push.guardar_suscripcion(_sub("https://web.push.apple.com/CCC"), "tel-1")

        self.assertEqual(_cuantas(), 1, "tres reinstalaciones dejaron más de una fila")
        with db.conectar() as cx:
            vivo = cx.execute("SELECT endpoint FROM suscripciones").fetchone()[0]
        self.assertTrue(vivo.endswith("CCC"), "debe quedar la última, no la primera")

    def test_aparatos_distintos_conviven(self):
        """El arreglo no puede cargarse el caso legítimo de dos aparatos."""
        push.guardar_suscripcion(_sub("https://web.push.apple.com/AAA"), "tel-1")
        push.guardar_suscripcion(_sub("https://fcm.googleapis.com/BBB"), "portatil")
        self.assertEqual(_cuantas(), 2)

    def test_resuscribir_igual_refresca_sin_duplicar(self):
        push.guardar_suscripcion(_sub("https://web.push.apple.com/AAA"), "tel-1")
        push.guardar_suscripcion(_sub("https://web.push.apple.com/AAA"), "tel-1")
        self.assertEqual(_cuantas(), 1)

    def test_sin_dispositivo_no_borra_nada(self):
        """Un cliente viejo que no manda `dispositivo` no debe barrer la tabla."""
        push.guardar_suscripcion(_sub("https://web.push.apple.com/AAA"), "tel-1")
        push.guardar_suscripcion(_sub("https://web.push.apple.com/BBB"), "")
        self.assertEqual(_cuantas(), 2)


class TestPoda(BasePush):
    def _envejecer(self, endpoint: str, dias: int) -> None:
        viejo = (datetime.now(timezone.utc) - timedelta(days=dias)).isoformat()
        with db.conectar() as cx:
            cx.execute(
                "UPDATE suscripciones SET vista_en = ? WHERE endpoint = ?",
                (viejo, endpoint),
            )

    def test_retira_las_que_no_dan_senales(self):
        push.guardar_suscripcion(_sub("https://web.push.apple.com/VIEJA"), "")
        push.guardar_suscripcion(_sub("https://web.push.apple.com/VIVA"), "tel-1")
        self._envejecer("https://web.push.apple.com/VIEJA", 40)

        self.assertEqual(push.podar(), 1)
        with db.conectar() as cx:
            queda = cx.execute("SELECT endpoint FROM suscripciones").fetchall()
        self.assertEqual(len(queda), 1)
        self.assertTrue(queda[0][0].endswith("VIVA"))

    def test_no_toca_las_recientes(self):
        push.guardar_suscripcion(_sub("https://web.push.apple.com/AAA"), "tel-1")
        self._envejecer("https://web.push.apple.com/AAA", 5)
        self.assertEqual(push.podar(), 0)
        self.assertEqual(_cuantas(), 1)

    def test_refrescar_salva_de_la_poda(self):
        """Abrir la app renueva `vista_en`, que es lo que la mantiene viva."""
        push.guardar_suscripcion(_sub("https://web.push.apple.com/AAA"), "tel-1")
        self._envejecer("https://web.push.apple.com/AAA", 40)
        # El cliente da señales de vida antes de que se pode.
        push.guardar_suscripcion(_sub("https://web.push.apple.com/AAA"), "tel-1")
        self.assertEqual(push.podar(), 0)
        self.assertEqual(_cuantas(), 1)


class TestMigracionSuscripciones(BasePush):
    def test_fila_anterior_a_las_columnas_recibe_vista_en(self):
        """Sin rellenar, `vista_en` quedaría NULL y la poda no la vería jamás."""
        ahora = datetime.now(timezone.utc).isoformat()
        with db.conectar() as cx:
            cx.execute(
                "INSERT INTO suscripciones (endpoint, datos, creada_en, vista_en) "
                "VALUES (?,?,?,NULL)",
                ("https://web.push.apple.com/ANTIGUA", json.dumps(_sub("x")), ahora),
            )
        db.inicializar()  # vuelve a migrar, como al reiniciar el backend
        with db.conectar() as cx:
            vista = cx.execute(
                "SELECT vista_en FROM suscripciones WHERE endpoint LIKE '%ANTIGUA'"
            ).fetchone()[0]
        self.assertIsNotNone(vista, "una fila con vista_en NULL es inmortal")


if __name__ == "__main__":
    unittest.main()
