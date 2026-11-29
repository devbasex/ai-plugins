# リリース承認ゲート: 設定が決めた操作だけを問い、承認を 1 回記録すればマージまで進める（#4795）

タグも CD も持たない利用先で、リリース承認ゲートの質問は設定を読まずにタグと GitHub Release の作成を問い、承認した内容と起きる操作が食い違った。承認の記録（`ndf release-steps answer`）は `ndf ci merge` が読まない証跡へ入り、マージも進まなかった（[要求仕様](./issue-4795-requirements.md)）。この設計では、質問の文を設定の `tag`・`github_release`・届け先から組み、`release-steps answer` が同じ回答をマージの承認の証跡にも書く。採らなかった案と理由は「決定の記録」に、外部の調査を省いた理由は末尾の「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様（[issue-4795-requirements.md](./issue-4795-requirements.md)、正は #4795 の本文）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

これまで、質問を組む処理と承認の証跡を書く処理は、どちらも設定の一部だけを読み、もう一方の読み手を知らなかった。

```mermaid
graph TD
    S[設定 branch_strategy.release] -.->|form だけ読む| Q[質問を組む<br/>gate_questions]
    A[release-steps answer] -->|ndf:release-approval| T1[リリースの承認の証跡]
    T1 --> W[workflow の<br/>release-steps merge]
    T2[ndf:merge-approval<br/>の証跡] --> M[ndf ci merge]
    A -.->|書かない| T2
```

- **質問の文**: `gate_questions(gate, number, title, form)`（[reading.py](../plugins/ndf/src/ndf/domains/records/reading.py) ）が受けるのは、設定のリリースの形（`form`）の文字列だけだった。質問には、表（[release-forms.json](../plugins/ndf/contracts/domains/release-forms.json) ）の列 `approve` の固定の文を入れた。`package-plugin` の行は「タグと GitHub Release を作って公開」の固定の文だった。質問を組む関数は `tag`・`github_release`・`deliveries` を読まなかった
  - 2026-11-29 に NDF 11.0.52 で `gate_questions('release', 7, '題', 'package-plugin')` を実行して確かめた。設定に関わらず「…を承認し、タグと GitHub Release を作って公開してよいですか」が返る
  - 同じ日に、`form` が `None`・表に無い名前・`desktop`（扱わない形）のとき `FormMissing` で止まることも確かめた
- **承認の証跡は 2 系統あった**: `release-steps answer`（[trail.py](../plugins/ndf/src/ndf/domains/release/trail.py) の `answer`）は `ndf:release-approval` の証跡だけを書いた。読むのは CD の workflow と `release-steps merge` である。`ndf ci merge`（[ci_cli.py](../plugins/ndf/src/ndf/ci_cli.py) ）が読むのは、`ndf:merge-approval` の証跡（[merge_approval.py](../plugins/ndf/src/ndf/core/merge_approval.py) ）だけだった
  - 分けた理由: CD の workflow は `ndf:merge-approval` をリリースの承認に数えない（[ndf-production-merge-approval.md](../docs/specifications/ndf-production-merge-approval.md) ）
- **マージの承認の証跡を書く経路**: 工程の承認ゲートへの `ndf answer --by human`、MVV 判定の記録、単発のプランの `ndf ci answer` の 3 つだった。会話のセッションが `release-steps present` → `answer` で取る承認は、どの経路にも入らなかった
- **共通の原因**: 2 つの症状は、質問が設定を読まないことと、承認の記録がマージの判定に届かないことである。どちらも、リリースの形が 1 つしかない（ai-plugins の形）前提から起きた。設定が決める事実を、質問と承認の記録を作る処理が受け取っていない
  - 承認の記録の側の原因: 承認が要る場面（マージ先が本番へ自動で届く）の判定は `ndf ci merge` にある。承認を書く側は同じ判定を使っていない

## 文脈と制約

