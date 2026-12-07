# 並列開発計画: 書き足すだけのファイルの重なりでは、レーンを 1 列に並べずに同時に動かすための詳細設計（#5298）

元の設計書: [issue-5298-design.md](./issue-5298-design.md)。この文書は、設計書の構成要素をファイルと関数の粒度へ下ろす。設計書の決定で足りることは番号で指し、ここで新しく決めたことだけ理由を書く。変える前の振る舞いは「変える前は」、変えた後は「変えた後は」と書き分ける。レーン・行・手・重なりの知らせ・既定の順序などの語の意味は、設計書の最後の章「この文書で使う語」にある。

## モジュールマップ

`plugins/ndf/src/ndf/progress/` の下だけを触る（`*` は新設）。

```text
progress/
├── lane/
│   ├── merge_files.py *   一覧の型 MergeFiles
│   ├── lift.py *          外す判断（候補を集める・外せるか検査する）
│   ├── types.py           PlanView・LaneSpec・Request・ScopeChange の欄と、判定の入力の種類の定数
│   ├── fold.py            畳み込み
│   ├── rules.py           マージで解ける重なりの判定・I13・既定の順序
│   └── __init__.py        read_view（判定の入力の印）・公開する名前
└── plan/
    ├── merge_sync.py *    設定ファイルを読む・計画の記録へ同期する
    ├── __init__.py        change_lanes ほかの書き込みに同期を入れる
    ├── cli.py             前処理・結果の warnings
    ├── cli_parser.py      引数の定義の help=（#5299 が cli.py から移した先）
    ├── touches.py         観測の同期・比べ直しの条件
    ├── touches_decide.py  重なりの知らせ
    ├── run_order.py       既定の順序の書き込み・外す書き込み
    ├── run.py             耐久ステップ lift_order
    ├── run_acts.py        手 Lift
    ├── run_decide.py      Lift を出す判断
    ├── run_snapshot.py    写しの lifts
    └── status_view.py     status に外さなかった理由と一覧の診断を載せる
```

依存の向き: `lane/merge_files` ← `lane/types` ← `lane/fold`・`lane/rules` ← `lane/lift` ← `plan/run_order` ← `plan/run`。`plan/merge_sync` は `lane` と `store` を読み、`plan/__init__` と `plan/touches` が `plan/merge_sync` を読む。向きは一方向で、`lane` から `plan` へ戻る矢印は無い（`lane/fold` が `lane/rules` を読まないように、判定の入力の種類の定数を `lane/types` に置く）。

分け方の理由:

- 一覧の型（`lane/merge_files.py`）は、`progress` の下（この設計で変えるモジュール）で `pathspec` を読む唯一のファイルにする。`progress` の外では `release/changes_decide.py` が既に `GitIgnoreSpec` を使っているが、別の機能なのでこの設計では変えない。`PlanView` が一覧を持つので型は `lane/types` から読まれ、`rules.py`・`fold.py`・`plan/merge_sync.py` は `pathspec` を知らずに済む。`merge_sync.py` がパターンを検証するときも、`build_merge_files` を呼ぶ（決定 2）
- 外す判断（`lane/lift.py`）は、`rules.py` から分ける。`rules.py` は 905 行あり、候補を集める処理と検査の繰り返しを足すと主題が混ざる。`lift.py` は、計画の検査（`rules.plan_errors`）と判定（`rules.merge_solvable`）を読む純粋な関数だけを持つ。書き込みは `plan/run_order.py` が行う（決定 5）
- 設定ファイルの読み込みと同期（`plan/merge_sync.py`）は、`plan/__init__.py`（906 行）とは別にする。読むのは `plan/__init__.py` と `plan/touches.py` の両方なので、どちらにも置かず 1 か所にする（決定 3）

