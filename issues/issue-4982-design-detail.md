# #4982 の詳細設計: 数え方の状態・待機中のレーンの一時停止・再開

設計文書 [issue-4982-design.md](./issue-4982-design.md)（以下「設計書」）の構成要素を、ファイルと関数の粒度へ下ろした文書である。T1〜T8 は設計書の「状態と事象の表」の遷移、S1〜S7 は同じ設計書の「不変条件」を指す。この設計では、「状態と事象の表」に無い状態の遷移をコードが記録しないようにする。「受け入れ条件 N」は要求仕様 [issue-4982-requirements.md](./issue-4982-requirements.md) の番号である。パスは `plugins/ndf/` からの相対で書く。この文書は、#4050（並列の計画で、待機中のレーンの空きへ別の設計を流す変更。実装済み）の実装を前提にする。使うのは、`row_held`、`row_entered`、回答が記録されたスプリントと待ちが解けたスプリントを続ける操作である。

この文書で使う語は次のとおりである。数え方の状態・4 つの状態・操作のうちの `Vacate` と `Settle`・出し直しの起動は、この設計で新しく作るものである。

- 続きの操作: 始まったスプリントや開発ループの conductor をもう一度起動する操作（回答の後の next、待ちが解けた後の起動、中止、`/goal` の入れ直しなど。コードの `act.continues`）
- 再開の指示: `ndf lanes start` で、消えた作業をもう一度起動するよう求める指示。分類の `done` は指示を終わったことにする、`lost` はもう一度起動する、`carry` は次の観測まで持ち越すことである
- 待ちのスプリント（`holding`）: `row_held` を記録した後、待ったフェーズのどれにもまだ入っていない実行中のスプリント。`held_waits` は待ったフェーズごとの待つ先の一覧で、空になればそのフェーズの待ちは解けている。実装の待ち（実装のフェーズに入る順番を待つこと）は、これに当たる
- 実行中: 始まって終わっていないスプリントや開発ループ（コードの `running`）。数え方の状態の 4 つのどれも含む。「稼働中」はそのうち数え方の状態が `seated` のもので、別の語である
- 開発ループ: レーンに順に並ぶもののうち、スプリントでないもの（コードの `input.kind` が `sprint` でない）
- next 待ち（`awaiting_next`）: 回答が記録された後、conductor がまだ `ndf progress next` を実行していないこと
- 止める操作: 終わったレーンのラッパーを止める `Launch`（`halt` が真）
- 番号（`seq`・`since`）: レーンの記録の事象の通し番号。`seq` は数え方の状態を最後に移した事象（無ければスプリントの開始）の番号、`since` は最後に再開の処理中（`reseating`）へ移った事象の番号（無ければスプリントの開始の番号）
- 区分: `question.json` の `source` の値。`ndf-gate:1` は設計の承認、`ndf-gate:2` は本番系へ届く操作の承認、`ndf-ask:` で始まる値はほかの質問
- レーン: 並列の計画で、1 本のラッパーが進める開発の流れ。スプリントか開発ループが順に並ぶ。並んでいる 1 件（スプリントか開発ループ）のコードの名前は `LaneRow` で、レーンそのものではない。キーの書式の `<行のキー>` は、この 1 件を指すキーである
- 区切りで止めた計画: `ndf lanes stop` で止めた計画。実行中の作業は終わりまで流し、次を起動しない。中止した計画とは別である。表の「実行中と区切り」は、実行中の計画と区切りで止めた計画を指す
- 登録簿: `ndf relay ls` が一覧する、ラッパーの記録
- 「スプリントを一時停止する」「一時停止の処理」: そのスプリントを実行しているラッパーを止め、同時実行数から外すことで、作業の打ち切りではない。「一時停止」はスプリントとレーンにだけ使い、ラッパーなどのプロセスには「止める」を使う
- 「再開する」「再開」: 一時停止中のスプリントの conductor を、上限の判定を通してもう一度起動すること。下の「再開の指示」（`ndf lanes start`）とは別の語である
- conductor: ラッパーの中で工程を進める claude のセッション
- オーガナイザー: 並列の計画全体を受け持ち、レーンの質問と承認を利用者へ問うセッション
- 耐久ワークフロー・観測: `ndf lanes run` が計画ごとに 1 本動かす処理と、その定期の読み直し
- リレーハブ（ハブ）: ラッパーの起動の要求を受けて処理し、上限を判定するプロセス
- ラッパー: レーンの claude を起動して包む親プロセス
- 数え方の状態: スプリントを同時実行数に数えるかを表す値（コードの `Seat`）。この設計では、実装の待ちや承認の回答を待つスプリントはラッパーを止めて同時実行数から外し、再開するときは空きを確かめる
- 4 つの状態: 稼働中（`seated`）・一時停止の処理中（`vacating`）・一時停止中（`vacated`）・再開の処理中（`reseating`）。数えないのは一時停止中だけである
- 操作: 耐久ワークフローの判断（`run_decide`）が作る 1 回分の処理（`Launch`・`Vacate`・`Settle`）
- 出し直しの起動: 承認の質問が未回答のまま無効になった一時停止中のスプリントの conductor を再開し、質問をもう一度出させること

遷移の番号は次のとおりである（条件と失敗の扱いは設計書の表）。

| # | 前 → 後 | 引き金 |
| --- | --- | --- |
| T1 | 稼働中 → 一時停止の処理中 | 待ちの理由がある |
| T2 | 一時停止の処理中 → 一時停止中 | 一覧を読めてラッパーが動いていない |
| T3 | 一時停止の処理中のまま | ラッパーが動いているので止める |
| T4 | 一時停止中 → 再開の処理中 | 続きの操作が上限の判定を通った |
| T5 | 再開の処理中 → 稼働中 | 起動の成功 |
| T6 | 再開の処理中 → 一時停止中（起動の失敗でラッパーが動いているか、conductor が先へ進んでいれば稼働中） | 起動の失敗か、ハブの上限の断り（断りでラッパーが動いていれば何も書かない） |
| T7 | 再開の処理中 → 稼働中か一時停止中 | 起動の中断の後の確かめ |
| T8 | どれでも → 数えない | スプリントの終わり |

**起動の途中のラッパーの確かめと、手動の再起動の直列化は、この文書の範囲に無い。** 設計書の決定 8 のとおり #4103 が持つ。この実装は `src/ndf/domains/relay/` のうち `signals.py` だけを変える。前の版の詳細設計にあった該当の手順は、git の履歴（`issues/issue-4091-design-detail.md`）で読める。

## 地図

地図の `*` は、この設計で新設するものである。

```text
plugins/ndf/
├── contracts/workflow/progress.json        # 事象 row_seat
├── contracts/limits/relay.lanes-ask-gate.json*  # ndf lanes question が質問の id を読む時間切れ
├── docs/contracts/commands.md              # ndf lanes status の seat・ndf lanes answered の --gate
└── src/ndf/
    ├── progress/lane/
    │   ├── types.py                        # Seat*・数え方の状態の定数*・LaneRow.seat/answered_gates/counted・リクエストの種類
    │   ├── fold.py                         # row_seat・row_answered の gate の畳み込み
    │   ├── rules.py                        # GateNow*・gate_request*・seat_wait*
    │   ├── __init__.py                     # SeatMove*・move_seat*・record_answer・_begin_locked
    │   ├── machine.py                      # lanes_of
    │   ├── liveness.py                     # gate_question*・judge・judge_lanes・classify
    │   └── launch.py                       # sprint_wait の時間切れ
    ├── progress/plan/
    │   ├── run.py                          # snapshot_of・observe・_regates*・launch_lane・vacate_lane*・settle_seat*
    │   ├── run_decide.py                   # Vacate*・Settle*・Launch.seat・操作の並び
    │   ├── __init__.py                     # ask_request・_row_item
    │   ├── wait.py                         # read_seen
    │   └── cli.py                          # answered --gate・question の前処理
    ├── progress/run_view.py                # _border_pick（一時停止したスプリントの待ちを返す）
    ├── progress/gate/release.py            # リリース承認のリクエストの gate
    └── domains/relay/signals.py            # question.json の source
```

