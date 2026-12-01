# #5037: 未公開環境の中で閉じる操作を C1〜C4 の承認の対象から外す

受け入れ条件のハッシュ値: #5037=7e2909a538a8

## 関連リンク

- 要求仕様: [issue-5037-requirements.md](./issue-5037-requirements.md)（元の Issue https://github.com/devbasex/ai-plugins/issues/5037 ）。受け入れ条件は `5037:<番号>` で指す
- 設計書: [issue-5037-design.md](./issue-5037-design.md)。詳細設計書は [issue-5037-design-detail.md](./issue-5037-design-detail.md)。関数の仕様・異常系・単体テストの観点は詳細設計書にある
- モード: `standard`（NDF を使うすべてのプロジェクトの承認の範囲と、`.ndf/` の設定のコントラクトを変えるため）

## 修正対象

詳細設計書の「地図」からコピーする。パスは `plugins/ndf/` からの相対で書き、リポジトリのルートのファイルには `（根）` を付ける。変える中身はタスクにある。テストのファイルは各タスクに書く。

| ファイル | 触るタスク |
| --- | --- |
| `src/ndf/ci_cli.py` | Task 1・12 |
| `src/ndf/ci_args.py` | Task 1 |
| `src/ndf/checks/children.json` | Task 1 |
| `src/ndf/domains/crossreview/drive.py` | Task 2・13・14 |
| `src/ndf/domains/crossreview/drive_ranges.py` | Task 2 |
| `contracts/data/ndf-common-principles.md` | Task 4 |
| `contracts/schemas/ndf-settings/environments.schema.json` | Task 4 |
| `contracts/domains/ndf-files.json` | Task 4・12 |
| `src/ndf/adapters/git.py` | Task 5 |
| `src/ndf/core/route/__init__.py` | Task 12 |
| `src/ndf/core/converge/participants.py` | Task 14 |
| `skills/development-workflow/references/approval-request.md` | Task 16 |
| `src/ndf/domains/records/environments_decide.py` | Task 4 |
| `docs/contracts/files.md` | Task 4 |
| `docs/contracts/ndf-settings.md` | Task 4 |
| `src/ndf/core/production_merge.py` | Task 5・8 |
| `src/ndf/domains/hooks/strict.py` | Task 17 |
| `contracts/hooks/guards.json` | Task 17 |
| `contracts/limits/hook.git-rev-parse.json` | Task 17 |
| `src/ndf/domains/records/environments.py` | Task 5 |
| `src/ndf/domains/records/cli.py` | Task 5 |
| `contracts/domains/entrypoints.json` | Task 5 |
| `contracts/domains/entrypoint-cases.json` | Task 5 |
| `contracts/schemas/io/records.result.schema.json` | Task 5 |
| `contracts/schemas/io/records.args.schema.json` | Task 5 |
| `docs/contracts/commands.md` | Task 5 |
| `src/ndf/progress/model.py` | Task 6 |
| `src/ndf/progress/gate/checks.py` | Task 6・7・9 |
| `src/ndf/progress/store.py` | Task 6 |
| `src/ndf/progress/gate/asking.py` | Task 6・11 |
| `contracts/schemas/mvv-verdict.schema.json` | Task 7 |
| `contracts/schemas/internal/mvv-validation.schema.json` | Task 7 |
| `src/ndf/domains/records/mvv_material_decide.py` | Task 7 |
| `src/ndf/domains/records/mvv_gate.py` | Task 7・9 |
| `src/ndf/domains/records/mvv_decide.py` | Task 7 |
| `src/ndf/core/release_config.py` | Task 8 |
| `src/ndf/core/merge_approval.py` | Task 10 |
| `src/ndf/core/release_approval.py` | Task 10 |
| `src/ndf/progress/approval_decide.py` | Task 10 |
| `src/ndf/progress/gate/targets.py` | Task 11 |
| `src/ndf/progress/gate/answering.py` | Task 11 |
| `src/ndf/domains/release/trail.py` | Task 11 |
| `src/ndf/domains/release/cli.py` | Task 11 |
| `contracts/causes/definition_unapproved.json` | Task 12 |
| `contracts/schemas/result.schema.json` | Task 12・14 |
| `skills/development-workflow/references/production-merge.md` | Task 12 |
| `src/ndf/domains/crossreview/criteria_decide.py` | Task 13 |
| `src/ndf/domains/crossreview/reviewing.py` | Task 13・14 |
| `src/ndf/domains/crossreview/fixer.py` | Task 13・14 |
| `src/ndf/domains/crossreview/verify.py` | Task 13 |
| `contracts/data/review-criteria.json` | Task 14 |
| `src/ndf/domains/crossreview/seats.py` | Task 14 |
| `src/ndf/domains/crossreview/journal.py` | Task 14 |
| `src/ndf/domains/crossreview/report_decide.py` | Task 14 |
| `src/ndf/domains/crossreview/cli.py` | Task 14 |
| `src/ndf/domains/crossrefactor/prompt_decide.py` | Task 15 |
| `src/ndf/domains/crossrefactor/drive.py` | Task 15 |
| `agents/data-analyst.md` | Task 16 |
| `skills/development-workflow/SKILL.md` | Task 16 |
| `skills/development-workflow/references/asking.md` | Task 16 |
| `skills/development-workflow/references/pace.md` | Task 16 |
| `skills/development-workflow/references/project-mvv.md` | Task 16 |
| `skills/development-workflow/references/stage-completeness.md` | Task 16 |
| `skills/decision-request/SKILL.md` | Task 16 |
| `skills/design/SKILL.md` | Task 16 |
| `skills/design/references/decisions.md` | Task 16 |
| `skills/requirements-design/SKILL.md` | Task 16 |
| `skills/fix/SKILL.md` | Task 16 |
| `skills/cross-review/SKILL.md` | Task 16 |
| `skills/cross-review/docs/01-state-and-review.md` | Task 16 |
| `skills/cross-refactoring/SKILL.md` | Task 16 |
| `skills/backlog-refinement/references/research.md` | Task 16 |

