# #5214 の詳細設計: uv の tool のランチャーと `ndf self`

設計文書 [issue-5214-design.md](./issue-5214-design.md) の構成要素と構造を、ファイルと関数の粒度へ下ろした文書である。

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設、`-` は削除）:

```text
plugins/ndf/
├── cli/                                  * ランチャーのパッケージ ndf-cli
│   ├── pyproject.toml                    *
│   └── src/ndf_cli/__init__.py           *
├── bin/ndf                               （NDF_UV_BIN を渡す）
├── contracts/domains/
│   ├── entry-legacy.json                 *
│   ├── limits/entry.self-lock.json       *
│   ├── env.json
│   ├── ndf-files.json
│   └── launchers.json
└── src/ndf/
    ├── cli.py                            （--version・self の登録・ランチャーの食い違いの確かめ）
    ├── identity.py
    ├── checks/{legacy_entry.py*, model.py, rules.json, run.py}
    ├── domains/entry/                    * ndf self
    │   ├── __init__.py  cli.py  place.py  legacy.py
    ├── domains/hooks/main.py             （_follow_relay を消す）
    └── domains/relay/
        ├── install.py                    -
        ├── cli.py                        （install・uninstall・status を外す）
        └── wrapper.py                    （_stop_for_major の向け直しを外す）
```

プラグインの外で触るファイル: `.github/workflows/script-structure.yml`（Pull Request の差分が `README.md`・`.claude/skills` だけに当たるときも、規則 `legacy-entry` を打つ）

