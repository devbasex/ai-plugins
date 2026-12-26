---
covers:
  - "plugins/ndf/.claude-plugin/**"
  - "plugins/ndf/.codex-plugin/**"
  - "plugins/ndf/bin/**"
  - "plugins/ndf/cli/**"
  - "plugins/ndf/manifests/**"
  - "plugins/ndf/pyproject.toml"
  - "plugins/ndf/src/ndf/domains/entry/**"
  - "plugins/ndf/src/ndf/domains/manifests/**"
  - "plugins/ndf/src/ndf/domains/statusline/**"
  - "plugins/ndf/src/ndf/__init__.py"
  - "plugins/ndf/src/ndf/__main__.py"
  - "plugins/ndf/src/ndf/cli.py"
  - "plugins/ndf/src/ndf/identity.py"
  - "plugins/ndf/src/ndf/child_command.py"
  - "plugins/ndf/src/ndf/process_group.py"
  - "plugins/ndf/src/ndf/process_start.py"
  - "plugins/ndf/src/ndf/domains/__init__.py"
  - "plugins/ndf/skills/statusline/**"
  - "plugins/ndf/skills/skill-stats/**"
  - "plugins/ndf/skills/official-skills-autoloader/**"
  - ".claude-plugin/marketplace.json"
  - "scripts/plugin-deps.py"
  - ".github/workflows/deps-weekly.yml"
  - ".github/workflows/renovate-gate.yml"
  - ".github/workflows/renovate.yml"
  - ".github/renovate.json"
  - ".github/workflows/runtime-plugin-smoke-latest.yml"
  - "scripts/runtime-smoke-latest.py"
  - "scripts/lib/**"
---

# 導入と起動 詳細設計書

