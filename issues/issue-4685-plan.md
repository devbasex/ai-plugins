# レーンの行: その行のスプリントを指す ID だけで始め、どのスプリントも指さない ID で残った行を CLI で直せるようにする実装計画（#4685）

受け入れ条件のハッシュ値: #4685=dce8572827b7

## 関連リンク

- 要求仕様: [issue-4685-requirements.md](./issue-4685-requirements.md)（受け入れ条件 1〜10）
- 設計書: [issue-4685-design.md](./issue-4685-design.md)。詳細設計書: [issue-4685-design-detail.md](./issue-4685-design-detail.md)
- 単位: [issue-4685-plan.units.json](./issue-4685-plan.units.json)
- モード: `standard`（公開インタフェース（`ndf lanes row` のサブコマンドの返り）が変わり、新設する関数が 2 つ以上あるため、設計書・詳細設計書・実装計画のどれも省けない）

## 修正対象

詳細設計書の「モジュールマップ」から引き写す。関数ごとの仕様は詳細設計書の各セクションにある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/progress/store.py` | `MachineRow`・`machines_by_id`・`machines_by_name` を足す。計画の排他の記録のキー `PLAN_LOCKS_KEY` と、接続を借りて返す前に記録を消す `borrow` を置き、`store.transaction`・`store.run_within` が使う |
| `plugins/ndf/src/ndf/progress/lane/types.py` | `sprint_name`・`digest_of` を `launch.py` から移す。`OwnSprint`・`MissedEnd`・`LaneRow.recovered`・`LaneRow.reattached` を足す |
| `plugins/ndf/src/ndf/progress/lane/fold.py` | `_row_from` で復旧の印を行に覚える |
| `plugins/ndf/src/ndf/progress/lane/__init__.py` | 行のスプリントの判定（`own_sprints`・`names_own_sprint`）、`lock_plan` の 1 回化、`lock_sprint_plan`・`guard_new_sprint`、`start_row`・`sprint_row`・`end_found`・`end_row`・`record_answer_at`・`record_answer`・`record_resumed`・`_mark`・`_locked_row`、`RowChange`・`cancel_row`・`reattach_row` と補助の関数 |
| `plugins/ndf/src/ndf/progress/lane/launch.py` | `sprint_name`・`_digest` を `types` から読む。`LoopSeen`・`loop_seen`・`WrapperSeen`・`RecoveryTarget`・`Recovery`・`recovery_commands`・`RECOVERY_REASON` を足す |
| `plugins/ndf/src/ndf/core/places.py` | `resolve` に `migrate` を足し、`migration_pending` を足す |
| `plugins/ndf/src/ndf/domains/loop/store.py` | `read_existing` を足す |
| `plugins/ndf/src/ndf/domains/loop/cli.py`・`control_decide.py` | `loop start --row` が計画の排他の中で行が実行中かを確かめる。`loop stop` に `--row` を足し、結び付きが違えば断る |
| `plugins/ndf/src/ndf/domains/relay/hub.py`・`cli.py`・`tmux.py` | 起動の要求で席をセッションのユーザーオプション `@ndf_seat` に付ける。`relay ls --sessions` で各ラッパーのセッションの有無と席を載せる。`relay stop --seat` は受付箱へ要求を書かず、`hub.stop_seated` が受付箱の排他（`hub.lock`）を取り、tmux への 1 回の要求（`Tmux.stop_if_seat`）で席を照らしてから止め、排他を解いてからラッパーの終了を待つ。停止理由 `stop_not_started`・`stop_started`・`stop_unconfirmed` を返す |
| `plugins/ndf/contracts/causes/stop_not_started.json`・`stop_started.json`・`stop_unconfirmed.json` | 新設。席つきの停止の停止理由（`result.stopped` は表に無い種類を断るため） |
| `plugins/ndf/src/ndf/progress/plan/wait.py` | `read_seen` に終わりの取りこぼしの照合と照合後の読み直しを足し、`wait` が照合の時機（`MISSED_END_INTERVAL`）を測り、`report` が照合の結果を `warnings` へ写す |
| `plugins/ndf/src/ndf/progress/plan/wait_decide.py` | `Seen.missed`・`MissedNotice` を足し、`done` が通知済みでない照合の警告で待ちを終え、`next_wait` が `--known-missed`・`--missed-checked-at` を付ける（閉じた行は既存の知らせで終える） |
| `plugins/ndf/src/ndf/progress/command.py` | `LaneHooks` を足し、`_cmd_new`・`_cmd_cancel`・`_append` でレーンの口を打つ |
| `plugins/ndf/src/ndf/progress/run.py` | `Env.ending` を足し、`append`・`_complete` が終端の前に口を打つ |
| `plugins/ndf/src/ndf/progress/gate/answering.py` | `lane_hooks` を足し、`lane_env` に `ending` を足す |
| `plugins/ndf/src/ndf/progress/gate/entry.py` | `progress_main` が `new`・`cancel` にレーンの口を渡す |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | `answered_row`・`answer_request` |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | `_row_end`・`_row_resumed`・`_no_row`、`_row_change`・`_row_cancel`・`_row_reattach`・`_arg_by`、`_record_request_answer`、`_dispatch`・`_cmd_status`・`_recovery_where`・`_recovery_view` |
| `plugins/ndf/src/ndf/progress/plan/status_view.py` | `RecoveryRead`・`recovery_reads`・`recovery_items` |
| `plugins/ndf/src/ndf/progress/plan/touches.py` | `_recovered_finals`・`_missed_loop_ends`・`_observed_rows`・`_sprint`・`_one_round` |
| `plugins/ndf/contracts/workflow/progress.json` | 事象 `row_reattached` |
| `plugins/ndf/docs/contracts/commands.md`・`plugins/ndf/contracts/schemas/io/lanes.args.schema.json` | 生成物（`ndf check --write-spec`）。公開の引数を変える Task 6・Task 7・Task 8・Task 9 のそれぞれで作り直す |
| `plugins/ndf/contracts/schemas/io/relay.args.schema.json`・`plugins/ndf/contracts/schemas/io/loop.args.schema.json`・`plugins/ndf/docs/contracts/exit-codes.md` | 生成物（`ndf check --write-spec`）。`relay stop --seat`・`loop stop --row` と停止理由 3 つを足す Task 9 で作り直す |
| `plugins/ndf/contracts/schemas/io/lanes.result.schema.json` | 手書きの結果スキーマ。`metrics.replayed`（Task 6）、`metrics.missed`（Task 8）、`items` の `--recovery` の項目（Task 9）を足す |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 誤った ID で残った行の直し方の手順 |
| `plugins/ndf/tests/progress/test_lane.py`・`test_lane_launch.py`・`test_plan.py`・`test_plan_answer.py`・`test_plan_touches_retry.py`・`test_plan_run_recovery.py` | 設計書の「テスト設計」の各行 |
| `plugins/ndf/tests/domains/relay/test_relay_hub.py` | 席つきの停止（`hub.stop_seated`）のセッション自身の席（`@ndf_seat`）の照合・1 回の tmux 要求での停止・照会の結果の分類・排他を取れない場合・取得の間隔と締切・排他を解いてからの終了待ち・停止理由・`relay ls --sessions`（詳細設計書の「`relay stop --seat`（`hub.stop_seated`）」の行） |
| `plugins/ndf/tests/support/plan_rows.py` と、正常系の準備で `start_row` を呼ぶ既存のテスト（Task 1 に一覧） | 行のスプリントを正規の名前で作る準備にそろえる（Task 1） |

## タスク分解

分け方と順番の理由:

- 変更の種類が不具合なので、最初のタスクで再現のテスト（今は落ちる `row start` の受け入れ）を置き、根本原因の入口（`row start`）を直す
- 以後は詳細設計書の依存の向き（`store` ← `lane.types` ← `lane` ← `plan` ← `plan.cli`）に沿って、共有の部品を作るタスクを先に、使う側を後に置く
- 行のスプリントの判定と計画の排他は、検索・回答・終端・復旧のすべてが使うので Task 1 で作る
- 復旧の 2 つのコマンド（Task 6・Task 7）は、行の検索が誤った ID の行を返さなくなった後（Task 2）に置く。先に置くと、通常の終わりと復旧が同じ行を取り合う
- `--recovery` の確かめ（Task 9）は、残りのコマンドとして `row cancel`・`row reattach` を組み立てるので、2 つのコマンドの後に置く
- 引数の生成物（`commands.md`・`lanes.args.schema.json`、Task 9 では `relay.args.schema.json`・`loop.args.schema.json` も）は、公開の引数を変える Task 6・Task 7・Task 8・Task 9 のそれぞれで作り直す。NDF を変える Pull Request では `.github/workflows/script-structure.yml` が `ndf check` を打ち、生成物が引数の定義と合わなければ落ちるためである。手書きの結果スキーマも、結果のキーを足す Task 6・Task 8・Task 9 で変える
- オーガナイザーの手順（Task 10）は、手順が使うコマンドと出力がそろった後に書くので最後に置く

### Task 1: 再現のテストを置き、`row start` がその行のスプリントを指し終わっていない ID だけを受ける

- **対象ファイル:** `plugins/ndf/src/ndf/progress/store.py`、`plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/lane/launch.py`、`plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_lane_launch.py`、`plugins/ndf/tests/support/plan_rows.py`、下の「既存のテストの準備」の各ファイル
- **変更内容:** 詳細設計書の「行のスプリントの判定」「計画の排他（`lock_plan`）」「`start_row`」。`machines_by_id`・`machines_by_name`・`OwnSprint`・`own_sprints`・`_own_refusal` を足し、`sprint_name`・`digest_of` を `types` へ移す。`lock_plan` を同じトランザクションで 1 回だけ SQL を送る形にし、記録のキーと消す処理（`borrow`）を `store` に置く。セーブポイントの中で初めて取った計画は記録に残さない
- **既存のテストの準備:** 既存のテストの多くは、`sa`・`sb`・`a-1` のような正規でない名前でスプリントを作り、正常系の準備として `start_row` を呼ぶ。この Task の確かめで、これらは準備の段階で `stopped` になる。このため、行のスプリントを正規の名前（`sprint_name(計画, レーン, 行のキー)`）とレーンの親で作って `start_row` まで進める準備の関数を `tests/support/plan_rows.py` に置き、次のファイルの正常系の準備をそれにそろえる。`tests/progress/gate/conftest.py`、`test_lane_begin_locked.py`、`test_lane_liveness.py`、`test_lane_machine.py`、`test_lane.py`、`test_plan_answer.py`、`test_plan_assign.py`、`test_plan_deliver.py`、`test_plan_idle.py`、`test_plan_lane_add.py`、`test_plan_progress_events.py`、`test_plan.py`、`test_plan_release_settle.py`、`test_plan_run_deliver.py`、`test_plan_run.py`、`test_plan_run_relaunch.py`、`test_plan_run_release.py`、`test_plan_run_seat.py`、`test_plan_run_stall.py`、`test_plan_start_recovery.py`、`test_plan_touches.py`、`test_plan_wait.py`、`test_requests.py`、`test_run_hold.py`（いずれも `plugins/ndf/tests/progress/` の下。一覧は `grep -rln "start_row(" plugins/ndf/tests` で得た）。誤った ID の旧い記録を模すテストは、`start_row` を通さずに `row_started` の事象を直接書いて作る（新しい確かめで断られる経路を準備に使わない）
- **満たす受け入れ条件:** 1、2、5
- **進め方:** 設計書の「テスト設計」の 1・I1（終わったスプリント）・2 のテストを先に置き、今のコードで落ちることを見る → `start_row` に確かめを足して通す → 整理。`lock_plan` は PostgreSQL の方言を模した接続で SQL の回数を数えるテストから始める

### Task 2: 行の検索を行のスプリントとの対応で絞り、`row end`・`row resumed` が行を探せなければ断る

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** 詳細設計書の「行の検索と行を終える処理」と、CLI の `_row_end`・`_row_resumed`・`_no_row`。`names_own_sprint`・`end_found` を足し、`sprint_row` に `lock` を足す。`end_row`・`record_resumed` の返り値の約束は変えない
- **満たす受け入れ条件:** 3、4、5、6
- **進め方:** 3・4 のテスト（誤った ID で `stopped`、事象が増えない）と I2 の並び（前の行が次の行の ID を記録した並び）を先に置いて落とす → 実装 → 既存の 5・6 のテストが通ることを見る

### Task 3: 回答の宛先を行のスプリントとの対応で選び、宛先が決まらなければ計画へ書かずに断る

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/tests/progress/test_plan_answer.py`
- **変更内容:** 詳細設計書の「回答の宛先」。`answered_row` の 2 つの分岐を I2 の条件で選び、`answer_request` に `expected` を足し、`record_answer_at` へ選んだ行を渡す。`_record_request_answer` は排他の外で決めた宛先を渡す
- **満たす受け入れ条件:** 無し（設計書の不変条件 I2 の回答の行。受け入れ条件の番号は持たない）
- **進め方:** 設計書の「テスト設計」の I2（回答）の行を先に置いて落とす → 実装 → 整理

