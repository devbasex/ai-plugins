# #5037: 未公開環境の中で閉じる操作を C1〜C4 の承認の対象から外す

受け入れ条件のハッシュ値: #5037=0ec8c185092e

## 関連リンク

- 要求仕様: [requirements.md](requirements.md)（元の Issue https://github.com/devbasex/ai-plugins/issues/5037 ）。受け入れ条件は `5037:<番号>` で指す
- 設計書: [design.md](design.md)。詳細設計書は [design-detail.md](design-detail.md)。関数の仕様・異常系・単体テストの観点は詳細設計書にある
- モード: `standard`（NDF を使うすべてのプロジェクトの承認の範囲と、`.ndf/` の設定のコントラクトを変えるため）

## 修正対象

詳細設計書の「モジュールマップ」と構成要素ごとの関数の仕様から引き写す。パスは `plugins/ndf/` からの相対で書く。関数の名前と変える中身は各タスクにある。詳細設計書に無いファイルは、表の「変える中身」に足す理由を書く。

| ファイル | 変える中身 |
| --- | --- |
| `contracts/data/ndf-common-principles.md` | C1〜C4 の当たる範囲のセクションを足す（Task 8） |
| `contracts/schemas/ndf-settings/environments.schema.json`（新設） | 定義の形（Task 8） |
| `contracts/domains/ndf-files.json` | 定義のファイルの行（Task 8）と、`definition_unapproved` の `next` が書くプランの行（Task 17） |
| `contracts/domains/entrypoints.json`・`contracts/schemas/io/records.{args,result}.schema.json` | `ndf records environments current / check`（Task 9） |
| `contracts/domains/entrypoint-cases.json` | 詳細設計書に無い。今あるテストがエントリポイントごとに見本を求めるため、参照コマンドの見本を足す（Task 9） |
| `contracts/schemas/mvv-verdict.schema.json`・`contracts/schemas/internal/mvv-validation.schema.json` | 判定役の回答と判定の記録の `exempted`（Task 10） |
| `contracts/schemas/result.schema.json`・`contracts/data/review-criteria.json` | cross-review の `outputs.exempted` と、担当に書かせる `exempted` の形（Task 21） |
| `contracts/schemas/io/ci.{args,result}.schema.json`・`contracts/templates/{params,design-merge,parts/steps}.json` | `ndf ci recheck`・`--checked`・`--ci-record`、`metrics.head`・`required`、単発の `design-merge` の CI の確かめ（Task 16・17） |
| `contracts/causes/definition_unapproved.json`（新設） | 停止の種類の行（Task 17） |
| `contracts/hooks/guards.json`・`contracts/limits/hook.git-rev-parse.json`（新設） | guard の説明と git を起動する時間の上限（Task 24） |
| `src/ndf/progress/model.py`・`src/ndf/progress/gate/checks.py` | 残す形の値と文に組む関数、突き合わせ（Task 7）、MVV 判定の形の確かめ（Task 10）、定義を変える PR の検査（Task 12） |
| `src/ndf/domains/records/environments_decide.py`（新設） | 定義の状態と有効な環境、文を組む、値を伏せる（Task 8） |
| `src/ndf/domains/records/environments.py`（新設）・`src/ndf/domains/records/cli.py` | GitHub への照会で起点の定義を読む、参照コマンド（Task 9） |
| `src/ndf/core/production_merge.py`・`src/ndf/core/release_config.py` | 起点の決め方と照会の選択式（Task 9）、定義を変えるマージかの判定と識別子（Task 11）、マージグループの中の判定（Task 18） |
| `src/ndf/domains/records/{mvv_material_decide,mvv_gate,mvv_decide}.py`・`src/ndf/progress/gate/asking.py` | MVV 判定の指示・材料・記録・承認資料（Task 10）、承認ゲートを省かない検査（Task 12） |
| `src/ndf/core/merge_approval.py`・`src/ndf/core/release_approval.py`・`src/ndf/progress/approval_decide.py` | 証跡の行と提示に固定する値に「定義が変わる」と識別子（Task 13） |
| `src/ndf/core/merge_revocations.py`（新設） | 詳細設計書に無い。`merge_approval.py` が 967 行で上限の 1,000 行を超えるため、取り消しの群を移す（Task 4）。`_not_voided`・`_queued_on_another` の変更は移した先で行う（Task 13） |
| `src/ndf/progress/gate/{asking,targets,answering}.py`・`src/ndf/domains/release/{trail,cli}.py` | 承認ゲートとリリースの提示・回答・コピーに 2 つの値を通す（Task 14） |
| `src/ndf/domains/release/cli_args.py` | 詳細設計書に無い。`domains/release/cli.py` が 1,000 行ちょうどのため、引数を足す関数を今ある `cli_args.py` へ移す（Task 2） |
| `src/ndf/ci_cli.py`・`src/ndf/ci_presented.py` | 提示と回答（Task 15）、CI の確かめ直し（Task 16）、マージの前の承認の確かめ（Task 17） |
| `src/ndf/ci_args.py`（新設） | 詳細設計書に無い。`ci_cli.py` が 988 行のため、引数の定義を移す（Task 1）。足す引数もここに置く（Task 16・17） |
| `src/ndf/domains/release/merge_rejudge.py` | マージの直前の判定し直しで定義の承認を確かめ直す（Task 17） |
| `src/ndf/core/route/__init__.py` | 既定の値の中の `{{名前}}` を置き換える（Task 17） |
| `src/ndf/ci_plan.py`・`src/ndf/ci_queue_check.py` | キューへ入れる前の確かめ、キューの検査で識別子を照らす（Task 18） |
| `src/ndf/domains/release/land.py` | 本番の PR と戻す PR の確かめ、承認の結び付け（Task 19） |
| `src/ndf/domains/release/land_checks.py`（新設） | 詳細設計書に無い。`land.py` が 993 行のため、`Lander` の前にある本番の PR の確かめの関数を移す（Task 3） |
| `src/ndf/domains/crossreview/*.py`・`src/ndf/core/converge/participants.py` | 指示のブロック・伏せ方（Task 20）、`exempted` の受け取りと要約（Task 21）、終わりの確かめ直し（Task 22） |
| `src/ndf/domains/crossrefactor/{prompt_decide,items_decide,report_decide,drive}.py` | 指示のブロック、提案から項目への `exempted` の引き継ぎ、項目の `exempted` の突き合わせと再開時の確かめ直し、伏せた文（Task 23） |
| `src/ndf/domains/crossrefactor/drive_resume.py`（新設） | 詳細設計書に無い。`crossrefactor/drive.py` が 977 行のため、再開の引数の群を移す（Task 5） |
| `src/ndf/domains/hooks/strict.py` | 手元に定義があるリポジトリの直接の `gh pr merge` を止める（Task 24） |
| `src/ndf/checks/children.json` | 詳細設計書に無い。新しいモジュール（`ci_args`・`merge_revocations`）を規則 `child-deps` のオーナーへ載せる（Task 1・4） |
| 手順書・エージェント定義（`agents/`・`skills/`） | 当たる範囲を共通原則へ指す（Task 25） |
| `docs/contracts/{commands,files,ndf-settings}.md` | 生成するページを作り直す（Task 8・9・16・17） |

見込みの行数は追加と削除の和で、生成するファイル（`docs/contracts/` のページ・`*.args.schema.json`）と工程が書く `issues/` の文書は数えない。

## タスク分解

分け方と順番の理由: 変更の種類は機能追加なので、機能の最初に、定義の無いプロジェクトの今の振る舞いを縛る退行テスト（Task 6）を置く。その前に、上限の 1,000 行を超える 5 つのファイルを振る舞いを変えずに分ける（Task 1〜5、下の「リファクタリングの時機」）。機能のタスクは、詳細設計書の依存の向き（`core` → `progress` → `domains` と `ci_*`）に沿って次の順に並べる。