依存の向きは、これまでと同じ `gate` → `plan` → `lane` の一方向である。`lane` は承認ゲートを読まない。承認ゲートで今待つ質問は、`plan/run.py` が観測の `ndf progress wait` の結果から読み、値（`GateNow`）にして `lane` へ渡す。リクエストの種類の定数（`QUESTION_KIND`・`RELEASE_KIND`）は、`lane/rules.py` も読むので `lane/types.py` へ移す。`plan/__init__.py` は同じ名前で公開し続ける。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `contracts/workflow/progress.json` | 変更 | 事象 `row_seat`（`level: lane`・`actors: ["workflow"]`・`scope: row`・`from: ["running"]`）を足す | — | — | — |
| `docs/contracts/commands.md` | 変更 | コマンドのコントラクトを合わせる | — | — | — |
| `contracts/limits/relay.lanes-ask-gate.json` | 新設 | `ndf lanes question` が質問の id を読む時間切れ（20 秒。`read_by` は `ndf.progress.plan.cli`） | — | — | — |
| `src/ndf/progress/lane/launch.py` | 変更 | 待ちの読み取りに時間切れを渡せるようにする | 無し | `launch` | `sprint_wait`（変更） |
| `src/ndf/progress/lane/types.py` | 変更 | 数え方の状態の型と、数えるかの規則を持つ | 無し | `Seat`・`LaneRow` | `LaneRow.counted`・`LaneRow.regated`（新設）・`LaneRow.stalled`（変更） |
| `src/ndf/progress/lane/fold.py` | 変更 | 事象を畳み込む | `types` | `fold` | `_row_from`（変更） |
| `src/ndf/progress/lane/rules.py` | 変更 | 一時停止する理由を決める | `types` | `GateNow`・`rules` | `gate_request`・`seat_wait`（新設） |
| `src/ndf/progress/lane/__init__.py` | 変更 | 遷移を照合して書く | `fold`・`rules` | `SeatMove`・`lane` | `move_seat`（新設）・`record_answer`・`_begin_locked`（変更） |
| `src/ndf/progress/lane/machine.py` | 変更 | 数えるかを `counted` で決める | `types` | `machine` | `lanes_of`（変更） |
| `src/ndf/progress/lane/liveness.py` | 変更 | 数え方の状態で生死と指示の分類を読む | `types` | `Materials`・`liveness` | `gate_question`（新設）・`judge`・`judge_lanes`・`classify`（変更） |
| `src/ndf/progress/plan/run.py` | 変更 | 観測と、数え方の状態を移す耐久ステップ | `lane`・`run_decide` | `run` | `vacate_lane`・`settle_seat`・`_regates`（新設）・`snapshot_of`・`observe`・`launch_lane`（変更） |
| `src/ndf/progress/plan/run_decide.py` | 変更 | 数え方の状態で操作を選んで並べる | `lane` | `Vacate`・`Settle`・`Launch`・`Snapshot` | `with_seats`・`with_regates`（新設）・`_launches`・`_recoveries`・`_candidates`・`_after_launch`・`_fail`・`_reportable`（変更） |
| `src/ndf/progress/plan/__init__.py` | 変更 | リクエストの `gate` と状態の `seat`・空き待ち | `lane` | `plan` | `wait_released`（新設）・`ask_request`・`_row_item`・`machine_waits`（変更） |
| `src/ndf/progress/plan/wait.py` | 変更 | 中止した計画の一時停止の処理中のスプリントを知らせる | `lane`・`plan` | `wait` | `read_seen`（変更） |
| `src/ndf/progress/plan/cli.py` | 変更 | `--gate` と、質問の id を読む前処理 | `plan`・`lane` | `cli` | `_read_gate`（新設）・`_cmd_question`・`_cmd_answered`（変更） |
| `src/ndf/progress/run_view.py` | 変更 | 待ちの戻り値をそのまま返す | 無し | `run_view` | `_border_pick`（変更） |
| `src/ndf/progress/gate/release.py` | 変更 | 計画へ開くリリース承認のリクエストに `gate` を載せる | `plan` | `release` | `_record_and_send`（変更） |
| `src/ndf/domains/relay/signals.py` | 変更 | 質問の区分を残す | 無し | `signals` | `write_question`（変更） |

テストは `tests/progress/` の `test_lane.py`・`test_lane_begin_locked.py`・`test_lane_machine.py`・`test_lane_liveness.py`・`test_plan.py`・`test_plan_run.py`・`test_plan_run_recovery.py`・`test_run_hold.py`・`test_plan_wait.py` と、新設の `test_plan_run_seat.py` に置く。

## 数え方の状態（`lane/types`・`lane/fold`）

満たす決定: 決定 1・5・9、受け入れ条件 1・8・9

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `LaneRow.counted` | `src/ndf/progress/lane/types.py` | 新設 | `@property -> bool` | `state == RUNNING and seat.status != VACATED` を返し、数える規則をここだけに置く |
| `LaneRow.stalled` | `src/ndf/progress/lane/types.py` | 変更 | 変えない | `seat.status == SEATED` でなければ偽。停滞と判定するまでの猶予の秒は `answered_at` と `seat.at` の遅い方から数える |
| `LaneRow.regated` | `src/ndf/progress/lane/types.py` | 新設 | `@property -> bool` | 稼働中で、`seat.launch` が `regate:` で始まり、`answered_seq < seat.since`（出し直しの起動の後に回答が記録されていない） |
| `_row_from` | `src/ndf/progress/lane/fold.py` | 変更 | 変えない | `row_started`・`row_seat`・`row_answered` からスプリントの `seat` と `answered_gates` を作る |

`_row_from` は次のように畳み込む。

