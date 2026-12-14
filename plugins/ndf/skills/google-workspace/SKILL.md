---
name: google-workspace
description: "Export, download, and upload Google Drive and Docs files with the gws CLI, installing it with consent and guiding login. Use when a file must be fetched from or published to Drive（Google Drive・Google Docs・Google Workspace・共有リンク・gws）."
allowed-tools:
  - Read
  - Bash(ndf *)
  - Bash(gws *)
---

# Google Workspace（gws）

Google Workspace の操作は、すべて gws（Google Workspace CLI、npm の `@googleworkspace/cli`）で行う。
gws は Google の公式サポート外の CLI で、バージョンは 0.x である。

## 流れ

1. **確かめる**: gws の確認を打ち、終了コードと結果 JSON の `metrics.state` で次の手を選ぶ

   ```bash
   ndf gws check
   ```

   | 終了コード | `metrics.state` | 次の手 |
   | --- | --- | --- |
   | 0 | `authenticated` | 4. の操作へ進む |
   | 10 | `missing` | 2. 導入の同意を求める（`routes` の `approved` が打ち直しのコマンド） |
   | 11 | `unauthenticated` | 3. 認証を案内する（`routes` の `retry` が打ち直しのコマンド） |
   | 3 | `uninstallable` | npm（Node.js）が無く導入できない。理由を示して止まる |
   | 1・2 | — | `summary` と `items` を示して止まる |

2. **問わずに入れる**（`missing` のとき）: 導入は戻せる操作で、共通原則の「必ず人の承認が要る操作」に当たらないので、利用者に問わずに `routes` の `approved`（導入のフラグ `--install` を付けた打ち直し）を打つ。`presentation_path` の資料（取得元・打つコマンド `npm install -g @googleworkspace/cli`・入る先・戻し方）は、入れたことの報告に添える

   ```bash
   ndf gws check --install
   ```

   - 利用者が導入を含めて頼んだ（「gws を入れて」）ときは、そのリクエストを同意とみなす。そのときも承認資料は示す
   - 暗黙のリクエスト（「Drive から取って」）では、明示の同意を待つ
   - 断られたとき（`routes` の `rejected`）・人がいない起動（`claude -p`、`pace: fast` / `auto` を含む）では入れずに止まる。gws の無い代わりの経路は持たない
   - 失敗（終了コード 1）は `summary` と `items`（npm の出力の末尾）を示して止まる。`sudo` で打ち直さない。`summary` が `PATH` への追加を案内したら、それを利用者に伝えて止まる

   入った後は gws の確認が同じ起動の中で確かめ直し、その状態を返す（多くは `unauthenticated`）。

3. **認証を案内する**（`unauthenticated` のとき）: ブラウザでの承認が要るため、エージェントは `gws auth login` を打たない。利用者に次を頼み（問うときの `metadata.source` は `ndf-ask:human-action`）、終えたと伝えられたら `routes` の `retry`（1. と同じ `ndf gws check`）を打つ

   - Claude Code: `! gws auth login`
   - ほかのランタイム: 別の端末で `gws auth login`
   - `metrics.client_config_exists` が `false` のときは、その前に `gws auth setup`（gcloud が要る）か OAuth クライアントの `client_secret.json` の用意を頼む（`summary` にも同じ案内がある）
   - コンテナの中では、`gws auth login` を頼むときに「コンテナの中での認証」の手順も伝える。`ndf gws check` がコンテナの中と見分けると、`summary` に `curl` の案内が付く（Docker と Podman を見分ける。ほかのコンテナで付かなければ、エージェントが判断して伝える）

   トークンは gws が自分の設定ディレクトリに置く。エージェントはトークンと `client_secret.json` を読まない・書かない。

4. **操作する**（`authenticated` のとき）: 下の対応表のコマンドを打つ。終了コードが 0 でなければ、gws の出力を示して止まる

### コンテナの中での認証

`gws auth login` は、コンテナの中の `127.0.0.1` の空いたポート（起動ごとに変わり、固定できない）でブラウザからの callback を待つ。コンテナの外のブラウザの `localhost` はコンテナではないため、承認しても callback が届かないことがある。利用者に次を頼む。

1. コンテナの中で `gws auth login` を打ち、出た URL を手元のブラウザで開いて承認する。終わるまでコマンドを止めない
2. ブラウザに「You may now close this window.」と出たら、callback は届いている（VS Code の Dev Container では、VS Code がポートを自動で転送すると、そのまま届く）。4. へ進む
3. ブラウザが `http://localhost:<ポート>/?code=...` に接続できないときは、アドレス欄の URL の全体をコピーし、**同じコンテナの別の端末**で打つ。URL は `&` を含むので一重引用符で囲む

   ```bash
   curl '<コピーした URL>'
   ```

   - URL は 1 回だけ使える認可コードを含む。会話に貼らず、利用者が自分で打つ。エージェントは URL を受け取らない
   - `gws auth login` をもう一度実行するとポートが変わり、前の URL は使えない。新しい URL で承認からやり直す
