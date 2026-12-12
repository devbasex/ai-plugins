# 振り返り・棚卸し: 成果が GitHub に残ったときだけ工程が終了になるの実装計画（#5281）

受け入れ条件のハッシュ値: #5281=e0865d1822d9

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)。元の Issue は https://github.com/devbasex/ai-plugins/issues/5281 である。受け入れ条件は `5281:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [design.md](./design.md)。詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`。不具合の直しだが、コマンド `ndf records retro-check` と `ndf issues apply --unattended` を足すので、公開インターフェースが変わる。触るファイルも 19 ある。同じスプリントの #5267 と合わせて課題が 2 つあるので、実装計画は省けない

## 修正対象

詳細設計書の「モジュールマップ」の表と、構成要素ごとの関数の仕様からコピーする。関数ごとの入力・返り・異常系は詳細設計書にあるので、ここにはコピーしない。パスは `plugins/ndf/` からの相対である。

| ファイル | 変える中身 |
| --- | --- |
| `contracts/templates/retrospective.json` | ステップを `context` → `work` → `check` にする |
| `contracts/templates/backlog-refinement.json` | ステップを `work` → `apply` にする |
| `contracts/worker/kinds.json` | `retrospective` の `summary`、`backlog-refinement` の `work` と `summary` を変える |
| `src/ndf/progress/run.py` | `_run_step` がプランの工程にも `NDF_MACHINE_ID` と `NDF_STEP_WORK_DIR` を渡す。定数 `WORK_DIR_ENV` を置く |
| `src/ndf/progress/tickets_stage.py` | `first_entered` を新設する |
| `src/ndf/domains/records/retro_check.py`（新設） | `retro_check`・`add_retro_check`・`load_settings`・`closing_mode`・`read_result`・`classify`・`row_findings`・`retro_finding`・`evidence_finding`・`issue_referenced`・`verdict_findings`・`read_states`・`write_context` と型・定数 |
| `src/ndf/domains/records/cli.py` | `_parser` に `retro-check` の登録を 1 行足す |
| `src/ndf/domains/backlog/actions_decide.py` | `target_changes`・`unattended_gate`・`unattended_move`・`milestone_action`・`reschedule_key`・`history_result`・`empty_plan_error`・`undecided` と型 `Wrote`・`Held` を新設し、`journal_key`・`diff`・`after_write`・`Diff` を変える |
| `src/ndf/domains/backlog/actions.py` | `apply_actions`・`reschedule`・`_one` を変え、`recheck_recorded`・`confirm_milestones`・`write_conflicts`・`write_undecided`・`held_items`・`planned_keys`・`Journal.put_verified`・`Journal.put_check`・`Journal.put_decided` を新設する |
| `src/ndf/domains/backlog/issues_gh.py` | `set_milestone` が応答を返す。`issues_by_numbers`・`milestone_events` を新設する |
| `src/ndf/domains/backlog/issues_redmine.py` | `issues_by_numbers`・`version_events` を新設する |
| `src/ndf/domains/backlog/cli.py` | `cmd_apply` が `--unattended` を受け、`--plan` を省けば作業の保存先の計画を読む。`_unattended_outcome`・`_keyless_outcome` を新設する |
| `docs/contracts/commands.md` | `ndf records retro-check` と `ndf issues apply --unattended` の引数と結果を載せる |
| `skills/progress-tracking/SKILL.md`・`skills/retrospective/SKILL.md`・`skills/backlog-refinement/SKILL.md` | 工程のプランでは、閉じるのは振り返りの worker、反映はプランのステップ、残った項目を決めるのは conductor と定める |
| `tests/domains/records/test_retro_check.py`（新設） | `retro-check` の判定と、振り返りのプランのステップの並びを縛る |
| `tests/domains/backlog/test_apply_actions.py`・`tests/domains/backlog/test_issues_cli.py` | `--unattended`・マイルストーンの付与・棚卸しのプランのステップの並びを縛る |

## タスク分解