- 承認ゲートの数と置く場所（設計とリリースの 2 回）は変えない（[要求仕様](./issue-4795-requirements.md)の「含まない」）
- 承認の証跡を数えるのは、マージを打つ token と同じアカウントが書き、編集されていないコメントだけである（要求仕様の前提 2）。この設計で変えない
- 質問の文は、同じ入力から同じ文を作る純粋な関数であり続ける必要がある（`gate_questions` の既存の約束）。承認の記録と読み手役の確かめ（`ndf document-rebuild gate`）が、質問の文を 1 字も変えずに受け渡すためである
- リポジトリごとの運用（ブランチ、タグを作るか）は設定の値で決め、NDF の既定へ入れない（`AGENTS.md` の「リポジトリの決まりは NDF の制約にしない」）
- 普及のフェーズに入るまで後方互換は求めない。表の列の改名は自由で、守るのは代表のリポジトリの種類をどれも扱えることだけである（Value 4・P2）

## 解き方の全体像

```mermaid
graph TD
    S[設定 branch_strategy] --> F[承認で起きる操作を<br/>設定から決める]
    F --> Q[質問の文]
    A[release-steps answer<br/>--by user] --> T1[ndf:release-approval]
    A --> T2[ndf:merge-approval]
    T2 --> M[ndf ci merge]
```

この設計では次のようにする。

- 質問と選択肢の説明が問う操作を、設定の `tag`・`github_release`・本番の自動の届け先から決める。タグも GitHub Release も作らない設定では、マージ先のブランチと届け先を問う文になる
- `release-steps answer` は、利用者の回答をリリースの承認の証跡に書いた後、本番へ反映されるマージのときだけ、同じ回答をマージの承認の証跡にも書く。承認を 1 回記録すれば、`ndf ci merge` がそのまま数える
- 設計 PR のマージの承認（`ndf-gate:1`）も、同じ書き込み関数を通る。手順書に、承認から `ndf ci merge` までを 1 つの手順として書く
- 手順書のタグ・GitHub Release・マージする主体の記述は、設定の値で場合分けする

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| NDF のリリース（`ndf-release`） | 承認の証跡・承認の対象・本番へ反映される承認。この設計は 1 つのコンテキストの中で閉じる |

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| リリースの承認の証跡 | `domains/release/trail.py` | 回答のコメント（`ndf:release-approval`） | — | 承認したコミット・資料の SHA-256 |
| マージの承認の証跡 | `core/merge_approval.py` | 回答のコメント（`ndf:merge-approval`） | — | 承認の対象（リポジトリ・PR・マージ先・HEAD）・本番へ反映されるか |

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | マージの承認の証跡 | 承認の対象（PR・マージ先・HEAD）が今と違う承認は数えない | `ndf ci merge` が承認待ち（終了コード 10）か `approval_stale` で止まる |
| I2 | リリースの承認の証跡・マージの承認の証跡 | `release-steps answer` が 2 つ書くときは、同じ回答・同じ HEAD にする。2 つ目を書けないときは `TrailError` で終わり、打ち直しで補える（同じ記録の識別子の証跡は重ねて書かない） | 回答を「届いた」と返さず、理由を出して止まる |
| I3 | マージの承認の証跡 | 本番へ反映されないマージの承認は書かない（却下は書く） | 承認の証跡を書かずに `not_required` と返す |
| I4 | 両方 | CD の workflow は `ndf:merge-approval` をリリースの承認に数えず、`ndf ci merge` は `ndf:release-approval` を承認に数えない | 数えた側の検査が通らない |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E2 | 承認の質問を記録した | `gate_questions`（質問の文を設定から決める） | 利用者（承認の質問） |
| E4 | 承認を記録した | `release-steps answer` | `ndf ci merge`（マージの承認の証跡）・CD の workflow と `release-steps merge`（リリースの承認の証跡） |
| E5 | マージの判定が承認を数えた | `ndf ci merge` | PR のマージ |

**1 つの処理で書き換える集約は 1 つ、が原則である。** `release-steps answer` は E4 を受けて 2 つの集約へ続けて書くため、この原則から外れる。外れてよいと判断した理由は決定 2 にある。1 つ目を書いた後で 2 つ目が失敗しても、打ち直しで残りを補い、書き込みの重なりは記録の識別子が防ぐ。

## 構成要素

