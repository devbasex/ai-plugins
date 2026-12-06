# レーンの行: その行のスプリントを指す ID だけで始め、どのスプリントも指さない ID で残った行を CLI で直せるようにする詳細設計（#4685）

元の設計書: [issue-4685-design.md](./issue-4685-design.md)

## モジュールマップ

触るファイルは次のとおりである（`*` は新設の関数を持つファイル。新設のファイルは無い）。

```text
plugins/ndf/
├── contracts/workflow/progress.json          事象 row_reattached を足す
├── contracts/schemas/io/lanes.args.schema.json  生成物（ndf check --write-spec）
├── docs/contracts/commands.md                生成物（ndf check --write-spec）
├── skills/development-workflow/references/parallel.md  オーガナイザーの手順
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
    └── plan/touches.py         復旧で中止した行の最後の観測、見守りの照合
```

依存の向きは、次の 2 本の一方向である。

- `store` ← `command` ← `run` ← `lane.types` ← `lane.fold` ← `lane` ← `lane.launch` ← `plan` ← `plan.status_view`・`plan.touches` ← `plan.cli`
- `gate.answering` ← `gate.entry`

`command` と `run` は `lane` を読み込めない（`lane` が `command` を読み込むため）。このため、`ndf progress new`・`cancel` と完了の書き込みは、`gate` が組んだ口（関数）を引数で受けて `lane` を呼ぶ。既存の `run.Env.ended`（`gate.answering.lane_env`）と同じ渡し方である。

分け方の理由:

- 行のスプリントの名前 `sprint_name` を `lane/launch.py` から `lane/types.py` へ移す。`lane/launch.py` は `lane` を読み込むので、`lane/__init__.py` の判定から `launch` を呼ぶと循環する。名前の組み立ては 1 か所に保ち、`launch` は `types` から読む（決定 1。設計書の「行を始めるコマンドの並びが作るスプリント」）
- `gate/entry.py` と `gate/answering.py` は設計書の構成要素の表に無い。上の依存の向きのため、`ndf progress new`・`cancel` へレーンの口を渡す場所として触る（設計書の「設計の結果」の触るファイルにも足した）
- 新設のファイルは作らない。どの関数も、今その責務を持つモジュールに置ける

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `contracts/workflow/progress.json` | 変更 | 事象の決まり | 無し | — | 事象 `row_reattached` |
| `src/ndf/progress/store.py` | 変更 | 進行の記録の DB | `model` | モジュール | `MachineRow`（新設）、`machines_by_id`（新設）、`machines_by_name`（新設） |
| `src/ndf/progress/command.py` | 変更 | `ndf progress` の工程を流さないサブコマンド | `store` | モジュール | `LaneHooks`（新設）、`_cmd_new`（変更）、`_cmd_cancel`（変更）、`_append`（変更） |
| `src/ndf/progress/run.py` | 変更 | 工程を流すサブコマンド | `command` | `Env`・モジュール | `Env.ending`（欄を足す）、`append`（変更）、`_complete`（変更） |
| `src/ndf/progress/gate/answering.py` | 変更 | レーンへの口を組む | `lane`・`run` | モジュール | `lane_hooks`（新設）、`lane_env`（変更） |
| `src/ndf/progress/gate/entry.py` | 変更 | `ndf progress` の入口 | `answering`・`command` | モジュール | `progress_main`（変更） |
| `src/ndf/progress/lane/types.py` | 変更 | レーンの型と定数 | `model` | モジュール | `digest_of`（移す）、`sprint_name`（移す）、`OwnSprint`（新設）、`LaneRow.recovered`（欄を足す） |
| `src/ndf/progress/lane/fold.py` | 変更 | 事象の畳み込み | `types` | モジュール | `_row_from`（変更） |
| `src/ndf/progress/lane/__init__.py` | 変更 | レーンのステートマシンの書き込み | `store`・`command`・`types`・`fold` | モジュール | `lock_plan`・`own_sprints`（新設）・`names_own_sprint`（新設）・`RowChange`・`start_row`・`sprint_row`・`end_found`（新設）・`end_row`・`record_answer_at`（新設）・`record_answer`・`record_resumed`・`_mark`・`_locked_row`・`cancel_row`・`reattach_row`（新設）・`lock_sprint_plan`（新設）・`guard_new_sprint`（新設） |
| `src/ndf/progress/lane/launch.py` | 変更 | 行を始める・止めるコマンドの並び | `lane`・`types` | モジュール | `RecoveryTarget`（新設）、`recovery_commands`（新設）、`loop_state`（新設）、`sprint_name`・`_digest`（`types` から読む） |
| `src/ndf/progress/plan/__init__.py` | 変更 | 計画のステートマシンの書き込み | `lane` | モジュール | `answered_row`、`answer_request` |
| `src/ndf/progress/plan/cli.py` | 変更 | `ndf lanes` | `plan`・`lane`・`launch`・`status_view` | モジュール | `_cmd_status`、`_row_change`、`_row_end`、`_row_resumed`、`_row_cancel`、`_row_reattach`（新設）、`_arg_by`（新設）、`_record_request_answer`、`_recovery_view`（新設） |
| `src/ndf/progress/plan/status_view.py` | 変更 | `ndf lanes status` の出力 | `lane`・`launch` | モジュール | `RecoveryRead`（新設）、`recovery_reads`（新設）、`recovery_items`（新設） |
| `src/ndf/progress/plan/touches.py` | 変更 | 触る場所の観測 | `lane`・`store` | モジュール | `_observed_rows`、`_sprint`、`_recovered_finals`（新設） |
| `skills/development-workflow/references/parallel.md` | 変更 | オーガナイザーの手順 | 無し | — | — |
| `docs/contracts/commands.md`・`contracts/schemas/io/lanes.args.schema.json` | 変更 | 生成物 | 無し | — | — |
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
| `lock_sprint_plan` | `lane/__init__.py` | 新設 | `(conn, sprint_id: str) -> Optional[str]` | スプリントの親がレーンなら、その計画の排他を取り、計画の ID を返す。レーンの外なら何もせず `None` |

