# 並列開発計画: DB が混んでも待ちと耐久ワークフローが止まらず、失敗の記録から NDF のコマンドで続けられる

並列開発計画のステートマシンの DB（`progress.sqlite`）が混んでも、読むだけのコマンドと耐久ワークフローが止まらないようにする仕組みと、耐久ワークフローが失敗（`ERROR`）を記録した後に、DB を手で書き換えずに続ける仕組みを定める。読むだけのコマンドは書き込みの排他を取らずに読み、待ちの中の混雑は次の読み直しで吸収する。計画の耐久ステップのうち繰り返しても結果が変わらないものは、混雑（`StoreBusy`）に限ってステップの中でリトライする。失敗が記録されたら、DBOS の `fork_workflow` で失敗したステップから次の番号の ID の実行へ流し直す。混雑による失敗は見守りプロセスが自動で続け、コードの例外はオーガナイザーが原因を直した後に打つ `ndf lanes start --resume` で続ける。

由来は #5550（ https://github.com/devbasex/ai-plugins/issues/5550 。元の報告は https://github.com/devbasex/ai-plugins/issues/5341 と https://github.com/devbasex/ai-plugins/issues/5159 ）と、その実装の PR 5626（ https://github.com/devbasex/ai-plugins/pull/5626 ）である。見守りプロセスと回答の返送の全体は [ndf-parallel-unattended-progress.md](ndf-parallel-unattended-progress.md) が正で、この文書はそのうち DB の混雑と失敗の記録の扱いを持つ。オーガナイザーが知らせ `run_down` を受けたときの手順は `development-workflow` の `references/parallel-keeper.md` が正である。

## 用語

用語の定義の正は用語集にある。索引は [docs/glossary.md](../glossary.md)（`docs/glossary/glossary.json` から作る）で、並列開発計画の語は [docs/glossary/ndf-parallel.md](../glossary/ndf-parallel.md) にある。「一時的な失敗」（並列開発計画の文脈）の定義はこの文書を出典にする。この文書で使う主な語は次のとおりである。

| 用語 | この文書での意味 |
| --- | --- |
| 一時的な失敗 | 並列開発計画の耐久ワークフローで、時間が経てば解ける失敗。リトライを付けた耐久ステップで起きた、ステートマシンの DB の混雑による `StoreBusy` だけを指し、コードの例外は含めない |
| 計画のリクエスト | 計画のステートマシンが持つ、人やオーガナイザーへの知らせと質問の 1 件。イベント `request_opened` で開き、`request_closed` で閉じる |
| 知らせ `run_down` | 見守りプロセスが開く計画のリクエストの 1 種類。`gave_up` が真のものは起動し直しをやめた知らせで、`ndf lanes start` だけが閉じる |
| 止まりの種類 | NDF が止まりの原因に付ける名前（`store_busy` など）。結果 JSON の `cause.kind` と例外の属性 `kind` に入り、種類ごとの終了コードと戻し先は `plugins/ndf/contracts/causes/` の表にある |
| 外の操作 | 耐久ステップが行う、ステートマシンの DB の外へ残る操作。レーンの起動、回答の送信、git・GitHub の操作を指す |
| 再開の合図 `plan_resumed` | `ndf lanes start` が打たれたことと、その時点で失敗していた実行の ID を残す計画のイベント |

## コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| 並列開発計画（`ndf-parallel`） | 計画・レーン・見守りプロセス・知らせ（`run_down`）・一時的な失敗 |
| 耐久ワークフロー（`ndf-durable`） | 耐久ワークフロー・耐久ステップ・ステートマシンの DB・実行の記録 |

関係は顧客 / 供給者である。耐久ワークフローの層（`core/durable.py`）が供給者で、止まりの種類を指定したリトライ・失敗の記録の読み・失敗したステップからの流し直しを関数として持つ。並列開発計画は DBOS の型を直接読まない。DBOS を import するのは `core/durable.py` とその補助のモジュールだけで、`core` の層は `progress` の層の型を import しない。

## 構成要素

| 要素 | 場所 | 責務 |
| --- | --- | --- |
| 読み取りのエントリポイント | `progress/store.py`（`read`・`_read_version`・`StoreDeadline`） | `read(store, body, deadline=None)` は、SQLite なら既存の `read_within`（`READ_ONLY` の接続で `BEGIN`）を、PostgreSQL なら `transaction` を呼ぶ。表のバージョンの読み（`_read_version`）も `READ_ONLY` で読む。`open_store` は 1 つの `Until` を `Store` と SQLite の Engine の両方に渡し、読みの期限を接続の `busy_timeout` に入れる |
| 待ちの中の混雑の吸収 | `progress/store_defer.py`（`absorbed`） | 待ちの期限より前に受けた `StoreBusy` の間だけ、間隔を置いて読み直す（tenacity の `Retrying`） |
| 読むだけのコマンド | `progress/plan/cli.py`（`_cmd_status`・`_cmd_wait`・`_ensure_keeper`）・`progress/plan/wait.py`・`progress/run.py`（`wait`）・`progress/run_view.py`（`peek_phase`） | 読みを `store.read` へ移す。待ちの読みは `store_defer.absorbed` で包む |
| 耐久の層 | `core/durable.py`（`retrying_step`・`retrying_names`・`step_names`・`failure`・`fork`・`_apply`・`_retry_values`・`_quiet_dbos_log`）・`core/durable_retry.py`（`Failure`・`summarize_failure`・`last_offset`・`QuietExceptions`）・`core/durable_sweep.py`（`hold_name`・`release_name`・`is_held`） | 止まりの種類を指定したリトライの付け方、失敗の記録の読み、次の ID への fork、DBOS のリトライの警告から例外の本文とトレースを落とすこと、失敗からの続きを待つ記録を片付けで移さない保持の目印 |
| 計画の耐久ワークフロー | `progress/plan/run.py`（`advance`・`deliver`・`record_delivery`）・`progress/plan/run_assemble.py`・`progress/plan/run_resume.py`（`pick`・`run`・`stopped_by`） | 14 個の耐久ステップに `StoreBusy` のリトライを付ける。`advance` は失敗の記録を判定して fork するか止まる |
| 失敗の判定 | `progress/plan/run_failed.py`（`judge`・`needs_pending`・`needs_rerun`・`unreceived`・`failure_of`・`RunStopped`・`failed_runs`・`failed_among`） | 失敗の記録を `FORK`（流し直す）か `STOP`（人へ戻す）に判定し、結果に載せる要約を組む。判定の関数は DB も DBOS も読まない |
| 再開の合図 | `progress/plan/__init__.py`（`start_plan`・`start_from`・`resume_plan`）・`progress/plan/resumed.py`（`Resumed`・`resumed_for`・`check_rerun`）・`progress/plan/cli.py`（`_read_for_start`・`_cmd_create`）・`progress/plan/cli_parser.py`（`start --rerun`） | `start` が `plan_resumed` を書く。`--rerun` の ID を検査する |
| 見守りプロセス | `progress/plan/keep.py`（`_hand_give_up`・`_open_run_down`・`_run_down_told`・`hold_lock_until`・`holder`・`succession`・`waiting_successor`・`mark_successor`・`clear_successor`・`detach`・`run`）・`progress/plan/keep_decide.py`（`notice_cause`・`notice_of`・`Known`・`requests_in`・`checked_requests`）・`progress/plan/cli.py`（`_detach_keep`・`_cmd_keep`） | 子の止まりの種類を読み、知らせ `run_down` に原因と続けるコマンドを載せる。`workflow_failed` では 1 回目で起動し直しをやめる。`start` との順序を計画の排他で決め、`--succeed` の後継で引き継ぐ |
| 止まりの種類の表 | `contracts/causes/workflow_failed.json` | 「耐久ワークフローの記録がコードの例外で終わっている」。終了コード `failed`、戻し先 `human` |
| リトライの値 | `contracts/limits/cause.store-busy.json` | 回数・間隔・倍率（3 回・30 秒・2 倍、頭打ち 120 秒）。読み手に `ndf.core.durable` を含む |
| 後継の待ちの上限 | `contracts/limits/plan.keep-succeed.json` | `--succeed` の見守りプロセスが `keep.lock` を待つ上限 30 秒と間隔 1 秒 |
| オーガナイザーの手順書 | `plugins/ndf/skills/development-workflow/references/parallel-keeper.md` | 知らせ `run_down` の原因ごとの対応と、`--rerun` を付ける前の確かめ |

