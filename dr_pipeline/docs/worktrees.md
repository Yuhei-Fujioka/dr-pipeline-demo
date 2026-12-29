# worktree を使った開発

worktree は、同じリポジトリの別のブランチを、別のフォルダーに同時に取り出す git の機能。複数の Claude に別々の作業を並行で任せても、互いのファイルを上書きしない。公式文書: https://code.claude.com/docs/ja/worktrees

**worktree の作成、コミット、pull request の作成、CI の確認、片付けは Claude とスクリプトがコンテナの中で行い、人は GitHub の画面で差分を見て Merge を押す**。履歴は `/workspace/.git` の 1 か所だけにあり、Mac とコンテナで別々に管理するものはない。

## 最初に 1 回だけ (人が Mac で行う。2026-12-29 に反映済み)

リポジトリのルートで次を実行した。

```
bash dr_pipeline/proposals/2026-12-28-worktrees/apply.sh
devcontainer up --workspace-folder . --remove-existing-container
```

- `.git` を書き込み可にする。`.git/config` と `.git/hooks` は読み取り専用のままにする。ここに書かれたコマンドは、Mac で git を使ったときに Mac で実行されるため。間接的に設定を差し替える方法までは防げないので、信頼できるリポジトリだけで使う。
- 権限の規則に、下の表の承認と禁止、`/workspace` 全体に効く患者データの読み取り禁止を足す。今の規則は始めたフォルダーの中だけに効き、worktree から元のフォルダーの `data/processed` を読める。
- コミットの名前とメールアドレスを、Mac の git の設定から `.git/config` に写す。

コミットが 1 つもないと worktree は作れないため、続けて最初のコミットを Claude が作った。

## 使い方

```
bash scripts/worktree.sh fix-splits                                               # コンテナの中の dr_pipeline/ で
devcontainer exec --workspace-folder . bash scripts/worktree.sh fix-splits        # Mac から直接
```

スクリプトが `.claude/worktrees/fix-splits/` とブランチ `worktree-fix-splits` を作り、その中の `dr_pipeline/` で Claude を始める。Claude を終えたとき、取り込みが済み、失われるものがなければ、worktree とブランチを消す。残したときは理由と再開のコマンドを表示する。

- **`claude -w` は使わない**。worktree のルートで始まり、その下の `dr_pipeline/.claude/` の権限の規則と hook が読み込まれない。`WorktreeCreate` hook で `dr_pipeline/` を返す方法は、Claude Code が拒否する。
- **会話の途中で移る** (「worktree で作業して」と頼む) のと、**サブエージェントの `isolation: worktree`** も使える。どちらも worktree のルートで始まるので、コマンドは `dr_pipeline/` で実行する。元のフォルダーの権限の規則はそのまま効く。hook は、変更するファイルの場所 (`guard-protected.py`) と今いる場所 (`on-stop.sh`) から、どの worktree かを判断する (2026-12-29 に修正)。
  - サブエージェントの終了時の検査は、`settings.json` に `SubagentStop` の登録があるときに動く。
  - サブエージェントは、保護されたファイルを変更できない。提案を人に見せて返事を待つ手順を踏めないため。
  - 変更のある worktree は残る。取り込んだ後に `git worktree remove` と `git branch -d` で消す。
- 出発点は、元のフォルダーの今のコミット。コミットしていない変更は入らない。
- テストと `scripts/check.sh` はそのまま動く。`.venv` は worktree ごとに自動で作られる (約 150MB)。
- データセットを作る作業では、最初に `bash scripts/link-worktree-data.sh` を実行する。入力 (`data/raw`、`data/interim`) を元のフォルダーと共有する。出力 (`data/processed`) は、並行した作業が上書きしあわないように共有しない。
- Mac では、main とブランチの履歴や差分は見られる (`git diff main...worktree-fix-splits`)。worktree のフォルダーの中で git を使うのはコンテナの中だけ。Mac で `git worktree prune` を実行しない (コンテナのパスが見つからず、登録が消える)。

### 確かめたこと (2026-12-28〜29、Claude Code 2.1.358、コンテナの中、データを含まない写し)