| パス | 種類 | 役割 | 依存する先 | クラスまたはモジュール | 新設・変更するメソッドと関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/progress/lane/merge_files.py` | 新設 | 重なってもマージで解くファイルの一覧を持ち、パスが当たるかを答える | `pathspec` | `MergeFiles` | `build_merge_files`、`MergeFiles.matches` |
| `plugins/ndf/src/ndf/progress/lane/lift.py` | 新設 | 既定の順序で足した待ちのうち、外せるものを決める | `lane/rules`、`lane/types` | `lift` | `lift_candidates`、`lift_decide` |
| `plugins/ndf/src/ndf/progress/lane/types.py` | 変更 | 一覧・足した待ちの記録・判定の入力の印・閉じた結果の語の欄を足す | `lane/merge_files` | `PlanView`・`LaneSpec`・`Request`・`ScopeChange`・`DefaultAfter`・`Checked` | 欄の追加と、定数 `PLAN_INPUT_KINDS`・`LANE_INPUT_KINDS`・`MERGE_FILES_SET`（関数は無い） |
| `plugins/ndf/src/ndf/progress/lane/fold.py` | 変更 | 新しい種類の事象と、足した待ちの記録を畳み込む | `lane/types`、`lane/merge_files` | `fold` | `_changed_spec`、`_fold_closed`、`apply_merge_files`、`_fold_order_record`、`_note_input`、`input_seq` |
| `plugins/ndf/src/ndf/progress/lane/rules.py` | 変更 | マージで解ける重なりを判定し、I13・知らせの材料・既定の順序に使う | `lane/types`、`lane/merge_files` | `rules` | `overlap_path`、`merge_solvable`、`pair_solvable`、`design_listed`、`_touch_pairs`、`_touch_hits`、`_id_pair_errors`、`_hits`、`overlap_pairs`、`default_order` |
| `plugins/ndf/src/ndf/progress/lane/__init__.py` | 変更 | 計画の読み込みで判定の入力の印を作る | `lane/fold` | `lane` | `read_view`（中身だけ。名前の再公開を足す） |
| `plugins/ndf/src/ndf/progress/plan/merge_sync.py` | 新設 | 設定ファイルの一覧を読み、計画の記録の最後の値と違えば追記する | `adapters/git`、`contracts`、`lane` | `merge_sync` | `read_merge_files`、`sync_merge_files`、`sync_against`、`synced_view` |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | レーンの変更・追加・計画の作成と始め直しで、ロックの直後に同期する | `plan/merge_sync` | `plan` | `change_lanes`、`change_lane`、`create_plan`、`start_plan`、`add_lane`。ほかに、引数 `merge` を受け渡すために引数と呼び出しだけを変える関数: `_add_lane`・`_init`・`start_from`・`resume_plan` |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | 変更 | 設定ファイルを前処理で読み、診断を結果の `warnings` へ載せる | `plan/merge_sync` | `cli` | `_read_merge_files`、`_warn_merge_files`。ほかに、引数 `merge` を受け渡すために呼び出しだけを変える関数: `_cmd_set`・`_cmd_lane_add`・`_cmd_create` |
| `plugins/ndf/src/ndf/progress/plan/cli_parser.py` | 変更 | `ndf lanes set` の `--touches` の説明に、一覧のファイルの重なりを数えないことを足す | なし | `cli_parser` | `parser`（`help=` だけ） |
| `plugins/ndf/src/ndf/progress/plan/touches.py` | 変更 | 観測で一覧を同期し、一覧が変わったら全行を比べ直す | `plan/merge_sync` | `touches` | `_one_round`、`_compare_body`、`compare_overlaps`、`_compared_pairs`、`Cycle.merge_source`（欄） |
| `plugins/ndf/src/ndf/progress/plan/touches_decide.py` | 変更 | 重なりの知らせに判定の材料を載せ、一覧が変わったとき作り直す | `lane/rules` | `touches_decide` | `_overlap_notice`、`overlap_notices`、`_kept_pairs` |
| `plugins/ndf/src/ndf/progress/plan/run_order.py` | 変更 | 既定の順序の書き込みと、外す書き込みを行う | `lane/lift`、`lane/rules` | `run_order` | `write_order`、`write_lift` |
| `plugins/ndf/src/ndf/progress/plan/run.py` | 変更 | 外す書き込みを耐久ステップにし、手の表へ載せる | `plan/run_order`、`lane/lift` | `run` | `lift_order`、`snapshot_of`（写しの `lifts` を `lift.lift_candidates` で求める） |
| `plugins/ndf/src/ndf/progress/plan/run_acts.py` | 変更 | 手 `Lift` を足す | なし | `run_acts` | `Lift`（型。関数は無い） |
| `plugins/ndf/src/ndf/progress/plan/run_decide.py` | 変更 | 観測の後に `Lift` を出し、結果を受ける | `plan/run_acts` | `run_decide` | `_lifts`、`_after_lift` |
| `plugins/ndf/src/ndf/progress/plan/run_snapshot.py` | 変更 | 写しに「外す候補があり得るか」を足す | なし | `run_snapshot` | `Snapshot.lifts`（欄だけ） |
| `plugins/ndf/src/ndf/progress/plan/status_view.py` | 変更 | レーンの出力に外さなかった理由を、計画の出力に一覧の診断を載せる | `lane/types` | `status_view` | `_lane_items`、`_plan_metrics` |

変更先のファイルは、この課題の実装を始める時点の構成を基準にする。引数の定義（`parser()`）は、先に入る #5299 のプレリファクタリング（[issue-5299-plan.md](./issue-5299-plan.md) の Task 1）が `plan/cli.py` から `plan/cli_parser.py` へ移すので、`cli_parser.py` の変更とする。

設定のスキーマ・設定の説明・コマンドの説明の変更は設計書の「入出力のコントラクト」が持つので、ここには書かない。

## 一覧の型と同期

満たす決定: 決定 1・決定 2・決定 3、受け入れ条件 1・8・9・10

分け方の理由: 設定ファイルを読む処理（`read_merge_files`）と、計画の記録へ書く処理（`sync_merge_files`）を分ける。読む処理は DB のトランザクションの外で済ませ（ファイルの読み込みの間にロックを持たない）、書く処理だけをロックの下に置くためである。読んだ結果は `MergeFilesRead` の値にし、入れ物 `MergeSource` に入れて渡す。これは、リリースの回答の前処理 `_read_delivered` が設定を先に読んで引数の名前空間へ置く前例（`plan/cli.py`）と同じ形である。

観測の比べ直しで同期する方法は、利用者が払うマシンの資源が最も小さいものを選ぶ。3 つの案を、1 回の比べ直しで増える DB の読み込みの回数で比べる。時間は測っていないので、費用の比率は書かない。

一覧が変わったときは、どの案でも `merge_files_set` を 1 件追記する。この追記（`store.append_latest`）は、追記の前に 3 つを読む。最新の事象の番号、計画のメタデータ、計画の全事象である。表の「追記に伴う読み込み」は、この 3 つを指す。

| 案 | 一覧が変わらない比べ直し | 一覧が変わった比べ直し | 採否 |
| --- | --- | --- | --- |
| 計画を読む前に `sync_merge_files` を呼ぶ | 最後の `merge_files_set` を読む問い合わせが 1 回増える | 最後の `merge_files_set` を読む問い合わせ 1 回と、追記に伴う読み込みが増える | 採らない。一覧が変わらない比べ直し（ほとんどの比べ直し）でも読み込みが増える |
| 計画を読んだ後に `sync_against` で比べ、追記したら `read_view` で読み直す | 増えない | 追記に伴う読み込みに加えて、`read_view` の読み込みが 1 回分増える。`read_view` は、計画の全事象、レーンごとの全事象、実装前の行のスプリントの文脈を読み、畳み込む | 採らない。一覧が変わるたびに、計画とすべてのレーンの履歴を読み直す |
| 計画を読んだ後に `sync_against` で比べ、追記したら `synced_view` で読み込んだ計画へ写す | 増えない | 追記に伴う読み込みだけが増える | 採る。判定に要る欄は一覧・診断・事象の番号の 3 つだけで、畳み込みと同じ写し方（`lane.apply_merge_files`）で足りる |

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `build_merge_files` | `lane/merge_files.py` | 新設 | `(lines: Sequence[str]) -> MergeFiles` | gitignore の書式の行から一覧を作る。否定のパターン（`!` で始まる行）の有無を持つ |
| `MergeFiles.matches` | `lane/merge_files.py` | 新設 | `(self, path: str) -> bool` | パスが一覧に当たるか。一覧が空なら偽 |
| `read_merge_files` | `plan/merge_sync.py` | 新設 | `(cwd: Path) -> MergeFilesRead` | 計画のリポジトリの主の作業ディレクトリの `.ndf/project.json` から、一覧と診断を求める。例外を出さない |
| `sync_merge_files` | `plan/merge_sync.py` | 新設 | `(conn: sa.Connection, pid: str, source: MergeSource, actor: str) -> None` | 設定ファイルが `source.read` の後に変わっていれば読み直して `source.read` を置き換え、記録の最後の（一覧, 診断）と違うときだけ `merge_files_set` を追記する。記録の最後の値は、最後の `merge_files_set` だけを問い合わせて求め、比較と追記は `sync_against` に任せる |
| `sync_against` | `plan/merge_sync.py` | 新設 | `(conn: sa.Connection, pid: str, source: MergeSource, actor: str, recorded: tuple[list[str], Optional[str]]) -> Optional[int]` | `sync_merge_files` と同じ比較と追記を、呼び出し元が渡した記録の最後の（一覧, 診断）`recorded` で行い、追記した事象の番号を返す（書かなければ `None`）。ロックの下で計画を読み込み済みの観測が、読み込んだ値を渡して使う。最後の `merge_files_set` を別に問い合わせないので、比べ直しのたびに SQL が増えない |
| `synced_view` | `plan/merge_sync.py` | 新設 | `(view: PlanView, read: MergeFilesRead, seq: int) -> PlanView` | `sync_against` が追記した一覧・診断・事象の番号を、読み込み済みの計画へ写す。写し方は `lane.apply_merge_files`（「足した `after` の記録」の関数の表）に任せ、自分では欄を選ばない |
| `change_lanes` | `plan/__init__.py` | 変更 | `(conn, pid, changes, reason, request=None, merge: Optional[MergeSource] = None) -> None` | 変える前は、ロックの後に読み直して変更前の検査を取った。変えた後は、ロックの直後に `merge` があれば同期し、変更前の検査を同期した後の一覧で取る |
| `change_lane` | `plan/__init__.py` | 変更 | `(conn, pid, name, changes, reason, request=None, merge=None) -> None` | 引数 `merge` を `change_lanes` へ渡す。返り値と断り方は変えない |
| `create_plan` | `plan/__init__.py` | 変更 | `(conn, repo, doc, start, sprint_plans=None, source=None, merge=None) -> str` | 変える前は、レーンを書いた後に作成の検査を 1 回かけた。変えた後は、検査の前に `merge` を同期する |
| `start_plan` | `plan/__init__.py` | 変更 | `(conn, pid, merge=None) -> str` | 変える前は、計画の状態を始めるだけだった。変えた後は、計画の状態を始めるのに加えて、`merge` があれば一覧を同期する。計画の検査はかけず、断らない |
| `add_lane` | `plan/__init__.py` | 変更 | `(conn, pid, decl, request=None, sprint_plan=None, replace=None, merge=None) -> str` | 変える前から、ロックを取った後に変更前の検査を取っている。変えた後は、ロックの直後に `merge` があれば同期し、変更前の検査を同期した後の一覧で取る |
| `_one_round` | `plan/touches.py` | 変更 | `(ctx: Cycle) -> None`（同じ） | 変える前は、設計の記録・比べ直し・差分の記録を順に行った。変えた後は、最初の比べ直しの前に `read_merge_files(Path(ctx.spec["cwd"]))` を 1 回だけ呼び、結果を入れた `MergeSource` を `ctx.merge_source` に置く（ロックの外でファイルを読む） |
| `compare_overlaps` | `plan/touches.py` | 変更 | `(ctx: Cycle, others: Optional[_Peers] = None) -> _Peers`（同じ） | 変えた後も、この関数は設定ファイルを読まない（読むのは `_one_round`）。1 周に 2 回呼ばれても、`_compare_body` は同じ `ctx.merge_source` を使う |
| `_compare_body` | `plan/touches.py` | 変更 | `(ctx, conn, peers, fresh) -> None`（同じ） | ロックを取って計画を読み込んだ直後に、読み込んだ一覧（`view.merge_files.lines`・`view.merge_files_invalid`）を渡して `sync_against(conn, ctx.pid, ctx.merge_source, "workflow", recorded)` を呼ぶ。一覧が変わらない観測では、同期のための読み込みを足さない。一覧が変わった観測では、`merge_files_set` を 1 件追記し、追記に伴う読み込み（最新の事象の番号・計画のメタデータ・計画の全事象）だけが増える。追記した後は `read_view` で計画とレーンを読み直さず、`synced_view` で追記した値を読み込んだ計画へ写して判定に使う。設定ファイルを読み直したときは `sync_against` が `ctx.merge_source.read` を置き換える |
| `_lane_items` | `plan/status_view.py` | 変更 | シグネチャは同じ | 変える前は行ごとの状態だけを出した。変えた後は、レーンの `default_after` に最後の理由があれば、組ごとに「外さなかった理由」として出す |
| `_plan_metrics` | `plan/status_view.py` | 変更 | シグネチャは同じ | 計画の出力に、一覧の診断（`merge_files_invalid`）があれば載せる |
| `_read_merge_files` | `plan/cli.py` | 新設 | `(a: argparse.Namespace, cwd: Path) -> None` | `read_merge_files(cwd)` の結果を入れた `MergeSource` を `a.merge_source` に置く。前処理の表 `_BEFORE` の `set`・`lane`・`init`・`start` に登録する。コマンドは同じ入れ物を `merge` 引数で渡す |
| `_warn_merge_files` | `plan/cli.py` | 新設 | `(out: dict[str, Any], a: argparse.Namespace) -> dict[str, Any]` | コマンドの本体が返した後に `a.merge_source.read.invalid` を読み、診断があれば結果の `warnings` へ足して返す。同期がロックの下で読み直したときは置き換えた後の値を読むので、計画の検査が使った一覧と `warnings` が食い違わない |

- `MergeFilesRead`: `(files: tuple[str, ...], invalid: Optional[str], path: Optional[Path], stamp: Optional[tuple[int, int, int]])` の `NamedTuple`。`merge_sync.py` が持つ。`path` は読んだ設定ファイル（主の作業ディレクトリを求められなければ `None`）、`stamp` は読む直前に取ったそのファイルの（`st_ino`, `st_mtime_ns`, `st_size`）で、ファイルが無ければ `None`
- `MergeSource`: `read: MergeFilesRead` を 1 つ持つ、書き換えられる入れ物（`dataclass`）。`merge_sync.py` が持つ。同期がロックの下で読み直したとき、呼び手が渡した入れ物の `read` を置き換える。これで、同期で実際に使った読み取り結果を、コマンドの結果（`warnings`）と観測の 2 回目の比べ直しが同じ方法で受け取る。`change_lanes`・`create_plan`・`start_plan`・`add_lane` は返り値を変えずに済む
- `Cycle.merge_source`: 観測の 1 周の文脈（`plan/touches.py` の `Cycle`）に足す欄。既定は `None` で、`_one_round` が最初の比べ直しの前に置く
- `sync_merge_files`
  - 事前条件: `lane.lock_plan` を取った後で、同じトランザクションの中で呼ぶ（読み直しと追記の間に、ほかの書き込みを入れないため）
  - 手順: ロックの下で `source.read.path` の今の印（`stat`）を取り、`source.read.stamp` と違えば、ロックの下でそのファイルを読み直して `source.read` を置き換える。その後で記録の最後の値と比べる
  - 事後条件: 計画の最後の `merge_files_set` が、ロックを取った時点の設定ファイルの内容と等しい。等しければ何も書かない
  - 印を見る理由: 読み込みをロックの外に置くと、観測が古い一覧を読み、その後に設定を更新した利用者の `set` が新しい一覧を先に同期し、観測がロックを取った後に古い一覧を追記して、記録を古い一覧へ巻き戻してしまう。ロックの下で印を見れば、後からロックを取った側は必ずその時点のファイルを書くので、同期の結果はロックを取った順だけで決まる。ロックの下で毎回ファイルを読み直さないのは、変わっていない通常の場合に、JSON の解析とパターンの検証を `stat` 1 回で済ませるためである。主の作業ディレクトリを求める `git` は、`path` を使い回してロックの下では呼ばない
  - 副作用: 計画のステートマシンへ `merge_files_set` を 1 件追記する。書き込み元 `actor` は、オーガナイザーのコマンドなら `organizer`、観測なら `workflow`
- `read_merge_files`
  - 副作用: ファイルの読み込みと、`git` で主の作業ディレクトリを求める処理（`main_worktree_of`）
- 打った場所のリポジトリが計画のリポジトリと違う場合は、設計書の決定 3 が「同期せず、記録の最後の値を使う」と決めている。コマンドの計画は `plan_id(repo, 名前)` で引くので、リポジトリが違う計画はそもそも見つからない（`_pid` が断る）。耐久ワークフローは計画の起動時の作業場所 `spec["cwd"]` を読む。そのため、`sync_merge_files` 自体はリポジトリを比べない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_merge_files` | 設定ファイルが無い・`workflow.merge_files` のキーが無い | 既定 | ファイルの存在・キーの有無 | 空の一覧・診断なしで返す | 出力なし | 不要 |
| `read_merge_files` | JSON として読めない | 設定ファイルの誤り | `json.loads` | 空の一覧と JSON の誤りの文で返す（例外を出さない） | 結果の `warnings` と `ndf lanes status` | 設定を直せば次の同期で戻る |
| `read_merge_files` | `merge_files` がスキーマに合わない | `null`・文字列 1 つなど | `contracts.schema_errors` | 空の一覧とスキーマの誤りの文で返す | 同上 | 同上 |
| `read_merge_files` | パターンを作れない | `!` だけの行など | `build_merge_files` が `ValueError`（`GitIgnorePatternError`）を出す | 空の一覧（全体を捨てる）とパターンとライブラリの誤りの文で返す | 同上 | 同上 |
| `read_merge_files` | 主の作業ディレクトリを求められない | `git` が `GitError` | `main_worktree_of` | 空の一覧と、その誤りの文で返す（設計書の失敗の表の 4 行に無い場合） | 同上 | 求められるようになれば戻る |
| `sync_merge_files` | 書き込みの衝突 | 別の書き込みと同時 | `store.append_latest` | 呼び出し元へ返す（トランザクションごと戻る） | 呼び出したコマンドの失敗と同じ | 打ち直せる |
| `change_lanes` ほか | 変更が断られた | 変更後に新しい誤り | 変更後の検査 | `model.Refused`（同期の追記もトランザクションごと戻る） | 今と同じ（状態 `stopped`） | 次の観測かコマンドで同期し直す |

