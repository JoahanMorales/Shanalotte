"""Cómo se le devuelve al modelo lo que hizo una herramienta.

El fallo que reproduce esta prueba salió al cambiar de modelo. El router
ejecutaba la herramienta y le pasaba el resultado al modelo en un único mensaje
`{"role": "tool", ...}`. Con qwen2.5 colaba; la plantilla de chat de Gemma 4
**descarta** un `tool` que no venga precedido del `assistant` con su
`tool_calls`, así que el contenido no llegaba y el modelo respondía como si la
herramienta no hubiera devuelto nada:

    usuario:  ¿qué anoté sobre el wifi?
    buscar_notas -> 1 nota encontrada
    Shana:    «No tengo ninguna nota guardada sobre el Wi-Fi.»

Lo mismo con el horario, y sin un solo error en el log: la herramienta se
ejecutaba bien, el evento salía por el NDJSON y la interfaz lo pintaba. Solo
fallaba lo que el modelo llegaba a leer.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app import config, main, ollama_client


class TestParejaAssistantTool(unittest.TestCase):
    def test_la_pareja_va_en_orden(self):
        msgs = ollama_client.mensajes_de_herramienta(
            "buscar_notas", {"consulta": "wifi"}, "El wifi del taller es TALLER2024."
        )
        self.assertEqual([m["role"] for m in msgs], ["assistant", "tool"])
        llamada = msgs[0]["tool_calls"][0]["function"]
        self.assertEqual(llamada["name"], "buscar_notas")
        self.assertEqual(llamada["arguments"], {"consulta": "wifi"})
        self.assertEqual(msgs[1]["name"], "buscar_notas")
        self.assertIn("TALLER2024", msgs[1]["content"])

    def test_sin_argumentos_sigue_siendo_una_llamada_valida(self):
        """`consultar_horario` no lleva argumentos y aun así necesita su pareja."""
        msgs = ollama_client.mensajes_de_herramienta("consultar_horario", {}, "AHORA MISMO no tiene clase.")
        self.assertEqual(msgs[0]["tool_calls"][0]["function"]["arguments"], {})
        self.assertEqual(msgs[1]["role"], "tool")


class TestChatMandaLaPareja(unittest.TestCase):
    """Lo que de verdad importa: que /api/chat se lo pase así al modelo."""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self._original = config.DATA_DIR
        config.DATA_DIR = Path(self._dir.name)

    def tearDown(self):
        config.DATA_DIR = self._original
        self._dir.cleanup()

    def test_el_resultado_de_la_herramienta_llega_con_su_assistant(self):
        capturado: dict = {}

        async def falso_stream_chat(messages, herramientas=None, user_id=""):
            capturado["messages"] = messages
            yield {"type": "token", "text": "vale"}

        async def falso_ejecutar(nombre, args, user_id, mensaje_usuario=""):
            return ({"type": "tool_start", "tool": nombre, "detalle": ""},
                    {"type": "tool_result", "tool": nombre, "ok": True,
                     "contenido": "El wifi del taller es TALLER2024."})

        async def falso_planificar(mensaje):
            return {"herramienta": "buscar_notas", "args": {"consulta": "wifi"}}

        with mock.patch.multiple(config, MEMORY=False, RECORDATORIOS=False,
                                 NOTAS=True, WEB_SEARCH=False, HORARIO=False), \
             mock.patch.object(main.router, "planificar", falso_planificar), \
             mock.patch.object(main.ollama_client, "ejecutar", falso_ejecutar), \
             mock.patch.object(main.ollama_client, "stream_chat", falso_stream_chat):
            cliente = TestClient(main.app)
            r = cliente.post("/api/chat", json={
                "messages": [{"role": "user", "content": "¿qué anoté sobre el wifi?"}]})

        self.assertEqual(r.status_code, 200)
        eventos = [json.loads(l) for l in r.text.splitlines() if l.strip()]
        self.assertIn("tool_result", [e["type"] for e in eventos])

        enviados = capturado["messages"]
        self.assertEqual([m["role"] for m in enviados[-2:]], ["assistant", "tool"],
                         "el `tool` tiene que ir precedido de su `assistant`; suelto, "
                         "Gemma 4 lo descarta y el resultado no llega al modelo")
        self.assertTrue(enviados[-2].get("tool_calls"))
        self.assertIn("TALLER2024", enviados[-1]["content"])


if __name__ == "__main__":
    unittest.main()