| 要素 | 責務 |
| --- | --- |
| リリースの形の表（`release-forms.json`） | 設定に依らない形の承認の操作（`approve`）と、`package-plugin` の操作を設定から組むための 2 つの文型（成果物を作る文型・マージで届く文型）を持つ |
| 承認の操作の決定（`forms_decide.py`） | 形の行と設定のリリースのセクションから、承認で起きる操作の文を返す純粋な関数 |
| 質問の組み立て（`reading.py`） | 設定から承認の事実（形・タグ・GitHub Release・本番のブランチ・本番の自動の届け先）を読み、質問の文と選択肢の説明を作る |
| 読み手役の確かめを起動するコード（`docrebuild/gate.py`・`docrebuild/cli.py`） | 設定から読んだ承認の事実を質問の組み立てへ渡す |
| マージの承認の書き込み（`merge_approval.py`） | 利用者の回答をマージの承認の証跡に書く関数を 1 つ持つ。`release-steps answer` と `ndf ci answer` が同じ関数を使い、書くかの規則（I3）を 1 か所に置く |
| 承認の回答（`trail.py`・`release/cli.py`） | リリースの承認の証跡に続けて、マージの承認の証跡を書き、結果に書いたかを出す |
| 手順書 | 承認の記録からマージまでの 1 つの手順と、設定の値による場合分けを書く |

## 入出力のコントラクト

### 質問の文と選択肢の説明

`gate_questions('release', …)` が問う操作は、次の表で決まる。表の上の行ほど優先する。

| 条件 | 問う操作 | 例（`package-plugin`） |
| --- | --- | --- |
| 形の行が設定に依らない `approve` を持つ（`service`・`mobile`・`procedure`・`document`） | その `approve` | 今と同じ |
| `tag` が値を持ち `github_release` が真 | 「タグと GitHub Release を作って公開」 | 今と同じ（ai-plugins） |
| `tag` だけが値を持つ | 「タグを作って公開」 | — |
| `github_release` だけが真 | 「GitHub Release を作って公開」 | — |
| どちらも無い | 「{本番のブランチ} へマージ（届く先: {本番の自動の届け先の `target` を `・` で並べたもの}）」。届け先が無ければ括弧を付けない | `main へマージ（届く先: main ブランチ（install.sh が取得）・GitHub Pages のインストーラ）` |

文型の全体は今のまま「リリースの Pull Request #{n}（{題}）を承認し、{操作}してよいですか」である。選択肢「承認する」の説明は「リリースの Pull Request を承認し、{操作}します」になる。形が設定に無い・表に無い・扱わない形のときは、今と同じく `FormMissing` で質問を作らずに止まる。

### `release-steps answer` の結果

`outputs` に `merge_approval` を足す。値は次の 3 つのどれかである。

| 値 | いつ |
| --- | --- |
| `written` | マージの承認の証跡を書いた |
| `already` | 同じ記録の識別子の証跡が既にあり、書かなかった |
| `not_required` | 本番へ反映されないマージの承認、または回答が MVV 判定（`--by mvv`）で、書く対象でない |

結果のスキーマ（`contracts/schemas/result.schema.json` の `outputs`）にこの項目を足す。

### 承認からマージまでの手順

会話のセッションがリリースの PR を承認してマージするときは、次の 3 つを順に打つ。単発のプランを手で組む操作は含まない。

1. `ndf release-steps present --pr <番号> --material <承認資料>`
2. 利用者が回答したら、`present` の `routes` の `answer` に `--by user` を足して打つ
3. `release.cd` が `null`（workflow が無い）なら、`ndf ci merge --pr <番号> --approved-head <提示した HEAD> --approved-base <マージ先>` を打つ。`release.cd` が設定されていれば、workflow の `release-steps merge` がマージするので打たない

## 処理の流れ

```mermaid
sequenceDiagram
    participant U as 会話のセッション
    participant P as PR のコメント
    participant C as ndf ci merge
    U->>P: release-steps answer --by user
    P-->>U: 1 つ目: ndf:release-approval
    U->>P: 本番へ反映されるなら 2 つ目: ndf:merge-approval
    U->>C: ndf ci merge --pr --approved-head --approved-base
    C->>P: マージの承認の証跡を読む
    C-->>U: 承認ありならマージ、無ければ 10 で止まる
```