## 背景

この仕組みを入れる前は、2 つの原因が 1 つの止まりとして現れていた。

- **読むだけのコマンドが書き込みの排他を取っていた。** DB を開く処理の表のバージョンの読みが SQLAlchemy の暗黙のトランザクションで `BEGIN IMMEDIATE` を打ち、`ndf lanes wait`・`ndf lanes status`・`ndf progress wait` の読みも `store.transaction`（`BEGIN IMMEDIATE`）だった。どのコマンドも開くだけで書き込みの排他の列に並び、混雑を生んでいた。待ちの途中の読み直しが `StoreBusy` を受けると、待ちごと終了コード 75 で終わっていた
- **耐久ワークフローが失敗の記録を扱えなかった。** `durable.step` はリトライを持たず、1 回の `StoreBusy` で実行全体が `ERROR` で終わった。起動の側（`advance`）は `ERROR` の記録から記録した例外を返すだけで、見守りプロセスが起動し直すたびに同じ例外で止まった。DBOS の `resume_workflow` は `SUCCESS`・`ERROR` の記録を書き換えないので、続けるには DBOS の表の行を SQL で消すしかなかった。見守りプロセスの知らせは「終了コード 75（要約）」の文だけで、混雑と失敗の記録を見分けられなかった

決めたことと理由は次のとおりである。

- **読むだけの処理は、SQLite では既存の `read_within` で読む。** 読み取りの実装を新しく作らず、期限と混雑の扱いを呼び出し元で分けないためである。PostgreSQL は `transaction` のまま読む。PostgreSQL の `transaction` はもともと排他を取らず、`read_within` へ移すと接続の時間切れが `StoreUnreachable` ではなく `StoreBusy` として返り、待ちが読み直しを続けてしまうからである。使い分けは `store.read` の 1 か所が持つ。期限の既定は、これまで排他を待っていた上限（`progress.busy-timeout`、30 秒）と同じにした
- **待ちの中の混雑は、待ちの上限の秒の中だけ吸収する。** 上限を過ぎても読めない混雑は一時的ではないので、呼んだ側へ返す。上限にかかわらず読み直すと、続く混雑でオーガナイザーが止まりに気づけない
- **耐久ステップのリトライは DBOS のステップのリトライ（`retries_allowed`・`should_retry`）で付ける。** リトライの間は記録を残さず、上限を超えたときだけ失敗を記録する。`should_retry` で `StoreBusy` だけを選ぶので、コードの例外は 1 回で失敗として残る。各ステップを tenacity で包む案は、同じ包みが 12 か所に並び DBOS の仕組みと二重になるので採らなかった。回数と間隔は `cause.store-busy` の値を使い、別の値を置かない。Temporal のリトライの方針と AWS Step Functions の `Retry` も、リトライする例外を選ぶ形である
- **失敗の記録は書き換えず、失敗したステップから次の番号の ID へ fork する。** fork は DBOS の公開の関数で、起点より前のステップの記録を新しい実行へコピーし、流れ直させない。DBOS の内部の表を書き換える案は、DBOS のバージョンで表が変わると壊れる（3.4.0 で結果が `workflow_output` の表へ移った）。最初から流し直す案は、済んだステップ（レーンの起動など）がもう一度流れる。Temporal の Reset と AWS Step Functions の redrive も、元の実行を変えずに途中から続ける形である
- **コードの例外の記録は、その実行の ID を載せた `plan_resumed` があるときだけ流し直す。** 原因を直した後にオーガナイザーが打つコマンドは `ndf lanes start --resume` なので、打ったこと自体を合図にすれば、知らせがまだ無くても 1 回で続く。合図は実行の ID で結び付け、時刻は比べない。`plan_resumed` の時刻（アプリの時計）と DBOS の記録の `updated_at`（DB の時計・ミリ秒）は別の時計で、前後を取り違えうるからである。コードの例外も自動で fork する案は、直していない例外で fork と失敗が繰り返され、記録のコピーが増える
- **外の操作の済んだかが記録から分からない失敗は、`--rerun` で名指ししたときだけ流し直す。** 汎用の `start` は別の理由で打った再開でも残るので、オーガナイザーが外の状態を確かめ終えた印に数えない
- **新しい止まりの種類 `workflow_failed` を足し、知らせ `run_down` に原因を載せる。** 結果 JSON の止まりの種類は機械が読む値なので、要約の文を読み分けるより確かである。既存の `unknown` ではほかの例外の止まりと見分けられない
- **`workflow_failed` で落ちた子は 1 回目で起動し直しをやめる。** `start` が打たれるまで `advance` は同じ止まりを返すので、起動し直しても知らせが約 75 秒遅れるだけである
- **`ndf progress next` の排他の中で読む範囲は縮めていない。** 何を読んでいるかを測らないまま縮める範囲は決められない。状態を変えるコマンドどうしの混雑は残るが、耐久ステップのリトライと fork で吸収する
- **混雑の元のプロセスを `store_busy` の結果に載せない。** SQLite の排他の持ち主は同じホストの `/proc/locks` からしか見えず、別のコンテナの持ち主は空になる。空の値が「持ち主がいない」と読まれるのを避ける

## 対象範囲

NDF を導入したすべてのリポジトリで働く。プロジェクトごとの設定も引数も無い。

- 並列開発計画（`ndf lanes`）の耐久ワークフローと見守りプロセス
- `ndf lanes wait`・`ndf lanes status`
- すべてのスプリントの `ndf progress wait`
- DB を開くすべてのコマンド（表のバージョンの読み）

並列開発計画を使わないスプリントには、`ndf progress wait` と DB を開く処理だけが当たる。計画の状態を変えるコマンド（`ndf progress next`・`ndf lanes answer` など）は、これまでどおり書き込みの排他（`BEGIN IMMEDIATE`）の中で読み書きする。

対象の外のもの:

- 計画を区切りで止めた後の再開での見守りプロセスの終わり方の順序（ https://github.com/devbasex/ai-plugins/issues/5558 ）
- 取り消せないリリースの操作（CD の実行が終わってリリースが出た、など）が残ったときに、計画の記録へ反映して続ける手段。人へ戻したまま止まる

