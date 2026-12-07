# 並列開発計画: 待機レーンを同時実行の上限に数えず、待機を出るときだけ上限の判定を通すための詳細設計（#5151）

元の設計書: [issue-5151-design.md](./issue-5151-design.md)

## モジュールマップ

触るファイルだけを並べる（`*` は新設）。パスの頭の `plugins/ndf/` は省く。

```text
src/ndf/
├── core/
│   └── durable_locks.py          起動の排他（admit.lock）の取り方を machine.py から移す
├── progress/
│   ├── lane/
│   │   ├── types.py              PlanView・LaneRow に待機の記録と受領の記録を足す
│   │   ├── fold.py               standby_left・standby_returned・row_resumed の中身を畳む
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
    ├── signals.py                回答の要求と結果の attempt・require_cache・cache-expired
    ├── wrapper_answer.py         子を止める直前のキャッシュの確かめ
    ├── seats.py                  ndf lanes seats の standby を読む
    ├── cli.py                    --standby・--require-cache・通常の起動の排他
    └── hub.py                    要求の standby を本数から引く
contracts/
├── workflow/progress.json        事象 standby_left・standby_returned
└── limits/parallel-machine.standby.json *  倍率 2
```

依存の向き: `progress.plan` → `progress.lane` → `core`、`domains.relay` → `core` の一方向で、循環は無い。中継は計画のパッケージを読み込まず、`ndf lanes seats` の子プロセス（`relay/seats.py`）と要求の `standby` だけでつながる（決定 6）。起動の排他は計画と中継の両方が取るので、両方が読める `core/durable_locks.py` に置く（決定 4 の「通常の起動」）。

分け方の理由: 待機の判定は DB を読まない純粋な関数として `waits.py` に置き、許可・`ndf lanes seats`・`ndf lanes status` が同じ関数を読む（決定 1・I1）。数える側（`machine.py`）は判定の結果だけを受ける。耐久ワークフローの判断（`run_decide.py` と切り出した `run_*`・`deliver_decide.py`）は今のとおり純粋な関数で、記録の書き込みと外部コマンドは耐久ステップ（`run.py`）だけが行う。待機を出る手は、今の `Launch` と `Deliver` の両方の性質（許可・予約・返送か起動・照合）を持つので、別の手 `Leave` にして 1 つの耐久ステップで打つ。`Launch` に旗を足して分岐させると、`launch_lane` と `deliver` の両方に予約と照合の分岐が入り、失敗の数え方が 2 か所に分かれるためである。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `src/ndf/core/durable_locks.py` | 変更 | マシンの起動の排他の場所と取り方を持つ | 無し（標準ライブラリ） | モジュール | 新設: `admit_lock_path`・`admit_lock`・`AdmitBusy` |
| `src/ndf/progress/lane/types.py` | 変更 | 畳み込みの型に待機の記録と受領の記録を足す | `ndf.core` | `PlanView`・`LaneRow`・`StandbyMark`・`Wait`・`Standby` | 新設: `StandbyMark`・`Wait`・`Standby`。変更: `PlanView.standby_marks`・`LaneRow.resumed_acts` |
| `src/ndf/progress/lane/fold.py` | 変更 | 計画とレーンの事象を畳む | `types.py` | モジュール | 新設: `_fold_standby`。変更: `_row_from`（`row_resumed` の中身） |
| `src/ndf/progress/lane/waits.py` | 変更 | 待機の唯一の判定 | `types.py` | モジュール | 新設: `standby_of`・`_approval_waits`・`_phase_wait` |
| `src/ndf/progress/lane/machine.py` | 変更 | マシン全体の稼働中の数と残りうる数を数え、許可する | `waits.py`・`launch.py`・`ndf.core.durable_locks` | `PlanLanes`・`Count` | 新設: `standby_seats`・`total_cap`。変更: `lanes_of`・`count`・`over_cap`・`waiting`・`held_seats`・`machine_seats`・`admitted`。削除: `admit_lock`・`LockBusy`・`LOCK_PATH`（`durable_locks` へ移す） |
| `src/ndf/progress/lane/launch.py` | 変更 | 起動の引数を組む | `ndf.core` | `Seat` | 変更: `Seat`・`replace`・`resume_commands` |
| `src/ndf/progress/lane/__init__.py` | 変更 | レーンの行の記録を書く | `fold.py` | モジュール | 変更: `record_resumed` |
| `src/ndf/progress/plan/run_acts.py` | 変更 | 耐久ワークフローの手の型 | 無し | `Leave` | 新設: `Leave` |
| `src/ndf/progress/plan/run_snapshot.py` | 変更 | 判断が読む写し | 無し | `Snapshot` | 変更: `Snapshot.standby` |
| `src/ndf/progress/plan/run_state.py` | 変更 | 判断の状態 | `run_snapshot.py` | `RunState` | 変更: `RunState.standby_waited` |
| `src/ndf/progress/plan/run_decide.py` | 変更 | 次の手を決める | `run_acts.py`・`run_snapshot.py`・`run_state.py`・`deliver_decide.py` | モジュール | 新設: `_leaves`・`_after_leave`。変更: `_launches`・`_candidates`・`_assignable`・`decide` |
| `src/ndf/progress/plan/deliver_decide.py` | 変更 | 返送の手を決める | `run_acts.py`・`run_snapshot.py` | モジュール | 変更: `_deliveries` |
| `src/ndf/progress/plan/deliver.py` | 変更 | 返送の入力を組み、受領でリクエストを閉じる | `lane`・`launch.py` | モジュール | 新設: `leave_line`。変更: `answer_line`・`_received`・`close_delivered`・`to_wrapper` |
| `src/ndf/progress/plan/run.py` | 変更 | 耐久ステップ（記録と外部コマンド） | `machine.py`・`deliver.py`・`launch.py` | モジュール | 新設: `leave_standby`・`_reserve`・`_send_leave`・`_reconcile`・`_return_reservation`。変更: `snapshot_of`・`_retry_without_seat`・`_perform` |
| `src/ndf/progress/plan/status_view.py` | 変更 | `ndf lanes status` の表示 | `machine.py`・`waits.py` | モジュール | 変更: `machine_waits`・`_lane_items`・`_plan_metrics` |
| `src/ndf/progress/plan/cli.py` | 変更 | `ndf lanes` の入口 | `machine.py`・`lane` | モジュール | 変更: `_cmd_seats`・`_row_resumed` |
| `src/ndf/progress/plan/cli_parser.py` | 変更 | `ndf lanes` の引数 | 無し | モジュール | 変更: `row resumed` の引数 |
| `src/ndf/domains/relay/keep_cache.py` | 変更 | キャッシュの寿命の判定 | `ndf.adapters.transcript` | `CacheLeft` | 新設: `reusable`・`CacheLeft` |
| `src/ndf/domains/relay/signals.py` | 変更 | ラッパーとの受け渡しのファイル | 無し | モジュール | 変更: `write_answer`・`write_answer_result`・`read_answer_signal`・`read_answer_result`・`ANSWER_RESULTS` |
| `src/ndf/domains/relay/wrapper_answer.py` | 変更 | 回答の受け渡し | `signals.py`・`keep_cache.py` | `AnswerSteps` | 新設: `_cache_alive`。変更: `_on_answer`・`_stop_for_answer`・`_answer_result`・`_answer_failed` |
| `src/ndf/domains/relay/seats.py` | 変更 | `ndf lanes seats` を読む | 無し | `Seats` | 変更: `Seats`・`read` |
| `src/ndf/domains/relay/cli.py` | 変更 | `ndf relay` の入口 | `hub.py`・`seats.py`・`signals.py`・`ndf.core.durable_locks` | モジュール | 新設: `_under_admit_lock`。変更: `_lane_seats`・`_hub`・`_answer`・`_wait_result`・`_parser` |
| `src/ndf/domains/relay/hub.py` | 変更 | 要求を処理し本数の上限で断る | 無し | モジュール | 新設: `_standby`。変更: `_over_cap`・`_spawn_admitted`・`restart` |
| `contracts/workflow/progress.json` | 変更 | 計画の事象の契約 | 無し | — | 事象 `standby_left`・`standby_returned` |
| `contracts/limits/parallel-machine.standby.json` | 新設 | 生きているラッパーの枠の倍率 | 無し | — | — |

