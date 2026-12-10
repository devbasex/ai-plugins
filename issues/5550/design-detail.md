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
| `plugins/ndf/src/ndf/progress/plan/cli.py` | 変更 | 読むだけの 3 つの読みを `read` へ移し、`start` の前に失敗した実行の ID を読み、`start` の後に見守りプロセスを起動し、`workflow_failed` を結果へ変える | `store`・`keep`・`run`・`run_failed`・`durable` | モジュール | `_cmd_status`・`_cmd_wait`・`_ensure_keeper`・`_cmd_create`・`_detach_keep`・`_cmd_keep`（変更）、`_read_failed_runs`（新設）。`_STOPPED`・`STOPPABLE` に `run_failed.RunStopped` を足す |
| `plugins/ndf/src/ndf/progress/plan/cli_parser.py` | 変更 | `start` に `--rerun`、`keep` に `--succeed` を足す | なし | モジュール | `parser`（引数を足すだけ。名前だけ置く） |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | `start` が、失敗した実行の ID を載せた `plan_resumed` を書く | `lane`・`model` | モジュール | `start_plan`・`start_from`・`resume_plan`（変更）、`Resumed`（型）・`resumed_for`（新設） |
| `plugins/ndf/contracts/workflow/progress.json` | 変更 | イベント `plan_resumed` を足す | なし | 設定 | 行を 1 つ足す |
| `plugins/ndf/src/ndf/progress/plan/wait.py` | 変更 | `ndf lanes wait` の待ちが、上限の秒の中の混雑を吸収する | `store` | モジュール | `wait`（変更） |
| `plugins/ndf/src/ndf/progress/run.py` | 変更 | `ndf progress wait` の読み直しを `read` へ移し、混雑を吸収する | `store` | モジュール | `wait`（変更） |
| `plugins/ndf/src/ndf/progress/run_view.py` | 変更 | フェーズの境の読みを `read` へ移す | `store` | モジュール | `peek_phase`（変更） |
| `plugins/ndf/src/ndf/core/durable.py` | 変更 | 止まりの種類を指定したリトライ・失敗の読み・fork と、DBOS のログの例外の本文を落とすフィルターを持つ | DBOS・`contracts.causes` | モジュール | `retrying_step`・`retrying_names`・`failure`・`fork`・`_apply`・`_retry_values`・`_quiet_dbos_log`（新設）、`Failure`（型・新設）、`_Deferred.bind`・`_decorate`・`launch`（変更） |
| `plugins/ndf/src/ndf/progress/plan/deliver.py` | 変更 | 受け取りの記録の有無を 1 か所で判定する | `lane` | モジュール | `received`（新設）、`close_delivered`（`received` を使う。振る舞いは同じ） |
| `plugins/ndf/src/ndf/progress/plan/run.py` | 変更 | 耐久ステップのリトライと、`deliver` の分割と、`advance` の失敗の扱い | `durable`・`store`・`run_failed`・`deliver` | モジュール | `deliver`・`_delivered`・`advance`（変更）、`record_delivery`（新設）、12 個のステップの装飾（名前だけ） |
| `plugins/ndf/src/ndf/progress/plan/run_failed.py` | 新設 | 失敗の記録を、fork するか・人へ戻すかに判定し、結果の要約を組む | `durable`・`store`・`lane`・`causes`・`plan`（`Resumed`） | モジュール | `judge`・`needs_pending`・`needs_rerun`・`failure_of`・`RunStopped`（型）・`unreceived`（新設） |
| `plugins/ndf/src/ndf/progress/plan/keep.py` | 変更 | 子の止まりの種類と失敗の要約を読み、知らせを書き（混雑したら試し直し）、`--succeed` を扱う | `keep_decide`・`plan` | モジュール | `_read_outcome`・`_open_run_down`・`_hand_give_up`・`detach`・`run`・`_Keeper`（変更）、`hold_lock_until`（新設） |
| `plugins/ndf/src/ndf/progress/plan/keep_decide.py` | 変更 | 止まりの種類で、すぐ諦めるかを決め、知らせの理由と項目を組む | `causes` | モジュール | `Seen`・`_exited`（変更）、`cause_of`・`notice_of`（新設） |
| `plugins/ndf/contracts/causes/workflow_failed.json` | 新設 | 止まりの種類 `workflow_failed` | なし | 設定 | — |
| `plugins/ndf/contracts/limits/plan.keep-succeed.json` | 新設 | `--succeed` が排他を待つ上限と間隔 | なし | 設定 | — |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 変更 | 知らせ `run_down` の原因ごとの対応 | なし | 文書 | — |

## 読み取りのエントリポイントと、待ちの中の混雑（`store.py`・`plan/cli.py`・`plan/wait.py`・`run.py`・`run_view.py`）

満たす決定: 決定 1・2、受け入れ条件 1〜5・12

分け方の理由: 分岐（SQLite なら `read_within`、PostgreSQL なら `transaction`）は `store.read` の 1 か所に置く。5 つの経路のそれぞれに同じ分岐を書かずに済むようにするためである（決定 1）。待ちの 2 か所（`wait.wait` と `progress.run.wait`）の判定も、`store.read_or_defer` の 1 つにする。「`StoreBusy` を受けた時点で待ちの期限の前なら読み直し、期限の後なら外へ出す」を 2 か所で同じにするためである。期限の値は `progress.busy-timeout`（決定 1）で、新しい定数は作らない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `read` | `progress/store.py` | 新設 | `read(store: Store, body: Callable[[sa.Connection], T], deadline: float \| None = None) -> T` | SQLite の `store` なら排他を取らずに読み、PostgreSQL なら今の `transaction` で読む |
| `read_or_defer` | `progress/store.py` | 新設 | `read_or_defer(call: Callable[[float], T], deadline: float, clock: Callable[[], float]) -> T \| None` | 読みの期限を求めて `call(読みの期限)` を呼ぶ。`StoreBusy` を受けた時点で待ちの期限 `deadline` の前なら None（この回は読めなかった）にし、期限を過ぎていれば外へ出す |
| `_read_version` | `progress/store.py` | 変更 | `_read_version(engine: sa.Engine) -> Optional[int]`（変えない） | 接続に `READ_ONLY` を付けて読み、`BEGIN IMMEDIATE` を打たない |
| `wait` | `progress/plan/wait.py` | 変更 | `read` の型を `Callable[[float], Seen]`（読みの期限を受け取る）にする。ほかは変えない | ループの先頭の読みを `read_or_defer` で包み、None の回は間隔の後に読み直す |
| `wait` | `progress/run.py` | 変更 | 変えない | DB を読む 3 か所（下の表）を `store.read` と `read_or_defer` で包む |
| `_ensure_keeper` | `progress/plan/cli.py` | 変更 | 変えない | `_cmd_wait` の後は打たない（`_cmd_run` と同じ扱い） |

- `read`
  - 事前条件: `store` は `open_store` か `open_existing` で開いたもの。`body` は読むだけの関数で、書き込みの文を打たない（下の注）
  - 事後条件: SQLite のとき、別の接続が `BEGIN IMMEDIATE` を持っていても `body` が動く。PostgreSQL のとき、`transaction` と同じ接続・同じ失敗の形（`StoreUnreachable` など）になり、`deadline` は使わない
  - 副作用: SQLite は `deadline`（省けば `time.monotonic() + limits.seconds("progress.busy-timeout")`）を期限として `read_within` を呼ぶ。期限を超えれば `StoreBusy`
- `read_or_defer`
  - 事後条件: 読みの期限は `min(clock() + busy-timeout, deadline + busy-timeout)` である。そのため、待ちの期限の前に始めた読みも、コマンドの期限（待ちの期限 + busy-timeout）を越えない。`StoreBusy` を受けたときは、受けた時点の `clock()` で判定する（読み始める前の時刻では判定しない）。`StoreBusy` 以外の例外は何も変えずに外へ出す

