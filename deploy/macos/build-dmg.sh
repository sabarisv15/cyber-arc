#!/usr/bin/env bash
# ==============================================================================
# Build the Cyber-Arc unified macOS bundle (Apple Silicon): Desktop UI + Cyber-Arc Harness + ArcSand
#
# DMG layout:
#   Cyber-Arc.app/Contents/MacOS/CyberArc                     desktop UI
#   Cyber-Arc.app/Contents/Resources/CyberArc-CLI             bundled runtime (pinned OpenCode CLI, SHA-256 verified)
#   Cyber-Arc.app/Contents/Resources/opencode-cli.version
#   Cyber-Arc.app/Contents/Resources/harness/               config, plugins and skills (under harness/config/)
#   Cyber-Arc.app/Contents/Resources/sandbox/               ArcSand runtime and installers (read-only copy)
#   Install-ArcSand.command                                 copies sandbox/ to a writable folder and installs it
#   Applications -> /Applications
#
# The desktop app finds Contents/Resources/harness and Contents/Resources/sandbox on its own
# (apps/desktop/src/workspace/servers/sidecar/shell_env.rs) and passes OPENCODE_CONFIG_DIR,
# OPENCODE_CONFIG, ARCNAVE_HARNESS_DIR and ARCSAND_URL to the runtime.
#
# Usage:
#   bash deploy/macos/build-dmg.sh
#
# Environment:
#   ARCSAND_DIR       ArcSand checkout to bundle (default: dist/arcsand, cloned at ARCSAND_REF)
#   ARCSAND_REF       ArcSand release tag or full commit SHA to clone (default: v1.1.0)
#   ARCSAND_REPO      ArcSand repository URL
#   CLI_ARCHIVE       Offline copy of opencode-darwin-arm64.zip (still verified against the pin)
#   DESKTOP_BINARY    Already-built desktop binary to package instead of compiling
#   SKIP_DMG=1        Stage dist/macos-dmg only; do not run hdiutil (also the default off macOS)
#   MACOS_SIGN_IDENTITY  Developer ID identity for codesign (default: ad-hoc signature, not notarized)
# ==============================================================================
set -euo pipefail

# ---- Product identity: the only block that differs between ArcNave and Cyber-Arc ----
PRODUCT_NAME="Cyber-Arc"            # Display name, .app name, Application Support folder
EXE_STEM="CyberArc"               # Contents/MacOS/<stem> and Contents/Resources/<stem>-CLI
PRODUCT_ID="in.arcnave.cyber-arc"   # Bundle identifier and build-time ARCNAVE_PRODUCT_ID
SANDBOX_TEMPLATES="cyber"       # ArcSand template image(s) the sandbox installer prepares
# -------------------------------------------------------------------------------------

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DESKTOP="$ROOT/ui/packages/desktop"
DIST="$ROOT/dist"
STAGE="$DIST/macos-dmg"
APP="$STAGE/$PRODUCT_NAME.app"
RES="$APP/Contents/Resources"
CLI_ASSET="opencode-darwin-arm64.zip"
PIN_FILE="$ROOT/deploy/windows/cli-sha256.txt"
ARCSAND_REF="${ARCSAND_REF:-v1.1.0}"
ARCSAND_REPO="${ARCSAND_REPO:-https://github.com/sabarisv15/arcsand.git}"

die() { echo "[build-dmg] ERROR: $*" >&2; exit 1; }
sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{ print $1 }'
  else shasum -a 256 "$1" | awk '{ print $1 }'; fi
}

VERSION="$(tr -d '[:space:]' < "$ROOT/deploy/windows/upstream-version.txt" | sed 's/^v//')"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "Invalid desktop version in deploy/windows/upstream-version.txt"

# 0. Pinned runtime CLI digest (checked before spending time on the build)
[[ -f "$PIN_FILE" ]] || die "Missing pinned CLI digest file: $PIN_FILE"
PIN_VERSION="$(sed -n 's/^#[[:space:]]*version:[[:space:]]*v\([0-9][0-9.]*\)[[:space:]]*$/\1/p' "$PIN_FILE" | head -n 1)"
[[ "$PIN_VERSION" == "$VERSION" ]] || die "cli-sha256.txt pins v$PIN_VERSION but upstream-version.txt says v$VERSION"
EXPECTED_SHA="$(awk -v asset="$CLI_ASSET" '$1 !~ /^#/ && $2 == asset { print $1 }' "$PIN_FILE" | head -n 1)"
[[ "$EXPECTED_SHA" =~ ^[0-9a-f]{64}$ ]] || die "No pinned SHA-256 for $CLI_ASSET in $PIN_FILE"

echo "=== Building $PRODUCT_NAME unified macOS bundle v$VERSION ==="

# 1. Desktop binary
if [[ -n "${DESKTOP_BINARY:-}" ]]; then
  [[ -f "$DESKTOP_BINARY" ]] || die "DESKTOP_BINARY not found: $DESKTOP_BINARY"
  BUILT="$DESKTOP_BINARY"
  echo "[1/5] Using prebuilt desktop binary: $BUILT"