## `lane/waits.py` の `standby_of`

満たす決定: 決定 1、受け入れ条件 1・2・7・8・12、不変条件 I1・I2

分け方の理由: 決定 1 の「判定は `waits.standby_of` の 1 つの関数が持つ。DB を読まない」による。待ちの 2 種類（フェーズの待ちと承認の待ち）は集め方が違うので、それぞれを 1 つの内部関数にし、`standby_of` が覆いの記録と突き合わせる。フェーズの待ちが解けたかは、今の `held_waits`（解けていない待ちの一覧）をそのまま使う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `standby_of` | `src/ndf/progress/lane/waits.py` | 新設 | `(view: PlanView, lanes: Lanes, lane: str) -> Standby` | 1 つのレーンの覆われていない待ちと、そのうち解けた待ちを返す。待ちが空なら待機レーンでない |
| `_phase_wait` | `src/ndf/progress/lane/waits.py` | 新設 | `(view: PlanView, lanes: Lanes, lane: str, row: LaneRow) -> Optional[tuple[Wait, bool]]` | 最後の `row_held` が最後の `row_entered` より新しければ、キーが `row_held` の番号の待ちと、解けたか（`held_waits` が空か）を返す |
| `_approval_waits` | `src/ndf/progress/lane/waits.py` | 新設 | `(view: PlanView, lane: str, row: LaneRow) -> list[tuple[Wait, bool]]` | そのレーンの、閉じていない承認ゲートの質問（区分が `ndf-gate:` で始まる `lane_question`）とリリースのリクエスト（`lane-release`）を、回答の記録があるか（解けたか）と組にして返す |

- `standby_of`
  - 事前条件: `view` と `lanes` は同じ読み取りの写しである
  - 事後条件: スプリントの行が実行中でないレーン、開発ループの行のレーンは空の `Standby` になる。`Standby.waits` は `view.standby_marks` で最後の記録が `standby_left` のキーを除いた待ちで、`Standby.released` はそのうち解けた待ち。`Standby.reserved` は、覆いの最後が `standby_left` で、覆ったキーに成功の記録が無い予約（無ければ None）
  - 副作用: 無し

