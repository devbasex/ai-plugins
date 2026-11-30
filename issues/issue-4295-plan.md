# #4295: レーンの触る場所をファイル単位にし、実際に変えたファイルの重なりを知らせる

## 関連リンク
- 要求仕様: [issue-4295-requirements.md](./issue-4295-requirements.md)（正は [#4295](https://github.com/devbasex/ai-plugins/issues/4295) の本文）。受け入れ条件は番号で指す
- 設計書: [issue-4295-2037-design.md](./issue-4295-2037-design.md)、詳細設計書: [issue-4295-2037-design-detail.md](./issue-4295-2037-design-detail.md)（2 つの課題で共通。不変条件と決定の番号はこの設計書の番号）
- 同じスプリントの実装計画: [issue-2037-plan.md](./issue-2037-plan.md)
- モード: `standard`。スプリントの課題が 2 つで、公開インタフェースも変わるので、実装計画を省かない

「設計の記録」の単位をマージすると、印の無い計画でも、記録した行は I13 が記録の値で比べる（決定 3）。印 `touches_from_design` を書くと定める手順書は最後の単位に置くので、それまでは設計の前の行を I13 から外す動きは始まらない。受け入れ条件 7 は、設計で採らないと決めた形（決定 4）の条件なので、どの単位にも入れない。

## 修正対象

詳細設計書の「地図」から引き写す。関数ごとの仕様は詳細設計書の各セクションにある。

| ファイル | 変えるタスク |
| --- | --- |
| `plugins/ndf/tests/progress/test_lane.py` | Task 1・2・7・8・10 |
| `plugins/ndf/tests/progress/test_plan_run.py` | Task 1・5・7 |
| `plugins/ndf/tests/progress/test_lane_begin_locked.py` | Task 1・2・10 |
| `plugins/ndf/src/ndf/progress/lane/types.py` | Task 2 |
| `plugins/ndf/src/ndf/progress/lane/fold.py` | Task 2 |
| `plugins/ndf/src/ndf/progress/lane/rules.py` | Task 2・7・8・10 |
| `plugins/ndf/src/ndf/progress/lane/__init__.py` | Task 2・10 |
| `plugins/ndf/src/ndf/progress/lane/launch.py` | Task 2 |
| `plugins/ndf/src/ndf/progress/definition.py` | Task 2 |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | Task 2・7 |
| `plugins/ndf/contracts/workflow/progress.json` | Task 2 |
| `plugins/ndf/contracts/workflow/parallel-plan.schema.json` | Task 2 |
| `plugins/ndf/tests/progress/test_definition.py` | Task 2 |
| `plugins/ndf/src/ndf/core/design_results.py` | Task 3 |
| `plugins/ndf/src/ndf/core/plan/inputs_decide.py` | Task 3 |
| `plugins/ndf/src/ndf/core/plan/units_files.py` | Task 3 |
| `plugins/ndf/tests/core/test_design_results.py` | Task 3 |
| `plugins/ndf/src/ndf/adapters/git.py` | Task 3 |
| `plugins/ndf/tests/adapters/test_git.py` | Task 3 |
| `plugins/ndf/src/ndf/progress/store.py` | Task 4 |
| `plugins/ndf/src/ndf/core/durable.py` | Task 4・5・6・7・9 |
| `plugins/ndf/src/ndf/contracts/limits.py` | Task 4 |
| `plugins/ndf/contracts/limits/parallel-run.touches.json` | Task 4 |
| `plugins/ndf/contracts/schemas/limits.schema.json` | Task 4 |
| `plugins/ndf/tests/progress/test_plan_touches.py` | Task 4・5・6・7・9 |
| `plugins/ndf/src/ndf/progress/plan/touches.py` | Task 5・6・7・9 |
| `plugins/ndf/src/ndf/progress/plan/touches_decide.py` | Task 5・6・7・9 |
| `plugins/ndf/src/ndf/progress/plan/run.py` | Task 5・6・7 |
| `plugins/ndf/src/ndf/progress/plan/run_decide.py` | Task 5 |
| `plugins/ndf/src/ndf/progress/lane/machine.py` | Task 8 |
| `plugins/ndf/tests/progress/test_lane_machine.py` | Task 8 |
| `plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md` | Task 10 |
| `plugins/ndf/skills/development-workflow/references/parallel-checks.md` | Task 10 |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | Task 10 |

## タスク分解

テストは `uv run --frozen --project . --all-extras pytest <対象> -q` で、対象のファイルに絞って流す。

### Task 1: 今の I13・計画の完了・実装の入口の待ちを退行テストで縛る
- **対象ファイル:** `tests/progress/test_lane.py`・`tests/progress/test_plan_run.py`・`tests/progress/test_lane_begin_locked.py`（`plugins/ndf/` からの相対）
- **変更内容:** `test_touch_overlap_errors_as_they_are_now` が通ることを確かめる。印の無い計画の完了と、`after` の待ちが解けた行の `drift` を、足りない場合だけ足す
- **満たす受け入れ条件:** 4295:3
- **進め方:** 退行テストなので、今のコードで通るテストを先に置く

### Task 2: 行の触る場所を畳み込み、I13 と drift が同じ値を使う
- **対象ファイル:** `src/ndf/progress/lane/types.py`・`src/ndf/progress/lane/fold.py`・`src/ndf/progress/lane/rules.py`・`src/ndf/progress/lane/__init__.py`・`src/ndf/progress/lane/launch.py`・`src/ndf/progress/definition.py`・`src/ndf/progress/plan/__init__.py`・`contracts/workflow/progress.json`・`contracts/workflow/parallel-plan.schema.json`・`tests/progress/test_lane.py`・`tests/progress/test_definition.py`・`tests/progress/test_lane_begin_locked.py`（`plugins/ndf/` からの相対）
- **変更内容:** 詳細設計書の「事象のコントラクトと行の触る場所の畳み込み」と、「計画の決まり」の `touches_unsettled`・`row_scope`・`covers`・`touches_meet`・`_origins`・`_touch_hits`・`_touch_errors`・`touched_changes`
- **満たす受け入れ条件:** 4295:3
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。設計書のテスト設計の「I1」「#4295 の 3・I1」「決定 3（待ちが解けた後）」を縛る

### Task 3: 版の中の設計の文書から触るファイルを求める
- **対象ファイル:** `src/ndf/core/design_results.py`・`src/ndf/core/plan/inputs_decide.py`・`src/ndf/core/plan/units_files.py`・`src/ndf/adapters/git.py`・`tests/core/test_design_results.py`・`tests/adapters/test_git.py`（`plugins/ndf/` からの相対）
- **変更内容:** 詳細設計書の「設計の読み手」。git の呼び出しの締め切り（`Git`・`Tree` の `deadline`）を含む。テストの入力は、設計テンプレートが定める表の形（複数のセル、`::` 付き、扱い 3 種類、括弧の注記）から作る
- **満たす受け入れ条件:** 4295:1、4295:4
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。設計書のテスト設計の「手順 1・2」「手順 3」「決定 1（締め切り）」を縛る

### Task 4: 観測の DB の操作に締め切りを当てる
- **対象ファイル:** `src/ndf/progress/store.py`・`src/ndf/core/durable.py`・`src/ndf/contracts/limits.py`・`contracts/limits/parallel-run.touches.json`・`contracts/schemas/limits.schema.json`・`tests/progress/test_plan_touches.py`（`plugins/ndf/` からの相対）
- **変更内容:** 詳細設計書の `open_existing` の `deadline`・`keep`、`run_within`・`budget`・`hold_existing_store` と、上限の設定
- **満たす受け入れ条件:** 4295:4
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 5: 観測の手を耐久ワークフローに足し、設計の触る場所を記録する
- **対象ファイル:** `src/ndf/progress/plan/touches.py`・`src/ndf/progress/plan/touches_decide.py`・`src/ndf/progress/plan/run.py`・`src/ndf/progress/plan/run_decide.py`・`src/ndf/core/durable.py`・`tests/progress/test_plan_touches.py`・`tests/progress/test_plan_run.py`（`plugins/ndf/` からの相対）
- **変更内容:** 詳細設計書の「耐久ワークフローへの組み込み」と `observe_cycle`・`record_designs`・`record_touches`・`counted`。観測の戻り値は `elapsed`・`completable` にする。`gh` の呼び出しは書く前に手元で打つ。`FORMAT_SOURCE_HASH` を書き直す
- **満たす受け入れ条件:** 4295:1、4295:4
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。設計書のテスト設計の「#4295 の 1」「#4295 の 4・I3」「手順 1〜3・I9」「決定 3（開き直し）」「決定 3（置き換える行）」を縛る。比較と入口の待ちに関わる期待は Task 8・9 で縛る

### Task 6: 単位の PR の変えたファイルを行へ記録する
- **対象ファイル:** `src/ndf/progress/plan/touches.py`・`src/ndf/progress/plan/touches_decide.py`・`src/ndf/progress/plan/run.py`・`src/ndf/core/durable.py`・`tests/progress/test_plan_touches.py`（`plugins/ndf/` からの相対）
- **変更内容:** 詳細設計書の `record_diffs`・`assign`・`pick`・`Memory` の読み残しと一覧の読み取り済み時刻。`gh api -i` と `--paginate` の出力は書く前に手元で打って確かめる
- **満たす受け入れ条件:** 4295:5、4295:8
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。設計書のテスト設計の「決定 6」「#4295 の 5・I2」を縛る

### Task 7: 最後の観測で閉じ、計画の完了を待たせる
- **対象ファイル:** `src/ndf/progress/plan/touches.py`・`src/ndf/progress/plan/touches_decide.py`・`src/ndf/progress/plan/run.py`・`src/ndf/progress/plan/__init__.py`・`src/ndf/progress/lane/rules.py`・`src/ndf/core/durable.py`・`tests/progress/test_plan_touches.py`・`tests/progress/test_plan_run.py`・`tests/progress/test_lane.py`（`plugins/ndf/` からの相対）
- **変更内容:** 詳細設計書の `is_final`・`snapshot_of`・`observe`・`complete`・`complete_plan` の `require_final`・`plan_complete`
- **満たす受け入れ条件:** 4295:5、4295:6
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。設計書のテスト設計の「I6」の行を縛る。比較を使う期待は Task 9 で縛る

### Task 8: 重なりの組を求める
- **対象ファイル:** `src/ndf/progress/lane/rules.py`・`src/ndf/progress/lane/machine.py`・`tests/progress/test_lane.py`・`tests/progress/test_lane_machine.py`（`plugins/ndf/` からの相対）
- **変更内容:** 詳細設計書の `overlap_pairs`・`ordered_since`・`touches_wait`・`other_views`
- **満たす受け入れ条件:** 4295:6
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 9: 重なりの知らせと比較済みの事象番号を書く
- **対象ファイル:** `src/ndf/progress/plan/touches.py`・`src/ndf/progress/plan/touches_decide.py`・`src/ndf/core/durable.py`・`tests/progress/test_plan_touches.py`（`plugins/ndf/` からの相対）
- **変更内容:** 詳細設計書の `compare`・`notices`
- **満たす受け入れ条件:** 4295:6
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。設計書のテスト設計の「#4295 の 6」「I4」「I7」「組の規則」の行と、Task 5・7 で後回しにした行を縛る

### Task 10: 実装の入口で設計の重なりを待ち、手順書を直す
- **対象ファイル:** `src/ndf/progress/lane/rules.py`・`src/ndf/progress/lane/__init__.py`・`skills/issue-plan-strategy/references/parallel-plan.md`・`skills/development-workflow/references/parallel-checks.md`・`skills/development-workflow/references/parallel.md`・`tests/progress/test_lane.py`・`tests/progress/test_lane_begin_locked.py`（`plugins/ndf/` からの相対）
- **変更内容:** 詳細設計書の `implementation_wait`（行のキーを足す）・`next_row`・`EXCLUSION_WAITS`・`begin_implementation`・`_begin_locked`・`read_view`（文脈の今の `design_pr` を載せる）と、「計画の書き方・規約と、オーガナイザーの手順」の表。手順書の文を照合するテストは書かない
- **満たす受け入れ条件:** 4295:2、4295:6、4295:8
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。設計書のテスト設計の「#4295 の 2」「決定 3（設計の重なりの待ち）」「決定 3（開き直しの待ち）」「I8」を縛る

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 行の触る場所 | Task 1・2 | 4295:3 | 400 | 1 | 無し | 2 |  |
| 設計の読み手 | Task 3 | 4295:1・4295:4 | 330 | 3 | 単位のプランの touches（#2037。units_files.py を両方が変え、split_symbol を使う） | 6 |  |
| 観測の締め切り | Task 4 | 4295:4 | 380 | 1 | 無し | 3 |  |
| 設計の記録 | Task 5 | 4295:1・4295:4 | 400 | 4 | 行の触る場所（記録の事象と畳み込みを使う）、設計の読み手（scope_of を呼ぶ）、観測の締め切り（run_within を使い、durable.py を両方が変える） | 7 |  |
| 差分の記録 | Task 6 | 4295:5・4295:8 | 400 | 5 | 設計の記録（観測の 1 周に足す） | 8 |  |
| 最後の観測 | Task 7 | 4295:5・4295:6 | 330 | 6 | 差分の記録（差分の記録の後の周を閉じる） | 9 |  |
| 重なりの判定 | Task 8 | 4295:6 | 350 | 7 | 最後の観測（rules.py を両方が変え、final_seq を相手に残す条件に使う） | 10 |  |
| 知らせ | Task 9 | 4295:6 | 400 | 8 | 重なりの判定（overlap_pairs を呼ぶ） | 11 |  |
| 入口の待ちと手順書 | Task 10 | 4295:2・4295:6・4295:8 | 250 | 9 | 知らせ（開いた知らせを待つ先に使う） | 12 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 行の触る場所、観測の締め切り | 行の触る場所: 関数の単位の重なり（#2037）、単位のプランの touches（#2037）、単位の衝突を解く手順（#2037）、設計の読み手、観測の締め切り<br>観測の締め切り: 関数の単位の重なり（#2037）、単位のプランの touches（#2037）、単位の衝突を解く手順（#2037）、行の触る場所、設計の読み手 | 無し |
| 3 | 設計の読み手 | 設計の読み手: 単位の衝突を解く手順（#2037）、行の触る場所、観測の締め切り | 単位のプランの touches（#2037） → 設計の読み手: units_files.py を両方が変え、split_symbol を使う |
| 4 | 設計の記録 | 設計の記録: 単位の衝突を解く手順（#2037） | 行の触る場所 → 設計の記録: 記録の事象と畳み込みを使う<br>設計の読み手 → 設計の記録: scope_of を呼ぶ<br>観測の締め切り → 設計の記録: run_within を使い、durable.py を両方が変える |
| 5 | 差分の記録 | 差分の記録: 単位の衝突を解く手順（#2037） | 設計の記録 → 差分の記録: 観測の 1 周に足す |
| 6 | 最後の観測 | 最後の観測: 単位の衝突を解く手順（#2037） | 差分の記録 → 最後の観測: 差分の記録の後の周を閉じる |
| 7 | 重なりの判定 | 重なりの判定: 単位の衝突を解く手順（#2037） | 最後の観測 → 重なりの判定: rules.py を両方が変え、final_seq を相手に残す条件に使う |
| 8 | 知らせ | 知らせ: 単位の衝突を解く手順（#2037） | 重なりの判定 → 知らせ: overlap_pairs を呼ぶ |
| 9 | 入口の待ちと手順書 | 入口の待ちと手順書: 単位の衝突を解く手順（#2037） | 知らせ → 入口の待ちと手順書: 開いた知らせを待つ先に使う |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | `progress/plan/run_decide.py`（954 行）と `progress/plan/__init__.py`（939 行）は上限 1,000 に近いが、足す行は観測の手と完了の引数の数十行である。新しい読み書きと判断は新設の `touches.py`・`touches_decide.py` に置く。`lane/rules.py` は 477 行、`lane/__init__.py` は 666 行、`plan/run.py` は 777 行。`test_lane.py`（54 件）・`test_lane_machine.py`（31 件）・`test_plan_run.py`（58 件）がある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `progress/plan/touches.py` の `gh_api` と `adapters/github` | GitHub の呼び方と失敗の扱いが 2 か所に分かれないかを見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `run_decide.py`・`plan/__init__.py` が実装中に 1,000 行を超える | 超える分は新設の `touches.py`・`touches_decide.py` へ置く。置けなければ、そのタスクの中で分ける |
| 前の版が始めた耐久ワークフローは `touches_every` を持たない | 0 として読み、観測せず、完了に最後の観測を求めない。Task 5・7 のテストで縛る |
| 3000 件を超えるファイルを変えた単位の PR は、後ろのファイルが記録されない | 設計書の「未確認のまま残ること」のとおり、実機の観測で見る |
| 並行する別のレーンが同じファイル（`progress/lane/`・`progress/plan/`）を変える | 後にマージする側が base-sync で直す。単位のファイルの `files` は予測で、外を変えても失敗にしない |

## 切り戻し手順
- 単位の Pull Request の revert で戻せる。テーブルの形は変えず、移行は無い
- 戻す前に記録した事象 3 件は計画のステートマシンに残る。事象の定義の検査まで通るかは確かめていないので、戻すときに、新しい事象を持つ計画を戻した版で読めることを確かめる
- 戻す前に開いた `touches_overlap` のリクエストは、`ndf lanes request close` で閉じる

## 完了の定義
- [ ] 受け入れ条件 1〜6・8 をすべて満たし、条件ごとに検証手段と結果が対応している（7 は採らないので対象外）
- [ ] `standard` の検証の段階を通る（`ndf loop design-tests --issue 4295` を含む）
- [ ] `ndf check` と CI の検査が通る
