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
            ├── run_assemble.py                リリースの耐久ステップ（打ち切りの 2 つの装飾）
            ├── run_failed.py                  *  失敗の記録の判定（純粋な関数）
            ├── keep.py・keep_decide.py        見守りプロセス
```

依存の向き: `plan/cli.py` → `plan/keep.py`・`plan/run.py`・`plan/wait.py` → `plan/run_failed.py`・`plan/keep_decide.py` → `core/durable.py`・`progress/store.py`。`core/durable.py` は `progress` を import しない（これまでと同じ）。`run_failed.py` と `keep_decide.py` は DB もファイルも読まない純粋な関数だけを持つ。循環は無い。

分け方の理由: 失敗の記録の判定（一時的か・fork してよいか）は、`run_failed.py` に分ける。これまでの `run.py` は 969 行で分岐が多く、この判定は `run_decide.py`・`keep_decide.py` と同じく純粋な関数で表の形に書けるためである。同じ理由で、受け取りの記録の判定を `deliver.py` の 1 関数にまとめるので、`deliver.py` も足す（Value 11）。この判定は、`close_delivered` と `deliver` と失敗の記録の判定の 3 か所が同じ条件を使う。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/progress/store.py` | 変更 | 読むだけの処理のエントリポイントと、待ちの中の混雑の吸収を持つ | `store_deadline` | モジュール | `read`（新設）・`read_or_defer`（新設）・`_read_version`（変更） |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | 変更 | 読むだけの 3 つの読みを `read` へ移し、`start` の前に失敗した実行の ID を読み、`start` の後に見守りプロセスを起動し、`workflow_failed` を結果へ変える | `store`・`keep`・`run`・`run_failed`・`durable` | モジュール | `_cmd_status`・`_cmd_wait`・`_ensure_keeper`・`_cmd_create`・`_detach_keep`・`_cmd_keep`（変更）、`_read_start`（新設）。`_STOPPED`・`STOPPABLE` に `run_failed.RunStopped` を足す |
| `plugins/ndf/src/ndf/progress/plan/cli_parser.py` | 変更 | `start` に `--rerun`、`keep` に `--succeed` を足す | なし | モジュール | `parser`（引数を足すだけ。名前だけ置く） |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | `start` が、失敗した実行の ID を載せた `plan_resumed` を書く | `lane`・`model` | モジュール | `start_plan`・`start_from`・`resume_plan`（変更）、`Resumed`（型）・`resumed_for`（新設） |
| `plugins/ndf/contracts/workflow/progress.json` | 変更 | イベント `plan_resumed` を足す | なし | 設定 | 行を 1 つ足す |
| `plugins/ndf/src/ndf/progress/plan/wait.py` | 変更 | `ndf lanes wait` の待ちが、上限の秒の中の混雑を吸収する | `store` | モジュール | `wait`（変更） |
| `plugins/ndf/src/ndf/progress/run.py` | 変更 | `ndf progress wait` の読み直しを `read` へ移し、混雑を吸収する | `store` | モジュール | `wait`（変更） |
| `plugins/ndf/src/ndf/progress/run_view.py` | 変更 | フェーズの境の読みを `read` へ移す | `store` | モジュール | `peek_phase`（変更） |
| `plugins/ndf/src/ndf/core/durable.py` | 変更 | 止まりの種類を指定したリトライ・失敗の読み・fork と、DBOS のログの例外の本文を落とすフィルターを持つ | DBOS・`contracts.causes` | モジュール | `retrying_step`・`retrying_names`・`step_names`・`failure`・`fork`・`_apply`・`_retry_values`・`_quiet_dbos_log`（新設）、`Failure`（型・新設）、`_Deferred.bind`・`_decorate`・`launch`（変更） |
| `plugins/ndf/src/ndf/progress/plan/deliver.py` | 変更 | 受け取りの記録の有無を 1 か所で判定する | `lane` | モジュール | `received`（新設）、`close_delivered`（`received` を使う。振る舞いは同じ） |
| `plugins/ndf/src/ndf/progress/plan/run_assemble.py` | 変更 | 打ち切りの 2 ステップ（`give_up_assembly`・`give_up_settlement`）の装飾を `retrying_step` にする | `durable` | モジュール | `give_up_assembly`・`give_up_settlement`（装飾だけ） |
| `plugins/ndf/src/ndf/progress/plan/run.py` | 変更 | 耐久ステップのリトライと、`deliver` の分割と、`advance` の失敗の扱い | `durable`・`store`・`run_failed`・`deliver` | モジュール | `deliver`・`_delivered`・`_perform`・`advance`（変更）、`record_delivery`・`attempt_of`（新設。`attempt_of` は `workflow_id` の逆で、計画の実行の ID なら番号を返す）、12 個のステップの装飾（名前だけ。残る 2 つは `run_assemble.py`） |
| `plugins/ndf/src/ndf/progress/plan/run_failed.py` | 新設 | 失敗の記録を、fork するか・人へ戻すかに判定し、結果の要約を組む | `durable`・`store`・`lane`・`causes`・`plan`（`Resumed`） | モジュール | `judge`・`needs_pending`・`needs_rerun`・`failure_of`・`RunStopped`（型）・`unreceived`（新設） |
| `plugins/ndf/src/ndf/progress/plan/keep.py` | 変更 | 子の止まりの種類と失敗の要約を読み、知らせを書き（混雑したら試し直し）、`--succeed` を扱う | `keep_decide`・`plan` | モジュール | `_read_outcome`・`_open_run_down`・`_hand_give_up`・`detach`・`run`・`_Keeper`（変更）、`_run_down_told`（変更）、`hold_lock_until`・`holder`・`succession`・`waiting_successor`・`mark_successor`・`clear_successor`（新設） |
| `plugins/ndf/src/ndf/progress/plan/keep_decide.py` | 変更 | 止まりの種類で、すぐ諦めるかを決め、知らせの理由と項目を組む | `causes` | モジュール | `Seen`・`_exited`（変更）、`cause_of`・`notice_of`・`Known`（新設） |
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
| `DEFERRED` | `progress/store.py` | 新設 | モジュールの定数（`Deferred` 型の唯一の値） | 「混雑でこの回は読めなかった」を表す印。`None` は読めた結果として使われるので（`peek_phase` が「フェーズの境ではない・待ちが無い」で返す）、`None` とは別の値にする |
| `read_or_defer` | `progress/store.py` | 新設 | `read_or_defer(call: Callable[[float], T], deadline: float, clock: Callable[[], float]) -> T \| Deferred` | 読みの期限を求めて `call(読みの期限)` を呼ぶ。`StoreBusy` を受けた時点で待ちの期限 `deadline` の前なら `DEFERRED`（この回は読めなかった）を返し、期限を過ぎていれば外へ出す。`call` の戻り値は `None` を含めてそのまま返す |
| `_read_version` | `progress/store.py` | 変更 | `_read_version(engine: sa.Engine) -> Optional[int]`（変えない） | 接続に `READ_ONLY` を付けて読み、`BEGIN IMMEDIATE` を打たない |
| `wait` | `progress/plan/wait.py` | 変更 | `read` の型を `Callable[[float], Seen]`（読みの期限を受け取る）にする。ほかは変えない | ループの先頭の読みを `read_or_defer` で包み、`DEFERRED` の回は間隔の後に読み直す |
| `wait` | `progress/run.py` | 変更 | 変えない | DB を読む 3 か所（下の表）を `store.read` と `read_or_defer` で包む |
| `_ensure_keeper` | `progress/plan/cli.py` | 変更 | 変えない | `_cmd_wait` の後は打たない（`_cmd_run` と同じ扱い） |

- `read`
  - 事前条件: `store` は `open_store` か `open_existing` で開いたもの。`body` は読むだけの関数で、書き込みの文を打たない（下の注）
  - 事後条件: SQLite のとき、別の接続が `BEGIN IMMEDIATE` を持っていても `body` が動く。PostgreSQL のとき、`transaction` と同じ接続・同じ失敗の形（`StoreUnreachable` など）になり、`deadline` は使わない
  - 副作用: SQLite は `deadline`（省けば `time.monotonic() + limits.seconds("progress.busy-timeout")`）を期限として `read_within` を呼ぶ。期限を超えれば `StoreBusy`
