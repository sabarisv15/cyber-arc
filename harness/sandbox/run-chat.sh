#!/usr/bin/env bash
# ArcNave Per-Chat Isolated Sandbox Launcher
#
# Guarantees:
#   - Every run gets a BRAND-NEW OS-level Bubblewrap sandbox (--new-session --unshare-pid --die-with-parent)
#   - Private writable /workspace/work, private /tmp, and private ArcNave session DB (XDG_DATA_HOME)
#   - Zero file or history leakage between chats
#   - Input folder is mounted READ-ONLY at /workspace/work/evidence and /workspace/input
#
# Usage:
#   1. Interactive chat (TUI) with isolated sandbox:
#        bash sandbox/run-chat.sh /path/to/input_folder
#   2. Single-shot automated prompt (JSON or text):
#        bash sandbox/run-chat.sh /path/to/input_folder "Summarize the PDF in evidence/"
#   3. Optional flags:
#        --model provider/model[#variant]   (default: from opencode.jsonc)
#        --format json|text                 (default: text for CLI prompt)
#        --keep-work /path/to/output_dir    (copy generated deliverables out before cleanup)
#        --unshare-net                      (full network namespace isolation)
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <input_folder> [\"<prompt>\"] [--model provider/model] [--format json|text] [--keep-work DIR] [--unshare-net]" >&2
  exit 1
fi

INPUT_SRC="$(cd "$1" && pwd)"
shift

PROMPT=""
if [[ $# -gt 0 && "${1:0:2}" != "--" ]]; then
  PROMPT="$1"
  shift
fi

MODEL=""
FORMAT="text"
KEEP_WORK=""
FORCE_UNSHARE_NET="false"
CASE_ID="${CYBERARC_CASE_ID:-}"
CYBER_USER="${CYBERARC_USER:-io_default}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --model) MODEL="$2"; shift 2 ;;
    --format) FORMAT="$2"; shift 2 ;;
    --keep-work) KEEP_WORK="$2"; shift 2 ;;
    --case-id) CASE_ID="$2"; shift 2 ;;
    --user) CYBER_USER="$2"; shift 2 ;;
    --unshare-net) FORCE_UNSHARE_NET="true"; shift ;;
    *) echo "Unknown argument: $1" >&2; exit 1 ;;
  esac
done

# Ensure local Cyber-Arc PostgreSQL (127.0.0.1 / Unix socket) is initialized & loaded
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CYBERARC_ENV_FILE="${CYBERARC_ENV_FILE:-$HOME/.config/opencode/cyberarc-pg.env}"
if [[ ! -f "$CYBERARC_ENV_FILE" ]] && [[ -x "$SCRIPT_DIR/init-postgres.sh" ]]; then
  bash "$SCRIPT_DIR/init-postgres.sh"
fi
if [[ -f "$CYBERARC_ENV_FILE" ]]; then
  # shellcheck disable=SC1090
  source "$CYBERARC_ENV_FILE"
fi
CYBERARC_OUTPUT_ROOT="${CYBERARC_OUTPUT_ROOT:-$HOME/.local/share/cyberarc/outputs}"
mkdir -p "$CYBERARC_OUTPUT_ROOT"

OPENCODE_DIR="${OPENCODE_DIR:-$HOME/.opencode}"
CONFIG_DIR="${CONFIG_DIR:-$HOME/.config/opencode}"
MODEL_CACHE="${MODEL_CACHE:-$HOME/.cache/rapid_doc}"
LOCAL_LIB="${LOCAL_LIB:-$HOME/.local/lib}"

SBX="$(mktemp -d /tmp/opencode_chat_sbx_XXXXXX)"
cleanup() {
  if [[ -n "$KEEP_WORK" && -d "$SBX/work" ]]; then
    mkdir -p "$KEEP_WORK"
    cp -a "$SBX/work/." "$KEEP_WORK/" 2>/dev/null || true
    rm -rf "$KEEP_WORK/evidence" 2>/dev/null || true
  fi
  rm -rf "$SBX"
}
trap cleanup EXIT

mkdir -p \
  "$SBX/work" \
  "$SBX/home/.local/share/opencode" \
  "$SBX/home/.local/state/opencode" \
  "$SBX/home/.cache" \
  "$SBX/tmp"

NET_FLAGS=()
if [[ "$FORCE_UNSHARE_NET" == "true" ]]; then
  NET_FLAGS+=(--unshare-net)
fi

ETC_BINDS=()
for etc_path in \
  /etc/resolv.conf \
  /etc/hosts \
  /etc/nsswitch.conf \
  /etc/passwd \
  /etc/group \
  /etc/localtime \
  /etc/timezone \
  /etc/ld.so.cache \
  /etc/ld.so.conf \
  /etc/ld.so.conf.d \
  /etc/ssl \
  /etc/ca-certificates \
  /etc/ca-certificates.conf \
  /etc/fonts \
  /etc/alternatives \
  /etc/libreoffice; do
  if [[ -e "$etc_path" ]]; then
    ETC_BINDS+=(--ro-bind "$etc_path" "$etc_path")
  fi
done