### Task 4: スプリントの作成・完了・中止を計画の排他に入れ、中止でも同じトランザクションで行を終える

- **対象ファイル:** `plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/gate/answering.py`、`plugins/ndf/src/ndf/progress/gate/entry.py`、`plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/tests/progress/test_lane.py`
- **変更内容:** 詳細設計書の「`ndf progress new` とスプリントの終端の書き込み」。`LaneHooks`・`lane_hooks`・`Env.ending`・`lock_sprint_plan`・`SprintPlace`・`cancel_end`・`guard_new_sprint` を足す。終端の処理が読んだスプリントと親を `end_row` へ渡す。中止の後に行を終える口（`cancel_end`）は、この Task では開発ループの行を終えず実行中のまま残す（ループの状態を読む部品は Task 6 で入る。残した行は従来どおり `row end --outcome cancelled` が閉じる）
- **満たす受け入れ条件:** 6
- **進め方:** 設計書の「テスト設計」の決定 7 の行（中止だけで行が中止になる、作成で断る、排他の SQL が 1 回）を先に置いて落とす → 実装 → 6 の既存のテストが通ることを見る

### Task 5: 事象 `row_reattached` と復旧の印を行の畳み込みに足す

- **対象ファイル:** `plugins/ndf/contracts/workflow/progress.json`、`plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/lane/fold.py`、`plugins/ndf/tests/progress/test_lane.py`
- **変更内容:** 詳細設計書の「事象の決まりと行の畳み込み」。`row_reattached` は状態を持つ事象にし、畳み込みの分岐を足さない
- **満たす受け入れ条件:** 無し（Task 6・Task 7 が使う部品）
- **進め方:** `_row_from` の観点（`sprint_id` が変わり開始の番号は変わらない、印つきの `row_ended` で `recovered` が真）のテストを先に置いて落とす → 実装

