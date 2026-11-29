# #4295 #2037 の詳細設計: 触るファイルと関数での重なりの判定と、変えたファイルの知らせ

設計文書 [issue-4295-2037-design.md](./issue-4295-2037-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。データの形・知らせの組の規則・設計の読み方の表は設計文書が持ち、ここでは指すだけにする。

- 不変条件の番号 `I1`〜`I9` と「決定」は、設計文書の番号である
- 「版」は、設計 PR がマージされたコミットを指す（リリースの版数ではない）
- 受け入れ条件は `#4295-1` のように「課題-番号」で書く
- パスは、断りが無ければ `plugins/ndf/` からの相対である。地図の表だけはリポジトリの根からの相対で書く

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
plugins/ndf/
├── src/ndf/
│   ├── ci_cli.py
│   ├── core/            design_results.py*  durable.py  plan/queue_decide.py  route/__init__.py
│   ├── contracts/       limits.py
│   ├── domains/         materials/collect.py
│   └── progress/        run.py  definition.py  stages.py  invoke.py
│       ├── lane/        types.py  fold.py  rules.py  __init__.py  machine.py  launch.py
│       └── plan/        __init__.py  run.py  run_decide.py  touches.py*  touches_decide.py*
├── contracts/
│   ├── workflow/        progress.json  ndf.schema.json  parallel-plan.schema.json
│   │   └── stages/      document-review.json  implement.json
│   ├── schemas/         limits.schema.json  internal/stage-snapshot.schema.json
│   ├── limits/          parallel-run.touches.json*
│   └── templates/       impl.json  params.json  parts/steps.json
├── skills/              design/ development-workflow/ issue-plan-strategy/ の references
└── tests/
```

依存の向き: `core/design_results.py` と `core/plan/queue_decide.py` は `progress` と `domains` を読まない。`progress` と `domains/materials` がこの 2 つを読む。`progress/lane` は `progress/plan` を読まず、`progress/plan/touches.py` が `lane`・`touches_decide`・`design_results` を読む。`touches_decide.py` は `lane` の型と `rules` だけを読み、DB とプロセスを読まない。どの向きにも循環は無い。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/core/design_results.py` | 新設 | 版の中の設計の文書から、課題の並びの触る範囲を求める | `core/issue_docs`、`core/plan/inputs_decide`、`core/plan/queue_decide`、`adapters/git`、markdown-it | `Entry`・`Source`・`Scope`・`Docs`・`GitDocs`・`DocsUnreadable` | 新設: `section_tables`・`result_entry`・`design_rows`・`design_files`・`map_paths`・`scope_of`・`merge_commit` |
| `plugins/ndf/src/ndf/domains/materials/collect.py` | 変更 | 設計の結果の読み取りを `design_results` へ任せる | `core/design_results` | モジュール | 削除: `design_rows`・`design_files`・`DESIGN_FILE`。変更: `gather` の呼び先 |
| `plugins/ndf/src/ndf/core/plan/queue_decide.py` | 変更 | `<パス>::<名前>` を分けて重なりを決める | — | モジュール | 新設: `split_symbol`。変更: `contains` |
| `plugins/ndf/src/ndf/core/route/__init__.py` | 変更 | 実装のプランの `touches` を設計の結果から補う | `core/design_results` | モジュール | 新設: `design_touches`。変更: `launch_values`・`needed`・`render`・`_one_template_errors` |
| `plugins/ndf/contracts/templates/impl.json` | 変更 | プランに `touches` を差し込む | `params.json` | テンプレート | — |
| `plugins/ndf/contracts/templates/params.json` | 変更 | 差し込み `touches`・`design_pr` を定義する | — | 設定 | — |
| `plugins/ndf/contracts/templates/parts/steps.json` | 変更 | 共有のステップ `merge` の `run` に記録のファイルを渡し、`probe` を `ndf ci merged` にする | — | 共有のステップ | — |
| `plugins/ndf/src/ndf/ci_cli.py` | 変更 | `merge` がマージを頼む前に対象の PR を記録し、成功の結果に `outputs.pr` を載せる。打ち直しの確かめ `merged` を足す | `adapters/github`、`adapters/git` | モジュール | 新設: `_merged`・`_write_record`。変更: `_merge`・`_parser` |
| `plugins/ndf/src/ndf/core/plan/assemble_decide.py` | 変更 | 打ち直しをまたいで引き継ぐマージの記録のキーを決める | — | モジュール | 新設: `merge_key_for` |
| `plugins/ndf/src/ndf/core/plan/runner.py` | 変更 | `run.json` にマージの記録のキーと、前の版で始めた回の印を書く | `assemble_decide` | モジュール | 変更: `prepare`・`_record_run` |
| `plugins/ndf/src/ndf/adapters/github.py` | 変更 | マージ先が記録と違えばマージを頼まない。前の版の回の確かめで、フォークを除いた head のブランチの PR を読む | — | `GitHub`・`HeadPulls` | 新設: `head_pulls`。変更: `merge`・`merge_as_admin`・`_merge_with`・`_preflight` |
| `plugins/ndf/src/ndf/progress/invoke.py` | 変更 | 差し込み `design_pr` の出所の説明を足す | `core/route` | モジュール | 変更なし（モジュールの説明だけ） |
| `plugins/ndf/contracts/workflow/stages/implement.json` | 変更 | 工程「実装」が文脈の `design_pr` を受ける | — | 定義 | — |
| `plugins/ndf/contracts/workflow/stages/document-review.json` | 変更 | 出力 `design_pr` を宣言し、`docs-merge` の出力の名前を付け替える | — | 定義 | — |
| `plugins/ndf/contracts/workflow/ndf.schema.json` | 変更 | ステップの `metadata.ndf` に `outputs_as` を足す | — | スキーマ | — |
| `plugins/ndf/contracts/schemas/internal/stage-snapshot.schema.json` | 変更 | 定義のスナップショットのステップに `outputs_as` を足す | — | スキーマ | — |
| `plugins/ndf/src/ndf/progress/stages.py` | 変更 | ステップの定義が `outputs_as` を持つ | — | `StepDef` | — |
| `plugins/ndf/src/ndf/progress/definition.py` | 変更 | `outputs_as` を読み、付け替え先を確かめる | `stages` | モジュール | 新設: `_outputs_as_errors`・`modes_with_stage`。変更: `_step_def`・`check_contracts` |
| `plugins/ndf/src/ndf/progress/run.py` | 変更 | 工程の出力の名前を付け替えてから残す | `stages` | モジュール | 変更: `_stage_output` |
| `plugins/ndf/contracts/workflow/progress.json` | 変更 | 事象 `touches_found`・`touches_compared`・`touches_retry` を足し、`plan_completed` に任意の `unverified` を足す | — | 設定 | — |
| `plugins/ndf/src/ndf/progress/lane/types.py` | 変更 | 行の触る場所と比較の状態の型を持つ | — | `LaneSpec`・`PlanView`・`LaneRow`・`RowTouches`・`ScopeChange`・`DEFAULT_MODE` | 新設: `mode_of` |
| `plugins/ndf/src/ndf/progress/lane/fold.py` | 変更 | 新しい事象を畳み込む | `types` | モジュール | 新設: `_fold_touches`。変更: `_spec`・`_fold_plan_event`・`fold_plan`・`_row_from` |
| `plugins/ndf/src/ndf/progress/lane/rules.py` | 変更 | I13 を行の単位で判定し、重なりの組と待ちを求める | `types`、`core/plan/queue_decide` | モジュール | 新設: `designing`・`row_scope`・`covers`・`overlap_pairs`・`ordered_since`・`touches_wait`。変更: `_touch_hits`・`_touch_errors`・`plan_complete` |
| `plugins/ndf/src/ndf/progress/lane/__init__.py` | 変更 | 工程 `document-review` を持つモードの名前を `PlanView` に載せる | `progress/definition` | モジュール | 変更: `read_plan` |
| `plugins/ndf/src/ndf/progress/lane/machine.py` | 変更 | マシンのほかの計画の畳み込みを返す | `lane` | モジュール | 新設: `other_views` |
| `plugins/ndf/src/ndf/progress/lane/launch.py` | 変更 | `DEFAULT_MODE` を `types` から読む | `types` | モジュール | — |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | レーンの印を記録し、観測の事象を書く | `lane` | モジュール | 新設: `record_touches`。変更: `lane_payload`・`complete_plan` |
| `plugins/ndf/src/ndf/progress/plan/touches.py` | 新設 | GitHub とステートマシンを読み、観測の 1 周を行う | `lane`、`touches_decide`、`core/design_results` | `Memory`・`ApiDocs`・`FetchError` | 新設: `observe_cycle`・`gh_api`・`record_designs`・`record_diffs`・`compare` |
| `plugins/ndf/src/ndf/progress/plan/touches_decide.py` | 新設 | 観測の判断（振り分け・取得の順・最後の観測・知らせ）を持つ | `lane` の型と `rules` | `Pull`・`Pending`・`Notices` | 新設: `assign`・`pick`・`is_final`・`counted`・`notices` |
| `plugins/ndf/src/ndf/progress/plan/run.py` | 変更 | 観測の 1 周を耐久ステップで呼ぶ | `plan/touches` | モジュール | 新設: `observe_touches`。変更: `policy`・`spec_of`・`snapshot_of`・`observe`・`complete`・`_perform`・`lanes_workflow` |
| `plugins/ndf/src/ndf/progress/plan/run_decide.py` | 変更 | 読み直しの何回かに 1 回、観測の手を返す | — | `Touches`・`Policy`・`RunState` | 変更: `decide` |
| `plugins/ndf/src/ndf/core/durable.py` | 変更 | `FORMAT_SOURCE_HASH` を書き直す | — | 定数 | — |
| `plugins/ndf/contracts/limits/parallel-run.touches.json` | 新設 | 観測の間隔・取得の上限・一覧のページの上限・1 周の時間の上限・失敗の上限・時計のずれの幅を持つ | — | 設定 | — |
| `plugins/ndf/contracts/schemas/limits.schema.json` | 変更 | 上限の項目 `fetches`・`pages`・`seconds`・`skew` を足す | — | スキーマ | — |
| `plugins/ndf/src/ndf/contracts/limits.py` | 変更 | `Policy` に `fetches`・`pages`・`seconds`・`skew` を足す | — | `Policy` | — |
| `plugins/ndf/contracts/workflow/parallel-plan.schema.json` | 変更 | レーンの任意の真偽値 `touches_from_design` を足す | — | スキーマ | — |
| `plugins/ndf/skills/design/references/design-template.md` | 変更 | 触るファイルのセルの `<パス>::<名前>` を書く | — | 手順書 | — |
| `plugins/ndf/skills/development-workflow/references/agent-layers.md` | 変更 | 単発の経路の `--set design_pr=` と `touches` の補いを書く | — | 手順書 | — |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 変更 | `touches_overlap` の扱いを知らせの表に足す | — | 手順書 | — |
| `plugins/ndf/skills/development-workflow/references/parallel-checks.md` | 変更 | I13 が行の触る場所を比べることを書く | — | 手順書 | — |
| `plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md` | 変更 | `touches_from_design` と `after` の書き方を書く | — | 手順書 | — |
| `plugins/ndf/tests/core/test_design_results.py` | 新設 | 設計の読み方を縛る | — | テスト | — |
| `plugins/ndf/tests/core/plan/test_queue.py` | 変更 | I5 を縛る | — | テスト | — |
| `plugins/ndf/tests/adapters/test_ci_cli.py` | 変更 | `merge` の記録と成功の結果の `outputs.pr`、`merged` の結果の分け方を縛る | — | テスト | — |
| `plugins/ndf/tests/core/plan/test_runner.py` | 変更 | `run.json` の印の付け方と引き継ぎを縛る | — | テスト | — |
| `plugins/ndf/tests/route/test_templates.py` | 変更 | `touches` の補いと省略、`--set design_pr=` で組めること、共有のステップ `merge` の引数を縛る | — | テスト | — |
| `plugins/ndf/tests/progress/test_invoke_template_values.py` | 変更 | 工程の経路の `touches` を縛る | — | テスト | — |
| `plugins/ndf/tests/domains/materials/test_materials_cli.py` | 変更 | 読み手を移した後も材料が同じことを縛る | — | テスト | — |
| `plugins/ndf/tests/progress/test_lane.py` | 変更 | I1・I2・I13・I8 を縛る | — | テスト | — |
| `plugins/ndf/tests/progress/test_lane_machine.py` | 変更 | ほかの計画の読み出しを縛る | — | テスト | — |
| `plugins/ndf/tests/progress/test_plan_run.py` | 変更 | 観測の手を返す回数と完了の待ちを縛る | — | テスト | — |
| `plugins/ndf/tests/progress/test_plan_touches.py` | 新設 | 観測の 1 周（I3・I4・I6・I7・I9）を縛る | — | テスト | — |
| `plugins/ndf/tests/progress/test_run.py` | 変更 | 出力の付け替えを縛る | — | テスト | — |
| `plugins/ndf/tests/progress/test_definition.py` | 変更 | `outputs_as` の検査を縛る | — | テスト | — |

## 設計の結果の読み手

満たす決定: 決定 1・2・9、受け入れ条件 #4295-1・#4295-4・#2037-5

読み方の手順と、課題の記載の扱いの表は、設計文書の「設計の結果の読み方」にある。`scope_of` はその手順 2〜5 を行う。手順 1（設計 PR と版）は `merge_commit` が行う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `section_tables` | `core/design_results.py` | 新設 | `(text: str, title: str) -> list[Table]` | 見出し `title` のセクションの表を返す（`collect` の `_section_tables` を移す） |
| `result_entry` | 同上 | 新設 | `(text: str, number: int) -> Optional[Entry]` | 「設計の結果」の表の課題の記載を返す。記載が無ければ `None` |
| `design_rows` | 同上 | 新設 | `(text: str, number: int) -> list[str]` | 記載の触るファイルのパス（`::` より前の部分。同じパスは 1 つにまとめる） |
| `design_files` | 同上 | 新設 | `(root: Path, number: int, files: Iterable[str]) -> list[tuple[str, list[str]]]` | 手元の設計の文書ごとの触るファイル（材料の収集用） |
| `map_paths` | 同上 | 新設 | `(text: str) -> Optional[list[str]]` | 詳細設計の地図の表の「パス」の列の値。読めなければ `None` |
| `scope_of` | 同上 | 新設 | `(issues: Sequence[int], docs: Docs) -> Scope` | 課題の並びの触る範囲を決める |
| `merge_commit` | 同上 | 新設 | `(cwd: Path, number: int, repo: Optional[str] = None) -> Optional[str]` | 設計 PR のマージのコミット。マージ済みでなければ `None` |

- `result_entry`
  - 同じ課題の記載が 2 行以上あれば、扱いが同じなら触るファイルの和を取る。扱いが違えば `None` ではなく扱いを空文字にして返し、`scope_of` が読めなかったとする
  - 触るファイルのセルは、括弧の注記（全角の `（…）` と半角の `(…)`。入れ子は扱わない）を除いてから `files_cell`（`core/plan/inputs_decide`）で読み、`<パス>::<名前>` のまま返す。注記の開き括弧は、コードスパン（バッククォートで囲んだ範囲）の外にあるものだけを認める。コードスパンの中の括弧はパスの一部である。たとえば `` `app/(admin)/page.tsx`（`b.py` を参照） `` は、コードスパンの中の `(admin)` を残し、外の `（…）` だけを除いて `app/(admin)/page.tsx` を返す。セル全体から先に括弧を除くと、別のパスに変わるためである。設計テンプレート（`design-template.md` の触るファイルの列の決まり）が、括弧の中のパスを触るファイルに入れないと定めているためである。`files_cell` そのものは変えない（プランの入力の確かめが、注記の中のリンクで止める今の振る舞いを保つ）
  - これまで材料の収集（`collect.py` の `design_files`）は、注記を除かずに `files_cell` で読んでいた。読み手を移した後は、材料の収集も注記の中のパスを拾わなくなる。注記の中のパスが材料の存在の確かめから外れるのは、テンプレートどおりの振る舞いに揃う変更で、`test_materials_cli.py` に 1 件足して縛る
- `design_files`
  - 名前の番号は `issue_docs.design_issues` で突き合わせる。`issue-4295-2037-design.md` はどちらの番号でも拾う
- `map_paths`
  - `## 地図` の中で、見出しの行に「パス」を持つ最初の表を読む
  - 表が無い、列が無い、バッククォートの値が 1 つも無い行がある、のどれかで `None`。一部だけを返すと、地図だけに載ったファイルが落ちるためである
- `scope_of`
  - 地図のパスは、同じ文書の設計の結果の表のどの記載の触るファイル（`::` より前）にも無いものだけを足す。比べる前に、両方の値を `queue_decide._norm` でそろえる（キューの `contains` と同じ正規化）。表の記載は `section_tables` で、単位の課題でない記載も含めて読む
  - 事後条件: `files` が `None` なら `reason` が空でない。すべての課題が `閉じる` なら `files` は `()`（`None` ではない）
  - `sources` は読んだ文書ごとに `path`・`role`（`design`・`detail`）・`issues`。`repo` と `commit` は呼び手が足す
  - 副作用: 無し（読み出しは `docs` が行う）
- `merge_commit`
  - 副作用: `gh pr view <番号> [--repo <repo>] --json state,mergeCommit` を `cwd` で打つ

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `merge_commit` | GitHub を読めない | `gh` の非 0 終了、出力が JSON でない | `merge_commit` | `DocsUnreadable` を投げる | 呼び手が扱う | 再実行できる |
| `scope_of` | 一覧か本文を取得できない | `docs` の失敗 | `docs` | `DocsUnreadable` をそのまま通す | 呼び手が扱う | 再実行できる |
| `scope_of` | 必要な記載が無い | 候補が無い・2 つ以上、記載が無い、空のセル、地図を読めない | `scope_of` | 呼び出し元へ返す（`files=None` と理由） | 理由は `touches_found` の `reason` か、プランを組むときの警告 | 同じ版からは同じ結果 |
| `design_files` | 手元の文書を読めない | `OSError`・`UnicodeDecodeError` | `design_files` | その文書を飛ばす（今と同じ） | 無し | 再実行できる |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Entry(action, merged_into, files)` | 型 | `core/design_results.py` | — |
| `Source(path, role, issues)` | 型 | 同上 | — |
| `Scope(files, sources, reason)` | 型。`files` は `Optional[tuple[str, ...]]` | 同上 | — |
| `Docs` | Protocol。`names() -> list[str]`（`issues/` の下のパス）と `text(path) -> str` | 同上 | — |
| `GitDocs(location, commit, remote)` | `Docs` の実装。`git ls-tree --name-only <commit> issues/` と `git show <commit>:<パス>`。コミットが手元に無ければ `git fetch <remote> <commit>` を 1 回打つ | 同上 | — |
| 扱いの語（`実装する`・`マージする`・`閉じる`） | 定数 | 同上 | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `section_tables`・`design_rows`・`design_files` | `domains/materials/collect.py` の同じ働きの関数 | `grep -rn "design_rows\|design_files" src tests` | 移して使う（呼び手は `collect.gather` とテスト 1 件） |
| `result_entry` | `core/plan/inputs_decide.files_cell` | 定義を読んだ | セルの読み取りに使う |
| `map_paths` | `core/plan/inputs_decide.files_cell`、`adapters/markdown` | 両モジュールの関数の一覧を読んだ | `files_cell` を使う。`adapters/markdown` は表の中身を返さないので使えない |
| `scope_of` | `core/issue_docs.design_issues` | `grep -rn issue_docs src` | 名前の番号の突き合わせに使う |
| `merge_commit` | `adapters/github.GitHub.pull` | `Pull` の定義を読んだ | 使わない。設計文書が `gh pr view --repo` で読むと定める。リポジトリは呼び手が宣言済みのリモートから解いて渡す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `result_entry` | `::` 付きと無しのセル。`` `a.py`（`b.py` を参照） `` は `a.py` だけ | `#78` は 7 と 8 に当たらない。半角の括弧の注記も除く。`` `app/(admin)/page.tsx` (`b.py` を参照) `` は、コードスパンの中の括弧を残して `app/(admin)/page.tsx` だけ | 記載が無ければ `None` |
| `design_files` | 複数の番号の名前を拾う | 戻り値に `::` が残らない。括弧の注記の中のパスを拾わない | 読めない文書を飛ばす |
| `map_paths` | 「（新設）」付きの行 | 「パス」の列が先頭でない表 | 表が無い、値の無い行で `None` |
| `scope_of` | 詳細設計ありは和、無しは結果の表だけ。地図にパスがあっても、表の `a.py::f` はそのまま残り `a.py` は足されない。表に無い地図のパスは足される。別の課題の記載にだけあるパスは足されない。地図の `a.py` と表の `./a.py::f` は同じパスとみなし、`a.py` を足さない | すべて `閉じる` で `()`。`マージする` は統合先 | 候補 0 と 2、空のセル、地図を読めない、`DocsUnreadable` |
| `merge_commit` | マージ済みでコミット | 開いた PR で `None` | `gh` の失敗で `DocsUnreadable` |

## 触る範囲の判定

満たす決定: 決定 8・9、受け入れ条件 #2037-2〜#2037-4・#2037-6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `split_symbol` | `core/plan/queue_decide.py` | 新設 | `(value: str) -> tuple[str, Optional[str]]` | 値を最初の `::` でパスと名前に分ける。名前が無いか空なら `None` |
| `contains` | 同上 | 変更 | `(a: str, b: str) -> bool` | 不変条件 I5 で 2 つの値が重なるかを返す |

- `contains` は、これまで値全体を `_norm` で正規化して比べていた。この設計では、先に `split_symbol` で名前を切り離し、残ったパスにこれまでの `declares_dir` と `_norm` を当てる。そのため、`./src/a.py` と `src/a.py` は、これまでどおり同じファイルとして重なる。判定は次の順に行う
  1. どちらかのパスが `declares_dir` に当たる（`/` で終わるか、根そのもの。ファイルシステムは見ない）なら偽
  2. 2 つのパスを `_norm` でそろえた値が違えば偽
  3. どちらかに名前が無ければ真
  4. 両方に名前があれば、等しいか、一方がもう一方の `<名前>.` で始まるときだけ真
- `shared_hits`・`overlaps`・`waves`・`_norm`・`declares_dir` は変えない

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `split_symbol` | `str.partition` | — | 標準の関数を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `split_symbol` | `a.py::C.m` | `a.py::` は名前なし | — |
| `contains` | `a.py::f` と `a.py::g` は偽 | `a.py::C` と `a.py::C.m` は真、`a.py::C` と `a.py::Cx` は偽。`./src/a.py` と `src/a.py` は真、`./src/a.py::f` と `src/a.py::f` は真、`./src/a.py::f` と `src/a.py::g` は偽 | `tests/` はどれとも偽 |

## 実装のプランの補い

満たす決定: 決定 10、受け入れ条件 #2037-1・#2037-5

差し込み `touches` は「値があるときだけプランのキーになる」。値が無ければ `render` がプランから `touches` のキーを外すので、プランはすべてと重なる。

- `impl.json` のプランに `"touches": ["{{touches}}"]` を足し、`params` に `touches`・`design_pr` を足す
- `params.json` に `touches`（`list: true`、既定なし）と `design_pr`（文字列、既定なし）を足す
- 工程の経路は、`implement.json` の `metadata.ndf.optional_inputs` に `design_pr` を足して文脈から受ける。`template_values` は、入力のうちテンプレートの `params` にある値を写すので、追加の読み出しは要らない。`design_pr` は無くてもよい値なので、足りない値の出所の表（`FILL_SOURCES`）には足さず、モジュールの説明に出所だけを書く
- 単発の経路は `--set design_pr=<番号>` で渡す。`design_pr` は 1 つの番号なので、`params.json` では文字列の差し込みにする。`--set` は文字列を、`--add` は並びを渡す（`core/route` の `_pairs`）。そのため、`--set` で渡した値は、今の `resolve` の型の検査（`_value_of`）をそのまま通る。`--add design_pr=<番号>` は、ほかの文字列の差し込みと同じく「文字列で渡す」の `RouteError` で断る。工程の経路の値も文字列で届く。文脈の番号は整数だが、`template_values` が `_param_value` で文字列に直すためである。`design_touches` は文字列だけを受ける

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `design_touches` | `core/route/__init__.py` | 新設 | `(values: Mapping[str, Value], issues: Sequence[int]) -> Optional[list[str]]` | 設計 PR のマージのコミットの文書から、単位の課題の触る範囲を返す。読めなければ `None` |
| `launch_values` | 同上 | 変更 | 変えない | テンプレートが `touches` を持ち値が無ければ、`design_touches` で補う |
| `needed` | 同上 | 変更 | 変えない | 値があるときだけの差し込み（`touches`）と、その元（`design_pr`）を、値が無ければ求めない |
| `render` | 同上 | 変更 | 変えない | `touches` の値が無ければ、プランのキー `touches` を外してから埋める |
| `_one_template_errors` | 同上 | 変更 | 変えない | `design_pr` を `touches` の元として「使う差し込み」に数える |

- `design_touches`
  - 事前条件: `values` の `repo` は、クローンの作業場所のパスである。`derived`（`core/route` の値の補い。`repo_root(cwd)` で埋める）か工程の経路が埋めている。`<所有者>/<リポジトリ>` の形ではない
  - 単位の課題は、`acceptance` の `--issue` の値の並び。無ければ `issue`
  - `design_pr`・課題・`repo` のどれかが無ければ、何も読まずに `None`
  - リモートは 1 回だけ解き、同じ値を 2 か所に渡す。まず `remote = git.Git(Path(repo)).remote()` で、作業場所の宣言済みのリモート（`.ndf/worktree.json` の `remote`、無ければ既定）の名前を得る。次に `remote_repo(remote)` で、その URL から `<所有者>/<リポジトリ>` を得る。引数無しの `remote_repo()` は中で `remote()` を呼び直すので使わない。観測側と同じく、`gh` が独自に持つ既定のリポジトリ（`gh repo set-default`）には頼らない。読めなければ（`GitError`）`None`
  - 版は `merge_commit(cwd=Path(repo), number=design_pr, repo=<得た名前>)` で読み、`--repo` に名前を渡す。文書は `GitDocs(location=Path(repo), commit, remote)` で読み、`remote` には上で得た名前をそのまま渡す
  - 副作用: リモートを解く `git` 2 回（`remote()` の `git worktree list` と、`remote_repo` の `git remote get-url`）、`gh pr view --repo`、`git ls-tree`・`git show`（必要なら `git fetch`）。作業場所のファイルと HEAD は読まない
- `launch_values`: `--add touches=` で値があるときは補わない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `design_touches` | 設計を読めない | `DocsUnreadable`、`GitError`（リモートの名前を読めない場合を含む）、`merge_commit` が `None`、`Scope.files` が `None` | `design_touches` | 既定値で続ける（`touches` を書かない） | 標準エラーに 1 行「touches を書かない: <理由>」。終了コードは変えない | プランを組み直せば読み直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `design_touches` | `launch_values` の `acceptance` の組み方、`design_results.scope_of` | 定義を読んだ | `scope_of` を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `design_touches` | 2 つの課題の和。`::` を残す。`gh pr view` に宣言済みのリモートの `--repo` が渡る | 工程の経路で文脈の整数の番号が文字列で届く | 1 つの課題だけ読めなくても `None`。リモートの URL が GitHub でなければ `None` |
| `render`（`ndf route render implement` を通す） | `--set design_pr=<番号>` で、`needed` が `design_pr` を返しても型の検査を通り、`touches` を持つプランを組める | — | `--add design_pr=<番号>` は「文字列で渡す」で断る |
| `render` | `touches` があればキーを持つ | 無ければキーが無い。空の並びはキーを持つ | — |
| `launch_values` | 工程の経路と単発の経路が同じ値 | `--add touches=` が勝つ | 手元の設計の文書を書き換えても値が同じ |

## 設計 PR の番号の記録と、工程の出力の付け替え

満たす決定: 決定 3・10、受け入れ条件 #4295-1

- `document-review.json`: 次の 2 つを書く。`metadata.ndf.outputs` には `design_pr` を書く。`docs-merge` のステップの `metadata.ndf` には `"outputs_as": {"pr": "design_pr"}` を書く。設計文書の `metadata.ndf.outputs_as` はこの位置を指す
- `ndf.schema.json` の `$defs/step` に `outputs_as`（文字列から文字列への対応）を足す
- `stages.StepDef` に `outputs_as: Mapping[str, str] = field(default_factory=dict)` を足す。`stage-snapshot.schema.json` の `$defs/step` にも足す。前に作ったステートマシンのスナップショットはこの項目を持たないので、既定の空で読む
- マージした PR の番号は、`ndf ci merge`（`ci_cli._merge`）が返す。成功の結果は今も `items` にマージした番号を持つので、同じ番号を `outputs: {"pr": <番号>}` にも載せる。番号を引き直す呼び出しは足さない
- 打ち直しの確かめ（`probe`）は、このプランの実行がマージを頼んだ PR の番号だけを見る。これまでの `probe` は、ブランチの名前だけで `gh pr view` を打ち、そのブランチの PR がマージ済みかを見ていた。そのため、同じブランチやコミットから前に出してマージした PR を、今回のマージと取り違えうる。この設計では次のようにする
  - 記録は、実行キーではなく「マージの記録のキー」（`run.json` の `merge_key`）ごとに読み書きする。実行キー（`core/plan/runner.py` の `prepare` が選ぶ回のキー）は、同じマージを続ける打ち直しでも変わるためである。`assemble_decide.choose_run` は、プランの中身（`Plan.digest()` と差し込みの値）か開始点が前の回と違えば、新しい実行キーを選ぶ。そのため、次の 3 つの打ち直しでも実行キーが変わる。(1) 止まった結果の `next`（`runner._result_of`）が案内する `--from merge` を付けた打ち直し。(2) 工程の経路で、試行ごとの差し込み（`plan_attempt`）が変わった打ち直し。(3) 工程の経路で、版上げの後に `progress/invoke.py` の `plan_path` が今の版のテンプレートでプランを書き直した再開（`run` と `probe` が変わり、`Plan.digest()` が変わる）。実行キーで見分けると、この 3 つで記録を引き継げない
  - 保存先（実行のときの差し込み `{state_dir}`）はプランの実行ごとに 1 つとは限らない。`ndf plan next --fresh` は、同じ保存先のまま新しい実行キーを選ぶ。保存先の記録を無条件に引き継ぐと、前の回がマージした PR を今の回のマージとして返してしまう。そこで、`--fresh` で明示的に新しく始めた回と、前の回が成功で終わった後に新しい実行キーで始めた回だけ、マージの記録のキーを新しくする
  - 「前の回が成功で終わった」は、耐久の記録が退避されたか（`runner._finished`）では決めない。SQLite では、`ndf ci merge` が止まった結果（`stopped`）を返しても、`plan_workflow` はその結果を戻り値にして正常に終わり、`durable.session` が回の DB を `retired/` へ移す。そのため `_finished` は、マージを頼んだ後に止まった回でも真になる。これを使うと、止まった結果の `next` が案内する `--from merge` の打ち直しや、`plan_attempt` が変わった工程の打ち直しで、表の 2 行目が新しい `merge_key` を選ぶ。すると、元の PR がすでに取り込まれていれば工程が止まり、同じブランチに別の開いた PR があればそれを選んでしまう。PostgreSQL では回を退避しないので、同じ打ち直しでも記録を引き継ぐ。保存先によって振る舞いが変わらないように、業務上の結果で決める
  - 業務上の結果は、前の回の結果のバックアップ（`runner.stored_result(sdir, <前の回のキーの名前>)`。`_finish` が回の終わりに `results/<キーの名前>.json` へ書く）の `status` で見る。`status` が `ok` の回だけを「成功で終わった」とする。止まった回（`stopped`）、承認の回答を待つ回（`_finish` を通らないのでバックアップが無い）、バックアップの無い回は、成功で終わっていないとする。結果のバックアップは今の版も前の版も書くので、前の版で終えた回も同じに読める
  - `runner.prepare` は、`run.json` を書く回ごとに、マージの記録のキーを次の表で決める。決めるのに使う値は、前の `run.json`、`fresh`、前の回の結果のバックアップの `status` である。前の `run.json` と `fresh` は、`prepare` が `choose_run` を呼ぶときに既に読んでいる。結果のバックアップの読み出し（ファイル 1 つ）だけが増え、プロセスの起動と API の呼び出しは増えない。`runner._record_run` は、決めた値を `run.json` の `merge_key` と `legacy_merge` に書く。表は上から順に当てる。前の回が終わっていても、`choose_run` が同じ実行キーを選んだ回（head が前の回の head と同じ）は 1 行目に当たる

| 今の回の実行キーの決まり方 | `merge_key` | `legacy_merge` |
| --- | --- | --- |
| 前の `run.json` と同じ実行キーで続ける | 前の `run.json` の値。前の値が無ければ（前の版が書いた `run.json`）今の実行キー | 前の値。前の `merge_key` が無ければ真 |
| 上の行に当たらず、次のいずれかを満たす。`--fresh` を指定した、前の `run.json` が無い、前の回の結果のバックアップの `status` が `ok` | 今の実行キー | 偽 |
| 前の回が成功で終わっておらず（止まった・承認を待っている・バックアップが無い）、中身か開始点が違うので新しい実行キーを選んだ（上の (1)〜(3) の打ち直し） | 前の `run.json` の値。前の値が無ければ今の実行キー | 前の値。前の `merge_key` が無ければ真 |

  - 表の 2 行目で、前の回が成功で終わった場合を新しいキーにするのは、マージを済ませて終わった回の後に、同じブランチから出し直した PR を、前の回の記録で済んだとしないためである。前の回が成功で終わっていない打ち直しは、退避されたかに依らず、同じマージ操作の続きとして記録を引き継ぐ。マージの後のステップで止まった回も記録を引き継ぐので、打ち直すと `probe` が記録の PR をマージ済みと見て先へ進む
  - `legacy_merge` が真の回は、記録を書く前の版で始めた回である。前の版の `run.json` は `merge_key` を持たないので、それで見分ける。版上げの再開で実行キーが変わっても、上の表の 1 行目と 3 行目で `legacy_merge` が引き継がれる。ステップのログ（`steps/merge.log`）は判定に使わない。ログのファイルは、子が標準エラーを出したときに `_keep_stderr` が書くだけで、マージの後に中断した回にあるとは限らないためである
  - `ndf ci merge` と `ndf ci merged` は、`--run {state_dir}/run.json` でこのファイルを受け、`merge_key` と `legacy_merge` を読む。以下、記録の `key` が今の回の `merge_key` と同じ記録を「今の回の記録」と呼ぶ
  - `ndf ci merge` は、マージを頼む直前に、対象の PR を記録のファイルへ書く。中身は `{"key": <merge_key>, "repo": <所有者>/<リポジトリ>, "pr": <番号>, "base": <マージ先のブランチ>}` で、一時ファイルへ書いてから置き換える。`base` は、対象に選んだときに読んだ PR のマージ先（`Pull.base_ref`）である。置き場は保存先の `merge-target.json` である。パスはテンプレートが決め、AI には選ばせない。記録の `key` が今の回の `merge_key` と違えば、記録は無いものとして扱い、今の回の記録で上書きする
  - 今の回の記録が無い実行では、PR の選び方は今のまま変えない（head のブランチの開いた PR を、作業場所の HEAD を添えてマージする）。最初に選ぶ PR のマージ先が正しいかの確かめは、この設計の範囲の外で扱う（ https://github.com/devbasex/ai-plugins/issues/4809 ）。この設計は、選んだ後にマージ先が変わらないことだけを確かめる（下の 2 つ）
  - 今の回の記録がある実行（マージを頼んだ後の打ち直し）では、`ndf ci merge` は記録の PR だけを扱い、開いた PR を選び直さない。記録の PR を読んで、次のとおりにする。マージ先が記録の `base` と違えば、マージを頼まずに止まった結果（種類 `precondition`。理由に記録のマージ先と今のマージ先）を返す。マージ先が同じでマージ済みなら、マージを頼まずに記録の番号を持つ成功の結果を返す。これは `GitHub._preflight` の今の扱い（マージ済みなら成功）と同じで、`probe` が開いていると見た後にマージキューが取り込んだ場合も成功になる。マージされずに閉じていれば、止まった結果（種類 `precondition`）を返す。開いていれば、記録の PR をマージする。同じブランチに、同じコミットから別のマージ先へ出した PR があっても、このプランの実行では扱わない。その PR は、マージ先を確かめて対象を決める新しいプランの実行で扱う
  - マージ先の確かめは、`GitHub.merge` に新しい引数 `expect_base`（省略可）を足して行う。`_merge_with` は今、要求の直前に読んだ PR の `base_ref` でマージの方式を選び、要求に添えるのは head の SHA だけである。そのため、PR の番号を記録しても、マージ先を変えられるとそのまま別のブランチへマージを頼む。`_preflight` は、`expect_base` があり、読んだ PR の `base_ref` と違えば、マージ済みかの判定より前に、要求を送らない断り（新しい種類 `base_changed`）を返す。`ci_cli._merge` はこの断りを止まった結果（種類 `precondition`）にする。記録の無い最初の実行でも、記録に書いたマージ先を `expect_base` に渡すので、選んでから要求までの間の変更も止まる
  - `_merge_with` は、`_preflight` の後にもう 1 回の照会を挟んでから要求を送る。マージ先で許された方式の照会（`allowed_merge_methods`）である。REST のマージ（`PUT /repos/{repo}/pulls/{number}/merge`）が 405 で断られると、`_enqueue` がキューの状態（`_MERGE_QUEUE_STATE`）を読んでから、キューへ入れる要求（GraphQL の `enqueuePullRequest`）を送る。今の `_enqueue` は、この照会で今のマージ先を読まず、最初に読んだ `pull.base_ref` でキューの有無を調べる。そのため、`_preflight` の後にマージ先を付け替えられると、付け替えた先のキューへ入れうる
  - そこで、`_merge_with` は `expect_base` を `_enqueue` にも渡す。`_enqueue` は、既存の照会 `_MERGE_QUEUE_STATE` で PR の今のマージ先（`pullRequest.baseRefName`）も読む。照会の回数は増えない。`expect_base` があり、読んだマージ先と違えば、キューへ入れる要求を送らずに `base_changed` の断りを返す。すでにキューに入っている（`isInMergeQueue`）場合も、待ちを返す前に同じ照合をする
  - マージ先を要求の中で固定できる API は無い。REST のマージが添えられるのは head の SHA（`sha`）だけで、`enqueuePullRequest` と管理者の迂回の `mergePullRequest` が添えられるのも head（`expectedHeadOid`）だけである。そのため、次の 2 つの間にマージ先を変えられる競合は残る。(1) REST と管理者の迂回: `_preflight` が PR を読んでから、`allowed_merge_methods` の照会を挟んでマージの要求を送るまで（2 回の要求の往復）。(2) キュー: `_MERGE_QUEUE_STATE` を読んでから `enqueuePullRequest` を送るまで（1 回の要求の往復）。どちらも、マージ先を変えられる権限を持つ人が、その数百ミリ秒の間を狙って付け替えた場合に限られる。キューへ入った後にマージ先を変えた場合に GitHub がキューから外すかは確かめていない（未確認: キューに入った PR のマージ先を変えたときの GitHub の扱い）。この設計では扱わず、残るリスクとする
  - 共有のステップ `merge`（`parts/steps.json`）の `run` を `ndf ci merge --branch {{branch}} --method {{merge_method}} --record {state_dir}/merge-target.json --run {state_dir}/run.json` にし、`probe` を `ndf ci merged --branch {{branch}} --record {state_dir}/merge-target.json --run {state_dir}/run.json` にする。どちらも新しいテンプレートの差し込みを使わないので、`merge` を使う 6 つのテンプレート（`check`・`close`・`design-merge`・`fix`・`merge`・`plan-to-spec`）の `params` は変えない。`merge.json` には `probe` を上書きする記述を置かない
- `ndf ci merged` は、記録と GitHub の状態から、次の表のとおりに結果を返す。止まった結果は、`core/plan/steps.py` の `_probe` が見分けられる形にする。`_probe` は次の 3 つで結果を読む。(1) 結果 JSON の `status` が `ok` なら済んでいた。(2) 結果 JSON が無く、終了コードが 1（区分 `failed`）なら、まだ済んでいない。(3) 結果 JSON の `status` が `stopped` なら、終了コードに依らず止まった結果。照会の失敗を (2) の形で返すと、`_probe` はマージへ戻るので、照会の失敗は必ず (3) の形で返す

| 状況 | 出力 | 終了コード | `_probe` の扱い |
| --- | --- | --- | --- |
| 今の回の記録があり、その PR のマージ先が記録の `base` と違う | 止まった結果の JSON（種類 `precondition`。理由に記録のマージ先と今のマージ先） | 3 | 止まった結果を返す。マージ済みでも済んだとしない |
| 今の回の記録の PR が、記録のマージ先へマージ済み | `items` と `outputs.pr` に記録の番号を持つ成功の結果 JSON | 0 | 済んでいたとする。同じブランチの開いた PR は見ない。`legacy_merge` が真でも、前の版の確かめは打たない |
| 今の回の記録の PR がまだ開いている | 無し | 1 | まだ済んでいないとして `run` へ進む。`run` は記録の PR だけを扱う |
| 今の回の記録の PR がマージされずに閉じた | 止まった結果の JSON（種類 `precondition`） | 3 | 止まった結果を返す。同じブランチの別の PR を選び直さない |
| 今の回の記録が無く（記録のファイルが無いか、記録の `key` が今の回の `merge_key` と違う）、`legacy_merge` が偽。今の回は、まだマージを頼んでいない | 無し | 1 | まだ済んでいないとして `run` へ進む。GitHub は呼ばない。`--fresh` で始めた回が、前の回の記録の PR を済んだとすることは無い |
| 今の回の記録が無く、`legacy_merge` が真（記録を書く前の版で始め、今の版ではまだマージを頼んでいない回）で、同じリポジトリの head のブランチに開いた PR がある | 無し | 1 | まだ済んでいないとして `run` へ進む。`run` は今のとおり開いた PR を選んでマージする |
| 今の回の記録が無く、`legacy_merge` が真で、開いた PR が無く、同じリポジトリの最も新しい PR がマージ済みで、その番号が「この回の PR」（下の「前の版の回の照合」）にある | その番号を `items` と `outputs.pr` に持つ成功の結果 JSON | 0 | 済んでいたとする。工程の出力に番号が載る |
| 今の回の記録が無く、`legacy_merge` が真で、開いた PR が無く、最も新しい PR がマージ済みだが、その番号が「この回の PR」に無いか、「この回の PR」が空 | 止まった結果の JSON（種類 `precondition`）。理由に、マージ済みの PR の番号、この回の PR の番号の並び、確かめる手順（その PR が今回の変更を取り込んだかを確かめ、取り込んでいれば工程を手で終える。取り込んでいなければ PR を出し直して打ち直す）を書く | 3 | 止まった結果を返す。番号を返さず、済んだとしない |
| 今の回の記録が無く、`legacy_merge` が真で、開いた PR が無く、最も新しい PR が無いか、マージされずに閉じている | 無し | 1 | まだ済んでいないとして `run` へ進む。`run` は開いた PR が無いので今のとおり止まる |
| GitHub の照会に失敗した（`GitHubError`） | 止まった結果の JSON（`ci_cli.main` が今の `merge` と同じく `result.stopped` で出す） | 区分の終了コード。待てば通る失敗（`infra_wait`）は 75、ほかは種類 `unknown` で 1 | 止まった結果を返す。マージへは戻らない。打ち直すと照会し直す |
| 記録のファイルか `run.json` を読めない、形が違う | 止まった結果の JSON（種類 `precondition`） | 3 | 止まった結果を返す |

- 表は上から順に当てる。今の回の記録があるかを、`legacy_merge` より先に見る。`legacy_merge` が真の回でも、今の版の `ndf ci merge` がマージを頼めば今の回の記録ができる。その後は記録の PR だけで判定し、同じブランチに別の開いた PR があっても未マージとはしない。`legacy_merge` が真の 4 行で照会するリポジトリと PR の読み方は、下の「前の版の回の照会先」と「前の版の回の読み方」で、「この回の PR」は「前の版の回の照合」で決める
- マージ済みかは記録の番号で `GitHub.pull` を読むので、PR の一覧の枠には依らない
- 前の版の回の読み方: 既存の 2 つの関数は使わない。`GitHub.pulls_by_head` は、状態を問わない一覧から作成の新しい順に 5 件（`PULLS_PER_HEAD`）だけを返し、フォークの同名ブランチを除かず、ページも送らない。同名のフォークの PR が 5 件を占めると、フォークの PR をマージ済みと取り違えるか、同じリポジトリの PR を見落とす。`GitHub.open_pulls_of_head` はフォークを除いてページを送るが、開いた PR しか読まない。そこで、`GitHub` に新しい関数 `head_pulls(branch) -> HeadPulls` を足す。1 回の GraphQL の照会で、同じ `repository` の下の 2 つの一覧を読む。1 つは状態を問わない head のブランチの PR（作成の新しい順）、もう 1 つは開いた PR に絞った一覧で、どちらも 1 ページ 100 件（`PER_PAGE`）である。どちらの一覧からも、フォークの PR（`cross_repository`）を除く。同じリポジトリの PR が 1 件見つかった一覧と、最後のページまで読んだ一覧は、それ以上読まない。どちらかが残れば、残った一覧だけを次のページから同じ照会で読む。戻り値は、同じリポジトリの最も新しい PR（無ければ `None`）と、同じリポジトリの開いた PR があるかの 2 つである。ページは `github.list-pages`（50 ページ）まで送り、超えたら `open_pulls_of_head` と同じく `GitHubError` を投げる。この場合は表の「GitHub の照会に失敗した」の行に当たる
- 比べた案: `pulls_by_head` で状態を問わない一覧を読み、`open_pulls_of_head(branch, 1)` で開いた PR を読む。API の呼び出しは少なくとも 2 回で、`pulls_by_head` がフォークを除けないので上の取り違えが残る。採らない
- 前の版の回の照合: 前の版の確かめ（最も新しい PR がマージ済みで、開いた PR が無い）だけでは、その回のマージだと確定できない。前の版で今回の PR を作り直す前に止まった回でも、再利用したブランチに前回マージした PR があれば、その条件を満たすためである。そのまま番号を返すと、今回の変更を取り込んでいないドキュメントレビューが完了してしまう。そこで、保存先に残っている前の版の記録と照合する
  - 「この回の PR」は、保存先の `prs.json`（`records.recorded_prs`。プランのステップが結果の `items` に載せた PR の番号を、`run_step` が書き足す。前の版も書く）の番号から、同じ保存先の結果のバックアップ（`results/*.json`）のうち `status` が `ok` の回が `items` に載せた番号を除いたものである。成功で終わった前の回の PR は、その回でマージを済ませた PR なので、今の回のマージとしない
  - マージ済みの最も新しい PR の番号が「この回の PR」にあれば、この回のステップが作るか扱った PR なので、その番号を返す。無ければ、この回のマージだと確定できないので、番号を返さずに止まり、利用者に確かめを求める。プランのステップが PR を記録しない（「この回の PR」が空の）場合も、確定できないとして止まる
  - 費用は、保存先のファイルの読み出し（`prs.json` と `results/` の各ファイル）だけで、プロセスの起動と API の呼び出しは増えない。この照合は、前の版で始めた回の再開（版上げの直後だけ）で、開いた PR が無いときにだけ打つ
- 前の版の回の照会先: 記録が無いのでリポジトリを記録から読めない。そこで `ndf ci merge` と同じく、ステップの作業場所の宣言済みのリモート（`.ndf/worktree.json` の `remote`、無ければ既定）から求める。`Git(cwd).remote()` でリモートの名前を 1 回だけ解き、その名前を `remote_repo(name)` に渡して `<所有者>/<リポジトリ>` を得る。`gh` が独自に持つ既定のリポジトリや、宣言していない別のリモートは使わない。名前を読めなければ（`GitError`）、`ci_cli.main` が止まった結果（種類 `precondition`）を返す
- 記録はマージの記録のキーごとにある。`--fresh` で始めた回と、成功で終わった回の次の回は、新しいキーになる。そのため、同じブランチやコミットから前の回でマージした PR は、今の回の記録に無いので、済んだとされない。変更を revert した後に同じブランチとコミットで出し直すときは、新しい回（`--fresh` か新しい保存先）で扱うので、新しい PR がマージされるまで工程は完了しない。一方、終わっていない回の打ち直しは、開始点や中身が変わってもキーを引き継ぐので、マージを頼んだ後に応答を受け取れずに止まった回も、案内された `next` で記録の PR を確かめ直す。打ち直したときの結果は、1 回で打ったときと同じになる
- 工程の経路は、再開のたびに今の版のテンプレートでプランを組み直す（`progress/invoke.py` の `plan_path`）。そのため、前の版でマージした直後に止まった回も、新しい `probe` で再開される。このとき `Plan.digest()` が変わって実行キーは新しくなるが、前の回は成功で終わっていないので、マージの記録のキーの表の 3 行目で `legacy_merge` が真になる。`probe` の表の `legacy_merge` が真の 4 行は、その回を前の版の確かめと保存先の記録との照合で終えるためにある。同じブランチから前にマージした PR は、照合で「この回の PR」に無ければ済んだとせず、確かめを求めて止まる
- 費用は次のとおりである。これまでの `probe` は、毎回 `gh` を 1 回起動し、API を 1 回呼んでいた。表の「`gh` の起動」は、トークンの環境変数が無く、`github.token()` が `gh auth token` でトークンを得る認証のときだけ起きる。そのとき、CLI のバージョンの記録が無い環境では、`cli_floor.refuse_old` が先に `gh --version` を 1 回起動する

| 場面 | 起動するプロセス | API の呼び出し |
| --- | --- | --- |
| 今の回の記録が無く、`legacy_merge` が偽（回の最初の実行。ふつうの場合） | `ndf` 1 回 | 0 回 |
| 今の回の記録がある（マージを頼んだ後の打ち直し） | `ndf` 1 回。トークンを `gh` から得るときは `gh` 1 回（バージョンの記録が無ければ 2 回）を足す | 1 回（記録の PR の読み出し） |
| 今の回の記録が無く、`legacy_merge` が真（前の版で始めた回の再開。版上げの直後だけ） | 上の行と同じに、照会先を解く `git` 2 回（`git worktree list` と `git remote get-url`）を足す | ふつうは 1 回（`head_pulls` の 1 ページ目で、2 つの一覧のどちらにも同じリポジトリの PR が見つかるか、どちらも 1 ページに収まる）。フォークの PR が先頭の 100 件を占めるか、PR が 100 件を超えるときは、残った一覧の 1 ページごとに 1 回増え、最大 50 回（`github.list-pages`）。超えれば止まった結果 |

- 今の版で始めた回では、`ndf ci merged` は `git` を起動しない。リポジトリは記録から読み、HEAD は比べないためである。`run.json` の読み出しはファイル 1 つで、プロセスを起動しない。`ndf ci merge` の起動と API の呼び出しの回数は変わらず、`run.json` の読み出しと記録の書き込み（ファイル 1 つずつ）だけが増える
- 工程「Pull Request」も共有のステップ `merge` を使うので、その工程の結果にも `outputs.pr` が載る。値はその工程がマージしたスプリントの PR の番号で、文脈の `pr` と同じ番号である。このステップには `outputs_as` を付けないので、`design_pr` には入らない

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_write_record` | `ci_cli.py` | 新設 | `(path: Path, key: str, repo: str, number: int, base: str) -> None` | 記録のファイルを一時ファイル経由で書く |
| `_merge` | 同上 | 変更 | 変えない | `--record` と `--run` があれば、今の回の記録が無いときはマージを頼む直前に対象の PR とマージ先を記録し、あるときは記録の PR だけを扱う。どちらも記録のマージ先を `expect_base` に渡す。成功の結果に `outputs.pr` を載せる |
| `_merged` | 同上 | 新設 | `(args: argparse.Namespace) -> Optional[dict]` | 上の表の結果を返す。`--record` と `--run` のパスを受ける。まだ済んでいなければ `None`（`main` は何も出さず 1 で終える） |
| `merge`・`merge_as_admin`・`_merge_with` | `adapters/github.py` | 変更 | 引数 `expect_base: Optional[str] = None` を足す | `_preflight` と `_enqueue` へ渡す |
| `_enqueue` | 同上 | 変更 | 引数 `expect_base: Optional[str] = None` を足す | `_MERGE_QUEUE_STATE` で `baseRefName` も読み、`expect_base` と違えばキューへ入れずに `base_changed` を返す |
| `_preflight` | 同上 | 変更 | `(pull, number, expect_head, expect_base=None)` | `expect_base` があり `pull.base_ref` と違えば、マージ済みかの判定より前に断り `base_changed` を返す |
| `head_pulls` | 同上（`GitHub` のメソッド） | 新設 | `(branch: str) -> HeadPulls` | 上の「前の版の回の読み方」のとおり、同じリポジトリの最も新しい PR と、開いた PR があるかを返す |
| `merge_key_for` | `core/plan/assemble_decide.py` | 新設 | `(record: Optional[Mapping[str, Any]], key: str, succeeded: bool, fresh: bool) -> tuple[str, bool]` | 上の表のとおり、`merge_key` と `legacy_merge` を決める。`succeeded` は前の回の結果のバックアップの `status` が `ok` か。純粋な関数 |
| `prepare`・`_record_run` | `core/plan/runner.py` | 変更 | 変えない | `prepare` が前の回の結果のバックアップを読んで `succeeded` を求め、`merge_key_for` で決めた値を `Invocation` に持たせる。`_record_run` が `run.json` に書く。`choose_run` に渡す `finished` は今のまま `_finished` で求める |
| `_stage_output` | `progress/run.py` | 変更 | 変えない | ステップごとの出力の名前を、そのステップの `outputs_as` で付け替えてから重ねる |
| `_step_def` | `progress/definition.py` | 変更 | 変えない | `outputs_as` を `StepDef` へ写す |
| `_outputs_as_errors` | 同上 | 新設 | `(doc: Mapping[str, Any]) -> list[str]` | 付け替え先が工程の `outputs` に無ければ誤りにする |
| `check_contracts` | 同上 | 変更 | 変えない | `_outputs_as_errors` の誤りを足す |

- 工程の出力に `design_pr` を宣言するので、`ndf progress check`・`finish` は工程「ドキュメントレビュー」の出力にも `design_pr` を求める。手で終えるときは、マージした設計 PR の番号を渡す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_stage_output` | `design_pr` が出ない | `docs-merge` が番号を返さない | `validate_stage_output`（今の検査） | 止める（工程を `bad_report` で失敗にする） | 「文脈のキー design_pr が無い」 | 工程を打ち直すと `probe` が番号を返す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_outputs_as_errors` | `definition._context_key_errors` | 定義を読んだ | 別の検査（キーの対応）なので使えない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_stage_output` | `docs-merge` の `pr` が `design_pr` になる | `docs-pr` の `pr` は残らない | 文脈に `pr` が書かれない |
| `_outputs_as_errors` | 宣言した付け替え先は通る | `outputs_as` が無いステップ | 宣言に無い付け替え先は誤り |
| `ci_cli._merge` | 成功の結果の `outputs.pr` が `items` の番号と同じ。マージを頼む前に記録のファイルに番号とマージ先が書かれている | マージの要求が失敗しても記録は残る。記録がある打ち直しでは、同じブランチに別のマージ先の開いた PR があっても記録の PR だけをマージする。`probe` が開いていると見た記録の PR を、`_merge` が読む前にマージキューが取り込むと、マージを頼まずに記録の番号を持つ成功を返す | 止まった結果は `outputs` を持たない。記録の PR がマージされずに閉じていれば `precondition`。記録の後に、同じ head のまま PR のマージ先を変えると、マージの要求を送らずに `precondition`（送った要求を数えて 0 回を確かめる）。`_preflight` の後で、REST のマージが 405 で断られた後の `_MERGE_QUEUE_STATE` の応答でだけマージ先が変わっていると、`enqueuePullRequest` を送らずに `precondition`（送った要求を数えて 0 回を確かめる。照会の回数は変わらない） |
| `ci_cli._merged` | 今の回の記録の PR が記録のマージ先へマージ済みなら、同じブランチに開いた PR があっても記録の番号を返す | (a) 同じ保存先で、前の回が記録した PR がマージ済みのまま `--fresh` の回を始めると、記録の `key` が違うので、GitHub を呼ばずに何も出さず 1。(b) `legacy_merge` が真で、記録のファイルもステップのログも無い保存先（前の版でマージを頼み、標準エラーを出さずに中断した回）で、ブランチの同じリポジトリの最も新しい PR がマージ済みで開いた PR が無く、その番号が `prs.json` にあるときだけ番号を返す。(b2) (b) と同じ保存先で、最も新しいマージ済みの PR が、`status` が `ok` の前の回の結果のバックアップの `items` に載った PR（再利用したブランチで前回マージした PR）なら、番号を返さずに `precondition` の 3 を出し、理由にその番号と確かめる手順が載る。`prs.json` が無い保存先も同じく止まる。(c) (b) で、宣言済みのリモート `upstream` と宣言していない `origin` の両方に同じ名前のブランチがあると、`upstream` のリポジトリの PR だけを読む。(d) `legacy_merge` が真で今の回の記録があり、記録の PR がマージ済みなら、同じブランチに別の開いた PR があっても記録の番号を返す（`head_pulls` を呼ばない） | GitHub の照会の失敗で止まった結果の JSON（`unknown` は 1、`infra_wait` は 75）を出し、`_probe` が止まった結果を返してマージへ戻らない。記録か `run.json` が壊れていれば `precondition` の 3。記録の PR が記録と違うマージ先へマージ済みなら `precondition` の 3 |
| `ci_cli._merge` と `--fresh` | 同じ保存先で `--fresh` の回を始めると、前の回の記録を使わず、今の回のブランチの開いた PR を記録してマージする | — | — |
| `ci_cli._merge` と通常の打ち直し | マージを頼んだ後に止まった回を、止まった結果の `next`（`--from merge`）で打ち直すと、実行キーは変わるが記録を引き継ぎ、同じ head の別の開いた PR があっても記録の PR だけを確かめる。工程の経路で `plan_attempt` の差し込みが変わった打ち直しも同じ。SQLite の保存先で、`ndf ci merge` が `stopped` を返して回が正常に終わり、回の DB が `retired/` へ移された後に `--from merge` で打ち直しても、記録を引き継ぐ（`_finished` が真でも、結果のバックアップの `status` が `stopped` なので 3 行目に当たる）。その間に記録の PR がマージキューで取り込まれていれば、`probe` が記録の番号を返して先へ進む | — | 引き継ぎを `_finished` で決めると、退避された回からの打ち直しで新しいキーになり、開いた PR が無くて止まるので落ちる |
| `assemble_decide.merge_key_for` | 同じ実行キーなら前の値。成功で終わっていない回の中身か開始点を変えた新しい実行キーでも前の値 | `--fresh`、前の `run.json` が無い、前の回の結果が `ok`、のどれでも今の実行キーと `legacy_merge` 偽。前の回の結果が `stopped` か、結果のバックアップが無ければ引き継ぐ。前の `run.json` に `merge_key` が無ければ、続ける回と引き継ぐ回で今の実行キーと `legacy_merge` 真 | — |
| `head_pulls` | 1 回の照会で、同じリポジトリの最も新しい PR と開いた PR の有無を返す | 同名のフォークの PR が、状態を問わない一覧の先頭の 100 件を占めると、次のページを読み、フォークの PR を返さない。開いた PR の一覧だけが残れば、その一覧だけを次のページから読む | 50 ページを超えると `GitHubError` |
| 版上げの再開（工程の経路） | 前の版のテンプレートで組んだプランと `merge_key` の無い `run.json` を置き、前の版でマージを頼んだ直後に中断した保存先を作る。今の版の `plan_path` がプランを書き直し、`ndf plan next` で再開すると、実行キーは変わるが `legacy_merge` が真になり、`probe` が `head_pulls` でマージ済みの番号を読み、`prs.json` との照合を通して返して工程が終わる。開いた PR が無くても止まらない | 前の版で今回の PR を作り直す前に中断し、ブランチには前回の成功した回でマージした PR だけがある保存先で再開すると、工程は完了せず、確かめを求める理由付きで止まる | `merge_key` を実行キーだけで決めると、印の無い新しい回として `run` へ進み、開いた PR が無くて止まるので落ちる |
| 共有のステップ `merge` | `run` と `probe` に `--record {state_dir}/merge-target.json` と `--run {state_dir}/run.json` が渡り、`{state_dir}` が実行のときに埋まる | — | — |

## 事象のコントラクトと行の触る場所の畳み込み

満たす決定: 決定 4・7、受け入れ条件 #4295-1・#4295-5

`progress.json` の `events` に次の 3 件を足す（`level` は `plan`、`actors` は `["workflow"]`、`from`・`state` は持たない）。中身の形は設計文書の「データ構造」にある。

| `kind` | `scope` | 行のキー |
| --- | --- | --- |
| `touches_found` | `row` | レーンの名前 |
| `touches_retry` | `row` | レーンの名前 |
| `touches_compared` | `table` | 無し |

`touches_compared` の `seen` のキーは、ステートマシンの ID である。事象の番号はステートマシンごとに振られ、行の追加と開始（`row_added`・`row_started`）はレーンのステートマシンの事象である。そのため、計画の ID に加えて、比べたレーンのステートマシンの ID も同じ形で並べる。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `LaneSpec.touches_from_design` | 型の項目 | `progress/lane/types.py` | `False` |
| `RowTouches(design_seq, design, changed, read, pulls, final_seq)` | 型。`design` は `Optional[tuple]`（`files: null` は `None`）、`read` は読んだ（リポジトリ, PR, マージ先, head）の集合。`pulls` は行へ振り分けた（リポジトリ, PR）の集合 | 同上 | 空 |
| `ScopeChange(seq, lane, row, files, after)` | 型。触る場所か `after` を変えた事象 1 件。`row` が `None` ならレーンの設定の変更。変えていない項目は `None` | 同上 | — |
| `PlanView.touches` | （レーン, 行）→ `RowTouches` | 同上 | 空 |
| `PlanView.scope_log` | `ScopeChange` の並び（事象の順） | 同上 | 空 |
| `PlanView.retries` | （レーン, 行, `source`）→ 失敗の回数 | 同上 | 空 |
| `PlanView.fresh_seen` | 最後の `fresh: true` の `touches_compared` の `seen`（ほかの計画を読み直した比較が比べ終えた番号）。計画の完了の判定（I6）に使う | 同上 | 空 |
| `PlanView.seen`・`PlanView.design_overlaps`・`PlanView.places`・`PlanView.owed` | 最後の `touches_compared` の値。`places` はほかの計画の所在（`plan_id`・`cwd`・`plan`）。`owed` は読めなかったほかの計画の ID → `{boundary, failures, reason}`。`boundary` は未比較の事象の境界（自分の計画とレーンのステートマシンの ID → 番号）、`failures` は読めなかった周の回数、`reason` は最後に読めなかった理由 | 同上 | 空 |
| `PlanView.design_modes` | 工程 `document-review` を持つモードの名前の集まり | 同上 | 空 |
| `LaneRow.added_seq`・`started_seq`・`started_at`・`ended_at` | 型の項目。レーンのステートマシンの事象の番号と時刻 | 同上 | 0 か `None` |
| `DEFAULT_MODE` | 定数。`launch.py` から移す | 同上 | `standard` |

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `mode_of` | `progress/lane/types.py` | 新設 | `(row: LaneRow) -> str` | 行の `args` の `--mode`（`--mode=` の形を含む）。無ければ `DEFAULT_MODE` |
| `_fold_touches` | `progress/lane/fold.py` | 新設 | `(view: PlanView, ev: model.Event) -> PlanView` | 新しい 3 つの事象を畳み込む |
| `_fold_plan_event` | 同上 | 変更 | `(view: PlanView, ev: model.Event) -> PlanView` | 下書きだけでなく番号を受け、`lane_added`・`lane_changed` の触る場所と `after` を `scope_log` に積む |
| `fold_plan`・`_spec`・`_row_from` | 同上 | 変更 | 変えない | 上の新しい項目を埋める |
| `read_plan` | `progress/lane/__init__.py` | 変更 | 変えない | `design_modes` に `definition.modes_with_stage("document-review")` を載せる |
| `modes_with_stage` | `progress/definition.py` | 新設 | `(stage: str) -> frozenset[str]` | 工程の文書 `stage` を呼ぶモードの名前の集まり |
| `lane_payload` | `progress/plan/__init__.py` | 変更 | 変えない | 印があれば `lane_added` の値に `touches_from_design` を載せる |

- `_fold_touches`: `source: design` は行の `design`・`design_seq` を置き換え、`scope_log` に積む。`source: diff` は `files` の和を `changed` に、`from` を `read` に、`pulls` を `RowTouches.pulls` に足し、`final: true` の記録（`files: null` を含む）で `final_seq` を入れる。`files: null` の `diff` は `changed` を消さない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_fold_touches` | 計画に無いレーンの事象 | 起きない（書き手がレーンを読んでから書く） | — | そのまま持つ（読み手は引かない） | 無し | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `mode_of` | `launch.py` の `--mode` の扱い | `grep -n "DEFAULT_MODE\|--mode" src/ndf/progress/lane/launch.py` | 有無を見るだけで値を取り出さないので新設する |
| `_fold_touches` | `fold._fold_plan_event` | 定義を読んだ | 同じ畳み込みから呼ぶ |
| `modes_with_stage` | `definition.modes`・`load_definition` | 定義を読んだ | この 2 つを使って組む |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_fold_touches` | 差分の事象 2 件の和 | `files: []` の最後の観測で `changed` が消えない | `files: null` の設計の記録は `design` が `None` で `design_seq` あり |
| `mode_of` | `--mode light` | `--mode=light` | `--mode` が無ければ `standard` |

## 計画の決まり

満たす決定: 決定 3・4・5・7、受け入れ条件 #4295-2・#4295-3・#4295-6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `designing` | `progress/lane/rules.py` | 新設 | `(view: PlanView, lane: str, row: LaneRow) -> bool` | 設計中の行（I1 の 4 条件）か |
| `row_scope` | 同上 | 新設 | `(view: PlanView, lane: str, row: LaneRow) -> tuple[Touch, ...]` | I1 の表で行の触る場所を返す。値ごとに、パターンかリテラルかを持つ |
| `covers` | 同上 | 新設 | `(decl: str, path: str) -> bool` | パターン `decl` が、リテラルのパス `path` を含むか。`decl` だけを `touch_hit` と同じ規則（接頭辞か glob）で解釈する |
| `touches_meet` | 同上 | 新設 | `(a: Touch, b: Touch) -> bool` | 2 つの値が重なるかを、パターンかリテラルかで比べ方を選んで返す（下の「重なりの見方」） |
| `overlap_pairs` | 同上 | 新設 | `(own: PlanSide, others: Sequence[PlanSide], dirty: Collection[RowRef]) -> list[Overlap]` | 「重なりの知らせの組の規則」で、比べ直す組の重なりを求める |
| `ordered_since` | 同上 | 新設 | `(view: PlanView, lanes: Lanes, a: RowRef, b: RowRef, seq: int) -> bool` | 事象 `seq` より後の `after` の変更を順に当て、途中で 2 つの行の間に前後の鎖があったかを返す |
| `touches_wait` | 同上 | 新設 | `(view: PlanView, lanes: Lanes, lane: str, key: str) -> list[str]` | 行が実装の入口で待つ先を返す（I8・決定 3） |
| `_touch_hits` | 同上 | 変更 | `(a: Sequence[Touch], b: Sequence[Touch]) -> list[str]` | レーンの型でなく、触る場所の並びを受け、`touches_meet` で比べる |
| `_touch_errors` | 同上 | 変更 | 変えない | 同時に動き得る行の組ごとに `row_scope` を比べ、設計中の行を外す。誤りの文の形は今のまま |
| `plan_complete` | 同上 | 変更 | `(view: PlanView, lanes: Lanes, require_final: bool = False) -> bool` | `require_final` なら、始まったスプリントの行すべてに `final_seq` があり、`view.fresh_seen[view.machine_id]` がどの `final_seq` 以上でもあり、`view.owed` のどの計画も `failures` が上限（`parallel-run.touches` の `attempts`）に届いているか `owed` が空であることを足す（I6）。開いた `touches_overlap` は、回答していないリクエストに数えない（決定 7） |

- `row_scope`: 設計の記録が一覧（空を含む）で、かつ「終わっていない行で、記録より後にレーンの触る場所の設定を変えた」に当たらなければ記録、ほかは設定。記録から得た値は `Touch(value, literal=True)`、設定から得た値は `Touch(value, literal=False)` にする。設計の記録の値は Git のファイルパスそのものなので、角括弧などの glob の記号を解釈しない
- `overlap_pairs`
  - 相手の行の範囲（同じ計画は前後の鎖の無い終わっていない行、別の計画は実行中の行、終わった行を残す条件と比べる期間）は設計文書の「重なりの知らせの組の規則」のとおり。終わった行の前後は事象の時刻（`started_at`・`ended_at`）で比べる
  - 同じ計画の組は、レーンの名前（`RowRef.lane`）の辞書順で先の行を自分の行にして 1 件にする
  - リポジトリは `PlanSide.repos` の名前が等しいかで比べる。クローンのパスは比べない
  - 重なりの見方（`touches_meet`）は、比べる 2 つの値がパターンかリテラルかで分ける。glob と接頭辞として解釈するのは、レーンの触る場所の設定から得た値（パターン）だけである。設計の記録から得た値と、PR の差分で観測した変えたファイルは、角括弧などを含んでもそのままの文字列（リテラル）として扱う。I13（`_touch_errors`）と知らせ（`overlap_pairs`）は、同じ見方を使う
    - リテラルどうし: `_norm` でそろえた 2 つのパスが等しいときだけ重なる。片方が `/` で終わるディレクトリなら、もう一方がその下にあるときも重なる。`data/report[1].csv` と `data/report1.csv` は重ならない
    - パターンとリテラル: パターンがリテラルを含むかを、新設の `covers(decl, path)` で見る。`covers` はパターンを `touch_hit` と同じ規則（接頭辞か glob）で解釈し、`path` は文字列のまま当てる（`fnmatch` の型を `path` の側に作らない）
    - パターンどうし: 今のとおり `touch_hit` で見る
  - `files` には実際に重なったファイルを載せる。載せる値（表示の値）は、2 つの値から次の順で決める。どの規則も 2 つの値の向きに依らない
    1. 片側か両側がリテラル（変えたファイルか設計の記録の値）なら、そのリテラルの `_norm` でそろえたパス。両側のときは、上の規則で 2 つは同じ文字列か、ディレクトリとその下のファイルで、下のファイルを載せる。たとえばパターン `src/**/[ab].py` と変えたファイル `src/x/a.py` が当たれば、`src/x/a.py` を載せる
    2. 両側がパターンで、どちらも glob の記号を含まないなら、`touch_hit` が重なりとするのは、`_norm` でそろえて末尾の `/` を除いた 2 つの値が等しいときか、一方がもう一方の `<値>/` で始まるときだけである。等しければその値を載せる。接頭辞の組（`src` と `src/main.py`、`src/` と `src/main.py`）では、短い方をディレクトリとして扱い、長い方の値を載せる。末尾の `/` の有無は問わない。たとえば `src` と `src/main.py` なら `src/main.py` を載せる
    3. 両側がパターンで、片側だけが glob の記号を含むなら、glob を含まない側を見る。その値が末尾の `/` を持たず、glob の側に `fnmatch` で当たるなら、実ファイルのパスとしてその値を載せる。当たらない（glob の側の接頭辞で重なったディレクトリの値）なら、規則 4 へ進む
    4. ほかの組（両側が glob、または規則 3 でディレクトリとして重なった組）は、実ファイルを特定できない。2 つの値を辞書順に並べて ` & ` でつないだ 1 つの値を載せる（例 `src/ & src/**/*.py`）
  - 触る場所どうしの重なり（`scope_files`）は、表示の値と、判定に使う宣言の組を分けて持つ。`Overlap.scope_files` の要素と、`touches_compared` の `design_overlaps` の `files` の要素は、`{"label": <表示の値>, "own": <自分の行の宣言>, "other": <相手の行の宣言>}` である。知らせの `files`・`design_files`・`added` には表示の値（`label`）だけを載せる
  - `Overlap.scope_files` は触る場所どうしの比べ方で当たった分。設計中の行は触る場所どうしの比べ方から外し、変えたファイルとの比べ方では設定の値を使う
- `ordered_since` の鎖は `_order_graph` で作る。行の状態は今の値を使い、`after` だけを時点ごとの値にする。別の計画の組は偽
- `touches_wait` の戻り値は次の 3 つを持つ。空なら待たない
  - `touches_design`: 設計中の行（記録が無い）
  - `touches_compare`: 設計中の行だった行で、`view.seen[view.machine_id]` が行の `design_seq` より小さい
  - `touches_overlap:<リクエストのキー>`: `design_files` が空でない開いた知らせの、`lane`・`row` か `with` に載る
- 実装の待ちの判定 `rules.implementation_wait` は #4050 が作る。#4050 の実装の後に、その戻り値へ `touches_wait` の戻り値を足す 1 行を加える。この文書の他の関数は #4050 の形に依らない

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `designing` | 印あり・`kind: sprint`・`mode_of(row)` が `design_modes` にある・`design_seq` が無い | 真 |
| `designing` | 上の 4 つのどれかが欠ける | 偽 |

- 計算量の注意: 行の組の総当たりである。行は 1 計画で数十までなので、そのまま比べる

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `RowRef(plan, lane, row)` | 型 | `progress/lane/rules.py` | — |
| `Touch(value, literal)` | 型。`value` は触る場所の値、`literal` は glob と接頭辞として解釈しないか（設計の記録と変えたファイルは真、設定は偽） | 同上 | — |
| `PlanSide(view, lanes, repos)` | 型。`repos` はレーンから `<所有者>/<リポジトリ>` への対応。読み手の `compare` が埋める | 同上 | 空 |
| `Overlap(own, other, files, scope_files)` | 型 | 同上 | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `designing`・`row_scope` | 無し | `rules.py` の全関数を読んだ | 新設する |
| `overlap_pairs` | `_order_graph`・`_concurrent`・`touch_hit`・`_same_repo` | 同上 | 前の 3 つを使う。`_same_repo` はクローンのパスを比べるので使わず、`PlanSide.repos` の名前を比べる |
| `touches_wait` | `PlanView.open_requests` | `types.py` を読んだ | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `designing` | 印ありの既定のモード | `--mode light`、開発ループの行は偽 | 印なしは偽 |
| `row_scope` | 記録の一覧 | 空の一覧は設定へ落とさない。記録の後の `set --touches` は設定 | `files: null` は設定 |
| `overlap_pairs` | 3 つの比べ方。`files` の値は、glob と変えたファイルなら変えたファイルのパス、glob と実ファイルの宣言なら宣言のパス、glob どうしなら ` & ` でつないだ値で、向きを入れ替えても同じ。変えたファイル `data/report[1].csv` と `data/report1.csv` は重ならず、設定の `data/report[1].csv` と変えたファイル `data/report1.csv` は重なる。設計の記録の `data/report[1].csv` と `data/report1.csv` は重ならない。`scope_files` の要素は表示の値と宣言の組を持つ | 設定の `src` と `src/main.py` は重なり、`label` は `src/main.py`（向きを入れ替えても同じ）。設定の `src` と `src` は `src`。設定の `src` と `src/**/*.py` が重なれば、`label` は ` & ` でつないだ値。終わった行を相手に残す条件。リポジトリ違いは比べない。クローンのパスが違っても名前が同じなら比べる | 後で始まった行とは比べない |
| `touches_wait` | 待つ 3 つの印 | `with` にだけ載る行 | `source: diff` の知らせだけなら空 |
| `_touch_errors` | 記録のファイルが別なら通る。設計の記録の `data/report[1].csv` と `data/report1.csv` は通る | 設計中の行を外す | 印なしは `test_touch_overlap_errors_as_they_are_now` のまま |
| `ordered_since` | `after` を足して外した組は真 | `seq` より前に外した順序は偽。間のレーンを通した鎖も真 | 別の計画の組は偽 |
| `plan_complete` | `final_seq` があり、`fresh_seen` が届いていれば真。開いた `touches_overlap` があっても真（`reorderable` を持つ知らせを含む）。`owed` の計画の `failures` が上限に届いていれば真 | 始まらずに中止した行は求めない。`fresh_seen` が `final_seq` の 1 つ前なら偽。`owed` の計画の `failures` が上限の 1 つ前なら偽 | `final_seq` が無ければ偽。ほかの種類の回答していないリクエストがあれば偽 |

## 触る場所の観測

満たす決定: 決定 3・6・7、受け入れ条件 #4295-1・#4295-4・#4295-6

GitHub の読み出しと DB の書き込みは `plan/touches.py`、判断は `plan/touches_decide.py` に置く。`run.py` は耐久ステップ 1 つで呼ぶだけにする。

### 耐久ワークフローへの組み込み

- `run_decide.Policy`（`contracts/limits.py` の `Policy` ではない）に `touches_every: int = 0` を足す。値は `ceil(interval / poll)` で、1 以上にする。`interval` は上限 `parallel-run.touches` の観測の間隔、`poll` は `run_decide.Policy.poll`（上限 `parallel-run.poll` の読み直しの間隔）で、どちらも秒である。`spec_of` がこの値を耐久ワークフローの入力へ書く
- `_after_observe` は、今のとおりレーンの止める手・起動・取り下げ・知らせ・計画の完了の手を先に返す。それらが無くなり、次の読み直しまで待つ手（`Sleep`）を返すところで、次の 4 つがそろえば、`Sleep` の代わりに `Touches` の手を返す
  - `touches_every` が 0 でない
  - スナップショットの計画の状態が、生死を判定する状態（`WATCHED_STATES`）である
  - 読み直しの回数が `touches_every` の倍数（最初の回を含む）である
  - この読み直しの後に、まだ `Touches` を打っていない（`RunState.touched` が今の読み直しの回数でない）
- `Touches` の結果を受けたら、`RunState.touched` を今の読み直しの回数にして、`Sleep(max(0, poll − spent))` を返す。`spent` は観測の 1 周にかかった秒数で、`observe_touches` が戻り値に入れる。耐久の記録に残る値から決めるので、再開しても同じ待ちになる
- ただし、その周の比較で計画を完了できると分かった場合は、`Sleep` を返さずに、すぐ次の読み直しの手を返す。`observe_touches` は、この場合に戻り値の `settled` を真にする。比較が完了を妨げていた最後の条件を解消した周に、最大 `poll` 秒（既定 60 秒）の待ちを挟まずに完了を記録するためである（Value 5）
  - `settled` が真になるのは、その周で最後に書いた追記が比較（`compare`）の追記であり、そのトランザクションの中で読み直した自分の計画の畳み込みに、`snapshot_of` と同じ完了の判定（`require_final` は真）を当てて真になったときだけである。1 回目の比較か 2 回目の比較か、最後の観測を書いた周かどうかは問わない。そのため、次の場合も、その周のうちに完了を判定する
    - 最後の観測を書いた周の 2 回目の比較が打ち切られ、次の周の 1 回目の比較が `fresh_seen` を最後の観測まで進めた
    - `owed` に残っていた相手が復旧し、比べ終えて `owed` が空になった。または、相手の `failures` が上限に届いた
  - 完了の判定はメモリの上の畳み込みに当てるだけなので、DB の読み出しも、プロセスの起動も増えない。比較の後に差分の記録を書き、その後の 2 回目の比較が打ち切られた周は、最後に書いた追記が比較の追記でないので、`settled` を真にしない
  - 計画のほかの行が実行中であれば、完了の判定は偽になる。そのため、行が別々の周に終わっても、最後に終わった行の周より前の周では `settled` は立たず、通常の待ちに入る
  - 増える費用は、計画ごとに完了する直前の 1 回だけの読み直しである。読み直しの `run.observe` は、DB の読み出し 1 回とラッパーの一覧 1 回を打つ。計画の行はすべて終わっているので、スプリントの待ちの照会は打たない。完了の判定は観測より先に行うので、その読み直しで完了の手を返す。比較の後に行の状態が変わって完了の条件が崩れていれば、その読み直しから通常の待ちに戻る。`settled` も耐久の記録に残る値なので、再開しても同じ手の順になる
- 観測の 1 周は、読み直しの間の待ち（`Sleep(poll)`）の時間を使う。周の締め切りは、周の始めから `min(seconds, poll)` 秒後である。そのため、観測を打った読み直しから次の読み直しまでの間は、観測を打たない読み直しと同じく `poll` 秒を超えない。観測の間に起動できるようになったレーンと生死の変化は、待っている間に起きたものと同じく、次の読み直しで扱う。観測の 1 周がレーンの起動と生死の知らせを、これまでの読み直しの間隔より遅らせることは無い（Value 5）
- `touches.observe_cycle` は、GitHub を呼ぶ前ごとに締め切りまでの残り時間を求める。残りが無ければ新しい呼び出しを始めず、残りを次の周へ持ち越す。`gh_api` には、その呼び出しの時間切れとして残り時間を渡す。一律に `seconds` を渡すと、周の終わり近くに始めた呼び出しが、締め切りを最大 `seconds` 秒越えるためである。時間切れの呼び出しは `FetchError` として扱い、持ち越した走査と同じく次の周で続ける。GitHub の呼び出しの締め切りは、周の締め切りから、自分の DB の 1 回の追記の予算（下の `budget`）を引いた時刻とする。差分を取得した後に、その結果を書く追記の時間を残すためである
- `compare` にも同じ締め切りを当てる。最後の観測の後の比較は、GitHub を呼ばなくても、マシンの索引と中継の登録簿の読み出し、ほかの計画の DB の読み出し、自分の DB への追記を同期で行う。これらは、読み出しも含めて、ロックの待ちで止まりうる。SQLite では、DB を開くときに保存先の共有のロック（`state.lock`）と DB の実ファイルの共有のロック（`store.db_lock`）を待つ。表のバージョンの確かめも、読み出しも書き込みも `BEGIN IMMEDIATE` で始まるので、相手の書き込みと重なれば、それぞれに既定の待ち（`progress.busy-timeout`、30 秒）が入る。PostgreSQL では、追記の前の `lane.lock_plan` が `pg_advisory_xact_lock` で、ほかの書き手が計画の排他を放すまで待つ。締め切りを当てないと、相手の DB や計画の排他を待つ間、次の読み直しが遅れ、重なりの無いレーンの起動と生死の知らせも遅れる（Value 5）。比較の前の `record_designs` の追記と、差分の取得の後の `record_diffs` の追記も、`record_touches` で計画の排他を取るので、同じく止まりうる。そこで、この設計では、観測の 1 周が使う DB の接続とロックのすべてに 1 つの締め切りを当て、次のようにする
  - 締め切りは、周の始めに決めた絶対時刻（`time.monotonic()` の値）として持つ。接続・ロック・読み出し・追記は、それぞれ待ちを始める時点で、締め切りから残り時間を求める。秒数を一度だけ渡すと、待ちが重なるたびに残り時間を数え直すので、比較全体の期限にならないためである
  - `store.open_existing` と `store.transaction` に、締め切りの引数 `deadline`（省略可。省略すれば今のまま）を足す。`record_touches` にも同じ引数を足し、`store.transaction` へ渡す。`compare` は、索引と登録簿を読む前、ほかの計画の DB をそれぞれ開く前、追記のトランザクションを始める前に残り時間を求め、残りが無ければ何も書かずに打ち切る。`record_designs` と `record_diffs` も、追記を始める前に残り時間を求め、`record_touches` に周の締め切りを渡す
  - 締め切りに届いて書けなかった設計の記録は、事象を書かず、失敗の回数も増やさない。次の周に、まだ記録の無い行として読み直す。締め切りに届いて書けなかった差分の取得結果は、`Memory` の行ごとの読み残しに、読み終えた組（変えたファイルと、読んだ head とマージ先）のまま残す。リポジトリの一覧の読み取り済み時刻は進めず、`final` も書かない。次の周は、その組を GitHub から取り直さずに最初の追記で書き、I6 の条件はその周で求め直す。`from` は head とマージ先ごとの記録なので、間に head かマージ先が変わっても、残した組の中身は読んだ組について正しい。再起動で `Memory` が消えれば、ほかの読み残しと同じく取り直す
  - 1 回の DB の操作の予算（`budget`）を、保存先ごとに次のように決める。予算は、DB が正常に動いている構成で、接続と読み出しが通る時間である
    - SQLite: `peer_wait`（上限 `parallel-run.touches` に足す値で、既定は 2 秒）
    - PostgreSQL: `peer_wait` に、接続 2 本ぶんの接続の待ちの上限を足した値。接続 1 本の上限は、URL のホストの数に 2 秒を掛けた値である。接続を 2 本とするのは、表のバージョンの確かめと読み出しで接続を張り直すためである。2 秒は、psycopg が接続の試行 1 回ごとに課す待ちの下限である（[psycopg の接続のタイムアウト](https://raw.githubusercontent.com/psycopg/psycopg/master/psycopg/psycopg/conninfo.py) の `timeout_from_conninfo`）。たとえば、2 ホストの URL では 2 + 2 × 2 × 2 = 10 秒になる
  - 相手ごとの待ちは、この予算で区切る。ほかの計画の DB を開いて読むときの締め切りは、「今から相手の保存先の `budget` 秒後」と「周の締め切りから自分の保存先の `budget` 秒前」の早い方にする。「周の締め切りから自分の `budget` 秒前」で止めるのは、自分の DB への追記に時間を残すためである。その時点で相手の `budget` 秒も残っていなければ、まだ読んでいない相手は開かずに「読めない」とし、追記へ進む
  - `peer_wait` を 2 秒にするのは、手元の DB の読み出しが 1 件あたりミリ秒の単位で、ほかの計画の書き込みのトランザクションも短く、2 秒あれば相手の書き込みが終わるのを待てるためである。周の締め切りは既定で 60 秒なので、2 ホストの PostgreSQL の相手でも 5 件は予算いっぱいまで待てる。ロックされた相手が 1 つあっても、ほかの相手との比較と、`owed` の失敗の回数を書く追記には時間が残る。そのため、同じ相手を毎周読めなければ失敗の回数が増え、上限に届いた計画は待たずに完了できる
  - SQLite: 締め切りがあれば、`open_existing` は、DB を開くときの 3 つの待ちをすべて締め切りで区切る
    - 保存先の共有のロック（`state.lock`）と、DB の実ファイルの共有のロック（`store.db_lock`）は、`LOCK_SH | LOCK_NB` で待たずに取る。取れなければ `store.StoreBusy` を投げる。これらを排他で持つのは、バックアップからの戻しなどの人の操作だけで、締め切りまでに放される見込みは無いためである
    - 表のバージョンの確かめ（`_read_version`）と、以後の読み出しと追記の接続は、接続を張るたびに、その時点の残り時間を `PRAGMA busy_timeout` とドライバの `timeout` にする。接続はプールせず（`NullPool`）、1 回の確かめや 1 つのトランザクションごとに張り直すので、値は接続ごとに求め直される。SQLite で待つのは `BEGIN IMMEDIATE` で書き込みのロックを取る所だけで、取った後はトランザクションの中で待たない。そのため、どの接続の待ちも締め切りを越えない。待ちが残り時間を超えれば `store.StoreBusy` になる。`PRAGMA busy_timeout` は今も接続ごとに打っているので、SQL 文は増えない
  - 保存先の共有のロック（`state.lock`）の持ち方: これまで、`durable.hold_existing_store` は、取ったロックをプロセスが終わるまで持っていた。この設計では、引数 `keep: bool = True` を足し、`compare` がほかの計画の DB を開くときだけ `keep=False` を渡す（`open_existing` の引数 `keep` から渡す）。`keep=False` では、このプロセスがまだその保存先のロックを持っていなければ、取ったロックを `Store` の後始末に載せ、読み出しを終えて `Store` を閉じるときに放す。自分の計画の保存先など、プロセスが既に持っている保存先では、新しくロックを取らず、持っているロックもそのまま持ち続ける。比較で一度読んだだけの相手の保存先のロックをプロセスの終わりまで持つと、その計画を `ndf progress restore` で戻すときに排他を取れないためである
  - PostgreSQL: psycopg の同期の接続と SQL の実行は、待っている間に呼び出し元へ制御を返さない。また、取り消しの要求（`Connection.cancel_safe`）は、送信が成功しても、サーバーが文を止めたことを保証しない（[PostgreSQL の取り消しの仕様](https://www.postgresql.org/docs/18/libpq-cancel.html)）。そこで、締め切りを次のように当てる
    - 締め切りのある操作（`open_existing` の表のバージョンの確かめ、1 つのトランザクション）は、使い捨てのスレッドで動かし、呼び出し元は残り時間を上限にスレッドの終わりを待つ（`concurrent.futures` の `Future.result(timeout=...)`）。締め切りに届けば、呼び出し元は `store.StoreBusy` を受けて、すぐに処理を続ける。そのスレッドの接続で実行中の SQL があれば、`cancel_safe(timeout=1)` で取り消しを 1 回送る。取り消しが効かなくても、呼び出し元は待たない
    - 各 SQL を送る前に残り時間を確かめる。SQLAlchemy の `before_cursor_execute` と `commit` のイベントで、締め切りを過ぎていれば `store.StoreBusy` を投げ、その文やコミットを送らずにトランザクションを巻き戻す。そのため、締め切りが文と文の間に来ても、置き去りにしたスレッドは次の文を始めず、追記をコミットしない
    - コミットを送った後、応答の前に締め切りに届いた場合だけ、呼び出し元が打ち切りとして扱った追記がコミットされうる。追記は事象の番号の確かめ（`append_events`）を通り、知らせは I4 の突き合わせで重ならないので、次の周はその追記を読んでから比べ、同じ知らせを 2 度書かない
    - 置き去りにしたスレッドが残っている保存先は、そのスレッドが終わるまで新しい操作を始めず、相手なら「読めない」、自分なら周の打ち切りとして扱う。そのため、置き去りのスレッドは保存先ごとに 1 本までである
    - 接続を張るときは、`connect_timeout` に psycopg の下限の 2 秒を渡す。試行 1 回ごとに当たる値なので、置き去りにしたスレッドの接続も、試行の数 × 2 秒で終わる。試行の数は URL のホストの数のほか、名前解決で増えることがある（[psycopg の接続の試行](https://raw.githubusercontent.com/psycopg/psycopg/master/psycopg/psycopg/_conninfo_attempts.py)）。増えても、呼び出し元はスレッドの待ちで締め切りに制御を取り戻す
    - サーバーの `statement_timeout` と `lock_timeout` は使わない。どちらも 1 つの文、1 つのロックの取得ごとに当たるので（[PostgreSQL のタイムアウト設定](https://www.postgresql.org/docs/current/runtime-config-client.html)）、文が続けば待ちが積み重なり、比較全体の期限にならないためである。また、サーバーが応答しない間の待ちは区切れない
  - PostgreSQL の締め切りの当て方は、次の案を比べて決めた。費用は、比較でほかの計画の DB を読むトランザクションと、自分の DB へ追記するトランザクションのそれぞれについて数える

| 案 | 1 つのトランザクションで増える SQL 文 | 比較全体の期限になるか | 採否 |
| --- | --- | --- | --- |
| トランザクションの始めに `SET LOCAL lock_timeout` と `SET LOCAL statement_timeout` を打つ | 2 本 | ならない。文ごと、ロックの取得ごとに残り時間を数え直す。サーバーが応答しない間は区切れない | 採らない |
| 接続の `options` に `-c lock_timeout=<ミリ秒> -c statement_timeout=<ミリ秒>` を載せ、接続の要求 1 つにまとめる | 0 本 | ならない。上の案と同じく文ごと、ロックの取得ごとに当たる | 採らない |
| 締め切りの時刻に取り消しを送るタイマーだけを置く | 0 本 | ならない。文と文の間に届いた取り消しは後の文に効かず、送信が成功してもサーバーが文を止めたことにはならない | 採らない |
| 操作を使い捨てのスレッドで動かして締め切りまで待ち、各文の前に残り時間を確かめる。締め切りに届けば取り消しを 1 回送る | 0 本。締め切りに届いたときだけ、取り消しを送る接続が 1 本増える | なる。呼び出し元は絶対時刻で制御を取り戻し、置き去りのスレッドは次の文を始めない | 採る |
| 表のバージョンの確かめと読み出しを同じ接続で済ませる（上の案のどれかと組み合わせる） | 0 本。ほかの計画 1 件あたりの接続が 2 本から 1 本に減る | 期限とは別の変更 | 採らない。`open_existing` は判定の入力を読むほかの経路とも共有しており、締め切りとは別に、接続の使い方を変える設計になるため |

  - 増えるのは、PostgreSQL の締め切りのある操作 1 回ごとのスレッド 1 本だけで、プロセスの起動も DB への要求も増えない。SQLite では、スレッドを使わない
  - 締め切りに届いた接続の失敗は、`store._translated` で `store.StoreBusy` に読み替える。読み替えるのは、`deadline` を渡した操作で起きた次の 3 つである。psycopg の `ConnectionTimeout`（接続の待ちの上限に届いた。これまでは `StoreUnreachable` になっていた）、取り消された誤り（SQLSTATE `57014` の `query_canceled`）、スレッドの待ちが締め切りに届いたことである。`deadline` を渡さない経路の `ConnectionTimeout` は、これまでどおり `StoreUnreachable` にする
  - ほかの計画の DB を `StoreBusy` で読めなければ、その計画を「読めない」として扱い（`owed` に足し、異常系の表の「ほかの計画を読めない」と同じ）、残りの計画の比較を続ける。1 つの相手の排他や接続の待ちで、ほかの計画との比較と自分の追記まで止めないためである。自分の DB の接続か追記が `StoreBusy` になれば、異常系の表の「書き込みの衝突・断り」と同じく観測の周だけを打ち切り、耐久ワークフローは止めない
  - 打ち切った比較は、比較済みの事象番号も `owed` も進めないので、次の周の 1 回目の比較が同じ範囲を比べる。最後の観測を書いた周の 2 回目の比較が打ち切られたときは、次の周の 1 回目の比較が書き終えた時点で、上の `settled` のとおり完了を判定する
  - 1 回目の比較は周の始めに打つので、締め切りまでの時間をほぼすべて使える。比べる計画が多くても、手元の DB の読み出しは 1 件あたりミリ秒の単位なので、1 回目が毎周打ち切られることは見込まない
- 比べた案: 観測を別のスレッドか子のプロセスで走らせ、その間も読み直しを続ける。観測中に起動できるようになったレーンを、次の読み直しを待たずに起動できる。採らない。耐久ワークフローの手の順が実行ごとに変わり、再開のときに記録した順をたどれなくなる。また、短くなるのは最大で読み直しの間隔の 1 回分（60 秒）である
- 前の版が始めた耐久ワークフローの入力は `touches_every` を持たない。0 になり、記録した呼び出しの順は変わらない。その計画の完了は I6 を求めない（`require_final` は入力の `touches_every` が 0 でないときだけ真）。観測は、計画を区切りで止めて再開した次の耐久ワークフローから働く
- `lanes_workflow` の本体が変わるので `durable.FORMAT_SOURCE_HASH` を書き直す。呼び出しの順は上のとおり変わらないので `FORMAT` は上げない

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `policy`・`spec_of`・`lanes_workflow` | `progress/plan/run.py` | 変更 | 変えない | `touches_every` を渡す |
| `snapshot_of` | 同上 | 変更 | `(view, rows, found=None, moved=None, spent=(), require_final=False) -> dict` | 完了の判定へ `require_final` を渡す |
| `observe`・`complete` | 同上 | 変更 | 変えない | 入力から `require_final` を決める |
| `observe_touches` | 同上 | 新設 | `(spec: dict[str, Any]) -> dict[str, Any]` | 耐久ステップ。`touches.observe_cycle` を呼び、件数の要約、かかった秒数 `spent`、その周の最後の追記が比較の追記で、その中で読み直した畳み込みが完了の判定を満たしたか `settled` を返す |
| `_perform` | 同上 | 変更 | 変えない | `Touches` を `observe_touches` へ振る |
| `decide` | `progress/plan/run_decide.py` | 変更 | 変えない | 上の組み込み |
| `complete_plan` | `progress/plan/__init__.py` | 変更 | `(conn, pid: str, require_final: bool = False) -> bool` | 完了の判定へ渡す。`owed` に残った計画があれば、`plan_completed` の事象の `unverified` に、その計画の ID・`reason`・`failures` を並べて書く。計画の状態の表示（`status`）も `unverified` を出す |
| `record_touches` | 同上 | 新設 | `(store, pid: str, drafts: list[model.EventDraft], deadline: Optional[float] = None) -> None` | `store.transaction(store, deadline)` の中で計画の排他を取り、観測の事象を追記する。締め切りに届けば `StoreBusy` |
| `open_existing`・`transaction` | `progress/store.py` | 変更 | 引数 `deadline: Optional[float] = None`（`time.monotonic()` の絶対時刻）を足す。`open_existing` には `keep: bool = True` も足す | `deadline` があれば、SQLite は `state.lock` と DB の実ファイルの共有のロックを待たずに取り、接続を張るたびにその時点の残り時間を `busy_timeout` にする。PostgreSQL は、`connect_timeout` を 2 秒にし、操作を使い捨てのスレッドで動かして締め切りまで待ち、各文とコミットの前に残り時間を確かめ、締め切りに届けば取り消しを 1 回送る。締め切りに届けば `StoreBusy`（接続の `ConnectionTimeout` を含む）。`keep=False` なら、新しく取った `state.lock` を `Store` を閉じるときに放す |
| `budget` | 同上 | 新設 | `(url: str, peer_wait: float) -> float` | 1 回の DB の操作の予算。SQLite は `peer_wait`、PostgreSQL は `peer_wait + 2 × 2 × <URL のホストの数>` |
| `hold_existing_store` | `core/durable.py` | 変更 | 引数 `keep: bool = True` を足す | `keep=False` で新しく取ったロックは、プロセスの終わりまで持たず、呼び手へ返して後始末に載せさせる |
| `other_views` | `progress/lane/machine.py` | 新設 | `(own_id: str, places: Iterable[tuple[str, str]]) -> tuple[list[PlanSide], dict[str, Place]]` | ほかの計画の畳み込みと、読めなかった計画の ID からその所在（`plan_id`・`cwd`・`plan`）への対応を返す。索引・登録簿で初めて見つけた計画も、読めなければ所在を返す |
| `observe_cycle` | `progress/plan/touches.py` | 新設 | `(spec: dict[str, Any], memory: Memory) -> dict[str, Any]` | 観測の 1 周（設計の記録 → 比較 → 差分の記録 → 差分の記録を書いたときだけもう一度比較） |
| `record_designs` | 同上 | 新設 | `(ctx: Cycle) -> None` | 不変条件 I1 の 1〜3 を満たし、ドキュメントレビューが済んで記録の無い行へ、設計の触る場所を記録する |
| `record_diffs` | 同上 | 新設 | `(ctx: Cycle) -> None` | PR の一覧の差分を読み、読み残しの組の変えたファイルを記録し、最後の観測を書く |
| `compare` | 同上 | 新設 | `(ctx: Cycle, others: Optional[Sequence[PlanSide]] = None) -> list[PlanSide]` | 比べ直す組の知らせと比較済みの事象番号を 1 つのトランザクションで書く（I7）。`others` を渡すと、ほかの計画を探さず読み直さずにそれを相手にする（最後の観測を書いていない周の 2 回目の比較）。`others` が `None` なら探して読み、`fresh: true` で書く。読んだほかの計画を返す |
| `gh_api` | 同上 | 新設 | `(cwd: Path, path: str, *flags: str, timeout: float) -> str` | `gh api` を打ち、標準出力を返す。`timeout` は呼び手が渡す周の締め切りまでの残り秒数 |
| `assign` | `progress/plan/touches_decide.py` | 新設 | `(pulls: Sequence[Pull], rows: Mapping[RowKey, RowTarget]) -> dict[RowKey, list[Pull]]` | 行へ振り分け済みの番号（`RowTarget` が持つ `pulls`）、文脈の `design_pr`、（同じリポジトリの）head のブランチ、base の順の優先で、PR を 1 つの行へ振り分ける |
| `pick` | 同上 | 新設 | `(pending: Sequence[Pending], limit: int) -> list[Pending]` | 終わった行を先に、残りは更新の古い順に、上限まで選ぶ |
| `is_final` | 同上 | 新設 | `(listed: bool, since: Optional[datetime], ended_scan: Optional[datetime], remaining: int) -> bool` | I6 の 3 条件。`listed` は、その周に全ページと確認の読み直しを読め、読み直した 1 ページ目が設計文書の I6 の 1 の 2 つの場合のどちらかに当たったか。2 つの場合とは、1 ページ目の件数が上限の 100 件に満たない（空の一覧を含む）か、更新時刻が走査の開始の時刻より前の PR が 1 本以上あるかである。呼び手の `record_diffs` が求めて渡す。`since` はこの周で進める前の読み取り済み時刻、`ended_scan` は終わりの後の走査の時刻で、どちらも GitHub の時計。`since` が `ended_scan` 以上のときだけ 2 つ目の条件を満たす。`ended_scan` が無ければ偽 |
| `counted` | 同上 | 新設 | `(failures: int, failed: bool, attempts: int) -> tuple[Optional[int], bool]` | 書く失敗の回数（書かなければ `None`）と、上限に届いたか（I9） |
| `notices` | 同上 | 新設 | `(view: PlanView, overlaps: Sequence[Overlap], dirty: Collection[RowRef], reorderable: Mapping[RowRef, bool], reordered: Collection[tuple[RowRef, RowRef]]) -> Notices` | I4 で閉じる知らせ・開く知らせの中身・`design_overlaps` を決める |

- `observe_cycle`
  - 事前条件: 計画が動いている
  - 1 回目の `compare` は `record_diffs` の前に呼ぶ。設計の重なりの比較と `seen` の更新を、差分の取得（最大 `fetches` 本）で遅らせないためである。2 回目の `compare` は、`record_diffs` が `touches_found` を 1 件以上書いた周だけ呼ぶ
  - 2 回目の `compare` は、最後の観測（`final: true` か上限に届いた `files: null`）を書いた周とほかの周で、読み直す情報を分ける
  - ほかの周の 2 回目の `compare` は、対象と読み直す情報を 1 回目より絞り、`touches_compared` を `fresh: false` で書く
    - 比べ直す自分の行は、自分の計画とレーンのステートマシンで、1 回目に進めた `seen` より後に事象のある行だけである。この周に差分の記録を書いた行と、1 回目と 2 回目の間にオーガナイザーが設定を変えた行が入る
    - 相手は、1 回目で読んだほかの計画の畳み込み（`PlanSide`）と、`Memory` のリポジトリの名前を使い回す。マシンの索引と中継の登録簿は探さず、ほかの計画の DB も読み直さない。1 回目の後にほかの計画で起きた事象は、その計画の `seen` を 1 回目の値のまま書くので、次の周の 1 回目で比べる
    - 読み直すのは自分の計画の畳み込みだけである。I7 のため、知らせと `seen` を書くトランザクションの中で読み直す
    - 費用は、自分の計画の DB の読み出し 1 回と追記のトランザクション 1 回である。プロセスの起動、GitHub の呼び出し、ほかの計画の DB の読み出しは増えない
  - 最後の観測を書いた周の 2 回目の `compare` は、`others` を渡さずに呼び、1 回目と同じくマシンの索引・中継の登録簿・`places` からほかの計画を探して読み直す。`touches_compared` は `fresh: true` で書き、比べ直す組が無くても書く。このため、計画は次の観測の周を待たずに完了を記録できる（設計文書の I6）。この比較の中で完了の判定が真になれば、耐久ワークフローは `Sleep` を挟まずに次の読み直しを打ち、そこで観測より先に完了を判定する（上の「耐久ワークフローへの組み込み」の `settled`）。この比較が衝突か締め切りで打ち切られたときは、次の周の 1 回目の比較（いつも `fresh: true`）が比べ直し、その比較で完了の判定が真になれば、同じく待たずに完了を判定する。費用は、マシンの索引と登録簿のファイルの読み出し 1 回と、ほかの計画の DB の読み出しを読めた計画の数だけ足したものである。ほかの計画が無ければ DB の読み出しは増えない。プロセスの起動と GitHub の呼び出しは増えない
  - 1 回目の `compare` は、いつも `fresh: true` で書く
  - 別の計画の終わった行を相手に残す期間は、設計文書の「重なりの知らせの組の規則」の「相手に残す条件」に従う。自分の行が自分の最後の差分を比べ終えるまで（自分の行が実行中か、`fresh_seen` が自分の行の `final_seq` に届いていない間）は、相手の最後の観測まで `seen` が進んでいても、相手の行を外さない。相手の計画が `owed` に残っている間も、持ち越した比較を終えるまで相手の行を外さない
  - 観測の対象は、`kind: sprint` でスプリントを持つ行のうち、実行中か「終わって `final_seq` が無い」もの
  - 行のスプリントの定義と事象を読み、次の 3 つを得る
    - 工程「ドキュメントレビュー」が終了したか
    - 文脈の `branch` と `design_pr`
    - 段階 `implement` に入ったか（段階 `implement` の工程のうち、状態が未着手でも無効でもない工程が 1 つ以上あるか）
  - 行のリポジトリは、レーンの `repo`（クローンの絶対パス）か、無ければ耐久ワークフローの作業ディレクトリ。`<所有者>/<リポジトリ>` は、クローンの宣言済みのリモートの URL から `git.Git(clone).remote_repo()` でクローンのパスごとに 1 回だけ読み、`Memory` に持つ（GitHub には問わない）。読めなければ（`GitError`）、設計文書の「重なりの知らせの組の規則」のとおり、クローンの絶対パスをリポジトリの値にし、その行の設計の記録と最後の観測を理由付きの `files: null` で書く。`compare` はこの値をほかの計画のレーンのクローンにも使う。ほかの計画のレーンで `lane_repo` が無ければ、その計画の所在の `cwd` をクローンとする
  - 副作用: `gh`、計画のステートマシンへの追記
- `record_designs`: 対象は、レーンに印があり、`kind: sprint` で、`mode_of(row)` が `design_modes` にある行（`designing` の条件のうち記録の有無を除いた 3 つ）。ほかの行は設計の資料を読まず、記録も書かないので、`row_scope` は設定の値を返す
- `assign`: 設計文書の決定 6 の 4 段の優先で、PR ごとに 1 つの行を選ぶ。段ごとに当たる行を求め、最も上の段の行を採る。同じ段に 2 つ以上あれば（レーンの名前, 行のキー）の辞書順で先の行を採る。`rows` の並びの順は結果に影響しない。`RowTarget` は `pulls`・`design_pr`・`branch`・スプリントブランチを持つ
- `record_diffs`: `assign` の結果のうち `PlanView` の行の `pulls` に無い PR は、ファイルを読めたかに依らず、その周の `touches_found` の `pulls` に載せる。読み終えた組が無ければ `files: []`・`from: []` で書く
- `record_diffs`: PR の一覧の読み方、読み残し、ファイルの読み方と head・マージ先の読み直し、一覧の読み取り済み時刻、途中で止めた走査の続け方は、設計文書の決定 6 のとおり。通常の一覧の取得は、リポジトリごとに 1 周あたり `pages` ページまでとする。最後の観測を確認する周（I6 の 1）は、その上限とは別に、全ページを読んだ後に一覧の 1 ページ目を 1 回読み直す。読み直しでは、更新時刻が走査の開始の時刻と等しいか後の PR を `assign` で振り分けて読み残しに足す。時刻はどちらも秒の単位なので、等しい時刻も含める。走査の開始の時刻は `gh api -i` の応答の `Date` ヘッダから取る。1 周の 1 リポジトリの追記は、行ごとに 1 件の `touches_found` にする
- `record_diffs`（確認が進まない周）: 全ページを読めたが、読み直した 1 ページ目が 100 件ちょうどで、どれも走査の開始の時刻と等しいか後なら、`final` を書かず、リポジトリの読み取り済み時刻をその周の走査の開始の時刻へ進める。そのリポジトリの最後の観測の済んでいない終わった行ごとに、読み終えられない周として `touches_retry`（`source: diff`）の回数を 1 つ増やし、理由を「確認の読み直しが進まない」にする。上限に届いた行は、その理由とリポジトリを持つ `files: null` で最後の観測を書く（設計文書の I6 の表）
- `compare`: ほかの計画は、マシンの索引と中継の登録簿の所在に、記録した所在（`PlanView.places`）を足して読む。計画が完了すると索引から外れるため、終わった行の最後の観測を、比べる前に見失わないようにする。再起動で消えないように、所在は `touches_compared` の `places` に書く
  - `places` に無い計画を見つけた周は、重なりが無くても、その計画の DB を読めなくても `touches_compared` を書く
  - `other_views` は、読めなかった計画の ID と所在も返す。`compare` は、読めなかった計画の所在を、`owed` と同じトランザクションの `touches_compared` の `places` に書く（索引・登録簿で初めて見つけ、まだ一度も読めていない計画を含む）。読めない間に相手が完了して索引と登録簿から消えても、記録した所在から DB を開き直すためである。`compare` は、読めなかった計画が `owed` に無ければ、進める前の自分の `seen` を境界とし、`failures: 1` と理由を付けて `owed` に足す。`owed` にあれば、境界を変えずに、その周で初めて読めなかったときだけ `failures` を 1 つ増やし、理由を書き換える（同じ周の 1 回目と 2 回目の両方で読めなくても 1 回）。読めた計画が `owed` にあれば、その計画との組だけ境界を比較済みの事象番号の代わりに使う。`dirty`、`notices` に渡す `scope_log` の範囲、`ordered_since` の `seq` のどれも境界から求める。比べ終えた計画は `owed` から外し、その値を同じトランザクションの `touches_compared` に書く
  - 完了した計画を `places` から外すのは、次の 3 つがそろった周だけである。(1) その計画が完了している。(2) その計画の最後の事象まで比べ終えた。(3) その計画の行がどれも、設計文書の「重なりの知らせの組の規則」の「相手に残す条件」から外れた。(3) には、自分の行が自分の最後の差分を比べ終えた（自分の行が終わり、`fresh_seen` がその行の `final_seq` に届いた）ことと、その計画が `owed` に無いことが入る。`owed` に残る計画の行は、持ち越した比較を終えるまで、`overlap_pairs` に渡す相手からも外さない。(1) と (2) だけで外すと、相手が、自分の最後の観測を書く周の 1 回目の比較より前に完了した順序で落ちる。その周の 1 回目の比較で相手の最後の事象まで読んで `places` から外すと、相手は索引からも消えているので、2 回目の比較で相手を見つけられない。そのため、自分の最後の差分を相手と比べず、同じファイルを変えていても知らせが出ない。読めない所在は残して次の周で読み直す
- `notices`
  - 「新しく重なり始めたファイル」は、`overlaps` の `scope_files` のうち、次の 3 つのどれかに当たるもの
    - `view.design_overlaps` の同じ組に無い
    - `view.scope_log` の比較済みより後の変更を行ごとに順に当てると、途中のどこかで重なりが途切れていた。途切れたかは、要素の種類で見る。`label` が実ファイルのパス（規則 1〜3）なら、自分の行の触る場所のどれかがそのパスを含み（`touches_meet` に、そのパスをリテラルとして渡す）、相手の行も同じであることを、各時点で確かめる。`label` が宣言の組（規則 4）なら、自分の行の触る場所が `own` の値を、相手の行の触る場所が `other` の値を、`_norm` でそろえた値として持ち続けていることを確かめる。そのため、重なりの続く組の片方に無関係なパスを足しても、途切れたとはみなさない
    - 比較済みより後に、組の間に前後の鎖があった時点がある（呼び手の `compare` が `ordered_since` で求め、`reordered` の組の集まりとして渡す）
  - `reorderable` は、組の両端が同じ計画のときだけ、未着手か、実行中で段階 `implement` に入っていない行のレーンを載せる。別の計画の組は空にする
  - 比べ直さなかった組の `design_overlaps` は引き継ぎ、重なりが無くなった組と、前後の鎖ができて相手から外れた組は `files: []` にする。`after` を変えた事象が比較済みより後にあれば、`compare` は自分の計画の行をすべて `dirty` にする

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `gh_api` | GitHub を読めない | `gh` の非 0 終了、出力が形に合わない | `gh_api` | `FetchError` を投げる | `run.log` に 1 行 | 次の周で読み直す |
| `record_designs` | 取得の失敗 | `DocsUnreadable`・`FetchError` | `record_designs` | 再試行（`touches_retry`。上限で `files: null`） | 同上。`files: null` の理由は事象に残る | 回数は DB にあり、再起動をまたぐ |
| `record_designs` | 必要な記載が無い、`design_pr` が無い、未マージ | `Scope.files` が `None` など | 同上 | `files: null` を 1 度だけ書く | 事象の `reason` | 同じ行は読み直さない |
| `record_diffs` | 一覧・ファイル・head とマージ先の読み直しの失敗、head かマージ先の変化 | `FetchError`、head かマージ先の不一致 | `record_diffs` | 読み残しに残して再試行。終わった行は I6 の表の区分で失敗に数える | `run.log` に 1 行 | 次の周で読み直す |
| `observe_cycle`・`compare` | クローンのリポジトリの名前を読めない | クローンが無い、宣言したリモートが無い、URL が GitHub でない（`GitError`） | `observe_cycle` | クローンの絶対パスをリポジトリの値にして比較を続け、`seen` を進める。自分の計画の行は、設計の記録と最後の観測を理由付きの `files: null` で 1 度だけ書く | `run.log` に 1 行。`files: null` の理由は事象に残る | 打ち直した耐久ワークフローが名前を読み直す。`files: null` を書いた行は読み直さない |
| `compare` | ほかの計画を読めない | DB が無い・形が違う・相手ごとの締め切り（相手の `budget`）までにその DB の接続かロックを取れない（`StoreBusy`。PostgreSQL の `ConnectionTimeout` と取り消しを含む）・DB へ繋げない（`StoreUnreachable`）・前の周に置き去りにしたスレッドが残っている・相手の `budget` 秒も残らず開かなかった | `other_views` | その計画を飛ばして続け、自分の `seen` は進める。その計画が `owed` に無ければ、進める前の自分の `seen` を境界として足す。周ごとに `failures` を数える | `run.log` に 1 行。上限に届いたまま完了した計画は、`plan_completed` の `unverified` と計画の状態の表示に出る | 次の周で読み直す。読めた周に、その計画との組だけ境界から比べ、比べ終えたら `owed` から外す。上限に届くまで計画は完了しない |
| `compare`・`record_designs`・`record_diffs` | 周の締め切りに届いた | 読み出しか追記を始める前に残り時間が無い、自分の DB の接続か追記の待ちが締め切りに届いた（SQLite の `busy_timeout`、PostgreSQL の接続の `ConnectionTimeout`、スレッドの待ち、取り消し。どれも `StoreBusy` に読み替える） | `compare`・`record_touches` | 何も書かずに打ち切る。ほかの計画の DB の待ちが相手ごとの締め切りに届いたときは打ち切らず、その計画を読めないとして続ける（上の行） | `run.log` に 1 行。耐久ワークフローは止めない | 比較済みの事象番号と `owed` が進まないので、次の周の 1 回目の比較が同じ範囲を比べる。書けなかった設計の記録は次の周に読み直し、書けなかった差分の取得結果は `Memory` に残して次の周の最初の追記で書く |
| `observe_cycle` | 書き込みの衝突・断り | `store.Conflict`・`store.StoreBusy`・`model.Refused`（計画が止まった） | `observe_cycle` | この周を打ち切る | `run.log` に 1 行 | 比較済みの事象番号が進まないので次の周で同じ比較をする |

どの失敗でも耐久ワークフローは止めず、レーンの起動と生死の判定は続ける。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `parallel-run.touches` | 設定 | `contracts/limits/parallel-run.touches.json` | `interval: 300`、`fetches: 20`、`pages: 10`、`seconds: 60`、`attempts: 3`、`skew: 300`、`peer_wait: 2`。`read_by` は `ndf.progress.plan.run`・`ndf.progress.plan.touches` |
| `Memory` | 型。リポジトリごとの一覧の読み取り済み時刻、途中で止めた走査（その走査の開始の時刻と、次に読むページの番号）、行ごとの読み残し、行ごとの終わりの後の走査の時刻（行が終わったと観測した周の、一覧の 1 ページ目の `Date`）、クローンのパスごとのリポジトリの名前 | `progress/plan/touches.py`（モジュールの中の、計画の ID ごとの辞書） | 空。プロセスを起動し直すと消え、最初の周が決定 6 のとおり作り直す |
| `ApiDocs(cwd, repo, commit)` | `Docs` の実装。`git/trees` で `issues` の一覧、`contents/<パス>?ref=<commit>` を `Accept: application/vnd.github.raw+json` で本文 | 同上 | — |
| `Touches` | 手の型 | `progress/plan/run_decide.py` | — |
| `RunState.observed` | 読み直しの回数 | 同上 | 0 |
| `RunState.touched` | 最後に `Touches` を打った読み直しの回数 | 同上 | -1 |
| `touches_overlap` | リクエストの `kind` の定数 | `progress/lane/rules.py`（`touches_wait` と `notices` が読む） | — |

`attempts: 3` は `parallel-run.launch` の打ち直しの回数と同じ値である。`peer_wait: 2` の理由は、上の「耐久ワークフローへの組み込み」に書いた。`skew: 300` は、最初の周の一覧の境界（最も早く始まった行の開始の時刻から引く）にだけ使う。行の開始は手元の時計、一覧の時刻は GitHub の時計なので、境界を幅の分だけ安全側へ遡る。値は観測の間隔と同じで、ずれが幅に収まる限り読み落とさない。代わりに、最初の周に読む一覧が、最大 300 秒ぶん増える。最後の観測の確かめは GitHub の時計どうしで比べるので、幅を使わず、完了の時期も遅れない（終わった後の 2 周目）。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 観測と、オーガナイザーの `ndf lanes set`・`request close` | 計画のステートマシン | 追記は `lane.lock_plan` と事象の番号の確かめ（`append_events`）。`compare` は同じトランザクションで読み直してから書く | 読んだ後に変わっていれば衝突になり、次の周でやり直す |
| 観測と、レーンの conductor の行の開始・終了 | レーンのステートマシン | 観測は読むだけ | 比較の後に始まった行は、`seen` に無い番号なので次の周で比べる |
| 観測の途中の中断 | 事象の追記 | — | `from` に載った（リポジトリ, PR, マージ先, head）は読み直さない。知らせは I4 の突き合わせで重ならない |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `observe_cycle` | 読めなかった対象（行・PR の番号・理由の 1 行）、飛ばした計画 | 標準エラー（切り離した実行では `run.log`） | 認証の値、本文の中身 |
| `observe_touches` | 記録した件数・知らせの件数 | 耐久の記録（ステップの戻り値） | ファイルの一覧 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `observe_touches` | `run.py` の `observe`・`report` | 定義を読んだ | 同じ耐久ステップの形にする |
| `record_touches` | `plan/__init__.py` の `_append`・`lane.lock_plan` | 同上 | 2 つを使う |
| `other_views` | `machine.discover`・`indexed`・`read_lanes` | 定義を読んだ | 所在の解き方を使う。`read_lanes` はレーンの名前だけを返すので、畳み込みを返す関数を足す |
| `observe_cycle`・`record_designs` | `design_results.scope_of`、`command.read_current`、`model.fold` | 定義を読んだ | 使う |
| `record_diffs`・`gh_api` | `adapters/github.GitHub.rest` | `adapters/github.py` の関数の一覧を読んだ | 使わない。設計文書が `gh api` で読むと定めており、応答の `Date` ヘッダが要る |
| `compare` | `table.open_request`・`close_request` | 定義を読んだ | 使う |
| `assign`・`pick`・`is_final`・`counted`・`notices` | `run_decide.py`、`rules.py` | 全関数の一覧を読んだ | 当たる部品は無い |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `decide` | 5 回に 1 回 `Touches`。同じ読み直しでレーンの起動か知らせの手があれば、それらを先に返してから `Touches` を返し、`Touches` の結果の後は `Sleep(poll − spent)`。`spent` が 45 秒なら 15 秒、`poll` 以上なら 0 秒。`settled` が真の結果の後は `Sleep` を返さずに次の読み直しを返し、その読み直しで完了の手を返す | `touches_every` が 0 なら返さない。同じ読み直しで 2 回目の `Touches` を返さない。`settled` が真でも完了の条件がそろわなければ、その読み直しの後は通常の `Sleep(poll)` に戻る | 止めた計画では返さない |
| `snapshot_of`・`complete_plan` | `final` があり、`fresh_seen` が届いていれば完了。`owed` の計画が上限に届いて完了すると、`plan_completed` の `unverified` にその計画の ID と理由が載る | 入力に `touches_every` が無ければ求めない | 無ければ完了しない |
| `observe_cycle` | `gh` を差し替えて 1 周の記録と知らせ。差分の取得を始める前に、設計の記録までの `seen` が書かれている。`settled` は、比較の追記の中で読み直した畳み込みが完了の判定を満たした周だけ真になる。計画の 2 つの行が別々の周に終わると、先に終わった行の最後の観測を書いた周は偽で、後の行の周は真になる。最後の観測を書いた周の 2 回目の比較が締め切りで打ち切られると偽で、次の周の 1 回目の比較が書き終えると真になる。`owed` の相手が復旧して比べ終えた周の 1 回目の比較でも、ほかの完了の条件がそろっていれば真になる | 打ち直しで知らせが増えない。1 回目の比較の後に差分の記録を書き、2 回目の比較が打ち切られた周は、1 回目の比較で完了の判定が真でも `settled` は偽 | 追記の衝突で打ち切り、次の周で比べる。自分の DB への接続が `ConnectionTimeout`（偽物の接続で投げる）になると、その周だけを打ち切り、耐久ワークフローは止まらない |
| `record_designs` | 設定を置き換える。印の無い行は、設計 PR がマージ済みでも読まず、比較は設定の値になる | 上限の 1 回前の失敗と再起動。`record_touches` に周の締め切りが渡る。追記が締め切りで `StoreBusy` になると、事象も失敗の回数も書かず、次の周に同じ行を読み直す | 記載が無ければ 1 度だけ `files: null` |
| `record_diffs` | ファイルと名前を変えた元のパス。確認の周の走査の間に 1 ページ目へ動いた PR を、読み直しで読み残しに足す | 101 件の一覧、取得の上限。ページの上限に届いた走査は、次の周に続きのページから読み、読み終えた周に読み取り済み時刻を続けた走査の開始へ進める。時間の上限に届いた周は新しい呼び出しを始めない。GitHub の呼び出しは、周の締め切りから自分の `budget` を引いた時刻より後に始めない。差分の取得の後の追記が締め切りで `StoreBusy` になると、読み終えた組は `Memory` に残り、読み取り済み時刻は進まず、次の周は GitHub を呼ばずに（呼び出しを数えて確かめる）その組を最初の追記で書く | head の変化、読む間のマージ先の変化、記録の後にマージ先だけが変わった PR は読み直す、読み残しの間にマージ先を変えて `Memory` を空にしても同じ行で読む、ページの失敗 |
| `compare` | 知らせと `seen` が同じトランザクション。最後の観測を書いた周の 2 回目の比較は、ほかの計画を読み直して `fresh: true` で書き、計画が次の観測の周を待たずに、次の読み直しで完了する（Task 5）。設計文書のテスト設計の「I6（2 つの計画が同じ周に終わる）」の (a)・(b) の順序で、少なくとも一方に知らせが開く。最後の観測を書いていない周の 2 回目の比較は、索引・登録簿・ほかの計画の DB を読まず（読み出しを数えて確かめる）、1 回目より後に事象のある自分の行だけを比べる。最後の観測を書いた周の読み出しは、ほかの計画が無ければ索引と登録簿の 1 回だけ、K 件あれば DB の読み出しが K 回増える（数えて確かめる）。読めなかった計画を再び読めた周に、境界より後に変わった自分の行がその計画の行と比べられ、`owed` から外れる。読めない間に重なりを解いて戻すと、再発として知らせが開く | 相手を 1 回読んだ後に `Memory` を空にし（再起動）、相手が完了して索引から消えても、記録の所在から最後の観測を読んで知らせを開く。別の計画 B が、自分の最後の観測を書く周の 1 回目の比較より前に完了して索引から消える順序で、1 回目の比較が B の最後の事象まで読んでも `places` に B が残り、2 回目の比較が B を読み直して、同じファイルを変えた組の知らせが開く。最後の観測を書いた周の 2 回目の比較で B の DB を読めないと、`owed` に B が残って完了せず、次の周に読めれば比べてから完了する。A が B の最後の観測を読んだ後、A の最後の観測を書いた周の比較で B の DB を読めず、A の `fresh_seen` が A の最後の観測に届く順序でも、B の DB が復旧した周に B の行が相手に残り、A の最後の差分と B の行が比べられて、同じファイルを変えた組の知らせが開く（`owed` の条件を外すと落ちる）。初めて見つけた計画 C の DB を読めなかった周に、C の所在が `owed` と同じ `touches_compared` の `places` に書かれる。その後 C が完了して索引と登録簿から消え、C の DB が復旧すると、記録の所在から C を読んで比べ、`owed` から外れる（読めた所在だけを `places` に書くと落ちる）。締め切りの残りが 0 になった時点（時計を差し替える）で、DB の読み出しと追記を始めずに打ち切り、次の周に同じ範囲を比べる。時計を差し替え、ほかの計画の DB を開く関数を、1 件目の計画では待たずに `StoreBusy` を投げる偽物に差し替える。このとき、1 件目の計画に渡した締め切りが「今から相手の `budget` 秒後」と「周の締め切りから自分の `budget` 秒前」の早い方であること、1 件目が `owed` に入って `failures` が 1 増えること、2 件目の計画との比較と自分の追記が続くことを確かめる。相手の `budget` 秒も残らない時計では、残りの計画を開かずに `owed` に入れ、追記は打つ。`budget` は、SQLite の URL で `peer_wait`、2 ホストの PostgreSQL の URL で `peer_wait + 8` になる。2 ホストの PostgreSQL の相手は、既定の `peer_wait` と時計を少し進めた状態でも、表のバージョンの確かめと読み出しの 2 本の接続を張り、比べ終えて `owed` に入らない。ほかの計画の DB を開く関数が `ConnectionTimeout` を投げる偽物なら、その計画は `StoreBusy` として `owed` に入り、比較は続く。同じ計画を毎周 `StoreBusy` にすると、`failures` が上限に届き、計画が完了する。SQLite では、接続を張る関数を差し替えて、時計を進めながら 2 本の接続を張り、それぞれの `PRAGMA busy_timeout` がその時点の残り時間であることを、打った文の記録で確かめる。`state.lock` と DB の実ファイルのロックを別のハンドルで排他に取っておくと、待たずに `StoreBusy` になる（ファイルのロックは待たずに断られるので、実時間の待ちは入らない）。SQLite で、`keep=False` で開いた相手の保存先は、`Store` を閉じた後に別のハンドルで `state.lock` を排他で待たずに取れる。自分の保存先は、比較の後も共有のロックが残る。PostgreSQL では、スレッドの待ちと接続を差し替えて確かめる。待ちがすぐに時間切れを返す偽物では、呼び出し元が `StoreBusy` を受けて続き、取り消しが 1 回送られる。取り消しが効かない偽物（`cancel_safe` は成功するが文は戻らない）でも、呼び出し元は締め切りで続き、その保存先の次の操作は始めずに「読めない」になる。締め切りが文と文の間に来る時計では、次の文もコミットも送られず、追記は書かれない。`connect_timeout` には 2 が渡る。`57014` の誤りと、`deadline` を渡した操作の `ConnectionTimeout` は `StoreBusy` に、`deadline` の無い操作の `ConnectionTimeout` は `StoreUnreachable` に読み替わる。どのテストも、実際の `busy_timeout`・ロック・接続・スレッドの待ちが切れるのを待たない | 読めない計画を飛ばす |
| `gh_api` | 標準出力を返す | `-i` のヘッダと本文の分離。締め切りの 1 秒前に始めた呼び出しには 1 秒の時間切れが渡る（時計と起動を差し替えて確かめる） | 非 0 と時間切れで `FetchError` |
| `record_touches` | 追記する | — | 番号が違えば `Conflict` |
| `other_views` | 自分の計画を除く | 同じ計画の 2 つの所在は 1 回 | DB の無い所在を飛ばし、その計画の ID と所在を読めなかった側に返す。索引で初めて見つけた計画でも所在を返す |
| `assign` | base と head の振り分け。初回の観測の前に行 A の設計 PR のマージ先を行 B のスプリントブランチへ変えると A だけ。`rows` の並びを入れ替えても同じ。振り分け済みの PR は、マージ先を変えても同じ行。観測の対象の別の行のブランチへ付け替えても元の行だけ。元の行が `rows` に無ければブランチで振り分ける | `doc_prs: base` の設計 PR | フォークの同名ブランチは振り分けない |
| `pick` | 終わった行が先 | 上限ちょうど | — |
| `is_final` | 3 条件で真 | `since` が `ended_scan` と等しければ真、1 秒前なら偽。`ended_scan` が無ければ偽 | 一覧を読めない周、確認の読み直しを読めない周、ページか時間の上限で走査を続けた周は偽 |
| `record_diffs`（確認の読み直し） | PR が 1 本も無いリポジトリで、行が終わると、空の一覧を読み切った周に `listed` が真になり、`final: true` が書かれる | 時刻を固定した入力で、1 ページ目の応答の `Date` と同じ秒に更新された未読の PR が 2 ページ目から 1 ページ目へ動くと、読み直しで読み残しに足され、その周は `final: true` を書かない。1 ページ目が 100 件ちょうどで、どれも `Date` と等しいか後なら `listed` は偽。その周は読み取り済み時刻を走査の開始の時刻へ進め、`touches_retry` を 1 つ増やし、次の周の走査は、その時刻と同じか、それ以降に更新された PR を読む。読み直した 1 ページ目に入り切らなかった、`Date` と同じ秒に更新された PR が 2 ページ目にあると、次の周の走査がその PR を読んで読み残しに足す（境界を厳密な `>` で比べると落ちる）。これが上限の回数続くと、理由「確認の読み直しが進まない」の `files: null` が書かれる | — |
| `counted` | 失敗で 1 増える | 成功は、前に失敗があるときだけ 0 を書く | 上限で真 |
| `notices` | 新規・追加・開き直し。別の計画の組は `reorderable` が空。glob どうしの重なりが続く組の片方の触る場所に無関係なパスを足しても、新しく重なり始めたとはしない | 観測を挟まない再発、回答済みの継続 | 同じ重なりでは何も書かない |

## 計画の書き方・規約と、オーガナイザーの手順

満たす決定: 決定 3・7・9、受け入れ条件 #4295-2・#4295-5

| ファイル | 変える中身 |
| --- | --- |
| `contracts/workflow/parallel-plan.schema.json` | `$defs/lane` に任意の `touches_from_design`（真偽値）を足す |
| `skills/issue-plan-strategy/references/parallel-plan.md` | キーの表に `touches_from_design` を足す。ドキュメントレビューの工程を持つモードのスプリントのレーンに付けること、`touches` には予想する範囲を書くこと、粗い範囲の重なりを避ける `after` を付けないことを書く |
| `skills/development-workflow/references/parallel-checks.md` | I13 の行を、行の触る場所（設計の記録かレーンの設定）を比べ、設計中の行を外す、に直す |
| `skills/development-workflow/references/parallel.md` | 知らせの表に `request_opened`・`touches_overlap` を足す。`reorderable` のレーンへ `after` を足すか、そのまま進めて base-sync で直すかを決めて閉じる。`reorderable` が空の組は base-sync で直す。`touches_overlap` の知らせは、閉じなくても計画が完了する |
| `skills/design/references/design-template.md` | 触るファイルの列の決まりに `` `<パス>::<名前>` `` の書き方（1 つの名前を 1 つのバッククォート）を足す |
| `skills/development-workflow/references/agent-layers.md` | レビューの単位のプランを組むとき `--set design_pr=<番号>` を渡すと `touches` が補われ、渡さないと直列になる、を足す |
