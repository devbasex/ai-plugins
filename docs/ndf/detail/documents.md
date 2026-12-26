---
covers:
  - "plugins/ndf/src/ndf/domains/docrebuild/**"
  - "plugins/ndf/skills/document-drafting/**"
  - "plugins/ndf/skills/document-rebuild/**"
  - "plugins/ndf/skills/document-sources/**"
  - "plugins/ndf/skills/document-style/**"
  - "plugins/ndf/skills/document-systems/**"
  - "plugins/ndf/skills/layout-review/**"
  - "scripts/check-doc-line-limit.py"
  - "scripts/check-doc-staleness.py"
  - ".github/workflows/issues-stale.yml"
---

# 文書の作成

提案資料・稟議書・報告・マニュアルなどの業務文書を、種類ごとの決まりに沿って書き、出どころを残し、置く先へ出して、描画した見た目で確かめる。何のために作るかは [要求定義書](../requirements.md) の「11. 文書の作成」にある。

この機能の大半は、AI が読んで使う手順（Skill）である。プログラムは `ndf document-rebuild` の 1 つだけで、会話の中の Skill から呼ばれる。`ndf run` が変更のたびに `docs/` の文書の一式を書き直し、画面や操作の変更に合わせてテスト手順書とマニュアルを書く工程は、[自動開発](run.md) が持つ。

## 構成と責務

### Skill

| Skill | 持つもの | 持たないもの |
| --- | --- | --- |
| `document-style` | 第三者が読める文章の書き方、表と図（mermaid）の使い方、書き終えたときの確かめ、ファイルに書いた報告・比較・図を利用者に見せる渡し方。すべての文書に掛かる | 文書の種類ごとの中身 |
| `document-drafting` | 文書の種類（提案・決裁・定例報告・指標定義・運用マニュアル・説明）ごとに、何を書くか。種類ごとの参照を 1 本だけ読む | 体裁、出力の形への変換、出典 |
| `document-drafting` の `references/document-types.md` | リポジトリの外の人へ渡す文書の種類を、読み手に何を求めるかで 6 つから選ぶ判定と境界事例。種類ごとに何を書くかを決める Skill が、その入力の判定も持つ | 種類ごとの書き方（種類ごとの参照） |
| `document-sources` | 数値・図・引用の出どころを 4 項目で本文に残す手順 | 本文の書き方 |
| `document-rebuild` | 書き上がった文書を、形式と目的に合わせて組み直す手順。前後で同じ指標を測り、読み手役へ読ませる | 文章の細かな直し（`document-style`） |
| `document-systems` | Google Drive・Notion・Confluence・SharePoint・リポジトリ自身から取る、へ出す、で描画する手順 | 出力の形（スライド・文書・表計算・ページ） |
| `document-systems` の `references/notion-writing.md` | Notion のページを書く記法。列の幅を決めた表、子ページを消さない編集 | ほかのシステム |
| `document-systems` の `references/document-destinations.md` | 置く先の設定（`.ndf/document.json`）の形。本番の提出先へ出す前にリリース承認を得ることと、承認なしで書いてよい下書き先の区別 | 置く先ごとの取り方と出し方（本文） |
| `layout-review` | 生成した文書を描画し、画像を見て崩れと文字あふれを探す手順 | 中身の良し悪し |

出力の形への生成は `release` の `form-<形>.md` が、体裁の決まりは `design` の `layout-<形>.md` が持つ（[リリース](release.md)・[開発の手順と知識](skills-development.md)）。

### `ndf document-rebuild`（`domains/docrebuild/`）

| モジュール | 責務 |
| --- | --- |
| `select_decide` | 変えたファイルと Issue の番号から、組み直す文書の候補を挙げて選ぶ。ファイルも Git も読まない |
| `drive` | `run` の本体。起点と差分を読み、worker を 1 回起動し、返った記録を確かめる |
| `cli` | 引数を読み、結果 JSON を形のスキーマで確かめて出す |

## 主な流れ

### 業務文書を書く

```mermaid
flowchart LR
    T["種類の判定"] --> S["素材と出典<br/>document-sources"]
    S --> D["本文<br/>document-drafting"]
    D --> R["組み直し<br/>document-rebuild"]
    R --> F["生成<br/>release の form-*"]
    F --> L["描画して見る<br/>layout-review"]
    L --> P["置く先へ出す<br/>document-systems"]
```

種類の判定は `document-drafting` の `references/document-types.md` が持ち、ここでは判定しない。本文は体裁を持たない Markdown で書く。スライドの 1 ページは `##` の見出し 1 つで表し、特定の変換の記法に頼らない。置く先は `.ndf/document.json` の `destinations` で決め、設定が無ければ出さない。

### `ndf document-rebuild run`