依存の向き: ランチャー（`ndf_cli`）は標準ライブラリだけを読み、NDF の本体を import しない（入れた先にはランチャーしか無い）。本体の `entry.cli` は、入れ元の確かめのためにだけ、同じプラグインルートの `cli/src` を import の経路に足して `ndf_cli.candidates` を読む（判定を本体へ書き写さない）。`ndf_cli` は本体を読まないので循環しない。`domains/entry` は `contracts`・`core`・`domains/relay/account_registry`・`domains/relay/registry` を読み、`relay` からは読まれない。`account_registry` からはアカウントの設定ディレクトリの一覧を、`registry` からは 10.x のラッパーの判定を得る。`checks/legacy_entry.py` は `contracts` だけを読む。循環は無い。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/cli/pyproject.toml` | 新設 | パッケージ `ndf-cli` と実行ファイル `ndf` の定義 | uv_build | — | — |
| `plugins/ndf/cli/src/ndf_cli/__init__.py` | 新設 | 導入済みのプラグインを探して `bin/ndf` を exec する | 標準ライブラリ | `ndf_cli` | `main`・`candidates`・`pick`・`version_key`・`digest`（新設） |
| `plugins/ndf/src/ndf/domains/entry/__init__.py` | 新設 | パッケージ | — | — | — |
| `plugins/ndf/src/ndf/domains/entry/cli.py` | 新設 | `ndf self install`・`uninstall`・`status` | `place`・`legacy`・`core.result`・プラグインの `cli/src` の `ndf_cli`（`candidates` だけ。import の経路に足して読む） | `entry.cli` | `main`・`run_uv`・`launcher_hint`・`own_root_ok`（新設） |
| `plugins/ndf/src/ndf/domains/entry/place.py` | 新設 | ツールの置き場とシェルの設定のファイルを決め、置き場の持ち主と NDF が入れた Python を確かめる | `contracts` | `entry.place` | `Place`・`place_of`・`rc_body`・`rc_line`・`write_rc`・`remove_rc`・`bin_owner`・`receipt_paths`・`dir_owner`・`claim_dir`・`PyDir`・`python_dirs`・`begin_pythons`・`record_pythons`・`drop_pythons`（新設） |
| `plugins/ndf/src/ndf/domains/entry/legacy.py` | 新設 | 古いエントリポイントを探して片付ける | `contracts.facts`・`relay.account_registry`・`relay.registry` | `entry.legacy` | `Leftover`・`config_dirs`・`sweep`（新設） |
| `plugins/ndf/contracts/domains/entry-legacy.json` | 新設 | 古い名前・マーカー・置き場と検査の範囲 | — | — | — |
| `plugins/ndf/contracts/limits/entry.self-lock.json` | 新設 | `ndf self install`・`uninstall` が置き場の錠を待つ上限（120 秒） | — | — | — |
| `plugins/ndf/contracts/schemas/io/self.args.schema.json`・`self.result.schema.json` | 新設 | `ndf self` の引数と結果 JSON の形 | — | — | — |
| `plugins/ndf/src/ndf/checks/legacy_entry.py` | 新設 | 規則 `legacy-entry` | `contracts` | `checks.legacy_entry` | `check`（新設） |
| `plugins/ndf/src/ndf/checks/rules.json`・`run.py` | 変更 | 規則 `legacy-entry` の登録と、`collect` がたどったパスを `Scope.walked` に残す | — | `checks.run` | `collect`・`select`（変更） |
| `plugins/ndf/src/ndf/checks/model.py` | 変更 | 見る範囲 `Scope` にたどったパスを持たせる | — | `Scope` | `Scope.walked`（新設） |
| `plugins/ndf/src/ndf/cli.py` | 変更 | `--version`・`self` の登録・ランチャーの食い違いの確かめ | `identity`・`domains.entry.cli`（遅延 import） | `ndf.cli` | `_run`（変更） |
| `plugins/ndf/bin/ndf` | 変更 | 使った uv のパスを `NDF_UV_BIN` で渡す | — | — | — |
| `plugins/ndf/src/ndf/domains/relay/install.py` | 削除 | — | — | — | — |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | 変更 | `install`・`uninstall`・`status` の引数と振り分けを外す | — | `relay.cli` | `_install_run`・`_do_install`・`_emit_installed`・`_status_items`（削除） |
| `plugins/ndf/src/ndf/domains/relay/wrapper.py` | 変更 | 大きな版上げの停止は案内だけを出す | — | `Wrapper` | `_stop_for_major`（変更） |
| `plugins/ndf/src/ndf/domains/hooks/main.py` | 変更 | SessionStart の向け直しを外す | — | — | `_follow_relay`（削除）・`_session_start`（変更） |
| `plugins/ndf/src/ndf/identity.py` | 変更 | 古い名前を書いた説明の文を直す | — | — | — |
| `plugins/ndf/contracts/domains/env.json`・`ndf-files.json`・`launchers.json` | 変更 | 環境変数の行の追加と意味の書き換え、`relay-copy-*` の行の削除 | — | — | — |
| `.github/workflows/script-structure.yml` | 変更 | Pull Request の差分判定に規則 `legacy-entry` だけの入力（`README.md`・`.claude/skills`）を足す | — | — | — |

## ランチャー

満たす決定: 決定 1・決定 2・決定 3、受け入れ条件 1・2・3・8・9

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `main` | `plugins/ndf/cli/src/ndf_cli/__init__.py` | 新設 | `main(argv: list[str] \| None = None, environ: Mapping[str, str] = os.environ) -> int` | 候補を探し、選んだ `bin/ndf` を `os.execve` する。見つからなければ 1 行を出して 3 を返す |
| `candidates` | 同上 | 新設 | `candidates(environ: Mapping[str, str], cwd: Path, managed: Path \| None = None) -> list[Path]` | Claude Code の導入の記録と Codex の置き場から、有効にされ、`cwd` に当てはまる導入のプラグインルートの候補を並べる。`managed` は Claude Code の管理の設定のパスで、None なら OS ごとの既定（テストは差し替える） |
| `project_of` | 同上 | 新設 | `project_of(cwd: Path) -> Path` | `cwd` から上へたどって最初に `.git`（ファイルかディレクトリ）を持つディレクトリ。無ければ `cwd` |
| `enabled_claude`・`enabled_codex` | 同上 | 新設 | `enabled_claude(key: str, files: Sequence[Path]) -> bool`・`enabled_codex(key: str, user: Path, project: Path) -> bool` | 設計文書の「Claude Code の有効の判定」「Codex の有効の判定」。読めないファイルは無いものとして扱う |
| `pick` | 同上 | 新設 | `pick(roots: Iterable[Path]) -> Path \| None` | `bin/ndf` が実行でき、`plugin.json` の版を読める候補のうち版の最も大きいものを返す |
| `version_key` | 同上 | 新設 | `version_key(text: str) -> tuple[int, ...] \| None` | `X.Y.Z`（`-` の後ろは外す）を数の組にする。読めなければ None |
| `digest` | 同上 | 新設 | `digest(path: Path) -> str` | ファイルの中身の SHA-256（16 進）。ランチャーは自分のモジュールのファイル（`__file__`）に、本体の `launcher_hint` はプラグインの `cli/src/ndf_cli/__init__.py` に使う（本体はランチャーを import せず、同じ計算を `hashlib` で行う） |

- `main`
  - 事後条件: exec したときは戻らない。子の環境は呼び出し元の環境に `NDF_LAUNCHER_DIGEST=<digest(__file__)>` を足したもの
  - 副作用: ファイルを読むだけで書かない
- `candidates`
  - 事後条件: 候補は次の 2 つから得て、重なりは 1 つにする（設計文書の「ランチャーの探し方」）
    - Claude Code の導入の記録 `<CLAUDE_CONFIG_DIR か ~/.claude>/plugins/installed_plugins.json` の `plugins` のうち、キーが `ndf@` で始まる行の各要素の `installPath`。ただし、`scope` が `user` か `projectPath` が `cwd` かその祖先である要素で、`enabled_claude(キー, [managed, <project_of(cwd)>/.claude/settings.local.json, <project_of(cwd)>/.claude/settings.json, <CLAUDE_CONFIG_DIR か ~/.claude>/settings.json])` が真のものだけ。スコープによらず同じ並びのファイルで判定する
    - Codex の置き場 `<CODEX_HOME か ~/.codex>/plugins/cache/<マーケットプレイス>/ndf/*` のディレクトリ。ただし、`enabled_codex("ndf@<マーケットプレイス>", <CODEX_HOME か ~/.codex>/config.toml, project_of(cwd))` が真のマーケットプレイスだけ。`enabled_codex` は `tomllib` で読み、ユーザーの設定の `[projects."<project の絶対パス>"]` の `trust_level` が `"trusted"` のときだけ `<project>/.codex/config.toml` の表を先に見る

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `candidates` | 導入の記録が無い・JSON でない・形が違う | Claude Code を入れていない・記録の形が変わった | `json.load` と型の確かめ | 既定値で続ける（その源の候補を 0 件にする） | 無し | 再実行できる |
| `candidates` | Claude Code の設定が読めない | 設定の破損 | `json.load` | 既定値で続ける（`enabledPlugins` が無いものとして、導入を有効と扱う。Claude Code と同じ） | 無し | 再実行できる |
| `candidates` | Codex の `config.toml` が無い・読めない | Codex を入れていない・設定の破損 | `tomllib.load` | 既定値で続ける（Codex の候補を 0 件にする。有効と確かめられないものは起動しない） | 無し | 再実行できる |
| `pick` | 候補が 0 件 | プラグインを入れていない | `main` | 止める | `ndf: 導入済みの NDF のプラグインが見つからない（<探した所>）。Claude Code か Codex で NDF を入れ、/ndf:install-wrapper の手順で入れ直す` を標準エラーへ、3 | 再実行できる |
| `main` | exec が `OSError` | 実行の権限・パス | `os.execve` | 止める | `ndf: <パス> を起動できない（<理由>）` を標準エラーへ、3 | 再実行できる |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| ランチャーのバージョン | 設定値 | `plugins/ndf/cli/pyproject.toml` の `version`。パッケージの形に要るだけの固定の値で、ランチャーの食い違いの確かめには使わない（決定 3。比べるのはファイルの中身の SHA-256） | `1.0.0` |
| 終了コード 3 | 定数 | `plugins/ndf/cli/src/ndf_cli/__init__.py`（ランチャーは入れた先で本体の終了コードの表を読めないため、`precondition` と同じ値を 1 つだけ持つ） | 3 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `candidates`・`pick` | `relay/install.py` の `_LAUNCHER`（`_usable`・`_newest`） | `git grep -n _newest` | 使えない（`relay.root` の親の下を mtime で選ぶ形で、導入の記録を読まない。この変更で消す） |
| `version_key` | `relay/install.py` の `_version_key` | 同上 | 形は同じだが、ランチャーは本体を import できないので持ち直す |
| `digest` | `hashlib.sha256`（標準ライブラリ） | 読んだ | 使う |
| `main` | `bin/ndf` | 読んだ | 使う（exec の先） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `candidates` | 記録の `installPath` と Codex の置き場の両方を返す | `CLAUDE_CONFIG_DIR`・`CODEX_HOME` の指定・`cwd` の祖先の `projectPath` の導入は入り、外の `projectPath` の導入は入らない。ユーザーのスコープの導入を今のプロジェクトの設定が `false` にすると入らず、差し替えた管理の設定が `true` なら入る。信頼済みのプロジェクトの `.codex/config.toml` の `false` はユーザーの `true` より先に効き、信頼していなければ読まない | 記録が壊れていると 0 件・`enabledPlugins` が `false` の導入と、`config.toml` の `enabled` が `false` か表の無い Codex のマーケットプレイスは、キャッシュにあっても入らない |
| `project_of` | `.git` のディレクトリを持つ祖先を返す | `.git` がファイル（worktree）でも同じ | どの祖先にも無いと `cwd` |
| `pick` | 版の最も大きい候補を返す | `11.10.0` と `11.9.9` の比べ・`-` の接尾辞 | `bin/ndf` の無い候補・版の読めない候補を外す |
| `main` | 選んだ `bin/ndf` を引数のまま呼ぶ（差し替えた `os.execve` が受け取ったパス・引数・`NDF_LAUNCHER_DIGEST` を確かめる。子のプロセスは起動しない） | 引数 0 個 | 候補 0 件で 3 と 1 行・差し替えた `os.execve` が `OSError` で 3 と 1 行 |
| `digest` | 同じ中身のファイルで同じ値 | 空のファイル | — |

## 自分の導入（ndf self）

満たす決定: 決定 4・決定 5・決定 8・決定 9・決定 10・決定 11、受け入れ条件 1・5・7・9・10・11・12

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `main` | `plugins/ndf/src/ndf/domains/entry/cli.py` | 新設 | `main(argv: list[str]) -> int` | `install`・`uninstall`・`status` と `--dry-run`・`--no-claude-function` を振り分け、変える前の表示を標準エラーへ出してから変え、結果 JSON を出す |
| `own_root_ok` | 同上 | 新設 | `own_root_ok(root: Path, environ: Mapping[str, str], cwd: Path) -> bool` | `<root>/cli/src` を `sys.path` の先頭に足して `ndf_cli` を読み、`ndf_cli.candidates(environ, cwd)` の中に `root` と同じ実体のパスがあるか。読めなければ偽 |
| `run_uv` | 同上 | 新設 | `run_uv(args: Sequence[str], place: Place, environ: Mapping[str, str]) -> subprocess.CompletedProcess[str]` | `place` の置き場の環境変数だけを足して uv を打つ |
| `launcher_hint` | 同上 | 新設 | `launcher_hint(root: Path, environ: Mapping[str, str]) -> str \| None` | `NDF_LAUNCHER_DIGEST` があり、`<root>/cli/src/ndf_cli/__init__.py` の SHA-256 と違えば、入れ直しの 1 行 `ndf: 入れたランチャーがプラグイン <plugin.json の version> のランチャーと違う。ndf self install で入れ直す` を返す |
| `Place` | `plugins/ndf/src/ndf/domains/entry/place.py` | 新設 | `class Place(NamedTuple): tool_dir: Path \| None; bin_dir: Path \| None; python_dir: Path \| None; rc_file: Path; shell_rc: Path \| None; lock: Path` | 置き場と錠。`None` は uv の既定に任せる。`python_dir` があれば `--managed-python` で入れる。`rc_file` は `ndf.sh` のパス、`shell_rc` はそれを読む 1 行を足す rc のファイル（devbase と、bash・zsh 以外のシェルでは None） |
| `place_of` | 同上 | 新設 | `place_of(environ: Mapping[str, str]) -> Place` | devbase のシェルの設定のディレクトリを示す環境変数 `DEVBASE_SHELLRC_DIR`（devbase のイメージが `/etc/environment` で設定する。2026-12-04 にこのコンテナで確かめた）がディレクトリを指せば `<dir>/.ndf/tools`・`<dir>/.ndf/bin`・`<dir>/.ndf/python`・`<dir>/ndf.sh`・錠 `<dir>/.ndf-self.lock`（`.ndf` の外）で、`shell_rc` は None。無ければ置き場は None、`rc_file` は `<XDG_CONFIG_HOME か ~/.config>/ndf/ndf.sh`、`shell_rc` は `SHELL` の名前が `bash` なら `~/.bashrc`・`zsh` なら `<ZDOTDIR か ~>/.zshrc`・ほかは None、錠は `<XDG_STATE_HOME か ~/.local/state>/ndf/self.lock` |
| `rc_body` | 同上 | 新設 | `rc_body(bin_dir: Path, claude: bool) -> str` | マーカーの行、`_ndf_bin=<shlex.quote(str(bin_dir))>` の行、PATH を調べて足す `case` の行、`unset _ndf_bin` の行の 4 行と、`claude` が真なら `function claude {` のブロック（設計文書の `ndf.sh` の中身）。パスはこの関数の中でだけ引用し、ほかの所で文字列として連結しない |
| `rc_line` | 同上 | 新設 | `rc_line(rc_file: Path) -> str` | rc に足す 1 行（`[ -f <q> ] && . <q>  # <マーカー>`。`<q>` は `shlex.quote(str(rc_file))`） |
| `write_rc`・`remove_rc` | 同上 | 新設 | `write_rc(place: Place, claude: bool, on_path: bool, apply: bool) -> list[Leftover]`・`remove_rc(place: Place, apply: bool) -> list[Leftover]` | `ndf.sh` を置くか、マーカーがあれば消すかと、`shell_rc` に `rc_line` を足すか除くかを判定し、`apply` が真ならそのとおりに変える。判定は `apply` によらず同じで、マーカーの無い `ndf.sh` があれば `kept` と理由を返す。devbase でなく `claude` が偽で `on_path`（実行ファイルの置き場が PATH にある）なら何も置かない。`shell_rc` が None で devbase でなければ、足す 1 行を返りの理由に入れ、`main` が `warnings` に出す。rc は `os.path.realpath` の実体へ追記し（シンボリックリンクを残す）、同じ行が既にあれば足さない。除くときは実体からマーカー付きの 1 行だけを除いて `signals.replace_text` で置き換える。`apply` が偽なら、変えずに選んだ操作（`placed`・`removed`・`kept`）と、置く・消すファイルの中身を返す |
| `bin_owner` | 同上 | 新設 | `bin_owner(path: Path, tool_dir: Path) -> str` | 実行ファイルのパスの持ち主。`absent`（無い）・`ndf-cli`（`tool_dir/ndf-cli` の中を指す symlink）・`legacy`（古いエントリポイントの表の 11.x のマーカーのあるスクリプト）・`other`（それ以外）のどれか。`install` では置き場の `ndf` に使い、`other` なら uv を起動しない |
| `receipt_paths` | 同上 | 新設 | `receipt_paths(tool_dir: Path) -> list[Path] \| None` | `<tool_dir>/ndf-cli/uv-receipt.toml` を `tomllib` で読み、`[tool] entrypoints` の各 `install-path` を返す（2026-12-04 に uv 0.13.12 で形を確かめた）。ファイルが無ければ空、読めない・形が違えば None。`uninstall` は、返ったすべてのパスの `bin_owner` が `ndf-cli` か `absent` のときだけ `uv tool uninstall` を打つ |
| `dir_owner`・`claim_dir` | 同上 | 新設 | `dir_owner(place: Place) -> str`・`claim_dir(place: Place) -> bool` | `dir_owner` は読むだけで、devbase の `<dir>/.ndf` が `absent`（無い）・`empty`（空）・`ndf`（印 `owner.json` がある）・`other`（中身があって印が無い）のどれかを返す。`claim_dir` は錠の中で呼び、`absent` なら印を入れた一時のディレクトリ（`<dir>/.ndf.tmp-<乱数>`）を `.ndf` へ `os.rename` し、`empty` なら印を置いて真、`ndf` なら真、`other` なら何も書かずに偽を返す |
| `PyDir` | 同上 | 新設 | `class PyDir(NamedTuple): name: str; dev: int; ino: int` | `place.python_dir` の直下の 1 つのディレクトリの名前と実体の番号 |
| `python_dirs`・`begin_pythons`・`record_pythons` | 同上 | 新設 | `python_dirs(place: Place) -> frozenset[PyDir]`・`begin_pythons(place: Place) -> None`・`record_pythons(place: Place) -> list[PyDir]` | `python_dirs` は直下のディレクトリを `os.stat`（symlink はたどらず、ディレクトリでないものは除く）で並べる。`begin_pythons` は uv の前に呼び、`<dir>/.ndf/python.json` の `pending` に、導入の識別子（`uuid4`）・始めた時刻・今の一覧（`before`）を書く。`record_pythons(place, interrupted: bool)` は記録の締めで、`pending` があれば、今の一覧のうち `before` に無いものを、`interrupted` が偽なら `installed` に、真なら `unverified` に足し、`pending` を消して、足したものを返す（`pending` が無ければ何もせず空を返す）。`install` は uv の成否によらず `finally` で `record_pythons(interrupted=False)` を呼ぶ。`install` と `uninstall` は錠を取った直後、ほかの何かを変える前に `record_pythons(interrupted=True)` を呼ぶ（強制終了で残った `pending` を締める。そこで現れていた Python は作り手を確かめられないので消さない）。書き込みは `signals.replace_json` |
| `drop_pythons` | 同上 | 新設 | `drop_pythons(place: Place, apply: bool) -> list[Leftover]` | `installed` の各要素について、同じ名前のディレクトリの今の番号が記録と同じなら `removed`（`apply` なら `shutil.rmtree` で消して記録から外す）、違う・無い・記録が読めないなら `kept` と理由。`unverified` にあるものと、`installed` に無いディレクトリは `kept` で出す。`uv` を起動しない |
| `Leftover` | `plugins/ndf/src/ndf/domains/entry/legacy.py` | 新設 | `class Leftover(NamedTuple): path: Path; action: str; reason: str` | 結果の `items` の 1 行。`action` は `install`・`uninstall` で `placed`（置いた）・`removed`（消した）・`kept`（残した）、`status` で `present`（ある）・`absent`（無い）・`leftover`（片付けの対象が残っている）のどれか |
| `config_dirs` | 同上 | 新設 | `config_dirs(environ: Mapping[str, str]) -> list[Path]` | `~/.claude`・`CLAUDE_CONFIG_DIR`・`NDF_SHARED_CONFIG_DIR`・登録済みの各アカウントのディレクトリを、実体のパスで重なりを除いて並べる |
| `sweep` | 同上 | 新設 | `sweep(environ: Mapping[str, str], mode: str, replaced: frozenset[Path] = frozenset()) -> list[Leftover]` | 表の対象を探して判定する。`mode` は `apply`（消す）・`plan`（`apply` と同じ判定で消すか残すかを決め、消さずに `removed`・`kept` と理由を返す）・`status`（判定せず、残っている対象を `leftover` で並べる）のどれか。`replaced` は、`uv tool install --force` が `ndf-cli` のリンクで置き換える（`plan`）か置き換えた（`apply`）表の対象のパスである。どの `mode` でも、表の対象の位置にある `ndf-cli` のリンクは古いエントリポイントとして扱わない |

- `main`（`install`）
  - 事後条件: uv の tool に `ndf-cli` が入り、`place.rc_file` があればマーカーのある `ndf.sh` があり、表の対象のうちマーカーのあるものが無い。`--dry-run` では何も変わらない
  - 手順: 錠を取る（`.ndf` の外）→ `own_root_ok`（偽なら何も変えずに `precondition` で止まる）→ `claim_dir`（偽なら止まる）→ `record_pythons(interrupted=True)`（残った `pending` の中断の締め）→ 置き場を決める（devbase でなければ `uv tool dir`・`uv tool dir --bin` を `run_uv` で聞く）→ `bin_owner`（`other` なら止まる）→ 変える前の表示 → `begin_pythons` → `uv tool install --force` → `finally` で `record_pythons(interrupted=False)` → `write_rc(apply=True)` → `sweep(mode="apply", replaced=…)` → 錠を解く
  - `replaced`: 置き場の `ndf` の `bin_owner` が `legacy` で、そのパスが表の対象（`~/.local/bin/ndf`）と同じ実体なら、そのパスを入れる。devbase でない環境で uv の実行ファイルの置き場が `~/.local/bin` のときに起きる。`sweep` はこの行を `removed` と「uv の ndf で置き換える」（`plan`）・「uv の ndf で置き換えた」（`apply`）で出し、`with` をたどって残す範囲を広げる起点にしない
  - 変える前の表示: 実際に変える関数と同じ判定を、変えずに通した結果である。入れる置き場、`write_rc(apply=False)` の結果（置くなら `ndf.sh` のパスと `rc_body` の全文、置き直すなら前の `ndf.sh` の全文、rc に足すならそのパスと `rc_line`、マーカーの無い `ndf.sh` があれば `kept` と理由）、`sweep(mode="plan")` の結果（消すパスと、シェルが読むもの（`ndf-relay.sh`・`shellrc`）は消す前の中身の全文、それ以外はマーカーの行。マーカーが無い・10.x のラッパーが動いている・残すファイルが読む先であることによる `kept` と理由）を出す。`unlink` の失敗だけは表示の時点で分からないので、表示の最後に「消せなかったものは結果の items に kept で出る」を 1 行出す
  - `--dry-run`: 錠を取らず、`own_root_ok` を同じく確かめ、`claim_dir` の代わりに `dir_owner` を使い（`absent`・`empty` なら「作る」と表示する）、何も作らずに変える前の表示までで終わる。`items` は表示と同じ操作を `placed`・`removed`・`kept` で持ち、`metrics.dry_run` を真にする。`summary` は予告であることを文で書く。結果の形は `contracts/schemas/io/self.result.schema.json` に書き、`metrics` に `ndf_path`（文字列）と `dry_run`（真偽値）を持たせる。引数の形は `contracts/schemas/io/self.args.schema.json` に書く
  - 事前条件: 錠のファイルの親ディレクトリ（devbase では `<dir>`。シェルの設定のディレクトリそのものなので作らない。それ以外では `<XDG_STATE_HOME か ~/.local/state>/ndf` を `os.makedirs(parent, mode=0o700, exist_ok=True)` で作る）を用意してから、`place.lock` の錠を `entry.self-lock` の秒数まで待って取る（`signals.held` は親ディレクトリを作らないため）。取れなければ何も変えずに `stopped`・`busy`。親ディレクトリを作れなければ `stopped`・`config_broken` で、理由にそのパスを出す
  - 副作用: 錠の中で、`uv tool install --force <root>/cli`（`place.python_dir` があれば `--managed-python`）の起動・ファイルの書き込みと削除を行い、終わってから錠を解く
- `main`（`uninstall`）
  - 事前条件と錠は `install` と同じ。`.ndf` の持ち主は `dir_owner` で確かめ、`uninstall` は `.ndf` を作らない
  - 手順: 錠の中で、devbase で `dir_owner` が `ndf` なら `record_pythons(interrupted=True)`（残った `pending` の中断の締め）を呼ぶ。次に `receipt_paths` と各パスの `bin_owner` で uv の撤去を打つかを決める。変える前の表示（uv の撤去を打つか・打たない理由、`remove_rc(apply=False)`（消す `ndf.sh` の全文と除く rc の 1 行）・`sweep(mode="plan")`・`drop_pythons(apply=False)` の結果）を出してから、打つと決めたときだけ `uv tool uninstall ndf-cli`、続けて `remove_rc(apply=True)`・`sweep(mode="apply")`・`drop_pythons(apply=True)` を行う。uv の撤去を打たなかったときも、`ndf.sh` と rc の 1 行と古いエントリポイントは片付ける
  - `.ndf` の持ち主の確かめは devbase だけで行う。devbase で `dir_owner` が `ndf` でなければ、`.ndf` の下に触れる操作（`uv tool uninstall`・`record_pythons`・`drop_pythons`）をせず `kept` を出す。devbase でない環境では、ツールは uv の既定の置き場にあって `.ndf` も印も無いので、印を確かめずに `uv tool uninstall ndf-cli` を打ち、`drop_pythons` は呼ばない（Python は uv の既定の置き場で、利用者が管理する）
  - devbase では、結果の `warnings` に、置き場が同じアカウントグループのコンテナで共有されていて、ほかのコンテナでも入れ直すまで端末の `ndf` が動かないことを 1 行出す
  - 錠のファイル（`<dir>/.ndf-self.lock`）は消さず、`kept` と理由（ほかのコンテナとの排他に使う）を出す
- `run_uv`
  - 事前条件: uv は `NDF_UV_BIN`、無ければ `shutil.which("uv")`。どちらも無ければ呼ばない
  - 副作用: 子プロセス。子の環境は呼び出し元に `UV_TOOL_DIR`・`UV_TOOL_BIN_DIR`・`UV_PYTHON_INSTALL_DIR`（`place` が None でないものだけ）と、`python_dir` があれば `UV_PYTHON_INSTALL_BIN=0` を足したもの。テストはこの関数を差し替え、子のプロセスを起動しない
- `sweep`
  - 事後条件: `mode` が `apply` なら、表の各行について、マーカーのあるファイルが消える。`plan` は同じ判定と同じ残す範囲の広げ方で行を決め、ファイルを変えない（`unlink` の失敗による `kept` だけは `apply` でしか出ない）。`relay.root`・`relay.version` は、隣のマーカーのある `relay.py` をこの片付けで消したときだけ消え、隣の `relay.py` が無い・マーカーが無い・消せなかったときは `kept` になる。10.x のラッパーが動いている間は `era` が 10 の行を `kept` にする
  - 消す順と残す範囲の広げ方: シェルが読む順（上流から下流）に 1 段ずつ処理し、各段の削除の結果を確かめてから次の段へ進む。順は `ndf-relay.sh` → 各設定ディレクトリの `shellrc` → 同じ所の `relay.py` → 同じ所の `relay.root`・`relay.version` である（`~/.local/bin` の `ndf-relay`・`ndf` は `relay.py` より前に処理する）。上流の行が `kept` になったとき（マーカーが無い・10.x のラッパーが動いている・`unlink` が失敗した）は、表の `with`（読む・呼ぶ先の行の `id`）をたどって、まだ消していない下流の行をすべて `kept` にする。`ndf-relay.sh` を残すとすべての設定ディレクトリの `shellrc` と `relay.*` を、ある設定ディレクトリの `shellrc` を残すと同じ所の `relay.*` を残す。`~/.local/bin` の `ndf-relay`・`ndf` は `relay.py` を呼ぶので、表の `with` に `relay.py` を持つ。どの設定ディレクトリの `relay.py` を呼ぶかは、そのスクリプトの本文に書かれたパスから決める（本文に現れる、片付けの対象の `relay.py` の実体のパスと一致するもの）。スクリプトを残すと、その本文が指す `relay.py` と同じ所の `relay.root`・`relay.version` を残す。本文が読めない・指す先が 1 つも分からないときは、安全側としてすべての設定ディレクトリの `relay.py` と `relay.*` を残す。削除の前に一括で残す範囲を決めないので、`unlink` の失敗で後から残ったファイルが呼ぶ先も消えない
  - `relay.py` を 1 つでも消したら、結果の `warnings` に、同じアカウントグループの入れ直していないほかのコンテナでは端末の `ndf`・`ndf-relay` が止まることと、各コンテナで導入の 1 行を打つことを 1 行出す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `main`（`install`・`uninstall`） | 錠を上限まで待っても取れない | 同じ置き場でほかの `install`・`uninstall` が動いている | `signals.held` の返り | 止める | `stopped`・`busy`、理由に錠のパス | 何も書いていない。再実行できる |
| `main`（`install`） | uv が無い | uv を入れていない | `run_uv` の前 | 止める | `stopped`・`deps_missing`、理由に uv の入れ方の URL | 何も書いていない。再実行できる |
| `main`（`install`） | 置き場の `ndf` が NDF のものでない | 利用者か別のパッケージが同じ名前で置いた | `bin_owner` が `other` | 止める | `stopped`・`precondition`、理由にそのパスと「NDF が置いたものではないので上書きしない」 | 何も書いていない。利用者がそのファイルを動かすか消してから再実行できる |
| `main`（`install`・`uninstall`） | devbase の `<dir>/.ndf` が NDF のものでない | 同じ名前のディレクトリを利用者が使っている | `install` は `claim_dir` が偽、`uninstall` は `dir_owner` が `ndf` でない | `install` は止める。`uninstall` は `.ndf` の下に触れずに続ける | `install` は `stopped`・`precondition`。`uninstall` は `items` に `kept` と理由 | 再実行できる |
| `run_uv` | 0 以外で終わる | ネットワーク・ビルドの失敗 | 終了コード | 呼び出し元へ返す。`main` は `finally` で `record_pythons` を呼んで記録を締めてから止め、片付けをしない | `stopped`・`deps_missing`、理由に uv の `error:` の行 | 再実行できる（`--force`） |
| `own_root_ok` | 入れ元が候補に入らない | 無効にした導入・別のプロジェクトの導入・`ndf_cli` が読めない | `candidates` の返り | 止める | `stopped`・`precondition`、理由にそのパスと「有効な導入ではない」 | 何も書いていない。有効な導入の `bin/ndf` で再実行できる |
| `main`（`uninstall`） | uv が消す実行ファイルが NDF のものでない・導入記録が読めない | 利用者が `ndf` の位置のファイルを置き換えた・導入記録の破損 | `receipt_paths`・`bin_owner` | uv の撤去だけを打たずに続ける | `items` に `kept` と理由 | そのファイルを動かしてから再実行できる |
| `write_rc` | rc のファイルに書けない | 権限・読み取りだけのファイル | `OSError` | 既定値で続ける（`ndf.sh` は置く） | `items` に `kept` と理由、`warnings` に足す 1 行 | 再実行できる |
| `write_rc` | 同じ名前のファイルがマーカー無しである | 利用者が置いた | 読んだ中身 | 既定値で続ける（書かない） | `items` に `kept` と理由、警告に PATH を足す 1 行 | 再実行できる |
| `drop_pythons` | 記録が読めない・実体の番号が違う | 記録の破損・利用者が同じ名前で入れ直した | `json.load`・`os.stat` | 既定値で続ける（消さない） | `items` に `kept` と理由 | 再実行できる |
| `drop_pythons` | 消せない | `OSError` | `shutil.rmtree` | 既定値で続ける。記録から外さない | `items` に `kept` と理由 | 再実行できる |
| `sweep` | 消せない（権限・使用中） | `OSError` | `unlink` | 既定値で続ける。その行が読む・呼ぶ先の行も `kept` にする | `items` に `kept` と理由 | 再実行できる |
| `sweep` | 登録簿が読めない | 登録簿の破損 | `account_registry` の例外 | 既定値で続ける（アカウントのディレクトリを見ない） | 警告に 1 行 | 再実行できる |
| `launcher_hint` | `cli/src/ndf_cli/__init__.py` が読めない | 本体の壊れ | `OSError` | 既定値で続ける（None） | 無し | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 古いエントリポイントの表 | 設定値 | `plugins/ndf/contracts/domains/entry-legacy.json` の `files`（列 `id`・`name`・`where`（`config`・`bin`・`rc`）・`marker`（`relay.root`・`relay.version` は無し）・`with`（読む・呼ぶ先の行の `id`。`ndf-relay.sh` → `shellrc` → `relay.py` → `relay.root`・`relay.version`、`~/.local/bin` の `ndf-relay`・`ndf` → `relay.py`）・`era`（`10`・`11`）） | 設計文書の「古いエントリポイントの片付け」の表の 7 つのファイル |
| `ndf.sh` のマーカー | 定数 | `plugins/ndf/src/ndf/domains/entry/place.py` | `# ndf の PATH（ndf self install が置いた。ndf self uninstall で消える）` |
| `entry.self-lock` | 設定値 | `plugins/ndf/contracts/limits/entry.self-lock.json`（`seconds`・`read_by: ndf.domains.entry.cli`） | 120 |
| パッケージ名 `ndf-cli` | 定数 | `plugins/ndf/cli/pyproject.toml` から `tomllib` で読む（本体に文字列リテラルで書かない） | — |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じアカウントグループの 2 つのコンテナの `ndf self install`・`uninstall`（導入どうし・導入と撤去） | `<rc>/.ndf/tools`・`<rc>/.ndf/bin`・`<rc>/.ndf/python`・`ndf.sh`・古いエントリポイント | `place.lock` の錠（`signals.held`。`flock`。`.ndf` の外）を、`.ndf` の持ち主の確かめから片付けまでの全体で持つ。uv の錠は uv の置き場の中だけに効くので、それには頼らない。`ndf.sh` は `signals.replace_text`（一時ファイルから置き換え） | 後に錠を取った側の操作が最終の状態を決め、各コマンドは自分が錠の中で行った結果だけを返す。中断しても打ち直せば `--force` で揃う。uv が失敗しても `finally` で記録を締めるので、`pending` は残らない。強制終了で `pending` が残ったときは、次の `install`・`uninstall` が錠を取った直後に締めるので、中断した導入が入れた Python も `installed` に入り、撤去で消える。前からある Python は `before` にあるので記録しない |
| `sweep` と動いているラッパー | `relay.py` など | 取らない（11.x のラッパーは起動の後に `relay.py` を読まない） | 消す物が無ければ何もしない |
| `sweep` と、同じアカウントグループのほかのコンテナの 11.x の端末の `ndf`・`ndf-relay` | 共有の設定ディレクトリの `relay.py` | 取れない（ほかのコンテナの `~/.local/bin` のスクリプトは、このコンテナから見えない） | 消した後、ほかのコンテナの端末の `ndf`・`ndf-relay` は止まる。`warnings` と案内で知らせ、そのコンテナで導入の 1 行を打てば戻る |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `main` | 置いた・消した・残したパスと理由、置く・消すシェルの設定の中身と rc の 1 行、入れた `ndf` のパス、予告か、`claude` 関数を置いたか | 結果 JSON（`items`・`summary`・`metrics`・`warnings`） | パス以外の環境変数の値 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `write_rc`・`remove_rc` | `relay/signals.replace_text` | `git grep -n "def replace_text"` | 使う |
| `main` の錠 | `relay/signals.held` | `git grep -n "def held"` | 使う |
| `sweep` | `relay/install.py` の `_file_status`・`uninstall` | 読んだ | 形を引き継ぐが、表から名前を読む形に書き直す（`install.py` は消す） |
| `config_dirs` | `identity.claude_config_root`・`account_registry.store_dir`・`account_registry.names` | `git grep -n "def claude_config_root\|def store_dir\|def names"` | 使う |
| `main` | `core.result` の `result`・`stopped`・`emit` | 読んだ | 使う |
| `run_uv` | `bin/ndf` の uv の解決 | 読んだ | `NDF_UV_BIN` で同じ uv を受け取る |
| `launcher_hint` | `hashlib.sha256`（標準ライブラリ） | 読んだ | 使う（ランチャーの `digest` と同じ計算） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `place_of` | 環境変数ありで置き場のパスと錠 | 環境変数が空・ディレクトリでない | — |
| `rc_body` | 引用したパスを 1 つのリテラルとして書く。既定で `function claude {` のブロックを持つ | `$`・`` ` ``・`"`・`'`・空白を含むディレクトリ名・`claude=False` でブロックを持たない | — |
| `own_root_ok` | 有効な導入のルートで真 | 同じ実体を指す別のパスでも真 | `enabledPlugins` で無効・別のプロジェクトの導入・`cli/src` が無いと偽 |
| `receipt_paths` | `entrypoints` の `install-path` を返す | 導入記録が無いと空 | 形が違う・TOML でないと None |
| `main`（`install`） | 差し替えた `run_uv` の呼ばれ方（引数・`--managed-python`・置き場の環境変数）と `items`。空の導入先（`DEVBASE_SHELLRC_DIR` の下に `.ndf` が無い・`~/.local/state/ndf` が無い）から始めても、錠の親を作って進む。変える前の表示が `run_uv` の前に出る。uv の前後で増えた Python の名前だけが `python.json` に入る | `DEVBASE_SHELLRC_DIR` の無い環境で `ndf.sh` を書かず、`--managed-python` を付けない。`--dry-run` で `run_uv` の `tool install` を呼ばず、ファイルを 1 つも作らない。置き場の `ndf` が `ndf-cli` の symlink・NDF のマーカーのあるスクリプトなら進む | uv が無い・0 以外で終わると止まり、片付けない。錠を別のスレッドが持つと `busy`（時計を差し替え、本物の時間を待たない）。置き場の `ndf` が利用者のファイルだと `precondition` で `run_uv` の `tool install` を呼ばない。印の無い `.ndf` だと止まる |
| `main`（`uninstall`） | 差し替えた `run_uv` に `tool uninstall ndf-cli` を渡し、`ndf.sh` を消し、記録した Python のディレクトリを消す。`run_uv` に `python uninstall` を渡さない。devbase では共有の置き場の警告を 1 行出す。変える前の表示に、消す `ndf.sh` の全文と除く rc の 1 行が出る | 入っていなくても 0・錠のファイルは残る・導入記録の `install-path` を利用者のスクリプトに置き換えると `tool uninstall` を渡さず `kept` を出し、`ndf.sh` は消す | 錠を別のスレッドが持つと `busy`・記録に無い Python と、同じ名前で番号の違う Python は残る・印の無い `.ndf` には触れない |
| `main`（`install` の手順の順番） | devbase の空のシェルの設定のディレクトリで初めて導入すると、錠のファイルが `.ndf` の外にでき、`claim_dir` が真で進む | 中身があって印の無い `.ndf` があると、`.ndf` の中に何も書かずに `precondition` で止まる | — |
| `begin_pythons`・`record_pythons` | uv の前後で増えた Python だけが `installed` に入り、`pending` が消える | `pending` を残したまま（強制終了を模す）`uninstall` を打つと、止まった後に現れた Python は `unverified` に入り、消えずに `kept` で出る。次の `install` でも同じく締める。前からあった Python はどちらにも入らない | 差し替えた `run_uv` が 0 以外で終わっても `pending` が消え、その後に置いた Python は次の `install` で `installed` に入らない |
| `drop_pythons` | 番号が記録と同じディレクトリを消し、記録から外す | `apply=False` では消さずに同じ判定を返す | 同じ名前で番号の違うディレクトリ・`unverified` のディレクトリ・記録が読めないと `kept` |
| `sweep`（`plan`） | `apply` と同じ行を `removed`・`kept` で返し、ファイルを変えない。`replaced` に入れた `~/.local/bin/ndf` は `removed` と「置き換える」で、それが呼ぶ `relay.py` も `removed` | マーカーの無い上流を残すと下流も `kept` | 10.x のラッパーが動くと 10.x の対象とそれが呼ぶ先を `kept` |
| `write_rc`（`apply=False`） | 置く `ndf.sh` を `placed` で返し、書かない | — | マーカーの無い `ndf.sh` があると `kept` |
| `write_rc`・`remove_rc`（devbase でない環境） | `SHELL=/bin/bash` で `ndf.sh` を置き `~/.bashrc` に 1 行を足す。`remove_rc` で両方が消え、rc のほかの行は変わらない | 2 回打っても 1 行・シンボリックリンクの rc はリンクのまま実体に足す・`SHELL` が fish なら rc を書かず 1 行を返す・`claude=False` で PATH にあれば何も置かない | rc に書けないと `kept`・`ndf.sh` は置く |
| `bin_owner` | `ndf-cli` の symlink で `ndf-cli` | 無いと `absent`・11.x のマーカーのあるスクリプトで `legacy` | 利用者のスクリプト・別の tool を指す symlink で `other` |
| `sweep` | マーカーのある 11.x・10.x を消し、一覧に出す。上流の `unlink` だけを失敗させる（`ndf-relay.sh` の `unlink` を差し替えて `PermissionError`）と、それが読む `shellrc` と `relay.*` は消えずに `kept` になる。`~/.local/bin/ndf-relay` の `unlink` だけを失敗させると、その本文が指す設定ディレクトリの `relay.py`・`relay.root`・`relay.version` は `kept` になり、ほかの設定ディレクトリの `relay.*` は消える | 隣に `relay.py` の無い `relay.root` は `kept`・本文に `relay.py` のパスが無い `~/.local/bin/ndf` を残すと、すべての設定ディレクトリの `relay.*` が `kept` | マーカー無しを残す・10.x のラッパーが動くと 10.x とそれが呼ぶ `relay.*` を残す・`shellrc` を残すと同じ所の `relay.*` を残す・消せないと `kept` |
| `sweep`（`apply` と置き換え） | uv の実行ファイルの置き場が `~/.local/bin` の環境で `install` すると、`~/.local/bin/ndf` は `ndf-cli` のリンクになり、`removed` と「置き換えた」で出て、`relay.py` は消える | その後の `status` で `~/.local/bin/ndf` を `leftover` に出さない | — |
| `main`（`uninstall`、devbase でない環境） | `.ndf` が無くても `run_uv` に `tool uninstall ndf-cli` を渡す | `drop_pythons` を呼ばない | — |
| `launcher_hint` | 中身が違うと 1 行 | 等しい・環境変数が無いと None | 読めないと None |

## 古い名前の検査

満たす決定: 決定 7、受け入れ条件 6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `check` | `plugins/ndf/src/ndf/checks/legacy_entry.py` | 新設 | `check(scope: Scope, rules: dict[str, Any]) -> list[Finding]`（`run.py` の規則の型 `Rule` と同じ） | 表の `check.patterns` を、`check.paths` の下のファイルの本文から探し、`check.allowed_paths` を除いた一致を返す。プラグインの中のファイルは `ndf check` が既に集めた `scope.sources` の本文と、集めたときにたどったパスの一覧 `scope.walked` を使う。プラグインの外のファイル（`README.md`・`.claude/skills`）は `scope.repo_files` のグロブで引いて読む。Git のプロセスは起動しない |
| `Scope.walked` | `plugins/ndf/src/ndf/checks/model.py` | 変更 | `walked: list[Path] = field(default_factory=list)` | `run.collect` がプラグインの下をたどったときのパス（拡張子で絞る前）。規則がプラグインの下をたどり直さないために持つ |
| `collect` | `plugins/ndf/src/ndf/checks/run.py` | 変更 | `collect(plugin_root: Path, repo_root: Path, walked: list[Path] \| None = None) -> list[Source]` | `walked` を渡されるとそれを使い、渡されなければ今どおり `walk(plugin_root)` でたどる。`select` は、今 `collect` を呼んでいる 2 つの分岐（`--only` に集めたファイルを読む規則がある分岐と、すべての規則を当てる分岐）に入ったときだけ、`scope.walked = sorted(walk(scope.plugin_root))` を 1 回作って `collect` に渡す。`collect` を呼ばずに返る分岐（`--only toolchain`・`--only review-items` など、設定や表だけを読む規則の分岐）では作らず、プラグインの下をたどる回数は今どおり 0 回のまま |

表の `check` は次の 3 つのキーを持つ。

| キー | 中身 |
| --- | --- |
| `patterns` | 受け入れ条件 6 の正規表現 |
| `paths` | `plugins/ndf/src`・`plugins/ndf/skills`・`plugins/ndf/hooks`・`plugins/ndf/contracts`・`plugins/ndf/agents`・`README.md`・`.claude/skills` |
| `allowed_paths` | `plugins/ndf/contracts/domains/entry-legacy.json` |

規則が読むのは、`check.paths` の下にある通常のファイル（シンボリックリンクでないもの）である。シンボリックリンクは、指す先がファイルでもディレクトリでも読まず、たどらない。走査から除くディレクトリ（`checks/model.py` の `SKIP_DIRS`。`__pycache__`・`.venv`・`.pytest_cache`・`.git`・`.ruff_cache`）の下も読まない。この 2 つの条件は受け入れ条件 6 にも書いた（要求仕様書の受け入れ条件 6 の変更の記録）。規則は Git のプロセスを起動せずに、これらのファイルを読む。

`ndf check` が既に集めた入力（`run.collect`）は、プラグインの `bin/`・`hooks/` の外では決まった拡張子のファイルしか持たない。たとえば、追跡されている `plugins/ndf/skills/release/assets/slides/.npmrc` は入力に入らない（2026-12-04 に確かめた）。また、`run.collect` はリポジトリの中を指すシンボリックリンクも集める。そのため規則は、次の 3 つを合わせ、どれからもシンボリックリンクを除いて読む。

1. `scope.sources` のうち、`check.paths` の下にあるファイル。本文は集めたものを使い、読み直さない
2. `scope.walked` のうち、`check.paths` の下にあり、`scope.sources` に無いファイル。`run.collect` がたどったパスを使い、プラグインの下をたどり直さない。`walk` は `SKIP_DIRS` の下へ降りないので、そこにあるファイルは初めから入らない
3. プラグインの外の `check.paths`（`README.md`・`.claude/skills`）。ファイルならそのパスを、ディレクトリなら `<パス>/**/*` を `scope.repo_files` のグロブで引く（`.claude/skills` の下の `SKILL.md` などを拾う）。グロブの結果からも、パスの途中に `SKIP_DIRS` の名前を含むものを除く

2 と 3 のファイルはバイト列として読み、`check.patterns` をバイト列の正規表現（パターンを UTF-8 にしたもの）で探す。バイナリのファイルや UTF-8 として読めないファイルも飛ばさない。受け入れ条件 6 の `git grep` は `-I` を付けないので、バイナリのファイルの中の一致も数える。これと同じにするためである。1 の本文は UTF-8 で読めたもの（読めないファイルは `unparsable` が違反にする）なので、同じパターンを文字列として当てる。

これで、`ndf check` の全規則の実行 1 回あたりに起動するプロセスは増えず、プラグインの下をたどるのも 1 回のままで、拡張子によらず通常のファイルを見る。`git grep` と見るファイルが違うのは次の 3 点である。

| 違い | `git grep` | 規則 `legacy-entry` | 2026-12-04 の範囲での影響 |
| --- | --- | --- | --- |
| 追跡していないファイル | 見ない | 見る | CI はチェックアウトした追跡されたファイルだけを持つので無い。手元では余分に当たることがある |
| シンボリックリンク | リンク先の本文ではなく、リンクに記録されたパスの文字列を見る | 読まない | 範囲の中に追跡されたシンボリックリンクは無い（`git ls-files -s` のモード 120000 が 0 件） |
| `SKIP_DIRS` の下 | 追跡されていれば見る | 見ない | 範囲の中に追跡されたファイルは無い（`git ls-files` で 0 件） |

CI では、規則 `legacy-entry` を Pull Request の段階で打つ。`.github/workflows/script-structure.yml` の今の差分判定は、差分が NDF の検査の入力（`NDF_PATHS`）に当たるときだけ `ndf check` の全規則を打つ。`README.md` と `.claude/skills` は `NDF_PATHS` に無いので、これらだけを変えた Pull Request では規則が動かず、マージキューで初めて落ちる。そこで次のように変える。

- 環境変数 `LEGACY_ENTRY_PATHS: README.md .claude/skills` を足し、差分判定の手順で `legacy_entry=$(touched $LEGACY_ENTRY_PATHS)` を出力に足す
- 入力の当たった規則だけを打つ今の手順（`Check only the rules whose inputs changed`）の条件に `steps.scope.outputs.legacy_entry == 'true'` を足し、そのときは `--only legacy-entry` を並べる。差分が `NDF_PATHS` にも当たれば、今どおり全規則の手順が打つので、この手順は動かない
- `ndf check` を打つ回数は Pull Request 1 件につき多くても 1 回のままで、増えない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `check` | 表が読めない | 表の破損 | 読み込み | 止める | `ndf check` の `config_broken` | 再実行できる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `check` | `checks/experimental.py`（既定で動くものの中の参照を探す規則）・`checks/run.py` の `collect`・`checks/model.py` の `walk`・`Scope.repo_files` | 読んだ | `experimental` と同じく、集めた `scope.sources` の本文を読む形で書く。プラグインの下は `collect` がたどったパスを `Scope.walked` に残して使い、`walk` を 2 回呼ばない。プラグインの外は `Scope.repo_files` で引く。追跡されたファイルの列挙は新しく作らない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `check` | 一時のリポジトリで 0 件 | 除く箇所の中の一致は数えない・`run.collect` が集めない拡張子のファイル（`.npmrc` など）の中の一致も数える・`.claude/skills/<名前>/SKILL.md` の中の一致を数える・UTF-8 で読めないバイト列やバイナリのファイルの中の一致も数える・リポジトリの中と外のどちらを指すシンボリックリンクも、その先の本文を読まない（範囲の外のファイルを指すリンクの先に古い名前があっても 0 件）・`SKIP_DIRS` の下（`plugins/ndf/src/.venv` など）の古い名前は数えない | 範囲の中に古い名前を足すと 1 件 |
| `collect` | `walked` を渡すと `walk` を呼ばずにそれを使い、結果は渡さないときと同じ | `walked` を渡さないと今どおり | — |
| `select` | すべての規則を当てると `walk` を 1 回だけ呼ぶ | `--only toolchain`・`--only review-items` では `walk` を 1 回も呼ばない（差し替えた `walk` の呼ばれた回数で確かめる） | — |

## 本体の入口（`ndf --version` とランチャーの食い違いの確かめ）

満たす決定: 決定 3、受け入れ条件 2・3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_run` | `plugins/ndf/src/ndf/cli.py` | 変更 | 変えない | 最初の引数が `--version` なら `ndf <版>` を出して 0（サブコマンドの後の `--version` はそのサブコマンドへ渡す）。どのサブコマンドの前にも、`os.environ.pop("NDF_LAUNCHER_DIGEST", None)` で値を読むと同時に自分の環境から外し、その値で `launcher_hint` を呼び、返った行を標準エラーへ出す。外すので、この後に起動する子のプロセス（`ndf relay run` が起動する claude・tmux と、その中の hook と AI のコマンド）は値を引き継がず、その中の `ndf` は 1 行を出さない。`self` を `ndf.domains.entry.cli` へ振り分ける（振り分けの登録は、振り分け先の `entry.cli.main` と同じ Task 4 で足す。Task 2 では `--version` と食い違いの確かめだけを足す） |

