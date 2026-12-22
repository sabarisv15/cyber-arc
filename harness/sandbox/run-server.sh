#!/usr/bin/env bash
# ArcNave Multi-Chat Server Launcher with Per-Session Sandbox Isolation
#
# Use this when connecting ArcNave Web UI (https://arcnave.in), ArcNave Desktop App,
# or multiple API clients to a single sandboxed server. Each chat session automatically gets:
#   - Its own private writable workspace (/tmp/opencode-sessions/<sessionID>/work)
#   - Its own private /tmp (/tmp/opencode-sessions/<sessionID>/tmp)
#   - Per-command Bubblewrap isolation via plugins/session-sandbox/index.ts
#   - Blocked cross-session history search/read/prompt tools via opencode.jsonc
#
# Usage:
#   bash sandbox/run-server.sh [project_or_input_dir] [--host 127.0.0.1] [--port 4096] [--cors https://arcnave.in]
set -euo pipefail

PROJECT_DIR="${1:-$PWD}"
if [[ $# -gt 0 && "${1:0:2}" != "--" ]]; then
  shift
fi
PROJECT_DIR="$(cd "$PROJECT_DIR" && pwd)"

HOST="${OPENCODE_HOST:-127.0.0.1}"
PORT="${OPENCODE_PORT:-4096}"
CORS_ORIGINS=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) HOST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --cors) CORS_ORIGINS+=("--cors" "$2"); shift 2 ;;
    *) echo "Unknown argument: $1" >&2; exit 1 ;;
  esac
done

SESSION_ROOT="${OPENCODE_SESSION_ROOT:-/tmp/opencode-sessions}"
mkdir -p "$SESSION_ROOT"
chmod 700 "$SESSION_ROOT"

export OPENCODE_SESSION_ROOT="$SESSION_ROOT"
export OPENCODE_SESSION_BWRAP="${OPENCODE_SESSION_BWRAP:-auto}"
export OPENCODE_AUDIT_LOG="${OPENCODE_AUDIT_LOG:-/tmp/opencode_audit.jsonl}"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-4}"
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-4}"
export OPENCODE_LOG_LEVEL="${OPENCODE_LOG_LEVEL:-ERROR}"

OPENCODE_BIN="${OPENCODE_BIN:-$HOME/.opencode/bin/opencode}"
if [[ ! -x "$OPENCODE_BIN" ]]; then
  OPENCODE_BIN="$(command -v opencode || true)"
fi
if [[ -z "$OPENCODE_BIN" ]]; then
  echo "ERROR: opencode runtime binary not found. Install via https://opencode.ai/v2/install" >&2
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
