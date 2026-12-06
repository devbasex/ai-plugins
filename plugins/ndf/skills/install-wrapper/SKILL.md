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

**前提: uv があり、Claude Code か Codex に NDF のプラグインを入れて有効にしてある。** 端末で打つ `ndf` の実体は
ランチャー（起動のたびに有効な導入済みのプラグインを探し、その `bin/ndf` を呼ぶだけの小さなプログラム）である。
プラグインが無いと、ランチャーは終了コード 3 と「導入済みの NDF のプラグインが見つからない」の 1 行で止まる。その場合は、
先に Claude Code か Codex にプラグインを入れるよう利用者へ案内する。

## 引数

| 引数 | サブコマンド | すること |
| --- | --- | --- |
| 無し・`install` | `install` | `ndf` を入れ、シェルの設定を置く。古いエントリポイントを片付ける。`--dry-run` で変える前の表示だけを見られる |
| `uninstall` | `uninstall` | 入れた `ndf` と置いたシェルの設定を消す。利用者が書き足したファイルは消さない |
| `status` | `status` | 入れた `ndf` とシェルの設定の有無と状態を示す。今のセッションがラッパーの直接の子かは `ndf relay notice` の `metrics.inside` で示す。`self status` はシェルの設定と導入の状態を変えない。`ndf` の起動時に依存の環境を用意することがあり（新しいバージョンの初回はキャッシュに仮想環境を作る）、状態を読むために打つ `uv tool list --show-paths`（最大 1 回）はツールの保存先に `.lock` を作ることがある |

それ以外の引数では、この表を示して何もしない。

## 手順

`ndf` が入っていない環境で `ndf` を入れるところから、`claude` でラッパーの中の claude を起動するまでを、次の順に進める。
`uninstall` は、手順 1 の 3 点を示してから実行する。`status` は何も示さずに実行する。どちらも手順 2 のエントリポイントで、
`install` の部分を `uninstall` か `status` に替えて打つ。撤去の打ち直しは手順 6 にある。