- `read_or_defer`
  - 事後条件: 読みの期限は `min(clock() + busy-timeout, deadline + busy-timeout)` である。この期限は、読み始める前の確かめと、SQLite の接続時に設定する `busy_timeout`（各 SQL 文がロックを待つ長さ）にだけ使われる。`busy_timeout` には接続時の残り時間を入れ、接続後に計算し直さない。そのため、1 つの読みが複数の SQL 文を打つと、ロックの待ちの合計は読みの期限を越えうる。読みの SQL 文の実行も期限で打ち切らないので、ロックの待ちが終わる時刻も、読み全体が終わる時刻も保証しない（設計書の決定 2）。`StoreBusy` を受けたときは、受けた時点の `clock()` で判定する（読み始める前の時刻では判定しない）。`StoreBusy` 以外の例外は何も変えずに外へ出す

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
| `ndf lanes wait`（`wait.wait`） | ループの先頭の `read`（`_cmd_wait` の `read`。`wait.read_seen`・`lane.read_plan`） | `store.read` | `read_or_defer` で包む。`DEFERRED` の回は `keeper_step` を呼ばず `flag` も変えない |
| `ndf progress wait`（`progress.run.wait`） | ループの前の `read`（既定の `after` を求める） | `store.read` | `read_or_defer` で包み、`DEFERRED` の間だけ繰り返す |
| 同上 | ループの後の `read` と `run_view.peek_phase` | `store.read` | それぞれを `read_or_defer` で包み、`DEFERRED` の間だけ繰り返す。`peek_phase` が `None` を返したとき（フェーズの境ではない・待ちが無い）は読めた結果なので、読み直さずにそのまま結果を返す。ループを抜けた時点が待ちの期限の前なら、期限まで吸収する |

繰り返すかどうかは、戻り値が `DEFERRED` かどうか（`is store.DEFERRED`）だけで決める。`None` を読み直しの条件にしない。`DEFERRED` の回は、`sleep(min(interval, max(0, deadline - clock())))` の後に読み直す。待ちの期限を越えて眠らないためである。この扱いで、待ちのループの各読みは、接続時の残り時間（最大 30 秒）を各 SQL 文のロックの待ちの長さに使う。これまでも、各 SQL 文は最大 30 秒ロックを待っていたので、1 回の待ちの長さは伸びない。接続後に残り時間は計算し直さず、SQL 文の実行も期限で打ち切らないので、「待ちの上限の秒 + busy-timeout（30 秒）」はロックの待ちの上限でも、コマンドが終わる時刻の上限でもない（設計書の決定 2）。待ちの前に DB を開く処理（`open_store`）と、PostgreSQL の読みは、読みの期限の対象に含めない（設計書の決定 2）。どちらもこれまでと同じ区切り（開く処理は共有ロックと既定の `busy_timeout`、PostgreSQL は接続の時間切れ）のまま変えない。