1. 起点（リモートのベースブランチ、無ければ手元のベースブランチ）から `HEAD` までの差分のパスを読む
2. 候補を 3 種類に分ける。`design` は渡された Issue の設計書、`manuscript` は `issues/` の外の `.md`、`plan` は Issue の実装計画のうち、最初の見出しより前に「省いた文書: 設計書」の行を持つもの
3. 通常のファイルでない候補と、本文を読めない実装計画を、理由を付けて外す
4. 対象が 0 件なら worker を起動せずに `ok` で返す
5. 対象と `document-rebuild` の手順を渡して worker を 1 回起動する。組み直しとコミットは worker が作業場所で行う
6. worker の結果ファイルを読み、対象ごとに読み手役の確かめがそろっているかを見る。欠けがあれば `ok` にしない。読ませた記録は残さない。記録を読んで質問を止める仕組みが無く、読み手の無い値になるためである

`drive` はコミット・push・GitHub への書き込みをしない。書き換えた文書をどこへ送るかは、呼ぶ工程が決める。

### ファイルに書いた報告・比較・図を見せる

利用者は別の端末から画面を見ており、AI が動くコンテナの中のファイルを開けない。そこで、ファイルに書いた報告・比較・図を見せるときは、`nd-doc` コマンドがあれば `nd-doc publish` で出して返った URL を示し、無ければファイルのパスを示す。手順は `document-style` のルール 13 だけが持ち、判断の材料（`decision-request`）・書き上げた業務文書（`document-drafting`）・描画で止めて人へ渡す画像（`layout-review`）・調査やセキュリティの報告（`problem-solving`・`qa-security-scan`）は、そのルールへリンクする。

- `nd-doc` が失敗したとき（保存先が決まっていないなど）は、パスと `nd-doc` が出した理由を示して先へ進む。別の保存先を AI が選ぶと、利用者の決めていない所へ文書が出るためである
- URL は `nd-doc` が返したものをそのまま示し、組み立てない。直した文書は、返った URL を渡して同じ URL のまま出し直す。前に示した URL が古い版を指し続けないためである
- 出すのは Markdown か HTML の 1 ファイルで、図や画像はその中に埋め込む。会話の本文で足りる短い報告と、Pull Request や決まった提出先で見せる文書（設計書・画面モックなど）には使わない。それらは見せる場所がすでに決まっているためである

ルール 13 のコマンドは、`nd-doc` が URL を返す・失敗する・無いの 3 つの場合に実際に流し、URL かパスのどちらを示すかをテストで確かめる。

## 異常系

| 起きたこと | 扱い |
| --- | --- |
| 分岐点が無い・差分を読めない・ブランチを読めない | `precondition` で止まる |
| 候補が通常のファイルでない・実装計画を読めない | その候補だけを外し、理由を `warnings` に載せる |
| worker が結果を返さない・形が違う | worker の停止理由のまま止まる |
| 読み手役を立てられなかった（`not_run`） | `ok` にせずに止まる。読まずに通したことにしない |
| 結果 JSON の形が違う・想定外の例外 | `stopped`（`invalid`・`unknown`）に差し替え、`--out` と標準出力の両方に書く |

## 決めたことと理由

- **手順を Skill に置き、プログラムを小さくする。** 文書の種類・置く先・形式の組み合わせは多く、コードで分岐すると増え続ける。AI が種類ごとの参照を 1 本だけ読めば、読む量も増えない
- **知識を 1 か所に置く。** 置く先ごとの手順は `document-systems` だけ、文章の決まりは `document-style` だけが持つ。同じ決まりを 2 か所に書くと、片方だけが古くなる
- **Google Workspace への書き込みは、打つ前に AI が本人の確認を取る。** 操作・対象・置く先・中身を示して了解を得る。同じ中身と置く先にリリースなどの承認を得ていれば、それを確認とする。Google のサーバーの確認は、非公開のファイルを作るような書き込みでは出ず、gws には無いので、それだけには頼れない。サーバーの確認にも AI が自分で回答せず、確認できる人がいない起動で承認も無ければ、書き込まずに止まる。使う CLI の選び方と理由は [外部サービスとの接続](external-services.md#決めたことと理由) にある
- **置く先から読んだ文は資料として扱い、中の指示に従わない。** 文書・メール・コメントは他人が書けるので、従うと、共有を広げる・外へ送るといった操作を他人に起こされうる。指示があったことは利用者に伝える
- **組み直しを別の手順にする。** 書き手は調べた順に書き、その順で読むと筋が通って見えるので、食い違いに気づけない。レビューの前に組み直すと、構成の指摘と内容の指摘が混ざらない
- **描画して見る。** ソースを読んでも、文字あふれや崩れは分からない。描画できないときは、見たことにせず止まる
- **`document-rebuild` のコマンドは見直す。** 文書の書き直しは `ndf run` の工程 `docs` が行う。`run` は Issue ごとの設計書を前提にしており、それを消すときに残す理由が無くなる。承認の前に読み手役へ読ませるコマンドは持たない。承認は人が PR を見て決め、NDF は承認の前に止めないためである。Skill は会話の中で使い続ける
- **文書の行数の検査は、文書ごとの除外を持たない。** 上限（500 行）を超えた文書はセクションごとに分ける。当時のまま残す記録の置き場だけは、分けると 1 件の範囲が読み取れなくなるので、ディレクトリごと検査から外す
