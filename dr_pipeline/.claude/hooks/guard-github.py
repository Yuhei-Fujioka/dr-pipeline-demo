"""PreToolUse hook (Bash, which also covers Monitor commands): what Claude may do with `gh`.

`gh` is signed in as the human, so it could reach every repository and every setting of that
account. This hook lets Claude use it for the daily work on one repository only: the `origin` of
this project. Listed commands pass (pull requests, CI results, issues, reading the repository);
everything else is refused, in particular:

- any other repository (--repo, GH_REPO, an address, a path of `gh api`);
- merging and approving a pull request, which the human does on GitHub;
- changing settings, rules, secrets or keys, and every `gh api` call that is not a read;
- showing or reading the sign-in token.

The command line is split the way the shell does it, so a commit message that mentions `gh` is
not a call, while one inside `bash -c`, `$(...)` or after `xargs` is.

Limits: this catches mistakes and careless commands, not a program written to get around it (a
Python script that starts `gh`, a command name held in a variable). What must never happen to
`main` is refused by GitHub itself (.github/rulesets/main.json).
"""

import json
import os
import re
import subprocess
import sys

ALLOWED = {
    "pr": {"checks", "close", "comment", "create", "diff", "edit", "list", "ready", "reopen"}
    | {"status", "update-branch", "view"},
    "run": {"cancel", "download", "list", "rerun", "view", "watch"},
    "workflow": {"list", "view"},
    "issue": {"close", "comment", "create", "edit", "list", "reopen", "status", "view"},
    "label": {"list"},
    "repo": {"view"},
    "ruleset": {"check", "list", "view"},
    "auth": {"status"},
}
SHELLS = {"bash", "dash", "sh", "zsh"}
# Programs that run the command given in their arguments.
WRAPPERS = {"command", "env", "exec", "find", "nice", "nohup", "stdbuf", "sudo", "time"}
WRAPPERS |= {"timeout", "watch", "xargs"}
KEYWORDS = {"!", "{", "}", "do", "elif", "else", "if", "then", "until", "while"}
GH_VARIABLES = {"GH_CONFIG_DIR", "GH_HOST", "GH_REPO", "GH_TOKEN", "GITHUB_TOKEN"}
ASSIGNMENT = re.compile(r"([A-Za-z_]\w*)=(.*)", re.DOTALL)
ADDRESS = re.compile(r"(?:https?://)?(?:www\.)?github\.com/([^/\s]+/[^/\s?#]+)\S*", re.IGNORECASE)
API_VALUE_FLAGS = {"-H", "--header", "-q", "--jq", "-t", "--template", "--cache", "-p", "--preview"}
API_FIELD_FLAGS = {"-f", "-F", "--raw-field", "--field", "--input"}
HERE_DOCUMENT = re.compile(r"<<(-?)[ \t]*(\\?)(['\"]?)([^\s'\";&|<>()]+)\3")
UNKNOWN = "\0"  # stands for a value only the shell knows, such as the output of $(...)


class Command:
    def __init__(self) -> None:
        self.words: list[str] = []
        self.stdin: list[str] = []  # here-documents


def body_end(text: str, i: int, name: str, tabs: bool) -> tuple[str, int]:
    """The here-document that starts after the line break at `i`, and the index where it ends."""
    lines = []
    while i + 1 < len(text):
        end = text.find("\n", i + 1)
        end = len(text) if end < 0 else end
        line = text[i + 1 : end]
        i = end
        if (line.lstrip("\t") if tabs else line) == name:
            break
        lines.append(line)
    return "\n".join(lines), i


def closing(text: str, i: int) -> int:
    """The index of the parenthesis that closes the one before `i`."""
    depth = 1
    documents = []
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 1
        elif c == "'":
            i = text.index("'", i + 1)
        elif c == '"':
            i += 1
            while text[i] != '"':
                if text[i] == "\\":
                    i += 1
                elif text.startswith("$(", i):
                    i = closing(text, i + 2)
                i += 1
        elif text.startswith("<<<", i):
            i += 2
        elif match := HERE_DOCUMENT.match(text, i):
            documents.append((match[4], bool(match[1])))
            i = match.end() - 1
        elif c == "\n" and documents:
            for name, tabs in documents:
                i = body_end(text, i, name, tabs)[1]
            documents = []
            continue
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ValueError("a parenthesis is not closed")


def substitution(text: str, i: int, found: list[Command]) -> int:
    """If a command substitution starts at `i`, adds its commands and returns its last index."""
    if text.startswith("$(", i):
        end = closing(text, i + 2)
        found += split(text[i + 2 : end])
        return end
    if text[i] == "`":
        end = i + 1
        while text[end] != "`":
            end += 2 if text[end] == "\\" else 1
        found += split(text[i + 1 : end].replace("\\`", "`"))
        return end
    return -1