NDF をランタイムへ入れ、`ndf` のコマンドを起動するまでの作りを書く。要求は [要求定義書の 8](../requirements.md#8-導入と起動中)、1 つのコマンドにまとめた理由は [設計書](../design.md#1-つの-ndf-コマンドにまとめ部品は自分で用意する) にある。

## 何をするか

- Claude Code と Codex に、それぞれのプラグインの定義で入る
- `ndf` と打つと、バージョンごとの仮想環境を用意してから、サブコマンドを呼ぶ
- 端末から `ndf` を使えるように、ランチャーを入れる・外す（`ndf self install`・`uninstall`）
- 配る Skill の表から、Codex の定義を作る（`ndf manifests render`）
- Claude Code の statusline を NDF の表示に切り替える（`ndf statusline`）

## モジュールの構成

| まとまり | 場所 | 責務 |
| --- | --- | --- |
| プラグインの定義 | `.claude-plugin/plugin.json`・`.codex-plugin/plugin.json` | 名前・バージョン・hook の登録・Codex へ配る Skill の並び。バージョンを決めるのは `version` だけ |
| 配る Skill の表 | `manifests/skills.json` | Skill ごとに配るランタイムと、配らない理由 |
| エントリポイント | `bin/ndf`・`bin/start.py` | uv と依存を用意し、`python -m ndf` を呼ぶ |
| 試しの起動 | `bin/ndf-claude` | このプラグインを `--plugin-dir` で読む `claude` を起動する。引数は `ndf launch-args`（Skill を回す起動と同じ値）から読む |
| ランチャー | `cli/`（パッケージ `ndf-cli`） | 端末の `ndf`。導入済みのプラグインを探し、その `bin/ndf` を呼ぶ |
| 依存 | `pyproject.toml` と `uv.lock` | 依存をバージョンで固定する |
| サブコマンドの表 | `src/ndf/cli.py` | 名前からモジュールを引き、呼ぶときだけ import する |
| 自分の位置 | `src/ndf/identity.py` | プラグインの根・名前・状態の保存先を、ファイルの位置から求める |
| 子の起動 | `child_command.py`・`process_group.py` | 自分のサブコマンドを子で打つ argv と、子のプロセスの組を止める処理。自分の子でないプロセスを、新しい組で起動した子孫ごと SIGTERM から猶予の後の SIGKILL まで止める処理（緊急停止が使う）。渡されたプロセスだけを、組を見ずに同じ手順で止める処理（終わった工程の残りを止めるときに使う）。終わりを OS に待たせられないプロセスは、猶予の間、状態を見続ける。まだ動いているのに止め終えたと返したり、番号を使い回した別のプロセスを止めたりしないためである |
| プロセスの見分け | `process_start.py` | pid と一緒に記録する開始時刻と、記録したプロセスが今も動いているかの判定（[記録したプロセスの見分け](#記録したプロセスの見分け)） |
| 導入の操作 | `domains/entry/` | `ndf self`。ランチャーを入れ、古いバージョンのエントリポイントを片付ける |
| 定義の生成 | `domains/manifests/` | Skill の表から Codex の定義と暗黙の起動の方針を作り、照らす |
| statusline | `domains/statusline/`・`skills/statusline/` | `settings.json` の `statusLine` を排他の中で切り替え、戻す |
| 補助の Skill | `skills/skill-stats/`・`skills/official-skills-autoloader/` | Skill の利用の集計と、Anthropic の公式 Skill を同意の上で入れる手順。ミッションのセッションでは、同意を求めずに入れ、入れたものを報告する（[行いの縛りを出さない](skills-development.md#ミッションのセッションで行いの縛りを出さない)） |

## 主な処理の流れ

### `ndf` の起動

```mermaid
flowchart TB
    T["端末の ndf<br/>（ランチャー）"] -->|"導入を探し、最大のバージョンへ"| B["bin/ndf"]
    C["Claude Code の Bash<br/>（bin/ が PATH にある）"] --> B
    B --> UV{"uv がある"}
    UV -->|"無い"| IN["最新の uv を入れる<br/>（1 日ごとに入れ直す）"]
    UV -->|"ある"| SY
    IN --> SY["uv sync --frozen<br/>バージョンごとの仮想環境"]
    SY --> ST["bin/start.py<br/>環境の欠けを確かめる"]
    ST --> M["python -m ndf"]
    M --> P["状態の保存先を用意"]
    P --> S["サブコマンドの表から呼ぶ"]
```

1. `bin/ndf` は自分の実体の位置からプラグインの根を求め、`plugin.json` の名前とバージョンを読む
2. 仮想環境は `<キャッシュ>/ndf/venv/<バージョン>` に置く。バージョンごとに分けるので、2 つのバージョンを入れても部品が混ざらない
3. `start.py` は、環境の中のパッケージのファイルがそろっているかを、`uv.lock` が変わったときだけ確かめる
4. `python -m ndf` は、サブコマンドを呼ぶ前に状態の保存先 `<NDF_STATE_HOME か XDG_STATE_HOME か ~/.local/state>/<プラグイン名>` を作り、形のバージョンのファイル `format.json` を置く。中継の文脈の記録・計測・statusline・AI の起動の記録も、この保存先の下に置く
5. 呼び出し元の `PYTHONPATH`・`VIRTUAL_ENV` などは `NDF_CALLER_*` に写し、サブコマンドを呼ぶ前に戻す。NDF が子で打つ `uv run` が、利用先のリポジトリで NDF の環境を書き換えないためである

### 端末のランチャー

`ndf self install` が `uv tool install` でランチャーを入れ、PATH と `claude` 関数を書いた `ndf.sh` を置く。ランチャーは標準ライブラリだけで書き、Claude Code と Codex の設定を同じ規則で読んで、今の作業場所で有効な導入のうちバージョンの最も大きいものを選ぶ。ランチャーの中身が古ければ、本体がダイジェストの違いで気づいて入れ直しを案内する。

### 記録したプロセスの見分け

`ndf run` の記録と一時領域、`ndf supervisor` の計画、アカウントの使用の届けと待機中のログインは、動かしているプロセスの pid と開始時刻を残す。後から読む側は、両方が同じときだけ同じプロセスとみなす。pid だけでは、落ちた後に同じ番号を使い回した別のプロセスと区別できないためである。

- **記録する値。** `/proc` があれば、OS の起動の識別値（boot_id）と起動からの clock tick を使う。時計の時刻で残すと、時計が補正されたときに動いているプロセスの値まで変わり、落ちたと取り違えるためである。`/proc` の無い OS（macOS）では時刻を使う
- **時刻の形の記録の比べ方。** 同じなら動いている、違いが 1 時間以内なら時計の補正かもしれないので「確かめられない」、超えれば pid の使い回しとする。上限を置くのは、使い回しまで動いているとみなすと、落ちた `ndf supervisor` をいつまでも起動し直せないためである。識別値を使う前の形で残った記録も同じ比べ方で読む
- **確かめられないとき。** 権限が無くて読めないときも含め、動いているものとして扱い、記録・届け・一時領域を消さず、同じ作業を始めない。シグナルを送る操作だけは逆で、動いていると確かめられたときにしか送らない。pid を使い回した別のプロセスを止めないためである
- **ほかのホストの使用の届け。** アカウントの登録簿は複数のコンテナで共有できる。ほかのコンテナの pid は見えないか別のプロセスに当たるので、使用の届けにはホスト名も残し、ほかのホストの届けは pid を見ずに、更新の時刻から 5 分の内なら使用中とみなす。届けを書いたプロセスは、動いている間 30 秒ごとに更新の時刻を進める（値は `contracts/limits/relay.lease.json`）。落ちたコンテナの届けは期限の後に外れる。ホスト名の無い前の形の届けは、同じホストのものとして読む

## 異常系の扱い

| 起きたこと | 扱い |
| --- | --- |
| uv が無く、入れられない | 手元に前に入れた uv も無ければ、`stopped`・`deps_missing` の結果 JSON で止まる。理由に入れる先と、取れなかった原因の 1 行を書く |
| 前に入れた uv を最新へ入れ直せない | 手元の uv で続け、理由を標準エラーへ 1 行書く。次に入れ直すのは 1 日後にし、ネットワークの無い間も起動のたびに取得を待たない |
| 依存を取れない | uv の出力のままにせず、`deps_missing` で止まる |
| 仮想環境の中身が欠けている | サブコマンドの途中で落ちる前に、入れ直しの手順を示して止まる |
| 作業ディレクトリが消えた | uv を探す前に止まる。ネットワークの問題と取り違えない |
| 状態の保存先を用意できない | サブコマンドを呼ばず `stopped` で止まる |
| 古いバージョンのエントリポイントが残る | 中身が古いバージョンの配ったものと同じときだけ消す。利用者が書き換えたものは残して並べる |
| statusline の排他を待ちきれない | SessionStart を止めないよう、`skipped` で 0 を返す |
| 緊急停止で、止めたプロセスの終わりを待てない（待つ間に、その番号が別のプロセスのスレッドに使い回されたときなど） | 停止を途中でやめず、同じ猶予の中で 1 つずつ待ち直し、残りと子孫の組へ SIGKILL を送る。1 つの失敗でやめると、ほかの子孫が動き続けるためである。待てないものへは、元のプロセスが生きているときだけ送る。番号を使い回した別のプロセスを止めないためである |

## 決めたことと理由

- **依存はバージョンを固定した仮想環境へ入れ、利用者の Python に触れない。** 環境の違いによる失敗を減らす方を採った。起動のたびに同期を確かめる分だけ遅くなる
- **uv はバージョンを固定せず、最新を入れる。** PATH に uv が無ければ、`bin/ndf` が最新の uv を `<キャッシュ>/ndf/uv/latest` へ入れ、入れてから 1 日たったら入れ直す。根の `scripts/` の起動（`scripts/lib/ndf_wrappers.py`）も同じ置き場と同じ間隔で入れる。固定すると、上げるたびに人がバージョンとハッシュを書き換えることになり、古いバージョンの不具合と脆弱性が残るためである（決まりは [開発指針](../../development-guideline.md) の指針 14）。インストーラは配布元が要約値も署名も出していないので、HTTPS で取ってそのまま実行する。入れるものの改ざんは、インストーラが各アーカイブの sha256 を展開の前に検証して防ぐ。CI の `setup-uv` も `version` を書かずに最新を使う
- **プラグインの根はファイルの位置だけから求める。** `CLAUDE_PLUGIN_ROOT` は、ほかのプラグインの hook の子として動いたときに別の値が残っているので、確かめにだけ使う
- **エントリポイントは、自分の隣の `src` を起動する。** 仮想環境は依存だけを持ち、版で共有しても、動くコードは呼んだ `bin/ndf` の位置で決まる。worktree の `plugins/ndf/bin/ndf` を打てば、導入済みの版でなくその worktree の変更を動かして確かめられる
- **プラグインの名前をコードに書かない。** 名前は `plugin.json` から読む。決まりの理由と、それを確かめる検査は [設定と規約](settings.md#決めたことと理由) にある
- **サブコマンドは呼ぶときだけ import する。** ほかのサブコマンドの依存を起動のたびに読まない
- **改名したサブコマンドの旧い名前は、別名の表で新しい名前へ読み替える。** 旧い名前で呼ばれると、案内を標準エラーへ 1 行書き、新しい名前のサブコマンドとして呼ぶ。結果 JSON は新しい名前で標準出力へ出すので、結果を読む呼び出し側は変わらない。別名を置く理由と消す時期は [設計書](../design.md#並行開発の計画を回し続ける) にある
- **Skill の実体は 1 か所に置き、Codex の定義は表から作る。** Claude Code は `skills/` をすべて読むので並びを書かない。明示の指示でだけ起動する Skill には、Codex 向けに暗黙の起動を止める方針のファイルを作る
- **前のメジャーバージョンの環境を引き継がない。** 前の版の状態の保存先を退避する・動いている前の版のラッパーを確かめる・入っている前の版の NDF を外して起動する、といった処理は持たない。理由は [要求定義書のやらないこと](../requirements.md#やらないこと) にある
- **hook の入り口は `bin/ndf` を通さない。** 操作のたびに動くので、uv の同期を待てない。仕組みは [操作の見張り](hooks.md) にある
- **プラグインは自分の依存の宣言と lock（`plugins/ndf/pyproject.toml`・`uv.lock`）を持ち、依存はグループに分けず 1 つの一覧に置く。** テストも同じ環境で `uv run --frozen --project plugins/ndf` で流す。リポジトリの根の `pyproject.toml` は根の `scripts/` のためのもので、プラグインはそこから読まない。配る単位ごとに版とハッシュを 1 か所で固定し、テストと本番で入るパッケージを同じにするためである
- **依存の版は、公開から 7 日たった最新の安定版にする。** その安定版が 365 日より古く、より新しいプレリリースがあれば、プレリリースを採る。`uv lock` が解決できない依存は、解決できる最も新しい版で固定し、固定の理由を `.github/renovate.json` に書く。依存を新しく保ちつつ、公開直後の版を避けて供給網の攻撃を受けにくくするためである。プレリリースを常に採ると、安定版が新しい依存まで不安定な版になる
- **このプラグインだけを読む claude は `bin/ndf-claude` で起動する。** 入っている同じ名前のプラグインを `--settings` の `enabledPlugins` で外し、`--plugin-dir` でこのプラグインを読む。外す設定と読む引数は `ndf launch-args` の 1 か所から読み、利用者の設定ファイルは書き換えない。導入済みの版と開発中の版の hook が二重に走り、状態の置き場が混ざるのを防ぐためである
- **statusline はドルを出さず、コンテキスト使用量と利用上限の使用率（7 日 `7d`・5 時間 `5h`）を出す。** API の単価で換算したドルは、サブスクリプションのアカウントで払う額と合わず、量の感覚がつかめないためである。使用率は入力に載る窓だけを出し、80% から黄、95% から赤にする。上限へ近づいたことに気づければ、アカウントを替える時を決められるためである。NDF が起動する `claude -p` の費用も合算しないので、費用の記録のファイルは書かない。`ndf run` などの使用量の出し方は [使用量をトークンの量で出す](run-report.md#使用量をトークンの量で出す) にある
- **statusline の接続先は、`claude auth status` の結果を 60 秒キャッシュして出す。** 1 回に約 0.4 秒かかり、5 秒ごとの再描画のたびに起動すると表示が遅れるためである。結果を取れなかったときはキャッシュを残さず、次の再描画で取り直す。キャッシュの古さとサブエージェントの記録の古さは、ファイルの更新の時刻を GNU（Linux）と BSD（macOS）の両方の `stat` の書き方で試す 1 つの関数で読む。片方の書き方だけで読むと、もう片方の OS では時刻を読めず、キャッシュが効かないためである。起動は 1 秒で打ち切るが、`timeout` コマンドの無い環境（macOS の標準）では打ち切らない。結果を取れていれば起動は 60 秒に 1 回に収まり、長引いても表示が遅れるだけだからである
