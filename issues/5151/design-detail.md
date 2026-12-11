# 並列開発計画: 待機レーンを同時実行の上限に数えず、待機を出るときだけ上限の判定を通すための詳細設計（#5151）

元の設計書: [issue-5151-design.md](design.md)

## モジュールマップ

触るファイルだけを並べる（`*` は新設）。パスの頭の `plugins/ndf/` は省く。

```text
src/ndf/
├── core/
│   └── durable_locks.py          起動の排他（admit.lock）の取り方を machine.py から移す
├── progress/
│   ├── lane/
│   │   ├── types.py              PlanView・LaneRow に待機の記録と受領の記録を足す
│   │   ├── fold.py               standby_left・standby_returned・standby_tried・row_resumed の中身を畳む
│   │   ├── waits.py              standby_of（待機の唯一の判定）
│   │   ├── machine.py            PlanLanes・Count・count・over_cap・admitted・standby_seats
│   │   ├── launch.py             Seat.standby・--standby・resume_commands の --act/--answered
│   │   └── __init__.py           record_resumed に act・answered を足す
│   └── plan/
│       ├── run_acts.py           待機を出る手 Leave
│       ├── run_snapshot.py       写しの standby
│       ├── run_state.py          その周に待機を出る手が上限で待ったか
│       ├── run_decide.py         Leave を作り、並べ、結果を反映する
│       ├── deliver_decide.py     待機レーンの返送を Leave へ回す
│       ├── deliver.py            leave_line・受領でだけ閉じる close_delivered
│       ├── run.py                leave_standby（耐久ステップ）と写しの standby
│       ├── status_view.py        standby・machine-total・metrics.machine.standby/total
│       ├── cli.py                ndf lanes seats の standby・row resumed の --act/--answered
│       └── cli_parser.py         row resumed の引数
└── domains/relay/
    ├── keep_cache.py             reusable（返送の直前のキャッシュの寿命の判定）
    ├── signals.py                回答の要求と結果の attempt・require_cache・cache-expired・取り下げ
    ├── wrapper_answer.py         子を止める直前のキャッシュの確かめ
    ├── wrapper.py                wrapper.json の answer_features
    ├── seats.py                  ndf lanes seats の standby を読む
    ├── cli.py                    --standby・--require-cache・--withdraw・通常の起動の排他
    └── hub.py                    要求の standby を本数から引く
contracts/
├── workflow/progress.json        事象 standby_left・standby_returned・standby_tried
└── limits/parallel-machine.standby.json *  倍率 2
```

依存の向き: `progress.plan` → `progress.lane` → `core`、`domains.relay` → `core` の一方向で、循環は無い。中継は計画のパッケージを読み込まず、`ndf lanes seats` の子プロセス（`relay/seats.py`）と要求の `standby` だけでつながる（決定 6）。起動の排他は計画と中継の両方が取るので、両方が読める `core/durable_locks.py` に置く（決定 4 の「通常の起動」）。

分け方の理由: 待機の判定は DB を読まない純粋な関数として `waits.py` に置き、許可・`ndf lanes seats`・`ndf lanes status` が同じ関数を読む（決定 1・I1）。数える側（`machine.py`）は判定の結果だけを受ける。耐久ワークフローの判断（`run_decide.py` と切り出した `run_*`・`deliver_decide.py`）は今のとおり純粋な関数で、記録の書き込みと外部コマンドは耐久ステップ（`run.py`）だけが行う。待機を出る手は、今の `Launch` と `Deliver` の両方の性質（許可・予約・返送か起動・照合）を持つので、別の手 `Leave` にして 1 つの耐久ステップで打つ。`Launch` に旗を足して分岐させると、`launch_lane` と `deliver` の両方に予約と照合の分岐が入り、失敗の数え方が 2 か所に分かれるためである。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `src/ndf/core/durable_locks.py` | 変更 | マシンの起動の排他の場所と取り方を持つ | 無し（標準ライブラリ） | モジュール | 新設: `admit_lock_path`・`admit_lock`・`AdmitBusy` |
| `src/ndf/progress/lane/types.py` | 変更 | 畳み込みの型に待機の記録と受領の記録を足す | `ndf.core` | `PlanView`・`LaneRow`・`StandbyMark`・`Wait`・`Standby` | 新設: `StandbyMark`・`Wait`・`Standby`。変更: `PlanView.standby_marks`・`PlanView.standby_tries`・`LaneRow.resumed_acts`・`Request.delivered_seq`（最後の `answer_delivered` の番号） |
| `src/ndf/progress/lane/fold.py` | 変更 | 計画とレーンの事象を畳む | `types.py` | モジュール | 新設: `_fold_standby`・`_fold_tried`。変更: `_row_from`（`row_resumed` の中身） |
| `src/ndf/progress/lane/waits.py` | 変更 | 待機の唯一の判定 | `types.py` | モジュール | 新設: `standby_of`・`covering`・`acted`・`_approval_waits`・`_phase_wait` |
| `src/ndf/progress/lane/machine.py` | 変更 | マシン全体の稼働中の数と残りうる数を数え、許可する | `waits.py`・`launch.py`・`ndf.core.durable_locks` | `PlanLanes`・`Count` | 新設: `standby_seats`・`total_cap`・`recounted`。変更: `lanes_of`・`count`・`over_cap`・`waiting`・`held_seats`・`machine_seats`・`admitted`。削除: `admit_lock`・`LockBusy`・`LOCK_PATH`（`durable_locks` へ移す） |
| `src/ndf/progress/lane/launch.py` | 変更 | 起動の引数を組む | `ndf.core` | `Seat` | 変更: `Seat`・`replace`・`resume_commands` |
| `src/ndf/progress/lane/__init__.py` | 変更 | レーンの行の記録を書く | `fold.py` | モジュール | 変更: `record_resumed` |
| `src/ndf/progress/plan/run_acts.py` | 変更 | 耐久ワークフローの手の型 | 無し | `Leave` | 新設: `Leave` |
| `src/ndf/progress/plan/run_snapshot.py` | 変更 | 判断が読む写し | 無し | `Snapshot` | 変更: `Snapshot.standby`・`Snapshot.waiting` |
| `src/ndf/progress/plan/run_state.py` | 変更 | 判断の状態 | `run_snapshot.py` | `RunState` | 変更: `RunState.standby_waited`・`RunState.unreceived` |
| `src/ndf/progress/plan/run_decide.py` | 変更 | 次の手を決める | `run_acts.py`・`run_snapshot.py`・`run_state.py`・`deliver_decide.py` | モジュール | 新設: `_leaves`・`_leave_limit`・`_after_leave`。変更: `_launches`・`_recoveries`・`_candidates`・`_assignable`・`_fail`・`_reopen_closed`・`decide` |
| `src/ndf/progress/plan/deliver_decide.py` | 変更 | 返送の手を決める | `run_acts.py`・`run_snapshot.py` | モジュール | 変更: `_deliveries` |
| `src/ndf/progress/plan/deliver.py` | 変更 | 返送の入力を組み、受領でリクエストを閉じる | `lane`・`launch.py` | モジュール | 新設: `leave_line`・`withdraw_attempt`。変更: `answer_line`・`_received`・`close_delivered`・`to_wrapper` |
| `src/ndf/progress/plan/run.py` | 変更 | 耐久ステップ（記録と外部コマンド） | `machine.py`・`deliver.py`・`launch.py` | モジュール | 新設: `leave_standby`・`_reserve`・`_send_leave`・`_reconcile`・`_return_reservation`。変更: `snapshot_of`・`launch_lane`・`_relaunch`・`_retry_without_seat`・`_perform` |
| `src/ndf/progress/plan/status_view.py` | 変更 | `ndf lanes status` の表示 | `machine.py`・`waits.py` | モジュール | 変更: `machine_waits`・`_lane_items`・`_plan_metrics` |
| `src/ndf/progress/plan/cli.py` | 変更 | `ndf lanes` の入口 | `machine.py`・`lane` | モジュール | 変更: `_cmd_seats`・`_row_resumed` |
| `src/ndf/progress/plan/cli_parser.py` | 変更 | `ndf lanes` の引数 | 無し | モジュール | 変更: `row resumed` の引数 |
| `src/ndf/domains/relay/keep_cache.py` | 変更 | キャッシュの寿命の判定 | `ndf.adapters.transcript` | `CacheLeft` | 新設: `reusable`・`CacheLeft` |
| `src/ndf/domains/relay/signals.py` | 変更 | ラッパーとの受け渡しのファイル | 無し | モジュール | 新設: `withdraw_answer`・`write_attempt`・`attempt_state`・`attempt_result`。変更: `write_answer`・`write_answer_result`・`read_answer_signal`・`read_answer_result`・`ANSWER_RESULTS` |
| `src/ndf/domains/relay/wrapper_answer.py` | 変更 | 回答の受け渡し | `signals.py`・`keep_cache.py` | `AnswerSteps` | 新設: `_cache_alive`。変更: `_on_answer`・`_stop_for_answer`・`_answer_result`・`_answer_failed` |
| `src/ndf/domains/relay/wrapper.py` | 変更 | ラッパーの状態を書く | `registry` | `Wrapper` | 変更: `_write_state`（`answer_features`・`child_pid`） |
| `src/ndf/domains/relay/seats.py` | 変更 | `ndf lanes seats` を読む | 無し | `Seats` | 変更: `Seats`・`read` |
| `src/ndf/domains/relay/cli.py` | 変更 | `ndf relay` の入口 | `hub.py`・`seats.py`・`signals.py`・`ndf.core.durable_locks` | モジュール | 新設: `_under_admit_lock`。変更: `_lane_seats`・`_hub`・`_answer`・`_wait_result`・`_parser` |
| `src/ndf/domains/relay/hub.py` | 変更 | 要求を処理し本数の上限で断る | 無し | モジュール | 新設: `_standby`。変更: `_over_cap`・`_spawn_admitted`・`restart` |
| `contracts/workflow/progress.json` | 変更 | 計画の事象の契約 | 無し | — | 事象 `standby_left`・`standby_returned`・`standby_tried` |
| `contracts/limits/parallel-machine.standby.json` | 新設 | 生きているラッパーの枠の倍率（既存の項目 `factor`） | 無し | — | — |

## `lane/waits.py` の `standby_of`

満たす決定: 決定 1、受け入れ条件 1・2・7・8・12、不変条件 I1・I2

分け方の理由: 決定 1 の「判定は `waits.standby_of` の 1 つの関数が持つ。DB を読まない」による。待ちの 2 種類（フェーズの待ちと承認の待ち）は集め方が違うので、それぞれを 1 つの内部関数にし、`standby_of` が覆いの記録と突き合わせる。フェーズの待ちが解けたかは、今の `held_waits`（解けていない待ちの一覧）をそのまま使う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `standby_of` | `src/ndf/progress/lane/waits.py` | 新設 | `(view: PlanView, lanes: Lanes, lane: str) -> Standby` | 1 つのレーンの覆われていない待ちと、そのうち解けた待ちを返す。待ちが空なら待機レーンでない |
| `covering` | `src/ndf/progress/lane/waits.py` | 新設 | `(view: PlanView, lane: str, wait: Wait) -> Optional[StandbyMark]` | 待ちを覆う予約を返す。そのキーの最後の記録が `standby_left` ならその記録で、`standby_returned` が最後なら覆われていないので None。覆いの判定はこの関数だけが持ち、`standby_of` とリクエストを閉じる判定（`deliver._received`）が呼ぶ |
| `acted` | `src/ndf/progress/lane/waits.py` | 新設 | `(row: LaneRow, mark: StandbyMark, key: Optional[str] = None) -> bool` | 行が予約の手のキーを持つ `row_resumed` を記録したかを返す。`key` を渡すと、`answered` にそのキーを含む `row_resumed` に限る。行が予約の行（`mark.row`）でなければ偽。予約の受領の判定はこの関数だけが持ち、`standby_of` の受領の判定と `deliver._received` が呼ぶ。`standby_of` は、これに加えて回答を渡した記録（`answer_delivered`）でも受領とみなす。リクエストを閉じる判定は渡した記録を使わない（決定 4） |
| `_phase_wait` | `src/ndf/progress/lane/waits.py` | 新設 | `(view: PlanView, lanes: Lanes, lane: str, row: LaneRow) -> PhaseWait`（`PhaseWait = tuple[Wait, bool] \| Literal["none", "unreadable"]`） | 最後の `row_held` が最後の `row_entered` より新しければ、キーが `row_held` の番号の待ちと、解けたか（`held_waits` が空か）を返す。`row_held` を持たない行と、最後の `row_entered` の方が新しい行は `"none"`（正常な待ちなし）。`"unreadable"` は下の異常系だけで返す |
| `_approval_waits` | `src/ndf/progress/lane/waits.py` | 新設 | `(view: PlanView, lane: str, row: LaneRow) -> list[tuple[Wait, bool]]` | そのレーンの、閉じていない承認ゲートの質問（区分が `ndf-gate:` で始まる `lane_question`）とリリースのリクエスト（`lane-release`）を、解けたかと組にして返す。解けたかは種類ごとに別の項目で決める。質問は `Request.answer` に記録があれば解けた。リリースのリクエストは、まとめたリリースの結果が入る `Request.release` に記録があれば解けた |

- `standby_of`
  - 事前条件: `view` と `lanes` は同じ読み取りの写しである
  - 事後条件: スプリントの行が実行中でないレーン、開発ループの行のレーンは空の `Standby` になる。`Standby.waits` は `view.standby_marks` で最後の記録が `standby_left` のキーを除いた待ちで、`Standby.released` はそのうち解けた待ち。`Standby.reserved` は未完了の予約で、`waits`・`released` とは独立に決める。最後の記録が `standby_left` のキーのうち、受領の記録（予約より後の `answer_delivered`（`Request.delivered_seq` が `standby_left` の番号より大きい）か、その予約の `act` を持ち `answered` にキーを含む `row_resumed`。フェーズの待ちは同じ `act` の `row_resumed`）が無いキーがあれば、そのキーの `standby_left` の `StandbyMark` をそのまま返す（`act` と、予約したときの `covers` の全体を持つ）。無ければ None。予約で待ちがすべて覆われたレーンは `waits` が空でも、`reserved` があれば予約の続きの対象になる。`Standby.unresumed` は、どのキーも受領したが、予約の `act` を持つ `row_resumed` の無いキー（画面へ渡しただけの承認）を持つ `standby_left` で、写しはラッパーが消えたときだけこれを引き継ぐ手にする
  - 副作用: 無し

未完了の予約は、`view.standby_marks` を走査し、レーンが同じで、実行中の行の `standby_left` が最後の記録になっているキーから求める。走査するのは計画全体の `standby_marks` で、ほかのレーンのキーと終わった行のキーも含む。そのため、1 周で調べるキーの件数は、判定するレーン（スプリントの行が実行中で、フェーズの待ちを解釈できるレーン）の数と、計画全体の予約のキーの数の積になる。終わった行の予約の記録は計画を閉じるまで減らないので、性能を確かめるときは、終わった行の予約が多い計画も対象に含める。（レーン, 行）ごとの索引を別に持たないのは、下の表の 613 事象の計画の実測で、索引を作る費用が走査で省ける費用を上回ったためである（2026-12-10。計画の読み込み 1 回ごとに、畳み込み `fold_plan` を 1 回と、レーンごとの `standby_of` を呼ぶ想定で測った）。

| 計画 | 事象の数 | 畳み込みの中央値（索引なし → あり） | 全レーンの予約の判定（走査 → 索引） | 索引の追加メモリ |
| --- | --- | --- | --- | --- |
| 6 レーン・終わった行がレーンごとに 5 本（承認 2 件を予約して戻した） | 73 | 約 350〜600µs → 約 400〜640µs（揺れの幅に収まる） | 約 27µs → 約 11µs | 約 2KB |
| 6 レーン・終わった行がレーンごとに 50 本 | 613 | 約 1.8〜2.1ms → 約 2.4〜2.6ms（+約 0.5ms） | 約 150µs → 約 20µs | 約 2KB |

