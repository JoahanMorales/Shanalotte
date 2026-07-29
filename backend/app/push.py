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
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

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


_TOKEN_PATH = config.DATA_DIR / "aviso_token.txt"
_token: str | None = None


def token_avisos() -> str:
    """Token compartido que protege `POST /api/notificar`.

    Ese endpoint dispara una notificación en el teléfono, así que dejarlo
    abierto convierte a cualquier cosa del tailnet en un altavoz. Se genera
    solo la primera vez y se guarda en `data/` — igual que las claves VAPID —
    para que el vigilante de audio, que corre en esta misma máquina, lo lea del
    disco sin que haya que configurar nada.
    """
    global _token
    if _token is not None:
        return _token
    if config.AVISO_TOKEN:  # SHANA_AVISO_TOKEN manda sobre el fichero
        _token = config.AVISO_TOKEN
        return _token
    if _TOKEN_PATH.exists():
        _token = _TOKEN_PATH.read_text(encoding="utf-8").strip()
        if _token:
            return _token
    _token = secrets.token_urlsafe(32)
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    _TOKEN_PATH.write_text(_token + "\n", encoding="utf-8")
    _TOKEN_PATH.chmod(0o600)
    log.info("Token de avisos generado en %s", _TOKEN_PATH)
    return _token


# Cuánto aguanta una suscripción de la que no se vuelve a saber nada. Es la red
# de seguridad para las reinstalaciones, que borran el `dispositivo`: el aparato
# vivo se refresca cada vez que se abre la app, así que sobrevive; el fantasma
# de una instalación anterior se cae solo. Un mes da margen a unas vacaciones
# sin usar la app y sigue siendo mucho más corto que "para siempre".
DIAS_CADUCIDAD = 30


def guardar_suscripcion(sub: dict, dispositivo: str = "") -> None:
    """Registra (o refresca) una suscripción del navegador.

    `dispositivo` es un identificador que el cliente guarda en `localStorage`.
    Sirve para lo que el endpoint no puede: saber que esta suscripción y otra
    anterior son **el mismo aparato**. Sin él, cada reinstalación de la PWA
    dejaba una fila más y el mismo recordatorio sonaba una vez por fila.
    """
    endpoint = sub.get("endpoint")
    if not endpoint:
        raise ValueError("la suscripción no trae endpoint")
    ahora = datetime.now(timezone.utc).isoformat()
    with db.conectar() as cx:
        # Primero fuera las anteriores de este mismo aparato. Va antes del
        # INSERT para no borrar la que estamos guardando.
        if dispositivo:
            cx.execute(
                "DELETE FROM suscripciones WHERE dispositivo = ? AND endpoint <> ?",
                (dispositivo, endpoint),
            )
        cx.execute(
            "INSERT INTO suscripciones (endpoint, datos, creada_en, dispositivo, vista_en) "
            "VALUES (?,?,?,?,?) "
            "ON CONFLICT(endpoint) DO UPDATE SET datos=excluded.datos, "
            "dispositivo=excluded.dispositivo, vista_en=excluded.vista_en",
            (endpoint, json.dumps(sub), ahora, dispositivo or None, ahora),
        )


def podar(dias: int = DIAS_CADUCIDAD) -> int:
    """Retira las suscripciones de las que no se sabe nada desde hace `dias`.

    Se llama justo después de refrescar la del aparato que acaba de abrir la
    app, nunca antes: así la viva siempre acaba de renovar su `vista_en` y no
    puede caer en su propia poda.
    """
    limite = (datetime.now(timezone.utc) - timedelta(days=dias)).isoformat()
    with db.conectar() as cx:
        cur = cx.execute("DELETE FROM suscripciones WHERE vista_en < ?", (limite,))
        borradas = cur.rowcount
    if borradas:
        log.info("Podadas %d suscripciones sin señales de vida en %d días", borradas, dias)
    return borradas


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
