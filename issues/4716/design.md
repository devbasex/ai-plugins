# 工程「リファクタリング」「コードレビュー」: スプリントの開いている PR だけを対象にし、無ければ走らずに止まる（#4716）

これまで、2 つの工程の既定の起動は PR をブランチ名だけで選んでいたため、スプリントの PR が無いときにマージ済みの設計 PR を対象に走り、最終ゲートが 1 時間空待ちするか、別の PR のラウンドの記録で止まっていた。この設計では、PR を選ぶ処理を起動の台本から `ndf refactor run`・`ndf cross-review run` の中へ移す。2 つのコマンドは、書き込みに使うのと同じリポジトリで、開いていて、マージ先が起動の時に決めたブランチで、フォークでない PR だけを選び、無ければ走る前に `precondition` で止まるようにする。あわせて、最終ゲートが CI を待つ前に、待つ PR と HEAD を標準エラーへ 1 行出し、打ち切られた後もステップのログから読めるようにする。採らなかった案は「決定の記録」に、外部の調査は末尾にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-4716-requirements.md](requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

この文書で使う 3 つの語は次のとおりである。

- 決定の根拠に挙げる「Value <番号>」は、このリポジトリの判断基準を定めた文書（プロジェクト MVV、[.ndf/mvv.md](../../.ndf/mvv.md) のバージョン 11）の Value の番号である
- モードは、変更の目的物で決まる工程の並びである。`standard` は本番の振る舞いを変える通常の変更、`legacy-refactor` はテストの少ない既存コードの構造の変更である（[workflow-modes.md](../../plugins/ndf/skills/development-workflow/references/workflow-modes.md)）
- conductor は、スプリントを受け持ち、工程を順に流す AI である（[用語集](../../docs/glossary/ndf-workflow.md)）

既定の起動は、ステップを打つ時点に PR の番号を読む起動の台本（シェルの本文）で組まれていた。この設計で変えるのは、ブランチから PR を引く 2 つの台本（PR を選ぶ処理を実行するコマンドの中へ移す）と、最終ゲートの CI の待ちである。

```mermaid
graph LR
    subgraph 起動の台本 launch_scripts.py
        RF[REFACTOR_WITH_PR<br>リファクタリング]
        RV[REVIEW_WITH_PR<br>コードレビューなど]
        SV[REVIEW_WITH_SAVED_PR<br>REVIEW_WITH_PR_URL<br>変えない]
    end
    GH[gh pr view ブランチ名<br>開いている PR が無ければ<br>マージ済みの PR を返す]
    RF --> GH
    RV --> GH
    RF --> RUN[ndf refactor run --pr]
    RUN --> FG[最終ゲート<br>final_gate.run_gate<br>CI を待つ]
    RV --> CR[ndf cross-review run --pr]
```

| 台本 | 使うテンプレート | これまでの PR の選び方 |
| --- | --- | --- |
| `REFACTOR_WITH_PR` | `cross-refactoring`（ステップ `refactor`） | `gh pr view <ブランチ名> --json number` の番号を使い、番号が読めなければ `precondition` で止まっていた |
| `REVIEW_WITH_PR` | `design`・`document-review`・`cross-review`・`check` | 同じく `gh pr view <ブランチ名>` の番号を使い、読めなければ結果 JSON を出さずに終了コード 1 で終わっていた |
| `REVIEW_WITH_SAVED_PR`・`REVIEW_WITH_PR_URL` | `impl`・`design-pr-review` | 保存した番号か決まった設計 PR の番号を使っていた。この事象は起きないので、この設計でも変えない |

`gh pr view <ブランチ名>` は、開いている PR が無いとマージ済みの PR を返し、終了コードは 0 だった。`gh pr view release/v11.3.3` はマージ済みの #5325 を返した（外部の調査の LIB1）。

**根本原因:** 2 つの台本が、PR を head のブランチ名だけで選び、開いているかとマージ先を見ていなかった。設計 PR とスプリントの PR は、同じスプリントブランチを head にする。そのため、設計 PR のマージの後でスプリントの PR が無いと、マージ済みの設計 PR が選ばれ、「PR が無い」の停止に当たらなかった。

最終ゲートの CI の待ち（[final_gate.py の `run_gate`](../../plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py)）は、待つ PR と HEAD を出力しないまま待っていた。プランのステップは、上限で打ち切ったときも子の標準エラーをステップのログ（`<状態の保存先>/steps/<ステップ>.log`）へ足す（[steps.py の `run`](../../plugins/ndf/src/ndf/core/plan/steps.py)）。ただし、`run_gate` が待つ間に標準エラーへ何も出さないので、足す行が無かった。

## 文脈と制約

- 前提 1: 同じ head とマージ先の組で開いている PR は、GitHub では同時に 1 本しか作れない（要求仕様の「前提」）
- `ndf refactor run`・`ndf cross-review run` の既存の引数は変えない。この設計では、`--pr` の代わりに渡せる引数 `--pr-base` を 1 つ足す（決定 1。要求仕様の「影響」の公開インタフェースの行に、設計で足したことを書いた）
- 工程「設計」のプランの中のレビューは、これまでと同じく、そのプランの中で作った開いている設計 PR を対象にする（受け入れ条件 6）
- 設定 `workflow.launch.refactor`・`workflow.launch.review` で起動を指定したリポジトリの起動の中身には触れない
- マージ先のブランチは、ブランチ戦略の設定（`.ndf/project.json` の `branch_strategy`）が PR の種類ごとに決める（[branch_strategy.py の `pr_target`](../../plugins/ndf/src/ndf/core/branch_strategy.py)）
- 起動の台本は、macOS 標準の Bash 3.2 でも動く形を保つ（`REFACTOR_WITH_PR` の説明に書いた決まり。#3908）
- PR を作るステップ（[steps.json](../../plugins/ndf/contracts/templates/parts/steps.json) の共通ステップ `pr`。`impl`・`design`・`fix`・`close` が使う）の作成先と照会先のリポジトリは変えない。作業場所のリモートと `gh` の既定の照会先がずれる問題は、次の 2 つで扱った。どちらも「実際の運用で起きた記録が無い」として、2026-11-29 にやらないと決めて閉じている
  - テンプレートの `gh` の呼び出しに宛先を明示する（[#3653](https://github.com/devbasex/ai-plugins/issues/3653) ）
  - 即時修正の PR 操作を push と同じリポジトリで行う（[#4167](https://github.com/devbasex/ai-plugins/issues/4167) ）

## 解き方の全体像

この設計では、PR を選ぶ処理を台本から外し、`ndf refactor run` と `ndf cross-review run` の中で行う。2 つのコマンドは、`--pr` の代わりに `--pr-base <マージ先>` を受けたとき、「head が `--branch` のブランチ・マージ先が `--pr-base`・開いている・フォークでない」の 4 つで PR を選ぶ。照会するリポジトリは、そのコマンドが PR へ書き込むのと同じリポジトリである。

```mermaid
graph LR
    S[ステップを打つ] --> RUN[ndf refactor run / ndf cross-review run<br>--branch ブランチ --pr-base マージ先]
    RUN --> L{GitHub.open_pulls_of_head<br>書き込みと同じリポジトリで<br>開いている・マージ先が合う<br>フォークの PR を除く}
    L -->|1 本ある| GO[その PR で走る]
    L -->|無い| STOP[precondition<br>ブランチからマージ先への PR を<br>作るよう示す]
    L -->|照会に失敗| STOP2[precondition<br>照会に失敗したと示す]
    GO --> FG[最終ゲート]
    FG --> LOG[CI を待つ前に<br>PR と HEAD を標準エラーへ]
```

この設計の後は、次のようになる。

- 既定のレビューの起動は、台本（`REVIEW_WITH_PR`）を使わず、`ndf cross-review run ... --branch <ブランチ> --pr-base <マージ先>` を直接打つ。既定のリファクタリングの起動の台本（`REFACTOR_WITH_PR`）は、範囲を `git diff` で求める役目だけを残し、`gh` を打たずに `--pr-base <マージ先>` を渡す
- 起動を組む側は、そのプランの差し込み `base` をマージ先として `--pr-base` に渡す（決定 2）。差し込みは、プランを組むときにテンプレートの `{{…}}` へ入れる値で、`values.json` に保存される。`base` は、同じ工程で PR を作る共通ステップ `pr` が `gh pr create --base` に渡す値と同じなので、PR を作る先と探す先が 1 つの値から決まる
- PR が無いときの案内は、PR を選ぶのに使ったのと同じブランチとマージ先を示し、「<ブランチ> から <マージ先> への PR を作ってから打ち直す」と書く。案内と選択が同じ値から決まるので、選べなかった PR と違う種類の PR を作るよう案内することが無い
- 2 つのコマンドの止まり方を、どちらも `precondition` の結果 JSON と終了コード 3 にそろえる
- 前のバージョンで組んで保存した既定の起動も、打ち直しのときに、この変更の後の既定の起動に組み直す（決定 5）
- 最終ゲートは、CI を待つ周（入出力のコントラクトで定義する）ごとに、待つ PR の番号と送った HEAD の SHA を標準エラーへ 1 行出す。打ち切られても、その行がステップのログに残る

## 入出力のコントラクト

この設計では、`ndf refactor run` と `ndf cross-review run` に、`--pr` の代わりに渡せる引数を 1 つ足す。

| 引数 | 値 | 決まり |
| --- | --- | --- |
| `--pr-base <ブランチ名>` | 選ぶ PR のマージ先のブランチ名 | `--pr` とどちらか 1 つを必ず渡す。両方は渡せない。head は `--branch` の値である（`ndf cross-review run` で `--branch` を省くと、今と同じく作業場所のブランチ） |

`--pr` を渡したときの振る舞いは変えない。`--pr-base` で PR を選べなかったときは、次の結果 JSON を標準出力へ 1 行出し、終了コード 3 で終える。3 は、終了コードの表（[exit-codes.json](../../plugins/ndf/contracts/facts/exit-codes.json)）が停止理由 `precondition` に割り当てた値で、結果 JSON を出す既存の仕組み（`result.emit`）が停止理由から決める。

| 場面 | `summary` | `cause.detail` |
| --- | --- | --- |
| 照会は成功し、開いていてマージ先が合う同じリポジトリの PR が無い | リポジトリ・ブランチ・マージ先を示し、そのブランチからそのマージ先への PR を作ってから打ち直すよう書く | 固定文「<リポジトリ> の <ブランチ> から <マージ先> への開いている PR が無い」 |
| GitHub への照会が失敗した（認証切れ・ネットワークなど。`GitHubError`） | リポジトリ・ブランチ・マージ先を示し、GitHub への照会に失敗したと書く。PR を作るよう書かない | 例外の文。空白だけなら固定文「GitHub への照会が失敗した（説明が空）」 |

`cause` は `{"kind": "precondition", "detail": "<上の表の値>"}` の形である。結果 JSON の `cause` の既存の形（[causes.py の `build`](../../plugins/ndf/src/ndf/contracts/causes.py)）を変えない。結果のスキーマ（[result.schema.json](../../plugins/ndf/contracts/schemas/result.schema.json) の `cause`）は `detail` に空白以外の文字を求めるので、どちらの場面も空にならない値を決めておく。`summary` で場面を分けるので、照会の失敗を「PR が無い」と取り違えない。

最終ゲートの「周」は、PR のブランチへ HEAD を送り、その HEAD の CI を待つ 1 回である（[final_gate.py の `run_gate`](../../plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py) の繰り返しの 1 回）。CI のテストが落ちて修正担当が直すと、直した HEAD を送り直して次の周になる。周は `--max-fix` の値に 1 を足した回数まで回る。CI の状態を問い合わせる回数ではない。この設計では、各周で CI を待ち始める前に、標準エラーへ次の形の 1 行を出す。周の番号は 1 から数える。

```text
最終ゲート: PR #<番号> の HEAD <SHA> の CI を待つ（<周> 周目）
```

## 決定の記録

### 決定 1: マージ済み・別のマージ先・別のリポジトリ・フォークの PR を選ばないため、PR は実行するコマンドの中で、書き込みと同じリポジトリから既存の部品で選ぶ

- 質問: スプリントの PR をどう選ぶか。台本の中で `gh` で引くか、実行するコマンドの中で引くか
- 選んだ案: `ndf refactor run` と `ndf cross-review run` は、`--pr-base <マージ先>` を受けたら `GitHub.open_pulls_of_head(<ブランチ>, enough=1, base=<マージ先>)` を呼んで PR を選ぶ（[github.py](../../plugins/ndf/src/ndf/adapters/github.py) ）。呼ぶのは、それぞれが PR へ書き込むのに使う GitHub の部品である。この関数は、照会の時点で開いている PR とマージ先に絞る（`states: [OPEN]` と `baseRefName`）。フォークの同名ブランチから出した PR を除き、新しい順に返す。`ndf ci` がブランチとマージ先から PR を選ぶ処理（[ci_cli.py](../../plugins/ndf/src/ndf/ci_cli.py)）が同じ関数を使っている
- 理由:
  - 照会先と書き込み先が必ずそろう。`ndf refactor run` は作業場所に設定した NDF のリモートからリポジトリを求めて PR へ書き込む（[drive.py の `Ports.github`](../../plugins/ndf/src/ndf/domains/crossrefactor/drive.py)）。台本の `gh` は、リポジトリを省くと `gh` の規則で照会先を選ぶ（`gh repo set-default` の設定や、`upstream` という名前のリモートを優先する）。作業場所に複数のリモートがあると、照会先と書き込み先がずれ、スプリントの PR があっても止まるか、別のリポジトリの同じ番号の PR へコメントを書く。同じ部品で照会すれば、このずれは起きない
  - フォークの PR を除ける。head をブランチ名だけで絞ると、同じ名前のブランチを持つフォークから同じマージ先へ出した PR も候補になる。除いた後に残るのは同じリポジトリの同じ head とマージ先の組で開いている PR で、前提 1 により多くとも 1 本である
  - 照会の失敗を例外（`GitHubError`）で受けるので、「PR が無い」と照会の失敗を確実に分けられ、結果 JSON の説明も空にならない
  - 選び方の判断をコマンドの中に置くので、テストは GitHub の部品を差し替えて同じプロセスの中で確かめられる。台本の中で `gh` を引く形では、テストのたびにシェルと偽の `gh` を子のプロセスとして起動することになる
  - 本番でも、ステップごとに `gh` を 1 回起動していたのが無くなる。PR を探す処理を呼ぶ回数は、これまでと同じく既定の起動 1 回につき 1 回である。GitHub への API のリクエストの数は、次のとおりである
    - 通常は 1 件である。1 件の GraphQL のリクエストで、head とマージ先が同じ開いている PR を 1 ページ（100 件）読む
    - 2 件以上になるのは、最初のページに同じリポジトリの PR が 1 本も無く、続きのページがあるときだけである。`enough=1` はフォークを除いた後の件数なので、同じ名前のブランチから出したフォークの PR が 100 件以上先に並ぶと、次のページを読む。読むページごとにリクエストが 1 件増える
    - 上限は `github.list-pages`（`contracts/limits/github.list-pages.json` の 50 ページ）である。超えると途中で切らずに `GitHubError` で止まり、照会の失敗として `precondition` になる
    - これまでの `gh pr view` はフォークの PR を除かなかった。この設計で次のページを読むのは、これまでの `gh pr view` ならフォークの PR を取り違えていた場面だけである
- 採らなかった案: 台本の中で `gh pr list` で引く。引数は `--repo <リポジトリ> --head <ブランチ> --base <マージ先> --state open --json number,isCrossRepository` である（照会先をそろえるには、起動を組む側でリポジトリを求めて渡す仕組みが必要になる。標準エラーが空のときの扱いもシェルで持つ。テストは子のプロセスの起動が必要になる）
- 採らなかった案: `gh pr view <ブランチ名> --json number,state,baseRefName` で引き、状態とマージ先を台本の中で比べる（開いている PR が無いと、マージ済みの 1 本しか返らない。マージ先が違う開いている PR しか無いときも同じである。どちらも選び直せない）
- 採らなかった案: PR を選ぶだけの `ndf` のサブコマンドを足し、台本から呼ぶ（ステップごとに CLI の起動が 1 回増える）
- 代償: 2 つのコマンドに引数 `--pr-base` が増える。フォークから出したスプリントの PR は対象にできない。スプリントの PR は同じリポジトリのブランチから出すので、この代償には当たらない
- 作り方: 既存の部品を使う（`GitHub.open_pulls_of_head`）。2 つのコマンドが共通で呼ぶ選択の関数を、新しいファイル `core/converge/sprint_pr.py` に 1 つだけ置く。この関数が既存の部品で照会し、選べなかったときの理由の文を組む。2 つのコマンドの側は、この関数を呼ぶだけにする（詳細設計書の「PR を選ぶ部品」）
- 比べた候補: LIB1 / LIB2（外部の調査）と、既存の部品
- 根拠: Value 3「同じ手順は毎回同じ結果になる」・Value 7「不具合が根本原因から直される」・Value 11「重複と冗長が無い」（MVV バージョン 11）

### 決定 2: PR を作る先と探す先がずれないよう、`--pr-base` は PR を作るステップと同じ差し込み `base` から決める

- 質問: 絞り込むマージ先を、どの値から決めるか
- 選んだ案: 既定のレビューとリファクタリングの起動を組む側が、そのプランの差し込み `base` を `--pr-base` に渡す。組む側は [route/\_\_init\_\_.py の `_review_value`](../../plugins/ndf/src/ndf/core/route/__init__.py) と、`refactor_launch` を呼ぶ側である。`base` は、リモート名を付けないブランチ名のまま渡す。`base` が差し込みに無いテンプレートでは、今の `_review_value` と同じく `default_base`（ブランチ戦略のスプリントの PR のマージ先）で補う。PR の種類をテンプレート名や工程のステップから別に求めることはしない
- 理由: レビューする PR は、どれも共通ステップ `pr`（[pr.json](../../plugins/ndf/contracts/templates/pr.json) と [steps.json](../../plugins/ndf/contracts/templates/parts/steps.json)）が `gh pr create --base {{base}}` で作る。その `base` は、プランを組むときに `route.derived_locally` が補う。差し込みが無ければ `default_base`、つまり `pr_target("sprint")` になる。レビューの `--pr-base` も同じ差し込みから決めれば、作る先と探す先は必ず同じ値になる。次の 3 つの組み合わせのどれでも成り立つ
  - テンプレート `design`: 同じプランの中で、ステップ `pr` が `{{base}}` に設計 PR を作り、同じプランのレビューが同じ `{{base}}` で探す
  - 設計の工程（[design.json](../../plugins/ndf/contracts/workflow/stages/design.json)）の `design-review`: 直前の設計のプランと同じ規則で補った `base` で、設計 PR を探す
  - 文書の工程（[document-review.json](../../plugins/ndf/contracts/workflow/stages/document-review.json)）の `docs-review`: 直前のステップ `docs-pr` が `pr` プランで作ったスプリントの PR を、同じ規則で補った `base` で探す
- 設定 `sprint.doc_prs` について: ブランチ戦略の `pr_target("doc")` は、`sprint.doc_prs` が `sprint` のとき、設計 PR のマージ先をスプリントブランチにする。しかし、今のプランの組み立ては `pr_target("doc")` を呼ばない。設計 PR も `base`（既定は `pr_target("sprint")`）に作っている。この設計でレビューの側だけを `pr_target("doc")` にすると、`sprint.doc_prs` が `sprint` のプロジェクトで困る。作る先（ベースブランチ）と探す先（スプリントブランチ）が分かれ、プランが直前に作った PR を見つけられずに止まる。そのため、レビューの側でも `pr_target("doc")` を使わない。設計 PR のマージ先に `sprint.doc_prs` を効かせる変更は、この不具合の範囲の外である。行うときは、プランの差し込み `base` を 1 か所で変えれば、作る先と探す先が一緒に変わる
- `--purpose` との関係: `ndf cross-review run` の `--purpose`（`design` か `code`）は、レビューの観点を決める既存の値で、この設計では変えない。テンプレート `document-review` には今も `--purpose code` が渡る（[launch_scripts.py の `review_command`](../../plugins/ndf/src/ndf/core/route/launch_scripts.py) ）。そのため、`--purpose` は PR の種類を表さない。PR を選ぶ条件と、PR が無いときの案内は、どちらも `--branch` と `--pr-base` だけから決め、`--purpose` を使わない
- 差分の起点との違い: `ndf refactor run`・`ndf cross-review run` の起動に渡す `--base` の値は、差分を比べる起点である。`<リモート名>/main` やコミットの SHA になることがあるため、PR を選ぶマージ先のブランチ名には使えない。`--pr-base` には、起点にする前のブランチ名（差し込み `base`）を渡す
- 採らなかった案: レビューの `--base` の値からリモート名を外してマージ先にする（範囲が「まだレビューしていない差分」（`unreviewed_diff`）のステップでは、`--base` がコミットの SHA になる。前回のレビューが見終えた位置である。そこからブランチ名は得られない）
- 採らなかった案: マージ先で絞らず、開いているかだけで選ぶ（受け入れ条件 3 のとおり、ベースブランチと違うマージ先の PR を選んでしまう）
- 採らなかった案: テンプレート名か工程のステップから PR の種類（`sprint`・`doc`）を決め、`pr_target` でマージ先を求める（PR を作るステップは種類を使わず `base` に作る。そのため、`sprint.doc_prs` が `sprint` のプロジェクトで作る先と探す先が分かれる。テンプレート `document-review` は設計の工程と文書の工程の両方から呼ばれる。テンプレート名では種類も決まらない）
- 採らなかった案: PR が無いときの案内を `--purpose` から決める（`document-review` は `--purpose code` である。設計 PR を探す起動でも、スプリントの PR を作るよう案内してしまう）
- 代償: 既定のレビューの起動の並びが、台本で包んだ形から、`--branch` と `--pr-base` を足したコマンドそのものに変わる。組み立てた並びの形で既定の起動を見分ける箇所（[recover.py](../../plugins/ndf/src/ndf/progress/recover.py) の既定の起動の目印）も、同じ形に合わせて変える必要がある。前のバージョンの形の扱いは決定 5 にある
- 根拠: Value 4「どのプロジェクトでもそのまま使える」・Value 9「責務の分かれた設計で作られる」（MVV バージョン 11）

### 決定 3: 止まった理由を結果から読めるよう、レビューでも PR が無いときに `precondition` の結果 JSON を出す

- 質問: レビューの起動が PR を選べなかったとき、これまでどおり終了コード 1 だけで終えるか、結果 JSON を出すか
- 選んだ案: `ndf cross-review run` が、`ndf refactor run` と同じく、`precondition` の結果 JSON を標準出力へ出して終了コード 3 で終える。`summary` と `cause.detail` は、PR が無い場合と照会に失敗した場合で分ける（入出力のコントラクトの表）
- 理由: 受け入れ条件 2 は停止理由 `precondition` で止まることを求める。終了コード 1 だけでは、プランが停止理由を読めず、conductor が PR を作れば進めると分からない。同じファイルの `REVIEW_WITH_PR_URL` もすでに `precondition` の結果 JSON で止まっており、形がそろう
- 採らなかった案: 終了コード 1 のままにし、プランの側で終了コードを `precondition` に読み替える（プランの読み替えは起動ごとの意味を知らず、ほかの終了コード 1 の失敗と区別できない）
- 代償: これまで終了コード 1 で止まっていたレビューのステップが、終了コード 3 の停止になる。終了コードだけを見ている呼び手は無いことを、詳細設計で `grep` により確かめる
- 根拠: Value 1「人の判断を、読み切れる量の大事な所だけにする」・Value 3「同じ手順は毎回同じ結果になる」（MVV バージョン 11）

### 決定 4: 打ち切られた後に何を待っていたかを読めるよう、最終ゲートは CI を待つ前に PR と HEAD を標準エラーへ出す

- 質問: 待っている PR と HEAD を、どこに残すか
- 選んだ案: 最終ゲートの CI の待ちの前に、周ごとに、PR の番号・送った HEAD の SHA・周の番号を標準エラーへ 1 行出す。プランのステップは、上限で打ち切ったときも子の標準エラーをステップのログへ足すので、打ち切りの後にログから読める
- 理由: 打ち切りはプランの側が子のプロセスを止めて起こすので、`ndf refactor run` は打ち切りの後に何も書けない。待つ前に出しておけば、打ち切られても残る。標準エラーをステップのログへ足す仕組みは既にあり、新しい保存先は不要である
- 採らなかった案: 打ち切りの結果の `summary` に待っていた PR と HEAD を載せる（打ち切りの結果を作るのは汎用のプランの仕組みで、子の中身を知らない。子の出力を読み解く仕組みを足すことになる）
- 採らなかった案: 状態ファイルに待っている PR と HEAD を書く（状態ファイルは再開のための記録で、打ち切りの理由を調べる人が読む場所ではない）
- 代償: 最終ゲートの周ごとに標準エラーへ 1 行増える
- 根拠: Value 1「人の判断を、読み切れる量の大事な所だけにする」・Value 13「確かめたことだけが済んだとされる」（MVV バージョン 11）

### 決定 5: 版上げの前に止まった工程を止まった所から続けられるよう、保存した前のバージョンの既定の起動は、打ち直しのときに今の既定の起動へ組み直す

- 質問: 前のバージョンが組んで保存した既定の起動（`gh pr view <ブランチ名>` で PR を引く台本）を持つ工程を、版上げの後に打ち直したとき、どう扱うか
- 今の振る舞い: 打ち直し（`ndf progress retry`）は、止まった工程の保存先にある `values.json` の差し込みをそのまま使う（[invoke.py の `_prepared`](../../plugins/ndf/src/ndf/progress/invoke.py)）。そのため、何もしなければ前のバージョンの台本のまま走り、マージ済みの PR を選ぶ不具合が残る。recover.py の既定の起動の目印（`is_default_review`）も今の形とだけ比べるので、前のバージョンの起動を既定の起動と見分けられない
- 選んだ案: 打ち直しで保存した差し込みを読むとき、次の 2 つをどちらも満たす `review`・`refactor` の値だけを組み直す
  - 形の条件: 値が、この変更の前の既定の起動の形と一致する。形は、この変更の前の `REVIEW_WITH_PR`・`REFACTOR_WITH_PR` の台本の本文と引数の並びで、見分けるための目印として残す。`review` の値は、後ろに区分の引数 `--round-pool <区分>`（`plan_runs.pool_values` が付ける）が付いた形も一致とみなす
  - 設定の条件: 今のプロジェクトの設定に、その値を差し替える設定（`workflow.launch.review`・`workflow.launch.refactor`）が無い。`values.json` は値が既定の起動か設定の起動かを記録していないので、今の設定で判断する。前の既定の起動と同じコマンドを設定に書いた利用者の起動は、設定があるので組み直さない
- 組み直し方:
  - 値は、最初に組むときと同じ関数で組み直す。`review` は `review_launch` と、範囲が「まだレビューしていない差分」のステップの `_fill_review`、`refactor` は `refactor_values.fill` である
  - ブランチは保存した値を引き継ぐ。`--base`（差分の起点）とマージ先は引き継がず、今の規則で求め直す。保存した `--base main` を引き継ぐと、古い手元の `main` からの範囲を使い続けるためである
  - リファクタリングの差分の起点は、#4634 の設計（[issue-4634-design.md](../4634/design.md) ）の決定 1 の規則（リモート追跡ブランチを先に使う）で求まる
  - 保存した `review` の値に `--round-pool <区分>` があれば、同じ区分を組み直した値の後ろに付ける。止まる前と違う区分でラウンドを数えないためである
  - 組み直した値は `values.json` へ書き直す。止まった工程の進捗の記録と、保存先のほかの差し込みはそのまま残す
  - recover.py の `is_default_review` は、設定の条件を満たし、この変更の後の形か前のバージョンの形に一致するものを既定の起動とみなす
- 続きから始まるか: 組み直した起動で、子のコマンドがどこから続けるかは、子のコマンドの記録の決まりに従う
  - `ndf refactor run` の作業の記録は、PR の番号ごとの保存先（`rf<PR>`。[workspace.py の `root_of`](../../plugins/ndf/src/ndf/domains/crossrefactor/workspace.py)）にある。選んだ PR が前の実行と同じなら、その記録から続けるかを #4634 の設計の決定 3（結果を変える引数の比べ方）が決める
  - 前の実行がマージ済みの設計 PR を選んでいて、今回スプリントの PR を選んだときは、保存先が違うので前の記録を引き継がず、提案から始める。前の記録は、マージ済みの PR を対象にした、最終ゲートを通りようのない実行のものである。前の実行が適用して送ったコミットは、同じスプリントブランチに残るので失われない。やり直すのは、適用していなかった提案だけである
  - 打ち直しの出力（標準エラー）には、前のバージョンの起動を組み直したことと、選んだ PR が前の実行と違えば前の作業の記録を引き継がないことを 1 行で出す
- 理由: Value 3 は「版上げ・再起動・セッションの入れ替えをまたいでも、進行中の作業と人の回答は失われず、止まった所から続く」を求める。保存した起動をそのまま使うと、版上げの後も同じ不具合で止まり続け、止まった所から進めない。同じ保存先から再開する回に今のテンプレートで判定し直す前例（記録済みの値の `uses_released`。#4513）があり、同じ場所で組み直せる
- 採らなかった案: 保存した起動をそのまま使う（前のバージョンの不具合が、版上げの後も同じ工程で続く）
- 採らなかった案: 保存先を捨てて工程の最初から組み直す（止まった工程の記録と、ほかの差し込みの値まで失う）
- 採らなかった案: 保存した `--base` を引き継いで組み直す（リファクタリングでは、#4634 で直す前の古い起点の範囲を使い続ける）
- 採らなかった案: 設定で差し替えた起動も組み直す（利用者が書いた起動で、NDF は中身を知らない。「文脈と制約」のとおり触れない）
- 代償: 前のバージョンの起動の形を目印として持ち続ける。持つのは形を比べるための値だけで、その形で起動はしない。前の実行がマージ済みの PR を選んでいた場合、適用していなかった提案はやり直しになる
- 根拠: Value 3「同じ手順は毎回同じ結果になる」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く（工程「リファクタリング」と、ブランチから PR を引く既定のレビューの起動を使うすべてのリポジトリ）
- **プロジェクトごとに違うもの**: マージ先のブランチ名。今と同じくブランチ戦略の設定から読み、新しい設定は足さない
- **当たるモード**: 次の工程とテンプレートを通るモード（`standard`・`legacy-refactor` ほか、それらの工程を持つモード）。工程は「リファクタリング」「コードレビュー」「設計」「ドキュメントレビュー」、テンプレートは `check` である。「設計」「ドキュメントレビュー」と `check` が入るのは、どれも同じ既定のレビューの起動を使うためで、この設計の後は、これらのレビューも開いている PR だけを対象にする
- **壊れうる箇所**: 既定のレビューの起動の並びが変わる。そのため、次の 3 か所を同じ変更で合わせる。合わせないと、既定の起動を設定の起動と取り違える
  - 並びの形で既定の起動を見分ける [recover.py](../../plugins/ndf/src/ndf/progress/recover.py)。この変更の後の形と前のバージョンの形の両方を見分ける（決定 5）
  - 打ち直しで保存した差し込みを読む [invoke.py の `_prepared`](../../plugins/ndf/src/ndf/progress/invoke.py)。前のバージョンの既定の起動を、この変更の後の形へ組み直す（決定 5）
  - 範囲が「まだレビューしていない差分」（`unreviewed_diff`）のステップで、前回のレビューが見終えた位置のコミットを起点に起動を組み直す [invoke.py の `_fill_review`](../../plugins/ndf/src/ndf/progress/invoke.py)
- **PR の作成先とのずれ**: PR を作る共通ステップ `pr` は変えない。作業場所に複数のリモートがあり、`gh` の既定の照会先が NDF のリモートと違うと、PR は `gh` の既定のリポジトリに作られる。この設計の後は、PR を選ぶのが書き込み先と同じリポジトリなので、そのときは別のリポジトリの PR を使わずに `precondition` で止まる（「文脈と制約」の #3653・#4167）
- **これまで走っていた場面**: スプリントの PR を作らずに工程を流していたスプリントでは、これからは `precondition` で止まる。回避は今と同じく、スプリントの PR（Draft でよい）を作ってから流し直すこと
- **同じファイルを触る別の変更**: 同じスプリントのほかの 2 つの設計との重なりは次のとおりである
  - #4634 の設計（[issue-4634-design.md](../4634/design.md)）: `command.py` の起点を求める関数と、`drive.py` の再開の判定を変える。この設計はどちらも変えない。`ndf refactor run` の PR の選択は、作業の記録の保存先（PR の番号ごとの `rf<PR>`）を決める前に要るので、`drive.py` でなく `crossrefactor/cli.py` に置く。テストの `test_invoke_refactor.py` が重なる
  - #5335 の設計（[issue-5335-design.md](../5335/design.md)）: `final_gate.py` の `GateStopped` と `run_gate` を変える。`run_gate` はこの設計も変えるので、関数が重なる。この設計が足すのは CI を待つ前の出力で、#5335 の設計が足すのは修正が必要だと判定した直後の確かめ（引数 `ready`）なので、変える位置は別である

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | スプリントの PR をベースブランチへ出す | スプリントの開いている PR だけを対象にし、無ければ走らずに止まる | 無し |
| モバイルアプリ | 同じ | 同じ | 無し |
| 業務文書だけ | コードが無いと工程「リファクタリング」を飛ばす。設計 PR のレビューは流す | 設計 PR のレビューは、開いている設計 PR を対象にする | 無し |

### このリポジトリだけの事情

- 無し（マージ先はブランチ戦略の設定から読み、ai-plugins の運用の値をこの変更に持ち込まない）

## テスト設計

PR を選ぶ判断は 2 つのコマンドの中にあるので、テストは GitHub の部品（`open_pulls_of_head` を持つ `GitHub`）を偽物に差し替え、同じプロセスの中で確かめる。シェルや偽の `gh` を子のプロセスとして起動しない。起動の並びは、今のテストと同じく、組み立てた並びを比べて確かめる。

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | `--pr-base` を受けた `ndf refactor run` が、開いている PR の無い応答で、提案の担当を起動せずに `precondition` の結果を返し、`summary` に `--branch` から `--pr-base` への PR を作るよう書く | PR を選ぶ処理を、状態で絞らない `pulls_by_head`（マージ済みも含めて新しい順に返す）に置き換えると、マージ済みの番号で走って落ちる |
| 1・2（照会の失敗） | 偽の GitHub が `GitHubError` を投げるとき、2 つのコマンドが `precondition` の結果を返し、`summary` に照会に失敗したと書き、`cause.detail` に例外の文を載せる。例外の文が空なら固定文を載せる | 照会の失敗を「PR が無い」と同じ `summary` にするか、空の文をそのまま `cause.detail` に渡すように壊すと落ちる |
| 1・2（照会先のリポジトリ） | 2 つのコマンドが、PR を選ぶ照会と PR への書き込みに同じ `GitHub` の部品（同じリポジトリ）を使う | 照会だけ別のリポジトリの部品で行うように壊すと、偽の GitHub が受けたリポジトリの確かめで落ちる |
| 1・3（同名のフォークの PR だけ） | 偽の GitHub の 1 ページ目がフォークの同名ブランチの開いている PR だけを返すとき、2 つのコマンドが走らずに `precondition` で止まる | `open_pulls_of_head` を `forks=True` で呼ぶように壊すと、フォークの PR で走って落ちる |
| 2 | 1 と同じ状態で、`--pr-base` を受けた `ndf cross-review run` が相手役を起動せずに `precondition` の結果を返し、終了コードが 3 になる | 結果を出さずに終了コード 1 で終えるように戻すと落ちる |
| 2・6（設計 PR が無い） | 設計の工程のレビューで開いている設計 PR が無いとき、`summary` が `--branch` から `--pr-base` への PR を作るよう書く。`--purpose` には依らない | 案内を `--purpose` から決めるように壊すと、`--purpose code` の `document-review` でスプリントの PR を作るよう案内して落ちる |
| 6（作る先と探す先が同じ値） | 設定 `sprint.doc_prs` を `base` にしたプロジェクトと `sprint` にしたプロジェクトの両方で、次の 3 つの組の、PR を作るステップの `--base` とレビューの `--pr-base` が同じ値になる。(1) テンプレート `design` の同じプランのステップ `pr` とレビュー、(2) 設計の工程の設計のプランの `pr` と `design-review`、(3) 文書の工程の `docs-pr` と `docs-review`。組み立てたプランと起動の並びを比べて確かめる | レビューの側だけ `pr_target("doc")` から求めるように壊すと、`sprint.doc_prs` が `sprint` の設定で (1) と (2) の値が分かれて落ちる。テンプレート名から種類を決めるように壊すと (3) で落ちる |
| 2（`--purpose` の振る舞い） | テンプレートごとの `--purpose` がこれまでと同じ（`design`・`design-pr-review` は `design`、`document-review` などは `code`）で、レビューの観点が変わらない | PR の種類に合わせて `--purpose` を変えるように壊すと落ちる |
| 3 | 開いている PR がベースブランチと違うマージ先のものしか無いとき（偽の GitHub は `base` の値で応答を切り替える）、2 つのコマンドが走らずに `precondition` で止まる | `open_pulls_of_head` に `base` を渡さないように壊すと、その PR で走って落ちる |
| 4 | マージ済みの PR と、ベースブランチへの開いている PR の両方があるとき、2 つのコマンドが開いている PR で走る | 1 と同じく `pulls_by_head` に置き換えると、新しい順の先頭のマージ済みの PR で走って落ちる。偽の GitHub は、呼ばれた関数で応答を切り替える（`open_pulls_of_head` は開いている PR だけ、`pulls_by_head` はマージ済みを先頭にした両方） |
| 4（同名のフォークの PR と併存） | 同じリポジトリの開いている PR と、フォークの同名ブランチの開いている PR があり、フォークの PR が先頭に来るとき、2 つのコマンドが同じリポジトリの PR で走る | `forks=True` で呼んで先頭を取るように壊すと、フォークの PR で走って落ちる |
| 5 | 開いているスプリントの PR だけがあるとき、2 つのコマンドがその PR で走る。`--pr` を渡したときは、これまでどおりその番号で走り、PR を選ぶ照会をしない | 選ぶ条件を誤って結果が空になるように壊すと落ちる |
| 6 | テンプレート `design` のプランの中のレビューが、同じプランのステップ `pr` が作った開いている設計 PR を選んで走る（偽の GitHub は、`--pr-base` と同じマージ先の開いている PR を返す） | `--pr-base` を差し込み `base` 以外から決めるように壊すと、PR を選べずに落ちる |
| 1・2（版上げの前に保存した起動） | 保存先の `values.json` に、この変更の前の既定の起動を置いた止まった工程を打ち直すと、この変更の後の既定の起動に組み直す。リファクタリングでは `--base` が #4634 の規則の起点（`origin/<ベースブランチ>`）になり、保存した `--base main` を使わない。recover.py はその起動を既定の起動とみなす | 保存した起動をそのまま使うか、保存した `--base` を引き継ぐように壊すと落ちる。recover.py が今の形とだけ比べるように戻すと落ちる |
| 1・2（区分の引き継ぎ） | 保存した前のバージョンのレビューの起動の後ろに `--round-pool <区分>` があるとき、組み直した起動の後ろにも同じ区分が付く | 区分を落として組み直すように壊すと落ちる |
| 1・2（設定に書いた同じ形の起動） | 設定 `workflow.launch.review` に前のバージョンの既定の起動と同じコマンドを書いたプロジェクトで打ち直すと、保存した起動を組み直さずにそのまま使う | 設定の条件を外し、形の一致だけで組み直すように壊すと落ちる |
| 7 | 最終ゲートが CI を待つ前に、PR の番号と送った HEAD の SHA を含む行を標準エラーへ出す。待ちの途中で打ち切られても、その行がステップのログに残る | 行を出す位置を CI の待ちの後へ移すと、待ちの途中の打ち切りで行が残らずに落ちる |

詳細設計は [issue-4716-design-detail.md](design-detail.md) にある（新設する関数 8・シグネチャを変える関数 2）。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4716 | 実装する | — | `plugins/ndf/src/ndf/core/converge/sprint_pr.py`（新設）、`plugins/ndf/src/ndf/core/converge/__init__.py`、`plugins/ndf/src/ndf/core/route/launch_scripts.py`、`plugins/ndf/src/ndf/core/route/__init__.py`、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/recover.py`、`plugins/ndf/src/ndf/progress/refactor_values.py`、`plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py::run_gate`、`plugins/ndf/src/ndf/domains/crossrefactor/cli.py`、`plugins/ndf/src/ndf/domains/crossreview/cli_args.py`、`plugins/ndf/src/ndf/domains/crossreview/cli.py`、`plugins/ndf/tests/route/test_refactor_gate.py`、`plugins/ndf/tests/route/test_templates.py`、`plugins/ndf/tests/progress/test_invoke.py`、`plugins/ndf/tests/progress/test_invoke_refactor.py`、`plugins/ndf/tests/progress/test_recover.py`、`plugins/ndf/tests/core/converge/test_sprint_pr.py`（新設）、`plugins/ndf/tests/domains/crossrefactor/test_gate_and_probe.py`、`plugins/ndf/tests/domains/crossrefactor/test_refactor_cli.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_run.py` |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べない | PR の選び方は GitHub の PR の状態とマージ先で決まり、業界の標準・仕様が定めるものではない |
| 主要な製品 | 調べない | 比べるのは同じ GitHub の PR を引く手段で、ほかの製品の解き方は選び方に効かない |
| ライブラリとサービス | 調べる | すでに依存している GitHub CLI と GitHub の REST API で、開いている PR を絞って引けるかを比べる。選んだのは、同じ絞り込みを GitHub の GraphQL API で行う既存の部品（`GitHub.open_pulls_of_head`）である（決定 1） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | GitHub CLI の `gh pr list --head --base --state open` | 手元は 2.106.0、最新は 2.106.1 | MIT | 2026-12-04 | 無し | 満たす。`--head release/v11.3.3 --base main --state open` は `[]` を返して終了コード 0、`--head sprint/5138-relay-macos-parity` は開いている #5324 だけを返した。`gh pr view release/v11.3.3` はマージ済みの #5325 を返した。`--head` は `<所有者>:<ブランチ>` の形を受けない（`gh pr list --help`） | `gh pr list --help`・`gh pr list`・`gh pr view` を打った結果と `gh repo view cli/cli --json licenseInfo,latestRelease`（2026-12-06） |
| LIB2 | GitHub の REST API `GET /repos/{owner}/{repo}/pulls`（`state`・`head`・`base`） | REST API（`gh api` で呼ぶ） | GitHub の利用規約による（ライブラリのライセンスではない） | 該当しない（サービス） | 無し | 満たす。`state=open&head=devbasex:sprint/5138-relay-macos-parity&base=main` は `[5324]`、`head=devbasex:release/v11.3.3` は `[]` を返した。head に所有者を付ける必要がある | `gh api 'repos/devbasex/ai-plugins/pulls?...'` を打った結果（2026-12-06） |

調べた量: 候補 2 件・取得の試み 6 回。
