# #4575 の詳細設計: 消えたレーンを `ndf lanes start` 1 つで止まった所から再開する

設計文書 [issue-4575-design.md](./issue-4575-design.md)（以下「設計書」）の構成要素と構造を、ファイルと関数の単位へ下ろした文書である。決定と受け入れ条件の番号は、設計書の「決定の記録」と [要求仕様](./issue-4575-requirements.md) の番号を指す。振る舞いの正本は設計書で、ここは「どこに何を作るか」だけを持つ。語の定義は設計書の「今の姿」にある。この文書で特に使う語を次の表に先に挙げる。「今と同じ」「今の」は、この変更の前のコードを指す。

| 語 | 意味 |
| --- | --- |
| conductor | レーンを進める AI の会話 |
| 順番表 | レーンごとの作業の一覧。作業の記録を畳むとできる |
| 席 | どの作業のための起動かを登録簿に残す値 |
| 持ち越す（`carry`） | 条件が外れるまで起動し直さず、次の読み直しで分類し直すこと |
| 消えたレーン（`lost`） | 実行中の作業を持ち、ラッパーが動いておらず、止めたまま（`stopped`）にも持ち越しにも当たらないレーン。正確な定義は設計書の用語の表にある |
| 止めたまま（`stopped`） | 中止していない計画で、指示の後に利用者が `ndf relay stop` で止めた作業。指示を済ませ、その作業の続きの起動を抑える |
| 前の起動の記録 | 判断の状態が持つ、起動済みの印・失敗の回数などの項目。設計書の用語の表にある |
| 決定 N | 設計書の「決定の記録」の決定 N。題は設計書の見出しにある |

新設する関数が 2 つ以上で、シグネチャを変える既存の関数もあるので、設計書と別のファイルにした。パスは、断りが無ければ `plugins/ndf/src/ndf/` からの相対である。

## 地図

触るファイルだけを載せる。新しいモジュールは作らない。

```text
contracts/        named_cap.py
core/             durable.py
progress/
  lane/           __init__.py  types.py  fold.py  liveness.py  launch.py
  plan/           __init__.py  cli.py  run.py  run_decide.py
domains/relay/    hub.py  registry.py  wrapper.py
domains/loop/     cli.py  control_decide.py
```

依存の向きは今と同じである。`progress` は `domains` を読まず、中継の判断は `ndf relay` の結果 JSON で受け取る。`run_decide` は時計・ファイル・耐久の層（`core/durable`）を読まない。

| パス | 役割 | クラスまたはモジュール | 関数（新設・変更） |
| --- | --- | --- | --- |
| `progress/lane/__init__.py` | 再開の指示を順番表へ書く。受取済みの印と一緒に回答を返す。番号を指定して回答を読む | モジュール | `request_recovery`・`read_answer`（新設）、`record_resumed`（変更） |
| `progress/lane/types.py`・`fold.py` | 指示の番号と時刻、印に載った回答の番号、リクエストを閉じた時刻を畳み込む | `LaneRow`・`Request` | `_row_from`・リクエストの畳み込み（変更） |
| `progress/lane/liveness.py` | 指示のあった作業を分類する。工程が動いていると分かる結果の条件を持つ | `Materials` | `classify`・`working_result`（新設）、`sprint_wait`（条件を `working_result` に置き換える） |
| `progress/lane/launch.py` | 引き継ぎを持つ続きの入力と、席が無い断りの読み分け。選んだ導入先の使い回し | モジュール | `takeover_command`（新設）、`resume_commands`・`goal_prompt`・`read_spawn`・`replace`・`_spawn_argv`（変更） |
| `progress/plan/run_decide.py` | 指示の扱いと起動の候補 | `Launch`・`Observe`・`Snapshot`・`RunState` | `_settle`・`with_recovery`・`_stalls`（新設）、`_candidates`・`_after_launch`・`_after_withdraw`・`_notice_stalls`・`_stall_report`・`_reportable`・`_withdrawable`・`_observe`・`decide`（変更） |
| `progress/plan/run.py` | 分類の材料の読み取りと起動し直し | `Recovered` | `_targets`・`_recovering`・`_observed_state`・`_sprint_state`・`_log_recovery`・`_log_wait`（新設）、`snapshot_of`・`observe`・`_perform`・`first_input`・`launch_lane`・`advance`・`detach`（変更） |
| `progress/plan/__init__.py` | 実行中の計画の開始 | モジュール | `start_plan`（変更） |
| `progress/plan/cli.py` | `start` と `run`、`row resumed`・`row answer` | モジュール | `_row_answer`（新設）、`_cmd_create`・`_dispatch`・`_detach_run`・`_cmd_run`・`_row_resumed`・`parser`、`STOPPABLE`・`_STOPPED`（変更） |
| `core/durable.py` | DBOS の起動の前の処理 | モジュール | `session`（変更） |
| `contracts/named_cap.py` | 断りの項目の語 | モジュール | 定数 `NO_SEAT`（新設） |
| `domains/relay/hub.py` | 席が無い断り、要求を列に残して記録を待つ混在の判定、前の起動の状態ファイルの削除、止めた時刻の記録 | モジュール | `_seated_ok`・`spawn`・`restart`・`_launch`・`stop`・`handle`・`drain`・`listing`（変更） |
| `domains/relay/registry.py` | バージョンの記録の読み直しと、記録の無いラッパーの抽出 | モジュール | `settled`・`unrecorded`（新設） |
| `domains/relay/wrapper.py` | ロックの直後に状態を書く | `Wrapper` | `run`（変更） |
| `domains/loop/control_decide.py`・`cli.py` | キーの引き継ぎ | モジュール | `start`・`_add_writes`（変更） |

### コード以外で触るファイル

コード以外で触るファイルは次のとおりである（`plugins/ndf/` からの相対）。

| パス | 変える中身 |
| --- | --- |
| `contracts/workflow/progress.json` | 事象 `{"level": "lane", "kind": "row_recovery_requested", "actors": ["organizer", "workflow"], "scope": "row", "from": ["running"]}` |
| `contracts/limits/relay.version-wait.json`（新設） | `seconds` 5・`interval` 0.1 |
| `contracts/schemas/io/` の `lanes.result`・`relay.result` | 手で直す（`run_pid` に null、`row resumed` と `row answer` の `answered_seq`・`answer`、`refusal` に `no-seat`、`ls` の行に `stopped_at`） |
| `contracts/schemas/io/` の `*.args`、`docs/contracts/` | `ndf check --write-spec` で生成し直す（`lanes run --instructed`、`lanes row answer --seq`、`loop start --takeover`） |
| `skills/development-workflow/references/parallel.md` | 再開の手順と `start` の記述 |
| `docs/glossary/` と `docs/glossary.md`（リポジトリの根から） | 「消えたレーン」「再開の指示」（設計の段階で追加済み） |

## 順番表の指示（`progress/lane`）

満たす決定: 決定 1、受け入れ条件 10、不変条件 I1

### 関数の仕様