### Task 6: どのスプリントも指さない ID で残り、行のスプリントが無い実行中の行を `row cancel` で中止にする

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/src/ndf/progress/lane/launch.py`、`plugins/ndf/src/ndf/domains/loop/store.py`、`plugins/ndf/src/ndf/domains/loop/cli.py`、`plugins/ndf/src/ndf/progress/gate/answering.py`、`plugins/ndf/src/ndf/progress/gate/entry.py`、`plugins/ndf/src/ndf/core/places.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/contracts/schemas/io/lanes.result.schema.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/contracts/schemas/io/lanes.args.schema.json`、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** 詳細設計書の「`cancel_row`」と CLI の `_row_change`・`_row_cancel`・`_arg_by`。`RowChange` に `caller`・`by`・`loop` を足し、`_recovery_guard`・`_loop_guard`・`_last_recovery`・`_recovery_answer` を足す。`end_found` に `reason` を足す。ループの状態を読む `places.resolve` の `migrate`・`loop.store.read_existing`・`launch.LoopSeen`・`launch.loop_seen` を足す。`loop start --row` が計画の排他の中で行が実行中かを確かめる。`row cancel` に `--approver`・`--approval-ref` を足す。`cancel_end` が開発ループの行をループが止まっているときに終えるようにし、`lane_hooks` に作業場所を渡す。`row cancel --by` の生成物を作り直し、結果のスキーマの `metrics` に `replayed` を足す
- **満たす受け入れ条件:** 7、9
- **進め方:** 設計書の「テスト設計」の 7・7（行のスプリントがある・決められない）・7（開発ループの行）・7（理由の記録）・既存の `row` のサブコマンド・I3・I4・決定 9・決定 9（印の不備）・決定 10・結果のスキーマの `row cancel` の分を先に置いて落とす → 実装 → `ndf check --write-spec` で生成物を作り直し、`ndf check` が通ることを見る

### Task 7: どのスプリントも指さない ID で残った行を `row reattach` で行のスプリントへ付け直す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/contracts/schemas/io/lanes.args.schema.json`、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan_run_recovery.py`
- **変更内容:** 詳細設計書の「`reattach_row`」と CLI の `_row_reattach`。`_close_if_ended`・`_redeliver_answer` を足し、`_ROW_BY_PLAN` に `reattach` を足す。`row reattach` の生成物を作り直す
- **満たす受け入れ条件:** 8、9
- **進め方:** 設計書の「テスト設計」の 8・8（計画にだけ残った回答）・8（再開の判定）・7（開発ループの行）・I3・I4・決定 9・決定 10・結果のスキーマの `row reattach` の分を先に置いて落とす → 実装 → `ndf check --write-spec` で生成物を作り直す。旧版の読み手（11.3.1 のタグの `fold.py`）で同じ並びを畳めることを手元で確かめ、単位の PR の本文に書く

### Task 8: 復旧で中止した行の最後の観測を早く書き、終わりを取りこぼした行を見守りの周と `ndf lanes wait`・`ndf lanes status` で閉じる

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/touches.py`、`plugins/ndf/src/ndf/progress/plan/wait.py`、`plugins/ndf/src/ndf/progress/plan/wait_decide.py`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/contracts/schemas/io/lanes.args.schema.json`、`plugins/ndf/contracts/schemas/io/lanes.result.schema.json`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/lane/fold.py`、`plugins/ndf/tests/progress/test_plan_touches_retry.py`、`plugins/ndf/tests/progress/test_plan_wait.py`
- **変更内容:** 詳細設計書の「触る場所の観測と、終わりの取りこぼしの照合」。`_recovered_finals`・`_missed_loop_ends`・`lane.close_missed_end`・`MissedEnd`・`LaneRow.reattached` を足す。`close_missed_end` は計画の排他をセーブポイントの外で取り、開発ループの行は `_loop_guard` を通ったときだけ閉じ、結果を `MissedEnd` で返す。`_observed_rows`・`_sprint`・`_one_round` を変え、開発ループの行の照合は 1 周に 1 回にする。`wait.read_seen` と `_cmd_status` は、知らせと行の一覧を組む前に照合し、閉じた行があれば読み直す。`ndf lanes wait` は、閉じた行では既存の知らせで、照合の警告（`held`・`failed`）では `--known-missed` に無いもの（初めて出たか理由が変わった）だけで待ちを終える。通知済みの警告と最後に照合した時刻は `next` の `--known-missed`・`--missed-checked-at` で引き継ぎ、照合は呼び出しをまたいで 60 秒ごとに限る（返る時機は詳細設計書の「触る場所の観測と、終わりの取りこぼしの照合」の表）。`lanes wait` の生成物を作り直し、結果のスキーマの `metrics` に `missed` を足す。照合を省いた読みでも最後に照合した結果を引き継ぎ、呼び出しをまたぐ時刻が未来なら捨てて照合する
- **満たす受け入れ条件:** 8
- **進め方:** 設計書の「テスト設計」の決定 8・決定 7（見守りの照合）・決定 7（`ndf lanes wait`・`ndf lanes status` の照合）の行を先に置いて落とす。`ndf lanes wait` は `wait.wait` の入口から `clock`・`wall`・`sleep` を差し替えて打ち、閉じた通知と警告が同じ応答で返ること、同じ警告では `next` で打ち直しても返らないこと、知らせが続いても照合の SQL が 60 秒あたり 1 回であること、警告・別のレーンの知らせ・同じ警告の照合の順で 3 回目が返らないこと、壁時計を戻すと照合すること、通知済みの警告を含む応答が結果のスキーマを通ることを確かめる → 実装 → `ndf check --write-spec` で生成物を作り直す