`_cmd_wait` の後に `_ensure_keeper` を打たないのは、待ちの最後の読みが既に `keep.ensure` を通していて、その結果を `seen.keeper` と警告（`KEEPER_DOWN`）として返すからである。これまでは、同じ確かめのために DB をもう 1 回開いて読み、この読みが混雑すると、待ちで得た知らせを返せずに終了コード 75 で終わっていた。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read` | 期限（30 秒）を超えても読めない | 書き込みの排他と別に、WAL のチェックポイントなどで読みも待たされた（まれ。STD2） | `read_within` の `_within_deadline` | 呼び出し元へ返す（`StoreBusy`） | `store_busy`・終了コード 75（これまでと同じ） | 何も書かないので打ち直せる |
| `read`（PostgreSQL） | 接続の時間切れ・取り消し | DB へ繋げない | `transaction` の `_translated` | 呼び出し元へ返す（`StoreUnreachable`） | `store_unreachable`（これまでと同じ） | 打ち直せる |
| `read_or_defer` | 受けた時点が待ちの期限より前の `StoreBusy` | 一時的な混雑 | `read_or_defer` が受けた時点の `clock()` | 既定値で続ける（`DEFERRED` を返し、呼び出し元が間隔の後に読み直す） | 出力なし | 読み直しが繰り返せる |
| `read_or_defer` | 受けた時点が待ちの期限を過ぎた `StoreBusy` | 混雑が上限より長く続いた | 同上 | 呼び出し元へ返す | `store_busy`・終了コード 75（これまでと同じ） | 待ち直せる |
| `_read_version` | `READ_ONLY` の接続で `BEGIN` が失敗 | DB が壊れている・開けない | `open_store` の `_translated` | 呼び出し元へ返す（これまでと同じ失敗の形） | これまでと同じ | これまでと同じ |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `read` | `store.path` が SQLite（`sqlite_path(url)` が None でない） | `read_within(store, body, deadline か monotonic() + 30 秒)` |
| `read` | PostgreSQL | `with transaction(store) as conn: return body(conn)` |
| `read_or_defer` | `StoreBusy` が起きない | `call(読みの期限)` の戻り値（`None` もそのまま返す） |
| `read_or_defer` | `StoreBusy`・受けた時点の `clock()` が `deadline` より前 | `DEFERRED` |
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
| `read_or_defer` | 例外が無ければ戻り値。`call` が `None` を返せば `None` が返り、`DEFERRED` にならない | 読み始めは待ちの期限の前で、`StoreBusy` を受けた時点が待ちの期限の後なら外へ出る（差し替えた `clock` を `call` の中で進める）。`StoreBusy` を受けた時点が読みの期限の前でも待ちの期限の後なら外へ出し、`DEFERRED` にしない。`call` に渡す読みの期限が `deadline + busy-timeout` を越えない（渡した値を記録して確かめる。SQL 文の打ち切りは確かめない） | `StoreBusy` 以外の例外は期限の前後の両方で外へ出る |
| `wait`（plan） | 1 回目の読みが `StoreBusy`・2 回目で待つ先が解け、通常の結果が返る | 受けた時点が期限の後の `StoreBusy` なら `store_busy` で終わる。`StoreBusy` の回は `keeper_step` に渡さない。眠る秒は期限までの残りを越えない | — |
| `wait`（run） | ループの前の `read`、ループの後の `read`、`peek_phase` のそれぞれで 1 回の `StoreBusy` を吸収して通常の結果が返る。フェーズの境ではない・待ちが無いために `peek_phase` が `None` を返すときは、`peek_phase` を 1 回だけ呼んで結果を返す（差し替えた `peek_phase` の呼び出し回数と `sleep` が呼ばれないことで確かめ、本物の時間は待たない） | `timeout` が 0 のときは吸収しない | — |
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
| `step_names` | `core/durable.py` | 新設 | `step_names() -> frozenset[str]` | `step` か `retrying_step` を付けたステップの名前の一覧を返す（装飾の時点で登録する。見守りプロセスが知らせの `step` を解決するのに使う） |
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

`failure` は、公開の `list_workflow_steps` の `limit` と `offset` で、末尾の 1 行だけを読む。件数とオフセットは `limit` と `offset` で指定できるが、並び順は `function_id` の昇順に固定されている（DBOS 3.1.0 と 3.4.0 の `_sys_db.list_workflow_steps`。降順の指定は無い）。そのため、末尾のオフセットを先に求めてから 1 件を取得する。

`DBOS.list_workflow_steps(load_output=False)` をまとめて呼ぶ形は採らない。両方のバージョンとも、`load_output` が偽のときは各 `StepInfo` の `error` にも None を入れるので、失敗したステップの例外を読めない。SQL も `load_output` によらず `output` 列と `error` 列を取るので、出力の転送を省けない。DBOS の内部の表を NDF が直接読む形も、3.4.0 の分割のキーのような表の変更で壊れるので採らない。`StepInfo` は両方のバージョンで `TypedDict` なので、項目はキー（`step["function_id"]` など）で読む。

1. `DBOS.get_workflow_status(workflow_id)` で状態を読み、`ERROR` でなければ None を返す
2. `list_workflow_steps(workflow_id, load_output=False, limit=1, offset=0)` を呼ぶ。空なら、ステップの記録が 1 つも無い `ERROR` なので、それ以上は問い合わせず、`function_id` を None にした `Failure` を返す（`step` は空の文字列。例外の項目は、手順 1 で読んだ実行の状態の `error` から読む）
3. 空でなければ、`offset` を 1・3・7…と倍に広げて、空が返るまで呼ぶ。続けて、最後に行があった `offset` と空だった `offset` の間を二分探索し、行がある最後の `offset` を求める。どの呼び出しも 1 行しか返さない
4. 求めた `offset` で `list_workflow_steps(workflow_id, load_output=True, limit=1, offset=…)` を呼び、最後の行の `function_id`・`function_name`・`error`（例外）を読む

呼び出しの回数は、行の数を N として約 2 log2 N 回である。`OFFSET` は先頭から行をたどるので、1 回の問い合わせの時間は `offset` とともに伸びる。そこで、採否は問い合わせの回数とたどる行の数を含めた実測で決めた。2026-12-10 に、このリポジトリの手元の計画の耐久ワークフローの記録（1 つの実行に 51,377 行、出力は 1 行あたり平均約 940 バイト）の写しを取り、`DBOSClient.list_workflow_steps` で 5 回ずつ測った（中央値）。

| 読み方 | DBOS 3.4.0 | DBOS 3.1.0 | 問い合わせの回数 |
| --- | --- | --- | --- |
| 一括取得（`load_output=False`。例外は読めない） | 216 ms | 332 ms | 1 |
| 一括取得（`load_output=True`） | 821 ms | 1,109 ms | 1 |
| この設計の末尾探索（手順 2〜4） | 48 ms | 74 ms | 33 |

末尾探索は、例外を読めない一括取得よりも速く、例外を読める一括取得の約 6〜17 分の 1 の時間で済む。転送する行も、一括取得の 51,377 行（出力の列だけで約 48 MB）に対し、33 行である。読むのは `ERROR` の記録を見た起動で 1 回だけなので、採る。PostgreSQL の記録では測っていない（「未確認のまま残ること」）。

#### DBOS のリトライの警告とトレース

DBOS 3.1.0 と 3.4.0 は、ステップをリトライするたびに、`dbos` ロガーへ `exc_info=error` を付けた警告（`Step being automatically retried`）を出す。NDF の DBOS のログのレベルは `WARNING`（`durable.LOG_LEVEL`）なので、この警告とトレースは子の標準エラーから計画の `run.log` へ流れる。`StoreBusy` は SQLAlchemy の例外を `__cause__` に持ち、その本文には SQL とバインド値が入る。DBOS の serializer が伏せるのは記録へ書く値だけで、ログは伏せない。

そこで、`durable.launch` は `DBOS(config=...)` の後に `_quiet_dbos_log` を呼ぶ。`_quiet_dbos_log` は、DBOS が `dbos` ロガーに付けたハンドラーへフィルターを付ける。フィルターは `exc_info` を持つ記録の `exc_info` と `exc_text` を空にし、例外の連鎖（`__cause__`・`__context__`）のクラスの名前だけを本文の後ろに足す（例 `（StoreBusy ← OperationalError）`）。DBOS の警告の本文そのもの（試行の回数）は残す。ハンドラーへ付けるのは、`dbos` の下のロガー（`dbos.*`）から伝わった記録にも効かせるためである。

DBOS 3.1.0 と 3.4.0 は、同じリトライのたびに、今の DBOS の span（OpenTelemetry）へも `str(error)` を属性に付けたイベントを足す。span は、DBOS の設定の `enable_otlp` が真のときだけ作られる。省くと偽として扱われ（`_dbos_config` の `disable_otlp = True if enable_otlp is None`）、文脈の `_start_span` は span を積まず、`get_current_dbos_span()` が None を返すので、イベントは足されない。NDF の `durable.launch` の設定は、これまで `enable_otlp` を書いていなかった。この設計では、`durable.launch` の設定に `"enable_otlp": False` を明示し、DBOS の既定が変わっても span を作らないようにする。NDF は span の送り先の設定を持たないので、失う機能は無い。将来 span を送る設定を足すときは、送る前に例外の本文を落とす処理を同じ変更で足す。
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
| DBOS の span（OpenTelemetry） | 出さない（`enable_otlp: False`） | — | リトライのイベントの `str(error)` |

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
| `_quiet_dbos_log`・`launch` の設定 | リトライを動かした実行で、`__cause__` の本文に作り物の資格情報と SQL のバインド値を入れた `StoreBusy` を投げる。DBOS のロガーのハンドラーの出力（子の標準エラー、つまり `run.log` へ流れるもの）に、その文字列もトレースも無く、警告の本文と例外のクラスの名前だけがある。同じ実行で、`launch` の後の DBOS の tracer が span を無効にしている（`dbos._tracer.dbos_tracer.disable_otlp` が真）。リトライするステップの中で、今の DBOS の span（文脈の `get_current_dbos_span()`）が None で、イベントを足す先が無い（OpenTelemetry はプラグインの依存に無いので、span の受け手を付けて確かめる形にはしない） | `launch` の設定に `enable_otlp: False` がある | — |
| `retrying_names` | `retrying_step` を付けたステップの名前を返す | 付けていないステップは含まない | — |
| `failure` | 本物の DBOS（SQLite）で `ERROR` になった実行を読む。上限を超えた記録から `retried` が真・`kind` が `store_busy`・`function_id` が失敗したステップの番号。コードの例外の記録から `error_type` がその型の名前。読んだ `function_id` を `fork` へ渡すと、失敗したステップが流れ直す | ステップの外の例外で `function_id` が最後 + 1。ステップが 0 個で `function_id` が None になり、`list_workflow_steps` の呼び出しは 1 回だけ。行の数が 1・2・2 のべき乗の前後で、最後の行を取り違えない | `ERROR` でない記録は None。中の例外の `kind` が食い違うと `kind` が None |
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
| `needs_rerun` | `plan/run_failed.py` | 新設 | `needs_rerun(failure: durable.Failure, unreceived: Sequence[tuple[str, str]] \| None) -> bool` | 流し直すのに `--rerun` が要る失敗か（受け取りを確かめられない `deliver`、GitHub を変えるリリースの 2 つ）。`judge` と `failure_of` が共用する |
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

`deliver` の結果の形は、これまでの `{"ok", "via", "detail", "stale"}` に `unrecorded`（送ったが記録できなかったときだけ真）を足す。`record_delivery` を呼ぶのは `plan/run.py` の `_perform`（ステップを呼び分ける関数）だけである。`_perform` は、`deliver` の結果の `unrecorded` が真なら、同じ呼び出しの中で続けて `record_delivery` を呼ぶ（`_perform` を変える）。計画の判断（`run_decide`）は変えない。11.3.x の記録にはこの項目が無く、無い値は偽として読むので、11.3.x の記録からは `record_delivery` が呼ばれない。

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
| `judge` | `step` が GitHub を変えるリリースの 2 つ（`assemble_release`・`settle_release`）。例外の種類を問わない | `resumed.rerun` が真なら `FORK`、偽なら `STOP` |
| `judge` | それ以外（リトライを付けたステップのコードの例外・`unreceived` が空の `deliver` のコードの例外・ステップの外の例外） | `resumed.failed` が真なら `FORK`、偽なら `STOP`（コードの例外） |
| `advance` | 記録が無い | `durable.start` で `k` を始める |
| `advance` | `SUCCESS` などで `ERROR` でない | 記録した結果を返す。`OUTCOMES_RESTARTABLE` なら番号を進める（これまでと同じ） |
| `advance` | `ERROR`・実行 `k+1` が既にある | `k` を 1 つ進めて読み直す（I2） |
| `advance` | `ERROR`・`FORK`・`function_id` が None | `k+1` を最初から始める |
| `advance` | `ERROR`・`FORK`・`function_id` がある | `durable.fork(k, function_id, k+1)` |
| `advance` | `ERROR`・`STOP` | `RunStopped("workflow_failed", …)` |

`judge` の行は上から順に見る。`metrics.failure.rerun` は、`STOP` の理由が `resumed.rerun` を求める行（受け取りを確かめられない `deliver`、GitHub を変えるリリースの 2 つ）のとき真にする。`failure_of` は同じ条件を `judge` と同じ材料（`failure` と `unreceived`）から求め、条件を書き写さないように `run_failed` の 1 つの関数（`needs_rerun(failure, unreceived) -> bool`）を `judge` と共用する。`resumed` は `plan.resumed_for(events, failure.workflow_id)` で求める（`events` は冒頭の読みの `lane.read_plan` が返したもの。読み直さない）。

再開の合図は、時刻ではなく失敗した実行の ID で結び付ける。NDF がアプリの時計（`datetime.now(UTC)`）で書く `plan_resumed` の時刻と、DBOS が DB の時計からミリ秒単位で書く `updated_at` を比べる案も考えたが、採らない（今のコードにこの比較は無い）。PostgreSQL では DB のサーバーの時計が `start` のコンテナの時計と別で、SQLite でもミリ秒未満の丸めで前後が入れ替わりうる。そこで、`start` は `plan_resumed` を書く前に、計画の耐久ワークフローの記録から状態が `ERROR` の実行の ID を読み（`durable.workflows` を `ERROR` で絞る。DBOS を起動しない既存の読み）、`plan_resumed` の中身 `failed` に載せる。`start` の後に `ERROR` になった実行の ID は `failed` に入らないので、前の `start` が後の失敗を流し直す合図にはならない。`start` の読みの直後に `ERROR` になった実行も `failed` に入らず、人へ戻す側（`STOP`）に倒れる。

外の操作を持つステップ（`deliver` で受け取りを確かめられないもの、GitHub を変えるリリースの 2 つ）は、汎用の `start` だけでは流し直さない。オーガナイザーが知らせ `run_down` の案内に沿って外の状態を確かめ、流し直してよいと判断した実行の ID を `ndf lanes start --resume <計画> --rerun <実行 ID>` で渡したときだけ流し直す。`start` は `--rerun` の ID を、同じ `plan_resumed` の中身 `rerun` に載せる。`rerun` の ID は `failed` に含まれていなければならず、含まれなければ `start` は断る（`Refused`。失敗していない実行を流し直す指示は誤りである）。

- 繰り返しの終わる条件: `advance` の `while` は、`k+1` の実行が無い `ERROR` で止まるか、`ERROR` でない記録に当たるまで進む。`k` が増えるのは `ERROR` の後ろに実行がある間だけで、fork 1 回につき 1 つしか増えない
- 計算量の注意: `durable.failure` は、`ERROR` の記録を見た起動で 1 回だけ呼ぶ。`list_workflow_steps` を `limit=1` で約 2 log2 N 回呼び、行の中身を転送するのは各回 1 行だけである（耐久の層の「失敗したステップの読み方」）。51,377 行の記録で 33 回・48 ms（DBOS 3.4.0）と測った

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
| `start` が読む失敗した実行の ID | `durable.workflows`（DBOS を起動せずに記録を読む）・`durable.run_url` | `grep -n "def workflows\|def _records\|def run_url" core/durable.py` | 使う。`workflows` が返す `RunRecord.status` が `ERROR` のものだけを `_read_start` で選ぶ。`durable` は変えない |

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

前処理には、対象の計画の名前が必要である。これまで、`--resume <計画>` では名前が引数にあったが、計画ファイルを渡す `start` では、`_cmd_create` がトランザクションの中で計画ファイルを読み（`read_inputs`）、そこで初めて名前が決まっていた。そこで、この設計では計画ファイルの読み取りも前処理へ移す。前処理 `_read_start` は、`--resume` なら引数の名前を、計画ファイルなら `read_inputs` と既存の `plan_doc_of` で読んだ名前を使い、読んだ入力を `a.start_inputs` に置く。`_cmd_create` はファイルを読み直さず、`a.start_inputs` を使う。名前の解決は既存の 2 つの関数をそのまま使うので、`--resume` と計画ファイルのどちらで打っても、同じ計画の同じ失敗した実行の ID が `plan_resumed` に載る。ファイルの読み取りを DB のトランザクションの外へ出すのは、既存の `_read_merge_files` と同じ扱いである。

見守りプロセスの後継（`--succeed`）は、引き継ぎが要るときだけ起動する。引き継ぎが要るかは、`keep.lock` を持つ見守りプロセスの pid（`hold_lock` が `keep.lock` に書く値）と、計画の最新の「起動し直しをやめた知らせ」（`gave_up` が真の `run_down`。閉じたものを含む）に載せた、知らせを書いた見守りプロセスの pid（この設計で足す `keeper_pid`）を比べて決める。同じなら、今 `keep.lock` を持っているのは知らせを書いて終わる途中の見守りプロセスなので、後継を起動する。違えば（知らせの後に後継が排他を取った、または知らせが無い）、正常に動いている見守りプロセスなので、これまでどおり起動を省く。見守りプロセスが動いていなければ、これまでどおり起動する。

この比較は、DB の知らせとファイルの排他という、どちらも `start` の失敗で消えない状態だけから求める。そのため、知らせを閉じた後に `save_start` か起動が失敗しても、打ち直した `start` は同じ比較で引き継ぎが要ると分かる。前の見守りプロセスが終わった後に打ち直したときは、動いていないので起動する。知らせを閉じたかだけで決める案も考えたが、採らない（今のコードにこの判定は無い）。その案では、打ち直した `start` から見ると知らせがもう閉じているので、引き継ぎが要ると分からない。毎回 `--succeed` で起動する案も比べたが、正常に動いている計画への `start` 1 回ごとに `ndf lanes keep` の起動が 1 回増え、後継が 30 秒排他を試し続けるので採らない（Value 2）。`execv` による移行（`_hand_migrate`）は pid を変えないので、移行の後も比較は同じ結果になる。

`start` を続けて打っても後継を重ねて起動しないように、排他を待っている後継をファイル `keep.succeed` に残し、`start` の起動の判断をすべて 1 つの排他の中で行う。前の見守りプロセスが排他を持つ間は、何回 `start` を打っても `keep.lock` の pid が知らせの `keeper_pid` と同じなので、pid の比較だけでは毎回後継を起動してしまう。前の見守りプロセスが `keep.lock` を放した直後から後継が取るまでの間は、見守りプロセスが動いていないと判定されるので、後継の確かめが無いと通常の起動をしてしまう。どちらの場合も、`keep.lock` の排他で防げるのは同時に見守ることだけで、重なった起動はそれぞれ CLI として起動される（Value 2）。そこで、この設計では次のようにする。

- `_detach_keep` は、置き換えも削除もしないロックファイル `keep.succeed.lock` の排他（`flock`、待つ形）を最初に取る。見守りプロセスが動いているかの確かめ、待っている後継の確かめ、起動、`keep.succeed` の書き込みまでを、この排他の中で行う。`keep.succeed` は、排他を取った後に開いて読み書きする。`keep.succeed` 自体をロックしないのは、置き換えや削除で inode が変わると、古い inode で待っていた `start` と新しいファイルを開いた `start` が別々に排他を取れるからである
- 排他の中で最初に、待っている後継を確かめる。`keep.succeed` に書かれた後継の pid のプロセスが動いていて、`keep.lock` の pid と違う（まだ排他を取っていない）なら、起動を省く。見守りプロセスが動いているかどうかによらず確かめるので、前の見守りプロセスが `keep.lock` を放した直後に打った `start` も、待っている後継を見て起動を省く
- 待っている後継がいなければ、これまでの判断に進む。見守りプロセスが動いていなければ通常の起動をする。動いていて、`keep.lock` の pid が知らせの `keeper_pid` と同じなら `--succeed` で起動し、後継の pid を `keep.succeed` に書く。どちらでもなければ起動を省く
- 後継の起動に失敗したときは `keep.succeed` を書かないので、打ち直した `start` は起動する。打ち直せば起動できる性質は変わらない

`keep.succeed` は、後継が排他を待っている間だけ残し、役目を終えたら消す（Value 6）。消すのは次の 3 つの時点で、どれも `keep.succeed.lock` の排他の中で行う。

- 後継が `keep.lock` を取った直後。子を起動する前に、`keep.succeed` の pid が自分なら消す。以後は `keep.lock` の pid が知らせの `keeper_pid` と違うので、`start` は後継の記録が無くても起動を省く
- 後継が待ちの上限で `already` で終わるとき。`keep.succeed` の pid が自分なら消す
- `_detach_keep` が、書かれた pid のプロセスがもう動いていないと分かったとき。後継が異常終了して消せなかった記録を片付ける

`keep.succeed.lock` は中身を持たない排他のためのファイルで、`keep.lock` と同じく消さずに残す。消すと、上と同じく inode が分かれて排他が効かなくなるからである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `start_plan` | `plan/__init__.py` | 変更 | `start_plan(conn, pid, merge=None, failed: Sequence[str] = (), rerun: Sequence[str] = ()) -> str`（戻り値は変えない） | `plan_resumed`（中身は `failed`・`rerun`）を書く |
| `start_from`・`resume_plan` | `plan/__init__.py` | 変更 | 引数 `failed`・`rerun` を足して `start_plan` へ渡す。戻り値は変えない | — |
| `_read_start` | `plan/cli.py` | 新設 | `_read_start(a: argparse.Namespace, cwd: Path) -> None` | `start` の前処理。対象の計画の名前を決め（`--resume` の引数か、計画ファイルの `plan_doc_of` の名前）、計画ファイルなら読んだ入力を `a.start_inputs` に置く。計画の耐久ワークフローの記録から状態が `ERROR` の実行の ID を読み、`a.failed_runs` に置く。記録が無ければ空。`_BEFORE` の `start` に、既存の `_read_merge_files` と並べて置く |
| `_cmd_create` | `plan/cli.py` | 変更 | 変えない | `start` では計画ファイルを読み直さず `a.start_inputs` を使う。`a.failed_runs` と `a.rerun` を `start_from`・`resume_plan` へ渡す。読み終えた計画から、最新の起動し直しをやめた知らせの `keeper_pid` を `a.down_keeper` に置く |
| `_detach_keep` | `plan/cli.py` | 変更 | 変えない | `keep.succession(record)` の中で、次の順に判断する。(1) `keep.waiting_successor(record)` が pid を返せば起動を省き、`keep_pid` を null にする。(2) 見守りプロセスが動いていなければ通常の起動をする（`succeed` は偽。これまでと同じ）。(3) 動いていて、`keep.holder(record)` が `a.down_keeper` と同じなら `keep.detach(..., succeed=True)` を呼び、`keep.mark_successor(record, pid)` で書く。(4) それ以外は起動を省き、`keep_pid` を null にする（これまでと同じ） |
| `holder` | `plan/keep.py` | 新設 | `holder(record: Path) -> Optional[int]` | `keep.lock` に書かれた pid を読む。ファイルが無い・読めない・数でなければ None |
| `succession` | `plan/keep.py` | 新設 | `succession(record: Path) -> ContextManager[None]` | `keep.succeed.lock` を開き、排他（`flock`、待つ形）を取る。このファイルは置き換えも削除もしない |
| `waiting_successor` | `plan/keep.py` | 新設 | `waiting_successor(record: Path) -> Optional[int]` | `succession` の中で呼ぶ。`keep.succeed` の後継の pid のプロセスが動いていて、`holder(record)` と違えば、その pid を返す。プロセスが動いていなければ `keep.succeed` を消して None を返す。ファイルが無い・読めない・形が違うときは None |
| `mark_successor`・`clear_successor` | `plan/keep.py` | 新設 | `mark_successor(record: Path, pid: int) -> None`・`clear_successor(record: Path, pid: int) -> None` | `succession` の中で呼ぶ。`mark_successor` は `keep.succeed` を `save_start` と同じ置き換えの形で書く。`clear_successor` は `keep.succeed` の pid が `pid` と同じときだけ消す |
| `_cmd_keep` | `plan/cli.py` | 変更 | 変えない | `a.succeed` を `keep.run` へ渡す |
| `parser` | `plan/cli_parser.py` | 変更 | — | `start` に `--rerun <実行 ID>`（繰り返せる）、`keep` に `--succeed` を足す |

- `start_plan`
  - 事前条件: 呼び手のトランザクションの中（`store.transaction`）。`rerun` の ID はすべて `failed` に含まれる
  - 事後条件: `lock_plan` を取った後に、イベント `plan_resumed`（書き込み元は `organizer`、中身は `{"failed": [...], "rerun": [...]}`）を 1 件書く。計画が動いていても書く。起動し直しをやめた知らせ（`gave_up_down`）が開いていれば、これまでどおり同じトランザクションで閉じる
  - 副作用: 計画のイベントを 1 件以上追記する
- `_read_start`
  - 副作用: 計画ファイルを読む（`start` で `--resume` が無いとき）。`durable.workflows(durable.run_url(root, run.run_key(plan)), run.run_key(plan))` を読み（DBOS を起動しない）、状態が `ERROR` の記録の `workflow_id` だけを選ぶ。計画の DB へは書かない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `start_plan` | 計画が `pending`・`paused`・`running` でない | 完了・取り消し済み | これまでの検査 | 呼び出し元へ返す（`Refused`） | これまでと同じ | これまでと同じ |
| `start_plan` | `--rerun` の ID が `failed` に無い | 失敗していない実行・別の計画の実行を指した | 書く前の検査 | 呼び出し元へ返す（`Refused`） | `refused`。何も書かない | ID を直して打ち直す |
| `_read_start` | 記録を読めない | 記録のファイルが無い・壊れている | `durable.workflows` | 既定値で続ける（`failed` を空にする） | 出力なし | `--rerun` を付けていれば、`start_plan` の「`--rerun` の ID が `failed` に無い」の行で断る。付けていなければ、`failed` と `rerun` が空の `plan_resumed` を追記する。`advance` は、失敗した実行への再開の指示が無い（`resumed.failed`・`resumed.rerun` がともに偽）ものとして、「計画の耐久ワークフローと失敗の判定」の「分岐の条件と結果」にある `judge` の表で通常どおり判定する。リトライを付けたステップの一時的な `StoreBusy` は `FORK` で自動で流し直し、人へ戻す（`STOP`）のは表で `resumed` の指示を求める行に当たる失敗だけである |
| `_read_start` | 計画ファイルを読めない・形が違う | 利用者の指定の誤り | `read_inputs`・`plan_doc_of` | 呼び出し元へ返す（これまで `_cmd_create` の中で返していた失敗と同じ形）。`start_plan` を呼ばないので、`plan_resumed` を書かない | これまでと同じ | 直して打ち直す |
| `_detach_keep` | 見守りプロセスを起動できない | 保存先を書けない・起動に失敗 | `OSError` | 止める（`KeepStartError`。これまでと同じ） | `precondition` | 計画は始まっているので `start` を打ち直す。`plan_resumed` が 1 件増える。前の見守りプロセスが終わる途中なら、`keep.lock` の pid が知らせの `keeper_pid` と同じで、起動に失敗した回は `keep.succeed` を書いていないので、打ち直しでも `--succeed` で起動し、後継が継ぐ |
| `succession`・`mark_successor` | `keep.succeed.lock` を開けない・`keep.succeed` を書けない | 保存先を書けない | `OSError` | 呼び出し元へ返す（`_detach_keep` が `KeepStartError` にする） | `precondition` | 排他を取れなければ後継は起動していないので、直して `start` を打ち直す。起動の後に書けなかったときは、後継は待ちの上限で `already` で終わるか排他を取るので、打ち直しで重なっても見守るのは 1 本だけ |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `start_plan` と見守りプロセスの知らせの書き込み（`_open_run_down`） | 計画のイベント | どちらも先に `lane.lock_plan`。SQLite は `BEGIN IMMEDIATE` で直列になり、PostgreSQL は計画のキーのアドバイザリロックで待ち合う（決定 7） | 先に確定した側が、次の子を起動する役を決める（決定 7 の表）。`start` を打ち直すと `plan_resumed` が増える。後継は、終わる途中の見守りプロセスがいて、排他を待っている後継（`keep.succeed`）がいないときだけ起動する。後継は `keep.lock` を取れたものだけが見守るので、二重に見守ることは無い |
| 同時に打った `start` どうしの起動の判断、`start` と後継の `keep.succeed` の片付け | `keep.succeed` | `succession` が、置き換えも削除もしない `keep.succeed.lock` の排他（`flock`）を取る。`_detach_keep` は、見守りプロセスの確かめから後継の pid の書き込みまでを中で行う。後継は `keep.lock` を取った後と `already` で終わる前に、中で `clear_successor` を呼ぶ | 先に排他を取った `start` だけが後継を起動し、後の `start` は待っている後継を見て起動を省く。前の見守りプロセスが `keep.lock` を放した直後の `start` も、待っている後継を見て通常の起動を省く。起動に失敗した `start` は書かないので、後の `start` が起動する。`start` は `keep.lock` を待たずに確かめるだけで、後継は `keep.lock` を取った後に `keep.succeed.lock` を取るので、互いに待ち合って止まることは無い |
| `_read_start` と、耐久ワークフローの失敗 | DBOS の記録 | 取らない | 読んだ後に `ERROR` になった実行は `failed` に入らず、その実行は人へ戻す側に倒れる（もう 1 回 `start` を打てば合図が残る） |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `plan_resumed` | イベントの種類 | `contracts/workflow/progress.json` | `{"level": "plan", "kind": "plan_resumed", "actors": ["organizer"], "scope": "table"}`。状態を変えない（`state` を持たない）。中身は `failed`（`start` の時点で `ERROR` の実行の ID の並び）と `rerun`（`--rerun` の ID の並び） |
| `keep.succeed` | ファイル（JSON） | 計画の記録の保存先（`keep.lock` と同じ場所） | `{"pid": <後継の pid>}`。どの前任の後継かは判断に使わないので書かない。`start` が後継を起動したときだけ書く。後継が `keep.lock` を取ったとき・`already` で終わるとき・書かれた pid のプロセスがもういないと `start` が分かったときに消す |
| `keep.succeed.lock` | ファイル（中身なし） | 同上 | `start` の起動の判断と `keep.succeed` の読み書きを直列にする排他のためだけに使う。置き換えも削除もしない（`keep.lock` と同じ） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `resumed_for`・`_read_start` | 計画のイベントを読む `lane.read_plan`、DBOS の記録を読む `durable.workflows`、計画ファイルを読む `read_inputs`・`plan_doc_of` | `plan/cli.py` の `_cmd_create`・`_init` を読んだ | 使う。名前の解決は既存の関数を前処理へ移すだけで、新しく作らない |
| `holder` | `hold_lock`（取ったときに `keep.lock` を空にして自分の pid を書く）・`_hand_migrate`（`os.execv` で置き換わり、pid を変えない） | `plan/keep.py` を読んだ | 使う。書かれた pid を読む関数だけを足す |
| `succession`・`mark_successor` | `durable_locks.try_flock`・`save_start`（一時ファイルを置き換えて書く） | `plan/keep.py`・`core/durable_locks.py` を読んだ | 使う。排他は置き換えない `keep.succeed.lock` に `flock`（待つ形）で取り、`keep.succeed` の書き込みは `save_start` と同じ置き換えの形にする。置き換えるファイル自体はロックしない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `start_plan` | 動いていない計画で `plan_started` と `plan_resumed` が書かれる。動いている計画でも `plan_resumed` だけが書かれる。中身に `failed`・`rerun` が載る | `failed` が空でも `plan_resumed` は書かれる。開いた `gave_up` の知らせは閉じる | 完了した計画は `Refused`。`failed` に無い `rerun` の ID は `Refused` で何も書かない |
| `_read_start` | `ERROR` の実行の ID だけを置く。`--resume <計画>` と、既存の計画の計画ファイルのどちらで打っても、同じ名前と同じ ID を置き、`plan_resumed` の `failed` に載る | 記録が無ければ空。計画ファイルは 1 回だけ読む（`_cmd_create` が読み直さない） | 読めない計画ファイルは、これまでと同じ失敗で止まる |
| `_detach_keep` | 見守りプロセスが動いていなければ起動する。動いていて `keep.lock` の pid が知らせの `keeper_pid` と同じなら `succeed=True` で 1 回起動する | 動いていて pid が違う（正常に動いている）なら起動せず、`keep_pid` は null | 起動に失敗すると `KeepStartError`。知らせを閉じた後に起動が失敗し、前の見守りプロセスが `keep.lock` を持ったまま `start` を打ち直すと、`--succeed` の後継が起動され、前の見守りプロセスが終わった後に排他を取って次の子を起動する（排他・起動・子は関数を差し替える）。前の見守りプロセスが排他を持つ間に `start` を 2 回打つと、後継の起動は 1 回だけで、2 回目の `keep_pid` は null。前の見守りプロセスが `keep.lock` を放した後、後継が取る前に `start` を打つと、待っている後継を見て起動を省き、`keep_pid` は null。待っている後継のプロセスが終わった後に打った `start` は、もう一度起動する |
| `holder` | 書かれた pid を返す | ファイルが無い・空・数でないとき None | — |
| `waiting_successor` | 書かれた後継が動いていて `keep.lock` の pid と違えば、その pid を返す | 後継が `keep.lock` の pid と同じ・ファイルが無い・壊れているときは None。pid のプロセスが動いていなければ None で、`keep.succeed` が消える（プロセスの有無は関数を差し替える） | — |
| `clear_successor` | 書かれた pid が同じなら `keep.succeed` が消える | pid が違えば消さない | — |
| `succession` | 2 つの呼び出しが重ならない（中で `keep.succeed` を置き換えても、後から入った呼び出しが前の呼び出しの書き込みを読む） | — | 開けなければ `OSError` |

## 見守りプロセス（`plan/keep.py`・`plan/keep_decide.py`・契約と手順書）

満たす決定: 決定 6・7、受け入れ条件 10・11、不変条件 I4

分け方の理由: 判断（すぐ諦めるか）と知らせの理由の文は `keep_decide`（純粋）が持ち、`keep` は読み書きと起動だけを持つ（これまでと同じ分け）。子の止まりの種類は、これまで読んでいた要約の文でなく、結果 JSON の `cause.kind` から読む（決定 6）。知らせの理由（`reason`）も、子の `summary` をコピーせず、見守りプロセスが止まりの種類と確かめた項目から組む。子が古いバージョンか、汎用の失敗の結果を返したときも、例外の本文が知らせに入らないようにするためである。知らせを開くときの `plan_resumed` の確かめは、`_open_run_down` が同じトランザクションで行う（決定 7 の順序 2・3）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Seen` | `plan/keep_decide.py` | 変更（型） | 末尾に `kind: Optional[str] = None`・`failure: Optional[dict] = None` を足す | 子の止まりの種類と失敗の要約を持つ |
| `_exited` | `plan/keep_decide.py` | 変更 | 変えない | `seen.kind` が `workflow_failed` なら、回数を数えずに `give_up` を返す |
| `cause_of` | `plan/keep_decide.py` | 新設 | `cause_of(kind: Optional[str]) -> str` | 止まりの種類を知らせの `cause`（`store_busy`・`workflow_failed`・`other`）へ変える |
| `notice_of` | `plan/keep_decide.py` | 新設 | `notice_of(plan: str, cause: str, code: Optional[int], failure: Optional[dict], known: Known) -> tuple[str, dict[str, Any]]` | 知らせの理由の文と、知らせへ載せる失敗の項目を組む。子の `summary` は使わない。`step`・`error.type`・`workflow` は既知の値に解決できたものだけを載せる |
| `Known` | `plan/keep_decide.py` | 新設（型） | frozen の dataclass `Known(steps: frozenset[str], errors: frozenset[str])` | 解決に使う既知の値（計画の耐久ステップの名前と、例外のクラスの名前）。`keep` が組んで渡す |
| `_read_outcome` | `plan/keep.py` | 変更 | `-> tuple[Optional[str], Optional[int], Optional[str], Optional[dict]]`（これまでは終わりの語と、`summary` から作った理由の 2 要素） | 結果 JSON から、終わりの語・終了コード・`cause.kind`・`metrics.failure` を読む。`summary` は読まない |
| `_open_run_down` | `plan/keep.py` | 変更 | `_open_run_down(where, plan, body, reason, workflow: Optional[str] = None, rerun: bool = False, since: Optional[int] = None) -> Optional[int]`（`Ports.open_run_down` も同じ形） | 計画の排他の中で、`start` が先に確定したかを確かめる。`workflow` があれば `plan.resumed_for(events, workflow)` を読み、`rerun` が偽なら `failed`、真なら `rerun` が真のとき開かない。`workflow` が無く `since` があれば、番号が `since` より大きい `plan_resumed` があるとき開かない。開けば None を返す。開かなければ、同じトランザクションで読んだ計画のイベントの最後の番号（`seq`）を返す。開くときは、`body` の `requests` のうち、この計画のリクエストのキーと計画のレーンに当たるものだけを残す |
| `_run_down_told` | `plan/keep.py` | 変更 | `-> tuple[bool, int]`（`Ports.run_down_told` も同じ形。これまでは `bool`） | これまでどおり形の番号の違いの知らせを書いたかを返し、同じ読みで得た計画のイベントの最後の番号も返す。読み取りは増やさない |
| `_Keeper.__init__` | `plan/keep.py` | 変更 | 変えない | `run_down_told` が返した番号を、最初の目印として `self.since` に置く |
| `_hand_give_up` | `plan/keep.py` | 変更 | 変えない | 知らせに `cause` と失敗の要約を載せる。`_open_run_down` の戻り値で、終わるか見守りを続けるかを決める。書き込みが混雑したら、子を起動せずに書き込みだけを読み直しの間隔の後に試し直す |
| `hold_lock_until` | `plan/keep.py` | 新設 | `hold_lock_until(record: Path, seconds: float, interval: float, ports: Ports) -> Optional[IO[str]]` | `hold_lock` が取れるまで `interval` 秒おきに `seconds` 秒まで試す。取れなければ None |
| `detach` | `plan/keep.py` | 変更 | `detach(plan, cwd, env, succeed: bool = False) -> int` | `succeed` が真なら引数 `--succeed` を足して起動する |
| `run` | `plan/keep.py` | 変更 | `run(where, plan, ports=PORTS, lock_fd=None, succeed: bool = False)` | `succeed` が真なら `hold_lock_until` で排他を取る。取れたら、子を起動する前に `succession` の中で `clear_successor(record, 自分の pid)` を呼ぶ。取れなければ、同じく `clear_successor` を呼んでから `already` で終わる |

