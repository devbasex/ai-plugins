# 既定のリファクタリング・レビューの起動: スプリントの開いている PR だけを選ぶ

## 概要

**工程「リファクタリング」と、ブランチから PR を選ぶ既定のレビューの起動は、head がスプリントブランチ・マージ先が決まったブランチ・開いている・フォークでない PR だけを対象にする。** PR を選ぶのは起動の台本でなく、`ndf refactor run`・`ndf cross-review run` の中である。照会するのは、そのコマンドが PR へ書き込むのと同じリポジトリである。対象の PR が無ければ、担当を起動せずに `precondition` で止まり、PR を作るよう示す。

例: ベースブランチが `main` のスプリントで、工程「リファクタリング」の既定の起動は次の形になる（`--scope` は台本が打つ時点に足す）。

```text
ndf refactor run --branch sprint/p9-x --base origin/main --pr-base main --required test
```

設計 PR だけがマージ済みで、スプリントの PR がまだ無いと、`ndf refactor run` は次の要約で止まる。

```text
devbasex/ai-plugins の sprint/p9-x から main への開いている PR が無い。sprint/p9-x から main への PR（Draft でよい）を作ってから、もう一度実行する
```

## 用語

工程・最終ゲートなどの語の定義は、用語集（[docs/glossary.md](../glossary.md)）の「NDF の開発ワークフロー（`ndf-workflow`）」と「NDF の cross-refactoring（`ndf-cross-refactoring`）」が正である。この文書では、次の語を次の意味で使う。

| 語 | 意味 |
| --- | --- |
| 既定の起動 | 設定 `workflow.launch.refactor`・`workflow.launch.review` が無いときに、NDF が組む差し込み `refactor`・`review` の値 |
| マージ先 | 選ぶ PR のマージ先のブランチ名。`--pr-base` に渡す。差分の起点（`--base`）とは別の値 |
| 周 | 最終ゲートが PR のブランチへ HEAD を送り、その HEAD の CI を待つ 1 回 |

## 背景

