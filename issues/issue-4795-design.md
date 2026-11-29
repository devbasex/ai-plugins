# リリース承認ゲート: 設定が決めた操作だけを問い、承認を 1 回記録すればマージまで進める（#4795）

タグも CD も持たない利用先で、これまでリリース承認ゲートの質問は設定を読まずにタグと GitHub Release の作成を問い、承認した内容と起きる操作が食い違った。承認の記録（`ndf release-steps answer`）は `ndf ci merge` が読まない証跡へ入り、マージも進まなかった（[要求仕様](./issue-4795-requirements.md)）。この設計では、質問の文と、承認資料の中の「届き方」の行（承認した変更が利用者や本番の環境へどう届くかを書いた 1 行）を、設定の `tag`・`github_release`・届け先から組む。また、会話のセッションが `ndf ci merge` でマージする設定に限り、`release-steps answer` が同じ回答から、マージの承認の証跡を作るようにする。採らなかった案と理由は「決定の記録」に、workflow の起動と待ちで比べた外部の CLI と実行基盤は末尾の「外部の調査」にある。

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
| C2 | NDF の共通原則の「必ず人の承認が要る操作」の表の 2 行目。認証・認可を変える操作（誰が何をできるかが変わる）。C1〜C8 は同じ表の行の番号で、秘密・認証認可・利用者のデータ・戻せない操作などを並べる |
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
- 承認資料・質問・提示・回答・マージの分岐は、どれも 1 回の GraphQL の照会で読んだ `.ndf/project.json` を使い、手元の設定は読まない。マージを許す規則と設定の版（blob の oid）はマージ先の設定から、マージ後に起きる操作（質問の {操作}・資料の届き方）は PR の HEAD の設定から取る。本番へ反映されるか（承認が要るか）は、両方の設定で判定し、どちらかが反映されるとすれば反映されるとする
- 承認資料は、資料を作ったときのマージ先と設定の版を行に持つ。`release-steps present` は、資料の行が提示の時点の値と違えば提示しない
- `release-steps present` は、提示のコメントに、マージ先・本番へ反映されるか・設定の版・マージする主体も固定する。回答の経路には提示のコメントの ID を入れる。`answer` はその提示の固定した値を回答の時点の値と照らし、違えば書かない
- 利用者の回答の正本は `ndf:release-approval` の証跡 1 つにする。マージする主体が `ndf ci merge` のときだけ、`answer` が正本から `ndf:merge-approval` の写しを作る。写しには元の回答のコメントの ID だけを足し、設定の版とマージする主体は写さない。`ndf ci merge` は、写しが「今の HEAD への最新の提示への、有効な最新の回答」（下の「`--after` の照合」の規則で決める）から作られ、元の提示が固定した値がマージの時点と同じときだけ数える
- CD の workflow（`release-steps approval-check` と `release-steps merge`）も、正本が回答した提示の固定した値を、マージの直前の値と照らす
- 2 つ目の書き込みが失敗したら、`answer` の失敗の結果（と、打ち直した `present`）が返す打ち直しの経路で、元の回答のコメントを指定して打ち直す。正本は重ねて書かず、写しだけを補う
- 会話の `ndf ci merge` には、設定の `merge.commit` をマージの方式として渡す。workflow がマージする設定では、設定でマージの起動方法（承認のコメントで起動するか、手で起動するか）を分ける
- 設計 PR のマージの承認（`ndf-gate:1`）は、`release-steps` を使わず、工程の承認ゲートの経路のまま扱う。待っている承認のステップが無いときは、工程を進め直して承認ゲートを開き直す。止まった原因は実装の最初に確かめる
- 手順書のタグ・GitHub Release・マージする主体の記述は、設定の値で場合分けする
- この設計では、上のほかに次の仕組みも足す（詳しくは「入出力のコントラクト」と決定 4）。workflow がマージする設定で会話のセッションが workflow を起動して完了を待つコマンド（`release-steps dispatch-merge` と、待ちの `--wait-run`・`--wait-listed`・`--wait-queue`）と、コピー済みのテンプレートの workflow を移す手順。merge queue へ入った後の却下で PR をキューから外す処理と、キューの項目を承認に結び付けるコメント。本番のブランチ宛ての PR で、`ndf ci merge` が設定の `merge.method` を守ってマージする確かめ。設計 PR の承認を会話で受けたときに回答を控えのファイルに書き、`retry --carry` で工程へ引き継ぐ経路

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| NDF のリリース（`ndf-release`） | 承認の証跡・承認の対象・本番へ反映される承認・マージする主体。この設計は 1 つのコンテキストの中で閉じる |

### 集約

この設計では、集約を次のようにする。

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| リリースの承認の証跡 | `domains/release/trail.py` | 提示のコメントと回答のコメント（`ndf:release-approval`） | — | 承認したコミット・資料の SHA-256・提示で固定したマージ先・本番へ反映されるか・設定の版・マージする主体・回答した提示のコメントの ID・前の回答のコメントの ID |
| マージの承認の証跡 | `core/merge_approval.py` | 回答のコメント（`ndf:merge-approval`） | — | 承認の対象（リポジトリ・PR・マージ先・HEAD）・本番へ反映されるか・元の回答のコメントの ID（写しのときだけ） |

### 不変条件

この設計では、次の不変条件を守る。

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | マージの承認の証跡 | 承認の対象（PR・マージ先・HEAD）が今と違う承認は数えない。`release-steps answer` が作った承認の写しは、元の回答が「今の HEAD への最新の提示への有効な最新の回答」で、その回答が承認で、元の提示が固定した設定の版とマージする主体がマージの時点の値と同じときだけ数える。却下は、写しか正本のどちらに書かれていても、同じ対象（リポジトリ・PR・マージ先・HEAD）への、元の回答の投稿より前の承認を取り消す | `ndf ci merge` が承認待ち（終了コード 10）か `approval_stale` で止まる |
| I2 | リリースの承認の証跡 | 回答が指した提示で固定したマージ先・本番へ反映されるか・設定の版・マージする主体が、回答の時点（`answer --resume` の時点も含む）とマージの直前（`ndf ci merge`・CD の workflow）で 1 つでも違えば、その回答を承認として扱わない。承認資料のマージ先と設定の版が提示の時点の値と違えば、提示しない。MVV 判定の回答は提示を指さないので、正本自身に書いたマージ先・設定の版・マージする主体を、マージの直前の値と照らす | 回答の時点は `TrailError` で止まり、資料の作り直しと提示し直しを求める。マージの直前は承認待ちで止まる |
| I3 | 両方 | 利用者の回答の正本はリリースの承認の証跡 1 件である。マージの承認の証跡は、その正本から作る写しで、写しの記録の識別子は元の回答のコメントの ID から作る。写しの書き込みに失敗しても、正本は消さない | 打ち直しで写しだけを補う（「`release-steps answer` の結果」の表） |
| I4 | マージの承認の証跡 | 写しを書くのは、マージする主体が `ndf ci merge` で、マージが本番へ反映されるときだけである（却下は反映されるかによらず書く）。「本番へ反映されるか」は、PR の種類によらず `production_merge.reaches_production` の判定で決め、マージ先の設定と PR の HEAD の設定の両方で判定して、どちらかが反映されるとすれば反映されるとみなす（「設定の取得元」）。設定を読めない（`unknown`）・本番の設定が無い（`unset`）ときも、`ndf ci merge` と同じく反映されるとみなす | 写しを書かずに `not_required` と返す |
| I5 | 両方 | CD の workflow は `ndf:merge-approval` をリリースの承認に数えず、`ndf ci merge` は `ndf:release-approval` を承認に数えない。`ndf ci merge` がリリースの承認の証跡を読むのは、写しを数えないと決めるためと、デプロイの工程で古い MVV 判定を見つけて止まるためだけである | 数えた側の検査が通らない |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | 承認資料を提示した | `release-steps present` | `release-steps answer`（固定した値と照らす） |
| E2 | 承認の質問を記録した | `gate_questions`（質問の文を設定から決める） | 利用者（承認の質問） |
| E4 | 承認を記録した | `release-steps answer` | CD の workflow と `release-steps merge`（正本）・`ndf ci merge`（写し） |
| E5 | マージの判定が承認を数えた | `ndf ci merge` | PR のマージ |

**1 つの処理で書き換える集約は 1 つ、が原則である。** `release-steps answer` は E4 を受けて 2 つの集約へ続けて書くため、この原則から外れる。外れてよいと判断した理由は決定 2 にある。2 つ目は 1 つ目から作る写しなので、正本は 1 つのままである。写しが欠けても、`ndf ci merge` は承認待ちで止まるだけで、誤って承認と数えることはない。

## 構成要素

この設計では、構成要素と責務を次のようにする。

| 要素 | 責務 |
| --- | --- |
| リリースの形の表（`release-forms.json`） | `service` の行に、タグを作る設定で自動の届け先があるときの承認の操作（`approve`）を持ち、形ごとに利用者の受け取り方（`pickup`）を持つ。`package-plugin` はタグ・GitHub Release の有無で文を組むので、`approve` を持たない。手動の届け先の操作は形の表に持たず、設定の `deliveries` の手動の行から組む |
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

この設計では、`gate_questions('release', …)` が問う操作を、次の表で決める。表の上の行ほど優先する。承認資料の届き方の 1 行も、同じ操作の文から作る。

| 条件 | 問う操作 | 例 |
| --- | --- | --- |
| PR のマージ先が設定の本番のブランチと異なる（形・`tag`・`github_release` によらない） | 「{マージ先} へマージ」だけ。届く先の括弧も手動の届け先の文も付けない | `develop` 宛ての PR で `develop へマージ` |
| 形が `package-plugin` で、`tag` が値を持ち `github_release` が真 | 下の「並べる順」のとおり、マージと自動の反映、「タグと GitHub Release を作って公開」、手動の届け先の文の順に並べる | ai-plugins で「main へマージ（届く先: main ブランチ（install.sh が取得）・GitHub Pages のインストーラ）し、タグと GitHub Release を作って公開」。自動の届け先が無ければ「main へマージし、タグと GitHub Release を作って公開」 |
| 形が `package-plugin` で、`tag` が値を持ち `github_release` が偽 | 上の行と同じ順で、「タグと GitHub Release を作って公開」の代わりに「タグを作って公開」を置く | — |
| 形が `package-plugin` 以外で、`tag` が値を持ち `github_release` が真 | 下の「並べる順」のとおり、マージと自動の反映、「タグと GitHub Release を作る」、手動の届け先の文の順に並べる | 自動の届け先だけの `service` で「本番ブランチへマージして環境へ反映し、タグと GitHub Release を作る」。届け先が手動だけ（`target` が `社内ポータル`）の `service` で「main へマージし、タグと GitHub Release を作り、マージの後に手動で届ける（届け先: 社内ポータル）」。届け先が 1 つも無い `service` で「main へマージし、タグと GitHub Release を作る」 |
| 形が `package-plugin` 以外で、`tag` が値を持ち `github_release` が偽 | 上の行と同じ順で、「タグと GitHub Release を作る」の代わりに「タグを作る」を置く | 自動の届け先だけの `service` で「本番ブランチへマージして環境へ反映し、タグを作る」。届け先が手動だけ（`target` が `社内ポータル`）の `service` で「main へマージし、タグを作り、マージの後に手動で届ける（届け先: 社内ポータル）」 |
| `tag` が `null`（形・`github_release` によらない） | 下の「並べる順」の 1 と 3 を並べる。1 は、`approve` を使わず「{マージ先} へマージ（届く先: {本番の自動の届け先の `target` を `・` で並べたもの}）」にし、自動の届け先が無ければ括弧を付けない | `package-plugin` で `main へマージ（届く先: main ブランチ（install.sh が取得）・GitHub Pages のインストーラ）`。`mobile` で手動の行の `target` が `App Store` なら `main へマージし、マージの後に手動で届ける（届け先: App Store）`。手動の行が無い `mobile` なら `main へマージ` |

- **並べる順**: 本番のブランチ宛ての PR の {操作} は、どの形でも次の 3 つの部分をこの順に並べ、「し、」でつなぐ。無い部分は飛ばす。承認者が、起きる順（マージで自動の反映が始まり、マージの後の公開でタグを作り、その後に人が手動で届ける）のとおりに読めるようにするためである
  1. マージと自動の反映: 下の箇条で決める
  2. タグの作成: `tag` が値を持つときだけ。`github_release` が真なら「タグと GitHub Release を作る」、偽なら「タグを作る」。後ろに 3 が続くときは「作り」で終える。`package-plugin` は、2 だけを表の 2・3 行目の文（「タグと GitHub Release を作って公開」か「タグを作って公開」）に置き換え、1 は他の形と同じく下の箇条で組む。後ろに 3 が続くときは「公開し」で終える。1 を省かないのは、タグを作る設定でも、マージによる自動の配布（`deliveries` の自動の行）は同じ設定に共存し、省くと承認者がマージで自動に届く先を知らずに承認するためである。受け入れ条件 3 が求めるのは「タグと GitHub Release を作って公開」を含むことで、この文は 2 にそのまま残る
  3. 手動の届け先の文: 本番の手動の行があるときだけ。「マージの後に手動で届ける（届け先: {本番の手動の届け先の `target` を `・` で並べたもの}）」
- 1 の「マージと自動の反映」は、本番の自動の届け先の有無と形で決める。形の行の `approve` は「環境へ反映」のような自動の反映を固定で述べるので、`tag` が値を持ち、`approve` を持つ形（`service`）で、自動の届け先があるときだけ使う（`tag` が `null` なら、上の表の最後の行のとおり `approve` を使わない）。`approve` を持たない形で自動の届け先があるときは、「{マージ先} へマージ（届く先: {本番の自動の届け先の `target` を `・` で並べたもの}）」とする。自動の届け先が 1 つも無いときは、`approve` を使わず「{マージ先} へマージ」とする。届け先を手動にしている承認者が、マージの後に環境へ自動で反映されると取り違えないためである
- 自動と手動の届け先が混在する例は次のとおりである
  - `service` で `tag` があり `github_release` が真: 「本番ブランチへマージして環境へ反映し、タグと GitHub Release を作り、マージの後に手動で届ける（届け先: 社内ポータル）」
  - `tag` が `null` の `package-plugin`: 「main へマージ（届く先: main ブランチ（install.sh が取得））し、マージの後に手動で届ける（届け先: 社内ポータル）」
  - `tag` があり `github_release` が真の `package-plugin`: 「main へマージ（届く先: main ブランチ（install.sh が取得））し、タグと GitHub Release を作って公開し、マージの後に手動で届ける（届け先: 社内ポータル）」
- 試験では、`tag` があり `github_release` が真の `package-plugin` で、自動の届け先が 2 行ある設定（ai-plugins と同じ）の質問・選択肢の説明・資料の届き方の行が、マージ先と 2 つの届け先の `target` と「タグと GitHub Release を作って公開」をすべて含むことを確かめる
- `package-plugin` 以外の形でも、`tag` が値を持てばタグと GitHub Release の有無を文に入れる。マージの後の公開（`tagging._publish_at`）は、形を問わず、`tag` の書式でタグを作り、`github_release` が真なら GitHub Release も作るためである。これまでの `approve` の固定の文だけでは、承認する人が読まないタグと GitHub Release の作成まで承認した扱いになる
- `tag` が `null` で `github_release` が真の設定は、GitHub Release を問わない。`release-steps publish` が、タグの書式が無いと GitHub Release を作らずに `not_applicable` で止まるためである（「今の姿」）。この設計では公開処理を変えない
- 受け入れ条件 1・2（タグも GitHub Release も問わず、ブランチ名と届け先を含む）は、`tag` が `null` のすべての形に当てる。形によって条件を外さない
- 表の {マージ先} は、対象の PR の実際のマージ先（`base_ref`）である。質問を組むコードの呼び出し元が PR から読んで渡し、設定の本番のブランチ名で置き換えない
- 手動の届け先の文は、形によらず、設定の `deliveries` の本番の手動の行（`kind: manual`）から組む。これまでの形の表は、モバイルアプリのストアへの提出を「deliveries の手動の行」と説明しており、提出の有無と提出先を決めるのは設定である。形の行の固定の文（「アプリをストアの審査に提出」など）を使うと、手動の行が無い構成や、提出先がストアでない構成で、設定で予定していない提出を承認させる。そこで、形の表の列 `approve` のうち手動の提出を述べる文（`mobile`・`procedure`・`document` の行）は消し、`approve` は自動の反映を述べる `service` の行だけに残す
  - 本番の手動の行が 1 つも無ければ、手動の届け先の文を付けない
  - 手動の行があれば、その `target` をすべて書く。形によって書く行を選ばない
  - 自動の行と手動の行の両方があっても、手動の届け先の文は「並べる順」の 3 の位置（タグの作成の後）に置く。`approve` を使う `service` のように「届く先:」の括弧が無い文でも、置く位置は変わらない
- マージ先が本番のブランチと異なる PR は、表の先頭の行で決まり、下の行（タグ・GitHub Release・手動の届け先）を当てない。本番への配布、タグの作成、ストアへの提出は、その PR のマージでは起きないためである。これらの操作は、本番のブランチ宛ての PR の質問にだけ載る

文型の全体は今のまま「リリースの Pull Request #{n}（{題}）を承認し、{操作}してよいですか」である。選択肢「承認する」の説明は「リリースの Pull Request を承認し、{操作}します」になる。形が設定に無い・表に無い・扱わない形のときは、今と同じく `FormMissing` で質問も資料も作らずに止まる。

承認資料の届き方の行は、質問と同じ {操作} に、利用者が受け取る経路を続けた「- 届き方: {形の表示名}: {操作}。{受け取り方}」にする。受け取り方は、形の表の新しい列 `pickup` に置く。この列は、マージやタグの後に利用者が自分で取りに行く形にだけ持たせる。

- `package-plugin` の `pickup` は「パッケージの登録先やマーケットプレイスから利用者が取得する」にする。これまでの `reach` の後半の文である。ai-plugins の資料から、利用者の取得経路が消えないようにするためである
- `pickup` を持たない形では、行を「- 届き方: {形の表示名}: {操作}」で終える。届け先は {操作} の括弧に入っている
- 列 `reach` は、届き方の行に使わなくなるので消す

### マージする主体

この設計では、`present` と `answer` は、次の表で決めたマージする主体を使う。表の上の行ほど優先する。マージする主体の値は、表の「値」の列の 5 つだけを使う。`present` の `outputs.merger`、提示のコメントの「マージする主体:」の行、CD の workflow と `ndf ci merge` の判定が比べる値、手順 3 のマージのコマンドの分岐は、どれもこの値で書く。

| 条件 | マージする主体 | 値 | `present` の回答の経路 | 写し（`ndf:merge-approval`） |
| --- | --- | --- | --- | --- |
| `approval.via` が `review` | GitHub のレビューと、今の経路のマージ | `review` | 返さない（今のまま） | 書かない |
| `merge.actor` が `human` | 人 | `human` | 返さない（今のまま） | 書かない |
| `release.cd` が設定され、PR を workflow が扱う（マージ先が本番ブランチで、`release_strategy` が `trunk` ならリリースブランチの書式の head。`release-steps approval-check` が `not_applicable` を返さない PR） | workflow の `release-steps merge` | `release.cd.merge_on` で `workflow` か `workflow_dispatch`（下の表） | 返す | 書かない |
| 上のどれにも当たらない（`release.cd` が `null`、または workflow が扱わない PR） | 会話のセッションが打つ `ndf ci merge` | `ndf_ci_merge` | 返す | 本番へ反映されるときだけ書く（I4） |

- `workflow` と `workflow_dispatch` は、どちらも「workflow の `release-steps merge` がマージする」に当たる。違いはマージの起動のしかただけである。CD の workflow の判定は、提示が固定した値と判定の時点で決め直した値が、どちらもこの 2 つのどちらかで、かつ互いに同じときだけ承認と数える

