# レーンの行: その行のスプリントを指す ID だけで始め、どのスプリントも指さない ID で残った行を CLI で直せるようにする詳細設計（#4685）

元の設計書: [issue-4685-design.md](./issue-4685-design.md)。タスクの分け方（文中の「Task <番号>」）は実装計画 [issue-4685-plan.md](./issue-4685-plan.md) にある。

この詳細設計では、行のスプリントを指す ID を渡したときだけ行を始められるようにし、どのスプリントも指さない ID で残った行を CLI で直せるようにする。

並列開発計画は、レーンの並びである。レーンは、作業を 1 件ずつ順に流す「行」の並びを持つ。これまで、行を始める際は、その行のために決まった名前で作ったスプリント（以下「行のスプリント」）の ID を渡す手順だったが、NDF は渡された値を検証せずに記録していた。このため、旧版が書いた行の記録には、行のスプリントを指さない値が残っていることがある。この変更では、行を始めるときに渡された ID を、記録する前に検証する。旧版が記録した ID は一括で書き換えない。代わりに、行を終える・回答を記録する・閉じるなどの操作でその ID を使うたびに、その行のスプリントを指すことを確かめる（「行の検索と行を終える処理」の `sprint_row`）。

この文書で使う語は次のとおりである。

| 語 | 意味 |
| --- | --- |
| `organizer`（オーガナイザー） | 利用者と会話し、並列開発計画の全体を進める AI。復旧のコマンドを打てるのはこの役割だけである。人の承認を会話で受け取れるためである |
| `conductor` | 1 つのレーンの作業を進める AI |
| `workflow` | 耐久ワークフロー（レーンの起動・見守り・再開を、落ちた後も記録から続ける自動処理）と、その見守りプロセス |
| 承認の印 | 復旧のコマンドの `--by` の値（`human` だけ）。`RowChange.by` で運ぶ |
| 承認の記録 | 承認した人と承認の回答への参照（`--approver`・`--approval-ref` から組む `approval`） |
| 復旧の印 | 復旧のコマンドが書いた `row_ended` の payload の `recovery`。通常の終わりと見分けるために付ける |
| 口 | 呼び出し元が引数で渡す関数（フック）。読み込みの向きの都合で直接呼べない処理を、呼べる側が組んで渡す |
| 旧版 | この変更より前の NDF（11.3.1 以前） |
| 終わりの取りこぼし | 記録された ID が行のスプリントを指し、スプリントは終わったのに、行が実行中のまま残ること |

## モジュールマップ

触るファイルは次のとおりである（`*` は新設の関数を持つファイル。新設のファイルは、停止理由の契約の JSON だけである）。

```text
plugins/ndf/
├── contracts/workflow/progress.json          事象 row_reattached を足す
├── contracts/causes/stop_*.json              席つきの停止の停止理由 3 つ（新設のファイル）
├── contracts/schemas/io/lanes.args.schema.json  生成物（ndf check --write-spec）
├── contracts/schemas/io/lanes.result.schema.json  手書きの結果スキーマ。復旧の応答と --recovery の項目を足す
├── docs/contracts/commands.md                生成物（ndf check --write-spec）
├── docs/contracts/exit-codes.md              生成物（ndf check --write-spec）
├── skills/development-workflow/references/parallel.md  オーガナイザーの手順
├── src/ndf/core/places.py                  * 保存先のパスを、移し替えも作成もせずに求める
├── src/ndf/domains/loop/store.py           * ループの記録を、保存先の準備をせずに読む
└── src/ndf/progress/
    ├── store.py              * スプリントのステートマシンを ID・親と名前でまとめて読む
    ├── command.py              ndf progress new・cancel にレーンの口を通す
    ├── run.py                  完了の書き込みの前に口を打つ
    ├── gate/answering.py     * レーンの口を組む（lane_env の隣）
    ├── gate/entry.py           new・cancel をレーンの口つきで流す
    ├── lane/types.py         * 行のスプリントの名前と判定の型
    ├── lane/fold.py            復旧の印を行に覚える
    ├── lane/__init__.py      * 行のスプリントの判定・検索・開始・中止・付け直し
    ├── lane/launch.py        * 復旧の残りのコマンドを組む
    ├── plan/__init__.py        回答の宛先
    ├── plan/cli.py           * row end・resumed・cancel・reattach、lanes status --recovery
    ├── plan/status_view.py   * --recovery の欄を組む
    ├── plan/touches.py       * 復旧で中止した行の最後の観測、見守りの照合
    ├── plan/wait.py            ndf lanes wait の読み直しでの照合
    └── plan/wait_decide.py     照合の警告で待ちを終える判定と、次の wait への引き継ぎ
```

依存の向きは、下のモジュールの表の「依存する先」の列のとおりで、輪は無い。矢印 `A ← B` は、B が A を読み込むことを表す。

- `model` ← `store` ← `command` ← `run`
- `model` ← `lane.types` ← `lane.fold` ← `lane`（`lane` は `store`・`command` も読む）
- `lane` ← `lane.launch`（`lane.types`・`domains.loop.store` も読む）
- `lane` ← `plan`
- `lane`・`lane.launch` ← `plan.status_view`・`plan.touches`・`plan.wait`（`plan.touches` は `store`、`plan.wait` は `plan.wait_decide` も読む）
- `plan`・`lane`・`lane.launch`・`plan.status_view` ← `plan.cli`
- `lane`・`run` ← `gate.answering` ← `gate.entry`（`gate.entry` は `command` も読む）

`core.places` と `domains.loop.store` は、どちらも `ndf.progress` を読み込まない（`domains.loop.store` が読むのは `core.places`・`contracts`・`domains.loop.record_decide` で、その先の `domains.release` と `core` のモジュールも `ndf.progress` を読まないことを `grep` で確かめた）。このため、`lane.launch` と `plan.cli` から最上位で読み込んでも循環しない。

`command` と `run` は `lane` を読み込めない（`lane` が `command` を読み込むため）。このため、`ndf progress new`・`cancel` と完了の書き込みは、`gate` が組んだ口（関数）を引数で受けて `lane` を呼ぶ。既存の `run.Env.ended`（`gate.answering.lane_env`）と同じ渡し方である。

分け方の理由:

- 行のスプリントの名前 `sprint_name` を `lane/launch.py` から `lane/types.py` へ移す。`lane/launch.py` は `lane` を読み込むので、`lane/__init__.py` の判定から `launch` を呼ぶと循環する。名前の組み立ては 1 か所に保ち、`launch` は `types` から読む（決定 1。設計書の「行を始めるコマンドの並びが作るスプリント」）
- `gate/entry.py` と `gate/answering.py` は設計書の構成要素の表に無い。上の依存の向きのため、`ndf progress new`・`cancel` へレーンの口を渡す場所として触る（設計書の「設計の結果」の触るファイルにも足した）
- 新設のモジュールは作らない。どの関数も、今その責務を持つモジュールに置ける。新設のファイルは、1 種類 1 ファイルで置く決まりの停止理由の JSON だけである

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `contracts/workflow/progress.json` | 変更 | 事象の決まり | 無し | — | 事象 `row_reattached` |
| `contracts/causes/stop_not_started.json`・`stop_started.json`・`stop_unconfirmed.json` | 新設 | 席つきの停止の停止理由 | 無し | — | — |
| `src/ndf/progress/store.py` | 変更 | 進行の記録の DB | `model` | モジュール | `MachineRow`（新設）、`machines_by_id`（新設）、`machines_by_name`（新設）、`PLAN_LOCKS_KEY`（新設）、`borrow`（新設）、`transaction`・`run_within`（`borrow` を使う） |
| `src/ndf/progress/command.py` | 変更 | `ndf progress` の工程を流さないサブコマンド | `store` | モジュール | `LaneHooks`（新設）、`_cmd_new`（変更）、`_cmd_cancel`（変更）、`_append`（変更） |
| `src/ndf/progress/run.py` | 変更 | 工程を流すサブコマンド | `command` | `Env`・モジュール | `Env.ending`（欄を足す）、`append`（変更）、`_complete`（変更） |
| `src/ndf/progress/gate/answering.py` | 変更 | レーンへの口を組む | `lane`・`run` | モジュール | `lane_hooks`（新設）、`lane_env`（変更） |
| `src/ndf/progress/gate/entry.py` | 変更 | `ndf progress` の入口 | `answering`・`command` | モジュール | `progress_main`（変更） |
| `src/ndf/progress/lane/types.py` | 変更 | レーンの型と定数 | `model` | モジュール | `digest_of`（移す）、`sprint_name`（移す）、`OwnSprint`（新設）、`MissedEnd`（新設）、`SprintPlace`（新設）、`LaneRow.recovered`・`LaneRow.reattached`（欄を足す） |
| `src/ndf/progress/lane/fold.py` | 変更 | 事象の畳み込み | `types` | モジュール | `_row_from`（変更） |
| `src/ndf/progress/lane/__init__.py` | 変更 | レーンのステートマシンの書き込み | `store`・`command`・`types`・`fold` | モジュール | `lock_plan`・`own_sprints`（新設）・`names_own_sprint`（新設）・`RowChange`・`start_row`・`sprint_row`・`end_found`（新設）・`end_row`・`record_answer_at`（新設）・`record_answer`・`record_resumed`・`_mark`・`_locked_row`・`cancel_row`・`reattach_row`（新設）・`lock_sprint_plan`（新設）・`cancel_end`（新設）・`guard_new_sprint`（新設）・`_loop_guard`（新設）・`close_missed_end`（新設） |
| `src/ndf/progress/lane/launch.py` | 変更 | 行を始める・止めるコマンドの並び | `lane`・`types`・`domains.loop.store` | モジュール | `LoopSeen`（新設）、`loop_seen`（新設）、`RecoveryTarget`（新設）、`recovery_commands`（新設）、`sprint_name`・`_digest`（`types` から読む） |
| `src/ndf/core/places.py` | 変更 | 保存先のパス | 無し（変えない） | モジュール | `resolve`（引数 `migrate` を足す）、`migration_pending`（新設） |
| `src/ndf/domains/loop/store.py` | 変更 | ループの記録の保存先 | `places` | モジュール | `read_existing`（新設） |
| `src/ndf/domains/loop/cli.py`・`control_decide.py` | 変更 | `ndf loop start`・`stop` | `ndf.progress.lane`（既に `ndf.progress` を読む） | モジュール | `start --row` が計画の排他の中で行が実行中かを確かめる（「`cancel_row`」の節）、`stop` に `--row` を足す（「`launch.recovery_commands`」の節） |
| `src/ndf/domains/relay/hub.py`・`cli.py`・`tmux.py` | 変更 | リレーハブ | 変えない | モジュール | 起動の要求で席をセッションのユーザーオプション `@ndf_seat` に付ける（`tmux.new_session_args`）。`relay ls` に `--sessions` を足し、`session`・`session_seat` を載せる（`Tmux.session_seats`、新設）。`relay stop` に `--seat` を足す。付けたときは受付箱へ要求を書かず、`hub.stop_seated`（新設）が `hub.lock` を取り、tmux への 1 回の要求で席を照らしてから止め（`Tmux.stop_if_seat`、新設）、排他を解いてからラッパーの終了を待つ。停止理由 `stop_not_started`・`stop_started`・`stop_unconfirmed` を返す（「`launch.recovery_commands`」の節の「ラッパーの状態の判定」「席つきの停止はハブの排他の中で直接行う」） |
| `src/ndf/progress/plan/__init__.py` | 変更 | 計画のステートマシンの書き込み | `lane` | モジュール | `answered_row`、`answer_request` |
| `src/ndf/progress/plan/cli.py` | 変更 | `ndf lanes` | `plan`・`lane`・`launch`・`status_view` | モジュール | `_dispatch`、`_cmd_status`、`_row_change`、`_row_end`、`_row_resumed`、`_row_cancel`、`_row_reattach`（新設）、`_arg_by`（新設）、`_record_request_answer`、`_recovery_where`（新設）、`_recovery_view`（新設） |
| `src/ndf/progress/plan/status_view.py` | 変更 | `ndf lanes status` の出力 | `lane`・`launch` | モジュール | `RecoveryRead`（新設）、`recovery_reads`（新設）、`recovery_items`（新設） |
| `src/ndf/progress/plan/touches.py` | 変更 | 触る場所の観測 | `lane`・`store`・`launch` | モジュール | `_observed_rows`、`_sprint`、`_one_round`、`_recovered_finals`（新設）、`_missed_loop_ends`（新設） |
| `src/ndf/progress/plan/wait.py` | 変更 | `ndf lanes wait` の読み取り | `lane`・`launch`・`wait_decide` | モジュール | `read_seen`（終わりの取りこぼしの照合と読み直しを足す）、`wait`（照合の時機を `--missed-checked-at` と `wall` で測る）、`report`（`missed` を `warnings` へ写す）、`MISSED_END_INTERVAL`（新設） |
| `src/ndf/progress/plan/wait_decide.py` | 変更 | `ndf lanes wait` の判定 | 無し | `Seen`・モジュール | `Seen.missed`・`MissedNotice`（新設）、`done`（通知済みでない `held`・`failed` で終える）、`next_wait`（`--known-missed`・`--missed-checked-at` を付ける） |
| `skills/development-workflow/references/parallel.md` | 変更 | オーガナイザーの手順 | 無し | — | — |
| `docs/contracts/commands.md`・`docs/contracts/exit-codes.md`・`contracts/schemas/io/lanes.args.schema.json`・`contracts/schemas/io/relay.args.schema.json` | 変更 | 生成物 | 無し | — | — |
| `contracts/schemas/io/lanes.result.schema.json` | 変更 | `ndf lanes` の結果のスキーマ（手書き） | 無し | — | `metrics.replayed`、`items` の復旧の項目 |
| `tests/progress/test_lane.py` ほか設計書の「設計の結果」のテスト | 変更 | テスト | — | — | — |

## 行のスプリントの判定

満たす決定: 決定 1・決定 4、不変条件 I1・I2・I3、受け入れ条件 1・2

分け方の理由: DB を引く判定（`own_sprints`）と、読んだスプリントの記録だけで決まる判定（`names_own_sprint`）を分ける。行の検索は既にスプリントの記録を 1 件読んでいるので、追加の SQL を打たずに後者だけで I2 を確かめられる（決定 2 の「検索を 1 回にする」）。`--recovery` は多くの行をまとめて調べるので、前者は行の並びを受けて 1 回の SQL で引く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `sprint_name` | `lane/types.py` | 変更（移す） | `(plan: str, lane: str, row: str) -> str` | 行のスプリントの名前を組む（中身は変えない） |
| `digest_of` | `lane/types.py` | 変更（移す・改名） | `(*parts: str) -> str` | `launch._digest` を移す。ラッパーの名前と行のスプリントの名前が使う |
| `MachineRow` | `store.py` | 新設 | `NamedTuple(id, level, repo, name, parent_id, state: Optional[str])` | ステートマシンの記録と、全体の状態（スプリントは最後の全体の状態の事象、無ければ初期値） |
| `machines_by_id` | `store.py` | 新設 | `(conn, ids: Collection[str]) -> dict[str, MachineRow]` | ID の集まりのステートマシンを 1 回の SQL で読む。無い ID は返りに含めない |
| `machines_by_name` | `store.py` | 新設 | `(conn, pairs: Collection[tuple[str, str]]) -> dict[tuple[str, str], list[MachineRow]]` | （親の ID, 名前）の組の集まりに当たるスプリントのステートマシンを 1 回の SQL で読む |
| `OwnSprint` | `lane/types.py` | 新設 | `NamedTuple(name: str, found: Optional[MachineRow], candidates: tuple[MachineRow, ...])` | 行のスプリントの判定の結果。`found` は 1 つに決まったとき、`candidates` は 2 つ以上のとき |
| `own_sprints` | `lane/__init__.py` | 新設 | `(conn, view: PlanView, refs: Sequence[tuple[str, str]]) -> dict[tuple[str, str], OwnSprint]` | （レーン, 行のキー）の並びの行のスプリントを `machines_by_name` の 1 回で探す |
| `names_own_sprint` | `lane/__init__.py` | 新設 | `(view: PlanView, lane: str, key: str, machine: Mapping[str, Any]) -> bool` | 読んだスプリントの記録の階層・親・名前が、その行のスプリントのものかを SQL を打たずに判定する |

- `machines_by_id`・`machines_by_name`
  - 事後条件: 返す `state` は `model.table_state("sprint", …)` と同じ値になる（全体の状態の事象を `seq` の順に当てた最後の値）
  - 副作用: SELECT を 1 回だけ打つ。`ndf_progress_machines` と、`row_key IS NULL AND state IS NOT NULL` の事象を外部結合して読み、状態は Python で畳む。（親, 名前）の組の比べは `sa.tuple_(...).in_(...)` を使う（SQLite 3.15 以降と PostgreSQL の両方で使える）

