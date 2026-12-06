# #5204: 止まったレビューを、レーンの conductor とオーガナイザーが決めた内容で先へ進める（実装計画）

受け入れ条件のハッシュ値: #5204=c95aaedf72ac

## 関連リンク
- 要求仕様: [issue-5204-requirements.md](./issue-5204-requirements.md)（元の課題は https://github.com/devbasex/ai-plugins/issues/5204 ）。受け入れ条件は番号で指す
- 設計書: [issue-5204-design.md](./issue-5204-design.md)、詳細設計書: [issue-5204-design-detail.md](./issue-5204-design-detail.md)
- 前提の PR: https://github.com/devbasex/ai-plugins/pull/5198 （#5120。利用者がリリースを承認済みで、この計画を書いた 2026-12-04 の時点では `main` へ未マージ）。**#5198 が `main` へマージされたことを確かめ、スプリントのブランチへ `main` を取り込んでから、最初の単位を流す**（設計書の決定 12）。#5198 は Task 14 の書き換え先（`progress/recover.py` など）を足し、ほかの単位が触る `finish_decide.py`・`rounds_decide.py`・`drive.py`・`domains/crossreview/cli.py` も変える。取り込む前に流すと、単位の差分が #5198 の形と食い違う
- モード: `standard`（機能追加。公開インタフェース（`ndf cross-review decide`・`ndf lanes consult`・`ndf lanes answer` の回答・`--stop-on-hold`）が変わり、触るファイルが 4 を超え、新設する関数があるため、設計書・詳細設計書・実装計画のどれも省かない）

## 修正対象