else
  echo "[1/5] Compiling the desktop UI (release-quick, --locked)..."
  (
    cd "$DESKTOP"
    ARCNAVE_PRODUCT_ID="$PRODUCT_ID" \
    ARCNAVE_APP_NAME="$PRODUCT_NAME" \
    OPENCODE_RUNE_WINDOW_TITLE="$PRODUCT_NAME" \
    OPENCODE_RUNE_BUILD_CHANNEL="stable" \
    OPENCODE_RUNE_VERSION="$VERSION" \
    OPENCODE_VERSION="$VERSION" \
    cargo build -p opencode-desktop --bin opencode-desktop --profile release-quick --locked
  )
  BUILT="${CARGO_TARGET_DIR:-$DESKTOP/target}/release-quick/opencode-desktop"
  [[ -f "$BUILT" ]] || die "Build finished but the binary is missing: $BUILT"
fi

# 2. App bundle skeleton
echo "[2/5] Staging $PRODUCT_NAME.app ..."
rm -rf "$STAGE"
mkdir -p "$APP/Contents/MacOS" "$RES"
install -m 0755 "$BUILT" "$APP/Contents/MacOS/$EXE_STEM"
cp "$DESKTOP/apps/desktop/assets/icon-prod/icon.icns" "$RES/$EXE_STEM.icns"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>${PRODUCT_NAME}</string>
  <key>CFBundleDisplayName</key><string>${PRODUCT_NAME}</string>
  <key>CFBundleIdentifier</key><string>${PRODUCT_ID}</string>
  <key>CFBundleVersion</key><string>${VERSION}</string>
  <key>CFBundleShortVersionString</key><string>${VERSION}</string>
  <key>CFBundleExecutable</key><string>${EXE_STEM}</string>
  <key>CFBundleIconFile</key><string>${EXE_STEM}.icns</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
cp "$ROOT/LICENSE" "$RES/LICENSE.txt"
cp "$DESKTOP/LICENSE" "$RES/LICENSE-OpenCode.txt"
cp "$DESKTOP/THIRD_PARTY_NOTICES.md" "$ROOT/ui/LICENSE-Lucide.txt" "$RES/"

# 3. Harness: the runtime loads plugins/ and skills/ from OPENCODE_CONFIG_DIR (= harness/config)
echo "[3/5] Bundling the harness into Contents/Resources/harness ..."
[[ -f "$ROOT/harness/config/opencode.jsonc" ]] || die "Missing harness directory: $ROOT/harness"
cp -R "$ROOT/harness" "$RES/harness"
rm -rf "$RES/harness/tests"
for part in plugins skills; do
  [[ -d "$RES/harness/$part" ]] || die "Harness is missing $part/"
  mv "$RES/harness/$part" "$RES/harness/config/$part"
done
[[ -f "$RES/harness/config/plugins/session-sandbox/index.ts" ]] || die "Bundled harness is missing the session-sandbox plugin"
[[ -f "$RES/harness/config/plugins/session-sandbox/arcsand.ts" ]] || die "Bundled harness is missing the ArcSand sandbox backend"

# 4. ArcSand sandbox runtime (separate repository, pinned tag) + top-level installer
echo "[4/5] Bundling ArcSand into Contents/Resources/sandbox ..."
ARCSAND_ORIGIN="local checkout (ARCSAND_DIR)"
if [[ -n "${ARCSAND_DIR:-}" ]]; then
  [[ -d "$ARCSAND_DIR" ]] || die "ARCSAND_DIR does not exist: $ARCSAND_DIR"
  ARCSAND_DIR="$(cd "$ARCSAND_DIR" && pwd)"
fi
if [[ -z "${ARCSAND_DIR:-}" ]]; then
  ARCSAND_ORIGIN="$ARCSAND_REPO @ $ARCSAND_REF"
  [[ "$ARCSAND_REF" =~ ^(v[0-9]+\.[0-9]+\.[0-9]+|[0-9a-f]{40})$ ]] \
    || die "ARCSAND_REF must be a release tag (vX.Y.Z) or a full commit SHA, got '$ARCSAND_REF'. Set ARCSAND_DIR for a local checkout."
  ARCSAND_DIR="$DIST/arcsand"
  rm -rf "$ARCSAND_DIR"
  if [[ "$ARCSAND_REF" == v* ]]; then
    git clone --depth 1 --branch "$ARCSAND_REF" "$ARCSAND_REPO" "$ARCSAND_DIR"
  else
    git clone "$ARCSAND_REPO" "$ARCSAND_DIR"
    git -C "$ARCSAND_DIR" checkout --detach "$ARCSAND_REF"
  fi
fi
for required in installers/install-mac.command docker-compose.yml requirements.lock src; do
  [[ -e "$ARCSAND_DIR/$required" ]] || die "Invalid ArcSand directory (missing $required): $ARCSAND_DIR"