## 仕様

### 集約

| 集約 | 書き換えてよいもの | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 耐久ワークフローの実行の記録 | DBOS。NDF は `core/durable.py` を通して作る・読むだけで、行を書き換えない | 実行（ワークフローの ID） | 耐久ステップの記録（`function_id`） | 記録した結果・記録した例外 |
| 計画のステートマシン | 計画のコマンド・耐久ワークフロー・見守りプロセスが、決まった書き込み元としてイベントを追記する。知らせ `run_down` の書き込み元は見守りプロセス、閉じるのは `start` を打ったオーガナイザー。`plan_resumed` の書き込み元はオーガナイザー | 計画 | リクエスト | 知らせの中身（原因・失敗の要約・続けるコマンド） |

### 常に成り立つ条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | 耐久ワークフローの実行の記録 | 終わった実行（`SUCCESS`・`ERROR`）の記録は書き換えない。続けるときは新しい ID の実行を作る | `core/durable.py` は記録を書き換える関数を持たない |
| I2 | 耐久ワークフローの実行の記録 | 1 つの失敗の記録から作る続きの実行は 1 本だけである | 次の番号の ID の実行が既にあれば fork せず、その実行を待つ |
| I3 | 耐久ワークフローの実行の記録 | 続きの実行では、失敗したステップより前に済んだステップは流れない | fork の起点を、失敗したステップの `function_id` にする |
| I4 | 計画のステートマシン | 一時的でない失敗の記録は、その実行の ID を `failed` に載せた `plan_resumed` が残るまで流し直さない。外の操作の済んだかが分からない失敗は、その ID を `rerun` に載せた `plan_resumed` が残るまで流し直さない | `advance` は止まりの種類 `workflow_failed` で終わり、見守りプロセスが知らせを開く |
| I5 | 計画のステートマシン | 計画の状態を変える書き込みは、書き込みの排他の中で読み書きする | 状態を変えるコマンドの経路は `store.transaction` のまま |
| I6 | 耐久ワークフローの実行の記録 | `StoreBusy` のリトライを付けた耐久ステップは、外の操作を終えた後に `StoreBusy` をステップの外へ出さない。外の操作の後の書き込みが混雑したら結果として返し、次の DB だけの耐久ステップで書き直す | リトライを付けるステップを下の表に限る |

### 読むだけの処理

読むだけの 5 つの読みは、どれも `store.read(store, body, deadline)` だけを呼ぶ。

| 読み | `store.read` に渡す期限 |
| --- | --- |
| `ndf lanes wait` の読み直し（`_cmd_wait`・`plan/wait.py`） | 読むたびに、今の時刻に `progress.busy-timeout`（30 秒）を足した時刻と「待ちの期限 + 30 秒」の早いほう（`store_defer._read_deadline`） |
| `ndf progress wait` の読み直し（`progress/run.py` の `wait`・`run_view.peek_phase`） | 同上 |
| `ndf lanes status`（`_cmd_status`） | 省略する |
| その後の見守りプロセスの確かめ（`_ensure_keeper`） | 省略する |
| `advance` の冒頭の計画の読み（`plan/run.py`） | 省略する |

`store.read` は、DB の種類で次のように振る舞う。

- SQLite: `read_within` を呼ぶ。期限を省略すると、今の単調時刻に `progress.busy-timeout` を足した時刻を期限にする。`open_store` が `Store` と Engine に同じ `Until` を渡すので、期限までの残り時間が接続の `PRAGMA busy_timeout` に入る
- PostgreSQL: `store.transaction` を使い、期限は適用しない。接続の時間切れはこれまでどおり `StoreUnreachable` になる

読みの期限は、読み始められるかの確認と、接続時の `busy_timeout` の計算にだけ使う。読み全体を打ち切る期限ではなく、1 つの読みが複数の SQL 文を打てば、ロックの待ちの合計は期限を越えうる。待ちの前に DB を開く処理（`open_store`）の待ちも、読みの期限の対象に含めない。

`body` は読むだけの関数に限る。`READ_ONLY` は `BEGIN` の種類を選ぶだけで、書き込みを拒まない。読むだけのトランザクションは、別の接続が書き込み中の変更を見ず、確定した状態を読む。

### 待ちの中の混雑

`ndf lanes wait` と `ndf progress wait` は、待ちの中の DB の読みを `store_defer.absorbed` で包む。

- `StoreBusy` を受けた時点が待ちの期限より前なら、「この回は読めなかった」として扱い、読み直しの間隔（待ちの期限までの残りを越えない）の後に読み直す
- 受けた時点が待ちの期限を過ぎていれば、最後に受けた `StoreBusy` をそのまま外へ出し、これまでどおり `store_busy`（終了コード 75）で終わる。読み始める前の時刻で判定しないのは、1 回の読みがロックを最長 30 秒待ち、期限の直前に始めた読みが期限の後に `StoreBusy` を返しうるからである
- `--timeout 0` の `ndf progress wait` は上限の秒が 0 なので吸収しない。この場合の混雑は、排他を取らない読み取りで避ける
- `ndf progress wait` で吸収するのは、ループの前と後の DB の読みである。ループの先頭の生死の確かめ（`store.is_live`。ファイルの排他を見るだけ）は対象ではない
- `ndf lanes wait` は、待ちが終わった後に見守りプロセスの確かめ（`_ensure_keeper`）を打たない。待ちの最後の読みが同じ確かめを済ませ、見守りプロセスが居なければ結果に警告を載せる。確かめが混雑で読めなかった回は見守りの状態を `busy` とし、警告を出さずに次の読みで確かめ直す。`ndf lanes status` などのほかのコマンドの後の `_ensure_keeper` は、これまでどおり打つ

### 耐久ステップのリトライ

耐久の層の `retrying_step(kind)` は、DBOS の `retries_allowed` と `should_retry` を付けた耐久ステップの装飾を返す。`should_retry` は例外の `kind` が指定した種類（`store_busy`）のときだけ真にする。回数・最初の間隔・倍率は `contracts/limits/cause.store-busy.json` の `attempts`・`interval`・`factor` を、DBOS の `max_attempts`・`interval_seconds`・`backoff_rate` へ渡す。`max_interval` は DBOS が持たないので渡さない。そのため回数を 5 回以上に上げると頭打ちが効かない。

値は DBOS のデコレータをステップに当てる時点（`durable._apply`）で読む。DBOS をロードする前に付けた装飾（`_Deferred.bind`）も、後に付けた装飾（`_decorate`）も `_apply` を通るので、ロードの前後で同じ装飾になる。`retrying_step` は付けた関数の `__qualname__`（DBOS の `function_name`）を種類ごとに登録し、`retrying_names(kind)` が DBOS を起動せずにその集合を返す。

ステップごとの扱いは次のとおりである。

