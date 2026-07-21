"""Notas: títulos, búsqueda y enlaces entre ellas."""
import tempfile
import unittest
from pathlib import Path

from app import config, db, notes

U = "prueba"


class BaseNotas(unittest.TestCase):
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

    def crear(self, titulo, texto):
        return notes.crear(U, texto, titulo)["id"]

    def salientes(self, nota_id):
        return {e["titulo"] for e in notes.obtener(U, nota_id)["enlaces"]}

    def entrantes(self, nota_id):
        return {e["titulo"] for e in notes.obtener(U, nota_id)["retroenlaces"]}


class TestNormalizacion(unittest.TestCase):
    def test_quita_tildes_y_mayusculas(self):
        """SQLite no sabe quitar tildes: por eso `titulo_norm` es una columna."""
        self.assertEqual(notes.normalizar("Taller de Ramón"), "taller de ramon")
        self.assertEqual(notes.normalizar("  CAFÉ   con   leche "), "cafe con leche")

    def test_extrae_enlaces(self):
        self.assertEqual(notes.extraer_enlaces("ver [[Uno]] y [[Dos]]"), ["Uno", "Dos"])

    def test_enlace_con_alias(self):
        self.assertEqual(notes.extraer_enlaces("[[Taller de Ramón|el taller]]"),
                         ["Taller de Ramón"])

    def test_no_repite_el_mismo_destino(self):
        self.assertEqual(notes.extraer_enlaces("[[Uno]] y otra vez [[uno]]"), ["Uno"])

    def test_titulo_automatico_no_arrastra_los_corchetes(self):
        self.assertEqual(notes.titulo_automatico("me gusta [[Melanie]]"),
                         "me gusta Melanie")


class TestEnlacesManuales(BaseNotas):
    def test_enlace_basico(self):
        a = self.crear("Taller de Ramón", "Desguace en Toledo.")
        b = self.crear("Camión", "Lo recojo en el [[Taller de Ramón]].")
        self.assertEqual(self.salientes(b), {"Taller de Ramón"})
        self.assertEqual(self.entrantes(a), {"Camión"})

    def test_enlace_sin_tildes_encuentra_la_nota(self):
        self.crear("Taller de Ramón", "Desguace.")
        b = self.crear("Nota", "ver [[taller de ramon]]")
        enlace = notes.obtener(U, b)["enlaces"][0]
        self.assertTrue(enlace["existe"])

    def test_enlace_a_nota_inexistente_es_fantasma(self):
        b = self.crear("Pendientes", "Falta [[Comprar herramientas]].")
        enlace = notes.obtener(U, b)["enlaces"][0]
        self.assertFalse(enlace["existe"])
        self.assertEqual(enlace["titulo"], "Comprar herramientas")

    def test_el_fantasma_se_reconecta_al_crear_la_nota(self):
        """En Obsidian enlazas primero y escribes la nota después."""
        b = self.crear("Pendientes", "Falta [[Comprar herramientas]].")
        self.crear("Comprar herramientas", "Llave inglesa y alicates.")
        self.assertTrue(notes.obtener(U, b)["enlaces"][0]["existe"])

    def test_editar_quita_los_enlaces_viejos(self):
        a = self.crear("Destino", "x")
        b = self.crear("Origen", "ver [[Destino]]")
        notes.actualizar(U, b, "Origen", "ya no enlazo a nadie")
        self.assertEqual(self.salientes(b), set())
        self.assertEqual(self.entrantes(a), set())