- `_open_run_down`
  - 事前条件: 見守りプロセスの排他（`keep.lock`）を持っている
  - 事後条件: 開く場合、`lock_plan` を取った同じトランザクションで知らせを書いてコミットし、None を返す。番号を返すとき、何も書かない
  - 副作用: 計画のイベントを 1 件追記する（開くとき）
- `_hand_give_up`
  - 事後条件: 開いた知らせ（`gave_up` が真）が「この見守りプロセスは終わる」フラグを兼ねる（決定 7）。`_open_run_down` が None を返したとき（知らせを開いた）だけ `self.ended` を置く。番号を返したとき（`start` が先だった）は、その番号を `self.since` に置き、`self.ended` を置かず、`self.child` を None にし、失敗の回数を 0 に戻して、次の見回りで子を起動する。諦めを決めた後は、計画のイベントを読み直さず、持っている `self.since` を目印に使う。`_open_run_down` が `StoreBusy` を受けたときは、組んだ知らせ（本文・理由・`workflow`・`rerun`・`since`）を `self.pending_notice` に持ち、`self.ended` を置かず、子も起動しない。次の見回りは、子を起動する前に、`pending_notice` の書き込みだけを、持っている同じ `since` で試し直す。知らせの本文には、自分の pid（`keeper_pid`）を載せる
  - 副作用: `run.log` へ 1 行、DB の計画へ知らせを書く。知らせの本文は `body`（下の「内部のデータと定数」）

