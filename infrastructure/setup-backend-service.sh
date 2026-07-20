#!/usr/bin/env bash
#
# Instala el backend de Shanalotte como servicio systemd (auto-arranque).
# Uso:   sudo bash infrastructure/setup-backend-service.sh

set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Ejecuta con sudo: sudo bash $0" >&2
  exit 1
fi

SRC="$(cd "$(dirname "$0")" && pwd)/shanalotte-backend.service"
DEST="/etc/systemd/system/shanalotte-backend.service"

echo "==> Instalando $DEST"
cp "$SRC" "$DEST"

echo "==> Recargando systemd y habilitando el servicio"
systemctl daemon-reload
systemctl enable --now shanalotte-backend

echo "==> Estado:"
systemctl --no-pager status shanalotte-backend | head -12 || true

echo
echo "Listo. Comandos útiles:"
echo "  sudo systemctl status shanalotte-backend"
echo "  sudo systemctl restart shanalotte-backend"
echo "  journalctl -u shanalotte-backend -f"
