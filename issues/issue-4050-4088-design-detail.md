# #4050 の詳細設計: 7 つのフェーズの順序と排他・フェーズの待ち・空いた時間にやることの一覧・割り当て

この文書は、設計文書とモデル文書の構成要素と構造を、ファイルと関数の粒度へ下ろしたものである（設計文書は [issue-4050-4088-design.md](./issue-4050-4088-design.md) 、モデル文書は [issue-4050-4088-design-model.md](./issue-4050-4088-design-model.md) ）。書き方と、別ファイルにする条件は `design` の detailed-design.md にある。パスは `plugins/ndf/` からの相対で書く。決定と不変条件の番号は設計文書とモデル文書のものを指す。

この文書の地図と関数表に載るものは、どれも #4050 で作る。範囲の外へ分けた仕組み（#4091・#4210・#4211）の関数・事象・欄はこの文書に置かず、末尾の節「範囲の外（この文書では作らないもの）」に名前だけを挙げる。

## 読む前に: 用語と、前提にする不変条件

**この文書は、設計文書の「用語」の語（フェーズ・フェーズの待ち・実装の待ち・空いた時間にやることの一覧・割り当てなど）をそのまま使う。** 用語の定義は設計文書（[issue-4050-4088-design.md](./issue-4050-4088-design.md)）の「用語」にある。並列の計画の今の仕組みの語は、次の意味で使う。

| 語 | 意味 |
| --- | --- |
| 計画 | `ndf lanes` が持つ並列の開発計画。計画のステートマシン（事象の追記の記録）に、レーンの定義・リクエスト・知らせを持つ |
| レーン | 計画の中の、行を 1 つずつ順に流す列。レーンのステートマシンに行を持ち、`touches`（触る場所の予測）と `after`（先に終わるべきレーンか行）を宣言する |
| 行（`LaneRow`） | レーンに並ぶ作業の単位。スプリント 1 本（`kind: sprint`）か開発ループ（`kind: loop`）で、状態は `pending`・`running`・`completed`・`cancelled` の 4 つ。`src/ndf/progress/lane/types.py` の `LaneRow` が、レーンのステートマシンの事象を畳み込んだ行の今の値を持つ |
| conductor | 行のスプリントを流す AI のセッション。レーンでは、人への質問をオーガナイザーへリクエストとして送る |
| オーガナイザー | `--parallel <計画名>` で人が始めた会話。計画を組み、レーンの承認待ちのリクエストに答え、リリースをまとめる |
| ラッパー | 中継（リレーハブ）に名前で登録され、tmux の 1 つの window で conductor のセッションを動かすプロセス（`relay.py run` の 1 本） |
| 耐久ワークフロー | `ndf lanes run` が DBOS の上で動かす、計画ごとのワークフロー。60 秒ごとに計画とレーンを読み直し、行を始める・ラッパーを止める・起動し直すなどの手を 1 つずつ打つ。落ちても記録から続く |
| スロットと席 | スロットは、マシン全体の上限（`relay.max-named`、既定 6）の 1 本分である。席は、行を始めた起動が上限の判定を通って得たスロット 1 本分の数え上げを指す。続きの起動（`seated=True`）は同じ席を使い、上限の判定を通らない。cross-review の「席」とは別の語である |
| 回答の後の next | オーガナイザーが承認ゲートのリクエストに回答した後に、耐久ワークフローがその行の conductor を続きの起動で起こし、`ndf progress next` を打たせる手 |

**不変条件の番号は、モデル文書（[issue-4050-4088-design-model.md](./issue-4050-4088-design-model.md)）の「不変条件」の表を指す。** I13 と I19 は今の main にある規則で、この設計は中身を変えないので、モデル文書の表に行が無い。この文書では次の意味で使う。

| # | 何を守るか | 何を断るか | 場所 |
| --- | --- | --- | --- |
| I13（触る場所の検査） | 同時に動きうる 2 本の行が、同じ場所を書き換えないこと | 計画とレーンの行から前後の鎖のグラフ（`rules._order_graph`。行の並びと `after` を辺にする）を組む。鎖でつながらない（同時に動きうる）同じリポジトリの別のレーンの行どうしで、レーンの `touches` が重なる書き込みを断る。起動の判定には使わず、レーンと計画への書き込み（`checked_write`）が書いた後の状態で確かめる | `src/ndf/progress/lane/rules.py` の `_touch_errors`・`src/ndf/progress/lane/__init__.py` の `checked_write` |
| I19（課題の重なり） | 1 つの課題を 2 本のレーンが同時に扱わないこと | 同じ課題を、終わっていない 2 つのレーンに置く書き込みを断る | `src/ndf/progress/lane/rules.py` の `_issue_errors`（`checked_write` が `plan_errors` から呼ぶ） |