詳細設計書の「地図」と、設計書の「設計の結果」の触るファイル（テストと文書）から引き写した。関数の仕様は詳細設計書の該当する節にある。表の最後の 3 行（`drive_ranges.py`・`drive_leftovers.py`・`cli_requests.py`）は設計の表に無く、Task 1（準備のリファクタリング）で足す。足す理由は Task 1 にある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/crossreview/decisions_decide.py`（新設） | 判断 1 件が選べるか、当てる判断と回すラウンドを決める（`choices`・`check`・`same`・`pick`・`defer_of`・`rotation`） |
| `plugins/ndf/src/ndf/domains/crossreview/decisions.py`（新設） | 判断の記録ファイルの追記と読み出し、`decide` の本体（`path_of`・`read`・`current_gaps`・`budget_of`・`decide`） |
| `plugins/ndf/src/ndf/domains/crossreview/journal.py` | 番号の付いた指摘も修正担当へ渡し、判断を行へ当てる（`apply_decision`・`add_harm`・`record_tests_skip` を新設） |
| `plugins/ndf/src/ndf/domains/crossreview/finish_decide.py` | 判断で閉じられる欠けを、名前と発生回つきで返す。`_held`・`_held_gaps` を削除 |
| `plugins/ndf/src/ndf/domains/crossreview/rounds_decide.py` | 延長ラウンドを 3 種類に分けて数え、`DECIDED` の起動を決める（`used_by` を新設） |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 起動の始めに判断を当て、判断で足すラウンドを回す（`_decided`・`_carried_head` を新設） |
| `plugins/ndf/src/ndf/domains/crossreview/fixer.py` | 修正担当への指示の見送りの区分を新しい区分にする |
| `plugins/ndf/src/ndf/domains/crossreview/report_decide.py` | 番号・閉じた理由・決めた者を載せ、`outputs.gate_findings` を組む（`gate_findings` を新設） |
| `plugins/ndf/src/ndf/domains/crossreview/cli.py` | `decide` の入口（`cmd_decide`）と、`run` の結果へ `gate_findings` を渡す |
| `plugins/ndf/src/ndf/domains/crossreview/cli_args.py` | `decide` の引数を足し、`--stop-on-hold` を消す |
| `plugins/ndf/src/ndf/domains/records/mvv_decide.py` | 見送りの区分を 5 つにし、保留に数える区分を決め直す |
| `plugins/ndf/src/ndf/domains/records/mvv_gate.py` | 入力の `gate_findings` を `MvvFacts` に入れてから `may_skip` を呼ぶ |
| `plugins/ndf/src/ndf/core/route/launch_scripts.py` | 単位のレビューの起動から `--stop-on-hold` を外す |
| `plugins/ndf/src/ndf/progress/plan_runs.py` | 変更要求を反映できないときの区分を `gate` にする |
| `plugins/ndf/src/ndf/progress/units_invoke.py` | 単位ごとの `gate_findings` を、取り込んだ head つきで工程の結果へ集める |
| `plugins/ndf/src/ndf/progress/stage_inputs.py` | リリース承認ゲートの判定のステップの入力に `gate_findings` を足す |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | `review_decision` のリクエストを開き（`consult_request`）、その回答に選択肢を許す |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | `ndf lanes consult` の 5 つのサブコマンドの入口（`_consult_parser`・`_cmd_consult_open`・`_cmd_consult_wait`・`_cmd_consult_apply`・`_cmd_consult_list`・`_cmd_consult_close`） |
| `plugins/ndf/src/ndf/progress/gate/checks.py` | リリース承認ゲートを、承認対象に入る `tests`・`harm` の項目（今の head では確かめていない項目を含む）で省かない（`check_gate_findings`） |
| `plugins/ndf/src/ndf/progress/gate/asking.py` | 承認資料に欄「承認ゲートで見る指摘」を足す |
| `plugins/ndf/contracts/limits/cross-review.decided-rounds.json`・`cross-review.harm-rounds.json`（新設） | 判断で足すラウンドの上限 2 と、実害を直すラウンドの上限 4 |
| `plugins/ndf/contracts/data/review-criteria.json`・`contracts/schemas/internal/mvv-validation.schema.json` | 見送りの区分 5 つの意味と値の並び |
| `plugins/ndf/contracts/schemas/io/cross-review.args.schema.json`・`cross-review.result.schema.json`・`lanes.args.schema.json`・`lanes.result.schema.json`、`plugins/ndf/docs/contracts/commands.md` | `decide` と `consult` の引数・結果、`--stop-on-hold` の削除、欠けの `occurrence`、`outputs.gate_findings` |
| `plugins/ndf/skills/cross-review/SKILL.md`・`docs/01-state-and-review.md`・`docs/02-fix-and-rotation.md`・`docs/03-rounds-and-tests.md` | 止まったときに `ndf cross-review decide` を打つ手順、決められないときの選択、延長ラウンドの 3 種類 |
| `plugins/ndf/skills/development-workflow/references/parallel.md`・`asking.md`・`project-mvv.md`・`approval-request.md` | `ndf lanes consult`、オーガナイザーが `review_decision` を利用者へ中継せずに答えること、見送りの区分、承認資料の新しい欄 |
| `docs/specifications/` の 11 本、`docs/glossary/glossary.json`・`docs/glossary.md`・`docs/glossary/ndf-cross-review.md`・`docs/glossary/ndf-loop.md` | 人へ戻す記述の書き換えと、設計書の「用語」の表 |
| テスト（`plugins/ndf/tests/` の下） | 設計書の「設計の結果」のテストの行のとおり。新設は `domains/crossreview/test_crossreview_decide.py`・`progress/test_plan_consult.py`・`progress/gate/test_gate_findings_section.py` |
| `plugins/ndf/src/ndf/domains/crossreview/drive_ranges.py`（新設。Task 1） | `drive.py` からラウンドの範囲と差分を組む関数を移す |
| `plugins/ndf/src/ndf/domains/crossreview/drive_leftovers.py`（新設。Task 1） | `drive.py` から触った範囲と残った指摘の線引きの関数を移す |
| `plugins/ndf/src/ndf/progress/run_failed.py`・`progress/recover.py`・`contracts/review_gaps.py`（#5198 が足す。Task 14） | `metrics.recovery` から `ask_source` と `extend` を消し、選択肢を `round`・`reopen`・`cancel` にする。`recover` は呼び出した AI の判断（`--by conductor\|organizer`・`--via self\|lane`）を受ける |
| `plugins/ndf/contracts/schemas/io/progress.args.schema.json`・`progress.result.schema.json`（#5198 が足す。Task 14） | `recover` の引数と `metrics.recovery` の形 |
| `plugins/ndf/skills/progress-tracking/SKILL.md`・`skills/development-workflow/references/approval-answer.md`（#5198 が足した節。Task 14） | 工程の続け方を利用者へ問う手順を、判断の順へ書き換える |
| `plugins/ndf/contracts/causes/review_settled.json`（新設）・`contracts/schemas/causes.schema.json`・`src/ndf/contracts/causes.py`・`src/ndf/contracts/routing.py`・`contracts/templates/design-pr-review.json`（Task 14） | 判断の残らないまま終えたレビューの停止理由 `review_settled` と、行き先が無ければ `incomplete` の行き先を使う規則、`review-fixed` の行き先 |
| `plugins/ndf/src/ndf/progress/plan/cli_requests.py`（新設。Task 1） | `progress/plan/cli.py` からリクエストの質問・回答・閉じるのサブコマンドの本体を移す |

## タスク分解

テストの観点は、設計書の「テスト設計」の表と、詳細設計書の各節の「単体テストの観点」にある。パスは `plugins/ndf/` からの相対で書く。最初のタスクは準備のリファクタリング（「リファクタリングの時機」）で、その次は機能追加なので、今の振る舞いを縛る退行テスト（受け入れ条件 17・18）が通ることを確かめてから始める。

### Task 1: 1,000 行の上限を超えるファイルを、責務で分けておく
- **対象ファイル:**
  - `src/ndf/domains/crossreview/drive.py`
  - `src/ndf/domains/crossreview/drive_ranges.py`（新設）
  - `src/ndf/domains/crossreview/drive_leftovers.py`（新設）
  - `src/ndf/progress/plan/cli.py`
  - `src/ndf/progress/plan/cli_requests.py`（新設）
- **変更内容:** 次の 2 つのファイルは、関数を足すと `ndf check` の行数の上限（`checks/rules.json` の `structure.max_lines`、1,000 行）を超える。`drive.py`（984 行）は Task 6 で `_decided`・`_carried_head` などを足すと、`progress/plan/cli.py`（990 行）は Task 10 で `_cmd_consult_open`・`_consult_parser` を足すと超える。そこで、振る舞いを変えずに責務で分ける
  - `drive.py` から `drive_ranges.py` へ: ラウンドの範囲と差分を組む関数（`_Ranges`・`_round_ranges`・`_line_start`・`_round_diffs`・`_reads_full_diff`・`_merge_base`・`_basis`）を移す
  - `drive.py` から `drive_leftovers.py` へ: 触った範囲と残った指摘の線引きの関数（`_full_diff_file`・`_touched`・`_wants_tracks`・`_commentable`・`_sort_leftovers`・`_park_merged`）を移す。テストが直に呼ぶ `_prepare_round` は `drive.py` に残す
  - `progress/plan/cli.py` から `cli_requests.py` へ: リクエストの質問・回答・閉じるの本体（`_cmd_request_close`・`_cmd_question`・`_read_question`・`_cmd_request_answer`・`_record_request_answer`・`_evidence_argv`・`_sub_result`・`_cmd_answered`・`_cmd_decided`）を移す。`parser` と `COMMANDS`、テストが直に呼ぶ `_read_delivered` は `cli.py` に残す
- **満たす受け入れ条件:** 無し（準備のリファクタリング）
- **進め方:** テスト駆動を適用しない。振る舞いを変えない移動なので、移す前と後で `tests/domains/crossreview`・`tests/progress` の範囲テストがテストの差分 0 件のまま通ることと、`ndf check` の構造と輪の規則が通ることで確かめる

### Task 2: 見送りの区分を 5 つにする
- **対象ファイル:**
  - `src/ndf/domains/records/mvv_decide.py`
  - `src/ndf/domains/crossreview/fixer.py`
  - `src/ndf/progress/plan_runs.py`
  - `contracts/data/review-criteria.json`
  - `contracts/schemas/internal/mvv-validation.schema.json`
  - `tests/domains/records/test_mvv_review_holds.py`
  - `tests/progress/test_sprint_templates.py`
- **変更内容:** 詳細設計書の「見送りの区分」のとおり、`DEFER_NEEDS_USER` を消して `needs_decision`・`gate`・`decided` を足し、`defer_holds` が保留にしない区分を `filed`・`not_applicable`・`decided` にする。修正担当への指示の区分の並びと、変更要求を反映できないときの区分（`CHANGE_REQUEST`）を直す。古い記録の `needs_user` は知らない値として保留のまま残る
- **満たす受け入れ条件:** 無し（受け入れ条件 5・6 の前提になる区分を用意する）
- **進め方:** 失敗するテスト（`defer_holds` が `gate`・`needs_decision` で真、`decided` で偽、`needs_user`・None で真）→ 通す最小実装 → 整理

### Task 3: 番号の付いた指摘を修正担当へ渡し、`held_finding` で止めない
- **対象ファイル:**
  - `src/ndf/domains/crossreview/journal.py`
  - `src/ndf/domains/crossreview/finish_decide.py`
  - `src/ndf/domains/crossreview/drive.py`（定数 `CRITICAL_LEFT` の文だけ）
  - `src/ndf/domains/crossreview/cli.py`
  - `src/ndf/domains/crossreview/cli_args.py`
  - `src/ndf/core/route/launch_scripts.py`
  - `contracts/schemas/io/cross-review.args.schema.json`
  - `tests/domains/crossreview/test_crossreview_journal.py`
  - `tests/domains/crossreview/test_crossreview_finish.py`
  - `tests/route/test_templates.py`
- **変更内容:** 詳細設計書の「振り分け」と「終わり方の判定」のうち、判断に関わらない部分を作る。`journal.py` は `_blocking` の番号の除外を外し、`_journal_row`・`_revive` で `opened_round` を書き、`apply_fix`・`restore_fixed`・`findings` を番号の付いた指摘にも当てる。`finish_decide.py` は `stop_on_hold` と `_held`・`_held_gaps`・`GAP_HELD` を消し、`GAP_UNDECIDED` を足し、欠けに `occurrence` を付け、停止の文から「人へ戻す」を消す（`max_rounds` と `drive.CRITICAL_LEFT` の文も）。`cli.py` の `_run_locked`、`cli_args.py` の `_run_parser`、`launch_scripts.py` の `UNIT_REVIEW`、引数のスキーマから `--stop-on-hold` を消す
- **満たす受け入れ条件:** 1、2、5、6、18
- **進め方:** 最初に受け入れ条件 18 の退行テスト（判断の無い状態で収束・責了した結果が今と同じ）が通ることを確かめる。続けて失敗するテスト（C1・C4 の番号の付いた major の指摘が修正担当へ渡り、`held_finding` を返さない）→ 通す最小実装 → 整理

### Task 4: 判断を検査して記録する（`ndf cross-review decide`）
- **対象ファイル:**
  - `src/ndf/domains/crossreview/decisions_decide.py`（新設）
  - `src/ndf/domains/crossreview/decisions.py`（新設）
  - `src/ndf/domains/crossreview/rounds_decide.py`（`used_by` だけ）
  - `src/ndf/domains/crossreview/cli.py`
  - `src/ndf/domains/crossreview/cli_args.py`
  - `contracts/limits/cross-review.decided-rounds.json`（新設）
  - `contracts/limits/cross-review.harm-rounds.json`（新設）
  - `contracts/schemas/io/cross-review.args.schema.json`
  - `contracts/schemas/io/cross-review.result.schema.json`
  - `tests/domains/crossreview/test_crossreview_decide.py`（新設）
- **変更内容:** 詳細設計書の「判断の検査」と「判断の記録と `ndf cross-review decide` の入口」のとおりに作る。上限の値は上限の設定ファイルだけが持ち、`decisions_decide.py` は `Budget` で受ける。`decide` は `store.state_lock` の中で検査し、`append` のときだけ記録ファイルへ 1 行足す
- **満たす受け入れ条件:** 8
- **進め方:** 失敗するテスト（選択肢の組の表・critical の注・実害の規則、当てた後の判断の打ち直し、古い発生回）→ 通す最小実装 → 整理

### Task 5: 判断を指摘の行と終わり方へ当てる
- **対象ファイル:**
  - `src/ndf/domains/crossreview/journal.py`
  - `src/ndf/domains/crossreview/finish_decide.py`
  - `tests/domains/crossreview/test_crossreview_journal.py`
  - `tests/domains/crossreview/test_crossreview_finish.py`
- **変更内容:** `journal.py` に `apply_decision`・`add_harm`・`record_tests_skip` を足し、`_sorts` が `decided_fix` の行と実害の記録を線引きから外す。`finish_decide.py` の `_finish` に、実害を直すラウンドの枠を使い切り、未解決の実害の記録が残る場合は `harm_unfixed` を返す判定と、閉じた `tests` の扱い（`warnings` と `decisions` に載せ、テストを通ったとは書かない）を足す。`Finding`・`Review` に `harm`・`closed`・`harm_exhausted` を足す
- **満たす受け入れ条件:** 14
- **進め方:** 失敗するテスト（選択肢ごとの判定表、`fix` に `harm` を足した 2 回目で記録が 1 件のまま、閉じた `tests` で `ok` になり `warnings` にコマンドと理由）→ 通す最小実装 → 整理

### Task 6: 判断で足すラウンドと実害を直すラウンドを回す
- **対象ファイル:**
  - `src/ndf/domains/crossreview/rounds_decide.py`
  - `src/ndf/domains/crossreview/drive.py`
  - `tests/domains/crossreview/test_crossreview_rounds.py`
  - `tests/domains/crossreview/test_crossreview_decide.py`
- **変更内容:** 詳細設計書の「ラウンドの計画」と「収束ループの駆動」のとおり、`Start.DECIDED`・延長の理由 `decided`・`harm` を足し、`next_slot`・`reserve_left` が 3 種類の枠を別に数える。`drive.py` に `_decided`・`_carried_head` を足し、当てた判断の組と `decided_slot` を 1 回の `_save` で書く（不変条件 I8）。実害の記録の確かめ直しでは、今の head で実害が無いと確かめた場合も「直った」と答えるよう、相手役への指示に載せる（設計書の「実害を確かめた指摘」の閉じ方）。閉じた実害の記録も、`judged_head` が今のラウンドの head と違えば確かめ直しに名前で載せ、全員の「直った」で `judged_head` を進め、1 人でも「直っていない」なら未解決に戻す（詳細設計書の「実害が残るときの承認の断り」）
- **満たす受け入れ条件:** 11、13、15、16、17
- **進め方:** 最初に受け入れ条件 17 の今のテスト（変更要求の後の区分の名前が `g1.r0`）が通ることを確かめる。続けて失敗するテスト（`fix` を記録して打ち直すと修正担当へ渡り `fixed` で閉じる、予備延長枠が 0 でも `round` で回る、書いた直後に止めて打ち直すと同じ番号を再開する）→ 通す最小実装 → 整理

### Task 7: 記録のコメントに番号・閉じた理由・決めた者を載せる
- **対象ファイル:**
  - `src/ndf/domains/crossreview/report_decide.py`
  - `tests/domains/crossreview/test_crossreview_report.py`
- **変更内容:** `_finding_rows` が番号の列を全行に載せ、判断で閉じた行に決めた者・理由・日時を載せる。`_left_label` から `REDLINE_LABEL`（「人の承認を待つ」）を消し、`_count_summary` に承認ゲートで見る指摘の件数を足す
- **満たす受け入れ条件:** 4
- **進め方:** 失敗するテスト（番号の付いた直した指摘と見送った指摘の行に番号と理由、判断で閉じた行に決めた者）→ 通す最小実装 → 整理

### Task 8: 承認ゲートで見る指摘を cross-review の結果に載せる
- **対象ファイル:**
  - `src/ndf/domains/crossreview/report_decide.py`
  - `src/ndf/domains/crossreview/cli.py`
  - `contracts/schemas/io/cross-review.result.schema.json`
  - `tests/domains/crossreview/test_crossreview_report.py`
- **変更内容:** `report_decide.py` に `gate_findings` を足し、`result_outputs` が `outputs.gate_findings` を載せる（空でも空の並び）。実害の記録の項目には、終わり方 `resolved` を載せる（直った記録も載せる）。`cli.py` の `_run_locked` が `gate_findings` の結果を渡す
- **満たす受け入れ条件:** 3
- **進め方:** 失敗するテスト（番号の付いた指摘の `skip` が `kind: redline` で載り、`needs_decision` の見送りは載らない）→ 通す最小実装 → 整理

### Task 9: 承認資料と承認ゲートの検査に、承認ゲートで見る指摘を通す
- **対象ファイル:**
  - `src/ndf/progress/units_invoke.py`
  - `src/ndf/progress/gate/asking.py`
  - `src/ndf/progress/gate/checks.py`
  - `src/ndf/progress/stage_inputs.py`
  - `src/ndf/domains/records/mvv_gate.py`
  - `tests/progress/gate/test_gate_findings_section.py`（新設）
  - `tests/progress/gate/test_gate_checks.py`
  - `tests/progress/test_units_invoke.py`
- **変更内容:** 詳細設計書の「単位のレビューの起動と単位の結果」「承認ゲートを省くかの検査」「承認資料」のとおり、単位ごとの `gate_findings` に取り込んだ head を付けて工程の結果へ集め、承認資料の欄「承認ゲートで見る指摘」を両方の承認ゲートに置き、承認対象に入る `tests`・`harm` の項目（今の head では確かめていない項目を含む）か、記録を読めなかった単位があればリリース承認ゲートを省かない（直った実害の記録だけでは省かない理由にしない）。`land` は、未解決の実害の記録がある単位をマージせずに止める（マージだけを打ち直す経路では保存済みの結果で確かめ、読めなければ止める）
- **満たす受け入れ条件:** 3
- **進め方:** 失敗するテスト（取り込まれた単位の PR の項目が資料に並ぶ。承認対象の PR か取り込まれた単位の PR の、head を差し替える前の項目は「今の head では確かめていない判定」に本文と理由つきで並ぶ。取り込まれずに止まった単位の項目だけが「古い判定」の件数に入る。記録を読めなかった単位は、単位の名前と理由が並び、リリース承認ゲートを省かない。`private` が偽なら理由の文が載らない。直った実害の記録だけならリリース承認ゲートを省かない理由に入らない。未解決の実害の記録がある単位はマージされずに `harm_unfixed` で止まり、マージだけを打ち直す経路でも止まる）→ 通す最小実装 → 整理

### Task 10: 計画の質問と回答（`ndf lanes consult` と `review_decision` の回答）
- **対象ファイル:**
  - `src/ndf/progress/plan/__init__.py`
  - `src/ndf/progress/plan/cli.py`
  - `contracts/schemas/io/lanes.args.schema.json`
  - `contracts/schemas/io/lanes.result.schema.json`
  - `tests/progress/test_plan_answer.py`
  - `tests/progress/test_plan_consult.py`（新設）
  - `src/ndf/progress/plan/deliver.py`
  - `tests/progress/test_plan_deliver.py`
  - `src/ndf/progress/lane/types.py`
  - `src/ndf/progress/lane/fold.py`
- **変更内容:** 詳細設計書の「計画の質問と回答」のとおり、`consult_request` と `Consult` を足し、`answerable_request` が `review_decision` への `--by organizer` に選択肢の回答か `undecided` を許す。組の名前と再開のコマンドは、呼び出し側から受けずに停止の識別子（単位のブランチと止まりの時刻、または工程と停止の番号）から組み、再開のコマンドはリクエストに保存しない。`lane.Request` に開いた時刻 `opened_at` と閉じたときの結果 `outcome` を足し、`lane/fold.py` で畳む。`review_decision` は利用者へ中継するリクエストの並び（`run.py` の `ASKING_KINDS`）に入れない。詳細設計書の「相談の回答の待ちと適用」のとおり、`review_decision` の回答をレーンの作業へ載せず今の返送から除き、`ndf lanes consult wait`・`apply`・`list`・`close` を足す。どのサブコマンドも、種類が `review_decision` で本文の `sprint_state` が渡したスプリントのリクエストだけを、排他の外と中の両方で読む。質問・回答の理由・閉じる理由は `run_log.redact_output` で伏せる。この Task の `apply` は指摘の形だけを適用し、工程の続け方の形は `invalid` で断る（工程の続け方の形の適用は Task 14）
- **満たす受け入れ条件:** 9、10、19
- **進め方:** 最初に受け入れ条件 19 の今の振る舞い（承認ゲートの質問への `--by organizer` は `returned` 以外を断る）を縛るテストが通ることを確かめる。続けて失敗するテスト（断る条件の表のそれぞれで `Refused` を返し計画へ書かない、同じ組なら閉じたリクエストでも使い直す、ほかのスプリントのキーを `apply`・`close` が断る、`close` が回答済みを見たら閉じずに `answered` を返す、停止が残らない組には `continue` を返さない）→ 通す最小実装 → 整理

### Task 11: 手順書とコマンドの説明から人へ戻す手順を消す
- **対象ファイル:**
  - `skills/cross-review/SKILL.md`
  - `skills/cross-review/docs/01-state-and-review.md`
  - `skills/cross-review/docs/02-fix-and-rotation.md`
  - `skills/cross-review/docs/03-rounds-and-tests.md`
  - `skills/development-workflow/references/asking.md`
  - `skills/development-workflow/references/parallel.md`
  - `skills/development-workflow/references/project-mvv.md`
  - `skills/development-workflow/references/approval-request.md`
  - `docs/contracts/commands.md`
- **変更内容:** 詳細設計書の「手順書と確定仕様」の表のうち、手順書とコマンドの説明の行を書く。止まったときに欠けの名前と発生回で `ndf cross-review decide` を打つ手順、並列開発計画の外では呼んだ conductor が決めること、`ndf lanes consult` と断られたときの記録、オーガナイザーが `review_decision` を中継せずに答えること
- **満たす受け入れ条件:** 7、8、12
- **進め方:** テスト駆動を適用しない（文書の変更で、`.md` の文言を照合するテストは書かない決まり）。書いたコマンドは打って結果を確かめ、受け入れ条件 7 は手順書を読んで人へ戻す手順が残っていないことを見る
- **#5198 の取り込み後の注意:** `skills/cross-review/SKILL.md` の結果の表の `no_extension_round` の行は、#5198 が後半に `.ndf/review.json` の `limits.extension_rounds` を上げる説明を足している。その説明は利用者が自分の設定として上げる場合に限り、AI は設定を書き換えず `decide` で欠け `extension_rounds>=<値>`・`last_round` を名指すと書く（詳細設計書の「手順書と確定仕様」）

### Task 12: 確定仕様と用語集を書き換える
- **対象ファイル:**
  - `docs/specifications/cross-review-bounded-rounds.md` ほか、設計書の「設計の結果」の `docs/specifications/` の 11 本
  - `docs/glossary/glossary.json`・`docs/glossary.md`・`docs/glossary/ndf-cross-review.md`・`docs/glossary/ndf-loop.md`
- **変更内容:** 設計書の「用語」の表を用語集へ入れ、確定仕様の人へ戻す記述を、レーンの conductor とオーガナイザーが決める流れへ書き換える
- **満たす受け入れ条件:** 7
- **進め方:** テスト駆動を適用しない（文書の変更）。受け入れ条件 7 は確定仕様を読んで人へ戻す手順が残っていないことを見る。用語集を変えた後も、AI が用語集を読んで規則を守れることを確かめる

### Task 13: 承認対象の PR に、今の head で直ったと確かめていない実害が残るリリース承認ゲートで、承認を断る
- **対象ファイル:**
  - `src/ndf/progress/gate/asking.py`
  - `src/ndf/progress/gate/answering.py`
  - `tests/progress/gate/test_gate_answer.py`
  - `tests/progress/gate/test_gate_findings_section.py`
- **変更内容:** 詳細設計書の「実害が残るときの承認の断り」のとおり、`asking.py` に `blocking_findings` を足し、`gate_findings_lines` が実害の記録を `<repo>#<pr>:<id>` と終わり方で示す。`answering.py` の `_check_answer` は、承認の回答で並びが空でなければ断り、差し戻しは受ける。`ndf answer` の引数（`gate/entry.py`）と `Answer` は変えない
- **満たす受け入れ条件:** 3
- **進め方:** 最初に、今の承認と差し戻しの回答のテスト（`test_gate_answer.py`）が通ることを確かめる。続けて失敗するテスト（承認対象の PR に未解決の実害の記録があると承認を断り行が待ちのまま残る、今の head で直った記録になると承認を受ける、直った記録でも確かめた head が今の head と違えば断る、取り込んだ単位の PR の記録と `unreadable` では断らない、差し戻しは受ける、設計承認ゲートでは断らない）→ 通す最小実装 → 整理