`_open_run_down` の引数を足すのは、`start` が先に確定したかの確かめと知らせを開く書き込みを、1 つのトランザクションに置くためである（別々に読むと、読みと書きの間に `start` が入る。決定 7）。確かめは、時刻ではなく失敗した実行の ID で行う（失敗の判定の節の「再開の合図は、時刻ではなく失敗した実行の ID で結び付ける」）。`rerun` は子の `metrics.failure.rerun` をそのまま渡す。外の操作を持つステップの失敗は、`--rerun` の付いた `start` だけを先に確定した `start` として数える。

`workflow_failed` 以外の諦め（混雑で 5 回失敗した・そのほか）には、失敗した実行の ID が無い。この場合は、見守りプロセスが最後に反映した `start` の位置を、計画のイベントの番号 `since`（目印）で持つ。番号は同じ計画の DB の中の連番なので、時計を比べずに前後が決まる。

目印より後の `plan_resumed` は、見守りプロセスがまだ反映していない `start` を示す。この `start` は、まだ知らせが無い（`keeper_pid` の一致が無い）ので後継を起動しない。そのため、見守りプロセスは知らせを開かず、失敗の回数を 0 に戻して子を起動し、見守りを続ける（決定 7 の「`start` が先に確定した」行）。これが無いと、知らせの書き込みを試し直している間（間隔は最大 120 秒）に `start` が打たれても、見守りプロセスは古い混雑の知らせを書いて終わり、誰も次の子を起動しない。

