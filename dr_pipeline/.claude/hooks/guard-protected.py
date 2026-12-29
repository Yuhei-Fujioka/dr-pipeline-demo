"""PreToolUse hook (Edit|Write|MultiEdit): a change to a protected file needs a recorded reason,
and the human who approves it must be able to see, and read, exactly what changes.

The protected paths are also `ask` rules in .claude/settings.json, so a human approves every
change. Before editing one, Claude appends a change request to docs/protected-change-requests.jsonl
and runs this script's preview (from Bash, before the edit):

    python3 .claude/hooks/guard-protected.py --preview <target> <file with the new content>

The preview does steps 1-7 below and prints the proposal (task name, summary, test results and
the detailed report's path). Claude shows that text to the human as the last text of its
response, because what a hook returns is not reliably shown before the permission prompt; after
the human's reply, the edit is the first tool call of the next response. When the edit is then
made, the hook checks that a preview of exactly this content exists (by SHA-256) and that the
proposal was really shown (see shown_before), records that, and asks the human (step 8);
otherwise it refuses the edit.

The preview:

1. refuses the edit unless there is an unused, recent, complete request for that file;
2. computes the diff itself from the file on disk and the tool input, so the diff the human
   sees is the change that will be made, not Claude's description of it;
3. splits the diff by place (Python: top-level function or class; JSON: the nearest "id";
   shell: function) and refuses the edit if a place has no explanation;
4. for the acceptance criteria (docs/acceptance-criteria.json) and the acceptance tests
   (tests/acceptance/), checks that the edit changes one acceptance criterion (AC) only, with
   its child ACs (AC-5.1 is a child of AC-5). A test function belongs to the ACs whose "tests"
   list names it; a new test function must be listed under an AC first. Parts that belong to no
   AC (the criteria file's header, the tests' shared fixtures) are changed in edits of their own;
5. for the acceptance tests, runs the test functions of the edited AC (all acceptance tests for
   shared parts), as they will be after the edit, against the current implementation, in a
   temporary copy with no data in it (see run_tests): the tests make their own dummy data and
   must not read real data. It refuses the edit when a test is
   skipped or does not run, so that the human never approves a test that was never run. A test
   that fails is not refused: whether the implementation or the test is wrong is the human's
   decision, so the result is shown to them;
6. writes HTML documents to docs/protected-changes/: one per AC, or, when child ACs change, one
   per child AC and a summary for the parent. Other protected files get one document with a
   section per place. Unrelated ACs never share a document. The test results go in them too;
7. appends a preview record with the documents' paths, the change's hash, the test results
   and the proposal text to the request log, and prints the proposal;
8. at the edit itself: checks that the text Claude showed last before the edit has the proposal,
   asks the human with the same proposal text, and appends a record that marks the request as
   used: every edit needs its own request.

Limits: the request is written by Claude, so the reason, evidence and explanations are Claude's
claims; only the diff, its split into places, the AC each place belongs to and the test results
are computed independently. Edits made outside these tools (e.g. a script run from Bash) are not
seen here. The tests run before the human approves them, outside Claude Code's permission
checks. While they run, a Python audit hook (READ_GUARD) refuses to open or list files in the
project (other than src/ and .venv/) and in the home directory, and to start other programs.
This stops the plain ways of reading real data or secrets, but it is not a sandbox: code that
calls the C library directly, for example, gets around it.
"""

import datetime
import difflib
import hashlib
import html
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

PROTECTED = (".claude/hooks/", "tests/acceptance/", "docs/acceptance-criteria.json")
CRITERIA = "docs/acceptance-criteria.json"
TESTS = "tests/acceptance/"
LOG = "docs/protected-change-requests.jsonl"
DOC_DIR = "docs/protected-changes"
PROPOSAL_MARK = "【承認を求める変更提案】"
MAX_AGE = datetime.timedelta(hours=1)
PROMPT_TEXT_LIMIT = 300
OPEN_DIFF_LINES = 60  # longer diffs start folded in the document
HEAD = "（ファイル冒頭）"
HEADER, COMMON = "header", "common"
SCOPE_LABEL = {
    HEADER: "ファイル冒頭（どの AC にも属さない部分）",
    COMMON: "共通部分（どの AC にも対応しない関数や設定）",
}
JSON_PUNCTUATION = {"{", "}", "},", "[", "]", "],", "{},", "[],"}
TEST_TIMEOUT = 120  # seconds for one run of the acceptance tests
# Loaded into the test run (pytest -p) before any test module: a Python audit hook that refuses
# to open or list files under the denied directories (except the allowed ones and Python's own
# installation) and to start other programs. Directories come in through the environment.
READ_GUARD = """
import os, sys

def _dirs(name):
    return [os.path.realpath(d) for d in os.environ.get(name, "").split(os.pathsep) if d]

_DENY = _dirs("ACCEPTANCE_DENY")
_ALLOW = _dirs("ACCEPTANCE_ALLOW") + [
    os.path.realpath(d) for d in {sys.prefix, sys.base_prefix, sys.exec_prefix}
]

def _under(path, dirs):
    return any(path == d or path.startswith(d + os.sep) for d in dirs)

def _check(event, args):
    if event in ("open", "os.listdir", "os.scandir"):
        target = args[0] if args else None
        if target is None or isinstance(target, int):
            return
        try:
            real = os.path.realpath(os.fsdecode(target))
        except (TypeError, ValueError):
            return
        if _under(real, _DENY) and not _under(real, _ALLOW):
            raise PermissionError(
                f"GUARD: acceptance tests may not read {real}; they make their own dummy data"
            )
    elif event in ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn"):
        raise PermissionError(f"GUARD: acceptance tests may not start programs ({event})")

sys.addaudithook(_check)
"""
GUARD_MARK = "GUARD: acceptance tests may not"
TEST_DEF = re.compile(r"^(?:async\s+)?def\s+(test_\w+)\s*\(", re.MULTILINE)
RESULT_LABEL = {
    "passed": "成功",
    "failed": "失敗",
    "error": "エラー（準備か後片付けで失敗）",
    "skipped": "スキップ",
    "missing": "実行されず",
}
RESULT_RANK = {"missing": 0, "passed": 1, "skipped": 2, "failed": 3, "error": 4}
MESSAGE_LIMIT = 1500


