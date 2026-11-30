# #4982: 待機中のレーンを一時停止して後で再開する

受け入れ条件のハッシュ値: #4982=29ee947cc6f1

## 関連リンク

- 要求仕様: [issue-4982-requirements.md](./issue-4982-requirements.md)（まとめの課題 #4982 https://github.com/devbasex/ai-plugins/issues/4982 ）。受け入れ条件は `4982:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-4982-design.md](./issue-4982-design.md)。詳細設計書は [issue-4982-design-detail.md](./issue-4982-design-detail.md)。関数の仕様・処理の順・単体テストの観点は詳細設計書にある
- モード: `standard`（`ndf lanes status` の結果と、マシン全体の同時実行数の数え方を変えるため）

## 修正対象

詳細設計書の「地図」と「手順書と契約」から引き写す。パスは `plugins/ndf/` からの相対で書き、リポジトリの根のファイルには `（根）` を付ける。

| ファイル | 変える中身 |
| --- | --- |
| `contracts/workflow/progress.json` | 事象 `row_seat` |
| `docs/contracts/commands.md` | `ndf lanes status` の `seat`、`ndf lanes answered` の `--gate` |
| `src/ndf/progress/lane/types.py` | `Seat`・数え方の状態の定数・`LaneRow.seat`／`answered_gates`／`counted`／`stalled`／`regated`・`GateNow`・`SeatMove`・リクエストの種類の定数 |
| `src/ndf/progress/lane/fold.py` | `row_seat` と `row_answered` の `gate` の畳み込み |
| `src/ndf/progress/lane/rules.py` | `gate_request`・`seat_wait` |
| `src/ndf/progress/lane/__init__.py` | `move_seat`・`record_answer`・`_begin_locked` |
| `src/ndf/progress/lane/machine.py` | `lanes_of` |
| `src/ndf/progress/lane/liveness.py` | `gate_question`・`judge`・`judge_lanes`・`classify` |
| `src/ndf/progress/lane/launch.py` | `sprint_wait` の時間切れ |
| `contracts/limits/relay.lanes-ask-gate.json` | 新設（20 秒） |
| `src/ndf/progress/plan/run.py` | `snapshot_of`・`observe`・`_regates`・`_seat_items`・`_work_of`・`launch_lane`・`_reseat`・`_same_trial`・`_rebuilt`・`_confirm_seat`・`vacate_lane`・`settle_seat` |
| `src/ndf/progress/plan/run_decide.py` | `Vacate`・`Settle`・`Launch.seat`／`regate`／`stops`・`Snapshot` の 4 項目・`with_seats`・`with_regates`・`_seated`・`_launches`・`_recoveries`・`_candidates`・`_rank`・`_after_launch`・`_fail`・`_reportable` |
| `src/ndf/progress/plan/__init__.py` | `ask_request`・`_row_item`・`wait_released`・`machine_waits` |
| `src/ndf/progress/plan/wait.py` | `read_seen` |
| `src/ndf/progress/plan/cli.py` | `_read_gate`・`_cmd_question`・`_cmd_answered`（`--gate`） |
| `src/ndf/progress/run_view.py` | `_border_pick` |
| `src/ndf/progress/gate/release.py` | `_record_and_send` |
| `src/ndf/domains/relay/signals.py` | `write_question` |
| `skills/development-workflow/references/parallel.md`・`parallel-checks.md` | 詳細設計書の「手順書と契約」の表と手順のとおり |
| `docs/specifications/ndf-parallel-machine-plan-limit.md`・`ndf-parallel-plan-phases-and-idle-list.md`・`ndf-parallel-resume-lost-lanes.md`（根） | 設計書の「確定仕様の書き換え」の表のとおり |
| `tests/progress/` の `test_lane.py`・`test_lane_begin_locked.py`・`test_lane_machine.py`・`test_lane_liveness.py`・`test_plan.py`・`test_plan_run.py`・`test_plan_run_recovery.py`・`test_run_hold.py`・`test_plan_wait.py`・`test_plan_run_seat.py`（新設） | 詳細設計書の「単体テストの観点」 |
| `tests/domains/relay/test_relay_wrapper_question.py`・`tests/progress/test_manual_gate.py` | 質問の区分とリリース承認のリクエストの `gate`。詳細設計書のテストの一覧に無いが、`write_question` と `_record_and_send` を今覆うテストがここにあるので足す |