| 関数 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `request_recovery` | 新設 | `request_recovery(conn, plan_id: str, actor: str) -> list[str]` | 実行中の作業すべてへ指示を書き、スプリントの ID の並びを返す |
| `_row_from` | 変更 | 同じ | `row_recovery_requested` の事象の番号と時刻を `LaneRow.recovery_seq`（既定 0）・`LaneRow.recovery_at`（既定 None）に持つ。`row_resumed` の payload の `answered_seq` を `LaneRow.resumed_answer_seq`（既定 0）に持つ。payload に無い前の事象は、畳んだ時点の `answered_seq` を使う |
| リクエストの畳み込み | 変更 | 同じ | `request_closed` の事象の時刻を `Request.closed_at`（既定 None）に持つ |
| `record_resumed` | 変更 | `record_resumed(conn, sprint_id, actor) -> Optional[tuple[int, int, str]]` | 下の順番で、回答の番号を payload に載せた `row_resumed` を書き、回答の番号・本文と、書いた印の番号を返す。`plan/cli.py` の `_row_resumed` は結果に `answered_seq`・`answer` を足す |
| `read_answer` | 新設 | `read_answer(conn, sprint_id, seq: int) -> Optional[tuple[int, str]]` | その作業のレーンの事象から、番号が `seq` の `row_answered` を探し、番号と本文を返す。無ければ None。何も書かず、排他も取らない。`plan/cli.py` の `_row_answer` が `ndf lanes row answer <ID> --seq <番号>` で呼び、None なら断る |

- `request_recovery`
  - 事前条件: 呼び手のトランザクションの中。計画の状態は呼び手が確かめる
  - 事後条件: 中止した計画でも書く。未着手と終わった作業には書かない
  - 順番: 先に `lock_plan` を取る。その後に `read_view` で計画とレーンの順番表を読み、実行中の作業を選んで追記する。ここまでを同じトランザクションで行う。呼び手が排他の前に読んだ `PlanView` や順番表は受け取らない。`lock_plan` は排他を取るだけで、排他の前に読んだ内容を更新しない。排他の前に読んだ内容は古い恐れがある。排他の前と後の間に作業が切り替わると、終わった作業へ指示を書いたり、いま動いている作業へ書き漏らしたりする。そのため、排他を先に取り、排他の後に読み直す
  - 副作用: レーンのステートマシンへの追記。書き込み元は、`start` が `organizer`、`run` が `workflow`
- `record_resumed`
  - 順番: `sprint_row` で作業の計画とレーンを探し、`lock_plan` を取る。その後に `read_view` でその作業を読み直し、最新の `row_answered` の番号と本文を読む。payload に `{"answered_seq": <その番号>}` を持つ `row_resumed` を `checked_write` で書く。ここまでを同じトランザクションで行う。`checked_write` も `lock_plan` を取るが、同じトランザクションでは重ねて取れる（`pg_advisory_xact_lock`）
  - 排他を先に取る理由: 今の `_mark` は排他の前に `sprint_row` で作業を読む。回答の読み取りを排他の前に置くと、PostgreSQL では読んだ後に別の回答が追記され、CLI は先の回答を返しながら、後の回答より後に `row_resumed` を書く。その作業は後の回答を受け取らないまま受取済みになる。排他の中で読めば、`record_answer` も `checked_write` で同じ排他を取るので、読んでから書くまでの間に回答は載らない
  - 事後条件: 書いた印の後に載った回答は、`answered_seq` が印より後になるので、作業は回答の後の続きを待つ状態に戻る

### 異常系の処理

| 関数 | 失敗 | 扱い | 利用者に見える出力 | 再実行 |
| --- | --- | --- | --- | --- |
| `request_recovery` | 同時の書き込みがぶつかる（`store.Conflict`） | 呼び出し元（`start` の `_dispatch`、`run` の `before`）が、`command.retrying_transaction` と同じ回数まで、トランザクション全体（`start` は `plan_started` と指示）を打ち直す。尽きたら例外を上げる。今の `plan/cli.py` の `STOPPABLE` は `store.Conflict` を持たないので、`STOPPABLE` と `_STOPPED` に足す | `start` と `run` が止まった結果（`refused`） | 打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 結果 |
| --- | --- | --- |
| `request_recovery` | `cancel_pending`・`checked_write` | `cancel_pending` と同じく `lock_plan` の後にレーンを読んで書く（引数は `PlanView` でなく計画の ID にする）。指示は組み換えでないので `checked_write` を通さない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `request_recovery` | 実行中の 3 レーンに 1 件ずつ | 中止した計画・実行中が無い | 未着手へ直に書くと事象の表の検査が断る。1 回ぶつかれば打ち直して書け、ぶつかり続ければ `start` が止まった結果の JSON を返す（追記を差し替える） |
| `_row_from` | 指示の番号と時刻 | 2 回目の指示は後の番号 | 知らない種類は読み飛ばす |
| `record_resumed` | 最新の回答の番号と本文を返し、印の payload に同じ番号を載せる | 回答が 2 件あれば後の回答を返す。排他の取得と回答の読み取りの順を記録する差し替えで、排他が先であることを確かめる | レーンの外は None（今と同じ） |
| `read_answer` | 番号を指定した回答の本文を返す | 印を書いた後も同じ本文を返す。事象を書かない | 無い番号・レーンの外は None |

## 分類（`progress/lane/liveness`）

満たす決定: 決定 3、受け入れ条件 7・9・11・12

### 関数の仕様

| 関数 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `classify` | 新設 | `classify(m: Materials) -> str` | 設計書の分類の表の順 1〜6 を当て（順 3 は `m.stopped` かつ中止でない、順 4 は `asking`）、`done`（済ませる）・`stopped`（止めたまま）・`carry`（持ち越す）・`lost`（消えた）を返す。順 1〜4 で決まれば `m.sprint` を呼ばない |
| `working_result` | 新設 | `working_result(out: Mapping[str, Any]) -> bool` | `ndf progress wait` の結果が停止で、停止理由が `wait_timeout` なら真（工程の処理が動いている）。この条件はここだけに書く |
| `sprint_wait` | 変更 | 同じ | 工程が動いているかの判定を `working_result` に置き換える。返す値は変えない |

`Materials` は `NamedTuple` で、項目は次のとおりである。

| 項目 | 中身 |
| --- | --- |
| `listed` | ラッパーの一覧を読めたか |
| `running` | 期待する名前のラッパーが動いているか |
| `cancelled` | 計画が中止か |
| `awaiting` | 回答の後の続きを待つ作業か（`LaneRow.awaiting_next`） |
| `stopped` | 指示の時刻（`LaneRow.recovery_at`）より後に、利用者の `ndf relay stop` でそのレーンのラッパーを止めたか（`ndf relay ls` の行の `stopped_at` と比べる。行が無いか `stopped_at` が無ければ偽） |
| `asking` | そのレーンの、種類が `lane_question` か `lane-release` のリクエストが開いているか。または、その作業（本文の `sprint_state` が子の ID）の `lane-release` のリクエストがまとめたリリースの回答（`release`）付きで閉じていて、その `closed_at` より後の回答（`LaneRow.answered_at`）が無いか |
| `sprint` | 順 5 の値を返す引数なしの関数（`Callable[[], str]`）。値は `unknown`（記録を読めない）・`working`（工程の処理が動いている）・`idle`（ほか）。呼ばれると、`_observed_state` で分かればその値、分からなければ `_sprint_state` の値を返す（設計書の分類の順 5） |

`judge`・`judge_lanes` は変えない。ほかの停止の扱いは、`sprint_wait`（生死の判定）と `_observed_state`（分類）がそれぞれ決める。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `classify` | 表の 6 行 | 中止した計画と回答の後の作業は順 4 を飛ばす。中止した計画の `working` は `lost`、中止していない計画の `working` は `carry`。中止していない計画で `m.stopped` が真なら `stopped`。中止した計画では `m.stopped` が真でも順 3 を当てず、`lost` になる。順 1〜4 で決まる材料では `sprint` を呼ばない | 一覧もスプリントも読めない。中止した計画でも `unknown` は `carry` |
| `working_result`・`sprint_wait` | `wait_timeout` の停止は真で、`sprint_wait` は `working` | ほかの停止と成功は偽 | 結果が無ければ `sprint_wait` は今と同じ `unknown` |

## 起動の呼び出し（`progress/lane/launch`）