### Task 14: #5198 の工程の続け方を、利用者へ問わずに呼び出した AI の判断で進める
- **対象ファイル:**
  - `src/ndf/progress/run_failed.py`
  - `src/ndf/progress/recover.py`
  - `src/ndf/contracts/review_gaps.py`
  - `src/ndf/domains/crossreview/decisions_decide.py`（定数 `BY` だけ）
  - `src/ndf/progress/plan/__init__.py`（`Consult`・`consult_request`・`consult_argv` だけ）
  - `src/ndf/progress/plan/cli.py`（`_cmd_consult_open`・`_consult_parser`・`_cmd_consult_apply` だけ）
  - `src/ndf/contracts/routing.py`（`_destination` だけ）
  - `src/ndf/contracts/causes.py`（`CauseRow` と `_rows_of` だけ。停止理由の表の `same_as` を読み込む）
  - `src/ndf/domains/crossreview/drive.py`（`_summary` の、停止理由 `review_settled` を付けて行 `settled` を書く所だけ）
  - `src/ndf/domains/crossreview/journal.py`（`record_settled` だけ）
  - `contracts/causes/review_settled.json`（新設）
  - `contracts/schemas/causes.schema.json`
  - `contracts/templates/design-pr-review.json`
  - `contracts/schemas/io/progress.args.schema.json`
  - `contracts/schemas/io/progress.result.schema.json`
  - `contracts/schemas/io/lanes.args.schema.json`
  - `skills/progress-tracking/SKILL.md`
  - `skills/development-workflow/references/approval-answer.md`
  - `tests/progress/test_recover.py`
  - `tests/progress/test_plan_consult.py`
  - `tests/route/test_templates.py`
