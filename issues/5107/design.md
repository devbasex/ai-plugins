# リリースのコマンド: GitHub が認証を断ったとき、GitHub の誤りとして止まり、確かめる token が分かる（#5107）

これまで、リリースのコマンド（`ndf release-steps`）の承認確認（`approval-check`）は、GitHub の API が 401（認証を断った）を返すと止まっていた。そのとき、止まりの種類を「不明」（`unknown`）にし、API の応答だけを載せていた（[要求仕様](requirements.md) ）。この設計では、GitHub が認証を断ったか権限が足りないと答えたときは、`release-steps` のどのサブコマンドでも止まりの種類を GitHub の誤り（`github`）にする。あわせて、確かめる token を理由の文で示すようにする。この設計では、GitHub の誤りで止まったときの理由の文を、権限の不足に限らず、GitHub の応答の本文を載せずに作る。載せるのは、HTTP の状態か決まった GraphQL の誤りの種類と、決まった案内の文だけである。この設計では、CI で使う token の出所を NDF に書かない。代わりに、`GH_TOKEN` を割り当てるステップごとに、ワークフローが出所を宣言するようにする。宣言した出所は、決まった形に合うときだけ示す。権限の不足でない誤りの止まりの種類の分け方・CI の失敗の判定・再試行の目安・止まった後の引き継ぎは変わらない。採らなかった範囲の取り方は決定の記録に、外部の調査を省いた理由は末尾にある。

## 今の姿

要求仕様書（[issue-5107-requirements.md](requirements.md) 。要求の正）は、2026-12-01 から 12-02 の失敗の経過を示している。秘密 `NDF_RELEASE_TOKEN` の更新の後に成功へ戻った時系列も示す（当時どの token が使われたかは推定である）。この文書は、止まりの種類を決める箇所と、その範囲の取り方だけを書く。

```mermaid
graph TD
    A[release-steps の<br/>サブコマンド] -->|GitHubError| B[_stopped_of]
    B --> C{assemble か notes}
    C -->|はい| D[github]
    C -->|いいえ| E{再試行の目安が<br/>あるか}
    E -->|はい| F[infra_wait]
    E -->|いいえ| G[unknown]
```

- `release-steps` のすべてのサブコマンドは、GitHub の誤り（`GitHubError`）を `_stopped_of` で止まりの結果にする。`_stopped_of` は [release/cli.py](../../plugins/ndf/src/ndf/domains/release/cli.py) にある。止まりの種類を `github` にするのは、`assemble` と `notes` の 2 つだけである。ほかのサブコマンドは、再試行の目安（`retry_after`）が無ければ `unknown` になる
- 結果の約束は、止まりの種類ごとに、終了コードと回し先を決めている。回し先とは、止まった後に打ち直すか人に問うかを決める相手で、`conductor`（工程を進める AI）か `human`（人）である。`github` は GitHub の API の誤りを表す種類である。`unknown` は種類を決められない場合である。`github` の定義は [causes/github.json](../../plugins/ndf/contracts/causes/github.json) にある。`unknown` の定義は [causes/unknown.json](../../plugins/ndf/contracts/causes/unknown.json) にある。どちらも終了コードは `failed`、回し先は `conductor` で同じである
- GitHub の誤りを 3 つに分ける関数 `failure_kind` が、すでにある。置き場所は [github_queue.py](../../plugins/ndf/src/ndf/adapters/github_queue.py) である。3 つは「実行し直せば通る」「権限が足りない」「ほか」である。上限による 403 は、先に「実行し直せば通る」に分けられる。権限が足りないと見分けるのは、HTTP の状態が 401・403 のときと、GraphQL の誤りの種類が `FORBIDDEN`・`INSUFFICIENT_SCOPES` のときである。マージの後処理も、これを使って権限の不足を見分けている。後処理は [land_outcome.py](../../plugins/ndf/src/ndf/domains/release/land_outcome.py) の `sync_stop` である
- GitHub の誤り（`GitHubError`）は [github_limits.py](../../plugins/ndf/src/ndf/adapters/github_limits.py) にある。HTTP の状態（`status`）、GraphQL の誤りの種類（`types`）、誤りの文を持つ。GraphQL の誤りは HTTP 200 で返るので、`status` は 0 である。誤りの文には、REST の応答の本文や GraphQL の `message` がそのまま入る
- GitHub の API へ渡す token は、環境変数 `GH_TOKEN`・`GITHUB_TOKEN` か `gh auth token` の値である。この決まりは [github.py](../../plugins/ndf/src/ndf/adapters/github.py) の冒頭の説明にある。値はログにも結果にも出さない

ai-plugins の CI と、NDF が配るほかのリポジトリ向けのワークフローは、ジョブによって `GH_TOKEN` に入れる token が違う。配るワークフローは、秘密を `release_token` という名前で受ける。呼び出し側のワークフローが、自分の秘密を任意の名前で割り当てる。

| ワークフロー | ジョブ・ステップ | `GH_TOKEN` に入れる token |
| --- | --- | --- |
| ai-plugins の CI（[release-cd.yml](../../.github/workflows/release-cd.yml) ） | 承認確認（`approval-check`）・組み立て（`assemble`）・マージ（`merge`）のジョブ | 秘密 `NDF_RELEASE_TOKEN`。秘密が無いときだけ `github.token` |
| 同上 | 公開（`publish`）のジョブ | `github.token` だけ |
| NDF が配るワークフロー（[ndf-release-reusable.yml](../../.github/workflows/ndf-release-reusable.yml) ） | 組み立てと公開のステップ | `release_token`。無いときに `github.token` |
| 同上 | マージのステップ | `release_token` だけ |