| 事象 | 変える欄 |
| --- | --- |
| `row_started` | `seat = Seat(SEATED, seq=この番号, since=この番号)` |
| `row_seat` | `status`・`cause`・`seq`・`at`（事象の時刻）はこの事象の値。`vacating` なら `wait`・`request` を置き換える。`reseating` なら `launch` を置き換え、`since` をこの番号にする。ほかは前の値を持ち越す |
| `row_answered` | これまで変える欄に加え、中身に `gate` があれば `answered_gates` に足す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Seat` | 型（`status`・`seq`・`since`・`wait`・`request`・`launch`・`cause`・`at`） | `lane/types.py` | `Seat(SEATED, 0, 0, None, None, None, None, None)` |
| `LaneRow.seat`・`LaneRow.answered_gates` | 欄 | `lane/types.py` | `Seat` の既定・空の `frozenset` |
| `SEATED`・`VACATING`・`VACATED`・`RESEATING` | 定数 | `lane/types.py` | `"seated"`・`"vacating"`・`"vacated"`・`"reseating"` |
| `ROW_SEAT` | 定数（事象の種類） | `lane/types.py` | `"row_seat"` |
| `SEAT_MOVES` | 定数（前の状態 → 許す後の状態） | `lane/types.py` | `seated → {vacating}`・`vacating → {vacated}`・`vacated → {reseating}`・`reseating → {seated, vacated}` |
| `QUESTION_KIND`・`RELEASE_KIND` | 定数（`plan/__init__.py` から移す） | `lane/types.py` | `"lane_question"`・`"lane-release"` |

`lane/launch.py` には起動の引数の型 `launch.Seat` が既にある。新しい `Seat` は `lane.Seat` と呼び、モジュール名を付けて読み分ける。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `LaneRow.counted` | `seated`・`vacating`・`reseating` は真、`vacated` は偽 | 実行中でないスプリントと開発ループは偽。実行中の開発ループは真 | — |
| `LaneRow.regated` | `regate:` のキーで再開した稼働中のスプリントは真 | 再開の後に回答が記録されれば偽 | ほかのキーで再開したスプリント・一時停止中のスプリントは偽 |
| `LaneRow.stalled` | `row_seat` の無いスプリントはこれまでと同じ | 再開した直後は、回答が古くても偽 | 一時停止中の next 待ちは偽 |
| `_row_from` | T1 → T2 → T4 → T5 の順で欄が表のとおりになる | `row_seat` の無いスプリントは `seated`。`reseating` の後も `wait` が残る | `gate` の無い `row_answered` は `answered_gates` を変えない |

## 一時停止する理由と状態遷移の書き込み（`lane/rules`・`lane/__init__`・`run_view`）

満たす決定: 決定 1・2・5、受け入れ条件 1・3・4、S3・S4・S7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `gate_request` | `src/ndf/progress/lane/rules.py` | 新設 | `(view: PlanView, lane: str, sprint_id: str, question: str) -> Optional[str]` | 質問 `question` の開いたリクエストのキーを返す |
| `seat_wait` | `src/ndf/progress/lane/rules.py` | 新設 | `(row: LaneRow, held: Mapping[str, list[str]], gate: Optional[GateNow], cancelled: bool) -> Optional[tuple[str, Optional[str]]]` | T1 を実行する理由を（待ちのキー, リクエストのキー）で返す |
| `move_seat` | `src/ndf/progress/lane/__init__.py` | 新設 | `(conn, sprint_id: str, move: SeatMove, recheck: Optional[Callable[[PlanView, Lanes, str, LaneRow], bool]] = None) -> Optional[int]` | 状態と番号を照合して `row_seat` を 1 件書き、その番号を返す |
| `record_answer` | `src/ndf/progress/lane/__init__.py` | 変更 | `(conn, sprint_id: str, answer: dict[str, Any], gate: Optional[str] = None) -> Optional[int]` | 回答を載せ、`gate` があれば中身に足す |
| `_begin_locked` | `src/ndf/progress/lane/__init__.py` | 変更 | 変えない | 一時停止の処理中・一時停止中のスプリントには `row_entered` を書かず、今の待ちを返す |
| `_border_pick` | `src/ndf/progress/run_view.py` | 変更 | 変えない | `got.record` があれば、書かずに `PhaseChoice(held=got.record)` を返す |

- `gate_request`
  - 事後条件: 本文の `gate` が `question` と同じで、次のどちらかの開いたリクエストのキーを返す。`kind == RELEASE_KIND` で `sprint_state == sprint_id`、または `kind == QUESTION_KIND` でレーンが `lane`
- `seat_wait`
  - 事前条件: `held` は `held_waits` の値（待ちのスプリントでなければ空の dict）
  - 副作用: 無い（DB を読まない）
- `move_seat`
  - 事後条件: `_locked_row`（`lock_plan` の中で読み直す）のスプリントが `running` で、`status == move.frm`・`seq == move.seq`・`move.to in SEAT_MOVES[move.frm]`、`recheck` があれば真のときだけ書く。外れれば None
  - 副作用: `checked_write` で `row_seat`（書き込み元 `workflow`）を書く
- `_begin_locked`
  - 事後条件: 実装の開始を記録していない一時停止の処理中・一時停止中のスプリントでは、`HoldResult(record=…)` を返し、何も書かない。再開の処理中のスプリントはこれまでどおり進む
  - `record` の 3 項目: `seat.wait` が `held:` なら、`waiting`・`stage`・`phase` はスプリントの `held` と `held_waits` の値を使う。`gate:` なら、`stage` と `phase` は引数の工程とフェーズで、`waiting`（待つ先）は `seat.wait` の 1 件である

`enter_phase` と `begin_implementation` の入口は変えない。実装のフェーズの書き込みは `_begin_locked` の 1 か所を通るためである。`phase_report` は待ちの中身の 3 項目を読むので、`record` はその 3 項目を必ず持つ。

### 処理の手順

`seat_wait` は上から順に適用する。

| 順 | 条件 | 結果 |
| --- | --- | --- |
| 1 | 実行中でない・`input.kind != "sprint"`・`seat.status != SEATED`・`awaiting_next`・`cancelled` のどれか | None |
| 2 | `holding_for("implement")` で、`held` が実装のフェーズを含み、どの値も空でない。`held:<held_seq>` が `seat.wait` と違う | `("held:<held_seq>", None)` |
| 3 | `gate` があり、`gate.request` が None でなく、`gate.question` が `answered_gates` に無い。`gate:<question>` が `seat.wait` と違う | `("gate:<question>", gate.request)` |
| 4 | ほか | None |

順 2 の「どの値も空でない」は、待ちが解けたスプリント（今の `run._released` が真。この設計では `plan.wait_released` へ移す）を一時停止しないためである。実装のフェーズの id は `definition.implementation_phase()` から読む。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `GateNow`（`question`・`request`） | 型 | `lane/types.py` | — |
| `SeatMove`（`frm`・`seq`・`to`・`cause`・`wait`・`request`・`launch`） | 型。None の項目は事象の中身に載せない | `lane/types.py` | 後ろの 3 つは None |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `move_seat` | 状態か番号が違う | 古い操作・再実行・`next` が先に実装へ入った | 排他の中の読み直し | 呼び出し元へ None | 出さない（操作は `stale`） | 何も書かない。次の観測が求め直す |
| `move_seat` | DB の書き込みの失敗・`model.Refused` | ステートマシンの異常 | `checked_write` | 呼び出し元へ例外 | これまでの耐久ステップの失敗と同じ | トランザクションごと戻る |
| `_begin_locked` | 一時停止したスプリントの `next` | 止める前の conductor が実行した | 排他の中の読み直し | 呼び出し元へ待ちを返す | 結果 `ok`・`metrics.held`、終了コード 0 | 再開した後に再実行すれば入る |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 耐久ワークフローの `move_seat` と、conductor の `next`・オーガナイザーの `answered` | レーンのステートマシン | どれも `lock_plan` の中でスプリントを読み直してから書く | T1 が先なら `next` は実装へ入らない。`next` が先なら T1 の `recheck` が外れる。同じ `move` の 2 回目は番号が違うので書かない |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `move_seat` | `status`・`cause`・`wait`・`request`・`launch` | レーンのステートマシンの事象 `row_seat` | 質問と回答の本文 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `gate_request` | リリース承認と承認ゲートの質問のリクエストを引く | `gate` の無いリクエスト・前の質問の `gate`・閉じたリクエストは None | 別のレーンの質問・別のスプリントのリリースは None |
| `seat_wait` | 実装の待ちは `held:`、承認ゲートは `gate:` を返す | 確定仕様化だけの待ち・一部が解けた待ち・再開した後の同じ待ちは None。Q1 の回答だけがあり Q2 を待てば `gate:Q2` | 開発ループ・中止した計画・next 待ちは None |
| `move_seat` | T1〜T7 の遷移を書く | `SEAT_MOVES` に無い遷移は書かない | `seq` の違う操作・終わったスプリント・`recheck` が偽は None |
| `record_answer` | `gate` を載せる | 省けば中身はこれまでと同じ | 計画の外は None |
| `_begin_locked` | 再開の処理中のスプリントは入る | `held` の待ちで一時停止したスプリントと `gate` の待ちで一時停止したスプリントの両方で、`record` が 3 項目を持つ | 一時停止の処理中・一時停止中で `row_entered` が書かれない |
| `_border_pick` | `record` を持つ結果は待ちになり、`hold_all` を呼ばない | — | — |

## 数えるレーンの規則と生死の判定（`lane/machine`・`lane/liveness`）

満たす決定: 決定 1・3・7、受け入れ条件 1・2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `lanes_of` | `src/ndf/progress/lane/machine.py` | 変更 | 変えない | レーンが数えるスプリントか開発ループを持つかを `any(r.counted …)` で決める |
| `gate_question` | `src/ndf/progress/lane/liveness.py` | 新設 | `(out: Optional[Mapping[str, Any]]) -> Optional[str]` | `ndf progress wait` の結果が承認ゲートの待ちなら `metrics.gate.id` を返す |
| `judge` | `src/ndf/progress/lane/liveness.py` | 変更 | 変えない | `awaiting_next` より先に数え方の状態を読む |
| `judge_lanes` | `src/ndf/progress/lane/liveness.py` | 変更 | 変えない | 稼働中でないスプリントの待ちは読まない |
| `classify` | `src/ndf/progress/lane/liveness.py` | 変更 | 変えない（`Materials` に `vacated: bool = False` を足す） | 順 2 の次に「一時停止中で、中止でも next 待ちでもなければ `done`」を適用する |

- `held_seats`・`count`・`admitted` は変えない。`lanes_of` の値を読むためである
- `judge` は上から順に適用する。(1) 行（`LaneRow`）が無ければこれまでどおり。(2) `awaiting_next` なら、数え方の状態によらず `RESUMING`。(3) `VACATING`・`VACATED` で `seat.wait` が `held:` なら `HELD`、`gate:` なら `WAITING_ANSWER`。(4) `RESEATING` なら `RESUMING`。(5) 次の 4 つをすべて満たせば `ENDED`。(a) `row.regated` が真か `seat.cause` が `consumed` である。(b) `sprint == SPRINT_GATE`（承認ゲートを待っている）。(c) 一覧を読めた。(d) ラッパーが動いていない。(6) ほかはこれまでの順。(2)〜(4) は `STALL_KINDS` に入らない
- `classify` の今の順は、(1) 一覧を読めなければ `carry`、(2) ラッパーが動いていれば `done`、(3) 回答待ちのリクエストが開いていれば `carry`、(4) スプリントの記録を読めないか工程が動いていれば `carry`、(5) ほかは `lost` である（(3)(4) の中止した計画の例外は今のまま）。`carry` は次の観測まで持ち越す、`done` は指示を終わったことにする、`lost` は消えたとみなしてもう一度起動する、という分類である。一時停止中のスプリントを `done` にする条件は (2) と (3) の間に足す
- `gate_question` は `metrics.gate.id` を読む。次の 2 つの場合は None になる。(a) `ndf plan` で流すプランの中の承認ゲート。この結果には値が載らない。(b) 承認資料を出す操作が、回答・開き直し・別の提示と同時になって質問を作らなかった結果（`gate/asking.py` の `busy_result`）。値が承認ゲートの工程の待ちの結果に載ることは、コードで読んだだけである（`gate/entry.py` の `present` が `gate/asking.py` の `gate_result` を返す）。実行した結果では確かめていない（設計書の「未確認のまま残ること」の 1 行目）

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `lanes_of` | 一時停止中のスプリントだけのレーンは数えない | 一時停止の処理中・再開の処理中はラッパーが無くても数える | — |
| `gate_question` | 承認ゲートの結果から id を返す | `metrics.gate` の無い `gate` の結果は None | 結果なし・停止の結果は None |
| `judge` | 状態ごとの種類を返す。`regated` のスプリントと `cause` が `consumed` のスプリントは、承認ゲートの待ちでもラッパーが無ければ `ENDED` | 一時停止中で回答が記録されたスプリントは `RESUMING`。`regated` のスプリントも、ラッパーが動いている場合と一覧を読めない場合は、停滞とみなさない | 一時停止の処理中・一時停止中・再開の処理中は、ラッパーの一覧を読めなくても同じ |
| `classify` | 一時停止中は `done` | 中止か next 待ちの一時停止中は今の順で `lost` | 一覧を読めなければ `carry` |

## 回答と質問の記録（`plan/cli`・`plan/__init__`・`signals`・`gate/release`）

満たす決定: 決定 5、受け入れ条件 4・9、S7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `write_question` | `src/ndf/domains/relay/signals.py` | 変更 | 変えない | `tool_input.metadata.source` が文字列なら `source` として残す |
| `_read_gate` | `src/ndf/progress/plan/cli.py` | 新設 | `(a: argparse.Namespace, cwd: Path) -> None` | 承認ゲートの質問なら、今の質問の id を `a.gate` に置く |
| `_cmd_question` | `src/ndf/progress/plan/cli.py` | 変更 | 変えない | `a.gate` を `ask_request` へ渡す |
| `ask_request` | `src/ndf/progress/plan/__init__.py` | 変更 | `(conn, pid: str, wrapper: str, question: dict[str, Any], gate: Optional[str] = None) -> tuple[str, bool]` | `gate` があればリクエストの本文に載せる |
| `_cmd_answered` | `src/ndf/progress/plan/cli.py` | 変更 | 変えない | `--gate`（任意）を `record_answer` へ渡す |
| `sprint_wait` | `src/ndf/progress/lane/launch.py` | 変更 | `(sprint_id: str, run=None, timeout: Optional[float] = None) -> Optional[dict]` | `timeout` を起動の関数へ渡し、超えたら（`subprocess.TimeoutExpired`）None を返す。省けばこれまでと同じ |
| `_record_and_send` | `src/ndf/progress/gate/release.py` | 変更 | 変えない | 計画へ開くリクエストの本文に `gate: q.id` を足す |
| `_row_item` | `src/ndf/progress/plan/__init__.py` | 変更 | 変えない | 実行中のスプリントに `seat`（`status` と、一時停止の処理中・一時停止中なら `wait`）を足す |
| `wait_released` | `src/ndf/progress/plan/__init__.py` | 新設（`run._released` を移す） | `(view, rows, name: str, row: LaneRow) -> bool` | フェーズの待ちが解けたスプリントかを返す。`snapshot_of` と `machine_waits` が同じ関数を読む |
| `machine_waits` | `src/ndf/progress/plan/__init__.py` | 変更 | 変えない | 起動できるスプリントを持つレーンに加え、一時停止中で `awaiting_next` か `wait_released` のスプリントを持つレーンにも、上限を超えるなら `machine_wait` の中身を返す |

- `_read_gate`
  - 事前条件: コマンドの本体の前に実行する前処理の表 `_BEFORE["question"]` に置き、DB のトランザクションの外で打つ（`ndf progress wait` が同じ DB を開くため）
  - 事後条件: 区分が `ndf-gate:1` か `ndf-gate:2` で、ラッパーのレーンに実行中のスプリントか開発ループがあり、`gate_question` が値を返せば `a.gate` はその値。ほかは None
  - 副作用: 質問のファイルと DB を読み、`launch.sprint_wait` で `ndf progress wait <ID> --timeout 0` を実行する。時間切れは `limits.seconds("relay.lanes-ask-gate")`（20 秒）で、中継の上限 `relay.lanes-ask`（30 秒）より短い
- `_record_and_send` は、`_request_fields` を変えない。`_request_fields` は外のオーガナイザーへ出すファイルの中身でもあり、`external.request_body` が表に無い項目を断るためである。`gate` は計画へ開く本文を組むコードの行だけで足す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_read_gate` | 計画・レーン・実行中のスプリントか開発ループを引けない、待ちの結果を読めない | 計画の外の名前・DB が止まっている・承認資料の提示がほかの操作と同時になった | `_read_gate` | 既定値（`gate` なし）で続ける | リクエストはこれまでどおり開く | そのスプリントは一時停止せず数え続ける |
| `_read_gate` | 質問のファイルを読めない | 壊れた `question.json` | `_read_question` | 呼び出し元へ返す | これまでと同じ `PlanInputError` | 再実行できる |
| `_read_gate` | `ndf progress wait` が `relay.lanes-ask-gate`（20 秒）を超える | 承認資料の作成と GitHub の読み取りに時間を使う | `launch.sprint_wait` が None を返す | 打ち切り、既定値（`gate` なし）で続ける | 出さない。リクエストはこれまでどおり開く | そのスプリントは一時停止せず数え続ける |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `write_question` | `source` が残る | `metadata` の無い質問は `source` を持たない | `metadata` がオブジェクトでなくても書ける |
| `_read_gate` | 承認ゲートの質問で id を置く | `ndf-ask:` の質問は `ndf progress wait` を実行しない | 実行中のスプリントか開発ループが無ければ None。時間切れ（差し替えた起動の関数が `TimeoutExpired` を投げる）は None で、リクエストは開く |
| `_cmd_question`・`ask_request` | 本文に `gate` が載る | None なら項目を持たない | 同じ質問の 2 回目は開いたリクエストを使う |
| `_cmd_answered` | `--gate` が事象に載る | 省けばこれまでと同じ | 計画の外は断る |
| `_record_and_send` | 計画のリクエストに `gate` が載る | 外のオーガナイザーのファイルの項目は変わらない | — |
| `_row_item` | 一時停止中のスプリントに `status` と `wait` | 稼働中は `status` だけ | 開発ループ・終わったスプリントは `seat` を持たない |
| `machine_waits` | 上限が埋まると、回答が記録された一時停止中のスプリントと待ちが解けた一時停止中のスプリントのレーンに載る | 空きがあれば載らない。回答も無く待ちも解けていない一時停止中のスプリントのレーンには載らない | 一覧を読めない場合の扱いは、起動できるレーンと同じ |

