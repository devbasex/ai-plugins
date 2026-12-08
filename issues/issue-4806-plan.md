# プランのステップのやり直し: 再起動でホスト名が変わっても、動いていない前の子の記録では止まらないの実装計画（#4806）

受け入れ条件のハッシュ値: #4806=84ce2074da0e

## 関連リンク

- 要求仕様: [issue-4806-requirements.md](./issue-4806-requirements.md)
- 設計書: [issue-4806-design.md](./issue-4806-design.md)、詳細設計書: [issue-4806-design-detail.md](./issue-4806-design-detail.md)
- モード: `standard`。スプリントの課題が 5 つ（#4336・#4592・#4806・#5004・#5164）あり、実装計画を省く条件「課題 1」に当たらない

## 修正対象

詳細設計書の「モジュールマップ」からコピーした。プレリファクタリング（Task 1〜3）の行はコピー元に無いので足した。理由は各タスクにある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/core/plan/runner.py` | プレリファクタリング: 回答と提示・待ちの印（`_routes`〜`_record_run`、`waiting_path`〜`stored_result`）と、状態の保存先の解決（`resolve_state_dir`〜`_select_run`）を新しいモジュールへ移す。本体: `run_step`・`_result_of`・`final_result` が停止結果に `metrics.child_record` を載せる |
| `plugins/ndf/src/ndf/core/plan/presentation.py` | 新設（プレリファクタリング）。`runner.py` から移した回答と提示・待ちの印 |
| `plugins/ndf/src/ndf/core/plan/state_dirs.py` | 新設（プレリファクタリング）。`runner.py` から移した状態の保存先の解決 |
| `plugins/ndf/src/ndf/progress/run.py` | プレリファクタリング: サブコマンドの入口（`_cmd_next`〜`with_env`）を新しいモジュールへ移す。本体: `_step_draft`・`_failed_with`（引数 `child_record`）・`_failed_report` |
| `plugins/ndf/src/ndf/progress/run_cli.py` | 新設（プレリファクタリング）。`run.py` から移したサブコマンドの入口 |
| `plugins/ndf/src/ndf/progress/command.py` | プレリファクタリング: 引き継ぎの確かめ（`Carry`・`_read_carry`・`_check_carry`・`_carried`）を `carry.py` へ移す。本体: `_add_stage_writes` が `retry` に `--release-child`・`--stop`・`--confirm` を足す |
| `plugins/ndf/src/ndf/progress/carry.py` | プレリファクタリング: `command.py` から移した引き継ぎの確かめを受け取る |
| `plugins/ndf/contracts/limits/plan.child-lease.json` | 新設。期限・更新の間隔・止める上限・ロックの待ち |
| `plugins/ndf/src/ndf/core/plan/lease.py` | 新設。見張りのプロセス（`main`・`claim`・`renew`・`beat_decide`・`patrol_decide`・`exit_plan`・`notify`）と、記録のロック・起動の識別値・時計（`held`・`machine_marks`・`boottime`・`Lease.from_arg`） |
| `plugins/ndf/src/ndf/core/plan/steps.py` | `run`・`ensure_previous_stopped`・`StepRefused` を変え、`judge_record`・`_read_bytes`・`_store_is_local`・`_parent_alive`・`_reserve`・`_drop_if_ours`・`_note_created`・`_spawn_watcher`・`_read_notice`・`child_record_metrics` を新設し、`_write_pid` を削除する |
| `plugins/ndf/src/ndf/core/plan/records.py` | `_keep_step_child`・`recorded_step_child` を新設 |
| `plugins/ndf/contracts/schemas/io/plan.result.schema.json` | `metrics.child_record` を足す |
| `plugins/ndf/src/ndf/progress/run_failed.py` | `checked_child_record`・`child_record_detail`・`child_record_routes` を新設 |
| `plugins/ndf/contracts/workflow/progress.json` | 事象 `child_released` の行を足す |
| `plugins/ndf/src/ndf/progress/gate/finishing.py` | `_cmd_retry`・`_retry_stopped` が解除の手順へ振り分け、解除の途中の通常の `retry` を断る |
| `plugins/ndf/src/ndf/progress/gate/release_child.py` | 新設。`release`・`replayed_release`・`releasing_of`・`_check`・`_move_aside`・`Releasing` |
| `plugins/ndf/tests/core/plan/test_lease.py` | 新設。見張りの判定の単体テスト |
| `plugins/ndf/tests/core/plan/test_steps.py` | 判定・予約・知らせのテスト |
| `plugins/ndf/tests/core/plan/test_runner.py` | 停止結果の `child_record` のテスト。プレリファクタリングでは、移した関数を参照するテストの読み込み先を直す |
| `plugins/ndf/tests/progress/test_release_child.py` | 新設。工程の結果と記録を外すやり直しのテスト |

## タスク分解

分け方と順番の理由は次のとおりである。

- **本体の最初は退行テストにする。** 変更の種類は機能追加なので、Task 4 は今の振る舞いを縛る退行テストにする。縛るのは同じホストの記録の扱い（受け入れ条件 5）である
- **その前にプレリファクタリング（Task 1〜3）を置く。** 上限 1,000 行に近い 3 つのモジュールを分ける。どれも、この課題と #5164 の差分を足すと `ndf check` の行数の上限を超えるためである。上限は `plugins/ndf/src/ndf/checks/rules.json` の `structure.max_lines` にある
- **本体は詳細設計の依存の向きに沿って積む。** 後のタスクが前のタスクの関数と欄を読むためである

| 順 | 積むもの | モジュール |
| --- | --- | --- |
| 1 | 見張り | `lease` |
| 2 | やり直しの前の判定と起動 | `steps` |
| 3 | 停止結果と工程の失敗の結果 | `records`・`runner`・`run`・`run_failed` |
| 4 | 記録を外すやり直し | `release_child` |

`steps.py` は同じスプリントの #5004 が先に変える。そのため Task 4 以降は、#5004 の打ち切りの単位の後に始める。実装の順は設計書の「影響と危険」にあり、#5004 → #4806 → #5164 である。

### Task 1: `runner.py` から回答と提示・状態の保存先の解決を移す

- **対象ファイル:** `plugins/ndf/src/ndf/core/plan/runner.py`、`plugins/ndf/src/ndf/core/plan/presentation.py`（新設）、`plugins/ndf/src/ndf/core/plan/state_dirs.py`（新設）、`plugins/ndf/src/ndf/core/plan/cli.py`、`plugins/ndf/tests/core/plan/test_runner.py`
- **変更内容:** 回答と提示・待ちの印（約 225 行）を `presentation.py` へ移す。状態の保存先の解決（約 70 行）を `state_dirs.py` へ移す。呼ぶ側と差し替えるテストの読み込み先を直す。振る舞いは変えない。コピー元に無いファイルを足す理由は、`runner.py` が 952 行あり、上限を超えるためである。超えるのは、この課題（Task 9）と #5164 の差分（見回りと消えた子の結果、約 250 行）を足したときである。設計書が名前を挙げた関数（`run_step`・`_result_of`・`final_result`・`_watch`・`advance`・`_finish`）は移さない
- **満たす受け入れ条件:** 無し（振る舞いを変えないプレリファクタリング）
- **進め方:** 移す前と後で、`plugins/ndf/tests/core/plan/` と `plugins/ndf/tests/progress/` のテストが同じ結果になることを確かめる。振る舞いを変えないので、テストを新しく書かない

### Task 2: `run.py` からサブコマンドの入口を移す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/run_cli.py`（新設）
- **変更内容:** `_cmd_next`〜`with_env`（`_cmd_*`・`add_driving`・`parser`・`main`・`with_env`、約 85 行）を `run_cli.py` へ移し、呼ぶ側の読み込み先を直す。振る舞いは変えない。足す理由は、`run.py` がちょうど 1,000 行あり、Task 10 の差分で上限を超えるためである
- **満たす受け入れ条件:** 無し（振る舞いを変えないプレリファクタリング）
- **進め方:** Task 1 と同じ

