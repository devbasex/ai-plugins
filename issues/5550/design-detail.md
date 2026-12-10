# 読むだけの処理の排他と、耐久ワークフローの失敗からの続け方の詳細設計（#5550）

元の設計書: [design.md](./design.md)。この文書は、設計書の構成要素をファイルと関数の粒度へ下ろす。決定の理由は設計書の番号で指し、詳細設計で新たに決めたことだけ理由を書く。

この設計では、新設する関数が 2 つ以上あり、既存の関数のシグネチャも変わるので、別ファイルにする（設計書には「どこを変えるか」の節を置かない）。この文書の現在形は、この設計で作る形を指す。今の形は「これまで」と書く。

## モジュールマップ

触るファイルだけを示す（`*` は新設）。テストのファイルは設計書の「設計の結果」にあり、ここでは書かない。

```text
plugins/ndf/
├── contracts/
│   ├── causes/workflow_failed.json            （新設の種類）
│   ├── limits/cause.store-busy.json           （read_by に ndf.core.durable を足す）
│   ├── limits/plan.keep-succeed.json          *
│   └── workflow/progress.json                 （plan_resumed を足す）
├── skills/development-workflow/references/parallel.md
└── src/ndf/
    ├── core/durable.py                        耐久の層（DBOS を import する唯一のファイル）
    └── progress/
        ├── store.py                           読み取りのエントリポイント
        ├── run.py・run_view.py                ndf progress wait
        └── plan/
            ├── __init__.py                    start_plan・plan_resumed
            ├── cli.py・cli_parser.py          ndf lanes のコマンド
            ├── wait.py                        ndf lanes wait の待ち
            ├── deliver.py                     返送の受け取りの判定
            ├── run.py                         耐久ワークフローと advance
            ├── run_failed.py                  *  失敗の記録の判定（純粋な関数）
            ├── keep.py・keep_decide.py        見守りプロセス
```

依存の向き: `plan/cli.py` → `plan/keep.py`・`plan/run.py`・`plan/wait.py` → `plan/run_failed.py`・`plan/keep_decide.py` → `core/durable.py`・`progress/store.py`。`core/durable.py` は `progress` を import しない（これまでと同じ）。`run_failed.py` と `keep_decide.py` は DB もファイルも読まない純粋な関数だけを持つ。循環は無い。