満たす決定: 決定 4・6・8、受け入れ条件 2・13

### 関数の仕様

| 関数 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `takeover_command` | 新設 | `takeover_command(sprint_id: str, loop: str) -> dict` | `loop start <レーン> --row <ID> --session <S> --takeover`。`<ID>` は `sprint_id`（`ndf progress new` が返す、作業ごとのステートマシンの子の ID）。`<S>` は、起動された conductor が自分のセッションの ID で埋める |
| `resume_commands` | 変更 | `resume_commands(sprint_id, loop=None, takeover: bool = False) -> list[dict]` | `takeover` かつ開発ループなら、引き継ぎを `row resumed` より前に置く |
| `goal_prompt` | 変更 | `goal_prompt(plan, lane, sprint_id, loop=None, takeover: bool = False, answered: int = 0) -> str` | `takeover` かつ開発ループなら、引き継ぎを並びの先頭に置く。`answered` が 0 より大きければ、`ndf progress next`（開発ループは `ndf loop get`）の前に `ndf lanes row answer <ID> --seq <answered>` を置き、読んだ回答が進行の記録にまだ反映されていなければその質問への回答として扱うよう書く。`first_input` が `row.resumed_answer_seq` を渡す |
| `read_spawn` | 変更 | 同じ | 断りの項目 `no-seat` があれば、結果に `no_seat: True` を足す |
| `replace`・`_spawn_argv` | 変更 | `replace(repo, plan, lane, cwd, first, seat, entry: Optional[Path] = None)` | `entry` が渡されればその `bin/ndf` で起動し、`installed_entry` を呼ばない。`launch_lane` は同じステップの最初の `replace` の前に `installed_entry` を 1 回呼び、席なしの打ち直しにも同じ値を渡す |
| 回答の後の入力の文（`prompt` に渡す並びの説明） | 変更 | 同じ | `row resumed` の結果の `answer` を、その質問への回答として扱ってから続けるよう書く |

### 異常系の処理

起動を打てない・結果を読めない場合は、今と同じに起動の失敗に数える。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 結果 |
| --- | --- | --- |
| `takeover_command` | `loop_commands` | `loop_commands` は作業を始めるコマンドの並びを作り、`--takeover` を持たないので、別の関数にする。`result.command` を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `resume_commands`・`goal_prompt` | 開発ループは引き継ぎが先頭。`answered` があれば `row answer` が `progress next` の前にある | スプリントは `takeover` でも足さない。`answered` が 0 なら `row answer` を足さない。中止の並びは変わらない | — |
| `read_spawn` | `no-seat` と `max-named` を読み分ける | 項目の無い断り | 結果 JSON なし |
| `replace` | 渡した `entry` で起動し、`installed_entry` を呼ばない（差し替えで数える） | `entry` が None なら今と同じに選ぶ | — |

## 判断（`progress/plan/run_decide`）

満たす決定: 決定 3・4、受け入れ条件 3・6・7・8・12

### 型の変更

どの新しい項目も既定値を持ち、前のバージョンの記録の辞書から作れる。

| 型 | 足す項目（既定値） | 中身 |
| --- | --- | --- |
| `Observe` | `settled: tuple[str, ...] = ()` | 済んだ指示の `<ID>:<番号>`。読み直しはこれらを分類しない。形は、今の `spent`（読み直しの引数。起動し直しを済ませた作業を `<ID>:<番号>` の文字列で持つ並び）と同じである |
| `Snapshot` | `works`・`failed_requests`（空の並び）。今ある項目の `state` と `wakeable` は、`with_recovery` が判定の後の読みの値に置き換える | 指示のある実行中の作業。1 件は `{lane, row, sid, seq, awaiting, answered_seq, kind}`。`lane` はレーン名、`row` は作業のキー、`sid` は子の ID、`seq` は指示の番号（どれも設計書の「今の姿」にある）、`answered_seq` は最新の回答の番号、`kind` は分類の結果。どれも `_recovering` の 1 回の読みから作る。`failed_requests` は、開いている「起動に失敗した」のリクエストの（リクエストのキー, レーン, 起動のキー）の並びで、`snapshot_of` が今の `reported` と同じ読みから作る。`RunState.reported` は記録を忘れるときに消えるが、こちらは開いているリクエストそのものなので、取り下げの対象はこちらから選ぶ |
| `Launch` | `recovery: bool = False`・`unseated: bool = False` | `recovery` は指示による起動し直し。`goal` を持つ場合のキーは `recover:<ID>`、ほかのキーは今と同じ。`unseated` が真なら、打ち直しを起動の許可（レーン数の上限の判定）から始める |
| `RunState` | `handled`・`forgotten`・`halted`・`unseated`・`resolved`（空） | `handled`・`forgotten`・`halted` は、済んだ指示、前の記録を忘れた指示、止めたままの指示の `<ID>:<番号>`。`unseated` は、席が無く、レーン数の上限を待っている起動の一覧で、要素は（起動のキー, 待ちの理由, 稼働中の数, 上限）である。`resolved` は、続きの起動に成功したので閉じる「起動に失敗した」のリクエストの（リクエストのキー, 起動のキー）である |

### 関数の仕様

