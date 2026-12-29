#!/usr/bin/env bash
# Run by a human after reviewing this folder:  bash proposals/2026-12-21-guardrails/apply.sh
# Claude cannot run this: it writes .claude/settings.json and .claude/hooks/, which are protected.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
jq empty "$here/settings.json"
cp "$root/.claude/settings.json" "$here/settings.json.before"
cp "$root/.claude/hooks/on-stop.sh" "$here/on-stop.sh.before"
cp "$here/settings.json" "$root/.claude/settings.json"
cp "$here/hooks/on-stop.sh" "$root/.claude/hooks/on-stop.sh"
cp "$here/hooks/guard-protected.py" "$root/.claude/hooks/guard-protected.py"
chmod +x "$root/.claude/hooks/on-stop.sh"
touch "$root/docs/protected-change-requests.jsonl"
echo "Applied. Previous versions saved as settings.json.before and on-stop.sh.before in $here"
echo "Open /hooks (or start a new session) so Claude Code loads the new hooks."
