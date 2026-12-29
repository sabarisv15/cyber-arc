#!/usr/bin/env bash
# ==============================================================================
# Keep ui/ byte-identical between the ArcNave and Cyber-Arc repositories.
#
# Both products ship the same desktop UI source. Product identity (app ID, display name,
# data folder) is injected at build time through ARCNAVE_PRODUCT_ID / ARCNAVE_APP_NAME, so
# ui/ never needs a product-specific edit. This script proves and restores that.
#
#   scripts/sync-ui.sh --hash            print the fingerprint of this repo's ui/ tree
#   scripts/sync-ui.sh --verify          ui/ must match deploy/ui-tree.sha256 (used by the verifier)
#   scripts/sync-ui.sh --record          rewrite deploy/ui-tree.sha256 after an intended ui/ change
#   scripts/sync-ui.sh --check [PEER]    ui/ here and in the PEER checkout must be identical
#   scripts/sync-ui.sh --from PEER       replace this repo's ui/ with PEER's ui/, then --record
#
# PEER defaults to $ARCNAVE_UI_PEER, else the sibling checkout (../cyber-arc or ../arcnave).
# The fingerprint is the SHA-256 of "<git blob id>  <path>" for every tracked or new
# (not ignored) file under ui/, so it does not depend on line-ending conversion or on
# build output such as target/. deploy/ui-tree.sha256 must be equal in both repositories.
# ==============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RECORD="$ROOT/deploy/ui-tree.sha256"

die() { echo "[sync-ui] ERROR: $*" >&2; exit 1; }

sha256_stdin() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum | awk '{ print $1 }'
  else shasum -a 256 | awk '{ print $1 }'; fi
}

# tree_hash REPO -> fingerprint of REPO/ui
tree_hash() {
  local repo="$1"
  git -C "$repo" rev-parse --is-inside-work-tree >/dev/null 2>&1 || die "$repo is not a git checkout"
  [[ -d "$repo/ui" ]] || die "$repo has no ui/ directory"
  (
    cd "$repo"
    export LC_ALL=C
    # Tracked + new files, minus files deleted from the working tree.
    git ls-files -co --exclude-standard -- ui | sort -u | while IFS= read -r path; do
      [[ -f "$path" || -L "$path" ]] && printf '%s\n' "$path"
    done > "${TMPDIR:-/tmp}/sync-ui.$$.paths"
    git hash-object --stdin-paths < "${TMPDIR:-/tmp}/sync-ui.$$.paths" | paste -d ' ' - "${TMPDIR:-/tmp}/sync-ui.$$.paths"
    rm -f "${TMPDIR:-/tmp}/sync-ui.$$.paths"
  ) | sha256_stdin
}

peer_dir() {
  local peer="${1:-${ARCNAVE_UI_PEER:-}}"
  if [[ -z "$peer" ]]; then
    for candidate in "$ROOT/../cyber-arc" "$ROOT/../arcnave"; do
      if [[ -d "$candidate/ui" && "$(cd "$candidate" && pwd)" != "$ROOT" ]]; then peer="$candidate"; break; fi
    done
  fi
  [[ -n "$peer" && -d "$peer/ui" ]] || die "peer checkout not found (pass its path or set ARCNAVE_UI_PEER)"
  (cd "$peer" && pwd)
}

recorded() {
  [[ -f "$RECORD" ]] || die "missing deploy/ui-tree.sha256 (run scripts/sync-ui.sh --record)"
  awk '$1 ~ /^[0-9a-f]{64}$/ { print $1; exit }' "$RECORD"
}

write_record() {
  local hash="$1"
  cat > "$RECORD" <<RECORD_EOF
# Fingerprint of the ui/ tree (scripts/sync-ui.sh --hash). ArcNave and Cyber-Arc ship the same
# UI source: this file must be identical in both repositories. After an intended change to
# ui/, run scripts/sync-ui.sh --record here and scripts/sync-ui.sh --from <this repo> in the other.
$hash  ui/
RECORD_EOF
}

case "${1:---verify}" in
  --hash)
    tree_hash "$ROOT"
    ;;
  --verify)
    want="$(recorded)"; have="$(tree_hash "$ROOT")"
    [[ "$want" == "$have" ]] || die "ui/ ($have) does not match deploy/ui-tree.sha256 ($want). If the change is intended, run scripts/sync-ui.sh --record and sync the other product with scripts/sync-ui.sh --from."
    echo "[sync-ui] OK: ui/ matches deploy/ui-tree.sha256 ($have)"
    ;;
  --record)
    hash="$(tree_hash "$ROOT")"
    write_record "$hash"
    echo "[sync-ui] recorded $hash in deploy/ui-tree.sha256"
    ;;
  --check)
    peer="$(peer_dir "${2:-}")"
    mine="$(tree_hash "$ROOT")"; theirs="$(tree_hash "$peer")"
    if [[ "$mine" != "$theirs" ]]; then
      echo "[sync-ui] ui/ differs between $ROOT and $peer:" >&2
      diff -rq --exclude=target "$ROOT/ui" "$peer/ui" 2>/dev/null | head -n 40 >&2 || true
      exit 1
    fi
    echo "[sync-ui] OK: ui/ is identical in $ROOT and $peer ($mine)"
    ;;
  --from)
    [[ -n "${2:-}" ]] || die "--from needs the path of the checkout to copy ui/ from"
    peer="$(peer_dir "$2")"
    [[ "$peer" != "$ROOT" ]] || die "source and destination are the same checkout"
    # Remove our tracked/new ui files (build output such as target/ is left alone), then copy theirs.
    (cd "$ROOT" && git ls-files -co --exclude-standard -z -- ui | xargs -0 rm -f --)
    (cd "$peer" && git ls-files -co --exclude-standard -z -- ui | tar --null -T - -cf -) | tar -xf - -C "$ROOT"
    find "$ROOT/ui" -depth -type d -empty -not -path '*/target/*' -delete 2>/dev/null || true
    mine="$(tree_hash "$ROOT")"; theirs="$(tree_hash "$peer")"
    [[ "$mine" == "$theirs" ]] || die "copy finished but the trees still differ ($mine vs $theirs)"
    write_record "$mine"
    echo "[sync-ui] ui/ now matches $peer ($mine); deploy/ui-tree.sha256 updated. Review with: git status --short ui"
    ;;
  *)
    sed -n '2,20p' "${BASH_SOURCE[0]}" >&2
    exit 2
    ;;
esac
