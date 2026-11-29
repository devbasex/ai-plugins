# #4575 の詳細設計: 消えたレーンを `ndf lanes start` 1 つで止まった所から再開する

設計文書 [issue-4575-design.md](./issue-4575-design.md)（以下「設計書」）の構成要素と構造を、ファイルと関数の単位へ下ろした文書である。決定と受け入れ条件の番号は、設計書の「決定の記録」と [要求仕様](./issue-4575-requirements.md) の番号を指す。振る舞いの正本は設計書で、ここは「どこに何を作るか」だけを持つ。語の定義は設計書の「今の姿」にある。この文書で特に使う語を次の表に先に挙げる。「今と同じ」「今の」は、この変更の前のコードを指す。

| 語 | 意味 |
| --- | --- |
| conductor | レーンを進める AI の会話 |
| 順番表 | レーンごとの作業の一覧。作業の記録を畳むとできる |
| 席 | どの作業のための起動かを登録簿に残す値 |
| 持ち越す（`carry`） | 条件が外れるまで起動し直さず、次の読み直しで分類し直すこと |
| 消えたレーン（`lost`） | 実行中の作業を持ち、ラッパーが動いておらず、持ち越しにも当たらないレーン |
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
| `progress/lane/__init__.py` | 再開の指示を順番表へ書く | モジュール | `request_recovery`（新設） |
| `progress/lane/types.py`・`fold.py` | 指示の番号を畳み込む | `LaneRow` | `_row_from`（変更） |
| `progress/lane/liveness.py` | 指示のあった作業を分類する。工程が動いていると分かる結果の条件を持つ | `Materials` | `classify`・`working_result`（新設）、`sprint_wait`（条件を `working_result` に置き換える） |
| `progress/lane/launch.py` | 引き継ぎを持つ続きの入力と、席が無い断りの読み分け。選んだ導入先の使い回し | モジュール | `takeover_command`（新設）、`resume_commands`・`goal_prompt`・`read_spawn`・`replace`（変更） |
| `progress/plan/run_decide.py` | 指示の扱いと起動の候補 | `Launch`・`Observe`・`Snapshot`・`RunState` | `_settle`・`with_recovery`（新設）、`_candidates`・`_after_launch`・`_notice_stalls`・`_reportable`・`_observe`・`decide`（変更） |
| `progress/plan/run.py` | 分類の材料の読み取りと起動し直し | `Recovered` | `_targets`・`_recovering`・`_observed_state`・`_sprint_state`・`_log_recovery`（新設）、`snapshot_of`・`observe`・`_perform`・`first_input`・`launch_lane`・`advance`・`detach`（変更） |
| `progress/plan/__init__.py` | 実行中の計画の開始 | モジュール | `start_plan`（変更） |
| `progress/plan/cli.py` | `start` と `run` | モジュール | `_cmd_create`・`_dispatch`・`_detach_run`・`_cmd_run`・`parser`、`STOPPABLE`・`_STOPPED`（変更） |
| `core/durable.py` | DBOS の起動の前の処理 | モジュール | `session`（変更） |
| `contracts/named_cap.py` | 断りの項目の語 | モジュール | 定数 `NO_SEAT`（新設） |
| `domains/relay/hub.py` | 席が無い断り、席なしの後の打ち直しの確かめ、記録を待つ混在の判定、前の起動の状態ファイルの移動、混在の判定を通ったことの確認、旧版の受付箱の処理と片付け | モジュール | `_unseated_ok`・`_sweep`（新設）、`_seated_ok`・`spawn`・`restart`・`_launch`・`_confirm`・`drain`（変更） |
| `domains/relay/tmux.py` | 起動の入れ替わりを見分けるセッションの識別 | `Tmux` | `session`（新設） |
| `domains/relay/cli.py` | 席なしの後の打ち直しの引数 | モジュール | `_hub`・`_parser`・`_spawn_flags_error`、`OWN_OPTIONS`（変更。`spawn --seated` を種別 `replace-seated` の要求に、`spawn --unseated <登録の識別子>` を種別 `replace-unseated` の要求にする。どちらも `hub.REQUESTS_DIR` の受付箱へ書く） |
| `domains/relay/registry.py` | バージョンの記録の読み直し | モジュール | `settled`・`for_mix`・`start_seen`、型 `StartSeen`、定数 `STARTING`・`START_UNKNOWN`（新設） |
| `domains/relay/wrapper.py` | ロックの直後に状態を書く | `Wrapper` | `run`・`_loop`（変更） |
| `domains/loop/control_decide.py`・`cli.py` | キーの引き継ぎ | モジュール | `start`・`_add_writes`（変更） |

### コード以外で触るファイル

コード以外で触るファイルは次のとおりである（`plugins/ndf/` からの相対）。

| パス | 変える中身 |
| --- | --- |
| `contracts/workflow/progress.json` | 事象 `{"level": "lane", "kind": "row_recovery_requested", "actors": ["organizer", "workflow"], "scope": "row", "from": ["running"]}` |
| `contracts/limits/relay.version-wait.json`（新設） | `seconds` 5・`interval` 0.1 |
| `contracts/schemas/io/` の `lanes.result`・`relay.result` | 手で直す（`run_pid` に null、`refusal` に `no-seat`、項目に登録の識別子 `registration` と一覧の行の `launch`） |
| `contracts/schemas/io/` の `*.args`、`docs/contracts/` | `ndf check --write-spec` で生成し直す（`lanes run --instructed`、`loop start --takeover`、`relay spawn --unseated`） |
| `skills/development-workflow/references/parallel.md` | 再開の手順と `start` の記述 |
| `docs/glossary/` と `docs/glossary.md`（リポジトリの根から） | 「消えたレーン」「再開の指示」（設計の段階で追加済み） |

## 順番表の指示（`progress/lane`）

満たす決定: 決定 1、受け入れ条件 10、不変条件 I1

### 関数の仕様

| 関数 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `request_recovery` | 新設 | `request_recovery(conn, plan_id: str, actor: str) -> list[str]` | 実行中の作業すべてへ指示を書き、スプリントの ID の並びを返す |
| `_row_from` | 変更 | 同じ | `row_recovery_requested` の事象の番号を `LaneRow.recovery_seq`（既定 0）に持つ |

- `request_recovery`
  - 事前条件: 呼び手のトランザクションの中。計画の状態は呼び手が確かめる
  - 事後条件: 中止した計画でも書く。未着手と終わった作業には書かない
  - 順番: 先に `lock_plan` を取る。その後に `read_view` で計画とレーンの順番表を読み、実行中の作業を選んで追記する。ここまでを同じトランザクションで行う。呼び手が排他の前に読んだ `PlanView` や順番表は受け取らない。`lock_plan` は排他を取るだけで、排他の前に読んだ内容を更新しない。排他の前に読んだ内容は古い恐れがある。排他の前と後の間に作業が切り替わると、終わった作業へ指示を書いたり、いま動いている作業へ書き漏らしたりする。そのため、排他を先に取り、排他の後に読み直す
  - 副作用: レーンのステートマシンへの追記。書き込み元は、`start` が `organizer`、`run` が `workflow`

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
| `_row_from` | 指示の番号 | 2 回目の指示は後の番号 | 知らない種類は読み飛ばす |