1. 当たらない判定の値と定義の読み取り
2. それを使う MVV 判定・cross-review・cross-refactoring
3. 定義を変えるマージの判定
4. 承認の証跡と提示
5. マージの経路（`ndf ci`・キュー・戻す PR・hook）
6. 手順書

承認を書く経路（Task 13〜15）は、承認を確かめて止める経路（Task 17）より先に置く。逆の順では、定義を変える PR を承認してもマージできない時期ができるためである。

### Task 1: ci_cli の引数の定義を別モジュールへ移す
- **対象ファイル:** `src/ndf/ci_cli.py`・`src/ndf/ci_args.py`・`src/ndf/checks/children.json`
- **変更内容:** `_watch_parser`・`_parser`・`_add_merge`・`_add_merge_options` と、それだけが使う定数を `ci_args.py` へ移す（約 130 行）。振る舞いは変えない。規則 `child-deps` が新しいモジュールのオーナーを求めれば、`children.json` の `ndf.ci_cli` と同じ子へ載せる
- **満たす受け入れ条件:** 無し（Task 15〜18 を足す前の分割）
- **進め方:** テスト駆動を適用しない。振る舞いを変えない移動で、今ある `tests/adapters/test_ci_cli*.py` が通ることで確かめる

### Task 2: release-steps の引数を足す関数を cli_args へ移す
- **対象ファイル:** `src/ndf/domains/release/cli.py`・`src/ndf/domains/release/cli_args.py`
- **変更内容:** `_common`〜`_records_selection`（引数を足す関数、約 130 行）を今ある `cli_args.py` へ移す。振る舞いは変えない
- **満たす受け入れ条件:** 無し（Task 14 を足す前の分割）
- **進め方:** テスト駆動を適用しない。今ある `tests/domains/release/` が通ることで確かめる

### Task 3: land の本番の PR の確かめの関数を別モジュールへ移す
- **対象ファイル:** `src/ndf/domains/release/land.py`・`src/ndf/domains/release/land_checks.py`・参照元（`domains/release/route_decide.py`・`core/merge_method.py`・`ci_plan.py`・`tests/domains/release/test_release_strategy.py`・`test_dispatch.py`・`test_release_approval.py`）
- **変更内容:** `Lander` の前にある `Required`〜`Unrecorded`（約 160 行）を `land_checks.py` へ移し、参照元の import を直す。振る舞いは変えない
- **満たす受け入れ条件:** 無し（Task 19 を足す前の分割）
- **進め方:** テスト駆動を適用しない。今ある `tests/domains/release/` と `tests/adapters/test_ci_cli*.py` が通ることで確かめる

### Task 4: merge_approval の取り消しの群を別モジュールへ移す
- **対象ファイル:** `src/ndf/core/merge_approval.py`・`src/ndf/core/merge_revocations.py`・`src/ndf/checks/children.json`
- **変更内容:** `write_revocations`〜`_other_holders`（取り消しの記録、約 120 行）を `merge_revocations.py` へ移し、参照元の import を直す。振る舞いは変えない。`children.json` の `PM1` に新しいモジュールを載せる
- **満たす受け入れ条件:** 無し（Task 13 を足す前の分割）
- **進め方:** テスト駆動を適用しない。今ある `tests/core/` と `tests/adapters/test_ci_cli*.py` が通ることで確かめる

### Task 5: cross-refactoring の drive の再開の引数の群を別モジュールへ移す
- **対象ファイル:** `src/ndf/domains/crossrefactor/drive.py`・`src/ndf/domains/crossrefactor/drive_resume.py`
- **変更内容:** `_resume_mismatch`〜`_match_of`（再開の引数の突き合わせ、約 105 行）を `drive_resume.py` へ移す。振る舞いは変えない
- **満たす受け入れ条件:** 無し（Task 23 を足す前の分割）
- **進め方:** テスト駆動を適用しない。今ある `tests/domains/crossrefactor/` が通ることで確かめる

### Task 6: 定義の無いプロジェクトの今の振る舞いを固定する退行テスト
- **対象ファイル:** `tests/domains/records/test_mvv_gate_no_environments.py`
- **変更内容:** 定義のファイルを持たないリポジトリで、MVV 判定が承認ゲートを省く条件が今と同じことを固定する。Task 10 が回答の形を変えるので、今あるテストファイルとは別のファイルに置く
- **満たす受け入れ条件:** 5037:15
- **進め方:** 今の振る舞いで通るテストを書いてコミットする

### Task 7: 当たらない判定の値と突き合わせ
- **対象ファイル:** `src/ndf/progress/model.py`・`src/ndf/progress/gate/checks.py`・`tests/progress/gate/test_gate_exempted.py`
- **変更内容:** `model.py` に `EXEMPT_ITEM`・`EXEMPT_OPERATIONS`・`EXEMPT_MATCHED_BY`・`EXEMPT_RESTORE`・`ExemptView`・`exempt_text`・`exempt_lines`。`checks.py` に `ExemptEnv`・`ExemptBasis`・`judge_exemptions`。テストのファイルは詳細設計書に無い。MVV 判定のつなぎ（Task 10）より前に単独で通すため、新しいファイルに置く
- **満たす受け入れ条件:** 5037:14
- **進め方:** 失敗するテスト（詳細設計書の `judge_exemptions`・`exempt_lines` の単体テストの観点）→ 通す最小の実装 → 整理

### Task 8: 当たる範囲と定義の形と読み取りの判断
- **対象ファイル:** `contracts/data/ndf-common-principles.md`・`contracts/schemas/ndf-settings/environments.schema.json`・`contracts/domains/ndf-files.json`・`src/ndf/domains/records/environments_decide.py`・`tests/domains/records/test_environments.py`・`docs/contracts/files.md`・`docs/contracts/ndf-settings.md`
- **変更内容:** 設計書の「共通原則に足す文」を共通原則へ入れる。定義のスキーマと保存先の行。`environments_decide.py` の `problems_of`・`definition_of`・`active_names`・`basis_of`・`scope_section`・`block`・`private_values`・`mask_private`・`unchanged`。生成するページを作り直す
- **満たす受け入れ条件:** 5037:1・5037:2・5037:3・5037:4・5037:5
- **進め方:** 失敗するテスト（詳細設計書の「定義の読み取りの判断」の単体テストの観点）→ 通す最小の実装 → 整理

### Task 9: 定義の取得と参照コマンド
- **対象ファイル:** `src/ndf/core/production_merge.py`・`src/ndf/core/release_config.py`・`src/ndf/domains/records/environments.py`・`src/ndf/domains/records/cli.py`・`contracts/domains/entrypoints.json`・`contracts/domains/entrypoint-cases.json`・`contracts/schemas/io/records.args.schema.json`・`contracts/schemas/io/records.result.schema.json`・`docs/contracts/commands.md`・`tests/domains/records/test_environments.py`・`tests/domains/records/test_cli.py`
- **変更内容:** `ENVIRONMENTS_FILE`・`start_of`、`StartFacts`・`start_selections`・`start_facts_of`・`branch_env_selection`、`environments.py` の `current`・`recheck`・`check_file`、`ndf records environments current / check`、エントリポイントの行と見本
- **満たす受け入れ条件:** 5037:4・5037:6・5037:7
- **進め方:** 失敗するテスト（起点が既定と同じなら照会 1 回、作業場所の定義・`branches.base`・手元の `refs/remotes/<remote>/HEAD` を書き換えても結果が変わらない、照会の失敗は `unreadable`、定義に触れないコミットで `block` が変わらない）→ 通す最小の実装 → 整理

