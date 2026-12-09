# 工程「リファクタリング」「コードレビュー」: スプリントの開いている PR だけを対象にし、無ければ走らずに止まるの実装計画（#4716）

受け入れ条件のハッシュ値: #4716=128b5507c5a2

## 関連リンク

- 要求仕様: [issue-4716-requirements.md](./issue-4716-requirements.md)
- 設計書: [issue-4716-design.md](./issue-4716-design.md)、詳細設計書: [issue-4716-design-detail.md](./issue-4716-design-detail.md)
- モード: `standard`（スプリントの課題が 3 つ（#4634・#4716・#5335）あり、実装計画を省く条件「課題 1」に当たらない）

## 修正対象

詳細設計書の「モジュールマップ」から引き写し、準備のリファクタリングと行数の上限のために足すファイルを後ろに加えた。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/core/converge/sprint_pr.py`（新設） | `pick` と `Unpicked`。head のブランチとマージ先から、同じリポジトリの開いている PR を 1 本選び、選べなければ理由を返す（決定 1） |
| `plugins/ndf/src/ndf/core/converge/__init__.py` | 部品の一覧の説明に `sprint_pr` を足す |
| `plugins/ndf/src/ndf/domains/crossrefactor/cli.py` | `_picked_pr` を新設し、`_run`・`_drive_parsers` で `--pr-base` を受けたら PR を選んでから実行する（決定 1・3） |
| `plugins/ndf/src/ndf/domains/crossreview/cli_args.py` | `_run_parser` の `--pr` と `--pr-base` を、どちらか 1 つを必ず渡す組にする |
| `plugins/ndf/src/ndf/domains/crossreview/cli.py` | `_picked_pr` を新設し、`cmd_run` で `--pr-base` を受けたら PR を選んでから収束ループを回す（決定 1・3） |
| `plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py` | `run_gate` が CI を待つ前に、PR の番号と HEAD を標準エラーへ 1 行出す（決定 4） |
| `plugins/ndf/src/ndf/core/route/launch_scripts.py` | 既定のレビューの起動を台本で包まずに組み、リファクタリングの台本から `gh` を外す。前のバージョンの起動の目印（`LegacyLaunch`・`legacy_review`・`legacy_refactor`）を置く（決定 2・5） |
| `plugins/ndf/src/ndf/core/route/__init__.py` | `review_pr_base` を新設し、`_review_value` で差し込み `base` を `--pr-base` として渡す（決定 2） |
| `plugins/ndf/src/ndf/progress/refactor_values.py` | `_default_launch` がマージ先を `--pr-base` として渡す |
| `plugins/ndf/src/ndf/progress/invoke.py` | `_relaunched`・`launch_configured` を新設し、`_prepared`・`_fill_review` で前のバージョンの既定の起動を今の形へ組み直す（決定 5） |
| `plugins/ndf/src/ndf/progress/recover.py` | `is_default_review`・`launched_by_default` が今の形と前のバージョンの形の両方を見分け、設定で差し替えた起動を除く（決定 5） |
| テスト（詳細設計書の表の 9 本） | `test_sprint_pr.py`（新設）・`test_refactor_gate.py`・`test_templates.py`・`test_invoke.py`・`test_invoke_refactor.py`・`test_recover.py`・`test_gate_and_probe.py`・`test_refactor_cli.py`・`test_crossreview_run.py` |
| `plugins/ndf/src/ndf/core/route/fill.py`（新設） | 準備のリファクタリングで、`route/__init__.py` の差し込みを埋める関数を移す先 |
| `plugins/ndf/src/ndf/progress/plan_failures.py`（新設） | 準備のリファクタリングで、`invoke.py` のプランを組むときの例外の分け方を移す先 |
| `plugins/ndf/tests/progress/test_invoke_relaunch.py`（新設） | 打ち直しの組み直しのテストを置く先。`test_invoke.py` は今 976 行で、足すと行数の上限を超える |
| `plugins/ndf/tests/route/test_cli.py`・`plugins/ndf/tests/progress/test_invoke_template_values.py` | `review_launch` を直接呼ぶ既存のテスト。Task 5 で第 4 引数（`pr_base`）を必須にするため、呼び方を直す |
| `plugins/ndf/tests/domains/crossreview/test_crossreview_pick_pr.py`（新設） | `ndf cross-review run` の PR の選択のテストを置く先。`test_crossreview_run.py` は今 968 行で、足すと行数の上限を超える |

## タスク分解

分け方と順番の理由: 依存の向きの既定（共有の部品を作る → 使う側を切り替える → 旧いものを消す）に合わせる。

- PR を選ぶ部品（Task 2）を先に作る。次に、それを使う 2 つのコマンド（Task 3・4）が `--pr-base` を受けられるようにする。その後で、既定の起動を `--pr-base` へ切り替える（Task 5）。起動を先に切り替えると、まだ `--pr-base` を受けないコマンドを打って工程が止まるためである
- 前のバージョンの起動を組み直す処理（Task 6）は、Task 5 の後に置く。今の起動の形（Task 5）が決まらないと、組み直し先が無いためである
- 最終ゲートの出力（Task 7）は、ほかのどのタスクにも依存しないので独立させる
- 準備のタスク（Task 1）を最初に置き、責務のまとまりを別のファイルへ移す。`route/__init__.py`（1,000 行）と `invoke.py`（940 行）は、Task 5・6 が関数を足すと行数の上限（`ndf check` の規則 `lines`、1,000 行）を超えるためである

### Task 1: `route/__init__.py` と `invoke.py` の責務のまとまりを別のファイルへ移す（準備のリファクタリング）

- **対象ファイル:** `plugins/ndf/src/ndf/core/route/__init__.py`、`plugins/ndf/src/ndf/core/route/fill.py`（新設）、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/plan_failures.py`（新設）
- **変更内容:** `route/__init__.py` の差し込みを埋める関数を `fill.py` へ移す（約 65 行）。移すのは `used_names`・`_fill_text`・`_expand_list_item`・`_fill_item`・`_fill` と、それらが読む `Value`・`RouteError`・`_PARAM` である。`invoke.py` のプランを組むときの例外の分け方（`_github_kind`・`PLAN_FAILURES`・例外の型の表・`plan_failure`、約 63 行）を `plan_failures.py` へ移す。外から `route.RouteError`・`invoke.plan_failure` などで読む箇所が変わらないよう、元のモジュールから同じ名前で読めるようにする。移した先は元のモジュールを import しない（`ndf check` の規則 `cycle`）。設計が名指しした関数（`_review_value`・`_prepared`・`_fill_review` など）は動かさない。足す理由: 設計書の触るファイルに無いが、Task 5・6 の後も 2 つのファイルを 1,000 行以下に保つため
- **満たす受け入れ条件:** 無し（振る舞いを変えない）
- **進め方:** テストの差分を 0 件のまま移し、`route` と `progress` の下のテストと `ndf check` の規則 `lines`・`cycle` が通ることを確かめる

