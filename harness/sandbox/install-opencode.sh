#!/usr/bin/env bash
# Version-pinned, checksum-verified installer for the OpenCode runtime CLI.
#
# Replaces `curl https://opencode.ai/v2/install | bash`: the release archive is
# downloaded from a fixed, versioned URL and its SHA-256 must match the digest
# pinned in opencode-cli.sha256 (shipped next to this script) before anything is
# extracted or executed.
#
# Usage:
#   bash install-opencode.sh                 # install into ~/.opencode/bin
#   bash install-opencode.sh --dir /opt/bin  # install into another directory
#   bash install-opencode.sh --archive FILE  # offline: verify + install a pre-downloaded archive
#   bash install-opencode.sh --print-asset   # print the asset name for this host and exit
#
# Environment:
#   OPENCODE_CLI_SHA256_FILE  alternate pin file (default: opencode-cli.sha256 beside this script)
#   OPENCODE_CLI_BASE_URL     alternate mirror (default: GitHub release downloads); digests still apply
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SUMS_FILE="${OPENCODE_CLI_SHA256_FILE:-$SCRIPT_DIR/opencode-cli.sha256}"
BASE_URL="${OPENCODE_CLI_BASE_URL:-https://github.com/anomalyco/opencode/releases/download}"
INSTALL_DIR="${OPENCODE_INSTALL_DIR:-$HOME/.opencode/bin}"
ARCHIVE=""
PRINT_ASSET=0

die() { echo "[install-opencode] ERROR: $*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dir) [[ $# -ge 2 ]] || die "--dir needs a value"; INSTALL_DIR="$2"; shift 2 ;;
    --archive) [[ $# -ge 2 ]] || die "--archive needs a value"; ARCHIVE="$2"; shift 2 ;;
    --print-asset) PRINT_ASSET=1; shift ;;
    *) die "Unknown option: $1" ;;
  esac
done

[[ -f "$SUMS_FILE" ]] || die "Missing pinned digest file: $SUMS_FILE"
VERSION="$(sed -n 's/^# version:[[:space:]]*\(v[0-9][0-9.]*\)[[:space:]]*$/\1/p' "$SUMS_FILE" | head -n 1)"
[[ "$VERSION" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "No valid '# version: vX.Y.Z' line in $SUMS_FILE"

case "$(uname -s)/$(uname -m)" in
  Linux/x86_64|Linux/amd64)   ASSET="opencode-linux-x64.tar.gz" ;;
  Linux/aarch64|Linux/arm64)  ASSET="opencode-linux-arm64.tar.gz" ;;
  Darwin/arm64)               ASSET="opencode-darwin-arm64.zip" ;;
  Darwin/x86_64)              ASSET="opencode-darwin-x64.zip" ;;
  *) die "Unsupported platform: $(uname -s)/$(uname -m)" ;;
esac
if [[ "$PRINT_ASSET" -eq 1 ]]; then
  echo "$VERSION $ASSET"
  exit 0
fi

EXPECTED="$(awk -v asset="$ASSET" '$1 !~ /^#/ && $2 == asset { print $1 }' "$SUMS_FILE" | head -n 1)"
[[ "$EXPECTED" =~ ^[0-9a-f]{64}$ ]] || die "No pinned SHA-256 for $ASSET in $SUMS_FILE"

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{ print $1 }'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{ print $1 }'
  else
    die "Neither sha256sum nor shasum is available"
  fi
}

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

if [[ -n "$ARCHIVE" ]]; then
  [[ -f "$ARCHIVE" ]] || die "Archive not found: $ARCHIVE"
  SRC="$ARCHIVE"
else
  command -v curl >/dev/null 2>&1 || die "curl is required to download $ASSET"
  SRC="$WORK/$ASSET"
  echo "[install-opencode] Downloading $ASSET ($VERSION)..."
  curl --fail --location --silent --show-error --retry 3 --proto '=https' --tlsv1.2 \
    --output "$SRC" "$BASE_URL/$VERSION/$ASSET"
fi

ACTUAL="$(sha256_of "$SRC")"
if [[ "$ACTUAL" != "$EXPECTED" ]]; then
  die "SHA-256 mismatch for $ASSET: expected $EXPECTED, got $ACTUAL. Nothing was installed."
fi
echo "[install-opencode] SHA-256 verified: $EXPECTED"

mkdir -p "$WORK/extract"
case "$ASSET" in
  *.tar.gz) tar -xzf "$SRC" -C "$WORK/extract" ;;
  *.zip)
    command -v unzip >/dev/null 2>&1 || die "unzip is required to extract $ASSET"
    unzip -q "$SRC" -d "$WORK/extract"
    ;;
esac
[[ -f "$WORK/extract/opencode" ]] || die "Archive $ASSET does not contain the opencode binary"

mkdir -p "$INSTALL_DIR"
install -m 0755 "$WORK/extract/opencode" "$INSTALL_DIR/opencode"
echo "[install-opencode] Installed OpenCode runtime $VERSION to $INSTALL_DIR/opencode"
