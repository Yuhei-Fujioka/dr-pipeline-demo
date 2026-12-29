"""What .claude/hooks/guard-github.py lets Claude do with the human's GitHub sign-in."""

import importlib.util
from pathlib import Path

import pytest

HOOK = Path(__file__).parents[1] / ".claude/hooks/guard-github.py"
spec = importlib.util.spec_from_file_location("guard_github", HOOK)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

REPOSITORY = "someone/project"


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --base main --head worktree-a --title 'x' --body 'see https://github.com/o/r'",
        "cd dr_pipeline && gh pr checks 3 --watch 2>&1 | tail -5",
        "gh run view 12 --log-failed",
        "gh pr view 3 -R someone/project --json state",
        "gh pr view https://github.com/Someone/Project/pull/3",
        "gh api repos/{owner}/{repo}/pulls/3/comments --jq '.[].body'",
        "gh api -X GET repos/someone/project/actions/runs -f branch=main",
        "gh auth status",
        "gh pr merge --help",
        "GH_REPO=someone/project gh pr list",
        # Text that mentions gh is not a call.
        "git commit -m 'Explain `gh pr merge` and gh secret set'",
        'git commit -m "Never run gh pr merge (the human does)"',
        "cat > notes.md <<'EOF'\nIt's `gh pr merge`; $(gh secret list)\nEOF\ngh pr list",
        "grep -rn 'gh auth token' docs # gh pr merge",
        "echo 'unbalanced",
        "git push origin worktree-gh",
        "gh pr create --title x --body \"$(cat <<'EOF'\nIt's :) (see `gh pr merge`)\nEOF\n)\"",
        "git commit -m \"$(cat <<'EOF'\nDon't call gh here\n\nBy: x\nEOF\n)\" && git log",
        "gh pr create --title x --body-file - <<'EOF'\nIt's gh secret set\nEOF",
        "gh repo view --json name -q .name",
        "timeout 10 grep -rn gh docs",
        "find / -name gh -type f",
    ],
)
def test_daily_work_passes(command):
    assert guard.refusal(command, REPOSITORY) is None


@pytest.mark.parametrize(
    "command",
    [
        # Other repositories.
        "gh pr list -R other/repo",
        "gh pr list --repo=other/repo",
        "gh -R other/repo pr list",
        "gh issue create --repo https://github.com/other/repo --title x --body y",
        "gh pr view https://github.com/other/repo/pull/1",
        "gh repo view other/repo",
        "gh api repos/other/repo/contents/x",
        "gh api repos/someone/project/../../other/repo",
        "gh api repos/someone/project-two",
        "gh api user/repos",
        "gh api graphql -f query='{viewer{login}}'",
        "GH_REPO=other/repo gh pr list",
        "export GH_REPO=other/repo; gh pr list",
        "unset GH_REPO && gh pr list",
        "env -u GH_REPO gh pr list",
        "gh repo view other-private",
        "gh repo view --json name other-private",
        "gh ruleset list --org other",
        "gh search code password",
        "gh repo list",
        # The human's decisions and settings.
        "gh pr merge 3 --merge",
        "gh pr merge 3 --auto --body --help",
        "gh pr review 3 --approve",
        "gh api -X PUT repos/someone/project/pulls/3/merge",
        "gh api --method=DELETE repos/someone/project/rulesets/1",
        "gh api repos/someone/project/rulesets --input main.json",
        "gh api repos/someone/project/issues -ftitle=x",
        "gh api -iXDELETE repos/someone/project/rulesets/1",
        "gh api -XDELETE repos/someone/project/rulesets/1",
        "gh repo edit --visibility private",
        "gh workflow disable CI",
        "gh secret set X",
        "gh ssh-key add key.pub",
        "gh alias set m 'pr merge'",
        "gh pr close 3 -d",
        # The sign-in token.
        "gh auth token",
        "gh auth status --show-token",
        "gh auth status -t",
        "cat /home/vscode/.claude/gh/hosts.yml",
        "GH_CONFIG_DIR=/tmp gh auth login",
        # Calls inside other commands.
        "/home/vscode/.local/bin/gh pr merge 3",
        "bash -c 'gh pr merge 3'",
        'bash -lc "cd x; gh pr merge 3"',
        "bash <<'EOF'\ngh pr merge 3\nEOF",
        "cat <<EOF\n$(gh auth token)\nEOF",
        'curl -H "Authorization: token $(gh auth token)" https://api.github.com/user',
        "echo `gh auth token`",
        "diff <(gh auth token) x",
        "echo 3 | xargs -I{} gh pr merge {}",
        "timeout 60 gh pr merge 3",
        "timeout -s KILL 5m env X=1 gh pr merge 3",
        "find . -name x -exec gh pr merge 3 ;",
        "gh pr create --title x --body \"$(cat <<'EOF'\nIt's\nEOF\n)\" && gh pr merge 3",
        'echo "$(cat <<EOF\n$(gh auth token)\nEOF\n)"',
        "if true; then gh pr merge 3; fi",
        "X=1 gh pr merge 3 >/dev/null 2>&1 &",
        "eval 'gh pr merge 3'",
        "gh pr merge 3 'unbalanced",
        "gh \\\n  pr merge 3",
    ],
)
def test_everything_else_is_refused(command):
    assert guard.refusal(command, REPOSITORY)


def test_without_a_known_repository_only_help_passes():
    assert guard.refusal("gh pr list --repo someone/project", guard.UNKNOWN)
    assert guard.refusal("gh --version", guard.UNKNOWN) is None
