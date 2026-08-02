#!/usr/bin/env bash
# ¿Cabe gemma4:e4b-it-qat en esta Jetson?
#
# En el hackathon falló, pero con más cosas corriendo. Esto lo prueba en la
# mejor condición posible: page cache limpia y sin ningún modelo cargado, que
# es lo único que le importa a cudaMalloc.
#
#   sudo ./probar-e4b.sh
#
# Si sale bien, deja e4b cargado para que puedas hablarle y comparar. Si falla,
# vuelve a dejar e2b listo para Shana.
set -uo pipefail

[ "$(id -u)" -ne 0 ] && { echo "Corre con sudo: sudo $0" >&2; exit 1; }

O=http://127.0.0.1:11434

descargar_modelos() {
  for m in gemma4:e4b-it-qat gemma4:e2b-it-qat; do
    curl -s "$O/api/generate" -d "{\"model\":\"$m\",\"keep_alive\":0}" > /dev/null 2>&1
  done
  sleep 3
}

limpiar() {
  sync
  sysctl -w vm.drop_caches=3 > /dev/null
  sleep 2
}

probar() {
  local ctx=$1
  descargar_modelos
  limpiar
  echo "--- e4b con contexto $ctx ---"
  free -h | awk 'NR==2{print "    libre real antes: "$4}'
  local t0=$SECONDS
  local code
  code=$(curl -s -o /tmp/e4b.json -w '%{http_code}' -m 400 "$O/api/chat" \
    -H 'Content-Type: application/json' \
    -d "{\"model\":\"gemma4:e4b-it-qat\",\"think\":false,\"stream\":false,\"keep_alive\":\"5m\",
         \"messages\":[{\"role\":\"user\",\"content\":\"Responde solo: OK\"}],
         \"options\":{\"num_ctx\":$ctx,\"num_predict\":8}}")
  if [ "$code" = "200" ]; then
    echo "    CARGA OK en $((SECONDS - t0))s"
    ollama ps | awk 'NR==2{print "    ocupa: "$3" "$4}'
  else
    echo "    FALLA (HTTP $code)"
    grep -o '"error":"[^"]\{0,110\}' /tmp/e4b.json 2>/dev/null | head -1 | sed 's/^/    /'
  fi
}

probar 4096
probar 8192

echo
echo "==> Dejando e2b cargado para Shana ..."
descargar_modelos
limpiar
curl -sf -m 300 "$O/api/chat" -H 'Content-Type: application/json' \
  -d '{"model":"gemma4:e2b-it-qat","think":false,"stream":false,"keep_alive":-1,
       "messages":[{"role":"user","content":"ok"}],"options":{"num_ctx":8192,"num_predict":1}}' \
  > /dev/null && echo "    e2b listo" || echo "    !! e2b no cargó, reinicia shanalotte-backend"
ollama ps