主の作業ディレクトリを求められないとき（`git` が `GitError` を返すとき）の扱いは、設計書の失敗の表に無い。ここで決める。空の一覧にするのは、「空は検査を厳しくする向き」という設計書の考え方に合わせるためである。診断を付けるのは、利用者が一覧が働かない理由を `ndf lanes status` で読めるようにするためである。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `MergeFiles` | 型（`lines`・`spec`・`negated`） | `lane/merge_files.py` | `MergeFiles((), None, False)`（空） |
| `PlanView.merge_files` | 欄 | `lane/types.py` | 空の `MergeFiles` |
| `PlanView.merge_files_invalid` | 欄 | `lane/types.py` | `None` |
| `PlanView.merge_files_seq` | 欄（最後の `merge_files_set` の番号。観測の比べ直しが読む） | `lane/types.py` | 0 |
| `MERGE_FILES_SCHEMA` | 定数（スキーマの参照 `project-workflow.schema.json#/properties/merge_files`） | `plan/merge_sync.py` | `contracts.schema_path("project-workflow")` に `#/properties/merge_files` を足した値。`progress/flow.py` の `WORKFLOW_SCHEMA` と同じ読み方 |

`MergeFiles` は畳み込みで 1 回だけ作る。`lines` は設定に書かれた順の行、`spec` は `GitIgnoreSpec`（一覧が空なら `None`）、`negated` は `lines` に `!` で始まる行があるかである。保存先を 1 つにするため、否定の有無を別の値で持たず、`build_merge_files` が `lines` から求める。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| オーガナイザーのコマンドの同期と、観測の同期 | 計画の `merge_files_set` | 計画のロック（`lane.lock_plan`）の下で、最後の値を読み直してから追記する | 同じ値なら書かない。2 つが同じ一覧を同時に書こうとしても、後の方が最後の値と等しいので書かない |
| 設定ファイルの読み込み（ロックの外）と、別の処理の同期 | `.ndf/project.json` と計画の `merge_files_set` | ロックの下で設定ファイルの印（`stat`）を `MergeFilesRead.stamp` と比べ、違えば読み直してから比べる | 読んだ順とロックを取った順が逆になっても、後からロックを取った側がその時点の内容を書くので、古い一覧で巻き戻さない |
| 観測の 1 周の中の 2 回の比べ直し | `Cycle.merge_source` | 1 周で 1 回だけ読み、2 回目は同じ結果を使う。ロックの下の印の比較は 2 回とも行う | 周の途中で設定が変わったときだけ、2 回目の同期で読み直す |
| 同期と、#5299 が作る `change_lanes`（複数のレーンの変更を 1 回で記録する関数） | `change_lanes` の中のロックの直後 | 同じトランザクション。断られると同期の追記も戻る | 次の観測かコマンドで同期し直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `build_merge_files` | `pathspec.GitIgnoreSpec`（`release/changes_decide.py` が使う） | `grep -rn GitIgnoreSpec plugins/ndf/src` | 使う。`changes_decide.py` の使い方は関数の中の 1 行で、共有できる関数が無い |
| `read_merge_files` | `progress/flow.py` の `read_flow` | `read_flow` を読んだ | 使わない。`read_flow` は `workflow` の全体を 1 つのスキーマで確かめ、どこかが誤りなら全体を断る。ここは `merge_files` だけを確かめ、ほかのキーの誤りで一覧を捨てない。ファイル名の定数（`core.branch_strategy.PROJECT`）とスキーマの場所（`WORKFLOW_SCHEMA`）は使う |
| `read_merge_files` | `adapters/git.py` の `main_worktree_of` | 関数を読み、`git worktree list` を使わないことを確かめた | 使う（決定 3） |
| `sync_merge_files` | `store.append_latest` | `plan/__init__._append` が呼ぶ関数 | 使う。`plan/__init__._append` は `plan/merge_sync` から読むと循環するので、`store.append_latest` を直接呼ぶ |
| `_read_merge_files` | `_read_delivered`（`plan/cli.py`） | 前処理の表 `_BEFORE` | 同じ形で足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `build_merge_files` | 6 件の一覧が `docs/glossary/glossary.json` に当たり、`x/docs/glossary.md` に当たらない | 空の並び（`matches` が常に偽）・`!` を含む並び（`negated` が真）・`docs` と `!docs/private.md` | `!` だけの行で `ValueError` |
| `read_merge_files` | 一覧を持つ設定を読む | ファイルが無い・キーが無い・空の並び | JSON の誤り・`null`・数を含む並び・不正なパターン・`GitError`。いずれも例外を出さず、空と診断を返す |
| `sync_merge_files` | 一覧が変わったときだけ 1 件追記する | 初めから空の計画で不正な設定を読むと、`invalid` が `None` から誤りの文に変わるので書く。設定を直して空にすると `invalid` が消えるので書く。古い設定を読んだ入れ物を、新しい設定で同期した後に渡すと、ロックの下で読み直して新しい一覧のまま何も書かず、入れ物の `read` が新しい読み取り結果に置き換わる。ファイルが変わっていなければ読み直さない | ロックを取らずに呼ぶ（呼ぶ側の誤り） |
| `_one_round`・`compare_overlaps` | 比べ直しを 2 回行う周（差分で新しいファイルを見つけた周）でも、設定ファイルを読むのは 1 回 | ― | ― |
| `_warn_merge_files` | 同期の前に設定を直して不備が消えたとき、`set` の結果に `warnings` が載らない。前処理で正しい設定を読んだ後、同期の前に不正な設定へ変わったとき、`set` の結果の `warnings` に診断が載る | ― | ― |
| `change_lanes`・`add_lane`・`create_plan`・`start_plan` | 同期の後の一覧で変更前の検査を取る。`start_plan` は同期だけで断らない | 同期だけで生じた誤りは変更前にも出るので新しい誤りに数えない | 断ったら同期の追記も残らない |

