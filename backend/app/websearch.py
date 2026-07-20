"""Búsqueda web — la herramienta `buscar_web` que se le ofrece al modelo.

Usa el endpoint "lite" de DuckDuckGo: no necesita API key ni contenedor propio,
y devuelve HTML mínimo que se parsea con la stdlib. Sólo se extraen los
*snippets* de los resultados, nunca las páginas completas: el modelo corre con
4096 tokens de contexto en la Jetson y descargar páginas enteras lo ahogaría.

Privacidad: buscar **saca la consulta del dispositivo** (modo Híbrido, ver
SECURITY.md). Por eso la herramienta se activa con SHANA_WEB_SEARCH.

Cuando se quiera aislamiento total, el reemplazo natural es SearXNG self-hosted
(ver ROADMAP.md › Fase 6): basta reimplementar `search()`.
"""
import asyncio
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlparse

import httpx

_ENDPOINT = "https://lite.duckduckgo.com/lite/"

# Sin un User-Agent de navegador, DuckDuckGo responde con una página vacía.
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
}

MAX_RESULTS = 5
_SNIPPET_CHARS = 280


class _ResultParser(HTMLParser):
    """Extrae (título, url, snippet) de la tabla de resultados de DDG lite.

    Los anuncios viven en filas `<tr class="result-sponsored">`; se descartan,
    porque pasarle publicidad al modelo como si fuera información lo lleva a
    responder cualquier cosa.
    """

    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict[str, str]] = []
        self._sponsored = False
        self._grab_title = False
        self._grab_snippet = False
        self._title: list[str] = []
        self._url = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {k: (v or "") for k, v in attrs}
        classes = attr.get("class", "").split()

        if tag == "tr":
            # Cada fila declara si es patrocinada; el flag dura hasta la siguiente fila.
            self._sponsored = "result-sponsored" in classes
        elif tag == "a" and "result-link" in classes:
            if not self._sponsored:
                self._grab_title = True
                self._title = []
                self._url = _clean_url(attr.get("href", ""))
        elif tag == "td" and "result-snippet" in classes:
            self._grab_snippet = not self._sponsored

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._grab_title:
            self._grab_title = False
            title = "".join(self._title).strip()
            if title and self._url:
                self.results.append({"titulo": title, "url": self._url, "resumen": ""})
        elif tag == "td" and self._grab_snippet:
            self._grab_snippet = False

    def handle_data(self, data: str) -> None:
        if self._grab_title:
            self._title.append(data)
        elif self._grab_snippet and self.results:
            # El snippet va en una fila posterior al enlace: pertenece al último resultado.
            current = self.results[-1]["resumen"]
            current = (current + " " + data.strip()).strip()
            self.results[-1]["resumen"] = current[:_SNIPPET_CHARS]


def _clean_url(href: str) -> str:
    """Resuelve los enlaces de redirección de DDG (`/l/?uddg=...`) a la URL real."""
    if not href:
        return ""
    if "uddg=" in href:
        target = parse_qs(urlparse(href).query).get("uddg")
        if target:
            return unquote(target[0])
    if href.startswith("//"):
        href = "https:" + href
    # Los anuncios que se cuelan apuntan al redirector de ads; no son resultados.
    if "duckduckgo.com/y.js" in href or href.startswith("https://www.bing.com/a"):
        return ""
    return href


def _parse(html_text: str) -> list[dict[str, str]]:
    parser = _ResultParser()
    parser.feed(html_text)
    return [r for r in parser.results if r["url"]][:MAX_RESULTS]


async def search(query: str) -> list[dict[str, str]]:
    """Busca en DuckDuckGo y devuelve hasta MAX_RESULTS resultados limpios."""
    async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
        response = await client.post(
            _ENDPOINT, data={"q": query}, headers=_HEADERS
        )
        response.raise_for_status()
    # El parseo es CPU-bound y bloquea el event loop; en la Jetson conviene apartarlo.
    return await asyncio.to_thread(_parse, response.text)


def format_results(query: str, results: list[dict[str, str]]) -> str:
    """Formatea los resultados para devolvérselos al modelo como mensaje `tool`.

    **Sin URLs a propósito.** Un modelo de 3B no puede copiar una URL larga sin
    corromperla: al reescribirla de memoria inventa enlaces que no existen. Las
    URLs viajan aparte a la interfaz (evento `tool_result`), que las pinta como
    fuentes con enlace real. El modelo sólo cita por número.
    """
    if not results:
        return f"La búsqueda de «{query}» no devolvió resultados."

    lines = [
        f"Resultados de búsqueda para «{query}»:",
        "",
    ]
    for i, r in enumerate(results, 1):
        lines.append(f"[{i}] {r['titulo']}")
        if r["resumen"]:
            lines.append(f"    {r['resumen']}")
    lines += [
        "",
        "Responde con tus propias palabras, en un solo párrafo si basta. "
        "Pon [1] justo después del dato que lo respalda y nada más. "
        "NO escribas URLs, NO pegues estos resultados tal cual y NO enumeres las "
        "fuentes al final: el usuario ya las ve enlazadas debajo de tu respuesta.",
    ]
    return "\n".join(lines)


async def run(query: str) -> tuple[str, list[dict[str, str]]]:
    """Ejecuta la herramienta (nunca lanza).

    Devuelve `(texto_para_el_modelo, resultados)`. Los resultados se mandan aparte
    a la interfaz para pintar las fuentes como chips con enlace.
    """
    try:
        results = await search(query)
        return format_results(query, results), results
    except httpx.HTTPError as exc:
        mensaje = (
            f"La búsqueda falló ({type(exc).__name__}). "
            "Díselo al usuario, no inventes el dato."
        )
        return mensaje, []
