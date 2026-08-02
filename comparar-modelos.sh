#!/usr/bin/env bash
# ¿Cabe un Gemma más grande, y vale la pena?
#
# Prueba candidatos en la mejor condición posible —page cache limpia y sin
# ningún modelo cargado— porque en Jetson cudaMalloc no fuerza el reclaim y
# solo ve memoria realmente libre. Al que cargue, le pasa el banco del router
# de Shana para ver si además acierta más que el actual.
#
#   sudo ./comparar-modelos.sh
#
# Pase lo que pase, deja el modelo de Shana cargado al terminar.
set -uo pipefail

[ "$(id -u)" -ne 0 ] && { echo "Corre con sudo: sudo $0" >&2; exit 1; }

O=http://127.0.0.1:11434
ACTUAL=gemma4:e2b-it-qat
CTX=8192

CANDIDATOS=(
  "dommage/gemma4-e4b-qat"   # 4.22 GB de pesos — el que puede caber
  "gemma4:e4b-it-qat"        # 5.15 GB — el oficial, para confirmar que no
)

descargar_todo() {
  ollama ps --format '{{.Name}}' 2>/dev/null | tail -n +2 | while read -r m; do
    [ -n "$m" ] && curl -s "$O/api/generate" -d "{\"model\":\"$m\",\"keep_alive\":0}" >/dev/null
  done
  for m in "${CANDIDATOS[@]}" "$ACTUAL"; do
    curl -s "$O/api/generate" -d "{\"model\":\"$m\",\"keep_alive\":0}" >/dev/null 2>&1
  done
  sleep 3
  sync; sysctl -w vm.drop_caches=3 >/dev/null; sleep 2
}

cargar() {  # $1=modelo -> 0 si cargó
  curl -s -o /tmp/carga.json -w '%{http_code}' -m 400 "$O/api/chat" \
    -H 'Content-Type: application/json' \
    -d "{\"model\":\"$1\",\"think\":false,\"stream\":false,\"keep_alive\":\"10m\",
         \"messages\":[{\"role\":\"user\",\"content\":\"di OK\"}],
         \"options\":{\"num_ctx\":$CTX,\"num_predict\":5}}" | grep -q 200
}

for modelo in "${CANDIDATOS[@]}"; do
  echo "=============================================="
  echo "$modelo"
  descargar_todo
  free -h | awk 'NR==2{print "   libre real: "$4}'
  t0=$SECONDS
  if cargar "$modelo"; then
    echo "   CARGA OK en $((SECONDS-t0))s"
    ollama ps | awk 'NR==2{print "   ocupa: "$3" "$4"  contexto: "$6}'
    echo "   --- banco del router ---"
    MODELO_BANCO="$modelo" python3 /home/joahan/Proyectos/Shanalotte/medir_gemma.py 2>&1 \
      | grep -E 'ROUTER|TOOLS|^     ' | head -8
  else
    echo "   NO CABE"
    grep -o '"error":"[^"]\{0,100\}' /tmp/carga.json 2>/dev/null | head -1 | sed 's/^/   /'
  fi
done

echo
echo "=============================================="
echo "Restaurando $ACTUAL para Shana ..."
descargar_todo
curl -sf -m 300 "$O/api/chat" -H 'Content-Type: application/json' \
  -d "{\"model\":\"$ACTUAL\",\"think\":false,\"stream\":false,\"keep_alive\":-1,
       \"messages\":[{\"role\":\"user\",\"content\":\"ok\"}],\"options\":{\"num_ctx\":$CTX,\"num_predict\":1}}" \
  >/dev/null && echo "   listo" || echo "   !! no cargó: sudo systemctl restart shanalotte-backend"
ollama ps