- `lock_plan`
  - 事後条件: `conn.info[PLAN_LOCKS_KEY]` が、取った計画の ID を持つ。キーはトランザクションごとに消す必要がある。このため、`store.transaction` と `retrying_transaction` が開いた接続にだけ置く（接続はトランザクションごとに取り直すので、閉じれば消える）
  - 副作用: PostgreSQL で最初の 1 回だけ `pg_advisory_xact_lock` を送る

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `PLAN_LOCKS_KEY` | 定数 | `lane/__init__.py` | `"ndf.plan_locks"`（`conn.info` のキー） |

`conn.info` は SQLAlchemy の接続ごとの辞書で、プールへ戻すと消えない。`store.transaction` は `engine.begin()` で接続を借りる形である。このため、トランザクションを閉じる時点で `conn.info.pop(PLAN_LOCKS_KEY, None)` を打つ処理を、`store.transaction` の終わりに足す（`store.py` の変更に含める）。取り残すと、次のトランザクションで排他を取らずに進むためである。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 行の開始・中止・付け直し、書く経路の行の検索、スプリントの作成・完了・中止 | 計画のレーンの事象と、行のスプリントのステートマシン | 最初に `lock_plan`（PostgreSQL は advisory lock、SQLite は書くトランザクションが 1 つ） | トランザクションの終わりで外れる。中断すれば何も確定しない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `lock_plan` | PostgreSQL の方言を模した接続で、完了 1 件の間に送る排他の SQL が 1 回 | 別の計画は別に取る。トランザクションを閉じた後は取り直す | 無し |
| `lock_sprint_plan` | 親がレーンのスプリントで計画の ID を返し排他を取る | 親が無い・親がレーンでないで `None`、SQL の排他を送らない | 無いスプリントの ID で `None` |

## 行の検索と行を終える処理

満たす決定: 決定 2・決定 10、不変条件 I2、受け入れ条件 3・5・6

分け方の理由: 「探す」（`sprint_row`）と「見つけた行を終える」（`end_found`）と「見つけた行へ回答を書く」（`record_answer_at`）を分ける（決定 2）。`end_row`・`record_answer`・`record_resumed` は返り値を変えずに組み合わせて呼ぶ。CLI・回答の宛先・復旧・見守りの照合の 4 か所は、選んだ行を `end_found` か `record_answer_at` へ直接渡す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `sprint_row` | `lane/__init__.py` | 変更 | `(conn, sprint_id: str, lock: bool = False) -> Optional[tuple[str, str, LaneRow]]` | `lock` が真なら計画を特定した後に排他を取ってからレーンを読み、記録された ID が一致し `names_own_sprint` が真の行だけを返す |
| `end_found` | `lane/__init__.py` | 新設 | `(conn, found: tuple[str, str, LaneRow], outcome: str, actor: str, payload: Optional[dict] = None) -> Optional[dict[str, Any]]` | 選んだ行が実行中なら `row_ended` と（計画が終わっていなければ）`lane_row_ended` を書き、次に始める行を返す |
| `end_row` | `lane/__init__.py` | 変更 | `(conn, sprint_id, outcome, actor) -> Optional[dict]`（変えない） | `sprint_row(lock=True)` と `end_found` を呼ぶ。返り値の約束は変えない |
| `record_answer_at` | `lane/__init__.py` | 新設 | `(conn, found: tuple[str, str, LaneRow], answer: dict, actor: str) -> int` | 選んだ行へ `row_answered` を書く |
| `_mark` | `lane/__init__.py` | 変更 | 変えない | `sprint_row(lock=True)` で探す |
| `_locked_row` | `lane/__init__.py` | 変更 | 変えない | 排他の外の `sprint_row` は計画の ID を知るためだけに使い、排他を取った後に読み直した行が同じ ID を持ち `names_own_sprint` が真のときだけ返す |

