# #4050 #4088: 並列の計画の 7 つのフェーズ・実装の待ち・空いた時間にやることの一覧

## 関連リンク

- 要求仕様: [issue-4050-requirements.md](./issue-4050-requirements.md)（#4050 https://github.com/devbasex/ai-plugins/issues/4050 ）・[issue-4088-requirements.md](./issue-4088-requirements.md)（#4088 https://github.com/devbasex/ai-plugins/issues/4088 ）。受け入れ条件は `<課題>:<番号>` で指す
- 設計書: [issue-4050-4088-design.md](./issue-4050-4088-design.md)。モデル文書は [issue-4050-4088-design-model.md](./issue-4050-4088-design-model.md)、詳細設計書は [issue-4050-4088-design-detail.md](./issue-4050-4088-design-detail.md)
- モード: `standard`（公開のコマンド `ndf lanes`・`ndf progress next` の引数と結果、工程の並びを変えるため）

#4050 の受け入れ条件 3・16（#4091 へ分けた）・18（#4211）・20（#4210）はこの計画に載せない。条件 15（待った時間の比較）は入れた後の計画の記録で数えるので、タスクを持たない。#4088 の 1・2 点は #4091 の計画（[issue-4091-4085-plan.md](./issue-4091-4085-plan.md)）にある。

## 修正対象

詳細設計書の「地図」から引き写す。パスは `plugins/ndf/` からの相対で書き、リポジトリの根のファイルには `（根）` を付ける。

| ファイル | 変える中身 |
| --- | --- |
| `contracts/workflow/phases.json`（新設） | 7 つのフェーズの排他・順序（`requires`）・文脈の依存・担い手 |
| `contracts/workflow/ndf.schema.json` | `phase` の enum を `phases.json` の id にし、required から外す |
| `contracts/workflow/stages/*.json`（`cleanup`・`plan-to-spec`・`layout-review`・`release-verification`・`retrospective`・`backlog`） | `phase` の値。クリーンアップは `phase` 無し。確定仕様化の inputs から worktree・branch を外す |
| `contracts/workflow/modes/*.json`（5 つ） | クリーンアップはマージの直後（本番の承認を取るリポジトリではデプロイの直後で、今の位置のまま）、確定仕様化をデプロイの後ろへ |
| `contracts/templates/plan-to-spec.json` | 確定仕様化の worktree を終わりに片付ける |
| `contracts/workflow/progress.json` | 事象 7 つ（`row_held`・`row_entered`・`row_drift_reviewed`・`lane_held`・`lane_row_ended`・`idle_listed`・`idle_adjusted`）、`lane_added` の書き手、`row_started` の `gated` |
| `contracts/limits/parallel-run.idle-reuse.json`・`parallel-run.relist.json`（新設） | 一覧を使い回す秒と、作り直しの待ちを知らせるまでの秒 |
| `contracts/domains/env.json`・`docs/contracts/env.md` | `NDF_LANES_RUN` の行（`env.md` は `ndf check --write-spec` で作り直す） |
| `contracts/schemas/io/lanes.args.schema.json`・`progress.args.schema.json` | `ndf lanes idle` の引数、`ndf progress next` の `--spec-paths`・`--drift-reviewed` |
| `docs/contracts/commands.md` | `ndf lanes idle`・`status`・`wait` と `ndf progress next` の結果と引数 |
| `src/ndf/progress/stages.py`・`definition.py` | `PhaseDef`・`Snapshot.phases`、`load_phases` と `phase`・`requires` の検査 |
| `src/ndf/progress/model.py` | `design_branch_issues`（設計ブランチの番号） |
| `src/ndf/adapters/github.py` | `GitHub.pages`（REST の一覧のページ送り） |
| `src/ndf/progress/run.py` | `decide`（順序の候補）・`Env.hold`・`Env.hold_all`・`Env.peek`・`_start`・`_drive`・`wait`・`report`・`--spec-paths`・`--drift-reviewed` |
| `src/ndf/progress/gate/answering.py` | `lane_env`（`hold`・`hold_all`・`peek`・`review_drift` をレーンの関数につなぐ） |
| `src/ndf/progress/lane/types.py`・`fold.py` | `LaneRow` の待ちとフェーズの欄、`HoldItem`・`HoldResult`・`Begin`・`BaseRef`、事象の畳み込みと `fold_idle` |
| `src/ndf/progress/lane/rules.py` | `phase_wait`・`phase_of`・`occupants`・`spec_overlaps`・`implementation_wait`、`next_row`・`wakeable_lanes`・`_order_graph`・`_after_sources` |
| `src/ndf/progress/lane/__init__.py` | `enter_phase`・`hold_phases`・`begin_implementation`・`review_drift`・`changed_paths`・`drift`、`start_row`（`gated`）・`end_row`（`lane_row_ended`） |
| `src/ndf/progress/lane/liveness.py` | `HELD`（待ちの行を止まりとして知らせない） |
| `src/ndf/progress/plan/__init__.py` | 表示（`_row_item`・`_lane_items`・`_plan_metrics`）、`add_lane` の書き手と `idle`、`complete_plan` |
| `src/ndf/progress/plan/idle.py`（新設） | `refresh`・`adjust`・`current`・`show`・`order`・`relist_pending` |
| `src/ndf/progress/plan/run.py`・`run_decide.py` | `advance`（`NDF_LANES_RUN`）・`snapshot_of`・`assign_idle`、`Snapshot` の `released`・`idle`・`relist`・`free`、`_launches`・`_after_observe`・`decide`・`_assignable`・`still_skipped`・`Assign` |
| `src/ndf/progress/plan/wait_decide.py` | `NOTICE_KINDS` に `lane_held`・`lane_row_ended` |
| `src/ndf/progress/plan/cli.py` | `ndf lanes idle refresh / set / show`・`caller_actor` |
| `skills/development-workflow/SKILL.md`・`references/agent-layers.md`・`context-window.md`・`parallel.md`・`parallel-checks.md`、`skills/issue-plan-strategy/references/parallel-plan.md`、`skills/plan-to-spec/SKILL.md` | 詳細設計書の「手順書と契約」の表のとおり |
| `docs/glossary/glossary.json`・`docs/glossary.md`（根） | 設計書の「用語」の 10 語（`glossary.md` は `ndf records glossary render` で作り直す） |
| `tests/progress/test_lane.py`・`test_plan.py`・`test_plan_run.py`・`test_plan_wait.py`・`test_run_hold.py`（新設）・`test_plan_idle.py`（新設） | 詳細設計書の節ごとの「単体テストの観点」 |
| `tests/progress/test_definition.py` | 設計書の「設計の結果」に無いファイルを足す。`load_phases` と工程の定義の `phase` の検査は、今の工程の定義の読み込みを縛る試験と同じファイルに置くのが読みやすいため |

