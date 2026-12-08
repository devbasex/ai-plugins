# 設計 PR: スプリントブランチと別のブランチから出し、承認のマージでスプリントブランチが消えないようにする実装計画（#4912）

受け入れ条件のハッシュ値: #4912=f4bbaed74233

## 関連リンク

- 要求仕様: [issue-4912-requirements.md](./issue-4912-requirements.md) 。課題は https://github.com/devbasex/ai-plugins/issues/4912 である。受け入れ条件は `4912:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-4912-design.md](./issue-4912-design.md)
- 詳細設計書: [issue-4912-design-detail.md](./issue-4912-design-detail.md)
- モード: `standard`（スプリントの課題が 5 件あり、工程のテンプレートと設計 PR の head のブランチを変えるため）

## 修正対象

詳細設計書の「モジュールマップ」と、構成要素ごとの関数の仕様から引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/core/branch_strategy.py` | `design_pr_branch` と定数 `DESIGN_PR_PREFIX` を新設し、設計 PR のブランチ名を `design/<スプリントブランチ名>` に決める（設計書の決定 1） |
| `plugins/ndf/src/ndf/progress/invoke.py` | `_fill_pr_branch` を新設し、モードから差し込み `pr_branch`・`push_branches` を組む（決定 3）。`_fill_from_sources`・`_fill_review`・`FILL_SOURCES` を変える |
| `plugins/ndf/src/ndf/core/route/__init__.py` | `derived_locally` が単発の経路で `pr_branch`・`push_branches` を補い、`_review_value` が `pr_branch` で PR を探す |
| `plugins/ndf/src/ndf/core/route/launch_scripts.py` | `review_launch` のシグネチャを変え、レビューするブランチを受け取る |
| `plugins/ndf/contracts/templates/params.json` | 差し込み `pr_branch`・`push_branches` を新設する |
| `plugins/ndf/contracts/templates/parts/steps.json` | 共通のステップ `push-design` を新設し、`pr`・`ci`・`conflict-check` が `{{pr_branch}}` を読む |
| `plugins/ndf/contracts/templates/design.json`・`document-review.json`・`design-pr-review.json`・`docs-ci.json`・`design-detail.json`・`implementation-plan.json`・`document-rebuild.json` | 7 つの `push`（`design` は `push-reviewed` も）を `push-design` に替える。`design` の `head-check` が `{{pr_branch}}` を読む（決定 2） |
| `plugins/ndf/contracts/templates/close.json`・`fix.json`・`impl.json`・`plan-to-spec.json`・`check.json`・`merge.json`・`design-merge.json` | `params` に `pr_branch` を足すだけ |
| `plugins/ndf/src/ndf/progress/units_sync.py` | `_check_merged` が、分けた設計 PR をスプリントの PR のマージ先と照合する（決定 5） |
| `plugins/ndf/src/ndf/progress/folding.py` | `reading_run` が承認の前の確認に `--pr <design_pr>` を渡す（決定 6） |
| `plugins/ndf/src/ndf/domains/docrebuild/gate.py` | `_push_refs` を新設し、`_push_head` が同じコミットを設計 PR のブランチとスプリントブランチへ送る（決定 7） |
| `plugins/ndf/tests/progress/test_design_pr_branch.py`（新設）・`plugins/ndf/tests/progress/test_sprint_templates.py` | 設計書のテスト設計の各行のテスト |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

分け方と順番の理由: 種類は不具合なので、再現テストを最初に置き、規則を作る側、規則を使う側の順に並べる。

| 順 | タスク | 理由 |
| --- | --- | --- |
| 1 | Task 1 | `standard` の工程から組んだ設計のプランの PR の head が、スプリントブランチのままであることを再現する |
| 2 | Task 2 | ブランチ名の規則と、プランへの差し込み・テンプレートを変える。設計 PR を別のブランチから出し、2 つの git ref へ送る（受け入れ条件 1・2 はここで満たす） |
| 3 | Task 3〜5 | 反映の確かめ・承認の前の確認が読む PR・確認の push は、どれもブランチ名の規則（`design_pr_branch`）を使う側である。3 つは互いに依存せず、1 つの読み手に閉じるように分ける |

### Task 1: 設計 PR の head がスプリントブランチのままである不具合の再現テスト

- **対象ファイル:** `plugins/ndf/tests/progress/test_design_pr_branch.py`
- **変更内容:** `standard` の工程から組んだ設計のプランで、`pr` のステップの `--head` が `design/<スプリントブランチ名>` になり、スプリントブランチ名と違うことを縛るテストを書く（設計書のテスト設計の 1）
- **満たす受け入れ条件:** 4912:1
- **進め方:** 失敗するテストを書き、直す前のコードで落ちることを確かめてコミットする

### Task 2: 設計 PR のブランチ名の規則を置き、設計のプランが別のブランチから PR を出して 2 つの git ref へ送る

- **対象ファイル:** `plugins/ndf/src/ndf/core/branch_strategy.py`・`plugins/ndf/src/ndf/progress/invoke.py`・`plugins/ndf/src/ndf/core/route/__init__.py`・`plugins/ndf/src/ndf/core/route/launch_scripts.py`・`plugins/ndf/contracts/templates/params.json`・`plugins/ndf/contracts/templates/parts/steps.json`・`design.json`・`document-review.json`・`design-pr-review.json`・`docs-ci.json`・`design-detail.json`・`implementation-plan.json`・`document-rebuild.json`・`close.json`・`fix.json`・`impl.json`・`plan-to-spec.json`・`check.json`・`merge.json`・`design-merge.json`（テンプレートはどれも `plugins/ndf/contracts/templates/` の下）・`plugins/ndf/src/ndf/core/converge/workspace.py`（新設）・`plugins/ndf/src/ndf/domains/crossrefactor/workspace.py`・`plugins/ndf/src/ndf/domains/crossreview/cli.py`・`plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py`・`plugins/ndf/src/ndf/domains/crossreview/drive.py`・`plugins/ndf/src/ndf/domains/crossreview/store.py`・`plugins/ndf/src/ndf/domains/crossreview/push.py`・`plugins/ndf/src/ndf/domains/crossreview/fixer.py`・`plugins/ndf/tests/progress/test_design_pr_branch.py`・`plugins/ndf/tests/progress/test_sprint_templates.py`
- **変更内容:** 詳細設計の「設計 PR のブランチ名の規則」「設計のプランの push と PR を読むステップ」「レビューの起動が読むブランチ」のとおりにする。`push-design` は並びのブランチすべてへ同じ HEAD を `--atomic` で 1 回に送り、2 つが同じブランチなら 1 要素の並びにする。設計 PR をレビューするときは、cross-review の起動を設計 PR の head から作った専用の作業場所で行い、修正担当の直しの SHA だけを設計 PR へ送る。専用の作業場所は同じ PR の起動のあいだ使い回す。利用者の作業場所のコミットは送らず、終えるときに設計 PR の head へ fast-forward かマージでそろえ、そろえられなければ止める（詳細設計の「レビューの起動が読むブランチ」）。範囲の外のモードでは `pr_branch` がスプリントブランチ名のままである（決定 3）。`standard`・`legacy-refactor` でも、`design/` を付けるのは設計 PR を扱う 7 つのテンプレート（`DESIGN_PR_TEMPLATES`。一覧は詳細設計の [内部のデータと定数](./issue-4912-design-detail.md#内部のデータと定数) と [設計のプランの push と PR を読むステップ](./issue-4912-design-detail.md#設計のプランの-push-と-pr-を読むステップ) を正とする）だけで、`impl`・`fix` などの `pr_branch` はスプリントブランチ名（単位のブランチ名）のままである
- **満たす受け入れ条件:** 4912:1・4912:2・4912:4・4912:5
- **進め方:** 失敗するテスト（設計書のテスト設計の 1・2・4・5、範囲の外のモード、`standard` の `impl` で `pr_branch` が `branch` のままであること、レビューの起動が `pr_branch` で PR を探すこと）→ 通す最小の実装（Task 1 のテストも通る）→ 整理。受け入れ条件 5 は既存のテスト `test_a_push_after_the_approval_sends_the_gate_back_to_waiting` を変えずに通すことで確かめる

### Task 3: 反映の確かめが、分けた設計 PR をスプリントの PR のマージ先と照合する

- **対象ファイル:** `plugins/ndf/src/ndf/progress/units_sync.py`・`plugins/ndf/tests/progress/test_design_pr_branch.py`
- **変更内容:** 詳細設計の「反映の前の PR の確かめ」のとおり、`_check_merged` を変える（決定 5）
- **満たす受け入れ条件:** 4912:3・4912:4
- **進め方:** 失敗するテスト（設計書のテスト設計の 3 と決定 5。設計 PR のブランチが消え、スプリントブランチが承認した head を指す状態から反映が成功する。`sprint.doc_prs` が `base` と `sprint` の 2 つの設定）→ 通す最小の実装 → 整理

### Task 4: 承認の前の確認に、工程が持つ設計 PR の番号を渡す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/folding.py`・`plugins/ndf/tests/progress/test_design_pr_branch.py`
- **変更内容:** 詳細設計の「承認の前の確認が読む PR」のとおり、`reading_run` が最初の起動と `ndf progress retry` の起動の両方で `--pr <design_pr>` を足す（決定 6）
- **満たす受け入れ条件:** 無し（設計書の決定 6 を縛る）
- **進め方:** 失敗するテスト（設計書のテスト設計の決定 6。スプリントブランチを head にする別の PR が開いていても、そちらを読まない）→ 通す最小の実装 → 整理

