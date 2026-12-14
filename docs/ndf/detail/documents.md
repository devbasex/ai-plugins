---
covers:
  - "plugins/ndf/src/ndf/domains/docrebuild/**"
  - "plugins/ndf/skills/document-drafting/**"
  - "plugins/ndf/skills/document-rebuild/**"
  - "plugins/ndf/skills/document-sources/**"
  - "plugins/ndf/skills/document-style/**"
  - "plugins/ndf/skills/document-systems/**"
  - "plugins/ndf/skills/layout-review/**"
  - "plugins/ndf/skills/notion-writing/**"
  - "plugins/ndf/tests/domains/docrebuild/**"
  - "scripts/check-doc-line-limit.py"
  - "scripts/tests/test_doc_line_limit.py"
---

# 文書の作成

提案資料・稟議書・報告・マニュアルなどの業務文書を、種類ごとの決まりに沿って書き、出どころを残し、置く先へ出して、描画した見た目で確かめる。何のために作るかは [要求定義書](../requirements.md) の「11. 文書の作成」にある。

この機能の大半は、AI が読んで使う手順（Skill）である。プログラムは `ndf document-rebuild` の 1 つだけで、会話の中の Skill から呼ばれる。`ndf run` が変更のたびに `docs/` の文書の一式を書き直す工程は、[自動開発](run.md) が持つ。

## 構成と責務

### Skill

| Skill | 持つもの | 持たないもの |
| --- | --- | --- |
| `document-style` | 第三者が読める文章の書き方、表と図（mermaid）の使い方、書き終えたときの確かめ。すべての文書に掛かる | 文書の種類ごとの中身 |
| `document-drafting` | 文書の種類（提案・決裁・定例報告・指標定義・運用マニュアル・説明）ごとに、何を書くか。種類ごとの参照を 1 本だけ読む | 体裁、出力の形への変換、出典 |
| `document-sources` | 数値・図・引用の出どころを 4 項目で本文に残す手順 | 本文の書き方 |
| `document-rebuild` | 書き上がった文書を、形式と目的に合わせて組み直す手順。前後で同じ指標を測る。承認の前に読み手役へ読ませる手順 | 文章の細かな直し（`document-style`） |
| `document-systems` | Google Drive・Notion・Confluence・SharePoint・リポジトリ自身から取る、へ出す、で描画する手順 | 出力の形（スライド・文書・表計算・ページ） |
| `notion-writing` | Notion のページを書く記法。列の幅を決めた表、子ページを消さない編集 | ほかのシステム |
| `layout-review` | 生成した文書を描画し、画像を見て崩れと文字あふれを探す手順 | 中身の良し悪し |

出力の形への生成は `release` の `form-<形>.md` が、体裁の決まりは `design` の `layout-<形>.md` が持つ（[リリース](release.md)・[開発の手順と知識](skills-development.md)）。

### `ndf document-rebuild`（`domains/docrebuild/`）

| モジュール | 責務 |
| --- | --- |
| `select_decide` | 変えたファイルと Issue の番号から、組み直す文書の候補を挙げて選ぶ。ファイルも Git も読まない |
| `drive` | `run` の本体。起点と差分を読み、worker を 1 回起動し、返った記録を確かめる |
| `gate_decide` | `gate` の判断。承認資料の変わった段落の切り出し、読み手役の記録の欠けの見分け |
| `gate` | `gate` の本体。PR の head を固め、読ませるものを用意し、読み手役の記録を残す |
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

種類の判定は `development-workflow` の `references/document-types.md` が持ち、ここでは判定しない。本文は体裁を持たない Markdown で書く。スライドの 1 ページは `##` の見出し 1 つで表し、特定の変換の記法に頼らない。置く先は `.ndf/document.json` の `destinations` で決め、設定が無ければ出さない。

### `ndf document-rebuild run`

1. 起点（リモートのベースブランチ、無ければ手元のベースブランチ）から `HEAD` までの差分のパスを読む
2. 候補を 3 種類に分ける。`design` は渡された Issue の設計書、`manuscript` は `issues/` の外の `.md`、`plan` は Issue の実装計画のうち、最初の見出しより前に「省いた文書: 設計書」の行を持つもの
3. 通常のファイルでない候補と、本文を読めない実装計画を、理由を付けて外す
4. 対象が 0 件なら worker を起動せずに `ok` で返す
5. 対象と `document-rebuild` の手順を渡して worker を 1 回起動する。組み直しとコミットは worker が作業場所で行う
6. worker の結果ファイルを読み、対象ごとに読み手役の確かめの記録がそろっているかを見る。そろえば記録を残す

`drive` はコミット・push・GitHub への書き込みをしない。書き換えた文書をどこへ送るかは、呼ぶ工程が決める。

### `ndf document-rebuild gate`

PR の承認を求める直前に打つ。承認する PR は `--pr` で渡し、設計では省くと作業場所のブランチの PR を使う。リリースでは省けない。工程の記録から PR を引かないのは、記録を持たない会話からも同じに打てるようにするためである。PR の head を固め、承認の質問・承認資料・前に読ませてから変わった文書の部分を、worker に読み手役として読ませる。結果は `reading-docs.jsonl` と `reading-checks.jsonl` に書き、質問を止める hook がそれを見る。直しが必要なら記録を書かずに変更要求で止まる。合格した承認資料は PR のコメントとして足す。PR の題と本文は書き換えない。

## 異常系

| 起きたこと | 扱い |
| --- | --- |
| 分岐点が無い・差分を読めない・ブランチを読めない | `precondition` で止まる |
| 候補が通常のファイルでない・実装計画を読めない | その候補だけを外し、理由を `warnings` に載せる |
| worker が結果を返さない・形が違う | worker の停止理由のまま止まる |
| 読み手役を立てられなかった（`not_run`） | `ok` にせずに止まる。読まずに通したことにしない |
| リリースの承認資料が、PR の今の設定と合わない | 読み手役を起動せずに止め、資料を作り直させる |
| 結果 JSON の形が違う・想定外の例外 | `stopped`（`invalid`・`unknown`）に差し替え、`--out` と標準出力の両方に書く |

## 決めたことと理由

- **手順を Skill に置き、プログラムを小さくする。** 文書の種類・置く先・形式の組み合わせは多く、コードで分岐すると増え続ける。AI が種類ごとの参照を 1 本だけ読めば、読む量も増えない
- **知識を 1 か所に置く。** 置く先ごとの手順は `document-systems` だけ、文章の決まりは `document-style` だけが持つ。同じ決まりを 2 か所に書くと、片方だけが古くなる
- **組み直しを別の手順にする。** 書き手は調べた順に書き、その順で読むと筋が通って見えるので、食い違いに気づけない。レビューの前に組み直すと、構成の指摘と内容の指摘が混ざらない
- **描画して見る。** ソースを読んでも、文字あふれや崩れは分からない。描画できないときは、見たことにせず止まる
- **`document-rebuild` のコマンドは、承認ゲートと一緒に見直す。** 文書の書き直しは `ndf run` の工程 `docs` が行う。`run` と `gate` は Issue ごとの設計書と承認ゲートを前提にしており、それらを消すときに残す理由が無くなる。Skill は会話の中で使い続ける
