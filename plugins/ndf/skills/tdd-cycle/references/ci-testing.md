# CI のテストの立て方

CI で DB・キャッシュを使うテストを走らせるとき、または CI のテストが遅くなったときに読む。例は GitHub Actions・pytest・PostgreSQL・Redis で書く。どのテストで本物の DB を使うかは [external-dependencies.md](external-dependencies.md) が決める。

## 置くもの

| 写す元 | 写す先 | 中身 |
| --- | --- | --- |
| [ndf-ci-test-services.yml](../assets/workflows/ndf-ci-test-services.yml) か [ndf-ci-test-compose.yml](../assets/workflows/ndf-ci-test-compose.yml) の 1 本 | `.github/workflows/ci-test.yml` | `plan`（テストの収集）→ `test`（シャードごとの実行）→ `ci-test`（集約ジョブ）の 3 つのジョブ |
| [shard.py](../assets/ci/shard.py) | `.github/ci-test-shard.py` | 割り当て・件数の突き合わせ・実測秒の表の作り直し。標準ライブラリだけで動く |

写したら「書き換える所」のコメントが付いた行を自分のリポジトリに合わせる。テストの収集が DB につなぐなら、`plan` にも `test` と同じ DB の用意を足す。

## DB とキャッシュを立てる 2 つの形

上から順に見て、最初に当たった行の形を選ぶ。

