# 並列開発計画: 書き足すだけのファイルの重なりでは、レーンを 1 列に並べずに同時に動かす実装計画（#5298）

受け入れ条件のハッシュ値: #5298=f95cfebdfee4

## 関連リンク

- 要求仕様: [issue-5298-requirements.md](./issue-5298-requirements.md)
- 設計書: [issue-5298-design.md](./issue-5298-design.md)、詳細設計書: [issue-5298-design-detail.md](./issue-5298-design-detail.md)
- 同じスプリントの課題: [issue-5299-plan.md](./issue-5299-plan.md)（同じファイルを先に触る）
- モード: `standard`（リポジトリの設定に一覧のキーを足し、同じスプリントに課題が 2 つある）

## 修正対象

`plugins/ndf/src/ndf/progress/` の下で変えるファイルと、ファイルごとの新設・変更する関数は、詳細設計書の「モジュールマップ」（[issue-5298-design-detail.md](./issue-5298-design-detail.md#モジュールマップ)）を正とし、ここには写さない。変更先は、#5299 の Task 1 が引数の定義を `plan/cli_parser.py` へ移した後の構成を基準にしている。ここに挙げるのは、モジュールマップに無いものだけである。プレリファクタリングで新設する 4 つのファイルは Task 1・Task 2 だけの都合なので、詳細設計書には載せない。足す理由は Task 1・Task 2 に書く。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/progress/lane/waits.py`（新設） | `lane/rules.py` から、待ちの判定の群（`lane_state`・`phase_of`・`occupants`・`registered_phases`・`spec_overlaps`・`implementation_wait`・`_has_released_end`・`_notice_waits`・`touches_wait`・`phase_wait`・`held_waits`）、フェーズの待ちの規則の型 `PhaseWait` と表 `EXCLUSION_WAITS`、待ちの判定を呼ぶレーンの起動の判定（`next_row`・`_after_depth`・`_source_pending`・`wakeable_lanes`）と観測の急ぎの判定（`observation_urgent`）を移す。振る舞いは変えない |
| `plugins/ndf/src/ndf/progress/plan/run_merged.py`（新設） | `plan/run.py` のマージの記録の読み方（`last_moved`・`merge_recorded`・`merge_counted`・`merged_rows`）を移す。振る舞いは変えない |
| `plugins/ndf/src/ndf/progress/plan/deliver_decide.py`（新設） | `plan/run_decide.py` の届ける判断（`_reportable`・`_deliveries`・`_counted`・`_delivery_failure`・`_tick_deliveries`・`_after_deliver`）を移す。振る舞いは変えない |
| `plugins/ndf/src/ndf/progress/plan/touches_peers.py`（新設） | `plan/touches.py` の相手の行の読み方（`_peer_sources`・`_named_side`・`_Peers`・`_read_peers`・`_dirty`・`_all_rows`・`_final_tried`・`_owed`）を移す。振る舞いは変えない |
| `plugins/ndf/contracts/workflow/progress.json` | 新しい種類の事象 |
| `plugins/ndf/contracts/schemas/ndf-settings/project.schema.json`、`plugins/ndf/skills/development-workflow/schemas/project.schema.json`、`plugins/ndf/contracts/schemas/project-workflow.schema.json`、`plugins/ndf/docs/contracts/ndf-settings.md` | 設定のキー `workflow.merge_files` とその説明 |
| `.ndf/project.json` | このリポジトリの一覧の 6 件 |
| `plugins/ndf/tests/progress/test_lane_scope.py`、`plugins/ndf/tests/progress/test_lane_order.py`、`plugins/ndf/tests/progress/test_plan_run_order.py`、`plugins/ndf/tests/progress/test_plan.py` | 設計書の「テスト設計」の行ごとのテスト |
| `plugins/ndf/tests/progress/test_run_hold.py` | Task 1 で、表 `EXCLUSION_WAITS` を差し替える参照を `rules.EXCLUSION_WAITS` から `waits.EXCLUSION_WAITS` へ向け直す |

生成物（`ndf check --write-spec` で作り直す。行数に数えない）: `plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/contracts/schemas/io/lanes.args.schema.json`

## タスク分解

分け方と順番の理由: 機能追加なので、各タスクは「一覧が空なら今と同じ」（受け入れ条件 8）を既存のテストで縛ったまま積む。上限の 1,000 行に近い 4 つのモジュールへ積む前に、振る舞いを変えずに分ける（Task 1・Task 2）。機能の順は、詳細設計書の依存の向き（`lane/merge_files` ← `lane/types` ← `lane/fold`・`lane/rules` ← `lane/lift` ← `plan/run_order` ← `plan/run`）に合わせる。一覧を計画の記録へ載せる（Task 3）までは、どの判定も一覧を読めないので最初に置く。計画の検査（Task 4）と知らせ・既定の順序（Task 5）は、同じ判定 `merge_solvable` を使う側で、検査が先である。足した `after` を外す（Task 7）には、何を足したかの記録（Task 6）が要る。#5299 の共通の本体 `change_lanes` に同期と記録の解除を差し込むので、Task 3 と Task 6 は #5299 の後に置く。

### Task 1: 待ちの判定を `lane/rules.py` から `lane/waits.py` へ移す（プレリファクタリング）

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/rules.py`、`plugins/ndf/src/ndf/progress/lane/waits.py`（新設）、`plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/tests/progress/test_run_hold.py`
- **変更内容:** 「修正対象」の表の `lane/waits.py` の行の群を移し、`lane/__init__.py` の再公開を移した先から読む。移した後の依存は `waits` → `rules` の一方向にし、`rules.py` は `waits` を読まない。
  - 移す範囲は、待ちの判定を呼ぶ関数まで広げる。待ちの判定だけを移すと、`rules.py` に残る次の 3 か所が `waits` を呼び、`waits` の `lane_state` は `rules.next_row` を呼ぶので、2 つのモジュールが互いを読む循環になる。`ndf lanes` を起動した時点で読み込みに失敗する
    - `next_row` が `implementation_wait` を呼ぶ
    - `wakeable_lanes` が `next_row` を呼ぶ（`_after_depth`・`_source_pending` は `wakeable_lanes` だけが使う）
    - `observation_urgent` が `touches_wait` を呼ぶ
  - 型 `PhaseWait` と表 `EXCLUSION_WAITS` も同じ理由で移す。表のラムダは `implementation_wait`・`spec_overlaps` を呼び、`phase_wait` はその表を引く。`rules.py` には表を残さず、再公開もしない（同じ表を 2 つの名前で持たない）
  - `rules.py` に残すのは、計画の検査・重なりの判定と、`waits` が読む土台の関数（`after_met`・`touch_hit`・`seq_of`・`final_seq`・`_rows_of`・`_target`・`_rows_matching`・`_same_repo`・`_uses_design_touches`・`_observed_to_the_end`）である。`_observed_to_the_end` は、`rules.py` に残る `plan_complete` と、移す `observation_urgent` の両方が使うので `rules.py` に置く
  - 移す前に `grep` で、`rules.py` に残る関数の中に移す名前の呼び出しが 0 件であることを確かめる。移した後に `python -c "import ndf.progress.lane"` が通ることで、循環が無いことを確かめる
  - テスト `test_run_hold.py` の `release_occupied` は `monkeypatch.setitem(rules.EXCLUSION_WAITS, ...)` で表を差し替えているので、参照を `waits.EXCLUSION_WAITS`（`from ndf.progress.lane import waits`）へ向け直す
  - 呼び出し元（`plan/touches.py`・`plan/run.py`・`plan/status_view.py`）は `lane.<名前>` で読むので変えない
  - 設計書の表に無いファイルを足すのは、上限の 1,000 行を超えるためである。`rules.py` は 905 行あり、Task 4・Task 5 の判定の追加（約 100 行）と #5299 の `ordered_since` の変更が加わる。移すのは約 200 行（待ちの判定の群が約 120 行、起動の判定と観測の急ぎの判定が約 80 行）
- **満たす受け入れ条件:** 無し（振る舞いを変えない）
- **進め方:** 既存のテストを通したまま移す。テストは足さず、`test_run_hold.py` の参照の向け直しだけを行う

### Task 2: 耐久ワークフローの 3 つのモジュールから、まとまった群を移す（プレリファクタリング）

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/run.py`、`plugins/ndf/src/ndf/progress/plan/run_merged.py`（新設）、`plugins/ndf/src/ndf/progress/plan/run_decide.py`、`plugins/ndf/src/ndf/progress/plan/deliver_decide.py`（新設）、`plugins/ndf/src/ndf/progress/plan/touches.py`、`plugins/ndf/src/ndf/progress/plan/touches_peers.py`（新設）と、移した名前の呼び出し元（`plugins/ndf/src/ndf/progress/plan/run_snapshot.py`、`plugins/ndf/src/ndf/progress/gate/lane_notice.py`、`plugins/ndf/tests/progress/test_plan_run_release.py`、`plugins/ndf/tests/progress/test_plan_tick_deliveries.py`、`plugins/ndf/tests/progress/test_plan_run_recovery.py`）
- **変更内容:** 「修正対象」の表の `run_merged.py`・`deliver_decide.py`・`touches_peers.py` の行の群を移し、呼び出し元の参照を移した先へ向け直す。`deliver_decide.py` は名前の末尾を `_decide` にし、判断のモジュールの禁止の import の検査に載せる。設計書の表に無いファイルを足すのは、上限の 1,000 行を超えるためである。`run.py`（996 行）・`run_decide.py`（972 行）・`touches.py`（964 行）に、Task 5・Task 7 の追加が加わる
- **満たす受け入れ条件:** 無し（振る舞いを変えない）
- **進め方:** 既存のテストを通したまま移す。テストは参照の向け直しだけで、足さない

### Task 3: 一覧を設定に書き、計画の記録へ同期する

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/merge_files.py`（新設）、`plugins/ndf/src/ndf/progress/plan/merge_sync.py`（新設）、`plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/lane/fold.py`、`plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/plan/cli_parser.py`、`plugins/ndf/src/ndf/progress/plan/status_view.py`、`plugins/ndf/contracts/workflow/progress.json`、設定のスキーマ 3 つと `plugins/ndf/docs/contracts/ndf-settings.md`、`.ndf/project.json`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** 詳細設計書の「一覧の型と同期」のとおり。`MergeFiles`・`build_merge_files`・`read_merge_files`・`sync_merge_files`、`PlanView` の一覧の欄と `MERGE_FILES_SET`、`_fold_merge_files`、`change_lanes`・`create_plan`・`start_plan`・`add_lane` のロックの直後の同期、`_read_merge_files`・`_warn_merge_files`、`_plan_metrics` の診断、`parser()` の `help=`。`.ndf/project.json` へ一覧の 6 件を書く（利用者の設定の書き換えで、本番配布の承認ゲートで人が見る。設計書の「このリポジトリだけの事情」）。生成物を作り直す
- **満たす受け入れ条件:** 5298:1、5298:9、5298:10
- **進め方:** 設定の検査・同期の失敗（不正なパターン・`null`・読めない JSON）・同期と検査の順序・読む設定ファイル（主の作業ディレクトリ）・このリポジトリの一覧の失敗するテスト → 実装 → 整理

### Task 4: 計画の検査 I13 が、一覧のファイルだけの重なりを数えない

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/rules.py`、`plugins/ndf/tests/progress/test_lane_scope.py`
- **変更内容:** 詳細設計書の「マージで解ける重なりの判定と計画の検査 I13」のとおり。`overlap_path`・`merge_solvable`・`pair_solvable` を新設し、`_touch_pairs`・`_touch_hits`・`_id_pair_errors` を変える
- **満たす受け入れ条件:** 5298:2、5298:3、5298:8、5298:9
- **進め方:** 一覧が空の計画で I13 の結果が変わらないことを既存のテストで縛る → 判定の表の各行・否定のパターン・リポジトリの条件・I13（変更後）の失敗するテスト → 実装 → 整理

### Task 5: 重なりの知らせと既定の順序が、一覧のファイルだけの重なりで `after` を足さずに閉じる

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/rules.py`、`plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/lane/fold.py`、`plugins/ndf/src/ndf/progress/plan/touches_decide.py`、`plugins/ndf/src/ndf/progress/plan/touches.py`、`plugins/ndf/src/ndf/progress/plan/run_order.py`、`plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/tests/progress/test_lane_order.py`、`plugins/ndf/tests/progress/test_plan_run_order.py`
- **変更内容:** 詳細設計書の「重なりの知らせと既定の順序」のとおり。`design_listed` を新設し、`_hits`・`overlap_pairs`・`default_order`・`_overlap_notice`・`overlap_notices`・`_kept_pairs`・`write_order` を変える。一覧が変わったときの見直し（`_one_round` の 1 周 1 回の読み込み・`_compare_body`・`compare_overlaps`・`_compared_pairs`・`Request.closed_rule`・`_fold_closed`・`close_request`）もここで入れる
- **満たす受け入れ条件:** 5298:4、5298:5、5298:8
- **進め方:** 一覧が空の計画で既定の順序の結果が変わらないことを既存のテストで縛る → 4・5・同じ表示値の重なり・判定の材料が無い表示値・組が変わった表示値・知らせの作り直しの比較・一覧が変わったときの見直しの失敗するテスト → 実装 → 整理

### Task 6: 既定の順序で足した `after` を組として記録し、オーガナイザーが書いた `after` を区別する

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/lane/fold.py`、`plugins/ndf/src/ndf/progress/plan/run_order.py`、`plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/tests/progress/test_plan_run_order.py`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** 詳細設計書の「足した `after` の記録」のうち、`lane_changed` から足した組（`DefaultAfter`）を復元する部分まで。`LaneSpec` の記録の欄と `DefaultAfter`、`_changed_spec`、`write_order` が足した組を記録する条件、`change_lanes` で `after` を書いたときの記録の解除。同じ節の `_fold_order_record`・`Checked`・判定の入力の印は、畳み込むイベント（`default_order_kept`・`default_order_checked`）と同じ単位に置くため Task 7 で入れる
- **満たす受け入れ条件:** 5298:7
- **進め方:** 足した組を記録する条件・7（`set` で `after` を書いたレーン、`touches` だけを書いたレーン）・I38（組の記録）の失敗するテスト → 実装 → 整理

### Task 7: 元の重なりが無くなった `after` を、耐久ワークフローの手 `Lift` が外す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/lift.py`（新設）、`plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/lane/fold.py`、`plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/src/ndf/progress/plan/run_order.py`、`plugins/ndf/src/ndf/progress/plan/run.py`、`plugins/ndf/src/ndf/progress/plan/run_acts.py`、`plugins/ndf/src/ndf/progress/plan/run_decide.py`、`plugins/ndf/src/ndf/progress/plan/run_snapshot.py`、`plugins/ndf/src/ndf/progress/plan/status_view.py`、`plugins/ndf/contracts/workflow/progress.json`、`plugins/ndf/tests/progress/test_plan_run_order.py`
- **変更内容:** 詳細設計書の「外す手 `Lift`」のとおり。`lift_candidates`・`lift_decide`、`Checked`・`PLAN_INPUT_KINDS`・`LANE_INPUT_KINDS`、`_fold_order_record`（`default_order_kept`・`default_order_checked` の畳み込み）、`_note_input`・`input_seq`、`read_view` の判定の入力の印、`write_lift`、`lift_order`、`Lift`、`_lifts`・`_after_lift`、`Snapshot.lifts`、`_lane_items` の外さなかった理由
- **満たす受け入れ条件:** 5298:6
- **進め方:** 6（外す・外す判断の条件・外す判断の書き込み）・E6 の失敗時・外す判断の検査の回数・候補の順序・別の参照が支える辺・外さなかった理由の畳み込み（`_fold_order_record`）・参照先がすべて終わった後の写しの `lifts` の失敗するテスト → 実装 → 整理

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 判定の分割 | Task 1 | 無し | 420 | 1 | 無し | 1 |  |
| 耐久ワークフローの分割 | Task 2 | 無し | 540 | 1 | 無し | 2 |  |
| 一覧の同期 | Task 3 | 5298:1・5298:9・5298:10 | 450 | 3 | 複数のレーンの一括変更（#5299。#5299 が作る change_lanes のロックの直後に同期を入れ、#5299 が書き換えた cli_parser.py の parser() と test_plan.py を書き換える） | 5 |  |
| 計画の検査 | Task 4 | 5298:2・5298:3・5298:8・5298:9 | 220 | 4 | 一覧の同期（I13 の判定が、計画の記録へ同期した一覧（PlanView の欄）を読む）、判定の分割（rules.py へ判定を足すと、待ちの判定を移す前は構造の検査の上限 1,000 行を超える） | 6 |  |
| 知らせと既定の順序 | Task 5 | 5298:4・5298:5・5298:8 | 420 | 5 | 計画の検査（計画の検査で作る判定 merge_solvable・pair_solvable を、知らせと既定の順序が使う）、耐久ワークフローの分割（touches.py へ比べ直しを足すと、相手の行の読み方を移す前は構造の検査の上限 1,000 行を超える） | 7 |  |
| 足した after の記録 | Task 6 | 5298:7 | 250 | 6 | 知らせと既定の順序（run_order.py の write_order と test_plan_run_order.py を両方が書き換え、組を記録する条件が知らせの判定の後に決まる） | 8 |  |
| 待ちを外す手 | Task 7 | 5298:6 | 500 | 7 | 足した after の記録（外す候補を、既定の順序で足した after の組の記録から集める）、耐久ワークフローの分割（run.py・run_decide.py へ手 Lift を足すと、まとまった群を移す前は構造の検査の上限 1,000 行を超える） | 9 |  |

分け方の理由: 準備の 2 つ（Task 1・Task 2）は振る舞いを変えない移動で、機能の変更と同じ単位にするとレビューで移動と変更を見分けにくい。触るファイルが重ならないので、2 つの単位に分けて #5299 の単位と並列に流す。機能の 5 つは、受け入れ条件のまとまりと依存の向きで 1 タスクを 1 単位にした。見込みが 1,000 行を超える課題なので 1 つの単位にはできず、どの単位も単独でテストが通る。生成物の 2 ファイルは行数に数えない。

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 判定の分割、耐久ワークフローの分割 | 判定の分割: 耐久ワークフローの分割、一覧の同期、引数の定義の分割（#5299）、複数のレーンの一括変更（#5299）<br>耐久ワークフローの分割: 判定の分割、一覧の同期、計画の検査、引数の定義の分割（#5299）、複数のレーンの一括変更（#5299） | 無し |
| 3 | 一覧の同期 | 一覧の同期: 判定の分割、耐久ワークフローの分割 | 複数のレーンの一括変更（#5299） → 一覧の同期: #5299 が作る change_lanes のロックの直後に同期を入れ、#5299 が書き換えた cli_parser.py の parser() と test_plan.py を書き換える |
| 4 | 計画の検査 | 計画の検査: 耐久ワークフローの分割 | 一覧の同期 → 計画の検査: I13 の判定が、計画の記録へ同期した一覧（PlanView の欄）を読む<br>判定の分割 → 計画の検査: rules.py へ判定を足すと、待ちの判定を移す前は構造の検査の上限 1,000 行を超える |
| 5 | 知らせと既定の順序 | 知らせと既定の順序: 無し | 計画の検査 → 知らせと既定の順序: 計画の検査で作る判定 merge_solvable・pair_solvable を、知らせと既定の順序が使う<br>耐久ワークフローの分割 → 知らせと既定の順序: touches.py へ比べ直しを足すと、相手の行の読み方を移す前は構造の検査の上限 1,000 行を超える |
| 6 | 足した after の記録 | 足した after の記録: 無し | 知らせと既定の順序 → 足した after の記録: run_order.py の write_order と test_plan_run_order.py を両方が書き換え、組を記録する条件が知らせの判定の後に決まる |
| 7 | 待ちを外す手 | 待ちを外す手: 無し | 足した after の記録 → 待ちを外す手: 外す候補を、既定の順序で足した after の組の記録から集める<br>耐久ワークフローの分割 → 待ちを外す手: run.py・run_decide.py へ手 Lift を足すと、まとまった群を移す前は構造の検査の上限 1,000 行を超える |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | `lane/rules.py` の待ちの判定を `lane/waits.py` へ（Task 1）。`plan/run.py`・`plan/run_decide.py`・`plan/touches.py` のまとまった群を `plan/run_merged.py`・`plan/deliver_decide.py`・`plan/touches_peers.py` へ（Task 2） | 構造の検査の上限（1 ファイル 1,000 行。`plugins/ndf/src/ndf/checks/rules.json` の `structure.max_lines`）に対し、`rules.py` 905 行・`run.py` 996 行・`run_decide.py` 972 行・`touches.py` 964 行で、この課題の追加で超える。機能の 5 タスクのうち `rules.py` を 2 つ（Task 4・Task 5）、`run.py`・`run_decide.py` を 1 つ（Task 7）、`touches.py` を 1 つ（Task 5）が触る。覆うテストの関数の数は `test_lane_scope.py` 6・`test_lane_order.py` 3・`test_plan_run_order.py` 10・`test_plan.py` 61・`test_plan_touches.py` 36 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `plan/__init__.py` の `change_lanes`（#5299 と Task 3・Task 6 が順に書き換える）と、`lane/fold.py`・`lane/types.py`（Task 3・Task 5・Task 6・Task 7 と #5299 が欄を足す） | 複数の単位が同じ関数と型へ順に足すので、足した後の段の分け方と欄の並びを、単位をまたいで見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `plan/__init__.py`（906 行）が、#5299 の `change_lanes` と Task 3・Task 5・Task 6 の追加で上限の 1,000 行に近づく | 各タスクの終わりに `ndf check` を打つ。上限を超えたら、そのタスクの中で計画の作成と再開（`create_plan`・`start_plan` の群）を別のモジュールへ移す |
| 一覧を含む設定ファイルが、設定の検査で知らないキーとして落ちる（設計書の「未確認のまま残ること」） | Task 3 の中で `ndf check` を打って確かめる |
| `.ndf/project.json` の書き換えは、利用者の設定の書き換えで人の承認が必要な操作（共通原則の C7）に当たる | Task 3 の単位の中でコミットし、本番配布の承認ゲートで人が見る。MVV の判定で承認ゲートを自動で通す進め方では、この単位を含む PR を自動で承認しない |

## 完了の定義

- [ ] 受け入れ条件（5298:1〜5298:10）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 範囲のテスト（`plugins/ndf/tests/progress/`）と `ndf check` が通り、生成物の差分が作り直した結果と一致する
- [ ] 一覧が空の計画で、計画の検査と既定の順序の結果が変更の前と同じであることを既存のテストで確かめている（受け入れ条件 8）