## マージで解ける重なりの判定と計画の検査 I13

満たす決定: 決定 2・決定 6、受け入れ条件 2・3、不変条件 I13

I13 は、前後の順序が無い 2 本のレーンの触る場所が、マージで解けない重なりを持たないという不変条件である（設計書の「不変条件」）。

分け方の理由: 判定は、表示用の文字列でなく重なった 2 つの `Touch` から決める（決定 2）。その材料を I13・既定の順序・外す判断の 3 つが同じ関数で読むように、判定を `rules.py` の関数 `merge_solvable` 1 つにする。重なりの中身が 1 つのパスに決まるかを求める部分（`overlap_path`）を分けるのは、「パスに決まるか」と「一覧に当たるか」が別の問いで、前者は一覧が空でも答えられるためである。I13 の比較は計画全体で 1 回だけ行う今の作りを保ち、一覧を当てる場所を `_id_pair_errors` に置く（設計書の「I13 のどこで一覧を当てるか」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `overlap_path` | `lane/rules.py` | 新設 | `(a: Touch, b: Touch) -> Optional[tuple[str, bool]]` | 重なりの中身が 1 つのパスに決まるときだけ、（パス, 狭い側がリテラルか）を返す |
| `merge_solvable` | `lane/rules.py` | 新設 | `(files: MergeFiles, a: Touch, b: Touch, same_repo: bool) -> bool` | 重なりをマージで解けるものと数えるか |
| `pair_solvable` | `lane/rules.py` | 新設 | `(view: PlanView, pair: Mapping[str, Any]) -> bool` | 知らせの材料 1 件（`design_pairs` の要素）を `merge_solvable` で判定し直す |
| `_touch_pairs` | `lane/rules.py` | 新設 | `(xs: Sequence[Touch], ys: Sequence[Touch]) -> list[tuple[Touch, Touch]]` | 2 つの触る場所の並びの、重なる `Touch` の組。`_touch_hits` が文字列にしていた前の段 |
| `_touch_hits` | `lane/rules.py` | 変更 | `(pairs: Sequence[tuple[Touch, Touch]]) -> list[str]` | 変える前は 2 つの並びから重なる組の文字列を作った。変えた後は、渡された組の文字列（`x・y`、重複なし・整列）だけを作る |
| `_id_pair_errors` | `lane/rules.py` | 変更 | `(index, x, y, pairs: Sequence[tuple[Touch, Touch]], view: PlanView) -> list[...]` | 変える前は文字列 `hits` を受けた。変えた後は組を受け、リポジトリごとにマージで解ける組を除いた残りで誤りを作る |
| `_hits` | `lane/rules.py` | 変更 | `(x: _Side, y: _Side) -> tuple[list[str], list[dict[str, str]], list[dict[str, Any]]]` | 返り値の 3 つ目に、設計の重なりを作った `Touch` の組（`label`・`a`・`b`）を足す |
| `overlap_pairs` | `lane/rules.py` | 変更 | `(own, others, dirty) -> list[Overlap]`（シグネチャは同じ） | `Overlap.design_pairs` に、上の組へ `same_repo`（`x.repo == own.view.repo`）を足して載せる |

- `overlap_path`
  - 事前条件: `touches_meet(a, b)` が真（重なっている）
  - 事後条件: 狭い側（もう一方に含まれる側）が 1 つのパスに決まるときだけ値を返す。`a`・`b` のどちらも狭い側になれなければ `None`
  - 狭い側が 1 つのパスに決まるかの確かめ方は、`Touch.literal` で分ける。`literal` が真の値は、設計の記録で確定したファイル 1 つなので、末尾が `/` でなければそのパスとする。設計の記録にも末尾が `/` の値（ディレクトリ）が残り、`touches_meet` はそれを配下を含むディレクトリとして比べるので、末尾が `/` のリテラルは狭い側の候補から外す。外さないと、両レーンが同じディレクトリを指す組を 1 つのファイルの重なりとして一覧と照合し、配下にある一覧の外のファイルの重なりまで I13 で除いてしまう。Git では `docs/guide[ja].md` のようなファイル名を使えるので、`[`・`*`・`?` はファイル名の一部として扱い、glob とは読まない。`literal` が偽の値（計画に書いた接頭辞）だけ、glob を含まず末尾が `/` でないことを確かめる
  - 同じパスで種類が違う組（リテラル `docs` と接頭辞 `docs` など）は、引数の順によらずリテラルの側を狭い側にする。接頭辞の側を採ると、`merge_solvable` が一覧の否定（`!docs/private.md` など）で偽に倒し、同じファイルの重なりがレーン名の並び（どちらが `a` になるか）で I13 に当たったり除外されたりするためである
- `merge_solvable`
  - 事後条件: `same_repo` が偽、または一覧が空（`files.spec is None`）なら偽。`overlap_path` が `None` なら偽。狭い側がリテラルなら `files.matches(パス)`。狭い側がパターン（計画に書いた接頭辞）なら `files.matches(パス)` かつ `not files.negated`
  - 副作用: 無し
- `Overlap.design_pairs`: `tuple[dict[str, Any], ...] = ()` の欄を足す（設計書の「`design_pairs` の形」の 4 欄）。`a`・`b` は `{"value": ..., "literal": 真偽}` である

### 異常系の処理

判定の関数は例外を出さない。一覧は畳み込みで検証済み（設計書の「一覧の同期の失敗」）で、`MergeFiles.matches` に不正な入力は無い。`overlap_path` は `touches_meet` が真の組だけを受ける。偽の組が来ても、含まれる側が決まらないので `None` を返し、数える側（誤りにする側）へ倒れる。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `overlap_path` | 一方がもう一方に含まれ、含まれる側がリテラルで、末尾が `/` でない | （含まれる側の値を `_norm` した形, 真）。glob の文字を含んでもファイル名として扱う |
| `overlap_path` | 含まれる側がリテラルで、末尾が `/`（設計の記録のディレクトリ） | その側を狭い側にしない。もう一方が狭い側になれなければ `None` |
| `overlap_path` | 一方がもう一方に含まれ、含まれる側がパターンで、glob を含まず末尾が `/` でない | （含まれる側の値を `_norm` した形, 偽） |
| `overlap_path` | 両方が含まれ合い（同じパスどうし）、種類が同じ | どちらを狭い側にしても同じ結果。`a` を先に試す |
| `overlap_path` | 両方が含まれ合い（同じパスどうし）、種類が違う（リテラルとパターン） | 引数の順によらず、リテラルの側（（パス, 真）） |
| `overlap_path` | glob と、glob を含まず末尾が `/` でない接頭辞（`docs/*.md` と `docs/guide.md` など）で、glob が接頭辞を含む | 接頭辞の側が狭い側になり、（`docs/guide.md`, 偽）。上の「含まれる側がパターン」の行に当たる |
| `overlap_path` | 1 つのパスに絞れる側が無い組。ディレクトリどうし、glob どうし、glob と末尾が `/` の接頭辞（`docs/*.md` と `docs/` など） | `None` |
| `merge_solvable` | 狭い側がリテラル | `files.matches(パス)` |
| `merge_solvable` | 狭い側がパターンで、一覧に否定が無い | `files.matches(パス)` |
| `merge_solvable` | 狭い側がパターンで、一覧に否定がある | 偽（安全な側） |