### Task 3: `command.py` から引き継ぎの確かめを `carry.py` へ移す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/src/ndf/progress/carry.py`
- **変更内容:** `Carry`・`_read_carry`・`_check_carry`・`_carried`（約 55 行）を、引き継ぎを扱う既存の `carry.py`（112 行）へ移す。振る舞いは変えない。足す理由は、`command.py` が 985 行あり、Task 11 の引数の追加で上限を超えるためである
- **満たす受け入れ条件:** 無し（振る舞いを変えないプレリファクタリング）
- **進め方:** Task 1 と同じ

### Task 4: 同じホストの記録の今の扱いを退行テストで縛る

- **対象ファイル:** `plugins/ndf/tests/core/plan/test_steps.py`
- **変更内容:** 前の版の同じホストの読める記録は、子の組が生きていれば止めてから打ち、終わっていれば外して打つことを縛るテストを足す（設計書の「テスト設計」の「5」の前半。#5004 の後の `ensure_previous_stopped` で今通る形にする）
- **満たす受け入れ条件:** 無し（受け入れ条件 5 は、親の生存を見る振る舞いを足す Task 7 で満たす）
- **進め方:** 今の実装で通るテストを書き、Task 7 以降の変更の間も通り続けることを確かめる

### Task 5: 子の記録の期限の方針を置く