### Task 10: MVV 判定に当たる範囲を渡し、当たらない判定を受けて記録する
- **対象ファイル:** `contracts/schemas/mvv-verdict.schema.json`・`contracts/schemas/internal/mvv-validation.schema.json`・`src/ndf/domains/records/mvv_material_decide.py`・`src/ndf/domains/records/mvv_gate.py`・`src/ndf/domains/records/mvv_decide.py`・`src/ndf/progress/gate/checks.py`・`src/ndf/progress/gate/asking.py`・`tests/domains/records/test_mvv_material.py`・`tests/domains/records/test_mvv_gate.py`・`tests/domains/records/test_mvv_gate_skip.py`・`tests/domains/records/test_mvv_gate_table.py`・`tests/progress/gate/test_gate_mvv_lines.py`
- **変更内容:** 回答のスキーマに `exempted` を必須で足す。`SYSTEM`・`prompt`、`judge_with`・`_judge_inputs`・`_judge_pull`・`_recorded`、`_target` を判定の前へ移して `start_selections` を載せ `_Targeted` を返す、`VERDICT_DETAILS`、`MvvFacts.exempt_basis`・`well_formed`・`check_exempted`・`may_skip`・`note`、`asking._verdict_lines`。回答の形を変えるので、指示・スキーマ・形の確かめを 1 つのタスクで入れる。`test_mvv_gate_table.py` は詳細設計書に無く、偽の回答に `exempted` を足すために触る。形の確かめに掛からないテストは変えない
- **満たす受け入れ条件:** 5037:4・5037:9・5037:13・5037:14・5037:15
- **進め方:** 失敗するテスト（材料にブロックが載る、定義に合わない `exempted` は省かない、記録の行とコメントに残す形で写り、環境の名前が出ない）→ 通す最小の実装 → 整理

### Task 11: 定義を変えるマージかの判定
- **対象ファイル:** `src/ndf/core/production_merge.py`・`src/ndf/core/release_config.py`・`tests/core/test_definition_merge_approval.py`
- **変更内容:** `production_of`・`pr_touches`、`DefinitionFacts`・`DefinitionId`・`DefinitionMerge`・`definition_selections`・`definition_merge`・`read_definition_merge`、`ConfigPair.definition`・`read_pair`
- **満たす受け入れ条件:** 5037:7・5037:8
- **進め方:** 失敗するテスト（詳細設計書の「分岐の条件と結果」の表、本番ブランチ宛ての持ち込みは真で起点の定義を運ぶ PR は偽、値が同じなら照会の要求が増えない、読めなければ真、`ident` の 3 つの決め方）→ 通す最小の実装 → 整理

### Task 12: 定義を変える PR の承認ゲートを省かない
- **対象ファイル:** `src/ndf/progress/gate/checks.py`・`src/ndf/domains/records/mvv_gate.py`・`tests/domains/records/test_mvv_gate_skip.py`
- **変更内容:** `checks.definition_refusal`、`_target` に `definition_selections` を載せて `DefinitionMerge` を返す、`_bound` が判定の前に読んだ値で省かない理由を決める
- **満たす受け入れ条件:** 5037:8
- **進め方:** 失敗するテスト（定義を変える PR は判定が `follow` でも省かない、head が古いだけの PR と起点で承認済みの定義を本番へ運ぶ PR は省ける）→ 通す最小の実装 → 整理

### Task 13: 承認の証跡と提示の値に「定義が変わる」と識別子を持たせる
- **対象ファイル:** `src/ndf/core/merge_approval.py`・`src/ndf/core/merge_revocations.py`・`src/ndf/core/release_approval.py`・`src/ndf/progress/approval_decide.py`・`tests/core/test_definition_merge_approval.py`
- **変更内容:** `Need`・`DEFINITION_LINE`・`DEFINITION_ID_LINE`、`MergeRow` の 2 つの欄と行の読み書き、`_live_approvals`・`merge_judgment`・`write_answer_row`、`_not_voided`・`_queued_on_another`（Task 4 で `merge_revocations.py` へ移した先）。`Fixed` の 2 つの欄と `render_request`・`_fixed_of`・`fixed_mismatch`、`_answer_target_of`。`Need` の既定は今の本番の条件にし、呼ぶ側は Task 14〜19 まで変えない
- **満たす受け入れ条件:** 5037:8
- **進め方:** 失敗するテスト（`Need(False, True)` で利用者の承認で識別子が同じ行だけ数える、`service:mvv` の行は数えない、行の無い古い証跡は偽、工程を開き直すと失効する）→ 通す最小の実装 → 整理

### Task 14: 承認ゲートとリリースの提示・回答・コピーに 2 つの値を通す
- **対象ファイル:** `src/ndf/progress/gate/asking.py`・`src/ndf/progress/gate/targets.py`・`src/ndf/progress/gate/answering.py`・`src/ndf/domains/release/trail.py`・`src/ndf/domains/release/cli.py`・`tests/progress/gate/test_gate_definition_merge.py`・`tests/domains/release/test_trail_definition.py`
- **変更内容:** `Target` の 2 つの欄・`material`・`_presented_target_moved`、`TargetReader.read`、`_check_presented`・`_trail_by`・`_post_trail`・`_note_posting`、`now_of`・`_copy_missing`・`_write_copy`・`_Copying`、`release-steps answer` の `Fixed`。テストのファイルは詳細設計書に無い。`tests/domains/release/test_trail.py` が 981 行で足せないため、新しいファイルに置く
- **満たす受け入れ条件:** 5037:8
- **進め方:** 失敗するテスト（承認資料に定義の行と識別子、質問の後に判定か識別子が変わった回答は受けない、コピーが 2 つの値を持つ、利用者でない回答者は断る、承認の後にマージできる）→ 通す最小の実装 → 整理

### Task 15: ndf ci ask / answer の提示と回答に 2 つの値を通す
- **対象ファイル:** `src/ndf/ci_cli.py`・`src/ndf/ci_presented.py`・`tests/adapters/test_ci_cli_definition_answer.py`
- **変更内容:** `_asking`・`_presented`・`_unchanged_target`・`_answer`、`_ask_approval` の承認の対象に `read_definition_merge` の値を足す。`approval_material`・`write_presented`・`shown_target`
- **満たす受け入れ条件:** 5037:8
- **進め方:** 失敗するテスト（提示のファイルに 2 つの値が書かれる、回答の時点に値が変わっていれば受けない、`ndf ci answer` の後に証跡の行が 2 つの値を持つ）→ 通す最小の実装 → 整理

### Task 16: 単発の design-merge で CI を確かめ直す
- **対象ファイル:** `contracts/templates/params.json`・`contracts/templates/design-merge.json`・`contracts/templates/parts/steps.json`・`src/ndf/ci_cli.py`・`src/ndf/ci_args.py`・`contracts/schemas/io/ci.args.schema.json`・`contracts/schemas/io/ci.result.schema.json`・`docs/contracts/commands.md`・`tests/adapters/test_ci_recheck.py`
- **変更内容:** 詳細設計書の「単発の `design-merge` の CI の確かめ」の表のとおり。`_recheck`（新設）、`_ask_approval` の `--checked`、`_report` の `metrics.head`・`required`、`_answer` の断りを対象の変化（`approval_stale`）と権限（`refused`）に分ける
- **満たす受け入れ条件:** 5037:8
- **進め方:** 失敗するテスト（head が同じなら待たない、チェックの名前が無ければ待たない、前の回が同じ head とチェックを書いていれば待たない、head が違えば同じチェックを新しい head で待ち落ちれば書かずに止まる、`_watch` の `approval_stale` で `ci-recheck` をやり直す、確かめた head と今の head が違えば `approval_stale`、提示の後に head が変わった回答は `approval_stale`、利用者でない回答者は `refused` で止まる）→ 通す最小の実装 → 整理

