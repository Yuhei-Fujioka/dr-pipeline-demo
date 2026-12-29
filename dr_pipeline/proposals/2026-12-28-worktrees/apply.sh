#!/usr/bin/env bash
# Run by a human on the Mac after reviewing this folder:
#   bash dr_pipeline/proposals/2026-12-28-worktrees/apply.sh
# Claude cannot run this: it writes the permission rules and the container definition.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
project=$(cd "$here/../.." && pwd)
root=$(cd "$project/.." && pwd)
if [ ! -w "$root/.git/config" ] || [ ! -w "$root/.devcontainer/devcontainer.json" ]; then
  echo "Run this on the Mac, not in the container." >&2
  exit 1
fi
# Inside the container .git/config is read-only and the Mac's global settings are not visible.
for key in user.name user.email; do
  git -C "$root" config --get "$key" >/dev/null || {
    echo "Set it first: git config --global $key <value>" >&2
    exit 1
  }
done
for key in user.name user.email; do
  git -C "$root" config --local "$key" "$(git -C "$root" config --get "$key")"
done
cp "$project/.claude/settings.json" "$here/settings.json.before"
cp "$root/.devcontainer/devcontainer.json" "$here/devcontainer.json.before"
cp "$here/settings.json" "$project/.claude/settings.json"
cp "$here/devcontainer.json" "$root/.devcontainer/devcontainer.json"
echo "Applied. The previous versions are *.before in $here"
echo "Next: devcontainer up --workspace-folder '$root' --remove-existing-container"
