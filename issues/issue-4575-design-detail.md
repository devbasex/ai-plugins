# #4575 の詳細設計: 消えたレーンを `ndf lanes start` 1 つで止まった所から再開する

設計文書 [issue-4575-design.md](./issue-4575-design.md)（以下「設計書」）の構成要素と構造を、ファイルと関数の単位へ下ろした文書である。決定と受け入れ条件の番号は、設計書の「決定の記録」と [要求仕様](./issue-4575-requirements.md) の番号を指す。振る舞いの正本は設計書で、ここは「どこに何を作るか」だけを持つ。ラッパー・作業（スプリントと開発ループ）・レーンの順番表・読み直し・席・リクエスト・前の起動の記録などの語の定義は、設計書の[「今の姿」の語の表](./issue-4575-design.md#今の姿)にあり、ここには写さない。消えたレーンの定義は設計書の[「用語」](./issue-4575-design.md#用語)にある。この文書に固有の語だけを次の表に挙げる。「今と同じ」「今の」は、この変更の前のコードを指す。

| 語 | 意味 |
| --- | --- |
| 判定の前の読み・判定の後の読み | 1 回の読み直しの中で、生死の判定の前に計画と順番表を読んだ結果と、判定の後に `_recovering` が読み直した結果（下の「判定の前と後の読みの照合」） |
| `done`・`carry`・`lost` | 設計書の[「指示のあった作業の分類」](./issue-4575-design.md#指示のあった作業の分類)の「済ませる」「持ち越す」「消えた」を、コードで表す値 |
| 決定 N | 設計書の「決定の記録」の決定 N。題は設計書の見出しにある |

新設する関数が 2 つ以上で、シグネチャを変える既存の関数もあるので、設計書と別のファイルにした。パスは、断りが無ければ `plugins/ndf/src/ndf/` からの相対である。

## 地図

触るファイルだけを載せる。新しいモジュールは作らない。

```text
contracts/        named_cap.py
core/             durable.py
progress/
  lane/           __init__.py  types.py  fold.py  liveness.py  launch.py  machine.py
  plan/           __init__.py  cli.py  run.py  run_decide.py  wait.py  wait_decide.py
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
| `progress/lane/machine.py` | 上限の待ちの理由に、数えたレーンがどれも自分の計画のものかと、数えたレーンの内訳と対処を載せる | モジュール | `own_only_split`・`own_only_detail`・`wait_values`（新設）、`lanes_of`・`count`・`waiting`・`over_cap`・`admitted`（変更） |
| `progress/plan/run_decide.py` | 指示の扱いと起動の候補 | `Launch`・`Observe`・`Snapshot`・`RunState`・`Withdraw` | `_settle`・`with_recovery`・`continuing`・`exhausted`（新設）、`_candidates`・`_after_launch`・`_notice_stalls`・`_withdrawable`・`_reportable`・`_observe`・`decide`（変更） |
| `progress/plan/run.py` | 分類の材料の読み取りと起動し直し | `Recovered` | `_targets`・`_recovering`・`_observed_state`・`_sprint_state`・`_log_recovery`・`_log_capped`（新設）、`snapshot_of`・`observe`・`_perform`・`first_input`・`launch_lane`・`write_report`・`withdraw_report`・`advance`・`detach`（変更） |
| `progress/plan/__init__.py` | 実行中の計画の開始。起動し直しを待つレーンの上限の待ちの表示。ID を指定した閉じたリクエスト 1 件と、起動の失敗の原因を返す | モジュール | `closed_request`（新設）、`start_plan`・`machine_waits`・`closed_requests`（変更） |
| `progress/plan/wait.py`・`wait_decide.py` | 中止の途中の計画で、上限の待ちをオーガナイザーへ知らせる | `Seen` | `read_seen`・`done`・`report`（変更） |
| `progress/plan/cli.py` | `start` と `run`。`status` の `--request` | モジュール | `_cmd_closed_request`（新設）、`_cmd_create`・`_dispatch`・`_detach_run`・`_cmd_run`・`_cmd_status`・`parser`、`STOPPABLE`・`_STOPPED`（変更） |
| `core/durable.py` | DBOS の起動の前の処理 | モジュール | `session`（変更） |
| `contracts/named_cap.py` | 断りの項目の語と、続きの起動を上限の判定を経ずに通せる登録かの判定（ハブと起動の許可が共有する） | モジュール | 定数 `NO_SEAT`・`seated`・`held_seat`（新設） |
| `domains/relay/hub.py` | 席が無い断り、記録を待つ混在の判定、前の起動の状態ファイルの削除 | モジュール | `_seated_ok`・`spawn`・`restart`・`_launch`（変更） |
| `domains/relay/registry.py` | バージョンの記録の読み直し | モジュール | `settled`（新設） |
| `domains/relay/wrapper.py` | ロックの直後に状態を書く | `Wrapper` | `run`（変更） |
| `domains/loop/control_decide.py`・`cli.py` | キーの引き継ぎ | モジュール | `start`・`_add_writes`（変更） |

### コード以外で触るファイル

コード以外で触るファイルは次のとおりである（`plugins/ndf/` からの相対）。

| パス | 変える中身 |
| --- | --- |
| `contracts/workflow/progress.json` | 事象 `{"level": "lane", "kind": "row_recovery_requested", "actors": ["organizer", "workflow"], "scope": "row", "from": ["running"]}` |
| `contracts/limits/relay.version-wait.json`（新設） | `seconds` 5・`interval` 0.1 |
| `contracts/schemas/io/` の `lanes.result`・`relay.result` | 手で直す（`run_pid` に null、`refusal` に `no-seat`） |
| `contracts/schemas/io/` の `*.args`、`docs/contracts/` | `ndf check --write-spec` で生成し直す（`lanes run --instructed`、`loop start --takeover`） |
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
| `read_spawn` | 変更 | 同じ | 断りの項目 `no-seat` があれば、結果に `no_seat: True` を足す |
| `replace` | 変更 | `replace(repo, plan, lane, cwd, first, seat, entry: Optional[Path] = None)` | `entry` が渡されればその `bin/ndf` で起動し、`installed_entry` を呼ばない。`launch_lane` は、同じステップで最初に `replace` を呼ぶ直前に `installed_entry` を 1 回呼び、席なしの打ち直しにも同じ値を渡す。起動の許可が待ちを返して `replace` を呼ばないステップでは呼ばない |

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
| `replace` | 渡した `entry` で起動し、`installed_entry` を呼ばない（差し替えで数える） | `entry` が None なら今と同じに選ぶ | — |

## 上限の待ちの理由（`progress/lane/machine`）

満たす決定: 決定 6、受け入れ条件 13

同じ計画のレーンだけで上限に達しているかを、待ちの理由に載せる。起動の許可は、ラッパーが消えていても実行中の作業を持つレーンを数えるので、上限を下げた後は、同じ計画の再開を待つレーンどうしで枠を埋め合い、どれも起動できないことがある。この設計では、数えたレーンを、ほかの起動の許可を経ずに枠を空けうるか、オーガナイザーの操作が要るかで分け、起動に要る空き枠の数と対処を、許可が既に読んだ一覧と自分の計画から決める。決めた内訳と対処は理由の文と待ちの本体に載せる。

内訳と対処を求めるのは、上限に当たり、数えたレーンがどれも自分の計画のものだと分かったときだけで、1 回の判定につき 1 回である。上限に収まる判定と、`ndf lanes status` の集計のように対処を求めない数え方では、席の照合をしない。席は自分の計画の実行中の行とだけ照合する。数えたレーンがどれも自分の計画のものなので、ほかの計画の席は要らない。

数えたレーンの分け方は次のとおりである。「席が残る」は、ハブが続きの起動（`--seated`）を上限の判定を経ずに通す登録であることを指し、ハブと同じ関数 `named_cap.seated` で決める。席を書く前のバージョンの登録（`seat` のキーが無い）は、役と計画が同じなら席が残るに数える。`seat` が null の登録は、席を持たない起動が書いたもので、席が残るに数えない。内訳は表の上から順に当て、先に当たった項目に入れる。

| 内訳（`Split` の項目） | 見分け方 | 枠への影響 |
| --- | --- | --- |
| `spent` | 中止した計画で、中止の起動が `RunState.failed` に入っている。起動を決める側の `run_decide.exhausted` が決めた、続きの起動を使い切ったレーンのうち、計画が中止されているものだけを入れる。ラッパーの稼働と席の有無は問わない | その `ndf lanes run` が終わるまで中止を打ち直されず、中止した計画は再開もできないので、起動の許可が要るレーンと同じに数える。ラッパーが動いていても `working` に入れない |
| `foreign` | 続きの起動が予定されているか、続きの起動を使い切ったが（`run_decide.exhausted` の値）、登録簿の行に実行中の作業のどれとも違う席が残る（`named_cap.held_seat` が値を返す）。中止の起動を使い切ったレーンは `spent` にも入れる。中止を打ち直さないことと、登録簿が別の席を持つことは別の事実で、理由の文に両方を載せるためである。実行中か区切りで止めた計画で、回答の後の起動などが席の確かめで断られて使い切ったレーンも、続きの入力が届いていないので、ラッパーが動いていても `working` に入れずここに入れる。`foreign` のうち `spent` にも `Split.clash_final` にも無い本数（`Split.held`）と、続きの起動を使い切ったうえで `foreign` にも入るレーン（`Split.clash`）は分類のときに 1 回だけ求め、理由の文と待ちの本体が使い回す。`Split.clash_final` は、実行中か区切りで止めた計画の `clash` のうち打ち直しても起動できない失敗で止まったレーンで、枠への影響は `final` の行に従う | ハブが `no-seat` を添えずに断るので、起動の許可を通した打ち直しへ進まず、上限を変えても届かない。食い違いを解くまで枠を占め続けるので、起動の許可が要る本数とは分けて、要る上限に足す（`Split.held`）。`Split.clash_final` のレーンは、席を戻しても `final` へ移るだけなので、`held` に入れず、`final` の行の数え方で数える |
| `final` | 実行中か区切りで止めた計画で、続きの起動が打ち直しても起動できない失敗（`RunState.final`。保存先を解決できない・上限の設定を読めないなど）で `RunState.failed` に入り、`foreign` に当たらない。起動を決める側の `run_decide.exhausted` が `final` として分けた値（`Launch.final`）を使う | この行が `final` の数え方と案内の正本で、対処表と `own_only_split`・`own_only_detail` の仕様はこの行を参照する。リクエストを閉じても `_reopen_closed` は候補に戻さないので、閉じる案内をしない。**この PR の版（現行版）**: 原因を除いても今の `ndf lanes run` の間は起動し直せないので、席の有無によらず枠を占め続ける。そのため、起動の許可が要る本数（対処表の順 1）に数え、`recover` の選択肢に挙げない。登録簿に別の席も残るレーン（`Split.clash_final`）も、席を戻した後に `final` へ移るだけで枠は空かないので、同じに数え、`foreign` の要る上限に足す本数（`Split.held`）には数えない。たとえば上限 1 で、A の起動を塞ぐのが席の残る B だけで B がこの状態なら、対処は `raise-cap` で、要る上限は 2 になる。上限 2 で A が待ち、B にラッパーも席も無く、C がこの状態で別の席も残るなら、C の席を戻しても枠は空かないので、対処は `resolve-seat` でなく `raise-cap` で、要る上限は 3 になる。**再開の指示を書く版（「開始」の単位）から**: 原因を除いた後、ラッパーが動いていれば `ndf relay stop` で止め、`ndf lanes start` で再開を指示すると、消えたレーンに分類されて前の起動の記録（`final` を含む）を忘れ、起動し直される。その版からは、枠への影響を `reopen` と同じに席の有無で分ける。席が残れば、起動し直しは上限の判定を経ずに通るので、オーガナイザーの操作が要るレーンとし、`recover` の選択肢に再開の指示を挙げる。席が無ければ、起動の許可が要る本数に数える |
| `reopen` | 実行中か区切りで止めた計画で、続きの起動（回答の後の next・`/goal` の入れ直し）が `RunState.failed` に入り、`foreign` にも `final` にも当たらない。登録簿の席を直した後の `foreign` のレーンは、打ち直せる失敗ならここに入り、打ち直しても起動できない失敗なら `final` に入る | オーガナイザーが「起動に失敗した」のリクエストを閉じるまで、耐久ワークフローは打ち直さない。そのため、ラッパーが動いていても `working` に入れない。席を直しただけでは続きの入力が届かないので、席の有無とは別に、打ち直せるかでこの項目に分ける。席が残れば、閉じた後の打ち直しは上限の判定を経ずに通るので、復旧と同じにオーガナイザーの操作が要るレーンとする。席が無ければ、打ち直しも起動の許可を通るので、起動の許可が要る本数に数える |
| `working` | 一覧で動いていて、状態が `stalled` でなく、下の `blocked` に当たらない | 作業を終えると枠を空ける |
| `blocked` | 一覧で動いていて、状態が `stalled` でないが、席が無く、続きの起動（中止・回答の後の next など）が予定されている | 続きの入力を受け取るには、起動の許可を通してラッパーを置き換える必要がある。置き換えるまで自力では作業を終えないので、起動の許可が要る |
| `due` | 一覧で動いていないか状態が `stalled` で、席が残り、耐久ワークフローが続きの起動を打つ（打ち直す）。どのレーンが当たるかは、起動を決める側の `run_decide.continuing` が決める | ハブは席を確かめるときにラッパーの稼働を見ずに置き換えるので、停止状態のラッパーでも続きの起動が上限の判定を経ずに通り、作業を終えると枠を空ける |
| `idle` | 一覧で動いておらず、席が残るが、続きの起動が予定されていない。続ける作業の起動が無い場合に当たる | 再開するまで枠を空けない。再開すれば上限の判定を経ずに起動できる。続きの起動を使い切ったレーンは `spent` か `reopen` に入るので、ここには入らない |
| `stalled` | 一覧で動いているが状態が `stalled` で、席が残り、続きの起動が予定されていない | 復旧するまで枠を空けない。復旧すれば上限の判定を経ずに続きを起動できる |
| `stuck` | 一覧で動いているが状態が `stalled` で、席が無く、実行中の作業を持つ | 復旧にも起動の許可が要る |
| `stray` | 一覧で動いているが状態が `stalled` で、実行中の作業を持たない（前の作業を終え、次の作業が未着手） | ラッパーを止めるだけで枠を空ける。起動の許可は要らない |
| `bare` | 一覧で動いておらず、席も無い | 起動の許可を通るまで枠を占める |

対処は次の順に決める。起動に要る空き枠の数は、数えた本数 + 1 − 上限である。

| 順 | 条件 | 対処（`action`） | 理由 |
| --- | --- | --- | --- |
| 1 | `stuck`・`bare`・`blocked`・`spent`・席の無い `reopen` と、`final` の行が起動の許可が要る本数に数えるレーン（現行版では席の有無によらずすべての `final` と `Split.clash_final`）の本数に、起動する 1 本を足すと上限を超える | `raise-cap`。要る上限 `need_cap` は、その本数に `Split.held`（`foreign` のうち `spent` にも `Split.clash_final` にも無い本数）を足した値 | これらのレーンどうしが枠を塞ぎ合い、ほかのレーンがすべて作業を終えても、どれも起動できない。`foreign` も食い違いを解くまで枠を占めるので、足さない値へ引き上げても起動できない |
| 2 | 1 に当たらないが、1 の本数に `Split.held` を足すと上限を超える | `resolve-seat`。要る上限 `need_cap` は足した値 | 運用担当が登録を直した後の対処は、修正後の内訳で順 1 から判定し直して決まる。この順の判定から次の対処を決め打ちしない。`foreign` の登録の一部だけを直した場合も同じで、残りの `foreign` を足して上限を超えれば、次の待ちも `resolve-seat` のままである。たとえば上限 1 で A が待ち、B と C に別の席が残るとき、続きの起動を使い切った B の席だけを戻すと、B は `reopen` に移るが、C が枠を占めるので次の対処も `resolve-seat` になる。登録を実行中の作業の席に戻したレーンは、次のように移る。続きの起動が予定されていたレーンは、`due` か `working` に移る。実行中か区切りで止めた計画で続きの起動を使い切ったレーンは、打ち直せる失敗なら `reopen`、打ち直しても起動できない失敗なら `final` に移る。`reopen` に移ったレーンは、次の待ちの理由がリクエストを閉じる操作を案内する。`final` に移るレーンは席を戻す前から順 1 の本数に入っているので、この順の `Split.held` には入らない（案内は `final` の行による）。席を空にしたレーンは、`blocked`・`bare`・席の無い `reopen` か `final` のどれかに移り、起動の許可が要るレーンに数えられる。上限を `need_cap` 以上に変更しても、ほかのレーンが必要な数の枠を空けるまでは、順 3 か 4 の対処（待機や復旧）が要る。`foreign` のレーンの続きの起動は、上限を変えても届かない |
| 3 | `working` と `due` の本数が、起動に要る空き枠の数以上 | `wait` | オーガナイザーの操作が無くても、必要な数の枠が空く |
| 4 | 1 から 3 のどれでもない | `recover` | 停止状態のレーンの復旧か、作業の無いラッパー（`stray`）の停止か、席が残るレーンの再開か、席が残る `reopen` のレーンの「起動に失敗した」のリクエストを閉じる操作が無いと、必要な数の枠が空かない。1 と 2 に当たらなければ、これらのレーンで必要な数の枠を必ず賄える。席の無い `reopen` は、閉じた後の打ち直しも起動の許可で待つので、いまの上限で枠を空ける操作に含めない。`final` をこの選択肢に挙げるかは `final` の行に従う（現行版では挙げない。再開の指示を書く版（「開始」の単位）から、席が残る `final` の再開の指示を挙げる）。中止した計画では再開とリクエストを閉じる操作を案内しない |

たとえば上限 1 で、回答待ちの A と B のラッパーがともに動いたまま席が空の計画を中止すると、A の起動では B が `blocked`、B の起動では A が `blocked` に入る。どちらの中止の入力も、相手が枠を占めたままでは届かないので、対処は `wait` でなく `raise-cap`（`need_cap` は 2）になる。

`foreign` を要る上限に足すのは、上限 1 で中止を待つ A のほかに、別の席が残る B と、ラッパーも席も無い C がいる場合のためである。許可が要る本数（C と A の 2 本）だけを `need_cap` にすると、上限を 2 にしても B と C が枠を占め、A は起動できない。そのため `need_cap` は 3 とする。理由の文には、B の登録を実行中の作業の席に戻せば 2 で足りることと、B の席を空にした場合は B が `bare` に移るので 3 のままであることを書く。C がいなければ、許可が要る本数は A の 1 本で上限に収まるので、対処は `resolve-seat`（`need_cap` は 2）になる。

| 関数 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `lanes_of` | 変更 | `lanes_of(view, rows, due: Collection[str] = (), spent: Collection[str] = (), final: Collection[str] = (), keys: Collection[Sequence[str]] = (), pending: Collection[str] = ())` | `keys`（`Launch.keys`。使い切ったレーンの、レーンの名前と使い切った起動のキーの組）を受け、読んだ計画のリクエストのうち中身の `launch` がそのキーのものの ID を添えて `PlanLanes.keys` に写す。開いたリクエストがあればその ID を、無ければ閉じた最後のリクエストの ID を添え、どちらも無ければ（まだ書かれていなければ）空文字列にする。`pending`（`Launch.pending`）のキーは、今回の失敗の知らせをまだ書いていないので、同じキーの過去のリクエストが残っていても空文字列にする。閉じたリクエストを打ち直した後に、区切りで止めた計画で同じ起動が再び失敗すると、`_reportable` が知らせを再開まで書かず、同じキーの閉じたリクエストは前の失敗のものになるためである。閉じたリクエストの ID は `PlanLanes.closed` にも載せる。閉じたリクエストは計画を再開しても開き直されないので、理由の文が「まだ書かれていない」と「閉じた」を書き分け、記録した失敗の原因を ID で読めるようにするためである。読むときは `ndf --output-format=json lanes status <計画名> --request <ID>` を実行し、`metrics.request.detail` を読む。`--request` を渡すと、`_cmd_status` は計画の状態を作らず `_cmd_closed_request` へ渡す。`_cmd_closed_request` は計画のステートマシンだけを読み、レーンの順番表と生死の材料は読まない。原因を 1 件読むたびに `ndf relay ls --activity` と、実行中のスプリントごとの `ndf progress wait --timeout 0` を起動しないためである。結果の `metrics.request` には、`plan.closed_request` が照合した 1 行を返す。項目は `closed_requests` の行と同じ（`request`・`lane`・`kind`・`closed`・`release`）で、渡した ID が「起動に失敗した」のリクエスト（中身の `kind` が `launch_failed`）なら、`write_report` が中身に記録した具体的な原因 `detail` を足す。オーガナイザーが閉じた全リクエストの一覧から渡した ID を探し直さなくて済むように、決まった位置に返す。開いたときの理由 `reason` は「レーン X を起動できない」という定型文で原因を含まないので載せない。計画に無い ID とまだ開いている ID は `PlanInputError`（停止理由 `invalid`）で断る。`--request` を渡さない通常の `status` の `closed_requests` には `detail` を載せない。閉じた起動の失敗が増えるたびに、状態を読むすべての回で AI の入力が増えないようにするためである。JSON で読むのは、既定のテキスト表示では `detail` の長い文が切れるためである。`keys` が空なら、リクエストを走査せず、ラッパーの名前の辞書も作らない。起動の許可が集計にだけ使うほかの計画と `ndf lanes status` は `keys` を渡さないので、計画 1 件につきリクエストの全件の走査と辞書の作成が増えないためである。理由の文は、閉じるリクエストと理由を読むリクエストを、計画上のレーンの名前・起動のキー・リクエストの ID で示す。同じレーンに古い `/goal` と今の next の失敗のリクエストが並んでも取り違えないためである。計画は起動の許可の前に読んでいるので、読み取りは増えない。`PlanLanes` に、`seats`（ラッパーの名前と、実行中の行の席 `<レーンのステートマシンの ID>:<行のキー>` の組）、`plan`（計画の名前）、`due`（続きの起動が予定されたレーンのラッパーの名前）、`cancelled`（計画が中止されているか）、`spent`（続きの起動を使い切ったレーンのラッパーの名前。引数で受けた値を直すだけで決め直さない）、`final`（`spent` のうち打ち直しても起動できない失敗で止まったレーンのラッパーの名前。同じに直すだけ）、`names`（ラッパーの名前と計画上のレーンの名前の組）を足す。席は、続きの起動が `--seated` で渡す値と同じである。`due` は引数で受けたレーンの名前をラッパーの名前に直した値で、行と計画の状態から決め直さない。行から決めると、打ち直しの回数を使い切って起動の対象から外れたレーンも「続きの起動が予定されている」と数え、対処を `wait` と誤るためである |
| `count` | 変更 | 同じ | 数えた本数・名前・読めない計画に加え、数えたラッパーのうち一覧で動いているもの（`Count.running`。集合のまま持つ）を返す。内訳は求めない。名前を並べるのは内訳を示すときだけにし、上限に収まる判定や集計のたびに並べない |
| `own_only_split` | 新設 | `own_only_split(got: Count, cap: int, own: PlanLanes, listed) -> Split` | 上の表で内訳と対処を 1 回だけ求める。`Split` は、内訳の 12 個の名前の組と、起動に要る空き枠の数 `free`・`action`・`need_cap`、理由の文の案内に使う計画の中止の有無と計画の名前を持つ。`foreign` のレーンには、`PlanLanes.names`（ラッパーの名前と計画上のレーンの名前の組。`lanes_of` が計画から作る）から計画上のレーンの名前を組にして持つ。計画上のレーンの名前を添えるレーン（`foreign`・`reopen`・`final`）と起動のキーを添えるレーン（`reopen`・`final`・`clash`）の集合は判定ごとに 1 回だけ作り、`PlanLanes.names` と `PlanLanes.keys` を走査するループでは所属だけを確かめる。ループの中で集合を作り直すと、上限に当たる判定 1 回につき、レーンの数と使い切った起動のキーの数だけ集合の結合が増えるためである。`Split.held` と `Split.clash_final` は、内訳の表の `foreign` と `final` の行のとおりに求める。ラッパーの名前の読める部分は長さの上限で切り詰められるので、名前だけでは `ndf lanes status` の行と対応を確かめられないためである。ラッパーが動いているかは `got.running` を使い、一覧の行を判定し直さない。`count` が一覧の全行を判定した後に同じ判定を繰り返すと、上限に当たる判定ごとに一覧の行の数だけ判定が増えるためである |
| `own_only_detail` | 新設 | `own_only_detail(parts: Split, total: int, cap: int) -> str` | 待ちの理由に足す文を作る。オーガナイザーが一覧を照合しなくても、待つか・復旧か再開をするか・上限を引き上げるかを、理由の文だけで判断できるようにするためである。文には、数えた本数がどれもこの計画のレーンであること、起動に要る空き枠の数、内訳の名前、対処を載せる。`wait` なら「作業中のレーンか続きの起動が予定されたレーンのうち <`free`> 本が作業を終えると起動できる」、`recover` なら「停止状態のレーンを復旧するか、作業の無いラッパーを止めるか、席が残るレーンを再開する必要がある。作業を終えたレーンと止めた作業の無いラッパーが、あわせて <`free`> 本になると起動できる」と書く。ラッパーを止めた時点で枠が空くので、止めたラッパーの分は作業の完了を待つと書かない。中止した計画では再開を案内しない。`raise-cap` なら「上限を <`need_cap`> 以上へ引き上げるまで起動できない」と書く。別の席が残るレーンのうち、食い違いを解けば枠を空けうるもの（内訳の表の `Split.held`。`foreign` のうち `spent` にも `Split.clash_final` にも無いレーン）を要る上限に足したときは、その本数と、`Split.held` の登録をすべて戻せば要る上限がいくつになるかも書く。`resolve-seat` なら「登録の食い違いを解くか、上限を <`need_cap`> 以上へ引き上げるまで起動できない」と書き、登録の席を空にした場合の次の対処は修正後の内訳で決まり、別の席が残るレーンをすべて空にしたときに上限を <`need_cap`> 以上へ引き上げる必要があると添え、上限を引き上げても `foreign` のレーンの続きの起動は届かないので、食い違いは解く必要があると添える。中止した計画で中止の起動を使い切ったレーンを数えたときは、続けて「現在の `ndf lanes run` が `cancel_failed` で終わった後に、`ndf lanes run <計画名>` を打ち直すと中止を試し直す」と書く。そのレーンが `foreign` にも入るときは、打ち直しても中止が席の確かめで断られるので、打ち直す前に登録の食い違いを解く必要があると書く。食い違いを解いても今の `ndf lanes run` の間は中止を打ち直さないので、解いた後に打ち直す時期（`cancel_failed` で終わった後）も続けて書く。実行中か区切りで止めた計画では、`reopen` のレーンを内訳に載せ、「「起動に失敗した」のリクエスト（区切りで止めた計画でまだ書かれていなければ再開した後に開く）を `ndf lanes request close` で閉じると、耐久ワークフローが続きの起動を打ち直す」と書く。続きの起動を使い切ったレーンを指すときは、計画上のレーンの名前と起動のキーに加え、リクエストを「リクエスト <ID>」（開いている）、「閉じたリクエスト <ID>」、「リクエストはまだ書かれていない」のどれかで添える。閉じたリクエストを添えたときは、末尾に「「閉じたリクエスト」と書いたものは計画を再開しても開き直されないので、記録した失敗の理由は `ndf --output-format=json lanes status <計画名> --request <ID>` を実行し、`metrics.request.detail` で読む」と書く。続きの起動を使い切ったレーンが `foreign` にも入るときは、リクエストを閉じても席の確かめで断られるので、先に登録の食い違いを解いてからリクエストを閉じるよう書く。`recover` の文には、席が残る `reopen`（`Split.seated_reopen`）があるときだけ「レーン <名前> の「起動に失敗した」のリクエストを閉じて続きの起動を打ち直させる」を選択肢に足す。末尾の案内は席の有無を問わずに `reopen` を並べるので、いまの上限で枠を空けられるレーンの名前は選択肢に書く。席の無い `reopen` は、閉じた後の打ち直しも起動の許可で待つので、いまの上限で枠を空ける選択肢に入れない。たとえば上限 2 で A が待ち、B は席が残るが続きの起動が予定されず、C は席が無く回答の後の起動を使い切った場合、A と C は互いの起動を塞ぐので、C のリクエストを閉じても C は上限で待つ。このときの選択肢は B の再開である。打ち直しても起動できない失敗で止まったレーン（`final`）は内訳に別に載せ、リクエストを閉じる案内をしない。`_reopen_closed` は `final` のキーを候補に戻さないので、閉じても打ち直されないためである。現行版では、`start` が実行中の計画を断り、区切りで止めた計画を再開しても前の起動の記録が残るので、「リクエストが開いていれば、計画を止めたまま理由を読んで原因を除く」ことと、原因を除いても今の `ndf lanes run` の間は打ち直されないことと、記録を忘れて起動し直す再開の指示は `ndf lanes start` が実行中の計画に再開の指示を書く版から使えることを書く。再開の指示を書く版（「開始」の単位）からは、この文の代わりに「リクエストの理由を読んで原因を除き、ラッパーが動いていれば `ndf relay stop <名前>` で止めてから `ndf lanes start <計画のファイル>` で再開を指示すると、耐久ワークフローが前の起動の記録を忘れて起動し直す」と書く（内訳の表の `final` の行）。`final` のレーンは、席の有無によらず `recover` の文の選択肢に載せない。現行版では起動の許可が要る本数に数え、足りなければ `raise-cap` の文で上限の引き上げを案内する（数え方と案内は内訳の表の `final` の行による。再開の指示を書く版からの扱いも同じ行にある）。`raise-cap` の文で、起動の許可が要るレーンと分けて書く種類には、`final` か `Split.clash_final` があれば「打ち直しても同じになる失敗で止まったレーン」を足す。`final` のレーンに別の席も残るとき（`Split.clash_final`）は、内訳に「登録を実行中の作業の席に戻してもこの版では起動し直せず枠を占め続けるので、起動の許可が要るレーンと同じに数える」と書き、`raise-cap` と `resolve-seat` の文で言う別の席が残るレーン（`Split.held`）が、それ以外のものだと分かるようにする。末尾の案内では、先に登録の食い違いを解いてから、`final` の行の手順に従うよう書く。`foreign` の内訳は「<ラッパーの名前>（計画のレーン <レーンの名前>）」の形で書く。`raise-cap` の文の本数は、`need_cap` から起動する 1 本と、足した `foreign` の本数を引いた値を使い、内訳を数え直さない。中止した計画にはリクエストを書かず、`ndf lanes start` も中止した計画を受け付けないので、リクエストを閉じることや再開を案内しない。`own_only_split` の結果を使い、内訳と対処を求め直さない |
| `waiting` | 変更 | `waiting(reason, got, cap, parts: Optional[Split] = None)` | `parts` があれば、`waiting` の本体に `own_only: true` と `action`（`raise-cap` と `resolve-seat` なら `need_cap` も）と、`foreign` の本数 `foreign_lanes`・`spent` の本数 `spent_lanes`・`Split.clash` の本数 `clash_lanes` を載せ、理由 `machine-lanes` の `detail` の末尾に `own_only_detail` の文を足す。本体にはレーンの名前を載せない。3 つの本数を載せるのは、対処と要る上限が同じでも、別の席が残るレーンが中止の起動を使い切ると、食い違いを解いたときに足りる上限と打ち直す前の手順の案内が変わるためである。`clash_lanes` は、前の 2 つの本数が同じまま両方に載るレーンの本数だけが変わった場合を見分ける。たとえば上限 1 で A が中止を待ち、B が `spent`、C が `foreign` の状態から、B が両方に入り、C の席を空にして C が `bare` に移ると、前の 2 つの本数はどちらも 1、対処は `raise-cap`、`need_cap` は 3 のままだが、案内は「C の席を戻せば上限 2 で足りる」から「上限 3 が要り、打ち直す前に B の席を直す」に変わる |
| `wait_values` | 新設 | `wait_values(body: Mapping[str, Any]) -> str` | 待ちの本体から `reason`・`machine_lanes`・`cap`・`own_only`・`action`・`need_cap`・`foreign_lanes`・`spent_lanes`・`clash_lanes` を取り出し、キーを並べた JSON の文字列にする。待ちが前と変わったかを比べる値で、`detail` を比べると内訳の名前の入れ替わりだけで変わったことになるため、名前を含めない |
| `over_cap` | 変更 | `over_cap(got, limit, observed, own: Optional[PlanLanes] = None, listed=None)` | 上限を超え、一覧を読めていて、`Count.lanes` がすべて `own` のラッパーの名前なら、`own_only_split` を 1 回呼んで `waiting` へ渡す |
| `admitted` | 変更 | `admitted(own, wrapper, listed, go, where, seated: Optional[Callable[[], dict]] = None)` | `over_cap` に自分の計画と読んだ一覧を渡す。`seated` があれば、一覧を読んだ後、上限の判定の前に、`wrapper` の登録が `named_cap.seated` で実行中の作業の席を持つかを確かめ、持てば上限を判定せずに `seated()` を呼ぶ。`seated()` が成功か `no_seat` 以外の失敗を返せば、その結果を返す。`no_seat` を返したときは、同じ `admitted` の呼び出しの中で、読んだ一覧のまま上限の判定へ進む。`go` を呼ぶのは、その判定で起動が許可された場合だけである。上限に当たれば `go` を呼ばず、手順 4d と同じに待ち（`waiting`）を返す。無条件に `go` を呼ぶと、枠が埋まっているときにも `ndf relay spawn` が 1 回余分に打たれ、起動の待ちを返すべき経路がハブの拒否に進むためである（「耐久ワークフローと起動し直し」の処理の手順 4e） |

続きの起動が予定されたレーン（`due`）は、起動を決める側の 1 か所で決める。`run_decide.continuing(state, eligible)` は、`_candidates` が作った計画の状態に合う起動の手（`_eligible` の結果）を受け取り、そのうち続きの起動（中止・回答の後の next・`/goal` の入れ直し）を取り、打ち直しの回数を使い切った起動と打ち直しても起動できない失敗（`RunState.failed`）を除いたレーンの名前を返す。`_candidates` は `_eligible` を 1 回だけ呼び、その結果を候補と予定の両方に使う。2 回呼ぶと、候補を求めるたびに手の組み立てと、`/goal` の候補ごとの起動の履歴の走査が 1 回ずつ増えるためである。使い切った起動を除くのは、すぐには打たれないためである。実行中か区切りで止めた計画では、オーガナイザーが「起動に失敗した」のリクエストを閉じるまで打たれない。中止した計画では `_fail` がリクエストを書かないので、その耐久ワークフローの間は打たれず、`cancel_failed` で終えた後に `ndf lanes run <計画名>` を打ち直すと試し直す。今の読み直しで打った起動と、起動して作業の始まりを待つ起動は残す。上限の待ちは失敗に数えないので次の読み直しで打ち直し、起動できた起動はラッパーが動いているためである。`_candidates` は、作るどの起動の手にもこの値を `Launch.due`（手の比較とキーには含めない）として載せ、`launch_lane` は `lanes_of` へ渡す。こうすると、上限の待ちの内訳の「続きの起動が予定されている」と、耐久ワークフローが実際に打つ起動が食い違わない。続きの起動を使い切ったレーンは、`run_decide.exhausted(state, eligible, due)` が同じ手から `RunState.failed` に入った続きの起動（中止・回答の後の next）のレーンを返し、`_candidates` が `Launch.spent` として載せる。`launch_lane` は `lanes_of` へ渡す。失敗した `/goal` の入れ直しは、`_eligible` が打てる回数で除き、次の読み直しでは `run.py` の生死の判定（`_judge`）も再起動の候補に載せないので、`eligible` には現れない。そのため `exhausted` は、`RunState.failed` の `goal:<スプリントの ID>` を写しの実行中の作業（`Snapshot.running` の スプリントの ID）と照らし、そのレーンも返す。中止した計画では `/goal` を入れ直さないので照らさない。失敗した `/goal` の後に同じスプリントの回答の後の next が起動できていれば、その作業は進行を再開しているので、そのキーを使わない。これを確かめる起動の履歴の走査は、古い `/goal` の失敗を当てる候補がある判定でだけ、判定ごとに 1 回行い、スプリントごとの最後の `/goal` と成功した next の順序を使い回す（`run_decide._resumed`）。作業ごとに履歴を先頭から走査し直すと、起動の候補を作るたびに、対象の作業 1 件につき履歴の全件の走査が 1 回ずつ増えるためである。失敗した `/goal` のキーは、そのレーンに `eligible` の続きの起動（今の回答に対応する next など）が無いときだけ使い、あればその続きの起動のキーで分類する。同じスプリントで前の `/goal` が打ち直しても起動できない失敗で止まり、今の next が打ち直せる失敗で使い切った場合に、古い `/goal` のキーだけでそのレーンを `final` に入れると、リクエストを閉じれば打ち直されるレーンに再開の指示を案内してしまうためである。ただし、いま続きの起動が予定されたレーン（引数の `due`）は返さない。`due` は `_candidates` が `continuing` で求めた値を渡し、`exhausted` は予定の条件を持たない。予定に含める規則を `continuing` の 1 か所に置き、候補の走査を 1 回で済ませるためである。前に `/goal` の入れ直しに失敗したスプリントに回答が載ると、回答の後の next が予定に入る。過去の失敗でそのレーンを使い切ったと数えると、`own_only_split` が自動で進む起動を `reopen` に入れ、オーガナイザーに過去の失敗のリクエストを閉じるよう案内してしまうためである。`exhausted` は、使い切ったレーン（`Exhausted.lanes`）と、そのうち使い切った起動のキーが `RunState.final` に入ったレーン（`Exhausted.final`）を返し、`_candidates` が `Launch.spent` と `Launch.final` に載せる。`launch_lane` は両方を `lanes_of` へ渡す。`exhausted` は、使い切った起動のキーのうち今回の失敗の知らせをまだ書いていないもの（`RunState.unreported` にあるキー）も `Exhausted.pending` として返し、`_candidates` が `Launch.pending` に載せ、`launch_lane` が `lanes_of` へ渡す。区切りで止めた計画では起動の失敗の知らせを再開まで書かないので、閉じて打ち直した起動が再び失敗すると、同じキーの閉じたリクエストは前の失敗のものになる。それを今回の失敗のリクエストとして案内しないためである。中止した計画では、使い切ったレーンはラッパーの稼働や席の有無によらず `spent` に入り、理由の文に中止を打ち直さないレーンとして載る。実行中か区切りで止めた計画では、打ち直せる失敗なら `reopen` に入り、理由の文に「起動に失敗した」のリクエストを閉じるまで打ち直されないレーンとして載る。打ち直しても起動できない失敗（`Exhausted.final`）なら `final` に入り、リクエストを閉じる案内をせず、原因を除いて再開を指示するよう載る。どちらの計画でも、そのレーンの登録簿に別の席が残れば、`reopen` の代わりに `foreign` に入る。席の確かめで断られて使い切ったレーンを予定から外しただけでは、ラッパーが動いていれば `working` に入り、席を直す必要がある状況で `wait` を案内してしまうためである。席を直した後も `working` に戻さず `reopen` か `final` に入れるのは、リクエストを閉じるまで続きの入力が届かないレーンを、作業を終えて枠を空けるレーンと数えないためである。

ハブの `_seated_ok` も、席が残るかを `named_cap.seated` で決め、断るときに `no-seat` を添えるかを `named_cap.held_seat` で決める。`foreign` の判定も同じ関数を使う。そのため、起動の許可が「席が残る」と数えたレーンは、登録が同じならハブの席の照合を通る。席の照合を通っても、ハブはバージョンの混在や起動の前提条件で起動を断ることがあるので、席が残ることは起動の成功を保証しない。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `admitted` | 3 レーンが実行中でラッパーも席も無い計画で上限を 2 にすると、どのレーンの待ちも `own_only` が真、`action` が `raise-cap`、`need_cap` が 3 で、`detail` に「どれもこの計画のレーン」で始まる内訳と「上限を 3 以上へ引き上げるまで起動できない」が載る | ほかの計画のレーンが 1 本でも数えに入れば `own_only` を載せない | 理由 `lock`・`observe` には載せない |
| `own_only_split`・`own_only_detail` | 上限 2 で、作業中 1 本と `bare` 1 本なら `wait`。上限 2 で、`due` 1 本と `bare` 1 本なら `wait`。上限 2 で、`stalled` 1 本と `bare` 1 本なら `recover`。上限 1 で、作業中 1 本と `due` 1 本なら `wait` で、空き枠が 2 本要ると書く。上限 1 で、実行中の作業を持たない停止状態のラッパー 1 本なら、`stray` に入り `raise-cap` でなく `recover` で、ラッパーを止めるだけで枠が空くと書き、文末はほかの作業の完了を待つと読めない文になる（文末の全体を比べる）。上限 1 で、回答待ちの A と B のラッパーがともに動いたまま席が空の計画を中止すると、A と B のどちらの起動でも相手が `blocked` に入り、`wait` でなく `raise-cap`（`need_cap` は 2）。席が残る動作中のラッパーは、続きの起動が予定されていても `working`。席が残り続きの起動が予定された停止状態のラッパーは `due` に入り、`recover` でなく `wait`。内訳を求めても、`count` の後にラッパーの稼働を判定し直さない（判定の回数を差し替えで数える） | 上限 1 で、作業中 1 本と `bare` 2 本なら `raise-cap`、`need_cap` は 3。上限 2 で、`stuck` 1 本と `bare` 1 本なら `recover` でなく `raise-cap`、`need_cap` は 3。上限 1 で、`idle` 1 本なら `wait` でなく `recover`。中止した計画で、上限 1 を占める B の中止の起動が打ち直しの回数を使い切れば、B のラッパーが動いていても席が無くても B は `spent` に入り、`raise-cap`（`need_cap` は 2）で、`ndf lanes run <計画名>` の打ち直しを案内し、再開を案内しない。席を書く前のバージョンの登録は、役と計画が同じなら席が残るに数え、`seat` が null か計画が違えば数えない | 登録簿の席が実行中の行の席と違えば、席が残るに数えない。続きの起動が予定されていれば `foreign` に入り、`blocked` に数えない。対処と `need_cap` の期待値は上の対処表に従う。上限 1 で A が待ち、B が `foreign` なら `resolve-seat`（`need_cap` は 2）。上限 1 で A が待ち、B が `foreign`、C が `bare` なら、B を足して初めて上限を超えるのではなく許可が要る本数だけで超えるので `raise-cap`（`need_cap` は 3）。上限 2 で A が待ち、B が `foreign`、C が作業中なら、B を足しても上限に収まるので `wait`。中止した計画で B が `spent` と `foreign` の両方に入れば、B は要る上限に 1 回だけ数える。席が空の登録は `blocked` に入る。実行中の計画で続きの起動を使い切ったレーンに別の席が残れば、ラッパーが動いていても `working` に入らず `foreign` に入り、`spent` には入らない。理由の文は、先に登録の食い違いを解いてから「起動に失敗した」のリクエストを閉じるよう案内する。同じレーンの登録を有効な席に戻すと、`working` でなく `reopen` に入り、対処は `wait` でなく `recover` で、リクエストを閉じる操作を案内する。続きの起動が打ち直しても起動できない失敗で止まったレーンは `final` に入り、リクエストを閉じる案内をせず、原因を除いても今の `ndf lanes run` の間は打ち直されないと書く。上限 1 で A の起動を塞ぐのが席の残る `final` の B だけなら `raise-cap`（`need_cap` は 2）。上限 2 で A が待ち、B が `bare`、C が `final` で別の席も残るなら、C は `Split.clash_final` に入って `Split.held` に数えず、`resolve-seat` でなく `raise-cap`（`need_cap` は 3）。使い切った起動のリクエストが閉じたものだけなら「閉じたリクエスト <ID>」と書き、`--request <ID>` の `metrics.request.detail` で理由を読む案内を足す。まだ書かれていなければ「リクエストはまだ書かれていない」と書く。上限 2 で A が待ち、B は席が残るが続きの起動が予定されず、C は席が無く続きの起動を使い切っていれば、`recover` の選択肢にリクエストを閉じる操作を含めず、B の再開を含める。`foreign` のレーンは、`PlanLanes.names` があれば計画上のレーンの名前を添えて載る。席を空にすると `reopen` のまま起動の許可が要る本数に入り、`raise-cap`（`need_cap` は 2）。中止した計画で A が中止を待ち、中止の起動を使い切った B だけに別の席が残り、C の中止が予定されていれば、B の席を直すことに加えて、`cancel_failed` で終わった後に打ち直す時期も書く |
| `wait_values` | 理由・本数・上限・対処が同じなら、内訳の名前が入れ替わっても同じ値 | 対処が変われば違う値。上限 1 で A が中止を待ち、B に別の席が残り、C が `bare` のとき、B が `foreign` だけから `foreign` と `spent` の両方に移れば、`raise-cap` と `need_cap: 3` が同じでも違う値。上限 1 で A が中止を待ち、B が `spent`、C が `foreign` の状態から、B が両方に入り C が `bare` に移れば、`foreign_lanes` と `spent_lanes` はどちらも 1 のままでも `clash_lanes` が 0 から 1 に変わるので違う値 | — |
| `run_decide.continuing`・`_candidates` | 続きの起動の手に、続きの起動を打つレーンが載る。1 回の `_candidates` で `_eligible` を 1 回だけ呼ぶ（差し替えで数える） | 中止した計画で、ほかのレーンの中止の起動が打ち直しの回数を使い切れば、そのレーンを `due` に載せず `spent` に載せる。実行中の計画で B の `/goal` の入れ直しが失敗して使い切られれば、その手は候補に無くても、実行中の作業のスプリントの ID と照らして B を `spent` に載せる 。前に `/goal` の入れ直しに失敗した B のスプリントに回答が載れば、B を `due` に載せ、`spent` に載せない。B の回答の後の起動が打ち直しても起動できない失敗で止まれば、B を `spent` と `final` の両方に載せる | — |

## 判断（`progress/plan/run_decide`）

満たす決定: 決定 3・4、受け入れ条件 3・6・7・8・12

### 型の変更

どの新しい項目も既定値を持ち、前のバージョンの記録の辞書から作れる。

| 型 | 足す項目（既定値） | 中身 |
| --- | --- | --- |
| `Observe` | `settled: tuple[str, ...] = ()` | 済んだ指示の `<ID>:<番号>`。読み直しはこれらを分類しない。形は、今の `spent`（読み直しの引数。起動し直しを済ませた作業を `<ID>:<番号>` の文字列で持つ並び）と同じである |
| `Snapshot` | `works`（空の並び）。今ある項目の `state` と `wakeable` は、`with_recovery` が判定の後の読みの値に置き換える | 指示のある実行中の作業。1 件は `{lane, row, sid, seq, awaiting, answered_seq, kind}`。`lane` はレーン名、`row` は作業のキー、`sid` は子の ID、`seq` は指示の番号（どれも設計書の「今の姿」にある）、`answered_seq` は最新の回答の番号、`kind` は分類の結果。どれも `_recovering` の 1 回の読みから作る |
| `Launch` | `recovery: bool = False`・`seatless: bool = False`・`capped: str = ""` | `recovery` は指示による起動し直し。`goal` を持つ場合のキーは `recover:<ID>`、ほかのキーは今と同じ。`seatless` は、席の指定を打たず起動の許可から打つ起動。`capped` は、そのキーが `RunState.capped` にあるときの、前の上限の待ちの比べる値（`machine.wait_values`）。中止した計画の `run.log` の行を、待ちの値が変わったときだけ足すために使う。`detail` を比べると、内訳の名前が入れ替わるだけで行が増えるので使わない |
| `Withdraw` | `reason: Optional[str] = None` | リクエストを閉じる理由。`withdraw_report` へ渡す。None は今と同じ「動き出した」 |
| `RunState` | `handled`・`forgotten`・`seatless`・`capped`・`released`（空） | `handled` と `forgotten` は、済んだ指示と、前の記録を忘れた指示の `<ID>:<番号>`。`seatless` は `no-seat` で断られた起動のキー。`capped` は、レーン数の上限（理由 `machine-lanes`）の待ちが続いている指示による起動し直しのキーと、最後に確かめた待ちの比べる値（`machine.wait_values`）の組。`released` は、`capped` から外したキーと、外した理由の文の組。上限の待ちの知らせを閉じるまで持つ |

### 関数の仕様

| 関数 | 種類 | 責務 |
| --- | --- | --- |
| `with_recovery` | 新設 | `with_recovery(snap, rec: Recovered) -> dict`。スナップショットに `rec.works` を載せる。`rec.ended` の子の ID の項目を `answered`・`relaunch`・`running` から除く。`answered` は `rec.answered` の子の ID の項目を差し替え（None なら除き）、まだ無い項目は足す。差し替えた後の `answered` は、`rec.lanes` のレーンの順に並べ直す。今の `_launches` は、各並びを計画のレーンの順のまま候補にするので、末尾に足すと回答の後の起動の順が変わるためである。1 レーンが持つ実行中の作業は 1 つなので、レーンの順で並びが決まる。`snap.state`（計画の状態）を `rec.state` に、`snap.wakeable`（起動できる未着手の作業）を `rec.wakeable` に置き換える。分類と候補の選択が同じ計画の状態を使うためである。`wakeable` を判定の前の読みのまま残すと、判定の間に `ndf lanes stop` で区切り停止した計画でも、今の `_candidates` が未着手の作業を候補にする。ほかの項目は変えない |
| `_settle` | 新設 | 読み直しの直後に呼ぶ。`kind` が `done` の指示を `handled` に足す。`lost` で `forgotten` に無い指示は、下の記録を忘れて `forgotten` に足す。ただし、`noticed` のキーのうち、止まりのリクエストがスナップショットの `stall_requests` に開いているものは残す。開いたリクエストがその止まりを表し続けるので、同じ止まりのリクエストを 2 件開かないためである。最後に、`capped` のキーのうち、この読み直しのスナップショットから作れる起動のキー（`_skip` を当てる前の、続きの起動と起動し直しの候補のキー）に無いものを外し、理由「起動の対象が無くなった（作業が終わったか、新しい回答で起動が置き換わった）」と組にして `released` に足す。上限を待つ間に作業が完了したり、新しい回答で `next:<ID>:<回答の番号>` が変わったりすると、古いキーの起動はもう打たれず、`_after_launch` では外れないためである |
| `_candidates` | 変更 | 指示があって済んでいない作業は、今ある 3 つの起動の候補（回答の後・目標の再設定・中止）を除く。`lost` の作業には、起動し直しの候補を 1 つ足す。どの候補も、キーが `seatless` にあれば `Launch.seatless` を真にし、キーが `capped` にあれば `Launch.capped` にその比べる値を載せる |
| `_after_launch` | 変更 | `recovery` の起動が成功したら、その指示を `handled` に足す。結果が `no_seat` ならキーを `seatless` に足し、起動に成功したら外す。続きの起動（`act.continues`。回答の後の起動・`/goal` の入れ直し・中止させる起動で、指示による起動し直しかどうかを問わない）と `recovery` の起動の結果が理由 `machine-lanes` の待ちなら、キーと待ちの本体の比べる値（`machine.wait_values`）を `capped` に置く（既にあれば値を差し替える）。続きの起動は席が無いときだけ起動の許可を通るので、理由 `machine-lanes` の待ちを返すのは席の無い起動だけである。行を始める起動（未着手の行から起動する手）は、今と同じに `capped` に置かず、知らせも作らない。理由 `lock`・`observe` の待ちでは `capped` を変えない。上限を確かめ直せなかっただけで、上限の待ちが解けたとは分からないためである。この間の今の状態は `ndf lanes status` が示す（「起動し直しを待つレーンの表示と中止の途中の知らせ」の `machine_waits`）。ほかの結果では `capped` から外し、確かめた理由と組にして `released` に足す。理由は、成功なら「起動した」、確かめで打たなかった結果なら「ラッパーが既に動いていた」、失敗なら「起動に失敗した: <`detail`>」である。キーを新しく `capped` に置き、計画が実行中か区切り停止なら、上限の待ちの知らせ（`Report`。種類は止まりと同じ `lane_stalled`、キーは `capped:<起動のキー>`、本文は `detail` と、「`ndf lanes status <計画名>` を実行し、レーン <レーン> の `machine_wait` を確かめてください」という案内。`<計画名>` と `<レーン>` には実際の計画の名前とレーンの名前を埋める）を `unreported` に置き、そのキーを `noticed` に足す。`capped` にあるキーでは、待ちの値や内訳が変わっても、`lock`・`observe` の待ちを挟んで上限の待ちに戻っても置かず、開いている同じ知らせを使い続ける。中止した計画では置かない（`run.log` の行は `launch_lane` が書く） |
| `_notice_stalls` | 変更 | 起動し直しの候補を実行できるレーンは、止まりを知らせない（今の `relaunching` に足す）。上限の待ちは `_after_launch` が置く知らせが受け持つので、`capped` にあるレーンも同じに知らせない。`CONTINUE_PREFIXES` に `recover:` を足し、起動し直した直後の読み直しでも知らせない |
| `_withdrawable` | 変更 | `_withdrawable(state, snap)`。キーが `capped:` で始まるリクエストは、生死の判定の止まりと照らさず、元の起動のキーが `released` にあれば、その理由で閉じる。`released` にも `capped` にも無ければ、理由「上限の待ちの記録が無い」で閉じる。`released` のキーは、閉じた後か、開いた上限の待ちの知らせが無いと分かった読み直しで外す。ほかの止まりのリクエストは今と同じに閉じ、加えて、同じレーンの上限の待ちの知らせが `unreported` にあれば、理由「上限の待ちの知らせに置き換えた」で閉じる。`_after_observe` は閉じる手を知らせより先に打つので、古いリクエストを閉じてから上限の待ちの知らせを開く。前のバージョンの記録は `capped` と `released` が空なので、操作の列は変わらない |
| `_reportable` | 変更 | 区切りで止めた計画では、今の止まりに加え、`forgotten` に指示を持つ作業の続きの起動（`recover:`・`next:`・`cancel:`・`goal:`）の `launch_failed` も返す。前のバージョンの記録は `forgotten` が空なので、操作の列は変わらない |
| `_observe` | 変更 | `handled` を `Observe.settled` に載せる |
| `decide` | 変更 | 読み直しの結果で、`_reopen_closed` の後に `_settle` を呼ぶ |

忘れるとは、判断の状態（`RunState`）の該当の項目から、そのキーの値を取り除くことである。取り除く項目とキーは次のとおりである。`history` は変えない（目標の再設定の起動の回数の元である）。

| 項目 | 中身 | 取り除くキー |
| --- | --- | --- |
| `launched` | 起動済みの印 | 下の「起動のキー」 |
| `waits` | 起動の期限の数え | 同上 |
| `tried` | この回の読み直しで打ったか | 同上 |
| `failed` | 失敗の回数を使い切ったか、打ち直しても起動できない失敗になったキー（`_fail`） | 同上 |
| `final` | 打ち直しても起動できない失敗のキー。リクエストを閉じても打ち直さない（`_reopen_closed`） | 同上 |
| `attempts` | キーごとの起動の失敗の回数（`RunState.count`）。打った総数ではなく、上限の待ちは数えない | 同上 |
| `unreported`・`reported` | 起動の失敗のうち、まだ知らせていないもの・知らせたもの | 同上 |
| `noticed` | 知らせた止まりの印 | そのレーンと作業の止まりのキー。ただし、そのキーの止まりのリクエストが開いていれば取り除かない |

起動のキーは、次のとおりに取り除く。`next:` のキーは回答の番号ごとにあるので、前方一致で取り除く。

- `next:<ID>:` で始まるキー（実際のキーは `next:<ID>:<回答の番号>`）は、すべて取り除く
- `cancel:<ID>`・`goal:<ID>`・`recover:<ID>` は、該当する `<ID>` のキーを完全一致で取り除く

起動し直しの候補は次のとおりである。`_candidates` が除くのは起動の候補だけで、起動の期限の数え方（`_tick_waits`）は今と同じである。起動し直しの候補にも、今の `_skip`（起動済み・この回の読み直しで打った・失敗の回数が尽きた）を当てる。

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
| `_settle`・`_candidates` | 3 種類の起動し直し。消えた作業の前の記録を 1 回だけ忘れる。止まりのリクエストが開いている止まりの `noticed` は残る | 同じ指示の 2 回目の「消えた」では忘れない。最初が持ち越しで後から消えた指示は、消えた読み直しで忘れる。持ち越しの間は候補が無い。1 作業の候補は 1 つ。中止した計画の `done` は、中止させる起動の回数を増やさない | `works` が空なら状態も候補も変わらない |
| `_after_launch` | 成功で指示が済み、再び消えても同じ指示では起動しない | 起動の待ちと失敗は指示を残す。失敗の回数が尽きた後、「起動に失敗した」のリクエストを閉じれば打ち直す。`no_seat` の結果でキーが `seatless` に入り、次の候補は `Launch.seatless` が真になる。成功で `seatless` と `capped` から外れ、`released` に理由「起動した」が入る。上限の待ちは `attempts` を増やさない。`machine-lanes` の次に `lock`・`observe` の待ちが返っても `capped` から外れず、知らせも閉じない。その次に `machine-lanes` が返っても知らせを足さない（閉じる手も開く手も出ない）。回答の後の起動し直し（生死の判定が止まりとしないレーン）の上限の待ちでも知らせが置かれる。同じキーの 2 回目の上限の待ちでは、`detail` が変わっても知らせを足さない。中止した計画では知らせを置かない | — |
| `_settle`（上限の待ち） | — | 上限を待つ間に作業が完了した読み直しで、キーが `capped` から外れ、理由「起動の対象が無くなった…」で `released` に入る。新しい回答で `next:<ID>:<回答の番号>` が変わった読み直しでも、古いキーが外れる | `capped` が空なら状態は変わらない |
| `_notice_stalls`・`_withdrawable`・`_reportable` | 起動し直す予定のレーンは知らせない | 尽きたレーンは知らせる。`capped` にあるレーンも止まりとしては知らせない。上限の待ちの知らせは、キーが `released` に入った読み直しで、その理由を載せた `Withdraw` で閉じる。上の 2 つの場合（作業の完了・新しい回答）も閉じる。`capped` にある間は止まりが消えても閉じない。同じレーンの止まりのリクエストが開いていれば、上限の待ちの知らせより先に閉じる。理由 `lock`・`observe` の待ちでは知らせない。区切り停止でも指示を受けた作業の `launch_failed` を返し、指示の無い作業の分は今と同じに返さない | — |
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
| `_log_recovery` | 新設 | `_log_recovery(spec, lane, name, work: str, reason: str) -> None` | `record_dir(cwd, plan) / RUN_LOG` へ、設計書の「非機能の実現方式」の、起動し直しに成功したときの形の 1 行を足す |
| `_log_capped` | 新設 | `_log_capped(spec, lane, name, work: str, detail: str, values: str) -> None` | 同じ `run.log` へ、設計書の「非機能の実現方式」の、中止させる起動が上限を待つときの形の 1 行を足す。`values` は待ちの本体の `machine.wait_values` で、行にはその SHA-256 の先頭 12 文字を待ちの値の要約として載せる（`read_seen` が知らせのキーに使う）。`values` が空なら、待ちが解けたときの形の行を足し、`detail` に確かめた結果（「起動した」など）を載せる |
| `write_report` | 変更 | 同じ | キーが `capped:` で始まる知らせは、計画を読み直すのと同じトランザクションで、種類が `lane_stalled` で同じキーの開いたリクエストを探す。あれば書かずにその ID を返す。リクエストを書いた後、耐久ステップの結果を記録する前にプロセスが止まると、同じステップが再実行されるので、同じ上限の待ちのリクエストを 2 件開かないためである。ほかの知らせは今と同じに書く |
| `withdraw_report` | 変更 | `withdraw_report(conn, plan_id, request, lane_name, reason: Optional[str] = None)` | 閉じる理由を引数で受ける。`None` なら今と同じ「レーン <名前> が動き出した」。上限の待ちの知らせを閉じるときは、`_withdrawable` が `Withdraw.reason` に載せた理由（「起動した」「ラッパーが既に動いていた」「起動に失敗した: <理由>」「起動の対象が無くなった（…）」「上限の待ちの記録が無い」のどれか）を渡す。どれも確かめた事実だけを書き、枠が空いたとは書かない。上限の待ちの知らせに置き換える止まりのリクエストを閉じるときは「上限の待ちの知らせに置き換えた」を渡す。`Withdraw` に閉じる理由の項目（既定は None）を足して渡す |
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
| 1 | `act.recovery` かつ `act.seatless` が偽。打つ直前にラッパーの一覧を読み直せない | 打たず、`ok: False`（起動の失敗に数える） |
| 2 | `act.recovery` かつ `act.seatless` が偽。期待する名前のラッパーが動いている | 打たず、`ok: True`。`run.log` に書かない |
| 3 | 続きの起動で、`act.seatless` が偽 | 今と同じに席を指定して打つ（`--seated`）。打つ前に `installed_entry` で導入先を 1 回選ぶ |
| 4 | 3 の返りが `no_seat`、または `act.seatless` が真 | 次の 4a で打つ。4b〜4e は、4a の中で当たる場合の扱いである。`act.seatless` が真なら 3 を打たない（`_after_launch` が前の読み直しの `no_seat` を `seatless` に覚えている） |
| 4a | 起動の許可 | `machine.admitted`（レーン数の上限の判定）を通し、`--seat <席>` は付けたまま `--seated` を外して打つ。上限なら起動の待ちにする。3 の返りが `no_seat` だった場合は、4a の結果（待ち・成功・失敗）のどれにも `no_seat: True` を載せる。`launch.replace` には、3 で選んだ導入先（`entry`）を渡し、選び直さない。3 を打っていなければ、`go` の中で `replace` を呼ぶ直前に導入先を 1 回選ぶ |
| 4b | 一覧の読み方（`act.recovery` のとき） | 置き換えの起動の前に、`machine.admitted` が引数の `listed` で読んだ一覧を使い、1・2 と同じに確かめる。`listed` に渡す関数が読んだ値を覚え、`go` と、4e で呼ぶ `seated` の関数が同じ値を使う。`act.seatless` が真の起動では、1・2 を別に行わず、この一覧を起動の直前の確かめにも使う。`ndf relay ls` は 1 回の起動で 1 回だけ打つ |
| 4c | 一覧を読めなかったとき | `listed` が一覧を読めず、`go` が呼ばれれば、打たず `ok: False`（失敗に数える）にする |
| 4d | 自分の計画だけで上限に当たるとき | `machine.admitted` が `go` を呼ばず `waiting`（理由 `OBSERVE`）を返した場合は、その待ちをそのまま返し、失敗に数えない（設計書の「起動の直前の確かめ」） |
| 4e | `act.seatless` が真で、許可が読んだ一覧の登録に席が戻っているとき | 運用担当が登録を実行中の作業の席に戻すと、`seatless` に覚えたキーの続きの起動は、ハブの席の照合を通るようになる。そこで `machine.admitted` は、一覧を読んだ後、上限の判定の前に、そのレーンの登録が `named_cap.seated`（ハブと同じ関数）で席が残るかを確かめる。残れば上限の判定をせず、3 と同じに `--seated` で打つ（引数 `seated` で受けた関数を呼ぶ。導入先は 4a と同じに 1 回だけ選ぶ）。`act.recovery` のときは、`seated` で受けた関数も `go` と同じに、4b の一覧で 1・2 の確かめをしてから打つ。期待する名前のラッパーが既に動いていれば打たず、`ok: True` を返す。耐久ワークフローがこのステップを再実行しても、既に起動した conductor を置き換えないためである。一覧は 4a が読む 1 回を使い、`ndf relay ls` を増やさない。返りが成功なら、`_after_launch` が今と同じにキーを `seatless` から外す。返りが `no_seat` なら、`seated` の関数を呼んだ同じ `machine.admitted` の呼び出しが `no_seat` を受け、そのまま上限の判定へ進む。判定で起動が許可された場合だけ `go` を呼ぶ。席付きの起動が `no_seat` を返し、上限に当たった場合は、追加の `ndf relay spawn`（席なしの起動 `go`）を呼ばずに、上限の判定が返した理由 `machine-lanes` の待ちをそのまま返し、失敗に数えない。この場合の `ndf relay spawn` は、先に打った席付きの起動の 1 回である。待ちに内訳と対処を付けるかは、ここで決めず `over_cap` の仕様に従う。`over_cap` が内訳と対処を付けるのは、数えたレーンがすべて自分の計画のものであるときだけで、別の計画のレーンや手動の会話が枠を使っていれば付けない。4e では一覧を読めているので、一覧を読めなかったときの理由 `OBSERVE` の待ち（4d）とは別のものである。中止の起動なら、この待ちは手順 6 の `_log_capped` の対象になる。`machine.admitted` を呼び直さないので、上限の判定には 4b の一覧（`listed` に渡す関数が覚えた値）を使い、`go` には 4e で選んだ導入先を渡す。`ndf relay ls` も導入先の選択も増えない。キーは `seatless` に残る。確かめないと、席が戻ったレーンも上限の判定へ進み、同じ計画のレーンだけで枠が埋まっていると再開できない |
| 5 | `act.recovery` で `ndf relay spawn` を打ち、成功した（確かめで打たなかった場合は含まない） | `_log_recovery` を呼ぶ |
| 6 | `act.cancel`（指示による起動し直しかどうかを問わない）。4a の許可が理由 `machine-lanes` の待ちを返し、その本体の `machine.wait_values` が `act.capped` と違う（`act.capped` が空の場合を含む） | `_log_capped` を呼ぶ。中止した計画にはリクエストを書けないので、計画を再開せずに待ちの理由を残す。オーガナイザーへは、この行を `ndf lanes wait` が読んで知らせる（「起動し直しを待つレーンの表示と中止の途中の知らせ」の `read_seen`）。待ちの値が同じ読み直しでは、内訳の名前が入れ替わっても書かない |
| 7 | `act.cancel` で `act.capped` が空でなく、結果が待ち（理由 `machine-lanes`・`lock`・`observe`）でない（起動した・確かめで打たなかった・失敗した） | `_log_capped` で待ちが解けた行を足す。`read_seen` が、中止の起動が通った作業の古い待ちを返さないためである |

どの順で返る結果も、`ok` と `detail`（文字列）を持つ。今の `_after_launch` は、成功の結果でも `detail` を読むためである。確かめで打たなかった結果の `detail` には、打たなかった理由（一覧を読めない・ラッパーが既に動いている）を書く。

### 異常系の処理

| 関数 | 失敗 | 扱い | 利用者に見える出力 | 再実行 |
| --- | --- | --- | --- | --- |
| `_recovering`・`_sprint_state` | 記録か一覧を読めない | 分類は `carry` | なし | 次の読み直し |
| `_log_recovery` | 追記できない（`OSError`） | 標準エラーに警告して続ける（起動は済んでいる） | `run` のログ | 打ち直さない |
| `_log_capped` | 追記できない（`OSError`） | 標準エラーに警告して、待ちの結果を返す | `run` のログ | 次の読み直しで、待ちの値が変わっていれば書く |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 結果 |
| --- | --- | --- |
| `_recovering`・`_observed_state`・`_sprint_state` | `read_snapshot`・`liveness.judge_lanes`・`probes`・`progress/run` の `read`・`is_live` | 工程の処理の確かめは `ndf progress wait` と同じ `read`・`is_live` を使う（`progress/run` は `progress/plan` を読まないので、依存の輪はできない）。ラッパーの一覧は `probes` を使う。生死の判定は条件を当てる順と結果の区分が違うので、分類は `classify` で行う |
| `_log_recovery`・`_log_capped` | `detach` の `RUN_LOG`・`record_dir` | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_recovering`・`_sprint_state` | 3 レーンの分類 | 全レーンが回答の後の続きを待つ計画と中止した計画でも、`wrappers()` を 1 回呼んで一覧を確かめる。生死の判定が一覧を読んだ読み直しでは、`ndf relay ls` を 2 回打たない（差し替えで数える）。指示の無い作業と `settled` は調べない。生死の判定がリリース承認のリクエストを開いた場合も持ち越す。分類は CLI を打たず GitHub を読まない。判定の間に回答が載ってリクエストが閉じた作業は、`awaiting` が真で、新しい `answered_seq` を持つ。分類が `done` の作業も、`Snapshot.answered` はこの読みの回答の番号を持ち、この読みで回答の後の続きを待たない作業は含まない。判定の前の読みで回答済みだった指示のある作業が判定の間に終わると、`Snapshot.answered` から外れ、続きの起動の候補が出ない。判定の前の読みに指示のある実行中の作業が無ければ読み直さず、スナップショットは今と同じになる。判定の間に初めての指示が書かれた場合も、その読み直しでは分類せず、次の読み直しで分類する。`_targets` は `settled` にある指示と、指示の無い作業を返さない。順 1〜3 で決まる作業は、`observed` に無くても `_sprint_state` を呼ばない。順 4 まで進む作業のうち、`observed` が `wait_timeout`・成功・承認ゲートの回答待ちの作業は `_sprint_state` を呼ばず、ほかの停止・結果なし・`observed` に無い作業は呼ぶ | 一覧が読めない・記録が読めない |
| `write_report` | 上限の待ちの知らせを 1 件開く | 同じ `capped:` のキーの開いたリクエストがあれば、書かずにその ID を返す（同じステップの再実行を差し替えで再現する）。閉じたリクエストは照合しない | 計画が終わっていれば今と同じに None |
| `first_input` | 起動し直しと、指示を受けた作業の回答の後の入力は引き継ぎを持つ | 指示の無い回答の後と中止は持たない | 今と同じ `Unsupported` |
| `launch_lane` | 起動し直しと `run.log` の 1 行 | 動いていれば打たず行も足さない。`no_seat` から上限で `waiting`。席なしの打ち直しは導入先を選び直さない。`act.seatless` の起動は席の指定を打たず、許可が待ちを返せば `ndf relay spawn` も `installed_entry` も呼ばない（差し替えで数える）。ただし 4e で、許可が読んだ一覧の登録に席が戻っていて、席付きの起動が `no_seat` を返し、その後の上限の判定で待ちになる場合は、`ndf relay spawn` は席付きの 1 回だけで、席なしの起動は呼ばない（差し替えで数える）。`act.seatless` の起動でも、許可が読んだ一覧の登録に実行中の作業の席が戻っていれば、上限に当たる数でも `--seated` で打ち、`ndf relay ls` は 1 回だけ打つ。`act.seatless` が真の起動し直しは、許可を通って起動するときも待つときも、`ndf relay ls` を 1 回だけ打つ（一覧の読み取りを差し替えで数える）。`act.seatless` が真で、許可が読んだ一覧に期待する名前のラッパーがあれば打たず `ok: True`。指示による起動し直しで `act.seatless` が真のとき、許可が読んだ一覧で登録に席が戻り、期待する名前のラッパーも動いていれば、4e の `seated` の関数も打たず `ok: True` を返し、`ndf relay spawn` を呼ばない（差し替えで数える）。打たなかった結果も `detail` を持ち、`_after_launch` へ渡せる | 中止した計画の中止させる起動し直しが上限で待てば `run.log` に 1 行足し、同じ `detail` の待ちが続く読み直しでは足さず、`detail` が変われば足す。一覧が読めない起動し直しは打たない。起動の許可の中で一覧が読めず、自分の計画だけで上限に当たる場合は、`waiting`（理由 `OBSERVE`）を返して失敗に数えない。上限に収まる場合は打たずに失敗に数える |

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

## 起動し直しを待つレーンの表示と中止の途中の知らせ（`progress/plan/__init__`・`wait`）

満たす決定: 決定 6、受け入れ条件 12・13

中止した計画にはリクエストを書けないので、中止させる起動し直しが上限を待つことを、利用者とオーガナイザーへ別の経路で届ける。利用者には `ndf lanes status` で、いま中止を待っているレーンと理由を示す。同じ表示は、実行中の計画で指示による起動し直しを待つレーンにも出し、上限の待ちの知らせが開いたまま上限を確かめ直せない間の今の状態を示す。切り離して実行している計画のオーガナイザーには、`ndf lanes wait` が待ちの発生を知らせる。どちらも計画を再開しない。

### 関数の仕様

| 関数 | 種類 | 責務 |
| --- | --- | --- |
| `machine_waits` | 変更 | 起動し直しを待つレーンも、未着手から起動できるレーンと同じ数え方で判定する。起動し直しを待つレーンとは、実行中の作業を持ち、耐久ワークフローがその作業の続きの起動を打つ（計画が中止か、作業に再開の指示がある（`LaneRow.recovery_seq` が 0 より大きい）か、回答の後の next を待つ（`LaneRow.awaiting_next`））レーンのうち、読んだラッパーの一覧で、期待する名前の登録が無いか席が空のもの（起動し直しが起動の許可を通るレーン）である。ラッパーが動いているかでは除かない。続きの起動は、ラッパーが動いていても、登録が無いか席が空なら `no-seat` で断られ、起動の許可を通って上限を待つためである。続きの起動の対象とする条件（計画の中止・再開の指示・回答の後の next）は、`run_decide` が起動の手を作る条件と同じにする。待つレーンの `machine_wait` に `relaunch: true` を載せ、計画が中止なら `cancel: true` も載せる。理由 `lock` の待ちもそのまま載る。一覧を読めないときは、期待する名前のラッパーが動いているかも席があるかも分からないので、起動し直しを待つレーンを一覧から見分けない。代わりに、上限の待ちの知らせ（キーが `capped:` で始まる開いたリクエスト）があるレーンと、中止した計画で実行中の作業を持つレーンに、理由 `observe` の待ちを `relaunch: true` を付けて必ず載せる。自分の計画の本数で上限を超えなければ、`detail` は「ラッパーの一覧を読めないので、上限の待ちが続いているかを確かめられない」とする。こうすると、知らせを読んで `status` を見たオーガナイザーは、上限の待ちが解けたのか一覧を読めなかったのかを、`machine_wait` が無いか `observe` かで見分けられる。ほかのレーンは、今と同じに一覧が無いまま自分の計画の本数で判定する。`over_cap` には自分の計画（`lanes_of` の値）と読んだ一覧を渡し、`machine_wait` には待ちの本体（同じ計画のレーンだけの待ちなら `own_only`・`action`・`need_cap` を含む）に `detail` を足して載せる。上限の待ちの知らせの本文は開いた時点のままなので、今の内訳と対処は、知らせが案内するこの読み取りで返す。ほかの計画を読む条件は「判定するレーンがあり、一覧を読めたとき」にする。今の `status` が読む一覧をそのまま使い、`ndf relay ls` を増やさない |
| `read_seen` | 変更 | 計画が中止で、実行中の作業が残る間は、`ended` を偽にする。このとき、計画の記録の保存先の `run.log` を読み、中止させる起動が上限を待つ行と待ちが解けた行（設計書の「非機能の実現方式」の形）をレーンと作業のキーごとに最後の 1 行にまとめる。まとめた行のうち、次の 2 つをどちらも満たすものだけを、今も中止が上限で待っている作業として返す。1 つ目は、最後の行が上限を待つ行であること（待ちが解けた行なら返さない）である。2 つ目は、`read_seen` が既に読んだレーンの順番表で、その作業がまだ実行中であることである。中止を終えた作業や、中止の起動が通った作業の古い待ちを、途中から `ndf lanes wait` を実行したオーガナイザーへ知らせないためである。返す作業ごとに、`capped:<レーン>/<作業のキー>/<待ちの値の要約>` を止まりのキーとして `stalls` に、行の待ちの理由を知らせの本文に載せる。待ちの値の要約は、行に載る `machine.wait_values` の SHA-256 の先頭 12 文字である。キーに待ちの値を含めるので、同じ作業の待ちが `wait` から `raise-cap` に変わると新しいキーになり、最初の知らせを受け取った側（`known_stalls` に前のキーを持つ側）にも届く。本数や上限が同じまま内訳の名前だけが入れ替わっても `run.log` の行は増えないので、キーも変わらない。実行中の作業が残っていても、実行のキーのロックを待たずに試して取れたとき（`ndf lanes run` が動いていない）は、`ended` を真にする |
| `done`・`report` | 変更 | `done` は、今の止まりと同じに、`known_stalls` に無い `capped:` のキー（待ちの値の要約を含む）が出たら返す。`report` は、そのキーの待ちの理由を `items` に載せ、要約を「中止の途中: 上限待ち <N>」にする |

`run.log` とロックを読むのは、中止した計画に実行中の作業が残るときだけである。どちらも手元のファイルの読み取りで、CLI を起動しない。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `machine_waits` | 中止した計画で、席の無いレーンが上限で待てば `machine_wait`（`relaunch: true`・`cancel: true`）が載る。実行中の計画で、指示のある作業の席の無いレーンが上限で待てば `relaunch: true` だけが載る。同じ計画のレーンだけで待つレーンの `machine_wait` に今の `detail` と `action` が載り、知らせを開いた後に枠を占めるレーンのラッパーが消えれば、次の `status` で `action` が変わる | 実行中の計画で、回答の後の next を待つ作業の席の無いレーンが上限で待てば `relaunch: true` が載る。上限 1 で、席の無い A とラッパーが動いたまま席が空の B の計画を中止すると、A に `machine_wait`（`relaunch: true`・`cancel: true`）が載り、B にも載る。席のあるレーン（席を指定して起動する）は、ラッパーが動いているかにかかわらず載せない。続きの起動が予定されていない作業のレーンは今と同じに載せない | 一覧を読めなければ、上限の待ちの知らせがあるレーンと、中止した計画で実行中の作業を持つレーンに理由 `observe`・`relaunch: true` が載り、自分の計画の本数で上限を超えなくても載る。ほかのレーンは今と同じに自分の計画の本数で判定する |
| `read_seen`・`done`・`report` | 中止の途中で上限を待つ行が `run.log` に足されると、`wait` がそのレーンと理由を返す | 同じキーを `known_stalls` に渡せば返さない。A の中止が終わり B の中止だけが残れば、`known_stalls` を渡さなくても A の待ちを返さない。最後の行が待ちが解けた行の作業は返さない。同じ作業の待ちの対処が変わって行が足されれば、前のキーを `known_stalls` に渡しても返す。実行中の作業が無くなれば `ended` が真。`ndf lanes run` が動いていなければ（ロックを差し替える）`ended` が真 | `run.log` が無いか読めなければ、上限待ちの知らせを載せずに今の判定を続ける |

## リレーハブとラッパー（`domains/relay`）

満たす決定: 決定 6・7、受け入れ条件 13・14

### 関数の仕様

| 関数 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `_seated_ok` | 変更 | 同じ | ハブが起動を断るとき、登録簿にそのレーンの行が無いか、行の席が空なら、`{"refusal": "no-seat", "name": <名前>}` を載せる。別の席で断る場合は項目を載せない。`seat` のキーが無い行の扱いは今と同じ |
| `settled` | 新設 | `settled(read: Callable[[], list[Running]], first: list[Running], major: int, deadline: float, clock, sleep) -> list[Running]` | `read` は、現行バージョン（11.x）の保存先のラッパーだけを返す関数（`registry.running`）である。`first` は呼び出し側が待たずに読んだ最初の結果で、`major` は自分のメジャーバージョンである。結果に `major` と違うメジャーバージョンの記録があれば、読み直さずに、その結果からバージョンの無いものを除いた一覧を返す。`hub_decide.mixed` は渡された一覧のバージョンの無いラッパーを旧い NDF として断りの理由に載せるので、除かないと、起動の途中の同じバージョンのラッパーまで止める対象として案内されるためである。違うものが無く、バージョンの無いものがあれば読み直す。どちらも無くなるか期限になれば、最後の結果をそのまま返す |
| `spawn`・`restart` | 変更 | 同じ | `registry.running`（現行バージョンの保存先）と `registry.legacy_running`（10.x の保存先）を 1 回ずつ読み、この 2 つの一覧を混在の判定と本数の判定で共有する。保存先を読み直すのは、版が未記録のラッパーを待つときの現行バージョンの保存先だけである。`spawn` は、断ることが混在の判定の前に決まる要求（同じ名前で動いているラッパーへの置き換えでない起動と、`_seated_ok` が断る続きの起動）を、版を待たずに断る。起動できない要求がハブの排他を待ちで占め、後続の停止要求を止めないためである。混在の判定（`registry.version_mix`）は、10.x の一覧から置き換え対象の名前（`spawn` は置き換えのときだけ）を除き、残りがあれば待たずに `mixed` で断る。残りが無ければ、現行バージョンの一覧から置き換え対象の名前を除いて `settled` の `first` に渡す。`settled` に渡す読みも、置き換え対象の名前を除いた一覧を返す。待つ期限は、1 回の要求で共通の 1 つである。待つ間はハブの排他を持ったままである（設計書の決定 7）。`version_mix` は判定と一緒に、置き換え対象を除く前の一覧（現行バージョンの保存先は最後に読んだもの）を返す。対象が動いているか（`restart` と `spawn` の `target`、`_await_exit`）と本数の上限（`_own_count`・`_over_cap`）は、この一覧で判定する。待つ前の一覧では、待つ間に版を記録したラッパーが本数に入らず、上限が 1 本でも 2 本目が起動するためである。対象を除いた一覧を使わないのは、`restart` が動いている対象を止めず、同じ名前の tmux セッションが残って起動に失敗するためである。`spawn` は、待った後の一覧で同じ名前のラッパーが動いていれば、置き換えでない限り断る |
| `_launch` | 変更 | 同じ | `_preflight` の後、tmux を起動する前に、対象のラッパーのロックを待たずに取り、取れたら同じ名前の状態ファイル（`wrapper.json`）を消してからロックを放す（無くてもよい）。取れなければ、同じ名前のラッパー（直接打った `ndf relay run --name` など）が動いているとして、状態ファイルを消さずに `refused` で断る。ハブの排他は直接の起動と共有しないので、空いていることの確認と削除を同じロックの下で行わないと、動いている会話の状態ファイルを消すためである。保存先のディレクトリが無ければ何もしない |
| `run` | 変更 | 同じ | ロックの直後に状態を `running`（セグメントなし）で書き、`spawn` と同じ順（旧版のロック、判明済みのメジャーバージョンの不一致、版が未記録のラッパーの読み直し）で混在を判定する |

- 旧い NDF 10.x のラッパー（`legacy_running` が返す一覧）は、いつもバージョンが無い。`all_running` は 2 つの一覧を結合するので、`Running`（名前とバージョン）からは保存先を区別できない。そのため `settled` には渡さず、呼び出し側が分けて読む
- `hub_decide.mixed` は変えない。期限の後もバージョンの無いラッパーは、今の条件で旧い NDF として断られる。違うメジャーバージョンが判明して待たずに断るときは、`settled` がバージョンの無いラッパーを除いた一覧を渡すので、断りの理由には不一致を確かめたラッパーだけが載る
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
| `settled`・`spawn`・`restart` | 2 回目の読みで記録が現れて通る | 10.x のロックは待たない。違うメジャーは断る。違うメジャーの記録と版が未記録のラッパーが同じ保存先にいれば、読み直さず（`sleep` を呼ばず）に断り、断りの理由には違うメジャーのラッパーだけが載る。置き換え対象の記録は待たない。`restart` は、版が未記録の対象が動いていれば、`settled` を通った後も対象を止めてから起動する。同じ名前の旧版のラッパーだけが動くとき、置き換えは断らない。対象以外の旧版が動けば待たずに断る。同じ名前の前の起動の状態ファイルが残っていれば、起動の前に消える | 上限まで記録が無ければ断る（時計は差し替える） |
| `run` | 状態を書いた後に混在を判定する | 同じメジャーは通る | 違うメジャーは断る |
| `_seated_ok` | 行なし・席が空は `no-seat` | `seat` のキーの無い行は今と同じ | 別の席は項目なし |

## 開発ループ（`domains/loop`）

満たす決定: 決定 8、受け入れ条件 2

### 関数の仕様

| 関数 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `start` | 変更 | `start(state, c, ttl, row=None, takeover: bool = False) -> Decision` | `takeover` で別のセッションが持つ期限内のオーナーのキー（開発ループを書き換える権利）を取るのは、`row` があるときに限る。さらに、ループが `row` の作業に結び付いているか、どの作業にも結び付いていないことが要る |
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
  1. `ndf lanes status` と開いているリクエストで、持ち越し（回答待ち・工程の処理が動いている・記録か一覧を読めない）を除く。席が無いレーンがレーン数の上限に当たると、枠が空いた読み直しで自動で起動する。待ちが続く間は「レーンが止まった」のリクエストに、開いた時点の待ちの理由（稼働中の本数と上限）が載る。今の内訳と対処は、リクエストの案内どおり `ndf lanes status <計画名>` を実行し、そのレーンの `machine_wait`（`detail`・`action`）で確かめる。回答の後のレーンの起動し直しも同じである。中止した計画（`ndf lanes stop --now` の後）では、リクエストを書けないので、`ndf lanes status` のレーンの `machine_wait`（`cancel: true`）が、いま中止を待っているレーンと理由を示し、`ndf lanes wait` が上限待ちの発生を知らせる。オーガナイザーが枠の使い方を決めるのは、次の 2 つの場合である
     - ほかの計画や手で起動した会話が枠を使っている: 別のレーンや実行環境への割り当てを見直す
     - 待ちの理由に「どれもこの計画のレーン」とある: 枠を使っているのは同じ計画の別のレーンなので、待つか、停止したレーンを復旧するか席が残るレーンを再開するか、上限を引き上げるかを、`ndf lanes status <計画名>` の `machine_wait` の対処（`action`）と理由の文に従って決める。一覧を自分で照合する必要は無い。理由の文には、起動に要る空き枠の数と、数えたレーンの内訳が、ラッパーの名前（`ndf relay ls` の `name` と同じ）で載る。登録の食い違いを確かめる必要があるレーンには、計画上のレーンの名前も添える。内訳の分け方と見分け方は、写さずに設計書の[「席が無い続きの起動」](./issue-4575-design.md#席が無い続きの起動)の表を指す。手順書には、対処ごとに次の操作を書く

       - `wait`: 理由に「<本数> 本が作業を終えると起動できる」とあるので、待てばよい。停止状態のラッパーでも、席が残り続きの起動が予定されたレーンは自動で起動されるので、復旧は要らない
       - `recover`: 作業中のレーンと予定された起動だけでは足りない。理由の文に載るレーンに応じて、次のどれかを行う
         - 停止状態で席が残るレーン: `ndf relay ls` の `reason` を読んで復旧する。上限の判定を経ずに続きを起動できる
         - 停止状態で実行中の作業が無いレーン: `ndf relay stop <名前>` でラッパーを止める。止めた時点で枠が空き、復旧も再開も要らない
         - 席が残るが続きの起動が予定されていないレーン: 実行中か区切りで止めた計画では、`ndf lanes start <計画のファイル>` で再開を指示する。中止した計画では再開しない
         - 続きの起動を使い切り、「起動に失敗した」のリクエストを閉じるまで打ち直されないレーン: 実行中か区切りで止めた計画だけに載る。理由の文には、計画上のレーンの名前、打ち直す起動のキー、対応するリクエストの ID が載る。リクエストが開いていれば、計画を止めたままその理由を読んで原因を除き、その ID を `ndf lanes request close` で閉じる。閉じると耐久ワークフローが続きの起動を打ち直す。同じレーンに古い `/goal` の失敗のリクエストも開いていることがあるので、理由の文に載る ID で閉じる対象を選ぶ。区切りで止めた計画で、理由の文に「リクエストはまだ書かれていない」とあれば、再開した後に開くので、再開してから閉じる。理由の文がこの操作を選択肢に挙げるのは、席が残るレーンがあるときだけである。席の無いレーンは、閉じた後の打ち直しも起動の許可で待つので、いまの上限では枠が空かない
         - 続きの起動が打ち直しても同じになる失敗で止まり、リクエストを閉じても打ち直されないレーン: 実行中か区切りで止めた計画だけに載る。原因（上限の設定が読めない、など）は「起動に失敗した」のリクエストの理由で確かめる。理由の文に載るリクエストの ID で対象を選ぶ。区切りで止めた計画でも、再開の指示を受けた作業の失敗は止めている間に知らせる（`_reportable`）ので、再開しなくても読めることがある
           - 理由の文に「リクエスト <ID>」とあれば、そのリクエストは開いている。計画を止めたまま理由を読み、原因を除く
           - 理由の文に「閉じたリクエスト <ID>」とあれば、そのリクエストは閉じていて、計画を再開しても開き直されない。`ndf --output-format=json lanes status <計画名> --request <ID>` を実行し、`metrics.request.detail` で、記録した失敗の原因を読む。既定のテキスト表示では `detail` が切れるので、JSON で読む。読んだら原因を除く
           - 区切りで止めた計画で、理由の文に「リクエストはまだ書かれていない」とあれば、再開した後に開くので、再開してから理由を読み、原因を除く

           この PR の版では、原因を除いても今の `ndf lanes run` の間は打ち直されず、このレーンは枠を占め続ける。そのため、理由の文はこのレーンを起動の許可が要る本数に数え、`recover` の選択肢に挙げない。足りなければ `raise-cap` の手順で上限を引き上げる。`start` が実行中の計画に再開の指示を書く版（「開始」の単位）からは、原因を除いた後、ラッパーが動いていれば `ndf relay stop <名前>` で止め、`ndf lanes start <計画のファイル>` で再開を指示する。耐久ワークフローは消えたレーンとして前の起動の記録を忘れ、起動し直す
       - `raise-cap`: 理由に「上限を <本数> 以上へ引き上げるまで起動できない」とあり、同じ値が `need_cap` に載るので、レーン数の上限をその値以上へ引き上げる。待っても復旧しても枠は空かず、`ndf lanes stop --now` で中止しても、中止させる起動も同じ枠を使うので解けない。中止の起動を使い切ったレーンが載っていれば、上限を引き上げた後、`ndf lanes run` が `cancel_failed` で終わってから `ndf lanes run <計画名>` を打ち直すと、中止を試し直す。中止した計画は `ndf lanes start` を受け付けないので、再開では試し直せない
       - `resolve-seat`: 登録簿に別の作業の席が残るレーンが枠を占めている。そのレーンの続きの起動は、上限を変えても席の確かめで断られる。`ndf relay` には登録簿の席を書き換えるコマンドが無く、`ndf relay stop` も登録簿の行を消さないので、オーガナイザーはその場で席を直さない。次の手順で運用担当へ引き継ぐ
         1. 理由の文の「登録の食い違いを確かめる必要があるレーン」には、ラッパーの名前と計画上のレーンの名前が「<ラッパーの名前>（計画のレーン <レーンの名前>）」の形で並ぶ。`ndf relay ls` で、そのラッパーの名前（一覧の `name`）の行を探し、登録上の席（`seat`）を読む
         2. 対処を選ぶために実行した `ndf lanes status <計画名>` の結果のうち、1 のレーンの名前に一致する行から、実行中の作業のキー（`rows` のうち実行中の行のキー）を読む。ラッパーの名前の読める部分は長さの上限で切り詰められることがあるので、名前の見た目で行を対応づけない。`ndf lanes status` は打ち直さない。打ち直すと、引き継ぎ 1 回ごとに `ndf lanes status` とその中の `ndf relay ls` が 1 回ずつ増え、実行中のレーンごとに `ndf progress wait` も 1 回増えるためである。登録上の席が実行中の作業と違うことは、起動の許可が理由の文で判定済みなので、ここで照合し直さない
         3. 計画名、ラッパーの名前、計画上のレーンの名前、登録上の席、実行中の作業のキー、待ちの理由の文を記録し、登録の修正を運用担当へ依頼する。依頼から修正までに作業が進んでいることがあるので、登録を直す直前に今の実行中の作業を確かめ直すことは、運用担当の手順に含める
       - 運用担当が登録を直した後は、起動の許可が修正後の内訳で対処を決め直すので、次の待ちの理由の文に従う。別の席が残るレーンが複数あり、その一部だけを直した場合は、残りのレーンのために次の対処も `resolve-seat` のことがある
         - 登録を実行中の作業の席に戻した場合: 続きの起動が予定されていたレーンは、上限の判定を経ずに続きを起動できるので（席が無いと断られて席の指定を外していたレーンも、起動の許可が読む一覧で席が戻ったことを確かめ、席を指定した起動に戻る）、上限を変えなくても、次の待ちの理由が示す `wait` か `recover` の対処で起動できるようになる。続きの起動を使い切ったレーン（実行中か区切りで止めた計画）は、席を戻しただけでは打ち直されない。次の待ちの理由に「起動に失敗した」のリクエストを閉じるまで打ち直されないレーンとして載るので、`recover` の手順どおりにリクエストを閉じる。打ち直しても同じになる失敗で止まったレーンは、席を戻しても枠が空かないので、理由の文は席を戻す前から起動の許可が要る本数に数えている（`resolve-seat` の対象に含めない）。席を戻した後も、上の「続きの起動が打ち直しても同じになる失敗で止まり」の箇条の手順で理由を読んで原因を除き、この PR の版では足りない枠を `raise-cap` の手順で上限の引き上げで賄う。中止した計画では、`ndf lanes run` が `cancel_failed` で終わった後に `ndf lanes run <計画名>` を打ち直す
         - 登録の席を空にした場合: そのレーンは起動の許可が要るレーンに変わる。次の対処は、席を戻した場合と同じに修正後の内訳で決まるので、次の待ちの理由の対処に従う。別の席が残るレーンをすべて空にしたときは、許可が要る本数が `need_cap` と同じになり、次の待ちは `raise-cap` になる。一部だけを空にしたときは、残りの別の席のために `resolve-seat` が続くことがある。たとえば上限 2 で A が待ち、B と C に別の席が残るとき、B の席だけを空にすると、許可が要るのは A と B の 2 本で上限に収まるが、C を足すと超えるので `resolve-seat` のままである。この例の C は、続きの起動が予定されているか、打ち直せる失敗で続きの起動を使い切ったレーンである。C の登録を実行中の作業の席に戻せば、続きの起動が予定されていた C は上限 2 のまま続きを起動するので、作業を終えて枠を空けるのを待てる。打ち直せる失敗で使い切った C は、`recover` の手順どおりにリクエストを閉じれば、上限 2 のまま打ち直される。C が打ち直しても同じになる失敗で止まったレーンなら、C は席を戻しても起動し直せず枠を占め続けるので、理由の文は C を席の有無によらず起動の許可が要る本数に数える。B が続きを起動する予定で別の席を持つ場合、B の席が残る間は、許可が要るのは A と C の 2 本で、B を足すと上限 2 を超えるため `resolve-seat` になる。B の席を空にした後は、A・B・C の 3 本が許可を要するため `raise-cap`（要る上限 3）になる。C の席も空にしても、A と B と C の 3 本が起動の許可を要することは変わらないので、上限を 3 以上にする必要がある。続きの起動を使い切ったレーンは、次の待ちの理由の対処で起動できるようになった後に、前の箇条と同じにリクエストを閉じるか、原因を除いて再開を指示するか、`ndf lanes run <計画名>` を打ち直す
       - 登録が直るまでに、待っているレーンを起動したい場合: 上限を `need_cap` 以上に変更した後も、残りのレーンが必要な数の枠を空けるまで、次の待ちの理由が示す待機や復旧を続ける。別の席が残るレーンの登録の修正は、上の引き継ぎで別に進める
       - `raise-cap` の理由に登録簿に別の作業の席が残るレーンが載っていれば、そのレーンも登録が直るまで枠を占めるので、`need_cap` はその本数を含む。打ち直しても同じになる失敗でも止まったレーンは、席を戻しても枠が空かないので、起動の許可が要る本数に数えられ、理由の文は残りの別の席のレーンを「それ以外に」と書き分ける。上の `resolve-seat` と同じ手順で運用担当へ引き継ぐ。理由の文で追加の本数として示された別の席が残るレーン（`Split.held`）の登録をすべて実行中の作業の席に戻すと、理由の文が示す小さい上限で足りる。打ち直しても同じになる失敗でも止まったレーン（`Split.clash_final`）の登録だけを戻しても、必要な上限は変わらない。登録の席を空にした場合は、そのレーンも起動の許可が要るので、`need_cap` の値のまま引き上げが要る。中止の起動を使い切ったレーンが別の席も持つときは、登録が直ってから、`ndf lanes run` が `cancel_failed` で終わった後に `ndf lanes run <計画名>` を打ち直す
  2. `run.log` で、起動の失敗や例外が出ていないかを読む
  3. どれにも当たらなければ、NDF の更新の前から動いている `ndf lanes run` を疑う（指示を読まない）。計画名と NDF の版は別のリポジトリでも同じになりうるので、次の 3 つをすべて確かめたプロセスだけを止め、`start` を打ち直す。1 つでも確かめられなければ止めない
     1. `ps -eo pid,args` の完全な引数で、`lanes run` の後の計画名が対象の計画名と一致する（`--instructed` などの引数を除いて照らす。名前の一部だけの一致は数えない）
     2. そのプロセスの作業ディレクトリ（`/proc/<pid>/cwd`）で `git rev-parse --path-format=absolute --git-common-dir` が返すディレクトリが、対象のリポジトリで同じコマンドが返すディレクトリと同じである
     3. 引数の中の NDF の保存先のパスから読んだバージョンが、この変更を含むバージョンより前である
- 開いたままのリクエストを確かめる。回答済みの質問と、前の「起動に失敗した」は `ndf lanes request close` で閉じる（自動では閉じない。閉じるまで計画は完了しない）。回答の後の起動が上限を待つ場合も、枠が空いた読み直しで自動で起動する。`ndf lanes wait` が「回答の後に続けていない」を知らせ続ける。オーガナイザーが枠の使い方を決めるのは、上の 1 の 2 つの場合だけである。リリース承認のリクエストは回答せずに閉じず、承認しない場合も `ndf lanes release` で回答する
- 「セッションの切り替え」の `start` の記述を「実行中の計画では指示を書く」へ直し、`ndf lanes stop` と `ndf relay stop` の説明に、`start` を打つと戻ることを書く