- リリース記録を書く処理とマージする処理の案内の文は、秘密の名前 `secrets.NDF_RELEASE_TOKEN` を文字列で書いている。記録を書く処理の文は [record.py](../../plugins/ndf/src/ndf/domains/release/record.py) の `require_trusted_writer` にある。マージする処理の文は [land.py](../../plugins/ndf/src/ndf/domains/release/land.py) にある。配布したワークフローを使うリポジトリには、この名前の秘密が無い
- CI の承認確認のジョブは、止まりの種類が `not_applicable` のときだけ成功で終え、ほかの止まりは終了コードのまま失敗で終える。`unknown` と `github` を区別していない
- **根本原因**: `_stopped_of` が、GitHub の誤りの種類を、誤りの中身ではなくサブコマンドの名前で決めている。認証を断られた誤りも、`assemble`・`notes` 以外では「種類を決められない」になる
- これまで、`_stopped_of` はどの GitHub の誤りでも、理由の文に誤りの文（`str(exc)`）をそのまま載せていた。誤りの文には、REST の応答の本文や GraphQL の `message` が入る。権限の不足でない誤りも同じで、たとえば二次レート制限の誤り（`github_limits.graphql_failure`）も `message` を含む
- 同じ形の箇所: `_stopped_of` を通る `release-steps` の 21 のサブコマンドのうち、`assemble`・`notes` を除く 19 が同じ止まり方をする。マージの後処理の `sync_stop` は、この形に当たらない。権限の不足をすでに見分けて、`precondition` で止まるためである

## 文脈と制約

