# 設計の工程: 危険と失敗の形を設計で洗い出し、実装中に続いた設計の抜けを設計へ戻す仕組みの実装計画（#5357）

受け入れ条件のハッシュ値: #5357=d0d4eb825a50

## 関連リンク

- 要求仕様: [issue-5357-requirements.md](./issue-5357-requirements.md)
- 設計書: [issue-5357-design.md](./issue-5357-design.md)。詳細設計書: [issue-5357-design-detail.md](./issue-5357-design-detail.md)
- モード: `standard`（スプリントの判定のまま。公開インタフェースが変わり、新設する関数が 2 つ以上ある）
- 先に入る変更: 修正担当が設計どおりでは直せない指摘を「設計の不足」として見送る仕組み（ https://github.com/devbasex/ai-plugins/issues/5304 、実装計画は [issue-5304-plan.md](./issue-5304-plan.md)）

## 修正対象

詳細設計書の「モジュールマップ」の表と「手順書・契約・用語集」の表を、そのまま対象にする。ファイルの一覧は設計書の「設計の結果」の触るファイルと同じで、変える中身は詳細設計書の構成要素ごとの「関数の仕様」を正とする。ファイルと関数の名前は各タスクの「対象ファイル」に書く。表に無いファイルは、承認の回答を読む関数のテスト `plugins/ndf/tests/progress/test_gate_answering.py` だけを足した（理由は Task 8 の「変更内容」）。

## タスク分解

分け方と順番の理由: 変更の種類は機能追加なので、最初に「今と変わらない」と決めた受け入れ条件 9・15・16 を退行テストで縛る（Task 1）。その後は詳細設計書の「依存の向き」に沿い、部品を作ってから使う側をつなぎ、最後に手順書をそろえる。

- 設計の検査の系統（Task 2〜5）: パスの照合と形の正本（Task 2）→ セクションと欄の判定（Task 3）→ 検査のエントリポイント（Task 4）→ テンプレートと手順書（Task 5）の順にする。手順書は検査が出す雛形の出し方を書くので、検査の後に置く
- 設計の PR の指摘の基準（Task 6）: ほかの系統の作るものを使わないので、退行テストの後すぐに並列に進められる
- 設計へ戻る系統（Task 7〜13）: 純粋な判定（Task 7）と GitHub の読み出し（Task 8）を先に作り、受け取りの条件（Task 9）、駆動（Task 10）、結果の欄と `hold`（Task 11）、ユニットの起動（Task 13）の順に使う側へ広げる。公開の範囲と保留の選び方（Task 12）は判定の `safety` だけを使うので、Task 7 の後に並列に進められる
- 手順書と用語集（Task 14）: 流れ全体を書くので最後に置く

すべてのタスクは、#5304 の実装が main へ入り、スプリントブランチへ取り込まれた後に始める（要求仕様の前提 1。設計書の「影響と危険」の「#5304 の実装との順序」）。数える値 `design_gap`・`hold`・`fix_brief` は #5304 が作るためである。

### Task 1: 今の振る舞いを退行テストで縛る

- **対象ファイル:** `plugins/ndf/tests/domains/crossreview/test_crossreview_criteria.py`・`plugins/ndf/tests/domains/records/test_design_check.py`
- **変更内容:** 次の 3 つを今のテストで縛れているかを確かめ、足りない分を足す。コードの PR の指示が基準 1・2・4 と重点・MVV・文書の基準だけを持つこと（条件 9）。危険のパスに当たらずセクションも無い設計書が `unnamed_redline` だけで判定されること（条件 15）。設計文書の名前でないファイルが `--base` の検査の対象にならないこと（条件 16）。テストだけを触るのは、指示の組み立て（Task 6）と検査のエントリポイント（Task 4）がこの 3 つを壊さないことを先に固めるためである
- **満たす受け入れ条件:** 5357:9・5357:15・5357:16
- **進め方:** 今のコードで通るテストを書く（退行テストなので最初から通る）。通らなければ今の振る舞いが要求と違うので、実装へ進まずに報告する

### Task 2: 形の正本・設定・パスの照合を置く

- **対象ファイル:** `plugins/ndf/contracts/data/trust-boundary.json`（新設）・`plugins/ndf/src/ndf/domains/records/boundary_match.py`（新設。`layer_of`・`match`）・`plugins/ndf/contracts/schemas/ndf-settings/design-settings.schema.json`（新設）・`plugins/ndf/contracts/domains/ndf-files.json`・`plugins/ndf/contracts/domains/entrypoints.json`・`plugins/ndf/docs/contracts/ndf-settings.md`・`.ndf/design.json`・`plugins/ndf/tests/domains/records/test_boundary_match.py`（新設）
- **変更内容:** 詳細設計書の「触るファイル・照合・設定」のうち、照合と設定の部分（決定 1・3）。設定のスキーマには `boundary_paths` と、改名と複製を照合する候補の上限 `boundary_rename_limit` を足す。`.ndf/design.json` へは設計書の「このリポジトリだけの事情」の初期のパターンをそのまま貼る（人へ残す判断の C7。承認は設計承認ゲートとリリース承認ゲートで見る）
- **満たす受け入れ条件:** 無し（照合と正本は Task 3・4・10 が使う部品）
- **進め方:** 失敗するテスト（時点ごとに別々に照合する・`パス::関数名` を `::` より前で照合する）→ 通す最小の実装 → 整理