`bin/ndf` は `export NDF_UV_BIN="$uv_bin"` を `exec` の前に足す。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_run` | `--version` が `plugin.json` の版を出す。`NDF_LAUNCHER_DIGEST` が違うと 1 行を出し、返った後の `os.environ` に `NDF_LAUNCHER_DIGEST` が無い（差し替えた振り分け先が受け取る環境にも無い） | `relay --version` はサブコマンドへ渡る・`NDF_LAUNCHER_DIGEST` が無いと何も出さない | — |

## 中継と SessionStart の後始末

満たす決定: 決定 6、受け入れ条件 5・6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_stop_for_major` | `plugins/ndf/src/ndf/domains/relay/wrapper.py` | 変更 | 変えない | 向け直しを行わず、`MAJOR_CHANGED_LINE` を出して止まる。`MAJOR_CHANGED_INSTALL_LINE` は消す |
| `_session_start` | `plugins/ndf/src/ndf/domains/hooks/main.py` | 変更 | 変えない | `_follow_relay` を呼ばない（関数ごと消す） |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_stop_for_major` | 起動先が分からない | 版の読めない更新 | 今と同じ（`ValueError`） | 止める | 今と同じ | 今と同じ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_stop_for_major` | `MAJOR_CHANGED_LINE` を出し、設定ディレクトリへ書かない | — | — |

