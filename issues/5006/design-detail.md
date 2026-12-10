# #5006 の詳細設計: レーンの Pull Request の衝突と遅れを、工程が止まる前にオーガナイザーへ知らせる

設計文書 [issue-5006-design.md](./issue-5006-design.md) の構成要素と構造を、ファイルと関数の粒度へ下ろした文書である。新設する関数が 2 つ以上あるため、設計文書の「どこを変えるか」に畳まずに別ファイルにした（新設する関数 13・シグネチャを変える関数 0）。

既存の関数のシグネチャは変えない。読み直し（`run.observe`）・判断（`run_decide`）・計画の状態（`status_of`）は、責務だけを変える。`snapshot_of` に引数を足さず、GitHub の読み取りの結果は `observe` が新設の `with_base` で写しへ載せる。

この文書の語は、次の意味で使う。詳しくは設計文書の「ドメインモデル」と「用語」にある。

| 語 | 意味 |
| --- | --- |
| 計画 | NDF の並列開発計画。複数の課題を同時に進める単位で、状態を計画のステートマシン（DB）に持つ |
| レーン | 計画の中で 1 つの作業の流れを受け持つ単位。レーンごとに AI のセッション（conductor）が動き、自分のブランチと Pull Request を持つ |
| スプリント | レーンが 1 回に進める作業のまとまり。工程の進み具合と、開いた Pull Request の番号（文脈の `pr`）を記録する |
| オーガナイザー | 計画全体を見張り、レーンへ指示する AI。知らせを受けて対応する |
| 計画の耐久ワークフロー | 計画を最後まで進める処理。60 秒ごとに計画とレーンの状態を読み直す（読み直し）。各ステップの返りを記録し、中断した後は記録を再生して再開する |
| 写し | 読み直しのステップが返すスナップショット（`Snapshot`）。耐久ワークフローが記録し、再開のときはこの記録を使う。このため `observe` は記録に残らない副作用を持たない |
| 知らせ・リクエスト | 知らせの実体は、計画のステートマシンに書くオーガナイザー宛てのリクエストである。「開く」はリクエストを書くこと、「閉じる」は理由を付けてリクエストを閉じることである。リクエストのキーは DB が振る識別子、知らせのキー（`base:<レーン>/<番号>/<状態>`）は同じ知らせを 2 度開かないための識別子である |
| 止まり・止まりの知らせ | レーンが進まなくなった状態（stall）と、それを知らせるリクエスト（`lane_stalled`）。この設計は止まりの知らせの開閉の型をそのまま使う |
| 手 | 判断が返す操作の 1 つ（開く操作・閉じる操作 `Withdraw` など） |

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
plugins/ndf/
├── contracts/
│   ├── limits/parallel-run.base-behind.json *
│   └── schemas/
│       ├── project-workflow.schema.json
│       └── io/lanes.result.schema.json
├── docs/contracts/commands.md
├── skills/development-workflow/references/parallel.md
├── src/ndf/
│   ├── adapters/
│   │   ├── github.py
│   │   └── github_pulls.py
│   └── progress/plan/
│       ├── base_watch.py *
│       ├── run.py
│       ├── run_acts.py
│       ├── run_decide.py
│       ├── run_snapshot.py
│       └── status_view.py
└── tests/
    ├── adapters/test_github_base_status.py *
    └── progress/test_plan_run_base.py *
