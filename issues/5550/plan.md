# 並列開発計画: DB が混んでも待ちと耐久ワークフローが止まらず、失敗の記録から NDF のコマンドで続けられるようにする実装計画（#5550）

受け入れ条件のハッシュ値: #5550=d339836f5502

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)（Issue https://github.com/devbasex/ai-plugins/issues/5550 。元の報告は https://github.com/devbasex/ai-plugins/issues/5341 と https://github.com/devbasex/ai-plugins/issues/5159 ）。受け入れ条件は `5550:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [design.md](./design.md)。詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`（不具合の直しだが、知らせ `run_down` の項目と `ndf lanes keep` の引数を足して公開インタフェースが変わり、触るファイルが 25 あるため）

## 修正対象

詳細設計書の「モジュールマップ」の表と、構成要素ごとの関数の仕様からコピーする。関数ごとの入力・返り・異常系は詳細設計書にあるので、ここにはコピーしない。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/progress/store.py` | `read`・`read_or_defer` を新設し、`_read_version` に `READ_ONLY` を付ける |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | `_cmd_status`・`_cmd_wait`・`_ensure_keeper` の読みを `read` へ移し、`_cmd_wait` の後は `_ensure_keeper` を打たない。`_read_start` を新設し、`_cmd_create`・`_detach_keep`・`_cmd_keep` を変え、`_STOPPED`・`STOPPABLE` に `run_failed.RunStopped` を足す |
| `plugins/ndf/src/ndf/progress/plan/cli_parser.py` | `start` に `--rerun`、`keep` に `--succeed` を足す |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | `start_plan`・`start_from`・`resume_plan` が、失敗した実行の ID を載せた `plan_resumed` を書く。`Resumed`・`resumed_for` を新設 |
| `plugins/ndf/contracts/workflow/progress.json` | イベント `plan_resumed` を足す |
| `plugins/ndf/src/ndf/progress/plan/wait.py` | `wait` が上限の秒の中の混雑を吸収する |
| `plugins/ndf/src/ndf/progress/run.py`・`run_view.py` | `wait`・`peek_phase` の読みを `read` へ移し、`wait` が混雑を吸収する |
| `plugins/ndf/src/ndf/core/durable.py` | `retrying_step`・`retrying_names`・`failure`・`fork`・`_apply`・`_retry_values`・`_quiet_dbos_log`・型 `Failure` を新設し、`_Deferred.bind` と `_decorate` が `_apply` を通り、`launch` が DBOS のログのフィルターを付ける |
| `plugins/ndf/src/ndf/progress/plan/deliver.py` | `received` を新設し、`close_delivered` が使う |
| `plugins/ndf/src/ndf/progress/plan/run.py`・`run_assemble.py` | 14 個の耐久ステップ（`run.py` の 12 個と `run_assemble.py` の打ち切りの 2 個）をリトライを付ける装飾にし、`deliver`・`_delivered`・`advance` を変え、`record_delivery` を新設する |
| `plugins/ndf/src/ndf/progress/plan/run_failed.py`（新設） | `judge`・`needs_pending`・`unreceived`・`failure_of`・例外 `RunStopped` |
| `plugins/ndf/src/ndf/progress/plan/keep.py`・`keep_decide.py` | 子の止まりの種類を読み、知らせに原因と続けるコマンドを載せ、書き込みが混雑したら同じ見守りプロセスで試し直す。`--succeed` を扱い、`hold_lock_until`・`cause_of`・`notice_of` を新設 |
| `plugins/ndf/contracts/causes/workflow_failed.json`（新設） | 止まりの種類 `workflow_failed` |
| `plugins/ndf/contracts/limits/cause.store-busy.json` | `read_by` に `ndf.core.durable` を足す |
| `plugins/ndf/contracts/limits/plan.keep-succeed.json`（新設） | `--succeed` が排他を待つ上限と間隔 |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 知らせ `run_down` の原因ごとの対応 |
| `plugins/ndf/tests/progress/test_store_sqlite.py`・`test_plan_wait.py`・`test_wait_units.py`・`tests/core/test_durable.py`・`tests/progress/test_plan_run_failed.py`（新設）・`test_plan_keep.py` | 設計書の「テスト設計」と詳細設計書の「単体テストの観点」の行 |
| `plugins/ndf/tests/conftest.py` | テストのモジュールを import する前に、リトライの値を読む関数を間隔 0 秒・回数 3 回へ差し替える（詳細設計書の耐久の層） |

`plugins/ndf/src/ndf/progress/plan/run_assemble.py` は、打ち切りの 2 ステップ（`give_up_assembly`・`give_up_settlement`）の装飾だけを変える。GitHub を変える 2 ステップ（`assemble_release`・`settle_release`）はリトライを付けない（設計書の決定 3）。この 2 ステップが `StoreBusy` で終わった記録を `workflow_failed` にするテストは、Task 6 と Task 7 のテストのファイルに置く。

コピー元の表に無いファイルを、次の理由で足す。

| 足すファイル | タスク | 理由 |
| --- | --- | --- |
| `plugins/ndf/tests/progress/test_plan_run_deliver.py`・`test_plan_deliver.py` | Task 4 | `deliver`・`close_delivered` の既存のテストがここにある。送った後の混雑で送り直さないこと（不変条件 I6）を同じファイルで縛る |
| `plugins/ndf/tests/progress/test_plan_start_recovery.py` | Task 5 | `start` の再開の既存のテストがここにある。`plan_resumed` の中身と `--rerun` の検査を同じファイルで縛る |
| `plugins/ndf/contracts/schemas/io/lanes.result.schema.json` | Task 7 | `ndf lanes run` の結果に `metrics.failure` が加わる。このスキーマの `metrics` は閉じていて（`additionalProperties: false`）、項目を足さないと結果が通らない |
| `plugins/ndf/docs/contracts/exit-codes.md`・`commands.md`、`plugins/ndf/contracts/schemas/io/lanes.args.schema.json` | Task 5・6・7・9 | 止まりの種類・結果の項目・引数を足すと、`ndf check --write-spec` が作り直す |

見込みの行数は追加と削除の和である。数えないのは、工程が書く `issues/5550/` と、`ndf check --write-spec` が作るファイルである。後者は `plugins/ndf/docs/contracts/*.md`・`lanes.args.schema.json` である。数えるコマンドは次のとおりである。

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude,glob)issues/[0-9]*/**' ':(exclude)plugins/ndf/docs/contracts' ':(exclude)plugins/ndf/contracts/schemas/io/lanes.args.schema.json'
```

## タスク分解

分け方と順番の理由: 種類は不具合なので、どのタスクも、報告の止まり方を再現するテスト（今の実装では落ちる）から始める。設計書の 2 つの根本原因は独立しているので、2 つの流れに分けて並べる。

- 根本原因 1（読むだけのコマンドが排他を取る）: 排他を取らない読み（Task 1）を置き、その上に待ちの中の吸収（Task 2）を積む。吸収を先に作ると、混雑を生む読みが残ったまま吸収のテストだけが通る
- 根本原因 2（耐久ワークフローが失敗の記録を扱えない）: 詳細設計書の依存の向き（`plan/run.py` → `run_failed.py`・`keep_decide.py` → `core/durable.py`）を下から積む。耐久の層（Task 3）→ ステップのリトライ（Task 4）→ 失敗の判定（Task 6）→ `advance` の fork（Task 7）→ 見守りプロセスの知らせ（Task 8）→ 見守りプロセスの引き継ぎ（Task 9）の順にする。`start` の合図（Task 5）は `advance` と見守りプロセスの両方が読むので、それより前に置く。リトライ（Task 4）を fork（Task 7）より先にするのは、リトライを使い切った記録の形（`DBOSMaxStepRetriesExceeded`）が判定の入力になるためである

### Task 1: 読むだけのコマンドと DB を開く処理が書き込みの排他を取らずに読む

- **対象ファイル:** `plugins/ndf/src/ndf/progress/store.py`（`read`・`_read_version`）・`plugins/ndf/src/ndf/progress/plan/cli.py`（`_cmd_status`・`_cmd_wait`・`_ensure_keeper`）・`plugins/ndf/src/ndf/progress/run.py`（`wait`）・`plugins/ndf/src/ndf/progress/run_view.py`（`peek_phase`）・`plugins/ndf/src/ndf/progress/plan/run.py`（`advance` の冒頭の読み）・`plugins/ndf/tests/progress/test_store_sqlite.py`・`test_plan_wait.py`・`test_wait_units.py`
- **変更内容:** 詳細設計書の「読み取りのエントリポイントと、待ちの中の混雑」のうち、`read` と `_read_version` を書き、5 つの経路の `store.transaction(st)` を `store.read(st, ...)` に置き換える
- **満たす受け入れ条件:** 5550:1・5550:2・5550:3・5550:12
- **進め方:** 再現のテスト（別の接続が `BEGIN IMMEDIATE` を持ったまま、`ndf lanes wait`・`ndf lanes status`・`ndf progress wait --timeout 0` が結果を返す。今は `store_busy` で落ちる）→ 通す最小の実装 → 整理。PostgreSQL の `Store` で `read` が `transaction` を通り、接続の時間切れが `store_unreachable` のままであることも縛る（設計書のテスト設計の「決定 1（PostgreSQL）」）

### Task 2: 待ちの上限の秒の中の混雑を次の読み直しで吸収する

- **対象ファイル:** `plugins/ndf/src/ndf/progress/store.py`（`read_or_defer`）・`plugins/ndf/src/ndf/progress/plan/wait.py`（`wait`）・`plugins/ndf/src/ndf/progress/plan/cli.py`（`_cmd_wait`・`_ensure_keeper`）・`plugins/ndf/src/ndf/progress/run.py`（`wait`）・`plugins/ndf/tests/progress/test_plan_wait.py`・`test_wait_units.py`
- **変更内容:** `read_or_defer` を書き、`ndf lanes wait` のループの先頭の読みと、`ndf progress wait` のループの前後の DB の読みを包む（設計書の決定 2、詳細設計書の「待ちの中の読みと、混雑の吸収の対応」の表）。`_cmd_wait` の後は `_ensure_keeper` を打たない
- **満たす受け入れ条件:** 5550:4・5550:5
- **進め方:** 再現のテスト（読み直しの 1 回目に `StoreBusy` を差し込むと、今は終了コード 75 で終わる）→ 通す最小の実装 → 整理。受けた時点が上限の秒を過ぎた `StoreBusy` は今までどおり `store_busy` で終わること、期限の直前に始めた読みが期限の後に `StoreBusy` を返したら読み直さないこと、`--timeout 0` は吸収しないこと、`ndf lanes wait` の後に DB を開き直さないことも縛る

### Task 3: 耐久の層に、止まりの種類を指定したリトライ・失敗の読み・fork を足す

- **対象ファイル:** `plugins/ndf/src/ndf/core/durable.py`・`plugins/ndf/contracts/limits/cause.store-busy.json`・`plugins/ndf/tests/core/test_durable.py`・`plugins/ndf/tests/conftest.py`
- **変更内容:** 詳細設計書の「耐久の層」の `retrying_step`・`retrying_names`・`step_names`・`Failure`・`failure`（末尾の 1 行だけを読む。記録が無ければ 1 回で終える）・`fork`・`_apply`・`_retry_values`・`_quiet_dbos_log` と、`_Deferred.bind`・`_decorate`・`launch` の変更（`enable_otlp: False` を含む）を書く。リトライの値の表の `read_by` に `ndf.core.durable` を足す。conftest でリトライの値を 0 秒へ差し替える
- **満たす受け入れ条件:** 5550:6・5550:9
- **進め方:** 失敗するテスト（1 回目に `kind` が `store_busy` の例外・2 回目に通るステップで実行が `SUCCESS` になる。本物の DBOS で `ERROR` になった実行から `failure` が例外の種類と失敗したステップの番号を読み、その番号からの fork で失敗したステップが流れ直し、前のステップが流れず、元の記録が `ERROR` のまま残る。DBOS のリトライの警告の出力に例外の本文が出ない）→ 通す最小の実装 → 整理。リトライの値は conftest の差し替えで間隔 0 秒にし、DBOS を先にロードした場合も含めて本物の時間を待たない

### Task 4: 計画の耐久ステップ 14 個に `StoreBusy` のリトライを付け、回答の返送を送り直さない形に分ける

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/deliver.py`（`received`・`close_delivered`）・`plugins/ndf/src/ndf/progress/plan/run.py`（設計書の決定 3 の表で「付ける」とした 12 個のステップ、`deliver`・`_delivered`・`record_delivery`・`_perform`）・`plugins/ndf/src/ndf/progress/plan/run_assemble.py`（`give_up_assembly`・`give_up_settlement`）・`plugins/ndf/tests/progress/test_plan_run_deliver.py`・`test_plan_deliver.py`
- **変更内容:** 14 個のステップの装飾を `durable.retrying_step("store_busy")` にする。`deliver` は送る前に、同じ読みの `pending(view, rows)` から対象の `Delivery` を引いて `received` を確かめ（対象が無ければ送らずに `stale`）、送った後の書き込みの `StoreBusy` を `unrecorded` として返す。`_perform` は `unrecorded` のときだけ `record_delivery` を呼ぶ（詳細設計書の `deliver` の節。`_perform` はモジュールマップに無いが、この呼び分けの置き場所として詳細設計書が名指ししている）。GitHub を変えるリリースの 2 ステップ（`assemble_release`・`settle_release`）の装飾は変えない
- **満たす受け入れ条件:** 5550:6
- **進め方:** 再現のテスト（`launch_lane` の起動の前の読みに 1 回 `StoreBusy` を起こすと、今は実行が `ERROR` で終わる）→ 通す最小の実装 → 整理。続けて、`deliver` の送った後の書き込みに `StoreBusy` を起こしても送る関数が 1 回だけ呼ばれ、`record_delivery` が記録を書くこと（不変条件 I6）を縛る

