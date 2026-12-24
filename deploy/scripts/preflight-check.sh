#!/usr/bin/env bash
# ==============================================================================
# ArcNave General Deployment Preflight Verifier
# Validates all critical runtime, sandbox, OCR, Python, and model invariants
# before handing a newly deployed server or workstation to users.
#
# Usage:
#   bash deploy/scripts/preflight-check.sh
#   bash deploy/scripts/preflight-check.sh --allow-offline-model
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MANIFEST="${SCRIPT_DIR}/rapid_doc_models.sha256"
ALLOW_OFFLINE_MODEL=0

for arg in "$@"; do
  case "$arg" in
    --allow-offline-model) ALLOW_OFFLINE_MODEL=1 ;;
    *) echo "Unknown option: $arg" >&2; exit 1 ;;
  esac
done

[[ -f /etc/arcnave/arcnave.env ]] && set -a && source /etc/arcnave/arcnave.env && set +a
export PATH="$HOME/.opencode/bin:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

PASS=0
WARN=0
FAIL=0

ok()   { echo "  [PASS] $*"; PASS=$((PASS + 1)); }
warn() { echo "  [WARN] $*"; WARN=$((WARN + 1)); }
fail() { echo "  [FAIL] $*"; FAIL=$((FAIL + 1)); }

