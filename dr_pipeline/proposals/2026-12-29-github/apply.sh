#!/usr/bin/env bash
# Run by a human in a terminal of the container, not inside Claude (the token must not end up in a
# conversation). From the Mac, in the repository root:
#   devcontainer exec --workspace-folder . bash proposals/2026-12-29-github/apply.sh
# It stores a GitHub token for this repository only, applies settings.json next to this file, and
# pushes main. The token goes to the Docker volume of Claude's settings, never to the repository.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here/../.."
file=${GITHUB_CREDENTIALS:-$HOME/.claude/github-credentials}
keep='del(.permissions, .env, .worktree)'

url=$(git config --get remote.origin.url) || {
  echo "No remote yet. On the Mac: git remote add origin <URL of the GitHub repository>" >&2
  exit 1
}
case "$url" in
  https://github.com/* | git@github.com:*) ;;
  *) echo "origin is not a GitHub URL: $url" >&2; exit 1 ;;
esac
if [ "$(jq -S "$keep" "$here/settings.json")" != "$(jq -S "$keep" .claude/settings.json)" ] ||
  ! git diff --quiet HEAD -- .claude/settings.json ||
  [ -n "$(git log --format=%h "$(git log -1 --format=%h -- "$here")..HEAD" -- .claude/settings.json)" ]; then
  echo ".claude/settings.json has changed since this proposal was made; nothing was applied." >&2
  exit 1
fi

# The same git settings that settings.json gives to Claude.
export GIT_CONFIG_COUNT=2 GIT_TERMINAL_PROMPT=0
export GIT_CONFIG_KEY_0=credential.https://github.com.helper GIT_CONFIG_VALUE_0="store --file=$file"
export GIT_CONFIG_KEY_1=url.https://github.com/.insteadOf GIT_CONFIG_VALUE_1=git@github.com:

read -rsp "GitHub token (not shown): " token; echo
[ -n "$token" ] || { echo "No token given." >&2; exit 1; }
(umask 077 && printf 'https://x-access-token:%s@github.com\n' "$token" >"$file")
if ! git fetch -q origin; then
  rm -f "$file"
  echo "Could not reach $url with this token; nothing was applied." >&2
  exit 1
fi
if git rev-parse -q --verify origin/main >/dev/null && ! git merge-base --is-ancestor origin/main HEAD; then
  rm -f "$file"
  echo "The GitHub repository already has commits that are not here (e.g. a README made on GitHub)." >&2
  echo "Nothing was applied. Ask Claude to bring them in, then run this again." >&2
  exit 1
fi
if [ "$(git branch --show-current)" != main ]; then
  rm -f "$file"
  echo "main is not checked out; nothing was applied." >&2
  exit 1
fi
cp "$here/settings.json" .claude/settings.json
git commit -q -m "Let Claude push without a prompt" -- .claude/settings.json
git push origin main
echo "Done. Start a new Claude session to load the settings."