見込みの行数は追加と削除の和で、工程が書く `issues/issue-*` と生成するファイル（`docs/contracts/` のページ・`*.args.schema.json`）は数えない。

## タスク分解

### Task 1: ci_cli の引数の定義を別モジュールへ移す
- **対象ファイル:** `src/ndf/ci_cli.py`・`src/ndf/ci_args.py`・`src/ndf/checks/children.json`
- **変更内容:** `_watch_parser`・`_parser`・`_add_merge` と、それだけが使う定数を `ci_args.py` へ移す。振る舞いは変えない。`ci_args.py` は詳細設計の地図に無い。`ci_cli.py` が 995 行で、Task 12 を足すと上限の 1,000 行を超えるために足す。規則 `child-deps` が新しいモジュールのオーナーを求めれば `children.json` の `ci_cli` と同じ子へ載せる
- **満たす受け入れ条件:** 無し（Task 12 を足す前の分割）
- **進め方:** テスト駆動を適用しない（振る舞いを変えない移動で、今ある `tests/adapters/test_ci_cli*.py` が通ることで確かめる）

### Task 2: cross-review の drive の差分の範囲の群を別モジュールへ移す
- **対象ファイル:** `src/ndf/domains/crossreview/drive.py`・`src/ndf/domains/crossreview/drive_ranges.py`
- **変更内容:** `_Ranges`・`_round_ranges`・`_line_start`・`_round_diffs` など差分の範囲を決める群を `drive_ranges.py` へ移す。振る舞いは変えない。`drive_ranges.py` は詳細設計の地図に無い。`drive.py` が 990 行で、Task 13・14 を足すと上限を超えるために足す
- **満たす受け入れ条件:** 無し（Task 13・14 を足す前の分割）
- **進め方:** テスト駆動を適用しない（振る舞いを変えない移動で、今ある `tests/domains/crossreview/` が通ることで確かめる）

### Task 3: 定義の無いプロジェクトの今の振る舞いを固定する退行テスト
- **対象ファイル:** `tests/domains/records/test_mvv_gate_no_environments.py`
- **変更内容:** 定義のファイルを持たないリポジトリで、MVV 判定が承認ゲートを省く条件が今と同じことを固定する。今あるテストファイルは後のタスクが回答の形を変えるので、別のファイルに置く
- **満たす受け入れ条件:** 5037:15
- **進め方:** 今の振る舞いで通るテストを書いてコミットする

### Task 4: 当たる範囲と定義の形と読み取りの判断
- **対象ファイル:** `contracts/data/ndf-common-principles.md`・`contracts/schemas/ndf-settings/environments.schema.json`・`contracts/domains/ndf-files.json`・`src/ndf/domains/records/environments_decide.py`・`tests/domains/records/test_environments.py`・`docs/contracts/files.md`・`docs/contracts/ndf-settings.md`
- **変更内容:** 設計書の「共通原則に足す文」を共通原則へ入れる。定義のスキーマ・保存先の行・`environments_decide.py`（`problems_of`・`definition_of`・`active_names`・`scope_section`・`block`）。`docs/contracts/` の生成するページは作り直す
- **満たす受け入れ条件:** 5037:1・5037:2・5037:3・5037:4・5037:5・5037:12
- **進め方:** 失敗するテスト（詳細設計の「定義の読み取りの判断」の単体テストの観点）→ 通す最小実装 → 整理