EXTRA_BINDS=()
[[ -d /lib64 ]] && EXTRA_BINDS+=(--ro-bind /lib64 /lib64)
[[ -d "$LOCAL_LIB" ]] && EXTRA_BINDS+=(--ro-bind "$LOCAL_LIB" /sandbox/home/.local/lib)
[[ -d "$MODEL_CACHE" ]] && EXTRA_BINDS+=(--ro-bind "$MODEL_CACHE" /sandbox/home/.cache/rapid_doc)
PG_SOCK_DIR="${CYBERARC_PG_SOCKET_DIR:-/var/run/postgresql}"
[[ -d "$PG_SOCK_DIR" ]] && EXTRA_BINDS+=(--bind "$PG_SOCK_DIR" "$PG_SOCK_DIR")
[[ -f "$CYBERARC_ENV_FILE" ]] && EXTRA_BINDS+=(--ro-bind "$CYBERARC_ENV_FILE" /sandbox/home/.config/opencode/cyberarc-pg.env)
[[ -d "$CYBERARC_OUTPUT_ROOT" ]] && EXTRA_BINDS+=(--bind "$CYBERARC_OUTPUT_ROOT" "$CYBERARC_OUTPUT_ROOT")
for v in "${SSL_CERT_FILE:-}" "${NODE_EXTRA_CA_CERTS:-}" "${REQUESTS_CA_BUNDLE:-}" "${CURL_CA_BUNDLE:-}"; do
  [[ -n "$v" && -f "$v" ]] && EXTRA_BINDS+=(--ro-bind "$v" "$v")
done

PY_VER="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"

OPENCODE_CMD=(/sandbox/home/.opencode/bin/opencode)
if [[ -n "$PROMPT" ]]; then
  OPENCODE_CMD+=(run --standalone --auto)
  [[ -n "$MODEL" ]] && OPENCODE_CMD+=(--model "$MODEL")
  [[ "$FORMAT" == "json" ]] && OPENCODE_CMD+=(--format json)
  OPENCODE_CMD+=("$PROMPT")
else
  [[ -n "$MODEL" ]] && OPENCODE_CMD+=(--model "$MODEL")
fi

exec bwrap \
  --new-session \
  --unshare-pid \
  --die-with-parent \
  "${NET_FLAGS[@]}" \
  --ro-bind /usr /usr \
  --ro-bind /bin /bin \
  --ro-bind /lib /lib \
  "${ETC_BINDS[@]}" \
  --proc /proc \
  --dev /dev \
  --bind "$SBX/tmp" /tmp \
  --dir /workspace \
  --bind "$SBX/work" /workspace/work \
  --ro-bind "$INPUT_SRC" /workspace/evidence \
  --ro-bind "$INPUT_SRC" /workspace/work/evidence \
  --ro-bind "$INPUT_SRC" /workspace/input \
  --bind "$SBX/home" /sandbox/home \
  --ro-bind "$OPENCODE_DIR" /sandbox/home/.opencode \
  --ro-bind "$CONFIG_DIR" /sandbox/home/.config/opencode \
  "${EXTRA_BINDS[@]}" \
  --chdir /workspace/work \
  --setenv HOME /sandbox/home \
  --setenv XDG_CONFIG_HOME /sandbox/home/.config \
  --setenv XDG_DATA_HOME /sandbox/home/.local/share \
  --setenv XDG_STATE_HOME /sandbox/home/.local/state \
  --setenv XDG_CACHE_HOME /sandbox/home/.cache \
  --setenv PYTHONPATH "/sandbox/home/.local/lib/python${PY_VER}/site-packages" \
  --setenv OMP_NUM_THREADS 4 \
  --setenv OPENBLAS_NUM_THREADS 4 \
  --setenv OPENCODE_LOG_LEVEL ERROR \
  --setenv OPENCODE_SESSION_BWRAP 0 \
  --setenv CYBERARC_DATABASE_URL "${CYBERARC_DATABASE_URL:-}" \
  --setenv CYBERARC_PG_SOCKET_DIR "${PG_SOCK_DIR}" \
  --setenv CYBERARC_ENV_FILE "/sandbox/home/.config/opencode/cyberarc-pg.env" \
  --setenv CYBERARC_OUTPUT_ROOT "${CYBERARC_OUTPUT_ROOT}" \
  --setenv CYBERARC_CASE_ID "${CASE_ID}" \
  --setenv CYBERARC_USER "${CYBER_USER}" \
  --setenv CYBERARC_ROLE "${CYBERARC_ROLE:-IO}" \
  --setenv CYBERARC_MODEL_VERSION "${CYBERARC_MODEL_VERSION:-}" \
  --setenv MUSE_BASE_URL "${MUSE_BASE_URL:-http://127.0.0.1:8080/v1}" \
  --setenv MUSE_API_KEY "${MUSE_API_KEY:-arcnave-local}" \
  --setenv CYBERARC_PADDLEOCRVL_SERVICE_URL "${CYBERARC_PADDLEOCRVL_SERVICE_URL:-http://127.0.0.1:8119}" \
  --setenv CYBERARC_VLM_FALLBACK_URL "${CYBERARC_VLM_FALLBACK_URL:-http://127.0.0.1:8080/v1}" \
  --setenv CYBERARC_VLM_FALLBACK_KEY "${CYBERARC_VLM_FALLBACK_KEY:-arcnave-local}" \
  --setenv CYBERARC_VLM_FALLBACK_MODEL "${CYBERARC_VLM_FALLBACK_MODEL:-muse-glimmer-1.5}" \
  --setenv PATH "/sandbox/home/.opencode/bin:/usr/local/bin:/usr/bin:/bin" \
  "${OPENCODE_CMD[@]}"