「含まれる」の判定は、新しく書かず `touches_meet(Touch(パス, True), もう一方)` を使う。これは「リテラルとパターン」「リテラルどうし」の比べ方を既に持ち、狭い側がリテラルの組と、パターンの組の両方を同じ規則で扱えるためである。例えば `docs/` と `docs` の組は、`touches_meet(Touch("docs", True), Touch("docs/", False))` が真になり、パスは `docs` に決まる。この比べ方は設計書の判定の表の 7 行すべてと合う。

I13 の `_touch_errors` は、変える前は 1 組ずつ文字列にして `_id_pair_errors` へ渡した。変えた後は、組（`_touch_pairs`）を作り、組が空なら進まず、あれば `_id_pair_errors` へそのまま渡す。リポジトリごとに `same_repo = (repo == view.repo)` を決めて `merge_solvable` を当て、残った組が無ければそのリポジトリのレーンの組は誤りにしない。`repo == view.repo` は、`view.lane_repo` が「`repo` を宣言しないレーンは計画のリポジトリ」と決めているので、宣言の無いレーンも計画のリポジトリのレーンとして数える。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `overlap_path` | 設計書の判定の表の 7 行がそのとおり | 同じ値どうし・向きを逆にしても同じ結果。同じパスのリテラル `docs` と接頭辞 `docs` は、どちらを `a` にしても（`docs`, 真）。glob の文字を含むリテラル `docs/guide[ja].md` はそのパスに決まり、同じ文字を含む接頭辞は `None`。glob `docs/*.md` と接頭辞 `docs/guide.md` は、どちらを `a` にしても（`docs/guide.md`, 偽）になり、`merge_solvable` は一覧が `docs/guide.md` だけなら真。末尾が `/` のリテラル `docs/` どうしは `None` で、一覧が `docs/` を含んでも `merge_solvable` は偽 | 重ならない組（偽の組）でも例外を出さず `None` |
| `merge_solvable` | リテラルどうしが一覧に当たれば真 | 一覧が `docs` と `!docs/private.md` のとき、接頭辞 `docs` どうしは偽、リテラル `docs/guide.md` どうしは真、リテラル `docs` と接頭辞 `docs` の組は引数をどちらの順にしても真。一覧が `docs/guide\[ja\].md`（gitignore の書式で `[` と `]` をエスケープした行）のとき、リテラル `docs/guide[ja].md` どうしは真。`same_repo` が偽なら常に偽。一覧が空なら常に偽 | ― |
| `_id_pair_errors` | 一覧に当たる組だけのレーンは誤りにならない。一覧の外が 1 つでも残れば同じ文で断る | 同じパスを計画のリポジトリのレーンと別のリポジトリのレーンが宣言したとき、別のリポジトリの組は断る | ― |

## 重なりの知らせと既定の順序

満たす決定: 決定 4、受け入れ条件 4・5

分け方の理由: 知らせへ載せる材料は、観測が重なりを作る段（`rules._hits`・`overlap_pairs`）で `Touch` のまま取る。表示値に直してから載せると、同じ表示値の別の重なりを見分けられないためである（設計書の「`design_pairs` の形」）。知らせを作り直すかの判断（`_kept_pairs` を含む）は、既存の `_overlap_notice` と同じ純粋な層（`touches_decide.py`）に置く。`touches.py` で変えるのは、比べ直しの条件（`_compared_pairs`）と同期の呼び出しだけである。既定の順序の判断（`rules.default_order`）は、今の関数に結果の語 `listed` を足す。分け直すと、`cycle` や `base_sync` との優先順位が散る。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `design_listed` | `lane/rules.py` | 新設 | `(view: PlanView, body: Mapping[str, Any]) -> bool` | 知らせの設計の重なりがすべてマージで解けるか |
| `default_order` | `lane/rules.py` | 変更 | `(view, lanes, notice) -> tuple[str, Optional[str], Optional[str]]`（シグネチャは同じ） | 変える前は 3 つの語（`ordered`・`base_sync`・`cycle`）を返した。変えた後は、`reorderable` を確かめた後で `design_listed` が真なら新しい語 `listed` を返す |
| `_kept_pairs` | `plan/touches_decide.py` | 新設 | `(current: Optional[Request], overlap: Overlap, design: set[str]) -> list[dict[str, Any]]` | 知らせに保存する `design_pairs` を求める |
| `_overlap_notice` | `plan/touches_decide.py` | 変更 | `(view, key, overlap, newly, held, context) -> tuple[Optional[str], Optional[dict]]` | 変える前は、新しいファイルか新しい待ちが無ければ知らせを出さなかった。変えた後は、保存する組が変わったとき、または `listed` で閉じた組に今の一覧で解けない組があるときも出す。知らせの中身に `design_pairs` を足す |
| `overlap_notices` | `plan/touches_decide.py` | 変更 | `(view, overlaps, dirty, context)`（同じ） | `view` を `_overlap_notice` へ渡す |
| `_compared_pairs` | `plan/touches.py` | 変更 | `(own, peers) -> tuple[list[Overlap], set[RowRef]]`（同じ） | 変える前は、前回の比較より後に `after` の変更があれば全行を比べ直した。変えた後は、前回の比較より後に `merge_files_set` があるときも全行を比べ直す |
| `write_order` | `plan/run_order.py` | 変更 | `(conn, plan_id, request) -> Optional[dict]`（同じ） | 変える前は `after` を足すか、理由を書いて閉じた。変えた後は、`listed` なら足さずに閉じ、足すときは足した組を記録する条件（下）に従う。閉じるイベント（中身の `rule` に結果の語）は `plan._close_request` で作って書く。`close_request` は引数が上限（6 個）に達しているので変えない |

- `design_listed`
  - 事後条件: `design_files` が空でなく、`design_files` の各表示値に `design_pairs` の要素が 1 つ以上あり、すべての要素で `pair_solvable` が真のときだけ真。この変更の前に開いた、`design_pairs` の無い知らせでは偽。材料の無い表示値があれば偽
- `_kept_pairs`
  - 事後条件: `design` の各表示値を次のように扱う。今回の観測の `overlap.design_pairs` にその表示値があれば、今回の組で置き換える。無ければ、`current.body["design_pairs"]` の同じ表示値の組を残す。`design` に無い表示値の組は含めない
  - `design` に今回の全表示値を入れるのは、1 つの場合に限る。設計の重なりを最後に扱った知らせが `listed` で閉じ、今回の設計の重なりが一覧で解けなくなったため開き直す場合である（「分岐の条件と結果」の `_overlap_notice` の 1 行目。同じ観測で新しいファイルや新しい待ちがあっても、この場合に数える）。それ以外は、開いている知らせ（`current`）が無いときも含め、従来どおり `waiting | newly` を `design` にする
  - 開いている知らせが無い状態は、`listed` からの開き直しのほかに、差分で新しいファイルが見つかって初めて知らせを作る場合にも起きる。`current is None` だけで全表示値を入れると、後者で、既に処理した設計の重なりまで再び待ちの理由になる。そのため分岐の条件は、設計の重なりを最後に扱った知らせの `closed_rule` が `listed` であることで見る
  - 開き直しで全表示値を入れる理由: 開いている知らせが無いか差分だけの知らせなので引き継ぐ組が無く、新しいファイルも無いので、`waiting | newly` では `design` が空になる。すると知らせは `source: diff` になり、既定の順序が `base_sync` で閉じてしまう。これを防ぐためである

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `write_order` | 計画が動いていない・知らせが閉じている | 古い写し | 読み直した後 | `None` を返す（今と同じ） | なし | 読み直して従う |
| `write_order` | `after` を足すと輪になる・検査に新しく当たる | 今と同じ | `rules.default_order`・`_adds_errors` | `{"left": True}` を返す（今と同じ） | なし | 開いたまま残る |
| `default_order` | `design_pairs` の無い、この変更の前の知らせ | 前の形 | `design_listed` | すべての値をマージで解けないとして数える | なし | 今と同じ向き（`after` を足す） |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `default_order` | `design_files` が空・比較から外した作業を含む・`reorderable` が空・知らせのレーンと行の組が 2 つでない | 変えずに `base_sync` |
| `default_order` | 上に当たらず、`design_listed` が真 | `listed`（`after` は足さない） |
| `default_order` | 上に当たらず、`design_listed` が偽 | 今と同じ（`ordered` か `cycle` か `base_sync`） |
| `_overlap_notice` | `listed` からの開き直しに当たる（下の段落の条件） | 開く。`design` は今回の `overlap.design_pairs` の全表示値と `newly` を合わせたもの。新しいファイルか新しい待ちが同じ観測にあっても、この行を使う |
| `_overlap_notice` | 上に無く、新しいファイルか新しい待ちがある | 今と同じ（作る。`design` は `waiting \| newly`） |
| `_overlap_notice` | 上に無く、`current` があり、`_kept_pairs` が `current.body["design_pairs"]` と違う | 作り直す（今の知らせを閉じて新しい知らせを開く）。古い知らせを閉じる理由は「重なるファイルは同じで、マージで解けるかの判定に使う値の組が変わった」と書き、ファイルが増えて作り直すときの理由（「重なるファイルが増えた」）と分ける。利用者が記録から、作り直した実際の理由を確かめられるようにするためである |
| `_overlap_notice` | 上のどれでもない | 出さない。一覧が変わった後もすべて解ける組と、`listed` 以外で閉じた組は、一覧が変わっただけでは開かない |