注: `read` は読み取り専用を接続の設定で強制しない。`read_within` の `READ_ONLY` は `BEGIN`（`DEFERRED`）を選ぶだけで、SQLite の接続は書き込みを拒まず、正常に終われば `body` の書き込みもコミットする。そこで、`body` を読むだけの関数に限ることを `read` の契約にする。5 つの経路の `body` が呼ぶのは、既存の読む関数（`_pid`・`lane.read_view`・`lane.read_plan`・`wait.read_seen`・`store.read_machine`・`progress.run.view`）だけである。書き込みを拒む接続（`PRAGMA query_only`）は採らない。`read_within` の既存の呼び手（`recover.py`・`lane/machine.py`）の振る舞いまで変わるためである。

`read` を呼ぶ経路は次の 5 つである。

1. `plan/cli.py` の `_cmd_status`
2. `plan/cli.py` の `_cmd_wait` の `read`
3. `plan/cli.py` の `_ensure_keeper`（`_cmd_status` などの後。`_cmd_wait` の後は打たない）
4. `progress/run.py` の `wait` が使う `progress.run.read`（ループの前と後）と、ループの後の `run_view.peek_phase`
5. `plan/run.py` の `advance` の冒頭

どれも `store.transaction(st)` を `store.read(st, lambda conn: ...)` に置き換えるだけなので、関数の仕様には書かない。`_cmd_status` の `read` は、これまでの `with store.transaction(st) as conn:` の中身（`_pid`・`lane.read_view`）を `body` にする。`ndf progress wait` が Redmine のチケットを書き戻す経路（`tickets_stage.finished_wait`）は `read` の後に `transaction` を開くので、変えない。

待ちの中の読みと、混雑の吸収の対応は次のとおりである。`progress.run.wait` のループの先頭の `store.is_live` は、ファイルの実行ロックと起動マーカーを見るだけで DB を読まないので、変えない。

| 待ち | DB を読む箇所 | 読み方 | 混雑の吸収 |
| --- | --- | --- | --- |
| `ndf lanes wait`（`wait.wait`） | ループの先頭の `read`（`_cmd_wait` の `read`。`wait.read_seen`・`lane.read_plan`） | `store.read` | `read_or_defer` で包む。None の回は `keeper_step` を呼ばず `flag` も変えない |
| `ndf progress wait`（`progress.run.wait`） | ループの前の `read`（既定の `after` を求める） | `store.read` | `read_or_defer` で包み、読めるまで繰り返す |
| 同上 | ループの後の `read` と `run_view.peek_phase` | `store.read` | それぞれを `read_or_defer` で包み、読めるまで繰り返す。ループを抜けた時点が待ちの期限の前なら、期限まで吸収する |

None の回は、`sleep(min(interval, max(0, deadline - clock())))` の後に読み直す。待ちの期限を越えて眠らないためである。この扱いで、コマンドがかかる時間の上限は「待ちの上限の秒 + busy-timeout（30 秒）」になる。これまでも、待ちの上限の後に最大 30 秒の読みが 1 回あったので、上限は伸びない。