- `scripts/worktree.sh` の作成、再開、片付けと、失われるものがあるときに残すこと (代役の `claude` で確認)。2 つの worktree で `scripts/check.sh` が同時に通ること。作成からマージ、削除まで、`.git/config` と `.git/hooks` に書き込まないこと。
- `claude -p -w` をサブフォルダーから始めると、サブフォルダーの hook は動かなかった。worktree のサブフォルダーで始めると、hook も読み取りの拒否も効いた。絶対パスの規則を足すと、元のフォルダーと別の worktree の読み取りも拒否された。
- コンテナの作り直しの後、`.git` に書き込め、`.git/config` と `.git/hooks` は読み取り専用だった。
- 作り直した後のコンテナで、`scripts/worktree.sh` から本物の Claude (`-p`) を起動し、`ruff.sh` と `on-stop.sh` が worktree のファイルを対象に動いた (2026-12-29)。終了後に worktree とブランチも消えた。ブランチを消すとき `could not write config file .git/config` と表示されるが、`.git/config` が読み取り専用のためで、削除は成功する。
- hook の修正の後、本物の Claude (`-p`、データを含まない写し) で、途中で移動した会話 1 つと並列のサブエージェント 2 つを動かした。保護されたファイルの変更と患者データ (ダミー) の読み取りは拒否され、終了時の検査は、それぞれの worktree の誤りを見つけて止めた。裏で並列に動かしても同じ (2026-12-29)。
- CI と main の規則を反映した後 (2026-12-29)、main の CI が成功し、GitHub で main の規則が有効になっていた。`gh` でほかのリポジトリを見る操作は、`guard-github.py` が止めた。`echo` の引数に `GH_REPO=…` と書いただけのコマンドも止める (誤検知)。
- 確かめていないこと: 対話での起動、足した Bash の規則の動作。

## Claude に任せる操作

分け方の基準は、その操作が worktree の外に影響するかと、元に戻せるか。両社とも、git の操作ごとの権限の一覧は公開していない。下の表は、両社の文書にある既定の動作と危険の説明をもとに、このリポジトリ向けに決めた案。

| 操作 | 権限 | 理由 |
|---|---|---|
| worktree を作る、中のファイルを編集する、テストする | 自由 | 影響が worktree の中に収まる |
| ブランチを作る、コミットする | 自由 | 元に戻せる |
| main の変更を作業ブランチに取り込む、衝突を直す | 自由 | 元に戻せる。保護されたファイルで衝突したら、人が決める |
| 変更の残っていない worktree と、取り込み済みのブランチの削除 | 自由 | 残っている変更があれば git が止める |
| pull request の作成と更新、CI の結果の確認と再実行 | 自由 | main は変わらない。閉じれば元に戻せる |
| main への取り込み (Merge) | 人だけ | 全員の出発点が変わる。Claude の `gh pr merge` は規則と hook が止める |
| main への直接の push | 禁止 | GitHub の規則も拒否する。検査とレビューを飛ばせるため |
| `.github/` の変更 (CI と main の規則) | 承認 | 検査を減らせる |
| ほかのリポジトリへの `gh`、リポジトリの設定・鍵・secret の変更 | 禁止 | `gh` は人のアカウントで動くため、`guard-github.py` が止める |
| 変更の残る worktree や、取り込んでいないブランチの削除 (`--force`、`git branch -D`) | 承認 | 作業が消える |
| `git restore`、`git stash drop`、`git stash clear` | 承認 | コミットしていない変更が消える |
| 作業ブランチの push | 自由 | 強制 push を禁止しているので、履歴は消えない |
| リモートのブランチの削除、`--no-verify` | 承認 | 他の人の作業が消える。検査を飛ばせる |
| 強制 push、`git reset --hard`、`git clean`、`git checkout --` | 禁止 | 履歴やコミットしていない変更が消える |
| `git add -f` | 禁止 | `.gitignore` を無視して患者データをコミットできる |

規則の限界: 権限の規則はコマンドの文字列を見るだけなので、書き方を変えるとすり抜ける。main は GitHub の規則 (ruleset) が守る。この規則は、無料のプランでは公開のリポジトリだけで使える。

### 流れ

1. Claude が worktree で変更し、`scripts/check.sh` と、別の Claude のレビュー (`reviewer` か `/code-review`) を通して、コミットする。
2. Claude がブランチを push し、pull request を作る。本文に、目的、確かめたことと結果、確かめていないこと、保護されたファイルの変更の有無を書く。
   ```
   git push origin worktree-<名前>
   gh pr create --base main --head worktree-<名前> --title "…" --body "…"
   ```
