# #4517: 即時修正をモードに加え、課題ごとに計画とスプリントの開始でモードを判定する

受け入れ条件のハッシュ値: #4517=ed38ffdc2c04

## 関連リンク

- 要求仕様: [issue-4517-requirements.md](./issue-4517-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/4517 ）。受け入れ条件は `4517:<番号>` で指す。番号は要求仕様書の受け入れ条件を上から数えた順で、要求仕様書の見出しの番号とは次のように対応する

| 計画の番号 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 要求仕様書の番号 | 1 | 1-2 | 1-3 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 |

- 設計書: [issue-4517-design.md](./issue-4517-design.md)。詳細設計書は [issue-4517-design-detail.md](./issue-4517-design-detail.md)。関数の仕様・異常系・単体テストの観点は詳細設計書にある
- モード: `standard`（`ndf progress new --mode` の意味と工程表の値と並列の計画の行の形を変え、公開インタフェースに触れるため）

## 修正対象

詳細設計書の「地図」から引き写す。パスは `plugins/ndf/` からの相対で書く。

| ファイル | 変える中身 |
| --- | --- |
| `skills/development-workflow/references/mode-criteria.md` | 新設。判定の基準の唯一の置き場 |
| `skills/development-workflow/SKILL.md` | 基準と「即時修正」を `mode-criteria.md` へのリンクにし、工程表に `hotfix` の列と行「リリース後レビュー」を足す |
| `skills/development-workflow/references/workflow-modes.md` | 「判定に使う質問」「よくある境界事例」を消し、`hotfix` の詳細と「途中でモードが変わったとき」の時点の区切りを足す |
| `skills/development-workflow/references/stage-notes.md` | 要求の工程の判定の作業・完了判定の照らし直し・リリース後レビュー |
| `skills/development-workflow/references/agent-layers.md` | モードごとの組み方の表に `hotfix` の行、規則 7 を「作業中の直し」へ |
| `skills/development-workflow/references/conductor-entrypoints.md` | `ndf route render immediate_fix` の例を `hotfix` のスプリントの始め方へ |
| `skills/development-workflow/references/glossary.md` | 「即時修正」の意味を変え、「リリース後レビュー」「計画の時点の判定」「判定の記録」を足す |
| `skills/development-workflow/references/loop.md` | `loop sprint` のモードを計画の時点の判定と書く |
| `skills/development-workflow/references/operation-run.md` | 適用の前の dry-run の確かめ・必ず人の承認が要る単位の承認・記録に実値を書かない |
| `skills/development-workflow/references/document-types.md` | `README.md`・`docs/` の行を分け、タイプ「リポジトリの知識」を足す |
| `skills/issue-plan-strategy/references/parallel-plan.md`・`execution-plan.md` | 行の `judgments`・モードで行を切る手順・優先の順・`--from-branch` |
| `skills/out-of-scope/SKILL.md`・`agents/worker.md` | 「即時修正」を「作業中の直し」と `mode-criteria.md` の 4 条件へ |
| `skills/quality-gates/SKILL.md` | 差分でモードを照らし直し、`mode_check` を書いて失敗で返す |
| `skills/release-verification/SKILL.md` | 「最終工程」の条件にリリース後レビューを足し、`hotfix` は結果を `verification` に書いて終える |
| `skills/design/SKILL.md`・`skills/release/SKILL.md` | `doc_type` が `repo-knowledge` のときの分岐 |
| `skills/document-drafting/SKILL.md`・`references/type-repo-knowledge.md`（新設） | タイプ「リポジトリの知識」の手引きと参照先の表 |
| `skills/document-rebuild/references/related-skills.md` | 「リポジトリの知識」→ `purpose-decided.md` の行 |
| `contracts/templates/fix.json` | 削除 |
| `contracts/workflow/modes/hotfix.json`（新設）・`standard.json`・`light.json`・`operation.json`・`documentation.json`・`legacy-refactor.json` | `hotfix` の工程の並び、`metadata.ndf.priority`、`legacy-refactor` の先頭に要求の工程、`operation` の実装を `operation-implement` へ |
| `contracts/workflow/stages/post-release-review.json`・`operation-implement.json`（どちらも新設） | 工程「リリース後レビュー」と、`operation` の実装の 3 ステップ |
| `contracts/workflow/stages/requirements.json` | 判定の作業 `mode` のステップと出力 `mode_judgment` |
| `contracts/workflow/stages/release-verification.json` | 出力 `verification`、条件 `outside_reader` |
| `contracts/workflow/stages/document-sources.json`・`layout-review.json`・`plan-to-spec.json` | 条件 `outside_reader` |
| `contracts/workflow/stages/design.json`・`implement.json`・`document-rebuild.json`・`deploy.json` | `mode_judgment`・`documents`・`merge` の入出力 |
| `contracts/workflow/stages/worktree.json`・`contracts/templates/worktree.json` | 任意の入力 `from_branch` |
| `contracts/workflow/stage-io.schema.json` | `product_version` の `null` と `outputs.merge` |
| `contracts/workflow/context.schema.json` | `gated_mode` の `hotfix`、`mode_judgment`・`mode_check`・`rerun_floor`・`verification`・`post_review`・`from_branch`・`carried_from` |
| `contracts/workflow/progress.json` | 事象 `mode_decided`・`issues_split`・`row_restarted`・`row_issues_split` と、既存の事象の書き手と `from` |
| `contracts/workflow/parallel-plan.schema.json` | `kind: sprint` の行に必須の `judgments` |
| `contracts/worker/kinds.json` | 作業の種類 `mode` |
| `src/ndf/progress/judgment.py`（新設） | `check`・`sprint_mode`・`split_groups`・`priority_of`・`row_errors`・`recheck`・`redefine` |
| `src/ndf/progress/store.py` | `append_definition`・`find_successor` |
| `src/ndf/progress/command.py` | `_sprint_new`・`_prepare_new`・`_cmd_finish`・`_cmd_show`・`parser`・`_unresolved_raise` |
| `src/ndf/progress/run.py` | `_finish_stage`・`_judged`・`_outside_reader` |
| `src/ndf/progress/plan/cli.py` | `lanes init`・`lane add` の検査と `row add --judgments` |
| `src/ndf/progress/lane/__init__.py` | `add_row`・`carry_issues`・`create_lane`・`fold_lane`・`restart_row`・`split_row_issues`・`order_rows` |
| `src/ndf/progress/lane/launch.py` | `start_commands` が判定からモードを渡し、`DEFAULT_MODE` を消す |
| `src/ndf/progress/lane/machine.py` | `PlanLanes`・`lanes_of`・`admitted`・`waiting_order` |
| `src/ndf/domains/crossreview/cli.py` | `run --post-release` |
| `src/ndf/core/route/__init__.py` | `immediate_fix` の説明を消す |
| `tests/progress/` の `test_judgment.py`（新設）・`test_command.py`・`test_run.py`・`test_definition.py`・`test_lane_launch.py`・`test_plan.py`・`test_lane_machine.py`、`tests/domains/crossreview/test_crossreview_post_release.py`（新設） | 詳細設計書の「単体テストの観点」 |

地図に無いファイルを足すタスクは、その「変更内容」に理由を書く（Task 8 の `lane/types.py`、Task 7・8・9・12 の `test_lane.py`・`test_lane_order.py`、Task 14 の `run_approval.py`・`model.py`・`approval_decide.py`・`gate/answering.py`・`gate/asking.py`・`gate/entry.py`、Task 19 の `tests/route/`）。

見込みの行数は追加と削除の和で、工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

依存の向きは、(1) 基準の文書とモードと工程の定義、(2) 判定の部品、(3) スプリントの工程と計画の行が使う側、(4) 旧い即時修正の経路の削除、の順である。

### Task 1: 今の工程表の作り方を固定する退行テスト
- **対象ファイル:** `tests/progress/test_command.py`・`tests/progress/test_run.py`
- **変更内容:** `ndf progress new --mode light` が `light` の工程表を作ること、この変更の前の形の定義（印 `judgment` が無い）のステートマシンが要求の工程の後も判定なしで流れることを確かめる
- **満たす受け入れ条件:** 無し（Task 5 以後で、版上げの前のスプリントの振る舞いが変わらないことを確かめるためのもの）
- **進め方:** 今の振る舞いで通るテストを書いてコミットする

### Task 2: 判定の基準を `mode-criteria.md` の 1 か所に置く
- **対象ファイル:** `skills/development-workflow/references/mode-criteria.md`・`skills/development-workflow/SKILL.md`・`skills/development-workflow/references/workflow-modes.md`
- **変更内容:** 設計書の「判定の基準」（課題ごとの判定・`hotfix` の 4 条件・境界事例・スプリントのモード）を `mode-criteria.md` へ移す。SKILL.md の「2. 上から順に条件を判定する」と「即時修正」の条件、`workflow-modes.md` の「判定に使う質問」「よくある境界事例」を消してリンクにする。「途中でモードが変わったとき」に、要求の工程を終えるまでは上げ下げを採り、終えた後は上げる方向だけ、という時点の区切りを足す
- **満たす受け入れ条件:** 4517:4・4517:10・4517:11
- **進め方:** テスト駆動を適用しない（手順書だけの変更。参照切れは `ndf check` で見る。`.md` の文言を照合するテストは書かない）

### Task 3: `hotfix` と優先の順をモードの定義に足す
- **対象ファイル:** `contracts/workflow/modes/hotfix.json`・`standard.json`・`light.json`・`operation.json`・`documentation.json`・`contracts/workflow/stages/post-release-review.json`・`contracts/workflow/stages/release-verification.json`・`contracts/workflow/context.schema.json`・`tests/progress/test_definition.py`
- **変更内容:** `hotfix.json`（工程の並び・`mixes_as: "standard"`・`priority` 1）と工程「リリース後レビュー」の定義（入力 `pr`・`verification`、出力 `post_review`）を新設する。ほかのモードに `metadata.ndf.priority` を足す（`legacy-refactor` は Task 5）。`release-verification.json` の出力に `verification` を足す。`context.schema.json` の `gated_mode` に `hotfix` を足し、`verification`・`post_review` の形を置く
- **満たす受け入れ条件:** 4517:1・4517:2・4517:3
- **進め方:** 失敗するテスト（`hotfix` の定義から作った工程表が「リリース後レビュー」を「リリース後テスト」の後に持ち、設計の行を持たない）→ 通す最小実装 → 整理

### Task 4: 判定の記録を確かめ、スプリントのモードを決める部品
- **対象ファイル:** `src/ndf/progress/judgment.py`・`tests/progress/test_judgment.py`
- **変更内容:** `DOC_TYPES`・`JudgmentError`・`MixedModes`・`check`・`sprint_mode`（`floor` を含む）・`split_groups`・`priority_of`・`row_errors` を新設する。`recheck` は Task 11、`redefine` は Task 6 で足す
- **満たす受け入れ条件:** 4517:8・4517:12
- **進め方:** 失敗するテスト（詳細設計書の `check`・`sprint_mode`・`split_groups`・`row_errors` の単体テストの観点）→ 通す最小実装 → 整理

### Task 5: 要求の工程の終わりに判定の記録を書き、記録の無いまま後の工程へ進ませない
- **対象ファイル:** `contracts/workflow/stages/requirements.json`・`contracts/worker/kinds.json`・`contracts/workflow/context.schema.json`・`contracts/workflow/progress.json`・`contracts/workflow/modes/legacy-refactor.json`・`src/ndf/progress/command.py`・`src/ndf/progress/run.py`・`skills/development-workflow/references/stage-notes.md`・`tests/progress/test_command.py`・`tests/progress/test_run.py`・`tests/progress/test_definition.py`
- **変更内容:** 判定の作業 `mode`（`excerpt` は `mode-criteria.md`）と出力 `mode_judgment`。事象 `mode_decided` の登録と、`manual_finished` の書き手に `workflow`。`_new_doc` が印 `judgment: "required"` を書き、`--mode` を省けば仮の `standard`。`_cmd_finish`・`_finish_stage` が `check` を当てて `mode_decided` を書き、`_judged` が判定の無い後の工程を断る。印のある定義で要求の工程を無効にする 3 つの入口を断る。`legacy-refactor.json` の先頭に要求の工程と `priority` 4 を足す
- **満たす受け入れ条件:** 4517:6
- **進め方:** 失敗するテスト（判定が無ければ `next` が後の工程へ進まない・同じモードなら改訂 1 のまま `mode_decided` だけが増える・印の無い定義は判定なしで流れる・要求の工程の無効化を断る）→ 通す最小実装 → 整理

### Task 6: 判定のモードが違えば工程表を改訂 2 として作り直す
- **対象ファイル:** `src/ndf/progress/judgment.py`・`src/ndf/progress/store.py`・`src/ndf/progress/command.py`・`src/ndf/progress/run.py`・`tests/progress/test_judgment.py`・`tests/progress/test_command.py`・`tests/progress/test_run.py`
- **変更内容:** `redefine` と「改訂で引き継ぐもの」「改訂の工程の有効状態」、`store.append_definition`、結果 JSON の `items` の `mode_changed`、改訂 2 で `pending` に戻した要求の工程から `mode` のステップを外す流し直し、`--requirements` の判定の出所（`source`）の照合。判定の無い `--requirements` では、改訂 1 の要求の工程の `steps` から要求仕様を書く `requirements` を外し、`mode` だけにする（`mode` を外すのと同じ関数）
- **満たす受け入れ条件:** 4517:6
- **進め方:** 失敗するテスト（`--mode light` で判定が `standard` なら改訂 2 が足され、終えた要求の工程は終えたまま・`hotfix` から `standard` なら要求の工程は未着手に戻る・新しく現れる承認ゲートの工程を無効にしてあれば断る・出所の無い判定の `--requirements` を断る・判定の無い `--requirements` だけで作ったスプリントの要求の工程は `mode` だけが流れ、要求仕様のプランを起動しない）→ 通す最小実装 → 整理

### Task 7: スプリントの始めにモードの混ざった課題を分ける
- **対象ファイル:** `src/ndf/progress/command.py`・`src/ndf/progress/run.py`・`src/ndf/progress/lane/__init__.py`・`contracts/workflow/progress.json`・`contracts/workflow/context.schema.json`・`tests/progress/test_command.py`・`tests/progress/test_run.py`・`tests/progress/test_lane.py`
- **変更内容:** `MixedModes` のとき `split_groups` で分け、事象 `issues_split`・`row_issues_split`（`split_row_issues` と `fold_lane`）を同じトランザクションで書き、`items` に `split_out` を出す。`show` の `split_out_rows`。`test_lane.py` は地図に無いが、`fold_lane` と行の事象を今覆うテストがここにあるので足す
- **満たす受け入れ条件:** 4517:8・4517:12
- **進め方:** 失敗するテスト（参考の値と同じモードの課題を残し、ほかを `split_out` に出す・レーンの行の課題と `judgments` から外した課題が消える・行の `sprint_id` が違えば何も書かない）→ 通す最小実装 → 整理

### Task 8: 並列の計画の行に課題ごとの判定を持たせ、レーンの起動の既定のモードを消す
- **対象ファイル:** `contracts/workflow/parallel-plan.schema.json`・`src/ndf/progress/plan/cli.py`・`src/ndf/progress/lane/__init__.py`・`src/ndf/progress/lane/launch.py`・`src/ndf/progress/lane/types.py`・`tests/progress/test_lane_launch.py`・`tests/progress/test_plan.py`・`tests/progress/test_lane.py`
- **変更内容:** 行の必須の `judgments` と `args` の `--mode` を断るスキーマ。`lanes init`・`lanes start`・`lane add`・`row add --judgments`・`row carry` が `row_errors` を通す。`start_commands` が判定から決めたモードを `--mode` に渡す。`lane/types.py` は地図に無いが、`DEFAULT_MODE` と、行の `args` の `--mode` を読む `row_mode`（`rules.py`・`plan/touches.py` が使う）がここにあるので、判定から決める形へ直す
- **満たす受け入れ条件:** 4517:7・4517:9・4517:12
- **進め方:** 失敗するテスト（判定が `light`・`light` の行 → `--mode light`・`judgments` の無い行と `hotfix` 2 件の行とモードの混ざった行を 4 つの入口で断る・繰り越しで判定を写す）→ 通す最小実装 → 整理

### Task 9: 出現の少ないモードの行を先に並べ、先に起動する
- **対象ファイル:** `src/ndf/progress/lane/__init__.py`・`src/ndf/progress/plan/cli.py`・`src/ndf/progress/lane/machine.py`・`tests/progress/test_lane_machine.py`・`tests/progress/test_lane_order.py`
- **変更内容:** `order_rows` と `create_lane` の警告、`row add` の並べ直し（`row_moved`）、`lanes_of` が起動を待つ行の優先を集め、`waiting_order` と `admitted` が優先の高い行から空きを割り当てる。`test_lane_order.py` は地図に無いが、行の並びを今覆うテストがここにあるので `order_rows` のテストを足す
- **満たす受け入れ条件:** 4517:12
- **進め方:** 失敗するテスト（`standard`・`light`・`hotfix` の行 → `hotfix`・`light`・`standard`・依存があれば並べ替えない・上限 1 で `standard` の候補が先に呼ばれても `light` を許可する・依存の済んでいない行と停止中の計画の行は待つ行に入らない）→ 通す最小実装 → 整理

### Task 10: 開発計画の手順で課題ごとにモードを判定して行を切る
- **対象ファイル:** `skills/issue-plan-strategy/references/parallel-plan.md`・`skills/issue-plan-strategy/references/execution-plan.md`・`skills/development-workflow/references/loop.md`
- **変更内容:** 行の `judgments` の書き方とモードで行を切る手順（基準は `mode-criteria.md` を指す）、実行計画のモードの列と「見直し」の表への食い違いの書き方、優先の順は「モードの定義の優先の順」と書いて指す。`loop sprint` のモードは計画の時点の判定で、スプリントの判定が正であること
- **満たす受け入れ条件:** 4517:9・4517:12
- **進め方:** テスト駆動を適用しない（手順書だけの変更）

### Task 11: 完了判定で差分からモードを照らし直し、`mode_check` を残して失敗にする
- **対象ファイル:** `src/ndf/progress/judgment.py`・`src/ndf/progress/run.py`・`src/ndf/progress/command.py`・`contracts/workflow/progress.json`・`contracts/workflow/context.schema.json`・`skills/quality-gates/SKILL.md`・`skills/development-workflow/references/stage-notes.md`・`tests/progress/test_judgment.py`・`tests/progress/test_run.py`・`tests/progress/test_command.py`
- **変更内容:** `recheck`（側・`split`・`reclassify`・`rerun`・`hotfix` の資格）。`_finish_stage`・`_cmd_finish` が出力の `mode_check` で `failed`（`mode_raised`、`step: null`）と `outputs_recorded` を書き、解消は `{"mode_check": null}`。`failed` の書き手に `conductor`、`outputs_recorded` の `from` に `failed`。`mode_check`・`evidence` の形。完了判定の手順に部分ごとの判定と分ける手順を書く
- **満たす受け入れ条件:** 4517:8・4517:11
- **進め方:** 失敗するテスト（詳細設計書の `recheck` と「`mode_check` の書き方」の単体テストの観点）→ 通す最小実装 → 整理

### Task 12: 流し直しに下限を渡し、レーンの行を付け替える
- **対象ファイル:** `src/ndf/progress/command.py`・`src/ndf/progress/store.py`・`src/ndf/progress/lane/__init__.py`・`contracts/workflow/progress.json`・`contracts/workflow/context.schema.json`・`tests/progress/test_command.py`・`tests/progress/test_lane.py`
- **変更内容:** `_unresolved_raise` と `rerun_floor`・`carried_from`、`store.find_successor` で後継があれば断る、`lane.restart_row` と事象 `row_restarted`、`show` の `context`・`parent`。`mode_judgment` を写さないことをテストで縛る
- **満たす受け入れ条件:** 4517:6
- **進め方:** 失敗するテスト（中止してから `--carry` で作ると `rerun_floor` と元の `branch` を持ち `mode_judgment` を持たない・`mode_check` が `null` か `split` なら下限を作らない・後継があれば断る・行の `sprint_id` が新しい ID になる）→ 通す最小実装 → 整理

### Task 13: 分けた変更を置いたブランチからスプリントを始める
- **対象ファイル:** `src/ndf/progress/command.py`・`contracts/workflow/stages/worktree.json`・`contracts/templates/worktree.json`・`contracts/workflow/context.schema.json`・`skills/issue-plan-strategy/references/parallel-plan.md`・`tests/progress/test_command.py`
- **変更内容:** `ndf progress new --from-branch` と文脈の `from_branch`、作業場所の工程がその名前で作業場所を作り、リモートに無ければ `precondition` で止まる。並列の計画の手順に、課題の本文の印 `ndf:split-branch` から行の `args` に `--from-branch` を書く手順を足す
- **満たす受け入れ条件:** 4517:8
- **進め方:** 失敗するテスト（`--from-branch` のスプリントの作業場所の用意がそのブランチで作業場所を作る・ブランチがリモートに無ければ `precondition`）→ 通す最小実装 → 整理

### Task 14: `operation` の外部への適用の前に判定し、必ず人の承認が要る単位は承認を待つ
- **対象ファイル:** `contracts/workflow/stages/operation-implement.json`・`contracts/workflow/modes/operation.json`・`skills/development-workflow/references/operation-run.md`・`src/ndf/progress/run_approval.py`・`src/ndf/progress/model.py`・`src/ndf/progress/approval_decide.py`・`src/ndf/progress/gate/answering.py`・`src/ndf/progress/gate/asking.py`・`src/ndf/progress/gate/entry.py`・`tests/progress/test_definition.py`・`tests/progress/test_run.py`
- **変更内容:** `prepare`・`apply-gate`（`gate: release`）・`apply` の 3 ステップ、`operation.json` の「実装」をこの定義へ。`apply-gate` を人に問わずに通すのは、`needs_approval` が真の単位が 1 つも無いときだけで、`service:operation` の承認を書いて通す。MVV 判定による省略（`model.mvv_skip`・`_confirm_mvv`）と、同じ対象への先の承認の使い回し（`standing_approval`・`prior_approval`）では、`apply-gate` を通さない。回答待ちの `next` で呼ぶ `prior_approval` も、`apply-gate` では `standing_approval` を呼ばずに待ちを返す。`_trail_by` には `service:operation` を除く分岐を足さず、`apply-gate` 以外のゲートへの `service:operation` の回答はほかの `service:<主体>` と同じく扱う（`consume_answer` は承認として読まない）。使い回すと、`retry` で計画を作り直した後も、同じ工程「実装」の前の `apply_request.id` への承認でゲートが済んでしまうためである。承認は承認要求の全体に 1 つで取り、問いの単位の表には単位ごとの `target` と `changes`（項目名と変更の種類）を必ず載せる。`apply-gate` への回答は `human` と中継と確かめられた `organizer` だけを受け、`conductor`・`service:*` は `production` によらず断る。`Target` に欄 `request` を足し、`ndf answer --seen-request` で渡した承認要求の ID を、1 の出力の `apply_request.id` と照らし、`_refusal`・`Target.presented`・`from_dict` で回答の事象の `seen.request` に残す。`service:operation` の承認も `seen.request` を書き、`needs_approval` が真の単位が無く `seen.request` が今の ID と同じときだけ承認として読む。3 のステップで、承認の `seen.request` が `apply_request.id` と同じで、どの単位の sha256 も 1 の出力と同じときだけ、すべての単位を適用する照合。dry-run の結果の判定と `mode_check` の `evidence`（実値を持たない）、記録に実値を書かない手順。`run_approval.py`・`model.py`・`approval_decide.py`・`gate/answering.py`・`gate/asking.py`・`gate/entry.py` は地図に無いが、人に問わずに通す分岐と、回答した者と見た対象の照合は今の承認ゲートの実装の中にしか置けないので足す（詳細設計書の「`operation` の承認の置き場所」）
- **満たす受け入れ条件:** 4517:13
- **進め方:** 失敗するテスト（認証・認可の変更を含む単位は承認の記録が無ければ適用しない・`needs_approval` が真の単位が無ければ `service:operation` の承認で人に問わずに通る・工程「実装」に前の `apply_request.id` への承認がある状態で `retry` し、新しい計画で `needs_approval` が真ならゲートが人の回答を待つ・待ちに入った後の 2 回目の `next`（`prior_approval` の経路）でも前の承認でゲートを済ませずに待つ・設計承認ゲートとリリース承認ゲート（`production` が真）への `--by service:operation` の承認が `refused` になる・`apply-gate` 以外の承認ゲートに `service:operation` の承認の事象があっても `consume_answer` が承認として読まない・`--by conductor` の承認で `apply` へ進まない・`--seen-request` が今の `apply_request.id` と違う回答を断る・人が承認した回答の事象の `seen.request` が `apply_request.id` と一致し 3 が適用する・`service:operation` の承認が `seen.request` を持ち 3 が適用する・`needs_approval` が真の単位がある計画に `service:operation` の承認の事象があっても 3 へ進まない・問いの単位の表に `target` と `changes` が載り実値が載らない・直前の MVV 判定が省けると決めていても `needs_approval` が真ならゲートが人の回答を待つ・承認の後に sha256 か `apply_request.id` が変われば適用しない・承認しない回答で工程が失敗する）→ 通す最小実装 → 整理

### Task 15: タイプ「リポジトリの知識」で社外の文書の工程を外し、文書ごとのタイプを渡す
- **対象ファイル:** `src/ndf/progress/run.py`・`src/ndf/progress/command.py`・`contracts/workflow/stages/document-sources.json`・`layout-review.json`・`plan-to-spec.json`・`release-verification.json`・`design.json`・`deploy.json`・`implement.json`・`document-rebuild.json`・`contracts/workflow/stage-io.schema.json`・`tests/progress/test_run.py`・`tests/progress/test_definition.py`
- **変更内容:** `_outside_reader` と `TABLE_FACTS` の語 `outside_reader`、4 つの工程の条件、`design`・`deploy` の入力 `mode_judgment`、`documents` の出力と入力、設計の出力の検査（`documents` の 3 つの確かめ）、`release-result` の `product_version: null` と `outputs.merge`
- **満たす受け入れ条件:** 4517:11
- **進め方:** 失敗するテスト（リポジトリの知識のスプリントで 4 つの工程が無効になり、提案のタイプでは有効のまま・`documents` の検査・`merge` の無い結果で `product_version` が `null` なら型の検査で断る）→ 通す最小実装 → 整理

### Task 16: タイプ「リポジトリの知識」の手順書
- **対象ファイル:** `skills/development-workflow/references/document-types.md`・`skills/document-drafting/references/type-repo-knowledge.md`・`skills/document-drafting/SKILL.md`・`skills/document-rebuild/references/related-skills.md`・`skills/design/SKILL.md`・`skills/release/SKILL.md`
- **変更内容:** 詳細設計書の「`documentation` のタイプ『リポジトリの知識』」の表のとおり。`release` の手順 1 の早期終了の例外と、届いたことの確かめ
- **満たす受け入れ条件:** 4517:11
- **進め方:** テスト駆動を適用しない（手順書だけの変更）

### Task 17: マージ済みの PR を直さずに読むリリース後レビュー
- **対象ファイル:** `src/ndf/domains/crossreview/cli.py`・`tests/domains/crossreview/test_crossreview_post_release.py`
- **変更内容:** `run --post-release`（マージの方式ごとの比較先・1 ラウンド・`outcome` の 4 つの値・`hold`・コメントと起票の直前に `ndf.adapters.secret_lines` の規則で書く文字列を確かめ、当たれば `hold` へ倒す検査・結果のファイルを正本にした再開・印と一覧の API での照合）
- **満たす受け入れ条件:** 4517:2・4517:13
- **進め方:** 失敗するテスト（詳細設計書の「工程『リリース後レビュー』」と「この節の確かめ」の単体テストの観点）→ 通す最小実装 → 整理

### Task 18: `hotfix` の工程表と、リリース後テストからリリース後レビューへの続き
- **対象ファイル:** `skills/development-workflow/SKILL.md`・`skills/development-workflow/references/stage-notes.md`・`skills/development-workflow/references/agent-layers.md`・`skills/release-verification/SKILL.md`
- **変更内容:** 工程表に `hotfix` の列と行「リリース後レビュー」、リリース承認ゲートは人が見ること、モードごとの組み方の表の `hotfix` の行、リリース後レビューの扱い、リリース後テストの「最終工程」の条件
- **満たす受け入れ条件:** 4517:1・4517:2・4517:3
- **進め方:** テスト駆動を適用しない（手順書だけの変更）

### Task 19: 旧い即時修正の経路を消す
- **対象ファイル:** `contracts/templates/fix.json`・`src/ndf/core/route/__init__.py`・`skills/development-workflow/references/conductor-entrypoints.md`・`skills/out-of-scope/SKILL.md`・`agents/worker.md`・`skills/development-workflow/references/glossary.md`・`tests/route/test_templates.py`・`tests/route/test_flows.py`・`tests/route/test_cli.py`・`tests/route/test_commands.py`
- **変更内容:** テンプレート `immediate_fix` と案内を消し、`hotfix` のスプリントの始め方と「作業中に見つけた不具合」の 3 つの場合へ置き換える。用語集の「即時修正」の意味を変え、3 語を足す。`tests/route/` の 4 つは地図に無いが、`immediate_fix` のテンプレートを今使っているので直す
- **満たす受け入れ条件:** 4517:1・4517:10
- **進め方:** 失敗するテスト（`ndf route render immediate_fix` が知らないテンプレートとして断る）→ 削除 → 整理

## レビューの単位

単位の外: #4517:5（マージ前、設計）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 判定の基準 | Task 2 | 4517:4・4517:10・4517:11 | 350 | 1 | 無し | 1 |  |
| モードの定義 | Task 3 | 4517:1・4517:2・4517:3 | 220 | 1 | 無し | 2 |  |
| 判定の部品 | Task 4 | 4517:8・4517:12 | 450 | 2 | モードの定義（priority_of と高さが hotfix を含むモードの定義を読む） | 3 |  |
| 判定の記録 | Task 1・5 | 4517:6 | 560 | 3 | 判定の基準（作業の種類 mode の excerpt が mode-criteria.md を指す）、判定の部品（要求の工程の終わりに check を当てる）、モードの定義（context.schema.json と test_definition.py を同じく触る） | 5 |  |
| 工程表の作り直し | Task 6 | 4517:6 | 520 | 4 | 判定の記録（mode_decided と印 judgment の上に改訂を足し、command.py と run.py を同じく触る） | 6 |  |
| 混ざりを分ける | Task 7 | 4517:8・4517:12 | 450 | 5 | 工程表の作り直し（分けた後の判定の記録で改訂を作る経路を使い、command.py と run.py を同じく触る） | 7 |  |
| 計画の行の判定 | Task 8 | 4517:7・4517:9・4517:12 | 520 | 6 | 混ざりを分ける（lane/__init__.py と test_lane.py を同じく触り、row_errors が split_groups と同じ組の規則を使う） | 8 |  |
| 優先の順 | Task 9 | 4517:12 | 400 | 7 | 計画の行の判定（行の judgments から優先を求め、lane/__init__.py と plan/cli.py を同じく触る） | 10 |  |
| 計画の手順書 | Task 10 | 4517:9・4517:12 | 140 | 8 | 計画の行の判定（手順が行の judgments の形を指す）、優先の順（手順が優先の順の並べ直しを指す） | 13 |  |
| 完了判定の照らし直し | Task 11 | 4517:8・4517:11 | 600 | 6 | 混ざりを分ける（recheck が sprint_mode の側の規則を使い、command.py・run.py・progress.json を同じく触る）、判定の記録（stage-notes.md を同じく触る） | 9 |  |
| 流し直し | Task 12 | 4517:6 | 500 | 8 | 完了判定の照らし直し（mode_check を rerun_floor へ写す）、優先の順（lane/__init__.py と test_lane.py を同じく触る） | 14 |  |
| 分けた変更の続き | Task 13 | 4517:8 | 220 | 9 | 流し直し（command.py と context.schema.json を同じく触る）、計画の手順書（parallel-plan.md を同じく触る） | 16 |  |
| operation の承認 | Task 14 | 4517:13 | 320 | 7 | 完了判定の照らし直し（適用前の確かめが mode_check の形で失敗にし、run.py と test_run.py を同じく触る）、モードの定義（operation.json と test_definition.py を同じく触る） | 11 |  |
| リポジトリの知識の工程 | Task 15 | 4517:11 | 450 | 10 | 分けた変更の続き（command.py を同じく触る）、operation の承認（run.py・test_run.py・test_definition.py を同じく触る） | 17 |  |
| リポジトリの知識の手順書 | Task 16 | 4517:11 | 300 | 11 | リポジトリの知識の工程（手順書が outside_reader と documents と merge の入出力を指す） | 18 |  |
| リリース後レビュー | Task 17 | 4517:2・4517:13 | 600 | 2 | モードの定義（工程「リリース後レビュー」の定義の入出力を使う） | 4 |  |
| hotfix の手順書 | Task 18 | 4517:1・4517:2・4517:3 | 220 | 7 | 判定の基準（development-workflow の SKILL.md を同じく触る）、完了判定の照らし直し（stage-notes.md を同じく触る）、リリース後レビュー（手順書が run --post-release を指す） | 12 |  |
| 旧い経路を消す | Task 19 | 4517:1・4517:10 | 160 | 8 | hotfix の手順書（置き換える先の hotfix のスプリントの始め方ができてから旧い経路を消す）、判定の基準（glossary.md は基準の文書のリンク先の語を使う） | 15 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 判定の基準、モードの定義 | 判定の基準: モードの定義、判定の部品、リリース後レビュー<br>モードの定義: 判定の基準 | 無し |
| 2 | 判定の部品、リリース後レビュー | 判定の部品: 判定の基準、リリース後レビュー<br>リリース後レビュー: 判定の基準、判定の部品、判定の記録、工程表の作り直し、混ざりを分ける、計画の行の判定、優先の順、計画の手順書、完了判定の照らし直し、流し直し、分けた変更の続き、operation の承認、リポジトリの知識の工程、リポジトリの知識の手順書 | モードの定義 → 判定の部品: priority_of と高さが hotfix を含むモードの定義を読む<br>モードの定義 → リリース後レビュー: 工程「リリース後レビュー」の定義の入出力を使う |
| 3 | 判定の記録 | 判定の記録: リリース後レビュー | 判定の基準 → 判定の記録: 作業の種類 mode の excerpt が mode-criteria.md を指す<br>判定の部品 → 判定の記録: 要求の工程の終わりに check を当てる<br>モードの定義 → 判定の記録: context.schema.json と test_definition.py を同じく触る |
| 4 | 工程表の作り直し | 工程表の作り直し: リリース後レビュー | 判定の記録 → 工程表の作り直し: mode_decided と印 judgment の上に改訂を足し、command.py と run.py を同じく触る |
| 5 | 混ざりを分ける | 混ざりを分ける: リリース後レビュー | 工程表の作り直し → 混ざりを分ける: 分けた後の判定の記録で改訂を作る経路を使い、command.py と run.py を同じく触る |
| 6 | 計画の行の判定、完了判定の照らし直し | 計画の行の判定: 完了判定の照らし直し、operation の承認、リリース後レビュー、hotfix の手順書、旧い経路を消す<br>完了判定の照らし直し: 計画の行の判定、優先の順、計画の手順書、リリース後レビュー | 混ざりを分ける → 計画の行の判定: lane/__init__.py と test_lane.py を同じく触り、row_errors が split_groups と同じ組の規則を使う<br>混ざりを分ける → 完了判定の照らし直し: recheck が sprint_mode の側の規則を使い、command.py・run.py・progress.json を同じく触る<br>判定の記録 → 完了判定の照らし直し: stage-notes.md を同じく触る |
| 7 | 優先の順、operation の承認、hotfix の手順書 | 優先の順: 完了判定の照らし直し、operation の承認、リリース後レビュー、hotfix の手順書、旧い経路を消す<br>operation の承認: 計画の行の判定、優先の順、計画の手順書、流し直し、分けた変更の続き、リリース後レビュー、hotfix の手順書、旧い経路を消す<br>hotfix の手順書: 計画の行の判定、優先の順、計画の手順書、流し直し、分けた変更の続き、operation の承認、リポジトリの知識の工程、リポジトリの知識の手順書 | 計画の行の判定 → 優先の順: 行の judgments から優先を求め、lane/__init__.py と plan/cli.py を同じく触る<br>完了判定の照らし直し → operation の承認: 適用前の確かめが mode_check の形で失敗にし、run.py と test_run.py を同じく触る<br>モードの定義 → operation の承認: operation.json と test_definition.py を同じく触る<br>判定の基準 → hotfix の手順書: development-workflow の SKILL.md を同じく触る<br>完了判定の照らし直し → hotfix の手順書: stage-notes.md を同じく触る<br>リリース後レビュー → hotfix の手順書: 手順書が run --post-release を指す |
| 8 | 計画の手順書、流し直し、旧い経路を消す | 計画の手順書: 完了判定の照らし直し、流し直し、operation の承認、リリース後レビュー、hotfix の手順書、旧い経路を消す<br>流し直し: 計画の手順書、operation の承認、リリース後レビュー、hotfix の手順書、旧い経路を消す<br>旧い経路を消す: 計画の行の判定、優先の順、計画の手順書、流し直し、分けた変更の続き、operation の承認、リポジトリの知識の工程、リポジトリの知識の手順書 | 計画の行の判定 → 計画の手順書: 手順が行の judgments の形を指す<br>優先の順 → 計画の手順書: 手順が優先の順の並べ直しを指す<br>完了判定の照らし直し → 流し直し: mode_check を rerun_floor へ写す<br>優先の順 → 流し直し: lane/__init__.py と test_lane.py を同じく触る<br>hotfix の手順書 → 旧い経路を消す: 置き換える先の hotfix のスプリントの始め方ができてから旧い経路を消す<br>判定の基準 → 旧い経路を消す: glossary.md は基準の文書のリンク先の語を使う |
| 9 | 分けた変更の続き | 分けた変更の続き: operation の承認、リリース後レビュー、hotfix の手順書、旧い経路を消す | 流し直し → 分けた変更の続き: command.py と context.schema.json を同じく触る<br>計画の手順書 → 分けた変更の続き: parallel-plan.md を同じく触る |
| 10 | リポジトリの知識の工程 | リポジトリの知識の工程: リリース後レビュー、hotfix の手順書、旧い経路を消す | 分けた変更の続き → リポジトリの知識の工程: command.py を同じく触る<br>operation の承認 → リポジトリの知識の工程: run.py・test_run.py・test_definition.py を同じく触る |
| 11 | リポジトリの知識の手順書 | リポジトリの知識の手順書: リリース後レビュー、hotfix の手順書、旧い経路を消す | リポジトリの知識の工程 → リポジトリの知識の手順書: 手順書が outside_reader と documents と merge の入出力を指す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 新しい規則は新設の `judgment.py` に置き、`command.py`（970 行）と `run.py`（999 行）には呼び出しだけを足す。19 タスクのうち `command.py` を触るのは 7（37%）、`run.py` は 6（32%）で、覆うテストは `test_command*.py` 120 件・`test_run*.py` 152 件ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `command.py`・`run.py` の判定の呼び出し（`_cmd_finish` と `_finish_stage` の両方に置く判定・分割・`mode_check` の分岐）と、2 つのファイルの大きさ | 手で終える経路と流して終える経路に同じ形の分岐が 4 種類入り、どちらのファイルも 1,000 行を超える見込みである |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `judgments` を必須にすると、既存のレーンと計画のテストの行が一斉に落ちる | Task 8 でテストの行の作り方を 1 か所の補助へ寄せてから必須にする。見込みの行数に含めた |
| 改訂 2 の後に、前の改訂の事象を読む箇所が残る | Task 6 で `progress show`・`next`・`finish`・`gathered`・レーンの状態を改訂 2 の直後に読むテストを足す（設計書の「改訂 2 の読み手」） |
| 分割案の木の確かめ（一時のインデックスで木の SHA を比べる）を置くコードのファイルが地図に無い | Task 11 で完了判定の手順として書き、コードの置き場が要ると分かったら、足すファイルと理由をそのタスクの変更内容に書く |
| 単位の見込みの行数が 400 行を超える単位がある | どれも 1,000 行以下で、依存の向きに沿って切った。超えた単位は実装の後の実際の行数で次の計画の見込みを直す |

## 完了の定義
- [ ] 受け入れ条件 4517:1〜4517:13 をすべて満たし、条件ごとに検証手段と結果が対応している（4517:5 は設計書の「判定し直した分布」で満たした）
- [ ] 範囲のテスト（`uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress plugins/ndf/tests/route plugins/ndf/tests/domains/crossreview -q -n 4`）と `ndf check`・`claude plugin validate .` が通り、全体のテストは PR の CI で通る
- [ ] 手動確認: 並列の計画のレーンで `--mode` を持たない行を 1 本始め、要求の工程の後にスプリントのモードが判定の記録から決まることを `ndf progress show` で見る