### Task 3: セクションと欄を判定する

- **対象ファイル:** `plugins/ndf/src/ndf/core/design_results.py`（`implementing_files`・`compared_path`）・`plugins/ndf/src/ndf/domains/records/design_check_rules.py`（`section_ranges`・`normal_cell` を公開する改名）・`plugins/ndf/src/ndf/domains/records/design_boundary_rules.py`（新設。`shape_of`・`has_section`・`covered_kinds`・`findings`・`skeleton`）・`plugins/ndf/tests/core/test_design_results.py`・`plugins/ndf/tests/domains/records/test_design_boundary_rules.py`（新設）
- **変更内容:** 詳細設計書の「セクションと欄の判定」と、「触るファイル・照合・設定」のうち触るファイルの読み方（決定 2・3）。ファイルと git を読まない純粋な判定にする
- **満たす受け入れ条件:** 無し（検査の結果として条件を満たすのは Task 4）
- **進め方:** 設計書の「テスト設計」の 3・4・5・6・I3・I6 の行の壊し方を、判定の単体テストとして先に書く → 通す最小の実装 → 整理

### Task 4: 設計の検査に境界の規則をつなぐ

- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/design_check.py`（`read_base`・`layers_from`・`boundary_layers`・`touched_of`・`pairs_of`・`from_base`・`check`）・`plugins/ndf/src/ndf/domains/records/cli.py`（設計の検査のサブコマンドの呼び出しと引数 `--before-detail`）・`plugins/ndf/contracts/templates/design.json`（詳細設計を書く前の検査の手順に `--before-detail` を付ける）・`plugins/ndf/contracts/templates/document-review.json`（引数 `design_check_args`）・`plugins/ndf/contracts/workflow/stages/design.json`（手順 `design-review` が `with.set` で `design_check_args` に `["--before-detail"]` を渡す）・`plugins/ndf/contracts/templates/params.json`（差し込み `design_check_args` を、既定を空の並びとして登録する）・`plugins/ndf/src/ndf/progress/invoke.py`（`_fill_from_sources` が `with.set` の値を差し込みに足す）・`plugins/ndf/tests/progress/test_invoke.py`（工程の定義から描画したプランの argv まで）・`plugins/ndf/contracts/schemas/io/records.result.schema.json`・`plugins/ndf/contracts/worker/kinds.json`（`design-check-fix`）・`plugins/ndf/docs/contracts/commands.md`・`plugins/ndf/tests/domains/records/test_design_check.py`
- **変更内容:** 詳細設計書の「設計の検査のエントリポイント」。分岐点と HEAD の設定を読み、設計文書の種類ごとに触るファイルを取り出して、Task 2 の照合と Task 3 の判定へ渡す。`design-check-fix` の worker が雛形からセクションを書けるようにする。組の 2 つの文書は検査する文書と同じ作業場所から読む。`legacy-refactor` の詳細設計書の欠けは、詳細設計を書く前の検査（`--before-detail`。設計のプランの検査と、設計の工程の `design-review` が組む `document-review` プランの検査）だけで警告にし、承認に渡す版の検査を含むほかの検査（既定）で止める。生成する文書は生成し直す
- **満たす受け入れ条件:** 5357:3・5357:5・5357:6
- **進め方:** 失敗するテスト（セクションの無い設計書が `stopped`（`check_failed`）になる・設定の無いリポジトリでは今と同じ・工程の定義 `design-review` から描画した `document-review` プランの `design-check` の argv に `--before-detail` が載る）→ 通す最小の実装 → 整理

### Task 5: 設計書のテンプレートと書き方を足す

- **対象ファイル:** `plugins/ndf/skills/design/references/design-template.md`・`plugins/ndf/skills/design/references/trust-boundary.md`（新設）・`plugins/ndf/skills/design/references/deliverables.md`・`plugins/ndf/skills/design/references/design-writing.md`・`plugins/ndf/skills/design/SKILL.md`
- **変更内容:** 詳細設計書の「手順書・契約・用語集」の `design` の行（決定 3・4）。テンプレートはセクションの置き場所と雛形の出し方だけを書き、列の名前は写さない。書き方に、構造で断つ案を先に挙げる手順・境界の時点の例・応答の形の残し方を書く。`SKILL.md` では、プランを使わずに単独で使うときの手順 5 の検査（詳細設計を書くモード）に `--before-detail` を付け、手順 6 で詳細設計を書いた後の検査は付けずに既定で打つ
- **満たす受け入れ条件:** 5357:1・5357:2・5357:4
- **進め方:** 手順書の変更でテストは置かない（`.md` の文言を照合するテストを書かない決まり）。Task 4 の検査が出す雛形で、#5119 の設計書と #5381 の状況を例にセクションを書いて検査を通し、要求仕様の「検証手段」の手動確認（マージ前）に使う

### Task 6: 設計の PR にだけ抜けの基準を出す

- **対象ファイル:** `plugins/ndf/contracts/data/review-criteria.json`・`plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py`（`design_line`・`criteria_lines`・`reviewer_block`・`fixer_block`）・`plugins/ndf/src/ndf/domains/crossreview/reviewing.py`・`plugins/ndf/src/ndf/domains/crossreview/fixer.py`・`plugins/ndf/src/ndf/domains/crossreview/verify.py`・`plugins/ndf/tests/domains/crossreview/test_crossreview_criteria.py`
- **変更内容:** 詳細設計書の「指摘の基準」（決定 5）。`every_section` が真の起動にだけ、基準 7・確かめる順の指示・境界の時点の注記を出す
- **満たす受け入れ条件:** 5357:7・5357:8
- **進め方:** 失敗するテスト（設計の PR の指示では、基準 7 が基準の一覧に番号の順で入り、確かめる順の文がその一覧の前に入る。注記は書かないものの行の後に 1 回だけ入る）→ 通す最小の実装 → 整理。Task 1 の条件 9 のテストが通り続けることも確かめる

### Task 7: 設計へ戻るかを判定する

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/design_return_decide.py`（新設。`StopFinding`・`PathHit`・`safety_of`・`reason_of`・`counted_record`・`judge`・`uncovered`・`boundary_key`）・`plugins/ndf/contracts/causes/design_return.json`（新設）・`plugins/ndf/contracts/limits/cross-review.design-return-rounds.json`（新設）・`plugins/ndf/contracts/limits/cross-review.design-return-renewals.json`（新設）・`plugins/ndf/tests/domains/crossreview/test_crossreview_design_return.py`（新設）
- **変更内容:** 詳細設計書の「数える・止める判定」（決定 6・8）。ラウンドごとの指摘の行と MVV の記録の行から、続いたラウンドの数・止めるか・指摘ごとの `safety` を返す純粋な判定にする。停止理由と上限 2 は表に置く
- **満たす受け入れ条件:** 無し（止める振る舞いとして条件を満たすのは Task 10）
- **進め方:** 設計書の「テスト設計」の 10・I4 と 12・13・I5 の `safety` の行の壊し方を、判定の単体テストとして先に書く → 通す最小の実装 → 整理