分け方と順番の理由: 振り返りと棚卸しは互いのコードを呼ばないので、2 つの流れに分ける。どちらの流れも、確かめや反映をするコマンドを先に作り、最後に工程のテンプレートへつなぐ。テンプレートを先に変えると、まだ無いコマンドをプランが呼び、進行中のスプリントの工程が止まるためである。不具合の直しなので、振り返りの流れの最初のタスクは再現のテストから始める。このテストは、worker が投稿しなかった結果で止まることを示す（今は止まらずに終了になる）。棚卸しの流れでは Task 4 を先に置く。反映の対象を絞る規則（Task 4）が、マイルストーンの付与（Task 5）と Redmine の照合（Task 7）のキーの作り方を決めるためである。conductor の決定を照らす処理（Task 6）は、付与の競合（Task 5）も決める項目に含むので、その後に置く。

### Task 1: 振り返りの結果が無ければ止まる確かめのコマンドを置く

- **対象ファイル:** `src/ndf/domains/records/retro_check.py`（新設）、`src/ndf/domains/records/cli.py`、`src/ndf/progress/run.py`、`src/ndf/progress/tickets_stage.py`、`tests/domains/records/test_retro_check.py`（新設）
- **変更内容:** `retro_check`・`add_retro_check`・`load_settings`・`closing_mode`・`read_result` を置く。`closing_mode` は引数 `deploy_skipped`（`load_settings` がステートマシンの工程「デプロイ」の行が飛ばした状態かを読んで渡す）を受け、真なら設定によらず閉じ方の値 `skipped_deploy` を返す。閉じ方の値は `command`・`manual_record`・`bundle`・`skipped_deploy` の 4 つである。型 `Settings`・`Retro` と定数 `RESULT_FILE`・`CONTEXT_FILE` も置く。`records/cli.py` の `_parser` に `retro-check` を登録する。`run._run_step` がプランの工程にも `NDF_MACHINE_ID` と `NDF_STEP_WORK_DIR`（定数 `WORK_DIR_ENV`）を渡す。`tickets_stage.first_entered` を新設する。管理先が Redmine の実行は GitHub を読まずに `ok` を返し、`outputs.retro_url` に結果のファイルの値をコピーする
- **満たす受け入れ条件:** 5281:5
- **進め方:** 再現のテスト → 通す最小の実装 → `first_entered`・`closing_mode`（工程「デプロイ」を飛ばした実行は設定が `production_pr` でも `skipped_deploy` になることを含む）・`load_settings` の境界値と異常のテストを足す → 整理。再現のテストでは、結果のファイルが無い実行と `retro_url` が無い実行が `stopped`（`incomplete`）になる。今はコマンドが無く、工程は worker の `ok` で終了になる

### Task 2: 結果の行と GitHub の状態を突き合わせる

- **対象ファイル:** `src/ndf/domains/records/retro_check.py`、`tests/domains/records/test_retro_check.py`
- **変更内容:** `read_states`・`classify`・`row_findings`・`issue_referenced`・`retro_finding`・`evidence_finding`・`verdict_findings`・`skipped_findings` を足す。`skipped_findings` は、閉じ方が `skipped_deploy` の実行で、`closed`・`not_closed` の Issue を `close-check` と同じ `close_decide.verdict` にかけ直す。入力は、記録の PR から読んだ、`state_machine` がこの実行の ID のリリース後テストの記録（無ければ記録なしで判定する）で、`close_verdict` は使わない。振り返りのコメントは書き手が `hub.viewer()` と同じかで、根拠の記録は `hub.trusts_strict` で確かめる。`verdict_findings` は、`read_with_map` を 1 回呼んだ結果と、読み済みの振り返りのコメントの投稿時刻から `retro_after` を決める。これらは `retro_check` から呼ぶ。型 `IssueState`・`Comment`・`Finding` と定数 `RESULTS`・`RETRO_MARK` も足す。閉じてよいかは `close_decide.close_verdict` と `record_read.read_with_map` を呼び、同じ規則を持たない
- **満たす受け入れ条件:** 5281:1、5281:2、5281:3、5281:4、5281:6
- **進め方:** 設計書の「テスト設計」の 1〜4・6 と「閉じた時期と根拠」「閉じ方の判定」の行を失敗するテストにする → 通す最小の実装 → 整理。GitHub の読み取りは偽の `GitHub` で、呼び出しの回数も確かめる