## 案内の書き換え

満たす決定: 決定 5・決定 6、受け入れ条件 6・11

規則 `legacy-entry` が指す箇所を直す。2026-12-04 の `git grep` で当たったのは、`src` の 17 ファイル・`skills` の 6 ファイル・`contracts` の 2 ファイル・`README.md`・`.claude/skills` の 1 ファイルである。直し方は次の 3 つだけで、関数の仕様は変えない。

| 書かれていたもの | 直した後 |
| --- | --- |
| `ndf-relay run`・`bin/ndf-relay`・`relay.py run` | `ndf relay run` |
| `relay.py ls`・`relay.py <サブコマンド>` | `ndf relay ls`・`ndf relay <サブコマンド>` |
| `relay.py`・`relay.root`・`relay.version` の説明（`ndf relay install` が置く・向け直す） | 説明ごと消すか、ランチャーの説明へ置き換える |

`skills/install-wrapper/SKILL.md` は、手順を次の並びに書き直す（受け入れ条件 11）。

前提: uv があり、Claude Code か Codex に NDF のプラグインを入れて有効にしてある。ランチャーは導入済みのプラグインの `bin/ndf` を呼ぶので、プラグインが無いと「導入済みの NDF のプラグインが見つからない」で止まる。その場合は、先にプラグインを入れるよう案内する。