`_cmd_wait` の後に `_ensure_keeper` を打たないのは、待ちの最後の読みが既に `keep.ensure` を通していて、その結果を `seen.keeper` と警告（`KEEPER_DOWN`）として返すからである。これまでは、同じ確かめのために DB をもう 1 回開いて読み、この読みが混雑すると、待ちで得た知らせを返せずに終了コード 75 で終わっていた。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read` | 期限（30 秒）を超えても読めない | 書き込みの排他と別に、WAL のチェックポイントなどで読みも待たされた（まれ。STD2） | `read_within` の `_within_deadline` | 呼び出し元へ返す（`StoreBusy`） | `store_busy`・終了コード 75（これまでと同じ） | 何も書かないので打ち直せる |
| `read`（PostgreSQL） | 接続の時間切れ・取り消し | DB へ繋げない | `transaction` の `_translated` | 呼び出し元へ返す（`StoreUnreachable`） | `store_unreachable`（これまでと同じ） | 打ち直せる |
| `read_or_defer` | 受けた時点が待ちの期限より前の `StoreBusy` | 一時的な混雑 | `read_or_defer` が受けた時点の `clock()` | 既定値で続ける（None を返し、呼び出し元が間隔の後に読み直す） | 出力なし | 読み直しが繰り返せる |
| `read_or_defer` | 受けた時点が待ちの期限を過ぎた `StoreBusy` | 混雑が上限より長く続いた | 同上 | 呼び出し元へ返す | `store_busy`・終了コード 75（これまでと同じ） | 待ち直せる |
| `_read_version` | `READ_ONLY` の接続で `BEGIN` が失敗 | DB が壊れている・開けない | `open_store` の `_translated` | 呼び出し元へ返す（これまでと同じ失敗の形） | これまでと同じ | これまでと同じ |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `read` | `store.path` が SQLite（`sqlite_path(url)` が None でない） | `read_within(store, body, deadline か monotonic() + 30 秒)` |
| `read` | PostgreSQL | `with transaction(store) as conn: return body(conn)` |
| `read_or_defer` | `StoreBusy` が起きない | `call(読みの期限)` の戻り値 |
| `read_or_defer` | `StoreBusy`・受けた時点の `clock()` が `deadline` より前 | None |
| `read_or_defer` | `StoreBusy`・受けた時点の `clock()` が `deadline` 以後 | 例外をそのまま外へ出す |

`--timeout 0` の `ndf progress wait` は、待ちの期限が今なので、`StoreBusy` を受けた時点で必ず期限を過ぎており、吸収しない（決定 2 の代償）。読みの期限は busy-timeout の 30 秒で、これまでと同じである。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read` | `store.read_within`・`store.transaction` | `grep -n "def read_within\|def transaction" progress/store.py`。`read_within` の本体を読んだ | 使う。新しい読み取りは作らず、2 つを呼び分ける関数だけを足す（決定 1） |
| `read_or_defer` | `StoreBusy` を受ける既存の処理 | `grep -rn "except .*StoreBusy" progress/`（`touches.py` が 3 か所、`recover.py` が 1 か所） | 使えない。4 か所とも、記録を残して例外を出し直す・記録だけを返す処理で、待ちの読み直しへ回す処理は無い |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read` | SQLite で、別の接続が `BEGIN IMMEDIATE` を持ったまま `body` の結果が返る。PostgreSQL の `Store` では `transaction` を通る（接続の関数を差し替える） | 期限を省くと `progress.busy-timeout`、渡すとその値 | PostgreSQL で接続の時間切れを起こすと `StoreUnreachable`（`store_busy` にならない） |
| `read_or_defer` | 例外が無ければ戻り値 | 読み始めは期限の前で、`StoreBusy` を受けた時点が期限の後なら外へ出る（差し替えた `clock` を `call` の中で進める）。読みの期限が `deadline + busy-timeout` を越えない | `StoreBusy` 以外の例外は期限の前後の両方で外へ出る |
| `wait`（plan） | 1 回目の読みが `StoreBusy`・2 回目で待つ先が解け、通常の結果が返る | 受けた時点が期限の後の `StoreBusy` なら `store_busy` で終わる。`StoreBusy` の回は `keeper_step` に渡さない。眠る秒は期限までの残りを越えない | — |
| `wait`（run） | ループの前の `read`、ループの後の `read`、`peek_phase` のそれぞれで 1 回の `StoreBusy` を吸収して通常の結果が返る | `timeout` が 0 のときは吸収しない | — |
| `_ensure_keeper` | `ndf lanes wait` の後に DB を開かない（`open_store` が呼ばれない）。待ちの最後の読みで見守りプロセスが居なければ、警告 `KEEPER_DOWN` が結果に載る | — | — |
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
| `_apply` | `core/durable.py` | 新設 | `_apply(fn: Callable[..., R], kind: str, retry: str \| None) -> Callable[..., R]` | DBOS のデコレータを当てる唯一の関数。`retry` が None でなければ、`DBOS.step` にリトライの引数（`retries_allowed`・`interval_seconds`・`max_attempts`・`backoff_rate`・`should_retry`）を渡す。値は当てる時点で `_retry_values(retry)` から読む |
| `_retry_values` | `core/durable.py` | 新設 | `_retry_values(kind: str) -> dict[str, float]` | `causes.policy_of(kind)` が指す上限の表から、`attempts`・`interval`・`factor` を読む |
| `_Deferred.bind` | `core/durable.py` | 変更 | `bind(self) -> None`（変えない） | `_apply(self.fn, self.kind, self.retry)` を呼ぶ |
| `_decorate` | `core/durable.py` | 変更 | `_decorate(fn, kind, retry: str \| None = None)` | DBOS をロード済みなら `_apply` を直接呼び、まだなら `_Deferred` に `retry` を持たせて登録する |
| `_quiet_dbos_log` | `core/durable.py` | 新設 | `_quiet_dbos_log() -> None` | DBOS のロガー `dbos` のハンドラーへ、例外の本文とトレースを落とすフィルターを付ける（1 回だけ） |

- `retrying_step`
  - 事前条件: `kind` は `contracts/causes/` の種類で、`retry` が上限の表を指す（`causes.policy_of(kind)` が値を返す）
  - 事後条件: 例外の属性 `kind` が `kind` のときだけ、最大 `attempts` 回まで、`interval` 秒から `factor` 倍に間隔を広げて流し直す。それ以外の例外（属性 `kind` を持たない例外を含む）は 1 回で投げる。上限を超えれば DBOS が `DBOSMaxStepRetriesExceeded`（中の例外の並びを持つ）を記録する。DBOS をロードする前に付けても後に付けても、同じ `_apply` を通るので、同じリトライが付く
  - 副作用: `_retrying`（種類 → ステップの名前の集合）へ登録し、`_decorate(fn, "step", kind)` を呼ぶ
- `failure`
  - 事前条件: DBOS を起動した後（`session` の中）で呼ぶ
  - 事後条件: 状態が `ERROR` でなければ None。ステップの記録が 1 つも無い `ERROR` は `function_id` を None にして返す（呼び手は fork せず最初から始める）。ステップの記録があれば、`function_id` が最大のステップを失敗したステップとして扱い、その例外があれば `function_id` を、無ければ `function_id + 1` を起点にする（設計書の「処理の流れ」）
  - 副作用: DBOS の表を書かない。読む手順は下の「失敗したステップの読み方」のとおりで、例外は最後の 1 行だけから読む

#### 失敗したステップの読み方

`DBOS.list_workflow_steps(load_output=False)` では、失敗したステップの例外を読めない。DBOS 3.1.0 と 3.4.0 の `_sys_db.list_workflow_steps` は、`load_output` が偽のとき各 `StepInfo.error` にも None を入れる。さらに、SQL は `load_output` によらず `output` 列と `error` 列を取るので、出力の転送も省けない。また、両方のバージョンとも、ステップは `function_id` の昇順でしか返らず、末尾だけを取る引数（降順・件数）を持たない。DBOS の内部の表を NDF が直接読むと、3.4.0 の分割のキーのような表の変更で壊れるので、使わない。

そこで、`failure` は公開の `limit`・`offset` で、末尾の 1 行だけを読む。

1. `DBOS.get_workflow_status(workflow_id)` で状態を読み、`ERROR` でなければ None を返す
2. `list_workflow_steps(workflow_id, load_output=False, limit=1, offset=n)` を、`n` を 0・1・3・7…と倍に広げて、空が返るまで呼ぶ。続けて、最後に行があった `n` と空だった `n` の間を二分探索し、行がある最後の `offset` を求める。どの呼び出しも 1 行しか返さない
3. 求めた `offset` で `list_workflow_steps(workflow_id, load_output=True, limit=1, offset=…)` を呼び、最後の行の `function_id`・`function_name`・`error`（例外）を読む

呼び出しの回数は、行の数を N として約 2 log2 N 回である。p9 の約 4 万 7 千行で約 32 回になる。1 回の転送は 1 行だけで、例外を戻すのも最後の 1 行だけである。SQLite の `OFFSET` は主キーの索引を先頭からたどるので、1 回あたり最大で N 行ぶんの索引を読む。それでも索引の読みだけで行の中身は転送しないので、`list_workflow_steps` の一括取得（N 行の `output` と `error` の転送）より小さい。

#### DBOS のリトライの警告とトレース

DBOS 3.1.0 と 3.4.0 は、ステップをリトライするたびに、`dbos` ロガーへ `exc_info=error` を付けた警告（`Step being automatically retried`）を出す。NDF の DBOS のログのレベルは `WARNING`（`durable.LOG_LEVEL`）なので、この警告とトレースは子の標準エラーから計画の `run.log` へ流れる。`StoreBusy` は SQLAlchemy の例外を `__cause__` に持ち、その本文には SQL とバインド値が入る。DBOS の serializer が伏せるのは記録へ書く値だけで、ログは伏せない。

そこで、`durable.launch` は `DBOS(config=...)` の後に `_quiet_dbos_log` を呼ぶ。`_quiet_dbos_log` は、DBOS が `dbos` ロガーに付けたハンドラーへフィルターを付ける。フィルターは `exc_info` を持つ記録の `exc_info` と `exc_text` を空にし、例外の連鎖（`__cause__`・`__context__`）のクラスの名前だけを本文の後ろに足す（例 `（StoreBusy ← OperationalError）`）。DBOS の警告の本文そのもの（試行の回数）は残す。ハンドラーへ付けるのは、`dbos` の下のロガー（`dbos.*`）から伝わった記録にも効かせるためである。
- `fork`
  - 事前条件: DBOS を起動した後で呼ぶ。`new_id` の実行が無い（有無の確かめは呼び手が行う。不変条件 I2）
  - 事後条件: 元の実行の記録は変わらない（I1）。`start_step` より前のステップの記録は新しい実行へ写され、流れ直さない（I3）
  - 副作用: `SetWorkflowID(new_id)` の中で `DBOS.fork_workflow(workflow_id, start_step)` を呼び、新しい実行が終わるまで待つ

`retrying_names` を別の関数にしたのは、判定が「ステップの名前を知る」ことだけを必要とし、DBOS の起動を要らないからである。デコレートした時点で登録するので、モジュールを import すれば揃う。DBOS のステップの名前は関数の `__qualname__`（DBOS の `function_name`）である。モジュール直下の関数なら関数名と同じなので、`retrying_step` は `fn.__qualname__` を登録する。

`_apply` を足すのは、これまでの `_decorate` が 2 つの経路を持っていたからである。DBOS をロードする前に付けた装飾は `_load` の `_Deferred.bind` で当たる。ロードした後に付けた装飾は、`_decorate` が `DBOS.step` を直接呼んで当て、`_Deferred.bind` を通らない。`_load` も 1 回しか動かない。そのため、`_Deferred.bind` だけを変えると、先に DBOS をロードしたプロセス（テストの順序で、別のテストが先に `durable` を使った場合など）では、リトライが付かない。2 つの経路が同じ `_apply` を呼べば、ロードの前後で同じ装飾になる。

リトライの値（`_retry_values`）は、DBOS のデコレータを当てる時点で読む。DBOS のステップのデコレータは、当てた時点の間隔と回数を持ち続けるので、当てた後に読む関数を差し替えても値は変わらない。そこで、テストは `plugins/ndf/tests/conftest.py` の読み込み時（テストのモジュールを import する前）に、`durable._retry_values` を間隔 0 秒・回数 3 回を返す関数へ差し替える。conftest はテストのモジュールより先に読まれるので、ロードの前後のどちらの経路で当たる装飾も 0 秒になり、実時間を待たない。ほかの値を確かめるテストは、テストの中で新しい関数に `retrying_step` を付けて確かめる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `retrying_step` | `kind` の上限の表が無い・`attempts` が無い | 契約の誤り | `_apply`（デコレータを当てる時点） | 止める（`ContractError`。`causes` の読みが投げる） | `ndf` の契約の検査も落とす | 直して打ち直す |
| `failure` | `ERROR` なのに失敗した例外が読めない | 記録の例外を戻せない（serializer の差） | 最後の 1 行の `list_workflow_steps(load_output=True)` | 既定値で続ける（`error_type` を `"unknown"`、`kind` を None にし、コードの例外として扱わせる） | 出力なし | 読み直せる |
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
| `Failure` | 型（frozen の dataclass） | `core/durable.py` | `workflow_id: str`・`function_id: int \| None`（fork の起点）・`step: str`・`error_type: str`・`kind: str \| None`・`retried: bool` |
| `_retrying` | 登録簿（種類 → ステップ名の集合） | `core/durable.py` | 空。`retrying_step` が足す |
| リトライの回数・間隔・倍率 | 設定値 | `contracts/limits/cause.store-busy.json`（`attempts` 3・`interval` 30・`factor` 2） | 変えない。`read_by` に `ndf.core.durable` を足す。DBOS の `max_attempts` に `attempts` を、`interval_seconds` に `interval` を、`backoff_rate` に `factor` を渡す。`max_interval` は DBOS が持たないので渡さない（決定 3 の代償） |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `failure`・`fork` | 出さない（呼び手が結果 JSON へ載せる） | — | 例外の本文（`str(exc)`。資格情報が入りうる） |
| DBOS のリトライの警告（`_quiet_dbos_log` のフィルター） | 警告の本文（試行の回数）と、例外の連鎖のクラスの名前 | 子の標準エラー → `run.log` | 例外の本文・トレース（`exc_info`・`exc_text`）。SQL とバインド値が入りうる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `retrying_step` | DBOS の `step(retries_allowed, should_retry, …)` | `inspect.signature(DBOS.step)`（3.1.0）。`durable._decorate`・`_Deferred` を読んだ | 使う。`_Deferred` に `retry` を足し、`bind` で `DBOS.step` の引数へ渡す。tenacity は使わない（設計書の LIB4） |
| `retrying_names` | 無し | `grep -rn "retries_allowed\|retrying" core progress` が 0 件 | 新設 |
| `failure` | DBOS の `get_workflow_status`・`list_workflow_steps`。`durable._records`（DBOS を起動せずに実行の一覧を読む既存のインターフェース） | `inspect.signature(DBOS.list_workflow_steps)`、`StepInfo.__annotations__`（`function_id`・`function_name`・`error`）。DBOS 3.1.0 と 3.4.0 の `_sys_db.list_workflow_steps` の本体を読んだ（`load_output` が偽なら `error` も None、SQL は `output` 列を常に取る、昇順だけ） | 使う。`limit=1` と `offset` で末尾の 1 行だけを読む（「失敗したステップの読み方」）。`_records` はステップを読まないので使わない |
| `fork` | DBOS の `fork_workflow`。`durable.start`（`SetWorkflowID` の使い方） | `grep -rn "fork_workflow" src` が 0 件。`inspect.signature(DBOS.fork_workflow)`。設計書の LIB2（3.1.0・3.4.0 で動かして確かめた） | 使う。`start` と同じく `SetWorkflowID` の中で呼ぶ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `retrying_step` | 1 回目に `kind` の例外・2 回目に通るステップで、実行が `SUCCESS` になり、ステップの本体が 2 回呼ばれる（値は conftest が間隔 0・回数 3 に差し替えたもの） | `attempts` ちょうどまで失敗すると `DBOSMaxStepRetriesExceeded` が記録される。DBOS をロードした後に付けたステップにも、ロードする前に付けたステップと同じリトライが付く | `kind` の違う例外・`kind` を持たない例外は 1 回で `ERROR` になる |
| `_quiet_dbos_log` | リトライを動かした実行で、`__cause__` の本文に作り物の資格情報と SQL のバインド値を入れた `StoreBusy` を投げる。DBOS のロガーのハンドラーの出力（子の標準エラー、つまり `run.log` へ流れるもの）に、その文字列もトレースも無く、警告の本文と例外のクラスの名前だけがある | — | — |
| `retrying_names` | `retrying_step` を付けたステップの名前を返す | 付けていないステップは含まない | — |
| `failure` | 本物の DBOS（SQLite）で `ERROR` になった実行を読む。上限を超えた記録から `retried` が真・`kind` が `store_busy`・`function_id` が失敗したステップの番号。コードの例外の記録から `error_type` がその型の名前。読んだ `function_id` を `fork` へ渡すと、失敗したステップが流れ直す | ステップの外の例外で `function_id` が最後 + 1。ステップが 0 個で `function_id` が None。行の数が 1・2・2 のべき乗の前後で、最後の行を取り違えない | `ERROR` でない記録は None。中の例外の `kind` が食い違うと `kind` が None |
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
| `judge` | `plan/run_failed.py` | 新設 | `judge(failure: durable.Failure, resumed: plan.Resumed, unreceived: Sequence[tuple[str, str]] \| None) -> str` | 失敗の記録を `FORK`（流し直す）か `STOP`（人へ戻す）に判定する |
| `needs_pending` | `plan/run_failed.py` | 新設 | `needs_pending(failure: durable.Failure) -> bool` | 判定に計画の返送待ちを読む必要があるか（`deliver` の、リトライを使い切った `StoreBusy` 以外の失敗） |
| `needs_rerun` | `plan/run_failed.py` | 新設 | `needs_rerun(failure: durable.Failure, unreceived: Sequence[tuple[str, str]] \| None) -> bool` | 流し直すのに `--rerun` が要る失敗か（受け取りを確かめられない `deliver`、リリースの 4 つ）。`judge` と `failure_of` が共用する |
| `unreceived` | `plan/run_failed.py` | 新設 | `unreceived(view: lane.PlanView, rows: Mapping[str, list[lane.LaneRow]]) -> list[tuple[str, str]]` | 返送待ちのうち、受け取りの記録を持たないリクエストの（キー, レーン）の並び |
| `failure_of` | `plan/run_failed.py` | 新設 | `failure_of(failure: durable.Failure, requests: list[tuple[str, str]] \| None) -> dict[str, Any]` | `metrics.failure`（`workflow`・`step`・`error`・`rerun`、`deliver` なら `requests`）を組む |
| `RunStopped` | `plan/run_failed.py` | 新設（例外） | `RunStopped(kind: str, failure: dict[str, Any])` | `advance` が人へ戻す・混雑で終わるときに投げる。`kind` は `workflow_failed` か `store_busy`。`summary` は固定の文から作る |
| `Resumed` | `plan/__init__.py` | 新設（型） | frozen の dataclass `Resumed(failed: bool, rerun: bool)` | ある失敗した実行について、`start` が残した再開の合図 |
| `resumed_for` | `plan/__init__.py` | 新設 | `resumed_for(events: Sequence[model.Event], workflow_id: str) -> Resumed` | イベント `plan_resumed` の中身の `failed` と `rerun` に `workflow_id` を含むものがあるか |

- `record_delivery`
  - 事前条件: `deliver` の結果が `unrecorded` のときだけ呼ぶ（耐久ワークフローの判断が呼び分ける）
  - 事後条件: `answer_delivered` が 1 件書かれる。同じ経路の記録が既にあれば書かない（`record_delivered` が偽を返す）。リクエストが閉じていれば書かない（None）
  - 副作用: DB へ 1 トランザクションで書くだけ。外の操作は無い（I6）
- `deliver`
  - 事前条件: `close` が偽のとき、レーンの質問画面への入力かレーンの起動し直しを行いうる
  - 事後条件: 送った後の書き込みの混雑が `StoreBusy` として外へ出ない。外へ出る `StoreBusy` は送る前の読みのものだけ（I6）
  - 副作用: `ndf relay answer`（質問画面への入力）、レーンの起動し直し。送る前に `received` が真なら、どちらも呼ばず `{"ok": True, "stale": True}` を返す
  - 受け取りの確かめ方: これまでの `found`（`delivery.watched_open(view, request)` の戻り値）は `lane.Request` で、`received` が受ける `Delivery` ではない。そこで、`found` を読んだのと同じ読み（同じ `view` と `rows`）から `delivery.pending(view, rows)` を求め、`request` が同じ `Delivery` を引いて `received` へ渡す。`found` は回答の文（`answer_line`）と `tool_use_id` を作るのに使い続ける。`pending` に対象が無い（返送の対象から外れた。例: 回答も結果も無い・レーンが計画から外れた）ときは、`found` が None のときと同じく、何も送らずに `{"ok": False, "stale": True, "detail": …}` を返す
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
| `advance` | 実行 `k` が `ERROR`・一時的でない・その実行に結び付いた再開の合図が無い | コードの例外・外の操作を持つステップの失敗 | `judge` が `STOP` | `RunStopped("workflow_failed", …)` を投げる | `workflow_failed`・終了コード 1。`metrics.failure` | 原因を直して `start --resume`（外の操作を持つステップは、確かめてから `--rerun <実行 ID>` を付ける）の後に打ち直す |
| `advance` | 今回の実行（新規か fork）がリトライを使い切った `StoreBusy` で例外 | 混雑が続いた | `durable.failure` を今回の ID で呼んで `judge` | `RunStopped("store_busy", …)` を投げる | `store_busy`・終了コード 75。`metrics.failure` | 見守りプロセスが間隔を広げて起動し直す |
| `advance` | 今回の実行がコードの例外で例外 | ステップの失敗 | 同上 | `RunStopped("workflow_failed", …)` を投げる | `workflow_failed`・終了コード 1 | 同上 |
| `advance` | 冒頭の計画の読みが `StoreBusy` | 混雑 | `store.read` | 呼び出し元へ返す | `store_busy`・終了コード 75（これまでと同じ） | 打ち直せる |
| `advance` | `deliver` の判定に必要な計画の読みが失敗する | 混雑・計画が読めない | `needs_pending` が真のときの読み | 既定値で続ける（`unreceived` を None にして `judge` を呼ぶ。人へ戻す側） | `workflow_failed`。`requests` は None | 打ち直せる |
| `RunStopped` | — | 例外の本文を載せない | 組み立て | `str(exc)` を使わず、固定の文と型の名前から `summary` を作る | 設計書の「失敗の要約に載せてよいもの」 | — |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `judge` | `failure.step` がリトライを付けたステップ（`retrying_names("store_busy")` に含む）で、`kind` が `store_busy`、`retried` が真 | `FORK`（一時的な失敗） |
| `judge` | 同上で、`retried` が偽、`step` が `deliver` でない | `FORK`（11.3.x の記録を含む） |
| `judge` | `step` が `deliver`・`retried` が偽・`kind` が `store_busy`・`unreceived` が空 | `FORK` |
| `judge` | `step` が `deliver` で、1 行目（リトライを使い切った `StoreBusy`）にも 3 行目（受け取りの記録がそろった 11.3.x の形）にも当たらず、`unreceived` が 1 件以上か None（読めなかった） | `resumed.rerun` が真なら `FORK`、偽なら `STOP` |
| `judge` | `step` がリリースの 4 つ（`assemble_release`・`settle_release`・`give_up_assembly`・`give_up_settlement`）。例外の種類を問わない | `resumed.rerun` が真なら `FORK`、偽なら `STOP` |
| `judge` | それ以外（リトライを付けたステップのコードの例外・`unreceived` が空の `deliver` のコードの例外・ステップの外の例外） | `resumed.failed` が真なら `FORK`、偽なら `STOP`（コードの例外） |
| `advance` | 記録が無い | `durable.start` で `k` を始める |
| `advance` | `SUCCESS` などで `ERROR` でない | 記録した結果を返す。`OUTCOMES_RESTARTABLE` なら番号を進める（これまでと同じ） |
| `advance` | `ERROR`・実行 `k+1` が既にある | `k` を 1 つ進めて読み直す（I2） |
| `advance` | `ERROR`・`FORK`・`function_id` が None | `k+1` を最初から始める |
| `advance` | `ERROR`・`FORK`・`function_id` がある | `durable.fork(k, function_id, k+1)` |
| `advance` | `ERROR`・`STOP` | `RunStopped("workflow_failed", …)` |

`judge` の行は上から順に見る。`metrics.failure.rerun` は、`STOP` の理由が `resumed.rerun` を求める行（受け取りを確かめられない `deliver`、リリースの 4 つ）のとき真にする。`failure_of` は同じ条件を `judge` と同じ材料（`failure` と `unreceived`）から求め、条件を書き写さないように `run_failed` の 1 つの関数（`needs_rerun(failure, unreceived) -> bool`）を `judge` と共用する。`resumed` は `plan.resumed_for(events, failure.workflow_id)` で求める（`events` は冒頭の読みの `lane.read_plan` が返したもの。読み直さない）。

再開の合図は、時刻ではなく失敗した実行の ID で結び付ける。これまでの案は、NDF がアプリの時計（`datetime.now(UTC)`）で書く `plan_resumed` の時刻と、DBOS が DB の時計からミリ秒単位で書く `updated_at` を比べていた。PostgreSQL では DB のサーバーの時計が `start` のコンテナの時計と別で、SQLite でもミリ秒未満の丸めで前後が入れ替わりうる。そこで、`start` は `plan_resumed` を書く前に、計画の耐久ワークフローの記録から状態が `ERROR` の実行の ID を読み（`durable.workflows` を `ERROR` で絞る。DBOS を起動しない既存の読み）、`plan_resumed` の中身 `failed` に載せる。`start` の後に `ERROR` になった実行の ID は `failed` に入らないので、前の `start` が後の失敗を流し直す合図にはならない。`start` の読みの直後に `ERROR` になった実行も `failed` に入らず、人へ戻す側（`STOP`）に倒れる。

外の操作を持つステップ（`deliver` で受け取りを確かめられないもの、リリースの 4 つ）は、汎用の `start` だけでは流し直さない。オーガナイザーが知らせ `run_down` の案内に沿って外の状態を確かめ、流し直してよいと判断した実行の ID を `ndf lanes start --resume <計画> --rerun <実行 ID>` で渡したときだけ流し直す。`start` は `--rerun` の ID を、同じ `plan_resumed` の中身 `rerun` に載せる。`rerun` の ID は `failed` に含まれていなければならず、含まれなければ `start` は断る（`Refused`。失敗していない実行を流し直す指示は誤りである）。

- 繰り返しの終わる条件: `advance` の `while` は、`k+1` の実行が無い `ERROR` で止まるか、`ERROR` でない記録に当たるまで進む。`k` が増えるのは `ERROR` の後ろに実行がある間だけで、fork 1 回につき 1 つしか増えない
- 計算量の注意: `durable.failure` は、`ERROR` の記録を見た起動で 1 回だけ呼ぶ。`list_workflow_steps` を `limit=1` で約 2 log2 N 回呼び、行の中身を転送するのは各回 1 行だけである（耐久の層の「失敗したステップの読み方」）。ステップの記録が約 4 万 7 千行あるとき（p9）は約 32 回になる

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `FORK`・`STOP` | 定数 | `plan/run_failed.py` | `"fork"`・`"stop"` |
| `metrics.failure` | 結果 JSON の項目 | `plan/run_failed.py`（`failure_of`） | `workflow`・`step`・`error`（`type`・`summary`）・`rerun`（流し直すのに `--rerun` が必要か）。`step` が `deliver` のときだけ `requests`（`[{"request", "lane"}]`、読めないとき null） |
| 要約の固定の文 | 文字列 | `contracts/causes/workflow_failed.json` と `store_busy.json` の `meaning` | 設計書の「失敗の要約に載せてよいもの」。`error.summary` は例外が持つ `kind` の `meaning`、無ければ「例外の本文は記録 `log` にある」 |

`advance` は、`deliver` の判定のために返送待ちを既に読んでいる。その結果を `requests` として `metrics.failure` に載せれば、見守りプロセスが計画を読み直さずに済む。設計書は載せる項目を `workflow`・`step`・`error`・`rerun` としていて、`requests` の運び方は書いていない。運び方はここで決めた。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 見守りプロセスの子（`advance`）と、直接打った `ndf lanes run` | 実行のキー（`durable.session` の `run_lock`） | 実行のキーのロック（これまでと同じ） | `k+1` の実行が既にあれば fork しない。fork の途中で落ちても、同じ `new_id` で `status` を見て続きを待つ |
| `advance` の判定と `start`（`plan_resumed` の追記） | 計画のイベント | `advance` は排他を取らずに読む（`store.read`）。`start` は `lock_plan` の中で書く | `resumed` は読んだ時点の値。読んだ後に `start` が書いても、次の起動で fork される。`STOP` になった後は、見守りプロセスが `lock_plan` の中で、同じ実行の ID の合図を確かめる（見守りプロセスの節） |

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
| `resumed_for` | `lane.read_plan` が返す `Event` の `kind`・`body` | `lane/__init__.py` の `read_plan` | 使う。イベントの並びを `kind == "plan_resumed"` と `body` の `failed`・`rerun` で見るだけ。時刻は比べない |
| `start` が読む失敗した実行の ID | `durable.workflows`（DBOS を起動せずに記録を読む）・`durable.run_url` | `grep -n "def workflows\|def _records\|def run_url" core/durable.py` | 使う。`workflows` が返す `RunRecord.status` が `ERROR` のものだけを `_read_failed_runs` で選ぶ。`durable` は変えない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `judge` | 上の表の各行を 1 つずつ。`kind` が `store_busy`・`retried` が真で `FORK` | `unreceived` が空・1 件・None。`resumed.failed`・`resumed.rerun` の真・偽の組 | リリースのステップ（`assemble_release` など）は `resumed.failed` が真でも `rerun` が偽なら `STOP`。受け取りを確かめられない `deliver` も同じ。コードの例外は `resumed.failed` が偽なら `STOP` |
| `needs_pending` | `deliver` で、`kind` が `store_busy` かつ `retried` が真の形でないとき真 | 同じ形で `retried` が真なら偽 | — |
| `unreceived` | 受け取りの記録を持たないリクエストだけを返す | 行のあるリクエストは `resumed`、行の無いリクエストは `delivered` で見る | — |
| `failure_of` | `workflow`・`step`・`error.type`・`rerun` を持つ。`deliver` で `requests` が載る | `requests` が None のとき null | 例外の本文（作り物の資格情報・URL のパスワード）が結果 JSON の全体のどこにも無い |
| `RunStopped` | `kind` に対応する `summary` が固定の文だけから成る | — | `str(exc)` を `summary` に使うと落ちる |
| `advance` | 記録が無いなら始め、`ERROR`＋`FORK` なら `k+1` へ fork して前のステップが流れない。`SUCCESS` は記録を返す | 実行 `k+1` が既にあれば fork しない（I2）。ステップの記録が 0 個なら `k+1` を最初から始める | 今回の実行がリトライを使い切った `StoreBusy` で `store_busy`（75）。コードの例外で `workflow_failed`（1）。その実行の ID を `failed` に持つ `plan_resumed` が無い間は fork せず、書かれた後は fork する。失敗より前の `start`（`failed` に ID が無い）では fork しない |
| `deliver` | 送った後の書き込みに `StoreBusy` を起こすと、送る関数は 1 回だけ呼ばれ、結果は `unrecorded`・`record_delivery` が書く | 送る前に `received` が真なら送らない | 送る前の読みの `StoreBusy` はリトライで流し直され、送る関数は 1 回だけ呼ばれる |
| `record_delivery` | `answer_delivered` を 1 件書く | 同じ経路の記録があれば書かない。リクエストが閉じていれば None | 書き込みの `StoreBusy` はステップのリトライで繰り返す |
| `resumed_for` | `failed` に ID を含む `plan_resumed` で `failed` が真、`rerun` に含むもので `rerun` も真 | ほかの実行の ID だけを持つ `plan_resumed` では両方偽。中身の無い `plan_resumed`（項目の欠け）も偽 | — |
| `deliver`（受け取りの確かめ） | `pending` から引いた `Delivery` が受け取りの記録を持てば送らない | `pending` に対象が無ければ `stale` を返して送らない | `found`（`lane.Request`）を `received` に渡さない（型の検査で落ちる） |

## `start` と再開の合図（`plan/__init__.py`・`plan/cli.py`・`cli_parser.py`・`progress.json`）

満たす決定: 決定 5・7、受け入れ条件 8、不変条件 I4

分け方の理由: `start_plan` は、`lock_plan` を取る唯一の `start` のエントリポイントなので、`plan_resumed` の追記と知らせを閉じる処理を同じトランザクションに置く（決定 7 の順序）。`plan_resumed` に載せる失敗した実行の ID は、DBOS の記録（計画の DB とは別のファイル）から読むので、トランザクションを開く前の前処理（`_BEFORE`）で読み、引数で渡す。

見守りプロセスの起動は、知らせを閉じたかによらず、毎回 `--succeed` を付けて行う。これまでの案は、`start_plan` が知らせを閉じたか（`closed_down`）を返し、真のときだけ `--succeed` で起動していた。この案では、知らせを閉じた後に `save_start` か起動が失敗すると、打ち直した `start` では知らせがもう閉じているので `closed_down` が偽になる。前の見守りプロセスがまだ `keep.lock` を持っていれば、`keep.alive` が真を返して起動を省き、その後に前の見守りプロセスが終わると、見守りプロセスがいなくなる。毎回 `--succeed` で起動すれば、`start` を何回打ち直しても、前の見守りプロセスが終わった後に後継が排他を取る。前の見守りプロセスが動き続けるときは、後継は 30 秒（`plan.keep-succeed`）待って `already` で終わるだけである。この待ちはファイルの排他を 1 秒おきに試すだけで、DB を読まない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `start_plan` | `plan/__init__.py` | 変更 | `start_plan(conn, pid, merge=None, failed: Sequence[str] = (), rerun: Sequence[str] = ()) -> str`（戻り値は変えない） | `plan_resumed`（中身は `failed`・`rerun`）を書く |
| `start_from`・`resume_plan` | `plan/__init__.py` | 変更 | 引数 `failed`・`rerun` を足して `start_plan` へ渡す。戻り値は変えない | — |
| `_read_failed_runs` | `plan/cli.py` | 新設 | `_read_failed_runs(a: argparse.Namespace, cwd: Path) -> None` | `start` の前処理。計画の耐久ワークフローの記録から状態が `ERROR` の実行の ID を読み、`a.failed_runs` に置く。記録が無ければ空 |
| `_cmd_create` | `plan/cli.py` | 変更 | 変えない | `a.failed_runs` と `a.rerun` を `start_from`・`resume_plan` へ渡す |
| `_detach_keep` | `plan/cli.py` | 変更 | 変えない | `keep.alive` によらず、毎回 `keep.detach(..., succeed=True)` を呼ぶ。`keep_pid` は、これまでどおり起動の前に見守りプロセスが動いていれば null にする |
| `_cmd_keep` | `plan/cli.py` | 変更 | 変えない | `a.succeed` を `keep.run` へ渡す |
| `parser` | `plan/cli_parser.py` | 変更 | — | `start` に `--rerun <実行 ID>`（繰り返せる）、`keep` に `--succeed` を足す |

- `start_plan`
  - 事前条件: 呼び手のトランザクションの中（`store.transaction`）。`rerun` の ID はすべて `failed` に含まれる
  - 事後条件: `lock_plan` を取った後に、イベント `plan_resumed`（書き込み元は `organizer`、中身は `{"failed": [...], "rerun": [...]}`）を 1 件書く。計画が動いていても書く。起動し直しをやめた知らせ（`gave_up_down`）が開いていれば、これまでどおり同じトランザクションで閉じる
  - 副作用: 計画のイベントを 1 件以上追記する
- `_read_failed_runs`
  - 副作用: `durable.workflows(durable.run_url(root, run.run_key(plan)), run.run_key(plan))` を読み（DBOS を起動しない）、状態が `ERROR` の記録の `workflow_id` だけを選ぶ。計画の DB へは書かない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `start_plan` | 計画が `pending`・`paused`・`running` でない | 完了・取り消し済み | これまでの検査 | 呼び出し元へ返す（`Refused`） | これまでと同じ | これまでと同じ |
| `start_plan` | `--rerun` の ID が `failed` に無い | 失敗していない実行・別の計画の実行を指した | 書く前の検査 | 呼び出し元へ返す（`Refused`） | `refused`。何も書かない | ID を直して打ち直す |
| `_read_failed_runs` | 記録を読めない | 記録のファイルが無い・壊れている | `durable.workflows` | 既定値で続ける（`failed` を空にする） | 出力なし | `--rerun` を付けていれば上の行で断る。付けていなければ、合図の無い `plan_resumed` が書かれ、`advance` は人へ戻す側に倒れる |
| `_detach_keep` | 見守りプロセスを起動できない | 保存先を書けない・起動に失敗 | `OSError` | 止める（`KeepStartError`。これまでと同じ） | `precondition` | 計画は始まっているので `start` を打ち直す。`plan_resumed` が 1 件増え、打ち直しでも `--succeed` で起動するので、前の見守りプロセスが終わる途中でも後継が継ぐ |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `start_plan` と見守りプロセスの知らせの書き込み（`_open_run_down`） | 計画のイベント | どちらも先に `lane.lock_plan`。SQLite は `BEGIN IMMEDIATE` で直列になり、PostgreSQL は計画のキーのアドバイザリロックで待ち合う（決定 7） | 先に確定した側が、次の子を起動する役を決める（決定 7 の表）。`start` を打ち直しても、`plan_resumed` が増え、`--succeed` の後継が 1 本増えるだけである。後継は `keep.lock` を取れたものだけが見守るので、二重に見守ることは無い |
| `_read_failed_runs` と、耐久ワークフローの失敗 | DBOS の記録 | 取らない | 読んだ後に `ERROR` になった実行は `failed` に入らず、その実行は人へ戻す側に倒れる（もう 1 回 `start` を打てば合図が残る） |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `plan_resumed` | イベントの種類 | `contracts/workflow/progress.json` | `{"level": "plan", "kind": "plan_resumed", "actors": ["organizer"], "scope": "table"}`。状態を変えない（`state` を持たない）。中身は `failed`（`start` の時点で `ERROR` の実行の ID の並び）と `rerun`（`--rerun` の ID の並び） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `resumed_for`・`_read_failed_runs` | 計画のイベントを読む `lane.read_plan`、DBOS の記録を読む `durable.workflows` | 上の節のとおり | 上の節に書いた |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `start_plan` | 動いていない計画で `plan_started` と `plan_resumed` が書かれる。動いている計画でも `plan_resumed` だけが書かれる。中身に `failed`・`rerun` が載る | `failed` が空でも `plan_resumed` は書かれる。開いた `gave_up` の知らせは閉じる | 完了した計画は `Refused`。`failed` に無い `rerun` の ID は `Refused` で何も書かない |
| `_read_failed_runs` | `ERROR` の実行の ID だけを置く | 記録が無ければ空 | — |
| `_detach_keep` | 見守りプロセスが動いていても動いていなくても、`succeed=True` で 1 回起動する | 動いていれば `keep_pid` は null | 起動に失敗すると `KeepStartError`。知らせを閉じた後に起動が失敗し、前の見守りプロセスが `keep.lock` を持ったまま `start` を打ち直すと、`--succeed` の後継が起動され、前の見守りプロセスが終わった後に排他を取って次の子を起動する（排他・起動・子は関数を差し替える） |

## 見守りプロセス（`plan/keep.py`・`plan/keep_decide.py`・契約と手順書）

満たす決定: 決定 6・7、受け入れ条件 10・11、不変条件 I4

分け方の理由: 判断（すぐ諦めるか）と知らせの理由の文は `keep_decide`（純粋）が持ち、`keep` は読み書きと起動だけを持つ（これまでと同じ分け）。子の止まりの種類は、これまで読んでいた要約の文でなく、結果 JSON の `cause.kind` から読む（決定 6）。知らせの理由（`reason`）も、子の `summary` をコピーせず、見守りプロセスが止まりの種類と確かめた項目から組む。子が古いバージョンか、汎用の失敗の結果を返したときも、例外の本文が知らせに入らないようにするためである。知らせを開くときの `plan_resumed` の確かめは、`_open_run_down` が同じトランザクションで行う（決定 7 の順序 2・3）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Seen` | `plan/keep_decide.py` | 変更（型） | 末尾に `kind: Optional[str] = None`・`failure: Optional[dict] = None` を足す | 子の止まりの種類と失敗の要約を持つ |
| `_exited` | `plan/keep_decide.py` | 変更 | 変えない | `seen.kind` が `workflow_failed` なら、回数を数えずに `give_up` を返す |
| `cause_of` | `plan/keep_decide.py` | 新設 | `cause_of(kind: Optional[str]) -> str` | 止まりの種類を知らせの `cause`（`store_busy`・`workflow_failed`・`other`）へ変える |
| `notice_of` | `plan/keep_decide.py` | 新設 | `notice_of(cause: str, code: Optional[int], failure: Optional[dict]) -> tuple[str, dict[str, Any]]` | 知らせの理由の文と、知らせへ載せる失敗の項目を組む。子の `summary` は使わない |
| `_read_outcome` | `plan/keep.py` | 変更 | `-> tuple[Optional[str], Optional[int], Optional[str], Optional[dict]]`（これまでは終わりの語と、`summary` から作った理由の 2 要素） | 結果 JSON から、終わりの語・終了コード・`cause.kind`・`metrics.failure` を読む。`summary` は読まない |
| `_open_run_down` | `plan/keep.py` | 変更 | `_open_run_down(where, plan, body, reason, workflow: Optional[str] = None, rerun: bool = False) -> bool`（`Ports.open_run_down` も同じ形） | `workflow` があれば、計画の排他の中で `plan.resumed_for(events, workflow)` を読む。`rerun` が偽なら `failed`、真なら `rerun` が真のとき、開かず偽を返す。無ければ開いて真 |
| `_hand_give_up` | `plan/keep.py` | 変更 | 変えない | 知らせに `cause` と失敗の要約を載せる。`start` が先だったときは諦めず、次の子を起動する。書き込みが混雑したら、子を起動せずに書き込みだけを読み直しの間隔の後に試し直す |
| `hold_lock_until` | `plan/keep.py` | 新設 | `hold_lock_until(record: Path, seconds: float, interval: float, ports: Ports) -> Optional[IO[str]]` | `hold_lock` が取れるまで `interval` 秒おきに `seconds` 秒まで試す。取れなければ None |
| `detach` | `plan/keep.py` | 変更 | `detach(plan, cwd, env, succeed: bool = False) -> int` | `succeed` が真なら引数 `--succeed` を足して起動する |
| `run` | `plan/keep.py` | 変更 | `run(where, plan, ports=PORTS, lock_fd=None, succeed: bool = False)` | `succeed` が真なら `hold_lock_until` で排他を取る。取れなければ `already` |