## 分類（`progress/lane/liveness`）

満たす決定: 決定 3、受け入れ条件 7・9・11・12

### 関数の仕様

| 関数 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `classify` | 新設 | `classify(m: Materials) -> str` | 設計書の分類の表の順 1〜5 を当て、`done`（済ませる）・`carry`（持ち越す）・`lost`（消えた）を返す。順 1〜3 で決まれば `m.sprint` を呼ばない |
| `working_result` | 新設 | `working_result(out: Mapping[str, Any]) -> bool` | `ndf progress wait` の結果が停止で、停止理由が `wait_timeout` なら真（工程の処理が動いている）。この条件はここだけに書く |
| `sprint_wait` | 変更 | 同じ | 工程が動いているかの判定を `working_result` に置き換える。返す値は変えない |

`Materials` は `NamedTuple` で、項目は次のとおりである。

| 項目 | 中身 |
| --- | --- |
| `listed` | ラッパーの一覧を読めたか |
| `running` | 期待する名前のラッパーが動いているか |
| `cancelled` | 計画が中止か |
| `awaiting` | 回答の後の続きを待つ作業か（`LaneRow.awaiting_next`） |
| `asking` | そのレーンの、種類が `lane_question` か `lane-release` のリクエストが開いているか |
| `sprint` | 順 4 の値を返す引数なしの関数（`Callable[[], str]`）。値は `unknown`（記録を読めない）・`working`（工程の処理が動いている）・`idle`（ほか）。呼ばれると、`_observed_state` で分かればその値、分からなければ `_sprint_state` の値を返す（設計書の分類の順 4） |

`judge`・`judge_lanes` は変えない。ほかの停止の扱いは、`sprint_wait`（生死の判定）と `_observed_state`（分類）がそれぞれ決める。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `classify` | 表の 5 行 | 中止した計画と回答の後の作業は順 3 を飛ばす。中止した計画の `working` は `lost`、中止していない計画の `working` は `carry`。順 1〜3 で決まる材料では `sprint` を呼ばない | 一覧もスプリントも読めない。中止した計画でも `unknown` は `carry` |
| `working_result`・`sprint_wait` | `wait_timeout` の停止は真で、`sprint_wait` は `working` | ほかの停止と成功は偽 | 結果が無ければ `sprint_wait` は今と同じ `unknown` |

## 起動の呼び出し（`progress/lane/launch`）

満たす決定: 決定 4・6・8、受け入れ条件 2・13

### 関数の仕様

| 関数 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `takeover_command` | 新設 | `takeover_command(sprint_id: str, loop: str) -> dict` | `loop start <レーン> --row <ID> --session <S> --takeover`。`<ID>` は `sprint_id`（`ndf progress new` が返す、作業ごとのステートマシンの子の ID）。`<S>` は、起動された conductor が自分のセッションの ID で埋める |
| `resume_commands` | 変更 | `resume_commands(sprint_id, loop=None, takeover: bool = False) -> list[dict]` | `takeover` かつ開発ループなら、引き継ぎを `row resumed` より前に置く |
| `goal_prompt` | 変更 | `goal_prompt(plan, lane, sprint_id, loop=None, takeover: bool = False) -> str` | `takeover` かつ開発ループなら、引き継ぎを並びの先頭に置く |
| `read_spawn` | 変更 | 同じ | 断りの項目 `no-seat` があれば、結果に `no_seat: True` と、項目の登録の識別子（`registration`。文字列でなければ None）を足す |
| `replace` | 変更 | 同じ（`replace(repo, plan, lane, cwd, first, seat: Seat)`）。席の組 `Seat` に項目 `entry: Optional[Path] = None` を足す | `seat.entry` が渡されればその `bin/ndf` で起動し、`installed_entry` を呼ばない。`launch_lane` は同じステップの最初の `replace` の前に `installed_entry` を 1 回呼び、席なしの打ち直しにも同じ値を渡す |

### 異常系の処理

起動を打てない・結果を読めない場合は、今と同じに起動の失敗に数える。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 結果 |
| --- | --- | --- |
| `takeover_command` | `loop_commands` | `loop_commands` は作業を始めるコマンドの並びを作り、`--takeover` を持たないので、別の関数にする。`result.command` を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `resume_commands`・`goal_prompt` | 開発ループは引き継ぎが先頭 | スプリントは `takeover` でも足さない。中止の並びは変わらない | — |
| `read_spawn` | `no-seat` と `max-named` を読み分ける | 項目の無い断り | 結果 JSON なし |
| `replace` | `seat.entry` で起動し、`installed_entry` を呼ばない（差し替えで数える） | `seat.entry` が None なら今と同じに選ぶ | — |

## 判断（`progress/plan/run_decide`）

満たす決定: 決定 3・4、受け入れ条件 3・6・7・8・12

### 型の変更

どの新しい項目も既定値を持ち、前のバージョンの記録の辞書から作れる。

| 型 | 足す項目（既定値） | 中身 |
| --- | --- | --- |
| `Observe` | `settled: tuple[str, ...] = ()` | 済んだ指示の `<ID>:<番号>`。読み直しはこれらを分類しない。形は、今の `spent`（読み直しの引数。起動し直しを済ませた作業を `<ID>:<番号>` の文字列で持つ並び）と同じである |
| `Snapshot` | `works`（空の並び）。今ある項目の `state` と `wakeable` は、`with_recovery` が判定の後の読みの値に置き換える | 指示のある実行中の作業。1 件は `{lane, row, sid, seq, awaiting, answered_seq, kind}`。`lane` はレーン名、`row` は作業のキー、`sid` は子の ID、`seq` は指示の番号（どれも設計書の「今の姿」にある）、`answered_seq` は最新の回答の番号、`kind` は分類の結果。どれも `_recovering` の 1 回の読みから作る |
| `Launch` | `recovery: bool = False` | 指示による起動し直し。`goal` を持つ場合のキーは `recover:<ID>`、ほかのキーは今と同じ |
| `RunState` | `handled`・`forgotten`（空） | 済んだ指示と、前の記録を忘れた指示の `<ID>:<番号>` |

### 関数の仕様