- **対象ファイル:** `plugins/ndf/contracts/limits/plan.child-lease.json`
- **変更内容:** `seconds`（120）・`interval`（30）・`stop`・`lock`・`retries`（10。止め終えられないときに全体を探し直す回数の上限）・`read_by` を持つ方針のファイルを新設する（設計書の決定 2・4）
- **満たす受け入れ条件:** 無し（Task 6・7 が読む値）
- **進め方:** Task 6 のテストがこの値を読むので、Task 6 の最初の失敗するテストと一緒に置く

### Task 6: 見張りのプロセスと、記録のロック・識別値・時計を作る

- **対象ファイル:** `plugins/ndf/src/ndf/core/plan/lease.py`（新設）、`plugins/ndf/tests/core/plan/test_lease.py`（新設）
- **変更内容:** 詳細設計の「見張り（`core/plan/lease.py`）」の関数を新設する。判断は純粋な関数（`beat_decide`・`patrol_decide`・`exit_plan`）に分ける。ファイルとロックを触る関数（`claim`・`renew`・`held`）と、エントリポイント（`main`）も分ける。子孫を止めるときは #5004 の `process_group.stop_marked` を関数の中で読み込む。止め終えられないまま呼び直しが `retries` 回に達した後の生存の確かめに使う `process_group.still_alive` も、このタスクで足す
- **満たす受け入れ条件:** 無し（Task 7・8 が使う部品。設計書の決定 1・4 の行をここで縛る）
- **進め方:** 設計書の「テスト設計」の「決定 1」「決定 1（終わり方）」「決定 4」の行を失敗するテストとして先に書き、通す最小の実装を足す。時計・プロセスの一覧・ロックは差し替え、子のプロセスを起動しない

### Task 7: やり直しの前の判定と予約を作る

- **対象ファイル:** `plugins/ndf/src/ndf/core/plan/steps.py`、`plugins/ndf/tests/core/plan/test_steps.py`
- **変更内容:** `judge_record`・`_read_bytes`・`_store_is_local`・`_parent_alive`・`_reserve`・`_drop_if_ours` を新設する。`ensure_previous_stopped`（返りと引数）と `StepRefused` を変える。別のホストの記録は期限で判定する。同じ起動・同じ名前空間の記録は、親の生存を見て回収する。記録が無いか外せるときは、ロックの中で予約を書く
- **満たす受け入れ条件:** 4806:1・4806:2・4806:5
- **進め方:** 次の行を失敗するテストとして先に書き、実装する。受け入れ条件 1・2 と、「E4」「1（再起動の後）」「起動の手順」「回収（#5004 との合わせ）」「pid の使い回し」「ロックの待ち」「回収の後の判定」の行である