```

依存の向きは次のとおりである。どの向きも一方向で、循環は無い。型の関係は設計文書の「ドメインモデル」の集約の表を見る。

- `progress/plan/run.py` が `base_watch` と `run_decide` を呼ぶ
- `base_watch` は次を読み、`run_decide`・`run_snapshot` を読まない
  - `adapters/github.py`
  - `adapters/git_parse.py`（`repo_of_url`）
  - `contracts/limits`
  - `progress/command`（`read_current`）
  - `progress/stages`（`compose_context`・`recorded_outputs`）
- `run_decide` は `run_acts`（知らせの種類の定数）と `run_snapshot`（写しの型）だけを読み、`base_watch` も GitHub も読まない
- `status_view` は `run_acts` の定数だけを読み、GitHub を読まない
- `adapters` は `progress` を読まない

設計文書の「設計の結果」の `plugins/ndf/src/ndf/progress/plan/cli.py` は変えない。`_cmd_status` は `status_of` の返りをそのまま出すので、`base` は `status_of` が載せれば出る。

「役割」の列は、種類が新設の行ではファイルの役割を、変更の行ではこの設計で足す・変える部分だけを書く（ファイルの今の役割の全体ではない）。

| パス | 種類 | 役割（変更の行は、この設計で足す・変える部分） | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/adapters/github_pulls.py` | 変更 | 番号ごとのベースブランチとの関係の GraphQL の選択と、返りを詰める型を持つ | 無し（標準ライブラリだけ） | モジュール `github_pulls`・クラス `BaseStatus` | `base_status_selection`（新設）・`BaseStatus.from_graphql`（新設） |
| `plugins/ndf/src/ndf/adapters/github.py` | 変更 | 番号の並びのベースブランチとの関係を、エイリアスをまとめた GraphQL で読む | `github_pulls` | クラス `GitHub` | `GitHub.base_statuses`（新設） |
| `plugins/ndf/src/ndf/progress/plan/base_watch.py` | 新設 | 実行中のレーンの Pull Request の番号を集め、リポジトリごとに読み、衝突・遅れ・該当なし・読めないを決める | `adapters.github`・`adapters.git_parse`・`contracts.limits`・`progress.command`・`progress.stages`・`run_acts` | モジュール `base_watch`・クラス `Target`・`Relation`・`Watched` | `targets`・`threshold`・`github_reader`・`read_statuses`・`classify`・`watch`（すべて新設） |
| `plugins/ndf/src/ndf/progress/plan/run_acts.py` | 変更 | 知らせの種類 `base_behind` と、知らせのキーを持つ中身の項目名を足す | 無し | モジュール `run_acts` | 定数 `BASE_BEHIND`・`BASE_FIELD`（新設） |
| `plugins/ndf/src/ndf/progress/plan/run_snapshot.py` | 変更 | 写しに、ベースブランチとの関係・読めないレーン・開いている知らせ・読めたかを足す | 無し | クラス `Snapshot` | `with_base`（新設） |
| `plugins/ndf/src/ndf/progress/plan/run.py` | 変更 | 読み直しで番号を集めて GitHub を読み、写しへ載せる。知らせを閉じる理由を種類で分ける | `base_watch`・`run_decide`・`run_snapshot` | モジュール `run` | `observe`（変更）・`withdraw_report`（変更）・定数 `NOTICE_FIELDS`・`NOTICE_REASONS`・`WITHDRAW_REASONS`（変更・新設） |
| `plugins/ndf/src/ndf/progress/plan/run_decide.py` | 変更 | `base_behind` の知らせを 1 回だけ開き、読めた読み直しでキーが消えたら閉じる | `run_acts`・`run_snapshot` | モジュール `run_decide` | `_notice_bases`（新設）・`_base_withdrawable`（新設）・`_withdrawable`（変更）・`_after_withdraw`（変更）・`decide`（変更） |
| `plugins/ndf/src/ndf/progress/plan/status_view.py` | 変更 | `ndf lanes status` のレーンの項目に、開いている知らせから `base` を載せる | `run_acts` | モジュール `status_view` | `_base_items`（新設）・`status_of`（変更） |
| `plugins/ndf/contracts/limits/parallel-run.base-behind.json` | 新設 | 遅れとみなすコミット数の既定 200 の 1 か所 | 無し | — | — |
| `plugins/ndf/contracts/schemas/project-workflow.schema.json` | 変更 | `workflow.base_behind_commits`（1 以上の整数・省ける）を足す | 無し | — | — |
| `plugins/ndf/contracts/schemas/io/lanes.result.schema.json` | 変更 | `items` の要素に `base`（object・任意）を足す | 無し | — | — |
| `plugins/ndf/docs/contracts/commands.md` | 変更 | `ndf check --write-spec` で作り直す（手で書かない） | 上のスキーマ | — | — |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 変更 | `ndf lanes wait` の知らせの表に `base_behind` の行を足す | 無し | — | — |
| `plugins/ndf/tests/adapters/test_github_base_status.py` | 新設 | アダプタのクエリの組み方と返りの詰め方を縛る | `adapters.github` | — | — |
| `plugins/ndf/tests/progress/test_plan_run_base.py` | 新設 | 判定・開閉・`ndf lanes status` の `base`・問い合わせの回数を縛る | `progress.plan` | — | — |

## GitHub のアダプタ

満たす決定: 決定 1、決定 4、受け入れ条件 1・3・8・非機能

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `base_status_selection` | `adapters/github_pulls.py` | 新設 | `(number: int) -> str` | 番号 1 つの `pullRequest(number: N) { number state mergeable baseRefName baseRef { compare(headRef: "refs/pull/N/head") { behindBy } } }` の選択の文字列を作る |
| `BaseStatus.from_graphql` | `adapters/github_pulls.py` | 新設 | `(cls, raw: dict) -> BaseStatus` | GraphQL の返りの 1 件を、`number`・`open`・`mergeable`・`base_ref`・`behind` の型の決まった値に詰める |
| `GitHub.base_statuses` | `adapters/github.py` | 新設 | `(self, numbers: Iterable[int]) -> dict[int, Optional[BaseStatus]]` | 番号の並びを `aliased` で 1 回のクエリ（`github.graphql-batch` 件ごと）にまとめて読み、番号ごとの `BaseStatus` を返す |

- `BaseStatus`（`NamedTuple`）の項目は `number: int`・`open: bool`（`state` が `OPEN`）・`mergeable: Optional[bool]`（`_GRAPHQL_MERGEABLE` で直す。`CONFLICTING` は偽、`MERGEABLE` は真、`UNKNOWN` は None）・`base_ref: str`・`behind: Optional[int]`（`baseRef` か `compare` が null、`behindBy` が整数でなければ None）
- `GitHub.base_statuses`
  - 事前条件: `self.repo` が `<所有者>/<リポジトリ>` で、番号はそのリポジトリの番号である
  - 事後条件: 返す辞書は渡した番号をすべてキーに持つ。Pull Request でない・無い番号の値は None
  - 副作用: GitHub の GraphQL へ読み取りを `ceil(番号の数 / 1 回のクエリの件数)` 回送る（件数は `github.graphql-batch` の値で、今は 100）。書き込みはしない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `GitHub.base_statuses` | 問い合わせの失敗 | 認証・上限・ネットワーク・GraphQL の誤り | `aliased` の中の `repository` | 呼び出し元へ返す（`GitHubError` を上げる。REST へは読み替えない） | 無し（呼び手の `read_statuses` が畳む） | 後始末は無い。次の読み直しで読み直せる |
