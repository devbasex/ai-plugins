# リリースのコマンド: GitHub が認証を断ったとき、GitHub の誤りとして止まり、確かめる token が分かる（#5107）

これまで、リリースのコマンド（`ndf release-steps`）の承認確認（`approval-check`）は、GitHub の API が 401（認証を断った）を返すと、止まりの種類を「不明」（`unknown`）にし、API の応答だけを載せて止まっていた（[要求仕様](./issue-5107-requirements.md)）。この設計では、`release-steps` のどのサブコマンドでも、GitHub が認証を断ったか権限が足りないと答えたときは、止まりの種類を GitHub の誤り（`github`）にし、確かめる token を理由の文で示すようにする。token の値は今と同じく出さない。採らなかった範囲の取り方は決定の記録に、外部の調査を省いた理由は末尾にある。

## 今の姿

要求仕様書（[issue-5107-requirements.md](./issue-5107-requirements.md)。要求の正）が、2026-12-01 から 12-02 の失敗の経過と、401 の直接の原因（その時間の秘密 `NDF_RELEASE_TOKEN` を GitHub が受け付けなかった）を示している。この文書は、止まりの種類を決める箇所と、その範囲の取り方だけを書く。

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
- 結果の約束では、`github` は GitHub の API の誤りを表す種類である。`unknown` は種類を決められない場合である（[causes/github.json](../plugins/ndf/contracts/causes/github.json) ・[causes/unknown.json](../plugins/ndf/contracts/causes/unknown.json) ）。どちらも終了コードは `failed`、回し先は conductor で同じである
- GitHub の誤りを 3 つに分ける関数が、すでに `failure_kind` にある（[github_queue.py](../plugins/ndf/src/ndf/adapters/github_queue.py) ）。3 つは「実行し直せば通る」「権限が足りない（401・403・権限の範囲の不足）」「ほか」である。上限による 403 は、先に「実行し直せば通る」に分けられる。マージの後処理（[land_outcome.py](../plugins/ndf/src/ndf/domains/release/land_outcome.py) の `sync_stop`）は、これを使って権限の不足を見分けている
- GitHub の API へ渡す token は、環境変数 `GH_TOKEN`・`GITHUB_TOKEN` か `gh auth token` の値である（[github.py](../plugins/ndf/src/ndf/adapters/github.py) の冒頭の説明）。値はログにも結果にも出さない
- CI の承認確認のジョブ（[release-cd.yml](../.github/workflows/release-cd.yml) の `approval-check`）は、`GH_TOKEN` に秘密 `NDF_RELEASE_TOKEN` を入れる。秘密が無いときだけ `github.token` を入れる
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
- この設計では、そのときの理由の文に 2 つを書く。GitHub が認証を断ったか権限が足りないと答えたことと、確かめる token（環境変数 `GH_TOKEN`・`GITHUB_TOKEN` か `gh auth token`。CI では秘密 `NDF_RELEASE_TOKEN`）である。続けて、今と同じく GitHub の応答を載せる
- この設計でも、権限の不足でない GitHub の誤りは、今と同じ分け方のままにする。`assemble`・`notes` は `github`、再試行の目安があれば `infra_wait`、ほかは `unknown` である
- この設計でも、終了コードは `unknown` と `github` で同じである。CI のジョブが失敗で終えること、承認の状態を付けないことは変わらない

## 非機能の実現方式

| 大項目 | 条件 | 実現の仕方 |
| --- | --- | --- |
| 運用・保守性 | 認証が断られたとき、ジョブの記録だけで、更新する秘密の名前まで分かる | 理由の文に、確かめる token の出所と、CI では秘密 `NDF_RELEASE_TOKEN` であることを書く。ジョブは結果 JSON をそのまま記録へ出す（今と同じ） |
| セキュリティ | token の値を結果の JSON・ジョブの記録・PR のコメントに出さない | 理由の文には token の名前だけを書き、値を読まない。続けて載せる GitHub の誤りの文（`GitHubError` の本文）に token の値が入らないことは、コードを読んだだけでは確かめきれていない。そのため、偽の token の値が結果の全文に現れないことをテストで確かめる |

