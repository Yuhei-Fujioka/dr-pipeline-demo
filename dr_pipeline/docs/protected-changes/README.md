# 保護されたファイルの変更文書

保護されたファイル（`.claude/hooks/`、`tests/acceptance/`、`docs/acceptance-criteria.json`）の変更を人に承認してもらう前に、hook（`.claude/hooks/guard-protected.py`）が作る文書です。各文書と変更依頼の対応は、`docs/protected-change-requests.jsonl` の記録（`kind: "review"`）にあります。

## 規則が変わる前に作られた文書

`20261222T004708Z-docs-acceptance-criteria-json-9567c646.html` は、受け入れ基準のファイルを作ったときの文書です。当時の hook は、1 回の変更を 1 つの文書にまとめていたため、AC-1〜AC-10 とファイル冒頭が 1 つの文書に入っています。

2026-12-22 以降は、受け入れ基準と受け入れテストの文書は AC ごとに分けて作り、関係のない複数の AC を 1 つの文書にまとめることは禁止しています。この文書は、承認の時点で作られた記録としての意味を保つため、人の判断で作り直さずに残しています。
