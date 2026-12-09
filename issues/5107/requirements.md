# リリースの承認確認（CI）: GitHub が認証を断ると、原因の分からない止まりになる（#5107）

元の Issue: https://github.com/devbasex/ai-plugins/issues/5107

## 何が起きたか

2026-12-02 に、設計 PR #5105（ https://github.com/devbasex/ai-plugins/pull/5105 ）へコミットを push すると、CI の承認確認のジョブが失敗した。このジョブは、これまでも、`main` へ入る PR ごとに承認の記録を読み、承認の状態を PR に付けてきた（ `.github/workflows/release-cd.yml` の `approval-check` ）。PR の情報を読む GitHub の API が「401 Bad credentials」（認証が断られた）を返し、承認の有無を判定する前に止まった。最初の HEAD と更新後の HEAD の 2 回とも同じだった。

起票者（AI）は、承認確認の結果が止まりの種類「不明」（`cause.kind` が `unknown`）だったと報告した。どの認証を直せばよいかは、結果から分からなかった。

## 種類

不具合（NDF の結果の約束では、GitHub の API の誤りは止まりの種類 `github` で返す（ `plugins/ndf/contracts/causes/github.json` ）。承認確認は 401 を `unknown` で返しており、既存の約束を回復する変更である）

## 今の姿

承認確認のジョブは、利用者の token（リポジトリの秘密 `NDF_RELEASE_TOKEN`）を優先して使い、秘密が無いときだけ CI が自動で渡す token（`github.token`）を使う。`github.token` を自動では代わりに使わない。`github.token` では承認の記録を書いた人の権限を読めず、承認を信用しないまま「承認の記録が無い」と判定してしまうためである（ `release-cd.yml` の注記と 11.0.1 の https://github.com/devbasex/ai-plugins/issues/3803 ）。

調べた結果、2026-12-01 から 12-02 の失敗は次のように起きていた（実行の一覧は `gh run list --workflow release-cd.yml`、秘密の更新日時は `gh secret list`。秘密の値は読んでいない）。

| 時刻（UTC） | 起きたこと |
| --- | --- |
| 2026-12-01 19:35 〜 2026-12-02 04:30 | PR の出来事で起動した承認確認が失敗し続けた（12-01 に 52 回、12-02 に 52 回）。最初の失敗（run 46728022628、PR 5064）と最後の失敗（run 46810348457、PR 5113）を開き、どちらも 401 Bad credentials だった。間の失敗は開いていない |
| 2026-12-02 04:35:30 | 秘密 `NDF_RELEASE_TOKEN` が更新された |
| 2026-12-02 04:36 以降 | 承認確認が成功に戻った（例: run 46811124258）。2026-12-07 の承認確認も成功している（例: run 47891035434、`#5389 の承認の判定: … 1734fd0d1767 を承認した`） |

観測できた事実は、失敗が続いた時間、秘密 `NDF_RELEASE_TOKEN` が更新された時刻、その直後（04:36 UTC）から成功に戻ったことである。ジョブは秘密が無いときだけ `github.token` を使う。秘密の更新で直ったことから、当時のジョブは秘密 `NDF_RELEASE_TOKEN` を使い、GitHub がそれを受け付けなかったと推定している。当時のジョブが `github.token` へ切り替えていなかったことは、ジョブの記録では確かめていない（推定。失効か取り消しかも未確認）。今は起きていない。

**根本原因（止まりの種類が `unknown` になる理由）:** リリースのコマンド（`release-steps`）は、GitHub の API の誤りを受けると、組み立て（`assemble`）と変更点（`notes`）のサブコマンドだけを止まりの種類 `github` で返す。承認確認（`approval-check`）を含むほかのサブコマンドは、誤りに再試行の目安（`retry_after`。GitHub が示す、待てば通るまでの時間）が付いていれば `infra_wait`、付いていなければ `unknown` で返す（ `plugins/ndf/src/ndf/domains/release/cli.py` の `_stopped_of` ）。結果の文は API の応答をそのまま載せるだけで、どの認証を確かめればよいかを示さない。

