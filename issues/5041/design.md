# CI の待ち: プランを組んだ後に必須のチェックの設定が変わっても、PR の CI が作らなくなったチェックを待って止まらない（#5041）

これまでプランの CI の待ちは、組んだ時点の設定にある必須のチェックの並びを待ち、後のマージ先のマージで設定から外れたチェックを待ち続けて `missing` で止まっていた。この設計では、プランは並びの代わりに並びを持つ設定のキーを渡し、`ndf ci watch` は読んでいる PR の HEAD のコミットの設定からそのキーの並びを読んで待つ。プランを組む時点では、キーに並びがあることだけを確かめる。採らなかった案は「決定の記録」に、外部の調査を省いた理由は末尾にある。

この文書で使う語:

- **ユニット**: 実装の工程が、スプリントの作業を分けた単位。ユニットごとにブランチと PR を作り、スプリントブランチへマージする
- **プラン**: `ndf progress` が工程ごとに組んで流す、決まったステップの並び（設計・実装・PR の作成・CI の待ちなど）。工程に入ったときに 1 度だけ組む
- **差し込み**: プランのテンプレートの `{{名前}}` の所。`ndf progress` がプランを組むときに、設定などから値を埋める
- **CI の待ち**: プランのステップ `ci`・`ci-before-review`。`ndf ci watch` で PR の必須のチェックが終わるまで待ち、通ったか落ちたかを返す

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5041-requirements.md](./issue-5041-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

必須のチェックの並びは、工程に入ったときに 1 度だけ設定から読み込まれ、プランの引数に固定される。その後、プランはマージ先をマージして PR を作り、CI の待ちに着く。

```mermaid
graph TD
    A["ndf progress: プランを組む<br/>設定の ci.required_checks を読み込む<br/>★ 変える所"] --> B["プランの引数に固定<br/>--required=X --required=…"]
    B --> C["base-merge: マージ先をマージ<br/>（設定から X が外れることがある）"]
    C --> D["PR の HEAD の CI は X を作らない"]
    D --> E["ndf ci watch が X を待つ → missing"]
```

並びを読み込む箇所は 4 つある。次のコマンドで確かめた。

```bash
git grep -n "{{required}}" plugins/ndf/contracts/templates
git grep -n '"required"' plugins/ndf/src/ndf/progress plugins/ndf/src/ndf/domains/docrebuild
```

| 箇所 | 読み込む設定のキー | 場所 |
| --- | --- | --- |
| 設計・実装などのプランの CI の待ち（`ci`・`ci-before-review`） | `ci.required_checks` | `plugins/ndf/contracts/templates/parts/steps.json` の `ci`、`plugins/ndf/src/ndf/progress/invoke.py` の `FILL_SOURCES`・`PROJECT_KEYS` |
| ユニットの実装のプランの CI の待ち | `workflow.unit_required_checks`（無ければ `ci.required_checks`） | `plugins/ndf/src/ndf/progress/units_read.py` の `unit_ci`、`units_invoke.py` の差し込みの上書き |
| 設計 PR の CI の待ち（ドキュメントレビュー） | `ci.required_checks` | `plugins/ndf/contracts/templates/docs-ci.json` |
| ドキュメント再構成の CI の待ち | `ci.required_checks` | `plugins/ndf/src/ndf/domains/docrebuild/cli.py` の `_ci_watch` |

**根本原因**: 必須のチェックの並びの正は PR の HEAD の設定である（要求の前提 1）。プランは、組んだ時点の作業場所の設定から並びを読み込んで固定する。そのため、組んだ後のマージ先のマージで設定が変わると、CI の待ちが待つ並びと PR の CI が作るチェックが食い違う。

## 文脈と制約

- 必須のチェックが本当に現れないときは、今と同じく `missing`（停止理由 `precondition`）を返し、無いチェックの名前を結果に載せる（受け入れ条件 4）
- 後続のジョブのチェックがまだ作られていない間は、今と同じく待つ（受け入れ条件 3）
- ユニットの実装のプランは、設定の `workflow.unit_required_checks` があればそちらを待つ（今の振る舞い）。並びが空なら CI の待ちを持たない（今の振る舞い）
- 設定に必須のチェックの並びが無いリポジトリでは、今と同じくプランを組む時点で止まる
- 手で `ndf ci watch --required <名前>` を打つ使い方（`merged` の手順など）は残す
- 衝突した PR の `missing` は #4604 の設計が扱う。この設計は扱わない

## 解き方の全体像

この設計では、CI の待ちが待つ並びを、待っているコミットの設定から読む。プランは並びの代わりに設定のキーを渡し、プランを組む時点ではキーに並びがあることだけを確かめる。

```mermaid
graph TD
    A["ndf progress: プランを組む<br/>キーに並びがあるかだけ確かめる"] --> B["プランの引数<br/>--required-key=ci.required_checks"]
    B --> C["base-merge → PR → CI"]
    C --> D["ndf ci watch<br/>読むコミットの .ndf/project.json から<br/>キーの並びを読む"]
    D --> E["その並びを待つ（HEAD が動けば読み直す）"]
```

この設計では、次のように変える。

- この設計では、`ndf ci watch` は、必須のチェックを `--required`（名前の並び）か `--required-key`（設定のキー）のどちらか一方で受ける。`--required-key` を受けたら、チェックを読むコミットの `.ndf/project.json` を GitHub から読み、そのキーの並びを待つ
- この設計では、待つ間に PR の HEAD が動いたら、新しいコミットの設定を読み直す。push の直後は、GitHub の PR がまだ前のコミットを指していることがある。これまでも `HeadReader` は、PR の HEAD が手元で push したコミットに追いつくのを待っていた。この設計では、追いついた時点も HEAD が動いたときに数え、そのコミットの設定を読む
- この設計では、キーに並びが無いコミットを読んだら、待たずに停止理由 `precondition` で止まる。説明には、キーと読んだコミットを書く
- 手で名前を渡す呼び出しは、これまでと同じく `--required` と `--test` の名前をそのまま使い、設定を読まない
- この設計では、`--required-key` と `--test` を一緒に渡すと、PR を読む前に引数の誤り（`invalid`）で止まる
- この設計では、プランの差し込み `required`（並び）は使われなくなるので消し、差し込み `required_key`（キー）に置き換える。テンプレートの `--test={{tests}}` と差し込み `tests` も、`--required-key` と組めないので消す
- `--required-key` で待つときに、テストを走らせるチェックの名前を、必須のチェックの並びと同じコミットの設定とワークフローから決める。必須のチェックの並びとテストのチェックの名前に、別のコミットの値を混ぜないためである。決める処理は、この設計では足さない。#4605 の設計（ https://github.com/devbasex/ai-plugins/issues/4605 ）が足す

この設計だけが入り、#4605 がまだ入っていない間も、テストの落ちの読み方はこれまでと変わらない。これまでも差し込み `tests` を埋める所が無く、プランの CI の待ちには `--test` が 1 つも渡っていなかった（#4605 の設計書の「今の姿」）。そのため、テストのチェックの落ちは、これまでと同じくテスト以外の落ち（`check_failed`）と読まれる。#4605 の単位は、同じスプリントの中で、この設計の単位の後にマージする（実装計画の「レビューの単位」）。

## 決定の記録

### 決定 1: 待つ並びを PR の HEAD の設定とそろえるため、プランは設定のキーを渡し、`ndf ci watch` が待つコミットの設定から並びを読む

- 質問: プランを組んだ後に必須のチェックの設定が変わったとき、CI の待ちが待つ並びをどこで決めるか
- 選んだ案: プランの CI の待ちに `--required-key=<キー>` を渡す。`ndf ci watch` は、チェックを読むコミットの `.ndf/project.json` からそのキーの並びを読む。キーは差し込み `required_key` で渡す。ユニットの実装のプランでは、`unit_ci` が選んだキー（`workflow.unit_required_checks` か `ci.required_checks`）で上書きする
- 理由: 並びの正は PR の HEAD の設定で、HEAD の設定とワークフローは同じコミットで揃って変わる（要求の前提 1）。待っているコミットから読めば、マージ先のマージで外れたチェックも加わったチェックも、そのコミットの CI と同じ並びになる。キーを渡せば、ユニットのように使う設定のキーが違うプランも同じ形で扱える
- テストのチェックの名前も同じコミットから決める理由: 並びだけを HEAD から読み、テストのチェックの名前はプランを組んだ時点の値のまま渡す場合を考える。マージ先の取り込みで必須のテストのジョブが改名されると、新しい名前は待てても、そのテストの落ちを `check_failed` と読み、テストの修正の経路へ進まない
- 採らなかった案: `ndf ci watch` が `--required` の並びを受けたまま、HEAD の設定の `ci.required_checks` があればそちらで置き換える。この案では、ユニットが待つ `workflow.unit_required_checks` を `ci.required_checks` で置き換えてしまう。手で並びを渡した呼び出しも、黙って置き換わる
- 採らなかった案: マージ先をマージした後に、`ndf progress` がプランの差し込みを組み直す。組み直した後にも、CI の待ちが衝突を返すと、ステップ `base-sync` がマージ先の変更を作業ブランチへ取り込み、設定が変わりうる。そのため、待ちの直前の値と一致する保証にならない。プランの組み直しの仕組みも足すことになる
- 採らなかった案: `missing` で止まった後に、差し込みを組み直して工程を自動で実行し直す。止まってから直す形で、止まりと実行し直しの時間が毎回残る
- 代償: `ndf ci watch` に引数 `--required-key` が増え、`--required` は「どちらか一方」の引数になる。要求仕様書の「影響」の表は、引数を変えないと見積もっていた。CI の待ちのたびに設定を読む GitHub の呼び出しが、コミットごとに 1 回増える
- 根拠: Value 3・Value 7（MVV バージョン 11）。Value 3「同じ手順は毎回同じ結果になる」は、待ちのような判断の必要ない手順の結果が実行ごとにばらつかないことを求める。いつプランを組んだかによって待つチェックが変わらないよう、待っているコミットの設定から読む。Value 7「不具合が根本原因から直される」は、現象の出た場所ではなく根本原因の場所で直すと定める。原因は並びをプランを組んだ時点に固定することにあるので、止まった後に組み直すのではなく、並びを読む時点を変える

### 決定 2: 並びの無い設定を今と同じ時点で知らせるため、プランを組む時点ではキーに並びがあることだけを確かめる

- 質問: 設定に必須のチェックの並びが無いリポジトリを、プランを組む時点で止めるか、CI の待ちで止めるか
- 選んだ案: 差し込み `required_key` を埋めるとき、作業場所の設定のそのキーに空でない並びがあれば埋める。無ければ、今の `required` と同じく足りない値として挙げ、プランを組まない
- 理由: 今は並びが無ければプランを組む時点で止まり、設定を直してから流せる。CI の待ちまで止まりを遅らせると、実装と PR の作成を済ませた後に止まる
- 採らなかった案: キーの既定値を置き、プランを組む時点では確かめない（並びの無いリポジトリが CI の待ちまで進み、作業の後に止まる）
- 代償: プランを組む時点と CI の待ちの時点の 2 回、同じキーを読む
- 根拠: Value 3・Value 13（MVV バージョン 11）。Value 3「同じ手順は毎回同じ結果になる」は、検査のような判断の必要ない手順を仕組みが進めると定める。設定の不足はプランを組む時点の検査で知らせる。Value 13「確かめたことだけが済んだとされる」は、確かめていないものを済んだとしないと定める。プランを組む時点で並びがあることを確かめてから組む

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。必須のチェックの設定を持つすべてのリポジトリのプランの CI の待ちに効く
- **プロジェクトごとに違うもの**: 設定で受ける（`ci.required_checks` と `workflow.unit_required_checks`。キーと形は変えない）
- **当たるモード**: CI の待ちを持つすべてのモード（`standard`・`light`・`legacy-refactor` など）と、ドキュメントレビュー・ドキュメント再構成の CI の待ち
- **公開インターフェース**: `ndf ci watch` に `--required-key` が増える。`--required` と `--test` を渡す今の打ち方はそのまま使える。`--test` は `--required-key` と組めない。結果 JSON の形は変わらない
- **壊れうる箇所**: `--required` を前提にしたプランのテンプレートの検査とテスト（差し込みの名前の一覧、`ndf ci watch` の引数のスキーマ）が変わる。プランのテンプレートの差し込みの名前 `required` を消すので、それを読むテストも直す
- **残る食い違い**: ユニットが使うキー（`workflow.unit_required_checks` の有無）は、ユニットを始めた時点で決まる。マージ先のマージで変わることはまれで、この設計の範囲に含めない。テストのチェックの名前は、並びと同じコミットから決める（上の「解き方の全体像」）
- **同じファイルを触る別の変更**: 同じスプリントのほかの 3 つの Issue が、次を変える。
  - #4604: `ci.py::NoChecks`・`ci.py::Watch`
  - #3594: `ci.py::latest`
  - #4605: `testing/declared.py`・`ci_cli.py::_watch`

  #4605 とは `ci_cli.py::_watch` が重なる。#4605 は、この設計の `--required-key` の経路にテストのチェックを決める処理を足すので、スプリントの計画でこの設計の後に置く

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス（GitHub Actions の必須のチェックを持つ） | `ci.required_checks` がある | プランの CI の待ちが PR の HEAD の設定の並びを待つ。並行するスプリントが CI の設定を変えても止まらない | 無し |
| モバイルアプリ（ユニットに別の必須のチェックを置くことがある） | `workflow.unit_required_checks` を置くことがある | ユニットの CI の待ちは、今と同じキーの並びを、待つコミットの設定から読む | 無し |
| 業務文書だけ（CI を持たないか、文書の検査だけ） | 必須のチェックが無いか少ない | 並びが無ければ、今と同じくプランを組む時点で知らせる（ユニットは CI の待ちを持たない） | 無し |

### このリポジトリだけの事情

- 無し（ai-plugins の `ci.required_checks` の値はこの設計の振る舞いに関わらない）

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | `--required-key=ci.required_checks` で、読むコミットの設定に X が無いとき、X のチェックが現れなくても、ほかの必須のチェックが通れば通ったと返す | 設定を読まずに渡した並びを待つ形に戻すと `missing` になり落ちる |
| 2 | 読むコミットの設定に Y が加わっているとき、Y のチェックが終わるまで待ち、Y が落ちれば落ちたと返す | 設定を読まずに渡した並びを待つ形に戻すと、Y を待たずに通ったと返し落ちる |
| 3 | 一覧のほかのチェックが動いている間に、必須のチェックがまだ作られていないときは `pending` で待つ | 設定を読んだ後に現れていないチェックを即座に `missing` とすると落ちる |
| 4 | 読むコミットの設定の並びのチェックが、一覧が終わっても現れないときは `missing`（`precondition`）を返し、結果の項目に無いチェックの名前が載る | 設定の並びに無いチェックを黙って外す（現れないものを待たない）と落ちる |
| 決定 1（HEAD が動いたとき） | 待つ間に PR の HEAD が新しいコミットへ動くと、新しいコミットの設定の並びで読む | コミットごとに読まず最初の設定を使い続けると落ちる |
| 決定 1（キーに並びが無い） | 読むコミットの設定にキーの並びが無ければ、待たずに `precondition` で止まり、説明にキーが書かれる | 並びが無いときに空の並びとして通ったと返すと落ちる |
| 決定 2 | 作業場所の設定に `ci.required_checks` が無いと、`ndf progress` がプランを組まずに足りない値として `required_key` を挙げる | 既定値で埋めて組むと落ちる |
| 決定 1（`--test` との組み合わせ） | `--required-key` と `--test` を一緒に渡すと、PR を読む前に `invalid` で止まる。`--required` と `--test` を渡す呼び出しは、設定を読まずに渡した名前で待つ | `--required-key` のときに `--test` を受けて使うと、別のコミットの名前が混ざり落ちる |
| 決定 1（テンプレート） | 組んだプランの CI の待ちの引数に `--test` が無い | テンプレートに `--test={{tests}}` を残すと、消した差し込み `tests` を参照してプランを組めず落ちる |
| ユニットのキー | `workflow.unit_required_checks` を持つ設定で組んだユニットのプランの CI の待ちが、`--required-key=workflow.unit_required_checks` を持つ | `ci.required_checks` のキーで組むと落ちる |

詳細設計: [issue-5041-design-detail.md](./issue-5041-design-detail.md) 。新設する関数が 2 つ以上あり、`HeadReader` の項目を変えるので、別ファイルにした。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5041 | 実装する | — | `plugins/ndf/src/ndf/ci_cli.py::_watch_parser`、`plugins/ndf/src/ndf/ci_cli.py::HeadReader`、`plugins/ndf/src/ndf/ci_cli.py::_watch`、`plugins/ndf/src/ndf/adapters/github.py::GitHub.file_at`（新設）、`plugins/ndf/contracts/templates/release.json`（差し込み `tests` を消すため）、`plugins/ndf/contracts/schemas/io/ci.args.schema.json`（生成し直す）、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/units_invoke.py::unit_run`、`plugins/ndf/src/ndf/domains/docrebuild/cli.py`、`plugins/ndf/contracts/templates/params.json`、`plugins/ndf/contracts/templates/parts/steps.json`、`plugins/ndf/contracts/templates/docs-ci.json`、`plugins/ndf/contracts/templates/` の `design.json`・`impl.json`・`check.json`・`close.json`・`fix.json`・`merge.json`・`plan-to-spec.json`（`params` の宣言）、`plugins/ndf/tests/adapters/test_ci_cli_watch_required_key.py`（新設）、`plugins/ndf/tests/progress/test_invoke_required_key.py`（新設） |

## 外部の調査

省く: 外部の判断が必要ない変更である。必須のチェックの並びをどのコミットの設定から読むかは、NDF の設定 `.ndf/project.json` の取り決めだけで決まる。設定のファイルは、既存の `GitHub.files_at` と同じ選択でコミットを指定して読む。そのために、`plugins/ndf/src/ndf/adapters/github.py` に `GitHub.file_at` を足す。`file_at` は、照会に失敗したら、`GitHub.aliased_partial` が返した元の `GitHubError` をそのまま上げる。`files_at` は失敗したコミットを SHA の集合で返し、元の誤りを捨てる。元の誤りを上げれば、GitHub が回復時刻を返した利用上限で、`ndf ci watch` が回復時刻（`retry_after`）付きの `infra_wait` を返せる（詳細設計書の「待つコミットの設定から並びを読む」）。
