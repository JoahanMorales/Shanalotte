"""Notas — lo que el usuario dicta para consultarlo después, literal.

Por qué no van en Mem0/Qdrant, que es el sistema de memoria: una nota es un
texto **que el usuario escribió a propósito** y quiere recuperar tal cual. La
memoria es difusa y decide sola qué merece guardarse; una nota no se resume, no
se fusiona y no se descarta. Y la pregunta que se le hace ("¿qué anoté del
coche?") es de palabras, no de parecido semántico: FTS5 la responde exacta, en
memoria cero y sin gastar una llamada de embeddings. Ver MEMORY.md.

Las notas se enlazan entre sí con `[[Título]]`, como en Obsidian. Los enlaces se
guardan en su propia tabla (`nota_enlaces`) en lugar de escanear el texto cada
vez, porque las dos preguntas interesantes van en sentido contrario al texto:
«¿qué notas apuntan a esta?» (retroenlaces) y «dame el grafo entero».
"""
import logging
import re
import unicodedata
from datetime import datetime, timezone

from . import db

log = logging.getLogger("shana.notas")

# Cuántas notas se le pasan al modelo como contexto. Cuatro caben de sobra en
# los 4096 tokens y evitan que una consulta amplia le llene el contexto.
LIMITE_CONSULTA = 4

MAX_LARGO = 8000
MAX_TITULO = 120

