# 設計 PR: スプリントブランチと別のブランチから出し、承認のマージでスプリントブランチが残るようにする詳細設計（#4912）

元の設計書は [issue-4912-design.md](./issue-4912-design.md) である。新設する関数が 6 つ（`design_pr_branch`・`_fill_pr_branch`・`detached_workspace`・`release_workspace`・`sync_clean`・`_push_refs`）と型が 1 つ（`FixedRange`）ある。`launch_scripts.review_launch` のシグネチャも変えるので、別ファイルにした。

## モジュールマップ

```text
plugins/ndf/
├── contracts/templates/
│   ├── params.json                    … 差し込み pr_branch・push_branches
│   ├── parts/steps.json               … push-design*、pr・ci・conflict-check が pr_branch を読む
│   ├── design.json                    … push-design、head-check が pr_branch を読む
│   ├── document-review.json           … push-design
│   ├── design-pr-review.json          … push-design
│   ├── docs-ci.json                   … push-design
│   ├── design-detail.json             … push-design
│   ├── implementation-plan.json       … push-design
│   ├── document-rebuild.json          … push-design
│   └── close.json・fix.json・impl.json・plan-to-spec.json・check.json・merge.json・design-merge.json … params に pr_branch
└── src/ndf/
    ├── core/
    │   ├── branch_strategy.py         … design_pr_branch*
    │   ├── converge/workspace.py*     … detached_workspace*・release_workspace*・sync_clean*
    │   └── route/
    │       ├── __init__.py            … derived_locally・_review_value
    │       └── launch_scripts.py      … review_launch（シグネチャを変える）
    ├── progress/
    │   ├── invoke.py                  … _fill_pr_branch*・_fill_review
    │   ├── folding.py                 … reading_run
    │   └── units_sync.py              … _check_merged
    ├── domains/crossreview/
    │   ├── cli.py                     … cmd_run（専用の作業場所）
    │   ├── store.py                   … sweep（作業場所の片付け）
    │   ├── push.py                    … push_fix（fixed）・FixedRange*
    │   └── fixer.py                   … send_fix
    ├── domains/crossrefactor/workspace.py … prepare・release が共通の部品を使う
    └── domains/docrebuild/gate.py     … _push_refs*・_push_head
```

依存の向きは次の一方向である。`core` は `progress` と `domains` を import しないので、循環は生まれない。

- `progress/invoke.py`・`progress/units_sync.py`・`domains/docrebuild/gate.py` → `core/branch_strategy.py`
- `progress/invoke.py` → `core/route` → `core/route/launch_scripts.py`
- `domains/crossreview/*`・`domains/crossrefactor/workspace.py` → `core/converge/workspace.py`

分け方の理由: 規則は `core/branch_strategy.py` に、規則を使うモードは `invoke` に置く。