`listed` からの開き直しの条件は、ほかの分岐と独立に、最初に求める。条件は、開いている知らせが無いか差分だけの知らせ（`design_files` が空）で、設計の重なりを最後に扱った知らせが `closed_rule == listed` で閉じ、`overlap.design_pairs` に `pair_solvable` が偽の要素があることである。新しいファイルか新しい待ちの有無は見ない。

「設計の重なりを最後に扱った知らせ」は、組の知らせのうち `design_files` が空でない最後の知らせである。差分だけの知らせ（`design_files` が空で、`source` が `diff`）は数えない。差分だけの知らせは設計の重なりを扱わず、既定の順序はいつも `base_sync` で閉じるからである。組の最後の知らせだけを見ると、次の順で起きたときに開き直せない。設計の重なり `docs/a/x.md` を `listed` で閉じる。一覧にあるまま、差分だけの新しい重なり `src/new.py` の知らせが開き、`base_sync` で閉じる。その後に `docs/a/x.md` を一覧から外す。このとき最後の知らせは `base_sync` で閉じているが、`docs/a/x.md` の重なりは `listed` で閉じたままなので、開き直して既定の順序で `after` を足す。

差分だけの知らせが開いている間に一覧から外したときも、同じ観測で開き直す。開いている差分だけの知らせは、理由「マージで解くファイルの一覧から外れた、設計の重なりを含めて知らせ直す」で閉じ、設計の重なりの全表示値を持つ知らせに置き換える。置き換えないと、一覧の変更を通り過ぎたこの観測の後で差分だけの知らせが `base_sync` で閉じても、比べ直しのきっかけにならない。そのため、設計の重なりを見直す機会が無くなり、必要なレーンの順序が付かない。

先に求める理由: 一覧から外した設計ファイルの重なりと、新しい差分の重なりを同じ観測で見つけると、新しいファイルがあるので「新しいファイルか新しい待ちがある」行にも当たる。その行を先に使うと、`listed` で閉じた知らせは開いていないので `waiting` が空で、差分だけなら `newly` も空になる。すると `design` が空で、知らせは `source: diff` になり、既定の順序が `base_sync` で閉じて、必要なレーンの順序が付かない。

`write_order` が `listed` で閉じるときの理由は、設計書の「入出力のコントラクト」の語に従う。`ORDER_REASONS` に `LISTED` の項を足す（結果の語の定数 `ORDERED, BASE_SYNC, CYCLE` の並びにも `LISTED` を足す）。

#### 足した組を記録する条件

設計書の「足した組を記録する条件」に従う。`write_order` は、ロックの下で `after` を読み直す。`ref` が書き込みの直前の `after` に無いときだけ、`lane_changed` の中身に `ref` と、後にした側の行のキー `row` を載せて書く。後にした側の行は、知らせの中身（`lanes`・`rows`）から `rows[lanes.index(later)]` で求める（別のレーンの組なのでレーンの名前は重ならない）。既に `after` にあれば `lane_changed` を書かずに知らせを閉じる。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `design_listed` | 設計の重なりがすべて一覧にあれば真 | 表示値が同じで組が違う（`docs/` と `docs`）・前の知らせから引き継いだ表示値・材料の無い表示値 | `design_pairs` の無い知らせは偽 |
| `default_order` | `listed`・`ordered`・`cycle`・`base_sync` の優先順位が表のとおり | 差分だけの重なりに一覧の外があっても、設計の重なりがすべて解ければ `listed` | ― |
| `_kept_pairs`・`_overlap_notice` | 表示値が増えなくても、組が変われば作り直す。引き継ぐ組だけなら作り直さない | `design` に無い表示値の組は保存しない。`listed` で閉じた後に一覧から外すと開く。`listed` で閉じた後に差分だけの知らせが `base_sync` で閉じていても、一覧から外すと開く。一覧から外した観測で差分の新しい重なりも見つかったときも、`design` に設計の全表示値が入り、既定の順序が `after` を足す | `base_sync` で閉じた組は一覧が変わっても開かない |
| `write_order` | `listed` で足さずに閉じる。足すときは組を記録する | 同じ `ref` を `set` が先に書いた後は組を記録しない | ― |

## 足した `after` の記録

満たす決定: 決定 4・決定 5、受け入れ条件 6・7、不変条件 I38