見込みの行数は、追加と削除の和である。再生成で作る `plugins/ndf/docs/contracts/env.md` と `docs/glossary.md` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)plugins/ndf/docs/contracts/env.md' ':(exclude)docs/glossary.md' ':(exclude)issues/issue-*'`）。

## タスク分解

### Task 1: 今の工程の順と開発ループの行の after を縛る退行テスト

- **対象ファイル:** `tests/progress/test_run_hold.py`（新設）・`tests/progress/test_lane.py`
- **変更内容:** 機能追加の最初のタスクとして、変えてはいけない今の振る舞いを先に縛る。`after` を持たないレーン・`after` を始めから満たすレーンのスプリントの行・計画の外のスプリント（`--parent` 無し）が、実装の手前で待たずに工程を流すことを試験にする。開発ループの行が `after` を満たすまで始まらないことも試験にする。今のコードで通る
- **満たす受け入れ条件:** 4050:6・4050:7
- **進め方:** 今の振る舞いで通る試験を書いてコミットする。以後のタスクで落ちたら、そのタスクの変更が振る舞いを壊している

### Task 2: フェーズの表と工程の並び

- **対象ファイル:** `contracts/workflow/phases.json`（新設）・`ndf.schema.json`・`stages/*.json`（6 つ）・`modes/*.json`（5 つ）・`contracts/templates/plan-to-spec.json`・`src/ndf/progress/stages.py`・`definition.py`・`src/ndf/domains/worktree/spec.py`（新設）・`tests/progress/test_definition.py`
- **変更内容:** 詳細設計書の節「フェーズの表・順序・排他」の契約の形と `load_phases`・`_stage_def`。フェーズの表に無い `phase` の値と、輪を作る `requires` を読み込みで断る。全モードでクリーンアップをマージの直後（本番の承認を取るリポジトリではデプロイの直後で、今の位置のまま）に置き、確定仕様化をデプロイの後ろへ移す（2026-11-30 に #4409 の決定 6 と合わせて直した）。確定仕様化の作業場所の判定と削除（`src/ndf/domains/worktree/spec.py` の `spec_verdict`・`remove_spec`）もここで足す。`plan-to-spec.json` のテンプレートの後片付けが前提にするため（2026-11-30 に足した）。旧形式のスプリント（`phases` を持たないスナップショット）は今の並びのまま最後まで進める
- **満たす受け入れ条件:** 4050:17
- **進め方:** 失敗するテスト（`load_phases` の値と断る表・全モードの並び）→ 通す最小実装 → 整理