- 回答を書く前に、2 つ目を書く必要があるかを PR のマージ先の設定（`hub.branch_file`）から判定し、必要なら token の利用者のアカウント ID を読めることを確かめる。読めなければ、1 つ目を書かずに止まる
- 回答が承認でマージが本番へ反映されない（`manual` の届け先だけ・本番でないマージ先）なら、2 つ目は書かない。却下は反映されるかによらず書く（先の承認を取り消す）
- MVV 判定の回答（`--by mvv`）では、2 つ目を書かない。マージの承認の証跡は MVV 判定の記録のコメントが書く（今のまま）
- HEAD が提示から動いたとき・資料の SHA-256 が最新の提示と違うときは、どちらの証跡も書かずに止まる（今のまま）

## 決定の記録

### 決定 1: 承認する人が実際に起きる操作を読めるよう、質問の文を設定の値から決める

- **質問**: タグも GitHub Release も作らない利用先で、質問の文が「タグと GitHub Release を作る」と問う食い違いを、どこで直すか
- **選んだ案**: 質問を組む関数が設定の `tag`・`github_release`・本番の自動の届け先を読み、上の表で問う操作を決める。表の `package-plugin` の行は固定の文をやめ、成果物を作る文型とマージで届く文型を持つ
- 採らなかった案: 質問の文を読み手役の AI が直す（質問は記録と 1 字も変えずに受け渡す決まりで、読み手役の回答しだいで通るかが揺れる。#4621 の追記が同じ症状を示す）
- 採らなかった案: 組み合わせごとの行を表に足す（届け先と本番のブランチ名は設定ごとに違う値で、行では持てない）
- 採らなかった案: 操作を伏せた一般的な文にする（「本番へ届けてよいですか」では、承認する人が何が起きるかを読めない）
- **代償**: 質問の文が設定の値に依るため、設定を変えると、変える前に記録した質問とは文が一致しなくなる。質問は承認の直前に毎回作り直すので、承認の対象とずれることはない
- 作り方: 自前で作る
- 比べた候補: 外部の調査を省いた（「外部の調査」の `省く:` の行）ため、並べる候補は無い
- 根拠: Value 1「承認の場には、決めたこと・まだ確かめていないこと・MVV に照らした判定が中身の分かる語でそろって届き」・Value 4（MVV バージョン 11）

### 決定 2: 承認を 1 回記録すればマージまで進めるよう、`release-steps answer` がマージの承認の証跡も書く

- **質問**: `release-steps answer` の記録が `ndf ci merge` の判定に数えられない食い違いを、どちらの側で直すか（要求仕様の未決の 1 行目）
- **選んだ案**: `release-steps answer` が、リリースの承認の証跡を書いた後、本番へ反映されるマージのときだけ、同じ回答をマージの承認の証跡（回答した者の種別は `user`）にも書く。書く処理は `ndf ci answer` と共有する 1 つの関数にする。結果に書いたかを出す
- 採らなかった案: `ndf ci merge` がリリースの承認の証跡も読む（リリースの証跡は PR と HEAD にだけ結び付き、マージ先と「本番へ反映されるか」を持たない。マージ先が変わった後の承認を数えてしまう）
- 採らなかった案: 手順書だけで 1 つの手順にする（会話のセッションの承認を渡す口がマージの側に無く、単発のプランを手で組む回避が残る。条件 5 を満たせない）
- 採らなかった案: 承認を書く新しいコマンドを足す（利用者の承認を書く口が `answer` と重なって 2 つになる）
- **代償**: マージの承認の証跡を書く経路が 1 つ増える。これまでの 3 経路は、利用者の回答の記録（`ndf plan next --by human` が書く）を持つが、この経路は持たない。ただし、リリースの承認の証跡は同じ打ち方（`--by user` と提示した資料の SHA-256）で既に成立している。証跡を数える条件（token と同じアカウントが書き、編集されていない）も変えない。そのため、承認できる人を増やさない。ai-plugins のように workflow がマージする設定でも、リリースの PR に証跡のコメントが 1 件増える。2 つの集約へ続けて書くため、2 つ目だけが失敗する場合がある。書く前に必要条件（利用者のアカウント ID を読めるか）を確かめて、起きにくくする
- 作り方: 自前で作る
- 比べた候補: 外部の調査を省いた（「外部の調査」の `省く:` の行）ため、並べる候補は無い
- 根拠: Value 1「ワークフロー上の課題（再起動・告知・確認）で、利用者に操作を求めない」・Value 3・Value 11（MVV バージョン 11）