done
mkdir -p "$RES/sandbox"
for item in src templates installers scripts docker-compose.yml docker-compose.offline.yml Dockerfile.api \
            pyproject.toml requirements.lock .python-version .env.example LICENSE NOTICE THIRD-PARTY-LICENSES.md README.md; do
  if [[ -e "$ARCSAND_DIR/$item" ]]; then
    cp -R "$ARCSAND_DIR/$item" "$RES/sandbox/$item"
  fi
done
# Never ship build leftovers from a developer checkout.
find "$RES/sandbox" "$RES/harness" \( -name __pycache__ -o -name '*.egg-info' -o -name .pytest_cache -o -name .DS_Store \) -prune -exec rm -rf {} +
printf '%s\n' "$SANDBOX_TEMPLATES" > "$RES/sandbox/install-templates.txt"
ARCSAND_COMMIT="unknown"
ARCSAND_DESCRIBE="unknown"
if [[ -e "$ARCSAND_DIR/.git" ]]; then
  ARCSAND_COMMIT="$(git -C "$ARCSAND_DIR" rev-parse HEAD 2>/dev/null || echo unknown)"
  ARCSAND_DESCRIBE="$(git -C "$ARCSAND_DIR" describe --tags --always --dirty 2>/dev/null || echo unknown)"
fi
printf 'source: %s\ncommit: %s\ndescribe: %s\n' "$ARCSAND_ORIGIN" "$ARCSAND_COMMIT" "$ARCSAND_DESCRIBE" > "$RES/sandbox/ARCSAND-VERSION.txt"
install -m 0755 "$ROOT/deploy/macos/Install-ArcSand.command" "$STAGE/Install-ArcSand.command"
cp "$ROOT/deploy/macos/README.txt" "$STAGE/README.txt"

# 5. Bundled runtime CLI: pinned version, verified SHA-256
echo "[5/5] Bundling the OpenCode runtime CLI v$VERSION (SHA-256 pinned in cli-sha256.txt)..."
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
if [[ -n "${CLI_ARCHIVE:-}" ]]; then
  [[ -f "$CLI_ARCHIVE" ]] || die "CLI_ARCHIVE not found: $CLI_ARCHIVE"
  CLI_SRC="$CLI_ARCHIVE"
else
  CLI_SRC="$WORK/$CLI_ASSET"
  curl --fail --location --silent --show-error --retry 3 --proto '=https' --tlsv1.2 \
    --output "$CLI_SRC" "https://github.com/anomalyco/opencode/releases/download/v$VERSION/$CLI_ASSET"
fi
ACTUAL_SHA="$(sha256_of "$CLI_SRC")"
[[ "$ACTUAL_SHA" == "$EXPECTED_SHA" ]] \
  || die "SHA-256 mismatch for $CLI_ASSET: expected $EXPECTED_SHA, got $ACTUAL_SHA. Nothing was bundled."
echo "  SHA-256 verified: $EXPECTED_SHA"
mkdir -p "$WORK/cli"
unzip -q "$CLI_SRC" -d "$WORK/cli"
[[ -f "$WORK/cli/opencode" ]] || die "$CLI_ASSET does not contain the opencode binary"
install -m 0755 "$WORK/cli/opencode" "$RES/$EXE_STEM-CLI"
printf '%s\n' "$VERSION" > "$RES/opencode-cli.version"

ln -s /Applications "$STAGE/Applications"

# Signature: ad-hoc by default so the bundle is internally consistent. Distribution outside your
# own Macs still needs a Developer ID identity and notarization (see deploy/macos/README.txt).
if command -v codesign >/dev/null 2>&1; then
  if [[ -n "${MACOS_SIGN_IDENTITY:-}" ]]; then
    # Notarization needs every Mach-O file signed by the same Developer ID, inside out. The
    # runtime CLI is a JIT-compiling JavaScript runtime, so it needs these entitlements to
    # run under the hardened runtime. (This Developer ID path has not been exercised in CI:
    # it needs your Apple certificate. Check the result with `spctl -a -vv` before shipping.)
    cat > "$WORK/cli-entitlements.plist" <<'ENTITLEMENTS'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>com.apple.security.cs.allow-jit</key><true/>
  <key>com.apple.security.cs.allow-unsigned-executable-memory</key><true/>
  <key>com.apple.security.cs.disable-library-validation</key><true/>
</dict></plist>
ENTITLEMENTS
    codesign --force --options runtime --timestamp --entitlements "$WORK/cli-entitlements.plist" \
      --sign "$MACOS_SIGN_IDENTITY" "$RES/$EXE_STEM-CLI"
    codesign --force --options runtime --timestamp --sign "$MACOS_SIGN_IDENTITY" "$APP"
  else
    codesign --force --sign - "$APP" || echo "[build-dmg] WARNING: ad-hoc codesign failed; the bundle is left unsigned." >&2
  fi
fi

DMG="$DIST/$PRODUCT_NAME-$VERSION-macOS-arm64.dmg"
if [[ "${SKIP_DMG:-0}" == "1" ]] || ! command -v hdiutil >/dev/null 2>&1; then
  echo "Staged bundle ready (no DMG created): $STAGE"
else
  rm -f "$DMG"
  hdiutil create -volname "$PRODUCT_NAME" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
  echo "DONE: $DMG"
fi
