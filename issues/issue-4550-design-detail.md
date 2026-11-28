# #4550 の詳細設計: 開発計画の形・描画と、スプリントの作業を順に流す耐久ワークフロー

[設計書](./issue-4550-design.md) の「構成要素」を、ファイルと関数の粒度へ下ろす。その解き方を選んだ理由は設計書の決定にあるので、ここには「どこに何を作るか」と、その置き方にした理由だけを書く。作る順は [実装計画](./issue-4550-plan.md) にある。パスは `plugins/ndf/` からの相対で書く。

「親」「子」「作業」「収束」の意味と、不変条件の番号（I1〜I12）の中身は、設計書の「ドメインモデル」と「処理の流れ」が持つ。この文書の断りの無い文は、この設計で作る・変える振る舞いを述べる。「今」「これまで」と書いた所は、変える前の振る舞いである。

| 語 | 意味 |
| --- | --- |
| 作業の区間 | 親の工程のうち、作業に分けて耐久ワークフローに流させる、連続した工程（設計書の「作業の工程の区間」） |
| 単位 | レビューの単位。個別にレビューしてスプリントブランチへマージする変更のまとまり |
| レーン・行 | 並列開発計画で同時に進める 1 本の開発の流れがレーン。行は、レーンが順に起動するスプリントか開発ループ。「レーンの行のスプリント」は行が起動したスプリントで、どの行にも当たらないスプリントを「レーンの外のスプリント」と呼ぶ。スプリントのステートマシンの工程を 1 本ずつ並べた「工程の行」とは別である |
| 取り込み待ち | 依存先がマージ済みと記録されたのに、そのマージコミットが、起点を取り込んだ後のスプリントブランチにまだ無い状態 |
| `gathered` | 後の工程「コードレビュー」が差分を調べ始めるコミット |
| 提示 | 承認資料を 1 回書いて人に承認を求めること。書くたびに識別子 `presentation` を発行する |
| 静かな周 | 耐久ワークフローの読み直しのうち、次の 3 つがそろう周。合図が届かず間隔が過ぎて始まった。親と子の事象の番号が前の周と同じ（子の事象 `base_waiting` は数えない）。`decide` の返りが `Wait` と確かめ直し（`CheckBase`・`HoldImplementation`）だけである |
| モードの境の工程 | 課題が 2 件以上のスプリントで、計画が無ければ `next` がその手前で止まる工程。モードごとに違う（設計書の「計画が要るとき」の表） |
| 送信の包み | push・PR の作成・マージの要求・承認の証跡の投稿（`ndf ci answer` が PR に書く承認・却下の記録）を、中止との排他（`works.sending`）の中で打つ処理。作業の子のプランを組むときだけ、テンプレートのステップをコマンド `ndf progress send` で包む |

## 地図

```text
plugins/ndf/
├── contracts/workflow/
│   ├── sprint-plan.schema.json *
│   ├── parallel-plan.schema.json
│   ├── progress.json / progress.schema.json / ndf.schema.json / context.schema.json
│   └── stages/*.json                      # work_kind と、出力の追加
├── contracts/limits/
│   ├── sprint-run.works.json *            # 同時実行数の既定・起動の失敗と取り込み待ちと落ち続けの上限
│   └── sprint-run.poll.json *             # 読み直しの間隔
├── contracts/templates/parts/steps.json   # 外部へ書く部品に操作の種類の欄 send（設計の結果の一覧に無い）
└── src/ndf/progress/
    ├── plan_doc.py *                      # 2 つの計画の検査と描画（純粋）
    ├── works/*
    │   ├── __init__.py *                  # スプリント実行計画と子の事象の読み書き・排他・合図
    │   ├── decide.py *                    # 次の手の判定（純粋）
    │   ├── run.py *                       # 耐久ワークフロー
    │   └── cli.py *                       # plan set/show/render・works・send
    ├── run.py / command.py / stages.py / definition.py / records.py
    ├── units_gather.py *                  # 実装の集約（設計の結果の一覧に無い）
    ├── units_invoke.py / units_guard.py / units_sync.py / units_cli.py / design_record.py / plan_runs.py
    ├── gate/answering.py / gate/asking.py / gate/entry.py
    ├── lane/__init__.py / fold.py / types.py / rules.py / liveness.py
    └── plan/__init__.py / cli.py
```

依存は 1 方向で、`cli → run（耐久ワークフロー）→ __init__（DB の読み書き）→ decide と plan_doc（純粋）→ model・stages` と下る。`works/` は `progress/run.py` の内部の関数を呼ぶ。`progress/run.py` は `works` を import せず、耐久ワークフローの起動と区間の待ちは `Env` の欄で受ける。今の `lane_env` と同じ形にして、import の輪を作らないためである。型の関係は設計書の「ドメインモデル」の集約の表を指す。

配置を決めた理由は次の 3 つで、いずれも今の検査の規則である。

- コードのファイルは 1,000 行まで（`rules.json` の `structure.max_lines`）。`progress/command.py` は main で 1,000 行、#3702 のブランチで `progress/run.py` が 996 行、`units_invoke.py` が 989 行ある。新しい処理は新しいモジュールに置き、既存の 3 ファイルは先に分ける（実装計画のプレリファクタリング）
- 層は `contracts → adapters → core → progress → domains` で、下の層は上の層を読めない。`core` のプランの実行（`core/plan/`）は進行の DB を読めないので、中止と送信の照合は `progress` のコマンドで外部のコマンドを包む
- DBOS を import できるのは `ndf.core.durable` だけである。`works/run.py` は `durable.workflow`・`durable.step`・`durable.run_lock` を使う

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `contracts/workflow/sprint-plan.schema.json` | 新設 | スプリント実行計画の JSON の形 | — | — | — |
| `contracts/workflow/parallel-plan.schema.json` | 変更 | `version` 2 の形（理由と依存） | — | — | — |
| `src/ndf/progress/plan_doc.py` | 新設 | 計画の検査と Markdown の描画 | `contracts`・`graphlib`・`tabulate` | `PlanContext`・`RenderDoc` | `sprint_doc_errors`・`sprint_context_errors`・`lanes_doc_errors`・`of_sprint`・`of_lanes`・`render` |
| `src/ndf/progress/plan/__init__.py` | 変更 | `version` 2 の読み込み、理由の保存、`show` の文書 | `plan_doc`・`lane` | — | `read_doc`・`plan_payload`・`lane_payload`・`change_lane`・`move_row`（変更）、`plan_document`（新設） |
| `src/ndf/progress/plan/cli.py` | 変更 | `lanes show`・`render`・`row reason`、`set --after` の形 | `plan`・`plan_doc` | — | `_cmd_show`・`_cmd_render`・`_row_reason`・`_pairs`（新設）、`_cmd_create`・`_cmd_set`・`parser`（変更） |
| `src/ndf/progress/lane/__init__.py`・`fold.py`・`types.py`・`rules.py` | 変更 | 行の順の理由の保存と畳み込み、依存の理由 | `model` | `LaneSpec`・`LaneRow` | `reason_row`（新設）、`add_row`・`move_row`・`carry_issues`・`fold_lane`・`_spec`（変更） |
| `src/ndf/progress/lane/liveness.py` | 変更 | 説明の文だけを直し、判定のコードは変えない。これまでの `sprint_wait` は `wait --timeout 0` の `gate` を正常な待ちと読む。この設計では、子の承認待ちがあれば親の `wait --timeout 0` が `gate` を返すようにする（`wait_works`） | — | — | — |
| `src/ndf/progress/works/__init__.py` | 新設 | 計画と作業の事象の読み書き、子の作成、承認の収集、排他と合図 | `store`・`command`・`plan_doc`・`definition` | `WorkRecord` | 「関数の仕様」の表 |
| `src/ndf/progress/works/decide.py` | 新設 | 次の手を決める | `plan_doc` | `Snapshot`・`Work`・`Act` | `decide`・`effective_limit`・`dependency`・`changed_upstreams`・`next_interval` |
| `src/ndf/progress/works/run.py` | 新設 | 読み直し・子の作成と起動・知らせを耐久ステップで打つ | `works`・`decide`・`ndf.core.durable`・`ndf.slot_pool` | `Spec` | `works_workflow`・`ensure`・`detach`・`advance`・`wait_works` |
| `src/ndf/progress/works/cli.py` | 新設 | `plan set/show/render`・`works`・`send`・`present` のサブコマンド | `works`・`plan_doc` | — | `add_parsers`・`handle` |
| `src/ndf/progress/run.py` | 変更 | 計画の要否、作業の区間の委譲、子を流す内部の関数 | `model`・`stages`・`invoke` | `Env`・`Action` | `decide`・`advance`・`work`・`wait`・`_launched`・`hand`・`answer_draft`・`_run_step`（変更）、`drive_child`・`present_waiting`・`gate_question_id`・`_accepts_launch`（新設） |
| `src/ndf/progress/command.py` | 変更 | `new` の `sprint_plan_rule`、`show` の作業、`cancel` の受け付け | `works` を `Env` 経由で呼ぶ | — | `_prepare_new`・`_cmd_show`・`_cmd_cancel`・`_cmd_finish`（変更） |
| `src/ndf/progress/stages.py`・`definition.py` | 変更 | 工程の「作業の種類」 | — | `StageDef` | `_stage_def`（変更）、`work_kinds`（新設） |
| `src/ndf/progress/records.py` | 変更 | 子は進捗記録を書かない。計画のコメントの同期 | `adapters.github` | `View` | `_targets`（変更）、`publish_plan`・`last_merged_pr`（新設） |
| `src/ndf/progress/units_invoke.py` | 変更 | 要否の判定の差し込み、取得済みの SHA、子の出力、親の集約 | `units_flow`・`command` | `Lineup` | `prepare`・`run_stage`・`_start_unit`・`sprint_pr`（変更）、`open_sprint_pr`（新設） |
| `src/ndf/progress/units_gather.py` | 新設（一覧に無い） | 実装の集約と `gathered` の決定 | `units_invoke`・`command` | `Landed`・`Gathered` | `aggregate`・`gathered_floor` |
| `src/ndf/progress/units_prepare.py`・`diffs.py`・`run_step.py` | 新設（一覧に無い。プレリファクタリング） | `units_invoke.py`・`command.py`・`run.py` から移す関数の保存先。以下の `prepare`・`_push_sprint` は分割の後は `units_prepare.py` にある | 移し元と同じ | 移し元と同じ | 移動だけ |
| `src/ndf/progress/plan_runs.py` | 変更（一覧に無い） | 単位の流しへ渡す追加の値 | — | `SprintPlan` | 欄の追加だけ |
| `src/ndf/progress/units_guard.py` | 変更 | 親子の起動の記録と照合 | `store`・`design_record` | `Launch` | `record_launch`・`guard`（変更）、`_guard_by_parent`（新設） |
| `src/ndf/progress/units_cli.py` | 変更（一覧に無い） | 子に打てば断る。計画のある親は耐久ワークフローを起動 | `works` | — | `run_implement`・`check_plan`（変更） |
| `src/ndf/progress/units_sync.py` | 変更 | 文脈の `sprint_worktree`・`sprint_branch` を使う。文書のファイル名の規則を、置き場の表から組む 1 つの関数にする | — | — | `_import_documents`（変更）、`document_pattern`（新設） |
| `src/ndf/progress/design_record.py` | 変更 | 設計の子の承認の記録の取り込み先、記録の課題の全体との照合、取り消された承認の除外 | `units_files` | — | `reapproval_target`・`standing_answer`（新設）、`approved_of`・`approval_seq_of`（変更）、`mismatches`（呼び方の変更） |
| `src/ndf/progress/store.py` | 変更（一覧に無い） | 複数のステートマシンの事象をまとめて読む。親と子への追記を直列にする | `model` | — | `read_events_many`・`lock_sprint`・`live_machines`（新設）、`append_events`（変更） |
| `src/ndf/adapters/github.py` | 変更（一覧に無い） | コメント 1 件の照会 | — | `Authored` | `comment`（新設） |
| `src/ndf/ci_cli.py` | 変更（一覧に無い） | マージの結果に、使った方式を載せる | `adapters.github` | — | `ci merge` の結果の組み立て（`metrics.method`） |
| `src/ndf/core/route` の描画 | 変更（一覧に無い） | 実行用の描画で、渡された前置きのコマンドを、操作の種類の欄 `send` を持つステップに付ける | — | — | 描画の関数（引数を足す） |
| `src/ndf/core/plan/cli.py` | 変更 | `units check` が `design_units.branch` に取り込み先を出す | — | — | `units check` の処理（変更） |
| `src/ndf/progress/gate/answering.py` | 変更 | `--drop` の親への反映、子から親を 2 回辿る | `lane`・`works` | — | `_dropped`・`_carry`・`_take_back`（変更）、`_parent_drops`（新設） |
| `src/ndf/progress/gate/asking.py` | 変更 | 子の承認ゲートの質問の識別子とレーンの経路 | `lane` | `Question` | `release_request_of`・`question`（変更。id は `run.gate_question_id`）、`design_question`（新設） |
| `src/ndf/progress/gate/entry.py` | 変更（一覧に無い） | `ndf progress` のエントリポイントで `Env` に耐久ワークフローをつなぐ | `works` | — | `_progress`・`progress_main`・`present`（変更。作業の子の提示の失敗を `work_present_failed` に記録する） |
| `src/ndf/domains/hooks/guards/full_test.py`・`stop_wait.py`・`domains/worktree/mainlock.py` | 変更 | 説明と案内の文の呼び名「並列の計画」を「並列開発計画」へ直すだけで、動きは変えない | — | — | — |

「一覧に無い」を付けたファイルは、設計書の「設計の結果」の触るファイルに無い。コードを読んで要ると分かったもので、一覧は直していない（末尾の「設計書との食い違い」）。

## 前提にしたコード