### Task 3: フェーズに入るか待つかをレーンに記録する

- **対象ファイル:** `contracts/workflow/progress.json`・`src/ndf/progress/lane/types.py`・`fold.py`・`rules.py`・`__init__.py`・`tests/progress/test_lane.py`
- **変更内容:** 事象 `row_held`・`row_entered`・`lane_held` と畳み込み、`LaneRow` の `phase`・`entered`・`held_*`・`holding`、`HoldItem`・`HoldResult`、`rules.phase_wait`・`phase_of`・`occupants`、`lane.enter_phase`・`hold_phases`。詳細設計書の「`enter_phase` の手順」「`hold_phases` の手順」のとおり、全候補が待つときだけ 1 件書き、打ち直しても増やさない
- **満たす受け入れ条件:** 無し（Task 4 と合わせて 4050:21 を満たす）
- **進め方:** 失敗するテスト（`phase_of`・`occupants` と `enter_phase`・`hold_phases` の単体テストの観点）→ 通す最小実装 → 整理

### Task 4: 順序を満たした工程を候補にし、フェーズの境で Env.hold を呼ぶ

- **対象ファイル:** `src/ndf/progress/run.py`・`src/ndf/progress/gate/answering.py`・`tests/progress/test_run_hold.py`
- **変更内容:** `decide` が `requires` を満たした工程を候補にし、フェーズの最初の工程の手前で `Env.hold`（全候補なら `Env.hold_all`）を呼ぶ。`work`・`wait`・`next` のどれでも待ちを返す（`_hold_report`）。`lane_env` がレーンの関数につなぐ。計画の外のスプリントは `Env.hold` を持たず今のとおり流れる
- **満たす受け入れ条件:** 4050:21
- **進め方:** 失敗するテスト（`decide` の候補の順・リリース承認ゲートに同じリポジトリの 2 本が着いても待たない）→ 通す最小実装 → 整理

### Task 5: 確定仕様化に入る前に書くパスを登録させ、重なる行を待たせる

- **対象ファイル:** `src/ndf/progress/lane/rules.py`・`__init__.py`・`types.py`・`src/ndf/progress/run.py`・`contracts/schemas/io/progress.args.schema.json`・`skills/plan-to-spec/SKILL.md`・`tests/progress/test_lane.py`・`tests/progress/test_run_hold.py`
- **変更内容:** `rules.spec_overlaps`、`LaneRow.spec_paths`、`run.py` の `_register_report` と `next --spec-paths`。確定仕様化に着いた行の最初の `next` は記録を書かずに登録を求める。`none` の登録は重ならない。`plan-to-spec` の Skill に、基のブランチから自分の worktree を作ることと、書く確定仕様のパスを最初に決めることを書く
- **満たす受け入れ条件:** 4050:19
- **進め方:** 失敗するテスト（`spec_overlaps` の glob と具体のパス・登録の求め・重ならない 2 本が同時に入る）→ 通す最小実装 → 整理

### Task 6: スプリントの行を after を見ずに始め、実装の手前で待たせる

- **対象ファイル:** `contracts/workflow/progress.json`・`src/ndf/progress/lane/types.py`・`fold.py`・`rules.py`・`__init__.py`・`src/ndf/progress/gate/answering.py`・`tests/progress/test_lane.py`・`tests/progress/test_run_hold.py`
- **変更内容:** `next_row`・`wakeable_lanes` がスプリントの行では `after` を見ない。`rules.implementation_wait`・`lane.begin_implementation`（`row_implementing` の前に待ちを照らす）・`start_row` の `gated`。I13 の辺を実装の開始で切り替える（`_order_graph`・`_after_sources`。決定 14）
- **満たす受け入れ条件:** 4050:1・4050:2・4050:6
- **進め方:** 失敗するテスト（`after: [A]` の B が設計を流し、実装の手前で待つ）→ 通す最小実装 → 整理。Task 1 の試験が通り続けることを確かめる