手順の初めに、利用者へ次の 3 点を示す。利用者が導入を頼んだこと（`/ndf:install-wrapper` を打ったこと）を同意とし、確認の質問は挟まない（設計の決定 9）。

- 導入がシェルの設定に行うこと: `ndf.sh`（PATH を足す 4 行と `claude` 関数）を、devbase ではシェルの設定のディレクトリに、それ以外では `~/.config/ndf/` に置き、`~/.bashrc` か `.zshrc` に読む 1 行を足す。10.x の `ndf-relay.sh` があれば消す。以後、端末で打つ `claude` は `ndf relay run` を通る
- 先に見る・選ぶ方法: `ndf self install --dry-run` で、変えるパス・操作・置くか消す中身を先に見られる。`--no-claude-function` を付けると `claude` 関数を置かずに入れる
- 戻せる範囲: `ndf self uninstall` で `ndf.sh`・rc の 1 行・入れた `ndf` は消える。消した 10.x の `ndf-relay.sh`・`shellrc` と古いエントリポイントは戻らない

手順 1 と 2 は、始める場所でどちらか 1 つを選ぶ（順に両方は打たない）。どちらも `uv tool install` は `ndf self install` の中で 1 回だけ走り、入れる置き場は `ndf self uninstall` が見る置き場と同じになる。