- `sprint_row`
  - 事前条件: `lock` が真のときは、書くトランザクションの中で呼ぶ
  - 事後条件: 返す行の `sprint_id` は引数の ID に等しく、その ID はその行のスプリントを指す
- `end_found`
  - 事後条件: 行が実行中だったなら、行は `outcome` で終わっている。終わっていた行には何も書かない（2 回目の `row end` が `ok` のままになる）
  - 副作用: `checked_write` と `store.append_latest`

`end_found` の `payload` は、復旧の中止が `recovery`・`by`・`caller` を `row_ended` に足すための引数である。通常の終わりは `None` で、今と同じ `{"sprint_id": …}` だけを書く。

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
| `RowChange` | `lane/__init__.py` | 変更 | `dataclass(actor, reason=None, index=None, caller: Optional[str] = None, by: Optional[str] = None)` | 呼び出し元の役割と承認の印を運ぶ |
| `cancel_row` | `lane/__init__.py` | 変更 | `(conn, plan_id, lane, key, change) -> Optional[dict[str, Any]]` | 最初に `lock_plan`。未着手の行なら今のとおり `row_cancelled` を書いて `None`。それ以外は I4 → 打ち直し → I3 → 行のスプリントの順に確かめ、実行中の行を `end_found` で中止にして「復旧の応答」を返す |
| `_recovery_guard` | `lane/__init__.py` | 新設 | `(lane: str, row: LaneRow, change: RowChange) -> None` | 呼び出し元が `organizer` で `by` が `human` でなければ `Refused`（I4） |
| `_last_recovery` | `lane/__init__.py` | 新設 | `(conn, view: PlanView, lane: str, key: str, kind: str) -> Optional[model.Event]` | 行の最後の復旧の事象（`row_reattached` か、復旧の印つきの `row_ended`）を読む |
| `_recovery_answer` | `lane/__init__.py` | 新設 | `(conn, plan_id, lane, key, seq: int, replayed: bool) -> dict[str, Any]` | 「復旧の応答」（`row`・`seq`・`sprint_id`・`state`・`next_row`・`replayed`）を今の行から組む |

`cancel_row` の返り値の型を `None` から `Optional[dict]` へ変えるのは、実行中の行の中止だけが「復旧の応答」を返すためである。未着手の行の中止は `None` を返し、既存の呼び手は返り値を読まないので変わらない。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `cancel_row` | 未着手 | `row_cancelled` を書き `None`（今のとおり。役割と印を見ない） |
| `cancel_row` | 未着手でない、かつ（役割が `organizer` でない、または `by` が `human` でない） | `Refused`（ほかの判定より先。前回の内容を載せない） |
| `cancel_row` | 終わった行で、最後の `row_ended` が復旧の印つきで、理由と印が同じ | 書かずに応答（`replayed` 真、`seq` は初回） |
| `cancel_row` | 終わった行で、復旧の印つきだが理由か印が違う | `Refused`。summary に前回の `seq`・理由・印 |
| `cancel_row` | 終わった行で、復旧の印が無い | `Refused` |
| `cancel_row` | 実行中で、記録された ID のステートマシンが実在する | `Refused`。行のスプリントを指すなら `ndf progress cancel` の手順、指さないなら「この変更の範囲で直す手段が無い」（決定 4） |
| `cancel_row` | 実行中で、記録された ID が無く、行のスプリントが 1 つある | `Refused`。summary に `row reattach` と打ち切りの手順 |
| `cancel_row` | 実行中で、記録された ID が無く、候補が 2 つ以上 | `Refused`。summary に候補の ID |
| `cancel_row` | 実行中で、記録された ID が無く、行のスプリントも無い | `end_found(..., CANCELLED, "conductor", {"sprint_id", "recovery": True, "by", "caller"})`、応答（`replayed` 偽） |