| 置くもの | 置き場 | 理由 |
| --- | --- | --- |
| 設計 PR のブランチ名の規則（決定 1） | `core/branch_strategy.py` | プランを組む側（`invoke`）・反映の確かめ（`units_sync`）・確認の push（`gate`）の 3 か所が使う。3 か所がそろって依存できるのは `core` だけである。ブランチの決まり（PR の種類ごとのマージ先）を持つこのモジュールに置く（決定 6 の根拠の「同じ規則は 1 か所」） |
| どのモードで規則を使うか（決定 3） | `invoke` | 工程の入力のモードを読む `invoke` だけが決める |

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/core/branch_strategy.py` | 変更 | ブランチ戦略の読み取りとブランチの決まり | 無し | モジュール `branch_strategy` | `design_pr_branch`（新設）、定数 `DESIGN_PR_PREFIX`（新設） |
| `plugins/ndf/src/ndf/progress/invoke.py` | 変更 | 工程の入力からプランの差し込みを組む | `branch_strategy`・`core/route` | モジュール `invoke` | `_fill_pr_branch`（新設）、`_fill_from_sources`・`_fill_review`（変更）、`FILL_SOURCES`（変更） |
| `plugins/ndf/src/ndf/core/route/__init__.py` | 変更 | テンプレートの差し込みの補い | `launch_scripts` | モジュール `route` | `derived_locally`・`_review_value`（変更） |
| `plugins/ndf/src/ndf/core/route/launch_scripts.py` | 変更 | 既定のレビューの起動の組み立て | 無し | モジュール `launch_scripts` | `review_launch`（変更） |
| `plugins/ndf/contracts/templates/params.json` | 変更 | 差し込みの定義 | 無し | 差し込み | `pr_branch`・`push_branches`（新設） |
| `plugins/ndf/contracts/templates/parts/steps.json` | 変更 | 共通のステップの定義 | 無し | ステップ | `push-design`（新設）、`pr`・`ci`・`conflict-check`（変更） |
| `plugins/ndf/contracts/templates/design.json` | 変更 | 設計のプラン | `parts/steps.json` | テンプレート `design` | `push`・`push-reviewed`・`head-check`（変更） |
| `plugins/ndf/contracts/templates/design-pr-review.json` | 変更 | 設計 PR のレビューのプラン | `parts/steps.json` | テンプレート `design-pr-review` | `push`（変更） |
| `plugins/ndf/contracts/templates/docs-ci.json` | 変更 | 承認の前の CI のプラン | `parts/steps.json` | テンプレート `docs-ci` | `push`（変更） |
| `plugins/ndf/contracts/templates/document-review.json`・`plugins/ndf/contracts/templates/design-detail.json`・`plugins/ndf/contracts/templates/implementation-plan.json`・`plugins/ndf/contracts/templates/document-rebuild.json` | 変更 | 設計 PR へ書き足す工程のプラン | `parts/steps.json` | テンプレート | `push`（変更） |
| `plugins/ndf/contracts/templates/close.json`・`plugins/ndf/contracts/templates/fix.json`・`plugins/ndf/contracts/templates/impl.json`・`plugins/ndf/contracts/templates/plan-to-spec.json`・`plugins/ndf/contracts/templates/check.json`・`plugins/ndf/contracts/templates/merge.json`・`plugins/ndf/contracts/templates/design-merge.json` | 変更 | `pr`・`ci`・`conflict-check` を使うプラン | `parts/steps.json` | テンプレート | `params` に `pr_branch` を足すだけ |
| `plugins/ndf/src/ndf/progress/units_sync.py` | 変更 | 承認した文書のスプリントブランチへの反映 | `branch_strategy` | モジュール `units_sync` | `_check_merged`（変更） |
| `plugins/ndf/src/ndf/progress/folding.py` | 変更 | 工程の記録から次の手を組む | `invoke` | モジュール `folding` | `reading_run`（変更） |
| `plugins/ndf/src/ndf/core/converge/workspace.py` | 新設 | PR の head から detached の作業場所を作る・同期する・片付ける | 無し | モジュール `workspace` | `detached_workspace`・`release_workspace`・`sync_clean`（新設） |
| `plugins/ndf/src/ndf/domains/crossreview/cli.py`・`push.py`・`fixer.py`・`drive.py`・`reviewed_pr.py` | 変更 | cross-review の起動と修正の push | `core/converge/workspace.py` | モジュール | `cmd_run`・`push_fix`・`send_fix`（変更）、`FixedRange`（新設）。`drive.py` の `_resend`・`reviewed_pr.py` の `synced_base`（変更） |
| `plugins/ndf/src/ndf/domains/crossrefactor/workspace.py` | 変更 | cross-refactoring の作業場所 | `core/converge/workspace.py` | モジュール `workspace` | `prepare`・`release`（共通の部品を使うよう変更） |
| `plugins/ndf/src/ndf/domains/docrebuild/gate.py` | 変更 | 承認の前の確認 | `branch_strategy` | モジュール `gate` | `_push_refs`（新設）、`_push_head`（変更） |

## 設計 PR のブランチ名の規則

満たす決定: 決定 1・3、受け入れ条件 1

分け方の理由: 名前の規則と、規則を使うモードを分ける（上の「分け方の理由」）。規則は接頭辞を足すだけの純粋な関数にし、確認の push（決定 7 の条件 3。PR の head のブランチが規則で求めた名前と同じか。条件の一覧は下の「承認の前の確認の push」）と反映の確かめ（決定 5）が、同じ関数で名前を照合できるようにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `design_pr_branch` | `core/branch_strategy.py` | 新設 | `design_pr_branch(branch: str) -> str` | スプリントブランチ名から設計 PR のブランチ名（`design/<branch>`）を返す |
| `_fill_pr_branch` | `progress/invoke.py` | 新設 | `_fill_pr_branch(run: StageRun, wanted: Mapping[str, str], branch: Optional[str]) -> dict[str, route.Value]` | テンプレートが `pr_branch`・`push_branches` を使うとき、テンプレートの名前とモードから 2 つの値を組む |
| `_fill_from_sources` | `progress/invoke.py` | 変更 | 変えない | `_fill_branch` の直後に `_fill_pr_branch` を呼ぶ |
| `FILL_SOURCES` | `progress/invoke.py` | 変更 | — | `pr_branch`・`push_branches` の出所を `FROM_WORKTREE` にする |
| `derived_locally` | `core/route/__init__.py` | 変更 | 変えない | 単発の経路（工程を通さず、`ndf route render`・`ndf route run` に `--set` で値を渡してプランを組む経路）で `pr_branch` を省いたら `branch` と同じ値に、`push_branches` を省いたら `[branch]` にする |

- `_fill_pr_branch`
  - 事後条件: 下の表の値を返す。`branch` が決まらなければ何も返さない（欠けは今の `_missing` が `branch` の欠けとして挙げる）
  - `design/` を付けるのは、設計 PR を扱うテンプレート（定数 `DESIGN_PR_TEMPLATES`）を `standard`・`legacy-refactor` で組むときだけである。`impl`・`fix`・`close` などのテンプレートも `pr`・`ci`・`conflict-check` を通して `pr_branch` を読む。そのため、モードだけで切り替えると、次のことが起きる
    - `standard` の実装のプランは、単位のブランチ（実装計画の「レビューの単位」の 1 行ごとに切る、実装 PR の head のブランチ）を push する
    - ところが、`pr_branch` に `design/` が付くので、PR を作る・探すステップは `design/` のブランチで実装 PR を扱う
    - その結果、実装 PR を作れないか、別の PR を使ってしまう

    | テンプレート | モード | `pr_branch` | `push_branches` |
    | --- | --- | --- | --- |
    | `DESIGN_PR_TEMPLATES` のどれか | `standard`・`legacy-refactor` | `design_pr_branch(branch)` | `[branch, pr_branch]` |
    | `DESIGN_PR_TEMPLATES` のどれか | ほかのモードとモードの無い入力 | `branch` | `[branch]` |
    | ほかのテンプレート（`impl`・`fix`・`close`・`plan-to-spec`・`check`・`merge`・`design-merge` など） | どのモードでも | `branch` | `[branch]` |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `design_pr_branch` | 無し（文字列を組むだけ） | — | — | — | — | — |
| `_fill_pr_branch` | `branch` が決まらない | 作業場所がブランチに居ない | `_branch_of` が None | 値を返さず、呼び手の欠けの検査に任せる | `TemplateValuesMissing`（今のまま） | ブランチへ戻して打ち直す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `DESIGN_PR_PREFIX` | 定数 | `core/branch_strategy.py` | `"design/"`（手順書の決まり。設計書の「文脈と制約」） |
| `SPLIT_DESIGN_MODES` | 定数 | `progress/invoke.py` | `("standard", "legacy-refactor")`（決定 3） |
| `DESIGN_PR_TEMPLATES` | 定数 | `progress/invoke.py` | `("design", "document-review", "design-detail", "implementation-plan", "document-rebuild", "design-pr-review", "docs-ci")`（`push-design` を使う 7 つのテンプレート。設計書の決定 2 の範囲。下の「設計のプランの push と PR を読むステップ」）。`design-merge` は `light`・`operation`・`documentation` だけで流れるので含めない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `design_pr_branch` | `design/` の接頭辞を組む既存の関数 | `grep -rn '"design/"' plugins/ndf/src/ndf --include=*.py`（0 件） | 無いので新設する |
| `_fill_pr_branch` | `invoke._fill_branch`・`invoke._branch_of` | `grep -n "def _fill_branch\|def _branch_of" progress/invoke.py` | `_branch_of` が決めたブランチを引数で受けて使う。`_fill_branch` は `branch` だけを返すので、2 つの値を足す別の関数にする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `design_pr_branch` | `sprint/p9-x` → `design/sprint/p9-x` | 接頭辞の無いブランチ名 `topic` → `design/topic` | — |
| `_fill_pr_branch` | `standard`・`legacy-refactor` の `design` で 2 つの値が分かれる | `light`・`documentation` とモードの無い入力で `pr_branch` が `branch` と同じ、`push_branches` が 1 要素。`standard` の `impl`・`fix` でも `pr_branch` が `branch` と同じ | `branch` が無ければ何も返さない |
| `derived_locally` | 単発の経路で `pr_branch` を省くと `branch` になる | 渡した `pr_branch` を上書きしない | — |

## 設計のプランの push と PR を読むステップ

満たす決定: 決定 2、受け入れ条件 2・4、設計書の「未確認のまま残ること」の「共通の `push` のステップの利用先」

分け方の理由: push は新しい共通のステップに分け、PR を読むステップは 1 つの定義のまま変える。

| ステップ | 扱い | 理由 |
| --- | --- | --- |
| 2 つの git ref へ送る push | 別の共通のステップ `push-design` にし、設計 PR へ書き足すプランだけが使う | 共通の `push` は 19 のテンプレートが使い、そのほとんどは設計 PR と関係が無い |
| PR を番号でなくブランチで読む共通のステップ（`pr`・`ci`・`conflict-check`） | ブランチを `{{pr_branch}}` から読むように、1 つの定義のまま変える | PR を作るスクリプトは長い。設計のプラン用に写すと、同じ処理が 2 か所になる |

単発の経路では、`pr_branch` を省くと `derived_locally` が `branch` と同じ値で補う。工程から組む設計の外のプラン（`DESIGN_PR_TEMPLATES` に無いテンプレート）では、`_fill_pr_branch` が `branch` と同じ値を入れる。どちらも振る舞いは変わらない。

`push-design` を使うのは、次の 7 つのテンプレートである（設計書の決定 2 の範囲）。

| テンプレート | 出所 |
| --- | --- |
| `design`・`document-review` | 工程「設計」のステップ `design`・`design-review` が流す（[contracts/workflow/stages](../plugins/ndf/contracts/workflow/stages) の `design.json`） |
| `design-detail`・`implementation-plan`・`document-rebuild` | `standard`・`legacy-refactor` の工程「詳細設計」「計画」「ドキュメント再構成」が流す（同じディレクトリの `design-detail.json`・`plan-design.json`・`document-rebuild.json`） |
| `design-pr-review`・`docs-ci` | 工程「ドキュメントレビュー」のステップ `design-pr-review`・`docs-ci` が流す（同じディレクトリの `document-review.json`） |

7 つのうちどれか 1 つでもスプリントブランチだけへ送ると、設計 PR の head が遅れたまま工程「ドキュメントレビュー」に入る。そのため、`review` の `--follow-base` がスプリントブランチの先頭ではなく遅れた head を読む。承認の対象が手元の先頭と食い違う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| 差し込み `pr_branch` | `contracts/templates/params.json` | 新設 | 文字列 | PR の head のブランチ。省けば `branch` と同じ |
| 差し込み `push_branches` | `contracts/templates/params.json` | 新設 | 文字列の並び（`list: true`） | 設計のプランの push が同じコミットを送るブランチ。省けば `[branch]` |
| ステップ `push-design` | `contracts/templates/parts/steps.json` | 新設 | `run`: `["sh", "-c", "<下の 1>", "{{remote}}", "{{push_branches}}"]`、`probe`: `["sh", "-c", "<下の 2>", "{{remote}}", "{{push_branches}}"]`。`exit_cause`・`on_cause`・`retry`・`verifies` は `push` と同じ | 並びのブランチすべてへ、同じ HEAD を `--atomic` で 1 回に送る |
| ステップ `pr` | `parts/steps.json` | 変更 | `run` と `probe` の `"{{branch}}"` を `"{{pr_branch}}"` にする | 設計 PR を `--head <pr_branch>` で作る・探す |
| ステップ `ci` | `parts/steps.json` | 変更 | `pr_source.arg` を `"{{pr_branch}}"` にする | PR の head のブランチから PR を引いて CI を待つ |
| ステップ `conflict-check` | `parts/steps.json` | 変更 | `"{{branch}}"` を `"{{pr_branch}}"` にする | PR の衝突の状態を読む |
| ステップ `head-check` | `contracts/templates/design.json` | 変更 | `"{{branch}}"` を `"{{pr_branch}}"` にする | PR の head が手元の HEAD と同じかを確かめる |
| 7 つのテンプレートの `push`（`design` は `push-reviewed` も） | 各テンプレート | 変更 | `{"use": "push-design", ...}`（`on_fail`・`next` は今のまま） | 設計 PR へ書き足すコミットを 2 つの git ref へ送る |

`push-design` の 2 つのスクリプトは、次のとおりにする。

1. `run`: `$0` をリモートとし、残りの引数のブランチごとに `HEAD:refs/heads/<ブランチ>` を組み、`git push --atomic -- <リモート> <組んだ並び>` を打つ。git の終了コードをそのまま返す（1 は `push_rejected`）
2. `probe`: 残りの引数のブランチをすべて完全な git ref 名（`refs/heads/<ブランチ>`）にして、`git ls-remote -- <リモート> <参照名の並び>` を 1 回だけ打つ。同じリモートへの問い合わせを git ref ごとに打つと、2 つの git ref を送る設計のプランで起動の回数が倍になるためである。応答の各行を git ref 名で照合し、すべての git ref の SHA が `git rev-parse HEAD` と同じなら 0 で終える。応答に無い git ref が 1 つでもあるか、SHA が違うか、`ls-remote` が失敗すれば、終了コード 1（まだ）で終える

`_fill_pr_branch` は、2 つが同じなら 1 要素の並びにする。同じ git ref を 2 回並べた `git push --atomic` が失敗するためである。2026-12-07 に一時のリポジトリで確かめた結果は次のとおりである。

| 打ったコマンド | 結果 |
| --- | --- |
| `git push --atomic -- <bare> HEAD:refs/heads/x HEAD:refs/heads/x` | 受け側の `multiple updates for ref 'refs/heads/x' not allowed` で終了コード 1 |
| 同じ git ref を `--atomic` なしで 2 回並べる | `dst ref refs/heads/x receives from more than one src` で終了コード 1 |

PR の本文を組む `ndf records requirements pr-body --branch={{branch}}` は変えない。push の後は 2 つのブランチが同じコミットを指すので、どちらを読んでも同じ要求仕様書になる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `push-design` の `run` | 片方の git ref が拒まれる | リモートが先へ進んだ・`design` という名前のブランチがある（決定 1 の代償） | `git push` の終了コード 1 | `--atomic` なのでどちらも動かない。`push_rejected` で 1 回だけ再試行し、だめなら `fix-push` | プランの結果の `cause` | worker の解消の後に打ち直す |
| `push-design` の `probe` | `git ls-remote` が失敗する | ネットワーク | 終了コード | `ls-remote` の失敗も 1（まだ）として `run` を打たせる（今の `push` の `probe` と同じ扱い） | 無し | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `push-design` | `standard`・`legacy-refactor` の 7 つのテンプレートで、引数が `HEAD:refs/heads/<branch>` と `HEAD:refs/heads/design/<branch>` の 2 つ。`probe` は `ls-remote` を 1 回だけ打つ | `light` の `design` で 1 つ（変更の前の `push` と同じ git ref） | 片方だけが進んだリモート・片方の git ref が無いリモートで `probe` が 1 |
| `pr`・`ci`・`conflict-check`・`head-check` | `standard`・`legacy-refactor` の `design` で `design/<branch>` を読む | `impl`・`fix` などで、組んだプランの値が変更の前と同じ | — |

## レビューの起動が読むブランチ

満たす決定: 決定 1、設計書の「未確認のまま残ること」の「`--follow-base` の比べるブランチ」

分け方の理由: 設計 PR をレビューする既定の起動に、`pr_branch` が `branch` と違うときだけ `--branch <pr_branch>` を足す。足さないと、cross-review の確かめで 2 つのブランチが一致しない。

今の cross-review は、次のように動く。

- cross-review は、PR を読んだときに、PR の head のブランチが「レビューするブランチ」と同じかを確かめる（[reviewed_pr.py](../plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py) の `seen` ）。レビューするブランチは起動の `--branch` で、無ければ作業場所のブランチである
- 作業場所はスプリントブランチにいる。設計 PR を `design/` のブランチに分けると、この確かめで PR の head のブランチとレビューするブランチが一致しなくなる
- 一致しないと、`--follow-base` のレビューした対象が `null` になる

今の実装では、`--branch` を渡すと、同期（`sync_worktree`）はそのブランチの先頭へ作業場所を合わせる。直す担当の push（`push.push_fix`）もそのブランチへ送る。これは設計書の決定 2 の代償（直す担当は設計 PR のブランチへ送る）と同じ振る舞いである。

ただし、今の同期は、作業場所の HEAD にあって合わせる先に無いコミットを、合わせた先頭の上へ cherry-pick する（`worktree.sync_fetched` の `own_commits`）。`push_fix` は修正のコミットだけでなく HEAD 全体を送る。作業場所はスプリントブランチにいるので、このままでは、スプリントブランチにだけあるコミットが同期で設計 PR の先頭に載り、修正の push で設計 PR へ公開される。設計 PR の閲覧者に、公開してよいかを確かめていない内容（未公開の社内情報など）が見える。同期の後に利用者が同じ作業場所で積んだコミットも、HEAD 全体を送る push に混ざる。

そのため、この設計では、レビューするブランチ（`--branch`）がチェックアウト中のブランチと違うとき、cross-review の 1 回の起動を、利用者の作業場所から切り離した専用の作業場所で行う。

- 専用の作業場所は、設計 PR の head から detached で作る。置き場所は cross-review の PR ごとの保存先の下である。cross-refactoring が PR の head から detached の作業場所（`work/`）を作る前例（[crossrefactor/workspace.py](../plugins/ndf/src/ndf/domains/crossrefactor/workspace.py) の `prepare`・`release`）と同じ形にする。作り方と片付けの処理は、2 つの Skill で分けずに共通の部品へ移して使う
- 専用の作業場所は、同じ PR の起動のあいだ使い回す。最初の起動で 1 回だけ作り（`git worktree add --detach`）、2 回目からは登録を確かめて使う。片付けは、cross-review が PR の保存先を消すとき（`store.sweep`。PR が閉じて保持の日数が過ぎたとき）に、保存先を消す前に `git worktree remove` で行う
- 専用の作業場所の同期は、新しい関数 `sync_clean` で行い、今の `sync_worktree` は使わない。`sync_worktree` は、追跡ファイルに未コミットの変更があると止まる。修正担当が途中で止まった後に打ち直すと、同期で止まってしまう。`sync_clean` は、同期の後の状態を次の 2 つのどちらかにする
  - 前の起動が記録した修正のうち送れなかったものを、設計 PR の先頭の上へ載せ直した状態（再開）
  - 設計 PR の先頭の、変更の無い状態
- `sync_clean` は、次の順に進む
  1. 設計 PR のブランチと比較元のブランチを、今の `fetch_tips` と同じ 1 回の `git fetch` で取得する。比較元のブランチは、今の `reviewed_pr.synced_base` が決めるもの（`--follow-base` なら PR の今のマージ先、ほかは `--base`）をそのまま受け取る。比較元の先頭を `SyncResult.base` に入れて返し、差分の比較元と MVV の読み取りは今と同じくこの値を使う
  2. 前の起動の残りを確かめる。見るのは、追跡ファイルの未コミットの変更（`git status --porcelain --untracked-files=no`）、取得した先頭に無いコミット（`git rev-list <先頭>..HEAD`）、無視対象を含む未追跡のファイル（`git_untracked.untracked_paths`）の 3 つである。どれも今の同期が打っているコマンドで、増えない
  3. 取得した先頭に無いコミットがあり、cross-review が PR ごとに書く状態ファイル（指摘の行と、レビューの回（ラウンド）ごとの修正の記録を持つ。行の形は `domains/crossreview/journal.py` が持つ）の最後のラウンドに、まだ送っていない修正の記録（`fix` があって、送ったフラグの `pushed` が無い）があるか、修正担当が書いたがまだ状態ファイルへ取り込んでいない修正の結果ファイル（`drive.py` の `_ingest_pending` が読むもの）があれば、そのコミットを先頭の上へ載せ直す（今の `sync_fetched` と同じ `cherry-pick`）。載せ直せれば、今の `_ingest_pending` と `_resend` が記録から修正を取り込んで送り、止まった所から続く。専用の作業場所でコミットを作るのは修正担当だけなので、このコミットは前の起動の修正担当が作ったものである
  4. 3 で載せ直さなかった残り（記録の無いコミット、載せ直しが衝突したコミット、追跡ファイルの未コミットの変更、未追跡のファイル）は、PR の保存先の `leftover/<日時>/` へ保存する。コミットは `git format-patch`、未コミットの変更は `git diff HEAD --binary`、未追跡のファイルは写しで残す。未追跡のファイルのうち、先頭へ合わせると上書きか削除されるもの（今の `untracked_in_the_way(g, <先頭>, since=HEAD)` が返すもの）は、無視対象のファイルも含めて必ず写す。未コミットの変更は、記録に結果の無い、途中で止まった修正担当の作業なので、正しさを確かめられず、再開には使わない
  5. 先頭に合わせる。`git reset --hard <先頭>` は、HEAD が先頭と違うか、追跡ファイルに未コミットの変更があるときだけ打つ。`git clean -fd` は、2 で無視対象でない未追跡のファイルがあったときだけ打つ。無視対象のファイルは、4 で写した後は消さずに残す（修正担当が作った調査のデータなど。上書きされるものは 4 で写してある）
- 4 で残りを捨ててよいのは、修正担当の結果が push で設計 PR へ届くまで、指摘は解決にならないためである（`send_fix` は送れなければ直したとした指摘を未解決へ戻す）。次の起動の修正担当が同じ指摘を直し直す。保存するのは、止まった原因を後から調べられるようにするためである。保存した残りは PR の保存先と一緒に `store.sweep` で消える
- 同期・相手役のレビュー・修正担当の直し・修正の push は、すべて専用の作業場所で行う。利用者の作業場所の HEAD・インデックス・作業ファイルには、起動の間は触れない
- 専用の作業場所を使うのは cross-review だけで、利用者は使わない。同期の後は、変更の無い先頭か、記録のある前の起動の修正を載せ直した状態になる。そのため、同期の後の先頭から修正担当の直しの後の先頭までのコミットは、今回の修正担当が作ったものだけになる。載せ直した前の修正は、`_resend` が `FixedRange(<取得した先頭>, <載せ直した後の HEAD>)` で送る
- 修正の push は、HEAD という名前ではなく、修正担当の直しの後に読んだ SHA を固定して送る（`<SHA>:refs/heads/<設計 PR のブランチ>`）。許可した範囲は `synced.after..<SHA>` で、2 つの SHA だけを記録する。拒まれて載せ直す経路（`_rebase_onto_origin`）では、載せ直した後のコミットが許可した範囲の載せ直し（同じ patch-id）だけであることを確かめ、そうでなければ送らずに止める（`push.OUTSIDE_BOUNDARY`）。patch-id は、拒まれて載せ直したときだけ求める。最初の push が通る通常の経路では、範囲の中身を読まない

この設計では、専用の作業場所を設計 PR の head から作るので、スプリントブランチにだけあるコミットも、手元の HEAD にだけあるコミットも含まない。同期で止まることは無く、利用者のブランチは手を加えないまま残る。スプリントブランチのリモートにだけあるコミットは、cross-review ではなく、設計のプランの push の拒否を解消する作業（別の設計の #4987 で足す、2 つの git ref への push が拒まれたときに解消する作業）が扱う。

この設計では、起動を終えるときに、利用者の作業場所を、この起動で確定した設計 PR の head へ合わせる。直した後の設計の検査と push は、利用者の作業場所で動くためである。

確定した head は、起動の終わりに次の 3 つがすべて同じ SHA を指すと確かめた値である。今の `outputs.reviewed` は、相手役が読んだ head が、起動の始めに読んだ PR の head か、この起動が送った修正のコミットであることしか確かめない（[reviewed_pr.py](../plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py) の `confirmed`）。レビューの途中に別の担当が設計 PR を進めても非 null のまま残るので、そのまま使うと利用者の作業場所を古い SHA へそろえてしまう。

| 照合する値 | 読み方 |
| --- | --- |
| `outputs.reviewed.head` | 結果の値 |
| 設計 PR のブランチのリモートの今の先頭 | 起動の終わりに `git ls-remote -- <リモート> refs/heads/<設計 PR のブランチ>` を 1 回打つ |
| 専用の作業場所の HEAD | `git rev-parse HEAD` を 1 回打つ |

- 3 つが同じなら、その SHA を確定した head として、下の表のとおり利用者の作業場所をそろえる
- `outputs.reviewed` が null のときは、利用者の作業場所を動かさない。工程は `require_reviewed` が `approval_stale` で止める
- `outputs.reviewed` が非 null でも、ほかの 2 つと違えば、利用者の作業場所を動かさずに cross-review の結果を `precondition` で止める。停止の理由に、レビューの途中で設計 PR が進んだことと 3 つの SHA を載せる。利用者の作業場所が古い版のまま設計の検査へ進まないようにするためである。打ち直せば、進んだ先頭からレビューし直す
- `ls-remote` が失敗したときも、確かめられないので同じく止める
- 確定した head のコミットは、利用者のリポジトリから取得し直さなくてよい。専用の作業場所はリンクされた作業場所で、オブジェクトストアを利用者のリポジトリと共有し、確定した head はその作業場所で取得したか作ったコミットだからである

利用者の作業場所の扱いは、利用者の HEAD と確定した head を比べて、次の表で決める。

| 利用者の作業場所の状態 | 扱い |
| --- | --- |
| HEAD が確定した head と同じ | 何もしない |
| HEAD が確定した head の祖先で、追跡ファイルに未コミットの変更が無い | 確定した head へ fast-forward する（`git merge --ff-only --no-overwrite-ignore <確定した head>`） |
| HEAD に確定した head に無いコミットがあり（手元にだけあるコミット）、追跡ファイルに未コミットの変更が無い | 確定した head を手元へマージする（`git merge --no-edit --no-overwrite-ignore <確定した head>`）。設計 PR の側は公開済みの中身なので、取り込むのに判断は不要である |
| 未コミットの変更がある・マージが衝突する・無視対象のファイルを上書きすることになる | 作業場所を動かさずに `precondition` で止める。停止の理由に、原因（未コミットの変更・衝突したパス・上書きを避けた無視対象のパス）を載せる。衝突したマージは `git merge --abort` で戻す |

`--no-overwrite-ignore` を付けるのは、`git merge` が既定で、取り込む追跡ファイルと同じパスにある無視対象のファイル（`.gitignore` で除いた利用者の手元のファイル）を上書きするためである。付けると、そのようなファイルがあればマージは何も変えずに失敗する。

fast-forward もマージもできないときに `warnings` だけで先へ進まないのは、設計のプランが次に、利用者の作業場所で設計の検査（`design-check`）を打つためである。作業場所がレビューで直した版と違うまま検査すると、直した箇所を検査せずに進むか、解消済みの指摘で止まる。止まった後は、利用者が原因を除いてからプランを打ち直す。

手元にだけあるコミットをマージで残したときは、設計のプランの次の push（`push-design`）がそのコミットを設計 PR へ送る。設計のプランが利用者の作業場所の HEAD を送ることは、これまでも同じだった。この設計で新しく生まれる経路ではない。cross-review の起動は、そのコミットを送らない。

#### 費用と代わりの案

専用の作業場所を使うと、Git の起動が次のとおり増える。

| 場面 | 増える Git の起動 | 省ける条件 |
| --- | --- | --- |
| PR の最初の起動 | `git worktree add` 1 回 | — |
| 2 回目からの起動 | 登録を確かめる `git worktree list --porcelain` 1 回 | — |
| 同期 | 増えない（取得・状態の確かめ・`reset --hard` は今の同期と同じ）。前の起動の残りがあるときだけ、保存の `git format-patch` と `git diff HEAD --binary` と `git clean -fd` が各 1 回まで | 残りが無ければ、保存と `git clean -fd` を打たない。HEAD が先頭と同じで未コミットの変更も無ければ `reset --hard` も打たない |
| 同期（前の修正の載せ直し） | 今の同期と同じ `git cherry-pick` 1 回 | 記録の無いコミットは載せ直さない |
| 修正の push（最初の push が通る） | 増えない。送る SHA は `send_fix` が修正担当の後に読んだ値を使い、範囲の中身は読まない | — |
| 修正の push（拒まれて載せ直す） | patch-id の算出が 2 回。それぞれ `git log -p <範囲>` と `git patch-id --stable` の 2 プロセスを 1 本のパイプでつなぎ、許可した範囲と載せ直した範囲に 1 回ずつ打つ。コミットごとには起動しない | 最初の push が通れば打たない |
| 起動の終わり | 確定した head を確かめる `git ls-remote` と `git rev-parse HEAD` が各 1 回。利用者の HEAD を読む `git rev-parse HEAD` 1 回。利用者の HEAD が確定した head と違うときだけ、`git merge-base --is-ancestor` と `git status --porcelain` と `git merge` が各 1 回。確定した head の取得は不要である（オブジェクトストアを共有する） | `outputs.reviewed` が null なら何も打たない。利用者の HEAD が確定した head と同じなら、その後の処理を打たない |
| PR の保存先の片付け | `git worktree remove` 1 回 | — |

これまでの利用者の作業場所での同期（`git status`・`git fetch`・`git rev-list`・`git reset`）は、同じ回数のまま専用の作業場所へ移る。未送信のコミットを載せ直す `git cherry-pick` は、送れなかった修正の記録があるときだけ打つ。

採らなかった代わりの案と理由は次のとおりである。

| 代わりの案 | 採らなかった理由 |
| --- | --- |
| 起動ごとに専用の作業場所を作って消す | 起動ごとに `git worktree add` と `git worktree remove` が 1 回ずつ増える。使い回せば、PR ごとに 1 回ずつで済む |
| この詳細設計の以前の案（利用者の作業場所のまま、同期と push のときに、送ってよいコミットの範囲を確かめる処理を足す案） | Git の起動は増えないが、同期の後に利用者が積んだコミットを修正担当のものと見分けられず、公開していない内容を設計 PR へ送りうる。公開を確かめていない内容を外へ出さない、というプロジェクトの原則（MVV の P4）に反する |
| 修正担当の直しだけを専用の作業場所で行い、同期とレビューは利用者の作業場所で行う | 同期で利用者の作業場所を動かす。従来の同期は、手元にだけある通常のコミットを設計 PR の head の上へ載せ直す。そのため、レビューする版に公開を確かめていないコミットが混ざり、相手役が読む版と修正担当が直す版が食い違う。載せ直しが衝突する場合と、未送信のマージのコミットを失う場合は、レビューの前に止まる |


レビューするブランチがチェックアウト中のブランチと同じときは、今の同期と push のままにする。当たるのは次の 2 つの起動である。

- `pr_branch` が `branch` と同じで、既定のレビューの起動が `--branch` を足さないモード（`light` など）の、プランからの起動
- 単発の起動（プランを通さず、利用者が `ndf cross-review run` を `--branch` なしで直接打つ起動）

この 2 つで同期と push を変えないのは、レビューするブランチにだけあるコミットが、もともとそのブランチの PR へ送る中身だからである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `review_launch` | `core/route/launch_scripts.py` | 変更 | `review_launch(template_name: str, branch: str, base: str, *, review_branch: Optional[str] = None) -> list[str]` | `review_branch` があれば、レビューの起動に `--branch <review_branch>` を足す |
| `_review_value` | `core/route/__init__.py` | 変更 | 変えない | `design`・`document-review` の PR を探すブランチを `pr_branch` にし、`pr_branch` が `branch` と違えば `review_branch` に渡す（`design-pr-review` は今のまま PR の番号で探し、`review_branch` だけを渡す） |
| `_fill_review` | `progress/invoke.py` | 変更 | 変えない | `review_launch` を組み直すときも同じく `review_branch` を渡す |
| `detached_workspace`・`release_workspace` | `core/converge/workspace.py` | 新設（`crossrefactor/workspace.py` の `prepare`・`release` の作り方を移す） | `detached_workspace(repo: git.Git, root: Path, head: str) -> git.Git`・`release_workspace(repo: git.Git, root: Path) -> None` | PR の head から detached の作業場所を作る（すでに登録があれば使い回す）・片付ける。cross-refactoring と cross-review の両方が使う |
| `cmd_run` | `domains/crossreview/cli.py` | 変更 | 変えない | `cfg.branch` がチェックアウト中のブランチと違えば、`detached_workspace` で作るか使い回す作業場所の `git.Git` で起動の全体を進める。終えるときに、`outputs.reviewed.head`・設計 PR のリモートの今の先頭・専用の作業場所の HEAD の一致を確かめ、一致すれば上の表のとおり利用者の作業場所をそろえ、違えば止める |
| `sync_clean` | `core/converge/workspace.py` | 新設 | `sync_clean(g: git.Git, head_branch: str, remote: str, keep: Path, *, base_branch: Optional[str] = None, resumable: bool = False) -> SyncResult` | 専用の作業場所の同期。設計 PR のブランチと `base_branch` を 1 回で取得する。`resumable`（呼び手が状態ファイルから決める、送れなかった修正の記録があるか）が真なら、先頭に無いコミットを載せ直す。ほかの残りは `keep` の下へ保存し、必要なときだけ `reset --hard`・`clean -fd` を打つ。`base` に比較元の先頭、`replayed` に載せ直した数を入れて返す |
| `_resend` | `domains/crossreview/drive.py` | 変更 | 変えない | 専用の作業場所で動くときは、取得した先頭と載せ直した後の HEAD から `FixedRange` を組んで `send_fix` へ渡す（送る範囲は記録のある前の修正だけ） |
| `synced_base` | `domains/crossreview/reviewed_pr.py` | 変更 | 変えない | 専用の作業場所で動くときは、比較元のブランチの決め方（`--follow-base` と `fetch_base`）を今のまま使い、取得と同期を `sync_worktree` から `sync_clean` へ替える。状態ファイルから `resumable` を決めて渡す（条件は上の手順 3） |
| `sweep`（`_sweep_pr_dir`） | `domains/crossreview/store.py` | 変更 | 変えない | PR の保存先を消す前に、中の専用の作業場所を `release_workspace` で片付ける |
| `push_fix` | `domains/crossreview/push.py` | 変更 | `push_fix(g: git.Git, head_branch: str, fix_commit: Optional[str], *, fixed: Optional[FixedRange] = None) -> PushResult` | `fixed` があれば、HEAD でなくその SHA を送る。拒まれて載せ直したときだけ、許可した範囲と載せ直した範囲の patch-id を求めて比べ、外れれば送らずに `OUTSIDE_BOUNDARY` を返す |
| `FixedRange` | `domains/crossreview/push.py` | 新設（型） | `NamedTuple(base: str, sha: str)` | 送ってよい範囲 `base..sha`。`sha` を送る。`base` は呼ぶ側が決める。`send_fix` は同期の後の HEAD（`sync_clean` の結果の `after`）を、`_resend` は取得した設計 PR の先頭（載せ直す前）を渡す |
| `send_fix` | `domains/crossreview/fixer.py` | 変更 | 変えない | 専用の作業場所で動くときは、`synced.after` と修正担当の後に読んだ SHA から `FixedRange` を組んで `push_fix` へ渡す |

`review_launch` に引数を足すのは、PR を探す値とレビューするブランチが別の値になるためである。PR を探す値は、`design`・`document-review` では PR のブランチ、`design-pr-review` では PR の番号である。1 つの引数で兼ねると、`design-pr-review` で PR の番号をブランチとして渡すことになる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| cross-review の同期（利用者の作業場所で動くとき。`--branch` が無いか、チェックアウト中のブランチと同じとき） | 作業場所に未コミットの変更がある・載せ直せない | 利用者の変更・衝突 | `worktree.refuse_dirty`・`SyncRefused` | 今のまま止まる | cross-review の `precondition` | 今のまま |
| `push_fix` | 載せ直した後に、許可した集合の外のコミットがある | 載せ直しで混ざった | patch-id の照合 | 送らない。指摘を未解決へ戻す | 注意に `OUTSIDE_BOUNDARY` とコミットの SHA | 打ち直してよい。次の起動の `sync_clean` が、専用の作業場所を設計 PR の先頭へ合わせ直す |
| `cmd_run` の終わり | 利用者の作業場所を設計 PR の head へそろえられない | 未コミットの変更・マージの衝突・無視対象のファイルとの重なり | `dirty_tracked`・`git merge` の終了コード | 作業場所を動かさない（衝突は `git merge --abort` で戻す） | cross-review の `precondition`。理由とパス | 利用者が原因を除いてからプランを打ち直す |
| `detached_workspace` | 作業場所を作れない | 前の起動の残り・git の失敗 | `git.GitError` | 残りを `release_workspace` で片付けてから作り直す。それでも失敗すれば `precondition` | cross-review の `precondition` | 打ち直してよい |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `review_launch` | `review_branch` を渡すと末尾に `--branch <値>` がある | 省くと変更の前と同じ並び | — |
| `_review_value` | `standard`・`legacy-refactor` の `design`・`document-review`・`design-pr-review` で `--branch design/<branch>` を持つ | `light` の `design`・`document-review` で `--branch` を持たない | — |
| 工程の入口 | `standard` の `design-pr-review` で、作業場所がスプリントブランチにいて設計 PR の head が `design/<branch>` のとき、`outputs.reviewed` が決まる | — | `--branch` を外すと `reviewed` が `null` になる |
| `cmd_run`（専用の作業場所） | 修正担当の直しが設計 PR へ届き、利用者の作業場所が設計 PR の head へ fast-forward される。手元にだけあるコミットがあれば設計 PR の head がマージされる。2 回目の起動は `git worktree add` を打たない | 取り込むファイルと同じパスに無視対象のファイルがあると、上書きせずに止まる。修正が無く HEAD が設計 PR の head と同じなら、終わりの処理が `rev-parse` だけ。`--branch` がチェックアウト中のブランチと同じなら今のまま利用者の作業場所で動く | 起動の間に利用者が作業場所へ積んだコミットと、手元にだけあるコミットが設計 PR へ送られず、利用者のブランチが変わらない |
| `sync_clean` | 前の起動の修正担当がコミットを作り、記録を書いた後に送る前に止まった作業場所で、打ち直すと修正が載せ直され、`_resend` がそれを送って続く。`base` に比較元の先頭が入る | 記録の無いコミット・未コミットの変更は `leftover/` に保存され、先頭の変更の無い状態から始まる。残りが無ければ保存・`reset --hard`・`clean -fd` を打たない | 先頭で新しく追跡されるパスに無視対象のファイルがあれば、上書きの前に `leftover/` へ写される |
| `cmd_run`（終わり） | 3 つの SHA が一致すれば、確定した head へ利用者の作業場所をそろえる | `reviewed` が null なら利用者の作業場所を動かさない | レビュー中に別の担当が設計 PR を進めると、`reviewed` が非 null でも利用者の作業場所を動かさずに `precondition` で止まる |
| `push_fix` | `fixed` の SHA を送り、HEAD を送らない | `fixed` を省くと今のまま | 載せ直しで許可した集合の外のコミットが混ざると送らない |

## 反映の前の PR の確かめ

満たす決定: 決定 5、受け入れ条件 3

分け方の理由: 照合するマージ先を決める条件に、PR の head が `design_pr_branch(s.branch)` と同じ場合を足すだけにする。規則を `branch_strategy` から呼ぶので、名前の組み立てを `units_sync` に写さない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_check_merged` | `progress/units_sync.py` | 変更 | 変えない | PR の head がスプリントブランチか `design_pr_branch(スプリントブランチ)` なら PR の種類 `sprint` のマージ先、ほかは `doc` のマージ先と照合する |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_check_merged` | マージ先が設定と違う | 作成時の base が違う | 今の `wrong` の照合 | 今のまま `refused` で止める | 今のまま | 今のまま |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_check_merged` | head が `design/<branch>` でマージ済みの PR を、`doc_prs` が `base` と `sprint` のどちらの設定でも、`sprint` のマージ先で通す | head がスプリントブランチの PR は今のまま通る | head が `design/<別のブランチ>` の PR は `doc` のマージ先と照合する |

