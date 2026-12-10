# 設計 PR: スプリントブランチと別のブランチから出し、承認のマージでスプリントブランチが消えないようにする（#4912）

これまで、`standard` のスプリントの設計 PR はスプリントブランチを head にしていたため、承認のマージでリポジトリの自動削除がスプリントブランチを消し、承認した文書の反映が止まっていた（[要求仕様](requirements.md)）。この設計では、`standard`・`legacy-refactor` の設計 PR の head を `design/<スプリントブランチ名>` にし、そのモードの設計のプランの push は同じコミットをスプリントブランチと設計 PR のブランチの 2 つへ送る。マージで消えるのは設計 PR のブランチだけになり、スプリントブランチは残る。採らなかった形は決定の記録に、外部の調査は末尾にある。

## 今の姿

要求仕様書（[issue-4912-requirements.md](requirements.md)。要求の正本）が、10 回の事象と根本原因を示している。根本原因は、設計 PR を作るときに `design/` のブランチを使わず、スプリントブランチを head にしていることである。

```mermaid
graph TD
    A[設計のプランの push<br/>HEAD を sprint/x へ] --> B[PR を作る<br/>head は sprint/x]
    B --> C[承認のマージ]
    C --> D[自動削除が<br/>sprint/x を消す]
    D --> E[design-sync が<br/>sprint/x を読めずに止まる]
```

設計 PR のブランチを決めているのは、テンプレートの差し込み `{{branch}}` である。次のテンプレートとステップが、この値を「PR の head のブランチ」として使う。

| テンプレート | ステップ | 使い方 |
| --- | --- | --- |
| `design`（[design.json](../../plugins/ndf/contracts/templates/design.json)） | `push`・`push-reviewed` | `git push -- <remote> HEAD:refs/heads/{{branch}}` |
| `design` | `pr` | `gh pr create --head {{branch}}`。PR があるかは `gh pr list --head {{branch}}` で見る |
| `design` | `head-check`・`conflict-check` | `gh pr view {{branch}}` で PR の head と衝突の状態を読む |
| `design` | `review`・`review-fixed` | 既定のレビューの起動が `{{branch}}` の PR を引く（[launch_scripts.py](../../plugins/ndf/src/ndf/core/route/launch_scripts.py) の `review_launch`） |
| `document-review`（[document-review.json](../../plugins/ndf/contracts/templates/document-review.json)） | `push` | 上の `push` と同じ |
| `document-review` | `review`・`review-fixed` | 上の `review` と同じく、既定のレビューの起動が `{{branch}}` の PR を引く |
| `design-detail`（[design-detail.json](../../plugins/ndf/contracts/templates/design-detail.json)） | `push` | 上の `push` と同じ |
| `implementation-plan`（[implementation-plan.json](../../plugins/ndf/contracts/templates/implementation-plan.json)） | `push` | 上の `push` と同じ |
| `document-rebuild`（[document-rebuild.json](../../plugins/ndf/contracts/templates/document-rebuild.json)） | `push` | 上の `push` と同じ |
| `design-pr-review`（[design-pr-review.json](../../plugins/ndf/contracts/templates/design-pr-review.json)） | `push` | 上の `push` と同じ |
| `docs-ci`（[docs-ci.json](../../plugins/ndf/contracts/templates/docs-ci.json)） | `push` | 上の `push` と同じ |

共通のステップの定義は [parts/steps.json](../../plugins/ndf/contracts/templates/parts/steps.json) にある。

表の 7 つのテンプレートは、`standard`・`legacy-refactor` で設計 PR を作ってから設計承認ゲートまでに、設計 PR の head へコミットを書き足すプランである。どの工程がどのテンプレートを流すかは次のとおりである（[contracts/workflow/stages](../../plugins/ndf/contracts/workflow/stages) と [contracts/workflow/modes](../../plugins/ndf/contracts/workflow/modes) の定義。2026-12-07 に確かめた）。

| 工程 | ステップ | テンプレート |
| --- | --- | --- |
| 設計 | `design`・`design-review` | `design`・`document-review` |
| 詳細設計 | `design-detail` | `design-detail` |
| 計画 | `plan`（`plan-design.json`） | `implementation-plan` |
| ドキュメント再構成 | `document-rebuild` | `document-rebuild` |
| ドキュメントレビュー | `design-pr-review`・`docs-ci` | `design-pr-review`・`docs-ci` |

設計 PR のマージ先（base）は、PR を作るときにテンプレートの差し込み `{{base}}` で決まる。値はブランチ戦略の PR の種類 `sprint` のマージ先（ベースブランチ）である。決めているのは [route/\_\_init\_\_.py](../../plugins/ndf/src/ndf/core/route/__init__.py) の `pr_target("sprint")` である。