索引が読み込み 1 回あたりの合計の時間を延ばすと確かめられたのは、613 事象の計画だけである。613 事象の計画では、索引を作る時間の増加（畳み込みで約 0.5ms）が、判定の時間の短縮（全レーンで約 130µs）を上回った。判定は読み込み 1 回につきレーンごとに 1 回だけ呼ぶので、この差はそのまま合計の差になる。73 事象の計画では、畳み込みの時間の差が測定の揺れの幅に収まったので、合計の時間がどちらで短いかは今回の測定では判断できなかった。この設計では索引を追加せず、計画を読み込むたびに作り直す写しは足さない。索引の有無でどちらが速いかは、判定するレーンの数と予約の記録の件数による。予約の記録が増えると、走査する件数と、索引を作るときに畳み込む事象の数がどちらも増えるので、計算量だけではどちらが速いかを決められない。判定の時間が問題になったら、レーンの数によらず、その計画の規模で、畳み込みと全レーンの判定にかかる合計の時間を測り直してから索引を検討する。

承認の待ちを「閉じていないリクエスト」で読むのは、この設計でリクエストを閉じるのが受領と取消だけになるためである（決定 4 の「リクエストを閉じる」）。回答の記録があるかで解けたかを決め、閉じたかで待ちが無くなったかを決めるので、2 つの判定に別の記録を使い、I1 の「回答の後も残る」を満たす。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_phase_wait` | 最後の `row_entered` より新しい `row_held` があるのに、その番号か `held` の中身を解釈できない | 旧い記録・壊れた事象 | 関数の頭 | `"unreadable"` を返し、`standby_of` が「判定に必要な値を欠く」とする。`row_held` を一度も持たない行（`held_seq` が 0）は正常な待ちなしで、`"none"` を返す | 無し | 再実行の必要無し |
| `_approval_waits` | 承認のリクエストの区分（`reason`）が無い | 旧い記録 | 区分の読み | 承認の待ちに数えない | 無し | 同上 |
| `standby_of` | 判定に必要な値を欠く | 上の 2 つ | 2 つの内部関数の返り | 空の `Standby` を返す（待機にせず、多い側に倒して 1 本と数える。I2） | 無し | 同上 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `standby_of` | `row_held` が `row_entered` より新しいレーンはフェーズの待ちを 1 つ持つ。`ndf-gate:` の質問が開いたレーンは承認の待ちを持ち、回答の記録の後も `released` に入るだけで待ちに残る。リリースのリクエストは `Request.release` に結果が入ると `released` に入る（`Request.answer` が空でも） | 同じキーに `standby_left` の後で `standby_returned` があれば覆われていない。`standby_left` だけなら覆われている。待ちが 2 つで片方だけ解けていれば `released` は 1 つ。`row_held` を一度も持たず承認だけを待つ行は、承認の待ちだけを持つ待機レーンになる | 区分の無い質問・`ndf-ask:` の質問・終わった行・開発ループの行・取消したリクエストは待ちにならない。`row_entered` より新しい `row_held` の中身を解釈できない行は空の `Standby` |

## `lane/fold.py`・`lane/types.py`

満たす決定: 決定 1・4、受け入れ条件 9、不変条件 I1・I3

分け方の理由: 決定 1 の「出たことは `standby_left` で書く」と決定 4 の「予約の引き継ぎ」を、畳み込みの型が持つ。覆いはキーごとに最後の記録だけが効くので、`(レーン, 理由, キー)` を鍵にした辞書にする。`row_resumed` の `act`・`answered` は、照合とリクエストを閉じる判定で行ごとに引くので、行の型に持たせる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `StandbyMark` | `src/ndf/progress/lane/types.py` | 新設 | `StandbyMark(kind: str, act: str, row: str, seq: int, at: datetime, covers: tuple[Wait, ...], child: Optional[tuple[int, Optional[int]]] = None)` | 1 件の `standby_left`（`kind="left"`）か `standby_returned`（`kind="returned"`）。`standby_returned` の `cause`（`partial`・`spent`）は `kind` を `returned-partial`・`returned-spent` に分けて持つ。`child` は `standby_left` の `child` を（ラッパーの `pid`, 子の `child_pid`）の組で持つ。予約より前から生きている子を、照合が予約の起動した子と取り違えないために使う |
| `Wait` | `src/ndf/progress/lane/types.py` | 新設 | `Wait(reason: str, key: str)` | 待ち 1 つ（理由は `phase` か `approval`） |
| `Standby` | `src/ndf/progress/lane/types.py` | 新設 | `Standby(waits: tuple[Wait, ...], released: tuple[Wait, ...], reserved: Optional[StandbyMark])` | `standby_of` の返り |
| `PlanView.standby_marks` | `src/ndf/progress/lane/types.py` | 変更 | `dict[tuple[str, str, str], StandbyMark]`（鍵は レーン・理由・キー） | キーごとの最後の覆いの記録 |
| `PlanView.standby_tries` | `src/ndf/progress/lane/types.py` | 変更 | `dict[tuple[str, str], tuple[int, str, Optional[str]]]`（鍵は レーン・予約の `act`、値は 事象の番号・`outcome`・`attempt`） | 予約の手ごとの最後の `standby_tried`。照合が「予約の後に打った試行」を事象の番号で見分けるために使う |
| `LaneRow.resumed_acts` | `src/ndf/progress/lane/types.py` | 変更 | `tuple[tuple[str, tuple[str, ...]], ...]` | `act` を持つ `row_resumed` の（手のキー, 受け取った承認のキー）の並び |
| `LaneRow.resumed_whole_seq` | `src/ndf/progress/lane/types.py` | 変更 | `int`（既定 0） | `act` を持たない `row_resumed`（行全体の再開）の最後の番号。`resumed_seq` は予約を指定した再開でも進むので、予約に覆われない回答を受け取ったかはこの番号で比べる。予約を指定した再開は、予約に載せた回答だけを受け取った記録だからである |
| `LaneRow.unreceived` | `src/ndf/progress/lane/types.py` | 新設 | `tuple[Optional[str], ...]`（既定は空） | 行に載った回答（`row_answered`）のうち、まだ受け取っていない回答のリクエストのキーを載った順に持つ（キーの無い回答は None）。`LaneRow.awaiting_next`（回答の後の再開を待つ行か）は、`resumed_seq` との比較ではなく、これが空でないかで判定する。予約を指定した再開でも `resumed_seq` は進むので、番号で比べると、予約の外の回答を受け取る前に回答待ちが解けたことになり、会話が消えたときに再起動の判断が回答の後の再開経路を選ばないためである |
| `_fold_standby` | `src/ndf/progress/lane/fold.py` | 新設 | `(view: PlanView, ev: model.Event) -> PlanView` | `standby_left`・`standby_returned` の `covers` のキーごとに `standby_marks` を上書きする |
| `_fold_tried` | `src/ndf/progress/lane/fold.py` | 新設 | `(view: PlanView, ev: model.Event) -> PlanView` | `standby_tried` で `standby_tries` の（レーン, `act`）を上書きする |
| `_row_from` | `src/ndf/progress/lane/fold.py` | 変更 | 変えない | `row_resumed` の中身に `act` があれば `resumed_acts` へ足し、`unreceived` から `answered` のキーだけを外す。中身の無い今の `row_resumed` は今のまま `resumed_seq` を進め、`resumed_whole_seq` も同じ番号へ進め、`unreceived` を空にする。`row_answered` は中身の `answer.request` のキーを `unreceived` へ足す |

同じキーに `standby_left` が続いても、辞書の上書きなので 1 つに畳まれる（入出力のコントラクトの「同じキーに `standby_left` が続いても 1 回と畳む」）。

覆いはキーごとに最後の記録が効くので、一部だけ受領した予約は次のように扱う。予約 `act1` が承認 A・B を覆い、A だけを受領したとする。

1. 受領していない B だけを覆う `standby_returned`（`act` は `act1`）を書く。B の最後の記録が `returned` になり、B は `waits` に戻る
2. A の最後の記録は `act1` の `standby_left` のまま残る。A は待ちから外れたままで再送されない。A のリクエストを閉じる判定（`deliver._received`）は、この `act1` と、受領を記録した `row_resumed` の `act1` を突き合わせる
3. 次の周で B だけを覆う新しい `Leave` が作られる。その `Leave.key` は `act1` と違う（`run_decide._leaves` の `seq` に、B の一部受領の `standby_returned`（`cause` が `partial`）の番号を含めるため）。この手を `act2` とする
4. `act2` の試行が尽きると、B だけを覆う `standby_returned`（`act` は `act2`、`cause` は `spent`）を書く。B の最後の記録は `returned-spent` になり、手前の `partial` の番号はもう最後の記録から読めない。そこで次の写しは `seq` を数え直さず、`spent` に（B, `act2`）を載せ、`Leave.key` は `act2` を引き継ぐ（`Leave` の `key` の (2)）。`act2` は `failed` に残るので、失敗の知らせが閉じられるまで手は作られない。閉じた後は同じ `act2` で許可を取り直し、`standby_left`（`act` は `act2`）を書く

このため、`standby_left` の `StandbyMark` は `covers` に予約したときのキーの全体を持ち、`act` で前の予約と対応させる。`standby_returned` の `covers` は、戻すキーだけを持つ。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_fold_standby` | `covers` が配列でない・`reason` が `phase`・`approval` 以外 | 契約の検査を通らない旧い記録 | 畳み込み | 契約（`progress.json`）の検査が書く前に断るので、畳み込みでは形の違う項目を飛ばす | 無し | 飛ばした覆いは無いものとして読む（待機に残る。多い側に倒れる） |
| `_row_from` | `answered` が文字列の配列でない | 同上 | 畳み込み | `answered` を空として `act` だけを載せる | 無し | 受領の記録が無いので、照合は実行し直しへ進む |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_fold_standby` | 2 つのキーを覆う `standby_left` が 2 つの鍵を書く | 同じキーに `left`・`left` は最後の 1 つ。`left`・`returned` は `returned`。A・B を覆う `left` の後に B だけの `returned` なら、A は `act1` の `left`（`covers` は A・B）のまま、B は `returned` | 形の違う `covers` の項目は飛ばす |
| `_row_from` | `--act K --answered A --answered B` の `row_resumed` が `resumed_acts` に `(K, (A, B))` を足す | `act` の無い `row_resumed` は `resumed_acts` を変えない | `answered` が配列でなければ `(K, ())` |

## `lane/machine.py` と `core/durable_locks.py`

満たす決定: 決定 2・3・4・6、受け入れ条件 1〜5・7・10・12、不変条件 I2・I4・I5

分け方の理由: 決定 6 の「数え方を 1 か所に保つ」により、待機レーンの名前は `standby_seats` が作り、許可とハブへ同じ値を渡す。稼働中の数と残りうる数は 1 回の数え上げで同時に出す（`Count` に 2 つを持たせる）。分けて数えると、2 回の数え上げの間に記録が変わり、2 つの判定が別の時点を読むためである。起動の排他は中継の `relay/cli.py` も取るので `core/durable_locks.py` へ移し、計画のパッケージを中継から読まない向きを保つ（決定 4・6）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `PlanLanes` | `src/ndf/progress/lane/machine.py` | 変更 | `PlanLanes(key, lanes, readable, standby: tuple[tuple[str, str], ...] = ())` | 計画のレーンに、待機レーンの（ラッパーの名前, 理由）を足す。理由は、承認の待ちを 1 つでも持てば `approval`、ほかは `phase` |
| `Count` | `src/ndf/progress/lane/machine.py` | 変更 | `Count(total, lanes, unreadable, standby: tuple[str, ...] = ())` と性質 `alive: int` | `total` は待機レーンとそのラッパーを引いた稼働中の数、`standby` は待機レーンの名前、`alive` は `total + len(standby)`（残りうる claude の数） |
| `lanes_of` | `src/ndf/progress/lane/machine.py` | 変更 | 変えない | レーンごとに `waits.standby_of` を呼び、`PlanLanes.standby` を埋める。この呼び出しが、待機レーンを稼働中の数から外す唯一の入口である。実装計画の単位「待機を出る手の判断」（Task 14）で入れ、それより前の単位では `PlanLanes.standby` を空のまま返す（数え方・ハブ・表示の部品は入っても、除外は有効にならない） |
| `count` | `src/ndf/progress/lane/machine.py` | 変更 | 変えない | 読めた計画の待機レーンの名前を、実行中の行のレーンと動いているラッパーの和集合から引いて `total` にし、`standby` に載せる |
| `over_cap` | `src/ndf/progress/lane/machine.py` | 変更 | `(got: Count, limit: int, observed: bool, total_limit: Optional[int] = None) -> Optional[dict[str, Any]]` | 稼働中の数で `machine-lanes` を判定し、`total_limit` があれば続けて残りうる数で `machine-total` を判定する |
| `waiting` | `src/ndf/progress/lane/machine.py` | 変更 | 変えない | 理由 `machine-total` の文と、待ちの中身に `standby`・`total` を足す |
| `total_cap` | `src/ndf/progress/lane/machine.py` | 新設 | `(limit: int) -> int` | 上限 × 倍率を、小数点以下を切り捨てた整数で返す。倍率は `limits.value("parallel-machine.standby", "factor")` で読む。`factor` は `Policy` に既にある数の項目で、上限の設定のスキーマ（`contracts/schemas/limits.schema.json`）が 1 以上の数として検証する。新しい項目は足さない |
| `recounted` | `src/ndf/progress/lane/machine.py` | 新設 | `(own, lane_wrapper, listed, go: Callable[[tuple[str, ...], tuple[str, ...]], dict[str, Any]]) -> dict[str, Any]` | 引き継いだ予約の実行し直し用。`admitted` と同じ `admit.lock` を取り、同じ数え上げで `held`・`standby` を作り、上限の判定と索引の書き込みをせずに `go(held, standby)` を排他を持ったまま呼ぶ。予約したレーンは `standby_left` で待ちが覆われているので稼働中に数えられ、枠を取り直さない |
| `standby_seats` | `src/ndf/progress/lane/machine.py` | 新設 | `(plans: Sequence[PlanLanes], skip: str) -> tuple[str, ...]` | 読めた計画の待機レーンのラッパーの名前（`skip` を除く）を並べる |
| `held_seats` | `src/ndf/progress/lane/machine.py` | 変更 | 変えない | 待機レーンの名前も今のとおり返す（I7。`standby` は `held` の部分集合） |
| `machine_seats` | `src/ndf/progress/lane/machine.py` | 変更 | 返りの `Seated` に `standby: tuple[tuple[str, str], ...]` を足す | `ndf lanes seats` の項目へ理由を載せるため、待機レーンの（名前, 理由）も返す |
| `admitted` | `src/ndf/progress/lane/machine.py` | 変更 | `(own, lane_wrapper, listed, go: Callable[[tuple[str, ...], tuple[str, ...]], dict[str, Any]], where, starts: bool = True) -> dict[str, Any]` | 排他の中で数え、`starts` が真なら `total_cap` の判定も通し、収まれば `go(held, standby)` を排他を持ったまま呼ぶ |
| `admit_lock_path` | `src/ndf/core/durable_locks.py` | 新設 | `(state_dir: Path) -> Path` | `<状態の保存先>/parallel/admit.lock` を返す |
| `admit_lock` | `src/ndf/core/durable_locks.py` | 新設 | `(path: Path, seconds: float, clock: Callable[[], float] = time.monotonic) -> ContextManager[None]` | 今の `machine.admit_lock` を移したもの。`seconds` の間に取れなければ `AdmitBusy` |
| `AdmitBusy` | `src/ndf/core/durable_locks.py` | 新設 | `class AdmitBusy(Exception)` | 今の `machine.LockBusy` を移したもの |

`admitted` の `go` の引数を 2 つにしたのは、`held` と `standby` を同じ数え上げから渡すためである（決定 6）。`starts` は行を始める起動だけが真で、待機を出る手は偽で呼ぶ（決定 3 の「待機を出る手・続きの起動・消えたレーンの起動し直しは、この判定を通らない」）。

- `admitted`
  - 事前条件: `own` は呼び手が同じ周に畳んだ写し
  - 事後条件: 収まれば索引を書き、`go` の結果を返す。`go` の間は排他を持つ（待機を出る手が排他の中で `standby_left` を書くため。I3）
  - 副作用: 排他のファイル・索引のファイル・`go` の外部コマンド

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `admitted` | 上限を超える | 稼働中の数 + 1 > 上限 | `over_cap` | 待ち `machine-lanes` を返す（失敗に数えない） | `ndf lanes status` の `machine_wait` | 次の周で数え直す |
| `admitted` | 残りうる数が枠を超える | `alive` + 1 > 上限 × 倍率（`starts` のときだけ） | `over_cap` | 待ち `machine-total` を返す | 同上 | 同上 |
| `admitted` | 排他を取れない | 別の起動か通常の `spawn` が持つ | `admit_lock` | 待ち `lock` を返す | 同上 | 同上 |
| `total_cap` | 倍率の値が壊れている・無い | 上限の設定の誤り（`factor` が 1 未満・数でない・ファイルに無い） | `limits.value` の `LimitsError` | 今の上限の値の壊れと同じく `final` の失敗にする | `launch_failed` の知らせ | 設定を直すまで実行し直さない |
| `count` | 計画を読めない | DB の障害など | `read_lanes`・`read_indexed` | 待機と読まず、動いているラッパーを 1 本ずつ数える（I2） | 無し | 次の周で読み直す |

倍率の壊れを `final` にするのは、今の上限の壊れ（`NamedCapError`）と同じ扱いにそろえるためである。実行し直しても同じ値を読むので、知らせて止める。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `factor`（倍率） | 設定値 | `contracts/limits/parallel-machine.standby.json` | 2 |
| `TOTAL` | 定数（待ちの理由） | `src/ndf/progress/lane/machine.py` | `"machine-total"` |
| 起動の排他の場所 | 定数 | `src/ndf/core/durable_locks.py`（`admit_lock_path`） | `parallel/admit.lock` |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 複数の計画の耐久ワークフローの起動の許可・待機を出る手、通常の `ndf relay spawn`・`restart` | マシン全体の上限の空き | `admit.lock` の排他ロック（`flock`）。計画は `admitted`・`recounted` の間、中継は `ndf lanes seats` を読む前から結果を受けるか時間切れで返るまで持つ（時間切れの後の扱いは下の「時間切れの後の起動」） | 排他はプロセスが終われば外れる。待機を出る手は排他の中で `standby_left` を書くので、次に数える側は書いた後を読む |

#### 時間切れの後の起動（既知の限界。この設計では扱わない）

この設計では、ハブの結果の待ち時間（`relay.hub-wait`）を過ぎた起動の要求の扱いを変えない。これまでどおり、`hub.submit` は要求のファイルを消して時間切れ（原因 `wait_timeout`）を返し、頼む側はその後に `admit.lock` を放す。

この扱いには次の穴が残る。別のプロセスの `drain` が既に要求を処理していれば、起動は止まらない。そのため、起動したラッパーが一覧に載る前に、後続の許可が同じ空きを使いうる。

この穴は、待機レーンを数えない変更より前からある。今の計画の起動の許可（`admitted`）も、`go` の中の `ndf relay spawn` が時間切れで返れば排他を放す。起動の結果が分からないときに確定させる手段は、次の Issue でまとめて扱う。

- 起動の結果が分からないときの確定（ハブに残った起動の要求、起動の確かめの期限切れの後に残る tmux のセッション、tmux の照会の失敗）: [並列の計画: 取り直しの起動の結果が不明なとき・手動の再起動・期限を越えて生きる手で、席を数え落とすか取り直しが止まる](https://github.com/devbasex/ai-plugins/issues/4103)
- 上の Issue は、利用者の決定（2026-11-22）で、本数の数えをハブの席の予約 1 か所へまとめる中継の分離の設計（[中継を NDF から別のプラグインへ分ける調査と設計](https://github.com/devbasex/ai-plugins/issues/4171)）へ回してある

この設計で時間切れの扱いを変えないのは、レビューで穴が出続けたためである。直そうとすると、ハブの処理の途中で終わった場合の照合・再処理、起動途中の tmux のセッション、停止の要求との分け方、呼び手の中断を、どれもこの設計で決める必要があった。これらは上の Issue の範囲そのものである。

この穴は、待機を出る手の実行し直しで二重の起動も起こしうる。待機を出る手は、時間切れを今の続きの起動の失敗と同じに扱い、同じ予約のまま実行し直す。実行し直す前に照合（`_reconcile`）を通すが、時間切れになった続きの起動の要求について、起動がまだ進んでいると判断できる手がかりは次の 2 つだけである。

- 予約の後に起動した子が一覧に載り、生きている: 照合は処理中と判定し、実行し直さない
- ハブに未処理の要求が残っている: 同じく実行し直さない

照合は、これとは別に、回答の要求・確認待ち（ラッパーの `answer.json`・`answering`）と受領の記録も見る。その扱いは下の「`plan/run.py`・`plan/run_decide.py` と判断の部品」の異常系の表と「分岐の条件と結果」のとおりで、ここでは変えない。

照合が見分けられない間もある。ハブが要求を処理し始めた後、`hub.submit` が時間切れで要求のファイルを消し、子がまだ一覧に載らない間である。この間は、起動の要求も子も見えない。回答の要求・確認待ち・受領の記録も無ければ、照合は実行し直し（`retry`）を選ぶ。時間切れになった先の起動が、実行し直しの後に遅れて子を立ち上げると、実行し直しの置き換えの起動と重なり、一方の会話がもう一方に止められうる。

この設計は、この間の二重の起動を防がない。起動の結果が分からないときの確定（上の #4103）で扱う。そのため実装する人は、時間切れになった起動の要求が進んでいるかを見分ける手がかりとして、上の 2 つのほかに新しいもの（ハブの処理中の印や tmux のセッションの照会など）を足さない。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `standby_seats` | `held_seats` | `grep -n "def held_seats" src/ndf/progress/lane/machine.py` | 同じ形の集め方だが対象（実行中の行か待機か）が違うので、別の関数にする。集合の作り方は同じ書き方にそろえる |
| `total_cap` | `named_cap.read`・`limits.value`・`Policy.factor` | `grep -rn "def read" src/ndf/domains/relay/named_cap.py`・`grep -n "factor" src/ndf/contracts/limits.py contracts/schemas/limits.schema.json` | 倍率は `limits.value(..., "factor")` で読む。`factor` は `VALUE_KEYS` に入る既存の項目で、スキーマが 1 以上を検証する。上限は今の `cap()` を使う |
| `recounted` | `admitted` | `grep -n "def admitted" src/ndf/progress/lane/machine.py` | 排他の取り方と数え上げは `admitted` と同じ内部関数を使い、上限の判定と索引の書き込みだけを外す |
| `admit_lock` | `machine.admit_lock`・`durable_locks.try_flock`・`open_lock_file` | `grep -n "def admit_lock\|def try_flock\|def open_lock_file"` | 今の実装を移し、`try_flock`・`open_lock_file` をそのまま使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `count` | 待機レーンとそのラッパーは `total` に入らず `standby` に入る | 待機レーンのラッパーが消えていても `standby` に入る（I5 の和に残る） | 読めない計画のレーンは待機と読まず数える |
| `over_cap` | `total_limit` が無ければ今の判定 | `alive + 1 == 上限 × 2` は通り、1 つ多ければ `machine-total` | 稼働中で超えるときは `machine-lanes` が先 |
| `admitted` | `go` に `held` と `standby` が渡る | `starts=False` は枠を見ない | 排他を取れなければ `lock` の待ち。上限の壊れは `final`。`factor` が無い設定は `final` |
| `recounted` | 別のレーンが待機に入った後に呼ぶと、その名前が `standby` に入った値で `go` が呼ばれる | 稼働中の数が上限ちょうどでも待たずに `go` を呼ぶ | 排他を取れなければ `lock` の待ち |

## `lane/launch.py`

満たす決定: 決定 4・6

分け方の理由: 決定 6 の「起動の許可（`--standby`）」による。`Seat` に `standby` を足し、`ndf relay spawn` の引数を組む今の場所で `--standby` を足す。`row resumed` のコマンドは `resume_commands` が組むので、`--act`・`--answered` もここで足す（決定 4 の「レーンの受領」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Seat` | `src/ndf/progress/lane/launch.py` | 変更 | `Seat(seat, seated, held, chosen, standby: tuple[str, ...] = ())` | 置き換えの起動の席に、待機レーンの名前を足す |
| `replace` | `src/ndf/progress/lane/launch.py` | 変更 | 変えない | `seat.standby` の名前ごとに `--standby <名前>` を足す |
| `resume_commands` | `src/ndf/progress/lane/launch.py` | 変更 | `(sprint_id, loop=None, takeover=False, act: Optional[str] = None, answered: Sequence[str] = ()) -> list[dict[str, Any]]` | `act` があれば `row resumed` に `--act <act>` と承認ごとの `--answered <キー>` を足す |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `replace` | 旧いハブが `--standby` を知らない | プラグインの更新の途中 | ハブの断り | 今の上限の断りと同じく待ち `machine-lanes` に戻す（決定 6 の代償） | `machine_wait` | 更新した後の周で解ける |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `replace` | `standby=("a", "b")` で `--standby a --standby b` が付く | `standby` が空なら付かない | — |
| `resume_commands` | `act="K"`・`answered=("A", "B")` で `--act K --answered A --answered B` | `act` が None なら今のコマンドと同じ | — |