## 承認の前の確認が読む PR

満たす決定: 決定 6

分け方の理由: 引数を足す場所を、最初の起動と `retry` の両方が通る `reading_run` の 1 か所にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `reading_run` | `progress/folding.py` | 変更 | 変えない | ゲートが `design` で、工程の入力に整数の `design_pr` があり、argv に `--pr` が無いときだけ、`--pr <design_pr>` を足す |

argv に `--pr` が既にあるときに足さないのは、設定で起動を差し替えた利用者の指定を上書きしないためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `reading_run` | `design_pr` が整数でない | 工程の入力の誤り | `isinstance` の確かめ | 足さずに今のまま起動する（作業場所のブランチから探す。決定 6 の代償） | 無し | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `reading_run` | `--gate design` で `--pr <design_pr>` が足される。最初の起動と `retry` の起動の両方で同じ | `design_pr` が無い工程と `--gate release` では足さない | argv に `--pr` があれば足さない |

## 承認の前の確認の push

満たす決定: 決定 7

分け方の理由: 送る git ref の決め方（決定 7 の 3 つの条件）を `_push_refs` に分け、`_push_head` は送るだけにする。条件の判定は git の push を打たずに確かめられるので、単体テストで条件の組み合わせを縛れる。この設計では、`_push_head` は HEAD を送る。`_push_head` が送るコミットは、同じスプリントの別の詳細設計（#5392。承認の前の確認が記録の欠けで止まる前に、直しをコミットして push する変更）で、HEAD から「再レビューを待つ記録に残したコミット」へ変わる。この設計はその変更と両立し、どちらでも送る git ref は `_push_refs` が決める。

