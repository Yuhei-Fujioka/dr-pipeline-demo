#!/usr/bin/env bash
# Stop and SubagentStop hook: do not let Claude finish while scripts/check.sh fails.
#
# It checks the checkout Claude is working in. CLAUDE_PROJECT_DIR stays at the folder where Claude
# Code was started when a session moves to a worktree and when a subagent works in one of its own,
# so the folder comes from the hook input's cwd. A subagent that shares the main session's folder
# is not checked: the main session's own stop covers it.
#
# Exit 2 sends the failure back to Claude (stderr is what Claude sees). Claude Code ends the turn
# anyway after CLAUDE_CODE_STOP_HOOK_BLOCK_CAP consecutive blocks (3, set in .claude/settings.json).
# The count resets whenever Claude calls a tool, so a failure Claude is actively fixing keeps
# being checked, while one it cannot fix (e.g. a protected file that needs a human) ends after
# a few short replies.
#
# While background tasks are running (e.g. a long data rebuild), a failure may only reflect the
# unfinished state, so the hook reports it without blocking (exit 1 is a non-blocking error); it
# is checked again at the next stop. A subagent has no next stop, and the list of tasks it gets
# includes itself and the subagents in other worktrees, so for a subagent a failure always blocks.
set -u
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
input=$(cat)
cwd=$(printf '%s' "$input" | jq -r '.cwd // empty' 2>/dev/null)
event=$(printf '%s' "$input" | jq -r '.hook_event_name // empty' 2>/dev/null)
started=$PWD
top=$(git -C "${cwd:-.}" rev-parse --show-toplevel 2>/dev/null)
common=$(git -C "${cwd:-.}" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)
if [ -n "$top" ] && [ "$common" = "$(git rev-parse --path-format=absolute --git-common-dir)" ]; then
  cd "$top/$(git rev-parse --show-prefix)" || exit 0
fi
[ "$event" = "SubagentStop" ] && [ "$PWD" = "$started" ] && exit 0
running=$(printf '%s' "$input" | jq -r '(.background_tasks // []) | length' 2>/dev/null || echo 0)
[ "$event" = "SubagentStop" ] && running=0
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
  echo "scripts/check.sh failed in $PWD. Fix the failures before finishing:"
  echo "$output" | tail -40
  if [ "$active" = "true" ]; then
    echo
    echo "If this cannot be fixed without a human (e.g. it is in a protected file), say so in one"
    echo "short reply and do not retry; the hook stops blocking after a few such replies."
  fi
} >&2
exit 2