| ステップ | 外の操作 | `StoreBusy` が起きうる時点 | リトライ | 繰り返しても結果が変わらない理由 |
| --- | --- | --- | --- | --- |
| `report`・`withdraw`・`release_touches`・`order_overlap`・`lift_order`・`complete`・`assign_idle` | 無い（DB へ書くだけ） | 書き込みのトランザクションの中 | 付ける | `StoreBusy` を受けたトランザクションは何も残さない。どれも排他の中で読み直してから書き、既に書かれていれば書かない |
| `observe`・`observe_touches` | 読むだけ（ラッパーの一覧・git・GitHub の読み） | DB の読み。`observe_touches` は GitHub を読んだ後の観測の記録の書き込みも | 付ける | 外の状態を変えない |
| `launch_lane` | レーンの起動（`launch.replace`） | 起動の前の DB の読みだけ。起動の後は DB へ書かず、`run.log` へ 1 行書くだけ | 付ける | `StoreBusy` を受けたときは、まだ起動していない |
| `deliver` | 回答の返送（`ndf relay answer` で質問画面へ入力。できなければ回答を最初の入力にしてレーンを起動し直す） | 送る前の読みだけ。送った後の記録（`answer_delivered`）の書き込みの `StoreBusy` は受け止めて `unrecorded` を返す | 付ける | 外へ出る `StoreBusy` は送る前のものだけである。送る前の読みで対象のリクエストがレーンの受け取りの記録を持てば送らない |
| `record_delivery` | 無い（`answer_delivered` を書くだけ） | 書き込みのトランザクションの中 | 付ける | 同じ経路の記録が既にあれば書かない |
| `give_up_assembly`・`give_up_settlement` | 無い（打ち切りか待ちの知らせを書くだけ。GitHub を呼ばない） | 書き込みのトランザクションの中 | 付ける | 計画の排他（`lock_plan`）の中で読み直し、進みが変わっていれば書かない。同じ種類の知らせが開いていれば重ねて開かない |
| `assemble_release`・`settle_release` | git・GitHub の操作（ブランチ・PR・workflow の起動など） | 外の操作の後の DB の書き込み | 付けない | 外の操作の後に繰り返して結果が同じかを確かめられない |

`run.py` の 12 個と `run_assemble.py` の 2 個の、合わせて 14 個に付ける。コードの例外はリトライしない。

`deliver` の操作と書き込みの順は次のとおりである。

1. `deliver`: 計画を読む（読むだけ。`StoreBusy` ならリトライ）
2. `deliver`: 質問画面へ入力するか、レーンを起動し直す（外の操作）
3. `deliver`: `answer_delivered` を書く。書けたら送った経路を返す。`StoreBusy` を受けたら、送った経路と `unrecorded: true` を返す（どちらも DBOS がステップの結果として記録する）
4. `record_delivery`: 3 が `unrecorded` のときだけ呼び、`answer_delivered` を書く。`StoreBusy` ならこのステップだけをリトライし、上限を超えれば一時的な失敗として fork する。fork は 3 の記録をコピーするので送り直さない

`record_delivery` を `unrecorded` のときだけ呼ぶのは、耐久ワークフローが呼ぶステップの並びを前の版の記録と同じに保つためである。`unrecorded` を持たない前の版の記録を fork しても、`record_delivery` は呼ばれず、記録の並びと合う。

#### 観測の締め切りとロックの取り合い

観測の 1 周は締め切り（観測の予算）を持つ。保存層は、締め切りに届いたことを `StoreBusy` の子クラス `store.StoreDeadline` で返し、観測はこの例外でロックの取り合いと見分ける。

| 場合 | 例外 | 扱い |
| --- | --- | --- |
| DB の読み書きや比較を始める前に、周の締め切りに届いた | `store.StoreDeadline` | リトライへ渡さずに周を打ち切り、`completable: false` で次の周へ回す |
| 保存層が、始めた操作を締め切りで打ち切った（PostgreSQL の待ちの上限による取り消しを含む） | `store.StoreDeadline` | 同上。PostgreSQL ではロックの待ちも取り消しになり、取り合いと見分けられないので予算切れとして扱う |
| SQLite のロックの取り合いで失敗した（`database is locked`） | `StoreBusy` | 耐久ステップのリトライへ渡す |

`StoreDeadline` は `StoreBusy` の子クラスなので、観測のほかの呼び出し元には `StoreBusy` として届く。

PR の一覧を読んだ後の記録が混雑で書けなかったときは、次の試行（ステップのリトライと次の周）で一覧の取得をやり直さない。一覧の取得結果はプロセスのメモリ（`touches.Memory.listed`）に保持する。まだ取得していない PR の変更ファイルは次の試行でも取得する。前回の走査の後に終わった行があれば、終わった行の最後の観測のために一覧を取得し直す。保持した一覧はプロセスが終わると消える。2026-12-10 の測定では、PR が 100 件と 300 件の場合に、混雑の後の一覧の取得が 2 回から 0 回、4 回から 0 回に減った（一覧の取得 1 回は中央値 760 ミリ秒）。

### 失敗の記録の読み方

`durable.failure(workflow_id)` は、`ERROR` の実行から失敗したステップと例外の要約（`Failure`）を読む。`ERROR` でなければ None を返す。DBOS の `list_workflow_steps` は `function_id` の昇順にしか読めず、`load_output=False` では例外も読めないので、末尾の 1 行を探す。

1. `get_workflow_status` で状態を読む
2. `list_workflow_steps(limit=1, offset=0)` が空なら、ステップの記録が無い `ERROR` として `function_id` を None にする
3. 空でなければ、`offset` を倍に広げて空が返るまで呼び、二分探索で行がある最後の `offset` を求める（`durable_retry.last_offset`）
4. 求めた `offset` で `load_output=True` の 1 行を読み、`function_id`・`function_name`・例外を読む

呼び出しの回数は行の数を N として約 2 log2 N 回である。2026-12-10 に、51,377 行の記録の写しで、一括取得（`load_output=True`）の 821 ms（DBOS 3.4.0）に対して 48 ms・33 回だった。

DBOS は最初の失敗で実行を終えるので、`function_id` が最も大きいステップを失敗したステップとして扱う。

| 記録 | `Failure` |
| --- | --- |
| ステップの記録が無い | `function_id` が None、`step` は空の文字列 |
| 最後のステップに例外がある | `function_id` はそのステップの番号、`step` はその名前 |
| 最後のステップに例外が無い（ステップの外の例外） | `function_id` は最後の番号 + 1、`step` は空の文字列 |
| 例外が `DBOSMaxStepRetriesExceeded` | `retried` を真にし、`error_type` を最後の例外の型の名前、`kind` を中の例外の `kind` がすべて同じときだけその値にする |
| 例外がそれ以外 | `retried` を偽、`error_type` を型の名前、`kind` を属性 `kind`（無ければ None） |
| 例外が読めない | `error_type` を `unknown`、`kind` を None にし、コードの例外として扱う |

`Failure` は例外の本文を持たない。リトライの履歴（`DBOSMaxStepRetriesExceeded.errors`）に記録する例外も、型の名前と止まりの種類だけを持つ `RetriedError` に置き換えて書く。

### 失敗の判定

この仕組みでは、次の 2 つの条件がそろうものを「一時的な失敗」とする。

1. 失敗したステップが、リトライを付けたステップ（`retrying_names("store_busy")`）である
2. 記録した例外の止まりの種類が `store_busy` である（`DBOSMaxStepRetriesExceeded` なら、中の例外がすべて `store_busy`）