### Task 3: 振り返りのプランに確かめのステップをつなぐ

- **対象ファイル:** `contracts/templates/retrospective.json`、`contracts/worker/kinds.json`、`src/ndf/domains/records/retro_check.py`、`docs/contracts/commands.md`、`skills/retrospective/SKILL.md`、`skills/progress-tracking/SKILL.md`、`tests/domains/records/test_retro_check.py`
- **変更内容:** `write_context`（`--context`）を足す。テンプレートのステップを `context` → `work` → `check` にし、`kinds.json` の `retrospective` の `summary` を詳細設計書のとおり変える。コマンドのコントラクトと 2 つの手順書に、工程のプランでは振り返りの worker が閉じ、`retro-check` が確かめると書く
- **満たす受け入れ条件:** 5281:1、5281:10
- **進め方:** 2 つのテストを先に書く → テンプレートと定義を変える → 今のテストが通ることを確かめる → 整理。今のテストは `test_a_retrospective_without_a_comment_of_the_pr_is_a_bad_report` である。先に書く 1 つ目は、`ndf route render` で組んだプランが 3 つのステップを順に持つテストである。2 つ目は、Redmine の実行で `retro_gap` が `outputs` にコピーされた `retro_url` を読むテストである

### Task 4: 無人の反映の対象と記録のキーを決める

- **対象ファイル:** `src/ndf/domains/backlog/actions_decide.py`、`src/ndf/domains/backlog/actions.py`、`src/ndf/domains/backlog/cli.py`、`tests/domains/backlog/test_apply_actions.py`、`tests/domains/backlog/test_issues_cli.py`
- **変更内容:** `target_changes`・`unattended_gate`・`unattended_move`・`reschedule_key`・`planned_keys`・`empty_plan_error` と定数 `UNATTENDED_DROPS` を新設する。`reschedule` は `unattended` を受け、関数の中で `unattended_move` で絞り込む。`journal_key` は、反映の対象の `changes` を受けるように変える。`_one`・`apply_actions`・`reschedule` が `unattended` と記録を受ける。`cmd_apply` は `--unattended` を受け、`_unattended_outcome` で結果を組む。`--plan` を省けば作業の保存先の `backlog-plan.json`（定数 `PLAN_FILE`）を読む
- **満たす受け入れ条件:** 5281:7、5281:8、5281:9
- **進め方:** 設計書の「テスト設計」の 8・9・決定 3・「反映の対象の絞り込み」・「記録の契約」の行を失敗するテストにする → 通す最小の実装 → 整理

### Task 5: マイルストーンを付け、付けた後に確かめる

- **対象ファイル:** `src/ndf/domains/backlog/actions_decide.py`、`src/ndf/domains/backlog/actions.py`、`src/ndf/domains/backlog/issues_gh.py`、`tests/domains/backlog/test_apply_actions.py`
- **変更内容:** `Diff.milestone`・`milestone_action`・`history_result` と型 `MilestoneEvent`・`Wrote` を足す。`history_result` は書き手と値と履歴の順序で NDF 自身の付与を 1 つに特定し、特定できなければ `unknown` を返す。`diff`・`after_write` と定数 `CHANGE_KEYS`・`CHANGE_SHAPES` に `milestone` を加える。`set_milestone` が応答を返す。`issues_by_numbers`・`milestone_events` を新設する。`confirm_milestones`・`recheck_recorded`・`write_conflicts`・`Journal.put_verified`・`Journal.put_check` を新設する。`recheck_recorded` は食い違いを見つけた操作キーの行に `changed_since_apply` を残す。型 `Conflict` と定数 `CONFLICTS_FILE` も新設する
- **満たす受け入れ条件:** 5281:7、5281:8
- **進め方:** 設計書の「テスト設計」の行を失敗するテストにする → 通す最小の実装 → 整理。テストにする行は 7・決定 4・「書いた後の確かめ」・「計画の作り直し」（`apply-conflicts.json` の上書きと削除）である。読み直さないことは呼び出しの回数で確かめる