1. Claude Code の中から始めるとき: `ndf self install` を打ち、結果の `items` と `summary`（入れた `ndf` のパス）を利用者へ示す。Claude Code の中ではプラグインの `bin/ndf` が PATH にあるので、この 1 行で済む
2. Claude Code の外（`ndf` が無い端末）から始めるとき: 導入済みで有効なプラグインのディレクトリの `bin/ndf` を絶対パスで打つ。git の URL は使わない。動くのは利用者が入れたプラグインのコードだけで、`ndf self install` は同じディレクトリの `cli/` をローカルのパスとして入れる。devbase でも既定の置き場（作り直しで消える `~/.local`）へは入れず、残る置き場へ 1 回だけ入れる。打ったディレクトリが有効な導入でない（無効にした・別のプロジェクトの導入）と、`ndf self install` が何も変えずに `precondition` で止まり、そのパスを出す（設計文書の「入れ元の確かめ」）
   ```sh
   <プラグインのディレクトリ>/bin/ndf self install
   ```
   プラグインのディレクトリは、ランチャーと同じ条件（設計文書の「ランチャーの探し方」）で選ぶ。Claude Code なら `<CLAUDE_CONFIG_DIR か ~/.claude>/plugins/installed_plugins.json` の `ndf@<マーケットプレイス>` の要素のうち、`scope` が `user` か `projectPath` が今の作業ディレクトリかその祖先で、そのキーを `enabledPlugins` で `false` にしていない（管理・プロジェクト・ユーザーの設定）ものの `installPath`。Codex なら `<CODEX_HOME か ~/.codex>/plugins/cache/<マーケットプレイス>/ndf/<バージョン>`（`config.toml` で `enabled = true` のマーケットプレイスの、最も新しいバージョン）。どちらも `bin/ndf` が実行できるものに限る。手順書は、この 2 つの調べ方と、外れたときに `ndf self install` が止まることを載せる