### Task 5: 定義の取得と参照コマンド
- **対象ファイル:** `src/ndf/core/production_merge.py`・`src/ndf/domains/records/environments.py`・`src/ndf/adapters/git.py`・`src/ndf/domains/records/cli.py`・`contracts/domains/entrypoints.json`・`contracts/domains/entrypoint-cases.json`・`contracts/schemas/io/records.result.schema.json`・`contracts/schemas/io/records.args.schema.json`・`docs/contracts/commands.md`・`tests/domains/records/test_environments.py`・`tests/domains/records/test_cli.py`
- **変更内容:** `ENVIRONMENTS_FILE`・`start_of`、`Git.remote_default_branch_live`、`environments.py` の `current`・`check_file`、`ndf records environments current / check`、エントリポイントの行と見本。`entrypoint-cases.json`・`records.args.schema.json`・`commands.md` は詳細設計の地図に無い。今あるテストがエントリポイントごとに見本を求め、残り 2 つは生成物なので足す
- **満たす受け入れ条件:** 5037:4・5037:6・5037:7
- **進め方:** 失敗するテスト（起点の決め方の表、作業場所の定義と `branches.base` が効かない、手元の `refs/remotes/<remote>/HEAD` を書き換えても結果が変わらない、取得の失敗は `unreadable`、定義に触れないコミットでブロックが変わらない）→ 通す最小実装 → 整理

### Task 6: 当たらない判定の突き合わせと伏せ方と承認資料の表示
- **対象ファイル:** `src/ndf/progress/model.py`・`src/ndf/progress/gate/checks.py`・`src/ndf/progress/store.py`・`src/ndf/progress/gate/asking.py`・`tests/progress/gate/test_gate_exempted.py`
- **変更内容:** `EXEMPT_ITEM`・`exempted_stored_view`・`mvv_stored_view`、`unmatched_exemptions`・`check_exempted`、`_withheld`、`_verdict_lines`。`check_exempted` を `may_skip` へつなぐのは Task 7。テストは地図の `test_gate_mvv_lines.py` と分けて新しいファイルに置く（Task 7 が回答の形を変える前に単独で通すため）
- **満たす受け入れ条件:** 5037:14
- **進め方:** 失敗するテスト（C5・有効でない名前・形の違う要素が外れる、閲覧範囲を限れない保存先で名前と理由が伏せられる）→ 通す最小実装 → 整理

### Task 7: MVV 判定に当たる範囲を渡し、当たらない判定を受けて記録する
- **対象ファイル:** `contracts/schemas/mvv-verdict.schema.json`・`contracts/schemas/internal/mvv-validation.schema.json`・`src/ndf/domains/records/mvv_material_decide.py`・`src/ndf/domains/records/mvv_gate.py`・`src/ndf/domains/records/mvv_decide.py`・`src/ndf/progress/gate/checks.py`・`tests/domains/records/test_mvv_material.py`・`tests/domains/records/test_mvv_gate.py`・`tests/domains/records/test_mvv_gate_skip.py`・`tests/domains/records/test_mvv_gate_table.py`・`tests/progress/gate/test_gate_mvv_lines.py`・`tests/progress/gate/test_gate_checks.py`・`tests/progress/gate/test_gate_sections.py`・`tests/progress/gate/test_gate_present.py`・`tests/progress/test_run.py`・`tests/progress/test_run_mvv_answers.py`・`tests/domains/records/test_mvv_gate_no_environments.py`
- **変更内容:** 回答のスキーマに `exempted` を必須で足し、`SYSTEM`・`prompt`・`_judge_inputs`・`_judge_pull`・`VERDICT_DETAILS`、`MvvFacts.exempt_names`・`well_formed`・`may_skip`・`note` を変える。回答の形を変えるので、指示・スキーマ・形の確かめを 1 つの単位で入れる。テストの偽の回答には `exempted` を足す（`test_run*.py` と `test_gate_*.py` の一部は地図に無く、偽の回答を持つために足す。形の確かめに掛からないファイルは変えない）
- **満たす受け入れ条件:** 5037:4・5037:9・5037:13・5037:14・5037:15
- **進め方:** 失敗するテスト（材料にブロックが載る、定義に合わない `exempted` は省かない、記録の行とコメントにコピーされる）→ 通す最小実装 → 整理

### Task 8: 定義を変えるマージかの判定
- **対象ファイル:** `src/ndf/core/production_merge.py`・`src/ndf/core/release_config.py`・`tests/core/test_definition_merge_approval.py`
- **変更内容:** `production_of`・`pr_touches`（本番ブランチ宛ての起点との比べと `touches` を含む）、`DefinitionFacts`・`DefinitionMerge`・`definition_selections`・`definition_facts_of`・`definition_merge`・`read_definition_merge`、`ConfigPair`・`_selections`・`read_pair`
- **満たす受け入れ条件:** 5037:8
- **進め方:** 失敗するテスト（詳細設計の判定表、本番ブランチ宛ての持ち込みは真で承認済みの内容を運ぶ PR は偽、値が同じなら要求が増えない、読めなければ真）→ 通す最小実装 → 整理

