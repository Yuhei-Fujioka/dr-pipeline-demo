"""PreToolUse hook (Edit|Write|MultiEdit): a change to a protected file needs a recorded reason,
and the human who approves it must be able to see, and read, exactly what changes.

The protected paths are also `ask` rules in .claude/settings.json, so a human approves every
change. Before editing one, Claude appends a change request to docs/protected-change-requests.jsonl:
the target, the reason, the evidence, a short summary and, when the change touches more than one
place, an explanation for each place ("changes": [{"where": ..., "what": ...}]). This hook then:

1. refuses the edit unless there is an unused, recent, complete request for that file;
2. computes the diff itself from the file on disk and the tool input, so the diff the human
   sees is the change that will be made, not Claude's description of it;
3. splits the diff by place (Python: top-level function or class; JSON: the nearest "id";
   shell: function) and refuses the edit if a place has no explanation;
4. writes an HTML document to docs/protected-changes/: summary, table of contents, reason and
   evidence, then each place with its explanation and its part of the diff;
5. appends a review record with the document's path and the change's hash to the request log,
   which also marks the request as used: every edit needs its own request;
6. asks the human, showing a short summary and the document's path.

Limits: the request is written by Claude, so the reason, evidence and explanations are Claude's
claims; only the diff and its split into places are computed independently. Edits made outside
these tools (e.g. a script run from Bash) are not seen by this hook.
"""

import datetime
import difflib
import hashlib
import html
import json
import os
import pathlib
import re
import sys

PROTECTED = (".claude/hooks/", "tests/acceptance/", "docs/acceptance-criteria.json")
LOG = "docs/protected-change-requests.jsonl"
DOC_DIR = "docs/protected-changes"
MAX_AGE = datetime.timedelta(hours=1)
PROMPT_TEXT_LIMIT = 300
OPEN_DIFF_LINES = 60  # longer diffs start folded in the document
HEAD = "（ファイル冒頭）"


def decide(decision: str, reason: str) -> None:
    out = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }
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
    used = {e.get("request_line") for _, e in entries if e.get("kind") == "review"}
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
    for j in range(min(index, len(lines) - 1), -1, -1):
        m = pattern.match(lines[j])
        if m:
            return m.group(1)
    return HEAD


def split_by_place(target: str, old: list[str], new: list[str]) -> list[dict]:
    """Hunks of the diff, grouped by the places their changed lines belong to, in file order."""
    sections: dict[str, dict] = {}
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for group in matcher.get_grouped_opcodes(3):
        body, places, added, removed = [], [], 0, 0
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                body += [(" ", line) for line in old[i1:i2]]
                continue
            for i in range(i1, i2):
                body.append(("-", old[i]))
                places.append((old[i].strip() != "", locate(target, old, i)))
                removed += 1
            for j in range(j1, j2):
                body.append(("+", new[j]))
                places.append((new[j].strip() != "", locate(target, new, j)))
                added += 1
        a1, a2, b1, b2 = group[0][1], group[-1][2], group[0][3], group[-1][4]
        header = f"@@ -{a1 + 1},{a2 - a1} +{b1 + 1},{b2 - b1} @@"
        # blank lines say nothing about where a change is, unless only blank lines changed
        named = [name for filled, name in places if filled] or [name for _, name in places]
        names = list(dict.fromkeys(named))
        key = "、".join(names)
        section = sections.setdefault(
            key, {"title": key, "places": names, "hunks": [], "added": 0, "removed": 0}
        )
        section["hunks"].append((header, body, b1 + 1, b2))
        section["added"] += added
        section["removed"] += removed
    return list(sections.values())


# --- the document ----------------------------------------------------------------------------


def esc(value: object, empty: str = "（記載なし）") -> str:
    text = str(value).strip() if value is not None else ""
    return html.escape(text).replace("\n", "<br>") if text else empty