この順は決定 6（役割を先に）と決定 9（打ち直しを次に）に従う。記録された ID の実在は `machines_by_id`、行のスプリントは `own_sprints` で読み、どちらも 1 回の SQL である。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `cancel_row` | 上の表の `Refused` の行 | 表のとおり | 関数の中 | 呼び出し元へ返す | `stopped`（終了コードは既存の `Refused` と同じ） | 書いていない。条件を直して打ち直せる |
| `cancel_row` | 計画の決まりの違反 | 既存の決まり | `checked_write` | `Refused` | `stopped` | トランザクションごと戻る |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `cancel_row` | 行のスプリントが無い実行中の行が中止になり、`lane_row_ended` と印が残る | 中止した計画では `lane_row_ended` を書かない。同じ要求の打ち直しで `replayed` 真・同じ `seq` | 役割・印の不備（実行中・打ち直しとも前回の内容を載せない）、実在する ID、行のスプリントあり、候補 2 つ、印の無い終わった行、内容の違う打ち直し |
| `_recovery_guard` | `organizer`・`human` で通る | 無し | `conductor`・`workflow`・印無しで `Refused` |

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
  - 副作用: レーンへ `row_reattached`（書き手 `conductor`、理由必須、payload は `sprint_id`・`previous_sprint_id`・`by`・`caller`）。続けて `row_ended` と `lane_row_ended`、または `row_answered`
- `_redeliver_answer`
  - 対象: 計画の `request_answered` のうち、次をすべて満たすもの
    - payload の `row` がこの行である
    - payload の `sprint_id` が `previous` に等しい
    - この行に同じ `request` の `row_answered` が無い
    - リクエストが閉じていない
  - 書き手: `organizer`（`row_answered` の既存の書き手。決まりを変えないため）

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `reattach_row` | 役割が `organizer` でない、または `by` が `human` でない | `Refused`（ほかの判定より先） |
| `reattach_row` | 最後の `row_reattached` と付け直し先・理由・印が同じ、行が実行中で付け直し先が終わっている | `_close_if_ended`、応答（`replayed` 偽、`seq` は初回） |
| `reattach_row` | 同じ内容の打ち直しで、上に当たらない | 書かずに応答（`replayed` 真、`seq` は初回） |
| `reattach_row` | 内容の違う打ち直し | `Refused`。summary に前回の `seq`・付け直し先・理由・印 |
| `reattach_row` | 行が実行中でない | `Refused` |
| `reattach_row` | 記録された ID のステートマシンが実在する | `Refused`（決定 4） |
| `reattach_row` | `_own_refusal` が文を返す（終わっていることは除く） | `Refused`（I1） |
| `reattach_row` | 初回で、付け直し先が終わっている | `row_reattached`、`_close_if_ended` |
| `reattach_row` | 初回で、付け直し先が動いている | `row_reattached`、`_redeliver_answer` |

付け直しは、付け直し先が終わっていても受ける。I1 の「実行中にするときは終わっていない」は行を実行中にする `row start` の条件で、付け直しは行の終わりを写すためにも使うためである（決定 3 の打ち切りの並び）。このため `_own_refusal` は「終わっている」を断る理由に含めるかを引数で選ばず、`reattach_row` は返った `OwnSprint` の `found` と `sprint_id` の一致だけを見る。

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
| `reattach_row` | 動いている付け直し先で `sprint_id` が変わり開始の番号は変わらない | 付け直し先が完了・中止なら行も同じ終わり方。中止した計画で `lane_row_ended` を書かない。旧版の書き手を模した並びで打ち直すと閉じて `replayed` 偽 | 役割・印の不備、内容の違う打ち直し、実行中でない、実在する ID、I1 を満たさない |
| `_redeliver_answer` | 計画にだけある回答を 1 件届け直す | 閉じたリクエスト・行に届いた回答は届け直さない | 対象が無ければ何も書かない |

## 回答の宛先

満たす決定: 決定 2、不変条件 I2

分け方の理由: 宛先の選び方は `answered_row` の 1 か所に置き、排他の中で選んだ行を `record_answer_at` へ渡す。承認ゲートの回答は、先に決めた宛先を `answer_request` の引数で渡して比べる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `answered_row` | `plan/__init__.py` | 変更 | `(conn, pid, rows, request) -> Optional[tuple[str, str, LaneRow]]` | 作業の ID（`sprint_state`）がある分岐は `sprint_row`（I2）で、無い分岐は実行中の行の記録された ID を `names_own_sprint` で確かめて選ぶ。返りに行を足す |
| `answer_request` | `plan/__init__.py` | 変更 | `(conn, pid, key, answer, expected: Optional[tuple[str, str]] = None) -> tuple[bool, bool]` | 行への記録が要るリクエストで宛先が決まらないか、`expected` と違えば、何も書かずに `Refused`。決まれば計画へ書き、`record_answer_at` へ選んだ行を渡す |
| `_record_request_answer` | `plan/cli.py` | 変更 | 変えない | 排他の外で決めた宛先（行のキー, スプリントの ID）を `answer_request` の `expected` へ渡す |