## `plan/run.py`・`plan/run_decide.py` と判断の部品

満たす決定: 決定 4・5・8、受け入れ条件 3・5・6・9・10、不変条件 I3・I4

分け方の理由: 待機を出る 4 つの手（待ちの解けた後の起動・回答の後の起動・開いた質問への返送・すべての待ちが解けた消えたレーンの起動し直し）を 1 つの手 `Leave` にまとめる。どれも「許可 → 予約 → 返送か起動 → 成功の記録 → 尽きたら予約を放す」の同じ流れで、違うのは返送を試すかだけだからである（決定 4）。判断（純粋な関数）は、写しの `standby` から `Leave` を作って並べるだけにし、記録と外部コマンドは耐久ステップ `leave_standby` が持つ。予約を放すかどうかは打った結果を見ないと決まらないので、判断は「残りの試行の回数」（`left`）だけを渡し、放すのはステップが決める。返送を試すか（`route`）は写しを作るときに 1 回だけ決め、判断の上限の選び方とステップの打ち方が同じ値を読む。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Leave` | `src/ndf/progress/plan/run_acts.py` | 新設 | `Leave(lane: str, row: str, sprint: str, seq: int, covers: tuple[tuple[str, str], ...], requests: tuple[str, ...], reserved: Optional[str] = None, spent: tuple[tuple[str, str], ...] = (), route: Literal["deliver", "launch"] = "launch", left: int = 1, counted: Optional[int] = None)` と性質 `key` | 待機を出る手。`covers` は解けた待ちの（理由, キー）、`requests` は覆う承認のリクエストのキー（計画の並びの順）、`reserved` は引き継ぐ予約の手のキー、`spent` は、覆うキーのうち試行が尽きて戻されたものについての（キー, 戻した予約の手のキー）の組（写しの `spent`）。`route` は写しの `route` をそのまま写す。`left` は、この手で使える試行の残りの回数（1 以上）である。`counted` は、このキーで最後に失敗に数えた試行の `standby_tried` の事象の番号（`RunState.unreceived` から写す）。`key` は次の順に決める。(1) `reserved` があればその値（予約の `act`）。(2) 覆うキーがすべて `spent` に載り、載った手のキーがすべて同じなら、その値（尽きた手のキーを引き継ぐ）。手のキーの種類の数だけでは判定しない。`covers` が B だけで（B, `act2`）が載る場合は (2) に当たるが、`covers` が B・C で（B, `act2`）だけが載る場合は、C が新しく解けた待ちなので (2) に当たらない。(3) ほかは今の回答の後の起動のキー（`_next_key(sprint, seq)`）。`seq` は、覆う待ちを解いた事象の番号（承認の待ちでは回答を記録した事象、フェーズの待ちでは今の待ちの解けた後の起動がキーに使う事象）と、覆うキーの最後の記録が一部受領の `standby_returned`（`cause` が `partial`）ならその番号の、最大である。同じ回答と同じ待ちの解消からは同じキーになり、一部受領で戻したキーを覆い直す手は前の予約と違うキーになる。尽きて戻したキーを覆い直す手は (2) で尽きた手と同じキーになるので、`failed` に残る間（失敗の知らせが閉じられるまで）`_leaves` は作らない。(2) に当たらない組み合わせ（尽きたキーと新しく解けた待ちを合わせて覆うなど）も、`spent` に載る手のキーのどれかが `failed` にあれば作らない（Value 2 の「繰り返しの上限に当たれば、手を広げずにやめる」） |
| `Snapshot.standby` | `src/ndf/progress/plan/run_snapshot.py` | 変更 | `list[Any]`（1 件は `{lane, row, sid, seq, covers, requests, reserved, spent, vanished, route}`） | 写しに載せる、待機を出る手の対象。すべての待ちが解けた待機レーンと、未完了の予約を持つレーンの 2 種類がある。`spent` は、覆うキーのうち最後の記録が試行の尽きた `standby_returned`（`returned-spent`）であるものについて、（キー, その記録の `act`）の組を覆うキーの順に並べたもの。キーごとに載せるので、どのキーがどの手から戻ったかを読める。`route` は、開いた質問への返送を試す手なら `deliver`、試さない手なら `launch` である（決め方は `snapshot_of`）。旧い写しには無いので空で補う |
| `Snapshot.waiting` | `src/ndf/progress/plan/run_snapshot.py` | 新設 | `list[str]`（スプリントの ID） | 待機中で、解けていない待ちが 1 つでも残り、予約を持たないレーンのスプリント。`standby` とは重ならない。旧い写しには無いので空で補う |
| `RunState.unreceived` | `src/ndf/progress/plan/run_state.py` | 変更 | `tuple[tuple[str, int], ...] = ()` | 手のキーごとに、最後に失敗に数えた試行の `standby_tried` の事象の番号。照合で「受領されずに終わった」と分かった試行と、続きの起動を打って失敗した試行の両方を載せる。同じ試行を 2 回数えないために使う。知らせが閉じて `_reopen_closed` が回数を戻すときに、同じキーの項目も消す |
| `RunState.standby_waited` | `src/ndf/progress/plan/run_state.py` | 変更 | `bool = False` | この周で待機を出る手が上限で待ったか。読み直しで偽に戻す |
| `_leaves` | `src/ndf/progress/plan/run_decide.py` | 新設 | `(state: RunState, policy: Policy) -> list[Leave]` | 写しの `standby` から、打った手・失敗が尽きた手を除いた `Leave` を計画の並びの順に作る。ただし未完了の予約（`reserved` を持つ項目）の手は、打った手（`launched`）でも除かず、周ごとに 1 回作る（受領の照合を続けるため。その周に試した手 `tried` は除く）。`left` は `_leave_limit` の上限から、そのキーの今の失敗の回数（`state.count(key)`）を引いた値である。0 以下の手は「失敗が尽きた手」として作らない。`spent` に載る手のキーのどれかが `failed` にある項目も作らない。`counted` は `RunState.unreceived` のそのキーの値である |
| `_leave_limit` | `src/ndf/progress/plan/run_decide.py` | 新設 | `(act: Leave, policy: Policy) -> tuple[int, str]` | 待機を出る手の試行の上限と、尽きたときの知らせの種類を返す。`route` が `deliver` なら（`deliver_attempts`, `delivery_failed`）、`launch` なら（`Policy.attempts`, `launch_failed`）。`_leaves` の `left`、`_after_leave` が `_fail` へ渡す上限と種類は、どれもこの 1 つの関数から得る |
| `_launches` | `src/ndf/progress/plan/run_decide.py` | 変更 | 変えない | 写しの `standby` と `waiting` に載るレーンの回答の後の起動と待ちの解けた後の起動を作らない（`standby` は `Leave` が代わる。`waiting` は待ちが残るので起動しない） |
| `_recoveries` | `src/ndf/progress/plan/run_decide.py` | 変更 | 変えない | 消えた作業のうち、スプリントが写しの `standby` に載るものは作らない（`vanished` を立てた `Leave` が代わる。予約を持つレーンも `standby` に載るので、ここで除かれる）。スプリントが `waiting` に載るものは、回答済み（`awaiting`）でも回答の後の起動を作らず、待機を保つ回復として `/goal` の入れ直し（`Launch(goal=sid, recovery=True)`）だけを作る。中止中の計画と、どちらにも載らないスプリントは今のまま。この 2 つの除き方で、待機を出る手と回復の両方から同じレーンの候補が出ることは無い |
| `_candidates` | `src/ndf/progress/plan/run_decide.py` | 変更 | 変えない | 並びを「止める手 → 待機を出る手 → 行を始める手 → `/goal` の入れ直し → 中止 → 消えたレーンの起動し直し」にする。`standby_waited` が真なら行を始める手を除く |
| `_assignable` | `src/ndf/progress/plan/run_decide.py` | 変更 | 変えない | `standby_waited` が真なら割り当てを作らない |
| `_after_leave` | `src/ndf/progress/plan/run_decide.py` | 新設 | `(state: RunState, act: Leave, value: dict[str, Any], policy: Policy) -> RunState` | `waiting` か `stale`（`_reserve` が書けなかった）なら `tried` に足し、失敗に数えない。`standby_waited` を立てるのは、待ちの理由が稼働上限の `machine-lanes`・`machine-total` のときだけである。排他の待ち `lock`・照合の `in-flight` では立てない。結果は 2 つの事実を分けて載せる。前の試行が受領されずに終わったこと（`unreceived`。その試行の `standby_tried` の番号）と、この周で返送か起動を打ったか（`sent`）である。`sent` は `leave_standby` のどの経路の結果にも必ずある（下の `leave_standby` と `_send_leave`）。`_after_leave` は次の順で数える。(1) `unreceived` があり、`RunState.unreceived` のそのキーの値と違えば、`RunState.unreceived` を更新し、`_fail` に `_leave_limit` の上限と種類を渡して 1 回数える。同じ値なら数えない。(2) `waiting` か `stale` なら、ここで終える。(3) `sent` が偽なら、ここで終える。最後の試行が受領されずに終わり打たずに予約を戻した場合はこれに当たり、`_fail` は (1) の 1 回だけで、上限に達した知らせも 1 つである。(4) `sent` が真なら、成功は `launched`・`started` に足し、失敗は `_fail` でもう 1 回数える。新しい予約から打った初めての試行の失敗も、ここで必ず数える。失敗を数えた結果に `tried`（その試行の `launching` の番号）があれば、`RunState.unreceived` のそのキーをその番号にする。次の周の照合がその試行を `retry` と読んでも、`counted` と同じなので 2 回は数えない |
| `_fail` | `src/ndf/progress/plan/run_decide.py` | 変更 | `(state, act: Launch \| Leave, detail: str, policy: Policy, final: bool, limit: Optional[int] = None, kind: Optional[str] = None, reopenable: bool = False) -> RunState` | `limit` と `kind` が無ければ今のとおり `Policy.attempts` と `launch_failed`（止める手は `halt_failed`）を使う。待機を出る手は `_after_leave` から渡される値を使い、`reopenable=True` で呼ぶ。`reopenable` が真なら、`final` の失敗も回数を使い切った失敗と同じく `failed` にだけ入れ、`final` には入れない。`final` の失敗は、その場で尽きたとして知らせる点だけが違う。待機を出る手を `final` に残さないのは、予約を戻したレーンには待機を出る手のほかに再開の経路が無く、`final` に残すと原因を直して知らせを閉じてもレーンが待機のまま動かないためである。`delivery_failed` の知らせも `launch_failed` と同じく `unreported` に置き、キーは `Leave.key` で、閉じたら `_reopen_closed` が回数と `RunState.unreceived` の同じキーの項目を戻す |
| `_reopen_closed` | `src/ndf/progress/plan/run_decide.py` | 変更 | 変えない | 閉じた知らせのキーを `failed` と回数から外す今の動きはそのままにし、同じキーの `RunState.unreceived` も消す。`final` にあるキーを戻さない今の決まりも変えない。待機を出る手は `_fail` が `final` に入れないので、`final` の失敗でも、知らせを閉じれば候補に戻る。止める手と行を始める手の `final` は今のまま戻さない |
| `decide` | `src/ndf/progress/plan/run_decide.py` | 変更 | 変えない | `Leave` の結果を `_after_leave` へ渡す。読み直しで `standby_waited` を偽に戻す |
| `_deliveries` | `src/ndf/progress/plan/deliver_decide.py` | 変更 | 変えない | 写しの `standby` に載るレーンと、`waiting` に載るレーン（待機中で待ちが残る）への返送の手を作らない。閉じる手は今のまま作る |
| `snapshot_of` | `src/ndf/progress/plan/run.py` | 変更 | 変えない | レーンごとに `waits.standby_of` を呼び、次の 2 つの条件のどちらかに当たるレーンを `standby` に載せる。(1) `Standby.reserved` がある（未完了の予約）。このときは待ちの一致を見ない。`act` を `reserved` に、予約の `covers` をそのまま `covers` に入れ、`requests` は `covers` の承認のキーを計画の並びの順に並べて復元する。(2) 予約が無く、`waits` が空でなく、`released` が `waits` と一致する。どちらも、ラッパーが消えていれば `vanished` を立て、`route` を下の「分岐の条件と結果」のとおりに決める。`spent` は、覆うキーごとの最後の記録（`PlanView.standby_marks`）が `returned-spent` のものについて、（キー, その記録の `act`）の組を入れる。どちらにも当たらず、`waits` が空でないレーン（待ちが残り予約が無い）は、スプリントを `waiting` に載せる |
| `leave_standby` | `src/ndf/progress/plan/run.py` | 新設 | `@durable.step (spec: dict[str, Any], leave: dict[str, Any]) -> dict[str, Any]` | 待機を出る手を打つ耐久ステップ。`reserved` が無ければ `admitted(starts=False)` に掛け、`go(held, standby)` の中で `_reserve` → `_send_leave` を打つ。`reserved` があれば、先に排他の外で `_reconcile` し、結果で次のように分ける。(a) `fresh`（予約の後に打った試行の記録が無い）か、`retry` の試行の番号が `counted` と同じ（既に数えた）なら、残りは `left` 回のままで打つ。(b) `retry` の試行の番号が `counted` と違えば、その試行を失敗として 1 回使い、残りを `left - 1` 回とする。残りが 0 なら打たずに `_return_reservation`（`cause` は `spent`）を書き、`{"ok": False, "sent": False, "unreceived": <番号>, "detail": ...}` を返す。(c) `continue`（前の試行の返送が、待ち時間の後に入らないと確定した）なら、その試行の続きとして続きの起動だけを打つ。新しい試行に数えず、残りは `left` 回のままとする。(a)〜(c) で打つときは、枠を取り直さず `machine.recounted` に掛け、その `go(held, standby)` の中で `_send_leave`（(c) は `launch_only=True`）を打つ。(b) では結果に `unreceived` も載せる。`recounted` が排他を取れずに待ち（`lock`）を返したときも、(b) の `unreceived` を待ちの結果に載せる。判断が `RunState.unreceived` に記録するので、次の周で同じ試行を照合しても `counted` と同じになり、2 回は数えない。`_send_leave` を呼ばずに返す結果（許可の待ち・`stale`・`in-flight`・`done`・`partial`・(b) の残り 0）は、すべて `sent: False` を載せる |
| `_reserve` | `src/ndf/progress/plan/run.py` | 新設 | `(conn: Any, plan_id: str, act: Leave) -> bool` | 計画を読み直し、すべての待ちが解けたままで、覆うキーがまだ覆われていなければ `standby_left` を書く。`standby_left` の `child` には、同じ排他の中で読んだラッパーの状態の `pid` と `child_pid` を載せる。書けたら真 |
| `_send_leave` | `src/ndf/progress/plan/run.py` | 新設 | `(spec, act: Leave, counted: tuple[tuple[str, ...], tuple[str, ...]], launch_only: bool = False) -> dict[str, Any]` | 下の「分岐の条件と結果」のとおり、`act.route` に従って返送か続きの起動を 1 回打つ（条件を読み直して経路を選び直さない）。`launch_only` なら返送を飛ばして続きの起動だけを打つ。`counted` は呼んだ排他（`admitted` か `recounted`）の中で数えた `held`・`standby` で、呼び手から受け取る（自分では数えない）。回答の受領の記録 `answer_delivered` を書くのは、返送の結果が `entered` のときだけである。続きの起動の成功は受領の証拠にしない。続きの起動をリレーハブへ頼む前に `standby_tried`（`outcome` は `launching`）を書き、その事象の番号を結果の `tried` に載せる。書けなければ起動を頼まずに失敗を返す。起動が成功した後に記録するのではないので、頼んだ後に耐久ステップが途切れても、照合はその試行を見落とさない。返送が `pending` で取り下げられなかったら、`standby_tried`（`outcome` は `pending`、`attempt` はその試行の ID）を書いてから `in-flight` を返す。結果には、返送か起動を打ったか（`sent`）、起動が成功したか（`launched`）、受領したキー（`received`）、起動の前に書いた記録の番号（`tried`）を分けて載せる。`sent` は、返送か起動を打てば成否によらず真で、新しい予約からの呼び出しでも引き継いだ予約からの呼び出しでも同じに付ける |
| `_reconcile` | `src/ndf/progress/plan/run.py` | 新設 | `(spec, act: Leave) -> tuple[Literal["done", "vanished", "in-flight", "fresh", "continue", "retry", "partial"], Optional[int]]` | 2 つ目の値は、`retry` のときの受領されずに終わった試行の `standby_tried` の番号（ほかは None）。引き継いだ予約を、受領の記録・ラッパーとハブの処理中の要求・予約の後の `standby_tried` と照合し、受領したキーに `answer_delivered`（経路は照合）を補う。続きの起動が成功しただけのキーは受領に数えない。予約の後かどうかは、計画の事象の番号（予約の `act` の最後の `standby_left` の番号より大きいか）で決め、時刻は比べない |
| `_return_reservation` | `src/ndf/progress/plan/run.py` | 新設 | `(conn: Any, plan_id: str, act: Leave) -> bool` | 覆ったキーのうち受領の記録が無いキーだけを `covers` に載せた `standby_returned` を書く（`act` は予約と同じ）。`cause` は、試行が尽きたか `final` で戻すなら `spent`、照合の `partial` で戻すなら `partial` にする。受領したキーは予約のまま残す。どのキーも受領していれば書かない |
| `launch_lane`・`_relaunch` | `src/ndf/progress/plan/run.py` | 変更 | 変えない | 内側の `go` を `go(held: tuple[str, ...] = (), standby: tuple[str, ...] = (), *, seated: bool = False, chosen: Optional[Path] = None)` にする。`admitted` と `_retry_without_seat` は位置引数で `held`・`standby` を渡し、席を使う呼び出しは `seated=True` をキーワードで渡す。`launch.Seat(seat, seated, held, chosen, standby)` に渡す。行を始める起動（`act.continues` が偽）だけが `admitted(..., starts=True)` で呼ぶ |
| `_retry_without_seat` | `src/ndf/progress/plan/run.py` | 変更 | `(own, wrapper, where, recovery, go: Callable[[tuple[str, ...], tuple[str, ...]], dict[str, Any]], counted: Optional[tuple[tuple[str, ...], tuple[str, ...]]] = None) -> dict[str, Any]` | 内側の `again` を `again(held, standby)` にし、`go(held, standby)` へ渡す。`counted` があれば `admitted` を呼び直さず、外側の `held`・`standby` で `go` を打つ（決定 4 の「席の無い実行し直し」）。`counted` が無ければ今のとおり `admitted(..., starts=False)` を通す |
| `_perform` | `src/ndf/progress/plan/run.py` | 変更 | 変えない | `Leave` を `leave_standby` へ渡す |

`Leave.key` を今の回答の後の起動のキーと同じにしたのは、受け入れ条件 9 の重複を、今の `tried`・`launched`・`failed` の仕組みでそのまま防ぐためである。新しいキーの形にすると、旧い版が記録した耐久の記録から再開したときに、同じ回答の起動を別の手と読む。

- `leave_standby`
  - 事前条件: `leave` は `Leave` の項目の辞書（耐久の記録に残すため）
  - 事後条件: 返送の `entered` で終えたなら、覆ったキーに `answer_delivered` がある。続きの起動を頼んだなら、頼む前に書いた `launching` の `standby_tried` がある。成功したなら、予約を残したまま `launched` を返す。受領（予約の `act` を持つ `row_resumed`）は後の周の照合が確かめ、受領したキーに `answer_delivered` を補う。待ちなら、`standby_left` を書いていない（許可の待ち）か、予約を残したまま（照合の `in-flight`）。失敗で、その試行が最後（残りの試行が 1 回）か `final` なら、受領していないキーだけを覆う `standby_returned` がある。照合で前の試行が受領せずに終わったと分かり、残りが 1 回だったときも同じで、打たずに `standby_returned` を書く
  - 副作用: 計画の事象（`standby_left`・`answer_delivered`・`standby_returned`）、`ndf relay answer`・`ndf relay spawn` の子プロセス、起動の排他

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `leave_standby` | 上限で待つ | `admitted` の待ち | `admitted` の返り | `{"ok": False, "waiting": ...}` を返す。判断は失敗に数えず、その周の行を始める手と割り当てを止める | `machine_wait` | 次の周で実行し直す |
| `_reserve` | 書けない | 計画が止まった・待ちが解けていない・覆うキーが既に覆われた | 同じトランザクションの読み直し | 打たずに `{"ok": False, "stale": True}` を返す（失敗に数えない） | 無し | 次の周の写しで決め直す |
| `_send_leave` | 返送が確定して入らない: `to_wrapper` の返りの `settled` が真（`ndf relay answer` が返した原因が `cache_expired`・`no_question`・`unsupported`・`not_entered`）か、`withdraw_attempt` の返りが `withdrawn`。待ち時間切れ（原因 `pending`）は含まない | キャッシュの失効・質問が閉じた・ラッパーが `require_cache` に対応しない・入力できなかった・取り下げた | `ndf relay answer` の結果 | 同じ予約のまま続きの起動へ進む（決定 2・8）。どれも、ラッパーがこの試行の回答を後から入れることは無い | 無し | — |
| `_send_leave` | 返送の結果が未確定: `pending` | 結果の待ち時間を過ぎた（ラッパーが処理していない・遅い・旧い版） | `ndf relay answer` の結果 | 続きの起動へ進む前に、同じ試行の要求を取り下げる（`ndf relay answer --withdraw <attempt>`。`relay/signals.py` の `withdraw_answer`）。取り下げは `deliver.withdraw_attempt` で打つ。取り下げられた（`withdrawn`）なら上の行と同じく続きの起動へ進む。ラッパーが既に要求を取っていた（`taken`）か、既に結果がある（`settled`）か、取り下げたかを確かめられない（`busy`）ときは、続きの起動へ進まない。予約を残して `in-flight` の待ちを返し、次の周の照合でこの試行の結果を読む。`busy` を「入らない」とみなして起動すると、後から回答が入った会話を置き換えるおそれがあるためである | 無し | 次の周で照合する |
| `_send_leave` | 続きの起動が `no-seat` | 登録簿に席が無い | `launch.replace` の返り | `_retry_without_seat` を、受け取った `counted` 付きで打つ（同じ排他の中で、許可も数え上げも呼び直さない） | 無し | — |
| `_send_leave` | 続きの起動の失敗 | ハブの断り・ラッパーの起動の失敗 | `launch.replace` の返り | 失敗を返し、判断が `_fail` で数える。その試行が最後（残りの試行が 1 回）か `final` なら `_return_reservation`（受領していないキーだけを戻す） | 尽きたら、`route` が `deliver` の手は `delivery_failed`、`launch` の手は `launch_failed` の知らせ（`_leave_limit`） | 知らせを閉じると、戻したキーで、もう一度許可を通して実行し直す |
| `_reconcile` | 処理中 | 生きているラッパーに回答の要求か確認待ちがある（ラッパーが終わった後に残った要求は処理中に数えず、下の「返送の結果を書く前にラッパーが終わった」で扱う）・ハブに未処理の要求がある・予約の後に起動した子が生きていて、予約の `act` を持つ `row_resumed` が無い | ラッパーの `answer.json`・`answering`、ハブの要求の置き場、ラッパーの状態の `pid`・`child_pid` と子の生死 | `{"ok": False, "sent": False, "waiting": {"reason": "in-flight"}}` を返す（失敗に数えず、`standby_waited` も立てない）。予約の後に起動した子とは、ラッパーの `pid` か `child_pid` が予約の `child` と違う生きている子である。待機レーンの子は承認を待つ間も止めずに残る（決定 2）ので、予約の `child` と同じ組の子は予約より前からいる子で、処理中に数えない。予約の間は待機中のレーンの名前の通常の起動をハブが断る（I7）ので、組の違う子は予約の返送か起動が起こしたものと読める | 無し | 次の周で照合し直す |
| `_reconcile` | 受領が無いまま終わった | 続きの起動は成功したが、子が `row_resumed` を書く前に終わった。または、起動が失敗したか、`launching` を書いた後で起動を頼む前後に耐久ステップが途切れた | 予約の後の最後の `standby_tried` が `launching` で、処理中の要求も予約の後に起動した子も無く、受領の記録が無い | `retry` とその `standby_tried` の番号。起動の成功は受領に数えず、その試行を失敗として 1 回だけ数える（`leave_standby` の `unreceived`。同じ番号は 2 回数えない。打った周の `_after_leave` が既に数えた失敗も `counted` と同じ番号なので数えない）。ハブの結果は頼む側が読んだ時点で消えるので、起動が成功したか、頼む前に途切れたかは区別しない。どの場合も 1 回の試行を使ったと数え、上限を超えて同じ予約から起動しない側に倒す（Value 2）。試行が残っていれば同じ予約で `_send_leave`、残っていなければ打たずに予約を戻す | 上限に達したら `_leave_limit` が返す種類で知らせる | 知らせを閉じたら、戻したキーで再び許可を取る |
| `_reconcile` | 予約の後に打った試行が無い | `standby_left` を書いた直後に、返送も起動もせずに耐久ワークフローが途切れた | 予約の後の `standby_tried` が無く、処理中の要求も予約の後に起動した子も無い（予約より前からいる子が生きていてもよい） | `fresh`。失敗に数えず、同じ予約で初めての試行を打つ | 無し | — |
| `_reconcile` | 前の試行の返送が遅れて確定した | 返送が `pending` で取り下げられず、後でラッパーが `failed`・`cache-expired` などの入らない結果を書いた | 予約の後の最後の `standby_tried` が `pending` で、その `attempt` の回答の結果が `entered` 以外で確定している | `continue`。同じ試行の続きとして、返送をせずに続きの起動だけを打つ。返送の実行し直しと待ち時間を繰り返さない（Value 2 の「役に立たない繰り返しに費用を使わない」） | 無し | — |
| `_reconcile` | 返送の結果を書く前にラッパーが終わった | 返送が `pending` で取り下げられず、ラッパーが結果を書く前に終わった | 予約の後の最後の `standby_tried` が `pending` で、その `attempt` の結果が無く、ラッパーの状態が無いか、その `pid` のプロセスが終わっている | 次の順で決める。(1) 古い試行が入力されないことを確かめる。`answer.json` にその `attempt` の要求が残っていれば `withdraw_answer` で消し、`busy` なら `in-flight` の待ちで次の周に回す。要求が残っていなければ、ラッパーが要求を取ってから終わったので、ほかに入力するプロセスは無い。(2) 受領の記録（予約の `act` を持つ `row_resumed`、そのリクエストの `tool_use_id` で `entered` の結果）を照合し、すべて受領なら `done`、一部なら `partial` にする。(3) 受領が無ければ `continue` とし、予約を保持して、同じ試行の続きとして続きの起動だけを打つ。この場面では失敗として予約を戻さない。予約を戻すのは、その続きの起動が失敗して試行が尽きたときだけである（通常の数え方による） | 無し | 次の周で照合し直す（`busy` のとき） |
| `_reconcile` | 一部のキーだけ受領 | 2 件の回答の 1 件だけ受領した子が終わった | 受領の記録 | 受領したキーに補い、受領していないキーだけを `_return_reservation` で戻す。受領したキーは再送しない | 無し | 次の周で、戻したキーだけを覆う新しい待機を出る手が出る |
| `_return_reservation` | 書けない | 計画が止まった | 読み直し | 書かずに偽を返す（中止の流れに任せる） | 無し | 計画を止めた後は予約を数えない（中止の手が上限を読まない） |

処理中の照合で `standby_waited` を立てないのは、照合の待ちは上限の待ちではなく、行を始める手と割り当てを止める理由（始めた作業を先に終える。決定 5）に当たらないためである。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `snapshot_of` | 覆いが承認 1 件・リクエストに `tool_use_id` がある・渡した記録（`answer_delivered`。経路を問わない）が無い | `route` を `deliver` にする |
| `snapshot_of` | 上の行に当たらない | `route` を `launch` にする |
| `_send_leave` | `route` が `deliver` | `ndf relay answer --require-cache` を打つ。`entered` なら受領として `answer_delivered` を書く。確定して入らない結果なら続きの起動へ。`pending` なら取り下げてから決める（異常系の表） |
| `_send_leave` | `route` が `launch` で、覆いに承認を含む（承認 1 件で `tool_use_id` が無いか前に画面へ渡した、承認 2 件以上、承認とフェーズの待ちの両方） | 返送を打たず、`deliver.leave_line` の入力で続きの起動を 1 回 |
| `_send_leave` | 覆いがフェーズの待ちだけ | 今の待ちの解けた後の起動と同じ入力に、`row resumed --act <予約の act>` を付けて続きの起動を 1 回（`--answered` は付けない） |
| `_reconcile` | 承認のキーに予約より後の `answer_delivered` がある | そのキーは受領（予約より前の記録は数えない） |
| `_reconcile` | 予約の `act` を持つ `row_resumed` がある | その `answered` の承認のキーと、覆ったフェーズの待ちのキーは受領 |
| `_reconcile` | `route` が `deliver` で、回答の結果が、そのリクエストの `tool_use_id` で `entered` | そのキーは受領（`write_answer` が前の試行の `entered` 以外の結果を消すので、試行の ID を計画に残さなくても今の予約の結果と読める） |
| `_reconcile` | 続きの起動の成功（`launch` の結果）だけがある | 受領に数えない。予約の後に起動した子が生きていれば `in-flight`、いなければ下の行で決める |
| `_reconcile` | 受領が 0 件で処理中でなく、予約の後の `standby_tried` が無い | `fresh`（失敗に数えずに、同じ予約で、`recounted` の中で `_send_leave`） |
| `_reconcile` | 受領が 0 件で処理中でなく、予約の後の最後の `standby_tried` が `pending` で、その `attempt` の結果が `entered` 以外で確定 | `continue`（数えずに、`recounted` の中で `_send_leave(launch_only=True)`） |
| `_reconcile` | 受領が 0 件で処理中でなく、予約の後の最後の `standby_tried` が `pending` で、その `attempt` の結果が無く、ラッパーが終わっている | 残った要求を取り下げてから `continue`（取り下げが `busy` なら `in-flight`。異常系の表） |
| `_reconcile` | 受領が 0 件で処理中でなく、予約の後の最後の `standby_tried` が `launching` | `retry` とその `standby_tried` の番号（失敗に 1 回数えてから、同じ予約で、`recounted` の中で `_send_leave`） |
| `_reconcile` | 受領が一部で処理中でない | `partial`（受領していないキーを戻す） |
| `_reconcile` | すべて受領し、予約の `act` を持つ `row_resumed` の無いキーが残り、ラッパーが動いておらずハブにも要求が無い | `vanished`（`row_resumed` の無いキーを事由 `vanished` の `standby_returned` で戻し、打たずに返す。次の周で許可と予約を通す続きの起動の手が回復する） |
| `_reconcile` | すべて受領（上の行に当たらない） | `done`（打たずに成功を返す） |

- 繰り返しの終わる条件: 試行の上限と知らせの種類は `_leave_limit` が `route` で決める（`deliver` は `deliver_attempts` と `delivery_failed`、`launch` は `parallel-run.launch` の `attempts` と `launch_failed`）。1 回の試行は、返送とその後の続きの起動までを合わせて 1 回と数える。失敗に数えるのは、打った試行の失敗と、続きの起動を頼む前に `launching` を記録した試行のうち受領されずに終わったもの（照合の `retry`）の 2 つである。同じ試行は `standby_tried` の番号で 1 回だけ数える。上限に達した試行で予約を放し、知らせる。`retry` を数えるので、受領の前に毎回終わるレーンでも、同じ予約での起動の繰り返しは上限の回数で止まる（Value 2 の「繰り返しの上限に当たれば、手を広げずにやめる」）
- 計算量の注意: `standby_of` は周ごとにレーンごとに 1 回呼ぶ。1 回の呼び出しで走査する範囲と、1 周の計算量は「`lane/waits.py` の `standby_of`」に書いた。照合はレーン 1 本のラッパーの置き場とハブの要求の置き場を読むだけで、計画の数に依らない

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ計画の耐久ワークフローの手と、レーンの conductor の `row resumed`・`row held` | 計画とレーンの事象 | 今の `lane.lock_plan` の中で読み直してから書く（`_reserve`・`_return_reservation`） | `standby_left` は同じキーで続いても 1 つに畳まれる。予約の後に途切れたら、次の耐久ワークフローが `reserved` を持つ `Leave` で照合する |
| 待機を出る手と、ほかの計画の起動・通常の起動 | マシンの空き | `admit.lock`（`admitted` の間。`standby_left` もその中で書く）。引き継いだ予約の実行し直しは `recounted` の間 | 排他はプロセスの終わりで外れる。実行し直しは予約が占める空きを使うので、枠を取り直さない。ハブへ渡す `held`・`standby` だけを、その排他の中で数え直す（前の周の値は使わない） |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_reserve` | `standby_left`（`lane`・`row`・`act`・`covers`） | 計画の事象 | 回答の本文 |
| `_return_reservation` | `standby_returned`（同じ形） | 計画の事象 | 同上 |
| `_send_leave`・`_reconcile` | `answer_delivered`（`via` は `screen`・`launch`・`reconcile`） | 計画の事象 | 同上 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `leave_standby` | `launch_lane`・`deliver` | `sed -n 519,760p src/ndf/progress/plan/run.py` | 起動は `launch.replace`、返送は `deliver.to_wrapper`、記録は `deliver.record_delivered` を使う。2 つのステップを順に呼ぶと許可が 2 回になり予約が分かれるので、ステップは新設する |
| `_reconcile` | `cli._already_entered`・`signals.read_answer_result`・`hub` の要求の置き場 | `grep -n "_already_entered\|read_answer_result\|_write_request"` | 回答の結果は `signals.read_answer_result` で読む。ハブの未処理の要求は置き場のファイルを読む今の関数を使う |
| `_leaves` | `_launches`・`_deliveries` | `sed -n 337,372p src/ndf/progress/plan/run_decide.py` | 候補の作り方（`tried`・`failed` で外す）は同じ書き方にそろえる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_candidates` | 待機を出る手が行を始める手より先 | `standby_waited` の周は行を始める手と割り当てが無く、中止・止める手・`/goal` の入れ直しは残る | — |
| `_after_leave` | `machine-lanes`・`machine-total` の待ちで `standby_waited` が立つ | 待機を出る手が排他の待ち `lock` になった周は `standby_waited` が立たず、排他の要らない割り当てが候補に残る | `in-flight` の待ちでも立たない |
| `_leaves`（尽きた後） | 試行が尽きて `cause` が `spent` の `standby_returned` を書いた後、知らせが開いている間は、同じ待ちを覆う手を作らない | 一部受領で戻した B を覆う `act2` が尽きた後も、次の写しの `Leave.key` は `act2` で、知らせが閉じた（`_reopen_closed`）後に `left` を上限の回数に戻して作る。`covers` が B・C で `spent` が（B, `act2`）だけの写しでは、知らせが閉じた後の `Leave.key` は `act2` ではなく `_next_key` の値になる | 一部受領（`partial`）で戻したキーは、知らせを待たずに新しいキーの手を作る |
| `_leaves` | 承認 2 件がそろったレーンは `requests` が 2 件の `Leave` 1 つ | 片方だけ解けたレーンは作らない。A だけ受領して B を戻した後は、B だけを覆い、前の予約と違うキーの `Leave` 1 つ。`launch` の上限 1・`deliver_attempts` 3 で、`route` が `deliver` の手は 1 回失敗した後も `left` 2 で作られ、`route` が `launch` の手は作られない | 失敗が尽きた手は作らない |
| `_after_leave` と `_fail` | `route` が `deliver` の手が `deliver_attempts` 回失敗すると `failed` に入り、`delivery_failed` の知らせが 1 つ | 結果に `unreceived` があり今回の起動が成功した周は、失敗を 1 回数えたうえで `launched` に足す。最後の試行の子が受領せずに終わり `sent` が偽の結果では、`_fail` は 1 回で知らせも 1 つ。同じ番号の `unreceived` を載せた `lock` の待ちが 2 周続いても、失敗は 1 回。新しい予約から打った初めての起動が失敗した結果は `sent` が真で、起動の上限が 1 回なら `failed` に入り知らせが 1 つ。起動の上限が 2 回で、起動が失敗した結果（`tried` 付き）を数えた次の周に照合が同じ番号の `retry` を返しても、失敗は 1 回のまま。`final` の失敗は `failed` に入り `final` には入らず、知らせを閉じると候補に戻る | `route` が `launch` の手が尽きたら `launch_failed` |
| `_recoveries` | 消えた作業のスプリントが `standby` に載れば回復の手を作らない | `waiting` に載り回答済み（`awaiting`）でも、作るのは `/goal` の入れ直しだけ | 中止中の計画は今のまま中止の手 |
| `snapshot_of`・`_leaves`（予約の復元） | `_reserve` が `standby_left` を書いた直後にステップが途切れた計画から、`snapshot_of` → `_leaves` で、同じ `key`（予約の `act`）・同じ `covers`・同じ `requests` を持ち `reserved` が立った `Leave` が作られる | 予約で待ちがすべて覆われ `waits` が空のレーンでも作られる。待ちも予約も無いレーンは載らない | 受領が済んだ予約からは作らない |
| `leave_standby` | 許可 → `standby_left` → 返送 → `entered` → `answer_delivered` | 承認 1 件でキャッシュが失効なら続きの起動 1 回。`no-seat` の実行し直しは許可を呼び直さない。引き継いだ予約の実行し直しは `recounted` が数えた、別レーンの新しい待機を含む `standby` をハブへ渡す | 返送が `pending` で取り下げられなければ予約を残して `in-flight`。尽きた失敗では受領していないキーだけを覆う `standby_returned` を書く |
| `_reconcile` | 回答の結果が `entered` なら補って打たない | 前の行の `row_resumed`（`act` が違う）だけでは補わない。`row_resumed` が A だけを受領していれば `partial` で B を戻す | 処理中なら `in-flight` で打たない。続きの起動を頼む前に `launching` の `standby_tried` を記録した後、子が `row_resumed` を書かずに終われば `retry` とその `standby_tried` の番号。`launching` を記録した直後に途切れて起動を頼んでいなくても `retry` で、起動の上限が 1 回なら打たずに予約を戻す。返送が `pending` の `standby_tried` の後にラッパーが `cache-expired` を書けば `continue` で、返送を実行し直さず続きの起動だけを打つ。残りの試行を減らすのは未計上の `retry`（試行の番号が `counted` と違う）だけである。未計上の `retry` で残りが 1 回なら、`leave_standby` は起動せずに予約を戻す。`continue` では、残りが 1 回でも、その試行の続きとして起動する。予約より前からいる子（`standby_left` の `child` と同じ `pid`・`child_pid`）が承認を待って生きていても、`in-flight` にしない。この子がいる状態で `standby_left` の直後に途切れ、予約の後の `standby_tried` が無ければ `fresh` で、起動の上限が 1 回でも失敗に数えずに初めての試行を打つ。同じ子へ打った返送が `cache-expired` で確定したら `continue` で続きの起動を打つ。返送が `pending` の `standby_tried` の後、ラッパーが結果を書かずに終われば、残った要求を取り下げてから `continue`。そのとき `row_resumed` が受領を示していれば `done` |

## `plan/status_view.py`

満たす決定: 決定 2・3、受け入れ条件 11

分け方の理由: 数え方は `machine.count` が返す `Count` の `total`・`standby`・`alive` をそのまま載せ、表示の側で数え直さない（決定 6）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `machine_waits` | `src/ndf/progress/plan/status_view.py` | 変更 | 変えない | 集計の `lanes` を待機レーンを除いた数にし、`standby`・`total` を足す。起動できるレーンの判定に `total_cap` を当て、`machine-total` を出す |
| `_lane_items` | `src/ndf/progress/plan/status_view.py` | 変更 | 変えない | 待機レーンの行に `standby: [{"reason", "key"}, ...]` を足す |
| `_plan_metrics` | `src/ndf/progress/plan/status_view.py` | 変更 | 変えない | `metrics.machine` に `standby`・`total` を載せる（`machine_waits` の集計をそのまま渡す） |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `machine_waits` | 倍率を読めない | 上限の設定の壊れ | `total_cap` | 今の上限の壊れと同じく、待ちを載せず集計の `error` に文を載せる（`status` を止めない） | `metrics.machine.error` | 設定を直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `machine_waits` | 待機レーンが 1 本なら `lanes` が 1 減り `standby` が 1 | `alive + 1 == 上限 × 2` で待ちが出ず、超えれば `machine-total` | 倍率が壊れていれば `error` |
| `_lane_items` | 待機レーンに `standby` の理由とキー | 待機でないレーンには付かない | — |

## `plan/cli.py`・`plan/cli_parser.py`・`lane/__init__.py` と `relay/seats.py`

満たす決定: 決定 4・6、受け入れ条件 4・9

分け方の理由: `ndf lanes seats` は今の `machine_seats` の結果をそのまま出す入口なので、項目に `standby` を足すだけにする。`row resumed` の `--act`・`--answered` は今の引数の登録の表（`RowCommand`）に足し、記録は `record_resumed` が書く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_cmd_seats` | `src/ndf/progress/plan/cli.py` | 変更 | 変えない | 項目を `{"name", "standby": "phase" \| "approval" \| null}` にする |
| `_row_resumed` | `src/ndf/progress/plan/cli.py` | 変更 | 変えない | `a.act`・`a.answered` を `record_resumed` へ渡す |
| `row resumed` の引数 | `src/ndf/progress/plan/cli_parser.py` | 変更 | `--act <キー>`（任意・1 回）、`--answered <キー>`（任意・`action="append"`） | 入出力のコントラクトの形で受ける |
| `record_resumed` | `src/ndf/progress/lane/__init__.py` | 変更 | `(conn, sprint_id, actor, act: Optional[str] = None, answered: Sequence[str] = ()) -> Optional[int]` | `act` があれば `row_resumed` の中身に `act`・`answered` を載せる |
| `Seats` | `src/ndf/domains/relay/seats.py` | 変更 | `Seats(names, note, legacy, unreadable, standby: Optional[tuple[str, ...]] = ())` | 待機レーンの名前を持つ |
| `read` | `src/ndf/domains/relay/seats.py` | 変更 | 変えない | 項目の `standby` が文字列の名前を `standby` に集める |