def split(text: str) -> list[Command]:
    """The simple commands of a shell command line, including those in substitutions."""
    found: list[Command] = []
    command = Command()
    word: str | None = None
    target = False  # the next word is the target of a redirection, not an argument
    documents: list[tuple[str, bool, bool, Command]] = []  # here-documents whose text comes next
    i = 0

    def end_word() -> None:
        nonlocal word, target
        if word is not None and not target:
            command.words.append(word)
        if word is not None:
            target = False
        word = None

    def end_command() -> None:
        nonlocal command, target
        end_word()
        target = False
        if command.words:
            found.append(command)
        command = Command()

    while i < len(text):
        c = text[i]
        if c == "\\":
            if text[i + 1 : i + 2] != "\n":
                word = (word or "") + text[i + 1 : i + 2]
            i += 1
        elif c == "'":
            end = text.index("'", i + 1)
            word = (word or "") + text[i + 1 : end]
            i = end
        elif c == '"':
            word = word or ""
            i += 1
            while text[i] != '"':
                end = substitution(text, i, found)
                if end >= 0:
                    word += UNKNOWN
                    i = end
                elif text[i] == "\\" and text[i + 1] in '"\\$`\n':
                    word += text[i + 1].strip("\n")
                    i += 1
                else:
                    word += text[i]
                i += 1
        elif (end := substitution(text, i, found)) >= 0:
            word = (word or "") + UNKNOWN
            i = end
        elif c in "<>" and text[i + 1 : i + 2] == "(":
            end = closing(text, i + 2)
            found += split(text[i + 2 : end])
            word = (word or "") + UNKNOWN
            i = end
        elif text.startswith("<<", i) and not text.startswith("<<<", i):
            end_word()
            match = HERE_DOCUMENT.match(text, i)
            if not match:
                raise ValueError("a here-document has no name")
            quoted = bool(match[2] or match[3])
            documents.append((match[4], bool(match[1]), quoted, command))
            i = match.end() - 1
        elif c in "<>" or text.startswith("&>", i):
            if word is not None and word.isdigit():
                word = None
            end_word()
            i = re.compile(r"&?[<>]+[&|]?").match(text, i).end() - 1
            target = True
        elif c in " \t\r":
            end_word()
        elif c == "#" and word is None:
            end = text.find("\n", i)
            i = len(text) if end < 0 else end - 1
        elif c in "\n;&|()":
            end_command()
            if c == "\n":
                for name, tabs, quoted, reader in documents:
                    body, i = body_end(text, i, name, tabs)
                    reader.stdin.append(body)
                    j = 0
                    while not quoted and j < len(body):
                        if body[j] == "\\":
                            j += 1
                        else:
                            j = max(j, substitution(body, j, found))
                        j += 1
                documents = []
        else:
            word = (word or "") + c
        i += 1
    end_command()
    return found


def wrapped(words: list[str], start: int) -> int:
    """The index of the program that the wrapper at `start` runs."""
    is_find = os.path.basename(words[start]) == "find"
    for i in range(start + 1, len(words)):
        word, before = words[i], words[i - 1]
        if is_find:
            if before in {"-exec", "-execdir", "-ok", "-okdir"}:
                return i
        elif os.path.basename(word) in SHELLS | WRAPPERS | {"gh", "eval"}:
            return i
        elif word[0:1] != "-" and not re.fullmatch(r"[\d.]+\w?|\w+=.*", word, re.DOTALL):
            if before[0:1] != "-":  # otherwise it is probably the value of an option
                return i
    return start


def calls(text: str) -> list[list[str]]:
    """Every simple command that runs, as its words, with wrappers and `bash -c` opened up."""
    result = []
    for command in split(text):
        words = command.words
        while words and words[0] in KEYWORDS:
            words = words[1:]
        start = 0
        while start < len(words) and ASSIGNMENT.fullmatch(words[start]):
            start += 1
        result.append(words)
        if start == len(words):
            continue
        while os.path.basename(words[start]) in WRAPPERS:
            inner = wrapped(words, start)
            if inner == start:
                break
            start = inner
        name, args = os.path.basename(words[start]), words[start + 1 :]
        if start:
            result.append(words[start:])
        if name == "eval":
            result += calls(" ".join(args))
        elif name in SHELLS:
            for option, value in zip(args, args[1:], strict=False):
                if re.fullmatch(r"-[a-z]*c[a-z]*", option):
                    result += calls(value)
                    break
            for body in command.stdin:
                result += calls(body)
    return result


def refusal(text: str, repository: str) -> str | None:
    """Why the command line may not run, or None."""
    try:
        commands = calls(text)
    except (ValueError, IndexError, RecursionError) as error:
        if re.search(r"\bgh\b", text):
            return f"gh を含むコマンドを解析できない（{error}）。短く分けて書き直す。"
        return None

    def other(name: str) -> bool:
        name = re.sub(r"^(https?://)?(www\.)?github\.com/", "", name, flags=re.IGNORECASE)
        return name.removesuffix(".git").lower() != repository.lower()

    for words in commands:
        for word in words:
            if not re.search(r"\s", word) and re.search(r"\.claude/gh(/|$)", word):
                return "gh のサインイン情報が入るフォルダーは使わない。"
            match = ASSIGNMENT.fullmatch(word)
            if match and match[1] in GH_VARIABLES and (match[1] != "GH_REPO" or other(match[2])):
                return f"{match[1]} は変えない（gh の対象は {repository} だけ）。"
        if words and words[0] in {"unset", "env"} and GH_VARIABLES & set(words):
            return f"gh の環境変数は消さない（gh の対象は {repository} だけ）。"
        if words and os.path.basename(words[0]) == "gh":
            reason = refused_call(words[1:], repository, other)
            if reason:
                return reason
    return None