### Task 9: `ndf lanes status --recovery` で行のスプリントの候補と残りのコマンドを読み取り専用で返す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/launch.py`、`plugins/ndf/src/ndf/domains/loop/control_decide.py`、`plugins/ndf/src/ndf/domains/loop/cli.py`、`plugins/ndf/src/ndf/domains/relay/hub.py`、`plugins/ndf/src/ndf/domains/relay/cli.py`、`plugins/ndf/src/ndf/domains/relay/tmux.py`、`plugins/ndf/contracts/schemas/io/relay.result.schema.json`、`plugins/ndf/contracts/causes/stop_not_started.json`、`plugins/ndf/contracts/causes/stop_started.json`、`plugins/ndf/contracts/causes/stop_unconfirmed.json`、`plugins/ndf/docs/contracts/exit-codes.md`、`plugins/ndf/contracts/schemas/io/relay.args.schema.json`、`plugins/ndf/contracts/schemas/io/loop.args.schema.json`、`plugins/ndf/src/ndf/core/places.py`、`plugins/ndf/src/ndf/progress/plan/status_view.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/contracts/schemas/io/lanes.result.schema.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/contracts/schemas/io/lanes.args.schema.json`、`plugins/ndf/tests/progress/test_lane_launch.py`、`plugins/ndf/tests/progress/test_plan.py`、`plugins/ndf/tests/domains/relay/test_relay_hub.py`
- **変更内容:** 詳細設計書の「`ndf lanes status --recovery`」「`launch.recovery_commands`」。`_dispatch` の入口で分け、`_recovery_where`・`places.migration_pending`・`_recovery_view` を足す。DB の URL は通常の経路と同じ `store.default_url` で求め、ローカルの保存先の有無は SQLite に限って確かめる。ラッパーが対象の行を動かしているかは、`ndf relay ls --sessions` の `session`・`session_seat`（起動時にセッションへ付けた席 `@ndf_seat`）と `running` で見分ける（詳細設計書の「ラッパーの状態の判定」。登録簿の `seat` は使わない）。`relay stop --seat` と `loop stop --row` を足し、止める側が自分の排他の中で対象を照らす。席つきの停止は、詳細設計書の「ラッパーの状態の判定」「席つきの停止はハブの排他の中で直接行う」のとおり、起動時にセッションへ付けた席（`@ndf_seat`）を、`--recovery`（`relay ls --sessions`）と停止の両方で読む。停止は受付箱へ要求を書かずに `hub.lock` の中で tmux への 1 回の要求で照らして止める。停止理由 3 つを契約に登録し、`relay ls --sessions` の項目を `relay.result.schema.json` に足す。`Tmux.stop_if_seat` の出力が詳細設計書の形で返ることは、実装の前に手元の tmux で確かめて PR に書く。テストはハブの戻り値に加え、`ndf relay stop` が出力した結果 JSON の `cause.kind` を `relay.result.schema.json` で確かめる。`status --recovery` に承認の引数の検証（`_approval_of`）を足す。`ndf check --write-spec` で `relay.args.schema.json`・`loop.args.schema.json`・`commands.md` も作り直す。`dependents` は既存の待ちの判定で求める。`status --recovery` の生成物を作り直し、結果のスキーマの `items` に `--recovery` の項目を足す
- **満たす受け入れ条件:** 8
- **進め方:** 設計書の「テスト設計」の状態の読み取りの行（値・読み取り専用・残りのコマンド・依存）と結果のスキーマの `status --recovery` の分を先に置いて落とす → 実装 → `ndf check --write-spec` で生成物を作り直す。`recovery_commands` は状態の組み合わせを並べたテストで縛る

