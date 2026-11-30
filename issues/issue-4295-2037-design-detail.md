# #4295 #2037 の詳細設計: 触るファイルと関数での重なりの判定と、変えたファイルの知らせ

設計文書 [issue-4295-2037-design.md](./issue-4295-2037-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。データの形・知らせの組の規則・設計の読み方の表は設計文書が持ち、ここでは指すだけにする。

- 不変条件の番号 `I1`〜`I9` と「決定」は、設計文書の番号である
- `Value <番号>` は、プロジェクトの判断基準（`.ndf/mvv.md`）の項目である。一覧は設計文書の「決定の記録」の冒頭にある（例: Value 2 は「安く使える」、Value 5 は「速く届く」）
- 単位は、行の作業をレビューのために分けたまとまりである。単位の触る範囲（`touches`）は、担当タスクの `files` の和を指す。行の触る場所は、並列の計画が行ごとに持つ値（設定の値か設計の記録）で、単位の触る範囲とは別である
- 規則 U4 は、単位の確かめの規則である。前後の決まらない 2 つの単位が同じ箇所を触ると誤りにする
- 文脈は、スプリントのステートマシンが持つ、工程の入力と出力の値（`design_pr`・`branch` など）である
- 手は、耐久ワークフローが次に打つ操作の 1 つである。開発ループは、行のうちスプリントでないものである。conductor はレーンの作業を進める AI である
- `I13` は、並列の計画の既存の検査の番号である。同時に動きうる別のレーンの行どうしで触る場所が重なり、どちらを先にするかが決まっていなければ誤りにする（手順書 `skills/development-workflow/references/parallel-checks.md`。設計文書の「今の姿」）
- 「印」は、断りが無ければ、レーンの任意の真偽値 `touches_from_design` が真であることを指す。PostgreSQL の接続の `application_name` に載せる値は「接続の印」と呼び、「印」と区別する
- レーンは並列の計画の中で同時に進める開発作業の列、行はレーンが順に進める作業 1 件（`kind: sprint` のスプリントか、開発ループ）を指す。表の行とは別の語である。オーガナイザーは並列の計画のまとめ役の AI である（設計文書と要求仕様の冒頭）
- 「知らせ」は、計画に開くリクエスト（`kind: touches_overlap`）として書く。回答して閉じるのはオーガナイザーである（設計文書の「重なりの知らせ」）
- 「版」は、設計 PR がマージされたコミットを指す（リリースの版数ではない）
- 受け入れ条件は `#4295-1` のように「課題-番号」で書く
- 「読み直し」は、耐久ワークフローが計画を読み直す 1 回（`parallel-run.poll`、既定 60 秒ごと）である。「周」は、読み直しの何回かに 1 回打つ観測の 1 回（`parallel-run.touches` の `interval`、既定 300 秒ごと。下の「観測を急ぐ条件」に当たる間は読み直しのたび）である
- 「最後の観測」は、行が終わった後に PR の差分を取りこぼしなく読み、`final: true` を付けて記録することである。読み終えられない周が上限の回数続けば、`files: null` で記録して終える。条件は設計文書の「最後の観測」にある
- 「マシンの計画の索引」（以下「マシンの索引」）は、このマシンで動いている計画の所在（計画の ID・作業ディレクトリ・計画の名前）を、状態の保存先の `parallel/plans/` に 1 計画 1 ファイルで書いたものである。起動の許可が通ったときに書き、耐久ワークフローが終わるときに消す。「中継の登録簿」は、セッションを起動して見張る `ndf relay` のプロセス（ラッパー）の一覧である。どちらも今ある仕組みである
- パスは、断りが無ければ `plugins/ndf/` からの相対である。地図の表だけはリポジトリの根からの相対で書く

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
plugins/ndf/
├── src/ndf/
│   ├── core/            design_results.py*  durable.py  route/__init__.py
│   │   └── plan/        queue_decide.py  units_decide.py  units_files.py  review_units_decide.py  inputs_decide.py
│   ├── adapters/        git.py
│   ├── contracts/       limits.py
│   ├── domains/         materials/collect.py
│   └── progress/        definition.py  store.py  units_invoke.py  units_read.py*  units_conflict.py*
│       ├── lane/        types.py  fold.py  rules.py  __init__.py  machine.py  launch.py
│       └── plan/        __init__.py  run.py  run_decide.py  touches.py*  touches_decide.py*
├── contracts/
│   ├── workflow/        progress.json  parallel-plan.schema.json  review-units.schema.json
│   ├── schemas/         limits.schema.json
│   ├── limits/          parallel-run.touches.json*
│   └── templates/       impl.json  params.json  unit-base-sync.json*
├── skills/              design/ implementation-plan/ development-workflow/ issue-plan-strategy/
└── tests/
```

依存の向き: `core/plan/queue_decide.py` は `progress` と `domains` を読まない。`units_decide`・`units_files`・`design_results` がこれを読む。`progress/lane` は `progress/plan` を読まず、`progress/plan/touches.py` が `lane`・`touches_decide`・`design_results` を読む。`touches_decide.py` は `lane` の型と `rules` だけを読み、DB とプロセスを読まない。どの向きにも循環は無い。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/core/plan/queue_decide.py` | 変更 | `<パス>::<名前>` を分けて重なりを決める | — | モジュール | 新設: `split_symbol`。変更: `contains` |
| `plugins/ndf/src/ndf/core/plan/units_decide.py` | 変更 | 規則 U4 を触る範囲の判定にする | `queue_decide` | モジュール | 変更: `_u4` |
| `plugins/ndf/src/ndf/core/plan/units_files.py` | 変更 | 並列の表の判定をそろえ、単位の一覧の各単位に触る範囲を持たせ、設計書の名前の突き合わせを公開し、版の読み取りに締め切りを渡す | `queue_decide` | モジュール | 新設: `design_paths`。変更: `Tree`・`_parallel_rows`・`lineup_from_files`・`_design_rows` |
| `plugins/ndf/src/ndf/core/plan/review_units_decide.py` | 変更 | 単位が触る範囲を持つ | — | `Unit` | — |
| `plugins/ndf/src/ndf/progress/units_invoke.py` | 変更 | 単位の触る範囲を `units.json` に保存し、実装のプランの差し込みへ渡す。衝突を停止にせず解く手順へ回す | `core/route`、`units_conflict` | モジュール | 変更: `_held_lineup`・`_start_unit`・`unit_worktree`・`include_sprint`・`merge_unit`。移す: 下の `units_read.py` の関数 |
| `plugins/ndf/src/ndf/progress/units_read.py` | 新設 | 実装計画を読んで単位の並びの材料を作る関数を `units_invoke.py` から移す（振る舞いは変えない） | `units_files`、`review_units_decide`、`adapters` | モジュール | 移す: `_Seen`・`_is_sprint_plan`・`_plans_at`・`_uncommitted`・`_worktree_plans`・`_read_units`・`_count_sprint_criteria`・`_criteria_count`・`_unit_ci`・`_unit_json` |
| `plugins/ndf/src/ndf/progress/units_conflict.py` | 新設 | 単位の作業場所でスプリントブランチとの衝突を解くプランを流す | `core/route`、`adapters/git`、`plan_runs` | モジュール | 新設: `resolve`・`interrupted` |
| `plugins/ndf/contracts/templates/unit-base-sync.json` | 新設 | 部品 `base-sync` と `fix-base` だけのプラン | `parts/steps.json`、`params.json` | テンプレート | — |
| `plugins/ndf/src/ndf/adapters/git.py` | 変更 | git の起動に締め切りを当てられるようにする | — | `Git` | 変更: `Git`・`run_git`・`_start` |
| `plugins/ndf/src/ndf/core/route/__init__.py` | 変更 | `touches` が空ならプランのキーを持たない | — | モジュール | 変更: `rendered` |
| `plugins/ndf/contracts/templates/impl.json` | 変更 | プランに `touches` を差し込む | `params.json` | テンプレート | — |
| `plugins/ndf/contracts/templates/params.json` | 変更 | 差し込み `touches`（並び。既定は空）を定義する | — | 設定 | — |
| `plugins/ndf/contracts/workflow/review-units.schema.json` | 変更 | `files` の説明に `<パス>::<名前>` を足す（正規表現は変えない） | — | スキーマ | — |
| `plugins/ndf/src/ndf/domains/materials/collect.py` | 変更 | 触るファイルのセルの `::` より前をパスとして扱い、複数の番号の名前を拾う | `queue_decide`、`core/issue_docs` | モジュール | 変更: `design_rows`・`design_files` |
| `plugins/ndf/skills/design/references/design-template.md` | 変更 | 触るファイルのセルの `<パス>::<名前>` の書き方 | — | 手順書 | — |
| `plugins/ndf/skills/implementation-plan/SKILL.md` | 変更 | `files` は設計の結果の名前まで写し、同じファイルの単位の依存は名前が交わるときだけ要る | — | 手順書 | — |
| `plugins/ndf/src/ndf/core/design_results.py` | 新設 | 版の中の設計の文書から、課題の並びの触るファイルを求める | `units_files`、`inputs_decide`、`queue_decide`、markdown-it | `Scope`・`DocsUnreadable` | 新設: `scope_of`・`map_paths`・`design_commit` |
| `plugins/ndf/src/ndf/core/plan/inputs_decide.py` | 変更 | 「設計の結果」の表の触るファイルのセルを返す読み手を足す | — | モジュール | 新設: `design_cells` |
| `plugins/ndf/contracts/workflow/progress.json` | 変更 | 事象 3 件と `plan_completed` の任意の `unverified` | — | 設定 | — |
| `plugins/ndf/src/ndf/progress/lane/types.py` | 変更 | 行の触る場所と比較の状態の型 | — | `LaneSpec`・`PlanView`・`LaneRow`・`RowTouches`・`ScopeChange`・`DEFAULT_MODE` | 新設: `mode_of` |
| `plugins/ndf/src/ndf/progress/lane/fold.py` | 変更 | 新しい事象を畳み込む | `types` | モジュール | 新設: `_fold_touches`。変更: `_spec`・`_fold_plan_event`・`fold_plan`・`_row_from` |
| `plugins/ndf/src/ndf/progress/lane/rules.py` | 変更 | I13 と `drift` が行の触る場所を使い、重なりの組と待ちを求める | `types`、`core/plan/queue_decide` | モジュール | 新設: `touches_unsettled`・`row_scope`・`covers`・`touches_meet`・`overlap_pairs`・`ordered_since`・`touches_wait`。変更: `_origins`・`_touch_hits`・`_touch_errors`・`implementation_wait`・`next_row`・`EXCLUSION_WAITS`・`plan_complete` |
| `plugins/ndf/src/ndf/progress/lane/__init__.py` | 変更 | `design_modes` を載せ、実装の入口が行の待つ先と触る場所を使う | `progress/definition` | モジュール | 変更: `read_plan`・`read_view`・`begin_implementation`・`_begin_locked`・`touched_changes` |
| `plugins/ndf/src/ndf/progress/lane/machine.py` | 変更 | マシンのほかの計画の畳み込みを返す | `lane` | モジュール | 新設: `other_views` |
| `plugins/ndf/src/ndf/progress/lane/launch.py` | 変更 | `DEFAULT_MODE` を `types` から読む | `types` | モジュール | — |
| `plugins/ndf/src/ndf/progress/definition.py` | 変更 | 工程を持つモードの名前を返す | — | モジュール | 新設: `modes_with_stage` |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | レーンの印を記録し、完了の判定を足す | `lane` | モジュール | 変更: `lane_payload`・`complete_plan` |
| `plugins/ndf/src/ndf/progress/plan/touches.py` | 新設 | GitHub・git・ステートマシンを読み、観測の 1 周を行う | `lane`、`touches_decide`、`core/design_results` | `Memory`・`FetchError` | 新設: `observe_cycle`・`gh_api`・`record_touches`・`record_designs`・`record_diffs`・`compare` |
| `plugins/ndf/src/ndf/progress/plan/touches_decide.py` | 新設 | 観測の判断（振り分け・取得の順・最後の観測・知らせ） | `lane` の型と `rules` | `Pull`・`Pending`・`Notices` | 新設: `assign`・`pick`・`is_final`・`counted`・`notices` |
| `plugins/ndf/src/ndf/progress/plan/run.py` | 変更 | 観測の 1 周を耐久ステップで呼ぶ | `plan/touches` | モジュール | 新設: `observe_touches`。変更: `policy`・`spec_of`・`snapshot_of`・`observe`・`complete`・`_perform`・`lanes_workflow` |
| `plugins/ndf/src/ndf/progress/plan/run_decide.py` | 変更 | 読み直しの何回かに 1 回、観測の手を返す | — | `Touches`・`Policy`・`RunState` | 変更: `decide`・`_after_observe` |
| `plugins/ndf/src/ndf/core/durable.py` | 変更 | `FORMAT_SOURCE_HASH` を書き直し、保存先のロックを放せるようにする | — | モジュール | 変更: `hold_existing_store` |
| `plugins/ndf/src/ndf/progress/store.py` | 変更 | 観測の DB の操作に締め切りを当てる | `core/durable` | モジュール | 新設: `run_within`・`budget`。変更: `open_existing`・`_translated` |
| `plugins/ndf/contracts/limits/parallel-run.touches.json` | 新設 | 観測の間隔・取得の上限・一覧のページの上限・1 周の時間の上限・失敗の上限・時計のずれの幅 | — | 設定 | — |
| `plugins/ndf/contracts/schemas/limits.schema.json` | 変更 | 上限の項目 `fetches`・`pages`・`seconds`・`skew` | — | スキーマ | — |
| `plugins/ndf/src/ndf/contracts/limits.py` | 変更 | `Policy` に `fetches`・`pages`・`seconds`・`skew` | — | `Policy` | — |
| `plugins/ndf/contracts/workflow/parallel-plan.schema.json` | 変更 | レーンの任意の真偽値 `touches_from_design` | — | スキーマ | — |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 変更 | 知らせの表に `touches_overlap` の扱いを足す | — | 手順書 | — |
| `plugins/ndf/skills/development-workflow/references/parallel-checks.md` | 変更 | I13 が行の触る場所を比べることを書く | — | 手順書 | — |
| `plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md` | 変更 | `touches_from_design` と `after` の書き方 | — | 手順書 | — |
| `plugins/ndf/tests/core/plan/test_queue.py` | 変更 | 対象の関数の振る舞いを縛る | — | テスト | — |
| `plugins/ndf/tests/core/plan/test_units_decide.py` | 変更 | 対象の関数の振る舞いを縛る | — | テスト | — |
| `plugins/ndf/tests/core/plan/test_units_files.py` | 変更 | 対象の関数の振る舞いを縛る | — | テスト | — |
| `plugins/ndf/tests/progress/test_units_invoke.py` | 変更 | 対象の関数の振る舞いを縛る | — | テスト | — |
| `plugins/ndf/tests/route/test_templates.py` | 変更 | 対象の関数の振る舞いを縛る | — | テスト | — |
| `plugins/ndf/tests/domains/materials/test_materials_cli.py` | 変更 | 対象の関数の振る舞いを縛る | — | テスト | — |
| `plugins/ndf/tests/progress/test_lane.py` | 変更 | 対象の関数の振る舞いを縛る | — | テスト | — |
| `plugins/ndf/tests/progress/test_lane_machine.py` | 変更 | 対象の関数の振る舞いを縛る | — | テスト | — |
| `plugins/ndf/tests/progress/test_lane_begin_locked.py` | 変更 | 対象の関数の振る舞いを縛る | — | テスト | — |
| `plugins/ndf/tests/progress/test_plan_run.py` | 変更 | 対象の関数の振る舞いを縛る | — | テスト | — |
| `plugins/ndf/tests/progress/test_definition.py` | 変更 | 対象の関数の振る舞いを縛る | — | テスト | — |
| `plugins/ndf/tests/core/test_design_results.py` | 新設 | 対象の関数の振る舞いを縛る | — | テスト | — |
| `plugins/ndf/tests/adapters/test_git.py` | 変更 | 対象の関数の振る舞いを縛る | — | テスト | — |
| `plugins/ndf/tests/progress/test_units_run.py` | 変更 | `include_sprint` が衝突で止めずに偽を返すことを縛る | — | テスト | — |
| `plugins/ndf/tests/progress/test_units_conflict.py` | 新設 | 対象の関数の振る舞いを縛る | — | テスト | — |
| `plugins/ndf/tests/progress/test_plan_touches.py` | 新設 | 対象の関数の振る舞いを縛る | — | テスト | — |

## 触る範囲の判定

満たす決定: 決定 8・9・11、受け入れ条件 #2037-2〜#2037-4・#2037-6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `split_symbol` | `core/plan/queue_decide.py` | 新設 | `(value: str) -> tuple[str, Optional[str]]` | 値を最初の `::` でパスと名前に分ける。名前が無いか空なら `None` |
| `contains` | 同上 | 変更 | `(a: str, b: str) -> bool` | 不変条件 I5 で 2 つの値が重なるかを返す |
| `_u4` | `core/plan/units_decide.py` | 変更 | 変えない | 単位の重なりを `queue_decide.shared_hits` で決める |
| `_parallel_rows` | `core/plan/units_files.py` | 変更 | 変えない | 同じく `shared_hits` が空の組を並列の相手にする |

- `contains` は、先に `split_symbol` で名前を切り離し、残ったパスに今の `declares_dir` と `_norm` を当てる。判定は次の順である
  1. どちらかのパスが `declares_dir` に当たるなら偽
  2. `_norm` でそろえた 2 つのパスが違えば偽
  3. どちらかに名前が無ければ真
  4. 両方に名前があれば、等しいか、一方がもう一方の `<名前>.` で始まるときだけ真
- `_u4` は、ファイルから単位を引く索引のキーを `_norm(split_symbol(値)[0])` にし、候補の組を引いた後に `shared_hits` で確かめる。重なりが空の組は違反にしない。違反の理由には `shared_hits` の値（先の単位の側）を並べる。走査を切り替える今の目安は変えない
- `shared_hits`・`overlaps`・`waves`・`_norm`・`declares_dir` のシグネチャは変えない

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `split_symbol` | `a.py::C.m` | `a.py::` は名前なし | — |
| `contains` | `a.py::f` と `a.py::g` は偽 | `a.py::C` と `a.py::C.m` は真、`a.py::C` と `a.py::Cx` は偽。`./src/a.py::f` と `src/a.py::f` は真 | `tests/` はどれとも偽 |
| `_u4` | 前後の無い `a.py::f` と `a.py::g` は違反なし | `a.py` と `a.py::f`、`./a.py` と `a.py` は違反。依存で前後の決まる組は違反にしない | — |

## 単位のプランの触る範囲

満たす決定: 決定 10、受け入れ条件 #2037-1・#2037-5。単位の衝突を解く手順は、この節の後の「単位の衝突を解く手順」にある

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Unit` | `core/plan/review_units_decide.py` | 変更 | 末尾に `touches: tuple[str, ...] = ()` | 単位の触る範囲 |
| `lineup_from_files` | `core/plan/units_files.py` | 変更 | 変えない | 判定の結果の `View.touches` を `Unit.touches` へ写す |
| `_held_lineup` | `progress/units_invoke.py` | 変更 | 変えない | `units.json` の `touches` を組にする。持たない値は空（前の版が書いた `units.json`） |
| `_start_unit` | 同上 | 変更 | 変えない | 差し込みの上書きに `touches` を単位の値で足す |
| `rendered` | `core/route/__init__.py` | 変更 | 変えない | 埋めた後の `touches` から空の文字列を除き、空ならプランのキー `touches` を外す |

- `impl.json` のプランに `"touches": ["{{touches}}"]` を足し、`params` に `touches` を足す。`params.json` の `touches` は `list: true`、既定は空の並びである。空の文字列は「無し」で、キーを残さない。これまでのキューの判定では、キー `touches` の無いプランはすべてのプランと重なり、空の並びを持つプランはどれとも重ならない。そのため、値が無いときは空の並びを残さず、キーごと外す
- 今の `progress/units_invoke.py` は 990 行で、この節と「単位の衝突を解く手順」の追加を足すと 1 ファイルの上限 1,000 行を超える。そのため、最初に、実装計画を読む関数（地図の `units_read.py` の行）を `progress/units_read.py` へ移すだけのコミットを作る。`units_read` は `units_invoke` を読み込まない。`UNIT_CHECKS` は `_unit_ci` と一緒に移す
- `launch_values` は変えない。設計の結果は読まず、`design_pr` の差し込みも足さない（決定 10）
- 手で組むときは `--add touches=<値>` を値ごとに繰り返す

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_start_unit` | 組んだプランの `touches` が単位の `files` の和 | 補った単位はキーを持たない。`units.json` から読み直しても同じ | — |
| `rendered` | `--add touches=a.py::f` がプランに載る | 渡さない・空の文字列だけならキーが無い | `--set touches=a.py` は「並びで渡す」で断る |

## 単位の衝突を解く手順

満たす決定: 決定 11（#2037 の要求の E4）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `include_sprint` | `progress/units_invoke.py` | 変更 | `(ctx: Context, unit_dir: Path, worktree: Path) -> bool` | これまでは、衝突すると自分が始めたマージを取り消し、`base_conflict` で止めていた。この変更の後は、取り消すところまでは同じで、止めずに偽を返し、呼び手が衝突を解く手順へ回す。含んでいるか、マージできれば真。マージの前に `units_conflict.begin_merge` でマージの記録を書き、成功か取り消しの後に `end_merge` で消す |
| `begin_merge`・`end_merge` | `progress/units_conflict.py` | 新設 | `(unit_dir: Path, head: str) -> None`・`(unit_dir: Path) -> None` | マージの記録を書く・消す。記録の形と場所はこのモジュールだけが持つ |
| `resolve` | `progress/units_conflict.py` | 新設 | `(run: plan_runs.StageRun, overrides: Mapping[str, route.Value], worktree: Path, unit_dir: Path, ports: Ports, resume: bool = False) -> StageResult` | テンプレート `unit-base-sync` を単位の作業場所で流す。`overrides` は呼び手の `units_invoke` が組む差し込み（`unit_file` を含む）である。`resume` が真なら、ステップ `base-sync` を外して流す。成功の条件と、記録とマージの扱いは、下の箇条にある |
| `interrupted` | 同上 | 新設 | `(worktree: Path, unit_dir: Path, remote: str, base: str) -> bool` | NDF が始めて残ったマージの続きを解けるかを返す。`base` はスプリントブランチである。条件は下の箇条にある。記録があって `MERGE_HEAD` が無ければ、記録を消して偽 |
| `unit_worktree` | `progress/units_invoke.py` | 変更 | 引数に単位の保存先 `unit_dir: Path` を足す | 既にある作業場所で `interrupted` が真なら、`_check_clean` と単位のブランチの fast-forward を通さずに返す。偽なら今のまま |
| `_start_unit` | `progress/units_invoke.py` | 変更 | 変えない | 打ち直しの判定（`resume_of`）より先に `interrupted` を確かめ、真なら `include_sprint` を呼ばずに `call` を `resolve`（`resume=True`）にする。`interrupted` が偽の場合は `include_sprint` を呼び、それが偽を返せば、`call` を `resolve` にする。`land`（起動の結果を受け取って単位の後の処理を続ける関数。`units_flow.Started` に渡す）は、`ok` なら `units_flow.Outdated` を投げて単位を始め直させ、ほかは `UnitsStopped` を投げる。どちらの場合も `stopped-head` と `merge.json` を書かない |
| `merge_unit` | 同上 | 変更 | 変えない | 次の 2 つがそろえば `units_flow.Outdated` を投げる。(1) 停止の種類が `base_conflict` であるか、`ndf ci merge` の結果の `metrics.behind` が真である。(2) 単位の HEAD が、取得し直したスプリントブランチの HEAD を含まない |

- `unit-base-sync.json` のステップは `{"use": "base-sync", "next": "end"}` と `{"use": "fix-base", "next": "end"}` の 2 つである。push・PR・レビュー・CI のステップは持たない。差し込みは `unit_run` が組む値のうち `repo`・`worktree`・`branch`・`remote`・`base`・`unit_file` と、`worker` である。単位の指示のファイル（`unit_file`）は、呼び手の `units_invoke._write_unit_file` が解く手順の保存先へ `impl` と同じ内容で書き、差し込みの値として渡す。`units_conflict` は `units_invoke` を読み込まない（`units_invoke` が `units_conflict` を読むためである）。保存先の番号は、単位の回（`<単位の保存先>/<番号>`）とは別に数える
- 始め直した単位は、今の打ち直しの判定（`units_flow.resume_of`）をそのまま使う。解いたコミットで HEAD が変わるので、`impl` が成功していた単位は手元のテストから流し直し、作業の途中で止まった単位は同じ回の続きを流す
- `resolve` は、流すたびに新しい番号の保存先 `<単位の保存先>/base-sync/<通し番号>` を使う。流す前にマージの記録を書く（`state` は持たない）
- `resume` が真で、残っていた記録に `state` が無ければ（結果を返す前にプロセスが落ちた）、記録を書き直す前に、変更しているファイルと追跡していないファイルを `<今回の保存先>/before/<相対パス>` へ写し、写した場所を標準エラーへ 1 行出す。写しは呼んだ利用者だけが読める権限にし、シンボリックリンクはリンクのまま写す。写せなければ `precondition` で止め、解かない
- `resolve` の成功の条件は、結果が `ok` で、`MERGE_HEAD` が無く、HEAD が取り込む対象のコミットを含むことである。対象は流す前に控える。`resume` が偽ならスプリントブランチの HEAD、真なら残っていた `MERGE_HEAD` である。流している間に別の単位がマージされても失敗にしない。進んだ分は、始め直した単位の `include_sprint` が取り込む
- 成功すれば記録を消す。成功しなければ、`git merge --abort` を打たず、マージと記録を残し、記録に `state` を足す。結果はプランの停止の種類（`base_conflict`・`usage_limit` など）と `retry_after` を保って返し、`ok` なのに条件を満たさない場合は `base_conflict` にする
- `interrupted` が真になるのは、次のすべてに当たる場合である
  - マージの記録があり、HEAD が記録の `head` と同じである
  - `MERGE_HEAD` があり、取得し直したスプリントブランチの HEAD の祖先である
  - 作業場所で変更のあるパス（ステージ済み・未ステージ・追跡していないファイル）が、すべて次の一覧に含まれる。一覧は、分岐点（`git merge-base HEAD MERGE_HEAD`）から HEAD の側か `MERGE_HEAD` の側が変えたファイルである。両側の一覧は `git diff --name-only --no-renames` で求める
  - 記録に `state` があれば、今の作業場所の状態の値がそれと同じである
- 作業場所の状態の値は、`git ls-files -s -z` の出力と、変更しているパスごとの内容（無いファイルはその印、シンボリックリンクはリンク先）を、パスの順に並べた sha256 である
- マージの記録は `<単位の保存先>/sprint-merge.json`（`{"head": <マージの前の HEAD>}`。解く手順が結果を返して止まった後は `state` に作業場所の状態の値を足す）である。回の記録と同じく、`units_flow.write_round_record` と同じ書き方で書き、呼んだ利用者が持ち、ほかが書き込めないものだけを読む
- 中断した場合と、解けずに止まった場合は次のように続く。結果が返る前にプロセスが止まっても、記録と `MERGE_HEAD` が残る。解けずに止まった後に利用者が作業場所を変えると、`interrupted` が偽になり、`_check_clean` が `precondition` で止める。利用者がマージをコミットするか取り消せば `MERGE_HEAD` が無くなり、次の打ち直しは今の扱いになる。変えていなければ、打ち直すと `interrupted` が真になり、`fix-base` の worker が解きかけの作業場所の続きを解く。`base-sync` を外すのは、進行中のマージがある作業場所の `git pull` が終了コード 128 で失敗し、`fix-base` へ進まないためである。`--from fix-base` も使わない。`base-sync` は再開の開始点より前にあると毎回通すステップ（`queue_decide.RESUME_ALWAYS`）なので、同じ失敗になる
- コミットの後に中断した場合は `MERGE_HEAD` が無いので、記録を消して今の打ち直しの扱いになる
- 衝突・解消・始め直しが際限なく繰り返されることは無い。`resolve` が成功するのは対象のコミットを取り込んだときだけで、次に衝突するのは別の単位がマージされた後である。成功しないまま残ったマージは、利用者が打ち直したときにだけ解き直す（作業場所が変わっていれば解き直さない）

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_start_unit`・`include_sprint` | 衝突すると `resolve` が呼ばれ、成功で `Outdated` | 衝突しなければ `resolve` を呼ばない | 解けなければ `UnitsStopped`。`stopped-head` を書かない |
| `resolve` | 解けると `ok` | 2 回目は別の番号の保存先で流す。流している間と中断の間にスプリントブランチが進んでも、対象のコミットを含めば成功 | `fix-base` の停止と `usage_limit` で、マージと記録が残り、記録に `state` が足される。`state` の無い記録の再開は、解く前の内容を `before/` に写す。`ok` でも `MERGE_HEAD` が残るか対象を含まなければ `base_conflict` |
| `merge_unit` | `base_conflict` で HEAD が含まなければ `Outdated` | 含んでいれば停止 | ほかの断りは今のまま停止 |
| `interrupted`・`unit_worktree`（中断の後の打ち直し） | 記録と `MERGE_HEAD` があれば真で、`_check_clean` で止まらず、`base-sync` を外した解く手順が流れる。単位を始める時のマージと、解く手順のどちらの中断でも同じ | `MERGE_HEAD` が無ければ記録を消し、今の扱い。マージの両側が変えたファイルだけの変更は真 | 記録が無い、HEAD が記録と違う、`MERGE_HEAD` がスプリントブランチの祖先でない、どちらの側も変えていないファイルに変更がある場合と、記録の `state` と今の状態が違う場合は偽で、今のとおり止まり、作業場所を変えない |

## 設計の読み手

満たす決定: 決定 1・2・9、受け入れ条件 #4295-1・#4295-4

読み方の手順と、課題の記載の扱いの表は、設計文書の「設計の結果の読み方」にある。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `design_commit` | `core/design_results.py` | 新設 | `(cwd: Path, number: int, repo: str, remote: str, deadline: float) -> Optional[str]` | 設計 PR のマージのコミットを `adapters/github` の PR の読み出し（`merged`・`merge_sha`）で得る。手元に無ければ `git fetch <remote> <コミット>` を 1 回打つ。マージ済みでなければ `None`。PR の読み出しにも git の呼び出しにも `deadline` を当てる |
| `scope_of` | 同上 | 新設 | `(issues: Sequence[int], tree: units_files.Tree) -> Scope` | 手順 2〜5。`files` は `::` より前のパス。git の読み出しの締め切りは `tree.deadline` が持つ |
| `map_paths` | 同上 | 新設 | `(text: str) -> Optional[list[str]]` | 詳細設計の地図の表の「パス」の列の値。表か列が無いか、値の無い行があれば `None` |
| `design_cells` | `core/plan/inputs_decide.py` | 新設 | `(text: str) -> dict[int, list[str]]` | 「設計の結果」の表の課題ごとの触るファイルのセル。表は `design_handlings` と同じ読み手（`_results_table`）で読む |
| `design_paths` | `core/plan/units_files.py` | 新設 | `(names: Sequence[str], issues: Sequence[int]) -> list[str]` | 名前の番号の並びに課題を持つ設計書のパス。`_design_rows` もこれを使う |
| `design_files` | `domains/materials/collect.py` | 変更 | 変えない | 名前の番号を `issue_docs.design_issues` で突き合わせ、値の `::` より前を返す |
| `Tree` | `core/plan/units_files.py` | 変更 | 末尾に `deadline: Optional[float] = None` | 版の読み取りの `Git` へ締め切りを渡す。省けば今のまま |
| `Git` | `adapters/git.py` | 変更 | 項目 `deadline: Optional[float] = None` を足す | 締め切りがあれば、`attempt`・`run`・`run_bytes` の起動のたびに残り秒数（`deadline` は `time.monotonic()` の値）を求め、`subprocess.run` の `timeout` に渡す。次の 2 つの場合は `GitError` を投げる。(1) 残り時間が無い（git を起動しない）。(2) 起動した git が時間切れになった。省けば今のまま |

- `deadline` は、呼び手（`record_designs`）が渡す GitHub の呼び出しの締め切り（周の締め切りから自分の DB の `budget` を引いた時刻）である。`design_commit` は PR の読み出しの時間の上限にも残り秒数を渡し、`record_designs` は同じ値を `Tree` に持たせて `scope_of` を呼ぶ。版が手元にあるかの確かめ、`git fetch`、`git ls-tree`、中身の読み出しのすべてがこの締め切りの内で終わる
- 触るファイルのセルは、コードスパンの外の括弧の注記（全角と半角。入れ子は扱わない）を除いてから `files_cell` で読む。`` `app/(admin)/page.tsx`（`b.py` を参照） `` は `app/(admin)/page.tsx` だけになる
- 地図の表のパスのうち、「設計の結果」の表に載ったどの課題の値にも無いパスだけを足す。比べる前に両方を `_norm(split_symbol(値)[0])` でそろえる
- `Scope(files, sources, reason)` の `files` は `Optional[tuple[str, ...]]`。`None` なら `reason` が空でない。すべての課題が `閉じる` なら空の組である

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `design_commit` | PR か版を取得できない | GitHub・git の失敗と時間切れ（`git fetch` が止まる場合を含む） | `design_commit` | `DocsUnreadable` を投げる | 呼び手が失敗の回数を数える | 次の周で打ち直す |
| `scope_of` | 版の中の文書を読めない | git の失敗と時間切れ、`UnitsFileError` | `scope_of` | `UnitsFileError`（リンク・UTF-8 でない）は `files=None` と理由、git の失敗は `DocsUnreadable` | `touches_found` の `reason` | 同じ版からは同じ結果 |
| `scope_of` | 必要な記載が無い | 設計書が 0 か 2 つ以上、記載が無い、空のセル、地図を読めない | `scope_of` | `files=None` と理由 | 同上 | 同上 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `scope_of` | 詳細設計ありは和、無しは結果の表だけ。2 つの課題の和。値に `::` が残らない | すべて `閉じる` で空の組。`マージする` は統合先。別の課題の記載にだけある地図のパスは足さない | 設計書が 0 と 2、空のセル、地図を読めない |
| `design_commit` | マージ済みでコミット。手元に無ければ `fetch` | 開いた PR で `None`。起動と時計を差し替え、PR の読み出し・版の確かめ・`fetch` のそれぞれに、呼ぶ時点の残り秒数が時間切れの値として渡る | 取得の失敗と `fetch` の時間切れで `DocsUnreadable`。残りが無ければ起動しない。実際の時間切れは待たない |
| `Git`（締め切り） | 締め切りが無ければ `timeout` を渡さない | `attempt`・`run`・`run_bytes` に残り秒数が渡る（起動を差し替えて確かめる） | 時間切れと残り 0 で `GitError` |
| `design_files` | 複数の番号の名前を拾う | 戻り値に `::` が残らない | 読めない文書を飛ばす |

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
| `RowTouches(design_seq, design_pr, design, changed, read, pulls, final_seq)` | 型。`design_pr` は直近の設計の記録が読んだ番号（文脈に無ければ `None`）、`design` は `Optional[tuple]`（`files: null` は `None`）、`read` は読んだ（リポジトリ, PR, マージ先, head）の集合。`pulls` は行へ振り分けた（リポジトリ, PR）の集合 | 同上 | 空 |
| `ScopeChange(seq, lane, row, files, after)` | 型。触る場所か `after` を変えた事象 1 件。`row` が `None` ならレーンの設定の変更。変えていない項目は `None` | 同上 | — |
| `PlanView.touches` | （レーン, 行）→ `RowTouches` | 同上 | 空 |
| `PlanView.scope_log` | `ScopeChange` の並び（事象の順） | 同上 | 空 |
| `PlanView.retries` | （レーン, 行, `source`）→ 失敗の回数と、数えている `design_pr`（`design` だけ。文脈の番号と違えば 0 として扱う） | 同上 | 空 |
| `PlanView.fresh_seen` | 最後の `fresh: true` の `touches_compared` の `seen`（ほかの計画を読み直した比較が比べ終えた番号）。計画の完了の判定（I6）に使う | 同上 | 空 |
| `PlanView.seen` | 最後の `touches_compared` の値。比べ終えた事象の番号（ステートマシンの ID → 番号） | 同上 | 空 |
| `PlanView.design_overlaps` | 最後の `touches_compared` の値。触る場所どうしで重なっているファイル | 同上 | 空 |
| `PlanView.places` | 最後の `touches_compared` の値。ほかの計画の所在（`plan_id`・`cwd`・`plan`） | 同上 | 空 |
| `PlanView.owed` | 最後の `touches_compared` の値。読めなかったほかの計画の ID → 下の表のキー | 同上 | 空 |
| `PlanView.design_modes` | 工程 `document-review` を持つモードの名前の集まり | 同上 | 空 |
| `PlanView.current_design_prs` | （レーン, 行）→ スプリントの文脈の今の `design_pr`（無ければ `None`）。設計の記録を持ち、実装をまだ始めていないスプリントの行だけを持つ。事象の畳み込みではなく、`lane/__init__.py` の `read_view` が同じ DB のスプリントのステートマシンから、`stages.compose_context` と `stages.recorded_outputs` で文脈を組んで埋める | 同上 | 空 |
| `LaneRow.added_seq`・`started_seq`・`started_at`・`ended_at` | 型の項目。レーンのステートマシンの事象の番号と時刻 | 同上 | 0 か `None` |
| `DEFAULT_MODE` | 定数。`launch.py` から移す | 同上 | `standard` |

`PlanView.owed` の値のキーは次のとおりである。

| キー | 意味 |
| --- | --- |
| `boundary` | 未比較の事象の境界（自分の計画とレーンのステートマシンの ID → 番号） |
| `failures` | 読めなかった周の回数 |
| `reason` | 最後に読めなかった理由 |
| `skipped` | 時間が残らず開かなかった周が続いた回数（`int`。開いた周に 0） |
| `final_tried` | 自分の計画の行すべての最後の観測を書いた後に開いて読めなかったことがあるか |

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `mode_of` | `progress/lane/types.py` | 新設 | `(row: LaneRow) -> str` | 行の `args` の `--mode`（`--mode=` の形を含む）。無ければ `DEFAULT_MODE` |
| `_fold_touches` | `progress/lane/fold.py` | 新設 | `(view: PlanView, ev: model.Event) -> PlanView` | 新しい 3 つの事象を畳み込む |
| `_fold_plan_event` | 同上 | 変更 | `(view: PlanView, ev: model.Event) -> PlanView` | 下書きだけでなく番号を受け、`lane_added`・`lane_changed` の触る場所と `after` を `scope_log` に積む |
| `fold_plan`・`_spec`・`_row_from` | 同上 | 変更 | 変えない | 上の新しい項目を埋める |
| `read_plan` | `progress/lane/__init__.py` | 変更 | 変えない | `design_modes` に `definition.modes_with_stage("document-review")` を載せる |
| `modes_with_stage` | `progress/definition.py` | 新設 | `(stage: str) -> frozenset[str]` | 工程の文書 `stage` を呼ぶモードの名前の集まり |
| `lane_payload` | `progress/plan/__init__.py` | 変更 | 変えない（`(decl, machine_id, sprint_plan=None, seeds=())`） | 印があれば `lane_added` の値に `touches_from_design` を載せる。`sprint_plan` のレーンにも効く |

- `_fold_touches`: `source: design` は行の `design`・`design_seq`・`design_pr` を置き換え、`scope_log` に積む。`source: diff` は `files` の和を `changed` に、`from` を `read` に、`pulls` を `RowTouches.pulls` に足し、`final: true` の記録（`files: null` を含む）で `final_seq` を入れる。`files: null` の `diff` は `changed` を消さない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_fold_touches` | 計画に無いレーンの事象 | 起きない（書き手がレーンを読んでから書く） | — | そのまま持つ（読み手はレーン名で検索するので、参照されない） | 無し | — |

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
| `touches_unsettled` | `progress/lane/rules.py` | 新設 | `(view: PlanView, lane: str, row: LaneRow) -> bool` | 設計の値を待つ行（設計文書の「触る場所の値の決め方」の 5 条件）か。`LaneRow.design_phase` を使う |
| `row_scope` | 同上 | 新設 | `(view: PlanView, lane: str, row: LaneRow) -> tuple[Touch, ...]` | I1 の表で行の触る場所を返す。設定の値は今の `row_touches`（作業から作った行は作業の `touches`）。値ごとに、パターンかリテラルかを持つ |
| `covers` | 同上 | 新設 | `(decl: str, path: str) -> bool` | パターン `decl` が、リテラルのパス `path` を含むか。`decl` だけを `touch_hit` と同じ規則（接頭辞か glob）で解釈する |
| `touches_meet` | 同上 | 新設 | `(a: Touch, b: Touch) -> bool` | 2 つの値が重なるかを、パターンかリテラルかで比べ方を選んで返す（下の「重なりの見方」） |
| `overlap_pairs` | 同上 | 新設 | `(own: PlanSide, others: Sequence[PlanSide], dirty: Collection[RowRef]) -> list[Overlap]` | 「重なりの知らせの組の規則」で、比べ直す組の重なりを求める |
| `ordered_since` | 同上 | 新設 | `(view: PlanView, lanes: Lanes, a: RowRef, b: RowRef, seq: int) -> bool` | 事象 `seq` より後の `after` の変更を順に当て、途中で 2 つの行の間に前後の鎖があったかを返す |
| `touches_wait` | 同上 | 新設 | `(view: PlanView, lanes: Lanes, lane: str, key: str) -> list[str]` | 行が実装の入口で待つ先を返す（I8・決定 3） |
| `_touch_hits` | 同上 | 変更 | `(a: Sequence[Touch], b: Sequence[Touch]) -> list[str]` | レーンの型でなく、触る場所の並びを受け、`touches_meet` で比べる |
| `_origins` | 同上 | 変更 | `(view: PlanView, name: str, rows: list[LaneRow])` | 行を出どころごとにまとめるキーを、設計の記録がある行は（レーン, 行のキー）にし、値を `row_scope` にする。ほかの行のまとめ方は今のまま。索引（`_touch_index`・`_TouchIndex`）の並びは `Touch` の組になる |
| `_touch_errors` | 同上 | 変更 | 変えない | どの組を比べるか（索引の引き方と組の回し方）は今のまま。2 つの値が重なるかの判定は、`_touch_hits` が使う `touches_meet` に変わる。設計の値を待つ行を索引へ入れない。誤りの文の形は変えない |
| `implementation_wait` | 同上 | 変更 | `(view: PlanView, lanes: Lanes, lane: str, key: str) -> list[str]` | 今の `after` の待つ先の後ろに `touches_wait` の戻り値を足す |
| `next_row`・`EXCLUSION_WAITS` | 同上 | 変更 | 変えない | `implementation_wait` に行のキーを渡す |
| `read_view` | `progress/lane/__init__.py` | 変更 | 変えない | 返す `PlanView` の `current_design_prs` を埋める。待ちの判定の呼び手（実装の入口・待ちの解放・状態の表示）は、どれもこの関数で計画を読む |
| `begin_implementation`・`_begin_locked` | `progress/lane/__init__.py` | 変更 | 変えない | 同じく行のキーを渡し、`drift` を `row_scope` で絞る |
| `touched_changes` | 同上 | 変更 | `(paths: Optional[Sequence[str]], touches: Sequence[Touch]) -> Optional[list[str]]` | 変わったパス（リテラル）を `touches_meet` で絞る |
| `plan_complete` | 同上 | 変更 | `(view: PlanView, lanes: Lanes, require_final: bool = False) -> bool` | 計画の完了を判定する。条件は下の「`plan_complete` の完了の条件」 |

- `plan_complete` の完了の条件
  - `require_final` なら、次の 3 つをすべて満たすことを条件に足す（I6）
    1. 始まったスプリントの行すべてに `final_seq` がある
    2. `view.fresh_seen[view.machine_id]` がどの `final_seq` 以上でもある
    3. `owed` が空である。または、`view.owed` のどの計画も、`failures` が上限（`parallel-run.touches` の `attempts`）に届き、かつ「`skipped` が 0 か `final_tried` が真」である
  - 上限に届いていても、最後の観測の後にまだ開いていない計画（`skipped` が 1 以上で `final_tried` が偽）は、復旧していれば比べられるので、完了を待つ
  - 最後の観測の後に一度開いて読めなかった計画は、その後に開かなかった周があっても待たない
  - `skipped` に加えて `final_tried` も見るのは、次の場合に完了できなくなるためである。1 周に開ける計画が 1 件の構成で、上限に届いた計画が 2 件あると、毎周どちらかの `skipped` が 1 以上になり、`skipped` だけで決めると完了しない
  - 開いた `touches_overlap` は、回答していないリクエストに数えない（決定 7）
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
  - `Overlap.scope_files` は触る場所どうしの比べ方で当たった分。設計の値を待つ行は触る場所どうしの比べ方から外し、変えたファイルとの比べ方では設定の値を使う
- `ordered_since` の鎖は `_order_graph` で作る。行の状態は今の値を使い、`after` だけを時点ごとの値にする。別の計画の組は偽
- `touches_wait` の戻り値は次の 3 つを持つ。空なら待たない
  - `touches_design`: 設計の値を待つ行（記録が無い）。または、5 条件のうち 1〜4 を満たす行で、直近の設計の記録の `design_pr` が `view.current_design_prs` の値と違う（開き直しで設計 PR が作り直された）
  - `touches_compare`: 設計の値を待つ行だった行で、`view.seen[view.machine_id]` が行の `design_seq` より小さい
  - `touches_overlap:<リクエストのキー>`: `design_files` が空でない開いた知らせの `lane`・`row` か `with` に、この行が書かれている
- 実装の入口で待つ行の解放（耐久ワークフローの `released`）と状態の表示（`held_waits`）は、`phase_wait` を通して同じ待つ先を読むので変えない。待つ先の文字列はレーン名として解釈されない

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `touches_unsettled` | 5 条件をすべて満たす | 真 |
| `touches_unsettled` | どれかが欠ける | 偽 |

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
| `touches_unsettled`・`row_scope` | `rules.row_touches`、`LaneRow.design_phase` | `rules.py` の全関数を読んだ | 2 つを使って新設する |
| `overlap_pairs` | `_order_graph`・`_concurrent`・`touch_hit`・`_same_repo` | 同上 | 前の 3 つを使う。`_same_repo` はクローンのパスを比べるので使わず、`PlanSide.repos` の名前を比べる |
| `touches_wait` | `PlanView.open_requests` | `types.py` を読んだ | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `touches_unsettled` | 印ありの既定のモード | `--mode light`、開発ループの行、実装を始めた行は偽 | 印なしは偽 |
| `row_scope` | 記録の一覧 | 空の一覧は設定へ落とさない。記録の後の `set --touches` は設定 | `files: null` は設定 |
| `overlap_pairs` | 知らせる 3 通りの組（変えたファイルと触る場所、変えたファイルどうし、触る場所どうし。設計文書の「重なりの知らせの組の規則」の表）。`files` の値は、glob と変えたファイルなら変えたファイルのパス、glob と実ファイルの宣言なら宣言のパス、glob どうしなら ` & ` でつないだ値で、向きを入れ替えても同じ。変えたファイル `data/report[1].csv` と `data/report1.csv` は重ならず、設定の `data/report[1].csv` と変えたファイル `data/report1.csv` は重なる。設計の記録の `data/report[1].csv` と `data/report1.csv` は重ならない。`scope_files` の要素は表示の値と宣言の組を持つ | 設定の `src` と `src/main.py` は重なり、`label` は `src/main.py`（向きを入れ替えても同じ）。設定の `src` と `src` は `src`。設定の `src` と `src/**/*.py` が重なれば、`label` は ` & ` でつないだ値。終わった行を相手に残す条件。リポジトリ違いは比べない。クローンのパスが違っても名前が同じなら比べる | 後で始まった行とは比べない |
| `touches_wait` | 戻り値の 3 つの待つ先。記録の `design_pr` が `current_design_prs` と違う印のある行は `touches_design` | `with` にだけ載る行。番号が同じなら `touches_design` を返さない | `source: diff` の知らせだけなら空 |
| `read_view` | 記録を持つ実装前の行に、文脈の今の `design_pr` が載る | 実装を始めた行と記録の無い行は読まない | — |
| `_touch_errors` | 記録のファイルが別なら通る。設計の記録の `data/report[1].csv` と `data/report1.csv` は通る | 設計の値を待つ行を外す | 印なしは `test_touch_overlap_errors_as_they_are_now` のまま |
| `ordered_since` | `after` を足して外した組は真 | `seq` より前に外した順序は偽。間のレーンを通した鎖も真 | 別の計画の組は偽 |
| `plan_complete` | `final_seq` があり、`fresh_seen` が届いていれば真。開いた `touches_overlap` があっても真（`reorderable` を持つ知らせを含む）。`owed` の計画の `failures` が上限に届き、`skipped` が 0 なら真。上限に届いた計画が 2 件あり、片方が `skipped: 1`・`final_tried: true` で、もう片方が `skipped: 0` なら真 | 始まらずに中止した行は求めない。`fresh_seen` が `final_seq` の 1 つ前なら偽。`owed` の計画の `failures` が上限の 1 つ前なら偽。`failures` が上限に届いていても、`skipped` が 1 以上で `final_tried` が偽なら偽 | `final_seq` が無ければ偽。ほかの種類の回答していないリクエストがあれば偽 |

## 触る場所の観測

満たす決定: 決定 3・6・7、受け入れ条件 #4295-1・#4295-4・#4295-6

GitHub の読み出しと DB の書き込みは `plan/touches.py`、判断は `plan/touches_decide.py` に置く。`run.py` は耐久ステップ 1 つで呼ぶだけにする。

### 耐久ワークフローへの組み込み

- `run_decide.Policy`（`contracts/limits.py` の `Policy` ではない）に `touches_every: int = 0` を足す。値は `ceil(interval / poll)` で、1 以上にする。`interval` は上限 `parallel-run.touches` の観測の間隔、`poll` は `run_decide.Policy.poll`（上限 `parallel-run.poll` の読み直しの間隔）で、どちらも秒である。`spec_of` がこの値を耐久ワークフローの入力へ書く
- `_after_observe` は、今のとおりレーンの止める手・起動・取り下げ・知らせ・計画の完了の手を先に返す。それらが無くなり、次の読み直しまで待つ手（`Sleep`）を返すところで、次の 4 つがそろえば、`Sleep` の代わりに `Touches` の手を返す
  - `touches_every` が 0 でない
  - スナップショットの計画の状態が、生死を判定する状態（`WATCHED_STATES`）である
  - 読み直しの回数が `touches_every` の倍数（最初の回を含む）であるか、スナップショットの `urgent` が真である
  - この読み直しの後に、まだ `Touches` を打っていない（`RunState.touched` が今の読み直しの回数でない）
- `Touches` の結果を受けたら、`RunState.touched` を今の読み直しの回数にして、`Sleep(max(0, poll − elapsed))` を返す。`elapsed` は観測の 1 周にかかった秒数で（`Observe.spent` は別の値なので名前を分ける）、`observe_touches` が戻り値に入れる。耐久の記録に残る値から決めるので、再開しても同じ待ちになる
- ただし、その周の比較で計画を完了できると分かった場合は、`Sleep` を返さずに、すぐ次の読み直しの手を返す。`observe_touches` は、この場合に戻り値の `completable` を真にする（`Observe.settled` は別の値なので名前を分ける）。比較が完了を妨げていた最後の条件を解消した周に、最大 `poll` 秒（既定 60 秒）の待ちを挟まずに完了を記録するためである（Value 5）
  - `completable` が真になるのは、その周で最後に書いた追記が比較（`compare`）の追記であり、そのトランザクションの中で読み直した自分の計画の畳み込みに、`snapshot_of` と同じ完了の判定（`require_final` は真）を当てて真になったときだけである。1 回目の比較か 2 回目の比較か、最後の観測を書いた周かどうかは問わない。そのため、次の場合も、その周のうちに完了を判定する
    - 最後の観測を書いた周の 2 回目の比較が打ち切られ、次の周の 1 回目の比較が `fresh_seen` を最後の観測まで進めた
    - `owed` に残っていた相手が復旧し、比べ終えて `owed` が空になった。または、相手の `failures` が上限に届いた
  - 完了の判定はメモリの上の畳み込みに当てるだけなので、DB の読み出しも、プロセスの起動も増えない。比較の後に差分の記録を書き、その後の 2 回目の比較が打ち切られた周は、最後に書いた追記が比較の追記でないので、`completable` を真にしない
  - 計画のほかの行が実行中であれば、完了の判定は偽になる。そのため、行が別々の周に終わっても、最後に終わった行の周より前の周では `completable` は立たず、通常の待ちに入る
  - 増える費用は、計画ごとに完了する直前の 1 回だけの読み直しである。読み直しの `run.observe` は、DB の読み出し 1 回とラッパーの一覧 1 回を打つ。計画の行はすべて終わっているので、スプリントの待ちの照会は打たない。完了の判定は観測より先に行うので、その読み直しで完了の手を返す。比較の後に行の状態が変わって完了の条件が崩れていれば、その読み直しから通常の待ちに戻る。`completable` も耐久の記録に残る値なので、再開しても同じ手の順になる
- 観測を急ぐ条件: `lane.observation_urgent(view, rows)` が次のどれかで真を返し、`snapshot_of` がスナップショットの `urgent` に載せる。どれも観測でしか先へ進まないので、300 秒の間隔を待つと実装の開始と計画の完了が遅れる（Value 5）。急ぐ周も、待っている行だけでなく計画全体を観測する
  - 設計の記録か重なりの比較を待つ待ちの行がある（`touches_design`・`touches_compare`）
  - 終わって最後の観測の無いスプリントの行がある
  - 全行が終わり、ほかの計画を読み直した比較か、比べ損ねた計画の読み直しが残る
- 急ぐ条件に当たる間は、観測の回数が最大で 5 倍（300 秒ごとから 60 秒ごと）になる。LLM の呼び出しと CI の実行は増えない。足される 1 周が打つのは次の読み出しである

  | 読み出し | 足される 1 周あたりの回数 |
  | --- | --- |
  | PR の一覧 | 観測の対象の行があるリポジトリごとに 1 回。終わった行があれば確認の読み直しでもう 1 回 |
  | PR の変えたファイルと head | 記録に無い head の PR だけを読むので、周を増やしても同じ head は読み直さない。周の間に head が何度も進む PR は、読む回数が増える |
  | 設計 PR | ドキュメントレビューが済み、設計 PR がまだマージされていない行ごとに 1 回 |
  | ほかの計画の DB | 計画ごとに 1 回 |

- 急ぐ状態は、ふつうは短い。設計の記録と比較の待ちは 1 周で、終わった行の最後の観測は 2 周で解ける。読めない相手や資料は、上限の回数（`attempts`、3 回）で打ち切る
- 行のスプリントの記録を読めないときも、失敗の回数を数えて上限で打ち切る（`_count_unreadable`。1 周に 1 回）。読めない行を数えないと、60 秒ごとの観測が止まらず、全行が終わった計画も理由を知らせずに待ち続けるためである

  | 読めない行 | 上限までに数えるもの | 上限に届いた後 |
  | --- | --- | --- |
  | 終わった行 | `source: diff` の失敗 | スプリントの ID を理由にした `files: null` で最後の観測を書く。計画は完了へ進む |
  | 設計の記録を待つ実行中の行 | `source: design` の失敗 | 急ぐ条件から外し、300 秒ごとの観測に戻る。重なりを比べないまま実装に入れないように、待ちは解かない。待っていることは、待ちの行の知らせ（`lane_held`）でオーガナイザーに届いている |
- 費用を抑える代わりの案と比べた結果は次のとおりである

  | 案 | 得られるものと失うもの | 扱い |
  | --- | --- | --- |
  | 急がず、300 秒ごとのままにする | 呼び出しは増えない。実装の開始は最大で約 5 分、計画の完了は約 5〜10 分遅れる | 採らない。待つだけの時間ができる（Value 5） |
  | 急ぐ条件の間だけ、計画全体を 60 秒ごとに観測する | 待ちは 1〜2 分で解ける。呼び出しは上の表の分だけ増える | 採る |
  | いつも 60 秒ごとに観測する | 判定の分岐が要らない。待ちが無い間も回数が 5 倍になる | 採らない |
  | 急ぐ周は、条件に当たる行の PR だけを読む | 同じリポジトリの行を絞っても、PR の一覧の取得は 1 回のままで減らない。一覧をどこまで読んだかはリポジトリごとに 1 つなので、一部の行だけに振り分けて先へ進めると、ほかの行の PR を読み落とす | 採らない。読んだ位置を行ごとに持つ作り替えが要る |
  | 急ぐ周は、条件に当たる行が無いリポジトリを丸ごと飛ばす | 読み落としは起きない。減るのは、複数のリポジトリを持つ計画の一覧の取得だけである | 採らない。減る量に対して、取得の対象を選ぶ分岐が増える |
  | 設計の記録と比較を待つだけのときは、差分を読まない | 1 周につきリポジトリごとの一覧の取得を省ける。この待ちは 1 周で解けるので、省けるのは待ち 1 回につき 1 周分である。ほかの計画の DB の読み出しは比較に要るので減らない | 採らない。観測の手の種類が増える |
  | 実装に入るレーンの `next` が、設計の記録と比較をその場で打つ | 設計の待ちは周期の観測を増やさずに解ける。終わった行の最後の観測には効かない | 採らない。設計の記録と重なりの知らせを書くプロセスが 2 つになる |

- 観測の 1 周は、読み直しの間の待ち（`Sleep(poll)`）の時間を使う。周の締め切りは、周の始めから `max(min(seconds, poll), floor)` 秒後である（`floor` は、次の項目で定義する、前進に要る周の長さの下限である）。`floor` が `min(seconds, poll)` 以下の構成（既定の `poll` 60 秒を含む）では、観測を打った読み直しから次の読み直しまでの間は、観測を打たない読み直しと同じく `poll` 秒を超えない。観測の間に起動できるようになったレーンと生死の変化は、待っている間に起きたものと同じく、次の読み直しで扱う。この構成では、観測の 1 周がレーンの起動と生死の知らせを、これまでの読み直しの間隔より遅らせることは無い（Value 5）
- `floor`（前進に要る周の長さの下限）は、`2 × 自分の budget + 相手の budget の最大` である。相手は、周の始めに自分の計画の `places` にある計画で、無ければ相手の項は自分の `budget` にする。内訳は、比較の前の設計の記録の追記 1 回、ほかの計画 1 件を開く待ち、比較の追記 1 回である。`compare` は `skipped` の計画を先に開くので、`floor` があれば、比較の前に設計の資料を GitHub から読まない周では、少なくとも 1 件のほかの計画を開き、自分の追記まで書ける。設計の資料を読む周がその時間を使い切っても、読んだ結果は記録か書き残しに移り、同じ行では読み直さない。行の数は有限なので、その後の周でほかの計画を開く。GitHub の呼び出しの締め切り（周の締め切りから自分の `budget` を引いた時刻）も、周の始めから `budget + 相手の budget の最大` 秒より後になるので、呼び出しを 1 つも始められない周は無い
  - ただし、`floor` は差分の取得の時間までは押さえていない。上の内訳を使い切る周、たとえば、読み直しの間隔を 5 秒にした PostgreSQL の構成（`budget` 6 秒、周の締め切り 18 秒）で、設計の記録の追記に 6 秒、比較（相手の読み出しと自分の追記）に 12 秒かかると、比較が終わった時点で GitHub の呼び出しの締め切り（周の始めから 12 秒後）を過ぎている。そのため、差分用の GitHub の呼び出しを始められない。そこで、差分の取得を比較より先に打つ周を設ける。読み残しの PR か最後の観測の済んでいない終わった行があるのに、差分用の GitHub の呼び出しを 1 つも始められなかった周は、`Memory` の `diff_first` を真にする。`diff_first` が真の次の周は、設計の記録 → 差分の記録 → 比較（ほかの計画を探して読み直し、`fresh: true` で書く）の順で打ち、2 回目の比較は打たない。その周に差分用の呼び出しを 1 つでも始めれば `diff_first` を偽に戻し、次の周から元の順に戻る
  - この順の周では、設計の記録の追記に自分の `budget`、差分の取得の後の追記に自分の `budget` を使っても、GitHub の呼び出しの締め切りまでに相手の `budget` の最大の秒数以上が残る。そのため、差分用の呼び出しを少なくとも 1 つ始められる。後に打つ比較が時間切れになっても、開かなかった相手は `skipped` に数えるだけで失敗にはならず、次の周（元の順）の始めに比べ直す。比較と差分の取得は、どちらかが時間を使い切っても、少なくとも 2 周に 1 回は前進する。`Memory` は再起動で消えるので、再起動の後は元の順から始める。順を変えても、周の中で書く事象の種類と、比較が差分の記録を読むことは変わらないので、知らせの結果は同じである
  - 下限が無いと、たとえば `NDF_PARALLEL_POLL=5` の 1 ホストの PostgreSQL の構成では、周の締め切りが 5 秒、自分の `budget` が 6 秒になる。GitHub の呼び出しの締め切りは周の始めより前になり、ほかの計画を開く予算も残らない。どの周も何も試さずに持ち越すので、DB と GitHub が正常でも最後の観測を書けず、計画が完了しない
  - `floor` が `poll` を超える構成でも、観測が `poll` 秒の内に終われば、`Sleep(max(0, poll − elapsed))` で残りの時間だけ待つ。観測に `poll` 秒以上かかったときは、待たずに読み直す。上の例の 18 秒は観測の締め切りで、固定の待ち時間ではない。DB の待ちが予算を使い切ったときだけ、観測を打った読み直しから次の読み直しまでが最大で 18 秒になる。遅れうるのは観測を打つ読み直し（`touches_every` 回に 1 回）だけである。読み直しの間隔を短くした利用者の構成でも計画が前進することを、1 回の観測の分の遅れより優先する
- GitHub の呼び出しの締め切りは、周の締め切りから、自分の DB の 1 回の追記の予算（下の `budget`）を引いた時刻とする。取得した後に、その結果を書く追記の時間を残すためである。`touches.observe_cycle` は、GitHub を呼ぶ前ごとに、この締め切りまでの残り時間を求める。残りが無ければ新しい呼び出しを始めず、残りを次の周へ持ち越す。`gh_api` には、その呼び出しの時間切れとして、この残り時間を渡す。設計の読み取り（`design_commit` と `scope_of`）には、この締め切りを渡し、中の git の呼び出しにも同じ残り時間を時間切れとして当てる（「設計の読み手」）。一律に `seconds` を渡すと、周の終わり近くに始めた呼び出しが、締め切りを最大 `seconds` 秒越えるためである。時間切れの呼び出しは `FetchError` として扱い、持ち越した走査と同じく次の周で続ける
- `compare` にも同じ締め切りを当てる。最後の観測の後の比較は、GitHub を呼ばなくても、マシンの索引と中継の登録簿の読み出し、ほかの計画の DB の読み出し、自分の DB への追記を同期で行う。これらは、読み出しも含めて、ロックの待ちで止まりうる。これまでの実装の SQLite では、DB を開くときに保存先の共有のロック（`state.lock`）と DB の実ファイルの共有のロック（`store.db_lock`）を待つ。表のバージョンの確かめも、読み出しも書き込みも `BEGIN IMMEDIATE` で始まるので、相手の書き込みと重なれば、それぞれに既定の待ち（`progress.busy-timeout`、30 秒）が入る。これまでの実装の PostgreSQL では、追記の前の `lane.lock_plan` が `pg_advisory_xact_lock` で、ほかの書き手が計画の排他を放すまで待つ。締め切りを当てないと、相手の DB や計画の排他を待つ間、次の読み直しが遅れ、重なりの無いレーンの起動と生死の知らせも遅れる（Value 5）。比較の前の `record_designs` の追記と、差分の取得の後の `record_diffs` の追記も、`record_touches` で計画の排他を取るので、同じく止まりうる。そこで、この設計では、観測の 1 周が使う DB の接続とロックのすべてに 1 つの締め切りを当て、次のようにする
  - 締め切りは、周の始めに決めた絶対時刻（`time.monotonic()` の値）として持つ。接続・ロック・読み出し・追記は、それぞれ待ちを始める時点で、締め切りから残り時間を求める。秒数を一度だけ渡すと、待ちが重なるたびに残り時間を数え直すので、比較全体の期限にならないためである
  - `store.open_existing` に、締め切りの引数 `deadline`（省略可。省略すれば今のまま）を足す。トランザクションには、`store.transaction` に引数を足すのではなく、トランザクションの本体を関数として受ける `store.run_within(store, body, deadline)` を新設する。`store.transaction` は `with` の呼び出し元へ接続を返すので、開始と終了だけをスレッドへ移しても、`with` の中の `lane.lock_plan` と SQL は呼び出し元で動き、PostgreSQL の排他の待ちを締め切りで打ち切れないためである（[contextlib.contextmanager の仕様](https://docs.python.org/3/library/contextlib.html#contextlib.contextmanager)）。`run_within` は、トランザクションの開始、`body(conn)`（計画の排他の取得・読み直し・追記）、コミットを、同じ 1 本のスレッドで続けて動かし、`body` の戻り値を返す。SQLite では呼び出し元のスレッドで動かし、PostgreSQL では使い捨てのスレッドで動かす（下の PostgreSQL の項）。`store.transaction` は変えず、締め切りの無いほかの経路は今のまま使う。`record_touches` は引数 `deadline` を受け、計画の排他の取得と追記を `body` にして `run_within` へ渡す。`compare` がほかの計画の DB を読む操作と、知らせと `seen` を読み直して書く追記も、`run_within` で動かす。`compare` は、索引と登録簿を読む前、ほかの計画の DB をそれぞれ開く前、追記のトランザクションを始める前に残り時間を求め、残りが無ければ何も書かずに打ち切る。`record_designs` と `record_diffs` も、追記を始める前に残り時間を求め、`record_touches` に周の締め切りを渡す
  - 締め切りに届いて書けなかった設計の記録は、事象を書かず、失敗の回数も増やさない。取得した設計の結果（触るファイル・出典・読めなかった理由）は、`Memory` の行ごとの設計の書き残しに、読んだリポジトリ（`<所有者>/<リポジトリ>`）と設計 PR の番号を照合のキーにして残す。マージのコミットは、キーではなく、書き残しの出典（`from` の `commit`）として持つ。次の周の `record_designs` は、行のリポジトリ（`Memory` がクローンのパスごとに持つ `<所有者>/<リポジトリ>`）と、行の文脈の `design_pr` が書き残しのキーと同じなら、GitHub を呼ばずに書き残しを最初の追記で書く。違えば書き残しを捨てて読み直す。行の文脈が持つのは `design_pr` の番号だけで、マージのコミットを持たない。そのため、コミットまで照合すると、GitHub から引き直す照会が周ごとに 1 回増える。マージ済みの PR のマージのコミットと、その版の文書はマージの後に変わらないので、リポジトリと番号が同じなら、書き残しの中身は次の周も正しい。追記が通ったら書き残しを消す。再起動で `Memory` が消えれば、まだ記録の無い行として設計の資料を読み直す。締め切りに届いて書けなかった差分の取得結果は、`Memory` の行ごとの読み残しに、読み終えた組（変えたファイルと、読んだ head とマージ先）のまま残す。リポジトリの一覧の読み取り済み時刻は進めず、`final` も書かない。次の周は、その組を GitHub から取り直さずに最初の追記で書き、I6 の条件はその周で求め直す。`from` は head とマージ先ごとの記録なので、間に head かマージ先が変わっても、残した組の中身は読んだ組について正しい。再起動で `Memory` が消えれば、ほかの読み残しと同じく取り直す
  - 1 回の DB の操作の予算（`budget`）を、保存先ごとに次のように決める。予算は、DB が正常に動いている構成で、接続と読み出しが通る時間である
    - SQLite: `peer_wait`（上限 `parallel-run.touches` に足す値で、既定は 2 秒）
    - PostgreSQL: `peer_wait` に、接続 2 本ぶんの接続の待ちの上限を足した値。接続 1 本の上限は、URL のホストの数に 2 秒を掛けた値である。接続を 2 本とするのは、表のバージョンの確かめと読み出しで接続を張り直すためである。2 秒は、psycopg が接続の試行 1 回ごとに課す待ちの下限である（[psycopg の接続のタイムアウト](https://raw.githubusercontent.com/psycopg/psycopg/master/psycopg/psycopg/conninfo.py) の `timeout_from_conninfo`）。たとえば、2 ホストの URL では 2 + 2 × 2 × 2 = 10 秒になる
  - 相手ごとの待ちは、この予算で区切る。ほかの計画の DB を開いて読むときの締め切りは、「今から相手の保存先の `budget` 秒後」と「周の締め切りから自分の保存先の `budget` 秒前」の早い方にする。「周の締め切りから自分の `budget` 秒前」で止めるのは、自分の DB への追記に時間を残すためである。その時点で相手の `budget` 秒も残っていなければ、まだ読んでいない相手は開かずに、未試行として `owed` に残し、追記へ進む。未試行は読めなかった回数（`failures`）に数えず、`owed` の項目の `skipped` を 1 増やす（`owed` に無ければ、進める前の自分の `seen` を境界にし、`failures: 0`・`skipped: 1` で足す）。たとえば、周の締め切りが既定の 60 秒で、自分と相手の予算がどれも 10 秒とする。先に開いた 5 件の計画の読み出しが、それぞれ予算の内の 9 秒、合わせて 45 秒かかると、自分の追記の予算を除いた残りは 5 秒で、予算 10 秒の 6 件目の計画は開けない。この計画を失敗に数えると、DB が正常でも毎周後回しになって回数が上限に届き、一度も比べないまま計画が完了してしまう
  - ほかの計画を開く順は、`skipped`（開かなかった周が続いた回数。`owed` に無い計画は 0）の大きい順にし、同じ値の中だけを計画の ID の順にする。開いた計画は、読めたかに依らず `skipped` を 0 に戻す。続いた回数で並べるのは、ID の順だけでは試す機会が回らないためである。1 周に 1 件しか開けない構成で、3 件の正常な計画 A・B・C があるとする。開かなかった計画を先にしても、その中を ID の順にすると、A を開いた周の次は B、その次は再び A が選ばれ、C は開かれない。続いた回数で並べると、1 周目に A（B と C が 1）、2 周目に B（A が 1、C が 2）、3 周目に C を開くので、どの計画も、相手の数と同じ周の数のうちに開かれる。`skipped` は耐久の記録ではなく `touches_compared` の `owed` に書くので、再起動をまたいでも順番は続く
  - `skipped` が 1 以上の計画は `owed` に残る。その計画の `failures` が先の周で上限に届いていても、自分の計画の行すべての最後の観測を書いた後に一度も開いていなければ（`final_tried` が偽）、計画は完了しない（`plan_complete`）。最後の観測を書いた後に開いて読めなければ、`final_tried` を真にする。その後の周に時間が残らず開かなくても、その計画は完了を妨げない。上限に届いた計画が 2 件以上あり、1 周にそのすべてを開けない構成でも、上の順で各計画が一度ずつ開かれた時点で完了できる。開いて読めた計画は比べ終えて `owed` から外れるので、完了の時点で `owed` に残るのは、失敗が上限に達して比べられなかった計画だけである。`complete_plan` は、その計画だけを `plan_completed.unverified` に書く
  - `peer_wait` を 2 秒にするのは、手元の DB の読み出しが 1 件あたりミリ秒の単位で、ほかの計画の書き込みのトランザクションも短く、2 秒あれば相手の書き込みが終わるのを待てるためである。周の締め切りは既定で 60 秒なので、2 ホストの PostgreSQL の相手でも 5 件は予算いっぱいまで待てる。ロックされた相手が 1 つあっても、ほかの相手との比較と、`owed` の失敗の回数を書く追記には時間が残る。そのため、同じ相手を毎周読めなければ失敗の回数が増え、上限に届いた計画は待たずに完了できる
  - SQLite: 締め切りがあれば、`open_existing` は、DB を開くときの 3 つの待ちをすべて締め切りで区切る
    - 保存先の共有のロック（`state.lock`）と、DB の実ファイルの共有のロック（`store.db_lock`）は、`LOCK_SH | LOCK_NB` で待たずに取る。取れなければ `store.StoreBusy` を投げる。これらを排他で持つのは、バックアップからの戻しなどの人の操作だけで、締め切りまでに放される見込みは無いためである
    - 表のバージョンの確かめ（`_read_version`）と、以後の読み出しと追記の接続は、接続を張るたびに、その時点の残り時間を `PRAGMA busy_timeout` とドライバの `timeout` にする。接続はプールせず（`NullPool`）、1 回の確かめや 1 つのトランザクションごとに張り直すので、値は接続ごとに求め直される。SQLite で待つのは `BEGIN IMMEDIATE` で書き込みのロックを取る所だけで、取った後はトランザクションの中で待たない。そのため、どの接続の待ちも締め切りを越えない。待ちが残り時間を超えれば `store.StoreBusy` になる。`PRAGMA busy_timeout` は今も接続ごとに打っているので、SQL 文は増えない
  - 保存先の共有のロック（`state.lock`）の持ち方: これまで、`durable.hold_existing_store` は、取ったロックをプロセスが終わるまで持っていた。この設計では、引数 `keep: bool = True` を足し、`compare` がほかの計画の DB を開くときだけ `keep=False` を渡す（`open_existing` の引数 `keep` から渡す）。`keep=False` では、このプロセスがまだその保存先のロックを持っていなければ、取ったロックを `Store` の後始末に載せ、読み出しを終えて `Store` を閉じるときに放す。自分の計画の保存先など、プロセスが既に持っている保存先では、新しくロックを取らず、持っているロックもそのまま持ち続ける。比較で一度読んだだけの相手の保存先のロックをプロセスの終わりまで持つと、その計画を `ndf progress restore` で戻すときに排他を取れないためである
  - PostgreSQL: psycopg の同期の接続と SQL の実行は、待っている間に呼び出し元へ制御を返さない。また、取り消しの要求（`Connection.cancel_safe`）は、送信が成功しても、サーバーが文を止めたことを保証しない（[PostgreSQL の取り消しの仕様](https://www.postgresql.org/docs/18/libpq-cancel.html)）。そこで、締め切りを次のように当てる
    - 締め切りのある操作（`open_existing` の表のバージョンの確かめ、`run_within` に渡したトランザクションの全体）は、使い捨てのスレッド（作業のスレッド）で動かす。作業のスレッドは `threading.Thread(daemon=True)` で起こし、結果を `concurrent.futures.Future` に入れる。呼び出し元は、残り時間を上限に `Future.result(timeout=...)` で待つ。`ThreadPoolExecutor` は使わない。`with` を抜けるときの `shutdown(wait=True)` と、プロセスの終わりの後始末が、置き去りにしたスレッドの終わりを待つためである
    - 締め切りに届けば、呼び出し元は `store.StoreBusy` を受けて、すぐに処理を続ける。取り消しと接続の終了は、呼び出し元がその場で起こす 2 本の使い捨てのスレッド（どちらも `daemon=True`）に分けて任せ、呼び出し元はどちらの終わりも待たない。作業のスレッドは SQL の応答を待っている間は自分で取り消しを送れず、呼び出し元が同期で送ると、`cancel_safe` の `timeout` が効かない libpq 17 未満では戻りが遅れうるためである（[Psycopg の cancel_safe の仕様](https://www.psycopg.org/psycopg3/docs/api/connections.html#psycopg.Connection.cancel_safe)）
      - 取り消しのスレッドは、作業のスレッドの接続へ `cancel_safe(timeout=1)` で取り消しを 1 回送る。libpq 17 未満では、この呼び出しが戻らないことがある。戻らなくても、誰もこのスレッドを待たない
      - 終了のスレッドは、取り消しのスレッドと別に起こす。そのため、終了の判断は取り消しの要求が戻るかに依らない。中身は下の「自分の計画の排他」の項にある
      - 後始末のスレッドの数は、作業のスレッドと別に、保存先ごとに数えて制限する。同じ保存先の前の取り消しのスレッドがまだ動いていれば、新しい取り消しのスレッドは起こさず、取り消しを送らない。終了のスレッドも同じく、保存先ごとに 1 本までにする。前の後始末が残っている保存先が再び締め切りに届いても、増えるのは作業のスレッドの置き去りだけで、その数は下の条件で保存先ごとに 2 本までである。取り消しを省いても、下のソケットを閉じる手順と終了の要求で排他は放される。作業のスレッドが終わっても後始末のスレッドが残る保存先で、時間切れのたびに後始末のスレッドを足すと、長く動く計画で戻らないスレッドが 1 本ずつ増え続けるためである（Value 2）
    - 各 SQL を送る前に残り時間を確かめる。SQLAlchemy の `before_cursor_execute` と `commit` のイベントで、締め切りを過ぎていれば `store.StoreBusy` を投げ、その文やコミットを送らずにトランザクションを巻き戻す。そのため、締め切りが文と文の間に来ても、置き去りにしたスレッドは次の文を始めず、追記をコミットしない
    - コミットを送った後、応答の前に締め切りに届いた場合だけ、呼び出し元が打ち切りとして扱った追記がコミットされうる。追記は事象の番号の確かめ（`append_events`）を通り、知らせは I4 の突き合わせで重ならないので、次の周はその追記を読んでから比べ、同じ知らせを 2 度書かない
    - 置き去りにした作業のスレッドが残っている保存先では、次の 2 つのどちらかに当たるまで新しい観測の操作を始めず、相手なら「読めない」、自分なら周の打ち切りとして扱う。(1) 作業のスレッドが終わった。(2) 下の終了の要求で、そのスレッドのサーバー側のセッションが終わったと確かめた。ただし (2) で再開できるのは、その保存先にほかの置き去りの作業のスレッドが無いときだけである。そのため、置き去りの作業のスレッドは保存先ごとに 2 本まで（セッションの終わりを確かめた 1 本と、その後に始めた操作の 1 本）で、それより増えない
      - (2) を足すのは、サーバー側のプロセスの終わりを確かめても、元の接続の応答を待つ作業のスレッドが戻るとは限らないためである。たとえば、元の接続の経路だけ応答が途絶え、終了のための新しい接続は通る場合がある。(1) だけを条件にすると、DB が新しい接続を受け付け、計画の排他も放された後に、元のスレッドの応答待ちだけで同じ保存先の観測と計画の完了が止まり続ける
      - 作業のスレッドを戻すため、終了のスレッドは、終了の要求の前に元の接続のソケットを手元で閉じる（下の項）。ソケットを `shutdown` すると、応答を待っている作業のスレッドの読み出しが誤りで戻る。戻った作業のスレッドは、その接続を閉じて終わる。手元の OS の操作なので、サーバーとの経路が途絶えていても働き、ふつうは (1) で再開する
    - 自分の計画の排他（`pg_advisory_xact_lock`）は、トランザクションが終わるまで放されない。そのため、置き去りにした作業のスレッドが排他を取ったまま SQL の応答を待ち続けると、同じ計画の観測の外の書き込み（レーンの起動、知らせ、オーガナイザーの `ndf lanes set`）が、その排他を待ち続ける。そこで、終了のスレッドが元の接続を閉じ、照合できたセッションだけを終わらせて排他を放す。サーバー側の上限は、その補いとして付ける
      - 締め切りのある接続を張るときに、接続の印を付ける。接続の印は、接続の引数の `application_name` に載せる `ndf-touches-<128 ビットの乱数の 16 進>` で、接続の要求に載るので問い合わせは増えない。接続を張った後に、実際に着いた先のアドレスとポート（`conn.info.hostaddr`・`conn.info.port`）と、サーバー側のプロセスの番号（`conn.info.backend_pid`）を控える。どれも問い合わせを増やさずに読める
      - 終了のスレッドは、締め切りから作業のスレッドの終わりを 1 秒待つ。終わらなければ、まず元の接続のソケットを `shutdown(SHUT_RDWR)` する（`conn.pgconn.socket` を `os.dup` で複製した記述子に対して打ち、複製だけを閉じる）。作業のスレッドは誤りで戻って接続を閉じる。このとき OS は、サーバーへ切断を送る。受信したまま読んでいないデータが残っていれば、接続のリセットを送る。経路が通じていれば、サーバーのプロセスは結果の送信中でも書き込みに失敗して終わり、トランザクションを巻き戻す
      - 次に、新しい接続を、控えたアドレスとポートだけを接続先にして張る（URL のほかのホストは使わない）。その接続で `SELECT pg_terminate_backend(pid, 1000) FROM pg_stat_activity WHERE pid = <番号> AND application_name = <接続の印>` を打つ。行が返らなければ、どのセッションにもシグナルを送らない。番号だけで打たないのは、複数のホストを並べた URL では、終了のための接続が別のサーバーに着き、そのサーバーにある同じ番号の別のセッションを終わらせうるためである（[libpq の複数ホストの指定](https://www.postgresql.org/docs/current/libpq-connect.html#LIBPQ-MULTIPLE-HOSTS)）。別のセッションが終わると、その利用者の処理の未コミットの書き込みが巻き戻る。アドレスで接続先を固定し、接続の印でセッションを照合するので、着いた先が別のサーバーでも、同じサーバーで番号が使い回されていても、接続の印の一致しないセッションには何もしない。接続の印は接続ごとの乱数なので、観測の接続でないセッションと一致することは無い
      - 終了のための接続は、応答の待ちにも上限を付ける。`connect_timeout` は 2 秒、`options` に `-c statement_timeout=3000`、TCP の死活の確かめ（`keepalives=1`・`keepalives_idle=1`・`keepalives_interval=1`・`keepalives_count=2`）と `tcp_user_timeout=3000` を載せる。サーバーとの経路が途絶えても、終了の要求の応答待ちはおよそ 3 秒で誤りになり、終了のスレッドは戻る。この上限を別に付けるのは、`pg_terminate_backend` の第 2 引数の 1000 ミリ秒が、サーバーがプロセスの終わりを待つ時間で、クライアントが応答を待つ時間を区切らないためである
      - 第 2 引数に待ちの上限（ミリ秒）を渡すと、`pg_terminate_backend` は終了のシグナルを送った時点ではなく、そのプロセスが実際に終わったときに真を返す。上限の時間が過ぎても終わらなければ偽を返す。引数を省いた呼び方は、シグナルを送れた時点で真を返すので、排他が放されたかは分からない（[PostgreSQL のサーバーシグナル関数](https://www.postgresql.org/docs/current/functions-admin.html#FUNCTIONS-ADMIN-SIGNAL)。第 2 引数は PostgreSQL 14 から。同じロールのプロセスなら特別な権限は要らない）。プロセスが終わればトランザクションは巻き戻り、排他は放される。そのため、真が返った時点を、排他が放されたと確かめた時点とする
      - 偽が返ったとき、行が返らなかったとき、接続か SQL が失敗したとき（権限が無い、サーバーへ繋げない、応答待ちの上限に届いた）は、排他が放されたと確かめられない。そのときは `run.log` に 1 行を書く
      - サーバー側の上限: 締め切りのある PostgreSQL の接続には、接続の `options` に `-c idle_in_transaction_session_timeout=<ミリ秒> -c statement_timeout=<ミリ秒>` を載せる。値はどちらも `seconds`（既定 60 秒）である。`statement_timeout` は文の実行中に、`idle_in_transaction_session_timeout` はトランザクションの途中でクライアントの次の文を待つ間に働く。どちらもサーバーだけで働くので、観測のプロセスがサーバーへ繋げなくても効く。ただし、サーバーが結果を送っている途中でクライアントが読まなくなり、送信が止まった状態は、どちらの設定の対象でもない（[PostgreSQL のタイムアウト設定](https://www.postgresql.org/docs/current/runtime-config-client.html)）。この状態は、上のソケットを閉じる手順で放す
      - 観測の外の書き込みが待つ時間の上限は、次の 2 つの場合だけに保証する。(a) 終了を確かめられたとき。締め切りから、およそ 1 秒と、接続の待ちの上限の 2 秒と、終了の待ちの 1 秒までになる。(b) 元の接続の切断かリセットがサーバーへ届いたとき。締め切りから、およそ 1 秒と、サーバーが書き込みか読み出しの失敗を知るまでの時間になる。ネットワークが途絶えてどちらも届かないときは、文の実行中か次の文を待つ間なら、置き去りにした時点から最大で `seconds` の 2 倍（既定 120 秒）のうちにサーバーが放す。結果の送信が止まった状態なら、解放の時間はサーバーと OS の TCP の設定に依り、この設計では上限を約束しない。終了を確かめられなかった場合は、上のとおり `run.log` に 1 行を書く
    - 増える費用は、締め切りに届いた操作 1 回ごとに、スレッド 2 本と取り消しの要求 1 回と、作業のスレッドが 1 秒で終わらなかったときのソケットの `shutdown` 1 回と接続 1 本と SQL 文 1 本である。前の後始末のスレッドが残っている保存先では、そのスレッドの分を起こさない。締め切りに届かない周では何も増えない。サーバー側の上限は、接続の要求に載せるだけなので、SQL 文を増やさない
    - 接続を張るときは、`connect_timeout` に psycopg の下限の 2 秒を渡す。試行 1 回ごとに当たる値なので、置き去りにしたスレッドの接続も、試行の数 × 2 秒で終わる。試行の数は URL のホストの数のほか、名前解決で増えることがある（[psycopg の接続の試行](https://raw.githubusercontent.com/psycopg/psycopg/master/psycopg/psycopg/_conninfo_attempts.py)）。増えても、呼び出し元はスレッドの待ちで締め切りに制御を取り戻す
    - サーバーの `statement_timeout` と `lock_timeout` は、比較全体の期限には使わない。どちらも 1 つの文、1 つのロックの取得ごとに当たるので（[PostgreSQL のタイムアウト設定](https://www.postgresql.org/docs/current/runtime-config-client.html)）、文が続けば待ちが積み重なり、比較全体の期限にならないためである。また、サーバーが応答しない間の待ちは区切れない。上の「サーバー側の上限」の `statement_timeout` は、期限ではなく、置き去りにしたトランザクションの排他を放す上限として使う。値は 1 周の上限の `seconds` で、観測の正常な文がこれに届くことは無い
  - PostgreSQL の締め切りの当て方は、次の案を比べて決めた。費用は、比較でほかの計画の DB を読むトランザクションと、自分の DB へ追記するトランザクションのそれぞれについて数える

| 案 | 1 つのトランザクションで増える SQL 文 | 比較全体の期限になるか | 採否 |
| --- | --- | --- | --- |
| トランザクションの始めに `SET LOCAL lock_timeout` と `SET LOCAL statement_timeout` を打つ | 2 本 | ならない。文ごと、ロックの取得ごとに残り時間を数え直す。サーバーが応答しない間は区切れない | 採らない |
| 接続の `options` に `-c lock_timeout=<ミリ秒> -c statement_timeout=<ミリ秒>` を載せ、接続の要求 1 つにまとめる | 0 本 | ならない。上の案と同じく文ごと、ロックの取得ごとに当たる | 採らない |
| 締め切りの時刻に取り消しを送るタイマーだけを置く | 0 本 | ならない。文と文の間に届いた取り消しは後の文に効かず、送信が成功してもサーバーが文を止めたことにはならない | 採らない |
| 操作を使い捨てのスレッドで動かして締め切りまで待ち、各文の前に残り時間を確かめる。締め切りに届けば取り消しを 1 回送る | 0 本。締め切りに届いたときだけ、取り消しを送る接続が 1 本増える | なる。呼び出し元は絶対時刻で制御を取り戻し、置き去りのスレッドは次の文を始めない | 採る |
| 表のバージョンの確かめと読み出しを同じ接続で済ませる（上の案のどれかと組み合わせる） | 0 本。ほかの計画 1 件あたりの接続が 2 本から 1 本に減る | 期限とは別の変更 | 採らない。`open_existing` は判定の入力を読むほかの経路とも共有しており、締め切りとは別に、接続の使い方を変える設計になるため |

  - 増えるのは、PostgreSQL の締め切りのある操作 1 回ごとの作業のスレッド 1 本だけで、プロセスの起動も DB への要求も増えない。締め切りに届いた操作だけ、取り消しのスレッドと終了のスレッドの 2 本と、上の取り消しと終了の要求が増える。SQLite では、スレッドを使わない
  - 締め切りに届いた接続の失敗は、`store._translated` で `store.StoreBusy` に読み替える。読み替えるのは、`deadline` を渡した操作で起きた次の 3 つである。psycopg の `ConnectionTimeout`（接続の待ちの上限に届いた。これまでは `StoreUnreachable` になっていた）、取り消された誤り（SQLSTATE `57014` の `query_canceled`）、スレッドの待ちが締め切りに届いたことである。`deadline` を渡さない経路の `ConnectionTimeout` は、これまでどおり `StoreUnreachable` にする
  - ほかの計画の DB を `StoreBusy` で読めなければ、その計画を「読めない」として扱い（`owed` に足し、異常系の表の「ほかの計画を読めない」と同じ）、残りの計画の比較を続ける。1 つの相手の排他や接続の待ちで、ほかの計画との比較と自分の追記まで止めないためである。自分の DB の接続か追記が `StoreBusy` になれば、異常系の表の「書き込みの衝突・断り」と同じく観測の周だけを打ち切り、耐久ワークフローは止めない
  - 打ち切った比較は、比較済みの事象番号も `owed` も進めないので、次の周の 1 回目の比較が同じ範囲を比べる。最後の観測を書いた周の 2 回目の比較が打ち切られたときは、次の周の 1 回目の比較が書き終えた時点で、上の `completable` のとおり完了を判定する
  - 1 回目の比較は周の始めに打つので、締め切りまでの時間をほぼすべて使える。比べる計画が多くても、手元の DB の読み出しは 1 件あたりミリ秒の単位なので、1 回目が毎周打ち切られることは見込まない
- 比べた案: 観測を別のスレッドか子のプロセスで走らせ、その間も読み直しを続ける。観測中に起動できるようになったレーンを、次の読み直しを待たずに起動できる。採らない。耐久ワークフローの手の順が実行ごとに変わり、再開のときに記録した順をたどれなくなる。また、短くなるのは最大で読み直しの間隔の 1 回分（60 秒）である
- この変更を入れる前の NDF が始めた耐久ワークフローの入力は `touches_every` を持たない。0 になり、記録した呼び出しの順は変わらない。その計画の完了は I6 を求めない（`require_final` は入力の `touches_every` が 0 でないときだけ真）。観測は、計画を区切りで止めて再開した次の耐久ワークフローから働く
- `lanes_workflow` の本体が変わるので `durable.FORMAT_SOURCE_HASH` を書き直す。呼び出しの順は上のとおり変わらないので `FORMAT` は上げない

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `policy`・`spec_of`・`lanes_workflow` | `progress/plan/run.py` | 変更 | 変えない | `touches_every` を渡す |
| `snapshot_of` | 同上 | 変更 | `(view, rows, found=None, moved=None, spent=(), now=None, require_final=False) -> dict` | 完了の判定へ `require_final` を渡す |
| `observe`・`complete` | 同上 | 変更 | 変えない | 入力から `require_final` を決める |
| `observe_touches` | 同上 | 新設 | `(spec: dict[str, Any]) -> dict[str, Any]` | 耐久ステップ。`touches.observe_cycle` を呼び、件数の要約、かかった秒数 `elapsed`、その周の最後の追記が比較の追記で、その中で読み直した畳み込みが完了の判定を満たしたか `completable` を返す |
| `_perform` | 同上 | 変更 | 変えない | `Touches` を `observe_touches` へ振る |
| `decide` | `progress/plan/run_decide.py` | 変更 | 変えない | 上の組み込み |
| `complete_plan` | `progress/plan/__init__.py` | 変更 | `(conn, pid: str, skipped: Sequence[tuple[int, int]] = (), require_final: bool = False) -> bool` | 完了の判定へ渡す。`owed` に残った計画があれば、`plan_completed` の事象の `unverified` に、その計画の ID・`reason`・`failures` を並べて書く。計画の状態の表示（`status`）も `unverified` を出す。`complete`（`run.py`）は今の `skipped` に加えて入力の `require_final` を渡す |
| `record_touches` | `progress/plan/touches.py` | 新設 | `(store, pid: str, drafts: list[model.EventDraft], deadline: Optional[float] = None) -> None` | 計画の排他の取得と観測の事象の追記を本体の関数にして `store.run_within(store, body, deadline)` へ渡す。`deadline` が無ければ `store.transaction` の中で同じ本体を呼ぶ。締め切りに届けば `StoreBusy` |
| `open_existing` | `progress/store.py` | 変更 | 引数 `deadline: Optional[float] = None`（`time.monotonic()` の絶対時刻）と `keep: bool = True` を足す | `deadline` があれば、SQLite は `state.lock` と DB の実ファイルの共有のロックを待たずに取り、接続を張るたびにその時点の残り時間を `busy_timeout` にする。PostgreSQL は、`connect_timeout` を 2 秒にし、接続の `options` にサーバー側の上限（`idle_in_transaction_session_timeout` と `statement_timeout`。値は `seconds`）を載せ、`application_name` に接続の印を載せて、着いた先のアドレス・ポート・プロセスの番号と一緒に控え、表のバージョンの確かめを作業のスレッドで動かして締め切りまで待つ。締め切りに届けば `StoreBusy`（接続の `ConnectionTimeout` を含む）。`keep=False` なら、新しく取った `state.lock` を `Store` を閉じるときに放す |
| `run_within` | 同上 | 新設 | `(store: Store, body: Callable[[Connection], T], deadline: float) -> T` | トランザクションの開始・`body(conn)`・コミットを同じスレッドで続けて動かし、`body` の戻り値を返す。SQLite は呼び出し元のスレッドで、接続の `busy_timeout` をその時点の残り時間にして動かす。PostgreSQL は作業のスレッドで動かし、各文とコミットの前に残り時間を確かめる。締め切りに届けば `StoreBusy` を投げ、取り消しと接続の終了を、取り消しのスレッドと終了のスレッドに分けて任せ、どちらも待たない。後始末のスレッドは保存先ごとに種類ごと 1 本まで、置き去りの作業のスレッドは保存先ごとに 2 本までにする |
| `transaction` | 同上 | 変えない | 変えない | 締め切りの無い経路は今のまま使う |
| `budget` | 同上 | 新設 | `(url: str, peer_wait: float) -> float` | 1 回の DB の操作の予算。SQLite は `peer_wait`、PostgreSQL は `peer_wait + 2 × 2 × <URL のホストの数>` |
| `hold_existing_store` | `core/durable.py` | 変更 | 引数 `keep: bool = True` を足す | `keep=False` で新しく取ったロックは、プロセスの終わりまで持たず、呼び手へ返して後始末に載せさせる |
| `other_views` | `progress/lane/machine.py` | 新設 | `(own_id: str, places: Iterable[tuple[str, str]]) -> tuple[list[PlanSide], dict[str, Place]]` | ほかの計画の畳み込みと、読めなかった計画の ID からその所在（`plan_id`・`cwd`・`plan`）への対応を返す。索引・登録簿で初めて見つけた計画も、読めなければ所在を返す |
| `observe_cycle` | `progress/plan/touches.py` | 新設 | `(spec: dict[str, Any], memory: Memory) -> dict[str, Any]` | 観測の 1 周（設計の記録 → 比較 → 差分の記録 → 差分の記録を書いたときだけもう一度比較）。`memory.diff_first` が真の周は、設計の記録 → 差分の記録 → 比較（`fresh: true`）の順にする |
| `record_designs` | 同上 | 新設 | `(ctx: Cycle) -> None` | ドキュメントレビューが済み、直近の設計の記録の `design_pr` が文脈の値と違う（記録が無い場合を含む）行へ、設計の触る場所を記録する。`Memory` に、行のリポジトリと文脈の `design_pr` が同じ書き残しがあれば、GitHub を呼ばずにそれを書く |
| `record_diffs` | 同上 | 新設 | `(ctx: Cycle) -> None` | PR の一覧の差分を読み、読み残しの組の変えたファイルを記録し、最後の観測を書く |
| `compare` | 同上 | 新設 | `(ctx: Cycle, others: Optional[Sequence[PlanSide]] = None) -> list[PlanSide]` | 比べ直す組の知らせと比較済みの事象番号を 1 つのトランザクションで書く（I7）。`others` を渡すと、ほかの計画を探さず読み直さずにそれを相手にする（最後の観測を書いていない周の 2 回目の比較）。`others` が `None` なら探して読み、`fresh: true` で書く。読んだほかの計画を返す |
| `gh_api` | 同上 | 新設 | `(cwd: Path, path: str, *flags: str, timeout: float) -> str` | `gh api` を打ち、標準出力を返す。`timeout` は、呼び手が渡す、GitHub の呼び出しの締め切り（周の締め切りから自分の DB の `budget` を引いた時刻）までの残り秒数 |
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
  - 最後の観測を書いた周の 2 回目の `compare` は、`others` を渡さずに呼び、1 回目と同じくマシンの索引・中継の登録簿・`places` からほかの計画を探して読み直す。`touches_compared` は `fresh: true` で書き、比べ直す組が無くても書く。このため、計画は次の観測の周を待たずに完了を記録できる（設計文書の I6）。この比較の中で完了の判定が真になれば、耐久ワークフローは `Sleep` を挟まずに次の読み直しを打ち、そこで観測より先に完了を判定する（上の「耐久ワークフローへの組み込み」の `completable`）。この比較が衝突か締め切りで打ち切られたときは、次の周の 1 回目の比較（いつも `fresh: true`）が比べ直し、その比較で完了の判定が真になれば、同じく待たずに完了を判定する。費用は、マシンの索引と登録簿のファイルの読み出し 1 回と、ほかの計画の DB の読み出しを読めた計画の数だけ足したものである。ほかの計画が無ければ DB の読み出しは増えない。プロセスの起動と GitHub の呼び出しは増えない
  - 1 回目の `compare` は、いつも `fresh: true` で書く
  - 別の計画の終わった行を相手に残す期間は、設計文書の「重なりの知らせの組の規則」の「相手に残す条件」に従う。自分の行が自分の最後の差分を比べ終えるまで（自分の行が実行中か、`fresh_seen` が自分の行の `final_seq` に届いていない間）は、相手の最後の観測まで `seen` が進んでいても、相手の行を外さない。相手の計画が `owed` に残っている間も、持ち越した比較を終えるまで相手の行を外さない
  - 観測の対象は、`kind: sprint` でスプリントを持つ行のうち、実行中か「終わって `final_seq` が無い」もの
  - 行のスプリントの定義と事象を読み、次の 3 つを得る
    - 工程「ドキュメントレビュー」が終了したか
    - 文脈の `branch` と `design_pr`
    - フェーズ `implement` に入ったか（工程の定義 `contracts/workflow/stages/*.json` の `phase` が `implement` の工程のうち、状態が未着手でも無効でもない工程が 1 つ以上あるか）
  - 行のリポジトリは、レーンの `repo`（クローンの絶対パス）か、無ければ耐久ワークフローの作業ディレクトリ。`<所有者>/<リポジトリ>` は、クローンの宣言済みのリモートの URL から `git.Git(clone).remote_repo()` でクローンのパスごとに 1 回だけ読み、`Memory` に持つ（GitHub には問わない）。読めなければ（`GitError`）、設計文書の「重なりの知らせの組の規則」のとおり、クローンの絶対パスをリポジトリの値にし、その行の設計の記録と最後の観測を理由付きの `files: null` で書く。`compare` はこの値をほかの計画のレーンのクローンにも使う。ほかの計画のレーンで `lane_repo` が無ければ、その計画の所在の `cwd` をクローンとする
  - 副作用: `gh`、計画のステートマシンへの追記
- `record_designs`: 対象は、`kind: sprint` で `mode_of(row)` が `design_modes` にある行である。印の有無、作業から作った行か、割り当てたレーンかに依らない（決定 3）。記録を持つ行は、文脈の `design_pr` が記録の `design_pr` と違うときだけ読み直す。失敗の回数（`touches_retry`）は、記録を書いた時点で 0 に戻る
- `assign`: 設計文書の決定 6 の 4 段の優先で、PR ごとに 1 つの行を選ぶ。段は上から次の順である。(1) 前にその行へ振り分けた PR (2) 番号が行の文脈の `design_pr` と等しい (3) head のリポジトリが行と同じで、head のブランチが行の文脈の `branch` と一致する (4) base が行のスプリントブランチである。段ごとに当たる行を求め、最も上の段の行を採る。同じ段に 2 つ以上あれば（レーンの名前, 行のキー）の辞書順で先の行を採る。`rows` の並びの順は結果に影響しない。`RowTarget` は `pulls`・`design_pr`・`branch`・スプリントブランチを持つ
- `record_diffs`: `assign` の結果のうち `PlanView` の行の `pulls` に無い PR は、ファイルを読めたかに依らず、その周の `touches_found` の `pulls` に載せる。読み終えた組が無ければ `files: []`・`from: []` で書く
- `record_diffs`: PR の一覧の読み方、読み残し、ファイルの読み方と head・マージ先の読み直し、一覧の読み取り済み時刻、途中で止めた走査の続け方は、設計文書の決定 6 のとおり。通常の一覧の取得は、リポジトリごとに 1 周あたり `pages` ページまでとする。最後の観測を確認する周（I6 の 1）は、その上限とは別に、全ページを読んだ後に一覧の 1 ページ目を 1 回読み直す。読み直しでは、更新時刻が走査の開始の時刻と等しいか後の PR を `assign` で振り分けて読み残しに足す。時刻はどちらも秒の単位なので、等しい時刻も含める。走査の開始の時刻は `gh api -i` の応答の `Date` ヘッダから取る。1 周の 1 リポジトリの追記は、行ごとに 1 件の `touches_found` にする
- `record_diffs`（確認が進まない周）: 全ページを読めたが、読み直した 1 ページ目が 100 件ちょうどで、どれも走査の開始の時刻と等しいか後なら、`final` を書かず、リポジトリの読み取り済み時刻をその周の走査の開始の時刻へ進める。そのリポジトリの最後の観測の済んでいない終わった行ごとに、読み終えられない周として `touches_retry`（`source: diff`）の回数を 1 つ増やし、理由を「確認の読み直しが進まない」にする。上限に届いた行は、その理由とリポジトリを持つ `files: null` で最後の観測を書く（設計文書の I6 の表）
- `compare`: ほかの計画は、マシンの索引と中継の登録簿の所在に、記録した所在（`PlanView.places`）を足して読む。計画が完了すると索引から外れるため、終わった行の最後の観測を、比べる前に見失わないようにする。再起動で消えないように、所在は `touches_compared` の `places` に書く
  - `places` に無い計画を見つけた周は、重なりが無くても、その計画の DB を読めなくても `touches_compared` を書く
  - `other_views` は、読めなかった計画の ID と所在も返す。`compare` は、読めなかった計画の所在を、`owed` と同じトランザクションの `touches_compared` の `places` に書く（索引・登録簿で初めて見つけ、まだ一度も読めていない計画を含む）。読めない間に相手が完了して索引と登録簿から消えても、記録した所在から DB を開き直すためである。`compare` は、読めなかった計画が `owed` に無ければ、進める前の自分の `seen` を境界とし、`failures: 1` と理由を付けて `owed` に足す。`owed` にあれば、境界を変えずに、その周で初めて読めなかったときだけ `failures` を 1 つ増やし、理由を書き換える（同じ周の 1 回目と 2 回目の両方で読めなくても 1 回）。時間が残らず開かなかった計画は、`failures` を増やさずに `skipped` を 1 増やす。開いた計画は `skipped` を 0 に戻し、自分の計画の行すべての最後の観測を書いた後に開いて読めなければ `final_tried` を真にする（上の「耐久ワークフローへの組み込み」の相手ごとの待ち）。読めた計画が `owed` にあれば、その計画との組だけ境界を比較済みの事象番号の代わりに使う。`dirty`、`notices` に渡す `scope_log` の範囲、`ordered_since` の `seq` のどれも境界から求める。比べ終えた計画は `owed` から外し、その値を同じトランザクションの `touches_compared` に書く
  - 完了した計画を `places` から外すのは、次の 3 つがそろった周だけである。(1) その計画が完了している。(2) その計画の最後の事象まで比べ終えた。(3) その計画の行がどれも、設計文書の「重なりの知らせの組の規則」の「相手に残す条件」から外れた。(3) には、自分の行が自分の最後の差分を比べ終えた（自分の行が終わり、`fresh_seen` がその行の `final_seq` に届いた）ことと、その計画が `owed` に無いことが入る。`owed` に残る計画の行は、持ち越した比較を終えるまで、`overlap_pairs` に渡す相手からも外さない。条件を (1) と (2) だけにすると、相手が、自分の最後の観測を書く周の 1 回目の比較より前に完了した順序で、知らせが出なくなる。その周の 1 回目の比較で相手の最後の事象まで読んで `places` から外すと、相手は索引からも消えているので、2 回目の比較で相手を見つけられない。そのため、自分の最後の差分を相手と比べず、同じファイルを変えていても知らせが出ない。読めない所在は残して次の周で読み直す
- `notices`
  - 「新しく重なり始めたファイル」は、`overlaps` の `scope_files` のうち、次の 3 つのどれかに当たるもの
    - `view.design_overlaps` の同じ組に無い
    - `view.scope_log` の比較済みより後の変更を行ごとに順に当てると、途中のどこかで重なりが途切れていた。途切れたかは、要素の種類で見る。`label` が実ファイルのパス（規則 1〜3）なら、自分の行の触る場所のどれかがそのパスを含み（`touches_meet` に、そのパスをリテラルとして渡す）、相手の行も同じであることを、各時点で確かめる。`label` が宣言の組（規則 4）なら、自分の行の触る場所が `own` の値を、相手の行の触る場所が `other` の値を、`_norm` でそろえた値として持ち続けていることを確かめる。そのため、重なりの続く組の片方に無関係なパスを足しても、途切れたとはみなさない
    - 比較済みより後に、組の間に前後の鎖があった時点がある（呼び手の `compare` が `ordered_since` で求め、`reordered` の組の集まりとして渡す）
  - `reorderable` は、組の両端が同じ計画のときだけ、未着手か、実行中でフェーズ `implement` に入っていない行のレーンを載せる。別の計画の組は空にする
  - 比べ直さなかった組の `design_overlaps` は引き継ぎ、重なりが無くなった組と、前後の鎖ができて相手から外れた組は `files: []` にする。`after` を変えた事象が比較済みより後にあれば、`compare` は自分の計画の行をすべて比べ直しの対象（`notices` の引数 `dirty`）に入れる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `gh_api` | GitHub を読めない | `gh` の非 0 終了、出力が形に合わない | `gh_api` | `FetchError` を投げる | `run.log` に 1 行 | 次の周で読み直す |
| `record_designs` | 取得の失敗 | `DocsUnreadable`・`FetchError` | `record_designs` | 再試行（`touches_retry`。上限で `files: null`） | 理由は `files: null` の事象に残る | 回数は DB にあり、再起動をまたぐ |
| `record_designs` | 必要な記載が無い、`design_pr` が無い | `Scope.files` が `None` など | 同上 | `files: null` を 1 度だけ書く | 事象の `reason` | 同じ行と設計 PR の番号の組は読み直さない |
| `record_diffs` | 一覧・ファイル・head とマージ先の読み直しの失敗、head かマージ先の変化 | `FetchError`、head かマージ先の不一致 | `record_diffs` | 読み残しに残して再試行。終わった行は I6 の表の区分で失敗に数える | `run.log` に 1 行 | 次の周で読み直す |
| `observe_cycle`・`compare` | クローンのリポジトリの名前を読めない | クローンが無い、宣言したリモートが無い、URL が GitHub でない（`GitError`） | `observe_cycle` | クローンの絶対パスをリポジトリの値にして比較を続け、`seen` を進める。自分の計画の行は、設計の記録と最後の観測を理由付きの `files: null` で 1 度だけ書く | `run.log` に 1 行。`files: null` の理由は事象に残る | 打ち直した耐久ワークフローが名前を読み直す。`files: null` を書いた行は読み直さない |
| `compare` | ほかの計画を読めない | DB が無い・形が違う・相手ごとの締め切り（相手の `budget`）までにその DB の接続かロックを取れない（`StoreBusy`。PostgreSQL の `ConnectionTimeout` と取り消しを含む）・DB へ繋げない（`StoreUnreachable`）・前の周に置き去りにしたスレッドが残っている | `other_views` | その計画を飛ばして続け、自分の `seen` は進める。その計画が `owed` に無ければ、進める前の自分の `seen` を境界として足す。周ごとに `failures` を数える | `run.log` に 1 行。上限に届いたまま完了した計画は、`plan_completed` の `unverified` と計画の状態の表示に出る | 次の周で読み直す。読めた周に、その計画との組だけ境界から比べ、比べ終えたら `owed` から外す。上限に届くまで計画は完了しない |
| `compare` | ほかの計画を開かなかった | 相手の `budget` 秒も残っていない | `compare` | 開かずに続け、自分の `seen` は進める。`owed` の項目の `skipped` を 1 増やし（無ければ境界と `failures: 0`・`skipped: 1` で足す）、`failures` は増やさない | 無し | 次の周は `skipped` の大きい計画から開く。`failures` が上限に届いた計画は、自分の最後の観測の後に一度開いて読めなかった（`final_tried`）なら、`skipped` が 1 以上でも完了を妨げない |
| `run_within`（PostgreSQL） | 締め切りの後も作業のスレッドが終わらない | サーバーが応答しない、取り消しが効かない、取り消しの要求が戻らない | 取り消しのスレッドと終了のスレッド | 取り消しを 1 回送る（同じ保存先の前の取り消しのスレッドが残っていれば送らない）。終了のスレッドは、取り消しの戻りを待たずに、締め切りから 1 秒後も作業のスレッドが終わらなければ、元の接続のソケットを `shutdown` し、控えたアドレスとポートへの接続で、番号と接続の印の両方が一致するセッションだけに `pg_terminate_backend(pid, 1000)` を打つ。真が返れば排他が放されたとみなす。一致する行が無ければシグナルを送らない。前の終了のスレッドが残っている保存先では起こさない。呼び出し元はどちらも待たない | 終了を確かめられないとき（偽が返った、一致するセッションが無い、終了の要求が失敗した、応答待ちの上限に届いた）だけ `run.log` に 1 行 | 元の接続の切断がサーバーへ届くか、プロセスが終われば、計画の排他が放され、観測の外の書き込みが進む。経路が途絶えたときは、文の実行中か次の文を待つ間なら最大で `seconds` の 2 倍（既定 120 秒）のうちにサーバーが放す。結果の送信が止まった状態では上限を約束しない。その保存先の次の観測の操作は、作業のスレッドが終わったときか、ほかに置き去りの作業のスレッドが無く、終了を確かめたときに始める |
| `compare`・`record_designs`・`record_diffs` | 周の締め切りに届いた | 読み出しか追記を始める前に残り時間が無い、自分の DB の接続か追記の待ちが締め切りに届いた（SQLite の `busy_timeout`、PostgreSQL の接続の `ConnectionTimeout`、スレッドの待ち、取り消し。どれも `StoreBusy` に読み替える） | `compare`・`record_touches` | 何も書かずに打ち切る。ほかの計画の DB の待ちが相手ごとの締め切りに届いたときは打ち切らず、その計画を読めないとして続ける（上の行） | `run.log` に 1 行。耐久ワークフローは止めない | 比較済みの事象番号と `owed` が進まないので、次の周の 1 回目の比較が同じ範囲を比べる。書けなかった設計の取得結果と差分の取得結果は `Memory` に残し、次の周に GitHub を呼ばずに最初の追記で書く。再起動で `Memory` が消えれば読み直す |
| `observe_cycle` | 書き込みの衝突・断り | `store.Conflict`・`store.StoreBusy`・`model.Refused`（計画が止まった） | `observe_cycle` | この周を打ち切る | `run.log` に 1 行 | 比較済みの事象番号が進まないので次の周で同じ比較をする |

どの失敗でも耐久ワークフローは止めず、レーンの起動と生死の判定は続ける。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `parallel-run.touches` | 設定 | `contracts/limits/parallel-run.touches.json` | `interval: 300`、`fetches: 20`、`pages: 10`、`seconds: 60`、`attempts: 3`、`skew: 300`、`peer_wait: 2`。`read_by` は `ndf.progress.plan.run`・`ndf.progress.plan.touches` |
| `Memory` | 型。リポジトリごとの一覧の読み取り済み時刻、途中で止めた走査（その走査の開始の時刻と、次に読むページの番号）、行ごとの読み残し、行ごとの設計の書き残し（照合のキーのリポジトリと設計 PR の番号、触るファイル・理由、マージのコミットを含む出典）、行ごとの終わりの後の走査の時刻（行が終わったと観測した周の、一覧の 1 ページ目の `Date`）、クローンのパスごとのリポジトリの名前 | `progress/plan/touches.py`（モジュールの中の、計画の ID ごとの辞書） | 空。プロセスを起動し直すと消え、最初の周が決定 6 のとおり作り直す |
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
| `observe_cycle`・`record_designs` | `design_results.scope_of`・`design_commit`、`units_files.Tree`、`command.read_current`、`model.fold` | 定義を読んだ | 使う |
| `record_diffs`・`gh_api` | `adapters/github.GitHub.rest` | `adapters/github.py` の関数の一覧を読んだ | 使わない。設計文書が `gh api` で読むと定めており、応答の `Date` ヘッダが要る |
| `compare` | `table.open_request`・`close_request` | 定義を読んだ | 使う |
| `assign`・`pick`・`is_final`・`counted`・`notices` | `run_decide.py`、`rules.py` | 全関数の一覧を読んだ | 当たる部品は無い |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `decide` | 5 回に 1 回 `Touches`。同じ読み直しでレーンの起動か知らせの手があれば、それらを先に返してから `Touches` を返し、`Touches` の結果の後は `Sleep(poll − elapsed)`。`elapsed` が 45 秒なら 15 秒、`poll` 以上なら 0 秒。`completable` が真の結果の後は `Sleep` を返さずに次の読み直しを返し、その読み直しで完了の手を返す | `touches_every` が 0 なら返さない。同じ読み直しで 2 回目の `Touches` を返さない。`completable` が真でも完了の条件がそろわなければ、その読み直しの後は通常の `Sleep(poll)` に戻る | 止めた計画では返さない |
| `snapshot_of`・`complete_plan` | `final` があり、`fresh_seen` が届いていれば完了。`owed` の計画が上限に届いて完了すると、`plan_completed` の `unverified` にその計画の ID と理由が載る | 入力に `touches_every` が無ければ求めない | 無ければ完了しない |
| `observe_cycle` | 下の「`observe_cycle` の観点」 | 同左 | 同左 |
| `record_designs` | 下の「`record_designs` の観点」 | 同左 | 同左 |
| `record_diffs` | ファイルと名前を変えた元のパス。確認の周の走査の間に 1 ページ目へ動いた PR を、読み直しで読み残しに足す | 101 件の一覧、取得の上限。ページの上限に届いた走査は、次の周に続きのページから読み、読み終えた周に読み取り済み時刻を続けた走査の開始へ進める。時間の上限に届いた周は新しい呼び出しを始めない。GitHub の呼び出しは、周の締め切りから自分の `budget` を引いた時刻より後に始めない。差分の取得の後の追記が締め切りで `StoreBusy` になると、読み終えた組は `Memory` に残り、読み取り済み時刻は進まず、次の周は GitHub を呼ばずに（呼び出しを数えて確かめる）その組を最初の追記で書く | head の変化、読む間のマージ先の変化、記録の後にマージ先だけが変わった PR は読み直す、読み残しの間にマージ先を変えて `Memory` を空にしても同じ行で読む、ページの失敗 |
| `compare` | 下の「`compare` の観点」 | 同左 | 同左 |
| `gh_api` | 標準出力を返す | `-i` のヘッダと本文の分離。GitHub の呼び出しの締め切り（周の締め切りから自分の `budget` を引いた時刻）の 1 秒前に始めた呼び出しには 1 秒の時間切れが渡る。周の締め切りまでの残りは渡らない（時計と起動を差し替えて確かめる） | 非 0 と時間切れで `FetchError` |
| `record_touches` | 追記する | — | 番号が違えば `Conflict` |
| `other_views` | 自分の計画を除く | 同じ計画の 2 つの所在は 1 回 | DB の無い所在を飛ばし、その計画の ID と所在を読めなかった側に返す。索引で初めて見つけた計画でも所在を返す |
| `assign` | base と head の振り分け。初回の観測の前に行 A の設計 PR のマージ先を行 B のスプリントブランチへ変えると A だけ。`rows` の並びを入れ替えても同じ。振り分け済みの PR は、マージ先を変えても同じ行。観測の対象の別の行のブランチへ付け替えても元の行だけ。元の行が `rows` に無ければブランチで振り分ける | `doc_prs: base` の設計 PR | フォークの同名ブランチは振り分けない |
| `pick` | 終わった行が先 | 上限ちょうど | — |
| `is_final` | 3 条件で真 | `since` が `ended_scan` と等しければ真、1 秒前なら偽。`ended_scan` が無ければ偽 | 一覧を読めない周、確認の読み直しを読めない周、ページか時間の上限で走査を続けた周は偽 |
| `record_diffs`（確認の読み直し） | PR が 1 本も無いリポジトリで、行が終わると、空の一覧を読み切った周に `listed` が真になり、`final: true` が書かれる | 時刻を固定した入力で、1 ページ目の応答の `Date` と同じ秒に更新された未読の PR が 2 ページ目から 1 ページ目へ動くと、読み直しで読み残しに足され、その周は `final: true` を書かない。1 ページ目が 100 件ちょうどで、どれも `Date` と等しいか後なら `listed` は偽。その周は読み取り済み時刻を走査の開始の時刻へ進め、`touches_retry` を 1 つ増やし、次の周の走査は、その時刻と同じか、それ以降に更新された PR を読む。読み直した 1 ページ目に入り切らなかった、`Date` と同じ秒に更新された PR が 2 ページ目にあると、次の周の走査がその PR を読んで読み残しに足す（境界を厳密な `>` で比べると落ちる）。これが上限の回数続くと、理由「確認の読み直しが進まない」の `files: null` が書かれる | — |
| `counted` | 失敗で 1 増える | 成功は、前に失敗があるときだけ 0 を書く | 上限で真 |
| `notices` | 新規・追加・開き直し。別の計画の組は `reorderable` が空。glob どうしの重なりが続く組の片方の触る場所に無関係なパスを足しても、新しく重なり始めたとはしない | 観測を挟まない再発、回答済みの継続 | 同じ重なりでは何も書かない |

**`observe_cycle` の観点**（条件と期待する結果を 1 文ずつ並べる）

- 正常
  - `gh` を差し替えて 1 周の記録と知らせ
  - 差分の取得を始める前に、設計の記録までの `seen` が書かれている
  - `completable` は、比較の追記の中で読み直した畳み込みが完了の判定を満たした周だけ真になる
  - 計画の 2 つの行が別々の周に終わると、先に終わった行の最後の観測を書いた周は偽で、後の行の周は真になる
  - 最後の観測を書いた周の 2 回目の比較が締め切りで打ち切られると偽で、次の周の 1 回目の比較が書き終えると真になる
  - `owed` の相手が復旧して比べ終えた周の 1 回目の比較でも、ほかの完了の条件がそろっていれば真になる
  - `poll` を 5 秒にし、1 ホストの PostgreSQL の URL（`budget` 6 秒、周の締め切り 18 秒）で、設計の記録の追記に 6 秒、1 回目の比較に 12 秒かかる時計を毎周与えても、差分用の GitHub の呼び出しは 2 周に 1 回以上始まり、読み残しの PR の変えたファイルが記録されて最後の観測に届く（`diff_first` が無いと、差分の呼び出しが 1 回も始まらず落ちる）
  - 差分を先に打った周の比較は `fresh: true` で書かれ、2 回目の比較は打たれない
  - 観測が 1 秒で終わる周の待ちは `Sleep(4)` で、18 秒まで待たない
- 境界値
  - 打ち直しで知らせが増えない
  - 1 回目の比較の後に差分の記録を書き、2 回目の比較が打ち切られた周は、1 回目の比較で完了の判定が真でも `completable` は偽
- 異常
  - 追記の衝突で打ち切り、次の周で比べる
  - 自分の DB への接続が `ConnectionTimeout`（偽物の接続で投げる）になると、その周だけを打ち切り、耐久ワークフローは止まらない

**`record_designs` の観点**（条件と期待する結果を 1 文ずつ並べる）

- 正常
  - 設定を置き換える
  - 印の無い行、作業から作った行、割り当てたレーンの行にも記録する
  - 記録の後に文脈の `design_pr` が変わり、ドキュメントレビューが再び済むと記録し直し、変わらない周と済む前の周は読まない
- 境界値
  - 上限の 1 回前の失敗と再起動
  - `record_touches` に周の締め切りが渡る
  - 追記が締め切りで `StoreBusy` になると、事象も失敗の回数も書かず、取得した結果が `Memory` に残る
  - 次の周は GitHub を呼ばずに（呼び出しを数えて確かめる）その結果を最初の追記で書く
  - この周に設計 PR やマージのコミットを読む照会も打たない
  - 間に文脈の `design_pr` を別の番号に変えると、書き残しを捨てて読み直す
  - 間に `Memory` を空にすると（再起動）、次の周は設計の資料を読み直す
- 異常
  - 記載が無ければ 1 度だけ `files: null`

**`compare` の観点**（条件と期待する結果を 1 文ずつ並べる）

- 正常
  - 知らせと `seen` が同じトランザクション
  - 最後の観測を書いた周の 2 回目の比較は、ほかの計画を読み直して `fresh: true` で書き、計画が次の観測の周を待たずに、次の読み直しで完了する
  - 設計文書のテスト設計の「I6（2 つの計画が同じ周に終わる）」の (a)・(b) の順序で、少なくとも一方に知らせが開く
  - 最後の観測を書いていない周の 2 回目の比較は、索引・登録簿・ほかの計画の DB を読まず（読み出しを数えて確かめる）、1 回目より後に事象のある自分の行だけを比べる
  - 最後の観測を書いた周の読み出しは、ほかの計画が無ければ索引と登録簿の 1 回だけ、K 件あれば DB の読み出しが K 回増える（数えて確かめる）
  - 読めなかった計画を再び読めた周に、境界より後に変わった自分の行がその計画の行と比べられ、`owed` から外れる
  - 読めない間に重なりを解いて戻すと、再発として知らせが開く
- 境界値
  - 相手を 1 回読んだ後に `Memory` を空にし（再起動）、相手が完了して索引から消えても、記録の所在から最後の観測を読んで知らせを開く
  - 別の計画 B が、自分の最後の観測を書く周の 1 回目の比較より前に完了して索引から消える順序で、1 回目の比較が B の最後の事象まで読んでも `places` に B が残り、2 回目の比較が B を読み直して、同じファイルを変えた組の知らせが開く
  - 最後の観測を書いた周の 2 回目の比較で B の DB を読めないと、`owed` に B が残って完了せず、次の周に読めれば比べてから完了する
  - A が B の最後の観測を読んだ後、A の最後の観測を書いた周の比較で B の DB を読めず、A の `fresh_seen` が A の最後の観測に届く順序でも、B の DB が復旧した周に B の行が相手に残り、A の最後の差分と B の行が比べられて、同じファイルを変えた組の知らせが開く（`owed` の条件を外すと落ちる）
  - 初めて見つけた計画 C の DB を読めなかった周に、C の所在が `owed` と同じ `touches_compared` の `places` に書かれる
  - その後 C が完了して索引と登録簿から消え、C の DB が復旧すると、記録の所在から C を読んで比べ、`owed` から外れる（読めた所在だけを `places` に書くと落ちる）
  - 締め切りの残りが 0 になった時点（時計を差し替える）で、DB の読み出しと追記を始めずに打ち切り、次の周に同じ範囲を比べる
  - 時計を差し替え、ほかの計画の DB を開く関数を、1 件目の計画では待たずに `StoreBusy` を投げる偽物に差し替える
  - このとき、1 件目の計画に渡した締め切りが「今から相手の `budget` 秒後」と「周の締め切りから自分の `budget` 秒前」の早い方であること、1 件目が `owed` に入って `failures` が 1 増えること、2 件目の計画との比較と自分の追記が続くことを確かめる
  - 相手の `budget` 秒も残らない時計では、残りの計画を開かずに `owed` に `skipped: 1` で入れ、`failures` は増やさず、追記は打つ
  - 次の周は、その計画を先に開く
  - 1 周に 1 件しか開けない時計で、3 件の正常な計画 A・B・C を毎周与えると、1〜3 周目に A・B・C が 1 回ずつ開かれ、C が 3 周目までに比べられる（`skipped` の中を ID の順にすると C が開かれず落ちる）
  - この順は、2 周目の後に `Memory` を空にしても（再起動）、記録の `skipped` から続く
  - 1 周に 1 件しか開けない時計で、読めない計画 2 件が自分の最後の観測より前に `failures` の上限に届くと、最後の観測の後の 2 周で 1 件ずつ開かれて `final_tried` が真になり、3 周目を待たずに計画が完了する
  - `plan_completed.unverified` には 2 件が載る
  - 同じ時計で、うち 1 件が 2 回目に開いた周に読めると、その計画は比べられて `owed` から外れ、`unverified` には読めなかった 1 件だけが載る
  - 周の締め切りが 60 秒、自分と相手の予算が 10 秒で、先に開く 5 件の計画の読み出しがそれぞれ 9 秒（相手ごとの締め切りの内）かかる時計を毎周与えても、6 件目の計画は 2 周目の始めに開かれて比べられ、`failures` が上限に届いて完了することは無い
  - 各相手に渡した締め切りが、今から 10 秒後を越えないことも確かめる
  - 前の周で `failures` が上限に届いた計画が、自分の最後の観測の後に一度も開かれないまま時間切れで `skipped: 1` になると、計画は完了せず、次の周にその計画を開いた後に完了を判定する
  - `poll` を 5 秒にし、1 ホストの PostgreSQL の URL（`budget` 6 秒）で周を始めると、周の締め切りは 18 秒後になり、GitHub の呼び出しを 1 回始め、ほかの計画を 1 件開き、自分の追記を書く
  - `budget` は、SQLite の URL で `peer_wait`、2 ホストの PostgreSQL の URL で `peer_wait + 8` になる
  - 2 ホストの PostgreSQL の相手は、既定の `peer_wait` と時計を少し進めた状態でも、表のバージョンの確かめと読み出しの 2 本の接続を張り、比べ終えて `owed` に入らない
  - ほかの計画の DB を開く関数が `ConnectionTimeout` を投げる偽物なら、その計画は `StoreBusy` として `owed` に入り、比較は続く
  - 同じ計画を毎周 `StoreBusy` にすると、`failures` が上限に届き、計画が完了する
  - SQLite では、接続を張る関数を差し替えて、時計を進めながら 2 本の接続を張り、それぞれの `PRAGMA busy_timeout` がその時点の残り時間であることを、打った文の記録で確かめる
  - `state.lock` と DB の実ファイルのロックを別のハンドルで排他に取っておくと、待たずに `StoreBusy` になる（ファイルのロックは待たずに断られるので、実時間の待ちは入らない）
  - SQLite で、`keep=False` で開いた相手の保存先は、`Store` を閉じた後に別のハンドルで `state.lock` を排他で待たずに取れる
  - 自分の保存先は、比較の後も共有のロックが残る
  - PostgreSQL では、スレッドの待ちと接続を差し替えて確かめる
  - 待ちがすぐに時間切れを返す偽物では、呼び出し元が `StoreBusy` を受けて続き、取り消しが 1 回送られる
  - 取り消しが効かない偽物（`cancel_safe` は成功するが文は戻らない）でも、呼び出し元は締め切りで続き、その保存先の次の操作は始めずに「読めない」になる
  - 締め切りが文と文の間に来る時計では、次の文もコミットも送られず、追記は書かれない
  - `record_touches` の本体（計画の排他の取得と追記）は、`run_within` の作業のスレッドで動く（動いたスレッドを記録して確かめる）
  - 取り消しの要求が戻らない偽物（`cancel_safe` が、テストが放すまで待ち続ける）と、排他を取ったままコミットの応答を待ち続ける作業のスレッドの偽物を組み合わせる
  - このとき、呼び出し元は締め切りで `StoreBusy` を受けて戻る
  - 終了のスレッドは、`cancel_safe` が戻らないまま、別の接続で控えたプロセスの番号に `pg_terminate_backend(<番号>, 1000)` を打つ
  - 偽物はそれで排他を放して真を返し、同じ計画への締め切りの無い書き込み（レーンの起動の `lane.lock_plan`）が排他を取って進む
  - `pg_terminate_backend` が偽を返す偽物では `run.log` に 1 行が書かれる
  - 2 ホストの URL で、作業のスレッドの接続が 2 つ目のホストに着き、1 つ目のホストにも同じプロセスの番号の別のセッションがある偽物では、終了のための接続は 2 つ目のホストのアドレスとポートだけへ張られる
  - 偽物の 1 つ目のホストへ着いた場合も、接続の印が一致しないので、`pg_terminate_backend` はどのセッションにも打たれず（偽物のサーバーが受けたシグナルを数えて確かめる）、`run.log` に 1 行が書かれる
  - 元の接続のソケットだけが応答せず、終了のための接続は通る偽物では、終了のスレッドがソケットを `shutdown` し、作業のスレッドが誤りで戻って接続を閉じ、その保存先の次の操作が始まる
  - `shutdown` の後も作業のスレッドが戻らない偽物では、終了を確かめた時点でその保存先の次の操作が始まり、その操作も締め切りに届くと、さらに次の操作は始まらず「読めない」になる（作業のスレッドが 3 本にならないことを数えて確かめる）
  - 前の取り消しのスレッドと終了のスレッドが戻らないまま残る保存先で、作業のスレッドが終わった後に同じ保存先が再び締め切りに届くと、取り消しのスレッドも終了のスレッドも新しく起こされない（起こしたスレッドを数えて確かめる）
  - 終了のための接続の引数に、`connect_timeout`・`statement_timeout`・TCP の死活の確かめ・`tcp_user_timeout` が載る
  - 締め切りのある接続の `options` に `idle_in_transaction_session_timeout` と `statement_timeout` の値（`seconds` のミリ秒）が載ることを、接続の引数の記録で確かめる
  - 1 秒の待ちは差し替える
  - `connect_timeout` には 2 が渡る
  - `57014` の誤りと、`deadline` を渡した操作の `ConnectionTimeout` は `StoreBusy` に、`deadline` の無い操作の `ConnectionTimeout` は `StoreUnreachable` に読み替わる
  - どのテストも、実際の `busy_timeout`・ロック・接続・スレッドの待ちが切れるのを待たない
- 異常
  - 読めない計画を飛ばす

## 計画の書き方・規約と、オーガナイザーの手順

満たす決定: 決定 3・7・9、受け入れ条件 #4295-2・#4295-5

| ファイル | 変える中身 |
| --- | --- |
| `contracts/workflow/parallel-plan.schema.json` | `$defs/lane` に任意の `touches_from_design`（真偽値）を足す |
| `skills/issue-plan-strategy/references/parallel-plan.md` | キーの表に `touches_from_design` を足す。ドキュメントレビューの工程を持つモードのスプリントのレーンに付けること、`touches` には予想する範囲を書くこと、粗い範囲の重なりを避ける `after` を付けないことを書く |
| `skills/development-workflow/references/parallel-checks.md` | I13 の行を、行の触る場所（設計の記録かレーンの設定）を比べ、設計の値を待つ行を外す、に直す |
| `skills/development-workflow/references/parallel.md` | 知らせの表に `request_opened`・`touches_overlap` を足す。`reorderable` のレーンへ `after` を足すか、そのまま進めて base-sync で直すかを決めて閉じる。`reorderable` が空の組は base-sync で直す。`touches_overlap` の知らせは、閉じなくても計画が完了する |
| `skills/design/references/design-template.md` | 触るファイルの列の決まりに `` `<パス>::<名前>` `` の書き方（1 つの名前を 1 つのバッククォート）を足す |
| `skills/implementation-plan/SKILL.md` | タスクの `files` は設計の結果の触るファイルを `<パス>::<名前>` まで写す。同じファイルを触る単位の依存は、値が重なる（名前が無いか交わる）ときに要る、に直す |
