#!/usr/bin/env bash
# One-Command Installer for ArcNave General Harness (Linux / macOS / WSL2)
#
# 1. Installs the runtime CLI & server if not already present (pass --skip-opencode for offline hosts).
#    The runtime comes from sandbox/install-opencode.sh: a version-pinned release archive whose
#    SHA-256 must match sandbox/opencode-cli.sha256. Nothing is piped from the network into a shell.
# 2. Copies config/, plugins/, and skills/ into ~/.config/opencode/
#    (backing up any existing ~/.config/opencode/opencode.jsonc first).
# 3. Marks all launcher and skill scripts executable.
#
# Usage:
#   bash sandbox/install.sh --muse15               # Meta Muse Glimmer 1.5 30B (GCloud / local llama-server)
#   bash sandbox/install.sh --vllm                 # Self-hosted vLLM Gemma 4 31B (default)
#   bash sandbox/install.sh --adaption             # Adaption Labs hosted API
#   bash sandbox/install.sh --skip-opencode        # Do not download runtime binary
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
PROVIDER_MODE="muse15"
SKIP_OPENCODE=0

for arg in "$@"; do
  case "$arg" in
    --muse15) PROVIDER_MODE="muse15" ;;
    --adaption) PROVIDER_MODE="adaption" ;;
    --vllm) PROVIDER_MODE="vllm" ;;
    --skip-opencode) SKIP_OPENCODE=1 ;;
    *) echo "Unknown option: $arg" >&2; exit 1 ;;
  esac
done

export PATH="$HOME/.opencode/bin:$HOME/.local/bin:$PATH"

if [[ "$SKIP_OPENCODE" -eq 0 ]]; then
  if command -v opencode >/dev/null 2>&1; then
    echo "[arcnave-install] Found existing runtime: $(opencode --version 2>/dev/null || echo installed)"
  else
    echo "[arcnave-install] Installing ArcNave runtime engine..."
    bash "$ROOT_DIR/sandbox/install-opencode.sh"
    export PATH="$HOME/.opencode/bin:$HOME/.local/bin:$PATH"
    echo "[arcnave-install] Runtime installed: $(opencode --version 2>/dev/null || echo ok)"
  fi
fi

# Source layout: the repository keeps plugins/ and skills/ beside config/; the desktop bundle
# ({app}\harness, Contents/Resources/harness) ships them inside config/.
PLUGINS_SRC="$ROOT_DIR/plugins"
SKILLS_SRC="$ROOT_DIR/skills"
[[ -d "$PLUGINS_SRC" ]] || PLUGINS_SRC="$ROOT_DIR/config/plugins"
[[ -d "$SKILLS_SRC" ]] || SKILLS_SRC="$ROOT_DIR/config/skills"
[[ -d "$PLUGINS_SRC" && -d "$SKILLS_SRC" ]] || { echo "ERROR: plugins/ or skills/ not found under $ROOT_DIR" >&2; exit 1; }

mkdir -p "$TARGET_DIR/commands" "$TARGET_DIR/db" "$TARGET_DIR/plugins" "$TARGET_DIR/skills"

if [[ -f "$TARGET_DIR/opencode.jsonc" ]]; then
  BACKUP="$TARGET_DIR/opencode.jsonc.bak.$(date +%Y%m%d_%H%M%S)"
  cp "$TARGET_DIR/opencode.jsonc" "$BACKUP"
  echo "[arcnave-install] Backed up existing config to $BACKUP"
fi

cp "$ROOT_DIR/config/AGENTS.md" "$TARGET_DIR/AGENTS.md"
if [[ -d "$ROOT_DIR/config/commands" ]]; then
  cp -a "$ROOT_DIR/config/commands/." "$TARGET_DIR/commands/"
fi
if [[ -d "$ROOT_DIR/db" ]]; then
  cp -a "$ROOT_DIR/db/." "$TARGET_DIR/db/"
fi
case "$PROVIDER_MODE" in
  muse15)   cp "$ROOT_DIR/config/opencode.muse15.jsonc" "$TARGET_DIR/opencode.jsonc" ;;
  *)        cp "$ROOT_DIR/config/opencode.jsonc" "$TARGET_DIR/opencode.jsonc" ;;
esac

for plugin_dir in "$PLUGINS_SRC"/*; do
  plugin_name="$(basename "$plugin_dir")"
  rm -rf "$TARGET_DIR/plugins/$plugin_name"
  cp -a "$plugin_dir" "$TARGET_DIR/plugins/$plugin_name"
done

for skill_dir in "$SKILLS_SRC"/*; do
  skill_name="$(basename "$skill_dir")"
  rm -rf "$TARGET_DIR/skills/$skill_name"
  cp -a "$skill_dir" "$TARGET_DIR/skills/$skill_name"
done

chmod +x \
  "$ROOT_DIR/sandbox/init-postgres.sh" \
  "$ROOT_DIR/sandbox/run-chat.sh" \
  "$ROOT_DIR/sandbox/run-server.sh" \
  "$ROOT_DIR/sandbox/install.sh" \
  "$ROOT_DIR/sandbox/install-opencode.sh" \
  "$ROOT_DIR/specs/serve-local-models.sh"

if [[ -f "$ROOT_DIR/windows/wsl-bootstrap.sh" ]]; then
  chmod +x "$ROOT_DIR/windows/wsl-bootstrap.sh"
fi

find "$TARGET_DIR/skills" -type f -name "*.py" -exec chmod +x {} +

if command -v psql >/dev/null 2>&1; then
  echo "[arcnave-install] Initializing local Cyber-Arc PostgreSQL database (127.0.0.1)..."
  bash "$ROOT_DIR/sandbox/init-postgres.sh" || echo "[arcnave-install] WARN: PostgreSQL init skipped; run sandbox/init-postgres.sh manually."
else
  echo "[arcnave-install] NOTE: Install 'postgresql' package and run 'bash sandbox/init-postgres.sh' to enable local PostgreSQL."
fi

echo "[arcnave-install] Installed Cyber-Arc Cybercrime Investigation Harness to $TARGET_DIR (provider=$PROVIDER_MODE)"
echo "[arcnave-install] Skills installed  : $(ls -1 "$TARGET_DIR/skills" | wc -l)"
echo "[arcnave-install] Plugins installed : $(ls -1 "$TARGET_DIR/plugins" | tr '\n' ' ')"
echo "[arcnave-install] Next step: export your provider env vars (see README.md) and run sandbox/run-chat.sh or sandbox/run-server.sh"
