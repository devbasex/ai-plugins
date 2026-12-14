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
  - "plugins/ndf/tests/bin/**"
  - "plugins/ndf/tests/cli/**"
  - "plugins/ndf/tests/identity/**"
  - "plugins/ndf/tests/process_start/**"
  - "plugins/ndf/tests/domains/entry/**"
  - "plugins/ndf/tests/support/self_support.py"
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
| 子の起動 | `child_command.py`・`process_group.py` | 自分のサブコマンドを子で打つ argv と、子のプロセスの組を止める処理 |
| プロセスの見分け | `process_start.py` | pid と一緒に記録する開始時刻と、記録したプロセスが今も動いているかの判定（[記録したプロセスの見分け](#記録したプロセスの見分け)） |
| 導入の操作 | `domains/entry/` | `ndf self`。ランチャーを入れ、古いバージョンのエントリポイントを片付ける |
| 定義の生成 | `domains/manifests/` | Skill の表から Codex の定義と暗黙の起動の方針を作り、照らす |
| statusline | `domains/statusline/`・`skills/statusline/` | `settings.json` の `statusLine` を排他の中で切り替え、戻す |
| 補助の Skill | `skills/skill-stats/`・`skills/official-skills-autoloader/` | Skill の利用の集計と、Anthropic の公式 Skill を同意の上で入れる手順 |

## 主な処理の流れ

### `ndf` の起動

```mermaid
flowchart TB
    T["端末の ndf<br/>（ランチャー）"] -->|"導入を探し、最大のバージョンへ"| B["bin/ndf"]
    C["Claude Code の Bash<br/>（bin/ が PATH にある）"] --> B
    B --> UV{"uv がある"}
    UV -->|"無い"| IN["固定のバージョンの uv を<br/>ハッシュを確かめて入れる"]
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

`ndf run` の記録と一時領域、`ndf queue` の計画、アカウントの使用の届けと待機中のログインは、動かしているプロセスの pid と開始時刻を残す。後から読む側は、両方が同じときだけ同じプロセスとみなす。pid だけでは、落ちた後に同じ番号を使い回した別のプロセスと区別できないためである。

- **記録する値。** `/proc` があれば、OS の起動の識別値（boot_id）と起動からの clock tick を使う。時計の時刻で残すと、時計が補正されたときに動いているプロセスの値まで変わり、落ちたと取り違えるためである。`/proc` の無い OS（macOS）では時刻を使う
- **時刻の形の記録の比べ方。** 同じなら動いている、違いが 1 時間以内なら時計の補正かもしれないので「確かめられない」、超えれば pid の使い回しとする。上限を置くのは、使い回しまで動いているとみなすと、落ちた `ndf queue` をいつまでも起動し直せないためである。識別値を使う前の形で残った記録も同じ比べ方で読む
- **確かめられないとき。** 権限が無くて読めないときも含め、動いているものとして扱い、記録・届け・一時領域を消さず、同じ作業を始めない。シグナルを送る操作だけは逆で、動いていると確かめられたときにしか送らない。pid を使い回した別のプロセスを止めないためである
- **ほかのホストの使用の届け。** アカウントの登録簿は複数のコンテナで共有できる。ほかのコンテナの pid は見えないか別のプロセスに当たるので、使用の届けにはホスト名も残し、ほかのホストの届けは pid を見ずに、更新の時刻から 5 分の内なら使用中とみなす。届けを書いたプロセスは、動いている間 30 秒ごとに更新の時刻を進める（値は `contracts/limits/relay.lease.json`）。落ちたコンテナの届けは期限の後に外れる。ホスト名の無い前の形の届けは、同じホストのものとして読む

11 系の工程で検査のコマンドの組を後から止める処理（`core/route/lint.py`）は、ホスト名・OS の起動・PID の名前空間も一緒に記録して比べる。組の番号は、その中でしか意味を持たないためである。

## 異常系の扱い

| 起きたこと | 扱い |
| --- | --- |
| uv が無く、入れられない | `stopped`・`deps_missing` の結果 JSON で止まる。理由に入れる先と、取れなかった原因の 1 行を書く |
| 依存を取れない | uv の出力のままにせず、`deps_missing` で止まる |
| 仮想環境の中身が欠けている | サブコマンドの途中で落ちる前に、入れ直しの手順を示して止まる |
| 作業ディレクトリが消えた | uv を探す前に止まる。ネットワークの問題と取り違えない |
| 状態の保存先を用意できない | サブコマンドを呼ばず `stopped` で止まる |
| 古いバージョンのエントリポイントが残る | 中身が古いバージョンの配ったものと同じときだけ消す。利用者が書き換えたものは残して並べる |
| statusline の排他を待ちきれない | SessionStart を止めないよう、`skipped` で 0 を返す |

## 決めたことと理由

- **依存はバージョンを固定した仮想環境へ入れ、利用者の Python に触れない。** 環境の違いによる失敗を減らす方を採った。起動のたびに同期を確かめる分だけ遅くなる
- **uv もバージョンとハッシュを固定して入れる。** インストーラが各アーカイブのハッシュを持つので、インストーラを固定すれば入れるものまで固定される
- **プラグインの根はファイルの位置だけから求める。** `CLAUDE_PLUGIN_ROOT` は、ほかのプラグインの hook の子として動いたときに別の値が残っているので、確かめにだけ使う
- **エントリポイントは、自分の隣の `src` を起動する。** 仮想環境は依存だけを持ち、版で共有しても、動くコードは呼んだ `bin/ndf` の位置で決まる。worktree の `plugins/ndf/bin/ndf` を打てば、導入済みの版でなくその worktree の変更を動かして確かめられる
- **プラグインの名前をコードに書かない。** 名前は `plugin.json` から読む。入れ替えのときに書き換えるのは `plugin.json` 2 本だけで済む
- **サブコマンドは呼ぶときだけ import する。** ほかのサブコマンドの依存を起動のたびに読まない
- **Skill の実体は 1 か所に置き、Codex の定義は表から作る。** Claude Code は `skills/` をすべて読むので並びを書かない。明示の指示でだけ起動する Skill には、Codex 向けに暗黙の起動を止める方針のファイルを作る
- **前のメジャーバージョンの環境を引き継がない。** 前の版の状態の保存先を退避する・動いている前の版のラッパーを確かめる・入っている前の版の NDF を外して起動する、といった処理は持たない。理由は [要求定義書のやらないこと](../requirements.md#やらないこと) にある
- **hook の入り口は `bin/ndf` を通さない。** 操作のたびに動くので、uv の同期を待てない。仕組みは [操作の見張り](hooks.md) にある