### Task 17: ndf ci merge が定義を変えるマージに利用者の承認を求める
- **対象ファイル:** `src/ndf/ci_cli.py`・`src/ndf/ci_args.py`・`src/ndf/domains/release/merge_rejudge.py`・`src/ndf/adapters/github_merge.py`・`contracts/causes/definition_unapproved.json`・`contracts/domains/ndf-files.json`・`contracts/templates/parts/steps.json`・`contracts/schemas/io/ci.result.schema.json`・`src/ndf/core/route/__init__.py`・`docs/contracts/files.md`・`tests/adapters/test_ci_cli_definition.py`
- **変更内容:** `_merge` の順（`definition_merge` を `judge_outside` より前に打つ）、`_approval_of`・`_approved_by`・`_unapproved`・`_definition_next`・`_after_merge`・`_merged`、`--ci-record` と `merge` のステップの引数。`merge_rejudge` の `approval`・`Held`・`Rejudge.__call__`・`Rejudge._definition_stop`・`Held.always_rejudge`、送信の直前の照会に定義の選択を載せる `github_merge` の変更。停止の種類 `definition_unapproved` とその `next`、プランの保存先の行、`route.resolve` の既定の値の置き換え
- **満たす受け入れ条件:** 5037:7・5037:8
- **進め方:** 失敗するテスト（詳細設計書の「マージの前の承認の確かめ」の `_merge`・`_unapproved`・`_definition_next`・`Rejudge`・`_after_merge` の単体テストの観点。`next` の argv を `ndf route render` に渡すとプランが組め、どのステップにも `{{` が残らない）→ 通す最小の実装 → 整理

### Task 18: キューへ入れる前とキューの検査で定義の承認を照らす
- **対象ファイル:** `src/ndf/ci_plan.py`・`src/ndf/ci_cli.py`・`src/ndf/ci_queue_check.py`・`src/ndf/core/merge_method.py`・`src/ndf/core/release_config.py`・`tests/adapters/test_ci_queue_definition.py`
- **変更内容:** `merge_method.definition_queue_problem`、`ci_plan.definition_queue_refusal` と、`_merge` の 6 番目での呼び出し。`release_config.group_definition_merge`、`queue_check`・`_definition_refusal`・`_trail_entry`
- **満たす受け入れ条件:** 5037:8
- **進め方:** 失敗するテスト（経路が `SELF` なら止まる、方式が `HEADGREEN` なら止まる、定義に触れない PR は規則を読まない、識別子が違えば失敗、結び付いた承認を取り消せば識別子が同じでも失敗、設定の版が違えば失敗、今のマージ先とグループの中の状態が違えばグループの直前と直後で判定する、結び付きが無く証跡も無ければ GitHub の承認のレビューがあっても失敗、`merge.actor: human` で画面から入れた項目に条件に合う行があれば通る）→ 通す最小の実装 → 整理

### Task 19: 戻す PR の定義の確かめと承認の結び付け
- **対象ファイル:** `src/ndf/domains/release/land.py`・`tests/domains/release/test_land_definition.py`
- **変更内容:** `Lander._sync`・`Lander._sync_again`・`Lander._send_sync`・`Lander._sync_definition_refusal`・`Lander._bind_entry`、本番の PR を送る前の `Lander._production_definition_refusal` と `_land_production` での呼び出し。戻す PR をキューへ入れる前に `merge_method.definition_queue_problem` を通す（Task 18 で足す）。テストのファイルは詳細設計書に無い。今の `land` のテストと分けて、戻す PR の定義の場面だけを置く
- **満たす受け入れ条件:** 5037:8
- **進め方:** 失敗するテスト（起点で消した定義を復活させると `definition_unapproved` で止まる、起点から運んだ定義を戻すだけなら止まらない、キューへ入れると結び付けが書かれる、キューの検査が必須でない戻し先へは送らない、`_sync_again` の新しい head でも確かめと結び付けをやり直す、`approval.via: review` でレビューだけの本番の PR は定義を変えるなら送らない）→ 通す最小の実装 → 整理

### Task 20: cross-review の指示に当たる範囲と定義のブロックを足し、PR へ書く文を伏せる
- **対象ファイル:** `src/ndf/domains/crossreview/criteria_decide.py`・`src/ndf/domains/crossreview/reviewing.py`・`src/ndf/domains/crossreview/fixer.py`・`src/ndf/domains/crossreview/verify.py`・`src/ndf/domains/crossreview/drive.py`・`src/ndf/domains/crossreview/cli.py`・`src/ndf/domains/crossreview/threads.py`・`tests/domains/crossreview/test_crossreview_criteria.py`・`tests/domains/crossreview/test_crossreview_masking.py`
- **変更内容:** `reviewer_block`・`fixer_block` に `scope` を足し、`review_prompt`・`_fix_prompt`・`verify.ask` へ渡す。`_Run` に `definition`・`scope`・`basis` を足し、実行の始めに `environments.current` を 1 回打つ。`_Run.clean` を `run_log.redact` と `mask_private` の重ねにする。PR へ書く口（`cli._github_hub` の `clean` と `threads.GitHubPort`）にも同じ伏せ方を通し、単独の `cross-review report` では定義を 1 回読んで伏せる。`test_crossreview_masking.py` は詳細設計書に無い。偽物の口で公開の経路を確かめる場面を、指示のテストと分けるため新しいファイルに置く
- **満たす受け入れ条件:** 5037:10・5037:14
- **進め方:** 失敗するテスト（承認済みの MVV が無くても 3 つの指示にブロックが載る、`private` の値を引用した指摘はその値だけが置き換わる、その値がインラインの指摘・返信・記録のコメントのどれにも載らない、単独の `cross-review report` の再投稿でも載らない）→ 通す最小の実装 → 整理

### Task 21: cross-review が当たらない判定を受けて突き合わせ、要約に載せる
- **対象ファイル:** `contracts/data/review-criteria.json`・`contracts/schemas/result.schema.json`・`src/ndf/core/converge/participants.py`・`src/ndf/domains/crossreview/seats.py`・`src/ndf/domains/crossreview/fixer.py`・`src/ndf/domains/crossreview/journal.py`・`src/ndf/domains/crossreview/report_decide.py`・`src/ndf/domains/crossreview/cli.py`・`tests/domains/crossreview/test_crossreview_exempted.py`
- **変更内容:** `participants.object_of`、`_SeatResult.exempted`・`_parsed_answer`、`_fix_record`、`FindingJournal.apply_fix`・`ingest_exemptions`・`_made_by_ndf`、`comment`・`result_outputs`、担当に書かせる形と結果のスキーマ。`cli.py` は `result_outputs` の呼び出し元なので触る。テストは詳細設計書の `test_crossreview_report.py` が 981 行で足せないため、新しいファイルに置く
- **満たす受け入れ条件:** 5037:13・5037:14
- **進め方:** 失敗するテスト（合わない行は `outcome` が `fixed` でも `needs_user`、紐づかない `exempted` は指摘を 1 件作り同じ組で増えない、根拠の確かめ直しで閉じない、文字列の配列と配列でない値も残る、要約と記録のコメントに残す形とリンクが載る、再開の前後で別のコミットで受理した行はコミットごとのリンクの下に分かれ、`outputs.exempted` もコミットごとのまとまりになる）→ 通す最小の実装 → 整理

