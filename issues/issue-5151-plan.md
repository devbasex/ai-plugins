# 並列開発計画: 待機レーンを同時実行の上限に数えず、待機を出るときだけ上限の判定を通す実装計画（#5151）

受け入れ条件のハッシュ値: #5151=cfb19509f33e

## 関連リンク

- 要求仕様: [issue-5151-requirements.md](./issue-5151-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/5151 ）。受け入れ条件は `5151:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-5151-design.md](./issue-5151-design.md)。詳細設計書: [issue-5151-design-detail.md](./issue-5151-design-detail.md)
- モード: `standard`（起動の許可・リレーハブ・耐久ワークフローの振る舞いと `ndf lanes status`・`ndf relay` の出力を変え、公開インタフェースに触れるため）

## 修正対象

詳細設計書の「モジュールマップ」のファイルと、設計書の「設計の結果」の文書とテストである。関数ごとの仕様は詳細設計書の各セクションにある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/contracts/workflow/progress.json` | 計画の事象 `standby_left`・`standby_returned` を足す |
| `plugins/ndf/contracts/limits/parallel-machine.standby.json`（新設） | 生きているラッパーの枠の倍率 2 |
| `plugins/ndf/src/ndf/core/durable_locks.py` | 起動の排他（`admit_lock_path`・`admit_lock`・`AdmitBusy`）を `machine.py` から移す |
| `plugins/ndf/src/ndf/progress/lane/types.py`・`fold.py` | 待機の記録（`StandbyMark`・`Wait`・`Standby`）と `row_resumed` の `act`・`answered` を畳み込む |
| `plugins/ndf/src/ndf/progress/lane/waits.py` | 待機の唯一の判定 `standby_of`・`_phase_wait`・`_approval_waits` |
| `plugins/ndf/src/ndf/progress/lane/machine.py` | `count`・`over_cap`・`admitted` が待機レーンを引き、`machine-total` を判定する。`standby_seats`・`total_cap` を新設 |
| `plugins/ndf/src/ndf/progress/lane/launch.py` | `Seat.standby` と `--standby`、`resume_commands` の `--act`・`--answered` |
| `plugins/ndf/src/ndf/progress/lane/__init__.py` | `record_resumed` に `act`・`answered` |
| `plugins/ndf/src/ndf/progress/plan/run_acts.py`・`run_snapshot.py`・`run_state.py` | 手 `Leave`・写しの `standby`・上限で待った周の印 |
| `plugins/ndf/src/ndf/progress/plan/run_decide.py`・`deliver_decide.py` | 待機を出る手を作り、行を始める手と割り当てより先に並べる。待機レーンの返送を `Leave` へ回す |
| `plugins/ndf/src/ndf/progress/plan/deliver.py` | `leave_line` と、予約の受領でだけ閉じる `close_delivered` |
| `plugins/ndf/src/ndf/progress/plan/run.py` | 耐久ステップ `leave_standby`（許可・予約・返送か起動・照合・予約を放す）と `_retry_without_seat` |
| `plugins/ndf/src/ndf/progress/plan/status_view.py` | 待機の理由・`machine-total`・`metrics.machine` の `standby`・`total` |
| `plugins/ndf/src/ndf/progress/plan/cli.py`・`cli_parser.py` | `ndf lanes seats` の `standby` と `row resumed` の `--act`・`--answered` |
| `plugins/ndf/src/ndf/domains/relay/keep_cache.py` | 返送の直前のキャッシュの判定 `reusable`・`CacheLeft` |
| `plugins/ndf/src/ndf/domains/relay/signals.py`・`wrapper_answer.py` | 回答の要求と結果の `attempt`・`require_cache`・`cache-expired`。子を止める直前の確かめ |
| `plugins/ndf/src/ndf/domains/relay/seats.py`・`cli.py`・`hub.py` | `--standby`・`--require-cache`・通常の起動の排他。ハブが要求の `standby` を本数から引く |
| 確定仕様 2 本・手順書 2 本・用語集（T15 の対象ファイル） | 新しい数え方を書く（受け入れ条件 13） |

## タスク分解

分け方と順番の理由: 機能追加なので、最初に今の数え方のうち変えない部分を退行テストで縛る（Task 1）。変えない部分は、開発ループ・一時レーン・計画の外・承認でない質問・CI の待ち・中止である。その後は設計の依存の向きに沿って、次の順に進める。

1. 契約と共有の部品を作る（事象・畳み込み・待機の判定・ハブの `standby`・キャッシュの判定・受領の記録）
2. それを使う側を切り替える（起動の許可・`ndf lanes seats`・`ndf lanes status`・待機を出る手の実行）
3. 最後に、判断が待機を出る手を出し始める

- 判断（Task 14）は実行（Task 13）より後に置く。打つ耐久ステップが無いまま判断が手を出すと、途中のマージで計画が止まるためである
- 待機の判定（Task 3）は DB を読まない純粋な関数である（設計書の決定 1）。そのため、許可・seats・status のどれよりも先に作れる
- キャッシュの判定（Task 9・10）と受領の記録（Task 11・12）は、計画の数え方と独立している。早くから並列に作れる

### Task 1: 今の数え方を縛る退行テスト

- **対象ファイル:** `plugins/ndf/tests/progress/test_lane_machine.py`
- **変更内容:** 開発ループの行の質問待ちとリリース待ち・一時レーン・計画の外のラッパー・区分の無い質問と `ndf-ask:` の質問・CI を待つ実行中の行を 1 本と数えること、中止が上限で待たないこと、上限を稼働中の数より下げても止めないことを、今のコードで通るテストにする
- **満たす受け入れ条件:** 5151:8・5151:10・5151:12
- **進め方:** 今のコードで通ることを確かめてから以降のタスクへ進む（変えない振る舞いを縛るテストなので、失敗から始めない）

### Task 2: 事象と受領の記録を契約に足して畳み込む

- **対象ファイル:** `plugins/ndf/contracts/workflow/progress.json`、`plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/lane/fold.py`、`plugins/ndf/tests/progress/test_lane_fold_dispatch.py`
- **変更内容:** 事象 `standby_left`・`standby_returned`（中身は `lane`・`row`・`act`・`covers`）を契約に足し、`PlanView.standby_marks` へキーごとの最後の記録として畳む。`row_resumed` の `act`・`answered` を `LaneRow.resumed_acts` へ畳む。同じキーに `standby_left` が続いても 1 回と畳む
- **満たす受け入れ条件:** 無し（Task 3・13 が使う部品）
- **進め方:** 畳み込みの失敗するテスト → 契約と畳み込み → 整理

### Task 3: 待機の唯一の判定 `standby_of`

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/waits.py`（`standby_of`・`_phase_wait`・`_approval_waits`）、`plugins/ndf/tests/progress/test_lane_fold_dispatch.py`
- **変更内容:** 詳細設計書の「`lane/waits.py` の `standby_of`」のとおり。判定に必要な値を欠くレーンは空の `Standby`（1 本と数える）。`row_held` を持たない行は正常な待ちなしとして扱う。リリースのリクエストは `Request.release` で解けたかを決め、その試験も置く。未完了の予約（`Standby.reserved`）を待ちとは独立に返す
- **満たす受け入れ条件:** 5151:1・5151:2・5151:7・5151:8
- **進め方:** 詳細設計書の単体テストの観点（正常・境界値・異常）を失敗するテストにする → 実装 → 整理

### Task 4: リレーハブが要求の `standby` を本数から引く

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/hub.py`（`_standby`・`_over_cap`・`submit`・`drain`）、`plugins/ndf/src/ndf/core/durable_locks.py`（処理中の印・`in_flight`）、`plugins/ndf/src/ndf/domains/relay/cli.py`（`_parser`・`_hub`）、`plugins/ndf/tests/domains/relay/test_relay_hub_held.py`
- **変更内容:** `ndf relay spawn --standby <名前>`（繰り返し可・`--replace` を要する）と要求の `standby` を受け、本数を `｜(動いているラッパー ∪ held) − standby − 対象｜` で数える。`held` に無い名前は無視し、`held` にある名前の通常の起動は今のとおり断る（不変条件 I6・I7）。`hub.submit` が処理中の起動の要求の印を書き、`drain` が処理する要求を `processing/` へ移し、時間切れで処理が始まっていれば `hub_in_flight` を返す（詳細設計書の「処理中の起動の要求」。印の書き消しと読み取りは `core/durable_locks.py`）
- **満たす受け入れ条件:** 5151:4
- **進め方:** 失敗するテスト → 実装 → 整理

### Task 5: 起動の排他を `core/durable_locks.py` へ移す

- **対象ファイル:** `plugins/ndf/src/ndf/core/durable_locks.py`、`plugins/ndf/src/ndf/progress/lane/machine.py`（`admit_lock`・`LockBusy`・`LOCK_PATH` を消す）、`plugins/ndf/tests/progress/test_lane_machine.py`
- **変更内容:** 振る舞いを変えずに移す。中継（Task 7）も同じ排他を取るため、計画と中継の両方が読める `ndf.core` に置く（設計書の決定 4）
- **満たす受け入れ条件:** 無し（Task 6・7 の前提）
- **進め方:** 既存のテストが移した後もそのまま通ることで確かめる

### Task 6: 起動の許可が待機レーンを引き、`--standby` をハブへ渡す

- **対象ファイル:** `plugins/ndf/contracts/limits/parallel-machine.standby.json`、`plugins/ndf/src/ndf/progress/lane/machine.py`、`plugins/ndf/src/ndf/progress/lane/launch.py`（`Seat`・`replace`）、`plugins/ndf/src/ndf/progress/plan/run.py`（`launch_lane`・`_relaunch`・`_retry_without_seat`）、`plugins/ndf/tests/progress/test_lane_machine.py`、`plugins/ndf/tests/progress/test_plan_run_relaunch.py`
- **変更内容:** `count` が稼働中の数と残りうる数を返し、処理中の起動の要求の印の対象も稼働中に数える。`over_cap` が `machine-lanes` と、行を始める起動に限り `machine-total` を判定する。倍率は上限の設定の既存の項目 `factor` で持ち、`limits.value("parallel-machine.standby", "factor")` で読む（`Policy` とスキーマに項目を足さない）。`standby_seats` で待機レーンの名前を作り、`Seat.standby` から `--standby` で渡す。`admitted` の `go` を `go(held, standby)` に切り替えるのと同時に、既存の呼び手を同じ単位で直す。`launch_lane`・`_relaunch` の `go` は `go(held, standby, *, seated, chosen)` にし、席を使う呼び出しは `seated=True` をキーワードで渡す。`_retry_without_seat` の `again` は `again(held, standby)` にする。行を始める起動だけが `starts=True` で呼ぶ。引き継いだ予約の打ち直しのための `recounted` もここで作る。`lanes_of` はまだ `standby_of` を呼ばず、`PlanLanes.standby` を空のまま返す（除外を有効にするのは Task 14）
- **満たす受け入れ条件:** 5151:1・5151:2・5151:4・5151:7・5151:12
- **進め方:** 設計書のテスト設計の 1・2・4・7・I5 の行を、`PlanLanes.standby` を直接与える失敗するテストにする。既存の `launch_lane`・`_relaunch` の席あり・席なしの起動のテストが、`go` の形を変えた後も通ることを確かめる → 実装 → 整理

### Task 7: `ndf lanes seats` の待機の理由と、通常の起動の排他

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/cli.py`（`_cmd_seats`）、`plugins/ndf/src/ndf/domains/relay/seats.py`、`plugins/ndf/src/ndf/domains/relay/cli.py`（`_lane_seats`・`_under_admit_lock`）、`plugins/ndf/tests/progress/test_plan_seats.py`、`plugins/ndf/tests/domains/relay/test_relay_cli_seats.py`、`plugins/ndf/tests/domains/relay/test_relay_cli.py`
- **変更内容:** `ndf lanes seats` が `items[].standby` を返し、通常の `spawn`・`restart` が起動の排他を取ってから seats を読み、要求に `standby` を載せる。排他を取れない間は `relay.hub-wait` の内で待ち、越えたら要求を送っていないと分かる失敗を返す。要求を送った後にハブの処理中で時間切れになったら `hub_in_flight` を返す
- **満たす受け入れ条件:** 5151:4
- **進め方:** 設計書のテスト設計の「I4（通常の起動との競合）」「I7」の行を失敗するテストにする → 実装 → 整理

### Task 8: `ndf lanes status` の待機の見え方

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/status_view.py`、`plugins/ndf/tests/progress/test_plan_held_status.py`
- **変更内容:** レーンの行に `standby`、`machine_wait.reason` に `machine-total`、`metrics.machine` に `standby`・`total` を足し、`lanes`・`machine_lanes` から待機レーンを除く
- **満たす受け入れ条件:** 5151:11
- **進め方:** 失敗するテスト → 実装 → 整理

### Task 9: 返送の直前のキャッシュの判定 `reusable`

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/keep_cache.py`（`reusable`・`CacheLeft`）、`plugins/ndf/tests/domains/relay/test_keep_cache.py`
- **変更内容:** 設計書の決定 2 の寿命の表のとおり、会話の記録だけから判定する。状態の `ttl` で補わない
- **満たす受け入れ条件:** 無し（設計書の決定 2。Task 13 の返送が使う）
- **進め方:** 寿命の表の行ごとに失敗するテスト（時刻は注入する時計）→ 実装 → 整理

### Task 10: `--require-cache` と試行の ID

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/signals.py`、`plugins/ndf/src/ndf/domains/relay/wrapper_answer.py`、`plugins/ndf/src/ndf/domains/relay/wrapper.py`（`_write_state`）、`plugins/ndf/src/ndf/domains/relay/cli.py`（`_parser`・`_answer`・`_wait_result`）、`plugins/ndf/tests/domains/relay/test_relay_wrapper_question.py`
- **変更内容:** 回答の要求と結果に `attempt` と `require_cache` を足し、ラッパーが子を止める直前に `reusable` で確かめ、失効か不明なら子を止めず質問を閉じずに `cache-expired` を書く。`write_answer` は前の試行の `entered` 以外の結果を消す。ラッパーは `wrapper.json` に `answer_features` を書き、`--require-cache` は要求を書く前にそれを読んで、対応しなければ要求を書かずに `unsupported` を返す。結果の待ち時間切れは `pending` にし、`--withdraw <attempt>` で取り下げられるようにする。ラッパーは子を止めると決めたら、同じ排他の中で `answer.json` を消してから止める。`relay/cli.py` の回答の待ちの試験もこのファイルに置く（`test_relay_cli.py` は Task 7 が触るため、並列に流せるよう分ける）
- **満たす受け入れ条件:** 無し（設計書の決定 2 と「処理の流れ」の「キャッシュを確かめる時点」）
- **進め方:** 設計書のテスト設計の「キャッシュの寿命」「回答の試行と結果」の行を失敗するテストにする → 実装 → 整理

### Task 11: `ndf lanes row resumed` の `--act`・`--answered`

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/cli_parser.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`（`_row_resumed`）、`plugins/ndf/src/ndf/progress/lane/__init__.py`（`record_resumed`）、`plugins/ndf/src/ndf/progress/lane/launch.py`（`resume_commands`）、`plugins/ndf/tests/progress/test_plan_deliver.py`
- **変更内容:** `--act`（1 回）と `--answered`（1 組ずつ繰り返す）を受けて `row_resumed` に載せ、再開のコマンドもこの形で組む。渡さない今の呼び方の意味は変えない
- **満たす受け入れ条件:** 5151:9
- **進め方:** 設計書のテスト設計の「`--answered` の繰り返し」の行を失敗するテストにする → 実装 → 整理

### Task 12: 待機を出る手の入力と、受領でだけ閉じる処理

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/deliver.py`、`plugins/ndf/tests/progress/test_plan_deliver.py`
- **変更内容:** `leave_line`（覆った回答の部分を計画の順に並べ、末尾で 1 回だけ再開と続行を指示する）と、予約の `act` と `answered` を持つ `row_resumed` があるリクエストだけを閉じる `close_delivered`。`to_wrapper` の結果を確定して入らないものと未確定（`pending`）に分け、取り下げの `withdraw` を足す
- **満たす受け入れ条件:** 5151:9
- **進め方:** 設計書のテスト設計の「リクエストを閉じる（一部の受領）」「回答が複数ある予約」の入力の行を失敗するテストにする → 実装 → 整理

### Task 13: 耐久ステップ `leave_standby`

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/run_acts.py`（`Leave`）、`plugins/ndf/src/ndf/progress/plan/run_snapshot.py`（`Snapshot`）、`plugins/ndf/src/ndf/progress/plan/run.py`、`plugins/ndf/tests/progress/test_plan_run_deliver.py`、`plugins/ndf/tests/progress/test_plan_run_relaunch.py`
- **変更内容:** 待機を出る手を `admitted` に掛け、排他の中で `standby_left` を書いてから返送か続きの起動を打つ。`cache-expired`・`unsupported` なら同じ予約で続きの起動。`pending` なら取り下げてから決める。`no-seat` の打ち直しは外側の `held`・`standby` を渡し許可を呼び直さない。`answer_delivered` は受領の証拠（`entered`・予約の `act` を持つ `row_resumed`）があるときだけ書き、起動の成功では書かない。引き継いだ予約は照合してから、`recounted` の中で打ち直す。回数を使い切ったときと一部だけ受領したときは、受領していないキーだけを `standby_returned` で戻す。写しは未完了の予約を、待ちとは独立に予約の記録から復元する。この時点では判断がまだ `Leave` を出さないので、今の流れは変わらない
- **満たす受け入れ条件:** 5151:5・5151:9・5151:10
- **進め方:** 設計書のテスト設計の 5・9・10・I3・「予約の引き継ぎ」「席の無い打ち直し」の行を、`Leave` を直接打つ失敗するテストにする。予約の直後に途切れた計画から `snapshot_of` と `_leaves` を通して同じ予約の手が作られること、続きの起動の成功を記録した後に子が受領せずに終わると打ち直すことも試験にする → 実装 → 整理

### Task 14: 判断が待機を出る手を先に並べる

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/machine.py`（`lanes_of`）、`plugins/ndf/src/ndf/progress/plan/run_state.py`、`plugins/ndf/src/ndf/progress/plan/run_decide.py`、`plugins/ndf/src/ndf/progress/plan/deliver_decide.py`、`plugins/ndf/tests/progress/test_plan_run_order.py`、`plugins/ndf/tests/progress/test_plan_run_deliver.py`
- **変更内容:** `machine.lanes_of` が `waits.standby_of` を呼ぶように切り替え、待機レーンを稼働中の数から外す除外をここで有効にする。`_leaves` で待機を出る手を作り、行を始める手と割り当てより先に並べる。稼働上限（`machine-lanes`・`machine-total`）で待った周だけ、行を始める手と割り当てを打たない（排他の待ち `lock` の周は止めない）。消えた待機レーンの起動し直しを、すべての待ちが解けたかで分ける。待機レーンの返送を `Leave` へ回す
- **満たす受け入れ条件:** 5151:3・5151:5・5151:6・5151:9・5151:10
- **進め方:** 設計書のテスト設計の 3・6・「消えた待機レーン」「一部だけ解けたレーンの回復」の行を失敗するテストにする → 実装 → 整理

### Task 15: 確定仕様・手順書・用語集を書き直す

- **対象ファイル:** `docs/specifications/ndf-parallel-machine-plan-limit.md`、`docs/specifications/ndf-parallel-plan-phases-and-idle-list.md`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/skills/development-workflow/references/parallel-checks.md`、`docs/glossary/glossary.json`、`docs/glossary.md`、`docs/glossary/ndf-parallel.md`
- **変更内容:** 設計書の「用語」の 3 語（待機レーンを追加、稼働中のレーンとフェーズの意味の変更）と、新しい数え方・待機を出るときの許可を書く
- **満たす受け入れ条件:** 5151:13
- **進め方:** 実装と読み合わせる（文言を確かめるテストは書かない）

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

分け方の理由: 見込みの差分はおよそ 3,500 行で、上限の 1,000 行を超える。そのため、タスクの依存の向きで 9 つの単位に分けた。どの単位もマージした時点でテストが通り、計画が動く。

- 待機レーンを稼働中の数から外す除外は、空きを使う 3 つの経路（行を始める起動・通常の起動・待機を出る手）がすべて新しい許可を通るまで有効にしない。除外の入口は `machine.lanes_of` が `standby_of` を呼ぶ 1 か所で、単位「待機を出る手の判断」（マージの順 8）で入れる。それより前の単位は、部品と試験だけを入れ、数え方は今のままである。除外を先に有効にすると、許可を通らない今の承認の返送が、新しい起動の使った空きを再利用して上限を超えるためである

- 待機の判定・ハブの `standby`・キャッシュの確かめ・受領の記録は、互いに独立した部品である。別の単位にして並列に流す
- 待機を出る手は、実行（耐久ステップ）と判断を別の単位にし、実行を先にする。判断を先に入れると、打つ側の無い手が並ぶためである
- 文書は実装のすべてと読み合わせるので、最後に置く

目安の 400 行を超える単位が 4 つある。

| 単位 | 見込みの行数 |
| --- | ---: |
| 起動の許可の数え方 | 490 |
| 待機の見え方と通常の起動の排他 | 420 |
| 返送の直前のキャッシュの確かめ | 580 |
| 待機を出る手の実行 | 525 |

それでも、`render` の分け方の案（タスクごとに分ける）は採らない。分けると、部品だけで使う側の無い単位（排他の移設だけ・判定の関数だけ）か、表示だけの単位ができる。そうした単位は、単独で読んでも何を満たすかが分からない。4 つとも上限の 1,000 行は下回る。行数は追加と削除の和である。数えないパスは無い（再生成するファイルとロックファイルを触らない）。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 待機の判定 | Task 1・2・3 | 5151:1・5151:2・5151:7・5151:8・5151:10・5151:12 | 400 | 1 | 無し | 1 |  |
| ハブの standby | Task 4 | 5151:4 | 240 | 1 | 無し | 2 |  |
| 起動の許可の数え方 | Task 5・6 | 5151:1・5151:2・5151:4・5151:7・5151:12 | 490 | 2 | 待機の判定（count と admitted が standby_of の結果で待機レーンを引く。T1 の退行テストと同じ test_lane_machine.py も触る）、ハブの standby（起動の許可が ndf relay spawn へ --standby を渡すので、CLI とハブが先に受けられないと起動が引数の誤りで落ちる） | 3 |  |
| 待機の見え方と通常の起動の排他 | Task 7・8 | 5151:4・5151:11 | 420 | 3 | 起動の許可の数え方（通常の spawn・restart が core へ移した起動の排他を取り、status が count の稼働中の数と残りうる数を読む）、ハブの standby（通常の spawn・restart の要求に載せる standby をハブが引くので、ハブが先に読めないと待機レーンで断られる） | 6 |  |
| 返送の直前のキャッシュの確かめ | Task 9・10 | 無し | 580 | 2 | ハブの standby（どちらも relay/cli.py の引数の定義（_parser）に引数を足すので、片方を先にして衝突を避ける） | 4 |  |
| 再開の受領の記録 | Task 11・12 | 5151:9 | 380 | 2 | 待機の判定（row_resumed の act・answered を畳み込む型と処理（T2）の上で、記録を書き、受領でリクエストを閉じる） | 5 |  |
| 待機を出る手の実行 | Task 13 | 5151:5・5151:9・5151:10 | 525 | 3 | 起動の許可の数え方（待機を出る手は admitted を通り、外側の許可の held・standby を席の無い打ち直しへ渡す）、返送の直前のキャッシュの確かめ（開いた質問への返送に ndf relay answer --require-cache と cache-expired を使う）、再開の受領の記録（leave_line と --act・--answered で入力を組み、予約の照合に row_resumed の受領を読む） | 7 |  |
| 待機を出る手の判断 | Task 14 | 5151:3・5151:5・5151:6・5151:9・5151:10 | 390 | 4 | 待機を出る手の実行（判断が手 Leave を出し始める前に、それを打つ耐久ステップが要る。先に判断だけを入れると、打てない手が並ぶ）、待機の見え方と通常の起動の排他（この単位で待機レーンの除外を有効にする。通常の spawn・restart が同じ起動の排他で数えるようになる前に有効にすると、通常の起動が待機レーンの分の空きを使って上限を超える） | 8 |  |
| 数え方の文書 | Task 15 | 5151:13 | 240 | 5 | 待機を出る手の判断（確定仕様・手順書・用語集を、マージした実装と読み合わせて書く（受け入れ条件 13）） | 9 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 待機の判定、ハブの standby | 待機の判定: ハブの standby、返送の直前のキャッシュの確かめ<br>ハブの standby: 待機の判定、再開の受領の記録 | 無し |
| 2 | 起動の許可の数え方、返送の直前のキャッシュの確かめ、再開の受領の記録 | 起動の許可の数え方: 返送の直前のキャッシュの確かめ、再開の受領の記録<br>返送の直前のキャッシュの確かめ: 待機の判定、起動の許可の数え方、待機の見え方と通常の起動の排他、再開の受領の記録<br>再開の受領の記録: ハブの standby、起動の許可の数え方、待機の見え方と通常の起動の排他、返送の直前のキャッシュの確かめ | 待機の判定 → 起動の許可の数え方: count と admitted が standby_of の結果で待機レーンを引く。T1 の退行テストと同じ test_lane_machine.py も触る<br>ハブの standby → 起動の許可の数え方: 起動の許可が ndf relay spawn へ --standby を渡すので、CLI とハブが先に受けられないと起動が引数の誤りで落ちる<br>ハブの standby → 返送の直前のキャッシュの確かめ: どちらも relay/cli.py の引数の定義（_parser）に引数を足すので、片方を先にして衝突を避ける<br>待機の判定 → 再開の受領の記録: row_resumed の act・answered を畳み込む型と処理（T2）の上で、記録を書き、受領でリクエストを閉じる |
| 3 | 待機の見え方と通常の起動の排他、待機を出る手の実行 | 待機の見え方と通常の起動の排他: 返送の直前のキャッシュの確かめ、再開の受領の記録、待機を出る手の実行<br>待機を出る手の実行: 待機の見え方と通常の起動の排他 | 起動の許可の数え方 → 待機の見え方と通常の起動の排他: 通常の spawn・restart が core へ移した起動の排他を取り、status が count の稼働中の数と残りうる数を読む<br>ハブの standby → 待機の見え方と通常の起動の排他: 通常の spawn・restart の要求に載せる standby をハブが引くので、ハブが先に読めないと待機レーンで断られる<br>起動の許可の数え方 → 待機を出る手の実行: 待機を出る手は admitted を通り、外側の許可の held・standby を席の無い打ち直しへ渡す<br>返送の直前のキャッシュの確かめ → 待機を出る手の実行: 開いた質問への返送に ndf relay answer --require-cache と cache-expired を使う<br>再開の受領の記録 → 待機を出る手の実行: leave_line と --act・--answered で入力を組み、予約の照合に row_resumed の受領を読む |
| 4 | 待機を出る手の判断 | 待機を出る手の判断: 無し | 待機を出る手の実行 → 待機を出る手の判断: 判断が手 Leave を出し始める前に、それを打つ耐久ステップが要る。先に判断だけを入れると、打てない手が並ぶ<br>待機の見え方と通常の起動の排他 → 待機を出る手の判断: この単位で待機レーンの除外を有効にする。通常の spawn・restart が同じ起動の排他で数えるようになる前に有効にすると、通常の起動が待機レーンの分の空きを使って上限を超える |
| 5 | 数え方の文書 | 数え方の文書: 無し | 待機を出る手の判断 → 数え方の文書: 確定仕様・手順書・用語集を、マージした実装と読み合わせて書く（受け入れ条件 13） |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触るファイルの最大は `plan/run.py` 941 行・`relay/signals.py` 885 行・`plan/run_decide.py` 818 行・`plan/cli.py` 817 行で、どれも 1,000 行を下回る。同じファイルを触るタスクの割合は最大で `relay/cli.py` の 3/15（20%）で、関数が分かれている。主なテストは `test_plan_run_order.py` 59 件・`test_relay_cli.py` 55 件・`test_keep_cache.py` 45 件・`test_lane_machine.py` 43 件・`test_relay_wrapper_question.py` 37 件。起動の排他の移設（Task 5）は設計の決定 4 による変更なので、準備のリファクタリングではなく Task 5 として単位の中で行う |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `relay/cli.py`（単位「ハブの standby」「待機の見え方と通常の起動の排他」「返送の直前のキャッシュの確かめ」の 3 つが触る）と、待機の判定の結果を整形する 3 か所（`machine.standby_seats`・`plan/cli.py` の `_cmd_seats`・`status_view.py`）、`plan/run.py` の `leave_standby` と今の `launch_lane`・`deliver` の失敗の数え方 | 別の単位が同じファイルへ足した処理と、同じ判定の結果を別々に整形する処理は、単位の中のレビューでは重複が見えないため |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 単位「起動の許可の数え方」だけがマージされ、`--standby` を受けない旧いハブと組み合わさる | 単位「ハブの standby」を先に要る単位にした。配った後に旧いバージョンが混ざる場合は、起動の手が `machine-lanes` の待ちに戻す（設計書の「影響と危険」） |
| 待機を出る手の単位が大きく、レビューが収束しにくい（実行 525 行） | 実行と判断を別の単位に分け、実行の単位のテストは `Leave` を直接打つ形に限る |

## 完了の定義

- [ ] 受け入れ条件（5151:1〜5151:13）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 単位ごとに `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress plugins/ndf/tests/domains/relay -q -n 4` と `bash scripts/check-lint.sh` が通る
- [ ] 確定仕様・手順書・用語集を実装と読み合わせた（受け入れ条件 13）