`answered_row` の返りに行を足すのは、`answer_request` が `record_answer_at` へ行を渡すためである。作業の ID が無い分岐で `names_own_sprint` を使うには、実行中の行のスプリントの記録を 1 件読む（`store.read_machine`）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `answer_request` | 宛先が決まらない | 行の ID が誤っている、実行中の行が無い | 関数の中 | `Refused` | `stopped`。summary に「行の ID が誤っていれば復旧してから回答し直す」 | 計画にもレーンにも書いていない。復旧の後に打ち直せる |
| `answer_request` | 宛先が `expected` と違う | 間に前の行が終わり次の行が始まった | 関数の中 | `Refused` | `stopped`。summary に「承認はスプリントに記録済みで、計画とレーンには書いていない」 | スプリントの承認は残る。`ndf lanes status` で確かめて閉じるか回答し直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `answered_row` | 両方の分岐で正しい行を返す | `release_ready` は `None` | 誤った ID の行で `None` |
| `answer_request` | 計画とレーンへ書き、`sprint_row` を呼び直さない | `release_ready` は計画にだけ書く。同じ回答の 2 回目は書かない | 宛先が決まらない・`expected` と違うで `Refused`、何も書かない |

## `ndf progress new` とスプリントの終端の書き込み

満たす決定: 決定 7、受け入れ条件 6

分け方の理由: `command` と `run` は `lane` を読み込めない。このため、レーンへの口を `command.LaneHooks` に束ねる。`gate.answering.lane_hooks` が `lane` の関数で口を埋め、`gate.entry.progress_main` が渡す。完了の口は既存の `run.Env.ended` を使い、排他の口だけを `Env` に足す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `LaneHooks` | `command.py` | 新設 | `dataclass(creating: Callable[[Connection, Optional[str], str, str], None], ending: Callable[[Connection, str], Any], cancelled: Callable[[Connection, str], Any])`。既定はどれも何もしない | スプリントの作成の前・終端を書く前・中止の後にレーンへ打つ口 |
| `_cmd_new` | `command.py` | 変更 | 変えない | `create_machine` の前に、同じトランザクションで `hooks.creating(conn, parent, repo, name)` を打つ |
| `_cmd_cancel` | `command.py` | 変更 | 変えない | `_append` の書き込みの前に `hooks.ending`、後に `hooks.cancelled` を同じトランザクションで打つ |
| `_append` | `command.py` | 変更 | `(st, machine_id, build, before=..., after=...) -> list[int]` | 書く前と後に打つ口を受ける（既定は何もしない） |
| `Env.ending` | `run.py` | 新設（欄） | `Callable[[Any, str], Any]`、既定は何もしない | 完了の終端を書く前に打つ口 |
| `append` | `run.py` | 変更 | `(st, machine_id, build, after=..., before=...) -> list[int]` | 書く前に `before` を打つ |
| `_complete` | `run.py` | 変更 | 変えない | `append(..., before=d.env.ending, after=d.env.ended)` で呼ぶ |
| `lane_hooks` | `gate/answering.py` | 新設 | `() -> command.LaneHooks` | `guard_new_sprint`・`lock_sprint_plan`・`end_row(…, CANCELLED, run.ACTOR)` で口を埋める |
| `lane_env` | `gate/answering.py` | 変更 | 変えない | `ending=lambda conn, mid: lane.lock_sprint_plan(conn, mid)` を足す |
| `progress_main` | `gate/entry.py` | 変更 | 変えない | `new`・`cancel` を `lane_hooks()` を足した引数で `command` へ渡す |
| `guard_new_sprint` | `lane/__init__.py` | 新設 | `(conn, parent: Optional[str], repo: str, name: str) -> None` | 親がレーンなら計画の排他を取る。次のどちらかに当たれば `Refused`。(1) 名前が行のスプリントの名前に当たる行が未着手でない。(2) 同じ親と名前のスプリントが既にある |

- `_cmd_new`・`_cmd_cancel`
  - 事前条件: `a.lane_hooks` が無ければ `command.NO_LANE`（何もしない口）を使う。`gate.entry` を通らない呼び出し（テストなど）も今のとおり動く