承認の待ちを「閉じていないリクエスト」で読むのは、この設計でリクエストを閉じるのが受領と取消だけになるためである（決定 4 の「リクエストを閉じる」）。回答の記録があるかで解けたかを決め、閉じたかで待ちが無くなったかを決めるので、2 つの判定に別の記録を使い、I1 の「回答の後も残る」を満たす。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_phase_wait` | `row_held` の番号が 0 か `held` の中身が無い | 旧い記録・壊れた事象 | 関数の頭 | 待ちとして返さず、`standby_of` が「判定に必要な値を欠く」とする | 無し | 再実行の必要無し |
| `_approval_waits` | 承認のリクエストの区分（`reason`）が無い | 旧い記録 | 区分の読み | 承認の待ちに数えない | 無し | 同上 |
| `standby_of` | 判定に必要な値を欠く | 上の 2 つ | 2 つの内部関数の返り | 空の `Standby` を返す（待機にせず、多い側に倒して 1 本と数える。I2） | 無し | 同上 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `standby_of` | `row_held` が `row_entered` より新しいレーンはフェーズの待ちを 1 つ持つ。`ndf-gate:` の質問が開いたレーンは承認の待ちを持ち、回答の記録の後も `released` に入るだけで待ちに残る | 同じキーに `standby_left` の後で `standby_returned` があれば覆われていない。`standby_left` だけなら覆われている。待ちが 2 つで片方だけ解けていれば `released` は 1 つ | 区分の無い質問・`ndf-ask:` の質問・終わった行・開発ループの行・取消したリクエストは待ちにならない。`row_held` の番号を欠く行は空の `Standby` |

## `lane/fold.py`・`lane/types.py`

満たす決定: 決定 1・4、受け入れ条件 9、不変条件 I1・I3

分け方の理由: 決定 1 の「出たことは `standby_left` で書く」と決定 4 の「予約の引き継ぎ」を、畳み込みの型が持つ。覆いはキーごとに最後の記録だけが効くので、`(レーン, 理由, キー)` を鍵にした辞書にする。`row_resumed` の `act`・`answered` は、照合とリクエストを閉じる判定で行ごとに引くので、行の型に持たせる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `StandbyMark` | `src/ndf/progress/lane/types.py` | 新設 | `StandbyMark(kind: str, act: str, row: str, seq: int, at: datetime, covers: tuple[Wait, ...])` | 1 件の `standby_left`（`kind="left"`）か `standby_returned`（`kind="returned"`） |
| `Wait` | `src/ndf/progress/lane/types.py` | 新設 | `Wait(reason: str, key: str)` | 待ち 1 つ（理由は `phase` か `approval`） |
| `Standby` | `src/ndf/progress/lane/types.py` | 新設 | `Standby(waits: tuple[Wait, ...], released: tuple[Wait, ...], reserved: Optional[StandbyMark])` | `standby_of` の返り |
| `PlanView.standby_marks` | `src/ndf/progress/lane/types.py` | 変更 | `dict[tuple[str, str, str], StandbyMark]`（鍵は レーン・理由・キー） | キーごとの最後の覆いの記録 |
| `LaneRow.resumed_acts` | `src/ndf/progress/lane/types.py` | 変更 | `tuple[tuple[str, tuple[str, ...]], ...]` | `act` を持つ `row_resumed` の（手のキー, 受け取った承認のキー）の並び |
| `_fold_standby` | `src/ndf/progress/lane/fold.py` | 新設 | `(view: PlanView, ev: model.Event) -> PlanView` | `standby_left`・`standby_returned` の `covers` のキーごとに `standby_marks` を上書きする |
| `_row_from` | `src/ndf/progress/lane/fold.py` | 変更 | 変えない | `row_resumed` の中身に `act` があれば `resumed_acts` へ足す。中身の無い今の `row_resumed` は今のまま `resumed_seq` だけを進める |

同じキーに `standby_left` が続いても、辞書の上書きなので 1 つに畳まれる（入出力のコントラクトの「同じキーに `standby_left` が続いても 1 回と畳む」）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_fold_standby` | `covers` が配列でない・`reason` が `phase`・`approval` 以外 | 契約の検査を通らない旧い記録 | 畳み込み | 契約（`progress.json`）の検査が書く前に断るので、畳み込みでは形の違う項目を飛ばす | 無し | 飛ばした覆いは無いものとして読む（待機に残る。多い側に倒れる） |
| `_row_from` | `answered` が文字列の配列でない | 同上 | 畳み込み | `answered` を空として `act` だけを載せる | 無し | 受領の記録が無いので、照合は打ち直しへ進む |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_fold_standby` | 2 つのキーを覆う `standby_left` が 2 つの鍵を書く | 同じキーに `left`・`left` は最後の 1 つ。`left`・`returned` は `returned` | 形の違う `covers` の項目は飛ばす |
| `_row_from` | `--act K --answered A --answered B` の `row_resumed` が `resumed_acts` に `(K, (A, B))` を足す | `act` の無い `row_resumed` は `resumed_acts` を変えない | `answered` が配列でなければ `(K, ())` |

## `lane/machine.py` と `core/durable_locks.py`

満たす決定: 決定 2・3・4・6、受け入れ条件 1〜5・7・10・12、不変条件 I2・I4・I5

分け方の理由: 決定 6 の「数え方を 1 か所に保つ」により、待機レーンの名前は `standby_seats` が作り、許可とハブへ同じ値を渡す。稼働中の数と残りうる数は 1 回の数え上げで同時に出す（`Count` に 2 つを持たせる）。分けて数えると、2 回の数え上げの間に記録が変わり、2 つの判定が別の時点を読むためである。起動の排他は中継の `relay/cli.py` も取るので `core/durable_locks.py` へ移し、計画のパッケージを中継から読まない向きを保つ（決定 4・6）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `PlanLanes` | `src/ndf/progress/lane/machine.py` | 変更 | `PlanLanes(key, lanes, readable, standby: tuple[tuple[str, str], ...] = ())` | 計画のレーンに、待機レーンの（ラッパーの名前, 理由）を足す。理由は、承認の待ちを 1 つでも持てば `approval`、ほかは `phase` |
| `Count` | `src/ndf/progress/lane/machine.py` | 変更 | `Count(total, lanes, unreadable, standby: tuple[str, ...] = ())` と性質 `alive: int` | `total` は待機レーンとそのラッパーを引いた稼働中の数、`standby` は待機レーンの名前、`alive` は `total + len(standby)`（残りうる claude の数） |
| `lanes_of` | `src/ndf/progress/lane/machine.py` | 変更 | 変えない | レーンごとに `waits.standby_of` を呼び、`PlanLanes.standby` を埋める |
| `count` | `src/ndf/progress/lane/machine.py` | 変更 | 変えない | 読めた計画の待機レーンの名前を、実行中の行のレーンと動いているラッパーの和集合から引いて `total` にし、`standby` に載せる |
| `over_cap` | `src/ndf/progress/lane/machine.py` | 変更 | `(got: Count, limit: int, observed: bool, total_limit: Optional[int] = None) -> Optional[dict[str, Any]]` | 稼働中の数で `machine-lanes` を判定し、`total_limit` があれば続けて残りうる数で `machine-total` を判定する |
| `waiting` | `src/ndf/progress/lane/machine.py` | 変更 | 変えない | 理由 `machine-total` の文と、待ちの中身に `standby`・`total` を足す |
| `total_cap` | `src/ndf/progress/lane/machine.py` | 新設 | `(limit: int) -> int` | 上限 × 倍率（`parallel-machine.standby` の `multiplier`）を返す |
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
| `total_cap` | 倍率の値が壊れている | 上限の設定の誤り | `limits.value` | 今の上限の値の壊れと同じく `final` の失敗にする | `launch_failed` の知らせ | 設定を直すまで打ち直さない |
| `count` | 計画を読めない | DB の障害など | `read_lanes`・`read_indexed` | 待機と読まず、動いているラッパーを 1 本ずつ数える（I2） | 無し | 次の周で読み直す |

倍率の壊れを `final` にするのは、今の上限の壊れ（`NamedCapError`）と同じ扱いにそろえるためである。打ち直しても同じ値を読むので、知らせて止める。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `multiplier` | 設定値 | `contracts/limits/parallel-machine.standby.json` | 2 |
| `TOTAL` | 定数（待ちの理由） | `src/ndf/progress/lane/machine.py` | `"machine-total"` |
| 起動の排他の場所 | 定数 | `src/ndf/core/durable_locks.py`（`admit_lock_path`） | `parallel/admit.lock` |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 複数の計画の耐久ワークフローの起動の許可・待機を出る手、通常の `ndf relay spawn`・`restart` | マシン全体の上限の空き | `admit.lock` の排他ロック（`flock`）。計画は `admitted` の間、中継は `ndf lanes seats` を読む前から結果を受けるまで持つ | 排他はプロセスが終われば外れる。待機を出る手は排他の中で `standby_left` を書くので、次に数える側は書いた後を読む |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `standby_seats` | `held_seats` | `grep -n "def held_seats" src/ndf/progress/lane/machine.py` | 同じ形の集め方だが対象（実行中の行か待機か）が違うので、別の関数にする。集合の作り方は同じ書き方にそろえる |
| `total_cap` | `named_cap.read`・`limits.value` | `grep -rn "def read" src/ndf/domains/relay/named_cap.py` | 倍率は `limits.value` で読む。上限は今の `cap()` を使う |
| `admit_lock` | `machine.admit_lock`・`durable_locks.try_flock`・`open_lock_file` | `grep -n "def admit_lock\|def try_flock\|def open_lock_file"` | 今の実装を移し、`try_flock`・`open_lock_file` をそのまま使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `count` | 待機レーンとそのラッパーは `total` に入らず `standby` に入る | 待機レーンのラッパーが消えていても `standby` に入る（I5 の和に残る） | 読めない計画のレーンは待機と読まず数える |
| `over_cap` | `total_limit` が無ければ今の判定 | `alive + 1 == 上限 × 2` は通り、1 つ多ければ `machine-total` | 稼働中で超えるときは `machine-lanes` が先 |
| `admitted` | `go` に `held` と `standby` が渡る | `starts=False` は枠を見ない | 排他を取れなければ `lock` の待ち。上限の壊れは `final` |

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

分け方の理由: 待機を出る 4 つの手（待ちの解けた後の起動・回答の後の起動・開いた質問への返送・すべての待ちが解けた消えたレーンの起動し直し）を 1 つの手 `Leave` にまとめる。どれも「許可 → 予約 → 返送か起動 → 成功の記録 → 尽きたら予約を放す」の同じ流れで、違うのは返送を試すかだけだからである（決定 4）。判断（純粋な関数）は、写しの `standby` から `Leave` を作って並べるだけにし、記録と外部コマンドは耐久ステップ `leave_standby` が持つ。予約を放すかどうかは打った結果を見ないと決まらないので、判断は「この試行が最後か」（`last_try`）だけを渡し、放すのはステップが決める。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Leave` | `src/ndf/progress/plan/run_acts.py` | 新設 | `Leave(lane: str, row: str, sprint: str, seq: int, covers: tuple[tuple[str, str], ...], requests: tuple[str, ...], reserved: Optional[str] = None, last_try: bool = False)` と性質 `key` | 待機を出る手。`covers` は解けた待ちの（理由, キー）、`requests` は覆う承認のリクエストのキー（計画の並びの順）、`reserved` は引き継ぐ予約の手のキー。`key` は今の回答の後の起動のキー（`_next_key(sprint, seq)`。`seq` は覆う待ちの事象の番号の最大）で、同じ回答と同じ待ちの解消からは同じキーになる |
| `Snapshot.standby` | `src/ndf/progress/plan/run_snapshot.py` | 変更 | `list[Any]`（1 件は `{lane, row, sid, seq, covers, requests, reserved, vanished}`） | 写しに載せる、すべての待ちが解けた待機レーン。旧い写しには無いので空で補う |
| `RunState.standby_waited` | `src/ndf/progress/plan/run_state.py` | 変更 | `bool = False` | この周で待機を出る手が上限で待ったか。読み直しで偽に戻す |
| `_leaves` | `src/ndf/progress/plan/run_decide.py` | 新設 | `(state: RunState, policy: Policy) -> list[Leave]` | 写しの `standby` から、打った手・失敗が尽きた手を除いた `Leave` を計画の並びの順に作る。`last_try` は今の失敗の回数 + 1 が `Policy.attempts` 以上か |
| `_launches` | `src/ndf/progress/plan/run_decide.py` | 変更 | 変えない | 写しの `standby` に載るレーンの回答の後の起動と待ちの解けた後の起動を作らない（`Leave` が代わる） |
| `_candidates` | `src/ndf/progress/plan/run_decide.py` | 変更 | 変えない | 並びを「止める手 → 待機を出る手 → 行を始める手 → `/goal` の入れ直し → 中止 → 消えたレーンの起動し直し」にする。`standby_waited` が真なら行を始める手を除く |
| `_assignable` | `src/ndf/progress/plan/run_decide.py` | 変更 | 変えない | `standby_waited` が真なら割り当てを作らない |
| `_after_leave` | `src/ndf/progress/plan/run_decide.py` | 新設 | `(state: RunState, act: Leave, value: dict[str, Any], policy: Policy) -> RunState` | `waiting` なら `standby_waited` を立てて `tried` に足す（`in-flight` の待ちは立てない）。成功なら `launched`・`started` に、失敗なら今の `_fail` で数える |
| `decide` | `src/ndf/progress/plan/run_decide.py` | 変更 | 変えない | `Leave` の結果を `_after_leave` へ渡す。読み直しで `standby_waited` を偽に戻す |
| `_deliveries` | `src/ndf/progress/plan/deliver_decide.py` | 変更 | 変えない | 写しの `standby` に載るレーンと、待機中で待ちが残るレーンへの返送の手を作らない。閉じる手は今のまま作る |
| `snapshot_of` | `src/ndf/progress/plan/run.py` | 変更 | 変えない | レーンごとに `waits.standby_of` を呼び、`released` がすべての待ちと一致するレーンを `standby` に載せる。ラッパーが消えていれば `vanished` を立てる |
| `leave_standby` | `src/ndf/progress/plan/run.py` | 新設 | `@durable.step (spec: dict[str, Any], leave: dict[str, Any]) -> dict[str, Any]` | 待機を出る手を打つ耐久ステップ。`reserved` が無ければ `admitted(starts=False)` に掛け、`go` の中で `_reserve` → `_send_leave` を打つ。`reserved` があれば許可を通さず `_reconcile` してから続ける |
| `_reserve` | `src/ndf/progress/plan/run.py` | 新設 | `(conn: Any, plan_id: str, act: Leave) -> bool` | 計画を読み直し、すべての待ちが解けたままで、覆うキーがまだ覆われていなければ `standby_left` を書く。書けたら真 |
| `_send_leave` | `src/ndf/progress/plan/run.py` | 新設 | `(spec, act: Leave, counted: tuple[tuple[str, ...], tuple[str, ...]]) -> dict[str, Any]` | 覆いが承認 1 件だけで開いた質問があれば `ndf relay answer --require-cache` で返し、ほかは続きの起動を 1 回打つ。成功したキーごとに `answer_delivered` を書き、結果に `succeeded`（キーの並び）を載せる |
| `_reconcile` | `src/ndf/progress/plan/run.py` | 新設 | `(spec, act: Leave) -> Literal["done", "in-flight", "retry", "partial"]` | 引き継いだ予約を、受領の記録・ラッパーとハブの処理中の要求と照合し、成功したキーに `answer_delivered`（経路は照合）を補う |
| `_return_reservation` | `src/ndf/progress/plan/run.py` | 新設 | `(conn: Any, plan_id: str, act: Leave) -> bool` | 覆ったキーのどれにも成功の記録が無ければ `standby_returned` を書く |
| `_retry_without_seat` | `src/ndf/progress/plan/run.py` | 変更 | `(own, wrapper, where, recovery, go, counted: Optional[tuple[tuple[str, ...], tuple[str, ...]]] = None) -> dict[str, Any]` | `counted` があれば `admitted` を呼び直さず、外側の `held`・`standby` で `go` を打つ（決定 4 の「席の無い打ち直し」） |
| `_perform` | `src/ndf/progress/plan/run.py` | 変更 | 変えない | `Leave` を `leave_standby` へ渡す |