- `_open_run_down`
  - 事前条件: 見守りプロセスの排他（`keep.lock`）を持っている
  - 事後条件: 開く場合、`lock_plan` を取った同じトランザクションで知らせを書いてコミットする。`workflow` を渡した呼び出しが偽を返すとき、何も書かない
  - 副作用: 計画のイベントを 1 件追記する（開くとき）
- `_hand_give_up`
  - 事後条件: 開いた知らせ（`gave_up` が真）が「この見守りプロセスは終わる」フラグを兼ねる（決定 7）。`start` が先だったときは `self.ended` を置かず、`self.child` を None にし、失敗の回数を 0 に戻して、次の見回りで子を起動する。`_open_run_down` が `StoreBusy` を受けたときは、組んだ知らせ（本文・理由・`workflow`・`rerun`）を `self.pending_notice` に持ち、`self.ended` を置かず、子も起動しない。次の見回りは、子を起動する前に `pending_notice` の書き込みだけを試し直す
  - 副作用: `run.log` へ 1 行、DB の計画へ知らせを書く。知らせの本文は `body`（下の「内部のデータと定数」）

`_open_run_down` の引数を足すのは、`start` が先に確定したかの確かめと知らせを開く書き込みを、1 つのトランザクションに置くためである（別々に読むと、読みと書きの間に `start` が入る。決定 7）。確かめは、時刻ではなく失敗した実行の ID で行う（失敗の判定の節の「再開の合図は、時刻ではなく失敗した実行の ID で結び付ける」）。`rerun` は子の `metrics.failure.rerun` をそのまま渡す。外の操作を持つステップの失敗は、`--rerun` の付いた `start` だけを先に確定した `start` として数える。呼び出しは `_hand_tell`（形の番号の違い）も使うので、`workflow` の既定値を None にして、そのときは確かめず必ず開く。

