#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -d assets ]; then
  ln -sf common/assets assets
fi

HOST="${SEETHROUGH_HOST:-0.0.0.0}"
PORT="${SEETHROUGH_PORT:-8000}"
exec python3 -m uvicorn webapp.server:app --host "$HOST" --port "$PORT"