### Task 5: `start` が、失敗した実行の ID を載せた再開の合図 `plan_resumed` を書き、`--rerun` を受ける

- **対象ファイル:** `plugins/ndf/contracts/workflow/progress.json`・`plugins/ndf/src/ndf/progress/plan/__init__.py`（`start_plan`・`start_from`・`resume_plan`・`Resumed`・`resumed_for`）・`plugins/ndf/src/ndf/progress/plan/cli.py`（`_cmd_create`・`_read_start`・`_BEFORE`）・`plugins/ndf/src/ndf/progress/plan/cli_parser.py`（`parser` の `start --rerun`）・`plugins/ndf/contracts/schemas/io/lanes.args.schema.json`（生成）・`plugins/ndf/docs/contracts/commands.md`（生成）・`plugins/ndf/tests/progress/test_plan_start_recovery.py`
- **変更内容:** 詳細設計書の「`start` と再開の合図」のとおりに書く。計画ファイルの読み取りを `_cmd_create` から前処理 `_read_start` へ移し、`--resume` と計画ファイルのどちらでも対象の計画の名前を既存の関数で決める。`start_plan` の戻り値は変えない
- **満たす受け入れ条件:** 5550:8
- **進め方:** 失敗するテスト（動いている計画で `start_plan` を打っても、`ERROR` の実行の ID を `failed` に載せた `plan_resumed` が書かれる。`failed` に無い `--rerun` の ID は断る。`--resume <計画>` と、既存の計画の計画ファイルのどちらで打っても、同じ ID が `failed` に載る。`resumed_for` はほかの実行の ID だけを持つ `plan_resumed` で偽を返す）→ 通す最小の実装 → 整理