### Task 7: 待つ間に変わったファイルを示し、確認を記録する

- **対象ファイル:** `src/ndf/progress/lane/__init__.py`・`fold.py`・`src/ndf/progress/run.py`・`src/ndf/progress/gate/answering.py`・`contracts/schemas/io/progress.args.schema.json`・`tests/progress/test_run_hold.py`
- **変更内容:** `lane.changed_paths`・`drift`・`review_drift`、事象 `row_drift_reviewed`、`run.py` の `_drift_report` と `next --drift-reviewed`。待ちが解けて実装を始めるとき、`touches` に当たるファイルのうち待ち始めてから基のブランチで変わったものを結果に載せる。待たなかった行には載せない
- **満たす受け入れ条件:** 4050:5
- **進め方:** 失敗するテスト（変わったファイルあり・無し・待たなかった行）→ 通す最小実装 → 整理

### Task 8: 待ちの行の生死と表示と知らせ

- **対象ファイル:** `src/ndf/progress/lane/liveness.py`・`__init__.py`・`src/ndf/progress/plan/__init__.py`・`wait_decide.py`・`tests/progress/test_plan.py`・`tests/progress/test_plan_wait.py`
- **変更内容:** `liveness.judge` が待ちの行を `HELD` と判定して止まりとして知らせない。`ndf lanes status` にレーンの `touches` と、待ちの行の待つ先・待ち始めた時刻を出す。`end_row` が `lane_row_ended` を書き、`wait_decide.NOTICE_KINDS` に `lane_held`・`lane_row_ended` を足して、同じ待ちを 2 回返さない
- **満たす受け入れ条件:** 4050:8・4050:11
- **進め方:** 失敗するテスト（`status` の欄・`wait` の知らせが 1 回）→ 通す最小実装 → 整理

### Task 9: 待ちが解けた行を既存の席のまま起動し直す

- **対象ファイル:** `src/ndf/progress/plan/run.py`・`run_decide.py`・`tests/progress/test_plan_run.py`
- **変更内容:** `snapshot_of` が待ちの解けた行を `Snapshot.released` に載せ、`_launches` が続きの起動（上限の判定を通さない）を 1 回だけ出す。1 行に続きの手を 1 つに絞る（`_after_observe`）。決まった回数続けて失敗したら打ち切って知らせる
- **満たす受け入れ条件:** 4050:4
- **進め方:** 失敗するテスト（解けた後に 1 回だけ起動・満たす前は起動しない・失敗の打ち切り）→ 通す最小実装 → 整理

### Task 10: 空いた時間にやることの一覧を作り直し、変化が無ければ使い回す

- **対象ファイル:** `contracts/workflow/progress.json`・`contracts/limits/parallel-run.idle-reuse.json`（新設）・`parallel-run.relist.json`（新設）・`src/ndf/progress/model.py`・`src/ndf/adapters/github.py`・`src/ndf/progress/lane/fold.py`・`src/ndf/progress/plan/idle.py`（新設）・`tests/progress/test_plan_idle.py`（新設）
- **変更内容:** 事象 `idle_listed`・`idle_adjusted` と `fold_idle`、`idle.refresh`・`current`・`order`・`relist_pending`、`model.design_branch_issues`、`GitHub.pages`。設計文書の番号は既存の `issue_docs.design_issues` で読む（決定 27）。計画に変化が無く決まった秒を越えていなければ GitHub を読まずに前の一覧を使う（決定 24）
- **満たす受け入れ条件:** 4050:9・4088:5
- **進め方:** 失敗するテスト（項目の選び方と並び・時間切れの観測が続いても GitHub の呼び出しが上限に収まる）→ 通す最小実装 → 整理

### Task 11: 一覧の書き手をオーガナイザーに限り、ndf lanes idle を足す

