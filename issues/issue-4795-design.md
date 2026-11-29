# リリース承認ゲート: 設定が決めた操作だけを問い、承認を 1 回記録すればマージまで進める（#4795）

タグも CD も持たない利用先で、これまでリリース承認ゲートの質問は設定を読まずにタグと GitHub Release の作成を問い、承認した内容と起きる操作が食い違った。承認の記録（`ndf release-steps answer`）は `ndf ci merge` が読まない証跡へ入り、マージも進まなかった（[要求仕様](./issue-4795-requirements.md)）。この設計では、質問の文と承認資料の届き方を設定の `tag`・`github_release`・届け先から組む。また、会話のセッションが `ndf ci merge` でマージする設定に限り、`release-steps answer` が同じ回答から、マージの承認の証跡を作るようにする。採らなかった案と理由は「決定の記録」に、外部の調査を省いた理由は末尾の「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様（[issue-4795-requirements.md](./issue-4795-requirements.md)、正は #4795 の本文）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

これまで、質問を組む処理と承認の証跡を書く処理は、どちらも設定の一部だけを読み、もう一方の読み手を知らなかった。

```mermaid
graph TD
    S[設定 branch_strategy.release] -.->|form だけ読む| Q[質問を組む<br/>gate_questions]
    S -.->|form だけ読む| R[承認資料の届き方<br/>reach_line]
    A[release-steps answer] -->|ndf:release-approval| T1[リリースの承認の証跡]
    T1 --> W[workflow の<br/>release-steps merge]
    T2[ndf:merge-approval<br/>の証跡] --> M[ndf ci merge]
    A -.->|書かない| T2
```

- **質問の文**: `gate_questions(gate, number, title, form)`（[reading.py](../plugins/ndf/src/ndf/domains/records/reading.py) ）が受けるのは、設定のリリースの形（`form`）の文字列だけだった。質問には、表（[release-forms.json](../plugins/ndf/contracts/domains/release-forms.json) ）の列 `approve` の固定の文を入れた。`package-plugin` の行は「タグと GitHub Release を作って公開」の固定の文だった。質問を組む関数は `tag`・`github_release`・`deliveries` を読まなかった
  - 2026-11-29 に NDF 11.0.52 で `gate_questions('release', 7, '題', 'package-plugin')` を実行して確かめた。設定に関わらず「…を承認し、タグと GitHub Release を作って公開してよいですか」が返る
  - 同じ日に、`form` が `None`・表に無い名前・`desktop`（扱わない形）のとき `FormMissing` で止まることも確かめた
- **承認資料の届き方**: 承認資料を組む `materials_decide.render`（[materials_decide.py](../plugins/ndf/src/ndf/domains/release/materials_decide.py) ）は、`forms_decide.reach_line` を通して表の列 `reach` の固定の文を載せた。`package-plugin` の `reach` は「タグと GitHub Release を作り、…」だった。質問だけを直すと、資料の本文と質問が食い違う
- **タグと GitHub Release を作る処理**: `release-steps publish`（[cli.py](../plugins/ndf/src/ndf/domains/release/cli.py) ）は、`tag` が `null` なら `github_release` の値によらず `not_applicable` で止まり、GitHub Release も作らなかった
- **承認の証跡は 2 系統あった**: `release-steps answer`（[trail.py](../plugins/ndf/src/ndf/domains/release/trail.py) の `answer`）は `ndf:release-approval` の証跡だけを書いた。読むのは CD の workflow と `release-steps merge` である。`ndf ci merge`（[ci_cli.py](../plugins/ndf/src/ndf/ci_cli.py) ）が読むのは、`ndf:merge-approval` の証跡（[merge_approval.py](../plugins/ndf/src/ndf/core/merge_approval.py) ）だけだった
  - 分けた理由: CD の workflow は `ndf:merge-approval` をリリースの承認に数えない（[ndf-production-merge-approval.md](../docs/specifications/ndf-production-merge-approval.md) ）
- **提示が固定する値**: `release-steps present` が提示のコメントに固定したのは、PR・HEAD・資料の SHA-256 だけだった。マージ先と、マージが本番へ反映されるかは固定しなかった
- **回答の経路を返す条件**: `present` は、設定の `approval.via` が `review`（GitHub のレビューで承認する）か、`merge.actor` が `human`（人がマージする）なら、回答の経路を返さなかった。`answer` は、同じ提示へ同じ回答を打ち直すと、証跡をもう 1 件投稿した。`present` は、今の HEAD への回答が既にあると、回答の経路を返さなかった
- **マージの承認の証跡を書く経路**: 工程の承認ゲートへの回答（`ndf plan next --answer … --by human` が書く回答の記録を、`progress/gate/answering.py` の `github_post` が証跡にする）、MVV 判定の記録、単発のプランの `ndf ci answer` の 3 つだった。会話のセッションが `release-steps present` → `answer` で取る承認は、どの経路にも入らなかった
- **共通の原因**: 2 つの症状は、質問が設定を読まないことと、承認の記録がマージの判定に届かないことである。どちらも、リリースの形が 1 つしかない（ai-plugins の形）前提から起きた。設定が決める事実を、質問と承認の記録を作る処理が受け取っていない
  - 承認の記録の側の原因: 承認が要る場面（マージ先が本番へ自動で届く）の判定は `ndf ci merge` にある。承認を書く側は同じ判定を使っていない

## 文脈と制約

この文書で使う呼び名は次のとおりである。

| 呼び名 | 意味 |
| --- | --- |
| MVV（プロジェクト MVV） | このリポジトリの判断の基準（Mission・Vision・Value）。本文は [.ndf/mvv.md](../.ndf/mvv.md) （バージョン 11）にある。「Value 4」のような番号は、その文書の Value の番号である |
| P2 | プロジェクト MVV の「必ず人の承認が要る操作」の表の 2 行目。代表のリポジトリの種類のどれかを、NDF で扱えなくする変更 |
| 工程の承認ゲート | 開発の工程（`ndf plan` が流すプラン）の中の承認の待ち。回答は `ndf plan next --answer <回答> --by human` で記録し、`progress/gate/answering.py` がマージの承認の証跡も書く |
| MVV 判定 | 承認ゲートの前に、AI が変更をプロジェクト MVV に照らして判定する処理。判定の記録のコメントが、`--by mvv`（担い手が MVV 判定）のマージの承認の証跡を書く |
| 会話のセッション | 利用者と対話している Claude Code などのセッション。工程のプランを通さずに `ndf` のコマンドを打つ |

制約は次のとおりである。

