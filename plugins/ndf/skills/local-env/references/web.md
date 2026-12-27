# Web アプリのローカル検証環境

## 新しく作る

1. リポジトリの起動の方法を読む（`package.json` の `scripts`・README・`Dockerfile`）。使う DB と、要る環境変数の名前を挙げる
2. 見本 [assets/web/.ndf/local-env.json](../assets/web/.ndf/local-env.json) を `.ndf/local-env.json` に写し、イメージ・コマンド・ポート・`env` をそのリポジトリに合わせる。項目は [definition.md](definition.md)
3. 開発用のサーバーを `0.0.0.0` で待ち受けさせ、`<名前>.localhost` と `ts.net` の名前を許す（[definition.md](definition.md#開発用のサーバーに開く名前を許す)）
4. `up` を打ち、返った URL を開く。1 回目はイメージと依存を取るので、数分かかることがある
5. `stop` し、もう一度 `up` を打つ。依存を入れ直さずに数秒で戻り、DB のデータが残っていることを確かめる
6. 確かめ終えたら `stop` を打つ

動かして見るだけなら、見本のリポジトリがそのまま動く。Vite と PostgreSQL で、開くたびに DB へ書いて数える。`<Skill のフォルダ>` は、[SKILL.md](../SKILL.md#1-種類を選ぶ) に出ている絶対パスに置き換える。

```bash
mkdir -p "$HOME/local-env-sample"
cp -r "<Skill のフォルダ>/assets/web/." "$HOME/local-env-sample/"
cd "$HOME/local-env-sample"
git init
ndf local-env up
```

終わったら、同じフォルダで `ndf local-env remove` を打つ。

## compose から移す

compose のファイルは、そのままでは読めない。AI が読んで、環境定義に移す。

1. 変数を埋めずに読む。`--no-interpolate` を付けないと、`.env` の本物の値が出力に出る

    ```bash
    docker compose config --no-interpolate --no-env-resolution --format json
    ```

2. 下の表で移す
3. **移せないものを一覧にして利用者に見せる。黙って落とさない。** 何が動かなくなるかも書く
4. `up` を打って確かめる。元の compose のファイルは変えない

| compose | 環境定義 |
| --- | --- |
| `image` | `image` |
| `build` | `dockerfile`。`context` がリポジトリの根でなければ、`COPY` のパスを根からに直した Dockerfile を別に作る。コードを写して動かす開発用のサーバーなら、`image` と `code` にする |
| `command`・`entrypoint` | `command`（語の配列）。`entrypoint` を替えるものは `["sh", "-c", ...]` にまとめる |
| `ports` の右側・`expose` | `port`。1 サービスに 1 つ。左側（PC のポート）は書かない |
| `environment`・`env_file` | `env`。名前だけを移し、値は作り物にする |
| `volumes` の、コードのマウント（`.:/app`） | `code` |
| `volumes` の、名前付きのもの | 残すデータなら `volumes`、`node_modules` などなら `caches` |
| `volumes` の、匿名のもの（`/app/node_modules`） | `caches` |
| `volumes` の、初めのデータや設定のファイル | 移せない。Dockerfile の `COPY` で焼く |
| `depends_on` | `needs` |
| `mem_limit`・`deploy.resources.limits.memory` | `memory_mb` |
| `healthcheck`・`restart`・`networks`・`container_name` | 書かない。決まったものが付く |

移せないもの:

| compose | 代わり |
| --- | --- |
| ホストのフォルダ（コードのほか） | 使うファイルをリポジトリに置くか、Dockerfile で焼く |
| `privileged`・`cap_add`・`devices`・`network_mode: host`・`pid: host` | 無い |
| Docker のソケットのマウント | 無い |
| `secrets`・本物の値を使う `env_file` | 無い。偽の応答を返す代わりを置く |
| 1 サービスに 2 つ以上の `ports` | 開くものだけを残す |
| 1 回で終わるサービス | アプリの `command` の初めに移す |

無いと動かないアプリは、環境定義にせず、今の compose でのテストだけを行うと利用者に伝える。