| `BaseStatus.from_graphql` | 項目が欠けた・型が違う返り | GitHub の返りの形の変化 | `from_graphql` | 既定値で続ける（`mergeable` と `behind` を None にする） | 無し | 無し |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `BaseStatus` | 型 | `adapters/github_pulls.py` | — |
| 1 回のクエリの件数 | 設定値 | `contracts/limits/github.graphql-batch.json`（既存） | 既存の値を使い、足さない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `GitHub.base_statuses` | `GitHub.aliased`・`GitHub.nodes`・`GitHub.pulls` | `grep -n "def aliased\|def nodes\|def pulls" adapters/github.py` | `aliased` を使う。`nodes` は全番号に同じ `fields` を当てるが、`compare(headRef:)` の引数が番号ごとに違うため使えない。`pulls` は `PULL_FIELDS` を読み `compare` を持たず、`PULL_FIELDS` と `Pull` は変えない（設計文書の構成要素の表） |
| `base_status_selection` | `PULL_FIELDS`・`commit_pull_selections` | `grep -n "PULL_FIELDS\|def commit_pull_selections" adapters/github_pulls.py` | 使えない。どちらも `compare` を選ばない。選択を組む形（番号ごとの文字列）は `commit_pull_selections` に揃える |
| `BaseStatus.from_graphql` | `Pull.from_graphql`・`_GRAPHQL_MERGEABLE` | `grep -n "_GRAPHQL_MERGEABLE\|def from_graphql" adapters/github_pulls.py` | `_GRAPHQL_MERGEABLE` を使う。`Pull.from_graphql` は `PULL_FIELDS` のすべての項目を前提にするため使えない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `base_status_selection` | 番号 4998 で `refs/pull/4998/head` を含む選択になる | 無し | 無し |
| `BaseStatus.from_graphql` | `CONFLICTING`・`behindBy` 312 → `mergeable` 偽・`behind` 312 | `UNKNOWN` → `mergeable` None | `baseRef` が null → `behind` None |
| `GitHub.base_statuses` | 番号 3 つでテストダブルの transport への GraphQL の送信が 1 回で、エイリアスが 3 つ並ぶ | 番号 0 個で送信しない | 送信が失敗すると `GitHubError` を上げる。無い番号の値は None |

## ベースブランチの遅れの判定

満たす決定: 決定 1、決定 3、決定 4、受け入れ条件 1・3・4・7・9・非機能、不変条件 I2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `targets` | `progress/plan/base_watch.py` | 新設 | `(conn: Any, view: lane.PlanView, rows: dict[str, list[lane.LaneRow]]) -> tuple[list[Target], list[str]]` | 実行中の作業ごとにスプリントの文脈の `pr` を読み、番号を持つレーンを `Target`（レーン・リポジトリ・番号）で返す。スプリントの記録を読めないレーンは 2 つ目の返りに入れる |
| `threshold` | `progress/plan/base_watch.py` | 新設 | `(root: Path) -> int` | 計画のリポジトリの `.ndf/project.json` の `workflow.base_behind_commits` があればその値、無ければ上限値の表の既定を返す |
| `github_reader` | `progress/plan/base_watch.py` | 新設 | `(repo: str) -> Callable[[list[int]], dict[int, Optional[BaseStatus]]]` | 計画のレーンのリポジトリの値（リモートの URL）から `<所有者>/<リポジトリ>` を解き、`GitHub(...).base_statuses` を返す。認証の値は耐久ワークフローのプロセスの中で 1 回だけ得て、すべてのリポジトリと読み直しで使い回す |
| `read_statuses` | `progress/plan/base_watch.py` | 新設 | `(found: Sequence[Target], reader: Callable[[str], Callable[[list[int]], dict[int, Optional[BaseStatus]]]]) -> tuple[dict[tuple[str, int], Optional[BaseStatus]], set[str]]` | 番号をリポジトリごとに分けて、リポジトリごとに 1 回だけ読む。読めたものを（リポジトリ, 番号）ごとに、読めなかったリポジトリを集合で返す |
| `classify` | `progress/plan/base_watch.py` | 新設 | `(found: Sequence[Target], statuses: Mapping[tuple[str, int], Optional[BaseStatus]], failed: set[str], limit: int) -> Watched` | レーンごとに衝突・遅れ・該当なし・読めないを決め、衝突か遅れのレーンの知らせ（キー・本文・中身）を作る（純粋な関数） |
| `watch` | `progress/plan/base_watch.py` | 新設 | `(root: Path, found: Sequence[Target], unread: Sequence[str], reader: Callable[[str], Callable[[list[int]], dict[int, Optional[BaseStatus]]]] = github_reader) -> Watched` | `threshold`・`read_statuses`・`classify` を順に呼び、読み直しへ返す 1 つの入口。引数 `unread`（`targets` の 2 つ目の返り。スプリントの記録を読めず `Target` を作れなかったレーン）を、`classify` が返す読めないレーンに足して `Watched.unread` にする担い手である |

- `targets`
  - 事前条件: 計画のステートマシンを読むトランザクションの中で呼ぶ（`observe` の `with _conn(spec)` の中）
  - 事後条件: 返す `Target` は、実行中の作業を持つレーンのうち、そのスプリントの文脈の `pr` が整数のものだけである。レーンが実行中の作業を 2 つ持つときは、後の作業（`rows` の並びの後ろ）の番号を使う
  - 副作用: 計画の DB のスプリントのステートマシンを読む（`command.read_current`）。書き込みはしない