### 決定 3: 承認の書き込みの規則を 1 か所に置くため、書く条件をマージの承認の書き込み関数が持つ

- **質問**: 「書く・書かない」の規則（反映されないマージの承認は書かず、却下は書く）を、呼び出し元ごとに持つか
- **選んだ案**: 書き込み関数が、PR のマージ先の設定を読んで本番へ反映されるかを判定し、規則を適用する。`ndf ci answer` の既存の規則（`_write_answer`）をこの関数へ移し、`release-steps answer` と共有する。MVV 判定の回答では呼ばない
- 採らなかった案: `release-steps answer` に同じ規則をコピーして書く（規則が 2 か所になり、片方の変更が漏れる）
- **代償**: `ndf ci answer` の中の規則を動かすため、その経路のテストが変更の影響を受ける。振る舞いは変えない
- 作り方: 自前で作る
- 比べた候補: 外部の調査を省いた（「外部の調査」の `省く:` の行）ため、並べる候補は無い
- 根拠: Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」・Value 9（MVV バージョン 11）

### 決定 4: 設計 PR のマージ（`ndf-gate:1`）を同じ手順で通すため、手順書に承認から `ndf ci merge` までを 1 つの手順として書く

- **質問**: 設計 PR のマージが同じ設定で同じ回避を要した件（要求仕様の未決の 3 行目）を、どう扱うか
- **選んだ案**: 原因は起票者の記録だけで再現していない。工程の承認ゲートの回答（`ndf answer --by human`）は、今もマージの承認の証跡を書く（`progress/gate/answering.py` の `github_post`）。そのため、設計 PR にも `release-steps present`・`answer` を使えるようにする。手順書には「承認から `ndf ci merge` までの 1 つの手順」を、リリースの PR と設計 PR の両方の書き方で置く。工程の承認ゲートの経路は変えない
- 採らなかった案: 設計 PR 専用の記録コマンドを足す（`answer` と書き込みが重なる）
- **代償**: 原因が別にあれば、この手順では直らない。実装の最初に確かめる（「未確認のまま残ること」）
- 作り方: 自前で作る
- 比べた候補: 外部の調査を省いた（「外部の調査」の `省く:` の行）ため、並べる候補は無い
- 根拠: Value 7「不具合は、現象が出た場所ではなく根本原因の場所で直され」・Value 13（MVV バージョン 11）

### 決定 5: ai-plugins の形を前提にしない手順書にするため、タグ・GitHub Release とマージする主体を設定の値で場合分けする

- **質問**: タグ・GitHub Release を作る記述と、会話のセッションがマージを打たない決まりを、どの設定の値で分けるか（受け入れ条件 10）
- **選んだ案**: タグ・GitHub Release の記述は `release.tag`・`release.github_release` の値で分け、マージする主体は `release.cd` で分ける。`cd` が設定されていれば workflow（`release-steps merge`）がマージし、`null` なら会話のセッションが `ndf ci merge` でマージする。対象は、`release` の SKILL.md の「リリースの場合」・「リリースの形」と、`development-workflow` の `approval-request.md`・`production-merge.md` である
- 採らなかった案: ai-plugins の形を既定として書き、ほかの形を注記で足す（利用先が ai-plugins の運用を持ち込まれる。Value 4）
- **代償**: 手順書の分岐が増える。分岐の根拠は設定の値 3 つに限り、リポジトリの名前では分けない
- 作り方: 自前で作る
- 比べた候補: 外部の調査を省いた（「外部の調査」の `省く:` の行）ため、並べる候補は無い
- 根拠: Value 4「ai-plugins の流儀を、使う側のプロジェクトに持ち込まない」（MVV バージョン 11）

### 決定 6: 範囲を #4795 の症状に絞るため、#4621 の質問の文の症状と #4472 はこの設計で直さない