### Task 10: オーガナイザーの手順を書く

- **対象ファイル:** `plugins/ndf/skills/development-workflow/references/parallel.md`
- **変更内容:** `parallel.md` に次を書く。設計書の「誤った ID で残った行の直し方」の手順、`recovery_commands` の並びの表と、`relay stop`・`loop stop` を打つ直前の確かめ、`relay stop --seat` の結果ごとの次の操作（詳細設計書の「席つきの停止はハブの排他の中で直接行う」の結果の表。`relay stop --seat` は 1 つの復旧の中で打ち直さず、`ok` 以外では残りも打たずに、`--recovery` の今の状態と停止の結果を添えて利用者へ戻す）、`wrapper` が `legacy` のときの移し方（同じ詳細設計書の「`legacy` のラッパーの移し方」。名前での停止は利用者の明示の承認を得てからに限る）、候補が無い行を続けるときの `row add` とその前に確かめる依存（`dependents`。元の行の終わりで待ちが解ける作業）、誤って閉じたときの扱い。`dependents` が空でないときは順序を保てないので、閉じる前に先に進む作業を利用者に示し、入れ替わりを受け入れたときだけ閉じて足し直す（受け入れなければ閉じない）。手順が読むキー（`row_state`・`wrapper`・`loop.status`・`loop.row`・`recorded_id`）は結果スキーマと同じ名前と型で書く。承認を得たら `--approver`・`--approval-ref` を付けて `--recovery` を打ち直し、形が通ってから並びを打つ。`ndf lanes wait` の手順には、照合の警告を受けたときの扱いを足す。`next` を打つ前に、`warnings` と `metrics.missed` のうち `known` が偽の要素（初めて出たか理由が変わった警告）の理由を読み、行ごとに対応を決める。`held`（ループが動いていて閉じられない）は、ループの停止を待つか、利用者の承認を得て打ち切りの手順へ進むかを決める。`failed`（書き込みが断られた）は、`--recovery` を打って `close_commands` で閉じる。警告だけで返った場合も、この確認を済ませてから `next` を打つ。`known` が真の要素が残っている間は、照合できない状態が続いていることを利用者に伝える生成物は Task 6・Task 7・Task 8・Task 9 で作り直し済みである
- **満たす受け入れ条件:** 10
- **進め方:** テスト駆動にしない（手順書で、振る舞いを持たない）。`ndf check` が通ることで確かめる