1. **`install`・`uninstall` は、実行の前に、選んだ操作が利用者のシェルの設定をどう変えるかを、次の 3 点で示す。**
   利用者が `/ndf:install-wrapper` を打ったことを同意とし、確認の質問は挟まない
   - **シェルの設定に行うこと:** 選んだ操作・オプション・今の環境に当てはまるものだけを示す。通常の導入（`--no-claude-function` を
     付けない `install`）と撤去は、下の表の当てはまる欄を示す。`--no-claude-function` を付けた `install`（関数なしの導入）は、
     表の導入の欄を示さない。関数なしの導入も、環境に応じて次のどれかを行うので、当てはまるものを対象のパスとともに実行の前に示す
     - devbase: PATH を足す行だけの `ndf.sh` を `$DEVBASE_SHELLRC_DIR/ndf.sh` に新しく置くか、前の導入が置いたものを置き換える。起動ファイルは変えない
     - devbase 以外では、NDF の実行ファイルの保存先が PATH に入っているかを、前の導入の `ndf.sh` が足した分を除いて判断する。
       前の `ndf.sh` を外しても PATH が保たれる場合だけ撤去するためである。そのため、導入済みのシェルで PATH に保存先が
       見えるだけでは、撤去の場合とは決まらない。前の `ndf.sh` が足した分の見分け方は、環境変数のコントラクト
       （[`contracts/domains/env.json`](../../contracts/domains/env.json) の `NDF_SELF_PATH`）にある
     - devbase 以外で、実行ファイルの保存先が、前の導入の `ndf.sh` に頼らず PATH に入っている場合: NDF が置いた設定を外す。
       前の導入が置いた `ndf.sh` と、起動ファイルの読み込みの 1 行である
     - devbase 以外の bash・zsh で、実行ファイルの保存先が PATH に入っていないか、前の `ndf.sh` が足した PATH だけで見つかる場合:
       PATH を保つために、PATH を足す行だけの `ndf.sh` を `${XDG_CONFIG_HOME:-~/.config}/ndf/` に用意し、起動ファイル
       （通常の導入の欄と同じもの）から読み込ませる。どの変更も `ndf self install` の判定を通った場合だけ行うので、
       実行の前には、`ndf.sh` の新規作成・置き換えと起動ファイルへの読み込み行の追加を、それぞれ判定を通った場合の変更として示す
       - `ndf.sh`: 無ければ新しく置く。前の導入が置いたもので内容が違えば、関数の無い形で置き直す。今回と同じ内容なら書き換えない。
         新しく置くか置き直すか、そのまま新しく読み込ませてよいかは、`ndf self install` が判定する。判定を通らなければ
         `ndf.sh` は `kept` になり、読み込み行の追加も、手で足す案内も行わない
       - 起動ファイル: `ndf.sh` が判定を通った場合だけ、読み込み行が無く、`ndf self install` が変更できると判定したものに足す
         （bash から zsh に替えて入れ直したときの `.zshrc` など）
       - 結果の読み方: 必要な設定が既にそろっていればファイルを書き換えず、結果には `placed` が出る。そのため `placed` だけでは
         今回書き込んだとは言えない。`ndf self install` が必要な変更を見送った場合は、該当する項目に `kept` と理由が出る。
         そのときは新しいシェルでも PATH が通らないことがある（手順 3）
     - devbase 以外のほかのシェル（fish など）で、実行ファイルの保存先が PATH に入っていないか、前の `ndf.sh` が足した PATH だけで見つかる場合:
       前の導入が置いた NDF の `ndf.sh` があれば、関数の無い形に置き直す。無ければ何も置かない
     - どの操作でも、利用者が書き足した `ndf.sh` と、起動ファイルのほかの行は残す
     - 10.x の `ndf-relay.sh` は、配った形のままで、10.x のラッパーが動いていなければ消す。書き足したものと、10.x の
       ラッパーが動いている間のものは残す。残したときは、結果の `items` の `kept` の理由を利用者へ示す

     | 操作 | devbase（`$DEVBASE_SHELLRC_DIR` がある） | devbase 以外 |
     | --- | --- | --- |
     | 通常の導入（`install`） | `ndf.sh`（PATH を足す 4 行と `claude` 関数）を、シェルの設定のディレクトリ（`$DEVBASE_SHELLRC_DIR`）に置く。起動ファイルは変えない | `ndf.sh` を `${XDG_CONFIG_HOME:-~/.config}/ndf/` に置き、bash なら `~/.bashrc` とログインシェルの起動ファイル、zsh なら `.zshrc` に、`ndf.sh` を読む 1 行を足す。fish などほかのシェルには何も置かず、PATH の足し方を案内する。以後、端末で打つ `claude` は `ndf relay run` を通る |
     | 撤去（`uninstall`） | NDF が置いた `ndf.sh` をシェルの設定のディレクトリから外す | NDF が置いた `ndf.sh` と、起動ファイルに足した読み込みの 1 行を外す。以後、端末で打つ `claude` は本物の claude を直接起動する |

   - **先に見る・選ぶ方法:** `--dry-run` を付けると、変えるパス・操作・置く中身を先に見られる（シェルの設定などの
     利用者の環境は変えない。ただし、本体を動かす仮想環境が無ければ作り、PATH にもキャッシュにも `uv` が無ければ
     `uv` の公式インストーラを取得する。そのため、オフラインでは `uv` と依存がそろっている必要がある）。
     `--no-claude-function` を付けると `claude` 関数を置かずに入れ、前に置いた関数も消す（そのときの起動は `ndf relay run`）
   - **戻せる範囲:** 導入で置いた `ndf.sh`・起動ファイルの 1 行・入れた `ndf` は `ndf self uninstall` で消える。撤去が
     成功すると端末の `ndf` も消えるので、撤去を取り消すには、手順 2a または 2b の有効なプラグインから `self install` を
     実行し、今の環境に合わせた設定を作り直す。入れ直しは、引数が無ければ `claude` 関数を置く。以前に `--no-claude-function` を
     指定していた場合は、今回も付ける。導入と撤去のどちらでも、
     片付けで消した 10.x の `ndf-relay.sh`・`shellrc` と、以前の NDF が置いた起動ファイルは戻らない（下の「片付けで消したもの」）
