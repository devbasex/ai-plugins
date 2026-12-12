# #5008 の詳細設計: worktree の依存物の共有とディスクの空きの下限

設計書 [issue-5008-design.md](design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるため、別ファイルにした。決定・不変条件・受け入れ条件の番号は、設計書と要求仕様書（[issue-5008-requirements.md](requirements.md)）の番号を指す。子の表とその記号（PL1・M8 など）、行（計画に並んだスプリントや開発ループの 1 件）、読み直しの説明は、設計書の「今の姿」と「文脈と制約」にある。

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
plugins/ndf/
├── src/ndf/
│   ├── core/
│   │   ├── disk_space.py *          空きの確認（PL1）
│   │   └── uv_share.py *            依存物の共有（PL1）
│   ├── checks/children.json         PL1 の packages に 2 つを足す
│   ├── contracts/limits.py          方針の値 min_gib・max_gib を足す
│   ├── domains/
│   │   ├── worktree/
│   │   │   ├── create.py            作る前に空き・作った後に共有
│   │   │   └── cli.py               結果の items・warnings
│   │   └── crossrefactor/
│   │       ├── workspace.py         新しい作業場所の空き・work の共有・マージ済みの片付け
│   │       ├── local_gate.py        検証用の作業場所の共有
│   │       └── cli.py               release --merged
│   └── progress/
│       ├── lane/machine.py          待ちの理由 disk
│       └── plan/
│           ├── run.py               行を始める起動の前の空き・disk_low の書き込みと閉じ
│           ├── run_acts.py          手 CloseDisk と種類 disk_low
│           └── run_decide.py        disk_low を開く・閉じる判断
└── contracts/
    ├── limits/worktree.disk-floor.json *
    ├── limits/worktree.uv-share.json *
    ├── schemas/limits.schema.json
    ├── schemas/ndf-settings/worktree.schema.json
    ├── schemas/io/worktree.result.schema.json
    ├── schemas/io/refactor.args.schema.json
    ├── schemas/io/refactor.result.schema.json
    ├── domains/locations.json
    ├── domains/ndf-files.json
    ├── causes/infra_wait.json
    └── templates/merged.json
```

依存の向き: 子の表（`src/ndf/checks/children.json`）は、パッケージを「子」に分け、どの子がどの子を import できるかを決める。新設する `ndf.core.disk_space` と `ndf.core.uv_share` は、子の表の PL1（保存先の層。順番 3）に置く。読む先は次の 3 つだけである。`ndf.core.places`（同じ PL1）、`ndf.contracts`（D1。上限の設定とスキーマの検証器）、`ndf.core.durable_locks`（C1。PL1 の先に要る LS1 の閉包に入る）である。PL1・D1・C1・LS1 などの記号は、子の表での子の名前である。D1 は `ndf.contracts` を、C1 は `ndf.core.durable_locks` などを持つ子で、LS1 は PL1 が先に要る子の 1 つである。「閉包に入る」とは、PL1 が LS1 を通して間接に import してよい先に入っていることを指す。`uv_share` は `disk_space` の設定の読み取り（`worktree_setting`）を読み、逆の向きは無い。worktree（M8）・cross-refactoring（M4）・計画（P3）の 3 つの領域は、PL1 を先に要る子に挙げているので、この 2 つを読める。PL1 から上の層を読まないので、輪はできない。型の関係は設計書の「構成要素」の図にあり、ここでは描き直さない。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `src/ndf/core/disk_space.py` | 新設 | 渡されたディレクトリのファイルシステムごとに空きと下限を求める | `places`・`contracts`・`contracts.limits`・`durable_locks` | モジュール `disk_space`、`Reading`・`Checked`・`FloorInvalid` | `worktree_setting`・`configured_floor`・`floor_gib`・`check`・`db_dir`・`low_summary`・`disk_items`（新設） |
| `src/ndf/core/places.py` | 変更 | 保存先を求めるだけの読み手が、前のバージョンの記録の移し替えを実行せずにパスを得られるようにする | — | — | `resolve` にキーワード引数 `migrate`（既定は真） |
| `src/ndf/core/durable_locks.py` | 変更 | SQLite の URL を SQLAlchemy で解き、DB の実ファイルのパスを求める処理と、既定の DB のファイル名を、接続と空きの確認で共通にする | — | `UrlRefused`・定数 `PROGRESS_DB` | `sqlite_file`（`progress/store.py` の `sqlite_path` から移す） |
| `src/ndf/progress/store.py` | 変更 | `sqlite_path` が `durable_locks.sqlite_file` を呼び、断る URL を `UnsupportedUrl` に写す。`DB_NAME` は `durable_locks.PROGRESS_DB` を指す。断る文から URL を外す | `durable_locks` | — | — |
| `src/ndf/core/uv_share.py` | 新設 | worktree と同じファイルシステムの uv のキャッシュで `uv sync --frozen` を打つ | `disk_space`・`places`・`contracts.limits` | モジュール `uv_share`、`Shared` | `share_deps`・`sync_args`・`choose_cache`（新設） |
| `src/ndf/checks/children.json` | 変更 | PL1 の `packages` に 2 つのモジュールを足す | — | — | — |
| `src/ndf/contracts/limits.py` | 変更 | 方針の値 `min_gib`・`max_gib` を読めるようにする | — | `Policy` | `Policy` の項目（変更） |
| `src/ndf/domains/worktree/create.py` | 変更 | 作る前に空きを確かめ、作った後に依存物を共有する | `disk_space`・`uv_share` | `CreateError`・`Created` | `CreateError.__init__`・`create`（変更）、`_check_disk`（新設） |
| `src/ndf/domains/worktree/cli.py` | 変更 | 止めた結果と成功の結果に `kind: disk`・`kind: uv_share` を載せる | `create` | モジュール `cli` | `_create`（変更） |
| `src/ndf/domains/crossrefactor/workspace.py` | 変更 | 作業場所を新しく作るときに空きを確かめ、`work` にだけ依存物を共有し、マージ済みの作業場所を片付ける | `disk_space`・`uv_share`・`converge.worktree` | `DiskLow`・`Kept` | `_add`・`prepare`（変更）、`merged_roots`・`removable_lock`・`release_merged`（新設） |
| `src/ndf/domains/crossrefactor/local_gate.py` | 変更 | 検証用の作業場所を作った後に依存物を共有する | `uv_share` | モジュール `local_gate` | `verify_tree`（変更） |
| `src/ndf/domains/crossrefactor/cli.py` | 変更 | `release --merged` を受け、PR の状態を読んで作業場所を片付ける | `workspace`・`github` | モジュール `cli` | `_release`・`_release_held`・`_parser`（変更）、`_release_merged`・`_log_only`（新設） |
| `src/ndf/progress/lane/machine.py` | 変更 | 待ちの理由 `disk` と、その待ちの結果の形を作る | `disk_space` | モジュール `machine` | `disk_waiting`（新設） |
| `src/ndf/progress/plan/run.py` | 変更 | 行を始める起動の前に空きを確かめ、`disk_low` を書いて閉じる | `disk_space`・`machine` | モジュール `run` | `launch_lane`（変更）、`_disk_wait`・`_append_run_log`・`close_disk_low`・`write_close_disk`（新設）、`_log_recovery`（変更） |
| `src/ndf/progress/plan/run_acts.py` | 変更 | 手 `CloseDisk` と、リクエストの種類 `DISK_LOW` を足す | — | `CloseDisk` | `CloseDisk`（新設） |
| `src/ndf/progress/plan/run_decide.py` | 変更 | 空きで待たせた起動から `disk_low` を開くか、閉じるかを決める | `run_acts` | `RunState` | `RunState`・`_after_launch`・`_after_observe`・`_before_end`・`decide`（変更）、`_disk_notice`・`_disk_clear`・`_after_close_disk`（新設） |
| `contracts/limits/worktree.disk-floor.json` | 新設 | 空きの下限の既定の割合・最小・最大 | — | — | — |
| `contracts/limits/worktree.uv-share.json` | 新設 | `uv sync` の時間の上限 | — | — | — |
| `contracts/schemas/limits.schema.json` | 変更 | キー `min_gib`・`max_gib` を足す | — | — | — |
| `contracts/schemas/ndf-settings/worktree.schema.json` | 変更 | `disk` と `deps.uv_sync_args` を足し、`$defs` に `disk`・`uv_sync_args` を置く | — | — | — |
| `contracts/schemas/io/worktree.result.schema.json` | 変更 | `items` の `kind: disk`・`kind: uv_share` | — | — | — |
| `contracts/schemas/io/refactor.args.schema.json` | 変更 | `release` の `--merged` | — | — | — |
| `contracts/schemas/io/refactor.result.schema.json` | 変更 | `items` の `kind: workspace` と `metrics` の `removed` | — | — | — |
| `contracts/domains/locations.json` | 変更 | 保存先の行 `uv-cache` | — | — | — |
| `contracts/domains/ndf-files.json` | 変更 | 行 `worktree` の `keys`・`main_keys` に `disk` | — | — | — |
| `contracts/causes/infra_wait.json` | 変更 | 意味に「ディスクの空きが下限を下回った」を足す | — | — | — |
| `contracts/templates/merged.json` | 変更 | `ndf worktree merged` の後に `ndf refactor release --merged` のステップ | — | — | — |

手順書・規約の文書・用語集・`.ndf/worktree.json` は、関数を持たないので地図の表に載せない。触る範囲は設計書の「設計の結果」にある。テストのファイルは各構成要素の「単体テストの観点」に、どのファイルで縛るかを書く。

## 空きの確認

満たす決定: 決定 6・7・8・12、受け入れ条件 10・12・14・16・17、不変条件 I1・I6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Reading` | `core/disk_space.py` | 新設 | `@dataclass(frozen=True) Reading(path: Path, free_gib: float, floor_gib: float)`、`low: bool`（`free_gib < floor_gib`） | 1 つのファイルシステムの空きと下限 |
| `Checked` | `core/disk_space.py` | 新設 | `@dataclass(frozen=True) Checked(readings: tuple[Reading, ...], unreadable: tuple[tuple[Path, str], ...])`、`low: tuple[Reading, ...]` | 確かめた結果の全体（下回ったもの・読めなかったもの） |
| `FloorInvalid` | `core/disk_space.py` | 新設 | `class FloorInvalid(Exception)` | 下限の設定の形が違う |
| `worktree_setting` | `core/disk_space.py` | 新設 | `(cwd: Path, keys: Sequence[str], schema_def: str) -> Optional[Any]` | `.ndf/worktree.json` の入れ子のキーの値を、スキーマの `$defs/<schema_def>` で確かめて返す |
| `configured_floor` | `core/disk_space.py` | 新設 | `(cwd: Path) -> Optional[float]` | 設定 `disk.free_floor_gib` の値（無ければ None） |
| `floor_gib` | `core/disk_space.py` | 新設 | `(total_bytes: int, configured: Optional[float]) -> float` | 設定があればその値、無ければ大きさの割合を最小・最大に収めた値 |
| `check` | `core/disk_space.py` | 新設 | `(dirs: Sequence[Optional[Path]], cwd: Path) -> Checked` | ディレクトリをファイルシステムごとにまとめ、空きと下限を読む |
| `db_dir` | `core/disk_space.py` | 新設 | `(cwd: Path, environ: Optional[Mapping[str, str]] = None) -> Optional[Path]` | ステートマシンの DB のファイルを置くディレクトリ（ローカルの SQLite でなければ None） |
| `url_dir` | `core/disk_space.py` | 新設 | `(url: str) -> Optional[Path]` | DB の URL が指す SQLite の実ファイルの親（SQLite でない・接続が断る URL は None）。`db_dir` とレーンの起動が共有する |
| `low_summary` | `core/disk_space.py` | 新設 | `(low: Sequence[Reading], what: str) -> str` | 止めた理由の文（空きと下限を GiB の小数 1 桁で示す） |
| `disk_items` | `core/disk_space.py` | 新設 | `(checked: Checked) -> list[dict[str, Any]]` | 結果 JSON の `items` キーに載せる `kind: disk` の並び |

- `worktree_setting`
  - 事前条件: `schema_def` は `worktree.schema.json` の `$defs` にある名前である
  - 事後条件: ファイルかキーが無ければ None を返す。値があれば、`contracts.broken_rules(value, "schemas/ndf-settings/worktree.schema.json#/$defs/<schema_def>")` が空の値だけを返す。合わないときの `FloorInvalid` の文には、設定ファイルのパス・キー・破ったスキーマの場所と規則だけを載せ、入力の値と知らないキーは載せない（誤って貼った認証情報を結果に出さない）
  - 副作用: ファイル `places.settings_path("worktree", cwd)`（メインディレクトリの `.ndf/worktree.json`）を読む
- `configured_floor`
  - 事後条件: `worktree_setting(cwd, ("disk", "free_floor_gib"), "disk")` の値を float で返す。0 は「確かめない」の意味でそのまま返す。有限でない値（`NaN`・`Infinity`）は `FloorInvalid` にする。JSON の読み込み（`contracts.parse_json`）はこれらを数として読み、スキーマの `minimum` でも弾けないため
- `floor_gib`
  - 事後条件: `configured` が None でなければその値。None なら `max(min_gib, min(total_bytes × ratio ÷ 2^30, max_gib))`。3 つの値は上限の設定 `worktree.disk-floor` の `ratio`・`min_gib`・`max_gib` から読む
- `check`
  - 事前条件: `dirs` の None は読み飛ばす（DB が PostgreSQL のとき、`db_dir` が None を返す）
  - 事後条件: `configured_floor` が 0 なら、何も読まずに空の `Checked` を返す。ほかは、在る最も近い親へ置き換えたディレクトリを `os.stat(...).st_dev` でまとめ、ファイルシステムごとに `shutil.disk_usage` を 1 回だけ呼ぶ。`Reading.path` は、そのファイルシステムで最初に渡されたディレクトリである。読めなかったディレクトリは `unreadable` に理由と並べる
  - 副作用: `os.stat`・`shutil.disk_usage`（読むだけ）
- `url_dir`
  - 事後条件: `durable_locks.sqlite_file(url)` が返す実パス（`sqlite+pysqlite:///` も SQLite として解く）の親を返す。SQLite でなければ None、接続が断る URL（`UrlRefused`）も None を返す。URL を選ぶ処理は持たず、呼び出し元が選ぶ（`db_dir` は今の環境、レーンの起動は計画に記録済みの URL）
- `db_dir`
  - 事後条件: 接続が使う DB の実ファイルの親ディレクトリを返す。DB のファイルは、環境変数 `NDF_PROGRESS_DB` の有無で次のように決める。どちらの場合もシンボリックリンクを `os.path.realpath` で解いた実パスの親を返すので、DB ファイルを別のファイルシステムへリンクで移していても、接続と空きの確認が同じファイルシステムを指す
    - 環境変数が無い: `places.resolve(places.STATE, cwd, migrate=False)` の下の `durable_locks.PROGRESS_DB`（`progress.sqlite`）。ファイル名は `progress.store.DB_NAME` と同じ定数を使う。保存先を求めるだけなので、前のバージョンの記録の移し替えは実行しない（移し替えは DB を開く側が実行する）
    - 環境変数がある: `url_dir(値)` を返す
  - 規則は `progress.store.default_url` と `sqlite_path` に合わせる。PL1 からは `progress.store`（P1a。順番 4）を import できない。そこで、SQLAlchemy で URL を解いて実ファイルを求める処理を C1 の `durable_locks.sqlite_file` へ移し、`progress.store.sqlite_path` もそれを呼ぶ
  - 費用: `sqlite_file` は SQLAlchemy を遅延読み込みで使う。空きを確かめる 3 つの呼び出し元（`domains/worktree/cli.py`・`domains/crossrefactor/cli.py`・`progress/plan/run.py`）は、import の時点で SQLAlchemy を読み込み済みなので、追加の読み込みは無い。2026-12-11 の測定では、これらを読み込んだ新しいプロセスで、初回の `db_dir` が約 0.0007 秒、続く 3 つのディレクトリの `check` が約 0.08 秒だった。SQLAlchemy を使わずに URL を文字列で解く案は、`sqlite+pysqlite:///` などの解釈が接続とずれるので採らない
  - 断る URL の文には URL を載せず、解析の例外も連ねない（`from None`）。`render_as_string(hide_password=True)` はクエリの値を残すため、クエリに貼った秘密が結果へ出るのを防ぐ。`make_url` がポート欄を数に変えられないときの `ValueError` も、本文に入力の断片を含むので、`ArgumentError` と同じく URL を載せない `UrlRefused` に変える

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `worktree_setting` | `.ndf/worktree.json` を読めない・UTF-8 でない・JSON でない・同じキーが 2 つある | 壊れたファイル | 読み込みと `contracts.parse_json` の例外 | `FloorInvalid` で呼び出し元へ返す。文にはファイルの場所と誤りの種類（JSON の誤りは行と列）だけを載せ、キーの名前と値は載せない | 呼び出し元が `invalid` で止める（終了コードは停止理由の表の `invalid`） | 設定を直して打ち直せる |
| `worktree_setting` | 値がスキーマに合わない（数でない・負・文字列の並びでない） | 設定の誤り | `contracts.broken_rules` が空でない | `FloorInvalid` で返す。既定の値に置き換えない（I6） | 同上。文に設定のパスとキーと破った規則を載せ、入力の値は載せない | 同上 |
| `floor_gib` | 上限の設定 `worktree.disk-floor` が無い・値が無い | 配る規約の誤り | `limits.value` の `LimitsError` | 呼び出し元へそのまま返す | `unknown` で止まる | 規約を直す。CI の検査（`spec-decl` と上限の表の検査）で先に落ちる |
| `check` | ディレクトリも、在る親も stat できない | 権限が無い・マウントが外れた | `OSError` | 既定値で続ける（`unreadable` に載せる。決定 8） | 呼び出し元が警告にする | 次の確かめで読み直す |
| `check` | `shutil.disk_usage` が失敗する | 権限が無い | `OSError` | 同上 | 同上 | 同上 |
| `db_dir` | `NDF_PROGRESS_DB` が SQLite でない | Factory の PostgreSQL | `sqlite_path` が None | None を返し、DB の保存先を確かめない | 無し | — |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `check` | 設定の下限が 0 | 何も読まず、`low` も `unreadable` も空 |
| `check` | 設定が無い・下限が正、ディレクトリが在る | そのファイルシステムを読む |
| `check` | ディレクトリが無く、親が在る | 在る最も近い親のファイルシステムを読む（決定 8） |
| `check` | 根まで上っても stat できない | `unreadable` に載せる |
| `check` | 2 つのディレクトリが同じ `st_dev` | 1 件にまとめ、`shutil.disk_usage` は 1 回 |

- 繰り返しの終わる条件: 親へ上る繰り返しは、`Path.parent` が自分と同じ（根）になったら終える
- 計算量の注意: 渡すディレクトリは呼び出し 1 回に 2 つ（worktree の保存先と DB の保存先）で、ファイルシステムの数だけ `shutil.disk_usage` を呼ぶ（非機能の性能の行）

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `worktree.disk-floor` の `ratio`・`min_gib`・`max_gib` | 設定値 | `contracts/limits/worktree.disk-floor.json` | 0.1・5・20 |
| `disk.free_floor_gib` | 設定値 | `.ndf/worktree.json`（利用者） | 無し（無ければ上の既定） |
| `GIB` | 定数 | `core/disk_space.py` | `2**30`（非機能の運用・保守性の行の GiB） |
| `SETTINGS_SCHEMA` | 定数 | `core/disk_space.py` | `"schemas/ndf-settings/worktree.schema.json"` |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `low_summary` | 「/work の空き 4.2 GiB が下限 5.0 GiB を下回ったので、<what>」（下回ったファイルシステムごとに 1 文） | 結果 JSON の `summary` と `disk_low` の `detail` | 無し |
| `disk_items` | `{"kind": "disk", "name": <ディレクトリ>, "free_gib": <小数 1 桁>, "floor_gib": <小数 1 桁>, "result": "low" | "ok"}` | 結果 JSON の `items` | 無し |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Reading`・`Checked` | テストのスロットのメモリの読み取りの型（`ndf.testing`） | `git grep -n "free_gib\|floor_gib" -- plugins/ndf/src` → 0 件 | 無いので新設する（テストの子 T1 は閉じた子（作り直しを終えた子）で、PL1 から読めない） |
| `FloorInvalid` | `limits.LimitsError`・`contracts.ContractError` | `src/ndf/contracts/limits.py`・`__init__.py` を読んだ | 使えない。配る規約の誤りの例外で、利用者の設定の誤り（`invalid`）と見分けられない |
| `configured_floor` | `worktree_setting` | この表の下の行 | 使う |
| `low_summary`・`disk_items` | `machine.waiting` の文の作り方 | `progress/lane/machine.py` を読んだ | 使えない。レーンの本数の文で、P3 の部品を PL1 から読めない |
| `check` | `shutil.disk_usage`・`psutil.disk_usage` | 設計書の LIB2・LIB3 | `shutil.disk_usage` を使う |
| `check` | 空きを読む既存の処理 | `git grep -n -i -E 'disk_usage\|statvfs\|shutil\.disk' -- plugins/ndf/src` → 0 件 | 無いので新設する |
| `floor_gib` | テストのスロットの下限（`testing/limits.py` の `default_limits`） | 設計書の PRD2、`plugins/ndf/src/ndf/testing/limits.py` を読んだ | 使えない。メモリの値で、テストの子 T1 は閉じた子 |
| `worktree_setting` | `domains/worktree/ndf_settings.load` | `children.json` の M8 の順番 6 | 使えない。PL1 から M8 を読めない |
| `worktree_setting` | `contracts.broken_rules`（`#/$defs/<名前>` の形。値を含まない） | `src/ndf/contracts/__init__.py` の `_shipped_validator` を読んだ | 使う。`schema_errors` は入力の値を文に含むので使わない |
| `db_dir` | `progress.store.default_url`・`sqlite_path` | `children.json` の P1a の順番 4 | 直接は使えない。`sqlite_path` の URL の解釈を `durable_locks.sqlite_file` へ移し、両方から使う |
| `db_dir` | `progress.command.store_root_of` | 同上 | 使えない。同じ `places.resolve(places.STATE, ...)` を呼ぶ |

### 単体テストの観点

テストは `tests/core/test_disk_space.py` に置き、`shutil.disk_usage` と `os.stat` を差し替えて確かめる。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `floor_gib` | 設定が無く 290 GB → 20 GiB、設定 8 → 8 | 大きさ 50 GiB（10% が 5 GiB ちょうど）・200 GiB（20 GiB ちょうど）・10 GiB（最小へ上げる）・1 TB（最大へ下げる） | 上限の設定に `max_gib` が無い → `LimitsError` |
| `configured_floor` | 0・正の数を返す、ファイルもキーも無ければ None | 0 | 文字列・負の数・`NaN`・`Infinity`・JSON の誤り・同じキーが 2 つ → `FloorInvalid`（文に入力の値もキーの名前も含まない） |
| `check` | 2 つのディレクトリが別のファイルシステム → 2 件 | 同じファイルシステム → 1 件・空きと下限が等しい → `low` にしない・設定 0 → 何も読まない | 無いディレクトリ → 在る親を読む・stat できない → `unreadable` |
| `db_dir` | 環境変数が無い → 状態の保存先の `progress.sqlite` の実ファイルの親（移し替えを実行しない）、SQLite の URL（`sqlite+pysqlite:///` を含む）→ 実ファイルの親 | DB ファイルがシンボリックリンク（環境変数の有無のどちらでも）→ リンク先の親 | PostgreSQL の URL・接続が断る URL → None |
| `low_summary` | 下限の値が `floor_gib` と同じ数で GiB の小数 1 桁 | — | — |
| `check`（性能） | 3 つのディレクトリの確認を 100 回打ち、1 回あたり 0.1 秒以内 | — | — |

## 依存物の共有

満たす決定: 決定 1・2・3、受け入れ条件 1・2・3・4、不変条件 I7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Shared` | `core/uv_share.py` | 新設 | `@dataclass(frozen=True) Shared(result: str, detail: str, cache: Optional[Path] = None)`、`item() -> dict[str, Any]`、`warning() -> Optional[str]` | 共有の結果（`prepared`・`skipped`・`failed`） |
| `share_deps` | `core/uv_share.py` | 新設 | `(worktree: Path, run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run) -> Shared` | worktree の根で `uv sync --frozen` を、同じファイルシステムのキャッシュで打つ |
| `sync_args` | `core/uv_share.py` | 新設 | `(cwd: Path) -> tuple[str, ...]` | 設定 `deps.uv_sync_args` の引数（extras と groups の選択だけ。無ければ空） |
| `choose_cache` | `core/uv_share.py` | 新設 | `(worktree: Path, run: Callable[..., subprocess.CompletedProcess[str]], deadline: Optional[float] = None) -> tuple[Optional[Path], bool, str]` | 使うキャッシュと、`UV_CACHE_DIR` を渡すか、選べない理由。`deadline` は共有の全体の期限（`time.monotonic()` の値） |
| `linked` | `core/uv_share.py` | 新設 | `(venv: Path, mode: Optional[str]) -> Optional[bool]` | `.venv` に入ったファイルがキャッシュと共有しているか。確かめられなければ None |
| `link_mode` | `core/uv_share.py` | 新設 | `() -> Optional[str]` | 環境変数 `UV_LINK_MODE` の値 |
| `python_request` | `core/uv_share.py` | 新設 | `(worktree: Path) -> tuple[Optional[str], str]` | `--python` で渡すバージョンの指定と、準備を見送る理由 |

- `share_deps`
  - 事前条件: worktree は作ったばかりで、AI がまだテストを打っていない
  - 事後条件: 結果は次の 4 つのどれかで、それぞれ次の状態が成り立つ
    - `prepared`: `<worktree>/.venv` があり、入ったファイルはキャッシュからのリンク（ハードリンクかシンボリックリンク）である
    - `prepared_unverified`: `<worktree>/.venv` は使える。入ったファイルのリンク数が 1 で、`UV_LINK_MODE` が無いか `clone` のため、キャッシュと共有できたかを確かめられない。uv の設定ファイルだけで `link-mode = "copy"` を選んだ場合もこれになる
    - `skipped`: `uv sync` を打つ前に止めたときは、`.venv` に触れていない。打った後でも、入ったファイルのリンク数が 1 で、`UV_LINK_MODE` が `copy`・`hardlink`・`symlink` のときは `skipped` とし、作った `.venv` を使える状態のまま残す
    - `failed`: この呼び出しが作った `.venv` を消した。打っている間に利用者や別の処理が置き換えた `.venv` と、シンボリックリンクになった `.venv` は消さずに残す
  - 副作用: 子のプロセス `uv cache dir`（作業ディレクトリはファイルシステムの根）・`uv sync --frozen --project <worktree> --no-build --no-install-local --no-python-downloads [--python <バージョン>] <引数>` （作業ディレクトリは worktree の根）を起動する。2 つの起動には、合わせて上限の設定 `worktree.uv-share` の `seconds` を当てる（照会で使った秒を同期の上限から引く）。照会で上限を使い切ったときは、保存先も `.venv` も用意せず、`uv sync` も起動せずに `skipped` を返す。`.venv` は `uv sync` の前にこの呼び出しが空のディレクトリで作り、装置番号と inode を覚える。照会と同期のどちらにも、環境変数から作業ディレクトリと同期先を変えるもの（`UV_PROJECT`・`UV_WORKING_DIR`・`VIRTUAL_ENV`・`UV_DRY_RUN`・`UV_PROJECT_ENVIRONMENT`）を外して渡し、2 つが同じ条件で uv の設定を探すようにする。同期では `UV_PROJECT_ENVIRONMENT` に作った `.venv` の絶対パスを渡す。同期では、照会で確かめたキャッシュを、既定の場所でも NDF の保存先でも `UV_CACHE_DIR` で明示する。保存先 `uv-cache` を、前のバージョンの記録を移さずに用意する（`places.prepare(..., migrate=False)`）。ネットワークからパッケージを取得しうる
  - ビルドを起動しない理由: worktree は PR の head から作ることがあり、その内容を評価する前の準備で、PR が指定したビルド処理を開発者の権限で動かさないためである。`--no-build` で sdist のビルドを断り、`--no-install-local` でプロジェクト自身・ワークスペースのメンバー・手元のパスの依存を入れない。入るのはロックファイルにある公開済みの wheel だけで、手元のパッケージは後でテストのコマンド（`uv run`）が今と同じに入れる
  - Python を固定する理由: uv は `.python-version` を読み、そこで指定された Python をメタデータの取得のために起動する。`.python-version` にはパスも書けるので、PR が置いた実行ファイルを準備の段階で起動しうる。そこで `python_request` がバージョンの指定（例: `3.12`・`cpython@3.12`）だけを `--python` で渡し、それ以外なら準備を見送る（`skipped`）。利用者が `UV_PYTHON` で選んでいれば、uv はそれを `.python-version` より先に使うので何も渡さない。Python の取得元は worktree の uv の設定（`python-install-mirror`）で変えられるので、`--no-python-downloads` で取得も止める。入っていない Python が必要なときは `failed` になり、後でテストのコマンドが取得する
  - 同期先の固定: `--project <worktree>` はプロジェクトの探索の起点にすぎず、uv は上位のワークスペースのルートの `.venv` を使いうる。そこで環境のパスも `UV_PROJECT_ENVIRONMENT=<worktree>/.venv`（絶対パス）で固定し、上位の `.venv` を書き換えない
  - キャッシュを信頼済みの設定から選ぶ理由: uv は作業ディレクトリから上へ `uv.toml` と `pyproject.toml` の `[tool.uv]` を探し、そこにある `cache-dir` を使う。worktree は PR の head から作ることがあるので、照会を worktree の中で打つと、PR が指定した worktree の外のディレクトリがキャッシュに選ばれ、同期でそこへ書き込みうる。そこで照会はファイルシステムの根で打ち、キャッシュは環境変数と利用者・システムの設定だけで決める。同期では、設定ファイルの `cache-dir` より優先される `UV_CACHE_DIR` で、照会で確かめたキャッシュを明示する
- `choose_cache`
  - 事後条件: ファイルシステムの根で打った `uv cache dir` の出力のディレクトリ（在る最も近い親）が worktree と同じ `st_dev` なら（そのパス, False, ""）。2 つ目の値は NDF の保存先かどうかで、`UV_CACHE_DIR` を渡すかどうかではない（同期ではどちらも渡す）。違えば `places.resolve("uv-cache", worktree, migrate=False)` のパスが同じ `st_dev` なら、`places.prepare("uv-cache", worktree, migrate=False)` で作って（そのパス, True, ""）。どちらも違えば（None, False, 理由）。キャッシュは前のバージョンの記録を読み書きしないので、候補を調べるときも作るときも記録を移さない
- `sync_args`
  - 事後条件: `disk_space.worktree_setting(cwd, ("deps", "uv_sync_args"), "uv_sync_args")` の値を tuple にして返す。スキーマ（`$defs/uv_sync_args`）は extras と groups を選ぶ引数（`--all-extras`・`--all-groups`・`--no-default-groups`・`--dev`・`--no-dev`・`--only-dev` と、`--extra=<名前>`・`--no-extra=<名前>`・`--group=<名前>`・`--no-group=<名前>`・`--only-group=<名前>`）だけを受ける。同期先・取得元・実行の仕方を変える引数（`--project`・`--active`・`--dry-run`・`--index-url` など）は形の誤りとして断る
- `linked`
  - 事後条件: site-packages の直下から、uv が作るもの（`*.dist-info`・`*.pth`・`_virtualenv*`）を除いたパッケージのファイルを探し、最初に見つけた 1 つで探索をやめる。シンボリックリンクかリンク数が 2 以上なら真。入ったファイルが無ければ真（共有するものが無い）。リンク数が 1 のときは `mode`（`UV_LINK_MODE` の値）で決める。`copy`・`hardlink`・`symlink` なら複写で入ったので偽。`clone`（コピーオンライトの複製）と、方式が分からない（None）ときは、リンク数では複写と見分けられないので None。`share_deps` は None を `prepared_unverified` にし、共有を確かめられないことを `detail` に書く。`.venv` は使えるので警告は出さない
- `link_mode`
  - 事後条件: 環境変数 `UV_LINK_MODE` の値を返し、無ければ None を返す。uv の設定ファイル（`uv.toml`・`pyproject.toml` の `[tool.uv]`・`UV_CONFIG_FILE`・ワークスペースの根の設定）は読まない。uv は環境変数を設定ファイルより優先するので、環境変数の値だけは uv が実際に使う方式と一致する。設定ファイルの値は探索の規則が多く NDF では解決しきれないため、推測で共有の成否を決めず、未確認として返す。NDF は `link-mode` を変えない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `share_deps` | `uv.lock` が無い | uv を使わないリポジトリ | `(worktree / "uv.lock").is_file()` | 既定値で続ける（`skipped`。警告にしない） | `items` の `uv_share` が `skipped` | — |
| `share_deps` | `uv` が無い | 環境に入っていない | `shutil.which("uv")` が None | 既定値で続ける（`skipped`、警告に理由） | `warnings` に 1 行 | — |
| `choose_cache` | `uv cache dir` が失敗する | uv の設定の誤り | 終了コードが 0 でない・`OSError` | 既定のキャッシュを使えないとみなし、NDF の保存先を試す | 無し | — |
| `choose_cache` | どちらのキャッシュも別のファイルシステム | `NDF_WORKTREE_BASE` で別のディスクへ移した | `st_dev` の比較 | 既定値で続ける（`skipped`、決定 2） | `warnings` に理由 | — |
| `choose_cache` | 保存先 `uv-cache` を用意できない | 権限が無い | `places.PlaceError`・`OSError` | 既定値で続ける（`skipped`） | `warnings` に理由 | — |
| `sync_args` | 設定の形が違う | 文字列の並びでない・extras と groups の選択でない引数 | `disk_space.FloorInvalid` | `uv sync` を打たずに `failed` を返し、worktree の作成は続ける（共有の失敗は止めない。決定 3） | `warnings` に設定の誤り | 設定を直し、次に作る worktree から効く |
| `share_deps` | `uv sync` が 0 以外で終わる | extras の衝突・取得の失敗・sdist しか無い依存 | 終了コード | 既定値で続ける（`failed`）。この呼び出しが作った `.venv` だけを消す | `warnings` に打ったコマンドと終了コード。標準エラーは読まない（uv は入力の URL をエラーに再掲し、URL に認証情報が含まれうるため） | テストのコマンドが今と同じに `.venv` を作る。原因は worktree の根で同じコマンドを打って確かめる |
| `share_deps` | 照会と `uv sync` が合わせて時間切れ | 回線が遅い | `subprocess.TimeoutExpired`（上限は `worktree.uv-share` の `seconds`） | 同上 | `warnings` に上限の秒 | 同上 |
| `share_deps` | uv が複写で入れた | `UV_LINK_MODE` が `copy`・`hardlink`・`symlink` で、入ったファイルのリンク数が 1 | `linked` が偽 | 既定値で続ける（`skipped`）。`.venv` は使える状態のまま残す | `warnings` に共有していない理由と `UV_LINK_MODE` の値 | 共有するには利用者が `link-mode` を変える |
| `share_deps` | 共有できたかを確かめられない | 入ったファイルのリンク数が 1 で、`UV_LINK_MODE` が無いか `clone`（設定ファイルで `copy` を選んだ場合も含む） | `linked` が None | `prepared_unverified` を返す。`.venv` は使える状態のまま残す | `items` の `uv_share` が `prepared_unverified` と理由。警告は出さない | — |
| `share_deps` | `.python-version` がバージョンの指定でない | パス・実行ファイルの名前・シンボリックリンク | `python_request` の理由 | `uv sync` を打たずに `skipped` | `warnings` に理由（ファイルの中身は載せない） | テストのコマンドが今と同じに `.venv` を作る |
| `share_deps` | 照会で時間の上限を使い切った | `uv cache dir` が止まった | `choose_cache` の `Expired` | 保存先・`.venv` を用意せず、`uv sync` を起動せずに `skipped` | `warnings` に上限の秒 | 同上 |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `worktree.uv-share` の `seconds` | 設定値 | `contracts/limits/worktree.uv-share.json` | 600（`uv cache dir` と `uv sync` に合わせて当てる） |
| `deps.uv_sync_args` | 設定値 | `.ndf/worktree.json`（利用者） | 無し（何も足さない）。このリポジトリは `["--all-extras"]` |
| 保存先 `uv-cache` | 設定値 | `contracts/domains/locations.json`（起点 `main`・`.ndf/var/uv-cache`・`class: machine`・`ignored_by: ndf-var`） | — |
| `NO_BUILD` | 定数 | `core/uv_share.py` | `("--no-build", "--no-install-local")`（準備でビルドを起動しない指定） |
| `NO_PYTHON_DOWNLOADS` | 定数 | `core/uv_share.py` | `"--no-python-downloads"`（worktree の設定が変えうる取得元から Python を取らない） |
| `PREPARED`・`UNVERIFIED`・`SKIPPED`・`FAILED` | 定数 | `core/uv_share.py` | `"prepared"`・`"prepared_unverified"`・`"skipped"`・`"failed"`（結果のスキーマの `enum` と同じ語） |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 複数のレーンが同時に worktree を作る | uv のキャッシュ（既定か `.ndf/var/uv-cache`） | uv が自分のキャッシュのロックで守る（NDF は取らない） | `uv sync --frozen` は同じ結果になる。中断した `.venv` は次のテストのコマンドが作り直す |
| 共有の最中に利用者や別の処理が `.venv` を作り直す | `<worktree>/.venv` | `.venv` を `mkdir` で作れなければ（既にあれば）打たない。失敗のときは、装置番号と inode が作ったときと同じで、シンボリックリンクでない `.venv` だけを消す | 置き換えられた `.venv` は残す |
| 同じ worktree への `share_deps` | `<worktree>/.venv` | 作った直後の 1 回だけ打つ（再開では打たない） | — |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `Shared.item` | `{"kind": "uv_share", "name": <worktree>, "result": …, "detail": …}` | 結果 JSON の `items` | 環境変数の値 |
| `Shared.warning` | `skipped`（`uv.lock` が無いときを除く）・`failed` の理由（打ったコマンドと終了コード） | 結果 JSON の `warnings`、結果を持たない呼び手は標準エラー | 環境変数の値・uv の標準エラー（認証情報を含む URL を再掲しうる） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Shared` | `deps.Prepared`（`ndf worktree deps` の結果） | `domains/worktree/deps.py` を読んだ | 使えない。M8 の型で、M4 から読めない |
| `share_deps` | `domains/worktree/deps.prepare`（`ndf worktree deps`） | `deps.py` を読んだ。M8 の部品で、`copy_from_main`・`run` の手順を設定で受ける | 使えない。M4 から読めず、キャッシュの選び方を持たない |
| `share_deps` | uv の `link-mode`・`UV_PROJECT_ENVIRONMENT` | 設計書の STD2・決定 1 | `link-mode` は変えず、`UV_LINK_MODE` の値と入れた結果から共有を `linked` で確かめる。確かめられなければ `prepared_unverified` にする。`UV_PROJECT_ENVIRONMENT` は作った `.venv` の絶対パスにする |
| `choose_cache` | `places.prepare` | `core/places.py` を読んだ | 使う |
| `sync_args` | `disk_space.worktree_setting` | この文書の「空きの確認」 | 使う |

### 単体テストの観点

テストは `tests/core/test_uv_share.py` に置き、`run` を差し替えて打つコマンドと環境変数を確かめる。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `share_deps` | `uv.lock` がある → `uv sync --frozen --project <worktree> --no-build --no-install-local` を worktree の根で打ち `prepared` | 設定の引数が無い → 固定の指定の後に何も足さない・`["--all-extras", "--group=lint"]` → その順に足す | `uv.lock` が無い → 打たない・`uv` が無い → `skipped`・0 以外 → `failed` で作った `.venv` を消し、標準エラーを結果に載せない・時間切れ → `failed` |
| `share_deps` | 環境変数に `UV_PROJECT_ENVIRONMENT` があっても作った `.venv` の絶対パスを渡す・`UV_PROJECT` があっても `--project` で worktree を指す・`.python-version` が `3.12` → `--python 3.12`・`UV_PYTHON` があれば `--python` を足さない | 照会に 30 秒かかる → 同期の上限は残りの秒・照会で上限を使い切る → `uv sync` を起動しない | 打っている間に `.venv` が置き換わる・シンボリックリンクになる → 失敗でも消さない |
| `share_deps` | 保存先 `uv-cache` を `migrate=False` で求めて作る | 入ったファイルのリンク数が 1 で `UV_LINK_MODE` が無いか `clone` → `prepared_unverified`、警告なし（worktree の `uv.toml` に何を書いても同じ） | `UV_LINK_MODE` が `copy` か `hardlink` でリンク数が 1 → `skipped` と警告、`.venv` は残す・`.python-version` がパス → 打たずに `skipped` |
| `choose_cache` | 既定のキャッシュが同じファイルシステム → 同期で `UV_CACHE_DIR` に既定のパスを渡す・照会はファイルシステムの根で、照会にも同期にも `UV_WORKING_DIR` を渡さない | 既定が別・NDF の保存先が同じ → `UV_CACHE_DIR` に NDF の保存先を渡す | どちらも別 → `skipped` と理由・`uv cache dir` が失敗 → NDF の保存先を試す |
| `sync_args` | 文字列の並びを返す | 空の並び | 文字列の並びでない・`--active`・`--project=…`・`--dry-run`・値を別の要素に分けた `--group lint`・`--index-url=…` → `failed` |

## worktree の作成

満たす決定: 決定 1・3・6・8・11、受け入れ条件 1・10・12・14・17、不変条件 I1・I6・I7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `CreateError.__init__` | `domains/worktree/create.py` | 変更 | `(kind: str, detail: str, items: Sequence[dict[str, Any]] = ()) -> None` | 止めた理由に、確かめたディレクトリごとの `kind: disk` を添える |
| `Created` | `domains/worktree/create.py` | 変更 | 項目 `disks: tuple[dict[str, Any], ...] = ()`・`shared: Optional[dict[str, Any]] = None` を足す | 確かめた空きと共有の結果を返す |
| `_check_disk` | `domains/worktree/create.py` | 新設 | `(main_dir: Path, target: Path) -> tuple[list[dict[str, Any]], list[str]]` | worktree の保存先と DB の保存先の空きを確かめ、`items` と警告を返す。下回れば `CreateError("infra_wait")` |
| `create` | `domains/worktree/create.py` | 変更 | シグネチャは変えない | 設定を読んだ後・取得（`git fetch`）の前に `_check_disk`、`git worktree add` の後に `uv_share.share_deps` を打つ |
| `_create` | `domains/worktree/cli.py` | 変更 | シグネチャは変えない | 止めた結果に `exc.items` を、成功の結果に `disks` と `shared` を載せる |

- `_check_disk`
  - 事後条件: 確かめるのは `target.parent`（`.worktrees/` の下）と `disk_space.db_dir(main_dir)` の 2 つである。下回ったものが無ければ `disk_items`（`result: ok`）と、読めなかったディレクトリの警告を返す
  - 副作用: 読むだけ
- `create`
  - 事後条件: 下回れば `git worktree add` も、取得（`git fetch`）も、設定のスナップショットの書き込み（`ndf_settings.write_start_snapshot`）も打たない。成功なら `Created.shared` に `Shared.item()` があり、`Shared.warning()` があれば `warnings` に足してある
  - 副作用: 既存に加えて `uv sync` の子のプロセス

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_check_disk` | 空きが下限を下回る | ディスクの残りが少ない | `Checked.low` が空でない | 止める（`CreateError("infra_wait", summary, items)`。I1） | `status: stopped`・`cause.kind: infra_wait`・`summary` に GiB の文・`items` に `kind: disk`。終了コードは停止理由の表の `infra_wait` | 何も作らない。空きを戻して打ち直す（`infra_wait` の打ち直しは 3 回。決定 11） |
| `_check_disk` | 下限の設定の形が違う | 設定の誤り | `disk_space.FloorInvalid` | 止める（`CreateError("invalid")`。I6） | `status: stopped`・`cause.kind: invalid` | 設定を直して打ち直す |
| `_check_disk` | 空きを読めない | 権限が無い | `Checked.unreadable` | 既定値で続ける（決定 8） | `warnings` にディレクトリと理由 | — |
| `create` | 依存物の共有に失敗する | `uv sync` の失敗・時間切れ | `Shared.result == "failed"` | 既定値で続ける（決定 3） | `status: ok`、`warnings` に理由、`items` に `kind: uv_share` の `failed` | テストのコマンドが今と同じに `.venv` を作る |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_check_disk` | `disk_space.check`・`db_dir`・`low_summary`・`disk_items` | この文書の「空きの確認」 | 使う |
| `_check_disk` | `progress.command.store_root_of`・`store.default_url` | `domains/worktree/cli.py` の `_redos_of` を読んだ（M8 から読める） | 使わない。3 つの領域で同じ規則にするため `disk_space.db_dir` にまとめる |

### 単体テストの観点

テストは `tests/domains/worktree/test_worktree_git.py` に足し、`disk_space.check` と `uv_share.share_deps` を差し替える。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `create` | 空きが下限以上 → 今と同じ結果に `kind: disk`（`ok`）と `kind: uv_share` を足して返す | 2 つの保存先が同じファイルシステム → `kind: disk` は 1 件 | DB の保存先だけが下回る → `git worktree add` を打たず `infra_wait`・設定の形が違う → `invalid`・共有の失敗 → `ok` と警告・空きを読めない → 警告で続ける |

## cross-refactoring の作業場所

満たす決定: 決定 1・4・5・9・12、受け入れ条件 1・5・6・7・9、不変条件 I1・I5・I7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `DiskLow` | `domains/crossrefactor/workspace.py` | 新設 | `class DiskLow(Exception)`、項目 `items: list[dict[str, Any]]` | 新しい作業場所を作る前に空きが下限を下回った |
| `Kept` | `domains/crossrefactor/workspace.py` | 新設 | `NamedTuple Kept(path: Path, reason: str)` | 外さずに残した worktree と理由 |
| `_add` | `domains/crossrefactor/workspace.py` | 変更 | `(repo: git.Git, path: Path, commit: str, pr: int) -> bool` | 作業場所を作ったら真、再開で作らなかったら偽を返す |
| `prepare` | `domains/crossrefactor/workspace.py` | 変更 | シグネチャは変えない | `work` が無い（新しく作る）ときだけ空きを確かめ、作った `work` にだけ依存物を共有する |
| `merged_roots` | `domains/crossrefactor/workspace.py` | 新設 | `(repo: git.Git) -> dict[int, list[Path]]` | このリポジトリの作業場所を、今の保存先と前のバージョンの保存先から PR ごとに集める |
| `removable_lock` | `domains/crossrefactor/workspace.py` | 新設 | `(raw: Optional[str], pr: int) -> bool` | lock の理由が、その PR の作業として NDF が掛けたもの（または lock が無い）か |
| `release_merged` | `domains/crossrefactor/workspace.py` | 新設 | `(repo: git.Git, root: Path, pr: int, head: str) -> list[Kept]` | PR のロックを持って呼び、`root` の下の worktree を `--force` を使わずに外す。`head` は GitHub が返す PR の最後のコミット（`Pull.head_sha`） |

- `prepare`
  - 事前条件: 呼び手は PR のロック（`hold_pr`）を持っている
  - 事後条件: `work` が無かったときは、`disk_space.check([root_of(...).parent, disk_space.db_dir(...)], ...)` に下回るものが無い。作った `work` には `uv_share.share_deps` を 1 回打ってある。`read/<ランタイム>` には打っていない
  - 副作用: 既存に加えて `uv sync` の子のプロセス。共有の警告は標準エラーへ 1 行（`⚠ 依存物を共有しなかった: …`）
- `merged_roots`
  - 事後条件: 今の保存先の `rf<数字>/` と、前のバージョンの保存先のうちこのリポジトリのものを、PR 番号ごとに並べる。今の保存先は `_dir_of(repo)` の直下である。前のバージョンの保存先は、`NDF_WORKTREE_BASE` が無ければ `_previous_dir(common)` の直下、あれば `_legacy_roots` である。名前が `rf<数字>` でないディレクトリとシンボリックリンクは入れない
  - 副作用: 保存先を用意する（`_dir_of` が `places.prepare` を呼ぶ）
- `removable_lock`
  - 事後条件: 次の表の「外してよい」の行だけが真である
- `release_merged`
  - 事前条件: 呼び手は PR のロックを持っている。PR はマージ済みである
  - 事後条件: `root` の下に登録のある worktree（`work`・`read/*`・`verify-*`）のうち、`Kept` に載らないものは登録もディレクトリも無い。`Kept` に載る worktree は、lock も中身も呼ぶ前と同じである。外した worktree の HEAD は、外す前に、ほかの参照から届くことを確かめてある（下の「HEAD が届く」）
  - HEAD が届く: HEAD は `git worktree list --porcelain` の `HEAD <コミット>` の値を使い、主のリポジトリで確かめる（ディレクトリが無い worktree でも登録の側に HEAD が残るため）。次のどちらかが成り立つこと。(a) `git merge-base --is-ancestor <HEAD> <head>` が成功する（HEAD が PR の最後のコミットと同じか、その祖先である）。(b) `git for-each-ref --contains <HEAD> --count=1 refs/remotes` の結果が空でない（リモート追跡ブランチのどれかが HEAD を含む）。ローカルのブランチは数えない。worktree 自身のブランチが HEAD を含むので、確かめにならないためである
  - 届くかを確かめる理由: `_add` はコミットを指定して作業場所を作るので、worktree は detached HEAD である。push していない作業のコミットがあっても `git status --porcelain` は空になる。`git worktree remove` は `--force` が無くてもこのコミットを守らず、外した後は reflog からしか戻せない。cross-refactoring の最終ゲートが `check_failed` で終わった作業場所が、これに当たりうる（決定 5 の C4）
  - 副作用: `git worktree list --porcelain`・`git status --porcelain`・`git merge-base --is-ancestor`・`git for-each-ref --contains`・`git worktree unlock`・`git worktree remove`（`--force` なし）・失敗したときの `git worktree lock --reason <元の理由>`

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `prepare` | 空きが下限を下回る | ディスクの残りが少ない | `Checked.low` | 止める（`DiskLow`。cli の `STOP_KINDS` で `infra_wait`） | `ndf refactor run` が `status: stopped`・`cause.kind: infra_wait`・`items` に `kind: disk` | 何も作らない。空きを戻して打ち直す |
| `prepare` | 下限の設定の形が違う | 設定の誤り | `FloorInvalid` | 止める（`STOP_KINDS` で `invalid`） | `cause.kind: invalid` | 設定を直して打ち直す |
| `prepare` | 依存物の共有に失敗する | `uv sync` の失敗 | `Shared.result` | 既定値で続ける | 標準エラーに 1 行 | テストのコマンドが `.venv` を作る |
| `release_merged` | 外してよくない lock | 利用者・ほかの作業の lock | `removable_lock` が偽 | 呼び出し元へ返す（`Kept`。I5） | `items` の `kept` と理由 | 人が `ndf refactor release --pr` で外せる |
| `release_merged` | 追跡しているファイルの変更・無視されない未追跡のファイル | 作業の残り | `git status --porcelain` が空でない | 呼び出し元へ返す（lock を外さずに `Kept`） | 同上 | 同上 |
| `release_merged` | push していないコミットがある | 最終ゲートで止まった作業・push の前に止まった作業 | HEAD が届かない（`head` の祖先でなく、どのリモート追跡ブランチにも含まれない。`head` のコミットが手元に無いときも届かないと数える） | 呼び出し元へ返す（lock を外さずに `Kept`、理由「push していないコミットがある」） | `items` の `kept` と理由 | 人が中身を確かめ、`ndf refactor release --pr` で外せる |
| `release_merged` | `git worktree remove` が拒む | 確かめた後に変更ができた・登録の不整合 | `git.GitError` | lock を元の理由で掛け直し、`Kept` で返す | 同上 | 次のクリーンアップで打ち直す |
| `release_merged` | lock を掛け直せない | git の失敗 | `git.GitError` | `Kept` の理由に「lock を掛け直せなかった」を足して返す | 同上 | 人が確かめる |
| `merged_roots` | 保存先を求められない | git の外・設定の誤り | `places.PlaceError` | 止める（既存の `STOP_KINDS` で `precondition`） | `cause.kind: precondition` | 直して打ち直す |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `removable_lock` | lock が無い（`raw` が None） | 真（変更があれば `git status` の確かめで残す） |
| `removable_lock` | `parse_holder(raw).key == worktree.lock_reason(launch_decide.SKILL, pr)`（`host`・`at` は問わない） | 真 |
| `removable_lock` | オーナーの無い前の形で、`raw == lock_reason(SKILL, pr)` | 真（`parse_holder` がキー全体を返すので上の行と同じ比較になる） |
| `removable_lock` | `ndf ` で始まるが工程か PR の番号が違う | 偽 |
| `removable_lock` | `ndf ` で始まらない・理由が空 | 偽 |
| `release_merged` | 外してよい lock があり、`git status` が空で、HEAD が届く | unlock → `git worktree remove` |
| `release_merged` | lock が無く、`git status` が空で、HEAD が届く | `git worktree remove` |
| `release_merged` | `git status` が空でない | 何もせず `Kept` |
| `release_merged` | `git status` が空で、HEAD が届かない | 何もせず `Kept`（理由「push していないコミットがある」） |
| `release_merged` | ディレクトリが無く、登録だけが残る | `git status` は打たない。登録の側の HEAD は残っていて、登録を消すとそのコミットへの参照も消えるので、HEAD が届くかは確かめる。`removable_lock` が真で HEAD が届けば unlock → `git worktree remove`、どちらかが偽なら `Kept`。`git worktree prune` は、ほかの worktree の登録にも及ぶので打たない |

`git worktree remove`（`--force` なし）の振る舞いは、2026-12-01 に git の一時のリポジトリで確かめた。ディレクトリが無い worktree の登録を消し、無視されたファイル（`.venv`）だけを持つ worktree を外す。無視されない未追跡のファイルを持つ worktree は拒む。

- 繰り返しの終わる条件: `root` の下の登録のある worktree を 1 回ずつ見て終える
- 計算量の注意: worktree 1 つにつき git の起動が 4〜6 回である。2026-12-01 に残っていた 81 個でも、1 回のクリーンアップで数百回の起動に収まる

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `release --merged` と、同じ PR の `refactor run`・`refactor release --pr` | 作業場所 `rf<PR>/` | PR のロック（`hold_pr`）を待たずに取る。取れなければ外さずに残す | 途中で止まっても、外した worktree は無く、残りは次の `--merged` が外す |
| 2 つのクリーンアップが同時に `--merged` | 同上 | 同上（片方だけがロックを取る） | 同上 |
| `release_merged` の確かめと削除の間に、別の処理が worktree を書く | worktree の中身 | `git worktree remove`（`--force` なし）が変更を見て拒む | lock を掛け直して残す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `DiskLow` | `final_gate.GateStopped`（停止理由の種類を持つ例外） | `crossrefactor/cli.py` の `main` を読んだ | 使えない。最終ゲートの止まりの例外で、`prepare` は最終ゲートの前に通る。`STOP_KINDS` の行で写す |
| `Kept` | `converge/worktree.Release`（外せたか・理由） | `core/converge/worktree.py` を読んだ | 使えない。外せたものも持つ型で、残したものだけを並べる返りに合わない |
| `release_merged` | `converge/worktree.release` | `core/converge/worktree.py` を読んだ。`ndf ` で始まる lock をすべて外し、`--force` を打つ | 使えない（決定 5） |
| `release_merged` | `local_gate._remove` | `local_gate.py` を読んだ。`--force` を打つ | 使えない |
| `release_merged` | `worktree.holder_of`・`parse_holder`・`lock_reason`・`dirty_tracked` | `core/converge/worktree.py` を読んだ | `holder_of` の元の理由（`_raw_lock`）と `parse_holder`・`lock_reason` を使う。`dirty_tracked` は無視されない未追跡のファイルを見ないので使わず、`git status --porcelain` を打つ |
| `merged_roots` | `_legacy_roots`・`_previous_dir`・`_dir_of`・`sweep_gate_logs` の集め方 | `workspace.py` を読んだ | `_legacy_roots`・`_previous_dir`・`_dir_of` を使う |
| `removable_lock` | `orphans` のホストの比較 | `core/converge/worktree.py` を読んだ | 使えない。ホストで見分けない（決定 5） |

### 単体テストの観点

テストは `tests/domains/crossrefactor/test_refactor_cli.py` に足し、一時のリポジトリに作業場所を作って確かめる。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `prepare` | 新しい作業場所 → `work` にだけ共有を打つ | 再開（`work` が在る）→ 空きを確かめず共有も打たない | 空きが下回る → `DiskLow` で何も作らない・設定の誤り → `invalid` |
| `removable_lock` | その PR の lock（今のホスト・別のホスト・オーナーの無い形）→ 真 | lock が無い → 真 | 別の PR の番号・別の工程・利用者の lock・空の理由 → 偽 |
| `release_merged` | 外してよい lock の worktree を `--force` なしで外す | `verify-*` も外す・HEAD が `head` と同じ → 外す・HEAD がリモート追跡ブランチだけに含まれる → 外す | 追跡しているファイルの変更・無視されない未追跡のファイル → lock を外さず残す・push していないコミットを持つ detached HEAD（`git status` は空）→ lock を外さず残す・`head` のコミットが手元に無く、リモート追跡ブランチにも無い → 残す・remove が拒む → lock を元の理由で掛け直して残す |
| `merged_roots` | 今の保存先と `.worktrees/.ndf/rf<PR>` の両方を集める | 作業場所が 1 つも無い → 空 | `rf` で始まるが数字でない名前 → 入れない |

## 手元の最終ゲート

満たす決定: 決定 1・9、受け入れ条件 1、不変条件 I7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `verify_tree` | `domains/crossrefactor/local_gate.py` | 変更 | シグネチャは変えない | 検証用の作業場所を作って lock を掛けた後に `uv_share.share_deps` を打つ。空きは確かめない |

- `verify_tree`
  - 副作用: 既存に加えて `uv sync` の子のプロセス。`Shared.warning()` があれば標準エラーへ 1 行

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `verify_tree` | 依存物の共有に失敗する | `uv sync` の失敗 | `Shared.result` | 既定値で続ける（決定 3） | 標準エラーに 1 行。最終ゲートの結果は変えない | テストのコマンドが `.venv` を作る |

### 単体テストの観点

テストは `tests/domains/crossrefactor/test_local_gate.py` に足す。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `verify_tree` | 作った作業場所に共有を 1 回打つ | 空きが下回っていても作る（確かめない） | 共有の失敗 → 標準エラーに出してテストへ進む |

## cross-refactoring のコマンド

満たす決定: 決定 4・5、受け入れ条件 5・6・7・8・9、不変条件 I5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_parser` | `domains/crossrefactor/cli.py` | 変更 | シグネチャは変えない | `release` は `--pr <番号>` と `--merged` のどちらか 1 つを必須で受ける（`add_mutually_exclusive_group(required=True)`）。`state` は今と同じ `--pr` 必須 |
| `_release` | `domains/crossrefactor/cli.py` | 変更 | シグネチャは変えない | `a.merged` なら `_release_merged` へ渡し、ほかは今と同じ |
| `_release_merged` | `domains/crossrefactor/cli.py` | 新設 | `(a: argparse.Namespace, hub: Optional[github.GitHub] = None) -> dict[str, Any]` | 作業場所を集め、PR の状態を 1 回で読み、マージ済みの PR の作業場所を片付ける |
| `_log_only` | `domains/crossrefactor/cli.py` | 新設 | `(repo: git.Git, root: Path, state: dict[str, Any]) -> None` | `root` の下に worktree が残らなければ、状態ファイルをログの記録だけにする |
| `_release_held` | `domains/crossrefactor/cli.py` | 変更 | シグネチャは変えない | 状態ファイルを書き換える処理を `_log_only` へ移す（振る舞いは変えない） |
| `STOP_KINDS` | `domains/crossrefactor/cli.py` | 変更 | 行 `((workspace.DiskLow,), "infra_wait")`・`((disk_space.FloorInvalid,), "invalid")` を、`ValueError` の行より前に足す | 空きの止まりを停止理由へ写す |

- `_release_merged`
  - 事後条件: 作業場所が 1 つも無ければ GitHub を読まずに `removed: 0`。ほかは、作業場所ごとに `items` が 1 件あり、`result` は次の表のどれかである。`metrics` は `removed`・`kept`
  - 副作用: GitHub の API（`GitHub.pulls` を 1 回。100 件ごとに 1 回）。PR のロックの取得。`release_merged`。`_log_only` による状態ファイルの書き換え。`workspace.sweep`（期限切れの最終ゲートのログ）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_release_merged` | PR の状態を読めない | GitHub の障害・上限 | `github.GitHubError` | 止める（既存の `STOP_KINDS` で `transient`）。何も消さない | `status: stopped`・`cause.kind: transient` | 次のクリーンアップで打ち直す |
| `_release_merged` | PR が無い（`pulls` が None） | 番号の誤り・別のリポジトリ | 返りの値 | 呼び出し元へ返す（`kept`、理由「PR を読めない」） | `items` の `kept` | 人が `--pr` で外せる |
| `_release_merged` | PR のロックを取れない | 同じ PR を別の実行が使っている | `hold_pr` が None | 呼び出し元へ返す（`kept`、理由 `held_elsewhere`） | `items` の `kept` | 次のクリーンアップで打ち直す |
| `_parser` | `--pr` と `--merged` を両方渡した・どちらも無い | 打ち方の誤り | argparse | 止める | 既存のとおり `invalid` の終了コード | 打ち直す |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_release_merged` | 作業場所が 1 つも無い | GitHub を読まずに `removed: 0`・`kept: 0` |
| `_release_merged` | PR が開いている | `result: open`（何もしない） |
| `_release_merged` | PR がマージせずに閉じている・読めない | `result: kept` と理由 |
| `_release_merged` | PR がマージ済み・ロックを取れない | `result: kept`・理由 `held_elsewhere` |
| `_release_merged` | PR がマージ済み・ロックを取れた・`Kept` が空（`release_merged` には `head` として PR の `head_sha` を渡す） | `result: removed`、`_log_only` |
| `_release_merged` | PR がマージ済み・ロックを取れた・`Kept` がある | `result: kept`・理由は `Kept` の並び |

- 繰り返しの終わる条件: 集めた作業場所を 1 回ずつ見て終える。1 つの PR に今と前の 2 か所があれば、ロックは場所ごとの親で取る（`hold_pr(root.parent, pr)`）
- 最終ゲートの記録（`check_failed` など）は条件に入れない（受け入れ条件 5・6）。記録を見ない代わりに、push していないコミットは `release_merged` の HEAD の確かめで残す

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_release_merged` | `items`: `{"kind": "workspace", "name": <作業場所のパス>, "pr": <番号>, "result": "removed" | "kept" | "open", "reason"?: <文>}`、`metrics`: `removed`・`kept`、`summary`: 「マージ済みの作業場所を片付けた（外した n 件・残した m 件）」 | 結果 JSON | GitHub のトークン |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_release_merged` | `GitHub.pulls`（番号の並びを 1 回のクエリで読む） | `adapters/github.py` を読んだ | 使う |
| `_release_merged` | `drive` の `hub` の作り方（`github.GitHub(work.remote_repo(), github.client())`） | `crossrefactor/drive.py` を読んだ | 同じ形で作る。テストは `hub` を渡す |
| `_log_only` | `_release_held` の中の状態ファイルの書き換え | `cli.py` を読んだ | 切り出して両方から使う |

### 単体テストの観点

テストは `tests/domains/crossrefactor/test_refactor_cli.py` に足す。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_release_merged` | マージ済みの作業場所を外し、状態ファイルがログの記録だけになる（最終ゲートの記録が空でも `check_failed` でも） | 作業場所が無い → GitHub を読まない・前のバージョンの保存先の作業場所も外す | 開いている・マージせずに閉じた・読めない PR → 残す・ロックを別のプロセスが持つ → 残す・GitHub の失敗 → `transient` で何も消さない |
| `_parser` | `--merged` だけ・`--pr` だけを受ける | — | 両方・どちらも無い → `invalid` |

## 工程「クリーンアップ」のプラン

満たす決定: 決定 4、受け入れ条件 5・7

`contracts/templates/merged.json` の `ndf worktree merged` のステップの後へ、ステップを 1 つ足す。打つのは `ndf refactor release --merged --work <メインディレクトリ>` である。この設計では、このステップの結果が `status: stopped`（`transient`）のとき、そのステップの失敗として記録し、マージの後のクリーンアップ全体は止めない。`ndf worktree merged` が済んだ後に打つので、このステップが失敗しても、PR の worktree の片付けは取り消されない。関数を持たないので、関数の仕様は無い。

## レーンの起動

満たす決定: 決定 8・9・10、受け入れ条件 11・12・14・15・17、不変条件 I2・I4・I6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `disk_waiting` | `progress/lane/machine.py` | 新設 | `(low: Sequence[disk_space.Reading], detail: str) -> dict[str, Any]` | 空きで待たせた起動の結果（`{"ok": False, "waiting": {"reason": "disk", "disks": [...]}, "detail": …}`） |
| `DISK` | `progress/lane/machine.py` | 新設 | 定数 `"disk"` | 待ちの理由 |
| `_disk_wait` | `progress/plan/run.py` | 新設 | `(spec: dict[str, Any], lane_name: str) -> Optional[dict[str, Any]]` | 行を始める起動の前に空きを確かめ、待たせるか止めるなら結果、起動してよければ None |
| `_append_run_log` | `progress/plan/run.py` | 新設 | `(spec: dict[str, Any], line: str) -> None` | 計画の記録の保存先の `run.log` へ 1 行足す（書けなければ標準エラーに出して続ける） |
| `_log_recovery` | `progress/plan/run.py` | 変更 | シグネチャは変えない | 書き込みを `_append_run_log` へ移す（振る舞いは変えない） |
| `launch_lane` | `progress/plan/run.py` | 変更 | シグネチャは変えない | `not act.continues` の枝で、`machine.admitted` の前に `_disk_wait` を通す |

- `_disk_wait`
  - 事後条件: 確かめるのは `places.resolve("worktrees", cwd)` と `disk_space.url_dir(spec["url"])` である。DB の確認先は、計画が開く DB（`_plan_conn` が開く記録済みの `spec["url"]`）の SQLite ファイルの親で、今の `NDF_PROGRESS_DB` や既定の保存先から選び直さない。起動の後に環境変数を変えて再開しても、計画が書き込む DB のファイルシステムで判断するためである（PostgreSQL なら確かめない）。下回れば `disk_waiting(low, low_summary(low, "レーン <名前> の起動を待つ"))`、設定の形が違えば `{"ok": False, "final": True, "detail": …}`、ほかは None
  - 副作用: 読めないディレクトリがあれば `run.log` に 1 行
- `launch_lane`
  - 事後条件: 止める手（`halt`）と続きの起動（`act.continues`。中止・回答の後・`/goal` の入れ直し・再開の指示）と `_retry_without_seat` は、空きを確かめずに今と同じに打つ（I4）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_disk_wait` | 空きが下限を下回る | ディスクの残りが少ない | `Checked.low` | 待たせる（`disk_waiting`。I2） | 計画の判断が `disk_low` を開く | 次の読み直しで確かめ直す |
| `_disk_wait` | 下限の設定の形が違う | 設定の誤り | `FloorInvalid` | 止める（`final: True`。I6） | 計画の判断が `launch_failed` を開く | `final` の失敗なので、設定を直してリクエストを閉じても、自動では起動し直さない。行の状態が変わるか、行が中止されるまで起動しない（既存の扱い。`run_decide.py` の冒頭の説明） |
| `_disk_wait` | 空きを読めない | 権限が無い | `Checked.unreadable` | 既定値で続ける（決定 8） | `run.log` に 1 行 | — |
| `_append_run_log` | `run.log` を書けない | 権限・保存先の誤り | `OSError`・`places.PlaceError` | 既定値で続ける | 標準エラーに 1 行 | — |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_disk_wait` | 「ndf lanes: ディスクの空きを読めない（<ディレクトリ>: <理由>）。確かめずにレーン <名前> を起動する」 | `run.log` | 無し |
| `disk_waiting` | `waiting.disks` の各要素 `{"name", "free_gib", "floor_gib"}` | 耐久ステップの結果 | 無し |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `DISK` | `RULE`・`LOCK`・`OBSERVE`（待ちの理由の定数） | `progress/lane/machine.py` を読んだ | 同じ並びに足す |
| `disk_waiting` | `machine.waiting` | `progress/lane/machine.py` を読んだ。本体がレーンの本数の項目を持ち、理由ごとの文の辞書を引く | 使えない。形を合わせて別に作る（`ok`・`waiting.reason`・`detail` の 3 つは同じ） |
| `_append_run_log` | `_log_recovery` の書き込み | `progress/plan/run.py` を読んだ | 切り出して両方から使う |
| `_disk_wait` | `disk_space.check`・`url_dir`・`low_summary` | この文書の「空きの確認」 | 使う |
| `_disk_wait` | `disk_space.db_dir` | `core/disk_space.py` を読んだ。今の環境変数か既定の保存先から URL を選ぶ | 使わない。計画が開く DB と食い違うことがある。URL からの解決だけを `url_dir` で共有する |

### 単体テストの観点

テストは `tests/progress/test_lane_machine.py`（`disk_waiting`）と `tests/progress/test_plan_run.py`（`launch_lane`）に足す。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `launch_lane` | 空きが下限以上 → 今と同じに `machine.admitted` を通る | 続きの起動・止める手 → 空きが下回っていても打つ | 下回る → `waiting.reason: disk`・設定の誤り → `final` の失敗・読めない → `run.log` に 1 行で起動する |
| `disk_waiting` | `waiting.disks` に GiB の値が入り、`detail` の数と同じ | — | — |

## 計画の判断

満たす決定: 決定 10、受け入れ条件 11・13、不変条件 I2・I3

この章の「手」は、計画の判断が返す次の操作（`Act`）である。読み直しとは、耐久ワークフローが計画の DB とレーンの状態を一定の間隔で読み、起動・知らせ・完了を決め直す 1 回のことである。「写し」は、読み直しで作る計画の状態の写し（`run_snapshot.py`）である。オーガナイザーは、並列開発の計画をまとめる conductor である。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `DISK_LOW` | `progress/plan/run_acts.py` | 新設 | 定数 `"disk_low"`（リクエストの種類と知らせのキーの両方） | 空きの知らせ |
| `CloseDisk` | `progress/plan/run_acts.py` | 新設 | `@dataclass(frozen=True) CloseDisk()` | 開いている `disk_low` を閉じる手 |
| `RunState` | `progress/plan/run_decide.py` | 変更 | 項目 `disk_waits: tuple[str, ...] = ()` を足す | この読み直しで空きのために待たせた起動のキー |
| `_disk_notice` | `progress/plan/run_decide.py` | 新設 | `(state: RunState, value: dict[str, Any]) -> RunState` | 空きで待たせた起動を `disk_waits` に足し、`disk_low` が開いておらず並べてもいなければ `Report` を `unreported` に並べる |
| `_disk_clear` | `progress/plan/run_decide.py` | 新設 | `(state: RunState, found: Sequence[Launch]) -> Optional[CloseDisk]` | `disk_low` を閉じるときなら手を返す |
| `_after_close_disk` | `progress/plan/run_decide.py` | 新設 | `(state: RunState, act: CloseDisk, value: Optional[bool], policy: Policy) -> loop.Next[Act, RunState]` | 写しの `reported` と `state.reported` から `disk_low` を外して次の手へ |
| `_after_launch` | `progress/plan/run_decide.py` | 変更 | シグネチャは変えない | 待ちの理由が `disk` なら `_disk_notice` を通す（失敗に数えないのは今と同じ） |
| `_after_observe` | `progress/plan/run_decide.py` | 変更 | シグネチャは変えない | 知らせ（`_reportable`）の後・起動の候補の前に `_disk_clear` を見る |
| `_before_end` | `progress/plan/run_decide.py` | 変更 | シグネチャは変えない | 計画を完了にする前に `_disk_clear` を見る。開いたリクエストが残る計画は完了しない（`run_decide` の既存の条件 I16）ため |
| `decide` | `progress/plan/run_decide.py` | 変更 | シグネチャは変えない | 読み直しで `disk_waits` を空にする。`_AFTER` に `CloseDisk: _after_close_disk` を足す |
| `NOTICE_FIELDS`・`NOTICE_REASONS` | `progress/plan/run.py` | 変更 | `DISK_LOW: "disk"`・`DISK_LOW: "ディスクの空きが下限を下回り、レーンの起動を待たせている"` | `disk_low` のリクエストの中身と理由 |
| `write_close_disk` | `progress/plan/run.py` | 新設 | `(conn: Any, plan_id: str) -> bool | None` | 開いている `disk_low` のリクエストを閉じる。計画が動いていない・開いていなければ None |
| `close_disk_low` | `progress/plan/run.py` | 新設 | `@durable.step (spec: dict[str, Any]) -> bool | None` | `write_close_disk` の耐久ステップ。`_REQUEST_STEPS` に `CloseDisk` で足す |

- `_disk_notice`
  - 事後条件: `DISK_LOW` が写しの `reported`・`state.reported`・`unreported` の `Report.key` のどれにも無ければ、`Report("", DISK_LOW, value["detail"], DISK_LOW, (("disks", value["waiting"]["disks"]),))` が `unreported` の末尾にある。読み直し 1 回に 1 件までで、開いている間は足さない
  - `state.reported` も見る理由: 既存の `_after_report` は、書いたキーを `unreported` から外して `state.reported` にだけ足し、写しの `reported` は次の読み直しまで変わらない。写しと `unreported` だけを見ると、同じ読み直しで行 A が空きで待って `disk_low` を書いた後に、行 B が空きで待つと 2 件目を書く（`_relist_notice` が `state.noticed` を見るのと同じ考え方）
- `_disk_clear`
  - 事後条件: 次の 4 つがそろうときだけ `CloseDisk()` を返す。(0) 写しの `state` が `WATCHED_STATES`（`RUNNING`・`PAUSED`）にある (1) `DISK_LOW` が写しの `reported` にある (2) `state.disk_waits` が空 (3) `found` に行を始める起動（止める手でも続きの起動でもない手）が残っていない。つまり、計画が動いていて、この読み直しの行を始める起動をすべて打ち終え、どれも空きで待たされなかったか、起動する行が無い
  - (0) を置く理由: `write_close_disk` は計画が `WATCHED_STATES` でなければ書かずに None を返し、`_after_close_disk` は写しから外して読み直しに任せる。一方、既存の `snapshot_of` は、これまでどおり（この設計では変えない）計画の状態によらず開いているリクエストを写しの `reported` に載せる。(0) が無いと、`disk_low` を開いたまま中止（`CANCELLED`）した計画で、読み直し → `CloseDisk` → None → 読み直しが待たずに繰り返し、計画を進める耐久ワークフローが終わらない
- `write_close_disk`
  - 事後条件: `view.open_requests()` のうち `body["kind"] == DISK_LOW` のものをすべて閉じる（`table.close_request`、理由「ディスクの空きが下限以上に戻った」）。`delivery.watched_open` と同じく、計画が `WATCHED_STATES` でなければ書かない
  - 副作用: 計画のステートマシンへ事象を書く

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `write_close_disk` | 計画が動いていない・区切りで止めた計画でない | 終わった計画のステートマシンへは事象を書けない | `lane.read_plan` の状態 | 呼び出し元へ返す（None） | 無し | — |
| `_disk_clear` | 計画が動いていない（中止・完了など） | `disk_low` を開いたまま計画を止めた | 写しの `state` が `WATCHED_STATES` に無い | 閉じる手を出さない（None）。閉じても `write_close_disk` が書けず、読み直しとの間で繰り返すため | 無し | — |
| `close_disk_low` | リクエストが既に閉じている・読み直しの後に計画が止まった | 写しが古い・オーガナイザーが閉じた | `write_close_disk` が None | 呼び出し元へ返す。`_after_close_disk` は写しから外して読み直しに任せる。次の読み直しでは、閉じていれば写しに載らず、計画が止まっていれば `_disk_clear` の (0) で手を出さないので、繰り返さない | 無し | 次の読み直しで写しを作り直す |
| `report`（既存） | `disk_low` を書けない | 計画が終わっている | `write_report` が None | 既存の `_after_report` のとおり読み直す | 無し | — |
| `_disk_notice` | オーガナイザーが `disk_low` を手で閉じた | 人の操作 | 写しの `reported` から消える（`_reopen_closed`） | 空きの待ちが続けば、次の読み直しで開き直す（I3） | 新しい `disk_low` | — |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_after_launch` | 結果が `waiting.reason: disk` | `tried` と `disk_waits` に足し、`_disk_notice`。失敗にも起動にも数えない |
| `_after_launch` | 待ちの理由（`waiting.reason`）が `disk` 以外 | 今と同じ（`tried` に足すだけ） |
| `_after_observe` | 計画が動いている・`disk_low` が開いている・この読み直しで空きの待ちが無い・行を始める候補が残らない | `CloseDisk` |
| `_after_observe`・`_before_end` | 計画が動いていない（`WATCHED_STATES` に無い）・`disk_low` が開いている | `CloseDisk` を出さない |
| `_after_observe` | `disk_low` が開いている・行を始める候補が残る | 候補を先に打つ（閉じるかは打ち終えてから決める） |
| `_before_end` | 計画の全行が終わり、`disk_low` が開いている | `CloseDisk` を完了より先に打つ |
| `decide`（Observe の後） | 読み直した | `disk_waits=()`（`tried=()` と同じ所） |

- 繰り返しの終わる条件: `CloseDisk` の後は `_after_close_disk` が写しから `DISK_LOW` を外すので、同じ読み直しで 2 回打たない
- 計算量の注意: `found` を 1 回なめるだけである

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `report`（`disk_low`） | 中身 `{"lane": "", "kind": "disk_low", "disk": "disk_low", "detail": <GiB の文>, "disks": [...]}` | 計画のステートマシンのリクエスト | 無し |
| `close_disk_low` | 閉じた理由「ディスクの空きが下限以上に戻った」 | 計画のステートマシンの事象 | 無し |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `DISK_LOW` | `LAUNCH_FAILED`・`LANE_STALLED`・`HALT_FAILED` の並び | `run_acts.py` を読んだ | 同じ所に足す |
| `_after_close_disk` | `_after_withdraw`（写しから閉じたリクエストを外す） | `run_decide.py` を読んだ | 形を倣う。外す先が `stall_requests` でなく `reported` なので別の関数にする |
| `write_close_disk` | `withdraw_report`・`delivery.watched_open` | `run.py` を読んだ | `watched_open` の計画の状態の確かめを倣い、`table.close_request` を使う |
| `close_disk_low` | `withdraw`（耐久ステップ） | `run.py` を読んだ | 形を倣う |
| `CloseDisk` | `Withdraw`・`withdraw_report` | `run_acts.py`・`run.py` を読んだ。`Withdraw` はリクエストのキーを写しから受け取る（止まりの知らせだけが写しにキーを載せる） | 使えない。`disk_low` のキーを写しに載せるには写しの形（`run_snapshot.py`）を変えることになる。代わりに、ステップの中で開いているリクエストを種類で引いて閉じる |
| `_disk_notice` | `Report`・`write_report`・`NOTICE_FIELDS` による `reported` の作り方 | `run.py` の `snapshot_of` を読んだ | 使う。`NOTICE_FIELDS` に足せば、開いている `disk_low` が写しの `reported` に `"disk_low"` で載る |
| `_disk_clear` | `_withdrawable` | `run_decide.py` を読んだ。止まりのキーの消失で閉じる | 使えない。条件が起動の結果から来る |

### 単体テストの観点

テストは `tests/progress/test_plan_run.py`（判断）と `tests/progress/test_plan_run_stall.py`（リクエストの書き込みと閉じ）に足す。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_after_launch`・`_disk_notice` | 空きの待ち → 失敗に数えず、`disk_low` を 1 件だけ並べる | 同じ読み直しで 2 つの起動が空きで待つ → 1 件・次の読み直しでも待つ → 開き直さない | オーガナイザーが閉じた後も待つ → 開き直す |
| `_disk_clear` | 空きが戻り起動できた読み直し → `CloseDisk` | 起動する行が無くなった → `CloseDisk`・候補が残る → まだ返さない | 同じ読み直しで 1 つでも空きで待つ → 返さない・中止した計画で `disk_low` が開いている → 返さない |
| `_before_end` | 全行が終わり `disk_low` が開いている → 閉じてから完了 | — | 閉じる条件を消すと完了しないことをテストが捉える |
| `close_disk_low` | 開いている `disk_low` を閉じる | 開いていない → None | 計画が終わっている → None |

## 設定と表

満たす決定: 決定 2・6・7・11・12、受け入れ条件 16・17

設定・表・スキーマの値の変更で、関数を持たない。中身は次のとおりである。`limits.py` の 1 か所だけが関数の粒度の変更で、方針の型に項目を足す。

| ファイル | 変える中身 |
| --- | --- |
| `contracts/schemas/ndf-settings/worktree.schema.json` | 最上位に `disk`（`$ref: #/$defs/disk`）を足し、`deps.properties` に `uv_sync_args`（`$ref: #/$defs/uv_sync_args`）を足す。`$defs.disk` は `{"type": "object", "additionalProperties": false, "properties": {"free_floor_gib": {"type": "number", "minimum": 0}}}`、`$defs.uv_sync_args` は文字列の並び。`disk_space.worktree_setting` がこの `$defs` で値を確かめる |
| `contracts/domains/ndf-files.json` | 行 `worktree` の `keys` と `main_keys` に `disk` を足す（PR の変更で下限を動かせないよう、メインディレクトリから読む） |
| `contracts/domains/locations.json` | 行 `{"id": "uv-cache", "root": "main", "path": ".ndf/var/uv-cache", "tracked": false, "class": "machine", "ignored_by": "ndf-var"}` |
| `contracts/limits/worktree.disk-floor.json` | `ratio: 0.1`・`min_gib: 5`・`max_gib: 20`・`read_by: ["ndf.core.disk_space"]` |
| `contracts/limits/worktree.uv-share.json` | `seconds: 600`・`read_by: ["ndf.core.uv_share"]` |
| `contracts/schemas/limits.schema.json` | `min_gib`・`max_gib`（`{"type": "number", "minimum": 0}`、説明「空きの下限の最小・最大の GiB（worktree.disk-floor）」） |
| `src/ndf/contracts/limits.py` | `Policy` に `min_gib: Optional[float] = None`・`max_gib: Optional[float] = None` を足す。`VALUE_KEYS` は型から作るので、`limits.value(name, "min_gib")` で引ける |
| `contracts/causes/infra_wait.json` | 意味に「ディスクの空きが下限を下回った（worktree の作成・cross-refactoring の作業場所）」を足す。打ち直しの回数と間隔は変えない |
| `contracts/schemas/io/worktree.result.schema.json` | `items` に `kind: disk`（`name`・`free_gib`・`floor_gib`・`result: low | ok`）と `kind: uv_share`（`name`・`result: prepared | skipped | failed`・`detail`） |
| `contracts/schemas/io/refactor.args.schema.json` | `release` の `--merged`（`--pr` と排他） |
| `contracts/schemas/io/refactor.result.schema.json` | `items` に `kind: workspace`（`name`・`pr`・`result: removed | kept | open`・`reason`）、`metrics` に `removed` |
| `src/ndf/checks/children.json` | PL1 の `packages` に `ndf.core.disk_space`・`ndf.core.uv_share`（設計書の「子の表の変更」） |
| `.ndf/worktree.json`（このリポジトリ） | `deps.uv_sync_args: ["--all-extras"]` |

テストは、既存の契約の検査（`spec-decl`・上限の表の検査・規則 `child-deps`）が CI で縛る。`limits.py` は `tests/core/test_disk_space.py` の `floor_gib` の境界値が通ることで確かめる。

## 手順書

満たす決定: 決定 4・10・11、受け入れ条件 5・11・13

関数を持たない。書く場所と中身は、設計書の構成要素の表（手順書の行）にある。`parallel.md` には次の 2 つを書く。`disk_low` への対処（空きを戻す → 計画は次の読み直しで起動してリクエストを閉じる）と、`infra_wait` を使い切ったスプリントの工程の打ち直し（決定 11）である。`merged` の手順書には `ndf refactor release --merged` の 1 行を足す。
