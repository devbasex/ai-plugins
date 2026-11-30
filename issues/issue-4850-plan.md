# 4850: cross-review のレビューを決まった回数で終え、終えた時点で関連するテストを成功させる

受け入れ条件のハッシュ値: #4850=9be8ee9049f3

## 関連リンク

- 要求仕様: [issue-4850-requirements.md](./issue-4850-requirements.md)（課題は https://github.com/devbasex/ai-plugins/issues/4850 ）。この計画が扱うのは受け入れ条件 1〜20 で、21〜35 は後のスプリントで扱う
- 設計書: [issue-4850-design.md](./issue-4850-design.md)。決定・不変条件（I1〜I7）・テスト設計はこの文書を引く
- 詳細設計書: [issue-4850-design-detail.md](./issue-4850-design-detail.md)。関数の仕様・異常系・単体テストの観点はこの文書を引く
- モード: `standard`（公開インタフェースが変わる機能追加。要求仕様の「影響」の表による）

## 修正対象

詳細設計書の「地図」から引き写した。パスの起点は、断りが無ければ `plugins/ndf/src/ndf/domains/crossreview/` である。`*` は新設を表す。関数ごとの中身は詳細設計書の各節にある。

地図に無いファイルを 2 つ足す。`drive_mvv.py` と `cli_report.py` は、Task 1 で作る移し先である。`drive.py`（902 行）と `cli.py`（998 行）を、ファイルの上限（`plugins/ndf/src/ndf/checks/rules.json` の `max_lines` 1,000 行）の内に収めるためである。移すのは設計が触らない関数の群なので、詳細設計書の関数の仕様は変わらない。ただし `_post_report`・`_publish`・`_file_leftovers` は Task 1 の後は `cli_report.py` にあり、Task 3 はそこで変える。

| ファイル | 変える中身 | Task |
| --- | --- | --- |
| `drive.py`、`drive_mvv.py` *、`cli.py`、`cli_report.py` * | 設計が触らない関数の群を移す（振る舞いは変えない） | 1 |
| `plugins/ndf/src/ndf/testing/related.py` *、`testing/means.py`、`domains/crossrefactor/tests_decide.py`、`domains/crossrefactor/scope.py` | 関連するテストの選び方を cross-review と cross-refactoring の共用にする | 2 |
| `store.py`、`cli.py`、`cli_report.py`、`settings.py`、`contracts/domains/locations.json`、`contracts/limits/cross-review.state-lock.json` * | 状態の保存先の決定・ロック・読み書きと、読めない状態の退避 | 3 |
| `round_tests.py` *、`contracts/limits/test-run.test.json`、`contracts/limits/cross-review.test-fix-attempts.json` * | 関連するテストを選んで実行する部品 | 4 |
| `drive.py`、`finish_decide.py`、`fixer.py`、`criteria_decide.py`、`scope_decide.py`、`report_decide.py`、`contracts/data/review-criteria.json`、`contracts/schemas/io/cross-review.result.schema.json` | ラウンドにテストとその修正を組み込み、`test_failed` で終える | 5 |
| `round_ci.py` *、`cli.py`、`drive.py`、`fixer.py`、`criteria_decide.py`、`contracts/data/review-criteria.json` | ラウンドの始めの CI の失敗の読み取り | 6 |
| `rounds_decide.py` *、`drive.py`、`contracts/limits/cross-review.extension-rounds.json` * | 通常ラウンドと延長ラウンドの数え方・予備延長枠と変更要求の回数・再開 | 7 |
| `drive.py`、`rounds_decide.py`、`finish_decide.py`、`fixer.py`、`criteria_decide.py`、`scope_decide.py`、`round_scope.py`、`report_decide.py`、`cli.py`、`contracts/data/review-criteria.json`、`contracts/schemas/io/cross-review.result.schema.json` | 責了（`signed_off`）と、その記録 | 8 |
| `store.py`、`rounds_decide.py`、`cli.py`、`contracts/limits/cross-review.state-keep-days.json` * | 11.0.54 までの状態の移行と、古い保存先の掃除 | 9 |
| `plugins/ndf/contracts/templates/impl.json`、`plugins/ndf/src/ndf/core/route/launch_scripts.py`、`plugins/ndf/src/ndf/progress/plan_runs.py` | 差分のレビューのステップと `--state-dir` を外し、工程の世代を変更要求の回数として渡す | 10 |
| `changes.py`、`reviewing.py`、`drive.py`、`round_scope.py`、`journal.py`、`leftover_decide.py` | マージ先のマージで入った変更を差分から差し引く | 11 |
| `journal.py`、`reviewing.py`、`seats.py` | 未解決の指摘の確かめ直し | 12 |
| `changes.py`、`journal.py`、`drive.py`、`report_decide.py` | 新しい指摘の出所の記録 | 13 |
| `plugins/ndf/skills/cross-review/SKILL.md`、`plugins/ndf/skills/cross-review/docs/01-state-and-review.md`・`02-fix-and-rotation.md`、`docs/glossary/glossary.json`・`ndf-cross-review.md`、`docs/glossary.md` | 手順書と用語集 | 14 |
| `plugins/ndf/contracts/templates/impl.json`、`plugins/ndf/contracts/templates/design.json` | レビューの前にマージ先のマージと CI の待ちを置く（設計書の点 5 で範囲に入れると決まったときだけ） | 15 |