### Task 9: 定義を変える PR の承認ゲートを省かない
- **対象ファイル:** `src/ndf/progress/gate/checks.py`・`src/ndf/domains/records/mvv_gate.py`・`tests/domains/records/test_mvv_gate_skip.py`
- **変更内容:** `definition_refusal`、`mvv_gate` の `_target`・`_bound`
- **満たす受け入れ条件:** 5037:8
- **進め方:** 失敗するテスト（定義を変える PR は判定が follow でも省かない、head が古いだけの PR と承認済みの定義を本番へ運ぶ PR は省ける）→ 通す最小実装 → 整理

### Task 10: 承認の証跡と提示の値に「定義が変わる」を持たせる
- **対象ファイル:** `src/ndf/core/merge_approval.py`・`src/ndf/core/release_approval.py`・`src/ndf/progress/approval_decide.py`・`tests/core/test_definition_merge_approval.py`
- **変更内容:** `Need`・`DEFINITION_LINE`・`MergeRow.definition` と、行の読み書き・数え方・取り消し。`Fixed.definition`、`_answer_target_of`。`Need` の既定は今の本番の条件にし、呼ぶ側は Task 11・12 まで変えない
- **満たす受け入れ条件:** 5037:8
- **進め方:** 失敗するテスト（行の無い古い証跡は偽、`service:mvv` の行は数えない、工程を開き直すと失効する）→ 通す最小実装 → 整理

### Task 11: 承認ゲートとリリースの提示・回答・コピーに「定義が変わる」を通す
- **対象ファイル:** `src/ndf/progress/gate/asking.py`・`src/ndf/progress/gate/targets.py`・`src/ndf/progress/gate/answering.py`・`src/ndf/domains/release/trail.py`・`src/ndf/domains/release/cli.py`・`tests/progress/gate/test_gate_definition_merge.py`・`tests/domains/release/test_trail_definition.py`
- **変更内容:** `Target.definition`・`material`・`_presented_target_moved`・`TargetReader.read`・`_check_presented`・`_trail_by`・`_post_trail`・`_note_posting`、`now_of`・`_copy_missing`・`_write_copy`・`_Copying`・`release-steps answer` の `Fixed`。テストは新しいファイルに置く（`test_trail.py` は 981 行）
- **満たす受け入れ条件:** 5037:8
- **進め方:** 失敗するテスト（承認資料に定義の行、質問の後に判定が変わった回答は受けない、コピーが値を持つ、利用者でない回答者は断る）→ 通す最小実装 → 整理

### Task 12: ndf ci merge が定義を変えるマージに利用者の承認を求める
- **対象ファイル:** `src/ndf/ci_cli.py`・`contracts/causes/definition_unapproved.json`・`contracts/schemas/result.schema.json`・`skills/development-workflow/references/production-merge.md`・`src/ndf/core/route/__init__.py`・`contracts/domains/ndf-files.json`・`tests/adapters/test_ci_cli_definition.py`
- **変更内容:** `_merge`・`_approval_of`・`_approved_by`・`_approval`・`_unapproved`・`_asking`・`_presented`・`_approval_material`・`_unchanged_target`・`_answer`・`_ask_approval`・`_Rejudge`、停止の種類 `definition_unapproved` と、その `next`（単発の `design-merge`。詳細設計の表）、`next` が書くプランの保存先の行、`route.resolve` の既定の値の置き換え、`production-merge.md`。テストは新しいファイルに置く（`test_ci_cli.py` は 988 行）。生成するコントラクトのページに差分が出れば含める
- **満たす受け入れ条件:** 5037:7・5037:8
- **進め方:** 失敗するテスト（詳細設計の「マージの前の承認の確かめ」の単体テストの観点と、`next` の argv でプランが組める、`ndf ci answer` の後にマージできる）→ 通す最小実装 → 整理

### Task 13: cross-review の指示に当たる範囲と定義のブロックを足す
- **対象ファイル:** `src/ndf/domains/crossreview/criteria_decide.py`・`src/ndf/domains/crossreview/reviewing.py`・`src/ndf/domains/crossreview/fixer.py`・`src/ndf/domains/crossreview/verify.py`・`src/ndf/domains/crossreview/drive.py`・`tests/domains/crossreview/test_crossreview_criteria.py`
- **変更内容:** `reviewer_block`・`fixer_block` に `scope` を足し、`review_prompt`・`_fix_prompt`・`verify.ask`・`_Run` と準備で `environments.current` を 1 回打って渡す
- **満たす受け入れ条件:** 5037:10
- **進め方:** 失敗するテスト（承認済みの MVV が無くても 3 つの指示にブロックが載る）→ 通す最小実装 → 整理