| 関数 | 種類 | 責務 |
| --- | --- | --- |
| `with_recovery` | 新設 | `with_recovery(snap, rec: Recovered) -> dict`。スナップショットに `rec.works` を載せる。`rec.ended` の子の ID の項目を `answered`・`relaunch`・`running` から除く。`answered` は `rec.answered` の子の ID の項目を差し替え（None なら除き）、まだ無い項目は足す。差し替えた後の `answered` は、`rec.lanes` のレーンの順に並べ直す。今の `_launches` は、各並びを計画のレーンの順のまま候補にするので、末尾に足すと回答の後の起動の順が変わるためである。1 レーンが持つ実行中の作業は 1 つなので、レーンの順で並びが決まる。`snap.state`（計画の状態）を `rec.state` に、`snap.wakeable`（起動できる未着手の作業）を `rec.wakeable` に置き換える。分類と候補の選択が同じ計画の状態を使うためである。`wakeable` を判定の前の読みのまま残すと、判定の間に `ndf lanes stop` で区切り停止した計画でも、今の `_candidates` が未着手の作業を候補にする。ほかの項目は変えない |
| `_settle` | 新設 | 読み直しの直後に呼ぶ。`kind` が `done` の指示を `handled` に足す。`lost` で `forgotten` に無い指示は、下の記録を忘れて `forgotten` に足す |
| `_candidates` | 変更 | 指示があって済んでいない作業は、今ある 3 つの起動の候補（回答の後・目標の再設定・中止）を除く。`lost` の作業には、起動し直しの候補を 1 つ足す |
| `_after_launch` | 変更 | `recovery` の起動が成功したら、その指示を `handled` に足す |
| `_notice_stalls` | 変更 | 起動し直しの候補を実行できるレーンは、止まりを知らせない（今の `relaunching` に足す）。`CONTINUE_PREFIXES` に `recover:` を足し、起動し直した直後の読み直しでも知らせない |
| `_reportable` | 変更 | 区切りで止めた計画では、今の止まりに加え、`forgotten` に指示を持つ作業の続きの起動（`recover:`・`next:`・`cancel:`・`goal:`）の `launch_failed` も返す。前のバージョンの記録は `forgotten` が空なので、操作の列は変わらない |
| `_observe` | 変更 | `handled` を `Observe.settled` に載せる |
| `decide` | 変更 | 読み直しの結果で、`_reopen_closed` の後に `_settle` を呼ぶ |

忘れるとは、判断の状態（`RunState`）の該当の項目から、そのキーの値を取り除くことである。取り除く項目は次の 2 つである。`history` は変えない（目標の再設定の起動の回数の元である）。

- `launched`（起動済みの印）・`waits`（起動の期限の数え）・`tried`（今の読み直しで打ったか）・`attempts`（起動の失敗の回数）・`failed`（失敗の回数が上限に達したか、打ち直しても起動できない起動のキー）・`final`（打ち直しても起動できない起動のキー。知らせのリクエストを閉じても起動の候補へ戻さない）・`unreported`・`reported`（起動の失敗の知らせの済み・未）から、その作業の続きの起動のキーを取り除く。回答の後の起動のキーには回答の番号が付く（`next:<ID>:<回答の番号>`）ので、`next:<ID>:` で始まるキーをすべて取り除く。残りの 3 種類（`cancel:<ID>`・`goal:<ID>`・`recover:<ID>`）は、完全に一致するキーだけを取り除く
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
| `with_recovery` | `works` が載り、回答の項目と計画の状態が差し替わる | 3 レーンで、先頭のレーンの回答の差し替えと、中のレーンに新しく載った回答の挿入の後も、`answered` がレーンの順に並ぶ。None の子の ID の項目は除かれ、対象でない子の ID の項目は残る。`ended` の作業は `answered`・`relaunch`・`running` のどれにも残らず、回答待ちでない作業が判定の間に終わっても、目標の再設定と中止の起動の候補が出ない | 空の `Recovered` ではスナップショットが変わらない |
| `with_recovery`（区切り停止） | — | 判定の前の読みが実行中で、判定の後の読みが区切り停止なら、`wakeable` が空になり、未着手の作業の候補が出ない | — |
| `_settle`・`_candidates` | 3 種類の起動し直し。消えた作業の前の記録を 1 回だけ忘れる | 同じ指示の 2 回目の「消えた」では忘れない。最初が持ち越しで後から消えた指示は、消えた読み直しで忘れる。持ち越しの間は候補が無い。1 作業の候補は 1 つ。中止した計画の `done` は、中止させる起動の回数を増やさない | `works` が空なら状態も候補も変わらない |
| `_after_launch` | 成功で指示が済み、再び消えても同じ指示では起動しない | 起動の待ちと失敗は指示を残す。失敗の回数が尽きた後、「起動に失敗した」のリクエストを閉じれば打ち直す | — |
| `_notice_stalls`・`_reportable` | 起動し直す予定のレーンは知らせない | 尽きたレーンは知らせる。区切り停止でも指示を受けた作業の `launch_failed` を返し、指示の無い作業の分は今と同じに返さない | — |
| `decide` | 前の形のスナップショットの列から同じ操作の列 | 中止の起動し直しの失敗の回数がすべて尽きれば `cancel_failed`（今と同じ） | — |

## 耐久ワークフローと起動し直し（`progress/plan/run`）

満たす決定: 決定 5・6・8、受け入れ条件 1・2・7・11・13、非機能の運用・保守性

### 関数の仕様

| 関数 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `_observed_state` | 新設 | `_observed_state(out: Mapping[str, Any] \| None) -> str \| None` | 生死の判定が受けた `ndf progress wait` の結果から、`liveness.working_result` が真なら `working`、成功か承認ゲートの回答待ちなら `idle` を返す。ほかは None。`liveness.sprint_wait` はほかの停止も `idle` にするので、そのままは使わない |
| `_sprint_state` | 新設 | `_sprint_state(spec, sid: str) -> str` | `_observed_state` で分からない作業だけに呼ぶ。保存先を開き、`ndf.progress.run.read` でスプリントの記録を読み、`is_live` で工程の処理を確かめる。開けないか読めなければ `unknown`、動いていれば `working`、ほかは `idle`。`ndf progress wait` を打たず、回答の取り込みも GitHub の読み取りもしない |
| `_targets` | 新設 | `_targets(view, rows, settled: Sequence[str]) -> tuple[str, ...]` | 判定の前の読みから、指示があり、その指示（`<ID>:<番号>`）が `settled` に無い実行中の作業の子の ID を返す。`observe` が接続を閉じる前に呼ぶ |
| `_recovering` | 新設 | `_recovering(spec, found, settled, targets: Sequence[str], observed: Mapping[str, Mapping[str, Any] \| None]) -> Recovered` | 生死の判定（`_judge`）の後に、`lane.read_view` を 1 つのトランザクションで 1 回呼び、計画（リクエストを含む）とレーンの順番表を読み直す。判定の前の `view`・`rows` は受け取らず、判定の前の対象は `targets` で受け取る。この読みで指示があり `settled` に無い実行中の作業ごとに材料を組み、`classify` の結果を `Recovered.works` にする。`Recovered.answered` は、`targets` とこの読みの対象の和の子の ID ごとに、この読みの回答の項目（レーン・作業のキー・子の ID・回答の番号）を持つ。この読みで実行中でないか、回答の後の続きを待たない作業は None にする。`targets` のうちこの読みで実行中でない作業は `Recovered.ended` にも入れ、この読みの計画のレーンの順を `Recovered.lanes`、計画の状態を `Recovered.state`、`lane.wakeable_lanes` で作った起動できる未着手の作業を `Recovered.wakeable` にする。材料のラッパーの一覧は、`found`（生死の判定と同じ `probes` の口）の `wrappers()` を明示して呼んで得る。`wrappers()` は 1 回の読み直しの中で結果を覚える（`functools.cache`）ので、生死の判定が一覧を読んでいればその結果を使い、読んでいなければここで 1 回だけ `ndf relay ls` を打つ。生死の判定は、全レーンが回答の後の続きを待つときは一覧を読まず、中止した計画では判定そのものを省くので、判定が読んだかに頼ると、一度も一覧を確かめないまま持ち越し続ける。`wrappers()` が None を返したときだけ、一覧を読めない（順 1）とする。`observed` は、同じ読み直しの生死の判定が受けた結果（子の ID → 結果）である。中止した計画でも行う |
| `snapshot_of`・`observe` | 変更 | `observe(spec, spent=(), settled=())`、`snapshot_of(view, rows, found=None, moved=None, spent=(), record: Optional[dict] = None)` | `observe` は、判定の前の読みで `_targets` を呼んでから接続を閉じる。`snapshot_of` は、`record` が渡されれば、生死の判定へ渡す `Probes.sprint` を、受けた結果を `record` に残す形で包む。`observe` は、`targets` が空でなければ、`snapshot_of` の後に `_recovering` を呼び（`snapshot_of` に渡したのと同じ `probes` の口を `found` に、`record` を引数 `observed` に渡す）、`run_decide.with_recovery` で結果をスナップショットに載せる。`targets` が空なら `_recovering` を呼ばず、スナップショットは今と同じになる。`record` は 1 回の読み直しの中だけで使う |
| `first_input` | 変更 | 同じ | 開発ループで、`act.recovery` か、`act.resume` かつ `row.recovery_seq` が 0 より大きいときに `takeover` を渡す。中止の並びは変えない |
| `_perform` | 変更 | 同じ | 読み直しの操作（`Observe`）を `observe(spec, list(act.spent), list(act.settled))` で呼ぶ。今は `observe(spec, list(act.spent))` なので、変えないと `settled` が監視の経路に届かず、済んだ指示を持つ作業が残る計画で、読み直しのたびに判定の後の読み（計画と全レーンの DB の読み取り 1 回）が足される |
| `launch_lane` | 変更 | 同じ | 下の手順 |
| `_log_recovery` | 新設 | `_log_recovery(spec, lane, name, work: str, reason: str) -> None` | `record_dir(cwd, plan) / RUN_LOG` へ、設計書の「非機能の実現方式」の形の 1 行を足す |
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
| 4 | `run_decide.with_recovery` | スナップショットに `works` を載せる。判定の間に終わった作業（`Recovered.ended`）を、回答の後・目標の再設定・中止の起動の元になる 3 つの並び（`answered`・`relaunch`・`running`）から除く。`answered` の項目を差し替え、計画のレーンの順に並べ直す。計画の状態と起動できる未着手の作業を、判定の後の読みの値にする |