分け方の理由: 失敗の記録の判定（一時的か・fork してよいか）は、`run_failed.py` に分ける。これまでの `run.py` は 969 行で分岐が多く、この判定は `run_decide.py`・`keep_decide.py` と同じく純粋な関数で表の形に書けるためである。同じ理由で、受け取りの記録の判定を `deliver.py` の 1 関数にまとめるので、`deliver.py` も足す（Value 11）。この判定は、`close_delivered` と `deliver` と失敗の記録の判定の 3 か所が同じ条件を使う。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/progress/store.py` | 変更 | 読むだけの処理のエントリポイントと、待ちの中の混雑の吸収を持つ | `store_deadline` | モジュール | `read`（新設）・`read_or_defer`（新設）・`_read_version`（変更） |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | 変更 | 読むだけの 3 つの読みを `read` へ移し、`start` の後に見守りプロセスを起動し、`workflow_failed` を結果へ変える | `store`・`keep`・`run`・`run_failed` | モジュール | `_cmd_status`・`_cmd_wait`・`_ensure_keeper`・`_cmd_create`・`_detach_keep`・`_cmd_keep`（変更）。`_STOPPED`・`STOPPABLE` に `run_failed.RunStopped` を足す |
| `plugins/ndf/src/ndf/progress/plan/cli_parser.py` | 変更 | `keep` に `--succeed` を足す | なし | モジュール | `parser`（引数を足すだけ。名前だけ置く） |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | `start` が `plan_resumed` を書き、知らせを閉じたかを返す | `lane`・`model` | モジュール | `start_plan`・`start_from`・`resume_plan`（変更）、`resumed_after`（新設） |
| `plugins/ndf/contracts/workflow/progress.json` | 変更 | イベント `plan_resumed` を足す | なし | 設定 | 行を 1 つ足す |
| `plugins/ndf/src/ndf/progress/plan/wait.py` | 変更 | `ndf lanes wait` の待ちが、上限の秒の中の混雑を吸収する | `store` | モジュール | `wait`（変更） |
| `plugins/ndf/src/ndf/progress/run.py` | 変更 | `ndf progress wait` の読み直しを `read` へ移し、混雑を吸収する | `store` | モジュール | `wait`（変更） |
| `plugins/ndf/src/ndf/progress/run_view.py` | 変更 | フェーズの境の読みを `read` へ移す | `store` | モジュール | `peek_phase`（変更） |
| `plugins/ndf/src/ndf/core/durable.py` | 変更 | 止まりの種類を指定したリトライ・失敗の読み・fork を持つ | DBOS・`contracts.causes` | モジュール | `retrying_step`・`retrying_names`・`failure`・`fork`（新設）、`Failure`（型・新設）、`_Deferred.bind`（変更） |
| `plugins/ndf/src/ndf/progress/plan/deliver.py` | 変更 | 受け取りの記録の有無を 1 か所で判定する | `lane` | モジュール | `received`（新設）、`close_delivered`（`received` を使う。振る舞いは同じ） |
| `plugins/ndf/src/ndf/progress/plan/run.py` | 変更 | 耐久ステップのリトライと、`deliver` の分割と、`advance` の失敗の扱い | `durable`・`store`・`run_failed`・`deliver` | モジュール | `deliver`・`_delivered`・`advance`（変更）、`record_delivery`（新設）、12 個のステップの装飾（名前だけ） |
| `plugins/ndf/src/ndf/progress/plan/run_failed.py` | 新設 | 失敗の記録を、fork するか・人へ戻すかに判定し、結果の要約を組む | `durable`・`store`・`lane`・`causes` | モジュール | `judge`・`needs_pending`・`failure_of`・`RunStopped`（型）・`unreceived`（新設） |
| `plugins/ndf/src/ndf/progress/plan/keep.py` | 変更 | 子の止まりの種類と失敗の要約を読み、知らせを書き、`--succeed` を扱う | `keep_decide`・`plan` | モジュール | `_read_outcome`・`_open_run_down`・`_hand_give_up`・`detach`・`run`・`_Keeper`（変更）、`hold_lock_until`（新設） |
| `plugins/ndf/src/ndf/progress/plan/keep_decide.py` | 変更 | 止まりの種類で、すぐ諦めるかを決める | なし | モジュール | `Seen`・`_exited`（変更）、`cause_of`（新設） |
| `plugins/ndf/contracts/causes/workflow_failed.json` | 新設 | 止まりの種類 `workflow_failed` | なし | 設定 | — |
| `plugins/ndf/contracts/limits/plan.keep-succeed.json` | 新設 | `--succeed` が排他を待つ上限と間隔 | なし | 設定 | — |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 変更 | 知らせ `run_down` の原因ごとの対応 | なし | 文書 | — |

## 読み取りのエントリポイントと、待ちの中の混雑（`store.py`・`plan/cli.py`・`plan/wait.py`・`run.py`・`run_view.py`）

満たす決定: 決定 1・2、受け入れ条件 1〜5・12

分け方の理由: 分岐（SQLite なら `read_within`、PostgreSQL なら `transaction`）は `store.read` の 1 か所に置く。5 つの経路のそれぞれに同じ分岐を書かずに済むようにするためである（決定 1）。待ちの 2 か所（`wait.wait` と `progress.run.wait`）の判定も、`store.read_or_defer` の 1 つにする。「期限の前なら読み直し、期限の後なら外へ出す」を 2 か所で同じにするためである。期限の値は `progress.busy-timeout`（決定 1）で、新しい定数は作らない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `read` | `progress/store.py` | 新設 | `read(store: Store, body: Callable[[sa.Connection], T]) -> T` | SQLite の `store` なら排他を取らずに読み、PostgreSQL なら今の `transaction` で読む |
| `read_or_defer` | `progress/store.py` | 新設 | `read_or_defer(call: Callable[[], T], final: bool) -> T \| None` | `call()` の `StoreBusy` を、`final` が偽なら None（この回は読めなかった）にし、真なら外へ出す |
| `_read_version` | `progress/store.py` | 変更 | `_read_version(engine: sa.Engine) -> Optional[int]`（変えない） | 接続に `READ_ONLY` を付けて読み、`BEGIN IMMEDIATE` を打たない |
| `wait` | `progress/plan/wait.py` | 変更 | 変えない | 読み直しの `StoreBusy` を上限の秒の前なら間隔の後の読み直しへ回す |
| `wait` | `progress/run.py` | 変更 | 変えない | `is_live` の読みを同じく吸収する |

- `read`
  - 事前条件: `store` は `open_store` か `open_existing` で開いたもの
  - 事後条件: SQLite のとき、別の接続が `BEGIN IMMEDIATE` を持っていても `body` が動く。`body` が書いても残らない（読み取り専用の接続）。PostgreSQL のとき、`transaction` と同じ接続・同じ失敗の形（`StoreUnreachable` など）になる
  - 副作用: SQLite は `time.monotonic() + limits.seconds("progress.busy-timeout")` を期限として `read_within` を呼ぶ。期限を超えれば `StoreBusy`
- `read_or_defer`
  - 事後条件: `StoreBusy` 以外の例外は何も変えずに外へ出す

`read` を呼ぶ経路は次の 5 つである。

1. `plan/cli.py` の `_cmd_status`
2. `plan/cli.py` の `_cmd_wait` の `read`
3. `plan/cli.py` の `_ensure_keeper`
4. `progress/run.py` の `wait` と `run_view.peek_phase`
5. `plan/run.py` の `advance` の冒頭

どれも `store.transaction(st)` を `store.read(st, lambda conn: ...)` に置き換えるだけなので、関数の仕様には書かない。`_cmd_status` の `read` は、これまでの `with store.transaction(st) as conn:` の中身（`_pid`・`lane.read_view`）を `body` にする。`ndf progress wait` が Redmine のチケットを書き戻す経路は `read` の後に `transaction` を開くので、変えない。

`wait.wait` と `progress.run.wait` は、ループの先頭の読みを `read_or_defer(read, clock() >= deadline)` で包む。None なら `sleep(interval)` の後にもう 1 回回る。`wait.wait` では、None の回は `keeper_step` を呼ばず `flag` も変えない。`progress.run.wait` のループを抜けた後の `read`・`peek_phase` は包まない。待ちはもう終わっていて、ここで読めなければ呼んだ側へ `store_busy` を返すのがこれまでの扱いである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read` | 期限（30 秒）を超えても読めない | 書き込みの排他と別に、WAL のチェックポイントなどで読みも待たされた（まれ。STD2） | `read_within` の `_within_deadline` | 呼び出し元へ返す（`StoreBusy`） | `store_busy`・終了コード 75（これまでと同じ） | 何も書かないので打ち直せる |
| `read`（PostgreSQL） | 接続の時間切れ・取り消し | DB へ繋げない | `transaction` の `_translated` | 呼び出し元へ返す（`StoreUnreachable`） | `store_unreachable`（これまでと同じ） | 打ち直せる |
| `read_or_defer` | 上限の秒より前の `StoreBusy` | 一時的な混雑 | 呼び出し元のループ | 既定値で続ける（None を返し、間隔の後に読み直す） | 出力なし | 読み直しが繰り返せる |
| `read_or_defer` | 上限の秒を過ぎた後の `StoreBusy` | 混雑が上限より長く続いた | 同上 | 呼び出し元へ返す | `store_busy`・終了コード 75（これまでと同じ） | 待ち直せる |
| `_read_version` | `READ_ONLY` の接続で `BEGIN` が失敗 | DB が壊れている・開けない | `open_store` の `_translated` | 呼び出し元へ返す（これまでと同じ失敗の形） | これまでと同じ | これまでと同じ |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `read` | `store.path` が SQLite（`sqlite_path(url)` が None でない） | `read_within(store, body, monotonic() + 30 秒)` |
| `read` | PostgreSQL | `with transaction(store) as conn: return body(conn)` |
| `read_or_defer` | `StoreBusy` が起きない | `call()` の戻り値 |
| `read_or_defer` | `StoreBusy`・`final` が偽 | None |
| `read_or_defer` | `StoreBusy`・`final` が真 | 例外をそのまま外へ出す |

`--timeout 0` の `ndf progress wait` は、期限が今なので `final` が最初から真になり、吸収しない（決定 2 の代償）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read` | `store.read_within`・`store.transaction` | `grep -n "def read_within\|def transaction" progress/store.py`。`read_within` の本体を読んだ | 使う。新しい読み取りは作らず、2 つを呼び分ける関数だけを足す（決定 1） |
| `read_or_defer` | `StoreBusy` を受ける既存の処理 | `grep -rn "except .*StoreBusy" progress/`（`touches.py` が 3 か所、`recover.py` が 1 か所） | 使えない。4 か所とも、記録を残して例外を出し直す・記録だけを返す処理で、待ちの読み直しへ回す処理は無い |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read` | SQLite で、別の接続が `BEGIN IMMEDIATE` を持ったまま `body` の結果が返る。PostgreSQL の `Store` では `transaction` を通る（接続の関数を差し替える） | 期限の秒は `progress.busy-timeout`。`body` が書こうとしても残らない | PostgreSQL で接続の時間切れを起こすと `StoreUnreachable`（`store_busy` にならない） |
| `read_or_defer` | 例外が無ければ戻り値 | `final` が偽・真の両方で `StoreBusy` を起こす | `StoreBusy` 以外の例外は両方の場合で外へ出る |
| `wait`（plan） | 1 回目の読みが `StoreBusy`・2 回目で待つ先が解け、通常の結果が返る | 上限の秒を過ぎた後の読みが `StoreBusy` なら `store_busy` で終わる。`StoreBusy` の回は `keeper_step` に渡さない | — |
| `wait`（run） | 同じく 1 回の `StoreBusy` を吸収して通常の結果が返る | `timeout` が 0 のときは吸収しない | — |
| `_read_version` | 別の接続が `BEGIN IMMEDIATE` を持ったまま表のバージョンを読める（SQLite の実行の記録に `BEGIN IMMEDIATE` が残らない） | — | — |