承認した文書の反映（[units_sync.py](../../plugins/ndf/src/ndf/progress/units_sync.py) ）は、反映の前に 2 つを確かめる。

| 確かめること | 中身 |
| --- | --- |
| 承認の記録の PR の base（`_check_merged`） | PR がマージ済みで、その base が設定どおりか。比べる base は下の表のとおり PR の head のブランチで決まる |
| 送るコミットの数（`outgoing_errors`） | 送り先のスプリントブランチの先頭から手元の HEAD までに、文書だけを変えた 1 コミットまでしか送らない |

| PR の head のブランチ | 比べる base |
| --- | --- |
| スプリントブランチ | PR の種類 `sprint` のマージ先 |
| それ以外 | PR の種類 `doc` のマージ先。ブランチ戦略の `sprint.doc_prs` が `base` ならベースブランチ、`sprint` ならスプリントブランチ（[branch_strategy.py](../../plugins/ndf/src/ndf/core/branch_strategy.py) の `pr_target`） |

## 文脈と制約

- リポジトリの自動削除の設定は変えない。この設計では、NDF がどちらの設定でも動くようにする（要求仕様の「対象範囲」）
- `light`・`operation`・`documentation` の設計 PR は変えない（要求仕様の「対象範囲」）
- スプリントの PR（実装の PR）のブランチの決め方は変えない
- 承認は承認したときの設計 PR の head に結び付き、承認の後に設計 PR へ push すると承認待ちへ戻る（受け入れ条件 5。今の振る舞いを保つ）
- コマンドの引数と返りは変えない（要求仕様の「影響」）
- 開発の手順書は、設計 PR の head のブランチ名を `design/` で始めると決めている。決まりの場所は [development-workflow の SKILL.md](../../plugins/ndf/skills/development-workflow/SKILL.md) の工程表で、「ドキュメントレビュー」の行にある

## 解き方の全体像

この設計では、設計 PR を作るプランが、作業場所のブランチ（スプリントブランチ）とは別に、PR の head のブランチ名を差し込み `{{pr_branch}}` として受け取る。値は `standard`・`legacy-refactor` では `design/<スプリントブランチ名>`、ほかのモードではスプリントブランチ名そのものである。PR を作る・読むステップは `{{pr_branch}}` を使う。push のステップは、同じコミットを `{{branch}}` と `{{pr_branch}}` の 2 つへ 1 回の push で送る。承認の前の確認（承認ゲートの前に、読み手役の AI が設計の文書を読んで確かめるステップ `design-reading`）には、工程が持つ設計 PR の番号を渡す。この確認が文書を直して push するときも、`{{branch}}` と `{{pr_branch}}` の 2 つへ送る。設計 PR をレビューする既定の起動を組む内部の関数 `review_launch` には、レビューするブランチを受ける引数を足す。`{{pr_branch}}` が `{{branch}}` と違うときだけ、cross-review の起動に `--branch <設計 PR のブランチ>` が付く。cross-review は、読んだ PR の head のブランチをこのブランチと照合するので、分けた設計 PR をレビューの対象として受け取れる。`--branch` は cross-review がすでに受け付ける引数なので、コマンドの引数は変わらない。承認のマージで消えるのは `design/` のブランチだけである。スプリントブランチは承認した head と同じコミットを指したまま残り、反映が成り立つ。

```mermaid
graph TD
    A[push<br/>同じコミットを sprint/x と<br/>design/sprint/x へ] --> B[PR を作る<br/>head は design/sprint/x]
    B --> C[承認のマージ]
    C --> D[自動削除が<br/>design/sprint/x だけを消す]
    D --> E[design-sync が<br/>sprint/x へ反映する]
```

## 決定の記録

### 決定 1: 手順書の決まりと見分けを一致させるため、設計 PR のブランチ名を `design/<スプリントブランチ名>` にする

- 質問: 設計 PR のブランチ名をどう決めるか
- 選んだ案: `design/` の後ろにスプリントブランチ名をそのまま付ける（例: `sprint/p9-lgatefix1-r2` なら `design/sprint/p9-lgatefix1-r2`）
- 理由: 手順書が決めた接頭辞 `design/` を守り、名前からどのスプリントの設計 PR かが読める。スプリントブランチ名は作業場所から決まるので、新しい設定も記録も必要ない
- 採らなかった案: `design/<課題の番号の並び>` にする（同じ課題を別のスプリントで設計し直すと名前がぶつかり、スプリントブランチとの対応も名前から読めない）
- 採らなかった案: スプリントブランチ名の接頭辞（`sprint/`）を `design/` に置き換える（接頭辞の無いブランチ名や別の接頭辞のブランチ名で規則が決まらない）
- 代償: ブランチ名が長くなる。`design` という名前のブランチがリモートにあると、`design/...` を作れない（git の git ref の名前の制約）。そのときは push が拒まれ、既存の `fix-push` の経路で止まる
- 根拠: Value 3「判断の要らない手順（待ち・集計・検査・記録・整形・起動の組み立て）は仕組みが進めるので、結果が実行ごとにばらつかない」（MVV バージョン 11）