既定の起動は、起動の台本の中で `gh pr view <ブランチ名>` を打って PR を選んでいた。`gh pr view` は、開いている PR が無いとマージ済みの PR を返し、終了コード 0 で終わる。設計 PR とスプリントの PR は同じスプリントブランチを head にするので、設計 PR のマージの後でスプリントの PR が無いと、マージ済みの設計 PR が選ばれた。リファクタリングは最終ゲートで 1 時間空待ちし、レビューは別の PR のラウンドの記録で止まった（[#4716](https://github.com/devbasex/ai-plugins/issues/4716)）。

設計の主な判断と理由は次のとおりである。

| # | 決定 | 理由 |
| ---: | --- | --- |
| 1 | PR は実行するコマンドの中で、書き込みに使う GitHub の部品の `open_pulls_of_head` で選ぶ | 照会先と書き込み先が必ずそろう。台本の `gh` は、作業場所に複数のリモートがあると `gh` の規則で照会先を選び、書き込み先とずれる。フォークの同名ブランチから出した PR も除ける。照会の失敗を例外で受けるので「PR が無い」と分けられる。テストは GitHub の部品を差し替えて同じプロセスの中で確かめられる |
| 2 | レビューの `--pr-base` は、PR を作るステップと同じ差し込み `base` から決める | 共通ステップ `pr` は `gh pr create --base {{base}}` で PR を作る。同じ値から探せば、作る先と探す先が分かれない。テンプレート名や `--purpose` は PR の種類を表さない（`document-review` は設計の工程と文書の工程の両方から呼ばれ、`--purpose code` である） |
| 3 | `ndf cross-review run` も、PR を選べなければ `precondition` の結果 JSON を出し、終了コード 3 で終える | 終了コード 1 だけでは、プランが停止理由を読めず、PR を作れば進むと分からない |
| 4 | 最終ゲートは、周ごとに CI を待つ前に、PR と HEAD を標準エラーへ 1 行出す | 打ち切りはプランの側が子のプロセスを止めて起こすので、打ち切りの後には書けない。プランのステップは打ち切ったときも子の標準エラーをステップのログへ足すので、待つ前に出せば残る |
| 5 | 前のバージョンが組んで保存した既定の起動は、打ち直しのときに今の既定の起動へ組み直す | 保存した起動をそのまま使うと、版上げの後も同じ不具合で止まり続ける |

採らなかった案と理由:

- 台本の中で `gh pr list --head --base --state open` で引く: 照会先をそろえるには、起動を組む側でリポジトリを求めて渡す仕組みが必要になる。テストに子のプロセスの起動が必要になる
- PR を選ぶだけの `ndf` のサブコマンドを足し、台本から呼ぶ: ステップごとに CLI の起動が 1 回増える
- レビューの `--base` からリモート名を外してマージ先にする: 範囲が「まだレビューしていない差分」のステップでは `--base` がコミットの SHA になる

## 対象範囲

含む:

- `ndf refactor run`・`ndf cross-review run` の引数 `--pr-base` と、PR を選べなかったときの結果
- 工程「リファクタリング」と、テンプレート `design`・`document-review`・`cross-review`・`check` の既定のレビューの起動
- 最終ゲートの CI の待ちの前の出力
- 前のバージョンの既定の起動の組み直し

含まない:

- テンプレート `impl`（保存した PR の番号を読む）と `design-pr-review`（決まった設計 PR の番号を読む）の起動
- PR を作る共通ステップ `pr` の作成先
- 設定 `workflow.launch.refactor`・`workflow.launch.review` で指定した起動の中身
- 設計 PR のマージ先に `sprint.doc_prs` を効かせること

## 仕様

### 構成要素と責務

パスは `plugins/ndf/src/ndf/` からの相対で書く。

| 要素 | 責務 |
| --- | --- |
| PR を選ぶ部品（`core/converge/sprint_pr.py` の `pick`） | `GitHub.open_pulls_of_head(<ブランチ>, enough=1, base=<マージ先>)` を呼び、開いていてマージ先が合う同じリポジトリの PR の番号を返す。選べなければ理由（`Unpicked` の `summary`・`detail`）を返す。結果 JSON は作らない |
| `ndf refactor run` の入口（`domains/crossrefactor/cli.py`） | `--pr-base` を受けたら、書き込みに使う GitHub の部品で PR を選んで `--pr` の値にし、同じ部品を実行へ引き継ぐ。作業の記録の保存先（PR の番号ごとの `rf<PR>`）を決める前に選ぶ |
| `ndf cross-review run` の入口（`domains/crossreview/cli.py`・`cli_args.py`） | 同じく `--pr-base` を受けたら書き込みの部品で PR を選ぶ。`--branch` を省くと作業場所のブランチを head にする |
| 既定の起動の組み立て（`core/route/launch_scripts.py` の `review_launch`・`refactor_launch`、`core/route/__init__.py` の `review_pr_base`・`_review_value`、`progress/refactor_values.py` の `_default_launch`） | レビューは台本で包まずに `ndf cross-review run ... --branch <ブランチ> --pr-base <マージ先>` を組む。リファクタリングは範囲を読む台本（`REFACTOR_WITH_SCOPE`）で包み、`--pr-base <マージ先>` を渡す |
| 最終ゲート（`domains/crossrefactor/final_gate.py` の `run_gate`） | 周ごとに、HEAD を送った後・CI を待つ前に、標準エラーへ 1 行出す |
| 組み直し（`progress/invoke.py` の `_relaunched`、`core/route/launch_scripts.py` の `legacy_review`・`legacy_refactor`） | 打ち直しで保存した差し込みを読むとき、前のバージョンの既定の起動を今の既定の起動へ組み直す |
| 既定の起動の目印（`progress/recover.py` の `is_default_review`） | 今の形と前のバージョンの形の両方を既定のレビューの起動とみなす |

```mermaid
flowchart TD
    S["ステップを打つ"] --> R["ndf refactor run / ndf cross-review run<br/>--branch ブランチ --pr-base マージ先"]
    R --> P{"書き込みと同じリポジトリで<br/>開いている・マージ先が合う<br/>フォークでない PR"}
    P -->|1 本ある| G["その PR で走る"]
    P -->|無い| X["precondition<br/>PR を作るよう示す"]
    P -->|照会に失敗| Y["precondition<br/>照会に失敗したと示す"]
    G --> F["最終ゲート<br/>CI を待つ前に PR と HEAD を標準エラーへ"]
```

### 引数

| 引数 | 値 | 決まり |
| --- | --- | --- |
| `--pr-base <ブランチ名>` | 選ぶ PR のマージ先 | `--pr` とどちらか 1 つを必ず渡す。両方は渡せない。head は `--branch` の値 |

`--pr` を渡したときは、その番号で走り、PR を選ぶ照会をしない。

### マージ先の決め方

| 起動 | `--pr-base` の値 |
| --- | --- |
| 既定のレビュー | 差し込み `base`。テンプレートが `base` を持たなければ `default_base`（ブランチ戦略の `pr_target("sprint")`） |
| 既定のリファクタリング | ブランチ戦略の `pr_target("sprint")`。`--base`（差分の起点）を決めたのと同じブランチ名 |

`--pr-base` にはリモート名を付けないブランチ名を渡す。`--base` は差分の起点で、`<リモート名>/main` やコミットの SHA になることがあるため、マージ先に使わない。

テンプレート `design` の同じプランのレビュー、設計の工程の `design-review`、文書の工程の `docs-review` は、どれも直前の `pr` ステップが PR を作ったのと同じ `base` で探す。

### PR を選べなかったときの結果

標準出力へ 1 行の結果 JSON を出し、終了コード 3 で終える。`cause` は `{"kind": "precondition", "detail": "<下の表の値>"}` である。

| 場面 | `summary` | `cause.detail` |
| --- | --- | --- |
| 照会は成功し、PR が無い | `<リポジトリ> の <ブランチ> から <マージ先> への開いている PR が無い。<ブランチ> から <マージ先> への PR（Draft でよい）を作ってから、もう一度実行する` | `<リポジトリ> の <ブランチ> から <マージ先> への開いている PR が無い` |
| GitHub への照会が失敗した（`GitHubError`） | `<リポジトリ> の <ブランチ> から <マージ先> への PR を探す GitHub への照会に失敗した` | 例外の文。空白だけなら `GitHub への照会が失敗した（説明が空）` |
| GitHub の認証を取得できない | `<リポジトリ> の PR を探す GitHub の認証を取得できない` | 例外の文。空なら要約と同じ文 |

案内は PR を選ぶのに使ったのと同じブランチとマージ先から組む。`--purpose` は使わない。

### GitHub への問い合わせの回数

PR を選ぶ照会は、既定の起動 1 回につき 1 回である。通常は GraphQL のリクエスト 1 件で、head とマージ先が同じ開いている PR を 1 ページ（100 件）読む。最初のページに同じリポジトリの PR が無く続きのページがあるときだけ、ページごとに 1 件増える。上限は `github.list-pages`（`contracts/limits/github.list-pages.json`）で、超えると `GitHubError` になり照会の失敗として止まる。

### 最終ゲートの待ちの出力

周ごとに CI を待ち始める前に、標準エラーへ次の 1 行を出す。周の番号は 1 から数え、`--max-fix` に 1 を足した回数まで回る。

```text
最終ゲート: PR #<番号> の HEAD <SHA> の CI を待つ（<周> 周目）
```

ステップが上限で打ち切られても、この行はステップのログ（`<状態の保存先>/steps/<ステップ>.log`）に残る。

### 前のバージョンの既定の起動の組み直し

打ち直し（`ndf progress retry`）で保存先の `values.json` を読むとき、次の 2 つをどちらも満たす `review`・`refactor` の値だけを組み直す。

| 条件 | 内容 |
| --- | --- |
| 形 | 値が前のバージョンの既定の起動（`LEGACY_REVIEW_WITH_PR`・`LEGACY_REFACTOR_WITH_PR` の台本と引数の並び）と一致する。`review` は後ろに `--round-pool <区分>` が付いた形も一致とみなす |
| 設定 | 今のプロジェクトの設定に、その値を差し替える設定（`workflow.launch.review`・`workflow.launch.refactor`）が無い |

組み直し方:

- 最初に組むときと同じ関数で組み直す（`review` は `route.launch_values` と `_fill_review`、`refactor` は `refactor_values.fill`）
- ブランチと `--round-pool <区分>` は保存した値を引き継ぐ。差分の起点とマージ先は今の規則で求め直す（リファクタリングの起点は cross-refactoring-scope-base-and-resume.md（`docs/specifications/cross-refactoring-scope-base-and-resume.md`。#6129 で消した。git の履歴にある） の規則）
- 組み直した値を `values.json` へ書き直す。止まった工程の進捗の記録とほかの差し込みは残す
- 標準エラーへ、組み直したことと、前の実行と別の PR になれば前の PR の作業の記録を引き継がないことを 1 行で出す

前のバージョンの台本は目印として残すだけで、その形で起動はしない。

### 常に成り立つ条件

| # | 条件 |
| --- | --- |
| I1 | `--pr-base` で選ぶ PR は、照会の時点で開いていて、マージ先が `--pr-base` で、head が `--branch` で、書き込みと同じリポジトリのものである |
| I2 | PR を選べなければ、担当（提案・レビュー）を起動せず、コミットも push もしない |
| I3 | 既定のレビューの起動では、PR を作るステップの `--base` とレビューの `--pr-base` が同じ差し込み `base` から決まる |
| I4 | 設定で差し替えた起動は、前のバージョンの既定の起動と同じ形でも組み直さない |

## エラー処理

| 場合 | 結果 |
| --- | --- |
| 開いている PR が無い（マージ済みだけ・別のマージ先だけ・フォークの同名ブランチだけ） | `precondition`（終了コード 3）。PR を作るよう示す |
| GitHub への照会が失敗した・認証を取得できない | `precondition`（終了コード 3）。PR を作るよう書かない |
| `--pr` と `--pr-base` の両方か、どちらも無い | 引数の誤り |

## 運用

- スプリントの PR を作らずに工程を流していたスプリントは、`precondition` で止まる。スプリントの PR（Draft でよい）を作ってから流し直す
- 作業場所に複数のリモートがあり、`gh` の既定の照会先が NDF のリモートと違うと、共通ステップ `pr` は `gh` の既定のリポジトリに PR を作る。その場合、PR を選ぶのは書き込み先と同じリポジトリなので、別のリポジトリの PR を使わずに `precondition` で止まる
- 前の実行がマージ済みの設計 PR を選んでいて、組み直した起動がスプリントの PR を選んだときは、作業の記録の保存先が違うので前の記録を引き継がず、提案から始める。前の実行が送ったコミットはスプリントブランチに残る

## テスト観点

テストは `plugins/ndf/tests/core/converge/test_sprint_pr.py`・`tests/domains/crossrefactor/test_refactor_cli.py`・`tests/domains/crossrefactor/test_gate_and_probe.py`・`tests/domains/crossreview/test_crossreview_run.py`・`tests/route/test_refactor_gate.py`・`tests/route/test_templates.py`・`tests/progress/test_invoke.py`・`tests/progress/test_invoke_refactor.py`・`tests/progress/test_recover.py` にある。GitHub の部品は偽物に差し替え、同じプロセスの中で確かめる。

- 開いている PR が無いとき、2 つのコマンドが担当を起動せずに `precondition` を返し、`summary` が `--branch` から `--pr-base` への PR を作るよう書く。`ndf cross-review run` の終了コードは 3 になる
- 照会の失敗では `summary` が照会の失敗を書き、`cause.detail` に例外の文（空なら固定文）を載せる
- PR を選ぶ照会と PR への書き込みに同じリポジトリの部品を使う
- 開いている PR がフォークの同名ブランチのものか、別のマージ先のものしか無ければ止まる
- マージ済みの PR と開いている PR が両方あるとき、フォークの PR が先頭に来るときも、同じリポジトリの開いている PR で走る
- `--pr` を渡したときはその番号で走り、照会しない
- 設計の工程のレビューは、`--purpose` によらず、同じ `base` で作った開いている設計 PR を選ぶ。`sprint.doc_prs` が `base` でも `sprint` でも、作る先と探す先が同じ値になる
- テンプレートごとの `--purpose` は変わらない（`design`・`design-pr-review` は `design`、ほかは `code`）
- 最終ゲートが CI を待つ前に、PR の番号と HEAD の SHA を含む行を標準エラーへ出す
- 前のバージョンの起動を保存した工程を打ち直すと今の起動に組み直し、リファクタリングの `--base` は保存した `--base main` でなく今の起点になる。`--round-pool` の区分を引き継ぐ。設定に同じ形の起動を書いたプロジェクトでは組み直さない
- `is_default_review` は前のバージョンの形も既定の起動とみなす

## 関連リンク

- [#4716](https://github.com/devbasex/ai-plugins/issues/4716)（この仕組みを決めた課題）・PR [#5547](https://github.com/devbasex/ai-plugins/pull/5547)（スプリントの PR）
- cross-refactoring-scope-base-and-resume.md（`docs/specifications/cross-refactoring-scope-base-and-resume.md`。#6129 で消した。git の履歴にある）（リファクタリングの起点と再開の判定）
- cross-refactoring-final-gate-rerun.md（`docs/specifications/cross-refactoring-final-gate-rerun.md`。#6129 で消した。git の履歴にある）（最終ゲートで止まった実行の再開）
- [ndf-stage-plan-work-prompts.md](ndf-stage-plan-work-prompts.md)（工程のプランの差し込みと、リファクタリングの既定の起動）
- [#3653](https://github.com/devbasex/ai-plugins/issues/3653)・[#4167](https://github.com/devbasex/ai-plugins/issues/4167)（PR の作成先と `gh` の照会先のずれ。やらないと決めて閉じた）
