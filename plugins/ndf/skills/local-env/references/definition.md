# 環境定義 `.ndf/local-env.json`

nd-factory の nd ランタイムと `ndf local-env` が、同じ形を読む。形の SSOT は NDF の [local-env.schema.json](../../../contracts/schemas/ndf-settings/local-env.schema.json)、見本の SSOT は [assets/web/.ndf/local-env.json](../assets/web/.ndf/local-env.json) である。

**知らない項目が 1 つでもあれば立たない。** コメントも `$schema` も書けない。

| 項目 | 決まり |
| --- | --- |
| `version` | `1` |
| `open` | ブラウザーで開くサービスの名前。`port` を持つサービスにする |
| `services.<名前>` | 名前は小文字の英数字と `-`。ほかのサービスからは、この名前がホスト名になる（`db:5432`） |

サービスの項目:

| 項目 | 決まり |
| --- | --- |
| `image`・`dockerfile` | どちらか 1 つ。`dockerfile` はリポジトリの中の相対パスで、Git が追うファイルだけが `COPY` に届く |
| `command` | 語の配列。シェルを使うなら `["sh", "-c", "..."]`。最後のコマンドに `exec` を付けると、終了のシグナルがアプリに届く |
| `port` | コンテナの中のポート。**アプリは `0.0.0.0` で待ち受ける。** `127.0.0.1` だけでは外から届かず、`up` が終わらない |
| `env` | 作り物の値だけ。文字列で書く（`"3000"`）。パスワードを埋めた URL は、ホストが `services` の名前のときだけ書ける（`postgres://postgres:example@db:5432/app`） |
| `volumes` | 残すデータ。`{"名前": "/コンテナの中のパス"}`。自動では消えない。これを持つサービスを DB と数える |
| `caches` | 作り直せるもの。書き方は `volumes` と同じ |
| `code` | コードの写しを置くパス。起動のコマンドもここで動く。書かなければコードは入らない（DB など） |
| `memory_mb` | 64〜4096。省けば 512。Next.js や Expo の開発用サーバーは 1024 以上にする |
| `needs` | 先に起動するサービス。その `port` が応えるまで待つ |

- 写すコードは、Git が追うファイルと、無視の対象でない新しいファイルだけである。`.env` は写らない。要る値は `env` に作り物で書く。**`.env` を `.gitignore` に入れていないと写るので、先に入れる**
- `volumes`・`caches` に、`/proc`・`/sys`・`/dev`・`/run`・`/var/run` は書けない。ホストのフォルダも書けない
- 1 回で終わるサービス（マイグレーションだけのコンテナ）は書けない。アプリの `command` の中で、起動の前に行う

## もう一度の立ち上げを速くする

- 依存の導入は `npm install` にし、`node_modules` を `caches` に置く。2 回目からは、そろっているかを見るだけで済む。**`npm ci` は毎回すべてを消して入れ直すので使わない**
- ほかの言語も同じにする: `bundle install`（`/usr/local/bundle`）・`pip install`（venv のフォルダ）・`composer install`（`vendor`）。導入先を `caches` に置く

## 開発用のサーバーに、開く名前を許す

開発用のサーバーには、知らない名前からの要求を断る守りがある。**`<名前>.localhost`（同じ PC）と `ts.net`（ほかの端末。Tailscale の名前）の両方を許す。**

| サーバー | 設定 |
| --- | --- |
| Vite | `server.allowedHosts: [".localhost", ".ts.net"]`（[見本](../assets/web/vite.config.js)） |
| Next.js | `next.config.js` の `allowedDevOrigins: ["**.localhost", "**.ts.net"]`。`*` は名前の 1 区切りだけに当たるので、`<PC>.<tailnet>.ts.net` には `**` を使う |
| Rails | `config.hosts += [".localhost", ".ts.net"]` |
| Django | `ALLOWED_HOSTS = [".localhost", ".ts.net"]` |
| Expo | 設定は無くてよい（どの名前でも応える） |

すべての名前を許す設定（`allowedHosts: true` など）にはしない。ほかのサイトが、利用者のブラウザーから読めるようになる。

## 立ち上がらないとき

| 出るもの | 原因と直し方 |
| --- | --- |
| `Additional properties are not allowed` | 知らない項目がある。上の表の項目だけにする |
| 秘密の値の形をしている | `env` に本物のキーか、`services` に無いホストへのパスワード入りの URL がある。作り物の値か `services` の名前に替え、本物の値がコミットされていたら利用者に伝える |
| `unhealthy`・時間切れ | アプリが `127.0.0.1` だけで待ち受けているか、`port` が違う |
| 終了コード 137 | メモリの上限に当たった。`memory_mb` を増やす |
| `Permission denied` | イメージの利用者が書けない所へ書いている。書く所を `volumes` か `caches` に足す |
| 同じ名前の環境を別のフォルダが使っている | 同じ名前のフォルダが 2 つある。使わない方のフォルダで `ndf local-env remove` を打つ（データも消えるので、先に確かめる） |

`ndf local-env` は、イメージの中の `sh`・`cat`・`grep` で応答を確かめる（nd-factory では使わない）。これらを持たない distroless のイメージは、開発用の別のイメージにする。Docker は Engine 25 以上を使う。