用語集の 4 語（同時実行数の 1 つ分・数え方の状態・待機中のレーンの一時停止・一時停止中のレーンの再開）は設計 PR で足したので、実装では変えない。

見込みの行数は追加と削除の和で、工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

### Task 1: 今の数え方と続きの操作の起動を固定する退行テスト
- **対象ファイル:** `tests/progress/test_lane_machine.py`・`tests/progress/test_plan_run.py`
- **変更内容:** 実行中のスプリントか開発ループを持つレーンがマシン全体の数に入ること、待機中のスプリントの続きの操作（待ちが解けた後の起動・回答の後の next）が上限を読まずに置き換えで起動することを検証する
- **満たす受け入れ条件:** 無し（以後のタスクで、稼働中のスプリントの振る舞いが変わらないことを確かめるためのもの）
- **進め方:** 今の振る舞いで通るテストを書いてコミットする

### Task 2: 同時実行数に数えるかの状態と規則
- **対象ファイル:** `contracts/workflow/progress.json`・`src/ndf/progress/lane/types.py`・`src/ndf/progress/lane/fold.py`・`src/ndf/progress/lane/machine.py`・`tests/progress/test_lane.py`・`tests/progress/test_lane_machine.py`
- **変更内容:** `Seat`・状態の定数・`SEAT_MOVES`・事象 `row_seat` と畳み込み・`LaneRow.counted`・`LaneRow.regated`・`LaneRow.stalled`（稼働中のスプリントだけ、回答と最後の `row_seat` の遅い方から数える）。`lanes_of` が `counted` で数える（決定 1）
- **満たす受け入れ条件:** 4982:8
- **進め方:** 失敗するテスト（一時停止中だけを数えない・一時停止の処理中と再開の処理中はラッパーが一覧に無くても数える・`row_seat` の無いスプリントは稼働中）→ 通す最小実装 → 整理

### Task 3: 一時停止する理由を決め、照合して遷移を書き、一時停止の処理中・一時停止中のスプリントは実装に入らない
- **対象ファイル:** `src/ndf/progress/lane/types.py`・`src/ndf/progress/lane/rules.py`・`src/ndf/progress/lane/__init__.py`・`src/ndf/progress/plan/__init__.py`・`src/ndf/progress/run_view.py`・`tests/progress/test_lane.py`・`tests/progress/test_lane_begin_locked.py`・`tests/progress/test_run_hold.py`
- **変更内容:** `GateNow`・`SeatMove`・`gate_request`・`seat_wait`・`move_seat`・`_begin_locked`・`_border_pick`。`QUESTION_KIND`・`RELEASE_KIND` は `lane/types.py` へ移し、`plan/__init__.py` は同じ名前で公開し続ける（決定 2・5）
- **満たす受け入れ条件:** 4982:4（一時停止する理由の側）
- **進め方:** 失敗するテスト（前の質問の回答だけがあり次の質問を待つスプリントは `gate:<次の質問>`・表に無い遷移と番号の違う操作は書かない・一時停止の処理中と一時停止中は `row_entered` を書かない）→ 通す最小実装 → 整理

### Task 4: 数え方の状態で生死と再開の指示を分類し、状態を表示する
- **対象ファイル:** `src/ndf/progress/lane/liveness.py`・`src/ndf/progress/plan/run.py`・`src/ndf/progress/plan/__init__.py`・`docs/contracts/commands.md`・`tests/progress/test_lane_liveness.py`・`tests/progress/test_plan.py`
- **変更内容:** `gate_question`・`judge`・`judge_lanes`・`classify`（`Materials.vacated`）・`_work_of`・`_row_item` の `seat`・`wait_released`（`run._released` を移す）・`machine_waits`
- **満たす受け入れ条件:** 無し（4982:1 の「停滞の通知を出さない」はこの分類の上で Task 8 が満たす）
- **進め方:** 失敗するテスト（状態ごとの生死の種類・一時停止中のスプリントの再開の指示は、中止でも next 待ちでもなければ `done`・`ndf lanes status` の `seat`・上限が埋まると回答が記録された一時停止中のスプリントは `RESUMING` で `machine_wait` が載る・`regated` のスプリントはラッパーが無ければ `ended`）→ 通す最小実装 → 整理

