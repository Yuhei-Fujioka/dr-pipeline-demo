#!/usr/bin/env bash
# Run by a human in a terminal. From the Mac, in the repository root:
#   devcontainer exec --workspace-folder . bash proposals/2026-12-29-github/apply.sh
# It makes an SSH key that GitHub accepts for this repository only (a deploy key), waits until the
# human has registered its public half on GitHub, applies settings.json next to this file, and
# pushes main. The private half stays in the Docker volume of Claude's settings.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here/../.."
keys=${GITHUB_DEPLOY_DIR:-$HOME/.claude/github-deploy}
stop() { printf '%s\n' "$@" "Nothing was applied." >&2; exit 1; }

url=$(git config --get remote.origin.url) ||
  stop "No remote yet. On the Mac: git remote add origin <URL of the GitHub repository>"
[[ "$url" =~ ^(https://github\.com/|git@github\.com:)([^/]+/[^/]+)$ ]] ||
  stop "origin is not a GitHub repository URL: $url"
repo=${BASH_REMATCH[2]%.git}
[ "$(git branch --show-current)" = main ] || stop "main is not checked out."
if ! git diff --quiet HEAD -- .claude/settings.json ||
  [ -n "$(git log --format=%h "$(git log -1 --format=%h -- "$here")..HEAD" -- .claude/settings.json)" ]; then
  stop ".claude/settings.json has changed since this proposal was made."
fi

mkdir -p -m 700 "$keys"
cp "$here/known_hosts" "$keys/known_hosts" # published at https://api.github.com/meta
[ -f "$keys/key" ] || ssh-keygen -q -t ed25519 -N '' -C "claude-dev-container" -f "$keys/key"
export GIT_SSH_COMMAND="ssh -i $keys/key -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=$keys/known_hosts"
cat <<MSG

1. Open https://github.com/$repo/settings/keys/new
2. Title: claude-dev-container
3. Key: paste the next line
$(cat "$keys/key.pub")
4. Turn on "Allow write access" and choose "Add key"

MSG
read -rp "Press Enter when done: " _

git fetch -q "git@github.com:$repo.git" "+refs/heads/*:refs/remotes/origin/*" ||
  stop "GitHub did not accept the key for $repo. Check the steps above and run this again."
if git rev-parse -q --verify origin/main >/dev/null && ! git merge-base --is-ancestor origin/main HEAD; then
  stop "The GitHub repository already has commits that are not here (e.g. a README made on GitHub)." \
    "Ask Claude to bring them in, then run this again."
fi
git push --dry-run -q "git@github.com:$repo.git" main ||
  stop "The key cannot write. Delete it on GitHub and add it again with \"Allow write access\"."

# With an https URL, git uses SSH for this repository only, and only where Claude runs.
jq --arg https "https://github.com/$repo" --arg ssh "git@github.com:$repo" --arg url "$url" '
  if ($url | startswith("https:")) then .env += {GIT_CONFIG_COUNT: "1",
    GIT_CONFIG_KEY_0: "url.\($ssh).insteadOf", GIT_CONFIG_VALUE_0: $https} else . end' \
  "$here/settings.json" >"$keys/settings.json"
mv "$keys/settings.json" .claude/settings.json
git commit -q -m "Let Claude push without a prompt" -- .claude/settings.json
git push "git@github.com:$repo.git" main
git fetch -q "git@github.com:$repo.git" "+refs/heads/*:refs/remotes/origin/*"
echo "Done. Start a new Claude session to load the settings."