def refused_call(args: list[str], repository: str, other) -> str | None:
    only = f"gh の対象は {repository} だけ。"
    rest = []
    i = 0
    while i < len(args):
        match = re.fullmatch(r"(?:-w*R=?|--repo=)(.+)", args[i], re.DOTALL)
        if args[i] == "--repo" or re.fullmatch(r"-w*R", args[i]):
            i += 1
            if i == len(args) or other(args[i]):
                return only
        elif match:
            if other(match[1]):
                return only
        else:
            rest.append(args[i])
        i += 1
    if not rest or rest[0] in {"--version", "version", "help", "--help"}:
        return None
    if rest[-1] == "--help" and len(rest) <= 3 and not any(a[0:1] == "-" for a in rest[:-1]):
        return None
    if any((match := ADDRESS.fullmatch(arg)) and other(match[1]) for arg in rest):
        return only
    if rest[0] == "api":
        return refused_api(rest[1:], repository)
    group, name = rest[0], rest[1] if len(rest) > 1 else ""
    if (group, name) in {("pr", "merge"), ("pr", "review")}:
        return "マージと承認は人が GitHub の画面で行う。pull request の URL を人に示す。"
    if name not in ALLOWED.get(group, ()):
        return (
            f"`gh {group} {name}` は許可した操作に含まれない。"
            "必要なら、理由と GitHub の画面での手順を人に示す。"
        )
    if group == "auth" and any(re.match(r"--show-token|-[a-z]*t", arg) for arg in rest[2:]):
        return "サインイン情報は表示しない。"
    if (group, name) == ("pr", "close") and any(
        re.match(r"--delete-branch|-[a-z]*d", arg) for arg in rest[2:]
    ):
        return "リモートのブランチは消さない（マージ後に GitHub が自動で消す）。"
    if group == "repo":
        # A name without an owner means the human's own repository of that name.
        valued = {"-b", "--branch", "--json", "-q", "--jq", "-t", "--template"}
        for before, arg in zip(rest[1:], rest[2:], strict=False):
            if arg[0:1] != "-" and before not in valued and other(arg):
                return only
    if group == "ruleset" and any(re.match(r"--org|-[a-z]*o", arg) for arg in rest[2:]):
        return only
    return None


def refused_api(args: list[str], repository: str) -> str | None:
    method, fields, endpoints = None, False, []
    i = 0
    while i < len(args):
        name, _, value = args[i].partition("=")
        if name in {"-X", "--method"}:
            if not value:
                i += 1
                value = args[i] if i < len(args) else ""
            method = value.upper()
        elif re.match(r"-X.", args[i]):
            method = args[i][2:].upper()
        elif re.match(r"-i.", args[i]):
            return "`gh api` の短いオプションは、つなげずに分けて書く。"
        elif name in API_FIELD_FLAGS or re.match(r"-[fF].", args[i]):
            fields = True
            i += args[i] in API_FIELD_FLAGS
        elif args[i] in API_VALUE_FLAGS:
            i += 1
        elif name == "--hostname":
            return "gh api の接続先は変えない。"
        elif not args[i].startswith("-"):
            endpoints.append(args[i])
        i += 1
    if (method or ("POST" if fields else "GET")) != "GET":
        return "`gh api` は読み取り (GET) だけに使う。変更は人が GitHub の画面で行う。"
    path = rf"/?repos/({re.escape(repository)}|\{{owner\}}/\{{repo\}})([/?].*)?"
    for endpoint in endpoints:
        if ".." in endpoint or not re.fullmatch(path, endpoint, re.IGNORECASE | re.DOTALL):
            return f"`gh api` で読むのは repos/{repository}/ の下だけ。"
    return None


def main() -> None:
    text = json.load(sys.stdin).get("tool_input", {}).get("command", "")
    if not re.search(r"\bgh\b|GH_|GITHUB_TOKEN", text):
        return
    url = subprocess.run(
        ["git", "config", "--get", "remote.origin.url"],
        cwd=os.environ.get("CLAUDE_PROJECT_DIR") or None,
        capture_output=True,
        text=True,
    ).stdout.strip()
    match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:)([^/]+/[^/]+?)(?:\.git)?", url)
    reason = refusal(text, match[1] if match else UNKNOWN)
    if reason:
        output = {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": f"{reason} 別の書き方で同じことをしない。",
        }
        print(json.dumps({"hookSpecificOutput": output}, ensure_ascii=False))


if __name__ == "__main__":
    main()