## 耐久の層（`core/durable.py`）

満たす決定: 決定 3・4、受け入れ条件 6・7・9、不変条件 I1〜I3

分け方の理由: DBOS を import するのは `durable.py` だけにする（文脈と制約）。そのため、リトライの付け方・失敗の読み・fork の 3 つは、`progress` の型（`StoreBusy`）を import せず、例外の属性 `kind`（止まりの種類の名前）だけで例外を選ぶ。`failure` は DBOS の型をそのまま返さず、`progress` が読める単純な値 `Failure` を返す。リトライを付けたステップの名前の一覧は `retrying_step` が登録し、`run_failed` が `retrying_names` で読む。決定 3 の表のステップ名を `run_failed.py` に書き写して持つと、片方だけ直される（Value 11）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `retrying_step` | `core/durable.py` | 新設 | `retrying_step(kind: str) -> Callable[[Callable[..., R]], Callable[..., R]]` | 止まりの種類 `kind` の例外だけをリトライする耐久ステップにするデコレータを返す |
| `retrying_names` | `core/durable.py` | 新設 | `retrying_names(kind: str) -> frozenset[str]` | `retrying_step(kind)` を付けたステップの名前の一覧を返す |
| `Failure` | `core/durable.py` | 新設（型） | 下の「内部のデータと定数」 | 失敗した実行の記録の要約を持つ値 |
| `failure` | `core/durable.py` | 新設 | `failure(workflow_id: str) -> Failure \| None` | `ERROR` の実行から、失敗したステップと例外の要約を読む |
| `fork` | `core/durable.py` | 新設 | `fork(workflow_id: str, start_step: int, new_id: str) -> Any` | 実行 `workflow_id` を `start_step` から、ID `new_id` の新しい実行へ流し直し、結果を返す |
| `_Deferred.bind` | `core/durable.py` | 変更 | `bind(self) -> None`（変えない） | `retry` が None でなければ、`DBOS.step` にリトライの引数（`retries_allowed`・`interval_seconds`・`max_attempts`・`backoff_rate`・`should_retry`）を渡して当てる |

- `retrying_step`
  - 事前条件: `kind` は `contracts/causes/` の種類で、`retry` が上限の表を指す（`causes.policy_of(kind)` が値を返す）
  - 事後条件: 例外の属性 `kind` が `kind` のときだけ、最大 `attempts` 回まで、`interval` 秒から `factor` 倍に間隔を広げて流し直す。それ以外の例外（属性 `kind` を持たない例外を含む）は 1 回で投げる。上限を超えれば DBOS が `DBOSMaxStepRetriesExceeded`（中の例外の並びを持つ）を記録する
  - 副作用: `_deferred` と `_retrying`（種類 → ステップの名前の集合）へ登録する。値は DBOS を起動するとき（`_load` の `bind`）に読み、デコレートした時点では読まない
- `failure`
  - 事前条件: DBOS を起動した後（`session` の中）で呼ぶ
  - 事後条件: 状態が `ERROR` でなければ None。ステップの記録が 1 つも無い `ERROR` は `function_id` を None にして返す（呼び手は fork せず最初から始める）。ステップの記録があれば、`function_id` が最大のステップを失敗したステップとして扱い、その例外があれば `function_id` を、無ければ `function_id + 1` を起点にする（設計書の「処理の流れ」）
  - 副作用: `DBOS.get_workflow_status` と `DBOS.list_workflow_steps(load_output=False)` を読む。DBOS の表を書かない
- `fork`
  - 事前条件: DBOS を起動した後で呼ぶ。`new_id` の実行が無い（有無の確かめは呼び手が行う。不変条件 I2）
  - 事後条件: 元の実行の記録は変わらない（I1）。`start_step` より前のステップの記録は新しい実行へ写され、流れ直さない（I3）
  - 副作用: `SetWorkflowID(new_id)` の中で `DBOS.fork_workflow(workflow_id, start_step)` を呼び、新しい実行が終わるまで待つ

