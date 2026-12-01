#!/bin/bash
# Arranca llama-server con Salamandra-2B-Instruct en el puerto 8092.
# Es el motor de traduccion de news-local. No instala nada: usa el llama-server
# que ya esta en /opt/homebrew/bin y el GGUF ya descargado.
#
# Uso:  scripts/lanzar_servidor.sh
# Si el modelo no esta en models/, se toma del proyecto antiguo (solo lectura).

set -e
DIR="$(cd "$(dirname "$0")/.." && pwd)"
GGUF="$DIR/models/salamandra-2b-instruct.Q4_K_M.gguf"
[ -e "$GGUF" ] || GGUF="/Users/davinson/Hermes_docs/news-local/models/salamandra-2b-instruct.Q4_K_M.gguf"
LOG="$DIR/models/salamandra-8092.log"

if curl -s -m 3 http://127.0.0.1:8092/health >/dev/null 2>&1; then
  echo "llama-server ya responde en 127.0.0.1:8092"
  exit 0
fi

echo "Arrancando llama-server con $(basename "$GGUF") ..."
/opt/homebrew/bin/llama-server -m "$GGUF" --host 127.0.0.1 --port 8092 \
  --alias salamandra-2b -c 4096 -ngl 99 >"$LOG" 2>&1 &

for i in $(seq 1 60); do
  if curl -s -m 3 http://127.0.0.1:8092/health >/dev/null 2>&1; then
    echo "llama-server listo (log: $LOG)"
    exit 0
  fi
  sleep 1
done
echo "ERROR: llama-server no respondio en 60s. Revisa $LOG" >&2
exit 1