- `threshold`
  - 事前条件: `root` は計画を始めたリポジトリの作業ディレクトリである（`observe` が渡す `spec["cwd"]`）。計画の状態を置くディレクトリ（`spec["root"]`）ではない
  - 副作用: `root/.ndf/project.json` を読む
- `github_reader`
  - 事前条件: 無し
  - 事後条件: 認証の値（`github.token()`）は、プロセスの中で最初に得られた 1 回の値を覚えておき、2 回目からは読まない。`GH_TOKEN`・`GITHUB_TOKEN` が無い環境では `gh auth token` の起動がそのつど増えるので、読み直し（60 秒ごと）とリポジトリの数だけ起動しないようにする。得られなかったとき（`GitHubError`）は覚えず、次の読み直しで読み直す
  - 副作用: 最初の 1 回だけ、環境変数か `gh auth token` から認証の値を読む。覚えた値で `github.client(auth=...)` を作る
- `read_statuses`
  - 事後条件: `reader` を呼ぶ回数は、`found` の中のリポジトリの数と等しい。番号が 0 個なら呼ばない
  - 副作用: `reader` が返す関数を通して GitHub を読む
- `watch`
  - 事後条件: 例外を上げない。GitHub を読めなかった・番号の無い読み直しでも、`Watched` を返す
  - 事後条件: `Watched.unread` は、引数 `unread` のレーンと、`classify` が読めないと決めたレーン（読めなかったリポジトリのレーン・`UNKNOWN` のレーン）の和で、重複を除く。`classify` は `unread` を受けないので、引数 `unread` を `Watched.unread` へ入れるのは `watch` だけである。これを落とすと、スプリントの記録を読めなかったレーンは関係にも読めないレーンにも現れず、`_base_withdrawable` がそのレーンの開いている知らせを閉じてしまい、不変条件 I2 に反する
  - `reader` を呼ぶ前に例外が起きる箇所（`threshold`）は既定値で続ける（下の異常系の表）ので、`unread` は例外の有無によらず `Watched.unread` に入る
  - 副作用: `threshold` と `read_statuses` の副作用

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `targets` | スプリントの記録を読めない | スプリントのステートマシンが無い・壊れている（`model.Refused` など `command.STOPPABLE`） | `command.read_current` の呼び出し | 既定値で続ける（そのレーンを読めないレーンに入れ、開きも閉じもしない） | 無し | 次の読み直しで読み直す |
| `threshold` | 設定を読めない・形が違う | `.ndf/project.json` が JSON でない、`base_behind_commits` が 1 以上の整数でない | `threshold` の読み取りとスキーマの確かめ | 既定値で続ける（上限値の表の 200 を使う） | 標準エラーに 1 行（`ndf lanes: .ndf/project.json の workflow.base_behind_commits を読めないので既定の 200 を使う: <理由>`） | 設定を直せば次の読み直しから効く |
| `github_reader` | リポジトリを解けない・認証が無い | リポジトリの値が GitHub の URL でない（`repo_of_url` が None）、`github.client()` が token を得られない | `github_reader` | 呼び出し元へ返す（`GitHubError` を上げる） | 無し（`read_statuses` が畳む） | 次の読み直しで読み直す |
| `read_statuses` | あるリポジトリの読み取りが失敗した | `github_reader` か `base_statuses` の `GitHubError` | `read_statuses` の `except github.GitHubError` | 既定値で続ける（そのリポジトリを読めなかった集合に入れ、ほかのリポジトリは読み続ける） | 無し | 次の読み直しで読み直す |
| `classify` | 該当なしの値 | 番号の値が None（Pull Request でない・無い）・閉じた Pull Request | `classify` | 既定値で続ける（該当なしにする。キーを作らないので、開いている知らせは閉じる） | 無し | 無し |
| `classify` | 判定が出ていない | `mergeable` が None（`UNKNOWN`） | `classify` | 既定値で続ける（そのレーンを読めないレーンに入れ、開きも閉じもしない） | 無し | 次の読み直しで読み直す |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `classify` | リポジトリが `failed` にある | 読めない |
| `classify` | 値が None か、`open` が偽 | 該当なし |
| `classify` | `open` が真で `mergeable` が偽 | 衝突（`conflicting`）。`behind` は値をそのまま載せる（None も可） |
| `classify` | `open` が真で `mergeable` が None | 読めない |
| `classify` | `open` が真で `mergeable` が真で、`behind` が整数かつ `limit` 以上 | 遅れ（`behind`） |
| `classify` | `open` が真で `mergeable` が真で、`behind` が None か `limit` 未満 | 該当なし |