## タスク分解

どのタスクにも当たる決まりは次のとおりである。

- テストは設計書の「テスト設計」と詳細設計書の「単体テストの観点」から書く。テストのパスは `plugins/ndf/tests/` の下である。地図に無い既存のテストファイルは、変える関数の観点を足すために触る
- 引数・結果 JSON を変えるタスクは、同じタスクで `plugins/ndf/contracts/schemas/io/` の対応するスキーマを直す。あわせて、`ndf check --write-spec` で `plugins/ndf/docs/contracts/commands.md` を作り直す。保存先を足すタスクは、同じタスクで `plugins/ndf/docs/contracts/files.md` を直す
- 1 ファイルの上限は 1,000 行、関数の上限は 60 行（`plugins/ndf/src/ndf/checks/rules.json`）である
- 各タスクの終わりに、変えた範囲のテストと `ndf check` を通す
- 最初のタスクは、変更の種類（機能追加）に従って、今の振る舞いを縛る退行テストから始める。Task 1 は振る舞いを変えないので、既存のテストが変わらずに通ることで確かめる

### Task 1: drive と cli から設計が触らない群を別のモジュールへ移す

- **対象ファイル:** `drive.py`、`drive_mvv.py`（新設）、`cli.py`、`cli_report.py`（新設）、テスト `domains/crossreview/test_crossreview_review.py`・`test_crossreview_citations.py`
- **変更内容:** `drive.py` から、最後の HEAD で MVV の根拠を確かめる群（`_mvv_checked`・`_final_head`・`_FinalCheck`・`_check_final_head`・`_check_sent`・`_check_unsent`・`_record_mvv`・`_mvv_results`、約 130 行）を `drive_mvv.py` へ移す。`cli.py` から、記録のコメントを公開する群（`ReportFailed`・`Filer`・`_mvv_notices`・`_require_target`・`_post_report`・`_filing_target`・`_file_leftovers`・`_publish`・`_main_of_cwd`、約 150 行）を `cli_report.py` へ移す。中身は変えない。テストが `drive._check_final_head`・`cli._post_report`・`cli.ReportFailed` を直接指す 5 か所は、移した先を指すように直す
- **満たす受け入れ条件:** 無し（Task 3 以降が足す関数を、ファイルの上限の内に入れるための準備）
- **進め方:** テスト駆動を適用しない。振る舞いを変えないので、`plugins/ndf/tests/domains/crossreview/` の既存のテスト（714 件）が、参照先の書き換えのほかは変えずに通ることで確かめる