### Task 5: 承認の回答とリクエストに質問の id を載せる
- **対象ファイル:** `src/ndf/domains/relay/signals.py`・`src/ndf/progress/plan/cli.py`・`src/ndf/progress/plan/__init__.py`・`src/ndf/progress/lane/__init__.py`・`src/ndf/progress/gate/release.py`・`src/ndf/progress/lane/launch.py`・`contracts/limits/relay.lanes-ask-gate.json`・`docs/contracts/commands.md`・`tests/domains/relay/test_relay_wrapper_question.py`・`tests/progress/test_plan.py`・`tests/progress/test_manual_gate.py`
- **変更内容:** `write_question` の `source`・`_read_gate`・`ndf lanes question` と `ask_request` の `gate`・`ndf lanes answered --gate` と `record_answer`・`_record_and_send` の `gate`（決定 5）。`_read_gate` の `ndf progress wait` には時間切れ `relay.lanes-ask-gate`（20 秒）を付ける。所要を測って PR に書く
- **満たす受け入れ条件:** 4982:9・4982:4
- **進め方:** 失敗するテスト（承認ゲートの質問だけがリクエストに `gate` を持つ・`--gate` が事象に載り、省けば今と同じ・外のオーガナイザーのファイルの項目は変わらない・時間切れでも `gate` なしのリクエストが開く）→ 通す最小実装 → 整理

### Task 6: 一時停止中のスプリントを、上限の判定を通して再開する
- **対象ファイル:** `src/ndf/progress/plan/run.py`・`src/ndf/progress/plan/run_decide.py`・`tests/progress/test_plan_run_seat.py`
- **変更内容:** `Launch.seat`・`Snapshot` の `seats`・`vacates`・`settles` と `with_seats`・`_seated`・`launch_lane` の分岐・`_reseat`・`_confirm_seat`・`_same_trial`・`_rebuilt`・`_rank`（一時停止中のスプリントの操作を新しいスプリントか開発ループの開始より先に実行する）・`stale` を失敗に数えない・`RunState.reseats` と、区切りで止めた計画でも一時停止中のスプリントの再開の `launch_failed` を知らせる `_reportable`（決定 3・4・10）。一時停止する操作はまだ無いので、一時停止中のスプリントはテストが記録して作る
- **満たす受け入れ条件:** 4982:2・4982:3（再開の側）・4982:5・4982:6
- **進め方:** 失敗するテスト（上限 1 で待ち、空いたら 1 回だけ起動・T4 の後と T5 の後で止めて再実行しても起動は合わせて 1 回・リクエストを閉じた後の起動の失敗は一時停止中へ戻る・区切りで止めた計画でも再開の失敗が上限に達すると `launch_failed` を 1 回・`next` の前に conductor が落ちる）→ 通す最小実装 → 整理

### Task 7: 起動の中断で残った再開の処理中のスプリントを、確かめの操作で決める
- **対象ファイル:** `src/ndf/progress/plan/run.py`・`src/ndf/progress/plan/run_decide.py`・`tests/progress/test_plan_run_seat.py`・`tests/progress/test_plan_run_recovery.py`
- **変更内容:** `Settle`・`settle_seat`・`_seat_items` の `settles`・`_candidates` の順 1。途中の耐久ワークフローを回復しても操作の順が変わらないことを確かめる（`durable.FORMAT` は上げない）
- **満たす受け入れ条件:** 4982:3
- **進め方:** 失敗するテスト（一覧で動いていれば稼働中、いなければ一時停止中・起動した conductor が先へ進んでいれば、いなくても稼働中（`consumed`）にして `ended` を知らせる・読めなければ書かない・`seats` の無いスナップショットは今と同じ操作の列）→ 通す最小実装 → 整理