知らせの書き込みを同じ見守りプロセスの中で試し直すのは、見守りプロセスを終わらせると、起動し直せない場合があるからである。既存の `keep.ensure` は、秘密の環境変数があった環境で始めた計画（`start.json` に残せない変数を持つ計画）では見守りプロセスを自動で起動し直さず、警告だけを返す。そのため、書き込みの混雑で見守りプロセスが終わると、オーガナイザーは停止の理由も再開のコマンドも受け取れず、利用者が元の環境で `start` を打ち直すまで計画が止まる。同じ見守りプロセスが子の結果を持ったまま書き込みだけを試し直せば、利用者の操作は要らない（Value 1）。試し直しの間隔は `cause.store-busy` の値（30 秒から 2 倍、120 秒で頭打ち）を使い、回数の上限は持たない。試し直しの間も `keep.lock` を持ち続けるので、ほかの見守りプロセスは起動しない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_read_outcome` | 子の出力に結果 JSON が無い・`cause` が無い | 子が結果を出さずに落ちた | `launch.last_json` | 既定値で続ける（`kind` と `failure` を None にし、`cause` は `other`） | 知らせの `cause` は `other` | 5 回まで起動し直す（これまでと同じ） |
| `_read_outcome` | `metrics.failure` の形が想定と違う | 古いバージョンの子 | 読むとき | 既定値で続ける（`failure` を None にする。知らせは `cause` と `reason` だけ） | 同上 | 同上 |
| `notice_of` | `failure` の `workflow`・`step`・`error.type`・`requests` の値が決まった形（英数字・`_`・`.`・`:`・`-` だけで 200 文字以内）に合わない | 古い子・汎用の失敗の結果・壊れた結果 | 組むとき | 既定値で続ける（合わない項目を載せない。`workflow` が無ければ `cause` を `other` にする） | 知らせに載る項目が減る | — |
| `_open_run_down` | 書き込みが `StoreBusy` を受ける | 混雑 | `store.transaction` | `_hand_give_up` が受け止め、同じ見守りプロセスの中で書き込みだけを試し直す（子は起動しない） | `run.log` へ 1 行（試し直すこと） | 知らせは書かれていないので、試し直しで開く。その間に `start` が確定すれば、試し直しの確かめで開かずに次の子を起動する |
| `hold_lock_until` | 上限まで取れない | 別の見守りプロセスが動いている | 上限の判定 | 既定値で続ける（None を返し、`run` が `already` で終わる） | `already`（これまでと同じ） | 打ち直せる |
| `detach` | 起動に失敗 | 保存先を書けない | `subprocess.Popen` | 呼び出し元へ返す（`OSError`。`_detach_keep` が `KeepStartError` にする） | `precondition` | `start` を打ち直す |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_exited` | `outcome` が終わりの語 | `finish`（これまでと同じ） |
| `_exited` | `kind` が `workflow_failed` | `give_up`（回数を数えない。理由は `notice_of` が組む） |
| `_exited` | それ以外・回数が上限（5） | `give_up` |
| `_exited` | それ以外・回数が上限未満 | `wait`（間隔を広げる） |
| `cause_of` | `store_busy` | `store_busy` |
| `cause_of` | `workflow_failed` | `workflow_failed` |
| `cause_of` | それ以外・None | `other` |
| `_hand_give_up` | `cause` が `workflow_failed`・`failure.workflow` がある | `workflow` と `rerun` を渡して `_open_run_down`。偽なら見守りを続ける |
| `_hand_give_up` | それ以外 | `workflow` なしで開き、`ended` を置く（これまでと同じ） |
| `_hand_give_up` | `_open_run_down` が `StoreBusy` | `pending_notice` を置き、間隔の後に書き込みだけを試し直す |
| `notice_of` | `cause` が `store_busy`・`other` | 理由は「終了コード <code>（<止まりの種類の表の `meaning`>）」。`other` は「見守りプロセスの子が異常に終わった」の固定の文 |
| `notice_of` | `cause` が `workflow_failed` | 理由は `workflow_failed` の `meaning` に、確かめたステップの名前と `error.type` を足した文。`error.summary` は子の値を使わず、`causes` の表から組み直す |
| `run` | `succeed` が偽 | `hold_lock`（待たない。これまでと同じ） |
| `run` | `succeed` が真 | `hold_lock_until`（待つ） |