前の版（リトライを持たない版）が残した `launch_lane`・`order_overlap` などの `StoreBusy` の記録も、この判定で一時的な失敗になる。

`run_failed.judge(failure, resumed, unreceived)` は、次の順で `FORK` か `STOP` を返す。

| 条件 | 判定 |
| --- | --- |
| 一時的な失敗で、`deliver` でない | `FORK` |
| 一時的な失敗の `deliver` で、リトライを使い切った記録（`retried`）か、受け取りの記録を持たない返送待ちが 0 件 | `FORK` |
| 外の操作の済んだかが分からない失敗（`assemble_release`・`settle_release` か、受け取りの記録を持たない返送待ちがある・読めない `deliver`） | `rerun` にその ID を持つ `plan_resumed` があれば `FORK`、無ければ `STOP` |
| それ以外（コードの例外） | `failed` にその ID を持つ `plan_resumed` があれば `FORK`、無ければ `STOP` |

`deliver` だけは、記録の形と計画の状態も見る。

| 記録した例外 | 計画の状態 | 扱い |
| --- | --- | --- |
| `DBOSMaxStepRetriesExceeded`（中がすべて `StoreBusy`） | 問わない | 一時的な失敗として、人の操作なしに fork する |
| そのままの `StoreBusy`（前の版の形） | 返送待ちのリクエストのすべてがレーンの受け取りの記録を持つ | 一時的な失敗として、人の操作なしに fork する |
| そのままの `StoreBusy` かコードの例外 | 受け取りの記録を持たない返送待ちがある・計画を読めない | `workflow_failed` で人へ戻す。`--rerun` を付けた `start` だけで流し直す |
| コードの例外 | 返送待ちのすべてが受け取りの記録を持つ | `workflow_failed` で人へ戻す。原因を直した後の汎用の `start` で流し直す |

受け取りの記録とは、レーンの作業の行に結び付くリクエストではその行の `resumed_seq` が回答の事象の番号以上であること、行に結び付かないリクエストでは `answer_delivered` があることを指す（`deliver.acknowledged`）。リトライを付けた版の `deliver` で外へ出る `StoreBusy` は送る前の読みのものだけなので、`DBOSMaxStepRetriesExceeded` の記録はまだ送っていない。前の版の `deliver` のそのままの `StoreBusy` は、送った後のものかもしれない。それでも、流し直す `deliver` は送る前の読みで受け取りの記録を持つリクエストには送らないので、返送待ちのすべてが受け取りの記録を持つなら送り直すことは無い。

### `advance` の流れ

`k` は実行の ID の番号（`workflow_id(plan, k)`）を指す。どの実行を流すかは `run_resume.pick` が決める。

```mermaid
sequenceDiagram
    participant K as 見守りプロセス
    participant A as advance（子）
    participant D as 耐久の層・DBOS
    K->>A: ndf lanes run <計画>
    A->>D: 実行 k の状態
    alt 記録が無い
        A->>D: 実行 k を始め、終わりまで待つ
    else ERROR・実行 k+1 が既にある
        A->>A: k を 1 つ進めて読み直す（I2）
    else ERROR・judge が FORK
        A->>D: 失敗したステップから k+1 へ fork
        D-->>A: 実行 k+1 の結果（前のステップは流れない）
    else ERROR・judge が STOP
        A-->>K: workflow_failed（ステップ・例外の型）
        K->>K: すぐ起動し直しをやめ、run_down を開いて終わる
    end
    A-->>K: 計画の終わりの語・止まり
    K->>K: 混雑の止まりは間隔を広げて起動し直す（5 回で run_down）
```

- `durable.fork(workflow_id, start_step, new_id)` は、`SetWorkflowID(new_id)` の中で `DBOS.fork_workflow` を呼び、新しい実行が終わるまで待つ。起点は `Failure.function_id`（None なら先頭）である
- 今回の実行（新しく始めた実行か fork した実行）が例外で終わったときも、同じ判定を通す（`run_resume.stopped_by`）。一時的な失敗なら止まりの種類 `store_busy`（終了コード 75）、コードの例外なら `workflow_failed` の `RunStopped` を投げる。見守りプロセスは `store_busy` をこれまでどおり間隔を広げて起動し直し、次の子がその記録を一時的な失敗として fork する
- `advance` は、実行のキーのロックを取った後、DBOS を起動する前に保持の目印（`dbos/<キー>.hold`）を置き、例外なく終えたら外す。目印を持つキーの記録は、片付け（`retire_name`）で `retired/` へ移さない。移すと、次の起動が失敗の記録を見つけられず、失敗したステップからでなく最初から流すからである

### 再開の合図 `plan_resumed`

`ndf lanes start`（`--resume` を含む）は、既存の計画を始めるか再開するたびに、計画が動いている間でも、計画のイベント `plan_resumed` を 1 件書く。

- 前処理（`_read_for_start`）が、`--resume` の引数か計画ファイルの名前から対象の計画を決め、耐久ワークフローの記録から状態が `ERROR` の実行の ID を読む（`run_failed.failed_runs`。DBOS を起動しない読み）
- `start_plan`・`start_from`・`resume_plan` は、計画の排他（`lane.lock_plan`）を取った後に `plan_resumed` を追記する。開いている知らせ `run_down` は同じトランザクションで閉じる
- 中身は `failed`（`start` の時点で `ERROR` の実行の ID の並び）と `rerun`（`--rerun` で名指しした ID の並び）である
- `--rerun` の ID が `failed` に無ければ、`start` は断る（`resumed.check_rerun`。`refused`）
- `resumed.resumed_for(events, workflow_id)` は、`failed`・`rerun` にその ID を含む `plan_resumed` があるかを `Resumed` で返す。時刻は比べない

`start` が記録を読んだ直後に `ERROR` になった実行は合図に入らず、もう 1 回 `start` を打つ必要がある。

### 外の操作を持つステップの続け方

記録から外の操作の済んだかが分からない失敗は、オーガナイザーが外の状態を確かめてから `--rerun` を付けて続ける。当たるのは、受け取りを確かめられない `deliver` と、`assemble_release`・`settle_release` である。

| ステップ | 照らし合わせる記録と対象 | `--rerun` を付けてよい条件 |
| --- | --- | --- |
| `deliver` | 知らせの `requests` | `requests` のすべてを、「受け取った」（レーンの会話の記録に回答の入力がある。`ndf lanes request close` で閉じる）か「受け取っていない」（レーンの画面にその質問が回答待ちのまま出ている）に分け終えた |
| `assemble_release` | 計画の記録の起動の記録 `release_dispatched`（`step` が `assemble`）と、失敗の `made`（版上げの PR・ブランチ）。対象はプロジェクトのリリースの宣言から決める | 起動の記録が無いか `outcome` が `refused`。本番ブランチで `workflow_dispatch` から始まった CD の実行のうち、id が `after` より大きいものが無い。`made` の PR とブランチが GitHub に無い |
| `settle_release` | `release_ready` のリクエストへの最新の起動の記録 `release_dispatched`（`step` が `merge`）と、リクエストの `pr` | CD の実行のうち、id が `after` より大きく入力 `dispatch` が記録と同じものが無い。対象の PR がマージされていない |