def section_html(number: int, section: dict, notes: dict[str, str]) -> str:
    lines = sum(len(body) + 1 for _, body, _, _ in section["hunks"])
    rows = []
    for header, body, _, _ in section["hunks"]:
        rows.append(f'<span class="hunk">{html.escape(header)}</span>')
        for sign, line in body:
            cls = {"+": "add", "-": "del"}.get(sign, "")
            rows.append(f'<span class="{cls}">{sign}{html.escape(line.rstrip(chr(10)))}</span>')
    ranges = ", ".join(f"{b1}-{max(b1, b2)}" for _, _, b1, b2 in section["hunks"])
    what = "".join(
        f"<p><b>{html.escape(p)}</b>: {esc(notes.get(p))}</p>"
        if len(section["places"]) > 1
        else f"<p>{esc(notes.get(p))}</p>"
        for p in section["places"]
    )
    is_open = " open" if lines <= OPEN_DIFF_LINES else ""
    return f"""
<section id="s{number}">
<h3>{number}. {html.escape(section["title"])}</h3>
<p class="meta">追加 {section["added"]} 行・削除 {section["removed"]} 行（変更後の行 {ranges}）</p>
<div class="what">{what}</div>
<details{is_open}><summary>差分（{lines} 行）</summary>
<pre>{chr(10).join(rows)}</pre></details>
</section>"""


def write_document(path: pathlib.Path, m: dict) -> None:
    sections = m["sections"]
    toc = "\n".join(
        f'<li><a href="#s{i}">{html.escape(s["title"])}</a>'
        f' <span class="meta">+{s["added"]} / −{s["removed"]}</span></li>'
        for i, s in enumerate(sections, start=1)
    )
    body = "".join(section_html(i, s, m["notes"]) for i, s in enumerate(sections, start=1))
    stray = [w for w in m["notes"] if w not in {p for s in sections for p in s["places"]}]
    warning = (
        '<div class="warn"><b>注意</b>: 次の説明は、どの変更箇所にも対応していません。'
        f"説明と実際の変更が食い違っている可能性があります: {esc('、'.join(stray))}</div>"
        if stray
        else ""
    )
    path.write_text(
        f"""<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8">
<title>保護されたファイルの変更: {html.escape(m["target"])}</title>
<style>
body {{ font-family: sans-serif; max-width: 60rem; margin: 2rem auto; padding: 0 1rem;
       line-height: 1.7; color: #222; }}
h2 {{ border-bottom: 1px solid #ccc; margin-top: 2.5rem; }}
section {{ margin-top: 1.5rem; }}
.box {{ background: #f4f7fb; border: 1px solid #d5dde8; padding: .5rem 1.2rem; }}
.box th {{ text-align: left; padding-right: 1.5rem; vertical-align: top; white-space: nowrap; }}
.warn {{ background: #fff4e0; border: 1px solid #f0c36d; padding: .6rem 1rem; margin: 1rem 0; }}
.meta {{ color: #666; font-size: .9rem; }}
.what {{ margin-left: .5rem; }}
pre {{ background: #f6f6f6; padding: 1rem; overflow-x: auto; font-size: .85rem;
      line-height: 1.4; }}
pre span {{ display: block; white-space: pre; }}
.add {{ background: #e3f6e3; }} .del {{ background: #fbe4e4; }} .hunk {{ color: #6a5acd; }}
summary {{ cursor: pointer; color: #345; }}
</style></head><body>
<h1>保護されたファイルの変更</h1>

<div class="box">
<h2 style="border: none; margin-top: .5rem">概要</h2>
<p>{esc(m["summary"])}</p>
<table>
<tr><th>対象のファイル</th><td><code>{html.escape(m["target"])}</code></td></tr>
<tr><th>変更の規模</th><td>追加 {m["added"]} 行・削除 {m["removed"]} 行、
変更箇所 {len(sections)} か所</td></tr>
<tr><th>理由</th><td>{esc(m["reason"])}</td></tr>
</table>
</div>
{warning}
<h2>目次</h2>
<ol>
{toc}
</ol>

<h2>理由と根拠</h2>
<h3>理由</h3><p>{esc(m["reason"])}</p>
<h3>根拠</h3><p>{esc(m["evidence"])}</p>

<h2>変更箇所ごとの説明と差分</h2>
<p class="meta">差分は hook が、現在のファイルと編集の内容から計算したものです。
説明・理由・根拠は Claude が記録したものです。</p>
{body}

<h2>記録</h2>
<table class="meta">
<tr><th>作成日時（UTC）</th><td>{html.escape(m["created"])}</td></tr>
<tr><th>変更の依頼</th><td><code>{LOG}</code> の {m["request_line"]} 行目</td></tr>
<tr><th>変更後の内容の SHA-256</th><td><code>{m["sha256"]}</code></td></tr>
<tr><th>作成者</th><td><code>.claude/hooks/guard-protected.py</code>（承認を求める前に作成）</td></tr>
</table>
</body></html>
""",
        encoding="utf-8",
    )