## 入出力のコントラクト

| 項目 | 内容 |
| --- | --- |
| 名前 | `ndf release-steps <サブコマンド>`（`_stopped_of` を通るすべて） |
| 入力 | 変わらない |
| 出力 | GitHub が権限の不足（401・403・権限の範囲の不足）を返したときだけ、結果の `cause.kind` が `github` になり、`summary` が「GitHub が token を受け付けないか、権限が足りないと答えた（<HTTP の状態>）。コマンドに渡した token（GH_TOKEN・GITHUB_TOKEN か gh auth token。CI では秘密 NDF_RELEASE_TOKEN）を確かめる: <GitHub の応答>」の形になる |
| 失敗の形 | 終了コードは今と同じ `failed`。ほかの止まりは変わらない |
| 互換性 | 結果の `cause.kind` で `unknown` と `github` を分けて扱う呼び出し側は無い。2026-12-07 に `grep -rn '"github"' plugins/ndf/src plugins/ndf/contracts/templates` と `release-cd.yml` の `cause.kind` の読み方を見て、`not_applicable` 以外を区別していないことを確かめた |

## 決定の記録

### 決定 1: 認証の失敗を GitHub の誤りとして扱えるよう、止まりの種類を誤りの中身で決め、範囲を `release-steps` のすべてのサブコマンドにする

- 質問: 権限の不足を `github` にするのを、承認確認だけにするか、`release-steps` のほかのサブコマンドにも当てるか（要求仕様の「含む」の 2 つ目）
- 選んだ案: `_stopped_of` の中で、サブコマンドの名前を見る前に `failure_kind` で権限の不足を見分け、当たればどのサブコマンドでも `github` にする。権限の不足の見分けは、マージの後処理と同じ `failure_kind` を使う
- 理由: 根本原因は、種類をサブコマンドの名前で決めていることにある。同じ止まり方をするサブコマンドが 19 ある。token が切れれば、承認確認だけでなく、同じ token を使うほかのサブコマンドも同じ 401 で止まる。誤りの中身で決めれば、1 か所の変更で全部が同じ表示になる。権限の不足の見分けはすでに `failure_kind` にあり、新しい分け方を作らずに済む
- 採らなかった案: 承認確認（`approval-check`）だけを `github` にする（ほかのサブコマンドは、同じ 401 で「不明」のまま残る。名前で決める形も残る）
- 採らなかった案: 権限の不足を、マージの後処理と同じ `precondition` にする（要求仕様は GitHub の誤りの種類を求めている。`precondition` は回し先が人で、token を更新すれば実行し直せる誤りでも、呼んだ側の工程が人へ戻す）
- 採らなかった案: 認証の失敗の専用の種類を結果の約束に足す（回し先と終了コードが `github` と同じで、呼び出し側に分けて扱う所が無い。種類の数だけが増える）
- 代償: 権限の不足でない GitHub の誤り（404 など）は、`assemble`・`notes` 以外では今と同じく `unknown` のまま残る
- 根拠: Value 7「不具合は、現象が出た場所ではなく根本原因の場所で直され、形を変えて戻ってこない」・Value 11「重複と冗長が無い」（MVV バージョン 11）

### 決定 2: 更新する秘密を 1 回で判断できるよう、理由の文に token の出所と CI の秘密の名前を書く