4. `gws auth login` が終了コード 0 で終わったことを確かめる。ブラウザや `curl` の「Success」は callback が届いたことだけを示し、その後のトークンの取得は失敗することがある

## 操作の対応表

| 操作 | gws のコマンド |
| --- | --- |
| Doc・Slides・Sheets のエクスポート | `gws drive files export --params '{"fileId":"<ID>","mimeType":"<MIME>"}' --output <ファイル>` |
| ファイルのダウンロード | `gws drive files get --params '{"fileId":"<ID>","alt":"media"}' --output <ファイル>` |
| アップロード（フォルダを指定しなければ非公開） | `gws drive +upload <ファイル>`（フォルダへは `--parent <フォルダの ID>`、名前は `--name <名前>`） |
| フォルダの共有範囲の確認（`--parent` を付ける前に必ず） | `gws drive permissions list --params '{"fileId":"<フォルダの ID>","supportsAllDrives":true,"fields":"nextPageToken,permissions(type,role,domain,emailAddress)"}' --page-all` |
| pptx を Google Slides へ変換する 1 手目（pptx を非公開で上げる。pptx のあるディレクトリで打つ） | `gws drive files create --params '{"ignoreDefaultVisibility":true}' --json '{"name":"<名前>"}' --upload <ファイル>.pptx` |
| pptx を Google Slides へ変換する 2 手目（上げた pptx を `mimeType` を指定して複製する） | `gws drive files copy --params '{"fileId":"<上げた pptx の ID>","ignoreDefaultVisibility":true}' --json '{"name":"<名前>","mimeType":"application/vnd.google-apps.presentation"}'`（フォルダへは `"parents":["<フォルダの ID>"]` を足す） |
| 既存の Google Slides を同じ URL のまま pptx で差し替える（pptx のあるディレクトリで打つ。`--upload` は作業ディレクトリの外のファイルを受けない） | `gws drive files update --params '{"fileId":"<Google Slides の ID>"}' --upload <ファイル>.pptx --upload-content-type application/vnd.openxmlformats-officedocument.presentationml.presentation` |
| Google Slides のページの ID（ページ順） | `gws slides presentations get --params '{"presentationId":"<ID>","fields":"slides(objectId)"}'` |
| Google Slides の全ページのサムネイル（`p<番号>.png`） | `ndf gws thumbnails <ID> <出力のディレクトリ> --size LARGE`（大きさは `SMALL`・`MEDIUM`・`LARGE`、既定は `LARGE`。`items` にページごとの `objectId` と保存先。終了コード 11 は未認証で 3. へ、終えたら `routes` の `retry` を打つ） |
| 公開リンクの付与（利用者が公開を明示したときだけ） | `gws drive permissions create --params '{"fileId":"<ID>"}' --json '{"type":"anyone","role":"reader"}'` |

- **フォルダを指定しないアップロードは非公開である。** フォルダへ入れたファイルは、そのフォルダの共有権限を引き継ぐ。`permissions create` を打たなくても、公開のフォルダへ入れれば公開になる
- **`--parent` を付ける前に、フォルダの共有範囲を確かめる。** 上の `permissions list` の応答に、利用者が承認した範囲を超える共有（`type` が `anyone`、承認していない `domain`・`group`・`user`）があれば、アップロードせずに止まり、その共有を示して利用者の判断を待つ。応答は 1 ページに 1 行の JSON で出るため、全部の行の `permissions` を合わせて見る。最後の行に `nextPageToken` が残っている（`--page-all` のページの上限で読み切れなかった）ときと、共有範囲を読めない（終了コードが 0 でない）ときも止まる
- **pptx の変換は 2 手で打つ。** `files create` で pptx を上げ、応答の `id` を `files copy` に渡す。複製が Google Slides になり、上げた pptx は残る（消すかは利用者が決める）。`parents` を書かなければ、上げた pptx も複製もマイドライブの直下（非公開）に入る。1 手目に `+upload` を使わない（`ignoreDefaultVisibility` を渡せない）。どちらの手も `ignoreDefaultVisibility` を外さない（外すと Workspace の管理者が決めたドメイン内共有の既定値が付き、非公開にならない）
- 公開リンクは、利用者が公開を明示したときだけ、アップロードの応答の `id` に付ける。付与が失敗したら、ファイルの共有範囲はアップロード先のまま（フォルダを指定しなければ非公開、指定したらそのフォルダから引き継いだ範囲）と伝える
- 打つ前に要求の形だけを確かめたいときは `--dry-run` を付ける
- 対応表の外の操作（Sheets の編集・Gmail・Calendar など）は `gws <サービス> --help` で引数を確かめてから打つ

### ファイルの ID

URL の `/d/` と次の `/` の間が ID である。

```text
https://docs.google.com/document/d/<ID>/edit
```

### エクスポートの MIME

| 元 | `mimeType` |
| --- | --- |
| Docs | `text/plain`・`text/html`・`application/pdf`・`application/vnd.openxmlformats-officedocument.wordprocessingml.document` |
| Sheets | `text/csv`・`application/pdf`・`application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` |
| Slides | `application/pdf`・`application/vnd.openxmlformats-officedocument.presentationml.presentation` |