### Task 2: 関連するテストの選び方を共用の部品へ移す

- **対象ファイル:** `plugins/ndf/src/ndf/testing/related.py`（新設）、`testing/means.py`、`domains/crossrefactor/tests_decide.py`、`domains/crossrefactor/scope.py`、テスト `testing/test_related.py`（新設）・`testing/test_means.py`・`domains/crossrefactor/test_scope_tests.py`
- **変更内容:** 詳細設計書の「関連するテストの選び方」のとおり、`tests_decide.py` の選び方の本体と `scope.py` の `tests_for_change` の本体を `related.py` へ移す。`means._digest` を `suites_digest` へ改名して公開する
- **満たす受け入れ条件:** 15（同じ差分から同じテストのファイルが選ばれる部分）
- **進め方:** 退行テスト（cross-refactoring の今の選び方を縛る）→ 移す → 整理

### Task 3: 状態を PR ごとの保存先に置き、入り口でロックを取る

- **対象ファイル:** `store.py`、`cli.py`、`cli_report.py`、`settings.py`、`contracts/domains/locations.json`、`contracts/limits/cross-review.state-lock.json`（新設）、`contracts/schemas/io/cross-review.args.schema.json`、`docs/contracts/commands.md`・`files.md`、テスト `test_crossreview_store.py`・`test_crossreview_ready.py`・`test_crossreview_run.py`
- **変更内容:** 詳細設計書の「保存先の決定」の `store` の関数（`migrate_legacy`・`sweep` を除く）と `cli` の `_layout`・`_state_session`・入り口の変更、`settings.outside_checkout` を作る。進みを復元できない状態ファイルは退避して 1 ラウンド目から始め、理由を `warnings` に載せる（決定 12）。`--state-dir` を必須から外すが、渡されたときはその値を使う
- **満たす受け入れ条件:** 10（退避と `warnings`。移行の部分は Task 9）。不変条件 I1・I5・I6
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 4: ラウンドの関連するテストを選んで実行する部品を作る

- **対象ファイル:** `round_tests.py`（新設）、`contracts/limits/test-run.test.json`、`contracts/limits/cross-review.test-fix-attempts.json`（新設）、テスト `test_crossreview_round_tests.py`（新設）
- **変更内容:** 詳細設計書の「ラウンドのテスト」の関数を作る。`drive` からはまだ呼ばない。実行は Protocol（`TestRun`）の差し替えで確かめ、本物のテストのコマンドは起動しない
- **満たす受け入れ条件:** 14・15
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 5: ラウンドを「レビュー → 修正 → テストとその修正」にし、テストの失敗で終える

- **対象ファイル:** `drive.py`、`finish_decide.py`、`fixer.py`、`criteria_decide.py`、`scope_decide.py`、`report_decide.py`、`contracts/data/review-criteria.json`、`contracts/schemas/io/cross-review.result.schema.json`、テスト `test_crossreview_limits.py`・`test_crossreview_finish.py`・`test_crossreview_criteria.py`・`test_crossreview_fixer_sessions.py`
- **変更内容:** `drive._round_tests`・`_tests_resume` で修正の後に `round_tests.run_round_tests` を呼び、テストが成功するまで次のラウンドの相手役を起動しない。`finish_decide` に `TEST_FAILED` を足す。修正担当への定型文は `fixer_ci_only` を `fixer_tests_by_run` に置き換え、`fixer_failure_lines` と `fixer_test_failed` を足す。前回の結果を返す条件に、テストの記録を足す（`scope_decide.reusable_record`）。結果 JSON の `items` の `kind` に `test` を足す
- **満たす受け入れ条件:** 12・13・14・20。不変条件 I3
- **進め方:** 退行テスト（条件 20 の既存のテスト `test_issue_2468_2_a_round_without_findings_converges_whatever_the_reviewers_verdict_says` が通り続けること）→ 失敗するテスト → 通す最小実装 → 整理

