"""Imágenes que el usuario adjunta al chat.

Los bytes van a disco y solo los metadatos a SQLite. Meter base64 en la base la
hincharía varios MB por foto; guardarlas aparte permite además servirlas con
caché del navegador y que el historial del cliente lleve una URL corta en vez
de la imagen entera — que era lo que llenaba el localStorage.

Flujo: el navegador sube la imagen en cuanto la eliges (no al enviar), recibe
un id, y el mensaje de chat viaja solo con esos ids. El backend las lee de
disco y las pasa a Ollama en base64, que es como las espera.
"""
from __future__ import annotations

import base64
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import config, db

log = logging.getLogger("shana.imagenes")

# 8 MB por imagen. El navegador ya las encoge a 896px antes de subirlas, así
# que esto solo frena envíos anómalos.
MAX_BYTES = 8 * 1024 * 1024

MIMES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


class ImagenError(ValueError):
    """No se pudo guardar o leer la imagen."""


def _dir() -> Path:
    d = config.DATA_DIR / "imagenes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def guardar(datos_b64: str, mime: str, user_id: str) -> dict:
    """Guarda una imagen y devuelve {id, url, mime, bytes}."""
    if mime not in MIMES:
        raise ImagenError(f"formato no admitido: {mime}")

    try:
        crudo = base64.b64decode(datos_b64, validate=True)
    except Exception as exc:
        raise ImagenError("la imagen no es base64 válido") from exc

    if not crudo:
        raise ImagenError("imagen vacía")
    if len(crudo) > MAX_BYTES:
        raise ImagenError("imagen demasiado grande")

    ident = uuid.uuid4().hex
    ruta = _dir() / f"{ident}{MIMES[mime]}"
    ruta.write_bytes(crudo)

    with db.conectar() as cx:
        cx.execute(
            "INSERT INTO imagenes (id, user_id, mime, bytes, creada_en)"
            " VALUES (?, ?, ?, ?, ?)",
            (ident, user_id, mime, len(crudo),
             datetime.now(timezone.utc).isoformat()),
        )

    return {"id": ident, "url": f"/api/imagenes/{ident}",
            "mime": mime, "bytes": len(crudo)}


def _fila(ident: str) -> dict | None:
    with db.conectar() as cx:
        f = cx.execute(
            "SELECT id, mime FROM imagenes WHERE id = ?", (ident,)
        ).fetchone()
    return {"id": f[0], "mime": f[1]} if f else None


def leer(ident: str) -> tuple[bytes, str]:
    """Devuelve (bytes, mime). Lanza ImagenError si no existe."""
    fila = _fila(ident)
    if not fila:
        raise ImagenError("esa imagen no existe")
    ruta = _dir() / f"{ident}{MIMES.get(fila['mime'], '.jpg')}"
    if not ruta.exists():
        # La fila sobrevivió al archivo (borrado a mano, disco limpiado). Se
        # trata como inexistente en vez de reventar con un IOError.
        raise ImagenError("el archivo de esa imagen ya no está")
    return ruta.read_bytes(), fila["mime"]


def como_base64(ident: str) -> str:
    """Para pasársela a Ollama, que las espera en base64 sin prefijo."""
    crudo, _ = leer(ident)
    return base64.b64encode(crudo).decode()
