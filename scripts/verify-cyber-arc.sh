#!/usr/bin/env bash
# ==============================================================================
# Cyber-Arc Product Integrity Verifier
# Runs in local development and in CI (.github/workflows/verify.yml, the build workflows and
# the upstream-update workflow). One command proves that the tree is releasable:
#
#   1-7   product integrity: harness files, brand assets, removed components, offline lockdown,
#         no dangling references, manifests, locale files
#   8     release rules (scripts/verify-deploy.py): installer identity, batch/PowerShell/shell
#         hygiene, ports, pinned supply chain, workflows, harness wiring, documentation links
#   9     ui/ fingerprint (identical UI source in ArcNave and Cyber-Arc)
#   10    PowerShell scripts parse without errors            (needs pwsh)
#   11    session-sandbox plugin unit checks                 (needs the OpenCode CLI)
#   12    desktop compile gate: cargo check --locked         (needs cargo)
#
# Checks 10-12 need tools that are not on every machine. By default they run when the tool is
# installed and are reported as SKIPPED otherwise. CI makes them mandatory:
#   ARCNAVE_VERIFY_CARGO=auto|required|skip    (default auto)
#   ARCNAVE_VERIFY_PWSH=auto|required|skip     (default auto)   ARCNAVE_PWSH=/path/to/pwsh
#   ARCNAVE_VERIFY_PLUGIN=auto|required|skip   (default auto)   OPENCODE_BIN=/path/to/opencode
# ==============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DESKTOP="$ROOT/ui/packages/desktop"
SKIPPED=0

fail() { echo "[FAIL] $*" >&2; exit 1; }
pass() { echo "[PASS] $*"; }
skip() { echo "[SKIP] $*"; SKIPPED=$((SKIPPED + 1)); }
mode_of() {
  case "$1" in auto|required|skip) echo "$1" ;; *) fail "invalid mode '$1' (use auto, required or skip)" ;; esac
}

# 1. Cyber-Arc Harness core files must stay present
for p in \
  harness/README.md \
  harness/config/opencode.jsonc \
  harness/db/schema.sql \
  harness/plugins/session-sandbox/index.ts \
  harness/plugins/session-sandbox/arcsand.ts \
  harness/plugins/cybercrime-guardrails/index.ts; do
  [[ -f "$ROOT/$p" ]] || fail "Missing Cyber-Arc Harness file: $p"
done
pass "Cyber-Arc Harness core files present"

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
  grep -rq --include='*.rs' -F "$marker" "$DESKTOP/apps" "$DESKTOP/crates" "$DESKTOP/features" "$DESKTOP/plugins" \
    || fail "Missing required ArcNave marker: $marker"
done
pass "Offline lockdown, brand, and cross-platform markers verified"

# 5. Zero dangling references to deleted crates or cloud upsell URLs. No file is exempt:
#    the former dictation.rs / egg.rs stubs are gone and must not come back.
dangling="$(grep -rnE 'hex_client|opencode_feature_egg|opencode_feature_dictation|anoma\.ly/hex|chatgpt\.com/settings/usage|https://opencode\.ai/go' \
  "$DESKTOP/Cargo.toml" "$DESKTOP/Cargo.lock" "$DESKTOP/apps" "$DESKTOP/crates" "$DESKTOP/features" "$DESKTOP/plugins" \
  --exclude-dir=locales --exclude-dir=pgo --exclude-dir=target 2>/dev/null | head -n 10 || true)"
[[ -z "$dangling" ]] || fail "Found dangling reference to a removed crate or cloud upsell URL:
$dangling"
pass "Zero dangling references to deleted crates or cloud upsell URLs (no exempt files)"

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

# 7. Zero upstream brand leaks across all locale files
python3 "$ROOT/scripts/brand-locales.py" --check
pass "All locale files clean (0 brand leaks)"

# 8. Release rules: installer identity, script hygiene, ports, supply chain, workflows, docs
for dup in ui/deploy ui/scripts ui/START-HERE.md; do
  [[ ! -e "$ROOT/$dup" ]] || fail "Duplicate/stale path present: $dup"
done
python3 "$ROOT/scripts/verify-deploy.py" --product cyber-arc --root "$ROOT" || fail "Release rules failed (see the [FAIL] lines above)"
pass "Release rules verified (scripts/verify-deploy.py)"

# 9. ui/ is the shared, unmodified UI source (same fingerprint in ArcNave and Cyber-Arc)
if command -v git >/dev/null 2>&1 && git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  bash "$ROOT/scripts/sync-ui.sh" --verify || fail "ui/ does not match deploy/ui-tree.sha256"
  pass "ui/ matches the recorded fingerprint (deploy/ui-tree.sha256)"
else
  skip "ui/ fingerprint (not a git checkout)"
fi

# 10. PowerShell scripts parse without errors
PWSH_MODE="$(mode_of "${ARCNAVE_VERIFY_PWSH:-auto}")"
PWSH_BIN="${ARCNAVE_PWSH:-$(command -v pwsh || true)}"
if [[ "$PWSH_MODE" == "skip" ]]; then
  skip "PowerShell parse check (ARCNAVE_VERIFY_PWSH=skip)"