- **対象ファイル:** `contracts/domains/env.json`・`docs/contracts/env.md`・`contracts/schemas/io/lanes.args.schema.json`・`src/ndf/progress/plan/idle.py`・`cli.py`・`tests/progress/test_plan_idle.py`
- **変更内容:** `ndf lanes idle refresh / set / show`、`idle.adjust`・`show`、`cli.caller_actor`。書き手は環境変数のマーカーから「オーガナイザーでない」ものを先に見て決め、耐久ワークフローは `NDF_LANES_RUN` を持つ（決定 23）。`show` は項目・作った時刻・マシン全体の空きの数を返す
- **満たす受け入れ条件:** 4050:10・4088:4
- **進め方:** 失敗するテスト（中継の子でない環境・耐久ワークフローの起動経路・レーンの conductor から書くと断られる）→ 通す最小実装 → 整理

### Task 12: 空きのある読み直しで一覧の先頭をレーンとして足す

- **対象ファイル:** `src/ndf/progress/plan/run.py`・`run_decide.py`・`src/ndf/progress/plan/__init__.py`・`tests/progress/test_plan_run.py`・`tests/progress/test_plan.py`
- **変更内容:** `run.assign_idle`（耐久ステップ）・`run_decide.Assign`・`_assignable`・`still_skipped`、`advance` が起動の最初に `NDF_LANES_RUN` を置く、`add_lane` の書き手と `idle`、`complete_plan` が一覧と作り直しが残る間は完了にしない。全行が終わった後も、終わったレーンのラッパーを止める手を割り当てより先に打つ（決定 26）
- **満たす受け入れ条件:** 4050:12・4088:3
- **進め方:** 失敗するテスト（1 回の読み直しで 1 本だけ足す・空き 0 では足さない・上限 1 で最後の行のラッパーを先に止めてから割り当てる）→ 通す最小実装 → 整理

### Task 13: 手順書と契約に #4050 が提供する振る舞いだけを書く