判定の前の読みに対象が無ければ、順 3・4 を行わない。このとき、判定の間に `start` が初めての指示を書いても、その指示は次の読み直しで扱う。この読み直しの起動の候補は、今と同じに判定の前の読みから作る。指示の無い作業が判定の間に終わり、判定の前の読みの回答が残るのは今のバージョンと同じ振る舞いで、この設計は変えない。読み直しのたびに判定の後の読みを足さないのは、指示の無い計画で、DB の読み取りを毎回 1 回増やさないためである。

### 処理の手順

`launch_lane` は、今の手順に次を足す。

| 順 | 条件 | 扱い |
| --- | --- | --- |
| 1 | `act.recovery`。打つ直前にラッパーの一覧を読み直せない | 打たず、`ok: False`（起動の失敗に数える） |
| 2 | `act.recovery`。期待する名前のラッパーが動いている | 打たず、`ok: True`。`run.log` に書かない |
| 3 | 続きの起動 | 今と同じに席を指定して打つ（`--seated`）。打つ前に `installed_entry` で導入先を 1 回選ぶ |
| 4 | 3 の返りが `no_seat` | `machine.admitted`（レーン数の上限の判定）を呼び、その結果に `no_seat: True` を加えて返す。`go` が呼ばれたかどうかにかかわらず `no_seat: True` を加え、結果のほかの項目（理由・`final`・`go` の結果の `ok` と `detail`）は書き換えずに残す。別の理由にも置き換えない。`go` が呼ばれた場合、`go` は再開の指示による起動し直し（`act.recovery`）のときだけ 4c の確かめを行い、4c で打たずに結果を返したときはそこで終える。それ以外（`act.recovery` でないとき、または 4c の確かめを通ったとき）は 4d で打ち直す。上限を待つ間も、読み直しのたびに 3 から打ち直す |
| 4a | 返り値の例（起動の待ち）: `go` が呼ばれず、`machine.admitted` が `waiting` を返した | 2 回目の `ndf relay spawn` を打たない。`waiting` の理由は、ラッパーの一覧を読んで上限に当たれば `machine-lanes`、一覧を読めず自分の計画だけで上限に当たれば `observe`（定数 `OBSERVE`）、起動の排他を取れなければ `lock` で、どれも失敗に数えない（設計書の「起動の直前の確かめ」） |
| 4b | 返り値の例（失敗）: `go` が呼ばれず、`machine.admitted` が `waiting` の無い `ok: False` を返した | 上限の設定が壊れているときは `final: True` が付く。打ち直しても同じ結果なので、`final` を落とさずに返し、呼び手は再試行しない。計画の索引を書けないときは `final` が付かない。どちらも起動の失敗に数える |
| 4c | `machine.admitted` が上限以内と判定して `go` を呼んだ。`act.recovery` のとき | `go` の中で、打つ前に、`machine.admitted` が引数の `listed` で読んだ一覧を使って 1・2 と同じに確かめる。`listed` に渡す関数が読んだ値を覚え、`go` が使う。一覧を読めていなければ打たず `ok: False`（失敗に数える）にする。期待する名前のラッパーが動いていれば打たず `ok: True` にする。確かめを通ったときだけ 4d へ進む |
| 4d | `machine.admitted` が上限以内と判定して `go` を呼んだ（`act.recovery` のときは 4c の確かめを通った） | `go` の中で、`--seat <席>` は付けたまま `--seated` を外して打つ。打ち直しの `launch.replace` には、3 で選んだ導入先を `Seat` の `entry` に入れて渡し、選び直さない |
| 5 | `act.recovery` で `ndf relay spawn` を打ち、成功した（確かめで打たなかった場合は含まない） | `_log_recovery` を呼ぶ |