3. CI が動く。Claude が結果を待ち、失敗したら記録を見て直し、同じブランチに push する。3 回直しても通らなければ、状況を人に示して止まる。
   ```
   gh pr checks <番号> --watch
   gh run view <run の番号> --log-failed
   ```
4. CI が通ったら、Claude が URL を示す。人が差分を見て、**Merge** を押す。直してほしい点は、pull request のコメントか会話で伝える。
5. main でも CI が動く (並行した作業を合わせた結果を確かめるため)。人から「マージした」と聞いたら、Claude が元のフォルダーで `git pull --ff-only origin main` を実行し、main の CI の結果を確かめ、worktree とブランチを消す。`scripts/worktree.sh` で始めた会話では、Claude を終えたときにスクリプトが main を更新して片付ける。

### CI と main の規則

- CI は `.github/workflows/ci.yml`。手元と同じ `scripts/setup-dev-env.sh` と `scripts/check.sh` を、pull request ごとと main で動かす。検査を足すときは `check.sh` に足せば、手元と CI の両方に効く。外部の action は checkout だけで、コミットの SHA で固定する。権限は読み取りだけで、secret は使わない。
- main の規則は `.github/rulesets/main.json`。pull request が必須、CI のジョブ `check` の合格が必須、強制 push と削除は禁止、例外なし (管理者も)。GitHub の設定が実体で、ファイルを変えても自動では反映されない。変えるときは、Settings → Rules → Rulesets も人が直す。
- 必要な承認は 0 件。自分の pull request は自分で承認できず、1 人では 1 件以上にするとマージできなくなるため。2 人目が加わったら `required_approving_review_count` を 1 にする。
- 患者データや論文など、`.gitignore` にあるファイルが git に入っていれば、`check.sh` が失敗する。ただし push した時点で公開されるので、push の前に手元で通すことが前提。

### 根拠 (2026-12-28 に確認、29 日に追加)

| 論点 | Anthropic | OpenAI |
|---|---|---|
| 作業フォルダーの中の編集 | 自動で許可 [A1] | 自動で許可 [O1] |
| worktree の作成 | Claude Code が作り、変更がなければ消す [A2] | Codex が作る [O6] |
| `.git` への書き込み | 保護されたパス。auto mode では自動判定に回る [A1]。Dev Container のページは、ワークスペースを書き込み可でつなぐ前提で、`.git` の読み取り専用には触れていない [A4] | 既定で読み取り専用。worktree の実体の `.git` も含む [O1] |
| Dev Container | 信頼できるリポジトリだけで使い、様子を見る [A4] | 同じ [O1] |
| 作業フォルダーの外の編集 | worktree の会話からは、元のフォルダーの編集を止める [A2] | 承認が要る [O1] |
| push、pull request の作成 | auto mode では、main も含めて自動で許可。止めたければ規則を足す [A1] | ネットワークが既定で切れているため、承認が要ると読める (推測) [O1] |
| 強制 push、変更を捨てる操作 | auto mode が既定で止める [A1] | 取り返しのつかない操作は止める [O2]。git の個別の操作は書かれていない |
| マージ | 人が承認していないものは、auto mode が既定で止める [A1]。最後はブランチ保護と人が決める [A3] | 手引きでは、最終レビューとマージは人が担う [O3]。自社の一例では Agent がマージするが、一般化できないとしている [O4] |
| 権限の広げ方 | 決まりは文章でなく規則で守らせる [A1] | 狭く始め、必要が分かってから広げる [O5] |

- A1 https://code.claude.com/docs/en/permission-modes 、A2 https://code.claude.com/docs/en/worktrees 、A3 https://code.claude.com/docs/en/best-practices
- O1 https://learn.chatgpt.com/docs/agent-approvals-security 、O2 https://learn.chatgpt.com/docs/sandboxing/auto-review 、O3 https://learn.chatgpt.com/guides/build-ai-native-engineering-team 、O4 https://openai.com/index/harness-engineering/ 、O5 https://learn.chatgpt.com/guides/best-practices
- 追加: A4 https://code.claude.com/docs/en/devcontainer 、O6 https://learn.chatgpt.com/docs/environments/git-worktrees