### Task 2: ブランチとマージ先から開いている PR を 1 本選ぶ部品を作る

- **対象ファイル:** `plugins/ndf/src/ndf/core/converge/sprint_pr.py`（新設）、`plugins/ndf/src/ndf/core/converge/__init__.py`、`plugins/ndf/tests/core/converge/test_sprint_pr.py`（新設）
- **変更内容:** 詳細設計書の「PR を選ぶ部品」のとおり `pick` と `Unpicked` を作る。既存の `GitHub.open_pulls_of_head` を `forks=False` で呼ぶ
- **満たす受け入れ条件:** 無し（部品の単体テストで確かめ、条件は Task 3・4 がコマンドの振る舞いで確かめる）
- **進め方:** マージ済みだけ・マージ先違いだけ・フォークだけ・照会の失敗の各場面で `pick` が選ばないテストを先に書く → 実装 → 整理

### Task 3: `ndf refactor run` が `--pr-base` を受けて PR を選ぶ

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossrefactor/cli.py`、`plugins/ndf/tests/domains/crossrefactor/test_refactor_cli.py`
- **変更内容:** 詳細設計書の「リファクタリングのコマンドの PR の選択」のとおり、`_picked_pr` を新設し、`_run`・`_drive_parsers` を変える。PR を選べなければ提案の担当を起動せずに `precondition` の結果 JSON を返す
- **満たす受け入れ条件:** 1・3・4・5
- **進め方:** 条件 1（マージ済みの PR だけで `precondition` になる）のテストを先に書く → 実装 → 条件 3・4・5 と照会の失敗を足す → 整理

### Task 4: `ndf cross-review run` が `--pr-base` を受けて PR を選ぶ

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/cli_args.py`、`plugins/ndf/src/ndf/domains/crossreview/cli.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_pick_pr.py`（新設）
- **変更内容:** 詳細設計書の「レビューのコマンドの PR の選択」のとおり、`_run_parser` で `--pr` と `--pr-base` のどちらか 1 つを必ず受ける。`_picked_pr` を新設し、`cmd_run` を変える。PR を選べなければ相手役を起動せずに `precondition` の結果 JSON と終了コード 3 を返す。テストは新しいファイルに置く。設計書が挙げる `test_crossreview_run.py` は今 968 行で、足すと上限を超えるためである
- **満たす受け入れ条件:** 2・3・4・5
- **進め方:** 条件 2（マージ済みの PR だけで終了コード 3 になる）のテストを先に書く → 実装 → 条件 3・4・5、設計 PR が無いときの案内、照会の失敗を足す → 整理