どの順で返る結果も、`ok` と `detail`（文字列）を持つ。今の `_after_launch` は、成功の結果でも `detail` を読むためである。確かめで打たなかった結果の `detail` には、打たなかった理由（一覧を読めない・ラッパーが既に動いている）を書く。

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
| `_recovering`・`_sprint_state` | 3 レーンの分類 | 全レーンが回答の後の続きを待つ計画と中止した計画でも、`wrappers()` を 1 回呼んで一覧を確かめる。生死の判定が一覧を読んだ読み直しでは、`ndf relay ls` を 2 回打たない（差し替えで数える）。指示の無い作業と `settled` は調べない。生死の判定がリリース承認のリクエストを開いた場合も持ち越す。分類は CLI を打たず GitHub を読まない。判定の間に回答が載ってリクエストが閉じた作業は、`awaiting` が真で、新しい `answered_seq` を持つ。分類が `done` の作業も、`Snapshot.answered` はこの読みの回答の番号を持ち、この読みで回答の後の続きを待たない作業は含まない。判定の前の読みで回答済みだった指示のある作業が判定の間に終わると、`Snapshot.answered` から外れ、続きの起動の候補が出ない。判定の前の読みに指示のある実行中の作業が無ければ読み直さず、スナップショットは今と同じになる。判定の間に初めての指示が書かれた場合も、その読み直しでは分類せず、次の読み直しで分類する。`_targets` は `settled` にある指示と、指示の無い作業を返さない。順 1〜3 で決まる作業は、`observed` に無くても `_sprint_state` を呼ばない。順 4 まで進む作業のうち、`observed` が `wait_timeout`・成功・承認ゲートの回答待ちの作業は `_sprint_state` を呼ばず、ほかの停止・結果なし・`observed` に無い作業は呼ぶ | 一覧が読めない・記録が読めない |
| `first_input` | 起動し直しと、指示を受けた作業の回答の後の入力は引き継ぎを持つ | 指示の無い回答の後と中止は持たない | 今と同じ `Unsupported` |
| `launch_lane` | 起動し直しと `run.log` の 1 行 | 動いていれば打たず行も足さない。`no_seat` から上限で `waiting`。席なしの打ち直しは導入先を選び直さない。打たなかった結果も `detail` を持ち、`_after_launch` へ渡せる | 一覧が読めない起動し直しは打たない。起動の許可の中で一覧が読めず、自分の計画だけで上限に当たる場合は、`waiting`（理由 `OBSERVE`）を返して失敗に数えない。上限に収まる場合は打たずに失敗に数える |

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
| `machine_waits` | 変更 | 同じ | 起動できるレーン（`wakeable_lanes`）に加え、続きの起動が打たれれば上限の判定へ進むレーン（以下「席なしの続き」）にも、上限に当たれば `machine_wait` を載せる。席なしの続きの `machine_wait` は推定であり、`estimated: true` を付けて起動できるレーンの待ちと区別する。続きの起動を実際に打つかどうかは、耐久ワークフローがメモリに持つ試行の履歴と上限（`/goal` の入れ直しの `Policy.attempts` など。`run_decide._relaunchable`）でも決まり、`status` が読むレーンの行と登録簿からは分からないためである。試行を使い切ったレーンは起動の候補から外れ、止まりか「起動に失敗した」のリクエストで知らせられるので、推定の待ちを実際に起きた待ちとしては扱わない（手順書の 1 つ目）。耐久ワークフローの起動の候補を状態 DB へ書き出して `status` が読む案は採らない。候補は読み直しのたびに変わり、書き出すと読み直しごとに書き込みが 1 回増えるうえ、書き出した時点と `status` の時点がずれるので、推定より確かな値にはならない。席なしの続きは、実行中の行を持ち続きの起動（回答の後の起動・目標の入れ直し・中止・再開）を待つレーンのうち、`status` が既に読んだラッパーの一覧（`ndf relay ls`）で、そのレーンのラッパー名の登録が設計書の[「席が無い続きの起動」](./issue-4575-design.md#席が無い続きの起動)の表で `no-seat` に当たる（登録が無いか、席が空で役割と計画が違わない）レーンである。ラッパーが動いているかどうかでは決めない。有効な席が残る停止したレーンは、続きの起動が上限を判定せずに通るので載せない。反対に、ラッパーが動いていても席が空の回答済みのレーンは、回答の後の起動が上限の判定へ進むので載せる。数え方は起動の許可（`machine.admitted`）と同じにする。`machine_plans` で同じマシンの計画を 1 回だけ読み、レーンごとに `count(found, table, <そのレーンのラッパー名>)` と `over_cap` で判定する。一覧を読めなければ席なしかを決められないので、続きを待つレーンはすべて席なしの続きとして扱い、自分の計画だけで数える（理由は「一覧を読めない」）。ほかの計画を読むのは、起動できるレーンか席なしの続きがあり、一覧を読めたときだけである。席の残る再開の対象しか無い `status` では、今と同じにほかの計画を読まない。ほかの計画を読むと、読める計画 1 件につき Git の起動が 3 回と状態 DB を開く処理が 1 回増える。それを払うのは上限の判定を実際に待つ起動があるときだけにするためである。復旧の診断を求めたときだけ集計する引数を足す案は採らない。席なしの続きが上限を待つかどうかを知るには、どちらの案でも同じ集計が要る。加えて、引数の案ではオーガナイザーが `status` をもう 1 回打つことになる。`status` で集計するのは、上限を待つ席なしの続きを、オーガナイザーが計画ごとの `ndf lanes status` と `ndf relay ls` を突き合わせて数え直さずに済むようにするためである。数え直すと、調べる計画の数だけ `ndf lanes status` と子の `ndf relay ls --activity` が増え、取得の時点がずれて判断がばらつく |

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
| `machine_waits` | 席なしの続きが上限に当たれば `estimated: true` の `machine_wait` が載り、数えた本数は起動の許可と同じ（対象のラッパーを除く）。起動できるレーンの `machine_wait` には `estimated` を付けない。ラッパーが動いていても席が空の回答済みのレーンは、上限に当たれば載る | 有効な席が残る停止したレーンには `machine_wait` を載せず、それしか無い計画ではほかの計画を読まない。起動できるレーンも席なしの続きも無い計画でも、ほかの計画を読まない | 一覧を読めなければ、続きを待つレーンを席なしの続きとして自分の計画だけで数え、理由は「一覧を読めない」（`observe`） |

## リレーハブとラッパー（`domains/relay`）

満たす決定: 決定 6・7、受け入れ条件 13・14

### 関数の仕様

| 関数 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `_seated_ok` | 変更 | `_seated_ok(entries, name, seat, req, tmux) -> Optional[Outcome]`（`tmux` は `no-seat` の識別子を作るときだけ使う） | 続きの起動を通すか断るかを、登録簿のそのレーンの行で決める。登録ごとの扱いの正本は設計書の[「席が無い続きの起動」](./issue-4575-design.md#席が無い続きの起動)の表で、ここはその実装の順を書く。行の `seat` が要求の席と一致すれば、上限を判定せずに続きの起動を許可する。残る場合は次のように扱う。(1) `seat` のキーが無い行（席を書く前の版が書いた行）は、役割と計画が要求と一致すれば通し、起動の後に席を書く。一致しなければ項目を載せずに断る。(2) `seat` に別の席が入っていれば、項目を載せずに断る。(3) `seat` の値が `null`（キーはあるが空）で、登録の役割か計画が値を持ち、要求と違えば、別の作業の行として項目を載せずに断る。(4) 行が無いか、`seat` が `null` で役割と計画が要求と違わない（手で起動して役割も計画も無い行を含む）なら、`{"refusal": "no-seat", "name": <名前>, "registration": <登録の識別子>}` を載せて断る（識別子は `registration_id`。行が無ければ「登録なし」の値）。識別子を作り `tmux.session` を呼ぶのは、要求の種別が `replace-seated` か `replace-unseated` のときだけである。旧版の頼む側が `requests-v2` へ書いた `replace` と `seated: true` の要求には、`registration` を載せない（旧版の頼む側は識別子を読まない）。`tmux.session` がセッションの有無を確かめられなかったときも `registration` を載せず、頼む側は打ち直さない。キーの欠落を `null` と同じに扱わず、(3) を (4) より先に見るのは、役割や計画が違う行に `no-seat` を返すと、頼む側の自動の打ち直しが別の作業のラッパーを置き換えるためである。(1)〜(3) の断りの理由には、不一致の中身（登録の席、または役割と計画）と、`ndf relay ls` で登録を確かめることを書く。(4) の理由には、上限の判定を伴う打ち直しは計画の起動の経路（`ndf lanes run`）が行うことだけを書き、`--seated` を外す指示は書かない。`--seated` を外すのは頼む側（`run.launch_lane`）の契約で、外すときは起動の許可（`machine.admitted`）を通し、許可が数えた `--held` を渡す。利用者が `ndf relay spawn` から `--seated` だけを外して打ち直すと、許可を通らず `--held` も渡らないので、ラッパーが消えても実行中の作業を持つレーンが数に入らず、上限を超えて起動できてしまう |
| `_unseated_ok` | 新設 | `_unseated_ok(entries, name, seat, req, tmux) -> Optional[Outcome]` | 種別 `replace-unseated`（`no-seat` の後の打ち直し。CLI の `--unseated <登録の識別子>`）の要求で、名前の形を確かめた直後、`for_mix` で別のラッパーのバージョンの記録を待つ前に呼ぶ。ハブは登録の行と対象の tmux のセッションを照合する。この照合は、別のラッパーのバージョンの記録を待つ前に行い、断るときは記録を待たずに返して、ハブの排他を長く持たない。`entries` はハブの排他の中で読んだ今の登録簿である。`tmux.session` がセッションの有無を確かめられなかった（`known` が偽）ときは、今の識別子を作れないので置き換えずに断る。`_seated_ok` が今も `no-seat` を返し、その断りの項目の `registration`（今の登録の識別子。計算し直さない）が要求の `seen` と同じなら None を返し、上限の判定へ進ませる。そうでなければ（応答の後に同じ名前で別の登録ができた）、置き換えずに項目なしで断り、理由に今の登録と `ndf relay ls` で確かめることを書く。頼む側（`run.launch_lane`）は、最初の断りの `registration` を `launch.Seat` の `unseated` に入れてこの形を打つ。識別子の無い断りでは打ち直さない |
| `registration_id` | 新設 | `registration_id(entry, session=None) -> str` | 登録の識別子。登録の行と tmux のセッションの識別（`Tmux.session`）の両方が無ければ「登録なし」の値（`unregistered`）、どちらかがあれば 2 つをまとめた要約（SHA-256 の先頭 16 桁）を返す。`spawn` と `restart` は起動のたびに違う値（`launch`）を行に書くので、同じ中身で起動し直した登録も、`ndf relay restart` で再起動した登録も別の識別子になる。11.0.54 までのハブが登録の行を変えずに再起動した場合も、tmux のセッションが作り直されるので別の識別子になる。`_seated_ok` は、新版の種別（`replace-seated`・`replace-unseated`）の要求に `no-seat` を返すときだけ `tmux.session` を呼ぶ。`session` にはセッションが無いと確かめたときだけ None を渡す |
| `Tmux.session`（`tmux.py`） | 新設 | `session(name) -> Session`（`Session(known: bool, ident: Optional[str])`） | `tmux display-message -p -t =<名前>: '#{session_id} #{session_created}'` を打つ。出力があれば `known` を真にして `ident` に出力を入れる。tmux が名前のセッションかサーバーが無いと答えた（`ABSENT_MARKS`）ときは、`known` を真、`ident` を None にする。tmux を打てない・ほかの失敗・出力が空のときは `known` を偽にする。無いと確かめた場合と確かめられなかった場合を同じ None にすると、最初の断りと打ち直しで照会が続けて失敗したときに、行を変えずに再起動された会話の識別子が再起動の前と一致するためである |
| `drain`・`_pending`・`_sweep` | 変更・新設 | `drain(ctx, own: Optional[Path] = None) -> bool`、`_pending(ctx, base) -> list[Path]`、`_sweep(ctx, base) -> None` | `drain` は `_sweep` で書かれてから `ctx.hub_wait` 秒を過ぎた結果を消し、`_pending` が返すリクエストを順に処理する。`_pending` は `requests-v3` と `requests-v2`（`LEGACY_REQUESTS_DIR`）を 1 回ずつ列挙し、要求 ID の時刻が列挙を始めた時刻より後のリクエストを次回へ回す。頼む側は排他を取らずに書くので、列挙の間に書かれたリクエストを片方の受付箱の分だけ処理すると、受け付けた順と逆に処理するためである。同じ列挙の結果で、要求 ID の時刻から `ctx.hub_wait` 秒を過ぎた `requests-v2` のリクエストを処理せずに消し、残りを要求 ID の順に並べて返す。`own`（頼む側の自分のリクエストのパス）があれば、そのリクエストが無くなった時点（処理し終えたか、別のハブが処理した）で処理をやめる。`submit` は結果が無いときだけ `drain(ctx, own=<自分のリクエスト>)` を呼ぶ。時刻は `Context.clock`（壁時計。テストで差し替える）で比べる |
| `handle`・`submit` | 変更 | 同じ | 続きの起動（`--seated`）の種別 `replace-seated` と、打ち直しの種別 `replace-unseated` を、`replace` と同じに起動として扱う。受付箱（`REQUESTS_DIR`）を `requests-v2` から `requests-v3` に変え、11.0.54 までのハブには新版の頼む側のリクエスト（続きの起動・打ち直し・再起動）を処理させない（設計書の決定 6）。種別を知らないハブが断った回答は、今と同じに新しい要求 ID で書き直す。旧版の頼む側が `requests-v2` へ書いた、`replace` に `seated: true` を添えたリクエストは、`drain` から `replace-seated` と同じに席を照らし合わせる（`_seated_request`） |
| `settled` | 新設 | `settled(read: Callable[[], list[Running]], deadline: float, clock, sleep, waits: Callable[[list[Running]], bool]) -> list[Running]` | `read` は、現行バージョン（11.x）の保存先のラッパーだけを返す関数（`registry.running`）である。`waits` が結果に対して真なら（待つべき未記録のラッパーがあれば）読み直す。偽になるか期限になれば、最後の結果を返す。何を待つかは `for_mix` が `waits` で決める |
| `for_mix` | 新設 | `for_mix(state_dir, environ, version, skip: Optional[str], clock, sleep) -> list[Running]` | 混在の判定・本数の上限・置き換え対象の稼働の確認に使う、置き換え対象 `skip` を含む最新の一覧を返す。旧い NDF 10.x の保存先（`legacy_running`）と現行バージョンの保存先を 1 回ずつ読む。`skip` 以外でバージョンが未記録の現行のラッパーがあり、`skip` 以外の記録済みのラッパーと 10.x のラッパーだけでは混在で断ることが決まらないときだけ、現行の保存先を `settled` で読み直す。読み直したときは 10.x の保存先も読み直す。記録済みのラッパーまたは 10.x のラッパーだけで混在を確定できたときは、`skip` 以外の未記録の現行のラッパーを案内から外す（確定した不一致だけを停止の対象として案内する）。期限まで未記録だったラッパーが断る根拠になる場合は、一覧に残す。待つ期限は 1 回の呼び出しで共通の 1 つである |
| `spawn`・`restart` | 変更 | 同じ | `for_mix` が返す一覧を 1 つ持ち、次の 3 つの判定に使い分ける。バージョンの記録の待ちと混在の判定では、置き換え対象（`restart` の対象と `spawn --replace` の名前）を除く。本数の上限では、置き換え対象を除いて数える。差し引くのは、上限の集計に入れた対象（バージョンの記録のあるもの）だけである。対象の稼働の確認（止めてから起動するか）には、対象を含む一覧を使う。待つ間はハブの排他を持ったままである（設計書の決定 7） |
| `_launch` | 変更 | 同じ | `_preflight` の後、tmux を起動する前に、同じ名前の状態ファイル（`wrapper.json`）を同じディレクトリの `wrapper.prev.json` へ移す（既にあれば上書きする。無くてもよい。利用者の決定、2026-11-29）。呼ぶ時点で対象のロックは空いている |
| `_confirm` | 変更 | 同じ | 起動したと返すのは、ラッパーがロックを持ち、状態ファイルの状態が `running`・`waiting`・`stalled` のどれか（混在の判定と停止要求の処理を通った）のときだけである。`starting` と `stopped` は通過に数えない。ロックを持ったまま混在で断るラッパーや、最初の子の前に停止要求を処理したラッパーは `stopped` を書くので、これらを起動したと返さないためである。今回のラッパーが `stopped` を書いたか、状態を書いた後にロックを放したときは、起動できないことが確定したので、期限を待たずに状態ファイルに記録された理由を返す（ハブの排他を持つ間、次の要求を待たせないため）。毎回の確かめは、状態ファイルを読んでからロックを見る 1 回の観測で判定する（`registry.start_seen`）。ラッパーはロックを取った後に状態を書くので、読めた状態は今回のラッパーがロックを取った後のものであり、その後にロックが空いていれば終わったと確定できる。ロックを先に見ると、見た後にロックを取って `starting` を書いた起動中のラッパーを終わったと読んでしまう。`starting` の間は期限まで待つ |
| `run`・`_loop` | 変更 | 同じ | ロックの直後に、前の実行が残した停止シグナルファイルを消し、状態を `starting`（セグメントなし）で書いてから `for_mix` を通して混在を判定する。断るときは `stopped` を書いて終える。判定の間に停止シグナルファイルが置かれていれば、`running` を書く前に処理し、`stopped` を書いて最初の子を起動せずに止まる。どちらでもなければ `running` を書く。`_loop` は、始めるときには停止シグナルファイルを消さない（`run` がロックの直後に消してある）。停止要求を処理して終わるときは、処理した停止シグナルファイルを消す |

- 旧い NDF 10.x のラッパー（`legacy_running` が返す一覧）は、いつもバージョンが無い。`all_running` は 2 つの一覧を結合するので、`Running`（名前とバージョン）からは保存先を区別できない。そのため `settled` には渡さず、呼び出し側が分けて読む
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
| `settled`・`spawn`・`restart` | 2 回目の読みで記録が現れて通る | 10.x のロックは待たない。違うメジャーは断る。置き換え対象の記録は待たない。同じ名前の旧版のラッパーだけが動くとき、置き換えは断らない。対象以外の旧版が動けば待たずに断る。同じ名前の前の起動の状態ファイルが残っていれば、起動の前に `wrapper.prev.json` へ移り、中身が残る | 上限まで記録が無ければ断る（時計は差し替える） |
| `run` | 状態を書いた後に混在を判定する | 同じメジャーは通る。判定の間に届いた停止で、`running` を書かずに、子を起動せずに止まる | 違うメジャーは断る |
| `_confirm`・`restart` | 判定を通った状態で起動したと返す | 状態が `starting` のままなら起動したと返さない。`stopped` が書かれるか、状態を書いた後にロックが空けば、期限を待たずに記録された理由で断る。バージョンが未記録の対象の再起動は、上限で対象を差し引かない | — |
| `_seated_ok` | `seat` が要求の席と一致すれば通る。行なしと、`seat` が `null` で役割と計画が要求と違わない行は `no-seat` で、理由に `--seated` を外す指示が無く、計画の起動の経路が打ち直すと書く | `seat` のキーの無い行は、役割と計画が一致すれば通って席が書かれ、一致しなければ項目なしで断る。`seat` が `null` でも、登録の役割か計画が要求と違えば項目なしで断る | 別の席と、役割か計画の違う行（キーの無い行・`seat` が `null` の行）は項目なしで、理由に不一致の中身と `ndf relay ls` がある |
| `_unseated_ok` | 登録の識別子が同じで今も席なしなら、上限の判定を通って置き換え、席が書かれる | 種別を知らないハブが `replace-unseated` を断れば、書き直して対応版のハブが処理する。新版の頼む側は、再起動・続きの起動・置き換えのどれも旧版の受付箱（`requests-v2`）へ書かない。旧版の受付箱に置いた、`replace` に `seated: true` を添えた要求は、新版のハブが `drain` で処理して席を照らし合わせ、上限に空きがあっても席の無い登録を置き換えない。旧版の受付箱の停止が新版の置き換えより先に受け付けられていれば、停止を先に処理する。列挙を始めた時刻より後に受け付けたリクエストは、どちらの受付箱のものも次の `drain` で処理する。頼む側の `drain` は自分のリクエストまでを処理し、後ろのリクエストを残す。旧版の受付箱の要求には識別子を載せず、tmux のセッションを照会しない。待ちの期限を過ぎた旧版の要求と、誰も読まない結果は処理せずに消す | `no-seat` の後に、同じ名前が別の席・別の役割・別の計画で登録されていれば、上限に空きがあっても置き換えずに項目なしで断る。最初の断りのときに登録が無かった名前や、同じ中身で起動し直した名前に、役割も計画も無い登録ができていれば、今も席なしに当たっても識別子が違うので断る。11.0.54 までのハブが登録の行を変えずに同じ名前を再起動した場合も、tmux のセッションが変わって識別子が違うので、再起動した会話を置き換えない。tmux の照会が失敗してセッションの有無を確かめられなければ、最初の断りは識別子を載せず、打ち直しは置き換えずに断る。断りが決まる打ち直しは、別のラッパーのバージョンの記録を待たない（待ちに入ればテストが失敗する） |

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
- `ndf relay stop` で止めたレーンは、`start` を打つか `ndf lanes run` を起動し直すと戻る。`start` の後に止めても、指示がまだ済んでいないレーン（持ち越し中など）は後で戻る。止めておきたいレーンは、起動し直されて `alive` になった後に止める（指示が済んだ後の停止は、今と同じに止まりを知らせるだけになる）
- `start` の後にレーンが戻らないときは、次の順で確かめる。起動し直しは次の読み直し（既定 60 秒。`NDF_PARALLEL_POLL` を長くしていればその秒）まで始まらない
  1. `ndf lanes status` と開いているリクエストで、持ち越し（回答待ち・工程の処理が動いている・記録か一覧を読めない）を除く。席が無いレーンは、レーン数の上限に当たると知らせなしで待つ。待っているかどうかは、対象の計画の `ndf lanes status <計画名>` に出る、そのレーンの `machine_wait`（理由・数えた本数・上限）で確かめる。この値は起動の許可（`machine.admitted`）と同じ集計で、同じマシンの実行中の計画をすべて読み、動いているラッパーまたは実行中の作業を持つレーン（ラッパーが消えていても数える）を名前ごとに 1 本、再開するレーンを除いて数えたものである（「開始と起動し直し」の `machine_waits`）。ほかの計画で `ndf lanes status` を打ったり、`ndf relay ls` と突き合わせて数え直したりはしない。集計の `metrics.machine.lanes` は再開するレーンも含むので、上限との比較には使わない。`estimated: true` は、起動を試した場合の見込みを示す。見込みだけでは、枠が空いたときに起動するかは判断できない。`estimated: true` が付く場合は、そのレーンに開いているリクエストが無いかを先に確かめる。開いていれば、リクエストの理由と、どの起動についての知らせかを確かめる。`ndf lanes status` の `metrics.open_requests` でリクエスト番号（`request`）を確認する。次に `ndf lanes wait <計画名> --after 0` の `request_opened` から、`row_key` がその番号と一致する事象を探し、`at`（開いた時刻）と `payload.body` を読む。`payload.body` の `kind` が知らせの種類（`launch_failed` か `lane_stalled`）で、「起動に失敗した」なら `launch` が起動のキー（`recover:<ID>`・`goal:<ID>` など）である。`at` が最後に `ndf lanes start` を打った時刻より後なら、現在の起動についての知らせである。そのうえで、現在の起動が失敗回数の上限に達した場合と、再起動できる条件が一時的にそろわない場合で、対処を分ける。(1) 現在の起動が失敗回数の上限に達した場合は、そのキーの「起動に失敗した」のリクエスト（`launch_failed`）が開いている。耐久ワークフローはこの起動を打ち直さないので、枠が空いても起動しない。打ち直せば起動できる失敗なら、原因を解消してから `ndf lanes request close` で閉じる。閉じると失敗の回数が戻り、次の読み直しで起動を試し直す。前の起動についての「起動に失敗した」のリクエストは、現在の起動を妨げない。新しい再開の指示を受けて作業を起動し直すとき、耐久ワークフローはその作業の続きの起動の失敗の記録を外すからである（「判断（`progress/plan/run_decide`）」の `_settle`）。前のリクエストは閉じるまで残り、閉じるまで計画は完了しないので、確かめてから閉じる。(2) 再起動できる条件が一時的にそろわない場合は、止まりの知らせ（`lane_stalled`）が開いている。止まりの知らせは、目標を入れ直す再起動に使えるアカウントが無く、再起動の候補が作られないときにも開く。アカウントが使えるようになれば、次の読み直しで再起動を試し、レーンが動き出せば知らせは閉じる。止まりの知らせは、目標を入れ直せた回数が上限（同じスプリントで `Policy.attempts` 回）に達したときにも開く。この回数は知らせを閉じても戻らないので、止まりの原因（認証の失敗など）を解消してから `ndf lanes start <計画のファイル>` を打って再開を指示する。新しい再開指示では、以前に目標を入れ直せた回数が上限に達していても起動を試せる。枠が空き、ほかの起動条件もそろえば、次の読み直しで試す。起動に失敗した回数には上限があり、達すれば (1) の「起動に失敗した」のリクエストが開く。開いているリクエストが無いか、どちらにも当たらなければ、以下の理由別の手順で起動を妨げる条件を調べる。`estimated` が付かない `machine_wait` も、その `reason`（理由）ごとに次のように対処する。理由によっては本数と上限が載らないか、自分の計画だけの集計なので、上限が足りないと決めつけない
     - `machine-lanes`: 同じマシンのレーンの本数が上限に達している。数えた本数（`machine_lanes`）に 1 本を足すと上限（`cap`）を超えるので、枠が空くまで起動は待つ。オーガナイザーは利用者に操作を求めず、ほかのレーンが終わって枠が空くのを待つ。待っても空かず、上限の引き上げか、その本数を収められる実行環境への移動が要ると判断したときだけ、人に判断を求める。上限はマシン全体の値なので、手順書の「レーンをまたぐ変更」の規則に従う。引き上げる値は人が決め、人の指示を受けた後に `ndf relay cap --named <数>` を打つ。値をオーガナイザーが決めて上げることはしない
     - `lock`: ほかの起動がマシンの起動の排他を一時的に持っていた。本数は数えていないので、`machine_lanes` と `cap` は `null` である。上限の不足ではないので人には尋ねず、次の読み直しの後に `ndf lanes status` を読み直す
     - `observe`: ラッパーの一覧（`ndf relay ls`）を読めず、自分の計画だけで数えて上限に当たった。ほかの計画の本数は入っていないので、上限の不足とは判断しない。`ndf relay ls` が結果を返すかを確かめ、読めるようになれば次の読み直しで数え直される。読めないままなら、その理由（標準エラー）を調べる

     起動候補があり、上限・排他・一覧の読み取り以外の起動条件もそろっていれば、その待ちが解けた次の読み直しで起動を試す。アカウントが使えず再起動の候補が作られないレーンは、枠が空いても起動しないので、上の (2) のとおりアカウントが使えるようになるのを確かめる。また `estimated: true` が付くレーンで、現在の起動が失敗回数の上限に達した場合と、目標を入れ直せた回数が上限に達した場合は、上の (1)・(2) の対処（リクエストを閉じるか、`ndf lanes start` で再開を指示する）をするまで起動しない
  2. `run.log` で、起動の失敗や例外が出ていないかを読む
  3. どれにも当たらなければ、NDF の更新の前から動いている `ndf lanes run` を疑う（指示を読まない）。計画名と NDF の版は別のリポジトリでも同じになりうるので、次の 3 つをすべて確かめたプロセスだけを止め、`start` を打ち直す。1 つでも確かめられなければ止めない
     1. `ps -eo pid,args` の完全な引数で、`lanes run` の後の計画名が対象の計画名と一致する（`--instructed` などの引数を除いて照らす。名前の一部だけの一致は数えない）
     2. そのプロセスの作業ディレクトリ（`/proc/<pid>/cwd`）で `git rev-parse --path-format=absolute --git-common-dir` が返すディレクトリが、対象のリポジトリで同じコマンドが返すディレクトリと同じである
     3. 引数の中の NDF の保存先のパスから読んだバージョンが、この変更を含むバージョンより前である
- 開いたままのリクエストを確かめる。回答済みの質問と、前の「起動に失敗した」は `ndf lanes request close` で閉じる（自動では閉じない。閉じるまで計画は完了しない）。回答の後の起動が上限を待つ間も知らせは無いので、`ndf lanes wait` が「回答の後に続けていない」を知らせたら、上の 1 の手順で `machine_wait` を確かめ、その理由ごとに対処する。リリース承認のリクエストは回答せずに閉じず、承認しない場合も `ndf lanes release` で回答する
- 「セッションの切り替え」の `start` の記述を「実行中の計画では指示を書く」へ直し、`ndf lanes stop` と `ndf relay stop` の説明に、`start` を打つと戻ることを書く