送る git ref を決める条件は、設計書の決定 7 の 3 つである。条件 2 は 2 つの値を見るので、2-1 と 2-2 に分ける。下の関数の仕様・分岐の表・単体テストは、この 4 つ（1・2-1・2-2・3）を参照する。

1. 確認が工程から起動され、工程の入力にスプリントブランチ（`branch`。文字列）と設計 PR の番号（`design_pr`。整数）がある
2. 次の 2 つがどちらも当たる
   - 2-1. 確認が読む PR の番号が `design_pr` と同じ
   - 2-2. 作業場所のチェックアウト中のブランチが `branch` と同じ
3. PR の head のブランチが、`design_pr_branch(branch)` と同じ

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_push_refs` | `domains/docrebuild/gate.py` | 新設 | `_push_refs(run: Run) -> list[str]` | 上の条件 1・2-1・2-2・3 がすべて当たれば `[<PR の head のブランチ>, <スプリントブランチ>]`、ほかは `[<PR の head のブランチ>]` を返す |
| `_push_head` | `domains/docrebuild/gate.py` | 変更 | 変えない | `_push_refs` のブランチごとに `HEAD:refs/heads/<ブランチ>` を組み、2 つなら `--atomic` を付けて 1 回で送る |

- `_push_refs`
  - 事前条件: `fix_head` で PR を固定した後に呼ぶ
  - 副作用: `git symbolic-ref --short HEAD`（条件 2-2 のチェックアウト中のブランチ）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_push_refs` | チェックアウト中のブランチを読めない | detached HEAD | `git.GitError` | 条件 2-2 が外れたとして 1 つの git ref を返す | 無し | — |
