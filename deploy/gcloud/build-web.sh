#!/usr/bin/env bash
# Build ArcNave Web UI (Wasm/WebGPU + Brotli-11) into /var/www/arcnave
# Uses the official packages/desktop/scripts/web.ps1 build pipeline.
set -euo pipefail

[[ -f /etc/arcnave/arcnave.env ]] && set -a && source /etc/arcnave/arcnave.env && set +a

REPO_DIR="${ARCNAAVE_REPO_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
WEB_ROOT="${ARCNAAVE_WEB_ROOT:-/var/www/arcnave}"
DESKTOP_DIR="$REPO_DIR/ui/packages/desktop"

export PATH="$HOME/.cargo/bin:$PATH"
export OPENCODE_RUNE_WINDOW_TITLE="ArcNave"
UPSTREAM_VER="$(tr -d '[:space:]' < "$REPO_DIR/deploy/windows/upstream-version.txt" 2>/dev/null | sed 's/^v//' || echo '2.7.0')"
[[ -n "$UPSTREAM_VER" ]] || UPSTREAM_VER="2.7.0"
export OPENCODE_RUNE_VERSION="$UPSTREAM_VER"
export OPENCODE_VERSION="$UPSTREAM_VER"
export OPENCODE_CHANNEL="latest"

if ! command -v pwsh >/dev/null 2>&1; then
  echo "ERROR: PowerShell (pwsh) is required to run scripts/web.ps1. Run deploy/gcloud/setup-vm.sh first." >&2
  exit 1
fi

mkdir -p "$(dirname "$WEB_ROOT")"
echo "[arcnave-web] Building ArcNave Web UI from $DESKTOP_DIR -> $WEB_ROOT"
pwsh -NoProfile -File "$DESKTOP_DIR/scripts/web.ps1" -NoServe -Out "$WEB_ROOT" "$@"
echo "[arcnave-web] Build complete: $WEB_ROOT"
