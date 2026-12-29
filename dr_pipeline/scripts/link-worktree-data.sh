#!/usr/bin/env bash
# Run once inside a git worktree that needs to build a dataset (tests do not need it).
# Links the inputs (data/raw, data/interim) to the main checkout. data/processed is not linked,
# so that builds in different worktrees do not overwrite each other.
set -euo pipefail
cd "$(dirname "$0")/.."

# This project is a folder of the repository, so add its place below the repository root.
main=$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/$(git rev-parse --show-prefix)
main=${main%/}
if [ "$main" = "$PWD" ]; then
  echo "This is the main checkout; nothing to link."
  exit 0
fi
mkdir -p data
for dir in raw interim; do
  if [ -e "data/$dir" ] || [ -L "data/$dir" ]; then
    echo "data/$dir already exists"
  elif [ -d "$main/data/$dir" ]; then
    ln -s "$main/data/$dir" "data/$dir"
    echo "data/$dir -> $main/data/$dir"
  else
    echo "data/$dir does not exist in the main checkout" >&2
  fi
done