PREVIEW = False  # set by --preview: report to the terminal instead of answering the hook


def decide(decision: str, reason: str) -> None:
    if PREVIEW:  # only refusals end a preview this way
        print(f"拒否（{decision}）: {reason}")
        sys.exit(2)
    out: dict = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }
    if decision == "ask":
        # The prompt does not always show the reason (e.g. for files under .claude/), so the
        # change proposal is also shown to the human directly, just above the prompt.
        out["systemMessage"] = f"{PROPOSAL_MARK}\n{reason}"
    print(json.dumps(out, ensure_ascii=False))
    sys.exit(0)


# --- the request log -------------------------------------------------------------------------


def read_log(root: pathlib.Path) -> list[tuple[int, dict]]:
    path = root / LOG
    if not path.exists():
        return []
    entries = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            entries.append((number, entry))
    return entries


def open_request(entries: list[tuple[int, dict]], target: str) -> tuple[int, dict] | None:
    """The latest request for `target` that no review record has used yet."""
    used = {
        e.get("request_line")
        for _, e in entries
        if e.get("kind") == "review" and e.get("stage") != "preview"
    }
    requests = [
        (n, e)
        for n, e in entries
        if e.get("kind", "request") == "request" and e.get("target") == target
    ]
    if not requests or requests[-1][0] in used:
        return None
    return requests[-1]


def is_recent(created: object) -> bool:
    try:
        when = datetime.datetime.fromisoformat(str(created).replace("Z", "+00:00"))
    except ValueError:
        return False
    if when.tzinfo is None:
        return False
    now = datetime.datetime.now(datetime.UTC)
    return now - MAX_AGE <= when <= now + datetime.timedelta(minutes=5)


def shown_before(transcript: object, tool_use_id: object) -> str | None:
    """The text Claude showed the human last before the current tool call, read from the
    session's transcript.

    Claude has more than once believed it had shown the proposal when it had written it only in
    its thinking (2026-12-27), so the text the human saw is checked rather than trusted. The
    transcript holds exactly the text the human saw (the human confirmed this on 2026-12-28).
    Text written in the middle of a response, after a tool result, often never reaches it, while
    the text that ends a response does. So the proposal is shown at the end of a response, the
    human replies, and the edit is the first tool call of the next response.

    Reading back from the end: thinking, non-message lines and the human-invisible user lines
    (isMeta) are skipped, as is the current tool call itself; the text blocks met before anything
    else are the answer. One message from the human may lie in between: the text that ended the
    response before it counts too. Another tool call, a tool result or a second message from the
    human ends the search. "" means nothing was shown; None means the transcript could not be
    read.
    """
    try:
        lines = pathlib.Path(str(transcript)).read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return None
    texts: list[str] = []
    current_seen = False
    crossed = False  # passed the human's message
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("type") not in ("assistant", "user"):
            continue
        if entry.get("isMeta"):
            continue
        content = (entry.get("message") or {}).get("content")
        blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
        if entry["type"] == "user":
            if crossed or any(
                isinstance(b, dict) and b.get("type") == "tool_result" for b in blocks
            ):
                break  # a tool result, or a second message from the human
            crossed = True
            continue
        stop = False
        for block in reversed(blocks):
            kind = block.get("type") if isinstance(block, dict) else None
            if kind == "tool_use":
                is_current = block.get("id") == tool_use_id if tool_use_id else not current_seen
                if is_current and not current_seen and not texts and not crossed:
                    current_seen = True
                    continue
                stop = True
                break
            if kind == "text" and str(block.get("text") or "").strip():
                texts.append(str(block["text"]))
        if stop:
            break
    return "\n".join(reversed(texts))


# --- the change ------------------------------------------------------------------------------


def new_content(tool: str, tool_input: dict, old: str) -> str:
    """The file's content after the edit, computed the way the tool would apply it."""
    if tool == "Write":
        return str(tool_input["content"])
    edits = tool_input["edits"] if tool == "MultiEdit" else [tool_input]
    text = old
    for edit in edits:
        before, after = str(edit["old_string"]), str(edit["new_string"])
        if before not in text:
            raise ValueError("old_string is not in the file")
        count = -1 if edit.get("replace_all") else 1
        text = text.replace(before, after, count)
    return text


def locate(target: str, lines: list[str], index: int) -> str:
    """The name of the place that line `index` belongs to."""
    if target.endswith(".py"):
        pattern = re.compile(r"(?:async\s+)?(?:def|class)\s+(\w+)")
    elif target.endswith(".json"):
        pattern = re.compile(r'\s*"id"\s*:\s*"([^"]+)"')
    elif target.endswith(".sh"):
        pattern = re.compile(r"(?:function\s+)?([A-Za-z_][\w-]*)\s*\(\)\s*\{")
    else:
        return "（ファイル全体）"
    if target.endswith(".json") and index + 1 < len(lines) and lines[index].strip() == "{":
        m = pattern.match(lines[index + 1])  # an object's opening brace belongs to its "id"
        if m:
            return m.group(1)
    for j in range(min(index, len(lines) - 1), -1, -1):
        m = pattern.match(lines[j])
        if m:
            return m.group(1)
    return HEAD