### Task 6: 失敗の記録を、流し直すか人へ戻すかに判定し、結果の要約を組む

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/run_failed.py`（新設）・`plugins/ndf/contracts/causes/workflow_failed.json`（新設）・`plugins/ndf/docs/contracts/exit-codes.md`（生成）・`plugins/ndf/tests/progress/test_plan_run_failed.py`（新設）
- **変更内容:** 詳細設計書の「計画の耐久ワークフローと失敗の判定」の `judge`・`needs_pending`・`unreceived`・`failure_of`・`RunStopped` と、止まりの種類の表を書く。規約のページは `ndf check --write-spec` で作り直す
- **満たす受け入れ条件:** 5550:7・5550:8・5550:11
- **進め方:** `judge` の分岐の表の行ごとに、失敗するテスト → 通す最小の実装 → 整理。11.3.x の形の `deliver` の記録の 2 つの場合と、リリースのステップと受け取りを確かめられない `deliver` が汎用の `start` では `STOP`、`--rerun` の後だけ `FORK` になることを含める。`failure_of` と `RunStopped` は、例外の本文に作り物の資格情報を入れても `summary` と `metrics.failure` に出ないことを縛る（設計書の「失敗の要約に載せてよいもの」）

### Task 7: `advance` が失敗の記録から次の ID へ fork するか、`workflow_failed`・`store_busy` で止まる

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/run.py`（`advance`）・`plugins/ndf/src/ndf/progress/plan/cli.py`（`_STOPPED`・`STOPPABLE`）・`plugins/ndf/contracts/schemas/io/lanes.result.schema.json`・`plugins/ndf/docs/contracts/commands.md`（生成）・`plugins/ndf/tests/progress/test_plan_run_failed.py`
- **変更内容:** `advance` に詳細設計書の分岐の表（記録が無い・`ERROR` でない・`k+1` がある・`FORK`・`STOP`）と、今回の実行の例外の判定を書く。結果のスキーマに `metrics.failure` を足す
- **満たす受け入れ条件:** 5550:7・5550:8・5550:9
- **進め方:** 再現のテスト（リトライの上限を超えて `ERROR` で記録された実行から起動すると、今は記録した例外を返し直す）→ 通す最小の実装 → 整理。続けて、`start` の前後でのコードの例外の扱い（`plan_resumed` が失敗した実行の ID を持つかで決め、時刻は比べない）、`k+1` が既にあるときに fork しないこと（I2）、前に済んだステップが流れないこと（条件 9）、今回の実行がリトライを使い切ったら `store_busy`（終了コード 75）を返すことを縛る

