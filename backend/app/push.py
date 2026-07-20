"""Notificaciones push (Web Push) — transporte, sin lógica de recordatorios.

Autohospedado: las claves VAPID se generan en la Jetson y el navegador habla
directamente con el servicio push del fabricante (Apple/Google/Mozilla). El
contenido va cifrado extremo a extremo con las claves de la suscripción, así
que el intermediario no puede leerlo. Por eso esto encaja con el modo Local de
`SECURITY.md` mejor que un bot de Telegram.

Requisito duro: la Push API sólo existe en **contexto seguro**. Por Tailscale
hay que entrar por `https://<nodo>.ts.net` (ver `tailscale serve`), no por
`http://100.x.x.x:8000`. En iOS, además, la PWA debe estar añadida a la
pantalla de inicio: en pestaña de Safari no hay push.
"""
import asyncio
import base64
import json
import logging
import sqlite3
from datetime import datetime, timezone

from cryptography.hazmat.primitives import serialization

from . import config, db

log = logging.getLogger("shana.push")

_VAPID_PATH = config.DATA_DIR / "vapid.json"
_claves: dict | None = None


def _pem_a_raw(pem: str) -> str:
    """PEM -> escalar privado de 32 bytes en base64url, que es lo que quiere pywebpush."""
    clave = serialization.load_pem_private_key(pem.encode(), password=None)
    crudo = clave.private_numbers().private_value.to_bytes(32, "big")
    return base64.urlsafe_b64encode(crudo).rstrip(b"=").decode()


def claves() -> dict:
    """Devuelve las claves VAPID, generándolas la primera vez.

    Se guardan en disco porque **cambiarlas invalida todas las suscripciones**:
    el navegador ata la suscripción a la clave pública del servidor.
    """
    global _claves
    if _claves is not None:
        return _claves

    if _VAPID_PATH.exists():
        _claves = json.loads(_VAPID_PATH.read_text(encoding="utf-8"))
        # pywebpush no admite PEM: hace base64-decode del texto y espera la
        # clave cruda de 32 bytes (o DER). Con PEM falla con "ASN.1 parsing
        # error". Se deriva de la PEM existente en vez de generar claves
        # nuevas, porque cambiar la pública invalidaría las suscripciones ya
        # registradas en los dispositivos.
        if "privada_raw" not in _claves:
            _claves["privada_raw"] = _pem_a_raw(_claves["privada_pem"])
            _VAPID_PATH.write_text(json.dumps(_claves, indent=2), encoding="utf-8")
            log.info("Clave VAPID convertida a formato crudo (suscripciones intactas)")
        return _claves

    from py_vapid import Vapid01

    v = Vapid01()
    v.generate_keys()
    publica = v.public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    privada = v.private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    _claves = {
        "publica": base64.urlsafe_b64encode(publica).rstrip(b"=").decode(),
        "privada_pem": privada.decode(),
        "privada_raw": _pem_a_raw(privada.decode()),
    }
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    _VAPID_PATH.write_text(json.dumps(_claves, indent=2), encoding="utf-8")
    _VAPID_PATH.chmod(0o600)
    log.info("Claves VAPID generadas en %s", _VAPID_PATH)
    return _claves


def guardar_suscripcion(sub: dict) -> None:
    """Registra (o refresca) una suscripción del navegador."""
    endpoint = sub.get("endpoint")
    if not endpoint:
        raise ValueError("la suscripción no trae endpoint")
    with db.conectar() as cx:
        cx.execute(
            "INSERT INTO suscripciones (endpoint, datos, creada_en) VALUES (?,?,?) "
            "ON CONFLICT(endpoint) DO UPDATE SET datos=excluded.datos",
            (endpoint, json.dumps(sub), datetime.now(timezone.utc).isoformat()),
        )


def _borrar_suscripcion(endpoint: str) -> None:
    with db.conectar() as cx:
        cx.execute("DELETE FROM suscripciones WHERE endpoint = ?", (endpoint,))


def hay_suscripciones() -> bool:
    with db.conectar() as cx:
        return cx.execute("SELECT 1 FROM suscripciones LIMIT 1").fetchone() is not None


def _contacto() -> str:
    """Claim `sub` de VAPID, siempre como URI (Apple lo valida y si no, 403)."""
    c = config.PUSH_CONTACTO.strip()
    return c if ("://" in c or c.startswith("mailto:")) else f"mailto:{c}"


def _enviar_sincrono(sub: dict, carga: dict) -> tuple[bool, str]:
    from pywebpush import WebPushException, webpush

    k = claves()
    try:
        webpush(
            subscription_info=sub,
            data=json.dumps(carga, ensure_ascii=False),
            vapid_private_key=k["privada_raw"],
            vapid_claims={"sub": _contacto()},
            ttl=86400,
        )
        return True, "ok"
    except WebPushException as exc:
        estado = getattr(exc.response, "status_code", None)
        # 404/410 = el navegador tiró la suscripción (app desinstalada, permiso
        # revocado). No es un error transitorio: hay que dejar de reintentar.
        if estado in (404, 410):
            return False, "caducada"
        return False, f"error {estado}: {exc}"


async def notificar(titulo: str, cuerpo: str, url: str = "/") -> int:
    """Envía a todas las suscripciones. Devuelve cuántas lo recibieron."""
    with db.conectar() as cx:
        filas = cx.execute("SELECT endpoint, datos FROM suscripciones").fetchall()

    if not filas:
        log.info("Recordatorio vencido pero no hay suscripciones push activas")
        return 0

    carga = {"titulo": titulo, "cuerpo": cuerpo, "url": url}
    entregadas = 0
    for endpoint, datos in filas:
        try:
            ok, motivo = await asyncio.to_thread(
                _enviar_sincrono, json.loads(datos), carga
            )
        except Exception as exc:  # pywebpush lanza de todo
            ok, motivo = False, str(exc)
        if ok:
            entregadas += 1
        elif motivo == "caducada":
            log.info("Suscripción caducada, se elimina: %s", endpoint[:40])
            _borrar_suscripcion(endpoint)
        else:
            log.warning("Fallo al enviar push: %s", motivo)
    return entregadas