| 関数 | 種類 | 責務 |
| --- | --- | --- |
| `with_recovery` | 新設 | `with_recovery(snap, rec: Recovered) -> dict`。スナップショットに `rec.works` を載せる。`rec.ended` の子の ID の項目を `answered`・`relaunch`・`running` から除く。`answered` は `rec.answered` の子の ID の項目を差し替え（None なら除き）、まだ無い項目は足す。差し替えた後の `answered` は、`rec.lanes` のレーンの順に並べ直す。今の `_launches` は、各並びを計画のレーンの順のまま候補にするので、末尾に足すと回答の後の起動の順が変わるためである。1 レーンが持つ実行中の作業は 1 つなので、レーンの順で並びが決まる。`snap.state`（計画の状態）を `rec.state` に、`snap.wakeable`（起動できる未着手の作業）を `rec.wakeable` に置き換える。分類と候補の選択が同じ計画の状態を使うためである。`wakeable` を判定の前の読みのまま残すと、判定の間に `ndf lanes stop` で区切り停止した計画でも、今の `_candidates` が未着手の作業を候補にする。ほかの項目は変えない |
| `_settle` | 新設 | 読み直しの直後に呼ぶ。`kind` が `done` の指示を `handled` に足す。`stopped` の指示は `handled` と `halted` に足す。`lost` で `forgotten` に無い指示は、下の記録を忘れて `forgotten` に足す。分類した指示と同じ子の ID で番号が違う `halted` の要素は外す（止めた後に新しい指示が書かれた）。計画が中止か、子の ID が `snap.running` に無い `halted` の要素も外す |
| `_candidates` | 変更 | 指示があって済んでいない作業は、今ある 3 つの起動の候補（回答の後・目標の再設定・中止）を除く。`halted` に子の ID がある作業も、回答の後と目標の再設定の候補を除き、起動し直しの候補を作らない（中止した計画では `_settle` が `halted` を空にしているので、中止の候補は残る）。`lost` の作業には、起動し直しの候補を 1 つ足す。キーが `unseated` にある候補は、`Launch.unseated` を真にする |
| `_after_launch` | 変更 | `recovery` の起動が成功したら、その指示を `handled` に足す。結果が `no_seat` と `waiting` の両方を持てば、キーと待ちの理由を `unseated` に置く（`waiting` で戻る今の早い return より前）。ほかの結果では、そのキーを `unseated` から外す。待ちに入った結果の `waiting` は、起動の許可が判定に使った稼働中の数と上限を持つので、待ちの理由と一緒に `unseated` に残す。続きの起動（`cancel:<ID>`・`next:<ID>:`・`goal:<ID>`・`recover:<ID>`）が成功したら、`snap.failed_requests` のうち、起動のキーが同じ子の ID の続きの起動である要素の（リクエストのキー, 起動のキー）を `resolved` に足す。`RunState.reported` からは選ばない。`_settle` が消えた作業の記録を忘れるとき、同じ作業のキーを `reported` から先に消すためである。別の子の ID の要素は足さない |
| `_withdrawable` | 変更 | 引数を `(state, snap)` にする。止まりの取り下げは、`snap.stalls` の代わりに `_stalls(state)` の一覧で、止まりが消えたかを判定する。加えて、`resolved` にあり、まだ `snap.failed_requests` に残るリクエストへ `Withdraw` を返す。質問とリリース承認のリクエストは対象にしない。`_reopen_closed` は `resolved` の起動のキーを、オーガナイザーが閉じたものとして扱わない |
| `_after_withdraw` | 変更 | 今の `stall_requests` に加え、閉じたリクエストを `snap.failed_requests` からも除き、`resolved` から外す。閉じた結果を受けた時点でスナップショットに反映するので、次の判断で同じリクエストへの取り下げを選ばず、読み直しも挟まない |
| `_stalls` | 新設 | `_stalls(state) -> list[Stall]`。`snap.stalls`（生死の判定の止まり）に、上限待ちの止まりを足した一覧を返す。上限待ちの止まりは、`unseated` のキーのうち `recover:`・`goal:`・`next:` のもので、`snap.stalls` に同じレーンと作業の止まりが無いものから作る。知らせのキーは起動のキーから作り、生死の判定の止まりのキーと重ならない。`_notice_stalls` と `_withdrawable` がこの関数を使う。止まりを知らせる判定と閉じる判定を同じ一覧で行い、上限待ちが続く間に知らせを閉じないためである |
| `_notice_stalls` | 変更 | 止まりの一覧を `_stalls(state)` から取る。起動し直しの候補を実行できるレーンは、止まりを知らせない（今の `relaunching` に足す）。ただし、候補（`recover:`・`goal:`・`next:`）のキーが `unseated` にあれば `relaunching` に入れず、知らせる（`next:` を待つレーンは生死の判定では止まりにならないので、`_stalls` が足した上限待ちの止まりで知らせる）。中止した計画ではリクエストを書かないので、`run.log` への 1 行は起動のステップが書く（下の `launch_lane` の手順 4e）。`CONTINUE_PREFIXES` に `recover:` を足し、起動し直した直後の読み直しでも知らせない |
| `_stall_report` | 変更 | そのレーンと作業の起動のキーが `unseated` にあれば、「最後の結果」に待ちの理由と、起動の許可が数えた稼働中の数と上限を載せる |
| `_reportable` | 変更 | 区切りで止めた計画では、今の止まりに加え、`forgotten` に指示を持つ作業の続きの起動（`recover:`・`next:`・`cancel:`・`goal:`）の `launch_failed` も返す。前のバージョンの記録は `forgotten` が空なので、操作の列は変わらない |
| `_observe` | 変更 | `handled` を `Observe.settled` に載せる |
| `decide` | 変更 | 読み直しの結果で、`_reopen_closed` の後に `_settle` を呼ぶ |

忘れるとは、判断の状態（`RunState`）の該当の項目から、そのキーの値を取り除くことである。取り除く項目は次の 3 つである。`history` は変えない（目標の再設定の起動の回数の元である）。

- `unseated` のうち、その作業のキーのもの
- `launched`（起動済みの印）・`waits`（起動の期限の数え）・`tried`（今の読み直しで打ったか）・`failed`（起動の失敗の回数）・`final`（失敗が尽きた印）・`attempts`（打った回数）・`unreported`・`reported`（起動の失敗の知らせの済み・未）のうち、キーが `cancel:<ID>`・`next:<ID>:`・`goal:<ID>`・`recover:<ID>` のもの
- `noticed`（知らせた止まりの印）のうち、そのレーンと作業の止まりのキー

起動し直しの候補は次のとおりである。`_candidates` が除くのは起動の候補だけで、起動の期限の数え方（`_tick_waits`）は今と同じである。起動し直しの候補にも、今の `_skip`（起動済み・今の読み直しで打った・失敗の回数が尽きた）を当てる。

| 条件 | 候補 |
| --- | --- |
| 中止した計画 | `Launch(cancel=ID, recovery=True)` |
| 回答の後の続きを待つ作業 | `Launch(resume=ID, seq=回答の番号, recovery=True)`。回答の番号は `works` の `answered_seq` を使う。`done` の作業の通常の回答の後の起動が読む `Snapshot.answered` も、`_recovering` が同じ読みの値に作り直してある |
| ほか | `Launch(goal=ID, recovery=True)`。目標の再設定の起動にあるアカウントの確認と回数の上限は当てない |

**前のバージョンの記録の再生**: NDF の更新の前に始まった耐久ワークフローの記録を、更新後のコードで再生する場面である。DBOS が記録と照らすのはステップの順番と関数名で、引数は照らさない。前のバージョンのスナップショットは `works` が空なので、新しい分岐はどれも通らず、前と同じ操作の列になる。だから再生が食い違わない。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `with_recovery` | `works` が載り、回答の項目が差し替わる | 3 レーンで、先頭のレーンの回答の差し替えと、中のレーンに新しく載った回答の挿入の後も、`answered` がレーンの順に並ぶ。None の子の ID の項目は除かれ、対象でない子の ID の項目は残る。`ended` の作業は `answered`・`relaunch`・`running` のどれにも残らず、回答待ちでない作業が判定の間に終わっても、目標の再設定と中止の起動の候補が出ない | 空の `Recovered` ではスナップショットが変わらない |
| `with_recovery`（区切り停止） | — | 判定の前の読みが実行中で、判定の後の読みが区切り停止なら、`wakeable` が空になり、未着手の作業の候補が出ない | — |
| `_settle`・`_candidates` | 3 種類の起動し直し。消えた作業の前の記録を 1 回だけ忘れる | 同じ指示の 2 回目の「消えた」では忘れない。最初が持ち越しで後から消えた指示は、消えた読み直しで忘れる。持ち越しの間は候補が無い。1 作業の候補は 1 つ。中止した計画の `done` は、中止させる起動の回数を増やさない。`stopped` の作業は、未処理の回答があっても、次の読み直しでも回答の後の起動の候補が出ない。新しい指示が書かれるか、計画が中止になるか、作業が終われば `halted` から外れる | `works` が空なら状態も候補も変わらない |
| `_after_launch`・`_withdrawable`・`_after_withdraw` | 成功で指示が済み、再び消えても同じ指示では起動しない。前に起動に失敗して記録を忘れた作業の起動し直しが成功すると、その作業の「起動に失敗した」のリクエストが閉じる | 別の作業の「起動に失敗した」と、質問・リリース承認のリクエストは閉じない。自動で閉じた分は打ち直しに戻らない。閉じた結果を受けた後、同じリクエストへの取り下げを選ばず、読み直しを挟まない。起動の待ちと失敗は指示を残す。失敗の回数が尽きた後、「起動に失敗した」のリクエストを閉じれば打ち直す。`no_seat` の上限待ちの次の候補は `unseated` が真で、成功か失敗の後は偽に戻る | — |
| `_stalls`・`_notice_stalls`・`_stall_report`・`_reportable` | 起動し直す予定のレーンは知らせない | 尽きたレーンは知らせる。席が無く上限を待つレーンは、`next:` の起動を待つレーンも含め、理由と稼働中の数と上限を載せて知らせる。`next:` の上限待ちが続く読み直しでは、その知らせを取り下げない。区切り停止でも指示を受けた作業の `launch_failed` を返し、指示の無い作業の分は今と同じに返さない | — |
| `decide` | 前の形のスナップショットの列から同じ操作の列 | 中止の起動し直しの失敗の回数がすべて尽きれば `cancel_failed`（今と同じ） | — |