### Task 6: ラウンドの始めに CI の失敗を読み、修正担当へ渡す

- **対象ファイル:** `round_ci.py`（新設）、`cli.py`、`drive.py`、`fixer.py`、`criteria_decide.py`、`contracts/data/review-criteria.json`、テスト `test_crossreview_round_ci.py`（新設）・`test_crossreview_criteria.py`
- **変更内容:** 詳細設計書の「CI の失敗の読み取り」の関数を作り、`drive` のラウンドの始めで 1 回呼ぶ。CI が実行中なら待たない。修正担当への定型文に `fixer_ci_failed` を足す
- **満たす受け入れ条件:** 16
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 7: ラウンドを PR を通して通常ラウンドと延長ラウンドで数え、掛け直しは延長ラウンドを 1 つ足す

- **対象ファイル:** `rounds_decide.py`（新設）、`drive.py`、`contracts/limits/cross-review.extension-rounds.json`（新設）、テスト `test_crossreview_rounds.py`（新設）・`test_crossreview_max_rounds.py`・`test_crossreview_resume.py`・`test_crossreview_scope.py`
- **変更内容:** `rounds_decide` の `plan`・`next_slot`・`critical_like`・`pre_fix`・`ending`・`tests_resume` を作り、`drive` の `drive`・`_start`・`_drive_rounds`・`_round`・`_round_record`・`_save`・`_keeping`・`_ingest_pending` を、PR を通した通常ラウンドと延長ラウンドの数で回す形にする（決定 2・4）。通常ラウンドは `--max-rounds` まで、延長ラウンドは予備延長枠（上限の宣言 `cross-review.extension-rounds` の 2 に、`--gate-rejections` と状態の `gate_rejections` の大きいほうを足した数）まで回す。終わった後の掛け直しと変更要求の後の掛け直しは延長ラウンドを 1 つ足し、通常ラウンドの途中で止まった後の再開は通常ラウンドの残り（残らなければ延長ラウンド）を回し、延長ラウンドの途中で止まった後の再開は、止まった延長ラウンドの `extended` を引き継いで延長ラウンドを 1 つ足す。予備延長枠が残らないときは、修正担当を起動せずに人へ戻す。`cli._run_parser` に `--gate-rejections` を足す
- **満たす受け入れ条件:** 1・2・3・4・9。不変条件 I2
- **進め方:** 失敗するテスト（`rounds_decide` は判定の表どおりに単体テストで縛る）→ 通す最小実装 → 整理

### Task 8: 最後のラウンドで critical の無い修正を責了で終える

- **対象ファイル:** `drive.py`、`rounds_decide.py`、`finish_decide.py`、`fixer.py`、`criteria_decide.py`、`scope_decide.py`、`round_scope.py`、`report_decide.py`、`cli.py`、`contracts/data/review-criteria.json`、`contracts/schemas/io/cross-review.result.schema.json`、テスト `test_crossreview_finish.py`・`test_crossreview_report.py`・`test_crossreview_prior.py`・`test_crossreview_outputs.py`
- **変更内容:** `drive._sign_off`・`_fix_required`・`_reusable`・`_verdict` で、最後のラウンドの修正の前の判定が major だけのときに責了で終える（決定 3）。`finish_decide` に `SIGNED_OFF` を足し、修正担当の結果の `self_review` を `fixer.take_fix` で読む。差分の起点に責了としたコミットを含める（`round_scope.start_of`）。記録のコメントと結果 JSON に責了とテストを載せる（`report_decide.result_outputs`・`comment`・`_round_rows`・`final_of`、`cli._emit_verdict`）
- **満たす受け入れ条件:** 5・6・7・8・20。不変条件 I4
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 9: 11.0.54 までの状態を新しい保存先へ移し、古い保存先を掃除する