# [[Título]] o [[Título|texto que se ve]], como Obsidian.
_ENLACE = re.compile(r"\[\[([^\[\]|]+?)(?:\|([^\[\]]*))?\]\]")


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalizar(titulo: str) -> str:
    """Clave de comparación de títulos: sin tildes, sin mayúsculas, sin espacios de más.

    Así `[[taller de ramon]]` encuentra la nota «Taller de Ramón», que es como
    la gente escribe cuando enlaza rápido desde el móvil.
    """
    sin_tildes = unicodedata.normalize("NFD", (titulo or "").strip().lower())
    limpio = "".join(c for c in sin_tildes if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", limpio)


def extraer_enlaces(texto: str) -> list[str]:
    """Títulos enlazados con [[...]], sin repetir y en orden de aparición."""
    vistos: dict[str, str] = {}
    for m in _ENLACE.finditer(texto or ""):
        destino = m.group(1).strip()
        if destino:
            vistos.setdefault(normalizar(destino), destino)
    return list(vistos.values())


def titulo_automatico(texto: str) -> str:
    """Título de emergencia cuando no llega ninguno.

    No sustituye al que genera el modelo (ver router.py): es la red por si la
    extracción falla o la nota se crea desde la API sin título.
    """
    limpio = re.sub(r"\s+", " ", (texto or "").strip())
    limpio = _ENLACE.sub(lambda m: m.group(2) or m.group(1), limpio)
    if not limpio:
        return "Nota sin título"
    # Hasta el primer corte de frase, y si no hay, unas pocas palabras.
    corte = re.split(r"[.\n;:]", limpio)[0].strip()
    if not corte or len(corte) > 60:
        corte = " ".join(limpio.split()[:8])
    return corte[:MAX_TITULO].strip() or "Nota sin título"


# Títulos más cortos que esto no se enlazan solos: "ITV" o "Ana" aparecen dentro
# de otras palabras y en frases donde no significan la nota, y el grafo se
# llenaría de conexiones falsas. Los enlaces explícitos [[...]] no tienen mínimo.
MIN_TITULO_AUTO = 5


def _sincronizar_enlaces(cx, nota_id: int, texto: str, auto: bool = True) -> None:
    """Reescribe los enlaces salientes de una nota.

    Dos fuentes: los `[[...]]` que escribió el usuario y los que deduce Shana al
    encontrar el título de otra nota mencionado en el texto. Los explícitos se
    insertan después para que ganen si coinciden.
    """
    cx.execute("DELETE FROM nota_enlaces WHERE origen_id = ?", (nota_id,))

    if auto:
        for destino_id, titulo, titulo_norm in _titulos_mencionados(cx, nota_id, texto):
            cx.execute(
                "INSERT OR REPLACE INTO nota_enlaces "
                "(origen_id, destino_norm, destino_titulo, destino_id, auto) "
                "VALUES (?,?,?,?,1)",
                (nota_id, titulo_norm, titulo, destino_id),
            )

    for destino in extraer_enlaces(texto):
        norm = normalizar(destino)
        fila = cx.execute(
            "SELECT id FROM notas WHERE titulo_norm = ? AND id != ? LIMIT 1",
            (norm, nota_id),
        ).fetchone()
        cx.execute(
            "INSERT OR REPLACE INTO nota_enlaces "
            "(origen_id, destino_norm, destino_titulo, destino_id, auto) "
            "VALUES (?,?,?,?,0)",
            (nota_id, norm, destino, fila[0] if fila else None),
        )


def _titulos_mencionados(cx, nota_id: int, texto: str) -> list[tuple[int, str, str]]:
    """Títulos de otras notas que aparecen citados en este texto."""
    cuerpo = normalizar(_ENLACE.sub(" ", texto or ""))
    if not cuerpo:
        return []
    otras = cx.execute(
        "SELECT id, titulo, titulo_norm FROM notas WHERE id != ? AND length(titulo_norm) >= ?",
        (nota_id, MIN_TITULO_AUTO),
    ).fetchall()
    encontrados = []
    for otro_id, titulo, norm in otras:
        # Con límites de palabra: si no, "café" enlazaría desde "cafetería" y el
        # grafo se llena de conexiones que el usuario no reconoce como suyas.
        if re.search(rf"(?<!\w){re.escape(norm)}(?!\w)", cuerpo):
            encontrados.append((otro_id, titulo, norm))
    return encontrados


def _reenlazar_a(cx, nota_id: int, titulo: str) -> None:
    """Enlaza hacia esta nota desde las que ya la mencionaban por su nombre.

    Sin esto, el enlazado automático solo miraría hacia atrás: al escribir una
    nota nueva se conectaría con las viejas, pero las viejas que hablaban de
    ella seguirían sueltas. Es justo el caso normal — anotas algo y *después*
    le dedicas su propia nota.
    """
    norm = normalizar(titulo)
    if len(norm) < MIN_TITULO_AUTO:
        return
    for otro_id, texto in cx.execute(
        "SELECT id, texto FROM notas WHERE id != ?", (nota_id,)
    ).fetchall():
        cuerpo = normalizar(_ENLACE.sub(" ", texto or ""))
        if not re.search(rf"(?<!\w){re.escape(norm)}(?!\w)", cuerpo):
            continue
        cx.execute(
            "INSERT OR IGNORE INTO nota_enlaces "
            "(origen_id, destino_norm, destino_titulo, destino_id, auto) VALUES (?,?,?,?,1)",
            (otro_id, norm, titulo, nota_id),
        )


def _reconectar_huerfanos(cx, nota_id: int, titulo: str) -> None:
    """Enlaces que apuntaban a un título inexistente y ahora sí existe.

    En Obsidian enlazas a una nota que aún no has escrito; cuando la escribes,
    el enlace debe empezar a funcionar solo.
    """
    cx.execute(
        "UPDATE nota_enlaces SET destino_id = ? WHERE destino_norm = ? AND destino_id IS NULL",
        (nota_id, normalizar(titulo)),
    )


def _resolver_destinos(cx) -> None:
    """Revisa los enlaces cuyo destino apuntaba a una nota que ya no existe."""
    cx.execute(
        "UPDATE nota_enlaces SET destino_id = NULL "
        "WHERE destino_id IS NOT NULL AND destino_id NOT IN (SELECT id FROM notas)"
    )


def rellenar_titulos() -> int:
    """Da título a las notas guardadas antes de que las notas tuvieran título.

    Se ejecuta al arrancar. Vive aquí y no en `db.py` porque necesita las reglas
    de título y de normalización, y `db` no debe depender de este módulo.
    """
    with db.conectar() as cx:
        filas = cx.execute(
            "SELECT id, texto FROM notas WHERE titulo = '' OR titulo_norm = ''"
        ).fetchall()
        for nid, texto in filas:
            titulo = titulo_automatico(texto)
            cx.execute(
                "UPDATE notas SET titulo = ?, titulo_norm = ? WHERE id = ?",
                (titulo, normalizar(titulo), nid),
            )
    if filas:
        log.info("Título asignado a %d notas antiguas", len(filas))
    return len(filas)


def crear(user_id: str, texto: str, titulo: str = "") -> dict:
    """Guarda una nota. Devuelve {'ok': bool, 'mensaje': str}."""
    texto = (texto or "").strip()
    if not texto:
        return {"ok": False, "mensaje": "La nota venía vacía, no se guardó."}
    texto = texto[:MAX_LARGO]
    titulo = re.sub(r"\s+", " ", (titulo or "").strip())[:MAX_TITULO] or titulo_automatico(texto)

    with db.conectar() as cx:
        # Misma nota exacta ya guardada: no se duplica. El 3b a veces llama dos
        # veces seguidas con el mismo contenido.
        #
        # Se compara título Y texto. Comparando solo el texto, dos notas con el
        # mismo cuerpo y distinto nombre («Llamar a Ana» y «Llamar a Bea», las
        # dos con «llamar mañana») se fusionaban y la segunda se perdía sin
        # avisar. Lo destapó una prueba del grafo, que veía un nodo de menos.
        ya = cx.execute(
            "SELECT id, titulo FROM notas WHERE user_id = ? "
            "AND lower(texto) = lower(?) AND titulo_norm = ?",
            (user_id, texto, normalizar(titulo)),
        ).fetchone()
        if ya:
            return {"ok": True, "id": ya[0], "titulo": ya[1], "duplicada": True,
                    "mensaje": "Esa nota ya estaba guardada."}
        cur = cx.execute(
            "INSERT INTO notas (user_id, titulo, titulo_norm, texto, creada_en) "
            "VALUES (?,?,?,?,?)",
            (user_id, titulo, normalizar(titulo), texto, _ahora()),
        )
        nid = cur.lastrowid
        _sincronizar_enlaces(cx, nid, texto)
        _reconectar_huerfanos(cx, nid, titulo)
        _reenlazar_a(cx, nid, titulo)

    log.info("Nota #%s guardada: %s", nid, titulo)
    return {"ok": True, "id": nid, "titulo": titulo, "mensaje": f"Nota guardada: «{titulo}»."}


def actualizar(user_id: str, nota_id: int, titulo: str, texto: str) -> dict | None:
    texto = (texto or "").strip()[:MAX_LARGO]
    titulo = re.sub(r"\s+", " ", (titulo or "").strip())[:MAX_TITULO] or titulo_automatico(texto)
    if not texto:
        return None
    with db.conectar() as cx:
        cur = cx.execute(
            "UPDATE notas SET titulo = ?, titulo_norm = ?, texto = ?, actualizada_en = ? "
            "WHERE id = ? AND user_id = ?",
            (titulo, normalizar(titulo), texto, _ahora(), nota_id, user_id),
        )
        if not cur.rowcount:
            return None
        _sincronizar_enlaces(cx, nota_id, texto)
        _reconectar_huerfanos(cx, nota_id, titulo)
        _reenlazar_a(cx, nota_id, titulo)
    return obtener(user_id, nota_id)


def _fila_a_nota(f) -> dict:
    return {
        "id": f[0], "titulo": f[1], "texto": f[2],
        "creada_en": f[3], "actualizada_en": f[4],
    }


_CAMPOS = "id, titulo, texto, creada_en, actualizada_en"


def obtener(user_id: str, nota_id: int) -> dict | None:
    with db.conectar() as cx:
        f = cx.execute(
            f"SELECT {_CAMPOS} FROM notas WHERE id = ? AND user_id = ?", (nota_id, user_id)
        ).fetchone()
        if not f:
            return None
        nota = _fila_a_nota(f)
        nota["enlaces"] = _salientes(cx, nota_id)
        nota["retroenlaces"] = _entrantes(cx, nota["titulo"], user_id)
    return nota


def _salientes(cx, nota_id: int) -> list[dict]:
    filas = cx.execute(
        "SELECT e.destino_titulo, e.destino_id, n.titulo, e.destino_norm, e.auto FROM nota_enlaces e "
        "LEFT JOIN notas n ON n.id = e.destino_id WHERE e.origen_id = ?",
        (nota_id,),
    ).fetchall()
    return [
        {"titulo": f[2] or f[0] or f[3], "id": f[1], "existe": f[1] is not None,
         "auto": bool(f[4])}
        for f in filas
    ]


def _entrantes(cx, titulo: str, user_id: str) -> list[dict]:
    filas = cx.execute(
        "SELECT n.id, n.titulo, e.auto FROM nota_enlaces e JOIN notas n ON n.id = e.origen_id "
        "WHERE e.destino_norm = ? AND n.user_id = ?",
        (normalizar(titulo), user_id),
    ).fetchall()
    return [{"id": f[0], "titulo": f[1], "auto": bool(f[2])} for f in filas]


# Palabras que aparecen en cualquier consulta y no discriminan nada. Sin quitarlas,
# "¿qué anoté sobre el coche?" traería todas las notas que contengan "que" o "el".
_VACIAS = {
    "que", "qué", "de", "del", "la", "el", "los", "las", "un", "una", "unos",
    "unas", "sobre", "acerca", "mi", "mis", "me", "yo", "anote", "anoté",
    "apunte", "apunté", "note", "nota", "notas", "dije", "guarde", "guardé",
    "tengo", "hay", "algo", "cosa", "cual", "cuál", "cuales", "cuáles", "es",
    "son", "para", "por", "con", "y", "o", "a", "en", "lo", "se", "dime",
    "dijiste", "recuerdas", "sabes",
}


def _consulta_fts(texto: str) -> str:
    """Convierte lenguaje natural en una consulta FTS5 segura.

    Se construye a mano en vez de pasar el texto del usuario directo: FTS5 tiene
    su propia sintaxis (comillas, `*`, `NEAR`, `OR`) y un apóstrofo o un guion
    sueltos hacen que la consulta reviente con un error de sintaxis.
    """
    palabras = re.findall(r"\w+", texto.lower(), flags=re.UNICODE)
    utiles = [p for p in palabras if p not in _VACIAS and len(p) > 2]
    if not utiles:
        utiles = [p for p in palabras if len(p) > 2]
    if not utiles:
        return ""
    # OR y no AND: el usuario rara vez recuerda las palabras exactas que usó.
    # El ranking de FTS5 (bm25) ya sube las que coinciden en más términos.
    return " OR ".join(f'"{p}"' for p in utiles)


def buscar(user_id: str, consulta: str, limite: int = LIMITE_CONSULTA) -> list[dict]:
    """Busca notas por palabras, en título y cuerpo. Ordenadas por relevancia."""
    fts = _consulta_fts(consulta)
    if not fts:
        return listar(user_id, limite)
    try:
        with db.conectar() as cx:
            filas = cx.execute(
                f"SELECT {', '.join('n.' + c for c in _CAMPOS.split(', '))} "
                "FROM notas_fts f JOIN notas n ON n.id = f.rowid "
                "WHERE notas_fts MATCH ? AND n.user_id = ? "
                # El título pesa el doble que el cuerpo: si buscas "wifi" y hay
                # una nota titulada "Wifi del taller", esa va primero.
                "ORDER BY bm25(notas_fts, 2.0, 1.0) LIMIT ?",
                (fts, user_id, limite),
            ).fetchall()
    except Exception as exc:
        # Nunca se rompe el chat por una consulta rara: se cae a listar las
        # últimas, que es una respuesta útil aunque no sea la mejor.
        log.warning("Consulta FTS fallida (%s); se listan las últimas", exc)
        return listar(user_id, limite)
    return [_fila_a_nota(f) for f in filas]


def listar(user_id: str, limite: int = 500) -> list[dict]:
    with db.conectar() as cx:
        filas = cx.execute(
            f"SELECT {_CAMPOS} FROM notas WHERE user_id = ? "
            "ORDER BY COALESCE(actualizada_en, creada_en) DESC LIMIT ?",
            (user_id, limite),
        ).fetchall()
    return [_fila_a_nota(f) for f in filas]


def borrar(user_id: str, nota_id: int) -> bool:
    with db.conectar() as cx:
        cur = cx.execute(
            "DELETE FROM notas WHERE id = ? AND user_id = ?", (nota_id, user_id)
        )
        cx.execute("DELETE FROM nota_enlaces WHERE origen_id = ?", (nota_id,))
        # Los enlaces que apuntaban aquí no se borran: quedan como enlaces a una
        # nota que no existe, igual que en Obsidian, y se reconectan solos si
        # vuelves a crearla.
        _resolver_destinos(cx)
    return cur.rowcount > 0


def reconstruir_enlaces(user_id: str) -> int:
    """Recalcula los enlaces de todas las notas. Devuelve cuántos hay ahora.

    Hace falta para las notas escritas antes de que Shana enlazara sola, y como
    botón de reparación si el grafo se ve raro.
    """
    with db.conectar() as cx:
        notas_ = cx.execute(
            "SELECT id, titulo, texto FROM notas WHERE user_id = ?", (user_id,)
        ).fetchall()
        for nid, _titulo, texto in notas_:
            _sincronizar_enlaces(cx, nid, texto)
        for nid, titulo, _texto in notas_:
            _reconectar_huerfanos(cx, nid, titulo)
        total = cx.execute("SELECT COUNT(*) FROM nota_enlaces").fetchone()[0]
    log.info("Enlaces reconstruidos: %d sobre %d notas", total, len(notas_))
    return total


def grafo(user_id: str) -> dict:
    """Nodos y aristas para la vista de grafo.

    Incluye los destinos que aún no existen como nodos «fantasma»: son los
    huecos que te dicen qué nota falta por escribir.
    """
    with db.conectar() as cx:
        notas = cx.execute(
            "SELECT id, titulo FROM notas WHERE user_id = ?", (user_id,)
        ).fetchall()
        enlaces = cx.execute(
            "SELECT e.origen_id, e.destino_norm, e.destino_id, e.destino_titulo, e.auto "
            "FROM nota_enlaces e JOIN notas n ON n.id = e.origen_id WHERE n.user_id = ?",
            (user_id,),
        ).fetchall()

    nodos = [{"id": f"n{i}", "nota_id": i, "titulo": t, "existe": True} for i, t in notas]
    conocidos = {normalizar(t) for _, t in notas}
    aristas = []
    fantasmas: dict[str, tuple[str, str]] = {}
    for origen, destino_norm, destino_id, destino_titulo, auto in enlaces:
        if destino_id is not None:
            destino = f"n{destino_id}"
        elif destino_norm in conocidos:
            continue  # inconsistencia pasajera; se resuelve al siguiente guardado
        else:
            if destino_norm not in fantasmas:
                fantasmas[destino_norm] = (f"f{len(fantasmas)}", destino_titulo or destino_norm)
            destino = fantasmas[destino_norm][0]
        aristas.append({"origen": f"n{origen}", "destino": destino, "auto": bool(auto)})

    for ident, titulo in fantasmas.values():
        nodos.append({"id": ident, "nota_id": None, "titulo": titulo, "existe": False})

    # Grado: la vista lo usa para dibujar más grande lo más conectado.
    grados: dict[str, int] = {}
    for a in aristas:
        grados[a["origen"]] = grados.get(a["origen"], 0) + 1
        grados[a["destino"]] = grados.get(a["destino"], 0) + 1
    for n in nodos:
        n["grado"] = grados.get(n["id"], 0)

    return {"nodos": nodos, "aristas": aristas}


def _fecha_corta(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%d/%m/%Y")
    except (ValueError, TypeError):
        return (iso or "")[:10]


def formato_para_modelo(notas: list[dict]) -> str:
    """Las notas encontradas, como hechos para que el modelo responda con ellas.

    Solo hechos, sin instrucciones: los modelos pequeños repiten en voz alta
    cualquier orden que venga en el resultado de una herramienta.
    """
    if not notas:
        return "No hay ninguna nota guardada que coincida con eso."
    lineas = [
        f"- ({_fecha_corta(n['creada_en'])}) {n['titulo']}: {n['texto']}" for n in notas
    ]
    # "Notas encontradas" y no "notas del usuario": con lo segundo el modelo
    # contestaba en tercera persona ("El usuario guardó la nota que...") en vez
    # de hablarle directamente.
    return "Notas encontradas:\n" + "\n".join(lineas)