この設計で I13 について変えるのは、前後の鎖のグラフで、起点のレーンの末尾から辺を引く相手の行を選ぶ条件だけである。これまでは行を始めたかで選んでいたが、この設計では実装を始めたかで選ぶ（決定 14・I5）。グラフは今のとおり書き込みのたびに組み直す。

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
plugins/ndf/
├── contracts/
│   ├── workflow/phases.json*               # 7 つのフェーズの exclusion・requires・context・carrier
│   ├── workflow/ndf.schema.json            # phase の enum を phases.json の id に。required から外す
│   ├── workflow/stages/*.json              # phase の値。クリーンアップは phase 無し。確定仕様化の工程の定義の inputs から worktree・branch を外す
│   ├── workflow/modes/*.json               # 3 つのモードで、確定仕様化をデプロイ → クリーンアップの後ろへ
│   ├── templates/plan-to-spec.json         # 確定仕様化の worktree を終わりに片付ける（作るのは plan-to-spec の Skill の手順）
│   ├── workflow/progress.json              # 事象 7 つ（row_held・row_entered・row_drift_reviewed・lane_held・lane_row_ended・idle_listed・idle_adjusted）、lane_added の書き手、row_started の gated
│   ├── limits/parallel-run.idle-reuse.json* # 一覧を使い回す秒（決定 24）
│   ├── limits/parallel-run.relist.json*    # 作り直しの待ちを知らせるまでの秒（I7）
│   ├── domains/env.json                    # NDF_LANES_RUN の行（決定 23）
│   ├── schemas/io/lanes.args.schema.json   # ndf lanes idle の引数
│   └── schemas/io/progress.args.schema.json # ndf progress next の --spec-paths・--drift-reviewed
├── docs/contracts/commands.md              # ndf lanes idle・status・wait、ndf progress next の結果と引数
├── docs/contracts/env.md                   # NDF_LANES_RUN（ndf check --write-spec が env.json から作る）
├── src/ndf/adapters/github.py              # GitHub.pages*（REST の一覧を _pages と同じ規則で外から読む）
├── src/ndf/progress/
│   ├── model.py                            # design_branch_issues*（設計ブランチの番号）
│   ├── definition.py                       # phases.json の読み込みと phase・requires の検査
│   ├── stages.py                           # StageDef.phase を Optional に、PhaseDef*・Snapshot.phases*
│   ├── run.py                              # decide（順序の候補）・Env.hold・Env.hold_all・Env.peek・_start・_drive・wait・report・--spec-paths・--drift-reviewed
│   ├── gate/answering.py                   # lane_env（hold・hold_all・peek・review_drift をレーンの関数につなぐ）
│   ├── lane/
│   │   ├── types.py                        # LaneRow の held_*・hold_base・phase・entered・implementing_seq・gated・drift・review・drift_reviewed・spec_paths、holding・implementing・design_phase・awaiting_review、HoldItem*・HoldResult*・Begin*・BaseRef*
│   │   ├── fold.py                         # row_held・row_entered・row_drift_reviewed と idle_* の畳み込み
│   │   ├── rules.py                        # phase_wait*・phase_of*・occupants*・spec_overlaps*・implementation_wait*・next_row・wakeable_lanes・_order_graph・_after_sources
│   │   ├── __init__.py                     # start_row（gated）・enter_phase*・hold_phases*・begin_implementation*・review_drift*・changed_paths*・drift*・end_row（lane_row_ended）
│   │   └── liveness.py                     # HELD（待ちの行を止まりとして知らせない）
│   └── plan/
│       ├── __init__.py                     # _row_item・_lane_items・_plan_metrics、add_lane の書き手と idle、complete_plan（一覧と作り直しを確かめる）
│       ├── idle.py*                        # refresh*・adjust*・current*・show*・order*・relist_pending*
│       ├── run.py                          # advance（NDF_LANES_RUN）・snapshot_of・assign_idle*（耐久ステップ）・NOTICE_FIELDS
│       ├── run_decide.py                   # Snapshot の released・idle・relist・free、_launches・_after_observe・decide・_assignable*・still_skipped*・Assign*
│       ├── wait_decide.py                  # NOTICE_KINDS
│       └── cli.py                          # ndf lanes idle・caller_actor*、row end の中止で確定仕様化の作業場所を片付ける
├── src/ndf/domains/worktree/spec.py*       # spec_leftovers*・spec_verdict*・remove_spec*（確定仕様化の作業場所の判定と削除）
└── tests/progress/                         # test_lane・test_plan・test_plan_run・test_plan_wait・test_run_hold*・test_plan_idle*
```

依存の向き:

- `run.py`（スプリントの進行）は `Env` のインターフェースだけを持ち、`lane` を import しない。`gate/answering.py` が `lane` と `run` をつなぐ。今の `Env.ended`（スプリントの終わりをレーンの行の終わりとして写す欄）を `lane_env` がレーンの関数へつないでいるのと同じ形である
- `plan/idle.py` は次の 6 つに依存する。`lane`（計画の読み書き）・`lane.machine`（空きの数）・`model`（設計ブランチの番号）・`ndf.core.issue_docs`（設計文書の番号）・`ndf.adapters.github`（作り直しの読み取り）・`ndf.adapters.git`（基のブランチの取得）。`ndf.progress` から `ndf.core.issue_docs` への import は、今も `progress/refactor_values.py`・`progress/units_invoke.py` にある向きである
- `plan/run.py` は、`plan/idle.py` の `current`・`relist_pending` を読み、`plan/__init__.add_lane` で書く
- 循環は無い

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `contracts/workflow/progress.json` | 変更 | 事象の定義に 7 つ足し（レーンの `row_held`・`row_entered`・`row_drift_reviewed`、計画の `lane_held`・`lane_row_ended`・`idle_listed`・`idle_adjusted`）、`lane_added` の書き手に `workflow` を、`row_started` の中身に `gated` を足す | — | — | — |
| `contracts/workflow/phases.json` | 新設 | 7 つのフェーズの排他の規則・順序・文脈の依存・担い手 | — | — | — |
| `contracts/workflow/ndf.schema.json`・`stages/*.json`・`modes/*.json`・`templates/plan-to-spec.json` | 変更 | `phase` の値と工程の並びを 7 つのフェーズに合わせる | `phases.json` | — | — |
| `contracts/limits/parallel-run.idle-reuse.json`・`parallel-run.relist.json` | 新設 | 一覧を使い回す秒と、作り直しの待ちを知らせるまでの秒 | — | — | — |
| `contracts/domains/env.json` | 変更 | 耐久ワークフローのマーカー `NDF_LANES_RUN` の行を足す | — | — | — |
| `src/ndf/progress/stages.py` | 変更 | フェーズの表の行と、`phase` を持たない工程を表す | — | `PhaseDef`（新設）・`StageDef`・`Snapshot` | — |
| `src/ndf/progress/definition.py` | 変更 | フェーズの表を読み、工程の定義の `phase` と突き合わせる | `stages` | — | `load_phases`（新設）・`_stage_def`（変更） |
| `src/ndf/progress/model.py` | 変更 | 設計ブランチの head から課題の番号を取り出す | — | — | `design_branch_issues`（新設） |
| `src/ndf/adapters/github.py` | 変更 | REST の一覧を、`_pages` と同じ規則（短いページが来るまで読み、`github.list-pages` ページを超えたら途中で切らずに止まる）で `GitHub` の外から読めるようにする | — | `GitHub` | `pages`（新設） |
| `src/ndf/progress/run.py` | 変更 | 順序を満たした工程を候補にし、フェーズの最初の工程の手前で `Env.hold` を呼び、`work`・`wait`・`next` のどれでも待ち・登録の求め・確認を返す | `stages` | `Env` | `Env.hold`・`Env.hold_all`・`Env.peek`（新設の欄）、`decide`・`_start`・`_drive`・`wait`・`report`・`_cmd_wait`・`_cmd_next`（変更）、`_phase_done`・`_entered`・`_hold_report`・`_register_report`・`_drift_report`（新設） |
| `src/ndf/progress/gate/answering.py` | 変更 | `Env` のインターフェースをレーンの関数につなぐ | `lane`・`run`・`ndf.adapters.git` | — | `lane_env`（変更） |
| `src/ndf/progress/lane/types.py` | 変更 | 行のフェーズへの出入りと待ちを持つ | — | `LaneRow`・`HoldItem`・`HoldResult`・`Begin`・`BaseRef` | 下の各節 |
| `src/ndf/progress/lane/fold.py` | 変更 | `row_held`・`row_entered`・`row_drift_reviewed` と `idle_*` を畳み込む | `types` | — | レーンの畳み込み（変更）、`fold_idle`（新設） |
| `src/ndf/progress/lane/rules.py` | 変更 | スプリントの行は `after` を見ずに始め、フェーズの排他を規則の表で判定し、I13 のグラフの辺を実装の開始で切り替える | `types` | — | `next_row`・`wakeable_lanes`・`_order_graph`・`_after_sources`（変更）、`phase_wait`・`phase_of`・`occupants`・`spec_overlaps`・`implementation_wait`（新設） |
| `src/ndf/progress/lane/__init__.py` | 変更 | フェーズに入るか待つかを計画の排他の中で書き、変わったファイルを求め、行の終わりを計画へ知らせる | `rules`・`model`・`ndf.adapters.git` | — | `enter_phase`・`hold_phases`・`begin_implementation`・`review_drift`・`changed_paths`・`drift`（新設）、`start_row`・`end_row`（変更） |
| `src/ndf/progress/lane/liveness.py` | 変更 | 待ちの行を記録だけで `held` と判定し、止まりとして知らせない | `types` | — | `judge`・`judge_lanes`（変更）、`HELD`（定数） |
| `src/ndf/progress/plan/idle.py` | 新設 | 一覧の作り直し・使い回し・調整・読み | `lane`・`machine`・`model`・`issue_docs`・`github`・`git` | — | `refresh`・`adjust`・`current`・`show`・`order`・`relist_pending` |
| `src/ndf/progress/plan/run.py` | 変更 | スナップショットに待ちの解けた行・一覧・作り直しの待ち・空きを載せ、割り当ての耐久ステップを持ち、起動の最初に `NDF_LANES_RUN` を置く | `idle`・`plan` | — | `advance`・`snapshot_of`（変更）、`assign_idle`（新設）、`NOTICE_FIELDS`・`NOTICE_REASONS`（変更） |
| `src/ndf/progress/plan/run_decide.py` | 変更 | 待ちの起動し直しの手と割り当ての手を足し、1 行に続きの手を 1 つに絞り、一覧と作り直しが残る間は完了にしない | — | `Snapshot`・`RunState`・`Complete`・`Assign`（新設） | `_launches`・`_after_observe`・`decide`（変更）、`_assignable`・`still_skipped`（新設） |
| `src/ndf/progress/plan/wait_decide.py` | 変更 | `lane_held`・`lane_row_ended` を知らせにする | — | — | `NOTICE_KINDS`（変更） |
| `src/ndf/progress/plan/__init__.py` | 変更 | 表示に `touches`・フェーズ・待ち・一覧を載せ、`add_lane` に書き手と `idle` を渡せるようにし、完了の条件に一覧と作り直しを足す | `lane`・`idle` | — | `_row_item`・`_lane_items`・`_plan_metrics`・`add_lane`・`complete_plan`（変更） |
| `src/ndf/progress/plan/cli.py` | 変更 | `ndf lanes idle refresh / set / show` と、呼び出し元の書き手の判別。`lanes row end --outcome cancelled`・`lanes row cancel` の後に確定仕様化の作業場所を片付ける | `idle`・`plan`・`ndf.domains.worktree.spec` | — | `_cmd_idle`・`caller_actor`（新設）、`_row_end`・`_row_cancel`（変更） |
| `src/ndf/domains/worktree/spec.py` | 新設 | 確定仕様化の worktree とブランチを、名前の規則で見つけ、(1)・(2) の判定で消す。テンプレートの後片付けと中止の経路が同じ判定を使う | `ndf.adapters.git`・`ndf.adapters.github` | — | `spec_leftovers`・`spec_verdict`・`remove_spec` |

## フェーズの表・順序・排他（`phases.json`・`definition`・`run`・`rules`・`lane`）

満たす決定: 決定 1・決定 16・決定 17・決定 18・決定 19・決定 20・決定 22、受け入れ条件 17・19・21、不変条件 I2・I14〜I17

### 契約の形

`contracts/workflow/phases.json`（新設）:

```json
{"phases": [
  {"id": "design", "name": "設計", "shared": "その課題の文書と設計 Pull Request", "exclusion": "none", "requires": [], "context": "none", "carrier": "lane"},
  {"id": "implement", "name": "実装", "shared": "コード（touches）・テストのスロット", "exclusion": "after_touches", "requires": ["design"], "context": "strong", "carrier": "lane"},
  {"id": "release", "name": "リリース", "shared": "リポジトリのバージョン", "exclusion": "organizer_batch", "requires": ["implement"], "context": "weak", "carrier": "organizer"},
  {"id": "spec", "name": "確定仕様化", "shared": "docs/specifications/ の該当ファイル", "exclusion": "registered_paths", "requires": ["implement"], "context": "medium", "carrier": "lane"},
  {"id": "verify", "name": "検証", "shared": "利用者の環境に入ったバージョン・本物のアカウント", "exclusion": "none", "requires": ["release"], "context": "weak", "carrier": "organizer"},
  {"id": "retrospective", "name": "振り返り", "shared": "Issue・Pull Request のコメントと新しい起票", "exclusion": "none", "requires": ["verify"], "context": "strong", "carrier": "lane"},
  {"id": "backlog", "name": "棚卸し", "shared": "Issue の本文・マイルストーン・着手の順位", "exclusion": "none", "requires": ["retrospective", "spec"], "context": "weak", "carrier": "organizer"}
]}
```

- 排他の規則（`exclusion`）は設計文書の決定 16 の 4 種類である。検証と棚卸しは `none` で、機械では排他を守らない（決定 21）
- `context`・`carrier` は #4050 の本文の「コンテキストの依存と担い手」の表と同じ値を持つ記録の値で、コードはこの値で分岐しない（決定 20）
- 検証と棚卸しの `carrier` は `organizer` でも、#4050 ではレーンの conductor が流す。値のとおりに流れるのはリリースだけである。リリースは今のまとめたリリース（行がリリースのリクエストを書き、オーガナイザーが 1 本にまとめる）のまま流れ、それが値 `organizer` に合っている。値を読んで流し方を決めるのではない。検証と棚卸しの `organizer` は、本文の表の「レーンから切り離してオーガナイザーが担ってよい」という性質を記録した値である。切り離して担う仕組み（#4211）は「やらない」として閉じたので、この値は振る舞いに使わない。値を読むのは `load_phases` の読み込みの検査と表示だけである（決定 20・決定 21）
- 検証と棚卸しの排他（検証は環境ごとに 1 本、棚卸しはリポジトリで 1 本ずつ）は、どの部品も守らない。今の main と同じく、別のレーンの行が同時に検証や棚卸しへ入ることがある（決定 21）

工程の定義の `phase` の付け替え（`contracts/workflow/stages/*.json`）:

| 工程の定義 | 今 | 直した後 |
| --- | --- | --- |
| `requirements`・`worktree`・`design`・`design-detail`・`plan-design`・`document-sources`・`document-rebuild`・`document-review` | `design` | `design`（変えない。`plan-design` は `standard`・`legacy-refactor` の工程「計画」。決定 22） |
| `plan` | `implement` | `implement`（変えない。`operation`・`documentation` の工程「計画」。決定 22） |
| `implement`・`refactor`・`code-review`・`quality-gates`・`pull-request` | `implement` | `implement`（変えない） |
| `cleanup` | `release` | 無し（キーを外す） |
| `deploy` | `release` | `release`（変えない） |
| `plan-to-spec` | `close` | `spec`。`inputs` から `worktree`・`branch` を外す |
| `layout-review`・`release-verification` | `close` | `verify` |
| `retrospective` | `close` | `retrospective` |
| `backlog` | `close` | `backlog` |

`contracts/workflow/ndf.schema.json` の `phase` は、`enum` を 7 つの `id` にし、`required` から外す。`description` は「工程が属するフェーズ（`phases.json` の `id`）。無い工程はフェーズの境にならない」にする。

工程の並び（`contracts/workflow/modes/*.json`）は、確定仕様化を持つ 3 つのモードで直す。クリーンアップはマージの直後（本番の承認を取るリポジトリではデプロイの直後で、今の位置のまま）に置き、確定仕様化をクリーンアップの後ろへ移す（決定 19。並びの表は設計文書の「フェーズの順序」。2026-11-30 に #4409 の決定 6 と合わせて直した）。

#### 確定仕様化の作業場所（`plan-to-spec.json`）

**確定仕様化用の worktree を作るのは、`plan-to-spec` の Skill の手順だけにする。** conductor はその手順のとおりに作業場所の用意（`ndf:worktree`）を打ち、基のブランチから worktree（ブランチ `spec/<課題の番号>-<主題>`）を作る。conductor が手順の外で別に作ることはない。テンプレートのプラン（`contracts/templates/plan-to-spec.json`）は、作られた worktree の中で動くので、自分では作れない。そのため、テンプレートは `worktree`・`branch` を今のとおり引数で受け、Skill の手順が作った worktree を渡される。

確定仕様化の作業場所は、確定仕様化の工程が自分で片付ける。工程のクリーンアップが確定仕様化より前に流れるようになるためである。テンプレートの最後のステップ（今はマージの後に終わる）に後片付けを足し、次の 3 つの終わり方のどれでも、worktree とローカルのブランチを消してから工程を終える。

| 終わり方 | 消し方 |
| --- | --- |
| (1) 確定仕様の Pull Request をマージした | リモートのブランチはマージで消える |
| (2) 書くことが無かった（`--spec-paths none` か差分が空） | Pull Request を作らずに消す |
| (3) 行が中止された | テンプレートは最後のステップまで進まないので、中止の経路で消す（下の「中止された行の作業場所」） |

再試行（`ndf progress retry` か落ちた後の打ち直し）では、同じ名前のブランチと worktree が残る。そのブランチがマージされていなければ再利用し、マージ済みなら消して基のブランチから作り直す。

マージ済みかは、Git の祖先関係（`git branch -d` の判定）に任せない。merge queue のスカッシュマージではブランチの先頭が基のブランチの祖先にならず、`-d` は毎回未マージと読んで止まるためである。消してよいかの判定は、終わり方ごとに次の 1 つにする。

- (1) では、`gh pr view <ブランチ> --json state,headRefOid` を 1 回読む。`state` が `MERGED` で、ローカルのブランチの先頭が `headRefOid` と同じときだけマージ済みとする（マージした Pull Request に無いローカルのコミットが無い）
- (2) では、ブランチに基のブランチに無いコミットが 1 つも無いことで決める。`git merge-base --is-ancestor <ブランチ> <ref>` が真（ブランチの先頭が基のブランチの追跡参照 `<ref>` の祖先）なら、書くことが無かったとする。GitHub を読まず、取得（`git fetch`）もしない

(2) は、作った時の基のコミットをどこにも記録しない。ブランチは `<ref>` の当時の先頭から作られ、`<ref>` は取得で前へ進むだけなので、コミットを足していないブランチの先頭は、いつ確かめても `<ref>` の祖先である。記録が無いので、再試行や後片付けのときに読む記録が失われて判定を誤ることもない。スカッシュマージで (1) に祖先関係を使えない理由は、ブランチ自身のコミットが基のブランチに別のコミットとして入ることにある。(2) はブランチ自身のコミットが無い場合だけを扱うので、この理由に当たらない。

テンプレートの今のステップ `changes-check`（`contracts/templates/parts/steps.json`。`work-start` が状態のディレクトリの `work-start` に記録した HEAD との差分を見る）は、Pull Request を作るかを決めるのに今のとおり使う。後片付けの (2) は、それとは別に上の祖先関係で確かめ直す。再利用したブランチに push していないコミットが残ったまま、worker がそれ以上変えなかった場合、`changes-check` は差分が無いと読む。それでも祖先関係は偽になるので、コミットを消さずに止まる。

マージ済みか (2) と決まったら、`git worktree remove`（`--force` 無し。未コミットの変更があれば止める）と `git branch -D` で消す。中身が基のブランチか Pull Request にあると確かめた後なので、`-D` で失うものは無い。

次のときは消さずに止めて理由を返す。Pull Request が開いたまま・閉じたがマージされていない・ローカルに先頭より新しいコミットがある・(2) の祖先関係が偽・worktree に未コミットの変更がある。

再試行の「マージ済みなら作り直す」も同じ判定を使う。GitHub の読み取りは、(1) の後片付けと再試行の判定で 1 回ずつである。中止の経路も、集めた worktree があるときだけ 1 回読む（下の「中止された行の作業場所」）。ほかの経路では増えない。

##### 中止された行の作業場所

**確定仕様化の途中で中止された行の worktree とブランチは、行を中止にするコマンドが、ブランチ名の規則で見つけて消す。** これまで、`ndf lanes` の中止（`lanes row cancel`・`lanes row end --outcome cancelled`）は計画の記録を書くだけで、worktree に触れていなかった。既存の片付け（`ndf worktree cleanup`。`domains/worktree/cleanup.py`）も、Pull Request の無いブランチを残す。そのため、中止の経路を足さないと、確定仕様化の worktree とブランチが残り続ける。

見つける手掛かりは、行の入力にある課題の番号（`row.input["issues"]`）とブランチ名の規則 `spec/<課題の番号>-` だけにする。worktree の場所とブランチ名を事象に書き足さない。worktree は Skill の手順が作り、その名前は計画の記録の外で決まるためである。この設計では、ブランチ名の規則 `spec/<課題の番号>-<主題>` を `plan-to-spec` の Skill の手順に書いて固定する（上の「確定仕様化の作業場所」と、節「手順書と契約」）。

この設計では、次のように消す。

1. 片付けるのは、行を中止にする 2 つのコマンド（`lanes row end --outcome cancelled`・`lanes row cancel`）である。実行中の行は、conductor が `ndf progress cancel` の後に `lanes row end --outcome cancelled` を打って終わる（`launch.cancel_commands`）。オーガナイザーの中止（`cancel_pending`）も、実行中の行はこの経路で終わる。`lanes row cancel` は行の状態を確かめずに中止を書くので、同じ片付けを打つ。プロセスの中で `cancel_row` を呼ぶ経路（設計承認ゲートの回答・行の移動）は、確定仕様化より前の行だけを扱うので、片付けを足さない
2. 計画の記録を書くトランザクションを抜けた後に、メインディレクトリの `git worktree list` から、ブランチが `spec/<行の課題の番号>-` で始まる worktree を集める（`spec_leftovers`）。排他の中では Git を読まない
3. 集めた worktree ごとに、上の (1)・(2) と同じ判定（`spec_verdict`）で消すかを決める。消してよければ、テンプレートの後片付けと同じく `git worktree remove`（`--force` 無し）と `git branch -D` で消す（`remove_spec`）。(2) の祖先関係を確かめる基のブランチの追跡参照 `<ref>` は、行の入力には無いので、中止のコマンドが実装のフェーズと同じ `BaseRef`（`Git.remote()` とブランチ戦略の設定から組む。`origin` を決め打ちしない）で決めて `remove_spec` へ渡す。`<ref>` が無いか `git merge-base --is-ancestor` が打てないときは、ブランチに基のブランチに無いコミットがあるとみなし（`ahead` を真にする）、(2) としては消さない。(1) の判定は Pull Request の `state` と `headRefOid` で決めるので、この扱いに左右されない
4. 判定が「止める」になったもの（開いた Pull Request・マージされずに閉じた Pull Request・push していないコミット・未コミットの変更）は消さない。理由を結果の `items` に載せ、中止そのものは成功にする。中身が基のブランチにも Pull Request にも無いブランチを消すかは人が決める

GitHub は、集めた worktree が 1 つ以上あるときだけ読む。集めたブランチの Pull Request の `state`・`headRefOid` を、まとめて 1 回で読む。集めたものが無ければ、`git worktree list` の 1 回だけで終わる。中止は確定仕様化を流していない行でも打つので、ふだんの中止で GitHub の読み取りは増えない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `PhaseDef` | `stages.py` | 新設 | `@dataclass(frozen=True) (id: str, name: str, exclusion: str, requires: tuple[str, ...], context: str, carrier: str)` | フェーズの表の 1 行 |
| `StageDef.phase` | `stages.py` | 変更 | `Optional[str]` | クリーンアップは None |
| `Snapshot.phases` | `stages.py` | 新設（欄） | `Optional[dict[str, PhaseDef]]` | `ndf progress new` が作るスナップショットに、そのときの `phases.json` のコピーを入れる（`snapshot_dict`・`snapshot_from` が読み書きする）。無いスナップショットは旧形式で、下の「旧形式のスプリント」で流す |
| `load_phases` | `definition.py` | 新設 | `() -> dict[str, PhaseDef]` | `phases.json` を読み、`requires` が表の `id` だけを指し輪を作らない（`graphlib.TopologicalSorter`）ことを確かめる。違えば定義の読み込みの誤りとして断る |
| `_stage_def` | `definition.py` | 変更 | 変えない | `phase=meta.get("phase")`。`ndf progress new` が新しいスナップショットを作るとき、値が表に無ければ定義の誤り（I16）。保存済みの旧形式のスナップショットを読むときは突き合わせない |
| `decide` | `run.py` | 変更 | `(v: View) -> Move` | 下の「`decide` の手順」。`Move` に `candidates`（`START` の候補の工程の並び）を足す。`v.snap.phases` が None（旧形式）なら今の `decide`（定義の並びで最初の終わっていない工程）をそのまま使う |
| `_phase_done` | `run.py` | 新設 | `(v: View, phase: str) -> bool` | そのフェーズの工程がすべて終わった（完了か無効）か。モードに工程の無いフェーズは真 |
| `_entered` | `run.py` | 新設 | `(v: View, s: StageDef) -> bool` | 行がそのフェーズの工程を 1 つでも始めたか（スプリントの記録で読み、計画の記録を読まない） |
| `_start` | `run.py` | 変更 | 変えない | 候補を順に見る。`phase` を持ち `_entered` が偽の工程なら `Env.hold(conn, sprint, stage, phase, paths)` を呼ぶ（`paths` は `--spec-paths` の値。無ければ None）。同じフェーズの 2 つ目以降の工程とクリーンアップは `Env.hold` を呼ばずに始める。結果の分岐は節「工程を始めるインターフェース」の「処理の手順」の表の 1 つで、フェーズに依らない。全候補が `held` なら、得た `HoldItem` の並びで `Env.hold_all` を呼んで待ちを書く。`register` を返した候補が 1 つでもあれば、待ちを書かずに全候補の後で `register` を返す（登録の無い確定仕様化を待ちとして書かない）。`run.py` は `lane` を import せず、`Env` のインターフェースだけを呼ぶ |
| `Env.hold` | `run.py` | 新設の欄 | `Callable[[Any, str, StageDef, str, Optional[list[str]]], Optional[HoldResult]]`（接続・スプリント・工程・フェーズ・登録。既定は常に None） | フェーズの最初の工程を始める手前で呼ぶ唯一のインターフェース（実装のフェーズも同じ）。None は計画の外で、工程をそのまま始める |
| `Env.hold_all` | `run.py` | 新設の欄 | `Callable[[Any, str, list[HoldItem]], HoldResult]` | 候補の全部が待つときだけ呼ぶ。レーンでは `lane.hold_phases`。計画の外では呼ばれない（`hold` が None を返すので待ちが起きない） |
| `spec_leftovers` | `domains/worktree/spec.py` | 新設 | `(main: Git, issues: Iterable[int]) -> list[repo.Worktree]` | メインディレクトリの `git worktree list` から、ブランチが `spec/<番号>-`（`issues` のどれか）で始まる worktree を集める。番号は前方一致で `-` まで見る（`spec/40-` は `spec/4050-` に当たらない） |
| `spec_verdict` | `domains/worktree/spec.py` | 新設 | `(ahead: bool, dirty: bool, pull: Optional[tuple[str, str]], local_head: str) -> str` | 節「確定仕様化の作業場所」の (1)・(2) の判定。`remove` か止める理由の 1 語を返す純粋な関数。`ahead` は `git merge-base --is-ancestor <ブランチ> <ref>` が偽か。`pull` は Pull Request の `state` と `headRefOid` で、無ければ None。テンプレートの後片付け・再試行の判定・中止の経路がこれだけを使う |
| `remove_spec` | `domains/worktree/spec.py` | 新設 | `(main: Git, items: list[repo.Worktree], hub: cleanup.PullReader, ref: str) -> list[cleanup.Outcome]` | `ref` は基のブランチの追跡参照（`BaseRef.ref`）で、`ahead` を `git merge-base --is-ancestor <ブランチ> <ref>` で読むのに使う（取得はしない。打てなければ `ahead` を真とする）。集めた worktree の事実を読み、`spec_verdict` が `remove` のものだけを、既存の `removal`（テスト環境を閉じ、無視したファイルを退避してから `git worktree remove`。`--force` 無し）と `git branch -D` で消す。`items` が空なら GitHub を読まない。止めたものは理由を `Outcome.note` に載せる |
| `_row_end`・`_row_cancel` | `plan/cli.py` | 変更 | 変えない | `_row_end` は `--outcome cancelled` のとき、`_row_cancel` はいつも、計画の記録を書いたトランザクションを抜けた後に `remove_spec(main, spec_leftovers(main, row.input["issues"]), hub, base.ref)` を呼び（`base` は `lane_env` と同じく `Git.remote()` とブランチ戦略の設定から組む `BaseRef`。集めたものが無ければ組まない）、結果を `items` に載せる。消せなかったものがあっても中止は `ok` のまま |
| `HoldResult` | `lane/types.py` | 新設（型） | `enter`・`held: Optional[HoldItem]`・`register: bool`・`review: bool`・`drift: Optional[list[str]]`・`ended: Optional[str]`・`retry: Optional[str]` のどれか 1 つを持つ | `enter` は `row_entered` を書いた（実装なら `drift` を持つ）、`held` は待つ先（書いていない）、`register` は確定仕様化の登録が無い、`review` は変わったファイルの確認待ち、`ended` は行の状態、`retry` は `hold_all` が確かめ直すと待つ先が空いた工程 |
| `HoldItem` | `lane/types.py` | 新設（型） | `(stage, phase, waiting: list[str], paths: Optional[list[str]], ref, base_sha)` | 待ちを書く前の 1 候補。`ref`・`base_sha` は実装のフェーズの分岐で `begin_implementation` の手順 2 が排他の外で読んだ値（ほかのフェーズは None） |
| `lane_env` | `gate/answering.py` | 変更 | 変えない | `hold` に `lane.enter_phase`、`hold_all` に `lane.hold_phases`、`peek` に行を DB だけで読む関数、`--drift-reviewed` に `lane.review_drift` をつなぐ。実装のフェーズの Git の部品（`BaseRef` を組む関数と `Git` を作る関数）は、呼ばずに `enter_phase` へ渡す |
| `phase_of` | `lane/rules.py` | 新設 | `(row: LaneRow) -> Optional[str]` | 行が占めるフェーズ。実行中で、最後の `row_entered` が最後の `row_held` より新しければその `phase`、そうでなければ None（I14）。確定仕様化を終えた行は、次のフェーズの `row_entered` か行の終わりで占めなくなる |
| `occupants` | `lane/rules.py` | 新設 | `(view, lanes, lane: str, phase: str) -> list[str]` | 同じリポジトリ（`_same_repo`）の別のレーンの実行中の行のうち `phase_of` が `phase` の行を `<レーン>/<行>` で返す。開発ループの行（`kind: loop`）は数えない。使うのは `spec_overlaps` だけ |
| `spec_overlaps` | `lane/rules.py` | 新設 | `(view, lanes, lane: str, paths: list[str]) -> list[str]` | `occupants(…, "spec")` のうち、その行の `spec_paths` と `touch_hit` で重なる行。`paths` が空なら空 |
| `phase_wait` | `lane/rules.py` | 新設 | `(view, lanes, lane: str, row: LaneRow, phase: str, paths: Optional[list[str]]) -> list[str]` | 規則 → 判定の表（`{"none": 空, "organizer_batch": 空, "after_touches": implementation_wait, "registered_paths": spec_overlaps}`）を引いて待つ先を返す。起動し直しの判定（`snapshot_of` の `released`）・表示（`status` の `held.waiting`）・生死の判定（`judge` の `HELD`）は、どれも `LaneRow.holding` が真の行について、`held_phase` の各フェーズの `phase_wait` を、確定仕様化の登録は保存済みの `held_paths` で求める。どれか 1 つのフェーズの待つ先が空なら解けたと読む |
| `enter_phase` | `lane/__init__.py` | 新設 | `(conn, sprint_id: str, stage: str, phase: str, paths: Optional[list[str]], base, git) -> HoldResult` | 下の「`enter_phase` の手順」。入るときだけ書き、待つときは書かずに `HoldItem` を返す |
| `hold_phases` | `lane/__init__.py` | 新設 | `(conn, sprint_id: str, items: list[HoldItem]) -> HoldResult` | 下の「`hold_phases` の手順」。候補の全部が待つときに、計画の排他の中で確かめ直してから待ちを 1 件だけ書く |
| `LaneRow` の欄 | `lane/types.py` | 変更 | `phase: Optional[str]`・`entered: dict[str, int]`・`entered_seq: int`・`spec_paths: tuple[str, ...]`・`held_seq: int`・`held_at: Optional[str]`・`held: Optional[dict]`・`held_phase: tuple[str, ...]`・`held_paths: Optional[tuple[str, ...]]` | `held_*` は最後の `row_held` の番号・時刻・中身・`phase`（並びにそろえる）・`paths`。`implementing_seq` は `entered.get("implement", 0)` と同じ値を持つ |
| `LaneRow.holding` | `lane/types.py` | 新設 | `@property -> bool` | 待ちが解けていない行。`state == RUNNING and held_seq > 0` で、`held_phase` のどのフェーズも `entered.get(フェーズ, 0) < held_seq`（待った後に入っていない）。行全体で使う唯一の定義で、`snapshot_of`・`status`・`judge`・`hold_phases` の重複防止がどれもこれを読む。実装の後に確定仕様化を待つ行も真になる |

### `decide` の手順

`v.snap.phases` がある（新しい形式の）スナップショットでは、次の順で 1 手を決める。行の中で同時に動く工程は 1 つのままにする（I17）。

1. 行全体が終わっていれば `DONE`
2. 定義の並びを先頭から歩く。終わった（完了・無効）工程は飛ばす。失敗した工程に着けば `FAILED`、動いている工程（承認ゲートの回答の待ち・作業の待ちを含む）に着けば今の `_running_move` の手を返し、歩みを止める。承認ゲートの回答を待つ間は、今のとおり別の工程を始めない（決定 17・決定 21）
3. 未着手の工程は、その `phase` の `requires` がすべて `_phase_done` で、同じフェーズの定義の並びで前の工程が終わっていれば候補に足し、そうでなければ候補に足さない。どちらでも歩みを続ける
4. `phase` の無い工程（クリーンアップ）が未着手なら、候補に足してそこで歩みを止める。クリーンアップが終わるまで、後ろのデプロイ・確定仕様化は候補に入らない
5. 候補があれば `START`（`candidates` に並べる）。`_start` が前から順に `Env.hold` で確かめるので、後ろの候補は前の候補が待つときだけ始まる
6. 全部の工程が終わっていれば `COMPLETE`

2 の歩みは候補より先に動いている工程を返す。そのため、確定仕様化が登録の重なりで待つ間に検証を始めた行では、検証が動いている間は検証が返り、確定仕様化は候補に戻らない。

### 旧形式のスプリント

スプリントの定義は作成時のスナップショットに残り、再開はそれを読む。#4050 の前に作ったスナップショットは `phases` を持たず、工程の `phase` に `close` が残り、確定仕様化がクリーンアップより前で実装の worktree を入力に取る。旧形式は移行せず、そのまま流す。

- `decide` は `phases` が None なら今の `decide` を返し、`requires` を引かない。`_start` は `Env.hold` を呼ばない（旧形式の行は計画の外と同じくフェーズの排他を持たず、今のとおり動く）
- 工程の並びと入力は書き換えない。旧形式の確定仕様化はクリーンアップより前にあり、実装の worktree が残っている間に流れる
- 旧形式の行は `row_entered` を持たないので、確定仕様化を流していても確定仕様化を占めない。そのため、新しい形式の行は、旧形式の行と確定仕様のファイルが重なっても待たずに確定仕様化に入る。重なりは、後からマージする側の Pull Request で基のブランチとの衝突として現れる。更新の前に始めた実行中の行を同じく占めないと読む扱いは、設計文書の決定 16 の代償にある。実装の待ちも持たない（#4050 の前の振る舞いのまま）
- `phase` の値が表に無いこと（`close`）は、旧形式のスナップショットでは定義の誤りにしない（I16 の検査は `ndf progress new` が新しいスナップショットを作るときだけ行う）

### `enter_phase` の手順

1. `phase` が `implement` なら、計画の排他を取らずに `begin_implementation` へ委譲し、その結果を `HoldResult` に移して返す。Git の取得と差分（`begin_implementation` の手順 2）は排他の外で走る。行の再検証と開始の記録は、`begin_implementation` の手順 3〜5 が自分で `lock_plan` を取って行う（リモートの取得の間に計画のほかの書き込みを止めない）
2. ほかのフェーズは、計画の排他（`lock_plan`）を取り、行が `running` かを確かめる（違えば書かずに `HoldResult(ended=…)`）。以下の 3〜5 はこの排他の中で行う
3. `phase` が `spec` なら、登録を次の順で決める。どちらも無ければ書かずに `HoldResult(register=True)` を返す
   - (i) 引数の `paths`（`--spec-paths`）
   - (ii) 行が `holding` で `held_phase` に `spec` を含めば、保存済みの `held_paths`

   待ちから起動し直した `next`（`--spec-paths` を持たない）は (ii) で最初の登録を引き継ぐ。打ち直しで `--spec-paths` が保存済みの登録と違えば、引数を採る（新しい登録で待つ先を求め直す）
4. `phase_wait` が空なら `row_entered`（`phase`・`stage`・`spec` なら 3 で決めた `paths`）を書いて `HoldResult(enter=True)`
5. 空でなければ、何も書かずに `HoldResult(held=HoldItem(…))` を返す。待ちの記録と知らせは、候補の全部が待つと決まったときに `hold_phases` だけが書く（確定仕様化が重なっても次の検証に進める行に、`row_held`・`lane_held` を残さない）

`none`・`organizer_batch` のフェーズは 4 だけを通る（排他は取るが待たない。`row_entered` は表示と占有の終わりのために書く）。

### `hold_phases` の手順

1. トランザクションを始め、`lock_plan` を取り、行が `running` かを確かめる（違えば書かずに `HoldResult(ended=…)`）
2. 受けた候補（`HoldItem`）のそれぞれについて、最新の計画で待つ先（`phase_wait` の結果）を求め直す。確定仕様化の登録は `HoldItem.paths` を使う
   - 待つ先が空になった候補があれば、`row_held` を書かずに `HoldResult(retry=<その工程>)` を返す。`enter_phase` が待つ先を求めた後に、先の行が終わるなどして待つ理由が無くなった候補である。ここで待ちとして書くと、今すぐ入れる行がいったん応答を終え、耐久ワークフローの次の読み直しで起動し直される（起動が 1 回増え、最大 60 秒遅れる）。そのため、待ちではなく入り直し（`retry`）にする
   - `_start` はその工程の `Env.hold` を 1 回だけ呼び直す。呼び直しても待ちに戻った（その間に別の書き込みがまた待つ先を作った）ときは、今打っている `next` は `row_held` を書かずに待ちの結果を返して終わる。次に `next` が打たれたときに、候補をもう一度突き合わせ直す
3. 次の 3 つをすべて満たせば、書かずに今の待ちを返す（I2）
   - 行が `holding` である
   - `held_phase` が、受けたフェーズの並びと同じ
   - 確定仕様化を含むときは、`held_paths` も受けた登録と同じ

   登録が違えば（待つ間に `--spec-paths` で登録を直した）4 で新しい `row_held` を書く
4. そうでなければ、`row_held` と計画の `lane_held` を同じトランザクションで書いて `HoldResult(held=…)`。`row_held` の中身は次のとおりである

   | キー | 中身 |
   | --- | --- |
   | `phase` | フェーズの並び |
   | `waiting` | フェーズごとの待つ先 |
   | `stage` | 工程の並び |
   | `paths` | 確定仕様化を含むときの登録 |
   | `base`・`ref`・`base_sha` | 実装のとき |

`hold_phases` は `Env.hold` と同じく `store.run_lock`（スプリントごと）の中で呼ぶ。

### 異常系の処理

| 起きたこと | 扱い |
| --- | --- |
| `phases.json` の `requires` が輪を作るか、表に無い `id` を指す | 定義の読み込みで断る（`ndf progress new` が始まらない） |
| 工程の定義の `phase` が表に無い | 同上（新しいスナップショットだけ。旧形式は「旧形式のスプリント」） |
| `--spec-paths` が確定仕様化の境でない `next` に付いた | 引数の誤り（`precondition`）で止める |
| 登録した行の確定仕様化が途中で落ちた | 行は `spec` を占めたまま。打ち直しの `next` は同じ工程を続け、登録し直さない。行が中止されれば占有は消える |
| 確定仕様化を終えた行が、次のフェーズに入る前に応答を終えた | 次の `next` で次のフェーズの `row_entered` を書くか行が終わるまで、確定仕様化を占める。同じ登録を待つ行は、そのときの読み直しで起動し直される |

### 既存の部品の再利用

確かめたのは main の `2d4ab4ebe`（2026-11-29）である。この節の後の表も同じ。

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `load_phases` | 工程の定義を読む `contracts.load_json`（`definition.py` の `_stage_docs` が使う）と、輪の検査の `graphlib.TopologicalSorter(...).prepare()`（`rules._after_errors` が使う） | `grep -n 'load_json\|contracts_dir' src/ndf/progress/definition.py`・`grep -rn 'TopologicalSorter' src/ndf` | 使う。読み込みも輪の検査も、今の 2 か所と同じ部品で書く |
| `PhaseDef`・`HoldResult`・`HoldItem` | `stages.py`・`lane/types.py` の今の型 | `grep -n '@dataclass' src/ndf/progress/stages.py src/ndf/progress/lane/types.py` | 同じ中身の型は無い。今の型と同じく `@dataclass(frozen=True)` で足す |
| `_phase_done`・`_entered` | `run.decide` が工程の状態を読む `View.rows` と `model.is_terminal` | `grep -n '^def ' src/ndf/progress/run.py`・`decide` の本文を読んだ | フェーズで工程を束ねて読む関数は無い。工程ごとの状態は `decide` と同じ `v.rows` と `model.is_terminal` で読む |
| `Env.hold`・`Env.hold_all` | `Env.ended`（`lane_env` がレーンの関数へつなぐ欄。既定は何もしない） | `grep -n 'class Env' -A14 src/ndf/progress/run.py` | 使う。`ended` と同じ形の欄（既定は None を返す）として足す |
| `phase_of`・`occupants` | `rules._live_lanes`・`_same_repo`・`_rows_of` | `grep -n '^def ' src/ndf/progress/lane/rules.py` | 使う。同じリポジトリかは `_same_repo` で、レーンの行は `_rows_of` で読む |
| `spec_overlaps` | `rules.touch_hit`（`touches` の重なりの判定） | 同上 | 使う。確定仕様の登録の重なりも `touches` と同じ規則で比べる |
| `phase_wait` | 規則から判定の関数を引く表 | `grep -rn 'exclusion\|phase_wait' src/ndf`（0 件） | 該当する部品は無い。判定の関数は、それぞれ `implementation_wait`・`spec_overlaps` を引く |
| `enter_phase`・`hold_phases` | `lane.lock_plan`・`checked_write`・`sprint_row`、計画へ書く `plan._append` | `grep -n '^def ' src/ndf/progress/lane/__init__.py src/ndf/progress/plan/__init__.py` | 使う。排他は `lock_plan`、行の事象は `checked_write`、行の引き当ては `sprint_row` で行う |
| `LaneRow.holding` | `LaneRow` の今の性質（`live`・`active`・`awaiting_next`） | `grep -n '@property' src/ndf/progress/lane/types.py` | 待ちの番号を比べる性質は無い。今の性質と同じ `@property` で足す |

### 単体テストの観点

- `load_phases`: 値が次の 3 つと同じ。輪を作る表・表に無い `id` を指す表で断る
  - 7 つの `id` と `requires` が、#4050 の本文の「フェーズの順序」の図
  - `exclusion` が、設計文書の「7 つのフェーズと排他」の表
  - `context`・`carrier` が、本文の「コンテキストの依存と担い手」の表
- `decide`: `standard` の行で、デプロイがリリース承認ゲートの回答を待つ間は、確定仕様化を候補に入れずに `GATE` を返す。回答の消費の後にデプロイが終わると、確定仕様化が候補に入る。振り返りは検証の前に候補に入らない。棚卸しは振り返りと確定仕様化の両方が終わるまで候補に入らない。`light` の棚卸しは確定仕様化が無くても候補に入る。クリーンアップはデプロイの直後に候補に入り、クリーンアップが終わるまで確定仕様化は候補に入らない。確定仕様化が待つ間に検証を始めた行は、検証が動いている間は検証を返す
- 旧形式のスプリント: 対象は、`phases` を持たず `close` の工程を持つスナップショットの進行中のスプリント（確定仕様化 → デプロイ → クリーンアップの並び）である。再開すると、今の並びのまま最後まで進み、`Env.hold` が 0 回呼ばれる。確定仕様化は実装の worktree を消される前に流れる。`requires` を引いて落ちない
- `phase_of`・`occupants`: `row_held` を後に持つ行は占めない。確定仕様化の後に検証の `row_entered` を書いた行は確定仕様化を占めない。別のリポジトリのレーンと開発ループの行を数えない
- `spec_overlaps`: 別のファイルの登録は重ならず、glob（`docs/specifications/*.md`）と具体のパスは重なる。空の登録（`none`）は重ならない
- `enter_phase`・`hold_phases`: `register` は記録を書かない。候補を調べる `enter_phase` は待ちを書かず、確定仕様化が重なって検証に入れる行は `row_held`・`lane_held` を 1 件も書かない。全候補が待つときだけ 1 件書き、打ち直しても増えない。`hold_phases` の確かめ直しで待つ先が空いた工程は書かずに入り直す。`--spec-paths` で登録して待った行を、`--spec-paths` 無しの `next` で起動し直すと、保存済みの登録で入り、`register` を返さない。待つ間に `--spec-paths` で登録を `a.md` から `b.md` に直すと、新しい `row_held`（`paths: [b.md]`）が書かれる。その行は、`a.md` を占めていた行が出ても起動し直さない。`b.md` を占めていた行が出たときに起動し直して `b.md` で入る（フェーズの並びだけで重複を判定すると古い登録で入って落ちる）。実装のフェーズの分岐の `enter_phase` は外側で `lock_plan` を取らない（`Git.fetch_branch` を差し替えて止めた間に、別の接続の `lanes set` が待たずに通る）
- `holding`: 実装を始めた後に確定仕様化を待つ行が `holding` である。重なりが解けると `snapshot_of` の `released` に載り、`status` が `held` を出し、`judge` が `HELD` を返す。確定仕様化に入ると 3 つとも外れる
- 確定仕様化の作業場所: 確定仕様の Pull Request をマージした後・書くことが無かった後のどちらでも、`spec/<番号>-<主題>` の worktree とローカルのブランチが残らない。スカッシュマージ（基のブランチに別のコミットとして入り、ブランチの先頭が基の祖先でない）の後も消える。差し替えた `gh pr view` が `MERGED` と同じ `headRefOid` を返せば、止まらずに消える（`git branch -d` に任せると未マージと読んで止まり落ちる）。`MERGED` でもローカルに Pull Request に無いコミットがあれば消さずに止まる。落ちた後の打ち直しは残ったマージ前のブランチを再利用し、スカッシュマージ済みのブランチは作り直す。push していないコミットを持つブランチを再利用し、worker が何も変えなかったとする。その場合は、`changes-check` が差分無しと読んでも消さずに止まる（差分だけで (2) と決めるとコミットを消して落ちる）
- 中止された行の作業場所: 確定仕様化の途中（worktree を作った後、Pull Request を作る前）で `lanes row end --outcome cancelled` か `lanes row cancel` を打つと、コミットを足していない `spec/<番号>-<主題>` の worktree とローカルのブランチが残らない。マージ済みの Pull Request のブランチ（スカッシュマージを含む）も消える。push していないコミット・開いた Pull Request・未コミットの変更があるものは消さず、理由が `items` に載り、中止は `ok` で終わる（中止の経路を足さないと、どれも残り続けて落ちる）。別の行の課題の番号のブランチ（`spec/40-` に対する `spec/4050-…`）は消さない。確定仕様化の worktree が無い行の中止では、差し替えた GitHub の読み手が 1 回も呼ばれない

## 実装の待ちの判定と記録（`rules`・`lane`）

満たす決定: 決定 2・決定 3・決定 5・決定 6・決定 8・決定 14、受け入れ条件 1・2・5・6、不変条件 I1・I5・I9

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `implementation_wait` | `lane/rules.py` | 新設 | `(view: PlanView, lanes: Lanes, lane: str) -> list[str]` | レーンの `after` のうち `after_met` が偽の値を、計画の並びの順で返す。レーンが `idle` を持ち `touches` が空なら、末尾にマーカー `TOUCHES_UNSET` を足す |
| `next_row` | `lane/rules.py` | 変更 | 変えない | 行の入力が `kind: sprint` なら `waiting_after` を常に空にする。`loop` は今のとおり |
| `wakeable_lanes` | `lane/rules.py` | 変更 | `(view, lanes, free: Optional[int]) -> list[tuple[str, str]]` | 始めてよいレーンを、`after` の起点が先に来る順（`after` の辺のトポロジカル順。同じ順位は計画の並び）で返す。待つ行は席を返さない（決定 15）ので、`after` の起点に未着手の行が残るスプリントの行（始めると設計の後に実装の待ちでスロットを使い続ける行）は、`free` が 2 以上のときだけ返す（起点が始めるスロットを 1 つ残す）。`free` が None（数えない呼び手。`ndf lanes status`）なら空きで絞らない。例: 上限 1・計画の並び B、A・`B.after=[A]` では A を先に始め、B は A の行が始まった後か空きが 2 になった読み直しで始める |
| `_order_graph` | `lane/rules.py` | 変更 | 変えない | スプリントの行のレーンでは、レーン全体を指す `after` の辺を行ごとに引く。起点の末尾から（`_after_sources(ref, lanes, ended=False)`）引くのは、`LaneRow.design_phase` が真の行（未着手の行と、`gated` を持ちまだ実装の開始を記録していない実行中の行）だけである。それ以外の行（実装の開始を記録した行・終わった行・`gated` を持たない更新の前の実行中の行）へは、起点の終わった行からだけ（`ended=True`）引く。終わった行へ実行中の行から辺を引かないので、終わった行を経由して実行中の 2 行に後付けの前後ができない。更新の前の行を実装中と読むのは安全側で、辺が減るぶん I13 は断る側へ倒れる。開発ループの行のレーンは今のとおり行の状態で読み、最初の未着手の行へだけ起点の末尾から、始まった行と終わった行へは起点の終わった行から引く（決定 14） |
| `_after_sources` | `lane/rules.py` | 変更 | `(ref: str, lanes: Lanes, ended: bool) -> list[tuple[str, str]]` | `after` の 1 つが指す起点の行。`ended` が真なら、起点のうち終わった（完了か中止の）行だけを採る。偽なら今のとおりレーンの末尾の行か指した行。今の `started`（未着手でない行を採る）をやめる（決定 14） |
| `begin_implementation` | `lane/__init__.py` | 新設 | `(conn, sprint_id: str, stage: str, base: Callable[[], BaseRef], git: Callable[[], Git]) -> Begin` | 下の「手順」で、待つ先か実装の開始のどちらかを、計画の排他の中で決める。開始なら書き、待ちなら書かずに `HoldItem` を返す（待ちは `hold_phases` が書く）。`base`・`git` は Git が要ると決まったときだけ呼ぶ（`Git.remote()` も `git worktree list` もそれまで打たない） |
| `review_drift` | `lane/__init__.py` | 新設 | `(conn, sprint_id: str, reason: str) -> None` | 実装の開始を記録済みで、`review` が真の行に `row_drift_reviewed` を書く。記録が無い・`review` が偽・既に書いた行は書かない |
| `changed_paths` | `lane/__init__.py` | 新設 | `(git: Git, base_sha: str, head_sha: str) -> Optional[list[str]]` | 計画の排他の外で `git diff --name-only <base_sha>..<head_sha>` を 1 回打ち、変わったパスを返す。読めなければ None |
| `drift` | `lane/__init__.py` | 新設 | `(paths: Optional[Sequence[str]], touches: Sequence[str]) -> Optional[list[str]]` | 計画の排他の中で、`changed_paths` の結果のうち最新の `touches` のどれかと `touch_hit` で当たるものを昇順で返す。`paths` が None なら None。Git を読まない |
| `start_row` | `lane/__init__.py` | 変更 | 変えない | `row_started` の中身に `gated: true` を足す（この設計を入れたバージョンへ NDF を更新する前に始めた実行中の行と見分ける） |
| `end_row` | `lane/__init__.py` | 変更 | 変えない | `row_ended` と同じトランザクションで、計画に `lane_row_ended`（`lane`・`row`・`outcome`）を書く |
| `LaneRow.implementing` | `lane/types.py` | 新設 | `@property -> bool` | `implementing_seq > 0` |
| `LaneRow.gated` | `lane/types.py` | 新設（欄） | `bool` | 行の `row_started` の中身の `gated`。無い行（更新の前に始めた行）は偽 |
| `LaneRow.design_phase` | `lane/types.py` | 新設 | `@property -> bool` | `state == PENDING`、または `state == RUNNING and gated and not implementing`。I13 のグラフで起点の末尾から辺を引く行はこれだけ |
| `LaneRow.awaiting_review` | `lane/types.py` | 新設 | `@property -> bool` | `implementing and review and not drift_reviewed`。確認待ちの判定はこの 1 か所に置き、`begin_implementation` の手順 1・`peek` はどちらもここを読む（`drift` の空・null で分けない） |
| `LaneRow.hold_base` | `lane/types.py` | 新設（欄） | `Optional[tuple[str, str]]` | 行の最初の `implement` の `row_held` の（`ref`・`base_sha`）。後の `row_held` で上書きしない。変わったファイルの基準はこれだけ |
| `LaneRow.drift`・`review`・`drift_reviewed` | `lane/types.py` | 新設（欄） | `Optional[list[str]]`・`bool`・`bool` | `row_entered`（`implement`）の `drift`・`review` と、`row_drift_reviewed` の有無 |

`BaseRef` は（`remote`・`branch`・`ref`（`<remote>/<branch>`））である。呼び手（`lane_env`）が、`Git.remote()` とブランチ戦略の設定から組む関数として渡す。`begin_implementation` は、Git を読むと決めたときだけそれを呼ぶ。`origin` を決め打ちしない。

`begin_implementation` の手順:

1. 計画の排他の外で、行とレーンを DB から読む（`sprint_row`）。属さなければ `Begin(outside=True)`（計画の外のスプリント。何も書かない）。行が `running` でなければ、Git を読まずに `Begin(ended=<行の状態>)` を返す。行が既に `implementing` なら、書かずに今の記録を返す（`awaiting_review` なら確認待ち）
2. 同じ読み取りで `implementation_wait` を求め（DB だけ）、次の 4 つに分ける。Git を読むのは (c)・(d) だけである
   - (a) `holding` で待つ先が残る: Git を読まずに今の待ちを返す（書かない）
   - (b) `holding` でなく、待つ先も無い: Git を読まずに 3 へ進む（`after` がすべて満たされた行も、初回の `next` で取得しない）
   - (c) `holding` でなく、待つ先がある: `base()`・`git()` を呼ぶ。`Git.fetch_branch(<remote>, <branch>)` を 1 回打ってから、`git rev-parse <ref>` で `base_sha` を読む。`Git.fetch_branch` は、宛先を明示した refspec `+refs/heads/<branch>:refs/remotes/<remote>/<branch>` の取得である。clone の fetch refspec が対象のブランチを追跡しなくても、`<ref>` が更新される（`git fetch <remote> <branch>` だけでは `FETCH_HEAD` しか更新されないことがある）
   - (d) `holding` で待つ先が無い（待ちが解けた）: `base()`・`git()` を呼ぶ。(c) と同じ取得と `git rev-parse <ref>` で今のコミットを読み、`changed_paths(git, hold_base.base_sha, 今のコミット)` で変わったパスを読む
3. トランザクションを始め、`lock_plan` を取り、最新の計画とレーンを読み直す。行が `running` でなければ（2 の取得の間にオーガナイザーが中止した・行が終わった）、何も書かずに `Begin(ended=<行の状態>)` を返す。`running` なら `implementation_wait` を求め直す。排他の中では Git を読まない
4. 空でなければ: 行が `holding` なら書かずに今の待ちを返す（I2）。(c) の行は、2 の `ref`・`base_sha` を持つ `HoldItem` を返す（書かない。`_start` が全候補の待ちとして `hold_phases` で書く）。(b) の行（`base_sha` を読んでいない）は、書かずにトランザクションを抜けて 1 から 1 回だけやり直し、2 回目も同じなら `stopped`・`precondition` で止める
5. 空なら: (c) の行（2 と 3 の間に待つ先が無くなった）は、書かずにトランザクションを抜けて 1 から 1 回だけやり直す（(b) として読み直す）。(d) の行は `drift(2 のパス, 最新の touches)` を求め、`row_entered`（`implement`。`stage`・`drift`・`base_sha`・`review`（`drift` が空でないか null なら真））を書く。(b) の行は `row_entered`（`implement`。`stage`、`review` は偽）を書く。どちらも `checked_write` で書き、`Begin(started=True, drift=…, review=…)` を返す。`checked_write` は I13 のグラフを、書いた後の「実装の開始」で組み直して確かめる

- 事前条件: 呼び手は `store.run_lock`（スプリントごと）を持っている
- 事後条件: 開始を返したとき、`row_entered`（`implement`）は 1 件だけあり、書いた時点の最新の計画で `implementation_wait` が空だった（I9）
- 副作用: Git は 2 の (c)・(d) だけで打つ。`Git.fetch_branch` と `git rev-parse` を高々 1 回ずつ、(d) で `git diff` を高々 1 回（すべて排他の外）。(a)・(b) の行は、`Git.remote()` も含めて Git を 1 回も打たない。例外は、(b) の行が手順 4 のやり直しで 1 から読み直した 1 回である

計画の排他を取るほかの書き込み（`lanes set`・`lane add`・`row add`・割り当て）は、どれも今の `checked_write` か `lock_plan` を通る。手順 3〜5 が 1 つのトランザクションなので、これらは次のどちらかになる。

- `row_entered`（`implement`）の前に入って、待ちを生む
- 後に入って、実装を始めた行を含むグラフで I13 の検査を受ける

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `begin_implementation` | 計画の決まりで断られる | 開始の書き込みが I13 などに当たる | `checked_write` | 呼び出し元へ返す | `next` が `stopped`・`precondition` と断った理由 | 書かない。直して `next` を打ち直せる |
| `begin_implementation` | 取得か参照の読み取りに失敗する | ネットワーク・認証・基のブランチが無い・リモート名の設定の誤り（`RemoteError`） | 手順 2 の `Git.fetch_branch`・`git rev-parse` の終了コード | 待ちも開始も書かずに止める（古い参照で `base_sha` を書かない） | `next` が `stopped`・`work_stopped`、`summary` に打ったコマンドと理由 | 打ち直せる |
| `begin_implementation` | 行が終わっている | 手順 2 の取得の間にオーガナイザーが行を中止した（`lanes row cancel` など） | 手順 3 の排他の中の読み直し（と手順 1） | 書かずに `Begin(ended=…)` を返す | `next` が `stopped`・`precondition`、`summary` に行の終了の状態 | 書かない。終わった行は打ち直しても同じ結果 |
| `begin_implementation` | 排他の間に依存が増え、Git を読んでいない | 手順 2 と 3 の間の `lanes set` | 手順 4 | 1 回だけやり直す | 2 回目も同じなら `stopped`・`precondition` | 打ち直せる |
| `changed_paths` | 差分を読めない | `base_sha` が取得した履歴に無い（強制 push など） | `git diff` の終了コード | 既定値で続ける | `drift` を null・`review` を真で記録し、`warnings` に理由。null は空と区別し、確認の結果を返す | 工程は判断の記録の後に始める。打ち直しても起動し直しても、記録の `review` から確認の結果を返す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Begin` | 型（`outside`・`ended: Optional[str]`・`held: Optional[HoldItem]`・`started`・`drift: Optional[list[str]]`・`review: bool`） | `lane/types.py` | — |
| `BaseRef` | 型（`remote`・`branch`・`ref`） | `lane/types.py` | — |
| `ROW_HELD`・`ROW_ENTERED`・`ROW_DRIFT_REVIEWED`・`LANE_HELD`・`LANE_ROW_ENDED` | 定数（事象の種類） | `lane/types.py` | `"row_held"`・`"row_entered"`・`"row_drift_reviewed"`・`"lane_held"`・`"lane_row_ended"` |
| `TOUCHES_UNSET` | 定数（待つ先のマーカー） | `lane/rules.py` | `"/touches"`。待つ先の並びのほかの値は `after` の値（`<レーン>` か `<レーン>/<行>`）である。`after` の値は、計画に名前のあるレーンを指すことを書き込みの検査（`rules._after_errors`）が確かめている。`"/touches"` は名前の空のレーンを指す形になり、名前の空のレーンは計画に無いので、どの `after` の値とも重ならない |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じスプリントの `next`・`work` を 2 本 | スプリントのステートマシン・レーンの行 | 今の `store.run_lock`（スプリントごと）の中で `begin_implementation` を呼ぶ | 待ちなら書かずに今の待ちを、開始済みなら今の記録を返す |
| `begin_implementation` と `lanes set`・`lane add`・`row add`・割り当て | 計画とレーンのステートマシン | 手順 3〜5 を 1 つのトランザクションにし、`lock_plan` の中で依存の確かめと書き込みを行う。Git の読み取りは排他の外（手順 2）だけ | 開始の前に落ちれば何も書かれず、待ちの行のまま起動し直しの候補に残る |
| `begin_implementation` と耐久ワークフローの読み直し | 計画とレーンのステートマシン | 今の `lock_plan` | 読み直しは書いた後の状態を次の周で読む |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `implementation_wait` | `rules.after_met`（`after` の 1 つを満たしたかの判定） | `grep -n '^def ' src/ndf/progress/lane/rules.py` | 使う。`after` の値ごとに `after_met` を呼ぶ |
| `begin_implementation` | `lane.sprint_row`・`lock_plan`・`checked_write`、`Git.fetch_branch`・`Git.rev_parse` | `grep -n '^def ' src/ndf/progress/lane/__init__.py`・`grep -n 'def fetch_branch\|def rev_parse' src/ndf/adapters/git.py` | 使う。取得は `Git.fetch_branch`（宛先を明示した refspec）で、参照の読み取りは `Git.rev_parse` で行う |
| `review_drift` | `lane._mark`（`record_resumed`・`record_answer` が行へ事象を 1 件書く形） | `sed -n '/^def _mark/,/^def record_answer/p' src/ndf/progress/lane/__init__.py` | 使う。`row_drift_reviewed` の組み立てを `_mark` に渡す |
| `changed_paths` | `Git.changed_files(base, head, *options)`（`git diff --name-only -z <base>...<head>`） | `grep -n 'def changed_files\|def diff_between' src/ndf/adapters/git.py` | 使う。`base_sha` は取得した `<ref>` の祖先なので、3 点（`...`）の差分は 2 点（`..`）と同じになる。`-z` で読むので、日本語を含むパスも引用されない形で返る。打てなかったときの例外を `changed_paths` が受けて None を返す |
| `drift` | `rules.touch_hit` | `grep -n 'def touch_hit' src/ndf/progress/lane/rules.py` | 使う |
| `LaneRow.implementing`・`design_phase`・`awaiting_review` | `LaneRow` の今の性質 | `grep -n '@property' src/ndf/progress/lane/types.py` | 同じ判定の性質は無い。今の性質と同じ `@property` で足す |

### 単体テストの観点

- `implementation_wait`: 行を指す `after`・レーンを指す `after`・行の無いレーンを指す `after`（満たさない）の 3 通り。`idle` を持ち `touches` が空のレーンは `after` を満たしてもマーカーを返す
- `next_row`: スプリントの行は `after` があっても `waiting_after` が空、開発ループの行は今のとおり
- `wakeable_lanes`: 上限 1・計画の並び B、A・`B.after=[A]` で、最初の読み直しが A を始め、B は始めない。A の行が実行中になった後の読み直しで B を始める（上限 1 なら空きが出たとき）。上限 2 なら B も最初の読み直しで設計から始まる（B を先に始めると、B が設計の後に実装の待ちでスロットを使い続け、A が始まらずに落ちる）。`free` が None の呼び手は空きで絞らない
- `_order_graph`・`_after_sources`（決定 14）: A と B が別の場所を触り、両方の行が実装を始めた（A の行は `running`）とする。その後に `lanes set` で B の `touches` を A と重なる値にして `after: [A]` を足すと、I13 で断られる（実行中の行を起点に採ると通って落ちる）。行を指す `after: [A/r1]`（r1 が `running`）でも同じ。A の行が終わった後なら通る。開発ループの始まった行でも同じ
- `_order_graph`（終わった行を経由する経路）: A・B が同じ場所を触り、A と B は実装を始めた実行中、C は実装の前に中止した行とする。`lanes set` で C の `after` に A を足し、続けて B の `after` に C を足す。このとき、B の `touches` を A と重ねる書き込みが I13 で断られる（終わった C へ A の末尾から辺を引くと A→C→B の経路ができて通り、落ちる）
- `_order_graph`（更新をまたぐ行）: B は `gated` を持たない `row_started` の実行中の行、A は実行中の行とする。後から B の `after` に A を足して `touches` を重ねると、I13 で断られる（`implementing` の有無だけで設計中と読むと通って落ちる）。同じ組で、`gated` を持つ B（設計中）なら今の規則どおり通る
- `_order_graph`: A と B が同じ場所を触り `B.after=[A]`、両方が未着手のとき、B の `row start` も、続く A の `row start` も I13 で断られない。B の先頭の行が実装を始めた後に、A へ未着手の行を足す。その A を待つ B の 2 行目を `row start` で設計へ進めても断られない。2 行目が `running` の間も、A の末尾から 2 行目への辺が残る
- `begin_implementation`: 待つ先がある初回は `HoldItem`（`base_sha` 付き）を返して書かず、`hold_phases` が書いた後の打ち直しは Git を打たずに今の待ちを返す。依存が解けた後は `row_entered`（`implement`）を 1 回だけ書き、`row_resumed` だけでは待ちのまま。手順 2 と 3 の間に `lanes set` で満たしていない `after` を足すと開始を書かない。`after` が空の行と、`after` がすべて満たされた待ったことの無い行では、Git の呼び出し（`Git.remote()`・`git worktree list` を含む）が 0 回である。そのため、これらの行は取得が失敗する作業場所でも実装を始める。待つ先がある行は、取得が失敗すると待ちも開始も書かない（異常系の表の 2 行目）。計画の外のスプリントは `outside`。手順 2 の `Git.fetch_branch`（差し替えて止める）の間に行を中止すると、`row_held`・`row_entered`（`implement`）を書かずに `Begin(ended="cancelled")` を返す。`next` は工程を起動しない
- `drift` の算出: 待ちの間に `touches` に当たるファイルを基のブランチへ入れると、待ちが解けた `next` の `drift` にそのファイルが載り、当たらないファイルは載らない。手順 2 と 3 の間に `lanes set` で `touches` を広げると、広げた先に当たる変更も `drift` に載る。差分を読めず null で記録した後に conductor を起動し直しても、`--drift-reviewed` まで工程を起動しない
- `changed_paths`・`drift`: 対象は、fetch refspec が基のブランチを追跡しない clone（`remote.<名前>.fetch` を別のブランチだけにした作業場所）である。そこでも、取得の後の `<ref>` が取得したコミットを指す。待ちの `base_sha` と一覧の `ls-tree` は同じ参照を読む（`git fetch <remote> <branch>` にすると古い追跡参照を読むか参照が無くて落ちる）。待ち始める前に追跡参照が古かった作業場所でも、取得した後の参照が `base_sha` になる。リモート名が `upstream` の作業場所で同じ結果
- `end_row`: `row_ended` と `lane_row_ended` が同じトランザクションで 1 件ずつ

## 工程を始めるインターフェース（`run`・`answering`）

満たす決定: 決定 2・決定 6・決定 16・決定 17・決定 18、受け入れ条件 2・5・6・19

`Env.hold` の契約は節「フェーズの表・順序・排他」の関数表の 1 つだけで、実装のフェーズも確定仕様化もほかのフェーズも同じインターフェースを通る。この節は、それを `next`・`work`・`wait`・`status` がどう使うかと、実装のフェーズの分岐の結果の読み方だけを書く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Env.peek` | `run.py` | 新設の欄 | `Callable[[Any, str], Optional[HoldResult]]`（既定は常に None） | 書かずに今のフェーズの待ち（`holding` の行の `held_phase` ごとの `phase_wait`。登録は `held_paths`）か、実装の確認待ち（`awaiting_review`）を読む。`wait` と `next` の手の組み立てが使う |
| `wait` | `run.py` | 変更 | `(st, machine_id, timeout, sleep=…, *, clock=…, env: Optional[Env] = None)` | 作業が止まった後の手を `report(v, decide(v), env)` で組む。`env` が None なら今と同じ |
| `_cmd_wait` | `run.py` | 変更 | 変えない | `wait(st, a.machine_id, a.timeout, env=a.env)` で、CLI の入口（`gate/entry.py` の `run.with_env(a, lane_env(…))`）が入れた `Env` を渡す。今は `Env` を捨てて `report(v, decide(v))` を呼ぶので、渡さないと `peek` に届かない |
| `_drive` | `run.py` | 変更 | 変えない | `inline`（`ndf progress work`）で工程をまたいで流すとき、`_start` が工程を始めない結果（`_hold_report`・`_register_report`・`_drift_report`・`ended`）を返したら流しを止め、その結果をスプリントの作業の結果として記録して返す |
| `report` | `run.py` | 変更 | `(v: View, m: Move, env: Optional[Env] = None) -> dict` | 次の手が `START` で、その先頭の候補がまだ入っていないフェーズの工程なら `env.peek` を読み、待ちか確認待ちを返せば、通常の次の手（工程の起動）の代わりに `_hold_report`・`_drift_report` を返す |
| `_cmd_next` | `run.py` | 変更 | `--spec-paths <パス>...`・`--drift-reviewed <理由>` を足す | `--drift-reviewed` があれば `Env` のインターフェースから `lane.review_drift` を呼んでから工程を選ぶ。`--spec-paths` は `_start` が `Env.hold` の `paths` に渡す |
| `_hold_report` | `run.py` | 新設 | `(v: View, held: HoldResult) -> dict` | モデル文書の入出力のコントラクトの待ちの形の結果（`held.phase`・`waiting`・`stage`、確定仕様化なら `paths`。`next` を持たない） |
| `_register_report` | `run.py` | 新設 | `(v: View, s: StageDef) -> dict` | 登録の求めの形の結果（`metrics.register`、`next` は `--spec-paths` 付きの `next`） |
| `_drift_report` | `run.py` | 新設 | `(v: View, s: StageDef, drift: Optional[list[str]]) -> dict` | 確認の形の結果（`next` は `--drift-reviewed` 付きの `next`） |

- `_start` が `Env.hold` を呼ぶのは、候補の工程が `phase` を持ち、`_entered(v, s)` が偽のときだけである。同じフェーズの 2 つ目以降の工程とクリーンアップは `Env.hold` を呼ばずに始める（`light` の最初の `implement` の工程も同じ規則で当たる）
- `Env.peek` は DB だけを読み、Git も GitHub も読まない。`wait` の回数あたりの読み取りは、レーンの行の 1 回の読み取りだけ増える（計画の外のスプリントでは増えない）
- 次の 3 つは、`next` と同じく `LaneRow.holding` と `phase_wait`（登録は `held_paths`）を読む。4 つの経路が同じ待ちを同じ規則で見る
  - `ndf lanes status`（`_row_item`）
  - 生死の判定（`judge`）
  - 起動し直し（`snapshot_of` の `released`）

### 処理の手順

`_start` が `Env.hold`（と `Env.hold_all`）の結果で決める分岐。フェーズに依らず 1 つの表で、`next`・`work`（`_drive`）・`wait`（`report` は `peek` で同じ結果を書かずに読む）が同じ結果を返す。

| `HoldResult` | 意味 | `_start` の扱い | 結果 |
| --- | --- | --- | --- |
| None | 計画の外のスプリント | 工程をそのまま始める | 今と同じ |
| `ended` | 行が終わっている（取得の間に中止された行を含む） | 工程を始めずに止める | `stopped`・`precondition`。`summary` に行の終了の状態。`next` を持たない |
| `enter` | `row_entered` を書いた（実装なら `drift` を持つ） | 工程を始める。実装で待った行なら `drift` を結果の `metrics.drift` に載せる（空も載せる。待たなかった行は載せない） | 工程を起動した結果 |
| `review` | 実装の開始を記録し、変わったファイルが空でないか読めない（記録済みの確認待ちを含む） | 工程を始めず、ほかの候補へ進まない | `_drift_report` |
| `register` | 確定仕様化の登録が無い | 待ちを書かずに次の候補を見て、全候補の後で返す | `_register_report` |
| `held` | 待つ先がある（書いていない `HoldItem`） | 次の候補を見る。全候補が待てば `Env.hold_all` | `_hold_report` |
| `retry`（`hold_all` だけ） | 確かめ直すと待つ先が空いた | その工程の `Env.hold` を 1 回だけ呼び直す | 上のどれか |

実装のフェーズの `enter_phase`（`begin_implementation`）の結果の内訳:

| 条件 | 書くもの | `HoldResult` |
| --- | --- | --- |
| `implementation_wait` が空・待ったことが無い | `row_entered`（`implement`） | `enter`（`drift=None`） |
| `implementation_wait` が空・待ちの行（`holding`）・変わったファイルが空 | `row_entered`（`implement`） | `enter`（`drift=[]`） |
| `implementation_wait` が空・待ちの行・変わったファイルが空でないか読めない | `row_entered`（`implement`。`review: true`） | `review`（工程は始めない） |
| 開始を記録済み・確認待ち（`awaiting_review`） | 書かない | `review` |
| 開始を記録済み・確認待ちでない | 書かない | `enter`（`drift=記録の値`） |
| `implementation_wait` が空でない | 書かない（待ちは `hold_phases` が書く） | `held` |

待ちが解けたことは `row_entered` だけで読む。そのため、次のどの経路でも同じ表を通り、`drift` と保存済みの登録が届く。

- 起動し直しの入力（`row resumed` → `next`）
- ラッパーの conductor がそのまま打つ `next`
- オーガナイザーが打つ `next`
- `work`

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Env.peek` | `Env.ended`・`Env.in_lane`（`lane_env` が差し込む欄）と `lane.sprint_row` | `grep -n 'class Env' -A14 src/ndf/progress/run.py` | 使う。同じ形の欄として足し、レーンでは `sprint_row` で行を読む |
| `_hold_report`・`_register_report`・`_drift_report` | 結果を組む `run._cmd`（次の手のコマンド）・`_metrics`・`_failed_report`（`result.stopped` の組み方） | `grep -n '^def _' src/ndf/progress/run.py` | 使う。`next` のコマンドは `_cmd`、`metrics` は `_metrics` を元に組み、結果の形は `_failed_report` と同じく `ndf.contracts.result` の関数で作る |

### 単体テストの観点

- `standard` のスプリントで、`Env.hold` が呼ばれるのは各フェーズの最初の工程の手前だけで、待ちになりうるのは最初の `implement` の工程（実装）と確定仕様化の手前である。`operation`・`documentation` では最初の `implement` の工程は「計画」（`plan`）である。同じフェーズの 2 つ目以降の工程とクリーンアップでは呼ばれない
- `light` のスプリントで最初の `implement` の工程（実装）の手前で待つ。`drift` が空でないときは、工程の作業を起動しない（差し替えた作業の起動の呼び出しが 0 回）まま確認の結果を返し、`--drift-reviewed` の後に起動する
- 設計の工程で `ndf progress work` を起動した worker が、最初の `implement` の工程の手前まで進んで待ちを記録する。その後、CLI の `ndf progress wait`（`gate/entry.py` の入口から `lane_env` の `Env` で打つ経路）が `held` を `next` 無しで返す。確定仕様化の登録の重なりで待った行でも同じ形（`held.phase` が `spec`）を返す。`Env` を渡さない `wait` の呼び出しに戻すと、工程を起動する `next` を返して落ちる
- `row resumed` の後、`next` の前に止めたスプリントで、次の `next` が `drift` を返す。ラッパーの conductor が起動し直しより先に `next` を打っても `drift` が返る
- `drift` が null で記録された行で `next` を打ち直しても、起動し直した conductor が `next` を打っても、確認の結果を返して工程の作業を起動しない。`--drift-reviewed` の後にだけ起動する
- 実装の後に確定仕様化を待つ行で、`next`・`wait`・`status`・`judge` が同じ待つ先（`phase_wait` の `spec`）を返す。`status` が `implementation_wait` を読むと、空を出して落ちる
- `Env.hold` の既定（計画の外）で工程の順が今と同じ（工程の並びの変更を除く）

## 生死の判定（`liveness`）

満たす決定: 決定 3・決定 15

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `judge` | `lane/liveness.py` | 変更 | 変えない | 実行中の行が `holding` なら `HELD`（`stall: false`）を返す。スプリントもラッパーも読まない |
| `judge_lanes` | `lane/liveness.py` | 変更 | 変えない | 今のとおりラッパーの一覧を自分で読み、`holding` の行をスプリントの待ちを読む対象から外す（スプリントを読む行の数は今以下になる） |
| `HELD` | `lane/liveness.py` | 新設（定数） | `"held"` | 生死の判定の種類。`STALL_KINDS` に入れない |

単体テストの観点:

- 待ちの行は、ラッパーが応答を終えたまま `parallel-run.idle` の秒を過ぎても `HELD` で、止まり（`idle_conductor`）として知らせない。`row_entered` の後は今の判定に戻る
- `holding` の行について、差し替えたスプリントの読み取りの呼び出しが 0 回

## 起動の手と割り当て（`plan/run`・`plan/run_decide`）

満たす決定: 決定 8・決定 15・決定 26、受け入れ条件 4・12、#4088 の 3 点目（上限 1 で最後の行を終えたラッパーが残ると、割り当てを先に見て空きが 0 のまま眠り続ける）、不変条件 I6・I7・I10

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `snapshot_of` | `plan/run.py` | 変更 | 変えない | スナップショットに次の 4 つを足す。`released`: `holding` で、`held_phase` のどれかのフェーズの `phase_wait`（登録は `held_paths`）が空で、`awaiting_next` でない行の（レーン, 行, スプリント, `held_seq`）。`idle`: `idle.current` の項目の（課題, 項目の世代）の並びと `listed_seq`。`relist`: `idle.relist_pending` の値と、最後の `lane_row_ended` の番号と、その時刻から作り直しの待ちの秒（`contracts/limits/parallel-run.relist.json` の `seconds`）を越えたか。`free`: 空きの数（`machine.count` と同じ数え方。0 未満は 0）。`wakeable_lanes` には `free` を渡す。`released` は `row_entered` が書かれるまで残る（`row_resumed` を見ない） |
| `_launches` | `plan/run_decide.py` | 変更 | 変えない | `released` から待ちの起動し直しの手（`Launch(resume=sid, seq=held_seq)`。キーは `next:<スプリント>:<held_seq>`）を作り、回答の後の next の手と同じ位置に並べる。同じスプリントの回答の後の next があれば起動し直しの手を作らない（I10）。起動は今の回答の後の next と同じ続きの起動（`seated=True`。行を始めた起動の席を使い、上限の判定を通さない。決定 15）で、入力も同じ `resume_commands`（`row resumed` → `next`）である。打ち直しの回数は今のとおり手のキーで数え、`parallel-run.launch` の `attempts` 回続けて失敗すると `launch_failed` で 1 回知らせる |
| `_after_observe` | `plan/run_decide.py` | 変更 | 変えない | 全行が終わったとき（`snap.complete`）は、次の順で手を決める（決定 26・I7）。(0) 今の `_before_end`（終わったレーンを止める手・止める手が尽きた知らせ `halt_failed`・止め直しの待ちの `Sleep`）を先に見て、手を返せばそれを打つ (1) スナップショットの `relist` が猶予を越えていれば、知らせ `relist_pending` を 1 回だけ打つ（`RunState.reported` と、開いた知らせのスナップショット `reported` で 2 回打たない）。この判定は一覧の残件数と割り当ての可否によらず (2) の前に置く (2) 一覧に、`still_skipped` が飛ばさない課題が残っていれば `Complete` を打たない。`_assignable` が手を返せば割り当てを、返さなければ `Sleep(policy.poll)` を打つ (3) 一覧が空でも、スナップショットの `relist` の `idle.relist_pending` が真なら、作り直しを待って `Sleep(policy.poll)` を打つ (4) どれでもなければ `Complete(skipped=RunState.assign_failed)` へ進む。`Complete` が偽を返したら、次の観測までの間に `Sleep(policy.poll)` を挟む |
| `_assignable` | `plan/run_decide.py` | 新設 | `(snap: Snapshot, acts: list[Launch], failed: Sequence[tuple[int, int]]) -> Optional[Assign]` | 手が 1 つも無く、計画が `running`、`free >= 1` なら、一覧のうち `still_skipped` に無い最初の課題の割り当ての手を返す。手はスナップショットの `listed_seq` と別に、選んだ項目の世代（`item_seq`）を運ぶ。手の `skipped` に、`failed` のうち飛ばした課題の（課題, 失敗を記録した項目の世代）を一覧の順で載せる |
| `decide` | `plan/run_decide.py` | 変更 | 変えない | `_candidates` が空のとき `_assignable` を見る。`stale` は失敗に数えず `Observe` へ戻る。断られたら、その課題を `RunState.assign_failed` に（課題, 手の `item_seq`）で入れ、同じ課題で 1 回だけ `launch_failed` の形の知らせを作る |
| `still_skipped` | `plan/run_decide.py` | 新設 | `(items: Sequence[tuple[int, int]], failed: Sequence[tuple[int, int]]) -> set[int]` | 一覧の項目の（課題, 項目の世代）と、失敗の（課題, 失敗を記録した項目の世代）から、まだ飛ばす課題を返す。項目の世代は、最後の `idle_listed` の番号と、その課題の最後の `idle_adjusted` の番号の大きいほう（`idle.current` が項目ごとに返す）。失敗の世代が項目の世代以上の課題だけを飛ばす。DB を読まない純粋な関数で、`_assignable`・`assign_idle` の手順 2・`complete_plan` の (1) が同じこの関数を読む |
| `assign_idle` | `plan/run.py` | 新設（耐久ステップ） | `(spec: dict, issue: int, listed_seq: int, item_seq: int, skipped: list[tuple[int, int]]) -> dict` | 下の手順で割り当てで足すレーンを書く。結果は `{"ok": true, "lane": …}`・`{"ok": false, "stale": true}`・`{"ok": false, "detail": …}` のどれか |
| `complete_plan` | `plan/__init__.py` | 変更 | `(conn, pid: str, skipped: Sequence[tuple[int, int]] = ()) -> bool` | `lock_plan` を取って最新の計画とレーンを読み直し、今の条件（全行の終わり・回答していないリクエストが無い）に加えて次の 2 つを満たすときだけ `plan_completed` を書く。(1) `idle.current` の項目のうち、`still_skipped(項目, skipped)` が飛ばさないものが無い (2) `idle.relist_pending(view)` が偽。満たさなければ書かずに偽を返す。`idle_listed` を持たない計画は (2) が常に偽で、今のとおり閉じる |
| `advance` | `plan/run.py` | 変更 | 変えない | 最初に `os.environ["NDF_LANES_RUN"] = <計画>` を置く。`detach` で切り離しても `ndf lanes run` を直接打っても、耐久ワークフローが起動する子のプロセスがマーカーを受け継ぐ（決定 23） |
| `NOTICE_FIELDS`・`NOTICE_REASONS` | `plan/run.py` | 変更 | — | 知らせの種類 `relist_pending` を足す（知らせのキーの項目は `relist`、理由は「最後の行の後の一覧の作り直しが済んでいない」） |

`assign_idle` の手順（1 つのトランザクション）:

1. `lock_plan` を取り、最新の計画とレーンを読む
2. 次のどれかなら、書かずに `stale` を返す（観測の後の `idle set --pin`・`plan pause` を拾う）。手の `skipped` は耐久ステップの引数で運ぶので、再開しても同じ値を読む
   - 計画が `running` でない
   - `idle.current` から `still_skipped(項目, 手の skipped)` が飛ばす課題を除いた先頭が `issue` でない
   - 最後の `idle_listed`・`idle_adjusted` の番号がスナップショットより新しい
3. 1 で読んだ計画から、名前（`i<番号>`、重なれば `i<番号>-<n>`）と `after`（同じリポジトリの終わっていないレーンのすべて）を組む。`add_lane(..., actor="workflow", idle=issue)` で書く。`add_lane` は同じトランザクションの中で呼び、排他を取り直さない
4. 計画の決まりで断られたら `{"ok": false, "detail": …}`

- 割り当ての手の後の次の読み直しで、足したレーンは `wakeable_lanes` に入り、行を始める手（上限の判定を通す）になる。割り当てそのものは上限の判定を通さない（スロットを使わない）
- `RunState.assign_failed` は観測ごとに空にしない。今のスナップショットの項目の世代が失敗を記録したときの項目の世代より新しい（一覧を作り直したか、その課題の調整が書かれた）項目は飛ばすのをやめる。知らせ済みの課題は `RunState.reported` で 2 回知らせない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Assign` | 型（`issue`・`key`・`listed_seq`・`item_seq`・`skipped`） | `plan/run_decide.py` | — |
| `Complete.skipped` | 欄（（課題, 失敗を記録した項目の世代）の並び。`RunState.assign_failed` のコピー。耐久の記録に引数として残るので、再開しても同じ値で `complete_plan` を打つ） | `plan/run_decide.py` | 空 |
| `Snapshot.released`・`Snapshot.idle`・`Snapshot.relist`・`Snapshot.free` | 欄。耐久の記録から回復した前のバージョンのスナップショットにこれらのキーが無ければ、今の「無いキーは既定値」の規則で補う | `plan/run_decide.py` | 空・None・None・None |
| `RunState.assign_failed` | 欄（（課題, 失敗を記録した項目の世代）の並び） | `plan/run_decide.py` | 空 |
| `RELIST_PENDING` | 定数（知らせの種類） | `plan/run_decide.py` | `"relist_pending"`。中身は `launch_failed` と同じ形で、項目 `relist` に `relist:<最後の lane_row_ended の番号>` を、`detail` に最後に終わった行と打つコマンド `ndf lanes idle refresh <計画>` を載せる |
| 作り直しの待ちの秒 | 上限の設定（`contracts/limits/parallel-run.relist.json` の `seconds`、`read_by` は `ndf.progress.plan.run`） | `contracts/limits/` | 600（回答の後の next を止まりとみなす秒 `parallel-run.answer-next` と同じ長さ。オーガナイザーの手が遅れていると読む猶予） |
| 割り当てで足すレーンの名前 | 規則 | `plan/run.py` | `i<課題の番号>`、重なれば `i<番号>-2`… |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 割り当てとオーガナイザーの `lane add`・`idle set`・`plan pause` | 計画のステートマシン | `assign_idle` の手順 1〜3 を 1 つのトランザクションにし、`lock_plan` の中で計画の状態と一覧の先頭を確かめ直す | 割り当ては `lane_added` 1 件で、課題が計画の行に入るので、再開しても同じ課題を 2 回足さない（手順 2 の確かめで外れる） |
| 割り当てとほかの計画の起動 | マシンのスロット | 割り当てはスロットを使わない。行の開始は今の `admit.lock` | 次の読み直しで数え直す |
| `complete_plan` と `refresh` の書き込み | 計画のステートマシン | どちらも `lock_plan` の中で読み直してから書く | 作り直しが先なら完了が外れ、完了が先なら作り直しが断られる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_assignable` | `run_decide._candidates`（計画の行の起動の手を作る） | `grep -n '^def ' src/ndf/progress/plan/run_decide.py` | `_candidates` は割り当ての判定を持たないので、そのままは使えない。`decide` が `_candidates` の結果が空のときだけ `_assignable` を呼ぶ |
| `still_skipped` | 起動の失敗を覚える `RunState.failed` と、知らせを閉じたら外す規則 | `grep -n 'failed' src/ndf/progress/plan/run_decide.py` | `failed` は起動の手のキー（文字列）で持ち、一覧の項目の世代を持たないので使えない。`assign_failed` を別の欄に置き、この関数で世代を比べる |
| `assign_idle` | 耐久ステップの `@durable.step` と、その形の `launch_lane`。レーンを足す `plan.add_lane` | `grep -n '@durable.step\|def launch_lane' src/ndf/progress/plan/run.py`・`grep -n 'def add_lane' src/ndf/progress/plan/__init__.py` | 使う。`launch_lane` と同じ形の耐久ステップにし、書き込みは `add_lane` で行う |

### 単体テストの観点

- `phase_wait` が空になった待ちの行の起動し直しが 1 回だけで、上限 1 をその行自身が使っていても上限の判定を通さずに打たれる。空になる前は打たれない。`after` を満たしても `touches` が未確定の割り当てたレーンは起動し直さず、`lanes set` で `touches` だけを合わせた後の読み直しで起動し直す。起動が `attempts` 回続けて失敗するとオーガナイザーへ 1 回知らせ、打ち直さない
- 回答の後の next と待ちの起動し直しが同じ行で当たるスナップショットで、手が 1 つ（回答の後の next）
- 割り当ての条件（手が無い・`running`・`free >= 1`・一覧に失敗していない課題がある）のどれかが欠けると打たない。1 回の判断で 1 本
- 最後の既存の行が終わって空きができた読み直しで、一覧が残っていれば `Complete` でなく割り当てを打つ。一覧が空なら `Complete`
- 全行の終わりと止める手（#4088 の 3 点目）: 対象は、上限 1 で、最後の行を終えたラッパーがまだ動いていて、空いた時間にやることの一覧に次の課題があるスナップショットである。`_after_observe` は先に終わったレーンを止める手を打ち、止めた後の読み直しで割り当てを打つ（割り当ての分岐を先に見ると `free` が 0 で `Sleep` を繰り返して落ちる）。止める手が尽きたら `halt_failed` を割り当てより先に知らせる
- 作り直しの知らせと一覧の残り: 対象は、最後の行の後に `refresh` が失敗し、古い一覧に課題が残り `free` が 0 のスナップショットである。そこでも、作り直しの待ちの秒を越えると知らせ `relist_pending` が 1 回だけ開き、3 回の観測を通して 2 回開かない（判定を割り当ての分岐の後に置くと毎回 `Sleep` で落ちる）
- 一覧を使う計画で最後の行が終わった直後、作り直しの前の空の一覧のスナップショットで `Complete` を打っても、`complete_plan` は `plan_completed` を書かない。作り直しが候補を足した後の読み直しで割り当てを打つ。作り直しが空の一覧を書いた後なら閉じる。`Complete` の観測と `complete_plan` の間に作り直しが候補を足すと、`complete_plan` が排他の中の読み直しで外れる。閉じた後の `refresh` は書かない。`idle_listed` を持たない計画は今のとおり閉じる
- 作り直しの待ち: 最後の行が終わり一覧が空で作り直しが済んでいないスナップショットでは、`_after_observe` が `Complete` を打たずに `Sleep(policy.poll)` を打つ。知らせが開いている間は閉じない。作り直さずに知らせを `ndf lanes request close <計画> <リクエストのキー>`（採番されたキー）で閉じたとする。そのときは `relist_pending` が偽になり、前の一覧で閉じる（知らせのキー `relist:<番号>` でリクエストを引くと待ちが解けずに落ちる）
- 完了の除外の世代: 一覧の課題 X の割り当てが断られ、`assign_failed` に（X, 世代）が入ったとする。その後、`Complete` の観測と `complete_plan` の間に `idle set --pin X` を書く。`complete_plan` は排他の中で X の世代が進んだのを読んで外れ、次の観測で X を割り当てる（課題の番号だけを渡すと X を除いたまま閉じて落ちる）。調整の無い X は除いたまま閉じる
- 調整の後の失敗の世代: 一覧の作成（`idle_listed` の番号 10）の後に `idle set --pin X`（番号 12）を書く。その X の割り当てが断られると、`assign_failed` に（X, 12）が入る。次の観測は X を飛ばして次の課題を割り当て、X が残っても `complete_plan` が閉じる（一覧の世代 10 で記録すると次の観測でも X を選び続けて落ちる）。失敗の後に X へ `idle set --clear` か `--pin` を書き直す（番号 15）と、次の観測で X を再び割り当ての候補にする
- 観測の後、`assign_idle` の前に `idle set --pin` か `plan pause` を書くと、`stale` で書かずに読み直す（失敗の知らせを出さない）
- 割り当てが断られたとき、3 回の観測を通して知らせが 1 回で、同じ課題を打ち直さず、次の読み直しで一覧の次の課題を割り当てる。その割り当ての耐久ステップは、渡された `skipped` で先頭の失敗した課題を飛ばして確かめ直し、`stale` にならずに書く
- 前のバージョンの耐久記録から回復したスナップショット（`released`・`idle`・`relist`・`free` のキーが無い）で `_after_observe` を回すと、例外にならず、起動済みの手を打ち直さない
- `ndf lanes run` が起動した子のプロセス（差し替えた起動で子の環境を記録する）が `NDF_LANES_RUN` を持つ。`detach` の経路と直接の経路の両方で同じ

## 空いた時間にやることの一覧（`plan/idle`・`cli`）

満たす決定: 決定 7・決定 23・決定 24、受け入れ条件 9・10、#4088 の 4 点目（一覧の書き手を `NDF_RELAY_PLAN` の有無だけで決めると、耐久ワークフローの起動経路から打った CLI がオーガナイザーとして書ける）・5 点目（一覧の作り直しが `wait` の時間切れのたびに GitHub を読み直す）、不変条件 I6・I7・I18・I20

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `order` | `plan/idle.py` | 新設 | `(items: Iterable[IdleItem]) -> list[IdleItem]` | マイルストーンの連番（名前の先頭の `^\d{2} `）の昇順、連番の無いものは後ろで名前の昇順、同じマイルストーンの中は課題の番号の昇順に並べる |
| `refresh` | `plan/idle.py` | 新設 | `(conn, pid: str, gh: GitHub, git: Git, base: BaseRef, extra_milestones: Sequence[int], actor: str, now: Callable[[], datetime]) -> dict` | 最初に使い回しの判定（下）を行い、当たれば前の一覧を返して何も読まず何も書かない（`metrics.reused` が真）。当たらなければ、計画の行の課題のマイルストーンと `extra_milestones` の開いた Issue を読み、計画の行の課題と設計のあるものを除き、`order` で並べて `idle_listed`（書き手 `actor`）を書く（`metrics.reused` が偽） |
| `adjust` | `plan/idle.py` | 新設 | `(conn, pid: str, issue: int, how: Literal["pin", "exclude", "clear"], reason: str, actor: str) -> None` | `idle_adjusted`（書き手 `actor`）を書く |
| `current` | `plan/idle.py` | 新設 | `(view: PlanView, lanes: Lanes) -> list[IdleItem]` | 最後の `idle_listed` の項目から、計画のいずれかの行に入っている課題と、`exclude` を書いた課題を除き、`pin` を書いた順で先頭へ出す。項目ごとに項目の世代を返す。GitHub を読まない |
| `show` | `plan/idle.py` | 新設 | `(conn, pid: str) -> dict` | `current` と `listed_at`・空き（`machine` の数え方）・`excluded` を結果の形で返す |
| `relist_pending` | `plan/idle.py` | 新設 | `(view: PlanView) -> bool` | 一覧を使う計画で、最後の行の終わりの後の作り直しが済んでいないか。計画が `idle_listed` を持ち、最後の `lane_row_ended` の番号が最後の `idle_listed` の中身の `ended_seq` より大きく、かつ知らせ `relist:<その番号>` が閉じていないとき真。知らせを閉じたかは、計画のリクエストのうち中身の `kind` が `relist_pending` で項目 `relist` が `relist:<その番号>` のものを探し、1 つでも閉じていれば閉じたとみなす（今の `reported` が `NOTICE_FIELDS` の項目で知らせのキーを読むのと同じ突き合わせ）。DB だけを読み、`snapshot_of` と `complete_plan` の (2) が同じこの関数を読む |
| `design_branch_issues` | `progress/model.py` | 新設 | `(head: str) -> frozenset[int]` | 設計ブランチの head から課題の番号を取り出す（規則はモデル文書の「設計ブランチの番号」）。当たらなければ空集合。設計文書の側は既存の `ndf.core.issue_docs.design_issues(path) -> frozenset[int]` を使い、ここに持たない（決定 27） |
| `GitHub.pages` | `adapters/github.py` | 新設 | `(path: str, query: Optional[dict] = None) -> list[dict]` | 配列を返す REST の一覧を `_pages` に渡して読む。ページの大きさ・上限（`github.list-pages`）・上限を超えたときの `GitHubError` は `_pages` のままで、規則を写さない |
| `caller_actor` | `plan/cli.py` | 新設 | `(environ: Mapping[str, str]) -> str` | 次の順で書き手を決める（決定 23）。(1) `NDF_RELAY_PLAN` があれば `conductor` (2) `NDF_LANES_RUN` があれば `workflow` (3) `launch_records.unattended(environ)` が真なら `conductor` (4) どれも無ければ `organizer`。`unattended` は、`NDF_AI_CHILD`（NDF が非対話で起動した AI の子）・`NDF_FACTORY_RUN`（サービスの実行ジョブの中のセッション）・`NDF_RELAY_PLAN`・`NDF_ORGANIZER_DIR`（外のオーガナイザーの下のレーン）のどれかが空でないときに真を返す。`NDF_RELAY_PLAN` は (1) で先に決まるので、(3) で効くのは残りの 3 つである。経路ごとに誰が値を入れるかは、設計文書の決定 23 の表にある |
| `_cmd_idle` | `plan/cli.py` | 新設 | `(a: argparse.Namespace, cwd: Path) -> dict` | `refresh`・`set`・`show` を振り分ける。`refresh`・`set` の書き手は `caller_actor(os.environ)` で決め、`organizer` に決め打ちしない。事象の `actors` が `conductor`・`workflow` を断る |
| `add_lane` | `plan/__init__.py` | 変更 | `(conn, pid, decl, request=None, actor="organizer", idle=None) -> str` | 書き手と `idle` を `lane_added` に載せる。ほかは今のとおり |

**`refresh` の使い回しの判定**（決定 24・I20）。次の 2 つをどちらも満たすとき、前の一覧を返す。取得も GitHub の読み取りもせず、`idle_listed` も書かない。

- 最後の `idle_listed` の番号が、計画のステートマシンの最後の事象の番号と同じ（その後に事象が無い）
- 最後の `idle_listed` の `fetched_at` から `now()` までが、使い回しの秒を越えていない（`contracts/limits/parallel-run.idle-reuse.json` の `seconds`。既定 1800）

**`refresh` の書き込み。** 取得（`Git.fetch_branch`）と GitHub の読み取りを始める前に、計画の最後の `lane_row_ended` の番号・計画の最後の事象の番号・今の時刻を DB と時計から読み（排他の外。無ければ 0）、`idle_listed` の中身の `ended_seq`・`fetch_seq`・`fetched_at` に載せる。（`fetch_seq`, `fetched_at`）を取得の世代と呼ぶ。

- 作り直したときは、項目が前回と同じでも必ず書く（書かないと、最後の行が終わった後に `relist_pending` が偽にならず計画が閉じない）
- 書くのは `lock_plan` の中で、計画が `running` か `paused` のときだけで、閉じた計画には書かず `stopped`・`precondition` を返す
- 同じ排他の中で、最後の `idle_listed` の取得の世代を読む。自分の世代がそれより古ければ（辞書順で小さければ）、書かずに `status: ok`・`metrics.superseded: true` を返す。行の終わりの前に始めた取得が遅れて、行の終わりの後に始めた取得の一覧を置き換えないためである。比べるのは書いた順でなく取得を始めた順で、`fetch_seq` が同じときだけ `fetched_at` で決める

**読み取り。**

- 基のブランチの参照は `BaseRef`（`Git.remote()` とブランチ戦略の設定）で、`origin` を決め打ちしない。読む前に `Git.fetch_branch(<remote>, <branch>)` を 1 回打ち、`git ls-tree` は取得で更新した `<ref>` を読む。取得に失敗したら、GitHub を読めないときと同じく止める（古い参照で設計の有無を決めない）
- 設計の有無は、次の 2 つの番号の和から求め、どちらかに入る課題を除く。課題ごとに GitHub を読まない
  - `<ref>` の `issues/` のパスの一覧（`git ls-tree --name-only <ref> issues/` を 1 回。出力は `issues/<名前>` の形）の各パスに、`issue_docs.design_issues(パス)` を当てた番号
  - 開いた Pull Request の一覧の head のうち、設計ブランチの接頭辞（`model.branch_prefix("design")`）で始まるものに、`model.design_branch_issues(head)` を当てた番号
- マイルストーンの Issue の一覧から、Pull Request の項目（REST の `pull_request` を持つ）を除く
- 読み取りは次の 3 つで、どれも束ねて読む。#4050 の本文の前提 5（一覧を作り直すコマンドは GitHub を読むだけで書かず、1 回の読み取りを計画のマイルストーンの数と項目の数に比例する回数に収める）を守るためである
  - (1) 計画の行の課題の番号を重複を除いて集め、所属のマイルストーンを `hub.nodes(issues, "issue", …)`（`closing_prs` と同じ一括の読み取り）で引く
  - (2) 得たマイルストーンと `--milestone` の和の重複を除き、マイルストーンごとに開いた Issue の一覧を `GitHub.pages` で読む
  - (3) 開いた Pull Request の一覧を `GitHub.pages` で 1 系列読む
- 1 回の作り直しの呼び出しの回数は「(1) の束の数 + (2) のページ数の和 + (3) のページ数」である。計画の行の数にも時間切れの回数にも比例しない。使い回したときは 0 回

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `refresh` | GitHub を読めない | 認証・ネットワーク・上限 | `ndf.adapters.github` の例外 | 止める（前の一覧を残す） | `stopped`・`work_stopped`、終了コード 1 | 書かない。オーガナイザーは作り直す時点のうち次に来るもの（`wait` が知らせ無しで返ったとき・知らせ `relist_pending`）で打ち直す。最後の行が終わった後に済まないまま作り直しの待ちの秒を越えると、耐久ワークフローが知らせ `relist_pending` を 1 回出す。作り直しを待たずに閉じてよいと決めたら、作り直さずに知らせを閉じる |
| `refresh` | 計画が閉じている | 耐久ワークフローが先に計画を完了にした | `idle_listed` を書く前の `lock_plan` の中の読み直し | 書かない | `stopped`・`precondition`、終了コード 1 | 書かない。閉じた計画には要らない |
| `refresh` | 読むマイルストーンが 1 つも無い | 計画の行の課題がマイルストーンを持たず、`--milestone` も渡されていない | 読み取りの (2) の前 | 止める | `stopped`・`precondition`、`--milestone` を渡すよう `summary` に書く | `--milestone` を付けて打ち直せる |
| `refresh` | 基のブランチを取得できない | ネットワーク・認証・リモート名の誤り | `Git.fetch_branch` の終了コード | 止める（前の一覧を残す） | `stopped`・`work_stopped`、終了コード 1 | 書かない。打ち直しと知らせは GitHub を読めないときと同じ |
| `refresh` | 使い回しの秒を読めない | 上限の設定が壊れている | `contracts/limits` の読み込み | 使い回さずに作り直す | `warnings` に理由 | — |
| `adjust`・`refresh` | 書き手が organizer でない | レーンの conductor・耐久ワークフロー・NDF が起動した AI の子が打った | `caller_actor` で決めた書き手を事象の定義（`actors`）と突き合わせる | 断る | `refused`・終了コード 1 | 書かない |
| `show` | 上限を読めない | マシンの設定が壊れている | `named_cap.read` | 既定値で続ける | `free` を null、`warnings` に理由 | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `IdleItem` | 型（`issue`・`title`・`milestone`・`milestone_order: Optional[int]`・`item_seq`） | `plan/idle.py` | — |
| `MILESTONE_ORDER` | 定数（正規表現） | `plan/idle.py` | `^(\d{2}) ` |
| `IDLE_LISTED`・`IDLE_ADJUSTED` | 定数（事象の種類） | `lane/types.py` | `"idle_listed"`・`"idle_adjusted"` |
| 使い回しの秒 | 上限の設定（`contracts/limits/parallel-run.idle-reuse.json` の `seconds`、`read_by` は `ndf.progress.plan.idle`） | `contracts/limits/` | 1800 |
| `NDF_LANES_RUN` | 環境変数（`contracts/domains/env.json` の行。`set_by` は `ndf`、値は計画の名前、`child` の列は持たない（子へ渡す）） | `contracts/domains/env.json` | — |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `refresh` | 読んだマイルストーン・項目の数・除いた数（計画の行・設計あり）・使い回したか | 結果 JSON の `metrics` | GitHub の token |
| `assign_idle` | 割り当てた課題とレーンの名前 | 計画の `run.log` と `lane_added` の中身 | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `order` | 棚卸しの `ndf.domains.backlog.rank_decide.milestone_order`（マイルストーンを名前の先頭の連番の昇順に並べ、連番の無いものを後ろへ回す） | `grep -rn 'def milestone_order' src/ndf` | 使えない。`ndf.progress` は上の層の `ndf.domains` を import できない（`src/ndf/checks/rules.json` の `layers`）。連番の読み方も違い、`milestone_order` は先頭の任意の桁の数字を、`order` は先頭の 2 桁と空白を連番と読む |
| `refresh` | `GitHub.nodes`（一括の読み取り）、`GitHub.open_heads`（開いた PR の一覧）、`GitHub._pages`（REST の一覧のページ送り。上限は `github.list-pages`）、棚卸しの `issues_gh.open_issues`、`Git.fetch_branch`、上限の設定を読む `limits.seconds`（`liveness` が `parallel-run.idle` を読む形） | `grep -n '    def ' src/ndf/adapters/github.py`・`grep -rn 'def open_issues' src/ndf`・`grep -rn 'limits.seconds' src/ndf/progress` | `nodes`・`Git.fetch_branch`・`limits.seconds` は使う。`open_heads` は head の SHA だけを返しブランチの名前を持たないので使えず、同じ `/pulls` の一覧を読んで `head.ref` を採る。`open_issues` は `ndf.domains` にあり、リポジトリの開いた課題をすべて読むので使えない。マイルストーンの課題の一覧と PR の一覧のページ送りは、`_pages` を呼ぶ公開の関数 `GitHub.pages` を `adapters/github.py` に足して読む。`GitHub._pages` は内部の関数で、`GitHub` の外から呼ぶ箇所は無い（`grep -rnE '\._pages\b' src/ndf` の当たりは、`adapters/github.py` の中と、`domains/crossreview/leftover.py`・`threads.py` がそれぞれのクラスに持つ同じ名前の別の関数だけ） |
| `adjust` | 計画のステートマシンへ書く `plan._append` | `grep -n '^def _append' src/ndf/progress/plan/__init__.py` | 使う |
| `current`・`show` | 空きを数える `lane.machine.count` と上限の `named_cap.read` | `grep -n 'def count' src/ndf/progress/lane/machine.py` | `show` の空きは `count` と `named_cap.read` で求める。一覧を畳み込む部品は無いので、`current` は `fold_idle` の結果を読む |
| `relist_pending` | `snapshot_of` が開いた知らせを `view.open_requests()` と `NOTICE_FIELDS` の項目で読む形 | `grep -n 'reported' src/ndf/progress/plan/run.py` | 使う。同じ突き合わせで知らせ `relist:<番号>` が閉じたかを読む |
| `design_branch_issues` | 設計書の名前から課題の番号を取り出す `ndf.core.issue_docs.design_issues`（正規表現 `DESIGN_FILE`。#4337 の決定 2 で「設計書のパスの形・名前に含む課題の番号を 1 か所で持つ」とした関数で、`ndf loop design-tests`・ドキュメント再構成・`records design check` が読む）と、設計ブランチの接頭辞の `model.branch_prefix` | `grep -rn 'design\.md\|-design' --include=*.py src/ndf`・`sed -n '1,40p' src/ndf/core/issue_docs.py` | 設計文書の側は `issue_docs.design_issues` をそのまま使い、関数を新設しない（決定 27）。この関数は `-design[^/]*\.md` で `-design-detail.md`・`-design-model.md` も数え、モデル文書の「設計文書の番号」はこの規則に従う。設計ブランチの番号を取り出す既存の関数は無いので `design_branch_issues` を新設し、接頭辞は `branch_prefix` で読む |
| `caller_actor` | `launch_records.unattended`（AI の子・人のいない実行・計画のレーン・外のオーガナイザーのレーンを見分ける） | `grep -n 'def unattended' src/ndf/adapters/launch_records.py` | 使う。(3) の判定はこの関数だけで行い、マーカーの一覧を写さない |
| `_cmd_idle` | `plan/cli.py` の `_cmd_*` の振り分け | `grep -n '^def _cmd_' src/ndf/progress/plan/cli.py` | 使う。今の `_cmd_*` と同じ振り分けの表に足す |

### 単体テストの観点

- `order`: 連番 `01`・`63`・連番無しの 3 つのマイルストーンと、同じマイルストーンの番号の前後
- `refresh`: 計画の行の課題・設計文書のある課題・設計 PR の開いた課題を除く。まとめた設計文書 `issue-4049-4050-design.md` は両方を除き、詳細設計だけを持つ（`issue-4050-design-detail.md` だけの）課題も除く。`issue-4050-x-design.md` だけの課題は除かない。一括の一覧が、head が `design/issue-2489`・`design/4050-parallel-design-ahead`・`design/4049-4050-x` の開いた PR を返す。このとき #2489・#4049・#4050 を除く。`design/feature-x` は除かない。マイルストーンの一覧に混じった PR を項目に入れない。差し替えた GitHub の書き込みの呼び出しが 0 回。読み取りの呼び出しが、同じ課題を 3 行に持つ 12 行の計画・2 ページのマイルストーン・2 ページの PR の一覧で、束 1 + ページ 2 + ページ 2 の 5 回。読めなければ・取得できなければ `idle_listed` を書かない。リモート名が `upstream` の作業場所で `upstream/<基>` を読む。計画の行の課題がどれもマイルストーンを持たないとき、`--milestone` 無しなら `precondition` で止まり、`--milestone <番号>` を付けるとその指定だけで一覧を作る
- `refresh` の使い回し（#4088 の 5 点目・I20）: 差し替えた GitHub と時計で、計画に事象の無いまま `refresh` を続けて 5 回打つ。GitHub の読み取りと基のブランチの取得は最初の 1 回分だけで、2 回目以降は `metrics.reused` が真で `idle_listed` を書かない。時計を使い回しの秒より先へ進めた次の `refresh` は作り直す。計画に事象（`lane_row_ended` など）が載った後の `refresh` は秒によらず作り直す
- 作り直しの取得の始まり: `refresh` が取得を始めた後（差し替えた GitHub の読み取りの中）に最後の行が終わり、その `refresh` が空の一覧を行の終わりより後の番号で書く。それでも `ended_seq` が行の終わりより古いので、`complete_plan` は閉じない。行の終わりの後に取得を始めた `refresh` が書いた後に閉じる
- 作り直しの取得の世代: 取得 A を始めた後に最後の行が終わり、その後に始めた取得 B が候補 X を含む一覧を書き、続けて A が終わる。このとき A は書かずに `superseded` を返し、今の一覧に X が残り、次の観測で X を割り当てる（書いた順で採ると A が B を置き換えて X を失い落ちる）
- `design_branch_issues`: 上の head のそれぞれと、数字の無い head（`design/feature-x`。空集合を返す）
- `GitHub.pages`: 差し替えた REST で、短いページで止まり、上限のページを超えると `GitHubError` で止まる（`_pages` の今のテストと同じ入力）
- `current`: `pin` が先頭、`exclude` が作り直しの後も外れたまま、割り当てで計画に入った課題が消える
- 書き手の検査（#4088 の 4 点目・I18）: `conductor` と `workflow` の `idle_listed`・`idle_adjusted` は断られる（事象を直接作る）。加えて、CLI の `ndf lanes idle set`・`refresh` は、次の環境変数のどれか 1 つを持つ環境で打つと `refused`、どれも無い環境では通る
  - 環境変数: `NDF_RELAY_PLAN`・`NDF_LANES_RUN`・`NDF_AI_CHILD`・`NDF_FACTORY_RUN`・`NDF_ORGANIZER_DIR`
  - `NDF_RELAY_PLAN` だけを見ると、`NDF_LANES_RUN` の環境で落ちる。CLI が書き手を `organizer` に決め打ちすると落ちる

## 表示と知らせ（`plan/__init__`・`wait_decide`）

満たす決定: 決定 3・決定 7、受け入れ条件 8・11

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_lane_items` | `plan/__init__.py` | 変更 | 変えない | レーンの項目に `touches` を足す |
| `_row_item` | `plan/__init__.py` | 変更 | 変えない | 行に今のフェーズ（`phase_of`）を、`holding` の行に `held`（`phase`（`held_phase`）・`waiting`（フェーズごとに、読むときの最新の計画で `phase_wait` を求め直した値。確定仕様化の登録は `held_paths`）・`stage`・`since`）を足す。`row_resumed` では消さない |
| `_plan_metrics` | `plan/__init__.py` | 変更 | 変えない | `idle`（件数と先頭の課題）を足す |
| `NOTICE_KINDS` | `plan/wait_decide.py` | 変更 | `("request_opened", "plan_completed", "lane_held", "lane_row_ended")` | `lane_held` と `lane_row_ended` を知らせにする。どちらも計画の事象なので、今の `--after` の番号で続きを読め、読み取りもポーリングも増えない。知らせ `relist_pending` は計画のリクエスト（`request_opened`）なので、足さなくても届く |

### 単体テストの観点

- `status` の出力で、待ちの行だけが `held` を持つ。`row_resumed` の後も（実装を始める前に conductor が落ちた行も待ちとして）`held` を持ち続け、`row_entered`（`implement`）の後に消える。`held.waiting` は読むときの最新の計画で求め直した待つ先で、`lanes set` で `touches` を合わせるとマーカーが消える
- `wait` が `lane_held` を 1 回返し、`--after` を進めた後は返さない
- 行が終わると `wait` が `lane_row_ended` を返す（耐久ワークフローの `row end`・conductor の `row end` のどちらでも）

## 手順書と契約（`parallel.md` ほか）

満たす決定: 決定 1・決定 7・決定 8・決定 10・決定 16〜19・決定 23〜25、受け入れ条件 13・14、#4088 の 7 点目（手順書の変更表が、範囲の外の #4091 の振る舞いを `parallel.md` に書かせていた）

手順書とコントラクトには、#4050 が提供する振る舞いだけを書く（決定 25）。

| ファイル | 変える中身 |
| --- | --- |
| `skills/development-workflow/references/parallel.md` | 知らせの表に `lane_held`（一覧を作り直し、待つ先を読む）・`lane_row_ended`（一覧を作り直す）・`relist_pending`（`ndf lanes idle refresh` を打ち、済めば知らせを閉じる。GitHub を読めないまま作り直しを待たないと決めたら、作り直さずに閉じる）を足す。節「空いた時間にやること」を足し、一覧を作り直す 4 つの時点・使い回しの条件（計画に変化が無く決まった秒を越えていなければ GitHub を読まない）・`pin`・`exclude` の基準（計画の目的に沿わない課題を外す・依存の先になる課題を先に出す）・割り当ては耐久ワークフローが行うこと・`refresh` が `work_stopped` で止まったら次の作り直しの時点で打ち直すことを書く。設計承認の回答を届ける前に `ndf lanes set <計画> <レーン> --touches <設計の結果の触るファイル>... --after <重なるレーン>... --reason <理由>` を打つこと（重なるレーンが無ければ `--after` を値無しで渡して空にする。合わせずに回答を届けても壊れないが、起動し直した行が `touches` の待ちで止まり、合わせた後にもう 1 回起動し直す）を書く（決定 8）。「耐久ワークフローがすること」の表に、待ちが解けたら既存の席のまま起動し直すこと（待つ行のラッパーは止めず、スロットを使ったまま待つ）・割り当て（一覧が残る間と、最後の行の終わりの後の作り直しが済むまでは計画を完了にしない）の行を足す。設計を直す手（確認の結果の `drift` を読み、続けるなら `next --drift-reviewed`、続けないなら行を中止して同じ課題の行を足す）を書く。節「7 つのフェーズ」を足し、フェーズと排他の表・順序の図・登録の求めを受けたときの手（設計文書から書く確定仕様のパスを決めて `--spec-paths` で登録する）・確定仕様化の待ちの読み方を書く。一覧を書けるのは人が始めたオーガナイザーの会話だけで、耐久ワークフローの起動経路と NDF が起動した AI の子からは断られることを書く（決定 23） |
| `skills/development-workflow/references/parallel-checks.md` | 「マシン全体の稼働中の数」に、待ちの行（実装・確定仕様化の待ち）と承認の回答を待つ行もラッパーが動いたまま稼働中に数えること（数え方は変えない）を書く |
| `skills/issue-plan-strategy/references/parallel-plan.md` | `after` の行を「スプリントの行では実装のフェーズを始める条件、開発ループの行では行を始める条件」に直す |
| `skills/development-workflow/SKILL.md`・`references/agent-layers.md`・`references/context-window.md` | 工程の並びを、Pull Request → クリーンアップ → デプロイ → 確定仕様化 → 検証 → 振り返り → 棚卸し に直す |
| `skills/plan-to-spec/SKILL.md` | 確定仕様化が実装の worktree を使わず、基のブランチから自分の worktree を作ること。書く確定仕様のパスを最初に決めること（計画の行では `--spec-paths` の登録に使う）。マージ・変更なし・再試行のそれぞれで自分の worktree とブランチを片付ける時点と再利用の条件（節「フェーズの表・順序・排他」の `plan-to-spec.json` の段落） |
| `docs/contracts/commands.md` | `ndf lanes idle`（`refresh`・`set`・`show`）、`status`・`wait` の結果の足したキーと知らせの種類、`ndf progress next` の `held`・`register`・`drift` と `--spec-paths`・`--drift-reviewed` |
| `contracts/schemas/io/lanes.args.schema.json` | `idle` の 3 つのサブコマンドの引数 |
| `contracts/schemas/io/progress.args.schema.json` | `next` の `--spec-paths`（1 つ以上のパスか `none`）・`--drift-reviewed <理由>` |
| `contracts/domains/env.json`・`docs/contracts/env.md` | `NDF_LANES_RUN` の行を足し、`ndf check --write-spec` で `env.md` を作り直す |
| `docs/glossary/glossary.json`・`docs/glossary.md` | 設計文書の「用語」の 10 語を並列の計画のコンテキストへ足し、`ndf records glossary render` で作り直す |

## 範囲の外（この文書では作らないもの）

**次の仕組みは #4050 で作らない。** この文書のどの節にも、これらの関数・事象・欄は無い。#4050 は、これらの仕組みが触るはずだった今の部品を、今の形のまま使う（右の列）。

| 仕組み | 持つ課題 | #4050 での形 |
| --- | --- | --- |
| 待つ行のラッパーを止めて席を返し、上限の判定を通して取り直す（事象 `row_parked`・`row_seated`・`row_unparked`・`row_stopped`、`park_lane`・`seat`・`unpark`・`regate`・`gate_wait`・`Launch.fail_key`） | #4091（#4171 の設計まで保留。設計文書の決定 15） | マシン全体の数（`lane/machine.py` の `lanes_of`・`count`・`held_seats`）と起動し直しの入力（`lane/launch.py` の `resume_commands`）は変えない。待つ行はラッパーが動いたまま稼働中に数える |
| 承認ゲートの回答を待つ間に同じ行の後ろの工程を流す（事象 `row_idle`・`row_active`・`row_left`・`gate_presented`、`claim_relaunch`・`Env.recheck`・`asking.pending`） | #4210（2026-11-29 に「やらない」として閉じた。設計文書の決定 21） | 回答を待つ間は今のとおり別の工程を始めない。`gate/asking.py`・`gate/entry.py` は変えない |
| 検証と棚卸しをオーガナイザーがまとめて割り当てる（事象 `batch_claimed`・`batch_closed`・`delegate_answered`、`request_opened` の `lane-verify`・`lane-backlog`、`ndf lanes batch`・`Env.delegate`） | #4211（2026-11-29 に「やらない」として閉じた。設計文書の決定 21） | 検証と棚卸しは今のとおりレーンの conductor が排他なしで流す |