`--answered` を `append` にするのは、入出力のコントラクトの「1 つの `--answered` の後に値を並べる形は受けない」を、引数の解釈の側で守るためである（`nargs="+"` にしない）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `row resumed` の引数 | `--answered` の後に 2 つの値を並べた | 打ち方の誤り | `argparse` | 今の引数の誤りと同じく断る | 引数の誤りの結果 JSON・終了コード 2 | 実行し直す |
| `read` | 項目の `standby` の形が違う | 旧い版の `ndf lanes seats` | 項目の読み | その名前を待機として扱わない（多い側に倒れる） | 無し | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_cmd_seats` | 待機レーンの項目に理由 | 待機でないレーンは `null` | — |
| `row resumed` の引数 | `--act K --answered A --answered B` で `answered == [A, B]` | `--act` が無ければ中身を持たない今の事象 | `--answered A B` は断る |
| `read` | `standby` の名前を集める | `standby` の無い旧い出力では空 | 形の違う項目は飛ばす |

## `relay/cli.py`・`relay/hub.py`

満たす決定: 決定 4・6、受け入れ条件 4、不変条件 I4・I6・I7

分け方の理由: 決定 6 の「ハブは `held` と同じく受けた名前を使い、本数から引く」により、要求の読み方（`_standby`）を `_held` と並べる。通常の `spawn`・`restart` の排他は、要求を組む `_hub` の中で `_lane_seats` の前から `hub.submit` の後までを 1 つの関数で包む（決定 4 の「通常の起動」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_under_admit_lock` | `src/ndf/domains/relay/cli.py` | 新設 | `(ctx: hub.Context, body: Callable[[], hub.Outcome]) -> hub.Outcome` | 起動の排他を `relay.hub-wait` の秒まで待って取り、`body` を呼んで放す。取れなければ要求を送らずに断りの結果を返す |
| `_lane_seats` | `src/ndf/domains/relay/cli.py` | 変更 | `(ctx) -> tuple[Optional[list[str]], bool, list[str], list[str]]` | 返りの 4 つ目に待機レーンの名前を足す |
| `_hub` | `src/ndf/domains/relay/cli.py` | 変更 | 変えない | 置き換えの起動は `--standby` を要求の `standby` へ載せる。通常の `spawn`・`restart` は `_under_admit_lock` の中で `_lane_seats` を読み、`held`・`standby` を載せて `hub.submit` する |
| `_parser` | `src/ndf/domains/relay/cli.py` | 変更 | 変えない | `spawn` に `--standby`（`append`。`--replace` を要する）、`answer` に `--require-cache` を足す |
| `_standby` | `src/ndf/domains/relay/hub.py` | 新設 | `(req: Mapping[str, Any]) -> tuple[str, ...]` | 要求の `standby` のうち `held` にある名前だけを返す。無い・形が違えば空 |
| `_over_cap` | `src/ndf/domains/relay/hub.py` | 変更 | `(ctx, running, target, held=(), standby=()) -> Optional[Outcome]` | 本数を `｜(動いているラッパー ∪ held) − standby − 対象｜` で数える |
| `_spawn_admitted`・`restart` | `src/ndf/domains/relay/hub.py` | 変更 | 変えない | `_standby(req)` を `_over_cap` へ渡す。`held` にある名前の通常の起動を断る今の判定は変えない（I7） |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_under_admit_lock` | `relay.hub-wait` の間に排他を取れない | 計画の起動が長く排他を持つ | `durable_locks.admit_lock` の `AdmitBusy` | 要求を送らずに断る | 結果 JSON の `stopped`（原因 `admit_busy`、要求を送っていない旨）・終了コード 1 | 利用者が実行し直してよい（何も送っていない） |
| `_standby` | `held` に無い名前 | 頼む側の誤り | 名前の照合 | 無視する（I7） | 無し | — |
| `_parser` | `--standby` だけで `--replace` が無い | 打ち方の誤り | 引数の検査 | 断る | 引数の誤り・終了コード 2 | 実行し直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_over_cap` | `standby` の名前のラッパーが動いていても本数に入らない | 上限ちょうどで通り、1 つ多ければ断る | `held` に無い `standby` の名前は引かない |
| `_hub`（通常の起動） | 計画が排他を持つ間は待ち、放された後に `ndf lanes seats` を読む | 待機中の名前の通常の `spawn` は、登録の席と起動引数を変えずに断る | `relay.hub-wait` を越えたら送らずに断る |

