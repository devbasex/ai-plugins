# Google Workspace（gws しか無い環境）

**読むのは、[google-workspace.md](google-workspace.md) の「使う CLI を決める」が gws を指したときだけである。** ふだんの操作は公式の `gwscli` で行う。
gws（npm の `@googleworkspace/cli`）はコミュニティーの CLI で、Google の公式サポート外である。バージョンは 0.x である。

**[google-workspace.md](google-workspace.md) の「守ること」は gws でも同じに守る。** gws は書き込みの前に確認を求めないので、本人の確認はエージェントが取る。
読み取りだけで足りるなら、下の `gws auth login` に `--readonly` を付ける。

## 流れ

1. **確かめる**: gws の確認を打ち、終了コードと結果 JSON の `metrics.state` で次の手を選ぶ

   ```bash
   ndf gws check
   ```

   | 終了コード | `metrics.state` | 次の手 |
   | --- | --- | --- |
   | 0 | `authenticated` | 4. の操作へ進む |
   | 10 | `missing` | 2. `gwscli` の導入へ戻る |
   | 11 | `unauthenticated` | 3. ログインする（`routes` の `retry` が打ち直しのコマンド） |
   | 3 | `uninstallable` | npm（Node.js）が無く導入できない。理由を示して止まる |
   | 1・2 | — | `summary` と `items` を示して止まる |

2. **入れない**（`missing` のとき）: 新しく入れるのは `gwscli` である。[google-workspace.md](google-workspace.md) の「導入」へ戻る。利用者が gws を名指しして導入を頼んだときだけ、`routes` の `approved`（`ndf gws check --install`）を打ち、`presentation_path` の資料（取得元・入る先・戻し方）を報告に添える。失敗（終了コード 1）は `summary` と `items` を示して止まり、`sudo` でやり直さない

3. **ログインする**（`unauthenticated` のとき）: `url-login` の Skill の [Google の形を選ぶ](../../url-login/SKILL.md#google-の形を選ぶ)に従い、エージェントが形を決めて始める

   - デバイスの形（貼るものが無い）になったら、その手順で得たトークンを `GOOGLE_WORKSPACE_CLI_TOKEN` で渡して 4. へ進む
   - `127.0.0.1` へ戻る形になったら、`gws auth login` を背景で起動し、URL を会話に出す。終わったら `routes` の `retry`（1. と同じ `ndf gws check`）を打つ
   - `metrics.client_config_exists` が `false` のときは、その前に `gws auth setup`（gcloud が要る）か OAuth クライアントの `client_secret.json` の用意を頼む（`summary` にも同じ案内がある）

   `gws auth login` のトークンは gws が自分の設定ディレクトリに置く。エージェントはトークンと `client_secret.json` を読まない・書かない。

4. **操作する**（`authenticated` のとき）: 下の対応表のコマンドを打つ。終了コードが 0 でなければ、gws の出力を示して止まる

### コンテナの中での認証（`127.0.0.1` へ戻る形）

`gws auth login` は、コンテナの中の `127.0.0.1` の空いたポート（起動ごとに変わり、固定できない）でブラウザからの callback を待つ。手元のブラウザからは届かないことがある（VS Code の Dev Container では、ポートが自動で転送されると、そのまま届く）。

- **許可の後にブラウザが移った `http://localhost:<ポート>/?code=...` の URL は、会話に貼ってよい。** 入っている認可コードは 1 回だけ使え、使った後は無効になる
- 背景での起動・貼られた URL の照らし合わせと渡し方・終了コードの確かめ・時間切れのときの出し直しは、`url-login` の [127.0.0.1 へ戻る形](../../url-login/SKILL.md#127001-へ戻る形) に従う。gws が出す URL には `state` が無いので、照らすのは宛て先だけになる（0.22.5 で確かめた）
- 利用者が自分の端末で打つ方法も選べる（同じ Skill の「会話で済ませられないとき」）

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

ファイルの ID の見つけ方と、エクスポートの `mimeType` は [google-workspace.md](google-workspace.md) にある。