- `guard_new_sprint`
  - 副作用: `parent` が `None` か、レーンでなければ何もしない（SQL は親の記録を 1 件読むだけ）。名前の当たる行は、計画の全レーンの行の `sprint_name(...)` と比べて探す

この変更で、`ndf progress cancel` の中止の口が `end_row` を呼ぶようになる。このため、続けて conductor が打つ `row end --outcome cancelled` は、終わった行への 2 回目として `ok` を返す（決定 7）。`launch.cancel_commands` は変えない。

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
| `guard_new_sprint` | 未着手の行のスプリントを作れる | 親がレーンでなければ何もしない | 実行中・終わった行の名前、同じ親と名前の既存（リポジトリのキー違い）で `Refused` |
| `_cmd_cancel` | 中止だけで行が中止になり、続く `row end --outcome cancelled` が `ok` | 計画の外のスプリントは今のとおり | 無し |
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
| `_row_change` | `plan/cli.py` | 変更 | 変えない | `caller=caller_actor(os.environ)`・`by=a.by` を足す |
| `_row_cancel` | `plan/cli.py` | 変更 | 変えない | `cancel_row` が応答を返せばそれを結果の欄に、`None` なら今のとおり `row` を返す |
| `_row_reattach` | `plan/cli.py` | 新設 | `(a, conn, pid) -> dict[str, Any]` | `reattach_row` を呼び、「復旧の応答」を結果の欄に載せる |
| `_arg_by` | `plan/cli.py` | 新設 | `(p, required: bool) -> Any` | `--by`（`choices=["human"]`）を足す。`cancel` は任意、`reattach` は必須 |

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

## `ndf lanes status --recovery`

満たす決定: 決定 3・決定 4・決定 10、受け入れ条件 8（付け直しの前に、記録も保存先も変えないコマンドで確かめる）

分け方の理由: 次の 3 つを分ける。

- DB を読む部分（`recovery_reads`）
- 外のプロセス（ラッパーの一覧・`ndf loop get`）を読む部分（`_recovery_view`）
- 両方から欄を組む純粋な部分（`recovery_items`）

`ndf lanes status` の既存の流れ（DB を閉じてから生死の材料を読む）と同じ順にするためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_cmd_status` | `plan/cli.py` | 変更 | 変えない | `a.recovery` なら `_recovery_view` へ渡し、そうでなければ今のとおり |
| `_recovery_view` | `plan/cli.py` | 新設 | `(a, where: run.Where) -> dict[str, Any]` | `store.open_existing(read_only=True)` で開いて `recovery_reads` を読み、閉じてからラッパーと開発ループの状態を読み、`recovery_items` の結果を欄 `recovery` に載せる |
| `RecoveryRead` | `plan/status_view.py` | 新設 | `NamedTuple(lane, row: LaneRow, kind, recorded: Optional[MachineRow], own: OwnSprint, plan_done: bool)` | DB から読んだ 1 行分の材料 |
| `recovery_reads` | `plan/status_view.py` | 新設 | `(conn, view: PlanView, rows) -> list[RecoveryRead]` | 実行中のスプリントの行と開発ループの行の記録された ID を `machines_by_id` の 1 回で、対象の行の候補を `own_sprints` の 1 回で読み、復旧の対象と終わりの取りこぼしの行を返す |
| `recovery_items` | `plan/status_view.py` | 新設 | `(view: PlanView, reads: list[RecoveryRead], wrappers: Optional[dict], loops: Mapping[str, Optional[dict]]) -> list[dict[str, Any]]` | 設計書の欄 `recovery` の各行を組み、`launch.recovery_commands` の並びを載せる |
| `loop_state` | `lane/launch.py` | 新設 | `(loop: str, run: Optional[Any] = None) -> Optional[dict[str, Any]]` | `ndf loop get <ループ>` を打ち、`status` と `row` を返す。読めなければ `None` |

- `recovery_reads` が載せる行
  - 復旧の対象: 記録された ID のステートマシンが無い行、親がそのレーンでない行、行のスプリントの名前と違う行
  - 取りこぼし: 記録された ID が行のスプリントを指し、行は実行中なのにそのスプリントが終わっている行
- `_recovery_view` の副作用: DB は読み取り専用。ラッパーの一覧（`launch.wrappers`）を 1 回、開発ループの行ごとに `ndf loop get` を 1 回起動する

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_recovery_view` | 保存先の準備が要る | DB が無い・形の番号が違う・旧い形式の保存先がある | `store.open_existing` の `StoreNotReady`・`StoreFormatNewer` | 止める | `stopped`。summary に「ふつうの `ndf lanes status` を先に打つ」 | 何も変えていない |
| `_recovery_view` | ラッパーの一覧を読めない | `ndf relay ls` の失敗 | `launch.wrappers` が `None` | 既定値で続ける（ラッパーは「不明」） | `abort_commands` の先頭に `relay stop` を入れる（止める必要があるかを判断できないので、止める側へ倒す。動いていなければ `ok` で返る） | 読むだけ |
| `loop_state` | ループを読めない | ループが無い・コマンドの失敗 | 終了コードと JSON | `None` を返す | 行の `loop` は `null`、`continue_blocked` に「ループの状態を読めない」 | 読むだけ |