- 繰り返しの終わる条件: `found` の要素を 1 回ずつ見る
- 計算量の注意: レーンの数に比例する。GitHub の読み取りはリポジトリの数だけで、レーンの数に比例しない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Target` | 型（`NamedTuple`。`lane: str`・`repo: str`・`pr: int`） | `progress/plan/base_watch.py` | — |
| `Relation` | 型（`NamedTuple`。`lane: str`・`key: str`・`detail: str`・`pr: int`・`state: str`・`behind: Optional[int]`） | `progress/plan/base_watch.py` | — |
| `Watched` | 型（`NamedTuple`。`relations: list[Relation]`・`unread: list[str]`） | `progress/plan/base_watch.py` | — |
| `CONFLICTING`・`BEHIND` | 定数（`state` の値） | `progress/plan/base_watch.py` | `"conflicting"`・`"behind"` |
| 知らせのキーの形 | 定数（`KEY_FORMAT`） | `progress/plan/base_watch.py` | `"base:{lane}/{pr}/{state}"` |
| 遅れとみなすコミット数の既定 | 設定値 | `contracts/limits/parallel-run.base-behind.json` の `commits` | 200 |
| プロジェクトの上書き | 設定値 | `.ndf/project.json` の `workflow.base_behind_commits`（形は `contracts/schemas/project-workflow.schema.json`） | 無し（省ける） |

- 本文（`detail`）は「レーン <レーン> の Pull Request #<番号> がベースブランチ <ベースブランチ> と衝突している（遅れ <数> コミット）。レーンの conductor にベースブランチのマージを促す」の形にする。遅れのときは「衝突している（遅れ <数> コミット）」を「から <数> コミット遅れている」に置き換え、括弧を付けない。衝突で遅れが None なら括弧の部分を省く。できあがる本文は次のとおりである
  - 衝突: 「レーン lplace の Pull Request #4998 がベースブランチ main と衝突している（遅れ 312 コミット）。レーンの conductor にベースブランチのマージを促す」
  - 遅れ: 「レーン lplace の Pull Request #4998 がベースブランチ main から 312 コミット遅れている。レーンの conductor にベースブランチのマージを促す」
  - 本文はオーガナイザーが読む知らせの文で、「促す」のはオーガナイザーである
- 上限値の表の `read_by` には `ndf.progress.plan.base_watch` を書く

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 読み直しの耐久ステップ（`observe`）と、オーガナイザーの `ndf lanes status`・`ndf lanes answer` | 計画の DB | `targets` はこれまでの読み取りと同じトランザクションの中で読み、GitHub は接続を閉じてから読む（DB の接続を持ったまま GitHub を待たない） | `observe` は読み取りだけで、中断しても書いた物が無い。耐久ワークフローの再開では、記録した写しを使う |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `targets` | `run_view.View.last_pr`・`View.context`・`command.read_current`・`stages.compose_context` | `grep -n "def last_pr\|def context" progress/run_view.py`、`grep -rn "from ndf.progress import.*run\b" progress/plan/` | `command.read_current` と `stages.compose_context`・`stages.recorded_outputs` を使う（`View.context` と同じ組み合わせ）。`progress.run.view` は `progress/plan/` から読んだ前例が無く、`last_pr` は開き直しで今の文脈から外れた番号も返すため使わない |
| `threshold` | `units_files.limits_of`・`flow.read_flow`・`limits.value` | `grep -rn "review_units\|def read_flow" src/ndf` | `limits.value("parallel-run.base-behind", "commits")` を使う。`limits_of` は `review_units` 専用の形で、`read_flow` は `workflow` の全体をスキーマで確かめて止まる（例外）ので、読めなくても既定で続けたいここでは使わない。`.ndf/project.json` のパスは `production_merge.PROJECT_FILE` を使う |
| `github_reader` | `git.Git.remote_repo`・`git_parse.repo_of_url`・`github.client` | `grep -rn "def repo_of_url\|def remote_repo" adapters/` | `repo_of_url` と `github.client` を使う。`remote_repo` はリポジトリの作業ディレクトリを要し、サブリポジトリの作業ディレクトリを持たない耐久ワークフローでは使えない。`github.client()` を引数なしで呼ぶと、そのつど `github.token()` が `gh auth token` を起動しうるので、覚えておいた認証の値を `auth` に渡す |
| `read_statuses` | `GitHub.pulls` の読み替え | `grep -n "def pulls" adapters/github.py` | 使えない。REST への読み替えは 1 本につき 2 回の問い合わせになり、非機能の条件を超える。リポジトリごとに分けるだけの処理なので新設する |
| `classify` | `run_decide._notice_stalls`・`liveness` の判定 | `grep -n "def _notice_stalls" progress/plan/run_decide.py` | 使えない。止まりの判定は生死の材料を読むもので、衝突と遅れの値を持たない |
| `watch` | `run.probes` | `grep -n "def probes" progress/plan/run.py` | 使えない。生死の材料を読む口で、GitHub を読まない。同じ「呼び手から読み手を差し替える」形（引数 `reader`）に揃える |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `targets` | 実行中の作業の文脈に `pr` 4998 があると、`Target("a", 計画のリポジトリ, 4998)` を返す。`repo` を定義したレーンはそのリポジトリになる | 文脈に `pr` が無い・整数でないレーンは返らない（受け入れ条件 9） | スプリントの記録が無いレーンは読めないレーンに入る |
| `threshold` | 設定の 50 を返す | 設定が無ければ 200 | 設定が 0・文字列・壊れた JSON なら 200 で、標準エラーに 1 行 |
| `github_reader` | 2 つのリポジトリで続けて 2 回呼んでも、認証の値を読む関数（テストダブル）が 1 回だけ呼ばれる | 無し | 認証の値を読む関数が `GitHubError` を上げた次の呼び出しでは、もう一度読む |
| `read_statuses` | 同じリポジトリの 3 本で `reader` を 1 回呼び、番号が 3 つ渡る | 番号 0 個で呼ばない。2 つのリポジトリで 2 回呼ぶ（非機能） | 片方のリポジトリが `GitHubError` なら、そのリポジトリだけが読めなかった集合に入り、もう片方は読める |
| `classify` | 衝突は `conflicting`、遅れ 200 は `behind`（受け入れ条件 1・3） | 遅れ 199 は該当なし（受け入れ条件 4）。`limit` 50 で遅れ 50 は `behind` | `UNKNOWN` と読めなかったリポジトリのレーンは読めない（受け入れ条件 7）。閉じた Pull Request は該当なし |
| `watch` | 上の 3 つをつないで `Watched` を返す。引数 `unread` のレーンが `Watched.unread` に入る（不変条件 I2） | 番号 0 個で `reader` を呼ばない。そのときも引数 `unread` のレーンは `Watched.unread` に入る | `reader` が例外を上げても例外を上げない |

## 読み直し

満たす決定: 決定 1、決定 4、受け入れ条件 7・8・10・非機能、ドメインイベント E2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `observe` | `progress/plan/run.py` | 変更 | 変えない（`(spec: dict[str, Any], spent: Sequence[str] = (), settled: Sequence[str] = ()) -> dict[str, Any]`） | これまでの写しに加えて、DB を読む間に `base_watch.targets` で番号を集め、接続を閉じて生死の材料を読んだ後に `base_watch.watch` で GitHub を読み、`with_base` で写しへ載せる。`watch` の `root` には `Path(spec["cwd"])`（計画を始めたリポジトリの作業ディレクトリ）を渡す |
| `with_base` | `progress/plan/run_snapshot.py` | 新設 | `(snap: dict[str, Any], watched: Sequence[Sequence[Any]], unread: Sequence[str], requests: Sequence[tuple[str, str, str]]) -> dict[str, Any]` | 写しへ、ベースブランチとの関係（`Relation` の並び）・読めないレーン・開いている `base_behind` の知らせの（リクエストのキー, レーン, 知らせのキー）を載せ、`base_judged` を真にする |
| `withdraw_report` | `progress/plan/run.py` | 変更 | 変えない（`(conn: Any, plan_id: str, request: str, lane_name: str) -> bool \| None`） | 閉じるリクエストの中身の `kind` で、閉じる理由の文を選ぶ |

- `observe`
  - 変える前: 計画とレーンのステートマシンと生死の材料から写しを作る。GitHub は読まない
  - 変えた後: 上の 3 つの手順を足す。`base_watch.watch` の `root` には、計画を始めたリポジトリの作業ディレクトリ `Path(spec["cwd"])` を渡す。`spec["root"]` は計画の状態を置くディレクトリ（`command.store_root_of(cwd)`）で、`.ndf/project.json` が無い。これを渡すと `threshold` は設定を読めず、標準エラーにも出さずに既定の 200 を返してしまう。`observe` の返り方は、再開の指示を待つ作業（`observe` の中の変数 `targets`。`base_watch.targets` とは別のもの）があるかで 2 つに分かれる。`with_base` は、どちらの返りにも当てる。開いている知らせの並びは `view.open_requests()` のうち中身の `kind` が `BASE_BEHIND` のものから作る
  - 副作用: これまでの副作用に、GitHub の GraphQL の読み取り（リポジトリの数だけ）と `.ndf/project.json` の読み取りを足す
- `withdraw_report`
  - 変える前: 理由はいつも「レーン <レーン> が動き出した」
  - 変えた後: 中身の `kind` を `WITHDRAW_REASONS` で引く。`base_behind` は「レーン <レーン> のベースブランチとの衝突か遅れが解けた」、表に無い種類はこれまでの文。リクエストが無い・閉じているときに None を返すのはこれまでどおり
- `NOTICE_FIELDS` に `BASE_BEHIND: BASE_FIELD`（`"base_key"`）、`NOTICE_REASONS` に `BASE_BEHIND: "レーン {} の Pull Request がベースブランチと衝突しているか遅れている"` を足す。リクエストの中身の `pr`・`state`・`behind` は、`Report.facts` から既存の `write_report` が書く（`write_report` は変えない）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `observe` | GitHub を読めない | `base_watch.watch` の中で畳んだ失敗 | `base_watch` | 既定値で続ける（読めないレーンとして写しに載せ、生死の判定の結果は残す） | 無し。耐久ワークフローは止まらない | 次の読み直しで読み直す |
| `with_base` | 前のバージョンが書いた写し | `bases` などの項目が無い | `Snapshot.of` | 既定値で続ける（空の並びと `base_judged` 偽で補う。偽の写しでは開きも閉じもしない） | 無し | 無し |
| `withdraw_report` | 中身の `kind` が読めない | リクエストの中身に `kind` が無い | `WITHDRAW_REASONS` を引く所 | 既定値で続ける（これまでの文） | 無し | 無し |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Snapshot.bases` | 写しの項目（`Relation` を並べたリスト） | `progress/plan/run_snapshot.py` | 空 |
| `Snapshot.base_unread` | 写しの項目（読めないレーンの名前） | `progress/plan/run_snapshot.py` | 空 |
| `Snapshot.base_requests` | 写しの項目（リクエストのキー, レーン, 知らせのキー） | `progress/plan/run_snapshot.py` | 空 |
| `Snapshot.base_judged` | 写しの項目（この読み直しでベースブランチとの関係を読んだか） | `progress/plan/run_snapshot.py` | 偽 |
| `BASE_BEHIND`・`BASE_FIELD` | 定数 | `progress/plan/run_acts.py`（ほかの知らせの種類と同じ場所） | `"base_behind"`・`"base_key"` |
| `WITHDRAW_REASONS` | 定数（種類 → 閉じる理由） | `progress/plan/run.py` | `{BASE_BEHIND: …}` |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `observe` | GitHub の読み取りの結果（関係・読めないレーン） | 耐久の記録（写し） | GitHub の token・リモートの URL の認証情報（`repo_of_url` が解いた `<所有者>/<リポジトリ>` だけを使い、URL を写しにも例外の文にも入れない） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `with_base` | `with_stalls`・`with_stall_requests`・`with_progress` | `grep -n "^def with_" progress/plan/run_snapshot.py` | 使えない。どれも別の項目を載せる。同じ形（`replace(Snapshot.of(snap), ...).as_dict()`）で新設する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `observe` | 同じリポジトリの 3 本のレーンで、GitHub のテストダブルの呼び出しが 1 回（非機能）。`spec["cwd"]` の作業ディレクトリの `.ndf/project.json` に `base_behind_commits` 50 を置き、`spec["root"]`（状態のディレクトリ）には置かないと、遅れ 50 の Pull Request が `behind` になる（状態のディレクトリでなく作業ディレクトリの設定を読む）。読み直しを 2 回しても、認証の値を読む関数（テストダブル）は 1 回だけ呼ばれる（非機能） | 番号が 0 個の計画で GitHub を読まない | GitHub のテストダブルが失敗しても、同じ回の写しに止まりが載る（受け入れ条件 7）。テストダブルに渡るのは読み取りだけ（受け入れ条件 8） |
| `with_base` | 項目を載せ `base_judged` が真になる | 空の並びでも `base_judged` が真 | 前のバージョンの写しを読むと空と偽で補う |
| `withdraw_report` | `base_behind` のリクエストを「解けた」の理由で閉じる | 無し | 閉じたリクエストでは None |

