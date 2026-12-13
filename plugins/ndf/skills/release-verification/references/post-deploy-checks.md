# デプロイ後の確認のテンプレート（サービス）

**サービスを検証環境か本番へ反映した後に、動いていることを機械で確かめる型である。** 受け入れ条件の確認（SKILL.md の手順 2）の
前に打ち、通らなければ受け入れ条件を確かめずに不合格にする。動いていない系で条件を確かめても結果に意味が無いためである。

## 例: キューワーカーを持つ Web アプリを検証環境へ反映した後

コミット `abc1234` を検証環境へ反映した。Web とキューワーカーを別々のイメージで配り、ジョブは SQS のキューと DLQ を通る。
反映の後に、リポジトリへ写したテンプレートを打つ。

```bash
bash scripts/post-deploy-check.sh abc1234
```

```text
ok   health https://stg.example.com/healthz
ok   smoke https://stg.example.com/admin/reports → 302
ok   version https://stg.example.com/version
ok   workflow deploy.yml
ok   image web registry.example.com/app:abc1234
NG   image worker → registry.example.com/app:9f8e7d6（abc1234 でない）
ok   count dlq 0
確かめた 7 件 / 失敗 1 件
```

Web は新しいコミットで動いているが、ワーカーは古いイメージのままである。終了コードは 1 で、リリース後テストは不合格になる。
Web だけを見る確認では、この取り残しを見落とす。

## 確かめること

| 項目 | 何を見るか | 合格 |
| --- | --- | --- |
| ヘルス | ヘルスチェックの URL | 200 を返す |
| スモーク | 未認証で画面のパスを叩いた結果 | 期待したステータス。ログインへのリダイレクト（3xx）なら配備済み、404 なら未反映 |
| 稼働版とコミットの一致 | 稼働版を返す URL の本文 | 反映したコミットを含む |
| パイプライン | このコミットでのデプロイの workflow の実行 | 最新の実行が `success` |
| Web とワーカーのイメージの一致 | 各プロセスが動かしているイメージ | すべてのタグが反映したコミットを含む（Web とワーカーが同じコミットで動く） |
| キューの滞留 | キューに残るメッセージの件数 | 上限以下 |
| 失敗したジョブ・DLQ | 失敗したジョブと DLQ の件数 | 上限以下（通常は 0） |

キューとワーカーを持たないアプリでは、下の 3 行（イメージ・滞留・失敗）を空にする。

**確かめる対象が 1 つも無ければ失敗にする。** 項目を全部空にしたテンプレートが通ると、何も確かめずに合格と記録される。
テンプレートは確かめた件数を数え、0 件なら終了コード 1 で終わる。

## 確かめる URL とバージョンを返す場所

確かめる URL・稼働版を返す URL・ワーカーの名前は、環境ごとに違う。環境の定義（`branch_strategy` の環境。#5465 が足す）を持つ
リポジトリではそこから読み、無いうちはテンプレートの先頭の配列に書く。検証環境と本番で値が違うので、環境ごとにファイルを分けるか、
環境の名前を引数で受けて配列を選ぶ。

## テンプレートのスクリプト

リポジトリの `scripts/post-deploy-check.sh` へ写し、先頭の配列を書き換える。引数は反映したコミット（省くと `HEAD`）。
`curl` と `gh` を使い、イメージと件数はコマンドの出力で比べるので、基盤（ECS・Kubernetes・SQS など）に依らない。