### Task 14: cross-review が当たらない判定を受けて突き合わせ、要約に載せる
- **対象ファイル:** `contracts/data/review-criteria.json`・`contracts/schemas/result.schema.json`・`src/ndf/domains/crossreview/seats.py`・`src/ndf/domains/crossreview/reviewing.py`・`src/ndf/domains/crossreview/fixer.py`・`src/ndf/domains/crossreview/journal.py`・`src/ndf/domains/crossreview/report_decide.py`・`src/ndf/domains/crossreview/drive.py`・`src/ndf/domains/crossreview/cli.py`・`src/ndf/core/converge/participants.py`・`tests/domains/crossreview/test_crossreview_exempted.py`・`tests/domains/crossreview/test_crossreview_report.py`
- **変更内容:** `participants.object_of`・`_SeatResult.exempted`・`_parsed_answer`・`_fix_record`・`apply_fix`・`ingest_exemptions`・`_made_by_ndf`・`comment`・`result_outputs`、ラウンドの記録、`review-criteria.json` と結果のスキーマ。`cli.py` は詳細設計の地図の `crossreview/*.py` に含まれ、`result_outputs` の呼び出し元なので触る。テストは新しいファイルに置く（`test_crossreview_report.py` は 981 行）
- **満たす受け入れ条件:** 5037:13・5037:14
- **進め方:** 失敗するテスト（外れた行は `needs_user`、紐づかない `exempted` は指摘を 1 件、同じ組で増えない、根拠の確かめで閉じない、文字列の配列と配列でない値も残る）→ 通す最小実装 → 整理

### Task 15: cross-refactoring の提案と計画の指示にブロックを足す
- **対象ファイル:** `src/ndf/domains/crossrefactor/prompt_decide.py`・`src/ndf/domains/crossrefactor/drive.py`・`tests/domains/crossrefactor/test_prompt_decide.py`
- **変更内容:** `propose`・`plan` に `scope` を足し、実行の始めに `environments.current` を 1 回打つ
- **満たす受け入れ条件:** 5037:10
- **進め方:** 失敗するテスト（MVV の有無によらずブロックが載る）→ 通す最小実装 → 整理

### Task 16: 手順書とエージェント定義を当たる範囲へ向ける
- **対象ファイル:** `agents/data-analyst.md`・`skills/development-workflow/SKILL.md`・`skills/development-workflow/references/asking.md`・`skills/development-workflow/references/pace.md`・`skills/development-workflow/references/project-mvv.md`・`skills/development-workflow/references/approval-request.md`・`skills/development-workflow/references/stage-completeness.md`・`skills/decision-request/SKILL.md`・`skills/design/SKILL.md`・`skills/design/references/decisions.md`・`skills/requirements-design/SKILL.md`・`skills/fix/SKILL.md`・`skills/cross-review/SKILL.md`・`skills/cross-review/docs/01-state-and-review.md`・`skills/cross-refactoring/SKILL.md`・`skills/backlog-refinement/references/research.md`
- **変更内容:** 詳細設計の「手順書とエージェント定義・用語集」の表のとおり（`production-merge.md` は Task 12）。当たる範囲は書き写さず共通原則を指す。`merged`・`release` の C4 の承認は変えない。用語集の 4 語は設計 PR で足したので変えない
- **満たす受け入れ条件:** 5037:2・5037:11・5037:12
- **進め方:** テスト駆動を適用しない（文書で、`.md` の文言を照合するテストは書かない方針のため）