## 判断

満たす決定: 決定 2、決定 4、受け入れ条件 1・5・6・7・10、不変条件 I1・I2・I3、ドメインイベント E3・E6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_notice_bases` | `progress/plan/run_decide.py` | 新設 | `(state: RunState) -> RunState` | 写しの関係のうち、知らせると決めたキー（`noticed`）にも開いている知らせのキーにも無いものを、`Report(lane, key, detail, BASE_BEHIND, facts)` にして知らせる前の知らせ（`unreported`）へ置く |
| `_base_withdrawable` | `progress/plan/run_decide.py` | 新設 | `(snap: Snapshot) -> list[Withdraw]` | 読めた読み直しで、開いている `base_behind` の知らせのうちキーが関係から消え、レーンが読めないレーンに無いものを閉じる手にする |
| `_withdrawable` | `progress/plan/run_decide.py` | 変更 | 変えない（`(snap: Snapshot) -> list[Withdraw]`） | 止まりの知らせの閉じる手に、`_base_withdrawable` の手を続けて返す |
| `_after_withdraw` | `progress/plan/run_decide.py` | 変更 | 変えない | 閉じたリクエストを、これまでどおり止まりの知らせの並び（`stall_requests`）から外し、`base_requests` からも外す |
| `decide` | `progress/plan/run_decide.py` | 変更 | 変えない | 読み直しの結果を受けたとき、`_notice_stalls` の後に `_notice_bases` を通す |

- `_notice_bases`
  - 事前条件: `state.snapshot` がこの読み直しの写しである
  - 事後条件: `base_judged` が偽の写しでは `state` を変えない。新しく知らせると決めたキーは `noticed` に入る。`facts` は `(("pr", 番号), ("state", 状態), ("behind", 遅れ))` で、`write_report` が中身へ書く
- `_withdrawable`
  - 変える前: 止まりの知らせだけを閉じる
  - 変えた後: 止まりの知らせを先に、`base_behind` の知らせを後に並べる。止まりの知らせの条件（`judged`・`unknown`）は変えない
- `_after_withdraw`
  - 変える前: `stall_requests` からリクエストを外し、`noticed`・`reported` からキーを外す
  - 変えた後: 同じことに加えて `base_requests` からも外す。同じキーがまた関係に現れれば知らせ直す
- 既存の `_reportable` は変えない。区切りで止めた計画（`PAUSED`）では `base_behind` の知らせを書かず、再開してから書く。閉じる手（`_withdrawable`）は `WATCHED_STATES` で出るので、止めた計画でも解けた知らせは閉じる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_notice_bases`・`_base_withdrawable` | 写しを読めなかった | `base_judged` が偽（前のバージョンの写し・GitHub を読まなかった写し） | 各関数の先頭 | 既定値で続ける（開きも閉じもしない） | 無し | 次の読み直しで判断し直す |
| `_base_withdrawable` | レーンを読めない | レーンが `base_unread` にある | `_base_withdrawable` | 既定値で続ける（そのレーンの知らせを閉じない。I2） | 無し | 次の読み直しで判断し直す |
| `_after_withdraw` | リクエストが既に閉じていた | オーガナイザーが閉じた・写しが古い | `withdraw_report` の None | 呼び出し元へ返す（これまでどおり読み直す） | 無し | 読み直しで従う |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_notice_bases` | `base_judged` 偽 | 何もしない |
| `_notice_bases` | キーが `noticed` か開いている知らせのキーにある | 開かない（I1） |
| `_notice_bases` | どちらにも無い | 知らせる前の知らせへ置き、`noticed` に足す |
| `_base_withdrawable` | `base_judged` 偽 | 閉じない |
| `_base_withdrawable` | キーが関係にある | 閉じない |
| `_base_withdrawable` | キーが関係に無く、レーンが `base_unread` にある | 閉じない（I2） |
| `_base_withdrawable` | キーが関係に無く、レーンが `base_unread` に無い | 閉じる（I3。解けた・実行中でなくなった・Pull Request を閉じた・遅れから衝突へ変わった） |

- 遅れから衝突へ変わったときは、同じ読み直しの判断で遅れの知らせを閉じる手が先に出て（`_after_observe` は閉じる手を知らせる手より先に出す）、その後に衝突の知らせを開く手が出る
- 遅れの数が変わってもキーは変わらないので、開いた知らせの本文と中身の `behind` は書き換わらない（決定 5）

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_notice_bases` | `_notice_stalls`・`_stall_report` | `grep -n "def _notice_stalls\|def _stall_report" progress/plan/run_decide.py` | 使えない。`_notice_stalls` は再起動できるレーンと続きの起動を除く条件を持ち、`Stall` の型を読む。開閉の型（`noticed` に置いて 1 回だけ開く）は同じ形にする |
| `_base_withdrawable` | `_withdrawable` | 同上 | 使えない。止まりの知らせは `judged`・`unknown`・`stalls` を読み、`base_behind` は別の項目を読む。`_withdrawable` から呼んで 1 つの手の並びにまとめる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_notice_bases` | 衝突の関係から `Report`（`base_behind`・番号・`conflicting`）が 1 つ出る（受け入れ条件 1） | 同じ写しで 2 回回しても開く手は 1 回（受け入れ条件 5・I1）。遅れが 400 に増えても開き直さない（受け入れ条件 3） | `base_judged` 偽で何もしない |
| `_base_withdrawable` | 衝突でなくなると閉じる手（受け入れ条件 6・I3）。実行中でなくなったレーンと、マージされたか閉じられた Pull Request も閉じる。スプリントの記録を読めなかったレーン（`watch` が `Watched.unread` に入れたもの）の知らせは閉じない（I2） | 遅れから衝突へ変わると、遅れを閉じてから衝突を開く | 問い合わせが失敗した回と `UNKNOWN` のレーンは閉じない（受け入れ条件 7・I2） |
| `decide` | 既存の `-k "stall or launch"` の 318 件がそのまま通る（受け入れ条件 10） | 無し | GitHub を読めない回にも、起動と止まりの知らせが同じ回に出る（受け入れ条件 7） |

## 計画の状態

満たす決定: 決定 5、受け入れ条件 2・3・6、ドメインイベント E3・E6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_base_items` | `progress/plan/status_view.py` | 新設 | `(view: lane.PlanView) -> dict[str, dict[str, Any]]` | 開いている `base_behind` の知らせの中身から、レーン → `{"pr", "state", "behind"}` を作る |
| `status_of` | `progress/plan/status_view.py` | 変更 | 変えない | レーンの項目に、`_base_items` にあるレーンだけ `base` を足す。GitHub は読まない |

