#!/usr/bin/env bash
# PostToolUse hook: format and lint Python files right after Claude edits them.
# Lint errors that ruff cannot fix are sent to stderr with exit 2 so Claude sees and fixes them.
set -u
export PATH="$HOME/.local/bin:$PATH"

file=$(jq -r '.tool_input.file_path // empty')
case "$file" in
  *.py) ;;
  *) exit 0 ;;
esac
[ -f "$file" ] || exit 0

cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
uv run --quiet ruff format "$file" >/dev/null 2>&1
if ! out=$(uv run --quiet ruff check --fix "$file" 2>&1); then
  echo "$out" >&2
  exit 2
fi
