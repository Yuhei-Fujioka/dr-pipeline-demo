#!/usr/bin/env bash
# Starts Claude in a git worktree of its own, creating the worktree if needed, and removes the
# worktree afterwards if its work has been merged. Run it inside the container:
#
#   bash scripts/worktree.sh <name> [claude arguments, e.g. --continue]
#
# `claude -w` is not used because it starts at the root of the worktree, where the permission rules
# and hooks of dr_pipeline/.claude/ are not loaded (docs/worktrees.md).
set -euo pipefail

name=${1:-}
if ! [[ "$name" =~ ^[a-z0-9][a-z0-9-]*$ ]]; then
  echo "usage: $0 <name: a-z, 0-9 and -> [claude arguments]" >&2
  exit 2
fi
shift
cd "$(dirname "$0")/.."
project=$(git rev-parse --show-prefix)
cd "$(git rev-parse --show-toplevel)"
if [ ! -d .git ]; then
  echo "Run this in the main checkout, not in a worktree." >&2
  exit 1
fi
if ! git rev-parse --verify --quiet HEAD >/dev/null; then
  echo "There is no commit yet. A worktree needs at least one commit to start from." >&2
  exit 1
fi

# Pull requests are merged on GitHub, so bring the merged main here (it is public: no sign-in).
update_main() {
  [ "$(git branch --show-current)" = main ] || return 0
  git fetch --quiet origin main && git merge --quiet --ff-only origin/main ||
    echo "main here could not be updated from GitHub; continuing with what is here." >&2
}

branch=worktree-$name
dir=$PWD/.claude/worktrees/$name
if [ ! -e "$dir" ]; then
  update_main
  git worktree add -b "$branch" "$dir"
  # Ignored files that the work needs, as Claude Code copies them for its own worktrees.
  git ls-files --others --ignored --exclude-from=.worktreeinclude -z |
    while IFS= read -r -d '' file; do
      git check-ignore --quiet "$file" || continue
      mkdir -p "$dir/$(dirname "$file")"
      cp "$file" "$dir/$file"
    done
fi

(cd "$dir/$project" && claude "$@") || echo "claude exited with an error" >&2

# Remove the worktree only when nothing in it can be lost.
[ -e "$dir" ] || exit 0
update_main
again="Continue with: bash scripts/worktree.sh $name --continue"
if [ -n "$(git -C "$dir" status --porcelain)" ]; then
  echo "Kept $dir: it has uncommitted changes. $again"
elif [ "$(git -C "$dir" branch --show-current)" != "$branch" ]; then
  echo "Kept $dir: another branch is checked out. $again"
elif ! git merge-base --is-ancestor "$branch" HEAD; then
  echo "Kept $dir: $branch is not merged yet. $again"
elif [ -n "$(find "$dir/$project"{data/processed,reports} -type f 2>/dev/null |
  git -C "$dir" check-ignore --stdin 2>/dev/null | head -n 1)" ]; then
  echo "Kept $dir: it has generated data that git ignores. $again"
else
  git worktree remove "$dir"
  git branch -d "$branch"
fi
