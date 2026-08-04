"""La lista de herramientas activas es el filtro del router — y se desincronizó.

El fallo que reprodujo esta prueba: `router.py` clasificaba «los martes tengo
Robótica de 11 a 13 en el A-204» como CLASES y devolvía un plan con
`guardar_horario`, pero `main.herramientas_activas()` nunca incluyó las
herramientas del horario. En `main.chat` el plan solo se ejecuta si su
herramienta está en esa lista, así que **se descartaba en silencio**: ni error,
ni log, ni fila en la tabla. Desde fuera se veía a Shana contestando «he
programado tu clase» con `/api/horario` vacío, y lo único que lo delataba era la
red de seguridad de `_dice_que_actuo()`.

Ese silencio es lo que hace falta cubrir aquí: añadir una herramienta nueva en
`router.py` y olvidar habilitarla no rompe nada de forma visible, así que
ninguna prueba de las otras lo iba a notar.
"""
import ast
import unittest
from pathlib import Path
from unittest import mock

from app import config, ollama_client
from app.main import herramientas_activas

_ROUTER_PY = Path(__file__).resolve().parents[1] / "app" / "router.py"


def _herramientas_que_pide_el_router() -> set[str]:
    """Nombres literales que `planificar()` puede devolver.

    Se leen del código en vez de llamar al router porque planificar() habla con
    el modelo: aquí interesa el cableado, que es determinista, no lo que decida
    un LLM.
    """
    arbol = ast.parse(_ROUTER_PY.read_text(encoding="utf-8"))
    nombres = set()
    for nodo in ast.walk(arbol):
        if not isinstance(nodo, ast.Dict):
            continue
        for clave, valor in zip(nodo.keys, nodo.values):
            if (isinstance(clave, ast.Constant) and clave.value == "herramienta"
                    and isinstance(valor, ast.Constant)
                    and isinstance(valor.value, str)):
                nombres.add(valor.value)
    return nombres


class TestHerramientasActivas(unittest.TestCase):
    def test_el_router_no_pide_nada_desconocido(self):
        """Toda herramienta que el router puede pedir tiene que existir."""
        pedidas = _herramientas_que_pide_el_router()
        self.assertTrue(pedidas, "no se encontró ningún plan en router.py")
        self.assertEqual(pedidas - set(ollama_client.HERRAMIENTAS), set())

    def test_todo_lo_que_pide_el_router_esta_habilitado(self):
        """El fallo del horario: pedirla y no tenerla habilitada la descarta."""
        with mock.patch.multiple(config, WEB_SEARCH=True, RECORDATORIOS=True,
                                 NOTAS=True, HORARIO=True):
            activas = set(herramientas_activas())
        faltan = _herramientas_que_pide_el_router() - activas
        self.assertEqual(
            faltan, set(),
            f"el router puede pedir {sorted(faltan)} y main las descartaría en silencio",
        )

    def test_no_se_habilita_nada_que_no_exista(self):
        """Al revés: un nombre mal escrito aquí también se descarta callando."""
        with mock.patch.multiple(config, WEB_SEARCH=True, RECORDATORIOS=True,
                                 NOTAS=True, HORARIO=True):
            activas = set(herramientas_activas())
        self.assertEqual(activas - set(ollama_client.HERRAMIENTAS), set())

    def test_cada_interruptor_quita_lo_suyo(self):
        with mock.patch.multiple(config, WEB_SEARCH=True, RECORDATORIOS=True,
                                 NOTAS=True, HORARIO=False):
            activas = set(herramientas_activas())
        self.assertNotIn("guardar_horario", activas)
        self.assertNotIn("consultar_horario", activas)
        self.assertIn("crear_nota", activas)

        with mock.patch.multiple(config, WEB_SEARCH=False, RECORDATORIOS=False,
                                 NOTAS=False, HORARIO=False):
            self.assertEqual(herramientas_activas(), [])

    def test_con_imagenes_no_hay_herramientas(self):
        """Con una foto se va directo al modelo: el clasificador solo ve texto."""
        with mock.patch.multiple(config, WEB_SEARCH=True, RECORDATORIOS=True,
                                 NOTAS=True, HORARIO=True):
            self.assertEqual(herramientas_activas(hay_imagenes=True), [])


if __name__ == "__main__":
    unittest.main()