### Task 6: conductor の決定がそろうまで棚卸しを終わらせない

- **対象ファイル:** `src/ndf/domains/backlog/actions_decide.py`、`src/ndf/domains/backlog/actions.py`、`src/ndf/domains/backlog/cli.py`、`tests/domains/backlog/test_apply_actions.py`、`tests/domains/backlog/test_issues_cli.py`
- **変更内容:** 型 `Held` と `undecided`・`held_items`・`write_undecided`・`Journal.put_decided`、定数 `DECIDED_FILE`・`UNDECIDED_FILE` を新設する。`plan_errors` が `decided` の形（`section`・`number` か `title`・`result`・`reason`）を確かめる。`_unattended_outcome` は、決定の無い項目が残れば `backlog-undecided.json` を書いて `incomplete` で止まる。`cmd_apply` は、`decided` を持つ計画の全件が反映されたら記録に要約値を残す。`recheck_recorded` は、conductor が変えた項目をその値と比べる。`milestone_action` が `milestone_from` を受け、競合の行がある Issue だけを戻せるようにする
- **満たす受け入れ条件:** 5281:7、5281:11、5281:12
- **進め方:** 設計書の「テスト設計」の 11・12・決定 3（同じ項目の書き換え）・決定 4 の `milestone_from` を失敗するテストにする → 通す最小の実装 → 整理

### Task 7: Redmine の棚卸しを照合する

- **対象ファイル:** `src/ndf/domains/backlog/issues_redmine.py`、`src/ndf/domains/backlog/cli.py`、`tests/domains/backlog/test_issues_cli.py`
- **変更内容:** `issues_redmine.issues_by_numbers`・`version_events` と `cli._keyless_outcome` を新設し、キーが無い実行は記録だけから結果を組む。今の計画の操作キー（`planned_keys`）ごとに最新の照合の結果を読み、`changed_since_apply` か決定の無い項目が残れば `incomplete` で止まる。`metrics.verified` に `current` と `at_key_run` を書き分ける
- **満たす受け入れ条件:** 5281:7、5281:9
- **進め方:** 設計書の「テスト設計」の「Redmine の棚卸し」「Redmine の確かめた範囲」の行を失敗するテストにする → 通す最小の実装 → 整理

### Task 8: 棚卸しのプランに反映のステップをつなぐ

- **対象ファイル:** `contracts/templates/backlog-refinement.json`、`contracts/worker/kinds.json`、`docs/contracts/commands.md`、`skills/backlog-refinement/SKILL.md`、`tests/domains/backlog/test_issues_cli.py`
- **変更内容:** テンプレートのステップを `work` → `apply` にする。`kinds.json` の `backlog-refinement` の `work` を `修正` に、`summary` を詳細設計書のとおり変える。コマンドのコントラクトに `ndf issues apply [--plan <ファイル>] --unattended` を載せ、手順書に無人の経路の反映と計画の作り直しの規則、残った項目を conductor がまとめて決めて反映し、工程を打ち直す手順を書く。「人の判断待ち」「返す」と書いた今の箇所も、その形に改める
- **満たす受け入れ条件:** 5281:7、5281:9、5281:11、5281:12
- **進め方:** 組んだプランが `work`・`apply` の順に並ぶテストを先に書く → テンプレートと定義を変える → 整理

## レビューの単位