2. **エントリポイントは始める場所で 1 つだけ選ぶ**（2a と 2b を順に両方は打たない）。どちらも `uv tool install` は `ndf self install` の
   中で 1 回だけ走り、入れる保存先は `ndf self uninstall` が見る保存先と同じになる。サブコマンドは **1 回だけ** 実行し、
   結果 JSON の `summary`・`items`・`warnings` と終了コードをそのまま示す。利用者が選んだ `--dry-run`・`--no-claude-function` を
   後ろに付ける。**手順 3 へ進むのは、`--dry-run` を付けない `install` が終了コード 0 で終わったときだけである。** そのときの
   `summary` には入れた `ndf` のパスが出る。`--dry-run` を付けた `install`（終了コード 0 でも何も入っていない）・`uninstall`・
   `status`、および終了コードが 0 でないときは、結果を示して終える
   - **2a. Claude Code の中から始めるとき:** プラグインの `bin/ndf` が PATH にあるので、`ndf self <サブコマンド>` の 1 行で済む

     ```bash
     command -v ndf >/dev/null 2>&1 || { echo "ndf が PATH に無い（手順 2b へ）" >&2; exit 3; }   # development-workflow/references/scripts-lookup.md
     ndf self <サブコマンド>
     echo "exit=$?"
     ```

   - **2b. セッションの中で `ndf` が PATH に無いとき（Codex など）か、PATH の `ndf` が `self` の無い旧版を呼ぶとき:** この手順書を読み込んだプラグインのディレクトリの
     ランチャーのファイルを、Python 3.11 以上で直に打つ。プラグインのディレクトリは、この `SKILL.md` のあるディレクトリ
     （`<プラグインのディレクトリ>/skills/install-wrapper`）の 2 つ上である。Claude Code と Codex は有効にしたプラグインの
     Skill だけを読み込むので、打つランチャーは有効な導入のものに決まる。実際に入れるのは、ランチャーが選んだ有効な
     導入済みのプラグイン（今の作業場所に当てはまり、`bin/ndf` が実行でき、バージョンの最も大きいもの）で、その `bin/ndf` が
     `ndf self install` を動かし、その導入の `cli/` をローカルのパスとして入れる。有効な導入が 1 つも無ければ、終了コード 3 と
     「導入済みの NDF のプラグインが見つからない」の 1 行で止まる

     プラグインのディレクトリの絶対パスは、変数 `plugin_dir` に入れてから打つ。導入先のパスに空白があっても 1 つの
     引数として渡るように、ランチャーのパスはどの例でも `"$plugin_dir/cli/src/ndf_cli/__init__.py"` と二重引用符で囲む。
     次の 2 つの例は導入（`self install`）である。撤去と状態の確かめでは、末尾の `install` を `uninstall` か `status` に替える。

     ```bash
     plugin_dir='<プラグインのディレクトリの絶対パス>'
     python3 -I "$plugin_dir/cli/src/ndf_cli/__init__.py" self install
     echo "exit=$?"
     ```

     `python3` が 3.11 より古い環境（`tomllib` が無い）では、同じ `plugin_dir` を使い、uv の管理の Python で打つ。

     ```bash
     uv run --no-project --python '>=3.11' python -I "$plugin_dir/cli/src/ndf_cli/__init__.py" self install
     echo "exit=$?"
     ```

     git の URL から入れる方法と、導入の記録（`installed_plugins.json`）や Codex のキャッシュから別のディレクトリを探して
     指す方法は使わない。そこには無効にした導入も並び、指したディレクトリのランチャーのコードは、有効かを確かめる前に動く。
     そのディレクトリの `bin/ndf` も直に打たない
3. **PATH と `claude` 関数は新しいシェルから効く。** 今のシェルでは、結果の `summary` に出た `ndf` の絶対パスで以降の手順を
   打つ。新しいシェルでも効かないのは、bash と zsh 以外のシェルで `ndf.sh` を置かなかったとき（`warnings` に、実行ファイルの
   保存先をそのシェルの方法で PATH に足すことと `ndf` の絶対パスが出る。`claude` 関数は使えないので `ndf relay run` で起動する）と、
   利用者が置いたマーカーの無いか書き足した `ndf.sh` があり、NDF が書かなかったとき（`items` に `ndf.sh` の `kept` が出る）である。
   以下の手順の `ndf` は、効かないときはこの絶対パスに読み替える
4. **新しいシェルで `ndf --version` を打って確かめてから起動する。** `claude` 関数が `ndf relay run` へ渡す場合は `claude` で
   起動する。関数が使えない場合（`--no-claude-function` で入れたとき・手順 3 の bash と zsh 以外のシェル）は `ndf relay run` で
   起動する。PATH が通っていなければ、手順 3 のとおり結果に出た `ndf` の絶対パスを使う
5. **同じアカウントグループのほかのコンテナ:** 11.x の古い導入が `~/.local/bin` に置いた `ndf`・`ndf-relay`（共有の設定
   ディレクトリの中継の複製を呼ぶスクリプト）を使っていたコンテナでは、そのコンテナでも手順 2b の 1 行を打つ（Claude Code の
   中なら 2a でよい）。片付けで共有の複製が消え、入れ直すまでそのコンテナの古い `ndf` が止まるためである