class TestEnlacesAutomaticos(BaseNotas):
    def test_menciona_el_titulo_de_otra_nota(self):
        """Sin escribir [[ ]]: Shana lo deduce."""
        self.crear("Taller de Ramón", "Desguace en Toledo.")
        b = self.crear("Camión", "Lo recojo en el taller de Ramón el martes.")
        self.assertEqual(self.salientes(b), {"Taller de Ramón"})

    def test_marca_el_enlace_como_automatico(self):
        self.crear("Taller de Ramón", "Desguace.")
        b = self.crear("Camión", "Voy al taller de Ramón.")
        self.assertTrue(notes.obtener(U, b)["enlaces"][0]["auto"])

    def test_el_explicito_gana_al_automatico(self):
        self.crear("Taller de Ramón", "Desguace.")
        b = self.crear("Camión", "Ver [[Taller de Ramón]] y el taller de Ramón otra vez.")
        enlaces = notes.obtener(U, b)["enlaces"]
        self.assertEqual(len(enlaces), 1)
        self.assertFalse(enlaces[0]["auto"])

    def test_tambien_hacia_atras(self):
        """La nota nueva la mencionaban otras de antes: deben conectarse.
        Es el caso normal — anotas algo y le dedicas su nota después."""
        vieja = self.crear("Papeles", "Hay que llevar los del camión Iveco.")
        self.crear("Camión Iveco", "Matrícula 1234ABC.")
        self.assertEqual(self.salientes(vieja), {"Camión Iveco"})

    def test_no_enlaza_titulos_cortos(self):
        """«ITV» aparece en cualquier sitio; enlazarlo llena el grafo de ruido."""
        self.crear("ITV", "Caduca en marzo.")
        b = self.crear("Coche", "Hay que pasar la ITV pronto.")
        self.assertEqual(self.salientes(b), set())

    def test_respeta_limites_de_palabra(self):
        """«café» no debe enlazar desde «cafetería»."""
        self.crear("Café", "Molido, no en grano.")
        b = self.crear("Barrio", "Abrieron una cafetería nueva.")
        self.assertEqual(self.salientes(b), set())

    def test_no_se_enlaza_consigo_misma(self):
        a = self.crear("Melanie", "Melanie es la novia de Joahan.")
        self.assertEqual(self.salientes(a), set())

    def test_reconstruir_recalcula_todo(self):
        self.crear("Taller de Ramón", "Desguace.")
        self.crear("Camión", "Voy al taller de Ramón.")
        self.assertGreater(notes.reconstruir_enlaces(U), 0)


class TestBusqueda(BaseNotas):
    def test_encuentra_sin_tildes(self):
        self.crear("Camión", "Lo recojo el 3 de agosto.")
        self.assertEqual(len(notes.buscar(U, "camion")), 1)

    def test_busca_en_el_titulo(self):
        self.crear("Wifi del taller", "La clave es TALLER2024.")
        self.assertEqual(len(notes.buscar(U, "wifi")), 1)

    def test_sin_resultados_devuelve_vacio(self):
        """Debe poder decir «no tengo nada de eso» en vez de inventárselo."""
        self.crear("Café", "Se acabó.")
        self.assertEqual(notes.buscar(U, "submarino nuclear"), [])

    def test_consulta_con_caracteres_raros_no_revienta(self):
        """FTS5 tiene su propia sintaxis: un apóstrofo o un `*` sueltos hacían
        que la consulta fallara con un error de sintaxis."""
        self.crear("Café", "Se acabó.")
        for consulta in ("¿qué anoté del café?", "a*b", 'comillas " sueltas', "NEAR(x)"):
            notes.buscar(U, consulta)  # no debe lanzar

    def test_no_duplica_la_misma_nota(self):
        self.crear("Café", "Se acabó el café.")
        segunda = notes.crear(U, "Se acabó el café.", "Café")
        self.assertTrue(segunda.get("duplicada"))


class TestGrafo(BaseNotas):
    def test_nodos_y_aristas(self):
        self.crear("A", "ver [[B]]")
        self.crear("B", "contenido")
        g = notes.grafo(U)
        self.assertEqual(len(g["nodos"]), 2)
        self.assertEqual(len(g["aristas"]), 1)

    def test_el_grado_cuenta_las_conexiones(self):
        self.crear("Centro", "nada")
        self.crear("Uno", "ver [[Centro]]")
        self.crear("Dos", "ver [[Centro]]")
        g = notes.grafo(U)
        centro = next(n for n in g["nodos"] if n["titulo"] == "Centro")
        self.assertEqual(centro["grado"], 2)

    def test_nodo_fantasma_conserva_las_mayusculas(self):
        self.crear("Pendientes", "falta [[Comprar Herramientas]]")
        g = notes.grafo(U)
        fantasma = next(n for n in g["nodos"] if not n["existe"])
        self.assertEqual(fantasma["titulo"], "Comprar Herramientas")

    def test_borrar_una_nota_no_deja_aristas_rotas(self):
        a = self.crear("A", "contenido")
        self.crear("B", "ver [[A]]")
        notes.borrar(U, a)
        g = notes.grafo(U)
        ids = {n["id"] for n in g["nodos"]}
        for arista in g["aristas"]:
            self.assertIn(arista["origen"], ids)
            self.assertIn(arista["destino"], ids)


if __name__ == "__main__":
    unittest.main()