### 決定 2: 反映の送り先を残すため、push は同じコミットをスプリントブランチと設計 PR のブランチの 2 つへ送る

- 質問: 設計 PR のブランチを分けたとき、リモートのスプリントブランチをどう保つか
- 選んだ案: 設計 PR の head へ書き足す 7 つのテンプレート（「今の姿」の表の `design`・`document-review`・`design-detail`・`implementation-plan`・`document-rebuild`・`design-pr-review`・`docs-ci`）の push のステップは、同じコミットを 2 つの git ref へ 1 回で送る。形は `git push --atomic -- <remote> HEAD:refs/heads/{{branch}} HEAD:refs/heads/{{pr_branch}}` である。push が届いたかの確かめ（`probe`）は 2 つの git ref の両方を見る。`{{pr_branch}}` が `{{branch}}` と同じモードでは、今と同じ 1 つの git ref だけを送る
- 理由: 承認した文書の反映は、リモートのスプリントブランチの先頭から手元の HEAD までに 1 コミットまでしか送らない（`outgoing_errors`）。スプリントブランチを設計 PR と同じコミットに保てば、反映は今の規則のまま成り立つ。反映の側は変えずに済む。`--atomic` にすると、片方だけが進んだ状態が残らない
- 範囲を 7 つにする理由: 7 つのどれか 1 つでもスプリントブランチだけへ送ると、設計 PR の head がスプリントブランチより遅れたまま後の工程へ進む。遅れた head を `review` の `--follow-base` が読むと、承認の対象が手元の先頭と食い違う。`document-review` は工程「設計」の `design` の直後にどのモードでも流れ、設計 PR を `{{branch}}` で引いてレビューするので、push とレビューの起動の両方を設計 PR のブランチへ向ける。`design-merge` は `light`・`operation`・`documentation` だけで流れるので含めない
- 採らなかった案: スプリントブランチは push せず、反映の側でリモートに無いスプリントブランチを作る（反映が送るコミットの数の制約を緩める必要がある。承認した文書だけを送るという反映の安全の決まりを変えることになる）
- 採らなかった案: 承認のマージの前に自動削除を一時的に外す（リポジトリの設定を変えることになり、要求仕様の「対象範囲」の外である）
- 代償: cross-review の直す担当が設計 PR のブランチへ直接 push した直後は、リモートのスプリントブランチが設計 PR のブランチより 1 コミット以上遅れる。各テンプレートの最後の push のステップが 2 つの git ref をそろえる。そのため、承認ゲートへ着く時点では同じコミットになる
- 根拠: Value 7「不具合は、現象が出た場所ではなく根本原因の場所で直され、形を変えて戻ってこない」（MVV バージョン 11）

### 決定 3: 範囲の外のモードの振る舞いを変えないよう、PR のブランチ名をモードから決める

- 質問: `design/` のブランチをどのモードで使うか
- 選んだ案: 工程の入力のモードが `standard`・`legacy-refactor` のときだけ `{{pr_branch}}` を `design/<スプリントブランチ名>` にする。ほかのモードでは `{{branch}}` と同じ値にし、プランの動きは今と変わらない
- 理由: 要求仕様は `light`・`operation`・`documentation` の設計 PR を範囲の外にしている（承認した文書の反映を持たず、現象も起きていない）。値を 1 つの差し込みに集め、モードで値だけを変えれば、ステップの定義はモードで分かれない
- 採らなかった案: すべてのモードで `design/` のブランチを使う（手順書の決まりにはより近いが、範囲の外のモードの PR の head とマージの後の動きが変わる）
- 受け入れ条件と確かめの範囲: 受け入れ条件 1 とテスト設計の 1・2 の行は、`standard` と `legacy-refactor` の両方を対象にする。要求仕様の「対象範囲」が 2 つのモードを含み、2 つのモードは工程「設計」から「ドキュメントレビュー」までで同じ工程とテンプレートを流すためである（[contracts/workflow/modes](../../plugins/ndf/contracts/workflow/modes) の `standard.json`・`legacy-refactor.json`）。値を決めるのはモードの一覧（`SPLIT_DESIGN_MODES`）だけなので、片方のモードを一覧から落とすとテストが落ちる形で縛る。手動確認は、それぞれのモードの最初のスプリントで行う
- 代償: `light` などでは、設計 PR の head が手順書の決まり（`design/` で始める）と違うまま残る。そのモードの扱いは別の課題で決める
- 根拠: Value 4「テストのコマンド・起点のブランチ・配布の手段・言語・ランタイム・課題の置き場が違っても、設定か引数を渡せば同じ工程が使える」（MVV バージョン 11）