- **質問**: #4621・#4472 を同じ変更で直すか（要求仕様の未決の 2 行目）
- **選んだ案**: #4621 の 2 つ目の症状（`release-steps answer` の記録を `ndf ci merge` が読まない）は、決定 2 で直る。1 つ目の症状は、バージョンを上げない `main` 宛ての PR で、`tag` を持つ設定のため「タグと GitHub Release」を問うことである。これは設定ではなく PR がバージョンを上げるかで決まるので、この設計では直さない。#4472 も別の症状として残す。設計の結果の表に #4621・#4472 を載せず、スプリントの PR で閉じない
- 採らなかった案: #4621 の 1 つ目の症状まで同じ変更で直す（質問を作る関数が PR の中身（バージョンを上げるか）を読む必要があり、要求の範囲外になる）
- **代償**: #4621 は、1 つ目の症状が残るため開いたままになる。#4621 の本文には、2 つ目の症状がこの設計で直ることを残す
- 根拠: Value 7（MVV バージョン 11）。要求仕様の「含まない」

## 影響と危険

- **働く範囲**: NDF の製品全体（利用先のリポジトリでも働く）。ai-plugins 自身では質問の文は変わらず、`release-steps answer` がマージの承認の証跡を 1 件足す
- **プロジェクトごとに違うもの**: 設定（`branch_strategy.release` の `form`・`tag`・`github_release`・`cd`・`deliveries`）で受ける。引数を足さない
- **当たるモード**: リリース承認ゲートを持つモード（`standard`・`light` ほか）
- **壊れうる箇所**:
  - `release-steps answer` を呼ぶ既存の経路（オーガナイザーのまとめたリリース・`waiting.md` の手順）で、結果の `outputs` が増える。読む側は `state` だけを読むので影響しない。実装で呼び出し元を検索して確かめる
  - 質問の文を組む呼び出し元が 2 つある（`docrebuild/gate.py` と `reading.check`）。どちらも同じ関数を通し、引数の型を同時に変える
  - 表の列 `approve` の持ち方が変わるため、`approve` を行ごとに必須と見る既存のテストが変わる

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 形は `service`。本番ブランチへのマージで CD が環境へ反映する | 質問の文は今と同じ。承認を 1 回記録すれば、CD のある設定は workflow が、無い設定は `ndf ci merge` がマージする | 無し |
| モバイルアプリ | 形は `mobile`。届け先は手動の行（ストアへの提出） | 質問の文は今と同じ。届け先が手動だけなので、マージの承認の証跡は書かず `not_required` と返る | 無し |
| 業務文書だけ | 形は `document`。置き先のシステムへ提出する | 質問の文は今と同じ。承認の記録の動きは `service` と同じ規則で決まる | 無し |

### このリポジトリだけの事情

