# CI の待ち: マージ先と衝突した PR では、ほかのチェックが一覧にあっても「衝突」と返し、プランがマージ先をマージする経路へ進む（#4604）

CI の待ちはチェックの一覧が空のときだけ衝突を確かめていたため、マージ先の側でチェックを作るワークフローがあると、衝突した PR を `missing`（必須のチェックが無い）と読んで止まっていた。この設計では、衝突を確かめる監視を「チェックの一覧が空の間」から「必須のチェックが現れない間」へ広げ、一覧のチェックがすべて終わっても必須のチェックが現れないときにも PR の衝突を読む。監視は `ndf ci watch`・`ndf ci merge --required`・リリースのマージの待ちが共有する 1 つの部品である。そのため、この設計の後は 3 か所が同じ規則で衝突を返す。採らなかった案は「決定の記録」に、外部の調査を省いた理由は末尾にある。

この文書で使う語:

- **ユニット**: 実装の工程が、スプリントの作業を分けた単位。ユニットごとにブランチと PR を作り、スプリントブランチ（マージ先）へマージする
- **プラン**: `ndf progress` が工程ごとに組んで流す、決まったステップの並び。実装のプランは実装・PR の作成・CI の待ち・レビューなど、設計のプランは設計書の作成・PR の作成・CI の待ちなどを持つ
- **CI の待ち**: プランのステップ `ci`・`ci-before-review`。`ndf ci watch` で PR の必須のチェックが終わるまで待ち、通ったか、落ちたか、止まる理由（衝突など）を返す
- **待ちの予算**: `ndf ci watch` と `ndf ci merge --required` に `--budget` で渡す、待ちの合計の秒の上限（プランでは `ci_budget`）。チェックの一覧が空のまま待つ上限 `ci.no_checks_seconds` とは別の値である

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-4604-requirements.md](./issue-4604-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

CI の待ちは、止めるかを監視に聞く。監視は `plugins/ndf/src/ndf/adapters/ci.py` の `NoChecks` で、`Watch.decided` に差し込む。監視に聞くのは、読み取り（同じファイルの `read`）の判定が「待つ（`pending`）」の間だけである。判定が `missing` になると、監視に聞かずに待ちを終える。

```mermaid
graph TD
    A["Watch.run（読み直しの繰り返し）"] --> B["read の判定"]
    B -->|pending| C["NoChecks（監視）<br/>一覧が空なら衝突を確かめる"]
    B -->|missing| D["監視に聞かずに終える<br/>→ precondition<br/>★ 変える所"]
    C -->|一覧が空で衝突| E["base_conflict"]
```

監視を差し込んでいる呼び手は、次の 3 つである。`git grep -n "stop_when_unlisted\|NoChecks(" plugins/ndf/src` で確かめた。

| 呼び手 | 場所 |
| --- | --- |
| `ndf ci watch` | `plugins/ndf/src/ndf/ci_cli.py` の `_watch`（`ci_plan.attach_no_checks`） |
| `ndf ci merge --required` | `ci_cli.py` の `_failed_checks`（同上） |
| リリースのマージの待ち | `plugins/ndf/src/ndf/domains/release/land.py` の `_watch` |

**根本原因**: 衝突した PR でも、マージ先の側で動くワークフロー（`pull_request_target`）はチェックを作る。一覧が空でないので、監視は衝突を読まない。一覧のチェックがすべて終わると、読み取りは `missing` と判定する。待ちは監視に聞かないまま、停止理由 `precondition` を返す。#5230（ https://github.com/devbasex/ai-plugins/issues/5230 ）の直しは「一覧が空」の場合だけを監視に持たせた。

## 文脈と制約

- 衝突していない PR で必須のチェックが現れないときは、今と同じく `missing`（停止理由 `precondition`）を返す（受け入れ条件 5）
- 一覧が空で衝突している PR は、今と同じく `base_conflict` を返す（受け入れ条件 6。#5230 の振る舞い）
- PR を読む API の呼び出しは、必須のチェックが現れないと決まった後だけに足す。待つ間の毎回の読み直しには足さない
- `ndf ci watch` の引数と結果 JSON の形は変えない。実装のプランのテンプレート（`ci`・`ci-before-review` の `on_cause`）も変えない
- 衝突の確かめのステップ（`conflict-check`）を置く位置は変えない（要求の対象範囲の「含まない」）

## 解き方の全体像

この設計では、監視の役割を「必須のチェックが現れない間の監視」に広げる。`Watch` は、判定が `missing` のときも監視に聞く。監視は PR の衝突を読み、衝突なら `base_conflict` を返す。GitHub が計算中なら、決まるまで待つ。衝突していなければ、同じ HEAD のチェックの一覧を今の読み取り（`read`）で読み直す。それでも必須のチェックが欠けているときだけ、今と同じ `missing` で終える。

監視は、衝突を判断する PR を項目 `pull` に持つ。これは、待ちの始めに呼び手が読んで監視へ渡した PR か、監視が後で読み直した PR である。そのため、`pull` の `mergeable` は、チェックの一覧と読んだ時点が違うことがある。この設計では、`pull` をどのチェックの一覧より後に読んだかを、監視が項目 `fresh_for` に覚える（詳細設計書の `NoChecks`）。`pull` を今のチェックの一覧より前に読んだときは、`mergeable` が true でも false でも、監視は PR を 1 回読み直してから衝突と `missing` を区別する。

監視が次にすることは、`mergeable` の今の値・読み直す前の値（直前の値）・読んだ時点で決まる。

| 直前の値 | 今の値 | 読んだ時点 | 次にすること |
| --- | --- | --- | --- |
| 問わない | null | 問わない | 待ちの予算の残りで PR を読み直す。予算の終わりまで null なら `infra_wait` |
| 問わない | true か false | 今の一覧より前 | PR を 1 回読み直す |
| 問わない | false | 今の一覧より後 | `base_conflict`。説明に、衝突していることと現れない必須のチェック |
| null か false | true | 今の一覧より後 | 同じ HEAD のチェックを `read` で読み直す |
| true | true | 今の一覧より後 | `missing`（今と同じ `precondition`） |

同じ HEAD のチェックを読み直して必須のチェックが現れたら、今の読み取りの判定（待つ・通った・落ちた）へ戻す。まだ欠けていれば、PR を 1 回読み直す。

この設計では、衝突なしと決まった後にチェックを読み直す時間が予算に残っていなければ、`missing` を返さずに `infra_wait` で返す。手元の一覧は衝突が解ける前か計算を待つ前に読んだものなので、その後に登録された必須のチェックが載っていないことがある。その一覧で `missing` を返すと、チェックの登録を待つべき PR を設定の誤りとして止めてしまう。`infra_wait` は再試行できる停止理由で、設定の誤り（`precondition`）と区別できる。予算を超えてチェックの一覧や PR を読み直すことはしない。利用者が渡した待ちの上限を守るためである（Value 2）。上限の時刻に読むチェックの一覧は、これまでどおり読む。その一覧で必須のチェックが欠けていても、予算が尽きていれば PR の衝突は読まずに `infra_wait` で返す。

```mermaid
graph TD
    A["read の判定"] -->|pending| B["NoChecks（今と同じ）"]
    A -->|missing| C["NoChecks に聞く"]
    C --> K{"PR の mergeable"}
    K -->|null| F["待ちの予算の残りで PR を読み直す"]
    F --> K
    K -->|"true か false"| T{"読んだ時点"}
    T -->|今の一覧より前| J["PR を 1 回読み直す"]
    J --> K
    T -->|今の一覧より後| D{"今の値と直前の値"}
    D -->|false| E["base_conflict<br/>説明に、衝突していることと<br/>現れない必須のチェック"]
    D -->|"true（直前は null か false）"| H["同じ HEAD のチェックを read で読み直す"]
    D -->|"true（直前も true）"| G["missing（今と同じ precondition）"]
    H -->|まだ欠けている| J
    H -->|現れた| I["今の読み取りの判定へ戻す<br/>（待つ・通った・落ちた）"]
```

この設計では、次のようになる。

- 監視は 3 つの呼び手が共有している。そのため `ndf ci watch` だけでなく、`ndf ci merge --required` とリリースのマージの待ちも、衝突した PR を衝突として返す
- 実装のプランでは、`ci`・`ci-before-review` が `base_conflict` を返すと、今のテンプレートのまま `base-sync` へ進む。`base-sync` は、マージ先をユニットのブランチへマージするステップである
- 設計のプランでは、同じ役割のステップ `base-merge` へ進む。`base-merge` は、マージ先を設計の作業ブランチへマージするステップである
- 計算中が予算の終わりまで続いたときは、実行し直せる `infra_wait` で返す。`ndf ci watch` の成功の前の確かめ（`_confirm_target`）と同じ扱いである

## 決定の記録

### 決定 1: 衝突を返す規則を 3 つの待ちでそろえるため、衝突の確かめを共有の監視 `NoChecks` に持たせ、`missing` の判定でも聞く

- 質問: 必須のチェックが現れないまま一覧が終わったときの衝突の確かめを、どこに置くか
- 選んだ案: `Watch` が、判定 `missing` のときも監視（`Watch.decided`）に聞くようにする。監視 `NoChecks` が PR の `mergeable` を読んで、`base_conflict` を決める。`ndf ci watch` の待ちの後に別の確かめを足さない
- 理由: 衝突の確かめは #5230 で監視に集めてある。`ndf ci watch`・`ndf ci merge --required`・リリースのマージの待ちの 3 つが、同じ監視を差し込んでいる。監視で広げれば、3 つの待ちが 1 か所の変更で同じ規則になる。`ndf ci watch` にだけ足すと、ほかの 2 つの待ちに同じ形の止まりが残る。監視で広げれば、それも残らない
- 採らなかった案: `ndf ci watch`（`ci_cli._watch`）の待ちの後に、`missing` なら PR を読む確かめを足す。この案では、`ndf ci merge --required` とリリースのマージの待ちに、同じ形の止まりが残る。衝突の確かめも、監視と `_watch` の 2 か所に分かれる
- 採らなかった案: 待つ間の毎回の読み直しで PR の衝突を読む。この案では、衝突していない大半の PR に、読み直しのたびに API の呼び出しを足す
- 代償: 監視が「一覧が空の間」と「必須のチェックが現れない間」の 2 つの場面を持つ。そのため、名前（`NoChecks`）と役割がずれる。名前を変えるかは詳細設計で決める
- 根拠: Value 7・Value 3（MVV バージョン 11）。Value 7「不具合が根本原因から直される」は、直す場所が現象の場所と違うときは、共通の層へ寄せてから設計すると定める。現象は `ndf ci watch` で出た。衝突を読まない原因は 3 つの待ちが共有する監視にあるので、監視を直す。Value 3「同じ手順は毎回同じ結果になる」は、判断の要らない待ちと検査を仕組みが進めることを求める。結果がばらつかないことも求める。同じ衝突した PR に、待ちの種類によって違う停止理由を返さない

### 決定 2: 衝突した PR を設定の誤り（`missing`）と取り違えないため、衝突の有無が決まらない間は `missing` と判定せずに読み直す

- 質問: GitHub が衝突の有無を計算中（`mergeable` が null）のときに、どう返すか
- 選んだ案: 待ちの予算（`--budget`）の残りで PR を読み直す。決まって衝突なら `base_conflict` を返す。衝突していないと決まったら、`missing` を返す前に、同じ HEAD のチェックの一覧を今の読み取り（`read`）で読み直す。計算を待つ間に必須のチェックが現れていれば、その判定（待つ・通った・落ちた）へ戻す。まだ欠けているときだけ `missing` を返す。予算の終わりまで決まらなければ `infra_wait` を返す
- 計算を待った後に読み直す理由: 計算中の間は一覧を読み直さないので、待つ間に必須のチェックが登録されることがある。待ち始めの一覧のまま `missing` を返すと、チェックが現れた PR を設定の誤りとして止める。監視が持つ PR（項目 `pull`）は、待ちの始めに呼び手が読んで渡したものか、監視が後で読み直したものである。どの一覧より後に読んだかは、項目 `fresh_for` に覚える。`pull` を今のチェックの一覧より前に読んだときは、`mergeable` が true でも false でも、PR を 1 回読み直してから `missing` と衝突を区別する。最新なのはチェックの一覧で、それより前に読んだ `mergeable` ではない。待つ間にマージ先へ別の PR が入ると、対象の PR の HEAD が変わらないまま衝突が生じうる。マージ先の変更を別の PR が取り消せば、HEAD が変わらないまま衝突が解けることもある
- 理由: 計算中に `missing` を返すと、衝突した PR が今と同じく `precondition` で止まる（受け入れ条件 4）。`infra_wait` は実行し直せる停止理由である。`ndf ci watch` が成功の前に衝突の判定を待つとき（`_confirm_target`）と同じ扱いになる
- 採らなかった案: 計算中は衝突していないとみなして `missing` を返す。push の直後やマージ先が進んだ直後は計算中が多く、この案では衝突した PR を取りこぼす
- 代償: 計算中の PR では、`missing` を返すまでに PR の読み直しの分だけ時間と API の呼び出しが増える
- 根拠: Value 3（MVV バージョン 11）。Value 3「同じ手順は毎回同じ結果になる」は、判断の要らない待ちは仕組みが進めると定める。GitHub の計算が終わるのを待つのは判断の要らない待ちなので、`missing` で人に戻さず読み直す

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。対象は、マージ先の側で動くワークフロー（`pull_request_target`）を持つリポジトリである。そこでは、衝突した PR の停止理由が `precondition` から `base_conflict` に変わる
- **プロジェクトごとに違うもの**: 無い。設定も引数も足さない。一覧が空のまま待つ上限 `ci.no_checks_seconds` は、今と同じく一覧が空の場面だけに使う
- **当たるモード**: CI の待ちを持つすべてのモード（`standard`・`light`・`legacy-refactor` など）と、リリースのマージ
- **壊れうる箇所**: 下の表の 2 つの呼び手は、これまで `precondition` を受けていた場面で、`base_conflict` を受けるようになる。`base_conflict` の扱いは、どちらも一覧が空の場面（#5230）で既に持っている
- **同じファイルを触る別の変更**: 同じスプリントの #3594 と #5041 が変える関数は、下の表のとおりである。関数ごとに見て、この設計と重ならない

壊れうる呼び手:

| 呼び手 | 場所 |
| --- | --- |
| リリースの承認の後に、バージョンを上げる PR をマージする `ndf ci merge --required` | `plugins/ndf/src/ndf/domains/release/cli.py` の `merge_command` が組む |
| リリースの承認の後に、GitHub Actions のワークフローがリリースの PR を入れる処理 | `plugins/ndf/src/ndf/domains/release/land.py` の `_watch` |

同じファイルを触る別の変更:

| 変更 | 変える関数 |
| --- | --- |
| #3594（同じ名前のチェックで後の skipped が先の落ちを隠さない） | `ci.py::latest` |
| #5041（必須のチェックの並びを PR の HEAD の設定から読む） | `ci_cli.py` の `_watch_parser`・`HeadReader`・`_watch` |
| この設計 | `ci.py` の `NoChecks`・`Watch`・`stop_when_unlisted` |

`ci_plan.py` の `no_checks_watch_result`・`no_checks_merge_result` は変えない（詳細設計で確かめた）。この 2 つの関数は、監視が止めた種類と説明（`NoChecks.detail`）から結果 JSON を組む。組むのは `ndf ci watch` と `ndf ci merge --required` の結果 JSON である。この設計で増える説明は、次の 4 つである。どれも `NoChecks.detail` が組む。`infra_wait` の 3 つの説明は、再試行してよい停止であることと、現れていない必須のチェックの名前を示す。`CI: missing`（設定の不備）の文とは混ざらない。

- 衝突を返すときの説明（PR が衝突していることと、現れない必須のチェック。受け入れ条件 3）
- 計算中のまま予算が尽きたときの `infra_wait` の説明
- PR の衝突を読む前に予算が尽きたときの `infra_wait` の説明
- 衝突なしと決まった後に、チェックの一覧を読み直す前に予算が尽きたときの `infra_wait` の説明

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス（マージ先の側のワークフローを持つことがある） | `ci.required_checks` があり、並行するユニットが同じファイルを変える | 衝突した PR で、実装のプランが `base-sync` → `fix-base` へ進み、人の手当てを待たない | 無し |
| モバイルアプリ（外部の CI が結果を登録することがある） | 必須のチェックが外部の CI から遅れて現れる | 一覧が空の間の扱い（上限 `ci.no_checks_seconds`）は変わらない。一覧が終わって現れないときだけ、衝突を読んでから返す | 無し |
| 業務文書だけ（CI を持たないか、文書の検査だけ） | 必須のチェックが無いか少ない | 必須のチェックが無ければ CI の待ちを通らないので、変わらない | 無し |

### このリポジトリだけの事情

- 無し（ai-plugins のリリースの CD と Renovate の確かめが `pull_request_target` で動くのは、この不具合が見えた条件であって、設計は値に依らない）

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | 衝突した PR（`mergeable` が false）で、必須でない終わったチェックだけが一覧にあるとき、`ndf ci watch` が停止理由 `base_conflict` を返す | `missing` の判定で監視に聞かないように戻すと `precondition` になり落ちる |
| 2 | 実装のプランのテンプレートで、`ci` と `ci-before-review` の `on_cause` が `base_conflict` を `base-sync`（設計のプランは `base-merge`）へ送る | `on_cause` から `base_conflict` を外すと落ちる |
| 3 | 条件 1 の結果の説明（`cause.detail`）に、PR がマージ先と衝突していることが書かれる | 説明を `missing` の文のまま返すと落ちる |
| 4 | `mergeable` が null の間は `missing` を返さずに PR を読み直し、false になれば `base_conflict`、true になれば `missing` を返す。予算の終わりまで null なら `infra_wait` | 計算中を衝突なしとみなすと、null → false の並びで `precondition` になり落ちる |
| 4（待つ間に現れたチェック） | `mergeable` が null → true と変わる間に必須のチェックが一覧に現れたとき、`missing` を返さず、読み直した一覧の判定（実行中なら待つ）を返す | 待ち始めの一覧のまま `missing` を返すと落ちる |
| 4（予算の末尾の照会） | 上限の時刻に読んだ一覧で必須のチェックが欠け、予算が尽きているとき、PR を読まずに `infra_wait` を返す | 予算の後に PR を読みにいくと落ちる |
| 4（予算の末尾の説明） | 予算の末尾の `infra_wait` で、結果 JSON の説明が再試行できる理由と現れない必須のチェックを示し、`CI: missing` を含まない | 停止理由だけを変えて説明を `missing` の文のまま返すと落ちる |
| 4（予算の末尾） | 予算の末尾の照会で `mergeable` が null から true に変わり、チェックを読み直す時間が残っていないとき、予算の後に GitHub を読まずに `infra_wait` を返し、`missing` を返さない | 計算を待つ前の一覧のまま `missing` を返すと落ちる。予算の後にチェックの一覧か PR を読みにいっても落ちる |
| 5 | 衝突していない PR（`mergeable` が true）で必須のチェックが現れないときは `missing`（`precondition`）を返す | 現れないときに常に `base_conflict` を返すと落ちる |
| 1（待つ間に解けた衝突） | 待ち始めに `mergeable` が false だった PR で、一覧が終わった後に PR を 1 回読み直して true なら、`base_conflict` を返さず同じ HEAD のチェックを読み直す | 待ち始めの `mergeable` で `base_conflict` を返すと落ちる |
| 5（待つ間のマージ先の変化） | 待ち始めに `mergeable` が true だった PR で、一覧が終わった後に PR を 1 回読み直し、false なら `base_conflict` を返す | 待ち始めの `mergeable` で `missing` を返すと落ちる |
| 6 | 一覧が空で衝突している PR は `base_conflict` を返す（#5230 のテストを保つ） | 一覧が空の場面の確かめを外すと落ちる |
| 同じ監視の呼び手 | `ndf ci merge --required` でも、条件 1 の場面で `base_conflict` を返す | 監視の外で衝突を確かめる形に戻すと、`merge` の側だけ `precondition` になり落ちる |

詳細設計（`NoChecks` に項目を足してシグネチャが変わるので別ファイル）: [issue-4604-design-detail.md](./issue-4604-design-detail.md)

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4604 | 実装する | — | `plugins/ndf/src/ndf/adapters/ci.py::NoChecks`、`plugins/ndf/src/ndf/adapters/ci.py::Watch`、`plugins/ndf/src/ndf/adapters/ci.py::stop_when_unlisted`、`plugins/ndf/tests/adapters/test_ci_cli_watch_stall.py` |

## 外部の調査

省く: 既存の部品の使い方を変えずに、呼ぶ場所を増やす変更である。衝突の読み方は、#5230 の監視と `_confirm_target` が使う REST の `mergeable` の 3 値（true・false・null）のまま使う。新しい外部の判断は必要ない。