### Task 8: 待機中のスプリントのラッパーを止めて同時実行数から外す
- **対象ファイル:** `src/ndf/progress/plan/run.py`・`src/ndf/progress/plan/run_decide.py`・`src/ndf/progress/plan/wait.py`・`tests/progress/test_plan_run_seat.py`・`tests/progress/test_plan_run.py`・`tests/progress/test_plan_wait.py`
- **変更内容:** `Vacate`・`vacate_lane`・`_seat_items` の `vacates`・`snapshot_of` の `ndf progress wait` の結果の受け渡し・`_after_launch`／`_fail` の `Vacate` の扱い・区切りで止めた計画と中止した計画で止められないラッパーを人へ知らせる扱い（`_reportable`・`read_seen`。決定 6）・出し直しの起動（`_regates`・`with_regates`・`Launch.regate`・`_continued` の `regate:`・`regated` で `ended` のスプリントの回数の上限つきの再実行と、その間の通知の抑制）（決定 2・6・11）。観測の結果に質問の id が載ることを、承認ゲートで一時停止するテストで確かめる（設計書の「未確認のまま残ること」）
- **満たす受け入れ条件:** 4982:10・4982:1・4982:2・4982:3
- **進め方:** 失敗するテスト（T1 の後・ラッパーを止めた後で中断して再実行する・`registered: true, running: false` は動いていない・ラッパーを止める失敗が回数の上限に達すると `halt_failed` を 1 回（区切りで止めた計画でも出る）・中止した計画では `ndf lanes wait` が終わらず、猶予を過ぎたら `new_stalls` に載せる・上限 1 で A を一時停止して B が再開 C は待つ・承認の質問が回答の無いまま差し戻されると 1 回だけ再開し、回答があれば起動しない・再開した conductor のラッパーが無くなると上限の回数まで再実行し、回数の上限に達したら `ended` を知らせる・設計書の「落ちた場所ごとの続き方」の 10 行がそろう）→ 通す最小実装 → 整理