# --- main ------------------------------------------------------------------------------------


def main() -> None:
    data = json.load(sys.stdin)
    root = pathlib.Path(os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or ".").resolve()
    tool = data.get("tool_name") or ""
    tool_input = data.get("tool_input") or {}
    file_path = tool_input.get("file_path") or ""
    try:
        target = pathlib.Path(file_path).resolve().relative_to(root).as_posix()
    except ValueError:
        return  # outside the project: not ours to judge
    if not any(target == p or target.startswith(p) for p in PROTECTED):
        return

    template = json.dumps(
        {
            "kind": "request",
            "created": "<UTC, ISO 8601, e.g. 2026-12-22T09:00:00Z>",
            "target": target,
            "reason": "<why this change is needed>",
            "evidence": "<what you ran or saw that shows it>",
            "summary": "<what the change does as a whole, in 1-3 sentences>",
            "changes": [{"where": "<place name>", "what": "<what changes there and why>"}],
        },
        ensure_ascii=False,
    )
    howto = (
        f"{target} is protected: a human approves every change and must see why. "
        f"Append one JSON line to {LOG} like {template}, then retry the edit. "
        "Write the text in Japanese, for a reader who has not followed this conversation. "
        "'changes' is needed when the change touches more than one place; a place is a "
        'top-level function or class (Python), the nearest "id" (JSON) or a function (shell). '
        "Each edit needs its own request."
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
    if not (reason and evidence and summary):
        decide(
            "deny", f"The change request for {target} lacks a reason, evidence or summary. {howto}"
        )

    file = root / target
    old = file.read_text(encoding="utf-8") if file.exists() else ""
    try:
        new = new_content(tool, tool_input, old)
    except (KeyError, TypeError, ValueError) as error:
        decide("deny", f"Could not compute the change to {target} ({error}); the edit is refused.")
    sections = split_by_place(target, old.splitlines(), new.splitlines())
    places = list(dict.fromkeys(p for s in sections for p in s["places"]))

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

    added = sum(s["added"] for s in sections)
    removed = sum(s["removed"] for s in sections)
    sha = hashlib.sha256(new.encode("utf-8")).hexdigest()
    now = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", target).strip("-")
    doc = f"{DOC_DIR}/{now.replace(':', '').replace('-', '')}-{slug}-{sha[:8]}.html"
    (root / DOC_DIR).mkdir(parents=True, exist_ok=True)
    write_document(
        root / doc,
        {
            "target": target,
            "created": now,
            "added": added,
            "removed": removed,
            "sections": sections,
            "notes": notes,
            "summary": summary,
            "reason": reason,
            "evidence": evidence,
            "request_line": line,
            "sha256": sha,
        },
    )
    review = {
        "kind": "review",
        "created": now,
        "target": target,
        "request_line": line,
        "document": doc,
        "new_content_sha256": sha,
        "added_lines": added,
        "removed_lines": removed,
        "places": places,
    }
    with (root / LOG).open("a", encoding="utf-8") as log:
        log.write(json.dumps(review, ensure_ascii=False) + "\n")

    def clip(text: str) -> str:
        return text if len(text) <= PROMPT_TEXT_LIMIT else text[:PROMPT_TEXT_LIMIT] + "…"

    shown = "、".join(places[:5]) + (f" ほか {len(places) - 5} か所" if len(places) > 5 else "")
    decide(
        "ask",
        f"保護されたファイル {target} の変更\n"
        f"概要: {clip(summary)}\n"
        f"理由: {clip(reason)}\n"
        f"規模: 追加 {added} 行・削除 {removed} 行、変更箇所 {len(places)} か所（{shown}）\n"
        f"差分全体と説明: {doc}\n"
        f"（{LOG} の {line} 行目の依頼。記録済み）",
    )


if __name__ == "__main__":
    main()