### Task 8: 見守りプロセスが子の止まりの種類を読み、知らせ `run_down` に原因と続けるコマンドを載せる

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/keep_decide.py`（`Seen`・`_exited`・`cause_of`・`notice_of`・`Known`）・`plugins/ndf/src/ndf/progress/plan/keep.py`（`_read_outcome`・`_hand_give_up`）・`plugins/ndf/src/ndf/progress/plan/run.py`（`attempt_of`）・`plugins/ndf/skills/development-workflow/references/parallel.md`・`plugins/ndf/tests/progress/test_plan_keep.py`
- **変更内容:** 詳細設計書の「見守りプロセス」のうち、止まりの種類を読み、`workflow_failed` で 1 回目に諦め、子の `summary` を使わずに知らせの理由を組み、知らせに `cause` と失敗の要約・`command`・`requests` を載せる部分を書く。手順書の `run_down` の行に、原因ごとの対応（`--rerun` を付ける前の確かめを含む）を書く
- **満たす受け入れ条件:** 5550:10・5550:11
- **進め方:** 再現のテスト（偽の子が `workflow_failed` を返しても、今は 5 回起動し直し、知らせに原因が無い）→ 通す最小の実装 → 整理。旧形式の子の `summary` と、`failure` の識別子の欄（`step`・`error.type`・`workflow`・`requests`）に作り物の資格情報（英数字と `_` だけのものを含む）を入れても、知らせに出ないことも縛る。手順書は文言のテストを書かない（`AGENTS.md` の「DON'T」）

### Task 9: 起動し直しをやめた見守りプロセスの後を、`start` が必要なときだけ起動する `--succeed` の見守りプロセスで継ぎ、知らせの書き込みの混雑を試し直す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/keep.py`（`_open_run_down`・`_hand_give_up`・`hold_lock_until`・`holder`・`succession`・`waiting_successor`・`mark_successor`・`clear_successor`・`_run_down_told`・`detach`・`run`・`_Keeper`・`Ports`）・`plugins/ndf/src/ndf/progress/plan/cli.py`（`_cmd_create`・`_detach_keep`・`_cmd_keep`）・`plugins/ndf/src/ndf/progress/plan/cli_parser.py`・`plugins/ndf/contracts/limits/plan.keep-succeed.json`（新設）・`plugins/ndf/contracts/schemas/io/lanes.args.schema.json`（生成）・`plugins/ndf/docs/contracts/commands.md`（生成）・`plugins/ndf/tests/progress/test_plan_keep.py`
- **変更内容:** 設計書の決定 7 の順序を書く。中身は次のとおりである
  - 見守りプロセスは、知らせを開く前に、`lock_plan` の中で失敗した実行の ID を載せた `plan_resumed` を読む
  - `start` の見守りプロセスの起動の手順は、詳細設計書の `_detach_keep` に従う。見守りプロセスがいない場合は通常の起動をする。動いている場合は、排他を持つ pid が知らせの `keeper_pid` と一致するときに `--succeed` での引き継ぎを検討する。待っている後継の確かめと起動の順序も、詳細設計書に従う
  - 後継は排他を決まった秒まで待ち、取ったら `keep.succeed` を消す
  - 知らせの書き込みが混雑したら、同じ見守りプロセスで試し直す
  - 目印（詳細設計書の `since`）より後の `plan_resumed` があれば、知らせを開かずに見守りを続け、そのとき読んだ番号を新しい目印にする