ラッパーの一覧を読めないときの扱いは設計書の決定に無いので、ここで決めた。`ndf relay stop` は動いていないラッパーに `ok` を返すので、入れても害が無く、抜くと次の行の作業を止め損なうためである。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `recovery_reads` | 名前だけの ID・リポジトリのキーが無い ID・候補 0・候補 2・候補が終わっている・実在する別のスプリントを、スプリントの行と開発ループの行で正しく載せる | 正しい行は載せない。取りこぼしの行は載せる。行の数によらず SQL は 2 回 | 無し |
| `recovery_items` | 欄の値が設計書の表のとおり | 計画が終わっていれば `continue_commands` が空 | ループに結び付いた行の ID が候補と違えば `continue_blocked` |
| `_recovery_view` | `open_existing(read_only=True)` を呼び `open_store` を呼ばない | 事象が増えない。ふつうの `ndf lanes status` の出力は変わらない | 旧い形式の保存先で `stopped`、ファイルと DB が変わらない |

## `launch.recovery_commands`

満たす決定: 決定 3・決定 10

分け方の理由: 今の状態を 1 つの値（`RecoveryTarget`）にまとめて渡し、関数は外を読まずに並びだけを組む。`launch.cancel_commands` と同じく、テストで状態の組み合わせを並べて確かめられるようにするためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `RecoveryTarget` | `lane/launch.py` | 新設 | `NamedTuple(plan, lane, row, wrapper: Optional[str], loop: Optional[str], loop_row: Optional[str], candidate: Optional[str], candidate_done: bool, decided: bool, plan_done: bool, lane_stopped: bool)` | 並びを組む材料。`wrapper` は動いているラッパーの名前（動いていなければ `None`）、`loop` は止まっていないループの名前 |
| `recovery_commands` | `lane/launch.py` | 新設 | `(t: RecoveryTarget) -> tuple[list[dict], list[dict], Optional[str]]` | 打ち切りの並び・続ける並び・続けられない理由を返す |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `recovery_commands`（打ち切り） | `wrapper` がある | 先頭に `relay stop <wrapper>` |
| 同上 | `loop` がある | 次に `loop stop <loop> --by organizer --reason <理由> --now` |
| 同上 | `candidate` があり `candidate_done` が偽 | 次に `progress cancel <candidate> --reason <理由>` |
| 同上 | `candidate` がある / 無い | 最後に `lanes row reattach … --sprint <candidate> --reason <理由> --by human` / `lanes row cancel … --reason <理由> --by human` |
| 同上 | `decided` が偽 | 打ち切りの並びも空（候補を決められない行は両方のコマンドで断られるため） |
| `recovery_commands`（続ける） | `plan_done` | 空、理由「計画が終わっている」 |
| 同上 | `candidate` が無い / `decided` が偽 | 空、理由「行のスプリントが無い」/「行のスプリントを決められない」 |
| 同上 | 開発ループの行で `loop_row` が `candidate` と違う | 空、理由「ループに結び付いた行の ID が候補と違う」 |
| 同上 | ほか | `lanes row reattach …` と、`lane_stopped` なら `lanes start --resume <plan>` |

打ち切りの並びの理由の文は、既存の `STOP_REASON` に倣い定数 `RECOVERY_REASON` に置く。`--reason` の値はオーガナイザーが利用者の承認の後に差し替えてよい値で、`result.command` の `ask` に `reason` を載せて示す。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `RECOVERY_REASON` | 定数 | `lane/launch.py` | `"どのスプリントも指さない ID で残った行の復旧"` |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `recovery_commands` | すべてが動いている状態で 4 つの並び | ラッパーが動き・ループが止まり・候補が動く状態で `relay stop` の後 `progress cancel` から始まり `loop stop` を含まない。候補が終わっていれば `row reattach` だけ | 候補を決められない・計画が終わっている・ループの結び付きの食い違いで続ける並びが空 |

## 事象の決まりと行の畳み込み

満たす決定: 決定 5・決定 6