- **対象ファイル:** `store.py`、`rounds_decide.py`、`cli.py`、`contracts/limits/cross-review.state-keep-days.json`（新設）、テスト `test_crossreview_store.py`・`test_crossreview_resume.py`
- **変更内容:** `store.migrate_legacy`・`sweep` と `rounds_decide.normalize_legacy` を作り、`cmd_run` の始めで呼ぶ（決定 13）。11.0.54 の置き場（プランの作業場所の下）の状態を新しい保存先へ一度だけ写す
- **満たす受け入れ条件:** 10（移行の部分）。不変条件 I6（掃除とロック）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 10: 実装のプランから差分のレビューのステップと --state-dir を外し、変更要求の回数を渡す

- **対象ファイル:** `plugins/ndf/contracts/templates/impl.json`、`plugins/ndf/src/ndf/core/route/launch_scripts.py`、`plugins/ndf/src/ndf/progress/plan_runs.py`、テスト `route/test_templates.py`・`route/test_flows.py`・`progress/test_units_invoke.py`・`progress/test_invoke.py`
- **変更内容:** 詳細設計書の「プランのテンプレート」のとおり、`review` のステップが成功したときだけ未解決のフラグを消し、`review-delta`・`mark-delta-unresolved` を削除する（決定 11）。`review_command` は `--state-dir` を渡さず、`plan_runs` が渡す工程の世代を `--gate-rejections` で渡す（決定 4）
- **満たす受け入れ条件:** 3・7・19（未解決のフラグの部分）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 11: 2 ラウンド目以降の差分からマージ先のマージで入った変更を差し引く

- **対象ファイル:** `changes.py`、`reviewing.py`、`drive.py`、`round_scope.py`、`journal.py`、`leftover_decide.py`、テスト `test_crossreview_follow_base.py`・`test_crossreview_ranges.py`・`test_crossreview_leftover.py`
- **変更内容:** `changes.merged_since`・`attribution` を作り、`since_diff`・`since_files`・`_pr_paths`・`_added_paths` を削除する（決定 8）。`reviewing.write_since_diff`・`round_scope.read_since`・`drive._round_ranges`・`_round_diffs` を新しい差分に切り替える。マージ先の変更だけを指す指摘と帰属を判定できない塊の指摘は、`journal.park_merged` と `leftover_decide._parked_reason` で直さずに残した指摘にする
- **満たす受け入れ条件:** 17・18
- **進め方:** 失敗するテスト（マージ先をマージした履歴を作って確かめる）→ 通す最小実装 → 整理

### Task 12: 未解決の指摘を相手役に確かめ直させ、全席が直したと答えた指摘を閉じる

- **対象ファイル:** `journal.py`、`reviewing.py`、`seats.py`、テスト `test_crossreview_journal.py`・`test_crossreview_review.py`・`test_crossreview_seats.py`
- **変更内容:** 詳細設計書の「未解決の指摘の確かめ直し」の関数を作る（決定 9）。相手役への指示に確かめ直しの指摘を足し、必要な全席が今の HEAD で `resolved` に挙げた指摘だけを「直した」にする
- **満たす受け入れ条件:** 19。不変条件 I7
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 13: 新しい指摘の出所を 4 つに分けて記録する

- **対象ファイル:** `changes.py`、`journal.py`、`drive.py`、`report_decide.py`、テスト `test_crossreview_journal.py`・`test_crossreview_report.py`
- **変更内容:** `changes.blame_lines`・`journal.mark_origins`・`drive._origins`・`_record_fixes` を作り、新しい指摘の出所（`fix`・`change`・`earlier`・`unknown`）を指摘の行とラウンドの記録に書く（決定 10）
- **満たす受け入れ条件:** 11
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 15: レビューの前にマージ先のマージと CI の待ちを置く（決定 14 を範囲に入れると決まったとき）

