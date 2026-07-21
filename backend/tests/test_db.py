"""Migraciones de SQLite.

Existe porque estos fallos tiraron el backend en bucle de reinicio dos veces el
mismo día, y los dos se habrían visto aquí en un segundo:

  - un `CREATE INDEX` sobre una columna que añade la migración, puesto en el
    esquema (que corre antes): «no such column: titulo_norm»
  - el índice FTS sin reconstruir tras recrearlo, porque `COUNT(*)` sobre una
    tabla con `content=` cuenta la tabla real y no el índice: el primer UPDATE
    moría con «database disk image is malformed»

La prueba clave no es que arranque, es que arranque **sobre una base que ya
existía con datos dentro**, que es el caso real.
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import config, db


class BaseTemporal(unittest.TestCase):
    """Cada prueba con su propia base en un directorio temporal."""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self._original = config.DATA_DIR
        config.DATA_DIR = Path(self._dir.name)
        db._RUTA = config.DATA_DIR / "shana.db"

    def tearDown(self):
        config.DATA_DIR = self._original
        db._RUTA = self._original / "shana.db"
        self._dir.cleanup()


class TestMigraciones(BaseTemporal):
    def test_arranque_en_limpio(self):
        db.inicializar()
        with db.conectar() as cx:
            tablas = {f[0] for f in cx.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()}
        self.assertIn("notas", tablas)
        self.assertIn("recordatorios", tablas)
        self.assertIn("nota_enlaces", tablas)
        self.assertIn("notas_fts", tablas)

    def test_es_idempotente(self):
        """Arrancar el backend N veces no puede romper nada."""
        for _ in range(3):
            db.inicializar()
        with db.conectar() as cx:
            self.assertEqual(cx.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_migra_una_base_vieja_con_datos(self):
        """El caso que reventó: esquema antiguo, con filas, y se migra encima."""
        cx = sqlite3.connect(db._RUTA)
        cx.executescript(
            """
            CREATE TABLE notas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                texto TEXT NOT NULL,
                creada_en TEXT NOT NULL
            );
            CREATE TABLE recordatorios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                texto TEXT NOT NULL,
                vence_en TEXT NOT NULL,
                creado_en TEXT NOT NULL,
                notificado_en TEXT,
                visto_en TEXT
            );
            CREATE TABLE suscripciones (
                endpoint TEXT PRIMARY KEY, datos TEXT NOT NULL, creada_en TEXT NOT NULL
            );
            CREATE VIRTUAL TABLE notas_fts USING fts5(
                texto, content='notas', content_rowid='id'
            );
            """
        )
        cx.execute(
            "INSERT INTO notas (user_id, texto, creada_en) VALUES (?,?,?)",
            ("joahan", "el wifi del taller es TALLER2024", "2026-07-01T00:00:00+00:00"),
        )
        cx.commit()
        cx.close()

        db.inicializar()  # no debe lanzar

        with db.conectar() as cx:
            columnas = {f[1] for f in cx.execute("PRAGMA table_info(notas)").fetchall()}
            self.assertIn("titulo", columnas)
            self.assertIn("titulo_norm", columnas)
            # El dato de antes sigue ahí: migrar no puede perder notas.
            self.assertEqual(cx.execute("SELECT COUNT(*) FROM notas").fetchone()[0], 1)

    def test_actualizar_tras_migrar_no_corrompe_el_indice(self):
        """El «database disk image is malformed» exacto.

        Tras recrear el índice FTS hay que reconstruirlo; si no, el disparador
        de UPDATE intenta borrar de un índice vacío y SQLite da la base por
        corrupta.
        """
        cx = sqlite3.connect(db._RUTA)
        cx.executescript(
            """
            CREATE TABLE notas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL, texto TEXT NOT NULL, creada_en TEXT NOT NULL
            );
            CREATE VIRTUAL TABLE notas_fts USING fts5(
                texto, content='notas', content_rowid='id'
            );
            """
        )
        cx.execute(
            "INSERT INTO notas (user_id, texto, creada_en) VALUES ('joahan','hola','x')"
        )
        cx.commit()
        cx.close()

        db.inicializar()
        with db.conectar() as cx:
            cx.execute("UPDATE notas SET texto = 'adios' WHERE id = 1")
            self.assertEqual(cx.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_el_indice_fts_queda_poblado(self):
        """Reconstruir de verdad, no solo no fallar: hay que poder buscar."""
        db.inicializar()
        with db.conectar() as cx:
            cx.execute(
                "INSERT INTO notas (user_id, titulo, titulo_norm, texto, creada_en) "
                "VALUES ('joahan','Wifi','wifi','clave TALLER2024','x')"
            )
        db.inicializar()  # simula un reinicio del backend
        with db.conectar() as cx:
            filas = cx.execute(
                "SELECT rowid FROM notas_fts WHERE notas_fts MATCH '\"taller2024\"'"
            ).fetchall()
        self.assertEqual(len(filas), 1)


if __name__ == "__main__":
    unittest.main()