分け方の理由: `row_reattached` は状態を持つ事象にし、畳み込みの既存の経路（状態を持つ事象が `sprint_id` を写す）に乗せる。新しい分岐を足さないので、旧版の畳み込みとも同じ結果になる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `progress.json` の `events` | `contracts/workflow/progress.json` | 変更 | `{"level": "lane", "kind": "row_reattached", "actors": ["conductor"], "scope": "row", "from": ["running"], "state": "running"}` を足す | 付け直しの事象の決まり |
| `LaneRow.recovered` | `lane/types.py` | 新設（欄） | `bool = False` | 復旧の印つきの `row_ended` で終わった行か |
| `_row_from` | `lane/fold.py` | 変更 | 変えない | 状態を持つ事象の経路で、`row_ended` の payload の `recovery` を `recovered` に写す。`row_reattached` は既存の経路のまま（`started_seq`・`started_at` を変えない） |

`row_reattached` の理由の必須は、決まりの表に理由の必須の欄が無いので、`reattach_row` が書く前に確かめる（CLI の `--reason` も必須）。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_row_from` | `row_reattached` で `sprint_id` が変わり開始の番号・時刻は変わらない。復旧の印つきの `row_ended` で `recovered` が真 | 印の無い `row_ended` で偽 | 無し |
| 旧版の読み手 | 11.3.1 のタグの `fold.py` で同じ並びを畳み、新しい ID を読める（手元で確かめて PR に書く） | 無し | 無し |

## 触る場所の観測

満たす決定: 決定 7・決定 8、受け入れ条件 8（付け直した行を「読めない」としない）

分け方の理由: 復旧で中止した行の最後の観測を書く処理（`_recovered_finals`）と、読んだスプリントが終わっていれば行を閉じる照合を分ける。前者はスプリントを読まずに済ませるため、`_observed_rows` の読み取りの前に回す。後者は読み取りと同じトランザクションで書くため、`_observed_rows` の読み取りの関数の中に置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_recovered_finals` | `plan/touches.py` | 新設 | `(ctx: Cycle) -> list[model.EventDraft]` | `recovered` が真で最後の観測の無いスプリントの行に、`_unreadable_final` の下書き（理由「復旧で中止した行」）を作る |
| `_observed_rows` | `plan/touches.py` | 変更 | 変えない | `recovered` の行を読む対象から外し、`_recovered_finals` の下書きを `_record` で書く。読み取りの関数の中で、行が実行中で読んだスプリントが終わっていれば、計画の排他を取り `end_found(…, 書き手 workflow)` で閉じる |
| `_sprint` | `plan/touches.py` | 変更 | `(conn, sprint_id) -> tuple[Mapping, bool, Optional[str]]` | 全体の状態を返りに足す（照合に使う。読み取りは増えない） |

- `_observed_rows`
  - 副作用: 照合で行を閉じるとき、読み取りの接続（`_on_own_db`。`open_existing` は書ける開き方）で `row_ended` と `lane_row_ended` を書く。書いた行は、同じ周では終わった行として扱い直さず、次の周で最後の観測の対象になる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_observed_rows`（照合） | 行を閉じる書き込みの違反 | 既存の決まり | `checked_write` | その行の照合を止め、ほかの行は続ける（標準エラーへ `_tell`） | 見守りのログだけ | 次の周で打ち直す |
| `_recovered_finals` | 最後の観測の書き込みの失敗 | 計画が動いていない | `record_touches` | 既存の `_record` の扱い | 既存のとおり | 次の周で打ち直す |

照合の失敗で周全体を止めないのは、照合が観測の付け足しで、ほかの行の観測を遅らせないためである。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_recovered_finals` | 復旧で中止したスプリントの行に 1 回目で `files: null` | 開発ループの行には書かない。最後の観測が付いた行には書かない | 無し |
| `_observed_rows`（照合） | 旧版の書き手を模した並びで、行がスプリントと同じ終わり方で閉じ、書き手が `workflow`、`lane_row_ended` が書かれる | 行のスプリントを読む回数が照合の前と同じ | 違反で他の行が続く |

## 生成物とオーガナイザーの手順

満たす決定: 決定 3・決定 7、受け入れ条件 10

分け方の理由: 関数を持たない。生成物は `ndf check --write-spec` で作り直し、手で書かない。

- `commands.md`・`lanes.args.schema.json`: `row reattach` と `row cancel --by`・`lanes status --recovery` が載る
- `parallel.md`: 次を書く
  - 設計書の「誤った ID で残った行の直し方」の 7 つの手順
  - `recovery_commands` の並びの表
  - 候補が無い行を続けるときの `row add`
  - 誤って閉じたときの扱い