elif [[ -n "$PWSH_BIN" && -x "$PWSH_BIN" ]]; then
  mapfile -t PS_FILES < <(cd "$ROOT" && find deploy harness scripts -name '*.ps1' -type f | sort)
  [[ "${#PS_FILES[@]}" -ge 4 ]] || fail "Expected at least 4 PowerShell scripts, found ${#PS_FILES[@]}"
  (
    cd "$ROOT"
    # Parsing needs no culture data; this lets pwsh start on minimal images without ICU.
    DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1 "$PWSH_BIN" -NoLogo -NoProfile -NonInteractive -Command '
      $failed = 0
      foreach ($file in $args) {
        $tokens = $null; $errors = $null
        [void][System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $file).Path, [ref]$tokens, [ref]$errors)
        foreach ($e in $errors) { Write-Host ("{0}:{1}: {2}" -f $file, $e.Extent.StartLineNumber, $e.Message); $failed++ }
      }
      exit $failed
    ' "${PS_FILES[@]}"
  ) || fail "PowerShell parse errors (listed above)"
  pass "PowerShell scripts parse without errors (${#PS_FILES[@]} files)"
elif [[ "$PWSH_MODE" == "required" ]]; then
  fail "pwsh is required (ARCNAVE_VERIFY_PWSH=required) but was not found; set ARCNAVE_PWSH"
else
  skip "PowerShell parse check (pwsh not installed; set ARCNAVE_PWSH or install PowerShell 7)"
fi

# 11. session-sandbox plugin: path mapping and quoting helpers (runs the TypeScript with the runtime CLI)
PLUGIN_MODE="$(mode_of "${ARCNAVE_VERIFY_PLUGIN:-auto}")"
OPENCODE_CLI="${OPENCODE_BIN:-$(command -v opencode || true)}"
if [[ "$PLUGIN_MODE" == "skip" ]]; then
  skip "session-sandbox plugin unit checks (ARCNAVE_VERIFY_PLUGIN=skip)"
elif [[ -n "$OPENCODE_CLI" && -x "$OPENCODE_CLI" ]]; then
  UNIT_LOG="$(mktemp)"
  if BUN_BE_BUN=1 "$OPENCODE_CLI" "$ROOT/harness/tests/arcsand-backend/unit.ts" >"$UNIT_LOG" 2>&1; then
    pass "session-sandbox plugin unit checks ($(grep -c '^\[PASS\]' "$UNIT_LOG") assertions)"
    rm -f "$UNIT_LOG"
  else
    cat "$UNIT_LOG" >&2; rm -f "$UNIT_LOG"
    fail "session-sandbox plugin unit checks failed"
  fi
elif [[ "$PLUGIN_MODE" == "required" ]]; then
  fail "the OpenCode CLI is required (ARCNAVE_VERIFY_PLUGIN=required) but was not found; set OPENCODE_BIN"
else
  skip "session-sandbox plugin unit checks (OpenCode CLI not installed; set OPENCODE_BIN). Full test: harness/tests/arcsand-backend/run.sh"
fi

# 12. Compile gate: the desktop app must type-check against the committed Cargo.lock,
#     with the product identity this repository ships.
CARGO_MODE="$(mode_of "${ARCNAVE_VERIFY_CARGO:-auto}")"
if [[ "$CARGO_MODE" == "skip" ]]; then
  skip "cargo check --locked (ARCNAVE_VERIFY_CARGO=skip)"
elif command -v cargo >/dev/null 2>&1; then
  echo "       cargo check -p opencode-desktop --bin opencode-desktop --profile release-quick --locked  (in.arcnave.cyber-arc)"
  CARGO_LOG="$(mktemp)"
  if (cd "$DESKTOP" && ARCNAVE_PRODUCT_ID="in.arcnave.cyber-arc" ARCNAVE_APP_NAME="Cyber-Arc" \
        cargo check -p opencode-desktop --bin opencode-desktop --profile release-quick --locked) >"$CARGO_LOG" 2>&1; then
    tail -n 2 "$CARGO_LOG" | sed 's/^/       /'
    rm -f "$CARGO_LOG"
    pass "Desktop compiles: cargo check --locked finished with 0 errors"
  else
    grep -E '^(error|warning: unused)' -A 12 "$CARGO_LOG" | head -n 120 >&2 || true
    tail -n 5 "$CARGO_LOG" >&2; rm -f "$CARGO_LOG"
    fail "cargo check --locked failed (errors above)"
  fi
elif [[ "$CARGO_MODE" == "required" ]]; then
  fail "cargo is required (ARCNAVE_VERIFY_CARGO=required) but was not found"
else
  skip "cargo check --locked (cargo not installed; CI runs it with ARCNAVE_VERIFY_CARGO=required)"
fi

if [[ "$SKIPPED" -eq 0 ]]; then
  echo "=== Cyber-Arc integrity check passed (12/12) ==="
else
  echo "=== Cyber-Arc integrity check passed ($((12 - SKIPPED))/12 run, $SKIPPED skipped: see [SKIP] lines) ==="
fi