### 決定 4: 承認待ちのスプリントを作り直させないよう、移行の処理を足さない

- 質問: スプリントブランチを head にした設計 PR が承認待ちのまま、この変更が届いたときにどうするか（要求仕様の「未決」）
- 選んだ案: 移行の処理を足さない。すでに開いている設計 PR は、そのまま今の回避（マージコミットからスプリントブランチを作り直して `ndf progress retry`）で進める。新しい設計 PR から `design/` のブランチで作る
- 理由: 対象は、変更が届いた時点で承認待ちのスプリントだけである。回避の手順も分かっている。移行のための処理は、その一時的な状態のためだけに残り続ける
- 二重の PR について: 設計のプランの `pr` のステップは、`gh pr list --head <ブランチ>` で開いた PR を探し、あれば作らない。この設計では探すブランチが `{{pr_branch}}`（`design/...`）になるので、head がスプリントブランチの古い PR は見つからない。そのため、古い PR が開いたまま `pr` のステップが流れると、新しい PR がもう 1 つ作られる。`standard`・`legacy-refactor` では、`pr` のステップは工程「設計」にだけあり、承認ゲートは後の工程「ドキュメントレビュー」にある。承認待ちのスプリントで `pr` のステップが流れるのは、conductor が工程「設計」をやり直したときだけである。承認待ちのスプリントで conductor がすることは、次のとおりである。どちらにも当たらないときは、上の「選んだ案」のとおり今の回避で進める

  | 起きること | conductor がすること |
  | --- | --- |
  | 工程「設計」をやり直す | 先に古い PR を閉じる |
  | 古い PR を読むステップ（`{{pr_branch}}` で PR を引くステップ）が PR を見つけられずに止まる | 古い PR を閉じて、工程「設計」から流し直す |

- 採らなかった案: 開いている設計 PR を閉じて `design/` のブランチで作り直すコマンドを足す（一時的な状態のためだけの処理で、使い終わると残る）
- 採らなかった案: `pr` のステップが、`{{pr_branch}}` に加えてスプリントブランチの PR も探す（二重は防げるが、古い形の PR を扱う互換の分岐が残り続ける）
- 代償: 変更が届いた時点で承認待ちのスプリントでは、conductor が今の回避を 1 回行う。工程「設計」をやり直すときは、古い PR を閉じる手順も 1 回行う
- 根拠: Value 4「普及のフェーズに入るまで、後方互換は求めない」（MVV バージョン 11）

### 決定 5: 作成・レビュー・反映で同じマージ先を使うよう、分けた設計 PR の base はスプリントの PR のマージ先のまま照合する

- 質問: 設計 PR の head を `design/<スプリントブランチ名>` に分けたとき、PR を作るとき・レビューするとき・反映の前に確かめるときに、どのマージ先を使うか。ブランチ戦略の `sprint.doc_prs` が `sprint` の利用先では、PR の種類 `doc` と `sprint` のマージ先が違う
- 選んだ案: 3 つの場面で、同じ PR の種類 `sprint` のマージ先を使う
  - 作成: 分けた設計 PR の base は、今と同じく PR の種類 `sprint` のマージ先（`{{base}}`）にする
  - レビュー: PR の今の base を読む（`--follow-base`）ので、作成時の base がそのまま使われる
  - 反映の確かめ（`units_sync._check_merged`）: PR の head が `design/<スプリントブランチ名>` のときも、PR の種類 `sprint` のマージ先と照合する。head がスプリントブランチのときと同じである。`design/` で始まる名前は、決定 1 の規則で 1 か所から求める
- 理由: この PR は、スプリントブランチの代わりに head を分けただけの「スプリントの設計 PR」である。スプリントの PR と同じマージ先で作り、照合するのが一貫する。ほかの組み合わせは `doc_prs` が `sprint` の利用先で壊れる
  - 今の `_check_merged` は、head がスプリントブランチでない設計 PR を、PR の種類 `doc` のマージ先と照合する
  - head だけを変えて作成時の base を今のままにすると、作成時の base（ベースブランチ）と照合の値（スプリントブランチ）が食い違う。反映が断られる
  - 作成時の base を `doc` のマージ先（スプリントブランチ）にすると、決定 2 の push で head と base が同じコミットを指す。差分の無い PR になって作れない