一覧や PR の読み取りが失敗したこと、待ちの上限（`ports.overdue`）が過ぎる前に実行が一覧に現れていないことは、「操作が無い」根拠に数えない。確かめられなければ人へ戻す。人へ戻した後は、人が GitHub に残った失敗した試みの操作を取り消し、オーガナイザーが条件を確かめ直してから `--rerun` を付けて打つ。記録を手で書き換えて続ける手段は持たない。確かめの手順は `references/parallel-keeper.md` の「`--rerun` を付ける前の確かめ」が正である。

### 見守りプロセスの知らせ

見守りプロセスは子の結果 JSON の `cause.kind` と `metrics.failure` を読み、子の `summary` は読まない。古い版の子や汎用の失敗の結果は、例外の本文を `summary` に載せうるからである。

- 子の止まりの種類は `notice_cause` で知らせの原因 `cause`（`store_busy`・`workflow_failed`・`other`）へ畳む
- `workflow_failed` なら、失敗の回数を数えずにすぐ起動し直しをやめ、知らせを開く。`store_busy` とそのほかの止まりは、これまでどおり間隔を広げて 5 回まで起動し直す
- 知らせの理由と項目は `notice_of` が組む。`workflow` は実行記録にあるこの計画の `ERROR` の実行の ID のときだけ載せ、当たらなければ `other` として組む。`step`・`error.type` も既知の値（耐久ステップの名前・読み込んだ例外のクラスの名前）に当たるものだけを載せ、当たらない例外のクラスは `unknown` にする。文字の形では判定しない
- 実行記録を読めなかったときは、`other` の理由に、確かめられなかったことと再開の仕方を足す
- `step` が `deliver` のときは、`requests` を計画に保存したリクエストとレーンの組と突き合わせ（`checked_requests`）、一致しなければ null にして理由に案内を足す

### 知らせと `start` の順序

見守りプロセスが `workflow_failed` で起動し直しをやめるときは、次の順で動く。

1. 子の結果の `metrics.failure` から、失敗した実行の ID（`workflow`）と、流し直すのに `--rerun` が必要か（`rerun`）を読む
2. 知らせを開くトランザクションで、先に計画の排他（`lane.lock_plan`）を取り、その ID を載せた `plan_resumed` を読む（`rerun` が真なら `rerun` に載せたものだけを数える）。あれば知らせを開かず、すぐ次の子を起動して見守りを続ける
3. 無ければ、同じトランザクションで知らせを開いてコミットし、終わる

`start` も同じ排他を取って `plan_resumed` を書くので、必ずどちらかが先に確定する。`lock_plan` は、PostgreSQL では計画のキーのアドバイザリロックで待ち合わせる。SQLite では何もしないが、どちらも `BEGIN IMMEDIATE` なので同時には 1 つしか動かない。

| 先に確定した側 | 次の子を起動する役 | どう起動するか |
| --- | --- | --- |
| `start` | 今の見守りプロセス | 2 が `plan_resumed` を読み、知らせを開かずに次の子を起動して見守りを続ける |
| 知らせ | `start` | `start` は知らせを閉じる。`keep.lock` を持つ見守りプロセスの pid が知らせの `keeper_pid` と同じか、見守りプロセスが動いていなければ、`--succeed` を付けて見守りプロセスを切り離して起動する（`keep.detach`） |

- `start` が後継を起動するかは、`keep.lock` を持つ見守りプロセスの pid（`holder`）と、最新の起動し直しをやめた知らせ（閉じたものを含む）の `keeper_pid` を比べて決める（`_detach_keep`）。同じなら終わる途中の見守りプロセスなので後継を起動する。違えば正常に動いている見守りプロセスなので起動を省く。どちらの値も `start` の失敗では消えないので、起動に失敗した `start` を打ち直しても同じ比較で後継を起動する
- 後継を起動した `start` は、後継の pid をファイル `keep.succeed` に書く。次の `start` は、排他をまだ取っていない後継が動いていれば、見守りプロセスの有無によらず起動を省く。確かめから起動と書き込みまでは、別のロックファイル `keep.succeed.lock` の排他の中で行う（`succession`）
- `--succeed` の見守りプロセスは、`keep.lock` を取れなくてもすぐ `already` で終わらず、`plan.keep-succeed` の上限（30 秒・間隔 1 秒）まで待つ（`hold_lock_until`）。取れたら `keep.succeed` を消す。待ち切れなければ `already` で終わり、`keep.succeed` を消す
- 起動するのは `start` だけで、終わる側の見守りプロセスは後継を起動しない。1 回の `start` で `ndf lanes keep` が 2 本起動されることは無い
- 知らせの書き込みが混雑したら、見守りプロセスは終わらず、子を起動せずに書き込みを試し直す。見守りプロセスは最後に反映した `start` の位置を計画のイベントの番号（目印）で持つ。試し直しでは、目印より後の `plan_resumed` があれば知らせを開かずに見守りを続け、読んだ番号を新しい目印にする。目印は見守りプロセスが始まるときの既存の読みと、知らせのトランザクションの読みから得て、諦めを決める前に持っている値を使う

### 失敗の要約に載せてよいもの

知らせ `run_down` と結果 JSON の `metrics.failure` は計画の DB に残り、オーガナイザーとほかのレーンが読む。例外の本文にはコマンドの出力に含まれていた資格情報や利用者のデータが入りうるので、例外の本文（`str(exc)`）は載せない。

| 項目 | 載せる値 |
| --- | --- |
| `error.type` | 例外のクラスの名前 |
| `error.summary` | 例外が止まりの種類を持てば、`contracts/causes/` のその種類の `meaning`（固定の文）。持たなければ「例外の本文は記録 `log` にある」の固定の文 |
| `step`・`workflow` | ステップの関数名と実行の ID（NDF が決めた値） |

`advance` が `workflow_failed` と `store_busy` の結果を返すときは、結果 JSON の `summary` も決まった文だけから作る。

| 結果 | `summary` |
| --- | --- |
| `workflow_failed` | 「耐久ワークフローの記録がコードの例外で終わっている」に、ステップの名前と `error.type` を足した文 |
| `store_busy` | `contracts/causes/store_busy.json` の `meaning` |

DBOS 3.1.0 と 3.4.0 は、ステップをリトライするたびに `exc_info` を付けた警告を `dbos` ロガーへ出し、その警告とトレースは子の標準エラーから `run.log` へ流れる。`StoreBusy` の `__cause__`（SQLAlchemy の例外）の本文には SQL とバインド値が入る。そこで、`durable.launch` は DBOS を作った後に `_quiet_dbos_log` を呼び、DBOS のハンドラーにフィルター（`QuietExceptions`）を付ける。フィルターは `exc_info` と `exc_text` を空にし、例外の連鎖のクラスの名前だけを本文の後ろに足す。DBOS の設定には `enable_otlp: False` を明示し、リトライのイベントに `str(error)` を載せる span を作らない。

## データ・設定