6. **外すときは `ndf self uninstall` を打つ。** 撤去が uv の撤去の後で中断したときは、端末の `ndf` は既に消えているので
   「コマンドが見つからない」で打てない。打ち直しのエントリポイントは、入れるときと同じく有効なプラグインから撤去を呼ぶ次の 2 つである。
   打ち直すと、残った Python と `ndf.sh` の片付けが続く
   - Claude Code の中: プラグインの `bin/ndf` が PATH にあるので、`ndf self uninstall` をそのまま打つ
   - それ以外（端末・Codex など）: 導入をどちらの手順で行ったかにかかわらず、手順 2b と同じく、プラグインのディレクトリの
     絶対パスを `plugin_dir` に入れてランチャーを直に打つ。どちらで打つかは、打ち直す環境の `python3` で決める。
     `python3 --version` が 3.11 以上なら次を打つ

     ```bash
     plugin_dir='<プラグインのディレクトリの絶対パス>'
     python3 -I "$plugin_dir/cli/src/ndf_cli/__init__.py" self uninstall
     echo "exit=$?"
     ```

     3.11 より古いとき（`tomllib` が無い）は、uv の管理の Python で次を打つ

     ```bash
     plugin_dir='<プラグインのディレクトリの絶対パス>'
     uv run --no-project --python '>=3.11' python -I "$plugin_dir/cli/src/ndf_cli/__init__.py" self uninstall
     echo "exit=$?"
     ```

| 終了コード | 意味 | 伝えること |
| ---: | --- | --- |
| 0 | 置いた・外した・既にそうなっていた | `summary` と `warnings`（PATH の追加が要るなど）のとおり |
| 3 | 前提が無い。何も変えていない | `summary` の理由 |

## 変えるもの

| サブコマンド | 変えるもの | `claude` の起動への影響 |
| --- | --- | --- |
| `install` | uv で `ndf` を入れる。PATH を足す行と `claude` 関数を持つシェルの設定 `ndf.sh` を置き（devbase では `$DEVBASE_SHELLRC_DIR/ndf.sh`、それ以外は `${XDG_CONFIG_HOME:-~/.config}/ndf/ndf.sh`）、devbase 以外の bash・zsh では起動ファイル（bash は `~/.bashrc` とログインシェルの起動ファイル、zsh は `<ZDOTDIR か ~>/.zshrc`）に `ndf.sh` を読む 1 行を足す。古いエントリポイントを片付ける | 新しいシェルの `claude` が `ndf relay run` を通る。`--no-claude-function` を付けると `claude` 関数を置かず、新しいシェルの `claude` はラッパーを通らない（ラッパーの起動は `ndf relay run`）。前の導入が置いた `claude` 関数も外す。このときシェルの設定（`ndf.sh` と起動ファイルの読み込み行）をどう変えるかは、手順 1 の関数なしの導入の箇条書きにある。ただし、利用者が編集した `ndf.sh` は変えずに残し、結果の `items` に `kept` で出す。devbase 以外で実行ファイルの保存先が前の導入の `ndf.sh` に頼らず PATH に入っているときは、編集した `ndf.sh` を残したまま、起動ファイルの読み込み行だけを外すことがある。残った `ndf.sh` が引き続き読み込まれ、そこで定義した `claude` 関数が `ndf relay run` を呼ぶ場合は、中継が続く。どちらになったかは、結果の `items` で `ndf.sh` と読み込み行の扱いを確かめ、新しいシェルで、bash なら `type claude`、zsh なら `whence -vf claude` を実行し、`claude` が関数なら、表示された定義が `ndf relay run` を呼ぶかを確かめる（zsh の `type` は関数の定義を表示しない。利用者が独自に書いた `claude` 関数も関数と表示されるので、関数かどうかだけでは判断しない） |
| `uninstall` | 入れた `ndf`・`ndf.sh`・起動ファイルに足した 1 行を消す。古いエントリポイントを片付ける。利用者が書き足したファイルは消さない | 新しいシェルの `claude` は本物の claude を直接起動する |

**片付けで消したものは、`uninstall` でも戻らない。** 片付けは、以前の NDF が置いた起動ファイル（`~/.local/bin/ndf`・`ndf-relay` と、`${CLAUDE_CONFIG_DIR:-~/.claude}/ndf/` の下の中継の複製など）のうち配った形のままのものを消す。`uninstall` が戻すのは今の `install` が置いたものだけで、旧いバージョンの起動ファイルは復元しない。実行の前に、このことを利用者へ示す。

**devbase では `~/.claude` が同じアカウントグループのコンテナで共有される。** `install` と
`uninstall` の効果は、同じグループの全コンテナに及ぶ。共有の中継の複製を片付けで消すと、移行していない同じグループのコンテナでも
以前の `ndf`・`ndf-relay` が動かなくなる。そのコンテナでは、更新後の Claude Code のセッションで `/ndf:install-wrapper` を打って移行する（手順 5）。実行の前に、このことも利用者へ示す。
