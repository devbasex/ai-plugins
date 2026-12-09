# 工程「リファクタリング」「コードレビュー」: スプリントの開いている PR だけを対象にし、無ければ走らずに止まるの詳細設計（#4716）

元の設計書は [issue-4716-design.md](./issue-4716-design.md) である。この文書は、設計書の決定 1〜5 を、ファイルと関数の粒度へ下ろす。

この文書で使う語は次のとおりである。

- 既定の起動: 設定 `workflow.launch.<key>` で起動を指定しないときに、NDF が組むステップのコマンドの並び
- 台本: 起動の並びの中で `bash -c`・`sh -c` に渡すシェルの本文
- 差し込み: プランを組むときにテンプレートの `{{…}}` へ入れる値。`values.json` に保存される
- 前のバージョンの起動: この変更より前の NDF が組んで `values.json` に保存した既定の起動（設計書の決定 5）
- 区分: レビューの起動の後ろに付く `--round-pool <区分>` の値。引数の名前は `plan_runs.POOL_FLAG` が持つ
- conductor: スプリントを受け持ち、工程を順に流す AI
- 提案の担当: `ndf refactor run` が起動し、改善の項目を提案させる AI
- 相手役: `ndf cross-review run` が起動し、レビューをさせる AI
- `gathered`: 実装単位の PR をすべて集めた時点のスプリントブランチのコミット。`ndf progress gathered` が記録する。範囲が「まだレビューしていない差分」（`unreviewed_diff`）のステップでは、`unreviewed_range`（`progress/command.py`。`invoke.py` が呼ぶ）がこの記録を読み、レビューの `--base`（差分の起点）にする
- #4634: 同じスプリントで、差分の起点の求め方を変える別の設計（[issue-4634-design.md](./issue-4634-design.md) ）

別ファイルにしたのは、関数の数が多いためである。新設する関数が 8 つ、シグネチャを変える既存の関数が 3 つ（`launch_scripts.review_launch`・`launch_scripts.refactor_launch`・`crossreview/cli.py` の `_run_locked`）ある。

## モジュールマップ

```text
plugins/ndf/src/ndf/
├── core/
│   ├── converge/
│   │   ├── __init__.py            部品の一覧に sprint_pr を足す
│   │   └── sprint_pr.py *         ブランチとマージ先から開いている PR を 1 本選ぶ
│   └── route/
│       ├── __init__.py            既定のレビューの起動に渡すマージ先を決める
│       └── launch_scripts.py      既定の起動の並びと、前のバージョンの起動の目印
├── progress/
│   ├── invoke.py                  打ち直しで前のバージョンの起動を組み直す
│   ├── recover.py                 既定の起動を、今の形と前のバージョンの形の両方で見分ける
│   └── refactor_values.py         既定のリファクタリングの起動にマージ先を渡す
└── domains/
    ├── crossrefactor/
    │   ├── cli.py                 ndf refactor run が --pr-base で PR を選ぶ
    │   └── final_gate.py          CI を待つ前に PR と HEAD を標準エラーへ出す
    └── crossreview/
        ├── cli_args.py            ndf cross-review run の --pr と --pr-base
        └── cli.py                 ndf cross-review run が --pr-base で PR を選ぶ
```

モジュールマップの `*` は新設のファイルを表す。各行の説明は、この設計で足すか変える役割である。

依存の向きは次のとおりである。どの向きも一方向で、循環は無い。

- `domains/crossrefactor/cli.py` と `domains/crossreview/cli.py` は、新設する `core/converge/sprint_pr.py` を使う
- `sprint_pr.py` は `adapters/github.py` だけを使う
- `progress/invoke.py` と `progress/recover.py` は、今と同じく `core/route/launch_scripts.py` を使う
- `recover.py` は今と同じく `invoke.py` を使う
- `launch_scripts.py` は `progress` を使わない。前のバージョンの起動の目印を見分けるには区分の引数の名前が要るが、その名前は呼び手から受け取る

分け方の理由:

- PR を選ぶ処理は、2 つのコマンドで同じ照会・同じ止まり方・同じ文を使う。そこで、cross 系の 2 つの作業が共通に使う部品の置き場（`core/converge`）に 1 つだけ置く。`domains` の下の兄弟は互いに import しない決まり（`core/converge/__init__.py` の説明）なので、どちらかのコマンドの側には置かない
- 前のバージョンの起動の目印は、今の起動の並びを組む `launch_scripts.py` に置く。目印は、打ち直しの組み直し（`invoke.py`）と見分け（`recover.py`）の両方が使う。`recover.py` は `invoke.py` を import する。そのため、逆向きの依存を作らない場所が `launch_scripts.py` である

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/core/converge/sprint_pr.py` | 新設 | head のブランチとマージ先から、同じリポジトリの開いている PR を 1 本選び、選べなければ理由を返す | `adapters/github.py` | `sprint_pr`、`Unpicked`（新設） | `pick`（新設） |
| `plugins/ndf/src/ndf/core/converge/__init__.py` | 変更 | 部品の一覧の説明に `sprint_pr` を足す | — | — | — |
| `plugins/ndf/src/ndf/domains/crossrefactor/cli.py` | 変更 | `ndf refactor run` が `--pr-base` を受けたら PR を選び、選択に使った GitHub のクライアントを実行に引き継ぐ | `core/converge/sprint_pr.py`・`drive.py` | `cli` | `_picked_pr`（新設）、`_run`・`_drive_parsers`（変更） |
| `plugins/ndf/src/ndf/domains/crossreview/cli_args.py` | 変更 | `run` の `--pr` と `--pr-base` を、どちらか 1 つを必ず渡す組にする | — | `cli_args` | `_run_parser`（変更） |
| `plugins/ndf/src/ndf/domains/crossreview/cli.py` | 変更 | `ndf cross-review run` が `--pr-base` を受けたら PR を選び、選択に使った書き込みの口を収束ループに引き継ぐ | `core/converge/sprint_pr.py`・`repo.py` | `cli`、`Hub`（変更） | `_picked_pr`（新設）、`cmd_run`・`_begin_run`・`_run_locked`・`_github_hub`（変更） |
| `plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py` | 変更 | 最終ゲートの周ごとに、CI を待つ前に PR と HEAD を標準エラーへ出す | — | `final_gate` | `run_gate`（変更） |
| `plugins/ndf/src/ndf/core/route/launch_scripts.py` | 変更 | 既定のレビューの起動を台本で包まずに組み、リファクタリングの台本から `gh` を外す。前のバージョンの起動を見分ける | — | `launch_scripts`、`LegacyLaunch`（新設） | `review_launch`・`refactor_launch`（変更）、`legacy_review`・`legacy_refactor`（新設）。定数 `REFACTOR_WITH_SCOPE`（新設）、`LEGACY_REVIEW_WITH_PR`・`LEGACY_REFACTOR_WITH_PR`（改名）、`REVIEW_WITH_PR`・`REFACTOR_WITH_PR`（削除） |
| `plugins/ndf/src/ndf/core/route/__init__.py` | 変更 | 既定のレビューの起動に、差し込み `base` を `--pr-base` として渡す | `launch_scripts.py` | `route` | `review_pr_base`（新設）、`_review_value`（変更） |
| `plugins/ndf/src/ndf/progress/refactor_values.py` | 変更 | 既定のリファクタリングの起動に、マージ先を `--pr-base` として渡す | `launch_scripts.py` | `refactor_values` | `_default_launch`（変更） |
| `plugins/ndf/src/ndf/progress/invoke.py` | 変更 | 打ち直しで、保存した前のバージョンの既定の起動を今の既定の起動へ組み直す | `launch_scripts.py`・`refactor_values.py`・`route` | `invoke` | `_relaunched`・`launch_configured`（新設）、`_prepared`・`_fill_review`（変更） |
| `plugins/ndf/src/ndf/progress/recover.py` | 変更 | 既定のレビューの起動を、今の形と前のバージョンの形の両方で見分け、設定で差し替えた起動を除く | `launch_scripts.py`・`invoke.py` | `recover` | `is_default_review`・`launched_by_default`（変更） |
| `plugins/ndf/tests/core/converge/test_sprint_pr.py` | 新設 | `pick` の単体テスト | — | — | — |
| `plugins/ndf/tests/route/test_refactor_gate.py` | 変更 | 既定のリファクタリングの起動の並びと台本 | — | — | — |
| `plugins/ndf/tests/route/test_templates.py` | 変更 | PR を作るステップの `--base` とレビューの `--pr-base` が同じ値になること（受け入れ条件 6） | — | — | — |
| `plugins/ndf/tests/progress/test_invoke.py` | 変更 | 既定のレビューの起動の並びと、打ち直しの組み直し | — | — | — |
| `plugins/ndf/tests/progress/test_invoke_refactor.py` | 変更 | 既定のリファクタリングの起動の並びと、打ち直しの組み直し | — | — | — |
| `plugins/ndf/tests/progress/test_recover.py` | 変更 | 今の形と前のバージョンの形の見分けと、設定の条件 | — | — | — |
| `plugins/ndf/tests/domains/crossrefactor/test_gate_and_probe.py` | 変更 | 最終ゲートの標準エラーの行（受け入れ条件 7） | — | — | — |
| `plugins/ndf/tests/domains/crossrefactor/test_refactor_cli.py` | 変更 | `ndf refactor run` の PR の選択（受け入れ条件 1・3〜5） | — | — | — |
| `plugins/ndf/tests/domains/crossreview/test_crossreview_run.py` | 変更 | `ndf cross-review run` の PR の選択（受け入れ条件 2〜6） | — | — | — |

次の 4 つは、この詳細設計でファイル配置を決めたときに足した。そのため、設計書の「設計の結果」の触るファイルにも足した: `sprint_pr.py`・`core/converge/__init__.py`・`test_sprint_pr.py`・`test_recover.py`

## PR を選ぶ部品

満たす決定: 決定 1・決定 3、受け入れ条件 1・2・3・4・5

分け方の理由: 決定 1 のとおり、照会は既存の `GitHub.open_pulls_of_head` で行う。2 つのコマンドの違いは、GitHub の部品の作り方と、止まった結果の出し方（`result.stopped` に渡すツール名）だけである。そこで、照会と文の組み立てだけを `pick` に置き、部品を作るのと結果を出すのはそれぞれのコマンドに残す。`pick` が結果 JSON を作らずに `Unpicked` を返すのは、ツール名をこの部品が知らずに済むためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Unpicked` | `plugins/ndf/src/ndf/core/converge/sprint_pr.py` | 新設 | `class Unpicked(NamedTuple)`（`summary: str`・`detail: str`） | PR を選べなかったときの、結果 JSON の `summary` と `cause.detail` の組を持つ |
| `pick` | 同上 | 新設 | `pick(hub: github.GitHub, branch: str, pr_base: str) -> int \| Unpicked` | `hub` のリポジトリで、head が `branch`・マージ先が `pr_base`・開いている・フォークでない PR の番号を返し、無いか照会に失敗すれば `Unpicked` を返す |

- `pick`
  - 事後条件: 番号を返すのは、`open_pulls_of_head(branch, enough=1, base=pr_base)`（`forks` は既定の偽）が 1 本以上返したときで、その先頭の番号である。設計書の前提 1（同じ head とマージ先の組で開いている PR は、GitHub では同時に 1 本しか作れない）により、多くとも 1 本である
  - 事後条件: `Unpicked` の `summary` と `detail` は、どちらも空白だけにならない
  - 副作用: `open_pulls_of_head` を 1 回呼ぶ。GitHub の GraphQL API へのリクエストは、通常は 1 件（1 ページ 100 件）である。最初のページに同じリポジトリの PR が無く、続きのページがあるときだけ、ページごとに 1 件増える。上限は `github.list-pages` の 50 ページで、超えると `GitHubError`（照会の失敗）になる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `pick` | 開いている PR が無い | スプリントの PR を作っていない。マージ済みか、別のマージ先の PR しか無い。フォークの PR しか無い | `open_pulls_of_head` が空を返す | 呼び出し元へ返す（`Unpicked`） | `summary` は「`<リポジトリ>` の `<ブランチ>` から `<マージ先>` への開いている PR が無い。`<ブランチ>` から `<マージ先>` への PR（Draft でよい）を作ってから打ち直す」。`cause.detail` は「`<リポジトリ>` の `<ブランチ>` から `<マージ先>` への開いている PR が無い」。呼び手が `precondition`・終了コード 3 で出す | 後始末は無い。PR を作ってから打ち直せる |