### Task 9: 手順書と確定仕様を数え方の状態に合わせる
- **対象ファイル:** `skills/development-workflow/references/parallel.md`・`skills/development-workflow/references/parallel-checks.md`・`docs/specifications/ndf-parallel-machine-plan-limit.md`（根）・`docs/specifications/ndf-parallel-plan-phases-and-idle-list.md`（根）・`docs/specifications/ndf-parallel-resume-lost-lanes.md`（根）
- **変更内容:** 詳細設計書の「手順書と契約」の表と手順、設計書の「確定仕様の書き換え」の表のとおり。起動の途中の確かめ（#4103 https://github.com/devbasex/ai-plugins/issues/4103 ）は書かない
- **満たす受け入れ条件:** 4982:7
- **進め方:** テスト駆動を適用しない（文書で、`.md` の文言を照合するテストは書かない方針のため）。`machine.py`・`liveness.py`・`plan/run.py` と読み合わせる

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 数え方の状態 | Task 1・2 | 4982:8 | 380 | 1 | 無し | 1 |  |
| 一時停止する理由と状態遷移 | Task 3 | 4982:4 | 400 | 2 | 数え方の状態（seat_wait・move_seat が LaneRow.seat と SEAT_MOVES を読む） | 2 |  |
| 生死と指示の分類 | Task 4 | 無し | 250 | 3 | 一時停止する理由と状態遷移（同じ plan/__init__.py を触り、この単位が lane/types.py へ移した定数を前提に変更する） | 3 |  |
| 質問の id の記録 | Task 5 | 4982:4・4982:9 | 300 | 4 | 生死と指示の分類（_read_gate が gate_question を呼び、同じ plan/__init__.py・commands.md を触る） | 4 |  |
| 一時停止中のレーンの再開 | Task 6 | 4982:2・4982:3・4982:5・4982:6 | 500 | 4 | 生死と指示の分類（起動の操作が move_seat と再開の処理中の生死の判定を使い、同じ run.py を触る） | 5 |  |
| 再開の結果の確認 | Task 7 | 4982:3 | 250 | 5 | 一時停止中のレーンの再開（確かめの操作が再開の _confirm_seat とスナップショットの並びを使う） | 6 |  |
| 待機中のレーンの一時停止 | Task 8 | 4982:1・4982:2・4982:3・4982:10 | 500 | 6 | 再開の結果の確認（ラッパーを止めて一時停止したスプリントを再開する経路と確かめの操作が先に無いと、一時停止の処理中・一時停止中のスプリントが残る）、質問の id の記録（承認ゲートで一時停止する条件が、リクエストと回答の質問の id を読む） | 7 |  |
| 手順書と確定仕様 | Task 9 | 4982:7 | 200 | 7 | 待機中のレーンの一時停止（文書が実装した状態・数え方・生死の判定を書く） | 8 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 数え方の状態 | 数え方の状態: 無し | 無し |
| 2 | 一時停止する理由と状態遷移 | 一時停止する理由と状態遷移: 無し | 数え方の状態 → 一時停止する理由と状態遷移: seat_wait・move_seat が LaneRow.seat と SEAT_MOVES を読む |
| 3 | 生死と指示の分類 | 生死と指示の分類: 無し | 一時停止する理由と状態遷移 → 生死と指示の分類: 同じ plan/__init__.py を触り、この単位が lane/types.py へ移した定数を前提に変更する |
| 4 | 質問の id の記録、一時停止中のレーンの再開 | 質問の id の記録: 一時停止中のレーンの再開、再開の結果の確認<br>一時停止中のレーンの再開: 質問の id の記録 | 生死と指示の分類 → 質問の id の記録: _read_gate が gate_question を呼び、同じ plan/__init__.py・commands.md を触る<br>生死と指示の分類 → 一時停止中のレーンの再開: 起動の操作が move_seat と再開の処理中の生死の判定を使い、同じ run.py を触る |
| 5 | 再開の結果の確認 | 再開の結果の確認: 質問の id の記録 | 一時停止中のレーンの再開 → 再開の結果の確認: 確かめの操作が再開の _confirm_seat とスナップショットの並びを使う |
| 6 | 待機中のレーンの一時停止 | 待機中のレーンの一時停止: 無し | 再開の結果の確認 → 待機中のレーンの一時停止: ラッパーを止めて一時停止したスプリントを再開する経路と確かめの操作が先に無いと、一時停止の処理中・一時停止中のスプリントが残る<br>質問の id の記録 → 待機中のレーンの一時停止: 承認ゲートで一時停止する条件が、リクエストと回答の質問の id を読む |
| 7 | 手順書と確定仕様 | 手順書と確定仕様: 無し | 待機中のレーンの一時停止 → 手順書と確定仕様: 文書が実装した状態・数え方・生死の判定を書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るファイルは `plan/run_decide.py` 954 行・`plan/__init__.py` 939 行・`plan/run.py` 777 行・`plan/cli.py` 725 行。9 タスクのうち同じファイルを触る割合が最も高いのは `plan/run.py` の 4 タスク（44%）。覆うテストは `test_plan.py` 60・`test_plan_run.py` 58・`test_lane.py` 54・`test_lane_liveness.py` 32・`test_lane_machine.py` 31 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `plan/run.py` の `vacate_lane`・`settle_seat`・`_confirm_seat`・`_reseat` の、スプリントを読み直して番号を照合し一覧を読んでから書く処理 | 再開・確かめ・一時停止の 3 つの単位が同じ形の処理を別々に足すため |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| #4091 は、中継を別のプラグインへ分ける設計（#4171 https://github.com/devbasex/ai-plugins/issues/4171 ）まで進めないという利用者の決定（2026-11-22）がある | 設計承認ゲートで保留を解くかを確かめる（設計書の「実装の前に承認で確かめること」）。解かなければ、どの単位も流さない |
| 手動の `ndf relay restart` が数えるレーンの名前を読む変更（#4044 https://github.com/devbasex/ai-plugins/issues/4044 ）は 2026-11-30 時点で開いている。先に入れると、ラッパーの落ちた稼働中のレーンを手動の再起動が数えないまま待機中のスプリントの一時停止が有効になる | #4044 が入るまで、この課題の実装を main へマージしない。別の課題の単位なので、単位のファイルの依存には書けない |
| 起動の途中で一覧に出る前のラッパーを数えず、上限を超えうる（決定 8） | 設計承認ゲートで受け入れるかを確かめる。塞ぐのは #4103 |
| `ndf lanes question` が打つ `ndf progress wait` が時間切れ（20 秒）を超えると、その質問ではスプリントが一時停止せず数え続ける | リクエストは `gate` なしで開く。Task 5 で所要を測り、超えることが多ければ設計の判断へ戻す |

## 完了の定義

- [ ] 受け入れ条件 4982:1〜10 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] `standard` の検証の段階（`quality-gates`）を通している
