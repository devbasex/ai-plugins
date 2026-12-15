# 文書の提出先の設定

**文書の提出先は git の外にある。** ブランチ戦略の設定の本番ブランチ（`branches.production`）は git の
ブランチしか指せないため、**本番の提出先へ出す前の承認（リリース承認）はこの設定を読む**。

**設定が無ければ何も起きない。** `worktree.json` と `projects.json` に続く 3 つ目の設定
ファイルで、無いリポジトリでは提出が「提出先が設定されていない」と伝えて止まる。
承認を求める対象そのものが無いためである。

## 置く場所と形

`.ndf/document.json` に置く。

```json
{
  "version": 1,
  "source_root": "docs/documents",
  "destinations": [
    {
      "name": "proposal-drive",
      "system": "gdrive",
      "location": "https://drive.google.com/drive/folders/<識別子>",
      "visibility": "internal",
      "production": true,
      "draft": "proposal-drive-draft",
      "auth": { "kind": "env", "keys": ["GOOGLE_APPLICATION_CREDENTIALS"] }
    },
    {
      "name": "proposal-drive-draft",
      "system": "gdrive",
      "location": "https://drive.google.com/drive/folders/<識別子>",
      "visibility": "internal",
      "production": false,
      "auth": { "kind": "env", "keys": ["GOOGLE_APPLICATION_CREDENTIALS"] }
    }
  ],
  "index": { "system": "notion", "location": "https://www.notion.so/<識別子>" }
}
```

| キー | 何を書くか |
| --- | --- |
| `source_root` | Markdown の SSOT を置く根。リポジトリの根からの相対パス |
| `destinations[].name` | 提出先の名前。`draft` が指す先になる |
| `destinations[].system` | `gdrive` / `notion` / `confluence` / `sharepoint` / `repo` |
| `destinations[].location` | 提出先の場所（フォルダ・データベース・空間の URL） |
| `destinations[].visibility` | 期待する公開範囲。提出の後にこの値と突き合わせる |
| `destinations[].production` | **真なら本番系。** 届く操作の前にリリース承認を得る |
| `destinations[].draft` | 本番の提出先が指す、対になる下書き先の `name` |
| `destinations[].auth` | 認証の**出所**。環境変数の名前や秘密情報の管理系の識別子 |
| `index` | 索引への登録先。無ければ索引への登録を飛ばす |

**認証情報そのものは書かない。** `auth` が持つのは出所だけである。

## 本番の提出先には対の下書き先が要る

**承認の前に書き込んでよいのは `production` が偽の提出先だけである。** 生成・マージと
内容検証・体裁レビューはすべて下書き先で行い、真の提出先へは承認した生成物だけが届く。
既存の正式な文書を改訂する場合も、真の提出先を直接書き換えない。

**対の下書き先は `system` が同じでなければならない。** 系が違うと、承認した生成物をそのまま
移せず作り直しになり、承認したものと届くものが別になる。

**「偽の提出先がどこかに 1 つある」では足りない。** 本番の提出先ごとに 1 つ要る。

### 解決できないときは止める

| 状態 | 扱い |
| --- | --- |
| `draft` の記載が無い | その提出先は使えない |
| `draft` が指す先が無い | 同上 |
| `draft` が指す先の `production` が真 | 同上 |
| `draft` が指す先の `system` が違う | 同上 |

**いずれも提出の前に止める。** 本番へ出してから戻す形は採らない。取り消しても、その状態を
見た人は戻らない。

## 検証への提出にあたるもの

`production` が偽の提出先への操作は、開発側の「開発版のデプロイ」に当たる。**承認を求めない。**

## 関連

- `development-workflow` の [approval-request.md](../../development-workflow/references/approval-request.md) — 承認を求めるときに提示するもの
- [../SKILL.md](../SKILL.md) — システムごとの認証・取得・投稿・描画の手順