承認確認が 401 で止まると、ジョブは失敗で終わり、PR に承認の状態（commit status `ndf/release-approval`）を付けない。PR の画面で、これが承認待ちと同じ見え方になるかは未確認である。

## 事象

起票者が 2026-12-02 に見た出力（ `gh run view 46779186429 --repo devbasex/ai-plugins --job 143112570157 --log-failed` 。秘密の値は出ていない）:

- `release-steps approval-check --root . --pr 5105 --production main` の結果は `status: stopped`、`cause.kind: unknown`
- 理由は、`GET /repos/devbasex/ai-plugins/pulls/5105` が 401（`Bad credentials`）
- 処理全体の終了コードは 1

先行の run 46778888369（job 143111527468）でも同じ出力だった。2026-12-02 01:56 UTC に失敗したジョブを再実行しても（run 46779186429 の 2 回目、job 143153729038）、同じ 401 だった（Issue のコメント）。

## 期待する結果

GitHub が認証を断ったときは、承認確認の結果が、止まりの種類で GitHub の誤りだと分かり、確かめる認証を示す。結果（`cause.kind` と `summary`）を読めば、承認待ちではなく認証の失敗だと区別できる。PR の画面での見え方は、この要求では変えない。

## 再現手順

1. 承認確認のジョブに、GitHub が受け付けない token を渡す（2026-12-01 19:35〜12-02 04:30 UTC の秘密 `NDF_RELEASE_TOKEN` がこの状態だった）
2. `main` へ入る PR にコミットを push し、承認確認のジョブを起動する
3. ジョブの記録で、`release-steps approval-check` の結果が `cause.kind: unknown` と 401 の応答の本文になる

2026-12-02 04:36 UTC 以降は、秘密が更新されたので再現しない。手元では、偽の token を `GH_TOKEN` に入れて `release-steps approval-check` を打てば同じ 401 になる見込みである（未確認）。

## 環境

- GitHub Actions（ `release-cd.yml` の `approval-check` のジョブ）、PR #5105、HEAD `e4049c6d2eb00935a0c0af4b35fb00600868eb0b`、2026-12-02 に確認
- NDF 11.2.0 のリポジトリ構成（起票時）。止まりの種類の決め方は 2026-12-07 に 11.3.5 のコードで確かめた

## なぜ困るか

- 承認確認が止まると、承認の記録の判定と、`main` へのマージキューの経路が進まない。2026-12-01 19:35 から 12-02 04:30 UTC までの約 9 時間、PR の出来事で起動した承認確認が失敗し続けた
- 結果は「不明」と API の応答だけなので、原因が CI の秘密の token だと分かるまでに、関係の無い認証（AI の CLI のログイン）を確かめ直した（Issue のコメント）。どの秘密を更新すればよいかも、結果からは分からない
- これまでは、止まりの種類が「不明」（`unknown`）なので、結果を読んだ人や AI は、GitHub の認証の失敗だと特定しにくかった。この変更では、止まりの種類と説明の文で、認証の失敗を見分けられるようにする。CI の失敗の判定・再試行・止まった後の引き継ぎ先は変わらない

## 目的

- GitHub が認証を断ったことと、確かめる認証を、承認確認の結果だけで分かるようにすることです（認証が切れたときに、秘密を更新すれば直ることを 1 回で判断できるようにするため）

## 対象範囲

含む:
- 承認確認（`release-steps approval-check`）が GitHub の API で 401 を受けたときの、止まりの種類と結果の文
- 同じ止まり方をする `release-steps` のほかのサブコマンドの洗い出し。同じ扱いにするかは設計で決める。この要求の受け入れ条件は、`approval-check` だけを対象にする