## 耐久ワークフローと起動し直し（`progress/plan/run`）

満たす決定: 決定 5・6・8、受け入れ条件 1・2・7・11・13、非機能の運用・保守性

### 関数の仕様

| 関数 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `_observed_state` | 新設 | `_observed_state(out: Mapping[str, Any] \| None) -> str \| None` | 生死の判定が受けた `ndf progress wait` の結果から、`liveness.working_result` が真なら `working`、成功か承認ゲートの回答待ちなら `idle` を返す。ほかは None。`liveness.sprint_wait` はほかの停止も `idle` にするので、そのままは使わない |
| `_sprint_state` | 新設 | `_sprint_state(spec, sid: str) -> str` | `_observed_state` で分からない作業だけに呼ぶ。保存先を開き、`ndf.progress.run.read` でスプリントの記録を読み、`is_live` で工程の処理を確かめる。開けないか読めなければ `unknown`、動いていれば `working`、ほかは `idle`。`ndf progress wait` を打たず、回答の取り込みも GitHub の読み取りもしない |
| `_targets` | 新設 | `_targets(view, rows, settled: Sequence[str]) -> tuple[str, ...]` | 判定の前の読みから、指示があり、その指示（`<ID>:<番号>`）が `settled` に無い実行中の作業の子の ID を返す。`observe` が接続を閉じる前に呼ぶ |
| `_recovering` | 新設 | `_recovering(spec, found, settled, targets: Sequence[str], observed: Mapping[str, Mapping[str, Any] \| None]) -> Recovered` | 生死の判定（`_judge`）の後に、`lane.read_view` を 1 つのトランザクションで 1 回呼び、計画（リクエストを含む）とレーンの順番表を読み直す。判定の前の `view`・`rows` は受け取らず、判定の前の対象は `targets` で受け取る。この読みで指示があり `settled` に無い実行中の作業ごとに材料を組み、`classify` の結果を `Recovered.works` にする。`Recovered.answered` は、`targets` とこの読みの対象の和の子の ID ごとに、この読みの回答の項目（レーン・作業のキー・子の ID・回答の番号）を持つ。この読みで実行中でないか、回答の後の続きを待たない作業は None にする。`targets` のうちこの読みで実行中でない作業は `Recovered.ended` にも入れ、この読みの計画のレーンの順を `Recovered.lanes`、計画の状態を `Recovered.state`、`lane.wakeable_lanes` で作った起動できる未着手の作業を `Recovered.wakeable` にする。材料の `listed`・`running`・`stopped` は、`found`（生死の判定と同じ `probes` の口）の `wrappers()` を明示して呼んで得る。`wrappers()` は 1 回の読み直しの中で結果を覚える（`functools.cache`）ので、生死の判定が一覧を読んでいればその結果を使い、読んでいなければここで 1 回だけ `ndf relay ls` を打つ。生死の判定は、全レーンが回答の後の続きを待つときは一覧を読まず、中止した計画では判定そのものを省くので、判定が読んだかに頼ると、一度も一覧を確かめないまま持ち越し続ける。`wrappers()` が None を返したときだけ、一覧を読めない（順 1）とする。`stopped` には一覧の行の `stopped_at` を使う。`observed` は、同じ読み直しの生死の判定が受けた結果（子の ID → 結果）である。中止した計画でも行う |
| `snapshot_of`・`observe` | 変更 | `observe(spec, spent=(), settled=())`、`snapshot_of(view, rows, found=None, moved=None, spent=(), record: Optional[dict] = None)` | `observe` は、判定の前の読みで `_targets` を呼んでから接続を閉じる。`snapshot_of` は、`record` が渡されれば、生死の判定へ渡す `Probes.sprint` を、受けた結果を `record` に残す形で包む。`observe` は、`targets` が空でなければ、`snapshot_of` の後に `_recovering` を呼び（`snapshot_of` に渡したのと同じ `probes` の口を `found` に、`record` を引数 `observed` に渡す）、`run_decide.with_recovery` で結果をスナップショットに載せる。`targets` が空なら `_recovering` を呼ばず、スナップショットは今と同じになる。`record` は 1 回の読み直しの中だけで使う |
| `first_input` | 変更 | 同じ | 開発ループで、`act.recovery` か、`act.resume` かつ `row.recovery_seq` が 0 より大きいときに `takeover` を渡す。目標を設定して続ける入力（`recover:`・`goal:`）では、`goal_prompt` に `answered=row.resumed_answer_seq` を渡す。中止の並びは変えない |
| `launch_lane` | 変更 | 同じ | 下の手順 |
| `_log_recovery` | 新設 | `_log_recovery(spec, lane, name, work: str, reason: str) -> None` | `record_dir(cwd, plan) / RUN_LOG` へ、設計書の「非機能の実現方式」の形の 1 行を足す |
| `_log_wait` | 新設 | `_log_wait(spec, lane, name, key: str, waiting: Mapping[str, Any]) -> None` | 同じ `run.log` へ、上限で起動を待つことを 1 行足す（レーン・ラッパーの名前・起動のキー・待ちの理由・起動の許可が数えた稼働中の数と上限） |
| `_perform` | 変更 | 同じ | 読み直しの操作（`Observe`）を `observe(spec, list(act.spent), list(act.settled))` で呼ぶ。今は `observe(spec, list(act.spent))` なので、変えないと `settled` が監視の経路に届かず、済んだ指示を持つ作業が残る計画で、読み直しのたびに判定の後の読み（計画と全レーンの DB の読み取り 1 回）が足される |
| `advance` | 変更 | `advance(where, plan, pol, before=None) -> dict` | `before` を `durable.session` へ渡す |
| `detach` | 変更 | `detach(plan, cwd, extra: Sequence[str] = ()) -> int` | 引数を足して切り離す |

`Recovered` は `NamedTuple` で、項目は次の 6 つである。

| 項目 | 中身 |
| --- | --- |
| `works: list[dict]` | `Snapshot.works` の並び |
| `answered: dict[str, Optional[tuple]]` | 子の ID → 判定の後の読みの回答の項目。回答の後の続きを待たない作業は None |
| `ended: tuple[str, ...]` | `targets` のうち、判定の後の読みで実行中でなくなった作業の子の ID |
| `lanes: tuple[str, ...]` | 判定の後の読みの、計画のレーンの順 |
| `state: str` | 判定の後の読みの、計画の状態。`with_recovery` が `Snapshot.state` をこの値に置き換える |
| `wakeable: list[tuple[str, str]]` | 判定の後の読みの、起動できる未着手の作業の（レーン, 作業のキー）。計画が実行中でなければ空。`with_recovery` が `Snapshot.wakeable` をこの値に置き換える |

### 判定の前と後の読みの照合

1 回の読み直しは、次の順に進む。照合の対象は、判定の前の読みで分かる対象と、判定の後の読みで分かる対象の和である。どちらか片方だけでは、判定の間に終わった作業か、判定の間に回答が載った作業を取り違える。