## `plan/deliver.py`

満たす決定: 決定 4・8、受け入れ条件 9

分け方の理由: 「処理の流れ」の「回答が複数あるとき」による。回答の部分（今の `_what`）と、末尾の再開と工程の続行（`resume_commands`）を分けて組むので、複数の回答を連結する `leave_line` を新設し、1 件の `answer_line` は同じ部品で組む。リクエストを閉じる条件は、予約に覆われたリクエストかで分ける（決定 4 の「リクエストを閉じる」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `leave_line` | `src/ndf/progress/plan/deliver.py` | 新設 | `(plan: str, requests: Sequence[lane.Request], row: lane.LaneRow, loop: Optional[str], act: str, takeover: bool) -> str` | 覆った回答の部分を計画の並びの順に並べ、末尾で 1 回だけ `resume_commands(..., act, answered)` の再開と工程の続行を指示する 1 行 |
| `answer_line` | `src/ndf/progress/plan/deliver.py` | 変更 | `(plan, request, row, loop, takeover=False, act: Optional[str] = None) -> str` | `act` があれば `row resumed` に `--act` と `--answered <そのリクエスト>` を載せる |
| `to_wrapper` | `src/ndf/progress/plan/deliver.py` | 変更 | `(wrapper: str, tool_use_id: str, line: str, run=None, require_cache: bool = False) -> dict[str, Any]`（`wrapper` はレーンのラッパーの名前で、呼び手が `launch.wrapper_name(repo, plan, lane_name)` で組む） | `require_cache` なら `--require-cache` を付ける。結果を、確定して入らない（`{"ok": False, "settled": True, "cause": ...}`。原因は `cache_expired`・`unsupported`・`no_question`・`not_entered`）と、未確定（`{"ok": False, "pending": True, "attempt": ...}`）に分けて返す。未確定の `attempt` は、`ndf relay answer` の結果の `cause.instance` から読む（下の `_answer` の行） |
| `withdraw_attempt` | `src/ndf/progress/plan/deliver.py` | 新設 | `(wrapper: str, tool_use_id: str, attempt: str, run=None) -> Literal["withdrawn", "taken", "settled", "busy"]` | `ndf relay answer --withdraw <attempt>` を打ち、結果の `metrics.withdraw` を読む（下の `_answer` の行）。`withdrawn` は要求を消せた（この試行は入らない）、`taken` はラッパーが既に要求を取った（結果を待つ）、`settled` は既に結果がある、`busy` はラッパーの排他を取れなかったか、結果を読めなかった（取り下げたか分からない）。`withdrawn` のときだけ、呼び手は試行が入らないとみなしてよい。ほかの 3 つは結果が未確定なので、呼び手は予約を残し、次の周の照合でこの試行の結果を確かめる |
| `_received` | `src/ndf/progress/plan/deliver.py` | 変更 | `(view: lane.PlanView, request: lane.Request, rows: list[lane.LaneRow]) -> tuple[str, bool]` | 回答を載せた作業のキーと、受け取ったかを返す。予約に覆われたリクエスト（`waits.covering`）は、予約の行を作業とし、`waits.acted(行, 予約, キー)` が真のときだけ受け取ったとする。予約から待ちに戻されたリクエスト（そのキーの最後の記録が `standby_returned`）は、次の予約がそのキーの受領を記録するまで受け取っていないとする。戻した後に同じ行の別の質問の返送で打たれた行全体の再開で、戻した回答まで閉じないためである。どちらでもないリクエストは、今の作業の引き方で行を引き、行全体の再開の番号（`resumed_whole_seq`）が回答の番号以上かで比べる。予約を指定した再開は数えない |
| `close_delivered` | `src/ndf/progress/plan/deliver.py` | 変更 | 変えない | `_received` が真のときだけ閉じる。回答を渡した記録だけで閉じるのは、予約に覆われず、作業も特定できない回答に限る |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `leave_line` | 回答の部分が組めない（作業が空） | 行が終わった | 呼び手の写し | 呼び手（`_send_leave`）が打たずに `stale` で返す | 無し | 次の周で決め直す |
| `to_wrapper` | ラッパーが `require_cache` に対応しない・対応が分からない | プラグインの更新の途中の旧いラッパー・状態のファイルを読めない | `ndf relay answer` が要求を書く前に読む、ラッパーの状態（`wrapper.json`）の `answer_features` | 要求（`answer.json`）を書かずに `unsupported` を返す。`to_wrapper` は確定して入らない結果として返し、`_send_leave` が続きの起動へ進む | 無し | — |
| `to_wrapper` | 結果の待ち時間を過ぎた | ラッパーが処理していない・遅い | `ndf relay answer` の `pending` | 未確定として返す。`_send_leave` が `withdraw_attempt` で取り下げてから続きの起動を決める | 無し | — |
| `withdraw_attempt` | 取り下げたか分からない: `busy` | ラッパーの排他を取れない・`ndf relay answer` が終わらない・結果を読めない | `ndf relay answer --withdraw` の結果 | `busy` を返す。`_send_leave` は試行が入らないとはみなさず、予約を残して `in-flight` の待ちを返す | 無し | 次の周の照合で、この試行の結果を確かめる |
| `close_delivered` | 受領が一部だけ | 2 件の回答の 1 件だけを受領 | `_received` | 載ったリクエストだけ閉じる。残りのキーは `_return_reservation` が戻すので、承認の待ちに戻る | 無し | 次の周で、戻したキーだけを覆う待機を出る手が同じ回答を送り直す |