| `pick` | 照会が失敗した（`GitHubError`） | 認証切れ・ネットワーク・ページの上限（`github.list-pages`） | `open_pulls_of_head` | 呼び出し元へ返す（`Unpicked`） | `summary` は「`<リポジトリ>` の `<ブランチ>` から `<マージ先>` への PR を探す GitHub への照会に失敗した」。`cause.detail` は例外の文で、空白だけなら「GitHub への照会が失敗した（説明が空）」。呼び手が `precondition`・終了コード 3 で出す | 後始末は無い。認証かネットワークを直してから打ち直せる |

照会の失敗を `transient`（打ち直せば通りうる失敗）にせず `precondition` にするのは、設計書の入出力のコントラクトの表に従うためである。`summary` で「PR が無い」と分けるので、conductor が PR を作ろうとして取り違えることは無い。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `pick` | `GitHub.open_pulls_of_head`（`adapters/github.py`） | `grep -n "def open_pulls_of_head" plugins/ndf/src/ndf/adapters/github*.py` | 使う。開いている PR とマージ先に GitHub の側で絞り、フォークを除く（決定 1） |
| `pick` | `ci_cli.py` のブランチとマージ先から開いた PR を選ぶ処理（`open_pulls_of_head(args.branch, enough=1, base=args.base)`） | `grep -n "open_pulls_of_head" plugins/ndf/src/ndf/ci_cli.py` | 使えない。`ndf ci` のツール名で結果 JSON を作り、照会の失敗を例外のまま上げる。照会の呼び方は同じにそろえる |
| `pick` | `GitHub.pulls_by_head` | `grep -n "def pulls_by_head" plugins/ndf/src/ndf/adapters/github*.py` | 使えない。マージ済みの PR も新しい順に返す（設計書のテスト設計の受け入れ条件 1・4 の壊し方） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `pick` | 偽の GitHub が開いている PR を 1 本返すと、その番号を返す。`open_pulls_of_head` に `branch`・`enough=1`・`base=pr_base` を渡し、`forks=True` を渡さない | 偽の GitHub が空を返すと、`summary` に PR を作るよう書いた `Unpicked` を返す | `GitHubError` で、`summary` に照会に失敗したと書き、PR を作るよう書かない。例外の文が空白だけなら `detail` は固定文になる |

## リファクタリングのコマンドの PR の選択

満たす決定: 決定 1、受け入れ条件 1・3・4・5

分け方の理由: 作業の記録の保存先（`rf<PR>`。`workspace.root_of`）は PR の番号で決まるので、PR は `drive.drive` を呼ぶ前に選ぶ（設計書の「同じファイルを触る別の変更」）。GitHub の部品は、`drive` が PR へ書き込むのと同じ `drive.Ports.github` から作る。そのため、照会先と書き込み先が同じ設定から決まる。

選択に使った GitHub の部品は、`drive.drive` に引き継ぐ。既定の `Ports.github` は、呼ぶたびに `github.client()` を作る。環境変数にトークンが無い利用者では、作るたびに `gh auth token` を起動する。選択のために作った部品を捨てると、既定の起動 1 回につき認証の取得が 1 回増える。`Ports` は、GitHub の部品を作る関数を欄 `hub` に持ち、メソッド `Ports.github` はその関数で部品を作る（欄が無ければ `github.client()` で作る）。そこで `_picked_pr` は、欄 `hub` を差し替えて作った部品を返す `Ports`（`dataclasses.replace(ports, hub=lambda _work: 選択に使った部品)`）を返し、`_run` はその `Ports` を `drive.drive` に渡す。`drive` が部品を求める作業場所は `a.work` と同じなので、同じ部品を使っても照会先と書き込み先は変わらない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_picked_pr` | `plugins/ndf/src/ndf/domains/crossrefactor/cli.py` | 新設 | `_picked_pr(a: argparse.Namespace, ports: drive.Ports) -> drive.Ports \| dict[str, Any]` | `--pr-base` を受けたときに `sprint_pr.pick` で PR を選んで `a.pr` に入れ、選択に使った GitHub の部品を引き継ぐ `Ports` を返す。部品を作れないか PR を選べなければ `precondition` の結果を返す |
| `_run` | 同上 | 変更 | `_run(a: argparse.Namespace) -> dict[str, Any]`（変えない） | `drive.Ports` を 1 つ作り、`_picked_pr` が返した `Ports` で `drive.drive(run_config(a), ports)` を呼ぶ |
| `_drive_parsers` | 同上 | 変更 | 変えない | `run` の `--pr` と `--pr-base` を、必須の排他の組（`add_mutually_exclusive_group(required=True)`）にする |

- `_picked_pr`
  - 事前条件: `a.pr` と `a.pr_base` のどちらか 1 つだけが None でない（引数の解析が保証する）
  - 事後条件: `Ports` を返したときは `a.pr` が整数である。`--pr` を渡したときは照会せず、受け取った `ports` をそのまま返す
  - 事後条件: `--pr-base` で `Ports` を返したときは、その `Ports.github` が何度呼ばれても、選択に使った部品を返す
  - 副作用: `--pr-base` のときだけ、GitHub の部品を 1 回作り（認証の取得が 1 回）、`pick` を 1 回呼ぶ。API のリクエストの数は `pick` の副作用のとおり（通常 1 件、上限 50 件）である。`drive` の中では部品を作り直さないので、既定の起動 1 回の認証の取得は、`--pr` で起動したときと同じ回数か、それより少ない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_picked_pr` | GitHub の部品を作れない（`GitHubError`） | 認証を取得できない（トークンが無い・`gh` にログインしていない） | `Ports.github` の `github.client()` | 止める | `result.stopped(TOOL, "precondition", 例外の文, summary="<リポジトリ> の PR を探す GitHub の認証を取得できない")`、終了コード 3。`summary` に PR を作るよう書かない | 作業の記録を作らない。認証を直してから打ち直せる |