### Task 22: cross-review の終わりに当たらない判定を確かめ直す
- **対象ファイル:** `src/ndf/domains/crossreview/journal.py`・`src/ndf/domains/crossreview/drive.py`・`tests/domains/crossreview/test_crossreview_recheck.py`
- **変更内容:** `FindingJournal.revoke_exemptions`、`_final_recheck`（`environments.recheck` と `unchanged` を使う）。テストのファイルは詳細設計書に無い。終わりの確かめの場面だけを置くため新しいファイルにする
- **満たす受け入れ条件:** 5037:14
- **進め方:** 失敗するテスト（起点が替わらなければ照会 1 回、起点が替わっても新しい起点で有効で名前と記述が同じなら受け入れたまま、`ended` が付いた・対象が差し替わった・照会できないと `needs_user`）→ 通す最小の実装 → 整理

### Task 23: cross-refactoring の指示にブロックを足し、項目の当たらない判定を突き合わせる
- **対象ファイル:** `src/ndf/domains/crossrefactor/prompt_decide.py`・`src/ndf/domains/crossrefactor/items_decide.py`・`src/ndf/domains/crossrefactor/symbols_decide.py`・`src/ndf/domains/crossrefactor/report_decide.py`・`src/ndf/domains/crossrefactor/drive.py`・`tests/domains/crossrefactor/test_prompt_decide.py`・`tests/domains/crossrefactor/test_refactor_exempted.py`
- **変更内容:** 詳細設計書の「cross-refactoring」の関数の仕様のとおり。要点は次のとおり。`propose`・`plan` に `scope` を足し、`plan` は提案の番号と、定義と突き合わせた当たらない判定の文を載せる。`plan` に `basis` を渡して提案の判定を定義と突き合わせて載せる。`merge_proposals`・`plan_items` で提案の番号を振り、`symbols_decide.same_symbol` で項目と同じ関数を指す提案を集めて `exempted` を引き継ぎ、`from` と食い違う項目は見送る。見送った項目を除いて予算を選ぶ。項目を実行する直前の `_recheck_item`。伏せ方は `plan_comment`・`report`・`_summary` の初めに `masked_view` を通して状態の写しを作り、その写しから項目の表・見送りの理由・成立の判定・結果 JSON を組む（`_item_rows` のシグネチャは変えない）。当たらない判定の一覧（`exempt_lines`）は `plan_comment` と `report` が足す。`definition_commits` から伏せ方を組む `_masker`。`test_refactor_exempted.py` は詳細設計書に無い。報告と実行の場面を指示のテストと分けるため新しいファイルに置く
- **満たす受け入れ条件:** 5037:10・5037:14
- **進め方:** 失敗するテスト（MVV の有無によらずブロックが載る、`exempted` を持つ項目は残す形の文だけが載り `reason` が載らない、`private` の値を `reason` へ写した項目は計画のコメントにも完了の報告にもその値が載らない、合わない要素を持つ項目は `deferred`）→ 通す最小の実装 → 整理。あわせて、計画の担当が `exempted` を省いても、関数名を修飾しても、結果を出さず提案で代えても、合わない項目が見送りになること、`from` を確かめられない項目は実行しないこと、計画の指示に生の環境名が載らないこと、別の関数の提案の番号を返した項目と、統合した提案の一部を `from` から省いた項目の扱い、見送った項目が予算を占めないこと、計画の後に環境を公開済みにすると未実行の項目が実行の直前に見送りになること、中断の前に項目がコミットを残していれば `start` まで戻してから見送ること、見送りの理由・成立の判定・結果 JSON・ファイル単位の項目の `symbol` にも `private` の値が載らないこと、再開の前に環境を消しても前の回の値が伏せられること、過去の定義が 1 つでも読めなければ題と理由を出さないことを確かめる

### Task 24: 手元に定義があるリポジトリの直接のマージを止める
- **対象ファイル:** `src/ndf/domains/hooks/strict.py`・`contracts/hooks/guards.json`・`contracts/limits/hook.git-rev-parse.json`・`tests/domains/hooks/test_strict.py`
- **変更内容:** `_has_definition`、`_judge` の拒否、guard の説明と上限の行
- **満たす受け入れ条件:** 5037:7・5037:8
- **進め方:** 失敗するテスト（詳細設計書の「直接のマージを止める hook」の単体テストの観点。定義の無いリポジトリの今のテストはそのまま通す。tree が手元に無い部分 clone は止まる）→ 通す最小の実装 → 整理

### Task 25: 手順書とエージェント定義を当たる範囲へ向ける
- **対象ファイル:** `agents/data-analyst.md`・`skills/development-workflow/SKILL.md`・`skills/development-workflow/references/{asking,pace,project-mvv,approval-request,production-merge,stage-completeness}.md`・`skills/decision-request/SKILL.md`・`skills/design/SKILL.md`・`skills/design/references/decisions.md`・`skills/requirements-design/SKILL.md`・`skills/fix/SKILL.md`・`skills/cross-review/SKILL.md`・`skills/cross-review/docs/01-state-and-review.md`・`skills/cross-refactoring/SKILL.md`・`skills/backlog-refinement/references/research.md`
- **変更内容:** 詳細設計書の「手順書とエージェント定義」の表のとおり。当たる範囲は書き写さず共通原則を指す。`merged`・`release` の C4 の承認は変えない。用語集の 4 語は設計 PR で足したので変えない
- **満たす受け入れ条件:** 5037:2・5037:11・5037:12
- **進め方:** テスト駆動を適用しない。文書の変更で、`.md` の文言を照合するテストは書かない方針のため。条件 12 はマージ前の手動確認（「完了の定義」）で確かめる

## レビューの単位

分け方の理由: 1 つの課題の見込みが約 7,000 行で上限の 1,000 行を超えるため、タスクの依存の向きで分けた。どの単位も単独でテストが通る。上限を超えるファイルの分割（Task 1〜5）はファイルごとに 1 単位にし、機能の単位と別に先に流す。振る舞いを変えない移動を機能の差分と混ぜると、レビューで移動と変更を見分けられないためである。退行テスト（Task 6）は、それが縛る形をまだ変えない「当たらない判定の値と突き合わせ」に束ね、MVV 判定の単位より先に入れる。cross-review は指示・受け取り・終わりの確かめ直しの 3 つに分け、どれも 400 行以下にした。