| 順 | 関数 | すること |
| --- | --- | --- |
| 1 | `observe` | 計画とレーンの順番表を読み（判定の前の読み）、`_targets` で対象の子の ID を取り、接続を閉じる |
| 2 | `snapshot_of` | 今と同じにスナップショットを作る。`answered` は判定の前の読みから作る。生死の判定が受けた `ndf progress wait` の結果を `record` に残す |
| 3 | `_recovering` | 順 1 の対象が空でなければ呼ぶ。判定の後の読みで分類し、`Recovered` を返す |
| 4 | `run_decide.with_recovery` | スナップショットに `works` を載せる。判定の間に終わった作業（`Recovered.ended`）を、回答の後・目標の再設定・中止の起動の元になる 3 つの並び（`answered`・`relaunch`・`running`）から除く。`answered` の項目を差し替え、計画のレーンの順に並べ直す |

判定の前の読みに対象が無ければ、順 3・4 を行わない。このとき、判定の間に `start` が初めての指示を書いても、その指示は次の読み直しで扱う。この読み直しの起動の候補は、今と同じに判定の前の読みから作る。指示の無い作業が判定の間に終わり、判定の前の読みの回答が残るのは今のバージョンと同じ振る舞いで、この設計は変えない。読み直しのたびに判定の後の読みを足さないのは、指示の無い計画で、DB の読み取りを毎回 1 回増やさないためである。

### 処理の手順

`launch_lane` は、今の手順に次を足す。

| 順 | 条件 | 扱い |
| --- | --- | --- |
| 0 | `act.recovery` で中止させる起動でなく、最初の入力を作るために読んだ `view.state` が中止 | 打たず、起動の待ち（理由「計画が中止になった」）を返す。失敗に数えず、`_after_launch` は指示を済みにしない。次の読み直しで中止させる起動の候補が出る。読み取りは今のステップのものを使い、増やさない |
| 0b | 作業を始める起動（`resume`・`goal`・`cancel`・`halt` を持たない）で、同じ `view.state` が実行中でない | 打たず、起動の待ち（理由「計画が実行中でない」）を返す。失敗に数えない。行の開始を断られる前に conductor が新しいスプリントの記録を作るのを防ぐ。読み取りは増やさない |
| 1 | `act.recovery` で `act.unseated` が偽。打つ直前にラッパーの一覧を読み直せない | 打たず、`ok: False`（起動の失敗に数える） |
| 2 | `act.recovery` で `act.unseated` が偽。期待する名前のラッパーが動いている | 打たず、`ok: True`。`run.log` に書かない |
| 2b | `act.recovery` で `act.unseated` が偽。`view.state` が中止でなく、1 で読んだ一覧のそのラッパーの行の `stopped_at` が、同じステップで読んだ作業の `recovery_at` より後 | 打たず、起動の待ち（理由「利用者が止めた」）を返す。失敗に数えず、指示を済みにしない。次の読み直しの分類が順 3 で `stopped` にする |
| 3 | 続きの起動で、`act.unseated` が偽 | 今と同じに席を指定して打つ（`--seated`） |
| 4 | 3 の返りが `no_seat` か、続きの起動で `act.unseated` が真 | 次の 4a〜4e の順に扱う |
| 4a | 起動の許可 | `machine.admitted`（レーン数の上限の判定）を通し、`--seat <席>` は付けたまま `--seated` を外して打つ。上限なら起動の待ちで、結果に `no_seat: True` を載せる。`act.unseated` が真なら、`ndf relay spawn` を打つのは許可が通ったときだけである。打ち直しの `launch.replace` には、3 で選んだ導入先（`entry`）を渡し、選び直さない |
| 4b | 一覧の読み方（`act.recovery` のとき） | 置き換えの起動の前に、`machine.admitted` が引数の `listed` で読んだ一覧を使い、1・2・2b と同じに確かめる。`listed` に渡す関数が読んだ値を覚え、`go` が使う。`act.unseated` が真の起動し直しの確かめはこれだけで、別に一覧を読まない |
| 4c | 一覧を読めなかったとき | `listed` が一覧を読めず、`go` が呼ばれれば、打たず `ok: False`（失敗に数える）にする |
| 4d | 自分の計画だけで上限に当たるとき | `machine.admitted` が `go` を呼ばず `waiting`（理由 `OBSERVE`）を返した場合は、その待ちをそのまま返し、失敗に数えない（設計書の「起動の直前の確かめ」） |
| 4e | 上限で待ちになり、`act.unseated` が偽（待ちに入った最初のステップ）で、`view.state` が中止 | `_log_wait` を呼ぶ。中止した計画にはリクエストを書けないため、待ちに入ったことを `run.log` で伝える。`act.unseated` が真の後のステップでは書かない |
| 5 | `act.recovery` で `ndf relay spawn` を打ち、成功した（確かめで打たなかった場合は含まない） | `_log_recovery` を呼ぶ |

どの順で返る結果も、`ok` と `detail`（文字列）を持つ。今の `_after_launch` は、成功の結果でも `detail` を読むためである。確かめで打たなかった結果の `detail` には、打たなかった理由（一覧を読めない・ラッパーが既に動いている・利用者が止めた・計画が中止になった・計画が実行中でない）を書く。

順 2b の確かめが効くのは、一覧を読んだ時点までの停止である。ハブが起動の要求を受け取った後の同じ名前の停止は、ハブが同じ名前の要求の順を保つので、保留された起動を含め起動の後に処理され、起動したラッパーを止めて時刻を書く（設計書の「起動の直前の確かめ」）。

### 異常系の処理