`retrying_names` を別の関数にしたのは、判定が「ステップの名前を知る」ことだけを必要とし、DBOS の起動を要らないからである。デコレートした時点で登録するので、モジュールを import すれば揃う。DBOS のステップの名前は関数の `__qualname__`（DBOS の `function_name`）である。モジュール直下の関数なら関数名と同じなので、`retrying_step` は `fn.__qualname__` を登録する。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `retrying_step` | `kind` の上限の表が無い・`attempts` が無い | 契約の誤り | `bind`（DBOS の起動時） | 止める（`ContractError`。`causes` の読みが投げる） | `ndf` の契約の検査も落とす | 直して打ち直す |
| `failure` | `ERROR` なのに失敗した例外が読めない | 記録の例外を戻せない（serializer の差） | `list_workflow_steps` | 既定値で続ける（`error_type` を `"unknown"`、`kind` を None にし、コードの例外として扱わせる） | 出力なし | 読み直せる |
| `failure` | 記録が無い・`ERROR` でない | 呼び手の取り違え | 先頭の状態の確かめ | None を返す | 出力なし | — |
| `fork` | 起点の記録が無い・DBOS の失敗 | 記録が消えた・DB の混雑 | `DBOS.fork_workflow` | 呼び出し元へ返す | 呼び手が `advance` の失敗として判定する（下の `advance`） | 同じ `new_id` で打ち直すと、既にある実行を待つ（呼び手が `status` で確かめる） |
| `fork` | 新しい実行が例外で終わる | ステップの失敗 | 結果の取得 | 呼び出し元へ返す | 同上 | 同上 |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `failure` | 状態が `ERROR` でない | None |
| `failure` | `ERROR`・ステップの記録が無い | `function_id` が None |
| `failure` | `ERROR`・最後のステップに例外がある | `function_id` はそのステップの番号、`step` はその名前 |
| `failure` | `ERROR`・最後のステップに例外が無い | `function_id` は最後の番号 + 1、`step` は空の文字列 |
| `failure` | 例外が `DBOSMaxStepRetriesExceeded` | `retried` を真にし、中の例外の並び（`errors`）から `error_type` を最後の例外の型の名前、`kind` を全部の `kind` が同じときだけその値（食い違えば None）にする |
| `failure` | 例外がそれ以外 | `retried` を偽、`error_type` を型の名前、`kind` を属性 `kind`（無ければ None） |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Failure` | 型（frozen の dataclass） | `core/durable.py` | `workflow_id: str`・`function_id: int \| None`（fork の起点）・`step: str`・`error_type: str`・`kind: str \| None`・`retried: bool`・`failed_at: datetime \| None`（DBOS の `updated_at`。UTC） |
| `_retrying` | 登録簿（種類 → ステップ名の集合） | `core/durable.py` | 空。`retrying_step` が足す |
| リトライの回数・間隔・倍率 | 設定値 | `contracts/limits/cause.store-busy.json`（`attempts` 3・`interval` 30・`factor` 2） | 変えない。`read_by` に `ndf.core.durable` を足す。DBOS の `max_attempts` に `attempts` を、`interval_seconds` に `interval` を、`backoff_rate` に `factor` を渡す。`max_interval` は DBOS が持たないので渡さない（決定 3 の代償） |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `failure`・`fork` | 出さない（呼び手が結果 JSON へ載せる） | — | 例外の本文（`str(exc)`。資格情報が入りうる） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `retrying_step` | DBOS の `step(retries_allowed, should_retry, …)` | `inspect.signature(DBOS.step)`（3.1.0）。`durable._decorate`・`_Deferred` を読んだ | 使う。`_Deferred` に `retry` を足し、`bind` で `DBOS.step` の引数へ渡す。tenacity は使わない（設計書の LIB4） |
| `retrying_names` | 無し | `grep -rn "retries_allowed\|retrying" core progress` が 0 件 | 新設 |
| `failure` | DBOS の `get_workflow_status`・`list_workflow_steps`。`durable._records`（`updated_at` を読む既存のインターフェース） | `inspect.signature(DBOS.list_workflow_steps)`、`StepInfo.__annotations__`（`function_id`・`function_name`・`error`）、`grep -n "_records\|updated_at" core/durable.py` | 使う。`_records` は DBOS を起動せずに読むインターフェースで `list_workflow_steps` を持たないので、起動後の `DBOS.*` を呼ぶ |
| `fork` | DBOS の `fork_workflow`。`durable.start`（`SetWorkflowID` の使い方） | `grep -rn "fork_workflow" src` が 0 件。`inspect.signature(DBOS.fork_workflow)`。設計書の LIB2（3.1.0・3.4.0 で動かして確かめた） | 使う。`start` と同じく `SetWorkflowID` の中で呼ぶ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `retrying_step` | 1 回目に `kind` の例外・2 回目に通るステップで、実行が `SUCCESS` になり、ステップの本体が 2 回呼ばれる（値は間隔 0・回数 3 に差し替える） | `attempts` ちょうどまで失敗すると `DBOSMaxStepRetriesExceeded` が記録される | `kind` の違う例外・`kind` を持たない例外は 1 回で `ERROR` になる |
| `retrying_names` | `retrying_step` を付けたステップの名前を返す | 付けていないステップは含まない | — |
| `failure` | 上限を超えた記録から `retried` が真・`kind` が `store_busy`・`function_id` が失敗したステップの番号 | ステップの外の例外で `function_id` が最後 + 1。ステップが 0 個で `function_id` が None | `ERROR` でない記録は None。中の例外の `kind` が食い違うと `kind` が None |
| `fork` | 失敗したステップから流し直し、前のステップが流れない（I3）。元の記録は `ERROR` のまま（I1） | `start_step` が 1 つ目のステップのときは全部流れる | `new_id` が既にあるときは呼ばない（呼び手の `advance` で見る） |

## 計画の耐久ワークフローと失敗の判定（`plan/run.py`・`run_failed.py`・`deliver.py`）

満たす決定: 決定 3・4・5・6、受け入れ条件 6〜9・11、不変条件 I2・I4・I6

分け方の理由: 判定（記録の例外が一時的か・fork してよいか）は、`advance` が使う純粋な関数にして、DBOS も DB も使わずに表の形でテストする（`run_failed.judge`）。`advance` は読み書きと順序だけを持つ。`deliver` の受け取りの判定は、`close_delivered`・`deliver`・`judge` の 3 か所が同じ条件を使うので、`deliver.received` の 1 つにまとめる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `received` | `plan/deliver.py` | 新設 | `received(found: Delivery) -> bool` | 返送待ちのリクエストが、レーンの受け取りの記録（行があれば `resumed`、行が無ければ `delivered`）を持つか |
| `close_delivered` | `plan/deliver.py` | 変更 | 変えない | 受け取りの確かめに `received` を使う（振る舞いは変えない） |
| `record_delivery` | `plan/run.py` | 新設（耐久ステップ） | `record_delivery(spec: dict[str, Any], request: str, via: str) -> bool \| None` | 書けなかった送信の記録 `answer_delivered` を、送り直さずに DB へだけ書く |
| `deliver` | `plan/run.py` | 変更 | `deliver(spec, request, lane_name, row, close) -> dict[str, Any]`（引数は変えない） | 送る前に受け取りの記録があれば送らない。送った後の書き込みの `StoreBusy` を `unrecorded` として結果へ返す |
| `_delivered` | `plan/run.py` | 変更 | 変えない | 書き込みの `StoreBusy` を受け止め、結果に `unrecorded: True` を足す |
| `advance` | `plan/run.py` | 変更 | `advance(where, plan, pol, before=None) -> dict[str, Any]`（変えない） | 実行の状態を見て、続き・fork・人へ戻すを選ぶ。人へ戻すときは `RunStopped` を投げる |
| `judge` | `plan/run_failed.py` | 新設 | `judge(failure: durable.Failure, resumed: bool, unreceived: Sequence[tuple[str, str]] \| None) -> str` | 失敗の記録を `FORK`（流し直す）か `STOP`（人へ戻す）に判定する |
| `needs_pending` | `plan/run_failed.py` | 新設 | `needs_pending(failure: durable.Failure) -> bool` | 判定に計画の返送待ちを読む必要があるか（`deliver` の、リトライを使い切っていない `StoreBusy`） |
| `unreceived` | `plan/run_failed.py` | 新設 | `unreceived(view: lane.PlanView, rows: Mapping[str, list[lane.LaneRow]]) -> list[tuple[str, str]]` | 返送待ちのうち、受け取りの記録を持たないリクエストの（キー, レーン）の並び |
| `failure_of` | `plan/run_failed.py` | 新設 | `failure_of(failure: durable.Failure, requests: list[tuple[str, str]] \| None) -> dict[str, Any]` | `metrics.failure`（`workflow`・`step`・`error`・`failed_at`、`deliver` なら `requests`）を組む |
| `RunStopped` | `plan/run_failed.py` | 新設（例外） | `RunStopped(kind: str, failure: dict[str, Any])` | `advance` が人へ戻す・混雑で終わるときに投げる。`kind` は `workflow_failed` か `store_busy`。`summary` は固定の文から作る |
| `resumed_after` | `plan/__init__.py` | 新設 | `resumed_after(events: Sequence[model.Event], since: datetime \| None) -> bool` | `since` より後のイベント `plan_resumed` があるか（`since` が None なら偽） |

- `record_delivery`
  - 事前条件: `deliver` の結果が `unrecorded` のときだけ呼ぶ（耐久ワークフローの判断が呼び分ける）
  - 事後条件: `answer_delivered` が 1 件書かれる。同じ経路の記録が既にあれば書かない（`record_delivered` が偽を返す）。リクエストが閉じていれば書かない（None）
  - 副作用: DB へ 1 トランザクションで書くだけ。外の操作は無い（I6）
- `deliver`
  - 事前条件: `close` が偽のとき、レーンの質問画面への入力かレーンの起動し直しを行いうる
  - 事後条件: 送った後の書き込みの混雑が `StoreBusy` として外へ出ない。外へ出る `StoreBusy` は送る前の読みのものだけ（I6）
  - 副作用: `ndf relay answer`（質問画面への入力）、レーンの起動し直し。送る前に `received` が真なら、どちらも呼ばず `{"ok": True, "stale": True}` を返す
- `advance`
  - 事前条件: `session` の中で、実行のキーの排他を持っている
  - 事後条件: 実行 `k` が `ERROR` のとき、記録を書き換えない（I1）。実行 `k+1` が既にあれば fork せず、その実行を待つ（I2）
  - 副作用: DBOS の記録へ新しい実行を作る（`durable.start`・`durable.fork`）。`ndf lanes run` の結果へ失敗の要約を載せる

`deliver` の結果の形は、これまでの `{"ok", "via", "detail", "stale"}` に `unrecorded`（送ったが記録できなかったときだけ真）を足す。11.3.x の記録にはこの項目が無いので、計画の判断（`run_decide`）は無い値を偽として読む。`_perform` は `deliver` の結果が `unrecorded` なら、同じ呼び出しの中で続けて `record_delivery` を呼ぶ。

`judge` を `run_failed.py` に置き、`advance` がその結果で動く理由は、`deliver` の判定が計画の状態を読むからである。DB を読むのは `advance`（`unreceived` の材料を読む）にし、結論を出すのは `judge` にする。こうすると、`judge` は表のテストだけで縛れる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `deliver` | 送る前の読みが `StoreBusy` を受ける | 混雑 | `lane.read_view` | 呼び出し元へ返す（ステップのリトライが流し直す。まだ送っていない） | 出力なし | リトライで繰り返せる（決定 3） |
| `deliver` | 送った後の書き込みが `StoreBusy` を受ける | 混雑 | `_delivered` | 既定値で続ける（`unrecorded` を結果へ返す） | 出力なし | 送り直さない。`record_delivery` が書く |
| `record_delivery` | 書き込みが `StoreBusy` を受ける | 混雑 | `_conn` の書き込み | 呼び出し元へ返す（ステップのリトライ） | 出力なし | 同じ経路の記録があれば書かないので繰り返せる |
| `advance` | 実行 `k` が `ERROR`・一時的でない・`start` が無い | コードの例外 | `judge` が `STOP` | `RunStopped("workflow_failed", …)` を投げる | `workflow_failed`・終了コード 1。`metrics.failure` | 原因を直して `start --resume` の後に打ち直す |
| `advance` | 今回の実行（新規か fork）がリトライを使い切った `StoreBusy` で例外 | 混雑が続いた | `durable.failure` を今回の ID で呼んで `judge` | `RunStopped("store_busy", …)` を投げる | `store_busy`・終了コード 75。`metrics.failure` | 見守りプロセスが間隔を広げて起動し直す |
| `advance` | 今回の実行がコードの例外で例外 | ステップの失敗 | 同上 | `RunStopped("workflow_failed", …)` を投げる | `workflow_failed`・終了コード 1 | 同上 |
| `advance` | 冒頭の計画の読みが `StoreBusy` | 混雑 | `store.read` | 呼び出し元へ返す | `store_busy`・終了コード 75（これまでと同じ） | 打ち直せる |
| `advance` | `deliver` の判定に必要な計画の読みが失敗する | 混雑・計画が読めない | `needs_pending` が真のときの読み | 既定値で続ける（`unreceived` を None にして `judge` を呼ぶ。人へ戻す側） | `workflow_failed`。`requests` は None | 打ち直せる |
| `judge` | `failure.failed_at` が None | DBOS の記録に時刻が無い | 呼び出しの冒頭 | 既定値で続ける（`resumed` を偽にし、人へ戻す側） | `workflow_failed` | `start` の後に打ち直せる |
| `RunStopped` | — | 例外の本文を載せない | 組み立て | `str(exc)` を使わず、固定の文と型の名前から `summary` を作る | 設計書の「失敗の要約に載せてよいもの」 | — |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `judge` | `failure.step` がリトライを付けたステップ（`retrying_names("store_busy")` に含む）で、`kind` が `store_busy`、`retried` が真 | `FORK`（一時的な失敗） |
| `judge` | 同上で、`retried` が偽、`step` が `deliver` でない | `FORK`（11.3.x の記録を含む） |
| `judge` | `step` が `deliver`・`retried` が偽・`kind` が `store_busy`・`unreceived` が空 | `FORK` |
| `judge` | 同上で、`unreceived` が 1 件以上あるか None（読めなかった） | `resumed` なら `FORK`、偽なら `STOP` |
| `judge` | リトライを付けていないステップ（リリースの 4 つ・ステップの外）、または `kind` が `store_busy` 以外 | `resumed` なら `FORK`、偽なら `STOP`（コードの例外） |
| `advance` | 記録が無い | `durable.start` で `k` を始める |
| `advance` | `SUCCESS` などで `ERROR` でない | 記録した結果を返す。`OUTCOMES_RESTARTABLE` なら番号を進める（これまでと同じ） |
| `advance` | `ERROR`・実行 `k+1` が既にある | `k` を 1 つ進めて読み直す（I2） |
| `advance` | `ERROR`・`FORK`・`function_id` が None | `k+1` を最初から始める |
| `advance` | `ERROR`・`FORK`・`function_id` がある | `durable.fork(k, function_id, k+1)` |
| `advance` | `ERROR`・`STOP` | `RunStopped("workflow_failed", …)` |

`judge` の「コードの例外」の行は、`deliver` の一時的な失敗の行より後に見る。`resumed` は `plan.resumed_after(events, failure.failed_at)` で求める（`events` は冒頭の読みの `lane.read_plan` が返したもの。読み直さない）。

- 繰り返しの終わる条件: `advance` の `while` は、`k+1` の実行が無い `ERROR` で止まるか、`ERROR` でない記録に当たるまで進む。`k` が増えるのは `ERROR` の後ろに実行がある間だけで、fork 1 回につき 1 つしか増えない
- 計算量の注意: `durable.failure` は `list_workflow_steps` を読む。ステップの記録が約 4 万 7 千行あるとき（p9）でも、起動 1 回に 1 回だけ読み、`load_output=False` で出力を読まない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `FORK`・`STOP` | 定数 | `plan/run_failed.py` | `"fork"`・`"stop"` |
| `metrics.failure` | 結果 JSON の項目 | `plan/run_failed.py`（`failure_of`） | `workflow`・`step`・`error`（`type`・`summary`）・`failed_at`（ISO 8601・UTC）。`step` が `deliver` のときだけ `requests`（`[{"request", "lane"}]`、読めないとき null） |
| 要約の固定の文 | 文字列 | `contracts/causes/workflow_failed.json` と `store_busy.json` の `meaning` | 設計書の「失敗の要約に載せてよいもの」。`error.summary` は例外が持つ `kind` の `meaning`、無ければ「例外の本文は記録 `log` にある」 |

`advance` は、`deliver` の判定のために返送待ちを既に読んでいる。その結果を `requests` として `metrics.failure` に載せれば、見守りプロセスが計画を読み直さずに済む。設計書は載せる項目を `workflow`・`step`・`error`・`failed_at` としていて、`requests` の運び方は書いていない。運び方はここで決めた。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 見守りプロセスの子（`advance`）と、直接打った `ndf lanes run` | 実行のキー（`durable.session` の `run_lock`） | 実行のキーのロック（これまでと同じ） | `k+1` の実行が既にあれば fork しない。fork の途中で落ちても、同じ `new_id` で `status` を見て続きを待つ |
| `advance` の判定と `start`（`plan_resumed` の追記） | 計画のイベント | `advance` は排他を取らずに読む（`store.read`）。`start` は `lock_plan` の中で書く | `resumed` は読んだ時点の値。読んだ後に `start` が書いても、次の起動で fork される。コードの例外が `STOP` になった後は、見守りプロセスが `lock_plan` の中で確かめる（見守りプロセスの節） |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `advance` | fork した実行の ID・起点のステップの名前 | 計画の記録の `run.log`（見守りプロセスの標準出力へ流れる） | 例外の本文 |
| `RunStopped` | `summary`（固定の文・ステップの名前・`error.type`）と `metrics.failure` | 結果 JSON | 例外の本文（`str(exc)`）・資格情報 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `received` | `close_delivered` の条件（`found.resumed if found.row else found.delivered`） | `deliver.py` の `close_delivered` と `Delivery`・`_received` を読んだ | 使う。同じ条件を 1 つの関数へ移し、`close_delivered` も使う（Value 11） |
| `record_delivery` | `delivery.record_delivered`・`_delivered` | `grep -n "def record_delivered\|def _delivered" progress/plan/` | 使う。`_delivered` の書き込み部分を耐久ステップとして切り出すだけ |
| `judge`・`needs_pending`・`unreceived` | `run_decide.decide`・`keep_decide.decide`（同じ表の形の純粋な関数） | `plan/` の `*_decide.py` を読んだ | 形を合わせる。`deliver.pending` が材料なので、`unreceived` は `pending` の結果を絞るだけ |
| `failure_of`・`RunStopped` | `result.stopped`・`causes.cause` | `grep -n "^def stopped" contracts/result.py`（`**extra` を受ける） | 使う。`_STOPPED` の表へ `RunStopped` を足し、`result.stopped(TOOL, exc.kind, exc.summary, metrics=…)` を返す |
| `resumed_after` | `lane.read_plan` が返す `Event` の `kind`・`at` | `lane/__init__.py` の `read_plan`、`store._event`（`at` は UTC） | 使う。イベントの並びを `kind == "plan_resumed"` と `at > since` で見るだけ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `judge` | 上の表の各行を 1 つずつ。`kind` が `store_busy`・`retried` が真で `FORK` | `unreceived` が空・1 件・None。`resumed` が真・偽 | リリースのステップ（`assemble_release` など）が `StoreBusy` で終わった記録は `STOP`（一時的に数えない）。コードの例外は `resumed` が偽なら `STOP` |
| `needs_pending` | `deliver`・`retried` が偽・`kind` が `store_busy` のとき真 | 同じ形で `retried` が真なら偽 | — |
| `unreceived` | 受け取りの記録を持たないリクエストだけを返す | 行のあるリクエストは `resumed`、行の無いリクエストは `delivered` で見る | — |
| `failure_of` | `workflow`・`step`・`error.type`・`failed_at` を持つ。`deliver` で `requests` が載る | `requests` が None のとき null | 例外の本文（作り物の資格情報・URL のパスワード）が結果 JSON の全体のどこにも無い |
| `RunStopped` | `kind` に対応する `summary` が固定の文だけから成る | — | `str(exc)` を `summary` に使うと落ちる |
| `advance` | 記録が無いなら始め、`ERROR`＋`FORK` なら `k+1` へ fork して前のステップが流れない。`SUCCESS` は記録を返す | 実行 `k+1` が既にあれば fork しない（I2）。ステップの記録が 0 個なら `k+1` を最初から始める | 今回の実行がリトライを使い切った `StoreBusy` で `store_busy`（75）。コードの例外で `workflow_failed`（1）。`start` が無い間は fork せず、`start` の後は fork する |
| `deliver` | 送った後の書き込みに `StoreBusy` を起こすと、送る関数は 1 回だけ呼ばれ、結果は `unrecorded`・`record_delivery` が書く | 送る前に `received` が真なら送らない | 送る前の読みの `StoreBusy` はリトライで流し直され、送る関数は 1 回だけ呼ばれる |
| `record_delivery` | `answer_delivered` を 1 件書く | 同じ経路の記録があれば書かない。リクエストが閉じていれば None | 書き込みの `StoreBusy` はステップのリトライで繰り返す |
| `resumed_after` | `since` より後の `plan_resumed` で真 | `since` と同時刻は偽。`since` が None は偽 | — |

## `start` と再開の合図（`plan/__init__.py`・`plan/cli.py`・`cli_parser.py`・`progress.json`）

満たす決定: 決定 5・7、受け入れ条件 8、不変条件 I4

分け方の理由: `start_plan` は、`lock_plan` を取る唯一の `start` のエントリポイントなので、`plan_resumed` の追記と知らせを閉じる処理を同じトランザクションに置く（決定 7 の順序）。閉じたかどうかは、戻り値のタプルに要素を 1 つ足して呼び手へ返す。呼び手が `start_plan` の前に別の読みで知らせの有無を確かめると、その間に見守りプロセスが知らせを開けるので、使わない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `start_plan` | `plan/__init__.py` | 変更 | `start_plan(conn, pid, merge=None) -> tuple[str, bool]`（これまでは `str`） | 前の状態に加えて、起動し直しをやめた知らせを閉じたかを返す。`plan_resumed` を書く |
| `start_from` | `plan/__init__.py` | 変更 | `-> tuple[str, Optional[str], bool]`（これまでは `tuple[str, Optional[str]]`） | 作ったときは `closed_down` を偽にして返す |
| `resume_plan` | `plan/__init__.py` | 変更 | `-> tuple[str, str, bool]`（これまでは `tuple[str, str]`） | `start_plan` の結果をそのまま返す |
| `_cmd_create` | `plan/cli.py` | 変更 | 変えない | `a.closed_down` を置く |
| `_detach_keep` | `plan/cli.py` | 変更 | 変えない | `a.closed_down` が真なら、`keep.alive` を見ずに `keep.detach(..., succeed=True)` を呼ぶ |
| `_cmd_keep` | `plan/cli.py` | 変更 | 変えない | `a.succeed` を `keep.run` へ渡す |

- `start_plan`
  - 事前条件: 呼び手のトランザクションの中（`store.transaction`）
  - 事後条件: `lock_plan` を取った後に、イベント `plan_resumed`（書き込み元は `organizer`、中身は無い）を 1 件書く。計画が動いていても書く。起動し直しをやめた知らせ（`gave_up_down`）が開いていれば、同じトランザクションで閉じ、`closed_down` を真にする
  - 副作用: 計画のイベントを 1 件以上追記する

`start_plan` の戻り値の変更は、既存のテスト（`plan.start_plan(conn, pid) == "running"` など）を、`[0]` を取る形に直す。戻り値の型がタプルになるので、`[0]` を取り忘れた箇所を型の検査（`mypy`）が見つける。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `start_plan` | 計画が `pending`・`paused`・`running` でない | 完了・取り消し済み | これまでの検査 | 呼び出し元へ返す（`Refused`） | これまでと同じ | これまでと同じ |
| `_detach_keep` | 見守りプロセスを起動できない | 保存先を書けない・起動に失敗 | `OSError` | 止める（`KeepStartError`。これまでと同じ） | `precondition` | 計画は始まっているので `start` を打ち直す。`plan_resumed` が 1 件増える |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `start_plan` と見守りプロセスの知らせの書き込み（`_open_run_down`） | 計画のイベント | どちらも先に `lane.lock_plan`。SQLite は `BEGIN IMMEDIATE` で直列になり、PostgreSQL は計画のキーのアドバイザリロックで待ち合う（決定 7） | 先に確定した側が、次の子を起動する役を決める（決定 7 の表）。`start` を打ち直しても、`plan_resumed` が増えるだけで二重の起動は起きない |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `plan_resumed` | イベントの種類 | `contracts/workflow/progress.json` | `{"level": "plan", "kind": "plan_resumed", "actors": ["organizer"], "scope": "table"}`。状態を変えない（`state` を持たない） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `resumed_after` | 計画のイベントを読む `lane.read_plan` | 上の節のとおり | 上の節に書いた |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `start_plan` | 動いていない計画で `plan_started` と `plan_resumed` が書かれる。動いている計画でも `plan_resumed` だけが書かれる | 開いた `gave_up` の知らせが 0 件・1 件で `closed_down` が偽・真 | 完了した計画は `Refused` |
| `_detach_keep` | `closed_down` が偽で見守りプロセスが動いていれば起動しない。真なら `keep.alive` の結果によらず `succeed=True` で 1 回起動する | — | 起動に失敗すると `KeepStartError` |

## 見守りプロセス（`plan/keep.py`・`plan/keep_decide.py`・契約と手順書）

満たす決定: 決定 6・7、受け入れ条件 10・11、不変条件 I4

分け方の理由: 判断（すぐ諦めるか）は `keep_decide`（純粋）が持ち、`keep` は読み書きと起動だけを持つ（これまでと同じ分け）。子の止まりの種類は、これまで読んでいた要約の文でなく、結果 JSON の `cause.kind` から読む（決定 6）。知らせを開くときの `plan_resumed` の確かめは、`_open_run_down` が同じトランザクションで行う（決定 7 の順序 2・3）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Seen` | `plan/keep_decide.py` | 変更（型） | 末尾に `kind: Optional[str] = None`・`failure: Optional[dict] = None` を足す | 子の止まりの種類と失敗の要約を持つ |
| `_exited` | `plan/keep_decide.py` | 変更 | 変えない | `seen.kind` が `workflow_failed` なら、回数を数えずに `give_up` を返す |
| `cause_of` | `plan/keep_decide.py` | 新設 | `cause_of(kind: Optional[str]) -> str` | 止まりの種類を知らせの `cause`（`store_busy`・`workflow_failed`・`other`）へ変える |
| `_read_outcome` | `plan/keep.py` | 変更 | `-> tuple[Optional[str], str, Optional[str], Optional[dict]]`（これまでは 2 要素） | 結果 JSON から、終わりの語・理由に加えて、`cause.kind` と `metrics.failure` を読む |
| `_open_run_down` | `plan/keep.py` | 変更 | `_open_run_down(where, plan, body, reason, after: Optional[datetime] = None) -> bool`（`Ports.open_run_down` も同じ形） | `after` があれば、計画の排他の中で `after` より後の `plan_resumed` を読み、あれば開かず偽を返す。無ければ開いて真 |
| `_hand_give_up` | `plan/keep.py` | 変更 | 変えない | 知らせに `cause` と失敗の要約を載せる。`start` が先だったときは諦めず、次の子を起動する |
| `hold_lock_until` | `plan/keep.py` | 新設 | `hold_lock_until(record: Path, seconds: float, interval: float, ports: Ports) -> Optional[IO[str]]` | `hold_lock` が取れるまで `interval` 秒おきに `seconds` 秒まで試す。取れなければ None |
| `detach` | `plan/keep.py` | 変更 | `detach(plan, cwd, env, succeed: bool = False) -> int` | `succeed` が真なら引数 `--succeed` を足して起動する |
| `run` | `plan/keep.py` | 変更 | `run(where, plan, ports=PORTS, lock_fd=None, succeed: bool = False)` | `succeed` が真なら `hold_lock_until` で排他を取る。取れなければ `already` |