- 採らなかった案: 作成時の base を PR の種類 `doc` のマージ先にする（`doc_prs` が `sprint` の利用先で、head と base が同じコミットになり PR を作れない）
- 採らなかった案: `_check_merged` を変えず、head だけを変える（`doc_prs` が `sprint` の利用先で反映が断られる）
- 代償: `doc_prs` が `sprint` の利用先でも、スプリントの設計 PR はベースブランチへ向く。これは今の振る舞いと同じである
- 根拠: Value 4「テストのコマンド・起点のブランチ・配布の手段・言語・ランタイム・課題の置き場が違っても、設定か引数を渡せば同じ工程が使える」（MVV バージョン 11）

### 決定 6: 承認の前の確認が設計 PR を取り違えないよう、工程が持つ設計 PR の番号を `--pr` で渡す

- 質問: 設計 PR のブランチを分けた後、承認の前の確認（ステップ `design-reading`）はどの PR を読むか
- 選んだ案: 工程「ドキュメントレビュー」が入力に持つ設計 PR の番号（`design_pr`）を、承認の前の確認の起動に `--pr <番号>` として足す。足すのは、承認の前の確認のステップの引数を組む [folding.py](../../plugins/ndf/src/ndf/progress/folding.py) の `reading_run` である。`--gate design` で、工程の入力に `design_pr` があるときだけ足す。`reading_run` は最初の起動にも `ndf progress retry` の起動にも通るので、どちらも同じ PR を読む
- 理由: 工程が記録した番号から PR を決めれば、ブランチ名に依らずに同じ PR を読める。作成・レビュー・反映（決定 5）と同じ考え方である。今の形のままでは、分けた設計 PR を読めない
  - 今の承認の前の確認は `--pr` なしで起動する
  - 確認の処理（[gate.py](../../plugins/ndf/src/ndf/domains/docrebuild/gate.py) の `fix_head` ）は、`--gate design` では作業場所のチェックアウト中のブランチから PR を探す
  - 作業場所はスプリントブランチにいる。設計 PR の head を `design/...` に分けると、確認の処理は設計 PR が見つからずに止まるか、スプリントブランチを head にする別の PR を誤って対象にする
- 採らなかった案: `fix_head` が `design/<スプリントブランチ名>` のブランチから PR を探す（決定 1 の規則を確認の処理にも持たせることになり、ブランチ名の規則が 2 か所に分かれる）
- 代償: 工程の入力に整数の `design_pr` が無いとき（`--gate design` 以外の確認と、入力の値が誤っているとき）は `--pr` を足さず、今と同じくチェックアウト中のブランチから PR を探す。`light` などで設計 PR を持つ工程も、入力に `design_pr` があれば `--pr` が付く。これらのモードでは設計 PR の head がスプリントブランチのままなので（決定 3）、どちらの探し方でも同じ PR を読む
- 根拠: Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」（MVV バージョン 11）

### 決定 7: 承認の前の確認が直しを送るときも、同じコミットをスプリントブランチと設計 PR のブランチの 2 つへ送る

- 質問: 承認の前の確認が読み手役の指摘で文書を直して push するとき、どの git ref を進めるか。対象の経路は次の 2 つである
  - `push_fixed`: 確認が欠けなく終わったときに、直した文書をコミットして push する、今もある経路
  - 同じスプリントの #5392 で足す経路: 読み手役の記録が足りない（欠け）と分かって確認が止まる前に、直した文書をコミットして push する
- 選んだ案: 確認の push（[gate.py](../../plugins/ndf/src/ndf/domains/docrebuild/gate.py) の `_push_head` ）は、次の 3 つがすべて当たるときだけ、2 つのブランチの両方へ 1 回で送る。どれかが外れれば、今と同じく PR の head のブランチ（`run.pr.head_ref`）だけへ送る
  1. 確認が工程から起動され、工程の入力にスプリントブランチ（`branch`）と設計 PR の番号（`design_pr`）がある
  2. 確認が読む PR の番号が `design_pr` と同じで、作業場所のチェックアウト中のブランチが `branch` と同じ
  3. PR の head のブランチが、決定 1 の規則で `branch` から求めた名前（`design/<スプリントブランチ名>`）と同じ

  送る形は次のとおりで、決定 2 の設計のプランの push と同じである。拒まれたときは今と同じく `precondition` で止まる

  ```text
  git push --atomic -- <remote> <コミット>:refs/heads/<branch> <コミット>:refs/heads/<設計 PR のブランチ>
  ```