含まない:
- 秘密 `NDF_RELEASE_TOKEN` の更新（2026-12-02 04:35:30 UTC に済んだ運用の作業）
- 認証が断られたときに `github.token` へ自動で切り替えること（承認の記録を書いた人の権限を読めず、誤って「承認の記録が無い」と判定するため。 https://github.com/devbasex/ai-plugins/issues/3803 ）
- 秘密・token の権限・ワークフローの権限の設定の変更（人の承認が必要な操作で、この要求の結果の表示とは別の判断になる）
- 2026-12-02 22:47 UTC から PR の出来事で起動した `release-cd.yml` の実行が `startup_failure` になっている事象（ワークフローが起動する前に失敗し、承認確認のジョブまで進まない。401 とは別の事象として扱う）

## 受け入れ条件

- [ ] 1. `release-steps approval-check` が PR を読む GitHub の API で 401 を受けると、結果の `cause.kind` は `unknown` でなく、GitHub の誤りを表す種類（`github` など、結果の約束にある種類）になる
- [ ] 2. 受け入れ条件 1 の結果の `summary` は、GitHub が認証を断ったこと（401）と、確かめる対象（コマンドに渡した token。CI では秘密 `NDF_RELEASE_TOKEN`）を示す
- [ ] 3. 受け入れ条件 1 の結果の文とジョブの記録に、token の値が出ない
- [ ] 4. 401 で止まったときは、今と同じく PR に承認の状態（commit status `ndf/release-approval`）を付けず、ジョブは失敗で終わる（承認待ちと判定しない。退行しない）
- [ ] 5. GitHub が受け付ける token では、今と同じく承認の記録を判定し、PR に承認の状態を付けて `status: ok` で終える（退行しない）
      前提の確認: 2026-12-07 の run 47891035434 で `release-steps approval-check` が `status: ok`、`#5389 の承認の判定: … 1734fd0d1767 を承認した` を返した。`uv run --frozen --project . --all-extras pytest tests/domains/release/test_release_steps_cli.py tests/domains/release/test_release_cd.py -q -k approval_check` → 2 件が通った（2026-12-07、11.3.5）
- [ ] 6. 本番ブランチ宛てでない PR では、今と同じく `not_applicable` で終え、承認の状態を付けない（退行しない）

## 非機能の条件

| 大項目 | 条件 |
| --- | --- |
| 運用・保守性 | 認証が断られたとき、ジョブの記録だけで、更新する秘密の名前まで分かる。コマンドは受け取った token の値しか知らないので、秘密の名前をどこから得て誰が出すかは設計で決める |
| セキュリティ | token の値を結果の JSON・ジョブの記録・PR のコメントに出さない |

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わる（`release-steps approval-check` が 401 を受けたときの `cause.kind` と `summary`。終了コードとほかの場合の結果は変わらない） |
| 重さ | 認証が切れている間、`main` へ入る PR の承認確認がすべて止まり、承認の判定とマージキューの経路が進まない。回避は秘密 `NDF_RELEASE_TOKEN` の更新で、2026-12-02 に約 9 時間かかった |
| データ | 変わらない |
| 既存の振る舞い | 承認確認が 401 を受けたときの結果の表示 |

## ドメインイベント

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | `main` へ入る PR が開かれたか更新された、または承認のコメントが書かれた | GitHub の出来事 | — | — |
| E2 | 承認確認のジョブが、秘密か `github.token` を選んで起動した | E1 | ジョブが起動できなければ止まる（ `startup_failure` 。この要求の外） | E1 |
| E3 | 承認確認が PR の情報を読んだ | E2 | 401 なら GitHub の誤りの種類で止まり、確かめる認証を示す（受け入れ条件 1〜3） | E2 |
| E4 | 承認の記録を判定した | E3 | — | E3 |
| E5 | PR に承認の状態を付けた | E4 | 付けられなければ止まる（今と同じ） | E4。E3 で止まったときは付けない（受け入れ条件 4） |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `cd plugins/ndf && uv run --frozen --project . --all-extras pytest tests/domains/release -q`（401 を返す GitHub の偽物で、承認確認の結果を確かめる） |
| 静的解析・型検査 | `uv sync --frozen --all-extras --group lint` の後に `bash scripts/check-lint.sh` |
| 手動確認 | リリース後に、手元で偽の token を `GH_TOKEN` に入れて `release-steps approval-check --root . --pr <main 宛ての PR> --production main` を打ち、`cause.kind` と `summary` が受け入れ条件 1〜3 のとおりで、token の値が出ないことを見る |

