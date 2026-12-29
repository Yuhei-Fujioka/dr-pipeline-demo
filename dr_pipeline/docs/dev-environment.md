# 開発環境

コンテナの設定は `/workspace/.devcontainer/devcontainer.json`。コンテナの中からは読み取り専用で、変えるのは人。

## 始め方

```
cd /workspace/dr_pipeline
bash scripts/setup-dev-env.sh     # コンテナを作り直した後に 1 回
claude
```

**Claude は必ず `/workspace/dr_pipeline` で始める**。`/workspace` (git のルート) で始めると、`dr_pipeline/.claude/` の権限の規則 (患者データの読み取り禁止など)、hook、skill と、`CLAUDE.md` が読み込まれない (2026-12-28 に確認)。初回に、フォルダーを信頼するかを聞かれたら承認する。

Mac から始めるときは、リポジトリのルート (`.devcontainer/` がある場所) で次を実行する。始まるフォルダーは、`devcontainer.json` の `workspaceFolder` で決まる。

```
devcontainer exec --workspace-folder . claude              # 新しい会話
devcontainer exec --workspace-folder . claude --continue   # 直前の会話の続き
```

`--continue` が探すのは、**始めたフォルダーで行った会話だけ**。`workspaceFolder` を変えた直後は、会話の記録が残っていても `No conversation found to continue` で終わる (2026-12-28 に発生)。新しい会話を始めれば、次からは使える。前のフォルダーの会話を続けるときは、記録のファイルを指定する (`claude --resume /home/vscode/.claude/projects/<フォルダー名>/<会話の id>.jsonl`)。

コンテナを作り直すときは `devcontainer up --workspace-folder . --remove-existing-container`。`--remove-existing-container` を付けないと、既にあるコンテナがそのまま使われ、`postCreateCommand` は実行されない。作り直されたかは、コンテナの中の `ps -o lstart= -p 1` (コンテナの起動時刻) で分かる。

## 何がどこに残るか

| もの | 場所 | 作り直した後 |
|---|---|---|
| ソース、文書、データ (`data/`)、`.venv` | Mac のフォルダー (`/workspace` に接続) | 残る |
| Claude Code の設定、会話の記録、Memory | Docker Volume (`/home/vscode/.claude`) | 残る。Memory は git のリポジトリごとなので、`/workspace` と `dr_pipeline` のどちらで始めても同じ |
| Claude Code 本体 | コンテナ | `postCreateCommand` が入れ直す |
| `uv`、`gh` | コンテナ (`~/.local/bin`) | 消える。`scripts/setup-dev-env.sh` が入れ直す |
| GitHub のサインイン情報 (`gh`)、push 用の鍵 | Docker Volume (`/home/vscode/.claude/gh`、`/home/vscode/.claude/github-deploy`) | 残る |
| `jq`、`git`、`curl`、Python 3.12 など | コンテナのイメージ | イメージに含まれる |

## 依存関係の決まり

- root 権限は使わない。足りない道具は Agent が `~/.local/bin` などに入れ、同じ変更で `scripts/setup-dev-env.sh` に足す (版を固定し、チェックサムを確かめる)。
- Python のパッケージは `uv add` で足し、`pyproject.toml` と `uv.lock` で管理する。
- micromamba は、今は要る道具がないので入れていない。Python 以外の道具が要るときに、上と同じ方法で足す (`MAMBA_ROOT_PREFIX` は設定済み)。
- `.venv` は作った場所の絶対パスを含むため、フォルダーを移すと動かない。`setup-dev-env.sh` が見つけて作り直す。

## git

- リポジトリのルートは `/workspace`。`.gitignore` はそこに 1 つだけ置く。
- コミット、worktree、push、pull request の作成は Claude に任せ、main への取り込みは人が GitHub の画面で行う (`docs/worktrees.md`)。
- コミットのメールアドレスは GitHub の no-reply アドレスにする (`.claude/settings.json` の `env`)。リポジトリは公開なので、個人のアドレスを載せないため。Merge で作られるコミットには、GitHub の Settings → Emails の「Keep my email addresses private」が効く。
- push の認証は deploy key (このリポジトリだけに使える SSH の鍵) を使う。`proposals/2026-12-29-github/apply.sh` が作り、秘密鍵は Docker Volume の `/home/vscode/.claude/github-deploy/` に置く。コンテナを作り直しても残る。Claude に使わせる設定は `.claude/settings.json` の `env` (`GIT_SSH_COMMAND` など)。
  - 選んだ理由 (2026-12-29 に GitHub の文書を確認): 1 つのリポジトリだけに絞れ、期限がなく、秘密鍵を人が扱わずに済む。期限がないので、使わなくなったら GitHub の Settings → Deploy keys で消す。**リポジトリを消す前にも、先に消す**。登録が残ると、同じ鍵を新しいリポジトリに登録できない (2026-12-29 に発生)。
  - 鍵の作成・差し替え・削除は人が行う。Claude は、必要なときに理由とコマンドを示す。
  - GitHub App は、GitHub が長く続く連携に勧める方法。1 時間で切れる token を使えるが、それを作る秘密鍵を結局コンテナに置き、準備も多い。複数のリポジトリで Agent を動かすようになったら検討する。
  - fine-grained token は期限の更新が要り、値を人が貼り付ける。classic token は、アクセスできる全リポジトリに効くので使わない。
- pull request と CI の結果の確認には `gh` を使い、人のアカウントでサインインする (人が決定、2026-12-29)。会話とは別のターミナルで行う (コードが会話に残らないように)。サインインは人の全リポジトリに効くため、`.claude/hooks/guard-github.py` が、このリポジトリの許可した操作だけに限る。