旧いラッパーへ返送しないのは、決定 2 の「不明を失効とみなす」と同じ考えで、確かめられない会話へ返さないためである。旧いラッパーは要求を受けると、キャッシュを確かめずに子を止めて回答する。そのため、要求を書いた後の結果で非対応を知るのでは遅く、要求を書く前にラッパーの対応を確かめる。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `leave_line` | 2 件の回答の部分が並び、`row resumed --act K --answered A --answered B` と工程の続行が末尾に 1 回 | 1 件なら `answer_line(..., act=K)` と同じ指示 | — |
| `close_delivered` | `act` と `answered` が一致する `row_resumed` で閉じる | `answered` が 1 件だけなら、そのリクエストだけ閉じる | `act` の違う前の `row_resumed` では閉じない。予約の外の回答は、予約を指定した `row_resumed` では閉じない。作業を特定できない回答も、予約に覆われたら渡した記録では閉じない |

## `relay/wrapper_answer.py`・`relay/signals.py`・`relay/keep_cache.py`

満たす決定: 決定 2・8、受け入れ条件 9

分け方の理由: 決定 2 の「キャッシュの確かめ方」により、寿命の判定は会話の記録だけから決まる純粋な関数として、キャッシュの起床と同じモジュール（`keep_cache.py`）に置く。寿命別の書き込みの読み方（`_split_writes`・`ttl_of`）と呼び出しごとの行の並べ方（`_call_rows`）を同じモジュールの中で使えるためである。今の `last_turn` は Stop の hook の手がかり（`last_message`・`started`）を前提にし、末尾から遡って書き込みを探す読み方を持たないので、`last_turn` は使わず、遡る読み方を `reusable` に新設する。ラッパーは子を止める直前に `reusable` を呼ぶだけにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `reusable` | `src/ndf/domains/relay/keep_cache.py` | 新設 | `(tail: str, now: float, margin: float) -> CacheLeft` | 末尾の最後の応答の時刻を起点に、決定 2 の表で寿命を決め、`now` が起点 + 寿命 − `margin` の内かを返す |
| `CacheLeft` | `src/ndf/domains/relay/keep_cache.py` | 新設 | `CacheLeft(alive: bool, reason: str)` | `reason` は `1h`・`5m`・`no-write`・`no-cache`・`unreadable` のどれか |
| `_cache_alive` | `src/ndf/domains/relay/wrapper_answer.py` | 新設 | `(self, sec: Section) -> bool` | 子の会話の記録の末尾を `relay.transcript-tail` の大きさで読み、`reusable` に今の時刻と `cache.wake` の余白を渡す |
| `_stop_for_answer` | `src/ndf/domains/relay/wrapper_answer.py` | 変更 | 変えない | 質問の ID と会話の照合の後、要求が `require_cache` なら子を止める前に `_cache_alive` を呼び、偽なら `expired` を返す。子を止めると決めたら、同じ `STOP_LOCK` の中で試行の正本に `taken` を書き、`answer.json` を消してから子を止める（正本を書けなければ要求を残して子を止めない）（これまでは排他の外の `_on_answer` で消していた）。排他を放した後に取り下げが来ても、消した要求は取り下げの対象にならない |
| `_write_state` | `src/ndf/domains/relay/wrapper.py` | 変更 | 変えない | `wrapper.json` に `answer_features: ["attempt", "require_cache", "withdraw"]` を書く。この項目の無い状態のファイルは、対応しない旧いラッパーとして読む。今の子のプロセスの ID を `child_pid`（子がいなければ null）として書き、書き直しを省く判定の鍵にも含める。回答を入力すると、ラッパーは同じ区間（`section`）のまま子を起動し直すので、区間の番号では起動し直したことが分からないためである。`child_pid` の無い旧いラッパーでは、ラッパーの `pid` が予約のときと同じなら、子は予約より前からいたものと読む。旧いラッパーは `--require-cache` の返送を `unsupported` で断るので、予約の後に回答を入力して子を起動し直すことが無く、続きの起動は新しいラッパーへ置き換わって `pid` が変わるためである |
| `withdraw_answer` | `src/ndf/domains/relay/signals.py` | 新設 | `(directory, tool_use_id, attempt, wait) -> Literal["withdrawn", "taken", "settled", "busy"]` | 排他（`STOP_LOCK`）を取得できなければ `busy` を返す。同じ質問と試行の要求が残っていれば、取り下げの目印 `answer-withdrawals/<attempt>` を置き、試行の正本に取り下げを記録してから要求を削除し、`withdrawn` を返す。目印か記録に失敗した場合は要求を残し、`busy` を返す。目印を記録より先に置くのは、目印の無い取り下げの記録が次の回答の片付けから漏れないようにするためである。要求が残っていなければ、正本の状態で決める。結果（`entered`・`failed`・`cache-expired`）なら `settled`、`taken` なら `taken`（結果を待つ）、`withdrawn` なら `withdrawn` を返す。正本も無い試行は、ラッパーが取る前に次の回答の要求で置き換わった試行なので、入力されることはなく `withdrawn` を返す。正本が読めず要求も残っていなければ、確定したかが分からないので `taken` を返す |
| `write_attempt`・`attempt_state`・`attempt_result` | `src/ndf/domains/relay/signals.py` | 新設 | `write_attempt(directory, tool_use_id, attempt, state, detail="") -> None`・`attempt_state(directory, tool_use_id, attempt) -> Optional[str]`・`attempt_result(directory, tool_use_id, attempt) -> Optional[dict]` | 試行ごとの正本 `answer-attempts/<attempt>.json` を読み書きする。正本は質問の ID と試行の状態（`withdrawn`・`taken`・`entered`・`failed`・`cache-expired`）を持ち、状態が変わるたびに同じファイルを上書きする。取り下げとラッパーは、どちらも `answer.json` を消す前に正本を書く。正本はラッパーの再起動の後も消さない。再起動の後に同じ取り下げを再実行しても、`settled` が `taken` に変わらず、`withdrawn` も `taken` に変わらないようにするためである（`_reconcile` はラッパーが終わった後に取り下げを再実行する）。取り下げの記録（`withdrawn`）だけは、次の試行の要求を書くとき（`write_answer`）に消す。呼び出し元は次の試行へ移っており、前の試行の取り下げはもう実行されない。消した試行は正本も要求も無いので、取り下げを再実行しても `withdrawn` を返す。時刻で切る保持期間は持たず、ほかの記録はラッパーの保存先ごと片付ける。試行の状態を試行ごとのファイルに持つ理由は、取り下げが 1 つのファイルを読むだけで判定できるためである。履歴を 1 つのファイルに追記する案は、確定の判定のたびに履歴全体を読む必要があり、結果のファイルと履歴の 2 か所に同じ確定を持つことになるので採らない。この形では、ラッパーが要求を取るときに正本へ `taken` を 1 回書く。これは回答 1 件につき 1 回の書き込みで、利用者が回答するときにしか起きない。`taken` を書かない案は、正本の無い試行が「置き換わって入力されない」のか「ラッパーが処理中」なのかを区別できず、取り下げが誤った結果を返すので採らない |
| `_on_answer` | `src/ndf/domains/relay/wrapper_answer.py` | 変更 | 変えない | `expired` なら子を止めず質問を閉じず、要求を消して結果 `cache-expired` を書く |
| `_answer_result`・`_answer_failed` | `src/ndf/domains/relay/wrapper_answer.py` | 変更 | 引数に `attempt: Optional[str]` を足す | 結果に要求と同じ `attempt` を書く |
| `write_answer` | `src/ndf/domains/relay/signals.py` | 変更 | `(directory, tool_use_id, line, wait, attempt: str, require_cache: bool = False) -> str` | 要求に `attempt`・`require_cache` を載せる。前の試行の要求は、1 回の rename で新しい要求に置き換える。置き換える前に前の試行へ何も記録しないので、新しい要求の保存に失敗しても、前の要求は残ってラッパーが処理する。前の試行の結果が `entered` 以外なら同じ排他の中で消す |
| `write_answer_result` | `src/ndf/domains/relay/signals.py` | 変更 | `(directory, tool_use_id, result, detail="", attempt: Optional[str] = None) -> bool` | `attempt` があれば先に試行の正本へ結果を書き、書けたときだけ `answer-result.json` に `attempt` 付きで書く。正本を書けなければ偽を返し、ラッパーは要求を残して次の見回りで書き直す |
| `read_answer_signal`・`read_answer_result` | `src/ndf/domains/relay/signals.py` | 変更 | 変えない | `attempt`・`require_cache` を返りに含める。`ANSWER_RESULTS` に `cache-expired` を足す |
| `_answer` | `src/ndf/domains/relay/cli.py` | 変更 | 変えない | 試行ごとに `attempt` を作り、`--require-cache` を要求へ渡し、`cache-expired` を結果の原因 `cache_expired` で返す。`--require-cache` のときは、要求を書く前に `wrapper.json` の `answer_features` を読み、`require_cache` が無いか読めなければ要求を書かずに原因 `unsupported` で返す。結果の待ち時間を過ぎたら原因 `pending` で返し、その試行の `attempt` を `cause.instance` に載せる。`--withdraw <attempt>` なら、`withdraw_answer` の結果を次のように返す。`withdrawn`・`taken`・`settled` は `status: ok` とし、その値を `metrics.withdraw` に載せる。`busy`（排他を取れないか、取り下げを記録できなかった）は `metrics.withdraw` に載せず、`status: stopped`・`cause.kind: transient` で返す。試行 ID の形が違うときの `invalid` と、取り下げに対応しない旧いラッパーへの `unsupported` も、`metrics.withdraw` を載せない。受け手（`deliver.withdraw_attempt`）は、`metrics.withdraw` に 3 つのどれかが無ければ `busy` とみなし、予約を残す。どちらも結果のトップレベルには置かない。共通の結果生成関数（`ndf.contracts.result.result`）は、トップレベルに知らない項目を受け付けないためである。`cause.instance` は、停止理由ごとの個別の値を載せる共通の結果の欄なので、共通の結果のスキーマを変えずに使える。`metrics` は項目を閉じているので、リレーの結果のスキーマ（`contracts/schemas/io/relay.result.schema.json`）に `withdraw` を足す。停止理由の表には `pending`・`cache_expired`・`unsupported` を足す |
| `_wait_result` | `src/ndf/domains/relay/cli.py` | 変更 | `(directory, tool_use_id, attempt: str, deadline) -> Optional[dict[str, Any]]` | 自分の `attempt` の結果を試行の正本から読む。試行の ID に対応しない旧いラッパーの結果だけは、`answer-result.json` の試行の ID の無い結果を読む |

