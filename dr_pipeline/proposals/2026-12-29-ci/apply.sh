#!/usr/bin/env bash
# Run by a human in a terminal of their own, not in the Claude conversation (a one-time code is
# shown). From the Mac, in the repository root:
#   devcontainer exec --workspace-folder . bash proposals/2026-12-29-ci/apply.sh
#
# 1. signs `gh` in as the human (kept in the Docker volume, not in the repository);
# 2. puts the CI workflow, the hook, its tests, check.sh and settings.json in place, checks,
#    commits and pushes them to main;
# 3. turns on the rules for main on GitHub (.github/rulesets/main.json) and the automatic removal
#    of merged branches.
# It can be run again if it stops halfway.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here/../.."
export PATH="$HOME/.local/bin:$PATH"
top=$(git rev-parse --show-toplevel)
stop() { printf '%s\n' "$@" >&2; exit 1; }

# What Claude's commands will run with: the address for commits, the deploy key, gh's folder.
while IFS= read -r -d '' pair; do export "${pair?}"; done \
  < <(jq -j '.env | to_entries[] | "\(.key)=\(.value)\u0000"' "$here/settings.json")
repo=$GH_REPO

# source (next to this file) and place in the repository
files=(
  "settings.json dr_pipeline/.claude/settings.json"
  "check.sh dr_pipeline/scripts/check.sh"
  "hooks/guard-github.py dr_pipeline/.claude/hooks/guard-github.py"
  "tests/test_guard_github.py dr_pipeline/tests/test_guard_github.py"
  "github/workflows/ci.yml .github/workflows/ci.yml"
  "github/rulesets/main.json .github/rulesets/main.json"
)
targets=()
for file in "${files[@]}"; do targets+=("${file#* }"); done

[ "$(git branch --show-current)" = main ] || stop "main is not checked out. Nothing was applied."
applied=true
for file in "${files[@]}"; do
  cmp -s "$here/${file% *}" "$top/${file#* }" || applied=false
done
if ! $applied; then
  made=$(git log -1 --format=%h -- "$here")
  if [ -z "$made" ] || [ -n "$(git -C "$top" status --porcelain --untracked-files=no)" ]; then
    stop "There are uncommitted changes. Ask Claude to commit them first. Nothing was applied."
  fi
  if [ -n "$(git -C "$top" status --porcelain -- "${targets[@]}")" ] ||
    [ -n "$(git -C "$top" log --format=%h "$made..HEAD" -- "${targets[@]}")" ]; then
    stop "A file to be replaced has changed since this proposal was made. Nothing was applied."
  fi
fi

echo "== 1/3 Sign in to GitHub"
if ! gh auth status >/dev/null 2>&1; then
  mkdir -p -m 700 "$GH_CONFIG_DIR"
  echo "Open https://github.com/login/device on the Mac and enter the code shown below."
  env -u GH_PROMPT_DISABLED GH_BROWSER=true \
    gh auth login --hostname github.com --git-protocol ssh --skip-ssh-key --web
fi
[ "$(gh api "repos/$repo" --jq .permissions.admin)" = true ] ||
  stop "The account signed in cannot administer $repo. Sign out with:" \
    "GH_CONFIG_DIR=$GH_CONFIG_DIR gh auth logout"

echo "== 2/3 Files"
if ! $applied; then
  for file in "${files[@]}"; do
    mkdir -p "$(dirname "$top/${file#* }")"
    cp "$here/${file% *}" "$top/${file#* }"
  done
fi
if ! bash scripts/check.sh; then
  for target in "${targets[@]}"; do # put back what was there, so that this can be run again
    if git -C "$top" cat-file -e "HEAD:$target" 2>/dev/null; then
      git -C "$top" show "HEAD:$target" >"$top/$target"
    else
      rm -f "$top/$target"
    fi
  done
  stop "The checks failed, so the files were put back. Show this to Claude."
fi
git -C "$top" add -- "${targets[@]}"
if ! git -C "$top" diff --cached --quiet -- "${targets[@]}"; then
  git -C "$top" commit -q -m "Add CI and limit what Claude may do with gh" -- "${targets[@]}"
fi
if [ "$(git ls-remote origin refs/heads/main | cut -f1)" != "$(git rev-parse HEAD)" ]; then
  git push -q origin main
fi

echo "== 3/3 Rules for main"
if [ -z "$(gh api "repos/$repo/rulesets" --jq '.[] | select(.name == "main") | .id')" ]; then
  gh api -X POST "repos/$repo/rulesets" --input "$top/.github/rulesets/main.json" --silent ||
    stop "GitHub did not accept the rules. Import .github/rulesets/main.json by hand:" \
      "https://github.com/$repo/settings/rules > New ruleset > Import a ruleset"
fi
gh api -X PATCH "repos/$repo" -F delete_branch_on_merge=true --silent

cat <<MSG

Done. One thing to look at, because GitHub writes an address into the commit made by "Merge":
  https://github.com/settings/emails > "Keep my email addresses private" must be on.
Then start Claude again to load the settings:
  devcontainer exec --workspace-folder . claude --continue
MSG