- 認証が断られたときに、`github.token` へ自動で切り替えない。切り替えると、承認の記録を書いた人の権限を読めない。そのため、誤って「承認の記録が無い」と判定する（[#3803](https://github.com/devbasex/ai-plugins/issues/3803) ）
- 秘密・token の権限・ワークフローの権限の設定は変えない（要求仕様の「含まない」と「境界」）
- 401 で止まったときは、今と同じく PR に承認の状態（commit status `ndf/release-approval`）を付けない。ジョブは失敗で終える（受け入れ条件 4）。終了コードは今と同じ `failed` のままにする
- token の値を、結果の JSON・ジョブの記録・PR のコメントに出さない（要求仕様の「非機能の条件」）

## 解き方の全体像

```mermaid
graph TD
    A[release-steps の<br/>サブコマンド] -->|GitHubError| B[_stopped_of]
    B --> C{failure_kind が<br/>権限の不足か}
    C -->|はい| D[github と、確かめる<br/>token の案内]
    C -->|いいえ| E[今と同じ分け方]
```

- この設計では、`_stopped_of` は、GitHub の誤りを受けたら先に `failure_kind` で権限の不足（401・403・権限の範囲の不足）かを見る。当たれば、サブコマンドによらず止まりの種類を `github` にする
- この設計では、そのときの理由の文を、決まった案内の文と、`GitHubError` の構造化された値だけで作る。GitHub が認証を断ったか権限が足りないと答えたこと、その印（HTTP の状態か決まった GraphQL の誤りの種類。決定 3）、確かめる token の出所（決定 2）である。GitHub の応答の本文は載せない（決定 3）
- この設計では、CI で使う token の出所は、`GH_TOKEN` を割り当てる各ステップが同じステップの環境変数 `NDF_TOKEN_SOURCE` に宣言する。NDF は、その値が決まった形に合うときだけ理由の文に載せる。決まった形とは、`secrets.<秘密の名前>` か `github.token` を `||` でつないだものである。合わなければ、値を載せずに決まった案内に戻す。NDF のコードには秘密の名前を書かない。記録を書く処理とマージする処理の案内の文も、同じ関数で作る（決定 2）
- この設計でも、権限の不足でない GitHub の誤りの止まりの種類は、これまでと同じ分け方のままにする。`assemble`・`notes` は `github`、再試行の目安があれば `infra_wait`、ほかは `unknown` である。再試行の目安（`retry_after`）も結果に残す。理由の文だけは、権限の不足と同じく応答の本文を載せない形に変える（決定 3）
- この設計でも、終了コードと回し先は `unknown` と `github` で同じである。CI のジョブが失敗で終えること、承認の状態を付けないこと、再試行しないこと、止まった後に conductor へ引き継ぐことは変わらない。この設計で変わるのは、結果の止まりの種類と理由の文と、ワークフローの宣言である。権限の不足では止まりの種類が `github` になり、確かめる token が理由の文に出る。GitHub の誤りで止まったときは、権限の不足に限らず、理由の文から応答の本文が無くなる。ワークフローには、`GH_TOKEN` を割り当てるステップごとに `NDF_TOKEN_SOURCE` の宣言を足す

## 入出力のコントラクト

| 項目 | 内容 |
| --- | --- |
| 名前 | `ndf release-steps <サブコマンド>`（`_stopped_of` を通るすべてと、GitHub の誤りを理由の文に変えるマージの後処理・リリース記録・完了記録の経路） |
| 入力 | 変わらない |
| 出力 | GitHub が権限の不足を返したときは、どのサブコマンドでも、結果の `cause.kind` が `github` になり、`summary` が「GitHub が token を受け付けないか、権限が足りないと答えた（<印>）。コマンドに渡した token（環境変数 GH_TOKEN・GITHUB_TOKEN か gh auth token）を確かめる。<CI の案内>」の形になる。権限の不足でない GitHub の誤りは、`cause.kind` と `retry_after` をこれまでの分け方で決める（例: `assemble` が 404 で止まると `github`、`approval-check` が 404 で止まると `unknown`、上限の待ちの目安があれば `infra_wait`）。そのときの `summary` は「GitHub の誤りで止まった（<操作>・<印>）」の形にし、上限の待ちなら「<秒> 秒待って打ち直す」を足す。権限の不足の文にも <操作> を添える。<操作> と <印> と <CI の案内> は下の表のとおり。マージの後処理（`land_outcome.sync_stop`）とリリース記録・完了記録の失敗（`land.py`）も、GitHub の誤りを理由の文に入れるときは同じ <操作> と <印> を使い、これまでの止まりの種類と再試行の目安は変えない。どの場合も GitHub の応答の本文は載せない |
| 失敗の形 | 終了コードは今と同じ `failed`。GitHub の誤りでない止まりは変わらない |
| 互換性 | 結果の `cause.kind` で `unknown` と `github` を分けて扱う呼び出し側は無い。2026-12-07 に `grep -rn '"github"' plugins/ndf/src plugins/ndf/contracts/templates` と `release-cd.yml` の `cause.kind` の読み方を見て、`not_applicable` 以外を区別していないことを確かめた |

<操作> は、NDF のコードが決めた値である。要求を送る所（[github.py](../../plugins/ndf/src/ndf/adapters/github.py) ）が、`GitHubError` に新しく持たせる。値は次のとおりにする。

| 要求 | <操作> |
| --- | --- |
| REST | メソッドとパスのひな形（例: `GET /repos/{owner}/{repo}/pulls/{number}`） |
| GraphQL | `GraphQL query` か `GraphQL mutation`（照会に名前があれば添える） |

応答から作らないので、本文は入らない。要求を送る前に NDF が作った誤りでは、<操作> を別に載せず、その誤りの決まった文を 1 回だけ載せる（下の <印> の表の 1 行目）。

<印> は、`GitHubError` の値で次のように決める。上の行から順に見て、最初に当たった行を使う。GraphQL の誤りの種類は、NDF が決めた種類（`FORBIDDEN`・`INSUFFICIENT_SCOPES`・`NOT_FOUND`・`RATE_LIMITED`）だけを載せる。応答に入っていたほかの種類は載せない。

| 場合 | 見分けに使う値 | <印> |
| --- | --- | --- |
| NDF が応答を受けずに作った誤り（token が無い・ページの上限・書き込みの順番待ちが予算に収まらない `busy_failure` など） | 応答を含まない文の欄（下の決定 3）がある | その決まった文（例: `書き込みの順番の待ち（12.0 秒）が予算に収まらない`） |
| GitHub の二次レート制限（REST と GraphQL のどちらも） | `secondary` が真 | `GitHub の二次レート制限（<スロット>）`（`quota` の `rest` か `graphql`） |
| REST か GraphQL の HTTP が誤りの状態を返した | `status` が 0 でない | `HTTP <状態>`（例: `HTTP 401`） |
| GraphQL が HTTP 200 で誤りを返した | `status` が 0、`types` が空でない | `GraphQL の誤り <決まった種類>`（例: `GraphQL の誤り FORBIDDEN`。決まった種類が複数あれば読点でつなぐ。1 つも無ければ `GraphQL の誤り（決まった種類でない）`） |
| 要求が GitHub へ届かなかった | `unreached` が真 | `GitHub へ届かなかった` |
| 上のどれでもない（種類の付いていない GraphQL の誤りなど） | — | `GitHub の誤り（応答の本文は載せない）` |

<CI の案内> は、環境変数 `NDF_TOKEN_SOURCE` で次のように決める。値の形は、`secrets.<秘密の名前>` か `github.token` を ` || ` でつないだものとする。秘密の名前は英数字と `_` だけとする（GitHub の秘密の名前の規則）。形に合っても、このプロセスが受けた token（環境変数 `GH_TOKEN`・`GITHUB_TOKEN` の値）が値の中にそのまま含まれていれば、値を載せない。形に合わないときと同じに扱う。秘密の値は見た目で宣言と区別できないことがあるためである

| 場合 | <CI の案内> |
| --- | --- |
| `NDF_TOKEN_SOURCE` が決まった形に合う（CI のステップが宣言した） | `CI ではこのステップの <出所> を確かめる`。<出所> は `||` を「（無ければ …）」に読み替えた文（例: 値が `secrets.NDF_RELEASE_TOKEN || github.token` なら `secrets.NDF_RELEASE_TOKEN（無ければ github.token）`） |
| あるが、決まった形に合わない | `CI では、このステップが GH_TOKEN に割り当てた token を確かめる（NDF_TOKEN_SOURCE の値は決まった形でないので載せない）` |
| 無い（手元で打った） | `CI では、ワークフローが GH_TOKEN に割り当てた秘密を確かめる` |

記録を書く処理とマージする処理の案内（書き手が信用されずに止まったとき）では、<出所> から `github.token` を外す。この 2 つは、書き手が write 以上の利用者の token を必要とし、`github.token` では通らないためである。外した後の案内は次のとおりに書く。

| 外した後 | 案内 |
| --- | --- |
| 秘密が残る | `CI では <秘密> を確かめる（github.token は書き手として信用されない）` |
| 秘密が残らない | `CI では、GH_TOKEN に利用者の token の秘密を割り当てる（github.token は書き手として信用されない）` |

## 非機能の実現方式

| 大項目 | 条件 | 実現の仕方 |
| --- | --- | --- |
| 運用・保守性 | 認証が断られたとき、ジョブの記録だけで、更新する秘密の名前まで分かる | 理由の文に、確かめる token の出所と、そのステップが `NDF_TOKEN_SOURCE` に宣言した出所を書く。ai-plugins の `release-cd.yml` と配布する `ndf-release-reusable.yml` は、`GH_TOKEN` を割り当てるステップごとに、同じステップの `env` で出所を宣言する。ジョブは結果 JSON をそのまま記録へ出す（今と同じ） |
| セキュリティ | token の値を結果の JSON・ジョブの記録・PR のコメントに出さない | GitHub の誤りで止まったときの理由の文は、権限の不足に限らず、決まった案内の文・HTTP の状態・決まった GraphQL の誤りの種類・形を確かめた `NDF_TOKEN_SOURCE` の値だけで作る。token の値と、GitHub の応答の本文（REST の本文・GraphQL の `message`・決まっていない GraphQL の誤りの種類）は載せない。`NDF_TOKEN_SOURCE` が決まった形に合わなければ、その値も載せない。偽の token の値を、環境変数・GitHub の偽物の応答の本文・未知の GraphQL の誤りの種類・`NDF_TOKEN_SOURCE` に入れ、結果 JSON と標準出力に現れないことをテストで確かめる |

## 決定の記録

### 決定 1: 認証の失敗を GitHub の誤りとして扱えるよう、止まりの種類を誤りの中身で決め、範囲を `release-steps` のすべてのサブコマンドにする

- 質問: 権限の不足を `github` にするのを、承認確認だけにするか、`release-steps` のほかのサブコマンドにも当てるか（要求仕様の「含む」の 2 つ目）
- 選んだ案: `_stopped_of` の中で、サブコマンドの名前を見る前に `failure_kind` で権限の不足を見分ける。当たれば、どのサブコマンドでも `github` にする。権限の不足の見分けは、マージの後処理と同じ `failure_kind` を使う
- 理由: 根本原因は、種類をサブコマンドの名前で決めていることにある。同じ止まり方をするサブコマンドが 19 ある。token が切れれば、承認確認だけでなく、同じ token を使うほかのサブコマンドも同じ 401 で止まる。誤りの中身で決めれば、1 か所の変更で全部が同じ表示になる。権限の不足の見分けはすでに `failure_kind` にあり、新しい分け方を作らずに済む
- 採らなかった案: 承認確認（`approval-check`）だけを `github` にする（ほかのサブコマンドは、同じ 401 で「不明」のまま残る。名前で決める形も残る）
- 採らなかった案: 権限の不足を、マージの後処理と同じ `precondition` にする（要求仕様は GitHub の誤りの種類を求めている。`precondition` は回し先が `human` で、終了コードも `failed` から `precondition` に変わる。token を更新すれば実行し直せる誤りでも、`release-steps` を起動した工程（リリースの工程を進める conductor など）が人へ問うことになる）
- 採らなかった案: 認証の失敗の専用の種類を結果の約束に足す（回し先と終了コードが `github` と同じで、呼び出し側に分けて扱う所が無い。種類の数だけが増える）
- 代償: 権限の不足でない GitHub の誤り（404 など）は、`assemble`・`notes` 以外では今と同じく `unknown` のまま残る
- 根拠: Value 7「不具合は、現象が出た場所ではなく根本原因の場所で直され、形を変えて戻ってこない」・Value 11「重複と冗長が無い」（MVV バージョン 11）

### 決定 2: どのリポジトリでも更新する秘密を 1 回で判断できるよう、秘密の名前はワークフローの宣言から受け、案内の文を 1 つの関数で作る

- 質問: 確かめる認証を、理由の文でどこまで具体的に示し、CI の秘密の名前をどこから得るか
- 選んだ案: 次のとおりにする
  - token の出所（`GH_TOKEN`・`GITHUB_TOKEN` か `gh auth token`）は、NDF の受け口なので名前で書く
  - CI の秘密の名前は、NDF のコードに書かない。`GH_TOKEN` を割り当てる各ステップが、同じステップの `env` で、割り当てた式と同じ出所を環境変数 `NDF_TOKEN_SOURCE` に文字列で宣言する。値は `secrets.<秘密の名前>` か `github.token` を ` || ` でつないだ形だけで、秘密の値は入れない（`${{ }}` で囲まない）。宣言は次のとおりである

    | ワークフロー | ジョブのステップ | `NDF_TOKEN_SOURCE` |
    | --- | --- | --- |
    | `release-cd.yml` | `approval-check`・`assemble`・`merge` のジョブのステップ（承認確認・組み立て・キューへ入れて記録を書くステップ） | `secrets.NDF_RELEASE_TOKEN \|\| github.token` |
    | `release-cd.yml` | `publish` のジョブのステップ（本番ブランチにあるかの確かめと、タグと GitHub Release の公開） | `github.token` |
    | `ndf-release-reusable.yml` | `assemble` と `publish` のジョブのステップ（組み立て・本番ブランチにあるかの確かめ・公開） | `secrets.release_token \|\| github.token` |
    | `ndf-release-reusable.yml` | `merge` のジョブのステップ（マージ `Merge the release pull request` とリリース記録 `Record the release`） | `secrets.release_token` |

    - どちらのワークフローも、`GH_TOKEN` を割り当てるステップを足すときは、同じステップに宣言を足す
  - 案内の文を作る関数（`token_hint`）を 1 つ置く。置く所は、token の出所を持つ [adapters/github.py](../../plugins/ndf/src/ndf/adapters/github.py) である（`github.py` は行数の上限に近いので、関数の本体は新設の `adapters/github_report.py` に置き、`github.py` が同じ名前で取り込む。詳細設計のモジュールマップ）。関数は `NDF_TOKEN_SOURCE` の値を決まった形と照らし、合うときだけ出所の文に読み替えて載せる。無いか形に合わなければ、値を載せない決まった案内にする（「入出力のコントラクト」の表）。書き手として信用される token が必要な案内のために、出所から `github.token` を外す指定を受ける
  - 次の 3 つの文は、どれもこの関数の文を使う。新しい理由の文（`release/cli.py`）と、既存の 2 つの案内の文である。既存の案内は、リリース記録を書く処理（`record.py` の `require_trusted_writer`）とマージする処理（`land.py`）にある。既存の 2 つの案内は、これまでどおり「write 以上の権限を持つ利用者の token で書く」を残す。秘密の名前の部分だけを、この関数の文（`github.token` を外す指定つき）に替える。`secrets.NDF_RELEASE_TOKEN` の文字列をコードから無くす
- 理由: 2026-12-02 には、原因が CI の秘密だと分かるまでに、関係の無い AI の CLI のログインを確かめ直した。秘密の名前まで書けば、ジョブの記録だけで更新する秘密が分かる。ただし `NDF_RELEASE_TOKEN` は ai-plugins の `release-cd.yml` だけの名前である。配布したワークフローを使うリポジトリには無い。名前をワークフローの宣言から受ければ、どのリポジトリでも、実際に割り当てた秘密の名前が出る。宣言を `GH_TOKEN` と同じステップに置くのは、ジョブによって割り当てる token が違うためである（`publish` は `github.token` だけを使う）。ワークフローの全体に 1 つ置くと、公開に失敗した利用者に使っていない秘密を確かめさせる。値の形を確かめるのは、呼び出し側が秘密の名前の代わりに `${{ secrets.X }}` と書いて秘密の値を入れても、その値を結果に出さないためである。秘密の値は `secrets.` で始まらないので、形に合わず載らない。既存の 2 つの案内も同じ関数に寄せれば、秘密の名前を変えたときに直すのはワークフローの宣言だけになる
- 採らなかった案: 「認証が断られた」とだけ書く（どの token か分からず、2026-12-02 と同じ確かめ直しが残る）
- 採らなかった案: 秘密の名前 `NDF_RELEASE_TOKEN` を release のモジュールの定数として書く（ai-plugins の流儀を使う側のプロジェクトに持ち込む。配布したワークフローを使う利用者は、自分のワークフローに無い秘密を探すことになる）
- 採らなかった案: NDF が実行時にワークフローのファイルを読んで、`GH_TOKEN` に割り当てた式を探す（どのワークフローのどのステップから呼ばれたかを NDF は知らない。読む処理が増える）
- 採らなかった案: ワークフローの全体の `env` に 1 つだけ宣言する（`publish` のように別の token を使うジョブで、使っていない秘密を案内する）
- 採らなかった案: `NDF_TOKEN_SOURCE` の値を形を確かめずにそのまま載せる（名前の代わりに秘密の値を割り当てる取り違えがあると、値が結果とジョブの記録に出る）
- 採らなかった案: 宣言をワークフローのファイルや別の入力から、秘密の値と混ざらない経路で受ける（どのステップから呼ばれたかを NDF は知らず、読む処理が増える。上の「実行時にワークフローを読む」案と同じ理由で採らない）
- 代償: `ndf-release-reusable.yml` を使うリポジトリでは、呼び出し側が割り当てた秘密の名前までは出ない。`release_token` に割り当てた秘密と案内する。手元で打った利用者には、CI の秘密の名前の代わりに、ワークフローの割り当てを確かめる案内が出る。ステップの宣言と実際の割り当てがずれると、案内もずれる。`GH_TOKEN` に割り当てたものとは別の秘密を誤って宣言に展開し、その値が宣言の形に合っていた場合がある。そのときは、受けた token との照合では見分けられず、値が結果に載る。GitHub Actions は登録した秘密の値をジョブの記録で伏せるが、結果 JSON をほかへ写すときは伏せられない。ワークフローの宣言は `GH_TOKEN` の行の隣に置くので、片方だけを直すずれは差分のレビューで見つける
- 根拠: Value 1「AI が決められないことは、理由と根拠を添えて人へ戻ってくる」・Value 4「ai-plugins の流儀を、使う側のプロジェクトに持ち込まない」・Value 11「同じ規則・定数・処理は 1 か所にまとまり」（MVV バージョン 11）

### 決定 3: 認証情報を結果に出さないよう、GitHub の誤りの理由の文から応答の本文を外し、構造化された値で印を示す

- 質問: GitHub の誤りで止まったときの理由の文に、GitHub の応答の何を載せるか
- 選んだ案: `release-steps` が GitHub の誤りから作る理由の文には、権限の不足に限らず、応答の本文を載せない。理由の文を作る経路は、`_stopped_of` とマージの後処理・リリース記録・完了記録である。応答の本文とは、`GitHubError` の文（REST の応答の本文や GraphQL の `message`）である。理由の文は、止まりの種類ごとの決まった文と <操作>・<印>（「入出力のコントラクト」の表）で作る。あわせて次のことを決める
  - GraphQL の誤りの種類は、`types` の値をそのまま載せない。NDF が決めた種類の一覧（`FORBIDDEN`・`INSUFFICIENT_SCOPES`・`NOT_FOUND`・`RATE_LIMITED`）にあるものだけを載せる。`types` は応答の `errors[].type` の文字列をそのまま持つので、一覧の外の文字列は応答の本文と同じに扱う
  - 応答を受けずに NDF 自身が作る誤りがある（token が無い・ページの上限・書き込みの順番待ちが予算に収まらないなど）。このために、`GitHubError` に応答を含まない文の欄を新しく持たせ、誤りを作る所でそこへ決まった文を書く。理由の文はこの欄だけを載せる。これまでの誤りの文（`str(exc)`）は、どの経路でも理由の文に載せない
  - 止まりの種類（`github`・`infra_wait`・`unknown`）と再試行の目安（`retry_after`）は、これまでどおり `GitHubError` の構造化された値から決める。その値は `retry_after`・`status`・`types` である。応答の本文は使わない
  - 理由の文には、どの API を呼んで断られたかを <操作>（NDF のコードが決めたメソッドとパスのひな形か GraphQL の種類）で載せる
  - 分ける処理（`failure_kind`、マージの後処理の `NOTHING_TO_SYNC_TEXT` の見分けなど）は、これまでどおり `GitHubError` の中身を内部で使ってよい。結果に載せる文だけを、共通の整形の関数（`github_reason`。[adapters/github.py](../../plugins/ndf/src/ndf/adapters/github.py) の名前で呼ぶ。本体は `token_hint` と同じく `adapters/github_report.py` に置く）で作る。`GitHubError` を受けて別の例外や結果の文へ包み直すすべての所は、包み直す時点でこの関数を使う。`str(exc)` と `{exc}` は入れない。2026-12-07 に `release` の経路で見つけた所は次のとおりである。実装の始めに、`GitHubError` を受ける `except` 節を `grep` で洗い直し、漏れがあれば同じ形で直す
    - `_stopped_of`（`release/cli.py`）
    - `land_outcome.sync_stop` と、キューの項目を外さなかったときの文（`land_outcome.py`）
    - `land.py` のリリース記録と完了記録の失敗（`record_error` と `detail`）
    - `assemble.py` の PR を作った後の照会の失敗を包む `BodyUnwritten`
    - `record_unversioned.py` の照会の失敗を包む `RecordError`
    - `record_unversioned.py` で、コメントを消せなかったときに CLI へそのまま返る `CommentLeft`。`GitHubError` の子なので、その文も `github_reason` で作る
- 理由: 応答の本文は GitHub が返す文で、NDF はその中身を決められない。伏せ字の処理を足しても、どの形の認証情報が入るかを列挙しきれない。権限の不足だけ本文を外しても、同じ漏れが残る。二次レート制限の誤り（`github_limits.graphql_failure`）のように、ほかの誤りの文も `message` を含むためである。構造化された値と決まった文だけで作れば、本文に何が入っても結果に出ない。HTTP 200 の GraphQL の誤りで `status` を出すと「HTTP 0」と出て、実際の拒否理由が分からないので、種類で示す
- 採らなかった案: 応答の本文を載せ、token の値と同じ文字列を伏せる（環境変数の値は伏せられるが、`gh auth token` の値や、本文に入る別の形の認証情報までは伏せきれない）
- 採らなかった案: 一律に `exc.status` を出す（GraphQL の権限の不足で「HTTP 0」と出る）
- 採らなかった案: 権限の不足の理由の文だけ本文を外し、ほかの誤りはこれまでどおり本文を載せる（権限の不足でない誤りの本文に認証情報が入ると、結果とジョブの記録に出る）
- 代償: GitHub が返した説明（422 の検証の誤りの文など）は、理由の文から分からなくなる。止まったサブコマンドの名前・<操作>・HTTP の状態・決まった GraphQL の誤りの種類は結果に残る。説明が必要な人は、<操作> が読み取り（`GET` か `GraphQL query`）のときだけ、同じ照会を `gh api` で打って GitHub の応答を直接確かめる。書き込みの操作（`POST`・`PATCH`・`PUT`・`DELETE`・`GraphQL mutation`）と、`publish` などのサブコマンドを手元で打ち直して調べることはしない。打ち直すと、CD の外でタグや GitHub Release を作りうる（P3）
- 根拠: Value 7「人を害する・秘密・利用者のデータ・戻せない操作に関わる指摘は、効率に寄与しなくても直される」（MVV バージョン 11）。応答の本文を載せると、共通原則 C1「秘密（トークン・キー・認証情報）に触れる」に当たる値を結果に出しうる

## 影響と危険

- **働く範囲**: NDF を入れたすべてのリポジトリの `ndf release-steps`。ワークフローでは、`release-cd.yml` と配布する `ndf-release-reusable.yml` に宣言を足す。`GH_TOKEN` を割り当てる各ステップの `env` に、`NDF_TOKEN_SOURCE` を 1 行ずつ足すだけである。token の選び方と権限は変えない
- **プロジェクトごとに違うもの**: CI の秘密の名前。ステップの宣言（`NDF_TOKEN_SOURCE`）から受ける。宣言が無いか決まった形に合わなければ、名前を出さない案内になる
- **当たるモード**: リリースの承認確認・組み立て・マージなど、`release-steps` を打つすべての場面
- 壊れうる箇所: 権限の不足で `unknown` を期待しているテストがあれば、期待値を直す。終了コードは変わらないので、ワークフローの判定は変わらない
- 壊れうる箇所: マージの後処理と記録の経路の理由の文から、応答の本文が無くなる。`land_outcome.sync_stop` と `land.py` の文を期待するテストは、<操作> と <印> を確かめる形に直す。内部の見分け（`NOTHING_TO_SYNC_TEXT` など）は変えない
- 壊れうる箇所: マージする処理の案内に `NDF_RELEASE_TOKEN` を期待するテストが `test_release_approval.py` にある。このテストは、`NDF_TOKEN_SOURCE` の値が案内に出ることを確かめる形に直す
- 壊れうる箇所: `release-steps` が GitHub の誤りで止まったときの理由の文から、権限の不足に限らず応答の本文が無くなる。本文の文字列を期待しているテスト（`assemble`・`notes` の `github` の止まりを含む）があれば、印（`HTTP 404` など）を確かめる形に直す
- 壊れうる箇所: `GitHubError` を作る所のうち、応答を受けずに NDF が誤りを作る所は、応答を含まない文の欄へ決まった文を書くように直す。その所は [github_limits.py](../../plugins/ndf/src/ndf/adapters/github_limits.py) と [github.py](../../plugins/ndf/src/ndf/adapters/github.py) にある。書かない所は、理由の文が印だけになる
- token がどこにも無いときの誤り（「GitHub の認証が無い（GH_TOKEN も gh auth token も無い）」。HTTP の状態が 0）は、`failure_kind` で権限の不足に当たらず、止まりの種類はこれまでと同じ分け方のままである。この文は NDF が作る決まった文なので、応答を含まない文の欄に書き、理由の文に載せる

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | PR を読む GitHub の偽物が 401 を返すと、`release-steps approval-check` の `cause.kind` が `github` になる。ほかのサブコマンド（例: `present`）でも 401 なら `github` になる | 権限の不足の見分けを外すと `unknown` になって落ちる |
| 2 | 受け入れ条件 1 の `summary` が、`HTTP 401` と、確かめる token の出所（`GH_TOKEN`）を含む。`NDF_TOKEN_SOURCE` に `secrets.NDF_RELEASE_TOKEN \|\| github.token` を入れて打つと、`secrets.NDF_RELEASE_TOKEN（無ければ github.token）` を含む。入れずに打つと、ワークフローの割り当てを確かめる案内を含む | 理由の文から token の案内を外すか、秘密の名前をコードの文字列で書くと落ちる |
| 3 | 偽の token の値を `GH_TOKEN` に入れ、GitHub の偽物が 401 の応答の本文（REST）と GraphQL の `message` の両方にその値を入れて返すと、結果 JSON と標準出力のどちらにもその値が現れない | 理由の文に応答の本文か環境変数の値を入れるように壊すと落ちる |
| 3（宣言の取り違え） | `NDF_TOKEN_SOURCE` に偽の秘密の値（`secrets.` で始まらない文字列）を入れて 401 で止めると、`summary` にその値が現れず、形に合わないときの決まった案内を含む。宣言と同じ形の偽の秘密（`secrets.FAKE_VALUE_123` のような文字列）を `GH_TOKEN` と `NDF_TOKEN_SOURCE` の両方に入れても、`summary` にその値が現れない | 宣言の値を形だけで確かめて載せると落ちる |
| 3（権限の不足でない誤り） | GitHub の偽物が、偽の秘密を `message` に含む二次レート制限の誤りと、偽の秘密を本文に含む 404 を返すと、どちらの `summary` にもその値が現れない。二次レート制限は今と同じく `infra_wait` で `retry_after` を持ち、`assemble` の 404 は今と同じく `github` になる | 権限の不足でない誤りの理由の文に誤りの文を載せるか、分け方を本文から決めると落ちる |
| 決定 3（マージの後処理と記録） | マージの後処理（`land_outcome.sync_stop`）と、リリース記録・完了記録を書く処理が、偽の秘密を本文に含む GitHub の誤りを受けると、`release-steps merge` の結果 JSON と標準出力にその値が現れず、<操作> と <印> を含む。止まりの種類と `retry_after` はこれまでと同じである | どれか 1 つの経路で `str(exc)` を結果へ入れると落ちる |
| 決定 3（包み直す経路） | `assemble` の PR を作った後の照会、版を持たないリリースの記録の照会、記録のコメントの削除で、GitHub の偽物が偽の秘密を本文に含む誤りを返すと、どの結果 JSON と標準出力にもその値が現れない。止まりの種類はこれまでと同じである | 包み直す所で `str(exc)` を残すと落ちる |
| 決定 3（区別できる印） | GraphQL の二次レート制限は `GitHub の二次レート制限（graphql）`、書き込みの順番待ちが予算に収まらない誤りはその決まった文、種類の付いていない GraphQL の誤りは `GitHub の誤り（応答の本文は載せない）` を `summary` に含み、互いに同じ文にならない | 応答を受けない誤りの文へまとめて落とすと落ちる |
| 決定 2（記録のステップ） | `NDF_TOKEN_SOURCE` に `secrets.release_token` を入れて `release-steps record` が書き手を信用できずに止まると、案内が `secrets.release_token` を含む | 記録のコマンドが宣言を読まないと落ちる |
| 決定 3（GraphQL） | GitHub の偽物が HTTP 200 で GraphQL の誤りの種類 `FORBIDDEN` を返すと、`cause.kind` が `github` で、`summary` が `GraphQL の誤り FORBIDDEN` を含み、`HTTP 0` を含まない。同じ応答に、偽の秘密を含む `message` と、偽の秘密を種類にした誤りを混ぜても、`summary` にその値が現れない | 一律に `status` を出すか、`types` をそのまま並べると落ちる |
| 決定 2（既存の案内） | リリース記録を書く処理とマージする処理が書き手を信用できずに止まると、`NDF_TOKEN_SOURCE` が `secrets.NDF_RELEASE_TOKEN \|\| github.token` なら案内が `secrets.NDF_RELEASE_TOKEN` を含み、`github.token` を確かめる対象に挙げない。`github.token` だけなら、利用者の token の秘密を割り当てる案内になる | 既存の案内に秘密の名前の文字列を残すか、信用されない `github.token` を案内すると落ちる |
| 4 | 401 で止まると、承認の状態を付ける要求を GitHub の偽物へ送らず、終了コードは `unknown` のときと同じ失敗になる | 401 を承認待ちとして扱い、状態を付けると落ちる |
| 5 | GitHub が受け付ける偽物では、今と同じく承認の記録を判定し、状態を付けて `status: ok` で終える | 正常な応答でも権限の不足として止めると落ちる |
| 6 | 本番ブランチ宛てでない PR では、今と同じく `not_applicable` で終え、状態を付けない | 本番ブランチ宛てでない PR を止まりや承認の判定へ回すと落ちる |
| 決定 1 の範囲 | 上限による 403（再試行の目安あり）は、今と同じく `infra_wait` になる | 403 をすべて権限の不足にすると落ちる |

関数の置き場所・仕様・異常系・単体テストの観点は [詳細設計](design-detail.md) にある。下の「設計の結果」の表の新設の 2 つのうち、`adapters/github_report.py` は `github_reason` と `token_hint` の本体の置き場所である。`domains/release/github_stops.py` は、GitHub の誤りから止まりの種類と理由の文を決める処理を `release/cli.py` の `_stopped_of` から移す先である。表のほかのソースのファイルは、`_stopped_of` を新設のモジュールへ任せる `cli.py`、要求の送り口と NDF が応答を受けずに誤りを作る所、`GitHubError` を包み直す所と書き手の案内の所である。どのファイルで何を変えるかは詳細設計にある。ワークフローの 2 つには `NDF_TOKEN_SOURCE` の宣言を足し、テストの 2 つは期待値を直す。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5107 | 実装する | — | `plugins/ndf/src/ndf/domains/release/cli.py`、`plugins/ndf/src/ndf/adapters/github.py`、`plugins/ndf/src/ndf/adapters/github_limits.py`、`plugins/ndf/src/ndf/domains/release/record.py`、`plugins/ndf/src/ndf/domains/release/land.py`、`plugins/ndf/src/ndf/domains/release/land_outcome.py`、`plugins/ndf/src/ndf/domains/release/assemble.py`、`plugins/ndf/src/ndf/domains/release/record_unversioned.py`、`plugins/ndf/src/ndf/adapters/github_report.py`（新設）、`plugins/ndf/src/ndf/domains/release/github_stops.py`（新設）、`plugins/ndf/src/ndf/domains/release/notes.py`、`plugins/ndf/src/ndf/domains/release/tagging.py`、`plugins/ndf/src/ndf/domains/release/trail.py`、`plugins/ndf/src/ndf/domains/release/dispatch.py`、`plugins/ndf/src/ndf/domains/release/assembled_pulls.py`、`plugins/ndf/src/ndf/adapters/github_queue.py`、`plugins/ndf/src/ndf/adapters/github_actions.py`、`plugins/ndf/src/ndf/adapters/github_rules.py`、`plugins/ndf/src/ndf/adapters/merge_queue.py`、`plugins/ndf/src/ndf/core/release_config.py`、`.github/workflows/release-cd.yml`、`.github/workflows/ndf-release-reusable.yml`、`plugins/ndf/tests/domains/release/test_release_steps_cli.py`、`plugins/ndf/tests/domains/release/test_release_approval.py` |

## 外部の調査

省く: 止まりの種類は、NDF の結果の約束（`contracts/causes/`）だけで決まる。GitHub の誤りの分け方は、すでにある `failure_kind` を使う。秘密の名前は、すでに使っている GitHub Actions のワークフローの `env` で受ける。そのため、外部の判断を必要としない。