### Task 17: 手元に定義があるリポジトリの直接のマージを止める
- **対象ファイル:** `src/ndf/domains/hooks/strict.py`・`contracts/hooks/guards.json`・`contracts/limits/hook.git-rev-parse.json`・`tests/domains/hooks/test_strict.py`
- **変更内容:** `_has_definition`、`_judge` の拒否、guard の説明と上限の行
- **満たす受け入れ条件:** 5037:7・5037:8
- **進め方:** 失敗するテスト（詳細設計の「直接のマージを止める hook」の単体テストの観点。定義の無いリポジトリの今のテストはそのまま通す。tree が手元に無い部分 clone は止まる）→ 通す最小実装 → 整理

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ci_cli の分割 | Task 1 | 無し | 250 | 1 | 無し | 1 |  |
| cross-review の drive の分割 | Task 2 | 無し | 300 | 1 | 無し | 2 |  |
| 当たる範囲と定義の形 | Task 3・4 | 5037:1・5037:2・5037:3・5037:4・5037:5・5037:12・5037:15 | 390 | 1 | 無し | 3 |  |
| 定義の取得と参照コマンド | Task 5 | 5037:4・5037:6・5037:7 | 380 | 2 | 当たる範囲と定義の形（environments.current が definition_of・block と定義のスキーマを使う） | 5 |  |
| 当たらない判定の突き合わせと伏せ方 | Task 6 | 5037:14 | 280 | 1 | 無し | 4 |  |
| MVV 判定 | Task 7 | 5037:4・5037:9・5037:13・5037:14・5037:15 | 390 | 3 | 定義の取得と参照コマンド（mvv_gate が environments.current を打つ）、当たらない判定の突き合わせと伏せ方（may_skip が unmatched_exemptions を使い、同じ checks.py を触る） | 6 |  |
| 定義を変えるマージの判定 | Task 8 | 5037:8 | 400 | 3 | 定義の取得と参照コマンド（start_of と ENVIRONMENTS_FILE を使い、同じ production_merge.py を触る） | 7 |  |
| 承認ゲートを省かない検査 | Task 9 | 5037:8 | 140 | 4 | MVV 判定（同じ checks.py と mvv_gate.py を触る）、定義を変えるマージの判定（definition_refusal が DefinitionMerge を受ける） | 10 |  |
| 承認の証跡の値 | Task 10 | 5037:8 | 300 | 4 | 定義を変えるマージの判定（同じ test_definition_merge_approval.py に足し、判定の値を証跡の条件の前提にする） | 11 |  |
| 承認の提示と回答 | Task 11 | 5037:8 | 380 | 5 | 承認の証跡の値（Need・MergeRow.definition・Fixed.definition を使う）、当たらない判定の突き合わせと伏せ方（同じ asking.py を触る）、定義を変えるマージの判定（targets と trail が definition_merge を呼ぶ） | 13 |  |
| cross-review の指示 | Task 13 | 5037:10 | 200 | 3 | cross-review の drive の分割（分割した後の drive.py に足す）、定義の取得と参照コマンド（environments.current のブロックを指示に載せる） | 8 |  |
| cross-review の当たらない判定 | Task 14 | 5037:13・5037:14 | 400 | 4 | cross-review の指示（同じ drive.py・fixer.py・reviewing.py を触り、_Run の有効な名前を使う）、当たらない判定の突き合わせと伏せ方（journal が unmatched_exemptions と EXEMPT_ITEM を使う） | 12 |  |
| マージの前の承認の確かめ | Task 12 | 5037:7・5037:8 | 390 | 6 | ci_cli の分割（分割した後の ci_cli.py に足す）、定義を変えるマージの判定（_merge が definition_merge を打つ）、承認の証跡の値（Need を使って証跡を数える）、承認の提示と回答（承認を書く経路が先に無いと、定義を変える PR を承認してもマージできない）、cross-review の当たらない判定（同じ result.schema.json を触る） | 14 |  |
| cross-refactoring の指示 | Task 15 | 5037:10 | 100 | 3 | 定義の取得と参照コマンド（environments.current のブロックを指示に載せる） | 9 |  |
| 直接のマージを止める | Task 17 | 5037:7・5037:8 | 150 | 7 | 定義の取得と参照コマンド（ENVIRONMENTS_FILE を使う）、マージの前の承認の確かめ（案内する先の ndf ci merge が定義を変えるマージを確かめてから止める） | 15 |  |
| 手順書とエージェント定義 | Task 16 | 5037:2・5037:11・5037:12 | 150 | 8 | MVV 判定（手順書が実装した exempted と記録の形を書く）、承認ゲートを省かない検査（定義の変更を省かないことを書く）、マージの前の承認の確かめ（definition_unapproved の終え方と合わせる）、cross-review の当たらない判定（needs_user の扱いを書く）、cross-refactoring の指示（指示にブロックが載ることを書く）、直接のマージを止める（guard の拒否を手順書に書く） | 16 |  |