| 関数 | 失敗 | 扱い | 利用者に見える出力 | 再実行 |
| --- | --- | --- | --- | --- |
| `_recovering`・`_sprint_state` | 記録か一覧を読めない | 分類は `carry` | なし | 次の読み直し |
| `_log_recovery` | 追記できない（`OSError`） | 標準エラーに警告して続ける（起動は済んでいる） | `run` のログ | 打ち直さない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 結果 |
| --- | --- | --- |
| `_recovering`・`_observed_state`・`_sprint_state` | `read_snapshot`・`liveness.judge_lanes`・`probes`・`progress/run` の `read`・`is_live` | 工程の処理の確かめは `ndf progress wait` と同じ `read`・`is_live` を使う（`progress/run` は `progress/plan` を読まないので、依存の輪はできない）。ラッパーの一覧は `probes` を使う。生死の判定は条件を当てる順と結果の区分が違うので、分類は `classify` で行う |
| `_log_recovery` | `detach` の `RUN_LOG`・`record_dir` | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_recovering`・`_sprint_state` | 3 レーンの分類 | 全レーンが回答の後の続きを待つ計画と中止した計画でも、`wrappers()` を 1 回呼んで一覧を確かめる。生死の判定が一覧を読んだ読み直しでは、`ndf relay ls` を 2 回打たない（差し替えで数える）。指示の無い作業と `settled` は調べない。生死の判定がリリース承認のリクエストを開いた場合も持ち越す。分類は CLI を打たず GitHub を読まない。判定の間に回答が載ってリクエストが閉じた作業は、`awaiting` が真で、新しい `answered_seq` を持つ。分類が `done` の作業も、`Snapshot.answered` はこの読みの回答の番号を持ち、この読みで回答の後の続きを待たない作業は含まない。判定の前の読みで回答済みだった指示のある作業が判定の間に終わると、`Snapshot.answered` から外れ、続きの起動の候補が出ない。判定の前の読みに指示のある実行中の作業が無ければ読み直さず、スナップショットは今と同じになる。判定の間に初めての指示が書かれた場合も、その読み直しでは分類せず、次の読み直しで分類する。`_targets` は `settled` にある指示と、指示の無い作業を返さない。順 1〜4 で決まる作業は、`observed` に無くても `_sprint_state` を呼ばない。順 5 まで進む作業のうち、`observed` が `wait_timeout`・成功・承認ゲートの回答待ちの作業は `_sprint_state` を呼ばず、ほかの停止・結果なし・`observed` に無い作業は呼ぶ | 一覧が読めない・記録が読めない |
| `first_input` | 起動し直しと、指示を受けた作業の回答の後の入力は引き継ぎを持つ | 指示の無い回答の後と中止は持たない | 今と同じ `Unsupported` |
| `launch_lane` | 起動し直しと `run.log` の 1 行 | 中止になった計画では続ける入力を打たず待ちを返す。区切りで止めた計画では作業を始める起動を打たず待ちを返す。一覧の行の `stopped_at` が指示より後なら、席を指定した起動でも起動の許可から始める起動でも打たず待ちを返し、指示より前なら打つ。席なしの打ち直しは導入先を選び直さない。中止した計画の上限待ちは最初のステップだけ `run.log` に書く。動いていれば打たず行も足さない。`no_seat` から上限で `waiting`。`unseated` が真で上限なら `ndf relay spawn` を打たない。`unseated` が真の起動し直しは一覧を 1 回だけ読み、動いていれば打たない。打たなかった結果も `detail` を持ち、`_after_launch` へ渡せる | 一覧が読めない起動し直しは打たない（`unseated` の真偽の両方）。起動の許可の中で一覧が読めず、自分の計画だけで上限に当たる場合は、`waiting`（理由 `OBSERVE`）を返して失敗に数えない。上限に収まる場合は打たずに失敗に数える |

## 開始と起動し直し（`progress/plan/__init__`・`cli`・`core/durable`）

満たす決定: 決定 1・2、受け入れ条件 1・4・5・12

### 関数の仕様

| 関数 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `start_plan` | 変更 | `start_plan(conn, pid) -> str` | 先に `lane.lock_plan` を取り、その後に計画の状態を読む。実行中は断らない。未着手と区切り停止は今と同じに `plan_started` を書く。前の状態を返す。排他を先に取るのは、`stop --now`（`cancel_pending` が排他を取ってから計画へ `plan_cancelled` を書く）と追記の順をそろえるためである。今の `start_plan` のまま排他を取らずに `plan_started` を書き、その後に `request_recovery` が排他を取る順にすると、PostgreSQL で 2 つが計画の同じ次の事象の番号を待ち合い、デッドロックで片方が失敗する。`request_recovery` が同じトランザクションで排他を取り直しても待たない（`pg_advisory_xact_lock` は同じセッションなら重ねて取れる） |
| `_cmd_create` | 変更 | 同じ | `start` は、前の状態が実行中か区切り停止なら `request_recovery` を同じトランザクションで呼ぶ。前の状態を後処理へ渡す（結果の形は変えない） |
| `_detach_run` | 変更 | 同じ | 前の状態で分ける。実行中なら、`durable.prepare_store` の後に `durable.run_lock(root, run_key(plan), wait=False)` を試す。取れれば放して `detach(..., ["--instructed"])`、取れなければ起動せず `run_pid` を null にする。区切り停止なら試さずに `--instructed` で起動し、ほかは今と同じ |
| `_cmd_run` | 変更 | 同じ | `--instructed`（指示は `start` が書いてある）でなければ、`request_recovery` を打つ関数を `advance` の `before` に渡す |
| `parser` | 変更 | 同じ | `run --instructed` |
| `session` | 変更 | `session(root, run_key, database_url=None, before: Optional[Callable[[], None]] = None)` | ロックを取った後、片付けと DBOS の起動の前に `before` を呼ぶ |

### 異常系の処理

| 関数 | 失敗 | 扱い | 利用者に見える出力 | 再実行 |
| --- | --- | --- | --- | --- |
| `session` | `before` が失敗 | DBOS を起動せず、ロックを放して呼び出し元へ | `run` が止まった結果 | 打ち直せる |
| `_detach_run` | `detach` が起動できない | 今と同じ | `start` が止まった結果（指示は残る） | 打ち直せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `start_plan`・`_cmd_create` | 実行中で成功し、記録を作り直さない | 区切り停止は再開と指示。計画の排他は、計画の状態を読むより前に取る（排他の取得と読み取りの順を記録する差し替えで確かめる） | 完了・中止は断る |
| `_detach_run` | ロックが空けば `--instructed` で 1 回起動 | 持たれていれば起動せず `run_pid` は null（ロックと起動は差し替える）。区切り停止はロックに関わらず起動 | 結果がスキーマを通る |
| `_cmd_run`・`session` | `before` はロックの後、DBOS の起動の前 | `--instructed` は指示を書かない | `before` の例外で起動しない |

## リレーハブとラッパー（`domains/relay`）

満たす決定: 決定 6・7、受け入れ条件 13・14

### 関数の仕様

| 関数 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `_seated_ok` | 変更 | 同じ | ハブが起動を断るとき、登録簿にそのレーンの行が無いか、行の席が空なら、`{"refusal": "no-seat", "name": <名前>}` を載せる。別の席で断る場合は項目を載せない。`seat` のキーが無い行の扱いは今と同じ |
| `settled` | 新設 | `settled(read: Callable[[], list[Running]], deadline: float, clock, sleep) -> list[Running]` | ラッパー自身が使う。`read` は、現行バージョン（11.x）の保存先のラッパーだけを返す関数（`registry.running`）である。結果にバージョンの無いものがあれば読み直す。無くなるか期限になれば、最後の結果を返す |
| `unrecorded` | 新設 | `unrecorded(found: list[Running], skip: Collection[str]) -> list[str]` | ハブが使う。`found` のうち、名前が `skip`（置き換え対象）に無く、バージョンの無いラッパーの名前を返す。眠らない |
| `spawn`・`restart` | 変更 | 引数に、1 周の中で共有する一覧の入れ物（下の `Sweep`）を足す | 要求を最初に処理するときは、先に `registry.legacy_running` を読む。その結果が空なら、現行バージョンの保存先の一覧を `Sweep` から得て、`unrecorded` に置き換え対象の名前（今の混在の判定が除く名前）を渡す。名前が返り、期限の前なら、判定せずに内部の印 `Deferred` を返す。期限を過ぎていれば今と同じに判定して断る。期限は、その要求を最初に処理しようとした時刻から `relay.version-wait.json` の秒数である。列に残した要求のやり直しでは `legacy_running` を読まない（最初の処理で空だったので `Deferred` になった）。`restart` は、`stopped_at` だけを持つ行を今の登録の無い名前と同じに断る |
| `drain` | 変更 | 同じ | `handle` が `Deferred` を返した要求は、結果を書かず列に残し、最初に処理しようとした時刻と、旧版の一覧が空だったことを覚える。その要求と同じ名前への後ろの要求は処理せずに残し、別の名前への要求は先に処理する。列に残した要求があれば、間隔（`interval`）の後に列を読み直す。待つ間にハブの排他を持って眠るのは、この間隔の 1 回分だけである。列を 1 回処理する間（1 周）は `Sweep` を 1 つ作って各要求へ渡し、今のバージョンの一覧を初めて要るときに 1 回だけ読む。同じ周の中で要求がラッパーを起動するか止めたら、`Sweep` の一覧を捨て、次に要るときに読み直す |
| `stop` | 変更 | `stop(ctx, name, by_user: bool = False)` | `by_user` が真なら、登録簿のその名前の行へ `stopped_at`（UTC の時刻）を書く。ラッパーが動いていない場合（今の「動いていない」で戻る分岐）も書く。行が無ければ `{"stopped_at": <時刻>}` だけの行を作る。`handle` が要求の種類 `stop`（利用者の `ndf relay stop`）を処理するときだけ真で呼び、`restart` の中の停止は偽のまま呼ぶ。行の書き直し（`spawn`）は `stopped_at` を持たない |
| `listing` | 変更 | 同じ | 登録簿の行の `stopped_at` を一覧の行に載せる。`stopped_at` だけを持つ行は、`registered` を偽にする（登録の無い名前と同じ扱い） |
| `_launch` | 変更 | 同じ | `_preflight` の後、tmux を起動する前に、同じ名前の状態ファイル（`wrapper.json`）を消す（無くてもよい）。呼ぶ時点で対象のロックは空いている |
| `run` | 変更 | 同じ | ロックの直後に状態を `running`（セグメントなし）で書き、`settled` を通して混在を判定する |

- 旧い NDF 10.x のラッパー（`legacy_running` が返す一覧）は、いつもバージョンが無い。`all_running` は 2 つの一覧を結合するので、`Running`（名前とバージョン）からは保存先を区別できない。そのため `settled` には渡さず、呼び出し側が分けて読む
- `Sweep` は 1 周の中だけで使う入れ物で、今のバージョンの保存先の一覧（`registry.running` の結果）を覚える。要求ごとに走査し直すと、保留した要求 1 件につき、0.1 秒ごとに最大 5 秒間、走査が増えるためである
- `_seated_ok` は、`stopped_at` だけを持つ行を席の空の行として扱うので、そのレーンへの席を指定した起動は `no-seat` で断られ、起動の許可の経路へ進む
- `hub_decide.mixed` は変えない。期限の後もバージョンの無いラッパーは、今の条件で旧い NDF として断られる
- 上限の秒と間隔は `contracts/limits/relay.version-wait.json` に置く。時計と眠りは、ハブは `Context` のもの、ラッパーは自分のものを渡す
- 断りの項目の語は `contracts/named_cap` の定数だけに書く

### 異常系の処理

| 関数 | 失敗 | 扱い | 利用者に見える出力 | 再実行 |
| --- | --- | --- | --- | --- |
| `settled` | 期限まで記録が無い | 最後の一覧を返し、`mixed` が断る | 今と同じ混在の断り | 打ち直せる |
| `run` | 状態を書けない | 今の状態の書き込みと同じ | 起動の失敗 | 打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 結果 |
| --- | --- | --- |
| `settled` | `hub._wait_until` | `Context` に結び付いていてラッパーから呼べないので、時計と眠りを引数にする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `settled`・`unrecorded`・`spawn`・`restart`・`drain` | 2 回目の読みで記録が現れて通る | 10.x のロックは待たない。違うメジャーは断る。置き換え対象の記録は待たない。同じ名前の前の起動の状態ファイルが残っていれば、起動の前に消える。記録待ちの要求の後ろにある別の名前の停止は先に処理され、同じ名前の要求は後に処理される。保留した要求が 2 件ある周でも、旧版の一覧はやり直しで読まれず、今のバージョンの一覧は 1 回だけ読まれる。同じ周で起動か停止があれば、その後に 1 回読み直す（読む回数は差し替えで数える） | 期限まで記録が無ければ断る（時計は差し替える） |
| `stop` | 利用者の停止で `stopped_at` が書かれ、`ndf relay ls` の行に載る | 動いていないラッパーと、登録簿に行の無い名前の利用者の停止も `stopped_at` を書く（行の無い名前は時刻だけの行）。`restart` の中の停止は書かない。次の `spawn` で消える | 時刻だけの行への `restart` は登録の無い名前と同じに断る |
| `run` | 状態を書いた後に混在を判定する | 同じメジャーは通る | 違うメジャーは断る |
| `_seated_ok` | 行なし・席が空は `no-seat` | `seat` のキーの無い行は今と同じ | 別の席は項目なし |

## 開発ループ（`domains/loop`）

満たす決定: 決定 8、受け入れ条件 2

### 関数の仕様

| 関数 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `start` | 変更 | `start(state, c, ttl, row=None, takeover: bool = False) -> Decision` | `takeover` で別のセッションが持つ期限内のキーを取るのは、`row` があるときに限る。さらに、ループが `row` の作業に結び付いているか、どの作業にも結び付いていないことが要る |
| `_add_writes` | 変更 | 同じ | `start --takeover` を足す（`--row` が要る） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `start` | 期限内の別のキーを引き継ぐ。引き継いだ後、前のセッションのキーを確かめる書き込みは断られる | 結び付きの無いループ・始まっていないループ | 別の作業・止めたループは断る。`--row` の無い `--takeover` は引数の誤り |

## 手順書（`parallel.md`）

満たす決定: 決定 2・3・9、受け入れ条件 15

関数は無い。`skills/development-workflow/references/parallel.md` に「再開する」の見出しを足し、次を書く。文言を照合するテストは置かない。

- 打つコマンドは `ndf lanes start <計画のファイル>`。起動し直されるレーンと、されないレーン（回答待ち・工程が動いている・一覧かスプリントの記録を読めない）。持ち越したレーンは、条件が外れた読み直しで起動し直される
- 手で起動しない。手で起動した会話があれば、`start` の前に `ndf relay ls` で名前を確かめて `ndf relay stop` で止める
- `start` の前に `ndf relay stop` で止めたレーンは、`start` を打つか `ndf lanes run` を起動し直すと戻る。指示の後の停止は、手順書に「再開を指示した後でも、`ndf relay stop` で止めたレーンは次の再開指示まで停止したままです。回答が届いても起動しません。ただし、`ndf lanes stop --now` で計画を中止すると、作業を中止させるために起動します」と書く
- `start` の後にレーンが戻らないときは、次の順で確かめる。起動し直しは次の読み直し（既定 60 秒。`NDF_PARALLEL_POLL` を長くしていればその秒）まで始まらない
  1. `ndf lanes status` と開いているリクエストで、持ち越し（回答待ち・まとめたリリースの回答の載せ待ち・工程の処理が動いている・記録か一覧を読めない）と起動の待ちを除く。起動の待ちは、止まりのリクエストの最後の結果に、待ちの理由と、起動の許可が数えた稼働中の数と上限が載る。中止した計画では `run.log` の行に載る。枠が空けば起動する
  2. `run.log` で、起動の失敗や例外が出ていないかを読む
  3. どれにも当たらなければ、NDF の更新の前から動いている `ndf lanes run` を疑う（指示を読まない）。計画名と NDF の版は別のリポジトリでも同じになりうるので、次の 3 つをすべて確かめたプロセスだけを止め、`start` を打ち直す。1 つでも確かめられなければ止めない
     1. `ps -eo pid,args` の完全な引数で、`lanes run` の後の計画名が対象の計画名と一致する（`--instructed` などの引数を除いて照らす。名前の一部だけの一致は数えない）
     2. そのプロセスの作業ディレクトリ（`/proc/<pid>/cwd`）で `git rev-parse --path-format=absolute --git-common-dir` が返すディレクトリが、対象のリポジトリで同じコマンドが返すディレクトリと同じである
     3. 引数の中の NDF の保存先のパスから読んだバージョンが、この変更を含むバージョンより前である
- 開いたままのリクエストを確かめる。回答済みの質問と、別の作業の古い「起動に失敗した」は `ndf lanes request close` で閉じる。起動し直しに成功した作業の「起動に失敗した」は自動で閉じる。リリース承認のリクエストは回答せずに閉じず、承認しない場合も `ndf lanes release` で回答する。まとめたリリースでは、`ndf lanes release` の後に手順 4 の `ndf lanes answered` を打つまで、そのレーンは起動し直されない
- 「セッションの切り替え」の `start` の記述を「実行中の計画では指示を書く」へ直し、`ndf lanes stop` と `ndf relay stop` の説明に、`start` を打つと戻ることと、再開を指示した後に `ndf relay stop` で止めたレーンは次の再開指示まで停止したままであることを書く