- 繰り返しの終わる条件: `hold_lock_until` は、取れるか `seconds` を過ぎたら終わる。待ちの回数は `seconds / interval` で、間隔は `clock` と `sleep` のインターフェースで差し替える

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 知らせ `run_down` の本文 | 辞書 | `plan/keep.py`（`_hand_give_up`）。項目は `keep_decide.notice_of` が組む | `kind`・`gave_up`・`reason`・`log` に `cause` を足す。`workflow_failed` なら `workflow`・`step`・`error`・`command` を足し、`step` が `deliver` なら `requests` も足す。`command` は、`failure.rerun` が偽なら `ndf lanes start --resume <計画>`、真なら `ndf lanes start --resume <計画> --rerun <workflow>` で、真のときは `reason` に「外の操作が済んでいないことを確かめてから打つ」固定の文を足す。`failure.requests` が None なら、`reason` に「`ndf lanes status <計画>` で返送待ちのリクエストを確かめる」固定の文を足す |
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
| `_hand_give_up` | 諦めた理由・`start` が先だったときの続行・知らせの書き込みを試し直すこと | `run.log`（`_runlog`）、計画の知らせ `run_down` | 例外の本文。`error` は `type` と固定の文だけ |
| `_read_outcome` | 出さない | — | 子の結果の `summary`（読まない。古い子や汎用の失敗の結果は本文を載せうる） |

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
| `notice_of` | 3 つの原因ごとの理由と項目 | `rerun` が真で `command` に `--rerun <workflow>` が付く | 旧形式の子の `summary`・汎用の失敗の `summary`・`failure` の各項目に作り物の資格情報（`ghp_` で始まる文字列・URL のパスワード）を入れても、知らせの全体（`reason` を含む）とリクエストの理由のどこにも無い |
| `_open_run_down` | `workflow` が無ければ必ず開く。あれば、その ID を `failed` に持つ `plan_resumed` が無いとき開く | ほかの実行の ID だけを持つ `plan_resumed` では開く。`rerun` が真のときは、`failed` だけに ID を持つ `plan_resumed` では開く | 合図があれば開かず偽。PostgreSQL の偽の接続で `lock_plan` が先に呼ばれる |
| `_hand_give_up` | 知らせに `cause` と、`workflow_failed` なら `step`・`error`・`command` が載る。`deliver` なら `requests` も載る | `requests` が None で `reason` に固定の文が入る | `start` が先なら知らせを開かず、次の子を起動する。`_open_run_down` に 1 回 `StoreBusy` を起こすと、見守りプロセスは終わらず、子を起動せずに次の見回りで書き込み、知らせが 1 件だけ開く |
| `hold_lock_until` | 2 回失敗した後に取れれば取る（待ちは差し替えた `sleep`・`clock`） | 上限ちょうどで 1 回だけ最後に試す | 上限まで取れなければ None |
| `detach`・`run` | `succeed` が真で引数 `--succeed` が付き、排他を待つ。偽なら待たない | — | 取れなければ `already` |
| 決定 7（順序） | 偽の子が `workflow_failed` を返した後、(1) 知らせを開くより前・(2) コミット後で排他を放す前・(3) 排他を放した後のそれぞれで `start` を打つと、次の子が起動し、`ndf lanes keep` の起動は `start` 1 回につき 1 回で、見守る見守りプロセスは常に 1 本で、知らせが残らない | (2) の後に `save_start` か起動が失敗し、前の見守りプロセスが排他を持つ間に `start` を打ち直しても、後継が継ぐ | 終わる側の見守りプロセスが後継を起動すると、テストが落ちる |