単位の外: #5037:16（リリース後、リリース後テスト）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ci_cli の引数の分割 | Task 1 | 無し | 280 | 1 | 無し | 1 |  |
| release-steps の引数の分割 | Task 2 | 無し | 270 | 1 | 無し | 2 |  |
| land の確かめの分割 | Task 3 | 無し | 360 | 1 | 無し | 3 |  |
| merge_approval の取り消しの分割 | Task 4 | 無し | 290 | 2 | ci_cli の引数の分割（同じ checks/children.json に新しいモジュールを載せる） | 6 |  |
| cross-refactoring の drive の分割 | Task 5 | 無し | 240 | 1 | 無し | 4 |  |
| 当たらない判定の値と突き合わせ | Task 6・7 | 5037:14・5037:15 | 360 | 1 | 無し | 5 |  |
| 当たる範囲と定義の形 | Task 8 | 5037:1・5037:2・5037:3・5037:4・5037:5 | 380 | 2 | 当たらない判定の値と突き合わせ（block が model の定数から回答の形を組み、basis_of が checks.ExemptBasis を返す） | 7 |  |
| 定義の取得と参照コマンド | Task 9 | 5037:4・5037:6・5037:7 | 380 | 3 | 当たる範囲と定義の形（current が definition_of を使い、同じ test_environments.py に足す） | 8 |  |
| MVV 判定 | Task 10 | 5037:4・5037:9・5037:13・5037:14・5037:15 | 400 | 4 | 定義の取得と参照コマンド（_judge_pull が start_selections と definition_of で定義を読む）、当たらない判定の値と突き合わせ（judge_with が judge_exemptions を、note が exempt_lines を使い、同じ checks.py を触る。退行テストが回答の形を変える前に入っている必要がある） | 9 |  |
| 定義を変えるマージの判定 | Task 11 | 5037:7・5037:8 | 400 | 4 | 定義の取得と参照コマンド（start_of・start_selections を使い、同じ production_merge.py・release_config.py を触る） | 10 |  |
| 承認ゲートを省かない検査 | Task 12 | 5037:8 | 150 | 5 | MVV 判定（同じ mvv_gate.py の _target と checks.py を触る）、定義を変えるマージの判定（definition_refusal が DefinitionMerge を受け、_target が definition_selections を載せる） | 13 |  |
| 承認の証跡の値 | Task 13 | 5037:8 | 330 | 5 | merge_approval の取り消しの分割（分けた後の merge_approval.py と merge_revocations.py に足す）、定義を変えるマージの判定（同じ test_definition_merge_approval.py に足し、識別子が DefinitionId.render の文字列になる） | 14 |  |
| 承認ゲートとリリースの提示と回答 | Task 14 | 5037:8 | 380 | 6 | 承認の証跡の値（Need・MergeRow・Fixed の 2 つの値を使う）、MVV 判定（同じ asking.py を触る）、release-steps の引数の分割（分けた後の release の cli.py に足す） | 16 |  |
| ndf ci の提示と回答 | Task 15 | 5037:8 | 220 | 6 | ci_cli の引数の分割（分けた後の ci_cli.py に足す）、承認の証跡の値（証跡の行に 2 つの値を書く）、定義を変えるマージの判定（提示に read_definition_merge の値を書く） | 17 |  |
| 単発の design-merge の CI の確かめ | Task 16 | 5037:8 | 300 | 7 | ndf ci の提示と回答（同じ ci_cli.py の _ask_approval を触る） | 20 |  |
| ndf ci merge の承認の確かめ | Task 17 | 5037:7・5037:8 | 400 | 8 | 単発の design-merge の CI の確かめ（同じ ci_cli.py・steps.json を触り、_definition_next が ci watch の metrics.head と required を読む）、承認ゲートとリリースの提示と回答（承認を書く経路が先に無いと、定義を変える PR を承認してもマージできない） | 21 |  |
| マージキューの検査 | Task 18 | 5037:8 | 280 | 9 | ndf ci merge の承認の確かめ（_merge の順の 6 番目に definition_queue_refusal を足し、同じ ci_cli.py を触る）、land の確かめの分割（同じ ci_plan.py を触る（分割で import を直した後に definition_queue_refusal を足す）） | 22 |  |
| 戻す PR の確かめ | Task 19 | 5037:8 | 180 | 6 | land の確かめの分割（分けた後の land.py に足す）、承認の証跡の値（Need(False, True) と識別子で証跡を数える） | 18 |  |
| cross-review の指示 | Task 20 | 5037:10・5037:14 | 220 | 4 | 定義の取得と参照コマンド（実行の始めに environments.current を打ち、mask_private で伏せる） | 11 |  |
| cross-review の当たらない判定 | Task 21 | 5037:13・5037:14 | 380 | 5 | cross-review の指示（同じ fixer.py を触り、_Run の basis を使う）、当たらない判定の値と突き合わせ（journal と report_decide が judge_exemptions と exempt_lines を使う） | 15 |  |
| cross-review の終わりの確かめ直し | Task 22 | 5037:14 | 200 | 6 | cross-review の当たらない判定（同じ journal.py を触り、受け入れた判定の行を読む） | 19 |  |
| cross-refactoring の指示と当たらない判定 | Task 23 | 5037:10・5037:14 | 280 | 4 | cross-refactoring の drive の分割（分けた後の drive.py に足す）、定義の取得と参照コマンド（実行の始めに environments.current を打つ）、当たらない判定の値と突き合わせ（項目の exempted を judge_exemptions で置き換え、exempt_lines で載せる） | 12 |  |
| 直接のマージを止める hook | Task 24 | 5037:7・5037:8 | 200 | 9 | 定義の取得と参照コマンド（ENVIRONMENTS_FILE を使う）、ndf ci merge の承認の確かめ（止めた後に案内する ndf ci merge が、定義を変えるマージを先に確かめている必要がある） | 23 |  |
| 手順書とエージェント定義 | Task 25 | 5037:2・5037:11・5037:12 | 170 | 10 | 承認ゲートを省かない検査（定義を変える PR の承認ゲートを省かないことを書く）、マージキューの検査（definition_unapproved の終え方とキューの検査を書く）、戻す PR の確かめ（production-merge.md に戻す PR の止まりを書く）、cross-review の終わりの確かめ直し（needs_user の扱いを書く）、cross-refactoring の指示と当たらない判定（見送りの扱いを書く）、直接のマージを止める hook（guard の拒否を手順書に書く） | 24 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | ci_cli の引数の分割、release-steps の引数の分割、land の確かめの分割、cross-refactoring の drive の分割、当たらない判定の値と突き合わせ | ci_cli の引数の分割: release-steps の引数の分割、land の確かめの分割、cross-refactoring の drive の分割、当たらない判定の値と突き合わせ、当たる範囲と定義の形、定義の取得と参照コマンド、MVV 判定、定義を変えるマージの判定、承認ゲートを省かない検査、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、cross-refactoring の指示と当たらない判定<br>release-steps の引数の分割: ci_cli の引数の分割、land の確かめの分割、merge_approval の取り消しの分割、cross-refactoring の drive の分割、当たらない判定の値と突き合わせ、当たる範囲と定義の形、定義の取得と参照コマンド、MVV 判定、定義を変えるマージの判定、承認ゲートを省かない検査、承認の証跡の値、ndf ci の提示と回答、単発の design-merge の CI の確かめ、戻す PR の確かめ、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、cross-refactoring の指示と当たらない判定<br>land の確かめの分割: ci_cli の引数の分割、release-steps の引数の分割、merge_approval の取り消しの分割、cross-refactoring の drive の分割、当たらない判定の値と突き合わせ、当たる範囲と定義の形、定義の取得と参照コマンド、MVV 判定、定義を変えるマージの判定、承認ゲートを省かない検査、承認の証跡の値、承認ゲートとリリースの提示と回答、ndf ci の提示と回答、単発の design-merge の CI の確かめ、ndf ci merge の承認の確かめ、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、cross-refactoring の指示と当たらない判定、直接のマージを止める hook<br>cross-refactoring の drive の分割: ci_cli の引数の分割、release-steps の引数の分割、land の確かめの分割、merge_approval の取り消しの分割、当たらない判定の値と突き合わせ、当たる範囲と定義の形、定義の取得と参照コマンド、MVV 判定、定義を変えるマージの判定、承認ゲートを省かない検査、承認の証跡の値、承認ゲートとリリースの提示と回答、ndf ci の提示と回答、単発の design-merge の CI の確かめ、ndf ci merge の承認の確かめ、マージキューの検査、戻す PR の確かめ、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、直接のマージを止める hook<br>当たらない判定の値と突き合わせ: ci_cli の引数の分割、release-steps の引数の分割、land の確かめの分割、merge_approval の取り消しの分割、cross-refactoring の drive の分割 | 無し |
| 2 | merge_approval の取り消しの分割、当たる範囲と定義の形 | merge_approval の取り消しの分割: release-steps の引数の分割、land の確かめの分割、cross-refactoring の drive の分割、当たらない判定の値と突き合わせ、当たる範囲と定義の形、定義の取得と参照コマンド、MVV 判定、定義を変えるマージの判定、承認ゲートを省かない検査、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、cross-refactoring の指示と当たらない判定<br>当たる範囲と定義の形: ci_cli の引数の分割、release-steps の引数の分割、land の確かめの分割、merge_approval の取り消しの分割、cross-refactoring の drive の分割 | ci_cli の引数の分割 → merge_approval の取り消しの分割: 同じ checks/children.json に新しいモジュールを載せる<br>当たらない判定の値と突き合わせ → 当たる範囲と定義の形: block が model の定数から回答の形を組み、basis_of が checks.ExemptBasis を返す |
| 3 | 定義の取得と参照コマンド | 定義の取得と参照コマンド: ci_cli の引数の分割、release-steps の引数の分割、land の確かめの分割、merge_approval の取り消しの分割、cross-refactoring の drive の分割 | 当たる範囲と定義の形 → 定義の取得と参照コマンド: current が definition_of を使い、同じ test_environments.py に足す |
| 4 | MVV 判定、定義を変えるマージの判定、cross-review の指示、cross-refactoring の指示と当たらない判定 | MVV 判定: ci_cli の引数の分割、release-steps の引数の分割、land の確かめの分割、merge_approval の取り消しの分割、cross-refactoring の drive の分割、定義を変えるマージの判定、承認の証跡の値、ndf ci の提示と回答、単発の design-merge の CI の確かめ、戻す PR の確かめ、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、cross-refactoring の指示と当たらない判定<br>定義を変えるマージの判定: ci_cli の引数の分割、release-steps の引数の分割、land の確かめの分割、merge_approval の取り消しの分割、cross-refactoring の drive の分割、MVV 判定、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、cross-refactoring の指示と当たらない判定<br>cross-review の指示: ci_cli の引数の分割、release-steps の引数の分割、land の確かめの分割、merge_approval の取り消しの分割、cross-refactoring の drive の分割、MVV 判定、定義を変えるマージの判定、承認ゲートを省かない検査、承認の証跡の値、承認ゲートとリリースの提示と回答、ndf ci の提示と回答、単発の design-merge の CI の確かめ、ndf ci merge の承認の確かめ、マージキューの検査、戻す PR の確かめ、cross-refactoring の指示と当たらない判定、直接のマージを止める hook<br>cross-refactoring の指示と当たらない判定: ci_cli の引数の分割、release-steps の引数の分割、land の確かめの分割、merge_approval の取り消しの分割、MVV 判定、定義を変えるマージの判定、承認ゲートを省かない検査、承認の証跡の値、承認ゲートとリリースの提示と回答、ndf ci の提示と回答、単発の design-merge の CI の確かめ、ndf ci merge の承認の確かめ、マージキューの検査、戻す PR の確かめ、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、直接のマージを止める hook | 定義の取得と参照コマンド → MVV 判定: _judge_pull が start_selections と definition_of で定義を読む<br>当たらない判定の値と突き合わせ → MVV 判定: judge_with が judge_exemptions を、note が exempt_lines を使い、同じ checks.py を触る。退行テストが回答の形を変える前に入っている必要がある<br>定義の取得と参照コマンド → 定義を変えるマージの判定: start_of・start_selections を使い、同じ production_merge.py・release_config.py を触る<br>定義の取得と参照コマンド → cross-review の指示: 実行の始めに environments.current を打ち、mask_private で伏せる<br>cross-refactoring の drive の分割 → cross-refactoring の指示と当たらない判定: 分けた後の drive.py に足す<br>定義の取得と参照コマンド → cross-refactoring の指示と当たらない判定: 実行の始めに environments.current を打つ<br>当たらない判定の値と突き合わせ → cross-refactoring の指示と当たらない判定: 項目の exempted を judge_exemptions で置き換え、exempt_lines で載せる |
| 5 | 承認ゲートを省かない検査、承認の証跡の値、cross-review の当たらない判定 | 承認ゲートを省かない検査: ci_cli の引数の分割、release-steps の引数の分割、land の確かめの分割、merge_approval の取り消しの分割、cross-refactoring の drive の分割、承認の証跡の値、承認ゲートとリリースの提示と回答、ndf ci の提示と回答、単発の design-merge の CI の確かめ、ndf ci merge の承認の確かめ、マージキューの検査、戻す PR の確かめ、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、cross-refactoring の指示と当たらない判定、直接のマージを止める hook<br>承認の証跡の値: release-steps の引数の分割、land の確かめの分割、cross-refactoring の drive の分割、MVV 判定、承認ゲートを省かない検査、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、cross-refactoring の指示と当たらない判定<br>cross-review の当たらない判定: ci_cli の引数の分割、release-steps の引数の分割、land の確かめの分割、merge_approval の取り消しの分割、cross-refactoring の drive の分割、MVV 判定、定義を変えるマージの判定、承認ゲートを省かない検査、承認の証跡の値、承認ゲートとリリースの提示と回答、ndf ci の提示と回答、単発の design-merge の CI の確かめ、ndf ci merge の承認の確かめ、マージキューの検査、戻す PR の確かめ、cross-refactoring の指示と当たらない判定、直接のマージを止める hook | MVV 判定 → 承認ゲートを省かない検査: 同じ mvv_gate.py の _target と checks.py を触る<br>定義を変えるマージの判定 → 承認ゲートを省かない検査: definition_refusal が DefinitionMerge を受け、_target が definition_selections を載せる<br>merge_approval の取り消しの分割 → 承認の証跡の値: 分けた後の merge_approval.py と merge_revocations.py に足す<br>定義を変えるマージの判定 → 承認の証跡の値: 同じ test_definition_merge_approval.py に足し、識別子が DefinitionId.render の文字列になる<br>cross-review の指示 → cross-review の当たらない判定: 同じ fixer.py を触り、_Run の basis を使う<br>当たらない判定の値と突き合わせ → cross-review の当たらない判定: journal と report_decide が judge_exemptions と exempt_lines を使う |
| 6 | 承認ゲートとリリースの提示と回答、ndf ci の提示と回答、戻す PR の確かめ、cross-review の終わりの確かめ直し | 承認ゲートとリリースの提示と回答: land の確かめの分割、cross-refactoring の drive の分割、承認ゲートを省かない検査、ndf ci の提示と回答、単発の design-merge の CI の確かめ、戻す PR の確かめ、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、cross-refactoring の指示と当たらない判定<br>ndf ci の提示と回答: release-steps の引数の分割、land の確かめの分割、cross-refactoring の drive の分割、MVV 判定、承認ゲートを省かない検査、承認ゲートとリリースの提示と回答、戻す PR の確かめ、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、cross-refactoring の指示と当たらない判定<br>戻す PR の確かめ: release-steps の引数の分割、cross-refactoring の drive の分割、MVV 判定、承認ゲートを省かない検査、承認ゲートとリリースの提示と回答、ndf ci の提示と回答、単発の design-merge の CI の確かめ、ndf ci merge の承認の確かめ、マージキューの検査、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、cross-refactoring の指示と当たらない判定、直接のマージを止める hook<br>cross-review の終わりの確かめ直し: ci_cli の引数の分割、release-steps の引数の分割、land の確かめの分割、merge_approval の取り消しの分割、cross-refactoring の drive の分割、MVV 判定、定義を変えるマージの判定、承認ゲートを省かない検査、承認の証跡の値、承認ゲートとリリースの提示と回答、ndf ci の提示と回答、単発の design-merge の CI の確かめ、ndf ci merge の承認の確かめ、マージキューの検査、戻す PR の確かめ、cross-refactoring の指示と当たらない判定、直接のマージを止める hook | 承認の証跡の値 → 承認ゲートとリリースの提示と回答: Need・MergeRow・Fixed の 2 つの値を使う<br>MVV 判定 → 承認ゲートとリリースの提示と回答: 同じ asking.py を触る<br>release-steps の引数の分割 → 承認ゲートとリリースの提示と回答: 分けた後の release の cli.py に足す<br>ci_cli の引数の分割 → ndf ci の提示と回答: 分けた後の ci_cli.py に足す<br>承認の証跡の値 → ndf ci の提示と回答: 証跡の行に 2 つの値を書く<br>定義を変えるマージの判定 → ndf ci の提示と回答: 提示に read_definition_merge の値を書く<br>land の確かめの分割 → 戻す PR の確かめ: 分けた後の land.py に足す<br>承認の証跡の値 → 戻す PR の確かめ: Need(False, True) と識別子で証跡を数える<br>cross-review の当たらない判定 → cross-review の終わりの確かめ直し: 同じ journal.py を触り、受け入れた判定の行を読む |
| 7 | 単発の design-merge の CI の確かめ | 単発の design-merge の CI の確かめ: release-steps の引数の分割、land の確かめの分割、cross-refactoring の drive の分割、MVV 判定、承認ゲートを省かない検査、承認ゲートとリリースの提示と回答、戻す PR の確かめ、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、cross-refactoring の指示と当たらない判定 | ndf ci の提示と回答 → 単発の design-merge の CI の確かめ: 同じ ci_cli.py の _ask_approval を触る |
| 8 | ndf ci merge の承認の確かめ | ndf ci merge の承認の確かめ: land の確かめの分割、cross-refactoring の drive の分割、承認ゲートを省かない検査、戻す PR の確かめ、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、cross-refactoring の指示と当たらない判定 | 単発の design-merge の CI の確かめ → ndf ci merge の承認の確かめ: 同じ ci_cli.py・steps.json を触り、_definition_next が ci watch の metrics.head と required を読む<br>承認ゲートとリリースの提示と回答 → ndf ci merge の承認の確かめ: 承認を書く経路が先に無いと、定義を変える PR を承認してもマージできない |
| 9 | マージキューの検査、直接のマージを止める hook | マージキューの検査: cross-refactoring の drive の分割、承認ゲートを省かない検査、戻す PR の確かめ、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、cross-refactoring の指示と当たらない判定、直接のマージを止める hook<br>直接のマージを止める hook: land の確かめの分割、cross-refactoring の drive の分割、承認ゲートを省かない検査、マージキューの検査、戻す PR の確かめ、cross-review の指示、cross-review の当たらない判定、cross-review の終わりの確かめ直し、cross-refactoring の指示と当たらない判定 | ndf ci merge の承認の確かめ → マージキューの検査: _merge の順の 6 番目に definition_queue_refusal を足し、同じ ci_cli.py を触る<br>land の確かめの分割 → マージキューの検査: 同じ ci_plan.py を触る（分割で import を直した後に definition_queue_refusal を足す）<br>定義の取得と参照コマンド → 直接のマージを止める hook: ENVIRONMENTS_FILE を使う<br>ndf ci merge の承認の確かめ → 直接のマージを止める hook: 止めた後に案内する ndf ci merge が、定義を変えるマージを先に確かめている必要がある |
| 10 | 手順書とエージェント定義 | 手順書とエージェント定義: 無し | 承認ゲートを省かない検査 → 手順書とエージェント定義: 定義を変える PR の承認ゲートを省かないことを書く<br>マージキューの検査 → 手順書とエージェント定義: definition_unapproved の終え方とキューの検査を書く<br>戻す PR の確かめ → 手順書とエージェント定義: production-merge.md に戻す PR の止まりを書く<br>cross-review の終わりの確かめ直し → 手順書とエージェント定義: needs_user の扱いを書く<br>cross-refactoring の指示と当たらない判定 → 手順書とエージェント定義: 見送りの扱いを書く<br>直接のマージを止める hook → 手順書とエージェント定義: guard の拒否を手順書に書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | `ci_cli.py` の引数の定義（Task 1）、`domains/release/cli.py` の引数を足す関数（Task 2）、`land.py` の本番の PR の確かめ（Task 3）、`merge_approval.py` の取り消しの群（Task 4）、`crossrefactor/drive.py` の再開の引数の群（Task 5） | 2026-12-11 の行数は `ci_cli.py` 988・`release/cli.py` 1,000・`land.py` 993・`merge_approval.py` 967・`crossrefactor/drive.py` 977 で、この変更の追加で規則 `structure.max_lines` の 1,000 行を超える。振る舞いを変えない移動なので、別の単位の PR にして先に流す |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | 「定義が変わる」と識別子を提示に固定して比べる処理（`ci_cli.py`・`progress/gate/answering.py`・`progress/gate/asking.py`・`domains/release/trail.py`・`domains/release/cli.py`）、`environments.current` を打ってブロックと突き合わせの値を作る処理（`records/mvv_gate.py`・`crossreview/drive.py`・`crossrefactor/drive.py`） | 複数の単位が同じ形の処理を別々に足すため |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 回答のスキーマに `exempted` を必須で足すため、指示・形の確かめ・偽の回答のどれかが古いと、MVV 判定が承認ゲートを省かなくなる | Task 10 で 1 つの単位にまとめて入れる。Task 6 の退行テストで、定義の無いプロジェクトの条件を先に固定する |
| 承認を書く経路より先にマージの確かめが入ると、定義を変える PR を承認してもマージできない | 「承認ゲートとリリースの提示と回答」と「ndf ci の提示と回答」の単位を、「ndf ci merge の承認の確かめ」より先にマージする |
| マージの確かめより先に hook が入ると、止めた後に案内する `ndf ci merge` が定義を確かめない | 「直接のマージを止める hook」の単位を「ndf ci merge の承認の確かめ」の後にマージする |
| `crossreview/drive.py` は 945 行で、Task 20・22 の追加が合わせて 55 行を超えると上限に当たる | 追加は詳細設計書の `_Run` の欄・準備・`clean`・`_final_recheck` に限る。超えるなら、プレリファクタリングと同じ扱いで移す群を足し、レビューの単位の PR の本文に書く |
| `core/route/__init__.py` は 954 行、`domains/release/trail.py` は 942 行で、追加が大きいと上限に当たる | 追加は詳細設計書の `resolve` の置き換えと、`trail` の 2 つの値の受け渡しに限る |
| `.ndf/` のほかの設定を変える PR を止める直し（#4471 https://github.com/devbasex/ai-plugins/issues/4471 ）が同じ `progress/gate/checks.py` を触りうる | 先に入った側へ、後の単位がベースを取り込んで合わせる |

## 切り戻し手順

- 単位の PR を、マージの順の逆に revert する。データの移行は無い
- 定義のファイルを置いたリポジトリは、ファイルを消せば C1〜C4 が当たる扱いに戻る

## 完了の定義

- [ ] 受け入れ条件 5037:1〜15 をすべて満たし、条件ごとに確かめ方と結果が対応している（16 はリリース後テストで記録する）
- [ ] 手動確認（マージ前）: 条件 1 は、経緯を知らない読み手役の AI に共通原則だけを渡し、例 a〜p の回答が全件一致する。条件 12・13 は、範囲外の見本（例 a・d・e）と範囲内の見本（例 i・l・m）を MVV 判定にかける
- [ ] `ndf check` と `claude plugin validate .` が通る
- [ ] `standard` の確かめの段階（`quality-gates`）を通している