3. PATH と `claude` 関数は新しいシェルから効く。今のシェルでは、結果の `summary` に出た `ndf` の絶対パスで以降の手順を打つ。新しいシェルでも効かないのは、bash と zsh 以外のシェルで rc を書かなかったとき（`warnings` に足す 1 行が出る。利用者がその 1 行を自分の rc に足す）と、利用者が置いたマーカーの無い `ndf.sh` があり、NDF が書かなかったとき（`items` に `ndf.sh` の `kept` が出る）である。以下の手順の `ndf` は、効かないときはこの絶対パスに読み替える
4. 新しいシェルで `ndf --version` を打って確かめ、`claude` で起動する（`claude` 関数が `ndf relay run` へ渡す。`--no-claude-function` で入れたときは `ndf relay run` を打つ）
5. 同じアカウントグループのほかのコンテナで 11.x の端末の `ndf`・`ndf-relay` を使っていたときは、そのコンテナでも手順 2 の 1 行を打つ（片付けで共有の `relay.py` が消え、入れ直すまで止まるため。Claude Code の中なら手順 1 でよい）
6. 外すときは `ndf self uninstall`

手順 2 の 1 行は、手順書に載せる前に、実装のブランチのコードで実際に打って確かめる。実装の PR を取り込む前に、`ndf` の無い環境（devbase のコンテナと、devbase でない環境の 2 つ）で打ち、終了コード・置いたパス・新しいシェルでの `ndf --version` を実装の PR の本文に残す。確かめられなかった環境があれば、取り込む前に PR の本文に書く。取り込んだ後は、受け入れ条件 11 のリリース後テストで、リリースしたプラグインのディレクトリから同じ 1 行をもう一度打つ。