### Task 5: 承認の前の確認が直しを送るとき、同じコミットを 2 つの git ref へ送る

- **対象ファイル:** `plugins/ndf/src/ndf/domains/docrebuild/gate.py`・`plugins/ndf/tests/progress/test_design_pr_branch.py`
- **変更内容:** 詳細設計の「承認の前の確認の push」のとおり、`_push_refs` を新設し、`_push_head` がそのブランチすべてへ送る（決定 7）
- **満たす受け入れ条件:** 4912:2・4912:4
- **進め方:** 失敗するテスト（設計書のテスト設計の決定 7 と決定 7（条件の外）。`_push_refs` の条件を 1 つずつ外した 4 通りと detached HEAD）→ 通す最小の実装 → 整理

## レビューの単位

分け方の理由: 依存の向きで 2 つに分ける。見込みの差分は合わせて約 680 行で、1,000 行を下回る。ただし、1 単位の目安の 400 行を超える。

- 1 つ目は規則とテンプレート（Task 1・2）である。再現テストを、それを通す実装と同じ単位にする
- 2 つ目は規則を使う 3 つの読み手（Task 3〜5）である。どれも `design_pr_branch` と同じ `test_design_pr_branch.py` を使うので、1 つ目の後に流す

ほかの課題の単位との順は次のとおりである。