```bash
#!/usr/bin/env bash
# デプロイ後の確認（release-verification の references/post-deploy-checks.md のテンプレート）
# 使い方: bash scripts/post-deploy-check.sh [<反映したコミット>]
set -uo pipefail

SHA="${1:-$(git rev-parse HEAD)}"
SHORT="${SHA:0:7}"

# ---- 確かめる対象（環境ごとに書き換える。使わない配列は空にする）----
HEALTH=(    # ヘルスチェック: 200 を返す URL
  "https://stg.example.com/healthz"
)
SMOKE=(     # スモーク: "URL 期待するステータス"（未認証で叩く。3xx なら配備済み、404 なら未反映）
  "https://stg.example.com/admin/reports 302"
)
VERSION=(   # 稼働版: 本文に動いているコミットを返す URL
  "https://stg.example.com/version"
)
WORKFLOWS=( # パイプライン: このコミットで成功しているべき workflow のファイル名
  "deploy.yml"
)
IMAGES=(    # Web とワーカー: "名前 イメージを 1 行で出すコマンド"
  # "web kubectl -n stg get deploy web -o jsonpath={.spec.template.spec.containers[0].image}"
  # "worker kubectl -n stg get deploy worker -o jsonpath={.spec.template.spec.containers[0].image}"
)
COUNTS=(    # キューの滞留・失敗したジョブ・DLQ: "名前 上限 件数を出すコマンド"
  # "queue 100 aws sqs get-queue-attributes --queue-url $QUEUE_URL --attribute-names ApproximateNumberOfMessages --query Attributes.ApproximateNumberOfMessages --output text"
  # "dlq 0 aws sqs get-queue-attributes --queue-url $DLQ_URL --attribute-names ApproximateNumberOfMessages --query Attributes.ApproximateNumberOfMessages --output text"
)

checked=0
failed=0
ok() { checked=$((checked + 1)); echo "ok   $1"; }
ng() { checked=$((checked + 1)); failed=$((failed + 1)); echo "NG   $1"; }
status() { curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$1"; }

for url in "${HEALTH[@]}"; do
  code=$(status "$url")
  if [ "$code" = 200 ]; then ok "health $url"; else ng "health $url → $code"; fi
done
for row in "${SMOKE[@]}"; do
  read -r url want <<<"$row"
  code=$(status "$url")
  if [ "$code" = "$want" ]; then ok "smoke $url → $code"
  elif [ "$code" = 404 ]; then ng "smoke $url → 404（未反映）"
  else ng "smoke $url → $code（期待 $want）"; fi
done
for url in "${VERSION[@]}"; do
  body=$(curl -fsS --max-time 10 "$url" 2>/dev/null)
  if [[ "$body" == *"$SHORT"* ]]; then ok "version $url"; else ng "version $url が $SHORT を返さない"; fi
done
for wf in "${WORKFLOWS[@]}"; do
  got=$(gh run list --workflow "$wf" --commit "$SHA" --json conclusion --jq '.[0].conclusion // "none"' 2>/dev/null || echo error)
  if [ "$got" = success ]; then ok "workflow $wf"; else ng "workflow $wf → $got"; fi
done
for row in "${IMAGES[@]}"; do
  read -r name cmd <<<"$row"
  image=$(bash -c "$cmd" 2>/dev/null)
  if [[ "$image" == *"$SHORT"* ]]; then ok "image $name $image"; else ng "image $name → ${image:-取れない}（$SHORT でない）"; fi
done
for row in "${COUNTS[@]}"; do
  read -r name max cmd <<<"$row"
  n=$(bash -c "$cmd" 2>/dev/null)
  if [[ "$n" =~ ^[0-9]+$ ]] && [ "$n" -le "$max" ]; then ok "count $name $n"; else ng "count $name → ${n:-取れない}（上限 $max）"; fi
done

if [ "$checked" -eq 0 ]; then
  echo "NG   確かめる対象が 0 件"
  exit 1
fi
echo "確かめた $checked 件 / 失敗 $failed 件"
[ "$failed" -eq 0 ]
```

## 手で確かめるとき

スクリプトを置かないリポジトリでも、同じ項目を同じ順で確かめ、結果を記録の表へ 1 項目 1 行で載せる。

1. ヘルスチェックの URL を `curl -s -o /dev/null -w '%{http_code}' <URL>` で叩き、200 かを見る
2. 未認証で画面のパスを同じ形で叩く。3xx（ログインへのリダイレクト）なら配備済み、404 なら未反映である
3. 稼働版を返す URL の本文に、反映したコミットが入っているかを見る
4. `gh run list --workflow <deploy の workflow> --commit <コミット>` で、このコミットの実行が成功したかを見る
5. キューとワーカーを持つアプリでは、Web とワーカーのイメージのタグ、キューの滞留、失敗したジョブと DLQ の件数を基盤の
   コマンドで読む
6. 1 項目も確かめられなければ、合格と書かず不合格にする

## `pace.json` の `auto.verify` から呼ぶ

進め方 `auto`（`fast` も同じ）で導入の確認を打つコマンドは、`.ndf/pace.json` の `<進め方>.verify` に書く。
サービスのリポジトリでは、写したテンプレートを指す。

```json
{
  "version": 1,
  "auto": {"verify": "bash scripts/post-deploy-check.sh"},
  "fast": {"verify": "bash scripts/post-deploy-check.sh"}
}
```

終了コードが 0 でなければ導入の確認は通らず、リリース後テストは不合格になる。確かめる対象が 0 件のテンプレートも通らない。