- **対象ファイル:** `plugins/ndf/contracts/templates/impl.json`、`plugins/ndf/contracts/templates/design.json`、テスト `route/test_templates.py`・`route/test_flows.py`
- **変更内容:** 設計書の決定 14 のとおり、`review` の前に、マージ先が進んでいればマージするステップ（`base-sync`）と `ci` の待ちを置き、`ci` が失敗すれば `review` へ進まずに `ci-fix` が直す。レビューの後の `conflict-check`・`ci` は残す。設計書の点 5 で別の Issue に分けると決まったときは、この Task を計画から外し、その Issue を起票する
- **満たす受け入れ条件:** 無し（条件 3 の掛け直しを減らす。効果は条件 35 で測る）
- **進め方:** 失敗するテスト（プランを流す差し替えで、`review` の前に `ci` が走ることを確かめる）→ 通す最小実装 → 整理

### Task 14: 手順書と用語集を新しい振る舞いに合わせる

- **対象ファイル:** `plugins/ndf/skills/cross-review/SKILL.md`、`plugins/ndf/skills/cross-review/docs/01-state-and-review.md`・`02-fix-and-rotation.md`、`docs/glossary/glossary.json`・`docs/glossary/ndf-cross-review.md`
- **変更内容:** 保存先・通常ラウンドと延長ラウンド・責了・巻き直しの打ち直しの手順を書き直し、設計書の「用語」の語（責了・通常ラウンド・延長ラウンド・関連するテスト・予備延長枠・ラウンドを足す）を用語集へ反映する。用語集は設計の PR で `docs/glossary/glossary.json` に先に足してあるので、確定した出典（`source`）へ書き換える
- **満たす受け入れ条件:** 無し（手順書の記述）
- **進め方:** テスト駆動を適用しない（文書の変更）。手順書に書くコマンドは、書く前に実行して結果を確かめる。`ndf check` を通す

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| プレリファクタリング | Task 1 | 無し | 600 | 1 | 無し | 1 |  |
| テストの選び方の共用 | Task 2 | 4850:15 | 450 | 1 | 無し | 2 |  |
| 保存先とロック | Task 3 | 4850:10 | 850 | 2 | プレリファクタリング（cli.py を上限の 1,000 行の内に収めるため、記録の公開の群を cli_report.py へ移した後で関数を足す） | 3 |  |
| テストの部品 | Task 4 | 4850:14・4850:15 | 650 | 2 | テストの選び方の共用（round_tests が ndf.testing.related と means.suites_digest を使う） | 4 |  |
| ラウンドのテスト | Task 5 | 4850:12・4850:13・4850:14・4850:20 | 750 | 3 | テストの部品（drive が round_tests.run_round_tests を呼ぶ）、プレリファクタリング（drive.py を上限の 1,000 行の内に収めるため、MVV の確かめの群を drive_mvv.py へ移した後で関数を足す） | 5 |  |
| CI の失敗の読み取り | Task 6 | 4850:16 | 500 | 4 | ラウンドのテスト（drive.py・fixer.py・criteria_decide.py・review-criteria.json を同じく触り、修正担当への指示のテストの行に CI の行を足す）、保存先とロック（cli.py の _github_hub を同じく触る） | 6 |  |
| ラウンドの計画 | Task 7 | 4850:1・4850:2・4850:3・4850:4・4850:9 | 900 | 5 | 保存先とロック（掛け直しの延長ラウンドが store.open_state で PR ごとの状態を読む）、CI の失敗の読み取り（drive.py の _drive_rounds と _round を同じく触る） | 7 |  |
| 責了 | Task 8 | 4850:5・4850:6・4850:7・4850:8・4850:20 | 900 | 6 | ラウンドの計画（責了の判定が rounds_decide の最後のラウンドと pre_fix を使う） | 8 |  |
| 移行と掃除 | Task 9 | 4850:10 | 550 | 7 | 責了（rounds_decide.py と cli.py を同じく触り、移したラウンドを normalize_legacy で今の形にする） | 9 |  |
| プランのテンプレート | Task 10 | 4850:3・4850:7・4850:19 | 250 | 8 | 移行と掃除（--state-dir を外すと 11.0.54 の置き場の状態を読まなくなるので、移行を先に入れる） | 11 |  |
| マージ先の差し引き | Task 11 | 4850:17・4850:18 | 850 | 7 | 責了（drive.py と round_scope.py を同じく触り、差分の起点に責了としたコミットを含めた後で差分の作り方を変える） | 10 |  |
| 確かめ直し | Task 12 | 4850:19 | 550 | 8 | マージ先の差し引き（reviewing.py と journal.py を同じく触る） | 12 |  |
| 指摘の出所 | Task 13 | 4850:11 | 500 | 9 | 確かめ直し（journal.py を同じく触り、出所が changes.attribution を使う） | 13 |  |
| 工程の順 | Task 15 | 無し | 300 | 9 | プランのテンプレート（impl.json を同じく触り、差分のレビューのステップを外した後でレビューの前のステップを足す） | 14 |  |
| 手順書と用語集 | Task 14 | 無し | 350 | 10 | プランのテンプレート（手順書が新しいプランのステップを説明する）、指摘の出所（手順書が出所の記録を説明する）、工程の順（手順書がレビューの前のマージ先のマージと CI の待ちを説明する） | 15 |  |

