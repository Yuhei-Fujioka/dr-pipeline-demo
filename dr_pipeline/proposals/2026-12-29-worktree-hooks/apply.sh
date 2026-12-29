#!/usr/bin/env bash
# Run by a human after reviewing settings.json next to this file (Claude may not change the
# permission rules file):  bash proposals/2026-12-29-worktree-hooks/apply.sh
# Registers on-stop.sh for the end of subagents too, and commits that one change.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here/../.."
if [ "$(jq -S 'del(.hooks.SubagentStop)' "$here/settings.json")" != "$(jq -S 'del(.hooks.SubagentStop)' .claude/settings.json)" ]; then
  echo ".claude/settings.json has changed since this proposal was made; nothing was applied." >&2
  exit 1
fi
cp "$here/settings.json" .claude/settings.json
git commit -q -m "Check a subagent's worktree when it finishes" -- .claude/settings.json
echo "Applied and committed. Start a new session (or open /hooks) to load it."
