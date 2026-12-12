# #4879: cross-refactoring の終わり方と再開

受け入れ条件のハッシュ値: #4879=79ee7fad7aaa

## 関連リンク

- 要求仕様: [issue-4879-requirements.md](./issue-4879-requirements.md)（まとめの Issue https://github.com/devbasex/ai-plugins/issues/4879 ）
- 受け入れ条件の指し方: 受け入れ条件は `4879:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-4879-design.md](./issue-4879-design.md)
- 詳細設計書: [issue-4879-design-detail.md](./issue-4879-design-detail.md) と続きの [issue-4879-design-detail-2.md](./issue-4879-design-detail-2.md)（直す担当 `ci-fix`・`fix`）。関数の仕様・異常系・単体テストの観点はここにある
- 決定の記録: [issue-4879-design-decisions.md](./issue-4879-design-decisions.md)
- モード: `standard`（`ndf refactor run` の結果 JSON の終わり方と再開の判定という公開インタフェースを変え、触るファイルが多いため）

## 修正対象

詳細設計書の「地図」から引き写す。パスは `plugins/ndf/` からの相対で書き、リポジトリの根のファイルには `（根）` を付ける。`*` は新設である。

| ファイル | 変える中身 |
| --- | --- |
| `src/ndf/core/converge/ending.py`*・`worktree.py` | 終わり方の語と確かめの行、マージと退避の参照 |
| `src/ndf/domains/crossrefactor/target.py`*・`resume_decide.py`* | PR・作業場所・対象範囲の決定と、再開の判定 |
| `src/ndf/domains/crossrefactor/lint_gate.py`*・`lint_decide.py`* | 静的解析の確かめと原因の特定 |
| `src/ndf/domains/crossrefactor/ending_decide.py`*・`closing.py`*・`withdraw.py`* | 終わり方の判定、終了処理、打ち消し |
| `src/ndf/domains/crossrefactor/culprit_decide.py`*・`culprit_gate.py`* | 原因の項目を探して戻す |
| `src/ndf/domains/crossrefactor/effect.py`*・`effect_decide.py`* | 効き目の測定と基準 |
| `src/ndf/domains/crossrefactor/drive.py`・`cli.py`・`final_gate.py`・`final_gate_decide.py`・`local_gate.py` | 工程の順序、引数と結果、最終ゲート |
| `src/ndf/domains/crossrefactor/report_decide.py`・`items_decide.py`・`prompt_decide.py`・`allocation.py`・`allocation_history_decide.py`・`workspace.py`・`launch.py`・`store.py` | コメント、項目の欄、指示文、履歴、片付け |
| `src/ndf/domains/crossreview/finish_decide.py`・`report_decide.py` | 共通の語と行の形を使う |
| `src/ndf/adapters/publish.py` | コメントの編集 |
| `src/ndf/core/route/launch_scripts.py`・`src/ndf/progress/refactor_values.py`・`src/ndf/progress/gate/asking.py` | 既定の起動と承認資料の欄 |
| `contracts/templates/cross-refactoring.json`・`check.json` | PR の落ちを直す担当へ渡す枝（CI の読み直しを含む） |
| `src/ndf/core/worker.py`・`src/ndf/core/worker_fix.py`*・`contracts/worker/kinds.json`・`contracts/worker/test-weakening.json`* | 直す担当 `ci-fix`・`fix` の読む結果のファイル・前からの落ちの手順・弱めた直しの確かめ |
| `contracts/` の `schemas/result.schema.json`・`schemas/limits.schema.json`・`schemas/io/refactor.args.schema.json`・`schemas/io/refactor.result.schema.json`・`workflow/context.schema.json`・`workflow/stages/refactor.json`・`limits/cross-refactoring.effect-floor.json`*・`limits/cross-refactoring.saved-ref.keep.json`*・`limits/cross-refactoring.blame-rounds.json`* | 出力の語彙、工程の定義、上限の方針 |
| `pyproject.toml`・`uv.lock`・`docs/contracts/commands.md` | 依存 `lizard==1.26.1` と、生成するコマンドの仕様書 |
| `skills/cross-refactoring/` の `SKILL.md`・`docs/`・`prompts/`、`skills/development-workflow/references/approval-request.md` | 手順書と指示のテンプレート |
| `.ndf/project.json`（根） | テストのチェックと静的解析の suite |
| `tests/domains/crossrefactor/` の `test_resume.py`*・`test_lint_gate.py`*・`test_ending.py`*・`test_effect.py`* と既存のテスト、`tests/route/test_templates.py` | 詳細設計書の「単体テストの観点」 |
| `tests/core/converge/test_worktree_merge.py`*・`tests/domains/crossrefactor/test_withdraw.py`*・`test_report.py`*・`test_culprit.py`* | 地図とテストの一覧に無い。`worktree.py`・`withdraw.py`・`report_decide.py` の単体テストの観点を置くファイルが無いので足す |
| `tests/worker/test_worker_fix.py`*・`test_rules.py`・`test_delegate.py` | 詳細設計書の続きの「単体テストの観点」 |
| `tests/adapters/test_publish.py`・`tests/progress/test_invoke_refactor.py`・`tests/progress/gate/test_gate_sections.py` | 地図に無い。`edit_comment`・既定の起動・承認資料のセクションを確かめるテストをここに置く |

用語集の語の追加と削除は設計 PR で済んでいるので、実装では変えない。

見込みの行数は追加と削除の和である。`plugins/ndf/uv.lock` と、工程が書く `issues/issue-*` は数えない。数えるコマンドは `git diff --shortstat <ベース>...HEAD -- . ':(exclude)plugins/ndf/uv.lock' ':(exclude)issues/issue-*'` である。

## タスク分解

タスクの番号は実装の順ではない。順は単位のファイルの依存で決まり、「並列と直列」の表にある。

### Task 1: 駆動から終了処理と PR の取得を別のモジュールへ移す
- **対象ファイル:** `src/ndf/domains/crossrefactor/drive.py`・`src/ndf/domains/crossrefactor/closing.py`・`src/ndf/domains/crossrefactor/target.py`・`tests/domains/crossrefactor/test_drive.py`・`tests/domains/crossrefactor/test_drive_local.py`
- **変更内容:** `drive.py` の最終ゲートの周・計画のコメント・完了報告（`_final*`・`_record_final`・`_gate_text`・`_plan_comment`・`_publish`）を `closing.py` へ移す。PR の取得（`_fetch_both`・`_base_of_pr`）は `target.py` へ移す。担当の起動は呼び手が渡す関数で行い、移した先は `drive` を import しない。振る舞いは変えない。`drive.py` は 987 行で上限が 1,000 行なので、足す前に行う
- **満たす受け入れ条件:** 無し（後のタスクが使う部品、または後の確認の基準になるテスト）
- **進め方:** テストは足さない（振る舞いを変えない移動）。既存のテストが通ることで確かめ、テストの変更は参照先の付け替えだけにする

### Task 2: 衝突も失敗も無い実行が完了で終わることを固定する
- **対象ファイル:** `tests/domains/crossrefactor/test_drive.py`
- **変更内容:** 衝突も失敗も無い実行が、`ok` で返り、必須のチェックの経路と手元の経路のどちらでも項目を残して終えることを固定する。以後のタスクで壊れていないことを確かめるためのもの
- **満たす受け入れ条件:** 4879:27
- **進め方:** 今の振る舞いで通るテストを書いてコミットする

### Task 3: 終わり方の語と確かめの行を共通の部品にする
- **対象ファイル:** `src/ndf/core/converge/ending.py`・`src/ndf/domains/crossreview/finish_decide.py`・`src/ndf/domains/crossreview/report_decide.py`・`tests/domains/crossrefactor/test_ending.py`
- **変更内容:** `ending.py` に終わり方の語 3 つ・表示の名前・`check_run` を置く。cross-review の `SIGNED_OFF` と `_test_runs` はそれを参照する。cross-review の責了のテストは変えずに通す
- **満たす受け入れ条件:** 無し（後のタスクが使う部品、または後の確認の基準になるテスト）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 4: 作業場所の同期の部品を足す
- **対象ファイル:** `src/ndf/core/converge/worktree.py`・`tests/core/converge/test_worktree_merge.py`
- **変更内容:** `merge_in`・`in_progress`・`save_ref`・`refs_under`・`delete_ref` と `Merged` を足す。cross-review が使う `sync_worktree`・`sync_fetched` は残す
- **満たす受け入れ条件:** 無し（後のタスクが使う部品、または後の確認の基準になるテスト）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 5: push の前の取り込みをマージにする
- **対象ファイル:** `src/ndf/domains/crossrefactor/final_gate.py`・`src/ndf/domains/crossrefactor/local_gate.py`・`src/ndf/domains/crossrefactor/closing.py`・`tests/domains/crossrefactor/test_gate_and_probe.py`・`tests/domains/crossrefactor/test_local_gate.py`・`tests/domains/crossrefactor/test_drive.py`
- **変更内容:** `final_gate.send` を、呼び手が渡す `sync` で PR の先頭を含めてから push する形にする。`local_gate._take_in` も cherry-pick の載せ直しをやめて `sync` でマージする。Task 9 が作業場所にマージのコミットを作るので、その前に載せ直しをやめる。変える前に、取り込みと保護するファイルの検査の今の振る舞いのうち変えないもの（送る変更が無い周は完了・保護するファイルを変えた実行のコミットは送らない）を固定するテストを置く
- **満たす受け入れ条件:** 無し（後のタスクが使う部品、または後の確認の基準になるテスト）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 6: 最終ゲートの 1 周の部品を足す
- **対象ファイル:** `src/ndf/domains/crossrefactor/final_gate.py`・`tests/domains/crossrefactor/test_gate_and_probe.py`
- **変更内容:** `conflicting`・`conclusions`・`gate_once` と `GatePorts`・`Observed` を足し、`wait_ci` は 1 つ落ちても残りの必須のチェックの終わりまで読む。待つ前に `waiting`（PR・コミット・チェック）を保存して標準エラーに出す。`run_gate` は Task 16 まで残す
- **満たす受け入れ条件:** 4879:19
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 7: 打ち直しの比較と作業場所の合わせ方を決める関数を作る
- **対象ファイル:** `src/ndf/domains/crossrefactor/resume_decide.py`・`tests/domains/crossrefactor/test_resume.py`
- **変更内容:** 詳細設計書の「再開の判定」の関数を作る。`decide_workspace` の表の各行を 1 件ずつテストする
- **満たす受け入れ条件:** 無し（後のタスクが使う部品、または後の確認の基準になるテスト）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 8: 自分のコミットの打ち消しを作る
- **対象ファイル:** `src/ndf/domains/crossrefactor/withdraw.py`・`tests/domains/crossrefactor/test_withdraw.py`
- **変更内容:** `squash_revert`・`try_undo`・`undo`・`resume_undo` を作る。この実行の組をすべて打ち消す `withdraw` は作らない（設計承認の後の変更）。衝突して停止した打ち消しが、人の解いた後に残りの組から続くことを、実際の git のリポジトリで確かめる
- **満たす受け入れ条件:** 無し（後のタスクが使う部品、または後の確認の基準になるテスト）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 9: 対象の PR と作業場所を決める部品を作る
- **対象ファイル:** `src/ndf/domains/crossrefactor/target.py`・`tests/domains/crossrefactor/test_resume.py`
- **変更内容:** `select_pull`・`locate`・`scope_of`・`merge_recorded`・`sync_base`・`prepare`・`save_unsent` を作る。Task 1 で移した取得の関数は `locate` にまとめる
- **満たす受け入れ条件:** 無し（後のタスクが使う部品、または後の確認の基準になるテスト）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 10: 駆動を新しい対象の準備と再開の判定へ切り替える
- **対象ファイル:** `src/ndf/domains/crossrefactor/drive.py`・`src/ndf/domains/crossrefactor/closing.py`・`src/ndf/domains/crossrefactor/local_gate.py`・`tests/domains/crossrefactor/test_drive_local.py`・`src/ndf/domains/crossrefactor/cli.py`・`src/ndf/domains/crossrefactor/store.py`・`contracts/schemas/io/refactor.args.schema.json`・`docs/contracts/commands.md`・`tests/domains/crossrefactor/_drive_world.py`・`tests/domains/crossrefactor/test_drive.py`・`tests/domains/crossrefactor/test_drive_steps.py`・`tests/domains/crossrefactor/test_drive_ready.py`・`tests/domains/crossrefactor/test_refactor_cli.py`
- **変更内容:** `--pr`・`--scope` を任意にし、`drive`・`_open`・`_init` を `locate`・`prepare`・`identity_of` で開く形にする。`running` と記録の組（`segments`）を書き、`_reset` は `kept_segments` で絞る。push の前の `sync` は `merge_recorded` を渡す。`RunConfig.args` と `_resume_mismatch` は削除する。`local_gate.own_changed` を足し、`_resume_protection` は記録の組が変えたファイルだけで判定して `precondition` で停止する形にし、`rebasing` の扱いを削る。`store.py` は状態のキーの説明を足す。コマンドの仕様書は `ndf check --write-spec` で作り直す
- **満たす受け入れ条件:** 4879:2・4879:3・4879:4・4879:5・4879:15・4879:17・4879:18
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 11: 履歴に取り消しの行と終わり方の行を足す
- **対象ファイル:** `src/ndf/domains/crossrefactor/allocation.py`・`src/ndf/domains/crossrefactor/allocation_history_decide.py`・`tests/domains/crossrefactor/test_allocation.py`・`tests/domains/crossrefactor/test_allocation_decide.py`
- **変更内容:** `append`・`rows`・`rejected_row`・`outcome_row`・`summarize` を足し、`record_run` は `append` を使う。配分の表は `kind: run` の行だけを読み続ける
- **満たす受け入れ条件:** 無し（後のタスクが使う部品、または後の確認の基準になるテスト）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 12: 効き目の測定と基準を作る
- **対象ファイル:** `src/ndf/domains/crossrefactor/effect.py`・`src/ndf/domains/crossrefactor/effect_decide.py`・`contracts/limits/cross-refactoring.effect-floor.json`・`contracts/schemas/limits.schema.json`・`pyproject.toml`・`uv.lock`・`tests/domains/crossrefactor/test_effect.py`
- **変更内容:** 依存 `lizard==1.26.1` を足し、`screen`・`after_of`・`totals`・`functions`・`measure`・`exists`・`screen_items`・`record_after` を作る。基準の値は上限の方針に置く。`uv.lock` の行は見込みに数えない
- **満たす受け入れ条件:** 無し（後のタスクが使う部品、または後の確認の基準になるテスト）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 13: 静的解析の失敗の分類と原因の特定を作る
- **対象ファイル:** `src/ndf/domains/crossrefactor/lint_decide.py`・`tests/domains/crossrefactor/test_lint_gate.py`
- **変更内容:** `lint_suites`・`classify`・`culprit`・`undo_candidates` を作る
- **満たす受け入れ条件:** 無し（後のタスクが使う部品、または後の確認の基準になるテスト）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 14: 静的解析を実行して直すか取り消す部品を作る
- **対象ファイル:** `src/ndf/domains/crossrefactor/lint_gate.py`・`src/ndf/domains/crossrefactor/prompt_decide.py`・`tests/domains/crossrefactor/test_lint_gate.py`・`tests/domains/crossrefactor/test_prompt_decide.py`
- **変更内容:** `check`・`find_culprit`・`enforce`・`settle_undo` と、違反を直す指示文 `prompt_decide.lint_fix` を作る。`enforce` は修正担当の直しに対象範囲と保護するファイルの検査を当てる。直らなければ原因の項目を戻し、原因の組が無ければ違反が消えるまで新しい順に戻す（Task 26 の部品）。自分の組をすべて戻しても残る違反は、suite の名前を返す
- **満たす受け入れ条件:** 4879:10・4879:11・4879:14
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 15: 終わり方を決める関数を作る
- **対象ファイル:** `src/ndf/domains/crossrefactor/ending_decide.py`・`tests/domains/crossrefactor/test_ending.py`
- **変更内容:** `prior_failures`・`own_failures`・`decide`・`decide_local` を、設計書の「終わり方の判定」の 2 つの表の順に作る
- **満たす受け入れ条件:** 4879:8
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 16: 終了処理を終わり方の判定へ切り替える
- **対象ファイル:** `src/ndf/domains/crossrefactor/closing.py`・`src/ndf/domains/crossrefactor/drive.py`・`src/ndf/domains/crossrefactor/cli.py`・`src/ndf/domains/crossrefactor/final_gate.py`・`src/ndf/domains/crossrefactor/final_gate_decide.py`・`src/ndf/domains/crossrefactor/local_gate.py`・`src/ndf/domains/crossrefactor/prompt_decide.py`・`tests/domains/crossrefactor/_drive_world.py`・`tests/domains/crossrefactor/test_drive.py`・`tests/domains/crossrefactor/test_gate_and_probe.py`・`tests/domains/crossrefactor/test_prompt_decide.py`・`tests/domains/crossrefactor/test_refactor_cli.py`
- **変更内容:** `conclude`・`hand_off`・`ending_output` を作る。直しの上限で自分の失敗が残れば、Task 26 の部品で原因の項目だけを戻して次の周へ進み、自分の組をすべて戻しても落ちるか、新しい順の戻しが周の上限に達すれば、push して停止 `pr_ci_failed` で渡す（`hand_off`）。`hand_off` は新しい順の戻しの記録（`blame`）を `finish_blame(cleared=False)` で消し、結果 JSON の `metrics.failed_tests` に落ちたものの名前を書く。終わり方の見送りは、残る組の数でなく、採った項目のうち戻していないものの数（`kept`）が 0 かで決める。`_steps`・`_summary`・`_done` と `cli._run` を 3 つの終わり方に合わせる。push の前に `lint_gate.enforce` を呼ぶ。`run_gate`・`ensure_mergeable`・`final_gate_decide.cause` を削除し、`check_fix` は記録を返す。停止の記録は必ず `status` を持つ。`final_fix` の指示文を「テストと検査」にする。手元の経路は Task 20 まで今の `run_local_gate` を呼び、`check_fix` の戻り値を今と同じ停止にする
- **満たす受け入れ条件:** 4879:1・4879:6・4879:7・4879:8・4879:9・4879:10・4879:11・4879:13・4879:16・4879:19・4879:27・4879:30
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 17: 開始時のテストの失敗を担当の起動と push の前に確かめる
- **対象ファイル:** `src/ndf/domains/crossrefactor/closing.py`・`src/ndf/domains/crossrefactor/drive.py`・`src/ndf/adapters/github_actions.py`・`tests/domains/crossrefactor/test_drive.py`・`tests/adapters/test_github_actions.py`
- **変更内容:** `start_failed` を作り、提案の前と最初の実装の前と、最初の push の前の静的解析（`enforce`）の前は待たずに、最初の push の直前は待って読む。そのコミットで初めての失敗なら、`github_actions.rerun_failed_jobs`（新設）で失敗したジョブを 1 回だけ実行し直す。`baseline.reruns` に記録して、終わっていないものとして扱う（`ci-fix` は CI を実行し直さないので、一時的な失敗で人へ戻らないようにする）。実行し直した後も失敗が分かれば、担当を起動せず push もせずに停止 `pr_ci_failed` で `ci-fix` へ渡し、状態と作業場所の自分のコミットを残す。計画の前に止まる場合もコメントを書く。待ちの上限で実行中のチェックが残れば停止する。読むコミットは、開始の後にマージした PR の先頭のうち自分のコミットを含まない一番新しいもの（無ければ開始時の先頭）にし、直した後の打ち直しが直したチェックを読んで続く
- **満たす受け入れ条件:** 4879:8・4879:29
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 18: 計画のコメントと完了報告の本文を作り直す
- **対象ファイル:** `src/ndf/domains/crossrefactor/report_decide.py`・`src/ndf/adapters/publish.py`・`tests/domains/crossrefactor/test_report.py`・`tests/adapters/test_publish.py`
- **変更内容:** `plan_comment` に終わり方・マージの有無・見送った提案のすべての理由・効き目・落ちたチェックを載せ、上限を超えても 1 件で全行を残す。`Publisher.edit_comment` を足す
- **満たす受け入れ条件:** 4879:23
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 19: 計画のコメントを 1 件に保って計画の時点から書く
- **対象ファイル:** `src/ndf/domains/crossrefactor/closing.py`・`src/ndf/domains/crossrefactor/drive.py`・`tests/domains/crossrefactor/_drive_world.py`・`tests/domains/crossrefactor/test_drive.py`
- **変更内容:** `post_plan_comment`・`publish` を作り、`Ports.comment` を作成と編集の形にする。計画ができた時点で書き、出口のたびに編集する。出口で `outcome` の行を履歴へ足す
- **満たす受け入れ条件:** 4879:24
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 20: 手元の経路を終わり方の判定へ切り替える
- **対象ファイル:** `src/ndf/domains/crossrefactor/local_gate.py`・`src/ndf/domains/crossrefactor/closing.py`・`src/ndf/domains/crossrefactor/final_gate.py`・`tests/domains/crossrefactor/test_local_gate.py`・`tests/domains/crossrefactor/test_local_gate_timeout.py`・`tests/domains/crossrefactor/test_drive_local.py`
- **変更内容:** `run_local_gate`・`_resend_sent`・`_compare` を `decide_local` で進める。直しの上限では Task 26 の部品で原因の項目を戻し、保護するファイルを変えた組はその組だけを戻す。基準側でも落ちる suite と、組をすべて戻しても落ちる suite は停止 `pr_local_failed` で `fix` へ渡す。保護するファイルの確かめは、Task 10 で足した `own_changed` で記録の組だけを見る。`--pushed-out` には PR の先頭を書く
- **満たす受け入れ条件:** 4879:6・4879:8・4879:9・4879:30
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 21: 効き目の基準と前の取り消しの理由を計画と検証へつなぐ
- **対象ファイル:** `src/ndf/domains/crossrefactor/drive.py`・`src/ndf/domains/crossrefactor/items_decide.py`・`src/ndf/domains/crossrefactor/prompt_decide.py`・`skills/cross-refactoring/prompts/add-tests.md`・`skills/cross-refactoring/prompts/implement.md`・`skills/cross-refactoring/prompts/fix.md`・`skills/cross-refactoring/prompts/final-fix.md`・`tests/domains/crossrefactor/test_effect.py`・`tests/domains/crossrefactor/test_prompt_decide.py`・`tests/domains/crossrefactor/test_drive.py`
- **変更内容:** `_plan` は予算の選び方の前に `screen_items` を当て、`_verify` は `record_after` と `rejected` の行を書く。提案と計画の指示文に前の取り消しと新しい欄を足す。指示のテンプレートから `Item-Id` の記述を削る
- **満たす受け入れ条件:** 4879:20・4879:21・4879:22・4879:25
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 22: 担当のログと退避の参照を片付け、履歴の集計を読めるようにする
- **対象ファイル:** `src/ndf/domains/crossrefactor/workspace.py`・`src/ndf/domains/crossrefactor/launch.py`・`src/ndf/domains/crossrefactor/drive.py`・`src/ndf/domains/crossrefactor/cli.py`・`contracts/limits/cross-refactoring.saved-ref.keep.json`・`contracts/schemas/io/refactor.args.schema.json`・`contracts/schemas/io/refactor.result.schema.json`・`docs/contracts/commands.md`・`tests/domains/crossrefactor/test_workspace_gate.py`・`tests/domains/crossrefactor/test_refactor_cli.py`
- **変更内容:** `owned_files`・`record_owned`・`release_logs`・`sweep_refs` を作り、`release` と期限の掃除につなぐ。`release` は作業場所を外す前に `save_unsent` を呼び、保存できなければ外さない。`ndf refactor history` を足す。コマンドの仕様書は `ndf check --write-spec` で作り直す
- **満たす受け入れ条件:** 4879:22・4879:26
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 23: 終わり方の出力の語彙と承認資料の欄を足す
- **対象ファイル:** `contracts/schemas/result.schema.json`・`contracts/schemas/io/refactor.result.schema.json`・`contracts/workflow/context.schema.json`・`contracts/workflow/stages/refactor.json`・`src/ndf/progress/gate/asking.py`・`skills/development-workflow/references/approval-request.md`・`tests/progress/gate/test_gate_sections.py`
- **変更内容:** `outputs.refactor_ending` を結果の出力の語彙・文脈・工程の定義（`optional_outputs` にも）に足し、承認資料に「リファクタリングの終わり方」のセクションを足す。値を出すのは Task 16 で、値が無ければセクションは出ない
- **満たす受け入れ条件:** 4879:7
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 24: 既定の起動をブランチとマージ先を渡す形にする
- **対象ファイル:** `src/ndf/core/route/launch_scripts.py`・`src/ndf/progress/refactor_values.py`・`tests/route/test_templates.py`・`tests/progress/test_invoke_refactor.py`
- **変更内容:** `refactor_launch` は `ndf refactor run` の並びを返し、`REFACTOR_WITH_PR` とそのテストを削除する。`_default_launch` はマージ先の名前を渡し、`test.ci.check` があれば `--ci-test` を足す
- **満たす受け入れ条件:** 4879:17・4879:18
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 25: 手順書とこのリポジトリの設定を合わせる
- **対象ファイル:** `skills/cross-refactoring/SKILL.md`・`skills/cross-refactoring/docs/01-state-and-propose.md`・`skills/cross-refactoring/docs/02-plan-and-implement.md`・`skills/cross-refactoring/docs/04-verify-and-report.md`・`.ndf/project.json（根）`
- **変更内容:** 手順書に、省ける引数・3 つの終わり方・原因の項目だけを戻すこと・打ち直し・静的解析・効き目の基準を書く。単独起動で `pr_ci_failed`・`pr_local_failed` に止まった後に、`ci-fix`・`fix` で直して push してから打ち直す手順も書く。「停止したら取り消さずに人へ渡す」の記述を直す。`.ndf/project.json` に詳細設計書の「設定と手順書」の表の値を足す（利用者の設定の書き換えで、設計の承認で見る）。足した suite のコマンドは、書いた後に実行して確かめる
- **満たす受け入れ条件:** 4879:7・4879:12・4879:25
- **進め方:** テスト駆動は適用しない（文書と設定。手順書の文言を照合するテストは書かない）。条件 7・25 は読んで確かめ、条件 12 は違反を 1 件ずつ作って手元で落ちることを確かめる

### Task 26: 原因の項目を探して戻す部品を作る
- **対象ファイル:** `src/ndf/domains/crossrefactor/culprit_decide.py`・`src/ndf/domains/crossrefactor/culprit_gate.py`・`contracts/limits/cross-refactoring.blame-rounds.json`・`tests/domains/crossrefactor/test_culprit.py`
- **変更内容:** `live_segments`・`probe_for`・`next_newest`・`settle_blame` と、`bisect`・`revert_culprit`・`step_newest`・`finish_blame`・`settle` を作る。手元で再現できる落ちは二分探索で原因の組だけを戻し、再現できない落ちは新しい順に 1 組ずつ戻す（CI の経路は上限の方針 `cross-refactoring.blame-rounds` の 3 周まで）。新しい順の戻しで落ちが消えた項目は `suspected` にし、`rejected` の行は二分探索で決めた原因にだけ書く。打ち消しは Task 8、二分探索は Task 13 の `culprit`、`rejected` の行は Task 11 の部品を使う。原因でない組が残ることを実際の git のリポジトリで確かめる
- **満たす受け入れ条件:** 無し（後のタスクが使う部品、または後の確認の基準になるテスト）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 27: PR の落ちを直す担当へ渡す枝をプランに足す
- **対象ファイル:** `contracts/templates/cross-refactoring.json`・`contracts/templates/check.json`・`src/ndf/domains/crossrefactor/cli.py`・`src/ndf/domains/crossrefactor/closing.py`・`contracts/schemas/io/refactor.args.schema.json`・`contracts/schemas/io/refactor.result.schema.json`・`docs/contracts/commands.md`・`tests/route/test_templates.py`・`tests/domains/crossrefactor/test_refactor_cli.py`
- **変更内容:** 2 つのプランの `refactor` のステップに `--result` と `--pushed-out` を足す。`pr_ci_failed` は `ci-fix`、`pr_local_failed` は `fix` を起動する枝を足す。枝は `ndf route repeat` → `follow` → CI の経路だけ `ci`（`ndf ci watch`）→ worker → `push` → `refactor` の順に進む。`ci` のステップがすべて通れば worker を起動せずに `refactor` へ戻る。`cross-refactoring` のプランの `params` に `ci_budget`・`required`・`tests` を足す。`closing.hand_off` は結果 JSON の `metrics.handoff` に開始時の先頭・マージの記録・自分のコミットの組・落ちた suite を書く。`ndf refactor run` に `--result` を足し、`--pushed-out` を CI の経路でも受ける。コマンドの仕様書は `ndf check --write-spec` で作り直す
- **満たす受け入れ条件:** 4879:29・4879:30・4879:31
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 28: 直す担当 `ci-fix`・`fix` に、保存先の結果のファイルと前からの落ちの手順を渡す
- **対象ファイル:** `contracts/worker/kinds.json`・`contracts/worker/test-weakening.json`*・`src/ndf/core/worker.py`・`src/ndf/core/worker_fix.py`*・`tests/worker/test_worker_fix.py`*・`tests/worker/test_rules.py`・`tests/worker/test_delegate.py`
- **変更内容:** `kinds.json` の `ci-fix`・`fix` に `reads` を足し、`summary` を直す。`worker_fix.py` に `fix_rules`・`state_reads`・`weakened`・`origin_missing` を作り、`KIND_RULES` の `ci-fix` の行をそこへ移す（`worker.py` は 989 行で上限に近い）。`system_prompt` は前からの落ちの手順と在る結果のファイルを載せ、`ndf worker run` は起動の前の HEAD との差分でテストを消したか skip の印を足した直しを `gate` に変え、`failure_origin` の無い済んだ結果で再起動する。弱めた直しの検出は実際の Git のリポジトリで確かめる
- **満たす受け入れ条件:** 4879:31・4879:32
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

## レビューの単位

単位の外: #4879:28（リリース後、リリース後テスト）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 駆動の分割 | Task 1・2 | 4879:27 | 580 | 1 | 無し | 1 |  |
| 共通の部品 | Task 3・4 | 無し | 320 | 1 | 無し | 2 |  |
| 取り込みのマージ | Task 5 | 無し | 250 | 2 | 駆動の分割（分割した closing.py の取り込みを書き換える）、共通の部品（merge_in を使う） | 8 |  |
| 最終ゲートの周の部品 | Task 6 | 4879:19 | 220 | 3 | 取り込みのマージ（send の新しい形で 1 周を組み、同じ final_gate.py を変える） | 13 |  |
| 再開の判定 | Task 7 | 無し | 320 | 1 | 無し | 3 |  |
| 打ち消し | Task 8 | 無し | 320 | 2 | 共通の部品（save_ref と途中の操作の判定を使う） | 9 |  |
| 対象の準備 | Task 9 | 無し | 480 | 3 | 駆動の分割（target.py へ移した取得の関数をまとめる）、共通の部品（merge_in を使う）、再開の判定（decide_workspace を使い、同じテストのファイルに足す）、打ち消し（resume_undo を使う） | 14 |  |
| 再開への切り替え | Task 10 | 4879:2・4879:3・4879:4・4879:5・4879:15・4879:17・4879:18 | 620 | 4 | 対象の準備（駆動が対象の準備の関数を呼ぶ）、取り込みのマージ（作業場所にマージのコミットができるので、載せ直しをやめた後でないと push できない） | 16 |  |
| 履歴の行 | Task 11 | 無し | 280 | 1 | 無し | 4 |  |
| 効き目の測定 | Task 12 | 無し | 450 | 1 | 無し | 5 |  |
| 静的解析の分類 | Task 13 | 無し | 230 | 1 | 無し | 6 |  |
| 原因の探索 | Task 26 | 無し | 390 | 3 | 打ち消し（undo と try_undo を使う）、静的解析の分類（culprit と undo_candidates を使う）、履歴の行（rejected の行を書く） | 15 |  |
| 静的解析の確かめ | Task 14 | 4879:10・4879:11・4879:14 | 450 | 4 | 静的解析の分類（分類と原因の特定の関数を使い、同じテストのファイルに足す）、打ち消し（原因の項目の取り消しに使う）、履歴の行（rejected の行を書く）、原因の探索（原因の組が無い違反を新しい順に戻すのに使う） | 17 |  |
| 終わり方の判定 | Task 15 | 4879:8 | 380 | 2 | 共通の部品（終わり方の語を使い、同じテストのファイルに足す） | 10 |  |
| 出力の語彙と承認資料 | Task 23 | 4879:7 | 220 | 2 | 共通の部品（終わり方の表示の名前を使う） | 11 |  |
| コメントの本文 | Task 18 | 4879:23 | 330 | 2 | 効き目の測定（完了報告が効き目の合計を使う）、共通の部品（終わり方の語を使う） | 12 |  |
| コメントを書く出口 | Task 19 | 4879:24 | 270 | 5 | コメントの本文（新しい本文と edit_comment を使う）、再開への切り替え（同じ drive.py と closing.py を変える）、履歴の行（outcome の行を足す） | 18 |  |
| 終了処理の切り替え | Task 16 | 4879:1・4879:6・4879:7・4879:8・4879:9・4879:10・4879:11・4879:13・4879:16・4879:19・4879:27・4879:30 | 900 | 6 | 再開への切り替え（記録の組と merge_recorded を使う）、最終ゲートの周の部品（gate_once を回す）、静的解析の確かめ（enforce を push の前に呼び、同じ prompt_decide.py を変える）、終わり方の判定（decide で次の手を決める）、コメントを書く出口（出口の publish を使い、同じ closing.py を変える）、出力の語彙と承認資料（結果の outputs.refactor_ending の形を先に持つ）、原因の探索（直しの上限で原因の項目を戻すのに使う） | 20 |  |
| 開始時の確かめ | Task 17 | 4879:8・4879:29 | 290 | 7 | 終了処理の切り替え（hand_off を使い、同じ closing.py を変える） | 21 |  |
| 手元の経路 | Task 20 | 4879:6・4879:8・4879:9・4879:30 | 600 | 8 | 開始時の確かめ（同じ closing.py を変える）、原因の探索（手元の経路で原因の項目を戻すのに使う） | 22 |  |
| 効き目と学びの接続 | Task 21 | 4879:20・4879:21・4879:22・4879:25 | 380 | 8 | 開始時の確かめ（同じ drive.py と prompt_decide.py を変える）、効き目の測定（screen_items と record_after を使う）、履歴の行（rejected の行を読み書きする） | 23 |  |
| 片付けと集計 | Task 22 | 4879:22・4879:26 | 450 | 9 | 効き目と学びの接続（同じ drive.py を変える）、出力の語彙と承認資料（同じ refactor.result.schema.json を変える）、履歴の行（summarize を使う） | 24 |  |
| 起動の組み立て | Task 24 | 4879:17・4879:18 | 260 | 5 | 再開への切り替え（--pr と --scope を省ける run が要る） | 19 |  |
| 直す担当の手順 | Task 28 | 4879:31・4879:32 | 380 | 1 | 無し | 7 |  |
| PR の落ちの枝 | Task 27 | 4879:29・4879:30・4879:31 | 320 | 10 | 開始時の確かめ（run が pr_ci_failed で止まる）、手元の経路（run が pr_local_failed で止まる）、片付けと集計（同じ cli.py・refactor.args.schema.json・commands.md を変える）、起動の組み立て（同じ test_templates.py を変える）、直す担当の手順（ci-fix・fix が読む結果のファイルの名前と handoff の読み方を先に持つ） | 25 |  |
| 手順書と設定 | Task 25 | 4879:7・4879:12・4879:25 | 330 | 11 | 手元の経路（手元の経路の終わり方を書く）、片付けと集計（片付けと history を書く）、起動の組み立て（起動の引数を書く）、PR の落ちの枝（直す担当へ渡す手順を書く）、直す担当の手順（直す担当の前からの落ちの手順を書く） | 26 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 駆動の分割、共通の部品、再開の判定、履歴の行、効き目の測定、静的解析の分類、直す担当の手順 | 駆動の分割: 共通の部品、再開の判定、打ち消し、履歴の行、効き目の測定、静的解析の分類、原因の探索、静的解析の確かめ、終わり方の判定、出力の語彙と承認資料、コメントの本文、直す担当の手順<br>共通の部品: 駆動の分割、再開の判定、履歴の行、効き目の測定、静的解析の分類、直す担当の手順<br>再開の判定: 駆動の分割、共通の部品、取り込みのマージ、最終ゲートの周の部品、打ち消し、履歴の行、効き目の測定、静的解析の分類、原因の探索、静的解析の確かめ、終わり方の判定、出力の語彙と承認資料、コメントの本文、直す担当の手順<br>履歴の行: 駆動の分割、共通の部品、取り込みのマージ、最終ゲートの周の部品、再開の判定、打ち消し、対象の準備、再開への切り替え、効き目の測定、静的解析の分類、終わり方の判定、出力の語彙と承認資料、コメントの本文、起動の組み立て、直す担当の手順<br>効き目の測定: 駆動の分割、共通の部品、取り込みのマージ、最終ゲートの周の部品、再開の判定、打ち消し、対象の準備、再開への切り替え、履歴の行、静的解析の分類、原因の探索、静的解析の確かめ、終わり方の判定、出力の語彙と承認資料、起動の組み立て、直す担当の手順<br>静的解析の分類: 駆動の分割、共通の部品、取り込みのマージ、最終ゲートの周の部品、再開の判定、打ち消し、対象の準備、再開への切り替え、履歴の行、効き目の測定、終わり方の判定、出力の語彙と承認資料、コメントの本文、コメントを書く出口、起動の組み立て、直す担当の手順<br>直す担当の手順: 駆動の分割、共通の部品、取り込みのマージ、最終ゲートの周の部品、再開の判定、打ち消し、対象の準備、再開への切り替え、履歴の行、効き目の測定、静的解析の分類、原因の探索、静的解析の確かめ、終わり方の判定、出力の語彙と承認資料、コメントの本文、コメントを書く出口、終了処理の切り替え、開始時の確かめ、手元の経路、効き目と学びの接続、片付けと集計、起動の組み立て | 無し |
| 2 | 取り込みのマージ、打ち消し、終わり方の判定、出力の語彙と承認資料、コメントの本文 | 取り込みのマージ: 再開の判定、打ち消し、対象の準備、履歴の行、効き目の測定、静的解析の分類、原因の探索、静的解析の確かめ、終わり方の判定、出力の語彙と承認資料、コメントの本文、直す担当の手順<br>打ち消し: 駆動の分割、取り込みのマージ、最終ゲートの周の部品、再開の判定、履歴の行、効き目の測定、静的解析の分類、終わり方の判定、出力の語彙と承認資料、コメントの本文、直す担当の手順<br>終わり方の判定: 駆動の分割、取り込みのマージ、最終ゲートの周の部品、再開の判定、打ち消し、対象の準備、再開への切り替え、履歴の行、効き目の測定、静的解析の分類、原因の探索、静的解析の確かめ、出力の語彙と承認資料、コメントの本文、コメントを書く出口、起動の組み立て、直す担当の手順<br>出力の語彙と承認資料: 駆動の分割、取り込みのマージ、最終ゲートの周の部品、再開の判定、打ち消し、対象の準備、再開への切り替え、履歴の行、効き目の測定、静的解析の分類、原因の探索、静的解析の確かめ、終わり方の判定、コメントの本文、コメントを書く出口、起動の組み立て、直す担当の手順<br>コメントの本文: 駆動の分割、取り込みのマージ、最終ゲートの周の部品、再開の判定、打ち消し、対象の準備、再開への切り替え、履歴の行、静的解析の分類、原因の探索、静的解析の確かめ、終わり方の判定、出力の語彙と承認資料、起動の組み立て、直す担当の手順 | 駆動の分割 → 取り込みのマージ: 分割した closing.py の取り込みを書き換える<br>共通の部品 → 取り込みのマージ: merge_in を使う<br>共通の部品 → 打ち消し: save_ref と途中の操作の判定を使う<br>共通の部品 → 終わり方の判定: 終わり方の語を使い、同じテストのファイルに足す<br>共通の部品 → 出力の語彙と承認資料: 終わり方の表示の名前を使う<br>効き目の測定 → コメントの本文: 完了報告が効き目の合計を使う<br>共通の部品 → コメントの本文: 終わり方の語を使う |
| 3 | 最終ゲートの周の部品、対象の準備、原因の探索 | 最終ゲートの周の部品: 再開の判定、打ち消し、対象の準備、再開への切り替え、履歴の行、効き目の測定、静的解析の分類、原因の探索、静的解析の確かめ、終わり方の判定、出力の語彙と承認資料、コメントの本文、コメントを書く出口、起動の組み立て、直す担当の手順<br>対象の準備: 取り込みのマージ、最終ゲートの周の部品、履歴の行、効き目の測定、静的解析の分類、原因の探索、静的解析の確かめ、終わり方の判定、出力の語彙と承認資料、コメントの本文、直す担当の手順<br>原因の探索: 駆動の分割、取り込みのマージ、最終ゲートの周の部品、再開の判定、対象の準備、再開への切り替え、効き目の測定、終わり方の判定、出力の語彙と承認資料、コメントの本文、コメントを書く出口、起動の組み立て、直す担当の手順 | 取り込みのマージ → 最終ゲートの周の部品: send の新しい形で 1 周を組み、同じ final_gate.py を変える<br>駆動の分割 → 対象の準備: target.py へ移した取得の関数をまとめる<br>共通の部品 → 対象の準備: merge_in を使う<br>再開の判定 → 対象の準備: decide_workspace を使い、同じテストのファイルに足す<br>打ち消し → 対象の準備: resume_undo を使う<br>打ち消し → 原因の探索: undo と try_undo を使う<br>静的解析の分類 → 原因の探索: culprit と undo_candidates を使う<br>履歴の行 → 原因の探索: rejected の行を書く |
| 4 | 再開への切り替え、静的解析の確かめ | 再開への切り替え: 最終ゲートの周の部品、履歴の行、効き目の測定、静的解析の分類、原因の探索、静的解析の確かめ、終わり方の判定、出力の語彙と承認資料、コメントの本文、直す担当の手順<br>静的解析の確かめ: 駆動の分割、取り込みのマージ、最終ゲートの周の部品、再開の判定、対象の準備、再開への切り替え、効き目の測定、終わり方の判定、出力の語彙と承認資料、コメントの本文、コメントを書く出口、起動の組み立て、直す担当の手順 | 対象の準備 → 再開への切り替え: 駆動が対象の準備の関数を呼ぶ<br>取り込みのマージ → 再開への切り替え: 作業場所にマージのコミットができるので、載せ直しをやめた後でないと push できない<br>静的解析の分類 → 静的解析の確かめ: 分類と原因の特定の関数を使い、同じテストのファイルに足す<br>打ち消し → 静的解析の確かめ: 原因の項目の取り消しに使う<br>履歴の行 → 静的解析の確かめ: rejected の行を書く<br>原因の探索 → 静的解析の確かめ: 原因の組が無い違反を新しい順に戻すのに使う |
| 5 | コメントを書く出口、起動の組み立て | コメントを書く出口: 最終ゲートの周の部品、静的解析の分類、原因の探索、静的解析の確かめ、終わり方の判定、出力の語彙と承認資料、起動の組み立て、直す担当の手順<br>起動の組み立て: 最終ゲートの周の部品、履歴の行、効き目の測定、静的解析の分類、原因の探索、静的解析の確かめ、終わり方の判定、出力の語彙と承認資料、コメントの本文、コメントを書く出口、終了処理の切り替え、開始時の確かめ、手元の経路、効き目と学びの接続、片付けと集計、直す担当の手順 | コメントの本文 → コメントを書く出口: 新しい本文と edit_comment を使う<br>再開への切り替え → コメントを書く出口: 同じ drive.py と closing.py を変える<br>履歴の行 → コメントを書く出口: outcome の行を足す<br>再開への切り替え → 起動の組み立て: --pr と --scope を省ける run が要る |
| 6 | 終了処理の切り替え | 終了処理の切り替え: 起動の組み立て、直す担当の手順 | 再開への切り替え → 終了処理の切り替え: 記録の組と merge_recorded を使う<br>最終ゲートの周の部品 → 終了処理の切り替え: gate_once を回す<br>静的解析の確かめ → 終了処理の切り替え: enforce を push の前に呼び、同じ prompt_decide.py を変える<br>終わり方の判定 → 終了処理の切り替え: decide で次の手を決める<br>コメントを書く出口 → 終了処理の切り替え: 出口の publish を使い、同じ closing.py を変える<br>出力の語彙と承認資料 → 終了処理の切り替え: 結果の outputs.refactor_ending の形を先に持つ<br>原因の探索 → 終了処理の切り替え: 直しの上限で原因の項目を戻すのに使う |
| 7 | 開始時の確かめ | 開始時の確かめ: 起動の組み立て、直す担当の手順 | 終了処理の切り替え → 開始時の確かめ: hand_off を使い、同じ closing.py を変える |
| 8 | 手元の経路、効き目と学びの接続 | 手元の経路: 効き目と学びの接続、片付けと集計、起動の組み立て、直す担当の手順<br>効き目と学びの接続: 手元の経路、起動の組み立て、直す担当の手順 | 開始時の確かめ → 手元の経路: 同じ closing.py を変える<br>原因の探索 → 手元の経路: 手元の経路で原因の項目を戻すのに使う<br>開始時の確かめ → 効き目と学びの接続: 同じ drive.py と prompt_decide.py を変える<br>効き目の測定 → 効き目と学びの接続: screen_items と record_after を使う<br>履歴の行 → 効き目と学びの接続: rejected の行を読み書きする |
| 9 | 片付けと集計 | 片付けと集計: 手元の経路、起動の組み立て、直す担当の手順 | 効き目と学びの接続 → 片付けと集計: 同じ drive.py を変える<br>出力の語彙と承認資料 → 片付けと集計: 同じ refactor.result.schema.json を変える<br>履歴の行 → 片付けと集計: summarize を使う |
| 10 | PR の落ちの枝 | PR の落ちの枝: 無し | 開始時の確かめ → PR の落ちの枝: run が pr_ci_failed で止まる<br>手元の経路 → PR の落ちの枝: run が pr_local_failed で止まる<br>片付けと集計 → PR の落ちの枝: 同じ cli.py・refactor.args.schema.json・commands.md を変える<br>起動の組み立て → PR の落ちの枝: 同じ test_templates.py を変える<br>直す担当の手順 → PR の落ちの枝: ci-fix・fix が読む結果のファイルの名前と handoff の読み方を先に持つ |
| 11 | 手順書と設定 | 手順書と設定: 無し | 手元の経路 → 手順書と設定: 手元の経路の終わり方を書く<br>片付けと集計 → 手順書と設定: 片付けと history を書く<br>起動の組み立て → 手順書と設定: 起動の引数を書く<br>PR の落ちの枝 → 手順書と設定: 直す担当へ渡す手順を書く<br>直す担当の手順 → 手順書と設定: 直す担当の前からの落ちの手順を書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | `drive.py` から終了処理と PR の取得を `closing.py`・`target.py` へ移す（Task 1） | `drive.py` は 987 行で上限が 1,000 行である。25 タスクのうち 7 つがこのファイルを触るので、足す前に分ける |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `closing.py` と `drive.py` の状態の読み書き、`final_gate.py` と `local_gate.py` の記録の組み立て、`publish.edit_comment` と cross-review の `PATCH issues/comments` の呼び出し | 複数の単位が同じファイルと同じ形の処理を足す。cross-review の呼び出しは、この変更では置き換えない |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 単位の途中の状態で、マージのコミットを持つ作業場所を載せ直せない | 取り込みをマージにする単位を、再開への切り替えより先に入れる |
| 終了処理の切り替え（Task 16）の差分が上限の 1,000 行に近い | 部品（周・判定・静的解析・コメント・出力の語彙）を前の単位で先に入れ、この単位は呼び替えと削除にする。開始時の確かめと手元の経路は後の単位に分ける |
| 手元で再現できない CI の落ちで、新しい順の戻しが組の数だけ push と CI の待ちを重ねる | 二分探索で再現できる落ち（落ちたテストのファイル・`ci_jobs` の当たる lint の suite）を先に当て、新しい順は残りだけに使う。周の数はリリースの後の `outcome` の行で確かめる（設計書の「未確認のまま残ること」） |
| このリポジトリの静的解析の suite を足すと、前からの違反がある suite で新しい違反が分からない | suite を足す単位で、コマンドが `main` の先頭で通ることを確かめる |

## 切り戻し手順

- 単位ごとの PR を、依存の逆の順に revert する
- 配分の履歴に足す行は新しい `kind` で、配分の表は `kind: run` の行だけを読むので、移行は要らない
- 戻す場合、このリリースで作った未完了の実行は `ndf refactor release` で片付けてから打ち直す

## 完了の定義

- [ ] 受け入れ条件 4879:1〜4879:27・4879:29〜4879:32 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] 受け入れ条件 4879:28 は、リリース後テストで確かめる
- [ ] CI（テストと静的解析）が通る

## 計画の変更の記録

- 設計承認の後の変更（2026-12-01）: 利用者の指摘で、直らない実行の全部の打ち消しを、原因の項目だけを戻す形に変え、開始時の落ちと戻しても残る落ちを既存の worker の種類 `ci-fix`・`fix` へ渡す形に変えた（決定の記録の「設計承認の後の変更」）。この計画では Task 8・14・16・17・20・25 を書き換え、Task 26・27 を足した
- 2 回目の変更（2026-12-01、設計承認ゲート）: 利用者の問い「ci-fix はこれらの新しい責務に対応できるようになっていますか？」に「対応していない」と答え、`ci-fix`・`fix`（既存の worker の種類。CI か手元のテストの落ちを直してコミットする担当）の入力と手順を広げた（決定 21、受け入れ条件 31・32）。この計画では Task 27 を書き換え、Task 28 を足した