## 観測と数え方の状態を移す操作（`plan/run`）

満たす決定: 決定 2・3・4・6・8・12、受け入れ条件 1〜3・5・10、S1・S2・S5・S6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `snapshot_of` | `src/ndf/progress/plan/run.py` | 変更 | 変えない | スナップショットに `seats`・`vacates`・`settles` を載せる |
| `_regates` | `src/ndf/progress/plan/run.py` | 新設 | `(spec, view, rows, found: liveness.Probes) -> list` | 承認の質問が未回答のまま無効になった一時停止中のスプリントを（レーン, 行のキー, スプリントの ID, 質問の id）で返す |
| `observe` | `src/ndf/progress/plan/run.py` | 変更 | 変えない | 動いている・区切りで止めた計画で、`_regates` の結果をスナップショットへ載せる（`run_decide.with_regates`） |
| `_seat_items` | `src/ndf/progress/plan/run.py` | 新設 | `(view, rows, found: Optional[Probes], outputs: Mapping[str, Any]) -> tuple[list, list, list]` | 観測の 3 つの並びを作る |
| `_work_of` | `src/ndf/progress/plan/run.py` | 変更 | 変えない | `Materials.vacated` にスプリントの状態を渡す |
| `vacate_lane` | `src/ndf/progress/plan/run.py` | 新設（耐久ステップ） | `(spec: dict, act: dict) -> dict` | T1・T3・T2 を実行する |
| `settle_seat` | `src/ndf/progress/plan/run.py` | 新設（耐久ステップ） | `(spec: dict, act: dict) -> dict` | T2 か T7 を実行する |
| `_confirm_seat` | `src/ndf/progress/plan/run.py` | 新設 | `(spec: dict, wrapper: str, sprint_id: str, seq: int, gone: str) -> Optional[str]` | 再開の処理中のスプリントを一覧で稼働中か一時停止中に決め、書いた状態を返す |
| `launch_lane` | `src/ndf/progress/plan/run.py` | 変更 | 変えない | スプリントの数え方の状態で、置き換え・再開・再実行・`stale` を分ける |
| `_reseat` | `src/ndf/progress/plan/run.py` | 新設 | `(spec, own: machine.PlanLanes, wrapper: str, where: machine.PlanPlace, act: Launch, row: LaneRow, go) -> dict` | T4〜T6 を実行する |
| `_same_trial` | `src/ndf/progress/plan/run.py` | 新設 | `(row: LaneRow, act: Launch) -> bool` | `act.seat > 0 and row.seat.launch == act.key and row.seat.since > act.seat` を返す |
| `_rebuilt` | `src/ndf/progress/plan/run.py` | 新設 | `(seat: Seat) -> dict` | 確定した遷移の `cause` から起動の結果を作り直す |

