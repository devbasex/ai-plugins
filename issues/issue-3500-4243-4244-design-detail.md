# #3500 #4243 #4244 の詳細設計: NDF が作るファイルの保存先

設計書 [issue-3500-4243-4244-design.md](./issue-3500-4243-4244-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。読み手は実装する人とコードレビューの担当で、要る構成要素の節だけを引いて読む。呼び名（担当・相手役など）は設計書の「今の姿」の表にある。I で始まる番号（I2・I4・I7 など）は、設計書の「不変条件」の表の番号である。決定の中身と理由は設計書の「決定の記録」に、受け入れ条件は各課題の要求仕様にある。

この文書の関数名・パスは、2026-11-29 にこのブランチ（`5f41a4684`）で `git grep` して確かめた、これまでのコードに合わせている。

## 地図

この設計では、次のファイルを足す・変える（`*` は新設。パスは `plugins/ndf/` からの相対）。

```text
plugins/ndf/
├── contracts/
│   ├── domains/
│   │   ├── locations.json            # 列 class・ignored_by・private と行を足す
│   │   └── ndf-files.json            # 行と列 main_keys を直す
│   └── schemas/io/
│       ├── places.args.schema.json   * # 生成物
│       └── places.result.schema.json *
├── src/ndf/
│   ├── cli.py                        # サブコマンド places を登録する
│   ├── core/
│   │   ├── places.py                 * # 保存先を求める・用意する
│   │   ├── legacy_store.py           * # 前のバージョンの記録を移す・読み替える
│   │   ├── durable.py                # store_root を消し、読み出しで読み替える
│   │   ├── converge/location.py      # main_dir・main_worktree・default_base を消す
│   │   ├── converge/participants.py
│   │   ├── plan/{cli,runner,queue_run}.py
│   │   └── route/__init__.py          # プランに埋める worktree のパス
│   ├── checks/
│   │   ├── places.py                 * # 検査 places
│   │   ├── rules.json
│   │   └── run.py
│   ├── domains/
│   │   ├── places/{__init__,cli}.py  * # ndf places path
│   │   ├── crossrefactor/{workspace,launch,launch_decide,drive,final_gate,allocation}.py
│   │   ├── worktree/{repo,ndf_settings,allocations,trash,mainlock,create,testenv,setup,deps,merged,cli}.py
│   │   └── ...                       # 呼び出し元（「呼び出し元の置き換え」の表）
│   └── progress/{command,redo,stage_inputs,units_cli}.py, progress/plan/{run,cli}.py, progress/lane/machine.py, progress/gate/{records,entry}.py
└── tests/
    ├── core/test_places.py           *
    ├── core/test_legacy_store.py     *
    └── checks/test_places.py         *
```

この設計では、依存の向きは一方向で、循環を作らない。呼び出し元 → `ndf.core.places` の順に依存し、`places` は `ndf.core.legacy_store`・`ndf.contracts.facts`・`ndf.identity`・`ndf.adapters.git` に依存する。`legacy_store` は `places` を import しない。必要な共通ディレクトリとメインディレクトリは、`places` が引数で渡す。`places` は `legacy_store` を、`.ndf/var/` の下の行を初めて引く関数の中で import する。hook（`domains/hooks/guards/reading_check.py`）が `places` を読んでも、SQLite や DBOS のモジュールは読み込まれない。型の関係は設計書の「構成要素」の表と「ドメインモデル」にあり、ここでは描き直さない。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `src/ndf/core/places.py` | 新設 | 保存先の表からパスを求め、用意し、無視させる唯一のモジュール | `contracts.facts`・`identity`・`place_paths`・`adapters.git`・`core.legacy_store` | `places`・`PlaceError` | `resolve`・`prepare`・`file_path`・`settings_path`・`prepare_file`・`relpath`・`file_relpath`・`main_dir`・`common_dir`・`legacy_pair`・`read_pair`・`forget` |
| `src/ndf/place_paths.py` | 新設 | 保存先の表の列 `path` を読み、起点からの相対パスを返す。`places` を読めない層（`contracts`・`adapters`）と hook も呼ぶ | `identity`（ほかは標準ライブラリだけ） | `place_paths`・`UnknownPlace` | `rel`・`file_rel`、定数 `CONTRACTS_DIR` |
| `src/ndf/contracts/__init__.py` | 変更 | コントラクトの保存先の既定を `place_paths.CONTRACTS_DIR` から得る（同じ値を 2 か所に書かない） | `place_paths` | `contracts` | — |
| `contracts/hooks/imports.json` | 変更 | hook のエントリポイントが読めるモジュール（`entry.modules`）に `ndf.place_paths` を足す | — | — | — |
| `src/ndf/core/legacy_store.py` | 新設 | `.git/ndf/` の 4 つの対象を検証つきで 1 回だけ移し、旧位置のパスを読み替える | `core.durable_locks`・`sqlite3` | `legacy_store`・`LegacyError`・`Pair` | `pending`・`migrate`・`moved`・`relocate`・`original` |
| `src/ndf/adapters/git.py` | 変更 | 主 worktree を求める手順を持ち、`Git.remote()` もそれを使う | — | `adapters.git` | `repo_roots`・`main_worktree_of`・`forget_roots`・`remote` |
| `src/ndf/domains/records/mvv.py`・`src/ndf/domains/hooks/{strict.py,guards/reading_check.py,guards/context_limit.py}` | 変更 | 主 worktree の求め方をそろえる | `core.places`（hook はファイルを読む `strict.main_dir_of`） | 各モジュール | `repo_key`・`main_dir_of`・`_remote_slug`・`_tracked` |
| `src/ndf/domains/places/__init__.py` | 新設 | パッケージ | — | — | — |
| `src/ndf/domains/places/cli.py` | 新設 | `ndf places path` | `core.places`・`contracts.result` | `places.cli` | `main` |
| `src/ndf/cli.py` | 変更 | サブコマンドの表に `places` を足す | — | `cli` | — |
| `contracts/schemas/io/places.args.schema.json` | 新設 | 引数のスキーマ（生成物） | — | — | — |
| `contracts/schemas/io/places.result.schema.json` | 新設 | 結果 JSON のスキーマ | — | — | — |
| `contracts/domains/locations.json` | 変更 | 列 `class`・`ignored_by`・`private` と行を足し、行 `ndf-sprints` を消す | — | — | — |
| `contracts/domains/ndf-files.json` | 変更 | 行 `worktree-registry`・`notes` を足し、`project-analysis-ignore` を消し、行 `worktree` の列 `main_keys` に `keys` の全部を書き、行 `worktree-local` の `location` を `ndf-main` にする | — | — | — |
| `src/ndf/checks/places.py` | 新設 | 検査 `places` の 3 つの形と、表の行どうしの決まりへの違反を落とす | `checks.model` | `checks.places` | `check` |
| `src/ndf/checks/rules.json`・`src/ndf/checks/run.py` | 変更 | 規則 `places` を登録する | — | — | — |
| `src/ndf/core/durable.py` | 変更 | `store_root` を消す。記録の読み出しで旧位置のパスを読み替える | `core.places`・`core.legacy_store` | `durable` | `store_root`（削除）・`session`・`_serializer_class` |
| `src/ndf/core/converge/location.py` | 変更 | 起点を求める関数を消し、作業場所の根だけを残す | `core.places` | `location` | `main_dir`・`main_worktree`・`default_base`（削除）・`work_root` |
| `src/ndf/core/plan/runner.py` | 変更 | プランの要約（`run_digest` が返すハッシュ）と作業場所のオーナーの名前を求める前に `original` を通し、`run.json` に `paths` を書く。承認の回答待ちを記録するファイルと結果のバックアップを読み替える | `core.places`・`core.legacy_store` | `runner` | `prepare`・`_record_run`・`_spec`・`read_marker`・`stored_result`・`_paths_of` |
| `src/ndf/core/plan/cli.py` | 変更 | 引数のパスを読み替え、状態の保存先を `places` から得る | `core.places` | `plan.cli` | `main` |
| `src/ndf/core/plan/queue_run.py` | 変更 | `stable_dir` を `places.main_dir` にする | `core.places` | `queue_run` | `stable_dir` |
| `src/ndf/core/route/__init__.py` | 変更 | プランに埋める開発の worktree のパスを `places` から得る | `core.places` | `route` | `derived_locally` |
| `src/ndf/contracts/worker_kinds.py` | 変更 | 値を書く前と読んだ後に読み替える | `core.legacy_store` | `worker_kinds` | `hand_plan_values`・`read_values` |
| `src/ndf/progress/gate/entry.py` | 変更 | `ndf answer work` が読んだ `values.json` の値を読み替える | `core.places`・`core.legacy_store` | `entry` | `_work_handoff` |
| `src/ndf/progress/command.py` | 変更 | 状態の保存先と識別を `places` から得る | `core.places` | `command` | `store_root_of`・`repo_id` |
| `src/ndf/progress/plan/run.py` | 変更 | 計画の記録を `main` から求める | `core.places` | `plan.run` | `record_dir` |
| `src/ndf/domains/worktree/repo.py` | 変更 | `locate` のメインディレクトリを `places.main_dir` にする | `core.places` | `repo` | `locate`・`worktrees_dir` |
| `src/ndf/domains/worktree/ndf_settings.py`・`src/ndf/domains/release/ndf_settings.py`・`src/ndf/domains/release/cli.py` | 変更 | 設定のファイルを読む位置を `places` から得る。読む位置そのものは変えない | `core.places` | `ndf_settings`・`release.ndf_settings`・`release.cli` | `shared_file`・`local_file`・`_file`（削除）・`path_of`・`_main_dir`・`_root_common_dir`（削除） |
| `src/ndf/domains/worktree/{allocations,trash,mainlock}.py`・`src/ndf/domains/project/strategy_write.py`・`src/ndf/domains/loop/acceptance.py`・`src/ndf/domains/release/record_share.py` | 変更 | `.git/` の下のパスを `.ndf/var/` の行へ変える | `core.places` | 各モジュール | 保存先を返す関数（「呼び出し元の置き換え」） |
| `src/ndf/domains/worktree/deps.py` | 変更 | 依存の用意が済んだ目印を `.ndf/tmp/` へ移す | `core.places` | `deps` | `mark_file` |
| `src/ndf/domains/worktree/create.py` | 変更 | 根の `.gitignore` の登録の確かめをやめ、保存先を `prepare` で作る | `core.places` | `create` | `_check_location`・`create` |
| `src/ndf/domains/worktree/testenv.py`・`src/ndf/domains/worktree/setup.py` | 変更 | 証跡の保存先を `prepare` で作り、`info/exclude` へ書かない | `core.places` | `testenv`・`setup` | `_exclude_evidence`（削除） |
| `src/ndf/domains/crossrefactor/workspace.py`・`src/ndf/domains/crossrefactor/launch_decide.py` | 変更 | 作業場所の保存先を `prepare` で作り、`info/exclude` へ書かない | `core.places` | `workspace`・`launch_decide` | `_dir_of`・`root_of`・`_exclude_results`（削除）・`prepare`・`reset_results` |
| `src/ndf/domains/crossrefactor/{launch,drive,final_gate,local_gate}.py` | 変更 | 担当の起動の直前と、直しの起点のコミット（直しの前の HEAD）を記録する前に `.cross_refactoring/` を作り直す | `crossrefactor.workspace` | 各モジュール | `run`・`_items`・`_flaky_fix`・最後の修正の繰り返し・`run_local_gate` |
| `src/ndf/domains/project/{write,cli,analysis_record}.py` | 変更 | 解析の `.gitignore` を自分で書かない | `core.places` | 各モジュール | — |
| ほかの呼び出し元 | 変更 | 保存先を `places` で求める | `core.places` | — | 「呼び出し元の置き換え」の表 |
| `tests/core/test_places.py`・`tests/core/test_legacy_store.py`・`tests/checks/test_places.py` | 新設 | 単体テスト | — | — | — |

サブコマンドの引数のスキーマとコントラクトのページは、検査 `spec` の生成で作り直す（保存先は `src/ndf/checks/rules.json` の `spec.generated` が持つ）。

## 保存先を求める・用意する（`ndf.core.places`）

満たす決定: 決定 1・3・4、受け入れ条件 #4243-2・3・4・8・10、#3500-1・2・3・4、#4244-7・8

この詳細設計では、保存先の表を読んでパスを作る処理を `ndf.core.places` の 1 か所に集める。呼び出し元は保存先の名前と作業ディレクトリを渡すだけで、起点を自分で求めない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `resolve` | `src/ndf/core/places.py` | 新設 | `resolve(name: str, cwd: Path, env: Mapping[str, str] \| None = None) -> Path` | 表 `locations` の行 `name` の絶対パスを返す。フォルダは作らない（前のバージョンの記録を移すときの例外は、下の「副作用」） |
| `prepare` | `src/ndf/core/places.py` | 新設 | `prepare(name: str, cwd: Path, env: Mapping[str, str] \| None = None) -> Path` | 「用意の規則」に従ってフォルダを作り、無視させてからパスを返す |
| `file_path` | `src/ndf/core/places.py` | 新設 | `file_path(row: str, cwd: Path, env: Mapping[str, str] \| None = None) -> Path` | 表 `ndf-files` の行 `row` のファイルの絶対パスを返す |
| `settings_path` | `src/ndf/core/places.py` | 新設 | `settings_path(row: str, cwd: Path) -> Path` | 表 `ndf-files` の設定の行 `row` を読む位置を返す。行の列 `main_keys` が列 `keys` をすべて含めば、メインディレクトリのファイルである。そうでなければ `file_path(row, cwd)` と同じである。ファイルが在るかは見ない（「設定の読み」） |
| `prepare_file` | `src/ndf/core/places.py` | 新設 | `prepare_file(row: str, cwd: Path, env: Mapping[str, str] \| None = None) -> Path` | ファイルの保存先のフォルダを用意し、追跡するフォルダの中の追跡しないファイルなら `.ndf/.gitignore` に行を足す。ファイルは作らない |
| `relpath` | `src/ndf/core/places.py` | 新設 | `relpath(name: str) -> str` | 行 `name` の起点からの相対パス（列 `path`）を返す。行が無ければ `PlaceError`、あれば `place_paths.rel` の値である。正規表現や表示のように相対パスだけが要る所と、起点を自分で持つ呼び出し元が使う |
| `file_relpath` | `src/ndf/core/places.py` | 新設 | `file_relpath(row: str) -> str` | 行 `row` の、保存先の起点からの相対パス（`<locations の path>/<ndf-files の path>`）を返す。行が無ければ `PlaceError`、あれば `place_paths.file_rel` の値である。`settings/renames.relpath` の今の中身を移す |
| `rel`・`file_rel` | `src/ndf/place_paths.py` | 新設 | `rel(name: str) -> str`・`file_rel(row: str) -> str` | `relpath`・`file_relpath` と同じ値を、表のファイルを標準ライブラリで読んで返す。行が無ければ `UnknownPlace`（`LookupError`）。表は 1 プロセスに 1 回だけ読む。表の形は確かめない（規則 `facts` が確かめる）。`places` を読めない `contracts`・`adapters` の層と hook が直に呼ぶ |
| `main_dir` | `src/ndf/core/places.py` | 新設 | `main_dir(cwd: Path) -> Path` | 主 worktree の最上位を返す。`adapters.git.main_worktree_of` を呼び、`GitError` を `PlaceError` に包む |
| `common_dir` | `src/ndf/core/places.py` | 新設 | `common_dir(cwd: Path) -> Path` | 覚えた git の共通ディレクトリ（実体のパス）を返す。識別の値を作る所が、git を打ち足さずに使う |
| `legacy_pair` | `src/ndf/core/places.py` | 新設 | `legacy_pair(cwd: Path) -> legacy_store.Pair` | 旧位置 `<共通ディレクトリ>/<identity の name>/state` と新しい位置 `<メインディレクトリ>/.ndf/var/state` の組を返す |
| `read_pair` | `src/ndf/core/places.py` | 新設 | `read_pair(cwd: Path) -> Optional[legacy_store.Pair]` | 記録を読み替える処理が使う組を返す。読み替えないときは `None`（下の `read_pair` の項） |
| `forget` | `src/ndf/core/places.py` | 新設 | `forget() -> None` | プロセスの中で覚えた起点と、移し替えを済ませた印を消す。テストが作業ディレクトリを切り替えるときに使う |
| `repo_roots`・`forget_roots` | `src/ndf/adapters/git.py` | 新設 | `repo_roots(cwd: Path) -> Roots`・`forget_roots() -> None` | 1 回の `rev-parse` で最上位・git ディレクトリ・共通ディレクトリを求めて覚える。`places` の起点はこれを呼んで得る。`forget_roots` は覚えた値を消し、`places.forget` が呼ぶ |
| `main_worktree_of` | `src/ndf/adapters/git.py` | 新設 | `main_worktree_of(cwd: Path) -> Path` | 設計書の「処理の流れ」の 3 つの手順で主 worktree の最上位を求める。求められなければ `GitError`。結果はプロセスの中で覚える。`adapters` は `core` を読めないので、手順はここに置く |
| `remote` | `src/ndf/adapters/git.py` の `Git` | 変更 | `remote(self) -> str`（変えない） | `remote_of(main_worktree_of(self.cwd))` を返す。`git worktree list` の先頭は使わない。求められなければ `GitError` で、既定のリモートへ代えない |

- `resolve`
  - 事前条件: `name` が表 `locations` の id である
  - 事後条件: 列 `env` の環境変数に空でない値があれば、その値の絶対パスである。無ければ、起点に列 `path` を足したパスである。起点は、`repo` が今の worktree の最上位、`main` が `main_dir`、`state` が `identity.load().state_dir`、`config` が `identity.claude_config_root(env)` である。起点（列 `root`）が `env` の行で、環境変数に値が無ければ `PlaceError`。返すパスは、同じ `cwd` の実体のパスなら毎回同じである
  - 副作用: 同じプロセスで初めて `repo` か `main` の起点を求めるときだけ git を打つ（回数は設計書の「git のコマンドを打つ回数」）。`.ndf/var/` の下の行（行 `ndf-var`、`ignored_by` が `ndf-var` の行、`file_path`・`prepare_file` が引く `location` が `ndf-var` のファイルの行）を初めて引くときは、`_ensure_migrated` を 1 回呼ぶ。移し替えが要るとき（`legacy_store.pending` が真）だけは、`resolve` でも `.ndf/var/` と `*` の `.gitignore` を作ってから記録を移す。要らなければ何も作らない
- `_ensure_migrated`（`places` の中の関数）
  - 手順: `legacy_store.pending` が真なら、`prepare` の用意の部分（移し替えを呼ばない内部の関数。`prepare` 自体を呼ぶと再帰する）で `ndf-var` を用意してから、`legacy_store.migrate` を呼ぶ。偽なら何も作らず、`migrate` も呼ばない
- `prepare`
  - 事前条件: `resolve` と同じ
  - 事後条件: フォルダがある。`tracked` が偽で `ignored_by` を持たない行のフォルダには `.gitignore` があり、新しく書いたときの中身は `*` の 1 行である。既にあった `.gitignore` の中身は変わらない。`ignored_by` を持つ行では、親のフォルダに `*` の `.gitignore` があり、自分の中には書かない。環境変数で差し替えた位置には書かない
  - 副作用: `mkdir -p` と、`.gitignore` の新規の書き込み（同じディレクトリの一時のファイルへ書いてから `os.replace`）
- `read_pair`
  - 事前条件: `cwd` は呼び出し元の作業ディレクトリか、ステートマシンの保存先の根である。`--state-dir` が指す状態の保存先は渡さない。git の外や別のリポジトリのことがあるためである
  - 事後条件: `legacy_pair(cwd)` が組を求められなければ（git の外など）`None`。求められれば、`resolve("ndf-var", cwd)` を引いて移し替えを先に済ませ、旧位置に目印があれば組を、無ければ `None` を返す。移し替えが止まったときの `PlaceError` は `None` にせず、呼び出し元へ返す
- `prepare_file`
  - 事後条件: 行の `location` を `prepare` した後の状態である。`location` の行の `tracked` が真で、ファイルの行の `tracked` が偽なら、`location` のフォルダの `.gitignore` に、そのフォルダからの相対パスの行がちょうど 1 つある
  - 副作用: `.gitignore` への追記（行が無いときだけ。末尾に改行が無ければ改行を足してから書く）。`.gitignore` か保存先がシンボリックリンクなら、たどって書かずに `PlaceError("precondition")` にする
- `main_dir`
  - 事後条件: 返すパスは主 worktree の最上位の実体のパスで、そこで `git rev-parse --git-dir` と `--git-common-dir` が同じ値を返す
  - 副作用: git の起動（1〜3 回。2 回目からは 0 回）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `resolve`・`prepare`・`file_path`・`prepare_file` | 表に無い名前 | 呼び出し元の誤り | `facts` の行を引く所 | `PlaceError("invalid")` を呼び出し元へ返す | `ndf places path` では `invalid`・終了コード 2。ほかのコマンドではそのコマンドの停止の形 | 後始末は無い。名前を直して再実行する |
| `resolve` ほか | git の外・bare のリポジトリ | `git rev-parse` が 0 以外で終わった | `_roots` | `PlaceError("precondition")`。推測のパスを返さない | 停止の文に作業ディレクトリと git の標準エラーを載せる。終了コード 3 | 後始末は無い。リポジトリの中で打ち直す |
| `main_dir` | 主 worktree を求められない | `core.worktree` を設定していない `--separate-git-dir` のリポジトリの linked worktree・確かめの不一致 | `_main` の手順 2・3 | `PlaceError("precondition")` | 停止の文に「`git config core.worktree <メインディレクトリ>` を設定すると求められる」を載せる。終了コード 3 | 設定してから再実行できる |
| `resolve` | 起点（列 `root`）が `env` の行で、環境変数に値が無い | 呼び手が環境変数を渡していない | `_base` | `PlaceError("precondition")` | 環境変数の名前を載せる。終了コード 3 | 値を渡して再実行する |
| `resolve` | 起点が `state` の行で状態の保存先が無い | `identity.load()` の失敗 | `_base` | `IdentityError` を `PlaceError("precondition")` に包む | 元の文を載せる。終了コード 3 | 再実行できる |
| `.ndf/var/` の下を引く関数 | 移し替えが止まった | `legacy_store.LegacyError` | `_ensure_migrated` | `PlaceError("precondition")` に包み、`paths` を引き継ぐ。移し替えを済ませた印は付けない | 2 つのパスかロックのオーナーを載せる。終了コード 3 | 次のプロセスがやり直す |
| `prepare`・`prepare_file` | フォルダか `.gitignore` を作れない | 権限・ディスク | `mkdir`・書き込み | `OSError` を `PlaceError("precondition")` に包む。`.gitignore` の無いフォルダへは書かずに止まる（I4） | パスと理由を載せる。終了コード 3 | 一時のファイルは `finally` で消す。原因を直して再実行する |

### 処理の手順

手順 1〜3 の中身は、設計書の「処理の流れ」の「メインディレクトリ」にある。下の表の `main_dir` の行の手順と回数は、`adapters.git.main_worktree_of` が持つ。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `main_dir` | 手順 1 で git ディレクトリ ＝ 共通ディレクトリ | 手順 1 の最上位を返す（1 回） |
| `main_dir` | 違う。共通ディレクトリの名前が `.git` | 候補は共通ディレクトリの親。手順 3 で確かめる（2 回） |
| `main_dir` | 違う。名前が `.git` でない | 共通ディレクトリで `git rev-parse --show-toplevel` を打って候補を得て、手順 3 で確かめる（3 回）。打てなければ `PlaceError` |
| `main_dir` | 手順 3 で、最上位が候補と違う・git ディレクトリか共通ディレクトリが手順 1 の共通ディレクトリと違う | `PlaceError` |
| `prepare` | `tracked` が偽、`ignored_by` が無い、環境変数で差し替えていない | `mkdir` の後、`.gitignore` が無ければ `*` を書く |
| `prepare` | `ignored_by` がある | 親の行を先に `prepare` し、自分は `mkdir` だけ |
| `prepare` | `tracked` が真、または環境変数で差し替えた | `mkdir` だけ |
| `prepare` | 列 `private` が真（上のどの行にも重ねる） | `mkdir` の後に `os.chmod(0o700)`。umask に左右されず、既にあるフォルダも直す |

- 比べるパスはすべて `os.path.realpath` でそろえてから比べる
- `ignored_by` が指す親の行は、自分では `ignored_by` を持たない（検査 `places` の `_table_shape` が落とす。「保存先の表」）。そのため親を用意する再帰は 1 回で終わる

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Roots` | 型（`top: Path`・`git_dir: Path`・`common: Path`・`main: Path \| None`） | `src/ndf/adapters/git.py` | — |
| `_ROOTS` | プロセスの中の辞書（作業ディレクトリの実体のパス → `Roots`） | `src/ndf/adapters/git.py` | 空 |
| `_MIGRATED` | プロセスの中の集合（移し替えを済ませた共通ディレクトリ） | `src/ndf/core/places.py` | 空 |
| `IGNORE_ALL` | 定数（`.gitignore` の中身） | `src/ndf/core/places.py` | `"*\n"` |
| 機械の状態のディレクトリの行の id | 定数 | 表 `locations` の行 `ndf-var`。コードは `VAR = "ndf-var"` だけを持ち、パスは表から引く | `ndf-var` |
| `PlaceError` | 例外（`kind: str`・`detail: str`・`paths: tuple[Path, ...]`） | `src/ndf/core/places.py` | — |

`places.forget` はこの辞書も消す。`_ROOTS` は `contextvars` でなくモジュールの辞書にする。CLI の 1 回の起動が 1 プロセスで、スレッドをまたいで同じ値を使うためである。`settings_roots.roots_once` の範囲の外でも覚える。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 複数のプロセスが同じフォルダを `prepare` する | フォルダと `.gitignore` | 取らない。`mkdir(exist_ok=True)` と、一時のファイルから `os.replace` で書く `.gitignore` は、どちらが先に終わっても同じ中身になる | 冪等。途中で止まっても、次の `prepare` が足りない所だけを作る |
| 複数のプロセスが同じ `.ndf/.gitignore` に行を足す | `.ndf/.gitignore` | 取らない。追記は 1 回の `write` で行う。2 つが同時に足すと行が 2 つになることがあるが、無視の振る舞いは変わらない | 2 回目の `prepare_file` は行があるので足さない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `resolve`・`file_path` | `facts.value`（表の値を引く） | `git grep -n 'def value' src/ndf/contracts/facts.py` | 使う |
| `resolve` | `settings_roots.settings_root`（作業ディレクトリごとに最上位を覚える） | `git grep -n 'def settings_root'` | 使えない。範囲（`roots_once`）の中だけで覚え、共通ディレクトリを持たない。`settings_root` は設定のファイルを読む根として残す |
| `main_dir` | `converge/location.main_worktree`・`worktree/repo.locate`・`backlog/state.main_dir` | `git grep -n 'def main_dir\|def main_worktree\|def locate'` | 使えない。3 つは求め方が違い、`--separate-git-dir` で結果が割れる（設計書の決定 3）。`places.main_dir` に置き換えて消す |
| `common_dir` | `adapters/git.Git.common_dir` | `git grep -n 'def common_dir' src/ndf/adapters/git.py` | `_roots` の中では使わない。1 回の `rev-parse` で 3 つの値を取るためである。`Git.common_dir` は残す |
| `prepare` | `crossrefactor/workspace._exclude_results`・`worktree/testenv._exclude_evidence`・`project/write` の解析の `.gitignore` | `git grep -n 'info/exclude\|gitignore' src/ndf` | 使えない。`info/exclude` か保存先ごとの書き方で、追跡済みのファイルに効かない。3 つとも消して `prepare` にする |
| `relpath`・`file_relpath` | `settings/renames.relpath` | `git grep -n 'def relpath'` | 中身を `file_relpath` へ移し、`renames.relpath` は `places.file_relpath` を呼ぶだけにする |
| `settings_path` | 列 `main_keys` を読む既存の処理 | `git grep -n 'main_keys' -- plugins/ndf/src`（2026-11-29） | 使えない。読むのは検査と文書の生成（`checks/spec_model.py`・`spec_docs.py`・`spec_render.py`）だけで、実行時に読む関数は無い。`settings_path` が実行時の最初の読み手になり、`checks/spec_model.py` と同じく列が無い行を空の並びとして読む |
| `prepare_file` | `domains/records/files.path`（設定のファイルのパス） | `git grep -n 'def path' src/ndf/domains/records/files.py` | 使えない。根を呼び手から受け、用意と無視をしない。追跡する設定のファイルを読む関数として残す |
| `legacy_pair` | `core/durable.store_root`（旧位置の求め方） | `git grep -n 'def store_root'` | 使えない。消す関数で、新しい位置を返さない。旧位置の形（`<共通ディレクトリ>/<name>/state`）だけを合わせる |
| `forget` | `settings_roots.roots_once`（範囲を抜けると覚えた値を捨てる） | `git grep -n 'def roots_once'` | 使えない。`places` は範囲を持たずプロセスの間覚えるので、テストが明示して消す関数が要る |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `resolve` | `repo`・`main`・`state`・`config`・`env` の各行で、期待のパスを返す。メインディレクトリ・linked worktree・サブディレクトリから `main` の行が同じパスになる | 環境変数が空文字なら表の位置を返す。git の起動の回数（メインディレクトリで 1 回、linked worktree で 2 回、2 回目から 0 回） | 表に無い名前で `invalid`。git の外・bare で `precondition` |
| `main_dir` | 通常のリポジトリ・`--separate-git-dir`・サブモジュール（それぞれメインディレクトリと linked worktree） | `core.worktree` を設定した `--separate-git-dir` の linked worktree | `core.worktree` の無い `--separate-git-dir` の linked worktree で `precondition`。停止の文に `git config core.worktree` が入る |
| `prepare` | 追跡しないフォルダに `*` だけの `.gitignore` ができ、中のファイルが `git add -A` で入らない | 既にある `.gitignore` が変わらない。`ignored_by` の子を先に用意しても親に `.gitignore` があり、子に無い。環境変数の位置に書かない。`worktree-trash` は権限が `0700` で、`0755` で既にあっても `0700` になる | 書けないディレクトリで `precondition`。`.gitignore` の無いフォルダが残らない |
| `settings_path` | linked worktree から行 `worktree` を引くと、メインディレクトリの `.ndf/worktree.json` を返す。行 `release` を引くと、今の worktree の `.ndf/release.json` を返す | 表を差し替えて行 `worktree` の `main_keys` から 1 つ外すと、今の worktree のファイルを返す。列 `main_keys` の無い行は今の worktree のファイルを返す | 表に無い行で `invalid` |
| `prepare_file` | `worktree-local` で `.ndf/.gitignore` に `worktree.local.json` の行が足される。`.ndf/.gitignore` に行の無いリポジトリで `ndf worktree create` と `ndf worktree init` を打つと、それぞれ行が足される | 2 回呼んでも行が増えない。末尾に改行の無い `.gitignore` に足すと行が割れない | — |
| `common_dir`・`legacy_pair` | `resolve` の後に呼んでも git を打ち足さない | — | — |
| `forget` | 呼んだ後は git をもう一度打つ | — | — |
| `Git.remote`・`mvv.repo_key`・`strict.main_dir_of` | `--separate-git-dir` のリポジトリとサブモジュールで、メインディレクトリの `remote` の設定とパスを返す | 通常のリポジトリでは `repo_key` の値がこれまでと同じ | `core.worktree` の無い `--separate-git-dir` の linked worktree で、`remote` は `GitError`（既定のリモートへ代えない）、`main_dir_of` は `None` |

## `ndf places path`

満たす決定: 決定 3、受け入れ条件 #4243-7

この詳細設計では、手順書の AI と外部のコマンドがパスを組まずに受け取れるよう、サブコマンド `places` を足す。形は設計書の「入出力のコントラクト」のとおりで、ここでは関数を書く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `main` | `src/ndf/domains/places/cli.py` | 新設 | `main(argv: list[str]) -> int` | 引数を読み、`resolve` か `prepare` の結果を結果 JSON（`tool` は `places`、`outputs` は `path`・`id`）で出す |

- `main`
  - 事前条件: `argv` の先頭がサブコマンド `path`
  - 事後条件: 成功なら `status` が `ok` で、`outputs.path` が絶対パスである
  - 副作用: `--prepare` のときだけ、フォルダと `.gitignore` を作る。例外は、`.ndf/var/` の下の名前を引いて前のバージョンの記録を移すときで、`--prepare` が無くても `.ndf/var/` を作って記録を移す（「保存先を求める・用意する」の `resolve`）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `main` | 表に無い名前 | 入力の誤り | `PlaceError.kind == "invalid"` | 止める | `result.stopped(..., "invalid", ...)`・終了コード 2 | 名前を直して再実行する |
| `main` | 求められない | git の外・主 worktree が無い・移し替えの停止 | `PlaceError.kind == "precondition"` | 止める | `cause.kind` が `precondition`・終了コード 3。`paths` があれば `cause` に載せる | 原因を直して再実行する |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `main` | `contracts.result` の `emit`・`stopped`（結果 JSON と停止の形） | `git grep -n 'def stopped\|def emit' src/ndf/contracts/result.py` | 使う |

### 単体テストの観点

| 関数 | 正常 | 異常 |
| --- | --- | --- |
| `main` | 結果 JSON の `outputs.path` が絶対パスで、`--prepare` のとき `.gitignore` がある | 無い名前で終了コード 2、git の外で 3 |

## 保存先の表（`locations.json`・`ndf-files.json`）

満たす決定: 決定 1・2・7、受け入れ条件 #4243-1・5・6

この詳細設計では、設計書の「データ構造」の表のとおりに行と列を直す。足す列は、今の表のスキーマ（列の定義）に型と `summary`（説明）を書き足し、表の形の検査の対象にする。新しい関数は無い。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 列 `class` | 設定値（`settings`・`shared`・`machine`・`scratch`） | `contracts/domains/locations.json` の `columns` | 省ける（`state`・`config`・`env` の行と、追跡する成果物の行は持たない） |
| 列 `ignored_by` | 設定値（保存先の id） | `contracts/domains/locations.json` の `columns`。`ref` は同じ表 | 省ける |
| 列 `private` | 設定値（真偽） | `contracts/domains/locations.json` の `columns` | 省ける（偽とみなす）。真は行 `worktree-trash` だけ |
| 行 `ndf-main`・`ndf-notes`・`ndf-var`・`ndf-state`・`ndf-locks`・`worktree-trash`・`release-record`・`cross-work`・`cross-refactoring`・`testenv-evidence` | 行 | `contracts/domains/locations.json` | 設計書の「保存先ごとの決まり」の表 |
| 行 `worktree-registry`（`location` は `ndf-var`）・`notes`（`location` は `ndf-notes`、`ends` は `cleanup`） | 行 | `contracts/domains/ndf-files.json` | — |
| 列 `main_keys` | 設定値（キーの名前の配列） | `contracts/domains/ndf-files.json` の行 `worktree`（`keys` と同じ 6 つ。`["remote", "guard", "follow_branch", "deps", "localenv", "testenv"]`）。行 `release` には足さない（設計書の決定 7） | 行 `project` の書き方に合わせる |

列の型と値の集合は、これまでの表のスキーマの検査（`ndf check` の規則 `facts`。列の設定から行の JSON スキーマを作る）が見る。行どうしの決まりは JSON スキーマで表せないので、検査 `places` の `_table_shape` が見る（「検査 `places`」）。決まりは次の 3 つである。

- 起点が `repo`・`main` で `tracked` が偽の行は、`class` が `shared`・`machine`・`scratch` のどれかである
- `ignored_by` が指す行は、同じ表にあり、`ignored_by` を持たず、`tracked` が偽で、自分のパスがその行のパスの下にある
- `class` を持つ行の起点は `repo` か `main` である

## 前のバージョンの記録を移す（`ndf.core.legacy_store`）

満たす決定: 決定 5、受け入れ条件 #4244-4・5・6、#3500-9

この詳細設計では、設計書の「処理の流れ」の「前のバージョンの記録を移す」を、`places` から呼ばれる 1 つの関数と、旧位置のパスを読み替える 2 つの関数にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `migrate` | `src/ndf/core/legacy_store.py` | 新設 | `migrate(legacy: Path, var_dir: Path) -> tuple[str, ...]` | `legacy`（`<共通ディレクトリ>/<identity の name>`）の 4 つの対象を、対象ごとに判定して `var_dir`（`.ndf/var/`）へ移し、移した対象の名前を返す |
| `pending` | `src/ndf/core/legacy_store.py` | 新設 | `pending(legacy: Path) -> bool` | 移し替えが要るかを返す（条件は「処理の手順」の表）。何も作らず、何も消さない |
| `moved` | `src/ndf/core/legacy_store.py` | 新設 | `moved(legacy: Path) -> bool` | 旧位置に移し替えの目印（`state/format.json` の `moved_to`）があるかを返す |
| `relocate` | `src/ndf/core/legacy_store.py` | 新設 | `relocate(value: T, pair: Pair) -> T` | 文字列・辞書・リスト・タプルをたどり、文字列の中の `pair.old` を `pair.new` に置き換えた値を返す |
| `original` | `src/ndf/core/legacy_store.py` | 新設 | `original(value: T, pair: Pair) -> T` | `relocate` の逆向き（`pair.new` を `pair.old` へ）の値を返す |

- `migrate`
  - 事前条件: `var_dir` は呼ぶ側の `places._ensure_migrated` が用意してある（`*` の `.gitignore` がある）。呼ぶのは `places` だけである
  - 事後条件: 4 つの対象のそれぞれで、次のどちらかが成り立つ
    1. 移し元が無い（`state/` は目印だけ）
    2. `LegacyError` が上がり、移し元が残っている
  - 事後条件（あわせて成り立つこと）:
    - 最終の名前（`.ndf/var/<対象>`）があれば、検証を通った中身である
    - `.ndf/var/*.migrating` と `<legacy>/*.removing` は残っていない（排他を取れずに止まったときを除く）
    - `<legacy>/*.moving` は、失敗して元の名前へ戻せなかったときと、途中で止まったときだけ残る
  - 副作用: 旧 `state.lock` の排他を上限まで待って取る。割り当て表を移すときは `worktree-registry.json.lock` の排他も取る。コピー・`rename`・削除。`state/` を移したら `<legacy>/state/format.json` を書く
- `relocate`・`original`
  - 事前条件: `pair.old` と `pair.new` は実体の絶対パスの文字列である
  - 事後条件: 置き換えるのは、パスの後ろが文字列の終わりか、名前に使う文字（英数字・`_`・`.`・`-`）以外の文字のときだけである。`state.lock` や `state.v10-*` は置き換えない。置き換える箇所が無ければ、同じオブジェクトを返す
  - 副作用: 無い

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `migrate` | 旧 `state.lock` を取れない | 前のバージョンのセッションが共有で持ち続ける・移し替え中の別のプロセスが上限を超えて持つ | `durable_locks.exclusive_lock` の `StoreInUse` | `LegacyError` にし、オーナーを添える。何も消さない | `precondition`・終了コード 3。オーナーとロックのパス | 後始末は無い。セッションを止めて再実行する |
| `migrate` | コピーの検証に通らない | 移し元の破損・コピーの途中の書き込み | `_same` | 一時の名前のコピーを消し、`LegacyError` にする | `precondition`・終了コード 3。対象と、違ったファイルの相対パス（DB は DB の名前） | 移し元は残る。原因を直して再実行する |
| `migrate` | `worktree-registry.json.lock` を取れない | 前のバージョンが割り当て表を書き換えている | `durable_locks.file_run_lock` の `StoreInUse` | `LegacyError` にし、オーナーを添える | `precondition`・終了コード 3。ロックのパス | 割り当て表は残る。再実行する |
| `migrate` | 移し元と移し先の両方があり、中身が違う | 移し替えの後に前のバージョンが旧位置へ書いた | `_decide` | どちらも変えず `LegacyError` にする | `precondition`・終了コード 3。2 つのパスと、対象ごとの合わせる手順 | 片方を丸ごと消さない。人が設計書の「中身が違うときの合わせ方」で合わせて、再実行する |
| `migrate` | コピー・`rename`・削除の `OSError` | 権限・ディスク・別のファイルシステム | 各操作 | 一時の名前のコピーがあれば消し、`LegacyError` にする | `precondition`・終了コード 3。パスと理由 | 次のプロセスが残りを片付けてやり直す |
| `migrate` | SQLite の backup API の失敗 | 移し元が DB として開けない | `_copy_sqlite` | 上と同じ | 上と同じ | 上と同じ |

### 処理の手順

`migrate` は次の順に動く。表の判定は設計書の「対象ごとの判定」の表と同じで、ここでは関数への割り当てだけを書く。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `pending` | 4 つの対象のどれも無く、`*.moving`・`*.removing` も無い。`state/` は目印だけ | 偽を返し、`migrate` は排他を取らずに空のタプルを返す |
| `_decide` | 移し元が無い | `SKIP` |
| `_decide` | 移し元がある、移し先が無い | `MOVE`（`state/` の外は移し元を `*.moving` へ `rename` → コピー → 検証 → 最終の名前へ `rename` → 移し元を `*.removing` へ `rename` → 対象が `state/` なら元の位置に目印を残す → `*.removing` を削除） |
| `_decide` | 移し元がある、移し先があり `_same` が同じ | `RESUME`（移し元を `*.removing` へ `rename` から続ける） |
| `_decide` | 移し元がある、移し先があり同じでない | `CONFLICT`（`LegacyError`） |
| `_sweep` | 排他を取れた後 | `.ndf/var/*.migrating` と `<legacy>/*.removing` を消す。`state.removing` があり目印が無ければ、消す前に目印を書く |

- 排他を取る前に見るのは `pending` だけで、何も消さない。排他を取れたら `_sweep` を行い、対象ごとに `_decide` をやり直す
- 繰り返しは 4 つの対象で終わる
- `*.moving` が残っていれば、移し元より先に同じ判定で移す
- `_same` はシンボリックリンクをたどらない。両方がリンクで `os.readlink` の値が同じなら同じとみなす。片方だけがリンクなら違うとみなす。一覧はディレクトリを指すリンクの中へ降りずに作る
- `_same` は中身を比べる。ファイルは相対パスの一覧と、ファイルごとの SHA-256（`hashlib`）を比べる。backup API で写した DB は、`sqlite3.Connection.iterdump()` の出力を移し元と移し先で比べる。コピーの検証と `_decide` の `RESUME` の判定は、同じ `_same` を使う。サイズや行数だけの比べを `_decide` 用に別に持たない
- 計算量の注意: `_same` は移し元と移し先の全ファイルと全行を 1 回ずつ読むので、時間は合計の大きさに比例する（`progress-work/` のファイル数は ai-plugins の実物で 4,507、2026-11-29。所要時間は測っていない）。走るのは移し替えのときだけで、移し終えた後のコマンドは `pending` で終わる

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Pair` | 型（`old: str`・`new: str`） | `src/ndf/core/legacy_store.py` | — |
| `TARGETS` | 定数（対象の名前の並び） | `src/ndf/core/legacy_store.py` | `("state", "worktree-registry.json", "worktree-trash", "release-record")` |
| `MIGRATING`・`MOVING`・`REMOVING` | 定数（一時・作業用・削除用の名前の接尾辞） | `src/ndf/core/legacy_store.py` | `".migrating"`・`".moving"`・`".removing"` |
| `MOVED_FORMAT` | 定数（目印の形の番号） | `src/ndf/core/legacy_store.py` | `100`。`durable.STORE_FORMAT`（2026-11-29 は 2）より大きい固定の値で、`durable` が後で番号を上げても追い越さない |
| 目印の中身 | JSON（`format`・`moved_to`） | `<legacy>/state/format.json` | `{"format": 100, "moved_to": "<.ndf/var/state の絶対パス>"}` |
| backup API で写す DB | 定数（`state/` からの相対の形） | `progress.sqlite` と、`dbos/` の直下の `*.sqlite`（下の階層は含めない）。接尾辞は `durable_sweep.DB_SUFFIX`、ディレクトリの名前は `durable` の定数を引く | — |
| 写さないファイル | 定数 | backup API で写す DB の `-wal`・`-shm`・`-journal`（`durable_sweep.SIDE_SUFFIXES`）だけである。中身は backup API が DB の本体へ入れる。`state/` の中の `*.lock` を含め、ほかのファイルは名前で除かない。ほかの 3 つの対象では何も除かない | — |
| 排他の待ちの上限 | 設定値 | 今の `durable.lock-wait`（`durable_locks.lock_wait_seconds`）を使い、新しい値を持たない | 2026-11-29 は 300 秒 |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| アップグレードの直後に `ndf` を打つ複数のプロセス（レーン・SessionStart hook・セッション） | `<legacy>/`・`.ndf/var/` | 旧 `state.lock`（`<legacy>/state.lock`）の排他を `durable_locks.exclusive_lock` で上限まで待って取り、移し替えが終わるまで持つ | 取れた後に判定し直すので、先のプロセスが移し終えていれば何もしない |
| 前のバージョンのセッション | 旧 `state/` | 前のバージョンは旧 `state.lock` を共有で持つので、持っている間は排他が取れない | 上限を超えたら止まり、何も消さない |
| 前のバージョンの `ndf worktree`・`ndf release`（旧 `state.lock` を取らない） | 旧位置の割り当て表・`worktree-trash/`・`release-record/` | 移し元を `*.moving` へ切り離してからコピーする。割り当て表は `worktree-registry.json.lock` の排他も持つ | 切り離した後の書き込みは元の名前に残り、移し先と違えば止まる |
| 移し替えの後の前のバージョン | 旧 `state/` | 目印の番号で `_refuse_newer` が止める | — |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `migrate` | 移した対象の名前と移し先のパス | 標準エラーの 1 行（`progress` の通知と同じ形）。結果 JSON には載せない | 記録の中身 |
| `migrate` | 止まった理由・2 つのパス・ロックのオーナー | 呼んだコマンドの結果 JSON の `cause`（`places` が `PlaceError` に包んで渡す） | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `migrate` | `durable_locks.exclusive_lock`（上限まで待つ排他） | `git grep -n 'def exclusive_lock'` | 使う |
| `migrate` | `durable._backup_before_migration`（DB のバックアップ） | `git grep -n 'def _backup_before_migration'` | 使えない。1 つの DB を同じディレクトリの中へバックアップする関数で、`state/` 全体のコピーと検証を持たない。backup API の呼び方だけを合わせる |
| `migrate` | `shutil.copytree`・`os.rename` | 標準ライブラリ | 使う。`copytree` は `symlinks=True` で呼ぶ（`domains/worktree/deps.py` の複製と同じ）。`copytree` の `ignore` を渡すのは `state/` だけで、上の「写さないファイル」と backup API で写す DB だけを外し、その DB は backup API で別にコピーする。`*.lock` と `progress-work/` の下のファイルは外さない。`worktree-trash/`・`release-record/` は `ignore` を渡さずに全ファイルを写す。対象がファイル 1 つのときは `shutil.copy2(..., follow_symlinks=False)` を使う。`worktree-trash` は、コピーが移し元の権限を引き継ぐので、最終の名前へ `rename` する前に `os.chmod(0o700)` する |
| `migrate` | `durable.check_file`（`quick_check`） | `git grep -n 'def check_file'` | 使う |
| `moved` | `durable._read_format`（`format.json` の番号を読む） | `git grep -n 'def _read_format'` | 使えない。番号だけを返し、`moved_to` を読まない。読み方（JSON として読めなければ無いとみなす）を合わせる |
| `relocate`・`original` | `durable._redact`（値をたどって置き換える） | `git grep -n 'def _redact'` | 使えない。秘密を伏せるための関数で、たどる型の表（`_REDACTORS`）を共有すると 2 つの目的が混ざる。たどる型の並びだけを合わせる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `migrate` | 前のバージョンの形の `state/`（実際に進めたスプリントの DB と耐久の記録）を移し、`ndf progress` が同じ状態を返す。4 つのうち 3 つだけある形で、ステートマシンを開かない処理から呼んでも移る | `-wal` が残った `progress.sqlite`。`progress.sqlite` の無い `state/`。目印だけの `state/` で何もしない。`state/` だけを移した所で止めて再実行すると残りが移る | コピーの途中・検証の前・名前の付け替えの前で止めると元が残り、最終の名前が無い。付け替えの後で止めると再実行が続ける。削除の途中で止めると再実行が削除を続け、目印もできる。両方あり中身が違うと止まる。ファイルのサイズが同じで中身が違う場合と、DB の行数が同じで行の値が違う場合も止まり、両方が残る。排他の待ちを偽物の時計で上限まで進めると止まり、一時の名前のコピーは消されずに残る。ディレクトリを指すリンク・相対のリンク・指す先の無いリンクを持つ `worktree-trash/` を移すと、どれも同じ `readlink` の値のリンクのまま移る。`worktree-trash/` の `uv.lock`・DB でない `*.sqlite`・`-wal` で終わる名前のファイルが、同じ中身で移し先に残る。`state/progress-work/` の下の `uv.lock` と、オーナーを書いた `state/dbos/run-*.lock` も、同じ中身で移し先に残る。`state/dbos/broken/` の壊れた DB と `state/backup/` の DB があっても移り、同じ中身で残る |
| `moved` | 目印があれば真 | 目印の無い `state/` で偽 | 読めない `format.json` で偽 |
| `relocate` | 文字列・入れ子の辞書・リスト・タプル・コマンドの途中のパスを置き換える | `state.lock`・`state.v10-x` を置き換えない。パスが無ければ同じオブジェクトを返す | 文字列以外の値（数・None）はそのまま |
| `original` | `relocate` した値に通すと元に戻る | 上と同じ | 上と同じ |

## 旧位置のパスを読み替える所

満たす決定: 決定 5、受け入れ条件 #4244-4

この詳細設計では、設計書の「記録が持つ旧位置の絶対パス」の表の「通す所」（読み替えをかける所）を、次の関数に割り当てる。読み替えの組（`Pair`）は、呼び出し元の作業ディレクトリから `places.read_pair` で求め、引数で渡す（`session` だけは保存先の根から `legacy_pair` で得る）。状態の保存先からは求めない。組が `None` のとき（git の外で打った・目印が無い）は、読み替えずに値をそのまま返し、コマンドは止めない。どの関数も、旧位置のパスを持たない値では何も変えない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_serializer_class` の `deserialize` | `src/ndf/core/durable.py` | 変更 | `deserialize(self, text: str) -> Any` | 親の読み出しの後に `relocate` を通す。組は `session` が設定した値を使う |
| `session` | `src/ndf/core/durable.py` | 変更 | `session(root: Path, run_key: str, database_url: str \| None = None) -> Iterator[SweepResult]`（変えない） | 入るときに `places.legacy_pair(root)` を読み替えの組として設定し、抜けるときに消す |
| `store_root` | `src/ndf/core/durable.py` | 削除 | — | 呼び出し元は `places.prepare("ndf-state", cwd)` を呼ぶ |
| `read_marker` | `src/ndf/core/plan/runner.py` | 変更 | `read_marker(state_dir: Path, run: str, pair: Optional[Pair]) -> Optional[dict[str, Any]]` | 読んだ承認の回答待ちのファイルの値に、`pair` があれば `relocate` を通して返す |
| `stored_result` | `src/ndf/core/plan/runner.py` | 変更 | `stored_result(state_dir: Path, run: str, pair: Optional[Pair]) -> Optional[dict[str, Any]]` | 読んだ結果に、`pair` があれば `relocate` を通して返す |
| `_spec` | `src/ndf/core/plan/runner.py` | 変更 | `_spec(inv: Invocation) -> dict[str, Any]`（変えない） | `inv.pair` があれば、`inv.plan.raw` と `inv.values` に `relocate` を通してから入力を組む |
| `_paths_of` | `src/ndf/core/plan/runner.py` | 新設 | `_paths_of(record: Optional[dict[str, Any]], moved: bool) -> str` | 設計書の `run.json` の表に従い、`legacy`（要約とオーナーの名前を旧位置の形で求める実行）か `current`（新しい位置のまま求める実行）を返す |
| `prepare` | `src/ndf/core/plan/runner.py` | 変更 | シグネチャは変えない | `_paths_of` が `legacy` なら、プランの中身（`plan.raw`）・`--set` の値（`sets`）・オーナーの名前の入力（`owner_of` の状態の保存先）に `original` を通してから、要約とオーナーの名前を求める |
| `_record_run` | `src/ndf/core/plan/runner.py` | 変更 | `_record_run(inv: Invocation, end_head: Optional[str] = None) -> None`（変えない） | `run.json` に `paths`（`inv.paths`）を書く |
| `Invocation` | `src/ndf/core/plan/runner.py` | 変更 | 欄 `paths: str = "current"` と `pair: Optional[Pair] = None` を足す | `prepare` が決めた値を渡す。`paths` は `_record_run` が使う。`pair` は `prepare` が呼び出し元の作業ディレクトリから `read_pair` で求め、`_spec` と、`runner` の中の `read_marker`・`stored_result`・`hand_plan_values` の呼び出しが使う |
| `hand_plan_values` | `src/ndf/contracts/worker_kinds.py` | 変更 | `hand_plan_values(state_dir: Path, raw: Mapping[str, Any], pair: Optional[Pair]) -> bool` | `pair` があれば、書く前に値へ `relocate` を通す |
| `read_values` | `src/ndf/contracts/worker_kinds.py` | 変更 | `read_values(state_dir: Path, pair: Optional[Pair]) -> Optional[dict[str, Any]]` | 読んだ値に、`pair` があれば `relocate` を通して返す |
| `main` | `src/ndf/core/plan/cli.py` | 変更 | `main(argv: list[str]) -> int`（変えない） | `read_pair(Path.cwd())` の組があれば、プランのパスと `--state-dir` に `relocate` を通してから読む。同じ組を `_watched` の `stored_result`・`read_marker` へ渡す |
| `RepoSources.plan_record` | `src/ndf/core/refs/__init__.py` | 変更 | シグネチャは変えない | `RepoSources` の欄に、作る側が呼び出し元の作業ディレクトリから求めた組を持ち、`stored_result` へ渡す |
| `previous` | `src/ndf/progress/plan_runs.py` | 変更 | `previous(work_dir: Path, pair: Optional[Pair])` | 組を `stored_result` へ渡す。呼び出し元（`progress/invoke.py`・`progress/units_flow.py`）が作業ディレクトリから `read_pair` で求める |
| `_prepared` | `src/ndf/progress/invoke.py` | 変更 | シグネチャは変えない | `read_values` へ `read_pair(cwd)` の組を渡す |
| `_work_handoff` | `src/ndf/progress/gate/entry.py` | 変更 | シグネチャは変えない | `ndf answer work` が `values.json` を読む所である。`read_values` を通らず `values_in` を直接呼ぶので、読んだ値にここで `relocate` を通す。通すのは、足りない入力の確かめ・作業場所の決定・起動指示の組み立てより前である。組は `read_pair` で求め、渡す作業ディレクトリは `--cwd` があればその値、無ければコマンドを打ったディレクトリである |

- `prepare`（`runner`）
  - 事後条件: 移し替えの目印のあるリポジトリで `run.json` の `paths` が無いか `legacy` なら、要約とオーナーの名前は移し替えの前と同じ値である。目印の無いリポジトリでは `original` を通さない
  - 副作用: 無い（`run.json` を書くのは `_record_run`）
  - 要約の求め方: `run_digest` の第 1 引数は、`Plan.digest()` が `plan.raw` から作ったハッシュの文字列である。この文字列に `original` を通してもパスは戻らないので、ハッシュを取る前の値に通す。`legacy` なら `run_digest(dataclasses.replace(plan, raw=original(plan.raw, pair)).digest(), original(sets, pair))` とする。`Plan.digest` と `run_digest` のシグネチャは変えない
  - 順序: 今の `prepare` は状態の保存先を決める前に要約を求めている。要約の計算を、状態の保存先を決めて `run.json` を読み、`_paths_of` を呼んだ後へ移す
  - `original` を通すのは要約とオーナーの名前の入力だけである。実行に渡すプラン・差し込みの値・打ち直しの引数は、新しい位置のままにする

事象（イベントの記録。`progress/store.py` が読む行）の値からパスを取り出して開く処理は、設計書の「未確認のまま残ること」の 3 のとおり実装で `git grep` で数え、見つけた所で `relocate` を通す。数えるときは、事象の値の読み出し（`progress/store.py` の行の読み出し）から呼ばれる関数のうち、値を `Path` に渡す所を探す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `session` | 組を求められない | `places.legacy_pair` の `PlaceError` | `session` の先頭 | 呼び出し元へ返す | そのコマンドの `precondition`・終了コード 3 | 再実行できる |
| `read_pair` | 組を求められない | git の外で打った（`ndf plan wait`・`next` は git の外でも打てる） | `legacy_pair` の `PlaceError` | `None` を返し、読み替えない | 無し（コマンドは今と同じく進む） | — |
| `deserialize` | 組が設定されていない | `session` の外で記録を読んだ | `deserialize` | 読み替えずに返す（記録の値は旧位置のまま） | 無し | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_paths_of` | `assemble_decide._same_plan`（`run.json` の欄を比べる） | `git grep -n 'def _same_plan'` | 使えない。同じプランかを比べる関数で、`paths` の欄を持たない。`run.json` を読んだ値（`record`）を同じく受け取る |

異常系の表の `deserialize` の行で読み替えずに返すのは、`session` の外で記録を読む処理（`durable.pending` など）が、パスを使わずに件数と状態だけを読むためである。パスを使う処理はすべて `session` の中で動く。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `deserialize` | 旧位置のパスを入力に持つ実行を回復すると、新しい位置のパスで続く | パスの無い入力は変わらない | — |
| `read_marker`・`stored_result` | 返る承認資料のパスが新しい位置にあり、そのファイルがある | git の外にある `--state-dir` を指しても、呼び出し元がリポジトリの中なら読み替わる。git の外で打つと、読み替えずに返り、止まらない | — |
| `_work_handoff` | 移し替えの前に書いた `values.json` から `ndf answer work` が組む起動指示と作業場所が、新しい位置を指す | 目印の無いリポジトリでは値が変わらない | — |
| `_paths_of` | 表の 4 行のとおりの値を返す | 目印の無いリポジトリで `current` | — |
| `prepare`（`runner`） | 移し替えの前から使っている状態の保存先（`--state-dir`）で、要約とオーナーの名前が変わらない。移し替えの後に、プランの中身と `--set` の値を新しい位置のパスで組み直しても、旧位置のパスで求めた要約と同じになる。移し替えの後に使い始めた状態の保存先で `original` を通さない | 次の回でも `paths` が `legacy` のまま | — |

## 呼び出し元の置き換え

満たす決定: 決定 1・2・3、受け入れ条件 #4243-9・10、#4244-1・2・3・7・8、#3500-7・8

この詳細設計では、保存先を自分で求めていた呼び出し元を、次の表のとおり `places` の呼び出しに置き換える。表の「これまで」は 2026-11-29 のコードで確かめた形で、「この設計では」が置き換えた後の形である。シグネチャ・責務・失敗の扱いを変える関数だけを、表の後に「関数の仕様」として書く。

| ファイル | これまで | この設計では |
| --- | --- | --- |
| `progress/command.py` の `store_root_of` | `durable.store_root(name, cwd)`（`.git/ndf/state`） | `places.prepare("ndf-state", cwd)` |
| `core/plan/cli.py`・`domains/loop/store.py` | `durable.store_root(name, cwd)` | `places.prepare("ndf-state", cwd)` |
| `core/plan/runner.py` の `prepare` の `work_base` | `root.parent / WORK_DIR`（`.git/ndf/work`） | `places.prepare("cross-work", cwd)`。`WORK_DIR` を消す |
| `progress/plan/run.py` の計画の記録（`record_dir`） | `settings_roots.ndf_settings_path(cwd, <行 ndf-parallel の path>)`（今の worktree の根） | `places.prepare("ndf-parallel", cwd)` に、`ndf-files` の行 `parallel` の `path` の `<id>` を計画の名前にしたものを足す。`settings_roots` は設定のファイルを読む根として残し、変えない |
| `domains/worktree/allocations.py` | `git.common_dir() / name / ALLOCATIONS_FILE` | `places.prepare_file("worktree-registry", cwd)`。`ALLOCATIONS_FILE` を消す |
| `domains/worktree/trash.py` | `git.common_dir() / name / TRASH_DIR` | `places.prepare("worktree-trash", cwd)` |
| `domains/worktree/mainlock.py` | `git.common_dir() / LOCK_NAME` | `places.prepare("ndf-locks", cwd) / "main.lock"` |
| `domains/project/strategy_write.py` | `lock_at(Git(root).common_dir())` | `places.prepare("ndf-locks", root) / "branch-strategy.lock"` |
| `domains/loop/acceptance.py` | `git.Git(cwd).common_dir() / name / f"acceptance-{n}.lock"` | `places.prepare("ndf-locks", cwd) / f"acceptance-{n}.lock"` |
| `domains/release/record_share.py` の `share_dir` | `common / name / _SHARE_DIR` | `places.prepare("release-record", cwd)`。引数の `_CommonDir` を作業ディレクトリへ変える |
| `domains/worktree/deps.py` の `mark_file` | `rev-parse --absolute-git-dir` / `ndf-deps` | `places.prepare("ndf-tmp", worktree.cwd) / "ndf-deps"` |
| `domains/crossrefactor/workspace.py` の `_dir_of` | `location.default_base(common.parent)`（`.worktrees/.ndf`） | `places.prepare("cross-work", cwd)`。`NDF_WORKTREE_BASE` に値があれば、これまでどおりその下の `repo-<リポジトリのキー>` を返す（「関数の仕様」の `_dir_of`） |
| `core/route/__init__.py` の `derived_locally` | `Path(repo) / WORKTREES / branch`（`repo` は今の worktree の最上位） | `places.resolve("worktrees", Path(repo)) / branch`。定数 `WORKTREES` を消す。`PlaceError` は `RouteError` に包む。同じファイルの `default_base` はマージ先のブランチ名を返す関数で、変えない |
| `core/converge/location.py` | `main_dir`・`main_worktree`・`default_base`・`BASE_ENV` | 4 つを消す。`work_root(g, tool_dir)` は `places.prepare("cross-work", g.cwd) / tool_dir` を返す |
| `domains/crossreview/cli.py` | `location.main_worktree(git.Git(...))` | `places.main_dir(...)`。`git.GitError` を受けていた所で `places.PlaceError` を受ける |
| `progress/redo.py` の `_main_worktree` | `Git(cwd).worktrees()[0].path` | 関数を消し、`places.main_dir(cwd)` を呼ぶ |
| `adapters/git.py` の `Git.remote()` | `git worktree list` の先頭の `.ndf/worktree.json` から `remote` を読む | `main_worktree_of(self.cwd)` の設定から読む（「保存先を求める・用意する」） |
| `domains/records/mvv.py` の `repo_key` | `git worktree list` の先頭のパス | `str(places.main_dir(root))`。`PlaceError` は今と同じく `MvvError` に包む。`--separate-git-dir` のリポジトリとサブモジュールだけ値が変わる（設計書の決定 5）。`domains/crossreview/drive.py` が渡す `cfg.main`（`places.main_dir`）と同じ値になる |
| `domains/hooks/strict.py` の `_remote_slug`・`domains/hooks/guards/reading_check.py` の `_tracked` | 共通ディレクトリの親（`git_dir.parent`）の設定から `remote` を読む | `strict.main_dir_of(root)` の設定から読む。`None` なら、`_remote_slug` は `None`、`_tracked` は空を返す |
| `domains/hooks/guards/context_limit.py` の `_main_of`・`_gitdir` | hook の中の求め方 | `strict.main_dir_of` へ移す（`_main_of` を消す） |
| `core/plan/queue_run.py` の `stable_dir` | 共通ディレクトリの親 | `places.main_dir(cwd)` |
| `domains/backlog/state.py` の `main_dir` | `git worktree list` の先頭と表のパス | 関数を消し、`places.prepare("backlog-state", cwd)` を呼ぶ |
| `domains/backlog/depth.py` の `ndf_settings_path` | 今の worktree の最上位に表のパスを足す（追跡する設定 `.ndf/backlog.json`） | `places.file_path("backlog", cwd)` を返す。`PlaceError` は今と同じく `DepthError` に包む |
| `domains/project/check.py` の `repo_dirs` | `common.parent` をメインディレクトリにする | `RepoDirs(top, places.main_dir(root), places.common_dir(root))` |
| `domains/records/mvv_gate.py` の `_common_dir` | `rev-parse --git-common-dir` | 関数を消し、`places.common_dir(where)` を呼ぶ |
| `domains/worktree/repo.py` の `worktrees_dir`・`worktree_path` | `main_dir / 表のパス` | 引数を作業ディレクトリに変え、`places.prepare("worktrees", cwd)` を返す |
| `domains/worktree/ndf_settings.py` の `_file` | `main_dir / 表のパス / ファイルのパス` | 関数を消す。`shared_file` は `places.settings_path("worktree", cwd)` を、`local_file` は `places.file_path("worktree-local", cwd)` を返す（「設定の読み」） |
| `domains/release/ndf_settings.py` の `path_of` | `root / 表のパス / ファイルのパス`（`root` はコマンドの `--root` か、出すリビジョンを取り出した作業場所） | `places.file_path("release", root)` を返す。読む位置は変わらない |
| `domains/settings/renames.py` の `relpath` | 表 `locations` の `path` を読む | `places.file_relpath(file)` を返す |
| `domains/relay/context_records.py` の `HANDOFF_PATH` | `facts.value("locations", "ndf-handoff", "path")` | `places.relpath("ndf-handoff")` |
| `core/converge/participants.py`・`domains/crossrefactor/allocation.py`・`domains/crossreview/settings.py`・`domains/records/usage.py`・`domains/relay/{accounts,hub,registry}.py`・`domains/worktree/merged.py`・`progress/gate/records.py` | 起点（引数の `state_dir`・受け取った根・環境変数の値・`claude_config_root`）に表の `path` を自分で足す | 起点はこれまでどおり呼び出し元が持ち、足す相対パスを `places.relpath(<行>)` か `places.file_relpath(<行>)` から得る。`places.resolve`・`places.file_path` にしない。引数の `state_dir` が無視され、git の外やシンボリックリンクの根・相対の環境変数の値を受けたときの結果が変わるためである |
| `domains/relay/cli.py` | 状態の保存先に表の `path` を自分で足す | `places.resolve(<行>, cwd, env)`。起点が `state` の行は git を打たない |
| `adapters/launch_settings.py`・`adapters/model_choice.py`・`contracts/named_cap.py`・`domains/hooks/guards/reading_check.py` | 起点（`state_dir`・`root`）に表の `path` を自分で足す | 起点はこれまでどおり呼び出し元が持ち、足す相対パスを `place_paths.rel(<行>)` か `place_paths.file_rel(<行>)` から得る。`places` は使えない。層の順（contracts → adapters → core）で下の層から `core` を読めず、hook のエントリポイントは `jsonschema` と `ndf.contracts` を読めない（`contracts/hooks/imports.json`）ためである。`reading_check.py` が読む列 `env` はこれまでのまま |
| `progress/redo.py` の `_plan_workspace`・`progress/gate/checks.py` の `mvv_decls`・`progress/units_invoke.py` の `_plans_at` | 表 `locations` の `path` を `facts.value` で読む（メインディレクトリに足す・相対パスの文字列を作る・git へ渡すパスにする） | `places.relpath(<行>)` か `places.file_relpath(<行>)` |
| `domains/worktree/setup.py` の `init` | `.ndf/.gitignore` が無いときだけ、`worktree.local.json` の行を書く | 設定を作ったときも既にあったときも `places.prepare_file("worktree-local", main_dir)` を呼ぶ。`PlaceError` はこれまでどおり警告にする |
| `domains/worktree/create.py` の `create` | `.ndf/.gitignore` を扱わない | worktree の設定があるときは `places.prepare_file("worktree-local", g.cwd)` を呼ぶ。`PlaceError` は `Created.warnings` に載せ、作成は止めない |
| `progress/plan/external.py` | 表の列 `env` だけを読む | 変えない（検査 `places` は列 `root`・`path` だけを見る） |

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_dir_of` | `src/ndf/domains/crossrefactor/workspace.py` | 変更 | `_dir_of(repo: git.Git) -> Path`（これまでは `_dir_of(common: Path)`） | このリポジトリの作業場所の親ディレクトリを返す。`places.prepare("cross-work", repo.cwd)` を土台にし、`NDF_WORKTREE_BASE` に値があれば `<土台>/repo-<repo_key(repo.common_dir())>` を返す |
| `root_of` | `src/ndf/domains/crossrefactor/workspace.py` | 変更 | `root_of(repo: git.Git, pr: int) -> Path`（変えない） | PR の作業場所の根を返す。前のバージョンの位置を使い続ける条件は下の箇条 |
| `repo_id` | `src/ndf/progress/command.py` | 変更 | `repo_id(cwd: Path) -> str`（これまでは `repo_id(cwd: Path, root: Path) -> str`） | リモートの URL（userinfo を外す）を返し、リモートが無ければ `str(places.common_dir(cwd).parent)` を返す |
| `locate` | `src/ndf/domains/worktree/repo.py` | 変更 | `locate(git: Git) -> Location`（変えない） | `Location(places.main_dir(git.cwd), 今の最上位)` を返す。`PlaceError` は `GitError` に包んで上げ、呼び出し元の扱いを変えない |
| `worktrees_dir` | `src/ndf/domains/worktree/repo.py` | 変更 | `worktrees_dir(cwd: Path) -> Path`（これまでは `main_dir` を受けた） | `places.prepare("worktrees", cwd)` を返す |
| `share_dir` | `src/ndf/domains/release/record_share.py` | 変更 | `share_dir(cwd: Path) -> Path`（これまでは `_CommonDir` を受けた） | `places.prepare("release-record", cwd)` を返す |
| `work_root` | `src/ndf/core/converge/location.py` | 変更 | `work_root(g: git.Git, tool_dir: str) -> Path`（変えない） | `places.prepare("cross-work", g.cwd) / tool_dir` を返す |
| `_check_location` | `src/ndf/domains/worktree/create.py` | 変更 | `_check_location(target: Path) -> None`（これまでは `git`・`main_dir` も受けた） | 保存先が既にあれば `refused` で止める。根の `.gitignore` の登録は確かめない |
| `main_dir_of` | `src/ndf/domains/hooks/strict.py` | 新設（`context_limit._main_of` を移す） | `main_dir_of(root: Path) -> Optional[Path]` | git を起動せず、ファイルを読んで主 worktree の最上位を求める。`_main_of` の判定に、共通ディレクトリの `config` の `core.worktree` を読む 1 手順を足す（サブモジュールの linked worktree のため）。求められなければ `None` |

`_dir_of` と `root_of` は、次のように振る舞う。

- 環境変数の名前は、表 `locations` の行 `cross-work` の列 `env` から引く（`_shared_base`）。`location.BASE_ENV` は消す
- `NDF_WORKTREE_BASE` に値があるときは、これまでの扱い（#4566）を保つ。置き場は `<保存先>/repo-<キー>/rf<PR>` である（`<保存先>` は `NDF_WORKTREE_BASE` の値）。新しい場所が無く、`<保存先>/rf<PR>/` のオーナーが自分と確かめられれば、その場所を使い続ける
- 値が無いときは、新しい場所 `.ndf/var/work/rf<PR>` が無く、前の位置の `rf<PR>/` が途中の状態なら、前の位置を返す。移さない。push していないコミット（`work/`）と worktree の登録を、そのまま使い続けるためである
  - 前の位置は `<共通ディレクトリの親>/.worktrees/.ndf/rf<PR>` である（これまでの `default_base` と同じ求め方）
  - 途中の状態とは、`state.json` が読め、`LOG_ONLY_KEYS` のほかのキーを持つことである。片付けの済んだ場所とログだけの場所は使わない
  - 排他のロックと掃除は、返した根の親ディレクトリを使う。これはいまの `hold_pr(root.parent, pr)` のままである

`repo_id` の呼び出し元は次の 6 ファイルで、どれも 2 つ目の引数を外す。

- `domains/worktree/cli.py`
- `progress/command.py`
- `progress/lane/machine.py`
- `progress/plan/cli.py`
- `progress/stage_inputs.py`
- `progress/units_cli.py`

`worktrees_dir`・`worktree_path` と `share_dir` の呼び出し元は、実装で `git grep -n` で数えて直す。

`evacuate`（`src/ndf/domains/worktree/trash.py`、変更、シグネチャは変えない）は、追跡していないファイルを数える前に、NDF 自身の使い捨てを消す。退避先の親は `places.prepare("worktree-trash", ...)`（権限 `0700`）で得る。移すファイルは、今と同じく `shutil.move` で移し、権限を変えない。

- 消すのは `.ndf/tmp/ndf-deps` と、中身が `places` の `IGNORE_ALL` と同じ `.ndf/tmp/.gitignore` の 2 つである
- その結果 `.ndf/tmp/` が空になれば、ディレクトリも消す（`git ls-files --others --directory` は空のディレクトリも数える）
- `.ndf/tmp/` のパスは `places.relpath("ndf-tmp")` で得る

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `repo_id` | 共通ディレクトリを求められない | git の外 | `places.common_dir` | `PlaceError` を呼び出し元へ返す | 呼び出し元のコマンドの `precondition`・終了コード 3 | 再実行できる |
| `locate` | メインディレクトリを求められない | 主 worktree が無い | `places.main_dir` | `GitError` に包んで返す | これまでの `GitError` の扱いのまま | 再実行できる |
| `_check_location` | 保存先が既にある | 同じブランチの worktree が既にある | `target.exists()` | 止める | `refused`（これまでのまま） | 後始末は無い |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_dir_of`・`root_of` | 値が無いと `.ndf/var/work/rf<PR>`。前の位置に途中の状態のある `rf<PR>` があれば、前の位置を返す | `NDF_WORKTREE_BASE` があると `<保存先>/repo-<キー>/rf<PR>` で、2 つのリポジトリの同じ番号の PR が別の場所になる。直下の前のバージョンの `rf<PR>` はオーナーが自分のときだけ使う。新しい場所があれば前の位置を使わない。ログだけの状態の前の位置は使わない | — |
| `repo_id` | リモートのあるリポジトリで URL を返す | リモートが無く `--separate-git-dir` で作ったリポジトリで、移し替えの前後の値が同じ | git の外で `PlaceError` |
| 計画の記録 | linked worktree から計画を切り離して起動する処理で、子に渡す出力の先がメインディレクトリの `.ndf/parallel/<計画>/run.log` になる（テストでは子を実際には起動しない） | — | — |
| `evacuate` | `.ndf/tmp/` に目印と NDF の `.gitignore` だけがある worktree では、退避先ができない | `.ndf/tmp/` のほかのファイルは退避する | 中身が `*` の 1 行でない `.gitignore` は退避する |
| `derived_locally` | linked worktree を `repo` にすると、`worktree` がメインディレクトリの `.worktrees/<ブランチ>` になる | `base` はこれまでどおりブランチ名 | git の外の `repo` で `RouteError` |
| `_check_location` | 根の `.gitignore` に `.worktrees/` が無くても `ndf worktree create` が終了コード 0 で終わり、根の `.gitignore` が変わらない | — | 保存先が既にあれば `refused` |
| `.git/` の下 | 新しい一時のリポジトリでスプリントを始め、工程を 1 つ進め、worktree を作り、cross-review と cross-refactoring の作業場所を用意した後、`.git/` の下に NDF のファイルが無い | worker の結果ファイルの保存先に `.git` の要素が無い | — |

## 設定の読み（`main_keys`）

満たす決定: 決定 7、受け入れ条件 #4244-9

これまで、`worktree/ndf_settings.py` は、`.ndf/worktree.json` と個人設定 `.ndf/worktree.local.json` をメインディレクトリから読んでいた。位置は、引数の `main_dir` に表のパスを足して自分で作っていた。一覧（`ndf-files.json`）は 2 つとも今の worktree のファイルとしていて、コードと食い違っていた。

この詳細設計では、読む位置を変えない。一覧をコードに合わせ、コードは読む位置を一覧から得る。

| ファイル | 一覧の宣言（この設計の後） | 読む位置を返す関数 | 読む位置 |
| --- | --- | --- | --- |
| `.ndf/worktree.json` | 行 `worktree` の `main_keys` が `keys` の全部 | `places.settings_path("worktree", cwd)` | メインディレクトリ（これまでのまま） |
| `.ndf/worktree.local.json` | 行 `worktree-local` の `location` が `ndf-main` | `places.file_path("worktree-local", cwd)` | メインディレクトリ（これまでのまま） |
| `.ndf/release.json` | 行 `release` は `main_keys` を持たない（変えない） | `places.file_path("release", root)` | `root` の作業場所（これまでのまま） |

`deps`・`testenv` などのキーをブランチの worktree の値から読む変更は、この設計に入れない（設計書の決定 7 の「採らなかった案」）。そのため、`testenv`・`localenv`・`deps` の処理と、テスト環境の公開・破棄・回収の処理は変えない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `settings_path` | `src/ndf/core/places.py` | 新設 | 「保存先を求める・用意する」の表にある | 行の `main_keys` が `keys` をすべて含めばメインディレクトリのファイル、そうでなければ今の worktree のファイルを返す |
| `shared_file` | `src/ndf/domains/worktree/ndf_settings.py` | 変更 | `shared_file(main_dir: Path) -> Path`（変えない） | `places.settings_path("worktree", main_dir)` を返す |
| `local_file` | `src/ndf/domains/worktree/ndf_settings.py` | 変更 | `local_file(main_dir: Path) -> Path`（変えない） | `places.file_path("worktree-local", main_dir)` を返す |
| `_file` | `src/ndf/domains/worktree/ndf_settings.py` | 削除 | — | 表のパスを自分で起点に足す処理である。検査 `places` が違反にする形（表の列 `root`・`path` を読む。下の「検査 `places`」の 1 つ目の形）に当たるので消す |
| `load` | `src/ndf/domains/worktree/ndf_settings.py` | 変えない | `load(main_dir: Path) -> Optional[NdfSettings]` | `shared_file` のファイルを読み、個人設定を重ねる。ファイルが無ければ `None`。呼び出し元も変えない |
| `path_of` | `src/ndf/domains/release/ndf_settings.py` | 変更 | `path_of(root: Path) -> Path`（変えない） | `places.file_path("release", root)` を返す |
| `_main_dir` | `src/ndf/domains/release/cli.py` | 変更 | `_main_dir(args: argparse.Namespace) -> Path`（変えない） | `places.main_dir(Path(args.root))` を返す。git の外なら `--root` を返す（これまでのまま）。ブランチ戦略とリモートの名前を読む位置で、`release.json` を読む位置ではない |
| `_root_common_dir`・`_cached_common_dir` | `src/ndf/domains/release/cli.py` | 削除 | — | `places` がプロセスの中で覚えるので、`args` に置いて使い回す処理が要らない |

- `settings_path`
  - 事前条件: `row` が表 `ndf-files` の設定の行の id である
  - 事後条件: 行の `main_keys` が `keys` をすべて含むとき、返すパスは `main_dir(cwd)` に `file_relpath(row)` を足したものである。そうでないとき、`file_path(row, cwd)` と同じである。`main_keys` が `keys` の一部だけの行（`project` の `branch_strategy`）では、今の worktree のファイルを返す。キーごとの読み分けは、その設定を読む今のコードが持ち、この設計では変えない
  - 副作用: `file_path`・`main_dir` と同じ（git の起動）
- `shared_file`・`local_file` に渡す `main_dir` は、呼び出し元がこれまでどおり求めたメインディレクトリである。メインディレクトリから `places.main_dir` を求めても同じ値が返るので、どちらの関数も同じファイルを返す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `shared_file`・`local_file`・`path_of` | メインディレクトリか最上位を求められない | git の外・`core.worktree` の無い `--separate-git-dir` の linked worktree | `places` | `PlaceError` を、それぞれのモジュールの今の例外（`NdfSettingsError`）に包む | これまでの停止の形。終了コード 3 | 原因を直して再実行する |

設定のファイルが無い・読めない・`version` が違うときの扱いは、これまでのまま変えない。

### 既存の部品の再利用

`settings_path` の行は「保存先を求める・用意する」の表にある。この節で新設する関数は無い。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `load` | メインディレクトリと linked worktree で `.ndf/worktree.json` の値が違うとき、linked worktree のコマンドから読むと、6 つのキーのどれもメインディレクトリの値になる。linked worktree で `deps` のコマンドを変えて依存の用意を打つと、コマンドを起動する関数（偽物）にメインディレクトリのコマンドが渡る | メインディレクトリにファイルが無く、linked worktree にだけあるとき、`None` を返す。個人設定はメインディレクトリのファイルだけが重なる | メインディレクトリのファイルの `version` が違うと `NdfSettingsError`（これまでのまま） |
| `path_of` | linked worktree を `root` にすると、その worktree の `.ndf/release.json` を返す | メインディレクトリと値が違っても、`root` の値を読む | — |
| `_main_dir` | linked worktree を `--root` にすると、メインディレクトリを返す | git の外では `--root` を返す | — |

## cross-refactoring の起動前の作り直し

満たす決定: 決定 6、受け入れ条件 #4244-11・12・13・14、#3500-5・6、I7

この詳細設計では、設計書の「`.cross_refactoring/` の作り直し」の 4 行の判定を 1 つの関数にし、担当の起動の直前と、起点のコミットを取る 4 つの所の前に呼ぶ。引数 `coding` は、表 `loop-phases` の `coding` の値である。真はコードを書く工程、偽は読み取りの工程を指す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `reset_results` | `src/ndf/domains/crossrefactor/workspace.py` | 新設 | `reset_results(g: git.Git, coding: bool) -> bool` | 作業ディレクトリ `g` の `.cross_refactoring/` を判定の表のとおり作り直し、削除だけのコミットを足したら真を返す |
| `_exclude_results` | `src/ndf/domains/crossrefactor/workspace.py` | 削除 | — | `info/exclude` へは書かない |
| `prepare` | `src/ndf/domains/crossrefactor/workspace.py` | 変更 | `prepare(repo: git.Git, pr: int, head: str, runtimes: Sequence[str]) -> Workspace`（変えない） | `_exclude_results` を呼ばない。保存先は `places.prepare("cross-work", repo.cwd)` から作る |
| `run` | `src/ndf/domains/crossrefactor/launch.py` | 変更 | シグネチャは変えない | 担当を起動する直前に、工程の `coding` の値で `reset_results` を呼ぶ |
| 項目の実装の起点を取る所（`drive.py` の `item["start"] = ...` の直前） | `src/ndf/domains/crossrefactor/drive.py` | 変更 | — | `reset_results(run.work, coding=True)` を呼んでから HEAD を取る |
| `_flaky_fix` | `src/ndf/domains/crossrefactor/drive.py` | 変更 | `_flaky_fix(run: _Run) -> None`（変えない） | 起点を取る直前に `reset_results(run.work, coding=True)` を呼ぶ |
| 最後の修正の繰り返しの 1 回（`final_gate.py` の `before = g.rev_parse("HEAD")` の直前） | `src/ndf/domains/crossrefactor/final_gate.py` | 変更 | — | `reset_results(g, coding=True)` を呼んでから HEAD を取る |
| `run_local_gate` | `src/ndf/domains/crossrefactor/local_gate.py` | 変更 | シグネチャは変えない | 周ごとに、`head == tip`（送るコミットが無い）の判定の後・`_refuse_protected_change` の前で `reset_results(gate.g, coding=True)` を呼ぶ。真なら `head` を `rev_parse("HEAD")` で取り直す。以後のテスト・push・`state["fixing"]["before"]`・`final_gate.check_fix` はこの `head` を使う |
| `IGNORE_ENTRY` | `src/ndf/domains/crossrefactor/launch_decide.py` | 変更 | — | 差分から外すための値として残し、`info/exclude` の行としては使わない |

- `run_local_gate`
  - 事後条件: 直しの起点 `before` は削除のコミットより後の HEAD である。送るコミットが無い周では、削除のコミットを足さない
  - 再開: `_check_pending_fix` は変えない。`run_local_gate` の先頭で、`reset_results` より先に、記録した `before` で範囲を検査する。`before` は削除のコミットを含む HEAD なので、削除は `before` からの差分に入らない。削除のコミットの後・`state["fixing"]` の記録の前に中断した場合は、保留中の直しが無く、次の周の `reset_results` は何も足さない
- `reset_results`
  - 事前条件: `g.cwd` は担当が動く作業ディレクトリ（`work/` か `read/<相手役>/`）の最上位である
  - 事後条件: `git ls-files .cross_refactoring` が空で、`.cross_refactoring/` には `*` だけの `.gitignore` がある。ほかのファイル・ステージ済みの変更・コミットしていない編集は変わらない。`coding` が偽なら HEAD は動かない
  - 副作用: `git ls-tree`・`git ls-files`・`git rm -r --cached`・`git commit -- .cross_refactoring` の起動。フォルダの削除と `.gitignore` の書き込み（`places.prepare("cross-refactoring", g.cwd)`）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `reset_results` | 削除のコミットが失敗する | フックの拒否・作業ディレクトリの異常 | `git commit` の終了コード | `GitError` を呼び出し元へ返す。担当を起動しない（I7） | cross-refactoring の停止の形（`precondition`）・終了コード 3 | フォルダは消えたままで、インデックスには削除が残る。次の起動の `reset_results` が同じ判定からやり直す |
| `reset_results` | インデックスから外せない | `git rm` の失敗 | `git rm` の終了コード | 上と同じ | 上と同じ | 上と同じ |
| `reset_results` | フォルダか `.gitignore` を作れない | 権限 | `places.prepare` の `PlaceError` | 呼び出し元へ返す。担当を起動しない | 上と同じ | 再実行できる |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `reset_results` | HEAD にもインデックスにも無い | フォルダを消し、`prepare` する。偽 |
| `reset_results` | HEAD にある、`coding` が真 | フォルダを消し、`git commit -m <削除の件名> -- .cross_refactoring` を打ち、`prepare` する。真 |
| `reset_results` | HEAD に無くインデックスにだけある、`coding` が真 | `git rm -r --cached -- .cross_refactoring` を打ち、フォルダを消し、`prepare` する。偽 |
| `reset_results` | HEAD かインデックスにある、`coding` が偽 | `git rm -r --cached --ignore-unmatch -- .cross_refactoring` を打ち、フォルダを消し、`prepare` する。偽 |

- 「HEAD にある」は `git ls-tree HEAD -- .cross_refactoring` の出力が空でないこと、「インデックスにある」は `git ls-files .cross_refactoring` の出力が空でないことで判定する
- 削除のコミットの件名は、NDF が足したと分かる固定の文（`launch_decide` の定数）にし、GitHub の closing keywords を含めない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `RESULT_DIR` | 定数 | `src/ndf/domains/crossrefactor/launch_decide.py`（これまでのまま）。表 `locations` の行 `cross-refactoring` の `path` と同じ値なので、`places.relpath("cross-refactoring")` から作る | `.cross_refactoring` |
| `RESET_SUBJECT` | 定数（削除のコミットの件名） | `src/ndf/domains/crossrefactor/launch_decide.py` | `Refactor: 作業ファイル（.cross_refactoring/）を追跡から外す` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `reset_results` | `workspace._exclude_results` | `git grep -n '_exclude_results'` | 使えない。`info/exclude` へ書くだけで、追跡済みのファイルを外さない。消す |
| `reset_results` | `places.prepare` | 本文書の「保存先を求める・用意する」 | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `reset_results` | 未追跡の作業ファイルがある作業場所で、起動の時点で `git ls-files .cross_refactoring` が空 | HEAD にあった作業場所で HEAD が削除だけのコミット 1 つ進み、ステージ済みの変更がインデックスに残る。インデックスにだけある作業場所で HEAD が動かない。読み取りの工程で HEAD が動かない | コミットの失敗で担当を起動しない |
| 起点を取る所 | 項目の起点が削除のコミットになる。2 つの最終ゲート（工程の最後の検証。必須のチェックを使う `final_gate.py` と手元のテストを使う `local_gate.py`）の直しで、担当の偽物に範囲の中だけを直させると、範囲の検査が通る。手元の最終ゲートは、直しの後・検査の前に中断して再開しても検査が通る | `info/exclude` に行が足されない。手元の最終ゲートは、送るコミットが無い周で削除のコミットを足さない | — |

## 証跡と解析の保存先

満たす決定: 決定 4、受け入れ条件 #4243-8、#3500-1・2

この詳細設計では、`info/exclude` と自前の `.gitignore` で無視させていた 2 つの保存先を、`prepare` で作る形に変える。

| ファイル | これまで | この設計では |
| --- | --- | --- |
| `domains/worktree/testenv.py`・`domains/worktree/setup.py` | `_exclude_evidence` が共通ディレクトリの `info/exclude` へ `.ndf-evidence/` を足す | `_exclude_evidence` を消し、`places.prepare("testenv-evidence", worktree)` で作る |
| `domains/project/write.py`・`domains/project/cli.py`・`domains/project/analysis_record.py` | 解析が `ndf-files.json` の行 `project-analysis-ignore` のファイル（`IGNORE_TEXT`）を書く | 行と `IGNORE_TEXT` を消し、`places.prepare("analysis", main)` で作る。書くファイルの一覧から `.gitignore` を外す |

関数のシグネチャは変えない。単体テストの観点は、「保存先を求める・用意する」の `prepare` の行と、設計書の「テスト設計」の #4243-8 の行が受け持つ。

## 検査 `places`

満たす決定: 決定 3、受け入れ条件 #4243-1・5・6、I2・I3

この詳細設計では、設計書の「構成要素」の検査 `places` の 3 つの形（(1) 表の列 `root`・`path` を読む、(2) git の共通ディレクトリを求める、(3) 保存先の表に無い NDF のパスを文字列リテラルで直に書く）を、`src/ndf/` の Python のファイルの構文木で見つける。

詳細設計では 4 つ目の形として、(4) 追跡しない保存先のパスを、自分で求めた起点に文字列リテラルで足す形も見つける。worktree の根は git の引数を使わずに求められるので、(2) だけでは受け入れ条件 #4243-6 を満たせないためである。

見るのは呼び出し・パスの連結・文字列リテラルだけで、変数の値は追わない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `check` | `src/ndf/checks/places.py` | 新設 | `check(scope: Scope, rules: dict[str, Any]) -> list[Finding]` | 例外のモジュールの外で、4 つの形を見つけて違反にする |
| `_table_reads` | `src/ndf/checks/places.py` | 新設 | `_table_reads(tree: ast.Module) -> list[int]` | 表 `locations` の列 `root`・`path` を読む呼び出しの行を返す |
| `_git_dir_reads` | `src/ndf/checks/places.py` | 新設 | `_git_dir_reads(tree: ast.Module) -> list[int]` | 共通ディレクトリか worktree ごとの git ディレクトリを求める形の行を返す |
| `_unlisted_paths` | `src/ndf/checks/places.py` | 新設 | `_unlisted_paths(tree: ast.Module, folders: Collection[str], files: Collection[str]) -> list[int]` | 直に書いた NDF のディレクトリのパスのうち、保存先の行 `folders` にもファイルの行 `files` にも当たらない行を返す |
| `_joined_untracked_paths` | `src/ndf/checks/places.py` | 新設 | `_joined_untracked_paths(tree: ast.Module, folders: Collection[str], files: Collection[str]) -> list[int]` | 追跡しない保存先 `folders`・ファイル `files` のパスを、起点の後ろに直に足す行を返す |
| `_table_shape` | `src/ndf/checks/places.py` | 新設 | `_table_shape(rows: Sequence[Mapping[str, Any]]) -> list[str]` | 表 `locations` の行どうしの 3 つの決まり（「保存先の表」）に合わない行の id と理由を返す |

- `check`
  - 事前条件: `scope` は検査が集めたプラグインのファイルを持つ（`run.SELECTED_RULES` の規則と同じ渡し方）
  - 事後条件: 違反ごとに、ファイル・行・違反の 5 種類（表を読む・git ディレクトリを求める・行の無いパスを書く・追跡しないパスを起点に足す・表の行どうしの決まり）のどれかを持つ `Finding` がある。例外のモジュールのファイルには、その形の違反が無い
  - 副作用: 無い（ファイルを読むだけ）

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_table_reads` | `facts.value("locations", <任意>, "root" か "path")` の呼び出し | 違反 |
| `_table_reads` | `facts.rows("locations")`・`facts.table("locations")`・`tables.load("domains/locations.json")` の呼び出し | 違反（行全体を読めば `root`・`path` も読めるため） |
| `_table_reads` | `facts.value("locations", <任意>, "env")` の呼び出し | 違反にしない |
| `_git_dir_reads` | 属性 `common_dir` の呼び出し（`x.common_dir()`）。次の行の形を除く | 違反 |
| `_git_dir_reads` | 受け手の名前が `places` の呼び出し（`places.common_dir(...)`） | 違反にしない |
| `_git_dir_reads` | 文字列リテラル `--git-common-dir`・`--absolute-git-dir` | 違反 |
| `_unlisted_paths` | 文字列リテラル 1 つか、`/`・`+`・f 文字列・`os.path.join`・`Path(...)`・`joinpath` で続く文字列リテラル（`identity.FIXED_WORDS["ndf_settings_dir"]` も含む）をつないだ相対パスで、先頭の要素が `.ndf`・`.worktrees`・`.cross_refactoring`・`.ndf-evidence` のどれかであり、下の「行に当たる」を満たさない | 違反 |
| `_unlisted_paths` | 変数・関数の返り値の所 | そこまでのリテラルだけをつないで判定する。後ろに続くリテラルは、先頭の `/` を除いて別に判定する。docstring は見ない |
| `_joined_untracked_paths` | 変数・関数の返り値の後ろに続くリテラルをつないだパスが、`tracked` が偽の `locations` の行の `path` と同じかその下にある。または `tracked` が偽の `ndf-files.json` の行のパスと同じ | 違反 |
| `_joined_untracked_paths` | 追跡する設定のパス（`top / ".ndf" / "project.json"` など）、起点の無いリテラル（`".ndf/tmp/x"`） | 違反にしない |

- 「行に当たる」は次のどれかである。つないだパスが `.ndf` そのものか、`.ndf` 以外の `locations` の行の `path` と同じかその下にある。または `ndf-files.json` の行のパス（`<locations の path>/<ndf-files の path>`）と同じである。`.ndf/project.json` のような今の設定の読みは行があるので違反にならない
- 「行に当たる」パスでも、追跡しない保存先のパスを起点の後ろに足せば `_joined_untracked_paths` の違反になる。たとえば `Git(cwd).toplevel() / ".ndf" / "var"` は、linked worktree から打つとメインディレクトリと別の場所を指すので落とす。追跡する設定は worktree ごとのファイルを読むので通す
- 呼び出し元は `from ndf.core import places` の形で読み込み、`places.common_dir(...)` と書く。別の名前で読み込んだ呼び出しは違反になる
- 例外のモジュールは、1 つ目の形が `ndf.core.places`・`ndf.place_paths`（列 `path` を読む 1 か所。`places` を読めない層と hook へも同じ読みを渡す）と `ndf.checks` の下（表の形を検査するために表を読む）、3 つ目と 4 つ目の形が 1 つ目と同じ、2 つ目の形が設計書の例外の表の 5 つ（`ndf.adapters.git`・`ndf.core.places`・`ndf.core.legacy_store`・`ndf.adapters.launch_approval`・`ndf.domains.crossrefactor.workspace`）である
- 繰り返しはファイルの数で終わる。ファイルごとに構文木を 1 回作る

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 例外のモジュール | 設定値（形ごとのモジュール名の配列。4 つ目の形は `path_exempt` を使う） | `src/ndf/checks/rules.json` の `places` の `params`（`table_exempt`・`git_dir_exempt`・`path_exempt`） | 上の箇条の値 |
| 規則の名前 | 定数 | `src/ndf/checks/places.py` の `RULE`（`experimental.py` と同じく、モジュール名から作る） | `places` |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `check` | ファイルを構文木にできない | 構文の誤り | `ast.parse` | 違反にせず飛ばす（構文の誤りはほかの規則が落とす） | 無し | — |
| `check` | 例外のモジュールが存在しない | `rules.json` の名前の誤り | 例外の名前とファイルの突き合わせ | 違反にする | `ndf check` の違反の 1 行・終了コード 1 | `rules.json` を直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `check` | `checks/experimental.check`（集めたファイルを読む規則の形） | `git grep -n 'def check' src/ndf/checks/experimental.py` | 登録の形（`run.SELECTED_RULES`）と `Finding` の作り方を合わせる |
| `_table_reads`・`_git_dir_reads` | `checks/limits_readers`（構文木で呼び出しを探す） | `git grep -n 'ast.Call' src/ndf/checks/limits_readers.py` | 呼び出しの名前の取り出し方を合わせる。探す呼び出しが違うので関数は共有しない |
| `_table_shape` | 規則 `facts`（表のスキーマの検査） | `git grep -n 'fact-table' src/ndf/checks/facts.py` | 使えない。行ごとの JSON スキーマで、行どうしの決まりを表せない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `check` | 置き換えた後の `src/ndf/` で違反が 0 件 | `facts.value("locations", x, "env")` を違反にしない。例外のモジュールの中の `common_dir()` を違反にしない。例外でないモジュールの `places.common_dir(cwd)` を違反にしない。行のある `.ndf/project.json` と、`.ndf-statusline.lock` のような別の名前を違反にしない。起点の無い `".ndf/tmp/x"` を違反にしない | 呼び出し元に `facts.value("locations", "worktrees", "path")`・`Git(cwd).common_dir()`・`"--absolute-git-dir"`・`top / ".ndf" / "new-store"`・`f"{top}/.ndf/new-store"`・`top / ".ndf" / "var"` を足すと落ちる。`rules.json` に無いモジュール名を書くと落ちる |
| `_table_shape` | 今の表で 0 件 | `class` の無い `state` の行を違反にしない | 起点 `main` で `tracked` が偽の行から `class` を消す・`ignored_by` に表に無い id か、自分も `ignored_by` を持つ行の id を書く・子のパスを親の外にすると落ちる |

## 手順書・用語集・README

満たす決定: 決定 1・8、受け入れ条件 #4244-15・16、#3500-10

この詳細設計では、関数を足さずに次の文書を直す。確かめ方は設計書の「テスト設計」の #4244-15・16 の行（確認のコマンドの結果を Pull Request に書く。`git grep -F '.git/ndf'` は「共通の git ディレクトリ」と書く形に当たらないので、`git grep -n -E '共通.*ディレクトリ|ndf-branch-strategy\.lock' -- plugins/ndf/skills plugins/ndf/README.md docs/glossary` も打ち、NDF の保存先を示す記述が残らないことを確かめる）である。

| ファイル | 直す中身 |
| --- | --- |
| `plugins/ndf/skills/worktree/SKILL.md`・`references/test-execution.md`・`schemas/registry.schema.json` | レジストリと退避した worktree の保存先を `.ndf/var/` にする。根の `.gitignore` に `.worktrees/` を登録する手順を消す。証跡の `info/exclude` の記述を消す。`test-execution.md` の「環境ファイルを置く」の、スロット（テスト環境を並べて動かすときの割り当て）固有の上書き値（資格情報）の保存先を、`ndf places path ndf-var --prepare` で得たフォルダの下の `testenv-env/<環境名>/`（所有者だけが読み書きできる権限）にする |
| `plugins/ndf/skills/development-workflow/references/agent-layers.md` | conductor と supervisor が作業メモを書く先を決める。「supervisor へ渡す起動指示」の表の「作業ディレクトリ」を `<ndf-notes>/<スプリントの名前>/<フェーズ>-<課題番号>/` にし、「承認資料の置く場所」をその下のファイルにする。`<ndf-notes>` は conductor が `ndf places path ndf-notes --prepare` で得たパスである。conductor 自身の承認資料と PR 本文の下書きも `<ndf-notes>/<スプリントの名前>/` に書くと表の後に書く |
| `plugins/ndf/skills/cross-refactoring/SKILL.md` | 作業場所の保存先を `.ndf/var/work/` にし、`.cross_refactoring/` の作り直しを書く |
| `plugins/ndf/skills/development-workflow/references/loop.md` | 開発ループの記録の保存先を `.ndf/var/state/loops/<名>/record.jsonl` にする（`ndf places path ndf-state` で得る） |
| `plugins/ndf/skills/development-workflow/references/project-analysis.md` | 書き込みのロックを `.ndf/var/locks/branch-strategy.lock` にする |
| `plugins/ndf/skills/merged/SKILL.md`・`plugins/ndf/skills/release/references/release-steps.md` | 退避した worktree の保存先を `.ndf/var/worktree-trash/` にする |
| `CHANGELOG.md` | 移行の手順に、共通の git ディレクトリの下に手で置いた上書き値のファイルを、新しい保存先へ移すことを書く。退避した worktree（`.env` などを含みうる）が `.git/` の下から作業ツリーの `.ndf/var/` へ移るので、`.ndf/` を `.dockerignore` などのビルドと配布の除外に入れることも書く |
| `docs/glossary/glossary.json`・`docs/glossary/ndf-worktree.md`・`docs/glossary/ndf-code-structure.md` | 設計書の「用語」の 3 語を反映し、`ndf records glossary render` で作り直す |
| `plugins/ndf/README.md` | `.ndf/var/` の記録が `git clean -fdx` で消えることと、手順書の AI が `ndf places path` でパスを受け取ることを書く。`.gitignore` の `*` は git にしか効かないので、作業ツリーを丸ごと取り込むツール（`docker build .`・配布やデプロイのアーカイブ）を使うプロジェクトは、`.ndf/` をそのツールの除外（`.dockerignore` など）に入れることも書く。`.ndf/var/worktree-trash/` に、外した worktree の追跡していないファイル（`.env` など）が入るためである |

`ndf worker write` とその手順書の記述は残す（決定 8）。