- `reusable`
  - 事前条件: `tail` は会話の記録の末尾の文字列。`now` と記録の時刻は同じ時計（UNIX 時刻）
  - 事後条件: 状態の `ttl` を読まない。同じ `tail` と `now` からは同じ結果になる
  - 副作用: 無し
- `_cache_alive`
  - 副作用: 会話の記録のファイルの読み取り

#### 取り下げの目印を置く理由（実測）

この設計では、取り下げた試行の一覧を、試行の正本とは別に目印のファイル（`answer-withdrawals/<attempt>`）として持つ。次の回答の要求を書くとき（`write_answer`）に取り下げの記録を片付けるので、目印が無ければ、正本をすべて読んで `withdrawn` を探すことになる。確定した試行（`taken` と結果）の正本はラッパーの保存先がある間は消さないので、読む件数はその保存先で回答した回数とともに増える。目印は正本から導ける値の写しなので、回答 1 回と取り下げ 1 回の所要時間を、目印あり（今の実装）と目印なし（正本をすべて読む片付け）で測って比べた。

測り方: 2026-12-10、開発用の環境（8 コア、ext4）で、確定した試行の正本を 0〜5000 件置いた保存先へ、回答の要求を書く処理（`write_answer`）と取り下げ（`withdraw_answer`）を 300 回ずつ繰り返し、1 回あたりの中央値を取った。2 つの形は、片付けの関数と目印を置く関数だけを差し替え、ほかは同じ経路を通した。

| 確定した試行の件数 | 目印あり: 回答 + 取り下げ | 目印なし: 回答 + 取り下げ | 目印あり: 取り下げの無い回答 | 目印なし: 取り下げの無い回答 |
| --- | --- | --- | --- | --- |
| 0 | 213 µs | 182 µs | 424 µs | 531 µs |
| 10 | 220 µs | 312 µs | 483 µs | 618 µs |
| 100 | 220 µs | 1,333 µs | 586 µs | 1,218 µs |
| 1,000 | 227 µs | 11,630 µs | 486 µs | 11,797 µs |
| 5,000 | 378 µs | 65,190 µs | 529 µs | 65,466 µs |

目印ありの所要時間は、確定した試行の件数によらずほぼ一定だった。目印を置く負担は取り下げ 1 回あたり約 20 µs（件数 0 で 104 µs と 84 µs の差）で、確定した試行が 10 件の時点で、目印なしの片付けで読む時間のほうが大きくなった。目印なしでは、取り下げの無い回答でも正本をすべて読むので、件数に比例して遅くなる。そこで目印を置く形を採る。どちらの形の差も、`ndf relay answer` の 1 回のプロセスの起動（同じ環境で `ndf.domains.relay.cli` を読み込むまでに 1.1〜1.5 秒）よりは小さい。それでも目印を採るのは、回答の回数が増えても所要時間が増えない形にするためである。

#### 処理中の回答をラッパーの状態に書く理由（実測）

この設計では、ラッパーが回答の要求を取ってから結果を書くまで、その回答の質問と試行の ID を、ラッパーの状態のファイル（`wrapper.json`）の `taking` という項目に書いておく。`taking` の値は `{"tool_use_id": <質問の ID>, "attempt": <試行の ID>}` の JSON のオブジェクトである。待機を出る手が予約を引き継いだとき、その回答が処理中かを、すべての試行の正本を読まずに確かめるためである。照合は状態を 1 回だけ読む。`taking` の質問が予約の質問と同じときだけ、`taking` が指す試行の正本を 1 件読む。

回答を受け取ったラッパーは、次の順に状態を書く。予約を引き継いだ照合（`_in_flight`）は、各時点で表の右の列の値を読んで処理中と判定する。

| 時点 | ラッパーが書くもの | 照合が処理中と判定する根拠 |
| --- | --- | --- |
| 要求を取る | 状態の `taking` に質問と試行の ID を書き、正本へ `taken` を書いてから `answer.json` を消す | `taking` が指す試行の正本が `taken` |
| 子を起動し直している間 | 何も書かない（同じプロセスのまま子を止めて起動し直す） | 同上（`answer.json` は無く、状態の `child_pid` もまだ前の子のまま） |
| 起動し直した後 | `_write_state` が状態の `child_pid` を新しい子の ID に書き直す（`taking` はそのまま） | 同上。加えて、`pid` と `child_pid` の組が予約のときの組と違う |
| 結果を書く | 正本を結果（`entered` など）で上書きし、`answer-result.json` を書く。`taking` は次に要求を取るまで残す | 結果を記録した試行は、正本が `taken` でないので処理中と判定しない。結果が `entered` なら受領として扱う。予約全体が処理中かは、これとは別に、ハブに残る要求や予約の後に起動した子も確かめて判定する |
| ラッパーが結果を書かずに終わり、次のラッパーが起動した | 次のラッパーは、ラッパーの錠を取った直後に、`taking` の無い状態（`starting`）を書き直す | 前の実行の `taking` は状態に残らないので、処理中と判定しない |

照合は、ラッパーの状態の読み取りを 1 回にまとめる。同じ読み取りの結果を、処理中の回答の見分け（`taking`）と、予約の後に起動した子の見分け（`pid` と `child_pid`）の両方に使う。照合で読む質問が何件あっても、状態の読み取りは増えない。`taking` は結果を書いた後も次に要求を取るまで残るので、状態を読むだけでは処理中と決めない。試行の正本は、`taking` の質問が予約の質問と同じときに限って読む（`Probe.taken`）。このとき、ラッパーの保存先は状態を読んだときに求めたもの（`WrapperState.where`）を使い、プラグインの定義（`plugin.json`）を読み直さない。

新しく予約するとき（`_reserve`）は、状態から `pid` と `child_pid` の組だけを使い、試行の正本は読まない。予約はマシンと計画の排他の中で書くので、排他の中の読み取りを増やさないためである。

状態は、ラッパー自身が書き換え続けているファイルである。そのため、要求を取ったことを示すために別のファイルを置くことも、消すことも、追記することもない。ラッパーが起動し直すと状態は書き直されるので、片付けの手順も要らない。

`taking` を書いた後、正本へ `taken` を書く前にラッパーが終わっても、`taking` は `taken` でない試行を指すので処理中とは判定されない。`taking` を書けなければ、ラッパーは要求を取らず、次の見回りで取り直す。状態は質問の止まりの間にも書くが、`taking` を書き足すだけの書き込みでは、止まりの知らせを送り直さない。