分け方の理由: 見込みの差分が合わせて約 2,350 行で上限の 1,000 行を超えるので、タスクの依存の向きで分ける。振り返りと棚卸しは互いを呼ばないので別の単位にし、並列に流せるようにする。どちらの流れも、「コマンドを作る単位」を先に、「テンプレートへつなぐ単位」を最後に置く。どの単位をマージした後も、スプリントの工程が動くようにするためである。Task 7 と Task 8 は 1 つの単位にまとめる。Redmine のキーが無い実行の扱いがそろってから、無人の反映をテンプレートへつなぐ必要があるためである。テンプレートへつなぐ 2 つの単位は、どちらも `contracts/worker/kinds.json` と `docs/contracts/commands.md` を触る。そのため振り返りの側を先にする。「振り返りの突き合わせ」は、見込みが目安の 400 行を 20 行超えるが、1 つのままにする。6 つの判定の関数が同じ結果の行と GitHub の状態を読み合うので、分けると片方だけでは受け入れ条件を確かめられないためである。行数は追加と削除の和で、数えないパスは無い。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 振り返りの確かめのコマンド | Task 1 | 5281:5 | 320 | 1 | 無し | 3 |  |
| 振り返りの突き合わせ | Task 2 | 5281:1・5281:2・5281:3・5281:4・5281:6 | 420 | 2 | 振り返りの確かめのコマンド（突き合わせの関数を、確かめのコマンドの retro_check と型 Settings・Retro に足す） | 7 |  |
| 振り返りのプランへの接続 | Task 3 | 5281:1・5281:10 | 180 | 3 | 振り返りの突き合わせ（テンプレートが呼ぶ retro-check が、GitHub の状態を突き合わせてから工程を終了にする必要がある） | 10 |  |
| 無人の反映の対象 | Task 4 | 5281:7・5281:8・5281:9 | 380 | 1 | 無し | 4 |  |
| マイルストーンの付与 | Task 5 | 5281:7・5281:8 | 400 | 2 | 無人の反映の対象（付与の記録のキーを、無人の反映の対象の changes から作る journal_key で作る） | 8 |  |
| conductor の決定の照合 | Task 6 | 5281:7・5281:11・5281:12 | 260 | 3 | マイルストーンの付与（付与の競合の記録 milestone_conflict を、conductor が決める項目に含める） | 11 |  |
| Redmine の照合と棚卸しのプランへの接続 | Task 7・8 | 5281:7・5281:9・5281:11・5281:12 | 390 | 4 | conductor の決定の照合（Redmine のキーが無い実行も、決定の無い項目を同じ関数 held_items・undecided で照らす）、振り返りのプランへの接続（同じ contracts/worker/kinds.json と docs/contracts/commands.md を書き足す） | 13 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 振り返りの確かめのコマンド、無人の反映の対象 | 振り返りの確かめのコマンド: 一覧の退行テストと本文の読み元（#5267）、承認の記録の読み手（#5267）、追加の設計の質問と回答（#5267）、追加の取り込み（#5267）、取り込みの後処理と知らせ（#5267）、一覧の作り直しと完了の照合（#5267）、無人の反映の対象、マイルストーンの付与、conductor の決定の照合<br>無人の反映の対象: 一覧の退行テストと本文の読み元（#5267）、承認の記録の読み手（#5267）、追加の設計の質問と回答（#5267）、追加の取り込み（#5267）、取り込みの後処理と知らせ（#5267）、一覧の作り直しと完了の照合（#5267）、振り返りの確かめのコマンド、振り返りの突き合わせ、振り返りのプランへの接続 | 無し |
| 2 | 振り返りの突き合わせ、マイルストーンの付与 | 振り返りの突き合わせ: 一覧の退行テストと本文の読み元（#5267）、承認の記録の読み手（#5267）、追加の設計の質問と回答（#5267）、追加の取り込み（#5267）、取り込みの後処理と知らせ（#5267）、一覧の作り直しと完了の照合（#5267）、無人の反映の対象、マイルストーンの付与、conductor の決定の照合<br>マイルストーンの付与: 一覧の退行テストと本文の読み元（#5267）、承認の記録の読み手（#5267）、追加の設計の質問と回答（#5267）、追加の取り込み（#5267）、取り込みの後処理と知らせ（#5267）、一覧の作り直しと完了の照合（#5267）、振り返りの確かめのコマンド、振り返りの突き合わせ、振り返りのプランへの接続 | 振り返りの確かめのコマンド → 振り返りの突き合わせ: 突き合わせの関数を、確かめのコマンドの retro_check と型 Settings・Retro に足す<br>無人の反映の対象 → マイルストーンの付与: 付与の記録のキーを、無人の反映の対象の changes から作る journal_key で作る |
| 3 | 振り返りのプランへの接続、conductor の決定の照合 | 振り返りのプランへの接続: 一覧の退行テストと本文の読み元（#5267）、承認の記録の読み手（#5267）、追加の設計の質問と回答（#5267）、追加の取り込み（#5267）、取り込みの後処理と知らせ（#5267）、一覧の作り直しと完了の照合（#5267）、無人の反映の対象、マイルストーンの付与、conductor の決定の照合<br>conductor の決定の照合: 一覧の退行テストと本文の読み元（#5267）、承認の記録の読み手（#5267）、追加の設計の質問と回答（#5267）、追加の取り込み（#5267）、取り込みの後処理と知らせ（#5267）、一覧の作り直しと完了の照合（#5267）、振り返りの確かめのコマンド、振り返りの突き合わせ、振り返りのプランへの接続 | 振り返りの突き合わせ → 振り返りのプランへの接続: テンプレートが呼ぶ retro-check が、GitHub の状態を突き合わせてから工程を終了にする必要がある<br>マイルストーンの付与 → conductor の決定の照合: 付与の競合の記録 milestone_conflict を、conductor が決める項目に含める |
| 4 | Redmine の照合と棚卸しのプランへの接続 | Redmine の照合と棚卸しのプランへの接続: 一覧の退行テストと本文の読み元（#5267）、承認の記録の読み手（#5267）、追加の設計の質問と回答（#5267）、追加の取り込み（#5267）、取り込みの後処理と知らせ（#5267）、一覧の作り直しと完了の照合（#5267） | conductor の決定の照合 → Redmine の照合と棚卸しのプランへの接続: Redmine のキーが無い実行も、決定の無い項目を同じ関数 held_items・undecided で照らす<br>振り返りのプランへの接続 → Redmine の照合と棚卸しのプランへの接続: 同じ contracts/worker/kinds.json と docs/contracts/commands.md を書き足す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 測った値: 触る既存のファイルで最も大きいのは `src/ndf/progress/run.py` の 983 行と `src/ndf/domains/records/cli.py` の 866 行で、どちらも登録や環境変数を足すだけである。判定の本体は新設の `retro_check.py` に置く。同じファイルを触るタスクの割合は、最も多い `actions_decide.py`・`actions.py` で 8 タスク中 3 つ。棚卸しのテストは `test_apply_actions.py` に 15 件、`test_issues_cli.py` に 33 件ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | (1) `retro_check.read_states` と `issues_gh.issues_by_numbers` の、番号を指定して Issue を `gh api graphql` でまとめて読む問い合わせの組み立て。(2) `src/ndf/progress/run.py`・`docs/contracts/commands.md`・`skills/progress-tracking/SKILL.md` は #5267 の単位も触る | (1) は詳細設計で `records` から `backlog` の非公開の関数を呼ぶ依存を増やさないために分けた。同じ形の処理が 2 つになるので、共有の置き場を `cross-refactoring` の候補にする。(2) は 2 つの課題の単位が別々に書き足すので、まとめて読み直す |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `src/ndf/progress/run.py` は 983 行で、#5267 の単位も呼び出しを足す。両方を合わせると 1,000 行を超えるおそれがある | この課題の変更は `_run_step` の環境変数の数行にとどめる。超えるときは、環境変数を組む部分を同じ単位の中で関数に分けて別のモジュールへ移す |
| テンプレートの変更は、スプリントを作った時点のコピーで進む進行中のスプリントには効かない | 設計書の決定 5 のとおり、ステップはプランのテンプレートに置き、工程の定義は変えない。テンプレートの単位は最後にマージする |

## 完了の定義

- [ ] 受け入れ条件（5281:1〜12）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 単位ごとの PR で、範囲のテストと `bash scripts/check-lint.sh`・`python3 scripts/check-skill-frontmatter.py` が通っている
- [ ] スプリントの終わりに、全体のテストと `ndf check` が通っている