### Task 8: GitHub の読み出しと承認の回答を足す

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/github_queue.py`（`pull_body`・`merged_files`）・`plugins/ndf/src/ndf/adapters/github_pulls.py`（`issue_marks`）・`plugins/ndf/src/ndf/progress/gate/answering.py`（`answered_holds_on`・`effective_answer`）・`plugins/ndf/tests/adapters/test_github.py`・`plugins/ndf/tests/progress/test_gate_answering.py`
- **変更内容:** 詳細設計書の「再開の受け取り」のうち、外部の読み出しと承認の回答の部分（決定 7、設計書の表「外部の入力」）。`test_gate_answering.py` は設計の結果に無いが、`answering.py` の今のテストの置き場所なので、PR の番号と head で回答を選ぶ関数のテストをここへ足す
- **満たす受け入れ条件:** 無し（受け取りの条件として使うのは Task 9）
- **進め方:** 失敗するテスト（同じ head の承認を取り消した後は、その回答の保留を返さない・マージの前後・変えたファイル 100 件ちょうどと 101 件・番号に無い Issue の応答を作り物の値で組む。往復の回数を数え、100 件ちょうどで空の第 2 ページを読まないことを確かめる）→ 通す最小の実装 → 整理。通信はしない

### Task 9: 再開の受け取りの条件を確かめる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/design_return_accept.py`（新設。`Action`・`AcceptPort`・`Refused`・`parse`・`verify`）・`plugins/ndf/tests/domains/crossreview/test_crossreview_design_return.py`
- **変更内容:** 詳細設計書の「再開の受け取り」のうち、条件の判定の部分（決定 7）。GitHub と git の読み出しは `AcceptPort` で受け、読み出しの失敗を `transient`・`precondition`・`invalid` に分ける
- **満たす受け入れ条件:** 5357:13
- **進め方:** 設計書の「テスト設計」の 10・I4（再開）と 10・I4（受け取りの読み出し）の行の壊し方を先に書く → 通す最小の実装 → 整理