- **対象ファイル:** `skills/development-workflow/references/parallel.md`・`parallel-checks.md`・`skills/issue-plan-strategy/references/parallel-plan.md`・`skills/development-workflow/SKILL.md`・`references/agent-layers.md`・`references/context-window.md`・`docs/contracts/commands.md`・`docs/glossary/glossary.json`（根）・`docs/glossary.md`（根）
- **変更内容:** 詳細設計書の節「手順書と契約」の表のとおり。待つ行のラッパーの停止・席を返した行の数え方・回答の経路は書かない（決定 25。#4091 の計画の Task 7 が書く）。#4050 の受け入れ条件 4 と事象 E6 が起動し直しを既存の席のまま 1 通りで書いていることを読み合わせる
- **満たす受け入れ条件:** 4050:13・4050:14・4088:6・4088:7
- **進め方:** テスト駆動を適用しない（手順書と契約の文書で、`.md` の文言を照合するテストは書かない方針のため）。`ndf check --write-spec` と `ndf records glossary render` で作り直し、実装と読み合わせる

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| フェーズの表 | Task 1・2 | 4050:6・4050:7・4050:17 | 540 | 1 | 無し | 1 |  |
| フェーズの境 | Task 3・4 | 4050:21 | 850 | 2 | フェーズの表（フェーズの境の判定が、フェーズの表（phases.json）と StageDef.phase を読む） | 2 |  |
| 確定仕様化の排他 | Task 5 | 4050:19 | 350 | 3 | フェーズの境（登録の求めと待ちが、フェーズの境の Env.hold と enter_phase の上に乗る） | 3 |  |
| 実装の待ち | Task 6・7 | 4050:1・4050:2・4050:5・4050:6 | 800 | 4 | フェーズの境（実装の待ちが、フェーズの境の Env.hold と row_held の上に乗る）、確定仕様化の排他（同じ rules.py・lane/__init__.py・run.py を触るので、先に入れた方へ合わせる） | 4 |  |
| 待ちの表示と起動し直し | Task 8・9 | 4050:4・4050:8・4050:11 | 650 | 5 | 実装の待ち（表示・知らせ・起動し直しが、実装の待ちの記録（row_held・implementation_wait）を読む） | 5 |  |
| 空いた時間にやることの一覧 | Task 10・11 | 4050:9・4050:10・4088:4・4088:5 | 850 | 5 | 実装の待ち（同じ progress.json と fold.py に事象を足すので、先に入れた方へ合わせる） | 6 |  |
| 一覧からの割り当て | Task 12 | 4050:12・4088:3 | 450 | 6 | 待ちの表示と起動し直し（割り当ては起動し直しの手（Snapshot.released）より後に選ばれ、同じ run.py・run_decide.py・plan/__init__.py を触る）、空いた時間にやることの一覧（割り当てが一覧（idle.current・relist_pending）を読む） | 7 |  |
| 手順書と契約 | Task 13 | 4050:13・4050:14・4088:6・4088:7 | 350 | 7 | 確定仕様化の排他（手順書とコマンドの契約が、登録の求めの振る舞いを書く）、一覧からの割り当て（手順書とコマンドの契約が、実装した待ち・一覧・割り当ての振る舞いを書く） | 9 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | フェーズの表 | フェーズの表: 無し | 無し |
| 2 | フェーズの境 | フェーズの境: 無し | フェーズの表 → フェーズの境: フェーズの境の判定が、フェーズの表（phases.json）と StageDef.phase を読む |
| 3 | 確定仕様化の排他 | 確定仕様化の排他: 無し | フェーズの境 → 確定仕様化の排他: 登録の求めと待ちが、フェーズの境の Env.hold と enter_phase の上に乗る |
| 4 | 実装の待ち | 実装の待ち: 無し | フェーズの境 → 実装の待ち: 実装の待ちが、フェーズの境の Env.hold と row_held の上に乗る<br>確定仕様化の排他 → 実装の待ち: 同じ rules.py・lane/__init__.py・run.py を触るので、先に入れた方へ合わせる |
| 5 | 待ちの表示と起動し直し、空いた時間にやることの一覧 | 待ちの表示と起動し直し: 空いた時間にやることの一覧<br>空いた時間にやることの一覧: 待ちの表示と起動し直し | 実装の待ち → 待ちの表示と起動し直し: 表示・知らせ・起動し直しが、実装の待ちの記録（row_held・implementation_wait）を読む<br>実装の待ち → 空いた時間にやることの一覧: 同じ progress.json と fold.py に事象を足すので、先に入れた方へ合わせる |
| 6 | 一覧からの割り当て | 一覧からの割り当て: 無し | 待ちの表示と起動し直し → 一覧からの割り当て: 割り当ては起動し直しの手（Snapshot.released）より後に選ばれ、同じ run.py・run_decide.py・plan/__init__.py を触る<br>空いた時間にやることの一覧 → 一覧からの割り当て: 割り当てが一覧（idle.current・relist_pending）を読む |
| 7 | 手順書と契約 | 手順書と契約: 席の段階（#4085）、返す理由と生死（#4085）、席の返却（#4085）、席の取り直し（#4091） | 確定仕様化の排他 → 手順書と契約: 手順書とコマンドの契約が、登録の求めの振る舞いを書く<br>一覧からの割り当て → 手順書と契約: 手順書とコマンドの契約が、実装した待ち・一覧・割り当ての振る舞いを書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るファイルで最も大きいのは `src/ndf/progress/run.py` の 992 行で、ほかは 941 行以下。13 タスクのうち同じファイルを触る割合が最も高いのは `lane/__init__.py`・`test_run_hold.py` の 5 タスク（38%）。覆うテストは `test_run.py` 63・`test_definition.py` 54・`test_plan_run.py` 47・`test_plan.py` 30・`test_lane.py` 22・`test_plan_wait.py` 11 件で、新しい関数はどれも新しい節か新設のファイル（`plan/idle.py`）に入る |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `lane/__init__.py` の `enter_phase`・`hold_phases`・`begin_implementation` の、計画の排他の中で読み直して書く処理の重複。`run.py` の `_hold_report`・`_register_report`・`_drift_report` の結果の組み立て | 3 つの単位（フェーズの境・確定仕様化の排他・実装の待ち）が同じ形の処理を別々に足すため |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 工程の並びを変えると、進行中の旧形式のスプリントが再開で落ちる | Task 2 で旧形式のスプリントを今の並びのまま最後まで進める試験を置く（詳細設計書の「旧形式のスプリント」） |
| 単位がほぼ直列に並び、`progress.json`・`fold.py`・`rules.py` を何度も触る | 単位の `after` で順を固定し、後の単位は先にマージした単位の上で作る |
| #4091 の単位がこの計画の単位の後に乗る | #4091 の計画の単位「席の段階」が、この計画の「一覧からの割り当て」の後に流れる |

## 完了の定義

- [ ] 受け入れ条件 4050:1・2・4〜14・17・19・21 と 4088:3〜7 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] `standard` の検証の段階（`quality-gates`）を通している