### Task 8: ステップの起動を見張り経由にし、知らせを読む

- **対象ファイル:** `plugins/ndf/src/ndf/core/plan/steps.py`、`plugins/ndf/tests/core/plan/test_steps.py`
- **変更内容:** `run` が予約の後に見張りを起動し（`_spawn_watcher`）、`_note_created` で作成時刻を書き足す。続けて知らせのパイプを読み（`_read_notice`）、`expired`・`taken`・`stop_unconfirmed` なら `interrupted` を返す。`child_record_metrics` を新設し、`_write_pid` を削除する
- **満たす受け入れ条件:** 無し（受け入れ条件 1・2 の起動の経路。Task 7 の条件のテストが通り続けることで確かめる）
- **進め方:** 「決定 4（親の結果）」と「ログと結果（C1）」のプランのログの行を失敗するテストとして先に書き、実装する

### Task 9: プランの停止結果に、止まった子の記録を載せる

- **対象ファイル:** `plugins/ndf/src/ndf/core/plan/records.py`、`plugins/ndf/src/ndf/core/plan/runner.py`、`plugins/ndf/contracts/schemas/io/plan.result.schema.json`、`plugins/ndf/tests/core/plan/test_runner.py`
- **変更内容:** `_keep_step_child`・`recorded_step_child` を新設する。`run_step`・`_result_of`・`final_result` は、`refused` で止まった回の停止結果に `metrics.child_record` を載せる
- **満たす受け入れ条件:** 4806:3
- **進め方:** 停止結果の説明に記録の絶対パスが載り、結果の形の検査を通るテスト（受け入れ条件 3 のプランの側）を先に書き、実装する

### Task 10: 工程の失敗の結果に、記録の場所と次の手を載せる

- **対象ファイル:** `plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/run_failed.py`、`plugins/ndf/tests/progress/test_release_child.py`（新設）
- **変更内容:** `checked_child_record`・`child_record_detail`・`child_record_routes` を新設する。`_step_draft`・`_failed_with`・`_failed_report` は、`child_record` を失敗の事象と `ndf progress wait` の結果へ運ぶ。`no_seen` の止まりの `routes.retry` は利用者の回答を空けたままにし、`metrics.needs_user` を載せる
- **満たす受け入れ条件:** 4806:3・4806:4
- **進め方:** 次の 3 つを失敗するテストとして先に書き、実装する。受け入れ条件 3 の `ndf progress wait` の側、「4」の行の前半（`routes.retry` と `needs_user`）、「ログと結果（C1）」の結果と事象の行である

### Task 11: 記録を外すやり直しを作る