- `_open_run_down`
  - 事前条件: 見守りプロセスの排他（`keep.lock`）を持っている
  - 事後条件: 開く場合、`lock_plan` を取った同じトランザクションで知らせを書いてコミットする。`after` を渡した呼び出しが偽を返すとき、何も書かない
  - 副作用: 計画のイベントを 1 件追記する（開くとき）
- `_hand_give_up`
  - 事後条件: 開いた知らせ（`gave_up` が真）が「この見守りプロセスは終わる」フラグを兼ねる（決定 7）。`start` が先だったときは `self.ended` を置かず、`self.child` を None にし、失敗の回数を 0 に戻して、次の見回りで子を起動する
  - 副作用: `run.log` へ 1 行、DB の計画へ知らせを書く。知らせの本文は `body`（下の「内部のデータと定数」）

`_open_run_down` の引数を足すのは、`start` が先に確定したかの確かめと知らせを開く書き込みを、1 つのトランザクションに置くためである（別々に読むと、読みと書きの間に `start` が入る。決定 7）。呼び出しは `_hand_tell`（形の番号の違い）も使うので、`after` の既定値を None にして、そのときは確かめず必ず開く。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_read_outcome` | 子の出力に結果 JSON が無い・`cause` が無い | 子が結果を出さずに落ちた | `launch.last_json` | 既定値で続ける（`kind` と `failure` を None にし、`cause` は `other`） | 知らせの `cause` は `other` | 5 回まで起動し直す（これまでと同じ） |
| `_read_outcome` | `metrics.failure` の形が想定と違う | 古いバージョンの子 | 読むとき | 既定値で続ける（`failure` を None にする。知らせは `cause` と `reason` だけ） | 同上 | 同上 |
| `_open_run_down` | 書き込みが `StoreBusy` を受ける | 混雑 | `store.transaction` | 呼び出し元へ返す。見守りプロセスは異常終了し、`start` を打ち直すと後継が起動する | 見守りプロセスの標準出力へ | 知らせは書かれていないので、再実行すると開く |
| `hold_lock_until` | 上限まで取れない | 別の見守りプロセスが動いている | 上限の判定 | 既定値で続ける（None を返し、`run` が `already` で終わる） | `already`（これまでと同じ） | 打ち直せる |
| `detach` | 起動に失敗 | 保存先を書けない | `subprocess.Popen` | 呼び出し元へ返す（`OSError`。`_detach_keep` が `KeepStartError` にする） | `precondition` | `start` を打ち直す |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_exited` | `outcome` が終わりの語 | `finish`（これまでと同じ） |
| `_exited` | `kind` が `workflow_failed` | `give_up`（回数を数えない。理由は子の要約） |
| `_exited` | それ以外・回数が上限（5） | `give_up` |
| `_exited` | それ以外・回数が上限未満 | `wait`（間隔を広げる） |
| `cause_of` | `store_busy` | `store_busy` |
| `cause_of` | `workflow_failed` | `workflow_failed` |
| `cause_of` | それ以外・None | `other` |
| `_hand_give_up` | `cause` が `workflow_failed`・`failure.failed_at` がある | `after=failed_at` で `_open_run_down`。偽なら見守りを続ける |
| `_hand_give_up` | それ以外 | `after` なしで開き、`ended` を置く（これまでと同じ） |
| `run` | `succeed` が偽 | `hold_lock`（待たない。これまでと同じ） |
| `run` | `succeed` が真 | `hold_lock_until`（待つ） |

