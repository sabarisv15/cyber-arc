#!/usr/bin/env bash
# ArcNave Multi-Chat Server Launcher with Per-Session Sandbox Isolation
#
# Use this when connecting the Cyber-Arc Web UI, the Cyber-Arc Desktop App,
# or multiple API clients to a single sandboxed server. Each chat session automatically gets:
#   - Its own private writable workspace (/tmp/opencode-sessions/<sessionID>/work)
#   - Its own private /tmp (/tmp/opencode-sessions/<sessionID>/tmp)
#   - Per-command Bubblewrap isolation via plugins/session-sandbox/index.ts
#   - Blocked cross-session history search/read/prompt tools via opencode.jsonc
#
# Usage:
#   bash sandbox/run-server.sh [project_or_input_dir] [--host 127.0.0.1] [--port 4096] [--cors https://your-web-ui.example]
#
# Port: 4096 by default, the same default as the Windows launchers in deploy/windows/.
# Override with --port, or the ARCNAVE_PORT (preferred) / OPENCODE_PORT environment variable.
set -euo pipefail

PROJECT_DIR="${1:-$PWD}"
if [[ $# -gt 0 && "${1:0:2}" != "--" ]]; then
  shift
fi
PROJECT_DIR="$(cd "$PROJECT_DIR" && pwd)"

HOST="${OPENCODE_HOST:-127.0.0.1}"
PORT="${ARCNAVE_PORT:-${OPENCODE_PORT:-4096}}"
CORS_ORIGINS=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) HOST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --cors) CORS_ORIGINS+=("--cors" "$2"); shift 2 ;;
    *) echo "Unknown argument: $1" >&2; exit 1 ;;
  esac
done
if ! [[ "$PORT" =~ ^[0-9]+$ ]] || (( PORT < 1 || PORT > 65535 )); then
  echo "ERROR: invalid port '$PORT' (set --port, ARCNAVE_PORT or OPENCODE_PORT to 1-65535)" >&2
  exit 1
fi

SESSION_ROOT="${OPENCODE_SESSION_ROOT:-/tmp/opencode-sessions}"
mkdir -p "$SESSION_ROOT"
chmod 700 "$SESSION_ROOT"

# Ensure local Cyber-Arc PostgreSQL (127.0.0.1) is running & load credentials
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CYBERARC_ENV_FILE="${CYBERARC_ENV_FILE:-$HOME/.config/opencode/cyberarc-pg.env}"
if [[ ! -f "$CYBERARC_ENV_FILE" ]] && [[ -x "$SCRIPT_DIR/init-postgres.sh" ]]; then
  bash "$SCRIPT_DIR/init-postgres.sh"
fi
if [[ -f "$CYBERARC_ENV_FILE" ]]; then
  # shellcheck disable=SC1090
  source "$CYBERARC_ENV_FILE"
fi
if [[ "${CYBERARC_PG_LOCAL_CLUSTER:-0}" == "1" && -n "${CYBERARC_PG_DATA_DIR:-}" ]]; then
  PG_BIN="$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | sort -V | tail -n 1 || true)"
  if [[ -n "$PG_BIN" ]] && ! "$PG_BIN/pg_ctl" -D "$CYBERARC_PG_DATA_DIR" status >/dev/null 2>&1; then
    "$PG_BIN/pg_ctl" -D "$CYBERARC_PG_DATA_DIR" -l "$CYBERARC_PG_DATA_DIR/postgres.log" \
      -o "-k ${CYBERARC_PG_SOCKET_DIR} -p ${CYBERARC_PG_PORT:-5432} -h 127.0.0.1" start >/dev/null
  fi
fi

export OPENCODE_SESSION_ROOT="$SESSION_ROOT"
export OPENCODE_SESSION_BWRAP="${OPENCODE_SESSION_BWRAP:-auto}"
export CYBERARC_OUTPUT_ROOT="${CYBERARC_OUTPUT_ROOT:-$HOME/.local/share/cyberarc/outputs}"
mkdir -p "$CYBERARC_OUTPUT_ROOT"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-4}"
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-4}"
export OPENCODE_LOG_LEVEL="${OPENCODE_LOG_LEVEL:-ERROR}"
export MUSE_BASE_URL="${MUSE_BASE_URL:-http://127.0.0.1:8080/v1}"
export MUSE_API_KEY="${MUSE_API_KEY:-arcnave-local}"
export CYBERARC_PADDLEOCRVL_SERVICE_URL="${CYBERARC_PADDLEOCRVL_SERVICE_URL:-http://127.0.0.1:8119}"
export CYBERARC_VLM_FALLBACK_URL="${CYBERARC_VLM_FALLBACK_URL:-http://127.0.0.1:8080/v1}"
export CYBERARC_VLM_FALLBACK_KEY="${CYBERARC_VLM_FALLBACK_KEY:-arcnave-local}"
export CYBERARC_VLM_FALLBACK_MODEL="${CYBERARC_VLM_FALLBACK_MODEL:-muse-glimmer-1.5}"

OPENCODE_BIN="${OPENCODE_BIN:-$HOME/.opencode/bin/opencode}"
if [[ ! -x "$OPENCODE_BIN" ]]; then
  OPENCODE_BIN="$(command -v opencode || true)"
fi
if [[ -z "$OPENCODE_BIN" ]]; then
  echo "ERROR: opencode runtime binary not found. Install the pinned, checksum-verified runtime with: bash $(dirname "${BASH_SOURCE[0]}")/install-opencode.sh" >&2
  exit 1
fi

echo "[arcnave-server] Starting ArcNave server on ${HOST}:${PORT}"
echo "[arcnave-server] Input/Project dir : ${PROJECT_DIR}"
echo "[arcnave-server] Per-session root  : ${SESSION_ROOT} (bwrap=${OPENCODE_SESSION_BWRAP})"
if [[ -n "${OPENCODE_SERVER_PASSWORD:-}" ]]; then
  echo "[arcnave-server] HTTP Basic Auth   : enabled (username: opencode)"
fi

cd "$PROJECT_DIR"
exec "$OPENCODE_BIN" serve --hostname "$HOST" --port "$PORT" "${CORS_ORIGINS[@]}"
