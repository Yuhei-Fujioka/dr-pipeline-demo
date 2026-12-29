#!/usr/bin/env bash
# Stop hook: do not let Claude finish while scripts/check.sh fails.
#
# Exit 2 sends the failure back to Claude (stderr is what Claude sees). Claude Code ends the turn
# anyway after CLAUDE_CODE_STOP_HOOK_BLOCK_CAP consecutive blocks (3, set in .claude/settings.json).
# The count resets whenever Claude calls a tool, so a failure Claude is actively fixing keeps
# being checked, while one it cannot fix (e.g. a protected file that needs a human) ends after
# a few short replies.
#
# While background tasks are running (e.g. a long data rebuild), a failure may only reflect the
# unfinished state, so the hook reports it without blocking (exit 1 is a non-blocking error); it
# is checked again at the next stop.
set -u
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
input=$(cat)
running=$(printf '%s' "$input" | jq -r '(.background_tasks // []) | length' 2>/dev/null || echo 0)
active=$(printf '%s' "$input" | jq -r '.stop_hook_active // false' 2>/dev/null || echo false)

if output=$(bash scripts/check.sh 2>&1); then
  exit 0
fi

if [ "$running" != "0" ]; then
  {
    echo "scripts/check.sh fails, but $running background task(s) are still running, so this"
    echo "does not block. It is checked again at the next stop."
    echo "$output" | tail -15
  } >&2
  exit 1
fi

{
  echo "scripts/check.sh failed. Fix the failures before finishing:"
  echo "$output" | tail -40
  if [ "$active" = "true" ]; then
    echo
    echo "If this cannot be fixed without a human (e.g. it is in a protected file), say so in one"
    echo "short reply and do not retry; the hook stops blocking after a few such replies."
  fi
} >&2
exit 2