分け方の理由: 「足した組」は、レーンの `after` と同じ事象（`lane_changed`）から畳み込んで持つ。別の表を持つと、`after` との食い違いを保つ処理が増える。設計書の不変条件 I38 は、畳み込みの中で組を `after` に合わせて捨てることで成り立たせる。判定の入力の印（`input_seqs`）は計画の読み込み（`read_view`）で作る。印を作るにはレーンのステートマシンの事象が要り、それを読むのは `read_view` だけだからである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_changed_spec` | `lane/fold.py` | 変更 | `(spec: LaneSpec, body: Mapping[str, Any]) -> LaneSpec` | 変える前は `touches`・`after` を置き換えた。変えた後は、設計書の「足した `after` の記録の書き換え」の表どおりに、足した組を足す・消す・変えない |
| `_fold_order_record` | `lane/fold.py` | 新設 | `(view: PlanView, d: model.EventDraft, seq: int) -> PlanView` | `default_order_kept` で組の最後の理由を更新し、`default_order_checked` で `view.checked` を置き換える |
| `apply_merge_files` | `lane/fold.py` | 新設 | `(view: PlanView, body: Mapping[str, Any], seq: int, build: bool = False) -> PlanView` | `merge_files_set` の中身を計画の 3 つの欄（`merge_files`・`merge_files_invalid`・`merge_files_seq`）へ写す。写す欄はこの関数だけで決める。履歴の畳み込みは `build` を偽にして行だけを拾い、パターンは終わりに最後の一覧から 1 回だけ作る。観測が追記した直後の `synced_view` は `build` を真にしてパターンも作る。2 つの経路で写す欄が食い違わないように、1 か所にまとめる |
| `_fold_closed` | `lane/fold.py` | 変更 | `(view, d) -> PlanView`（同じ） | 変える前は閉じた中身のうち `release` と `level` だけを写した。変えた後は `rule` も `Request.closed_rule` へ写す |
| `_scope_change` | `lane/fold.py` | この課題では変えない | `(view, seq, lane, body) -> PlanView`（同じ） | 先に入る #5299（複数のレーンの変更を 1 回で記録する課題）が、一括の変更の識別子 `batch` を `ScopeChange` へ写すよう変える。この課題は、#5299 が変えた後の関数をそのまま使う |
| `_note_input` | `lane/fold.py` | 新設 | `(view: PlanView, ev: model.Event) -> PlanView` | 判定の入力を変える種類の事象なら、`input_seqs` のこの計画の番号を進める |
| `input_seq` | `lane/fold.py` | 新設 | `(events: Iterable[model.Event]) -> int` | レーンのステートマシンの事象のうち、判定の入力を変える種類の最後の番号（無ければ 0） |
| `read_view` | `lane/__init__.py` | 変更 | `(conn, plan_id) -> tuple[PlanView, dict[str, list[LaneRow]]]`（同じ） | 変える前は計画とレーンを畳み込んだ。変えた後は、レーンの `input_seq` も `input_seqs` へ足す |

- `_changed_spec`
  - 事後条件（I38）: 返す `LaneSpec` の `default_after` の各組は、その `after` に含まれる。`after` を書いた変更の後は、残る組だけを持つ
  - `body["rule"] == "default_order"` で `ref` と `row` を持つときだけ組を足す。持たない前の形の事象は組として追わない
  - `body["rule"] == "default_order_lifted"` は、`ref` の組を消す
  - `rule` が無く `after` を含む変更は、そのレーンの組をすべて消す。`touches` だけの変更は組を変えない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `DefaultAfter` | 型（`row: str`・`ref: str`・`kept: Optional[str]`） | `lane/types.py` | ― |
| `LaneSpec.default_after` | 欄 | `lane/types.py` | `()` |
| `Checked` | 型（`basis: Mapping[str, int]`・`refused: tuple[tuple[str, str, str], ...]`。組は（レーン, 行のキー, ref）） | `lane/types.py` | ― |
| `PlanView.checked` | 欄（最後の `default_order_checked`） | `lane/types.py` | `None` |
| `PlanView.input_seqs` | 欄（ステートマシンの ID → 判定の入力を変えた最後の事象の番号） | `lane/types.py` | `{}` |
| `Request.closed_rule` | 欄 | `lane/types.py` | `None` |
| `PLAN_INPUT_KINDS` | 定数（`created`・`lane_added`・`lane_changed`・`touches_found`（`source` が `design` のときだけ）・`touches_released`・`touches_restored`・`merge_files_set`） | `lane/types.py` | ― |
| `LANE_INPUT_KINDS` | 定数（`row_added`・`row_moved`・`row_cancelled`・`row_started`・`row_ended`） | `lane/types.py` | ― |

判定の入力を変える種類の定数を `lane/types.py` に置くのは、畳み込み（`fold.py`）と外す判断（`lift.py`）の両方が読み、`fold.py` が `rules.py` を読まないためである。設計書は「規則のモジュールの定数 1 か所」と書いた。定義を 1 つにする点は変えず、置くファイルだけを `types.py` にする。`touches_found` は `source` が `diff` のものを数えない。差分の記録は観測のたびに増え、外す判断の比較（`row_scope`）は設計の記録と計画に書いた値だけを読むため、差分で断った組を判定し直す必要が無いからである。

### 並行と排他

設計書の「外す手 `Lift` の手順」と同じく、計画のロックの下で読み直す。畳み込みは追記のみの事象から純粋に求めるので、排他は要らない。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_changed_spec` | `default_order`（`ref`・`row` あり）で組が足される。`default_order_lifted` で消える。`after` を含むオーガナイザーの変更で全部消える。`touches` だけの変更で残る | `ref` と `row` を持たない前の形の `default_order` は組にならない。外れた組が畳み込みで捨てられる（I38） | ― |
| `_fold_order_record` | `default_order_kept` で最後の理由が更新され、`default_order_checked` を追記するたびに最後のものへ置き換わる | 前のイベントは書き換わらない（イベントの並びから再生できる） | ― |
| `_fold_closed` | `rule` が `Request.closed_rule` に写り、再起動の後も記録から読める | `rule` の無い前の形は `None` | ― |
| `read_view`・`input_seq`・`_note_input` | 別のレーンの行の状態が進むと、そのレーンのステートマシンの ID の番号だけが進む | `touches_released` のみを書くと印が変わる。差分の `touches_found` では変わらない | ― |

## 外す手 `Lift`

満たす決定: 決定 4・決定 5、受け入れ条件 6・7、設計書のドメインイベント E6（元の重なりが無くなった待ちを外す。外すと検査に新しく当たるときは外さずに理由を記録する）

分け方の理由: 外す判断（候補を集める・検査して決める）は純粋な関数（`lift.py`）にし、書き込み（ロック・読み直し・追記）は `run_order.py` に置く。純粋な部分だけを単体で縛れるようにするためである。耐久ステップ・手・判断・写しは、既存の手 `Order` と同じ 4 つの部品（`run_acts`・`run_decide`・`run`・`run_snapshot`）に足す。手 `Lift` を出すかどうかは、写しの `lifts`（写しを作った時点で外す候補があるか）だけで決める。外すものを決める計算は、書き込みの側（ロックの下）でやり直す。写しの候補を手に渡して外すものに使うと、観測した後に `set` が書かれたとき古い値で外してしまうためである（設計書の「外す手 `Lift` の手順」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `lift_candidates` | `lane/lift.py` | 新設 | `(view: PlanView, lanes: Lanes) -> list[LiftCandidate]` | 設計書の手順 2 の候補（4 つの条件をすべて満たす組）を、辞書順（後にした側のレーン・行のキー・`ref`）に並べて返す |
| `lift_decide` | `lane/lift.py` | 新設 | `(view: PlanView, lanes: Lanes) -> LiftDecision` | 候補がなければ空。あれば手順 3・4 のとおり、変更前の検査 1 回と候補ごとの検査で、外すもの・外さないもの（理由つき）を決める |
| `write_lift` | `plan/run_order.py` | 新設 | `(conn: Any, plan_id: str) -> Optional[dict[str, Any]]` | ロックの下で読み直し、`lift_decide` の結果を追記する |
| `lift_order` | `plan/run.py` | 新設 | `(spec: dict[str, Any]) -> Optional[dict[str, Any]]` | `write_lift` を打つ耐久ステップ（`order_overlap` と同じ形） |
| `_lifts` | `plan/run_decide.py` | 新設 | `(state: RunState, snap: Snapshot) -> list[Lift]` | 動いている計画で、写し（`Snapshot`）の `lifts` が真で、この観測の後にまだ `Lift` を打っていないときだけ `Lift` を 1 つ返す |
| `_after_lift` | `plan/run_decide.py` | 新設 | `(state, act, value, policy) -> loop.Next[Act, RunState]` | 結果を受け、1 件以上外したなら読み直し、そうでなければ次の判断へ進む |

- `LiftCandidate`: `(lane: str, row: str, ref: str)` の `NamedTuple`（`lift.py`）
- `LiftDecision`: `(lifted: tuple[Lifted, ...], kept: tuple[Kept, ...])`。`Lifted` は（候補, 外したあとの `after`, 外した理由の別）の 3 つ組である。3 つ目の別は 3 値（`lift.LISTED`・`lift.GONE`・`lift.RELEASED`）で、組の重なりが 1 つ以上残り、すべて一覧に当たる（マージで解ける）か、2 つの行の触る場所の重なりが無くなったか、どちらかの行が比較から外した行（`view.released`）かを表す（`reason` に添える文は「ログと記録の出力」）。`Kept` は（候補, 理由の文）
- `lift_candidates`: 副作用は無い。計画全体の検査を呼ばない（設計書の手順 2 の注意）
- `lift_decide`
  - 事前条件: `view`・`lanes` は同じロックの下で読んだ値
  - 事後条件: 候補が無ければ `plan_errors` を呼ばない。あれば `plan_errors` を、変更前の 1 回と候補ごとの 1 回、合わせて最大 N + 1 回（N は候補の数）だけ呼ぶ。候補を並べた順に検査する。各候補の検査には、それまでに外すと決めた待ちすべてと、その候補の `ref` を `after` から除いた `PlanView` を使う
- `write_lift`
  - 事前条件: なし（ロックの取得は関数の中）
  - 事後条件: `view.state` が動いている状態でなければ、何も書かずに `None`。外したものごとに `lane_changed`（`rule: default_order_lifted`・`after`・`ref`）を順に追記する。外さなかった組が 1 件以上あれば、`default_order_kept`（理由が組の最後の理由と違うものだけ）と `default_order_checked` を追記する。`default_order_checked` の `basis` は、外した `lane_changed` を書いたときに追記が返す最後の番号で、読んだ `view.input_seqs` の計画の番号を置き換えて取る。外した事象で印が進んだ後の値にして、同じ組を次の観測で無駄に判定し直さないためである。`lane_changed` が進めるのは計画の番号だけなので、ロックの中で計画とレーンを読み直さない
  - 副作用: 計画のロック（`lane.lock_plan`）・事象の追記

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `write_lift` | 計画が動いていない | 止めた・終わった | 読み直した後 | `None` を返す（書かない） | なし | 次の観測で打つ |
| `write_lift` | 書き込みの衝突 | 別の書き込みと同時 | `store.append_latest` | 呼び出し元へ返す。トランザクションごと戻る | 耐久ステップの失敗として再試行される | 打ち直せる。外した事象はすべて同じトランザクションで書くので、失敗すれば全部が戻り、一部だけ残ることは無い |
| `lift_decide` | 検査で例外 | 計画の中身が壊れている | `plan_errors` | 呼び出し元へ返す。外さない | 耐久ステップの失敗 | 次の観測で打ち直す |
| `_after_lift` | 値が `None` | 計画が動いていない | 受けた値 | 読み直して従う | なし | ― |

### 分岐の条件と結果

`lift_candidates` が組ごとに見る条件（すべて満たすと候補）。