| ほかの課題の単位 | 流れる順 | 理由 |
| --- | --- | --- |
| #4987 の 2 つの単位 | 1 つ目の後 | 同じテンプレートのファイルと `test_sprint_templates.py` を触る |
| #5392 の単位「欠けの前に直しを残す」 | 2 つ目の後 | 2 つ目が足す `_push_refs` と同じ `_push_head` を使う |

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 設計 PR を別のブランチから出す | Task 1・2 | 4912:1・4912:2・4912:4・4912:5 | 390 | 1 | 無し | 3 |  |
| 反映と承認の前の確認が設計 PR のブランチを読む | Task 3・4・5 | 4912:2・4912:3・4912:4 | 290 | 2 | 設計 PR を別のブランチから出す（3 つの読み手がブランチ名の規則（design_pr_branch）を使い、同じ test_design_pr_branch.py にテストを足す） | 6 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 設計 PR を別のブランチから出す | 設計 PR を別のブランチから出す: 指摘を担当へ渡す（#4431）、処理の記録の形と秘匿（#4431）、承認ゲートの前で止める（#4431）、確認の記録と詳細のファイル（#5392）、公開前の検査の部品（#5392） | 無し |
| 2 | 反映と承認の前の確認が設計 PR のブランチを読む | 反映と承認の前の確認が設計 PR のブランチを読む: 指摘を担当へ渡す（#4431）、処理の記録の形と秘匿（#4431）、cross-review の処理の記録（#4431）、承認ゲートの前で止める（#4431）、再レビューが返せなかった理由（#4987）、直した head を再レビューする（#4987）、確認の記録と詳細のファイル（#5392）、公開前の検査の部品（#5392） | 設計 PR を別のブランチから出す → 反映と承認の前の確認が設計 PR のブランチを読む: 3 つの読み手がブランチ名の規則（design_pr_branch）を使い、同じ test_design_pr_branch.py にテストを足す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るコードで大きいのは `core/route/__init__.py`（1000 行）・`invoke.py`（940 行）・`docrebuild/gate.py`（868 行）で、変える関数はどれも 1〜4 個。5 タスクのうち同じコードのファイルを触るタスクは無く、同じテストのファイル `test_design_pr_branch.py` を触るのは 5 タスクすべて（新設のファイル）。覆うテストは、`core.route` を読み込むテストのファイルが 24 本（722 件）、`invoke` が 60 本（1221 件）、承認の前の確認が 2 本（`test_docrebuild_gate.py` 31 件・`test_docrebuild_gate_notes.py` 5 件）ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `docrebuild/gate.py` の送る git ref と送るコミットの決め方（この課題の `_push_refs`・`_push_head` と #5392 の `_send_row`）、`progress/invoke.py` の差し込みを組む処理（この課題の `_fill_pr_branch` と #4987 が足す `design_branch`） | どちらも別の課題の単位が同じ関数かその隣へ足す。宛先の決め方と差し込みの組み方が 2 か所に分かれていないかを、単位をまたいで見る候補にする |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `core/route/__init__.py` は今 1000 行で、`derived_locally`・`_review_value` に分岐を足すと NDF のモジュールの 1,000 行の目安を超える（`domains/release/land_*.py` の冒頭の注記が同じ目安で分けた前例） | Task 2 のリファクタリングのステップで、`route/__init__.py` の中で差し込みの補いと関係の無い部分を同じパッケージの別モジュールへ移して目安に収める。移したファイルは Task 2 の「変更内容」に理由を添えて足す |
| すでに設計 PR をスプリントブランチから出して承認待ちのスプリントは、この変更の後も古い形のまま残る（要求仕様書の「未決」、設計書の決定 4） | 移行の処理は足さない（決定 4）。リリース後の確認（要求仕様書の「リリース後の確認の計画」の 1・3）は、このリリースの後に新しく作ったスプリントで行う |

## 完了の定義

- [ ] 受け入れ条件 4912:1〜5 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 単位ごとに `cross-review` が収束し、スプリントの完了判定がすべての受け入れ条件を照合して通る（詳しくは `quality-gates`）
- [ ] リリースの後に、要求仕様書の「リリース後の確認の計画」の条件 1・3 を確かめる
