#!/usr/bin/env bash
# ==============================================================================
# Refresh the pinned SHA-256 digests of the OpenCode runtime CLI release assets.
#
# Writes the same content to both pin files:
#   deploy/windows/cli-sha256.txt        (Windows build script, macOS DMG build)
#   harness/sandbox/opencode-cli.sha256  (install-opencode.sh, Dockerfile, WSL bootstrap)
#
# Each asset is downloaded from the fixed, versioned release URL and hashed locally. When the
# GitHub release API publishes a digest for the asset, it must agree with the local hash.
# The result is a normal diff for a human to review before it is merged; nothing here is
# trusted automatically by the build.
#
# Usage:
#   bash scripts/update-cli-pins.sh            # version from deploy/windows/upstream-version.txt
#   bash scripts/update-cli-pins.sh v2.7.0     # explicit version
#   bash scripts/update-cli-pins.sh --check    # only verify: both files identical, version matches
# ==============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PIN_A="$ROOT/deploy/windows/cli-sha256.txt"
PIN_B="$ROOT/harness/sandbox/opencode-cli.sha256"
VERSION_FILE="$ROOT/deploy/windows/upstream-version.txt"
REPO_SLUG="anomalyco/opencode"
ASSETS=(
  opencode-windows-x64-baseline.zip
  opencode-darwin-arm64.zip
  opencode-darwin-x64.zip
  opencode-linux-x64.tar.gz
  opencode-linux-arm64.tar.gz
)

die() { echo "[update-cli-pins] ERROR: $*" >&2; exit 1; }

if [[ "${1:-}" == "--check" ]]; then
  [[ -f "$PIN_A" && -f "$PIN_B" ]] || die "pin file missing"
  cmp -s "$PIN_A" "$PIN_B" || die "deploy/windows/cli-sha256.txt and harness/sandbox/opencode-cli.sha256 differ"
  want="$(tr -d '[:space:]' < "$VERSION_FILE")"
  have="$(sed -n 's/^# version:[[:space:]]*\(v[0-9][0-9.]*\)[[:space:]]*$/\1/p' "$PIN_A" | head -n 1)"
  [[ "$want" == "$have" ]] || die "pins are for $have but upstream-version.txt says $want"
  for asset in "${ASSETS[@]}"; do
    awk -v a="$asset" '$1 ~ /^[0-9a-f]{64}$/ && $2 == a { found = 1 } END { exit !found }' "$PIN_A" \
      || die "no valid SHA-256 for $asset"
  done
  echo "[update-cli-pins] OK: pins are consistent for $have"
  exit 0
fi

VERSION="${1:-$(tr -d '[:space:]' < "$VERSION_FILE")}"
[[ "$VERSION" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "version must look like v1.2.3, got '$VERSION'"
command -v curl >/dev/null 2>&1 || die "curl is required"
command -v sha256sum >/dev/null 2>&1 || die "sha256sum is required"

BASE="https://github.com/$REPO_SLUG/releases/download/$VERSION"
API_JSON="$(curl --fail --silent --show-error --retry 3 --proto '=https' --tlsv1.2 \
  ${GITHUB_TOKEN:+-H "Authorization: Bearer $GITHUB_TOKEN"} \
  "https://api.github.com/repos/$REPO_SLUG/releases/tags/$VERSION" 2>/dev/null || true)"
if [[ -z "$API_JSON" ]] && command -v gh >/dev/null 2>&1; then
  API_JSON="$(gh api "repos/$REPO_SLUG/releases/tags/$VERSION" 2>/dev/null || true)"
fi
[[ -n "$API_JSON" ]] || echo "[update-cli-pins] note: GitHub release API not reachable; digests are not cross-checked" >&2

OUT="$(mktemp)"
trap 'rm -f "$OUT"' EXIT
cat > "$OUT" <<HEADER
# Pinned SHA-256 digests of the upstream OpenCode runtime CLI release assets.
# version: $VERSION
# source:  https://github.com/$REPO_SLUG/releases/download/$VERSION/<asset>
#
# Build scripts, installers and Dockerfiles verify every download against this
# file and refuse to continue on a mismatch. When deploy/windows/upstream-version.txt
# changes, run scripts/update-cli-pins.sh (it rewrites this file and its twin,
# deploy/windows/cli-sha256.txt = harness/sandbox/opencode-cli.sha256) and review the diff.
HEADER

for asset in "${ASSETS[@]}"; do
  echo "[update-cli-pins] hashing $asset ..." >&2
  sum="$(curl --fail --location --silent --show-error --retry 3 --proto '=https' --tlsv1.2 "$BASE/$asset" | sha256sum | awk '{ print $1 }')"
  [[ "$sum" =~ ^[0-9a-f]{64}$ ]] || die "could not hash $asset"
  if [[ -n "$API_JSON" ]] && command -v python3 >/dev/null 2>&1; then
    published="$(ASSET="$asset" python3 -c '
import json, os, sys
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)
for a in data.get("assets", []):
    if a.get("name") == os.environ["ASSET"]:
        print((a.get("digest") or "").removeprefix("sha256:"))
' <<<"$API_JSON")"
    if [[ -n "$published" && "$published" != "$sum" ]]; then
      die "$asset: downloaded SHA-256 $sum does not match the digest published by GitHub ($published)"
    fi
    [[ -n "$published" ]] && echo "[update-cli-pins]   matches the digest published by GitHub" >&2
  fi
  printf '%s  %s\n' "$sum" "$asset" >> "$OUT"
done

cp "$OUT" "$PIN_A"
cp "$OUT" "$PIN_B"
chmod 644 "$PIN_A" "$PIN_B"
echo "[update-cli-pins] wrote $VERSION digests to:"
echo "  ${PIN_A#"$ROOT"/}"
echo "  ${PIN_B#"$ROOT"/}"
