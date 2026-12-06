# 工程「リファクタリング」「コードレビュー」: スプリントの開いている PR だけを対象にし、無ければ走らずに止まる（#4716）

これまで、2 つの工程の既定の起動は PR をブランチ名だけで選んでいたため、スプリントの PR が無いときにマージ済みの設計 PR を対象に走り、最終ゲートが 1 時間空待ちするか、別の PR のラウンドの記録で止まっていた。この設計では、既定の起動が、開いていてマージ先が決まったブランチで、フォークでなく同じリポジトリのブランチから出した PR だけを `gh pr list` で選び、無ければ走る前に `precondition` で止まるようにする。あわせて、最終ゲートが CI を待つ前に、待つ PR と HEAD を標準エラーへ 1 行出し、打ち切られた後もステップのログから読めるようにする。採らなかった案は「決定の記録」に、外部の調査は末尾にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-4716-requirements.md](./issue-4716-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

この文書で使う 3 つの語は次のとおりである。

- 決定の根拠に挙げる「Value <番号>」は、このリポジトリの判断基準を定めた文書（プロジェクト MVV、[.ndf/mvv.md](../.ndf/mvv.md) のバージョン 11）の Value の番号である
- モードは、変更の目的物で決まる工程の並びである。`standard` は本番の振る舞いを変える通常の変更、`legacy-refactor` はテストの少ない既存コードの構造の変更である（[workflow-modes.md](../plugins/ndf/skills/development-workflow/references/workflow-modes.md)）
- conductor は、スプリントを受け持ち、工程を順に流す AI である（[用語集](../docs/glossary/ndf-workflow.md)）

既定の起動は、ステップを打つ時点に PR の番号を読む起動の台本（シェルの本文）で組まれていた。この設計で変えるのは、ブランチから PR を引く 2 つの台本と、最終ゲートの CI の待ちである。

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

最終ゲートの CI の待ち（[final_gate.py の `run_gate`](../plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py)）は、待つ PR と HEAD を出力しないまま待っていた。プランのステップは、上限で打ち切ったときも子の標準エラーをステップのログ（`<状態の保存先>/steps/<ステップ>.log`）へ足す（[steps.py の `run`](../plugins/ndf/src/ndf/core/plan/steps.py)）。ただし、足す行が無かった。

## 文脈と制約

- 前提 1: 同じ head とマージ先の組で開いている PR は、GitHub では同時に 1 本しか作れない（要求仕様の「前提」）
- `ndf refactor run`・`ndf cross-review run` の引数の形は変えない
- 工程「設計」のプランの中のレビューは、これまでと同じく、そのプランの中で作った開いている設計 PR を対象にする（受け入れ条件 6）
- 設定 `workflow.launch.refactor`・`workflow.launch.review` で起動を指定したリポジトリの起動の中身には触れない
- マージ先のブランチは、ブランチ戦略の設定（`.ndf/project.json` の `branch_strategy`）が PR の種類ごとに決める（[branch_strategy.py の `pr_target`](../plugins/ndf/src/ndf/core/branch_strategy.py)）
- 起動の台本は、macOS 標準の Bash 3.2 でも動く形を保つ（`REFACTOR_WITH_PR` の説明の #3908 の決まり）

## 解き方の全体像

この設計では、ブランチから PR を引く 2 つの台本が、「head がスプリントブランチ・マージ先が決まったブランチ・開いている・フォークでない」の 4 つで PR を選び、無ければ走る前に止まる。

```mermaid
graph LR
    S[ステップを打つ] --> L{gh pr list<br>--repo リポジトリ<br>--head ブランチ<br>--base マージ先<br>--state open<br>フォークの PR を除く}
    L -->|1 本ある| RUN[その番号を<br>--pr に渡して打つ]
    L -->|無い| STOP[打たずに precondition<br>PR の種類に合う PR を作るよう示す<br>gh の標準エラーか固定文を添える]
    L -->|gh が失敗| STOP2[打たずに precondition<br>照会に失敗したと示す<br>gh の標準エラーか固定文を添える]
    RUN --> FG[最終ゲート]
    FG --> LOG[CI を待つ前に<br>PR と HEAD を標準エラーへ]
```

この設計の後は、次のようになる。

- マージ先と PR の種類は、起動を組む側がブランチ戦略から決めて台本へ渡す。スプリントの PR を見るテンプレートは `sprint`、設計 PR を見るテンプレートは `doc` のマージ先を使う
- 照会するリポジトリは、起動を組む側が、作業場所に設定した NDF のリモート（`.ndf/worktree.json` の `remote`）の URL から `<所有者>/<リポジトリ>` を求め、台本へ渡す。台本は `gh pr list --repo` でそのリポジトリを明示し、選んだ番号と一緒に実行先へも同じリポジトリを渡す
- 2 つの台本の止まり方を、どちらも `precondition` の結果 JSON と終了コード 3 にそろえる
- 前のバージョンで組んで保存した既定の起動も、打ち直しのときに今の既定の起動に組み直して続ける（決定 5）
- 最終ゲートは、CI を待つ周ごとに、待つ PR の番号と送った HEAD の SHA を標準エラーへ 1 行出す。打ち切られても、その行がステップのログに残る

## 入出力のコントラクト

この設計では、既定の起動の台本が PR を選べなかったときに出す結果を次のように決める。成功したときの起動の並び（`--pr <番号>` を足して打つ）は変えない。

2 つの台本は、どちらの場面でも同じ形の結果 JSON を標準出力へ 1 行出し、終了コード 3 で終える。3 は、終了コードの表（[exit-codes.json](../plugins/ndf/contracts/facts/exit-codes.json)）が停止理由 `precondition` に割り当てた値である。リファクタリングの台本は今と同じく `ndf contracts emit --cause precondition` で結果を出し、このコマンドが 3 を返す。レビューの台本も同じ値にそろえる。2 つの台本で値を変える理由は無い。

台本は、起動を組む側から次の 3 つを受け取る。

- リポジトリ（`<所有者>/<リポジトリ>`）
- マージ先のブランチ名
- PR の種類（`sprint` か `doc`）。リファクタリングの台本は常に `sprint` である

PR を選べなかったときの `summary` は、PR の種類で案内を変える。`sprint` なら「スプリントの PR を作ってから打ち直す」、`doc` なら「設計 PR を作ってから打ち直す」と書く。設計 PR を探す起動に、スプリントの PR を作るよう案内しないためである。

| 台本 | 場面 | `summary` | `cause.detail` | 終了コード |
| --- | --- | --- | --- | --- |
| `REFACTOR_WITH_PR`・`REVIEW_WITH_PR` | `gh` は成功し、開いていてマージ先が合う同じリポジトリの PR が無い | リポジトリ・ブランチ・マージ先を示し、PR の種類に合う PR を作ってから打ち直すよう書く | `gh` の標準エラーに空白以外の文字があればその内容。空なら固定文「gh pr list は該当する PR を返さなかった」 | 3 |
| `REFACTOR_WITH_PR`・`REVIEW_WITH_PR` | `gh pr list` が 0 以外で終わった（認証切れ・ネットワークなど） | リポジトリ・ブランチ・マージ先を示し、GitHub への照会に失敗したと書く。PR を作るよう書かない | `gh` の標準エラーに空白以外の文字があればその内容。空なら固定文「gh pr list が終了コード <値> で失敗した（標準エラーは空）」 | 3 |

`cause` は、どちらの場面も `{"kind": "precondition", "detail": "<上の表の値>"}` の形にする。これは結果 JSON の `cause` の既存の形（`kind` と `detail`。[causes.py の `build`](../plugins/ndf/src/ndf/contracts/causes.py)）のままである。結果のスキーマ（[result.schema.json](../plugins/ndf/contracts/schemas/result.schema.json) の `cause`）は `detail` に空白以外の文字を求め、`ndf contracts emit` は空の `detail` を受けると `invalid` を出す。対象の PR が無いときの `gh pr list` は、ふつう標準エラーへ何も出さない。そのため、空のときの固定文を 2 つの台本で必ず入れる。`summary` で場面を分けるので、照会の失敗を「PR が無い」と取り違えず、照会を直すための診断の材料は `cause.detail` から読める。

最終ゲートの「周」は、PR のブランチへ HEAD を送り、その HEAD の CI を待つ 1 回である（[final_gate.py の `run_gate`](../plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py) の繰り返しの 1 回）。CI のテストが落ちて修正担当が直すと、直した HEAD を送り直して次の周になる。周は `--max-fix` の値に 1 を足した回数まで回る。CI の状態を問い合わせる回数ではない。この設計では、各周で CI を待ち始める前に、標準エラーへ次の形の 1 行を出す。周の番号は 1 から数える。

```text
最終ゲート: PR #<番号> の HEAD <SHA> の CI を待つ（<周> 周目）
```

## 決定の記録

### 決定 1: マージ済み・別のマージ先・フォークの PR を選ばないため、PR は head・マージ先・開いている で絞り、同じリポジトリの PR だけを選ぶ

- 質問: スプリントの PR をどう選ぶか。今の `gh pr view <ブランチ名>` の結果を確かめるか、最初から絞って引くか
- 選んだ案: `gh pr list --repo <リポジトリ> --head <ブランチ> --base <マージ先> --state open --json number,isCrossRepository` で引く。結果から、フォークのブランチから出した PR（`isCrossRepository` が真）を除き、残った PR の番号を使う。残りが無ければ PR が無いとして止まる。除き方は、同じ絞り込みをしている既存の PR の選び方（[steps.json](../plugins/ndf/contracts/templates/parts/steps.json) の `gh pr list ... --jq 'map(select(.isCrossRepository | not)) | .[0].number // empty'`）と同じにする
- 理由: 絞り込みを `gh` に任せると、開いている・マージ先が合う PR だけが返り、台本の中で状態とマージ先を比べる分岐が不要になる。ただし `--head` はブランチ名だけで絞るので、同じ名前のブランチを持つフォークから同じマージ先へ出した PR も返る（[`gh pr list` のリファレンス](https://cli.github.com/manual/gh_pr_list)）。フォークの PR を除くと、残るのは同じリポジトリの同じ head とマージ先の組で開いている PR で、前提 1 により多くとも 1 本である。結果が空でも終了コードは 0 なので、「無い」と「`gh` の失敗」を終了コードで分けられる（外部の調査の LIB1）
- 照会先を `--repo` で明示する理由: `isCrossRepository` は、照会したリポジトリの中で head と base が同じリポジトリかを表すだけで、照会したリポジトリがスプリントのリポジトリかは保証しない。`--repo` を省くと、`gh` は作業場所のリモートから照会先を自分の規則で選ぶ（`gh repo set-default` の設定や `upstream` という名前のリモートを優先する。[`gh pr list` の実装](https://raw.githubusercontent.com/cli/cli/trunk/pkg/cmd/pr/list/list.go)）。一方、`ndf refactor run` は、作業場所に設定した NDF のリモートからリポジトリを求めて PR へ書き込む（[drive.py の `Ports.github`](../plugins/ndf/src/ndf/domains/crossrefactor/drive.py) が使う `Git.remote_repo`）。作業場所に複数のリモートがあると、照会先と書き込み先がずれ、スプリントの PR があっても止まるか、別のリポジトリの同じ番号の PR へコメントを書く。そのため、起動を組む側が `Git.remote_repo` と同じ規則でリポジトリを 1 回求め、次の 3 か所に同じ値を渡す
  - 2 つの台本の `gh pr list --repo`
  - レビューの実行（`ndf cross-review run --repo`。引数はすでにある）
  - 工程「実装」で PR を作るステップと、作った PR を探すステップ（[steps.json](../plugins/ndf/contracts/templates/parts/steps.json) の `gh pr create`・`gh pr list` に `--repo` を足す）。`ndf refactor run` は同じ規則で自分で求めるので、引数を足さない
- 採らなかった案: `gh pr view <ブランチ名> --json number,state,baseRefName` で引き、状態とマージ先を台本の中で比べる（開いている PR が無いと、マージ済みの 1 本しか返らない。マージ先が違う開いている PR しか無いときも同じで、選び直せない。比べる分岐をシェルで持つことにもなる）
- 採らなかった案: REST API の `GET /repos/{owner}/{repo}/pulls` を `gh api` で直接呼ぶ（同じ絞り込みはできる。ただし head を `<所有者>:<ブランチ>` の形に組み直す処理が台本に増える。同じ選び方をしている既存のステップ（steps.json）は `gh pr list` を使っており、PR の選び方が 2 通りに分かれる）
- 代償: 起動の台本が `gh pr list` の `--head` の絞り込みと、`isCrossRepository` での除外の 2 つに頼る。フォークから出したスプリントの PR は対象にできない。スプリントの PR は同じリポジトリのブランチから出すので当たらない
- 作り方: ライブラリやサービスを使う
- 比べた候補: LIB1 / LIB2
- 根拠: Value 3「同じ手順は毎回同じ結果になる」・Value 7「不具合が根本原因から直される」（MVV バージョン 11）。LIB1

### 決定 2: 設計 PR を見るテンプレートを壊さないため、マージ先はテンプレートが見る PR の種類から決めて台本へ渡す

- 質問: 絞り込むマージ先を、どの値から決めるか
- 選んだ案: 起動を組む側が、ブランチ戦略の `pr_target` から PR の種類でマージ先のブランチ名を決め、PR の種類と一緒に台本の引数に足す。PR の種類は、PR が無いときの案内（入出力のコントラクト）にも使う。起動を組む側は、`review_launch` を呼ぶ側と `refactor_launch` を呼ぶ側である。テンプレートごとの PR の種類は次のとおりにする
  - 設計 PR を見るテンプレート（`design`・`document-review`）: `doc`
  - スプリントの PR を見るテンプレート（`cross-review`・`check`・`cross-refactoring`）: `sprint`
- 理由: 設計 PR のマージ先は設定 `sprint.doc_prs` でスプリントブランチになることがあり、スプリントの PR と同じマージ先とは限らない。PR の種類から決めれば、受け入れ条件 6 の設計 PR のレビューも、受け入れ条件 3 のマージ先の違う PR の除外も、同じ規則で満たせる。`ndf refactor run`・`ndf cross-review run` の起動に渡す `--base` の値は、差分を比べる起点である。`<リモート名>/main` やコミットの SHA になることがあるため、`gh pr list --base` に渡すマージ先のブランチ名には使えない
- 採らなかった案: レビューの `--base` の値からリモート名を外してマージ先にする（範囲が「まだレビューしていない差分」（`unreviewed_diff`）のステップでは、`--base` が前回のレビューが見終えた位置のコミットの SHA になり、ブランチ名を得られない）
- 採らなかった案: マージ先で絞らず、開いているかだけで選ぶ（受け入れ条件 3 のとおり、ベースブランチと違うマージ先の PR を選んでしまう）
- 代償: 既定のレビューの起動の並びに、リポジトリ・マージ先・PR の種類の 3 つの引数が増える。組み立てた並びの形で既定の起動を見分ける箇所（[recover.py](../plugins/ndf/src/ndf/progress/recover.py) の既定の起動の目印）も、同じ形に合わせて変える必要がある。前のバージョンの形の扱いは決定 5 にある
- 根拠: Value 4「どのプロジェクトでもそのまま使える」・Value 9「責務の分かれた設計で作られる」（MVV バージョン 11）

### 決定 3: 止まった理由を結果から読めるよう、レビューの台本も PR が無いときに `precondition` の結果 JSON を出す

- 質問: `REVIEW_WITH_PR` が PR を選べなかったとき、これまでどおり終了コード 1 だけで終えるか、結果 JSON を出すか
- 選んだ案: `REVIEW_WITH_PR_URL` と同じく、`precondition` の結果 JSON を標準出力へ出して終了コード 3 で終える。`summary` と `cause.detail` は、リファクタリングの台本と同じく、PR が無い場合と照会に失敗した場合で分ける（入出力のコントラクトの表）
- 理由: 受け入れ条件 2 は停止理由 `precondition` で止まることを求める。終了コード 1 だけでは、プランが停止理由を読めず、conductor が PR を作れば進めると分からない。同じファイルの `REVIEW_WITH_PR_URL` がすでにこの形で止まっており、形がそろう
- 採らなかった案: 終了コード 1 のままにし、プランの側で終了コードを `precondition` に読み替える（プランの読み替えは台本ごとの意味を知らず、ほかの終了コード 1 の失敗と区別できない）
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

- 質問: 前のバージョンが組んで保存した既定の起動（`gh pr view <ブランチ名>` で PR を引く形）を持つ工程を、版上げの後に打ち直したとき、どう扱うか
- 今の振る舞い: 打ち直し（`ndf progress retry`）は、止まった工程の保存先にある `values.json` の差し込みをそのまま使う（[invoke.py の `_prepared`](../plugins/ndf/src/ndf/progress/invoke.py)）。そのため、何もしなければ前のバージョンの台本のまま走り、マージ済みの PR を選ぶ不具合が残る。recover.py の既定の起動の目印（`is_default_review`）も今の形とだけ比べるので、前のバージョンの起動を既定の起動と見分けられない
- 選んだ案: 前のバージョンの既定の起動の形（この変更の前の `REVIEW_WITH_PR` と `REFACTOR_WITH_PR` の台本と引数の並び）を、見分けるための目印として残す。打ち直しで保存した差し込みを読むとき、`review` か `refactor` の値がその形なら、保存したブランチと `--base` などの値を引き継いで、今の既定の起動に組み直す。組み直しに必要なリポジトリ・マージ先・PR の種類は、今の設定から求める。組み直した値は `values.json` へ書き直す。止まった工程の進捗の記録と、保存先のほかの差し込みはそのまま残す。recover.py の `is_default_review` は、今の形と前のバージョンの形の両方を既定の起動とみなす
- 理由: Value 3 は「版上げ・再起動・セッションの入れ替えをまたいでも、進行中の作業と人の回答は失われず、止まった所から続く」を求める。保存した起動をそのまま使うと、版上げの後も同じ不具合で止まり続け、止まった所から進めない。同じ保存先から再開する回に今のテンプレートで判定し直す前例（記録済みの値の `uses_released`。#4513）があり、同じ場所で組み直せる
- 採らなかった案: 保存した起動をそのまま使う（前のバージョンの不具合が、版上げの後も同じ工程で続く）
- 採らなかった案: 保存先を捨てて工程の最初から組み直す（止まった工程の記録と、ほかの差し込みの値まで失う）
- 採らなかった案: 設定で差し替えた起動も組み直す（利用者が書いた起動で、NDF は中身を知らない。「文脈と制約」のとおり触れない）
- 代償: 前のバージョンの起動の形を目印として持ち続ける。持つのは形を比べるための値だけで、その形で起動はしない
- 根拠: Value 3「同じ手順は毎回同じ結果になる」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く（工程「リファクタリング」と、`REVIEW_WITH_PR` を使う既定のレビューの起動を使うすべてのリポジトリ）
- **プロジェクトごとに違うもの**: マージ先のブランチ名。今と同じくブランチ戦略の設定から読み、新しい設定は足さない
- **当たるモード**: 次の工程とテンプレートを通るモード（`standard`・`legacy-refactor` ほか、それらの工程を持つモード）。工程は「リファクタリング」「コードレビュー」「設計」「ドキュメントレビュー」、テンプレートは `check` である
- **壊れうる箇所**: 既定のレビューの起動の並びが変わる。そのため、次の 3 か所を同じ変更で合わせる。合わせないと、既定の起動を設定の起動と取り違える
  - 並びの形で既定の起動を見分ける [recover.py](../plugins/ndf/src/ndf/progress/recover.py)。今の形と前のバージョンの形の両方を見分ける（決定 5）
  - 打ち直しで保存した差し込みを読む [invoke.py の `_prepared`](../plugins/ndf/src/ndf/progress/invoke.py)。前のバージョンの既定の起動を今の形へ組み直す（決定 5）
  - 範囲が「まだレビューしていない差分」（`unreviewed_diff`）のステップで、前回のレビューが見終えた位置のコミットを起点に起動を組み直す [invoke.py の `_fill_review`](../plugins/ndf/src/ndf/progress/invoke.py)
- **工程「実装」の PR の作成**: PR を作るステップと作った PR を探すステップに `--repo` が付く。作業場所のリモートが 1 つなら、照会先と作成先はこれまでと同じである
- **これまで走っていた場面**: スプリントの PR を作らずに工程を流していたスプリントでは、これからは `precondition` で止まる。回避は今と同じく、スプリントの PR（Draft でよい）を作ってから流し直すこと
- **同じファイルを触る別の変更**: 同じスプリントのほかの 2 つの設計との重なりは次のとおりである
  - #4634 の設計（[issue-4634-design.md](./issue-4634-design.md)）: `command.py` の起点を求める関数と、`drive.py` の再開の判定を変える。この設計はどちらも変えない。テストの `test_invoke_refactor.py` が重なる
  - #5335 の設計（[issue-5335-design.md](./issue-5335-design.md)）: `final_gate.py` の `GateStopped` を変える。この設計の `run_gate` とは関数が重ならない

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | スプリントの PR をベースブランチへ出す | スプリントの開いている PR だけを対象にし、無ければ走らずに止まる | 無し |
| モバイルアプリ | 同じ | 同じ | 無し |
| 業務文書だけ | コードが無いと工程「リファクタリング」を飛ばす。設計 PR のレビューは流す | 設計 PR のレビューは、開いている設計 PR を対象にする | 無し |

### このリポジトリだけの事情

- 無し（マージ先はブランチ戦略の設定から読み、ai-plugins の運用の値をこの変更に持ち込まない）

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | スプリントブランチを head にしたマージ済みの PR だけがあるとき、リファクタリングの台本が `ndf refactor run` を打たずに `precondition` の結果 JSON を出して終了コード 3 で終え、`summary` にスプリントの PR を作るよう書く | 台本が状態で絞らない引き方に戻すと、マージ済みの番号で打って落ちる |
| 1・2（標準エラーが空の正常な空応答） | `gh pr list` が終了コード 0 で `[]` を返し、標準エラーに何も出さないとき、2 つの台本が `invalid` でなく `precondition` の結果 JSON を出して終了コード 3 で終え、`cause.detail` が固定文「gh pr list は該当する PR を返さなかった」になる | 空の標準エラーをそのまま `cause.detail` に渡すように壊すと、`ndf contracts emit` が `invalid` を出して落ちる |
| 1・2（照会の失敗） | `gh pr list` が 0 以外で終わるとき、2 つの台本が打たずに `precondition` の結果 JSON を出して終了コード 3 で終え、`summary` に照会に失敗したと書き、`cause.detail` に `gh` の標準エラーを載せる。標準エラーが空なら、終了コードを含む固定文を載せる | 照会の失敗を「PR が無い」と同じ `summary` にするか、標準エラーを捨てるように壊すと落ちる |
| 1・2（照会先のリポジトリ） | 作業場所に NDF のリモートと別のリモート（`upstream` など）があるとき、2 つの台本が `gh pr list --repo` に NDF のリモートのリポジトリを渡し、レビューの実行にも同じリポジトリを `--repo` で渡す | `--repo` を外して `gh` の既定の照会先に任せるように壊すと、偽の `gh` が受け取った引数の確かめで落ちる |
| 1・3（同名のフォークの PR だけ） | 同じ名前のブランチを持つフォークから同じマージ先へ出した開いている PR だけがあるとき、2 つの台本が打たずに `precondition` で止まる | `isCrossRepository` での除外を外すと、フォークの PR の番号で打って落ちる |
| 2 | 1 と同じ状態で、レビューの台本が `ndf cross-review run` を打たずに `precondition` の結果 JSON を出し、終了コード 3 で終える | 台本が終了コード 1 だけで終えるように戻すと落ちる |
| 2・6（設計 PR が無い） | 設計 PR を見るテンプレート（PR の種類 `doc`）で開いている設計 PR が無いとき、`summary` が設計 PR を作るよう書き、スプリントの PR を作るよう書かない | PR の種類によらず同じ案内を出すように壊すと落ちる |
| 3 | 開いている PR がベースブランチと違うマージ先のものしか無いとき、2 つの台本が打たずに `precondition` で止まる | マージ先で絞らないように壊すと、その PR の番号で打って落ちる |
| 4 | マージ済みの PR と、ベースブランチへの開いている PR の両方があるとき、2 つの台本が開いている PR の番号を `--pr` に渡す | 台本の `--state open` を `--state all` に置き換えて壊す。偽の `gh` は受け取った `--state` の値で応答を切り替え、`open` か省略なら開いている PR だけ、`all` ならマージ済みの PR を先頭にした両方を返す。`all` の応答でマージ済みの番号を `--pr` に渡して落ちる。`gh pr list` は `--state` を省いても開いている PR だけを返すので、`--state open` を削るだけの壊し方は落ちない（[`gh pr list` のマニュアル](https://cli.github.com/manual/gh_pr_list)）。台本を `gh pr view` に戻す壊し方でも、開いている PR が返るので落ちない（要求仕様の「今の姿」の #5324 の例） |
| 4（同名のフォークの PR と併存） | 同じリポジトリから出した開いている PR と、同じ名前のブランチを持つフォークから同じマージ先へ出した開いている PR の両方があり、フォークの PR が先頭に来るとき、2 つの台本が同じリポジトリの PR の番号を `--pr` に渡す | `isCrossRepository` での除外を外すと、先頭のフォークの PR の番号で打って落ちる |
| 5 | 開いているスプリントの PR だけがあるとき、2 つの台本がその番号で打つ | 絞り込みの条件を誤って結果が空になるように壊すと落ちる |
| 6 | テンプレート `design` の既定のレビューの起動が、`doc` のマージ先（設定 `sprint.doc_prs` が `base` ならベースブランチ、`sprint` ならスプリントブランチ）で絞る | 設計 PR を見るテンプレートにも `sprint` のマージ先を渡すように壊すと、`doc_prs` が `sprint` の設定で落ちる |
| 1・2（版上げの前に保存した起動） | 保存先の `values.json` に、この変更の前の既定の起動（`gh pr view` の台本）を置いた止まった工程を打ち直すと、今の既定の起動に組み直して走り、マージ済みの PR だけなら `precondition` で止まる。recover.py はその起動を既定の起動とみなす | 保存した起動をそのまま使うように戻すと、マージ済みの番号で打って落ちる。recover.py が今の形とだけ比べるように戻すと、既定の起動とみなさずに落ちる |
| 7 | 最終ゲートが CI を待つ前に、PR の番号と送った HEAD の SHA を含む行を標準エラーへ出す。待ちの途中で打ち切られても、その行がステップのログに残る | 行を出す位置を CI の待ちの後へ移すと、待ちの途中の打ち切りで行が残らずに落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4716 | 実装する | — | `plugins/ndf/src/ndf/core/route/launch_scripts.py`、`plugins/ndf/src/ndf/core/route/__init__.py`、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/recover.py`、`plugins/ndf/src/ndf/progress/refactor_values.py`、`plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py::run_gate`、`plugins/ndf/contracts/templates/parts/steps.json`、`plugins/ndf/tests/route/test_refactor_gate.py`、`plugins/ndf/tests/route/test_templates.py`、`plugins/ndf/tests/progress/test_invoke.py`、`plugins/ndf/tests/progress/test_invoke_refactor.py`、`plugins/ndf/tests/domains/crossrefactor/test_gate_and_probe.py` |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べない | PR の選び方は GitHub の PR の状態とマージ先で決まり、業界の標準・仕様が定めるものではない |
| 主要な製品 | 調べない | 比べるのは同じ GitHub の PR を引く手段で、ほかの製品の解き方は選び方に効かない |
| ライブラリとサービス | 調べる | すでに依存している GitHub CLI と GitHub の REST API のどちらで、開いている PR を絞って引けるかを比べる |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | GitHub CLI の `gh pr list --head --base --state open` | 手元は 2.106.0、最新は 2.106.1 | MIT | 2026-12-04 | 無し | 満たす。`--head release/v11.3.3 --base main --state open` は `[]` を返して終了コード 0、`--head sprint/5138-relay-macos-parity` は開いている #5324 だけを返した。`gh pr view release/v11.3.3` はマージ済みの #5325 を返した。`--head` は `<所有者>:<ブランチ>` の形を受けない（`gh pr list --help`） | `gh pr list --help`・`gh pr list`・`gh pr view` を打った結果と `gh repo view cli/cli --json licenseInfo,latestRelease`（2026-12-06） |
| LIB2 | GitHub の REST API `GET /repos/{owner}/{repo}/pulls`（`state`・`head`・`base`） | REST API（`gh api` で呼ぶ） | GitHub の利用規約による（ライブラリのライセンスではない） | 該当しない（サービス） | 無し | 満たす。`state=open&head=devbasex:sprint/5138-relay-macos-parity&base=main` は `[5324]`、`head=devbasex:release/v11.3.3` は `[]` を返した。head に所有者を付ける必要がある | `gh api 'repos/devbasex/ai-plugins/pulls?...'` を打った結果（2026-12-06） |

調べた量: 候補 2 件・取得の試み 6 回。