`names_own_sprint` は、同じ親と名前でリポジトリのキーだけが違うスプリントが 2 つあるかを見ない。そうした組は、この変更の後は `ndf progress new` が作らせない（決定 7）。この変更の前の記録に残っていても、1 つの行が記録する ID は 1 つなので、検索で当たる行が 2 つになることは無い（I2 の「多くとも 1 つ」は保たれる）。2 つの候補の区別が要る `row start` と復旧のコマンドと `--recovery` は、`own_sprints` で候補をすべて読んで断る。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `own_sprints` | レーンが計画に無い | 引数の誤り | `_require_lane` | 呼び出し元へ返す（`model.Refused`） | `stopped` | 書いていないので再実行できる |
| `machines_by_id`・`machines_by_name` | DB の読み取りの失敗 | 接続・ロック | SQLAlchemy | 呼び出し元へ返す（既存の `store` の翻訳） | 既存のとおり | 読むだけなので再実行できる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `machines_by_id` | `store.read_machine`・`store.read_events_of_kind` | `grep -n "^def " store.py` | 使えない。`read_machine` は 1 件ずつ、`read_events_of_kind` は種類で絞るので全体の状態を引けない |
| `machines_by_name` | 同上 | 同上 | 使えない。親と名前で引く関数が無い |
| `own_sprints` | `launch.sprint_name` | `grep -rn sprint_name src` | 使う（`types` へ移して読む） |
| `names_own_sprint` | `sprint_row` の親の比べ | `lane/__init__.py` を読んだ | 使う。親の比べはそのまま残し、名前の比べを足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `machines_by_name` | 1 組で 1 件 | 空の入力で SQL を打たない。リポジトリのキーだけ違う 2 件が同じ組に並ぶ | 無い組は返りに含まれない |
| `machines_by_id` | 状態が `completed`・`cancelled`・初期値で正しい | 空の入力で SQL を打たない | 無い ID は返りに含まれない |
| `own_sprints` | 行ごとに `found` が 1 つ | 候補 0・2 つ | 計画に無いレーンで `Refused` |
| `names_own_sprint` | 正しい ID で真 | 接頭辞の無い名前・別のレーンの子・同じレーンの別の行の名前で偽 | 記録が `None` で偽 |

## 計画の排他（`lock_plan`）

満たす決定: 決定 7

分け方の理由: 取った計画を接続の記録に覚える処理を `lock_plan` の中に閉じる。呼び手は今のまま何度呼んでもよい。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `lock_plan` | `lane/__init__.py` | 変更 | `(conn, plan_id: str) -> None`（変えない） | 同じトランザクションで取った計画を `conn.info` に覚え、2 回目からは SQL を送らない |
| `lock_sprint_plan` | `lane/__init__.py` | 新設 | `(conn, sprint_id: str) -> Optional[SprintPlace]` | スプリントの親がレーンなら、その計画の排他を取り、排他を取るために読んだスプリントと親の情報を `SprintPlace` で返す。レーンの外なら何もせず `None` |
| `SprintPlace` | `lane/types.py` | 新設 | `NamedTuple(plan_id: str, lane: str, machine: MachineRow)` | スプリントの記録と、その親のレーン・計画。終端の後の行の選択（`sprint_row`・`end_row`）へ渡し、スプリントと親を読み直さない |

