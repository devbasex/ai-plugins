# #2037: 同じファイルでも触る関数が交わらない単位と実装のプランを同時に流す

## 関連リンク
- 要求仕様: [issue-2037-requirements.md](./issue-2037-requirements.md)（正は [#2037](https://github.com/devbasex/ai-plugins/issues/2037) の本文）。受け入れ条件は番号で指す
- 設計書: [issue-4295-2037-design.md](./issue-4295-2037-design.md)、詳細設計書: [issue-4295-2037-design-detail.md](./issue-4295-2037-design-detail.md)（2 つの課題で共通。不変条件と決定の番号はこの設計書の番号）
- 同じスプリントの実装計画: [issue-4295-plan.md](./issue-4295-plan.md)
- モード: `standard`。スプリントの課題が 2 つで、公開インタフェースも変わるので、実装計画を省かない

#4295 の「設計の読み手」の単位は、この課題の「単位のプランの touches」までの単位（`split_symbol` と `units_files.py` の変更を使う）がマージされた後に始める。#4295 のほかの単位の順は、依存の無い限り縛らない。

## 修正対象

詳細設計書の「地図」から引き写す。関数ごとの仕様は詳細設計書の各セクションにある。

| ファイル | 変えるタスク |
| --- | --- |
| `plugins/ndf/tests/core/plan/test_queue.py` | Task 1・2 |
| `plugins/ndf/tests/core/plan/test_units_decide.py` | Task 1・3 |
| `plugins/ndf/tests/domains/materials/test_materials_cli.py` | Task 1・2 |
| `plugins/ndf/src/ndf/core/plan/queue_decide.py` | Task 2 |
| `plugins/ndf/src/ndf/domains/materials/collect.py` | Task 2 |
| `plugins/ndf/skills/design/references/design-template.md` | Task 2 |
| `plugins/ndf/src/ndf/core/plan/units_decide.py` | Task 3 |
| `plugins/ndf/src/ndf/core/plan/units_files.py` | Task 3・4 |
| `plugins/ndf/contracts/workflow/review-units.schema.json` | Task 3 |
| `plugins/ndf/skills/implementation-plan/SKILL.md` | Task 3 |
| `plugins/ndf/tests/core/plan/test_units_files.py` | Task 3 |
| `plugins/ndf/src/ndf/core/plan/review_units_decide.py` | Task 4 |
| `plugins/ndf/src/ndf/progress/units_invoke.py` | Task 4・5 |
| `plugins/ndf/src/ndf/progress/units_read.py` | Task 4 |
| `plugins/ndf/src/ndf/core/route/__init__.py` | Task 4 |
| `plugins/ndf/contracts/templates/impl.json` | Task 4 |
| `plugins/ndf/contracts/templates/params.json` | Task 4 |
| `plugins/ndf/tests/progress/test_units_invoke.py` | Task 4 |
| `plugins/ndf/tests/route/test_templates.py` | Task 4 |
| `plugins/ndf/src/ndf/progress/units_conflict.py` | Task 5 |
| `plugins/ndf/contracts/templates/unit-base-sync.json` | Task 5 |
| `plugins/ndf/tests/progress/test_units_conflict.py` | Task 5 |
| `plugins/ndf/tests/progress/test_units_run.py` | Task 5 |

## タスク分解

テストは `uv run --frozen --project . --all-extras pytest <対象> -q` で、対象のファイルに絞って流す。

### Task 1: 今の重なりの判定と材料の収集を退行テストで縛る
- **対象ファイル:** `tests/core/plan/test_queue.py`・`tests/core/plan/test_units_decide.py`・`tests/domains/materials/test_materials_cli.py`（`plugins/ndf/` からの相対）
- **変更内容:** `test_a_plan_without_touches_overlaps_every_plan` と `test_a_test_directory_does_not_serialize_plans_touching_other_files` が通ることを確かめる。同じファイルを触る前後の無い 2 単位が U4 になること、材料の収集が設計の結果から得るファイルの一覧を、足りない場合だけ今のコードの出力で足して縛る
- **満たす受け入れ条件:** 2037:5、2037:6
- **進め方:** 退行テストなので、今のコードで通るテストを先に置く

### Task 2: 同じファイルでも名前が交わらなければ重ならないと判定する
- **対象ファイル:** `src/ndf/core/plan/queue_decide.py`・`src/ndf/domains/materials/collect.py`・`skills/design/references/design-template.md`・`tests/core/plan/test_queue.py`・`tests/domains/materials/test_materials_cli.py`（`plugins/ndf/` からの相対）
- **変更内容:** 詳細設計書の「触る範囲の判定」の `split_symbol`・`contains` と、`collect` の `::` の扱いと複数の番号の名前。テンプレートに `` `<パス>::<名前>` `` の書き方を足す
- **満たす受け入れ条件:** 2037:2、2037:3、2037:4、2037:6
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 3: 単位の重なりの規則と並列の表を同じ判定にする
- **対象ファイル:** `src/ndf/core/plan/units_decide.py`・`src/ndf/core/plan/units_files.py`・`contracts/workflow/review-units.schema.json`・`skills/implementation-plan/SKILL.md`・`tests/core/plan/test_units_decide.py`・`tests/core/plan/test_units_files.py`（`plugins/ndf/` からの相対）
- **変更内容:** 詳細設計書の `_u4`・`_parallel_rows`。実装計画の手順書に、`files` は設計の結果の名前まで写すことと、同じファイルの単位の依存は値が重なるときに要ることを書く。スキーマは説明の文だけを直す
- **満たす受け入れ条件:** 2037:2、2037:3、2037:4
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。設計書のテスト設計の「#2037 の 2・決定 11」「#2037 の 3・4・決定 11」を縛る

### Task 4: 単位の触る範囲を実装のプランの `touches` にする
- **対象ファイル:** `src/ndf/core/plan/review_units_decide.py`・`src/ndf/core/plan/units_files.py`・`src/ndf/progress/units_invoke.py`・`src/ndf/progress/units_read.py`・`src/ndf/core/route/__init__.py`・`contracts/templates/impl.json`・`contracts/templates/params.json`・`tests/progress/test_units_invoke.py`・`tests/route/test_templates.py`（`plugins/ndf/` からの相対）
- **変更内容:** 詳細設計書の「単位のプランの触る範囲」。`units_invoke.py` は 990 行で、Task 4・5 の追加を足すと上限の 1,000 行を超える。そのため、最初に実装計画を読む関数を `units_read.py` へ移すだけのコミットを作る（移す関数は詳細設計書の「地図」）。手で組むコマンドは、書く前に打って確かめる
- **満たす受け入れ条件:** 2037:1、2037:5
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。設計書のテスト設計の「#2037 の 1・決定 10」「#2037 の 5」を縛る

### Task 5: 単位の衝突を AI が解く手順へ進める
- **対象ファイル:** `src/ndf/progress/units_conflict.py`・`src/ndf/progress/units_invoke.py`・`contracts/templates/unit-base-sync.json`・`tests/progress/test_units_conflict.py`・`tests/progress/test_units_run.py`（`plugins/ndf/` からの相対）
- **変更内容:** 詳細設計書の「単位の衝突を解く手順」。衝突を解く処理とマージの記録は `units_conflict.py` に置き、`units_invoke.py` には呼び出しと分岐を足す（行数の余裕は Task 4 の移動で作る）。解く手順が途中で止まった後の打ち直し（マージの記録と `interrupted`）を含む
- **満たす受け入れ条件:** 2037:2
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。設計書のテスト設計の「#2037 の E4・決定 11」の各行を縛る

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 関数の単位の重なり | Task 1・2・3 | 2037:2・2037:3・2037:4・2037:5・2037:6 | 370 | 1 | 無し | 1 |  |
| 単位のプランの touches | Task 4 | 2037:1・2037:5 | 360 | 2 | 関数の単位の重なり（units_files.py を両方が変え、単位の触る範囲は新しい判定を前提にする） | 4 |  |
| 単位の衝突を解く手順 | Task 5 | 2037:2 | 200 | 3 | 単位のプランの touches（units_invoke.py を両方が変え、単位の指示のファイルを同じ書き方で渡す） | 5 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 関数の単位の重なり | 関数の単位の重なり: 行の触る場所（#4295）、観測の締め切り（#4295） | 無し |
| 2 | 単位のプランの touches | 単位のプランの touches: 行の触る場所（#4295）、観測の締め切り（#4295） | 関数の単位の重なり → 単位のプランの touches: units_files.py を両方が変え、単位の触る範囲は新しい判定を前提にする |
| 3 | 単位の衝突を解く手順 | 単位の衝突を解く手順: 行の触る場所（#4295）、設計の読み手（#4295）、観測の締め切り（#4295）、設計の記録（#4295）、差分の記録（#4295）、最後の観測（#4295）、重なりの判定（#4295）、知らせ（#4295）、入口の待ちと手順書（#4295） | 単位のプランの touches → 単位の衝突を解く手順: units_invoke.py を両方が変え、単位の指示のファイルを同じ書き方で渡す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | `progress/units_invoke.py` の実装計画を読む関数を `progress/units_read.py` へ移す（Task 4 の最初） | `units_invoke.py` は 990 行で、Task 4・5 の追加を足すと上限の 1,000 行を超える。`core/route/__init__.py`（982 行）は足すのが数行なので分けない。`test_units_invoke.py`（779 行）と `test_templates.py`（47 件）がある。`units_decide.py` は 476 行、`queue_decide.py` は 162 行 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `core/plan/queue_decide.py` の `contains` と `progress/lane/rules.py` の `touch_hit` | 触る範囲の重なりの判定が 2 か所にある。レーンはファイル単位、単位は関数単位という違い（決定 4）を保ったまま、値の分け方と正規化をそろえられるかを見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 単位のファイルに名前を写し忘れると、同じファイルの単位は直列のまま | Task 3 で実装計画の手順書に写し方を書く。直列になるだけで、誤った並列にはならない |
| 前の版が書いた `units.json` は `touches` を持たない | 空として読み、プランは `touches` を持たない。Task 4 のテストで縛る |

## 切り戻し手順
- どちらの単位も Pull Request の revert で戻せる。データの移行は無い。`::` を書いた単位のファイルが残っていれば、戻した版の U4 は文字列の一致で比べる（名前の違う値は重なりとしない）
- この版が書いた `units.json` は単位に `touches` を持つ。戻した版はこのキーを読めず `TypeError` で止まるので、実行中のスプリントがある間に戻すときは、工程「実装」の保存先の `units.json` を消して打ち直す（並びは単位のファイルから作り直される）

## 完了の定義
- [ ] 受け入れ条件 1〜6 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] `standard` の検証の段階を通る（`ndf loop design-tests --issue 2037` を含む）
- [ ] `ndf check` と CI の検査が通る