- 4 行目の後半は、ai-plugins の版を上げない `main` 宛ての PR（[#4621](https://github.com/devbasex/ai-plugins/issues/4621) の 2 つ目の症状）に当たる。workflow はこの PR の証跡を処理しないので、会話のセッションが `ndf ci merge` でマージする
- workflow が扱うかの判定は `release-steps approval-check` と同じ規則を 1 つの関数にまとめて共有し、2 か所に書かない

これまで、workflow がマージする場合も、マージの起動のしかたは利用先で違った。ai-plugins の workflow（`.github/workflows/release-cd.yml`）は、承認の証跡のコメントで起動し、そのままマージしていた。一方、利用先向けのテンプレート（`skills/release/assets/workflows/ndf-release.yml`）は `workflow_dispatch` だけで、承認の後に `step=merge` を手で起動していた（[release-workflow.md](../plugins/ndf/skills/release/references/release-workflow.md) の手順 4）。

この設計では、設定の `release.cd` に `merge_on` を足し、起動のしかたを宣言から読む。

| `release.cd.merge_on` | 起動のしかた | `present` が返すもの |
| --- | --- | --- |
| `approval_comment` | 承認の証跡のコメントで workflow が起動し、マージする | `outputs.merger` が `workflow`。会話のセッションは何も打たない |
| `dispatch` | 会話のセッションが承認の記録の後に workflow を起動する。workflow は、この設計で更新したテンプレート（`approval` の入力を宣言する）である | `outputs.merger` が `workflow_dispatch`。承認の後のマージのコマンドは `ndf release-steps dispatch-merge --repo <ベースリポジトリ> --pr <番号> --approval <回答の正本のコメントの ID>` である（下の「`present` と `answer` の結果」） |
| 書かない（`release.cd` はある） | これまでどおり、承認の後に `step=merge` を手で起動する。workflow は更新の前のテンプレートかもしれない | `outputs.merger` が `workflow_dispatch`。`next` は返さない。会話のセッションは、`release-workflow.md` の手順 4 のとおり `gh workflow run <cd.workflow> --repo <ベースリポジトリ> -f step=merge -f pr=<番号>` を自分で打つ（`approval` の入力を送らない）。`<ベースリポジトリ>` は `present` が固定したリポジトリ（下の「リポジトリと PR 番号の固定」）で、`present` と `answer` の `outputs.repo` で返す |

**従来のテンプレートからの移行**: これまでの導入手順は、テンプレートを利用先の `.github/workflows/` へコピーさせていた。NDF を更新しても、コピー済みの workflow に `approval` の入力は足されない。GitHub は宣言に無い入力を受けると起動の要求を拒むので、更新の前の workflow へ `dispatch-merge` が `approval` を送ると、承認を記録した後のマージへ進めない。そこで、この設計では、`approval` を送るかを宣言の `merge_on: dispatch` だけで決める。

- `merge_on` を書かない設定は、更新の前のテンプレートとみなし、`dispatch-merge` を返さない。会話のセッションは、これまでの手動の起動（`approval` を送らない）でマージを進める。この場合は同じ承認での起動の重なりを防げないが、これまでと同じ振る舞いである
- 移行の手順は次の 2 つで、この順に行う。(1) 利用先の workflow を、この設計で更新したテンプレートで置き換える（`approval`・`dispatch` の入力・`run-name` が入り、`uses:` の参照を承認ごとの `concurrency` を持つ NDF のタグへ上げる）。(2) `.ndf/project.json` の `release.cd` に `merge_on: dispatch` を書く。順を逆にすると、(1) までの間 `dispatch-merge` が拒まれる
- `release-workflow.md` の手順 4 と、テンプレートの説明に、この 2 つの手順を書く。NDF の更新の変更履歴の「移行の手順」にも載せる
- 試験では、`release.cd` があり `merge_on` を書かない設定で、`present` と承認の `answer` が `outputs.merger: workflow_dispatch` を返し、`next` に `dispatch-merge` を返さないことを確かめる。作業場所の `origin` をフォークにした同じ設定で、`present --repo <上流>` と承認の `answer` が `outputs.repo` に上流のリポジトリを返すことも確かめる
- `--repo` を省くと、`gh workflow run` は作業場所の `origin` のリポジトリの workflow を起動する。`origin` がフォークの作業場所では、フォークの workflow に上流の PR の番号を渡し、承認した上流の PR のマージへ進めない

- `dispatch-merge` は、この設計で足すサブコマンドである。マージ先の設定の `cd.workflow` を起動する要求（REST の `POST /repos/{repo}/actions/workflows/{workflow}/dispatches`）を、同じ承認に対して 1 回だけ送る。`gh workflow run` を直接返さないのは、結果 JSON のコマンドの先頭が `ndf` に限られる（`result.schema.json` の `command`）ためである。会話のセッションが打つ CLI は 1 回で、`gh workflow run` を打つ場合と回数は変わらない
- この要求は、起動する workflow のファイルを読むブランチ（`ref`）を必須とする（[GitHub REST API](https://docs.github.com/ja/rest/actions/workflows#create-a-workflow-dispatch-event) ）。`ref` には、ベースリポジトリの既定のブランチを使う。利用者が手で起動していた `gh workflow run` も、`--ref` を省くと既定のブランチを使うためである。既定のブランチの名前は、設定を読む `branch_file` の照会に `defaultBranchRef { name }` を載せて同じ要求で得る（`branch_file_with`）。下の打ち直しの判定に使う PR の `merged`・`isInMergeQueue`・`mergedAt` と、後処理の完了の記録と照らす `headRefOid` も、同じ照会に載せる。照会の回数は増えない
- 送る本文は `{"ref": "<既定のブランチ>", "inputs": {"step": "merge", "pr": "<番号>", "approval": "<回答の正本のコメントの ID>", "dispatch": "<起動の意図の記録のコメントの ID>"}, "return_run_details": true}` である。`dispatch` は、この起動の要求から作られた実行を見分けるための入力で、下の「起動の要求の記録」の意図の記録のコメントの ID を入れる。要求には API の版の見出し `X-GitHub-Api-Version: 2022-11-28` を付ける。`return_run_details` を宣言するのはこの版で、`2026-03-10` 版はこの項目を廃止して常に実行の ID を返す（[GitHub REST API の変更](https://docs.github.com/en/rest/about-the-rest-api/breaking-changes) ）。応答の扱いは下の「起動した実行の特定と結果の受け取り」に書く。`inputs` の値はどれも文字列で送る。`approval` は下の打ち直しの判定に使う入力で、`dispatch` とともにテンプレート（`ndf-release.yml`）の `workflow_dispatch` の `inputs`（どちらも文字列・省略可）に足す。GitHub は宣言に無い入力を受けると要求を拒むためである。`dispatch` は実行の名前にだけ使い、共通の workflow へは渡さない
- `approval` は、実行の名前と同時実行制御に使うだけでなく、マージの判定まで渡す。古い承認で起動した実行が待っている間に別の承認が記録されると、古い実行が別の承認でマージし、どの承認でマージしたかが実行の記録と食い違うためである
  - テンプレート（`ndf-release.yml`）は、`inputs.approval` を、呼び出す共通の workflow（`.github/workflows/ndf-release-reusable.yml`）の入力 `approval` へそのまま渡す。共通の workflow は `workflow_call` の `inputs` に `approval`（文字列・省略可）を足し、`step` が `merge` で値があるときだけ、`ndf release-steps merge --approval <ID>` を打つ
  - `workflow_dispatch` の入力は、書き込み権限を持つ人なら任意の文字列で起動できる。この workflow は本番へマージする権限を持つので、入力を `run:` の中へ `${{ inputs.approval }}` で直接展開しない。展開すると、細工した文字列でランナー上のシェルコマンドを実行できる。そこで、共通の workflow は次の順に扱う
    - 値は `env:`（`APPROVAL: ${{ inputs.approval }}`）で渡し、シェルでは `"$APPROVAL"` と引用して使う。`run-name` と `concurrency` の `group` は式の展開だけでシェルを通らないので、そのままでよい
    - `release-steps merge` を打つ前に、値が 1 文字以上の数字だけ（`^[0-9]+$`）であることを確かめる。満たさなければ、`release-steps merge` を打たずにジョブを失敗で終える
    - `release-steps merge` も `--approval` を整数として受け、整数でなければ `invalid` で止まる（workflow の外から打つ場合に備える）
  - `release-steps merge` は、`--approval` を受けたら、マージを送る直前の `land.approval_state` の判定で、承認と数えた正本がその ID のコメントであるときだけ進む。数えた正本が別のコメントか、承認と数えなければ、マージせずに承認待ちで止まり、理由に「指定された承認は、この PR の今有効な承認ではない」と書く
  - `--approval` を受けないときの扱いは、判定で読んだマージ先の設定の `release.cd.merge_on` で分ける。共通の workflow は値の有無で `--approval` を渡すかを決めるだけで、この分岐を持たない。判定を CLI の 1 か所に置き、`dispatch` を書いたリポジトリでも、値の有無だけで最新の承認へ進む実装にしないためである

    | `merge_on` | `--approval` | `release-steps merge` の扱い |
    | --- | --- | --- |
    | `dispatch` | 受けた | 上の箇条のとおり、その ID の承認だけで進む |
    | `dispatch` | 受けない（`approval` の入力を省いた手動の起動など） | マージの判定へ進まずに `invalid` で止まる。理由に「この設定では承認の ID を指定して起動する。`ndf release-steps dispatch-merge` で起動する」と書く。最新の別の承認で本番へマージしないためである |
    | 書かない（従来のテンプレート） | 受けない | これまでどおり最新の有効な承認で判定する |
    | 書かない | 受けた | 上の 1 行目と同じく、その ID の承認だけで進む（ID を指定した起動は、指定のほうを優先する） |
    | `approval_comment` | どちらでも | これまでどおり（承認のコメントでの起動。`--approval` は渡さない） |

  - 試験では、`merge_on: dispatch` の設定で `--approval` を付けずに `release-steps merge` を打つと、有効な承認があってもマージせずに `invalid` で止まることを確かめる。`merge_on` を書かない設定では、同じ起動が最新の有効な承認でマージへ進むことも確かめる
- 試験では、`dispatch-merge` が送る要求の宛先と本文が上の形になることと、`ref` が照会の応答の既定のブランチから取られることを確かめる。また、承認 A で起動した `release-steps merge --approval A` の判定の前に、同じ PR へ承認 B を記録すると、マージせずに承認待ちで止まることを確かめる
  - workflow の定義を読む試験で、`inputs.approval` が `run:` の本文に式として現れず `env:` から渡されること、`release-steps merge` の前に数字だけかを確かめるステップがあることを確かめる。`release-steps merge --approval 'x; echo'` が `invalid` で止まることも確かめる

**`dispatch-merge` の打ち直し**: 承認の記録の直後にセッションが入れ替わると、会話のセッションは手順 1 の `present` を打ち直し、同じ承認から `dispatch-merge` をもう一度打つ。そのたびに workflow を起動すると、同じ承認からマージの実行が重なる。そこで、`dispatch-merge` は起動の前に、同じ承認で起動した実行があるかを確かめる。

- `present` と `answer` が返す `dispatch-merge` のコマンドに、`--approval <回答の正本のコメントの ID>` を入れる
- テンプレートの workflow は、実行の名前（`run-name`）を `ndf merge pr=<番号> approval=<回答の正本のコメントの ID> dispatch=<起動の意図の記録のコメントの ID>` にする（`step` が `merge` のときだけ）。名前から PR・承認と、どの起動の要求から作られた実行かを特定できるので、起動した実行を API の一覧で見分けられる。承認の正本は PR と HEAD に結び付くので、この 2 つで PR・HEAD・承認の記録が決まる
- `dispatch-merge` は、起動の前に、同じ承認で起動した実行を workflow の実行の一覧（[GitHub の workflow 実行一覧](https://docs.github.com/en/rest/actions/workflow-runs#list-workflow-runs-for-a-workflow) 。`GET /repos/{repo}/actions/workflows/{workflow}/runs`）から探す。探す範囲と見分け方は次のとおりにする。範囲を絞らずに先頭のページだけを読むと、同じ承認の実行がそのページに無いときに未起動とみなし、起動の要求と workflow の実行が 1 回ずつ増える（Value 2）
  - 絞り込みは `event=workflow_dispatch` と `created=>=<回答の正本のコメントの投稿時刻>` にする。同じ承認の実行は、その承認を記録した後にしか起動されないためである。絞り込んだ一覧を、`per_page=100` で最後のページまで読む。ふつうは 1 ページで終わる
  - 実行の見分けには、各実行の `display_title`（`run-name` を展開した文字列）を使う。`ndf merge pr=<番号> approval=<回答の正本のコメントの ID> dispatch=<1 文字以上の数字>` の形に 1 字も違わず合うもの（正規表現 `^ndf merge pr=<番号> approval=<ID> dispatch=[0-9]+$`）だけを同じ承認の実行とする。`dispatch=` の値で、同じ承認の実行のうち、どの意図の記録から起動した実行かを見分ける
  - 実行の状態は、`status` が `completed` でなければ未完了とする。`requested`・`waiting`・`pending`・`queued`・`in_progress` のどれも未完了に数える。`completed` の実行は `conclusion` で分ける
- 振る舞いは、同じ照会で読んだ PR の状態（マージ済みか・キューにあるか）と、同じ承認の実行の状態の組で、次の表のとおりに決める。表の上の行ほど優先する

  | PR の状態 | 同じ承認の実行 | 振る舞い | `outputs.dispatch` |
  | --- | --- | --- | --- |
  | どれでも | 未完了の実行がある | 起動の要求を送らず、下の箇条の順で選んだ 1 件の実行の URL と ID を返す | `running` |
  | マージ済み | 同じ承認の後処理の完了の記録（下の箇条）が PR にある | 起動の要求を送らず、記録を書いた実行の URL を返す | `done` |
  | マージ済み | 後処理の完了の記録が無い（成功で終わった実行がある場合を含む） | 起動の要求を送る。起動した `release-steps merge` は、マージ済みからの再開（`Lander._resume_merged`）で、ベースへ戻す PR のマージと、不足した記録を補う。この行の起動は、通算の期限では抑えず、後処理の枠の回数の上限だけで抑える（下の「同じ承認での起動し直しの上限」） | `dispatched` |
  | 未マージで、キューにある | 完了した実行だけか、無い | 起動の要求を送らず、`next` にキューの完了を待つ `--wait-queue`（下の「起動した実行の特定と結果の受け取り」）を返す | `queued` |
  | 未マージで、キューに無い | 完了した実行だけか、無い（成功で終わった実行を含む） | 起動の要求を送る（同じ承認でのマージのやり直し） | `dispatched` |

  - PR がマージ済みというだけでは `done` にしない。本番の PR をマージした直後に workflow が止まると、ベースへ戻す PR と記録が残るためである。成功で終わった実行があることも、`done` の根拠にしない。キューへの追加だけで成功で終わる実行は、戻す PR と記録を済ませていない。その実行を Actions が完了と扱うより先にキューがマージすると、実行の終わった時刻（一覧の `updated_at`）が PR のマージの時刻（`mergedAt`）より後になり、時刻を比べても、後処理まで済ませた実行と見分けられない。2 つの時刻が同じ秒の場合も、どちらとも決められない
  - そこで、この設計では、後処理まで終えたことを示す結果を workflow から PR に残し、`done` はその結果だけで決める。この結果を、以下「後処理の完了の記録」（マーカー `ndf:release-merge-done`）と呼ぶ
    - 書く時点: `--approval` を受けた `release-steps merge` は、本番の PR のマージ、ベースへ戻す PR のマージ、その設定で要るリリースの記録（人のマージの記録・迂回の記録）をすべて終えた後、成功で終わる直前に 1 件書く。戻す PR が要らない方式と、戻す差分が無い場合は、戻す PR を済んだものとして扱う。マージ済みからの再開（`Lander._resume_merged`）で残りを補った場合も同じく書く。キューへの追加だけで終わる実行と、戻す PR か記録のどれかが残った実行は書かない
    - 書く値: PR の番号、マージした HEAD、`--approval` の ID、書いた実行の ID（`GITHUB_RUN_ID`）と URL
    - 数える条件: 次の 4 つをすべて満たし、編集されていないコメントだけを数える。(a) 書いた PR の番号が、対象の PR の番号と同じ。(b) 書いたマージした HEAD が、対象の PR のマージした HEAD（PR の照会で読む `headRefOid`。マージ済みの PR では変わらない）と 1 字も違わない。(c) `--approval` と同じ ID を持つ。(d) 書き手が write 以上の権限を持つ（`hub.trusts` の判定）。(a) と (b) を条件に入れるのは、別の PR か別の HEAD をマージした実行の記録を根拠に `done` を返さないためである（確かめていないものを済んだと記録しない）。(d) を見るのは、workflow が `release_token` で書くので、会話のセッションの token と同じアカウントとは限らないためである。PR の `headRefOid` は、既定のブランチ・`merged`・`isInMergeQueue` を読む同じ照会に載せるので、照会の回数は増えない
    - 判定の置き場: この 4 つの条件は、1 つの純粋な関数（`approval_decide.merge_done`。コメントの一覧・PR の番号・マージした HEAD・承認の ID・書き手を信用するかの判定を受け、数えた記録か無しを返す）だけに置く。書き手の信用の判定には `hub.trusts` を渡す。CLI にも workflow にも、同じ条件を別に書かない
    - 使う所: 次の 3 か所が、どれも上の関数を呼んで同じ記録を読み、`done` にするか、マージの判定を省くかを決める。(1) `dispatch-merge` の起動の前（上の表。`--recheck` も同じ）。(2) `--wait-run` の完了の後（下の「起動した実行の特定と結果の受け取り」の表）。(3) `--approval` を受けた `release-steps merge` の最初（下の `concurrency` の箇条）。3 か所とも NDF の CLI の中なので、workflow の手順に条件を書き直す必要が無い
    - 費用: 書き込みは、リリース 1 件につき 1 回増える（REST の書き込み +1）。`dispatch-merge` と `--wait-run` は、PR がマージ済みのときだけコメントの一覧（REST）を 1 回読む。PR が未マージのときは、承認の有効性を見るために読む一覧を使うので増えない。`release-steps merge` は、マージの判定のために読むコメントの一覧を先に読んで使うので増えない。完了の記録が見つかったときだけ、書き手の権限の照会（`hub.trusts`。書き手 1 人につき最大 1 回）が増える
    - 試験では、キューへの追加だけで成功で終わった実行の後、その実行が完了と扱われる前にキューがマージした一覧（`updated_at` が `mergedAt` より後）で `dispatch-merge` を打つと、`done` を返さずに起動の要求を送ることを確かめる。`updated_at` と `mergedAt` が同じ秒の一覧でも、完了の記録があれば `done` を返し、無ければ起動の要求を送ることを確かめる。`release-steps merge` が、戻す PR を残して終わった再開では完了の記録を書かないことも確かめる。PR の番号か HEAD が違う完了の記録（同じ承認の ID を持つものを含む）だけがある一覧では、`dispatch-merge`・`--wait-run`・`release-steps merge` のどれも記録を数えないことを、`approval_decide.merge_done` の試験で確かめる
  - 成功で終わったのに PR が未マージなのは、キューへ追加した後にキューの検査で外れた場合か、`release-steps merge` が承認待ちで何もせずに終わった場合である。前者だけを同じ承認で起動し直す。後者を起動し直しても同じ理由で止まり、起動の要求と workflow の実行が 1 回ずつむだになる（Value 2）
  - **同じ承認での起動し直しの上限**: 承認が有効なまま原因の残る失敗が続くと、表の `dispatched` の行と `--wait-run` を繰り返し、同じ承認のたびに起動の要求・ランナーの実行・待ちの CLI が 1 回ずつ増える（Value 2 の「繰り返しの上限に当たれば手を広げずにやめる」）。そこで、`dispatch-merge` は、起動の要求を送る前に、毎回次の 2 つを見る。どちらも、表を決めるために読んだ実行の一覧と PR のコメントの一覧から数え、読み取りは増えない
    - 数える単位: 実行の一覧に載った実行ではなく、下の「起動の要求の記録」の意図の記録（同じ `--approval` の ID を持つもの）を、起動の要求を 1 回送ったものとして数える。意図の記録は要求を送る直前に書くので、応答を受け取れなかった要求、サーバーエラーの要求、`204` で受け付けられた要求も、実行が一覧に載る前から数えられる。実行の一覧だけで数えると、一覧が空のままの間はどちらの上限も働かず、`--redispatch` を選ぶたびに起動の要求とコメントの書き込みが上限なく増えるためである。意図の記録のうち、その記録から起動した実行（実行の名前の `dispatch=` の値がその記録の ID。下の「`dispatch-merge` の打ち直し」の見分け方）が取り消し（`cancelled`）で終わったものは数えない。取り消しは同じ承認の重複の後始末だからである。拒否の応答の記録を持つ意図の記録は数える。拒否の原因が残っていれば、送り直しても同じ応答になるためである
    - 回数の枠は、PR を本番へ入れるための枠と、本番へ入った後の後処理の枠に分ける。意図の記録の投稿時刻が PR のマージの時刻（照会で読む `mergedAt`）より前ならマージの枠、後なら後処理の枠に数える。PR が未マージなら、すべてマージの枠である。`dispatch-merge` は、PR の状態を読んでから意図の記録を書くので、マージ済みを見て書いた記録は必ず `mergedAt` より後になり、どちらの枠かが決まる
    - 回数: 起動の要求を送ろうとする枠に、既に数えた意図の記録が、最初の 1 回と上限（`contracts/limits/release.dispatch-retry.json` の回数。1 にする）の和以上あれば、起動しない。どちらの枠も同じ回数を使う。枠を分けるのは、初回のキューの検査で外れ、許された 1 回の起動し直しでキューに入ってマージされた PR でも、後処理の初回の起動を拒まないためである。1 つの枠で数えると、その PR は本番へ入ったのに、ベースへ戻す PR とリリースの記録が残る。後処理の枠にも上限があるので、マージの後に同じ原因で失敗し続ける実行も、際限なく起動し直さない
    - 起動を決めるのは、PR がマージ済みで後処理の完了の記録があるとき（`done`）以外だけなので、数える起動の要求はどれも、目的を果たしていない要求である
    - 通算の期限: PR が未マージのときだけ、同じ承認の最初の意図の記録の投稿時刻から、`ci_budget` の既定の秒（`--wait-run` の上限と同じ値）を過ぎたら起動しない。PR がマージ済みで後処理の完了の記録が無いとき（後処理の起動）は、期限を過ぎていても起動し、後処理の枠の回数だけで抑える。本番へ入った PR の後処理は、待ちが長引いたことと関係なく済ませる必要があり、期限で抑えると、戻す PR と記録を補う経路が残らないためである
    - どちらかに当たれば、起動の要求を送らずに `stopped` で終え、`next` を返さない。理由には、最後に完了した実行の URL（実行が無ければ最後の意図の記録の URL）と、原因を直した後に資料を作り直して承認を取り直すことを書く。停止の種別は `ci_pending` にしない（手順 4 の表で、期限切れと見分けるため）。新しい承認は別のコメントの ID を持つので、回数と期限はその承認の意図の記録から数え直す
    - 試験では、同じ承認で失敗した実行が 2 件ある一覧で `dispatch-merge` を打つと起動の要求を送らずに `stopped` を返すこと、取り消された実行の意図の記録だけでは上限に数えないことを確かめる。意図の記録が 2 件あり、どちらにも応答の記録が無いか `204` の応答の記録しか無く、実行の一覧が空の状態で `--redispatch` を付けた `dispatch-merge` を打つと、起動の要求もコメントも書かずに `stopped` を返すことを確かめる。マージの枠を使い切った後にキューが PR をマージした状態で `dispatch-merge` を打つと、後処理の初回の起動の要求を送ることを確かめる。PR がマージ済みで、後処理の実行が 2 件とも失敗した一覧では、起動の要求を送らずに `stopped` を返すことを確かめる
- そこで、`dispatch-merge` は、PR が未マージのときは、上の表で起動を決める前に、`--approval` の承認が今も有効かを判定する。判定は CD と同じ関数（`approval_decide.judge`。「CD の workflow が正本を数える条件」）で、承認と数えた正本が `--approval` のコメントであるかを見る
  - 有効でなければ、起動の要求を送らずに `approval_stale` で止まり、`outputs.stale`（`user`・`mvv`。「古い承認の理由の返し方」）を返す。会話のセッションは、手順 4 の表で資料を作り直して承認を取り直す。先の実行が承認待ちで終わったかを実行の記録から読み取る必要は無い
  - 有効なら、上の表のとおりに進む。成功で終わったのに未マージの実行があれば、キューの検査で外れた場合とみなして起動し直す
  - 判定に使うコメントの一覧の読み取り（REST）が 1 回増える。設定は、既定のブランチを読む照会の応答（マージ先の本文と oid）を使い、増やさない。増える読み取りは、むだな起動の要求と workflow の実行（ランナーの起動と NDF の導入を含む）より小さい
  - 試験では、承認の後にマージ先の設定を変えてから `dispatch-merge` を打つと、起動の要求を送らずに `approval_stale` と `outputs.stale: user` を返すことを確かめる。先の実行が成功で終わって PR が未マージでも、承認が有効でなければ起動し直さないことも確かめる
- 起動の要求を送ってから実行が一覧に載るまでの数秒の間に打ち直した場合は、この確かめでは見分けられない。その場合に備え、承認ごとの `concurrency`（`cancel-in-progress` は偽）を足す。[GitHub Actions の同時実行制御](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#concurrency) では、同じ `group` の実行中の 1 件は続き、待機できるのは 1 件だけで、待機中の実行は後から起動した実行で置き換わる（取り消される）
  - `group` に承認の ID まで入れるのは、置き換わって取り消されるのを同じ承認の重複した実行だけにするためである。最初に起動した実行は実行中のまま続き、取り消されない
  - **置き場は共通の workflow（`.github/workflows/ndf-release-reusable.yml`）である。** これまでの共通の workflow は、最上位の `concurrency` の `group` を `ndf-release-<リポジトリ>-<step>` にしており、`merge` の実行はリポジトリに 1 つのグループに入る。テンプレートの側にだけ承認ごとのグループを足しても、呼ばれた共通の workflow のこのグループで、別の PR や別の承認の待機中の実行が後から起動した実行に置き換わり、先の PR のマージが止まる。そこで、共通の workflow の `group` を次のとおりに変える
    - `step` が `merge` で `approval` があるとき: `ndf-merge-<リポジトリ>-<PR の番号>-<approval>`
    - `step` が `merge` で `approval` が無いとき（`merge_on` を書かない設定の手動の起動）: `ndf-merge-<リポジトリ>-<PR の番号>`。PR ごとに分け、別の PR の待機中の実行を取り消さない
    - `assemble` と `publish` はこれまでの式のまま変えない
  - テンプレート（`ndf-release.yml`）には `concurrency` を足さない。呼び出し側と呼ばれる側で同じ `group` を使うと、呼ばれる側の実行が、同じグループにいる呼び出し側の実行の終わりを待つ形になり、進まないためである。テンプレートは `run-name` と入力だけを足し、承認ごとのグループは、テンプレートの `uses:` の参照（NDF のタグ）を上げると共通の workflow から入る
  - **取り消しを見つけた後の再開**: グループを承認ごとに分けた後も、待機中の実行が取り消されるのは、同じ承認の後の実行に置き換わった場合か、人が Actions の画面で取り消した場合である。`--wait-run` が、待っている実行の `conclusion` が `cancelled` だと読んだときは、次の順に決める
    1. 同じ承認の実行を一覧から引き直す（下の箇条）。未完了の実行があれば、その実行を待ちに移す（置き換わった場合）
    2. 未完了の実行が無ければ、起動の要求は送らず、`stopped` と、`next` に待ちのフラグを付けない `dispatch-merge`（受けた `--deadline` を引き継ぐ）を返す。会話のセッションは手順 4 の表の「`next` がある」の行のとおりに打つ。起動し直すかと回数は、その `dispatch-merge` が「同じ承認での起動し直しの上限」で決める（取り消された実行の要求も回数に数える）
  - 試験では、同じリポジトリの別の PR（または同じ PR の別の承認）の実行が待機している間に、もう 1 件の `merge` を起動しても、先の実行が取り消されないことを、共通の workflow の `concurrency` の式を展開して確かめる（workflow の定義を読む試験で、実行はしない）。テンプレートに `concurrency` が無いことも同じ試験で確かめる
  - 待機していた実行は、先の実行が終わった後に動く。`concurrency` は重なりを直列にするだけで、2 件目の起動の要求とランナーの実行は防げない。そこで、`--approval` を受けた `release-steps merge` は、マージの判定より前に、同じ承認の後処理の完了の記録（上の箇条）が PR にあるかを `approval_decide.merge_done` で見る。記録があれば、マージの判定へ進まずに成功で終える。成功で終わった先の実行があるだけでは終えない（理由は上の表の「マージ済み」の 2 行と同じ）。記録が無ければ、これまでどおりマージの判定へ進む。この確かめの契約は次のとおりにする
  - 置き場: workflow には条件を書かず、NDF の CLI の中で、`dispatch-merge` と `--wait-run` と同じ関数を呼ぶ。workflow の手順で同じ条件を `gh api` と `jq` で書き直すと、`hub.trusts` の規則（`OWNER` をそのまま信用し、権限を照会するのは `MEMBER`・`COLLABORATOR` だけ）と、書き手ごとに権限を照会する手順とで、同じ記録の判定が食い違うためである
  - 動かす実行: `--approval` を受けた `release-steps merge` だけ。`--approval` を受けない実行（`merge_on` を書かない設定の手動の起動、ai-plugins の承認のコメントでの起動）では見ず、読み取りも増やさない。初回の実行でも見る（自分が初回かは記録を読むまで分からないため）
  - 読むもの: マージの判定のために読む PR のコメントの一覧を先に読み、その一覧を関数に渡す。記録が見つかったときだけ、書き手の権限を `hub.trusts` で照会する。トークンは `release-steps merge` がこれまで使うものを使い、workflow の権限は足さない
  - 移行: workflow の手順は増えないので、上の「従来のテンプレートからの移行」の (1) で置き換える workflow の中身は、`approval`・`dispatch` の入力・`run-name` と、`uses:` の参照の NDF のタグだけである（`concurrency` は共通の workflow の側にある）
  - 読み取りに失敗したら、記録が無いものとしてマージの判定へ進む。重複した実行は `release-steps merge` がマージ済みからの再開として扱うので、マージは重ならない。止めずに進むので、読み取りが失敗しても承認後のマージは止まらない
  - 起動の要求そのものを排他にする案（ロックを取ってから送る）は採らない。下の「起動の要求の記録」があれば、打ち直しのほとんどは、実行が一覧に載る前でも要求を送らずに済む。残るのは、同じ承認の 2 つの `dispatch-merge` が、どちらも意図の記録を書く前に一覧とコメントを読んだ場合だけで、その重なりは `concurrency` と上の `release-steps merge` の確かめで後片付けされる。ロックは、取ったまま止まったときの後始末が要る
  - 費用: 一覧に載る前に打ち直した場合と `--redispatch` で起動し直した場合は、起動の要求と、NDF を導入して `release-steps merge` の最初の確かめで終わるランナーの実行が、1 回ずつ増える。NDF の導入より前に終える案（workflow の手順で判定する）より、重複した実行のランナーの時間が NDF の導入の分だけ長い。この重複は上の 2 つの場合だけに起き、ふだんのリリースでは起きないので、判定を 1 か所に置くことを優先する。マージの判定は増えない
  - 試験では、先の実行が後処理の完了の記録を書いた後に、待機していた実行の `release-steps merge --approval <ID>` を動かすと、マージの判定へ進まずに成功で終わることを確かめる。先の実行がキューへの追加だけで成功で終わり、記録が無い場合は、マージの判定へ進むことも確かめる。どちらも偽の GitHub で確かめ、workflow は動かさない
  - `dispatch-merge` が `running` で返す実行は、`status` が `in_progress` の実行を優先する。作成時刻が最も早い未完了の実行が、実行中とは限らないためである（先の実行が `queued` のままランナーを待つ間に、後の実行も待機に入る場合など）。待機中の実行の URL を返すと、その実行が後の重複で取り消されたときに、利用者が開いた URL の実行が消える
  - `in_progress` の実行が無ければ、未完了のうち最も遅く作られた実行を返す。同じ `group` で待機できるのは 1 件だけで、後から起動した実行が残るためである
  - 返した実行が取り消された（`conclusion` が `cancelled`）ときは、同じ `--approval` で `dispatch-merge` を打ち直す。打ち直しは、残っている同じ承認の実行を一覧から引き直し、表のとおりに返す。起動の要求は、未完了の実行も成功で終わった実行も無いときだけ送る（取り消された実行は完了した実行に数える）。この打ち直しは、下の「起動した実行の特定と結果の受け取り」の `--wait-run` が、取り消しを見つけたときに自分で行う
  - 試験では、`queued` の古い実行と `in_progress` の新しい実行が並ぶとき `in_progress` の実行を返すこと、返した実行が取り消された後の打ち直しが残った実行を返し、起動の要求を送らないことを確かめる
- `outputs.dispatch` は、`result.schema.json` の `outputs` に、値（`dispatched`・`running`・`done`・`queued`）を列挙した文字列として足す
- 試験では次を確かめる
  - 同じ `--approval` で `dispatch-merge` を 2 回打つと、起動の要求が 1 回だけ送られ、2 回目は `running` を返す。同じ承認の実行が一覧の 2 ページ目にあるときも、状態が `waiting`・`pending` のときも、起動の要求を送らない
  - 先の実行が失敗で終わっていれば、2 回目が起動の要求を送る
  - 先の実行が成功で終わり、PR がキューに無く未マージなら、起動の要求を送る。PR がマージ済みでも後処理の完了の記録が無ければ、成功で終わった実行があっても、起動の要求を送る

**起動した実行の特定と結果の受け取り**: 会話のセッションは、起動した実行が終わった後に、マージまで済んだか、承認を取り直す必要があるかを知る必要がある。起動の結果だけでは、どの実行が自分の起動か分からず、承認の後の手順が途中で止まる。そこで、`dispatch-merge` は起動した実行を特定して返し、その実行の終わりを待って結果を返す経路を持つ。

- 起動の要求は、応答に実行の ID と URL を返す指定（`return_run_details: true`）を入れて送る（上の本文）。成功の応答は 2 つの形のどちらかで、どちらも受ける
  - `200` で `workflow_run_id` と `html_url` を持つ応答（github.com）: その値を `outputs.run_id`・`outputs.run_url` で返す（[GitHub REST API](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event) ）
  - `204` で本文の無い応答（`return_run_details` を宣言しない [GitHub Enterprise Server 3.19](https://docs.github.com/en/enterprise-server@3.19/rest/actions/workflows#create-a-workflow-dispatch-event) など）: 実行の ID が分からない。この場合に起動の要求を送り直せるコマンド（`--wait-run` を付けない `dispatch-merge`）を `next` に返すと、会話のセッションが打ち直したとき、初めの実行が一覧に載る前なら起動の要求と実行が 1 回ずつ増える。そこで、`next` には起動の要求を送らない `ndf release-steps dispatch-merge --repo <R> --pr <N> --approval <ID> --wait-listed --deadline <期限の時刻>` を返す（期限は下の「期限の起点」。PR がマージ済みの後処理では `--deadline` を付けない）
  - `--wait-listed` は起動の要求を送らない。待つのは、同じ承認の最も新しい意図の記録（下の「起動の要求の記録」）から起動した実行、つまり実行の名前の `dispatch=` がその記録の ID と 1 字も違わない実行である（見分け方は上の「`dispatch-merge` の打ち直し」と同じ）。その実行が実行の一覧に載るまで一覧を読み直し、載ったらその実行を `--wait-run` と同じく完了まで待つ。同じ承認の以前の実行（`dispatch=` が別の意図の記録の ID）は、一覧にあっても今回の実行とみなさない。承認 ID だけで探すと、キューでマージされた後に後処理を起動したとき、キューへの追加だけで成功で終わった以前の実行を今回の実行として拾い、後処理の実行を待たずに戻るためである
  - 読み直しの間隔は `--wait-run` と同じ（下の箇条）。載るまで読み直す上限（以下「載るまでの上限」）は、最も新しい意図の記録の投稿時刻に、`contracts/limits/release.dispatch-retry.json` の載るまでの秒（初めの値は 300 秒）を足した時刻とする。受け付けられた実行はふつう数秒で一覧に載るので、数分待っても載らなければ、その要求から実行は作られなかったと扱える。`--deadline` を受けていて、それより早ければ `--deadline` とする。投稿時刻は始めに 1 回読むコメントの一覧から得るので、打ち直しても上限は延びない。載るまでの上限に当たった後の扱いは、下の「起動の要求の記録」の表の後の箇条に書く。承認を取り直さずに確かめ直す経路は、下の「期限切れや実行が見つからない後の確かめ直し」にある
  - `running`・`done` でも、一覧で見つけた実行の ID と URL を同じ項目で返す
  - 試験では、`204` の応答で `outputs.run_id` を返さずに `next` に `--wait-listed` を返すこと、`--wait-listed` が起動の要求を 1 回も送らないことを確かめる。キューへの追加だけで成功で終わった同じ承認の実行が一覧にある状態で、後処理の起動が `204` を受けた後の `--wait-listed` が、その実行を返さずに、新しい意図の記録の ID を `dispatch=` に持つ実行を待つことも確かめる
- **起動の要求の記録**: 実行の一覧だけでは、起動の要求をまだ送っていない場合と、受け付けられた実行がまだ一覧に載らない場合を見分けられない。見分けられないまま再開すると、要求を送り直して実行を増やすか、利用者に Actions の画面での確認を頼むことになる（Value 1）。そこで、`dispatch-merge` は、起動の要求を送ったことと、その応答を PR のコメントに残し、会話のセッションを入れ替えても引き継げるようにする
  - 起動の意図の記録（マーカー `ndf:merge-dispatch`）: 起動の要求を送る直前に 1 件書く。`--approval` の ID を書く。このコメントの ID を、起動の要求の入力 `dispatch` に入れる（実行の名前の `dispatch=`）
  - 起動の応答の記録（マーカー `ndf:merge-dispatch-result`）: 応答を受けた後に 1 件書く。意図の記録のコメントの ID と、応答の状態コードを書く。`200` なら実行の ID と URL も書く。応答を受け取れなかったとき（通信の失敗・時間切れ）は書かない
  - 状態コードの分け方: GitHub が要求を処理せずに断ったと分かる `4xx`（`400`・`401`・`403`・`404`・`409`・`422`・`429` など）だけを、確実な拒否とする。`5xx`（`500`・`502`・`503`・`504` など。中継の誤りを含む）は、GitHub が起動を受け付けた後に誤りを返した場合を除けないので、受け付けられたかが確定しないものとし、応答を受け取れなかった場合と同じに扱う。`5xx` も拒否とみなすと、起動の後にサーバーエラーを受けた打ち直しで、初回の実行が一覧に載る前に、同じ承認の起動の要求と workflow の実行が 1 回ずつ増えるためである
  - 数える条件: `--approval` と同じ ID を持ち、token と同じアカウントが書き、編集されていないコメントだけを数える。書くのも読むのも `dispatch-merge` だからである
  - 費用: 読み取りは、承認の有効性か後処理の完了の記録を見るために読む同じコメントの一覧を使い、増えない。書き込みは、起動の要求を送るときだけ 2 回増える（REST の書き込み +2）。打ち直しで起動を省いたときは書かない
  - `dispatch-merge`（待ちのフラグを付けないものと `--recheck`）は、上の「`dispatch-merge` の打ち直し」の表より先に、同じ承認の最も新しい意図の記録を見る（PR がマージ済みで後処理の完了の記録があれば、先に `done` を返す）。その記録から起動した実行（`dispatch=` がその記録の ID）が一覧にあれば、上の表のとおりに進む。一覧に無ければ、その記録と、それを指す応答の記録で、次のとおりに分ける。同じ承認の以前の実行が一覧にあっても、この確かめを省かない。省くと、以前の実行を今回の起動の結果とみなし、今回の記録を参照しないためである

    | 起動の記録 | 分かること | 返すもの |
    | --- | --- | --- |
    | 意図の記録が無いか、応答の記録が確実な拒否の状態コード（`4xx`） | 受け付けられた起動の要求は無い | 上の「`dispatch-merge` の打ち直し」の表のとおり。起動の要求を送る行に当たれば、待ちのフラグを付けない `dispatch-merge` は送る。`--recheck` は送らずに、`stopped` と、`next` に待ちのフラグを付けない `dispatch-merge` を返す |
    | 応答の記録が `200` で実行の ID がある | 受け付けられ、実行が決まっている | 起動の要求を送らず、`next` にその ID の `--wait-run` を返す。実行の状態は、一覧に載る前でも ID で読める |
    | 応答の記録が `204` | 受け付けられたが、実行の ID が分からない | 起動の要求を送らず、`next` に `--wait-listed` を返す。`--wait-listed` の載るまでの上限（意図の記録の投稿時刻から数える）を過ぎていれば、次の箇条のとおりに扱う |
    | 意図の記録だけで応答の記録が無いか、応答の記録が `5xx` | 受け付けられたかが確定しない | 起動の要求を送らず、`next` に `--wait-listed` を返す。受け付けられていれば、ふつうは数秒で一覧に載る。`--wait-listed` の載るまでの上限を過ぎていれば、次の箇条のとおりに扱う |

  - `--wait-listed` が載るまでの上限まで実行を見つけられなかったとき（上限を過ぎた後の確かめ直しを含む）は、利用者に問わず、次の順に扱う。GitHub の障害かを確かめて再起動するかを決めるのは、ワークフローの都合の判断で、利用者に求めないためである（Value 1）
    1. 障害の情報を読む: API の宛先が github.com なら、GitHub の公開の稼働状況の API（`GET https://www.githubstatus.com/api/v2/components.json`。認証は要らない）を 1 回読み、`Actions` の部品の `status` を見る。GitHub Enterprise Server の宛先と、読み取りに失敗した場合は、障害の情報が無いものとして 3. へ進む
    2. 自動で待てる範囲: `Actions` の `status` が `operational` 以外なら、起動の要求を送らずに、実行の一覧の読み直しを続ける。読み直すたびに稼働状況も 1 回読み直す。待つ上限は、PR が未マージなら通算の期限（`--deadline`）、PR がマージ済みなら最も新しい意図の記録の投稿時刻に `ci_budget` の既定の秒を足した時刻である。障害の最中に送り直しても、要求が拒まれるか失われる見込みが高く、起動の要求と意図の記録を回数の枠から減らすだけだからである。待つ間に実行が載れば、その実行を完了まで待つ。`status` が `operational` に戻っても載らなければ、3. へ進む。上限に当たれば、`stopped`（`ci_pending`）で `next` を返さず、理由に、障害の情報の URL（`https://www.githubstatus.com/`）と最後の意図の記録の URL を書く。これは上限に当たった停止で、利用者に選択を求めない
    3. 再送しても安全な範囲: 障害の情報が無いか、`Actions` が `operational` なら、`stopped` と、`next` に `--redispatch` を付けた `dispatch-merge`（受けた `--deadline` を引き継ぐ）を返す。会話のセッションは、手順 4 の表の「`stopped`（`approval_stale` 以外）で `next` がある」の行のとおり、利用者に問わずにそれを打つ。先の要求が遅れて受け付けられていても、同じ承認の `concurrency` と `release-steps merge` の最初の確かめ（後処理の完了の記録を見る）で後片付けされ、マージは重ならない。費用は起動の要求と短い実行が 1 回ずつで、回数は上の「同じ承認での起動し直しの上限」の枠で抑える
  - `--redispatch` は、上の表の「受け付けられたかが確定しない」行と「`204`」の行を、受け付けられた起動の要求が無い行として扱い、起動の要求を 1 回送る。起動し直しの回数と通算の期限は、上の「同じ承認での起動し直しの上限」のとおりに、意図の記録から数えて見る。枠を使い切っていれば送らずに `stopped` で `next` を返さない。これも上限に当たった停止で、利用者に選択を求めない
  - 費用: 稼働状況の読み取り（外部の REST）は、載るまでの上限に当たった後にだけ、1 回か、障害の最中に読み直す回数だけ増える。ふだんのリリースでは増えない。載るまでの上限の秒は `contracts/limits/release.dispatch-retry.json` に置き、ほかから参照する
  - 試験では、意図の記録だけを残して一覧に実行が無い状態で `dispatch-merge` と `--recheck` を打つと、どちらも起動の要求を送らずに `--wait-listed` を `next` に返すことを確かめる。意図の記録が無い状態では、`--recheck` が `next` に待ちのフラグを付けない `dispatch-merge` を返し、それを打つと起動の要求を 1 回送ることを確かめる。`200` の応答の記録がある状態では、一覧に実行が無くても、記録の ID の `--wait-run` を返すことを確かめる。`502` の応答の記録がある状態で待ちのフラグを付けない `dispatch-merge` を打つと、起動の要求を送らずに `--wait-listed` を返し、`422` の応答の記録がある状態では起動の要求を送ることを確かめる。`--wait-listed` が載るまでの上限に当たったとき、偽の稼働状況が `operational` なら `next` に `--redispatch` を返し、`major_outage` なら起動の要求を送らずに読み直しを続け、通算の期限で `next` 無しの `stopped` を返すことを確かめる。稼働状況も偽の応答で返し、外部へは読みに行かない
- `dispatched` と `running` の結果は、`next` に `ndf release-steps dispatch-merge --repo <R> --pr <N> --approval <ID> --wait-run <実行の ID> --deadline <期限の時刻>` を返す。期限は下の「期限の起点」のとおりで、PR がマージ済みの後処理の起動では `--deadline` を付けない。会話のセッションは、これを待ちのコマンドとして背景で 1 回起動する（`waiting.md` の待ち方）
- `--wait-run` は起動の要求を送らない。指定した実行が完了するまで、実行の状態を読む（`GET /repos/{repo}/actions/runs/{実行の ID}`）。読む間隔は、`ndf ci watch` の待ち（`adapters/ci.py` の待ちのループ）と同じ方針 `test-triage.check-wait`（最初の間隔・倍率・頭打ち）にし、同じループを使う。待つ上限は、同じく `contracts/templates/params.json` の `ci_budget` の既定の秒で、同じ承認の最初の意図の記録の投稿時刻から数える（上の「同じ承認での起動し直しの上限」の通算の期限と同じ時刻）。打ち直しや起動し直しで新しい `--wait-run` を打っても、上限は延びない
  - **期限の起点**: PR が未マージの間、同じ承認のどのコマンドも、起点を「同じ承認の最初の意図の記録の投稿時刻」の 1 つに決め、そこに `ci_budget` の既定の秒を足した時刻を期限にする。意図の記録は起動の要求を送る直前に書くので、実行が一覧に載る前から起点が決まり、一覧が空のままでも期限が働く。この時刻は PR のコメントに残るので、初回でも、打ち直しでも、会話のセッションを入れ替えた後の再開でも、同じ値になる。起点を確かめられない場合だけ、下の箇条のとおり別の値を使うか、期限を使わずに返す。PR がマージ済みの後の後処理は、この期限を使わない（下の「マージ済みの PR の後処理」）
  - 期限は `--deadline <期限の時刻（ISO 8601）>` で渡す。`--deadline` を受けたコマンドは、その値をそのまま使い、決め直さない。`next` に待ちのコマンドか、待ちのフラグを付けない `dispatch-merge` を返すときは、受けた値か自分で決めた値を `--deadline` に入れる。`GET /repos/{repo}/actions/runs/{実行の ID}` は指定した実行の作成時刻しか返さないので、`--deadline` を受けた `--wait-run` は起点を求め直さない
  - `--deadline` を受けない `dispatch-merge` は、承認の有効性か後処理の完了の記録を見るために読んだコメントの一覧から、同じ承認の意図の記録のうち最も早い投稿時刻を起点にする。読み取りは増えない。会話のセッションを入れ替えた後の確かめ直し（下の「期限切れや実行が見つからない後の確かめ直し」）も、同じ一覧から同じ起点を得る
  - 同じ承認の意図の記録が無く、自分が起動の要求を送るときは、自分が書いた意図の記録が最初の記録である。書き込みの応答の `created_at` を起点にし、`next` の待ちのコマンドに `--deadline` で付ける。読み取りは増えない
  - 同じ承認の意図の記録が無く、PR がキューにある（表の `queued` の行）ときは、起動しないので実行の作成時刻が得られない。このときは、PR がキューへ追加された時刻（PR の状態と同じ GraphQL で読む `mergeQueueEntry { enqueuedAt }`）を起点にし、`--wait-queue` の `next` に `--deadline` で渡す。キューへ追加した後の `ndf ci merge` の待ちと同じ起点で、読み取りは増えない
  - 同じ承認の意図の記録が無く、PR がキューにも無く、起動もしないとき（下の `--recheck`）は、待たないので期限を使わない
  - 待ちのコマンドが別の待ちへ移るとき（`--wait-run` が取り消しを見つけて同じ承認の実行を引き直すとき、`--wait-listed` が載った実行を待つとき）は、受けた `--deadline` か、上の箇条で決めた期限をそのまま使う。引き直しの一覧の読み取り（取り消し 1 回につき REST 1 回）は、これまでの契約のとおりで、期限のための読み取りは増えない
  - 受けた `--deadline` を過ぎた `dispatch-merge` は、PR が未マージなら、表で起動の要求を送る行に当たっても送らず、`stopped`（`ci_pending`）で `next` を返さない。送っても、その後の待ちが直ちに期限に当たるだけだからである。PR がマージ済みなら、次の箇条のとおり期限では止めない
  - **マージ済みの PR の後処理**: キューの待ちが長引くと、PR がキューでマージされた直後に期限を過ぎることがある。このとき期限で起動を止めると、戻す PR と記録を補う経路が残らない。そこで、期限と、マージ済みの PR の後処理を起動する条件を分ける
    - 期限が抑えるのは、PR が未マージの間の待ち（`--wait-run`・`--wait-listed`・`--wait-queue`）と、マージのやり直しの起動だけである
    - PR がマージ済みで後処理の完了の記録が無ければ、`dispatch-merge` は、受けた `--deadline` も一覧から決めた期限も見ずに起動の要求を送る（表の「マージ済み・後処理の完了の記録が無い」の行）。起動を抑えるのは、起動し直しの回数の上限だけである
    - 後処理の起動で返す `--wait-run` には `--deadline` を付けず、その実行の作成時刻から期限を決める（最初の起動と同じ）。会話のセッションを入れ替えた後の確かめ直しでも、PR がマージ済みなら、返す未完了の実行の作成時刻を起点にする。起点は実行ごとに変わるが、回数の上限があるので、待ちは際限なく続かない
    - `--wait-queue` が PR のマージを見て返す `dispatch-merge` と、`--wait-run` が PR のマージ済みを見て返す `dispatch-merge` には、`--deadline` を付けない。キューへの追加時刻や最初の意図の記録から数えた期限は、未マージの間の待ちだけに使う
    - 承認は取り直さない。PR がマージ済みのときは承認の有効性を見ない（上の「`dispatch-merge` の打ち直し」）
    - 試験では、同じ承認の実行が無いまま PR がキューにある状態から `--wait-queue` を待たせ、偽の時計で期限を過ぎた後にキューがマージした状態を作る。そこで `next` の `dispatch-merge` を打つと、起動の要求を送り、`next` に `--deadline` の無い `--wait-run` を返すことを確かめる。同じ状態で、`--wait-queue` が期限で止まった後にキューがマージした場合は、`--recheck` が `next` に待ちのフラグを付けない `dispatch-merge` を返し、承認を取り直さずに後処理を起動できることを確かめる。後処理の実行が 2 件とも失敗した後は、期限によらず回数の上限で止まることも確かめる

  完了したら、PR の状態（設定の照会と同じ GraphQL 1 回で `merged`・`isInMergeQueue` を読む）と実行の結論で次のとおり返す。PR がマージ済みなら、後処理の完了の記録を見るためにコメントの一覧（REST）を 1 回読む。実行の終わった時刻と PR のマージの時刻は比べない（上の「後処理の完了の記録」）。表の上の行ほど優先する

  | 実行の結論と PR の状態 | 返すもの |
  | --- | --- |
  | 結論によらず、PR がマージ済みで、同じ承認の後処理の完了の記録がある | `OK`・`outputs.dispatch: done` と、記録を書いた実行の URL |
  | `cancelled`（同じ承認の後の実行に置き換わった） | 上の表の打ち直しと同じく同じ承認の実行を引き直し、残っていればその実行をそのまま待つ |
  | 結論によらず（`cancelled` を除く）、PR が未マージでキューにある | `dispatch-merge` の起動の前と同じ判定で、承認が今も有効かを見る。有効でなければ `approval_stale` と `outputs.stale`。有効なら `outputs.dispatch: queued` と、`next` に同じ `--deadline` を持つ `--wait-queue` を返す。実行がキューへの追加の後に終わり、キューがまだ動いている場合である。この行は、下の「それ以外で PR が未マージ」より先に当てる |
  | 結論によらず（`cancelled` を除く）、PR がマージ済みで、後処理の完了の記録が無い（実行が成功で終わった場合と、実行の終わった時刻と PR のマージの時刻が同じ秒の場合を含む） | 本番へのマージの後に、ベースへ戻す PR のマージか記録が残った。承認の有効性は見ない（PR が未マージのときだけ見る。上の箇条）。`stopped`（実行の URL を理由に書く）と、`next` に `--wait-run` も `--deadline` も付けない `dispatch-merge` を返す。打つと上の表の「マージ済み・後処理の完了の記録が無い」の行で、期限によらず起動し、`Lander._resume_merged` が残りを補う。マージの後の失敗も起動し直しの回数に数えるので、上限に当たれば、その `dispatch-merge` が `next` 無しで止まる |
  | それ以外で PR が未マージ（キューに無い） | `dispatch-merge` の起動の前と同じ判定で、承認が今も有効かを見る。有効でなければ `approval_stale` と `outputs.stale`。有効なら `stopped`（実行の URL を理由に書く）と、`next` に `--wait-run` を付けない `dispatch-merge`（上の表で起動し直すかを決める） |
  | 待つ上限に当たった | `stopped`（`ci_pending`）で、`next` を返さない。理由に実行の URL と、Actions の画面で実行の状態を確かめることを書く。上限は通算なので、同じ `--wait-run` を返しても直ちに上限に当たるだけである |

- `queued` の結果は、`next` に `ndf release-steps dispatch-merge --repo <R> --pr <N> --approval <ID> --wait-queue --deadline <期限の時刻>` を返す。完了した実行の後も PR がキューにある場合（実行がキューへの追加の後に終わり、キューがまだ動いている場合など）である。`dispatch-merge` の表の `queued` の行と、`--wait-run` の表の「PR が未マージでキューにある」の行の両方がこれを返す。会話のセッションは、`--wait-run` と同じく背景で 1 回起動する
  - `--wait-queue` は起動の要求を送らない。PR がキューから出るまで、PR の状態（`merged`・`isInMergeQueue`）を GraphQL で読む。間隔は `--wait-run` と同じループで、上限は受けた `--deadline` である
  - `--wait-queue` は、PR がキューから出た後も起動の要求を送らない。起動するかと起動し直しの上限は、`next` に返す `dispatch-merge` が上の表で決める。起動を 1 つのコマンド（待ちのフラグを付けない `dispatch-merge`）に寄せ、待ちのコマンドが起動する経路を持たないためである。PR がキューから出たら、次のとおり返す

    | キューを出た後の PR の状態 | 返すもの |
    | --- | --- |
    | マージされた | 承認の有効性は見ない（PR が未マージのときだけ見る）。`stopped`（理由に、キューでマージされたことと、戻す PR と記録が残っていることを書く）と、`next` に `--deadline` を付けない、待ちのフラグを付けない `dispatch-merge` を返す。打つと、上の表の「マージ済み・後処理の完了の記録が無い」の行で、期限によらず起動し、`Lander._resume_merged` が残りを補う |
    | キューの検査で外れて未マージ | `dispatch-merge` の起動の前と同じ判定で、承認が今も有効かを見る。有効でなければ `approval_stale` と `outputs.stale`。有効なら `stopped`（理由に、キューの検査で外れたことを書く）と、`next` に同じ `--deadline` を持つ、待ちのフラグを付けない `dispatch-merge` を返す。起動し直すかと上限は、その `dispatch-merge` が決める |

    会話のセッションは、手順 4 の表の「`stopped`（`approval_stale` 以外）で `next` がある」の行のとおり、その `next` を打つ
  - 上限に当たったら、`--wait-run` と同じく `stopped`（`ci_pending`）で `next` を返さない
- **期限切れや実行が見つからない後の確かめ直し**: 待ちの期限切れと、起動した実行が一覧に見つからない停止は、配布の内容も承認も変わっていない。ここで承認を取り直させると、ワークフローの都合で利用者に操作を求めることになる（Value 1）。そこで、同じ承認のまま、今の状態を確かめ直す経路を持つ
  - 確かめ直しには、起動の要求を送らない `ndf release-steps dispatch-merge --repo <R> --pr <N> --approval <ID> --recheck` を使う。待ちのフラグを付けない `dispatch-merge` で確かめ直すと、同じ承認の実行が一覧に無いときに起動の要求を送る。起動の要求が受け付けられた後に実行が一覧に見えない場合と、起動の要求をまだ送っていない場合を、一覧だけでは見分けられないので、利用者が進み具合を尋ねるたびに起動の要求と Actions の実行が 1 回ずつ増えうるためである。上の「起動の要求の記録」で見分けられるようになった後も、確かめ直しのコマンドは起動の要求を送らず、送るのは `next` に返す `dispatch-merge` だけにする。起動を 1 つのコマンドに寄せるためである
  - 会話のセッションは、セッションを入れ替えた後や利用者が進み具合を尋ねたときに、同じ `--approval` で `--recheck` を 1 回打つ。自動で繰り返しては打たない
  - `--recheck` は、PR が未マージなら、まず承認が今も有効かを見る（上の「`dispatch-merge` の打ち直し」と同じ判定）。有効でなければ `approval_stale` を返す。承認を取り直すのはこの場合だけである
  - 有効なら、実行の一覧と PR の状態から上の表のとおりに判定する。期限は上の「期限の起点」のとおり一覧から決める。表で起動の要求を送らない行は、表のとおりに返す（`done`、または `running`・`queued` と待ちのコマンドの `next`）。期限を過ぎた後に未完了の実行かキューの PR があれば、待ちのコマンドを返しても直ちに期限に当たるだけなので、`next` を返さずに `stopped`（`ci_pending`）で今の実行の URL と状態を返す
  - 表で起動の要求を送る行に当たったときは、送らずに次のとおり返す

    | 状態 | 返すもの |
    | --- | --- |
    | 同じ承認の実行が一覧に 1 件も無い | 上の「起動の要求の記録」の表のとおりに返す。受け付けられた起動の要求が無ければ、`stopped` と、`next` に待ちのフラグを付けない `dispatch-merge` を返し、会話のセッションはそれを打つ（手順 4 の表）。利用者に Actions の画面での確認は頼まない |
    | 同じ承認の実行があり、PR がマージ済み（後処理の完了の記録が無い） | `stopped` と、`next` に `--deadline` を付けない、待ちのフラグを付けない `dispatch-merge`。期限によらず、回数の上限だけで起動するかを決める（上の「マージ済みの PR の後処理」） |
    | 同じ承認の実行があり、PR が未マージで、期限の前 | `stopped` と、`next` に `--deadline` を持つ、待ちのフラグを付けない `dispatch-merge`（起動し直すかと上限を上の表で決める） |
    | 同じ承認の実行があり、PR が未マージで、期限の後（実行が失敗で終わっていた場合を含む） | 起動し直しの上限に当たった場合と同じく `stopped` で、`next` を返さない |

  - 試験では、`--wait-run` が期限で止まった後に、実行が後処理の完了の記録を書いて終わった状態で `--recheck` を打つと、承認を取り直さずに `done` を返すことを確かめる。まだ実行中なら、起動の要求を送らずに `next` 無しの `stopped` を返すことも確かめる。`--wait-listed` が載るまでの上限を過ぎた後に、意図の記録だけが残り、同じ承認の実行が一覧に無い状態で `--recheck` を打つと、起動の要求を送らずに、偽の稼働状況が `operational` なら `next` に `--redispatch` を付けた `dispatch-merge` を返すことも確かめる。その `dispatch-merge` を打つと、起動の要求を 1 回送ることも確かめる

  - CD の `outputs.stale` は Actions の実行の記録にしか残らず、会話のセッションからは読めない。`--wait-run` は、CD と同じ関数で自分で判定し直して `outputs.stale` を返すので、実行の記録を読まずに手順 4 の表へ進める
- `outputs.run_id`（整数）と `outputs.run_url`（文字列）は、`result.schema.json` の `outputs` に足す
- 試験では、起動の応答の実行の ID が `outputs.run_id` と `next` の `--wait-run` に入ること、`--wait-run` が実行の結論と PR の状態ごとに上の表のとおり返すことを確かめる。実行が失敗で終わり PR がマージ済みのとき、`next` の `dispatch-merge` が起動の要求を送り、`release-steps merge` がマージ済みからの再開へ進むことを確かめる。`queued` の後の `--wait-queue` が、PR がマージされた場合と、キューから外れた場合のそれぞれで上の表のとおり返し、どちらでも起動の要求を送らないことを確かめる。PR がキューでマージされた後に `next` の `dispatch-merge` を打つと、キューへ追加して成功で終わった実行があっても `done` を返さずに起動の要求を送ることも確かめる。待ちは偽の時計で進め、本物の時間を待たない
  - 実行が終わった時点で PR が未マージでキューにある状態で `--wait-run` を完了させると、`queued` と `--wait-queue` の `next` を返し、起動し直しの `dispatch-merge` を返さないことを確かめる
  - 同じ承認で 1 件目の実行が失敗し、`dispatch-merge` が起動し直した 2 件目の実行を `--wait-run` で待つとき、`next` の `--deadline` が 1 件目の意図の記録の投稿時刻から数えた時刻のままで、延びないことを確かめる
  - 最初の起動で返す `--wait-run` と `--wait-listed` の `--deadline` が、自分が書いた意図の記録の投稿時刻から数えた時刻になることを確かめる。その後に `--deadline` を付けずに打った `dispatch-merge` が、コメントの一覧から同じ期限を得ることも確かめる
  - 同じ承認の実行が一覧に無いまま PR がキューにある状態で `dispatch-merge` を打つと、`--wait-queue` の `next` の `--deadline` が、キューへの追加時刻から数えた時刻になることを確かめる

**リポジトリと PR 番号の固定**: `present` は、提示に使ったベースリポジトリ（`--repo` か、メインディレクトリの設定のリモートから解決した PR のベースリポジトリ）と PR 番号を、自分と `answer` が返すすべてのコマンドに `--repo <ベースリポジトリ> --pr <番号>` で入れる。対象は、回答のコマンド（`answer`）、写しを補うコマンド（`answer --resume`）、マージのコマンド（`ndf ci merge`・`dispatch-merge`）である。

- 省くと、各コマンドは作業場所の `origin` からリポジトリを解決する。`origin` がフォークの作業場所では、フォークの同じ番号の PR を参照し、上流の PR への承認を記録できず、承認した上流の PR もマージしない
- `answer` と `answer --resume` も、受けた `--repo` を、自分が返すコマンドへそのまま引き継ぐ
- 会話のセッションが自分で打つコマンド（`merge_on` を書かない設定の `gh workflow run`）のために、`present` と `answer` は、固定したベースリポジトリを `outputs.repo`（`owner/name` の文字列）でも返す。`result.schema.json` の `outputs` に足す
- 試験では、作業場所の `origin` をフォークにし、`present --repo <上流>` が返すすべてのコマンドが上流のリポジトリを指すことと、それを打つと上流の PR に正本と写しが書かれることを確かめる
- `merge_on` に既定の値を置かないのは、コピー済みの workflow が `approval` の入力を宣言しているかを、NDF が宣言の外から知れないためである（「従来のテンプレートからの移行」）。ai-plugins は自分の `.ndf/project.json` に `approval_comment` を書く
- 設定のスキーマ（`contracts/schemas/ndf-settings/project.schema.json`）に、既定を持たない値として足し、`release-workflow.md` の手順 4 と、テンプレートの説明に、どちらの値を書くかを足す

### 提示のコメント

これまで `present` が提示のコメントに書いたのは、今の HEAD と資料の SHA-256 の行だけだった。この設計では、それに加えて次の 4 行を書く。値は提示の時点で読む。

| 行 | 値 |
| --- | --- |
| マージ先 | PR の `base_ref` |
| 本番へ反映される | `production_merge.reaches_production` の判定。マージ先と PR の HEAD の `.ndf/project.json` の両方で判定し、どちらかが真なら真（「設定の取得元」） |
| 設定の版 | マージ先の `.ndf/project.json` の blob の oid（届け先・タグの設定が変わったことを見分ける） |
| マージする主体 | 上の表の「値」の列の値（`workflow`・`workflow_dispatch`・`ndf_ci_merge` のどれか。回答の経路を返さない `review`・`human` では提示しない） |

本番へ反映されるかと設定の版は、マージ先の `.ndf/project.json` を読む 1 回の GraphQL の照会（`branch_file`。本文と blob の oid を同時に返す）から得る。この照会は、下の「承認資料と提示の時点の照合」のため、マージする主体によらず提示ごとに 1 回打つ。

**設定の取得元**: 承認資料・質問・提示・回答・マージの分岐は、どのコマンドでも同じ規則で設定の取得元を決める。コマンドごとに取得元が違うと、同じ PR の質問と資料が別の届け先を示すためである。また、手元の設定がマージ先より古いと、古い届け先で組んだ資料に最新の oid を添え、照合を通ってしまう。

どのコマンドも、`branch_file` の 1 回の照会で、マージ先と PR の HEAD の `.ndf/project.json` を並べて読む（下の「PR 自身が配布の設定を変える場合」）。そのうえで、値ごとに次の取得元を使う。

| 値 | 取得元 |
| --- | --- |
| マージを許す規則（ブランチ戦略・承認の方式・マージする主体・`merge.method`・`merge.commit`・必須のチェック） | マージ先の設定 |
| 本番へ反映されるか（承認が要るか・I4 の写しが要るか） | マージ先の設定と PR の HEAD の設定の両方。どちらかの設定で反映されると判定すれば、反映されるとする |
| 資料と提示の「設定の版:」の oid | マージ先の設定の blob の oid |
| マージ後に起きる操作（質問の {操作}・選択肢の説明・資料の届き方の行） | PR の HEAD の設定 |

- 本番へ反映されるかを両方の設定で判定するのは、PR が自動の届け先を足す場合に備えるためである。マージ先の `deliveries` が手動の行だけでも、PR が自動の行を足せば、そのマージで本番への反映が始まる。マージ先の設定だけで判定すると、承認が要らないと判定され、通常の `ndf ci merge` が承認の記録なしにその PR をマージする
- 両方の論理和にするので、PR の変更で承認を要らなくすることはできない。マージ先の設定が反映されると判定すれば、HEAD の設定が手動だけに変えても承認を求める。PR が自分のマージを許す規則を差し替えられない、という取り決めはこれで保つ
- この判定は、`present`（提示の「本番へ反映される:」の行）・`answer`（I4 の写しの要否）・`ndf ci merge`（初めの判定と `_Rejudge` の承認の要否）で同じ関数を使う。`ndf ci merge` も、初めの判定の `branch_file_with` の照会に HEAD の `.ndf/project.json` を別名で載せる。照会の回数は増えない
- 試験では、マージ先の `deliveries` が手動の行だけで、PR の HEAD が自動の行を足す設定で、`present` が「本番へ反映される: 真」を固定し、承認の `answer` が写しを書き、承認の記録が無い `ndf ci merge` が承認待ち（終了コード 10）で止まることを確かめる

- この規則を当てるコマンドは、`release-steps materials`・`release-steps assemble`（版上げ PR の本文に資料を書く）・`present`・`answer`・`ndf document-rebuild gate`（質問を組む）である。どれも照会を 1 回だけ打ち、その応答の本文と oid を使う
- これまでの `release-steps` の `_strategy`（メインディレクトリの `.ndf/project.json` を読む）は、資料・質問・提示・回答では使わない。メインディレクトリを読んでいた理由（作業場所の設定を PR の変更で差し替えられないようにする）は、マージを許す規則をマージ先の設定から取ることで満たせる
- `assemble` の資料の行は、組み立てとコミットが終わった PR の HEAD から設定を取得して組む。版上げ・CHANGELOG の組み立てには、これまでどおり起動したコミットの設定を使う
  - 起動したコミットの設定を資料に使い回さないのは、PR の HEAD の設定がそれと同じとは限らないためである。これまでの `assemble` は、ベースの先端や寄せ集めたコミットへ切り替えてから組み立て、組み立ての手順が宣言した `writes` もコミットする。どちらでも `.ndf/project.json` が変わりうる
  - 使い回すと、利用者は、最終のコミットの設定で実行される配布の操作と違う説明を読んで承認する
  - 試験では、組み立ての手順の `writes` が `.ndf/project.json` の届け先を変える設定で `assemble` を打ち、資料の届き方の行が、起動したコミットではなく PR の HEAD の設定から組まれることを確かめる
- 資料に書く「設定の版:」の oid は、資料の本文を組んだのと同じ応答の oid である。本文を別の場所から読み、oid だけをマージ先から取る実装はしない

**PR 自身が配布の設定を変える場合**: マージ後の操作は、マージ先の設定ではなく、マージした後のコミットの設定で決まる。`.github/workflows/release-cd.yml` の `publish` は、マージで入ったコミットを取り出し、その `.ndf/project.json` でタグと GitHub Release を作る。PR が `.ndf/project.json` のリリースの設定（`branch_strategy.release` の `form`・`tag`・`github_release`・`deliveries`・`cd`）を変えると、マージ先の設定だけで組んだ資料と質問は、マージ後に起きる操作と食い違う。そこで、設定を 2 つの役割に分けて読む。

| 役割 | 読む設定 | 理由 |
| --- | --- | --- |
| マージを許す規則（承認の方式・マージする主体・`merge.method`・`merge.commit`・必須のチェック） | マージ先の設定（今のまま） | PR の変更で、自分のマージを許す規則を差し替えられないようにする |
| 本番へ反映されるか | マージ先と PR の HEAD の両方の設定（どちらかが真なら真） | PR が足す自動の届け先への反映にも承認を求める。論理和なので、PR の変更で承認を要らなくはできない |
| マージ後に起きる操作（質問の {操作}・資料の届き方の行） | PR の HEAD の設定 | マージ後の `publish` と届け先の処理が使う設定と同じにする |

- `branch_file` の照会は、1 回の GraphQL の中で、マージ先と PR の HEAD の `.ndf/project.json` を別名で並べて読む（呼び出しは増えない）。HEAD の設定は HEAD のコミットで決まるので、提示が固定する HEAD がこの設定も固定する。行は増やさない
- 2 つのリリースの設定が同じなら、質問と資料は今の設計のとおりで変わらない
- 違うときは、質問の {操作} と届き方の行を HEAD の設定から組み、資料に「- 配布の設定の変更: この PR はマージ後の操作を変える（変更前: {マージ先の設定での操作}。変更後: {HEAD の設定での操作}）」の行を足す。承認する人は、変更後の操作を承認の対象として読む
- 違ううえに、PR の HEAD がマージ先の今の先端を含まないときは、資料を組まずに `TrailError` で止まり、PR をマージ先に追いつかせることを返す。マージ先でも設定が変わっていると、マージした後の設定は HEAD の設定とも一致しないためである。含むかは比較の API（`GET /compare/{マージ先}...{HEAD}`）1 回で見る。この照会は、2 つの設定が違うときだけ打つ

**扱う PR**: `release-steps present` が提示するのは、`materials_decide.render` が組んだ資料（HEAD・「マージ先:」・「設定の版:」の行を持つ）だけである。資料を組むコマンドは 2 つある。

| 資料を組むコマンド | 使う場面 | `present` への渡し方 |
| --- | --- | --- |
| `release-steps materials` | 版上げ PR の外で資料を作り直すとき（提示の後に設定やマージ先が変わったときなど） | `--material <ファイル>` |
| `release-steps assemble` | ai-plugins の正式版を出す通常の手順。版上げ PR を作り、その本文に資料を書く | `ndf document-rebuild gate` が出した最終の資料（`outputs.material.path`）を `--material <ファイル>` で渡す |

- 版上げ PR では、`assemble` が作った資料を出発点にする。`assemble` も、`materials` と同じく「設定の取得元」の表の規則で、届き方の行（PR の HEAD の設定）と「マージ先:」「設定の版:」の行（マージ先の設定）を組む
- `assemble` が PR の本文に書いた資料は、`ndf document-rebuild gate` の入力である。利用者が読むのは、`gate` が読み手役の修正と承認用の追記を加えて `outputs.material.path` に出した資料である。そこで、版上げ PR でも `present` には `--material` でこの最終の資料を渡す。PR の本文を直接読ませると、利用者が読んだ資料と、提示のコメントに記録する資料の SHA-256 が食い違う
- `present` は資料をどちらのコマンドが組んだかで分けず、行の照合だけで受け付ける
- 試験では、`assemble` → `ndf document-rebuild gate` → `present --material <outputs.material.path>` の順に打ち、提示のコメントに記録した資料の SHA-256 が、`gate` が出した資料の SHA-256 と一致することを確かめる
- 工程の承認ゲートの資料はこの行を持たないので、`present` は提示せずに `TrailError` で止まる。設計 PR のマージの承認は工程の承認ゲートで扱い、`release-steps` の正本も写しも作らない（決定 4）。本番へ反映されるかの判定（`production_merge.reaches_production`）を PR の種類で分けないのは、写しを書く関数の中の規則であり、`release-steps` の入口を設計 PR へ広げるものではない

**提示ごとの ID**: 承認の対象は、HEAD と資料の SHA-256 だけでは決まらない。同じ資料でも、マージ先や設定を変えた後に提示し直せば別の承認の対象になる。そこで、提示ごとの ID を提示のコメントの ID（GitHub が付ける番号）にし、次のように使う。

- `present` が返す回答のコマンド（`routes` の `approved` と `rejected`）に、`--presentation <提示のコメントの ID>` を入れる
- `answer` は、指定された提示が今の HEAD への最新の提示であるときだけ書く。正本には「回答した提示:」の行でその ID を書く
- `present` が提示を省くのは、最新の提示の HEAD・資料の SHA-256・上の表の 4 行が、どれも今の値と同じで、その提示への回答が既にあるときだけである。1 つでも違えば、回答があっても提示し直す
- マージする主体が `ndf_ci_merge` のときは、提示を省く条件に、マージで要求する書き手の条件も加える。最新の提示とその提示への最新の回答を、どちらも token と同じアカウントが書き（`same_writer`）、どちらも編集されていないときだけ省く。満たさなければ、回答があっても今の token のアカウントで提示し直す。`answer` が「同じアカウントで `present` を打ち直す」と案内した利用者が打ち直したとき、古い提示が残ってマージに使える回答を記録できない状態を作らないためである

**承認資料と提示の時点の照合**: 承認資料と質問は、資料を作ったときの設定から組む。資料を作った後、提示の前に設定やマージ先が変わると、承認する人は古い届け先を読んで回答する。これを防ぐため、次の契約を足す。

- 承認資料を組む `materials_decide.render` は、HEAD の行に並べて「マージ先:」と「設定の版:」の行を書く。値は、資料と質問を組むときに読んだ PR の `base_ref` と、マージ先の `.ndf/project.json` の blob の oid である
- `present` は、資料のこの 2 行を、提示の時点で読んだ値と照らす。違えば提示せずに `TrailError` で止まり、資料と質問の作り直しを求める（資料の HEAD が今の HEAD と違うときと同じ扱い）
- `ndf document-rebuild gate` も、読み手役（資料を読んで確かめる AI）を起動する前に、入力の資料の HEAD・「マージ先:」・「設定の版:」の行を、質問を組むために読んだ照会の応答（PR の HEAD・`base_ref`・マージ先の設定の oid）と照らす。違えば、読み手役を起動せずに `stopped` で止まり、`release-steps materials` で資料を作り直すことを返す。`present` だけで照らすと、資料を組んでから `gate` が質問を組むまでに設定が変わったとき、古い資料と新しい質問を読み手役に比べさせる AI の実行が、少なくとも 1 回むだになるためである（Value 2）。照会は `gate` が質問を組むために既に打つ 1 回を使い、増やさない
  - この照合は、`--gate release` でリリースの承認資料を読む場合に限る。`gate` は設計ゲートの資料も読むが、設計の承認資料は「マージ先:」「設定の版:」の行を持たない（決定 4）。共通の入口で照合を必須にすると、設計 PR の承認資料が読み手役を起動する前に拒まれる。設計ゲートでは、この照合をせずにこれまでどおり進む
  - 試験では、資料を組んだ後にマージ先の設定を変えてから `gate --gate release` を打つと、読み手役を起動せずに止まることを確かめる。設計ゲートの承認資料（「マージ先:」「設定の版:」の行が無い）で `gate` を打つと、照合で止まらずに読み手役を起動することも確かめる
- 作り直した資料は、同じ HEAD でも設定の版の行が変わるので、資料の SHA-256 も変わる。これを提示すると新しい提示のコメント（新しい提示の ID）になり、前の提示の ID を持つ回答は書かれない

**`present` と `answer` の結果**: 会話のセッションは、`present` と `answer` の結果だけで次の手順を決める（「承認からマージまでの手順」）。結果は共通の結果 JSON の契約（`contracts/schemas/result.schema.json`）に従う。契約の制約は次の 3 つである。

- `routes` は承認ゲートの結果（`GATE`）だけが持ち、`OK` は持たない。キーは回答の語彙（`contracts/facts/answers.json`）に限る（`result.answer_errors`）
- 回答に依らない「次に打つコマンド」は、トップレベルの `next`（コマンド 1 つ）で返す
- コマンドの `argv[0]` は `ndf` に限る。`outputs` は閉じた語彙で、新しいキーはスキーマに足す

この設計では、次の型で返す。

| 項目 | 型と値 | 置く場面 |
| --- | --- | --- |
| `routes.approved`・`routes.rejected` | コマンド。`ndf release-steps answer --repo <R> --pr <N> --answer <回答> --presentation <ID> --after <有効な最新の回答のコメントの ID か none> …`（`ask: ["by"]`） | `present` が新しく提示した `GATE` と、`present --reask` の `GATE` |
| `next` | コマンド。写しを補う `ndf release-steps answer --repo <R> --pr <N> --resume <元の回答のコメントの ID>`（`ask: ["by"]`）か、マージのコマンド（`ndf ci merge …` か `ndf release-steps dispatch-merge …`） | 下の表の行ごと |
| `outputs.merger` | 文字列。「マージする主体」の表の値の 5 つのどれか | `present` と `answer` の成功の結果すべて |
| `outputs.repo` | 文字列。`present` が固定したベースリポジトリ（`owner/name`） | `present` と `answer` の成功の結果すべて |
| `outputs.merge_approval` | 文字列。`written`・`already`・`not_required`・`failed` | `answer` の結果 |
| `outputs.state` | 文字列。既存の回答の承認か却下か（今の項目） | 既存の回答がある `present` と、`answer` の結果 |
| `outputs.dequeue` | 文字列。`removed`・`not_queued`・`failed`・`merged`・`superseded`（「キューに入った後の却下」） | 却下を記録する `answer`（`--resume` を含む）の結果。`ndf ci merge` が古いコマンドの照合（「古いコマンドで止まるときにキューから外す条件」）かキュー待ちの期限で止まった結果にも置く |

`outputs.merger` と `outputs.merge_approval` は、`result.schema.json` の `outputs` に、値を列挙した文字列として足す。`present` が成功したときは、どの場合も `outputs.writer` と `outputs.merger` を返す。これまでの `cmd_present` は、質問を出す経路で `outputs.head` だけを返していた。この設計では、次の表のとおりに返す。

| 場合 | 結果の種別 | `outputs.writer` | `outputs.merger` | `outputs.state` | `routes` | `next` |
| --- | --- | --- | --- | --- | --- | --- |
| `release-steps answer` で承認を記録しない設定（`approval.via: review`・`merge.actor: human`） | `OK` | 今の値（`approval.via: review` なら `github`、`merge.actor: human` なら `land`） | `review`・`human` | — | 無し | 無し |
| 質問を出した（新しく提示した） | `GATE` | `answer`（`release-steps answer` で承認を記録する） | `workflow`・`workflow_dispatch`・`ndf_ci_merge` | — | `approved`・`rejected` | 無し（マージのコマンドは `answer` の結果が返す） |
| 既存の回答が承認で、I4 が写しを要求し、その写しが欠けている（主体が `ndf_ci_merge`） | `OK` | `answer`（`release-steps answer` で承認を記録する） | `ndf_ci_merge` | `approved` | 無し | 写しを補うコマンド |
| 既存の回答が承認で、写しがあるか要らない | `OK` | `answer`（`release-steps answer` で承認を記録する） | 上と同じ値のどれか | `approved` | 無し | `merger` が `ndf_ci_merge` か、`workflow_dispatch` で `merge_on: dispatch` ならマージのコマンド。`workflow` なら無し |
| 既存の回答が却下 | `OK` | `answer`（`release-steps answer` で承認を記録する） | 上と同じ値のどれか | `rejected` | 無し | 却下の写しが欠けているか、PR がキューにあり（照会の `isInMergeQueue` が真）却下より後の承認が無いなら、却下への `answer --resume`。どちらでもなければ無し |

`answer`（`--resume` を含む）は、次のとおりに返す。

| 場合 | 結果の種別 | `outputs.state` | `outputs.merge_approval` | `next` |
| --- | --- | --- | --- | --- |
| 承認を記録した（写しを書いた・既にある・要らない） | `OK` | `approved` | `written`・`already`・`not_required` | `merger` が `ndf_ci_merge` か、`workflow_dispatch` で `merge_on: dispatch` ならマージのコマンド |
| 却下を記録した | `OK` | `rejected` | `written`・`already`・`not_required` | 無し |
| 正本を書き、写しの投稿に失敗した | `stopped`（`TrailError`） | — | `failed` | 写しを補うコマンド |
| 却下の正本を書き、キューから外す要求に失敗した | `stopped`（`TrailError`） | — | 写しの結果（`written`・`already`・`not_required`・`failed`） | 却下への `answer --resume`。`outputs.dequeue` は `failed` |
| 正本を書く前に止まった | `stopped`（`TrailError`） | — | — | 無し |

- 試験では、新しく提示した `present`、既存の回答がある `present` の 3 つの行、`answer` の 5 つの行の実際の出力を、`result.schema.json` と `result.answer_errors` で検証する

### `release-steps answer` の振る舞い

この設計では、`answer` は、回答した者（`--by`）で最初に分かれる。MVV 判定の回答と利用者の回答では、照らすものも書くものも違う。

**MVV 判定の回答（`--by mvv`）**: 提示を照らさず、写しも作らない。これまでの `trail.answer` のとおり、資料の SHA-256 も `--presentation` も受けず、提示が無くても今の HEAD で正本だけを書く。`pace: fast`・`auto` のリリース承認は、この経路で通ってきた。マージの承認の証跡は、MVV 判定の記録のコメントが書く。`outputs.merge_approval` はいつも `not_required` である。

- 記録できることと、CD が承認として数えることは、別の条件で決める。記録の側は「回答した提示:」の行を求めない。その代わり、正本に、MVV 判定が評価したマージ先・設定の版・マージする主体の 3 行を書く
- 3 行の値は、MVV 判定が評価した対象で決める。`answer` が自分で読んだ今の値を書くと、判定の後にマージ先や設定が変わったとき、その届け先を評価していない判定に新しい値が結び付くためである
  - MVV 判定は承認資料を読んで判定する。資料には HEAD・「マージ先:」・「設定の版:」の行がある（「承認資料と提示の時点の照合」）。そこで、`answer --by mvv` のコマンドに、判定が読んだ資料のこの 3 行の値を `--presented <HEAD>`・`--judged-base <マージ先>`・`--judged-config <設定の版>` で入れる。コマンドを組むのは、MVV 判定の結果から回答を記録する経路（リリース承認ゲートの工程）である
  - `--presented` も、回答の時点の PR から取り直さず、判定が読んだ資料の HEAD の行から取る。これまでの `trail.answer` は `--presented` と今の HEAD を照らすので、回答の時点の HEAD を入れると、MVV 判定が見ていないコミットへの承認を CD が数えるためである
  - `answer --by mvv` は `branch_file` を 1 回打ち、今の HEAD・マージ先・設定の版を `--presented`・`--judged-base`・`--judged-config` と照らす。1 つでも違えば、正本を書かずに止まる。止まった後の再開は、下の「古い形の MVV 判定の正本」と同じ経路（`approval_stale` の停止から `routes.retry`）である
  - この停止は、工程に原因 `approval_stale` として記録されなければ `routes.retry` が返らない。これまでの `release-steps` の CLI は `TrailError` をどれも `refused` に変える（`cli.py` の `_ERRORS`）。また、この停止は正本を書く前に起きるので、後段の `release-merge` の検査（古い正本を見つけて止まる）では補えない。そこで、`TrailError` の下に、判定の後に対象が変わったことを表す例外（`JudgmentStale`）を足し、`_ERRORS` で `TrailError` より前に `approval_stale` へ写す。理由には「MVV 判定の後に HEAD・マージ先・設定のどれかが変わった。判定を取り直す」と書く
  - `answer --by mvv` を呼んだリリース承認ゲートのステップは、結果の種別 `approval_stale` をそのまま工程へ返す。工程はこれを原因 `approval_stale` の失敗として記録し（`progress/run.py` の `_failed_report`）、結果に `routes.retry` と `next` が返る
  - 一致したときだけ、照らした値を正本の 3 行に書く。マージする主体は、同じ設定の本文と同じ PR から決まるので（「承認が要らない判定に変わった場合」）、照らした設定の本文から決めた値を書く
- 試験では次を確かめる
  - MVV 判定が資料を読んだ後、`answer --by mvv` の前に、HEAD を変えずにマージ先の設定の届け先を変えると、`answer --by mvv` が正本を書かずに `approval_stale` で止まり、工程の結果に `routes.retry` が返る
  - マージ先と設定の版を変えずに PR の HEAD だけを動かした場合も、`answer --by mvv` が正本を書かずに `approval_stale` で止まる
- CD の workflow は、MVV 判定の正本を、提示への回答としてではなく、この 3 行で照らして数える（「CD の workflow が正本を数える条件」）。提示が無いので、利用者の回答の条件（回答した提示の ID が最新の提示を指す）は当てない
- リリース承認ゲートは、これまでどおり省かない。MVV 判定の記録は、承認ゲートが MVV 判定で承認を確定する設定（`pace: fast`・`auto`）での回答であり、この設計はその設定の扱いを変えない

**利用者の回答（`--by user`）**: 次の順に照らしてから書く。

1. `--presentation` の提示が、今の HEAD への最新の提示である。HEAD が提示から動いたとき、資料の SHA-256 が提示と違うときは、これまでどおり書かずに止まる
2. その提示の 4 行（マージ先・本番へ反映されるか・設定の版・マージする主体）が、回答の時点で読み直した値と同じである。1 つでも違えば、どちらの証跡も書かずに `TrailError` で止まる（I2）
3. マージする主体が `ndf ci merge` なら、token の利用者のアカウント ID を読め、そのアカウントが提示のコメントを書いていて、提示が編集されていない（`same_writer`）。`ndf ci merge` は、別のアカウントが書いた提示への回答から作った写しを数えないためである。ID を読めなければ、正本も写しも投稿する前に `TrailError` で止まる。提示の書き手が違えば、同じく投稿する前に `TrailError` で止まり、理由に「マージを打つ token と同じアカウントで `present` を打ち直す」と書く

照らした後は、次の表で振る舞いを決める。この表の「有効な最新の回答」は、下の「`--after` の照合」の規則で決める回答である。投稿の順で最後の回答は使わない。並行した回答のうち最後に投稿された回答が規則で無効になると、投稿の順で比べる照合と、規則で決める有効な回答が食い違い、利用者が問い直しから改めて回答しても記録できなくなるためである。「`--after` の回答」は、回答のコマンドが持つ `--after <回答のコメントの ID>` が指す回答（`none` なら無し）である（下の「応答を失った回答の再送」）。

| 場合 | 正本（`ndf:release-approval`） | 写し（`ndf:merge-approval`） | `outputs.merge_approval` |
| --- | --- | --- | --- |
| 新しい回答（有効な最新の回答が `--after` の回答と同じ。`--after none` なら有効な回答が無い） | 投稿する。投稿の後に、自分の正本が有効な最新の回答かを確かめる（下の「`--after` の照合」） | 主体が `ndf ci merge` で、投稿した正本が有効な最新の回答なら、その正本から作る | `written`・`not_required` |
| 同じ回答の打ち直し（有効な最新の回答が「前の回答:」に `--after` の値を持ち、同じ値で、`--by user` で、token と同じアカウントが書き、編集されていない） | 投稿しない | 主体が `ndf ci merge` で、その回答の写しが無ければ作る。あれば作らない | `written`・`already`・`not_required` |
| 別の回答が先に記録された（上の 2 つのどちらでもない） | 投稿しない | 書かない | — |

**応答を失った回答の再送**: 会話のセッションが `answer` の結果を受け取れなかったとき、同じコマンドを打ち直すと、その間に利用者が記録した回答を上書きするおそれがある。たとえば、承認の結果を失った間に利用者が却下を記録し、その後に承認のコマンドを再送すると、最新の回答（却下）と値が違うので、値だけで比べると新しい回答として承認の正本を書いてしまう。そこで、回答のコマンドに、回答を問うた時点の最新の回答を持たせ、元の操作の再送と、利用者が改めて回答した操作を見分ける。

- `present` が返す回答のコマンド（`routes.approved`・`routes.rejected`）に、`--after <その提示への有効な最新の回答のコメントの ID>` を入れる。有効な最新の回答は「`--after` の照合」の規則で決め、投稿の順で最後の回答は使わない。有効な回答が無ければ `--after none` である。再送は同じコマンドなので、同じ `--after` を持つ
- 有効な最新の回答が `--after` の回答と同じなら、そのコマンドの後に有効になった回答は無いので、新しい回答として書く
- 有効な最新の回答が `--after` の回答を前の回答に持ち、このコマンドと同じ値・同じ書き手で編集されていなければ、そのコマンドが先に書いた回答とみなし、同じ回答の打ち直しとして扱う
- それ以外（有効な最新の回答が `--after` の回答でも、その子でもないか、子が違う値・違う書き手）は、利用者がその間に別の回答を記録している。どちらの証跡も書かずに `TrailError` で止まり、理由に「この回答を問うた後に別の回答が記録された。`present` を打ち直して今の回答を確かめる」と書く。会話のセッションは、手順 1 の `present` を打ち直し、記録済みの回答（`outputs.state`）を利用者に伝える
- 利用者が会話で回答を改めた（承認を却下に変えるなど）ときは、会話のセッションが `present --reask` を打つ。`--reask` は、提示を省く条件（「提示ごとの ID」）を満たしていても、新しい提示のコメントを書かずに、最新の提示への `GATE` を返す。`routes` の `--after` には今の有効な最新の回答が入るので、改めた回答は新しい回答として書かれる。提示を省く条件を満たさなければ、`--reask` を付けない場合と同じく新しく提示する
- `answer --resume` は元の回答のコメントの ID を受け取れた場合しか使えないので、この見分けに使わない。`--resume` は写しを補うときだけに使う
- 試験では、承認の `answer` を打った後に結果を捨て、却下を記録してから同じ承認のコマンドを再送すると、正本を書かずに `TrailError` で止まり、`ndf ci merge` が承認と数えないことを確かめる。却下を挟まずに再送すると、正本は増えず、写しが無ければ補われることも確かめる

**`--after` の照合**: 上の照合は、最新の回答を読んでから正本を投稿するまでの間に、別の回答が投稿されることを防げない。GitHub のコメントの投稿には、読んだ一覧が変わっていないときだけ書く条件付きの書き込みが無いためである。たとえば、応答を失った承認の再送と、利用者が `present --reask` から記録した却下は、どちらも同じ `--after` を持つ。2 つが重なると、どちらも投稿の前の照合を通る。投稿の順だけで比べると、後に投稿された方が最新の回答になる。承認の再送が後に投稿されると、却下した PR が本番へマージされる。そこで、照合と投稿を一体にする代わりに、投稿した後の記録から、どの回答が有効かを決める規則を定める。

- 正本に「前の回答:」の行を足し、回答のコマンドが受けた `--after` の値（回答のコメントの ID か `none`）を書く
- ある提示への有効な最新の回答は、次の規則で決める。この規則は、`answer` の投稿の後の確かめ、`present`、`answer --resume`、`ndf ci merge`（写しと `--approval` の照合）、CD の判定（`approval_decide.judge`）のすべてで同じ関数を使う
  1. 「前の回答:」が `none` の回答の集まりから始める
  2. 集まりの中に、子の回答（その回答の ID を「前の回答:」に持つ回答）を持つものがあれば、集まりの回答のうち、最も早い子の回答より後に投稿されたものを除く。除いた回答は、どの判定でも承認にも却下にも数えない。子の回答が記録された時点で、利用者はその集まりの回答を読んで続けている。後から同じ親へ届いた投稿で、その続きを切らないためである（Value 3）
  3. 残った回答の値がすべて同じなら、投稿の順で最も早い回答を有効とする。値が違う回答（承認と却下）が混じれば、残った回答の中で投稿の順が最も早い却下を有効とする。誤ってマージする側へ倒さないためである
  4. 有効とした回答の ID を「前の回答:」に持つ回答の集まりへ進み、2 と 3 を繰り返す。進む先が無ければ、最後に有効とした回答が有効な最新の回答である
  5. 有効とした回答以外の、同じ集まりの回答は、どの判定でも承認にも却下にも数えない。却下が混じった集まりの承認を後から有効にする手段は、`present --reask` で新しく回答を取ることだけである（`--after` に有効な却下の ID が入る）
- 規則 2 で除かれた回答を投稿した `answer` は、投稿の後の確かめ（下の箇条）で自分が有効でないと分かり、`TrailError` で止まる。遅れて届いた回答は黙って捨てられず、投稿した側に「`present` を打ち直して今の回答を確かめる」と返る。却下が除かれた場合も、利用者は `present --reask` から改めて却下を記録できる
- 規則 2 の例: 承認 A（`--after none`）を読んだ利用者が、A を親に却下 B（`--after A`）を記録した。その後に、A と同じ親を持つ却下 C（`--after none`）が届いた。C は B より後に投稿されたので除かれ、有効な回答は A、B の順にたどって B になる。B の後に利用者が `present --reask` から承認 D（`--after B`）を記録していれば、有効な最新の回答は D のままである
- 子の回答より前に投稿された同じ親の回答は除かない。たとえば C が B より前に投稿されていれば、A と C の集まりで C が有効になり、B は有効な回答の子でなくなる。このとき B を投稿した `answer` は、投稿の後の確かめで `TrailError` を返す。B を投稿した時点で C は既にあったので、B の投稿側に知らせれば足りる
- 「前の回答:」の行を持たない古い形の回答は、投稿の順で、直前の回答を前の回答とみなす（これまでの判定と同じ）
- `answer` は、正本を投稿した後の読み直し（`trail.answer` が既に行う `read`）で、自分の正本が有効な最新の回答かを、この規則で確かめる。読み取りは増えない
  - 有効なら、これまでどおり写しを作る（却下なら、キューから外す処理も行う）
  - 有効でなければ、写しを書かずに `TrailError` で止まり、理由に「この回答を問うた後に別の回答が記録された。`present` を打ち直して今の回答を確かめる」と書く。投稿した正本は消さない。規則 2 か規則 5 のとおり、どの判定も数えない
  - 承認の再送の正本が有効でないと決まる前に写しを書いていても、`ndf ci merge` は写しの元の回答が有効な最新の回答のときだけ数えるので、承認と数えない
- **承認の読み直しが却下の投稿より先に終わる場合**: 承認の再送が先に投稿され、その `answer` の読み直しも却下の投稿より先に終わると、その時点では承認が有効な最新の回答である。そのため `answer` は、設計どおり写しを書いて `OK` を返す。その後に却下が届くと、同じ集まりに却下が混じるので、規則 3 で却下が有効な最新の回答になる。先に書いた写しは、元の回答が有効な最新の回答でなくなるので、`ndf ci merge` も CD の判定も数えなくなる
- **却下が届く前にマージまで進んだ場合**: 上の写しを `ndf ci merge` が数えて、却下の投稿より前にマージを終えていれば、戻せない。却下の `answer` は、キューから外す処理（`hub.dequeue`）で PR がマージ済みだと分かり、「外す前にキューがマージを終えていた場合」と同じく、マージコミットを理由に書いて `TrailError` で止まる。この設計が却下で止められるのは、却下の投稿より後に承認の判定をするマージだけである。これはキューへ追加した後の却下（「この設計が保証しないこと」）と同じ範囲である
- 試験では、同じ `--after` を持つ承認の再送と却下を、次の 3 つの順で記録し、分けて確かめる
  - 却下が先に投稿された順: 却下が有効な最新の回答になる。承認の再送の `answer` は、投稿の後の確かめで `TrailError` を返し、写しを書かない。`ndf ci merge`・CD の判定・`present` は承認と数えない
  - 承認の再送が先に投稿され、その読み直しが却下の投稿より後になる順: 読み直しの時点で却下が混じっているので、上と同じく却下が有効になり、承認の再送の `answer` は `TrailError` を返して写しを書かない
  - 承認の再送が先に投稿され、その読み直しも却下の投稿より先に終わる順: 承認の再送の `answer` は写しを書いて `OK` を返す。その後に却下を投稿すると、却下が有効な最新の回答になり、先に書かれた写しを `ndf ci merge`・CD の判定・`present` が承認と数えない
- 試験では、同じ `--after` を持つ却下 R と承認の再送 A を、R、A の順に投稿した後の問い直しも確かめる。有効な最新の回答は R で、`present --reask` の `routes` の `--after` に R の ID が入る。それを使って利用者が承認 D を記録すると、`answer` の投稿の前の照合が新しい回答として通り、D が有効な最新の回答になって、`ndf ci merge`・CD の判定が D を承認と数える
- 試験では、同じ `--after` を持つ同じ値の承認が 2 件あるときは、早い方だけが有効で、写しが 1 件だけ数えられることも確かめる
- 試験では、子の回答が記録された後に同じ親への投稿が届く順も確かめる。承認 A（`--after none`）、A を親にする却下 B（`--after A`）、A と同じ親の却下 C（`--after none`）の順に投稿すると、有効な最新の回答が B になり、C を投稿した `answer` が `TrailError` を返すことを確かめる。続けて B を親にする承認 D を記録した場合も、有効な最新の回答が D のままであることを確かめる。C を B より前に投稿した順では、C が有効になり、B を投稿した `answer` が `TrailError` を返すことも確かめる

- 打ち直しの判定では、元の回答の書き手を `hub.trusts`（write 権限を持つ別の人も信用する）では見ない。`merge_approval.same_writer`（GitHub のアカウント ID の一致）で見る。別のアカウントの回答や MVV 判定の回答を、今の token による利用者の承認として写しにしないためである
- 写しの記録の識別子は `release-approval:<元の回答のコメントの ID>` とする。打ち直しで同じ回答から写しを作り直しても、`write_merge_row` が同じ識別子の写しを重ねない
- 同じ HEAD への新しい回答（提示し直した後の回答や、承認の後の却下）は、元の回答のコメントが別なので、識別子も別になる
- 正本を投稿した後で写しの投稿に失敗したら、正本を残したまま `TrailError` で止まる。結果には `outputs.merge_approval: failed` と、写しだけを補うコマンドを `next` に入れる。会話のセッションは、`present` を打ち直さずにこのコマンドで再開できる（「承認からマージまでの手順」の手順 2）
- 写しの重なりを確かめるコメントの一覧は、正本を書いた後の読み直し（`trail.answer` が既に行う `read`）で取った一覧を使い、もう 1 回取らない

**キューに入った後の却下**: 却下の記録だけでは、既に merge queue に入った PR は止まらない。これまでの `ndf ci merge` はキューへ追加すると `ci_pending` を返して終わり、その後はキューが検査を終えるとマージしていた。この設計で提示に結び付いたマージは、追加の後もキューの完了まで待つ（「キューへ追加した後の照合」）。ただし、待つ間に読むのは設定の版と PR の状態だけで、コメントは読まないので、却下を見つけない。`release.cd` が `null` の設定には、却下のコメントを受けてキューから外す workflow も無い。承認を取り消した後にマージの判定が 1 回も呼ばれなくても、取り消した承認でマージさせないため、却下を書く側がキューから外す。

- **キューにあるかの読み方**: これまでの `hub.pull` は REST で PR を読み、`Pull.from_rest` は `queued` を偽のままにする（REST の応答はキューにあるかを持たない）。そのため、REST で読んだ PR では、キューにある PR も「キューに無い」と判定される。この設計では、キューにあるかを GraphQL の `isInMergeQueue` で決め、`hub.pull` の REST の読み取りの値はキューの判定に使わない。読む時点は用途で分ける
  - `present` が再開の案内（却下への `answer --resume` を `next` に返すか）を決めるときは、設定を読む `branch_file` の照会（`branch_file_with`）に載せた `isInMergeQueue` を使う。照会は同じ 1 回の要求のままで、呼び出しは増えない
  - `answer` がキューから外すかを決めるときは、この照会の値を使わない。照会は却下の正本を投稿する前に打つので、照会の後に進行中のマージが PR をキューへ追加すると、`isInMergeQueue: false` のまま外さずに終わるためである（下の「却下とキューへの追加が重なるとき」）
- **外す順と結果**: `answer` は、却下の正本を投稿した後に、写しの投稿より先に `hub.dequeue` を呼ぶ。`ndf ci merge` が承認の無い PR を外す `_dequeue_queued` と同じ関数である。これまでの `GitHub.dequeue`（`adapters/github.py`）は、まず GraphQL で PR の `isInMergeQueue` と ID を読み、キューにあるときだけ外す変更（`dequeuePullRequest`）を送る。この関数を、結果を返す形に変えて使う。却下 1 回につき GraphQL の読み取りが 1 回、キューにある PR では変更がさらに 1 回増える（「決定 2」の費用の比較）
  - **結果の取得の契約**: これまでの `GitHub.dequeue` は `None` を返し、照会（`github_merge.IN_MERGE_QUEUE_QUERY`）も `id` と `isInMergeQueue` だけを読む。これでは、キューに無かったのか、既にマージされたのかを見分けられない。そこで、照会に `merged` と `mergeCommit { oid }` を足し、`dequeue` が次の結果を返すようにする。読み取りは同じ 1 回の照会のままで増えない

    | 照会の応答 | `dequeue` の結果 | `outputs.dequeue` |
    | --- | --- | --- |
    | `merged` が真 | マージ済み（`mergeCommit.oid` を添える） | `merged` |
    | `merged` が偽で `isInMergeQueue` が真。外す変更が成功した | 外した | `removed` |
    | `merged` が偽で `isInMergeQueue` が偽 | キューに無かった | `not_queued` |
    | `merged` が偽で `isInMergeQueue` が真。外す変更が失敗した | 失敗 | `failed` |
    | 照会が失敗した、PR が無い、`merged` か `isInMergeQueue` を読めない | 判別できない（失敗として扱う） | `failed` |

    - 判別できないときを `not_queued` にしないのは、キューに残ってマージされうる PR を成功扱いにしないためである。`failed` なので、`answer` は `TrailError` で止まり、`next` に却下への `answer --resume` を返す（下の箇条）
    - 外す変更が失敗したときは、照会を 1 回だけ打ち直し、`merged` が真になっていれば `merged` を返す。外す前にキューがマージを終えた場合を、外す要求の失敗と取り違えないためである。打ち直しは外す変更が失敗したときだけで、通常の却下では増えない
    - `merged` を返したら、`answer` は下の「外す前にキューがマージを終えていた場合」のとおり、`mergeCommit.oid` を理由に書いて `TrailError` で止まる
    - `ndf ci merge` の `_dequeue_queued` も同じ関数を呼ぶ。`ndf ci merge` は止まる前の後始末として呼ぶので、これまでどおり結果を見ずに止まる
    - 試験では、マージ済みの PR・キューに無い PR・キューにある PR・照会の応答から `merged` が欠けた場合で、`outputs.dequeue` が表のとおりになることを確かめる
  - 読み取りを照会の応答で代えない理由: 却下の正本を投稿した後の状態を読む必要があるためである。投稿の前に読んだ値を使い回すと、上の重なりを見落とす
- **却下とキューへの追加が重なるとき**: 利用者がキューへの追加と並行して却下すると、却下の記録の後に PR がキューに残り、本番へマージされうる。これを防ぐため、外す側と追加する側の両方が、自分の書き込みの後に相手の状態を読み直す
  - 外す側（`answer`）: 却下の正本を投稿した後に、`hub.dequeue` でキューにあるかを読み、あれば外す（上の箇条）
  - 追加する側（`ndf ci merge`）: キューへの追加（`enqueuePullRequest`）を送った後に、PR のコメントの一覧を 1 回読み直す。読み直した一覧は、承認の要否で分けて判定する。`release-steps merge` は、これまでもキューで待つ間に証跡を読み直す（`Lander._queued_refusal`）ので、同じ役割を既に持つ

    | 初めの判定での承認の要否 | 読み直した一覧で見るもの | 外して止まる条件 |
    | --- | --- | --- |
    | 承認が要る（`production_merge.needs_approval` が真） | I1 で承認を数え直す | 承認と数えないとき。`_dequeue_queued` で外し、承認待ちで止まる |
    | 承認が要らない（手動の届け先だけ・本番でないマージ先） | 承認の有無は見ない。写しが無いことは外す理由にしない（I4 は写しを書かない）。見るのは、I1 の取り消しの条件を満たす却下（写しか正本）で、初めの判定より後に投稿されたものだけである | その却下があるとき。`_dequeue_queued` で外し、`refused` で止まり、理由に却下を記録済みであることを書く |

    - 承認の要否は、読み直しの時点で判定し直さず、初めの判定（`_Rejudge` を通ったならその値）を使う。読み直しの目的は、キューへの追加と重なった却下を見つけることだけだからである
    - 試験では、手動の届け先だけの設定で `ndf ci merge` がキューへ追加し、読み直した一覧に写しが無くても外さないこと、追加の後に却下を投稿した順では外すことを確かめる
  - 2 つの順序のどちらでも、キューがまだマージを終えていなければ外れる。却下の投稿が追加する側の読み直しより前なら、追加する側が却下を読んで外す。読み直しより後なら、追加はすでに済んでいるので、外す側の読み取りがキューにある PR を見て外す
  - **この設計が保証しないこと**: キューへ追加した後の却下は、外す側か追加する側が読み直す前にキューがマージを終えると、効かない。キューの最終の判定（merge queue の必須のチェック）は承認の記録を読まないので、読み直しより先に完了したマージを止める手段が無いためである。この設計は、キューへ追加した PR への却下の効力を、どちらかの読み直しがキューの完了より先に起きた場合にしか保証しない。完了した後は、下の「外す前にキューがマージを終えていた場合」のとおり、戻せないことを利用者へ伝える
    - 採らなかった案: 却下済みの承認をキューの最終の判定で失効させる（キューの必須のチェックとして承認の証跡を読む workflow を足す）。利用先ごとに必須のチェックと workflow を足す移行が要り、`release.cd` が `null` の利用先にも workflow を持ち込む（Value 4）。キューの検査 1 回ごとに Actions の実行も 1 回増える（Value 2）。この設計の範囲（承認の質問とマージまでの記録）の外なので、必要になったら別の課題で扱う
  - 追加する側の読み直しは、`merge.method: merge-queue` でキューへ追加したときだけ打つ（コメントの一覧 +1。「決定 2」の費用の比較）
  - 試験では、`ndf ci merge` の照会の後・追加の前に却下を投稿する順と、追加の後・読み直しの前に却下を投稿する順の 2 つを作り、どちらでも PR がキューから外れ、承認と数えないことを確かめる
  - キューから外す処理と写しの投稿は、互いの失敗で飛ばさない。片方が失敗しても、もう片方を試みる。写しの投稿の失敗で止まる処理（「`release-steps answer` の振る舞い」の表の後の箇条）も、却下ではキューから外す処理を試みた後に止まる
  - 結果には、写しの結果（`outputs.merge_approval`）と別に、キューの結果を `outputs.dequeue` で返す。値は `removed`（外した）・`not_queued`（キューに無かった）・`failed`（外す要求が失敗した）・`merged`（外す前にマージされた）・`superseded`（却下より後の承認か、今の有効な承認が別にあり、外さなかった。`answer` では `--resume` だけ）・`entry_changed`（外すと決めた後にキューの項目が入れ替わり、外さなかった。「確かめた項目にだけ外す」）のどれかである。`result.schema.json` の `outputs` に、値を列挙した文字列として足す
  - どちらかが失敗したら、正本を残したまま `TrailError` で止まり、`next` に同じ却下への `answer --resume` を入れる
- **却下への `--resume`**: 写しが欠けていれば補い、PR がキューにあれば外す。キューから外す処理は、提示の 4 行の照合が通らなくても行う。外すのは誤ったマージを防ぐ側の操作で、照合が通らないこと（設定やマージ先が変わった）は外さない理由にならないためである。写しの補いは、これまでどおり照合が通るときだけ行う
  - ただし、外す前に、その却下が今も有効かを `ndf ci merge` の却下の判定（「`ndf ci merge` が写しを数える条件」の却下の箇条）と同じ関数で確かめる。対象（リポジトリ・PR・マージ先・HEAD）が今の PR と同じで、却下の正本より後に投稿された承認が無いときだけ外す。比べる順は、`ndf ci merge` と同じく元の回答（正本）のコメントの投稿の順である
  - 比べる「後の承認」は、今の設定でマージを担当する経路が承認と数えるものにする。`ndf ci merge` の判定だけを使うと、workflow の承認は写しを持たない（写しは主体が `ndf ci merge` のときだけ書く）ので、却下の後に利用者が改めて承認し、CD がキューへ入れた PR を、先の却下の再開が外してしまう。そこで、マージする主体（「マージする主体」の表。照会の同じ応答の本文と PR から決める）で次のとおり分ける

    | マージする主体 | 後の承認に数えるもの | 判定の関数 |
    | --- | --- | --- |
    | `ndf_ci_merge` | 写しと、工程の承認ゲート・MVV 判定・`ndf ci answer` が書く従来の経路の証跡 | `ndf ci merge` の承認の判定（「`ndf ci merge` が写しを数える条件」） |
    | `workflow`・`workflow_dispatch` | 上の 2 つに加え、CD が数える承認の正本（`ndf:release-approval`） | CD と同じ `approval_decide.judge`（「CD の workflow が正本を数える条件」）で、承認と数えた正本が却下の正本より後に投稿されていれば、後の承認があるとする |

    - 2 つの判定のどちらかで後の承認があれば、外さない。主体によらず両方の判定を当ててもよいが、`ndf_ci_merge` の主体では CD がマージしないので、`judge` を使う理由が無い
    - 試験では、主体が `workflow_dispatch` の設定で、却下の後に外す要求を失敗させ、利用者が `present --reask` から承認を記録して CD が PR をキューへ入れた後に却下への `answer --resume` を打つと、PR がキューに残り、`outputs.dequeue: superseded` が返ることを確かめる
  - 却下より後の承認があれば、外さずに `outputs.dequeue: superseded` を返す。利用者が却下の後に工程の承認ゲートで承認を取り直し、その承認でキューへ入れた PR を、先の却下の再開で外さないためである。写しの補いは、この場合も照合が通れば行う（写しを補っても、後の承認は取り消されない）
  - 判定に使うコメントの一覧は、`--resume` がこれまで読む 1 回の一覧を使い、増やさない
  - 外すときは、判定に使った設定の照会（`branch_file_with`）に載せた `mergeQueueEntry { enqueuedAt }` を `hub.dequeue` に渡し、その項目にだけ外す変更を送る（「確かめた項目にだけ外す」）。照会は同じ 1 回のままである
  - 試験では、却下の後に外す要求を失敗させ、工程の承認ゲートで承認して PR をキューへ入れてから却下への `answer --resume` を打つと、PR がキューに残り、`outputs.dequeue: superseded` が返ることを確かめる
- 主体が workflow（`workflow`・`workflow_dispatch`）でも同じく外す。`release-steps merge` がキューへ追加した後の却下も、キューの完了を止める必要があるためである
- 外す前にキューがマージを終えていた場合は戻せない。`answer` は `TrailError` で止まり、理由に「キューから外す前にマージされました。マージコミットは {SHA} です」と書き、利用者へそのまま伝える。`answer` が確かめたのは、外す要求の前にマージ済みだったことだけで、却下の記録とマージのどちらが先かは確かめていない。そのため、理由に「却下の前に」とは書かない。順序を書くのは、PR のマージの時刻と却下の正本の投稿の時刻を比べて確かめた場合だけで、そのときは「却下の記録の後に／前にマージされていました」を続ける。却下とキューの完了が重なる短い間は、この設計でも防げない（上の「この設計が保証しないこと」）
- セッションを入れ替えた後の再開は、`present` が引き継ぐ。既存の回答が却下で、PR がキューにある（照会の `isInMergeQueue` が真）とき、`present` は `next` に却下への `answer --resume` を返す（「`present` と `answer` の結果」の表）
- **資料の照合で止まる場合の却下の再開**: キューから外す処理は設定の版が変わっても行う（上の「却下への `--resume`」）。ところが、`present` は渡された資料の「マージ先:」「設定の版:」の行が今と違うと提示せずに止まり（「承認資料と提示の時点の照合」）、最新の提示の 4 行が今と違うと回答があっても提示し直す（「提示ごとの ID」）。外す要求が失敗した後に設定が更新され、セッションが入れ替わると、利用者は記録済みの却下を引き継げず、PR がキューに残って本番へマージされる。そこで、`present` は、資料の照合と提示し直しの判定より前に、次の確かめをする
  - 確かめる条件は 5 つである。(1) 照会の `isInMergeQueue` が真。(2) 今の HEAD への最新の提示への有効な最新の回答が却下で、`--by user` で、token と同じアカウントが書き、編集されていない。(3) その提示が固定したリポジトリ・PR 番号・HEAD が今の PR と同じ。(4) その提示が固定したマージ先が今の `base_ref` と同じ。(5) その却下の正本より後に投稿された同じ対象への承認（写しと従来の経路の証跡。主体が workflow なら CD が数える正本も）が無い（「却下への `--resume`」と同じ関数で判定する）
  - 5 つがそろえば、資料を照らさず、提示し直さずに、`OK`・`outputs.state: rejected` と、`next` に却下への `answer --resume` を返す。設定の版とマージする主体は条件に入れない。外す処理は設定が変わっても行うためである
  - そろわなければ、これまでの順（古い形の分岐・資料の照合・提示を省く判定）へ進む
  - 試験では、却下の後に外す要求を失敗させ、マージ先の設定を変えてから、古い設定の版を持つ資料で `present` を打つと、`TrailError` で止まらずに却下への `answer --resume` が返り、それを打つと PR がキューから外れることを確かめる
- 試験では次を確かめる
  - `ndf ci merge` がキューへ追加した後に `answer --answer rejected --by user` を打つと、PR がキューから外れ、続く判定が承認と数えない。PR を REST で読む通常の経路（`GitHub.pull` が `Pull.from_rest` を返す）でも外れる
  - 却下の写しの投稿を失敗させても、PR がキューから外れ、結果に `outputs.merge_approval: failed` と `outputs.dequeue: removed` が並ぶ
  - 外す要求を失敗させた後、セッションを入れ替えたつもりで `present` を同じ資料で打つと、`outputs.state: rejected` と、却下への `answer --resume` の `next` が返る。それを打つと PR がキューから外れる

**写しだけを補う打ち直し（`--resume`）**: 正本の後で写しが失敗したときの打ち直しは、ふつうの回答と区別する。区別しないと、打ち直すまでの間に利用者が却下を記録した場合に、古い承認の打ち直しが「新しい回答」として正本を書き、却下を上書きしてしまう。

- 回答済みの `present` は、最新の回答について I4 が写しを要求し、その写しが欠けている場合だけ、写しを補うコマンドを `next` に入れて返す。中身は `answer --repo <ベースリポジトリ> --pr <番号> --resume <元の回答のコメントの ID>` で、`--answer` を持たない。写しが不要な承認（主体が `ndf ci merge` でない、または本番へ反映されないマージ先。手動の届け先だけのリポジトリなど）には、写しを補うコマンドを返さず、マージのコマンドを返す
- `answer --resume` は、次がすべて成り立つときだけ写しを作る。正本は投稿しない
  - 指定した回答のコメントが、今の HEAD への最新の提示への有効な最新の回答で、`--by user` で、token と同じアカウントが書き、編集されていない。回答した提示のコメントも、同じアカウントが書き、編集されていない
  - 回答した提示が固定した 4 行（マージ先・本番へ反映されるか・設定の版・マージする主体）が、打ち直しの時点で読み直した値と同じである（通常の回答の 2 と同じ照合。I2）
- 写しの承認の対象（マージ先・HEAD）と、書くかの判定に使う本番へ反映されるかは、打ち直しの時点の値ではなく、元の提示が固定した値から取る。正本を書いた後に設定やマージ先が変わっても、利用者が承認した対象の写しだけが作られる
- 条件を 1 つでも欠けば、どちらの証跡も書かずに `TrailError` で止まる（その間に新しい回答や提示があったか、設定・マージ先が変わった）。会話のセッションは、「承認からマージまでの手順」の手順 4 の表で、止まった理由ごとの再開の手順に進む

`outputs` に `merge_approval` を足す。値は次の 4 つのどれかである。結果のスキーマ（`contracts/schemas/result.schema.json` の `outputs`）にこの項目を足す。

| 値 | いつ |
| --- | --- |
| `written` | 写しを書いた |
| `already` | 同じ記録の識別子の写しが既にあり、書かなかった |
| `not_required` | マージする主体が `ndf ci merge` でない・本番へ反映されないマージの承認・回答が MVV 判定のどれかで、書く対象でない |
| `failed` | 正本は書いたが、写しの投稿に失敗した（`TrailError` と、写しを補うコマンドの `next` を一緒に返す） |

### `ndf ci merge` が写しを数える条件

この設計では、`ndf ci merge` は、承認を数える条件と、却下で先の承認を取り消す条件を分けて持つ（I1）。元の回答の行を持たない証跡（工程の承認ゲート・MVV 判定・`ndf ci answer` が書く証跡）を承認の候補に数える条件は、これまでのまま変えない。下の却下による取り消しだけを、これらの証跡にも当てる。

元の回答の行を持つ承認の写しは、次がすべて成り立つときだけ承認の候補に数える。

- 元の回答のコメントが、今の HEAD への最新の提示への有効な最新の回答である（提示し直すと、前の回答の写しは数えない）
- 元の回答が承認である
- 元の回答のコメントと、それが回答した提示のコメントを、token と同じアカウントが書き、どちらも編集されていない（`same_writer` で見る。写しを書くときの条件と同じ）
- 元の回答が回答した提示が固定したマージ先・設定の版が、`ndf ci merge` が初めの判定で読んだ PR のマージ先と、マージ先の設定の blob の oid と同じである。マージの直前の確かめ（`_Rejudge`）が設定を読み直して oid が変わったときは、承認の候補を数え直し、提示の設定の版を読み直した oid と照らす
- 元の提示が固定したマージする主体が `ndf_ci_merge` で、`ndf ci merge` が今の設定と PR から決め直した主体も `ndf_ci_merge` である（設定が変わり、workflow がマージする PR になったときは数えない）

設定の版とマージする主体は、写しには書かず、元の提示のコメントから読む。`ndf ci merge` は、元の回答と提示を特定するために、同じコメントの一覧で提示のコメントを既に読んでいる。写しにも同じ値を書くと、同じ事実を 2 か所に持つことになり（Value 8）、読み取りの回数も速さも変わらない。

**承認が要らない判定に変わった場合**: 上の照合は、承認が要る判定のときにしか働かない。これまでの `_approved_by` は、判定が承認を要らない（`production_merge.needs_approval` が偽）と、証跡を読まずに早く戻る。`_Rejudge` も、読み直した判定が承認を要らなければ、そのまま進む。提示の後に届け先が自動の反映から手動だけに変わると、同じ HEAD・マージ先のまま、提示の時点の `--method`・`--required` を持つコマンドが、利用者に示した設定と違う状態でマージを通す。そこで、提示に結び付いたマージでは、設定の版を承認の要否と別に照らす。

- `present` と `answer` が返す `ndf ci merge` のコマンドに、`--approved-config <提示が固定した設定の版>` を入れる。このコマンドを返すのは、提示が固定したマージする主体が `ndf_ci_merge` のときだけである
- `ndf ci merge` は、`--approved-config` を受けたら、初めの判定で読んだマージ先の設定の oid と、`_approved_by` を呼ぶ前に照らす。違えば、承認が要るかによらず `approval_stale` で止まる。理由には、資料と質問を作り直して提示し直すことを書く
- 止まる前に、PR がキューにあれば、下の「古いコマンドで止まるときにキューから外す条件」で外すかを決め、外すときは `_dequeue_queued` で外す。これまで `_dequeue_queued` を通るのは `_approved_by` の中と `_held_mismatch` の後だけで、この照合はそれより前で返るためである。外さないと、`approval_stale` を返しても、PR はキューに残り、失効した承認でマージされる
- **キューへ追加した後の照合**: 上の照合は `ndf ci merge` を打った時点にしか働かない。これまでの `ndf ci merge` は、キューへ追加すると `ci_pending` を返して終わる。利用者がマージを打ち直さない通常の経路では、キューで待つ間にマージ先の設定が変わっても、だれも照らさずに PR がマージされる。そこで、`--approved-config` を受けた `ndf ci merge` は、キューへ追加した後に終わらず、PR がキューを出るまで待って照らし続ける
  - 待つ間は、方針 `test-triage.check-wait` の間隔（`ndf ci watch` と同じループ）で、マージ先の `.ndf/project.json` の oid と PR の `merged`・`isInMergeQueue` を、1 回の GraphQL（設定の照会 `branch_file_with` と同じ要求）で読む。`release-steps merge` がキューで待つ間に証跡を読み直す（`Lander._queued_refusal`）のと同じ役割を、`ndf ci merge` にも持たせる
  - oid が `--approved-config` と違えば、`approval_stale` で止まる。止まる前に、下の「古いコマンドで止まるときにキューから外す条件」で外すかを決める。設定の変更の後に記録された承認のコマンドが、同じ項目に結び付けを書いて待っている場合があるためである。承認が記録されただけで、その承認のコマンドが結び付けを書いていなければ外す。待ちの読み取りはコメントを読まないので、このときだけコメントの一覧を 1 回読む。理由には、資料と質問を作り直して提示し直すことを書く
  - PR がマージされたら `OK` で終える。キューの検査で外れて未マージなら、これまでどおりマージの失敗として止まる
  - 待つ上限は `ci_budget` の既定の秒（`--budget` を渡したらその値）で、PR をキューへ追加した時刻から数える通算の期限にする。追加した時刻は、待つ間に読む同じ GraphQL の照会に `mergeQueueEntry { enqueuedAt }` を載せて得る。読み取りは増えない。打ち直した `ndf ci merge` も同じ時刻から数えるので、打ち直しても期限は延びない。`ndf ci merge` を打つたびに期限を数え直すと、キューに残る PR ごとに、上限を迎えるたび CLI の起動が 1 回増え、待ちの間隔ごとの GraphQL の照会も続くためである（Value 2「費用・時間・繰り返しの上限に当たれば、手を広げずにやめるか縮める」）
  - 期限に当たったら、`stopped`（`ci_pending`）で終え、`next` を返さない。打ち直す経路を返すと、会話のセッションが背景で打ち直し続けるためである
  - 期限に当たって止まる前に、PR がキューにあれば `_dequeue_queued` で外す。照合をやめた後も PR をキューに残すと、照らさない間に設定が変わってもマージされるためである。外すのは、この `ndf ci merge` が結び付けを書いた項目（「キュー項目と承認の結び付け」。追加時刻が同じで、最も新しい結び付けがこのコマンドの `--approval` を指す）だけである。項目が別の承認に結び付いていれば、その承認のコマンドが同じ項目を待っているので外さず、`outputs.dequeue: superseded` を返す。追加時刻が違えば、別の項目なので外さない。結び付きを決めるために、期限に当たったときだけコメントの一覧（REST）を 1 回読む。外した結果は、却下のときと同じ `outputs.dequeue`（`removed`・`not_queued`・`failed`・`merged`）で返す。`failed` なら PR はキューに残っているので、理由にそのことと、キューの画面で PR を外すかを確かめることを書く
  - 理由には、期限までにキューの検査が終わらなかったことを書く。承認は失効していないので、キューが動いていることを確かめた後に、会話のセッションが同じ `ndf ci merge` を 1 回打ち直せば、PR をキューへ追加し直して新しい期限で待つ。打ち直すかは会話のセッションが利用者に伝えて決め、自動では打たない
  - キューへの追加より前（PR の CI の待ち）は、これまでどおり `--budget` の待ちで扱い、この期限に数えない
  - 試験では、偽の時計で期限を過ぎさせると、`next` を返さずに `stopped` で止まり、PR がキューから外れて `outputs.dequeue: removed` が返ることを確かめる。外す要求を失敗させて期限切れの項目がキューに残った状態で `ndf ci merge` を打ち直すと、待ちへ戻らずに直ちに `stopped` で止まることも確かめる。項目を外せた後に打ち直すと、PR をキューへ追加し直し、新しい追加時刻から待つことも確かめる
  - **キュー側で照合を強制できない構成での扱い**: merge queue の最終の判定（キューの必須のチェック）は承認の記録も設定の版も読まない。そのため、最後の読み取りからキューのマージの完了までの間に設定が変わると、この設計でも止められない。たとえば、設定を変える別の PR が同じキューで先に入り、その数秒後に承認した PR がマージされる場合である。この設計は、キューへ追加した PR について、設定の版の照合を「`ndf ci merge` の最後の読み取りがキューの完了より先に起きた場合」にしか保証しない。これは、キューへ追加した後の却下（「この設計が保証しないこと」）と同じ範囲である
  - 採らなかった案は、却下の場合と同じく、承認の証跡と設定の版をキューの必須のチェックとして照らす workflow を足すことである。利用先ごとに必須のチェックと workflow を足す移行が要り、`release.cd` が `null` の利用先にも workflow を持ち込む（Value 4）。キューの検査 1 回ごとに Actions の実行も 1 回増える（Value 2）
  - 試験では、`ndf ci merge` がキューへ追加した後、PR がキューにある間にマージ先の設定を変えると、待ちの次の読み取りで PR がキューから外れ、`approval_stale` が返ることを確かめる。設定が変わらなければ、PR がマージされた時点で `OK` が返ることも確かめる。待ちは偽の時計で進め、本物の時間を待たない
- `_Rejudge` も、読み直した oid が `--approved-config` と違えば、承認が要らない判定に変わっていても進めずに止まる（初めの判定と同じ `approval_stale`）。照合の位置は、`needs_approval(again)` で早く戻る分岐より前である。止まる前に、初めの判定と同じくキューから外す
- 設定の版が同じなら、マージする主体は同じ本文と同じ PR から決まるので、別の値として渡さない。決め直した主体が `ndf_ci_merge` でなければ、同じく `approval_stale` で止まる

**承認を却下へ変えた後に古いマージのコマンドを打つ場合**: `--approved-config` は設定の変化しか見分けない。届け先が手動の行だけの設定では `ndf ci merge` が証跡を読まずにマージするので、利用者が承認を却下へ変えても、別のセッションに残った承認の時点のコマンドを打つとマージされる。そこで、提示に結び付いたマージのコマンドを、提示と承認した回答に結び付ける。

- `present` と `answer` が返す `ndf ci merge` のコマンドに、`--presentation <提示のコメントの ID>` と `--approval <承認した回答の正本のコメントの ID>` を入れる。`--approved-config` と同じく、提示が固定したマージする主体が `ndf_ci_merge` のときだけ返す
- `ndf ci merge` は、`--approval` を受けたら、承認が要るかによらず、`_approved_by` を呼ぶ前に次を確かめる。`--approval` の回答が、`--presentation` の提示への最新の回答（「`--after` の照合」の規則で決める有効な最新の回答）であり、承認で、`--presentation` の提示が今の HEAD への最新の提示である
- 満たさなければ、マージせずに `approval_stale` で止まる。理由には「承認した回答が、今の有効な回答ではない」と書く
- **古いコマンドで止まるときにキューから外す条件**: 止まるのは、打ったコマンドが古いからである。PR がキューにあるとき、それが今の有効な承認でキューに入ったものなら外さない。たとえば、利用者が承認 A の後に `present --reask` から承認 B を記録し、B のマージのコマンドで PR をキューへ入れた後に、別のセッションが A のコマンドを打ち直す場合である。A のコマンドがキューから無条件に外すと、利用者が改めて承認した PR がキューから外れる。そこで、却下への `--resume`（「却下への `--resume`」）と同じく、止まる前に次の順で決める
  - **キュー項目と承認の結び付け**: 新しい承認 B が記録されているだけでは、キューにある項目を残す理由にならない。承認 A のコマンドでキューへ入れた項目は、B のマージのコマンドが求める照合（B の `--approved-config`・`--presentation`・`--approval` と、`--method`・`--required`）を通っていないためである。そこで、キューの各項目を、その項目について照合を済ませた承認に結び付けて記録する
    - `--approval` を受けた `ndf ci merge` は、照合をすべて通した後、PR をキューへ追加したとき、または PR が既にキューにあったときに、PR のコメントを 1 件書く（マーカー `ndf:merge-queue-entry`）。コメントには、照合を済ませた `--approval` の回答の ID、`--presentation` の提示の ID、`--approved-config` の oid、その時点のキュー項目の追加時刻（`mergeQueueEntry { enqueuedAt }`）を書く。追加時刻は、キュー項目を見分ける値として使う。いったん外して追加し直すと新しい時刻になるためである
    - 項目が結び付いた承認は、今のキュー項目の追加時刻を持つ結び付けのコメントのうち、最も新しいものが指す承認とする。token と同じアカウントが書き、編集されていないコメントだけを数える
    - 書き込みは、提示に結び付いたマージでキューを使うときだけ、1 回の `ndf ci merge` につき 1 件増える（REST の書き込み +1）。読み取りは、下の判定が既に読むコメントの一覧を使うので増えない
  - 外さない: PR が今キューにある項目が結び付いた承認が、今の有効な承認である。今の有効な承認とは、今の HEAD への最新の提示への有効な最新の回答（「`--after` の照合」の規則）が承認で、その提示が固定した 4 行が今の値と同じで、提示と回答の両方を token と同じアカウントが書き、どちらも編集されていないものである。この承認は、古いコマンドの `--approval` と別の回答である。結果の `outputs.dequeue` は `superseded` にし、理由に「今の有効な承認でキューに入っている。この古いコマンドは打たない」と書く
  - 外す: 上に当たらない（有効な最新の回答が却下・回答が無い・提示の 4 行が今と違う・項目が結び付いた承認が今の有効な承認でない・結び付けのコメントが無い）。PR がキューにあれば `_dequeue_queued` で外し、結果を `outputs.dequeue` で返す。たとえば、承認 A でキューへ入れた後に設定が変わり、承認 B の回答だけが記録された時点では、項目は A に結び付いたままなので、A の待ちが設定の不一致を見つけると項目を外す。利用者は B のマージのコマンドを打てば、B の照合を通してキューへ入れ直せる
  - 判定は、上の確かめと同じコメントの一覧を使い、読み取りを増やさない。マージする主体が `ndf_ci_merge` の提示だけを数える（このコマンドを返すのは主体が `ndf_ci_merge` のときだけである）
  - 同じ判定を、`--approved-config` の照合で止まるとき（「承認が要らない判定に変わった場合」）にも使う。設定の変更の後に提示し直して記録した承認 B でキューに入った PR を、変更の前の承認 A のコマンドが外さないためである。`--approved-config` の照合は一覧を読む前に止まるので、承認が要らない判定のときは、外すかを決めるためだけにコメントの一覧（REST）を 1 回読む。PR がキューに無ければ読まない
  - **確かめた項目にだけ外す**: 外すと決めてから外す変更を送るまでに、キューの項目が入れ替わることがある。たとえば、古いコマンドが設定の版とコメントの一覧を読んだ後に、利用者が再承認し、そのマージのコマンドが PR を新しい項目としてキューへ入れ直す場合である。GitHub の外す変更（`dequeuePullRequest`）は PR の ID だけを受け、項目を指定できない。そのため、何も確かめずに送ると、古いコマンドが先に読んだ状態を根拠に、新しい項目を外してしまう。そこで、この設計では、外す側が確かめた項目にだけ外す変更を送り、間に合わずに外した場合は、新しい承認の側が入れ直す
    - 対象は、古いコマンドでの後始末（`--approval` の照合、`--approved-config` の照合、`_Rejudge`、キューの待ちの照合と期限）と、却下への `answer --resume` の 2 つである。どちらも、外すと決めた時点の項目の追加時刻（`mergeQueueEntry { enqueuedAt }`）を `hub.dequeue` に渡す。追加時刻は、判定に使った設定の照会（`branch_file_with`）か、キューの待ちの読み取りに載せて得るので、読み取りは増えない
    - `hub.dequeue` は、外す変更の前に打つ照会（「結果の取得の契約」）に `mergeQueueEntry { enqueuedAt }` を足す。今の項目の追加時刻が渡された値と違えば、外さずに `outputs.dequeue: entry_changed` を返す。照会は同じ 1 回のままで、読み取りは増えない。古いコマンドは `approval_stale` のまま止まり、却下への `--resume` は写しの補いだけを続ける。PR がキューに無ければ、これまでどおり `not_queued` を返す
    - 渡す値が無い呼び出し（却下を記録した直後の `answer` と、`ndf ci merge` の `_dequeue_queued` のうち上の後始末に当たらないもの）は、これまでどおり項目を確かめずに外す
    - 照会（最終の確認）と外す変更の間には、ほかの要求を挟まない。下の記録の書き込みも、照会より前か、外す変更の応答の後に置く。間に書き込みを挟むと、項目が入れ替われる時間が書き込み 1 往復分長くなり、新しい承認でキューに入れた PR を外しやすくなるためである。照会と外す変更の間は 1 回の要求の往復ほどしかないが、その間に起きる次の 2 つは防げない。1 つは、確かめた同じ項目へ新しい承認のコマンドが結び付けを書くこと（下の箇条）である。もう 1 つは、確かめた項目が別の項目に入れ替わり、PR だけを指定する外す変更が、その新しい項目を外すことである。どちらの場合も、外された項目の承認のコマンドが、ほかのコマンドが外したと分かれば入れ直せる。ただし、外す前に書く記録だけでは、実際にその要求で項目が外れたかも、どの項目が外れたかも分からない。そこで、上の 2 つの経路は、外す意図と外した結果を別のコメントに書く
      - 外す意図の記録（マーカー `ndf:merge-queue-dequeue`）: 外すと決めた後、`hub.dequeue` を呼ぶ前（外す照会より前）に 1 件書く。確かめた項目の追加時刻と、根拠にした回答の ID と、外す理由を書く
      - 外した結果の記録（マーカー `ndf:merge-queue-dequeue-result`）: `hub.dequeue` が結果を返した後に 1 件書く。意図の記録のコメントの ID と、結果（`removed`・`failed`・`entry_changed`・`not_queued`）を書く。`entry_changed` と `not_queued` は、外す照会で項目が変わっていたか PR がキューに無かったので、外す変更を送らなかった結果である。`entry_changed` のときは、照会で読んだ今の項目の追加時刻を書く。どちらも項目を外していないので、新しい承認のコマンドはこの記録では入れ直さない（下の条件の「結果が `removed`」に当たらない）。意図の記録を結果の記録で閉じておくと、新しい承認の待ちが、結果の無い意図の記録を見てコメントの一覧を読み直さずに済む。`removed` のときは、外す変更の応答（[`dequeuePullRequest`](https://docs.github.com/en/graphql/reference/mutations#dequeuepullrequest) の `mergeQueueEntry { enqueuedAt }`）が返した、実際に外れた項目の追加時刻を書く。確かめた項目と違っても、応答の値を書く。応答に項目が無ければ、追加時刻を「不明」と書く。応答を受け取れなかったとき（通信の失敗など）は書かない
      - 古いコマンドは、実際に外れた項目が確かめた項目と違っても `outputs.dequeue: removed` を返し、理由に、確かめた後に入れ替わった項目を外したことを書く。入れ直すのは、その項目に結び付けを書いた承認のコマンドである（下の箇条）
      - 外すと決めたときだけ書くので、書き込みが 2 回増えるのは外すと決めた場合だけである。外す照会で項目の入れ替わりが分かって外さなかった場合も、2 回書く
    - 新しい承認のコマンド（`--approval` を受けた `ndf ci merge`）は、自分が結び付けを書いた項目がキューから消えて PR が未マージだと待ちの読み取りで分かったときだけ、コメントの一覧（REST）を 1 回読む。入れ直すのは、次をすべて満たす結果の記録があるときだけである
      - 結果が `removed` で、実際に外れた項目の追加時刻が、自分が結び付けを書いた項目の追加時刻と同じ（「不明」は同じと数えない）
      - 結果の記録と、それが指す意図の記録を、どちらも token と同じアカウントが書き、どちらも編集されていない
      - 意図の記録の根拠の回答が、自分の `--approval` と別
    - 満たす記録があれば、ほかのコマンドが自分の項目を外したとみなす。自分の承認が今の有効な承認かを同じ一覧で確かめ直し、有効なときだけ 1 回だけキューへ入れ直して、新しい項目に結び付けを書き、待ちを続ける。通算の期限は数え直さない
    - 結果の記録が無い意図の記録があるとき（外す照会か外す変更の応答を待っている間か、応答を受け取れなかったとき）は、待ちの次の間隔でコメントの一覧をもう 1 回だけ読み直し、同じ条件で決める。それでも満たす記録が無ければ入れ直さない。意図の記録だけでは、外す要求が失敗した後にキューの必須のチェックで外れた場合と見分けられず、入れ直すとキューの検査が 1 回余分に動くためである。読み直しが増えるのは、この場合だけである
    - 入れ直さないときは、これまでどおりキューの検査で外れたとして止まる。結果の記録が無い意図の記録があったときは、理由に、ほかのコマンドが外したかを確かめられなかったことと、自分の承認のマージのコマンドを打ち直せばキューへ入れ直せることを書く
    - `outputs.dequeue` の値に `entry_changed` を足す（`result.schema.json` の列挙）
    - 試験では、古いコマンドがコメントの一覧を読んだ後、外す照会の前に、PR を外して新しい承認 B のコマンドで入れ直すと、古いコマンドが外さずに `entry_changed` を返し、結果の記録に `entry_changed` と B の項目の追加時刻が載り、B の待ちが入れ直さないことを確かめる。偽の GitHub に届いた要求の順を記録し、外す照会と外す変更の間に書き込みが無いことも確かめる。古いコマンドが外す照会を通った後、外す変更の前に、B のコマンドが同じ項目へ結び付けを書いた順では、項目は外れるが、B の待ちが結果の記録を見つけて 1 回だけ入れ直し、PR がキューに戻ることを確かめる。却下への `--resume` でも同じ 2 つの順を確かめる。待ちは偽の時計と偽のキューで進め、本物の時間を待たない
    - 試験では、古いコマンドが外す照会で項目 A を確かめた後、外す変更の前に、PR を外して B のコマンドで項目 B として入れ直す順も確かめる。外す変更は項目 B を外し、結果の記録に B の追加時刻が載り、古いコマンドは `removed` を返し、B の待ちが 1 回だけ入れ直して PR がキューに戻る
    - 試験では、外す変更を失敗させた後に、キューの必須のチェックで項目を外す順も確かめる。結果が `failed` の記録か、意図の記録だけが残り、B の待ちはコメントの一覧を読んで入れ直さずに止まる。意図の記録だけの場合は、一覧を 2 回読むことも確かめる。結果の記録を B の待ちの 1 回目の読み取りの後に書く順では、2 回目の読み取りで入れ直すことも確かめる
  - 試験では、承認 A の後に承認 B を記録し、B のマージのコマンドで PR をキューへ入れてから A のコマンドを打つと、`approval_stale` で止まり、PR がキューに残り、`outputs.dequeue: superseded` が返ることを確かめる。A の後に却下を記録してキューにある PR へ A のコマンドを打つと、PR がキューから外れることも確かめる
  - 試験では、次の順も確かめる。A のコマンドで PR をキューへ入れ、A の待ちが続く間にマージ先の設定を変え、`present --reask` から B の回答だけを記録する（B のマージのコマンドは打たない）。その後の A の待ちの読み取りで、`approval_stale` で止まり、PR がキューから外れ、`outputs.dequeue: removed` が返る。同じ順で、A が止まる前に B のマージのコマンドを打って既にキューにある項目へ結び付けを書いた場合は、A が止まっても PR がキューに残り、`superseded` が返る。待ちは偽の時計と偽のキューで進め、本物の時間を待たない
- 確かめに使うコメントの一覧は、承認が要る判定では `_approved_by` が読む 1 回を先に読んで使い回す。承認が要らない判定では、これまで一覧を読まなかったので、コメントの一覧（REST）が 1 回増える。増えるのは提示に結び付いたマージだけで、工程の `ndf ci merge` のステップ（`--approval` を渡さない）では増えない
- `_Rejudge` でも、読み直したコメントの一覧で同じ確かめをする。マージの直前の読み直しは、これまでも承認が要る判定で一覧を読み直しているので、承認が要らない判定のときだけ 1 回増える
- 試験では、手動の届け先だけの設定で承認を記録し、続けて `present --reask` から却下を記録した後に、承認の時点の `ndf ci merge` のコマンドを打つと、マージせずに `approval_stale` で止まることを確かめる。却下を挟まなければ、同じコマンドでマージへ進むことも確かめる
- 試験では、提示の後にマージ先の設定の届け先を自動から手動だけへ変え、同じ HEAD・マージ先のまま返されたコマンドを打つと、初めの判定で止まることを確かめる。設定の変更をマージの直前の確かめ（`_Rejudge`）の時点に起こした場合も止まることを確かめる。どちらも、PR がキューにある状態から打つと、止まる前に PR がキューから外れることを確かめる

却下は、次のどれかがあれば、元の回答の投稿より前の承認をすべて取り消す。この条件には、上の「元の回答が承認である」を当てない。どちらの場合も、却下の正本が「`--after` の照合」の規則でたどる有効な回答の連なりに入っていることを求める。規則 2 か規則 5 で数えないと決まった却下は、取り消しにも数えない。数えると、利用者が却下の後に改めて承認しても、その後に届いた無効な却下が新しい承認を取り消し、マージが止まるためである。

- 同じ対象（リポジトリ・PR・マージ先・HEAD）への却下の写し（`answer` が書く。本番へ反映されるかによらない）。写しの元の正本が、上の連なりに入っているときだけ数える
- 却下の正本。ただし、正本が回答した提示を読み、その提示が今の PR のリポジトリ・PR 番号・マージ先・HEAD を固定していて、提示と正本の両方を token と同じアカウントが書き、どちらも編集されていないときだけ数える（却下の写しの投稿が失敗した場合に備える）。マージ先を別のブランチへ変えた PR では、以前のマージ先への却下は、新しいマージ先への承認を取り消さない

時系列の前後は、写しの投稿の順ではなく、元の回答（正本）のコメントの投稿の順で比べる。写しは `answer --resume` で後から補えるので、写しの投稿の順で比べると、先にした却下の写しが、その後にした承認を取り消してしまう。比べる相手の、元の回答の行を持たない従来の経路の証跡は、その証跡のコメントの投稿の順を使う。

取り消す「元の回答より前の承認」には、写しと、元の回答の行を持たない従来の経路の証跡の両方を含める。工程の承認ゲートが書いた承認の後に、利用者がリリース承認ゲートで却下した場合も、`ndf ci merge` は承認と数えない。却下の後に利用者が工程の承認ゲートで改めて承認した場合は、却下の写しを後から補っても、その承認は取り消さない。

- 試験では、「`--after` の照合」の規則 2 の例の順も確かめる。承認 A（`--after none`）、却下 B（`--after A`）、承認 D（`--after B`）、却下 C（`--after none`）の順に投稿すると、C は規則 2 で除かれる。`ndf ci merge` と CD の判定は C を取り消しに数えず、D を承認と数える。C の写しを書いた場合も同じである

`ndf ci merge` が読むコメントの一覧は、これまでも証跡を数えるために取っている 1 回の一覧を使い、一覧の取得を増やさない。書き手は `same_writer`（コメントが持つアカウント ID と、既に読んでいる token の利用者の比較）で見るので、`hub.trusts` の権限の照会（`MEMBER`・`COLLABORATOR` の書き手 1 人につき最大 1 回）も増えない。照らすのは、マーカー `ndf:release-approval` を持ち、token と同じアカウントが書いたコメントだけである。

### CD の workflow が正本を数える条件

CD の workflow の承認の判定（`release-steps approval-check` と、`release-steps merge` がマージの直前に打つ `land.approval_state`）も、提示が固定した値を照らす。これまでの `approval_decide.judge` は、HEAD・資料の SHA-256・投稿の順だけで数えていた。利用者の承認の後にマージ先の設定で届け先が変わると、同じ HEAD への古い承認で、利用者が見ていない届け先へ配布できてしまう。

この設計では、`judge` に、承認が固定したマージ先・設定の版・マージする主体と、判定の時点の値を渡す。承認が値を固定する場所は、回答した者で分ける。

| 最新の回答 | 3 つの値を読む場所 | 承認と数える条件 |
| --- | --- | --- |
| 利用者の回答（`--by user`） | 回答した提示（「回答した提示:」の行の ID が指す提示のコメント） | その提示が今の HEAD への最新の提示で、3 つの値が判定の時点の値と同じ |
| MVV 判定の回答（`--by mvv`） | 正本自身の 3 行（`answer --by mvv` が書く） | 正本が今の HEAD への最新の回答で、3 つの値が判定の時点の値と同じ。提示の ID は求めない |
| 古い形の回答（この設計の前の NDF が書いた回答） | 「更新の前に提示・回答したリリース」の規則で結び付けた提示 | その節の確かめが通る |

- 判定の時点の値は、マージ先を PR の `base_ref`、設定の版をマージ先の `.ndf/project.json` の `branch_file` の oid、マージする主体をその本文から決めた値（「マージする主体」の表の「値」の列）とする。固定した主体と決め直した主体が、どちらも `workflow` か `workflow_dispatch` で、互いに同じでなければ数えない
- `release-steps merge` は、マージを送る直前の `land.approval_state` で、この照合をする。設定を読むのは、`approval-check` と `release-steps merge` の判定ごとに 1 回である
- 照合に使った設定は、判定だけでなく、CD の対象の判定と実際のマージにも使う。これまでの `Lander` は、起動したときに読んだ `Strategy` で本番のブランチ・承認の方式・マージの方式を決め、PR のマージ先が本番のブランチでなければ承認の照合を通さない経路（`_refusal` の非本番の分岐）を持っていた。この設計では、`release-steps merge` は判定で読んだマージ先の設定の本文から `Strategy` を作り直し、本番のブランチ・承認の方式・`merge.commit`・`merge.method` をその値で決める
- 提示の時点では本番宛てで、判定の時点では本番宛てでなくなった PR（提示の後にマージ先を変えた PR など）は、非本番のマージの経路へ渡さない。提示が固定したマージ先と今のマージ先が違うので、承認待ちで止まり、資料を作り直して提示し直すことを返す。承認のコメントで CD が起動した後にマージ先を変えても、変えた後のブランチへ、承認の照合を通らずにマージさせないためである
- 値が違えば、`approval-check` は承認していない状態を commit status に付け、`release-steps merge` はマージせずに承認待ちで止まる。利用者には、資料を作り直して提示し直すことを返す

### 更新の前に提示・回答したリリース

古い形の提示への承認は、資料に示した届け先と操作を今の設定で確かめられたときだけ引き継ぎ、確かめられなければ新しい資料で問い直す。この設計の前の NDF が書いた提示と回答は、この設計が使う行を持たないので、新しい形とは別の分岐で扱う。人の回答を失わず、止まった所から続けるためである（Value 3）。

| 古い形の記録 | 持たない行 | この設計の前の NDF で起きていたこと |
| --- | --- | --- |
| 古い形の提示 | マージ先・本番へ反映されるか・設定の版・マージする主体 | 資料は手元のチェックアウトの設定から組んでいた。どの版の設定で組んだかは残っていない |
| 古い形の回答 | 回答した提示（`--presentation` が無かった） | 回答は HEAD と資料の SHA-256 だけを持つ |
| 古い形の資料 | マージ先・設定の版 | `present` は、新しい形の資料に求める 2 行の照合をしていなかった |

**古い形の回答と提示の結び付け**: 「回答した提示:」の行が無い回答は、次をすべて満たす提示への回答とみなす。満たす提示が無ければ、その回答はどの提示にも結び付けず、承認にも却下にも数えない。

- その回答のコメントより前に投稿された提示のうち、投稿の順で最も新しい提示である
- 回答の HEAD と資料の SHA-256 の行が、その提示の行と同じである
- 承認として数えるときは、その提示が今の HEAD への最新の提示である（その後に提示し直していれば、前の回答は数えない）

この規則は、`present` が提示を省くか・写しを補うコマンドを返すかの判定、`answer --resume`、`ndf ci merge` が写しの元の回答を特定する判定、CD の workflow の判定（`approval-check` と `release-steps merge`）のすべてで使う。提示より前に投稿された回答は、どの規則でもその提示に結び付けない。

**古い形の承認を引き継ぐ条件**: 古い形の提示は設定の版を持たず、資料は手元の設定から組まれていた。提示の後にマージ先や設定のファイルが変わっていないことを確かめても、資料がその設定で組まれたことは証明できない。そこで、資料に示した内容そのものを今の設定と照らす。

これまでの資料の「## 届き方」の節は、2 種類の行でできていた。形の固定の文の 1 行（`- 届き方: {形の表示名}: {形の表の列 reach}`）と、届け先ごとの行（`- {target}（自動|手動）: {trigger}`。`forms_decide.delivery_line`）である。新しい形の行とは文面が違う。たとえば `package-plugin` の固定の文は、これまで「タグと GitHub Release を作り、…」で、新しい行は「タグと GitHub Release を作って公開。…」になる。行全体を 1 字ずつ比べると、配布の設定が変わっていなくても、標準の古い資料はどれも引き継げない。そこで、古い文面が示した操作と届け先を取り出し、今の設定で起きる操作と比べる。

- 古い文面の読み方は、これまでの形の表の列 `reach` の文ごとに、その文が承認者へ示した操作を、契約の表 `contracts/domains/release-forms-legacy.json`（この設計で足す）に固定する。列 `reach` はこの設計で消すので、古い文を読む表はここだけに置く。表の行は、これまでの `reach` の 5 つの文と次の値である

  | 形 | これまでの `reach` の文 | 示した操作（タグ・GitHub Release） | 示した届け先 |
  | --- | --- | --- | --- |
  | `package-plugin` | タグと GitHub Release を作り、パッケージの登録先やマーケットプレイスから利用者が取得する | タグと GitHub Release を作る | 届け先の行のとおり |
  | `service` | 本番ブランチへのマージの後に、設定の deliveries が指す CD が環境へ反映する | 作らない | 届け先の行のとおり（自動の行が 1 つ以上） |
  | `mobile` | ストアへ提出し、審査の後に公開する（提出は deliveries の手動の行） | 作らない | 届け先の行のとおり（手動の行が 1 つ以上） |
  | `procedure` | 設定の deliveries の手動の行の手順で配る | 作らない | 届け先の行のとおり（手動の行が 1 つ以上） |
  | `document` | 置き先のシステムへ提出する（deliveries の行） | 作らない | 届け先の行のとおり |

- 引き継ぐのは、次の 4 つがすべて成り立つときだけである
  1. 古い資料の形の固定の文の行が、表のどれかの行の「形の表示名」と「これまでの `reach` の文」に 1 字も違わずに一致し、その形が今の設定の形と同じ。一致する行が無ければ、示した操作を読めないので引き継がない
  2. 表の行が示した操作が、今の設定で起きる操作と同じ。タグと GitHub Release を作ると示した行は、今の設定の `tag` が値を持ち `github_release` が真のときだけ一致する。作らないと示した行は、`tag` が `null` のときだけ一致する。マージ先は本番のブランチでなければならない（古い資料は本番のチャネルの資料だけを引き継ぐ。資料の題の `（production）` で見分ける）
  3. 古い資料の届け先の行の集まり（`target`・自動か手動か・`trigger` の組）が、今の設定から同じ `delivery_line` で組んだ届け先の行の集まりと同じ（順は問わない）。表の「示した届け先」の括弧の条件も満たす
  4. 提示の投稿より後に、PR のマージ先が変わっていない（PR のタイムラインに `BaseRefChangedEvent` が無い）
- 今の設定は、新しく提示するときと同じ規則（「設定の取得元」と「PR 自身が配布の設定を変える場合」）で読む。つまり、PR の HEAD の設定（`branch_file` の同じ応答の本文）と照らし、マージ先の設定だけとは照らさない
- マージ先と HEAD のリリースの設定が違う PR（PR 自身が配布の設定を変える PR）では、照らさずに引き継がない。理由は 2 つある。1 つは、HEAD がマージ先の今の先端を含まないと、マージした後に効く設定が決まらない（新しく提示するときは資料を組まずに止まる場合）ことである。もう 1 つは、新しい形の資料が載せる「配布の設定の変更:」の行が古い形の資料に無く、承認者が変更を読んだとは言えないことである。マージ先の設定と一致するだけで引き継ぐと、承認者に示していない届け先へ配布する
- 試験には、NDF 11.0.52 の `materials_decide.render` が出した資料そのもの（ai-plugins の `package-plugin`・タグと GitHub Release あり・届け先 2 行の資料と、`tag: null` の `service`・自動の届け先 1 行の資料）を写した固定のファイルを使う。今の設定が同じなら引き継ぎ、`tag` か `github_release` か届け先の行を 1 つ変えると引き継がないことを確かめる。新しい形の届き方の行を組み直して比べる実装は、この試験で落ちる
- 引き継ぐときに提示が固定した値とみなすのは、元の記録から確かめられる値だけである。判定の時点の値をそのまま固定した値とみなすと、承認の後に設定したマージの方式・承認の方式・マージする主体（`merge_on` を含む）で、利用者が確かめないままマージされるためである。上の 4 つの条件は届け先と操作しか照らさないので、これらの値は別に確かめる
  - マージ先: 条件 4 で、提示の後にマージ先が変わっていないことを確かめているので、今の `base_ref` を固定した値とする
  - 設定の版: 提示を投稿した後に、マージ先の `.ndf/project.json` が変わっていないときだけ、今の設定の版を固定した値とする。変わっていなければ設定の本文も提示の時点と同じなので、マージを許す規則（「設定の取得元」の表の 1 行目）とマージする主体も提示の時点と変わっていない
  - 変わっていないかは、そのファイルを最後に変えたコミットが、提示より前にマージ先へ入ったと証明できる記録で決める。古い形の記録のときだけ打つタイムラインの照会（「照会の回数」）に、マージ先のブランチでこのファイルを最後に変えたコミット（`history(first: 1, path: ".ndf/project.json")`）と、そのコミットに結び付いた PR（`associatedPullRequests(first: 5) { baseRefName merged mergedAt }`）を載せて見る。照会は同じ 1 回のままである
    - 変わっていないとするのは、結び付いた PR のうち、マージ先が同じブランチ（`baseRefName` が今のマージ先と同じ）でマージ済みの PR があり、その `mergedAt` が提示の投稿時刻より前のときだけである。その PR がマージされた時点で、コミットはマージ先に入っていたので、マージ先へ入った時刻は遅くともその `mergedAt` になる
    - コミットの日付（`committedDate`）と、別のブランチ宛ての PR の `mergedAt` は使わない。マージコミットの方式では、提示より前の日付のコミットが提示の後に入る。別のブランチへ以前マージしたコミットを、提示の後にマージ先へ fast-forward すると、コミットの日付も PR の `mergedAt` も提示より前になる。どちらも、マージ先へ入った時刻を表さないためである
    - 条件に当たる PR が無いとき（直接の push や fast-forward で入ったコミットや、結び付いた PR がどれも別のブランチ宛てか、5 件に収まらないとき）は、提示の時点の設定の版を証明できないので、変わったとみなす
  - 提示の後に変わっていたか、変わっていないと証明できないか、履歴を読めないときは、マージを許す規則を確かめられないので引き継がない。下の箇条のとおり、新しい形の資料で提示し直す
  - 試験では、古い形の承認の後にマージ先の設定の `merge.method`・`approval.via`・`release.cd.merge_on` のどれか 1 つだけを変えると、届け先と操作が同じでも引き継がず、新しく提示することを確かめる。設定を変えるコミットを、提示より前に別のブランチ宛ての PR でマージしておき、提示の後にマージ先へ fast-forward した場合も、引き継がずに新しく提示することを確かめる
- 引き継げないときは承認と数えない。`present` は新しい形の資料で提示し直し、利用者に問い直す。利用者が見ていない届け先へ配布するより、問い直すほうを選ぶ。配布の設定が変わっていない標準の古い資料は、上の 4 つの条件で引き継ぐ

**`present` の古い形の分岐**: 最新の提示が古い形で、上の規則で結び付く回答があるときは、`present` は渡された新しい形の資料を照らす前に、この分岐で判定する。

- 引き継げるときは、新しく提示しない。結果は「`present` と `answer` の結果」の表の、既存の回答がある行と同じにする（写しが欠けていれば、写しを補うコマンド）。新しい形の資料が求める「マージ先:」「設定の版:」の行の照合は、この分岐では当てない
- ただし、マージする主体が `ndf_ci_merge` のときは、新しい形の提示を省く条件（「提示ごとの ID」）と同じ書き手の条件も当てる。古い形の提示とそれに結び付く回答を、どちらも今の token と同じアカウントが書き（`same_writer`）、どちらも編集されていないときだけ引き継ぐ。写しを補う `answer --resume` も `ndf ci merge` も、この条件を満たさない回答を数えないためである
- 引き継げないとき（書き手の条件を満たさないときを含む）、または結び付く回答が無いときは、渡された新しい形の資料を、通常の照合（「承認資料と提示の時点の照合」）を通して、今の token のアカウントで提示する。利用者には問い直す
- 試験では、古い形の承認を別のアカウントが記録した PR で `present` を打つと、写しを補うコマンドを返さずに新しく提示することを確かめる

**古い形の MVV 判定の正本**: この設計の前の `answer --by mvv` が書いた正本は、今の HEAD と回答の値だけを持つ。資料の SHA-256・提示の ID・マージ先・設定の版・マージする主体の行はどれも無い。照らせる記録が無いので、判定した時点の設定を確かめる方法が無く、引き継がない。

- CD の判定（`approval-check`・`release-steps merge`）と `ndf ci merge` は、3 行を持たない MVV 判定の正本を承認と数えない。`release-steps merge` は承認待ちで止まり、承認と数えなかった理由を構造化した値 `outputs.stale` で返す（下の「古い承認の理由の返し方」）
- **古い承認の理由の返し方**: CD は、自分が工程の中から起動されたのか、工程の外から起動されたのかを判断しない。`release-steps merge` の入力（PR と証跡）は工程を識別せず、同じ PR と証跡は、デプロイの工程からも、工程を通らずに直接起動した CD からも読めるためである。CD は古い判定の種類だけを返し、工程の中か外かは、再開する側が自分の状態から判断する
  - `outputs.stale` の値は、`mvv`（3 行を持たないか、3 行が今の値と違う MVV 判定の正本しか無い）と `user`（利用者の回答が指す提示の固定した値が今と違う）の 2 つにする。`result.schema.json` の `outputs` に、値を列挙した文字列として足す。理由の文は、工程の中か外かに触れず、どちらの判定が古いかだけを書く
  - 工程の中で再開する側は、デプロイの工程の `release-merge` のステップである（下の箇条）。工程は、自分のデプロイの工程が進行中であることを知っているので、`approval_stale` の失敗を記録し、`deploy` の再試行（`routes.retry`）で MVV 判定を取り直す
  - 工程の外で再開する側は、会話のセッションである。会話のセッションは、工程のプランを通さずに `dispatch-merge` か `gh workflow run` で CD を起動したことを知っているので、`outputs.stale` によらず、既存のリリース承認ゲート（`present` から利用者の回答）で人の回答を取る（手順 4 の表）
- 取り直しは既存のリリース承認ゲートで行う。更新の時点で保留中だった `pace: fast`・`auto` のリリースは、工程が止まった結果の経路を順に打つ。(1) `routes.retry`（`ndf progress retry <工程の実行の ID（ステートマシンの ID）> <リリース承認ゲートの工程の名前（工程表の行名）> --reason approval_stale`）。(2) 結果の `next`（`ndf progress next <工程の ID>`）。流し直したゲートが、今の HEAD とマージ先の設定で MVV 判定を出し直し、新しい `answer --by mvv` が 3 行を持つ正本を書く。設計 PR の `approval_stale` からの再開（決定 4 の表の 2 行目）と同じ経路である
- `routes.retry` が返るのは、工程に原因 `approval_stale` の失敗が記録されたときだけである（`progress/run.py` の `_failed_report`）。CD が止まっただけでは工程に失敗は記録されない。そこで、CD の停止を次のとおり工程へ記録する
  - 記録する工程は、リリース承認ゲートを持つデプロイの工程（`deploy`）である。記録するステップは、同じ工程でマージを確かめる `release` のプランの `release-merge`（`ndf ci merge --production-gate stale`）である
  - `release-merge` は、PR を CD が扱う（マージする主体が `workflow`・`workflow_dispatch`）とき、CD の判定と同じ関数（`approval_decide.judge`）で最新の正本を照らす。3 行を持たない MVV 判定の正本、または 3 行が今の値と違う MVV 判定の正本しか無ければ、`approval_stale` で止まる。工程はこの停止を原因 `approval_stale` の失敗として記録し、結果に `routes.retry`（工程 `deploy`）と `next` が返る
  - 判定に使うコメントの一覧と設定の照会は、`ndf ci merge` が既に読む 1 回ずつを使う
- 工程の外で CD が止まった場合（デプロイの工程が無い、または既に終わったリリース）は、工程に記録する先が無い。`release-steps merge` は、工程の中と同じく `outputs.stale: mvv` を返すだけである。会話のセッションは、自分が工程の外で CD を起動したので、「承認からマージまでの手順」の手順 4 の表のとおり、資料を作り直して `present` から利用者の回答（`--by user`）で承認を取り直す。MVV 判定は工程の中でしか出せないので、工程の外では人の承認に切り替える
- 試験では、同じ PR と同じ古い MVV 判定の正本から、工程の `release-merge` と、工程を通らない `release-steps merge` の両方を通し、`release-steps merge` の結果がどちらも同じ `outputs.stale: mvv` であること、工程の側だけが `routes.retry` を返すことを確かめる
- 試験では、デプロイの工程で CD が扱う版上げ PR に 3 行を持たない MVV 判定の正本だけがあるとき、`release-merge` が `approval_stale` で止まり、工程の結果に `routes.retry` が返ることを確かめる
- MVV 判定は AI の判定なので、取り直しても人の回答は失われない。人の回答（`--by user`）の引き継ぎは、上の「古い形の承認を引き継ぐ条件」で扱う
- 試験では、3 行を持たない MVV 判定の正本だけがある版上げ PR で、`approval-check` が承認と数えず、`routes.retry` と `next` を打つと 3 行を持つ正本が書かれてマージへ進むことを確かめる

**古い形の却下**: 古い形の提示への却下も、I1 と同じく、同じ対象（リポジトリ・PR・マージ先・HEAD）への、その却下より前に投稿された承認だけを取り消す。

- 却下が対象にしたマージ先は、却下の正本のコメントを投稿した時刻の PR のマージ先とし、PR のタイムラインの `BaseRefChangedEvent`（時刻と変更前後のブランチ）から求める。前後は、却下の正本のコメントの投稿の順で比べる
- タイムラインを読めず、マージ先を特定できないときは、同じ HEAD への、その却下より前の承認をすべて取り消す。誤ってマージする側へ倒さないためである。この場合、`present` は新しい形で提示し直し、利用者に問い直す
- 却下より後の新しい形の承認（マージ先を変えて提示し直した後の承認など）は、マージ先を特定できるかによらず取り消さない

**照会の回数**: タイムラインは 1 回の GraphQL の照会で読む。この照会は、判定する提示か却下が古い形のときだけ打ち、新しい形の記録だけなら打たない。古い形の記録がある PR では、`present`・`answer --resume`・`ndf ci merge`・`approval-check`・`release-steps merge` の判定ごとに 1 回増える（「決定 2」の費用の比較）。古い形の記録は更新の前のリリースにしか無いので、更新の後に新しく提示したリリースの費用は増えない

### 承認からマージまでの手順

この設計では、会話のセッションがリリースの PR を承認してマージするときは、次の順に打つ。単発のプランを手で組む操作は含まない。

1. `ndf release-steps present --repo <ベースリポジトリ> --pr <番号> --material <承認資料>` を打つ。承認資料には、版上げ PR を含めて、`ndf document-rebuild gate` が出した最終の資料（`outputs.material.path`）を渡す。`outputs.writer` が `answer` でなければ（`approval.via: review` の `github`・`merge.actor: human` の `land`）、今の経路（GitHub のレビュー・人のマージ）で進め、以下を打たない。`answer` なら、結果で次のように分ける

   | `present` の結果 | 進む先 |
   | --- | --- |
   | `GATE`（新しく提示した） | 利用者に質問し、手順 2 |
   | `OK`、`outputs.state` が `approved`、`next` が写しを補うコマンド | 利用者に問い直さず、`next` に `--by user` を足して打つ。その結果で手順 3 |
   | `OK`、`outputs.state` が `approved`、`next` がマージのコマンドか無し | 利用者に問い直さず、手順 3 |
   | `OK`、`outputs.state` が `rejected` | `next`（却下への `answer --resume`。写しを補い、PR がキューにあれば外す）があれば `--by user` を足して打つ。マージへは進まない。`next` が無いか、打った結果が `OK` なら終える |
   | `stopped` | 手順 4 の表 |

   セッションを入れ替えた後や、回答を記録した直後に止まった後も、同じ資料でこの手順 1 から打てば、既存の回答を失わずに続く（Value 3）
2. 利用者が会話で回答したら、`present` の `routes` から回答に当たるコマンド（`approved` か `rejected`。`--presentation` を含む）を選び、`--by user` を足して打つ。利用者の回答が無いまま打たない
   - 正本だけを書いて写しの投稿に失敗したとき、`answer` は `TrailError` で止まり、結果に `outputs.merge_approval: failed` と、写しを補うコマンド（`answer --resume <元の回答のコメントの ID>`）の `next` を入れて返す。この場合は `next` に `--by user` を足して打ち、写しだけを補う。利用者に問い直さない（正本に回答は残っている）
   - `answer --resume` が `outputs.merge_approval` に `written` か `already` を返したら、手順 3 へ進む。写しの投稿にまた失敗したら、同じ `next` を打ち直す。ほかの理由の `TrailError` で止まったら、手順 4 の表へ進む
3. `answer`（`--resume` を含む）か手順 1 の `present` が `OK` で、`outputs.state` が `approved` のときだけ、`outputs.merger` で分けて進める。`rejected` のときと、止まったときは、マージのコマンドを打たない
   - この条件を手順に置くのは、`ndf ci merge` が承認の要らない判定（届け先が手動の行だけで、本番へ自動で反映されない）では証跡を読まずにマージするためである（`ci_cli.py` の `_approved_by`）。この設計では、`present` と `answer` が返すコマンドに `--approval` を入れ、`ndf ci merge` が最新の有効な回答と照らすので、別のセッションに残った古い承認のコマンドを打っても止まる（「承認を却下へ変えた後に古いマージのコマンドを打つ場合」）。手順の条件は、この照合の前に、むだなコマンドを打たないためにも残す
   - `workflow`: 承認のコメントで workflow がマージするので、何も打たない
   - `workflow_dispatch`: 結果の `next`（`ndf release-steps dispatch-merge --repo <ベースリポジトリ> --pr <番号> --approval <回答の正本のコメントの ID>`）を打つ。同じ承認で打ち直しても、起動済みの実行があれば起動し直さない（「`dispatch-merge` の打ち直し」）。`dispatch-merge` の結果は次のとおりに進める（「起動した実行の特定と結果の受け取り」）。`dispatched` か `running` なら `next` の `--wait-run`（実行の ID が分からない応答では `--wait-listed`）を、`queued` なら `next` の `--wait-queue` を背景で打つ。待ちのコマンドの結果が `done` なら終え、`dispatched`・`running`・`queued` ならその `next` をまた背景で打つ。`approval_stale` か `stopped` なら手順 4 の表へ進む。`present` か `answer` の結果に `next` が無ければ（`merge_on` を書かない設定）、`release-workflow.md` の手順 4 のとおり `gh workflow run <cd.workflow> --repo <ベースリポジトリ> -f step=merge -f pr=<番号>` を打つ。`<ベースリポジトリ>` には結果の `outputs.repo` を入れ、作業場所の `origin` から決めない（「従来のテンプレートからの移行」「リポジトリと PR 番号の固定」）
   - `ndf_ci_merge`: 結果の `next` に入った、次の形のコマンドを打つ。`present` と `answer` が組んで返すので、会話のセッションは引数を組み立てない

   ```text
   ndf ci merge --repo <ベースリポジトリ> --pr <番号> --approved-head <提示した HEAD> --approved-base <提示したマージ先> \
     --approved-config <提示した設定の版> --presentation <提示のコメントの ID> --approval <承認した回答の正本のコメントの ID> \
     --method <merge.commit> [--required <ci.required_checks の名前> ... --budget <秒>]
   ```

   - `ndf ci merge` が `stopped`（`ci_pending`）を返したら（キューへ追加してから通算の期限に当たった）、`next` は無いので自動では打ち直さない。理由と `outputs.dequeue`（PR がキューから外れたか）を利用者に伝え、キューが動いていることを確かめた後に同じ `ndf ci merge` を 1 回打ち直すかを決める。`approval_stale` なら手順 4 の表へ進む（「キューへ追加した後の照合」）
   - `--repo` には、`present` が提示に使ったベースリポジトリを入れる（「リポジトリと PR 番号の固定」）。`--approved-config` は「承認が要らない判定に変わった場合」の照合に、`--presentation` と `--approval` は「承認を却下へ変えた後に古いマージのコマンドを打つ場合」の照合に使う

   - `--method` には設定の `merge.commit`（`merge`・`squash`・`rebase`）を渡す。省くと、`ndf ci merge` は GitHub で許された方式の先頭を選び、宣言と違う方式で本番ブランチの履歴を作りうるためである
   - マージの進め方（`merge.method`）は、`--method` では守れない。これまでの `GitHub.merge` は通常のマージを先に試し、拒まれたときだけキューを調べるので、`merge-queue` を宣言していてもキューが無ければ直接マージする。そこで、本番のブランチ宛ての PR では、`ndf ci merge` が初めの判定で読むマージ先の設定の本文から `merge.method` を読み、マージを送る前に次を確かめる。確かめる関数は `land.py`（`release-steps merge`）と共有する

     | `merge.method` | マージの前の確かめ | 通らないとき |
     | --- | --- | --- |
     | `direct` | `land.ruleset_mismatch` で、本番のブランチに merge queue が無いこと | 送らずに `refused` で止まる |
     | `strict`（本番のブランチに ruleset か従来のブランチ保護がある） | `land.ruleset_mismatch` で、ruleset か従来のブランチ保護のどちらかが最新のマージを求めること（2 つを合成した `up_to_date`）。加えて `check_production_pr` の `strict` の確かめ（head が本番の HEAD を含む） | 送らずに `refused` で止まり、PR を本番の HEAD に追いつかせることを返す |
     | `strict`（本番のブランチに ruleset も従来のブランチ保護も無い） | `check_production_pr` の `strict` の確かめ（head が本番の HEAD を含む）だけ。最新のマージを GitHub に求めない | 送らずに `refused` で止まり、PR を本番の HEAD に追いつかせることを返す |
     | `merge-queue` | `land.ruleset_mismatch` で、merge queue があり、キューのマージの方式が `merge.commit` と同じこと | 送らずに `refused` で止まる。キューを経ずに直接マージしない |

     表の確かめに使う事実（キューの有無・キューのマージの方式・最新のマージの要否）は、規則の一覧だけを読む関数から得る。最新のマージの要否だけは、従来のブランチ保護の値と合成する（決定 2 の同じ箇所）。`strict` の「head が本番の HEAD を含む」は比較の GET 1 回で見る（決定 2 の「`ndf ci merge` のマージの方式の確かめの読み取り」）

     確かめが通れば、`direct` と、規則がある `strict` は `--method` の方式でマージする。規則が無い `strict` は、これまでの `Lander.land` の早送りの経路（`Lander._fast_forward`。確かめた本番の HEAD から本番のブランチが進んでいないときだけ、承認したコミットを早送りで入れる）を使う。GitHub の保護ルールを使わず、NDF の `strict` で本番の HEAD を守る利用先（private リポジトリの Free プランなど）が、承認と検査を終えた PR をリリースできるようにするためである。`ndf ci merge` もこの経路を `land.py` と共有し、2 か所に書かない。これまでの動作は `test_strict_without_ruleset_fast_forwards_only_a_head_that_contains_the_tip` が固定しており、この設計でも変えない
     `merge-queue` では、通常のマージの要求（REST の `PUT /pulls/{番号}/merge`）を送らず、キューへの追加（GraphQL の `enqueuePullRequest`。`github_merge.ENQUEUE_MUTATION`）だけを送る
   - `require_method` は、キューのマージの方式を確かめるフラグで、キューへの追加だけを送る指定ではない。これまでの `GitHub.merge` は、このフラグが真でも通常のマージを先に送る。merge queue を迂回できる認証情報で実行すると、この要求がそのまま通り、キューの検査を経ずに本番のブランチへ反映される。そこで、`GitHub.merge` に、通常のマージを送らずにキューへの追加だけを送る経路を足す
   - キューへの追加だけを送る経路は、`merge.method: merge-queue` を宣言した本番ブランチ宛てのマージに使う。`release-steps merge`（`land.py`）では、本番の PR をマージする `Lander._merge` の呼び出しがこれに当たる。`Lander._sync` が本番からベースへ戻す PR をマージするときも同じ `_merge` を通る。戻す PR には本番の `merge.method` を使い回さず、戻し先（ベースブランチ）自身の GitHub の規則で経路を決める。ベースブランチの規則の一覧（上の表の確かめと同じ関数）に merge queue があれば、キューへの追加だけを送る。無ければ通常のマージを送る。経路は `_merge` の中で固定せず、呼び出し元がマージ先とその規則から決めて渡す
     - マージの方式も同じく呼び出し元が決めて渡す。これまでの `Lander._sync` は `SYNC_METHOD`（`merge`）を固定で渡し、`GitHub.merge` は渡した方式とキューのマージの方式（`mergeMethod`）が違うと拒む。そこで、ベースブランチに merge queue があれば、同じ規則の一覧から読んだキューの `mergeMethod`（`merge`・`squash`・`rebase`）を `_merge` に渡す。キューが無ければ、これまでどおり `SYNC_METHOD` を渡す。読み取りは、キューの有無を見る同じ 1 回の規則の一覧で足り、増えない
     - 本番の `merge.method` を使い回さないのは、本番にだけキューがある利用先で、キューの無いベースブランチへのキューの追加が拒まれ、戻す PR が入らないためである。逆に、戻す PR のキューを一律に無効にすると、ベースブランチでキューが必須の利用先で、通常のマージが拒まれて戻せない
     - ベースブランチの規則の一覧の読み取り（REST）が、戻す PR 1 件につき 1 回増える（本番の読み取りとはブランチが違うので使い回せない）
   - 試験では、本番のブランチにだけキューがある設定と、ベースブランチにもキューがある設定で `release-steps merge` を通す。前者では本番の PR はキューへの追加だけで入り、戻す PR は通常のマージで入る。後者では戻す PR もキューへの追加だけで入ることを確かめる。ベースブランチのキューのマージの方式が `squash` の設定では、戻す PR が `squash` で渡されて拒まれずにキューへ入ることも確かめる
   - 承認した HEAD の必須のチェックの結果を待ってからマージするため、`present` と `answer` は、組むマージのコマンドに `--required` と `--budget` を入れる。値の取得元は次のとおりで、会話のセッションは値を選ばない

     | 引数 | 取得元 | 未指定のときの扱い |
     | --- | --- | --- |
     | `--required` | マージ先の設定の `ci.required_checks`（工程のマージのステップが `required` として読む値と同じ。`progress/invoke.py` の `PROJECT_KEYS`）。名前を 1 つずつ渡す | 空か無ければ渡さない（下の箇条） |
     | `--budget` | 工程の CI のステップと同じ待ちの秒の既定（`contracts/templates/params.json` の `ci_budget` の `default`。今は 3600）。`docrebuild/cli.py` の `_ci_watch` も同じ値を使う | `--required` を渡すときは必ず渡す（`ndf ci merge` は `--required` だけでは `invalid` で止まる） |

     - 待ちの秒を設定のキーとして足さないのは、利用先ごとの待ち時間は工程の CI のステップでもこの既定を使っており、リリースだけ別の値を持つ理由が無いためである。既定を変えるときは `params.json` の 1 か所を直す（Value 11）
   - `ci.required_checks` が空なら `--required` と `--budget` を渡さない（必須のチェックを待たない。`ndf ci watch` が空の宣言で止まる件は [#4472](https://github.com/devbasex/ai-plugins/issues/4472) で別に扱う）
4. 止まったときは、止まった結果で次の表のとおりに再開する。HEAD・マージ先・設定の版のどれかが変わった場合は、以前の資料のままでは `present` が照合に失敗するので、資料から作り直す

   | 止まった結果 | 原因 | 再開の手順 |
   | --- | --- | --- |
   | `answer` が `outputs.merge_approval: failed` | 写しだけが欠けている | 結果の `next`（写しを補うコマンド）に `--by user` を足して打ち、手順 3 |
   | `ndf ci merge` が承認待ち（終了コード 10） | 写しが欠けているか、その間に提示か回答が変わった | 同じ資料で手順 1 の `present` を打ち直し、手順 1 の表で分ける。写しだけが欠けていれば写しを補うコマンドが返り、提示か回答が変わっていれば新しく提示した `GATE` が返る |
   | `ndf ci merge` が `approval_stale`、CD の判定が承認待ち、`answer`・`answer --resume` が提示の 4 行の照合で `TrailError`、`present` が資料の行の照合で `TrailError` | HEAD・マージ先・設定の版のどれかが変わった | 今の対象で資料と質問を作り直す（`release-steps materials` を今と同じ引数に `--out <ファイル>` を添えて打ち、`ndf document-rebuild gate` で質問を組む）。作り直した資料を `present --material <ファイル>` で提示し、手順 2 で回答を取り直す |
   | `answer` が提示の書き手の違いで `TrailError` | 提示を別のアカウントが書いた | マージを打つ token と同じアカウントで、同じ資料の `present` を打ち直す（新しく提示され、手順 2） |
   | `answer` が「問うた後に別の回答が記録された」で `TrailError` | 結果を受け取れなかった回答を再送する間に、利用者が別の回答を記録した | 同じ資料で手順 1 の `present` を打ち直し、記録済みの回答（`outputs.state`）を利用者に伝える。利用者が回答を改めるときは `present --reask` の `routes` で手順 2 |
   | `answer`（却下）がキューから外せずに `TrailError` | 却下は記録した。PR がキューに残っている | 結果の `next`（却下への `answer --resume`）に `--by user` を足して打つ |
   | `dispatch-merge`（`--wait-run` を含む）が `approval_stale` と `outputs.stale: user` | 承認の後に HEAD・マージ先・設定の版のどれかが変わった | 上の「`ndf ci merge` が `approval_stale`」の行と同じく、資料と質問を作り直して提示し、手順 2 で回答を取り直す |
   | `dispatch-merge`（`--wait-run`・`--wait-listed`・`--wait-queue` を含む）が `stopped`（`approval_stale` 以外）で `next` がある | 実行が失敗した（PR がマージ済みで戻す PR か記録が残った場合を含む）か、`--wait-queue` の待つ PR がキューを出たか、起動の要求から作られた実行が載るまでの上限まで一覧に載らなかった | 結果の `next`（起動し直すかを決める `dispatch-merge`。載らなかった場合は `--redispatch` 付き）を、利用者に問わずに打つ |
   | `dispatch-merge`（待ちのコマンドを含む）が `stopped`（`ci_pending`）で `next` が無い | 通算の待ちの期限に当たったか、GitHub の障害の最中に待つ上限に当たった。配布の内容も承認も変わっていない | 自動では打ち直さない。理由の実行か意図の記録の URL と、障害の情報の URL（理由にあれば）を利用者に伝える。利用者に起動し直すかを問わない（起動し直してよい場合は、`dispatch-merge` が `next` に `--redispatch` を返し、上の「`next` がある」の行で会話のセッションが打つ。「起動の要求の記録」）。承認は取り直さない。セッションを入れ替えた後や利用者が進み具合を尋ねたときに、同じ `--approval` で `dispatch-merge --recheck` を 1 回打ち、結果のとおりに進む（「期限切れや実行が見つからない後の確かめ直し」）。`approval_stale` が返ったときだけ、上の `approval_stale` の行へ進む |
   | `dispatch-merge`（待ちのコマンドを含む）が `stopped`（`ci_pending` 以外）で `next` が無い | 同じ承認での起動し直しの上限に当たった（期限を過ぎた後に実行が失敗した場合を含む） | 理由の実行の URL を利用者に伝え、自動では打ち直さない。原因を直した後は、上の「`ndf ci merge` が `approval_stale`」の行と同じく資料と質問を作り直して提示し、手順 2 で回答を取り直す |
   | 会話のセッションが工程の外で起動した CD（`release-steps merge`）が、`outputs.stale: mvv` を返して承認待ち（`dispatch-merge` の経路では `--wait-run` が同じ `outputs.stale: mvv` を返す） | 更新の前の MVV 判定か、判定の後に設定が変わった MVV 判定しか無い。工程の外なので、MVV 判定を取り直す工程が無い | `release-steps materials` を今と同じ引数に `--out <ファイル>` を添えて打ち、`ndf document-rebuild gate` で質問を組み直す。`present --material <ファイル>` で提示し、手順 2 で利用者の回答（`--by user`）を取る |


## 処理の流れ

```mermaid
sequenceDiagram
    participant U as 会話のセッション
    participant P as PR のコメント
    participant C as ndf ci merge
    U->>P: release-steps present（資料のマージ先・設定の版を照らし、マージ先・反映・設定の版・主体を固定）
    U->>P: release-steps answer --presentation --by user
    P-->>U: 固定した値と提示の書き手を照らし、正本 ndf:release-approval
    U->>P: 主体が ndf ci merge で本番へ反映されるなら、写し ndf:merge-approval
    U->>C: 回答が承認のときだけ ndf ci merge --repo --pr --approved-head --approved-base --approved-config --presentation --approval --method [--required --budget]
    C->>P: 写しと、元の回答が最新の提示への有効な最新の回答か・元の提示の設定の版と主体が今と同じかを読む
    C->>C: merge.method の確かめ（ruleset・本番の HEAD を含むか）
    C-->>U: 承認ありならマージ、無ければ 10 で止まる
```

この設計の流れでは、次を守る。

- 回答を書く前に、提示で固定した値を照らす。主体が `ndf ci merge` なら、token の利用者のアカウント ID を読めることと、そのアカウントが提示を書いたことも確かめる。どちらかを確かめられない場合は、正本も写しも投稿する前に止まる
- 回答が却下か、`answer` が止まったときは、会話のセッションはマージの手順へ進まない
- 正本の投稿の後に写しの投稿が失敗した場合は、正本を残して止まる。打ち直し（`answer --resume`）は正本を重ねず、写しだけを補う
- 回答が承認でマージが本番へ反映されない（`manual` の届け先だけ・本番でないマージ先）なら、写しは書かない。却下は反映されるかによらず書く（先の承認を取り消す）

## 決定の記録

### 決定 1: 承認する人が実際に起きる操作を読めるよう、質問の文と承認資料の届き方を設定の値から決める

- **質問**: タグも GitHub Release も作らない利用先で、質問の文と承認資料が「タグと GitHub Release を作る」と示す食い違いを、どこで直すか
- **選んだ案**: 承認の操作を決める関数が設定の `tag`・`github_release`・本番のブランチ・本番の自動の届け先を読み、上の表で操作を決める。質問・選択肢の説明・承認資料の届き方は、同じ関数の結果を使う。`tag` が `null` ならどの形でもマージ先と届け先を問い、本番の手動の届け先があれば、その `target` を続ける
- 採らなかった案: 質問の文を読み手役の AI が直す（質問は記録と 1 字も変えずに受け渡す決まりで、読み手役の回答しだいで通るかが揺れる。#4621 の追記が同じ症状を示す）
- 採らなかった案: 組み合わせごとの行を表に足す（届け先と本番のブランチ名は設定ごとに違う値で、行では持てない）
- 採らなかった案: 操作を伏せた一般的な文にする（「本番へ届けてよいですか」では、承認する人が何が起きるかを読めない）
- 採らなかった案: `package-plugin` 以外の形は今の固定の文を優先する（`tag` が `null` の `service` で、受け入れ条件 2 のブランチ名と届け先が質問に入らない）
- 採らなかった案: `tag` が `null` で `github_release` が真なら GitHub Release を問う（`release-steps publish` がこの組み合わせで GitHub Release を作らず、実行されない操作を承認させる）
- **代償**: 質問の文が設定の値に依るため、設定を変えると、変える前に記録した質問とは文が一致しなくなる。質問は承認の直前に毎回作り直す。ただし、作り直してから提示するまでの間に設定が変わる場合があるので、資料に作ったときのマージ先と設定の版を書き、`ndf document-rebuild gate` が読み手役を起動する前と、`present` が提示の時点で、その値と照らす（「承認資料と提示の時点の照合」）。`tag` が `null` の `service`・`mobile` などでも質問の文が変わる
- 作り方: 自前で作る
- 比べた候補: 外部に比べる候補は無い（「外部の調査」の最後の箇条）
- 根拠: Value 1「承認の場には、決めたこと・まだ確かめていないこと・MVV に照らした判定が中身の分かる語でそろって届き」・Value 4（MVV バージョン 11）

### 決定 2: 承認を 1 回記録すればマージまで進めるよう、`release-steps answer` が正本からマージの承認の証跡の写しを作る

- **質問**: `release-steps answer` の記録が `ndf ci merge` の判定に数えられない食い違いを、どちらの側で直すか（要求仕様の未決の 1 行目）
- **選んだ案**: 利用者の回答の正本は `ndf:release-approval` の証跡にする。マージする主体が `ndf ci merge` のときだけ、`release-steps answer` が正本から `ndf:merge-approval` の写し（回答した者の種別は `user`、元の回答のコメントの ID を持つ）を作る。`ndf ci merge` は、写しの元の回答が今も最新の提示への有効な最新の回答で、承認であるときだけ数える。書く処理は `ndf ci answer` と共有する 1 つの関数にする。結果に書いたかを出す
- 採らなかった案: `ndf ci merge` がリリースの承認の証跡だけを読んで承認と数える（リリースの証跡は PR と HEAD にだけ結び付き、マージ先と「本番へ反映されるか」を持たない。マージ先が変わった後の承認を数えてしまう）。この設計で `ndf ci merge` が正本を読むのは、写しを数えないと決めるためだけである
- 採らなかった案: 2 つの証跡をそれぞれ独立した正本として書く（同じ回答が 2 か所の正本になり、片方だけが書けたときに workflow と `ndf ci merge` の判定が分かれる。Value 8「同じ事実を 2 か所に持たない」）
- 採らなかった案: 手順書だけで 1 つの手順にする（会話のセッションの承認を渡す口がマージの側に無く、単発のプランを手で組む回避が残る。条件 5 を満たせない）
- 採らなかった案: 承認を書く新しいコマンドを足す（利用者の承認を書く口が `answer` と重なって 2 つになる）
- **費用の比較**（Value 2: 費用が増える仕組みを足すときは、その理由と代わりの案を示す）: 承認 1 件の経路の全体（資料の作成からマージまで）で、これまでより増える呼び出しを、マージする主体ごとに数えた。「設定の照会」は、マージ先の `.ndf/project.json` を本文と oid で返す `branch_file`（GraphQL 1 回）である

  | 工程 | `ndf_ci_merge` | `workflow_dispatch` | `workflow`（`approval_comment`） |
  | --- | --- | --- | --- |
  | `release-steps materials`（版上げ PR では `assemble`。資料に設定の版を書く） | 設定の照会 +1 | 設定の照会 +1 | 設定の照会 +1 |
  | `ndf document-rebuild gate`（質問を組む。資料と別のコマンドで打つ標準の経路） | 設定の照会 +1 | 設定の照会 +1 | 設定の照会 +1 |
  | `release-steps present`（資料と照らし、提示に固定する） | 設定の照会 +1 | 設定の照会 +1 | 設定の照会 +1 |
  | `release-steps answer`（提示と照らす） | 設定の照会 +1。写しの投稿 +1（本番へ反映されるときだけ）。コメントの一覧 0。却下のときだけ、キューの読み取り（GraphQL）+1 | 設定の照会 +1 | 設定の照会 +1 |
  | マージの起動 | 0（これまでも `ndf ci merge` を打つ） | CLI の起動 0、Actions の起動の要求 0（これまでの `gh workflow run` の 1 回ずつを `dispatch-merge` の 1 回ずつで置き換える）。実行の一覧の読み取り（REST）+1、コメントの一覧（REST）+1（PR が未マージなら承認の有効性、マージ済みなら後処理の完了の記録を見る）、設定の照会 +1。起動の要求を送るときだけ、起動の要求の記録の投稿 +2 | 0 |
  | マージの完了の待ち（`--wait-run`） | 0（`ndf ci merge` の中で待つ） | CLI の起動 +1、実行の状態の読み取り（REST）+N（N は読む回数。間隔は方針 `test-triage.check-wait`、上限は `ci_budget` の既定の秒）、完了の後の PR の状態の読み取り（GraphQL）+1。PR がマージ済みなら、後処理の完了の記録を見るコメントの一覧（REST）+1 | 0 |
  | `release-steps merge` の最初の確かめ（`--approval` を受けた実行ごと） | 0 | コメントの一覧の読み取り 0（マージの判定のために読む一覧を使う）。同じ承認の後処理の完了の記録が見つかったときだけ、書き手の権限の読み取り（REST）+1 | 0 |
  | マージの判定 | `ndf ci merge`: 設定の照会 0（初めの判定の照会を使う）。規則の一覧の読み取り（REST）+1（ページ数ぶん）、`strict` では比較（REST）+1 | `approval-check` と `release-steps merge` の判定: 設定の照会 各 +1。規則の読み取り 0（`release-steps merge` はこれまでも `rule_facts` を読む）。`release-steps merge` が後処理を終えたときの、後処理の完了の記録の投稿 +1 | 判定は同左。後処理の完了の記録は `--approval` を受けたときだけ書くので、投稿は増えない |
  | 合計（どの承認でも増える分。却下・キューへの追加など、条件しだいで増える分は表の下の箇条に書く） | 設定の照会 +4、投稿 +1、REST +1（`strict` は +2） | 設定の照会 +7、GraphQL +1、CLI +1、REST の読み取り +3+N（`release-steps merge` の最初の確かめで後処理の完了の記録が見つかれば +4+N）、投稿 +3（起動の要求の記録 2 件と後処理の完了の記録 1 件）。Actions の起動の要求は増えない | 設定の照会 +6 |

  - MVV 判定で承認する設定（`pace: fast`・`auto`）では、`answer --by mvv` も正本に 3 行を書くために設定の照会を 1 回打つ。利用者の `answer` の行と同じ +1 で、合計は変わらない
  - PR 自身が配布の設定を変えるかは、設定の照会の同じ GraphQL の中で HEAD の `.ndf/project.json` も読んで見分けるので、照会は増えない。2 つのリリースの設定が違うときだけ、比較の GET（REST）が資料・質問・提示を組むコマンドごとに 1 回増える
  - 却下を記録した `answer` は、正本の投稿の後に `hub.dequeue` を呼ぶので、却下 1 回につき GraphQL の読み取り（`isInMergeQueue` と PR の ID）が 1 回増える。PR がキューにあれば、外す変更（GraphQL）がさらに 1 回増える。却下の投稿の前に打つ設定の照会の `isInMergeQueue` で代えないのは、照会の後にキューへ追加された PR を見落とすためである（「却下とキューへの追加が重なるとき」）。承認の記録では増えない
  - `ndf ci merge` は、`merge.method: merge-queue` でキューへ追加したときだけ、追加の後にコメントの一覧を 1 回読み直す（却下との重なりを見つけるため）。直接マージする `direct`・`strict` では増えない
  - `--approved-config` を受けた `ndf ci merge` は、キューへ追加した後、PR がキューを出るまで、設定の照会（GraphQL）を N 回読む（N は待つ長さで決まる。間隔は方針 `test-triage.check-wait`、上限は、キューへ追加した時刻から数える `ci_budget` の既定の秒で、打ち直しても延びない）。これまでは `ci_pending` で終わり、キューの完了をだれも確かめていなかった分である。CLI の起動は増えない（同じ `ndf ci merge` の中で待つ）が、その CLI がキューの完了まで動き続ける
  - 提示に結び付いた `ndf ci merge`（`--approval` を持つ）は、承認が要らない判定のときだけ、初めの判定と `_Rejudge` でコメントの一覧（REST）を 1 回ずつ読む（「承認を却下へ変えた後に古いマージのコマンドを打つ場合」）。承認が要る判定では、これまでの一覧を使い回すので増えない
  - 提示に結び付いた `ndf ci merge` は、キューへ追加したとき、または既にキューにある PR の照合を通したときに、キュー項目と承認の結び付けのコメントを 1 件書く（REST の書き込み +1。「キュー項目と承認の結び付け」）。キューの待ちが期限に当たったときだけ、外す項目を決めるためにコメントの一覧（REST）を 1 回読む。この 1 件が無いと、新しい承認が記録されただけで古いコマンドが項目を残し、新しい承認の照合を通っていない項目がマージされる
  - 古いコマンドの後始末と却下への `--resume` が PR をキューから外すときだけ、外す意図と外した結果の記録のコメントを 1 件ずつ書く（REST の書き込み +2）。結び付けを書いた項目がキューから消えて PR が未マージのときだけ、新しい承認の `ndf ci merge` がコメントの一覧（REST）を 1 回読み（結果の記録の無い意図の記録があれば、もう 1 回）、ほかのコマンドが外していれば 1 回だけキューへ入れ直す（「確かめた項目にだけ外す」）。外す前の項目の確かめは、外す照会に追加時刻を載せるので、読み取りは増えない
  - `dispatch-merge` の経路では、起動の要求の記録（意図と応答の 2 件）と後処理の完了の記録（1 件）で、リリース 1 件につき投稿が 3 回増える。代わりの案は、実行の一覧と時刻だけで判定することである。この案では、キューがマージした時刻と実行が終わった時刻の前後によって、残った後処理を済んだと数え、受け付けの分からない起動では利用者に Actions の画面での確認を頼むことになる（「後処理の完了の記録」「起動の要求の記録」）。`--wait-listed` は、上限を決めるためにコメントの一覧（REST）を始めに 1 回読む。`--wait-listed` を使うのは、`204` の応答のときと、応答を受け取れなかったときだけである
  - 表は、これまでの手動の起動（`gh workflow run` の CLI 1 回と Actions の起動の要求 1 回）を含めた基準で数える。`dispatch-merge` は、これまでの `gh workflow run` と同じく CLI の起動 1 回と Actions の起動の要求 1 回を使うので、どちらも増えない。これに、`cd.workflow` と既定のブランチを読む設定の照会 1 回と、起動済みの実行を探す一覧の読み取り 1 回が加わる。どれも上の表の「マージの起動」の行に含めた。起動の後は、背景で打つ `--wait-run` の CLI 1 回が、実行が終わるまで実行の状態を読み、終わったら PR の状態を 1 回読む（表の「マージの完了の待ち」の行）。読む回数 N は実行の長さで決まり、方針 `test-triage.check-wait` の間隔は読んだ結果が変わらない間は伸びるので、長い実行ほど 1 分あたりの読み取りは減る。これまでは利用者が Actions の画面で終わりを確かめていた操作を、会話のセッションが CLI で受け取る分である。打ち直しや起動し直しの待ちは、同じ通算の上限の中に収まる（「同じ承認での起動し直しの上限」）。一覧は承認を記録した時刻より後の実行に絞るので、ふつうは 1 ページで終わる。絞った後も 100 件を超えるときだけ、ページ数ぶん読み取りが増える
  - 起動済みの承認を再開する（同じ承認で `dispatch-merge` を打ち直す）場合の費用を、2 つの案で比べた。一覧を読む案を選ぶ

    | 案 | 打ち直し 1 回で増えるもの | 採るか |
    | --- | --- | --- |
    | 起動済みの実行を一覧で探し、あれば再利用する（この設計） | 設定の照会 1 回、実行の一覧の読み取り（REST）1 回、未マージの PR ではコメントの一覧（REST）1 回。起動の要求も workflow の実行も増えない | 採る |
    | 確かめずに起動の要求を送り直す | 設定の照会 1 回、起動の要求 1 回、workflow の実行 1 回（ランナーの起動と NDF の導入を含む）。2 つ目の実行はマージ済みの PR を見て何もせずに終わる | 採らない。役に立たない実行に Actions の時間を使う（Value 2） |

    初回の `dispatch-merge` でも一覧の読み取りが 1 回増える。打ち直しが無ければ読まずに済む回数だが、セッションが入れ替わったかを `dispatch-merge` は知らないので、毎回読む。読み取り 1 回は workflow の実行 1 回より小さい
  - 更新の前の古い形の提示や却下がある PR だけ、タイムラインの照会（GraphQL 1 回）が、それを判定するコマンドごとに増える（「更新の前に提示・回答したリリース」の「照会の回数」）

  | 古い形の記録を判定するコマンド | `ndf_ci_merge` | `workflow_dispatch`・`workflow` |
  | --- | --- | --- |
  | `release-steps present` | タイムライン +1 | タイムライン +1 |
  | `release-steps answer --resume`（写しが欠けているとき） | タイムライン +1 | — |
  | `ndf ci merge` | タイムライン +1 | — |
  | `release-steps approval-check`・`release-steps merge` | — | タイムライン 各 +1 |
  | 合計 | タイムライン +2（`--resume` を打てば +3） | タイムライン +3 |

  古い形の承認を引き継ぐときに今の設定の届け先の行と操作を組むのは、そのコマンドが既に打った設定の照会の本文から組むので、照会は増えない

  照会を減らす代わりの案と比べた。

  | 代わりの案 | 減る呼び出し | 採らない理由 |
  | --- | --- | --- |
  | `answer` は照会せず、`present` が読んだ本文と oid を使う | 各経路の設定の照会 −1 | 提示から回答までに設定が変わっても気づかない（I2）。利用者の回答は数分から数時間後になる |
  | CD の判定は照会せず、`answer` の照合を信じる | workflow の経路の設定の照会 −2 | 回答からマージまでに設定が変わると、利用者が見ていない届け先へ配布する（「CD の workflow が正本を数える条件」） |
  | 資料に設定の版を書かず、`present` だけが照会する | 各経路の設定の照会 −1 | 資料を作ってから提示するまでに設定が変わると、古い届け先の資料を提示する |
  | 1 つのコマンドの中で本文と oid を別々に読む | — | 照会が 2 回になり、2 つの値が別の版を指しうる。この設計では 1 回の応答から両方を取る（「設定の取得元」） |

  - 残した照会は、どれも「前の工程から次の工程までに設定が変わったか」を見分けるための 1 回で、ほかの値では代えられない。1 つのコマンドの中では、すでに取得した本文と oid を使い回し、2 回目を打たない
  - `ndf ci merge` 1 回あたりの権限の照会は増えない。コメントの一覧も、キューへ追加した後の読み直し（上の箇条）を除き、これまでの 1 回を使う。正本と提示の書き手は `same_writer`（アカウント ID の比較）で見るためである。書き手を `hub.trusts` で見ると、権限がキャッシュされていない `MEMBER`・`COLLABORATOR` の書き手 1 人につき最大 1 回の権限の照会が増える。この案は、写しの条件を「token と同じアカウント」に絞ったので採らない
  - `answer` の打ち直しの判定も `same_writer` で見るので、権限の照会は増えない
  - 写しを書くのは、主体が `ndf ci merge` で本番へ反映されるときだけである。すべての PR に写しを書く案は、workflow の経路でも投稿が 1 回増え、読み手がいない
  - **`ndf ci merge` のマージの方式の確かめの読み取り**: これまで ruleset を読まずに直接マージできた本番宛ての PR で増える読み取りを、実装の経路ごとに数えた。既存の `land.ruleset_mismatch` へ渡す `GitHub.rule_facts` をそのまま使うと、規則の一覧の GET（1 回以上。ページ送り）、ruleset の ID ごとの GET（迂回の可否を読む）、ブランチの GET、従来の保護の GET（保護が有効なときだけ）で、少なくとも REST 2 回になる。`strict` で既存の `_production_facts` を使うと、本番の HEAD の GET と比較の GET がさらに 2 回増える

    | 経路 | 読み取り（REST） | マージの方式の確かめに要るか |
    | --- | --- | --- |
    | 規則の一覧（`GET /rules/branches/<本番>`） | 1 回以上 | 要る。merge queue の規則（キューのマージの方式を含む）と、最新のマージを求める規則はここに載る |
    | ruleset の ID ごとの GET | ruleset の数 | 要らない。読むのは迂回の可否で、承認の数の照合（`_approval_mismatch`）にだけ使う |
    | ブランチの GET と従来の保護の GET | 1〜2 回 | REST では要らない。merge queue は ruleset にしか無い。ただし `strict` の最新化は従来のブランチ保護でも求められるので、その値（`requiresStrictStatusChecks`）は設定の照会の GraphQL に載せて読む |
    | 本番の HEAD の GET と比較の GET（`_production_facts`） | 2 回 | 比較の 1 回だけ要る。`GET /compare/<本番のブランチ>...<head>` はブランチ名を受けるので、本番の HEAD を先に読まなくてよい |

    この比較から、共有する関数は `rule_facts` から分け、規則の一覧だけを読んでマージの方式の事実（キューの有無・キューのマージの方式・最新のマージの要否）を返す関数にする。`land.ruleset_mismatch` のマージの方式の判定もこの関数の値を使い、承認の数の照合は今の `rule_facts` のまま残す。`strict` の確かめは比較の GET 1 回で行う。これで、増える読み取りは `direct`・`merge-queue` で 1 回（規則の一覧が 1 ページのとき）、`strict` で 2 回になる

    最新のマージの要否は、規則の一覧だけでは決まらない。従来のブランチ保護も、必須のチェックの `strict` で最新化を求められるためである。これまでの `github_rules.merge_facts` は、ruleset と従来の保護の両方の `up_to_date` を論理和で合成している。規則の一覧の値だけで判定すると、最新化を従来の保護で求め、ほかの規則を ruleset に置く利用先では、HEAD が最新でも `strict` の設定の不一致で止まる。そこで、最新のマージの要否は次のとおり合成する

    | 経路 | 従来の保護の最新化の読み方 | 増える読み取り |
    | --- | --- | --- |
    | `release-steps merge`（CD） | これまでどおり `rule_facts` が読み、`merge_facts` で合成した `up_to_date` を、共有する関数の判定にそのまま渡す | 0 |
    | `ndf ci merge` | 初めの判定で打つ設定の照会（`branch_file_with`）に、本番のブランチの `branchProtectionRule { requiresStrictStatusChecks }` を載せる。規則の一覧の `up_to_date` と論理和で合成する | 0（同じ GraphQL の要求に載る） |

    - 合成は `merge_facts` と同じ規則（どちらかが求めれば求める）にし、2 つの経路で同じ関数を使う（Value 11）
    - 試験では、最新化を従来の保護だけで求め、merge queue 以外の規則を ruleset に置いた設定で、`strict` の PR が `ndf ci merge` と `release-steps merge` の両方で止まらずにマージへ進むことを確かめる。ruleset か従来の保護があり、どちらも最新化を求めない設定では、両方の経路で `refused` に止まることも確かめる。ruleset も従来の保護も無い設定では、両方の経路が、head が本番の HEAD を含むときだけ早送りで入れ、含まなければ `refused` に止まることを確かめる
  - **費用と所要時間の大小は未計測である**: 上の表は、設計の時点で数えた呼び出しの回数である。これまで、会話のセッションは単発のプランを手で組んでマージしていた（CLI の起動と、その手順を組むための LLM の token が要る）。この回避が無くなる分は、増える GraphQL と REST の呼び出しより大きいと見込んでいるが、仮説であり測っていない。実装の後に、同じ設定（`cd: null`・自動の届け先・`ndf_ci_merge`）で、これまでの回避の手順と新しい手順を 1 件ずつ通し、呼び出しの回数・所要時間・LLM の token を比べて確かめる（Value 13）。比べた結果は実装の PR の本文に載せ、それまで費用が減ったとは書かない
- **写しに持つ値**: 写しに設定の版とマージする主体も書く案と、元の提示のコメントから読む案を比べ、後者を選んだ。`ndf ci merge` は、元の回答と提示を特定するために、同じコメントの一覧の中で提示のコメントを既に読んでいる。写しに値を重ねても、読み取りの回数も速さも変わらず、同じ事実を 2 か所に持つだけになる（Value 8 の「正本の外に写した値は、実測した根拠を書いてから足す」）。写しが持つのは、元の回答のコメントの ID と、これまでの証跡の行（承認の対象・本番へ反映されるか）だけである
- **代償**: マージの承認の証跡を書く経路が 1 つ増え、その経路は新しい権限になる。
  - これまで CD の workflow がリリースの承認の証跡（正本）を数えたのは、`release/v<版>` のリリースの PR のマージだけだった。写しを数える `ndf ci merge` は、それ以外の本番へ反映される PR（`release.cd` が `null` の利用先の本番宛てのマージ、ai-plugins の版を上げない `main` 宛ての PR）もマージできる。写しは正本の権限の範囲に収まらない
  - `--by user` は呼び出し側が申告する値である。利用者が実際に回答したことを、`answer` は確かめられない。会話のセッションの AI が、利用者の回答なしに `present` → `answer --by user` → `ndf ci merge` を続けて打てば、本番へ反映されるマージが通る。これを止めるのは、手順書の「利用者が会話で回答した後にだけ打つ」という文だけである
  - 会話の回答を人が確定したと機械で確かめる記録は、会話のセッションには無い。これまでの経路の `ndf plan next --answer … --by human` も、回答した者は呼び出し側の申告で、同じ確かめ方である。したがって、この経路の確かめは、これまでの工程の承認ゲートより弱くはないが、強くもない
  - この危険を受け入れるかは C2（認証・認可を変える操作。会話の AI が本番へのマージを起動できるようになる）に当たるため、「人へ残す判断」の表の「会話の AI が利用者の承認を記録し、本番へ反映されるマージを起動できる経路（`release-steps answer` が写しを書き、`ndf ci merge` が数える）を足すか（決定 2 の「代償」）」の行（C2）へ残した（Value 15 の「承認ゲートの承認を確定するのは人だけ」との関係）。受け入れる根拠は、承認者になりすます AI を脅威に数えない取り決め（[#2773](https://github.com/devbasex/ai-plugins/issues/2773) ）と、承認は会話の回答で足り、端末の操作を利用者に求めない方針（Value 1）である。受け入れない場合の代わりの案は、本番へ反映されるマージの承認を、人が自分のアカウントで打つ操作（GitHub のレビューの承認か、人のマージ）に限ることである。この場合は設定の `approval.via: review` か `merge.actor: human` を使い、この設計の写しは作らない
  - 権限の無い人の書き込みは、証跡を数える条件（token と同じアカウントが書き、編集されていない）で、これまでどおり防ぐ
  - 正本と写しは、回答した提示のコメントと元の回答を指す。だれが・どの提示に・どの経路で回答したかは記録に残る（Value 15 の 3 つ目）
- 2 つの集約へ続けて書くため、2 つ目だけが失敗する場合がある。正本を残し、打ち直しで写しだけを補う。写しが欠けている間は、`ndf ci merge` は承認待ちで止まるだけで、誤って数えない
- 作り方: 自前で作る
- 比べた候補: 外部に比べる候補は無い（「外部の調査」の最後の箇条）
- 根拠: Value 1「ワークフロー上の課題（再起動・告知・確認）で、利用者に操作を求めない」・Value 2・Value 3・Value 8・Value 11・Value 15（MVV バージョン 11）

### 決定 3: 承認の書き込みの規則を 1 か所に置くため、書く条件をマージの承認の書き込み関数が持つ

- **質問**: 「書く・書かない」の規則（反映されないマージの承認は書かず、却下は書く）を、呼び出し元ごとに持つか
- **選んだ案**: 書き込み関数が、`production_merge.reaches_production` の判定で本番へ反映されるかを決め、規則を適用する。`ndf ci answer` の既存の規則（`_write_answer`）をこの関数へ移し、`release-steps answer` と共有する。PR の種類（設計 PR・リリースの PR）では分けない。MVV 判定の回答では呼ばない
- 採らなかった案: `release-steps answer` に同じ規則をコピーして書く（規則が 2 か所になり、片方の変更が漏れる）
- **代償**: `ndf ci answer` の中の規則を動かすため、その経路のテストが変更の影響を受ける。振る舞いは変えない
- 作り方: 自前で作る
- 比べた候補: 外部に比べる候補は無い（「外部の調査」の最後の箇条）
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
    | 承認ゲートの後の `ndf ci merge` のステップが、承認の証跡が無いため `approval_stale` で止まっている（起票者が回避を使う前の状態と見ている） | 止まった工程の結果が返す経路を、この順に打つ。(1) `routes.retry`（`ndf progress retry <工程の実行の ID（ステートマシンの ID）> <止まった工程の名前（工程表の行名）> --reason approval_stale`。止まった工程を最初から流し直す記録を書く）。(2) 結果の `next`（`ndf progress next <工程の ID>`）。`next` だけでは失敗した工程を再開せず、同じ停止の結果に戻る（`progress/run.py` の `stale_routes` と `_failed_report`）。流し直した工程の承認ゲートが、今の HEAD とマージ先の資料で質問を出し直す。その質問へ `ndf plan next --answer approved --by human` を打ち、工程の `ndf ci merge` のステップがマージする |
    | 設計 PR を扱う工程が無い（工程の外で作った設計 PR） | NDF の設計 PR は工程の中で作るので、対象外として止まる。手順書には、工程を流し直して設計承認ゲートから回答することを書く |

  - 2 つ目の行の振る舞い（`approval_stale` から `routes.retry` と `next` で承認ゲートへ戻り、1 回の回答でマージまで進む）を、実装の最初の試験で再現する
  - **既に会話で回答している場合に引き継ぐもの**: 2 つ目の行で流し直した承認ゲートが出す質問は、利用者が会話で答えた質問と同じとは限らない。質問の文と HEAD が同じでも、マージ先を変えた同じ PR や、同じ質問のまま資料の中身だけを作り直した場合は、利用者が見ていない内容になる。そこで、利用者が会話で回答した承認の対象を、次の 6 つの値で工程の状態に記録する。流し直したゲートで同じ 6 つの値がすべてそろうときだけ、会話の回答をそのゲートの回答として記録し、利用者に問い直さない

    | 値 | 控える値（回答したとき） | 照らす値（流し直したゲート） |
    | --- | --- | --- |
    | リポジトリ | 設計 PR のベースリポジトリ | ゲートが対象とする PR のベースリポジトリ |
    | PR 番号 | 設計 PR の番号 | ゲートが対象とする PR の番号 |
    | マージ先 | 設計 PR の `base_ref` | 照らす時点の PR の `base_ref` |
    | HEAD | 設計 PR の HEAD | ゲートの承認資料の `- 見る head:` の行と、照らす時点の PR の HEAD |
    | 質問の文 | 利用者に見せた質問の文 | ゲートが出した質問の文（1 字も違わない） |
    | 提示資料 | 利用者に見せた承認資料の全文の SHA-256 | ゲートが出した承認資料の全文の SHA-256 |

  - **記録する場所**: 会話のセッションの控えだけに置くと、セッションが入れ替わったときに失われ、利用者は同じ設計について回答済みでも問い直される（Value 3「セッションの入れ替えをまたいでも、進行中の作業と人の回答は失われず、止まった所から続く」）。そこで、回答は受け取った時点でディスクの決まった場所に書き、工程を流し直すときに既存の工程の状態（ステートマシンの DB）へ移す。どの時点でセッションが替わっても、回答はどちらかに残る
    - **回答を受け取った時点**: 控えのファイルの場所は、会話のセッションに選ばせず、スクリプトが工程の ID ごとに決める（`.ndf/` の下の追跡しないディレクトリ）。`approval_stale` で止まった工程の結果は、`outputs.carry_path` にこの場所を返す（`result.schema.json` の `outputs` に足す）。控えのファイルは、回答の値（`approved`・`rejected`）と 6 つの値を持つ JSON である。会話のセッションは、利用者の回答を受けたら、他の操作より先にこの場所へ書く。書き込みは、同じディレクトリの一時ファイルに書いてから名前を変える形にし、書きかけのファイルを残さない（手順書に書く）
    - **流し直すとき**: 2 つ目の行の (1) で打つ `ndf progress retry <工程の実行の ID> <止まった工程の名前> --reason approval_stale` に `--carry` を足す。`retry` は、決まった場所の控えのファイルを読み、工程を流し直す記録と同じ DB の書き込み（1 つのトランザクション）で、その内容を工程の状態に残す。CLI の起動は増えない
    - **控えのファイルの片付け**: 控えのファイルの持ち主は、場所を決めたスクリプトとする。`retry` は、DB の書き込みが確定した後に、控えのファイルを消す。DB の書き込みが失敗したときは消さず、同じ `retry --carry` を打ち直せば同じファイルから続く。消すのに失敗しても `retry` は失敗にせず、DB に残した控えの SHA-256 と同じ内容のファイルを、次に工程の結果を返すときに消す。会話のセッションには消させない。消し忘れたセッションがあっても、取り込み済みのファイルが作業環境に残らないためである
    - **セッションが替わったとき**: 新しいセッションは `ndf progress next <工程の ID>` を打つ。工程がまだ流し直されていなければ、同じ `approval_stale` の結果が返る。このとき、決まった場所に控えのファイルがあれば、結果の `routes.retry` は `--carry` を持ち、理由に「会話で受けた回答が控えにある。問い直さずにこの `retry` を打つ」と書く。新しいセッションはそれを打つ。工程が既に流し直されていれば、控えは工程の状態にあるので、`ndf progress next` で下の照合が働く
    - 流し直した承認ゲートは、質問と資料を組んだ後、回答を待つ前に、工程の状態に残った控えの 6 つの値を自分の値と照らす。すべてそろえば、控えの回答の値で `ndf plan next --answer <値> --by human` と同じ書き込み（`progress/gate/answering.py`）を行い、回答を待たずに進む。回答の記録には、会話の回答から引き継いだことを書く
    - **控えを消す時点**: 6 つの値がそろった控えは、回答の記録の書き込みがすべて成功した後に、工程の状態から消す。回答の記録と控えの消去は、工程の状態の同じ DB の書き込み（1 つのトランザクション）で行う。回答の記録の書き込みが失敗したときは控えを消さず、ゲートは失敗で止まる。`ndf progress next` で再開すると、同じ控えでもう一度照らし、回答の記録を書き直す。利用者には問い直さない。回答の記録のうち PR への証跡のコメント（`github_post`）は DB の外にあるので、トランザクションに含めない。再開のときの扱いは、`ndf plan next --answer` を打ち直すときと同じにする
    - 6 つの値の 1 つでも違う控えは、照らした時点で工程の状態から消す。この控えは回答の記録に使わないので、消しても失うものは無い。古い控えが、後で流し直したゲートに当たらないためである
  - 1 つでも違えば、利用者が見ていない内容への回答になるので、質問と資料を利用者に出し直して回答を取る。控えが無い（`--carry` を付けずに流し直した）ときも、出し直す
  - 引き継ぐのは回答の値（承認か却下か）だけで、回答の記録（`ndf plan next --answer … --by human` と同じ書き込み）は流し直したゲートへ新しく書く
  - 試験では、次を確かめる
    - `retry --carry` の後にセッションを入れ替えたつもりで `ndf progress next` を打つと、6 つの値がそろうゲートが回答を待たずに進み、回答の記録が書かれる
    - 控えのファイルを書いた後、`retry` を打つ前にセッションを入れ替えたつもりで `ndf progress next` を打つと、`routes.retry` が `--carry` を持つ。それを打つと、利用者に問わずに同じ回答が記録される
    - `retry --carry` の DB の書き込みが確定すると控えのファイルが消える。DB の書き込みを失敗させると、ファイルが残り、打ち直しで同じ内容が工程の状態に入る
    - 6 つの値がそろった後に回答の記録の書き込みを失敗させると、控えが工程の状態に残る。`ndf progress next` で再開すると、同じ控えから回答が記録され、控えが消える
    - 会話で回答した後にマージ先を変えた場合と、質問の文を変えずに資料の本文だけを作り直した場合は、引き継がずに回答を待ち、控えが工程の状態から消える
  - **受け入れ条件 6 の読み方**: 受け入れ条件 6 は「条件 5 の手順は、設計 PR のマージの承認にも同じ形で使える」である。この設計では、設計 PR に `release-steps present`・`answer` を使わない（下の「採らなかった案」）。そのため、設計 PR の手順は、リリースの PR の手順（`present` → `answer` → マージのコマンド）と同じコマンドの並びにはならない。この設計が満たすのは「利用者の回答 1 回でマージまで進み、単発のプランを手で組まない」ことで、コマンドの並びが同じことではない。条件 6 が求めるのは、利用者が同じ 1 回の回答でマージまで進められることであり、コマンドの字面を揃えることではないと読む。そのため、この読み方で条件 6 を満たしたとする。レッドライン（C1〜C8・P1〜P4）のどれにも当たらないので、設計で決めて設計承認ゲートで見てもらう。この読み方が承認ゲートで退けられた場合は、要求仕様の条件 6 を「リリースの PR と同じコマンドで使える」と確かめ、設計 PR にも `release-steps` の入口を広げる設計に直す
- 採らなかった案: 設計 PR にも `release-steps present`・`answer` を使う（工程の承認資料は `- 見る head:` の行を持ち、`present` が要る HEAD の行と違うので、提示の時点で拒まれる。また工程の承認資料には、所有者だけが読める保存先に判定の自由記述を載せる経路がある。`present` は資料の全文を PR のコメントにするため、公開のリポジトリでその記述を公開しかねない）
- 採らなかった案: 設計 PR 専用の記録コマンドを足す（工程の承認ゲートの回答と書き込みが重なる）
- **代償**: 原因が工程の承認ゲートの経路の外にあれば、この設計の範囲では直らない。その場合は実装の最初の試験で分かるので、設計を直してから進める（「未確認のまま残ること」）
- 作り方: 自前で作る
- 比べた候補: 外部に比べる候補は無い（「外部の調査」の最後の箇条）
- 根拠: Value 7「不具合は、現象が出た場所ではなく根本原因の場所で直され」・Value 13（MVV バージョン 11）

### 決定 5: ai-plugins の形を前提にしない手順書にするため、タグ・GitHub Release とマージする主体を設定の値で場合分けする

- **質問**: タグ・GitHub Release を作る記述と、会話のセッションがマージを打たない決まりを、どの設定の値で分けるか（受け入れ条件 10）
- **選んだ案**: タグ・GitHub Release の記述は `release.tag`・`release.github_release` の値で分ける。マージする主体は「マージする主体」の表（`approval.via`・`merge.actor`・`release.cd`・`release.cd.merge_on` と、PR を workflow が扱うか）で分け、`present` の `outputs.merger` を手順の分岐に使う。対象は、`release` の SKILL.md の「リリースの場合」・「リリースの形」と、`development-workflow` の `approval-request.md`・`production-merge.md` である
- 採らなかった案: `release.cd` の有無だけで分ける（レビューで承認する設定・人がマージする設定と、workflow が扱わない版を上げない PR を取り違える）
- 採らなかった案: ai-plugins の形を既定として書き、ほかの形を注記で足す（利用先が ai-plugins の運用を持ち込まれる。Value 4）
- **代償**: 手順書の分岐が増える。分岐の根拠は設定の値と `present` の結果に限り、リポジトリの名前では分けない
- 作り方: 自前で作る
- 比べた候補: 外部に比べる候補は無い（「外部の調査」の最後の箇条）
- 根拠: Value 4「ai-plugins の流儀を、使う側のプロジェクトに持ち込まない」（MVV バージョン 11）

### 決定 6: 範囲を #4795 の症状に絞るため、#4621 の質問の文の症状と #4472 はこの設計で直さない案を示す

- **質問**: #4621・#4472 を同じ変更で直すか（要求仕様の未決の 2 行目）
- **経緯と前提**: 要求仕様は、未決の 2 行目（#4621 の 2 つ目の症状を同じ変更で直すか）を、利用者が設計承認ゲートで決めるとしている。この設計では、#4621 の 2 つ目の症状を同時に直す案を示す。採否は、要求仕様に従い利用者が設計承認ゲートで決める（下の「人へ残す判断」）
- **提案する案**: #4621 の 2 つ目の症状（`release-steps answer` の記録を `ndf ci merge` が読まない）は、決定 2 で直る。版を上げない `main` 宛ての PR は workflow が扱わないので、「マージする主体」の表で `ndf ci merge` になり、`answer` が写しを作る。1 つ目の症状は、版を上げない `main` 宛ての PR で、`tag` を持つ設定のため「タグと GitHub Release の作成」を問うことである。この誤った質問が承認資料の確認（読み手役）で指摘され、質問を出せずに止まる場合も、1 つ目の症状に含める。これは設定ではなく PR が版を上げるかで決まるので、この設計では直さない。#4472 も別の症状として残す。設計の結果の表に #4621・#4472 を載せず、スプリントの PR で閉じない。利用者が 2 つ目の症状を今回に含めないと決めた場合は、その範囲に合わせて設計を直してから実装へ進む
- 採らなかった案: #4621 の 1 つ目の症状まで同じ変更で直す（質問を作る関数が PR の中身（版を上げるか）を読む必要があり、要求の範囲外になる）
- **代償**: #4621 は、1 つ目の症状が残るため開いたままになる。#4621 の本文には、2 つ目の症状がこの設計で直ることを残す
- 根拠: Value 7（MVV バージョン 11）。要求仕様の「含まない」

## 影響と危険

- **働く範囲**: NDF の製品全体（利用先のリポジトリでも働く）。ai-plugins 自身の版上げの PR では、質問の文は変わらず、`answer` が書く証跡も今と同じ正本だけである（workflow がマージするので写しは書かない）。ただし、提示のコメントの行が増え、回答の後に `.ndf/project.json` を変えると承認を取り直すようになる（下の「壊れうる箇所」）。版を上げない `main` 宛ての PR では、`release-steps answer` が写しを 1 件足す
- **プロジェクトごとに違うもの**: 設定（`branch_strategy.release` の `form`・`tag`・`github_release`・`cd`（新しい `merge_on` を含む）・`deliveries`、`approval.via`・`merge.actor`・`merge.method`・`merge.commit`・`release_strategy`、`ci.required_checks`）で受ける。プロジェクトごとの値を受ける引数は足さない。足す引数（`answer` の `--presentation`・`--after`・`--resume`・`--judged-base`・`--judged-config`、`present` の `--reask`、`dispatch-merge` の `--approval`・`--wait-run`・`--wait-listed`・`--wait-queue`・`--deadline`・`--recheck`・`--redispatch`）は、`present`・`answer`・MVV 判定の経路が返すコマンドに入る値だけである
- **当たるモード**: リリース承認ゲートを持つモード（`standard`・`light` ほか）
- **壊れうる箇所**:
  - `release-steps answer` を呼ぶ既存の経路（オーガナイザー（複数のレーンの計画を受け持ち、人へ問う窓口になるセッション）がまとめて出すリリース・`waiting.md` の手順）で、結果の `outputs` が増え、同じ回答の打ち直しが正本を重ねなくなる。読む側は `state` だけを読むので影響しない。実装で呼び出し元を検索して確かめる
  - 提示のコメントの行が増える。提示を読む `approval_decide.presentations` は行を読み足す。4 行が無い古い形の提示は、「更新の前に提示・回答したリリース」の確かめが通るときだけ、その回答を続けて使う。通らなければ提示し直しを求める
  - CD の workflow の判定（`approval_decide.judge`・`land.approval_state`）が、提示の固定した値と判定の時点の設定を照らすようになる。`release-steps merge` の `Lander` は、起動時の `Strategy` ではなく、判定で読んだマージ先の設定から本番のブランチ・承認の方式・マージの方式を決める。`GitHub.merge` に、キューへの追加だけを送る経路が増える。ai-plugins の版上げの PR も、回答の後に `.ndf/project.json` を変えると承認を取り直す
  - 質問の文を組む呼び出し元が 2 つある（`docrebuild/gate.py` と `reading.check`）。どちらも同じ関数を通し、引数の型を同時に変える
  - 表の列 `approve` の持ち方が変わり、列 `reach` を消して `pickup` を足すため、列を行ごとに必須と見る既存のテストが変わる
  - `answer --by user` に `--presentation` が要るようになる。`present` の `routes` を使わずに `answer` を組む呼び出し元（オーガナイザーのまとめたリリース・`waiting.md` の手順）は、実装で検索して `routes` から組むように直す。更新の前に古い形の提示へ回答済みで、まだ写しや CD のマージが済んでいないリリースは、`present` を打ち直すと、資料の届き方の節が示した操作と届け先が今の設定と同じでマージ先も変わっていなければ（「古い形の承認を引き継ぐ条件」）、写しを補うコマンド（`ndf_ci_merge`）か、CD の判定がそのまま承認と数える（workflow）。違えば、新しい形の資料で問い直しになる
  - 承認資料に「マージ先:」「設定の版:」の行が増える。資料を組む呼び出し元（`release-steps materials`・`ndf document-rebuild gate`）は、PR の `base_ref` と設定の oid を読んで渡す
  - ai-plugins の `.ndf/project.json` の `release.cd` に `merge_on: approval_comment` を書く（利用者の設定の書き換え。実装の PR の中でコミットし、リリース承認で見る）

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 形は `service`。本番ブランチへのマージで CD が環境へ反映する | `tag` を持てば、今の文に、作るタグ（`github_release` が真なら GitHub Release も）を続けた文になる。`tag` が `null` なら、本番のブランチ名と届け先を含む文になる。承認を 1 回記録すれば、workflow が扱う設定は workflow が、それ以外は `ndf ci merge` がマージする | 無し |
| モバイルアプリ | 形は `mobile`。届け先は手動の行（ストアへの提出） | `tag` が `null` なら「{本番のブランチ} へマージし、マージの後に手動で届ける（届け先: {手動の行の `target`}）」を問う。手動の行が無ければ、提出を問わない。届け先が手動だけなので、写しは書かず `not_required` と返る | 無し |
| 業務文書だけ | 形は `document`。置き先のシステムへ提出する | `tag` が `null` なら、本番のブランチ名に、届け先の行（自動なら「届く先:」の括弧、手動なら手動の届け先の文）を続けて問う。承認の記録の動きは `service` と同じ規則で決まる | 無し |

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
| 条件 3 の外の組み合わせ | `package-plugin` で `tag` だけを持つ設定で、タグだけを問う。`service` で `tag` と `github_release` がそろい自動の届け先がある設定では `approve` の文に「タグと GitHub Release を作る」が続き、`tag` だけなら「タグを作る」が続く。`service` で `tag` を持ち届け先が手動の行だけの設定では、`approve` の「環境へ反映」を含まず、「{マージ先} へマージ」にタグの作成が続く。資料の届き方の行も同じ文になる | 両方を問う文のままだと落ちる。`package-plugin` 以外で `approve` の文だけを返し、タグと GitHub Release を問わないと落ちる。届け先が手動だけなのに環境への反映を問うと落ちる |
| 手動の届け先 | `tag` が `null` の `mobile` で、(1) 手動の行が `App Store` の設定では手動の届け先の文に `App Store` が入る。(2) 手動の行が無い設定では、提出も手動の届け先も問わない。(3) 手動の行が `社内の配布サイト` の設定では、ストアへの提出を問わず `社内の配布サイト` を問う。`service` で `tag` があり自動と手動の行が両方あれば、マージと自動の反映、タグの作成、手動の届け先の文の順に並ぶ（「並べる順」）。`tag` があり手動の行だけの `service` でも、タグの作成の後に手動の届け先の文が続く。資料の届き方の行も同じ文になる | 形の行の固定の文（ストアの審査に提出）を問う、手動の行の有無を見ずに提出を問うと落ちる |
| 条件 4 | 形が `None`・表に無い名前・`desktop` で `FormMissing` になる | 既定の文へ落とすと落ちる |
| 条件 5・8 | 主体が `ndf ci merge` の設定で、`release-steps answer --by user` の後、`ndf ci merge` の承認の判定が承認を返す。`outputs.merge_approval` が `written` | 写しを書かないと落ちる |
| 条件 5（MVV 判定） | `--by mvv` の回答は、提示が無くても、資料の SHA-256 も `--presentation` も受けずに正本だけを書き、`not_required` を返す | MVV 判定にも提示の照合をかけて止まる、写しを書くと落ちる |
| 条件 5（マージの方式） | 手順の `ndf ci merge` が `--method` に `merge.commit` を受け、GitHub が複数の方式を許していても宣言の方式でマージする。`merge-queue` でキューの方式が `merge.commit` と違えば投入の前に止まる | 許された方式の先頭を選ぶと落ちる |
| 条件 5（マージの進め方と GitHub の食い違い） | 本番宛ての PR で、`merge-queue` を宣言してキューが無い・`direct` を宣言してキューがある・`strict` で head が本番の HEAD を含まない、の 3 つで、`ndf ci merge` がマージの要求を送らずに `refused` で止まる。`merge-queue` を宣言してキューがあり方式も同じときは、通常のマージの要求（REST の `PUT /pulls/{番号}/merge`）を 1 回も送らず、キューへの追加だけを送る（`release-steps merge` も同じ） | キューを経ずに直接マージする、キューの前に通常のマージを送る、宣言と違う進め方でマージすると落ちる |
| 条件 5（workflow の起動） | `release.cd.merge_on` が `dispatch` なら `present` が `outputs.merger: workflow_dispatch` を返し、承認の `answer` が `--repo` に提示したベースリポジトリを持つ `dispatch-merge` を `next` に返す。`dispatch-merge` は、そのリポジトリの `cd.workflow` を、`ref` に照会の応答の既定のブランチ、`inputs` に `step=merge`・`pr`・`approval` を入れた本文で起動する要求を 1 回送る。同じ `--approval` で打ち直すと、起動済みの実行を返して要求を送らない（先の実行が失敗で終わったときだけ送る）。`approval_comment` なら `workflow` を返して `next` を返さない。主体が `ndf_ci_merge` なら `next` に `--repo <提示したベースリポジトリ>` と `--approved-config` を持つ `ndf ci merge` を返す | 起動のしかたを分けない、`--repo` を落とす、本文に `ref` が無い、同じ承認の打ち直しで起動の要求をもう 1 回送ると落ちる |
| `present` の結果 | 「`present` と `answer` の結果」の `present` の表のうち、`release-steps answer` で承認を記録する設定の 4 つの場合（質問を出した・既存の回答が承認で写しが欠けている・既存の回答が承認で写しがあるか要らない・既存の回答が却下）のそれぞれで、`outputs.writer`・`outputs.merger`・`routes` が表のとおりになる。質問を出した場合も `writer` と `merger` を返す | 質問を出す経路で `writer` を返さないと落ちる |
| 提示を省く条件（書き手） | 主体が `ndf_ci_merge` で、回答済みの提示か回答を token と別のアカウントが書いていると、HEAD・資料・4 行が同じでも `present` が新しく提示する | 書き手を見ずに提示を省くと落ちる |
| 主体の値（CD） | `merge_on: dispatch` の設定で利用者が承認すると、提示の「マージする主体:」が `workflow_dispatch` になり、`approval-check` と `release-steps merge` が承認と数える。`approval_comment` でも同じ。提示が `workflow_dispatch` で判定の時点が `ndf_ci_merge` なら数えない | `dispatch` の承認を数えない、または主体の違いを見ないと落ちる |
| CD の対象とマージの設定 | 承認のコメントで CD が起動した後に PR のマージ先を本番以外へ変えると、`release-steps merge` がマージせずに承認待ちで止まる。`release-steps merge` の本番のブランチ・承認の方式・マージの方式は、判定で読んだマージ先の設定から決まる | 起動時の `Strategy` の非本番の経路で照合を通さずにマージすると落ちる |
| MVV 判定の正本（CD） | `answer --by mvv` が正本にマージ先・設定の版・マージする主体の 3 行を書き、CD の判定が提示の ID なしで数える。書いた後にマージ先の設定を変えると数えない | 提示の ID を求めて MVV 判定を数えない、または 3 行を照らさずに数えると落ちる |
| MVV 判定の値の固定 | `answer --by mvv` が書く 3 行は、判定が読んだ資料の「マージ先:」「設定の版:」（`--judged-base`・`--judged-config`）の値になり、照らす HEAD は資料の HEAD の行（`--presented`）になる。判定の後、回答の前に HEAD を変えずに設定を変えた場合と、マージ先と設定を変えずに HEAD だけを動かした場合に、正本を書かずに `approval_stale` で止まり、工程の結果に `routes.retry` が返る。デプロイの工程で古い MVV 判定しか無いと、`release-merge` が `approval_stale` で止まり、工程の結果に `routes.retry` が返る | `answer` が回答の時点に読んだ値を判定の値として書く、`--presented` を回答の時点の PR から取る、`answer --by mvv` の停止が `refused` になり `routes.retry` が返らない、CD の停止が工程に記録されず `routes.retry` が返らないと落ちる |
| 写しの失敗からの再開 | 写しの投稿が失敗した `answer` が `outputs.merge_approval: failed` と写しを補うコマンドの `next` を返し、それを打つと写しが書かれて `written` が返る | 写しを補うコマンドを返さないと落ちる |
| 条件 7（却下の後のマージ） | 届け先が手動の行だけの設定で利用者が却下すると、`answer` の結果が承認でなく、手順書の分岐が手順 3（`ndf ci merge`・`workflow_dispatch`）へ進まない。`answer` の結果の `state` が却下を示す | 却下でも承認と同じ結果を返すと落ちる（手順書の分岐はレビューで確かめる） |
| 条件 5（必須のチェック） | 手順の `ndf ci merge` に `ci.required_checks` の名前を `--required` で渡すと、承認した HEAD のチェックが通るまでマージしない。空の宣言では `--required` を渡さず、待たずにマージする | 宣言があるのに待たずにマージすると落ちる |
| マージする主体 | `approval.via: review`・`merge.actor: human` では `present` が回答の経路を返さない。`cd` があり workflow が扱う PR では写しを書かず `not_required`。`cd` があり workflow が扱わない版を上げない PR では写しを書く | `cd` の有無だけで分けると落ちる |
| 条件 6 | 設計 PR で、工程の承認ゲートの回答（`ndf plan next --answer approved --by human`）が書く証跡を、`ndf ci merge` が従来どおり数える（`cd: null`・自動の届け先の設定で） | 工程の経路の証跡が数えられなくなると落ちる |
| 条件 6（待つステップが無い。読み方は決定 4 の「受け入れ条件 6 の読み方」） | 設計 PR の工程が `ndf ci merge` のステップの `approval_stale` で止まった状態から、結果の `routes.retry` を打ち、続けて結果の `next` を打つと承認ゲートが質問を出し直し、1 回の `ndf plan next --answer approved --by human` でマージまで進む | 単発のプランを組まないと進めないと落ちる。試験の手順から `routes.retry` を落とすと、同じ停止の結果に戻って落ちる |
| 条件 7、I1 | 承認の記録が無い・承認の後に HEAD が動いた・回答が「承認しない」のとき、`ndf ci merge` が承認と数えない | 古い HEAD の承認を数えると落ちる |
| I1（提示し直し） | 同じ HEAD で資料を提示し直し、新しい提示への回答がまだ無いとき、前の回答の写しを `ndf ci merge` が数えない。承認の後に正本だけへ却下が書かれたときも数えない | 前の提示の写しで承認と数えると落ちる |
| I1（従来の経路の承認の後の却下） | 工程の承認ゲートが書いた承認の証跡の後に、`release-steps answer` で却下すると、却下の写しが書かれ、`ndf ci merge` が承認と数えない | 却下の写しを候補から除いて古い承認を数えると落ちる |
| I1（却下の写しを後から補う） | 利用者が `release-steps answer` で却下し、写しの投稿が失敗した後、工程の承認ゲートで改めて承認する。その後に `answer --resume` で却下の写しを補っても、`ndf ci merge` は工程の承認ゲートの承認を数える | 写しの投稿の順で比べて新しい承認を取り消すと落ちる |
| I1（マージ先を変えた後の却下） | 同じ HEAD の PR で、マージ先 A への提示に却下の正本だけがあり、マージ先を B へ変えて提示し直して承認すると、`ndf ci merge` は B への承認を数える | 以前のマージ先への却下で新しいマージ先への承認を取り消すと落ちる |
| I1（設定の変更） | 承認の写しを書いた後に、マージ先の設定が変わった（元の提示の設定の版が違う）場合と、主体が workflow に変わった場合に、`ndf ci merge` が初めの判定でも、マージの直前の確かめ（`_Rejudge`）で oid が変わった場合でも写しを数えない | 同じ HEAD・マージ先・本番判定のまま古い承認を数えると落ちる |
| I1（書き手） | 元の回答か提示のコメントを、token と別のアカウント（write 権限を持つ人）が書いた写しを `ndf ci merge` が数えない | `hub.trusts` で数えると落ちる |
| I2 | HEAD が同じまま、提示の後にマージ先が変わった場合と、マージ先の設定の届け先が変わった（設定の版が違う）場合に、`answer` がどちらの証跡も書かずに `TrailError` で止まる | 回答の時点の値で証跡を書くと落ちる |
| I2（CD の判定） | 利用者が承認した後に、HEAD を変えずにマージ先の `.ndf/project.json` だけを変えると、`release-steps approval-check` が承認と数えず、`release-steps merge` がマージせずに承認待ちで止まる。マージ先を変えた場合も同じ | HEAD・資料の SHA-256・投稿の順だけで数えると落ちる |
| I2（設定の取得元） | 手元・マージ先・PR の HEAD の `.ndf/project.json` を互いに違う届け先にした状態で `release-steps materials` と `present` を打つ。資料の届き方と質問の {操作} は PR の HEAD の設定から組まれ、「設定の版:」の行は同じ 1 回の照会の応答のマージ先の oid になる。手元の設定はどちらにも使われない | 手元の設定で資料を組む、質問や届き方をマージ先の設定から組む、oid を別の照会か HEAD の設定から取ると落ちる |
| I2（資料と提示） | 資料を作った後、提示の前に設定の版かマージ先が変わると、`present` が提示せずに `TrailError` で止まる | 古い資料の SHA-256 と新しい設定の版を同じ提示に記録すると落ちる |
| I2（提示ごとの ID） | 同じ HEAD で提示して回答があった後に設定を変えると、古い設定の版を持つ資料の `present` は `TrailError` で止まる。同じ HEAD で資料を作り直して `present` を打つと、新しい提示のコメント（新しい ID）が書かれる。古い提示の ID を持つ `--presentation` の回答は、`answer` が書かずに止まる | 古い資料のまま提示できる、提示を省く、または古い提示への回答で新しい設定を承認すると落ちる |
| I2（打ち直しの照合） | 正本を書いて写しが失敗した後に、HEAD を変えずにマージ先の設定かマージ先を変えると、`answer --resume` がどちらの証跡も書かずに `TrailError` で止まる。変えなければ、写しの対象と本番へ反映されるかを元の提示の値から取って写しを書く | 打ち直しの時点の値で写しを作ると落ちる |
| I2（古い形の提示） | 「回答した提示:」の行が無い古い形の回答が、その前で最も新しい提示（今の HEAD への最新の提示）に結び付く。NDF 11.0.52 が出した資料そのものの届き方の節が示した操作と届け先（「古い形の承認を引き継ぐ条件」の 4 つ）が今の設定と同じで、マージ先が変わっていなければ、`present` が新しい形の資料の照合をせずに写しを補うコマンド（`ndf_ci_merge`）を返し、CD の判定が承認と数える（workflow）。`tag`・`github_release`・届け先の行のどれかが違うか、マージ先が変わっていれば、どちらも承認と数えず、`present` が新しい形の資料で提示し直す。PR の HEAD がマージ先とリリースの設定で違えば、古い資料がマージ先の設定と一致しても引き継がない | 古い形の承認を常に断る、新しい形の届き方の行と 1 字ずつ比べて標準の古い資料を断る、届き方を照らさずに引き継ぐ、マージ先の設定だけと照らして引き継ぐ、提示より前の回答を結び付けると落ちる |
| I1（古い形の却下） | 古い形の提示へのマージ先 A 宛ての却下の後に、マージ先を B へ変えて提示し直して承認すると、`ndf ci merge` と CD の判定は B への承認を数える。タイムラインを読めないときは、却下より前の同じ HEAD への承認を取り消す | A 宛ての却下で B への承認を取り消す、またはマージ先を特定できないのに承認と数えると落ちる |
| I3（書く前に止まる） | 利用者のアカウント ID を読めないとき、正本も写しも書かず `TrailError` で止まる | 正本だけ書いて「届いた」と返すと落ちる |
| I3（提示の書き手） | 主体が `ndf ci merge` で、提示のコメントを token と別のアカウントが書いていると、`answer` が正本も写しも書かずに `TrailError` で止まり、同じアカウントでの提示し直しを理由に書く | 写しを書いて `written` を返すと落ちる |
| I3（写しだけ失敗） | 正本の投稿の後で写しの投稿が失敗したとき、正本が残り `TrailError` で止まる。`present` が写しを補うコマンドを `next` に返し、それを打つと、正本は増えず写しが 1 件だけ書かれ `written` が返る。もう 1 回打つと `already` が返る | 打ち直しで正本が重なる、または写しが補われないと落ちる |
| I3（打ち直しの間の却下） | 写しの失敗の後、打ち直しの前に利用者が却下を記録すると、元の承認を指す `answer --resume` が書かずに `TrailError` で止まり、`ndf ci merge` が承認と数えない | 打ち直しが新しい承認として正本を書くと落ちる |
| I3（打ち直しの書き手） | 質問の後に、別のアカウントか MVV 判定が同じ値の回答を記録した場合、質問の時点の `--after` を持つ回答のコマンドは、打ち直しとも新しい回答とも扱わず、どちらの証跡も書かずに「問うた後に別の回答が記録された」で `TrailError` で止まる。その後に `present --reask` を打ち、返った `routes`（その回答を `--after` に持つ）の回答のコマンドを打つと、新しい回答として正本を書き、その正本から写しを作る | 別の書き手の回答を打ち直しとみなしてその回答から写しを作る、古い `--after` のコマンドで正本を書くと落ちる |
| I3（同じ `--after` の回答の重なり） | 同じ `--after` を持つ承認の再送と却下を、「`--after` の照合」の試験の 3 つの順（却下が先・承認が先で読み直しが却下より後・承認が先で読み直しも却下より先）で投稿すると、どの順でも最後は却下が有効な最新の回答になり、`ndf ci merge`・CD の判定・`present` が承認と数えない。初めの 2 つの順では、承認の再送の `answer` が投稿の後の確かめで `TrailError` を返し、写しを書かない。3 つ目の順では、`answer` が写しを書いて `OK` を返すが、却下の後はその写しを数えない | 投稿の順で最新の回答を決めて承認を数える、承認の再送が写しを書いて `ndf ci merge` が数えると落ちる |
| I3（新しい回答） | 同じ HEAD・同じ提示へ、回答のたびに `present --reask` の `routes` を使って承認 → 却下 → 承認と回答すると、正本が 3 件、写しが元の回答ごとに別の識別子で書かれ、最新の承認だけが数えられる | 識別子が重なって写しを書かない、または古い承認を数えると落ちる |
| I4 | `reaches_production` が真の設定（自動で反映される本番宛て）と偽の設定（`manual` の届け先だけ・本番でないマージ先）を対にして、承認は前者だけ写しを書き、後者は `not_required`。設定を読めない（`unknown`）・本番の設定が無い（`unset`）ときは写しを書く。却下はどちらでも書く。書き込み関数の判定は PR の種類で分けない（`ndf ci answer` で設計 PR の回答を書く場合も同じ判定） | 反映されない承認も書く、設定不明で書かない、却下を書かないと落ちる |
| 決定 4（設計 PR の入口） | 工程の承認ゲートの承認資料（`- 見る head:` の行を持ち、「マージ先:」「設定の版:」の行を持たない）を `release-steps present` に渡すと、提示のコメントを書かずに `TrailError` で止まり、回答の経路を返さない。したがって設計 PR には `release-steps answer` の正本も写しも作られない | 設計 PR の資料を提示できる、または写しを書くと落ちる |
| 版上げ PR の資料（`assemble`） | `release-steps assemble` が作った版上げ PR の本文が「マージ先:」「設定の版:」の行を持つ。それを `ndf document-rebuild gate` に通し、出た資料（`outputs.material.path`）を `present --material` に渡すと提示し、回答の経路を返す。提示のコメントの資料の SHA-256 は、`gate` が出した資料の SHA-256 と一致する。手元の設定がマージ先より古くても、行はマージ先の応答の値になる | `materials` の出力だけを受け付けて版上げ PR の提示を拒む、`assemble` が手元の設定で行を組む、提示の SHA-256 が PR の本文から計算されて `gate` の資料と食い違うと落ちる |
| PR 自身が配布の設定を変える | PR の HEAD の `.ndf/project.json` がマージ先とタグの設定・届け先で違うとき、質問の {操作} と届き方の行が HEAD の設定から組まれ、資料に変更前と変更後の操作の行が載る。マージを許す規則（主体・`merge.method`・必須のチェック）はマージ先の設定のまま。HEAD がマージ先の先端を含まなければ資料を組まずに止まる | マージ先の設定だけで質問を組む、HEAD の設定でマージを許す規則を決めると落ちる |
| 結果の契約 | 新しく提示した `present`、既存の回答がある `present`（写しを補う・承認・却下の 3 つ）、`answer` の 5 つの場合の実際の出力が、`result.schema.json` を満たし、`result.answer_errors` が空になる | `OK` に `routes` を持たせる、`routes` のキーに回答の語彙に無い名前を使う、`argv[0]` が `ndf` でないコマンドを返す、`outputs` にスキーマに無いキーを足すと落ちる |
| リポジトリの固定 | 作業場所の `origin` をフォークにして `present --repo <上流>` を打つと、回答・写しを補う・マージのコマンドがすべて `--repo <上流>` を持ち、それを打つと上流の PR に正本と写しが書かれる。`release.cd` があり `merge_on` を書かない設定でも、`present` と承認の `answer` が `outputs.repo` に上流のリポジトリを返す | どれかのコマンドが `--repo` を落とす、`merge_on` を省いた経路で `outputs.repo` を返さないと落ちる |
| 写しを補うコマンドを返す条件 | 手動の届け先だけのリポジトリで承認を記録した後に `present` を打ち直すと、写しを補うコマンドを返さずにマージのコマンドを返す | 写しの要否を見ずに写しを補うコマンドを返すと落ちる |
| 回答済みからの再開 | 承認を記録した後に `present` を同じ資料で打つと、利用者に問わずに `outputs.state: approved` とマージのコマンドを返す。却下を記録した後なら `rejected` でマージのコマンドを返さない | 回答済みでマージへ進む経路を返さない、却下でマージのコマンドを返すと落ちる |
| 承認を却下へ変えた後の古いコマンド | 手動の届け先だけの設定で承認を記録し、その後に却下を記録してから、承認の時点の `ndf ci merge`（`--presentation`・`--approval` を持つ）を打つと、マージせずに `approval_stale` で止まる。PR がキューにあれば外す。却下が無ければマージへ進む | 承認が要らない判定で `--approval` を照らさずにマージすると落ちる |
| 承認が要らない判定への変化 | 提示の後にマージ先の設定の届け先を自動から手動だけへ変えると、同じ HEAD・マージ先のまま返された `ndf ci merge` が、初めの判定でも `_Rejudge` の時点でも `approval_stale` で止まる。PR がキューにあれば、止まる前に外す | 承認が要らない判定の早い戻りで `--approved-config` を照らさずにマージする、`approval_stale` を返して PR をキューに残すと落ちる |
| キューへ追加した後の設定の変更 | `--approved-config` を受けた `ndf ci merge` がキューへ追加した後、PR がキューにある間にマージ先の設定を変えると、待ちの読み取りで PR がキューから外れ、`approval_stale` が返る。変えなければ、マージされた時点で `OK` が返る。キューへ追加してから通算の期限に当たると、`next` を返さずに `stopped`（`ci_pending`）で止まり、PR がキューから外れて `outputs.dequeue` が返る。期限の後に打ち直す場合は 2 つに分けて確かめる。外す要求を失敗させて期限切れの項目がキューに残っていれば、打ち直しても待ちへ戻らず、直ちに `stopped` で止まる。項目を外せていれば、打ち直しで PR をキューへ追加し直し、新しい追加時刻から待つ | キューへ追加した時点で `ci_pending` を返して終わる、設定の変更を見つけても PR をキューに残す、期限に当たったときに打ち直しのコマンドを返す、期限切れの項目が残るのに打ち直しで期限を数え直す、外せた後の打ち直しで追加し直さずに止まると落ちる |
| キューに入った後の却下 | 偽のキューで、`ndf ci merge` が PR をキューへ追加済みで、キューの完了を待っている状態を作る（戻り値を待たない）。その時点で却下の `answer` を打つと、`answer` が PR をキューから外し、待っている `ndf ci merge` は次の読み取りで PR がキューに無く未マージなのを見て、マージの失敗として止まる。PR を REST で読む通常の経路でも外れる。却下の写しの投稿が失敗しても外れる。外す要求が失敗すると `next` に却下への `answer --resume` を返し、その後に `present` を打ち直しても同じ `answer --resume` が `next` に返る | 却下を記録してもキューに残す、REST の `queued` の既定の偽でキューに無いと判定する、写しの失敗で外す処理を飛ばす、却下済みでキューにある PR の `present` が `next` を返さないと落ちる |
| 戻す PR のマージ | 本番のブランチにだけキューがある設定で `release-steps merge` を通すと、本番の PR はキューへの追加だけで入り、ベースへ戻す PR は通常のマージで入る。ベースブランチにもキューがある設定では、戻す PR もキューへの追加だけで入る。ベースブランチのキューの方式が `squash` なら、戻す PR はその方式で渡されてキューへ入る | 戻す PR に本番の `merge.method` を使い回してキューの経路を選んで止まる、ベースブランチのキューを見ずに通常のマージを送る、キューの方式を見ずに `merge` を渡して拒まれると落ちる |
| 古い形の MVV 判定 | 3 行を持たない MVV 判定の正本だけがある版上げ PR で、`approval-check` が承認と数えず、`routes.retry` と `next` でリリース承認ゲートを流し直すと、3 行を持つ正本が書かれてマージへ進む | 古い MVV 判定を照らさずに数える、取り直しの経路が無いと落ちる |
| 古い形の承認の書き手 | 古い形の承認を token と別のアカウントが記録した PR で `present` を打つと、写しを補うコマンドを返さずに今のアカウントで新しく提示する | 書き手を見ずに写しを補うコマンドを返すと落ちる |
| マージの方式の確かめの読み取り | `direct`・`merge-queue` の確かめで送る REST は規則の一覧だけで、ruleset の ID ごとの GET・ブランチの GET・従来の保護の GET を送らない。`strict` では比較の GET を 1 回だけ足す | 確かめに `rule_facts` 全体を使う、本番の HEAD を別に読むと落ちる |
| `strict` の最新化の合成 | 最新化を従来のブランチ保護だけで求め、ほかの規則を ruleset に置いた設定で、`strict` の PR が `ndf ci merge` と `release-steps merge` の両方でマージへ進む。規則があり、どちらも求めない設定では両方で `refused` に止まる。規則が 1 つも無い設定では、両方とも head が本番の HEAD を含むときだけ早送りで入れる | 規則の一覧だけで最新化の要否を決めて止まる、2 つの経路で判定が分かれる、規則が無い `strict` を一律に `refused` にすると落ちる |
| 条件 9、I5 | リリースの承認の証跡だけの PR は `ndf ci merge` が数えず、マージの承認の証跡だけの PR は CD の承認の判定が数えない | 片方を他方の判定が数えると落ちる |
| 条件 10 | 実装 PR の差分で、タグ・GitHub Release とマージする主体に触れる手順書の行が設定の値で場合分けされているか、レビューする人が読んで確かめる（`.md` の文言を固定するテストは書かない） | — |

条件 5〜9 は、承認を書く側（`test_trail.py`）と、`ndf ci merge` の側で数える条件（`test_ci_cli_target.py`）の両方で確かめる。詳細設計は別ファイルに書く: `issues/issue-4795-design-detail.md`（新設する関数が 2 つ以上、既存の関数のシグネチャを変えるため。別ファイルは詳細設計の工程が書く）。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4795 | 実装する | — | `plugins/ndf/contracts/domains/release-forms.json`、`plugins/ndf/contracts/domains/release-forms-legacy.json`、`plugins/ndf/contracts/schemas/result.schema.json`、`plugins/ndf/contracts/limits/release.dispatch-retry.json`、`plugins/ndf/contracts/schemas/ndf-settings/project.schema.json`、`.ndf/project.json`、`plugins/ndf/src/ndf/domains/release/forms_decide.py`、`plugins/ndf/src/ndf/domains/release/land.py`、`plugins/ndf/src/ndf/domains/release/assemble.py`、`plugins/ndf/src/ndf/adapters/github.py`、`plugins/ndf/src/ndf/domains/release/materials_decide.py`、`plugins/ndf/src/ndf/domains/release/route_decide.py`、`plugins/ndf/src/ndf/domains/release/approval_decide.py`、`plugins/ndf/src/ndf/domains/records/reading.py`、`plugins/ndf/src/ndf/domains/docrebuild/gate.py`、`plugins/ndf/src/ndf/domains/docrebuild/cli.py`、`plugins/ndf/src/ndf/core/merge_approval.py`、`plugins/ndf/src/ndf/ci_cli.py`、`plugins/ndf/src/ndf/domains/release/trail.py`、`plugins/ndf/src/ndf/domains/release/cli.py`、`plugins/ndf/skills/release/SKILL.md`、`plugins/ndf/skills/release/references/release-steps.md`、`plugins/ndf/skills/release/references/release-workflow.md`、`plugins/ndf/skills/release/assets/workflows/ndf-release.yml`、`.github/workflows/ndf-release-reusable.yml`、`plugins/ndf/skills/development-workflow/references/production-merge.md`、`plugins/ndf/skills/development-workflow/references/approval-request.md`、`plugins/ndf/tests/domains/release/test_release_forms.py`、`plugins/ndf/tests/domains/release/test_release_materials.py`、`plugins/ndf/tests/domains/records/test_reading_docs.py`、`plugins/ndf/tests/domains/release/test_trail.py`、`plugins/ndf/tests/adapters/test_ci_cli_target.py` |

## 人へ残す判断

| 判断 | 当たるレッドライン | なぜ当たるか |
| --- | --- | --- |
| #4621 の 2 つ目の症状（版を上げない `main` 宛ての PR で、`release-steps answer` の記録がマージの判定に届かない）を同じ変更で直すか（決定 6。この設計では決定 2 で直す案を示す。1 つ目の症状と #4472 は直さない） | 無し（レッドラインには当たらない） | 要求仕様の「未決」の 2 行目が、利用者が設計承認ゲートで決めるとした項目である。設計書は決定 6 で案を示したが、決めるのは承認する人である |
| 会話の AI が利用者の承認を記録し、本番へ反映されるマージを起動できる経路（`release-steps answer` が写しを書き、`ndf ci merge` が数える）を足すか（決定 2 の「代償」） | C2（認証・認可を変える操作。誰が本番へのマージを起動できるかが変わる） | この経路では、会話の AI が利用者の承認を記録し、本番へのマージを起動できるようになる。コマンドは、利用者が会話で実際に回答したかを検証できない。利用者の回答の後にだけ打つという手順書の決まりだけで制御する。この条件で経路を足すかを判断してもらう。これまで証跡を数えたのは CD の workflow がリリースの PR をマージするときだけで、写しはそれ以外の本番へ反映される PR のマージも通せる。受け入れない場合は `approval.via: review` か `merge.actor: human` を使い、写しを作らない |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 設計 PR のマージ（`ndf-gate:1`）が止まった原因 | 起票者の記録だけで、再現していない。工程の承認ゲートで回答したのか、会話だけで回答したのかも分からない。実装の最初に、同じ設定（`cd: null`・`deliveries` に自動の行）で `ndf plan next --answer approved --by human` → `ndf ci merge` を通す試験を書いて確かめる（決定 4） |
| 起票者の事象 2（`ndf ci merge` が承認待ちで止まった） | 要求仕様のとおり、この設計を書いた時点では再現していない。試験で、`release-steps answer` の後に承認が数えられないことを実装の前に再現する |

## 外部の調査

この設計は、workflow の起動（`dispatch-merge`）・起動した実行の特定・同じ承認での重複の抑止・実行とキューの完了の待ち（`--wait-run`・`--wait-listed`・`--wait-queue`、キューへ追加した後の `ndf ci merge` の待ち）を新しく足す。これらを既存の CLI と実行基盤で満たせる範囲と、NDF に書く必要がある範囲を、2026-11-29 に調べた。手元で確かめたのは gh 2.105.0（2026-11-17）の各コマンドのヘルプと、`cli/cli` のリポジトリの情報（MIT ライセンス、スター 47,314、最終の push は 2026-11-27）である。

| 機能 | 候補 | できること（確かめた事実） | 採るか |
| --- | --- | --- | --- |
| workflow の起動 | `gh workflow run <workflow> --repo <R> --ref <ref> -f …` | `workflow_dispatch` を起動し、取れれば実行の URL を返す（「The created workflow run URL will be returned if available」）。起動の前に同じ承認の実行があるかは見ない | 送る要求は同じ REST（`POST …/dispatches`）を使う。`gh` を子のプロセスとして起動しない。結果 JSON のコマンドの先頭は `ndf` に限られ（`result.schema.json`）、起動の前の承認の有効性と重複の判定は `gh` に無いためである |
| 実行の一覧と絞り込み | `gh run list --workflow --event --created --status --json` | 事象・作成時刻・状態で絞れる。`display_title` での一致は jq で書く | 同じ REST（`GET …/runs`）を NDF の GitHub のアダプター（`adapters/github.py`。token は `gh auth token` から得る）で読む。絞り込みの条件は `gh run list` と同じにする |
| 実行の完了の待ち | `gh run watch <run-id> --exit-status -i <秒>` | 固定の間隔（既定 3 秒）で読み続ける。通算の期限も、間隔を伸ばす指定も無い | 採らない。同じ承認の通算の期限（「同じ承認での起動し直しの上限」）と、間隔を伸ばす方針 `test-triage.check-wait` を当てられない。待ちは `ndf ci watch` が既に使うループ（`adapters/ci.py`）を使い回し、新しいループを書かない |
| 読まずに待つ | `gh event listen --resource <PR> --event …` | PR の事象（マージ・クローズ・HEAD の変化・HEAD のコミットのチェックの完了）を受け取る。ヘルプは github.com での使い方を示す | 今回は採らない。キューから外れたことは事象の一覧に無く、`workflow_dispatch` の実行は PR の HEAD のチェックではないので、`--wait-run` と `--wait-queue` の両方を置き換えられない。GitHub Enterprise Server で使えるかは確かめていない。マージの待ちだけを置き換える案は、使える範囲を確かめてから別の課題で扱う |
| 同じ承認の実行の重なりの抑止 | GitHub Actions の `concurrency` | 同じ `group` の実行を直列にし、待機中の 1 件を後の実行で置き換える | 採る（「`dispatch-merge` の打ち直し」）。起動の要求そのものの重複は防げないので、一覧と起動の要求の記録での確かめと、`release-steps merge` の最初の確かめでの省略（後処理の完了の記録を見る）を NDF に書く |
| 起動した実行の ID | REST の `return_run_details` | 起動の応答で実行の ID と URL を返す（github.com） | 採る。返さない環境（GitHub Enterprise Server 3.19 など）に備えて `--wait-listed` を NDF に書く |
| 待ちと再試行の汎用のライブラリ | `tenacity`（NDF が既に依存に持つ 9.2.1。`adapters/notify.py` が使う） | 待ちの間隔・上限・再試行を宣言で書ける | 今回は採らない。待ちは既存の `ndf ci watch` のループを使い回すと決めたので、同じ役割の 2 つ目の実装を足さない（Value 11）。そのループを `tenacity` へ移すかは、この設計の範囲の外である |

- NDF に書く必要がある範囲は、承認の有効性の判定（どの回答が今有効か・設定の版が同じか）、同じ承認での起動し直しの回数と通算の期限、起動した実行と承認の結び付け（`run-name` と `display_title`）、起動の要求と後処理の完了を PR に残す記録だけである。どれも NDF の承認の証跡の規則で決まり、外部の CLI やサービスに同じ判定は無い
- 質問の文と承認の証跡（決定 1〜5 の範囲）は、既存の表の列と関数の入力を設定の値で決め、既存のマーカーと書き込み関数を使い回す。判断はこのプロジェクトの中の取り決め（承認の証跡の規則・設定の値）だけで決まるので、外部の標準・製品・ライブラリに比べる候補は無い
