#!/usr/bin/env bash
# All checks for this repository. Fast, non-mutating, and exits non-zero on any failure.
# Run by the Stop hook (.claude/hooks/on-stop.sh) and by CI (.github/workflows/ci.yml).
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
cd "$(dirname "$0")/.."

# The repository is public: no file that .gitignore keeps out (patient data, the paper) may be
# in git anyway, e.g. through `git add -f`.
kept_out=$(git -C "$(git rev-parse --show-toplevel)" ls-files --cached --ignored --exclude-standard)
if [ -n "$kept_out" ]; then
  printf 'These files are in git although .gitignore keeps them out:\n%s\n' "$kept_out" >&2
  exit 1
fi

uv run --quiet ruff format --check src tests
uv run --quiet ruff check src tests
uv run --quiet pytest