- **前提:** #5198 が `main` へマージされ、スプリントのブランチへ取り込んである（関連リンクの前提の PR）。取り込んでいなければ、この単位の対象ファイルの多くがまだ無い
- **変更内容:** 詳細設計書の「工程の続け方」の節のとおり、`run_failed.py` の `_choices`・`recovery_of` が `ask_source`・`recommended`・`settings_writable` を出さず、選択肢を `round`（推奨）・`reopen`・`cancel` にして `deciders` を付ける。`required` を読めない停止でも選択肢を組み、打ち直してもレビューまで戻らない停止では `round` を載せずに最も後ろの戻し先の `reopen` を推奨にする。`_well_formed_gaps` は欠けの整数の `occurrence` を写し、`metrics.recovery.review` に止まったレビューの `--round-pool` の値と欠けの名前・発生回を載せる。`count_findings` は `undecided_finding`・`harm_unfixed` も数え、どちらかが残れば `sign_off` を偽にする。`recover.py` は `extend` と設定の読み書きを消し、`_checked_decision` が `--by`・`--via`・`--answer-id`・`--reason` の組を確かめる。`--via lane` では、計画の記録から `--answer-id` の回答を読み（`plan.recovery_answer`）、種類・対象・スプリントと工程と停止・回答者・選択肢と戻し先を照らし、照らせなければ `invalid` にする。#5198 の形で記録した回答は、`legacy_pending` で今のパーサーが受けるコマンドだけを `pending` に組み、済んだ操作を打ち直さず、設定を書き換える前の `extend` は設定を書き換えずに `round` と同じ手順で進める。cross-review は、残った欠けのどれにも `decide` が選択肢を返さない `incomplete` に停止理由 `review_settled` を付け（`drive._summary`）、残った欠けを `journal.record_settled` で行 `settled`（見送りの区分 `gate`）にしてから MVV の記録を書く。停止理由の表の読み込み（`causes._rows_of`）は `same_as` を `CauseRow` の欄として読み、`same_as` が表に無い種類を指せば表の誤りとして断る。`routing._destination` は `on_cause` に行き先が無ければ `same_as` の `incomplete` の行き先を使う。`design-pr-review` の `review-fixed` は `review_settled` を設計の検査へ送る。`review_gaps.py` に `DECIDERS` を置き、`decisions_decide.BY` と `run_failed.BY` がそれを読む。`consult` に工程の続け方の形（`--stage`・`--stop`、`target: recovery`）を足す。手順書は、progress-tracking の節「延長ラウンドを使い切って止まった工程の続け方」と `approval-answer.md` の `stopped` の行を、設計書の決定 11 の判断の順へ書き換える
- **工程の続け方の形の適用:** 詳細設計書の「工程の続け方」の `consult_argv` のとおり、`consult apply` が工程の続け方の形（`reopen`・`cancel`・`round`）を適用するようにする。Task 10 の `apply` が断っていた形を受ける変更で、`cancel` では `ndf lanes row end --outcome cancelled` まで呼ぶ。`round` の材料はリクエストに持たせず、適用するときに停止の `metrics.recovery.review`（`round_pool`・`repo`・`pr`・`gaps`）から読む。`Stop` に `repo`・`pr` を足し、どれかを読めない停止では `round` を載せない
- **満たす受け入れ条件:** 7、20、21、22、23、24
- **進め方:** 最初に受け入れ条件 24 の #5198 の今のテスト（`sign_off` の判定と `pending` の続きのコマンド）が通ることを確かめる。続けて失敗するテスト（`metrics.recovery` に `ask_source` と `extend` が無く `round` が 1 番目、`--choice extend`・`--via chat` が引数の誤り、レーンの conductor の `cancel` が `invalid`、`consult` の工程の続け方の形が `target: recovery` で開き指摘の形と混ぜると断る、`round` の打ち直しで `.ndf/review.json` が変わらない、工程が出す停止の記録だけから `decide` を組んで再開できる、`undecided_finding` が残る停止で `sign_off` が偽、計画に無い回答・別の停止の回答・別の選択肢の回答で `recover --via lane` が `invalid`、旧い形の記録から廃止した引数を組まない、判断の残らない `review-fixed` が `review_settled` で設計の検査へ進む）→ 通す最小実装 → 整理。手順書の部分はテスト駆動を適用しない（Task 11 と同じ）。消す `recover.py` の関数は、`git grep` で呼び出し元が `recover.py` だけであることを確かめてから消す