`Leave.key` を今の回答の後の起動のキーと同じにしたのは、受け入れ条件 9 の重複を、今の `tried`・`launched`・`failed` の仕組みでそのまま防ぐためである。新しいキーの形にすると、旧い版が記録した耐久の記録から再開したときに、同じ回答の起動を別の手と読む。

- `leave_standby`
  - 事前条件: `leave` は `Leave` の項目の辞書（耐久の記録に残すため）
  - 事後条件: 成功なら覆ったキーのすべてに成功の記録がある（承認は `answer_delivered`、フェーズの待ちは起動の成功）。待ちなら `standby_left` を書いていない（許可の待ち）か、予約を残したまま（照合の `in-flight`）。失敗で `last_try` か `final` なら、成功したキーが無いときだけ `standby_returned` がある
  - 副作用: 計画の事象（`standby_left`・`answer_delivered`・`standby_returned`）、`ndf relay answer`・`ndf relay spawn` の子プロセス、起動の排他

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `leave_standby` | 上限で待つ | `admitted` の待ち | `admitted` の返り | `{"ok": False, "waiting": ...}` を返す。判断は失敗に数えず、その周の行を始める手と割り当てを止める | `machine_wait` | 次の周で打ち直す |
| `_reserve` | 書けない | 計画が止まった・待ちが解けていない・覆うキーが既に覆われた | 同じトランザクションの読み直し | 打たずに `{"ok": False, "stale": True}` を返す（失敗に数えない） | 無し | 次の周の写しで決め直す |
| `_send_leave` | 返送で `cache-expired`・`no_question`・`not_entered` | キャッシュの失効・質問が閉じた・入力できない | `ndf relay answer` の結果 | 同じ予約のまま続きの起動へ進む（決定 2・8） | 無し | — |
| `_send_leave` | 続きの起動が `no-seat` | 登録簿に席が無い | `launch.replace` の返り | `_retry_without_seat` を `counted` 付きで打つ | 無し | — |
| `_send_leave` | 続きの起動の失敗 | ハブの断り・ラッパーの起動の失敗 | `launch.replace` の返り | 失敗を返し、判断が `_fail` で数える。`last_try` か `final` なら、成功したキーが無いときだけ `_return_reservation` | 尽きたら `launch_failed`・`delivery_failed` の知らせ | 知らせを閉じると、もう一度許可を通して打ち直す |
| `_reconcile` | 処理中 | ラッパーに回答の要求か確認待ちがある・ハブに未処理の要求がある・予約の後に起動した子が `row_resumed` を書いていない | ラッパーの `answer.json`・`answering`、ハブの要求の置き場、ラッパーの子の起動時刻 | `{"ok": False, "waiting": {"reason": "in-flight"}}` を返す（失敗に数えず、`standby_waited` も立てない） | 無し | 次の周で照合し直す |
| `_reconcile` | 一部のキーだけ成功 | 2 件の回答の 1 件だけ受領 | 受領の記録 | 打ち直さず、成功したキーに補い、残りを失敗として知らせる | `delivery_failed` | 知らせを閉じた後、残りの回答で次の待機を出る手が出る |
| `_return_reservation` | 書けない | 計画が止まった | 読み直し | 書かずに None（中止の流れに任せる） | 無し | 計画を止めた後は予約を数えない（中止の手が上限を読まない） |