- `snapshot_of`: `found.sprint` を `_recording` で包んでから生死を判定し、受けた結果を `_seat_items` へ渡す。`vacates` の承認ゲートの質問のために `ndf progress wait` を追加で実行しない。`row.regated` で生死の判定が `ENDED` のスプリントは、（レーン, 行のキー, スプリントの ID, `seat.launch` の質問の id）を `regates` に載せる（出し直しの起動をもう一度実行するためである。判定の結果を使い、読み足さない）
- `_regates`（設計書の「出し直しの起動」）
  - 対象: 実行中のスプリントで、一時停止中・`seat.wait` が `gate:<Q>`・`awaiting_next` でないもの。中止した計画では空を返す
  - 手順: `found.sprint(sid)`（`ndf progress wait <ID> --timeout 0`）を実行し、その後でスプリントの記録を読む。`ndf progress wait` は読むだけでなく、承認の対象が変わっていれば工程を先頭へ戻す（差し戻し。`present` → `_restart`）。順を逆にすると、この呼び出しが起こした差し戻しを次の観測まで見落とす。`judge_lanes` は稼働中でないスプリントを読まないので、スプリントごとに 1 回である
  - 事後条件: 次の 3 つがそろうスプリントだけを返す
    1. `store.is_live` が偽（同じスプリントの工程を進める処理（`ndf progress next` など）が、実行中でも起動の途中でもない）
    2. 記録に `gate_id == Q` の事象 `answered`（`run.ANSWERED`）が無い
    3. 次のどちらかが成り立つ。スプリントの記録から `run.decide` が決める操作が `GATE` でない。または、`gate_question` が Q と違う質問の id を返す（None は違う id に数えない）
  - 承認資料の提示がほかの操作（回答・開き直し・別の提示）と同時になって `ndf progress wait` が `gate` でない結果を返しても、記録が承認ゲートの待ちなら返さない
  - 記録を読めなければ返さない（次の観測で読み直す）。`progress/run` の読み取りだけを使い、`progress/gate` は import しない
- `_seat_items`
  - `seats`: 実行中のスプリントの（レーン, 行のキー, スプリントの ID, `status`, `seq`）
  - `vacates`: `seat_wait` が値を返すスプリントと、一覧で動いている一時停止の処理中のスプリントの（レーン, 行のキー, スプリントの ID, `seq`, `wait`, `request`）。一時停止の処理中のスプリントの `wait`・`request` は `seat` の値
  - `settles`: 一覧を読めて動いていない一時停止の処理中のスプリントと、再開の処理中のスプリントの（レーン, 行のキー, スプリントの ID, `seq`）
  - 副作用: 一時停止の処理中・再開の処理中のスプリントがあるときに `found.wrappers()` を読む。結果は 1 回の観測の中で覚えるので、生死の判定と合わせて高々 1 回である。中止した計画では生死を判定しないので、`judge_lanes` でなくここで読む
  - `found` が None のスナップショット（`read_snapshot`）では `vacates`・`settles` が空になる
- ラッパーが動いているかは、どの関数も `liveness.wrapper_running` で読む
- `_confirm_seat`: 引数 `gone` は、一覧でラッパーが動いていないときに一時停止中と書く場合の `cause` である。ラッパーが動いていないときは原則として一時停止中を書く。ただし例外として、`lock_plan` の中で読み直したスプリントが次の 3 つをすべて満たせば、conductor が先へ進んだとみなし、`seated`（`cause=consumed`）を書く（設計書の「起動した conductor が先へ進んでいたスプリントは、ラッパーが落ちていても一時停止中にしない」）。`gone` が `refused`（ハブの断り）のときは、この判定をしない
  - `seat.launch` が `next:` で始まる
  - `awaiting_next` が偽
  - `holding` が偽

### 処理の手順

`vacate_lane`:

1. スプリントを読み直す。稼働中で `seq` が操作と同じなら T1 を `move_seat` で書く。`cause` は待ちのキーが `held:` なら `held`、ほかは `gate`。`recheck` は `held_waits` と、操作の待ちのキーから組んだ `GateNow`（`gate_request` の値）で `seat_wait` を呼び直し、同じキーかを返す
2. スプリントが一時停止の処理中で `wait` が操作と同じなら、書かずに次へ進む（再実行と、観測が見つけた一時停止の処理中のスプリント）。どちらでもなければ `stale`
3. `launch.wrappers()` を読む。None なら `stale`
4. 動いていれば `launch.stop` を実行する。失敗ならその結果を返す
5. 一覧を読み直す。None なら `stale`。動いていれば書かずに `{"ok": true}`。動いていなければ T2（`cause` は 4 で止めたら `stopped`、止めていなければ `absent`）を書いて `{"ok": true}`

`settle_seat`:

| スプリントの状態（番号が操作と同じ） | 一覧 | 書くもの | 返す結果 |
| --- | --- | --- | --- |
| 一時停止の処理中 | 動いていない | T2（`absent`） | `ok` |
| 一時停止の処理中 | 動いている | 書かない（止めるのは `Vacate`） | `stale` |
| 再開の処理中 | `_confirm_seat(gone="absent")` に任せる | 動いていれば T7 の `seated`（`present`）。いなければ、先へ進んだ記録があれば `seated`（`consumed`）、無ければ `vacated`（`absent`） | `ok` |
| どれでも | 読めない | 書かない | `stale` |
| 番号か状態が違う | 読まない | 書かない | `stale` |

`launch_lane` の続きの操作（`act.continues`）は、上から順に適用する。スプリントや開発ループを始める操作と止める操作は変えない。

| 順 | 条件 | 扱い |
| --- | --- | --- |
| 1 | `_same_trial` が真で、スプリントが再開の処理中 | `_confirm_seat(gone="absent")` を実行し、書いた状態の `_rebuilt` を返す。一覧を読めなければ `stale`。起動しない |
| 2 | `_same_trial` が真で、ほかの状態 | `_rebuilt` を返す。起動も書き込みもしない |
| 3 | `act.seat > 0` で、スプリントが一時停止中で `seq == act.seat` | `_reseat` |
| 4 | `act.seat > 0` のほか | `stale` |
| 5 | `act.seat == 0` で、スプリントが稼働中でない | `stale` |
| 6 | ほか | これまでどおり（再開の指示の確かめ → `go(seated=True)` → ハブが、このスプリントの同時実行数の 1 つ分が登録簿に無いとして起動を断れば `_retry_without_seat`） |