- **満たす受け入れ条件:** 5550:8
- **進め方:** 設計書のテスト設計の「決定 7（順序）」の 3 つの時点と、起動が失敗した後の打ち直し、正常に動いている計画への `start`、知らせの書き込みの混雑の最中の `start`、諦めを決めた直後の `start`、終わる途中の見守りプロセスがいる間に続けて打った `start`、前の見守りプロセスが排他を放してから後継が取るまでの間に打った `start` のそれぞれで、失敗するテスト → 通す最小の実装 → 整理。排他・起動・子は関数を差し替え、本物の時間を待たない

## レビューの単位

分け方の理由: 合わせた見込みは約 2,280 行で、上限の 1,000 行を超える。そこで、2 つの根本原因の流れを別の単位にし、それぞれを詳細設計書の依存の向き（共有の部品 → 使う側）で分けた。どの単位も単独でテストが通り、マージした後も既存の振る舞いを壊さない。例えば「耐久の層」は使う側が無くても関数を足すだけで、「再開の合図」はイベントが増えるだけで読み手がまだ無い。「失敗の判定」と「失敗からの続き」は合わせると 500 行で、目安の 400 行を超える。そこで、純粋な関数（DB と DBOS を読まず表でテストできる）と、読み書きと順序を持つ `advance` に分けた。見守りプロセスも、知らせの中身（受け入れ条件 10・11）と、`start` との順序（決定 7）がそれぞれ単独でレビューできるので分けた。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 読み取り | Task 1 | 5550:1・5550:2・5550:3・5550:12 | 260 | 1 | 無し | 1 |  |
| 待ちの吸収 | Task 2 | 5550:4・5550:5 | 160 | 2 | 読み取り（吸収は store.read の読みの上に積み、同じ関数 progress/run.py::wait・plan/cli.py::_cmd_wait・plan/cli.py::_ensure_keeper と同じテストのファイルを触る） | 4 |  |
| 耐久の層 | Task 3 | 5550:6・5550:9 | 380 | 1 | 無し | 2 |  |
| ステップのリトライ | Task 4 | 5550:6 | 300 | 2 | 耐久の層（14 個のステップが durable.retrying_step で装飾される） | 5 |  |
| 再開の合図 | Task 5 | 5550:8 | 120 | 1 | 無し | 3 |  |
| 失敗の判定 | Task 6 | 5550:7・5550:8・5550:11 | 270 | 3 | 耐久の層（judge が durable.Failure と durable.retrying_names を読む）、ステップのリトライ（unreceived が deliver.received を使い、judge がリトライを付けたステップの登録を前提にする）、再開の合図（judge が plan.Resumed を受け取る） | 6 |  |
| 失敗からの続き | Task 7 | 5550:7・5550:8・5550:9 | 230 | 4 | 失敗の判定（advance が judge・failure_of・RunStopped を呼び、同じテストのファイル test_plan_run_failed.py を触る）、読み取り（同じ関数 plan/run.py::advance の冒頭の読みを触る）、再開の合図（advance が resumed_for で start の合図 plan_resumed を読む） | 7 |  |
| 知らせの原因 | Task 8 | 5550:10・5550:11 | 240 | 4 | 失敗の判定（知らせが止まりの種類 workflow_failed と metrics.failure の形を読む） | 8 |  |
| 見守りの引き継ぎ | Task 9 | 5550:8 | 320 | 5 | 知らせの原因（同じ関数 keep.py::_hand_give_up と同じテストのファイル test_plan_keep.py を触る）、再開の合図（_open_run_down が resumed_for を使い、同じ関数 cli_parser.py::parser と cli.py::_cmd_create を触る）、失敗からの続き（規約のページ commands.md を同じく作り直し、後を継いだ見守りプロセスの子が advance の fork で続く） | 9 |  |