取り込む前の確かめは、利用者の実際の環境に触れない使い捨ての環境で行う。`ndf self install` は `HOME`・`DEVBASE_SHELLRC_DIR`・uv の置き場から書き込み先を決め、片付けは `~/.claude`・共有の設定ディレクトリ・アカウントの登録簿の各ディレクトリも見る。そのため、それらをすべて一時のディレクトリへ向ける。ランチャーが起動する本体も実装のブランチのものにする。スプリントの実装と配布済みの版は同じ版番号を持ちうるので、`ndf --version` の版が一致しても、選んだコミットの本体を起動したとは言えない。そこで、候補が手順 1 のチェックアウトの 1 つだけになる環境で打ち、そのチェックアウトを外すと起動できなくなることも確かめる。

1. 実装のブランチの、確かめる時点のコミットを 1 つ決め、そのコミットを一時のディレクトリ `<T>` の下へチェックアウトする
2. 使い捨ての環境を `<T>` の下に作り、`env -i` で利用者の環境変数を引き継がずに、次の環境変数だけを渡して打つ。`HOME`（`<T>/home`）、`PATH`（システムの `/usr/bin:/bin` と uv の実行ファイルのディレクトリだけ）、`SHELL`（`/bin/bash`）、`CLAUDE_CONFIG_DIR`（`<T>/home/.claude`）、`CODEX_HOME`（空の `<T>/home/.codex`）、`XDG_BIN_HOME`・`XDG_DATA_HOME`・`XDG_STATE_HOME`・`XDG_CONFIG_HOME`・`XDG_CACHE_HOME`（`<T>/home` の下）、`UV_CACHE_DIR`（`<T>/uv-cache`）、`NDF_SHARED_CONFIG_DIR`（`<T>/shared`）、`NDF_ACCOUNTS_DIR`（空の `<T>/accounts`）。devbase の確かめでは `DEVBASE_SHELLRC_DIR` を空の `<T>/shellrc` にし、devbase でない環境の確かめでは渡さない。`UV_TOOL_DIR`・`UV_TOOL_BIN_DIR`・`UV_PYTHON_INSTALL_DIR` は渡さず、uv の既定が `<T>/home` の下になるようにする。`bin/ndf` は `XDG_CACHE_HOME` の下に本体の仮想環境を作って同期し、`uv sync` と `uv tool install` は uv のキャッシュに書くので、どちらも `<T>` の下へ向ける。`env -i` は環境変数を空にして始めるので、利用者のプロキシや認証の変数も子へ渡らない（2026-12-04 に `env -i HOME=<一時> bash --noprofile --norc` で、渡した `HOME` だけが見え、利用者のシェルの関数が無いことを確かめた）
3. `CLAUDE_CONFIG_DIR` の `plugins/installed_plugins.json` に、`ndf@` の行の `installPath` を手順 1 のチェックアウトの `plugins/ndf`、`scope` を `user` にした記録を 1 つだけ置く
4. その環境で `<T>/<チェックアウト>/plugins/ndf/bin/ndf self install --dry-run` と `self install` を打ち、新しいシェルで `ndf --version` と `type claude` を打つ。新しいシェルは `env -i`（手順 2 の変数）で `bash --noprofile --norc` を起動し、devbase の確かめでは `<T>/shellrc/*.sh` を、devbase でない環境の確かめでは `<T>/home/.bashrc` を明示して読ませる（利用者の rc を読ませない）。ランチャーと本体が同じコミットから来る。`type claude` が関数を返すこと、`--no-claude-function` で入れ直すと返さないことも見る
5. 起動した本体が手順 1 のチェックアウトであることを確かめる。同じ環境変数のまま、チェックアウトの `plugins/ndf/bin/ndf` の名前を一時的に変えて `ndf --version` をもう一度打つ。終了コード 3 と「導入済みの NDF のプラグインが見つからない（<探した所>）」の 1 行が出れば、候補はそのチェックアウトだけだったことになる。確かめた後に名前を戻す
6. devbase の確かめでは、撤去の前に Python の置き方を 2 つに分けて確かめる。手順 2 の空の `<T>/shellrc` から始めるので、uv の管理の Python は手順 4 の導入が新しく入れたものだけになる。(a) 管理の Python が実際に入ったこと: `$DEVBASE_SHELLRC_DIR/.ndf/python` の下にディレクトリがあり、`.ndf/python.json` の `installed` が空でなく `pending` が無く、`ndf-cli` の環境の `python` の実体がその下を指す。(b) Python の置き場の外に Python の実行ファイルもリンクも無いこと: `XDG_BIN_HOME`・`<T>/home/.local/bin`・`$DEVBASE_SHELLRC_DIR/.ndf/bin` と、そのほかの `<T>` の下に、`python`・`python3`・`python3.*` の名前のファイルや、`.ndf/python` の下を指すリンクが無い。(a) が成り立たないときは、(b) の確かめは意味を持たないので、確かめられなかったとして扱う
7. 同じ環境で `ndf self uninstall` を打ち、置いたものと `.ndf/python` の下の記録した Python が消え、`<T>` の外に何も書かれていないことを確かめる
8. PR の本文に、選んだコミット・終了コード・置いたパス・`ndf --version` と `type claude` の出力・手順 5 の終了コードと 1 行・手順 6 の (a) と (b) の結果を残す。パスはすべて `<T>`・`HOME`・`DEVBASE_SHELLRC_DIR` を起点にした相対の表記（`$DEVBASE_SHELLRC_DIR/.ndf/bin/ndf` など）で書き、実際の絶対パス・利用者名・アカウントの登録名を載せない

`<T>` は確かめの後に消す。利用者のログイン・導入の記録・Codex の置き場・シェルの設定・uv の置き場と取得のキャッシュ・本体の仮想環境のキャッシュ・アカウントの登録簿には触れない。
