#!/bin/bash
# Shim de seguridad para news-local.
# Bloquea cualquier llamada a 'hermes send' y la deja registrada, para garantizar
# que NADA sale a Telegram durante las pruebas.
#
# Uso (opcional, red de seguridad extra):
#   export PATH="$HOME/Hermes_docs/news-local/scripts:$PATH"
# El envio ya esta desactivado en 03_publish.py (BRIEFING_TELEGRAM=0), asi que
# este shim solo actua si algo intentase llamar a 'hermes' directamente.

DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOG="$DIR/output/voicenotes/../logs_hermes_shim.log"

if [ "$1" = "send" ]; then
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] hermes-shim BLOQUEADO: $*" >>"$LOG"
  echo "hermes-shim: 'hermes $*' BLOQUEADO (news-local no envia nada)" >&2
  exit 0
fi

# Cualquier otro subcomando se deja pasar al binario real.
exec /Users/davinson/.local/bin/hermes "$@"