## 並列と直列

直接・間接の依存がなく、変更範囲が重ならない単位は並列に進める。同じファイルでも、変更する関数が異なれば並列に進められる。変更範囲が重なるかは、`plan.units.json` の `files` の値どうしを [ndf-touch-symbols-and-unit-conflict.md](../../docs/specifications/ndf-touch-symbols-and-unit-conflict.md) の I5 で比べて決める。`::` の無い値はファイル全体を指すので、同じファイルの別の関数の指定とも重なる。クラスの指定（`a.py::C`）と、そのメソッドの指定（`a.py::C.m`）も重なる。例えば「読み取り」と「再開の合図」は、どちらも `plan/cli.py` を触るが、前者は `_cmd_status`・`_cmd_wait`・`_ensure_keeper`、後者は `_cmd_create`・`_read_start`・`_BEFORE` を指定しており、重ならないので並列に流す。統合のときは同じファイルの別の箇所の取り込みになる。変更範囲が重なる単位どうしは、直列にする。例えば「読み取り」と「待ちの吸収」は、同じ関数 `progress/run.py::wait`・`plan/cli.py::_cmd_wait` とテストのファイル `test_plan_wait.py`・`test_wait_units.py`（ファイル全体の指定）を触るので、「読み取り」の後に「待ちの吸収」を流す。下の表は、今の `ndf plan units render` の出力をそのまま載せたものである。表の中身は、この段落の基準（関数の粒度の重なり）で並んでいる。一方、列見出しは今の生成のとおり「触るファイルが重ならない」のままで、ファイル単位の古い言い方である。生成する見出しを関数の粒度に合う言い方へ直すのは、この計画では行わず、別の Issue（[#5575](https://github.com/devbasex/ai-plugins/issues/5575)）で行う。直した版の `ndf plan units render` で作り直すと、この表の見出しも新しい言い方になる。

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 読み取り、耐久の層、再開の合図 | 読み取り: 耐久の層、ステップのリトライ、再開の合図、失敗の判定、知らせの原因<br>耐久の層: 読み取り、待ちの吸収、再開の合図<br>再開の合図: 読み取り、待ちの吸収、耐久の層、ステップのリトライ | 無し |
| 2 | 待ちの吸収、ステップのリトライ | 待ちの吸収: 耐久の層、ステップのリトライ、再開の合図、失敗の判定、失敗からの続き、知らせの原因、見守りの引き継ぎ<br>ステップのリトライ: 読み取り、待ちの吸収、再開の合図 | 読み取り → 待ちの吸収: 吸収は store.read の読みの上に積み、同じ関数 progress/run.py::wait・plan/cli.py::_cmd_wait・plan/cli.py::_ensure_keeper と同じテストのファイルを触る<br>耐久の層 → ステップのリトライ: 14 個のステップが durable.retrying_step で装飾される |
| 3 | 失敗の判定 | 失敗の判定: 読み取り、待ちの吸収 | 耐久の層 → 失敗の判定: judge が durable.Failure と durable.retrying_names を読む<br>ステップのリトライ → 失敗の判定: unreceived が deliver.received を使い、judge がリトライを付けたステップの登録を前提にする<br>再開の合図 → 失敗の判定: judge が plan.Resumed を受け取る |
| 4 | 失敗からの続き、知らせの原因 | 失敗からの続き: 待ちの吸収、知らせの原因<br>知らせの原因: 読み取り、待ちの吸収、失敗からの続き | 失敗の判定 → 失敗からの続き: advance が judge・failure_of・RunStopped を呼び、同じテストのファイル test_plan_run_failed.py を触る<br>読み取り → 失敗からの続き: 同じ関数 plan/run.py::advance の冒頭の読みを触る<br>再開の合図 → 失敗からの続き: advance が resumed_for で start の合図 plan_resumed を読む<br>失敗の判定 → 知らせの原因: 知らせが止まりの種類 workflow_failed と metrics.failure の形を読む |
| 5 | 見守りの引き継ぎ | 見守りの引き継ぎ: 待ちの吸収 | 知らせの原因 → 見守りの引き継ぎ: 同じ関数 keep.py::_hand_give_up と同じテストのファイル test_plan_keep.py を触る<br>再開の合図 → 見守りの引き継ぎ: _open_run_down が resumed_for を使い、同じ関数 cli_parser.py::parser と cli.py::_cmd_create を触る<br>失敗からの続き → 見守りの引き継ぎ: 規約のページ commands.md を同じく作り直し、後を継いだ見守りプロセスの子が advance の fork で続く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触る既存のファイルで大きいのは `plan/run.py` 969 行・`store.py` 977 行・`plan/__init__.py` 979 行・`progress/run.py` 999 行・`plan/cli.py` 823 行。同じファイルを触るタスクは最大で 9 つのうち 5 つ（`plan/cli.py`）だが、並列に流す単位どうしは別の関数を触る。`plan/run.py` を覆うテストは 13 ファイルに 267 件ある。失敗の判定は設計の段階で `run_failed.py` に分けてあり、`plan/run.py` へ積むのは `advance` の分岐と装飾の付け替えだけである |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `keep.hold_lock_until` と `durable_locks.wait_lock`（同じ形の待ちのループ）、新設の `progress/plan/run_failed.py` と既存の `progress/run_failed.py`（同じモジュール名で責務が違う）、5 つの単位が触る `plan/cli.py` | 同じ形の処理が 2 か所に分かれるか、同じ名前が別の意味を持つか、複数の単位が同じファイルを積み重ねる |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 順番待ちのレーンの枠を返す変更（ https://github.com/devbasex/ai-plugins/issues/4091 ）が `plan/run.py` と見守りプロセスを触りうる | 設計書の「影響と危険」のとおり、先にマージされた側に合わせて取り込む |
| 同じ名前のモジュール `progress/run_failed.py`（スプリントの再開）が既にあり、新設の `progress/plan/run_failed.py` と import を取り違えうる | `plan/` の中からは `from ndf.progress.plan import run_failed` の形で import し、取り違えはテストで落ちる。名前を揃えるかはスプリントの終わりの cross-refactoring の候補にする |
| `ndf check --write-spec` が作る `commands.md` を「再開の合図」「失敗からの続き」「見守りの引き継ぎ」の 3 つの単位が書き換える | 3 つの単位を直列にし（再開の合図 → 失敗からの続き → 見守りの引き継ぎ）、各単位で作り直してコミットする |
| 11.3.x のプロセスが動いている間は、そのプロセスが書き込みの排他で読み続ける | 設計書の「影響と危険」のとおり、ステップのリトライで吸収する。リリースの後の確かめは要求仕様書の「リリース後の確認の計画」で行う |

## 切り戻し手順

- 単位ごとに revert で戻せる。ステートマシンの DB の表の形と保存先は変えないので、データの移行は無い。足したイベント `plan_resumed` を戻したバージョンが読めるかは確かめていない（未確認: 種類の表に無いイベントを読んだときの振る舞い）
- 「失敗からの続き」を戻すときは注意が要る。戻したバージョンの `advance`（11.3.12 の `plan/run.py` の `advance`）は、番号 `k` の実行が `ERROR` なら記録した例外を返し直す。そのため、fork で続いていた計画（`k` が `ERROR`、`k+1` が fork した実行）は、戻したバージョンでは `k` で止まる。そこで、戻す前に、fork を読めるバージョン（この変更を含むバージョン）のまま、動いている計画を完了させる。戻した後に止まった計画が見つかったら、fork を読めるバージョンを入れ直して続ける
- 切り戻しの手順では、耐久ワークフローの記録（DBOS の行）を消さない。これまでの手作業（要求仕様書の「何が起きたか」の 2）は失敗の行を SQL で消すもので、失敗の履歴を戻せない形で失う。共通原則 C4 の「戻せない操作（データの削除）」に当たり、必ず人の承認が要る。上の 2 つの方法で戻せない計画が残ったときは、行を消さずに切り戻しを止め、対象の計画と実行の ID、消すと失うもの（失敗した実行の例外とステップの記録）を示して人の承認を求める

## 完了の定義

- [ ] 受け入れ条件（5550:1〜5550:12）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `uv run --frozen --project . --all-extras pytest plugins/ndf/tests -q -n 4 -k "store or plan_run or plan_cli or durable or keep or plan_wait or wait_units or plan_start or deliver"`、`bash scripts/check-lint.sh`、`ndf check`、`claude plugin validate .` が通る
- [ ] リリース後の確認: 次に動かす並列開発計画で、知らせ `run_down` の原因の区別とステップ・続けるコマンドが実際の止まりと合う（受け入れ条件 10・11）