## レビューの単位

<!-- ndf plan units render が単位のファイルから作る。手で書かない -->

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 準備のリファクタリング | Task 1 | 無し | 480 | 1 | 無し | 1 |  |
| 見送りの区分 | Task 2 | 無し | 180 | 1 | 無し | 2 |  |
| 番号の付いた指摘の振り分け | Task 3 | 5204:1・5204:2・5204:5・5204:6・5204:18 | 650 | 2 | 見送りの区分（finish_decide.py と journal.py が mvv_decide.py の新しい区分（needs_decision・gate）を読む） | 3 |  |
| 判断の記録 | Task 4 | 5204:8 | 850 | 3 | 番号の付いた指摘の振り分け（decisions.current_gaps が欠けの occurrence を読み、cli.py・cli_args.py・引数のスキーマを同じく触る） | 5 |  |
| 判断の当て方 | Task 5 | 5204:14 | 420 | 4 | 判断の記録（journal.apply_decision が decisions_decide.Decision と defer_of を使う） | 6 |  |
| 判断で足すラウンド | Task 6 | 5204:11・5204:13・5204:15・5204:16・5204:17 | 700 | 5 | 準備のリファクタリング（drive.py が上限を超えないよう、分けた後に _decided と _carried_head を足す）、判断の当て方（drive._decided が journal.apply_decision・add_harm・record_tests_skip を呼ぶ） | 7 |  |
| 記録のコメントと結果の出力 | Task 7・8 | 5204:3・5204:4 | 360 | 5 | 判断の当て方（report_decide.py が判断で閉じた行の decision 欄・行 tests・実害の記録を読む） | 8 |  |
| 承認資料と承認ゲート | Task 9 | 5204:3 | 550 | 6 | 記録のコメントと結果の出力（units_invoke.py と asking.py が cross-review の結果の outputs.gate_findings を読む） | 9 |  |
| 実害が残るときの承認の断り | Task 13 | 5204:3 | 250 | 7 | 承認資料と承認ゲート（asking.py の blocking_findings が sprint_gate_findings と valid_findings を使い、同じ asking.py を触る） | 11 |  |
| 計画の質問と回答 | Task 10 | 5204:9・5204:10・5204:19 | 450 | 2 | 準備のリファクタリング（progress/plan/cli.py が上限を超えないよう、分けた後に _consult_parser と consult の 5 つのサブコマンドを足す） | 4 |  |
| 手順書とコマンドの説明 | Task 11 | 5204:7・5204:8・5204:12 | 400 | 8 | 判断で足すラウンド（decide の手順と延長ラウンドの 3 種類の記述を実装に合わせる）、承認資料と承認ゲート（承認資料の新しい欄の記述を実装に合わせる）、計画の質問と回答（ndf lanes consult と review_decision の回答の記述を実装に合わせる）、実害が残るときの承認の断り（approval-request.md に、未解決の実害の記録で承認を断ることを書く） | 13 |  |
| 確定仕様と用語集 | Task 12 | 5204:7 | 550 | 7 | 判断で足すラウンド（確定仕様の止まったときの流れを実装に合わせる）、承認資料と承認ゲート（承認資料と MVV の記述を実装に合わせる）、計画の質問と回答（オーガナイザーへの質問と回答の記述を実装に合わせる） | 12 |  |
| 工程の続け方 | Task 14 | 5204:7・5204:20・5204:21・5204:22・5204:23・5204:24 | 650 | 6 | 判断で足すラウンド（round の打ち直しが、延長枠切れの欠けへの decide と判断で足すラウンドで回る）、計画の質問と回答（consult の工程の続け方の形が Consult・consult_request と review_decision の回答の受け付けを広げる） | 10 |  |