単位の外: #5037:16（リリース後、リリース後テスト）

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | ci_cli の分割、cross-review の drive の分割、当たる範囲と定義の形、当たらない判定の突き合わせと伏せ方 | ci_cli の分割: cross-review の drive の分割、当たる範囲と定義の形、定義の取得と参照コマンド、当たらない判定の突き合わせと伏せ方、MVV 判定、定義を変えるマージの判定、承認ゲートを省かない検査、承認の証跡の値、承認の提示と回答、cross-review の指示、cross-review の当たらない判定、cross-refactoring の指示<br>cross-review の drive の分割: ci_cli の分割、当たる範囲と定義の形、定義の取得と参照コマンド、当たらない判定の突き合わせと伏せ方、MVV 判定、定義を変えるマージの判定、承認ゲートを省かない検査、承認の証跡の値、承認の提示と回答、cross-refactoring の指示<br>当たる範囲と定義の形: ci_cli の分割、cross-review の drive の分割、当たらない判定の突き合わせと伏せ方<br>当たらない判定の突き合わせと伏せ方: ci_cli の分割、cross-review の drive の分割、当たる範囲と定義の形、定義の取得と参照コマンド、定義を変えるマージの判定、承認の証跡の値、cross-review の指示、cross-refactoring の指示 | 無し |
| 2 | 定義の取得と参照コマンド | 定義の取得と参照コマンド: ci_cli の分割、cross-review の drive の分割、当たらない判定の突き合わせと伏せ方 | 当たる範囲と定義の形 → 定義の取得と参照コマンド: environments.current が definition_of・block と定義のスキーマを使う |
| 3 | MVV 判定、定義を変えるマージの判定、cross-review の指示、cross-refactoring の指示 | MVV 判定: ci_cli の分割、cross-review の drive の分割、定義を変えるマージの判定、承認の証跡の値、承認の提示と回答、cross-review の指示、cross-review の当たらない判定、マージの前の承認の確かめ、cross-refactoring の指示、直接のマージを止める<br>定義を変えるマージの判定: ci_cli の分割、cross-review の drive の分割、当たらない判定の突き合わせと伏せ方、MVV 判定、cross-review の指示、cross-review の当たらない判定、cross-refactoring の指示<br>cross-review の指示: ci_cli の分割、当たらない判定の突き合わせと伏せ方、MVV 判定、定義を変えるマージの判定、承認ゲートを省かない検査、承認の証跡の値、承認の提示と回答、cross-refactoring の指示<br>cross-refactoring の指示: ci_cli の分割、cross-review の drive の分割、当たらない判定の突き合わせと伏せ方、MVV 判定、定義を変えるマージの判定、承認ゲートを省かない検査、承認の証跡の値、承認の提示と回答、cross-review の指示、cross-review の当たらない判定、マージの前の承認の確かめ、直接のマージを止める | 定義の取得と参照コマンド → MVV 判定: mvv_gate が environments.current を打つ<br>当たらない判定の突き合わせと伏せ方 → MVV 判定: may_skip が unmatched_exemptions を使い、同じ checks.py を触る<br>定義の取得と参照コマンド → 定義を変えるマージの判定: start_of と ENVIRONMENTS_FILE を使い、同じ production_merge.py を触る<br>cross-review の drive の分割 → cross-review の指示: 分割した後の drive.py に足す<br>定義の取得と参照コマンド → cross-review の指示: environments.current のブロックを指示に載せる<br>定義の取得と参照コマンド → cross-refactoring の指示: environments.current のブロックを指示に載せる |
| 4 | 承認ゲートを省かない検査、承認の証跡の値、cross-review の当たらない判定 | 承認ゲートを省かない検査: ci_cli の分割、cross-review の drive の分割、承認の証跡の値、承認の提示と回答、cross-review の指示、cross-review の当たらない判定、マージの前の承認の確かめ、cross-refactoring の指示、直接のマージを止める<br>承認の証跡の値: ci_cli の分割、cross-review の drive の分割、当たらない判定の突き合わせと伏せ方、MVV 判定、承認ゲートを省かない検査、cross-review の指示、cross-review の当たらない判定、cross-refactoring の指示<br>cross-review の当たらない判定: ci_cli の分割、MVV 判定、定義を変えるマージの判定、承認ゲートを省かない検査、承認の証跡の値、承認の提示と回答、cross-refactoring の指示 | MVV 判定 → 承認ゲートを省かない検査: 同じ checks.py と mvv_gate.py を触る<br>定義を変えるマージの判定 → 承認ゲートを省かない検査: definition_refusal が DefinitionMerge を受ける<br>定義を変えるマージの判定 → 承認の証跡の値: 同じ test_definition_merge_approval.py に足し、判定の値を証跡の条件の前提にする<br>cross-review の指示 → cross-review の当たらない判定: 同じ drive.py・fixer.py・reviewing.py を触り、_Run の有効な名前を使う<br>当たらない判定の突き合わせと伏せ方 → cross-review の当たらない判定: journal が unmatched_exemptions と EXEMPT_ITEM を使う |
| 5 | 承認の提示と回答 | 承認の提示と回答: ci_cli の分割、cross-review の drive の分割、MVV 判定、承認ゲートを省かない検査、cross-review の指示、cross-review の当たらない判定、cross-refactoring の指示 | 承認の証跡の値 → 承認の提示と回答: Need・MergeRow.definition・Fixed.definition を使う<br>当たらない判定の突き合わせと伏せ方 → 承認の提示と回答: 同じ asking.py を触る<br>定義を変えるマージの判定 → 承認の提示と回答: targets と trail が definition_merge を呼ぶ |
| 6 | マージの前の承認の確かめ | マージの前の承認の確かめ: MVV 判定、承認ゲートを省かない検査、cross-refactoring の指示 | ci_cli の分割 → マージの前の承認の確かめ: 分割した後の ci_cli.py に足す<br>定義を変えるマージの判定 → マージの前の承認の確かめ: _merge が definition_merge を打つ<br>承認の証跡の値 → マージの前の承認の確かめ: Need を使って証跡を数える<br>承認の提示と回答 → マージの前の承認の確かめ: 承認を書く経路が先に無いと、定義を変える PR を承認してもマージできない<br>cross-review の当たらない判定 → マージの前の承認の確かめ: 同じ result.schema.json を触る |
| 7 | 直接のマージを止める | 直接のマージを止める: MVV 判定、承認ゲートを省かない検査、cross-refactoring の指示 | 定義の取得と参照コマンド → 直接のマージを止める: ENVIRONMENTS_FILE を使う<br>マージの前の承認の確かめ → 直接のマージを止める: 案内する先の ndf ci merge が定義を変えるマージを確かめてから止める |
| 8 | 手順書とエージェント定義 | 手順書とエージェント定義: 無し | MVV 判定 → 手順書とエージェント定義: 手順書が実装した exempted と記録の形を書く<br>承認ゲートを省かない検査 → 手順書とエージェント定義: 定義の変更を省かないことを書く<br>マージの前の承認の確かめ → 手順書とエージェント定義: definition_unapproved の終え方と合わせる<br>cross-review の当たらない判定 → 手順書とエージェント定義: needs_user の扱いを書く<br>cross-refactoring の指示 → 手順書とエージェント定義: 指示にブロックが載ることを書く<br>直接のマージを止める → 手順書とエージェント定義: guard の拒否を手順書に書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | `ci_cli.py` の引数の定義の分割（Task 1）、cross-review の `drive.py` の差分の範囲の群の分割（Task 2） | `ci_cli.py` は 995 行、`drive.py` は 990 行で、この変更の追加で上限の 1,000 行を超える。振る舞いを変えない移動なので、別の単位の PR にして先に流す |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | 「定義が変わる」を提示に固定して比べる処理（`ci_cli.py`・`progress/gate/answering.py`・`progress/gate/asking.py`・`domains/release/trail.py`）、`environments.current` を打ってブロックと名前を持つ処理（`records/mvv_gate.py`・`crossreview/drive.py`・`crossrefactor/drive.py`） | 複数の単位が同じ形の処理を別々に足すため |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 回答のスキーマに `exempted` を必須で足すため、指示・形の確かめ・偽の回答のどれかが古いと MVV 判定が承認ゲートを省かなくなる | Task 7 で 1 つの単位にまとめて入れる。Task 3 の退行テストで定義の無いプロジェクトの条件を固定する |
| 承認を書く経路より先にマージの確かめが入ると、定義を変える PR をマージできない | 「承認の提示と回答」の単位を「マージの前の承認の確かめ」より先にマージする |
| マージの確かめより先に hook が入ると、案内した先の `ndf ci merge` が定義を確かめない | 「直接のマージを止める」の単位を「マージの前の承認の確かめ」の後にマージする |
| `core/route/__init__.py` は 985 行で、Task 12 の追加が 14 行を超えると上限に当たる | 追加は `resolve` の置き換えに限る |
| `crossrefactor/drive.py` は 983 行で、Task 15 の追加が 16 行を超えると上限に当たる | 追加は `environments.current` の呼び出しと受け渡しに限る。超えるなら、組み立てを呼ぶ側の別モジュールへ置く |
| `.ndf/` のほかの設定を変える PR を止める直し（#4471 https://github.com/devbasex/ai-plugins/issues/4471 ）が同じ `progress/gate/checks.py` を触りうる | 先に入った側へ、後の単位がベースを取り込んで合わせる |

## 切り戻し手順

- 単位の PR を後の依存の順の逆に revert する。データの移行は無い
- 定義のファイルを置いたリポジトリは、ファイルを消せば C1〜C4 が当たる扱いに戻る

## 完了の定義

- [ ] 受け入れ条件 5037:1〜15 をすべて満たし、条件ごとに検証手段と結果が対応している（16 はリリース後テストで記録する）
- [ ] 手動確認（マージ前）: 条件 1 は経緯を知らない読み手役の AI に共通原則だけを渡して例 a〜p が全件一致する。条件 5・12〜14 は範囲外の見本（例 a・d・e）と範囲内の見本（例 i・l・m）を MVV 判定にかける
- [ ] `ndf check` と `claude plugin validate .` が通る
- [ ] `standard` の検証の段階（`quality-gates`）を通している