- `_base_items`
  - 事後条件: 同じレーンに開いた知らせが 2 つあるとき（閉じる手と開く手の間に `ndf lanes status` を打ったとき）は、`view.open_requests()` の並びの後ろのもの（後に開いたもの）を使う
- `status_of`
  - 変える前: レーンの項目に `liveness` と `machine_wait` を足す
  - 変えた後: 加えて `base` を足す。`probes` の有無によらず足す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_base_items` | 中身の形が違う | `pr` が整数でない・`state` が `conflicting` か `behind` でない・`behind` が整数か null でない | `_base_items` | 既定値で続ける（そのリクエストを載せない。結果のスキーマに合わない値を出さない） | 無し | 無し |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_base_items` | `_open_request_item`・`closed_requests` | `grep -n "def _open_request_item\|def closed_requests" progress/plan/status_view.py` | 使えない。どちらも計画の集計（`metrics`）の形を作り、レーンごとに引けない。`view.open_requests()` を読む形は同じにする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_base_items` | 衝突の知らせがあるレーンに `{"pr": 4998, "state": "conflicting", "behind": 312}`（受け入れ条件 2） | 同じレーンに 2 つあれば後のもの | 形の違う中身は載せない |
| `status_of` | 遅れの知らせで `base` が `behind` と 200（受け入れ条件 3）。GitHub のテストダブルは呼ばれない | 知らせの無いレーンに `base` が無い | 知らせが閉じると `base` が消える（受け入れ条件 6） |

## 規約と手順書

満たす決定: 決定 3、決定 5、受け入れ条件 2・3

### 変える中身

| ファイル | 変える中身 |
| --- | --- |
| `contracts/limits/parallel-run.base-behind.json` | `{"summary": "並列開発計画のレーンの Pull Request をベースブランチの遅れとして知らせるコミット数", "commits": 200, "read_by": ["ndf.progress.plan.base_watch"]}` |
| `contracts/schemas/project-workflow.schema.json` | `properties` に `base_behind_commits`（`integer`・`minimum: 1`）を足し、`description` の読む側の一覧に `ndf.progress.plan.base_watch` を足す |
| `contracts/schemas/io/lanes.result.schema.json` | `items` の要素に `base`（`object`。`pr`: integer、`state`: `conflicting` か `behind`、`behind`: integer か null。3 つとも必須で、ほかの項目を持たない）を足す |
| `docs/contracts/commands.md` | `ndf check --write-spec` で作り直す |
| `skills/development-workflow/references/parallel.md` | `ndf lanes wait` の知らせの表に `base_behind` の行を足す。レーンの conductor へベースブランチのマージを促すことと、マージの後に耐久ワークフローが閉じることを書く |

### 単体テストの観点

| 対象 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 結果のスキーマ | `base` を持つ `ndf lanes status` の結果がスキーマの検査を通る | `base` の無い項目も通る | `state` が別の値なら検査で落ちる |
| 規約の文書 | CI の規約の検査（生成の食い違い）が通る | 無し | 無し |