## レビューの単位

分け方の理由: 1 つの課題だが、見込みの差分は合わせて約 3,800 行で上限の 1,000 行を超えるので、タスクの依存の向きで 7 つに分ける。どの単位も、それより前の単位がマージされていれば単独でテストが通り、終えた後も動く。

- 「行の開始」は根本原因の入口の直しと、後のすべての単位が使う共有の部品（行のスプリントの判定・計画の排他）を持つ
- 「行の検索と回答」は、同じ判定で通常の書き込みから誤った行を外す 2 つのタスクである。どちらも `sprint_row` の新しい約束を読むので束ねる
- 「中止の印と行の中止」は、事象の決まりと畳み込み（Task 5）を、それを最初に使う `row cancel` と束ねる。単独では使われない部品だけの単位を作らないためである
- 「触る場所の観測」は、終わりの取りこぼしの照合で `lane/__init__.py`・`plan/cli.py`・`lane/types.py`・`lane/fold.py` も書き換える。前後の単位と触るファイルが重なるので、並列にせず「行の付け直し」と「復旧の確かめ」の間に置く
- 引数の生成物は、引数を変える単位（「中止の印と行の中止」「行の付け直し」「触る場所の観測」「復旧の確かめ」）がそれぞれ作り直す。オーガナイザーの手順は、出力がそろう「復旧の確かめ」に含める