def says_where(target: str, text: str) -> bool:
    """Whether a changed line tells where a change is: blank lines and JSON brackets do not."""
    stripped = text.strip()
    return bool(stripped) and not (target.endswith(".json") and stripped in JSON_PUNCTUATION)


def split_by_place(target: str, old: list[str], new: list[str]) -> list[dict]:
    """The diff, cut wherever the place changes, so that each section shows one place.

    Sections are in file order, and every hunk is cut at place boundaries, so a new file or a
    large rewrite is still shown place by place. A run of lines that changes nothing that tells
    where a change is (see says_where) joins the next run, or the previous one at the end of a
    hunk.
    """
    sections: dict[str, dict] = {}
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for group in matcher.get_grouped_opcodes(3):
        rows = []  # (sign, text, place, old line number, new line number)
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                rows += [
                    (" ", old[i1 + k], locate(target, new, j1 + k), i1 + k + 1, j1 + k + 1)
                    for k in range(i2 - i1)
                ]
                continue
            rows += [("-", old[i], locate(target, old, i), i + 1, None) for i in range(i1, i2)]
            rows += [("+", new[j], locate(target, new, j), None, j + 1) for j in range(j1, j2)]

        runs: list[list] = []
        for row in rows:
            if runs and runs[-1][0][2] == row[2]:
                runs[-1].append(row)
            else:
                runs.append([row])
        merged: list[list] = []
        pending: list = []
        for run in runs:
            if any(sign != " " and says_where(target, text) for sign, text, *_ in run):
                merged.append(pending + run)
                pending = []
            else:
                pending += run
        if pending:
            if merged:
                merged[-1] += pending
            else:
                merged.append(pending)

        for run in merged:
            changed = [r for r in run if r[0] != " "]
            if not changed:
                continue
            named = [r[2] for r in changed if says_where(target, r[1])]
            place = (named or [r[2] for r in changed])[0]
            olds = [r[3] for r in run if r[3] is not None]
            news = [r[4] for r in run if r[4] is not None]
            header = (
                f"@@ -{olds[0] if olds else 0},{len(olds)} +{news[0] if news else 0},{len(news)} @@"
            )
            span = f"{news[0]}-{news[-1]}" if news else "（削除のみ）"
            section = sections.setdefault(
                place, {"title": place, "hunks": [], "added": 0, "removed": 0}
            )
            section["hunks"].append((header, [(r[0], r[1]) for r in run], span))
            section["added"] += sum(1 for r in run if r[0] == "+")
            section["removed"] += sum(1 for r in run if r[0] == "-")
    return list(sections.values())


# --- acceptance criteria ---------------------------------------------------------------------


def family(ac_id: str) -> str:
    """The top-level AC an AC belongs to: AC-5.1 and AC-5.1.2 belong to AC-5."""
    return ac_id.split(".")[0]


def load_criteria(text: str) -> dict[str, dict]:
    data = json.loads(text)
    items = data.get("criteria", []) if isinstance(data, dict) else []
    return {str(c["id"]): c for c in items if isinstance(c, dict) and "id" in c}


def owners(kind: str, place: str, criteria: dict[str, dict]) -> list[tuple[str, str]]:
    """(family, unit) pairs a place belongs to. Empty: a test function listed under no AC."""
    if kind == "criteria":
        return [(HEADER, HEADER)] if place == HEAD else [(family(place), place)]
    listed = [i for i, c in criteria.items() if place in (c.get("tests") or [])]
    if listed:
        return [(family(i), i) for i in listed]
    return [] if place.startswith("test_") else [(COMMON, COMMON)]


# --- running the acceptance tests ------------------------------------------------------------