- 理由: 確認の push で 2 つをそろえれば、スプリントブランチの遅れが生まれず、同じスプリントの #4987 の前提（再レビューの後に手元の先頭が変わらなければ、最後の push は `git push` を打たない）が成り立つ。今の形のままでは遅れが生まれる
  - 今の `_push_head` は PR の head のブランチだけを進める
  - 決定 6 で確認が分けた設計 PR を読むと、確認の直しは設計 PR のブランチだけに届く。スプリントブランチが 1 コミット遅れる
  - この遅れは、後に続く設計のプランの最後の push がそろえることになる
  - #4987 の設計は「再レビューの後に手元の先頭が変わらなければ、最後の push は `git push` を打たない」としている。この遅れがあると最後の push が毎回打たれ、CLI の起動が 1 回増える
- 採らなかった案: 遅れを残し、後の設計のプランの push にそろえさせる（読み手役が直すたびに `git push` が 1 回増え、#4987 の「最後の push を打たない」が成り立たない）
- 採らなかった案: チェックアウト中のブランチと PR の head のブランチの名前が違えば両方へ送る。`--pr` を指定した単発の起動や、別の作業ブランチからの起動でも、利用者が更新先に指定していないブランチへ直しが送られる
- 代償: 確認の push が、スプリントブランチの側の拒否でも止まる。そのときの扱いは今の push の拒否と同じである。3 つの条件が当たらない起動では、今と同じくスプリントブランチが遅れうるが、それは工程の外の起動に限られる
- 根拠: Value 2「利用者が払う費用（LLM の token・API の利用料・CI の時間・マシンの資源）が小さい」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く（NDF の工程の動き）
- **プロジェクトごとに違うもの**: 無し。自動削除の設定がどちらでも同じに動く
- **当たるモード**: `standard`・`legacy-refactor`

壊れうる箇所と扱い:

- レビューの起動の `--follow-base` は、起動時に対象 PR の head が「レビューするブランチの先頭」と同じかを確かめる。設計 PR のブランチとスプリントブランチが同じコミットを指す限り成り立つ。ただし、どちらのブランチを比べているかは未確認である（下の「未確認のまま残ること」）
- 同じスプリントの #4987（[issue-4987-design.md](../4987/design.md) ）は、テンプレート `design-pr-review` のステップの順を変え、push のステップを増やす。増えた push のステップも共通の `push` を使う。そのため、この設計の 2 つの git ref への push がそのまま当たる。2 つの課題は同じテンプレートのファイルを触るので、実装は 1 本ずつ流れる
- 承認ゲートの承認は PR の番号と head の SHA に結び付く。結び付けているのは [gate/asking.py](../../plugins/ndf/src/ndf/progress/gate/asking.py) の `Target` である。ブランチ名は結び付きに使わないので、受け入れ条件 5 の振る舞いは変わらない

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | `standard` と `legacy-refactor` の工程から組んだ設計のプランで、`pr` のステップの `--head` と PR を読むステップの値が `design/<スプリントブランチ名>` になり、スプリントブランチ名と違う | `{{pr_branch}}` をスプリントブランチ名のままにすると落ちる |
| 2 | `standard` と `legacy-refactor` の 7 つのテンプレートの push のステップが、同じコミットをスプリントブランチと設計 PR のブランチの両方へ送る（2 つの git ref の push の引数） | スプリントブランチへの git ref を外すと落ちる |
| 3 | リモートのスプリントブランチが承認した head を指し、設計 PR のブランチが消えた状態で、承認した文書の反映が成功する | 反映が設計 PR のブランチを読むように壊すと落ちる |
| 4 | 受け入れ条件 2 と 3 の行のテストが兼ねる。受け入れ条件 4 は「自動削除が有効なリポジトリでも、2 と 3 が成り立つ」ことである。2 の行は、スプリントブランチを設計 PR のブランチと別の git ref として送ることを確かめる。自動削除が消すのは PR の head のブランチだけなので、これでスプリントブランチが残る。3 の行は、自動削除の後の状態（設計 PR のブランチが無く、スプリントブランチが残る）から反映を流す。別のテストを足すと、同じ契約を 2 か所で確かめることになる | — |
| 決定 5 | `sprint.doc_prs` が `base` と `sprint` の 2 つの設定で、分けた設計 PR を作るステップの `--base` が PR の種類 `sprint` のマージ先になり、head が `design/<スプリントブランチ名>` でマージ済みの PR の反映の確かめが、その base で通る | `_check_merged` が分けた設計 PR を `doc` のマージ先と照合するように戻すと、`doc_prs` が `sprint` の場合で落ちる |
| 決定 6 | `standard` の工程「ドキュメントレビュー」で、作業場所がスプリントブランチにいて設計 PR の head が `design/<スプリントブランチ名>` のとき、承認の前の確認の最初の起動と `ndf progress retry` の起動の両方が `--pr <design_pr>` を持ち、その設計 PR を読む。スプリントブランチを head にする別の PR が開いていても、そちらを読まない | `reading_run` が `--pr` を足さない・retry の経路で足さないと落ちる |
| 決定 7 | 作業場所がスプリントブランチにいて設計 PR の head が `design/<スプリントブランチ名>` のとき、承認の前の確認が直しを push すると、2 つのリモートの git ref が同じコミットを指す。その後の設計のプランの最後の push は、`probe` で済んで `git push` を打たない。2 つが同じブランチのモードでは、push の引数が今と同じ 1 つの git ref である | `_push_head` が PR の head のブランチだけを送ると落ちる |
| 決定 7（条件の外） | `--pr` を指定した単発の起動（工程の入力が無い）と、`branch` と違うブランチをチェックアウトした作業場所からの起動では、確認の push が PR の head のブランチだけへ送る。PR の head のブランチが `design/<branch>` と違うときも 1 つだけを送る | 名前が違うだけで両方へ送ると落ちる |
| 5 | 承認の後に設計 PR のブランチへ push すると、承認待ちへ戻る（既存のテスト `test_a_push_after_the_approval_sends_the_gate_back_to_waiting`） | 承認の結び付きをブランチ名に変えると落ちる |
| 範囲の外のモード | `light` の工程から組んだ設計のプランの push と `pr` のステップの値が、変更の前と同じ | `light` でも `design/` を付けると落ちる |