| 名前 | 種類 | 保存先 | 中身 |
| --- | --- | --- | --- |
| `plan_resumed` | 計画のイベントの種類 | `contracts/workflow/progress.json` | `{"level": "plan", "kind": "plan_resumed", "actors": ["organizer"], "scope": "table"}`。状態を変えない。中身は `failed` と `rerun`（実行の ID の並び） |
| 知らせ `run_down` の本文 | 計画のリクエストの中身 | 計画の DB | `kind`・`gave_up`・`reason`・`log`・`cause`（`store_busy` / `workflow_failed` / `other`）・`keeper_pid`。`workflow_failed` なら `workflow`・`step`・`error`（`type`・`summary`）・`command`、`step` が `deliver` なら `requests`（`[{"request", "lane"}]` か null）。`cause` が無い古い知らせは `other` として読む |
| `command` | 知らせの項目 | 同上 | `ndf lanes start --resume <計画>`。`--rerun` が必要なら `--rerun <workflow>` を足し、`reason` に外の操作が済んでいないことを確かめてから打つ旨の固定の文を足す |
| `metrics.failure` | `ndf lanes run` の結果 JSON の項目 | `contracts/schemas/io/lanes.result.schema.json` | `workflow`・`step`・`error`（`type`・`summary`）・`rerun`（流し直すのに `--rerun` が必要か）。`step` が `deliver` なら `requests` |
| `workflow_failed` | 止まりの種類 | `contracts/causes/workflow_failed.json` | `meaning`「耐久ワークフローの記録がコードの例外で終わっている」・`std_type` `runtime`・`exit` `failed`（終了コード 1）・`route` `human`・`retry` null |
| `cause.store-busy` | リトライの値 | `contracts/limits/cause.store-busy.json` | `attempts` 3・`interval` 30・`factor` 2・`max_interval` 120（DBOS のリトライには渡さない）。読み手に `ndf.core.durable` |
| `plan.keep-succeed` | 後継の待ちの上限 | `contracts/limits/plan.keep-succeed.json` | `seconds` 30・`interval` 1。読み手は `ndf.progress.plan.keep` |
| `keep.succeed` | ファイル（JSON） | 計画の記録の保存先（`keep.lock` と同じ場所） | `{"pid": <後継の pid>}`。`start` が後継を起動したときだけ書き、後継が排他を取ったとき・`already` で終わるとき・その pid のプロセスがもういないと `start` が分かったときに消す |
| `keep.succeed.lock` | ファイル（中身なし） | 同上 | `start` の起動の判断と `keep.succeed` の読み書きを直列にする排他。置き換えも削除もしない |
| 保持の目印 | ファイル（中身なし） | `dbos/<キー>.hold` | 失敗からの続きを待つ間、そのキーの記録を片付けで `retired/` へ移さない・消さない |
| `ndf lanes start --rerun <実行 ID>` | 引数（繰り返せる） | `progress/plan/cli_parser.py` | 外の操作が済んでいないと確かめた失敗した実行の ID。`plan_resumed` の `rerun` に載る |
| `ndf lanes keep --succeed` | 引数 | 同上 | 前の見守りプロセスの後を継ぐ。`start` だけが付けて起動する |

ステートマシンの DB の表の形と保存先は変えていない。

## 外部連携

| 相手 | 使う機能 | 使い方 |
| --- | --- | --- |
| DBOS（プラグインは 3.4.0、リポジトリの根のテスト環境は 3.1.0） | `step` の `retries_allowed`・`should_retry`・`max_attempts`・`interval_seconds`・`backoff_rate` | 耐久ステップのリトライ。上限を超えると `DBOSMaxStepRetriesExceeded` を記録する |
| 同上 | `get_workflow_status`・`list_workflow_steps(limit, offset, load_output)` | 失敗したステップの末尾探索 |
| 同上 | `fork_workflow`・`SetWorkflowID` | 失敗したステップから次の番号の ID への流し直し。`resume_workflow` は `ERROR` の記録を変えないので使わない |
| SQLite（WAL） | `BEGIN`（`DEFERRED`）と `BEGIN IMMEDIATE`・`PRAGMA busy_timeout` | 読むだけの処理は `BEGIN`、状態を変える処理は `BEGIN IMMEDIATE`。WAL でも読みが `SQLITE_BUSY` を返すことがあるので、待ちの中で吸収する |
| tenacity | `Retrying` | 待ちの中の混雑の読み直し（`store_defer.absorbed`） |

## エラー処理

| 場面 | 起きること | 扱い | 利用者に見える出力 |
| --- | --- | --- | --- |
| 待ちの期限の後に受けた `StoreBusy` | 混雑が待ちの上限を超えて続いた | 最後の `StoreBusy` を外へ出す | `store_busy`（終了コード 75） |
| PostgreSQL の読むだけのコマンドの接続の時間切れ | 接続できない | `transaction` のまま `StoreUnreachable` | `store_unreachable` |
| 耐久ステップの `StoreBusy` | 混雑 | リトライ（3 回・30 秒から 2 倍）。上限を超えたら `DBOSMaxStepRetriesExceeded` を記録する | 次の起動で fork される |
| 今回の実行が一時的な失敗で終わった | リトライを使い切った | `RunStopped(store_busy)` | `ndf lanes run` が `cause.kind: store_busy`（終了コード 75） |
| 記録か今回の実行がコードの例外で終わり、合図が無い | `judge` が `STOP` | `RunStopped(workflow_failed)` | `ndf lanes run` が `status: stopped`・`cause.kind: workflow_failed`（終了コード 1）・`metrics.failure`。見守りプロセスが知らせ `run_down` を開く |
| `failure` が例外を読めない | serializer の差など | `error_type` を `unknown`、`kind` を None にしてコードの例外として扱う | 知らせの `error.type` が `unknown` |
| `fork` の失敗 | 起点の記録が無い・DB の混雑 | 呼び出し元へ返し、今回の実行の例外として判定する | 上の 2 行のどちらか |
| `--rerun` の ID が `failed` に無い | 名指しの誤り | `start` が断る | `refused` |
| リトライの値の表に `attempts` が無い | 契約の誤り | デコレータを当てる時点で `ContractError` | `ndf check` も落ちる |
| 見守りプロセスの知らせの書き込みが混雑 | 書き込みの `StoreBusy` | 終わらずに書き込みを試し直す | 知らせが 1 件だけ開く |
| `--succeed` の後継が上限まで排他を取れない | ほかの見守りプロセスが動いている | `already` で終わり、`keep.succeed` を消す | — |

## セキュリティ

- 知らせ `run_down`・結果 JSON の `metrics.failure` と `summary`・リクエストの理由には、例外の本文を載せない。載せるのは NDF が決めた値と、止まりの種類の表の固定の文だけである（「失敗の要約に載せてよいもの」）
- 見守りプロセスは子の値を既知の値と突き合わせてから載せる。英数字と `_` だけの資格情報も、形では通さず値の一致で落とす
- DBOS のリトライの警告からは、例外の本文とトレースを落とす。リトライの履歴の記録にも本文を残さない（`RetriedError`）
- DBOS の span は作らない（`enable_otlp: False`）。将来 span を送る設定を足すときは、送る前に例外の本文を落とす処理を同じ変更で足す

## 運用