| 値 | 置く所 | 持つ Issue |
| --- | --- | --- |
| タグの書式・`github_release` が真・`cd.workflow`（ai-plugins のリリースの形） | `.ndf/project.json` の `branch_strategy.release` | 無し（この設計は値を足さない。NDF の既定へ入れない） |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 条件 1・2 | `tag` が無く `github_release` が偽の設定で、質問の文と「承認する」の説明が「タグ」「GitHub Release」を含まず、マージ先のブランチ名と本番の自動の届け先の `target` をすべて含む | 固定の文を返す、または届け先を落とすと落ちる |
| 条件 3 | `tag` と `github_release` がそろう設定で、質問と説明が今と同じ文になる | 常にマージで届く文を返すと落ちる |
| 条件 3 の外の組み合わせ | `tag` だけ・`github_release` だけの設定で、持つものだけを問う | 両方を問う文のままだと落ちる |
| 条件 4 | 形が `None`・表に無い名前・`desktop` で `FormMissing` になる | 既定の文へ落とすと落ちる |
| 条件 5・8、I2 | `release-steps answer --by user` の後、`ndf ci merge` の承認の判定（マージの承認の証跡）が承認を返す。結果の `outputs.merge_approval` が `written` | マージの承認の証跡を書かないと落ちる |
| 条件 6 | 設計 PR の番号でも同じ関数で承認が数えられる。工程の承認ゲートの回答（`ndf answer --by human`）が書く証跡も、従来どおり数えられる | 設計 PR で書かない・工程の経路の証跡が数えられなくなると落ちる |
| 条件 7、I1 | 承認の記録が無い・承認の後に HEAD が動いた・回答が「承認しない」のとき、`ndf ci merge` が承認と数えない | 古い HEAD の承認を数えると落ちる |
| I3 | 本番へ反映されないマージの承認は証跡を書かず `not_required`、却下は書き、先の承認を取り消す | 反映されない承認も書く、または却下を書かないと落ちる |
| 条件 9、I4 | リリースの承認の証跡だけの PR は `ndf ci merge` が数えず、マージの承認の証跡だけの PR は CD の承認の判定が数えない | 片方を他方の判定が数えると落ちる |
| I2（2 つ目を書けない） | 利用者のアカウント ID を読めないとき、どちらの証跡も書かず `TrailError` で止まる。打ち直すと、先に書いた分は重ならない | 1 つ目だけ書いて終わる、または重ねて書くと落ちる |
| 条件 10 | 実装 PR の差分で、タグ・GitHub Release に触れる手順書の行が設定の値で場合分けされているか、レビューする人が読んで確かめる（`.md` の文言を固定するテストは書かない） | — |

詳細設計は別ファイルに書く: [issue-4795-design-detail.md](./issue-4795-design-detail.md)（新設する関数が 2 つ以上、既存の関数のシグネチャを変えるため。別ファイルは詳細設計の工程が書く）。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4795 | 実装する | — | `plugins/ndf/contracts/domains/release-forms.json`、`plugins/ndf/contracts/schemas/result.schema.json`、`plugins/ndf/src/ndf/domains/release/forms_decide.py`、`plugins/ndf/src/ndf/domains/records/reading.py`、`plugins/ndf/src/ndf/domains/docrebuild/gate.py`、`plugins/ndf/src/ndf/domains/docrebuild/cli.py`、`plugins/ndf/src/ndf/core/merge_approval.py`、`plugins/ndf/src/ndf/ci_cli.py`、`plugins/ndf/src/ndf/domains/release/trail.py`、`plugins/ndf/src/ndf/domains/release/cli.py`、`plugins/ndf/skills/release/SKILL.md`、`plugins/ndf/skills/release/references/release-steps.md`、`plugins/ndf/skills/development-workflow/references/production-merge.md`、`plugins/ndf/skills/development-workflow/references/approval-request.md`、`plugins/ndf/tests/domains/release/test_release_forms.py`、`plugins/ndf/tests/domains/records/test_reading_docs.py`、`plugins/ndf/tests/domains/release/test_trail.py`、`plugins/ndf/tests/adapters/test_ci_cli_target.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 設計 PR のマージ（`ndf-gate:1`）が止まった原因 | 起票者の記録だけで、再現していない。実装の最初に、同じ設定（`cd: null`・`deliveries` に自動の行）で `ndf answer --by human` → `ndf ci merge` を通す試験を書くとき分かる。原因が工程の承認ゲートの経路にあれば、決定 3 の書き込み関数を通す形で同じ実装の中で直す |
| 設計 PR に `release-steps present`・`answer` を使えるか | `present` が資料の HEAD の行と PR の HEAD を突き合わせる条件が設計 PR の資料で成り立つかを、実装の試験で確かめる。成り立たなければ、手順書は設計 PR の承認を工程の承認ゲートの経路で書く |
| 起票者の事象 2（`ndf ci merge` が承認待ちで止まった） | 要求仕様のとおり、この設計を書いた時点では再現していない。試験で、`release-steps answer` の後に承認が数えられないことを実装の前に再現する |

## 外部の調査

省く: 既存の形の延長である。質問の文は既存の表の列と既存の関数の入力を設定の値で決めるだけで、承認の証跡は既存のマーカーと書き込み関数を同じ呼び出し元で使い回す。判断はこのプロジェクトの中の取り決め（承認の証跡の規則・設定の値）だけで決まり、外部の標準・製品・ライブラリを比べる対象が無い。