- `lock_plan`
  - 事後条件: `conn.info[store.PLAN_LOCKS_KEY]` が、取った計画の ID を持つ。キーはトランザクションごとに消す必要がある。消す処理は、接続を借りる `store` の側にまとめる（下の「内部のデータと定数」）
  - 副作用: PostgreSQL で最初の 1 回だけ `pg_advisory_xact_lock` を送る
  - セーブポイントの中の呼び出し: `conn.in_nested_transaction()` が真のときは、取った計画を `conn.info` に覚えない。PostgreSQL では、セーブポイントの後に取ったロックは、そのセーブポイントまで戻すと解放される（[PostgreSQL のロック仕様](https://www.postgresql.org/docs/current/explicit-locking.html#LOCKING-TABLES)）。覚えたまま戻すと、記録には排他が残るのに実際には外れており、次の呼び出しが SQL を送らずに進むためである。セーブポイントの外で既に取った計画は、セーブポイントの中では SQL を送らない（外で取ったロックは戻しても外れない）。排他をセーブポイントの外で取ることを求める呼び手（`close_missed_end`）は、セーブポイントを開く前に取る

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `PLAN_LOCKS_KEY` | 定数 | `store.py` | `"ndf.plan_locks"`（`conn.info` のキー） |
| `borrow` | 関数（新設） | `store.py` | `(engine) -> ContextManager[Connection]`。`engine.begin()` で接続を借り、返す前（成功・失敗とも）に `conn.info.pop(PLAN_LOCKS_KEY, None)` を打つ |

`conn.info` は SQLAlchemy の接続ごとの辞書で、プールへ戻すと消えない。取り残すと、次のトランザクションで排他を取らずに進む。このため、キーと消す処理は、接続を借りる下の層の `store.py` に置く。`lane` は `store` を読み込んでキーを参照し、`store` は `lane` を読み込まない（Value 9 の「下の層は上の層を読まず、依存の輪が無い」）。接続を借りる経路は `store.transaction`（`retrying_transaction` もこれを使う）と `store.run_within`（見守りの照合が締め切り付きで使う）の 2 つで、どちらも `engine.begin()` を直接呼ぶ代わりに `borrow` を使う。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 行の開始・中止・付け直し、書く経路の行の検索、スプリントの作成・完了・中止 | 計画のレーンの事象と、行のスプリントのステートマシン | 最初に `lock_plan`（PostgreSQL は advisory lock、SQLite は書くトランザクションが 1 つ） | トランザクションの終わりで外れる。中断すれば何も確定しない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `lock_plan` | PostgreSQL の方言を模した接続で、完了 1 件の間に送る排他の SQL が 1 回 | 別の計画は別に取る。トランザクションを閉じた後は取り直す。セーブポイントの中で初めて取った計画は `conn.info` に残らず、セーブポイントを戻した後の呼び出しが SQL を送り直す。セーブポイントの外で取った計画は、中で呼んでも SQL を送らない | 無し |
| `lock_sprint_plan` | 親がレーンのスプリントで計画の ID を返し排他を取る | 親が無い・親がレーンでないで `None`、SQL の排他を送らない | 無いスプリントの ID で `None` |

## 行の検索と行を終える処理

満たす決定: 決定 2・決定 10、不変条件 I2、受け入れ条件 3・5・6

分け方の理由: 「探す」（`sprint_row`）と「見つけた行を終える」（`end_found`）と「見つけた行へ回答を書く」（`record_answer_at`）を分ける（決定 2）。`end_row`・`record_answer`・`record_resumed` は返り値を変えずに組み合わせて呼ぶ。CLI・回答の宛先・復旧・見守りの照合の 4 か所は、選んだ行を `end_found` か `record_answer_at` へ直接渡す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `sprint_row` | `lane/__init__.py` | 変更 | `(conn, sprint_id: str, lock: bool = False, place: Optional[SprintPlace] = None) -> Optional[tuple[str, str, LaneRow]]` | `lock` が真なら計画を特定した後に排他を取ってからレーンを読み、記録された ID が一致し `names_own_sprint` が真の行だけを返す。`place` があれば、スプリントと親を読まずにその値を使い、レーンの行だけを排他の中で読む |
| `end_found` | `lane/__init__.py` | 新設 | `(conn, found: tuple[str, str, LaneRow], outcome: str, actor: str, payload: Optional[dict] = None, reason: Optional[str] = None) -> Optional[dict[str, Any]]` | 選んだ行が実行中なら `row_ended` と（計画が終わっていなければ）`lane_row_ended` を書き、次に始める行を返す。`reason` は `row_ended` の `EventDraft.reason` に入れる |
| `end_row` | `lane/__init__.py` | 変更 | `(conn, sprint_id, outcome, actor, place: Optional[SprintPlace] = None) -> Optional[dict]` | `sprint_row(lock=True, place=place)` と `end_found` を呼ぶ。返り値の約束は変えない |
| `record_answer_at` | `lane/__init__.py` | 新設 | `(conn, found: tuple[str, str, LaneRow], answer: dict, actor: str) -> int` | 選んだ行へ `row_answered` を書く |
| `_mark` | `lane/__init__.py` | 変更 | 変えない | `sprint_row(lock=True)` で探す |
| `_locked_row` | `lane/__init__.py` | 変更 | 変えない | 排他の外の `sprint_row` は計画の ID を知るためだけに使い、排他を取った後に読み直した行が同じ ID を持ち `names_own_sprint` が真のときだけ返す |

- `sprint_row`
  - 事前条件: `lock` が真のときは、書くトランザクションの中で呼ぶ
  - 事後条件: 返す行の `sprint_id` は引数の ID に等しく、その ID はその行のスプリントを指す
- `end_found`
  - 事後条件: 行が実行中だったなら、行は `outcome` で終わっている。終わっていた行には何も書かない（2 回目の `row end` が `ok` のままになる）
  - 副作用: `checked_write` と `store.append_latest`

`end_found` の `payload` と `reason` は、復旧の中止が `row_ended` に記録を足すための引数である。`payload` には `recovery`・`by`・`caller`・`approval` を足し、`reason` には利用者が承認した中止の理由（`change.reason`）を渡す。理由は payload ではなく事象の理由の欄（`EventDraft.reason`）に入れる。ほかの事象と同じ欄に置けば、`_last_recovery` が読んだ事象の `reason` と要求の理由をそのまま比べられ、監査の読み手も同じ欄を読むだけで済むためである。通常の終わりは `payload`・`reason` とも `None` で、今と同じ `{"sprint_id": …}` だけを書く。

`begin_implementation` は変えない。排他の外の `sprint_row` は下調べで、書く行は `_begin_locked` が `_locked_row` で選び直す（決定 2）。`_locked_row` の確かめが変わるだけである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `sprint_row` | 行が無い | 計画の外のスプリント、誤った ID の行 | 関数の中 | `None` を返す | 呼び手による | 書いていない |
| `end_row` | 行が無い | 同上 | `sprint_row` | `None` を返す（受け入れ条件 6） | 計画の外の完了は止まらない | 書いていない |
| `end_found` | 計画の決まりの違反 | 既存の I12a など | `checked_write` | 呼び出し元へ返す（`Refused`） | `stopped` | トランザクションごと戻る |
| `_locked_row` | 排他の中で読み直した行が ID を持たない | 付け直しが先に確定した | 関数の中 | `None` を返す（計画の外と同じ） | 既存のとおり | 書いていない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `sprint_row` | 正しい ID で行を返す | 前の終わった行が次の行のスプリントの ID を記録した並びで、次の行だけを返す | 誤った ID の行に `None`。`lock=True` で計画の排他を読みより先に取る |
| `end_row` | 完了・中止を写し次の行を返す。2 回打っても `row_ended` は 1 件 | 計画が中止なら `lane_row_ended` を書かない | 計画の外で `None` |
| `end_found` | 実行中の行を終える | 終わった行に書かない | 違反で `Refused` |
| `record_answer_at` | 選んだ行へ書く | 無し | 実行中でない行で `Refused`（決まり） |
| `_locked_row` | 実装の開始で排他の中の行を返す | Git の取得が排他の外で呼ばれる | 付け直し後の旧い ID で `None` |

## `start_row`

満たす決定: 決定 1・決定 7、不変条件 I1、受け入れ条件 1・2・5

分け方の理由: 確かめをドメインの関数の中に置き、CLI の外から呼んでも同じく断る（決定 1）。断る文の組み立ては `row start` と復旧の付け直しで共有するので `_own_refusal` に分ける。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `start_row` | `lane/__init__.py` | 変更 | `(conn, plan_id, lane, key, sprint_id) -> list[str]`（変えない） | 最初に `lock_plan` を取り、既存の確かめの後に、`sprint_id` がその行のスプリントで終わっていないかを `own_sprints` で確かめる |
| `_own_refusal` | `lane/__init__.py` | 新設 | `(lane: str, key: str, own: OwnSprint, sprint_id: str) -> Optional[str]` | `sprint_id` がその行のスプリントで終わっていなければ `None`、そうでなければ断る文 |

`_own_refusal` は新設だが、`start_row` と `reattach_row` が同じ文を返すための内部の関数で、外から呼ばない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `start_row` | 行のスプリントが無い | `ndf progress new` を打っていない | `_own_refusal` | `Refused` | `stopped`。summary に「行のスプリント `<名前>` が無い」 | 書いていない。作ってから打ち直せる |
| `start_row` | 行のスプリントを決められない | 同じ親と名前の候補が 2 つ以上 | 同上 | `Refused` | `stopped`。summary に候補の ID の並び | 書いていない。利用者へ戻す |
| `start_row` | ID が行のスプリントを指さない | 名前・別の行・別のリポジトリの ID | 同上 | `Refused` | `stopped`。summary に「渡すべき ID: `<行のスプリントの ID>`」 | 書いていない。正しい ID で打ち直せる |
| `start_row` | 行のスプリントが終わっている | 開始の前に中止された | 同上 | `Refused` | `stopped`。summary に終わり方 | 書いていない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `start_row` | 正しい ID で実行中になる。`sprint_row` を呼ばない（数える差し替え） | 候補 2 つで断り候補を載せる | 上の表の 4 つで `stopped`、行は未着手のまま、レーンの事象は増えない |

## `cancel_row`

満たす決定: 決定 3・決定 4・決定 6・決定 9・決定 10、不変条件 I3・I4、受け入れ条件 7・9

分け方の理由: 呼び出し元の役割と承認の印は `RowChange` に欄を足して運ぶ。これで `cancel_row` のシグネチャは変わらず、未着手の行を中止する既存の呼び手（計画の組み換え・承認ゲートの持ち越し）を触らずに済む。I4 と打ち直しの判定は `reattach_row` と共有するので `_recovery_guard`・`_last_recovery` に分ける。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `RowChange` | `lane/__init__.py` | 変更 | `dataclass(actor, reason=None, index=None, caller: Optional[str] = None, by: Optional[str] = None, loop: Optional[Callable[[str, Collection[str]], LoopSeen]] = None, approval: Optional[dict[str, Optional[str]]] = None)` | 呼び出し元の役割と承認の印と、承認の記録への参照と、開発ループの状態を読む口を運ぶ |
| `_loop_guard` | `lane/__init__.py` | 新設 | `(lane: str, row: LaneRow, ids: Collection[str], change: RowChange) -> None` | 開発ループの行を閉じる操作で、ループが「未作成」か「停止済み」でなければ `Refused` |
| `cancel_row` | `lane/__init__.py` | 変更 | `(conn, plan_id, lane, key, change) -> Optional[dict[str, Any]]` | 最初に `lock_plan`。未着手の行なら今のとおり `row_cancelled` を書いて `None`。それ以外は I4 → 打ち直し → I3 → 行のスプリントの順に確かめ、実行中の行を `end_found` で中止にして「復旧の応答」を返す |
| `_recovery_guard` | `lane/__init__.py` | 新設 | `(lane: str, row: LaneRow, change: RowChange) -> None` | 呼び出し元が `organizer` で、`by` が `human` で、`approval` に `approver` と `answer` があり、`route` が決まっているのでなければ `Refused`（I4） |
| `_last_recovery` | `lane/__init__.py` | 新設 | `(conn, view: PlanView, lane: str, key: str, kind: str) -> Optional[model.Event]` | 行の最後の復旧の事象（`row_reattached` か、復旧の印つきの `row_ended`）を読む |
| `_recovery_answer` | `lane/__init__.py` | 新設 | `(conn, plan_id, lane, key, seq: int, replayed: bool) -> dict[str, Any]` | 「復旧の応答」（`row`・`seq`・`sprint_id`・`state`・`next_row`・`replayed`）を今の行から組む |

`cancel_row` の返り値の型を `None` から `Optional[dict]` へ変えるのは、実行中の行の中止だけが「復旧の応答」を返すためである。未着手の行の中止は `None` を返し、既存の呼び手は返り値を読まないので変わらない。

`RowChange.loop` は、開発ループの行を閉じる前にループの状態を読む口である。CLI の `_row_change` が `launch.loop_seen` を作業場所で包んで渡す。`lane` は作業場所を知らないので、口として受ける。口が `None`（CLI を通らない呼び出し）で開発ループの行を閉じようとすると、ループの状態を確かめられないので断る。`_loop_guard` は次のとおりに判定する。`ids` は、行に記録された ID と行のスプリントの ID である。

| ループの状態（`LoopSeen.status`） | 意味 | 閉じる操作 |
| --- | --- | --- |
| `absent` | ループの記録が無い（作られていない） | 通す |
| `stopped` | ループが止まっている | 通す |
| `running` | 止まっていないループが、`ids` のどれかに結び付いている | `Refused`。summary に `ndf loop stop` を先に打つこと |
| `foreign` | 止まっていないループが、`ids` のどれにも結び付いていない（同じ名前の別の作業） | `Refused`。summary に、ループが別の作業に結び付いていて対象を確定できないこと |
| `unreadable` | ループの記録を読めない | `Refused`。summary に、ループの状態を読めないこと |

閉じる操作は、実行中の行への `row cancel` と、付け直し先が終わっている `row reattach`（行も終える）である。付け直し先が動いている `row reattach` は行を閉じないので、`_loop_guard` を呼ばない。この判定は `_recovery_guard` と I4 の後、ほかの判定の前に、計画の排他の中で行う。

ループの記録はファイルで、計画の排他とは別の錠（`record.lock`）で守られる。このままでは、「未作成」と判定した直後にループが始まり、行だけが終わる隙が残る。既存の `--takeover` はループ側の結び付きしか見ず、行がまだ実行中かを確かめないので、この隙を閉じない。このため、行に結び付けてループを始める `ndf loop start --row <ID>`（`--takeover` を含む）は、次の順で行が実行中かを確かめてから始める。

1. ループの記録の排他（`record.lock`）を取る
2. 進行の記録の DB で、`lane.lock_sprint_plan(conn, ID)` により計画の排他を取る
3. 手順 2 が返した `SprintPlace` を渡して `sprint_row(conn, ID, lock=True, place=place)` で行を選び（スプリントと親を読み直さない）、行が実行中でなければ、何も追記せずに断る（「行は終わっている」）。レーンの外のスプリント（`lock_sprint_plan` が `None`）は今のとおり確かめずに進む
4. ループの記録へ `LEASE_TAKEN`・`ROW_BOUND` を追記してから、計画の排他（DB のトランザクション）を閉じ、ループの記録の排他を放す

復旧の側は、計画の排他を取った後にループの記録を読み、行を終える。どちらも計画の排他を取るので、順は 2 通りに限られる。

| 先に計画の排他を取った側 | 結果 |
| --- | --- |
| ループの開始 | 排他を放す前に追記するので、後から読む復旧はループを `running` と読み、断る |
| 復旧 | ループの開始は排他を待ち、復旧が確定した後に行を読むので、終わった行を見て断る |

復旧の側はループの記録の排他を取らないので、2 つの排他を逆の順に取り合うことは無い。ループの開始は DB を 1 回開くが、ループを始めるのは行の開始と再開のときだけで、回数は行ごとに 1 回程度である。`domains/loop/cli.py` は既に `ndf.progress` を読み込んでおり、`ndf.progress` から `domains.loop.cli` への読み込みは無いので、循環しない。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `cancel_row` | 未着手 | `row_cancelled` を書き `None`（今のとおり。役割と承認の印を見ない） |
| `cancel_row` | 未着手でない、かつ `_recovery_guard`（I4）を満たさない。役割が `organizer` でない、`by` が `human` でない、`approval` に `approver` か `answer` が無い、`--approval-ref` の形から `route` が決まらない、のどれか | `Refused`（ほかの判定より先。初回も打ち直しも同じ。前回の内容を載せない） |
| `cancel_row` | 終わった行で、最後の `row_ended` が復旧の印つきで、理由と承認の印が同じ | 書かずに応答（`replayed` 真、`seq` は初回） |
| `cancel_row` | 終わった行で、復旧の印つきだが理由か承認の印が違う | `Refused`。summary に前回の `seq`・理由・承認の印 |
| `cancel_row` | 終わった行で、復旧の印が無い | `Refused` |
| `cancel_row` | 実行中で、記録された ID が実在するスプリントのステートマシン（`MachineRow.level` が `sprint`）を指す | `Refused`。行のスプリントを指すなら `ndf progress cancel` の手順、指さないなら「この変更の範囲で直す手段が無い」（決定 4） |
| `cancel_row` | 実行中で、記録された ID がどのスプリントも指さず、行のスプリントが 1 つある | `Refused`。summary に `row reattach` と打ち切りの手順 |
| `cancel_row` | 実行中で、記録された ID がどのスプリントも指さず、候補が 2 つ以上 | `Refused`。summary に候補の ID |
| `cancel_row` | 実行中の開発ループの行で、`_loop_guard` が断る | `Refused`（ループの状態の表のとおり） |
| `cancel_row` | 実行中で、記録された ID がどのスプリントも指さず、行のスプリントも無い | `end_found(..., CANCELLED, "conductor", {"sprint_id", "recovery": True, "by", "caller", "approval"}, reason=change.reason)`、応答（`replayed` 偽） |

この順は決定 6（役割を先に）と決定 9（打ち直しを次に）に従う。打ち直しの比べは、`_last_recovery` が読んだ `row_ended` の事象の `reason` の欄と payload の `by` を、要求の `change.reason`・`change.by` と比べる。記録された ID の実在は `machines_by_id`、行のスプリントは `own_sprints` で読み、どちらも 1 回の SQL である。

「記録された ID が実在するスプリントを指す」は、`machines_by_id` が記録された ID の `MachineRow` を返し、その `level` が `sprint` であることを指す（受け入れ条件 9・I3）。`machines_by_id` は計画やレーンのステートマシンも返すため、実在だけで断ると、計画やレーンの ID が誤って記録された行を復旧できなくなる。`level` が `sprint` でない `MachineRow` が返った行は、記録された ID がどのスプリントも指さない行として扱い、行のスプリントの判定へ進む。`reattach_row` と `--recovery` の `recorded_exists` も同じ条件で判定する。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `cancel_row` | 上の表の `Refused` の行 | 表のとおり | 関数の中 | 呼び出し元へ返す | `stopped`（終了コードは既存の `Refused` と同じ） | 書いていない。条件を直して打ち直せる |
| `cancel_row` | 計画の決まりの違反 | 既存の決まり | `checked_write` | `Refused` | `stopped` | トランザクションごと戻る |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `cancel_row` | 行のスプリントが無い実行中の行が中止になり、`lane_row_ended` と、復旧の印・承認の印が残る。保存した `row_ended` の事象を読み、`reason` の欄が要求の理由に等しい。記録された ID が実在する計画かレーンのステートマシンを指す行も、行のスプリントが無ければ中止になる | 中止した計画では `lane_row_ended` を書かない。同じ理由の打ち直しで `replayed` 真・同じ `seq`、事象が増えない | 役割・承認の印の不備（実行中・打ち直しとも前回の内容を載せない）、実在するスプリントの ID、行のスプリントあり、候補 2 つ、印の無い終わった行、保存した事象と理由の違う打ち直しで `Refused` |
| `_recovery_guard` | `organizer`・`human`・承認者と回答の参照ありで通る | 無し | `conductor`・`workflow`・承認の印が無い・承認者か回答の参照が無いで `Refused` |
| `_loop_guard` | `absent`・`stopped` で通る | 付け直し先が動いている `row reattach` では呼ばれない | `running`・`foreign`・`unreadable`・口が `None` で `Refused`、事象が増えない |
| `ndf loop start --row`（`domains/loop/cli.py`） | 実行中の行に結び付けて始められる。初回の起動（`--row`）と引き継ぎ（`--row … --takeover`）のどちらでも、スプリントと親を読む SQL は `lock_sprint_plan` の 1 回ずつだけ（数える差し替え） | レーンの外のスプリントの ID は今のとおり確かめずに始める | 終わった行の ID で断り、ループの記録に追記しない。復旧のトランザクションが計画の排他を持つ間に始めると、復旧の確定を待ってから断る（2 つのスレッドで順を作る） |

## `reattach_row`

満たす決定: 決定 3・決定 4・決定 5・決定 6・決定 7・決定 9・決定 10、不変条件 I1・I3・I4、受け入れ条件 8・9

分け方の理由: 付け直しの本体と、付け直し先が終わっていたときに行を閉じる処理と、計画にだけ残った回答を届け直す処理を分ける。後の 2 つは打ち直しの分岐からも呼ぶためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `reattach_row` | `lane/__init__.py` | 新設 | `(conn, plan_id: str, lane: str, key: str, sprint_id: str, change: RowChange) -> dict[str, Any]` | 最初に `lock_plan`。I4 → 打ち直し → 実行中か → I3 → I1 の順に確かめ、`row_reattached` を書き、付け直し先の状態に合わせて閉じるか回答を届け直し、「復旧の応答」を返す |
| `_close_if_ended` | `lane/__init__.py` | 新設 | `(conn, found: tuple[str, str, LaneRow], machine: MachineRow, actor: str) -> bool` | 行が実行中で付け直し先が完了か中止なら、`end_found` で同じ終わり方にして真を返す |
| `_redeliver_answer` | `lane/__init__.py` | 新設 | `(conn, view: PlanView, found: tuple[str, str, LaneRow], previous: str) -> Optional[int]` | 計画にだけ記録された回答のうち最も新しい 1 件を、付け直し先の ID で `row_answered` として書く（決定 5） |

- `reattach_row`
  - 事前条件: CLI が `caller_actor` の値を `change.caller` に入れる
  - 事後条件: 行の `sprint_id` は付け直し先で、開始の番号と時刻は変わらない。付け直し先が終わっていれば行も同じ終わり方である
  - 副作用: レーンへ `row_reattached`（書き手 `conductor`、理由必須、payload は `sprint_id`・`previous_sprint_id`・`by`・`caller`・`approval`）。続けて `row_ended` と `lane_row_ended`、または `row_answered`
- `_redeliver_answer`
  - 対象: 計画の `request_answered` のうち、次をすべて満たすもの
    - payload の `lane` がこの行のレーンで、`row` がこの行のキーである。行のキーはレーンの中で付ける番号なので、`row` だけでは別のレーンの同じキーの行と区別できない
    - payload の `sprint_id` が `previous` に等しい
    - この行に同じ `request` の `row_answered` が無い
    - リクエストが閉じていない
  - 書き手: `organizer`（`row_answered` の既存の書き手。決まりを変えないため）

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `reattach_row` | `_recovery_guard`（I4）を満たさない。役割が `organizer` でない、`by` が `human` でない、`approval` に `approver` か `answer` が無い、`--approval-ref` の形から `route` が決まらない、のどれか | `Refused`（ほかの判定より先。初回も打ち直しも同じ。前回の内容を載せない） |
| `reattach_row` | 最後の `row_reattached` と付け直し先・理由・承認の印が同じ、行が実行中で付け直し先が終わっている | 開発ループの行なら、先に `_loop_guard` を呼ぶ。断られたら `Refused`（`row_ended` を書かない。ループの状態の表のとおり）。通るか、スプリントの行なら `_close_if_ended`、応答（`replayed` 偽、`seq` は初回） |
| `reattach_row` | 同じ内容の打ち直しで、上に当たらない | 書かずに応答（`replayed` 真、`seq` は初回） |
| `reattach_row` | 内容の違う打ち直し | `Refused`。summary に前回の `seq`・付け直し先・理由・承認の印 |
| `reattach_row` | 行が実行中でない | `Refused` |
| `reattach_row` | 記録された ID が実在するスプリントのステートマシン（`MachineRow.level` が `sprint`）を指す | `Refused`（決定 4）。計画やレーンのステートマシンを指すだけなら断らず、次の判定へ進む（「`cancel_row`」の節） |
| `reattach_row` | `_own_refusal` が文を返す（終わっていることは除く） | `Refused`（I1） |
| `reattach_row` | 開発ループの行で付け直し先が終わっていて（打ち直しの閉じる分岐を含む）、`_loop_guard` が断る | `Refused`（`cancel_row` のループの状態の表のとおり） |
| `reattach_row` | 初回で、付け直し先が終わっている | `row_reattached`、`_close_if_ended` |
| `reattach_row` | 初回で、付け直し先が動いている | `row_reattached`、`_redeliver_answer` |

付け直しは、付け直し先が終わっていても受ける。I1 の「実行中にするときは終わっていない」は行を実行中にする `row start` の条件で、付け直しは行の終わりを写すためにも使うためである（決定 3 の打ち切りの並び）。このため `_own_refusal` は「終わっている」を断る理由に含めるかを引数で選ばない。`reattach_row` は `_own_refusal` を呼んで断る文を受け取るが、断るかどうかは、返った `OwnSprint` の `found` と `sprint_id` の一致だけで決める（終わっていることを理由とする文では断らない）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `reattach_row` | 上の表の `Refused` の行 | 表のとおり | 関数の中 | 呼び出し元へ返す | `stopped` | 書いていない。`--recovery` を打ち直して続ける |
| `reattach_row` | 計画の決まりの違反 | 既存の決まり | `checked_write` | `Refused` | `stopped` | トランザクションごと戻る |
| `_redeliver_answer` | 届け直す回答が無い | 旧版（この変更の前の NDF）で回答が無かった | 関数の中 | `None` を返して続ける | 無し | 無し |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 付け直しと、付け直し先のスプリントの完了・中止（新版） | 行の状態と付け直し先の終端 | どちらも最初に計画の排他を取る | 先に確定した側を後の側が読む。どの順でも行は終わり方をそろえる（決定 7） |
| 付け直しと、旧版の書き手の完了 | 同上 | 旧版は排他を取らない | 同じ `row reattach` の打ち直しか、新版の見守りの照合が閉じる（決定 7・決定 9） |
| 付け直しの打ち直し | 行の最後の `row_reattached` | 計画の排他 | 同じ内容なら書かずに初回の `seq` を返す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `reattach_row` | 動いている付け直し先で `sprint_id` が変わり開始の番号は変わらない | 付け直し先が完了・中止なら行も同じ終わり方。中止した計画で `lane_row_ended` を書かない。旧版の書き手を模した並びで打ち直すと閉じて `replayed` 偽。記録された ID が実在する計画かレーンのステートマシンを指す行も付け直せる | 役割・承認の印の不備、内容の違う打ち直し、実行中でない、実在するスプリントの ID、I1 を満たさない、開発ループの行で付け直し先が終わっていてループが止まっていない。旧版の書き手を模した並び（付け直しの後に旧版がスプリントだけを終えた）で開発ループの行を同じ内容で打ち直し、ループが `running` なら `Refused` で、`row_ended` と `lane_row_ended` が増えず行は実行中のまま |
| `_redeliver_answer` | 計画にだけある回答を 1 件届け直す | 閉じたリクエスト・行に届いた回答は届け直さない。別のレーンに同じ行のキーと同じ誤った ID の回答があり、そちらのほうが新しくても、対象のレーンの回答を届け直す | 対象が無ければ何も書かない |

## 回答の宛先

満たす決定: 決定 2、不変条件 I2

分け方の理由: 宛先の選び方は `answered_row` の 1 か所に置き、排他の中で選んだ行を `record_answer_at` へ渡す。承認ゲートの回答は、先に決めた宛先を `answer_request` の引数で渡して比べる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `answered_row` | `plan/__init__.py` | 変更 | `(conn, pid, rows, request) -> Optional[tuple[str, str, LaneRow]]` | 作業の ID（`sprint_state`）がある分岐は `sprint_row`（I2）で探し、見つけた行の計画の ID（返りの 1 つ目）が `pid` に等しいときだけ返す（今の比べを保つ）。無い分岐は実行中の行の記録された ID を `names_own_sprint` で確かめて選ぶ。返りは（計画の ID, レーン, 行） |
| `answer_request` | `plan/__init__.py` | 変更 | `(conn, pid, key, answer, expected: Optional[tuple[str, str]] = None) -> tuple[bool, bool]` | 行への記録が要るリクエストで宛先が決まらないか、`expected` と違えば、何も書かずに `Refused`。決まれば計画へ書き、`record_answer_at` へ選んだ行を渡す |
| `_record_request_answer` | `plan/cli.py` | 変更 | 変えない | 排他の外で決めた宛先（行のキー, スプリントの ID）を `answer_request` の `expected` へ渡す |

`answered_row` の返りに行を足すのは、`answer_request` が `record_answer_at` へ行を渡すためである。`record_answer_at` は渡された計画・レーン・行へそのまま書き、計画を確かめ直さない。このため、別の計画の行を宛先にしないことは `answered_row` の計画の ID の比べだけが守る。比べで外れたリクエストは宛先が決まらないとして扱い、`answer_request` は計画にもレーンにも書かずに断る。作業の ID が無い分岐で `names_own_sprint` を使うには、実行中の行のスプリントの記録を 1 件読む（`store.read_machine`）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `answer_request` | 宛先が決まらない | 行の ID が誤っている、実行中の行が無い | 関数の中 | `Refused` | `stopped`。summary に「行の ID が誤っていれば復旧してから回答し直す」 | 計画にもレーンにも書いていない。復旧の後に打ち直せる |
| `answer_request` | 宛先が `expected` と違う | 間に前の行が終わり次の行が始まった | 関数の中 | `Refused` | `stopped`。summary に「承認はスプリントに記録済みで、計画とレーンには書いていない」 | スプリントの承認は残る。`ndf lanes status` で確かめて閉じるか回答し直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `answered_row` | 両方の分岐で正しい行を返す | `release_ready` は `None` | 誤った ID の行で `None`。作業の ID が別の計画の行を指すと `None` |
| `answer_request` | 計画とレーンへ書き、`sprint_row` を呼び直さない | `release_ready` は計画にだけ書く。同じ回答の 2 回目は書かない | 宛先が決まらない・`expected` と違うで `Refused`、何も書かない。作業の ID が別の計画の行を指すリクエストで `Refused`、どちらの計画にもどちらの計画のレーンにも事象が増えない |

## `ndf progress new` とスプリントの終端の書き込み

満たす決定: 決定 7、受け入れ条件 6

分け方の理由: `command` と `run` は `lane` を読み込めない。このため、レーンへの口を `command.LaneHooks` に束ねる。`gate.answering.lane_hooks` が `lane` の関数で口を埋め、`gate.entry.progress_main` が渡す。完了の口は既存の `run.Env.ended` を使い、排他の口だけを `Env` に足す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `LaneHooks` | `command.py` | 新設 | `dataclass(creating: Callable[[Connection, Optional[str], str, str], None], ending: Callable[[Connection, str], Any], cancelled: Callable[[Connection, str, Any], Any])`。既定はどれも何もしない | スプリントの作成の前・終端を書く前・中止の後にレーンへ打つ口。`cancelled` は `ending` の返り値を 3 つ目の引数で受ける |
| `_cmd_new` | `command.py` | 変更 | 変えない | `create_machine` の前に、同じトランザクションで `hooks.creating(conn, parent, repo, name)` を打つ |
| `_cmd_cancel` | `command.py` | 変更 | 変えない | `_append` の書き込みの前に `hooks.ending`、後に `hooks.cancelled` を同じトランザクションで打つ |
| `_append` | `command.py` | 変更 | `(st, machine_id, build, before=..., after=...) -> list[int]` | 書く前と後に打つ口を受ける（既定は何もしない）。`before` の返り値を `after(conn, machine_id, 返り値)` へ渡す |
| `Env.ending` | `run.py` | 新設（欄） | `Callable[[Any, str], Any]`、既定は何もしない | 完了の終端を書く前に打つ口 |
| `Env.ended` | `run.py` | 変更（型） | `Callable[[Any, str, Any], Any]` | 3 つ目の引数で `Env.ending` の返り値を受ける |
| `append` | `run.py` | 変更 | `(st, machine_id, build, after=..., before=...) -> list[int]` | 書く前に `before` を打ち、その返り値を `after` へ渡す |
| `_complete` | `run.py` | 変更 | 変えない | `append(..., before=d.env.ending, after=d.env.ended)` で呼ぶ |
| `lane_hooks` | `gate/answering.py` | 新設 | `(cwd: Path) -> command.LaneHooks` | `guard_new_sprint`・`lock_sprint_plan`・`lane.cancel_end` で口を埋める。`cancel_end` へは `launch.loop_seen` を `cwd` で包んだ口を渡す |
| `lane_env` | `gate/answering.py` | 変更 | 変えない | `ending=lambda conn, mid: lane.lock_sprint_plan(conn, mid)` を足し、`ended` は受けた `SprintPlace` を `end_row(…, place=place)` へ渡す |
| `progress_main` | `gate/entry.py` | 変更 | 変えない | `new`・`cancel` を `lane_hooks(作業場所)` を足した引数で `command` へ渡す |
| `cancel_end` | `lane/__init__.py` | 新設 | `(conn, sprint_id: str, place: Optional[SprintPlace], loop: Callable[[str, Collection[str]], LoopSeen]) -> Optional[dict]` | スプリントの中止の後に行を終える。スプリントの行なら `end_row(…, CANCELLED, run.ACTOR, place)`。開発ループの行は、ループが `absent`・`stopped` のときだけ終え、それ以外（動いている・別の作業・読めない）は何も書かずに行を実行中のまま残す。最終の振る舞いは、この「`absent`・`stopped` のときだけ終える」である。ループの状態を読む部品（`loop_seen`）は実装計画の Task 6 で入るので、その前の途中の版（Task 4 を終えた時点）では、開発ループの行を常に実行中のまま残す |
| `guard_new_sprint` | `lane/__init__.py` | 新設 | `(conn, parent: Optional[str], repo: str, name: str) -> None` | 親がレーンなら計画の排他を取る。次のどちらかに当たれば `Refused`。(1) 名前が行のスプリントの名前に当たる行が未着手でない。(2) 同じ親と名前のスプリントが既にある |

- `_cmd_new`・`_cmd_cancel`
  - 事前条件: `a.lane_hooks` が無ければ `command.NO_LANE`（何もしない口）を使う。`gate.entry` を通らない呼び出し（テストなど）も今のとおり動く
- `guard_new_sprint`
  - 副作用: `parent` が `None` か、レーンでなければ何もしない（SQL は親の記録を 1 件読むだけ）。親がレーンなら、計画の排他を取った後に、計画の名前を得るための `read_plan` と、親のレーンの事象だけの `store.read_events(conn, 親の ID)` を 1 回ずつ読み、`fold_lane` で畳む。既存の `_lane_rows` は全レーンを読む（`read_view` を呼ぶ）ので使わない。名前の当たる行は、親のレーンの行の `sprint_name(計画, 親のレーン, 行のキー)` と比べて探す。行のスプリントの名前はレーンを含むので、ほかのレーンの行と当たることは無い。同じ親と名前の既存のスプリントは `machines_by_name` に 1 組だけ渡して読む。ほかのレーンの事象は読まない

この変更で、`ndf progress cancel` の中止の口が行を終えるようになる。このため、続けて conductor が打つ `row end --outcome cancelled` は、終わった行への 2 回目として `ok` を返す（決定 7）。`launch.cancel_commands` は変えない。

この中止の口が無条件に行を終えると、開発ループの行では、ループが動いている間に `progress cancel` を直接打ったとき、行だけが終わり、ループを残したまま後続の行が始まってしまう。このため `cancel_end` は、ループが止まっていることを確かめられたときだけ行を終える。確かめられなければ行を実行中のまま残す。その後の閉じ方は今と同じで、`launch.cancel_commands` の並び（`ndf loop stop` → `progress cancel` → `row end --outcome cancelled`）の最後の `row end` が閉じる。付け直した行なら、終わりの取りこぼしの照合（`close_missed_end`）もループが止まった後に閉じる。

終端の処理が計画の排他を取るために読んだスプリントと親（`SprintPlace`）は、終端の後の `end_row` へ渡す。`end_row` の `sprint_row` はスプリントと親を読み直さず、行の状態だけを排他の中で読む。読み直すと、通常のスプリントの完了 1 件につきスプリントを読む SQL が 1 回、親を読む SQL が 1 回増えるためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `guard_new_sprint` | 行が未着手でない | 行のスプリントを作り直そうとした | 関数の中 | `Refused` | `stopped`。summary に行の状態 | 何も作っていない |
| `guard_new_sprint` | 同じ親と名前のスプリントがある | 別のリポジトリのキーで作ろうとした | `machines_by_name` | `Refused` | `stopped`。summary に既にある ID | 何も作っていない |
| `_cmd_cancel` | 行の終わりの書き込みの違反 | 既存の決まり | `end_row` | トランザクションごと戻す | `stopped` | スプリントも中止されていない。打ち直せる |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| スプリントの作成と `row cancel` の「行のスプリントが無い」の判定 | 行のスプリントの有無 | どちらも計画の排他 | 判定の後に候補が現れない |
| スプリントの完了・中止と、付け直し・行の開始 | 行の状態と終端 | `ending` の口で計画の排他を終端の前に取る | 決定 7 のとおり |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `guard_new_sprint` | 未着手の行のスプリントを作れる | 親がレーンでなければ何もしない。レーンが 3 本の計画で、読むレーンの事象が親のレーンの 1 本だけ（読み取りを数える差し替え） | 実行中・終わった行の名前、同じ親と名前の既存（リポジトリのキー違い）で `Refused` |
| `_cmd_cancel` | 中止だけで行が中止になり、続く `row end --outcome cancelled` が `ok` | 計画の外のスプリントは今のとおり。開発ループの行で、ループが止まっていれば行が中止になる | 開発ループの行で、ループが `running`・`foreign`・`unreadable` なら、スプリントは中止になり行は実行中のまま残る |
| `end_row`（`place` つき） | 完了 1 件で、スプリントと親を読む SQL が `lock_sprint_plan` の 1 回ずつだけ（数える差し替え） | 無し | 無し |
| `_complete` | 親がレーンの完了で、終端を書く前に計画の排他を取る | 付け直し先を先に終えても後に終えても、行が同じ終わり方 | 無し |

## CLI の `row end`・`row resumed`・`row cancel`・`row reattach`

満たす決定: 決定 2・決定 3・決定 6、受け入れ条件 3・4・7・8・9・10

分け方の理由: 断る文は `row end` と `row resumed` で同じなので `_no_row` に置く。`row reattach` は既存の `_ROW_BY_PLAN` の表に 1 行足し、引数の組み立てを `_arg_by` で共有する。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_row_end` | `plan/cli.py` | 変更 | 変えない | `sprint_row(lock=True)` を 1 回だけ呼び、無ければ `_no_row` の文で `Refused`、あれば `end_found` |
| `_row_resumed` | `plan/cli.py` | 変更 | 変えない | `record_resumed` が `None` なら `_no_row` の文で `Refused` |
| `_no_row` | `plan/cli.py` | 新設 | `(sprint_id: str) -> str` | 「行を書かなかった。`sprint:<キー>:<名前>` の形のスプリントのステートマシンの ID を渡す」の文 |
| `_row_change` | `plan/cli.py` | 変更 | 変えない | `caller=caller_actor(os.environ)`・`by=getattr(a, "by", None)`・`approval`（`by` があるときだけ。下の「承認の記録への参照」）・`loop`（`launch.loop_seen` を作業場所で包んだ口。作業場所は `_dispatch` が `a.cwd` に置く）を足す。`by` は既存の `reason`・`index` と同じく、引数に無いサブコマンド（`row add`・`row move`）では `None` にする |
| `_row_cancel` | `plan/cli.py` | 変更 | 変えない | `cancel_row` が応答を返せばそれを結果の欄に、`None` なら今のとおり `row` を返す |
| `_row_reattach` | `plan/cli.py` | 新設 | `(a, conn, pid) -> dict[str, Any]` | `reattach_row` を呼び、「復旧の応答」を結果の欄に載せる |
| `_arg_by` | `plan/cli.py` | 新設 | `(p, required: bool) -> Any` | `--by`（`choices=["human"]`）と、承認の記録への参照の `--approver`・`--approval-ref`（どちらも文字列）を足す。`cancel` は 3 つとも任意、`reattach` は 3 つとも必須 |

承認の記録への参照（`approval`）は、Value 15 の「だれが・どの経路で承認し、何を行ったかが記録に残る」を満たすため、復旧の事象の payload に残す。`caller`（コマンドを打った役割）と `by`（人の承認があるという区分）だけでは、承認した人と、承認の回答をたどれないためである。承認した本人と回答の記録は、オーガナイザーが会話から引数で渡す。CLI を動かした OS のアカウントは、共有アカウントやサービスアカウントでは人を区別できないので、承認者とは別の欄（実行したアカウント）として残す。

| キー | 値 | 決め方 | たどれること |
| --- | --- | --- | --- |
| `approver` | 承認した人の名前（利用者の GitHub のログインなど、チームで人を区別できる名前） | 引数 `--approver`（`--by human` と一緒に必須） | 承認した本人 |
| `answer` | 承認の回答の記録への参照。会話での回答なら `<会話の ID>/<質問の tool_use の ID>`、GitHub のコメントなどで得た承認ならその URL | 引数 `--approval-ref`（`--by human` と一緒に必須） | 回答そのもの。会話の ID が環境に無い経路でも、この参照で回答にたどれる |
| `route` | 承認を得た経路。`conversation`（`--approval-ref` が `<会話の ID>/<質問の tool_use の ID>` の形）・`github`（`https://github.com/` で始まる URL）・`other`（ほかの URL）のどれか | CLI が `--approval-ref` の形から決める。どの形にも当たらなければ I4 の判定で断る | 承認の経路。会話での承認と GitHub での承認を記録の上で区別できる |
| `session` | オーガナイザーの会話の ID（環境変数 `CLAUDE_CODE_SESSION_ID`。既存の hook `launch-answer` も会話の識別に使う値）。無ければ `null` | CLI | コマンドを打った会話 |
| `account` | コマンドを打った OS のアカウント名（`getpass.getuser()`） | CLI | 実行したアカウント。承認者ではない |

`--approver` と `--approval-ref` は、`--by human` を受けるサブコマンド（実行中の行への `row cancel` と `row reattach`）で `--by human` と一緒に必須にする。未着手の行への `row cancel` は今のとおり求めない。片方でも無ければ、`cancel_row`・`reattach_row` の I4 の判定で断る。オーガナイザーがこの 2 つを偽ることは、決定 6 の脅威の想定（AI が承認の印を偽ることは含めない）の外である。

打ち直しの比べ（決定 9）は `approval` を比べない。接続が切れて会話を開き直すと `session` や `answer` が変わり、同じ承認による打ち直しまで断ってしまうためである。打ち直しで書く事象は無いので、記録に残るのは初回の参照である。

`_ROW_BY_PLAN` に `"reattach": (_row_reattach, (_arg_row, _arg_sprint, _arg_reason, partial(_arg_by, required=True)))` を足し、`"cancel"` に `partial(_arg_by, required=False)` を足す。`row cancel` の `--by` を任意にするのは、未着手の行の中止は今のとおり印を求めないためである。実行中の行で印が無ければ `cancel_row` が断る。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_row_end`・`_row_resumed` | 行が無い | 誤った ID・名前 | 関数の中 | `Refused` | `stopped`。`_no_row` の文 | 何も書いていない |
| `_row_cancel`・`_row_reattach` | `cancel_row`・`reattach_row` の `Refused` | 各関数の表のとおり | ドメインの関数 | そのまま返す | `stopped` | 何も書いていない |
| `_arg_by` | `human` 以外の値 | 引数の誤り | argparse | 解析の誤り | 既存の引数の誤りと同じ | 打ち直せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_row_end` | 正しい ID で `ok`・`next_row`、検索は 1 回（数える差し替え） | 2 回目も `ok` | 誤った ID で `stopped`、事象が増えない |
| `_row_resumed` | 正しい ID で `seq` | 無し | 誤った ID で `stopped` |
| `_row_reattach` | 応答の形 | 打ち直しの `replayed` | 役割の差し替えで `conductor`・`workflow` を断る |
| `_row_change` | `row cancel --by human --approver <名前> --approval-ref <参照>` で `by` が `human`、`approval` の `approver`・`answer`・`route`・`session`（環境変数の差し替え）・`account` が載る。会話の ID が環境に無くても `answer` が載る。`route` は、会話の参照で `conversation`、GitHub の URL で `github`、ほかの URL で `other` | `--by` を持たない `row add`・`row move` の引数で例外にならず `by` が `None` | 無し |

## `ndf lanes status --recovery`

満たす決定: 決定 3・決定 4・決定 10、受け入れ条件 8（付け直しの前に、記録も保存先も変えないコマンドで確かめる）

`--recovery` は、保存先の準備も見守りプロセスの起動もせずに、計画の状態と復旧の一覧を返す。既存の `_dispatch` は、サブコマンドを打つ前に `_where` で保存先を準備し（`prepare_checkout_store` と `open_store`。旧い形式の保存先の退避などをしうる）、打った後に `_ensure_keeper` で保存先を開いて見守りプロセスを起動しうる。このため `_cmd_status` の中で分けても、準備と起動は避けられない。`--recovery` は `_dispatch` の入口で分け、この 2 つを通さない。

分け方の理由: 次の 4 つを分ける。

- CLI の入口で分け、準備をせずに保存先を求める部分（`_dispatch`・`_recovery_where`）
- DB を読む部分（`recovery_reads`）
- DB の外（ラッパーの一覧・ループの記録）を読む部分（`_recovery_view`・`launch.loop_seen`）
- 両方から項目を組む純粋な部分（`recovery_items`）

DB を閉じてから DB の外を読むのは、`ndf lanes status` の既存の流れ（DB を閉じてから生死の材料を読む）と同じ順にするためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_dispatch` | `plan/cli.py` | 変更 | 変えない | `_BEFORE_STORE` の確かめの次、`_where` を呼ぶ前に、`a.action` が `status` で `a.recovery` が真なら `_recovery_view(a, cwd)` の結果をそのまま返す。`_where`・`_BEFORE`・`_AFTER`・`_ensure_keeper` を通らない |
| `_cmd_status` | `plan/cli.py` | 変更（この節の分は無い） | 変えない | `--recovery` の分岐を持たない（`_dispatch` が先に分ける）。終わりの取りこぼしの照合を足す変更は「触る場所の観測と、終わりの取りこぼしの照合」にある |
| `_recovery_where` | `plan/cli.py` | 新設 | `(cwd: Path) -> run.Where` | 保存先のパスを `places.resolve(places.STATE, cwd, migrate=False)` で求める。フォルダを作らず、前の版の置き場からの移し替えもしない。DB の URL は、通常の経路と同じ `store.default_url(root)` で求める（`NDF_PROGRESS_DB` で PostgreSQL を指定していればその URL）。リポジトリの識別は既存の `command.repo_id`（git を読むだけ）で求める |
| `_approval_of` | `plan/cli.py` | 新設 | `(approver: Optional[str], ref: Optional[str]) -> dict[str, Optional[str]]` | `--approver`・`--approval-ref` から `approval` を組み、参照の形から `route` を決める。決まらなければ `Refused`。`row cancel`・`row reattach` の `_row_change` と、`status --recovery` の承認の引数の検証が同じ関数を使う |
| `_recovery_view` | `plan/cli.py` | 新設 | `(a, cwd: Path) -> dict[str, Any]` | `_recovery_where` で保存先を求め、下の異常系の表の止まりを確かめる。`store.open_existing(read_only=True)` で開いて計画の状態と `recovery_reads` を読み、閉じてからラッパーの一覧とループの記録を読み、結果を返す |
| `resolve` | `core/places.py` | 変更 | `(name, cwd, env=None, migrate: bool = True) -> Path` | `migrate` が偽なら `_ensure_migrated` を呼ばない。既定の振る舞いは変えない |
| `migration_pending` | `core/places.py` | 新設 | `(cwd: Path) -> bool` | 前の版の置き場（`_legacy_dir`）に、移す記録が残っているか（`legacy_store.pending`）。読むだけで移さない |
| `read_existing` | `domains/loop/store.py` | 新設 | `(name: str, cwd: Path) -> Optional[list[dict[str, Any]]]` | ループの記録を `places.resolve(places.STATE, cwd, migrate=False)` の下から読む。フォルダを作らない。記録のファイルが無ければ `None`。形の違う行は既存の `LoopStore.read` と同じく `StoreError`、新しい版の形の行は `LoopStore.read` と同じく `InternalError`（`kind` が `invalid` 以外） |
| `LoopSeen` | `lane/launch.py` | 新設 | `NamedTuple(status: str, row: Optional[str], detail: Optional[str] = None)` | ループの状態。`status` は `absent`・`stopped`・`running`・`foreign`・`unreadable`（意味は「`cancel_row`」の節の表）。`row` はループに結び付いた行の ID |
| `loop_seen` | `lane/launch.py` | 新設 | `(loop: str, cwd: Path, ids: Collection[str]) -> LoopSeen` | `read_existing` で読んだ記録を、既存の `record_decide.fold` で同じプロセスの中で畳む。子プロセスを起動しない。`ids` は行に記録された ID と行のスプリントの ID |
| `RecoveryRead` | `plan/status_view.py` | 新設 | `NamedTuple(lane, row: LaneRow, kind, recorded: Optional[MachineRow], own: OwnSprint, missed: bool, dependents: tuple[str, ...])` | DB から読んだ 1 行分の材料。`missed` は終わりの取りこぼし。`dependents` は、この行が終わると（中止でも）待ちが解けて進む作業（`<レーン>/<行>`。下の「`dependents` に載せる作業」） |
| `recovery_reads` | `plan/status_view.py` | 新設 | `(conn, view: PlanView, rows) -> list[RecoveryRead]` | 実行中のスプリントの行と開発ループの行の記録された ID を `machines_by_id` の 1 回で、対象の行の候補を `own_sprints` の 1 回で読み、復旧の対象・対象外・終わりの取りこぼしの行を返す。`dependents` は読んだ行から既存の待ちの判定で求め、SQL を足さない |
| `recovery_items` | `plan/status_view.py` | 新設 | `(view: PlanView, reads: list[RecoveryRead], wrappers: Optional[dict], loops: Mapping[str, LoopSeen]) -> list[dict[str, Any]]` | 設計書の「`--recovery` の項目」の各行を組み、`launch.recovery_commands` の並びを載せる |

- 返す結果: `metrics` に計画の `plan_id`・`plan`・`state`（既存の欄）を、`items` に復旧の一覧の各行を載せる（設計書の「入出力のコントラクト」）
- 承認の引数の検証: `status --recovery` は任意の `--approver`・`--approval-ref` を受ける。渡されたら、最後の `row cancel`・`row reattach` と同じ `_approval_of` で形を確かめ、決まらなければ何も読まずに `stopped`（summary に、受け付ける参照の形）を返す。通れば、`abort_commands`・`continue_commands` の最後のコマンドに 2 つの値を埋めて返す。オーガナイザーは、承認を得て値が決まったら、この形で `--recovery` を打ち直してから並びを打つ。形の誤りに、ラッパーやループを止め、スプリントを中止した後で初めて気付くことを防ぐためである
- `recovery_reads` が載せる行
  - 復旧の対象: 記録された ID がどのスプリントも指さない行。記録された ID のステートマシンが無い行と、計画やレーンのステートマシン（`level` が `sprint` でない）を指す行である
  - 対象外: 記録された ID が実在するスプリントのステートマシン（`level` が `sprint`）を指し、親がそのレーンでないか、行のスプリントの名前と違う行（`recorded_exists` が真）
  - 取りこぼし: 記録された ID が行のスプリントを指し、行は実行中なのにそのスプリントが終わっている行（`missed` が真）
- `dependents` に載せる作業: 対象の行が終わったことで待ちが解ける作業を、既存の待ちの判定を使って列挙する。行の `after` を直接読む独自の判定は作らない。対象の行を終わった（中止）とみなした行の並びと、今の行の並びとで、次の判定の結果を比べ、前者だけで進める作業を載せる
  - 未着手の行の開始: 既存の開始の判定（`after` がレーンと行のキーで対象の行を指す行、`after` がレーンの名前だけで対象のレーンを指す行、対象の行と同じレーンで次に始まる行）
  - 設計を始めた行の実装の開始: 既存の `implementation_wait`（`after` を待つ行は、設計を始めていても実装へ進まない）
- `_recovery_view` の副作用: DB を読み取り専用で 1 回開く。ラッパーの一覧（`launch.wrappers`。`ndf relay ls` の子プロセス）を 1 回起動する。ループの記録は、開発ループの行ごとにファイルを 1 つ読むだけで、子プロセスを起動しない。保存先のフォルダ・管理ファイル・DB を作らず、見守りプロセスを起動しない

「保存先を変えない」の範囲は次のとおりである。SQLite は、WAL モードの DB を読み取り専用（`mode=ro`）で開くとき、`-wal`・`-shm` が無く、フォルダに書き込めれば、その 2 つを作る（[SQLite の読み取り専用 WAL の仕様](https://sqlite.org/wal.html#read_only_databases)）。この 2 つは SQLite が接続どうしの調整に使うファイルで、ふつうの `ndf lanes status` や見守りプロセスが DB を開いても作られ、計画の記録の中身は変えない。作らせないには `immutable=1` で開く必要があるが、その開き方は同時に書く接続を検知せず、見守りプロセスが動いている計画で読み取りが壊れうる。このため `--recovery` の約束は「DB の中身（事象とステートマシン）・保存先のフォルダ・管理ファイル・前の版の置き場を変えず、旧い形式の退避もバックアップもしない」とし、SQLite の `-wal`・`-shm` は範囲に含めない。

ループの状態を `ndf loop get` の子プロセスで読む案は採らない。開発ループの行 1 つごとに CLI の起動が 1 回増え、しかも `loop get` は `places.prepare` で保存先を準備するためである。同じプロセスで既存の `fold` を呼べば、読むのはファイル 1 つで済み、起動は増えない。`ndf relay ls` だけは子プロセスのまま残す。ラッパーの一覧は relay のハブが持ち、同じプロセスから読む公開の関数が無いためである。起動は 1 回の照会につき 1 回に限り、既存の `ndf lanes status` が生死の材料を読む回数と同じである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_recovery_view` | 前の版の置き場に記録が残っている | 前の版の置き場から `.ndf/var` へまだ移していない | `places.migration_pending` | 止める | `stopped`。summary に移す元と先のパスと、「移せば記録は今の形のまま読める。移す元と先を利用者に示して承認を得てから、ふつうの `ndf lanes status <計画>` で移し、`--recovery` を打ち直す」 | 何も変えていない |
| `_recovery_view` | 計画の記録が無い | DB の URL が SQLite で、保存先のフォルダが無いか空（`identity.holds_data` が偽）。`_check_start` と同じく SQLite の URL に限って確かめ、PostgreSQL の URL ではこの確かめをせずに DB を開く。PostgreSQL で計画のステートマシンが無いときも同じ止まりにする | 開く前（SQLite）・開いた後の計画の読み取り（PostgreSQL） | 止める | `stopped`。summary に「この作業場所に計画の記録が無い。復旧する行は無い」 | 何も変えていない |
| `_recovery_view` | 旧い形式の保存先 | 前の形の番号の保存先が残っている | `store.open_existing` の `StoreNotReady` | 止める | `stopped`。summary に保存先のパスと、「ふつうの `ndf lanes status` は旧い形式の保存先を退避して新しい保存先を作る。退避した後は、元の計画を通常の保存先から読めない。この手順では直せないので、打たずに利用者へ報告する」 | 何も変えていない |
| `_recovery_view` | 新しい形式の保存先 | 新しい版の NDF が書いた | `StoreFormatNewer` | 止める | `stopped`。summary に記録の形の番号と、「記録を書いた版以上の NDF で打つ」 | 何も変えていない |
| `_recovery_view` | ラッパーの一覧を読めない | `ndf relay ls` の失敗 | `launch.wrappers` が `None` | ラッパーを「不明」として続ける | 打ち切りの並びを空にし、`abort_blocked` に「ラッパーの状態を読めない」。続ける並びはラッパーを止めないので出す | 読むだけ。打ち直せる |
| `loop_seen` | ループの記録を読めない | 形の違う行・ファイルを読めない | `StoreError`・`OSError` | `unreadable` を返す | 両方の並びを空にし、`abort_blocked`・`continue_blocked` に「ループの状態を読めない」 | 読むだけ |
| `loop_seen` | ループの記録の形が新しすぎる | 新しい版の NDF が書いた（旧版と新版が混ざった環境） | `InternalError`（`kind` が `invalid` 以外） | その行だけ `unreadable` を返し、理由に「ループの記録は新しい版の NDF が書いた。記録を書いた版以上の NDF で打つ」を載せる。ほかの行の一覧は返す | 同上（理由は新しい版の案内） | 読むだけ |

ラッパーの一覧を読めないときに止めるコマンドを出さないのは、`ndf relay stop` がラッパーの名前（レーンごとに 1 つ）で、その時点で動いているセッションを止めるためである。状態が分からないまま止めると、対象の行の後に始まった次の行のセッションを止めることがある。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| （共通） | `_dispatch` と `_recovery_view` のテストはどれも、`launch.wrappers` を偽の一覧（または `None`）を返す差し替えにし、`ndf relay ls` の子プロセスを起動しない。DB とファイルが変わらないことを確かめるテストも同じである | — | — |
| `_dispatch` | CLI の入口（`main`）から `status --recovery` を打つと `_recovery_view` を呼ぶ | `--recovery` の無い `status` は今のとおり `_where` と `_ensure_keeper` を通る | `status --recovery` で `prepare_checkout_store`・`open_store`・`keep.ensure` が 1 回も呼ばれない（差し替えで数える） |
| `_recovery_where` | フォルダを作らずにパスを返す | 無し | 前の版の置き場に記録を置くと `stopped`、どちらの置き場のファイルの一覧も変わらない |
| `loop_seen` | 5 つの状態をそれぞれ返す | ループの記録が無い作業場所で `absent`、保存先のフォルダも管理ファイルも作らない | 形の違う行で `unreadable`。新しい版の形の行で `unreadable` と版の案内（`_recovery_view` はほかの行の一覧も返す）。子プロセスを起動しない（`subprocess.run` の差し替えが 0 回） |
| `recovery_reads` | 名前だけの ID・リポジトリのキーが無い ID・計画かレーンの ID（復旧の対象）・候補 0・候補 2・候補が終わっている・実在する別のスプリントを、スプリントの行と開発ループの行で正しく載せる。`dependents` に、`after` で行を指す未着手の行、`after` でレーンの名前だけを指す未着手の行、同じレーンの次の行、`after` を待って設計を始めた行を載せる | 正しい行は載せない。取りこぼしの行は載せる。行の数によらず SQL は 2 回 | 無し |
| `recovery_items` | 項目の値が設計書の表のとおり | 計画が終わっていれば `continue_commands` が空 | ループに結び付いた行の ID が候補と違えば `continue_blocked`。対象外の行と取りこぼしの行で `abort_commands`・`continue_commands` が空 |
| `_recovery_view` | `--approval-ref` の形が誤っていれば `stopped` で、DB を開かない。正しければ並びの最後のコマンドに値が埋まり、`route` の決め方が `row cancel` と同じ。`open_existing(read_only=True)` を呼び `open_store` を呼ばない。`metrics.state` に計画の状態が載る。`NDF_PROGRESS_DB` に PostgreSQL の URL を置き、ローカルの保存先のフォルダが無い作業場所で、その URL の DB を開いて復旧の一覧を返す（`open_existing` に渡る URL を差し替えで確かめる） | 事象が増えない。ふつうの `ndf lanes status` の出力は変わらない。WAL モードで `-wal`・`-shm` の無い既存の SQLite の DB を、書き込みのできるフォルダに置いて打つと、開いている間（差し替えた読み取りの中）も閉じた後も、`-wal`・`-shm` を除く保存先のファイルの一覧と、DB の中身（表ごとの行）が打つ前と同じ | 上の表の 4 つの止まりで `stopped`、保存先のファイルと DB が変わらない |

## `launch.recovery_commands`

満たす決定: 決定 3・決定 10

分け方の理由: 今の状態を 1 つの値（`RecoveryTarget`）にまとめて渡し、関数は外を読まずに並びだけを組む。`launch.cancel_commands` と同じく、テストで状態の組み合わせを並べて確かめられるようにするためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `WrapperSeen` | `lane/launch.py` | 新設 | `NamedTuple(status: str, name: str)` | レーンのラッパーの状態。`status` は `stopped`（動いていない）・`running`（対象の行を動かしている）・`foreign`（同じ名前のラッパーが別の行を動かしている）・`legacy`（席を持たないセッション。旧版の起動か、席を付けない起動）・`unknown`（一覧を読めない、またはセッションと錠の状態が食い違う） |
| `RecoveryTarget` | `lane/launch.py` | 新設 | `NamedTuple(plan, lane, row, kind, recorded: str, recorded_exists: bool, missed: bool, recorded_state: Optional[str], wrapper: WrapperSeen, loop: Optional[LoopSeen], candidate: Optional[str], candidate_done: bool, decided: bool, plan_done: bool, lane_stopped: bool)` | 並びを組む材料。`loop` は開発ループの行だけが持つ。開発ループの行では必ず `LoopSeen` を入れ、未作成・停止済み・読めない・別の作業に属する状態は `status` の値（`absent`・`stopped`・`unreadable`・`foreign`）で分ける。`None` はスプリントの行だけで、開発ループの行の読み取りの失敗を `None` に合流させない |
| `Recovery` | `lane/launch.py` | 新設 | `NamedTuple(abort: list[dict], abort_blocked: Optional[str], cont: list[dict], continue_blocked: Optional[str], close: list[dict])` | 打ち切りの並び・打ち切れない理由・続ける並び・続けられない理由・取りこぼしを閉じる並び |
| `recovery_commands` | `lane/launch.py` | 新設 | `(t: RecoveryTarget) -> Recovery` | 上の 5 つを返す |

#### ラッパーの状態の判定

この設計では、ラッパーが対象の行を動かしているかを、動いている tmux のセッション自身に付けた席で見分ける。停止の照合（「席つきの停止はハブの排他の中で直接行う」）と同じ値を読むので、復旧の一覧と停止で判定が分かれない。

これまで、行のラッパー（レーンの conductor の会話を動かすプロセス）は、行の開始・再開のどちらでも `launch.replace` で `--seat <レーンのステートマシンの ID>:<行のキー>`（`plan/run.py` の `_seat`）を付けて起動され、ハブ（ラッパーの登録と起動・停止の要求を受ける処理）はその値を登録簿の `seat` に書いていた。ただし 11.3.1 の `hub.spawn` は、起動の確かめに成功した後にしか登録簿を書き換えない。置き換え先のセッションが作られたのに起動の確かめが期限切れになると、登録簿には前の行の席が残ったまま、新しいラッパーが動き続ける。このため、登録簿の `seat` は、動いているセッションがどの行のものかを表さないことがある。`args`（起動したときの最初の入力）でも見分けない。耐久ワークフローの `first_input` は、回答の後や起動し直しでは `resume_commands` か `goal_prompt` を最初の入力にし、そこには `row start` が無いためである。

この設計では、起動のたびに、セッションを作る tmux の要求の中で、席をセッションのユーザーオプション `@ndf_seat` に付ける（`new-session … \; set-option -t =<名前>: @ndf_seat <席>`。席の無い起動は空の値）。席はセッションが作られたときにセッション自身に付くので、起動の確かめの成否や登録簿の書き換えに左右されない。`ndf relay ls` には `--sessions` を足す。付けたときだけ、tmux を 1 回呼び（`list-sessions -F '#{session_name}\t#{@ndf_seat}'`）、各項目に `session`（その名前のセッションがあるか。真偽値・必須）と `session_seat`（`@ndf_seat` の値。セッションが無ければ `null`、席が無ければ空の文字列）を足す。`--sessions` のときは、登録簿にも錠にも無い名前のセッションも項目に載せる。登録の無いセッションを「名前の項目が無い」と読んで `stopped` にしないためである。`--recovery` は `relay ls --sessions` を 1 回起動する（起動の回数は今と同じで、tmux の呼び出しが 1 回増える）。tmux の一覧を読めなければ、`relay ls` は各項目の `session` を載せずに警告を返し、`--recovery` はそのラッパーを `unknown` にする。

上の行から順に判定する。

| 一覧の項目 | `WrapperSeen.status` |
| --- | --- |
| 一覧を読めない（`launch.wrappers` が `None`）か、`session` が無い | `unknown` |
| レーンのラッパーの名前の項目が無いか、`session` が偽で `running`（ラッパーの錠）も偽 | `stopped` |
| `session` が偽で `running` が真（セッションは無いのに錠が持たれている） | `unknown` |
| `session` が真で、`session_seat` が `<レーンのステートマシンの ID>:<対象の行のキー>` に等しい | `running` |
| `session` が真で、`session_seat` が空でなく、上と違う | `foreign` |
| `session` が真で、`session_seat` が空 | `legacy` |

`stopped` は、tmux のセッションも無く、ラッパーの錠も空いているときだけである。錠だけを見ると、起動の途中でまだ錠を取っていないセッションも「止まっている」と読むためである。

`legacy` の打ち切りの並びは空にし、`abort_blocked` に「旧版が起動したか席の無いラッパーで、どの行を動かしているかを確かめられない」と書く。席を確かめられないセッションを止めると、次の行のセッションを止めることがあるためである。版上げの前から動いているラッパーの移し方は、「`legacy` のラッパーの移し方」に書く。

### 分岐の条件と結果

打ち切りの並びと続ける並びは、別々に組む。

- 打ち切りの並び: 共通の拒否条件か、打ち切りの拒否条件のどれかに当たれば、空の並びと理由を返す。どれにも当たらなければ、打ち切りの追加条件の表を上から順に見て、当たる行のコマンドを並びの後ろへ足す。最後に、行の復旧のコマンド（`row reattach` か `row cancel`）を足す
- 続ける並び: 共通の拒否条件か、続けるの拒否条件のどれかに当たれば、空の並びと理由を返す。どれにも当たらなければ、続けるの並びを組む
- 取りこぼしを閉じる並び（`close`）: `missed` の行だけが持つ。下の表のとおり

| 判定 | 条件 | 結果 |
| --- | --- | --- |
| 共通の拒否条件 | `missed`（終わりの取りこぼし） | 打ち切りと続けるの並びは空、理由は「行の終わりの取りこぼし」 |
| 同上 | `recorded_exists`（対象外） | 打ち切りと続けるの並びは空、理由は「記録された ID が実在するスプリントを指す。この手順では直せない」 |
| 同上 | `decided` が偽 | 打ち切りと続けるの並びは空、理由は「行のスプリントを決められない」 |
| 同上 | `loop` が `unreadable` / `foreign` | 打ち切りと続けるの並びは空、理由は「ループの状態を読めない」/「ループが別の作業に結び付いている」 |
| 打ち切りの拒否条件 | `wrapper` が `unknown` / `foreign` / `legacy` | 空、理由は「ラッパーの状態を確かめられない」/「同じ名前のラッパーが別の行を動かしている」/「旧版が起動したか席の無いラッパーで、どの行を動かしているかを確かめられない」 |
| 打ち切りの追加条件（上から順に足す） | `wrapper` が `running` | `relay stop <ラッパーの名前> --seat <レーンのステートマシンの ID>:<行のキー>` |
| 同上 | `loop` が `running` | `loop stop <ループ> --by organizer --reason <理由> --now --row <loop.row>` |
| 同上 | `candidate` があり `candidate_done` が偽 | `progress cancel <candidate> --reason <理由>` |
| 行の復旧のコマンド（最後に 1 つ足す） | `candidate` がある / 無い | `lanes row reattach … --sprint <candidate> --reason <理由> --by human --approver <承認者> --approval-ref <参照>` / `lanes row cancel … --reason <理由> --by human --approver <承認者> --approval-ref <参照>`。`approver`・`approval-ref` は `result.command` の `ask` に載せ、オーガナイザーが承認を得た後に埋める |
| 続けるの拒否条件 | `plan_done` | 空、理由は「計画が終わっている」 |
| 同上 | `candidate` が無い | 空、理由は「行のスプリントが無い」 |
| 同上 | `candidate_done`（候補のスプリントが完了か中止している） | 空、理由は「候補のスプリントは終わっている（<候補の状態>）。付け直すと行も同じ終わり方になり、`dependents` の作業が進む。作業は続かないので、打ち切りの並びで終わり方を写す」。打ち切りの並びでは `progress cancel` だけが省かれる。ラッパーとループの停止は、候補が終わっていても追加条件のとおり先に入る（ループが動いたままだと、最後の `row reattach` が `_loop_guard` で断られるため） |
| 同上 | 開発ループの行で `loop` が `stopped` | 空、理由は「ループは止まっていて、今の名前では続けられない」。`control_decide.start` は止めたループを「新しい名前で始める」と断り、`loop get` もその作業を再開しないためである |
| 同上 | 開発ループの行で `loop` が `running` かつ `loop.row` が `candidate` と違う | 空、理由は「ループに結び付いた行の ID が候補と違う」 |
| 続ける並び | 拒否条件に当たらない | `lanes row reattach …` と、`lane_stopped` なら `lanes start --resume <plan>` |
| 取りこぼしを閉じる並び | `missed` で、スプリントの行か、開発ループの行で `loop` が `absent`・`stopped` | `close` に `lanes row end <recorded> --outcome <recorded_state>` |
| 同上 | `missed` で、開発ループの行で `loop` が `running`・`foreign`・`unreadable` | `close` は空。`abort_blocked`・`continue_blocked` の「行の終わりの取りこぼし」の後に、「ループが止まっていないので閉じられない。ループが止まった後に `--recovery` を打ち直す」を続けて書く |

続けるで開発ループの行の `loop` が `absent` のときは通す。ループがまだ作られていないので、続ける並びの後に起動される conductor が `loop start` で新しく作り、付け直した ID に結び付ける。

対象外・取りこぼし・決められない行の並びを空にするのは、最後の行の操作（`row reattach`・`row cancel`）がこれらの行を断るためである。並びを出すと、断られる前の `relay stop`・`loop stop`・`progress cancel` でラッパーやスプリントだけが止まる。

`relay stop` は、承認を得た後に状況が変わっても、名前だけでその時点のラッパーを止める。このため、`abort_commands` の `relay stop` には次の約束を付け、`parallel.md` の手順に書く。

確かめてから打つだけでは、確かめと停止の間に入れ替わる隙が残る。このため、止める対象の一致は、止める側（ハブとループの記録）が自分の排他の中で確かめる。

- `relay stop <ラッパーの名前> --seat <席>`: 決まりは次のとおりである
  - `abort_commands` の `relay stop` には、`--recovery` が対象の行の席（`<レーンのステートマシンの ID>:<行のキー>`）を `--seat` で付ける
  - `--seat` つきの停止は、受付箱へ要求を書かない。CLI が自分で受付箱の排他（`hub.lock`）を取り、tmux への 1 回の要求の中で、動いているセッション自身の席（`@ndf_seat`）を照らしてから止める（下の「席つきの停止はハブの排他の中で直接行う」）
  - **名前だけの `stop` へは落とさない。**
  - 席は行ごとに決まり、同じ行の再開の起動は同じ席を持つ。席が同じ起動は承認した行の作業なので、止めてよい
  - `--seat` の無い既存の `relay stop` は今のとおり受付箱を通し、名前で止める
- `loop stop <ループ> … --now --row <ID>`: `abort_commands` の `loop stop` には、`--recovery` が読んだ `loop.row` を `--row` で付ける。`control_decide.stop` は、ループの記録の排他（`record.lock`）の中で読んだ今の結び付き（`state.row`）が `--row` と違えば、何も追記せずに断る（「ループが別の作業に結び付いている」）。`--row` の無い既存の `loop stop` は今のとおり
- `loop stop` が断られたら、オーガナイザーは `--recovery` を打ち直し、並びの内容が承認したものと変わっていれば利用者へ戻す（設計書の手順 7）。`relay stop --seat` の結果は、下の「席つきの停止はハブの排他の中で直接行う」の結果の表に従い、`ok` 以外では打ち直さずに利用者へ戻す

打つ直前に `--recovery` を打ち直して `wrapper` と `loop` を確かめる手順も残す。止める側の照合だけでも入れ替わりは防げるが、断られる前に利用者へ戻せるので、並びを途中で止める回数が減るためである。

打ち切りの並びの理由の文は、既存の `STOP_REASON` に倣い定数 `RECOVERY_REASON` に置く。`--reason` の値はオーガナイザーが利用者の承認の後に差し替えてよい値で、`result.command` の `ask` に `reason` を載せて示す。

#### 席つきの停止はハブの排他の中で直接行う

この設計では、`relay stop --seat` を実行した CLI が `hub.lock` を取り、tmux への 1 回の要求の中で、動いているセッションの席を確かめてから止める。受付箱に停止要求は書かない。

これまでの `ndf relay stop` は、要求を受付箱へ書いてハブの結果を待ち、待ちの上限に達すると要求のファイルを消すだけだった。停止の要求を受付箱に置くと、待ちの上限で戻った後に、別のハブが既に読んだ要求や、後から処理される要求が残る。同じ行の再開の起動は同じ席を持つので、残った要求が後から新しいラッパーを止めるおそれがある。また、上の「ラッパーの状態の判定」のとおり、登録簿の `seat` では、動いているセッションがどの行のものかを確かめられない。

この設計が成り立つ理由は次の 3 つである。

- ハブは常駐せず、受付箱の排他（`hub.lock`。`fcntl.flock` の錠）を取った CLI が、その中で要求を処理する。旧版（11.3.1）の `drain` も同じ `hub.lock` を取る（`git show ndf--v11.3.1:plugins/ndf/src/ndf/domains/relay/hub.py` で確かめた）。このため、排他を持つ間は、新旧どちらのハブも置き換えの起動（`replace`）や停止を処理しない
- 席は、セッションを作る要求の中でセッションのユーザーオプション `@ndf_seat` に付ける（「ラッパーの状態の判定」）。セッションの属性なので、セッションが消えれば一緒に消える
- 席の照合と停止を、tmux への 1 回の要求で行う。`if-shell -F` は、シェルを起動せずに書式を tmux サーバーの中で評価し、続けて分岐のコマンドを同じ要求の中で実行する。照合と停止が同じサーバーの同じ要求で済むので、間に別の接続や、サーバーの入れ替わり（最後のセッションが終わるとサーバーも終わり、次のサーバーではセッション ID が振り直される。[tmux のサーバー終了条件](https://github.com/tmux/tmux/blob/3.6/tmux.1#L4170-L4174)・[セッション ID の採番](https://github.com/tmux/tmux/blob/3.6/session.c#L25-L26)）が入らない。CLI が tmux の子プロセスを起動した直後に落ちても、その要求を受けたサーバーが照合してから止めるので、席の違うセッションは止まらない

照合と停止の要求は次の形である（`Tmux.stop_if_seat`）。対象は、セッションを明示する `=<名前>:` で指す（`-t =<名前>` だけでは、ペインを指す引数でセッションの完全一致として解釈されない。[tmux のターゲットの解決](https://github.com/tmux/tmux/blob/3.6/cmd-find.c#L974-L1030)）。

```text
tmux -L <ソケット> if-shell -F -t '=<名前>:' '#{==:#{@ndf_seat},<席>}' \
  'kill-session -t "=<名前>:" ; display-message -p ndf-stop:killed' \
  'display-message -p "ndf-stop:other:#{@ndf_seat}"'
```

席は `<レーンのステートマシンの ID>:<行のキー>` で、書式と引用符を壊す文字（`,`・`}`・`#`・`'`・`"`）を含めば、tmux を呼ばずに `refused`（「席の形が違う」）を返す。この形で 2 つの分岐の出力が実際に返ることは、実装の前に手元の tmux（3.x）で確かめ、PR に書く。自動テストにはしない。子のプロセスを起動して確かめるテストになるためである。

席の確かめと停止を別々に呼ぶ案（セッション ID と席を読んでから、ID を指して止める）は採らない。tmux の起動が 1 回から 2 回に増えるうえ、2 回の呼び出しの間にサーバーが入れ替わると、ID が別のセッションを指しうるためである。1 回の要求なら、起動は既存の `hub.stop` と同じ 1 回で済む。

`Tmux.stop_if_seat` は、終了コード・標準出力・標準エラーをすべて受け取る（既存の `Tmux._run` は標準エラーがあると標準出力を捨てるので、別の実行の関数を足す。`_run` は変えない）。結果は `SeatStop(kind, seat, detail)` で、`kind` を次のとおりに決める。

| `kind` | 条件 |
| --- | --- |
| `killed` | 終了コード 0、標準出力が `ndf-stop:killed` |
| `other` | 終了コード 0、標準出力が `ndf-stop:other:<値>`（`seat` に値。空なら席の無いセッション） |
| `absent` | 終了コードが 0 でなく、標準エラーが、セッションが無いことを表す tmux の文（`can't find session`）か、サーバーが無いことを表す文（`no server running`）。照らす文は定数に置く |
| `failed` | 上のどれでもない。tmux を起動できない、`relay.tmux` の期限切れ、ほかの標準エラー、標準出力を解析できない |

`relay stop --seat` は、最初に決める 1 つの締切（下の「戻るまでの上限」）の中で、次の順で進める。

1. `hub.lock` を取る。最初の試みはすぐに行い、2 回目からは、試みる前に締切を過ぎていないかを確かめる。試みの間は、既存のハブへの要求と同じ間隔 `relay.hub-poll`（0.5 秒）で待つが、締切までの残りが間隔より短ければ残りだけ待つ。試みは待たずに取る形（`signals.held(path, 0)`）で、`signals.held(path, wait)` の 0.01 秒間隔の待ちと `_wait_until` は使わない（`_wait_until` は残りが間隔より短くても間隔分を待ち、上限を過ぎてから取ることがあるため）。締切までに取れなければ、何もせずに `stop_not_started` を返す
2. 排他の中で `Tmux.stop_if_seat` を 1 回呼ぶ
3. すぐに `hub.lock` を解く。ラッパーの終了を待つ間は、全レーンで共有する排他を持たない。ほかのレーンの起動・置き換え・停止を、1 つのラッパーの終了と認証の保存の待ちで止めないためである
4. `kind` で結果を決める
   - `killed`: 排他の外で、ラッパーの錠が空くのを残りの時間の内で待つ。空けば `ok`、空かなければ `stop_started`（停止の指示は通ったが、終了を確かめられない）。待つ間に同じ名前の置き換えの起動が新しいラッパーで錠を取った場合も `stop_started` になり、オーガナイザーは利用者へ戻す
   - `other`: 止めずに `refused`。`seat` が空なら「席を確かめられない起動（旧版の起動か席の無い起動）」、空でなければ「別の起動に入れ替わった」
   - `absent`: ラッパーの錠が空いていれば `ok`（「動いていない」）、持たれていれば `stop_unconfirmed`
   - `failed`: ラッパーの錠によらず `stop_unconfirmed`。セッションがあるかを確かめられていないので、起動の途中でまだ錠を取っていないラッパーを止まったと取り違えないためである

戻るまでの上限は、`relay.hub-wait`（120 秒）＋ tmux の 1 回分の `relay.tmux`（10 秒）＋ 既存の停止の待ち（`relay.stop-wait` の秒数と、認証の保存の最長 `save_wait` の和）である。CLI は始めにこの和で締切を 1 つ決め、手順 1 の待ちは `relay.hub-wait`、手順 2 は `relay.tmux`、手順 4 の錠の待ちは締切までの残りの内に収める。どれも既存の値で、新しい値は足さない。手順 1 で待つ間は、ほかの要求の処理を引き受けない（`drain` を呼ばない）。

既存の `hub.stop` は、名前で `kill-session` を打ち、その成否によらず錠が空くのを待ち、空かなければ `wait_timeout` を返す。`--seat` の無い既存の停止は変えない。

結果を受けたオーガナイザーは、次のとおりに進める。`relay stop --seat` は、1 つの復旧の中で打ち直さない。`ok` のときだけ並びの続きへ進み、ほかの結果ではすべて利用者へ戻す。止まったかを確かめられない結果で自動で進むと、動いているセッションを残したまま行を終えることがあるためである。設計書の手順 7 も、この表に従う。

| 結果 | オーガナイザーの次の操作 |
| --- | --- |
| `ok` | 並びの続きを打つ |
| `refused`・`stop_not_started`・`stop_unconfirmed`・`stop_started` | 打ち直さず、残りのコマンドも打たない。`--recovery` を打ち直して今の状態を読み、その項目と停止の結果を添えて利用者へ戻す。続けるかは、利用者の新しい判断で手順 1 からやり直す |

3 つの停止理由は `contracts/causes/` に 1 種類 1 ファイルで登録する。`relay` の `_outcome` が呼ぶ `result.stopped` は、表に無い種類を断るためである。生成物の `docs/contracts/exit-codes.md` も `ndf check --write-spec` で作り直す。`relay stop --seat` の結果 JSON に新しい項目は足さない。`relay ls --sessions` の `session`・`session_seat` は `relay.result.schema.json` の `items` に足す。停止理由の正本は次の表だけである。

| 停止理由 | 意味 | `exit` | `route` | `retry` |
| --- | --- | --- | --- | --- |
| `stop_not_started` | 受付箱の排他を締切までに取れず、何も止めていない | `precondition` | `conductor` | `null`（打ち直さない。利用者へ戻す） |
| `stop_started` | 停止の指示は通ったが、締切までにラッパーの終了を確かめられなかった | `precondition` | `conductor` | `null` |
| `stop_unconfirmed` | tmux の照会か停止が失敗したか、セッションが無いのにラッパーの錠が持たれていて、ラッパーが止まったか分からない | `precondition` | `conductor` | `null` |

#### `legacy` のラッパーの移し方

版上げの前から動いているラッパーは、席を持たないので `legacy` になり、打ち切りの並びに `relay stop --seat` を出せない。この設計では、利用者の明示の承認を得たうえで、既存の名前での停止で移す手順を `parallel.md` に書く。旧版が起動したラッパーが終われば、それ以後の起動はすべて席を持つので、この手順は版上げの直後にだけ使う。

1. オーガナイザーは、ラッパーの名前、登録簿の `seat`（参考の値で、動いているセッションの行を表さないことがある）、対象の行を利用者に示す。あわせて、名前での停止は、確かめた後に同じ名前で次の行が始まっていればそれも止めることを示す
2. 利用者が選べるのは次の 2 つである。そのラッパーが終わるのを待つ（行の conductor が作業を終えるか、利用者が止める）か、名前での停止を承認するか
3. 名前での停止を承認されたら、打つ直前に `--recovery` を打ち直し、対象の行と `recorded_id` が同じで、`wrapper` が `legacy` のままのときだけ `ndf relay stop <名前>`（`--seat` なし）を打つ。違えば打たずに利用者へ戻す
4. 打った後に `--recovery` を打ち直す。`wrapper` が `stopped` になっていれば、打ち切りの並びは `relay stop` を含まない形で出るので、手順 7 の承認の内容と照らしてから続ける。`stopped` でなければ、利用者へ戻す

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `RECOVERY_REASON` | 定数 | `lane/launch.py` | `"どのスプリントも指さない ID で残った行の復旧"` |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `recovery_commands` | すべてが動いている状態で、打ち切りの並びが `relay stop --seat <席>`・`loop stop … --now --row <loop.row>`・`progress cancel`・`row reattach` の 4 つを順に持つ（先に当たった条件で止めない）。`relay stop` の `--seat` と `loop stop` の `--row` の値が、渡した行の席と `loop.row` に等しい。候補が終わっている状態では、ラッパー（動いている・止まっている）とループ（動いている・止まっている）の 4 通りの組み合わせのどれでも、並びが `progress cancel` を含まず、動いているものの停止を含み、最後が `row reattach` | ラッパーが動き・ループが止まり・候補が動く状態で `relay stop` の後 `progress cancel` から始まり `loop stop` を含まない。候補が終わっていて、ラッパーとループがどちらも止まっていれば `row reattach` だけ（どちらかが動いていれば、その停止の後に `row reattach`）。取りこぼしのスプリントの行で `close` に `row end` だけ。取りこぼしの開発ループの行は、ループが `stopped` なら `close` に `row end`、`running` なら `close` が空で理由が載る | 対象外の行・取りこぼしの行・候補を決められない行で、`relay stop`・`loop stop`・`progress cancel` を含め両方の並びが空。ラッパーが `unknown`・`foreign` で打ち切りの並びが空。ループが `unreadable`・`foreign` で両方が空。計画が終わっている・ループの結び付きの食い違い・止めたループ・候補のスプリントが終わっている（完了・中止）で続ける並びが空 |
| `relay stop --seat`（`hub.stop_seated`）・`Tmux.stop_if_seat` | 差し替えた tmux の実行で、`stop_if_seat` が上の形の 1 回の要求を、対象を `=<名前>:` で組むことを確かめる。`killed` の後、ラッパーの錠が空けば `ok`。受付箱に要求のファイルも結果のファイルも書かない。起動の要求が `@ndf_seat` を付ける（席の無い起動は空の値） | `--seat` が無ければ今のとおり受付箱を通して名前で止める（`wait_timeout` も今のとおり）。`absent` で錠が空いていれば `ok`。登録簿の `seat` が前の行の席のまま残り、セッションの席が対象の行の席の状態（起動の確かめの期限切れを模す）でも `killed` を受けて止める。`hub.lock` は `stop_if_seat` の直後に解かれ、ラッパーの錠を待つ間に別の要求が `hub.lock` を取れる。錠の取得は、締切が `relay.hub-poll` の倍数でない値（例: 1.2 秒）でも締切を過ぎてから試みず、最後の待ちは残りの時間だけになる（差し替えた時計で数え、実時間を待たない） | `other`（席が違う・空）で `refused`。席に書式を壊す文字があれば tmux を呼ばずに `refused`。`hub.lock` を別の持ち主が持つと、tmux も `drain` も呼ばずに `stop_not_started` で、受付箱にファイルが増えない。`failed`（tmux を起動できない・期限切れ・ほかの標準エラー・標準出力を解析できない）は、ラッパーの錠が空いていても `stop_unconfirmed`。`absent` で錠が持たれていれば `stop_unconfirmed`。`killed` の後に錠が空かなければ `stop_started`（`wait_timeout` にならない）。標準エラーと標準出力が両方ある応答でも、標準出力を捨てずに分類する。どの経路も、差し替えた時計で、戻るまでの時間が締切を超えない。CLI の入口（`ndf relay stop --seat`）から 3 つの停止理由がそれぞれ結果 JSON の `cause.kind` に載り、`result.stopped` が断らない（出力した JSON を `relay.result.schema.json` で確かめる）。tmux の実際の出力は手元で確かめて PR に書く（自動テストにしない） |
| `control_decide.stop`（`--row` つき） | 今の結び付きが `--row` と同じなら周を閉じて止める | `--row` が無ければ今のとおり | 結び付きが違えば何も追記せずに断る |
| `WrapperSeen` を組む部分・`relay ls --sessions` | `session` が真で `session_seat` が対象の行を指せば `running`。行の開始と、`resume_commands`・`goal_prompt` を最初の入力にした再開の両方で同じ。`relay ls --sessions` は tmux の一覧を 1 回だけ読み（差し替えた tmux で数える）、`session`・`session_seat` を `relay.result.schema.json` に合う形で載せる | `session` も `running` も偽なら `stopped` で、レーンが止まっていれば続ける並びに `lanes start --resume` が載る。登録簿の `seat` が前の行の席でも、`session_seat` が対象の行なら `running` | `session_seat` が別の行で `foreign`、空で `legacy`（打ち切りの並びが空で `abort_blocked` に理由）。`session` が偽で `running` が真・`session` が無い・一覧を読めないで `unknown`。`--sessions` の無い `relay ls` の出力は変わらない |

## 事象の決まりと行の畳み込み

満たす決定: 決定 5・決定 6

分け方の理由: `row_reattached` は状態を持つ事象にし、畳み込みの既存の経路（状態を持つ事象が `sprint_id` を写す）に乗せる。新しい分岐を足さないので、旧版の畳み込みとも同じ結果になる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `progress.json` の `events` | `contracts/workflow/progress.json` | 変更 | `{"level": "lane", "kind": "row_reattached", "actors": ["conductor"], "scope": "row", "from": ["running"], "state": "running"}` を足す | 付け直しの事象の決まり |
| `LaneRow.recovered` | `lane/types.py` | 新設（欄） | `bool = False` | 復旧の印つきの `row_ended` で終わった行か |
| `LaneRow.reattached` | `lane/types.py` | 新設（欄） | `bool = False` | 付け直した後に終わっていない行か（「触る場所の観測と、終わりの取りこぼしの照合」が使う） |
| `_row_from` | `lane/fold.py` | 変更 | 変えない | 状態を持つ事象の経路で、`row_ended` の payload の `recovery` を `recovered` に写す。`row_reattached` で `reattached` を真にし、`row_ended` で偽に戻す。`row_reattached` の `sprint_id` は既存の経路のまま写す（`started_seq`・`started_at` を変えない） |

`row_reattached` の理由の必須は、決まりの表に理由の必須の欄が無いので、`reattach_row` が書く前に確かめる（CLI の `--reason` も必須）。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_row_from` | `row_reattached` で `sprint_id` が変わり開始の番号・時刻は変わらず、`reattached` が真。復旧の印つきの `row_ended` で `recovered` が真 | 印の無い `row_ended` で `recovered` が偽。付け直した後の `row_ended` で `reattached` が偽 | 無し |
| 旧版の読み手 | 11.3.1 のタグの `fold.py` で同じ並びを畳み、新しい ID を読める（手元で確かめて PR に書く） | 無し | 無し |

## 触る場所の観測と、終わりの取りこぼしの照合

満たす決定: 決定 7・決定 8、受け入れ条件 8（付け直した行を「読めない」としない）

分け方の理由: 次の 3 つを分ける。

- 復旧で中止した行の最後の観測を書く処理（`_recovered_finals`）。スプリントを読まずに済ませるため、`_observed_rows` の読み取りの前に回す
- 終わりを取りこぼした行を 1 行ずつ閉じる処理（`lane.close_missed_end`）。見守りプロセスと、新版の `ndf lanes wait`・`ndf lanes status` が使うので、`lane` に置く
- どの行を照合の候補にするかを決める処理。スプリントの行は、見守りプロセスの `_observed_rows` の読み取りの中で集める。観測がすでにスプリントを読んでいるので、読み取りを増やさないためである。付け直した開発ループの行は、観測が読まないので、見守りの 1 周に 1 回だけ `_missed_loop_ends` で集める

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_recovered_finals` | `plan/touches.py` | 新設 | `(ctx: Cycle) -> list[model.EventDraft]` | `recovered` が真で最後の観測の無いスプリントの行に、`_unreadable_final` の下書き（理由「復旧で中止した行」）を作る |
| `_observed_rows` | `plan/touches.py` | 変更 | 変えない | `recovered` の行を読む対象から外し、`_recovered_finals` の下書きを `_record` で書く。読み取りの中で、行が実行中で読んだスプリントが終わっていれば、その行の記録された ID を照合の候補に集める。読み取りの後、同じトランザクションで候補ごとに `close_missed_end` を呼ぶ。開発ループの行は扱わない |
| `_missed_loop_ends` | `plan/touches.py` | 新設 | `(ctx: Cycle) -> None` | 付け直した開発ループの行（`LaneRow.reattached` が真の実行中の行。欄は「事象の決まりと行の畳み込み」で足す）の記録された ID の状態を `machines_by_id` の 1 回で読み、終わっていれば `close_missed_end` を呼ぶ。当たる行が無ければ SQL を打たない。`_one_round` の先頭で 1 周に 1 回だけ呼ぶ |
| `_sprint` | `plan/touches.py` | 変更 | `(conn, sprint_id) -> tuple[Mapping, bool, Optional[str]]` | 全体の状態を返りに足す（候補を集めるのに使う。読み取りは増えない） |
| `MissedEnd` | `lane/types.py` | 新設 | `NamedTuple(outcome: str, detail: Optional[str])` | 照合 1 行の結果。`outcome` は `closed`（閉じた）・`skipped`（ほかの書き手が先に閉じた、終端でなかった、行が外れた）・`held`（開発ループの状態を確かめられず閉じなかった）・`failed`（書き込みが断られてセーブポイントまで戻した）。`detail` は `held`・`failed` の理由 |
| `close_missed_end` | `lane/__init__.py` | 新設 | `(conn, sprint_id: str, actor: str, loop: Optional[Callable[[str, Collection[str]], LoopSeen]] = None) -> MissedEnd` | 終わりを取りこぼした 1 行を、計画の排他をセーブポイントの外で取った後、行ごとの境界（`conn.begin_nested()` のセーブポイント）の中で閉じる。`loop` は開発ループの状態を読む口（`RowChange.loop` と同じ形） |

`close_missed_end` は、周の先頭で読んだ値を信じずに、計画の排他の中で次の順に読み直してから閉じる。

1. セーブポイントを開く前に、`lock_sprint_plan(conn, sprint_id)` で計画の排他を取る。`None`（レーンの外のスプリント）なら `skipped` を返す。排他はトランザクションの終わりまで外れないので、後の候補でセーブポイントを戻しても、次の候補は同じ排他を持ったまま進む（「計画の排他」の `lock_plan` のセーブポイントの扱い）
2. ここから `conn.begin_nested()` のセーブポイントの中で行う。`sprint_row(conn, sprint_id, lock=True)` で行を選び直す（排他は取得済みなので SQL を送らない）。`sprint_row` は、記録された ID が一致し、その ID が行のスプリントを指す（親がそのレーンで、名前が行のスプリントの名前に等しい。I2）行だけを返す。記録された ID が実在する別のスプリントを指す旧い行は、ここで外れて `skipped` になる
3. 選んだ行が実行中でなければ、何もせずに `skipped` を返す（ほかの書き手が先に閉じた）
4. `machines_by_id` でそのスプリントの全体の状態を、排他の中で読み直す。完了か中止でなければ `skipped` を返す
5. 開発ループの行なら、`cancel_row` と同じ `_loop_guard` を `RowChange(actor, loop=loop)` で呼ぶ。`loop` が `None` か、ループの状態が `absent`・`stopped` のどちらでもなければ `_loop_guard` が `Refused` を上げるので、それを握り、何も書かずに `held` と `Refused` の文を返す。行は実行中のまま残り、ループが止まった後の照合で閉じる
6. `end_found(found, 状態, actor)` で閉じ、`closed` を返す

`end_found` は `row_ended` と `lane_row_ended` を順に書く。後の書き込みで `model.Refused`・`Conflict`・書き込みの拒否が起きたら、セーブポイントまで戻して前の書き込みも消し、例外を握って `failed` と例外の文を返す。戻した行は実行中のまま残るので、次の照合でもう一度候補になる。SQLAlchemy は SQLite と PostgreSQL のどちらでも `begin_nested` を SAVEPOINT として送る。

真偽値ではなく `MissedEnd` を返すのは、「すでに閉じた・終端でなかった」と「書き込みが断られて戻した」を呼び出し元が分けて扱うためである。前者は通常の競合で知らせる必要が無く、後者と `held` だけを利用者に見せる。

呼び出し元ごとの扱いは次のとおりである。どの呼び出し元も、1 つの候補の結果によらず次の候補を処理する。

| 呼び出し元 | 書き手 | `loop` の口 | `closed` | `held`・`failed` |
| --- | --- | --- | --- | --- |
| 見守りプロセス（`_observed_rows`・`_missed_loop_ends`） | `workflow` | `launch.loop_seen` を計画の作業場所（`ctx.spec["cwd"]`）で包む | 標準エラーへ `_tell` | 標準エラーへ `_tell`（行・理由） |
| `ndf lanes status`（`_cmd_status`） | `conductor` | `launch.loop_seen` を `a.cwd` で包む | `warnings` に閉じた行 | `warnings` に行と理由 |
| `ndf lanes wait`（`wait.read_seen`） | `conductor` | 同上 | `warnings` に閉じた行 | `warnings` に行と理由 |

`--recovery` の `close_commands` が打つ `row end` には `_loop_guard` を足さない。`row end` は、開発ループの行でも conductor が行の終わりに打つ通常の終わりの口で、その時点ではループの記録がまだ止まっていないことがあり、判定を足すと正常な終わりを断るためである。代わりに、`launch.recovery_commands` が開発ループの行の `close_commands` を、ループが `absent`・`stopped` のときだけ組む（「`launch.recovery_commands`」の分岐の表）。

- `_observed_rows`・`_missed_loop_ends`
  - 副作用: 照合で行を閉じるとき、読み取りの接続（`_on_own_db`。`open_existing` は書ける開き方）で `row_ended` と `lane_row_ended` を書く。書いた行は、同じ周では終わった行として扱い直さず、次の周で最後の観測の対象になる
  - 回数: `_observed_rows` は `record_designs` と `record_diffs` の両方から 1 周に 2 回呼ばれる。スプリントの行の候補は観測の読み取りから集めるので SQL は増えず、1 回目で閉じた行は 2 回目では実行中でないので候補にならない。開発ループの行の照合は `_observed_rows` に入れず、`_one_round` の先頭で `_missed_loop_ends` を 1 回だけ呼ぶ。付け直した開発ループの行が動き続ける間に増える SQL は、1 周に 1 回である
- 新版の `ndf lanes wait`（`wait.read_seen`）とふつうの `ndf lanes status`（`_cmd_status`）
  - どちらも、計画の事象と行から知らせ・止まり・状態の一覧を組む前に照合する。順は次のとおりである
    1. 計画とレーンを読む（既存の読み取り）
    2. `reattached` が真の実行中の行があり、照合の時機（下）に当たれば、記録された ID の状態を `machines_by_id` で 1 回読み、終わっていれば `close_missed_end(…, "conductor", loop)` を呼ぶ
    3. 1 行でも `closed` なら、同じトランザクションで計画とレーンを読み直す。知らせ（`wait` が返す `lane_row_ended`）・止まり・`status` の行の一覧は読み直した値から組む。照合前の行をそのまま返さない
  - `ndf lanes wait` は、照合の結果を `Seen` の新しい欄 `missed: tuple[MissedNotice, ...]` に載せる。`MissedNotice` は行（`<レーン>/<行>`）・`outcome`（`closed`・`held`・`failed`）・理由の文と、通知済みかを見分けるキー（`<レーン>/<行>:<outcome>:<理由の文の digest_of>`）と、そのキーが `--known-missed` にあったか（`known`）を持つ。結果の `metrics.missed` は、この並びをそのまま載せる
  - 閉じた行（`closed`）の通知と、照合の警告（`held`・`failed`）は、次の決まりで返す。止まり（`stalls`）を `--known-stalls` で引き継ぐ既存の決まりと同じ形にする

    | 照合の結果 | 待ちを終えるか | 返る応答 |
    | --- | --- | --- |
    | `closed` | 終える。閉じた行の `lane_row_ended` が読み直した知らせに載り、既存の `wait_decide.done` が知らせで終える | その読みの応答。`items` に `lane_row_ended`、`warnings` に閉じた行 |
    | `held`・`failed` で、キーが `--known-missed` に無い（初めて出た問題か、理由が変わった問題） | その読みで終える（`wait_decide.done` に「`missed` のキーのうち通知済みでないものがある」を足す） | その読みの応答。`warnings` に行と理由 |
    | `held`・`failed` で、キーが `--known-missed` にある（前の応答で知らせた同じ問題） | 終えない | 待ちを終えたときの応答の `metrics.missed` に残るが、`warnings` には載せ直さない |

  - `wait_decide.next_wait` は、返す `next` に、最後に照合したときの `held`・`failed` のキーを `--known-missed` で、最後に照合した時刻を `--missed-checked-at <UNIX 時刻の秒>` で付ける。照合を省いた読みでは、照合の結果が分からないだけなので、`wait.wait` は最後に照合した結果（呼び出しの最初では、受け取った `--known-missed`）をそのまま持ち続け、`next` へ引き継ぐ。キーを消すのは、照合してその問題が出なかったと確かめた読みだけである
  - 照合の時機は、呼び出しの境をまたいで 60 秒の間隔を保つ。1 回の呼び出しの中の経過は、単調時計（`wait.wait` が受け取る `clock`。既定は `time.monotonic`）で測る。呼び出しをまたぐ経過は単調時計では比べられないので、`--missed-checked-at` だけは壁時計（差し替えのできる `wall`。既定は `time.time`）の時刻で渡す。最初の読みは、`wall()` から `--missed-checked-at` を引いた差が 0 以上 `MISSED_END_INTERVAL`（60 秒）未満なら照合を省き、残りの秒を単調時計の上の次の照合の時機にする。差が負（システム時刻が戻って、渡された時刻が未来になった）か 60 秒以上なら、渡された時刻を比べられない・古いとして捨て、その読みで照合する。以後の読みは、単調時計で前の照合から 60 秒以上たった読みでだけ照合する。別のレーンの知らせや新しい止まりで早く返り、返った `next` で打ち直しても、60 秒の内なら照合の SQL は増えない
  - この決まりにより、付け直した開発ループの行のループが動き続ける間（照合は毎回 `held`）も、同じ警告では `wait` が返らず、待ちは働く。初めて出た問題と理由が変わった問題は、検出したその読みで返るので、オーガナイザーはループの停止や書き込みの失敗への対応を待たずに知る
  - `ndf lanes status` は、照合の結果を結果の `warnings` に載せる（既存のキー。足すキーは無い）
  - 照合の時機: `ndf lanes status` は打つたびに 1 回照合する（打つ回数は利用者が決める）。`ndf lanes wait` は上のとおり、`--missed-checked-at` で呼び出しの境をまたいで 60 秒の間隔を保つ
  - 旧版の見守りプロセスが動き続ける間と、見守りプロセスが観測しない開発ループの行は、この経路でも閉じる。このため、付け直した後に旧版の書き手が終わりを確定しても、オーガナイザーの手順による確認を待たずに閉じる

`ndf lanes wait` の照合の時機は、次の 3 案を比べて決めた。既定の待ちの上限（50 分）と読み直しの間隔（5 秒）で、付け直した行が 1 つ動き続けるときの数である。

| 案 | 50 分の待ちで増える SQL | 取りこぼしを閉じるまでの時間 |
| --- | --- | --- |
| 読み直しのたびに照合する | 約 600 回 | 5 秒以内 |
| 60 秒ごとに照合する（採る） | 約 50 回 | 60 秒以内 |
| 呼び出しの最初だけ照合する | 1 回 | 次の `wait` まで（最長 50 分） |

60 秒ごとを採るのは、取りこぼしを閉じるまでの時間を見守りの周（新版の見守りプロセスが閉じる経路）と同じ程度に保ちつつ、Value 2 の「役に立たない繰り返しに費用を使わない」に沿って SQL を読み直しの回数の 12 分の 1 に減らすためである。最初だけにすると、旧版の見守りプロセスが動き続ける間、終わった行が枠を使い続け、後続の行の開始が最長で待ちの上限まで遅れる。

付け直していない行の取りこぼしは、ふつうの `ndf lanes status` では照合しない。照合の対象を付け直した行に絞るのは、旧版の書き手と同時に確定して取りこぼすのが付け直した行だけで（決定 7）、ほかの行のために `ndf lanes status` のたびに SQL を足さないためである。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `MISSED_END_INTERVAL` | 定数 | `plan/wait.py` | `60`（秒。`ndf lanes wait` が付け直した行を照合し直す最短の間隔） |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `close_missed_end` | 行を閉じる書き込みの違反・衝突 | 既存の決まり、同時の書き込み | `checked_write`・`store.append_latest` | セーブポイントまで戻し、`failed` と例外の文を返す。計画の排他はセーブポイントの外で取っているので残る。ほかの行は続ける | 上の呼び出し元の表のとおり（見守りのログか `warnings`） | 行は実行中のまま残るので、次の照合で打ち直す |
| `close_missed_end` | 開発ループの状態を確かめられない | ループが動いている・別の作業に結び付いている・読めない・口が無い | `_loop_guard` | 何も書かずに `held` と理由を返す | 同上 | 行は実行中のまま残る。ループが止まれば次の照合で閉じる |
| `_recovered_finals` | 最後の観測の書き込みの失敗 | 計画が動いていない | `record_touches` | 既存の `_record` の扱い | 既存のとおり | 次の周で打ち直す |

照合の失敗で周全体を止めないのは、照合が観測の付け足しで、ほかの行の観測を遅らせないためである。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_recovered_finals` | 復旧で中止したスプリントの行に 1 回目で `files: null` | 開発ループの行には書かない。最後の観測が付いた行には書かない | 無し |
| `_observed_rows`（照合） | 旧版の書き手を模した並びで、行がスプリントと同じ終わり方で閉じ、書き手が `workflow`、`lane_row_ended` が書かれる | 行のスプリントを読む回数が照合の前と同じ | 無し |
| `_missed_loop_ends`・`_one_round` | 付け直した開発ループの行で、ループが止まっていれば閉じる | 1 周の間に `machines_by_id` が 1 回だけ呼ばれる（`record_designs` と `record_diffs` が `_observed_rows` を 2 回呼んでも増えない。数える差し替え）。付け直した開発ループの行が無ければ SQL が増えない | ループが動いていれば閉じず、`_tell` に理由が出る |
| `close_missed_end` | 排他の中で読み直した行とスプリントで閉じて `closed` | 候補を集めた後に別の書き手が閉じていれば何も書かずに `skipped` | 記録された ID が実在する別のスプリントを指す行で、そのスプリントが終わっていても閉じない（`skipped`）。開発ループの行で、ループが `running`・`foreign`・`unreadable`・口が `None` なら書かずに `held`。`lane_row_ended` の書き込みで例外を起こす差し替えで、`failed` が返り、`row_ended` も残らず、行は実行中のまま、ほかの候補の行は閉じる。PostgreSQL の方言を模した接続で、同じ計画の 2 つの候補のうち 1 つ目を `failed` にすると、排他の SQL がセーブポイントの外で 1 回だけ送られ、2 つ目の候補を処理する時点でもトランザクションが排他を持っている（SAVEPOINT の前に排他の SQL があり、ROLLBACK TO SAVEPOINT の後に排他の記録が残っていて、それがセーブポイントの外で取ったものである） |
| `_cmd_status`（照合） | 付け直した後にスプリントだけが終わった並び（旧版の書き手を模す）で、返す行の一覧でその行が終わっていて、`warnings` に閉じた行が載る。照合が `failed`・`held` を返すと `warnings` に理由が載る | 付け直した行が無い計画で SQL が増えない | 無し |
| `wait.read_seen`・`wait.wait`（照合） | `wait.wait` の入口から、`clock`・`wall`・`sleep` を差し替えて打つ。付け直した後にスプリントだけが終わった並びで、最初の読みで待ちを終え、同じ応答の `items` に閉じた行の `lane_row_ended` が、`warnings` に閉じた行が載る | 2 回目以降の読みは、差し替えた時計で 60 秒たつまで `machines_by_id` を呼ばない。`wall` を戻して `--missed-checked-at` が未来になると、最初の読みで照合する（時刻が追いつくまで省かない）。`clock` は戻らない前提の単調時計で、呼び出しの中の間隔は `wall` を動かしても変わらない。警告を返した後、別のレーンの知らせで照合を省いた読みで返り、その `next` で打ち直して同じ警告を照合する、の順で打つと、照合を省いた読みの `next` にも `--known-missed` が残り、3 回目の照合では返らない。別のレーンの知らせで 60 秒の内に 3 回続けて返り、それぞれの `next` で打ち直しても、`machines_by_id` の呼び出しは 60 秒あたり 1 回（`--missed-checked-at` で引き継ぐ）。付け直した行が無い計画で SQL が増えない | 照合が初めて `held` を返すと、その読みで待ちを終え、`warnings` に理由が載り、`next` に `--known-missed` が付く。その `next` で打ち直すと、同じ `held` では待ちを終えない。理由が変わる（`held` から `failed`、または理由の文が変わる）と、その読みで終える |

## 生成物・結果のスキーマとオーガナイザーの手順

満たす決定: 決定 3・決定 7、受け入れ条件 10

分け方の理由: 関数を持たない。引数の生成物は `ndf check --write-spec` で作り直し、手で書かない。結果のスキーマは手で書く。

公開の引数を変える単位は、その単位の中で生成物を作り直す。NDF を変える Pull Request では `.github/workflows/script-structure.yml` が `ndf check` を打ち、生成物が CLI の引数の定義と合わなければ落ちるためである。

| 生成物・スキーマ | 変える中身 | 変える単位（実装計画のタスク） |
| --- | --- | --- |
| `commands.md`・`lanes.args.schema.json`（生成物） | `row cancel --by` | Task 6 |
| 同上 | `row reattach` | Task 7 |
| 同上 | `lanes status --recovery` | Task 9 |
| 同上 | `lanes wait --known-missed`・`--missed-checked-at` | Task 8 |
| 同上（`relay.args.schema.json`・`loop.args.schema.json` と `commands.md`） | `relay stop --seat`・`loop stop --row` | Task 9 |
| `lanes.result.schema.json`（手書き） | `metrics` に `replayed`（真偽値。復旧の応答の打ち直しで何も書かなかったか）を足す。`row`・`seq`・`sprint_id`・`state`・`next_row` は既にある | Task 6 |
| `lanes.result.schema.json`（手書き） | `metrics` に `missed`（`lanes wait` の結果だけが持つ。配列で、要素は `row`（`<レーン>/<行>`）・`outcome`（`closed`・`held`・`failed`）・`reason`（文字列）・`key`（通知済みを見分けるキー）・`known`（真偽値。前の応答で知らせた同じ問題か）を持つオブジェクト。最後に照合した結果を載せ、問題が無ければ空の配列。必須にしない）を足す | Task 8 |
| 同上 | `items` の要素に、`--recovery` の項目のキー（設計書の「`--recovery` の項目」の表）を足す。既存の `lane` だけを使い回し、行の状態は新しいキー `row_state`（文字列）に載せる。既存の `state` は使い回さない（ふつうの `status` と `wait` の項目で別の意味を持つため）。`wrapper` は状態の文字列（`stopped`・`running`・`foreign`・`unknown`）、`loop` は `status`・`row` を持つオブジェクトか `null` とする。足すキーはどれも必須にせず、ふつうの `status` と `wait` の項目は今のキーのまま通る | Task 9 |

結果のスキーマは `metrics` と `items` の要素を閉じている（載せていないキーを持つと通らない）。キーを足さないと、結果をスキーマで検証する呼び出し元が、`replayed` や復旧の項目を含む結果を拒む。このため Task 6・Task 8・Task 9 は、CLI が実際に出した JSON を `lanes.result.schema.json` で検証するテストを置く（`row cancel` の実行中の行の応答と打ち直しの応答、`status --recovery` の結果、ふつうの `status` と `wait` の結果、通知済みの警告（`known` が真の要素）を含む `wait` の結果）。`status --recovery` の結果では、各項目が `row_state` を文字列で持ち `state` を持たないこと、`wrapper` が文字列であることも確かめる。`parallel.md` の手順が読むキー（`row_state`・`wrapper`・`loop.status`・`loop.row`・`recorded_id`）は、この同じ契約の名前と型で書く（Task 10）。

`parallel.md`（Task 10）には次を書く。

- 設計書の「誤った ID で残った行の直し方」の手順
- `recovery_commands` の並びの表と、`relay stop` を打つ直前の確かめ
- 候補が無い行を続けるときの `row add` と、その前に確かめる依存
- 誤って閉じたときの扱い
