---
name: install-wrapper
description: "Install, remove, or inspect the NDF relay for Claude Code. 明示指示のみで実行する。Use when setting up or removing the relay that restarts claude at section breaks（ラッパーを入れる・ラッパーを外す・ラッパーの状態）."
argument-hint: "install | uninstall | status"
disable-model-invocation: true
allowed-tools:
  - Bash
---

# ラッパーの導入・取り外し・状態

**ラッパー（中継）を使うかは利用者が決める。** この Skill が、ラッパーの起動の部品を利用者の環境へ置く
唯一のエントリポイントである。SessionStart hook は何も置かない。ラッパーの振る舞いは
`development-workflow` の [references/relay.md](../development-workflow/references/relay.md) にある。

例: ラッパーを初めて入れる。

1. claude の中で `/ndf:install-wrapper` を打つ
2. `ndf self install` が `ndf` を uv で入れ、PATH を足して `claude` 関数を持つシェルの設定を置く
3. 次に開いたシェルで `claude` と打つと、ラッパーを通って claude が起動する。`ndf relay account list` などの
   `ndf` のコマンドも、端末・tmux・Codex から打てる

## 引数

| 引数 | サブコマンド | すること |
| --- | --- | --- |
| 無し・`install` | `install` | `ndf` を入れ、シェルの設定を置く。古いエントリポイントを片付ける。`--dry-run` で、導入・撤去の対象を変えずに予定だけを見られる |
| `uninstall` | `uninstall` | 入れた `ndf` と置いたシェルの設定を消す。利用者が書き足したファイルは消さない |
| `status` | `status` | 入れた `ndf` とシェルの設定の有無と状態を示す。今のセッションがラッパーの直接の子かは `ndf relay notice` の `metrics.inside` で示す。`self status` はシェルの設定と導入の状態を変えない。`ndf` の起動時に依存の環境を用意することがあり（新しいバージョンの初回はキャッシュに仮想環境を作る）、状態を読むために打つ `uv tool list --show-paths`（最大 1 回）はツールの保存先に `.lock` を作ることがある |

それ以外の引数では、この表を示して何もしない。

## 手順

1. **`install`・`uninstall` は、実行の前に次の「変えるもの」を利用者へ示す。** 変えるものだけを先に見たいときは `--dry-run` を付けて打つ。導入・撤去の対象は変えず、予定だけを表示する。ただし `ndf` の起動時には、そのバージョンの依存の仮想環境をキャッシュに用意することがある。`claude` 関数を置かずに入れたいときは `install` に `--no-claude-function` を付ける（そのときの起動は `ndf relay run`）。この指定で入れ直すと、前の導入で NDF が置いた `claude` 関数を外すので、新しいシェルの `claude` はラッパーを通らなくなる（利用者が編集した `ndf.sh` は残す。下の「変えるもの」の注）。このことも実行の前に示す
2. サブコマンドを **1 回だけ** 実行して、結果 JSON の `summary`・`items`・`warnings` と終了コードをそのまま示す。
   `<サブコマンド>` は上の表で決めた値に置き換え、利用者が選んだ `--dry-run`・`--no-claude-function` を後ろに付ける

```bash
command -v ndf >/dev/null 2>&1 || { echo "ndf が PATH に無い" >&2; exit 3; }   # development-workflow/references/scripts-lookup.md
ndf self <サブコマンド>
echo "exit=$?"
```

| 終了コード | 意味 | 伝えること |
| ---: | --- | --- |
| 0 | 置いた・外した・既にそうなっていた | `summary` と `warnings`（PATH の追加が要るなど）のとおり |
| 3 | 前提が無い。何も変えていない | `summary` の理由 |

## 変えるもの

| サブコマンド | 変えるもの | `claude` の起動への影響 |
| --- | --- | --- |
| `install` | uv で `ndf` を入れる。PATH を足す行と `claude` 関数を持つシェルの設定 `ndf.sh` を置き（devbase では `$DEVBASE_SHELLRC_DIR/ndf.sh`、それ以外は `${XDG_CONFIG_HOME:-~/.config}/ndf/ndf.sh`）、devbase 以外の bash・zsh では起動ファイル（bash は `~/.bashrc` とログインシェルの起動ファイル、zsh は `<ZDOTDIR か ~>/.zshrc`）に `ndf.sh` を読む 1 行を足す。古いエントリポイントを片付ける | 新しいシェルの `claude` が `ndf relay run` を通る。`--no-claude-function` で入れ直すと、NDF が置いた `claude` 関数を外し、新しいシェルの `claude` は本物の claude を直接起動する。設定の扱いは環境で変わる（下の注） |
| `uninstall` | 入れた `ndf`・`ndf.sh`・起動ファイルに足した 1 行を消す。古いエントリポイントを片付ける。利用者が書き足したファイルは消さない | 新しいシェルの `claude` は本物の claude を直接起動する |

**注: `--no-claude-function` で入れ直したときのシェルの設定の扱いは、次のとおりである。**

- devbase 以外で、uv の実行ファイルの保存先が以前の `ndf.sh` に頼らずに PATH に入っている場合は、NDF が置いた `ndf.sh` と起動ファイルの読み込み行を外す
- devbase の場合と、以前の `ndf.sh` が PATH を足している場合は、`ndf.sh` を PATH を足すだけの形にして残す
- 利用者が編集した `ndf.sh` は書き換えずに残す。上の 1 つ目の場合、起動ファイルの読み込み行は起動ファイルごとに外す。読み込み行を外せた起動ファイルからは、新しいシェルが `ndf.sh` を読まないので、`claude` 関数も読み込まない。ハードリンクで共有されている、権限で書き換えられないなどで外せなかった読み込み行は `kept` として残り、その起動ファイルからは新しいシェルでも編集済みの `ndf.sh` を読む。結果の `items` で、`ndf.sh` と各起動ファイルの読み込み行の `action`（`removed` か `kept`）をそれぞれ確かめ、使うシェルの `claude` がラッパーを通るかを利用者へ伝える

**片付けで消したものは、`uninstall` でも戻らない。** 片付けは、以前の NDF が置いた起動ファイル（`~/.local/bin/ndf`・`ndf-relay` と、`${CLAUDE_CONFIG_DIR:-~/.claude}/ndf/` の下の複製の `relay.py` など）のうち配った形のままのものを消す。`uninstall` が戻すのは今の `install` が置いたものだけで、旧いバージョンの起動ファイルは復元しない。実行の前に、このことを利用者へ示す。

**devbase では `~/.claude` が同じアカウントグループのコンテナで共有される。** `install` と
`uninstall` の効果は、同じグループの全コンテナに及ぶ。共有の `relay.py` を片付けで消すと、移行していない同じグループのコンテナでも
以前の `ndf`・`ndf-relay` が動かなくなる。そのコンテナでは、更新後の Claude Code のセッションで `/ndf:install-wrapper` を打って移行する。実行の前に、このことも利用者へ示す。
