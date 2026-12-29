#!/usr/bin/env bash
# ==============================================================================
# Cyber-Arc Product Integrity Verifier
# Runs in local development and CI (including upstream OpenCode merge checks)
# to guarantee Cyber-Arc harness, shared ArcNave UI branding, offline lockdown,
# bloat removal, and unified UI + Harness + ArcSand installer wiring stay intact.
# ==============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DESKTOP="$ROOT/ui/packages/desktop"

fail() { echo "[FAIL] $*" >&2; exit 1; }
pass() { echo "[PASS] $*"; }

# 1. Cyber-Arc Harness core files must stay present
for p in \
  harness/README.md \
  harness/config/opencode.jsonc \
  harness/db/schema.sql \
  harness/plugins/session-sandbox/index.ts \
  harness/plugins/cybercrime-guardrails/index.ts; do
  [[ -f "$ROOT/$p" ]] || fail "Missing Cyber-Arc harness file: $p"
done
pass "Cyber-Arc harness core files, schema, and plugins present"

# 2. Brand module, theme, fonts, and icons must stay present
for p in \
  crates/opencode-ui/src/brand.rs \
  arcnave.json \
  apps/desktop/assets/arcnave/icon.ico \
  apps/desktop/assets/arcnave/icon.svg \
  apps/desktop/assets/icon-prod/icon.icns \
  apps/desktop/assets/icon-prod/icon.png \
  crates/opencode-ui/assets/fonts/arcnave-Glide.ttf \
  crates/opencode-ui/assets/fonts/arcnave-Glide-Sans.ttf \
  crates/opencode-ui/assets/fonts/CuriousSans-Regular.ttf; do
  [[ -f "$DESKTOP/$p" ]] || fail "Missing shared ArcNave UI brand asset: $p"
done
pass "Shared ArcNave UI brand module, icons, and bundled fonts verified"

# 3. Removed crates and plugins must stay deleted (never return on upstream merges)
for dead in \
  features/egg \
  features/dictation \
  crates/hex-client \
  plugins/debug \
  plugins/pairing \
  plugins/usage; do
  [[ ! -e "$DESKTOP/$dead" ]] || fail "Removed component reappeared: $dead"
done
pass "Removed crates (egg, dictation, hex-client) and plugins (debug, pairing, usage) absent"

# 4. Offline lockdown & ArcNave brand markers must stay intact
for marker in \
  "ARCNAVE_ALLOW_ONLINE" \
  "arcnave.in" \
  "arcnave Glide" \
  "Curious Sans" \
  "ARCNAVE_REMOTE_FILES" \
  "find_python"; do
  grep -rq --include='*.rs' -F "$marker" "$DESKTOP" || fail "Missing required ArcNave marker: $marker"
done
pass "Offline lockdown, brand, and cross-platform markers verified"

# 5. Zero dangling references to deleted crates or cloud upsell URLs
if grep -rnE 'hex_client|opencode_feature_egg|opencode_feature_dictation|anoma\.ly/hex|chatgpt\.com/settings/usage|https://opencode\.ai/go' \
  "$DESKTOP/Cargo.toml" "$DESKTOP/apps" "$DESKTOP/crates" "$DESKTOP/features" "$DESKTOP/plugins" \
  --exclude-dir=locales --exclude-dir=pgo --exclude=dictation.rs --exclude=egg.rs >/dev/null 2>&1; then
  fail "Found dangling reference to removed crate or cloud upsell URL"
fi
pass "Zero dangling references to deleted crates or cloud upsell URLs"

# 6. Validate Cargo TOML and prebaked plugin JSON caches
python3 - "$DESKTOP" <<'PY'
import json, pathlib, sys, tomllib

desktop = pathlib.Path(sys.argv[1])
for rel in ("Cargo.toml", "apps/desktop/Cargo.toml", "apps/desktop-library/Cargo.toml", "features/tips/Cargo.toml"):
    tomllib.load((desktop / rel).open("rb"))

for rel in (
    "apps/desktop/assets/web-plugin-records-en.json",
    "apps/desktop/src/plugin_host/runtime/prebaked_en.json",
):
    data = json.load((desktop / rel).open("r", encoding="utf-8"))
    plugins = data.get("plugins", {})
    for dead in ("debug", "pairing", "usage"):
        assert dead not in plugins, f"Dead plugin {dead} found in {rel}"
PY
pass "Cargo TOML manifests and prebaked plugin JSON caches valid"

# 7. Zero upstream brand leaks across all 64 locale files
python3 "$ROOT/scripts/brand-locales.py" --check
pass "All locale files clean (0 brand leaks)"

# 8. Clean repository layout & unified installer wiring (UI + Cyber Harness + ArcSand)
for dup in ui/deploy ui/scripts ui/START-HERE.md; do
  [[ ! -e "$ROOT/$dup" ]] || fail "Duplicate/stale path present: $dup"
done
grep -qF 'ArcSandDir' "$ROOT/deploy/windows/Build-ArcNave-Desktop.ps1" || fail "Windows build script missing ArcSand bundling"
grep -qF 'sandbox\installers\install-windows.bat' "$ROOT/deploy/windows/ArcNave.iss" || fail "Windows Inno Setup script missing ArcSand installer entry"
grep -qF 'sabarisv15/arcsand' "$ROOT/.github/workflows/build-windows-desktop.yml" || fail "Windows workflow missing ArcSand checkout"
grep -qF 'sabarisv15/arcsand' "$ROOT/.github/workflows/build-macos-desktop.yml" || fail "macOS workflow missing ArcSand checkout"
pass "Clean repository layout and unified UI + Cyber Harness + ArcSand installer wiring verified"

echo "=== Cyber-Arc integrity check passed (8/8) ==="