## 並列と直列

<!-- ndf plan units render が単位のファイルから作る。手で書かない -->

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 準備のリファクタリング、見送りの区分 | 準備のリファクタリング: 見送りの区分、番号の付いた指摘の振り分け、判断の記録、判断の当て方、記録のコメントと結果の出力、承認資料と承認ゲート、実害が残るときの承認の断り<br>見送りの区分: 準備のリファクタリング、計画の質問と回答 | 無し |
| 2 | 番号の付いた指摘の振り分け、計画の質問と回答 | 番号の付いた指摘の振り分け: 準備のリファクタリング、計画の質問と回答<br>計画の質問と回答: 見送りの区分、番号の付いた指摘の振り分け、判断の記録、判断の当て方、判断で足すラウンド、記録のコメントと結果の出力、承認資料と承認ゲート、実害が残るときの承認の断り | 見送りの区分 → 番号の付いた指摘の振り分け: finish_decide.py と journal.py が mvv_decide.py の新しい区分（needs_decision・gate）を読む<br>準備のリファクタリング → 計画の質問と回答: progress/plan/cli.py が上限を超えないよう、分けた後に _consult_parser と consult の 5 つのサブコマンドを足す |
| 3 | 判断の記録 | 判断の記録: 準備のリファクタリング、計画の質問と回答 | 番号の付いた指摘の振り分け → 判断の記録: decisions.current_gaps が欠けの occurrence を読み、cli.py・cli_args.py・引数のスキーマを同じく触る |
| 4 | 判断の当て方 | 判断の当て方: 準備のリファクタリング、計画の質問と回答 | 判断の記録 → 判断の当て方: journal.apply_decision が decisions_decide.Decision と defer_of を使う |
| 5 | 判断で足すラウンド、記録のコメントと結果の出力 | 判断で足すラウンド: 記録のコメントと結果の出力、承認資料と承認ゲート、実害が残るときの承認の断り、計画の質問と回答<br>記録のコメントと結果の出力: 準備のリファクタリング、判断で足すラウンド、計画の質問と回答、工程の続け方 | 準備のリファクタリング → 判断で足すラウンド: drive.py が上限を超えないよう、分けた後に _decided と _carried_head を足す<br>判断の当て方 → 判断で足すラウンド: drive._decided が journal.apply_decision・add_harm・record_tests_skip を呼ぶ<br>判断の当て方 → 記録のコメントと結果の出力: report_decide.py が判断で閉じた行の decision 欄・行 tests・実害の記録を読む |
| 6 | 承認資料と承認ゲート、工程の続け方 | 承認資料と承認ゲート: 準備のリファクタリング、判断で足すラウンド、計画の質問と回答、工程の続け方<br>工程の続け方: 記録のコメントと結果の出力、承認資料と承認ゲート、実害が残るときの承認の断り、手順書とコマンドの説明、確定仕様と用語集 | 記録のコメントと結果の出力 → 承認資料と承認ゲート: units_invoke.py と asking.py が cross-review の結果の outputs.gate_findings を読む<br>判断で足すラウンド → 工程の続け方: round の打ち直しが、延長枠切れの欠けへの decide と判断で足すラウンドで回る<br>計画の質問と回答 → 工程の続け方: consult の工程の続け方の形が Consult・consult_request と review_decision の回答の受け付けを広げる |
| 7 | 実害が残るときの承認の断り、確定仕様と用語集 | 実害が残るときの承認の断り: 準備のリファクタリング、判断で足すラウンド、計画の質問と回答、確定仕様と用語集、工程の続け方<br>確定仕様と用語集: 実害が残るときの承認の断り、手順書とコマンドの説明、工程の続け方 | 承認資料と承認ゲート → 実害が残るときの承認の断り: asking.py の blocking_findings が sprint_gate_findings と valid_findings を使い、同じ asking.py を触る<br>判断で足すラウンド → 確定仕様と用語集: 確定仕様の止まったときの流れを実装に合わせる<br>承認資料と承認ゲート → 確定仕様と用語集: 承認資料と MVV の記述を実装に合わせる<br>計画の質問と回答 → 確定仕様と用語集: オーガナイザーへの質問と回答の記述を実装に合わせる |
| 8 | 手順書とコマンドの説明 | 手順書とコマンドの説明: 確定仕様と用語集、工程の続け方 | 判断で足すラウンド → 手順書とコマンドの説明: decide の手順と延長ラウンドの 3 種類の記述を実装に合わせる<br>承認資料と承認ゲート → 手順書とコマンドの説明: 承認資料の新しい欄の記述を実装に合わせる<br>計画の質問と回答 → 手順書とコマンドの説明: ndf lanes consult と review_decision の回答の記述を実装に合わせる<br>実害が残るときの承認の断り → 手順書とコマンドの説明: approval-request.md に、未解決の実害の記録で承認を断ることを書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | `drive.py` と `progress/plan/cli.py` を責務で分ける（Task 1。単位「準備のリファクタリング」） | `drive.py` は 984 行、`progress/plan/cli.py` は 990 行で、どちらも今回の追加で `ndf check` の行数の上限 1,000 行を超える。`drive.py` を触るのは 12 タスク中 1 タスク（Task 6）だが追加が 100 行を超え、`drive` を読む `tests/domains/crossreview` のテストは 516 件ある。`progress/plan/cli.py` を読むテストは 512 件ある。テストが厚いので、振る舞いを変えない移動をテストの差分 0 件で確かめられる |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `journal.py`・`finish_decide.py` の、判断で閉じた行と番号の付いた指摘を読む分岐。`report_decide.gate_findings` と `progress/gate/asking.valid_findings` の、承認ゲートで見る指摘の種類の扱い | 前者は 2 つの単位（番号の付いた指摘の振り分け・判断の当て方）が同じ関数の近くに分岐を足す。後者は cross-review の側と承認資料の側が同じ項目の種類を別々に読むので、単位をまたいで同じ形の分岐が残りやすい |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `domains/crossreview/cli.py`（939 行）と `progress/units_invoke.py`（969 行）も、追加の見込みでは上限 1,000 行に近い | 実装した単位で `ndf check` を打ち、超えたらその単位の中で責務で分ける（上限に合わせて行を詰めない）。分けた先のファイルは単位の変更内容に理由を書く |
| 単位「番号の付いた指摘の振り分け」をマージした後、判断の経路ができるまでの間、止まった単位のレビューを `decide` で進められない | スプリントブランチの中だけの途中の状態で、利用者へはスプリントのマージまで届かない。単位は依存の順に続けて流す |
| #5198 のマージが遅れる | 最初の単位を流す前に `gh pr view 5198 --json state` でマージ済みかを確かめる。マージ前なら単位を流さず、オーガナイザーへ知らせる（設計書の決定 12）。#5198 が取り込まれた後の行数で、Task 1 の `drive.py`（#5198 で 989 行）と `domains/crossreview/cli.py`（#5198 で 949 行）の分け方を測り直す |
| `needs_user` の古い記録が残る状態ファイル | 知らない値として保留のまま残す（詳細設計書の「見送りの区分」）。Task 2 のテストで縛る |

## 完了の定義
- [ ] 受け入れ条件 1〜24 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] 受け入れ条件 1・9・15・20 は、要求仕様書の「リリース後の確認の計画」のとおりリリースの後にも確かめる
- [ ] `standard` の検証の段階（詳細は `quality-gates`）を通す