### Task 5: 既定の起動を `--pr-base` で打つように切り替える

- **対象ファイル:** `plugins/ndf/src/ndf/core/route/launch_scripts.py`、`plugins/ndf/src/ndf/core/route/__init__.py`、`plugins/ndf/src/ndf/progress/refactor_values.py`、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/recover.py`、`plugins/ndf/tests/route/test_refactor_gate.py`、`plugins/ndf/tests/route/test_templates.py`、`plugins/ndf/tests/route/test_cli.py`、`plugins/ndf/tests/progress/test_invoke.py`、`plugins/ndf/tests/progress/test_invoke_template_values.py`、`plugins/ndf/tests/progress/test_invoke_refactor.py`、`plugins/ndf/tests/progress/test_recover.py`
- **変更内容:** 詳細設計書の「既定の起動の組み立て」のとおり、次のように変える。`review_launch` の第 4 引数（`pr_base`）を必須にするので、同じ単位で既存の呼び手と、直接呼ぶテストをすべて直す。前のバージョンの形の見分けと組み直しは Task 6 に置く
  - `review_launch`・`refactor_launch` を変える。`REFACTOR_WITH_SCOPE` を足す
  - 旧い台本の定数 `REVIEW_WITH_PR`・`REFACTOR_WITH_PR` は消さずに、本文を変えないまま `LEGACY_REVIEW_WITH_PR`・`LEGACY_REFACTOR_WITH_PR` へ改名して残す。Task 6 が前のバージョンの起動を見分ける目印に使う（詳細設計書の「内部のデータと定数」）。改名はこの Task だけで行う
  - `route` に `review_pr_base` を足して `_review_value` から渡す。`refactor_values._default_launch` がマージ先を渡す
  - 既存の呼び手を直す。`invoke._fill_review` は `review_pr_base(values)` を `pr_base` に渡す。`recover.is_default_review` は、今の既定の形の目印に `_PR_BASE` を足して `review_launch` を呼ぶ
  - `review_launch` を直接呼ぶテスト（`test_cli.py`・`test_invoke_template_values.py`・`test_recover.py`・`test_invoke.py`・`test_templates.py`）と、`refactor_launch` を直接呼ぶテスト（`test_invoke_refactor.py`・`test_templates.py`）の呼び方を直す。`test_invoke.py` は既定のレビューの起動の並びの期待値を書き換えるだけにし、行を増やさない
  - `test_templates.py` の、台本を実際に打つ 2 つのテスト（`gh` が番号を返す場面と、PR が無い場面）を、正常と差分が空の 2 つに置き換える（詳細設計書の「既定の起動の組み立て」の単体テストの観点）。#4634 の Task 2 が正常系のテストに組み込んだ条件（同じ名前のタグとリモート追跡ブランチがあっても、差分の起点がリモート追跡ブランチになる）は、置き換えた正常のテストに引き継ぐ
- **満たす受け入れ条件:** 1・2・6
- **進め方:** 条件 6 のテストを先に書く → 起動の組み立てを変えて通す → 既存の起動の並びのテストを今の形へ直す → 整理。条件 6 は、PR を作るステップの `--base` とレビューの `--pr-base` が、設定 `sprint.doc_prs` の 2 つの値のどちらでも同じになることである

### Task 6: 前のバージョンで保存した既定の起動を、打ち直しのときに今の形へ組み直す

- **対象ファイル:** `plugins/ndf/src/ndf/core/route/launch_scripts.py`、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/recover.py`、`plugins/ndf/tests/progress/test_invoke_relaunch.py`（新設）、`plugins/ndf/tests/progress/test_recover.py`、`plugins/ndf/tests/progress/test_invoke_refactor.py`
- **変更内容:** 詳細設計書の「前のバージョンの起動の組み直し」のとおり、次の 3 つを変える。打ち直しの組み直しのテストは、`test_invoke.py` が上限に近いため新しいファイルに置く
  - `launch_scripts` に `LegacyLaunch`・`legacy_review`・`legacy_refactor` を足す。目印には、Task 5 が改名して残した `LEGACY_REVIEW_WITH_PR`・`LEGACY_REFACTOR_WITH_PR` を使う
  - `invoke` に `_relaunched`・`launch_configured` を足し、`_prepared` を変える。`_fill_review` は、組み直しで `by_default=True` を通す呼び方に合わせる（`pr_base` を渡す直しは Task 5 で済んでいる）
  - `recover` の `is_default_review` に前のバージョンの形（`legacy_review`）の見分けを足し、`launched_by_default` を変える