「行の開始」「行の検索と回答」「中止の印と行の中止」「行の付け直し」「復旧の確かめ」の 5 つは目安の 400 行を超える（`render` の警告）。どれも上限の 1,000 行の内にある。タスクごとに分ける案は採らない。分けると Task 3・Task 5・Task 10 が受け入れ条件を持たないか、単独では使われない部品だけの単位になり、レビューで振る舞いを確かめられないためである。「行の開始」が超えるのは、既存のテストの準備を正規の名前にそろえる分（Task 1 の「既存のテストの準備」）を含むためで、新しい確かめと同じ Pull Request でないと既存のテストが落ちる。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 行の開始 | Task 1 | 4685:1・4685:2・4685:5 | 650 | 1 | 無し | 1 |  |
| 行の検索と回答 | Task 2・3 | 4685:3・4685:4・4685:5・4685:6 | 560 | 2 | 行の開始（行の検索が行のスプリントの判定（own_sprints の名前の組み立て）と計画の排他の 1 回化を使い、lane/__init__.py と test_lane.py を両方が書き換える） | 2 |  |
| スプリントの終端と排他 | Task 4 | 4685:6 | 350 | 3 | 行の開始（guard_new_sprint が machines_by_name と sprint_name を使い、lock_sprint_plan が lock_plan の 1 回化を前提にする）、行の検索と回答（lane/__init__.py と test_lane.py を両方が書き換える。中止の口が呼ぶ end_row は検索を絞った後の約束で動く） | 3 |  |
| 中止の印と行の中止 | Task 5・6 | 4685:7・4685:9 | 650 | 4 | スプリントの終端と排他（row cancel の「行のスプリントが無い」の判定は、スプリントの作成が計画の排他に入った後でないと判定の後に候補が現れうる。lane/__init__.py と test_lane.py を両方が書き換える）、行の検索と回答（cancel_row が end_found で行を終え、plan/cli.py と test_plan.py を両方が書き換える） | 4 |  |
| 行の付け直し | Task 7 | 4685:8・4685:9 | 460 | 5 | 中止の印と行の中止（reattach_row が事象 row_reattached と RowChange の caller・by・_recovery_guard・_last_recovery を使い、lane/__init__.py・plan/cli.py・test_lane.py を両方が書き換える） | 5 |  |
| 触る場所の観測 | Task 8 | 4685:8 | 400 | 6 | 行の付け直し（照合が LaneRow.reattached を row_reattached の畳み込みで読み、lane/__init__.py・plan/cli.py・lane/types.py・lane/fold.py を両方が書き換える） | 6 |  |
| 復旧の確かめ | Task 9・10 | 4685:8・4685:10 | 750 | 7 | 触る場所の観測（plan/cli.py の _cmd_status と _dispatch、lane/__init__.py を両方が書き換える。recovery_commands が組み立てる row reattach は、その前の行の付け直しで入る） | 7 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 行の開始 | 行の開始: 無し | 無し |
| 2 | 行の検索と回答 | 行の検索と回答: 無し | 行の開始 → 行の検索と回答: 行の検索が行のスプリントの判定（own_sprints の名前の組み立て）と計画の排他の 1 回化を使い、lane/__init__.py と test_lane.py を両方が書き換える |
| 3 | スプリントの終端と排他 | スプリントの終端と排他: 無し | 行の開始 → スプリントの終端と排他: guard_new_sprint が machines_by_name と sprint_name を使い、lock_sprint_plan が lock_plan の 1 回化を前提にする<br>行の検索と回答 → スプリントの終端と排他: lane/__init__.py と test_lane.py を両方が書き換える。中止の口が呼ぶ end_row は検索を絞った後の約束で動く |
| 4 | 中止の印と行の中止 | 中止の印と行の中止: 無し | スプリントの終端と排他 → 中止の印と行の中止: row cancel の「行のスプリントが無い」の判定は、スプリントの作成が計画の排他に入った後でないと判定の後に候補が現れうる。lane/__init__.py と test_lane.py を両方が書き換える<br>行の検索と回答 → 中止の印と行の中止: cancel_row が end_found で行を終え、plan/cli.py と test_plan.py を両方が書き換える |
| 5 | 行の付け直し | 行の付け直し: 無し | 中止の印と行の中止 → 行の付け直し: reattach_row が事象 row_reattached と RowChange の caller・by・_recovery_guard・_last_recovery を使い、lane/__init__.py・plan/cli.py・test_lane.py を両方が書き換える |
| 6 | 触る場所の観測 | 触る場所の観測: 無し | 行の付け直し → 触る場所の観測: 照合が LaneRow.reattached を row_reattached の畳み込みで読み、lane/__init__.py・plan/cli.py・lane/types.py・lane/fold.py を両方が書き換える |
| 7 | 復旧の確かめ | 復旧の確かめ: 無し | 触る場所の観測 → 復旧の確かめ: plan/cli.py の _cmd_status と _dispatch、lane/__init__.py を両方が書き換える。recovery_commands が組み立てる row reattach は、その前の行の付け直しで入る |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るファイルはどれも 1,000 行以下（最大は `run.py` の 1,000 行、最も多くのタスクが触る `lane/__init__.py` は 720 行、`plan/cli.py` は 990 行）。同じファイルを触るタスクの割合は `lane/__init__.py` が 10 のうち 6、`plan/cli.py` が 10 のうち 5。覆うテストは `test_lane.py` 63 件・`test_plan.py` 61 件・`test_lane_launch.py` 43 件・`test_plan_answer.py` 17 件・`test_plan_run_recovery.py` 19 件・`test_plan_touches_retry.py` 7 件で厚い。`sprint_name` の `types` への移動は循環を避けるための移動で、Task 1 の中で行う |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `lane/__init__.py` の行を選んで書く関数の並び（`end_found`・`record_answer_at`・`cancel_row`・`reattach_row` の排他・行の読み直し・打ち直しの見分け）と、`plan/cli.py` の `row` のサブコマンドの組み立て | 7 つの単位のうち 5 つが `lane/__init__.py` を、4 つが `plan/cli.py` を触り、同じ形（排他を取り、行を読み、判定して `checked_write`）の処理が単位をまたいで増えるため |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `lane/__init__.py`・`plan/cli.py`・`plan/__init__.py` は並列開発計画のほかの変更も触る | 単位ごとに、実装の前にスプリントブランチへ `main` を取り込み直す（設計書の「壊れうる箇所と扱い」） |
| 単位を直列に流すので、前の単位の遅れが後ろへ伝わる | どの単位も前の単位と触るファイルが重なるので並列にはできない。単位ごとの差分を上限の内に保ち、レビューの往復を短くする |
| 旧版の見守りプロセスが付け直しを読めるか | Task 7 で 11.3.1 のタグの `fold.py` に同じ並びを畳ませ、結果を単位の PR の本文に書く |

## 完了の定義

- [ ] 受け入れ条件 1〜10 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress -q -n 4` と `bash scripts/check-lint.sh` が通る
- [ ] `ndf check` の生成物の検査が通る
- [ ] Task 7 の旧版の読み手の確かめを単位の PR の本文に書いた
