# Claude Code の推奨事項と、このリポジトリの対応

Claude Code の設定 (CLAUDE.md、`.claude/`、`REVIEW.md`、`scripts/check.sh` など) を作るときと見直すときに参照する。設定のファイルを触ると、`.claude/rules/claude-code-setup.md` がこの文書を案内する。見直しの手順は `review-claude-setup` skill にある。

- 最後に照合した日: 2026-12-28 (Claude Code 2.1.358、Opus 5.6)

## 出典

| 略号 | 出典 | 位置づけ |
|---|---|---|
| R | [Rethinking Claude Code best practices](https://claude.dev/blog/rethinking-claude-code-best-practices/) (Lydia Hallie、2026-12-16) | 主な基準 |
| D | 公式文書: [memory](https://code.claude.com/docs/en/memory)、[skills](https://code.claude.com/docs/en/skills)、[best-practices](https://code.claude.com/docs/en/best-practices) | 仕様の確認。R や C と食い違うときは D に従う |
| C | [shanraisshan/claude-code-best-practice](https://github.com/shanraisshan/claude-code-best-practice) | 個人が集めた資料。R と D にない工夫を探すときの補助 |

出典の推奨より、人がこのリポジトリで決めたこと (CLAUDE.md の「人が決定」) を優先する。食い違いは下の「意図して変えている点」に理由を書く。

## 基本の考え方 (R)

プロンプトで毎回指示するのではなく、環境に仕事をさせる。何かを足すときは、次の順で置き場所を選ぶ。

| 内容 | 置き場所 | 理由 |
|---|---|---|
| コードを読めば分かること、一般的な心得 | 書かない | 毎回読み込まれるのに、結果が変わらない |
| 例外なく守らせること | deny / ask の規則、hook、`check.sh` | 文章の指示は守られる保証がない |
| 毎回の会話で必要で、コードから分からないこと | CLAUDE.md (理由も書く。目安は 200 行未満) | いつも読み込まれる |
| 特定のファイルを触るときだけ必要なこと | `.claude/rules/*.md` に `paths:` を付ける | 該当するファイルを触るまで読み込まれない |
| 手順 | `.claude/skills/<名前>/SKILL.md` | 使うときだけ本文が読み込まれる |

## 対応状況

### 対応済み

| 推奨 | 出典 | このリポジトリ |
|---|---|---|
| CLAUDE.md は 200 行未満にし、守らせる理由も書く | D, R | 106 行。判断には理由と決めた日を付けている |
| auto mode を使い、取り消せない操作は deny にする | R | 患者データの読み取り、`git --hard`、`git clean` などを deny (不足は下の「未対応」) |
| 受け入れテストを実装より先に決め、保護する | R | `tests/acceptance/` と `docs/acceptance-criteria.json` |
| 検査を 1 つのスクリプトにまとめ、2 分以内に収める | R | `scripts/check.sh` (約 2 秒) |
| 新しく clone した環境で検査が通る | R | 通る (2026-12-28、コミットされる分だけの写しで確認) |
| 失敗したら Stop hook が終了を止め、回数に上限を置く | R | `on-stop.sh` (上限 3 回) |
| 動作確認の skill を置く | R | `verify` |
| 実装と別の Claude がレビューし、基準を `REVIEW.md` に短く書く | R | `reviewer` agent、`/code-review` |
| Python は編集の直後に自動で整形する | C | `ruff.sh` |
| 同じ失敗を記録し、仕組みに変える | R (マージ済み PR から探す) | PR がないので、`docs/human-intervention-log.md` で代える |

### 未対応 (採否は人が決める)

| 推奨 | 出典 | 今の状態と、必要な作業 |
|---|---|---|
| 新しいモデルに移ったら `/doctor prompt-audit` を実行する | R, D | 2026-12-28 に Opus 5.6 へ移ったが、まだ実行していない |
| 手順は CLAUDE.md から skill か規則へ移す | D, R | CLAUDE.md の文字数の約 6 割が、保護されたファイルを変える手順と承認の求め方。`paths:` 付きの規則へ移せる |
| CI でも `check.sh` を実行し、マージの条件にする | R | `.github/` がない。`check.sh` のコメントは CI で実行すると書いている。リモートと最初のコミットも、まだない |
| CODEOWNERS とブランチの規則で、設定と受け入れテストに人のレビューを必須にする | R | GitHub に置いてから。書き込みごとの承認を減らす手段にもなる。非公開のリポジトリでは、無料プランだと使えない (2026-12-28 に料金表とプランの説明で確認) |
| マージは、ブランチ保護と、承認する人が最後に決める | D, R | コミットは Claude に任せ、main への取り込みは人が承認する (`docs/worktrees.md`) |
| 並行の作業を worktree で分ける | D | 会話の途中での移動、サブエージェントの `isolation: worktree`、`scripts/worktree.sh` で使う。`claude -w` は、サブフォルダーの設定を読まないため使わない (`docs/worktrees.md`) |
| `git restore`、`git stash drop`、`gh api *merge*` も deny にする | R | `settings.json` は変更禁止なので、`proposals/` に案を作り、人が反映する |
| sandbox を有効にする | R | 未設定。Read の deny は、Python などで患者データを読むことまでは止められない。必要な `bwrap` と `socat` は入っている |
| 影響の大きさで、人のレビューの重さを変える | R | hook の変更について、2026-12-28 に案を示した。返事待ち |

### 意図して変えている点

| 推奨 | 出典 | このリポジトリの決まりと理由 |
|---|---|---|
| 受け入れテストと hook は deny にする | R | 承認制 (ask)。誤りを直す経路が要るため (人が決定、2026-12-21) |
| `verify` は、テスト用のデータだけで動くようにする | R | 公開デモ版で実行し、集計値だけを読む。実際の形のデータで動くことを確かめるため。`check.sh` はダミーデータだけで動く |
| 作業をクラウドの複数の会話 (Projects のスレッド) に分ける | R | 使わない。スレッドは `.claude/settings.json` を読まず、患者データの deny と hook が働かない。実 MIMIC-IV は外部に出せない |

## 見直す時期

- 新しいモデルに移ったとき、Claude Code を大きく更新したとき。
- 同じ種類の行が `docs/human-intervention-log.md` に 2 回以上たまったとき。
- 段階が変わるとき (100GB 以上の加工に移る、GitHub に置く、ほかの人が加わる)。