- **満たす受け入れ条件:** 1・2
- **進め方:** 設計書のテスト設計の「1・2（版上げの前に保存した起動）」のテストを先に書く。保存した起動をそのまま使って落ちることを確かめる → 組み直しを実装して通す → 区分の引き継ぎと、設定に書いた同じ形の起動を組み直さないテストを足す → 整理

### Task 7: 最終ゲートが CI を待つ前に PR と HEAD を標準エラーへ出す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py`、`plugins/ndf/tests/domains/crossrefactor/test_gate_and_probe.py`
- **変更内容:** 詳細設計書の「最終ゲートの出力」のとおり、`run_gate` が周ごとに CI を待つ前に 1 行出す
- **満たす受け入れ条件:** 7
- **進め方:** 待ちの途中で打ち切っても行が残ることを確かめるテストを先に書く → 実装 → 整理

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| route と invoke の準備 | Task 1 | 無し | 280 | 1 | 無し | 2 |  |
| PR を選ぶ部品とリファクタリングのコマンド | Task 2・3 | 4716:1・4716:3・4716:4・4716:5 | 400 | 1 | 無し | 3 |  |
| レビューのコマンドの PR の選択 | Task 4 | 4716:2・4716:3・4716:4・4716:5 | 300 | 2 | PR を選ぶ部品とリファクタリングのコマンド（ndf cross-review run が PR を選ぶ部品（sprint_pr.pick）を使う） | 7 |  |
| 既定の起動の切り替え | Task 5 | 4716:1・4716:2・4716:6 | 380 | 3 | route と invoke の準備（route/__init__.py を 1,000 行の上限より下げてから関数を足す）、PR を選ぶ部品とリファクタリングのコマンド（既定の起動が渡す --pr-base を ndf refactor run が受ける）、レビューのコマンドの PR の選択（既定の起動が渡す --pr-base を ndf cross-review run が受ける）、起点の規則（#4634。test_invoke_refactor.py を両方が足し、リファクタリングの起動の --base が #4634 の起点（origin/<ベースブランチ>）を前提にする） | 9 |  |
| 前のバージョンの起動の組み直し | Task 6 | 4716:1・4716:2 | 420 | 4 | route と invoke の準備（invoke.py を 1,000 行の上限より下げてから関数を足す）、既定の起動の切り替え（組み直し先の今の既定の起動の形と、launch_scripts.py・test_invoke_refactor.py を両方が触る） | 10 |  |
| 最終ゲートの出力 | Task 7 | 4716:7 | 50 | 1 | 無し | 4 |  |