- 質問: 確かめる認証を、理由の文でどこまで具体的に示すか
- 選んだ案: token の出所（`GH_TOKEN`・`GITHUB_TOKEN` か `gh auth token`）と、CI では秘密 `NDF_RELEASE_TOKEN` であることを、名前だけで書く。秘密の名前は、リリース記録を書く処理の案内と同じ名前を使う（[record.py](../plugins/ndf/src/ndf/domains/release/record.py) ・[land.py](../plugins/ndf/src/ndf/domains/release/land.py) ）。release のモジュールに 1 つの定数として置く
- 理由: 2026-12-02 には、原因が CI の秘密だと分かるまでに、関係の無い AI の CLI のログインを確かめ直した。秘密の名前まで書けば、ジョブの記録だけで更新する秘密が分かる。秘密の名前はすでに NDF のワークフローの決まり（`release-cd.yml`）で、ほかの案内の文も使っている
- 採らなかった案: 「認証が断られた」とだけ書く（どの token か分からず、2026-12-02 と同じ確かめ直しが残る）
- 採らなかった案: 実行の場所（CI か手元か）を見分けて、片方の名前だけを書く（見分けに環境変数を読む処理が増える。両方を書いても 1 行に収まる）
- 代償: 手元で打った利用者にも、CI の秘密の名前が表示される
- 根拠: Value 1「AI が決められないことは、理由と根拠を添えて人へ戻ってくる」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: NDF を入れたすべてのリポジトリの `ndf release-steps`。CI のワークフロー（`release-cd.yml`）は変えない
- **プロジェクトごとに違うもの**: 無い。秘密の名前は NDF のワークフローの決まりである
- **当たるモード**: リリースの承認確認・組み立て・マージなど、`release-steps` を打つすべての場面
- 壊れうる箇所: 権限の不足で `unknown` を期待しているテストがあれば、期待値を直す。終了コードは変わらないので、ワークフローの判定は変わらない
- 壊れうる箇所: GitHub の誤りの文に token の値が入る経路があると、理由の文にも出る。テストで偽の token の値を使い、結果の全文に現れないことを確かめる（受け入れ条件 3）
- 範囲の外: token がどこにも無いときの誤り（「GitHub の認証が無い（GH_TOKEN も gh auth token も無い）」。HTTP の状態が 0）は、`failure_kind` で権限の不足に当たらない。今と同じ分け方のままである。文がすでに原因を示しているためである

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | PR を読む GitHub の偽物が 401 を返すと、`release-steps approval-check` の `cause.kind` が `github` になる。ほかのサブコマンド（例: `present`）でも 401 なら `github` になる | 権限の不足の見分けを外すと `unknown` になって落ちる |
| 2 | 受け入れ条件 1 の `summary` が、401 と、確かめる token の出所（`GH_TOKEN`）と秘密 `NDF_RELEASE_TOKEN` の名前を含む | 理由の文から token の案内を外すと落ちる |
| 3 | 偽の token の値を `GH_TOKEN` に入れて 401 にすると、結果の JSON の全文にその値が現れない | 理由の文に環境変数の値を入れるように壊すと落ちる |
| 4 | 401 で止まると、承認の状態を付ける要求を GitHub の偽物へ送らず、終了コードは `unknown` のときと同じ失敗になる | 401 を承認待ちとして扱い、状態を付けると落ちる |
| 5 | GitHub が受け付ける偽物では、今と同じく承認の記録を判定し、状態を付けて `status: ok` で終える | 正常な応答でも権限の不足として止めると落ちる |
| 6 | 本番ブランチ宛てでない PR では、今と同じく `not_applicable` で終え、状態を付けない | 本番ブランチ宛てでない PR を止まりや承認の判定へ回すと落ちる |
| 決定 1 の範囲 | 上限による 403（再試行の目安あり）は、今と同じく `infra_wait` になる | 403 をすべて権限の不足にすると落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5107 | 実装する | — | `plugins/ndf/src/ndf/domains/release/cli.py`、`plugins/ndf/tests/domains/release/test_release_steps_cli.py` |

## 外部の調査

省く: 止まりの種類は、NDF の結果の約束（`contracts/causes/`）だけで決まる。GitHub の誤りの分け方は、すでにある `failure_kind` を使う。そのため、外部の判断を必要としない。