処理中の照合で `standby_waited` を立てないのは、照合の待ちは上限の待ちではなく、行を始める手と割り当てを止める理由（始めた作業を先に終える。決定 5）に当たらないためである。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_send_leave` | 覆いが承認 1 件・リクエストに `tool_use_id` がある・前に画面へ渡していない | `ndf relay answer --require-cache` を打つ。`entered` なら成功、ほかは続きの起動へ |
| `_send_leave` | 覆いが承認 2 件以上、またはフェーズの待ちを含む | 返送を打たず、`deliver.leave_line` の入力で続きの起動を 1 回 |
| `_send_leave` | 覆いがフェーズの待ちだけ | 今の待ちの解けた後の起動と同じ入力（`--act` 付き）で続きの起動を 1 回 |
| `_reconcile` | 承認のキーに `answer_delivered` がある | そのキーは成功 |
| `_reconcile` | 予約の `act` を持つ `row_resumed` がある | その `answered` の承認のキーと、覆ったフェーズの待ちのキーは成功 |
| `_reconcile` | 回答の結果が、そのリクエストの `tool_use_id` で `entered` | そのキーは成功 |
| `_reconcile` | 成功が 0 件で処理中でない | `retry`（同じ予約で `_send_leave`） |
| `_reconcile` | すべて成功 | `done`（打たずに成功を返す） |

- 繰り返しの終わる条件: 打ち直しは今の失敗の回数（`parallel-run.launch` の `attempts`、返送は `deliver_attempts`）に数え、尽きたら予約を放す
- 計算量の注意: `standby_of` はレーンごとに 1 回で、周ごとのレーン数に比例する。照合はレーン 1 本のラッパーの置き場とハブの要求の置き場を読むだけで、計画の数に依らない

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ計画の耐久ワークフローの手と、レーンの conductor の `row resumed`・`row held` | 計画とレーンの事象 | 今の `lane.lock_plan` の中で読み直してから書く（`_reserve`・`_return_reservation`） | `standby_left` は同じキーで続いても 1 つに畳まれる。予約の後に途切れたら、次の耐久ワークフローが `reserved` を持つ `Leave` で照合する |
| 待機を出る手と、ほかの計画の起動・通常の起動 | マシンの空き | `admit.lock`（`admitted` の間。`standby_left` もその中で書く） | 排他はプロセスの終わりで外れる |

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
| `_leaves` | 承認 2 件がそろったレーンは `requests` が 2 件の `Leave` 1 つ | 片方だけ解けたレーンは作らない | 失敗が尽きた手は作らない |
| `leave_standby` | 許可 → `standby_left` → 返送 → `answer_delivered` | 承認 1 件でキャッシュが失効なら続きの起動 1 回。`no-seat` の打ち直しは許可を呼び直さない | 尽きた失敗で成功が 0 件なら `standby_returned`、1 件でもあれば書かない |
| `_reconcile` | 回答の結果が `entered` なら補って打たない | 前の行の `row_resumed`（`act` が違う）だけでは補わない | 処理中なら `in-flight` で打たない。子が `row_resumed` を書かずに終われば `retry` |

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
| `row resumed` の引数 | `--answered` の後に 2 つの値を並べた | 打ち方の誤り | `argparse` | 今の引数の誤りと同じく断る | 引数の誤りの結果 JSON・終了コード 2 | 打ち直す |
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
| `_under_admit_lock` | `relay.hub-wait` の間に排他を取れない | 計画の起動が長く排他を持つ | `durable_locks.admit_lock` の `AdmitBusy` | 要求を送らずに断る | 結果 JSON の `stopped`（原因 `admit_busy`、要求を送っていない旨）・終了コード 1 | 利用者が打ち直してよい（何も送っていない） |
| `_standby` | `held` に無い名前 | 頼む側の誤り | 名前の照合 | 無視する（I7） | 無し | — |
| `_parser` | `--standby` だけで `--replace` が無い | 打ち方の誤り | 引数の検査 | 断る | 引数の誤り・終了コード 2 | 打ち直す |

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
| `to_wrapper` | `src/ndf/progress/plan/deliver.py` | 変更 | `(repo, plan, lane_name, tool_use_id, line, run=None, require_cache: bool = False) -> dict[str, Any]` | `require_cache` なら `--require-cache` を付け、結果の `cache-expired` を `{"ok": False, "expired": True}` で返す |
| `_received` | `src/ndf/progress/plan/deliver.py` | 変更 | `(view: lane.PlanView, request: lane.Request, row: Optional[lane.LaneRow]) -> bool` | 予約に覆われたリクエストは、予約の `act` を持ち `answered` にそのキーを含む `row_resumed` があるときだけ真。覆われていないリクエストは今の比べ方 |
| `close_delivered` | `src/ndf/progress/plan/deliver.py` | 変更 | 変えない | `_received` が真のときだけ閉じる |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `leave_line` | 回答の部分が組めない（作業が空） | 行が終わった | 呼び手の写し | 呼び手（`_send_leave`）が打たずに `stale` で返す | 無し | 次の周で決め直す |
| `to_wrapper` | 旧いラッパーが `require_cache` を読まない | プラグインの更新の途中 | 結果の `attempt` が無い | `attempt` の一致しない結果を待ち続けず、時間切れを失敗とみなして続きの起動へ進む（失効とみなす側に倒す） | 無し | — |
| `close_delivered` | 受領が一部だけ | 2 件の回答の 1 件だけを受領 | `_received` | 載ったリクエストだけ閉じ、残りは開いたまま承認の待ちに残す | 無し | 次の待機を出る手で同じ回答を送り直す |

旧いラッパーへの返送を失効とみなすのは、決定 2 の「不明を失効とみなす」と同じ考えで、確かめられない会話へ返さないためである。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `leave_line` | 2 件の回答の部分が並び、`row resumed --act K --answered A --answered B` と工程の続行が末尾に 1 回 | 1 件なら `answer_line(..., act=K)` と同じ指示 | — |
| `close_delivered` | `act` と `answered` が一致する `row_resumed` で閉じる | `answered` が 1 件だけなら、そのリクエストだけ閉じる | `act` の違う前の `row_resumed` では閉じない |

## `relay/wrapper_answer.py`・`relay/signals.py`・`relay/keep_cache.py`

満たす決定: 決定 2・8、受け入れ条件 9

分け方の理由: 決定 2 の「キャッシュの確かめ方」により、寿命の判定は会話の記録だけから決まる純粋な関数として、キャッシュの起床と同じモジュール（`keep_cache.py`）に置く。寿命別の書き込みの読み方（`_split_writes`・`ttl_of`）と呼び出しごとの行の並べ方（`_call_rows`）を同じモジュールの中で使えるためである。今の `last_turn` は Stop の hook の手がかり（`last_message`・`started`）を前提にし、末尾から遡って書き込みを探す読み方を持たないので、`last_turn` は使わず、遡る読み方を `reusable` に新設する。ラッパーは子を止める直前に `reusable` を呼ぶだけにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `reusable` | `src/ndf/domains/relay/keep_cache.py` | 新設 | `(tail: str, now: float, margin: float) -> CacheLeft` | 末尾の最後の応答の時刻を起点に、決定 2 の表で寿命を決め、`now` が起点 + 寿命 − `margin` の内かを返す |
| `CacheLeft` | `src/ndf/domains/relay/keep_cache.py` | 新設 | `CacheLeft(alive: bool, reason: str)` | `reason` は `1h`・`5m`・`no-write`・`no-cache`・`unreadable` のどれか |
| `_cache_alive` | `src/ndf/domains/relay/wrapper_answer.py` | 新設 | `(self, sec: Section) -> bool` | 子の会話の記録の末尾を `relay.transcript-tail` の大きさで読み、`reusable` に今の時刻と `cache.wake` の余白を渡す |
| `_stop_for_answer` | `src/ndf/domains/relay/wrapper_answer.py` | 変更 | 変えない | 質問の ID と会話の照合の後、要求が `require_cache` なら子を止める前に `_cache_alive` を呼び、偽なら `expired` を返す |
| `_on_answer` | `src/ndf/domains/relay/wrapper_answer.py` | 変更 | 変えない | `expired` なら子を止めず質問を閉じず、要求を消して結果 `cache-expired` を書く |
| `_answer_result`・`_answer_failed` | `src/ndf/domains/relay/wrapper_answer.py` | 変更 | 引数に `attempt: Optional[str]` を足す | 結果に要求と同じ `attempt` を書く |
| `write_answer` | `src/ndf/domains/relay/signals.py` | 変更 | `(directory, tool_use_id, line, wait, attempt: str, require_cache: bool = False) -> str` | 要求に `attempt`・`require_cache` を載せる。前の試行の結果が `entered` 以外なら同じ排他の中で消す |
| `write_answer_result` | `src/ndf/domains/relay/signals.py` | 変更 | `(directory, tool_use_id, result, detail="", attempt: Optional[str] = None) -> bool` | 結果に `attempt` を書く |
| `read_answer_signal`・`read_answer_result` | `src/ndf/domains/relay/signals.py` | 変更 | 変えない | `attempt`・`require_cache` を返りに含める。`ANSWER_RESULTS` に `cache-expired` を足す |
| `_answer` | `src/ndf/domains/relay/cli.py` | 変更 | 変えない | 試行ごとに `attempt` を作り、`--require-cache` を要求へ渡し、`cache-expired` を結果の原因 `cache_expired` で返す |
| `_wait_result` | `src/ndf/domains/relay/cli.py` | 変更 | `(directory, tool_use_id, attempt: str, deadline) -> Optional[dict[str, Any]]` | 自分の `attempt` を持つ結果だけを今回の結果として読む |

- `reusable`
  - 事前条件: `tail` は会話の記録の末尾の文字列。`now` と記録の時刻は同じ時計（UNIX 時刻）
  - 事後条件: 状態の `ttl` を読まない。同じ `tail` と `now` からは同じ結果になる
  - 副作用: 無し
- `_cache_alive`
  - 副作用: 会話の記録のファイルの読み取り

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `reusable` | 記録を読めない・形が違う | 書きかけの行・圧縮の境 | `transcript.last_context` の `state` | `CacheLeft(False, "unreadable")`（失効とみなす） | 無し | — |
| `reusable` | 遡れる範囲に書き込みが無い・読み出しも 0 | 読んだだけの応答が続く・キャッシュを使っていない | 遡りの終わり | `CacheLeft(False, "no-write" / "no-cache")` | 無し | — |
| `_cache_alive` | 会話の記録の場所が無い | 子の起動の記録が無い | `self._transcript(sec)` | 偽（失効とみなす） | 無し | — |
| `_on_answer` | 失効 | 上の判定 | `_stop_for_answer` の `expired` | 子を止めず、質問を閉じず、`answer.json` を消して `cache-expired` を書く | `ndf relay answer` が `stopped`（原因 `cache_expired`）・終了コード 1 | 起動の手が同じ予約で続きの起動を打つ |
| `_on_answer` | 質問の排他を取れない | hook が持つ | `_stop_for_answer` の `held` | 今のとおり要求を残し、次の見回りで止める直前にもう一度判定する | 無し | — |
| `_wait_result` | 自分の `attempt` の結果が来ない | ラッパーが処理していない・旧い版 | 締め切り | 今のとおり `not_entered` | `stopped`（原因 `not_entered`） | 打ち直してよい |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 余白 | 設定値 | `contracts/limits/cache.wake.json` の `seconds`（今の値を読む） | 今の値のまま |
| 末尾の読み幅 | 設定値 | `contracts/limits/relay.transcript-tail.json` の `count`（今の値を読む） | 今の値のまま |
| `attempt` | 内部の値 | `answer.json`・`answer-result.json` | `uuid4().hex` |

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
| `_answer`・`_wait_result` | `cache-expired` の直後の通常の回答は新しい `attempt` の `entered` を返す | — | 前の試行の結果を今回の結果として返さない |

## `contracts/workflow/progress.json`・`contracts/limits/parallel-machine.standby.json`

満たす決定: 決定 1・3

分け方の理由: 計画の事象の形は契約が唯一の保存先なので、`standby_left`・`standby_returned` の中身（`lane`・`row`・`act`・`covers`）を契約に書き、書き手は耐久ワークフローに限る。倍率は上限の設定の 1 ファイルに置き、`machine.total_cap` と `status_view` がそこから読む（同じ値を 2 か所に持たない）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| 事象 `standby_left` | `contracts/workflow/progress.json` | 新設 | `{"lane", "row", "act", "covers": [{"reason", "key"}]}` | 空きの予約 |
| 事象 `standby_returned` | `contracts/workflow/progress.json` | 新設 | `standby_left` と同じ | 予約を放す |
| `parallel-machine.standby` | `contracts/limits/parallel-machine.standby.json` | 新設 | `{"summary", "multiplier": 2, "read_by": ["ndf.progress.lane.machine"]}` | 残りうる claude の数の枠の倍率 |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| 事象 `standby_left` | 形が契約に合わない | 書き手の誤り | 事象を書くときの契約の検査 | 書かずに `ContractError`（`_reserve` は打たずに失敗を返す） | 起動の失敗として数え、尽きたら `launch_failed` | 直すまで打ち直しても同じ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 事象 `standby_left` | 契約どおりの中身は書ける | `covers` が 1 件 | `reason` が `phase`・`approval` 以外は断る |