- **対象ファイル:** `plugins/ndf/contracts/workflow/progress.json`、`plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/src/ndf/progress/gate/finishing.py`、`plugins/ndf/src/ndf/progress/gate/release_child.py`（新設）、`plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/tests/progress/test_release_child.py`
- **変更内容:** 事象 `child_released` の行を足し、`retry` に `--release-child`・`--stop`・`--confirm` を足す。`release`・`replayed_release`・`releasing_of`・`_check`・`_move_aside` を新設する。`finishing` は `--release-child` があれば解除の手順へ渡し、解除の途中の通常の `retry` を断る。`run._failed_report` は、工程が解除の途中だと `releasing_of` で分かれば、同じ解除のコマンドを打ち直す手を載せる。`releasing_of` をこのタスクで作るので、Task 10 ではなくここで足す
- **満たす受け入れ条件:** 4806:4
- **進め方:** 「4」の行の後半（回答を入れて打つと記録が退避先へ移り、続く `next` でステップが打たれる）と「決定 3」の行を失敗するテストとして先に書き、実装する

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| runner.py を分ける | Task 1 | 無し | 640 | 1 | 無し | 2 |  |
| run.py と command.py を分ける | Task 2・3 | 無し | 310 | 1 | 無し | 3 |  |
| 期限の方針と見張り | Task 4・5・6 | 無し | 680 | 2 | 打ち切りで子孫を止める（#5004。見張りが #5004 の process_group.stop_marked を呼び、退行テストが #5004 の後の ensure_previous_stopped を縛る。test_steps.py を両方が足す） | 6 |  |
| やり直しの前の判定と起動 | Task 7・8 | 4806:1・4806:2・4806:5 | 600 | 3 | 期限の方針と見張り（判定と起動が lease.py のロック・識別値・時計と見張りの入口を使う） | 8 |  |
| 停止結果と工程の失敗の結果 | Task 9・10 | 4806:3・4806:4 | 380 | 4 | やり直しの前の判定と起動（停止結果が steps.child_record_metrics の欄を運ぶ）、runner.py を分ける（runner.py を 1,000 行の上限より下げてから停止結果の欄を足す）、run.py と command.py を分ける（run.py を 1,000 行の上限より下げてから失敗の結果を変える） | 9 |  |
| 記録を外すやり直し | Task 11 | 4806:4 | 640 | 5 | 停止結果と工程の失敗の結果（解除の手順が失敗の事象の child_record と run_failed の次の手を読み、test_release_child.py を両方が足す）、run.py と command.py を分ける（command.py を 1,000 行の上限より下げてから retry の引数を足す） | 11 |  |

分け方の理由: 課題 1 つの見込みは約 3,100 行で、上限 1,000 行を超える。そのため詳細設計の依存の向きで分ける。

- **プレリファクタリング（Task 1〜3）は、本体と混ぜずに単位にする。** 振る舞いを変えないためである（`implementation-plan` の `pre-refactoring.md` の「別の Pull Request へ分ける」）
- **`runner.py` の移動は単独の単位にする。** 約 600 行あるためである。`run.py` と `command.py` の移動は合わせて 1 つにする
- **本体は 4 つに分ける。** 見張り（Task 4〜6）・判定と起動（Task 7・8）・停止結果と工程の失敗の結果（Task 9・10）・記録を外すやり直し（Task 11）である

