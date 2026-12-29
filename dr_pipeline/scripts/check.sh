#!/usr/bin/env bash
# All checks for this repository. Fast, non-mutating, and exits non-zero on any failure.
# Run by the Stop hook (.claude/hooks/on-stop.sh) and by CI.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
cd "$(dirname "$0")/.."

uv run --quiet ruff format --check src tests
uv run --quiet ruff check src tests
uv run --quiet pytest