| `_picked_pr` | PR を選べない | `pick` が `Unpicked` を返した | `pick` | 止める | `result.stopped(TOOL, "precondition", 説明, summary=要約)`、終了コード 3 | 作業の記録を作らない。PR を作ってから打ち直せる |
| `_picked_pr` | リポジトリを求められない（`GitError`） | 作業場所のリモートを読めない | `Ports.github` の `remote_repo` | 呼び出し元へ返す（`main` の `STOP_KINDS` が `precondition` にする。今と同じ） | `precondition` の結果 JSON、終了コード 3 | 同上 |
| `_drive_parsers` | `--pr` と `--pr-base` の両方か、どちらも無い | 呼び出しの誤り | `argparse` | 止める（今の解析の誤りと同じ） | 終了コード 2（`invalid`） | 引数を直して打ち直す |

部品を作れない失敗を `_picked_pr` の中で `precondition` にするのは、`pick` の照会の失敗と同じ止まり方にそろえるためである。拾わないと、`main` が `GitHubError` を `transient` にするので、設計で約束した `precondition` にならない。

既定の起動の台本は、今と同じく、範囲の差分が空のときに `ndf refactor run` を打たずに止まる。PR も差分も無いときは、これまでの「PR が無い」でなく「差分が空」で止まる。差分が空なら PR があっても走らないので、どちらで止まっても利用者の次の手（差分を作るか PR を作るか）は止まった文から読める。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_picked_pr` | 偽の GitHub が開いている PR を返すと、その番号で走る（受け入れ条件 5）。`--pr` を渡すと照会しない。`--pr-base` で走り切る間に、GitHub の部品を作る関数（偽の `Ports.hub`）が 1 回だけ呼ばれる | 開いている PR がベースブランチと違うマージ先のものしか無いと走らない（受け入れ条件 3）。マージ済みと開いている PR が両方あると、開いている PR で走る（受け入れ条件 4） | PR が無いと、提案の担当を起動せずに `precondition` を返す（受け入れ条件 1）。照会の失敗で `precondition` を返し、`summary` が PR を作るよう書かない。部品を作る関数が `GitHubError` を上げると、提案の担当を起動せずに `precondition` と終了コード 3 を返す。偽の GitHub が受けたリポジトリが、PR へ書き込む部品と同じ |

## レビューのコマンドの PR の選択

満たす決定: 決定 1・決定 3、受け入れ条件 2・3・4・5・6

分け方の理由: 状態の保存先とロックは PR の番号で決まる（`_ready` の `_open_session(layout, args.pr, ...)`）ので、PR は `_ready` より前に選ぶ。

処理の順序は次のとおりにする。前の起動の出力（`--reviewed-out`・`--reviewed-pr-out`）を消すのは、起動できると確かめてからにするためである。これは、`_begin_run` が明示された `--repo` を片付けの前に確かめる今の決まり（`cmd_run` の説明と PR 4638 の C4）と同じである。

1. `_begin_run` が、片付けの前に照会するリポジトリを決める。`--pr-base` を受けたときは、`--repo` が無くても `repo.resolve_target_repo(args.repo, None, <作業場所>)` で決める。決められなければ、出力を消さずに `invalid` で止まる
2. `_begin_run` が、前の起動の出力を片付ける（`outputs.settle`。今のまま）
3. `_begin_run` が、決めたリポジトリを `args.repo` に入れ、子の `gh` にも `GH_REPO` で渡す（`--repo` を受けたときと同じ）
4. `_picked_pr` が、書き込みの口（`HUB(args.repo, None, <作業場所>)`）を 1 つ作り、その口で PR を照会する

PR を選べずに止まったときは、手順 2 で前の起動の値を片付けた後なので、前の起動の値は残らない（`cmd_run` の説明の決まり）。

`--repo` が無いときに `args.repo` を入れるのは、詳細設計で決めた扱いで、理由は次のとおりである。`HUB` は `--repo`・状態ファイルの対象・作業場所のリモートの順でリポジトリを決める。そのため、`args.repo` が無いままだと困る場合がある。状態ファイルの対象が作業場所のリモートと違うとき、照会したのと別のリポジトリへ書く。`args.repo` に入れれば、`_run_locked` の既存の確かめ（`--repo` と状態ファイルの対象が違えば `precondition`）が、その場合を止める。

選択に使った書き込みの口は、`_run_locked` に引き継ぐ。今の `_run_locked` は、`hub_once` で 1 回の run に 1 つの口を作り、認証の取得（`gh auth token` の起動など）を 1 回にしている。選択で作った口を捨てて `hub_once` が作り直すと、既定の起動 1 回につき認証の取得が 1 回増える。そこで `_run_locked` は、引き継いだ口があれば `hub_once` の最初の値にする。`args.repo` が入っているので、`HUB(args.repo, state_repo, ...)` も同じリポジトリを選ぶ。そのため、引き継いだ口を使っても書き込み先は変わらない。

PR の照会は書き込みの口から行う。口に `pick` の欄を足し、`_github_hub` は口を作るのと同じ GitHub の部品で `sprint_pr.pick` を呼ぶ関数を入れる。口の外で別の部品を作らないためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Hub` | `plugins/ndf/src/ndf/domains/crossreview/cli.py` | 変更 | 欄 `pick: Optional[Callable[[str, str], int \| sprint_pr.Unpicked]] = None` を足す | head のブランチとマージ先から PR を選ぶ口（無ければ選べない） |
| `_github_hub` | 同上 | 変更 | 変えない | 口を作るのと同じ GitHub の部品で `sprint_pr.pick` を呼ぶ関数を `pick` に入れる |
| `_begin_run` | 同上 | 変更 | 変えない | `--pr-base` を受けたときは、`--repo` が無くても片付けの前に照会するリポジトリを決め、片付けの後に `args.repo` と `GH_REPO` に入れる |
| `_picked_pr` | 同上 | 新設 | `_picked_pr(args: argparse.Namespace) -> tuple[Optional[int], Optional[Hub]]` | `--pr-base` を受けたときに書き込みの口を作り、`Hub.pick` で PR を選んで `args.pr` に入れ、口を返す。止まったときは止まった結果を出した終了コードを返す |
| `_run_locked` | 同上 | 変更 | `_run_locked(args: argparse.Namespace, cfg: RunConfig, state_repo: Optional[str], session: Session, picked: Optional[Hub]) -> int` | 引き継いだ口があれば、`hub_once` の最初の値にする |
| `cmd_run` | 同上 | 変更 | `cmd_run(args: argparse.Namespace) -> int`（変えない） | `_begin_run` の後、`_ready` の前に `_picked_pr` を呼び、返った口を `_run_locked` に渡す |
| `_run_parser` | `plugins/ndf/src/ndf/domains/crossreview/cli_args.py` | 変更 | 変えない | `run` の `--pr` と `--pr-base` を、必須の排他の組にする |

