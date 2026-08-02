#!/usr/bin/env bash
# ¿Cabe el E4B sin el proyector de visión?
#
# El E4B oficial no entra: 5.15 GB de pesos + 0.99 GB de proyector. La
# cuantización de dommage baja los pesos a 4.22 GB, y quitando el proyector
# —que Shana no usa, solo maneja texto— quedan 4.2 GB contra ~5.8 GB libres.
#
#   sudo ./probar-e4b-texto.sh [contexto]      (4096 por defecto)
#
# A 8192 cargó pero dejó solo 135 MiB libres y reventó al pedir un buffer de
# cómputo de 154 MiB. El KV cache del contexto es lo único que se puede
# recortar, de ahí el parámetro.
#
# Si carga, mide el router y compara contra el 9/10 del E2B actual. Caber no
# basta: si acierta menos, no vale la pena gastarse el margen de memoria.
set -uo pipefail

[ "$(id -u)" -ne 0 ] && { echo "Corre con sudo: sudo $0" >&2; exit 1; }

O=http://127.0.0.1:11434
ACTUAL=gemma4:e2b-it-qat
NUEVO=gemma4-e4b-texto
CTX=${1:-4096}

limpiar() {
  for m in "$NUEVO" "$ACTUAL"; do
    curl -s "$O/api/generate" -d "{\"model\":\"$m\",\"keep_alive\":0}" >/dev/null 2>&1
  done
  sleep 3
  sync; sysctl -w vm.drop_caches=3 >/dev/null; sleep 2
}

limpiar
free -h | awk 'NR==2{print "libre real antes: "$4}'

t0=$SECONDS
code=$(curl -s -o /tmp/e4bt.json -w '%{http_code}' -m 400 "$O/api/chat" \
  -H 'Content-Type: application/json' \
  -d "{\"model\":\"$NUEVO\",\"think\":false,\"stream\":false,\"keep_alive\":\"10m\",
       \"messages\":[{\"role\":\"user\",\"content\":\"Responde solo: OK\"}],
       \"options\":{\"num_ctx\":$CTX,\"num_predict\":8}}")

if [ "$code" = "200" ]; then
  echo "CARGA OK en $((SECONDS-t0))s"
  ollama ps | awk 'NR==2{print "ocupa: "$3" "$4"  contexto: "$6}'
  free -h | awk 'NR==2{print "libre despues: "$4}'
  echo
  echo "--- banco del router (el E2B actual saca 9/10 a 8192) ---"
  MODELO_BANCO="$NUEVO" CTX_BANCO="$CTX" python3 /home/joahan/Proyectos/Shanalotte/medir_gemma.py 2>&1 \
    | grep -E 'ROUTER|TOOLS|^     '
else
  echo "NO CABE (HTTP $code)"
  grep -o '"error":"[^"]\{0,120\}' /tmp/e4bt.json 2>/dev/null | head -1
fi

echo
echo "Restaurando $ACTUAL para Shana ..."
limpiar
curl -sf -m 300 "$O/api/chat" -H 'Content-Type: application/json' \
  -d "{\"model\":\"$ACTUAL\",\"think\":false,\"stream\":false,\"keep_alive\":-1,
       \"messages\":[{\"role\":\"user\",\"content\":\"ok\"}],\"options\":{\"num_ctx\":$CTX,\"num_predict\":1}}" \
  >/dev/null && echo "   listo" || echo "   !! sudo systemctl restart shanalotte-backend"
ollama ps
