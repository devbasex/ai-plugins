# リリースのコマンド: GitHub が認証を断ったとき、GitHub の誤りとして止まり、確かめる token が分かる（#5107）

これまで、リリースのコマンド（`ndf release-steps`）の承認確認（`approval-check`）は、GitHub の API が 401（認証を断った）を返すと、止まりの種類を「不明」（`unknown`）にし、API の応答だけを載せて止まっていた（[要求仕様](./issue-5107-requirements.md)）。この設計では、`release-steps` のどのサブコマンドでも、GitHub が認証を断ったか権限が足りないと答えたときは、止まりの種類を GitHub の誤り（`github`）にし、確かめる token を理由の文で示すようにする。理由の文は、GitHub の応答の本文を載せず、HTTP の状態か GraphQL の誤りの種類と、決まった案内の文だけで作る。CI で使う秘密の名前は NDF に書かず、ワークフローが宣言した名前を受けて示す。CI の失敗の判定・再試行・止まった後の引き継ぎは変わらない。採らなかった範囲の取り方は決定の記録に、外部の調査を省いた理由は末尾にある。

## 今の姿

要求仕様書（[issue-5107-requirements.md](./issue-5107-requirements.md)。要求の正）が、2026-12-01 から 12-02 の失敗の経過と、秘密 `NDF_RELEASE_TOKEN` の更新の後に成功へ戻った時系列を示している（当時どの token が使われたかは推定である）。この文書は、止まりの種類を決める箇所と、その範囲の取り方だけを書く。

```mermaid
graph TD
    A[release-steps の<br/>サブコマンド] -->|GitHubError| B[_stopped_of]
    B --> C{assemble か notes}
    C -->|はい| D[github]
    C -->|いいえ| E{再試行の目安が<br/>あるか}
    E -->|はい| F[infra_wait]
    E -->|いいえ| G[unknown]
```

- `release-steps` のすべてのサブコマンドは、GitHub の誤り（`GitHubError`）を `_stopped_of` で止まりの結果にする（[release/cli.py](../plugins/ndf/src/ndf/domains/release/cli.py) ）。止まりの種類を `github` にするのは、`assemble` と `notes` の 2 つだけである。ほかのサブコマンドは、再試行の目安（`retry_after`）が無ければ `unknown` になる
- 結果の約束は、止まりの種類ごとに、終了コードと回し先を決めている。回し先とは、止まった後に打ち直すか人に問うかを決める相手で、`conductor`（工程を進める AI）か `human`（人）である。`github` は GitHub の API の誤りを表す種類で、`unknown` は種類を決められない場合である（[causes/github.json](../plugins/ndf/contracts/causes/github.json) ・[causes/unknown.json](../plugins/ndf/contracts/causes/unknown.json) ）。どちらも終了コードは `failed`、回し先は `conductor` で同じである
- GitHub の誤りを 3 つに分ける関数が、すでに `failure_kind` にある（[github_queue.py](../plugins/ndf/src/ndf/adapters/github_queue.py) ）。3 つは「実行し直せば通る」「権限が足りない」「ほか」である。上限による 403 は、先に「実行し直せば通る」に分けられる。権限が足りないと見分けるのは、HTTP の状態が 401・403 のときと、GraphQL の誤りの種類が `FORBIDDEN`・`INSUFFICIENT_SCOPES` のときである。マージの後処理（[land_outcome.py](../plugins/ndf/src/ndf/domains/release/land_outcome.py) の `sync_stop`）は、これを使って権限の不足を見分けている
- GitHub の誤り（`GitHubError`。[github_limits.py](../plugins/ndf/src/ndf/adapters/github_limits.py) ）は、HTTP の状態（`status`）、GraphQL の誤りの種類（`types`）、誤りの文を持つ。GraphQL の誤りは HTTP 200 で返るので、`status` は 0 である。誤りの文には、REST の応答の本文や GraphQL の `message` がそのまま入る
- GitHub の API へ渡す token は、環境変数 `GH_TOKEN`・`GITHUB_TOKEN` か `gh auth token` の値である（[github.py](../plugins/ndf/src/ndf/adapters/github.py) の冒頭の説明）。値はログにも結果にも出さない
- ai-plugins の CI の承認確認のジョブ（[release-cd.yml](../.github/workflows/release-cd.yml) の `approval-check`）は、`GH_TOKEN` に秘密 `NDF_RELEASE_TOKEN` を入れる。秘密が無いときだけ `github.token` を入れる
- NDF が配る、ほかのリポジトリ向けのワークフロー（[ndf-release-reusable.yml](../.github/workflows/ndf-release-reusable.yml) ）は、秘密を `release_token` という名前で受ける。呼び出し側のワークフローが、自分の秘密を任意の名前で割り当てる。`GH_TOKEN` に `release_token` を入れ、無いときに `github.token` を入れるステップもある
- リリース記録を書く処理とマージする処理の案内の文は、秘密の名前 `secrets.NDF_RELEASE_TOKEN` を文字列で書いている（[record.py](../plugins/ndf/src/ndf/domains/release/record.py) の `require_trusted_writer`・[land.py](../plugins/ndf/src/ndf/domains/release/land.py) ）。配布したワークフローを使うリポジトリには、この名前の秘密が無い
- CI の承認確認のジョブは、止まりの種類が `not_applicable` のときだけ成功で終え、ほかの止まりは終了コードのまま失敗で終える。`unknown` と `github` を区別していない
- **根本原因**: `_stopped_of` が、GitHub の誤りの種類を、誤りの中身ではなくサブコマンドの名前で決めている。認証を断られた誤りも、`assemble`・`notes` 以外では「種類を決められない」になる
- 同じ形の箇所: `_stopped_of` を通る `release-steps` の 21 のサブコマンドのうち、`assemble`・`notes` を除く 19 が同じ止まり方をする。マージの後処理の `sync_stop` は、この形に当たらない。権限の不足をすでに見分けて、`precondition` で止まるためである