順 1・2 は、再開の指示の確かめ（`_relaunch_check`）より先に適用する。後に適用すると、`_relaunch_check` が起動済みのラッパーを見つけ、`_same_trial` の分岐へ進まずに成功を返して、T5 が書かれないためである。順 3 の操作が再開の指示による起動なら、`_reseat` の前に `_relaunch_check` を実行する。順 4 は `_reseat` を呼ばないので、`_relaunch_check` も実行しない。

`_reseat` は `machine.admitted` を実行し、その `go(held)` の中で次の順に進める。

1. T4（`reseating`・`cause=admitted`・`launch=act.key`）を書く。None なら起動せずに `stale`
2. `go(held)`（`seated=False`）で起動する（`go` の引数 `seated` は登録簿にある同時実行数の 1 つ分をそのまま使う指定、`held` は起動の許可が数えたレーンの名前の一覧である。数え方の状態の `seated` や待ちのキーの `held:` とは別である）
3. 結果に従って次の表のとおり書く

| 起動の結果 | 一覧 | 書くもの | 返す結果 |
| --- | --- | --- | --- |
| 成功 | 読まない | T5（`launched`） | 起動の結果 |
| ハブの断り（`waiting`） | 動いていない | T6（`refused`）。ハブが起動していないので、先へ進んだ記録は読まない | 起動の結果（待ち） |
| ハブの断り | 動いている・読めない | 書かない（次の観測の `Settle`） | 起動の結果（待ち） |
| ほかの失敗 | 動いている | `seated`（`present`） | `{"ok": true}` |
| ほかの失敗 | 動いていない（先へ進んだ記録がある） | `seated`（`consumed`） | `{"ok": true}` |
| ほかの失敗 | 動いていない（記録が無い） | T6（`launch_failed`） | 起動の結果（失敗） |
| ほかの失敗 | 読めない | 書かない（次の観測の `Settle`） | 起動の結果（失敗） |

`admitted` が待たせた・排他を取れない・上限の値が壊れている・索引を書けないときは `go` が呼ばれず、スプリントは一時停止中のままになる。

`_rebuilt` の対応:

| 最後の `cause` | 返す結果 |
| --- | --- |
| `launched`・`present`・`consumed` | `{"ok": true, "detail": …}` |
| `launch_failed`・`absent` | `{"ok": false, "detail": …}` |
| `refused` | `{"ok": false, "waiting": {"reason": "machine-lanes", "machine_lanes": null, "cap": null, "unreadable": []}, "detail": …}` |
| ほか | `{"ok": false, "stale": true, "detail": …}` |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_regates` | スプリントの記録を開けない・読めない | DB が止まっている | `command.STOPPABLE`・`OSError` | 既定値（そのスプリントを返さない） | 出さない | 次の観測で読み直す |
| `_seat_items` | 一覧を読めない | `ndf relay ls` の失敗 | `found.wrappers()` | 既定値（一時停止の処理中・再開の処理中に操作を出さない）で続ける | 出さない | スプリントは数え続け、次の観測で読み直す |
| `vacate_lane` | ラッパーを止められない | `ndf relay stop` の失敗 | `launch.stop` の結果 | 再試行（操作のキーで数える） | 回数の上限に達したら `halt_failed` のリクエストを 1 回 | スプリントは一時停止の処理中のまま数える。人が止めれば `Settle` が T2 を書く |
| `vacate_lane`・`settle_seat` | 一覧を読めない・状態が違う | 同上・古い操作 | 各手順 | 呼び出し元へ `stale` | 出さない | 失敗に数えない。次の観測で再実行できる |
| `_confirm_seat` | 一覧を読めない | 同上 | `launch.wrappers()` | 呼び出し元へ None | 出さない | 再開の処理中のまま数える |
| `_reseat` | 上限・起動の排他を取れない | ほかのレーンで同時実行数が上限に達している | `machine.admitted` | 呼び出し元へ返す（待ち） | `ndf lanes status` の読み方は変わらない | 一時停止中のまま。次の観測で再実行できる |
| `_reseat` | 起動の失敗 | tmux・起動の確かめ・応答待ちの切れ | `go` の結果と一覧 | 再試行（操作のキーで数える） | 回数の上限に達したら `launch_failed` のリクエスト（区切りで止めた計画でも書く） | 上の表のとおり。2 本目は起動しない |
| `launch_lane` | `launch.Unsupported` | 起動の入力を組めない | `first_input` | これまでどおり `final` の失敗 | `launch_failed` | スプリントは一時停止中のまま |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `_reseat` と、別の計画の起動の許可 | マシン全体の同時実行の空き | `admit.lock` の中で数え、その中で T4 を書いてから起動する。ロックを取る順は `admit.lock` → `lock_plan` | 再開の処理中は数えるので、別の計画が数える分に入る |
| 同じ計画の観測と操作 | スプリントの数え方の状態 | 耐久ワークフロー 1 本が操作を 1 つずつ実行する | 中断した操作は同じ引数で再実行され、番号と `_same_trial` で分かれる |
| 手動の `ndf relay restart` | そのレーンのラッパー | この実装では直列化しない（#4103） | 起動したラッパーは一覧に出た時点で数える |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `launch_lane` | 再開の指示による起動（一時停止中からの再開を含む） | これまでどおり `run.log` の 1 行 | 起動の最初の入力 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `snapshot_of`・`_seat_items` | 一時停止する理由のあるスプリントが `vacates` に載る | `registered: true, running: false` の項目は動いていない扱い。一時停止の処理中・再開の処理中が無ければ一覧を読み足さない | 一覧を読めなければ `settles` が空 |
| `_work_of` | 一時停止中のスプリントの指示が `done` | — | — |
| `_regates` | 差し戻されたスプリントと、待ちが別の質問の id になったスプリントを返す | Q の回答が記録にある・Q を待ったまま（提示の競合で `gate` でない結果が返る場合を含む）・工程を流す作業が動いているスプリントは返さない | 記録を読めなければ返さない。中止した計画は空 |
| `vacate_lane` | T1 → ラッパーを止める → T2 | T1 の後・ラッパーを止めた後に中断して再実行しても進む | ラッパーを止める失敗・一覧が None は一時停止の処理中のまま |
| `settle_seat` | 表の 5 行 | 同じ操作の 2 回目は `stale` | — |
| `_confirm_seat` | 動いていれば `seated`、いなければ `vacated` | いなくても、`next:` のキーで起動した conductor が先へ進んでいれば `seated`（`consumed`）。`awaiting_next` か `holding` のスプリントと、`cancel:`・`regate:` のキーは `vacated` | 読めなければ書かない |
| `launch_lane` | 順 1〜6 | 同じキーで `seat == 0` の後続の操作は、今のとおりラッパーを置き換えて起動する | 一時停止中のスプリントへの `seat == 0` の操作は `stale` |
| `_reseat` | 表の 7 行 | 上限 1 で別の計画が動けば T4 を書かない | T4 が None なら起動しない |
| `_same_trial` | T4 の後の同じ操作は真 | `seat == 0` は偽 | 別の T4 の後の古い操作は偽 |
| `_rebuilt` | `cause` ごとの結果 | `refused` は待ち | `held`・`gate` は `stale` |

`launch.replace` の呼び出し回数は、再開を各位置で中断して再実行しても合わせて 1 回である（`test_plan_run_seat.py`）。

## 判断（`plan/run_decide`）

満たす決定: 決定 2・3・6・10・11、受け入れ条件 2・6、S5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `with_seats` | `src/ndf/progress/plan/run_decide.py` | 新設 | `(snap: dict, seats, vacates, settles) -> dict` | スナップショットへ 3 つの並びを載せる |
| `with_regates` | `src/ndf/progress/plan/run_decide.py` | 新設 | `(snap: dict, regates) -> dict` | スナップショットの `regates` の後に足す |
| `_seated` | `src/ndf/progress/plan/run_decide.py` | 新設 | `(snap: Snapshot, act: Launch) -> Optional[Launch]` | 続きの操作を、出さないか、`seat` を持つ操作にする |
| `_launches` | `src/ndf/progress/plan/run_decide.py` | 変更 | `(snap: Snapshot) -> list[Launch \| Vacate \| Settle]` | `Vacate`・`Settle` を足し、続きの操作を `_seated` へ通す |
| `_recoveries` | `src/ndf/progress/plan/run_decide.py` | 変更 | 変えない | 再開を `_seated` へ通す |
| `_candidates` | `src/ndf/progress/plan/run_decide.py` | 変更 | `(state, policy) -> list[Launch \| Vacate \| Settle]` | 操作を `_rank` の順に安定に並べる |
| `_rank` | `src/ndf/progress/plan/run_decide.py` | 新設 | `(act) -> int` | 止める操作 0・`Vacate` と `Settle` 1・`seat > 0` の `Launch` 2・ほか 3 |
| `_after_launch` | `src/ndf/progress/plan/run_decide.py` | 変更 | 変えない（`act` は `Launch \| Vacate`） | `stale` を失敗に数えず、`Vacate` を止める操作と同じに扱う |
| `_fail` | `src/ndf/progress/plan/run_decide.py` | 変更 | 変えない（同上） | `Vacate` の、回数の上限に達した失敗を `final`・`halt_failed` にする |
| `_reportable` | `src/ndf/progress/plan/run_decide.py` | 変更 | 変えない | 区切りで止めた計画でも、一時停止の操作（キーが `vacate:` で始まる）の `halt_failed` と、キーが `RunState.reseats` にある `launch_failed` を返す |

- `_seated`: スプリントが一時停止の処理中・再開の処理中か、`vacates` に載れば None。目標の再設定（`/goal` の入れ直し）の操作（`goal` があり `recovery` でなく、`regate` も無い）は、スプリントが稼働中でなければ None。それ以外の操作は、スプリントが一時停止中なら `seat=<観測の seq>` を持たせる。`seats` に無いスプリントはそのまま返す。出し直しの起動（`regate` がある）は `goal` を持つが、目標の再設定には含めず「それ以外の操作」として扱う
- 出し直しの起動
  - 作る操作: `_launches` は `regates` の各スプリントから `Launch(lane, row, goal=sid, regate=Q)` を作り、`_seated` へ通す（一時停止中のスプリントは `seat=<観測の seq>`、再実行する稼働中のスプリントは 0）
  - キー: `regate:<sid>:<Q>`
  - 回数の上限: `_candidates` は目標の再設定と同じく `_relaunchable` を適用し、同じキーの起動の成功を `Policy.attempts` 回までにする。失敗の回数と打ち切りは `_fail` がキーで数える
  - 停滞の通知: `_notice_stalls` は、`_relaunchable` な出し直しの操作があるレーンを `relaunching` に足し、再実行が残る間は知らせない。`_continued` の接頭辞（`CONTINUE_PREFIXES`）にも `regate:` を足し、起動した直後の読み直しでは知らせない
  - 続きの起動の数え方: `_of_work` は `regate:<sid>:` で始まるキーもそのスプリントの続きの起動に数える
  - 起動の入力: `first_input` の `goal` の分岐（`launch.goal_prompt`）をそのまま使う
- `_launches`: スプリントや開発ループを始める操作と止める操作は変えない。`_cancels_given_up` と `_candidates` の絞り込みは、`cancel`・`sprint` を `Launch` の操作だけから読む
- `_after_launch`: 結果が `stale` なら `tried` に足すだけにする（`waiting` と同じ）。`act.stops` の操作は `history` と `started` に入れない。待ちでも `stale` でもない結果の `Launch` が `seat > 0` か `regate` を持てば、そのキーを `reseats` に足す
- 区切りで止めた計画の起動の失敗（設計書の決定 4）: `_reportable` は、今の「再開の指示を受けた作業の `launch_failed`」に加えて、キーが `reseats` にある `launch_failed` を返す。`reseats` で持つのは、起動に一度成功した後の再実行が `seat` 0 の操作になり、操作の値からは一時停止中からの再開と分からないためである。期限切れの失敗（`_expire_launched`）も同じキーなので含まれる。`reseats` は判断の状態で、記録した操作と結果から毎回同じ値になる。前の版の記録の操作は `seat` も `regate` も持たないので空のままで、`durable.FORMAT` は上げない
- `Settle` の結果は、`decide` が `tried` に足して `_after_observe` へ進むだけである。`launched` にも失敗にも数えず、打ち切らない
- `_expire_launched` は変えない。`_launches` に残る `Vacate` と続きの操作のキーを、これまでと同じ期限で数える。`_expiry_reason` は `act.stops` で文面を選ぶ
- `decide`・`_perform` は、`Vacate` を `vacate_lane`、`Settle` を `settle_seat` へ分ける。`Act` に 2 つの型を足す

前の版が記録したスナップショットには `seats`・`vacates`・`settles`・`regates` が無い。空で補うと、操作の並びはこれまでと同じになる。そのため、途中の耐久ワークフローを回復しても呼び出しの順は変わらず、`durable.FORMAT` は上げない。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Vacate`（`lane`・`row`・`sprint`・`seq`・`wait`・`request`） | 操作の型。`key` は `vacate:<レーン>/<行のキー>:<wait>`、`stops` は真、`halt`・`recovery` は偽 | `run_decide.py` | — |
| `Settle`（`lane`・`row`・`sprint`・`seq`） | 操作の型。`key` は `settle:<レーン>/<行のキー>:<seq>`、`halt`・`recovery`・`stops` は偽 | `run_decide.py` | — |
| `Launch.seat` | 欄（キーに入れない） | `run_decide.py` | `0` |
| `Launch.regate` | 欄（値があればキーは `regate:<goal>:<regate>`） | `run_decide.py` | `None` |
| `Launch.stops` | 性質（`halt` を返す） | `run_decide.py` | — |
| `Snapshot.seats`・`vacates`・`settles`・`regates` | 欄 | `run_decide.py` | 空の並び |
| `RunState.reseats`（一時停止中からの再開と出し直しの起動を実行したキー） | 欄 | `run_decide.py` | 空の組 |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_after_launch`・`_fail` | `Vacate` の後もラッパーが動き続ける | `Vacate` の中の `ndf relay stop` は成功したのに、一覧には動いていると出続ける | `_expire_launched` | `Vacate` を再実行し、回数の上限に達したら再実行をやめる | 実行中と区切りで止めた計画は `halt_failed` を 1 回。中止した計画は `ndf lanes wait` の `new_stalls`（下の段落） | スプリントは一時停止の処理中のまま。実行中と区切りでは、`halt` の `Launch` と同じく、人が止めてリクエストを閉じる |

一時停止の処理中のスプリントのラッパーを止められないときの知らせ方は、区切りで止めた計画と中止した計画で次のとおりである（設計書の決定 6）。

- 区切りで止めた計画: `_fail` はこれまでどおり知らせを `unreported` に置き、`_reportable` が `vacate:` のキーの `halt_failed` も返す。`write_report` は区切りの計画へ書けるので変えない。レーンの最後のスプリントか開発ループが終わった後にラッパーを止める操作（`halt:` のキー）の扱いは変えない
- 中止した計画: リクエストを書けないので、`_fail` はこれまでどおり知らせを置かない。知らせは `ndf lanes wait`（次の「計画の知らせ」）が、耐久ワークフローの状態でなく記録の数え方の状態から出す。`_cancels_given_up` は変えない
- 人が `ndf relay stop` でラッパーを止めた後の続き: 耐久ワークフローが残っていれば、次の観測の `Settle` が T2 を書く。中止した計画の耐久ワークフローは、ほかのスプリントを中止するための起動が回数の上限まで失敗すると `cancel_failed` で終わりうる。このため、人がラッパーを止めた後は、オーガナイザーが `ndf lanes run <計画名>` を背景で打つ（下の「中止した計画でラッパーを止められないときの手順」）。このコマンドは、耐久ワークフローがまだ動いていれば、実行のキー（計画ごとの排他）が空くのを待つ。無くなっていれば、続きの処理を実行する

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `with_seats` | 3 つの並びが載る | 並びの無いスナップショットはこれまでと同じ操作の列 | — |
| `with_regates`・`_launches`・`_notice_stalls` | `regates` のスプリントに `regate:` のキーの操作が 1 つ出る。再実行する稼働中のスプリントの操作は `seat` が 0 で、その間は停滞を知らせない | 起動できてラッパーが動けば操作は出ない。同じキーの起動の成功が上限に達すると操作は出ず、停滞を知らせる | 起動の失敗は同じキーで数え、回数の上限に達すると `launch_failed` |
| `_seated` | 一時停止中の操作が `seat` を持つ | `vacates` に載るスプリントは None | 一時停止の処理中・再開の処理中は None |
| `_launches`・`_recoveries` | `Vacate`・`Settle` が出る | 再開した直後も同じキー | 一時停止の処理中のスプリントに再開の指示による起動が出ない |
| `_candidates`・`_rank` | 止める操作 → 同時実行の空きを作る操作 → 一時停止中のスプリントの操作 → 新しいスプリントか開発ループの開始 | 同じ順位の中は今の並び | — |
| `_after_launch` | `Vacate` の成功は `launched` | `stale` は失敗に数えない | 再開した 1 スプリントの conductor が next の前に落ちると、期限の後に同じキーで再実行する |
| `_fail` | `Vacate` の失敗が上限に達すると `halt_failed` | `Settle` は数えない | — |
| `_reportable` | 区切りで止めた計画で、`vacate:` のキーの `halt_failed` と、`seat > 0` か `regate:` で起動したキーの `launch_failed` を返す | 起動の成功の後、`seat` 0 の同じキーの再実行が上限に達した `launch_failed` も返す。`halt:` のキーの `halt_failed` は、区切りでは返さない | 一時停止中から再開していないキーの `launch_failed` は、再開の指示が無ければ返さない |

## 計画の知らせ（`plan/wait`）

満たす決定: 決定 6

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `read_seen` | `src/ndf/progress/plan/wait.py` | 変更 | 変えない | 中止した計画に一時停止の処理中のスプリントが残る間は `ended` を偽にし、猶予を過ぎたスプリントを `stalls` に足す |

- 対象は、計画が中止で、実行中のスプリント（`LaneRow.active`）の `seat.status` が `VACATING` のものである。計画を中止した後は T1 を実行しないので、対象は増えない
- 対象が 1 つでもあれば `Seen.ended` は偽である。`report` と `wait_decide` は変えない。`ended` が偽なので、結果に `next` が載る
- `seat.at`（一時停止の処理に入った時刻）から `table.answer_next_grace()` の秒（`contracts/limits/parallel-run.answer-next.json`）以上たった対象は、`<レーン>/<行のキー>:vacating` を `stalls` に足す。末尾の `:vacating` は、回答の後の停滞のキー（`<レーン>/<行のキー>`）と `--known-stalls` で取り違えないためである
- 耐久ワークフローが消えていても同じ結果になる。記録だけを読むためである

単体テストの観点（時刻は引数で渡し、実際には待たない）:

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_seen` | 中止した計画の一時停止の処理中のスプリントが猶予を過ぎると `stalls` に載り、`ended` は偽 | 猶予の前は `stalls` に載らず `ended` は偽。一時停止中になれば `ended` は真 | 一時停止の処理中のスプリントが無い中止と、完了した計画は、これまでと同じ |

