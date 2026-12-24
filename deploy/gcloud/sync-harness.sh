#!/usr/bin/env bash
# Automatic Git-to-Live Sync for ArcNave (Harness + UI)
# Triggered by arcnave-sync.timer (every 2 min) or manually after git push.
#
# Reflection behavior:
#   - harness/skills/*  -> synced into ~/.config/opencode/skills/ (hot-reloaded automatically by v2.6.5+)
#   - harness/config/* or harness/plugins/* -> re-installed + arcnave-server restarted
#   - ui/packages/desktop/* -> Web UI rebuilt atomically into /var/www/arcnave
set -euo pipefail

[[ -f /etc/arcnave/arcnave.env ]] && set -a && source /etc/arcnave/arcnave.env && set +a

REPO_DIR="${ARCNAAVE_REPO_DIR:-/opt/arcnave/repo}"
BRANCH="${ARCNAAVE_BRANCH:-main}"
LOCK_FILE="/tmp/arcnave-sync.lock"

exec 9>"$LOCK_FILE"
flock -n 9 || { echo "[arcnave-sync] Another sync is already running; skipping."; exit 0; }

cd "$REPO_DIR"
OLD_REV="$(git rev-parse HEAD)"
git fetch origin "$BRANCH" --quiet
NEW_REV="$(git rev-parse "origin/$BRANCH")"

if [[ "$OLD_REV" == "$NEW_REV" ]]; then
  exit 0
fi

echo "[arcnave-sync] Updating $OLD_REV -> $NEW_REV"
CHANGED_FILES="$(git diff --name-only "$OLD_REV" "$NEW_REV")"
git reset --hard "origin/$BRANCH" --quiet

NEED_SERVER_RESTART=0
NEED_UI_REBUILD=0
NEED_SKILLS_SYNC=0

while IFS= read -r f; do
  [[ -z "$f" ]] && continue
  case "$f" in
    harness/config/*|harness/plugins/*|harness/sandbox/*|harness/db/*)
      NEED_SERVER_RESTART=1
      NEED_SKILLS_SYNC=1
      ;;
    harness/skills/*)
      NEED_SKILLS_SYNC=1
      ;;
    ui/packages/desktop/*)
      NEED_UI_REBUILD=1
      ;;
  esac
done <<< "$CHANGED_FILES"

if [[ "$NEED_SERVER_RESTART" -eq 1 ]]; then
  echo "[arcnave-sync] Config/plugins changed -> reinstalling ArcNave harness and restarting server..."
  bash "$REPO_DIR/harness/sandbox/install.sh" --muse15 --skip-opencode
  sudo systemctl restart arcnave-server.service
elif [[ "$NEED_SKILLS_SYNC" -eq 1 ]]; then
  echo "[arcnave-sync] Skills changed -> syncing skills (v2.6.5+ auto-watches without restart)..."
  TARGET_SKILLS="${XDG_CONFIG_HOME:-$HOME/.config}/opencode/skills"
  mkdir -p "$TARGET_SKILLS"
  for skill_dir in "$REPO_DIR"/harness/skills/*; do
    name="$(basename "$skill_dir")"
    rm -rf "$TARGET_SKILLS/$name"
    cp -a "$skill_dir" "$TARGET_SKILLS/$name"
  done
  find "$TARGET_SKILLS" -type f -name "*.py" -exec chmod +x {} +
fi

if [[ "$NEED_UI_REBUILD" -eq 1 ]]; then
  echo "[arcnave-sync] UI changed -> rebuilding ArcNave Web UI..."
  bash "$REPO_DIR/deploy/gcloud/build-web.sh"
fi

echo "[arcnave-sync] Done: live deployment now at $NEW_REV"