| 条件 | 選ぶ形 |
| --- | --- |
| DB とキャッシュのほかに、リポジトリの Dockerfile から作るサービス（ワーカーなど）も立てる | compose（サービスコンテナはビルド済みのイメージしか指定できない） |
| 手元のテストが `docker compose` の DB を使っていて、CI も同じ定義（バージョン・設定）にそろえたい | compose |
| 移行済みイメージを使う（[下のセクション](#移行済みイメージで準備を縮める)） | compose（使うイメージを実行のときに切り替えられる） |
| どれにも当たらない | サービスコンテナ（ワークフローの 1 ファイルで済む） |

compose の形では、healthcheck と固定のポートを持つ定義が必要である。`docker compose up -d --wait` は healthcheck が通るまで待ち、通らなければ 0 以外で終わる。

```yaml
# compose.yaml
services:
  db:
    image: ${DB_IMAGE:-postgres:17}
    environment:
      POSTGRES_USER: app
      POSTGRES_PASSWORD: app
      POSTGRES_DB: app_test
    ports: ["127.0.0.1:5432:5432"]
    healthcheck:
      test: pg_isready -h 127.0.0.1 -U app -d app_test
      interval: 2s
      timeout: 5s
      retries: 30
  cache:
    image: redis:7
    ports: ["127.0.0.1:6379:6379"]
    healthcheck:
      test: redis-cli ping
      interval: 2s
      timeout: 5s
      retries: 30
```

`pg_isready` に `-h 127.0.0.1` を付けるのは、PostgreSQL のイメージが初期化の間だけ立てる一時のサーバー（ソケットだけで待ち受ける）を、起動が済んだと見誤らないためである。

どちらの形の DB も、テストからは「CI のサービス」として確かめる（[接続先がテスト用だと確かめる](external-dependencies.md#接続先がテスト用だと確かめる)）。

## 実測の秒数でシャードに分ける

### 割り当て

`plan` がテストの一覧（`collected.txt`）を 1 回だけ作り、すべてのシャードが同じ一覧から自分の持ち分を決める。`assign` は、重いファイルから順に、いちばん空いているシャードへ割り当てる。同じ入力なら割り当ては必ず同じになる。

- 重さは実測秒の表（`.github/ci-test-seconds.json`）の秒である。表に無いファイルは中央値で数える。表がまだ無ければ、ファイルの数で均等に分かれる。表が古くても偏るだけで、テストは漏れない
- シャードの数は、ワークフローの `env.SHARD_TOTAL` の 1 か所だけで変える
- 持ち分の無いシャードは、何も走らせずに成功する
- ファイルごとに分ける。1 つのファイルが突出して重いと、シャードを増やしても縮まない。そのファイルを分ける

### 実測秒の表を作り直す

シャードごとの時間に偏りが出たら、成功した実行の成果物から作り直し、PR でコミットする。CI は表を書き換えない。

```bash
gh run download <実行の ID> --pattern 'junit-*' --dir /tmp/junit
python3 .github/ci-test-shard.py seconds --junit /tmp/junit --out .github/ci-test-seconds.json
```

### 件数の突き合わせ

`ci-test` が、収集した件数と、全シャードの JUnit XML の `testcase` の件数を比べ、違えば落ちる。skip・xfail・パラメータ違いは、どちらの側でも 1 件ずつ数える。

たとえば、テストの実行を `assign` の持ち分ではなく手で書いたファイルの並びに変えていて、`tests/test_new.py` を足したのに並びへ足し忘れたとする。どのシャードも成功するが、`ci-test` は次の出力で落ちる（終了コード 1）。

```text
collected=10 ran=9 diff=1
tests/test_new.py: collected=1 ran=0
```

テンプレートのまま使っていれば、足したファイルは `assign` がどれかのシャードへ割り当てるので、表を直さなくても `diff=0` で通る。

- テストを選ぶ条件（`-m`・`-k`）は、収集と実行で同じにする。テンプレートは `env.PYTEST_ADDOPTS` の 1 か所に置く
- pytest のほかのテストランナーでは、収集が `<ファイル>::<名前>` を 1 行に 1 件出し、JUnit XML の `testcase` が同じ書き方のパスを `file` 属性に持つようにする

## 必須のチェックを 1 つにする

必須のチェックには、集約ジョブ `ci-test` だけを登録する。`test (0)` のようなシャードの名前を登録すると、シャードの数を変えるたびに登録を直すことになる。

| 場所 | 書く値 | 何に使われるか |
| --- | --- | --- |
| GitHub のブランチの保護（ruleset）の必須のチェック | `ci-test` | GitHub がマージを止める |
| `.ndf/project.json` の `ci.required_checks` | `ci-test`（ほかの必須のチェックがあれば並べる） | NDF が PR で待つチェック。ruleset と同じ名前にそろえる |
| `test.ci.check` | `ci-test` | NDF がテストの合否を見るチェック。省くと `ci.required_checks` のすべてを見る |
| `test.ci.junit_artifacts` | `junit-*` | `ndf ci watch` が、落ちたテストの名前をシャードの成果物から読む |
| `test.ci.only` | `true` | 全体テストを手元で走らせず、CI の結果で決める |

```json
{
  "ci": {"required_checks": ["ci-test"]},
  "test": {"ci": {"only": true, "check": "ci-test", "junit_artifacts": "junit-*"}}
}
```

上は該当するキーだけの抜粋である。`test` のほかのキー（`suites` など）は残す。

集約ジョブには次の 2 つが必要である。どちらが欠けても、落ちたテストがあるのにマージできる。

- `if: always()` を付ける。無いと、シャードが落ちたときに集約ジョブがスキップされ、GitHub はスキップを成功として扱う
- `success` のほかの結果（`failure`・`cancelled`・`skipped`）を、すべて失敗にする

ワークフローの起動は `paths` で絞らない。起動しなかったワークフローの必須のチェックは、待ちのまま残ってマージできない。

## 移行済みイメージで準備を縮める

マイグレーションが CI の時間の目立つ部分を占めるときだけ使う。マイグレーションを適用した DB をイメージに作り込み、シャードはそのイメージから始める。

**タグは、作り込みの手順のバージョン・DB のメジャーバージョン・移行ファイルの内容から決める。** 次の例は compose の形に足すジョブである。`plan` と同じ並びに置き、`IMAGE` の名前・`db/migrations`・マイグレーションのコマンドを書き換える。

```yaml
  migrated-db:
    runs-on: ubuntu-latest
    # フォークからの PR は push の権限が無いので作らない
    if: github.event.pull_request.head.repo.full_name == github.repository
    permissions:
      contents: read
      packages: write
    outputs:
      image: ${{ steps.image.outputs.image }}
    steps:
      - uses: actions/checkout@v7
      - run: echo "$TOKEN" | docker login ghcr.io -u "$GITHUB_ACTOR" --password-stdin
        env:
          TOKEN: ${{ github.token }}
      - id: image
        run: |
          # v1 は作り込みの手順のバージョン。下の手順を変えたら上げる
          hash=$(git ls-files -s db/migrations | sha256sum | cut -c1-16)
          IMAGE="ghcr.io/example/app-test-db:v1-pg17-$hash"
          echo "image=$IMAGE" >> "$GITHUB_OUTPUT"
          if docker manifest inspect "$IMAGE" > /dev/null; then exit 0; fi
          docker run -d --name bake -e PGDATA=/pgdata \
            -e POSTGRES_USER=app -e POSTGRES_PASSWORD=app -e POSTGRES_DB=app_test postgres:17
          timeout 60 bash -c 'until docker exec bake pg_isready -q -h 127.0.0.1 -U app; do sleep 1; done'
          cat db/migrations/*.sql | docker exec -i bake psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -U app app_test
          docker stop -t 60 bake
          test "$(docker inspect -f '{{.State.ExitCode}}' bake)" = 0
          docker commit bake "$IMAGE"
          docker push "$IMAGE"
```

`test` のジョブは次のように変える。

1. `needs: [plan, migrated-db]` にし、`if: ${{ !cancelled() && needs.plan.result == 'success' }}` を付ける（フォークからの PR で `migrated-db` がスキップされても走らせる）
2. `permissions` に `contents: read` と `packages: read` を書き、DB を立てる前に上と同じ `docker login` を打つ
3. DB を立てる手順の `env` に `DB_IMAGE: ${{ needs.migrated-db.outputs.image }}` を渡す。空なら、compose の既定の `postgres:17` で立つ
4. **マイグレーションの手順は残す。** 移行済みなら何もせずに終わり、空の DB なら適用される。適用済みかを記録しない素の SQL の並びでは 2 回目が落ちるので、`DB_IMAGE` が空のときだけ流す

### 落とし穴

| 起きること | 避け方 |
| --- | --- |
| タグを `latest`・ブランチ名・日付にすると、移行ファイルを変えても古いイメージのままテストが通る | 移行ファイルの内容からタグを決める。シードや手続きも作り込むなら、そのファイルもハッシュに含める |
| 作り込みの手順や DB のバージョンを直しても、同じタグの壊れたイメージを使い続ける | 手順のバージョンと DB のバージョンをタグに入れる |
| イメージが無いときに直近のイメージで代えると、古い移行のまま通る | 無ければその場で作る。ほかのタグへ戻らない |
| 作り込んだはずのデータが空になる | 公式のイメージのデータの保存先は `VOLUME` で、`docker commit` に入らない。`PGDATA` を `VOLUME` の外に置く |
| 起動のたびに復旧が走るか、データが壊れている | `docker stop` で正常に止め、終了コードが 0 のときだけ `docker commit` する。ログのファイルは消さない |
| 実データや認証情報がイメージに残る | 空の DB へ移行だけを適用して作る |

## CI の時間の目標と見直し

### 目標を置く

目標は、測り方と上限の 2 つを決めて、指示書（`AGENTS.md` など）に 1 行で書く。1 回の値は実行機の混み具合で揺れるので、直近の数回の中央値で見る。

> PR の CI のテスト（`ci-test.yml`）は、直近 10 回の中央値で 180 秒以内に保つ。

180 秒は例である。今の中央値を測り、開発者が待てる時間と比べて決める。次のコマンドが、成功した PR の実行の直近 10 回の中央値（秒）を出す。再実行した回は、時間が正しく出ないので除く。

```bash
gh run list --workflow ci-test.yml --event pull_request --status success -L 50 \
  --json attempt,startedAt,updatedAt \
  | jq '[.[] | select(.attempt == 1) | (.updatedAt | fromdate) - (.startedAt | fromdate)][:10]
        | sort | (.[(length - 1) / 2 | floor] + .[length / 2 | floor]) / 2'
```

### 超えたときの見直し

上から順に見て、当たったものを 1 つ直し、測り直す。

1. **長いジョブと手順を見つける。** `gh run view <実行の ID> --json jobs` の `jobs[].steps[]` の開始と終了の時刻を比べる
2. **シャードの間で時間が偏っている** → [実測秒の表を作り直す](#実測秒の表を作り直す)。1 つのファイルが突出していれば、そのファイルを分ける
3. **依存のインストールが長い** → パッケージマネージャーのキャッシュを使う
4. **マイグレーションが長い** → [移行済みイメージ](#移行済みイメージで準備を縮める)を使う
5. **1 件ごとのテストが遅い** → [1 件の所要時間の上限](external-dependencies.md#1-件の所要時間の上限)の順で直す
6. **どのシャードもテストの実行が長い** → `SHARD_TOTAL` を増やす。準備の時間はシャードの数だけ増えるので、準備がテストの実行より長いうちは増やさない

目標を緩める・遅いテストを外す・再実行で通すことでは済ませない。