分け方の理由: 課題 1 つの見込みは約 1,900 行で、上限の 1,000 行を超える。そのため、タスクの依存の向きで 6 つの単位に分ける。

- 準備（Task 1）は振る舞いを変えないので、単独の単位にする
- PR を選ぶ部品（Task 2）は、使う側が無いと単独では使われない。そこで、最初に使う `ndf refactor run`（Task 3）と同じ単位に束ねる。`ndf cross-review run`（Task 4）は、部品の後に並列に流せるよう別の単位にする
- 既定の起動の切り替え（Task 5）と前のバージョンの起動の組み直し（Task 6）は、合わせると 800 行を超える。Task 6 は Task 5 の今の形を前提にするので、依存の向きで 2 つに分ける
- 最終ゲートの出力（Task 7）はどこにも依存しないので独立させる
- 既定の起動の切り替えは、同じスプリントの #4634 の起点の規則の単位の後に置く。`test_invoke_refactor.py` を両方が触るためである。組み直したリファクタリングの起動の `--base` は、#4634 の起点（`origin/<ベースブランチ>`）を前提にする

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | route と invoke の準備、PR を選ぶ部品とリファクタリングのコマンド、最終ゲートの出力 | route と invoke の準備: drive の準備（#4634）、起点の規則（#4634）、再開の判定（#4634）、PR を選ぶ部品とリファクタリングのコマンド、レビューのコマンドの PR の選択、最終ゲートの出力、最終ゲートの記録（#5335）<br>PR を選ぶ部品とリファクタリングのコマンド: drive の準備（#4634）、起点の規則（#4634）、再開の判定（#4634）、route と invoke の準備、最終ゲートの出力、最終ゲートの記録（#5335）<br>最終ゲートの出力: drive の準備（#4634）、起点の規則（#4634）、再開の判定（#4634）、route と invoke の準備、PR を選ぶ部品とリファクタリングのコマンド、レビューのコマンドの PR の選択、既定の起動の切り替え、前のバージョンの起動の組み直し、最終ゲートの記録（#5335） | 無し |
| 2 | レビューのコマンドの PR の選択 | レビューのコマンドの PR の選択: drive の準備（#4634）、起点の規則（#4634）、再開の判定（#4634）、route と invoke の準備、最終ゲートの出力、最終ゲートの記録（#5335） | PR を選ぶ部品とリファクタリングのコマンド → レビューのコマンドの PR の選択: ndf cross-review run が PR を選ぶ部品（sprint_pr.pick）を使う |
| 3 | 既定の起動の切り替え | 既定の起動の切り替え: drive の準備（#4634）、再開の判定（#4634）、最終ゲートの出力、最終ゲートの記録（#5335） | route と invoke の準備 → 既定の起動の切り替え: route/__init__.py を 1,000 行の上限より下げてから関数を足す<br>PR を選ぶ部品とリファクタリングのコマンド → 既定の起動の切り替え: 既定の起動が渡す --pr-base を ndf refactor run が受ける<br>レビューのコマンドの PR の選択 → 既定の起動の切り替え: 既定の起動が渡す --pr-base を ndf cross-review run が受ける<br>起点の規則（#4634） → 既定の起動の切り替え: test_invoke_refactor.py を両方が足し、リファクタリングの起動の --base が #4634 の起点（origin/<ベースブランチ>）を前提にする |
| 4 | 前のバージョンの起動の組み直し | 前のバージョンの起動の組み直し: drive の準備（#4634）、再開の判定（#4634）、最終ゲートの出力、最終ゲートの記録（#5335） | route と invoke の準備 → 前のバージョンの起動の組み直し: invoke.py を 1,000 行の上限より下げてから関数を足す<br>既定の起動の切り替え → 前のバージョンの起動の組み直し: 組み直し先の今の既定の起動の形と、launch_scripts.py・test_invoke_refactor.py を両方が触る |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | `route/__init__.py` の差し込みを埋める関数を `fill.py` へ、`invoke.py` の例外の分け方を `plan_failures.py` へ移す（Task 1） | 測った値: `route/__init__.py` 1,000 行・`invoke.py` 940 行・`crossreview/cli.py` 949 行・`recover.py` 677 行・`launch_scripts.py` 127 行・`refactor_values.py` 113 行・`crossrefactor/cli.py` 301 行・`final_gate.py` 188 行。`route/__init__.py` と `invoke.py` は、この課題の差分を足すと行数の上限（1,000 行）を超える。同じファイルを触るタスクの割合は 7 つのうち 4 つ（`launch_scripts.py` を Task 5・6、`route/__init__.py` を Task 1・5、`invoke.py` を Task 1・5・6、`recover.py` と `test_recover.py` を Task 5・6、`test_invoke_refactor.py` を Task 5・6）。既存のテストは `test_invoke.py` 67 件・`test_recover.py` 50 件・`test_templates.py` 52 件・`test_crossreview_run.py` 42 件・`test_refactor_gate.py` 8 件・`test_refactor_cli.py` 8 件・`test_gate_and_probe.py` 16 件・`test_invoke_refactor.py` 12 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | 2 つのコマンドの `_picked_pr`（`crossrefactor/cli.py` と `crossreview/cli.py`）、`final_gate.py`（この課題の `run_gate` と #5335 の `GateStopped`）、`test_invoke_refactor.py`（この課題と #4634 が足すテスト） | 2 つの単位が同じ形の処理を別のファイルに置く。同じスプリントの別の課題の単位が同じファイルを変える。単位をまたいだ重複を見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `crossreview/cli.py` は 949 行で、`_picked_pr` と `cmd_run` の直しが 50 行を超えると上限に届く | 選ぶ判断は `sprint_pr.pick` に置き、`_picked_pr` は結果を `precondition` の結果 JSON へ直すだけにする。超えたら Task 4 の中で `cmd_run` の周りの責務のまとまりを別のファイルへ移し、理由を単位の PR に書く |
| `test_invoke.py` は 976 行で、Task 5 の期待値の書き換えで行が増えると上限に届く | 新しいテストは `test_invoke_relaunch.py` に置き、`test_invoke.py` は書き換えだけにする |
| 既定の起動の並びが変わると、並びの形で既定の起動を見分ける `recover.py` が、Task 5 の後で Task 6 の前の間だけ、前のバージョンの形を設定の起動と取り違える | 今の形の見分けは Task 5 で直すので、Task 5 の後に組んだ起動は取り違えない。前のバージョンの形の見分けは Task 6 で足し、Task 6 は Task 5 の直後に流す（単位の依存）。どちらの単位もスプリントブランチへマージされ、スプリントの PR で一緒にリリースされるので、利用者が間の状態を使うことは無い |

## 完了の定義

- [ ] 受け入れ条件（1〜7）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 触ったテストのファイルが通り、`ndf check` の規則 `lines`・`cycle` を含めて通る（`quality-gates` の確かめの段階）