- 繰り返しの終わる条件: `hold_lock_until` は、取れるか `seconds` を過ぎたら終わる。待ちの回数は `seconds / interval` で、間隔は `clock` と `sleep` のインターフェースで差し替える

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 知らせ `run_down` の本文 | 辞書 | `plan/keep.py`（`_hand_give_up`） | `kind`・`gave_up`・`reason`・`log` に `cause` を足す。`workflow_failed` なら `workflow`・`step`・`error`・`command`（`ndf lanes start --resume <計画>`）を足し、`step` が `deliver` なら `requests` も足す。`failure.requests` が None なら、`reason` に「`ndf lanes status <計画>` で返送待ちのリクエストを確かめる」固定の文を足す |
| `--succeed` の待ちの上限と間隔 | 設定値 | `contracts/limits/plan.keep-succeed.json` | `seconds` 30・`interval` 1。`read_by` に `ndf.progress.plan.keep`。間隔 1 秒は、前の見守りプロセスの排他がコミットの直後に空くので、短く繰り返して重なりを取り損ねないための値である（決定 7）。見回りの間隔（`plan_run.policy().poll`）は長すぎて使わない |
| 止まりの種類 `workflow_failed` | 設定 | `contracts/causes/workflow_failed.json` | `meaning`: 「耐久ワークフローの記録がコードの例外で終わっている」・`std_type`: `runtime`・`exit`: `failed`・`route`: `human`・`retry`: null |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 後継の見守りプロセス（`--succeed`）と、前の見守りプロセス・`ndf lanes status`・`wait` の `keep.alive` | `keep.lock`（ファイルの排他） | 後継は `hold_lock_until` で `seconds` まで待つ。`keep.alive` は取ってすぐ放すので、重なっても取り損ねない | 上限まで取れなければ `already`。後継が 2 本起動されることは無い（決定 7 の表） |
| 見守りプロセスの `_open_run_down` と `start_plan` | 計画のイベント | 両方が `lane.lock_plan` の中で書く（上の節） | 先に確定した側が次の子を起動する |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_hand_give_up` | 諦めた理由・`start` が先だったときの続行 | `run.log`（`_runlog`）、計画の知らせ `run_down` | 例外の本文。`error` は `type` と固定の文だけ |
| `_read_outcome` | 出さない | — | 子の結果の `summary` は固定の文だけから成る（設計書の「失敗の要約に載せてよいもの」） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `cause_of` | `contracts/causes` の `kind_of`・`has` | `grep -n "^def " contracts/causes.py` | 使えない。種類の名前を知らせの 3 つに畳む表なので、純粋な関数 1 つを `keep_decide` に置く |
| `hold_lock_until` | `durable_locks.wait_lock`（`try_once` を `LOCK_WAIT` まで繰り返し、取れなければ `StoreInUse`） | `core/durable_locks.py` の `wait_lock` を読んだ | 使えない。上限が別の値（`plan.keep-succeed`）で、取れないときに例外でなく `already` で終わる。ループの形は同じにし、`hold_lock`（待たない）を呼ぶだけの関数にする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_exited` | `workflow_failed` で 1 回目に `give_up`。`store_busy` は 5 回まで `wait`、5 回目に `give_up` | 間隔は倍々に広がり上限で頭打ち（これまでと同じ） | 終わりの語が来れば `finish` |
| `cause_of` | 3 つの種類を返す | None・知らない種類は `other` | — |
| `_read_outcome` | `cause.kind`・`metrics.failure` を読む | `failure` の項目が足りないとき None | 結果 JSON が無いとき `cause` は `other` |
| `_open_run_down` | `after` が無ければ必ず開く。あれば `failed_at` より後の `plan_resumed` が無いとき開く | `plan_resumed` が `failed_at` と同時刻のときは開く（後ではない） | 後の `plan_resumed` があれば開かず偽。PostgreSQL の偽の接続で `lock_plan` が先に呼ばれる |
| `_hand_give_up` | 知らせに `cause` と、`workflow_failed` なら `step`・`error`・`command` が載る。`deliver` なら `requests` も載る | `requests` が None で `reason` に固定の文が入る | `start` が先なら知らせを開かず、次の子を起動する |
| `hold_lock_until` | 2 回失敗した後に取れれば取る（待ちは差し替えた `sleep`・`clock`） | 上限ちょうどで 1 回だけ最後に試す | 上限まで取れなければ None |
| `detach`・`run` | `succeed` が真で引数 `--succeed` が付き、排他を待つ。偽なら待たない | — | 取れなければ `already` |
| 決定 7（順序） | 偽の子が `workflow_failed` を返した後、(1) 知らせを開くより前・(2) コミット後で排他を放す前・(3) 排他を放した後のそれぞれで `start` を打つと、次の子が起動し、`ndf lanes keep` の起動は高々 1 回で、知らせが残らない | — | 終わる側の見守りプロセスが後継を起動すると、テストが落ちる |
