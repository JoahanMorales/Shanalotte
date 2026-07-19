#!/usr/bin/env bash
#
# Configura un swapfile en el NVMe de la Jetson como red de seguridad contra el
# OOM killer. NO agranda la RAM para el modelo (la GPU no usa swap); es un airbag
# para que los servicios no se caigan cuando la RAM se agota. Ver ARCHITECTURE.md.
#
# Uso:   sudo bash infrastructure/setup-swap.sh
# Es idempotente: se puede correr varias veces sin duplicar nada.

set -euo pipefail

SWAPFILE="${SWAPFILE:-/swapfile}"
SIZE_GB="${SIZE_GB:-32}"
SWAPPINESS="${SWAPPINESS:-10}"
SYSCTL_FILE="/etc/sysctl.d/99-shanalotte-swap.conf"

if [ "$(id -u)" -ne 0 ]; then
  echo "Ejecuta con sudo: sudo bash $0" >&2
  exit 1
fi

echo "==> Objetivo: swapfile $SWAPFILE de ${SIZE_GB}G, swappiness=$SWAPPINESS"

# 1) Crear el swapfile si no existe.
if [ ! -f "$SWAPFILE" ]; then
  echo "==> Creando $SWAPFILE (${SIZE_GB}G)…"
  if ! fallocate -l "${SIZE_GB}G" "$SWAPFILE" 2>/dev/null; then
    echo "   fallocate no disponible/aplicable; usando dd (más lento)…"
    dd if=/dev/zero of="$SWAPFILE" bs=1M count=$((SIZE_GB * 1024)) status=progress
  fi
else
  echo "==> $SWAPFILE ya existe; no se recrea."
fi

# 2) Permisos y formato de swap.
chmod 600 "$SWAPFILE"
if ! swaplabel "$SWAPFILE" >/dev/null 2>&1; then
  echo "==> Formateando como swap (mkswap)…"
  mkswap "$SWAPFILE" >/dev/null
fi

# 3) Activar ahora si no está activo.
if swapon --show=NAME --noheadings | grep -qx "$SWAPFILE"; then
  echo "==> $SWAPFILE ya estaba activo."
else
  echo "==> Activando swap…"
  swapon "$SWAPFILE"
fi

# 4) Persistir en /etc/fstab (para que sobreviva reinicios).
if grep -qE "^\s*${SWAPFILE//\//\\/}\s" /etc/fstab; then
  echo "==> Entrada en /etc/fstab ya presente."
else
  echo "==> Añadiendo a /etc/fstab…"
  echo "$SWAPFILE none swap sw 0 0" >> /etc/fstab
fi

# 5) swappiness bajo (persistente).
echo "==> Fijando vm.swappiness=$SWAPPINESS…"
echo "vm.swappiness=$SWAPPINESS" > "$SYSCTL_FILE"
sysctl -q -w "vm.swappiness=$SWAPPINESS"

echo
echo "==> Listo. Estado actual:"
free -h
echo
swapon --show