受け入れ条件 21〜35 は後のスプリントで扱うため、どの単位にも入れない。

単位の外: #4850:21（リリース後、リリース後テスト）

単位の外: #4850:22（リリース後、リリース後テスト）

単位の外: #4850:23（リリース後、リリース後テスト）

単位の外: #4850:24（リリース後、リリース後テスト）

単位の外: #4850:25（リリース後、リリース後テスト）

単位の外: #4850:26（リリース後、リリース後テスト）

単位の外: #4850:27（リリース後、リリース後テスト）

単位の外: #4850:28（リリース後、リリース後テスト）

単位の外: #4850:29（リリース後、リリース後テスト）

単位の外: #4850:30（リリース後、リリース後テスト）

単位の外: #4850:31（リリース後、リリース後テスト）

単位の外: #4850:32（リリース後、リリース後テスト）

単位の外: #4850:33（リリース後、リリース後テスト）

単位の外: #4850:34（リリース後、リリース後テスト）

単位の外: #4850:35（リリース後、リリース後テスト）

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | プレリファクタリング、テストの選び方の共用 | プレリファクタリング: テストの選び方の共用、テストの部品<br>テストの選び方の共用: プレリファクタリング、保存先とロック | 無し |
| 2 | 保存先とロック、テストの部品 | 保存先とロック: テストの選び方の共用、テストの部品、ラウンドのテスト<br>テストの部品: プレリファクタリング、保存先とロック | プレリファクタリング → 保存先とロック: cli.py を上限の 1,000 行の内に収めるため、記録の公開の群を cli_report.py へ移した後で関数を足す<br>テストの選び方の共用 → テストの部品: round_tests が ndf.testing.related と means.suites_digest を使う |
| 3 | ラウンドのテスト | ラウンドのテスト: 保存先とロック | テストの部品 → ラウンドのテスト: drive が round_tests.run_round_tests を呼ぶ<br>プレリファクタリング → ラウンドのテスト: drive.py を上限の 1,000 行の内に収めるため、MVV の確かめの群を drive_mvv.py へ移した後で関数を足す |
| 4 | CI の失敗の読み取り | CI の失敗の読み取り: 無し | ラウンドのテスト → CI の失敗の読み取り: drive.py・fixer.py・criteria_decide.py・review-criteria.json を同じく触り、修正担当への指示のテストの行に CI の行を足す<br>保存先とロック → CI の失敗の読み取り: cli.py の _github_hub を同じく触る |
| 5 | ラウンドの計画 | ラウンドの計画: 無し | 保存先とロック → ラウンドの計画: 掛け直しの延長ラウンドが store.open_state で PR ごとの状態を読む<br>CI の失敗の読み取り → ラウンドの計画: drive.py の _drive_rounds と _round を同じく触る |
| 6 | 責了 | 責了: 無し | ラウンドの計画 → 責了: 責了の判定が rounds_decide の最後のラウンドと pre_fix を使う |
| 7 | 移行と掃除、マージ先の差し引き | 移行と掃除: マージ先の差し引き、確かめ直し、指摘の出所<br>マージ先の差し引き: 移行と掃除、プランのテンプレート、工程の順 | 責了 → 移行と掃除: rounds_decide.py と cli.py を同じく触り、移したラウンドを normalize_legacy で今の形にする<br>責了 → マージ先の差し引き: drive.py と round_scope.py を同じく触り、差分の起点に責了としたコミットを含めた後で差分の作り方を変える |
| 8 | プランのテンプレート、確かめ直し | プランのテンプレート: マージ先の差し引き、確かめ直し、指摘の出所<br>確かめ直し: 移行と掃除、プランのテンプレート、工程の順 | 移行と掃除 → プランのテンプレート: --state-dir を外すと 11.0.54 の置き場の状態を読まなくなるので、移行を先に入れる<br>マージ先の差し引き → 確かめ直し: reviewing.py と journal.py を同じく触る |
| 9 | 指摘の出所、工程の順 | 指摘の出所: 移行と掃除、プランのテンプレート、工程の順<br>工程の順: マージ先の差し引き、確かめ直し、指摘の出所 | 確かめ直し → 指摘の出所: journal.py を同じく触り、出所が changes.attribution を使う<br>プランのテンプレート → 工程の順: impl.json を同じく触り、差分のレビューのステップを外した後でレビューの前のステップを足す |
| 10 | 手順書と用語集 | 手順書と用語集: 無し | プランのテンプレート → 手順書と用語集: 手順書が新しいプランのステップを説明する<br>指摘の出所 → 手順書と用語集: 手順書が出所の記録を説明する<br>工程の順 → 手順書と用語集: 手順書がレビューの前のマージ先のマージと CI の待ちを説明する |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | `drive.py` の MVV の確かめの群を `drive_mvv.py` へ、`cli.py` の記録の公開の群を `cli_report.py` へ移す（Task 1） | `cli.py` は 998 行、`drive.py` は 902 行で上限は 1,000 行。15 タスク中 6 つが `drive.py` を、5 つが `cli.py` を触り、関数を足すと上限を超える。テストは `tests/domains/crossreview/` に 714 件ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | 修正担当への指示の定型文の組み立て（`criteria_decide.py`・`review-criteria.json`）と、`journal.py` の指摘の行の更新 | 定型文は Task 5・6・8 が、`journal.py` は Task 11・12・13 が、別々の単位で足すので、同じ形の処理が重なりやすい |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 設計の承認で、承認する人が推奨の案と違う案か、要求仕様の読み替えの切り替え先を選ぶ（設計書の「設計の承認で確かめること」） | 点 1・2 は Task 7・8、点 4 は Task 10、テストを実行する者の点は Task 5・8 の中身が変わる。単位の分け方と依存は変えずに、その単位の変更内容だけを選ばれた案に合わせる。点 5 で別の Issue に分けると決まったときは Task 15 を外す |
| 見込みの行数が 1,000 行を超える（Task 7・8 は 900 行の見込み） | 超えそうになったら、単位の中のタスクの依存の向きで分ける案を `ndf plan units check` の `split` から選び、承認を取り直す |
| 後のスプリント（受け入れ条件 21〜24）が `fixer.py` と `drive.py` を変える | このスプリントのマージの後に始める（設計書の「影響と危険」） |
| Task 10 で `--state-dir` を外した後、11.0.54 の置き場の状態が読まれず 1 ラウンド目に戻る | Task 9（移行）を Task 10 の前に置く依存を単位のファイルに書いた |

## 完了の定義

- [ ] 受け入れ条件 1〜20 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] 不変条件 I1〜I7 を縛るテストが通っている
- [ ] 単位ごとに変えた範囲のテストと `ndf check` が通り、スプリントの全体テストが通っている（`standard` の検証の段階。詳細は `quality-gates`）