この設計では、目印を次の 2 か所でだけ更新し、どちらも既にある読み取りの結果を使う。子の起動と起動し直しの経路には、計画の DB の読み取りを足さない。

- 見守りプロセスが始まるとき: 既存の `_run_down_told` が計画のイベントを読むので、その最後の番号を最初の目印にする
- `_open_run_down` が `start` を先に確定したと判断して知らせを開かなかったとき: 同じトランザクションで読んだ最後の番号を返すので、それを目印にする。採用した `plan_resumed` は目印以下になり、次に諦めるときに同じ合図を使い直さない

目印を子の起動の前に読み直さないので、見守りプロセスが動いている間（子の起動し直しの途中）に打たれた `start` も、目印より後として数える。この `start` を反映した子がその後に失敗していても、見守りプロセスは諦めずに失敗の回数を 0 に戻し、もう一巡だけ起動し直す。利用者が明示して打った `start` を新しい試みとして数えるためで、二巡目の諦めでは目印が更新済みなので知らせを開いて終わる。代わりに、子を起動するたびに計画の DB を読む案は、通常の起動と起動し直しのたびに読み取りが 1 回増え、その読みが混雑すると子の起動が遅れるので採らない（Value 2）。また、その案は読みが混雑したときに前の目印を残すので、採用済みの `plan_resumed` が再び目印より後になり、子が起動し直しの上限に達しても知らせが抑えられ続ける。この設計では、採用した番号を `_open_run_down` から受け取るので、この問題は起きない。