実装は [#4050](https://github.com/devbasex/ai-plugins/issues/4050) と [#3702](https://github.com/devbasex/ai-plugins/issues/3702) の後に重ねる（決定 10）。この設計が前提にする、2 つの変更の振る舞いは次のとおりである。

| 変更 | 提供する振る舞い |
| --- | --- |
| #4050 | スプリントの工程を 7 つのフェーズに分ける。並列開発計画のレーンのスプリントは、フェーズに入る手前でほかのレーンとの重なりを確かめ、重なれば待つ。実装のフェーズでは、レーンの `after` と `touches` を確かめてから実装の開始を記録する |
| #3702 | レビューの単位を機械が読むファイルにして並列に流す。分け方の承認を記録し、単位の起動の前に照合する。承認した文書をスプリントブランチへ取り込む |

2026-11-28 の時点では、どちらの実装も main に無い。そこで、次を読んで関数の名前と保存先を決めた。

| 読んだもの | コミット | 使った範囲 |
| --- | --- | --- |
| `origin/main` | `cf4e3ee1d` | 計画とレーン（`progress/plan/`・`progress/lane/`）、工程を流す仕組み、検査の規則（`src/ndf/checks/rules.json`） |
| `origin/sprint/3702-plan-in-design-pr`（#3702 の実装。未マージ） | `d874972fe` | 単位の流し・起動の確かめ・承認の記録・文書の取り込み。以下「#3702 のブランチ」と書く |
| `issues/issue-4050-design-detail.md`（#4050 の設計。実装は無い） | main | `rules.implementation_wait`・`lane.begin_implementation`・`lane.hold_phases` の約束 |

どちらかの実装が違う形で main に入ったら、実装計画の最初に、この表の範囲を読み直して関数の仕様を直す。

## スプリント実行計画の形と検査

満たす決定: 決定 2・3・7・8・11、受け入れ条件 2・3・6、不変条件 I1〜I4・I9〜I12

スキーマは形（欄の有無と型、`version` 1、理由と名前の `minLength` と `pattern`）だけを持ち、意味の検査は関数が持つ。理由の欄は「空白だけ」を断るので、`pattern` を `\S` にする。検査を 2 つに分けるのは、`render` がスプリントを知らずに打てる必要があるためである（設計書の「入出力のコントラクト」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `sprint_doc_errors` | `progress/plan_doc.py` | 新設 | `(doc: Any) -> list[str]` | 文書だけで確かめられる誤り（形・I1・I2・I10）を返す |
| `sprint_context_errors` | 同 | 新設 | `(doc: Mapping, ctx: PlanContext) -> list[str]` | スプリントとモードが要る誤り（I3・I4・I9・I11・I12）を返す |

- `sprint_context_errors`
  - 事前条件: `sprint_doc_errors(doc)` が空
  - 事後条件: 誤りは 1 件ずつ、不変条件の番号と作業の名前を含む

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `PlanContext` | 型（`issues`・`writable_kinds`・`finished_kinds`・`excluded_ok`・`approval_required`・`approved_issues`・`previous`・`started`・`cancelled`・`mode`） | `plan_doc.py` | — |
| `ALLOWED_WAITS` | 定数 `{("design","design"): {"converged"}, ("impl","design"): {"merged"}, ("impl","impl"): {"merged"}}` | `plan_doc.py` | I10 の SSOT はここだけ |

`PlanContext` の `finished_kinds` には、その種類の有効な工程を親がすべて自分で流して終えた種類だけを入れる。未了の工程が 1 つでも残る種類は入れない。たとえば `documentation` の親が工程「計画」を終えていても、工程「実装」が残るので `impl` は入れない。終了の事象に `by_works` がある工程の行は、親が終えた工程と数えない。

スプリント実行計画のスキーマの作業の名前は、`/` を含まない `pattern` にする。

`PlanContext` は呼び出し元が組む。DB と git を読むのは呼び出し元で、検査は値だけを受ける。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `sprint_doc_errors` | 形が違う | JSON の欄の欠けや型違い | `contracts.schema_errors` | 呼び出し元へ返す（形の誤りがあれば意味の検査はしない） | 誤りの一覧。コマンドは `refused` で終了コード 1 | 書かないので打ち直せる |
| `sprint_doc_errors` | 無い依存先や輪（I1） | 計画の書き間違い | 先に、依存先の名前がすべて作業の名前の集合にあることを確かめる。その後で輪を `graphlib.TopologicalSorter` で調べる。`TopologicalSorter` は無い名前を新しいノードとして受け付けるので、これだけでは無い依存先を断れない | 呼び出し元へ返す。`plan set` もファイルだけの `plan render` もこの関数を通るので、どちらも断る | 同上 | 書かず、描かない。`plan set` で断れば前の計画のまま進む |
| `sprint_context_errors` | スプリントやモードに合わない（I3・I4・I9・I11・I12） | 計画の書き間違い・始めた作業の変更 | `sprint_context_errors`（`plan set` だけが呼ぶ） | 呼び出し元へ返す | 同上 | 前の計画のまま進む |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `sprint_doc_errors`・`sprint_context_errors` | `lane/rules.py` の `plan_errors`、`contracts.schema_errors` | `grep -n "def plan_errors" -A5` | 形は `schema_errors` を使う。`plan_errors` はレーンの行を前提にするので使えない。輪の検査は同じ `graphlib` を使う。無い依存先は `graphlib` が見つけないので、名前の集合で先に確かめる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `sprint_doc_errors` | 設計書の例の JSON が通る | `rules` が空・`after` が空 | 空白だけの理由、重なる名前、無い依存先、輪、`impl` の `converged`。無い依存先は `plan set` とファイルの `plan render` の両方で断る |
| `sprint_context_errors` | `excluded` で埋めた計画が通る | 中止した作業の課題を新しい作業に入れる。モードが `operation` の場合に、中止した実装の作業の代わりを足すと通る | モードが `operation` で、中止していない実装の作業が 2 つ、網羅の欠け、始めた作業の依存の変更、承認の要るモードで設計の無い実装 |

## 並列開発計画の形

満たす決定: 決定 2・9、受け入れ条件 3・8、不変条件 I7・I8

`parallel-plan.schema.json` を `version` 2 にし、`goal`・`reason`、レーンの `reason`、依存 `{on, reason}`、2 番目以降の行の `reason` を足す。保存する事象は欄を足すだけで、`after` の形（文字列の並び）は変えず、理由を `after_reasons`（`{先: 理由}`）に分ける。古い事象をそのまま畳み込めるようにするためである（決定 9）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `lane_payload` | `plan/__init__.py` | 変更 | `(decl, machine_id) -> dict` | 依存を `after` と `after_reasons` に分けて返す |
| `plan_payload` | 同 | 変更 | `(doc) -> dict` | `goal`・`reason` を足す |
| `lanes_doc_errors` | `progress/plan_doc.py` | 新設 | `(doc: Any) -> list[str]` | 新しく登録する文書の形と I8 の誤りを、直す欄の並びで返す |
| `read_doc` | `plan/__init__.py` | 変更 | `(path, schema, label) -> dict` | `version` 1 を直す欄を示して断る |
| `reason_row` | `lane/__init__.py` | 新設 | `(conn, plan_id, lane, key, reason: str, actor: str) -> None` | 未着手の行の順の理由と直前の行のキーを書く（事象 `row_reasoned`） |
| `add_row`・`move_row`・`carry_issues` | `lane/__init__.py` | 変更 | 変えない（`RowChange.reason` を使う） | 順序が決まった（足した・移した）行の `plan_reason` と `plan_reason_after` を事象に足す |
| `fold_lane`・`_spec`・`_changed_spec` | `lane/fold.py` | 変更 | 変えない | `plan_reason`・`plan_reason_after`・`after_reasons` を畳み込む |
| `change_lane` | `plan/__init__.py` | 変更 | `(conn, pid, name, changes, reason, request=None) -> None` | `changes` の `after` を `after_reasons` と組で書き、理由の空を断る |
| `move_row` | `plan/__init__.py` | 変更 | 変えない | 移した先の行へ元の `plan_reason` をコピーせず、`--reason` を `plan_reason` にする |

- `reason_row`
  - 事前条件: 理由が空白だけでない
  - 事後条件: 理由だけを書き、行の位置と状態は変えない。そのため、行を移すときの位置の制約 2 つは確かめない（[#3092 の設計書](./issue-3092-design.md) の不変条件）。実行中か完了の行の位置を書き換えない制約（I12a）と、別のレーンの `after` が指す行を後ろへ回さない制約（I18）である
  - 副作用: レーンのステートマシンへの事象の追記
- `lanes_doc_errors`
  - 事後条件: I8 は新しい入力にだけ当てる。保存済みの計画の再開と描画には当てない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_doc` | `version` 1・理由の欠け | 旧い形のファイル | `lanes_doc_errors` | 止める | 直す欄の一覧。`PlanInputError`・終了コード 1 | 何も書かない。直して打ち直す |
| `reason_row` | 行が未着手でない・理由が空 | 操作の誤り | 計画の排他の中 | 呼び出し元へ返す | `Refused`・終了コード 1 | 何も書かない |

これまでの `ndf lanes start` はファイルだけを受け、`read_doc` で形を検査した後に、同じ名前の保存済みの計画があれば再開していた。この設計では、保存済みの計画を再開する動きは残し、入力を次の順で解くように `_cmd_create` を変える（設計書の表）。`start` には、ファイルを開かずに保存済みの計画を再開する `--resume <計画名>` を足し、`stop` が返す再開のコマンドはこの形にする。次の順は `--resume` の無い場合である。

1. 引数が既存のファイルなら `name` だけを読む。ファイルが無ければ、引数を計画の名前とする
2. その名前の計画が保存済みなら、形を検査せずに再開する
3. 保存済みでなく、引数がファイルなら、`read_doc` で `version` 2 の形を検査して作る

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `lanes_doc_errors`・`reason_row` | `read_doc`・`checked_write` | `lane/__init__.py` の `checked_write` を読んだ | `reason_row` は `checked_write` で書く（レーンを書く唯一の関数のため） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_doc`・`lanes_doc_errors` | `version` 2 が通る | レーン 1 本・行 1 つで行の理由なし | `version` 1、2 番目の行の理由なし、依存の理由なし |
| `reason_row` | 後ろに中止した行がある行を直せる | 先頭になった行 | 実行中の行、空白の理由 |
| `fold_lane` | 理由の無い古い事象がそのまま畳める | 行の移動後に直前の行が変わる | — |

## 計画の描画

満たす決定: 決定 4、受け入れ条件 2・3・10

2 つの計画を同じ構成の値 `RenderDoc` にしてから、1 つの関数で描く（決定 4）。`plan_doc.py` に検査と同じモジュールで置くのは、欄を足すときに検査と描画を 1 か所で直せるようにするためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `of_sprint` | `progress/plan_doc.py` | 新設 | `(doc: Mapping, states: Mapping[str, str], changes: Sequence[Change]) -> RenderDoc` | スプリント実行計画と作業の状態を描画の値にする |
| `of_lanes` | 同 | 新設 | `(view: PlanView, rows: Lanes, changes: Sequence[Change]) -> RenderDoc` | 並列開発計画の状態を描画の値にする。理由の無い欄は「記録なし」、直前の行が `plan_reason_after` と違う未着手の行は「順の理由の指定し直しが要る」と元の理由 |
| `render` | 同 | 新設 | `(doc: RenderDoc) -> str` | 見出し 5 つ（題・分け方・順・決まり・変更の記録）の Markdown を返す |
| `plan_document` | `plan/__init__.py` | 新設 | `(view: PlanView, rows: Lanes) -> dict` | `init` が受ける `version` 2 の文書にする（完了・中止の行は出さず、行を指す `after` を出力順のキーに書き換える。行の理由は、出力で直前になる行が `plan_reason_after` と同じときだけ出す） |

- `render`
  - 事後条件: 同じ `RenderDoc` からは同じ文字列。時刻は事象の時刻だけで、生成の時刻を持たない。表のセルの `|` は `\|`、改行は空白にする

入力のファイルから描くときは、状態の列を「未着手」にし、「変更の記録」の見出しを出さない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `render`（コマンド `render`） | 形の合わないファイル | 書き間違い | `sprint_doc_errors`・`lanes_doc_errors` | 止める（描かない） | 誤りの一覧と終了コード 1 | 副作用なし |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `of_sprint`・`of_lanes`・`render`・`plan_document` | `tabulate`（`plugins/ndf/pyproject.toml` で 0.10.0 に固定）、`records.issue_section` | `grep -n tabulate pyproject.toml`、`records.py` を読んだ | 表は `tabulate` の `tablefmt="github"` を使う。`records` の描き方は工程表の 1 種類だけなので使わない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `render` | 2 つの計画で見出しの並びと表の列が同じ | セルに `|` と改行 | — |
| `plan_document` | 出力を新しい計画として登録できる | 全行が完了したレーン。理由の前提の行が完了して除かれ、別の行が直前になると理由を出さない | — |

## 計画を操作するコマンド

満たす決定: 決定 2・3・8、受け入れ条件 2・6

今の `ndf progress` の解析器（`command.parser`）は足せるサブコマンドの関数を受ける形で、#3702 の `units` も `gate/entry.py` の `progress_main` で分けている。`plan`・`works`・`send` も同じ形で `works/cli.py` に置き、`command.py`（1,000 行）を伸ばさない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `add_parsers` | `progress/works/cli.py` | 新設 | `(sub) -> None` | `plan set|show|render`・`works`・`send` を足す |
| `handle` | 同 | 新設 | `(a: argparse.Namespace, cwd: Path) -> dict` | サブコマンドごとの処理を呼ぶ |
| `set_plan` | `progress/works/__init__.py` | 新設 | `(st, machine_id: str, doc: Mapping, base: int, reason: str) -> int` | 版を照合し、検査して `plan_set` を 1 件書く |
| `current_plan` | 同 | 新設 | `(events: Sequence[Event]) -> Optional[tuple[int, dict]]` | 最後の `plan_set` の番号と文書を返す |
| `_cmd_show`・`_cmd_render`・`_row_reason` | `plan/cli.py` | 新設 | `(a, conn, repo) -> dict` | `lanes show`・`render`・`row reason` |
| `_pairs` | `plan/cli.py` | 新設 | `(values: list[list[str]]) -> list[dict]` | `--after <先> <理由>` の組を依存の並びにする |
| `_cmd_set`・`parser` | `plan/cli.py` | 変更 | 変えない | `--after` を `action="append", nargs="*"` にし、値の無い 1 回は依存を全部外す。`--after` が無ければ依存を変えない |

- `set_plan`
  - 事後条件: 版の照合（`base` が最後の `plan_set` の番号と同じ。計画が無ければ 0）・`works_closed` が無いことの確かめ・検査・書き込み・I3 の `work_started` の確かめを 1 つのトランザクションで行う。`sprint_plan_rule` の無いスプリントと、終わったスプリントは断る
  - 副作用: DB の追記。書いた後に合図のファイルを更新し、区間の途中なら `ensure` を呼ぶ

`ndf progress plan set` が `PlanContext` を組むときは、次の値を使う。

| 値 | 取得元 |
| --- | --- |
| モードと工程の有効・無効 | `run_view.View.snap` |
| 課題 | `View.context()["issues"]` |
| 承認の要否 | `design_record.required` |
| 承認の記録の課題 | 下の「分け方の承認の照合」と同じ読み |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `set_plan` | 版が古い | 別の `set` が先に通った | トランザクションの中 | 呼び出し元へ返す | `refused` と今の版・終了コード 1 | 何も書かない。`show` で読み直して打ち直す |
| `set_plan` | 区間を閉じた後 | 全作業の完了と並行した追加 | トランザクションの中 | 呼び出し元へ返す | `refused` と、次のスプリントで扱うという理由・終了コード 1 | 何も書かない |
| `set_plan` | 検査に当たる | 書き間違い・始めた作業の変更 | トランザクションの中 | 呼び出し元へ返す | `refused` と理由の一覧・終了コード 1 | 何も書かない |
| `set_plan` | 番号のぶつかり | 耐久ワークフローが同時に書いた | `store.Conflict` | 再試行（`command.retrying_transaction`） | — | 検査もやり直す |
| `handle` | ファイルが読めない | パスの誤り | `command.read_json` | 止める | `ContractError`・終了コード 1 | 打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `add_parsers`・`handle` | `units_cli.add_parsers`・`handle_units` | #3702 のブランチの `units_cli.py` を読んだ | 同じ形を使う |
| `set_plan`・`current_plan` | `command.retrying_transaction`・`read_current` | `command.py` を読んだ | 使う |
| `_cmd_show`・`_cmd_render`・`_row_reason`・`_pairs` | `plan/cli.py` の `_ROW_BY_PLAN` の表 | `plan/cli.py` を読んだ | `row reason` は表へ 1 行足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `set_plan` | `show` の計画と版をそのまま `set` できる | 上限だけを下げる変更 | 古い版からの置き換え、区間を閉じた後の `set`、始めた作業の削除、旧いスプリント |
| `_pairs` | 組を 2 つ並べる | 値の無い `--after` | 理由の無い奇数個 |

## 次の作業を決める関数

満たす決定: 決定 5・6・7、受け入れ条件 4・5・7、不変条件 I5・I6

判定は値だけを受けて手の並びを返す。今の並列開発計画の `plan/run_decide.py` と同じ形で、順と並行の規則をテストで 1 件ずつ確かめるためである。設計書の一覧のとおり `works/decide.py` に置くが、この名前は純粋さの検査（`decide_suffix = "_decide"`）に当たらない（末尾の「設計書との食い違い」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `decide` | `works/decide.py` | 新設 | `(snap: Snapshot) -> list[Act]` | この周に打つ手を順に返す |
| `effective_limit` | 同 | 新設 | `(requested: int, holding: int) -> int` | 有効な上限（要求した上限とスロットを持つ数の大きい方） |
| `dependency` | 同 | 新設 | `(work: Work, snap: Snapshot) -> Literal["met", "waiting", "blocked"]` | 依存の状態。中止した先と、課題がすべて外れた先は `blocked` |
| `changed_upstreams` | 同 | 新設 | `(work: Work, snap: Snapshot) -> list[Upstream]` | 基準の head と収束後の head が違う先 |
| `next_interval` | 同 | 新設 | `(previous: float, quiet: bool, first: float, longest: float) -> float` | 静かな周なら 2 倍（上限まで）、違えば最初の値 |

### 処理の手順

`decide` は次の順で手を返す。上の行ほど先に打つ。

| 順 | 条件 | 返す手 |
| --- | --- | --- |
| 1 | `cancel_requested` がある | `AbortChildren`（開始も再開もしない） |
| 2 | `works_closed` があり、`works_handed` が無い | `HandOver`（親の `next` を打ってから `works_handed` を書く。この手のほかは返さない） |
| 2a | 収束の取り消しが要る後続がある | `Rereview(作業, 変わった先)` |
| 3 | 取り込み待ちで、間隔を過ぎた周 | `CheckBase(作業…)`（1 周に 1 手） |
| 4 | 回答・`retry`・取り込み待ちの解消で再開できる作業か、`Rereview` で戻したか `Park` でスロットを放して依存が `met` になった作業（最後の `work_rereview`・`work_parked` の後に `work_resumed` が無いもの）があり、空きがあり、「実装の開始の条件」（表の下）を満たす | `Resume(作業)`（未着手より先） |
| 4a | スロットを持つ作業（表の下）の子がまだ無いか、流せる続き（`run.decide` が開始・再開・回答の読み取り・完了の手を返す）があり、子を流すプロセスも起動マーカーの指すプロセスも生きておらず、依存が `met` で、「実装の開始の条件」を満たす | `Relaunch(作業, 読んだ番号)`（スロットは持ったまま。起点を取り込む前に `claim_relaunch` で照合と予約 `work_relaunched` を 1 トランザクションで書き、成功したときだけ、子が無ければ作り、起点を取り込み、子の文脈を書き直して `drive_child` を打つ） |
| 4b | 順 4a の前半（スロットを持ち、子が無いか流せる続きがあり、どのプロセスも生きていない）を満たし、依存が `met` でないか「実装の開始の条件」を満たさない | `Park(作業)`（書く直前に生死を確かめ直し、`claim_park` で `work_parked` を書いてスロットを放す。子がまだ無くても書く）。この周の空きの計算では、この作業をスロットに数えない。`claim_park` が失敗すれば、同じ周の `claim_start`・`claim_resume` がトランザクションの中で空きを数え直すので、その枠を使う開始と再開は書かれない |
| 4c | 承認を待つ子に、今の待ちの質問の id の `gate_presented` が無く、子を流すプロセスも生きておらず、その質問の提示の打ち直しの予定（表の下の「提示の失敗」）があり、次に試す時刻を過ぎている | `Present(作業, 質問の id)`（`run.present_waiting` を呼ぶ。子は流さない） |
| 5 | 未着手で依存が `met`、空きがあり、「実装の開始の条件」を満たし、課題がすべて外れた作業でない | `Start(作業)`（計画の並びの順） |
| 6 | レーンの行のスプリントで、`row_entered`（`implement`）も `row_held` も無く、依存が `met` の実装のフェーズの作業がある。数えるのは区間の完了に数える作業（表の下）で、まだ始まっていないか、`Park` でスロットを放した作業に限る。そうなった最初の周と、その後は間隔を過ぎた周 | `HoldImplementation`（#4050 の判定を呼ぶ） |
| 7 | 回答の無い現在の提示があり、その提示の承認待ちの知らせ（`work_notice`）がまだ無く、承認の回答が無いまま先へ進められる設計の作業が残っていない | `NotifyGate(作業…)`（まとめて 1 件）。「その提示の知らせ」は、子の ID・質問の id・提示の識別子の組で比べる |
| 8 | 失敗・中止・依存の指定し直し・設計承認ゲートのほかの承認待ち（本番系の操作の承認、プランの中の承認ゲート）・提示の失敗の上限で、知らせていないものがある | `Notify(種類, 作業, 理由)`。承認待ちは、子の ID・質問の id・提示の識別子の組が知らせに無いものを 1 件ずつ書き、子の `gate_presented` の回答のルートを持つ。回答のルートは `gate_presented` からだけ取る。提示の失敗の上限の知らせは回答のルートを持たず、子の ID・質問の id・上限に達した `work_present_failed` の番号の組で区別する（表の下の「提示の失敗」） |
| 9 | 区間の完了に数える作業がすべて完了し、I9（対象の種類ごとに、各課題が中止していない作業に 1 回入るか `excluded` に載る）を満たす | `CloseSection`（`claim_close` で書く。判定の後に親か子の事象が増えていれば閉じずに読み直す）。作業が 0 本でも成り立つ |
| 10 | 流れている子も、取り込み待ちも、提示の打ち直しの予定（表の下の「提示の失敗」）も無い | `Idle(読んだ番号)` |
| 11 | それ以外 | `Wait(秒)`。提示の打ち直しの予定があれば、秒は次に試す時刻までと読み直しの間隔の小さい方 |

- 実装の開始の条件: 実装のフェーズの工程を持たない作業と、レーンの外のスプリントの作業は、常に満たす。レーンの行のスプリントの実装のフェーズの作業は、行が実行中で、`row_entered`（`implement`）があり、確認が残っていない（`LaneRow.implementing` が真で `awaiting_review` が偽）ときだけ満たす。レーンの外のスプリントには `row_entered` が無いので条件にせず、`HoldImplementation` も返さない
- 区間の完了に数える作業: 中止した作業と、課題がすべて外れた未着手の作業を除く、計画の作業。課題がすべて外れた未着手の作業は計画に「未着手」のまま残り、`dependency` はこの作業を待つ後続を `blocked` と読む
- 承認の回答があっても、先の設計がマージされていない後続は `Resume` の対象にしない
- スロットを持つ作業は、最後の予約（`work_started`・`work_resumed`・`work_relaunched`）の後に `work_rereview` も `work_parked` も無く、承認待ち・失敗・取り込み待ち・終了になっていない作業である。スロットを放したことを事象 `work_parked` に残すので、耐久ワークフローを起動し直した後も、放した作業を順 4a で打ち直さず、順 4 で空きを待って再開する
- 打ち直しの条件待ち: スロットを持つ作業が止まり、依存か「実装の開始の条件」が欠けた状態である。子がまだ無い場合（`work_started` の直後に落ちた場合）も含む。この状態の作業は順 4b で `work_parked` を書いてスロットを放す。上限が 1 のスプリントで、子の無い後続が枠を握って依存先の設計を再開できなくなることを防ぐためである
- 順 4a、4b、4c の「流せる続き」「生きているか」「今の待ちの質問の id」は、`read_state` が子の事象と排他・起動マーカーから `Snapshot` に入れる。`decide` はファイルを読まない
- 停止の確かめの順: 子の起動は、起動側が子の排他を持ったまま起動マーカーを書いて排他を放し、起動された `work` が排他を取ってからマーカーを消す。そのため、排他を先に読みマーカーを後に読むと、その間に引き継ぎが進んで、両方とも空に見えることがある。`read_state` と `Park` の直前の確かめは、マーカー（指すプロセスグループの生死を含む）を先に読み、排他を後に調べる。マーカーが消えていれば、`work` が排他を取った後なので、排他は持たれている
- `Present` は子を流さない。`run.present_waiting` は、子を読み直して、観測した質問の id が今も回答の無い待ちのときだけ `present` で提示を保存する。回答が既に載っていれば何も書かず、次の周の順 4 の `Resume` に任せる。`Drive` を呼ぶと、届いた回答を消費して、スロットを取り直す前や先の設計がマージされる前に子が進むためである

#### 予約

開始・再開・打ち直しは、子を流す前に予約を書き、子は副作用を起こす前に予約を照合して使う。予約を書いた後で先の設計が巻き戻ったり、スプリントが中止されたりしても、子が古い前提でステップを実行しないためである。

- 予約は `work_started`（`claim_start`）・`work_resumed`（`claim_resume`）・`work_relaunched`（`claim_relaunch`）の 3 つで、どれも同じ欄を持つ。作業の名前、判定に使った `plan_set` の番号、子の最後の事象の番号（子が無ければ 0）、待った先ごとの前提（下の表）である。3 つとも、依存の照合と同じトランザクションで書く
- 待った先ごとの前提は、依存の種類で記録する値と照合のしかたが違う

  | 依存の種類 | 予約に記録する値 | 予約を使う時点の照合 |
  | --- | --- | --- |
  | `converged`（設計の作業が設計の作業を待つ） | 先の作業の名前、設計 PR の番号、収束した時点の head、その収束を示す先の子の事象の番号 | 先の子に、記録した事象の番号より後に `stages.RESET` も待ちへの戻しも無く、設計 PR の head が記録と同じ |
  | `merged`（実装の作業が設計の作業か実装の作業を待つ） | 先の作業の名前、先の子の完了の事象の番号、`merge_commits`（実装の作業は `units_landed` のマージコミット） | 先の子が今も完了で、完了の事象の番号が記録と同じ。マージは取り消せないので head は比べない。記録したマージコミットがスプリントブランチの祖先かは、起点の取り込み（`merged_into_sprint`）が確かめる |

- 予約を使う時点の照合（`reservation_valid`）は、待つ先の無い作業でも、次の 3 つを必ず確かめる。親に予約より後の `cancel_requested` と `plan_set` が無いこと。予約より後に、この作業の `work_rereview`・`work_parked` が無いこと。レーンの行のスプリントでは行が今も実行中で、実装の作業は「実装の開始の条件」も満たすこと。待つ先があれば、上の表の照合も加える。読むのは親・待つ先の子・レーンの行のステートマシンの事象で、`read_events_many` の 1 回にまとめる
- 予約を使う時点は、子が予約の後に最初のステップに着手する時点である。子の工程を流す `run._run_step` は、作業の子では、実行処理（`env.invoker`）を呼ぶ前に `env.op_start`（`works.op_start`）を呼ぶ。`op_start` は、`lock_sprint` を取ったトランザクションで、`op_started` を書く前に `reservation_valid` を呼び、まだ使っていない予約があればその番号を `op_started` に載せて使ったことにする。偽なら何も書かず、ステップを実行しない
  - 照合を `op_start` に置くのは、子の書き込みの経路を調べた結果である。ステップの結果は、実行処理を呼び終えた後に `Drive.write` → `run._write` → `run.append` で追記される（`run._resume`・`run._run_step`）。結果の追記で照合しても、ステップの実行は止められない
  - 着手の記録 `op_started` は、どのステップの前にも必ず書く（設計書の「中止」）。照合はここの 1 か所だけに置き、`run.append` には置かない。工程の開始の記録（`run._start`）は外部への副作用を持たないので、照合しない
- 先の設計への変更を書く追記も同じ `lock_sprint` を取るので、照合と変更の順は必ず決まる
- 予約が使われた後の先の変更は、今のとおり順 2a の `Rereview` が扱う

#### 提示の失敗

提示の失敗はその子に閉じ、一時的な失敗は耐久ワークフローが自動で打ち直す。利用者に操作を求めるのは、利用者が直す必要のある失敗だけである。1 本の子の承認資料を読めないことで独立した作業まで止めず、GitHub の一時障害のために利用者の操作を求めない（MVV の Value 1）ためである。

- 提示を行う入口は 3 つある。`Present` の `run.present_waiting`、`Start`・`Resume`・`Relaunch` の `drive_child`、子の `work` の側で着いた承認ゲートである。どれも `gate/entry.py` の `present` を通るので、失敗の記録は `present` の中の 1 か所で行う。作業の子で次の表の例外が起きたら、`present` は外へ投げずに親へ `work_present_failed`（子の ID・質問の id・理由・区分・`retry_after`）を書き、失敗の結果を返す。`drive_child` と `present_waiting` は結果を返すだけで、ほかの手と知らせは同じ周で続く

  | 区分 | 例外 | 打ち直し |
  | --- | --- | --- |
  | 一時的 | `GitHubError` のうち `passing` が真のもの（届かない・5xx・上限・429）、承認資料のロックの待ちの上限（`filelock.Timeout`） | 耐久ワークフローが自動で打ち直す。利用者の操作は要らない |
  | 利用者が直す | `GitHubError` のうち `passing` が偽のもの（認証・権限）、`model.Refused`（PR やマージ先の設定が無い）、`OSError`（承認資料の保存先を作れない・書けない） | 上限まで打ち直した後は、利用者が原因を直して `ndf progress present <子の ID>` を打つ |

- 次に試す時刻は、次の 2 つの遅い方である。最後の失敗の時刻に、失敗の回数ごとに `first` を 2 倍にした秒（`longest` まで）を足した時刻。`retry_after` があれば、最後の失敗の時刻にその秒を足した時刻。GitHub の利用制限が解ける前に回数を使い切らないためである（[GitHub のレート制限時の再試行](https://docs.github.com/en/rest/using-the-rest-api/troubleshooting-the-rest-api#rate-limit-errors)）
- 提示の打ち直しの予定がある、とは、その質問の id で数える失敗が `present_attempts` 回未満の子があることである。数える失敗は、最後の `work_present_reset` より後のものである。一時的な失敗は、最後の `works_running` より後のものだけを数える。予定がある間は、ほかに流す作業が無くても順 10 の `Idle` にせず、順 11 の `Wait` で次に試す時刻まで待つ。予定が無くなれば `Idle` で抜ける
- 一時的な失敗が上限に達したら、順 8 で知らせを書き、予定が無ければ抜ける。この知らせは conductor に、`ndf progress wait <親の ID>` を打ち直せば提示を打ち直すと伝える。`wait_works` は、一時的な失敗が上限に達した子があり、最後の失敗から `longest` 秒が過ぎていれば、耐久ワークフローを起動し直す。起動し直すと `works_running` が書かれ、一時的な失敗の回数はそれより後から数え直す。打ち直しの回数は、起動し直し 1 回につき `present_attempts` 回までに収まる
- 利用者が直す失敗が上限に達したら、順 8 で知らせを書く。知らせには回答のルートを載せない。`ndf.listen` の承認ゲートの正規の回答のルートと承認資料は `present` が作るので、提示を保存できていない間は存在しない。子の結果が持つ `ndf progress answer` は質問の id（`--gate-id`）を持たず、作業の子では必ず断られる。載せるのは原因と、復旧の操作 `ndf progress present <子の ID>` である
- 上限の知らせは、子の ID・質問の id・上限に達した `work_present_failed` の番号の組で区別する。復旧の後にもう一度上限に達すると番号が変わるので、前の知らせとは別の知らせになり、今回の理由が届く
- `ndf progress present <子の ID>` は、その子の今の質問の id で、最後に上限に達した `work_present_failed` より後に `work_present_reset` が無いときだけ、`work_present_reset`（子の ID・質問の id・上限に達した失敗の番号）を書いて耐久ワークフローを起こす。既にあれば何も書かずに受け付け済みを返すので、同じ失敗に対して何度打っても数え直しは 1 回である。子には何も書かない
- 提示を保存できた後の知らせは、承認ゲートの種類で分かれる。設計承認ゲートなら、順 7 の条件（回答の無いまま進められる設計の作業が残っていない）がそろった時点で、ほかの子とまとめて知らせる。そのほかの承認ゲートなら、順 8 で 1 件ずつ知らせる

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Snapshot`・`Work`・`Upstream`・`Act` | 型 | `works/decide.py` | — |
| `max_parallel` | 上限の設定 | `contracts/limits/sprint-run.works.json` | 3 |
| `start_attempts`・`base_checks`・`crash_attempts`・`present_attempts` | 上限の設定 | 同 | 3・6・3・3 |
| `first`・`longest`・`stat` | 上限の設定（秒） | `contracts/limits/sprint-run.poll.json` | 60・600・1 |

`start_attempts`・`base_checks`・`crash_attempts`・`present_attempts` の値は設計書に無い。今の並列開発計画の起動の試みの回数と、取り込み待ちを最大 600 秒間隔で 1 時間ほど見る長さに合わせた仮の値で、運用で直す。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `decide`・`effective_limit`・`dependency`・`changed_upstreams`・`next_interval` | `plan/run_decide.py`、`core/loop.py` の `loop.run`、`units_flow.Order` | `plan/run.py` の `lanes_workflow` と `units_flow.py` を読んだ | 回し方は `loop.run` を使う。`Order` は単位の依存だけで、承認と収束を持たないので使わない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `decide` | 依存の無い 2 つを同じ周に始める | 上限 1、上限を下げて超えている状態。上限 1 で子の無い後続の依存が外れると `Park` し、同じ周に依存先の再開を選ぶ | 中止した先、外れた先、取り込み待ち。`work_parked` の後に依存が戻っても、空きが無ければ `Relaunch` も `Resume` も返さない。実装の対象がすべて外れたレーンの行では `HoldImplementation` を返さない。提示の打ち直しの時刻を待つ子だけが残る周は `Idle` でなく、その時刻までの `Wait` を返す |
| `next_interval` | 60→120→…→600 | 600 のまま | 事象が来て 60 へ戻る |

## スプリントの耐久ワークフロー

満たす決定: 決定 5・6・8、受け入れ条件 4〜7

`works/__init__.py` は DB とファイルを読み書きし、`works/run.py` は耐久ステップとして呼ぶだけにする。回復の後に、済んだ処理をもう一度実行しないための分け方で、今の `plan/run.py` と同じである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `read_events_many` | `progress/store.py` | 新設 | `(conn, machine_ids: Collection[str]) -> dict[str, list[Event]]` | 複数のステートマシンの事象を 1 回の問い合わせで読む |
| `read_state` | `works/__init__.py` | 新設 | `(conn, parent_id: str) -> Snapshot` | 親の事象 1 回と、始めた子の事象をまとめた 1 回を読んで `Snapshot` を組む。子ごとに、流せる続きの有無、承認待ちの質問の id と提示の有無を入れる。流すプロセスの生死は、表の下の子だけを `live_machines` でまとめて調べる |
| `live_machines` | `progress/store.py` | 新設 | `(store: Store, machine_ids: Collection[str]) -> set[str]` | 排他（`run_lock`）を持つ作業が動いているステートマシンの ID。排他を取らずに調べる。PostgreSQL は `pg_locks` を 1 回読み、`locktype = 'advisory'`・今のデータベース・`objsubid = 2`・`granted` が真の行だけを、保持中と読む。待っているだけの行（`granted` が偽）は数えない。鍵の照合は 32 ビットのビット列で行う。`pg_locks` の `classid`・`objid` は符号なし 32 ビットの `oid` で、`_pg_key` は SHA-256 の先頭 4 バイトを符号付きで返すので、負の値もある。そこで Python の側で `_pg_key(id) & 0xFFFFFFFF` と `PG_LOCK_SPACE & 0xFFFFFFFF` に直し、`objid::bigint`・`classid::bigint` と比べる（[PostgreSQL のロック一覧](https://www.postgresql.org/docs/current/view-pg-locks.html)・[OID 型](https://www.postgresql.org/docs/current/datatype-oid.html)）。SQLite はステートマシンごとの排他のファイルを `LOCK_NB` で試す（DB は読まない）。ID が空なら何もしない |
| `claim_relaunch` | `works/__init__.py` | 新設 | `(conn, parent_id, work, seen: Mapping[str, int]) -> bool` | `lock_sprint` を取ったトランザクションで次の 4 つを確かめ、すべて満たすときだけ予約 `work_relaunched` を書く（欄は「予約」）。(1) 今もスロットを持つ（最後の予約の後に、この作業の `work_rereview`・`work_parked` が無い）。(2) 親に `seen` より後の `plan_set`・`cancel_requested` が無い。(3) その作業が待つ先の子に `seen` より後の事象が無い（先の設計への変更要求や巻き戻しを拾う）。(4) レーンの行のスプリントでは行が今も実行中で、実装の作業は「実装の開始の条件」も満たす。同じ周に耐久ワークフローがほかの作業について書いた事象では外れない |
| `reservation_valid` | 同 | 新設 | `(conn, parent_id, child_id) -> bool` | 子の最後の予約が、今も前提を満たすか（照合する項目は「予約」）。待つ先の無い作業でも、親の中止・計画の変更・やり直しと解放・レーンの行の状態は必ず確かめる。読むのは `read_events_many` の 1 回。`op_start` だけが呼ぶ |
| `claim_park` | 同 | 新設 | `(conn, parent_id, work, seen: Mapping[str, int]) -> bool` | 今もスロットを持ち、その作業の子に `seen` より後の事象が無いときだけ `work_parked`（作業の名前・欠けた条件）を書く。`perform` は呼ぶ直前に、その子の生死を「停止の確かめの順」（マーカーを先、排他を後）で確かめ直し、生きていれば呼ばない。子の事象の番号だけでは、最初の事象を書く前に起動された子を見分けられないためである |
| `child_name` | 同 | 新設 | `(sprint: str, work: str) -> str` | `<スプリント>/<作業>`。ID は `model.machine_id("sprint", repo, 名前)`。スプリント名も作業の名前も `/` を含まない |
| `claim_start` | 同 | 新設 | `(conn, parent_id, work, plan_seq, upstreams) -> bool` | 最後の `plan_set` が同じで未開始で、空きを同じトランザクションで数え直して残っていて、レーンの行の実装の作業は「実装の開始の条件」を満たすときだけ `work_started` を書く。`upstreams` は待った先ごとの前提（「予約」の表）で、`work_started` にそのまま載せる |
| `claim_close` | 同 | 新設 | `(conn, parent_id, plan_seq, seen: Mapping[str, int]) -> bool` | 親と各子に、`seen`（判定で読んだ最後の事象の番号。ステートマシンの ID ごと）より後の事象が無いときだけ、`works_closed` と区間の工程の行の事象を書く。工程「実装」を除き、実行中の行は `finished`（`by_works`）、区間の完了に数える作業がその工程に無い未着手の行は `skipped`。工程「実装」の行が未着手なら `started` |
| `reopen_stage` | 同 | 新設 | `(conn, parent_id, stage: str) -> None` | `by_works` で終了にした工程の行を `works_reopened` で実行中へ戻す。その工程を持つ作業の `claim_start` と同じトランザクションで呼ぶ |
| `claim_resume` | 同 | 新設 | `(conn, parent_id, work, plan_seq, upstreams) -> bool` | スロットを取り直して `work_resumed` を書く。欄は `work_started` と同じで（「予約」）、待った先ごとの前提は再開の時点の値を `upstreams` で受けて載せる。子の最後の事象の番号は、子がまだ無ければ（`work_started` の直後に落ちて `Park` した作業）0 にする。空きを同じトランザクションで数え直し、無ければ書かない。`work_parked` の後の再開は、その後に `work_resumed` が無いことも確かめる。実装の作業の条件は `claim_start` と同じ。`Resume` は、書けた後に子が無ければ `create_child` で作ってから起点を取り込み、`drive_child` を打つ。子を作るのは、枠を取れた後だけである |
| `child_definition` | 同 | 新設 | `(parent: View, work: Mapping) -> tuple[Snapshot, dict]` | 子の工程の並びと文脈を作る |
| `create_child` | 同 | 新設 | `(conn, parent_id, work, snapshot, context) -> str` | 子が無ければ作る（`store.create_machine` の親に親の ID）。同じ ID があれば、親の ID がこのスプリントのときだけ使い、違えば `Refused` |
| `lock_sprint` | `progress/store.py` | 新設 | `(conn, sprint_id: str) -> None` | PostgreSQL では、スプリントのキーの排他（`pg_advisory_xact_lock(PG_SPRINT_LOCK_SPACE, _pg_key(sprint_id))`）をトランザクションの終わりまで持つ。SQLite では何もしない。空間 `PG_SPRINT_LOCK_SPACE` は `run_lock` の `PG_LOCK_SPACE` と違う定数にする。同じ組を使うと、親を流す処理が専用の接続で `run_lock` を持ったまま、追記の接続から同じ鍵の `pg_advisory_xact_lock` を待ち、自分の排他の解放を待って止まるためである。`live_machines` は `classid` が `PG_LOCK_SPACE` の行だけを読むので、この排他を作業のプロセスとして数えない |
| `parent_of` | 同 | 新設 | `(conn, machine_id) -> Optional[str]` | 作業の子なら親のスプリントの ID |
| `signal` | 同 | 新設 | `(root: Path, parent_id: str) -> None` | 合図のファイルの更新時刻を進める |
| `works_workflow` | `works/run.py` | 新設 | `(spec: dict) -> dict` | `loop.run(decide, perform)` で区間を流す |
| `advance` | 同 | 新設 | `(st, parent_id, cwd, env) -> dict` | `ndf progress works` の本体。待ちの排他と実行の排他を取って流す |
| `ensure` | 同 | 新設 | `(st, parent_id, cwd) -> None` | 起動の表（設計書）に従って切り離して起動するか、合図を更新する。判定と起動は起動の排他の中で行い、起動マーカーを書いてから放す |
| `detach` | 同 | 新設 | `(parent_id, cwd) -> int` | `ndf progress works <ID>` を別のプロセスグループで起動し、pid を返す |
| `wait_works` | 同 | 新設 | `(st, parent_id, after: int, timeout: float, sleep, clock) -> dict` | 番号より後の知らせか区間の終わりで返る。落ちているか、引き継ぎが済んでいなければ起動し直す。一時的な提示の失敗が上限に達した子があり、最後の失敗から `longest` 秒が過ぎていれば、`works_idle` の後でも起動し直す（「提示の失敗」） |

- `read_state`
  - 生死を調べる子は、順 4a・4b・4c の判定に生死が要る子に絞る。スロットを持ち、子が無いか流せる続きがある子と、提示の無い承認待ちの子である。完了・中止した子、`work_parked` や取り込み待ちやスロットを放したやり直し待ちの子、提示済みの承認待ちの子、失敗の子は調べない。起動マーカー（`run._launching`）はファイルなので、同じ子だけを読む
  - 読み直し 1 周の DB の問い合わせは、事象の 2 回に、生死を調べる子があるときだけ `live_machines` の 1 回を足した 2〜3 回である。今の `run.is_live` を子ごとに呼ぶと、PostgreSQL では子ごとに接続を開いて排他を試し、取れれば解放の SQL も送るので、子が W 本なら W〜2W 回の SQL が増える
  - 完了した子も毎周読み、完了か中止かの別、設計 PR の番号と head、`merge_commits`、`units_landed` を子の事象から `Snapshot` に入れる。周をまたいで値を持たない。写しを持つのは、読み取りの時間と費用を測って得があると分かってからにする（MVV の Value 8）
  - `dependency`（`merged` の判定）・`changed_upstreams`（先の head）・`merged_into_sprint`（マージコミット）は、`Snapshot` が持つこの値を読む。親の集約（`aggregate`）は区間の後の親の `next` で打つので、その時に実装の作業の子の `units_landed` を 1 回読む
- `child_definition`
  - 事後条件: 親の保存した定義と有効・無効の結果から、作業の種類の工程を取り、無効な工程と、親が作業に任せる前に自分で終えた工程を除く。終了の事象の `by_works` は、作業の区間の工程を作業の進み具合からまとめて終了にしたときに、耐久ワークフローが付ける印である。親が自分で流して終えた工程ではないので、`by_works` がある工程は除かない。工程「実装」の `gathered` のステップと、その出力のキーも除く。単位の PR がほかの子で開いている間は `ndf progress gathered` が止まり、`gathered` は親が決めるためである
  - 事後条件: 文脈は親の工程の出力と作業の課題。設計の子は `worktree`・`branch` に設計の作業場所とブランチ、`sprint_worktree`・`sprint_branch` に親の値を持つ
- `wait_works`
  - 事後条件: `timeout` が 0 のときは待たず、`--after` を見ずに、次の順で最初に当たったものを返す。(1) 回答の無い承認待ちの知らせがあれば `gate`。(2) `ndf progress works` が動いているか、流れている子（取り込み待ちを含む）があれば `stopped`（`wait_timeout`）。(3) どちらでもなければ、その時点で conductor が次に打つ操作（`ok` か `stopped`）。レーンの生死の判定がこの 3 区分を読む
- `advance`
  - 事前条件: `parent_id` が `sprint_plan_rule` を持つスプリント
- `create_child`・`set_plan`
  - `set_plan` は、作業の名前の ID を持つステートマシンがあり親の ID が違えば、その名前を理由にして断る
- `append_events`（`progress/store.py`）
  - 事後条件: スプリントとその子への追記は、最後の番号を読む前に `lock_sprint`（子なら親の ID、親なら自分の ID）を取る。作業の子の予約の照合（`reservation_valid`）は追記では行わず、ステップの着手の記録（`op_start`）で行う（「次の作業を決める関数」の「予約」）。`claim_close` と `works_idle` の書き込みは、事象を読む前に同じ排他を取るので、判定の後に子だけへ `retry` や巻き戻しが入ることは無い
  - 事後条件: 計画の排他（`lane.lock_plan`）も取るトランザクションは、`lock_sprint` を先に取る
  - 事後条件: 親に `works_closed` があれば、子への `retry`・`finish`・回答を断る
  - 呼び出し元の規則: `ensure`（`env.works`）は、事象を書くトランザクションのコミットの後に呼ぶ。起動されたプロセスは起動の排他を持ったまま `works_running` を追記する（`lock_sprint` が要る）ので、`lock_sprint` を持ったまま起動の排他を待つと互いに待ち合う
- `ensure` と起動されたプロセス
  - `ensure` は起動の排他（親の作業の保存先の `slot_pool.lock`）を空くまで待って取る。待ちの排他が空いていて、起動マーカーの指すプロセスグループが生きていないときだけ `detach` し、マーカーを書いてから放す
  - 起動されたプロセスは、起動の排他の中で待ちの排他を取り、マーカーを残して起動の排他を放す。実行の排他を取った後、起動の排他の中で待ちの排他を放して事象を読み、`works_running` を書いた後か、書かずに終わると決めた後に、自分のマーカーを消す。同時のコマンドが N 件でも起動は 1 回である
  - 副作用: 排他 2 つ、耐久の記録、子の `next`（`run.drive_child`）

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `ndf progress works` の 2 本目 | 同じ区間 | 実行の排他は `durable.run_lock(root, "works-<ID の sha>", wait=True)`。実行の排他を待つのは 1 本だけにする。起動されたプロセスは待ちの排他を `slot_pool.try_lock` で取り、取れなければすぐ終わる。起動そのものは起動の排他と起動マーカーで 1 本にする（`ensure`） | 子の ID が名前から決まるので、打ち直しても子は 1 本 |
| `plan set` と作業の開始 | 計画 | `claim_start` と `set_plan` が同じトランザクションで番号を確かめる | 古い内容では始めない |
| `plan set`・中止・回答の取り消しと、区間の終了（`CloseSection`） | 計画と事象 | `claim_close` は同じトランザクションで、`lock_sprint` を取ってから、親と各子に読んだ番号より後の事象が無いことを確かめる。`set_plan` は同じトランザクションで `works_closed` が無いことを確かめる | 先に事象が書かれれば閉じずに読み直し、先に閉じれば `plan set` を断る |
| 抜ける直前の回答 | 事象 | `lock_sprint` を取ってから親と各子に読んだ番号より後の事象が無いことを確かめ、同じトランザクションで `works_idle` を書く | 書けなければ読み直す |
| 複数の子が同じ作業場所の git を触る | スプリントの作業場所 | スプリントの排他（親の作業の保存先のファイルロック。`slot_pool.lock`） | push はコミットの SHA を送る |
| 区間を閉じた直後の停止 | 親の工程の行 | — | `works_closed` があり `works_handed` が無ければ、起動し直した `advance` が親の `next`（`run.advance`）を打ってから `works_handed` を書く。`next` は作業が動いていれば `wait` を返し、済んだ工程を流し直さない |
| 単位の実装のプラン | 同時実行の本数 | 親の作業の保存先に置く `slot_pool` のスロット。本数は #3702 の `named_cap.read` の値。`units_invoke._start_unit` が返す `call` の中で 1 本予約し、終わるかプロセスが消えたら解放 | 落ちた子の予約はオーナーの消滅で解ける |

読み直しの待ちは耐久ステップ 1 つで、合図のファイルの更新時刻が変わるか間隔が過ぎるまで 1 秒ごとに `stat` する。DB を読まない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `create_child`・子の `next` | 起動の失敗 | git・設定・入力の欠け | `drive_child` の結果と、次の読み直しの順 4a（`Relaunch`） | 再試行（`start_attempts` まで） | 超えたら失敗の知らせ | 子は同じ ID を使う |
| `advance` | 耐久ワークフローが続けて落ちる | 不具合・環境 | `wait_works` の起動し直しの回数 | 止める（`crash_attempts`） | `stopped` と理由とログのパス | 原因を直して `wait` |
| `claim_start` | 計画が変わった | `plan set` と競合 | 同じトランザクション | 何も始めず読み直す | — | — |
| `claim_relaunch` | 照合が外れた | 観測の後の変更要求・中止・レーンの行の終了 | 起点の取り込みの前のトランザクション | 打たずに読み直す | — | 予約は書かない。次の周が順 4a か 4b を選び直す |
| `op_start`（作業の子のステップ） | 予約の前提が外れた | 予約の後に先の設計が変更要求で巻き戻った・中止・レーンの行の終了 | `reservation_valid` | `op_started` を書かず、ステップを実行しない | — | 次の周の順 2a が `Rereview` で戻すか、順 4b が `Park` する |
| `present`（作業の子） | 提示できない | 承認資料・PR・マージ先の設定を読めない、承認資料を書けない、資料のロックを取れない | `present` の中の例外（「提示の失敗」の表） | その子に閉じ、`work_present_failed` を書いて失敗の結果を返す。ほかの手を続ける | 一時的な失敗は自動で打ち直し、上限の後は `wait` の打ち直しで再開する。利用者が直す失敗は上限の後に知らせる（回答のルートは載せず、復旧の操作を載せる） | 利用者が直す失敗は、原因を直して `ndf progress present <子の ID>` |
| `signal` | ファイルを書けない | 保存先の権限 | `OSError` | 既定値で続ける（次の読み直しで反映） | 警告 | — |
| `wait_works` | 待ちの上限 | `--timeout` | `clock` | 呼び出し元へ返す | `stopped`・`wait_timeout` | 同じ `wait` を打ち直す |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `advance` | 打った手（作業の名前・子の ID・理由） | 親の作業の保存先の `works.log` | 課題の本文・計画の理由の全文 |
| `detach` | 子の標準出力と標準エラー | 同じ `works.log` | DB の URL |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read_state`・`child_name`・`claim_start`・`claim_resume`・`create_child`・`parent_of`・`lock_sprint` | `store.create_machine`・`read_machine`・`read_events`、`model.machine_id`、`lane.lock_plan` | `store.py` を読んだ | 使う。子の一覧は `work_started` の子の ID から引く。子の事象は `read_events_many` を足してまとめて読む。今の `read_events` は 1 本ずつで、`read_events_of_kind` は種類を 1 つに絞るので、どちらもまとめ読みに使えない |
| `child_definition` | `command._prepare_new`・`stages.recorded_outputs` | `command.py` を読んだ | 定義の保存の形は `_new_doc` を使う。工程の取り出しは新設 |
| `works_workflow`・`advance`・`ensure`・`detach`・`wait_works`・`signal` | `plan/run.py` の `lanes_workflow`・`advance`・`detach`、`run.launch_worker`、`durable.run_lock` | `plan/run.py`・`core/durable.py` を読んだ | 形を使う。合図は自作（DBOS の `recv` は SQLite で 0.2 秒ごとに表を読む。決定 6） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `claim_start`・`claim_resume` | 1 回だけ書く | 直前に `plan set` | 2 本目の開始、確認の残るレーンの行の実装の作業 |
| `ensure` | 止まっていれば 1 回起動する | 起動されたプロセスが排他を取る前の 2 回目、実行の排他を取ってから `works_running` を書くまでの間の 2 回目 | マーカーのプロセスが死んでいれば起動し直す |
| `create_child`・`lock_sprint` | 同じ親の子は使い直す | — | 別の親の同じ ID、閉じた後の子への `retry` |
| `claim_close` | 閉じて `works_closed` を書く。工程「実装」の行は実行中のまま。実装の作業が 0 本でも実行中になる | 直前に `plan set` があれば閉じない | 判定の後に中止か回答の取り消しがあれば閉じない |
| `advance` | 偽の時計と起動で全作業が終わる | 抜ける直前の回答 | 落ちた後の起動し直し、続けて落ちる |
| `child_definition` | `standard` の実装の子は「実装」だけ | `--disable` した工程。設計の作業 A が工程「設計」を終えた後に足した B も「設計」を持つ | `gathered` のステップが残らない |

## 工程の定義

満たす決定: 決定 5・10、受け入れ条件 4・9

工程の定義の `metadata.ndf` に `work_kind`（`design`・`impl`）を足す。工程の名前でなく属性で持つのは、モードで並びが違い、#3702 が「計画」を設計のフェーズへ移すためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_stage_def` | `progress/definition.py` | 変更 | 変えない | `work_kind` を `StageDef` に読む |
| `work_kinds` | `progress/stages.py` | 新設 | `(snap: Snapshot) -> dict[str, tuple[str, ...]]` | 種類 → 工程の名前の並び |

`StageDef` に `work_kind: Optional[str]` を足す。古いスナップショットには欄が無く、`None` と読む。`work_kind` を持つ工程の定義は次のとおりである。

| `work_kind` | 工程の定義 |
| --- | --- |
| `design` | `document-sources`・`design`・`design-detail`・`document-rebuild`・`document-review`・`plan-design`（#3702 が足す） |
| `impl` | `plan`・`implement` |

出力のキーを次のように足し、`context.schema.json` に型を足す。

| 工程 | 足すキー |
| --- | --- |
| `implement` | `units_landed`（単位ごとの名前・PR の番号・マージコミット・レビューした HEAD・取り込みの方式・レビューしたコミットの並び） |
| `design`・`document-review` | `merge_commits` |
| `plan-to-spec`・`deploy` | `merged_pr` |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_stage_def` | `work_kind` の値が違う | 定義の書き間違い | `ndf.schema.json` の `enum` | 止める | `WorkflowDefError`・終了コード 1 | 定義を直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `work_kinds` | `StageDef.phase` | `stages.py` を読んだ | `phase` は #4050 が 7 つに分け直すので、作業の種類には使わない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `work_kinds` | 5 つのモードで設計書の表と合う | `work_kind` の無い古いスナップショット | 知らない値 |

## 工程を流す仕組み

満たす決定: 決定 5・6、受け入れ条件 4・5・6・7・9、不変条件 I9

これまで親は、すべての工程を 1 本ずつ自分で流していた。この設計では、作業の区間の工程は親が自分で流さず、耐久ワークフローに任せるように変える。子は、今ある `decide` と承認ゲートをそのまま使って流す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `decide` | `progress/run.py` | 変更 | 変えない | `sprint_plan_rule` と計画を持つ親は、次に流す工程が作業の区間（`work_kind` を持つ工程）にあれば、未着手でも実行中でも `Action.WORKS` を返す。モードの境の工程には限らない。`works_closed` の後は返さず、実行中の工程「実装」には集約の手（`Action.AGGREGATE`）を返す |
| `advance` | 同 | 変更 | 変えない | 作業の子は断る。計画が要るのに無ければ停止を返し、作業の区間なら耐久ワークフローに任せる結果を返す |
| `drive_child` | 同 | 新設 | `(st, child_id: str, cwd: Path, env: Env) -> dict` | 耐久ワークフローだけが呼ぶ、子の `next` に当たる内部の関数。`Drive` を打ち、結果が `gate` なら `env.present_child` を呼んでから返す。提示の失敗は `present` が記録して失敗の結果を返すので、`drive_child` は例外を受けず、その結果をそのまま返す。`Drive` が `work` を起動して戻った後に着く承認ゲートは、`work` の側の `present` が保存する |
| `gate_question_id` | 同 | 新設 | `(v: View, m: Move) -> str` | 待っている手 `m` の質問の id。`model.question_id(v.machine_id, v.rev, m.stage.name, m.step.id, m.progress.anchor)` を返す。`gate/asking.py` の `question` もこの関数で id を作るように変え、提示（`present`）・提示の打ち直し（`present_waiting`）・回答の照合（`answer_draft`）が同じ計算を使う |
| `present_waiting` | 同 | 新設 | `(st, child_id: str, question_id: str, env: Env) -> bool` | 耐久ワークフローの `Present` だけが呼ぶ。`Drive` を呼ばずに子を読み直し、`decide` が承認待ちで、`gate_question_id(v, m)` が `question_id` と同じで、回答がまだ無いときだけ `env.present_child` で提示を保存して真を返す。回答済みか待ちが変わっていれば何も書かずに偽を返す。`present` の失敗は呼び出し元へ返す |
| `work` | 同 | 変更 | 変えない | 作業の子は、起動のマーカーが自分のプロセスグループのときだけ受け付けて消す |
| `_accepts_launch` | 同 | 新設 | `(st, machine_id: str) -> bool` | マーカーの `pid` が `os.getpgrp()` と同じか |
| `wait`・`hand`・`report` | 同 | 変更 | `wait(st, machine_id, timeout, sleep, *, clock, after: int = 0)` | 区間の親は `env.works_wait` を呼ぶ。作業の子の `next` は親の `wait` を案内する |
| `_targets` | `progress/records.py` | 変更 | 変えない | 作業の子は課題と PR の進捗記録を書かない |
| `_cmd_cancel` | `progress/command.py` | 変更 | 変えない | 親で子が流れていれば `cancel_requested` を書いて受理を返し、確定は耐久ワークフローに任せる |
| `_cmd_finish` | 同 | 変更 | 変えない | 計画のある親の区間の工程の `finish` を、`works_closed` の前後とも断る |
| `_prepare_new` | 同 | 変更 | 変えない | スプリントの文書に `sprint_plan_rule: 1` を書き、`/` を含むスプリント名を断る |
| `_cmd_show` | 同 | 変更 | 変えない | 作業ごとの状態・待つ理由・子の ID・PR・有効と要求の上限を足す |

`Env` に欄 `works`（`ensure`）・`works_wait`（`wait_works`）・`present_child`（`gate/entry.py` の `present`）・`op_start`（`works.op_start`。作業の子のステップの着手の記録と予約の照合）を足し、`gate/entry.py` の `lane_env` と同じ場所でつなぐ。テストは偽の起動を差し込む。公開の `next` と `drive_child` が同じ `present` を使い、`run.py` は `gate` を import しない。`present` はリリース承認ゲートならレーンのリクエストも出すが、区間の工程の定義にそのステップは無い。

`present` と `_progress`（どちらも `gate/entry.py`）は次のように変える。

- `present` は、作業の子の結果が `gate` なら、承認ゲートのステップ（`ndf.listen`）かプランの中の承認ゲートかによらず、子の事象 `gate_presented`（質問の id・区分・提示の識別子・回答のルート・承認資料の所在）を書いて合図を更新する。質問の id は、`ndf.listen` の判定より前に `question(v, m)` を呼んで得る（中で `run.gate_question_id` を使う）。`run.report` の結果は工程とステップだけを持ち、質問の id を返さないためである。`question` はプランの中の承認ゲートの待ちにも使え、id は待ちに入った事象の番号（`progress.anchor`）を含む。そのため、同じ質問の id と提示の識別子の事象を重ねて書かなくても、次の待ちは書かれる。今はプランの中の承認ゲートで何もせずに返すので、子の場合の記録をその手前に置く
- 作業の子のプランの中の承認ゲートでは、`present` が保存する回答のルート（`ndf progress answer <子の ID> <工程> ...`）に `--gate-id <質問の id>` を足す。`run.answer_draft` は、作業の子では、プランの中の承認ゲートでも `extra` の `gate_id` を必須にし、`gate_question_id(v, m)` で得た今の待ちの質問の id と比べる。`gate/asking.py` は `run` を import しているので、`run.py` から `question` を呼ぶと循環する。そのため `run.py` は `question` を呼ばず、同じ計算の `gate_question_id` を使う。違えば `Refused`（「知らせの質問はもう待っていない」）で断り、何も書かない。比べるのは `answer` が事象を追記するトランザクションの中（`append` に渡す関数の中）なので、通知を見た後に同じ工程で別の質問へ進んでいても、古い通知への承認は新しい質問への承認として記録されない。作業の子でないステートマシンのプランの中の承認ゲートは、今のとおり `gate_id` を求めない
- `_progress` は、最初に `parent_of` で子かを確かめる。子なら `take_reply` と `recheck` を呼ばない。`next` は `run.advance` が何も書かずに断り、`work` は `run.work` の起動マーカーの確かめを通る

レーンの行のスプリントで `Action.WORKS` を返す `next` は、`--launch` のキーで `Env.busy`（#4050 の `mark_active`）を通ってから、親に `works_requested`（キー）を書く。`Env.busy` が偽なら何も書かず、起動もしない。

行の `row_held` の対象に実装のフェーズがあり、実装のフェーズの `row_entered`（`LaneRow.implementing`）がまだ無い場合は、同じ `next` が `works_requested` を書く前に `lane.begin_implementation` を呼ぶ。確認の記録（`--drift-reviewed` の `lane.review_drift`）は、それより前に書く。戻り値ごとの扱いは次のとおりである（設計書の「#4050 の実装の待ち」）。

| `Begin` の戻り | `works_requested` と起動 | `next` の結果 |
| --- | --- | --- |
| `started`（`review` が偽） | 書いて起動する | `wait` の案内 |
| `started`（`review` が真） | 書いて起動する（実装でない作業を流す） | #4050 の確認を求める結果（`_drift_report`） |
| `held` | 書いて起動する（実装でない作業を流す） | #4050 の待ちの結果（待つ先を示す） |
| `ended`・`replaced` | 書かず、起動もしない | #4050 の `stopped`・`precondition` |

実装のフェーズの `row_entered` が既にあり `begin_implementation` を呼ばない場合でも、`--drift-reviewed` の処理の後に `LaneRow.awaiting_review` がまだ真なら、`next` は `works_requested` を書いて起動し（実装でない作業を流す）、`_drift_report` を返す。確認が要る `row_entered` を書いた直後に落ちて、`next` を打ち直した conductor にも確認を示すためである。通常の `wait` の案内を返すのは、`awaiting_review` が偽のときだけである。

`Env.busy`・`begin_implementation` の書き込みがコミットされた後に `env.works` を呼ぶ。

### 処理の手順

計画の要否は、作業の区間の手前で次のように決める（設計書の「計画が要るとき」）。

| 条件 | `advance` の返り |
| --- | --- |
| `sprint_plan_rule` が無い | 今のとおり流す |
| 課題が 2 件以上で、モードの境の工程の手前に着き、計画が無い | `stopped`・`precondition` と `plan set` の 1 行 |
| 課題が 1 件で、工程「実装」の開始前の確かめが単位 2 つ以上を返す | 同上（課題本文を読まず、push も `units.json` の書き込みもしない） |
| 計画がある | `Action.WORKS`。`env.works` を呼んで `wait` を案内する |

計画が要って止まるときは、工程の失敗の事象を書かない。行は未着手か実行中のままで、`plan set` の後の `next` はその工程から任せる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `advance` | 作業の子に打った | 利用者の操作 | `parent_of` | 止める | `refused` と親の `wait`・終了コード 1 | 何も流さない |
| `work` | マーカーが無いか違う | 公開の `work` を直接打った・起動側がマーカーの前に落ちた | `_accepts_launch` | 止める（マーカーは消さない） | `refused` | 次の読み直しが起動し直す |
| `_cmd_finish` | 計画のある親の区間の工程 | 利用者の操作 | 親の計画と `works_closed` | 止める | `refused`・終了コード 1。`works_closed` の前は子への `retry`・`finish`・`cancel`、後は親の `next` の打ち直しを案内する | 何も書かない |
| `_cmd_cancel` | 送信中の操作がある | push・PR・マージ・証跡の投稿の途中 | 送信の排他を排他で取る | 待つ | 中止を受け付けた返り | 中止を受け付けた後は送らない |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 中止と外部への操作 | リモートと PR | 送信の排他（親の作業の保存先の `send.lock`。`fcntl.flock` の共有と排他。排他で取る側も空くまで待つ） | 着手の前に `op_started`。起動し直しは対象の結果を照会してから決める |

今の `store.db_lock` は排他を待たずに断るので、送信の排他には使えない。PostgreSQL の保存先でも排他は手元のファイルなので、別のホストから同じスプリントを流す構成は扱わない（未確認）。

外部への操作を打つ場所は 2 通りある。

| 打つ場所 | 排他の取り方 |
| --- | --- |
| `progress` の Python（単位の準備の push・`sprint_pr`・`merge_unit`・`units_sync`） | `works.sending(root, parent_id)` の中で `op_start` と送信を行う |
| プランのテンプレートのステップ（`push`・`pr` の部品の `git push`・`gh pr create`、`merge` の `ndf ci merge`、`approve-gate`・`reject-gate`・`approve-merge`・`reject-merge` の `ndf ci answer`） | 作業の子のプランを組むときだけ、`ndf progress send --kind <push|pr|merge|answer> ... -- <今のコマンド>` で包んだコマンドにする |

部品 `parts/steps.json` の push・PR の作成・マージと、承認の証跡を投稿する 4 つのステップには、操作の種類の欄 `send`（`push`・`pr`・`merge`・`answer`）を足す。包むのは、プランを実行用に描画する最後の段である。

- `progress` は、作業の子の呼び出し（`StageRun`）にだけ、前置きのコマンドと親の ID を欄 `send_prefix` で持たせる。描画（`core` の `route`）は、`send_prefix` があれば `send` を持つステップだけを包む。描画は DB を読まない
- レビューの単位の `impl` は、`unit_template()` が共有の部品を先に展開してから、実行用に描画する。先の展開は `send` の欄を落とさず、単位の呼び出し（`StageRun.plain()` からの差し替え）は `send_prefix` を引き継ぐ。落とすと、単位の push と PR の作成が送信の排他を通らず、中止を受け付けた後に GitHub へ送られる
- 親や従来の経路のプランは今のコマンドのままなので、NDF の CLI の起動は増えない

どのプランも包んでから実行時に素通りさせる案は、push・PR・マージのたびに起動が 1 回増えるので採らない。

作業の子のプランでは、包んだステップを 1 回打つごとに NDF の CLI の起動が 1 回増える。増えるのは Python の起動と DB の読み書きで、LLM と GitHub の API の呼び出しは増えない。起動にかかる時間は測っていない。

| 作業の子のプラン | 増える起動 |
| --- | --- |
| レビューの単位の `impl` の通常の経路 | 単位ごとに 3 回（push、PR の作成、レビュー後の push）。単位のマージは `progress` の Python が打つので増えない |
| 直しの push、承認の証跡の投稿 | 打った回数だけ |
| 設計の作業の push・PR の作成・マージ | 打った回数だけ |

プランを実行するプロセスの中で排他を取って記録する案は、起動が増えないが採らない。プランの実行は `core` にあり、進行の DB を読めない。この案では、中止の指示と着手した操作の記録を `core` が読み書きできるファイルにも持つことになり、同じ事実が DB とファイルの 2 か所になる（Value 8）。`core` から進行の DB を読む形にすると、層の向きが逆になる（Value 9）。

テンプレートのステップは `core` のプランの実行が別のプロセスで打つので、`progress` のコマンドで包む以外に DB を読む手段が無い。テンプレートの部品は設計書の触るファイルに無い（末尾）。

`works` の側に足す関数は次の 3 つである。

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `sending` | `works/__init__.py` | 新設 | `(root: Path, parent_id: str, exclusive: bool = False) -> ContextManager` | 送信の排他 |
| `op_start` | 同 | 新設 | `(st, parent_id, child_id, op: Mapping) -> bool` | `lock_sprint` を取ったトランザクションで、`cancel_requested` が無く、子にまだ使っていない予約があれば `reservation_valid` が真のときだけ `op_started` を書く。使った予約の番号を `op_started` に載せる。作業の子のステップでは、`run._run_step` が `env.op_start` として実行処理の前に呼ぶ |
| `settle_ops` | 同 | 新設 | `(st, parent_id, hub) -> list[dict]` | `op_started` の対象の結果を照会し、確かめられなかった操作を返す |

`op_start` が偽なら、ステップも送信も着手しない。`settle_ops` の照会は `git ls-remote`（push）、PR の一覧（作成）、PR の状態（マージ）、PR のコメントにある承認の証跡の印（証跡の投稿。`core/merge_approval` の `MERGE_MARK`）で、照会に失敗した操作は「確かめられなかった」一覧に残して知らせる。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `drive_child`・`_accepts_launch`・`sending`・`op_start`・`settle_ops` | `advance`・`_launched`・`_launching`・`store.db_lock`・`process_group` | `run.py`・`store.py` を読んだ | `Drive` と起動のマーカーを使う。排他は新設 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `work`・`_accepts_launch` | 起動された組が受け付ける | `work` が起動側より先に動く | 2 回目、違う組 |
| `op_start`・`sending` | 中止の無い間は書ける | 受理の直前の送信 | 受理の後の送信、送信の直後に落ちる |
| 描画の包み | 作業の子の `impl` の push・PR が包まれる | `unit_template()` を通したレビューの単位の `impl` も包まれる。親のプランは包まない。設計のマージの `ndf ci answer` の 4 ステップも包まれる | 中止を受け付けた後は、単位の経路からも送らず、承認の証跡も投稿しない |

## 実装の単位の流し

満たす決定: 決定 10・11、受け入れ条件 4・9、不変条件 I12

子は #3702 の単位の流し（`run_stage`）をそのまま使い、スプリントの PR だけを開かない。親は単位の流しをもう一度は通さず、子の出力を読んで集約する。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `prepare` | `progress/units_invoke.py` | 変更 | 変えない（`SprintPlan` の欄が増える） | 単位の数が分かった時点（受け入れ条件を数えるための課題本文の読み取りより前）で `sprint.needs_plan(len)` を呼び、真なら本文の読み取り・push・`units.json` の前に止める。`sprint.fetched`（起点とスプリントブランチの SHA）があれば取得し直さず、その SHA を使う |
| `_push_sprint` | 同 | 変更 | 変えない | 送り元は確定した SHA。直前にスプリントの排他の中で HEAD が同じかを確かめる |
| `run_stage` | 同 | 変更 | 変えない | 作業の子は、単位の経路ではスプリントの PR を開かず、`units_landed` を出力にする。`operation` の直接の経路（モードが `operation` で単位の指定が無いときに、単位の PR を作らず `impl` のプラン 1 本で流す経路）では、子の `impl` が今のとおりスプリントの PR を開き、出力に `units_landed` の欄を持たない |
| `aggregate` | `progress/units_gather.py`（一覧に無い） | 新設 | `(ctx: Context, landed: Sequence[Landed], base: str, direct: bool) -> Gathered` | 起点とブランチを 1 回で取得し、作業場所を最後のマージコミットまで進め、先端を確かめ、`gathered` を決める |
| `commit_diff_kinds` | `progress/diffs.py` | 新設 | `(git: Git, rng: str, cwd: Path) -> dict[str, dict[str, bool]]` | `git log --first-parent --diff-merges=first-parent --no-renames --name-only` を、全部・`docs.files`・`docs.behavior` の 3 回打ち、コミットごとに今の `diff_kinds` で分類する |
| `gathered_floor` | 同 | 新設 | `(git: Git, base: str, tip: str, landed: Sequence[Landed], docs: DocKinds) -> str` | 第 1 の親の並びを古い順に見て、レビュー済みと読めない最初のコミットの第 1 の親を返す |

- `SprintPlan` に `needs_plan: Optional[Callable[[int], bool]]`、`fetched: Optional[tuple[str, str]]`、`works_child: bool` を足す
- `aggregate`
  - 事前条件: 区間の完了に数える実装の作業がすべて完了している（「次の作業を決める関数」）
  - 事前条件: 承認が要るモードでは、呼び出し元が `approvals_for` で実装対象の課題の承認を確かめ直している（取り消された承認があれば集約しない）
  - `direct` は `operation` の直接の経路かである。呼び出し元は、実装の作業の子の出力に `units_landed` の欄が無いことで判定する。実装の作業が 0 本なら偽で、`landed` は空である
  - 呼び出し元は、`aggregate` が `gathered` と要る PR を確定した後に、親の工程「実装」の行を終了にする。止まれば終了にしない
  - 事後条件: `landed` が空なら、スプリントブランチを refspec `+refs/heads/<branch>*:refs/ndf/sprint-fetch/<区画>/<branch>*` で取得する（設計書の「実装の集約」のコマンド。`<区画>` はスプリントの ID とスプリントブランチのリモートの名前から作る `sprint_fetch_key`）。起点のリモートがスプリントブランチのリモートと同じなら、起点と同じ `git fetch -q --no-tags --no-recurse-submodules --prune --refmap=` 1 回で取得する。違えば、起点は起点のリモートから宛先を明記した起点の参照だけを、スプリントブランチはスプリントブランチのリモートから専用の refspec で、2 回に分けて取得する（単位がある場合と同じ分け方）。どの取得にも `--no-recurse-submodules` を付け、サブモジュールの取得で回数を増やさない。`--refmap=` で、設定の対応付けによる追跡参照の更新を起点だけに限る。ブランチが無くても終了コードは 0 である。宛先を NDF 専用の参照空間に置くので、`--prune` が消すのはその空間の参照だけで、利用者の `refs/remotes/<remote>/` の追跡参照には触れない。参照 `refs/ndf/sprint-fetch/<区画>/<branch>` が無ければ、最初に `_check_sprint_branch` を呼び、作業場所がスプリントブランチでなければ `stopped` にする。一致すれば、HEAD に起点に無いコミットが無い場合は HEAD を `gathered` にして PR を開かず、ある場合は push せずに `stopped` とコミットの範囲を返す。`landed` があるのにブランチが無い場合と、通信の失敗は、今のとおり止める
  - 事後条件: `direct` が偽なら、スプリントブランチに起点に無いコミットがあるときだけ PR を開く。真なら子が PR を開いているので開かず、先端の確かめと `gathered` の記録だけをする
  - PR を開くときは、`sprint_pr` を呼ばずに `open_sprint_pr` を呼び、自分の取得で得たスプリントブランチの先端の SHA を渡す。今の `sprint_pr` は冒頭で `_fetch_sprint` を呼ぶので、そのまま呼ぶと集約の取得が 2 回になる
  - 副作用: `git fetch` 1 回（起点のリモートが違えば 2 回）・fast-forward・PR の作成・区画 `refs/ndf/sprint-fetch/<区画>/` の下の参照の削除（`landed` が空で `gathered` を決めたとき。区画の外は消さない）

`sprint_pr` を次の 2 つに分ける。前提にした #3702 の版（`d874972fe`）では、`sprint_pr` の引数 `landed` は、取得した先端の SHA を受けてマージした PR の列を返す関数である（`Callable[[str], Sequence[github_pulls.MergedPull]]`）。分けた後も、マージした PR の列を受ける形を共通にする。#3702 の単位の流しの経路は今のとおり `sprint_pr` を呼ぶので、取得の回数も、渡せるマージの結果の数も変わらない。

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `sprint_pr` | `progress/units_invoke.py` | 変更 | 変えない（`landed: Callable[[str], Sequence[github_pulls.MergedPull]]`） | `_fetch_sprint` で先端 `tip` を取得し、`landed(tip)` を評価して、その列と `tip` を `open_sprint_pr` に渡す |
| `open_sprint_pr` | 同 | 新設 | `(ctx: Context, ports: Ports, landed: Sequence[github_pulls.MergedPull], tip: str) -> StageResult` | 取得をせず、今の `sprint_pr` の取得より後の処理を行う。`_catch_up_to(g, ctx, landed, tip)` で列のうち最も先のマージコミットまで進め、`tip` と HEAD を比べ、違えば `_check_sprint_branch` と停止、同じならテンプレート `pr` を流す。`tip` は呼び出し元が同じ周に取得した、リモートのスプリントブランチの先端の SHA。親の集約は、子の出力 `units_landed` から組んだマージの結果の列（単位が無ければ空）を渡す |
| `sprint_fetch_key` | `progress/units_gather.py` | 新設 | `(sprint_id: str, remote: str) -> str` | 単位が無い場合の取得の区画。`sha256(f"{sprint_id}\0{remote}")` の先頭 16 文字 |

`aggregate` を新しいモジュールに置くのは、`units_invoke.py` が 989 行で、足す余地が無いためである。

### 処理の手順

`gathered_floor` がレビュー済みと読むコミットは、設計書の「実装の集約」の 4 つである。

| 順 | コミット | 読み方 |
| --- | --- | --- |
| 1 | `method` が `merge` か `squash` の単位の PR のマージコミット | `units_landed` の `merge_commit` と一致。`method` が `unknown` の単位は、`merge_commit` の親が 2 つで第 2 の親が `reviewed_head` のときだけ当てる |
| 2 | `method` が `rebase` の単位のコミット（末尾の `merge_commit` を含む） | `reviewed_commits`（N 個）と、`merge_commit` から第 1 の親をさかのぼる N 個を、古い順に 1 対 1 で比べる。変えたファイルのパス・前後のモードと blob の SHA がすべて一致。1 組でも違うか、`reviewed_commits` が無ければ、その単位は当てない |
| 3 | 起点を取り込んだだけのマージ | 第 2 の親が起点にあり、自動のマージの結果と同じ |
| 4 | コードを変えないコミット | 第 1 の親との差分が文書だけ。`commit_diff_kinds` がまとめて分類する |

- 繰り返しは `git rev-list --first-parent --reverse <起点>..<先端>` の長さで終わる
- 条件 4 の分類は、繰り返しの前に `commit_diff_kinds` を 1 回呼んで得る
- `method`・`reviewed_head`・`reviewed_commits` は `units_landed` の値で、`Landed` が持つ
  - `method`: `ndf ci merge` の結果の `metrics.method`（足す。マージキューならキューの方式）。キューの待ちを挟む場合は回の保存先（単位を 1 回流すごとの保存先のディレクトリ）に残して引き継ぐ。分からなければ `unknown`
  - `reviewed_commits`: `merge_unit` がマージを打つ直前に、`git rev-list --reverse --topo-order --no-merges <reviewed_head> --not <スプリントブランチの追跡参照の SHA> <起点の追跡参照の SHA>` で確定し、回の保存先に残す。打ち直しでは残した値を使う
- 計算量の注意: 差分の一覧（`git log --no-walk --format=%H --raw --no-abbrev --no-renames`）を読むのは条件 2 の対象の単位だけで、まとめて 1 回呼ぶ。出力はコミットの時刻順なので、SHA をキーに引き直し、`reviewed_commits` と `rev-list` の並びの順で比べる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `prepare` | 計画が要る | 単位が 2 つ以上 | `needs_plan` | 止める | `stopped`・`precondition` と `plan set` | 何も送らない |
| `_push_sprint` | non-fast-forward・HEAD が進んだ | 別の子のマージ | push の終了コードと HEAD の照合 | 取得して照合からやり直す | — | 手元だけのコミットは送らない |
| `aggregate` | 先端が違う | 未レビューのコミット | HEAD とリモートの比較 | 止める | `stopped` とコミットの範囲 | PR も `gathered` も作らない。利用者が fast-forward して `next` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `aggregate`・`gathered_floor` | `units_invoke.sprint_pr`・`advance`・`_fetch_sprint`、`command.gathered_commit`・`range_diff_kinds` | #3702 のブランチを読んだ | 先端の確かめと PR は、`sprint_pr` から取得より後を分けた `open_sprint_pr` を使う（`sprint_pr` は冒頭で `_fetch_sprint` を呼ぶため）。差分の分類の規則は `range_diff_kinds` と同じ `diff_kinds` と pathspec。`range_diff_kinds` は 1 回に `git diff` を最大 3 回打つので、コミットごとには呼ばない。`gathered_commit` は開いた単位の PR を断るので使わない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `gathered_floor` | 単位のマージだけなら先端 | 単位が無い、文書だけの直接コミット | 単位のマージの間に直接入ったコードのコミットが 2 つあれば、古い方の手前。rebase でインデントだけが変わったコミット、同じ内容を別の行へ当てたコミット、末尾だけが違う並び、順や数が違う並びは当てない。コミットの時刻の順が履歴の順と違っても一致する。設定が squash でも単位が rebase なら内容で照合し、`method` が `unknown` なら末尾の一致だけでは当てない |
| `prepare` | 単位 1 つは今のとおり | 承認が要らず単位の欄が無い | 単位 2 つは課題本文の読み取りと push の前に止まる |

## 承認ゲートとレーンの接続・分け方の承認の照合

満たす決定: 決定 7・10、受け入れ条件 5・6、不変条件 I12

#3702 は、承認の記録を、流しているステートマシン 1 つから読む。この設計では、課題ごとに「その課題の設計承認ゲートを流したステートマシン」（設計の作業の子か親）から読むように変える（設計書の「分け方の承認の照合」）。どのステートマシンから読むかは、親の工程の行の状態では決めない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `approvals_for` | `works/__init__.py` | 新設 | `(conn, parent: View, issues: Collection[int]) -> list[Approval]` | 課題ごとの承認元と最新の有効な記録。無い課題があれば `Refused` |
| `check_work_start` | 同 | 新設 | `(parent: View, work: Mapping, approvals, tree, start: str) -> list[str]` | I9・#3702 の 4 つの比較（課題の一覧・単位のファイル・扱いと統合先・省いた課題。設計書の「分け方の承認の照合」）・開始のコミットの祖先の確かめの誤り。`start` は、起点を取り込んだ後に確定したスプリントブランチの SHA で、`_check_delivered` の `start_head` と同じである |
| `record_launch` | `progress/units_guard.py` | 変更 | `(work_root, branch, base, launch: Launch) -> None` | 親の保存先へ、起動の内容・単位の課題・対象・承認元を書く |
| `guard` | 同 | 変更 | 変えない | `sprint_plan_rule` の有無で照合の経路を選ぶ（設計書の手順 1 の表） |
| `_guard_by_parent` | 同 | 新設 | `(st, parent: View, branch, base, issues, digest) -> list[str]` | 設計書の手順 2〜5 |
| `_matches_launch` | 同 | 変更 | 変えない | 旧い形の記録は今のとおり比べる |
| `_import_documents` | `progress/units_sync.py` | 変更 | 変えない | `sprint_worktree`・`sprint_branch` があれば作業場所と宛先に使う |
| `standing_answer` | `progress/design_record.py` | 新設 | `(v: View) -> Optional[model.Event]` | 今も有効な、工程「ドキュメントレビュー」の設計承認ゲートの最新の回答の事象。回答より後に待ちか未了へ戻されていれば None |
| `approved_of`・`approval_seq_of` | 同 | 変更 | 変えない | 回答を `standing_answer` から読む |
| `reapproval_target` | 同 | 新設 | `(context: Mapping) -> tuple[str, str]` | 承認した文書の作業場所と取り込み先（無ければ `worktree`・`branch`） |
| `release_request_of` | `gate/asking.py` | 変更 | 変えない | 子から親を辿ってレーンの行を引く |
| `design_question` | 同 | 新設 | `(conn, parent_id: str) -> Optional[dict]` | 承認待ちを知らせた子のうち回答の無いものを子ごとに区切った質問の中身。区切りは、子の ID・作業の名前・課題・PR・head・回答のルート・数行の要約・承認資料の所在を持ち、資料の本文は写さない。無ければ None。ID は子の ID と提示の識別子の組から作る |
| `_parent_drops` | `gate/answering.py` | 新設 | `(conn, parent_id, child: View, q, a) -> list[EventDraft]` | `--drop` を親の課題と承認の記録へ反映し、レーンの次の行へ繰り越す |
| `_take_back` | 同 | 変更 | 変えない | 親へは、取り消す回答が外した課題だけを戻す |

- 承認が取り消されたかの確認は `standing_answer` の 1 か所に置く。#3702 の `approved_of` と `approval_seq_of` は最新の回答の事象を選ぶだけで、回答より後の巻き戻しを見ない
- この設計の `standing_answer` は、工程「ドキュメントレビュー」の設計承認ゲートの最新の回答を読む。その事象より後に、この工程の最初のステップから設計承認ゲートのステップまで（`stage.steps[:gate_index+1]`）のどれかに次の記録があれば、回答は無効とする。回答も記録も、ステートマシンが今使っている定義の改訂（`v.rev`）の事象だけを読む（`View.row_events` が返す範囲）
  - 未了に戻す記録（`stages.RESET`）。レビューのやり直し、`approval_stale` での停止、収束の取り消し（`rereview`）が書く
  - 待ちの記録（`waiting`）。承認した対象が変わったときに、承認の待ちへ戻す処理が書く。`next` が回答を読んで設計承認ゲートのステップを終了と記録する（回答を消費する。`run._consume`）前なら、この処理はそのステップに未了に戻す記録を書かず、待ちの記録だけを書く。そのため、待ちの記録も数える
- 設計承認ゲートより後のステップ（設計 PR のマージ）の記録は数えない
- 読む工程を「ドキュメントレビュー」に固定するのは、承認の記録を作るのがこの工程の設計承認ゲートだけだからである（設計書の「分け方の承認の照合」）。`documentation` の設計承認ゲートは工程「設計」にあり、分け方の承認は要らない。`approvals_for` も `standing_answer` も呼ばず、実装の作業は設計の作業が「マージ」まで済めば始める
- 実装の開始（`approvals_for`・`check_work_start`）、単位の起動の確かめ（`guard`・`_guard_by_parent`）、親の集約（`approvals_for`）は、どれも `approved_of`・`approval_seq_of` を通るので、同じ確認になる
- `record_launch` の引数をまとめた `Launch`（`issues`・`representative`・`unit_issues`・`unit_file`・`target`・`approvals`）にする。今の 5 引数に 3 つ足すと引数の多い関数の規則に当たるためである。`plan_runs.SprintPlan.launched` の呼び方も合わせて変える
- `--issue` の一覧の組み立て（代表の課題と受け入れ条件の課題）は #3702 のまま変えない（設計書の「`--issue` の一覧」）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `approvals_for` | 記録が無い・失効 | 変更要求・やり直し・回答として数えない MVV 判定の回答（`model.mvv_answer_void`。数えられる自動の回答は記録になる） | `design_record.approved_of`（やり直しは `standing_answer`） | 止める（始めない） | 失敗の知らせ | 承認の後に `retry` |
| `_guard_by_parent` | 起動の記録が無い・違う | 手で打った・別のスプリント | 照合 | 止める | `refused`・終了コード 1 | `units run` の代わりに親の `wait` |
| `_parent_drops` | 理由が空・親の課題が無くなる | 操作の誤り | 回答のトランザクション | 呼び出し元へ返す | `Refused` | 何も書かない |
| `release_request_of` | 親がレーンでない | 計画の外 | `lane.sprint_row` | 既定値で続ける（None） | — | — |

`design_question` の質問は、耐久ワークフローが `plan.open_request`（種類 `work_gate`、書き込み元 `workflow`）でリクエストとして載せる。開いている `work_gate` のリクエストは、スプリントごとに 1 件までである。リクエストの中身は開いた後に書き換えられないので、対象を変えるときは古いリクエストを閉じて新しいリクエストを開く。

耐久ワークフローは、承認待ちの `work_notice` を書くときと、読み直しの周ごとに、開いたリクエストを今の対象に合わせる。読み直しで確かめるのは、レーンの行のスプリントで承認待ちを知らせたことがある場合だけである。次の順で判定する。

1. `design_question` で、今の対象（知らせ済みで回答の無い子の、最新の提示）を作る
2. そのスプリントの開いた `work_gate` のリクエストを読む。無くて対象も無ければ、何もしない
3. 開いたリクエストがあり、対象が無ければ（全部の子に回答が載ったか、回答の無かった子が中止かやり直しで対象から外れた）、リクエストを理由つきで閉じる。次の集合の比較より先に判定する
4. 開いたリクエストがあれば、その回答の無い子と提示の識別子の組を、対象の組と比べる。回答の有無は子の事象で判定する。同じなら何もしない。一部の子に回答が載っただけなら、回答の済んだ子はどちらにも数えないので同じになる
5. 違えば（対象に無い子が増えた、回答の無い子が中止・やり直しになった、提示の識別子が変わった）、開いたリクエストを理由つきで閉じ、対象の全部を持つ新しいリクエストを 1 件開く。開いたリクエストが無く対象があるときは、開くだけにする

読み直しの周は、まず計画の排他を取らずに上の順で判定し、何もしないと分かればそこで終える。閉じるか開く必要があるときだけ、計画の排他（`lane.lock_plan`）を取り、その中で 1 から読み直して判定し直してから書く。PostgreSQL の保存先では、この排他は同じ計画のほかのレーンの書き込みを待たせるので、変化の無い周には取らない。閉じると開くは同じトランザクションである。`work_notice` を書くときは、新しい提示を載せるので、知らせと同じトランザクションで排他を取る。

回答の済んだ子の回答は子の事象に残るので、新しいリクエストには載せず、問い直さない。回答の無い子の回答のルートは、提示した時点で固定したコマンドを子から読むので、提示が変わらなければ新しいリクエストでも同じである。ルートはリクエストのキーに依らないので、古いリクエストを見て打った回答も通る。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `approvals_for`・`check_work_start` | `design_record.approved_of`・`mismatches`、`units_invoke._check_delivered` | #3702 のブランチを読んだ | 使う。`approved_of` は巻き戻しを見ないので `standing_answer` を足す |
| `_guard_by_parent`・`reapproval_target` | `units_guard.guard`・`_sprints`、`design_record` | 同上 | 手順 1 は `_sprints` を使い、子を親へ置き換える |
| `design_question`・`_parent_drops` | `plan.open_request`・`ask_request`、`_dropped`・`_carry` | `plan/__init__.py`・`answering.py` を読んだ | `open_request` と `_carry` を使う。今の `ask_request` は並列開発計画のレーンのラッパー（`ndf relay`）の名前を引数に取り、それ以外は断るので使わない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `approvals_for` | 1 つの記録を 2 つの実装の作業が使う。数えられる自動の承認で始まる | 親の行が終了でも子の記録を読む | 変更要求の後、数えない MVV 判定の回答（レッドラインなど。人の回答が要る） |
| `design_question` の照合 | 変化の無い周は計画の排他を取らない | 全部の子に回答が載ると、開いたリクエストを閉じる | 排他の中の読み直しで違いが消えたら書かない |
| `standing_answer` | 承認の後にマージのステップが進んでも有効 | ゲートより後のステップだけの巻き戻しは有効 | 回答の後の未了への戻し、待ちの記録だけの戻し |
| `guard` | 親の起動と子の起動が通る | 旧い形の記録の再開 | 別のスプリントの子の承認元、`--issue` に代表が無い |
| `_parent_drops` | 子の全課題を外して設計 PR をマージして終える | 2 つの子の回答の片方を取り消す | 空の理由 |

## 依存の受け渡し・収束の取り消し・取り込み待ち

満たす決定: 決定 7、受け入れ条件 4・6

構成要素の表では「次の作業を決める関数」と「耐久ワークフロー」に含まれるが、git を触る手なので関数を分けて置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `upstream_designs` | `works/__init__.py` | 新設 | `(git: Git, parent: View, work: Mapping) -> list[dict]` | 「収束」の先ごとの作業・課題・PR・head・読むパス。手元に無い head だけを 1 回で取得 |
| `rereview` | 同 | 新設 | `(st, parent_id, child_id, upstreams) -> bool` | 子の排他を待たずに取れたら、`work_rereview` と工程を未了に戻す事象を 1 トランザクションで書く |
| `merged_into_sprint` | 同 | 新設 | `(git: Git, sprint: str, base: str, commits: Sequence[str]) -> bool` | 起点を取り込み、依存先のマージコミットがすべて祖先か |

- `upstream_designs` の読むパスは、`facts.value("locations", "issues", "path")`（実装計画を探す `units_invoke` と同じ行）の直下で `units_sync.document_pattern()` に当たり、先の作業の課題の番号を名前に持つファイル。1 つも無ければ後続を始めず失敗として知らせる
- `rereview` の戻し方は、今のレビューのやり直しと同じ事象（`design_record.reset_drafts` の形）を、工程「設計」以降に書く

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `upstream_designs` | head を取得できない | 通信・消えたブランチ | `git fetch` | 再試行（起動の失敗として数える） | 失敗の知らせ | — |
| `rereview` | 子の排他が取れない | 子のステップが流れている | `store.run_lock` の `Refused` | 次の読み直しへ回す | — | ほかの作業は進む |
| `merged_into_sprint` | 取り込みの衝突 | 起点とスプリントブランチの衝突 | `git merge` | 止める（`base_conflict`） | 失敗の知らせ | マージを取り消して残さない |

取り込み待ちは起動の失敗に数えず、子の事象 `base_waiting` の回数が `base_checks` に達したら子の最初の工程を失敗にする。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `upstream_designs`・`rereview`・`merged_into_sprint` | `units_sync._DOCUMENT`・`facts.value("locations", "issues", "path")`・`design_record._fetched`・`reset_drafts`、`units_invoke.include_sprint` | #3702 のブランチを読んだ | ファイル名の規則は、`issues/` を文字列で埋めた `_DOCUMENT` を、置き場の表から組む `document_pattern()` に直して、`design-sync` と共用する。戻す事象は使う。`include_sprint` は単位の作業場所向けなので使わない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `rereview` | 2 つの先の片方だけ変われば 1 回 | さらに後ろの設計 | 排他が取れない |
| `merged_into_sprint` | 祖先なら真 | 依存先が単位 2 つ | 起点に無いコミット |

## #4050 の実装の待ち

満たす決定: 決定 10、受け入れ条件 4

`implement` のフェーズの工程を持つ作業を始める手前で、#4050 の判定を使う。

- 当てるのはレーンの行のスプリントだけである。レーンの外のスプリントでは `HoldImplementation` を返さず、`row_entered` を待たずに実装の作業を始める
- `decide` の `HoldImplementation` を受けて、`perform` が `lane.begin_implementation(conn, parent_id, stage, base, git, launch)` を呼ぶ。`launch` は親の最新の `works_requested` のキー（無ければ None）である。待ちが無ければ、この呼び出しが `row_entered` を書き、次の周から実装の作業を始められる。ここで待ちが返り、進められる作業がほかに無いときだけ `lane.hold_phases` で `row_held` と `lane_held` を書く。`row_held` を書いた後は、耐久ワークフローは `begin_implementation` を呼ばない（呼ぶのは親の `next` である。「工程を流す仕組み」）
- レーンの行のスプリントで実装の作業を開始・再開してよいのは、行に `row_entered`（`implement`）があるときだけである。加えて、行が実行中で、確認が残っていない（`awaiting_review` が偽）ことが要る。#4050 は、待つ間に衝突し得る変更が入ると、`review` を付けた `row_entered` を先に書き、確認の記録 `row_drift_reviewed` を後で書くためである。`claim_start`・`claim_resume` は、この 3 つを、計画の排他を取った同じトランザクションで確かめてから `work_started`・`work_resumed` を書く。1 つでも欠ければ何も書かず、子の作成・起点の取り込み・子の `next` のどれも行わない
- `begin_implementation` は git の取得を伴う。耐久ワークフローが呼ぶのは `decide` の順 6 の周だけである
- `next` は、確認の要らない `row_entered` を書くトランザクションか、`row_drift_reviewed` を書くトランザクション（`lane.review_drift`）で、親に `implementation_released` を書く。`env.works` はそのコミットの後に呼ぶ。この追加は #4050 の `Env.hold`・確認の記録につなぐ処理の中に置く
- 起動のキーは次のように扱う

| 場面 | 振る舞い |
| --- | --- |
| 起動し直した後に初めて実装へ入る | 新しい conductor の `next --launch <キー>` が `Env.busy` を通り、`works_requested` にキーを書く。耐久ワークフローはそのキーで `begin_implementation` を呼ぶので通る |
| 起動し直しの途中で、キーが古いか無い | `begin_implementation` は `Begin(replaced=…)` を返し、何も書かない。耐久ワークフローは失敗にせず、次の `works_requested` を待つ |
| 置き換えられた conductor の `next` | `Env.busy` が偽で、`works_requested` を書かず、起動もしない |

#4050 の実装が無いので、このセクションでは関数を足さない。#4050 が入った時点で、`conductor_check`（置き換えられた起動の照合）と上の表が合うことを確かめる。

## 閉じる（計画のコメント）

満たす決定: 決定 3・4、受け入れ条件 10

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `last_merged_pr` | `progress/records.py` | 新設 | `(hub, numbers: Sequence[int]) -> Optional[int]` | 候補の PR のうちマージの時刻が最も新しいもの（GraphQL 1 回） |
| `publish_plan` | 同 | 新設 | `(st, parent_id, view, hub, explicit: bool = False) -> tuple[list[dict], list[str]]` | 描画して、隠しマーカーつきのコメントを 1 件にして、投稿先・コメントの ID・本文のハッシュ・候補の PR の番号・工程の終了の事象の最新の番号を持つ `plan_published` を残す |

- `publish_plan`
  - 事前条件: 工程「振り返り」より前の工程がすべて終了か無効（工程「振り返り」が無効なら、スプリントの完了の同期で呼ぶ）
  - 事後条件: `plan_published` の本文のハッシュ・候補の番号・工程の終了の事象の最新の番号がすべて同じなら、工程の終了の同期は GitHub を呼ばない。明示の `ndf progress resync`（引数 `explicit=True`）だけは、記録のコメント ID を `hub.comment(id)` で 1 回照会する。404 なら下の表と同じく目印を探して直すか投稿し直す。ほかの失敗は消えたと読まずに警告する。コメントが返れば、その本文を今回の描画の結果と比べる。同じなら何もしない。違えば（GitHub 上で本文が書き換えられた）、投稿者の ID が `hub.viewer()` と同じときだけ今回の描画の結果で更新し、`plan_published` を置き換える。投稿者が違うか、`viewer` を読めないか、更新が権限の不足で断られたときは、直せない理由（元の投稿者の認証で打つか、古いコメントを消してから打つ）を警告で返す。比べる描画の結果は、公開の場に出してよいかの確かめ（末尾の「利用者の判断が残る点」）を通った本文と同じものを使う。`plan_published` のハッシュは投稿した時点の値で、GitHub 上の編集では変わらないので、比べる相手にしない。本文のハッシュだけが違えば、`last_merged_pr` を呼ばず、記録の PR とコメントの ID を使う。候補の番号か終了の事象の番号が違うときだけ `last_merged_pr` で投稿先を選び直し、記録の PR と違えば新しい投稿先で目印を探して投稿する
  - 事後条件: 記録のコメント ID の更新は、投稿者を読み直さずに行う。失敗の `GitHubError.quota` があれば（利用の上限。403 を含む）、ほかの要求をせずに警告して終える。`quota` が無い 403 か 404 なら、記録のコメント ID を `hub.comment(id)`（`GET /repos/{repo}/issues/comments/{id}`。[GitHub のコメント照会 API](https://docs.github.com/en/rest/issues/comments#get-an-issue-comment)）で 1 回だけ照会する。全コメントのページ取得はしない。照会の結果ごとの扱いは次の表のとおりである

    | 照会の結果 | 扱い |
    | --- | --- |
    | 200（コメントが残っている） | 投稿しない。元の投稿者の認証で `resync` するか、古いコメントを消して `resync` するように警告する |
    | 404（コメントが無い） | 削除済みと読む。このときだけ `hub.comments` で投稿先の一覧を読み、下の照合で今の利用者の目印つきコメントを探して直す。無ければ投稿して、記録を置き換える |
    | 上限の失敗（`quota`）・上限でない 403・そのほかの失敗 | 見えるか判断できないので、削除済みと読まない。投稿も一覧の取得もせずに警告して終える。記録は変えない |

  - 事後条件: 一覧の取得が途中で失敗した場合（`GitHubError`。`github.list-pages` のページ数を超えた場合を含む）は、目印つきコメントが無いと読まない。投稿せずに警告して終え、記録は変えない。途中までの一覧で目印が見つからないまま投稿すると、コメントが 2 件になるためである
  - 事後条件: 目印の検索で見つけて更新するのは、目印があり投稿者の ID が `hub.viewer()` と同じコメントだけである（`hub.comments` の結果を絞る）。`viewer` の ID を読めなければ投稿せず、警告を返す
  - 副作用: PR のコメントの投稿・更新

投稿する本文を公開の場に出してよいかの確かめは、利用者の判断待ちである（末尾の「利用者の判断が残る点」）。この設計では、設計書の今の内容のまま投稿する。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 工程の終了の同期と `resync` | 同じコメント | 親の作業の保存先のファイルロック（空くまで待つ） | マーカーの検索は、投稿先の PR の記録が `plan_published` に無いときと、記録のコメントが消えていた後だけ |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `publish_plan` | 投稿・読み取りの失敗 | 権限・通信 | `GitHubError` | 既定値で続ける（工程は止めない） | 警告 | `ndf progress resync` が書き直す。計画は事象に残る |
| `last_merged_pr` | マージした PR が無い | すべて未マージ | 返り | 呼び出し元へ返す（None） | 警告 | 次の同期 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `last_merged_pr`・`publish_plan` | `records.sync_records`・`GitHubRecords`、`github.graphql-batch` の上限の設定 | `records.py` と `contracts/limits/` を読んだ | `sync_records` から呼ぶ。コメントの一覧と投稿者は `adapters/github.py` の `comments`・`viewer` を使う。`comments` は全ページを読むので、記録のコメントが残っているかの確かめには使わず、1 件を照会する `comment(comment_id) -> Authored` を `adapters/github.py` に足す（`GET /issues/comments/<id>`。404 は `GitHubError` の `status` で見分ける）。本文のセクションの書き換えはコメントに使えないので新設 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `publish_plan` | コメントは 1 件。やり直しで最後にマージした PR が変わると、その PR に投稿する。記録のコメントが消えていれば投稿し直す。残っていれば投稿せずに案内し、利用の上限ではほかの要求をしない | 投稿の後の記録で落ちた打ち直し | 失敗は警告。他者の同じ目印のコメントは直さない |

## 手順書と用語集

満たす決定: 決定 1・2・11、受け入れ条件 1・2・5

コードの関数は持たない。`execution-plan.md` を `sprint-plan.md` に改名し、表を手で書いて起動する手順を消す。触る手順書と用語集は、設計書の「設計の結果」の一覧のとおりである。確かめは、受け入れ条件 1 の `git grep` と、`ndf check`・`ndf records glossary render --check`・`meanings` である。

## 設計書との食い違い（直していない）

コードを読んで分かった事実である。設計書の決定は変えていない。実装の前に、設計書の「設計の結果」の一覧を合わせるかを決める。

| # | 設計書の記述 | コードの事実 | この詳細設計の扱い |
| --- | --- | --- | --- |
| 1 | 触るファイルの一覧 | `units_cli.py`（`units run` の本体）、`gate/entry.py`（`ndf progress` のエントリポイントと `Env`）、`plan_runs.py`（`SprintPlan`）、`contracts/templates/parts/steps.json`（push・PR の作成・マージ・証跡の投稿のステップ）、`core/route` の描画、`progress/store.py`（`read_events_many`・`live_machines`）、`ci_cli.py`（結果の `metrics.method`）、`adapters/github.py`（コメント 1 件の照会）が要る。集約の関数を置く `units_gather.py` と、プレリファクタリングで分ける `units_prepare.py`・`diffs.py`・`run_step.py` も一覧に無い | 地図に「一覧に無い」を付けて載せた |
| 2 | `works/decide.py`（新設） | 判断のモジュールの純粋さの検査は、名前が `_decide` で終わるモジュールだけに当たる | 一覧の名前のまま。`works/next_decide.py` にすれば検査が当たる |
| 3 | 作業の保存先は `src/ndf/progress/run.py` の `work_root` | #3702 のブランチでは `run_view.py` の `work_root` に移っている | `run_view.work_root` を使う |
| 4 | 子の工程「実装」は親の定義の工程を持つ | `implement` の `gathered` のステップは、開いた単位の PR があると止まる | 子の定義からこのステップを除く |
| 5 | 外部への操作を送信の排他で包む | push と PR の作成はテンプレートの `git push`・`gh pr create` で、`core` のプランが別のプロセスで打つ | 作業の子のプランを組むときだけ `ndf progress send` で包む |
| 6 | 子を流すのは `next` と同じ処理（`run.Drive`） | 公開の `next` は `gate/entry.py` の `_progress` で、`Drive` の前に `take_reply` と `recheck`（回答の後に変わった対象の照合）を行う。`Drive` だけを呼ぶとこの照合を通らない | 利用者の判断が残る（下の表の 4） |

## 利用者の判断が残る点

AI によるレビューと修正（cross-review）は、利用者が決める必要のある指摘を、直さずに残すことがある。次の 7 件がそれで、利用者はまだ決めていない。この詳細設計は「今の設計の選択」のとおりに書いた。実装する人は、「決まると変わる関数」を作る前に決定を確かめる。

「未決の問い」の括弧は、指摘が根拠にした基準である。C2 と C3 は NDF の共通原則の「必ず人の承認が要る操作」の「認証・認可を変える」と「利用者のデータを変える・移す」である。P4 はこのリポジトリのプロジェクト MVV（判断の基準を定めた文書）が足す同じ種類の操作で、公開していない情報を公開のリポジトリへ置くことである。Value 2 は MVV の「安く使える」、Value 5 は「速く届く」である。下の表の「宛先の親」は、単位の PR のマージ先ブランチを自分のスプリントブランチとするスプリントである。

| # | 未決の問い | 今の設計の選択 | 決まると変わる関数 |
| --- | --- | --- | --- |
| 1 | 起動の確かめの照合の範囲: 宛先の親が承認不要でも、同じ課題を持つ別のスプリントの承認を照合するか（C2） | 照合せずに単位を起動する | `guard`・`_guard_by_parent` |
| 2 | `--drop` の人の確認: 課題を外すことを、人に別に確かめるか（C3） | 確かめない。設計の承認の回答に `--drop` と空でない理由があれば、親からその課題を外してレーンの次の行へ繰り越す | `_parent_drops` |
| 3 | 中止と本番操作: 中止を受け付けた後、`operation` の工程が行う本番データの変更も止めるか（C3） | 止めない。送信の排他が止めるのは、push・PR・マージの要求と承認の証跡の投稿だけである | `sending`・`ndf progress send`・`_cmd_cancel` |
| 4 | 子の再開の承認の再検証: 子を再開する前に、公開の `next` と同じく、レーンのリクエストへの回答の取り込み（`take_reply`）と、回答の後に変わった対象の照合（`recheck`）を行うか（C2） | 行わない。`drive_child` は `Drive` と承認の提示（`present`）だけを呼ぶ。公開のエントリポイントも、子を断る前に事象を書かないように、子ではこの 2 つを呼ばない。そのため、回答の後に承認の対象が変わっても、この照合では待ちへ戻らない | `drive_child` |
| 5 | 公開の場への自動投稿: 計画の Markdown の全文を、確かめずに PR のコメントに載せてよいか（P4） | 全文を投稿する | `publish_plan` |
| 6 | 設計の承認を尋ねる時機: 先に収束した設計の承認を、ほかの設計の収束を待たずに尋ねるか（Value 5） | 待つ。全部の設計が回答なしで先へ進めなくなった時点で、まとめて 1 回尋ねる | `decide` の `NotifyGate` |
| 7 | 実装の作業が 1 つのときの経路: 単位の PR を作らない直接の経路を残すか（Value 2・5） | `operation` のほかは、作業が 1 つでも単位の PR を通す | `child_definition`・`run_stage` |

## 未確認

| 項目 | 内容 |
| --- | --- |
| 同じホストでない保存先 | 送信の排他と合図は手元のファイルである。PostgreSQL の保存先を複数のホストで共有する構成は確かめていない |
| #4050・#3702 の実装の形 | 2026-11-28 の時点で main に無い。#3702 は課題が閉じているが、実装はブランチにあり、残りの単位の PR が開いている |
| 古い NDF が新しい事象を読む | バージョンを戻したときに、足した事象の種類を古い NDF がどう扱うかは確かめていない |
| 上限の仮の値 | `start_attempts`・`base_checks`・`crash_attempts` は運用で直す |
