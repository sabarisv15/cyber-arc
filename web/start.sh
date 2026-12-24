#!/usr/bin/env bash
# Starts the local PostgreSQL cluster (creating it on first run) and the web app.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
ROOT="$PWD"
export CYBERARC_WEB_DATA="${CYBERARC_WEB_DATA:-$ROOT/data}"
export CYBERARC_ENV_FILE="$CYBERARC_WEB_DATA/pg.env"
export CYBERARC_PG_DATA_DIR="$CYBERARC_WEB_DATA/pgdata"
export CYBERARC_PG_SOCKET_DIR="${CYBERARC_PG_SOCKET_DIR:-/tmp/cyberarc-pgrun}"
export CYBERARC_OUTPUT_ROOT="$CYBERARC_WEB_DATA/outputs"
mkdir -p "$CYBERARC_WEB_DATA"
bash vendor/sandbox/init-postgres.sh --local-cluster --port "${CYBERARC_PG_PORT:-5433}" >"$CYBERARC_WEB_DATA/init.log" 2>&1 \
  || { cat "$CYBERARC_WEB_DATA/init.log"; exit 1; }
set -a; . "$CYBERARC_ENV_FILE"; set +a
exec python3 -m uvicorn app:app --app-dir backend --host 0.0.0.0 --port "${PORT:-8000}"
