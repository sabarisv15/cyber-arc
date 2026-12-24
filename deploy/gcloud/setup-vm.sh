#!/usr/bin/env bash
# One-Time Linux GPU Server Bootstrapper for ArcNave (General Edition)
# Tested on Ubuntu 22.04, 24.04, and 26.04.
# Supports offline/air-gapped overrides via:
#   OPENCODE_OFFLINE_BIN=/path/to/opencode-v2.6.7
#   RAPID_DOC_OFFLINE_DIR=/path/to/12-onnx-models
#   ARCNAVE_SKIP_WEB_BUILD_TOOLS=1   (skip Caddy/Node/Rust/pwsh if Desktop-only)
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ARCNAAVE_USER="${SUDO_USER:-$USER}"
ARCNAAVE_HOME="$(eval echo "~$ARCNAAVE_USER")"
BWRAP_MIN_VERSION="0.9.0"
BWRAP_TARGET_VERSION="0.11.1"
OPENCODE_PIN_VERSION="$(tr -d '[:space:]' < "$REPO_DIR/deploy/windows/upstream-version.txt" 2>/dev/null | sed 's/^v//' || echo '2.6.7')"
[[ -n "$OPENCODE_PIN_VERSION" ]] || OPENCODE_PIN_VERSION="2.6.7"