- 知らせ `run_down` を受けたオーガナイザーの対応は `references/parallel-keeper.md` の「見守りプロセスが起動し直しをやめたとき」にある。`cause: workflow_failed` なら `run.log` で例外を読み、原因を直してから `command` を打つ。`--rerun` が付いていれば、先に外の状態を確かめる
- 混雑が続いたときの排他の持ち主は、手で `/proc/locks` を見る
- fork のたびに前のステップの記録が新しい実行へコピーされ、記録のファイルは計画が終わって `retired/` へ移るまで大きくなる
- 切り戻すときは、戻す前に、fork を読める版のまま動いている計画を完了させる。fork を読めない版の `advance` は、`k` が `ERROR` の計画を `k` で止める。耐久ワークフローの記録（DBOS の行）は消さない。消すのは戻せないデータの削除で、人の承認が必要である
- 混雑が続くと 1 つのステップが最長で約 3 分（30 秒の待ち 3 回と、30 秒・60 秒の間隔）計画のループを止める

確かめていないことは次のとおりである。

| 項目 | 内容 |
| --- | --- |
| `ndf progress next` の排他による混雑の残り | 読むだけのコマンドを列から外した後も、状態を変えるコマンドどうしで `store_busy` が起きるか。次の大きな計画で、知らせの `cause` が `store_busy` になるかで分かる |
| PostgreSQL での失敗したステップの末尾探索の時間 | SQLite でだけ測った |
| fork が記録をコピーする時間 | 前のステップの記録が約 4 万 7 千行あるときの秒は測っていない |
| `plan_resumed` を前の版が読めるか | 種類の表に無いイベントを読んだときの前の版の振る舞い |

## テスト観点

- 別の接続が `BEGIN IMMEDIATE` を持ったまま、`ndf lanes wait`・`ndf lanes status`・`ndf progress wait --timeout 0` が `store_busy` にならずに確定した状態を読んで結果を返す
- `open_store` で開いた SQLite の `Store` に短い期限で `read` を呼ぶと、接続の `busy_timeout` に期限までの残り時間が入る（時計を差し替え、`set_trace_callback` で確かめる）
- PostgreSQL の `Store` では `read` が `transaction` を通り、接続の時間切れが `store_unreachable` のままで、待ちが読み直しを続けない
- 状態を変えるコマンドは `BEGIN IMMEDIATE` で始まり、書き込みの排他を持つ接続がある間も読むだけのトランザクションは確定した行を読む
- `ndf lanes wait`・`ndf progress wait` の読み直しが 1 回 `StoreBusy` を受けても終わらず、次の読み直しで通常の結果を返す。期限を過ぎて受けた `StoreBusy`、期限の直前に始めた読みが期限の後に返した `StoreBusy`、`--timeout 0` は吸収しない。`ndf lanes wait` の後に DB を開き直さない
- 1 回目に `StoreBusy`・2 回目に通る耐久ステップで、実行が `ERROR` にならず次へ進む。コードの例外はリトライしない
- `launch_lane` の起動の前の読みに 1 回 `StoreBusy` を起こすと、起動の関数は 1 回だけ呼ばれる。`deliver` の送った後の書き込みに `StoreBusy` を起こすと、送る関数は 1 回だけ呼ばれ、`record_delivery` が `answer_delivered` を書く
- `assemble_release`・`settle_release` の `StoreBusy` はリトライせず `workflow_failed` になる。打ち切りの 2 ステップは 1 回目の `StoreBusy` をリトライで吸収する
- 本物の DBOS で `ERROR` になった実行から、`failure` が例外の種類と失敗したステップの番号を読み、その番号からの fork で失敗したステップが流れ直し、前のステップが流れず、元の記録が `ERROR` のまま残る
- リトライの上限を超えて記録された実行から、次の起動で fork され計画が進む。実行 `k+1` が既にあれば fork しない
- 今回の実行（新しく始めた実行と fork した実行）がリトライを使い切ったら、`ndf lanes run` が `store_busy` を返す
- コードの例外の記録は、その実行の ID を載せた `plan_resumed` が無い間は `workflow_failed`、`start` の後は fork する。知らせがまだ開いていない場合と、前の版の形の記録でも 1 回の `start` で進む。`ERROR` になる前の `start` だけでは、時刻を差し替えても fork しない
- 前の版の形の `deliver` の記録で、返送待ちのすべてが受け取りの記録を持てば自動で fork して送らない。持たないものがあれば `workflow_failed` で `requests` を載せ、`--rerun` の後だけ fork する。`failed` に無い ID の `--rerun` は断られる
- 例外の本文に作り物の資格情報と利用者のデータを入れても、結果 JSON の全体・知らせの全体・リクエストの理由・DBOS のリトライの警告の出力のどこにも出ない。古い形の子の `summary` と、`failure` の識別子の欄に入れた値も知らせに出ない
- 子の止まりが `store_busy` なら知らせの `cause` は `store_busy`、`workflow_failed` なら `workflow_failed` で 1 回目に諦め、そのほかは `other`。`workflow_failed` の知らせにステップの名前・例外の要約・続けるコマンドが載る
- 知らせと `start` の順序: 知らせを開く前・知らせのコミットの後で前の見守りプロセスが排他を放す前・前の見守りプロセスが終わった後のどの時点で `start` を打っても、1 回で次の子が起動し、見守る見守りプロセスは常に 1 本で、開いたままの知らせは残らない。正常に動いている計画への `start` は `ndf lanes keep` を起動しない。後継が排他を取るまでに打った `start` は重ねて起動しない。後継が排他を取った後に `keep.succeed` は残らない
- 知らせの書き込みに 1 回 `StoreBusy` を起こすと、見守りプロセスは終わらずに試し直し、知らせが 1 件だけ開く。試し直しの間に打った `start` は反映される
- `--succeed` の見守りプロセスは、排他の取得が 2 回失敗した後に取れれば見守りを始め、上限まで取れなければ `already` で終わる
- PostgreSQL の偽の接続で、知らせを開くトランザクションと `start` のトランザクションがどちらも先に `lock_plan` を呼ぶ
- リトライを動かすテストは本物の時間を待たない。テストのルートの `conftest.py` が、テストのモジュールを import する前に `durable._retry_values` を間隔 0 秒・回数 3 回へ差し替える。DB の `StoreBusy` は接続か関数を差し替えて起こす

## 関連リンク

- #5550（ https://github.com/devbasex/ai-plugins/issues/5550 ）・PR 5626（ https://github.com/devbasex/ai-plugins/pull/5626 ）
- [ndf-parallel-unattended-progress.md](ndf-parallel-unattended-progress.md)（見守りプロセスと回答の返送の全体）
- [ndf-parallel-release-bundle-unmerged-sprint-prs.md](ndf-parallel-release-bundle-unmerged-sprint-prs.md)（まとめたリリースの組み立てと承認の後）
- [ndf-parallel-touches-observation.md](ndf-parallel-touches-observation.md)（触る場所の観測）
- SQLite のトランザクション: https://www.sqlite.org/lang_transaction.html ・WAL: https://www.sqlite.org/wal.html
- DBOS のデコレータ: https://docs.dbos.dev/python/reference/decorators ・コンテキスト（`fork_workflow`）: https://docs.dbos.dev/python/reference/contexts
- Temporal のリトライの方針: https://docs.temporal.io/encyclopedia/retry-policies ・AWS Step Functions のエラー処理: https://docs.aws.amazon.com/step-functions/latest/dg/concepts-error-handling.html