これまでの版では、ラッパーの保存先に、試行ごとの空の目印のファイルや、質問ごとの索引のファイルを置いていた。目印は消すときに、索引は追記するときに、利用者が同じ名前で置いたファイルを消したり書き換えたりするおそれがあった。また、前の実行が残した目印や索引の行を見分けて片付ける手順が必要だった。この設計では、ラッパーの状態に書くことで、これらをなくす。

##### 形の比較（実測）

目印や状態の `taking` が無いと、照合のたびに正本をすべて読んで `taken` を探すことになる。正本はラッパーの保存先がある間は消さないので、読む件数は、その保存先で回答した回数とともに増える。最初に次の 3 つの形を測った。

- 正本をすべて読む形: 照合で正本をすべて読む
- 1 つのファイルを上書きする形: 最後に取った試行を `answer-taken.json` へ上書きし、照合はそれが指す正本だけを読む
- 空の目印の形: 試行ごとの目印を置き、結果を書いたら消す。照合は目印が指す正本だけを読む

最初の比較の測り方: 2026-12-10、開発用の環境（8 コア、overlay の下の ext4）で、確定した試行の正本を 0〜5,000 件置いた保存先で、回答 1 回分のラッパーの書き込みと照合 1 回を、それぞれ 300 回ずつ繰り返して 1 回あたりの中央値を取った。照合は、一致する `taken` が無い（確定済みの）場合を測った。2 回測り、下の表は 1 回目の値である（2 回目も同じ傾向）。

| 確定した試行の件数 | 正本をすべて読む形: 回答 1 回 | 正本をすべて読む形: 照合 | 上書きの形: 回答 1 回 | 上書きの形: 照合 | 空の目印: 回答 1 回 | 空の目印: 照合 |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | 187 µs | 4 µs | 940 µs | 12 µs | 350 µs | 15 µs |
| 10 | 245 µs | 299 µs | 1,116 µs | 12 µs | 370 µs | 13 µs |
| 100 | 220 µs | 2,084 µs | 955 µs | 11 µs | 362 µs | 15 µs |
| 1,000 | 267 µs | 25,095 µs | 822 µs | 12 µs | 385 µs | 15 µs |
| 5,000 | 265 µs | 160,107 µs | 856 µs | 19 µs | 375 µs | 14 µs |

最初の比較では、書き込みが速い空の目印の形を選んだ。その後、目印と、目印を置き換えた索引に、上に書いた利用者のファイルを消したり書き換えたりするおそれが見つかった。そこで、上書きの形と同じく 1 つのファイルを上書きするが、新しいファイルを足さずに、ラッパーが既に書いている状態に `taking` を書き足す形に替えた。上書きの形と同じく、書き込みは目印より遅くなる。この形を、実装（`Wrapper._note_taking`・`leave_probe.wrapper_state`）と同じ書き込みと読み取りで測った。各列が含む処理は次のとおりである。

- 回答 1 回（`taking` なし）: 正本へ `taken` を書き、結果で上書きする
- 回答 1 回（`taking` あり）: 上の 2 回の書き込みに、実際のラッパーと同じ項目の状態（`wrapper.json`）の書き直し 1 回を加える
- 正本をすべて読む照合 1 回: 状態を 1 回読み（子の見分けに使う）、正本をすべて読む
- 状態の照合 1 回: 状態を 1 回読み（`leave_probe.wrapper_state`）、`taking` が指す正本を 1 件読む（`leave_probe.attempt_taken`）。`taking` の質問が予約の質問と同じ場合の、読み取りが最も多い経路である。状態の 1 回の読み取りで、子の見分けにも使う値がそろう

どちらの照合も、ラッパーの保存先を求めるためのプラグインの定義（`plugin.json`）の読み取りは含めない。この読み取りは、どちらの形でも状態の読み取り 1 回につき 1 回である。

2 回測った。下の表は 1 回目の値である。2 回目の値は本文で触れる。この測定は最初の比較とは別の日時で、環境の負荷が違うため、回答 1 回の所要時間の絶対値は最初の比較と同じではない。この測定は、状態などの書き込みが一時のファイルを乱数の名前で排他的に新しく作ってから置き換える形（`signals.replace_text`）になった後の実装で取った。

| 確定した試行の件数 | 回答 1 回（`taking` なし） | 回答 1 回（`taking` あり） | 正本をすべて読む照合 1 回 | 状態の照合 1 回 |
| --- | --- | --- | --- | --- |
| 0 | 225 µs | 879 µs | 77 µs | 55 µs |
| 10 | 258 µs | 863 µs | 438 µs | 65 µs |
| 100 | 315 µs | 946 µs | 3,580 µs | 49 µs |
| 1,000 | 272 µs | 957 µs | 36,793 µs | 38 µs |
| 5,000 | 309 µs | 983 µs | 179,945 µs | 68 µs |

回答 1 回の中央値の差（`taking` あり − なし）は、件数ごとに、1 回目で 605〜685 µs、2 回目で 563〜714 µs だった。この値は 300 回の中央値どうしの差で、1 回ごとの増分の上限ではない。状態の照合の中央値は、2 回の測定を通して 38〜68 µs で、確定した試行の件数によらなかった。

状態に書く形は、回答のたびに書き込みが増え、照合のたびに読み込みが減る。そのため、得になるかは照合と回答の回数の比で決まる。照合 1 回で減る時間を回答 1 回で増える時間で割れば、照合 1 回で何回分の回答の増分を取り戻せるかが分かる。下の表では、照合 1 回で減る時間を 1 回目の測定の値で求めた。回答 1 回で増える時間は、件数ごとの値ではなく、2 回の測定で観測した中央値の差のうち最も大きい 714 µs として計算した。

| 確定した試行の件数 | 照合 1 回で減る時間 | 照合 1 回で取り戻せる回答の回数（増分を 714 µs とした場合） |
| --- | --- | --- |
| 0 | 22 µs | 0 回（取り戻せない） |
| 10 | 373 µs | 0 回（取り戻せない） |
| 100 | 3,531 µs | 4 回 |
| 1,000 | 36,755 µs | 51 回 |
| 5,000 | 179,877 µs | 251 回 |

たとえば確定した試行が 100 件ある保存先では、回答 4 回あたり照合が 1 回あれば、増えた書き込みを取り戻せる。回答が 5 回以上になると、照合 1 回では取り戻せない。確定した試行が 10 件以下の保存先では、照合 1 回では回答 1 回の増分も取り戻せない。

照合と回答の回数の比は測っていない。回答には、照合を通らないものもある。最初の返送で受領まで確かめられた予約と、計画を通さずに利用者が打った `ndf relay answer` では、状態の書き込みだけが増える。逆に、予約が残っている間は、計画を読み直すたびに照合が打たれる。

それでも状態に書く形を採るのは、2 つの理由による。1 つ目は、別のファイルを置かないので、利用者のファイルを消したり書き換えたりするおそれと、片付けの手順がなくなることである。2 つ目は、件数が増えたときの振る舞いである。この測定の範囲（確定した試行 0〜5,000 件）では、回答 1 回の中央値の増分は件数によらず約 0.7 ms 以下で、`ndf relay answer` の 1 回のプロセスの起動（1.1〜1.5 秒）の 0.1% 程度だった。回答を受けたラッパーは、このあと子の Claude Code を止めて起動し直すので、回答 1 回の所要時間に占める割合はさらに小さい。一方、正本をすべて読む照合の中央値は件数に比例して増え、5,000 件では、この測定の 2 回で約 0.18〜0.23 秒、最初の比較で約 0.16 秒だった。正本は保存先がある間は消さないので、件数は回答した回数とともに増え続ける。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `reusable` | 記録を読めない・形が違う | 書きかけの行・圧縮の境 | `transcript.last_context` の `state` | `CacheLeft(False, "unreadable")`（失効とみなす） | 無し | — |
| `reusable` | 遡れる範囲に書き込みが無い・読み出しも 0 | 読んだだけの応答が続く・キャッシュを使っていない | 遡りの終わり | `CacheLeft(False, "no-write" / "no-cache")` | 無し | — |
| `_cache_alive` | 会話の記録の場所が無い | 子の起動の記録が無い | `self._transcript(sec)` | 偽（失効とみなす） | 無し | — |
| `_on_answer` | 失効 | 上の判定 | `_stop_for_answer` の `expired` | 子を止めず、質問を閉じず、`answer.json` を消して `cache-expired` を書く | `ndf relay answer` が `stopped`（原因 `cache_expired`）・終了コード 1 | 起動の手が同じ予約で続きの起動を打つ |
| `_on_answer` | 質問の排他を取れない | hook が持つ | `_stop_for_answer` の `held` | 今のとおり要求を残し、次の見回りで止める直前にもう一度判定する | 無し | — |
| `_wait_result` | 自分の `attempt` の結果が来ない | ラッパーが処理していない・遅い | 締め切り | これまでは期限切れでも `not_entered` を返していた。この設計では、ラッパーが記録した `failed` は CLI が停止理由 `not_entered` に変換する。期限までに結果が得られなければ `cause.kind: pending` とし、試行 ID は `cause.instance` に載せる | `stopped`（`cause.kind` が `pending`、`cause.instance` に試行 ID） | `--withdraw <attempt>` で取り下げてから実行し直す。`taken` なら結果を待つ |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 余白 | 設定値 | `contracts/limits/cache.wake.json` の `seconds`（今の値を読む） | 今の値のまま |
| 末尾の読み幅 | 設定値 | `contracts/limits/relay.transcript-tail.json` の `count`（今の値を読む） | 今の値のまま |
| `attempt` | 内部の値 | `answer.json`・`answer-result.json` | `uuid4().hex` |
| 取り下げの目印 | 内部の値（試行の正本から導ける索引） | `answer-withdrawals/<attempt>`（中身は空） | 取り下げのたびに 1 つ置き、次の回答の要求を書くときに消す |
| 処理中の回答 | 内部の値（試行の正本から導ける値） | `wrapper.json` の `taking`（`{"tool_use_id", "attempt"}`） | ラッパーが要求を取るたびに書き直す。次に要求を取るまで残り、ラッパーが起動し直すと無くなる |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `ndf relay answer` の頼む側（耐久ワークフローか利用者）とラッパーの見回り | `answer.json`・`answer-result.json`・質問のファイル | 今の `STOP_LOCK` の中で要求を書き、前の試行の結果を消す | CLI は自分の `attempt` だけを読むので、前の試行の `cache-expired` を今回の結果と取り違えない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `reusable` | `keep_cache.last_turn`・`ttl_of`・`_split_writes`・`_call_rows`・`transcript.last_context` | `sed -n 60,200p src/ndf/domains/relay/keep_cache.py`・`grep -n "def last_context" src/ndf/adapters/transcript.py` | `ttl_of`・`_split_writes`・`_call_rows`・`transcript.last_context` を使う。`last_turn` は Stop の手がかりを前提にし、遡りを持たないので使わない |
| `_cache_alive` | `wrapper._transcript`・`observe.context_tokens` の末尾の読み方 | `grep -n "transcript" src/ndf/domains/relay/wrapper.py` | 会話の記録の場所は `self._transcript(sec)`、末尾の読み方は `observe` と同じものを使う |
| `_under_admit_lock` | `machine.admit_lock`（移した `durable_locks.admit_lock`） | `grep -n "def admit_lock" src/ndf/progress/lane/machine.py` | 移した関数を使う |
| `_standby` | `hub._held` | `grep -n "def _held" src/ndf/domains/relay/hub.py` | 同じ読み方にそろえ、`held` との照合だけを足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `reusable` | 1 時間の書き込みの応答から 3,600 − 余白 秒の内は生きている | ちょうど 3,600 − 余白 秒は失効。読んだだけの応答は遡った書き込みが 1 時間なら最後の応答の時刻から数える。5 分なら失効 | 遡れる範囲に書き込みが無い・読み出しも 0・形が違う記録は失効（状態に `ttl` があっても） |
| `_on_answer` | 生きていれば今のとおり子を止めて回答で続ける | 排他を取れず保留した後、次の見回りまでに失効したら `cache-expired` | 失効なら子を止めず質問を閉じない |
| `_answer`・`_wait_result` | `cache-expired` の直後の通常の回答は新しい `attempt` の `entered` を返す | 待ち時間を過ぎたら `pending`。その後の `--withdraw` は、ラッパーが要求を取る前なら `withdrawn` で、その後にラッパーが見回っても子を止めない。取った後なら `taken` | 前の試行の結果を今回の結果として返さない。`answer_features` の無い `wrapper.json` へ `--require-cache` を打つと、`answer.json` を書かずに `unsupported` |

## `contracts/workflow/progress.json`・`contracts/limits/parallel-machine.standby.json`

満たす決定: 決定 1・3

分け方の理由: 計画の事象の形は契約が唯一の保存先なので、`standby_left`・`standby_returned` の中身（`lane`・`row`・`act`・`covers`）を契約に書き、書き手は耐久ワークフローに限る。倍率は上限の設定の 1 ファイルに置き、`machine.total_cap` と `status_view` がそこから読む（同じ値を 2 か所に持たない）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| 事象 `standby_left` | `contracts/workflow/progress.json` | 新設 | `{"lane", "row", "act", "covers": [{"reason", "key"}], "child": {"pid", "child_pid"} \| null}` | 空きの予約。`child` は、予約を書いた時点のラッパーの状態（`wrapper.json`）の `pid`（ラッパーのプロセス）と `child_pid`（その時点の子のプロセス）で、ラッパーが無ければ null。待機レーンの子は承認を待つ間も止めずに残る（決定 2）ので、照合はこの組と今の組を比べ、同じなら予約より前から生きている子と読む |
| 事象 `standby_returned` | `contracts/workflow/progress.json` | 新設 | `standby_left` の項目に `"cause": "partial" \| "spent" \| "new_wait" \| "vanished"` を足す | 予約を放す。`cause` は戻した理由で、一部受領なら `partial`、試行が尽きたか `final` の失敗なら `spent`、予約の後に覆われていない待ちが開いたなら `new_wait`、画面へ渡した後に予約の `act` を持つ `row_resumed` の無いままラッパーが消えたなら `vanished`（渡しただけのキーも戻す。畳み込みは `returned-vanished` とし、次の手のキーの `seq` にその番号を含める） |
| 事象 `standby_tried` | `contracts/workflow/progress.json` | 新設 | `{"lane", "row", "act", "outcome": "launching" \| "pending", "attempt"?}` | 予約の手が、後の照合で結果を確かめる試行を打った記録。`launching` は、続きの起動をリレーハブへ頼む直前に書く（起動の成否を待たない）。`pending` は返送の結果が待ち時間の内に確定せず取り下げられなかった（`attempt` はその試行の ID）。記録の番号で試行を見分ける。時刻はラッパーの単調時計と比べられないので使わない |
| `parallel-machine.standby` | `contracts/limits/parallel-machine.standby.json` | 新設 | `{"summary", "factor": 2, "read_by": ["ndf.progress.lane.machine"]}` | 残りうる claude の数の枠の倍率。項目は既存の `factor`（スキーマが 1 以上の数を検証する）を使い、`Policy` と上限の設定のスキーマに項目を足さない |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| 事象 `standby_left` | 形が契約に合わない | 書き手の誤り | 事象を書くときの契約の検査 | 書かずに `ContractError`（`_reserve` は打たずに失敗を返す） | 起動の失敗として数え、尽きたら `launch_failed` | 直すまで実行し直しても同じ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 事象 `standby_left` | 契約どおりの中身は書ける | `covers` が 1 件 | `reason` が `phase`・`approval` 以外は断る |
| `parallel-machine.standby` | `limits.value("parallel-machine.standby", "factor")` が 2 を返す | — | `factor` が 1 未満なら上限の設定の検査が断る |