詳細設計: [issue-4912-design-detail.md](design-detail.md) 。新設する関数が 6 つと型が 1 つあり、`review_launch` のシグネチャを変えるので別ファイルにした。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4912 | 実装する | — | `plugins/ndf/src/ndf/progress/units_sync.py`、`plugins/ndf/contracts/templates/parts/steps.json`、`plugins/ndf/contracts/templates/design.json`、`plugins/ndf/contracts/templates/document-review.json`、`plugins/ndf/contracts/templates/design-pr-review.json`、`plugins/ndf/contracts/templates/docs-ci.json`、`plugins/ndf/contracts/templates/design-detail.json`、`plugins/ndf/contracts/templates/implementation-plan.json`、`plugins/ndf/contracts/templates/document-rebuild.json`、`plugins/ndf/contracts/templates/close.json`、`plugins/ndf/contracts/templates/fix.json`、`plugins/ndf/contracts/templates/impl.json`、`plugins/ndf/contracts/templates/plan-to-spec.json`、`plugins/ndf/contracts/templates/check.json`、`plugins/ndf/contracts/templates/merge.json`、`plugins/ndf/contracts/templates/design-merge.json`、`plugins/ndf/contracts/templates/params.json`、`plugins/ndf/src/ndf/core/branch_strategy.py`、`plugins/ndf/src/ndf/core/route/__init__.py`、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/folding.py`、`plugins/ndf/src/ndf/domains/docrebuild/gate.py`、`plugins/ndf/src/ndf/core/route/launch_scripts.py`、`plugins/ndf/tests/progress/test_sprint_templates.py`、`plugins/ndf/tests/progress/test_design_pr_branch.py` |

触るファイルは、何のために触るかで次の群に分かれる（中身は詳細設計のモジュールマップにある）。

- **名前の規則と差し込みの値**: `branch_strategy.py` に設計 PR のブランチ名の規則（決定 1）を置く。`invoke.py` と `route/__init__.py` は、モードとテンプレートから `{{pr_branch}}` と送り先のブランチの並びを決める（決定 3）。`params.json` はこの 2 つの差し込みを定義する
- **設計 PR へ書き足すプランの push**: `parts/steps.json` に 2 つの git ref へ送る共通のステップを足す。`design.json`・`document-review.json`・`design-detail.json`・`implementation-plan.json`・`document-rebuild.json`・`design-pr-review.json`・`docs-ci.json` の 7 つの push をそのステップに替える（決定 2）
- **PR を読む共通のステップを使うプラン**: `parts/steps.json` の PR を作る・CI を待つ・衝突を読むステップは、ブランチを `{{pr_branch}}` から読むように変える。この共通のステップは実装などのプランも使う。そのため、`close.json`・`fix.json`・`impl.json`・`plan-to-spec.json`・`check.json`・`merge.json`・`design-merge.json` には差し込み `pr_branch` の定義を足すだけにする。これらのプランでは値がスプリントブランチ名と同じになるので、振る舞いは変わらない（決定 3 の「ほかのモードは変えない」と同じく、今の動きを保つ）
- **レビューの起動**: `launch_scripts.py` の `review_launch` に、レビューするブランチを受ける引数を足す。`route/__init__.py` は、`design`・`document-review`・`design-pr-review` のレビューの起動にその引数を渡す
- **反映と承認の前の確認**: `units_sync.py` は反映の確かめ（決定 5）、`folding.py` は確認へ渡す PR の番号（決定 6）、`gate.py` は確認の push（決定 7）を変える
- **テスト**: `test_sprint_templates.py` と `test_design_pr_branch.py` が、上の振る舞いを確かめる

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| `--follow-base` の比べるブランチ | cross-review の `--follow-base` が「レビューするブランチの先頭」として手元の HEAD とリモートのどのブランチを比べるかを、コードで確かめていない。詳細設計で cross-review の起動の確かめを読み、設計 PR のブランチを比べる形になっているかを決める |
| 共通の `push` のステップの利用先 | 共通の `push` は、決定 2 の 7 つのテンプレートのほかに実装のプランも使う。差し込み `{{pr_branch}}` を持たないテンプレートで 2 つ目の git ref を送らないことを、詳細設計で共通のステップの定義の分け方として決める |

## この文書で使う語

この文書では、次の語をこの意味で使う。

| 語 | 意味 |
| --- | --- |
| スプリントブランチ | スプリントの作業場所（worktree）が今いるブランチ。テンプレートの差し込み `{{branch}}` の値 |
| 設計 PR のブランチ | 設計 PR の head のブランチ。この設計では `standard`・`legacy-refactor` で `design/<スプリントブランチ名>` にする |
| 自動削除 | リポジトリの設定「Automatically delete head branches」（API の `delete_branch_on_merge`）。マージした PR の head のブランチを GitHub が消す |
| 承認した文書の反映 | 工程「ドキュメントレビュー」のステップ `design-sync`（`ndf progress units sync`）。承認した head の文書を、スプリントブランチへ 1 つのコミットとして送る（[units_sync.py](../../plugins/ndf/src/ndf/progress/units_sync.py)） |
| PR の種類とマージ先 | ブランチ戦略（`.ndf/project.json` の設定）が PR の種類ごとに決めるマージ先。`sprint` はスプリントの PR、`doc` は設計 PR と確定仕様化の PR、`release` は版上げの PR（[branch_strategy.py](../../plugins/ndf/src/ndf/core/branch_strategy.py) の `pr_target`） |
| conductor | スプリントの工程を `ndf progress next` などで進める、進行役の AI |
| プラン | 工程のステップが流す手順の並び。[contracts/templates](../../plugins/ndf/contracts/templates) のテンプレートに値を差し込んで組む |
| 差し込み | テンプレートの `{{名前}}` の箇所。プランを組むときに、工程の入力や作業場所から決めた値で置き換える |
| cross-review・直す担当 | 複数の AI にレビューさせ、指摘を修正担当の AI（直す担当）に直させる仕組み（`ndf cross-review run`） |
| モード | スプリントの進め方の種類（`standard`・`legacy-refactor`・`light`・`operation`・`documentation`）。どの工程とステップを通るかがモードで決まる |
| MVV・Value <番号> | このリポジトリのプロジェクト MVV（[.ndf/mvv.md](../../.ndf/mvv.md)。Mission・Vision・Value をまとめた判断の基準）の「Value」の節の <番号> 番目の項目。1 つの項目は複数の箇条を持ち、根拠にはその中の該当する箇条を引く。決定 3 と決定 4 が引く Value 4 の 2 つの文は、同じ項目の別の箇条で、どちらも正しい |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べない | ブランチ名の付け方は NDF の手順書の取り決めで、外部の標準が形を決めない |
| 主要な製品 | 調べる | マージした PR の head のブランチを消す GitHub の設定の振る舞いが、この不具合の引き金である |
| ライブラリとサービス | 調べない | 既存のテンプレートの差し込みを 1 つ足す変更で、使えるライブラリが入る余地が無い |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | GitHub の「Automatically delete head branches」 | リポジトリの設定で有効にすると、マージした PR の head のブランチを自動で消す。フォークからの PR はフォーク側の設定を見る。保護ルールはブランチの削除を止められる | 消えるのは PR の head のブランチだけなので、head をスプリントブランチと分ければスプリントブランチは残る（決定 2）。保護ルールに頼る案は、利用者のリポジトリの設定を変えるので採らない | https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-the-automatic-deletion-of-branches （2026-12-07、Web 検索の要約で確かめた） |

調べた量: 候補 1 件・取得の試み 1 回。