## 境界

| 区分 | 内容 |
| --- | --- |
| 行わない | 秘密の値を読む・書き換える。ワークフローの権限と token の選び方を変える |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | CI が渡す認証か、その実際の値の決まり方が、GitHub の API を読むのに合っていない可能性がある | 本文「起票者の推定」。2 回の実行の 401 | 採らない（この要求では対応しない）。2026-12-02 04:35:30 UTC の秘密の更新の後に成功へ戻ったので、その時間の秘密の値が受け付けられなかったと推定した（「今の姿」）。秘密の更新の後は成功しているので、token の決まり方は変えない |
| S2 | 承認確認の処理が、PR の情報を読める認証で動く | 本文「期待する結果」の 1 文目 | 前提（秘密の更新で満たされた。受け入れ条件 5 で退行しないことを確かめる） |

## リクエスト（原文）

<details>
<summary>Issue #5107 の本文</summary>

> ## 事象
>
> 設計 PR #5105 の CI `approval-check` が、PR を読む GitHub API で 401 Bad credentials となり失敗する。最初の HEAD と更新後の HEAD の2回とも同じ出力で、承認の有無を判定する前に止まる。
>
> ## 期待する結果
>
> 承認確認の処理が PR の情報を読める認証で実行され、承認の状態に応じた結果になる。認証に失敗したことと承認待ちを区別する。
>
> ## 再現手順
>
> 1. main 宛ての設計 PR #5105 を作成し、コミットを push する。
> 2. `release-merge-queue` 系ワークフローの approval-check を確認する。
> 3. `gh run view 46779186429 --repo devbasex/ai-plugins --job 143112570157 --log-failed` を実行する（exit=0）。
> 4. `release-steps approval-check --root . --pr 5105 --production main` の結果は status=stopped、cause.kind=unknown、GET `/repos/devbasex/ai-plugins/pulls/5105` が401、処理全体のexit=1。
>
> 先行の run 46778888369 / job 143111527468 でも同じ出力を確認した。
>
> ## 環境
>
> GitHub Actions、PR #5105、HEAD `e4049c6d2eb00935a0c0af4b35fb00600868eb0b`。NDF 11.2.0 のリポジトリ構成、2026-12-02 に確認。秘密の値は読んでいない。
>
> ## 影響
>
> 承認確認ができず、設計・リリースの承認の記録と merge queue の経路を検証できない。実装や文書のテスト合否とは別の失敗になる。
>
> ## 起票者の推定
>
> - CI が渡す認証またはその実効値の解決が、GitHub API を読むのに不適切になっている可能性がある（推した出所: 上記2 run の401）。どの設定に原因があるかは未特定。
>
> ## 由来
>
> PR #5105。relay の Codex 起動・会話登録の設計中に見つけた。受け入れ条件は runtime adaptor と会話の相関であり、CI の認証の変更は含まれないため範囲外とした。原因が未特定で、認証・認可の変更を伴う可能性があるため即時修正しない。根拠: Value 13（MVV バージョン 11）、共通原則 C1・C2。
>
> 重複検索: `approval-check 401`、`approval-check credentials` は0件、`release-steps 401` に同事象は見つからなかった（2026-12-02）。

</details>

（書き手: 起票者、日付: 2026-12-02）

> 2026-12-02 01:56 UTC、Claude 再認証後に PR #5105 の失敗ジョブを再実行した（run 46779186429 attempt 2 / job 143153729038）。同じ GitHub API GET /pulls/5105 が401 Bad credentialsで失敗した。Claude の認証確認とは別のCI認証の問題であり、権限・secretは変更していない。

（書き手: 起票者、日付: 2026-12-02。Issue のコメント）