def run_tests(
    root: pathlib.Path, target: str, new: str, names: list[str], nodes: list[str]
) -> tuple[dict[str, tuple[str, str]], str, float]:
    """Run the test nodes `nodes`, with `target` as it will be after the edit, and report the
    test functions `names`.

    The run uses a temporary directory holding a copy of tests/ (with the edited file) and
    pyproject.toml, and no data. It uses the project's own Python, so the implementation under
    test is the current one in src/. The environment is reduced to a few variables, so tokens
    and keys in Claude Code's environment are not passed on, and READ_GUARD is loaded first.
    `nodes` are pytest node ids relative to the copy (a directory, or file::function).

    Returns ({name: (status, message)}, problem, seconds). `problem` is set when the run itself
    failed (no Python, a timeout, a collection error); the statuses are then not to be trusted.
    """
    python = root / ".venv/bin/python"
    if not python.exists():
        return {}, f"the project's Python ({python}) does not exist", 0.0
    work = pathlib.Path(tempfile.mkdtemp(prefix="acceptance-run-"))
    started = datetime.datetime.now(datetime.UTC)
    try:
        shutil.copytree(
            root / "tests", work / "tests", ignore=shutil.ignore_patterns("__pycache__")
        )
        if (root / "pyproject.toml").exists():
            shutil.copy(root / "pyproject.toml", work)
        (work / target).parent.mkdir(parents=True, exist_ok=True)
        (work / target).write_text(new, encoding="utf-8")
        (work / "_guard").mkdir()
        (work / "_guard" / "acceptance_read_guard.py").write_text(READ_GUARD, encoding="utf-8")
        junit = work / "junit.xml"
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(work),
            "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": str(work / "_guard"),
            # The main checkout holds the real data, also when `root` is in a worktree.
            "ACCEPTANCE_DENY": os.pathsep.join(
                [str(root), str(main_checkout(root)[0]), str(pathlib.Path.home())]
            ),
            "ACCEPTANCE_ALLOW": os.pathsep.join(
                [str(root / "src"), str((root / ".venv").resolve()), str(work)]
            ),
        }
        if os.environ.get("TMPDIR"):
            env["TMPDIR"] = os.environ["TMPDIR"]
        command = [
            str(python),
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "-p",
            "acceptance_read_guard",
            f"--junitxml={junit}",
            *nodes,
        ]
        try:
            proc = subprocess.run(
                command,
                cwd=work,
                env=env,
                capture_output=True,
                text=True,
                timeout=TEST_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            return {}, f"the tests did not finish within {TEST_TIMEOUT} seconds", TEST_TIMEOUT
        seconds = (datetime.datetime.now(datetime.UTC) - started).total_seconds()
        results = {name: ("missing", "") for name in names}
        if junit.exists():
            for case in ET.parse(junit).iter("testcase"):
                name = (case.get("name") or "").split("[")[0]  # parametrized: test_x[a]
                if name not in results:
                    continue
                status, message = "passed", ""
                for child in case:
                    if child.tag in ("failure", "error", "skipped"):
                        status = {"failure": "failed"}.get(child.tag, child.tag)
                        message = f"{child.get('message') or ''}\n{child.text or ''}".strip()
                if RESULT_RANK[status] >= RESULT_RANK[results[name][0]]:
                    results[name] = (status, message[-MESSAGE_LIMIT:])
        # pytest exits 0 when all passed and 1 when some failed; anything else means the run
        # itself went wrong (interrupted, internal error, usage error, nothing collected).
        if proc.returncode not in (0, 1):
            tail = (proc.stdout + proc.stderr)[-MESSAGE_LIMIT:]
            return results, f"pytest exited with {proc.returncode}:\n{tail}", seconds
        return results, "", seconds
    finally:
        shutil.rmtree(work, ignore_errors=True)


def results_html(
    results: dict[str, tuple[str, str]], names: list[str], acs_of: dict[str, list[str]], meta: str
) -> str:
    """The test results section of a document, for the test functions in `names`."""
    if not names:
        return (
            "<h2>受け入れテストの実行結果</h2>\n<p>この AC に対応するテスト関数は、"
            "変更後のファイルにありません。実行したテストはありません。</p>"
        )
    rows = []
    for name in names:
        status, message = results[name]
        detail = (
            f"<details><summary>メッセージ</summary><pre>{html.escape(message)}</pre></details>"
            if message and status != "passed"
            else ""
        )
        rows.append(
            f"<tr><td><code>{html.escape(name)}</code></td>"
            f"<td>{html.escape('、'.join(acs_of.get(name, [])))}</td>"
            f"<td><b>{RESULT_LABEL[status]}</b>{detail}</td></tr>"
        )
    return (
        "<h2>受け入れテストの実行結果</h2>\n"
        f'<p class="meta">{meta}</p>\n'
        '<table class="list"><tr><th>テスト関数</th><th>確かめる AC</th><th>結果</th></tr>\n'
        + "\n".join(rows)
        + "\n</table>"
    )


def tally(results: dict[str, tuple[str, str]], names: list[str]) -> str:
    counts: dict[str, int] = {}
    for name in names:
        counts[results[name][0]] = counts.get(results[name][0], 0) + 1
    return "・".join(
        f"{RESULT_LABEL[s].split('（')[0]} {counts[s]}"
        for s in ("passed", "failed", "error")
        if s in counts
    )


# --- the documents ---------------------------------------------------------------------------


def esc(value: object, empty: str = "（記載なし）") -> str:
    text = str(value).strip() if value is not None else ""
    return html.escape(text).replace("\n", "<br>") if text else empty


def section_html(number: int, section: dict, note: str, extra: str = "") -> str:
    lines = sum(len(body) + 1 for _, body, _ in section["hunks"])
    rows = []
    for header, body, _ in section["hunks"]:
        rows.append(f'<span class="hunk">{html.escape(header)}</span>')
        for sign, line in body:
            cls = {"+": "add", "-": "del"}.get(sign, "")
            rows.append(f'<span class="{cls}">{sign}{html.escape(line.rstrip(chr(10)))}</span>')
    ranges = ", ".join(span for _, _, span in section["hunks"])
    is_open = " open" if lines <= OPEN_DIFF_LINES else ""
    return f"""
<section id="s{number}">
<h3>{number}. {html.escape(section["title"])}</h3>
<p class="meta">追加 {section["added"]} 行・削除 {section["removed"]} 行（変更後の行 {ranges}）</p>
<div class="what"><p>{esc(note)}</p>{extra}</div>
<details{is_open}><summary>差分（{lines} 行）</summary>
<pre>{chr(10).join(rows)}</pre></details>
</section>"""


def ac_box(ac_id: str, criterion: dict | None, label: str) -> str:
    if not criterion:
        return f'<div class="ac"><b>{html.escape(ac_id)}</b>（{label}: 記載なし）</div>'
    return (
        f'<div class="ac"><p class="meta">{label}</p>'
        f"<p><b>{html.escape(ac_id)} {esc(criterion.get('title'), '')}</b></p>"
        f"<p>{esc(criterion.get('criterion'))}</p></div>"
    )


def page(m: dict) -> str:
    """One HTML document. m: heading, summary, rows, box, children, sections, notes, extras,
    reason, evidence, record."""
    sections = m["sections"]
    toc = ""
    if len(sections) > 1:
        items = "\n".join(
            f'<li><a href="#s{i}">{html.escape(s["title"])}</a>'
            f' <span class="meta">+{s["added"]} / −{s["removed"]}</span></li>'
            for i, s in enumerate(sections, start=1)
        )
        toc = f"<h2>目次</h2>\n<ol>\n{items}\n</ol>"
    body = "".join(
        section_html(i, s, m["notes"].get(s["title"], ""), m["extras"].get(s["title"], ""))
        for i, s in enumerate(sections, start=1)
    )
    changes = (
        f"""<h2>変更箇所ごとの説明と差分</h2>
<p class="meta">差分は hook が、現在のファイルと編集の内容から計算したものです。
説明・理由・根拠は Claude が記録したものです。</p>
{body}"""
        if sections
        else ""
    )
    rows = "\n".join(f"<tr><th>{th}</th><td>{td}</td></tr>" for th, td in m["rows"])
    record = "\n".join(f"<tr><th>{th}</th><td>{td}</td></tr>" for th, td in m["record"])
    return f"""<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8">
<title>{html.escape(m["heading"])}</title>
<style>
body {{ font-family: sans-serif; max-width: 60rem; margin: 2rem auto; padding: 0 1rem;
       line-height: 1.7; color: #222; }}
h2 {{ border-bottom: 1px solid #ccc; margin-top: 2.5rem; }}
section {{ margin-top: 1.5rem; }}
table {{ border-collapse: collapse; }}
th, td {{ text-align: left; padding: .2rem 1.2rem .2rem 0; vertical-align: top; }}
.box {{ background: #f4f7fb; border: 1px solid #d5dde8; padding: .5rem 1.2rem; }}
.ac {{ background: #fafafa; border-left: 4px solid #8aa; padding: .3rem 1rem; margin: 1rem 0; }}
.list td, .list th {{ border-bottom: 1px solid #ddd; padding: .4rem 1rem .4rem 0; }}
.meta {{ color: #666; font-size: .9rem; }}
.what {{ margin-left: .5rem; }}
pre {{ background: #f6f6f6; padding: 1rem; overflow-x: auto; font-size: .85rem;
      line-height: 1.4; }}
pre span {{ display: block; white-space: pre; }}
.add {{ background: #e3f6e3; }} .del {{ background: #fbe4e4; }} .hunk {{ color: #6a5acd; }}
summary {{ cursor: pointer; color: #345; }}
</style></head><body>
<h1>{html.escape(m["heading"])}</h1>

<div class="box">
<h2 style="border: none; margin-top: .5rem">概要</h2>
<p>{esc(m["summary"])}</p>
<table>
{rows}
</table>
</div>
{m["box"]}
{m["children"]}
{m["results"]}
{toc}

<h2>理由と根拠</h2>
<h3>理由</h3><p>{esc(m["reason"])}</p>
<h3>根拠</h3><p>{esc(m["evidence"])}</p>

{changes}

<h2>記録</h2>
<table class="meta">
{record}
<tr><th>作成者</th><td><code>.claude/hooks/guard-protected.py</code>（承認を求める前に作成）</td></tr>
</table>
</body></html>
"""


# --- the main folder and its worktrees --------------------------------------------------------


def main_checkout(project: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    """The main checkout of the repository that holds `project`, and the place of `project`
    below the root of its checkout. `project` may itself be in a worktree made by Claude Code or
    scripts/worktree.sh, that is under .claude/worktrees/<name>/ of the main checkout."""
    top = next((d for d in (project, *project.parents) if (d / ".git").exists()), project)
    inside = project.relative_to(top)
    if top.parent.name == "worktrees" and top.parent.parent.name == ".claude":
        top = top.parents[2]
    return top, inside


def project_of(path: pathlib.Path, project: pathlib.Path) -> pathlib.Path | None:
    """The copy of this project that holds `path`: the one in the main checkout or the one in a
    worktree. None: `path` is in neither.

    CLAUDE_PROJECT_DIR stays at the folder where Claude Code was started when a session moves to
    a worktree and when a subagent works in one of its own, so the file decides, not that
    variable.
    """
    top, inside = main_checkout(project)
    worktrees = top / ".claude" / "worktrees"
    if path.is_relative_to(worktrees) and path != worktrees:
        top = worktrees / path.relative_to(worktrees).parts[0]
    root = top / inside
    return root if path.is_relative_to(root) else None


# --- main ------------------------------------------------------------------------------------


def main() -> None:
    global PREVIEW
    if sys.argv[1:2] == ["--preview"]:
        if len(sys.argv) != 4:
            print("usage: guard-protected.py --preview <target> <file with the new content>")
            sys.exit(2)
        PREVIEW = True
        here = pathlib.Path(__file__).resolve().parents[2]
        root = pathlib.Path(os.environ.get("CLAUDE_PROJECT_DIR") or here).resolve()
        tool = "Write"
        tool_input = {
            "file_path": str((root / sys.argv[2]).resolve()),
            "content": pathlib.Path(sys.argv[3]).read_text(encoding="utf-8"),
        }
    else:
        data = json.load(sys.stdin)
        project = pathlib.Path(
            os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or "."
        ).resolve()
        tool = data.get("tool_name") or ""
        tool_input = data.get("tool_input") or {}
    path = pathlib.Path(tool_input.get("file_path") or "").resolve()
    if not PREVIEW:
        root = project_of(path, project)
    if root is None or not path.is_relative_to(root):
        return  # outside the project: not ours to judge
    target = path.relative_to(root).as_posix()
    if not any(target == p or target.startswith(p) for p in PROTECTED):
        return
    kind = (
        "criteria"
        if target == CRITERIA
        else "tests"
        if target.startswith(TESTS) and target.endswith(".py")
        else "other"
    )

    template: dict = {
        "kind": "request",
        "created": "<UTC, ISO 8601, e.g. 2026-12-22T09:00:00Z>",
        "target": target,
        "task": "<the task name you used in the conversation when you asked the human to review "
        "this change, e.g. 差分文書を変更箇所ごとの節に分ける修正（hook の改善）>",
    }
    if kind != "other":
        template["scope"] = "<one AC id such as AC-4, or " + (
            '"header" for the part before the first AC>'
            if kind == "criteria"
            else '"common" for fixtures and helpers that belong to no AC>'
        )
    template |= {
        "reason": "<why this change is needed>",
        "evidence": "<what you ran or saw that shows it>",
        "summary": "<what the change does as a whole, in 1-3 sentences>",
        "changes": [{"where": "<place name>", "what": "<what changes there and why>"}],
    }
    howto = (
        f"{target} is protected: a human approves every change and must see why. "
        f"Append one JSON line to {LOG} like "
        f"{json.dumps(template, ensure_ascii=False)}, then retry the edit. "
        "Write the text in Japanese, for a reader who has not followed this conversation. "
        "'changes' is needed when the change touches more than one place; a place is a "
        'top-level function or class (Python), the nearest "id" (JSON) or a function (shell). '
        "Each edit needs its own request. Then run the preview, "
        f"`python3 .claude/hooks/guard-protected.py --preview {target} <file with the new "
        "content>`. End your response with its output as text, so the human sees it; after the "
        "human's reply, make the edit with exactly that content as the first tool call of your "
        "next response."
    )
    if kind != "other":
        howto += (
            " An edit of the acceptance criteria or tests may change one AC only, with its child "
            "ACs (AC-5.1 is a child of AC-5): change unrelated ACs in separate edits. If one AC's "
            "change is large, split the AC into child ACs."
        )
    entries = read_log(root)
    found = open_request(entries, target)
    if found is None:
        decide("deny", f"No unused change request for {target}. {howto}")
    line, entry = found
    if not is_recent(entry.get("created")):
        decide("deny", f"The change request for {target} is older than 1 hour. {howto}")
    reason = str(entry.get("reason") or "").strip()
    evidence = str(entry.get("evidence") or "").strip()
    summary = str(entry.get("summary") or "").strip()
    task = str(entry.get("task") or "").strip()
    if not (task and reason and evidence and summary):
        decide(
            "deny",
            f"The change request for {target} lacks a task, reason, evidence or summary. {howto}",
        )

    file = root / target
    old = file.read_text(encoding="utf-8") if file.exists() else ""
    try:
        new = new_content(tool, tool_input, old)
    except (KeyError, TypeError, ValueError) as error:
        decide("deny", f"Could not compute the change to {target} ({error}); the edit is refused.")
    sha = hashlib.sha256(new.encode("utf-8")).hexdigest()
    if not PREVIEW:
        previews = [
            (n, e)
            for n, e in entries
            if e.get("kind") == "review"
            and e.get("stage") == "preview"
            and e.get("request_line") == line
        ]
        if not previews:
            decide(
                "deny",
                f"There is no preview for the change request on line {line} of {LOG}. {howto}",
            )
        preview_line, preview = previews[-1]
        if preview.get("new_content_sha256") != sha:
            decide(
                "deny",
                f"This edit differs from the content previewed on line {preview_line} of {LOG}: "
                "the human would approve something other than what they were shown. Preview "
                "exactly the content you will write, show the output, then make the edit.",
            )
        shown = shown_before(data.get("transcript_path"), data.get("tool_use_id"))
        if shown is None:
            decide(
                "deny",
                "Could not read the session transcript to check that the proposal was shown; the "
                "edit is refused. Tell the human.",
            )
        document = str(preview.get("document") or "")
        lacking = [
            name
            for name, part in (
                (f"the heading {PROPOSAL_MARK}", PROPOSAL_MARK),
                (f"the task name ({task})", task),
                (f"the document path ({document})", document),
            )
            if part not in shown
        ]
        if lacking:
            decide(
                "deny",
                "The text you showed the human last before this edit does not show the change "
                f"proposal: it lacks {', '.join(lacking)}. End your response with the proposal as "
                "text (not only in your thinking), with the preview's task name and document path; "
                "after the human's reply, make the edit as the first tool call of your next "
                "response. Text written mid-response, after a tool result, often never reaches "
                "the human.",
            )
        asked = {
            "kind": "review",
            "stage": "ask",
            "created": datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "target": target,
            "request_line": line,
            "preview_line": preview_line,
            "new_content_sha256": sha,
            "document": preview.get("document"),
        }
        with (root / LOG).open("a", encoding="utf-8") as log:
            log.write(json.dumps(asked, ensure_ascii=False) + "\n")
        decide("ask", str(preview.get("message") or ""))

    sections = split_by_place(target, old.splitlines(), new.splitlines())
    places = [s["title"] for s in sections]

    # --- which AC each place belongs to ---
    scope = ""
    unit_of: dict[str, str] = {}
    shared_with: dict[str, list[str]] = {}
    criteria_now: dict[str, dict] = {}
    criteria_before: dict[str, dict] = {}
    if kind != "other":
        scope = str(entry.get("scope") or "").strip()
        scope = scope if scope in (HEADER, COMMON) else family(scope)
        if not scope:
            decide("deny", f"The change request for {target} has no 'scope'. {howto}")
        try:
            if kind == "criteria":
                criteria_now = load_criteria(new)
                criteria_before = load_criteria(old) if old.strip() else {}
            else:
                criteria_now = load_criteria((root / CRITERIA).read_text(encoding="utf-8"))
        except (OSError, ValueError, AttributeError) as error:
            decide(
                "deny",
                f"Could not read the acceptance criteria ({CRITERIA}) after this edit ({error}). "
                "The criteria file must exist and stay valid JSON.",
            )
        for place in places:
            pairs = owners(kind, place, criteria_now or criteria_before)
            if not pairs:
                decide(
                    "deny",
                    f"The test function {place} is not listed in the 'tests' of any AC in "
                    f"{CRITERIA}. Every acceptance test checks an approved AC: add it to the AC's "
                    "'tests' first (that is an edit of the criteria, approved on its own).",
                )
            mine = [unit for fam, unit in pairs if fam == scope]
            if not mine:
                found_in = sorted({fam for fam, _ in pairs})
                decide(
                    "deny",
                    f"This edit's scope is {scope}, but {place} belongs to "
                    f"{', '.join(found_in)}. An edit may change one AC only, with its child ACs; "
                    f"change {place} in a separate edit with its own request. {howto}",
                )
            unit_of[place] = mine[0]
            others = [unit for fam, unit in pairs if fam != scope]
            if others:
                shared_with[place] = others

    notes: dict[str, str] = {}
    for change in entry.get("changes") or []:
        if isinstance(change, dict) and str(change.get("what") or "").strip():
            notes[str(change.get("where") or "")] = str(change["what"])
    if len(places) == 1 and places[0] not in notes:
        notes[places[0]] = summary  # one place: the summary explains it
    missing = [p for p in places if p not in notes]
    if missing:
        decide(
            "deny",
            f"The change to {target} touches {len(places)} places, and these have no "
            f"explanation in 'changes': {json.dumps(missing, ensure_ascii=False)}. "
            f"Append a new request whose 'changes' has one entry per place, using these names "
            f"as 'where'. {howto}",
        )

    # --- the acceptance tests of this AC, run as they will be after the edit ---
    ran: list[str] = []
    results: dict[str, tuple[str, str]] = {}
    acs_of: dict[str, list[str]] = {}
    run_meta = ""
    if kind == "tests":
        if scope == COMMON:  # a shared part: every acceptance test may depend on it
            texts = [
                new if f.relative_to(root).as_posix() == target else f.read_text(encoding="utf-8")
                for f in sorted((root / TESTS).glob("**/*.py"))
            ]
            if not (root / target).exists():
                texts.append(new)
        else:
            texts = [new]
        defined = list(dict.fromkeys(n for t in texts for n in TEST_DEF.findall(t)))
        for name in defined:
            acs_of[name] = [i for i, c in criteria_now.items() if name in (c.get("tests") or [])]
        ran = (
            defined
            if scope == COMMON
            else [n for n in defined if any(family(i) == scope for i in acs_of[n])]
        )
        if ran:
            started = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d %H:%M UTC")
            nodes = [TESTS.rstrip("/")] if scope == COMMON else [f"{target}::{n}" for n in ran]
            results, problem, seconds = run_tests(root, target, new, ran, nodes)
            if problem:
                decide(
                    "deny",
                    f"The acceptance tests of this edit could not be run, so the human could not "
                    f"see their results ({problem}). Fix the cause before asking for approval; "
                    "if it lies outside the test file (the environment or the data), tell the "
                    "human instead of working around it.",
                )
            blocked = [n for n in ran if GUARD_MARK in results[n][1]]
            if blocked:
                decide(
                    "deny",
                    "These acceptance tests tried to read files outside the test run (in the "
                    "project or the home directory) or to start a program, which acceptance "
                    f"tests must not do: {', '.join(blocked)}. They must use only the dummy data "
                    "they make themselves.",
                )
            not_run = [n for n in ran if results[n][0] in ("skipped", "missing")]
            if not_run:
                details = "; ".join(
                    f"{n}: {results[n][0]} {results[n][1][:200]}".strip() for n in not_run
                )
                decide(
                    "deny",
                    "These acceptance tests were skipped or did not run after the edit, and a "
                    f"human must not approve tests that never ran: {details}. Acceptance tests "
                    "make their own dummy data and must not depend on real data; if a test "
                    "cannot run for a reason outside the test file, tell the human instead of "
                    "working around it.",
                )
            run_meta = (
                f"変更後のテストを、承認を求める前に hook が実行した結果です（{started}、"
                f"{seconds:.0f} 秒）。実装は現在の <code>src/</code>、データはテストが作る"
                "ダミーデータです（実データは読ませていません）。失敗したテストも拒否せずに、"
                "結果をそのまま示しています。"
            )

    # --- the documents ---
    added = sum(s["added"] for s in sections)
    removed = sum(s["removed"] for s in sections)
    now = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    stamp = now.replace(":", "").replace("-", "")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", target).strip("-")

    def doc_path(unit: str = "") -> str:
        part = re.sub(r"[^A-Za-z0-9.]+", "-", unit).strip("-")
        return f"{DOC_DIR}/{stamp}-{slug}{'-' + part if part else ''}-{sha[:8]}.html"

    def criterion(ac_id: str) -> dict | None:
        return criteria_now.get(ac_id) or criteria_before.get(ac_id)

    def ac_name(ac_id: str) -> str:
        c = criterion(ac_id)
        return f"{ac_id} {c.get('title', '')}".strip() if c else ac_id

    what = {"criteria": "受け入れ基準の変更", "tests": "受け入れテストの変更"}.get(
        kind, "保護されたファイルの変更"
    )
    record = [
        ("作成日時（UTC）", html.escape(now)),
        ("変更の依頼", f"<code>{LOG}</code> の {line} 行目"),
        ("変更後のファイル全体の SHA-256", f"<code>{sha}</code>"),
    ]

    def extras_for(subset: list[dict]) -> dict[str, str]:
        out = {}
        for s in subset:
            if s["title"] in shared_with:
                others = "、".join(ac_name(u) for u in shared_with[s["title"]])
                out[s["title"]] = (
                    f'<p class="meta">この関数は、{html.escape(others)} の確認も兼ねています。'
                    "この変更は、それらの AC にも影響します。</p>"
                )
        return out

    def base(
        heading: str,
        subset: list[dict],
        text: str,
        box: str,
        children: str = "",
        tests: list[str] | None = None,
    ) -> dict:
        a = sum(s["added"] for s in subset)
        r = sum(s["removed"] for s in subset)
        rows = [
            ("タスク", esc(task)),
            ("対象のファイル", f"<code>{html.escape(target)}</code>"),
            ("変更の規模", f"追加 {a} 行・削除 {r} 行、変更箇所 {len(subset)} か所"),
            ("理由", esc(reason)),
        ]
        shown_tests = ran if tests is None else tests
        if kind == "tests":
            rows.append(
                ("受け入れテストの結果", html.escape(tally(results, shown_tests) or "実行なし"))
            )
        return {
            "results": (
                results_html(results, shown_tests, acs_of, run_meta) if kind == "tests" else ""
            ),
            "heading": heading,
            "summary": text,
            "rows": rows,
            "box": box,
            "children": children,
            "sections": subset,
            "notes": notes,
            "extras": extras_for(subset),
            "reason": reason,
            "evidence": evidence,
            "record": record,
        }

    docs: dict[str, str] = {}  # path -> html
    child_docs: list[str] = []
    if kind == "other" or scope in (HEADER, COMMON):
        label = SCOPE_LABEL.get(scope, "")
        heading = f"{what}: {target}" + (f"（{label}）" if label else "")
        main_doc = doc_path(scope if label else "")
        docs[main_doc] = page(base(heading, sections, summary, ""))
        scope_text = label
    else:
        children = list(dict.fromkeys(unit_of[p] for p in places if unit_of[p] != scope))
        box_label = "変更後の基準" if kind == "criteria" else "このテストが確かめる基準"
        own = [s for s in sections if unit_of[s["title"]] == scope]
        main_doc = doc_path(scope + ("-summary" if children else ""))
        if children:
            rows = []
            for child in children:
                subset = [s for s in sections if unit_of[s["title"]] == child]
                path = doc_path(child)
                child_docs.append(path)
                text = " ".join(notes.get(s["title"], "") for s in subset)
                parent = html.escape(pathlib.Path(main_doc).name)
                parent_link = (
                    f'<p class="meta">親の AC: <a href="{parent}">'
                    f"{html.escape(ac_name(scope))} の総括文書</a></p>"
                )
                docs[path] = page(
                    base(
                        f"{what}: {ac_name(child)}",
                        subset,
                        text,
                        parent_link + ac_box(child, criterion(child), box_label),
                        tests=[n for n in ran if child in acs_of.get(n, [])],
                    )
                )
                a = sum(s["added"] for s in subset)
                r = sum(s["removed"] for s in subset)
                rows.append(
                    f'<tr><td><a href="{html.escape(pathlib.Path(path).name)}">'
                    f"{html.escape(ac_name(child))}</a></td><td>+{a} / −{r}</td>"
                    f"<td>{esc(text)}</td></tr>"
                )
            table = (
                "<h2>子の AC の変更</h2>\n"
                "<p>子の AC ごとの説明と差分は、それぞれの文書にあります。</p>"
                '\n<table class="list"><tr><th>子の AC</th><th>規模</th><th>説明</th></tr>\n'
                + "\n".join(rows)
                + "\n</table>"
            )
            m = base(
                f"{what}: {ac_name(scope)}（総括）",
                own,
                summary,
                ac_box(scope, criterion(scope), box_label),
                table,
            )
            m["rows"][2] = (
                "変更の規模",
                f"追加 {added} 行・削除 {removed} 行（この AC {len(own)} か所、"
                f"子の AC {len(children)} 件）",
            )
            docs[main_doc] = page(m)
        else:
            docs[main_doc] = page(
                base(
                    f"{what}: {ac_name(scope)}",
                    sections,
                    summary,
                    ac_box(scope, criterion(scope), box_label),
                )
            )
        scope_text = ac_name(scope)

    (root / DOC_DIR).mkdir(parents=True, exist_ok=True)
    for path, text in docs.items():
        (root / path).write_text(text, encoding="utf-8")
    review: dict = {
        "kind": "review",
        "stage": "preview",
        "created": now,
        "target": target,
        "request_line": line,
        "task": task,
        "scope": scope or None,
        "document": main_doc,
        "child_documents": child_docs,
        "new_content_sha256": sha,
        "added_lines": added,
        "removed_lines": removed,
        "places": places,
    }
    if kind == "tests":
        review["test_results"] = {n: results[n][0] for n in ran}

    def clip(text: str) -> str:
        return text if len(text) <= PROMPT_TEXT_LIMIT else text[:PROMPT_TEXT_LIMIT] + "…"

    shown = "、".join(places[:5]) + (f" ほか {len(places) - 5} か所" if len(places) > 5 else "")
    test_line = ""
    if kind == "tests":
        bad = [n for n in ran if results[n][0] in ("failed", "error")]
        test_line = (
            f"受け入れテスト（変更後のテストを hook が実行）: {tally(results, ran) or '実行なし'}"
            + (f"。失敗: {clip('、'.join(bad))}" if bad else "")
            + "\n"
        )
    message = (
        f"タスク: {clip(task)}\n"
        f"変更: {what}: {target}" + (f"（対象: {scope_text}）" if scope_text else "") + "\n"
        f"概要: {clip(summary)}\n"
        f"理由: {clip(reason)}\n"
        f"規模: 追加 {added} 行・削除 {removed} 行、変更箇所 {len(places)} か所（{shown}）\n"
        + test_line
        + f"文書: {main_doc}"
        + (f"\n子の AC の文書: {len(child_docs)} 件（総括文書から開けます）" if child_docs else "")
        + f"\n（{LOG} の {line} 行目の依頼。書き込みの内容がこの事前確認と同じかを"
        "、hook が確かめる）"
    )
    review["message"] = message
    with (root / LOG).open("a", encoding="utf-8") as log:
        log.write(json.dumps(review, ensure_ascii=False) + "\n")
    print(f"【承認を求める変更提案】\n{message}")


if __name__ == "__main__":
    main()