## 文脈と制約

- 認証が断られたときに、`github.token` へ自動で切り替えない。切り替えると、承認の記録を書いた人の権限を読めず、誤って「承認の記録が無い」と判定する（[#3803](https://github.com/devbasex/ai-plugins/issues/3803) ）
- 秘密・token の権限・ワークフローの権限の設定は変えない（要求仕様の「含まない」と「境界」）
- 401 で止まったときは、今と同じく PR に承認の状態（commit status `ndf/release-approval`）を付けず、ジョブは失敗で終える（受け入れ条件 4）。終了コードは今と同じ `failed` のままにする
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
- この設計では、そのときの理由の文を、決まった案内の文と、`GitHubError` の構造化された値だけで作る。GitHub が認証を断ったか権限が足りないと答えたこと、その印（HTTP の状態か GraphQL の誤りの種類。決定 3）、確かめる token の出所（決定 2）である。GitHub の応答の本文は載せない（決定 3）
- この設計では、CI で使う秘密の名前は、ワークフローが環境変数 `NDF_TOKEN_SOURCE` に書いた名前を、そのまま理由の文に載せる。NDF のコードには秘密の名前を書かない。記録を書く処理とマージする処理の案内の文も、同じ関数で作る（決定 2）
- この設計でも、権限の不足でない GitHub の誤りは、今と同じ分け方と理由の文のままにする。`assemble`・`notes` は `github`、再試行の目安があれば `infra_wait`、ほかは `unknown` である
- この設計でも、終了コードと回し先は `unknown` と `github` で同じである。CI のジョブが失敗で終えること、承認の状態を付けないこと、再試行しないこと、止まった後に conductor へ引き継ぐことは変わらない。変わるのは、結果の止まりの種類と理由の文で、人と AI が認証の失敗だと見分けられることだけである

## 非機能の実現方式

| 大項目 | 条件 | 実現の仕方 |
| --- | --- | --- |
| 運用・保守性 | 認証が断られたとき、ジョブの記録だけで、更新する秘密の名前まで分かる | 理由の文に、確かめる token の出所と、ワークフローが `NDF_TOKEN_SOURCE` に宣言した秘密の名前を書く。ai-plugins の `release-cd.yml` と配布する `ndf-release-reusable.yml` が、それぞれ `GH_TOKEN` に割り当てる秘密の名前を宣言する。ジョブは結果 JSON をそのまま記録へ出す（今と同じ） |
| セキュリティ | token の値を結果の JSON・ジョブの記録・PR のコメントに出さない | 理由の文は、決まった案内の文・HTTP の状態・GraphQL の誤りの種類・`NDF_TOKEN_SOURCE` の名前だけで作る。token の値と、GitHub の応答の本文（REST の本文・GraphQL の `message`）は載せない。応答の本文に認証情報が含まれても、結果に出ない。偽の token の値を環境変数と GitHub の偽物の応答の本文の両方に入れ、結果 JSON と標準出力に現れないことをテストで確かめる |

## 入出力のコントラクト

| 項目 | 内容 |
| --- | --- |
| 名前 | `ndf release-steps <サブコマンド>`（`_stopped_of` を通るすべて） |
| 入力 | 変わらない |
| 出力 | GitHub が権限の不足を返したときだけ、結果の `cause.kind` が `github` になり、`summary` が「GitHub が token を受け付けないか、権限が足りないと答えた（<印>）。コマンドに渡した token（環境変数 GH_TOKEN・GITHUB_TOKEN か gh auth token）を確かめる。<CI の案内>」の形になる。<印> と <CI の案内> は下の表のとおり。GitHub の応答の本文は載せない |
| 失敗の形 | 終了コードは今と同じ `failed`。ほかの止まりは変わらない |
| 互換性 | 結果の `cause.kind` で `unknown` と `github` を分けて扱う呼び出し側は無い。2026-12-07 に `grep -rn '"github"' plugins/ndf/src plugins/ndf/contracts/templates` と `release-cd.yml` の `cause.kind` の読み方を見て、`not_applicable` 以外を区別していないことを確かめた |

<印> は、`GitHubError` の値で次のように決める。

| 場合 | `status` と `types` | <印> |
| --- | --- | --- |
| REST か GraphQL の HTTP が 401・403 で断った | `status` が 401 か 403 | `HTTP <状態>`（例: `HTTP 401`） |
| GraphQL が HTTP 200 で権限の不足を返した | `status` が 0、`types` に `FORBIDDEN` か `INSUFFICIENT_SCOPES` | `GraphQL の誤り <種類>`（例: `GraphQL の誤り FORBIDDEN`。複数あれば読点でつなぐ） |

<CI の案内> は、環境変数 `NDF_TOKEN_SOURCE` で次のように決める。

| 場合 | <CI の案内> |
| --- | --- |
| `NDF_TOKEN_SOURCE` がある（CI のワークフローが宣言した） | `CI では <NDF_TOKEN_SOURCE の値> を確かめる`（例: `CI では secrets.NDF_RELEASE_TOKEN（無ければ github.token）を確かめる`） |
| 無い（手元で打った） | `CI では、ワークフローが GH_TOKEN に割り当てた秘密を確かめる` |

## 決定の記録

### 決定 1: 認証の失敗を GitHub の誤りとして扱えるよう、止まりの種類を誤りの中身で決め、範囲を `release-steps` のすべてのサブコマンドにする

- 質問: 権限の不足を `github` にするのを、承認確認だけにするか、`release-steps` のほかのサブコマンドにも当てるか（要求仕様の「含む」の 2 つ目）
- 選んだ案: `_stopped_of` の中で、サブコマンドの名前を見る前に `failure_kind` で権限の不足を見分け、当たればどのサブコマンドでも `github` にする。権限の不足の見分けは、マージの後処理と同じ `failure_kind` を使う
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
  - CI の秘密の名前は、NDF のコードに書かない。ワークフローが、`GH_TOKEN` に割り当てる秘密の名前を、環境変数 `NDF_TOKEN_SOURCE` に文字列で宣言する。値は秘密の名前と選び方の説明だけで、秘密の値は入れない。`release-cd.yml` は `secrets.NDF_RELEASE_TOKEN（無ければ github.token）`、`ndf-release-reusable.yml` は `secrets.release_token（呼び出し側のワークフローが割り当てた秘密。無ければ github.token）` を、ワークフローの全体の `env` に 1 か所ずつ書く。NDF は認証情報の値を新しく読まない
  - 案内の文を作る関数を、token の出所を持つ [adapters/github.py](../plugins/ndf/src/ndf/adapters/github.py) に 1 つ置く（`token_hint`）。`NDF_TOKEN_SOURCE` が無ければ、「ワークフローが GH_TOKEN に割り当てた秘密」と書く
  - 新しい理由の文（`release/cli.py`）と、リリース記録を書く処理（`record.py` の `require_trusted_writer`）・マージする処理（`land.py`）の既存の案内の文は、どれもこの関数の文を使う。`secrets.NDF_RELEASE_TOKEN` の文字列をコードから無くす
- 理由: 2026-12-02 には、原因が CI の秘密だと分かるまでに、関係の無い AI の CLI のログインを確かめ直した。秘密の名前まで書けば、ジョブの記録だけで更新する秘密が分かる。ただし `NDF_RELEASE_TOKEN` は ai-plugins の `release-cd.yml` だけの名前で、配布したワークフローを使うリポジトリには無い。名前をワークフローの宣言から受ければ、どのリポジトリでも、実際に割り当てた秘密の名前が出る。既存の 2 つの案内も同じ関数に寄せれば、秘密の名前を変えたときに直すのはワークフローの 1 か所だけになる
- 採らなかった案: 「認証が断られた」とだけ書く（どの token か分からず、2026-12-02 と同じ確かめ直しが残る）
- 採らなかった案: 秘密の名前 `NDF_RELEASE_TOKEN` を release のモジュールの定数として書く（ai-plugins の流儀を使う側のプロジェクトに持ち込む。配布したワークフローを使う利用者は、自分のワークフローに無い秘密を探すことになる）
- 採らなかった案: NDF が実行時にワークフローのファイルを読んで、`GH_TOKEN` に割り当てた式を探す（どのワークフローのどのステップから呼ばれたかを NDF は知らない。読む処理が増える）
- 代償: `ndf-release-reusable.yml` を使うリポジトリでは、呼び出し側が割り当てた秘密の名前までは出ず、`release_token` に割り当てた秘密と案内する。手元で打った利用者には、CI の秘密の名前の代わりに、ワークフローの割り当てを確かめる案内が出る。ワークフローの宣言と実際の割り当てがずれると、案内もずれる
- 根拠: Value 1「AI が決められないことは、理由と根拠を添えて人へ戻ってくる」・Value 4「ai-plugins の流儀を、使う側のプロジェクトに持ち込まない」・Value 11「同じ規則・定数・処理は 1 か所にまとまり」（MVV バージョン 11）

### 決定 3: 認証情報を結果に出さないよう、理由の文から GitHub の応答の本文を外し、構造化された値で印を示す

- 質問: 権限の不足で止まったときの理由の文に、GitHub の応答の何を載せるか
- 選んだ案: 応答の本文（`GitHubError` の文。REST の応答の本文や GraphQL の `message`）は載せない。載せるのは、HTTP の状態が 401・403 なら `HTTP <状態>`、GraphQL が HTTP 200 で権限の不足を返した（`status` が 0）なら `GraphQL の誤り <種類>` である（「入出力のコントラクト」の表）。権限の不足でない誤りの理由の文は、今と同じく誤りの文を載せる
- 理由: 応答の本文は GitHub が返す文で、NDF はその中身を決められない。伏せ字の処理を足しても、どの形の認証情報が入るかを列挙しきれない。構造化された値と決まった案内の文だけで作れば、本文に何が入っても結果に出ない。HTTP 200 の GraphQL の誤りで `status` を出すと「HTTP 0」と出て、実際の拒否理由が分からないので、種類で示す
- 採らなかった案: 応答の本文を載せ、token の値と同じ文字列を伏せる（環境変数の値は伏せられるが、`gh auth token` の値や、本文に入る別の形の認証情報までは伏せきれない）
- 採らなかった案: 一律に `exc.status` を出す（GraphQL の権限の不足で「HTTP 0」と出る）
- 代償: 理由の文から、どの API を呼んで断られたか（`GET /repos/…/pulls/<番号>` など）が分からなくなる。止まったサブコマンドの名前は結果に残る
- 根拠: 共通原則 C1「秘密（トークン・キー・認証情報）に触れる」に当たる値を出さない・Value 7（MVV バージョン 11）

## 影響と危険

- **働く範囲**: NDF を入れたすべてのリポジトリの `ndf release-steps`。ワークフローは、`release-cd.yml` と配布する `ndf-release-reusable.yml` の全体の `env` に `NDF_TOKEN_SOURCE` を 1 行ずつ足すだけで、token の選び方と権限は変えない
- **プロジェクトごとに違うもの**: CI の秘密の名前。ワークフローの宣言（`NDF_TOKEN_SOURCE`）から受ける。宣言が無ければ、名前を出さない案内になる
- **当たるモード**: リリースの承認確認・組み立て・マージなど、`release-steps` を打つすべての場面
- 壊れうる箇所: 権限の不足で `unknown` を期待しているテストがあれば、期待値を直す。終了コードは変わらないので、ワークフローの判定は変わらない
- 壊れうる箇所: マージする処理の案内に `NDF_RELEASE_TOKEN` を期待するテスト（`test_release_approval.py`）は、`NDF_TOKEN_SOURCE` の値が案内に出ることを確かめる形に直す
- 壊れうる箇所: 権限の不足の理由の文から GitHub の応答の本文が無くなる。本文の文字列を期待しているテストがあれば、印（`HTTP 401` など）を確かめる形に直す
- 範囲の外: token がどこにも無いときの誤り（「GitHub の認証が無い（GH_TOKEN も gh auth token も無い）」。HTTP の状態が 0）は、`failure_kind` で権限の不足に当たらない。今と同じ分け方のままである。文がすでに原因を示しているためである

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | PR を読む GitHub の偽物が 401 を返すと、`release-steps approval-check` の `cause.kind` が `github` になる。ほかのサブコマンド（例: `present`）でも 401 なら `github` になる | 権限の不足の見分けを外すと `unknown` になって落ちる |
| 2 | 受け入れ条件 1 の `summary` が、`HTTP 401` と、確かめる token の出所（`GH_TOKEN`）を含む。`NDF_TOKEN_SOURCE` に `secrets.NDF_RELEASE_TOKEN（無ければ github.token）` を入れて打つと、その名前も含む。入れずに打つと、ワークフローの割り当てを確かめる案内を含む | 理由の文から token の案内を外すか、秘密の名前をコードの文字列で書くと落ちる |
| 3 | 偽の token の値を `GH_TOKEN` に入れ、GitHub の偽物が 401 の応答の本文（REST）と GraphQL の `message` の両方にその値を入れて返すと、結果 JSON と標準出力のどちらにもその値が現れない | 理由の文に応答の本文か環境変数の値を入れるように壊すと落ちる |
| 決定 3（GraphQL） | GitHub の偽物が HTTP 200 で GraphQL の誤りの種類 `FORBIDDEN` を返すと、`cause.kind` が `github` で、`summary` が `GraphQL の誤り FORBIDDEN` を含み、`HTTP 0` を含まない | 一律に `status` を出すと落ちる |
| 決定 2（既存の案内） | リリース記録を書く処理とマージする処理が書き手を信用できずに止まると、案内が `NDF_TOKEN_SOURCE` の名前を含む | 既存の案内に秘密の名前の文字列を残すと落ちる |
| 4 | 401 で止まると、承認の状態を付ける要求を GitHub の偽物へ送らず、終了コードは `unknown` のときと同じ失敗になる | 401 を承認待ちとして扱い、状態を付けると落ちる |
| 5 | GitHub が受け付ける偽物では、今と同じく承認の記録を判定し、状態を付けて `status: ok` で終える | 正常な応答でも権限の不足として止めると落ちる |
| 6 | 本番ブランチ宛てでない PR では、今と同じく `not_applicable` で終え、状態を付けない | 本番ブランチ宛てでない PR を止まりや承認の判定へ回すと落ちる |
| 決定 1 の範囲 | 上限による 403（再試行の目安あり）は、今と同じく `infra_wait` になる | 403 をすべて権限の不足にすると落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5107 | 実装する | — | `plugins/ndf/src/ndf/domains/release/cli.py`、`plugins/ndf/src/ndf/adapters/github.py`、`plugins/ndf/src/ndf/domains/release/record.py`、`plugins/ndf/src/ndf/domains/release/land.py`、`.github/workflows/release-cd.yml`、`.github/workflows/ndf-release-reusable.yml`、`plugins/ndf/tests/domains/release/test_release_steps_cli.py`、`plugins/ndf/tests/domains/release/test_release_approval.py` |

## 外部の調査

省く: 止まりの種類は、NDF の結果の約束（`contracts/causes/`）だけで決まる。GitHub の誤りの分け方は、すでにある `failure_kind` を使う。秘密の名前は、すでに使っている GitHub Actions のワークフローの `env` で受ける。そのため、外部の判断を必要としない。