- 承認ゲートの数と置く場所（設計とリリースの 2 回）は変えない（[要求仕様](./issue-4795-requirements.md)の「含まない」）
- 承認の証跡を数えるのは、マージを打つ token と同じアカウントが書き、編集されていないコメントだけである（要求仕様の前提 2）。この設計で変えない
- 質問の文は、同じ入力から同じ文を作る純粋な関数であり続ける必要がある（`gate_questions` の既存の約束）。承認の記録と読み手役の確かめ（`ndf document-rebuild gate`）が、質問の文を 1 字も変えずに受け渡すためである
- リポジトリごとの運用（ブランチ、タグを作るか）は設定の値で決め、NDF の既定へ入れない（`AGENTS.md` の「リポジトリの決まりは NDF の制約にしない」）
- 普及のフェーズに入るまで後方互換は求めない。表の列の改名は自由で、守るのは代表のリポジトリの種類をどれも扱えることだけである（Value 4・P2）
- 脅威として扱うのは、うっかりした誤操作と、権限の無い人による書き込みだけである。承認者になりすます AI は脅威に数えない（[#2773](https://github.com/devbasex/ai-plugins/issues/2773) の取り決め）

## 解き方の全体像

```mermaid
graph TD
    S[設定 branch_strategy] --> F[承認で起きる操作を<br/>設定から決める]
    F --> Q[質問の文]
    F --> R[承認資料の届き方]
    P[release-steps present] -->|マージ先・本番へ反映されるか・<br/>設定の版・マージする主体を固定| C[提示のコメント]
    A[release-steps answer<br/>--by user] --> T1[ndf:release-approval<br/>回答の正本]
    T1 -->|マージする主体が<br/>ndf ci merge のときだけ| T2[ndf:merge-approval<br/>正本から作る写し]
    T2 --> M[ndf ci merge]
    T1 -.->|写しが最新の回答から<br/>作られたかを照らす| M
```

この設計では次のようにする。

- 質問と選択肢の説明、承認資料の届き方が示す操作を、設定の `tag`・`github_release`・PR の実際のマージ先・本番の自動の届け先から決める。タグを作らない設定では、マージ先のブランチと届け先を問う文になる
- 承認資料は、資料を作ったときのマージ先と設定の版（マージ先の `.ndf/project.json` の blob の oid）を行に持つ。`release-steps present` は、資料の行が提示の時点の値と違えば提示しない
- `release-steps present` は、提示のコメントに、マージ先・本番へ反映されるか・設定の版・マージする主体も固定する。回答の経路には提示のコメントの ID を入れる。`answer` はその提示の固定した値を回答の時点の値と照らし、違えば書かない
- 利用者の回答の正本は `ndf:release-approval` の証跡 1 つにする。マージする主体が `ndf ci merge` のときだけ、`answer` が正本から `ndf:merge-approval` の写しを作る。`ndf ci merge` は、写しが「今の HEAD への最新の提示への、最新の回答」から作られ、提示で固定した設定の版とマージする主体がマージの時点と同じときだけ数える
- 2 つ目の書き込みが失敗したら、`present` が返す打ち直しの経路で元の回答のコメントを指定して打ち直す。正本は重ねて書かず、写しだけを補う
- 会話の `ndf ci merge` には、設定の `merge.commit` をマージの方式として渡す。workflow がマージする設定では、設定でマージの起動方法（承認のコメントで起動するか、手で起動するか）を分ける
- 設計 PR のマージの承認（`ndf-gate:1`）は、`release-steps` を使わず、工程の承認ゲートの経路のまま扱う。待っている承認のステップが無いときは、工程を進め直して承認ゲートを開き直す。止まった原因は実装の最初に確かめる
- 手順書のタグ・GitHub Release・マージする主体の記述は、設定の値で場合分けする

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| NDF のリリース（`ndf-release`） | 承認の証跡・承認の対象・本番へ反映される承認・マージする主体。この設計は 1 つのコンテキストの中で閉じる |

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| リリースの承認の証跡 | `domains/release/trail.py` | 提示のコメントと回答のコメント（`ndf:release-approval`） | — | 承認したコミット・資料の SHA-256・提示で固定したマージ先・本番へ反映されるか・設定の版・マージする主体・回答した提示のコメントの ID |
| マージの承認の証跡 | `core/merge_approval.py` | 回答のコメント（`ndf:merge-approval`） | — | 承認の対象（リポジトリ・PR・マージ先・HEAD）・本番へ反映されるか・元の回答（写しのときだけ）・提示で固定した設定の版とマージする主体（写しのときだけ） |

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | マージの承認の証跡 | 承認の対象（PR・マージ先・HEAD）が今と違う承認は数えない。`release-steps answer` が作った承認の写しは、元の回答が「今の HEAD への最新の提示への最新の回答」で、その回答が承認で、写しの設定の版とマージする主体がマージの時点の値と同じときだけ数える。却下は、写しか正本のどちらに書かれていても、同じ対象への先の承認を取り消す | `ndf ci merge` が承認待ち（終了コード 10）か `approval_stale` で止まる |
| I2 | リリースの承認の証跡 | 回答が指した提示で固定したマージ先・本番へ反映されるか・設定の版・マージする主体が、回答の時点で 1 つでも違えば、回答をどちらの証跡にも書かない。承認資料のマージ先と設定の版が提示の時点の値と違えば、提示しない | `TrailError` で止まり、資料の作り直しと提示し直しを求める |
| I3 | 両方 | 利用者の回答の正本はリリースの承認の証跡 1 件である。マージの承認の証跡は、その正本から作る写しで、写しの記録の識別子は元の回答のコメントの ID から作る。写しの書き込みに失敗しても、正本は消さない | 打ち直しで写しだけを補う（「`release-steps answer` の結果」の表） |
| I4 | マージの承認の証跡 | 写しを書くのは、マージする主体が `ndf ci merge` で、マージが本番へ反映されるときだけである（却下は反映されるかによらず書く）。「本番へ反映されるか」は、PR の種類によらず `production_merge.reaches_production` の判定で決める。設定を読めない（`unknown`）・本番の設定が無い（`unset`）ときも、`ndf ci merge` と同じく反映されるとみなす | 写しを書かずに `not_required` と返す |
| I5 | 両方 | CD の workflow は `ndf:merge-approval` をリリースの承認に数えず、`ndf ci merge` は `ndf:release-approval` を承認に数えない。`ndf ci merge` がリリースの承認の証跡を読むのは、写しを数えないと決めるためだけである | 数えた側の検査が通らない |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | 承認資料を提示した | `release-steps present` | `release-steps answer`（固定した値と照らす） |
| E2 | 承認の質問を記録した | `gate_questions`（質問の文を設定から決める） | 利用者（承認の質問） |
| E4 | 承認を記録した | `release-steps answer` | CD の workflow と `release-steps merge`（正本）・`ndf ci merge`（写し） |
| E5 | マージの判定が承認を数えた | `ndf ci merge` | PR のマージ |

**1 つの処理で書き換える集約は 1 つ、が原則である。** `release-steps answer` は E4 を受けて 2 つの集約へ続けて書くため、この原則から外れる。外れてよいと判断した理由は決定 2 にある。2 つ目は 1 つ目から作る写しなので、正本は 1 つのままである。写しが欠けても、`ndf ci merge` は承認待ちで止まるだけで、誤って承認と数えることはない。

## 構成要素

| 要素 | 責務 |
| --- | --- |
| リリースの形の表（`release-forms.json`） | 形ごとに、マージの後に起きる操作（`after_merge`）と、タグを作る設定での承認の操作（`approve`）を持つ。`package-plugin` はタグ・GitHub Release の有無で文を組むので、`approve` を持たない |
| 承認の操作の決定（`forms_decide.py`） | 形の行と設定のリリースのセクションから、承認で起きる操作の文と、承認資料の届き方の 1 行を返す純粋な関数 |
| 質問の組み立て（`reading.py`） | 設定から承認の事実（形・タグ・GitHub Release・本番のブランチ・本番の自動の届け先）を読み、質問の文と選択肢の説明を作る |
| 承認資料の組み立て（`materials_decide.py`） | 届き方の行を、質問と同じ承認の操作の決定から作る |
| 読み手役の確かめを起動するコード（`docrebuild/gate.py`・`docrebuild/cli.py`） | 設定から読んだ承認の事実を質問の組み立てへ渡す |
| マージする主体の決定（`route_decide.py`） | 設定と PR から、マージする主体（GitHub のレビュー・人・workflow・`ndf ci merge`）を返す純粋な関数 |
| マージの承認の書き込み（`merge_approval.py`） | 利用者の回答をマージの承認の証跡に書く関数を 1 つ持つ。`release-steps answer` と `ndf ci answer` が同じ関数を使い、書くかの規則（I4）を 1 か所に置く。写しの行（元の回答）を読み、I1 の照らし合わせをする |
| 提示と回答（`trail.py`・`approval_decide.py`・`release/cli.py`） | 提示のコメントへ固定する値を足し、回答の時点で照らす。正本を書いた後に写しを作り、結果に書いたかを出す |
| 手順書 | 承認の記録からマージまでの手順と、設定の値による場合分けを書く |

## 入出力のコントラクト

### 質問の文・選択肢の説明・承認資料の届き方

`gate_questions('release', …)` が問う操作は、次の表で決まる。表の上の行ほど優先する。承認資料の届き方の 1 行も、同じ操作の文から作る。

| 条件 | 問う操作 | 例 |
| --- | --- | --- |
| 形が `package-plugin` で、`tag` が値を持ち `github_release` が真 | 「タグと GitHub Release を作って公開」 | ai-plugins（今と同じ） |
| 形が `package-plugin` で、`tag` が値を持ち `github_release` が偽 | 「タグを作って公開」 | — |
| 形が `package-plugin` 以外で、`tag` が値を持つ | 形の行の `approve`（今と同じ文） | `service` で「本番ブランチへマージして環境へ反映」 |
| `tag` が `null`（形・`github_release` によらない） | 「{マージ先} へマージ（届く先: {本番の自動の届け先の `target` を `・` で並べたもの}）」の後に、形の行の `after_merge` があれば「し、{after_merge}」を続ける。届け先が無ければ括弧を付けない | `package-plugin` で `main へマージ（届く先: main ブランチ（install.sh が取得）・GitHub Pages のインストーラ）`。`mobile` で `main へマージし、アプリをストアの審査に提出` |

- `tag` が `null` で `github_release` が真の設定は、GitHub Release を問わない。`release-steps publish` が、タグの書式が無いと GitHub Release を作らずに `not_applicable` で止まるためである（「今の姿」）。この設計では公開処理を変えない
- 受け入れ条件 1・2（タグも GitHub Release も問わず、ブランチ名と届け先を含む）は、`tag` が `null` のすべての形に当てる。形によって条件を外さない
- 表の {マージ先} は、対象の PR の実際のマージ先（`base_ref`）である。質問を組むコードの呼び出し元が PR から読んで渡し、設定の本番のブランチ名で置き換えない。マージ先が設定の本番のブランチでない PR は、本番の届け先へ届かないので、届く先の括弧を付けない。この PR には、実際に起きる「{マージ先} へマージ」だけを問う

文型の全体は今のまま「リリースの Pull Request #{n}（{題}）を承認し、{操作}してよいですか」である。選択肢「承認する」の説明は「リリースの Pull Request を承認し、{操作}します」になる。形が設定に無い・表に無い・扱わない形のときは、今と同じく `FormMissing` で質問も資料も作らずに止まる。

承認資料の届き方の行は、質問と同じ {操作} に、利用者が受け取る経路を続けた「- 届き方: {形の表示名}: {操作}。{受け取り方}」にする。受け取り方は、形の表の新しい列 `pickup` に置く。この列は、マージやタグの後に利用者が自分で取りに行く形にだけ持たせる。

- `package-plugin` の `pickup` は「パッケージの登録先やマーケットプレイスから利用者が取得する」にする。これまでの `reach` の後半の文である。ai-plugins の資料から、利用者の取得経路が消えないようにするためである
- `pickup` を持たない形では、行を「- 届き方: {形の表示名}: {操作}」で終える。届け先は {操作} の括弧に入っている
- 列 `reach` は、届き方の行に使わなくなるので消す

### マージする主体

`present` と `answer` は、次の表で決めたマージする主体を使う。表の上の行ほど優先する。

| 条件 | マージする主体 | `present` の回答の経路 | 写し（`ndf:merge-approval`） |
| --- | --- | --- | --- |
| `approval.via` が `review` | GitHub のレビューと、今の経路のマージ | 返さない（今のまま） | 書かない |
| `merge.actor` が `human` | 人 | 返さない（今のまま） | 書かない |
| `release.cd` が設定され、PR を workflow が扱う（マージ先が本番ブランチで、`release_strategy` が `trunk` ならリリースブランチの書式の head。`release-steps approval-check` が `not_applicable` を返さない PR） | workflow の `release-steps merge` | 返す | 書かない |
| 上のどれにも当たらない（`release.cd` が `null`、または workflow が扱わない PR） | 会話のセッションが打つ `ndf ci merge` | 返す | 本番へ反映されるときだけ書く（I4） |

- 4 行目の後半は、ai-plugins の版を上げない `main` 宛ての PR（[#4621](https://github.com/devbasex/ai-plugins/issues/4621) の 2 つ目の症状）に当たる。workflow はこの PR の証跡を処理しないので、会話のセッションが `ndf ci merge` でマージする
- workflow が扱うかの判定は `release-steps approval-check` と同じ規則を 1 つの関数にまとめて共有し、2 か所に書かない

workflow がマージする場合も、マージの起動のしかたは利用先で違う。ai-plugins の workflow（`.github/workflows/release-cd.yml`）は、承認の証跡のコメントで起動し、そのままマージする。一方、利用先向けのテンプレート（`skills/release/assets/workflows/ndf-release.yml`）は `workflow_dispatch` だけで、承認の後に `step=merge` を手で起動する（[release-workflow.md](../plugins/ndf/skills/release/references/release-workflow.md) の手順 4）。

この設計では、設定の `release.cd` に `merge_on` を足し、起動のしかたを宣言から読む。

| `release.cd.merge_on` | 起動のしかた | `present` が返すもの |
| --- | --- | --- |
| `approval_comment` | 承認の証跡のコメントで workflow が起動し、マージする | `outputs.merger` が `workflow`。会話のセッションは何も打たない |
| `dispatch`（既定） | 会話のセッションが承認の記録の後に workflow を起動する | `outputs.merger` が `workflow_dispatch`。`routes.merge` に `gh workflow run <cd.workflow> -f step=merge -f pr=<番号>` を入れる |

- 既定を `dispatch` にするのは、利用先向けのテンプレートがこの起動のしかただからである。ai-plugins は自分の `.ndf/project.json` に `approval_comment` を書く
- 設定のスキーマ（`contracts/schemas/ndf-settings/project.schema.json`）に値を足し、`release-workflow.md` の手順 4 と、テンプレートの説明に、どちらの値を書くかを足す

### 提示のコメント

`present` は、提示のコメントに今の HEAD・資料の SHA-256 の行に加えて、次の 4 行を書く。値は提示の時点で読む。

| 行 | 値 |
| --- | --- |
| マージ先 | PR の `base_ref` |
| 本番へ反映される | `production_merge.reaches_production` の判定（マージ先の `.ndf/project.json` から） |
| 設定の版 | マージ先の `.ndf/project.json` の blob の oid（届け先・タグの設定が変わったことを見分ける） |
| マージする主体 | 上の表の値 |

本番へ反映されるかと設定の版は、マージ先の `.ndf/project.json` を読む 1 回の GraphQL の照会（`branch_file`。本文と blob の oid を同時に返す）から得る。この照会は、下の「承認資料と提示の時点の照合」のため、マージする主体によらず提示ごとに 1 回打つ。

**提示ごとの ID**: 承認の対象は、HEAD と資料の SHA-256 だけでは決まらない。同じ資料でも、マージ先や設定を変えた後に提示し直せば別の承認の対象になる。そこで、提示ごとの ID を提示のコメントの ID（GitHub が付ける番号）にし、次のように使う。

- `present` が返す回答の経路（`routes` の `answer`）に、`--presentation <提示のコメントの ID>` を入れる
- `answer` は、指定された提示が今の HEAD への最新の提示であるときだけ書く。正本には「回答した提示:」の行でその ID を書く
- `present` が提示を省くのは、最新の提示の HEAD・資料の SHA-256・上の表の 4 行が、どれも今の値と同じで、その提示への回答が既にあるときだけである。1 つでも違えば、回答があっても提示し直す

**承認資料と提示の時点の照合**: 承認資料と質問は、資料を作ったときの設定から組む。資料を作った後、提示の前に設定やマージ先が変わると、承認する人は古い届け先を読んで回答する。これを防ぐため、次の契約を足す。

- 承認資料を組む `materials_decide.render` は、HEAD の行に並べて「マージ先:」と「設定の版:」の行を書く。値は、資料と質問を組むときに読んだ PR の `base_ref` と、マージ先の `.ndf/project.json` の blob の oid である
- `present` は、資料のこの 2 行を、提示の時点で読んだ値と照らす。違えば提示せずに `TrailError` で止まり、資料と質問の作り直しを求める（資料の HEAD が今の HEAD と違うときと同じ扱い）

### `release-steps answer` の振る舞い

`answer` は、回答した者（`--by`）で最初に分かれる。MVV 判定の回答と利用者の回答では、照らすものも書くものも違う。

**MVV 判定の回答（`--by mvv`）**: 提示を照らさず、写しも作らない。これまでの `trail.answer` のとおり、資料の SHA-256 を受けず、提示が無くても今の HEAD で正本だけを書く。`pace: fast`・`auto` のリリース承認は、この経路で通ってきた。マージの承認の証跡は、MVV 判定の記録のコメントが書く。`outputs.merge_approval` はいつも `not_required` である。

**利用者の回答（`--by user`）**: 次の順に照らしてから書く。

1. `--presentation` の提示が、今の HEAD への最新の提示である。HEAD が提示から動いたとき、資料の SHA-256 が提示と違うときは、これまでどおり書かずに止まる
2. その提示の 4 行（マージ先・本番へ反映されるか・設定の版・マージする主体）が、回答の時点で読み直した値と同じである。1 つでも違えば、どちらの証跡も書かずに `TrailError` で止まる（I2）
3. マージする主体が `ndf ci merge` なら、token の利用者のアカウント ID を読める。読めなければ、正本も写しも投稿する前に `TrailError` で止まる

照らした後は、次の表で振る舞いを決める。「最新の回答」は、指定した提示への最新の回答のコメントである。

| 場合 | 正本（`ndf:release-approval`） | 写し（`ndf:merge-approval`） | `outputs.merge_approval` |
| --- | --- | --- | --- |
| 新しい回答（最新の回答が無い、値が違う、または下の「同じ回答の打ち直し」の条件のどれかを欠く） | 投稿する | 主体が `ndf ci merge` なら、投稿した正本から作る | `written`・`not_required` |
| 同じ回答の打ち直し（最新の回答が同じ値で、`--by user` で、token と同じアカウントが書き、編集されていない） | 投稿しない | 主体が `ndf ci merge` で、その回答の写しが無ければ作る。あれば作らない | `written`・`already`・`not_required` |

- 打ち直しの判定では、元の回答の書き手を `hub.trusts`（write 権限を持つ別の人も信用する）では見ない。`merge_approval.same_writer`（GitHub のアカウント ID の一致）で見る。別のアカウントの回答や MVV 判定の回答を、今の token による利用者の承認として写しにしないためである
- 写しの記録の識別子は `release-approval:<元の回答のコメントの ID>` とする。打ち直しで同じ回答から写しを作り直しても、`write_merge_row` が同じ識別子の写しを重ねない
- 同じ HEAD への新しい回答（提示し直した後の回答や、承認の後の却下）は、元の回答のコメントが別なので、識別子も別になる
- 正本を投稿した後で写しの投稿に失敗したら、正本を残したまま `TrailError` で止まる。理由には、`present` が返す打ち直しの経路で写しだけを補えることを書く
- 写しの重なりを確かめるコメントの一覧は、正本を書いた後の読み直し（`trail.answer` が既に行う `read`）で取った一覧を使い、もう 1 回取らない

**写しだけを補う打ち直し（`--resume`）**: 正本の後で写しが失敗したときの打ち直しは、ふつうの回答と区別する。区別しないと、打ち直すまでの間に利用者が却下を記録した場合に、古い承認の打ち直しが「新しい回答」として正本を書き、却下を上書きしてしまう。

- 回答済みの `present` は、主体が `ndf ci merge` で最新の回答の写しが無ければ、打ち直しの経路 `routes.resume` を返す。中身は `answer --resume <元の回答のコメントの ID>` で、`--answer` を持たない
- `answer --resume` は、指定した回答のコメントが、今の HEAD への最新の提示への最新の回答で、`--by user` で、token と同じアカウントが書き、編集されていないときだけ写しを作る。正本は投稿しない
- 条件を 1 つでも欠けば、どちらの証跡も書かずに `TrailError` で止まる（その間に新しい回答や提示があった）。この場合は `present` からやり直す

`outputs` に `merge_approval` を足す。値は次の 3 つのどれかである。結果のスキーマ（`contracts/schemas/result.schema.json` の `outputs`）にこの項目を足す。

| 値 | いつ |
| --- | --- |
| `written` | 写しを書いた |
| `already` | 同じ記録の識別子の写しが既にあり、書かなかった |
| `not_required` | マージする主体が `ndf ci merge` でない・本番へ反映されないマージの承認・回答が MVV 判定のどれかで、書く対象でない |

### `ndf ci merge` が写しを数える条件

`ndf ci merge` は、承認を数える条件と、却下で先の承認を取り消す条件を分けて持つ（I1）。元の回答の行を持たない証跡（工程の承認ゲート・MVV 判定・`ndf ci answer` が書く証跡）を承認の候補に数える条件は、これまでのまま変えない。下の却下による取り消しだけを、これらの証跡にも当てる。

元の回答の行を持つ承認の写しは、次がすべて成り立つときだけ承認の候補に数える。

- 元の回答のコメントが、今の HEAD への最新の提示への最新の回答である（提示し直すと、前の回答の写しは数えない）
- 元の回答が承認である
- 元の回答のコメントと、それが回答した提示のコメントを、token と同じアカウントが書き、どちらも編集されていない（`same_writer` で見る。写しを書くときの条件と同じ）
- 写しの設定の版が、`ndf ci merge` が初めの判定で読んだマージ先の設定の blob の oid と同じである。マージの直前の確かめ（`_Rejudge`）が設定を読み直して oid が変わったときは、承認の候補を数え直し、写しの設定の版を読み直した oid と照らす
- 写しのマージする主体が `ndf ci merge` で、`ndf ci merge` が今の設定と PR から決め直した主体も `ndf ci merge` である（設定が変わり、workflow がマージする PR になったときは数えない）

却下は、次のどれかがあれば、それより前の承認をすべて取り消す。この条件には、上の「元の回答が承認である」を当てない。

- 同じ対象への却下の写し（`answer` が書く。本番へ反映されるかによらない）
- 今の HEAD への提示へ、token と同じアカウントが書き、編集されていない却下の正本（却下の写しの投稿が失敗した場合に備える）

取り消す「それより前の承認」には、写しと、元の回答の行を持たない従来の経路の証跡の両方を含める。工程の承認ゲートが書いた承認の後に、利用者がリリース承認ゲートで却下した場合も、`ndf ci merge` は承認と数えない。

`ndf ci merge` が読むコメントの一覧は、これまでも証跡を数えるために取っている 1 回の一覧を使い、一覧の取得を増やさない。書き手は `same_writer`（コメントが持つアカウント ID と、既に読んでいる token の利用者の比較）で見るので、`hub.trusts` の権限の照会（`MEMBER`・`COLLABORATOR` の書き手 1 人につき最大 1 回）も増えない。照らすのは、マーカー `ndf:release-approval` を持ち、token と同じアカウントが書いたコメントだけである。

### 承認からマージまでの手順

会話のセッションがリリースの PR を承認してマージするときは、次の順に打つ。単発のプランを手で組む操作は含まない。

1. `ndf release-steps present --pr <番号> --material <承認資料>` を打つ。`outputs.writer` が回答の手順でなければ（`approval.via: review`・`merge.actor: human`）、今の経路（GitHub のレビュー・人のマージ）で進め、以下を打たない
2. 利用者が会話で回答したら、`present` の `routes` の回答の `answer`（`--presentation` を含む）に `--by user` を足して打つ。利用者の回答が無いまま打たない
3. `present` の `outputs.merger` で分ける
   - `workflow`: 承認のコメントで workflow がマージするので、何も打たない
   - `workflow_dispatch`: `routes.merge` の `gh workflow run <cd.workflow> -f step=merge -f pr=<番号>` を打つ
   - `ndf_ci_merge`: 次を打つ

   ```text
   ndf ci merge --pr <番号> --approved-head <提示した HEAD> --approved-base <提示したマージ先> \
     --method <merge.commit> [--required <ci.required_checks の名前> ... --budget <秒>]
   ```

   - `--method` には設定の `merge.commit`（`merge`・`squash`・`rebase`）を渡す。省くと、`ndf ci merge` は GitHub で許された方式の先頭を選び、宣言と違う方式で本番ブランチの履歴を作りうるためである。`merge.method` が `merge-queue` なら、`release-steps merge`（`land.py`）と同じく、キューの方式を `merge.commit` と照らし、違えば投入の前に止まる。照らす関数は `land.py` と共有する
   - `--required` は設定の `ci.required_checks` の名前を 1 つずつ渡し、`--budget` を添える。承認した HEAD の必須のチェックの結果を待ってからマージするためである
   - `ci.required_checks` が空なら `--required` と `--budget` を渡さない（必須のチェックを待たない。`ndf ci watch` が空の宣言で止まる件は [#4472](https://github.com/devbasex/ai-plugins/issues/4472) で別に扱う）
4. 手順 3 が承認待ち（終了コード 10）で止まったら、`present` を打ち直す。`routes.resume` が返れば、写しが欠けている。`routes.resume`（`answer --resume <元の回答のコメントの ID>`）を `--by user` を足して打ってから、手順 3 を打ち直す。`routes.resume` が返らず回答の経路が返れば、その間に提示か回答が変わったので、手順 2 から利用者に問い直す

## 処理の流れ

```mermaid
sequenceDiagram
    participant U as 会話のセッション
    participant P as PR のコメント
    participant C as ndf ci merge
    U->>P: release-steps present（資料のマージ先・設定の版を照らし、マージ先・反映・設定の版・主体を固定）
    U->>P: release-steps answer --presentation --by user
    P-->>U: 固定した値を照らし、正本 ndf:release-approval
    U->>P: 主体が ndf ci merge で本番へ反映されるなら、写し ndf:merge-approval
    U->>C: ndf ci merge --pr --approved-head --approved-base --method [--required --budget]
    C->>P: 写しと、元の回答が最新の提示への最新の回答か・設定の版と主体が今と同じかを読む
    C-->>U: 承認ありならマージ、無ければ 10 で止まる
```

- 回答を書く前に、提示で固定した値を照らす。主体が `ndf ci merge` なら、token の利用者のアカウント ID を読めることも確かめる。アカウント ID を取得できない場合は、正本も写しも投稿する前に止まる
- 正本の投稿の後に写しの投稿が失敗した場合は、正本を残して止まる。打ち直し（`answer --resume`）は正本を重ねず、写しだけを補う
- 回答が承認でマージが本番へ反映されない（`manual` の届け先だけ・本番でないマージ先）なら、写しは書かない。却下は反映されるかによらず書く（先の承認を取り消す）

## 決定の記録

### 決定 1: 承認する人が実際に起きる操作を読めるよう、質問の文と承認資料の届き方を設定の値から決める

- **質問**: タグも GitHub Release も作らない利用先で、質問の文と承認資料が「タグと GitHub Release を作る」と示す食い違いを、どこで直すか
- **選んだ案**: 承認の操作を決める関数が設定の `tag`・`github_release`・本番のブランチ・本番の自動の届け先を読み、上の表で操作を決める。質問・選択肢の説明・承認資料の届き方は、同じ関数の結果を使う。`tag` が `null` ならどの形でもマージ先と届け先を問い、形ごとのマージの後の操作（`after_merge`）を続ける
- 採らなかった案: 質問の文を読み手役の AI が直す（質問は記録と 1 字も変えずに受け渡す決まりで、読み手役の回答しだいで通るかが揺れる。#4621 の追記が同じ症状を示す）
- 採らなかった案: 組み合わせごとの行を表に足す（届け先と本番のブランチ名は設定ごとに違う値で、行では持てない）
- 採らなかった案: 操作を伏せた一般的な文にする（「本番へ届けてよいですか」では、承認する人が何が起きるかを読めない）
- 採らなかった案: `package-plugin` 以外の形は今の固定の文を優先する（`tag` が `null` の `service` で、受け入れ条件 2 のブランチ名と届け先が質問に入らない）
- 採らなかった案: `tag` が `null` で `github_release` が真なら GitHub Release を問う（`release-steps publish` がこの組み合わせで GitHub Release を作らず、実行されない操作を承認させる）
- **代償**: 質問の文が設定の値に依るため、設定を変えると、変える前に記録した質問とは文が一致しなくなる。質問は承認の直前に毎回作り直す。ただし、作り直してから提示するまでの間に設定が変わる場合があるので、資料に作ったときのマージ先と設定の版を書き、`present` が提示の時点の値と照らす（「提示のコメント」）。`tag` が `null` の `service`・`mobile` などでも質問の文が変わる
- 作り方: 自前で作る
- 比べた候補: 外部の調査を省いた（「外部の調査」の `省く:` の行）ため、並べる候補は無い
- 根拠: Value 1「承認の場には、決めたこと・まだ確かめていないこと・MVV に照らした判定が中身の分かる語でそろって届き」・Value 4（MVV バージョン 11）

### 決定 2: 承認を 1 回記録すればマージまで進めるよう、`release-steps answer` が正本からマージの承認の証跡の写しを作る

- **質問**: `release-steps answer` の記録が `ndf ci merge` の判定に数えられない食い違いを、どちらの側で直すか（要求仕様の未決の 1 行目）
- **選んだ案**: 利用者の回答の正本は `ndf:release-approval` の証跡にする。マージする主体が `ndf ci merge` のときだけ、`release-steps answer` が正本から `ndf:merge-approval` の写し（回答した者の種別は `user`、元の回答のコメントの ID を持つ）を作る。`ndf ci merge` は、写しの元の回答が今も最新の提示への最新の回答で、承認であるときだけ数える。書く処理は `ndf ci answer` と共有する 1 つの関数にする。結果に書いたかを出す
- 採らなかった案: `ndf ci merge` がリリースの承認の証跡だけを読んで承認と数える（リリースの証跡は PR と HEAD にだけ結び付き、マージ先と「本番へ反映されるか」を持たない。マージ先が変わった後の承認を数えてしまう）。この設計で `ndf ci merge` が正本を読むのは、写しを数えないと決めるためだけである
- 採らなかった案: 2 つの証跡をそれぞれ独立した正本として書く（同じ回答が 2 か所の正本になり、片方だけが書けたときに workflow と `ndf ci merge` の判定が分かれる。Value 8「同じ事実を 2 か所に持たない」）
- 採らなかった案: 手順書だけで 1 つの手順にする（会話のセッションの承認を渡す口がマージの側に無く、単発のプランを手で組む回避が残る。条件 5 を満たせない）
- 採らなかった案: 承認を書く新しいコマンドを足す（利用者の承認を書く口が `answer` と重なって 2 つになる）
- **費用の比較**（Value 2: 費用が増える仕組みを足すときは、その理由と代わりの案を示す）: `answer` 1 回あたりに増える呼び出しで比べた

  | 案 | 設定の GraphQL の照会 | コメントの一覧の取得 | 書き手の権限の照会 | 証跡の投稿 |
  | --- | --- | --- | --- | --- |
  | すべての PR に写しを書き、書き込み関数をそのまま呼ぶ | +1 | +1 | 0 | +1 |
  | `ndf ci merge` がマージする PR に絞る | 主体が `ndf ci merge` のときだけ +1 | 同左 +1 | 0 | 同左 +1 |
  | 絞った上で、正本の読み直しで取った一覧を使う（選んだ案） | 主体が `ndf ci merge` のときだけ +1 | 0 | 0 | 主体が `ndf ci merge` のときだけ +1 |

  - `present` は、資料と提示の時点の照合のため、主体によらず設定の照会が 1 回増える
  - `ndf ci merge` 1 回あたりの照会は増えない。コメントの一覧はこれまでの 1 回を使い、正本と提示の書き手は `same_writer`（アカウント ID の比較）で見るためである。書き手を `hub.trusts` で見ると、権限がキャッシュされていない `MEMBER`・`COLLABORATOR` の書き手 1 人につき最大 1 回の権限の照会が増える。この案は、写しの条件を「token と同じアカウント」に絞ったので採らない
  - `answer` の打ち直しの判定も `same_writer` で見るので、権限の照会は増えない
  - workflow だけでマージするリリース（ai-plugins の版上げの PR など）では、`present` の 1 回のほかに呼び出しは増えない。会話のセッションが単発のプランを手で組む回避（CLI の起動 3 回以上）が無くなる分のほうが大きい
- **代償**: マージの承認の証跡を書く経路が 1 つ増え、その経路は新しい権限になる。
  - これまで CD の workflow がリリースの承認の証跡（正本）を数えたのは、`release/v<版>` のリリースの PR のマージだけだった。写しを数える `ndf ci merge` は、それ以外の本番へ反映される PR（`release.cd` が `null` の利用先の本番宛てのマージ、ai-plugins の版を上げない `main` 宛ての PR）もマージできる。写しは正本の権限の範囲に収まらない
  - `--by user` は呼び出し側が申告する値である。利用者が実際に回答したことを、`answer` は確かめられない。会話のセッションの AI が、利用者の回答なしに `present` → `answer --by user` → `ndf ci merge` を続けて打てば、本番へ反映されるマージが通る。これを止めるのは、手順書の「利用者が会話で回答した後にだけ打つ」という文だけである
  - 会話の回答を人が確定したと機械で確かめる記録は、会話のセッションには無い。これまでの経路の `ndf plan next --answer … --by human` も、回答した者は呼び出し側の申告で、同じ確かめ方である。したがって、この経路の確かめは、これまでの工程の承認ゲートより弱くはないが、強くもない
  - この危険を受け入れるかは、設計の承認で利用者が決める（Value 15 の「承認ゲートの承認を確定するのは人だけ」との関係）。受け入れる根拠は、承認者になりすます AI を脅威に数えない取り決め（[#2773](https://github.com/devbasex/ai-plugins/issues/2773) ）と、承認は会話の回答で足り、端末の操作を利用者に求めない方針（Value 1）である。受け入れない場合の代わりの案は、本番へ反映されるマージの承認を、人が自分のアカウントで打つ操作（GitHub のレビューの承認か、人のマージ）に限ることである。この場合は設定の `approval.via: review` か `merge.actor: human` を使い、この設計の写しは作らない
  - 権限の無い人の書き込みは、証跡を数える条件（token と同じアカウントが書き、編集されていない）で、これまでどおり防ぐ
  - 正本と写しは、回答した提示のコメントと元の回答を指す。だれが・どの提示に・どの経路で回答したかは記録に残る（Value 15 の 3 つ目）
- 2 つの集約へ続けて書くため、2 つ目だけが失敗する場合がある。正本を残し、打ち直しで写しだけを補う。写しが欠けている間は、`ndf ci merge` は承認待ちで止まるだけで、誤って数えない
- 作り方: 自前で作る
- 比べた候補: 外部の調査を省いた（「外部の調査」の `省く:` の行）ため、並べる候補は無い
- 根拠: Value 1「ワークフロー上の課題（再起動・告知・確認）で、利用者に操作を求めない」・Value 2・Value 3・Value 8・Value 11・Value 15（MVV バージョン 11）

### 決定 3: 承認の書き込みの規則を 1 か所に置くため、書く条件をマージの承認の書き込み関数が持つ

- **質問**: 「書く・書かない」の規則（反映されないマージの承認は書かず、却下は書く）を、呼び出し元ごとに持つか
- **選んだ案**: 書き込み関数が、`production_merge.reaches_production` の判定で本番へ反映されるかを決め、規則を適用する。`ndf ci answer` の既存の規則（`_write_answer`）をこの関数へ移し、`release-steps answer` と共有する。PR の種類（設計 PR・リリースの PR）では分けない。MVV 判定の回答では呼ばない
- 採らなかった案: `release-steps answer` に同じ規則をコピーして書く（規則が 2 か所になり、片方の変更が漏れる）
- **代償**: `ndf ci answer` の中の規則を動かすため、その経路のテストが変更の影響を受ける。振る舞いは変えない
- 作り方: 自前で作る
- 比べた候補: 外部の調査を省いた（「外部の調査」の `省く:` の行）ため、並べる候補は無い
- 根拠: Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」・Value 9（MVV バージョン 11）

### 決定 4: 設計 PR のマージ（`ndf-gate:1`）は工程の承認ゲートの経路のまま扱い、止まった原因を実装の最初に確かめる

- **質問**: 設計 PR のマージが同じ設定で同じ回避を要した件（要求仕様の未決の 3 行目）を、どう扱うか
- **経緯と前提**: 設計 PR の承認は工程の承認ゲートで取る。回答（`ndf plan next --answer … --by human`）は、今もマージの承認の証跡を書く（`progress/gate/answering.py` の `github_post`）。マージは工程の `ndf ci merge` のステップが打ち、`release.cd` の有無によらない（workflow は設計 PR を扱わない）。起票者の記録だけでは、どちらの経路で止まったかが分からない
- **選んだ案**: 2 つの場合に分けて扱う
  - 工程の承認ゲートで回答した場合: 証跡は書かれるはずなので、止まった原因はこの経路の中にある。実装の最初に、同じ設定（`cd: null`・`deliveries` に自動の行）で `ndf plan next --answer approved --by human` → `ndf ci merge` を通す試験を書き、原因を特定する。原因が書き込みの規則にあれば、決定 3 の書き込み関数で同じ実装の中で直す
  - 会話だけで回答し、工程の承認ゲートを通らなかった場合: 回答を記録する入口は工程の承認ゲートのまま（`ndf plan next --answer <回答> --by human`）とし、手順書に書く。単発のプランを手で組む操作は含めない。会話で承認した時点の工程の状態で、次の 3 つに分ける

    | 会話で承認した時点の工程の状態 | 手順 |
    | --- | --- |
    | 設計の承認ゲートのステップが回答を待っている | そのステップへ `ndf plan next --answer approved --by human` を打つ。工程の `ndf ci merge` のステップがマージする |
    | 承認ゲートの後の `ndf ci merge` のステップが、承認の証跡が無いため `approval_stale` で止まっている（起票者が回避を使う前の状態と見ている） | `ndf progress next <工程の ID>` で工程を進める。`approval_stale` は承認ゲートへ戻る規則なので、ゲートが今の HEAD とマージ先の資料で質問を出し直す。その質問へ `ndf plan next --answer approved --by human` を打ち、工程の `ndf ci merge` のステップがマージする |
    | 設計 PR を扱う工程が無い（工程の外で作った設計 PR） | NDF の設計 PR は工程の中で作るので、対象外として止まる。手順書には、工程を流し直して設計承認ゲートから回答することを書く |

  - 2 つ目の行の振る舞い（`approval_stale` から承認ゲートへ戻り、1 回の回答でマージまで進む）を、実装の最初の試験で再現する。受け入れ条件 6 の「同じ形で使える」は、どの行でも利用者の回答 1 回でマージまで進み、単発のプランを手で組まないことと読む
- 採らなかった案: 設計 PR にも `release-steps present`・`answer` を使う（工程の承認資料は `- 見る head:` の行を持ち、`present` が要る HEAD の行と違うので、提示の時点で拒まれる。また工程の承認資料には、所有者だけが読める保存先に判定の自由記述を載せる経路がある。`present` は資料の全文を PR のコメントにするため、公開のリポジトリでその記述を公開しかねない）
- 採らなかった案: 設計 PR 専用の記録コマンドを足す（工程の承認ゲートの回答と書き込みが重なる）
- **代償**: 原因が工程の承認ゲートの経路の外にあれば、この設計の範囲では直らない。その場合は実装の最初の試験で分かるので、設計を直してから進める（「未確認のまま残ること」）
- 作り方: 自前で作る
- 比べた候補: 外部の調査を省いた（「外部の調査」の `省く:` の行）ため、並べる候補は無い
- 根拠: Value 7「不具合は、現象が出た場所ではなく根本原因の場所で直され」・Value 13（MVV バージョン 11）

### 決定 5: ai-plugins の形を前提にしない手順書にするため、タグ・GitHub Release とマージする主体を設定の値で場合分けする

- **質問**: タグ・GitHub Release を作る記述と、会話のセッションがマージを打たない決まりを、どの設定の値で分けるか（受け入れ条件 10）
- **選んだ案**: タグ・GitHub Release の記述は `release.tag`・`release.github_release` の値で分ける。マージする主体は「マージする主体」の表（`approval.via`・`merge.actor`・`release.cd`・`release.cd.merge_on` と、PR を workflow が扱うか）で分け、`present` の `outputs.merger` を手順の分岐に使う。対象は、`release` の SKILL.md の「リリースの場合」・「リリースの形」と、`development-workflow` の `approval-request.md`・`production-merge.md` である
- 採らなかった案: `release.cd` の有無だけで分ける（レビューで承認する設定・人がマージする設定と、workflow が扱わない版を上げない PR を取り違える）
- 採らなかった案: ai-plugins の形を既定として書き、ほかの形を注記で足す（利用先が ai-plugins の運用を持ち込まれる。Value 4）
- **代償**: 手順書の分岐が増える。分岐の根拠は設定の値と `present` の結果に限り、リポジトリの名前では分けない
- 作り方: 自前で作る
- 比べた候補: 外部の調査を省いた（「外部の調査」の `省く:` の行）ため、並べる候補は無い
- 根拠: Value 4「ai-plugins の流儀を、使う側のプロジェクトに持ち込まない」（MVV バージョン 11）

### 決定 6: 範囲を #4795 の症状に絞るため、#4621 の質問の文の症状と #4472 はこの設計で直さない

- **質問**: #4621・#4472 を同じ変更で直すか（要求仕様の未決の 2 行目）
- **選んだ案**: #4621 の 2 つ目の症状（`release-steps answer` の記録を `ndf ci merge` が読まない）は、決定 2 で直る。版を上げない `main` 宛ての PR は workflow が扱わないので、「マージする主体」の表で `ndf ci merge` になり、`answer` が写しを作る。1 つ目の症状は、版を上げない `main` 宛ての PR で、`tag` を持つ設定のため「タグと GitHub Release の作成」を問うことである。この誤った質問が承認資料の確認（読み手役）で指摘され、質問を出せずに止まる場合も、1 つ目の症状に含める。これは設定ではなく PR が版を上げるかで決まるので、この設計では直さない。#4472 も別の症状として残す。設計の結果の表に #4621・#4472 を載せず、スプリントの PR で閉じない
- 採らなかった案: #4621 の 1 つ目の症状まで同じ変更で直す（質問を作る関数が PR の中身（版を上げるか）を読む必要があり、要求の範囲外になる）
- **代償**: #4621 は、1 つ目の症状が残るため開いたままになる。#4621 の本文には、2 つ目の症状がこの設計で直ることを残す
- 根拠: Value 7（MVV バージョン 11）。要求仕様の「含まない」

## 影響と危険

- **働く範囲**: NDF の製品全体（利用先のリポジトリでも働く）。ai-plugins 自身では、版上げの PR の質問の文と証跡は変わらない。版を上げない `main` 宛ての PR では、`release-steps answer` が写しを 1 件足す
- **プロジェクトごとに違うもの**: 設定（`branch_strategy.release` の `form`・`tag`・`github_release`・`cd`（新しい `merge_on` を含む）・`deliveries`、`approval.via`・`merge.actor`・`merge.method`・`merge.commit`・`release_strategy`、`ci.required_checks`）で受ける。プロジェクトごとの値を受ける引数は足さない。足す引数（`answer` の `--presentation`・`--resume`）は、`present` が返す経路に入る値だけである
- **当たるモード**: リリース承認ゲートを持つモード（`standard`・`light` ほか）
- **壊れうる箇所**:
  - `release-steps answer` を呼ぶ既存の経路（オーガナイザーのまとめたリリース・`waiting.md` の手順）で、結果の `outputs` が増え、同じ回答の打ち直しが正本を重ねなくなる。読む側は `state` だけを読むので影響しない。実装で呼び出し元を検索して確かめる
  - 提示のコメントの行が増える。提示を読む `approval_decide.presentations` は行を読み足し、4 行が無い古い提示は「固定していない」として回答を断り、提示し直しを求める
  - 質問の文を組む呼び出し元が 2 つある（`docrebuild/gate.py` と `reading.check`）。どちらも同じ関数を通し、引数の型を同時に変える
  - 表の列 `approve` の持ち方が変わり、列 `reach` を消して `pickup` を足すため、列を行ごとに必須と見る既存のテストが変わる
  - `answer --by user` に `--presentation` が要るようになる。`present` の `routes` を使わずに `answer` を組む呼び出し元（オーガナイザーのまとめたリリース・`waiting.md` の手順）は、実装で検索して `routes` から組むように直す
  - 承認資料に「マージ先:」「設定の版:」の行が増える。資料を組む呼び出し元（`release-steps materials`・`ndf document-rebuild gate`）は、PR の `base_ref` と設定の oid を読んで渡す
  - ai-plugins の `.ndf/project.json` の `release.cd` に `merge_on: approval_comment` を書く（利用者の設定の書き換え。実装の PR の中でコミットし、リリース承認で見る）

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 形は `service`。本番ブランチへのマージで CD が環境へ反映する | `tag` を持てば質問の文は今と同じ。`tag` が `null` なら、本番のブランチ名と届け先を含む文になる。承認を 1 回記録すれば、workflow が扱う設定は workflow が、それ以外は `ndf ci merge` がマージする | 無し |
| モバイルアプリ | 形は `mobile`。届け先は手動の行（ストアへの提出） | `tag` が `null` なら「{本番のブランチ} へマージし、アプリをストアの審査に提出」を問う。届け先が手動だけなので、写しは書かず `not_required` と返る | 無し |
| 業務文書だけ | 形は `document`。置き先のシステムへ提出する | `tag` が `null` なら、本番のブランチ名に「置き先のシステムへ提出」を続けて問う。承認の記録の動きは `service` と同じ規則で決まる | 無し |

### このリポジトリだけの事情

| 値 | 置く所 | 持つ Issue |
| --- | --- | --- |
| タグの書式・`github_release` が真・`cd.workflow`（ai-plugins のリリースの形） | `.ndf/project.json` の `branch_strategy.release` | 無し（この設計は値を足さない。NDF の既定へ入れない） |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 条件 1・2 | `tag` が `null` で `github_release` が偽の設定で、`package-plugin` と `service` の両方の形で、質問の文・「承認する」の説明・承認資料の届き方が「タグ」「GitHub Release」を含まず、マージ先のブランチ名と本番の自動の届け先の `target` をすべて含む | 固定の文を返す、届け先を落とす、資料の届き方だけ固定の文のままだと落ちる |
| 条件 1（`github_release` だけが真） | `tag` が `null` で `github_release` が真の設定で、質問と資料が GitHub Release を問わない | GitHub Release の作成を問うと落ちる |
| 条件 3 | `tag` と `github_release` がそろう `package-plugin` の設定で、質問と「承認する」の説明が今と同じ文になる。資料の届き方は「タグと GitHub Release を作って公開」と、`pickup` の取得経路（パッケージの登録先やマーケットプレイス）の両方を含む | 常にマージで届く文を返す、資料から取得経路を落とすと落ちる |
| 条件 1・2（マージ先） | マージ先が設定の本番のブランチでない PR で、質問が PR の実際のマージ先を問い、本番のブランチ名と届く先を含まない | 設定の本番のブランチ名を問うと落ちる |
| 条件 3 の外の組み合わせ | `package-plugin` で `tag` だけを持つ設定で、タグだけを問う | 両方を問う文のままだと落ちる |
| 条件 4 | 形が `None`・表に無い名前・`desktop` で `FormMissing` になる | 既定の文へ落とすと落ちる |
| 条件 5・8 | 主体が `ndf ci merge` の設定で、`release-steps answer --by user` の後、`ndf ci merge` の承認の判定が承認を返す。`outputs.merge_approval` が `written` | 写しを書かないと落ちる |
| 条件 5（MVV 判定） | `--by mvv` の回答は、提示が無くても、資料の SHA-256 も `--presentation` も受けずに正本だけを書き、`not_required` を返す | MVV 判定にも提示の照合をかけて止まる、写しを書くと落ちる |
| 条件 5（マージの方式） | 手順の `ndf ci merge` が `--method` に `merge.commit` を受け、GitHub が複数の方式を許していても宣言の方式でマージする。`merge-queue` でキューの方式が `merge.commit` と違えば投入の前に止まる | 許された方式の先頭を選ぶと落ちる |
| 条件 5（workflow の起動） | `release.cd.merge_on` が `dispatch` なら `present` が `outputs.merger: workflow_dispatch` と `routes.merge` を返し、`approval_comment` なら `workflow` を返して `routes.merge` を返さない | 起動のしかたを分けないと落ちる |
| 条件 5（必須のチェック） | 手順の `ndf ci merge` に `ci.required_checks` の名前を `--required` で渡すと、承認した HEAD のチェックが通るまでマージしない。空の宣言では `--required` を渡さず、待たずにマージする | 宣言があるのに待たずにマージすると落ちる |
| マージする主体 | `approval.via: review`・`merge.actor: human` では `present` が回答の経路を返さない。`cd` があり workflow が扱う PR では写しを書かず `not_required`。`cd` があり workflow が扱わない版を上げない PR では写しを書く | `cd` の有無だけで分けると落ちる |
| 条件 6 | 設計 PR で、工程の承認ゲートの回答（`ndf plan next --answer approved --by human`）が書く証跡を、`ndf ci merge` が従来どおり数える（`cd: null`・自動の届け先の設定で） | 工程の経路の証跡が数えられなくなると落ちる |
| 条件 6（待つステップが無い） | 設計 PR の工程が `ndf ci merge` のステップの `approval_stale` で止まった状態から、`ndf progress next` で承認ゲートが質問を出し直し、1 回の `ndf plan next --answer approved --by human` でマージまで進む | 単発のプランを組まないと進めないと落ちる |
| 条件 7、I1 | 承認の記録が無い・承認の後に HEAD が動いた・回答が「承認しない」のとき、`ndf ci merge` が承認と数えない | 古い HEAD の承認を数えると落ちる |
| I1（提示し直し） | 同じ HEAD で資料を提示し直し、新しい提示への回答がまだ無いとき、前の回答の写しを `ndf ci merge` が数えない。承認の後に正本だけへ却下が書かれたときも数えない | 前の提示の写しで承認と数えると落ちる |
| I1（従来の経路の承認の後の却下） | 工程の承認ゲートが書いた承認の証跡の後に、`release-steps answer` で却下すると、却下の写しが書かれ、`ndf ci merge` が承認と数えない | 却下の写しを候補から除いて古い承認を数えると落ちる |
| I1（設定の変更） | 承認の写しを書いた後に、マージ先の設定が変わった（設定の版が違う）場合と、主体が workflow に変わった場合に、`ndf ci merge` が初めの判定でも、マージの直前の確かめ（`_Rejudge`）で oid が変わった場合でも写しを数えない | 同じ HEAD・マージ先・本番判定のまま古い承認を数えると落ちる |
| I1（書き手） | 元の回答か提示のコメントを、token と別のアカウント（write 権限を持つ人）が書いた写しを `ndf ci merge` が数えない | `hub.trusts` で数えると落ちる |
| I2 | HEAD が同じまま、提示の後にマージ先が変わった場合と、マージ先の設定の届け先が変わった（設定の版が違う）場合に、`answer` がどちらの証跡も書かずに `TrailError` で止まる | 回答の時点の値で証跡を書くと落ちる |
| I2（資料と提示） | 資料を作った後、提示の前に設定の版かマージ先が変わると、`present` が提示せずに `TrailError` で止まる | 古い資料の SHA-256 と新しい設定の版を同じ提示に記録すると落ちる |
| I2（提示ごとの ID） | 同じ HEAD と資料で、設定を変えた後に提示し直すと、`present` が提示を省かない。前の提示の `--presentation` を持つ回答を、`answer` が書かずに止める | 提示を省く、または前の提示への回答で新しい設定を承認すると落ちる |
| I3（書く前に止まる） | 利用者のアカウント ID を読めないとき、正本も写しも書かず `TrailError` で止まる | 正本だけ書いて「届いた」と返すと落ちる |
| I3（写しだけ失敗） | 正本の投稿の後で写しの投稿が失敗したとき、正本が残り `TrailError` で止まる。`present` が `routes.resume` を返し、それを打つと、正本は増えず写しが 1 件だけ書かれ `written` が返る。もう 1 回打つと `already` が返る | 打ち直しで正本が重なる、または写しが補われないと落ちる |
| I3（打ち直しの間の却下） | 写しの失敗の後、打ち直しの前に利用者が却下を記録すると、元の承認を指す `answer --resume` が書かずに `TrailError` で止まり、`ndf ci merge` が承認と数えない | 打ち直しが新しい承認として正本を書くと落ちる |
| I3（打ち直しの書き手） | 最新の回答が同じ値でも、別のアカウントか MVV 判定が書いた回答なら、`answer` は打ち直しとせず新しい回答として正本を書き、その正本から写しを作る | 元の回答から写しを作ると落ちる |
| I3（新しい回答） | 同じ HEAD・同じ提示へ承認 → 却下 → 承認と回答すると、正本が 3 件、写しが元の回答ごとに別の識別子で書かれ、最新の承認だけが数えられる | 識別子が重なって写しを書かない、または古い承認を数えると落ちる |
| I4 | `reaches_production` が真の設定（自動で反映される本番宛て）と偽の設定（`manual` の届け先だけ・本番でないマージ先）を対にして、承認は前者だけ写しを書き、後者は `not_required`。設定を読めない（`unknown`）・本番の設定が無い（`unset`）ときは写しを書く。却下はどちらでも書く。設計 PR も同じ判定で決まる | 反映されない承認も書く、設定不明で書かない、却下を書かないと落ちる |
| 条件 9、I5 | リリースの承認の証跡だけの PR は `ndf ci merge` が数えず、マージの承認の証跡だけの PR は CD の承認の判定が数えない | 片方を他方の判定が数えると落ちる |
| 条件 10 | 実装 PR の差分で、タグ・GitHub Release とマージする主体に触れる手順書の行が設定の値で場合分けされているか、レビューする人が読んで確かめる（`.md` の文言を固定するテストは書かない） | — |

条件 5〜9 は、承認を書く側（`test_trail.py`）と、`ndf ci merge` の側で数える条件（`test_ci_cli_target.py`）の両方で確かめる。詳細設計は別ファイルに書く: [issue-4795-design-detail.md](./issue-4795-design-detail.md)（新設する関数が 2 つ以上、既存の関数のシグネチャを変えるため。別ファイルは詳細設計の工程が書く）。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4795 | 実装する | — | `plugins/ndf/contracts/domains/release-forms.json`、`plugins/ndf/contracts/schemas/result.schema.json`、`plugins/ndf/contracts/schemas/ndf-settings/project.schema.json`、`.ndf/project.json`、`plugins/ndf/src/ndf/domains/release/forms_decide.py`、`plugins/ndf/src/ndf/domains/release/land.py`、`plugins/ndf/src/ndf/domains/release/materials_decide.py`、`plugins/ndf/src/ndf/domains/release/route_decide.py`、`plugins/ndf/src/ndf/domains/release/approval_decide.py`、`plugins/ndf/src/ndf/domains/records/reading.py`、`plugins/ndf/src/ndf/domains/docrebuild/gate.py`、`plugins/ndf/src/ndf/domains/docrebuild/cli.py`、`plugins/ndf/src/ndf/core/merge_approval.py`、`plugins/ndf/src/ndf/ci_cli.py`、`plugins/ndf/src/ndf/domains/release/trail.py`、`plugins/ndf/src/ndf/domains/release/cli.py`、`plugins/ndf/skills/release/SKILL.md`、`plugins/ndf/skills/release/references/release-steps.md`、`plugins/ndf/skills/release/references/release-workflow.md`、`plugins/ndf/skills/release/assets/workflows/ndf-release.yml`、`plugins/ndf/skills/development-workflow/references/production-merge.md`、`plugins/ndf/skills/development-workflow/references/approval-request.md`、`plugins/ndf/tests/domains/release/test_release_forms.py`、`plugins/ndf/tests/domains/release/test_release_materials.py`、`plugins/ndf/tests/domains/records/test_reading_docs.py`、`plugins/ndf/tests/domains/release/test_trail.py`、`plugins/ndf/tests/adapters/test_ci_cli_target.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 設計 PR のマージ（`ndf-gate:1`）が止まった原因 | 起票者の記録だけで、再現していない。工程の承認ゲートで回答したのか、会話だけで回答したのかも分からない。実装の最初に、同じ設定（`cd: null`・`deliveries` に自動の行）で `ndf plan next --answer approved --by human` → `ndf ci merge` を通す試験を書いて確かめる（決定 4） |
| 起票者の事象 2（`ndf ci merge` が承認待ちで止まった） | 要求仕様のとおり、この設計を書いた時点では再現していない。試験で、`release-steps answer` の後に承認が数えられないことを実装の前に再現する |

## 外部の調査

省く: 既存の形の延長である。質問の文は既存の表の列と既存の関数の入力を設定の値で決めるだけで、承認の証跡は既存のマーカーと書き込み関数を同じ呼び出し元で使い回す。判断はこのプロジェクトの中の取り決め（承認の証跡の規則・設定の値）だけで決まり、外部の標準・製品・ライブラリを比べる対象が無い。