### Task 10: cross-review が設計へ戻る終わり方で止まる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/drive_design_return.py`（新設。`pending_stop`・`accept`・`check_boundary`・`at_a`・`at_b`・`catch_up`・`round_pool`・`withhold`・`outputs_of`・`hold_stop`）・`plugins/ndf/src/ndf/domains/crossreview/drive.py`（`_start`・`_drive_rounds`・`_round`・`_judged`・`_summary`・`_run_pool` へ呼び出しを足す、`Outcome` の欄）・`plugins/ndf/src/ndf/domains/crossreview/finish_decide.py`（`FINALS`・`_finish`）・`plugins/ndf/src/ndf/domains/crossreview/settings.py`（`DriveStopped` に `retry_after`）・`plugins/ndf/src/ndf/domains/crossreview/store.py`（`record_current`・`resolve`・`_sweep_pr_dir`・`ledger_lock`（新設）。台帳の番号の対応・中断した巻き直しの続き・台帳のロック・掃除）・`plugins/ndf/src/ndf/adapters/git.py`（`touched_paths`）・`plugins/ndf/contracts/limits/cross-review.boundary-rename-limit.json`（新設）・`plugins/ndf/tests/adapters/test_git.py`・`plugins/ndf/tests/domains/crossreview/test_crossreview_finish.py`・`plugins/ndf/tests/domains/crossreview/test_crossreview_design_return.py`
- **変更内容:** 詳細設計書の「駆動と結果」（決定 6・7）。状態ファイルの読み書き、時点 A〜D の判定、受け取りの前にラウンドを始めず保留中の修正も取り込まない・送らないこと、中断したラウンドの確定（`catch_up`）、受け取り後のラウンドの区分（`round_pool`）、`--state-dir` によらない停止の台帳（キーの通し番号・保留・クォータの累計）、総当たりを省いた差分での停止を `drive_design_return` に置き、`drive.py` には呼び出しだけを足す（`drive.py` は 988 行で 1,000 行に近いため）
- **満たす受け入れ条件:** 5357:10
- **進め方:** 設計書の「テスト設計」の 10・I4・10・I4（確定）・10・I4（`boundary`）の行の壊し方を先に書く → 通す最小の実装 → 整理

### Task 11: 結果の欄と、停止の指摘の保留を足す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/cli_args.py`（`_run_parser`・`_hold_parser`・`_run_config`）・`plugins/ndf/src/ndf/domains/crossreview/cli.py`（`_emit_verdict`・`cmd_hold`・`cmd_state`・`_drive_or_stop`・`_run_locked`・`_report`・`_with_leftovers`）・`plugins/ndf/src/ndf/domains/crossreview/leftover_decide.py`（`decisions`。公開を絞る行の id を `mvv_decide.public_id` で置き換える）・`plugins/ndf/src/ndf/domains/records/mvv_decide.py`（`public_id`・`approved_redlines`）・`plugins/ndf/src/ndf/domains/crossreview/journal.py`（`FindingJournal.hold`・`FindingJournal.findings`・`FindingJournal.carry`・`FindingJournal.merge_marks`・`FindingJournal.refill_withheld`・`FindingJournal.enter`・`sync_restrictions`。`Finding` へ公開を絞る判定の欄を写す。本文を伏せた指摘を固定の文を本文にせずに引き継ぐ）・`plugins/ndf/src/ndf/domains/crossreview/prior_decide.py`（`Carried` に `withheld`・`withheld_ref`。`recorded` に `held_refs`）・`plugins/ndf/src/ndf/domains/crossreview/store.py`（`register_state`・`peer_rows`・`read_restrictions`・`record_restrictions`）・`plugins/ndf/src/ndf/domains/crossreview/carry.py`（`carry.carry` が戻す参照のあるときだけ `peer_rows` を 1 回呼び、その結果を `recover` として渡す）・`plugins/ndf/src/ndf/domains/crossreview/cli_report.py`（`prepare_public`（新設。`cli._run_locked` が結果を作る前と、`_publish` が公開の前に呼び、公開の制限を準備する）・`_publish` が公開の前に `register_state` を呼び、状態を保存する）・`plugins/ndf/src/ndf/domains/crossreview/finish_decide.py`（`Finding` の欄・`_gap_text`・`_open_gap`・`_held_gaps`・`_finding_gaps`・`_handed_decision`。公開を絞る行の id を `mvv_decide.public_id` で置き換える。`mvv_decide.restricted` で欠けの欄の本文を絞る）・`plugins/ndf/contracts/schemas/io/cross-review.result.schema.json`・`plugins/ndf/docs/contracts/commands.md`・`plugins/ndf/tests/domains/crossreview/test_crossreview_design_return.py`
- **変更内容:** 詳細設計書の「駆動と結果」の引数と結果の欄、「保留と公開の範囲」の `hold` の部分（決定 7・8）。`--accept-design-return` を受け、`outputs.design_return` と `design_return_ref` を結果に載せる。`DriveStopped.retry_after` を `_drive_or_stop` から結果の `cause.retry_after` へ載せ、`cross-review run` のエントリポイントから結果 JSON とプロセスの終了コード（`transient` は 75、`precondition` は 3、`invalid` は 2）の両方を検査する。結果 JSON の `outputs.design_return` は `key` と `stop` だけにし、`outputs.design_gaps` も本文・`design_decision`・`design_missing` を外して参照だけにする。外した値は 0600 の結果ファイルだけに置く。`hold --stop <key> --finding <id>` は停止の台帳の指摘を受け、保留を台帳へ先に書いてからジャーナルへ写す。`finish_decide` の `_gap_text` で欠けの本文を伏せ、上限で未解決のまま残った保護の種類の指摘と、`--stop-on-hold` で止まった保留の指摘の本文が、実際の `outputs.gaps` に出ないことを確かめる。`hold` が停止の指摘と停止の `key` も受けるようにする。別の保存先で再開したとき、本文を伏せた指摘は `withheld_ref` で、記録した状態ファイルから本文を戻す。戻せなければ修正担当にも相手役にも渡さず、直した・見送ったにせず、未解決のまま人へ問う（Value 3・Value 13）。`cross-review run` のエントリポイントから、本文を戻せた場合と戻せなかった場合の両方を確かめる。生成する文書は生成し直す
- **満たす受け入れ条件:** 5357:10
- **進め方:** 失敗するテスト（`--stop-on-hold` の保留と同時に成り立つと `design_return` を返し保留の欄が残る・`hold` が `design_gap` でない指摘を人に問う区分へ移す）→ 通す最小の実装 → 整理