version_ge() {
  [[ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -n 1)" == "$2" ]]
}

echo "================================================================="
echo "  ArcNave General Server Setup (Ubuntu 22.04 / 24.04 / 26.04)"
echo "================================================================="

echo "[1/7] Installing system packages (Bubblewrap, PostgreSQL, OCR, PDF, LibreOffice, SQLite)..."
sudo apt-get update -qq
sudo apt-get install -y --no-install-recommends \
  bubblewrap ca-certificates curl debian-keyring debian-archive-keyring apt-transport-https \
  fonts-noto-core fonts-noto-extra ghostscript git gnupg \
  libcairo2 libgl1 libglib2.0-0 libpango-1.0-0 libpangocairo-1.0-0 \
  libreoffice-calc libreoffice-core libreoffice-writer \
  pandoc poppler-utils postgresql postgresql-client python3 python3-pip python3-venv \
  qpdf ripgrep rsync sqlite3 tesseract-ocr tesseract-ocr-tam unzip xz-utils

# Ensure Bubblewrap >= 0.9.0 for Copy-on-Write OverlayFS (--overlay-src / --overlay)
BWRAP_VER="$(bwrap --version 2>/dev/null | awk '{print $2}' || echo '0.0.0')"
if ! version_ge "$BWRAP_VER" "$BWRAP_MIN_VERSION"; then
  echo "[1b/7] Bubblewrap $BWRAP_VER < $BWRAP_MIN_VERSION (Ubuntu 22.04 lacks OverlayFS) — building official bubblewrap $BWRAP_TARGET_VERSION..."
  sudo apt-get install -y --no-install-recommends build-essential libcap-dev meson ninja-build pkg-config
  TMP_BWRAP="$(mktemp -d)"
  trap 'rm -rf "$TMP_BWRAP"' EXIT
  curl -fsSL "https://github.com/containers/bubblewrap/releases/download/v${BWRAP_TARGET_VERSION}/bubblewrap-${BWRAP_TARGET_VERSION}.tar.xz" \
    -o "$TMP_BWRAP/bwrap.tar.xz"
  tar -xf "$TMP_BWRAP/bwrap.tar.xz" -C "$TMP_BWRAP"
  meson setup "$TMP_BWRAP/build" "$TMP_BWRAP/bubblewrap-${BWRAP_TARGET_VERSION}" --prefix=/usr/local -Dman=disabled -Dtests=false
  ninja -C "$TMP_BWRAP/build"
  sudo ninja -C "$TMP_BWRAP/build" install
  rm -rf "$TMP_BWRAP"
  trap - EXIT
  echo "  -> Installed $(/usr/local/bin/bwrap --version)"
else
  echo "  -> Bubblewrap $BWRAP_VER satisfies >= $BWRAP_MIN_VERSION"
fi

if [[ "${ARCNAVE_SKIP_WEB_BUILD_TOOLS:-0}" != "1" ]]; then
  echo "[2/7] Installing Caddy (automatic HTTPS reverse proxy)..."
  if ! command -v caddy >/dev/null 2>&1; then
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
    sudo apt-get update -qq && sudo apt-get install -y caddy
  fi

  echo "[3/7] Installing Node.js 20 + PowerShell (pwsh) + Rust 1.99.1 + wasm-bindgen-cli 0.2.129..."
  if ! command -v node >/dev/null 2>&1; then
    curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
    sudo apt-get install -y nodejs
  fi
  if ! command -v pwsh >/dev/null 2>&1; then
    source /etc/os-release
    curl -fsSL "https://packages.microsoft.com/config/ubuntu/${VERSION_ID}/packages-microsoft-prod.deb" -o /tmp/packages-microsoft-prod.deb
    sudo dpkg -i /tmp/packages-microsoft-prod.deb && rm -f /tmp/packages-microsoft-prod.deb
    sudo apt-get update -qq && sudo apt-get install -y powershell
  fi
  if ! command -v rustup >/dev/null 2>&1; then
    curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --default-toolchain 1.99.1
  fi
  export PATH="$HOME/.cargo/bin:$PATH"
  rustup toolchain install 1.99.1 --component clippy --component rustfmt
  rustup target add wasm32-unknown-unknown --toolchain 1.99.1
  if ! wasm-bindgen --version 2>/dev/null | grep -q "0.2.129"; then
    cargo +1.99.1 install wasm-bindgen-cli --version 0.2.129 --locked
  fi
else
  echo "[2-3/7] Skipping Web UI build tools (ARCNAVE_SKIP_WEB_BUILD_TOOLS=1)."
fi

echo "[4/7] Installing Python document/OCR packages (cross-Python compatible)..."
pip3 install --user --break-system-packages -r "$REPO_DIR/harness/specs/requirements-core.txt" \
  || pip3 install --user -r "$REPO_DIR/harness/specs/requirements-core.txt"

echo "[4b/7] Ensuring RapidDoc ONNX model directory ($ARCNAAVE_HOME/.cache/rapid_doc/models)..."
RAPID_DIR="$ARCNAAVE_HOME/.cache/rapid_doc/models"
mkdir -p "$RAPID_DIR"
if [[ -n "${RAPID_DOC_OFFLINE_DIR:-}" && -d "$RAPID_DOC_OFFLINE_DIR" ]]; then
  cp -a "$RAPID_DOC_OFFLINE_DIR"/*.onnx "$RAPID_DIR/"
  echo "  -> Copied offline RapidDoc ONNX models from $RAPID_DOC_OFFLINE_DIR"
fi

echo "[5/7] Installing Cyber-Arc runtime engine (verified v${OPENCODE_PIN_VERSION}) + Cyber-Arc Harness + Local PostgreSQL..."
if [[ -n "${OPENCODE_OFFLINE_BIN:-}" && -x "$OPENCODE_OFFLINE_BIN" ]]; then
  mkdir -p "$ARCNAAVE_HOME/.opencode/bin"
  cp "$OPENCODE_OFFLINE_BIN" "$ARCNAAVE_HOME/.opencode/bin/opencode"
  chmod +x "$ARCNAAVE_HOME/.opencode/bin/opencode"
  bash "$REPO_DIR/harness/sandbox/install.sh" --muse15 --skip-opencode
else
  bash "$REPO_DIR/harness/sandbox/install.sh" --muse15
fi
bash "$REPO_DIR/harness/sandbox/init-postgres.sh"

INSTALLED_OC="$(PATH="$ARCNAAVE_HOME/.opencode/bin:$HOME/.opencode/bin:$PATH" opencode --version 2>/dev/null || echo 'unknown')"
if [[ "$INSTALLED_OC" != *"$OPENCODE_PIN_VERSION"* ]]; then
  echo "  -> WARNING: Installed runtime is '$INSTALLED_OC' (verified baseline is v${OPENCODE_PIN_VERSION})."
fi

echo "[6/7] Preparing /etc/arcnave, /opt/arcnave, and /var/www/arcnave..."
sudo mkdir -p /etc/arcnave /opt/arcnave/workspace /opt/arcnave/models /var/www/arcnave
sudo chown -R "$ARCNAAVE_USER:$ARCNAAVE_USER" /opt/arcnave /var/www/arcnave
if [[ ! -f /etc/arcnave/arcnave.env ]]; then
  sudo cp "$REPO_DIR/deploy/gcloud/.env.example" /etc/arcnave/arcnave.env
  sudo chown "$ARCNAAVE_USER:$ARCNAAVE_USER" /etc/arcnave/arcnave.env
  chmod 600 /etc/arcnave/arcnave.env
  echo "  -> Created /etc/arcnave/arcnave.env (EDIT OPENCODE_SERVER_PASSWORD before starting!)"
fi
if [[ -d /etc/caddy ]]; then
  sudo cp "$REPO_DIR/deploy/gcloud/Caddyfile" /etc/caddy/Caddyfile
fi

echo "[7/7] Installing systemd services (arcnave-llama, arcnave-server, arcnave-sync.timer)..."
for unit in arcnave-llama.service arcnave-server.service arcnave-sync.service arcnave-sync.timer; do
  sed \
    -e "s|__ARCNAAVE_USER__|$ARCNAAVE_USER|g" \
    -e "s|__ARCNAAVE_HOME__|$ARCNAAVE_HOME|g" \
    -e "s|__ARCNAAVE_REPO__|$REPO_DIR|g" \
    "$REPO_DIR/deploy/gcloud/systemd/$unit" | sudo tee "/etc/systemd/system/$unit" >/dev/null
done
sudo systemctl daemon-reload

chmod +x "$REPO_DIR/deploy/gcloud/"*.sh "$REPO_DIR/deploy/scripts/"*.sh

echo ""
echo "[DONE] Next steps:"
echo "  1. Edit /etc/arcnave/arcnave.env and set a strong OPENCODE_SERVER_PASSWORD"
echo "  2. Place Muse Glimmer 1.5 GGUFs (Q8_0 + mmproj + dflash) in /opt/arcnave/models/"
echo "  3. Place all 12 RapidDoc ONNX models in $RAPID_DIR"
echo "  4. Verify everything passes before serving users:"
echo "       bash $REPO_DIR/deploy/scripts/preflight-check.sh"