## 既存の部品の再利用

次の表は、新設する関数ごとに、使える既存の部品を確かめた結果である。

満たす決定: 決定 2・7・9、受け入れ条件 8

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `LaneRow.counted` | `lanes_of` の中の `r.state == RUNNING` | `machine.py` を読んだ | 式をここへ移す |
| `gate_request` | `gate/asking.py` の `release_request_of`・`plan_request` | `grep -rn 'def release_request_of' -A8 src/ndf/progress` | `lane` は `gate` を読めないので使えない |
| `seat_wait` | `run._released`・`implementation_wait`・`held_waits` | `rules.py`・`run.py` を読んだ | `held_waits` の値を受けて使う |
| `move_seat` | `_locked_row`・`checked_write` | `lane/__init__.py` を読んだ | 使う |
| `gate_question` | `liveness.sprint_wait` | `liveness.py` を読んだ | 種類だけを返すので、id は別に読む |
| `_read_gate` | `launch.sprint_wait`・`lane_of_wrapper`・`liveness.running_row`・`_BEFORE` の表 | `plan/cli.py`・`plan/__init__.py` を読んだ | 使う |
| `_seat_items` | `_recording`・`_live`・`Probes.wrappers` | `run.py` を読んだ | 使う |
| `vacate_lane`・`settle_seat`・`_confirm_seat` | `launch.stop`・`launch.wrappers`・`wrapper_running` | `grep -rn 'def move_seat\|def settle\|def vacate\|row_seat' src/ndf`（該当する部品は無い） | 3 つを使う |
| `_reseat` | `machine.admitted`・`_retry_without_seat` | `run.py`・`machine.py` を読んだ | `admitted` を使う。`_retry_without_seat` は状態を書かないので使わない |
| `_same_trial`・`_rebuilt` | `launch.read_spawn` の結果の形 | `launch.py` を読んだ | 結果の形を合わせる |
| `with_seats` | `with_released`・`with_halts` | `run_decide.py` を読んだ | 同じ形にする |
| `_seated`・`_rank` | `_of_work`・`_candidates` の絞り込み | `run_decide.py` を読んだ | 状態を読む部品は無い |

## 手順書と契約

満たす決定: 決定 5・7、受け入れ条件 7

| 文書 | 書くこと |
| --- | --- |
| `docs/contracts/commands.md` | `ndf lanes status` のスプリントの `seat` と、一時停止中のスプリントのレーンの `machine_wait`、`ndf lanes answered` の `--gate` |
| `skills/development-workflow/references/parallel.md` | 回答の手順で `ndf lanes answered` に `--gate` を添える。値は、設計承認などでは `ndf answer` に渡した質問の id、リリース承認ではリクエストの `gate`。一時停止の処理中・一時停止中の読み方と、`halt_failed` のときに人がラッパーを止める操作。オーガナイザーが `ndf lanes wait` の打ち直しをやめる条件を、これまでの「結果の `metrics.state` が終わりである」から、「結果に `next`（もう一度 `ndf lanes wait` を打つコマンド）が無い」へ変える。中止した計画の `metrics.new_stalls` に `:vacating` で終わるキーがあるときの対応（下の「中止した計画でラッパーを止められないときの手順」）。出し直しの起動が回数の上限に達し、生死の判定が `ENDED` になって届く停滞の知らせ（`ended`）では、開いたままの古い質問のリクエストを閉じてから `ndf lanes start` で再開を指示すること |
| `skills/development-workflow/references/parallel-checks.md` | 「マシン全体の同時実行数」で、一時停止中のスプリントは数えない |
| `docs/specifications/` の 3 本 | 設計書の「確定仕様の書き換え」の表のとおり |
| 用語集 | 設計書の「用語」の 5 語 |

### 中止した計画でラッパーを止められないときの手順

`parallel.md` には次の手順を書く。この場面は耐久ワークフローがラッパーを止められなかった後なので、オーガナイザーも止められないことがある。`ndf lanes wait` の結果の `next`（もう一度 `ndf lanes wait` を打つコマンド）は、キーを `--known-stalls` に入れるので、同じキーは二度と `new_stalls` に載らない。そのため、止められたかをオーガナイザーが確かめ、止められなければ利用者へ問う。

1. キー `<レーン>/<行のキー>:vacating` のレーンとスプリントを利用者へ伝える
2. `ndf relay stop <ラッパー>` でラッパーを止める。成功したら、`ndf lanes run <計画名>` を背景で打ち、`next` を打つ。中止した計画では `ndf lanes idle refresh` を打たない
3. 次の 2 つのどちらかなら、理由（コマンドの失敗の出力、または一時停止の処理中のままであること）を添えて、利用者に問う
   - `ndf relay stop` が失敗した
   - 手順 2 の後に返った `wait` の `metrics.stalls` に、同じキーが残る（`ndf lanes status` でも一時停止の処理中のままである）
4. 利用者の答えがあるまで、`wait` を打ち直さない。打ち直しても同じキーは知らされず、起きるたびにトークンを使うだけになる

| 利用者の答え | オーガナイザーがすること |
| --- | --- |
| 利用者がラッパーを止めた | `ndf lanes run <計画名>` を背景で打ち、`next` を打つ。同じキーがまだ残れば、手順 3 へ戻る |
| 今は止めない | `[ndf-parallel] finished <計画名>` の行を出して待ちを終える。レーンごとの結果の要約に、次の 3 点を載せる。そのスプリントは一時停止の処理中のままで中止されていない。同時実行数を 1 つ使い続ける。続けるには、ラッパーを止めてから `ndf lanes run <計画名>` を打つ |