目印を諦めを決めた後に読まないのは、`start` を見落とす期間が残るからである。諦めを決めてから番号を読むまでの間や、その読みが `StoreBusy` を受けて読み直すまでの間に確定した `plan_resumed` は、目印に含まれ、見守りプロセスは古い知らせを開いて終わる。利用者は、一度 `start` が成功したのに、計画を進めるためにもう一度 `start` を打つことになる（Value 1・3）。

呼び出しは `_hand_tell`（形の番号の違い）も使うので、`workflow` と `since` の既定値を None にして、そのときは確かめず必ず開く。

知らせの書き込みを同じ見守りプロセスの中で試し直すのは、見守りプロセスを終わらせると、起動し直せない場合があるからである。既存の `keep.ensure` は、秘密の環境変数があった環境で始めた計画（`start.json` に残せない変数を持つ計画）では見守りプロセスを自動で起動し直さず、警告だけを返す。そのため、書き込みの混雑で見守りプロセスが終わると、オーガナイザーは停止の理由も再開のコマンドも受け取れず、利用者が元の環境で `start` を打ち直すまで計画が止まる。同じ見守りプロセスが子の結果を持ったまま書き込みだけを試し直せば、利用者の操作は要らない（Value 1）。試し直しの間隔は `cause.store-busy` の値（30 秒から 2 倍、120 秒で頭打ち）を使い、回数の上限は持たない。試し直しの間も `keep.lock` を持ち続けるので、ほかの見守りプロセスは起動しない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_read_outcome` | 子の出力に結果 JSON が無い・`cause` が無い | 子が結果を出さずに落ちた | `launch.last_json` | 既定値で続ける（`kind` と `failure` を None にし、`cause` は `other`） | 知らせの `cause` は `other` | 5 回まで起動し直す（これまでと同じ） |
| `_read_outcome` | `metrics.failure` の形が想定と違う | 古いバージョンの子 | 読むとき | 既定値で続ける（`failure` を None にする。知らせは `cause` と `reason` だけ） | 同上 | 同上 |
| `notice_of` | `failure` の `step` が既知のステップの名前に無い・`error.type` が既知の例外のクラスの名前に無い・`workflow` がこの計画の実行の ID（`run.workflow_id(plan, n)`）に当たらない | 古い子・汎用の失敗の結果・壊れた結果 | 組むとき | 既定値で続ける（`step` を載せない、`error.type` を `unknown` にする。`workflow` が当たらなければ `cause` を `other` にする） | 知らせに載る項目が減る | — |
| `_open_run_down` | `requests` のキーかレーンが計画に無い | 同上 | 開くトランザクションの中の読み | 既定値で続ける（当たらない組を載せない） | 同上 | — |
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
| `_hand_give_up` | `cause` が `workflow_failed`・`failure.workflow` がある | `workflow` と `rerun` を渡して `_open_run_down` を呼ぶ |
| `_hand_give_up` | それ以外（`workflow` が無い諦め） | `workflow` を渡さず、持っている `self.since` を渡して `_open_run_down` を呼ぶ（読み直さない） |
| `_hand_give_up` | `_open_run_down` が None（知らせを開いた） | `ended` を置く |
| `_hand_give_up` | `_open_run_down` が番号（`start` が先） | 番号を `self.since` に置き、子を None・失敗の回数を 0 にして見守りを続ける |
| `_hand_give_up` | `_open_run_down` が `StoreBusy` | `pending_notice` を置き、間隔の後に書き込みだけを試し直す |
| `notice_of` | `cause` が `store_busy`・`other` | 理由は「終了コード <code>（<止まりの種類の表の `meaning`>）」。`other` は「見守りプロセスの子が異常に終わった」の固定の文 |
| `notice_of` | `cause` が `workflow_failed` | 理由は `workflow_failed` の `meaning` に、解決できたステップの名前と `error.type` を足した文。`error.summary` は子の値を使わず、`causes` の表から組み直す |
| `notice_of` | 項目の解決 | `step` は `Known.steps`（`durable.step_names()`。計画の耐久ステップに付けた名前の登録簿）にあるときだけ載せる。`error.type` は `Known.errors`（見守りプロセスで読み込んだ `BaseException` の子孫のクラスの名前）にあれば載せ、無ければ `unknown`。`workflow` は `run.attempt_of(plan, workflow)`（`run.workflow_id` の逆）が番号を返すときだけ載せる。文字の形だけでは判定しない（英数字と `_` だけから成る資格情報も形の検査を通るため） |
| `run` | `succeed` が偽 | `hold_lock`（待たない。これまでと同じ） |
| `run` | `succeed` が真 | `hold_lock_until`（待つ） |

- 繰り返しの終わる条件: `hold_lock_until` は、取れるか `seconds` を過ぎたら終わる。待ちの回数は `seconds / interval` で、間隔は `clock` と `sleep` のインターフェースで差し替える

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 知らせ `run_down` の本文 | 辞書 | `plan/keep.py`（`_hand_give_up`）。項目は `keep_decide.notice_of` が組む | `kind`・`gave_up`・`reason`・`log` に `cause` と `keeper_pid`（知らせを書いた見守りプロセスの pid。`start` が後継の要否を決めるのに使う）を足す。`workflow_failed` なら `workflow`・`step`・`error`・`command` を足し、`step` が `deliver` なら `requests` も足す。`command` は、`failure.rerun` が偽なら `ndf lanes start --resume <計画>`、真なら `ndf lanes start --resume <計画> --rerun <workflow>` で、真のときは `reason` に「外の操作が済んでいないことを確かめてから打つ」固定の文を足す。`failure.requests` が None なら、`reason` に「`ndf lanes status <計画>` で返送待ちのリクエストを確かめる」固定の文を足す |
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
| `notice_of` | 3 つの原因ごとの理由と項目 | `rerun` が真で `command` に `--rerun <workflow>` が付く | 旧形式の子の `summary`・汎用の失敗の `summary`・`failure` の各項目（`step`・`error.type`・`workflow`・`requests`）に作り物の資格情報を入れても、知らせの全体（`reason` を含む）とリクエストの理由のどこにも無い。資格情報には、`ghp_` で始まる文字列・URL のパスワードに加え、英数字と `_` だけから成る文字列を含める |
| `_open_run_down` | `workflow` も `since` も無ければ必ず開く。`workflow` があれば、その ID を `failed` に持つ `plan_resumed` が無いとき開く。`since` があれば、それより後の `plan_resumed` が無いとき開く | ほかの実行の ID だけを持つ `plan_resumed` では開く。`rerun` が真のときは、`failed` だけに ID を持つ `plan_resumed` では開く | 合図があれば開かず偽。PostgreSQL の偽の接続で `lock_plan` が先に呼ばれる |
| `_hand_give_up` | 知らせに `cause` と、`workflow_failed` なら `step`・`error`・`command` が載る。`deliver` なら `requests` も載る | `requests` が None で `reason` に固定の文が入る | `start` が先なら知らせを開かず、次の子を起動する。`_open_run_down` に 1 回 `StoreBusy` を起こすと、見守りプロセスは終わらず、子を起動せずに次の見回りで書き込み、知らせが 1 件だけ開く。混雑で諦めた知らせの書き込みを試し直している間に `start` を打つと、次の試し直しで知らせを開かずに子を起動し、`start` は後継を起動しない（後継の待ちの上限が先に切れても、見守りプロセスはいなくならない）。諦めを決めた直後（最初の知らせの書き込みより前）に `start` が確定しても、同じく知らせを開かずに子を起動する。最初の知らせの書き込みが `StoreBusy` を受けた後に `start` が確定し、その後の試し直しで書き込めるときも、同じく知らせを開かない。`_open_run_down` が開かずに返した番号は目印になり、その後に子が起動し直しの上限に達すると、新しい `start` が無ければ知らせを開いて終わる（採用済みの `plan_resumed` で知らせを抑え続けない）。`_open_run_down` が None を返したときだけ終わり、番号を返したときは、`workflow` の有無によらず終わらない |
| `_Keeper` | 始まるときに `run_down_told` が返した番号が目印になる。子の起動と起動し直しでは計画の DB を読まない（読み取りの回数を数える偽の口で確かめる） | — | — |
| `hold_lock_until` | 2 回失敗した後に取れれば取る（待ちは差し替えた `sleep`・`clock`） | 上限ちょうどで 1 回だけ最後に試す | 上限まで取れなければ None |
| `detach`・`run` | `succeed` が真で引数 `--succeed` が付き、排他を待つ。偽なら待たない。`succeed` が真で排他を取ると、子を起動する前に自分の pid の `keep.succeed` が消える | ほかの pid の `keep.succeed` は消さない | 取れなければ、自分の pid の `keep.succeed` を消してから `already` |
| 決定 7（順序） | 偽の子が `workflow_failed` を返した後、(1) 知らせを開くより前・(2) コミット後で排他を放す前・(3) 排他を放した後のそれぞれで `start` を打つと、次の子が起動し、見守る見守りプロセスは常に 1 本で、知らせが残らない。`ndf lanes keep` を起動するのは (2)・(3) の `start` だけで、(1) の `start` と、正常に動いている計画への `start` は起動しない | (2) の後に `save_start` か起動が失敗し、前の見守りプロセスが排他を持つ間に `start` を打ち直しても、後継が継ぐ。(2) の間に `start` を 2 回打っても、`ndf lanes keep` の起動は 1 回だけ。(2) の `start` が後継を起動した後、前の見守りプロセスが `keep.lock` を放してから後継が取るまでの間に `start` を打っても、`ndf lanes keep` は起動しない。後継が排他を取った後に `keep.succeed` は残らない | 終わる側の見守りプロセスが後継を起動すると、テストが落ちる |