どの単位も、前の単位の関数と欄だけを使い、単独でテストが通る。数えないパスは無い。

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | runner.py を分ける、run.py と command.py を分ける | runner.py を分ける: incomplete の欠けの受け渡しのテスト（#4336）、run.py と command.py を分ける、期限の方針と見張り、やり直しの前の判定と起動、worker の入口を分ける（#5004）、打ち切りで子孫を止める（#5004）、worker の SIGTERM（#5004）、終わりを受けた印と読み終えた結果（#5164）<br>run.py と command.py を分ける: runner.py を分ける、期限の方針と見張り、やり直しの前の判定と起動、worker の入口を分ける（#5004）、打ち切りで子孫を止める（#5004）、worker の SIGTERM（#5004）、終わりを受けた印と読み終えた結果（#5164） | run.py と command.py を分ける → incomplete の欠けの受け渡しのテスト（#4336）: `_cmd_show` を `run_cli.py` へ移した後に、#4336 が `show` の履歴へ欄 `filled_gaps` を足す |
| 2 | 期限の方針と見張り | 期限の方針と見張り: incomplete の欠けの受け渡しのテスト（#4336）、runner.py を分ける、run.py と command.py を分ける、worker の入口を分ける（#5004）、worker の SIGTERM（#5004） | 打ち切りで子孫を止める（#5004） → 期限の方針と見張り: 見張りが #5004 の process_group.stop_marked を呼び、退行テストが #5004 の後の ensure_previous_stopped を縛る。test_steps.py を両方が足す |
| 3 | やり直しの前の判定と起動 | やり直しの前の判定と起動: incomplete の欠けの受け渡しのテスト（#4336）、runner.py を分ける、run.py と command.py を分ける、worker の入口を分ける（#5004）、worker の SIGTERM（#5004） | 期限の方針と見張り → やり直しの前の判定と起動: 判定と起動が lease.py のロック・識別値・時計と見張りの入口を使う |
| 4 | 停止結果と工程の失敗の結果 | 停止結果と工程の失敗の結果: incomplete の欠けの受け渡しのテスト（#4336）、worker の入口を分ける（#5004）、worker の SIGTERM（#5004）、終わりを受けた印と読み終えた結果（#5164） | やり直しの前の判定と起動 → 停止結果と工程の失敗の結果: 停止結果が steps.child_record_metrics の欄を運ぶ<br>runner.py を分ける → 停止結果と工程の失敗の結果: runner.py を 1,000 行の上限より下げてから停止結果の欄を足す<br>run.py と command.py を分ける → 停止結果と工程の失敗の結果: run.py を 1,000 行の上限より下げてから失敗の結果を変える |
| 5 | 記録を外すやり直し | 記録を外すやり直し: incomplete の欠けの受け渡しのテスト（#4336）、worker の入口を分ける（#5004）、worker の SIGTERM（#5004）、終わりを受けた印と読み終えた結果（#5164）、子の消失の見回りと結果（#5164） | 停止結果と工程の失敗の結果 → 記録を外すやり直し: 解除の手順が失敗の事象の child_record と run_failed の次の手を読み、test_release_child.py を両方が足す<br>run.py と command.py を分ける → 記録を外すやり直し: command.py を 1,000 行の上限より下げてから retry の引数を足す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | `runner.py` の回答と提示・状態の保存先の解決を移す（Task 1）。`run.py` のサブコマンドの入口を移す（Task 2）。`command.py` の引き継ぎの確かめを `carry.py` へ移す（Task 3） | 測った値: `runner.py` 952 行・`run.py` 1,000 行・`command.py` 985 行・`finishing.py` 706 行・`steps.py` 319 行・`records.py` 244 行・`run_failed.py` 277 行。3 つは、この課題と #5164 の差分で行数の上限（1,000 行）を超える。同じファイルを触るタスクの割合は `steps.py` が 11 のうち 2 つ（Task 7・8）、`runner.py` が 11 のうち 2 つ（Task 1・9）。既存のテストは `test_steps.py` 12 件・`test_runner.py` 40 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `steps.py` の子の記録の読み書き（この課題の `judge_record`・`_read_bytes`、#5004 の `_created_of`、#5164 の `_read_record`）。子の終わりの受け取り（この課題の `_read_notice` と、#5164 の `runner._watch`・`_signal_outcome`）。`test_steps.py` と `test_runner.py` の時計・子の起動・プロセスの一覧の差し替え | 同じスプリントの 3 つの課題が、同じ子の記録と子の終わり方を別々の関数で読み、同じテストのファイルに似た差し替えを足す。単位をまたいだ重複を見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `steps.py` は #5004・この課題・#5164 の差分で約 900 行になり、上限 1,000 行に近づく | 見張りを `lease.py` へ分ける（詳細設計）。単位の PR で `ndf check` の行数を見て、上限を超えるなら同じ単位の中で責務ごとに分ける |
| プレリファクタリングで移す関数を、ほかのモジュールやテストが `runner.X` などの名前で差し替えている | 移した単位の中で、呼ぶ側と差し替えるテストの読み込み先をすべて直し、範囲のテストで確かめる |
| 見張りと子のプロセスの実際の振る舞いは、自動テストで確かめない | 設計書の「未確認のまま残ること」の手動確認をリリース後に行う |

## 完了の定義

- [ ] 受け入れ条件（4806:1〜4806:5）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `standard` の確かめの段階（範囲のテスト・`ndf check`・cross-review の収束）を通す。詳しくは `quality-gates`