version_ge() {
  [[ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -n 1)" == "$2" ]]
}

echo "================================================================="
echo "  ArcNave General Deployment Preflight Check"
echo "================================================================="

# 1. Muse Glimmer 1.5 Inference Endpoint
MUSE_URL="${MUSE_BASE_URL:-http://127.0.0.1:8080/v1}"
MUSE_HEALTH="${MUSE_URL%/v1}/health"
if curl -fsS -m 3 "$MUSE_HEALTH" >/dev/null 2>&1; then
  ok "Muse Glimmer 1.5 server reachable at $MUSE_HEALTH"
else
  if [[ "$ALLOW_OFFLINE_MODEL" -eq 1 ]]; then
    warn "Muse Glimmer 1.5 not running at $MUSE_HEALTH yet (--allow-offline-model)"
  else
    fail "Muse Glimmer 1.5 not reachable at $MUSE_HEALTH"
  fi
fi

# 2. Persistent model storage check (warn if running from /dev/shm RAM disk)
MODEL_DIR="${MUSE_MODEL_DIR:-/opt/arcnave/models}"
if [[ "$MODEL_DIR" == /dev/shm* ]]; then
  warn "MUSE_MODEL_DIR points to /dev/shm (RAM disk — weights lost on stop/reboot)"
elif [[ -d "$MODEL_DIR" ]] && find "$MODEL_DIR" -maxdepth 2 -type f -iname '*Muse-Glimmer-1.5*.gguf' | grep -q .; then
  ok "Persistent Muse GGUF weights found in $MODEL_DIR"
else
  warn "No Muse GGUF files found in $MODEL_DIR (ignore if served via Docker/custom mount)"
fi

# 3. OpenCode Runtime Version & Harness Files
OC_BIN="$(command -v opencode || true)"
if [[ -n "$OC_BIN" ]]; then
  OC_VER="$("$OC_BIN" --version 2>/dev/null || echo 'unknown')"
  EXPECTED_VER="$(tr -d '[:space:]' < "${SCRIPT_DIR}/../windows/upstream-version.txt" 2>/dev/null | sed 's/^v//' || echo '2.6.7')"
  [[ -n "$EXPECTED_VER" ]] || EXPECTED_VER="2.6.7"
  if [[ "$OC_VER" == *"$EXPECTED_VER"* ]]; then
    ok "OpenCode runtime v${EXPECTED_VER} verified ($OC_BIN)"
  else
    warn "OpenCode runtime version is '$OC_VER' (verified baseline is ${EXPECTED_VER})"
  fi
else
  fail "OpenCode runtime binary not found in PATH"
fi

CFG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
if [[ -f "$CFG_DIR/opencode.jsonc" && -f "$CFG_DIR/AGENTS.md" && -f "$CFG_DIR/plugins/session-sandbox/index.ts" ]]; then
  SKILL_COUNT="$(find "$CFG_DIR/skills" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | wc -l)"
  if [[ "$SKILL_COUNT" -ge 14 ]]; then
    ok "General Harness installed in $CFG_DIR ($SKILL_COUNT skills + session-sandbox plugin)"
  else
    fail "Expected >= 14 skills in $CFG_DIR/skills, found $SKILL_COUNT"
  fi
else
  fail "Harness config/AGENTS.md/session-sandbox missing in $CFG_DIR"
fi

# 4. Bubblewrap >= 0.9.0 + Copy-on-Write OverlayFS Probe
BWRAP_BIN="$(command -v bwrap || true)"
BWRAP_OK=0
if [[ -n "$BWRAP_BIN" ]]; then
  BWRAP_VER="$("$BWRAP_BIN" --version 2>/dev/null | awk '{print $2}' || echo '0.0.0')"
  if version_ge "$BWRAP_VER" "0.9.0"; then
    PROBE_DIR="$(mktemp -d)"
    mkdir -p "$PROBE_DIR/src" "$PROBE_DIR/upper" "$PROBE_DIR/work"
    if "$BWRAP_BIN" --new-session --unshare-pid --die-with-parent \
        --ro-bind /usr /usr --ro-bind /bin /bin --ro-bind /lib /lib \
        $( [[ -d /lib64 ]] && echo "--ro-bind /lib64 /lib64" ) \
        --proc /proc --dev /dev \
        --overlay-src "$PROBE_DIR/src" \
        --overlay "$PROBE_DIR/upper" "$PROBE_DIR/work" /mnt \
        /bin/sh -c 'touch /mnt/.probe && test -f /mnt/.probe' >/dev/null 2>&1; then
      ok "Bubblewrap $BWRAP_VER ($BWRAP_BIN) Copy-on-Write OverlayFS probe succeeded"
      BWRAP_OK=1
    else
      fail "Bubblewrap $BWRAP_VER OverlayFS probe failed (check kernel user namespaces)"
    fi
    chmod -R u+rwx "$PROBE_DIR" 2>/dev/null || true
    rm -rf "$PROBE_DIR"
  else
    fail "Bubblewrap $BWRAP_VER < 0.9.0 ($BWRAP_BIN) — OverlayFS unsupported (install bwrap 0.11.1)"
  fi
else
  fail "Bubblewrap (bwrap) not found in PATH"
fi

# 5. RapidDoc 12/12 ONNX Model SHA256 Manifest Verification
RAPID_DIR="${RAPID_DOC_MODEL_DIR:-$HOME/.cache/rapid_doc/models}"
if [[ ! -d "$RAPID_DIR" && -d "/opt/arcnave/rapid_doc/models" ]]; then
  RAPID_DIR="/opt/arcnave/rapid_doc/models"
fi

if [[ -d "$RAPID_DIR" && -f "$MANIFEST" ]]; then
  if (cd "$RAPID_DIR" && sha256sum -c "$MANIFEST" --quiet 2>/dev/null); then
    ok "All 12/12 RapidDoc ONNX models verified (SHA256 match in $RAPID_DIR)"
  else
    MISSING_LIST="$(cd "$RAPID_DIR" && sha256sum -c "$MANIFEST" 2>&1 | grep -v ': OK$' | head -n 12 || true)"
    fail "RapidDoc ONNX manifest check failed in $RAPID_DIR:
$MISSING_LIST"
  fi
else
  fail "RapidDoc ONNX model directory missing ($RAPID_DIR) or manifest missing ($MANIFEST)"
fi

# 6 & 7. Python OCR/Office Libraries + System Binaries Tested INSIDE Bubblewrap
BWRAP_CMD=()
if [[ "$BWRAP_OK" -eq 1 ]]; then
  BWRAP_CMD=(
    "$BWRAP_BIN" --new-session --unshare-pid --die-with-parent
    --ro-bind /usr /usr --ro-bind /bin /bin --ro-bind /lib /lib
    --proc /proc --dev /dev --tmpfs /tmp
  )
  [[ -d /lib64 ]] && BWRAP_CMD+=(--ro-bind /lib64 /lib64)
  [[ -d /etc ]] && BWRAP_CMD+=(--ro-bind /etc /etc)
  [[ -d "$HOME/.local/lib" ]] && BWRAP_CMD+=(--ro-bind "$HOME/.local/lib" "$HOME/.local/lib")
  [[ -d "$HOME/.cache/rapid_doc" ]] && BWRAP_CMD+=(--ro-bind "$HOME/.cache/rapid_doc" "$HOME/.cache/rapid_doc")
  [[ -n "${VIRTUAL_ENV:-}" && -d "$VIRTUAL_ENV" ]] && BWRAP_CMD+=(--ro-bind "$VIRTUAL_ENV" "$VIRTUAL_ENV")
  [[ -d "/opt/arcnave/venv" ]] && BWRAP_CMD+=(--ro-bind /opt/arcnave/venv /opt/arcnave/venv)
  [[ -d "/opt/arcnave/rapid_doc" ]] && BWRAP_CMD+=(--ro-bind /opt/arcnave/rapid_doc /opt/arcnave/rapid_doc)
fi

PY_CHECK='import rapid_doc_rust, fitz, pdfplumber, openpyxl, docx, pptx, pandas, cv2, onnxruntime; print("OK")'
if "${BWRAP_CMD[@]}" python3 -c "$PY_CHECK" >/dev/null 2>&1; then
  ok "All Python OCR/PDF/Office libraries import cleanly${BWRAP_OK:+ inside bwrap}"
else
  fail "Python library import check failed${BWRAP_OK:+ inside bwrap}"
fi

SYS_MISSING=()
for bin in pdftoppm pdftotext tesseract libreoffice qpdf sqlite3 rg; do
  if ! "${BWRAP_CMD[@]}" which "$bin" >/dev/null 2>&1; then
    SYS_MISSING+=("$bin")
  fi
done
if [[ "${#SYS_MISSING[@]}" -eq 0 ]]; then
  if "${BWRAP_CMD[@]}" tesseract --list-langs 2>&1 | grep -qx "tam"; then
    ok "System binaries (pdftoppm, pdftotext, tesseract eng+tam, libreoffice, qpdf, sqlite3, rg) verified${BWRAP_OK:+ inside bwrap}"
  else
    ok "Core system binaries (pdftoppm, pdftotext, tesseract eng, libreoffice, qpdf, sqlite3, rg) verified${BWRAP_OK:+ inside bwrap}"
    warn "tesseract-ocr-tam (Tamil language pack) not installed — run: sudo apt-get install -y tesseract-ocr-tam"
  fi
else
  fail "Missing system binaries${BWRAP_OK:+ inside bwrap}: ${SYS_MISSING[*]}"
fi

# 8. Critical Env & Auth Sanity Check
if [[ -n "${MUSE_BASE_URL:-}" ]]; then
  ok "MUSE_BASE_URL configured ($MUSE_BASE_URL)"
else
  warn "MUSE_BASE_URL not exported in current shell (make sure server launcher exports it)"
fi

echo "================================================================="
echo "  Preflight Summary: PASS=$PASS  WARN=$WARN  FAIL=$FAIL"
echo "================================================================="
[[ "$FAIL" -eq 0 ]]
