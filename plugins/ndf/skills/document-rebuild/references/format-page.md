# 文書形式: ページ

**この形式別ガイドは、画面でスクロールして読ませるページ（Notion・Confluence・SharePoint）に当たる。** Notion・Confluence は保存先（`document-systems` のシステム）で、文書形式はどれもページである。

## 文章量の単位と目安

| 指標 | 目安 | 根拠 |
| --- | ---: | --- |
| 平均文長 | 40 字以下 | 未実測（`format-markdown.md` の値を借りる） |
| 最長文 | 100 字以下 | 未実測（同上） |
| 要点の位置 | 冒頭の 1 画面 | 未実測 |

## 題と見出し

| 項目 | 決まり |
| --- | --- |
| ページ名 | ページの一覧と検索で見分けられる名詞句にする |
| 見出しの階層 | `design` の `layout-page.md` が決める |

## 測らない指標

**章あたりの行数は測らない。** 表示の幅と埋め込みのブロックで、1 画面に入る量が変わる。

## 呼び出し先

| 何を | 呼び出し先 |
| --- | --- |
| 版面（見出しの階層・1 画面の情報量） | `design` の `layout-page.md` |
| 生成と区切り | `release` の `form-page.md` |
| Notion の記法と、子ページを消さない編集 | `document-systems` の [references/notion-writing.md](../../document-systems/references/notion-writing.md) |
| 保存先からの取得と投稿 | `document-systems` |