| 条件 | 偽のとき |
| --- | --- |
| `after_met(ref, lanes)` が偽（参照先の行が完了か中止になっていない） | 候補にしない |
| 組の 2 つの行（後にした側の行・`ref` の行）の `row_scope` を `_touch_pairs` で比べ、重なる組が無いか、重なる組がすべて `merge_solvable` で真になる。`merge_solvable` に渡す `same_repo` は、2 本のレーンの `view.lane_repo` がどちらも `view.repo` と等しいときだけ真にする（追加の条件ではなく、引数 `same_repo` の求め方である）。比較から外した行（`view.released`）は重なりが無いものとして扱う | 候補にしない |
| `checked` の `refused` に含まれないか、含まれても `checked.basis != view.input_seqs` である | 候補にしない（同じ状態で断った組） |
| 2 つの行のどちらも、比べる設計の記録を待っていない。設計の記録が必要な行は、記録がまだ無い場合（`touches_unsettled` が真）に保留する。`row_scope` が設計の記録を使う行は、現在の設計 PR の項目（`view.current_design_prs`）があり、記録した PR と異なる場合（`rules.recorded_design_stale` が真）に保留する。項目の値が `None`（設計の開き直しで PR 番号が消えた）も、記録した PR と異なるので保留する。現在の設計 PR の項目が無いことだけでは保留しない。どちらかの行が比較から外した行（`view.released`）なら、この条件を見ずに候補にする | 候補にしない（保留） |

比較から外した行（`view.released`）を重なり無しとして扱うのは、I13 が同じ行を比べる対象から外す（`_origins`）のと合わせるためである。設計書はこの扱いを書いていないので、ここで決める。外せるかどうかの検査は、手順 4 の検査が最終の判断をするので、この扱いで外しすぎても I13 に新しく当たれば外さない。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `RunState.lifted` | 欄（この観測の後に `Lift` を打ったか） | `plan/run_decide.py` | 偽。観測を打つたびに偽へ戻す |
| `Snapshot.lifts` | 欄（動いている計画で、写しを作った時点の `lift_candidates` が空でないか） | `plan/run_snapshot.py` | 偽。この欄の無い前の写しは偽で読む |

`Snapshot.lifts` は、`run.snapshot_of` が `bool(lift.lift_candidates(view, rows))` で求める。写しと候補選定が同じ関数で判定するので、候補にならない組では `Lift` を出さない。

- 写しの側で別の条件を書くと、候補選定と食い違う。例えば参照先の行だけを見ると、次の 2 種類の組で `lifts` が真になる。どちらも `lift_candidates` が候補から外すので、`Lift` を打っても何も外れない
  - 参照先がすべて完了か中止になった組（4 つの条件の 1 つ目で外れる）。組の記録は畳み込みに残る
  - 今の `basis`（判定の入力の印）で既に断った組（3 つ目の条件で外れる）
- こうした組しか無い計画で `lifts` が真になると、計画が続く間、観測ごとに耐久ステップの起動・計画のロック・計画の読み直しが 1 回ずつ無駄に増える
- `snapshot_of` が受ける `view` は `read_view` で読んだ値で、`input_seqs`・`checked`・`default_after` を持つ。`lift_candidates` はそれと既に読んだ行だけで答えるので、DB の読み込みは増えない。計画全体の検査（`plan_errors`）も呼ばない
- 写しの候補は `Lift` を出すかの判断にだけ使い、手には渡さない。外すものは `write_lift` がロックの下で読み直して決める

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `Lift` と、オーガナイザーの `set` | レーンの `after` | `write_lift` が `lane.lock_plan` を取ってから読み直す | `set` が先に `after` を書いたレーンは、組が畳み込みで消えている（I38）ので候補にならない。`Lift` が先なら、`set` は外した後の状態を読む |
| `Lift` と、`write_order` | レーンの `after`・`default_after` | どちらも `lane.lock_plan` | 同じ組を外した後に同じ組を足し直すことは、重なりが戻れば起こりうる。そのときは重なりの知らせが開き直され、`write_order` が足す |
| 耐久ワークフローの再起動 | `RunState.lifted` | 写しは耐久の記録に残る。`Lift` は同じ入力で打ち直しても、外した組は組から消えており、断った組は `basis` が同じなら省かれる | 打ち直せる |

### ログと記録の出力

| 関数 | 出すもの | 書き先 | 出さないもの |
| --- | --- | --- | --- |
| `write_lift` | 外した組ごとの `lane_changed`（`rule: default_order_lifted`・`reason`）・`default_order_kept`（理由が変わった組だけ）・`default_order_checked`（外さなかった組があるとき 1 件） | 計画のステートマシン（進捗記録） | 計画の検査の全文。理由には当たった規則と組だけを載せる |
| `write_order` | `lane_changed`（`rule: default_order`・`ref`・`row`）・閉じるイベントの `rule` | 計画のステートマシン | ― |

外した `lane_changed` の `reason` は、「重なりの元が無くなったので、既定の順序で足した after {ref} を外した」に、`Lifted` の 3 つ目の別を添える。重なりが 1 つ以上残り、すべて一覧に当たる（マージで解ける）ときは「重なりがすべてマージで解くファイルの一覧に当たる」、2 つの行の触る場所の重なりが無くなったときは「触る場所の範囲が変わり、重なりが消えた」、どちらかの行が比較から外した行のときは「どちらかの行の作業がマージ済みで、重なりの比較から外れた」と添える。比較から外れた行の判定を先にする。外さなかった `default_order_kept` の `reason` は、設計書のとおり、当たった規則と組を添える。当たった規則と組は、新しく出た誤りの文（`plan_errors` が返す文）を、辞書順の先頭 1 件だけ載せる。複数あっても読み手に必要なのは「何が当たったか」の例なので、長くしない。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `lift_decide` | `run_order._adds_errors`（`after` を差し替えて検査する） | `run_order.py` を読んだ | 検査の仕方（`after` の並びから `ref` を 1 件除いた `PlanView` を作って `plan_errors` に前後の鎖を作り直させる）は同じ。`_adds_errors` は 1 件の追加を、変更前の検査を毎回取り直して調べるので、変更前の検査を 1 回だけ取る `lift_decide` には使わず、同じ作り方で別に書く |
| `lift_candidates` | `rules.after_met`・`rules.row_scope`・`rules.touches_unsettled`・`rules.recorded_design_stale`（新設。`row_scope` が使う設計の記録を、現在の設計 PR と突き合わせる）・`rules.touches_meet` | `grep -n "def " rules.py` | 使う。新しく書く比べ方は無い |
| `write_lift` | `write_order` の「ロック・読み直し・追記」の形 | `run_order.py` | 同じ形で書く（共通にできる部分は 3 行で、関数にするほどではない） |
| `lift_order`・`_lifts`・`_after_lift` | `order_overlap`・`_orders`・`_after_order` | `run.py`・`run_decide.py` | 同じ形で足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `lift_candidates` | 元の重なりが一覧に入る・相手の触るファイルから消えた組が候補になる。辞書順に並ぶ | 参照先の行が完了か中止なら、同じレーンに別の行が残っていても候補にならない。設計の記録を待つ行（設計 PR を作り直した直後の行を含む）を含む組は保留。設計の値を使わない行は計画に書いた値で候補になる。別のリポジトリのレーンの組は、重なりが消えたときだけ候補になる | `default_after` が無い計画は空 |
| `lift_decide` | 外しても新しい誤りが出なければ外す | 同じ鎖を支える 2 つの待ちを両方外すと I13 に当たるとき、辞書順で先の組だけが外れる。同じ辺を作る別の参照が残る組は外せる。入力の変更で別の経路が消え、外す前から同じ I13 の誤りが出るようになった組も、新しい誤りが無ければ外す | 新しい誤りが出る組は外さず理由つきで返す。候補が無いときは `plan_errors` を呼ばない |
| `write_lift` | 外すと `lane_changed`（`default_order_lifted`）が書かれ、組が消える | 断った組だけが残り、`basis` が同じ観測では何も増えない。`touches_released` だけを書くと判定し直す。観測の後で `set` が同じレーンの `after` を書いた計画では外さない | 計画が動いていなければ `None` |
| `_lifts`・`_after_lift` | 観測の後に 1 回だけ `Lift` が出る | 外したときは読み直す。観測を打つと再び出る | 値が `None` なら読み直す |
| `snapshot_of` の `lifts` | 外す候補がある計画で真 | 足した組の参照先がすべて完了か中止になった後も計画が動き続けるとき、`lifts` は偽で、観測の後に `Lift` が出ない。組の記録が残っていても同じ。`Lift` が組を断って `default_order_checked` を書いた後、判定の入力が変わらない次の観測では `lifts` が偽で、`Lift` が出ない。入力が変わる（`touches_released` を書くなど）と再び真になる | ― |
