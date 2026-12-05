# #5214 の詳細設計: uv の tool のランチャーと `ndf self`

設計文書 [issue-5214-design.md](./issue-5214-design.md) の構成要素と構造を、ファイルと関数の粒度へ下ろした文書である。

この文書の 2 つの語の意味: devbase は、開発用のコンテナを作り直しながら使う環境（イメージは別のリポジトリが持つ）である。ホームディレクトリはコンテナの中だけの層にあって作り直すと消え、共有ボリュームと作業ディレクトリは残る。アカウントグループは、同じ共有ボリュームを使う devbase のコンテナの集まりである。`~/.claude` とシェルの設定のディレクトリ（`DEVBASE_SHELLRC_DIR` が指すディレクトリ）の実体はその共有ボリュームにあるので、あるコンテナで `ndf self install`・`uninstall` を打つと、同じアカウントグループのほかのコンテナの `ndf` にも効く。

## 用語

この文書は設計書の語をそのまま使う。読み違えやすい語を次に挙げる。

| 用語 | 意味 |
| --- | --- |
| 方針の項目 | Claude Code の管理の源（サーバー管理設定・MDM の方針・管理の設定のファイル）が持つ設定の項目（Claude Code の説明の policy key）。キーは `enabledPlugins` に限らず、源の扱いを決める 2 つのキー（`wslInheritsWindowsSettings`・`managedSourcesBehavior`）を除くどれでもよい。Claude Code は、既定（`managedSourcesBehavior` が `first-wins`）では方針の項目を 1 つでも持つ最も上の源だけを使う。管理者が `managedSourcesBehavior` を `merge` にすると、方針の項目を持つすべての源を組み合わせる（[管理の源の組み合わせ方](https://code.claude.com/docs/en/managed-settings#how-claude-code-combines-managed-sources)）。ランチャーは、どちらの値でも `first-wins` と同じ選び方で有効の根拠にする源を選ぶ（「ランチャー」の `claude_decision` の箇条）。ファイルが無い源と、その 2 つのキーしか持たない源は、方針の項目を持たない |
| `relay.root` の向け直し | `relay.root` を、新しいプラグインルートへ書き換える処理。`relay.root` は、古いエントリポイント（`relay.py`）が呼ぶプラグインルートのパスを 1 行で持つファイルである。11.2 までは、2 つの経路で書き換えていた。1 つは `relay.py` 自身で、指す先が無くなったときに、同じ親の下の最も新しいバージョンのプラグインルートへ書き換えていた。もう 1 つは SessionStart（`_follow_relay`）と、ラッパーが大きな版上げで止まるとき（`_stop_for_major`）で、新しいバージョンへの切り替えのときに `relay/install.py` の `follow` で書き換えていた。この設計では `relay.root` を廃止する。`relay.py` は置かなくなり、片付けで消す（自身の書き換えの経路も一緒に無くなる）。`_follow_relay` と `_stop_for_major` からは `follow` の呼び出しを削除する |

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設、`-` は削除）:

```text
plugins/ndf/
├── cli/                                  * ランチャーのパッケージ ndf-cli
│   ├── pyproject.toml                    *
│   └── src/ndf_cli/                      * 責務ごとのモジュール（__init__・launch・claude・codex・codex_trust・sources・places・report・digest）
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

依存の向き: ランチャー（`ndf_cli`）は標準ライブラリだけを読み、NDF の本体を import しない（入れた先にはランチャーしか無い）。本体の `entry.cli` は、入れ元の確かめのためにだけ、同じプラグインルートの `cli/src` を import の経路に足して `ndf_cli.launch.candidates` を読む（判定を本体へ書き写さない）。本体の `launcher_hint` は、同じプラグインの `cli/src/ndf_cli/digest.py` をパスで読み込んで `package_digest` を使う（ダイジェストの計算を本体へ書き写さない）。プラグインのディレクトリにあるランチャーを読む 3 つの入口（台本として直に打つ `__init__.py`、`launcher_hint`、`own_root_ok`）は、読み込む前に `sys.dont_write_bytecode` を真にして、配布したプラグインや試用版のチェックアウトへ `__pycache__` を書かない。`python3 -I` だけではバイトコードの書き込みは止まらない。`launcher_hint` と `own_root_ok` は、読み込んだ後に元の値へ戻す。`ndf_cli` は本体を読まないので循環しない。`domains/entry` は `contracts`・`core`・`domains/relay/account_registry`・`domains/relay/registry` を読み、`relay` からは読まれない。`account_registry` からはアカウントの設定ディレクトリの一覧を、`registry` からは 10.x のラッパーの判定を得る。`checks/legacy_entry.py` は `contracts` だけを読む。循環は無い。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/cli/pyproject.toml` | 新設 | パッケージ `ndf-cli` と実行ファイル `ndf` の定義 | uv_build | — | — |
| `plugins/ndf/cli/src/ndf_cli/__init__.py` | 新設 | 台本として直に打たれたとき（`python3 -I <ルート>/cli/src/ndf_cli/__init__.py`）だけ、自分の親（`cli/src`）を `sys.path` の先頭に足し、PEP 366 のとおり `__package__` を決めて `launch.main` を呼ぶ。パッケージとして読まれたときは何もしない | 標準ライブラリ・`launch` | `ndf_cli` | — |
| `plugins/ndf/cli/src/ndf_cli/launch.py` | 新設 | 導入済みのプラグインを探して `bin/ndf` を exec する（端末の `ndf` のエントリポイント） | `claude`・`codex`・`places`・`report`・`sources`・`digest` | `ndf_cli.launch` | `main`・`survey`・`candidates`・`pick`・`origin`・`version_key`（新設） |
| `plugins/ndf/cli/src/ndf_cli/claude.py` | 新設 | Claude Code の導入を候補にしてよいかの判定（管理の源・利用者の設定・取得元の方針） | `places`・`report`・`sources` | `ndf_cli.claude` | `managed_sources`・`claude_decision`・`claude_blocker`・`marketplace_verdict`・`claude_survey`（新設） |
| `plugins/ndf/cli/src/ndf_cli/codex.py` | 新設 | Codex の導入を候補にしてよいかの判定（管理要件・設定の層・`features`） | `codex_trust`・`places`・`report`・`sources` | `ndf_cli.codex` | `CodexPaths`・`codex_managed`・`codex_blocker`・`merged_features`・`codex_layers`・`enabled_codex`・`codex_survey`（新設） |
| `plugins/ndf/cli/src/ndf_cli/codex_trust.py` | 新設 | Codex のプロジェクトのルートと信頼の判定（linked worktree の元のリポジトリを含む） | 標準ライブラリ | `ndf_cli.codex_trust` | `project_of`・`trust_map`・`trusted`・`git_trust_root`（新設） |
| `plugins/ndf/cli/src/ndf_cli/sources.py` | 新設 | 設定のファイル（JSON・TOML・plist）を読む。無いことと読めないことを分ける | 標準ライブラリ | `ndf_cli.sources` | `load`・`json_dict`・`toml_dict`・`toml_text`（新設） |
| `plugins/ndf/cli/src/ndf_cli/places.py` | 新設 | Claude Code と Codex の設定と導入の保存先（OS と環境変数で決まるもの） | 標準ライブラリ | `ndf_cli.places` | `claude_dir`・`codex_dir`・`default_managed`・`managed_preferences`（新設） |
| `plugins/ndf/cli/src/ndf_cli/report.py` | 新設 | 導入を調べた結果（候補と外した導入の案内）の形 | 標準ライブラリ | `ndf_cli.report` | `Survey`・`blocked_note`（新設） |
| `plugins/ndf/cli/src/ndf_cli/digest.py` | 新設 | ランチャーの中身のダイジェストの計算。ランチャーと本体の `launcher_hint` の両方が使う唯一の置き場 | 標準ライブラリ（本体がパスで読み込むので兄弟のモジュールを読まない） | `ndf_cli.digest` | `package_digest`（新設） |
| `plugins/ndf/src/ndf/domains/entry/__init__.py` | 新設 | パッケージ | — | — | — |
| `plugins/ndf/src/ndf/domains/entry/cli.py` | 新設 | `ndf self install`・`uninstall`・`status` | `place`・`legacy`・`core.result`・プラグインの `cli/src` の `ndf_cli`（`candidates` だけ。import の経路に足して読む） | `entry.cli` | `main`・`run_uv`・`launcher_hint`・`own_root_ok`（新設） |
| `plugins/ndf/src/ndf/domains/entry/place.py` | 新設 | ツールの置き場とシェルの設定のファイルを決め、置き場の持ち主と NDF が入れた Python を確かめる | `contracts` | `entry.place` | `Place`・`place_of`・`startup_files`・`rc_body`・`rc_line`・`shipped`・`write_rc`・`remove_rc`・`bin_owner`・`Receipt`・`receipt_of`・`dir_owner`・`claim_dir`・`PyDir`・`python_dirs`・`begin_pythons`・`record_pythons`・`drop_pythons`（新設） |
| `plugins/ndf/src/ndf/domains/entry/legacy.py` | 新設 | 古いエントリポイントを探して片付ける | `contracts.facts`・`relay.account_registry`・`relay.registry` | `entry.legacy` | `Leftover`・`config_dirs`・`sweep`（新設） |
| `plugins/ndf/contracts/domains/entry-legacy.json` | 新設 | 古い名前・マーカー・置き場と検査の範囲 | — | — | — |
| `plugins/ndf/contracts/limits/entry.self-lock.json` | 新設 | `ndf self install`・`uninstall` が置き場の錠を待つ上限（120 秒） | — | — | — |
| `plugins/ndf/contracts/schemas/io/self.args.schema.json` | 新設（生成物） | `ndf self` の引数の形。`ndf check --write-spec` が `cli.COMMANDS` の `self` と `entry.cli` のパーサーから生成する。手で書かない | `checks/spec_model`・`checks/spec_render` | — | — |
| `plugins/ndf/contracts/schemas/io/self.result.schema.json` | 新設 | `ndf self` の結果 JSON の形 | — | — | — |
| `plugins/ndf/docs/contracts/commands.md` など `ndf check --write-spec` の生成物 | 変更（生成物） | `self` のサブコマンドを足した後に作り直す | `checks/spec_render` | — | — |
| `plugins/ndf/src/ndf/checks/legacy_entry.py` | 新設 | 規則 `legacy-entry` | `contracts` | `checks.legacy_entry` | `check`（新設） |
| `plugins/ndf/src/ndf/checks/rules.json`・`run.py` | 変更 | 規則 `legacy-entry` の登録と、`collect` がたどったパスを `Scope.walked` に残す | — | `checks.run` | `collect`・`select`（変更） |
| `plugins/ndf/src/ndf/checks/model.py` | 変更 | 見る範囲 `Scope` にたどったパスを持たせる | — | `Scope` | `Scope.walked`（新設） |
| `plugins/ndf/src/ndf/cli.py` | 変更 | `--version`・`self` の登録・ランチャーの食い違いの確かめ | `identity`・`domains.entry.cli`（遅延 import） | `ndf.cli` | `_run`（変更） |
| `plugins/ndf/bin/ndf` | 変更 | 使った uv のパスを `NDF_UV_BIN` で渡す | — | — | — |
| `plugins/ndf/src/ndf/domains/relay/install.py` | 削除 | — | — | — | — |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | 変更 | `install`・`uninstall`・`status` の引数と振り分けを外す | — | `relay.cli` | `_install_run`・`_do_install`・`_emit_installed`・`_status_items`（削除） |
| `plugins/ndf/src/ndf/domains/relay/signals.py` | 変更 | 置き換えの一時ファイルに、元の所有グループを付けられるようにする | — | `relay.signals` | `replace_text`（引数 `gid: int \| None = None` を足す。これまでの `replace_text` は一時ファイルの名前を `.<名前>.<pid>.tmp` の固定の規則で決め、`O_TRUNC` で開くので、そのパスに既にあるファイルやリンクの先を切り詰めうる。`gid` を渡す経路では、一時ファイルを `tempfile.mkstemp(dir=<置き換える先と同じディレクトリ>, prefix=".<名前>.", suffix=".tmp")` で作る。`mkstemp` は乱数の名前を `O_CREAT \| O_EXCL` で排他的に新しく作り（既にあれば別の名前で作り直し、既存のファイルやシンボリックリンクを開かない）、権限は `0600` で始まる。作った直後、本文を書く前に、その `fd` に `os.fchown(fd, -1, gid)` と `os.fchmod(fd, mode)` を行い、引数 `guards: Guards \| None`（渡されたときだけ）の `before_write: Callable[[int, str], None] \| None` をその `fd` と一時ファイルのパスで呼ぶ（macOS の ACL はパスでしか見られないため）。本文を書き終えた後、名前を変える直前に、`guards` の `before_replace: Callable[[], None] \| None` を呼ぶ。`write_rc`・`remove_rc` は、2 つの関数を渡す。Linux では、一時ファイルが受け継いだ ACL を検査する関数を `before_write` に渡し、本文を書く前に検査する（下の「`write_rc`・`remove_rc`」の (iii)）。本文を書いた後では、受け継いだ ACL で読める別の利用者が、検査より前に一時ファイルの本文（rc に利用者が書いた秘密を含みうる）を読めるためである。判定のときに読んだ対象のファイルの実体と同じかを確かめ直す関数は `before_replace` に渡し、替わっていれば例外で置き換えを止める。`guards` の `exclusive: bool = False` が真なら、名前を変える代わりに一時ファイルをハードリンクで公開し（`os.link`。同じ名前が既にあれば `FileExistsError`）、一時の名前を消す。`write_rc` は `ndf.sh` が無いと判定したときにこれを使い、判定の後に現れたファイルを上書きしない。どこかで失敗したら一時ファイルを消して例外を投げ、元のファイルを変えない。`gid` を渡さない呼び手は今のまま） |
| `plugins/ndf/src/ndf/domains/relay/wrapper.py` | 変更 | 大きな版上げで止まるときに、`relay.root` の向け直し（`relay.root` を新しいプラグインルートへ書き換える処理。用語の節）をやめ、止まった旨の 1 行だけを出す | — | `Wrapper` | `_stop_for_major`（変更） |
| `plugins/ndf/src/ndf/domains/hooks/main.py` | 変更 | SessionStart の向け直しを外す | — | — | `_follow_relay`（削除）・`_session_start`（変更） |
| `plugins/ndf/src/ndf/identity.py` | 変更 | 古い名前を書いた説明の文を直す | — | — | — |
| `plugins/ndf/contracts/domains/env.json`・`ndf-files.json`・`launchers.json` | 変更 | 環境変数の行の追加（`ndf.sh` が PATH を足したときに書く `NDF_SELF_PATH` を含む）と意味の書き換え、`relay-copy-*` の行の削除 | — | — | — |
| `.github/workflows/script-structure.yml` | 変更 | Pull Request の差分判定に規則 `legacy-entry` だけの入力（`README.md`・`.claude/skills`）を足す | — | — | — |

## ランチャー

満たす決定: 決定 1・決定 2・決定 3、受け入れ条件 1・2・3・8・9

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `main` | `plugins/ndf/cli/src/ndf_cli/launch.py` | 新設 | `main(argv: list[str] \| None = None, environ: Mapping[str, str] = os.environ) -> int` | 候補を探し、選んだ `bin/ndf` を `os.execve` する。見つからなければ 1 行を出して 3 を返す。`__init__.py` が台本として打たれたときにこの `main` を呼ぶので、`ndf` が PATH に無いセッションで初めて入れるときに、手順書の Skill を読み込んだプラグインのディレクトリから `python3 -I <ディレクトリ>/cli/src/ndf_cli/__init__.py self install` で直に打てるようにする（設計文書の「ランチャーの探し方」） |
| `candidates`・`survey` | 同上 | 新設 | `survey(environ: Mapping[str, str], cwd: Path, managed: Path \| None = None, mdm: Sequence[Path] \| None = None, codex: CodexPaths \| None = None) -> Survey`・`candidates(<survey と同じ引数>) -> list[Path]` | `survey` は、Claude Code の導入の記録と Codex の保存先から、管理者の方針で許可を確かめられ、有効と確かめられ、`cwd` に当てはまる導入のプラグインルートの候補を、実体のパス（`Path.resolve`）で重なりを除いて並べる（`Survey.roots`）。あわせて、候補から外した導入ごとに、その導入のパスと外した理由の 1 行の組を返す（`Survey.notes`）。`main` は候補が 0 件のとき、この組から案内を出し、設定を読み直さない。`candidates` は `survey` の `roots` だけを返す（`ndf self install` の入れ元の確かめが使う）。`managed` は Claude Code の管理の設定のディレクトリ、`mdm` は MDM の plist のパス（macOS の `/Library/Managed Preferences/com.anthropic.claudecode.plist` と `/Library/Managed Preferences/<利用者名>/com.anthropic.claudecode.plist`。利用者名は環境変数 `USER` ではなく、OS のアカウント情報（`pwd.getpwuid(os.getuid())`）から求める。Linux は空）、`codex` は Codex の管理の設定の保存先（`managed_config.toml`・システムの `config.toml`・`requirements.toml`・macOS の `/Library/Managed Preferences/com.openai.codex.plist` と利用者別の同じ名前の plist）で、None なら OS ごとの既定（テストは差し替える） |
| `managed_sources` | `plugins/ndf/cli/src/ndf_cli/claude.py` | 新設 | `managed_sources(remote: Path, mdm: Sequence[Path], managed: Sequence[Path]) -> Managed \| None` | Claude Code の管理の 3 つの源を上から順に読む。`Managed.sources` は源ごとに重ねた設定の辞書で、順は、サーバー管理設定のキャッシュ `remote`（`<CLAUDE_CONFIG_DIR か ~/.claude>/remote-settings.json`）、`mdm` の plist（`plistlib`）、管理の設定のファイル（`managed` の並びを重ねたもの）である。`Managed.raw` は読んだファイルの辞書を 1 つずつ並べたもので、禁止リストと `forceRemoteSettingsRefresh` を探すのに使う（重ねると下のファイルの一覧が消えるため）。どちらも、読むときに別名のキー（`allowedMarketplaces`・`additionalMarketplaces`）を正式名へ寄せる。同じファイルに両方あれば正式名の値を残す。`Managed.remote` はキャッシュがあるか。ファイルは `Path.exists()` で確かめずに開き、開いたときの `FileNotFoundError`（と `NotADirectoryError`）だけを無い源とする。それ以外の `OSError`（権限が無いなど）・読めない・確かめた形でない源（`enabledPlugins` が表でない源を含む）が 1 つでもあれば None を返す。キャッシュの形は実物で確かめるまで判定に使わない（`claude_blocker`） |
| `project_of` | `plugins/ndf/cli/src/ndf_cli/codex_trust.py` | 新設 | `project_of(cwd: Path, markers: Sequence[str] = (".git",)) -> Path` | `cwd` から上へたどって最初に `markers` のどれか（ファイルかディレクトリ）を持つディレクトリ。無ければ `cwd`。Claude Code の判定は既定の `.git`、Codex の判定は、プロジェクトを除く設定（管理 → ユーザー → システム）のうち `project_root_markers` を持つ最初のものの値を渡す |
| `claude_decision`・`claude_blocker`・`marketplace_verdict` | `plugins/ndf/cli/src/ndf_cli/claude.py` | 新設 | `claude_decision(key: str, settings: Sequence[Mapping[str, Any]], sources: Sequence[Mapping[str, Any]]) -> str`・`claude_blocker(managed: Managed) -> str \| None`・`marketplace_verdict(name: str, known: Mapping[str, Any] \| None, managed: Managed) -> str \| None` | 設計文書の「Claude Code の有効の判定」。3 つともファイルを読まず、受け取った辞書だけで判定する。設定のファイルを読むのは `survey` だけで、どのファイルも 1 回の起動で多くて 1 回だけ読み、すべてのキーの判定と案内で使い回す。<br>`claude_blocker`: 次のどれかに当たれば理由を返す（Claude Code のどの導入も候補にしない）。サーバー管理設定のキャッシュがある（`Managed.remote`。形を確かめるまでは中身を判定に使わない）。`Managed.raw` のどれかの `forceRemoteSettingsRefresh` が偽でない。Claude Code が選ぶ源（方針の項目を持つ最も上の源。`managedSourcesBehavior` によらない）が `policyHelper` を持つ。<br>`marketplace_verdict`: マーケットプレイス `name` が管理者の取得元の方針で許可されると確かめられなければ、外す理由を返す。手順は表の下の「`marketplace_verdict`」の箇条にある。`known` は `<CLAUDE_CONFIG_DIR か ~/.claude>/plugins/known_marketplaces.json` で、`survey` は管理の源のどれかが取得元の方針を持つときだけ読む。<br>`claude_decision`: 返す値は `enabled`・`disabled`・`merge`・`merge-admin` の 4 つで、`enabled` だけを候補にする。手順は表の下の「`claude_decision`」の箇条にある。`settings`（作業ディレクトリのローカルの設定 → 作業ディレクトリの設定 → ユーザーの設定）は、要素を取り出したときに初めてそのファイルを読み、読んだ結果を覚える並びである（無い・読めないファイルは空の辞書）。そのため、管理の源で決まるときは管理以外の設定を読まない。<br>`managed_sources` には、管理の設定のファイルを読み込む順に渡す。最初に `managed-settings.json` を置き、続けて追加のディレクトリ（`managed-settings.d`）を `os.listdir` で列挙して、`*.json` から名前が `.` で始まる隠しファイルを除き、ファイル名の順に並べる。`managed_sources` は、この順に読んだファイルを `_compose` で 1 つの源にする。同じ単一の項目は後から読んだ値で上書きし、一覧はつなげて重複を除き、表は項目ごとに重ね、`extraKnownMarketplaces` は同じ名前の項目だけを置き換える。値まで重ねるのは、起動の判定が源の値を読む項目（`enabledPlugins`・`managedSourcesBehavior`・`policyHelper`・`strictKnownMarketplaces`・`extraKnownMarketplaces`）だけにする。ほかの項目は、方針の項目を持つ源を見分けるのに有無だけが要るので、後から読んだ値が `null` かどうかだけを残す。方針の項目を持つかは、Claude Code と同じく、値が `null` の項目を数えずに決める。ディレクトリが無いときは追加の設定が無いものとし、あるのに列挙できない（権限が無いなど）ときは管理の源を読めないときと同じに扱う |
| `codex_managed`・`codex_blocker`・`codex_layers`・`enabled_codex` | `plugins/ndf/cli/src/ndf_cli/codex.py` | 新設 | `codex_managed(paths: CodexPaths) -> CodexManaged \| None`・`codex_blocker(managed: CodexManaged) -> str \| None`・`codex_layers(codex_home: Path, cwd: Path, managed: CodexManaged, system: Path) -> CodexLayers \| None`・`enabled_codex(key: str, layers: Sequence[Mapping[str, Any]] \| None) -> bool` | 設計文書の「Codex の有効の判定」。<br>`codex_managed`: MDM の plist の `config_toml_base64`・`requirements_toml_base64`（base64 の TOML）、`managed_config.toml`、`requirements.toml` を 1 回ずつ読み、管理の設定（優先の高い順。MDM → ファイル）と管理要件を返す。`managed_sources` と同じく、開いたときに無いものだけを無いとし、あるのに開けない・読めないもの、MDM の値が base64 の TOML でないものが 1 つでもあれば None を返す。<br>`codex_blocker`: 次のどれかに当たれば、その項目の名前を返す（Codex のどの導入も候補にしない）。(1) どれか 1 つの管理要件の機能の表（`[features]` と旧名の `[feature_requirements]`）が、両方の名前がある・表でない・値が真偽値でも `runtime_agent_instances` の表（`enabled` は真偽値、`mode` は `dual_header` か `assertion_only`）でもない。(2) `plugins` の機能を固定する最初の管理要件（MDM → `requirements.toml`）の値が `true` 以外。(3) どれか 1 つの管理要件の `[marketplaces]` が、表でない・`restrict_to_allowed_sources` と `allowed_sources` 以外の項目を持つ・`restrict_to_allowed_sources` が真偽値でない・`allowed_sources` が表でない・`allowed_sources` の項目が Codex の取得元ルール（`source` は `git`・`host_pattern`・`local` のどれか、`url`・`ref`・`host_pattern`・`path` は文字列で、ほかの項目を持たない表）でない。各項目は省略でき、指定された項目の名前と型だけを確かめる（`source` も必須にしない）。(4) `restrict_to_allowed_sources` が `true`。(5) どれか 1 つの管理要件が `config_server` キーを持つ（値の形式は問わない。設定サーバーから届く方針を確かめられない）。<br>`merged_features(layers: Sequence[Mapping[str, Any]]) -> CodexFeatures \| None`: `layers`（`CodexLayers.layers`）の `[features]` を、Codex 0.173.0 の `merge_toml_values` と同じく下の層から重ね、重ねた表（`CodexFeatures.table`）と、項目ごとに値を決めた最も上の層の位置（`CodexFeatures.origin`）を返す。表でない `features` は、下の層の `features` をすべて置き換える。その上の層が表を置けば、下の層の項目を引き継がずに重ね直す。重ねた `features` が表でなければ None を返す。項目どうしは、表どうしなら項目ごとに上を優先し、それ以外は上の値で置き換える。ただし、構造を持つ機能（`runtime_agent_instances` など、Codex の `is_structured_feature_path` が挙げるもの）の真偽値と表の組み合わせでは、真偽値を表の `enabled` に入れ、`mode` などのほかの項目は残す。次の 3 つの判定は、`survey` が 1 回だけ求めたこの結果を使い、層を別に走査しない。<br>`features_blocker(features: CodexFeatures \| None) -> str \| None`: 管理要件の有無によらず、Codex 0.173.0 が設定を受理しない形なら理由の文を返す（無ければ None）。当たるのは、重ねた `features` が表でないとき（`features` が None）、重ねた `runtime_agent_instances` が受け付けない形のとき、重ねた `plugins` が真偽値でないときである。`runtime_agent_instances` が受け付ける形は、真偽値か、`enabled`（真偽値）と `mode`（`dual_header` か `assertion_only`）だけを持つ表である。表の項目はどちらも省略できる。`plugins` の型は、管理要件が `plugins = true` に固定していても確かめる。Codex 0.173.0 は機能の値を真偽値として読み、真偽値でなければ管理要件を当てる前に設定を拒むためである（[機能設定の型](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/features/src/lib.rs#L960-L1002)）。<br>`auth_mode_conflict(managed: CodexManaged, features: CodexFeatures) -> str \| None`: `[features.runtime_agent_instances]` の `mode` を持つ最初の管理要件の値（認証方式の固定）と、重ねた `runtime_agent_instances` の表に明示された `mode` を比べ、違えば理由の文を返す。固定が無いとき、重ねた値が真偽値のとき、表に `mode` が無いときは、管理要件の方式がそのまま使われるので None を返す。形は `features_blocker` が先に確かめる。<br>`survey` は、`features_blocker` か `auth_mode_conflict` が理由を返せば Codex のどの導入も候補にせず、管理者に確かめる案内を出す。<br>`plugins_feature_off(managed: CodexManaged, features: CodexFeatures, admin: frozenset[int]) -> str \| None`: 管理要件が `features.plugins` を固定していれば None（固定の値は `codex_blocker` が扱う）。固定が無ければ、重ねた `features` の `plugins` が `true` 以外のとき、その値を決めた層（`features.origin`）が管理者の層（`admin` は `CodexLayers.admin`。MDM・`managed_config.toml`・システム）なら `admin`、それ以外なら `user` を返す。重ねた `features` に `plugins` が無ければ、既定で有効なので None を返す（`survey` は Codex のどの導入も候補にせず、`user` なら利用者の設定を確かめる案内を出す）。<br>`codex_layers`: システムの設定のファイルがあるのに読めなければ None を返す（開けないときも同じ）。プロジェクトを除く設定（管理 → ユーザー → システム）の `project_root_markers` で `project_of(cwd, markers)` のルートを求め、同じ設定の `[projects."<パス>"]` の `trust_level` を項目ごとに上の設定を優先して重ねる。`cwd` からルートまでの各ディレクトリについて、そのディレクトリ → ルート → 信頼を引く Git のリポジトリの順で最初に見つかる値が `trusted` のときだけ、そのディレクトリの `.codex/config.toml` を読む。どの場所も、実体のパスを与えられたままのパスより先に引く。Git のリポジトリは、ルートのマーカーによらず、作業ディレクトリから上へたどった最初の `.git` から求める。ディレクトリならそのチェックアウト、ファイルなら、元のリポジトリの `worktrees/<名前>/gitdir`・`commondir` の記録がこの worktree と同じ共有のディレクトリを指すと確かめた元のリポジトリである。記録のファイルは、シンボリックリンクでない通常のファイルで 64 KiB 以内のときだけ読む。Git のリポジトリは、ディレクトリとルートで信頼が決まらないときに初めて求め、結果を使い回す（既定のマーカーなら、ルートの探索の結果も使い回す）。返す `CodexLayers.layers` は、管理 → 読んだプロジェクトの設定（`cwd` に近い順）→ ユーザー → システムの順で、`CodexLayers.admin` は、そのうち管理者が置く層（管理とシステム）の位置である。管理・システム以外の読めないファイルは無いものとして扱う。<br>`enabled_codex`: `layers` が None なら偽にする。`[plugins."<key>"]` の表に `enabled` の項目を持つ最初の層の値が `true` のときだけ真にする。Codex は設定を項目ごとに重ねるので、`enabled` を持たない表（MCP の設定だけを変える表など）は、下の層の値を消さない |
| `pick` | `plugins/ndf/cli/src/ndf_cli/launch.py` | 新設 | `pick(roots: Iterable[Path], prefer: Callable[[], Path \| None] \| None = None) -> Path \| None` | `bin/ndf` が実行でき、`plugin.json` の版を読める候補のうち版の最も大きいものを返す。`roots` は `candidates` が返した実体のパスで、解決し直さない。最も大きい版が複数並ぶときだけ `prefer` を呼び、返ったパスが並んだ候補にあればそれを、無ければ先のものを返す。`main` は `prefer` に、`origin` を呼ぶ関数を渡す。`origin` に渡すのは、自分のモジュールのファイルの、シンボリックリンクをたどる前の絶対パス（`os.path.abspath`）である。`Path.resolve()` でリンク先までたどると、uv がリンクで入れたときに、入れ元の記録がある `site-packages` から uv のキャッシュへ移り、入れ元を見失う |
| `origin` | 同上 | 新設 | `origin(module: Path) -> Path \| None` | このランチャーの入れ元のプラグインルートを返す。初めて入れるときと入れた後とで、同じ版の中から同じ導入を選ぶためである。プラグインのディレクトリから直に打ったときは、`<ルート>/cli/src/ndf_cli/` のモジュールの `<ルート>` を返す。`uv tool install` で入れたときは、`module` があるリンクをたどる前の `site-packages` で、uv が残す `ndf_cli-*.dist-info/direct_url.json`（[PEP 610](https://peps.python.org/pep-0610/)）の `file://<ルート>/cli` から、解決した `<ルート>` を返す。どちらでもなければ None |
| `version_key` | 同上 | 新設 | `version_key(text: str) -> tuple[int, ...] \| None` | `X.Y.Z`（`-` の後ろは外す）を数の組にする。読めなければ None |
| `package_digest` | `plugins/ndf/cli/src/ndf_cli/digest.py` | 新設 | `package_digest(package: Path) -> str` | パッケージの `.py` のファイルすべてを、パッケージの中の相対パス（`/` 区切り）の順に並べ、各ファイルの「相対パス・NUL・中身」を順に SHA-256 へ通した値（16 進）。パッケージのディレクトリが無ければ `FileNotFoundError`。ランチャーは自分のパッケージ（`launch.py` の親）に、本体の `launcher_hint` はプラグインの `cli/src/ndf_cli/` に使う。本体はこのファイルをパスで読み込んで同じ関数を呼び、計算を書き写さない |

- `main`
  - 事後条件: exec したときは戻らない。子の環境は呼び出し元の環境に `NDF_LAUNCHER_DIGEST=<package_digest(自分のパッケージ)>` を足したもの
  - 副作用: ファイルを読むだけで書かない
- `claude_decision`
  - 対象のプラグインのキー `key`（`ndf@<マーケットプレイス>`）が有効かは、管理の源で `false` を探す手順と、有効の根拠にする源を選ぶ手順を分けて、次の順に決める（設計文書の「Claude Code の有効の判定」）。管理の源を読めないときと、確かめられない方針があるときは、`survey` がこの関数を呼ぶ前に Claude Code のすべての導入を外す
    1. 管理の源のどれか 1 つでも `enabledPlugins[key]` が `false` なら `disabled`。Claude Code が選ばない源の `false` も数える
    2. 有効の根拠にする管理の源として、方針の項目（用語の節）を 1 つでも持つ最も上の源を選ぶ。その源の `enabledPlugins` の有無は問わない。`managedSourcesBehavior` の値（`first-wins`・`merge`・それ以外）によらず、この選び方にする
    3. 選んだ源が `enabledPlugins` に `key` を持てば、その値が `true` なら `enabled`、それ以外なら `disabled`
    4. 選んだ源が無いか、選んだ源の `enabledPlugins` に `key` が無ければ、管理の源の値は使わず、`settings` を上から読む。`enabledPlugins` に `key` を持つ最初のファイルの値が `true` なら `enabled`
    5. 手順 4 で決まらないとき、`managedSourcesBehavior`（この項目か方針の項目を持つ最も上の源から読む）が `merge` で、選んだ源より下の管理の源のどれかが `key` を `true` にしていれば、手順 4 の値が `false` なら `merge-admin`、項目が無ければ `merge` を返す。どちらでもなければ `disabled`
  - 手順 2 で `merge` を区別しないのは、ランチャーが、管理設定を評価する Claude Code の版を確かめられないためである。`merge` は Claude Code の v2.1.242 以降でだけ効き、それより前の版は `first-wins` で源を選ぶ（[すべての管理の源を組み合わせる](https://code.claude.com/docs/en/managed-settings#compose-every-managed-source)）。PATH の `claude` の版を読んでも、それが管理設定を評価する実体だとは限らない（別の `claude` が PATH にある・旧版へ処理を渡すラッパーがある）。`first-wins` の選び方は、選ばない下の源の `true` を根拠にしないので、どちらの版の Claude Code が評価しても、Claude Code で無効な NDF を端末から起動しない
  - この選び方の代償: `merge` の環境で、下の源だけが NDF を `true` にすると、Claude Code では有効な NDF をランチャーは候補から外す。手順 5 は、外した理由を同じ判定の中で返し、`survey` がその案内の 1 行を作る。`merge` では、利用者の設定ファイルの `enabledPlugins` に `key` の `true` を足せば候補になる。Claude Code はマーケットプレイスのプラグインを入れたときにその項目を書く（値はプラグインの `defaultEnabled` による。[enabledPlugins](https://code.claude.com/docs/en/settings-reference#enabledplugins)）ので、ふつうの導入ではこの代償は表れない。`merge-admin` は、利用者の設定に `false` がある場合である。Claude Code では管理設定の `true` が利用者の `false` より優先されるので、Claude Code では使える。ランチャーは起動しないが、利用者に設定を変えさせる案内は出さず、管理者に最も優先される管理設定で有効にするよう頼む案内を出す
- `marketplace_verdict`
  - 管理の源のどれも取得元の方針を持たなければ None（許可）を返す。持てば次の順に確かめ、どれにも当たらなければ None を返す
    1. `known` に `name` の取得元（`source`）の記録が無ければ「取得元の記録が無い」。Claude Code も、方針がある間は取得元を見つけられないマーケットプレイスのプラグインを読み込まない
    2. Claude Code が方針に使う源（`claude_blocker` の箇条と同じ）のうち `extraKnownMarketplaces` に `name` を持つ最も上の源の `source` が、記録の取得元と同じでなければ外す。Claude Code は、管理設定が同じ名前で指定した取得元へマーケットプレイスを置き換える
    3. 管理の源のファイル（`Managed.raw`）を 1 つずつ見て、`blockedMarketplaces` の項目のどれかが取得元に当たるか、当たるかを判定できない形なら外す。禁止の側は Claude Code と同じく広く当てる。取得元とホストとパスにそろえ、`.git` の有無・ref・`github` と `git`・`url` の違いを無視し、`github` の所有者の `*` も当てる。`hostPattern`・`pathPattern` は正規表現で当て、`skills-dir` は当てない
    4. Claude Code が方針に使う源のうち `strictKnownMarketplaces` を持つ最も上の源の一覧だけを使う（下の源に残った一覧は使わない）。その一覧に、`headers` を除いて完全に同じ項目か、`hostPattern`・`pathPattern` が当たる項目が 1 つも無いときは外す。Claude Code の `github` の所有者の `*` などの広い当て方は再現せず、外す側に倒す
  - `survey` は、`extraKnownMarketplaces` がそのマーケットプレイスを指定しているキーについて、`scope` が `managed` の導入だけを候補にする。利用者のスコープに残る前の取得元の導入を動かさないためである。`managed` の導入が無ければ、そのキーを外す
- `survey`
  - 事後条件: 候補は次の 2 つから得て、重なりは 1 つにする（設計文書の「ランチャーの探し方」）
    - Claude Code の導入の記録 `<CLAUDE_CONFIG_DIR か ~/.claude>/plugins/installed_plugins.json` の `plugins` のうち、キーが `ndf@` で始まる行の各要素の `installPath`。ただし、`scope` が `user` か `managed` か、`projectPath` が `cwd` かその祖先である要素に限る。管理の源（`managed_sources(<CLAUDE_CONFIG_DIR か ~/.claude>/remote-settings.json, mdm, <管理の設定のファイルの並び>)`）が None か、`claude_blocker` が理由を返せば、どの要素も候補にしない。そうでなければ、キーごとに `marketplace_verdict` が None で、`claude_decision(キー, <[cwd/.claude/settings.local.json, cwd/.claude/settings.json, <CLAUDE_CONFIG_DIR か ~/.claude>/settings.json] を、要るときに 1 回ずつ読む並び>, Managed.sources)` が `enabled` のものだけを候補にする。Claude Code はセッションを始めた作業ディレクトリの `.claude` を読むので、Git のルートではなく `cwd` の `.claude` を読む。スコープによらず同じ並びのファイルで判定する。管理の源と 3 つの設定のファイルは、条件の当てはまる NDF の導入が記録に初めて出たときに用意し、すべてのキーの判定で使い回す。記録に NDF の導入が無ければ、どれも読まない
    - Codex の保存先 `<CODEX_HOME か ~/.codex>/plugins/cache/<マーケットプレイス>/ndf/*` のディレクトリ。ただし、`enabled_codex("ndf@<マーケットプレイス>", layers)` が真のマーケットプレイスだけ。`ndf` のあるマーケットプレイスが 1 つでもあるときに、Codex の管理の設定の保存先を求め（macOS の利用者名もこのときに初めて求め、1 回の起動で使い回す）、`codex_managed` と `codex_layers` を 1 回だけ呼び、すべてのマーケットプレイスの判定で使い回す。`codex_managed` が None か、`codex_blocker`・`features_blocker`・`auth_mode_conflict` のどれかが理由を返すか、`plugins_feature_off` が真なら、Codex のどの導入も候補にしない。バージョンのディレクトリは、有効なマーケットプレイスのものだけを列挙する。外した導入のバージョンは、起動先を選べず案内が要るときにだけ列挙する
  - 外した導入の案内: 管理の源を読めない・確かめられない方針・取得元の方針・`merge`・`merge-admin` で外したときは、そのキーか製品の導入のパスと、外した理由の 1 行を `Survey.notes` に足す。`main` は候補が 0 件のときだけ、そのパスのどれかが `pick` と同じ確かめ（`bin/ndf` が実行でき、`plugin.json` の版を読める）を通る組の 1 行を出す。共有の導入記録には、ほかのコンテナからしか見えない導入も並ぶ。このコンテナから起動できない導入について、設定を変えれば起動できると案内しないためである

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `candidates` | 導入の記録が無い・JSON でない・形が違う | Claude Code を入れていない・記録の形が変わった | `json.load` と型の確かめ | 既定値で続ける（その源の候補を 0 件にする） | 無し | 再実行できる |
| `candidates` | Claude Code のプロジェクトかユーザーの設定が読めない | 設定の破損 | `json.load` | 既定値で続ける（その設定が無いものとして扱う。ほかの設定にも項目が無ければ無効） | 無し | 再実行できる |
| `survey` | Claude Code の管理の源（サーバー管理設定のキャッシュ・MDM の plist・管理の設定のファイル）のどれかがあるのに読めない・確かめた形でない（`enabledPlugins` が表でない）・追加のディレクトリがあるのに列挙できない | 設定の破損・権限・キャッシュの形の変化 | `managed_sources` の None（`json.load`・`plistlib.load`・`OSError`・形の確かめ）と `os.listdir` の `OSError` | 既定値で続ける（管理者の指定を確かめられないので、Claude Code の候補を 0 件にする） | 候補が 0 件なら `ndf: 導入済みの NDF（<製品かキー>）は、<理由>のため、端末の ndf から管理者の許可を確かめられないので起動しない。管理者に確かめる` を標準エラーへ、3（当たる製品かキーごとに 1 行。未導入のときの 1 行は出さない。そのパスのどれも起動できなければ出さない）。理由は「読めない管理設定」 | 管理者が設定を直せば再実行できる |
| `survey` | サーバー管理設定のキャッシュがある・Claude Code が方針に使う源が `policyHelper` を持つ・どれかの管理の源の `forceRemoteSettingsRefresh` が偽でない | サーバー管理設定を使う組織（キャッシュの形を確かめるまで）・管理者がヘルパーで方針を決める・サーバー管理設定を取得し直してから起動させる | `claude_blocker` | 既定値で続ける（ランチャーはヘルパーを動かさず、取得し直しもしないので、Claude Code の候補を 0 件にする。利用者の設定を変える案内は出さない） | 候補が 0 件なら同じ 1 行。理由は「管理設定の <項目>」か「形を確かめていないサーバー管理設定のキャッシュ」 | 管理者に確かめる。Claude Code の中では使える |
| `survey` | マーケットプレイスの取得元が、管理者の取得元の方針（`strictKnownMarketplaces`・`blockedMarketplaces`・`extraKnownMarketplaces`）で許可と確かめられない・管理者が取得元を指定したマーケットプレイスに `scope` が `managed` の導入が無い | 管理者が取得元を制限した・取得元の記録が無い・判定できない形の項目 | `marketplace_verdict` | 既定値で続ける（そのキーの候補を 0 件にする） | 候補が 0 件なら同じ 1 行。理由は「マーケットプレイスの取得元の方針（<項目か理由>）」か「管理者が取得元を指定したマーケットプレイスで、管理者の配った導入が無いこと」 | 管理者に確かめる |
| `candidates` | Codex のユーザーの `config.toml` が無い | Codex を入れていない・ユーザーの設定を置いていない | ファイルの有無 | 既定値で続ける（ユーザーの設定が無いものとして、ほかの設定（管理・信頼済みのプロジェクト・システム）の順で判定する。ユーザーの設定の `project_root_markers` は既定の `[".git"]`、プロジェクトの信頼は無いものとして扱う） | 無し | 再実行できる |
| `survey` | Codex のどの設定にも `[plugins."ndf@<マーケットプレイス>"]` の表が無い・システムの設定があるのに読めない | 有効にしていない・設定の破損 | `tomllib.load` | 既定値で続ける（そのマーケットプレイスか Codex のすべての候補を 0 件にする。有効と確かめられないものは起動しない） | 無し | 再実行できる |
| `survey` | Codex の管理の設定・管理要件（MDM の plist の値・`managed_config.toml`・`requirements.toml`）があるのに読めない・管理要件か設定の層の `features.plugins` が `true` 以外・`[marketplaces]` の `restrict_to_allowed_sources` が偽でない・管理要件が `config_server` キーを持つ・設定の層を重ねた `features` か `runtime_agent_instances` が Codex の受け付けない形（管理要件の有無によらない）・管理要件が認証方式（`features.runtime_agent_instances.mode`）を固定し、設定を重ねた結果に、管理要件と異なる `mode` が明示されている | 設定の破損・管理者がプラグインを止めた・取得元を制限した・設定サーバーの方針を確かめられない・Codex が起動を拒む | `codex_managed` の None と `codex_blocker` と `features_blocker` と `auth_mode_conflict` | 既定値で続ける（Codex の候補を 0 件にする。取得元の制限は、Codex の URL の正規化とホストのパターンの当て方を再現せず、外す側に倒す） | 候補が 0 件なら Claude Code と同じ形の 1 行（製品は Codex） | 管理者に確かめる |
| `main` | 候補が 0 件で、`ndf@` のキーのうち、スコープが今の作業場所に当てはまり、`bin/ndf` が実行できて版を読める導入を持つキーのどれかで `claude_decision` が `merge` | 管理者が `merge` で、優先の低い管理設定だけで NDF を有効にした | `survey` の `notes` | 止める | `ndf: 導入済みの NDF（<キー>）は、管理設定の managedSourcesBehavior が merge で、優先の低い管理設定だけが有効にしている。端末の ndf は、最も優先される管理設定か利用者の設定で有効と確かめられたものだけを起動する。<CLAUDE_CONFIG_DIR か ~/.claude>/settings.json の enabledPlugins に "<キー>": true を足すか、管理者に最も優先される管理設定で有効にするよう頼む` を標準エラーへ、3（当たるキーごとに 1 行。未導入のときの 1 行は出さない） | 利用者の設定に `true` を足すか、管理者が最も優先される管理設定で有効にすれば再実行できる |
| `main` | 上の行と同じで、`claude_decision` が `merge-admin`（利用者の設定に `false` がある） | 管理者が `merge` で配り、利用者が自分の設定で無効にした | `survey` の `notes` | 止める | `ndf: 導入済みの NDF（<キー>）は、管理設定の managedSourcesBehavior が merge で、優先の低い管理設定だけが有効にしている。利用者の設定に false があり、端末の ndf はこの組み合わせでは起動しない。利用者の設定は変えず、管理者に最も優先される管理設定で有効にするよう頼む` を標準エラーへ、3 | 管理者が最も優先される管理設定で有効にすれば再実行できる |
| `pick` | 候補が 0 件で、上の行のどれにも当たらない | プラグインを入れていない | `main` | 止める | `ndf: 導入済みの NDF のプラグインが見つからない（<探した所>）。Claude Code か Codex で NDF を入れ、/ndf:install-wrapper の手順で入れ直す` を標準エラーへ、3 | 再実行できる |
| `main` | exec が `OSError` | 実行の権限・パス | `os.execve` | 止める | `ndf: <パス> を起動できない（<理由>）` を標準エラーへ、3 | 再実行できる |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| ランチャーのバージョン | 設定値 | `plugins/ndf/cli/pyproject.toml` の `version`。パッケージの形に要るだけの固定の値で、ランチャーの食い違いの確かめには使わない（決定 3。比べるのはパッケージの `.py` のファイルすべての中身のダイジェスト） | `1.0.0` |
| 終了コード 3 | 定数 | `plugins/ndf/cli/src/ndf_cli/launch.py`（ランチャーは入れた先で本体の終了コードの表を読めないため、`precondition` と同じ値を 1 つだけ持つ） | 3 |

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
| `candidates`・`survey` | 記録の `installPath`（ユーザーの設定で `true`）と Codex の保存先の両方を返す | `CLAUDE_CONFIG_DIR`・`CODEX_HOME` の指定・`cwd` の祖先の `projectPath` の導入は入り、外の `projectPath` の導入は入らない。ユーザーのスコープの導入を作業ディレクトリの `.claude` の設定が `false` にすると入らず（`cwd` がサブディレクトリなら、そのサブディレクトリの `.claude` の `false` で入らない）、差し替えた管理の設定が `true` なら入る。管理の追加のディレクトリの `false` は管理のファイルの `true` より先に効く。管理のファイルの `false` と、追加のディレクトリの隠しファイル（`.override.json` など）の `true` が食い違っても入らない（隠しファイルを読まない）。差し替えた MDM の plist かサーバー管理設定のキャッシュの `false` は、管理のファイルとユーザーの `true` があっても入らない。方針の項目を持つ上の源（キャッシュ）に `enabledPlugins` が無く、下の源（管理のファイル）だけが `true` で、ユーザーの設定が `false` なら入らない（選ばれない源の `true` を使わない）。上の源（キャッシュ）が `managedSourcesBehavior` を `merge` にし、`enabledPlugins` を持たずにほかの方針の項目だけを持ち、下の源（管理のファイル）だけが `true` で、ユーザーの設定に項目が無ければ入らず、ユーザーの設定が `true` なら入る（`merge` でも `first-wins` と同じ選び方をする）。このとき `claude_decision` は、ユーザーの設定に項目が無ければ `merge`、`false` なら `merge-admin` を返す。`managedSourcesBehavior` が知らない値でも同じ選び方で決まる。信頼済みのプロジェクトの `.codex/config.toml` の `false` はユーザーの `true` より先に効き、信頼していなければ読まない。`cwd` がルートのサブディレクトリで、そこの `.codex/config.toml` が `false` なら、ルートの `true` があっても入らない。ルートが信頼済みでも、サブディレクトリを明示的に `untrusted` にすれば、そこの設定は読まない。信頼は管理の設定の `[projects]` からも決まる。macOS の MDM が強制した `config_toml_base64` の `false` は `managed_config.toml` の `true` より先に効く。管理要件の `features.plugins = false` と `restrict_to_allowed_sources = true` では入らず、プラグインに関わらない管理要件では入る。管理の設定が `strictKnownMarketplaces` に記録と同じ取得元か当たる `hostPattern` を持てば入り、空の一覧・`github` の書き方だけが同じ項目では入らない。`blockedMarketplaces` の所有者の `*`・`.git` の無い URL・判定できない形の項目では入らず、別のリポジトリだけなら入る。`extraKnownMarketplaces` が同じ名前で別の取得元を指定すると入らず、同じ取得元なら `scope` が `managed` の導入だけが入る。上の源（MDM）の許可リストが取得元を許可すれば、下の源（管理のファイル）に残った空の許可リストがあっても入る。同じファイルの正式名の許可リストが許可すれば、別名の空の一覧があっても入る。記録の取得元が `headers` を持っても、URL が同じ許可リストの項目で入る。`first-wins` で使われない下の源の `policyHelper` では止まらず、下の源の `forceRemoteSettingsRefresh` では止まる。Codex の管理の設定の `features.plugins = false` では入らない。linked worktree の中に独自のルートのマーカーがあり、元のリポジトリだけが信頼済みなら、そのディレクトリの `.codex/config.toml` の `false` で入らない。無効なマーケットプレイスのバージョンのディレクトリは列挙しない。`scope` が `managed` の導入は `projectPath` が無くても、管理の設定で `true` なら入る。信頼済みのプロジェクトの `.codex/config.toml` の表が `enabled` を持たない（MCP の設定だけ）なら、ユーザーの `true` で入る | 記録が壊れていると 0 件・どの設定にも `enabledPlugins` の項目が無い導入・`false` の導入と、`enabled` が `false` か表の無い Codex のマーケットプレイスは、キャッシュにあっても入らない・管理の設定のファイル・MDM の plist・サーバー管理設定のキャッシュのどれかが壊れている・`enabledPlugins` が表でない・追加のディレクトリを列挙できない（差し替えた `os.listdir` が `PermissionError`）と Claude Code の候補が 0 件・取得元の方針があるのに取得元の記録が無いと 0 件・MDM の値が base64 の TOML でないか `requirements.toml` が壊れていると Codex の候補が 0 件・サーバー管理設定のキャッシュがあると（空でも）Claude Code の候補が 0 件・管理設定と `requirements.toml` を開けない（差し替えた `Path.read_bytes` が `PermissionError`）と、それぞれの製品の候補が 0 件 |
| `project_of` | `.git` のディレクトリを持つ祖先を返す | `.git` がファイル（worktree）でも同じ・`markers` を替えるとそのマーカーで決まる | どの祖先にも無いと `cwd` |
| `pick`・`origin` | 版の最も大きい候補を返す。Claude Code の正式版と Codex の同じ版番号の試用版が並ぶとき、試用版のディレクトリから直に打っても、そこから入れたランチャー（`direct_url.json` が試用版の `cli` を指す）から打っても、差し替えた `os.execve` に試用版の `bin/ndf` が渡る | `11.10.0` と `11.9.9` の比べ・`-` の接尾辞・同じ版が並ぶと `prefer` の候補を選び、`prefer` が None か候補に無いと先のもの・版の小さい `prefer` は選ばない・同じ版が並ばないと `prefer` を呼ばない | `bin/ndf` の無い候補・版の読めない候補を外す・`direct_url.json` が無いと `origin` は None |
| `main` | 選んだ `bin/ndf` を引数のまま呼ぶ（差し替えた `os.execve` が受け取ったパス・引数・`NDF_LAUNCHER_DIGEST` を確かめる。子のプロセスは起動しない）。無効にした導入のディレクトリのモジュールから `self install` で呼んでも、`os.execve` に渡るのは `pick` が選んだ有効な導入の `bin/ndf` である。`self uninstall` で呼ぶと、同じ `bin/ndf` に `self uninstall` の引数がそのまま渡る（端末の `ndf` が無いときの撤去の打ち直しの入口） | 引数 0 個 | 候補 0 件で、案内の組（`Survey.notes`）が無いときは、未導入の共通の案内を 1 行だけ出して 3・`merge` で優先の低い管理設定だけが `true` にした導入しか無いときは、未導入の案内を出さず、`merge` のキーごとに 1 行を出して 3（キーが 2 つ（`ndf@a`・`ndf@b`）なら、それぞれのキーを含む 2 行）・`merge` でも、そのキーの導入の `bin/ndf` がこのコンテナに無い（共有の記録にほかのコンテナのパスしか無い）ときは、そのキーの行を出さない（ほかに当たるキーが無ければ未導入の 1 行）・利用者の設定に `false` があるキーは、利用者の設定を変える案内を出さず、管理者に頼む行を出す・`policyHelper` か `forceRemoteSettingsRefresh` があれば、その項目と管理者への確認を 1 行で出し、利用者の設定のパスを出さない・起動先の選択と案内は同じ読み取りから作る（差し替えた `_json_dict` が同じパスを 2 回読まない）・差し替えた `os.execve` が `OSError` で 3 と 1 行 |
| `digest` | 同じ中身のファイルで同じ値 | 空のファイル | — |

## 自分の導入（ndf self）

満たす決定: 決定 4・決定 5・決定 8・決定 9・決定 10・決定 11、受け入れ条件 1・5・7・9・10・11・12

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `main` | `plugins/ndf/src/ndf/domains/entry/cli.py` | 新設 | `main(argv: list[str]) -> int` | `install`・`uninstall`・`status` と `--dry-run`・`--no-claude-function` を振り分け、変える前の表示を標準エラーへ出してから変え、結果 JSON を出す |
| `own_root_ok` | 同上 | 新設 | `own_root_ok(root: Path, environ: Mapping[str, str], cwd: Path) -> bool` | `<root>/cli/src` を `sys.path` の先頭に足し、`ndf_cli.launch` から `candidates` を import して `candidates(environ, cwd)` を呼ぶ。返った候補の中に `root` と同じ実体のパスがあるかを返す。`import ndf_cli` だけでは `launch` のモジュールが読み込まれないので、`ndf_cli.launch` を名指しで import する。読めなければ偽 |
| `run_uv` | 同上 | 新設 | `run_uv(args: Sequence[str], place: Place, environ: Mapping[str, str], python_home: Path \| None = None) -> subprocess.CompletedProcess[str]` | `place` の置き場の環境変数と、`python_home`（`begin_pythons` が返した専用のディレクトリ）を足して uv を打つ |
| `launcher_hint` | 同上 | 新設 | `launcher_hint(root: Path, digest: str \| None, name: str, version: str) -> str \| None` | `digest` は、`_run` が環境から取り除いた `NDF_LAUNCHER_DIGEST` の値（無ければ None）。環境変数のマッピングは受け取らない。`name`・`version` は起動のときに読んだ `PluginIdentity` の値で、`plugin.json` を読み直さない。`digest` があり、`<root>/cli/src/ndf_cli/` の `package_digest`（同じプラグインの `digest.py` をパスで読み込んで呼ぶ）と違えば、入れ直しの 1 行 `<name>: 入れたランチャーがプラグイン <version> のランチャーと違う。<name> self install で入れ直す` を返す |
| `Place` | `plugins/ndf/src/ndf/domains/entry/place.py` | 新設 | `class Place(NamedTuple): tool_dir: Path \| None; bin_dir: Path \| None; python_dir: Path \| None; rc_file: Path \| None; shell_rcs: tuple[Path, ...]; lock: Path; record: Path \| None` | 置き場と錠。`tool_dir`・`bin_dir`・`python_dir` の `None` は、その置き場を uv の既定に任せることを表す（`rc_file`・`record` の `None` は、下に書くとおり、そのファイルを置かないことを表す）。`python_dir` があれば `--managed-python` で入れ、uv の Python の置き場は、その直下に NDF が作る専用のディレクトリ（`begin_pythons` が返す）にする。`rc_file` は `ndf.sh` のパスで、devbase でない環境ではシェルによらず決まる（前の導入が置いた `ndf.sh` を、今のシェルが fish などでも見つけて片付けるため）。`shell_rcs` はそれを読む 1 行を足す起動ファイル（devbase とほかのシェルでは空）。`shell_rcs` が空の devbase でない環境は、今のシェルが `ndf.sh` を読めないことを表し、新しく `ndf.sh` を置かない。`record` は足した起動ファイルの記録 `<XDG_STATE_HOME か ~/.local/state>/ndf/self.json`（devbase では None） |
| `place_of` | 同上 | 新設 | `place_of(environ: Mapping[str, str]) -> Place` | devbase のシェルの設定のディレクトリを示す環境変数 `DEVBASE_SHELLRC_DIR`（devbase のイメージが `/etc/environment` で設定する。2026-12-04 にこのコンテナで確かめた）がディレクトリを指せば `<dir>/.ndf/tools`・`<dir>/.ndf/bin`・`<dir>/.ndf/python`・`<dir>/ndf.sh`・錠 `<dir>/.ndf-self.lock`（`.ndf` の外）で、`shell_rcs` は空。無ければ置き場は None、`rc_file` は `SHELL` によらず `<XDG_CONFIG_HOME か ~/.config>/ndf/ndf.sh`、`SHELL` の名前が `bash` か `zsh` なら `shell_rcs` は `startup_files(SHELL の名前, environ)`、ほかのシェルなら `shell_rcs` は空。錠は `<XDG_STATE_HOME か ~/.local/state>/ndf/self.lock` |
| `startup_files` | 同上 | 新設 | `startup_files(shell: str, environ: Mapping[str, str]) -> tuple[Path, ...]` | 1 行を足す起動ファイル。`bash` なら `~/.bashrc` と、`~/.bash_profile`・`~/.bash_login`・`~/.profile` のうち最初にあるもの（どれも無ければ `~/.bash_profile`）、`zsh` なら `<ZDOTDIR か ~>/.zshrc`。撤去で 1 行を探すファイルは、この関数ではなく `remove_rc` が集める（下の行） |
| `rc_body` | 同上 | 新設 | `rc_body(bin_dir: Path, claude: bool) -> str` | マーカーの行、`_ndf_bin=<shlex.quote(str(bin_dir))>` の行、PATH を調べて足し、足したときだけ `NDF_SELF_PATH` に置き場を入れて export する `case` の行、`unset _ndf_bin` の行の 4 行と、`claude` が真なら `function claude {` のブロック（設計文書の `ndf.sh` の中身。中継へは `ndf relay run -- "$@"` で渡す）。パスはこの関数の中でだけ引用し、ほかの所で文字列として連結しない |
| `rc_line` | 同上 | 新設 | `rc_line(rc_file: Path) -> str` | rc に足す 1 行（`[ -n "${BASH_VERSION:-}${ZSH_VERSION:-}" ] && [ -f <q> ] && . <q>  # <マーカー>`。`<q>` は `shlex.quote(str(rc_file))`）。bash か zsh が読んだときだけ `ndf.sh` を読み、`~/.profile` を `dash` などが読んでも `ndf.sh` を読まない（設計文書の「rc の 1 行」） |
| `shipped` | 同上 | 新設 | `shipped(path: Path, kind: str) -> tuple[bool, int]` | ファイルの中身が NDF の配った形と同じかと、違う行の数。`kind` が `ndf.sh` なら `rc_body` の形（パスの 1 行と `claude` 関数の有無だけが違ってよい）と、`shellrc`・`ndf-relay.sh`・`bin-script`（11.x の `~/.local/bin` の `ndf`・`ndf-relay`）・`relay.py` なら、`entry.legacy` の `shipped_lines` を `known_paths` と一緒に呼んで比べる。型のパスの部分が旧版の書けた呼び先かの判定（下の `sweep` の「配った形と同じかの比べ方」）は `known_paths` の 1 か所にだけ置き、`bin_owner` の `legacy` と片付けの削除の候補は同じ判定を使う。そのため、片付けなら残す利用者が呼び先を書き換えた `ndf` を、`bin_owner` が `legacy` と見て `uv tool install --force` で上書きすることは無い。中身は比べるためにだけ読み、返りにも例外の文にも入れない |
| `write_rc`・`remove_rc` | 同上 | 新設 | `write_rc(place: Place, claude: bool, on_path: bool, apply: bool, acl_seen: dict[Path, AclSeen]) -> list[Leftover]`・`remove_rc(place: Place, apply: bool, acl_seen: dict[Path, AclSeen]) -> list[Leftover]` | `ndf.sh` を置くか消すかと、起動ファイルに `rc_line` を足すか除くかを判定し、`apply` が真ならそのとおりに変える。判定の詳細は表の下の「`write_rc`・`remove_rc`」の箇条にある |
| `bin_owner` | 同上 | 新設 | `bin_owner(path: Path, tool_dir: Path, receipt: Receipt) -> Owner`（`class Owner(NamedTuple): kind: str; ident: tuple[int, ...] \| None`） | 実行ファイルのパスの持ち主（`kind`）と、そのパスの `lstat` の印（`ident`。デバイス番号・inode 番号・大きさ・更新と変更の時刻・ハードリンクの数。無ければ None）。`kind` は `absent`（無い）・`ndf-cli`（`entry.legacy.is_uv_link(path, tool_dir, receipt.entries)` が真のリンク。リンク先が `tool_dir/ndf-cli/bin/<名前>` で、導入記録にリンク自体のパスとその `<名前>` の項目があるもの。片付けと同じ関数を使い、環境の中の別の実行ファイルへ向け直したリンクは `other`。導入記録は `receipt_of` が 1 回だけ読んだものを渡し、パスごとに読み直さない）・`legacy`（古いエントリポイントの表の 11.x のマーカーがあり、`shipped(path, "bin-script")` で配った形と同じで、片付けと同じくリンクでない通常のファイルで、ほかのハードリンクが無いスクリプト）・`other`（それ以外。マーカーがあっても配った形と違うスクリプトを含む）のどれか。`install` では置き場の `ndf` と前の導入の記録の各パスに使い、どれかが `other` なら uv を起動しない。呼び出し側（`main`）は、変える前の表示のときの `receipt_of` の返り（状態とパスの並びと、`entries.env` にある環境の実体の番号）と、各パスの `Owner` を保存し、uv を起動する直前に同じものを取り直して比べる（下の `main` の手順の「uv の直前の確かめ直し」）。マーカーがあって配った形と違うときは、止まる理由に違う行の数だけを入れる（中身は出さない） |
| `Receipt`・`receipt_of` | 同上 | 新設 | `class Receipt(NamedTuple): state: str; paths: tuple[Path, ...]; entries: entry.legacy.Entrypoints \| None`・`receipt_of(tool_dir: Path) -> Receipt` | `<tool_dir>/ndf-cli` と、その `uv-receipt.toml` の `[tool] entrypoints` の各 `install-path`（2026-12-04 に uv 0.13.12 で形を確かめた）。`entries` は `entry.legacy.uv_entrypoints` が返すもので、同じ記録の (name, install-path) の並び（`items`）と、その記録を読んだ `<tool_dir>/ndf-cli` のディレクトリの (デバイス番号, inode 番号)（`env`）を持つ（導入記録を開いて解析するのは、この 1 回だけ。環境が無い・記録が読めないときは `entries` が None）。環境の識別情報は `entries.env` の 1 か所だけに持ち、`Receipt` に別のフィールドとして写さない。uv の起動直前の確かめ直しで予告のときの環境と同じ実体かを比べるときも、リンクの持ち主を判定する `is_uv_link` も、同じ `entries.env` を使うので、2 つの判定が別の値を見ることは無い。予告のときと uv の起動直前に、それぞれ 1 回ずつ呼ぶ。`state` は `no-env`（ツールの環境が無い）・`no-receipt`（環境があるのに導入記録が無いか、`tomllib` で読めない・形が違う）・`ok`（読めた。`paths` が空でもよい）のどれか。記録の欠落と、削除の対象が空であることを分ける。`install` は `no-receipt` か、`paths` のどれかの `bin_owner` が `other` なら止まる。`uninstall` は `ok` で `paths` のすべてが `ndf-cli` か `absent` のときだけ `uv tool uninstall` を打ち、`no-env` なら飛ばし、それ以外は打たずに `kept` を出す |
| `dir_owner`・`claim_dir` | 同上 | 新設 | `dir_owner(place: Place) -> str`・`claim_dir(place: Place) -> bool` | `dir_owner` は読むだけで、devbase の `<dir>/.ndf` が `absent`（無い）・`empty`（空）・`ndf`（印 `owner.json` がある）・`other`（中身があって印が無い）のどれかを返す。`claim_dir` は錠の中で呼び、`absent` なら印を入れた一時のディレクトリ（`<dir>/.ndf.tmp-<乱数>`）を `.ndf` へ `os.rename` し、`empty` なら印を置いて真、`ndf` なら真、`other` なら何も書かずに偽を返す |
| `PyDir` | 同上 | 新設 | `class PyDir(NamedTuple): name: str; dev: int; ino: int` | `place.python_dir` の直下の 1 つのディレクトリ（導入ごとの専用のディレクトリ）の名前と実体の番号 |
| `python_dirs`・`begin_pythons`・`record_pythons` | 同上 | 新設 | `python_dirs(place: Place) -> frozenset[PyDir]`・`begin_pythons(place: Place) -> Path`・`record_pythons(place: Place) -> list[PyDir]` | NDF の uv が入れる Python は、`place.python_dir` の直下に NDF が作る専用のディレクトリ（名前は `uuid4` の 16 進）だけに入れる。uv へはそのディレクトリを `UV_PYTHON_INSTALL_DIR` で渡すので、uv の管理の Python はそこにしか置かれず、`--managed-python` の uv はそこの Python しか見つけない。名前は NDF の記録にしか現れないので、ほかの uv の処理がそこへ書くことは無い。`python_dirs` は直下のディレクトリを `os.stat`（symlink はたどらず、ディレクトリでないものは除く）で並べる。`begin_pythons` は uv の前に呼ぶ。`<dir>/.ndf/python.json` の `installed` に、今の番号が記録と同じディレクトリがあれば、最後に記録したものを返す（使い回すので、入れ直しのたびに Python を取得し直さない）。`python.json` があるのに NDF の記録と確かめられない（リンク・読めない・形が違う。`installed` の項目と `pending` が 1 つでも NDF の書く形（名前が `uuid4` の 16 進で、番号が整数）でない場合を含む）ときは、記録を空と見なして上書きせず、専用のディレクトリも作らずに `BrokenPythonRecord` を投げる。上書きすると、前に入れた Python を撤去で追えなくなるためである。`install` は変える前の表示より前に `python_record_ok` で同じことを確かめ、`precondition` で止まる。記録が無い（初めての導入）ときは空の記録から始める。使い回せるものが無ければ `os.mkdir`（既にあれば失敗する）で専用のディレクトリを作り、その番号と始めた時刻を `pending` に書いてから返す。`record_pythons` は記録の締めで、`pending` があれば、その名前のディレクトリの今の番号が `pending` と同じなら `installed` に足し、`pending` を消して、足したものを返す（`pending` が無ければ何もせず空を返す）。uv の成否や中断によらず足すのは、そのディレクトリを作ったのが NDF で、中へ書くのが NDF の起動した uv だけだからである。番号が違う・ディレクトリが無いときは `installed` に足さずに `pending` だけを消す（撤去で消さない）。`install` は uv の成否によらず `finally` で `record_pythons` を呼ぶ。`install` と `uninstall` は、`.ndf` の持ち主を確かめた後、`.ndf` の下を変える最初の操作として `record_pythons` を呼ぶ（強制終了で残った `pending` を締める）。書き込みは `signals.replace_json` |
| `drop_pythons` | 同上 | 新設 | `drop_pythons(place: Place, apply: bool, tool_gone: bool) -> list[Leftover]` | `tool_gone` は、ツールの環境が無いことを表す。真になるのは、uv の撤去を打って 0 で終わった（`apply=False` では打つと決めた）ときと、錠の中の `receipt_of` が `no-env`（ツールの環境が初めから無い）だったときである。後者は、前の撤去が uv の撤去の後、Python の削除の前に中断したときと、`uv tool install` が Python を取得した後に環境を作れずに失敗したときに当たる。専用のディレクトリの名前は NDF の記録にしか現れず、使うのは NDF のツールの環境だけなので、環境が無ければ使う者は無い。`tool_gone` が偽（環境があるのに uv の撤去を打たなかった・失敗した）なら、どれも消さず、記録にある Python を `kept` と「ツールの環境が残っているので消さない」で返す。真なら、`installed` の各要素について、同じ名前のディレクトリの今の番号が記録と同じなら `removed`（`apply` なら `shutil.rmtree` で消して記録から外す）、違う・無い・記録が読めないなら `kept` と理由。`installed` に無いディレクトリ（NDF が作ったと記録していないもの）は `kept` と「NDF が作ったと記録していない」で出す。`uv` を起動しない |
| `Leftover` | `plugins/ndf/src/ndf/domains/entry/legacy.py` | 新設 | `class Leftover(NamedTuple): path: Path; action: str; reason: str` | 結果の `items` の 1 行。`action` は `install`・`uninstall` で `placed`（置いた）・`removed`（消した）・`kept`（残した）、`status` で `present`（ある）・`absent`（無い）・`leftover`（片付けの対象が残っている）のどれか |
| `config_dirs` | 同上 | 新設 | `config_dirs(environ: Mapping[str, str]) -> list[Path]` | `~/.claude`・`CLAUDE_CONFIG_DIR`・`NDF_SHARED_CONFIG_DIR`・登録済みの各アカウントのディレクトリを、実体のパスで重なりを除いて並べる |
| `sweep` | 同上 | 新設 | `sweep(environ: Mapping[str, str], mode: str, replaced: frozenset[Path] = frozenset(), tool_dir: Path \| None = None) -> list[Leftover]` | 表の対象を探して判定する。`mode` は `apply`（消す）・`plan`（`apply` と同じ判定で消すか残すかを決め、消さずに `removed`・`kept` と理由を返す）・`status`（判定せず、残っている対象を `leftover` で並べる）のどれか。`replaced` は、`uv tool install --force` が `ndf-cli` のリンクで置き換える（`plan`）か置き換えた（`apply`）表の対象のパスである。`tool_dir` は、`main` が決めた uv のツールの置き場である。`install`・`uninstall` は、置き場を決める手順で得たパス（devbase では `<dir>/.ndf/tools`、それ以外では `uv tool dir` が返したパス）を渡す。`status` は uv の起動を増やさないよう `uv tool dir` を打たず、`ndf` の有無を見るために打つ 1 回の `uv tool list --show-paths` の出力から、`ndf-cli` の環境のパスの親を渡す（devbase でも同じ出力から得る。`ndf-cli` が一覧に無ければ None）。`status` の手順は、`uv tool list --show-paths` → `ndf.sh` と rc の 1 行の状態 → `sweep(mode="status", tool_dir=…)` の順である。どの `mode` でも、表の対象の位置にある `ndf-cli` のリンク（リンク先が `<tool_dir>/ndf-cli/bin/<名前>` で、`<tool_dir>/ndf-cli/uv-receipt.toml` の `[tool] entrypoints` に、`install-path` がリンク自体のパスで `name` がリンク先の `<名前>` の項目が記録されているもの）は古いエントリポイントとして扱わない。導入記録は `tool_dir` から組んだパスでだけ開く。`tool_dir` を開いた後、その中の `ndf-cli` をリンクをたどらずにディレクトリとして開き、さらにその中の `uv-receipt.toml` をリンクをたどらずに開いて、通常のファイルのときだけ読む。`ndf-cli` がリンクなら導入記録を読まず、置き場の `ndf` のリンクは利用者が置いたものとして残す。パスの末尾だけでなく `ndf-cli` もたどらないのは、リンクの先にある別のファイルを導入記録として読まないためである。リンク先の親ディレクトリから導入記録のパスを組まないのは、利用者が置いたリンクの先にある別のファイルを読まないためである。`tool_dir` が None のときと、ほかのリンクは利用者が置いたものとして残し、上流として扱う |

- `main`（`install`）
  - 事後条件: uv の tool に `ndf-cli` が入り、`write_rc` が置くと決めた場合（`write_rc` の (1) と (3)。(3) で今のシェルが bash・zsh 以外のため新しく置かない場合と、(2) の新しく何も置かない場合を除く）はマーカーのある `ndf.sh` があり、表の対象のうちマーカーのあるものが無い。`--dry-run` では何も変わらない
  - 手順: 前半は確かめるだけで、錠のファイルと、無ければ作るその親のディレクトリ（事前条件）のほかは何も書かない。錠を取る（`.ndf` の外）→ `own_root_ok`（偽なら止まる）→ 置き場を決める（devbase でなければ `uv tool dir`・`uv tool dir --bin` を `run_uv` で聞く）→ devbase なら `dir_owner`（`other` なら止まる）→ 置き場の `ndf` の `bin_owner` と、`receipt_of` の前の導入の記録の各パスの `bin_owner`（どれかが `other`、または `no-receipt` なら止まる）→ 変える前の表示（前の導入の記録の各パスと持ち主を含む）。ここまでで止まるときは `precondition`（`own_root_ok`・`dir_owner`・`bin_owner`・`receipt_of`）で、錠のファイルとその親のディレクトリのほかは、`owner.json` も `python.json` も、どのファイルも変えない。後半で初めて書く。devbase なら `claim_dir`（`absent`・`empty` の `.ndf` に印を置く）→ `record_pythons`（残った `pending` の締め）→ `begin_pythons`（返った専用のディレクトリを `run_uv` の `python_home` に渡す）→ uv の直前の確かめ直し → `uv tool install --force` → `finally` で `record_pythons`（`claim_dir`・最初の `record_pythons`・`begin_pythons`・`finally` の `record_pythons` の 4 つは devbase だけで行い、`uv tool install --force` はどの環境でも行う）→ `write_rc(apply=True)` → `sweep(mode="apply", replaced=…)` → 錠を解く。`claim_dir` は錠の中で `dir_owner` の直後と同じ状態を見るので、前半の確かめを通った後に偽を返すことは無いが、偽なら同じく何も書かずに止まる
  - uv の直前の確かめ直し（`install`・`uninstall` で同じ）: uv を起動する直前に、次の順で行う。(1) uv 自身の置き場の錠（`<ツールの置き場>/.lock`）を、待たずに取る（`fcntl.flock` の `LOCK_EX | LOCK_NB`）。ツールの置き場か `.lock` が無ければ、uv 自身と同じく作ってから取る（uv も錠を取るときに無ければ作る。[ロックファイルの作成](https://raw.githubusercontent.com/astral-sh/uv/0.11.12/crates/uv-fs/src/locked_file.rs#L303-L338)）。ファイルが無いときに錠を取らずに進むと、確かめている間に別の uv が錠を作って記録を書き換えられるためである。止まり方は、錠を取れなかった理由で分ける。ほかの処理が錠を持っていて取れない（`BlockingIOError`）ときは、別の処理が置き場を使用中であることを表示し、uv を起動せずに `stopped`・`precondition` で止まる。置き場のディレクトリか `.lock` を作れない・開けない（書き込みの権限が無いなど）ときは、作れなかった・開けなかったパスと OS の失敗の理由を表示し、uv を起動せずに `stopped`・`precondition` で止まる。この場合は待っても直らず、利用者はそのパスの権限を直す必要があるためである。(2) 錠を持ったまま、変える前の表示のときに保存した `receipt_of` の返り（状態と `install-path` の並びと、ツールの環境 `<ツールの置き場>/ndf-cli` の実体の番号）と、置き場の `ndf` と各 `install-path` の `Owner`（`kind` と `ident`）を取り直して比べる。記録の状態かパスの並びが変わった、ツールの環境の実体の番号が変わった（同じパスの一覧を持つ別の環境やリンクに置き換わった）、どれかの `kind` か `ident` が変わった、新しく増えたパスがある、のどれかなら、錠を放して uv を起動せずに `stopped`・`precondition` で止まり、変わったパスを理由に出す。実体の番号として比べる値は、`entries` があれば `entries.env`、無ければ None とする。初回の導入（`no-env`）と導入記録の読めない環境（`no-receipt`）では `entries` が None なので、`entries.env` を直接読むと uv を起動する前に `AttributeError` で止まるためである。予告のときも直前も `no-env` なら、どちらも None で一致し、進む。(3) 錠を放してから uv を起動する。錠を持ったまま確かめるので、確かめている間に別の uv が記録を書き換えることは無い。放してから NDF の起動した uv が錠を取るまでの間に別の uv が錠を取って記録を書き換えた場合は防げない（下の隙間）。止まるまでに書いたもの（devbase の `.ndf` の印と、`begin_pythons` の専用のディレクトリの記録）は、`finally` の `record_pythons` で締め、次の撤去で片付く。並行する NDF の外の uv（利用者が打った `uv tool install` など）は NDF の錠（`.ndf-self.lock` など）を取らないので、錠を放してから uv が導入記録を読むまでの間に別の uv が記録を書き換えた場合は防げない。この間は短いとは限らない。uv の導入は、置き場の錠を取る前に Python の探索や取得を行い（[uv 0.13.12 の導入処理](https://raw.githubusercontent.com/astral-sh/uv/0.13.12/crates/uv-tool-commands/src/install.rs#L134-L149)）、錠を別の uv が持っていれば、その変更が終わるのを待ってから導入記録を読む（[ロック取得と導入記録の読み込み](https://raw.githubusercontent.com/astral-sh/uv/0.13.12/crates/uv-tool-commands/src/install.rs#L453-L465)）。その間に記録へ増えたパスは、予告に無くても uv が上書き・削除しうる。この隙間も設計承認の C4 の行に書く
  - `replaced`: 置き場の `ndf` の `bin_owner` が `legacy` で、そのパスが表の対象（`~/.local/bin/ndf`）と同じ実体なら、そのパスを入れる。devbase でない環境で uv の実行ファイルの置き場が `~/.local/bin` のときに起きる。`sweep` はこの行を `removed` と「uv の ndf で置き換える」（`plan`）・「uv の ndf で置き換えた」（`apply`）で出し、`with` をたどって残す範囲を広げる起点にしない
  - 変える前の表示: 実際に変える関数と同じ判定を、変えずに通した結果である。入れる置き場、uv が入れ直しで消す前の導入の記録の各パスと持ち主、`write_rc(apply=False)` の結果（置くなら `ndf.sh` のパスと `rc_body` の全文、置き直すか消すなら前の `ndf.sh` のパスと「配った形と同じ」、rc に足すならそのパスと `rc_line`、マーカーの無いか配った形と違う `ndf.sh` があれば `kept` と理由と違う行の数）、`sweep(mode="plan")` の結果（消すパスと「配った形と同じ」かマーカーの行。マーカーが無い・配った形と違う・10.x のラッパーが動いている・残すファイルが読む先であることによる `kept` と理由）を出す。既存のファイルの中身は出さない。`unlink` の失敗だけは表示の時点で分からないので、表示の最後に「消せなかったものは結果の items に kept で出る」を 1 行出す
  - `--dry-run`: 錠を取らず、`own_root_ok` を同じく確かめ、`claim_dir` の代わりに `dir_owner` を使い（`absent`・`empty` なら「作る」と表示する）、何も作らずに変える前の表示までで終わる。変えないのは設計文書の「`--dry-run` が変えないもの」の利用者の環境で、`bin/ndf` が本体を動かすために作る本体の仮想環境はそれに含めない。`items` は表示と同じ操作を `placed`・`removed`・`kept` で持ち、`metrics.dry_run` を真にする。`summary` は予告であることを文で書く。結果の形は `contracts/schemas/io/self.result.schema.json` に手で書き、`metrics` に `ndf_path`（文字列）・`dry_run`（真偽値）・`claude_function`（真偽値。`ndf.sh` に `claude` 関数を置いたか）を持たせる
  - 引数の形: `self.args.schema.json` は手で書かない。今の引数の契約の生成に載せる。`ndf.cli.COMMANDS` に `self`（→ `ndf.domains.entry.cli`）を足し、`entry.cli` の引数は argparse のパーサーで定義する。`checks/spec_model.commands` がそのパーサーから引数の木を抜き出し（`spec_args.extract`）、`checks/spec_render.render` が `contracts/schemas/io/self.args.schema.json` とコマンドの一覧の文書を生成する。生成物は `ndf check --write-spec` で作り直してコミットする。抜き出せない形の引数にする場合だけ、手書きの引数の表（`manual-args`）に行を足す
  - 事前条件: 錠のファイルの親ディレクトリ（devbase では `<dir>`。シェルの設定のディレクトリそのものなので作らない。それ以外では `<XDG_STATE_HOME か ~/.local/state>/ndf` を `os.makedirs(parent, mode=0o700, exist_ok=True)` で作る）を用意してから、`place.lock` の錠を `entry.self-lock` の秒数まで待って取る（`signals.held` は親ディレクトリを作らないため）。取れなければ何も変えずに `stopped`・`busy`。親ディレクトリを作れなければ `stopped`・`config_broken` で、理由にそのパスを出す
  - 副作用: 錠の中で、`uv tool install --force <root>/cli`（`place.python_dir` があれば `--managed-python`）の起動・ファイルの書き込みと削除を行い、終わってから錠を解く
- `main`（`uninstall`）
  - 事前条件と錠は `install` と同じ。`.ndf` の持ち主は `dir_owner` で確かめ、`uninstall` は `.ndf` を作らない
  - 手順: 錠の中で、devbase で `dir_owner` が `ndf` なら `record_pythons`（残った `pending` の締め）を呼ぶ。次に `receipt_of` と各パスの `bin_owner` で uv の撤去を打つかを決める。まず、撤去の対象と判定の結果を変える前の表示として出す（uv の撤去を打つなら消すツールの環境のパスと、導入記録の各 `install-path` と持ち主。打たないならその理由と、`no-receipt` か `other` のパス。`remove_rc(apply=False)`（消す `ndf.sh` のパスと除く rc の 1 行）・`sweep(mode="plan")`・`drop_pythons(apply=False, tool_gone=<打つと決めたか、`receipt_of` が `no-env` か>)` の結果）。表示を出した後、uv で撤去すると決めた場合は、起動の直前に `install` と同じ「uv の直前の確かめ直し」で導入記録と各パスを確かめ直す。変わっていれば uv を起動せずに止まり、同じ場合だけ `uv tool uninstall ndf-cli` を打つ。続けて `remove_rc(apply=True)`・`sweep(mode="apply")`・`drop_pythons(apply=True, tool_gone=<打って 0 で終わったか、`receipt_of` が `no-env` だったか>)` を行う。uv がツールの環境を消した後、Python の片付けが終わる前に撤去が中断した場合は、打ち直したときに `receipt_of` が `no-env` を返す。このときは uv の撤去を打たずに、Python の片付けを続ける（`drop_pythons` の `tool_gone` が真になる）。打ち直すときには端末の `ndf` が消えているので、打ち直しの入口は、Claude Code の中の `ndf self uninstall`（プラグインの `bin/ndf`）か、ランチャーのファイルを直に打つ `python3 -I <プラグインのディレクトリ>/cli/src/ndf_cli/__init__.py self uninstall` である（「案内の書き換え」の手順 6）。`tool_gone` は、打ち直したかどうかでは決めない。適用するとき（`apply=True`）は、錠を取った後の `receipt_of` が `no-env` だったか、今回の `uv tool uninstall` が終了コード 0 で終わったときに真にする。uv の撤去より前に中断した場合は、ツールの環境が残っているので `receipt_of` は `no-env` を返さず、初めての撤去と同じ手順になる。予告の前の判定で uv の撤去を行わないと決めた場合（`no-receipt`・`other`・devbase で `.ndf` に印が無い）は、`ndf.sh` と rc の 1 行と古いエントリポイントの片付けを続ける。予告の後、起動直前の確かめ直しで変更か uv の錠の競合を見つけて止まった場合は、片付けに進まずに `stopped`・`precondition` で終わる。uv の環境が残ったまま `ndf.sh` と rc の 1 行だけを消して、端末から `ndf` を使えなくしないためである
  - `.ndf` の持ち主の確かめは devbase だけで行う。devbase で `dir_owner` が `ndf` でなければ、`.ndf` の下に触れる操作（`uv tool uninstall`・`record_pythons`・`drop_pythons`）をせず `kept` を出す。devbase でない環境では、ツールは uv の既定の置き場にあって `.ndf` も印も無いので、印は確かめず、`receipt_of` と `bin_owner` の確かめだけで `uv tool uninstall ndf-cli` を打つかを決め、`drop_pythons` は呼ばない（Python は uv の既定の置き場で、利用者が管理する）
  - devbase では、結果の `warnings` に、置き場が同じアカウントグループのコンテナで共有されていて、ほかのコンテナでも入れ直すまで端末の `ndf` が動かないことを 1 行出す
  - 錠のファイル（`<dir>/.ndf-self.lock`）は消さず、`kept` と理由（ほかのコンテナとの排他に使う）を出す
- `run_uv`
  - 事前条件: uv は `NDF_UV_BIN`、無ければ `shutil.which("uv")`。どちらも無ければ呼ばない
  - 副作用: 子プロセス。子の環境は呼び出し元に `UV_TOOL_DIR`・`UV_TOOL_BIN_DIR`（`place` が None でないものだけ）と、`python_home` があれば `UV_PYTHON_INSTALL_DIR=<python_home>` と `UV_PYTHON_INSTALL_BIN=0` を足したもの。`UV_PYTHON_INSTALL_DIR` に `place.python_dir` そのものは渡さない。テストはこの関数を差し替え、子のプロセスを起動しない
- `write_rc`・`remove_rc`
  - 判定は `apply` によらず同じである。マーカーの無い `ndf.sh` があれば `kept` と理由を返す。マーカーがあっても `shipped` が偽なら、置き直しも削除もせず `kept` と違う行の数を返す
  - `write_rc` が置くかどうかは、次の 3 つの場合に分かれる
    - (1) devbase では `ndf.sh` を置く（`claude` が偽なら `claude` 関数のブロックを書かない）
    - (2) devbase でない環境で、`claude` が偽で、かつ `on_path` なら、新しく何も置かない。このとき前の導入が置いた NDF の `ndf.sh` と rc の 1 行があれば、`remove_rc` と同じ判定で消し、`removed` で返す
    - (3) devbase でない環境のそれ以外の場合（`NDF_SELF_PATH` が置き場を指すため `on_path` が偽の場合を含む）は、今のシェルで新しく置く判定と、前の導入が置いたものを扱う判定を分ける
      - 新しく置く判定: `shell_rcs` が空でない（今のシェルが bash か zsh）なら、`ndf.sh` を置いて起動ファイルに 1 行を足す。空（fish など）なら新しく何も置かず、PATH の足し方と絶対パスを返りの理由に入れ、`main` が `warnings` に出す（`.` で読む 1 行は出さない）
      - 前の導入が置いたものを扱う判定: 今のシェルによらず、`place.rc_file` に NDF の配った形の `ndf.sh` があれば、今回の `claude` の指定で置き直す（`claude` が偽なら関数の無い形にする）。rc の 1 行（記録と候補の起動ファイルにあるもの）はそのまま残す。前の導入の後に開く bash・zsh は、その `ndf.sh` を読み続けるので、PATH を保ちつつ、関数を置かない指定がそれらのシェルにも効く。例: `SHELL` を bash から fish に変えて `--no-claude-function` で入れ直すと、`ndf.sh` は関数の無い形に置き直され、後で開いた bash の `claude` は中継を通らない
  - `on_path` は `main` が決める。PATH に実行ファイルの置き場があり、かつ環境変数 `NDF_SELF_PATH` がその置き場を指していない（PATH の置き場が前の導入の `ndf.sh` の足したものでない）ときだけ真にする。NDF の設定を取り除いても PATH に置き場が残る場合だけを (2) にするためである
  - rc へ 1 行を足すとき: rc は `os.path.realpath` の実体へ追記し（シンボリックリンクを残す）、同じ行が既にあれば足さない。足したファイルの実体のパスと、NDF が作ったファイルかを `place.record` に書く。足すときは末尾への追記（ファイルを開き直して書き足す）なので、所有者・ACL は変わらない。元のファイルが空でなく、改行で終わらないときは、`rc_line` の前に改行を 1 つ書き、既存の最終行と `rc_line` を別の行にする（既存の最終行の末尾に続けて書かない）。追記は `rc_line` と行末の改行で終える
  - `remove_rc` が除く行: 行末の改行を除いた行の全体が `rc_line` と同じ行だけを、その行末の改行と一緒に除く。マーカーを含むだけの行や、マーカーの前に別の文字がある行は除かない（`kept` も出さず、そのまま残す）。導入のときに足した前の改行は除かない。既存の最終行が改行で終わるようになるだけで、その行の中身は変わらない
  - `remove_rc` が 1 行を除くとき: `SHELL` によらず、bash と zsh の両方の候補（`~/.bashrc`・`~/.bash_profile`・`~/.bash_login`・`~/.profile`・`.zshrc`）と `place.record` にあるファイルの実体から、上の「`remove_rc` が除く行」のとおり、行の全体が `rc_line` と同じ行だけを除いて `signals.replace_text` で置き換える。NDF が作り、1 行を除いて空になったファイルは消す。この置き換えは、撤去のときと、(2) で前の導入の 1 行を除く入れ直しのときに行う
  - 1 行を除く置き換えは、元のファイルの所有者とアクセスの権限を、置き換えた後のファイルでもそのまま保てるときだけ行う。保てるのは、次の 4 つをすべて満たすときである
    - (i) 元のファイルの所有者（uid）が自分（`os.geteuid()`）である
    - (ii) 元のファイルにアクセス ACL が無い。ACL があるとき、グループの権限ビットは ACL のマスクを表すことがあり、ビットだけを移すと元の所有グループの実効の権限と変わるためである（[ACL の項目と権限ビットの対応](https://man7.org/linux/man-pages/man5/acl.5.html#CORRESPONDENCE_BETWEEN_ACL_ENTRIES_AND_FILE_PERMISSION_BITS)）。Linux では `os.listxattr`（symlink をたどった実体）に `system.posix_acl_access` が無いことで確かめる。macOS（`os.listxattr` が無い）では、下の「macOS の 1 回の `ls`」の出力で、元のファイルの権限の欄の 11 文字目が `+`（ACL があるときに付く）でないことで確かめる
    - (iii) 置き換えの一時ファイルが、元のファイルに無い ACL を持たない。新しく作るファイルは、親ディレクトリのデフォルト ACL（macOS では継承の印 `file_inherit` の付いた項目）を受け継ぐ。受け継いだ ACL があると、元の権限を `fchmod` で設定したときに ACL のマスクも変わり、元の rc を読めなかった利用者が置き換えた後の rc を読めることがある。Linux では、一時ファイルを作った直後、本文を書く前に、その `fd` の `os.listxattr(fd)` に `system.posix_acl_access` が無いことで確かめる（プロセスを起動しない）。macOS では、同じ「macOS の 1 回の `ls`」の出力で、親ディレクトリの ACL の項目に `file_inherit` が無いことで確かめる（ホームのディレクトリが持つ `group:everyone deny delete` のような、継承の印の無い項目は妨げない）。受け継いだ ACL が見つかったら、本文を書かずに一時ファイルを消す
    - (iv) 置き換えの一時ファイルに、元の所有グループ（gid）を付けられる
  - macOS の 1 回の `ls`: macOS では、1 行を除く対象の rc のファイル 1 つにつき、`/bin/ls -lde <rc の実体のパス> <その親ディレクトリ>` を 1 回だけ起動し、(ii) と (iii) の両方をこの出力で判定する。起動するのは、変える前の表示（`apply=False`）の判定のときである。`main` は判定の結果を、rc の実体と親ディレクトリの `os.stat` の `(st_dev, st_ino, st_ctime_ns)` と一緒に、呼び出しをまたいで持つ表（`write_rc`・`remove_rc` の引数 `acl_seen: dict[Path, AclSeen]`。1 回のコマンドの中だけのもので、ファイルに書かない）に入れる。変える時（`apply=True`）は、同じ 2 つを `os.stat` で見直し（プロセスを起動しない）、3 つの値が同じなら表の判定を使い、`ls` を起動し直さない。ACL を変えると `st_ctime` が変わるので、表示の後に ACL か対象が替わったときだけ、変える直前にもう 1 回だけ起動する。`--dry-run` では表示の判定の 1 回だけである。そのため `/bin/ls` は、ふつうは 1 つの rc につき 1 回、表示と変える時の間に対象が替わったときだけ 2 回になる。出力の形が違う・コマンドが無いときは、(ii) か (iii) を満たさないものとして扱う
  - 置き換えるときは、`mode` に元のファイルの権限（`stat.S_IMODE`）を、`gid` に元の gid を渡し、一時ファイルを本文を書く前にその所有グループと権限にする（元が無ければ `0o600`）。4 つのどれかを満たさないときは置き換えず、その rc のファイルを `kept` と理由（「所有者か ACL を保ったまま置き換えられない。`# ndf self install が足した` の 1 行を手で消す」）で返す。rc の 1 行は `ndf.sh` があるときだけ読む（`[ -f <ndf.sh> ]`）ので、`ndf.sh` を消した後に残っても、シェルの起動で誤りを出さない
  - `apply` が偽なら、変えずに選んだ操作（`placed`・`removed`・`kept`）と、置く `ndf.sh` の本文と rc の 1 行を返す。既存のファイルの中身は返さない
- `sweep`
  - 事後条件: 表の対象は、削除の候補に入るかと、保護の条件に当たるかの 2 段で処置が決まる
    - 削除の候補: リンクでない通常のファイルで、マーカーがあり（マーカーを持たない `relay.root`・`relay.version` は候補にしない。下の箇条）、`shipped` の配った形と同じもの。配った形と違う `shellrc`・`ndf-relay.sh`・11.x の `ndf`・`ndf-relay`・`relay.py` は候補にせず、`kept` と違う行の数を出す。マーカーを残したまま利用者が編集したファイルを消さないためである。残したファイルは上流として、下の残す範囲の広げ方の起点になる。リンクは、リンク先が配った形でも候補にしない。NDF は通常のファイルしか置かないので、リンクは利用者が置いたものである。本文は、リンクをたどらずに開き（`O_NOFOLLOW`）、開いたものが通常のファイルのときだけ読む。リンクと特殊なファイル（FIFO など）は開いた先を読まずに `kept` とし、それが読む・呼ぶ先も残す。リンクの先にある利用者の別のファイル（認証情報を含みうる）を NDF が読まないためである
    - 配った形と同じかの比べ方: 型のパスの部分は、各版の生成処理が書いた引用の形と、その版が書けた呼び先の両方を満たすときだけ受ける。呼び先は、どの版も `<CLAUDE_CONFIG_DIR か ~/.claude>/ndf/relay.py`（`{copy}`）と同じ所の `shellrc`（`{shellrc}`）だけを書いた。そこで `known_paths` は、引用を解いたパスが、旧版が出力しえた綴りのどれかと文字列としてそのまま同じときだけ受ける。綴りは、既知の設定ディレクトリの書き方（環境の値のまま・登録簿の書き方のまま・`~/.claude`）と、それぞれを解決した実体のパスに、`ndf/<名前>` を付けたものである。付け方は照合する型の版の組み方だけを使い、10.x の型（`ndf-relay.sh`・`shellrc`）には `os.path.join`、11.x の型（`ndf`・`ndf-relay`）には `pathlib` の綴りだけを認める。`CLAUDE_CONFIG_DIR=./cfg` で 11.x が書く `cfg/ndf/relay.py` を、利用者が `./cfg/ndf/relay.py` に書き換えたものを、10.x の綴りとして認めないためである。`..` を畳む（`normpath`）ことも、呼び先のリンクを解くこともしない。`alias/../.claude/ndf/relay.py` のように、`alias` がリンクなら別の先を指しうる綴りや、設定ディレクトリの外の別名のリンクへ向け直した綴りは、旧版が書いたと裏づけられないので受けない。設定ディレクトリ自体を解決した実体のパスを入れるのは、`~/.claude` がリンクのとき、旧版を実体のパスの `CLAUDE_CONFIG_DIR` で導入した利用者のスクリプトも認めるためである。相対パスの `CLAUDE_CONFIG_DIR` は、旧版がその値をそのまま書いたので、その綴りのまま受ける。利用者が呼び先を `/opt/my-launcher.py` などへ書き換えたスクリプトは、引用の形が合っても違う行に数えて残す。引用の形は、10.x（`ndf-relay.sh`・`shellrc`）は `sh_quote` の `"$HOME/…"` か `"<パス>"`、11.x（`ndf`・`ndf-relay`）は `shlex.quote` の形（引用の要らない文字だけのパスはそのまま、ほかは `'…'` で囲み、中の `'` は `'"'"'`）である。引用の後ろに語が続く行（`;true` やコマンドの追記）は違う行に数える。同じ変数（`{shellrc}`・`{copy}`）が何度現れても、すべてが同じパスのときだけ同じとみなす。読み込む側のパスだけを利用者が書き換えた `ndf-relay.sh` を、配った形として消さないためである
    - 消す直前の確かめ: 判定したときと同じ実体がまだ同じパスにあるときだけ消し、ファイルを別の名前へ移すことはしない。判定のために開いたファイルの実体の印（デバイス番号・inode 番号・大きさ・更新と変更の時刻・ハードリンクの数）を覚え、`apply` で `unlink` する直前に、同じパスを `lstat` した印と比べる。違えば（判定の後にエディタや旧い版の導入が置き換えた・書き換えた）消さずに `kept` と「判定の後に中身が変わったので残す」を出し、上流を残したときと同じく、それが読む・呼ぶ先も残す。ハードリンクが 2 つ以上あるファイルは、別の名前から書き換えられうるので、判定の時点で候補にせず `kept` とする。上流（読む・呼ぶ先を持つ行）を消した後は、下流の行の中身の判定を終えてから消す直前に、消した上流のパスを確かめ直す。確かめるのは、表の `with` をたどるとその下流の行に届く上流だけである（設定ディレクトリが多くても、関係しない上流の存在は確かめない）。同じパスへ新しいファイルが置かれていたら、そのファイルを利用者のものとして `kept` を出し、それが読む・呼ぶ先も残す。残す先は、下の「消す順と残す範囲の広げ方」の規則で、置き直されたファイルの本文から決める。置き直されたファイルは、見つけた後も、残りの下流を処理し終えるまで追い続け、下流を消す直前に確かめるたびに本文を読み直して残す先を決め直す。見つけた後に利用者が別のアカウントの `relay.py` へ向け直しても、その先を消さないためである。上流を消してから下流を消すまでの間、下流の中身を読んでいる間も含めて、利用者がランチャーを保存し直しても、その呼び先の `relay.py` を消さないためである。uv のリンクと判定して消さずに飛ばした上流も、同じく下流を消す直前に確かめ直す。同じパスが uv のリンクでなくなっていれば（利用者がランチャーに置き換えた）、消した上流が置き直されたときと同じく `kept` を出し、そのランチャーが呼ぶ `relay.py` を残す。リンクと判定した後、別の対象を片付けている間にランチャーへ置き換えられると、確かめ直さなければその呼び先を消し、利用者の `ndf` が起動できなくなるためである
    - 防げない隙間: OS には「この実体なら消す」操作も、利用者のエディタと排他する仕組みも無い。そのため、次の 3 つは防げない。`lstat` で確かめてから `unlink` するまでのごく短い間に置き換えられた場合。判定より前から開かれていたファイルへの保存。上流を確かめ直してから下流の `relay.py` を `unlink` するまでのごく短い間に、上流を保存し直した場合。名前を付け替えてから確かめる方式も検討したが、開いたままのファイルへの保存は同じく防げず、中断したときに利用者のファイルが付け替えた名前のまま残り、打ち直しでは戻らないので採らない。この隙間は、設計承認の C4 の行に書いて承認を求める
    - 保護の条件: 候補でも、次のどれかに当たれば消さずに `kept` と理由を出す。当たらなければ消す。`unlink` が失敗したものも `kept` になる
      - 10.x のラッパーが動いている間の、`era` が 10 の行
      - 残した上流が読む・呼ぶ先（下の「消す順と残す範囲の広げ方」）
      - 表の対象の位置にあるリンクが、別の設定ディレクトリにある対象の実体を指すとき（アカウントどうしで `relay.py` を共有するリンクなど）の、その実体と、それが読む・呼ぶ先。削除を始める前に決める。リンクを残しても、指す先を消すとリンクが切れるためである
    - どの `mode` でも、返りと例外の文にファイルの中身を入れない。`plan` は同じ判定と同じ残す範囲の広げ方で行を決め、ファイルを変えない（`unlink` の失敗による `kept` だけは `apply` でしか出ない）
  - `relay.root`・`relay.version` の扱い（この箇条が正本で、基本設計はここを指す）
    - 片付けは、どの `mode` でも 2 つを消さない。あれば `apply`・`plan` では `kept` と理由を、`status` では `leftover` を返す。理由は、隣に旧い `relay.py` が残るか（片付けの後もあるか。`plan` では消すと決めていないか）で 2 通りに分ける。残るときは「隣に旧い `relay.py` が残るので、`relay.root`・`relay.version` と `relay.py` の両方を残す。手でも削除しない」を出す。`relay.root` は旧い `relay.py` が、`relay.version` は旧い NDF の SessionStart が読むので、`relay.py` の本文を調べても 2 つの使われ方は分からないためである。残らないときは、旧い NDF が書いたと裏づける記録が無いので消さないことと、隣に旧い `relay.py` が無くても、同じ設定ディレクトリを使うほかのコンテナの旧い NDF が使っていないことを確かめてから削除することを出す。上流を残したことやリンクが指すことで残したときは、その理由（「<名前> を残すので、それが読む・呼ぶ先も残す」「<リンク> のリンクが指すので残す」）を前に付ける。隣に `relay.py` が無くても、残したリンクや上流がこのファイルを指すときは、ほかのコンテナの確かめを案内せず、「参照元が残る間は、ほかのコンテナで使われていなくても手で削除しない」を出す。同じコンテナの別のアカウントのリンクが指す先を、利用者が手で消さないためである。どちらの場合も「不要なら手で消す」とだけは案内しない。利用者がまだ使っている 2 つを不要と見て消すと、残した旧い `ndf` が起動先を失ったり、旧い SessionStart が記録した版を判断できず、より古いプラグインへ `relay.root` を向け直したりするためである。中身は読まない。手で消すまで、打つたびに同じ行を出す。2 つは自分ではマーカーを持たず、旧い NDF は導入した先を別の所に記録していない。そのため、中身の形や、指す先のプラグインの `plugin.json` のバージョンとの組が合っても、利用者が同じバージョンの別のチェックアウトへ向け直したものと区別できない（Value 6「自動で片付けるのは NDF が自分で作ったものだけ」）
    - 隣の `relay.py` は、2 つの状態によらず、自身のマーカーと配った形と保護の条件で判定する。`relay.py` を消した後の 2 つは、新しい NDF も読まず、旧い NDF の SessionStart とラッパーも読まない（どちらも、マーカーのある `relay.py` があるときだけ 2 つを読み書きする）。そのため、残っても起動に影響しない。消すかは、結果に出した理由（上の箇条）に従って利用者が決める
  - 消す順と残す範囲の広げ方: シェルが読む順（上流から下流）に 1 段ずつ処理し、各段の削除の結果を確かめてから次の段へ進む。順は表の `with` から決め、`ndf-relay.sh` → 各設定ディレクトリの `shellrc` → 同じ所の `relay.py` である（`~/.local/bin` の `ndf-relay`・`ndf` は `relay.py` より前に処理する）。`relay.root`・`relay.version` はいつも残すので、表の `with` で `relay.py` からたどっても結果は変わらない。上流の行が `kept` になったとき（マーカーが無い・10.x のラッパーが動いている・`unlink` が失敗した）は、表の `with`（読む・呼ぶ先の行の `id`）をたどって、まだ消していない下流の行をすべて `kept` にする。`ndf-relay.sh` を残すとすべての設定ディレクトリの `shellrc` と `relay.py` を、ある設定ディレクトリの `shellrc` を残すと、同じ所の `relay.py` と、`shellrc` の本文が指す設定ディレクトリの `relay.py` を残す（指す先を決められなければ、すべての設定ディレクトリの `relay.py` を残す）。利用者がほかのアカウントの `relay.py` を呼ぶように書き換えた `shellrc` があるためである。`~/.local/bin` の `ndf-relay`・`ndf` は `relay.py` を呼ぶので、表の `with` に `relay.py` を持つ。どの設定ディレクトリの `relay.py` を呼ぶかは、そのスクリプトのコメントを除いた本文に書かれたパスから決める（シェルの語として引用を外した語のうち、片付けの対象の `relay.py` の実体のパスと一致するもの）。語は、シェルと同じく引用（`'…'`・`"…"`）とバックスラッシュのエスケープを解いて分け、引用の外で語の先頭にある `#` から行末までをコメントとして読み飛ばす。末尾にバックスラッシュがあっても次の行をコメントにしない（シェルと同じ）。語の途中の `#` は語の一部として扱う。`/b#alt/ndf/relay.py` も、空白をエスケープした `/b\ #alt/ndf/relay.py` も 1 語である。コメントの中は調べないので、コメントに URL の `#section` があっても残す範囲は変わらない。この分け方は NDF の中の小さな字句解析で行う。標準の `shlex` は語の途中の `#` やエスケープした空白の後の `#` をコメントの始まりとして扱い、シェルと同じに分けられないためである。呼ぶ先をすべて決められないときは、呼ぶ先が分からないとして扱う。決められないのは、`$HOME` など実行の時に展開される語があるとき、引用の外のブラケット（`/b#accoun[t]/ndf/relay.py` など。パス名の展開で `/b#account/ndf/relay.py` を指しうる）か、引用の外のブレース（`/accounts/{c,d}/ndf/relay.py` など。Bash のブレース展開で `c` と `d` の両方を指す）を含む語があるとき、`relay.py` を相対パスで書いた語があるとき（作業ディレクトリで指す先が変わる）、引用が閉じないとき、行の継続（行末のバックスラッシュ）か引用の中の改行があるときである。継続をつなぐかは引用の種類で変わるので、ここではシェルと同じに解けない。既知のパスが 1 つ見つかっても、ほかの呼び先を決められなければ全部を残す。スクリプトを残すと、その本文が指す `relay.py` を残す。本文が読めない・指す先が 1 つも分からないときは、安全側としてすべての設定ディレクトリの `relay.py` を残す。削除の前に一括で残す範囲を決めないので、`unlink` の失敗で後から残ったファイルが呼ぶ先も消えない
  - `relay.py` を 1 つでも消したら、結果の `warnings` に、同じアカウントグループの入れ直していないほかのコンテナでは端末の `ndf`・`ndf-relay` が止まることと、各コンテナで導入の 1 行を打つことを 1 行出す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `main`（`install`・`uninstall`） | 錠を上限まで待っても取れない | 同じ置き場でほかの `install`・`uninstall` が動いている | `signals.held` の返り | 止める | `stopped`・`busy`、理由に錠のパス | 何も書いていない。再実行できる |
| `main`（`install`） | uv が無い | uv を入れていない | `run_uv` の前 | 止める | `stopped`・`deps_missing`、理由に uv の入れ方の URL | 何も書いていない。再実行できる |
| `main`（`install`） | 置き場の `ndf` か、前の導入の記録にある実行ファイルが NDF のものでない | 利用者か別のパッケージが同じ名前で置いた・利用者が uv の置き場を変えた後に前の場所へファイルを置いた | `bin_owner` が `other` | 止める | `stopped`・`precondition`、理由にそのパスと「NDF が置いたものではないので上書きしない（uv が入れ直しで消す）」 | 何も書いていない。利用者がそのファイルを動かすか消してから再実行できる |
| `main`（`install`） | ツールの環境があるのに前の導入の記録が無い・読めない | 導入記録の破損・別の手段で置いた環境 | `receipt_of` が `no-receipt` | 止める | `stopped`・`precondition`、理由に環境のパスと「uv が入れ直しで何を消すか分からない」 | 何も書いていない。環境を確かめて動かしてから再実行できる |
| `main`（`install`・`uninstall`） | devbase の `<dir>/.ndf` が NDF のものでない | 同じ名前のディレクトリを利用者が使っている | `install` は `claim_dir` が偽、`uninstall` は `dir_owner` が `ndf` でない | `install` は止める。`uninstall` は `.ndf` の下に触れずに続ける | `install` は `stopped`・`precondition`。`uninstall` は `items` に `kept` と理由 | 再実行できる |
| `run_uv` | 0 以外で終わる | ネットワーク・ビルドの失敗 | 終了コード | 呼び出し元へ返す。`main` は `finally` で `record_pythons` を呼んで記録を締めてから止め、片付けをしない（専用のディレクトリは記録に残り、次の導入が使い回す。ツールの環境ができなかったときは、撤去が `no-env` として消す） | `stopped`・`deps_missing`、理由に終了コードと、実際に使った保存先と、プラグインの `bin/ndf` の絶対パスで `ndf self` を打ち直す復旧手順（uv の診断は転記せず、uv を直に打つ案内もしない） | 再実行できる（`--force`） |
| `own_root_ok` | 入れ元が候補に入らない | 無効にした導入・別のプロジェクトの導入・`ndf_cli` が読めない | `candidates` の返り | 止める | `stopped`・`precondition`、理由にそのパスと「有効な導入ではない」 | 何も書いていない。有効な導入の `bin/ndf` で再実行できる |
| `main`（`uninstall`） | uv が消す実行ファイルが NDF のものでない・ツールの環境があるのに導入記録が無いか読めない | 利用者が `ndf` の位置のファイルを置き換えた・導入記録の破損 | `receipt_of`・`bin_owner` | uv の撤去と Python の撤去を打たずに続ける | `items` に `kept` と理由（記録にある Python も「ツールの環境が残っているので消さない」で `kept`） | そのファイルを動かしてから再実行できる |
| `main`（`uninstall`） | `uv tool uninstall` が 0 以外で終わる | uv の失敗 | 終了コード | Python の撤去をせずに続ける | `items` に Python の `kept` と理由、`warnings` に終了コードと、実際に使った保存先と、プラグインの `bin/ndf` の絶対パスで `ndf self` を打ち直す復旧手順（uv の診断は転記せず、uv を直に打つ案内もしない） | 再実行できる |
| `write_rc`・`remove_rc` | マーカーのある `ndf.sh` が配った形と違う | 利用者が書き足した | `shipped` が偽 | 既定値で続ける（置き直さない・消さない） | `items` に `kept` と違う行の数（中身は出さない） | 利用者が NDF の行を外してから再実行できる |
| `write_rc` | rc のファイルに書けない | 権限・読み取りだけのファイル | `OSError` | 既定値で続ける（`ndf.sh` は置く） | `items` に `kept` と理由、`warnings` に足す 1 行 | 再実行できる |
| `write_rc` | 同じ名前のファイルがマーカー無しである | 利用者が置いた | 読んだ中身 | 既定値で続ける（書かない） | `items` に `kept` と理由、警告に PATH を足す 1 行 | 再実行できる |
| `drop_pythons` | 記録が読めない・実体の番号が違う | 記録の破損・利用者が同じ名前で入れ直した | `json.load`・`os.stat` | 既定値で続ける（消さない） | `items` に `kept` と理由 | 再実行できる |
| `drop_pythons` | 消せない | `OSError` | `shutil.rmtree` | 既定値で続ける。記録から外さない | `items` に `kept` と理由 | 再実行できる |
| `sweep` | 消せない（権限・使用中） | `OSError` | `unlink` | 既定値で続ける。その行が読む・呼ぶ先の行も `kept` にする | `items` に `kept` と理由 | 再実行できる |
| `sweep` | 登録簿が読めない | 登録簿の破損 | `account_registry` の例外 | 既定値で続ける（アカウントのディレクトリを見ない） | 警告に 1 行 | 再実行できる |
| `launcher_hint` | `cli/src/ndf_cli/` のパッケージが無い・読めない | 本体の壊れ | `OSError` | 既定値で続ける（None） | 無し | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 古いエントリポイントの表 | 設定値 | `plugins/ndf/contracts/domains/entry-legacy.json` の `rows`（列 `id`・`name`・`where`（`config`・`bin`・`rc`）・`marker`（`relay.root`・`relay.version` は無し。片付けは 2 つを消さない）・`with`（読む・呼ぶ先の行の `id`。`ndf-relay.sh` → `shellrc` → `relay.py` → `relay.root`・`relay.version`、`~/.local/bin` の `ndf-relay`・`ndf` → `relay.py`）・`era`（`10`・`11`）・`shipped`（10.x と 11.x の各版が置いた中身の型の並び。パスの部分を変数にしたもので、`relay.root`・`relay.version` は持たない。各版の履歴（10.x の `shellrc`・`ndf-relay.sh` と、11.x の `relay/install.py` が置いたスクリプトと `relay.py`）から集める）） | 設計文書の「古いエントリポイントの片付け」の表の 7 つのファイル |
| `ndf.sh` のマーカー | 定数 | `plugins/ndf/src/ndf/domains/entry/place.py` | `# ndf の PATH と claude 関数（ndf self install が置いた。ndf self uninstall で消える）` |
| 足した起動ファイルの記録 | 記録 | `<XDG_STATE_HOME か ~/.local/state>/ndf/self.json`（`rc_edits`: 実体のパス・NDF が作ったファイルか、の並び）。devbase では使わない | 無し |
| `entry.self-lock` | 設定値 | `plugins/ndf/contracts/limits/entry.self-lock.json`（`seconds`・`read_by: ndf.domains.entry.cli`） | 120 |
| パッケージ名 `ndf-cli` | 定数 | `plugins/ndf/cli/pyproject.toml` から `tomllib` で読む（本体に文字列リテラルで書かない） | — |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じアカウントグループの 2 つのコンテナの `ndf self install`・`uninstall`（導入どうし・導入と撤去） | `<dir>/.ndf/tools`・`<dir>/.ndf/bin`・`<dir>/.ndf/python`（`<dir>` は `DEVBASE_SHELLRC_DIR`）・`ndf.sh`・古いエントリポイント | `place.lock` の錠（`signals.held`。`flock`。`.ndf` の外）を、`.ndf` の持ち主の確かめから片付けまでの全体で持つ。uv の錠は uv の置き場の中だけに効くので、それには頼らない。`ndf.sh` は `signals.replace_text`（一時ファイルから置き換え） | 後に錠を取った側の操作が最終の状態を決め、各コマンドは自分が錠の中で行った結果だけを返す。中断しても打ち直せば `--force` で揃う。uv が失敗しても `finally` で記録を締めるので、`pending` は残らない。強制終了で `pending` が残ったときは、次の `install`・`uninstall` が `.ndf` の持ち主を確かめた後に締め、NDF が作った専用のディレクトリを `installed` に入れる。NDF の錠を取らない uv の処理は、専用のディレクトリの名前を知らないのでそこへ入れず、`.ndf/python` の直下に別に置いた Python は記録に入らずに撤去で残る |
| `sweep` と動いているラッパー | `relay.py` など | 取らない（11.x のラッパーは起動の後に `relay.py` を読まない） | 消す物が無ければ何もしない |
| `sweep` と、同じアカウントグループのほかのコンテナで 11.x の古い導入が `~/.local/bin` に置いた `ndf`・`ndf-relay`（共有の設定ディレクトリの `relay.py` を呼ぶスクリプト） | 共有の設定ディレクトリの `relay.py` | 取れない（ほかのコンテナの `~/.local/bin` のスクリプトは、このコンテナから見えない） | 消した後、ほかのコンテナの端末の `ndf`・`ndf-relay` は止まる。`warnings` と案内で知らせ、そのコンテナで導入の 1 行を打てば戻る |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `main` | 置いた・消した・残したパスと理由、置く `ndf.sh` の本文と rc の 1 行（NDF が書く中身だけ）、配った形と違うファイルの違う行の数、uv に消させるパスと持ち主、入れた `ndf` のパス、予告か、`claude` 関数を置いたか | 変える前の表示（標準エラー）と結果 JSON（`items`・`summary`・`metrics`・`warnings`） | パス以外の環境変数の値、既存の rc・`ndf.sh`・`ndf-relay.sh`・`shellrc` の中身（利用者が書いた行。Claude Code の中から打つとツールの出力として会話の履歴に残るため） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `write_rc`・`remove_rc` | `relay/signals.replace_text` | `git grep -n "def replace_text"` | 使う（所有グループを保つ引数 `gid` を足す） |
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
| `rc_line` | bash・zsh の変数を確かめてから `ndf.sh` を読む形を返す | `$`・空白を含むパスを 1 つのリテラルとして引用する | — |
| `rc_body` | 引用したパスを 1 つのリテラルとして書く。既定で `function claude {` のブロックを持つ | `$`・`` ` ``・`"`・`'`・空白を含むディレクトリ名・`claude=False` でブロックを持たない | — |
| `own_root_ok` | 有効な導入のルートで真 | 同じ実体を指す別のパスでも真 | `enabledPlugins` で無効・別のプロジェクトの導入・`cli/src` が無いと偽 |
| `receipt_of` | `entrypoints` の `install-path` を `ok` で返す | ツールの環境が無いと `no-env`・`entrypoints` が空なら `ok` で空 | 環境があって導入記録が無い・形が違う・TOML でないと `no-receipt` |
| `shipped` | `rc_body` の出力と、表の 10.x の型に当てたファイルで真と 0 | パスの 1 行だけ違う `ndf.sh`・`claude` 関数の無い `ndf.sh` も真 | 1 行書き足すと偽と 1。返りと例外の文に、書き足した文字列が入らない |
| `startup_files` | bash で `~/.bashrc` と `~/.bash_profile`、zsh で `ZDOTDIR` の `.zshrc` | `~/.bash_profile` が無く `~/.profile` があると `~/.profile`・どれも無いと `~/.bash_profile` | — |
| `main`（`install`） | 差し替えた `run_uv` の呼ばれ方（引数・`--managed-python`・置き場の環境変数）と `items`。空の導入先（`DEVBASE_SHELLRC_DIR` の下に `.ndf` が無い・`~/.local/state/ndf` が無い）から始めても、錠の親を作って進む。変える前の表示が `run_uv` の前に出る。`run_uv` の `tool install` が受け取る `UV_PYTHON_INSTALL_DIR` は `.ndf/python` の直下の新しい専用のディレクトリで、そのディレクトリが `installed` に入る。2 回目の導入は同じディレクトリを渡し、新しいディレクトリを作らない | `DEVBASE_SHELLRC_DIR` の無い環境で、`SHELL` が bash・zsh なら `~/.config/ndf/ndf.sh` を書き、fish なら `ndf.sh` を書かない。`--managed-python` を付けない。`--dry-run` で `run_uv` の `tool install` を呼ばず、利用者の環境のファイルを 1 つも作らない。置き場の `ndf` が `ndf-cli` の symlink・NDF のマーカーのあるスクリプトなら進む。差し替えた `run_uv` が `tool install` の間に、専用のディレクトリの外（`.ndf/python` の直下）へ Python のディレクトリを足すと、それは記録に入らない | uv が無い・0 以外で終わると止まり、片付けない。錠を別のスレッドが持つと `busy`（時計を差し替え、本物の時間を待たない）。置き場の `ndf` か、前の導入の記録の `install-path`（今の置き場の外）が利用者のファイルだと `precondition` で `run_uv` の `tool install` を呼ばない。ツールの環境があって導入記録が無いと止まる。印の無い `.ndf` だと止まる |
| `main`（`uninstall`） | 差し替えた `run_uv` に `tool uninstall ndf-cli` を渡し、`ndf.sh` を消し、記録した Python のディレクトリを消す。`run_uv` に `python uninstall` を渡さない。devbase では共有の置き場の警告を 1 行出す。変える前の表示に、uv が消すツールの環境と各 `install-path` のパスと持ち主、消す `ndf.sh` のパスと除く rc の 1 行が出る | 入っていなくても 0・錠のファイルは残る・導入記録の `install-path` を利用者のスクリプトに置き換えると `tool uninstall` を渡さず `kept` を出し、記録した Python も消さずに `kept` を出し、`ndf.sh` は消す・ツールの環境があって導入記録が無いと同じく渡さない・差し替えた `run_uv` の `tool uninstall` が 0 以外で終わると Python を消さない | 錠を別のスレッドが持つと `busy`・記録に無い Python と、同じ名前で番号の違う Python は残る・印の無い `.ndf` には触れない |
| `main`（uv の直前の確かめ直し） | ツールの環境が無い初回の導入で、予告のときと直前の `receipt_of` がどちらも `no-env`（`entries` が None）なら、実体の番号をどちらも None として比べて一致とし、`AttributeError` を出さずに `run_uv` の `tool install` を呼ぶ | 予告の後、直前の確かめ直しの前に、ツールの環境を同じ導入記録を持つ別のディレクトリに置き換えると（`entries.env` だけが違う）、`precondition` で止まる。予告のときは `no-env` で、直前にはツールの環境ができていると、`precondition` で止まる | 予告の後に、導入記録の `install-path` か置き場の `ndf` の `kind`・`ident` が変わる・パスが増えると、`precondition` で止まり、`run_uv` の `tool install`・`tool uninstall` を呼ばない |
| `main`（`install` の手順の順番） | devbase の空のシェルの設定のディレクトリで初めて導入すると、錠のファイルが `.ndf` の外にでき、`claim_dir` が真で進む | 中身があって印の無い `.ndf` があると、`.ndf` の中に何も書かずに `precondition` で止まる | 空の `.ndf` か `.ndf` の無い状態で、置き場の `ndf` が利用者のファイル・前の導入の記録が読めない・入れ元が有効な導入でない、のどれかで `precondition` になると、`owner.json` も `python.json` も作らず、`pending` も変わらない（残っていた `pending` もそのまま） |
| `begin_pythons`・`record_pythons` | `begin_pythons` が新しい専用のディレクトリを作って `pending` に書き、`record_pythons` がそれを `installed` に移して `pending` を消す。`installed` に番号の同じディレクトリがあれば `begin_pythons` はそれを返し、`pending` を書かない | `pending` を残したまま（強制終了を模す）`uninstall` か `install` を打つと、番号が同じならその専用のディレクトリが `installed` に入る。`.ndf/python` の直下に前からあったディレクトリと、導入の最中に専用のディレクトリの外へ置かれたディレクトリは、どちらも `installed` に入らない | 差し替えた `run_uv` が 0 以外で終わっても `pending` が消える・`pending` の名前のディレクトリが別の実体に置き換わっている（番号が違う）か無いと `installed` に入れない |
| `drop_pythons` | `tool_gone=True` で、番号が記録と同じディレクトリを消し、記録から外す | `apply=False` では消さずに同じ判定を返す・`tool_gone=False` ではどれも消さず `kept` | 同じ名前で番号の違うディレクトリ・`installed` に無いディレクトリ・記録が読めないと `kept` |
| `sweep`（`plan`） | `apply` と同じ行を `removed`・`kept` で返し、ファイルを変えない。`replaced` に入れた `~/.local/bin/ndf` は `removed` と「置き換える」で、それが呼ぶ `relay.py` も `removed` | マーカーの無い上流を残すと下流も `kept` | 10.x のラッパーが動くと 10.x の対象とそれが呼ぶ先を `kept` |
| `write_rc`（`apply=False`） | 置く `ndf.sh` を `placed` で返し、書かない | — | マーカーの無い `ndf.sh`・1 行書き足した `ndf.sh` があると `kept`（返りに書き足した行が入らない） |
| `write_rc`・`remove_rc`（devbase でない環境） | `SHELL=/bin/bash` で `ndf.sh` を置き、`~/.bashrc` とログインシェルの起動ファイルに 1 行を足し、`self.json` に記録する。`remove_rc` でどれも消え、rc のほかの行は変わらない | 2 回打っても 1 行・シンボリックリンクの rc はリンクのまま実体に足す・`SHELL` が fish なら `ndf.sh` も rc も新しく書かず、PATH の足し方と絶対パスを返す（`.` の 1 行を返さない）・bash で `claude=True` で入れた後に `SHELL` を fish に変えて `claude=False` で入れ直すと、前の `ndf.sh` が関数の無い形に置き直され（`placed`）、rc の 1 行は残る・`claude=False` で `on_path=True`（PATH にあり、`NDF_SELF_PATH` が無い）なら、前の導入の NDF の `ndf.sh` が無ければ何も置かない・前の導入で `claude=True` の `ndf.sh` と rc の 1 行を置いた後に `claude=False` で `on_path=True` なら、両方を `removed` で返して消す（`apply=False` では消さずに同じ行を返す）・PATH に置き場が無い環境で `claude=False` で入れると `ndf.sh` と rc の 1 行を置き、その `ndf.sh` を読んだ後の環境（PATH に置き場があり、`NDF_SELF_PATH` が置き場を指す）で同じく入れ直しても、`main` は `on_path` を偽にし、`ndf.sh` と rc の 1 行が残る（`placed` で、`claude` 関数は無い）・bash で入れてから `SHELL` を zsh に替えて `remove_rc` を呼ぶと、記録にある bash の起動ファイルから 1 行が消える・改行で終わらない rc に足すと、既存の最終行がそのまま残って次の行に 1 行が入り、撤去の後は既存の最終行の中身が変わらない（行末の改行だけが増える）・行の途中にマーカーを含む rc の行は撤去で消えない・`0600` の rc から 1 行を除いた後も `0600` で、置き換えの一時ファイルも本文を書く前に `0600` になり、元の gid を受け取る（差し替えた `replace_text` が受け取った `mode` と `gid` で確かめる） | rc に書けないと `kept`・`ndf.sh` は置く・差し替えた `os.listxattr` が `system.posix_acl_access` を返す rc、macOS を模して差し替えた `ls` の出力の権限の欄が `+` で終わる rc・出力の形が違う rc、所有者が自分でない rc（差し替えた `os.stat`）、`replace_text` が `gid` を付けられずに `PermissionError` を出す rc、親ディレクトリのデフォルト ACL を受け継いだ一時ファイル（差し替えた `os.listxattr(fd)` が `system.posix_acl_access` を返す）、macOS を模して親ディレクトリの `ls` の出力に `file_inherit` の項目がある rc は、どれも中身が変わらず、一時ファイルが残らず、`kept` と理由で返る。macOS を模して差し替えた `ls` は、表示と変える時を通して 1 つの rc につき 1 回だけ呼ばれ、表示の後に差し替えた `os.stat` の `st_ctime_ns` を変えたときだけ 2 回呼ばれる（`replace_text` が受け取った本文が無いか、元のファイルの中身が同じ） |
| `bin_owner` | `ndf-cli` の symlink で `ndf-cli` | 無いと `absent`・11.x のマーカーがあり配った形と同じスクリプトで `legacy` | 利用者のスクリプト・別の tool を指す symlink・マーカーを残して 1 行書き足した 11.x のスクリプトで `other` |
| `sweep` | マーカーのある 11.x・10.x を消し、一覧に出す。上流の `unlink` だけを失敗させる（`ndf-relay.sh` の `unlink` を差し替えて `PermissionError`）と、それが読む `shellrc` と `relay.*` は消えずに `kept` になる。`~/.local/bin/ndf-relay` の `unlink` だけを失敗させると、その本文が指す設定ディレクトリの `relay.py` は `kept` になり、ほかの設定ディレクトリの `relay.py` は消える。`relay.root`・`relay.version` はどの場合も `kept` で一覧に出る | 隣の `relay.py` が消える場合も、`relay.root`・`relay.version` は消えずに `kept` と手で消す案内が出る（中身が絶対パス・バージョンの形でも同じ）・隣に `relay.py` の無い `relay.root` も `kept`・2 回打っても同じ `kept` の行が出る・本文に `relay.py` のパスが無い `~/.local/bin/ndf` を残すと、すべての設定ディレクトリの `relay.*` が `kept` | マーカー無しを残す・マーカーがあって 1 行書き足した 11.x の `~/.local/bin/ndf`・`relay.py` を `kept` と違う行の数で残し、`~/.local/bin/ndf` を残すとそれが呼ぶ `relay.py` と `relay.*` も残す・マーカーがあって 1 行書き足した `ndf-relay.sh` を残し、それが読む `shellrc`・`relay.*` も残し、返りに書き足した行が入らない・10.x のラッパーが動くと 10.x とそれが呼ぶ `relay.*` を残す・`shellrc` を残すと同じ所の `relay.*` を残す・消せないと `kept` |
| `sweep`（`apply` と置き換え） | uv の実行ファイルの置き場が `~/.local/bin` の環境で `install` すると、`~/.local/bin/ndf` は `ndf-cli` のリンクになり、`removed` と「置き換えた」で出て、`relay.py` は消える | その後の `status` で `~/.local/bin/ndf` を `leftover` に出さない | — |
| `main`（`uninstall` の打ち直しと失敗した導入の後） | 差し替えた `run_uv` の `tool uninstall` の後、`drop_pythons` の前で止めた（例外を投げる）撤去を打ち直すと、`tool uninstall` を渡さず（`no-env`）、記録した Python のディレクトリを消して記録から外す | 差し替えた `run_uv` の `tool install` が専用のディレクトリに Python のディレクトリを作ってから 0 以外で終わり、ツールの環境が無いまま撤去を打つと、その Python が消える | ツールの環境があって `tool uninstall` が 0 以外で終わると、Python は `kept` |
| `main`（`uninstall`、devbase でない環境） | `.ndf` が無くても `run_uv` に `tool uninstall ndf-cli` を渡す | `drop_pythons` を呼ばない | — |
| `launcher_hint` | `digest` が中身と違うと 1 行 | 等しい・`digest` が None だと None | 読めないと None |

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
| `patterns` | 要求仕様書の受け入れ条件 6 の正規表現（設計文書の決定 7） |
| `paths` | 要求仕様書の受け入れ条件 6 の範囲に挙げたディレクトリとファイル（リポジトリのルートからの相対パス） |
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

この設計では、CI で規則 `legacy-entry` を Pull Request の段階でも打つようにする。`.github/workflows/script-structure.yml` の今の差分判定は、差分が NDF の検査の入力（`NDF_PATHS`）に当たるときだけ `ndf check` の全規則を打つ。`README.md` と `.claude/skills` は `NDF_PATHS` に無いので、これらだけを変えた Pull Request では規則が動かず、マージキューで初めて落ちる。そこで次のように変える。

- 環境変数 `LEGACY_ENTRY_PATHS: README.md .claude/skills` を足し、差分判定の手順で `legacy_entry=$(touched $LEGACY_ENTRY_PATHS)` を出力に足す
- 入力の当たった規則だけを打つ今の手順（`Check only the rules whose inputs changed`）の条件に `steps.scope.outputs.legacy_entry == 'true'` を足し、そのときは `--only legacy-entry` を並べる。差分が `NDF_PATHS` にも当たれば、今どおり全規則の手順が打つので、この手順は動かない
- `ndf check` を打つ回数は Pull Request 1 件につき多くても 1 回である。ただし、`README.md` か `.claude/skills` だけを変えた Pull Request では、これまで 0 回だった起動が 1 回（`--only legacy-entry`）に増える。受け入れ条件 6 の検査をマージキューより前に効かせるための費用で、設計文書の決定 7 の代償に書いた。ほかの規則の入力にも当たるときは、今どおり全規則の 1 回の起動にまとめ、`legacy-entry` だけの起動を足さない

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
| `_run` | `plugins/ndf/src/ndf/cli.py` | 変更 | 変えない | 引数を見る前に、`digest = os.environ.pop("NDF_LAUNCHER_DIGEST", None)` で値を読むと同時に自分の環境から外し、`digest` があるときだけ `ndf.domains.entry.cli` を読み込んで `launcher_hint(<プラグインルート>, digest, ident.name, <ident.manifest の version>)` を呼び、返った行を標準エラーへ出す（ランチャーを通さない直接の起動では、そのモジュールを読み込まない）。この照合は、`--version` の早期の return より前に行うので、`ndf --version` でも古いランチャーの入れ直しを案内する。その後、最初の引数が `--version` なら `ndf <版>` を出して 0（サブコマンドの後の `--version` はそのサブコマンドへ渡す）。外すので、この後に起動する子のプロセス（`ndf relay run` が起動する claude・tmux と、その中の hook と AI のコマンド）は値を引き継がず、その中の `ndf` は 1 行を出さない。`self` を `ndf.domains.entry.cli` へ振り分ける（振り分けの登録は、振り分け先の `entry.cli.main` と同じ作業単位、つまり実装計画の Task 4「ndf self install・uninstall・status」で足す。それより前の Task 2「ndf --version とランチャーの食い違いの確かめ」では、`--version` と食い違いの確かめだけを足す） |

`bin/ndf` は `export NDF_UV_BIN="$uv_bin"` を `exec` の前に足す。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_run` | `--version` が `plugin.json` の版を出す。`NDF_LAUNCHER_DIGEST` が違うと、`--version` でもサブコマンドでも 1 行を出し（`--version` では版の行の前に標準エラーへ出る）、返った後の `os.environ` に `NDF_LAUNCHER_DIGEST` が無い（差し替えた振り分け先が受け取る環境にも無い） | `relay --version` はサブコマンドへ渡る・`NDF_LAUNCHER_DIGEST` が無いと何も出さない | — |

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

- 導入がシェルの設定に行うこと: `ndf.sh`（PATH を足す 4 行と `claude` 関数）を、devbase ではシェルの設定のディレクトリに、それ以外では `~/.config/ndf/` に置き、bash なら `~/.bashrc` とログインシェルの起動ファイル、zsh なら `.zshrc` に読む 1 行を足す。fish などほかのシェルには何も足さず、PATH の足し方を案内する。配った形のままの 10.x の `ndf-relay.sh` があれば消し、書き足したものは残す。以後、端末で打つ `claude` は `ndf relay run` を通る
- 先に見る・選ぶ方法: `ndf self install --dry-run` で、変えるパス・操作・置く中身を先に見られる（シェルの設定などの利用者の環境は変えない。本体を動かすための仮想環境が無ければ作る）。`--no-claude-function` を付けると `claude` 関数を置かずに入れ、前に置いた関数も消す
- 戻せる範囲: `ndf self uninstall` で `ndf.sh`・rc の 1 行・入れた `ndf` は消える。消した 10.x の `ndf-relay.sh`・`shellrc` と古いエントリポイントは戻らない

手順 1 と 2 は、始める場所でどちらか 1 つを選ぶ（順に両方は打たない）。どちらも `uv tool install` は `ndf self install` の中で 1 回だけ走り、入れる置き場は `ndf self uninstall` が見る置き場と同じになる。

1. Claude Code の中から始めるとき: `ndf self install` を打ち、結果の `items` と `summary`（入れた `ndf` のパス）を利用者へ示す。Claude Code の中ではプラグインの `bin/ndf` が PATH にあるので、この 1 行で済む
2. セッションの中で `ndf` が PATH に無いとき（Codex など）: この手順書の Skill を読み込んだプラグインのディレクトリのランチャーのモジュールを、Python 3.11 以上で直に打つ。git の URL は使わない。そのディレクトリの `bin/ndf` は直に打たない。Claude Code と Codex は有効にしたプラグインの Skill だけを読み込むので、ランチャーのコードを動かす前に、それが有効な導入のものだと決まっている。ランチャーはファイルを読むだけで、「ランチャーの探し方」と同じ規則（有効・今の作業場所に当てはまる・`bin/ndf` が実行できる・版の最も大きいもの）で導入を選び、選んだ導入の `bin/ndf` で `ndf self install` を動かす。そのため、入れたランチャーが後で起動する本体とも同じ導入になる。`ndf self install` は選ばれた導入の `cli/` をローカルのパスとして入れる。devbase でも既定の置き場（作り直しで消える `~/.local`）へは入れず、残る置き場へ 1 回だけ入れる。有効な導入が 1 つも無ければ、ランチャーが終了コード 3 と「導入済みの NDF のプラグインが見つからない」の 1 行で止まる
   ```sh
   python3 -I <プラグインのディレクトリ>/cli/src/ndf_cli/__init__.py self install
   ```
   プラグインのディレクトリは、エージェントがこの手順書の Skill を読み込んだ場所の 2 つ上（Skill のディレクトリ `<プラグインのディレクトリ>/skills/install-wrapper` の親の親）である。手順書は、このディレクトリの決め方と、実際に入れるのはランチャーが選んだ有効な導入であること、有効な導入が無いと止まることを載せる。導入の記録（`installed_plugins.json`）や Codex のキャッシュの置き場から別のディレクトリを探して指す方法は載せない。そこには無効にした導入も並び、指したディレクトリのランチャーのコードは、有効かを確かめる前に動くためである。`python3` が 3.11 より古い環境（`tomllib` が無い）では、uv の管理の Python で打つ 1 行（`uv run --no-project --python '>=3.11' python -I <同じパス> self install`）を載せる
3. PATH と `claude` 関数は新しいシェルから効く。今のシェルでは、結果の `summary` に出た `ndf` の絶対パスで以降の手順を打つ。新しいシェルでも効かないのは、bash と zsh 以外のシェルで `ndf.sh` を置かなかったとき（`warnings` に、実行ファイルの置き場をそのシェルの方法で PATH に足すことと、`ndf` の絶対パスが出る。`claude` 関数は使えないので `ndf relay run` で起動する）と、利用者が置いたマーカーの無いか書き足した `ndf.sh` があり、NDF が書かなかったとき（`items` に `ndf.sh` の `kept` が出る）である。以下の手順の `ndf` は、効かないときはこの絶対パスに読み替える
4. 新しいシェルで `ndf --version` を打って確かめ、`claude` で起動する（`claude` 関数が `ndf relay run` へ渡す。`--no-claude-function` で入れたときは `ndf relay run` を打つ）
5. 同じアカウントグループのほかのコンテナで、11.x の古い導入が `~/.local/bin` に置いた `ndf`・`ndf-relay`（共有の設定ディレクトリの `relay.py` を呼ぶスクリプト）を使っていたときは、そのコンテナでも手順 2 の 1 行を打つ（片付けで共有の `relay.py` が消え、入れ直すまで止まるため。Claude Code の中なら手順 1 でよい）
6. 外すときは `ndf self uninstall` を打つ。撤去が uv の撤去の後で中断したときは、端末の `ndf` は既に消えているので、`ndf self uninstall` は「コマンドが見つからない」で打てない。このときの打ち直しの入口は、入れるときと同じく、有効なプラグインから撤去を呼ぶ次の 2 つである。Claude Code の中では、プラグインの `bin/ndf` が PATH にあるので `ndf self uninstall` をそのまま打つ。それ以外（端末・Codex など）では、手順 2 で導入に使ったコマンドの末尾の `self install` を `self uninstall` に替えて打つ。手順 2 の 2 つの入口のどちらでも同じように替えられる。`python3` が 3.11 以上の環境では `python3 -I <プラグインのディレクトリ>/cli/src/ndf_cli/__init__.py self uninstall`、`python3` が 3.11 より古く uv の管理の Python で入れた環境では `uv run --no-project --python '>=3.11' python -I <プラグインのディレクトリ>/cli/src/ndf_cli/__init__.py self uninstall` である。ランチャーは引数をそのまま選んだ導入の `bin/ndf` へ渡すので、同じ撤去が動き、`receipt_of` が `no-env` を返して Python と `ndf.sh` の片付けが続く。手順書はこの 2 つの入口を撤去の項に載せる

手順 2 の 1 行は、手順書に載せる前に、実装のブランチのコードで実際に打って確かめる。実装の PR を取り込む前に、`ndf` の無い環境（devbase のコンテナと、devbase でない環境の 2 つ）で打ち、終了コード・置いたパス・新しいシェルでの `ndf --version` を実装の PR の本文に残す。確かめられなかった環境があれば、取り込む前に PR の本文に書く。取り込んだ後は、受け入れ条件 11 のリリース後テストで、リリースしたプラグインのディレクトリから同じ 1 行をもう一度打つ。

取り込む前の確かめ（下の確かめの手順 1〜8）は、利用者の実際の環境に触れない使い捨ての環境で行う。`ndf self install` は `HOME`・`DEVBASE_SHELLRC_DIR`・uv の置き場から書き込み先を決め、片付けは `~/.claude`・共有の設定ディレクトリ・アカウントの登録簿の各ディレクトリも見る。そのため、それらをすべて一時のディレクトリへ向ける。ランチャーが起動する本体も実装のブランチのものにする。スプリントの実装と配布済みの版は同じ版番号を持ちうるので、`ndf --version` の版が一致しても、選んだコミットの本体を起動したとは言えない。そこで、候補が確かめの手順 1 のチェックアウトの 1 つだけになる環境で打ち、そのチェックアウトを外すと起動できなくなることも確かめる。

1. 実装のブランチの、確かめる時点のコミットを 1 つ決め、そのコミットを一時のディレクトリ `<T>` の下へチェックアウトする
2. 使い捨ての環境を `<T>` の下に作り、`env -i` で利用者の環境変数を引き継がずに、次の環境変数だけを渡して打つ。`HOME`（`<T>/home`）、`PATH`（システムの `/usr/bin:/bin` と uv の実行ファイルのディレクトリと、Claude Code の実行ファイル `claude` のあるディレクトリだけ。確かめの手順 4 の `claude --help` で、中継が本物の `claude` を呼ぶため）、`SHELL`（`/bin/bash`）、`CLAUDE_CONFIG_DIR`（`<T>/home/.claude`）、`CODEX_HOME`（空の `<T>/home/.codex`）、`XDG_BIN_HOME`・`XDG_DATA_HOME`・`XDG_STATE_HOME`・`XDG_CONFIG_HOME`・`XDG_CACHE_HOME`（`<T>/home` の下）、`UV_CACHE_DIR`（`<T>/uv-cache`）、`NDF_SHARED_CONFIG_DIR`（`<T>/shared`）、`NDF_ACCOUNTS_DIR`（空の `<T>/accounts`）。devbase の確かめでは `DEVBASE_SHELLRC_DIR` を空の `<T>/shellrc` にし、devbase でない環境の確かめでは渡さない。`UV_TOOL_DIR`・`UV_TOOL_BIN_DIR`・`UV_PYTHON_INSTALL_DIR` は渡さず、uv の既定が `<T>/home` の下になるようにする。`bin/ndf` は `XDG_CACHE_HOME` の下に本体の仮想環境を作って同期し、`uv sync` と `uv tool install` は uv のキャッシュに書くので、どちらも `<T>` の下へ向ける。`env -i` は環境変数を空にして始めるので、利用者のプロキシや認証の変数も子へ渡らない（2026-12-04 に `env -i HOME=<一時> bash --noprofile --norc` で、渡した `HOME` だけが見え、利用者のシェルの関数が無いことを確かめた）。この確かめで起動するシェルは、どれも `--noprofile --norc` を付け、システムの起動ファイル（`/etc/profile`・`/etc/bash.bashrc` など）を読ませない。導入を打つ前に、同じ環境で `echo "$HOME" "$PATH"` と `command -v uv python3 claude` を打ち、`HOME` が `<T>/home` で、`PATH` が渡した値のままで、各コマンドが渡したディレクトリから解決されることを確かめて残す。違えば打たずに環境を作り直す
3. `CLAUDE_CONFIG_DIR` の `plugins/installed_plugins.json` に、`ndf@` の行の `installPath` を確かめの手順 1 のチェックアウトの `plugins/ndf`、`scope` を `user` にした記録を 1 つだけ置く。`CLAUDE_CONFIG_DIR` の `settings.json` の `enabledPlugins` に、そのキーを `true` で明示する（項目が無い導入は無効と扱うため）
4. その環境で、手順書の 1 行と同じ入口（`python3 -I <T>/<チェックアウト>/plugins/ndf/cli/src/ndf_cli/__init__.py self install --dry-run` と `self install`）を打つ。`--dry-run` の後に、`<T>/shellrc`・`<T>/home` の rc とシェルの設定・uv のツールと Python の置き場が変わっていないことを確かめる。続けて、新しいシェルで `ndf --version`・`type claude`・`claude --help` を打つ。新しいシェルは 2 通りで起動し、結果を分けて残す。(i) rc を明示して読ませる確かめ: `env -i`（確かめの手順 2 の変数）で `bash --noprofile --norc` を起動し、devbase の確かめでは `<T>/shellrc/*.sh` を、devbase でない環境の確かめでは `<T>/home/.bashrc` を明示して読ませる（利用者の rc を読ませない）。(ii) ログインシェルの起動ファイルの確かめ（devbase でない環境だけ）: `bash -l` は使わない。ログインシェルは `/etc/profile` とそこから読む設定を実行し、検証する人のシステムの設定が `PATH` やコマンドを選び直すためである。代わりに、`env -i`（確かめの手順 2 の変数）で `bash --noprofile --norc -i` を起動し、`startup_files` が選んだ `<T>/home` のログインシェルの起動ファイル（`<T>/home/.bash_profile` など）だけを明示して読ませ、`ndf` と `claude` 関数が使えることを見る。ランチャーと本体が同じコミットから来る。`type claude` が関数を返すこと、`claude --help` が Claude Code の使い方を出すこと（NDF の中継の使い方でないこと）、`--no-claude-function` で入れ直すと `type claude` が関数を返さないことも見る。このとき新しいシェルの PATH は前の `ndf.sh` が足したもの（`NDF_SELF_PATH` がある）なので、`ndf.sh` は `claude` 関数の無い形で残り、rc の 1 行も残り、さらに新しいシェルで `ndf --version` が動くことを見る
5. 起動した本体が確かめの手順 1 のチェックアウトであることを確かめる。同じ環境変数のまま、チェックアウトの `plugins/ndf/bin/ndf` の名前を一時的に変えて `ndf --version` をもう一度打つ。終了コード 3 と「導入済みの NDF のプラグインが見つからない（<探した所>）」の 1 行が出れば、候補はそのチェックアウトだけだったことになる。確かめた後に名前を戻す
6. devbase の確かめでは、撤去の前に Python の置き方を 2 つに分けて確かめる。確かめの手順 2 の空の `<T>/shellrc` から始めるので、uv の管理の Python は確かめの手順 4 の導入が新しく入れたものだけになる。(a) 管理の Python が実際に入ったこと: `$DEVBASE_SHELLRC_DIR/.ndf/python` の下にディレクトリがあり、`.ndf/python.json` の `installed` が空でなく `pending` が無く、`ndf-cli` の環境の `python` の実体が `installed` の専用のディレクトリの下を指す。(b) 実行ファイルの置き場に、uv が余分に作った Python の実行ファイルもリンクも無いこと: 実行ファイルの置き場（`XDG_BIN_HOME`・`<T>/home/.local/bin`・`$DEVBASE_SHELLRC_DIR/.ndf/bin`）の直下に、`python`・`python3`・`python3.*` の名前のファイルや、`.ndf/python` の下を指すリンクが無い。ツールの環境（`$DEVBASE_SHELLRC_DIR/.ndf/tools/ndf-cli`）と本体の仮想環境（`XDG_CACHE_HOME` の下）の中の `python` は、動くために要るものなので (b) では見ない。前者は (a) で `.ndf/python` を指すことを確かめる。(a) が成り立たないときは、(b) の確かめは意味を持たないので、確かめられなかったとして扱う
7. 同じ環境で `ndf self uninstall` を打ち、置いたものが消え、`<T>` の外に何も書かれていないことを確かめる。devbase の確かめでは、`.ndf/python` の下の NDF が記録した Python も消えることを確かめる。続けて、中断した撤去の打ち直しを確かめる。確かめの手順 4 と同じく入れ直した後、同じ環境で `uv tool uninstall ndf-cli` だけを直に打ち、uv の撤去の後で止まった状態を作る。この uv には、`ndf self install` が uv の子にだけ渡す置き場を同じく渡す。確かめの手順 2 は `UV_TOOL_DIR`・`UV_TOOL_BIN_DIR` を環境から外しているので、渡さないと uv は既定の置き場を見てしまい、devbase の置き場のツールを消せない。devbase の確かめでは `UV_TOOL_DIR=$DEVBASE_SHELLRC_DIR/.ndf/tools UV_TOOL_BIN_DIR=$DEVBASE_SHELLRC_DIR/.ndf/bin uv tool uninstall ndf-cli` と打つ。devbase でない環境の確かめでは、`ndf self install` も uv の既定の置き場を使うので、何も足さずに `uv tool uninstall ndf-cli` と打つ。打った後、終了コードが 0 であることと、ツールの環境（devbase では `$DEVBASE_SHELLRC_DIR/.ndf/tools/ndf-cli`、それ以外では `uv tool dir` の下の `ndf-cli`）と実行ファイル（devbase では `$DEVBASE_SHELLRC_DIR/.ndf/bin/ndf`、それ以外では `uv tool dir --bin` の下の `ndf`）が無くなったことを確かめる。その状態で、手順書の打ち直しの入口 `python3 -I <T>/<チェックアウト>/plugins/ndf/cli/src/ndf_cli/__init__.py self uninstall` を打ち、どちらの環境でも終了コード 0 になり、導入のときに置いた `ndf.sh` と rc に足した 1 行が消えることを確かめる。devbase の確かめでは、NDF が記録した Python（`.ndf/python` の下）も消えることを確かめる（devbase でない環境では、NDF は Python を記録せず、撤去でも消さない）。手順書は `python3` が 3.11 より古い環境向けに uv の入口も載せるので、その入口でも同じ打ち直しを確かめる。使い捨ての環境の中で `python3` を 3.11 より古くするため、`<T>/py310/bin` に、uv が `<T>` の下へ入れた Python 3.10（`UV_PYTHON_INSTALL_DIR=<T>/uv-python uv python install 3.10`）を指す `python3` のリンクを置き、`PATH` の先頭に足す。`python3 --version` が 3.10 を出すことを確かめてから、もう一度入れ直し（uv の入口 `uv run --no-project --python '>=3.11' python -I <T>/<チェックアウト>/plugins/ndf/cli/src/ndf_cli/__init__.py self install`）、上と同じく uv の置き場を渡した `uv tool uninstall ndf-cli` だけを直に打つ。その状態で、手順書の uv の入口 `uv run --no-project --python '>=3.11' python -I <T>/<チェックアウト>/plugins/ndf/cli/src/ndf_cli/__init__.py self uninstall` を打ち、どちらの環境でも終了コード 0 になり、導入のときに置いた `ndf.sh` と rc に足した 1 行が消えることを確かめる。devbase の確かめでは、NDF が記録した Python（`.ndf/python` の下）も消えることを確かめる（devbase でない環境では、NDF は Python を記録せず、撤去でも消さない）
8. PR の本文に、選んだコミット・終了コード・置いたパス・`ndf --version` と `type claude` の出力・確かめの手順 5 の終了コードと 1 行・確かめの手順 6 の (a) と (b) の結果・確かめの手順 7 の 2 つの入口（`python3 -I` と uv）それぞれの打ち直しの終了コードと消えたパス・確かめの手順 9 の結果を残す。パスはすべて `<T>`・`HOME`・`DEVBASE_SHELLRC_DIR` を起点にした相対の表記（`$DEVBASE_SHELLRC_DIR/.ndf/bin/ndf` など）で書き、実際の絶対パス・利用者名・アカウントの登録名を載せない

9. 同じ版番号の正式版と試用版が並ぶとき、入れたランチャーが入れ元の試用版（確かめの手順 1 のチェックアウト）を選ぶことを確かめる。確かめの手順 5 までは候補を 1 つに絞るので、この経路を通らない。そこで、確かめの手順 6 の後、確かめの手順 7 の撤去の前に、同じ環境で次の (a)〜(g) を行う。
    - (a) 正式版を置く。配布済みのプラグインのうち、チェックアウトと同じ版番号の配布物を、独立したファイルとして `<T>/release` にコピーする。既存の導入へのリンクは置かない。そのうえで、実体が `<T>` の中にある `<T>/release/bin/ndf` だけを、自分のパスを 1 行出して終了コード 0 で終わるスクリプトに差し替え、実行権限を付ける。差し替えるのは、どちらの本体が起動したかを出力で見分けるためである。リンクを置いて差し替えると、利用中の正式版の `bin/ndf` が検証用のスクリプトに書き換わる
    - (b) 正式版を、Claude Code で同じ版の先頭に並ぶ有効な導入にする。`CLAUDE_CONFIG_DIR` の `plugins/installed_plugins.json` の `plugins` の先頭に、確かめの手順 3 の試用版とは別の `ndf@…` のキー（`ndf@release` など）を足し、`installPath` を `<T>/release`、`scope` を `user` にした記録を 1 つ置く。同じキーを `settings.json` の `enabledPlugins` で `true` にする。`enabledPlugins` に項目の無い導入は無効と扱われ、候補から外れるためである
    - (c) 正式版が候補に入ったことを確かめる。正式版は (b) で記録の先頭に置いたので、候補に入れば同じ版の中で先に並ぶ。チェックアウトの `plugins/ndf/bin/ndf` の名前を一時的に変えて `ndf --version` を打ち、`<T>/release` のスクリプトの 1 行が出ることを確かめてから名前を戻す。出なければ、正式版が候補に入っていないので、(b) を直してやり直す
    - (d) 入れ元の記録を確かめる。uv の置き場の `ndf-cli` の環境にある `ndf_cli-*.dist-info/direct_url.json` を読み、`url` がチェックアウトの `plugins/ndf/cli` を指すことを残す
    - (e) 新しいシェルで `ndf --version` を打ち、`<T>/release` のスクリプトの 1 行が出ずに、チェックアウトの本体の版が出ることを確かめる
    - (f) リンク方式で入れ直して確かめる。確かめの手順 4 の `self install` を、同じ環境変数に `UV_LINK_MODE=symlink` を足して打ち、終了コードが 0 であることを確かめる。続けて、`ndf-cli` の環境の `site-packages/ndf_cli/__init__.py` が、uv のキャッシュ（`<T>/uv-cache` の下）を指すシンボリックリンクであることを確かめる。リンクでなければ、リンク方式で入れ直せていないので、(d) と (e) を繰り返さずに、確かめられなかったとして扱う。リンクなら (d) と (e) を繰り返す
    - (g) 後片付けをする。(c)〜(f) の成否を残したら、(b) で足した正式版の記録と `enabledPlugins` の項目を消し、試用版だけの環境に戻す。そのうえで確かめの手順 7 を打つ。正式版を残したまま打つと、同じ版の選択が失敗しているとき、`ndf self uninstall` も正式版のスクリプトへ渡り、本体の撤去を確かめられないためである

    (c)〜(f) のどれかが確かめられなければ、設計書の「未確認のまま残ること」の同じ行を残したまま、PR の本文に確かめられなかったことを書く

`<T>` は確かめの後に消す。利用者のログイン・導入の記録・Codex の置き場・シェルの設定・uv の置き場と取得のキャッシュ・本体の仮想環境のキャッシュ・アカウントの登録簿には触れない。