- `_picked_pr`
  - 事前条件: `args.pr` と `args.pr_base` のどちらか 1 つだけが None でない。`--pr-base` のときは、`_begin_run` が `args.repo` を入れてある
  - 事後条件: 終了コードが None のときは `args.pr` が整数である。`--pr` を渡したときは照会せず、口も作らない（`(None, None)` を返す）
  - 副作用: `--pr-base` のときだけ、書き込みの口を 1 つ作り（認証の取得が 1 回）、`pick` を 1 回呼ぶ。API のリクエストの数は `pick` の副作用のとおり（通常 1 件、上限 50 件）である
- `_run_locked`
  - 事後条件: `picked` があれば、1 回の run で `HUB` を呼ばない。無ければ今と同じく `HUB` を多くとも 1 回呼ぶ

head のブランチは `args.branch`、無ければ `_branch_of(<作業場所>)` で、`_run_config` と同じ規則で決める。`<作業場所>` も `_run_config` と同じ規則で決め、`_run_locked` が使う `cfg.worktree` と同じ値にする。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_begin_run` | リポジトリを求められない（`RepoUnresolved`） | 作業場所のリモートを読めない・`--repo` の形が違う | `repo.resolve_target_repo` | 止める（`--repo` の誤りと同じ） | `invalid` の結果 JSON、終了コード 2 | 前の起動の出力を消さない。状態ファイルとロックを作らない。リモートか `--repo` を直してから打ち直せる |
| `_picked_pr` | 書き込みの口を作れない（`GitHubError`） | 認証を取得できない（トークンが無い・`gh` にログインしていない） | `HUB` の中の `github.client()` | 止める | `_stop("precondition", 例外の文, summary="<リポジトリ> の PR を探す GitHub の認証を取得できない")` の結果 JSON、終了コード 3。`summary` に PR を作るよう書かない | 状態ファイルとロックを作らない。認証を直してから打ち直せる |
| `_picked_pr` | PR を選べない | `Hub.pick` が `Unpicked` を返した | `pick` | 止める | `_stop("precondition", 説明, summary=要約)` の結果 JSON、終了コード 3（決定 3）。これまでの終了コード 1 だけの停止をやめる | 状態ファイルとロックを作らない。PR を作ってから打ち直せる |
| `_run_locked`（確かめは変えない） | 照会したリポジトリと状態ファイルの対象が違う | 状態ファイルが別のリポジトリのレビューのもの | 既存の `--repo` と状態の比較 | 止める（今のまま） | `precondition` の結果 JSON、終了コード 3 | 別の `--state-dir` を指定して打ち直す |

口を作れない失敗を `_picked_pr` の中で拾うのは、拾わないと `cmd_run` の外へ未処理の例外として出て、設計で約束した `precondition` の結果 JSON にならないためである。

終了コード 1 だけを見ている呼び手が無いことは、次の検索で確かめた（2026-12-07、この作業場所の `sprint/p9-lrefstep-r2`）。

```bash
grep -rn "exit_cause" plugins/ndf/contracts/templates
grep -rn '"review"' plugins/ndf/contracts/templates/*.json | grep '"id"'
```

これまで `REVIEW_WITH_PR` の台本を使っていたレビューのステップは、どれも `exit_cause`（終了コードを停止理由へ読み替える、テンプレートの欄）を持っていなかった。該当するのは `check`・`cross-review`・`design`・`document-review` のステップ `review` である。そのため、結果 JSON の無い終了コード 1 は、ステップの結果を作る `steps.outcome_of` で停止理由 `unknown` に読まれていた。終了コード 1 を停止理由に読み替えるステップは、台本の変わらない `impl`・`docs-ci`・`design` の `head-check` などだけである。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_picked_pr` | 開いているスプリントの PR だけがあると、その PR で走る（受け入れ条件 5）。`--pr` を渡すと照会しない。`--pr-base` で走り切る間に、偽の `HUB` が 1 回だけ呼ばれる | 違うマージ先の PR しか無いと走らない（受け入れ条件 3）。同名のフォークの PR が先頭に来ても、同じリポジトリの PR で走る（受け入れ条件 4） | PR が無いと、相手役を起動せずに `precondition` と終了コード 3 を返す（受け入れ条件 2）。`--purpose code` の起動でも、`summary` が `--branch` から `--pr-base` への PR を作るよう書く（受け入れ条件 2・6）。照会の失敗で `summary` が PR を作るよう書かない。偽の `HUB` が `GitHubError` を上げると、相手役を起動せずに `precondition` と終了コード 3 を返す |
| `_begin_run` | `--repo` を省いた `--pr-base` の起動で、作業場所のリモートから決めたリポジトリが `args.repo` と `GH_REPO` に入る | — | `--repo` を省き、作業場所のリモートを読めないとき、前の起動の `--reviewed-out` と `--reviewed-pr-out` を消さずに `invalid` で止まる |
| `_run_parser` | `--pr` だけ、`--pr-base` だけを受ける | — | 両方か、どちらも無いと解析の誤りで止まる |

## 既定の起動の組み立て

満たす決定: 決定 1・決定 2、受け入れ条件 1・2・6

分け方の理由: 決定 2 のとおり、`--pr-base` は PR を作るステップと同じ差し込み `base` から決める。差し込み `base` を求める規則（差し込みが無ければ `default_base`）は、今は `_review_value` の中にしか無い。`invoke._fill_review` も同じ規則でマージ先を求める必要があるので、`route.review_pr_base` に分けて 2 か所から使う。`review_launch`・`refactor_launch` に引数を足すのは、台本の中で PR を引かなくなり、マージ先を組む時点に並びへ入れる必要があるためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `review_launch` | `plugins/ndf/src/ndf/core/route/launch_scripts.py` | 変更 | `review_launch(template_name: str, branch: str, base: str, pr_base: str) -> list[str]` | `impl`・`design-pr-review` は今のまま、ほかのテンプレートは台本で包まずに `[*review_command(template_name, base), "--branch", branch, "--pr-base", pr_base]` を返す |
| `refactor_launch` | 同上 | 変更 | `refactor_launch(branch: str, diff_ref: str, base: str, pr_base: str, gate: Sequence[str]) -> list[str]` | `["bash", "-c", REFACTOR_WITH_SCOPE, diff_ref, <ndf>, "refactor", "run", "--branch", branch, "--base", base, "--pr-base", pr_base, *gate]` を返す。`diff_ref` と `base` は #4634 の `command.base_ref` が返す組（差分に渡す完全な名前と、`--base` の短い表記）である |
| `review_pr_base` | `plugins/ndf/src/ndf/core/route/__init__.py` | 新設 | `review_pr_base(values: Mapping[str, Value]) -> Optional[str]` | 差し込み `base` があればその値を、無ければ `repo` の `default_base` を返す（決まらなければ None） |
| `_review_value` | 同上 | 変更 | 変えない | `review_pr_base` で得たマージ先を、`impl` のリモート名を付ける前の値のまま `review_launch` の `pr_base` に渡す |
| `_default_launch` | `plugins/ndf/src/ndf/progress/refactor_values.py` | 変更 | 変えない | 求めたマージ先（`pr_target("sprint")`）を、起点（`command.base_ref` の組）と別に `refactor_launch` の `pr_base` に渡す |
| `_fill_review` | `plugins/ndf/src/ndf/progress/invoke.py` | 変更 | 変えない | 既定の起動を `gathered` で組み直すとき、`review_pr_base(values)` を `pr_base` に渡す |

`impl` と `design-pr-review` は `pr_base` を使わない。2 つは保存した番号か決まった番号で PR を選ぶ台本（`REVIEW_WITH_SAVED_PR`・`REVIEW_WITH_PR_URL`）のままで、マージ済みの PR を選ぶ事象が起きないためである（設計書の今の姿の表）。引数を省ける形にせずに必ず受け取るのは、ほかのテンプレートで渡し忘れたときに、型の検査とテストが落ちるようにするためである。

`cross-refactoring` のテンプレートは差し込み `base` を持たない。`_default_launch` は今と同じくブランチ戦略の `pr_target("sprint")` からマージ先を求め、これは `default_base` と同じ値である。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `REFACTOR_WITH_SCOPE` | 定数（台本の本文） | `plugins/ndf/src/ndf/core/route/launch_scripts.py` | これまでの `REFACTOR_WITH_PR` を、位置引数の並びの変更に合わせて書き換えた本文。下の「台本の本文の変え方」のとおりに変える |
| `LEGACY_REVIEW_WITH_PR` | 定数（目印） | 同上 | この変更の前の `REVIEW_WITH_PR` の本文。前のバージョンの起動を見分けるためだけに持ち、起動しない |
| `LEGACY_REFACTOR_WITH_PR` | 定数（目印） | 同上 | この変更の前の `REFACTOR_WITH_PR` の本文。同上 |

#### 台本の本文の変え方

これまでの台本は、`$0` がブランチ、`$1` が起点で、本文の先頭の `ref=$1; shift` で起点を取り出してから、`"$@"`（先頭の `$1` が `ndf` の実行ファイル）を `ndf refactor run` の並びとして使っていた。新しい並びでは、`$0` が起点、`$1` が `ndf` の実行ファイルになる。そのため、`gh pr view` と `--pr` を外すだけでは足りず、次の 4 点を変える。

- 本文の先頭を `ref=$0` にし、`shift` を取り除く。`shift` を残すと、`ndf` の実行ファイルが引数から落ちる
- `gh pr view` で PR の番号を引く 5 行（PR が無いときの `contracts emit` を含む）を取り除く
- 最後の行を `exec "$@" --scope "${files[@]}"` にする（`--pr "$n"` を取り除く）
- 差分を読めない・空のときの `exec "$1" contracts emit ...` は今のまま残す。`$1` は `ndf` の実行ファイルのままなので、正常時（`exec "$@"`）と停止時（`exec "$1" contracts emit`）の両方で同じ実行ファイルを打つ

`REFACTOR_WITH_PR` を `REFACTOR_WITH_SCOPE` に改名するのは、台本が PR を引かなくなり、名前が中身と食い違うためである。前のバージョンの本文は、名前に `LEGACY_` を付けて目印として残す（決定 5）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `review_pr_base` | マージ先を決められない（`RouteError`） | ブランチ戦略の設定が無い・形が違う | `default_base` | 呼び出し元へ返す（今の `_review_value` と同じ） | 今と同じく、プランを組めない理由で止まる | 設定を直して打ち直す |
| `REFACTOR_WITH_SCOPE` | 差分を読めない・差分が空 | 起点が無い・スプリントの変更が無い | `git diff` の終了コードとファイルの数 | 止める（今のまま） | `precondition` の結果 JSON（この止まり方は #4634 の設計の受け入れ条件 7 が縛る。この文書の受け入れ条件 7 とは別） | 取得し直してから打ち直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `review_launch` | `cross-review`・`check`・`design`・`document-review` で、`--branch` と `--pr-base` を後ろに持つ `ndf cross-review run` の並びを返し、`sh -c` で包まない | `impl`・`design-pr-review` は今と同じ並びを返す | — |
| `refactor_launch` | 台本の位置引数が起点だけで、並びに `--pr-base` があり `--pr` が無い。台本を打つと、`ndf` の実行ファイルの位置に置いた偽の実行ファイルが `refactor run ... --scope <差分のファイル>` の引数で起動される | 台本の本文に `gh` と `shift` が無い | 起点からの差分が空のとき、偽の実行ファイルが `contracts emit` の引数で起動される（`ndf` の実行ファイルを起点と取り違えない） |
| `review_pr_base` | 差し込み `base` があればその値を返す | `base` が無く `repo` があれば `default_base` を返す | ブランチ戦略の設定が無ければ `RouteError` |
| `_review_value`・`_default_launch` | 設定 `sprint.doc_prs` が `base` でも `sprint` でも、PR を作るステップの `--base` とレビューの `--pr-base` が同じ値（設計書のテスト設計の受け入れ条件 6 の行の 3 つの組。(1) テンプレート `design` のステップ `pr` とレビュー、(2) 設計の工程の `pr` と `design-review`、(3) 文書の工程の `docs-pr` と `docs-review`） | `impl` の `--base` は `<リモート名>/<base>` で、`--pr-base` は付かない | — |
| `_fill_review` | 範囲が「まだレビューしていない差分」のステップで、`--base` が `gathered` になり、`--pr-base` は差し込み `base` のまま | 設定の起動なら今と同じく後ろへ `--base <gathered>` を足すだけ | — |

台本を打つ 2 つのテストは、`test_templates.py` の今の `_run_refactor_wrap` を使う 2 つのテスト（`gh` が番号を返す場面と、PR が無い場面）を置き換える。`gh` を外すと今の 2 つの場面は無くなるので、子のプロセスを起動するテストの数は増えない。#4634 の起点の規則が正常系のテストに組み込む条件（`origin/main` という名前のタグと、別のコミットを指すリモート追跡ブランチ `origin/main` があっても、差分の起点がリモート追跡ブランチになる）は、置き換えた正常のテストに引き継ぐ。

## 前のバージョンの起動の組み直し

満たす決定: 決定 2・決定 5、受け入れ条件 1・2

分け方の理由は次の 3 つである。

- 前のバージョンの形を見分ける処理は、2 か所が使う。打ち直しの組み直し（`invoke._relaunched`）と、止まった工程の回復の案内（`recover.is_default_review`）である。どちらも同じ形を見分けるので、見分ける関数は `launch_scripts` に 1 つずつ（レビューとリファクタリング）置く
- 組み直しには、最初に組むときと同じ関数（`route.launch_values`・`_fill_review`・`refactor_values.fill`）を使う。組み直し専用の組み立ては持たない（決定 5 の組み直し方）
- 設定の条件の判定も、`_relaunched` と `recover.launched_by_default` の 2 か所が使う。そこで `launch_configured` を 1 つ置く。設定の値は既存の `_project_value` を通して読む

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `LegacyLaunch` | `plugins/ndf/src/ndf/core/route/launch_scripts.py` | 新設 | `class LegacyLaunch(NamedTuple)`（`branch: str`・`pool: Optional[str]`） | 前のバージョンの既定の起動から引き継ぐブランチと、区分の名前（無ければ None）を持つ |
| `legacy_review` | 同上 | 新設 | `legacy_review(template_name: str, value: Any, pool_flag: str) -> Optional[LegacyLaunch]` | 値が、そのテンプレートの前のバージョンの既定のレビューの起動（後ろに `<pool_flag> <区分>` が付いた形を含む）なら、ブランチと区分を返す |
| `legacy_refactor` | 同上 | 新設 | `legacy_refactor(value: Any) -> Optional[str]` | 値が、前のバージョンの既定のリファクタリングの起動なら、ブランチを返す |
| `launch_configured` | `plugins/ndf/src/ndf/progress/invoke.py` | 新設 | `launch_configured(location: Path, key: str) -> bool` | 作業場所の設定に、差し込み `key`（`review`・`refactor`）を差し替える起動（`workflow.launch.<key>`）があるかを返す |
| `_relaunched` | 同上 | 新設 | `_relaunched(run: StageRun, t: route.Template, held: Mapping[str, Any], work_dir: Path, cwd: Path) -> dict[str, route.Value]` | 保存した差し込みのうち、前のバージョンの既定の起動で、作業場所の設定に差し替える起動（`workflow.launch.<key>`）が無い `review`・`refactor` を、今の既定の起動に組み直し、変えたときだけ `values.json` を書き直して差し込みを返す |
| `_prepared` | 同上 | 変更 | 変えない | 同じプランの `values.json` を使うとき、`_relaunched` が返した差し込みを使う |
| `is_default_review` | `plugins/ndf/src/ndf/progress/recover.py` | 変更 | 変えない | 今の既定の形（目印 `_ARG0`・`_BASE`・`_PR_BASE`）か、`legacy_review` が当たる前のバージョンの形なら、既定の起動とみなす |
| `launched_by_default` | 同上 | 変更 | 変えない | 保存した差し込みの作業場所の設定に `workflow.launch.review` があれば、形が一致しても既定の起動とみなさない |

- `legacy_review`
  - 事後条件: 当たるのは、値が次の並びで、後ろが空か `[<pool_flag>, <区分>]` のときだけである
    - `["sh", "-c", LEGACY_REVIEW_WITH_PR, <ブランチ>, <ndf>, "cross-review", "run", "--base", <起点>, "--purpose", <テンプレートの purpose>]`
  - 事後条件: `impl`・`design-pr-review` には当たらない（前のバージョンでもこの台本を使っていない）
- `legacy_refactor`
  - 事後条件: 当たるのは、次の 3 つをすべて満たすときだけである
    - 値が `["bash", "-c", LEGACY_REFACTOR_WITH_PR, <ブランチ>, <起点>, <ndf>, "refactor", "run", "--branch", <ブランチ>, "--base", <起点>]` で始まる
    - 2 つの `<ブランチ>` と 2 つの `<起点>` がそれぞれ同じである
    - 続きが `--required` か `--local-test` で始まる
- `_relaunched`
  - 事前条件: `held` は `read_values` が返した同じプランの値である
  - 事後条件: `review` を組み直したときは、`route.launch_values` で組んだ値に `_fill_review(by_default=True)` を通す。`pool` があれば `[plan_runs.POOL_FLAG, pool]` を後ろに付ける。組むときのブランチは `LegacyLaunch.branch`、マージ先と差分の起点は今の規則（差し込み `base`・`gathered`）で求める
  - 事後条件: `refactor` を組み直したときは、保存した `refactor` を除き、ブランチを引き継いだ差し込みで `refactor_values.fill` を呼んだ値を使う。起点は `command.base_ref`（#4634 の設計の決定 1）で求め直し、保存した `--base` を引き継がない
  - 事後条件: 組み直した差し込みがあれば、`write_values` で `values.json` を書き直す。プランの名前・工程の入力・描画の条件（`local_tests`・`lint`）・記録済みの値（`released_of(held)`）は保存した値のまま書く
  - 副作用: `values.json` の書き直し。標準エラーへ 1 行「ℹ 前のバージョンが組んだ既定の起動（`<差し込みの名前>`）を今の既定の起動に組み直した。PR を選び直すので、前の実行と別の PR になれば、前の PR の作業の記録は引き継がない」。`refactor_values.fill` が候補のファイルを書き直す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_relaunched` | 設定を読めない・マージ先を決められない（`RouteError`） | `.ndf/project.json` が読めない・ブランチ戦略の設定が無い | `_project`・`default_base`・`refactor_values.fill` | 呼び出し元へ返す（`prepare_plan` と同じく、打ち直しの失敗として止まる） | 今の `prepare_plan` の失敗と同じ止まり方 | `values.json` は書き直さない。設定を直して打ち直せる |
| `_relaunched` | `values.json` を書けない（`OSError`・`EntryUnsafe`） | 保存先の権限・ほかの利用者のファイル | `write_values` | 呼び出し元へ返す（`write_released` の失敗と同じ扱い） | `precondition` で止まる | 書けなかった `values.json` は元のまま。保存先を直して打ち直せる |
| `launch_configured` | 設定を読めない（`RouteError`） | 同上 | `_project` | 呼び出し元へ返す | — | — |
| `launched_by_default` | 設定を読めない | 同上 | `launch_configured` | 既定値で続ける（偽を返す。今の「値が無いか読めなければ偽」と同じ） | 回復の案内に既定の起動の選択肢を載せない | 後始末は無い |

`launched_by_default` が設定を読めないときに偽を返すのは、今の関数が「値を読めなければ既定とは確かめられない」として偽を返す決まり（`recover.py` の説明）に合わせたためである。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_relaunched` | 値が前のバージョンの既定の形で、設定に差し替える起動が無い | 組み直して `values.json` を書き直す |
| `_relaunched` | 値が前のバージョンの既定の形で、設定に差し替える起動がある | 組み直さない（設定の条件。利用者が書いた起動） |
| `_relaunched` | 値が今の既定の形か、設定の起動か、差し込みが無い | 組み直さず、`values.json` も書き直さない |
| `is_default_review` | 今の既定の形（後ろが空か区分の引数） | 真 |
| `is_default_review` | 前のバージョンの既定の形（`legacy_review` が当たる） | 真 |
| `is_default_review` | どちらにも当たらない | 偽 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `legacy_review` | 前のバージョンの `review_launch` が組んだ並びに当たり、ブランチを返す。後ろの `--round-pool <区分>` の区分も返す | 後ろに区分の引数以外が付いた並び、`purpose` がテンプレートと違う並びには当たらない | 今の既定の形、設定の起動、文字列でない値には当たらない |
| `legacy_refactor` | 前のバージョンの `refactor_launch` が組んだ並び（後ろに `--candidates <パス>` が付いた形を含む）に当たる | 2 つのブランチの値が違う並びには当たらない | 今の既定の形には当たらない |
| `_relaunched` | 前のバージョンのレビューの起動を保存した止まった工程を打ち直すと、今の既定の起動に組み直し、`values.json` を書き直す。リファクタリングでは `--base` が `origin/<ベースブランチ>` になり、保存した `--base main` を使わない | 保存した起動の後ろの `--round-pool <区分>` が、組み直した起動の後ろにも付く | 設定 `workflow.launch.review` に前のバージョンと同じ形の起動を書いたプロジェクトでは、組み直さない |
| `is_default_review`・`launched_by_default` | 今の形と前のバージョンの形の両方を既定の起動とみなす | 後ろに区分の引数が付いた形もみなす | 設定に `workflow.launch.review` があれば、形が一致しても既定の起動とみなさない |

## 最終ゲートの出力

満たす決定: 決定 4、受け入れ条件 7

分け方の理由: 標準エラーへ出す 1 行は周ごとに 1 回で、関数を分けるほどの処理ではないので、`run_gate` の繰り返しの中に置く。出す位置は、HEAD を送った直後（`send` の後）で、マージ可否の待ち（`ensure_mergeable`）と CI の待ち（`port.wait`）のどちらよりも前にする。マージ可否の待ちも眠って待つことがあり、その途中で打ち切られても行が残るようにするためである（詳細設計で決めた位置）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `run_gate` | `plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py` | 変更 | 変えない | 周ごとに、HEAD を送った後で待ち始める前に、標準エラーへ「最終ゲート: PR #`<番号>` の HEAD `<SHA>` の CI を待つ（`<周>` 周目）」を 1 行出す |

- `run_gate`
  - 副作用: 標準エラーへ周ごとに 1 行書き、すぐに書き出す（`flush=True`）。周の番号は `round_no + 1` である

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `run_gate` | 待ちの途中で打ち切られる | プランのステップの時間の上限 | プランの側（子の外） | 止める（プランの側の今の扱い） | ステップのログ（`<状態の保存先>/steps/<ステップ>.log`）に、待っていた PR と HEAD の行が残る | 今と同じく、同じコマンドで最終ゲートから続けられる |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `run_gate` | PR の番号・送った HEAD の SHA・周の番号 | 標準エラー（プランのステップがステップのログへ足す） | 認証の値・CI のログの本文 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `run_gate` | 1 周目で、PR の番号と送った HEAD の SHA を含む行を標準エラーへ出す | 落ちたテストを直して 2 周目に入ると、送り直した HEAD と「2 周目」の行をもう 1 行出す | CI の待ちの途中で止めても、行が既に出ている（行を出す位置を待ちの後へ移すと落ちる） |