| `_push_head` | 拒まれる | どちらかの git ref が先へ進んだ | git の終了コード | 今のまま `precondition` で止まる | 今のまま | 今のまま |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_push_refs` | 条件 1（工程の入力に `branch`（文字列）と `design_pr`（整数）がある）、条件 2-1（PR の番号が `design_pr`）、条件 2-2（チェックアウト中が `branch`）、条件 3（PR の head が `design_pr_branch(branch)`）がすべて当たる | 2 つ |
| `_push_refs` | 上のどれか 1 つでも外れる（例: 条件 1 が外れる `--pr` だけの単発の起動・条件 2-2 が外れる別のブランチからの起動・条件 3 が外れる、PR の head が `design/<branch>` でない起動） | 1 つ（PR の head のブランチ） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_push_refs` | `drive.checked_out`（チェックアウト中のブランチを読む） | `grep -n "def checked_out" domains/docrebuild/drive.py` | 条件 2 の読み取りに使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_push_refs` | 条件 1・2-1・2-2・3 がそろえば 2 つ | 条件を 1 つずつ外した 4 通りで 1 つ | detached HEAD で 1 つ（条件 2-2 が外れる） |
| `_push_head` | 2 つのとき、`--atomic` 付きで送った後、リモートの 2 つのブランチが同じコミットを指す。その後の設計のプランの `push-design` の `probe` が 0 | 1 つのとき、引数が変更の前と同じ | 拒まれると `precondition` |