### Task 12: 公開の範囲と保留の選び方を出所の集合にする

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/report_decide.py`（`public_row`・`_finding_rows`・`_open_item`）・`plugins/ndf/src/ndf/domains/crossreview/threads.py`（`opening`・`replying`・`closing`）・`plugins/ndf/src/ndf/domains/crossreview/leftover.py`（`candidates`）・`plugins/ndf/src/ndf/domains/records/mvv_decide.py`（`GAP_ORIGINS`・`restricted`・`release_gap_holds`・`design_gate_holds`）・`plugins/ndf/src/ndf/domains/records/mvv_gate.py`（`_judge_pull`）・`plugins/ndf/src/ndf/progress/gate/checks.py`（`check_design_gap_holds`）・`plugins/ndf/contracts/schemas/internal/mvv-validation.schema.json`・`plugins/ndf/tests/domains/crossreview/test_crossreview_report.py`・`plugins/ndf/tests/domains/records/test_mvv_gate_inputs.py`
- **変更内容:** 詳細設計書の「保留と公開の範囲」のうち、公開を絞る部分と保留を選ぶ部分（決定 8）。設計の不足に由来する出所の集合を `mvv_decide` の 1 か所に置き、両方の承認ゲートがこの集合で選ぶ
- **満たす受け入れ条件:** 5357:12
- **進め方:** 設計書の「テスト設計」の 12・13・I5 と I5（承認の振り分け）の行の壊し方を先に書く（止まる前の最初のラウンドの公開から本文が載らない。`report_decide.comment` が返す全文を、末尾の埋め込み一覧も含めて確かめる。公開を絞った行の `section`・`path` の文字列も全文に出ない。`withheld` の無い旧版の保護の種類の行を `cross-review report` だけで公開し直しても本文が出ない。`origin` も `withheld` も無い `defer=design_gap` の行でも、本文と `design_missing` が全文とスレッドに出ない。共有の判定 `mvv_decide.restricted`（詳細設計書の「保留と公開の範囲」の条件）のそれぞれの条件を単独で満たす行が伏せられ、どの条件にも当たらない行だけが公開される（`withheld` の無い、実在の C・P の番号だけを持つ行を含む）・公開を絞った行は新しいスレッドにならず位置が渡らない・`restricted` が真の行は起票の候補にならない・保留の選び方を `design_gap` だけに戻すと落ちる）→ 通す最小の実装 → 整理

### Task 13: ユニットの起動と工程の再開に停止を運ぶ

- **対象ファイル:** `plugins/ndf/src/ndf/progress/units_design_return.py`（新設。`unit_env`・`stop_ref`・`accept_values`・`accept_args`）・`plugins/ndf/src/ndf/progress/units_invoke.py`（`_unit_file_and_env`）・`plugins/ndf/src/ndf/progress/units_flow.py`（`_unit_stop_of`・`stopped_stage`・`UnitsStopped`）・`plugins/ndf/src/ndf/progress/command.py`（`_add_stage_writes`）・`plugins/ndf/src/ndf/progress/carry.py`（`retry_failed`）・`plugins/ndf/src/ndf/progress/units_wait.py`（`UnitsReader.unit`・`request_resume`・`Requests.take`・`Requests.open`・`resume` の引数）・`plugins/ndf/src/ndf/progress/run.py`（`_cmd_resume`）・`plugins/ndf/tests/progress/test_wait_units.py`・`plugins/ndf/contracts/workflow/context.schema.json`・`plugins/ndf/contracts/workflow/stages/implement.json`・`plugins/ndf/contracts/domains/env.json`・`plugins/ndf/tests/progress/test_units_invoke.py`
- **変更内容:** 詳細設計書の「ユニットの起動と再開」（決定 7）。補ったユニットを含むすべてのユニットに経路の環境変数を渡し、再開の入力をそのユニットの PR の `key` だけに絞って渡す。停止の参照は、ユニットが止まった時点で `ndf progress wait` の項目に載せ、`ndf progress resume --accept-design-return` で工程を止めずにそのユニットだけを再開できるようにする。処置は再開のリクエストに載せず、リクエストを公開する前にユニットのディレクトリの処置のファイルへ停止の `key` ごとに時刻つきで書き（受付が閉じていれば消して断る）、ユニットを始めるたびに `accept_values` で読む。工程が `resume` の直後に中断しても処置が残り、`retry` で渡した新しい処置が古い処置より優先されるためである。独立ユニットを流し続けながら設計の PR を始めるためである。工程が止まった後のために、工程の結果（`stopped_stage`）にも参照を載せる。`units_invoke.py`（990 行）と `command.py`（985 行）には呼び出しだけを足す
- **満たす受け入れ条件:** 5357:10
- **進め方:** 設計書の「テスト設計」の 10（プランのエントリポイント）の行の壊し方を先に書く。子のプロセスは起動せず、今のテストと同じ差し替えで確かめる → 通す最小の実装 → 整理

### Task 14: 手順書と用語集をそろえる

- **対象ファイル:** `plugins/ndf/skills/cross-review/SKILL.md`・`plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md`・`plugins/ndf/skills/development-workflow/references/parallel.md`・`plugins/ndf/skills/development-workflow/references/agent-layers.md`・`plugins/ndf/skills/implementation-plan/references/pre-refactoring.md`・`plugins/ndf/skills/implementation-plan/SKILL.md`・`docs/glossary/glossary.json`・`docs/glossary.md`・`docs/glossary/ndf-design.md`・`docs/glossary/ndf-cross-review.md`
- **変更内容:** 詳細設計書の「手順書・契約・用語集」の手順書と用語集の行（決定 7・8・9）。`design_return` を受けたときの conductor とオーガナイザーの流れ（待つユニットと続けるユニット・`hold`・再開の順と `resume --accept-design-return`・`retry --accept-design-return`・`no-change` を選べるとき・起票の前の一覧の読み方）と、収束などの通常の終わり方で返る `outputs.design_gaps` の参照先を読み、同じ結果の保留と合わせて振り分ける流れ、直すバージョンの振り分け、プレリファクタリングの「同じ処理を書く層の数」、設計書の「用語」の 4 語を書く
- **満たす受け入れ条件:** 5357:11・5357:14
- **進め方:** 手順書の変更でテストは置かない。条件 11 は承認ゲートの種類の表（`progress/model.py`）を変えないことで守り、今の承認ゲートのテストが通ることを確かめる。用語集は `ndf check` で確かめる

## レビューの単位

分け方の理由: 設計書の見込みの差分は合わせて 1,000 行を大きく超えるので、1 つの課題を詳細設計書の構成要素の境で分けた。どの単位も単独でテストが通り、マージの後も今の振る舞いを壊さない（新しい規則は設定 `boundary_paths` とユニットの経路の環境変数が無いと働かないため）。駆動の Task 10 は 1 単位で 600 行の見込みで目安の 400 行を超えるが、時点 A〜D と状態ファイルは同じ状態を読み書きするので、途中で切ると単位が単独で読めない。セクションと欄の判定（Task 3、420 行）も目安を超えるが、触るファイルの読み方と欄の判定は同じ設計書の本文を読む純粋な関数で、片方だけでは検査のエントリポイント（Task 4）が呼べないので分けない。小さな GitHub の読み出し（Task 8）は使う側の受け取り（Task 9）と別にし、受け取りの単位を純粋な判定だけで読めるようにした。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 退行テスト | Task 1 | 5357:9・5357:15・5357:16 | 120 | 1 | 無し | 1 |  |
| 正本と照合 | Task 2 | 無し | 280 | 1 | 無し | 2 |  |
| セクションと欄の判定 | Task 3 | 無し | 420 | 2 | 正本と照合（判定が正本 trust-boundary.json の表の形を読む） | 4 |  |
| 設計の検査 | Task 4 | 5357:3・5357:5・5357:6 | 350 | 3 | 退行テスト（検査のエントリポイントを変える前に、当たらない設計書と設計文書でない名前の退行テストを置き、同じテストファイル test_design_check.py を触る）、正本と照合（検査のエントリポイントが boundary_match の照合と .ndf/design.json の設定を読む）、セクションと欄の判定（検査のエントリポイントが design_boundary_rules の判定と design_results の触るファイルの読み方を呼ぶ） | 7 |  |
| 設計の手順書 | Task 5 | 5357:1・5357:2・5357:4 | 250 | 4 | 設計の検査（手順書が設計の検査の項目が出す雛形の出し方を書く） | 10 |  |
| 設計の PR の基準 | Task 6 | 5357:7・5357:8 | 260 | 2 | 退行テスト（コードの PR の基準の退行テストを先に置き、同じテストファイル test_crossreview_criteria.py を触る） | 5 |  |
| 戻る判定 | Task 7 | 無し | 400 | 2 | 正本と照合（止める条件 boundary の PathHit が boundary_match の照合の結果を受ける） | 6 |  |
| GitHub の読み出し | Task 8 | 無し | 260 | 1 | 無し | 3 |  |
| 再開の受け取り | Task 9 | 5357:13 | 320 | 3 | 戻る判定（受け取りの条件が停止の key と指摘の safety を読み、同じテストファイル test_crossreview_design_return.py を触る）、GitHub の読み出し（受け取りの確かめが pull_body・merged_files・issue_marks・answered_holds_on を AcceptPort から呼ぶ） | 8 |  |
| 駆動と終わり方 | Task 10 | 5357:10 | 600 | 4 | 設計の検査（時点 C・D の止める条件 boundary が設計の検査の触るファイルの読み方を呼ぶ）、戻る判定（駆動が judge と safety_of で止めるかを決める）、再開の受け取り（駆動が受け取りの前にラウンドを始めないために design_return_accept を呼び、同じテストファイルを触る） | 11 |  |
| 結果の欄と保留 | Task 11 | 5357:10 | 280 | 5 | 駆動と終わり方（引数と結果の欄が drive_design_return の outputs_of と hold_stop を使い、同じテストファイルを触る）、公開と保留の選び方（欠けの欄の本文を絞る _gap_text が mvv_decide.restricted を呼ぶ） | 12 |  |
| 公開と保留の選び方 | Task 12 | 5357:12 | 350 | 3 | 戻る判定（公開を絞る指摘と保留を選ぶ出所が design_return_decide の safety_of と停止の指摘の形を使う） | 9 |  |
| ユニットの起動と再開 | Task 13 | 5357:10 | 400 | 6 | 再開の受け取り（再開の引数を design_return_accept の Action の形で組む）、結果の欄と保留（ユニットの停止の参照が cross-review の結果の outputs.design_return と design_return_ref を読む） | 13 |  |
| 手順書と用語集 | Task 14 | 5357:11・5357:14 | 260 | 7 | 結果の欄と保留（手順書が hold と retry --accept-design-return の打ち方を書く）、公開と保留の選び方（手順書が出所 design_return の保留が承認ゲートで選ばれることを書く）、ユニットの起動と再開（手順書が工程の再開の入力 accept_design_return を書く） | 14 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 退行テスト、正本と照合、GitHub の読み出し | 退行テスト: 正本と照合、セクションと欄の判定、戻る判定、GitHub の読み出し、再開の受け取り、公開と保留の選び方<br>正本と照合: 退行テスト、設計の PR の基準、GitHub の読み出し<br>GitHub の読み出し: 退行テスト、正本と照合、セクションと欄の判定、設計の検査、設計の手順書、設計の PR の基準、戻る判定、公開と保留の選び方 | 無し |
| 2 | セクションと欄の判定、設計の PR の基準、戻る判定 | セクションと欄の判定: 退行テスト、設計の PR の基準、戻る判定、GitHub の読み出し、再開の受け取り、公開と保留の選び方<br>設計の PR の基準: 正本と照合、セクションと欄の判定、設計の検査、設計の手順書、戻る判定、GitHub の読み出し、再開の受け取り、駆動と終わり方、結果の欄と保留、公開と保留の選び方、ユニットの起動と再開、手順書と用語集<br>戻る判定: 退行テスト、セクションと欄の判定、設計の検査、設計の手順書、設計の PR の基準、GitHub の読み出し | 正本と照合 → セクションと欄の判定: 判定が正本 trust-boundary.json の表の形を読む<br>退行テスト → 設計の PR の基準: コードの PR の基準の退行テストを先に置き、同じテストファイル test_crossreview_criteria.py を触る<br>正本と照合 → 戻る判定: 止める条件 boundary の PathHit が boundary_match の照合の結果を受ける |
| 3 | 設計の検査、再開の受け取り、公開と保留の選び方 | 設計の検査: 設計の PR の基準、戻る判定、GitHub の読み出し、再開の受け取り、公開と保留の選び方<br>再開の受け取り: 退行テスト、セクションと欄の判定、設計の検査、設計の手順書、設計の PR の基準、公開と保留の選び方<br>公開と保留の選び方: 退行テスト、セクションと欄の判定、設計の検査、設計の手順書、設計の PR の基準、GitHub の読み出し、再開の受け取り、駆動と終わり方 | 退行テスト → 設計の検査: 検査のエントリポイントを変える前に、当たらない設計書と設計文書でない名前の退行テストを置き、同じテストファイル test_design_check.py を触る<br>正本と照合 → 設計の検査: 検査のエントリポイントが boundary_match の照合と .ndf/design.json の設定を読む<br>セクションと欄の判定 → 設計の検査: 検査のエントリポイントが design_boundary_rules の判定と design_results の触るファイルの読み方を呼ぶ<br>戻る判定 → 再開の受け取り: 受け取りの条件が停止の key と指摘の safety を読み、同じテストファイル test_crossreview_design_return.py を触る<br>GitHub の読み出し → 再開の受け取り: 受け取りの確かめが pull_body・merged_files・issue_marks・answered_holds_on を AcceptPort から呼ぶ<br>戻る判定 → 公開と保留の選び方: 公開を絞る指摘と保留を選ぶ出所が design_return_decide の safety_of と停止の指摘の形を使う |
| 4 | 設計の手順書、駆動と終わり方 | 設計の手順書: 設計の PR の基準、戻る判定、GitHub の読み出し、再開の受け取り、駆動と終わり方、結果の欄と保留、公開と保留の選び方、ユニットの起動と再開、手順書と用語集<br>駆動と終わり方: 設計の手順書、設計の PR の基準、公開と保留の選び方 | 設計の検査 → 設計の手順書: 手順書が設計の検査の項目が出す雛形の出し方を書く<br>設計の検査 → 駆動と終わり方: 時点 C・D の止める条件 boundary が設計の検査の触るファイルの読み方を呼ぶ<br>戻る判定 → 駆動と終わり方: 駆動が judge と safety_of で止めるかを決める<br>再開の受け取り → 駆動と終わり方: 駆動が受け取りの前にラウンドを始めないために design_return_accept を呼び、同じテストファイルを触る |
| 5 | 結果の欄と保留 | 結果の欄と保留: 設計の手順書、設計の PR の基準 | 駆動と終わり方 → 結果の欄と保留: 引数と結果の欄が drive_design_return の outputs_of と hold_stop を使い、同じテストファイルを触る<br>公開と保留の選び方 → 結果の欄と保留: 欠けの欄の本文を絞る _gap_text が mvv_decide.restricted を呼ぶ |
| 6 | ユニットの起動と再開 | ユニットの起動と再開: 設計の手順書、設計の PR の基準 | 再開の受け取り → ユニットの起動と再開: 再開の引数を design_return_accept の Action の形で組む<br>結果の欄と保留 → ユニットの起動と再開: ユニットの停止の参照が cross-review の結果の outputs.design_return と design_return_ref を読む |
| 7 | 手順書と用語集 | 手順書と用語集: 設計の手順書、設計の PR の基準 | 結果の欄と保留 → 手順書と用語集: 手順書が hold と retry --accept-design-return の打ち方を書く<br>公開と保留の選び方 → 手順書と用語集: 手順書が出所 design_return の保留が承認ゲートで選ばれることを書く<br>ユニットの起動と再開 → 手順書と用語集: 手順書が工程の再開の入力 accept_design_return を書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触る既存のファイルのうち 1,000 行に近いのは `crossreview/drive.py`（988 行）・`progress/units_invoke.py`（990 行）・`progress/command.py`（985 行）・`crossreview/cli.py`（949 行）で、詳細設計で本体を新しいモジュール（`drive_design_return.py`・`units_design_return.py`）に置き、これらには呼び出しだけを足すと決めてある。同じファイルを触るタスクの割合は、最も多い `test_crossreview_design_return.py` で 14 タスク中 4（29%）、本体のファイルはどれも 1 タスクだけが触る（`commands.md` だけ 2 タスク）。テストは `tests/domains/crossreview/` に 42 ファイルあり、触るファイルにはどれも今のテストがある。同じ処理を書く層 1（パスと種類の照合: `domains/records` に新設する `boundary_match.py` を、`domains/crossreview` の `drive_design_return.py` も呼ぶ。設計の不足に由来する保留の出所の集合: `domains/records/mvv_decide.py` の `GAP_ORIGINS` を `progress/gate`・`domains/crossreview` が読む）。どちらも 1 か所に書いてほかの層から呼ぶ設計で、3 層に同じ処理を書かない |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `drive_design_return.py`・`design_return_accept.py` と #5304 の `fix_brief`・`drive_resume.py` の、状態ファイルの読み書きと再開の値の確かめ | どちらも cross-review の状態ファイルを読み書きし、再開の入力を確かめるので、似た形の処理が #5304 と #5357 の両方の単位に出る見込みがある |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| #5304 の実装が main へ入る前に始めると、数える値（`design_gap`）・`hold`・`fix_brief` が無い | どの単位も、#5304 のマージをスプリントブランチへ取り込んでから始める。入っていなければ実装を始めずに止める（要求仕様の前提 1） |
| #5304 と同じファイル（`criteria_decide.py`・`finish_decide.py`・`review-criteria.json`・`kinds.json`・`parallel.md`・`agent-layers.md`・`mvv_decide.py`・`mvv_gate.py`・`progress/gate/checks.py`・`report_decide.py`・`threads.py`）を変える | #5304 のマージの後の形の上で変える。詳細設計書の関数の名前は #5304 の詳細設計の名前で書いてある |
| ラベル `design-gap` の Issue の `body` が null か空文字かを確かめていない（設計書の「未確認のまま残ること」） | Task 8 の実装の時点で、件数のあるリポジトリか作った Issue で 1 回読み、両方を「マーカーが無い」として扱うかを決めてテストの入力に含める |
| `.ndf/design.json` の `boundary_paths` を足すと、このリポジトリで書きかけの設計書が検査で止まる | Task 2 の単位は Task 4 の前にマージされるが、検査が境界の規則を当てるのは Task 4 から。Task 4 のマージの後に `--base` で検査される設計書は、作業 `design-check-fix` の worker が雛形からセクションを書き足す |

## 完了の定義

- [ ] 受け入れ条件（1〜16）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 単位ごとに範囲のテストを `uv run --frozen --project . --all-extras pytest <範囲> -q -n 4` で通し、`bash scripts/check-lint.sh`・`ndf check`・`python3 scripts/check-skill-frontmatter.py` が通る
- [ ] 要求仕様の「検証手段」の手動確認（マージ前）を行い、結果をスプリントの PR に残す
- [ ] すべての単位をマージした後、単位のファイルの `units[].actual_lines` に実際の行数を書き足す
