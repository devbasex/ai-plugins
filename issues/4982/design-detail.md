# 並列開発計画: 待機レーンをキャッシュの寿命まで残し、尽きたら止めて起動し直すための詳細設計（#4982）

元の設計書は [design.md](design.md)（以下「設計書」）である。決定の番号・I1〜I7・止める条件の番号（「止める条件 1〜6」など）は設計書（止める条件は設計書の「止める条件」の表）、受け入れ条件の番号は [requirements.md](requirements.md) を指す。パスは `plugins/ndf/` からの相対で書く。

この文書で使う略した呼び方は次のとおりである。ほかの語は設計書の「用語」と同じ意味で使う。

| 呼び方 | 意味 |
| --- | --- |
| 記録 | 止めると決めた記録（計画の事象 `standby_parked`） |
| 有効な記録 | 設計書の「記録が有効」の 3 条件を満たす記録 |
| 止めている途中・止めた | 有効な記録があり、ラッパーが一覧で動いている・動いていないと読めた状態 |
| 起点 | 回復の出発点になる予約。止めたレーンを起動し直したときの予約（`standby_left`）のうち、conductor が受領したもの（決定 9） |
| 回復 | 起点の予約を受領した直後に落ちたレーンを、受領した回答を載せ直して起動し直すこと（決定 9） |
| 区切り（`round`） | 回復の回数を数える単位。0 から始まり、打ち切ったレーンへ人が再開を指示するたびに 1 つ進む。進んだ区切りでは、回数を 0 から数え直す（決定 9） |
| 打ち切り | 回復の回数が尽きた状態（決定 9） |
| 稼働中の数 | 実行中の行を持つレーンのラッパーと、一覧で動いているラッパーの名前を合わせ、同じ名前を一度だけ数えた本数から、待機レーンを除いた数（`machine.count` の `Count.total`）。起動しようとしているレーン自身のラッパーは数えない。今回の起動の 1 本を足した本数が上限を超えると（`machine.admit`）、起動が理由 `machine-lanes` で待つ。そのため、今の本数が上限と同じなら起動は待つ |
| 残りうる数 | 稼働中の数に待機レーンの数を足し、止めた待機レーンを引いた数（`Count.alive`）。上限 × 設定された倍率（`parallel-machine.standby` の `factor`。既定 2）と比べる。この上限は既存の `machine.total_cap` で求め、小数点以下を切り捨てる。今回の起動の 1 本を足した本数がこの上限を超えると（`machine.admit`）、行を始める起動などが理由 `machine-total` で待つ |
| 旧いリリースの待ち | 旧いバージョンの `ndf lanes release` が結果を持って閉じ、レーンがまだ受け取っていないリクエスト（決定 6） |
| 受け渡しの回答 | 旧いバージョンの `ndf lanes answered` が行に書いた、リクエストのキーを持たない回答（`row_answered`）のうち、同じスプリントの結果を持って閉じたリクエストの 1 件と対応付けたもの。旧いバージョンでは、リリースの結果はこの回答でレーンへ届いていた（決定 6） |

## モジュールマップ

`*` は新設するファイルである。

```text
plugins/ndf/
├── contracts/workflow/progress.json        # 事象 standby_parked・resume_retried、書き込み元と中身の追加
├── contracts/limits/{cache.wake,parallel-run.launch}.json   # 読むモジュールの追加
└── src/ndf/
    ├── contracts/named_cap.py              # リレーハブの断りの語 replaced・busy
    ├── progress/lane/
    │   ├── __init__.py                     # 計画の書き込みの印（plan_write・fence_of・drop_fence・fence_path）
    │   ├── types.py                        # ParkMark*・ResumeRetry*・UnkeyedAnswer*
    │   ├── fold.py                         # 新しい事象の畳み込み
    │   ├── waits.py                        # 記録の有効性・待ち・旧いリリースの待ち・回復の状態
    │   ├── machine.py                      # 数え方・起動の許可・空きの要求のファイル
    │   ├── liveness.py                     # 判定 parked・静かかの判定
    │   └── launch.py                       # 照合つきの停止と置き換え
    ├── progress/plan/
    │   ├── run_park.py*                    # 止める対象と、記録して止める手
    │   ├── run_room.py*                    # 空きを待つ起動の本数を数えて書く
    │   ├── run_recover.py*                 # 回復の対象と、回復の起動
    │   ├── recovery_decide.py*             # 再開の指示の判断（run_decide から移す）
    │   ├── run.py・run_decide.py・run_snapshot.py・run_acts.py  # 観測と手の配線
    │   ├── run_leave.py・deliver.py        # 起動し直しと、同じ会話へ続きの 1 行を返す
    │   ├── __init__.py・release_shared.py・release_settle.py・release_answer.py・cli.py   # リリースの結果の記録
    │   └── status_view.py・idle.py         # 表示と空き
    ├── progress/gate/{release,answering}.py   # 回答の冪等のキーと、変更要求で閉じる経路
    └── domains/relay/{observe,hub,cli,signals,signals_attempts,leave_probe,switch_decide,wrapper_answer}.py  # reusable と、照合してから止める・続きの 1 行（--continue）
    └── domains/hooks/{main,guards/relay_mark}.py   # 入力の記録の片付けと、応答を終えた起動の ID の記録
```

依存の向き: `gate` → `plan` → `lane` の一方向で、これまでと同じである。`plan` の中では `run` → `run_park`・`run_room`・`run_recover`・`run_leave` → `lane` と呼ぶ。`run_decide` は DB と DBOS を読むモジュールを読み込まない。そのため `run_park`・`run_room`・`run_recover` は `run_decide` から読み込まず、観測がスナップショットに載せた値で受ける。`progress` は `domains/relay` を読み込まず、中継の事実は `ndf relay` のコマンドで受ける。逆の向きは今もあり（`relay/leave_probe.py` が `progress/plan` を読む）、この設計では `relay/hub` が印の場所を解くときに、関数の中で `lane/machine` を読み込む。

分け方の理由:

- 数え方（`lane/machine`）も、記録の有効性と回復の状態を読む。`lane` は `plan` を読めないので、純粋な判定を `lane/waits` に置き、手を打つ側だけを `plan/run_park`・`plan/run_recover` に置く
- 空きの要求のファイルは、起動の許可（`machine.admitted`）が同じ排他の中で減らすので、読み書きを `lane/machine` に置く。`plan/run_room` は「何本待つか」を数える側だけを持つ
- `plan/run.py` は 997 行、`plan/run_decide.py` は 959 行、`plan/__init__.py` は 972 行で、どれも行数の上限 1,000 に近い。そこで次のように分ける
  - `run.py` の待機を出る手の対象を作る 4 関数は、`run_leave.py` へ移す
  - `run_decide.py` の再開の指示の判断は、新設の `recovery_decide.py` へ移す（`run_decide` から同じ名前で公開し続ける）
  - `__init__.py` に足す処理は、`release_shared.py`・`release_answer.py` に置く

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `contracts/workflow/progress.json` | 変更 | 事象の種類・書き込み元・中身の形を持つ | — | — | — |
| `contracts/limits/cache.wake.json` | 変更 | `read_by` に `ndf.domains.relay.observe` を足す | — | — | — |
| `contracts/limits/parallel-run.launch.json` | 変更 | `read_by` に `ndf.progress.lane.machine` を足す（回復の回数の上限） | — | — | — |
| `src/ndf/contracts/named_cap.py` | 変更 | リレーハブと起動する側が共有する断りの語を持つ | 無し | `named_cap` | 定数 `REPLACED`・`BUSY`・`CHANGED` |
| `src/ndf/progress/lane/__init__.py` | 変更 | 計画の書き込みの印を読み書きする | `store`・`core.durable_locks` | `lane`・`Fence` | `plan_write`・`fence_of`・`drop_fence`・`fence_path`（新設） |
| `src/ndf/progress/lane/types.py` | 変更 | 記録・回復の試行・キーの無い回答の型を持つ | 無し | `ParkMark`・`ResumeRetry`・`UnkeyedAnswer`・`LaneRow` | `LaneRow.progress`（新設） |
| `src/ndf/progress/lane/fold.py` | 変更 | 事象を畳み込む | `types` | `fold` | `_fold_parked`・`_fold_resume_retried`（新設）、`_fold_closed`・`_fold_standby`・`_row_from`・`_apply_resumed`（変更） |
| `src/ndf/progress/lane/waits.py` | 変更 | 待機・記録の有効性・回復の状態を判定する | `types`・`rules`・`liveness` | `waits`・`Recovery` | `park_of`・`legacy_releases`・`handover_of`・`plain_question_open`・`recovery_of`（新設）、`standby_of`（変更） |
| `src/ndf/progress/lane/machine.py` | 変更 | 数えて起動を許可し、空きの要求を読み書きする | `waits`・`liveness` | `PlanLanes`・`Parked`・`Count` | `shortage`・`expected_stops`・`write_room`・`read_rooms`・`consume_room`・`admit_lock`・`room_fence`・`fence_file`（新設）、`lanes_of`・`count`・`held_seats`・`admitted`・`machine_seats`（変更） |
| `src/ndf/progress/lane/liveness.py` | 変更 | レーンの生死と再開の指示を分類する | `types` | `liveness` | `quiet`（新設）、`judge_lanes`・`classify`・`_idle_for`（変更） |
| `src/ndf/progress/lane/launch.py` | 変更 | 照合つきの停止と置き換えをリレーハブへ頼む | `contracts.named_cap` | `Guard`・`Seat` | `stop`・`replace`・`read_spawn`（変更） |
| `src/ndf/progress/plan/run_park.py` | 新設 | 止める対象を選び、記録してから止める | `lane`・`release_shared` | `run_park` | `targets`・`park_lane`（新設） |
| `src/ndf/progress/plan/run_room.py` | 新設 | 残りうる数の上限で待つ起動の本数を数えて書く。空きが必要な手を見分ける | `lane` | `run_room` | `waiting_starts`・`short_of_seat`・`publish`（新設） |
| `src/ndf/progress/plan/run_recover.py` | 新設 | 回復の対象を選び、回復の起動を打つ | `lane`・`deliver`・`run_seat` | `run_recover` | `targets`・`resume_lane`（新設） |
| `src/ndf/progress/plan/recovery_decide.py` | 新設 | 再開の指示の判断（`run_decide` から移し、回復の手を足す） | `lane`・`run_acts`・`run_state`・`run_snapshot` | `Recovered` | `with_recovery`・`_recoveries`（移動。`_recoveries` は変更） |
| `src/ndf/progress/plan/run.py` | 変更 | 観測と耐久ステップを配線する | 上の `plan` のモジュール | `run` | `snapshot_of`・`_judge`・`launch_lane`・`_perform`・`_indexed_until_done`（変更） |
| `src/ndf/progress/plan/run_decide.py` | 変更 | スナップショットから手を作って並べる | `recovery_decide`・`run_acts`・`run_snapshot` | `run_decide` | `_launches`・`_candidates`・`_after_launch`・`_notice_stalls`・`_withdrawable`（変更） |
| `src/ndf/progress/plan/run_snapshot.py` | 変更 | スナップショットに止める対象と回復の対象を載せる | 無し | `Snapshot` | `with_stopped`（新設） |
| `src/ndf/progress/plan/run_acts.py` | 変更 | 手の型を持つ | `lane.types` | `Launch`・`Leave`・`Recover` | `Launch.key`（変更）、`Recover.key`（新設） |
| `src/ndf/progress/plan/run_leave.py` | 変更 | 待機を出る手の対象を作り、打つ | `lane`・`deliver` | `run_leave` | `leave_targets`（`run.py` から移動・変更）、`_standby_item`・`_covered_requests`（移動・変更）、`_reserve`・`_launch_input`・`_launch_leave`・`leave_standby`・`_deliver_leave`・`_received_keys`・`_check_inherited`・`_inherited_verdict`・`_settled_try`・`_in_flight`・`_pending_try`（変更）、`_returnable`・`_key_held`（新設） |
| `src/ndf/progress/plan/deliver.py` | 変更 | 会話へ渡す回答の文を組む | `lane` | `deliver` | `recovery_line`・`continue_line`（新設）、`_resume_line`・`leave_line`・`to_wrapper`・`withdraw_attempt`（変更） |
| `src/ndf/progress/plan/__init__.py` | 変更 | 手で打つ結果の記録を受ける | `release_shared`（関数の中で読み込む） | `plan` | `record_release`（変更） |
| `src/ndf/progress/plan/release_shared.py` | 変更 | 結果の記録を書く共通の処理を持つ | `lane`・`plan` | `release_shared` | `record_results`・`close_rejected`（新設）、`return_requests`（変更） |
| `src/ndf/progress/plan/release_settle.py` | 変更 | 耐久ワークフローの結果の記録を共通の処理へ寄せる | `release_shared` | `release_settle` | `_record`（変更） |
| `src/ndf/progress/plan/release_answer.py` | 変更 | 打ち直した結果と記録済みの結果を比べる | 無し | `release_answer` | `conflicts`（新設） |
| `src/ndf/progress/plan/cli.py` | 変更 | `answered` を断り、`release` の結果を伝える | `plan`・`lane` | `cli` | `_cmd_answered`・`_cmd_release`（変更） |
| `src/ndf/progress/plan/status_view.py` | 変更 | 止めた状態と数を表示する | `lane` | `status_view` | `machine_waits`・`_lane_items`・`status_of`（変更） |
| `src/ndf/progress/plan/idle.py` | 変更 | 空きの数え方に、一覧を読めたかを渡す | `lane` | `idle` | `free_of`（変更） |
| `src/ndf/progress/gate/release.py` | 変更 | リリースの回答の冪等のキーを計画のリクエストのキーにする | `plan` | `release` | `take_reply`（変更） |
| `src/ndf/progress/gate/answering.py` | 変更 | 変更要求でリクエストを閉じる経路を保つ | `plan.release_shared` | `answering` | `_reject_release`（変更） |
| `src/ndf/domains/relay/observe.py` | 変更 | 会話のキャッシュを使い回せるかと、今の起動が応答を終えたかを一覧に載せる | `keep_cache`・`signals` | `observe` | `replied_launch`（新設）、`conductor_activity`・`_turn`（変更） |
| `src/ndf/domains/relay/hub.py` | 変更 | 止める直前に対象を照合する | `observe`・`contracts.named_cap` | `hub` | `_guard`・`_checked_kill`・`_fenced`・`is_replace`（新設）、`handle`・`spawn`・`stop`・`_replace_ready`・`_carries_cap`（変更） |
| `src/ndf/domains/relay/cli.py` | 変更 | `--pid`・`--idle`・`--fence` を受けて要求に載せる。`answer` は `--continue` を受ける | `hub` | `cli` | `_hub`・`_parser`・`_spawn_flags_error`・`_answer`・`_answer_outcome`・`_wait_result`（変更）、`_answer_args_error`（新設） |
| `src/ndf/domains/relay/signals_attempts.py` | 変更 | 回答の入力を書く。`--continue` では質問のファイルを求めない | `keep_cache` | `signals_attempts` | `write_answer`・`withdraw_answer`（変更）、`note_sending`・`note_passing`・`note_entered`・`forget_key`・`key_state`・`processing`・`prune_keys`（新設） |
| `src/ndf/domains/relay/signals.py` | 変更 | 応答の終わりの記録に、その応答を終えた起動の ID を載せる | 無し | `signals` | `write_activity`（変更） |
| `src/ndf/domains/hooks/guards/relay_mark.py` | 変更 | Stop の hook が、自分の起動の ID を応答の終わりの記録へ渡す | `signals` | `relay_mark` | `_write_stop`（変更） |
| `src/ndf/domains/hooks/main.py` | 変更 | SessionStart の片付けに、保持期限を過ぎた入力の記録を足す | `signals_attempts` | `main` | `_session_start`（変更） |
| `src/ndf/domains/relay/leave_probe.py`・`src/ndf/progress/plan/leave_probe.py` | 変更 | 予約のキーの続きの 1 行がどこまで進んだかを、待機を出る手に読ませる | `signals_attempts` | `Probe` | `key_state`（新設）、`taken`（変更） |
| `src/ndf/domains/relay/switch_decide.py` | 変更 | 質問の無い見回りでも、続きの 1 行の要求があれば回答の手を選ぶ | 無し | `switch_decide` | `decide`（変更） |
| `src/ndf/domains/relay/wrapper_answer.py` | 変更 | 子を止めて同じ会話を 1 行で続ける手に、`continue` を足す | `observe`・`keep_cache` | `AnswerSteps` | `_answer_line`・`_on_answer`・`_note_answer`（変更） |

確定仕様・手順書・用語集（受け入れ条件 7）は、設計書の「設計の結果」の `docs/` と `skills/` のファイルを、実装の PR で実装に合わせて書き直す。手順書の「まとめたリリース」からは `ndf lanes answered` の手順を外す（決定 6）。

## 事象と畳み込み（`lane/types`・`lane/fold`・`progress.json`）

満たす決定: 決定 3・6・9、受け入れ条件 4・9・10

分け方の理由: 事実はすべて追記する事象で持ち、「止めている途中」「止めた」「打ち切り」は畳み込みに持たない（決定 3・9）。読む側がラッパーの一覧と合わせて毎回決める。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `LaneRow.progress` | `lane/types.py` | 新設 | `@property -> int` | `max(resumed_seq, entered_seq, held_seq)`。行の進み（記録の有効性の比較に使う） |
| `_fold_parked` | `lane/fold.py` | 新設 | `(view: PlanView, ev: model.Event) -> PlanView` | レーンごとの最後の記録を `PlanView.parks` に置く |
| `_fold_resume_retried` | `lane/fold.py` | 新設 | `(view: PlanView, ev: model.Event) -> PlanView` | 回復の試行を `PlanView.resumes[lane]` の末尾に足す |
| `_fold_closed` | `lane/fold.py` | 変更 | `(view: PlanView, ev: model.Event) -> PlanView`（引数を `EventDraft` から変える） | 閉じる事象の本体に `release` があれば、`Request.closed_release_at` に事象の時刻を置く |
| `_fold_standby` | `lane/fold.py` | 変更 | 変えない | `standby_left` の `handover` を `StandbyMark.handover` に読む |
| `_row_from` | `lane/fold.py` | 変更 | 変えない | キーの無い `row_answered` を `unreceived` に `@<番号>` で積み、`unkeyed` にも残す |
| `_apply_resumed` | `lane/fold.py` | 変更 | 変えない | `act` のある再開は `answered` に挙がった値（`@<番号>` を含む）だけを外し、`act_seqs` に（act, 番号）を足す |

`@<番号>` を `answered` の値にするのは、キーの無い回答 1 件を指して受け取れるようにするためである（決定 6 の「受領はその 1 件だけ」）。`ndf lanes row resumed --answered` の引数の形は変えない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_fold_parked` | `child` か `covers` の形が違う | 壊れた事象 | 同じ関数（`_child_of`・`_wait_covers`） | `child` を読めない記録は置かない（そのレーンは止めていない待機レーンになる） | 無し | 次の観測が条件を満たせば書き直す |
| `_fold_resume_retried` | `round`・`attempt` が整数でない | 壊れた事象 | 同じ関数 | `round` は 0、`attempt` は 1 と読む（件数は数える） | 無し | 回数の上限は守られる |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `ParkMark(row, covers, progress, child, seq, at)` | 型 | `lane/types.py` | `child` は `(pid, child_pid)` |
| `ResumeRetry(row, origin, round, attempt, previous_end, instruction, seq)` | 型 | `lane/types.py` | `previous_end` は None か文字列。`instruction` は None か `<スプリントの ID>:<番号>` の文字列 |
| `UnkeyedAnswer(seq, at, word)` | 型 | `lane/types.py` | — |
| `PlanView.parks`・`PlanView.resumes` | 欄 | `lane/types.py` | 空の dict（`retries` は触る場所の取得の回数が使っているので別の名前にする） |
| `Request.closed_release_at` | 欄 | `lane/types.py` | None |
| `StandbyMark.handover` | 欄（`tuple[tuple[str, int], ...]`。リクエストのキーと回答の番号） | `lane/types.py` | `()` |
| `LaneRow.unkeyed`・`LaneRow.act_seqs` | 欄 | `lane/types.py` | `()` |
| `LaneRow.unreceived` | 欄の型の変更（`tuple[Optional[str], ...]` → `tuple[str, ...]`） | `lane/types.py` | `()` |
| `STANDBY_PARKED`・`RESUME_RETRIED`・`UNKEYED_PREFIX` | 定数 | `lane/types.py` | `"standby_parked"`・`"resume_retried"`・`"@"` |

`progress.json` の変更は次のとおりである。

| 対象 | 変更 |
| --- | --- |
| 事象の表 | `standby_parked`・`resume_retried` を足す（`level: plan`・`actors: ["workflow"]`・`scope: row`・同じ名前の `payload`）。`release_recorded` の `actors` に `organizer` を足す |
| `payloads.standby_parked` | 必須 `lane`・`row`・`covers`・`progress`・`child`（`standby_cover`・`standby_child` を使う。`child` は null を許さない） |
| `payloads.resume_retried` | 必須 `lane`・`row`・`origin`・`round`・`attempt`・`previous_end`・`instruction`（区切りを進めた再開の指示の識別 `<スプリントの ID>:<番号>`。ほかは null） |
| `payloads.standby_left` | 任意の `handover`（`{"key": 文字列, "seq": 整数}` の配列）を足す |
| `payloads.standby_returned` | `cause` の値に `replaced`・`busy` を足す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `LaneRow.progress` | `LaneRow.resumed_seq`・`entered_seq`・`held_seq` | `lane/types.py` を読んだ | 3 つの欄を使う |
| `_fold_parked` | `_wait_covers`・`_child_of` | `lane/fold.py` を読んだ | 使う |
| `_fold_resume_retried` | `_fold_dispatched` などの `_PLAN_FOLDS` の形 | 同上 | 表へ足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `LaneRow.progress` | 3 つのうち最大を返す | どれも無い行は 0 | — |
| `_fold_parked` | 同じレーンの 2 件目が 1 件目を置き換える | 別のレーンの記録は残る | `child` の無い事象は置かない |
| `_fold_resume_retried` | 2 件を順に持つ | `previous_end` が null | 整数でない `round` |
| `_fold_closed` | 本体に `release` がある閉じ方は時刻を持つ | `release_recorded` の後に本体の無い閉じ方をしたリクエストは時刻を持たず、結果は残る | — |
| `_fold_standby` | `handover` を読む | `handover` の無い事象は空 | 形の違う要素は飛ばす |
| `_row_from` | キーの無い回答が `@<番号>` で積まれる | キーのある回答は今と同じ | — |
| `_apply_resumed` | `answered` の `@<番号>` の 1 件だけが外れる | `act` の無い再開は全部外れる | 挙がっていないキーの無い回答は残る |

## 記録の有効性・待ち・回復の状態（`lane/waits`）

満たす決定: 決定 3・5・6・9、受け入れ条件 4・5・9

分け方の理由: 待機の判定は `standby_of` の 1 か所のままにし（要求の「境界」）、閉じたリクエストの待ちを足す 2 つの場合をその中に置く。記録の有効性の 3 条件のうち、行の 2 つは `park_of`、ラッパーの 1 つは呼び手が持つプロセス ID を `standby_of` へ渡して判定する。`lane/waits` は一覧を読まないためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `park_of` | `lane/waits.py` | 新設 | `(view: PlanView, row: LaneRow, lane: str) -> Optional[ParkMark]` | 最後の記録の `row` が `row.key` で、`progress` が `row.progress` と同じなら返す（有効の条件 1・2） |
| `standby_of` | `lane/waits.py` | 変更 | `(view, lanes, lane, running_pid: Optional[int] = None) -> Standby` | 有効な記録の待ちと旧いリリースの待ちを足して待機を判定し、`Standby.parked` に有効な記録を返す |
| `legacy_releases` | `lane/waits.py` | 新設 | `(view: PlanView, row: LaneRow, lane: str) -> list[tuple[Wait, Optional[int]]]` | 旧いリリースの待ちと、受け渡しの回答の番号（無ければ None） |
| `handover_of` | `lane/waits.py` | 新設 | `(row: LaneRow, requests: Sequence[Request]) -> dict[str, int]` | そのスプリントの、結果を持って閉じたリクエストすべてと `row.unkeyed` を一対一に対応付け、リクエストのキーから受け渡しの回答の番号を引く表を返す（対応の無いキーは載せない） |
| `plain_question_open` | `lane/waits.py` | 新設 | `(view: PlanView, lane: str) -> bool` | 承認ゲートでない開いた質問があるか（止める条件 4） |
| `recovery_of` | `lane/waits.py` | 新設 | `(view: PlanView, row: LaneRow, lane: str) -> Optional[Recovery]` | 起点が今の行にあり回復を終える記録が無ければ、起点・区切り・回数・終わり方を返す |

`handover_of` の対応付けは次の規則による。同じ回答を 2 件の結果の受領の証拠に使わないためである。キーの無い回答を、番号の小さい順に 1 件ずつ見る。候補は、まだ回答を割り当てていないリクエストのうち、結果の語が回答の語と同じで `closed_release_at <= 回答の at` のものである。候補から、閉じた時刻が最も新しい 1 件に割り当てる（同じ時刻ならキーの順で後のもの。候補が無い回答は割り当てない）。リクエストと回答は一対一である（設計書の項目「旧いバージョンの回答」）。

`Recovery` は `NamedTuple(origin: StandbyMark, round: int, attempts: int, ends: tuple[Optional[str], ...])` である。起点は、同じレーン・同じ行の最後の記録（`standby_parked`）より後の `standby_left` のうち、その予約のキー（`act`）が `row.act_seqs`（受領した予約のキー）に載っているもの、つまり受領済みの予約である。このうち、受領した記録（`row_resumed`）の番号が、回復を終える記録の最後の番号 `max(row.entered_seq, row.held_seq)` より大きいものだけを候補にし、最初に受領されたものを起点にする。候補が無ければ、回復は終わっているか始まっていないので None を返す。

同じ行で進んでから次の待機に入ると、起点は次の受領へ移る。たとえば 受領 A → `row_entered` → `row_held` → 受領 B と進んだ直後に落ちたときは、受領 A は候補から外れ、受領 B が起点になる。回復で起動した conductor が書く `--act` の無い `row_resumed` は `row.act_seqs` に載らないので、起点を変えず、回数も戻さない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `standby_of` | 記録の待ちのキーのリクエストが計画に無い | 壊れた事象 | 同じ関数 | その待ちを足さない | 無し | — |
| `recovery_of` | 起点の `standby_left` が見つからない | 記録の前に落ちた・先へ進んだ | 同じ関数 | None（回復の対象にしない） | 無し | — |

### 分岐の条件と結果

`standby_of` が足す待ちは次のとおりである。足した待ちも、今の覆いの判定（`covering`）を通す。同じ `Wait` は 1 つにする。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `standby_of` | 有効な記録があり、`running_pid` が None か記録の `child` の pid と同じ | 記録の承認の待ちのうち、リクエストが閉じたものを「解けた」待ちとして足す。`parked` に記録を返す |
| `standby_of` | 有効な記録があり、`running_pid` が記録の pid と違う | 記録を無いものとして判定する（手で起動し直したラッパー） |
| `standby_of` | 旧いリリースの待ちがある | 記録の有無によらず「解けた」待ちとして足す |
| `legacy_releases` | 閉じる事象の本体の結果が `released` か `rejected`、中身の `sprint_state` が行の `sprint_id`、受け渡しの回答が無いか、その回答を受領していない | 対象に含める |
| `legacy_releases` | `returned`、`closed_release_at` が None、`sprint_state` が一致しない、受け渡しの回答を受領している | 含めない |

受け渡しの回答（番号 n）を受領したとは、次のどちらかが成り立つことをいう。`row.resumed_seq` は、`--act` 付きで別の予約のキーだけを受け取った再開でも進むので使わない。1 つは、行全体の再開がその回答の後にある（`row.resumed_whole_seq > n`。旧いバージョンの conductor が受け取った場合）ことである。もう 1 つは、`--act` 付きの再開の `answered` に `@<n>` がある（`row.unreceived` から `@<n>` が外れている。この設計の後に待機を出る手で受け取った場合）ことである。

記録の承認の待ちが開いたままのときは、今の `_approval_waits` が回答か結果の有無で解けたかを決める。閉じたリクエストは、回答・結果・取り下げのどれで閉じても「解けた」になる（設計書の「止めた待ちが解けたと読む条件」）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `park_of` | `covering`（予約の引き当て） | `lane/waits.py` を読んだ | 事象が違うので別の関数 |
| `legacy_releases` | `_approval_waits`・`gate/asking.closed_as_returned` | `grep -n "closed_as_returned"` | 開いたリクエストだけを読む・閉じ方を見ないので使えない |
| `handover_of` | `deliver._received` | `plan/deliver.py` を読んだ | 開いたリクエストと行全体の再開の比較で、`lane` から読めない |
| `plain_question_open` | `lane/types.gate_source`・`QUESTION_KIND` | `lane/types.py` を読んだ | 使う |
| `recovery_of` | `waits.acted` | `lane/waits.py` を読んだ | 受領の有無に使い、番号は `act_seqs` で引く |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `park_of` | 記録の直後は返す | `row_resumed`・`row_entered`・`row_held` のどれか 1 件で None になる | 別の行の記録は None |
| `standby_of` | 閉じたリクエスト（回答・結果・取り下げ）を持つ止めたレーンは待機で、解けている | 未回答の別の待ちがあれば `released` と `waits` が一致しない | pid の違うラッパーがあれば記録の待ちを足さない。記録の無いレーンの結果は今と同じ |
| `legacy_releases` | 記録が無い・キーの無い回答だけの 2 つは対象 | 受け渡しの回答と同じ時刻の回答は候補 | `returned`・受領済み・別のスプリントは対象外。受け渡しの回答が無く別の再開だけがある行は対象。受け渡しの回答の後に、`--act` 付きで別の予約のキーだけを受け取った再開があっても対象 |
| `handover_of` | 閉じた後で語が同じ回答を、その時点で最後に閉じたリクエストに割り当てる | 回答の時刻が、リクエストの閉じた時刻（`closed_release_at`）と同じなら割り当てる。候補 2 件の閉じた時刻が同じなら、キーの順で後のものに割り当てる | 語が違う回答と閉じる前の回答は選ばない。`rejected` が 2 件閉じた後の回答 1 件は後のリクエストだけに割り当て、先のリクエストには割り当てない |
| `plain_question_open` | 区分の無い開いた質問で真 | 閉じた質問は偽 | 承認ゲートの質問は偽 |
| `recovery_of` | 受領の直後は回数 0 | 回復の起動の `row_resumed` で起点が変わらない | `row_entered`・`row_held` の後は、次の予約を受領するまで None。止めると決めた記録を挟まずに 受領 A → `row_entered` → `row_held` → 受領 B と進むと、起点は受領 B で回数は 0。その後に回復の起動が `--act` の無い `row_resumed` を書いても、起点は受領 B のまま。次の行では None |

## 数え方と起動の許可（`lane/machine`）

満たす決定: 決定 4・8・9、受け入れ条件 3・5・8

分け方の理由: 数え方の規則を `count` の 1 か所に置く。この設計では、`PlanLanes` を計画の記録（計画のステートマシンの事象）だけで作り（ほかの計画の分も同じ）、一覧が要る判定は `count` が一覧を受けて行う。一覧を読めないことは空の dict でなく None で渡す。空の dict で渡すと、止めたレーンが「動いていない」と読まれて数から外れるためである（I2）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `lanes_of` | `lane/machine.py` | 変更 | 変えない | `PlanLanes` に、記録が有効なレーン（`parked`）と打ち切ったレーン（`abandoned`）を足す。保存先が SQLite の計画では、記録が無く、覆われていない待ちがフェーズの待ちだけの待機レーン（`dormant`。決定 9）も足す。PostgreSQL の計画では `dormant` を空にする。`dormant` の分類はここだけで行い、`count`・`snapshot_of`・`leave_targets`・`run_room` は `PlanLanes.dormant` を読む |
| `stopped_seats` | `lane/machine.py` | 新設 | `(plans, listed: Optional[Mapping]) -> frozenset[str]` | 記録が有効なレーンか `dormant` のレーンのうち、一覧を読めてラッパーが動いていないもののラッパーの名前。一覧が None なら空。「claude がいないと確かめた待機レーン」の判定はこの関数だけで行い、`count`・`snapshot_of`・`leave_targets`・`run_room` が同じ結果を使う |
| `count` | `lane/machine.py` | 変更 | `(plans, listed: Optional[Mapping], skip: str) -> Count` | `stopped_seats` のレーンを `stopped` に載せて残りうる数から引き、打ち切ったレーンを両方の数から除く |
| `held_seats` | `lane/machine.py` | 変更 | `(plans, skip: str, listed: Optional[Mapping]) -> tuple[str, ...]` | 打ち切ってラッパーが動いていないと読めたレーンを `held` から除く |
| `machine_seats` | `lane/machine.py` | 変更 | 変えない | 受けた一覧を `held_seats` に渡す |
| `admitted` | `lane/machine.py` | 変更 | 変えない | 残りうる数の上限を通した起動（`starts`）で、同じ排他の中でその計画の空きの要求を 1 減らす。`starts` によらず、許可を通した後の稼働中の数の空き（上限 − 今回の 1 本を足した稼働中の数）が、`read_rooms` の `waiting` の和より小さければ、同じ排他の中で空きの要求の印を書き換える（「待機レーンを止める」の「停止と計画の書き込みの直列化」） |
| `admit_lock` | `lane/machine.py` | 新設 | `() -> ContextManager[None]` | マシンの起動の排他（今の `_admit_lock` を公開の名前にする） |
| `shortage` | `lane/machine.py` | 新設 | `(got: Count, rooms: Mapping[str, int], total_limit: int, lanes_limit: int) -> int` | 不足の元。まず、空きの要求のうち起動に使える本数 `usable = min(sum(rooms.values()), max(0, lanes_limit − got.total))` を求める。空きの要求は、稼働中の数の空きまでしか起動に使えないためである。`usable` が 0 なら 0 を返し、止めない。1 以上なら `got.alive + usable − total_limit` を返す。0 の場合を分けるのは、残りうる数が既に上限を超えていると（受け入れ条件 3 の表の A〜C）、式だけでは起動できる要求が無くても 1 以上になるためである |
| `expected_stops` | `lane/machine.py` | 新設 | `(plans, listed: Mapping) -> tuple[str, ...]` | 止める見込みのあるレーンのラッパーの名前を、マシン全体で同じ順（記録の時刻 `at` の古い順、同じならラッパーの名前の順）に並べて返す。対象は、有効な記録があり、`Parked.stoppable` が真で、動いていて、静かで、止める手を打ち切っていない（`Parked.halted` が偽）レーンである。止める手を打ち切ったレーンは打ち直さないので、空きができると見込まない。止める候補から外す条件（`park_lane` の打ち直しをやめる条件）と同じ `halted` で決める |
| `write_room` | `lane/machine.py` | 新設 | `(plan_id: str, waiting: int, at: float) -> None` | 空きの要求のファイルを書き、`waiting` が 0 以下なら消す。前の値と同じなら `at` だけを書き換える。要求を書く前に `room_fence` を呼び、印がまだ無ければ作る |
| `room_fence` | `lane/machine.py` | 新設 | `() -> Optional[Fence]` | 空きの要求の印の名前（`room`）と今の値を返す。値のファイルかロックのファイルが無いか、値が壊れていれば、ロックのファイル・新しい乱数の値の順に作ってから返す。`admit_lock` を持つ中で呼ぶ。印のロックを占有で待たずに取れなければ（ハブが照合している途中）None |
| `fence_file` | `lane/machine.py` | 新設 | `(name: str) -> Optional[Path]` | 印の名前から、値のファイルの場所を決める。`room` はマシンの状態の保存先の `ROOM_FENCE`。`plan:<計画の ID>` は、マシンの計画の索引（`_index_file`）に同じ ID の計画があり、接続先が SQLite のときだけ、その DB のファイルから `lane.fence_path` で決める。ほかの名前・索引に無い計画・SQLite でない計画は None。リレーハブが使う（「照合してから止める」の `_fenced`） |
| `read_rooms` | `lane/machine.py` | 新設 | `(now: float, max_age: float) -> dict[str, int]` | 新しいファイルだけを、ファイル名ごとの `waiting` として読む |
| `consume_room` | `lane/machine.py` | 新設 | `(plan_id: str) -> None` | その計画の `waiting` を 1 減らし、0 なら消す |

- `write_room`・`consume_room` は呼び手が `admit_lock` を持つ中で動き、事後にファイルが無いか `waiting` が 1 以上である。書き方と空きの要求の印の扱いは「待機レーンを止める」の「停止と計画の書き込みの直列化」にある。`read_rooms` は読み取りだけである

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `write_room` | 書けない・消せない・排他を取れない | ファイルの権限・容量・ほかの起動 | `OSError`・`AdmitBusy` | 呼び手（`run_room.publish`）が標準エラーに 1 行出して続ける | 警告 1 行 | 次の読み直しで書き直す |
| `consume_room` | 読めない・書けない | 同上 | 同じ関数 | 飛ばして起動を続ける | 無し | 次の読み直しで待つ側が書き直す。その間は 1 本多く止めうる |
| `read_rooms` | 壊れたファイル・古いファイル | 落ちた計画の残り | 同じ関数 | 飛ばす | 無し | 次の書き込みで置き換わる |

### 分岐の条件と結果

`count` のレーン 1 本の扱いである。`skip` の名前はどの欄にも数えない。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `count` | 待機レーンで、有効な記録があり、一覧を読めて動いていない | `standby` と `stopped` に載せる（`alive` から引かれる） |
| `count` | 待機レーンで、有効な記録があり、動いていて pid が記録と同じか、一覧が None | `standby` だけに載せる |
| `count` | 記録の pid と違うラッパーが動いていて、記録の待ちを除くと待ちが無い（`Parked.alone` が真） | 記録を無いものとして扱う。待機でないので、`standby` から外し、稼働中に数える |
| `count` | 記録の pid と違うラッパーが動いていて、記録の待ちを除いても待ちが残る（`Parked.alone` が偽） | 記録を無いものとして扱う。記録の無い待機レーンとして、`standby` だけに載せる |
| `count` | 記録の無い待機レーンで `dormant` に載り、一覧を読めて動いていない | `standby` と `stopped` に載せる（待機レーンとして表示し、`alive` から引かれる。決定 9） |
| `count` | 記録の無い待機レーンで `dormant` に載り、一覧が None か動いている | `standby` だけに載せる |
| `count` | 打ち切ったレーンで、一覧を読めて動いていない | `lanes` にも `alive` にも数えない |
| `count` | 打ち切ったレーンで、一覧が None か動いている | 稼働中に数える |

`Count.alive` は `total + len(standby) − len(stopped)` になる。`standby` は止めたレーンを含むので、リレーハブへ渡す値は変えなくてよい。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Parked(wrapper, pid, alone, halted, stoppable, at)` | 型。`alone` は記録の待ちを除くと待ちが無いこと、`halted` はその記録の止める手を打ち切ったこと（計画に、`halt` の欄がその手のキーである `halt_failed` がある）。`stoppable` は止める条件 2〜4 が今もそろうこと（予約も受領待ちの予約も無く、解けていない待ちが残り、承認ゲートでない開いた質問が無い。`lanes_of` が `standby_of` と `plain_question_open` で求める）。`at` は記録の時刻 | `lane/machine.py` | — |
| `PlanLanes.parked`・`PlanLanes.abandoned` | 欄 | `lane/machine.py` | `()` |
| `Count.stopped` | 欄 | `lane/machine.py` | `()` |
| `ROOM_PATH` | 定数 | `lane/machine.py` | `Path("parallel") / "room"` |
| `FENCE_DIR` | 定数（計画の書き込みの印の置き場。SQLite の DB のファイルと同じディレクトリの下） | `lane/__init__.py` | `"fence"` |
| `ROOM_FENCE` | 定数（空きの要求の印の値のファイル。状態の保存先からの相対） | `lane/machine.py` | `Path("parallel") / "fence" / "room.json"` |
| 回復の回数の上限 | 設定値 | `contracts/limits/parallel-run.launch.json` の `attempts` | 3 |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 複数の計画の起動の許可・空きの要求の書き込み・空きを作る停止の選択 | 空きの要求のファイルと、マシンの数 | どれも `admit_lock` の中で行う。計画の排他を併せて取るときは、`admit_lock` → 計画の排他の順にする（今の `_reserving` と同じ順） | ファイルは毎回の読み直しが上書きする。落ちた計画の分は年齢で無視する |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `admit_lock` | `_admit_lock` | `lane/machine.py` を読んだ | 改名して公開する |
| `shortage` | `over_cap`・`total_cap` | 同上 | 残りうる数の上限は `total_cap`、稼働中の数の上限は `admitted` が比べる値と同じものを使う。`over_cap` は 1 本の可否しか返さない |
| `expected_stops` | `liveness.wrapper_running`・`liveness.quiet` | `lane/liveness.py` を読んだ | 使う |
| `write_room` | `index_plan`（一時ファイルからの改名）・`_index_file`（ファイル名の作り方） | `lane/machine.py` を読んだ | 同じ書き方と名前を使う |
| `read_rooms` | `indexed`・`_read_index` | 同上 | 読み方をならう。形が違うので関数は別 |
| `consume_room` | `write_room`・`read_rooms` | 同上 | 組み合わせて作る |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `lanes_of` | 有効な記録のレーンが `parked` に、回数が尽きたレーンが `abandoned` に載る | 回数が上限の 1 つ手前は載らない | 行が進んだ記録は載らない |
| `count` | 止めたレーンは `alive` から引かれる | 一覧が None なら引かない・打ち切りも数える | 記録だけで引かない（動いていれば数える） |
| `held_seats` | 打ち切って動いていないレーンが除かれる | 一覧が None なら残る | — |
| `admitted` | 通った起動で `waiting` が 1 減る | 1 から減るとファイルが消える。`starts` が偽の予約が稼働中の最後の枠を取ると、`waiting` は変わらず、空きの要求の印が変わる | 上限で待った起動と `starts` が偽の起動は減らさない。稼働中の空きが `waiting` の和以上に残る許可では印を変えない |
| `admit_lock` | 取れる | — | 取れなければ `AdmitBusy` |
| `shortage` | 12 本・要求 1・上限 12 で 1 | 要求が空なら 0。要求が 3 本でも稼働中の空きが 1 本なら 1 本分だけ数える | 稼働中の数が上限と同じなら、要求があっても 0。稼働中の数 12・残りうる数 13 で、どちらの上限も 12 のときも 0（式だけなら 1 になる）。残りうる数 13 で要求が空のときも 0 |
| `expected_stops` | 静かな停止中のレーンだけを、記録の古い順に返す | 動いていないレーンは含めない。記録の時刻が同じなら名前の順 | 応答中・背景の作業あり・止める手を打ち切ったレーン（`halted` が真）は含めない。停止に失敗し続けて `halt_failed` を知らせたレーンが 1 本あっても、静かで待ちの残る別のレーンが代わりに選ばれる。停止が `busy` で見送られた間にすべての待ちが解けたレーン、予約のあるレーン、承認ゲートでない質問が開いたレーンも含めない |
| `write_room` | 書いて読める | 0 は削除。同じ本数・増える本数では空きの要求の印が変わらず、減る本数と削除では変わる | 保存先が書けない。印のロックが取れなければ、空きの要求のファイルも印も書き換えず、次の読み直しで書き直す |
| `room_fence` | 印のファイルが 1 つも無い状態から最初の空きの要求を書くと、`room.json` と `room.lock` ができる。続けて空きを作る最初の停止を頼むと、ハブの照合が `changed` にならずに止まる | 2 回続けて呼んでも値は変わらない。要求を書いた後に印だけが消えていれば、`park_lane` の読み取りで作り直す | 壊れた値は新しい値で書き直す。ハブが占有を持つ間は None |
| `fence_file` | `room` と、索引にある SQLite の計画の場所を返す | 索引の `plan_id` が名前の ID と違えば None | 索引に無い計画・PostgreSQL の計画・パスや `..` を書いた名前は None |
| `read_rooms` | 2 計画の分を返す | 年齢がちょうど上限 | 壊れた JSON は飛ばす |
| `consume_room` | 2 → 1 | ファイルが無ければ何もしない | — |

## 待機レーンを止める（`plan/run_park`）

満たす決定: 決定 2・3・4、受け入れ条件 1・3・4・10

分け方の理由: 選ぶ関数（`targets`）は観測の結果だけを読む純粋な関数にし、止める手（`park_lane`）は記録とラッパーの停止を持つ。手は今の「終わったレーンのラッパーを止める手」（`Launch` の `halt`）に `park` を足した形にし、回数・打ち切り・知らせの処理を共有する。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `targets` | `plan/run_park.py` | 新設 | `(view, rows, listing: Optional[Mapping], wrapper_of: Callable[[str], str], rooms: Mapping[str, int]) -> list[dict]` | 止める条件 1〜6 がそろうレーンを、キャッシュを使い回せないもの（計画の並びの順）、空きの要求があるときの使い回せるもの（待ちの種類の順 `KIND_ORDER`、同じ種類は `moved` の古い順）の順で返す。待ちの種類を問わず、`reusable` だけで使い回せるかを決める（設計書の決定 2・4） |
| `park_lane` | `plan/run_park.py` | 新設 | `(spec: dict, lane: str, row: str, order: dict) -> dict` | 記録が無ければ確かめ直して書き、リレーハブに照合させてラッパーを止める |
| `plan_write` | `lane/__init__.py` | 新設 | `(store, plan_id: str, deadline: Optional[float] = None, wait: bool = True) -> ContextManager[sa.Connection]` | 印のロックを共有で取り、印を書き換えてから `store.transaction` を始め、コミットか中断の後に放す。印を書き換えられなければトランザクションを始めずに誤り。`deadline` があれば残り時間だけ待つ。`wait` が偽なら待たずに試し、取れなければ `FenceBusy`。保存先が SQLite でなければ印に触れずに `store.transaction` だけを開く |
| `fence_path` | `lane/__init__.py` | 新設 | `(db: Path, plan_id: str) -> Path` | 計画の印の値のファイルの場所（DB のファイルの隣の `fence/` の下。ファイル名は計画の索引のファイル（`machine._index_file`）と同じで、索引が `example.json` なら `fence/example.json`）。書く側・読む側・ハブの 3 つが同じ関数で場所を決める |
| `fence_of` | `lane/__init__.py` | 新設 | `(store, plan_id: str) -> Optional[Fence]` | 印のロックを占有で待たずに試し、取れたら印の名前（`plan:<計画の ID>`）と今の値を読んで放す。取れなければ None（書き込みの途中）。ファイルが無ければ作ってから読む |
| `drop_fence` | `lane/__init__.py` | 新設 | `(store, plan_id: str) -> None` | 耐久ワークフローの終わりに、印のロックを占有で待たずに試し、取れたら値のファイルとロックのファイルを消す |

`targets` の項目（`order`）は `{lane, row, sid, progress, covers, pid, marked, room, kind, seen}` である。`pid` は一覧のラッパーのプロセス ID（記録済みなら記録の値）である。`room` は「`reusable` が真」を表す（待ちの種類を問わない）。`kind` は残す価値の種類である。`KIND_ORDER`（`phase` → `release` → `gate`）は先に止める順、つまり残す価値の低い順に並べた定数で、`kind` はレーンの待ちのうちこの順で最も後ろ（残す価値が最も高い）のものである。`kind` は、レーンの解けていない待ちから決める。フェーズの待ち（`Wait.reason` が `phase`）は `phase` である。リリースのリクエスト（`RELEASE_KIND`）は `release`、承認ゲートの質問（`QUESTION_KIND` で `gate_source` がある）は `gate` である。`KIND_ORDER` は `plan/run_park.py` の定数 `("phase", "release", "gate")` で、並べる順はこの定数だけで決める（設計書の決定 4）。`room` の項目は `(KIND_ORDER の位置, moved, ラッパーの名前)` の順に並べる。`seen` は空きを数えるための一覧の抜き出し（名前・動いているか・pid・静かか）で、`room` の項目だけが持つ。一覧を読み直さないために手に載せる（設計書の「処理の回数」）。記録に書く `child` は、`run_leave._reserve` と同じくラッパーの状態（`leave_probe`）から読む。その pid が `order` の `pid` と違えば、記録を書かずに `stale` を返す（`child` は null を許さないので、欄だけを省いて書くことはしない）。

- `park_lane`
  - 事前条件: `order` は同じ読み直しの `targets` の項目。止める条件 5〜7 は、`targets` がこの項目を選んだときに確かめてある。`park_lane` が読み直すのは条件 1〜4 と、空きを作る停止での足りない本数である（「分岐の条件と結果」の `park_lane` の行）
  - 事後条件: 記録が書かれていればラッパーは止まっているか、次の読み直しが同じ記録を見て止め直せる
  - 副作用: 計画への `standby_parked` の追記と、`ndf relay stop <名前> --pid <pid> --idle --fence <印の名前>=<値>` の 1 回の起動。止める手は、この起動の間どの排他も持たない（下の「停止と計画の書き込みの直列化」）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `targets` | 一覧を読めない | `ndf relay ls` の失敗 | `listing` が None | 何も止めない | 無し | 次の読み直し |
| `park_lane` | 起動の排他を取れない | ほかの起動が排他を持つ | `AdmitBusy` | 失敗に数えず待つ | 無し | 次の読み直し |
| `park_lane` | 印のロックを取れない | 同じ計画の書き込みの途中 | `fence_of` が None・`FenceBusy` | `admit_lock` を持っていれば放し、`waiting` を返して失敗に数えない | 無し | 次の読み直し |
| `park_lane` | リレーハブが `replaced`・`busy` で断る | 手で起動し直した・作業を始めた | `launch.stop` の結果の `refused` | `waiting` を返し、失敗に数えない（I6） | 無し | 記録は残る。次の読み直しが状態を読み直す |
| `park_lane` | リレーハブが `changed` で断る | 印を読んだ後に計画か空きの要求が書かれた・書き込みの途中だった | `launch.stop` の結果の `refused` | `waiting` を返し、失敗に数えない | 無し | 次の読み直しで、印と条件を読み直して判定し直す。記録は残るが、その間に待ちが解ければ、キャッシュを使い回せるレーンは `run_leave._returnable` により同じ会話へ返す（新しい会話を起動しない） |
| `park_lane` | 停止の失敗 | tmux のセッションを止められない・ラッパーの終了が遅れる | `launch.stop` の結果の `ok` が偽・`cause` が `wait_timeout` | 呼び出し元へ返す。`Policy.attempts` 回で `halt_failed` | 知らせ「レーン <名前> のラッパーを止められない」 | 打ち直しは次の読み直しで手順の初めから行い、印の読み直し・条件の読み直し・ハブの照合（pid・静かさ・印）を必ず通る。打ち切った後は打たない。人が手で止めてリクエストを閉じる |
| `park_lane` | 記録の後・停止の前で落ちる | プロセスの中断 | 耐久ステップの再実行 | 記録があるので書かない。印と条件 1〜4 を読み直してから止める。リレーハブが pid・静かさ・印を照合する | 無し | 再実行できる |
| `park_lane` | 停止を頼んだ後に落ちる | プロセスの中断 | 耐久ステップの再実行 | ハブに残った要求は、処理されるときに印を照合する。中断の後に回答などが書かれていれば印が変わっているので止めない。書かれていなければ、止める条件は読み直した時のまま成り立つので止めてよい | 無し | 残った要求は今の要求と同じく、ハブが処理して結果を書く。頼む側がいない結果は今と同じく片付く |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `targets` | 計画が `WATCHED_STATES` でない、一覧が None、または保存先が SQLite でない | 空 |
| `targets` | 待機でない・予約（`reserved`・`unresumed`）がある・すべて解けた・承認ゲートでない質問がある・ラッパーが動いていない・静かでない | そのレーンを含めない |
| `targets` | `reusable` が真で、`rooms` が空（待ちの種類を問わない） | 含めない |
| `targets` | `reusable` が偽か null（待ちの種類を問わない） | `room` が偽の項目 |
| `targets` | `reusable` が真で、`rooms` があり、足りない本数が 1 以上 | `room` が真の項目。`kind` の順（`phase` → `release` → `gate`）、同じ `kind` は `moved` の古い順 |
| `park_lane` | `marked` が偽 | `lane.plan_write` のトランザクションで条件 1〜4 を読み直し、そろえば記録を書いて、下の「`marked` が真」の行の停止へ続ける。そろわなければ `{"ok": False, "waiting": {"reason": "stale"}}` |
| `park_lane` | `marked` が真（記録の直後に続けて止めるときも、耐久ステップの再実行で止め直すときも） | 先に計画の印を読み、それから記録が有効か（`park_of` が、`order` と同じ `progress` の記録を返すか）と条件 1〜4 を読み直す。どちらかが崩れていれば止めずに `stale` を返す。そろえば、読んだ印を付けてリレーハブに停止を頼む（下の「停止と計画の書き込みの直列化」）。記録の後に回答や新しい質問が書かれたり、行が進んだりした場合を、ここで見つける。リレーハブの照合（pid と静かさ）は計画の変化を見ないので、この読み直しの代わりにならない |
| `park_lane` | `room` が真で `marked` が偽 | 上の「`marked` が偽」の行の読み直しに加えて、`admit_lock` の中で `shortage − len(expected_stops) >= 1` のときだけ記録を書く（排他は `admit_lock` → 印の共有 → 保存先のトランザクションの順に取る）。`admit_lock` を持つ間は印を待たない。印の共有を待たずに取れなければ、`admit_lock` を放して `waiting` を返し、次の読み直しで判定し直す。`admit_lock` は記録を書いたら放す |
| `park_lane` | `room` が真で `marked` が真 | 上の「`marked` が真」の行の読み直しに加えて、`admit_lock` の中で `expected_stops` の並びの先頭から `shortage` 本以内に自分があるときだけ止める（決定 4 の手順 4）。並びはマシン全体で同じなので、不足が候補の数より少ないとき、止めるレーンと見送るレーンがどの計画から見ても同じになる。`shortage` は空きの要求を稼働中の数の空きまでに抑えて数えるので、稼働中の数に空きが無ければ止めない（受け入れ条件 1 の「稼働中の数に空きがある間」）。この判定と同じ `admit_lock` の中で空きの要求の印と、数えに使った一覧で動いているラッパーの名前を読み、放してから停止を頼む。どちらもハブが照合する。印は `machine.room_fence` で読むので、まだ無ければここで作られる。None なら `waiting` を返す |

#### 停止と計画の書き込みの直列化

この設計で足すハブの照合（pid と静かさ）は計画の書き込みを見ないので、計画ごとの「書き込みの印」（計画を書く前に必ず新しい値に変わるファイル）をハブに照合させる（設計書の I7）。止める手は条件を読み直す前に印の値を読んで停止要求に付け、ハブは tmux を打つ直前に同じ値かを確かめ、変わっていれば止めない。止める手は停止を頼む間どの排他も持たないので、中断しても計画の書き込みやほかの計画の起動を待たせない。

計画の書き込みの印の決まりは次の表のとおりである。

| 項目 | 決まり |
| --- | --- |
| 使う保存先 | 保存先が SQLite の計画だけで使う。SQLite では、同じ計画を書く処理はすべて同じ DB のファイルを開くので、DB のファイルの隣に置いた印も必ず同じものを見る。保存先が PostgreSQL の計画では、別のマシンや別の状態の保存先から同じ計画を書く経路を確かめられていない。そのため、空きを作る停止も含めて待機レーンを自動では止めない（`targets` が空を返す） |
| 置き場と中身 | DB のファイルと同じディレクトリの `fence/` に、値のファイルとロックのファイルを置く。ファイル名は、計画の索引のファイルと同じベース名に、`.json` と `.lock` を付けたものである（索引が `example.json` なら `fence/example.json` と `fence/example.lock`）。値のファイルの中身は、書き換えるたびに新しく作る乱数の値（`token`）1 つで、一時ファイルからの改名で書く。改名すると別のファイルになり、値のファイルに取ったロックが効かなくなるので、ロックは改名しないロックのファイルで取る |
| 印を書き換える書き込み | 計画の排他（`lane.lock_plan`）を取る書き込みのトランザクションは、次の行（印を書き換えない書き込み）の 1 つを除いてすべて書き換える。止める条件を変えるかを書き込みごとに見分けないのは、一覧から漏れた書き込みが古い停止要求を通すのを防ぐためである。行の記録・回答・質問の登録・予約・`ndf lanes release` の結果の記録・`ndf lanes request close` によるリクエストの終了と、耐久ワークフローが書く同じ種類の記録を含む。touches の比べる処理（`touches._compare_body`）がリクエストを登録・終了する書き込みも含む |
| 印を書き換えない書き込み | `touches.record_touches` による観測の事象（触る場所）の追記だけである。止める条件を変えない |
| 書き込みの取り方 | `lane.plan_write` で開く。印のロックを共有（`LOCK_SH`）で取り、印を新しい値に書き換えてから、保存先のトランザクションを始める。印を書き換えられなければ、トランザクションを始めずに誤りを返す。コミットか中断の後にロックを放す。書き換えをコミットの前に行うので、書き手がコミットの後に落ちても印は既に変わっている。書き込み同士は待ち合わない |
| 締め切りのある書き込み | `touches._compare_body` は `lane.plan_write(…, deadline=ctx.deadline)` で開く。ロックの共有は締め切りまでの残り時間だけ待ち、取れなければ今の締め切り切れと同じに扱う |
| 止める手の読み方 | 印のロックを占有（`LOCK_EX`）で待たずに 1 回だけ試し、取れたら値を読んで直ちに放す。取れなければ書き込みの途中なので、`waiting` を返して次の読み直しで判定し直す。書き込みの途中の値を読まないので、印を読んだ後に始まった書き込みは、必ず印を変えてから書く |
| ハブの取り方 | 占有を待たずに 1 回だけ試す。取れなければ書き込みの途中なので `changed` で断る。取れたら値を比べ、違うか値のファイルが無ければ `changed` で断る。同じなら占有を持ったまま tmux のセッションを止め、止めた直後に放す |
| 待たされる時間 | 書き込みは、ハブが tmux を 1 回打つ間（上限は `relay.tmux` の 10 秒）だけ待つ。保存先のトランザクションを始める前に待つので、ほかの計画の書き込みは待たない。止める手とハブは印を待たない |
| 片付け | 耐久ワークフローが終わるとき（`_indexed_until_done` の終わり。`publish(spec, 0)` と同じ時点）に、印のロックを占有で待たずに試し、取れたら値のファイルとロックのファイルを消してから放す。取れなければ消さず、計画の次の耐久ワークフローの終わりで消す。消した後に残っていた停止要求は、値のファイルが無いので `changed` で断られる。消した後の書き込みは、`lane.plan_write` が新しいファイルを作る。ロックのファイルを開いた後に消されていないかは、開いたファイルと今のパスの i ノード番号を比べて確かめ、違えば開き直す |

空きを作る停止（`room` が真）では、数えた後に不足が解消していれば止めない。不足が解消するのは、空きの要求の本数が減るか消えたとき、動いているラッパーが減ったとき、稼働中の数の空きが減って空きの要求が起動に使えなくなったときである。最後の場合は、別の待機レーンが同じラッパーで作業を再開して（待機を出る手の予約で）稼働中の最後の枠を使うときに起き、空きの要求の本数もラッパーの数も変わらない。そのため停止要求に次の 2 つを付け、ハブが tmux を打つ直前に照合する。

| 付けるもの | 変わる時点 | ハブの照合 |
| --- | --- | --- |
| 空きの要求の印（DB のファイルとは別の、マシンに 1 つのファイル `<状態の保存先>/parallel/fence/room.json` と `room.lock`） | `write_room` が `waiting` を前より小さい値にしたとき、`consume_room`・`write_room` がファイルを消したとき、`admitted` が許可を通した後の稼働中の数の空きが `waiting` の和より小さくなったときだけ書き換える。どれも `admit_lock` の中で書く。ファイルは、最初に空きの要求を書くとき（`write_room`）か、最初に印の値を読むとき（`park_lane`）に、`room_fence` が作る。`waiting` が同じか増える上書き（年齢の `at` を新しくするための毎回の上書きを含む）と、稼働中の空きが `waiting` の和以上に残る許可では書き換えない。不足は解消しないので、止める判断を失効させないためである | 計画の印と同じ。値が違えば `changed` |
| 数えたときに動いていたラッパーの名前（`--running <名前>`。1 本につき 1 つ付け、止める対象自身は除く。数えに使った一覧の抜き出し `order` の `seen` から作る） | — | ハブが一覧（`hub.listing`。`ndf relay ls` と同じ数え方）を読み直し、付けた名前のうち 1 つでも動いていなければ `changed`。ほかのレーンの終了で空きができた場合を見つける。総数で比べないのは、1 本が終わった間に中止用などの別のラッパーが 1 本増えると、総数が同じになって空きを見落とすためである。増えたラッパーは不足を減らさないので、照合では無視する。同じ名前で起動し直したラッパーは同じ 1 本に数えるので、動いているとみなす |

`park_lane` は、上の「分岐の条件と結果」の `park_lane` の行のとおり、記録を書く → 印を読む → 記録と条件 1〜4 を読み直す → 停止を頼む の順に進む。印を読む前に、自分の計画を `machine.index_plan` でマシンの計画の索引に書く（同じ中身なら書かない）。ハブは計画の印の場所をこの索引から決めるので、耐久ワークフローを起動し直してまだ 1 本も起動を許可していない計画でも、停止が `changed` で見送られ続けないようにするためである。`ndf relay stop <名前> --pid <pid> --idle --fence plan:<計画の ID>=<値>`（`room` が真なら `--fence room=<値>` と、数えたラッパーごとの `--running <名前>` も）を、1 回の停止につき 1 回だけ起動する。`replaced`・`busy`・`changed` は `waiting`、止められない・`wait_timeout` は失敗として返す。打ち直しは次の読み直しで手順の初めから行う。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `park_lane` と、同じ計画の書き込み（行の記録・回答・質問・予約・リリースの結果・リクエストの終了） | 記録の有効性と止める条件 1〜4 | 書き込みは印を共有で取り、書く前に印を変える。止める手は占有を試して印を読む。ハブは占有を試して値を比べ、同じときだけ tmux を止める | 印が変われば次の読み直しで判定し直す。止めた後の打ち直しは「動いていない」で成功する |
| 2 つの計画が同じ不足を数える・空きの要求の更新・ほかのレーンの終了 | マシンの数と空きの要求のファイル | `admit_lock` の中で数えて記録を書き、空きの要求の印と動いているラッパーの名前を読んで放す。本数が減る更新は印を変え、数えたラッパーが終わればハブが名前の照合で見つける | 後の計画は先の記録を見込みとして引く |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `targets` | `waits.standby_of`・`waits.plain_question_open`・`liveness.quiet` | 各ファイルを読んだ | 使う |
| `park_lane` | `launch.stop`・`run_leave._reserve`（排他の中の読み直し） | `plan/run_leave.py` を読んだ | 停止は `launch.stop` を使う。書き方は `_reserve` と同じ形 |
| `plan_write`・`fence_of`・`drop_fence` | `lane.lock_plan`・`store.transaction`・`durable.open_lock_file`・`machine.index_plan`（一時ファイルからの改名） | `progress/lane/__init__.py`・`progress/store.py`・`core/durable_locks.py` を読んだ | `lock_plan` はトランザクションの中で取るので、トランザクションの外で待つ排他には使えない。ファイルの開き方は `open_lock_file`、書き方は `index_plan` にならう |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `targets` | 失効・不明のレーンを、待ちの種類によらず返す。キャッシュが有効なフェーズの待ちだけのレーンは返さない | 要求があるときだけ使い回せるレーンを、`kind` の順と `moved` の古い順で足す。承認ゲートの質問とフェーズの待ちを両方持つレーンは `gate` として並ぶ | 条件を 1 つずつ崩すと含めない（承認ゲートでない質問・応答中・`background` が 1 と null・リクエストの登録前） |
| `park_lane` | 記録を書いてから停止を打つ | 記録済みなら書かずに停止だけを打つ。不足が 2 本から 1 本に減ったとき、記録済みの候補 2 本のうち並びの先頭の 1 本だけが止まる | `busy`・`replaced`・`changed` は失敗に数えない。足りない本数が 0 なら書かない。2 計画で合わせて 1 本。記録の後に回答・新しい質問・行の進みが書かれていれば、初回も再実行も止めない。印を読んだ後・停止を頼む前に回答が書かれると、`--fence` の値が古く `changed` になる。空きを作る停止で、数えた後・停止の前に別の計画の待機レーンが同じラッパーで作業を再開して稼働中の最後の枠を使うと、空きの要求の印が変わり `changed` になる。`launch.stop` に渡した `Guard.running` は、`order` の `seen` で動いていた名前から止める対象を除いたものと同じになる。数えた後・停止の前に、数えたラッパーの 1 本が終わって中止用のラッパーが 1 本増えると、総数が同じでも `changed` になり、会話は残る。稼働中の数に空きが無い間は、空きの要求があっても記録を書かず、記録済みのレーンも止めない。停止を頼む間はどの排他も持たない。計画が索引に無い状態から止めても、索引を書いてから頼むので `changed` にならない。tmux を止められなければ失敗を返し、`ndf relay stop` を打ち直さない。1 回の停止で `ndf relay stop` の起動は 1 回 |
| `plan_write` | トランザクションを始める前に印の値が変わる | 書き込み同士は待ち合わない。印を変えた後にトランザクションが例外で抜けても印は変わったまま（停止を見送るだけで安全） | 印を書き換えられなければトランザクションを始めない。印を占有で持つ間、同じ計画の書き込みは放されるまで待ち、`deadline` があれば残り時間で締め切り切れになる。`wait` が偽なら待たずに `FenceBusy`。別の計画の書き込みと `record_touches` は待たない |
| `fence_of` | 書いた値を読める | ファイルが無ければ作って値を返す。書き込みが共有を持つ間は None | 壊れたファイルは新しい値で書き直す（停止を見送る側へ倒れる） |
| `drop_fence` | 値とロックのファイルが消え、残った停止要求はハブで `changed` になる | 消した後の書き込みは新しいファイルを作る。ロックのファイルを開いた後に消されていれば開き直す | 書き込みが共有を持つ間は消さない |

## 空きを待つ起動の本数（`plan/run_room`）

満たす決定: 決定 4、受け入れ条件 1・2

分け方の理由: 待つ側の数え方（このセクション）と、止める側の選び方（`run_park`）は、同じ計画でも別の計画でも働くので分ける。ファイルの読み書きは `lane/machine` が持つ。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `waiting_starts` | `plan/run_room.py` | 新設 | `(starting: Sequence[str], plans, listed: Mapping, limit: int) -> int` | 起動したいラッパー `starting` のうち、`machine-total` だけで待つ本数（稼働中の数の空きを超えない） |
| `short_of_seat` | `plan/run_room.py` | 新設 | `(acts: Sequence[Seek], plans, listed: Optional[Mapping], limit: int) -> frozenset[str]` | 待機を出る手と回復の手のうち、今の空きでは許可を通らないもののラッパーの名前を返す純粋な関数。手を打つ順に、残りの空きへ 1 本ずつ割り当て、足りなくなった手を返す。数え方と上限は `machine.count`・`machine.over_cap` と同じものを使う。一覧が None なら空 |
| `publish` | `plan/run_room.py` | 新設 | `(spec: dict, waiting: int) -> None` | `admit_lock` の中でこの計画の空きの要求を書き換える。本数が前と同じなら `write_room` は `at` だけを書き換え、空きの要求の印を変えない |

`waiting_starts` の引数 `starting`（起動したいラッパーの名前の並び）は、行を始めるレーン（`wakeable`）・すべての待ちが解けた止めたレーン（記録が有効なレーンと `dormant` のレーンのうち `machine.stopped_seats` に載るもの。`leave_targets` の `stopped` が真の項目）・回復の対象の 3 つである。待ちが解けた `dormant` のレーンも claude を 1 本増やすので、`machine-total` だけで待てば別の計画へ空きを求める。`observe` の耐久ステップがスナップショットを作った後に呼ぶ。

`short_of_seat` の引数 `Seek(wrapper, running, total)` は、手ごとに必要な枠を表す。`running` は稼働中の数の枠、`total` は残りうる数の枠を取るかである。予約を引き継いだ手（`reserved`）は既に枠を持つので、どちらも偽にする。ラッパーが動いている待機を出る手は `running` だけ、止めたレーンの起動し直しと回復の手は両方が真である。結果は `Leave.short`・`Recover.short` に載せ、判断が手の順番を決めるのに使う（「耐久ワークフローの判断と観測」の `_candidates`）。

耐久ワークフローの終わり（`_indexed_until_done`）は `publish(spec, 0)` を呼ぶ。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `waiting_starts` | `status_view.machine_waits`（レーンごとの待ちの理由） | `plan/status_view.py` を読んだ | 同じ `machine.count` と `machine.over_cap` を使う。`machine_waits` は表示の形で返すので呼ばない |
| `publish` | `machine.write_room`・`machine.admit_lock` | この文書の上のセクション | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `waiting_starts` | 残りうる数だけで待つ起動を数える。待ちが解けた `dormant` のレーンの起動し直しも数え、残りうる数が上限いっぱいなら `publish` が空きの要求を書き、別の計画のキャッシュが有効な待機レーンが止める見込みに選ばれる | 稼働中の空きが 1 で待つ起動が 3 なら 1 | `machine-lanes` で待つ起動は数えない。一覧が無ければ 0 |
| `short_of_seat` | 空きが 1 本で止めたレーンの起動し直しが 2 本なら、後の 1 本だけを返す | 予約を引き継いだ手は、空きが 0 でも返さない。ラッパーが動いている手は、稼働中の数に空きがあれば、残りうる数が上限いっぱいでも返さない | 一覧が None なら空 |
| `publish` | 本数を書き、0 で消す | 同じ本数を続けて書いても空きの要求の印は変わらない | 排他を取れなければ書かずに戻る |

## 受領の直後に落ちたレーンの回復（`plan/run_recover`）

満たす決定: 決定 9、受け入れ条件 3 の表の D

分け方の理由: 回復は予約（`standby_left`）を作らず、回数を計画の事象で数える。待機を出る手とは順序も受領も違うので、別の手（`Recover`）と別のモジュールにする。回復の状態の読み取りは数え方と共有するので `waits.recovery_of` にある。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `targets` | `plan/run_recover.py` | 新設 | `(view, rows, listing: Optional[Mapping], wrapper_of, limit: int) -> tuple[list[dict], list[dict]]` | ラッパーが動いていない回復中のレーンを、起動できるもの（`recovers`）と打ち切ったもの（`abandoned`。知らせの文と根拠を持つ）に分ける |
| `resume_lane` | `plan/run_recover.py` | 新設 | `(spec: dict, lane: str, row: str, order: dict) -> dict` | 起動の許可 → アカウントの確認 → `resume_retried` → 起動の順に打つ耐久ステップ |

- `resume_lane`
  - 事前条件: `order["round"]` は、再開の指示のときは打ち切った区切り + 1、ほかは今の区切り。`order["instruction"]` は、再開の指示のときはその識別、ほかは None
  - 事後条件: `resume_retried` があれば、起動を 1 回打ったか打とうとした
  - 副作用: `ndf relay account show`、計画への追記、`ndf relay spawn --replace --seated --if-absent`

`recovers` の項目は `{lane, row, sid, origin, round, attempts, previous_end, instruction}` である。`abandoned` の項目は `{lane, row, sid, key, round, detail, facts}` である。`facts` は、起点のリクエストと回答・起動の回数・各試行の終わり方（2 回目以降の `previous_end` と今の一覧の `reason`。無ければ「読めない」）・続けるための 2 つのコマンド（`ndf lanes start --resume <計画>`、`ndf lanes stop <計画> --now --reason <理由>`）を持つ。

`resume_lane` の `go`（`machine.admitted(..., starts=True)` の中）は、次の順に進む。

1. `launch.account_ok()`
2. 計画の排他の中で `recovery_of` を読み直す。起点が同じで、次のどちらかに当たるときだけ `resume_retried` を書く。回数の上限は、どちらも `order["round"]` の区切りの試行の数に当てる
   - 今の区切りを続ける: `order["round"]` が `recovery_of` の区切りと同じで、その区切りの回数が上限未満
   - 再開の指示で新しい区切りを始める（`order["instruction"]` がある）: `recovery_of` の区切りが打ち切り済み（回数が上限）で、`order["round"]` がその区切り + 1 で、同じ指示の `resume_retried` がまだ無い。新しい区切りの試行は 0 回なので、旧い区切りの回数が上限でも書く。再開の指示から作った手を耐久ステップでやり直すとき、新しい区切りの記録が既にあることがある。そのときは `recovery_of` の区切りが `order["round"]` と同じになるので、上の「今の区切りを続ける」に当たり、新しい区切りの回数の上限内で書く
3. 起動する

入力は、`deliver.recovery_line` の文に `launch.with_goal` で `/goal` の行を付けたものである。起点がフェーズの待ちだけを覆う予約なら、`launch.goal_prompt` の入力を使う。登録簿にシートが無い（`no_seat`）ときは、数えた `held`・`standby` のまま `run_seat.continue_launch` が打ち直す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `targets` | 一覧を読めない | `ndf relay ls` の失敗 | `listing` が None | 両方とも空（起こさず、打ち切りも知らせない） | 無し | 次の読み直し |
| `resume_lane` | 上限に当たる・排他を取れない | 空きが無い | `admitted` の `waiting` | 回数を使わずに待つ | `ndf lanes status` の起動の待ち | 次の読み直し |
| `resume_lane` | アカウントが使えない | 利用上限・認証 | `account_ok` が偽 | `{"ok": False, "waiting": {"reason": "account"}}`。回数を使わない | 無し | 使えるようになった読み直しで起動する |
| `resume_lane` | 起点が変わった・回復が終わった | 手で起動して先へ進んだ | 計画の排他の中の読み直し | 書かず、起動しない（`waiting` の `stale`） | 無し | — |
| `resume_lane` | 起動が失敗する | リレーハブの失敗 | `launch.replace` の `ok` が偽 | 呼び出し元へ返す。試行は 1 回使う | 打ち切れば `lane_stalled` | 次の読み直しが回数の残りで打つ |
| `resume_lane` | `resume_retried` の後・起動の前で落ちる | プロセスの中断 | 耐久ステップの再実行 | もう 1 件書いて起動する（試行を 1 回多く使う） | 無し | `--if-absent` により、動いていれば置き換えない |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `resume_lane` と利用者の手動の再起動 | 同じ名前のラッパー | リレーハブが要求を 1 本ずつ処理し、`--if-absent` で動いているものを止めない | 回数は計画の事象から読むので、耐久ワークフローを起動し直しても戻らない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `targets` | `waits.recovery_of`・`liveness.wrapper_running` | この文書の上のセクション | 使う |
| `resume_lane` | `machine.admitted`・`launch.account_ok`・`run_seat.continue_launch`・`run_seat.seat_of`・`launch.goal_prompt` | `plan/run.py`・`plan/run_seat.py`・`lane/launch.py` を読んだ | すべて使う。足すのは順序と事象の追記だけ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `targets` | 受領の直後に落ちたレーンを `recovers` に返す | 回数が上限なら `abandoned` に移り、根拠がそろう | 動いているレーン・`row_entered` の後・行が終わったレーンは返さない。一覧が None なら空 |
| `resume_lane` | 許可 → アカウント → 事象 → 起動の順で打ち、入力に起点の回答が載り `--act` が無い | 上限の待ちを上限の回数より多く繰り返しても事象が増えず、`account_ok` を呼ばない | アカウントが使えなければ事象を書かない。起点が変わっていれば起動しない。打ち切った区切りへの再開の指示では、旧い区切りの回数が上限でも新しい区切りの 1 回目を書いて起動する。同じ指示の記録が既にあれば新しい区切りを作らない |

## 耐久ワークフローの判断と観測（`run`・`run_decide`・`run_snapshot`・`run_acts`・`recovery_decide`）

満たす決定: 決定 3・4・7・9、受け入れ条件 1・2・6、I4

分け方の理由: 判断はスナップショットだけを読む形を保つ。止める対象と回復の対象は観測が作ってスナップショットに載せ、判断は手の形にして並べるだけにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `with_stopped` | `plan/run_snapshot.py` | 新設 | `(snap: dict, parks: Sequence[dict], recovers: Sequence[dict], abandoned: Sequence[dict]) -> dict` | スナップショットに 3 つの欄を載せる（前のバージョンのスナップショットは空で読む） |
| `Launch.key` | `plan/run_acts.py` | 変更 | 変えない | `park` があれば `park:<レーン>/<行>:<progress>` |
| `Recover.key` | `plan/run_acts.py` | 新設 | `@property -> str` | `resume:<スプリントの ID>:<区切り>` |
| `snapshot_of` | `plan/run.py` | 変更 | 変えない | `run_park.targets`・`run_recover.targets` の結果を載せ、回復中のレーンを `lost` と停滞の候補から除く。`machine.stopped_seats` に載る `dormant` のレーン（`lanes_of` が分類し、有効な記録が無い SQLite の計画のレーン）も `lost` から除く（`/goal` の入れ直しを作らない。決定 9）。条件を自分で組み直さない。待ちが解ければ、そのレーンは待機を出る手の対象になる |
| `_judge` | `plan/run.py` | 変更 | 引数に `parked: Collection[str]` を足す | 有効な記録のレーンを `judge_lanes` に伝える |
| `launch_lane` | `plan/run.py` | 変更 | 変えない | `halt` で `park` があれば `run_park.park_lane` を打つ |
| `_perform` | `plan/run.py` | 変更 | 変えない | `Recover` を `run_recover.resume_lane` の耐久ステップへ渡す |
| `_indexed_until_done` | `plan/run.py` | 変更 | `(spec: dict)`（`plan_id` から変える） | 終わるときに空きの要求も消す |
| `_launches` | `plan/run_decide.py` | 変更 | 変えない | スナップショットの `parks` を `Launch(halt=True, park=...)` にして止める手の列に足す |
| `_candidates` | `plan/run_decide.py` | 変更 | `-> list[Launch | Leave | Recover]` | 並びを次の順にする。(1) 今の空きで打てる待機を出る手と回復の手（`short` が偽。予約を引き継いだ受領の照合を含む） (2) 止める手 (3) 空きを待つ待機を出る手と回復の手（`short` が真） (4) ほか。手は 1 つずつ打って結果を待つので、止める手を一律に先に並べると、停止と関係の無い再開と照合が、停止 1 件ごとにその応答を待つ。止めてできる空きが必要な手だけを、止める手の後に並べる |
| `_recoveries` | `plan/recovery_decide.py` | 変更 | `-> list[Launch | Recover]` | 打ち切ったレーンへの再開の指示は、区切りを 1 つ進めた `Recover` にする。有効な記録のレーンには手を作らない |
| `_after_launch` | `plan/run_decide.py` | 変更 | 引数の型に `Recover` を足す | `Recover` は成功も失敗も `launched`・`attempts` に入れず、`history` に残す（回数は計画の事象が数える）。`Recover.instruction` があり、結果が `waiting` でなければ（`resume_retried` を書いた後なら）、成功でも失敗でもその再開の指示を `handled` に入れる |
| `_notice_stalls` | `plan/run_decide.py` | 変更 | 変えない | スナップショットの `abandoned` を、根拠を載せた `lane_stalled` の知らせにする |
| `_withdrawable` | `plan/run_decide.py` | 変更 | 変えない | `abandoned` に残るレーンの知らせは閉じない |

打ち切ったレーンへの 1 回の再開の指示は、区切りを 1 つだけ進める。そのために、区切りを進める `Recover` と指示の消費を次のように結び付ける。

- `_recoveries` は、打ち切ったレーンへの再開の指示から `Recover` を作るとき、`instruction` に指示の識別を載せる。識別は既存の `run_acts.instruction_token(<スプリントの ID>, <番号>)` の文字列（`<スプリントの ID>:<番号>`）である。番号はレーンの記録の `row_recovery_requested` の `seq`（`row.recovery_seq`）である。事象の番号はステートマシンごとに採番される（`store._write_draft`）ので、番号だけではレーンをまたいで同じ値になりうる
- `resume_lane` は、その識別を `resume_retried` の中身の `instruction` に書く。回数の上限内の回復（区切りを進めない `Recover`）は null を書く
- `_recoveries` は、同じレーン・同じ行・同じ起点（`origin`）の `resume_retried` を見る。中身の `instruction` が同じ識別のものがあれば、その指示を処理済みとみなして `Recover` を作らない。ほかのレーンや別の起点の記録とは照合しないので、複数の打ち切ったレーンへの再開の指示が互いに打ち消し合わない。耐久ステップをやり直した場合や、耐久ワークフローを起動し直して `handled` が空になった場合も、計画の事象から同じ判定になる

`Recover` の成功を `launched` に入れないのは、起動の確認（`ndf relay spawn`）がラッパーの立ち上がりまで待つためである。次の読み直しで動いていなければ落ちたと読めるので、起動の期限（`Policy.up`）を待つ必要が無い。

あわせて次を変える。`LANES_REVISION` を 4 にする。`NOTICE_REASONS[HALT_FAILED]` を「レーン {} のラッパーを止められない」にする（終わったレーンと待機レーンのどちらにも読める形）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `launch_lane` | `park` の手が `waiting` を返す | `busy`・`replaced`・`stale`・不足が無い | `_after_launch` | 失敗に数えない | 無し | 次の読み直し |
| `_after_launch` | 止める手が回数を使い切る | 停止が失敗し続ける | `_fail`（今の `halting`） | `halt_failed` で知らせ、打ち直さない | 知らせ | 人が手で止めて閉じる |

### 分岐の条件と結果

有効な記録のレーンに打つ手である（I4）。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_launches` | 待ちが残る・ラッパーが動いている・止める条件がそろう | 止める手 |
| `_launches` | 待ちが残る・ラッパーが動いていない | 手を作らない（`lost` に載せない） |
| `_launches` | 有効な記録が無く、SQLite の計画で、フェーズの待ちだけが残り、ラッパーが動いていない | 手を作らない（`snapshot_of` が `lost` に載せない）。待ちが解けた読み直しで待機を出る手になる |
| `_launches` | すべて解けた | 待機を出る手だけ（回答の後の起動・待ちの解けた起動・返送を作らない） |
| `_recoveries` | 再開の指示があり、有効な記録がある | 分類が `done` なので手を作らない |
| `_recoveries` | 再開の指示があり、回復中か打ち切り | `Recover`（打ち切りなら区切り + 1） |
| `_launches` | 計画が中止 | これまでどおり中止の起動 |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Launch.park` | 欄（`run_park.targets` の項目の辞書。`halt` が真の手だけが持つ） | `plan/run_acts.py` | None |
| `Leave.parked`・`Leave.stopped`・`Leave.pid`・`Leave.handover`・`Leave.rested`・`Leave.short` | 欄（有効な記録がある・記録が有効なレーンか `dormant` のレーンで、ラッパーが動いていないと読めた・ラッパーの pid（記録があれば記録の値、無ければ経路を選んだ読み直しの一覧の値）・受け渡しの回答の番号・静かなラッパーが最後に応答を終えた起動の ID・今の空きでは許可を通らない） | `plan/run_acts.py` | 偽・偽・None・`()`・None・偽 |
| `Recover(lane, row, sprint, origin, round, previous_end, instruction, short)` | 手の型。`short` は `Leave.short` と同じ。`instruction` は区切りを進めるもとになった再開の指示の識別（`instruction_token` の文字列） | `plan/run_acts.py` | `instruction` は None |
| `Snapshot.parks`・`Snapshot.recovers`・`Snapshot.abandoned` | 欄 | `plan/run_snapshot.py` | 空のリスト |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `with_stopped` | `with_standby`・`with_halts` | `plan/run_snapshot.py` を読んだ | 同じ形で足す。欄の意味が違うので既存の欄には混ぜない |
| `Recover.key` | `Launch.key`・`_goal_key` | `plan/run_acts.py` を読んだ | 回数の数え方が違うので別の接頭辞にする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `with_stopped` | 3 つの欄が載る | 欄の無いスナップショットは空 | — |
| `Launch.key` | 同じ記録では同じキー | 行が進むと別のキー | — |
| `Recover.key` | 区切りごとに違う | — | — |
| `snapshot_of` | 止める対象と回復の対象が載る | レーンが 1 本で、ほかに一覧を読む理由が無くても、予約の受領の前なら一覧を読み同じ予約を打つ（受け入れ条件 6）。SQLite の計画で `row_held` の後に落ち、フェーズの待ちだけが残るレーンは `lost` に載らず、待ちが解けた読み直しで待機を出る手が 1 回だけ作られる（`/goal` の入れ直しと止める手は作られない）。PostgreSQL の計画と、承認の待ちが残るレーンは `lost` に載る | 一覧を読めなければ止める手も回復も無い。一覧を読めなければフェーズの待ちだけのレーンも今のとおり扱う |
| `_judge` | 有効な記録のレーンは停滞にならない | — | — |
| `_indexed_until_done` | 終わりで空きの要求が消える | 例外で終わっても消える | — |
| `_launches` | 止めたレーンに `/goal` の入れ直しを作らない | 中止は作る | — |
| `_candidates` | 待ちがすべて解けたレーンは、止める手を作らず、待機を出る手だけを作る。別のレーンに止める手があり、待機を出る手が空きを待つ（`short` が真）なら、止める手を先に並べる | 止める手が 1 件あっても、空きの足りている再開・予約を引き継いだ受領の照合・空きの足りている回復の手は、止める手より前に並ぶ。止める手の結果を返さない試験用の差し替えでも、その前にこれらの手が打たれている | 一覧を読めなければ止める手も `short` の手も無く、並びは今と同じ |
| `_recoveries` | 打ち切りへの指示は区切り + 1 | 止めたレーンへの指示は手にならない | 同じレーン・行・起点に同じ指示の識別を持つ `resume_retried` があれば、`handled` が空でも手にならない。別のレーンの記録が同じ事象の番号を持っていても手になる |
| `_after_launch` | `busy` は回数に入らない | `Recover` の失敗は `failed` に入らない | 指示から作った `Recover` は成功でも失敗でも指示を `handled` に入れ、`waiting` なら入れない |
| `_notice_stalls` | 打ち切りを 1 回だけ知らせる | 区切りが進めばまた知らせる | — |
| `_withdrawable` | 打ち切りが続く間は閉じない | 再開の指示の後は閉じる | — |

## 起動し直し（`run_leave`・`deliver`・`lane/launch`）

満たす決定: 決定 4・5・6、受け入れ条件 2・3・5・8、I5・I6

分け方の理由: 止めたレーンも、#5151 が作った待機を出る流れをそのまま通る。予約 `standby_left` を書いてから起動し、conductor が `ndf lanes row resumed --act` で受領を書く流れである。違いは `Leave` の 4 つの値（止めたレーンか・動いていないか・記録の pid・受け渡しの回答）で表し、手の中の分岐にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `leave_targets` | `plan/run_leave.py` | 変更（`run._leave_targets` から移す） | `(view, rows, found) -> tuple[list[dict], list[str], list[tuple[str, str, str]]]` | 止めたレーンは続きの起動に固定し、`lost` に載せない。記録があり `_returnable` が真のレーンは、記録の無いレーンと同じ規則で経路を選ぶ（下の「同じ会話へ続きの 1 行を返す」）。止めている途中は条件 4・6 がそろうときだけ対象にし、そろわなければ `waiting` に載せる。`stopped` は `machine.stopped_seats` に載るかで決める（記録が有効なレーンと `dormant` のレーンで同じ）。`dormant` のレーンは、待ちが解けた読み直しで `stopped` が真の項目になり、残りうる数の上限も判定させる（決定 9） |
| `_standby_item` | `plan/run_leave.py` | 変更（移動） | 変えない | 項目に `parked`・`stopped`・`pid`・`handover`・`rested` を足す。`rested` は、同じ読み直しの一覧でラッパーが動いていて静かなら、応答を終えた起動の ID（一覧の `replied_launch`）、ほかは None である。`short` は「空きを待つ起動の本数」の `short_of_seat` の結果で決める。`pid` は記録があれば記録の値、記録が無くラッパーが動いていれば同じ読み直しの一覧の値 |
| `_returnable` | `plan/run_leave.py` | 新設 | `(view: PlanView, park: ParkMark, seen: Optional[Mapping]) -> bool` | 記録のあるレーンを同じ会話へ返せるか。`seen`（同じ読み直しの一覧のそのラッパーの行）でラッパーが動き、pid が記録の `child` の pid と同じで、`reusable` が真で、記録の `covers` のリクエストに回答も結果も無く閉じたものが無いとき真（設計書の決定 10 の「記録のあるレーンを同じ会話へ返す条件」） |
| `_covered_requests` | `plan/run_leave.py` | 変更（移動） | 変えない | 有効な記録が覆うリクエストも返す。`_returnable` が偽のレーンでは返送の対象にしない |
| `_reserve` | `plan/run_leave.py` | 変更 | 変えない | ラッパーの pid を `standby_of` に渡し、`handover` を予約に載せる |
| `leave_standby` | `plan/run_leave.py` | 変更 | 変えない | 起動の許可を `starts=act.stopped` で通す（I5）。`stopped` は、記録が有効なレーンか `dormant` のレーンで、一覧で動いていないと読めたときだけ真になる |
| `_launch_input` | `plan/run_leave.py` | 変更 | 変えない | `handover` の番号を `@<番号>` として受領の引数に足す |
| `_launch_leave` | `plan/run_leave.py` | 変更 | 変えない | 止めたレーン（記録の有無によらず、`stopped` が真の項目。`dormant` のレーンを含む）は入力の先頭に `/goal` の行を付ける。止めている途中と、同じ会話へ返す経路（`continue`・記録のあるレーンの `deliver`）から落ちてきた続きの起動と、`reusable` が偽なので `continue` を選ばなかった続きの起動は、`Guard(act.pid, idle=True)` を付ける。`replaced`・`busy` は予約を戻す |
| `_resume_line` | `plan/deliver.py` | 変更 | `(requests, row, loop, takeover, act, extra: Sequence[str] = ())` | 回答も結果も無く閉じたリクエストを「取り下げられた質問」の欄にキーだけ載せる。受領の引数は全部のキーと `extra` |
| `leave_line` | `plan/deliver.py` | 変更 | 末尾に `extra: Sequence[str] = ()` を足す | `extra` を `_resume_line` へ渡す |
| `recovery_line` | `plan/deliver.py` | 新設 | `(requests, row: LaneRow, loop: Optional[str], takeover: bool) -> str` | 起点の回答と、反映済みなら書き直さずに進む指示と、`ndf progress next`（開発ループは `ndf loop get`）を 1 行にする |
| `stop` | `lane/launch.py` | 変更 | `(repo, plan, lane, run=None, guard: Optional[Guard] = None) -> dict` | `guard` があれば `--pid`・`--idle` を付け、`fences` の印ごとに `--fence <印の名前>=<値>` を、`running` の名前ごとに `--running <名前>` を付ける |
| `replace` | `lane/launch.py` | 変更 | 変えない（`Seat.guard` を足す） | 同上 |
| `read_spawn` | `lane/launch.py` | 変更 | 変えない | 断り `replaced`・`busy`・`changed` を `{"ok": False, "refused": 語}` にする |

`recovery_line` の入力は、回答の反映の仕方を次のように持つ（決定 9）。設計承認の回答は、オーガナイザーが `ndf lanes answer` で冪等のキー `lanes:<リクエストのキー>` を使って書き済みである。この設計では、`take_reply` の冪等のキーも `lanes:<計画のリクエストのキー>` に変える（下の「リリースの結果の記録」の `take_reply` の行）。そのため、リリースの結果も `ndf progress next` が 1 回だけ書く。どちらも、conductor が `ndf progress next` を打てば反映済みかが判定されるので、入力に回答を書くコマンドを別に並べない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `leave_standby` | 上限に当たる | 空きが無い | `admitted` の `waiting` | 予約を書かずに待つ | `machine-lanes`・`machine-total` | 次の読み直し |
| `_launch_leave` | `replaced`・`busy` | 手で起動し直した・作業を始めた | 結果の `refused` | 予約を戻し、失敗に数えない | 無し | `replaced` は記録が無効になり、止めていない待機レーンとして、#5151 の待機を出る流れの対象に戻る |
| `_launch_leave` | `/goal` の前置きを読めない | 起動先の定義が読めない | `launch.Unsupported` | `final` の失敗（今の回答の後の起動と同じ） | `launch_failed` | 理由を直して知らせを閉じる |
| `_launch_leave` | 起動が回数を使い切る | リレーハブの失敗 | `leave_standby` の末尾 | `standby_returned`（`spent`）。記録は有効のまま | `launch_failed` | 知らせを閉じれば打ち直す |
| `recovery_line` | 起点のリクエストが計画に無い | 壊れた事象 | 同じ関数 | そのキーを飛ばす | 無し | — |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_launch_leave` | 止めたレーンでなく、下の行のどれにも当たらない | 今と同じ（`--if-absent` は `vanished` のとき） |
| `_launch_leave` | 止めた（`stopped`。記録が有効なレーンと `dormant` のレーン） | `/goal` の行を付けた続きの起動。`--if-absent`。フェーズの待ちだけが解けた `dormant` のレーンも、新しい会話が 1 手で終わらないよう `/goal` を付ける |
| `_launch_leave` | 止めている途中 | `/goal` の行を付け、`--pid`・`--idle` の置き換え |
| `_launch_leave` | 記録が無く、`route` が `continue`（続きの 1 行が確定して入らなかった・未確定の試行を取り下げた・引き継いだ予約の判定が `continue`） | `/goal` の行を付けない今の続きの起動に、`--pid <act.pid>`・`--idle` を付けた置き換え |
| `_launch_leave` | 記録が無く、フェーズの待ちかリリースの結果だけを覆い、ラッパーが動いていて `reusable` が偽（`leave_targets` が `launch` を選んだ） | 上の行と同じ置き換え（`/goal` の行を付けず、`--pid <act.pid>`・`--idle` を付ける） |
| `_launch_leave` | 記録があり `_returnable` が真で、同じ会話へ返せなかった | 止めている途中と同じく `/goal` の行を付け、`--pid`・`--idle` の置き換え |
| `_launch_leave` | 結果が `replaced`・`busy` | `standby_returned`（`cause` は同じ語）を書き、`stale` を返す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `recovery_line` | `deliver._what`・`_argv_text`・`launch.takeover_command` | `plan/deliver.py`・`lane/launch.py` を読んだ | 使う。`_resume_line` は受領のコマンドを必ず付けるので別の関数 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `leave_targets` | 止めたレーンは `route` が `launch`、`stopped` が真 | 止めている途中で応答中なら `waiting`。記録があっても `_returnable` が真なら、記録の無いレーンと同じ経路（`continue` か `deliver`）。`dormant` で動いていないレーンは、待ちが解けると `stopped` が真で、残りうる数が上限いっぱいなら `machine-total` で待つ | `lost` に載らない |
| `_standby_item` | 旧いリリースの待ちの `handover` が載る | 質問の ID を持つ回答でも、止めたレーンは返送しない | — |
| `_covered_requests` | 記録のレーンの回答済みリクエストが含まれる | — | — |
| `_reserve` | 閉じたリクエストを覆う予約が書ける | — | pid の違うラッパーがあれば書かない |
| `leave_standby` | 止めたレーンと、一覧で動いていないと読めた `dormant` のレーンは残りうる数の上限で待つ | 止めている途中は稼働中の上限だけ。`dormant` でも一覧が None か動いていれば今のとおり | 同じ回答で 2 回起動しない |
| `_launch_input` | `--answered @<番号>` が付く | 受け渡しの回答が無ければ付かない | — |
| `_launch_leave` | 入力の先頭が `/goal`。記録の無い `dormant` のレーンでも先頭が `/goal` | 起動の失敗は回数で打ち切る。続きの 1 行が `unsupported`・`cache_expired` で返った後の起動は `--pid`・`--idle` を付けて頼む | `busy` で予約が戻り、回数が減らない。続きの 1 行の後の照合で `busy`・`replaced` になれば予約が戻り（`standby_returned`）、失敗に数えない |
| `_returnable` | 動いていて pid が記録と同じで `reusable` が真なら真 | 一覧が None・pid が違う・`reusable` が偽か null なら偽 | 回答も結果も無く閉じたリクエストを覆えば偽 |
| `_resume_line` | 取り下げの欄にキーだけが載る | 回答と取り下げが混じる | 閉じた `returned` は取り下げの欄 |
| `recovery_line` | 回答と結果が載り、`--act` が無い | 開発ループは引き継ぎが先頭 | — |
| `stop` | `guard` で引数が付く。`running` の名前が 2 つなら `--running` が 2 つ付く。組み立てた引数を `relay/cli` の解析器と `_hub` に通すと、要求の `running` に同じ名前が並ぶ | `guard` が無ければ今と同じ。`running` が空なら `--running` を付けない | — |
| `read_spawn` | 3 つの断りを読む | 知らない断りは失敗 | — |

## 同じ会話へ続きの 1 行を返す（`run_leave`・`deliver`・`relay/cli`・`relay/signals_attempts`・`relay/switch_decide`・`relay/wrapper_answer`）

満たす決定: 決定 2・6・10、受け入れ条件 2・11

分け方の理由: 開いた質問への回答の渡し方（#4304）と、#5151 の予約・受領・取り下げを、照合の ID を替えるだけで使う。開いた質問の ID の代わりに予約のキー（`Leave.key`）を ID にすれば、打ち直しと取り下げは今の処理のまま働く。違いは 3 つある。1 つ目は「質問のファイルと照合する」を「質問が開いていない・子が静か」に替えることである。2 つ目は、`--require-cache` のキャッシュの確かめを、今の `_cache_alive` から `conductor_activity` の `reusable` に替えることである（下の「続きの 1 行を入力する手順」）。3 つ目は、続きの 1 行を入力したかを、試行ごとのファイルでなく予約のキーごとの「入力の記録」だけに書くことである（下の「入力の記録」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `leave_targets` | `plan/run_leave.py` | 変更 | 変えない | 記録の無いレーンか、記録があり `_returnable` が真のレーンで、ラッパーが動いていて、覆う待ちに質問の ID を持つリクエストが無い（フェーズの待ち・リリースの結果だけ）なら、同じ読み直しの一覧の `reusable` が偽でない限り `route` を `continue` にする。`reusable` が偽なら失効が分かっているので `launch` にし、`ndf relay answer` を打たない。null なら `continue` のままラッパーに確かめさせる。質問の ID を持つリクエストが 1 件だけなら今の `deliver`。それ以外と、止めたレーンと、`_returnable` が偽の記録のレーンは今の `launch` |
| `_deliver_leave` | `plan/run_leave.py` | 変更 | 変えない | `route` が `continue` なら、試行 ID を作り、計画の排他の中で `standby_tried`（`sending`）を書いてから、`continue_line` の 1 行を `to_wrapper(wrapper, None, line, require_cache=True, key=act.key, attempt=<試行 ID>, pid=act.pid)` で渡す（下の「予約を引き継いだときの照合」の手順）。入れば受領の待ちへ（`answer_delivered` は書かない。受領は `row_resumed --act <予約のキー>`）。確定して入らなければ None（続きの起動へ）。ただし、None を返す前に必ず `_key_held` で、前の試行も含めて予約のキーを照合する。真なら続きの起動へ進まず、予約を残して待つ結果（`waiting` の `in-flight`）を返す。今の試行を取り下げても、前の試行が入力済みか、ラッパーがその要求を処理している途中のことがあるためである。`busy`・`question_open` は確定しない失敗。CLI が要求を書かずに断った（`question_open`・`busy`・`unsupported`）ときは、`standby_tried`（`refused`、`cause` は CLI の原因）を書いてから返す。`pending` は今と同じく取り下げてから |
| `_key_held` | `plan/run_leave.py` | 新設 | `(act: Leave, wrapper: str) -> bool` | 続きの起動へ切り替えてはいけない状態か。次の 3 つのどれかなら真: 予約のキーの続きの 1 行が入力済み（`key_state` が `entered` か `unknown`）、ラッパーがその要求を処理している途中（`key_state` が `sending`）、ラッパーが動いていて予約のキーの要求が残っている。`_deliver_leave`（通常の経路）と `_check_inherited`（引き継いだ予約）の両方が、続きの起動へ進む前に同じこの関数を呼ぶ。例外は `relaunch` だけである。続けた会話が受領を書かずに応答を終えたと確かめた後か、続きの起動を既に打った後なので、入力済みでも進む |
| `_received_keys` | `plan/run_leave.py` | 変更 | 変えない | `continue` の予約では、入力済み（`Probe.key_state`）を受領に数えない。受領は予約のキーを持つ `row_resumed`（`waits.wait_received`）だけで、`answer_delivered`（経路 `reconcile`）も補わない |
| `_check_inherited` | `plan/run_leave.py` | 変更 | 変えない | `continue` の予約では、試行の結果と処理中の要求を予約のキー（`act.key`）で照合する（下の「予約を引き継いだときの照合」）。受領は待ちごとに判定し、全件で `done`、一部で処理中の要求が無ければ `partial`。`continue` の予約の試行の記録（`sending`）は CLI を打つ前に書くので、記録が無ければ `fresh`、あれば最後の記録の種類（`launching`・`refused`・`sending`・`pending`）と試行の正本で判定する。正本も要求も無い試行は、ラッパーが動いていれば `resend`（まだ送っていない）として新しい試行 ID で打ち直し、消えていれば `continue`。最後の記録が `launching` なら `relaunch`。入力済みで受領の無い試行は、続けた会話が応答を終えていれば（`act.rested`）`relaunch`、まだ動いていれば `in-flight`、ラッパーが消えていれば `vanished` にする |
| `_inherited_verdict` | `plan/run_leave.py` | 変更 | 変えない | `relaunch` を受ける。番号が `act.counted` と違えば残りの回数を 1 減らし、残りが 0 以下なら予約を戻し（`spent`）、残りがあれば「続きの起動だけ」（`launch_only`）を真にして返す。`resend` は回数を減らさず、`launch_only` を偽にして返す（続きの 1 行を新しい試行 ID で打つ） |
| `_settled_try` | `plan/run_leave.py` | 変更 | 変えない | `continue` の予約では、予約の後の最後の `standby_tried`（`sending` か `pending`）の試行 ID と予約のキーで試行の正本を読み、下の「予約を引き継いだときの照合」の結果の語の表で分ける（`busy`・`question_open` は `retry`、`cache-expired` とほかの `failed` は `continue`）。続きの 1 行の試行の正本に `entered` は無いので、入力済みかはその前に `key_state` で決める。ほかの予約は今のまま |
| `_in_flight` | `plan/run_leave.py` | 変更 | 変えない | ラッパーの状態の `taking` を比べる ID の集まりに、`continue` の予約では `act.key` を入れる。予約の後に起動した子が生きていても、入力の記録が `unsent` なら（前のラッパーが入力の前に終わり、後継のラッパーが動いている）、その子だけを理由に処理中としない |
| `_pending_try` | `plan/run_leave.py` | 変更 | 変えない | `continue` の予約では、取り下げ（`withdraw_attempt`）を `key=act.key` で打つ |
| `_write_tried` | `plan/run_leave.py` | 変更 | `cause: Optional[str] = None` を足す | `outcome` に `sending`（続きの 1 行の CLI を打つ直前。`attempt` は必須）と `refused`（CLI が要求を書かずに断った。`attempt` と `cause` は必須）を足す。契約 `progress.json` の `standby_tried` の `outcome` の値と、任意の欄 `cause` を足す。畳み込みの `PlanView.standby_tries` には `cause` も残す |
| `continue_line` | `plan/deliver.py` | 新設 | `(view, rows, act: Leave) -> str` | `_launch_input` と同じ指示（受領のコマンド・リリースの結果の項目・次に打つコマンド）を、`/goal` を付けずに 1 行にする。`-` で始めない |
| `to_wrapper` | `plan/deliver.py` | 変更 | `(wrapper, tool_use_id: Optional[str], line, run=None, require_cache=False, key: Optional[str] = None, attempt: Optional[str] = None, pid: Optional[int] = None) -> dict` | `key` があれば `--continue <key> --line <line> --attempt <attempt> --pid <pid>` で打つ（`tool_use_id` は None。`key` のときは `attempt` と `pid` も必須）。`require_cache` が真なら今と同じく `--require-cache` を付ける。`_deliver_leave` は `key` のとき必ず真で呼ぶ。結果の分け方に `busy`・`question_open`（確定しない失敗）を足す |
| `withdraw_attempt` | `plan/deliver.py` | 変更 | `key` を足す | `--continue <key> --withdraw <試行>` で取り下げる。`--attempt` と `--pid` は付けない（下の「`--continue` の 2 つの形」） |
| `_answer` | `relay/cli.py` | 変更 | 引数に `--continue KEY`（`--tool-use-id` と排他）・`--attempt ID`（形は `signals_attempts.valid_attempt` で確かめる）・`--pid <ラッパーのプロセス ID>` を足す。送る形と取り下げる形で必須の引数が違う（下の「`--continue` の 2 つの形」） | ID を `KEY` にして今の処理を通す。試行 ID は CLI の中で作らず、`--attempt` の値を使う。打ち直しの確かめは `key_state` で行い、`entered` なら要求を書かずに成功で返す。`answer_features` に `continue` が無いラッパーへは要求を書かずに `unsupported`。`_answer_outcome` は `failed` の詳細が `BUSY`・`QUESTION_OPEN` なら原因を `busy`・`question_open` にする（ほかの `failed` は今の `not_entered`） |
| `_answer_args_error` | `relay/cli.py` | 新設 | `(args: argparse.Namespace) -> Optional[str]` | 解析の後に、形ごとの必須の引数と付けられない引数を確かめ、違えば断りの文を返す（原因は `invalid`） |
| `_wait_result` | `relay/cli.py` | 変更 | `key: Optional[str] = None` を足す | `key` があれば、見回りごとに先に `key_state` を読み、`entered` なら入力済みとして返す。ほかは今と同じく、自分の試行の結果（`failed`・`cache-expired`）を待つ |
| `write_answer` | `relay/signals_attempts.py` | 変更 | `mode: str = "question"` と `pid: Optional[int] = None` を足す | `continue` では質問のファイルを求めず、質問が開いていれば `question_open` を返して書かない。`STOP_LOCK` の中でラッパーの状態の `pid` を読み、`pid` と違えば `no_question` を返して書かない。同じなら要求に `pid` を載せる |
| `withdraw_answer` | `relay/signals_attempts.py` | 変更 | 変えない | 試行の状態が `taken` で、その ID の続きの 1 行が入力済みなら `settled` を返す。ほかは今と同じ |
| `note_sending` | `relay/signals_attempts.py` | 新設 | `(directory: Path, key: str, sending: Sending) -> None` | 子を止める前に、入力の記録を `sending` で書く。`Sending(attempt, pid, before)` の中身は下の「入力の記録」の表にある。書けなければ `OSError` |
| `note_passing` | `relay/signals_attempts.py` | 新設 | `(directory: Path, key: str) -> None` | 続きの 1 行を付けた子を起動する直前に、入力の記録の状態を `passing` に変える。ほかの項目は変えない。書けなければ `OSError` |
| `note_entered` | `relay/signals_attempts.py` | 新設 | `(directory: Path, key: str) -> None` | 入力の記録の状態を `entered` に変える。ほかの項目は変えない |
| `forget_key` | `relay/signals_attempts.py` | 新設 | `(directory: Path, key: str) -> None` | 入力されないと確定した入力の記録を消す（無くてもよい） |
| `key_state` | `relay/signals_attempts.py` | 新設 | `(directory: Path, key: str) -> Optional[KeyState]` | 入力の記録を読み、状態（`sending`・`entered`・`unsent`・`unknown`）と `before` を返す。記録が無ければ None。決め方は下の「入力の記録」にある。読むだけで、何も書かない |
| `processing` | `relay/signals_attempts.py` | 新設 | `(directory: Path, key: str, attempt: str) -> bool` | ラッパーが要求を取り、結果をまだ決めていないか。試行の状態が `taken` で、`key_state` の結果が None（入力の記録が無い。質問への回答）か `sending` なら真。記録の `state` の値を直接は比べない。`key_state` は、ラッパーが動いている間の `sending` と `passing` をどちらも `sending` と返すので、1 行を子へ渡している途中（`passing`）も真になる。`Probe.taken` とハブの `_guard` が使う。続きの 1 行では `entered` を試行の側に書かないので、`taken` だけで処理中とみなすと、入力の後もずっと処理中と読まれるためである |
| `prune_keys` | `relay/signals_attempts.py` | 新設 | `(state_dir: Path, days: float, now: Optional[float] = None) -> int` | `days` 日より前から更新の無い入力の記録を消し、消した数を返す。ラッパーが動いている保存先の記録は消さない。保存先を調べるのは 1 日 1 回までにする。前回調べた時刻は `<状態の保存先>/relay/answer-keys-pruned` の更新時刻で表し、そこから `PRUNE_INTERVAL`（`relay/signals_attempts.py` に足す定数。86,400 秒）がたっていなければ、保存先を調べずに 0 を返す。たっているかファイルが無ければ、調べる担当を 1 つに決める。`answer-keys-pruned.lock` の排他を待たずに取り（`signals.held` の待ち時間 0）、取れなければ、ほかのセッションが担当するので 0 を返す。取れたら、更新時刻を読み直し、まだ期限を過ぎていれば今に変えて排他を放し、保存先を調べる。読み直して期限の内だったときと、更新時刻を変えられないときは調べない。`<状態の保存先>/relay` が無いか、ロックのファイルを開けないときも、0 を返してセッションの開始を止めない。`_session_start`（`hooks/main.py`）が、今の片付け（`metrics.prune_state`）と同じ日数（`hook.metrics-keep` の 14 日）で呼ぶ |
| `Probe.key_state` | `plan/leave_probe.py`・`relay/leave_probe.py` | 新設 | `(wrapper: str, key: str) -> Optional[KeyState]` | `signals_attempts.key_state` の結果を返す。`progress` は中継を読み込まないので、今の読み口に 1 つ足す。`Probe.taken` は、試行の状態を直接比べる代わりに `processing` を使う |
| `decide` | `relay/switch_decide.py` | 変更 | 変えない | 質問が開いていない見回りでも、`SectionState.answer_line` があり子が生きていれば `answer` の手を返す。置く順は開いた質問の分岐の直後で、上限・認証・引継ぎの判定より前にする（開いた質問への回答と同じ優先度）。今の `decide` は `state.question` が真のときだけ `_question` を呼び、`answer` の手はそこでしか作らないので、この分岐が無いと続きの要求は実行されない。手の種類は今の `answer` のままにし、ラッパーの停止と起動の扱い（`STOP_HELD`・`LAUNCHES`・`_ACTIONS`）を共有する |
| `AnswerSteps._answer_line` | `relay/wrapper_answer.py` | 変更 | 変えない | `continue` の要求は、質問が開いていなければ要求の行を返し（`sec.answer` に要求を置く）、開いていれば `QUESTION_OPEN` の `failed` を書いて None を返す。要求の `pid` が自分のプロセス ID と違えば、`failed` を書いて要求を消し、入力しない。置き換えの前に書かれた要求や、前のラッパーに宛てて遅れて書かれた要求を、後継のラッパーの新しい会話へ入力しないためである。今のコードは、質問が開いていない見回りで読んだ要求を「質問が閉じた」の `failed` にして消すので、`continue` の要求をこの扱いから外す |
| `AnswerSteps`（`continue` の手） | `relay/wrapper_answer.py` | 変更 | — | `_on_answer` が、`sec.answer` が `continue` の要求なら、下の「続きの 1 行を入力する手順」のとおりに進む。`_note_answer` は、入力を確かめたら `note_entered` を呼び、入力の前に子が終わったら `forget_key` の後に試行へ `failed` を書く |

#### `--continue` の 2 つの形

送る形と取り下げる形では、必須の引数が違う。取り下げでは、書かれた要求を予約のキーと試行 ID だけで見つける。渡す相手のラッパーが消えていることもあるので、`--pid` を求めない。

| 形 | 必須 | 任意 | 付けると断る引数 | ラッパーが消えているとき |
| --- | --- | --- | --- | --- |
| 送る: `ndf relay answer <名前> --continue <予約のキー> --line <1 行> --attempt <試行 ID> --pid <プロセス ID>` | `--line`・`--attempt`・`--pid` | `--require-cache`（耐久ワークフローは必ず付ける） | `--tool-use-id`・`--withdraw` | 入力の記録が `entered` なら `ok`。ほかは要求を書かずに `no_question` |
| 取り下げる: `ndf relay answer <名前> --continue <予約のキー> --withdraw <試行 ID>` | `--withdraw` | 無し | `--tool-use-id`・`--line`・`--attempt`・`--pid` | その試行の結果が確定しているか、取られて入力済みなら `settled`。取られただけで入力済みでなければ `taken`。未処理の要求だけが残るときは、取り下げて `withdrawn` |

どちらの形でも、入力済みかの判定は記録から行い、ラッパーが動いているかの確かめより優先する。ラッパーが消えた後でも、入力された要求を「取り下げた」と返さないためである。送る形は、先に `key_state` を読み、`entered` なら `ok` を返す。`entered` でないときだけ、ラッパーが動いているかを確かめる。取り下げる形は、試行の状態と `key_state` だけで結果を決め、ラッパーが動いているかを確かめない。

`--tool-use-id` の形（今の質問への回答）に `--attempt` か `--pid` を付けたときも断る。

#### 入力の記録

続きの 1 行を入力したかは、ラッパーの保存先の `answer-keys/<予約のキーの SHA-256>.json` だけに書く。これを「入力の記録」と呼ぶ。キーからファイルの名前が決まるので、旧い試行や旧い予約が何件残っていても、読む記録は 1 ファイルである。続きの 1 行の試行の正本（`answer-attempts/`）と `answer-result.json` には `entered` を書かない。同じ事実を 2 か所に書くと、書き込みの途中で止まったときに読み口ごとに答えが変わるためである。CLI・ラッパー・耐久ワークフロー・ハブは、どれも `key_state` の結果で入力済みかを決める。試行の正本に残るのは、その試行の事実（`taken`・`withdrawn`・`failed`・`cache-expired`）だけである。

| 項目 | 中身 | 使い道 |
| --- | --- | --- |
| `key`・`attempt` | 予約のキーと試行 ID | 記録の持ち主の確かめ |
| `state` | `sending`（これから入力する。子を止める前に書く）・`passing`（1 行を付けた子を起動する。起動の直前に書く）・`entered`（入力を確かめた） | 入力済みかの判定 |
| `pid` | 書いたラッパーのプロセス ID | 処理している途中か、途中で終わったかの見分け |
| `before` | 子を止める前の起動の ID（`launch.json` の `launch`） | 続けた会話が応答を終えたかの判定 |

途中でラッパーが終わったときは、残った状態で、続きの 1 行が子へ渡った可能性があるかを決める。`sending` のまま残っていれば、1 行を付けた子をまだ起動していないので、入力されていないと確定する。`passing` なら、子を起動した後かもしれないので確定できない。会話の記録を読んで 1 行の発言を探すことはしない。子が 1 行を受け取ってから記録に書くまでに間があり、発言が見つからなくても、入力されていない証拠にならないためである。`key_state` は次のように決める。

| 記録 | そのほかの事実 | 結果 | 意味 |
| --- | --- | --- | --- |
| 無い | — | None | 入力を始めていない |
| `entered` | — | `entered` | 入力した |
| `sending`・`passing` | `pid` のラッパーが今も動いている | `sending` | 処理している途中 |
| `sending` | そのラッパーはもう動いていない | `unsent` | 1 行を付けた子を起動する前に終わった。会話は続きの指示を受け取っていない |
| `passing` | 同上 | `unknown` | 子が 1 行を受け取ったかを確かめられない。送り直すと 2 回実行しうるので、入力済みと同じに扱う |
| 壊れて読めない | — | `unknown` | 同上 |

この文書で「入力済み」は、`key_state` が `entered` か `unknown` であることをいう。

入力の記録は、処理が終わった直後には消さない。遅れて届いた同じ予約の要求を、入力済みと見分けるためである。消すのは SessionStart の片付け（`prune_keys`）で、最後の更新から 14 日を過ぎ、そのラッパーが動いていない記録だけを消す。調べるのは 1 日 1 回までなので、期限の切れた記録は、前回の片付けから 1 日以上たった後の、最初のセッションの開始で消える。CLI が要求を書けるのは、打ってから `relay.lanes-ask` の `answer_seconds`（30 秒）までで、宛て先のラッパーが消えていれば書けない。そのため、消した後に同じ予約の要求が入力されることは無い。14 日より後に止まっていた計画を再開し、記録の無い予約を引き継いだときは、ラッパーが消えているので続きの起動へ進む。

#### 続きの 1 行を入力する手順

ラッパーは 1 から 6 までを、子を止める排他（`STOP_LOCK`）の中で行う。

1. 前に続けた子の結果がまだ決まっていなければ（`sec.answering` がある）、要求を残して次の見回りで確かめ直す
2. 見回りで読んだ要求が、今も同じ試行のまま残り、取り下げられていないかを、今の `_request_kept` で確かめる。消えたか、別の要求に替わったか、取り下げられていれば、子を止めず、入力の記録も試行の結果も書かずに終える。残っている別の要求は、次の見回りで読む。試行の正本を読めなければ、要求を残して次の見回りで確かめ直す
3. `key_state` を読む。入力済みなら、子を止めず、試行に `taken` を書いて要求を消す。CLI は `key_state` を読んで結果を返す
4. 次の 3 つを確かめる。そろわなければ子を止めずに、試行へ結果を書いて要求を消す（結果の語は今の 3 つのまま）
   - 質問が開いていない。開いていれば `failed` と詳細 `QUESTION_OPEN`
   - 子が静かである。`observe.conductor_activity` を 1 回呼んだ結果で、応答が終わり、背景の作業が 0 件で、`replied_launch` が今の起動の ID である。どれかがそろわないか読めなければ `failed` と詳細 `BUSY`。`replied_launch` も見るのは、アカウントの切り替えなどで子が替わった直後は、会話の記録の末尾に前の起動の応答が残り、応答を終えていない新しい子が静かに見えるためである
   - `--require-cache` なら、キャッシュが生きている。上で呼んだ `conductor_activity` の結果の `reusable` が真かで決め、真でなければ `cache-expired`。`reusable` は、静かさの判定に読んだ会話の末尾と同じ文字列を `reusable_cache` へ渡して求めた値である。会話の末尾を読み直す `_cache_alive` は、続きの 1 行では呼ばない
5. 入力の記録を `sending` で書き（`note_sending`）、試行に `taken` を書き、今の回答と同じく起動の記録を外してから（`_clear_launch`）、要求を消す。どれかに失敗すれば（要求を消せない場合も含む）、子を止めず、次のように戻して次の見回りで取り直す
   - 要求を残し、書いた入力の記録を消す
   - 起動の記録（`launch.json`）を、外す前の中身と更新時刻へ書き戻す。外したままだと `replied_launch` が None になり、残した子が静かでも 4 で `BUSY` になるためである。外す前に中身と更新時刻を読んで覚えておく。起動の ID だけを書き戻すと、起床の登録（`rewake`）と claude のバージョンが失われる。更新時刻は、応答の終わりの記録に起動の ID が無いときに `replied_launch` が比べる値なので、一緒に戻す
   - 書き戻しにも失敗したら、覚えた中身と更新時刻を次の見回りまで持ち、4 の前にもう一度書き戻す。書き戻せるまでは 4 へ進まず、要求を残す
6. 子を止める（`_stop_child`）。子の終わりを確かめられなければ（偽が返れば）、会話を続けない。入力の記録を消してから（`forget_key`）、試行に `failed` と詳細 `NOT_STOPPED` を書き、今の回答の経路と同じく `_child_alive` の結果を返して終える
7. 入力の記録を `passing` に変え（`note_passing`）、`claude --resume <ID> <1 行>` で同じ会話を続ける。`passing` を書けなければ子を起動せず、起動できないときと同じに扱う（8）
8. 入力を確かめたら（今の `_note_answer` と同じ条件）、入力の記録を `entered` にする。書けなければ次の見回りで書き直す。入力の前に子が終わったか起動できなければ、入力の記録を消してから（`forget_key`）、試行に `failed` を書く

どこでラッパーが終わっても、引き継いだ側は次のとおりに決められる。5 の前なら、入力の記録も `taken` も無いので、入力されていないと分かる。5 から 8 までの間なら、`key_state` が入力の記録の状態から `unsent`（子を起動する前）・`unknown`（起動した後かもしれない）・`entered` のどれかを返す。`forget_key` の後なら、入力の記録が無く `taken` だけが残り、入力されていないと分かる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_deliver_leave` | `cache_expired`・`not_entered`・`unsupported`・`no_question`（ラッパーが動いていない） | 失効・入力の失敗・旧いラッパー | `to_wrapper` の `settled` | None を返し、同じ予約のまま続きの起動。ラッパーが動いている経路から落ちた起動なので、`_launch_leave` が `Guard(act.pid, idle=True)` を付けた置き換えにする。旧いラッパーの `unsupported` は活動を確かめずに返るので、照合はハブだけが行う | 無し | 続きの起動の回数に従う。照合が `busy`・`replaced` なら予約を戻し（`standby_returned`、`cause` は同じ語）、失敗に数えない。次の読み直しで状態を読み直して予約し直す |
| `_deliver_leave` | `busy`・`question_open` | 会話が動いている・別の質問が開いた | `to_wrapper` の結果 | 確定しない失敗。新しい会話を起動しない | 無し | 次の読み直しで打ち直す。回数が尽きれば予約を戻す（#5151 のまま） |
| `_deliver_leave` | `pending` | 結果の待ち時間を過ぎた | `to_wrapper` の `pending` | 予約のキーで取り下げ、取り下げられれば照合つきの続きの起動、取られていれば予約を残す | 無し | 次の読み直しで `_check_inherited`（下の「予約を引き継いだときの照合」） |
| `_check_inherited` | 予約の後に中断し、続きの 1 行が入力済み | 続きの 1 行を入れた直後に耐久ワークフローが止まった | `key_state` | 受領が無くラッパーが動いていれば `in-flight` で待ち、新しい会話を起動しない | 無し | conductor が `row_resumed --act` を書けば `done` |
| `_check_inherited` | 入力済みで受領が無いまま、続けた会話が応答を終えた（ラッパーは動いている） | conductor が受領のコマンドを打たずに終えた | `act.rested` があり、入力の記録の `before` と違う | `relaunch`。続きの 1 行を打ち直さず、試行を 1 回使って照合つきの続きの起動へ進む | 回数が尽きれば `launch_failed` | 尽きれば予約を戻す。会話が作業を始めていれば照合が `busy` になり、予約を戻して失敗に数えない |
| `_check_inherited` | 入力済みで受領が無いまま、ラッパーが消えた | 続けた会話が受領の前に落ちた | `_unresumed_gone`（ラッパーもハブの要求も無い） | `vanished` で予約を戻す | 無し | 次の読み直しで、ラッパーが動いていないレーンとして続きの起動（`launch`）の予約から始める |
| `_check_inherited` | 続きの 1 行を子へ渡した後、入力の記録を `entered` にする前にラッパーが終わった | ラッパーのプロセスの中断 | `key_state`（入力の記録の `passing` が残る） | `unknown` なので入力済みと同じに扱い、`vanished` で予約を戻す。続きの 1 行は送り直さない | 無し | 次の読み直し |
| `AnswerSteps` | 元の子の終わりを確かめられない | 子が終了の合図に応じない | `_stop_child` が偽 | 会話を続けず、入力の記録を消してから `failed`（`NOT_STOPPED`。CLI の原因は `not_entered`） | 無し | 耐久ワークフローが照合つきの続きの起動へ |
| `AnswerSteps` | `--resume` の子が会話を始める前に終わる | 起動の失敗 | 今の `ENDED_EARLY` | `failed`（`not_entered`） | 無し | 耐久ワークフローが続きの起動へ |

### 予約を引き継いだときの照合

今の `_check_inherited` と `_settled_try` は、開いた質問への返送を前提にしている。試行の結果を引く ID はリクエストの `tool_use_id` で、結果が `entered` なら受領として `answer_delivered` を書く。フェーズの待ちだけの予約にはリクエストが無いので、そのまま流用すると試行の結果を引けない。加えて、続きの 1 行は入力されても conductor が受領を書く前に落ちうるので、入力済みを受領とみなすと待ちが解けたまま誰も起こさない。そのため、`continue` の予約（`act.route` が `continue`）では次のように照合する。返送の予約（`deliver`）と続きの起動の予約（`launch`）は今のままである。

受領は、予約が覆う待ちごとに今の `waits.wait_resumed` で判定する。フェーズの待ちは、予約のキー（`act`）を持つ `row_resumed` があれば受領である。リリースの結果と承認の待ちは、さらにその `row_resumed` の `answered` にリクエストのキーがあるときだけ受領である。1 つの予約がフェーズの待ちとリリースの結果を両方覆う場合、予約のキーを持つ `row_resumed` があっても、`answered` にリリースのキーが無ければ、リリースの結果は受領していない。

試行の結果は、耐久ワークフローが CLI を打つ前に計画へ書いた試行 ID で引く。今の `ndf relay answer` は試行 ID を CLI の中で作り（`uuid`）、耐久ワークフローがそれを計画（`standby_tried` の `pending`）に書くのは CLI が戻った後である。そのため、CLI が戻る前に中断すると、計画に試行 ID が残らない。ラッパーは試行の正本（試行 ID ごとのファイル）を先に書き、照合の ID ごとの最新の結果（`answer-result.json`）を後に書くので、最新の結果だけを読む方法でも、その間にラッパーが終わると、入らないと確定した結果を見落とす。そこで、`continue` の予約では次のように打つ。

1. `_deliver_leave` が試行 ID を作る（`uuid4().hex`）
2. 計画の排他の中で、予約がまだ有効かを確かめ、`standby_tried`（`outcome` は新しい値 `sending`、`attempt` はその試行 ID）を書く。書けなければ CLI を打たない
3. `to_wrapper` で、送る形の `ndf relay answer` を打つ（引数は上の「`--continue` の 2 つの形」の表のとおり）。`--pid` は `act.pid` で、`--require-cache` を必ず付ける。付けないと、キャッシュが失効した会話でもラッパーが子を止めて続けてしまうためである。CLI は渡された試行 ID をそのまま使い、要求にプロセス ID を載せる（どちらも `--continue` と一緒のときだけ受ける）
4. CLI が要求を書かずに断ったとき（質問が開いている `question_open`・ラッパーの排他を取れない `busy`・旧いラッパーの `unsupported`）は、ラッパーが試行の正本を書く機会が無い。そこで耐久ワークフローが、`standby_tried`（新しい値 `refused`、`attempt` は同じ試行 ID、新しい欄 `cause` は CLI の原因）を書く
5. CLI が `pending` で戻ったら、今と同じく `standby_tried`（`pending`）を書いてから取り下げる

同じ予約の続きの 1 行が 2 回入力されないことは、試行 ID でなく予約のキーで、受け取る側のラッパーが保証する。ラッパーは要求を 1 本ずつ、子を止める排他の中で処理する。入力する前に、同じ予約のキーが入力済みかを `key_state` で確かめ、入力済みなら入力しない（「続きの 1 行を入力する手順」の 3）。記録はキーごとに 1 ファイルなので、残っている試行の件数が増えても読み取りは増えない。そのため、引き継いだ側が新しい試行 ID を出した後に、旧い CLI が要求を書き、ラッパーがそれを先に取って入力しても、新しい要求は入力されない。旧い要求と新しい要求のどちらが先に届いても、入力は 1 回である。

旧い CLI の入力と、続きの起動による新しい会話が両方通ることは、次の 3 つで防ぐ。

1. 耐久ワークフローは、続きの起動へ切り替える前に、最新の試行だけでなく予約のキーで確かめる。旧い試行が入力済みであることは、入力の記録の `entered` で分かる。ラッパーが処理している途中であることは、入力の記録の `sending` で分かる。ラッパーがまだ要求を取っていないことは、残っている要求で分かる。この 3 つのどれかに当たれば起動せず、受領を待つ。この照合は `_key_held` で行い、引き継いだ予約だけでなく、`_deliver_leave` が通常の経路で続きの起動へ進む直前にも行う
2. 確かめた後に旧い CLI が要求を書いたときは、リレーハブが見つける。ハブは `STOP_LOCK` の中で、残った要求・取った要求・子の切り替えを確かめ、どれかがあれば `busy` で断る（「照合してから止める」の `_guard`）。予約は戻り、次の読み直しが状態を読み直す
3. 置き換えの後に旧い CLI が要求を書いたときは、`pid` が後継のラッパーと違うので書かれない。置き換えの前に書かれて残った要求も、後継のラッパーが `pid` の違いで捨てる

「まだ送っていない」試行は、今あるラッパーの次の決まりで見分ける。ラッパーは、試行の正本に `taken` を書いてから回答の要求（`answer.json`）を消す（`signals_attempts.write_answer` の説明）。そのため、正本が無く、その試行 ID の要求もラッパーに残っていない試行は、入力されておらず、これから入力されることもない。`sending` を書いた後、CLI が要求を書く前に中断した場合と、CLI が断ったのに `refused` を書く前に中断した場合が、これに当たる。この試行は、ラッパーが動いていれば、新しい試行 ID と新しい `sending` で続きの 1 行を打ち直す。ラッパーが消えていれば受け手がいないので、続きの 1 行は打たずに続きの起動へ進む。CLI がまだ動いていて後から要求を書いても、上のラッパーの確かめにより、2 回は入力されない。CLI が断った場合は、打ち直しでも同じ原因で断られ、そのときに `refused` が書かれる。

試行の回数は、続きの 1 行が入らないと分かった試行 1 件につき 1 回と数える。数える試行は、正本の結果が `failed` で詳細が `BUSY`・`QUESTION_OPEN` の `sending`・`pending` と、`cause` が `busy`・`question_open` の `refused` である。今の `_inherited_verdict` と同じく、その `standby_tried` の事象の番号を `retry` に付け、`act.counted`（そのキーで最後に失敗に数えた試行の番号）と違うときだけ残りの回数を 1 減らす。引き継がずに結果を受けた読み直しでは、失敗に数えた試行の番号を `act.counted` に載せる。そのため、結果を受けた直後に中断して引き継いでも、同じ試行を 2 回数えない。まだ送っていない試行は、何も渡していないので数えない。入力済みのまま会話が応答を終えた試行（下の表 1）も、その試行 1 件を 1 回と数える。続きの起動の試行（`launching`）は、今の続きの起動の予約と同じく 1 件を 1 回と数える（下の表 2 の `launching` の行）。

続きの 1 行の結果の語は、ラッパーが次のように書き、CLI と耐久ワークフローが次のように分ける。今の CLI（`relay/cli._answer_outcome`）は `failed` を詳細によらず `not_entered`（確定して入らない）に直すので、詳細で分ける対応を足す。

| ラッパーが書く結果 | CLI の原因（`cause.kind`） | 耐久ワークフローの扱い |
| --- | --- | --- |
| 入力の記録の `entered`（試行の正本と `answer-result.json` には書かない） | `ok` | 受領を待つ（下の表） |
| 試行の正本と `answer-result.json` の `cache-expired` | `cache_expired` | 確定して入らない。照合つきの続きの起動 |
| `failed`、詳細が `BUSY`（子が応答中か背景の作業がある。`wrapper_answer` に足す定数） | `busy` | 確定しない失敗。試行を 1 回使い、次の読み直しで続きの 1 行を打ち直す。新しい会話を起動しない |
| `failed`、詳細が `QUESTION_OPEN`（質問が開いている。同上） | `question_open` | 同上 |
| `failed`、ほかの詳細（`ENDED_EARLY`・`NOT_TYPED`・`NOT_STOPPED`・`DASHED` など） | `not_entered` | 確定して入らない。照合つきの続きの起動 |

引き継いだ時点の事実ごとの判定は次のとおりである。表 1 の上の行から順に当てはめ、どれにも当たらなければ、予約の後の最後の `standby_tried` の種類で表 2 を引く。

表 1: 受領と処理中

| 引き継いだ時点の事実 | 判定 | 次にすること |
| --- | --- | --- |
| 予約が覆う待ちのすべてを受領した | `done` | 何もしない |
| どの待ちも受領しておらず、続けた会話が受領を書かずに応答を終えた（条件は表の下） | `relaunch`（番号は最後の `standby_tried`） | 続きの 1 行は打ち直さない。番号が `act.counted` と違えば回数を 1 使い、残りがあれば `Guard(act.pid, idle=True)` の置き換えで続きの起動だけを打つ。残りが無ければ予約を戻し（`standby_returned`、`spent`）、`launch_failed` で知らせる |
| 次の 4 つのどれか 1 つに当たる。(a) ハブに要求が残る。(b) ラッパーが動いていて、回答の要求がある。(c) 予約のキーの要求をラッパーが処理している途中である（`taking` が予約のキーで、`processing` が真）。(d) 予約の後に起動した子が生きている。ただし (d) だけは、「応答を終えた」の条件がそろう子と、入力の記録が `unsent` のときを除く | `in-flight` | 次の読み直しで同じ照合をする。新しい会話を起動しない |
| 一部の待ちだけを受領し、上の処理中の要求が無い | `partial` | 受領していない待ちだけを `standby_returned` で戻す（今の `partial` と同じ）。戻した待ちは次の読み直しで待機を出る手の対象になる |

「続けた会話が受領を書かずに応答を終えた」とは、次の 4 つがそろうことをいう。入力しただけの直後や、会話がまだ作業している間は当たらないので、受領を待つ。

1. 予約のキーの続きの 1 行が入力済みである（どの試行で入力したかは問わない）
2. ハブの要求も、ラッパーの回答の要求も、処理している途中の要求も残っていない
3. 同じ読み直しの一覧で、ラッパーが動いていて静かである（`liveness.quiet`。応答が終わり、背景の作業が 0 件）
4. 一覧の、応答を終えた起動の ID（`replied_launch`）があり、入力の記録の `before` と違う。`before` は子を止める前の起動なので、違う ID は、続けた後の子が自分の応答を終えたことを示す。最後の応答の時刻（`moved`）では比べない。`moved` は終わった背景の作業の時刻も含むので、前の子が残した作業の終わりを、続けた会話の応答と取り違えるためである

3 と 4 の値は、観測が `Leave.rested`（静かなら `replied_launch`、ほかは None）に載せて耐久ステップへ渡す。`ndf relay ls` を打ち足さない。一覧を読めなければ None なので、受領を待つ側に倒れる。この判定が無いと、入力の後の子は予約の後に起動した子なので `in-flight` が続き、レーンは予約を持ったまま再開せず、稼働中の枠を使い続ける。

表 2: 予約の後の最後の `standby_tried` ごとの判定（上の行から順に当てはめる）

| 最後の `standby_tried` | そのほかの事実 | 判定 | 次にすること |
| --- | --- | --- | --- |
| 無い | — | `fresh` | CLI をまだ打っていない。今の予約のまま、同じ経路を初めから打つ |
| `launching`（同じ会話へ返せず、続きの起動へ進んだ） | 表 1 で、予約の後に起動した子が生きていない | `relaunch`（新しい判定。番号はその `standby_tried`） | `_inherited_verdict` は、番号が `act.counted` と違えば残りの回数を 1 減らす。残りが 0 以下なら予約を戻す（`standby_returned`、`spent`）。残りがあれば「続きの起動だけ」の印（今は `continue` のときだけ立てる `launch_only`）を立てて返し、`leave_standby` は続きの 1 行を打たずに続きの起動だけを打つ。予約したときのラッパー（プロセス ID が `act.pid`。旧いバージョンのラッパーのことではない）が動いていれば `Guard(act.pid, idle=True)` の置き換え。今の `retry` に流すと、`launch_only` が立たず続きの 1 行へ戻るので、別の判定にする |
| `refused`・`sending`・`pending` | 予約のキーの続きの 1 行が入力済み（旧い試行の入力も含む）、ラッパーが動いている | `in-flight` | 続けた会話が受領を書くのを待つ。最新の試行が `withdrawn` でも、続きの起動へ進まない |
| `refused`・`sending`・`pending` | 予約のキーの続きの 1 行が入力済み、ラッパーもハブの要求も無い | `vanished` | 予約を戻す（`standby_returned`）。次の読み直しで、ラッパーが動いていないレーンとして続きの起動の予約から始める |
| `refused`・`sending`・`pending` | 入力の記録が `unsent`（1 行を付けた子を起動する前にラッパーが終わったと、入力の記録で分かる） | `continue` | 続きの起動。ラッパーが消えていれば置き換えでなく起動にする。後継のラッパーが動いていれば照合つきの置き換えになり、プロセス ID が違うので `replaced` で予約が戻る。次の読み直しが、後継のラッパーを相手に予約し直す |
| `refused` | `cause` が `busy`・`question_open` | `retry`（番号はその `standby_tried`） | 番号が `act.counted` と違えば回数を 1 使い、続きの 1 行を打ち直す。置き換えない |
| `refused` | `cause` が `unsupported` などほかの値 | `continue` | 照合つきの続きの起動 |
| `sending`・`pending` | 正本が `cache-expired` か、`failed` で詳細が `BUSY`・`QUESTION_OPEN` 以外 | `continue` | 照合つきの続きの起動（`Guard(act.pid, idle=True)`。ラッパーが消えていれば置き換えでなく起動） |
| `sending`・`pending` | 正本が `failed` で詳細が `BUSY`・`QUESTION_OPEN` | `retry`（番号はその `standby_tried`） | 番号が `act.counted` と違えば回数を 1 使い、続きの 1 行を打ち直す。回数が尽きれば予約を戻す（#5151 のまま）。置き換えない |
| `sending`・`pending` | 正本が `withdrawn`（取り下げ済み） | `continue` | ラッパーが動いていても、取り下げが成功した後の今の経路と同じく、照合つきの続きの起動へ進む |
| `sending`・`pending` | 正本が `taken` で入力の記録が無く、ラッパーが消えた（入力されないと確定し、結果を書く前に終わった。14 日を過ぎて入力の記録を片付けた後も当たる） | `continue` | 続きの起動（置き換えでなく起動）。待ちが解けたまま残さずに起こす。今の `_settled_try` も、ラッパーの終了後に要求が無ければ `continue` を返す。ラッパーが動いていれば表 1 の `taking` で `in-flight` |
| `sending`・`pending` | 正本が無く、ラッパーが消え、その試行 ID の要求が残る | 予約のキーと試行 ID で取り下げる | 取り下げられれば `continue`（起動）。取り下げられなければ `in-flight` |
| `sending`・`pending` | 正本が無く、その試行 ID の要求も残らず、ラッパーが動いている | `resend`（まだ送っていない） | 新しい試行 ID と新しい `sending` で続きの 1 行を打ち直す。回数は使わない。`in-flight` にしない |
| `sending`・`pending` | 正本が無く、その試行 ID の要求も残らず、ラッパーが消えた | `continue` | 受け手がいないので続きの 1 行は打たず（打っても `no_question` で返る）、続きの起動（置き換えでなく起動）へ直接進む |

入力済みを受領と区別するのは、受領（`row_resumed`）だけが「conductor が続きの指示を受け取った」ことを示すためである。入力済みは「ラッパーが 1 行を入力した」ことだけを示す。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `continue_line` | `run_leave._launch_input`・`launch.resume_commands`・`deliver._what` | `plan/run_leave.py`・`plan/deliver.py`・`lane/launch.py` を読んだ | 使う。`launch.prompt` の `/goal` の前置きだけを付けない |
| `key_state` | `signals_attempts.read_attempt`・`registry.read_state`・`identity.lock_held` | `relay/signals_attempts.py`・`relay/registry.py` を読んだ | 使う。会話の記録は読まない |
| `prune_keys` | `metrics.prune_state`・`hooks/main._session_start`・`signals.held` | `domains/hooks/metrics.py`・`domains/hooks/main.py`・`relay/signals.py` を読んだ | 呼ぶ時点と日数は同じものを使い、調べる頻度だけを 1 日 1 回までに抑える。`prune_state` は hook の保存先だけを見て、ラッパーが動いているかを確かめないので、関数は分ける |
| `--continue` の手 | `relay/cli._answer`・`signals_attempts.write_answer`・`wrapper_answer.AnswerSteps`・`observe.conductor_activity` | 各ファイルを読んだ | 使う。照合の ID と質問のファイルの扱いに加えて、キャッシュの確かめ方を替える。`AnswerSteps._cache_alive` でなく `conductor_activity` の `reusable` を使い、会話の末尾を 1 回だけ読む |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `leave_targets` | フェーズの待ちだけが解けた止めていないレーンは `route` が `continue` | リリースの結果だけでも `continue`。記録が無くても `reusable` が偽なら `launch` で、`ndf relay answer` の起動は 0 回、`--pid`・`--idle` の付いた続きの起動が 1 回になる。`reusable` が null なら `continue`。一覧では真で、その後に失効した場合は、`continue` が `cache_expired` で返って続きの起動へ進む。質問の ID を持つ回答が 1 件なら `deliver`。記録があり `_returnable` が偽のレーンは `launch`、真のレーンは記録の無いレーンと同じ経路。空きを作るために記録を書き、別のレーンが終わって不足が解消して停止が見送られた直後に待ちが解けると、`reusable` が真なら `continue` か `deliver` になり、新しい会話を起動しない | ラッパーが動いていなければ `launch` |
| `_deliver_leave` | `continue` で入れば続きの起動を打たない。打った `ndf relay answer` の引数に、ラッパーの名前・`--continue`・`--line`・`--attempt`・`--pid`・`--require-cache` がそろう | 同じ予約で打ち直しても入力は 1 回。旧い試行をラッパーが取って結果を記録する前に、新しい試行を取り下げるか、新しい試行が `unsupported` で返っても、置き換えの依頼は 0 回で、予約は残る。旧い試行の要求がまだ残っているときと、旧い試行が入力済みのときも同じ | `cache_expired`・`unsupported` で続きの起動が 1 回で、`--pid`・`--idle` が付く。`busy` で起動しない |
| `_check_inherited`（`continue`） | フェーズの待ちとリリースの結果を覆う予約で、`answered` にリリースのキーを持つ `row_resumed` があれば `done`。リリースのキーの無い `row_resumed` だけなら、処理中の要求が無ければ `partial` でリリースの結果だけが戻る。CLI が戻る前に中断し、入力済みのまま受領の前にラッパーが消えると、`fresh` でなく `vanished` になる。入力の記録が `passing` のままラッパーが終わると、会話の記録に発言があるかによらず `vanished`、`sending` のまま終わると `continue` になり、どちらも続きの 1 行は送り直されない。旧い試行を入力した後に新しい試行を取り下げ、新しい試行が `withdrawn` でも、ラッパーが動いていれば `in-flight` で、続きの起動は 0 回になる。旧い試行をラッパーが取って結果を書く前でも `in-flight` になる。正本の結果が `failed` で詳細が `BUSY`・`QUESTION_OPEN` なら `retry` で置き換えず、`cache-expired`・`ENDED_EARLY` なら `continue`。正本が `taken` でラッパーが消えていれば `continue`。正本が `withdrawn` なら、ラッパーが動いていても `continue`（照合つきの続きの起動）。`sending` を書いた後・CLI が要求を書く前に中断すると、ラッパーが動いていても `in-flight` にならず、`resend` で新しい試行 ID の `sending` を書いて打ち直し、回数は減らない。CLI が `question_open`・`busy` で断った後・`refused` を書く前に中断した場合も `resend` になり、打ち直しで `refused` が書かれて `retry` へ進む。`refused` の `cause` が `unsupported` なら `continue`。最後の `standby_tried` が `launching` なら `relaunch` で、番号が `act.counted` と違えば回数を 1 減らし、残りがあれば続きの 1 行に戻らず続きの起動だけを打ち直し、残りが無ければ予約を戻す。正本も要求も無くラッパーが消えていれば、`relay answer` を打たずに続きの起動へ進む。`BUSY` の結果を受けた直後に中断して引き継いでも、同じ試行の `standby_tried` の番号なので回数を 2 回減らさず、`retry` を回数の上限より多く打たない。予約の後に `standby_tried` が無ければ `fresh` で、CLI は打たれていない | 入力済みで受領の前に中断して引き継ぐと `in-flight` で、新しい会話を起動しない。`act.rested` が None か、入力の記録の `before` と同じなら `in-flight` のままで、違えば `relaunch` になる。前の子が残した背景の作業が入力の後に終わり、`moved` だけが新しくなっても `in-flight` のままである。`relaunch` では、続きの 1 行は打たれず続きの起動が 1 回打たれる。同じ試行で回数を 2 回減らさず、残りが無ければ予約を戻して `launch_failed` を知らせる。フェーズの待ちだけの予約（リクエストが無い）でも試行の結果を予約のキーと試行 ID で引ける。`standby_tried`（`sending`）を書けなければ CLI を打たない | 入力済みで受領の無いままラッパーが消えると `vanished` で予約が戻る。期限を過ぎてラッパーが消え要求が残れば、予約のキーで取り下げてから続きの起動。`answer_delivered` は書かない |
| `continue_line` | 受領のコマンドと次のコマンドが 1 行に載り、`/goal` が無い | リリースの結果の項目が載る | `-` で始まらない |
| `_answer_args_error` | `deliver.to_wrapper` と `deliver.withdraw_attempt` が組み立てた引数を、そのまま CLI の解析器とこの関数へ通すと、どちらも断られない | ラッパーが消えて要求だけが残るときも、`withdraw_attempt` の引数で取り下げられ、`withdrawn` が返る。ラッパーが消えていても、取られて入力済みの試行の取り下げは `settled`、入力済みのキーの送信は `ok` になる | 送る形で `--attempt` か `--pid` が無い、取り下げる形に `--attempt` か `--pid` がある、`--tool-use-id` の形に `--attempt` か `--pid` がある、のどれも断る |
| `_answer`（`--continue`） | 質問の無い会話へ入力済みになる | `--tool-use-id` と同時は断る。入力の記録だけが `entered` で、試行の正本に結果が無くても、`pending` でなく成功を返す | 旧いラッパーは `unsupported`。`failed` の詳細が `BUSY`・`QUESTION_OPEN` なら原因が `busy`・`question_open` で、`not_entered` にならない |
| `decide` | 質問が無く `answer_line` があれば `answer`。ラッパーの見回りを 1 回通すと、質問の無い会話で `AnswerSteps` の `continue` の手が実行される | 質問が無く `answer_line` も無ければ、今と同じ手 | 子が終わっていれば `answer` を返さず、今の終わった子の手になる |
| `AnswerSteps._answer_line` | 質問の無い見回りで `continue` の要求の行を返し、要求を消さない | 質問への回答の要求は、質問が閉じていれば今と同じく `failed` | 質問が開いていれば `failed`（`QUESTION_OPEN`）。要求の `pid` が自分と違えば `failed` で、入力しない |
| `write_answer`（`continue`） | `pid` が今のラッパーと同じなら要求を書く | — | 置き換えの後に旧い CLI が前のラッパーの `pid` で書こうとすると、要求を書かずに `no_question` |
| `note_sending`・`note_passing`・`note_entered`・`forget_key` | 書いた順に、記録の状態が `sending` → `passing` → `entered` になる | 別のキーの記録は変わらない。`forget_key` の後は None | 3 つの `note_` の関数は、書けなければ `OSError`。受けたラッパーの扱いは、呼ぶ時点で違う。`note_sending` の失敗では、要求を残し、元の子を止めない。`note_passing` の失敗では、元の子は停止済みなので、新しい子を起動せず、入力の記録を消して試行に `failed` を書く。`note_entered` の失敗では、続けた子を止めず、次の見回りで書き直す |
| `key_state` | 「入力の記録」の表の行ごとに、その結果になる | 子が 1 行を受け取った後、発言を会話の記録に書く前にラッパーが終わった場合（`passing` のまま）は、`unsent` でなく `unknown`。`sending` のまま終わった場合だけ `unsent` | 壊れた記録は `unknown`。ラッパーは入力せず、耐久ワークフローは続きの 1 行を送り直さない |
| `processing` | 質問への回答の `taken` は真 | 続きの 1 行の `taken` は、ラッパーが動いていれば、入力の記録が `sending` でも `passing` でも真。`entered` なら偽。`passing` の間は、`idle` を指定したハブの `_guard` も `busy` で断る | ラッパーが動いていなければ、`sending`・`passing` のどちらも偽 |
| `prune_keys` | 14 日を過ぎた記録を消す | 前回調べてから 1 日たっていなければ、期限の切れた記録があっても保存先を列挙せず 0 を返す。1 日たっていれば調べる（時刻は引数 `now` で渡し、待たない）。排他を別の呼び出しが持つ間は、列挙せず 0 を返す。期限を過ぎたと読んだ後、排他を取る前に別の呼び出しが更新時刻を変えた場合も、列挙せず 0 を返す。ちょうど 14 日の記録と、14 日を過ぎてもラッパーが動いている保存先の記録は残す | 消せないファイルは飛ばし、セッションの開始を止めない |
| `Probe.key_state` | 入力の記録の状態を返す | 記録が無ければ None | — |
| `AnswerSteps`（`continue` の手） | 静かな子を止めて同じ会話を 1 行で続ける。`--require-cache` 付きでも、子を止める前に conductor の会話の末尾を読むのは 1 回 | キャッシュが失効なら子を止めずに `cache-expired`。同じ予約のキーで旧い試行の要求を取って入力した後に、新しい試行の要求が届いても入力せず、新しい試行の CLI も成功を返す（新しい要求が先に届く順も、入力は 1 回）。入力の後、試行の正本と `answer-result.json` のどちらにも `entered` は無い。別のキーの試行の正本が 1 件でも 100 件でも、入力済みかを確かめるために読むファイルは 1 つで、`answer-attempts` を列挙しない | 応答中なら `busy`、質問が開いていれば `question_open` で子を止めない。子を切り替えた直後で、前の起動の応答だけが残るとき（`replied_launch` が None）も `busy`。見回りで要求を読んだ後、排他を取る前に、要求が取り下げられた場合と別の要求に替わった場合は、入力の記録を書かず、子を止めず、替わった要求も消さない。`_stop_child` が偽を返したら、`--resume` の起動は 0 回で、入力の記録は残らず、試行は `failed`（`NOT_STOPPED`）になる。要求の削除に失敗したら、子を止めず、起動の記録が外す前の中身（ID・`rewake`・`claude_version`）と更新時刻に戻り、次の見回りで同じ要求が入力される。起動の記録の書き戻しにも 1 回失敗したときも、`BUSY` を書かず、その次の見回りで入力される |

## リリースの結果の記録（`plan`・`gate`・`cli`）

満たす決定: 決定 6・9、受け入れ条件 5、要求の前提 2

分け方の理由: 結果の記録を書く処理は `release_shared.record_results` の 1 つにし、手で打つ経路・耐久ワークフローの経路・出し直しの経路が同じ関数を使う。打ち直しの照合は DB を読まないので `release_answer` に置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `record_results` | `plan/release_shared.py` | 新設 | `(conn, plan_id, view, rows, bodies: Mapping[str, Mapping], actor: str, reason: Optional[str] = None) -> None` | 結果の無いリクエストへ `release_recorded` を書き、開いたものはレーンの行へキー付きの回答を載せる（閉じない） |
| `close_rejected` | `plan/release_shared.py` | 新設 | `(conn, plan_id, key: str, reason: str) -> None` | 会話の変更要求の経路。`release_recorded`（`rejected`）を書き、本体に結果を持たない閉じる事象で閉じる |
| `return_requests` | `plan/release_shared.py` | 変更 | 変えない | 書き込みを `record_results` へ寄せる |
| `_record` | `plan/release_settle.py` | 変更 | 変えない | 同上 |
| `conflicts` | `plan/release_answer.py` | 新設 | `(requests: Sequence[Request], answer: ReleaseAnswer) -> list[str]` | 記録済みの結果が入力と違うリクエストと、違う項目を返す |
| `record_release` | `plan/__init__.py` | 変更 | `(conn, pid, keys, answer) -> int`（書いた件数） | 計画の排他の中で照合し、食い違いが無ければ結果の無いリクエストにだけ書く |
| `_cmd_release` | `plan/cli.py` | 変更 | 変えない | 書いた件数が 0 なら「記録してある」と返す |
| `_cmd_answered` | `plan/cli.py` | 変更 | 変えない | そのスプリント（中身の `sprint_state`）のリリースのリクエストが 1 件でもあれば、何も書かずに断る |
| `take_reply` | `gate/release.py` | 変更 | 変えない | 計画のレーンでは、回答の冪等のキーを `lanes:<計画のリクエストのキー>` にする（外のオーガナイザーのファイルは今のキー） |
| `_reject_release` | `gate/answering.py` | 変更 | 変えない | リクエストが結果を持たない（会話で直接変更を要求した）ときだけ、`record_release` の代わりに `close_rejected` を呼ぶ。結果を記録済み（`take_reply` が記録済みの `rejected` を回答として適用したとき）なら、何も書かず、閉じずに None を返す |

- `record_release`
  - 事前条件: `keys` は重ならない
  - 事後条件: どのリクエストも、入力と同じ結果を持つか、例外で何も変わらない。この関数はリクエストを閉じない
  - 副作用: 計画への `release_recorded`、レーンへの `row_answered`
- `close_rejected`
  - 副作用: 計画への `release_recorded` と `request_closed`

`close_rejected` を分けるのは、閉じる事象の本体に結果を書かないためである。本体に書くと旧いリリースの待ち（決定 6）と同じ形になり、結果を自分で書いた conductor へもう一度渡してしまう。

今の `answering._commit_answer` は、会話で直接変更を要求した回答と、`take_reply` が記録済みの `rejected` を適用する回答の両方で `_reject_release` を通る。この設計では、前者は結果を記録する経路がほかに無く conductor が自分で回答を書いたので、新設の `close_rejected` で結果を書いて閉じる。後者は結果が書き済みなので二重に書かず、リクエストは決定 6 のとおりレーンの受領の後に閉じる。閉じたリクエストには今の `held.closed` の確かめで何もしない。

旧いバージョンが会話の変更要求で閉じたリクエストは、本体に結果を持つので旧いリリースの待ちの対象になる。そのスプリントが更新の時点で実行中なら、`rejected` を載せた続きの起動が 1 回起き、受領の後は起きない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `record_release` | 食い違う打ち直し | 違う結果・理由 | `conflicts` | 止める（`model.Refused`） | 違うリクエストと項目を示す停止 | 何も書かない。入力を直して打ち直す |
| `record_results` | レーンの行を特定できない | `sprint_state` が計画に無い | `table.answered_row` が None | 結果だけを書く | 無し | — |
| `close_rejected` | リクエストが既に閉じている | 同時の回答 | 呼び手の今の確かめ（`held.closed`） | 呼ばない | 無し | — |
| `_cmd_answered` | リリースのリクエストがある | 打つ必要の無いコマンド | 同じ関数 | 止める | 「リリースの結果は `ndf lanes release` で記録する」の停止 | 何も書かない |
| `take_reply` | 回答が書き済み | 回復した conductor の `progress next` | `_answered_with_key` | 書き直さず成功 | 今の結果 | 何度打っても 1 回 |

### 分岐の条件と結果

`record_release` のリクエスト 1 件の扱いである。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `record_release` | 開いていて結果が無い | 書く |
| `record_release` | 結果があり、結果の語・バージョン・リリース記録の PR・理由・保存先の種類（`store`）・本番の届け先（`delivery`）が入力と同じ（開閉を問わない） | 書かない |
| `record_release` | 結果があり、どれかが違う | 全体を断る |
| `record_release` | 結果が無く閉じている・キーが無い | 全体を断る（今の `_check_request`） |
| `conflicts` | 本体に結果を持って閉じた（`closed_release_at` がある） | 理由は閉じる事象の理由（`Request.closed`）と比べる |
| `conflicts` | `release_recorded` の結果に `reason` がある | その値と比べる |
| `conflicts` | `release_recorded` の `released`・`rejected` に `reason` が無い（耐久ワークフローの記録） | 理由を比べない |
| `conflicts` | 入力の `store`・`delivery`（CLI が実行したリポジトリの設定から解決した値）と、記録済みの結果の同じ欄 | 記録済みの結果がその欄を持てば比べ、違えば食い違いとして返す。届け先の設定を変えてから同じ版と PR で打ち直すと断られ、レーンに残る届け先と CLI の成功が食い違わない |
| `conflicts` | 記録済みの結果がその欄を持たない（`store`・`delivery` を書かなかった旧いバージョンの記録と、値が None で書かなかった記録） | その欄は比べず、書き足しもしない。記録した時点の値が分からないので、今の設定と比べると、同じ打ち直しを断ってしまう |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `record_results` | `release_shared.return_requests`・`release_settle._record` の書き込み | `grep -n "release_recorded"` | 2 つに重なる本体を移す |
| `close_rejected` | `table.close_request`・`record_results` | `plan/__init__.py` を読んだ | 組み合わせる |
| `conflicts` | `release_answer.release_answer_errors`・`lanes answer` の同じ回答の打ち直し（`answerable_request`） | `plan/release_answer.py` を読んだ | 比べる対象が違うので新しく作る |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `record_results` | 結果とキー付きの回答を書き、開いたまま | 閉じたリクエストには回答を載せない | 結果のあるリクエストは飛ばす |
| `close_rejected` | 結果があり閉じていて、`closed_release_at` が無い | — | — |
| `conflicts` | 同じ入力は空 | 耐久ワークフローの記録は理由が違っても空。`store`・`delivery` を持たない記録はその欄が違っても空 | 理由だけの違い・旧いバージョンの理由の違い・届け先（`delivery`）だけの違い・保存先の種類（`store`）だけの違いを返す |
| `record_release` | 理由が結果の本体に残る | 結果のある分と無い分が混じれば、無い分だけ書く | 1 件の食い違いでどれにも書かない。受領の後の打ち直しは成功 |
| `_cmd_answered` | リリースの無いスプリントは書く | 閉じたリクエストだけでも断る。次のリリースのリクエストが開いていても断る | — |
| `take_reply` | キーが `lanes:<キー>` | 外のオーガナイザーは今のキー | 同じ結果を 2 回書かない |
| `_reject_release` | 直接の変更要求は閉じて、続きの起動の対象にならない | 2 回目は何もしない | 記録済みの `rejected` を `take_reply` が適用した回答では、結果を追記せず、リクエストは開いたまま |

## 生死の判定と表示（`liveness`・`status_view`・`idle`）

満たす決定: 決定 7・4・9、受け入れ条件 1、I4

分け方の理由: 停滞でないことは判定の側で 1 か所にする。「静か」の判定は、停滞の判定・止める条件 6・止める見込みの数え方が使うので `liveness.quiet` にまとめる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `quiet` | `lane/liveness.py` | 新設 | `(wrapper: Optional[Mapping]) -> bool` | 一覧の行の `turn_done` が真で `background` が 0 |
| `judge_lanes` | `lane/liveness.py` | 変更 | `(lanes, probes, now=None, parked: Collection[str] = ())` | `parked` のレーンは材料を読まずに判定 `parked`（停滞でない） |
| `classify` | `lane/liveness.py` | 変更 | 変えない（`Materials.parked: bool = False` を足す） | 中止でない計画の有効な記録のレーンは `done` |
| `_idle_for` | `lane/liveness.py` | 変更 | 変えない | 応答の終わりと背景の作業の条件を `quiet` と同じ式にする |
| `machine_waits` | `plan/status_view.py` | 変更 | 変えない | `count` に一覧（読めなければ None）を渡し、集計に `stopped` を足す |
| `_lane_items` | `plan/status_view.py` | 変更 | 引数に一覧を足す | 有効な記録の待機レーンに `parked`（`stopped` か、ほかは `stopping`）を載せる |
| `status_of` | `plan/status_view.py` | 変更 | 変えない | `judge_lanes` に有効な記録のレーンを渡す |
| `free_of` | `plan/idle.py` | 変更 | 変えない | `count` に一覧（読めなければ None）を渡す |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_lane_items` | 一覧を読めない | `ndf relay ls` の失敗 | 一覧が None | `stopping` と表示する（数える側と同じ） | `parked: "stopping"` | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `quiet` | `liveness._idle_for` の条件 | `lane/liveness.py` を読んだ | 条件を取り出して共有する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `quiet` | 真・0 で真 | `background` が 1 | null・行が無い |
| `judge_lanes` | 止めたレーンは `parked` で停滞でない | — | `parked` に無いレーンは今と同じ |
| `classify` | 止めたレーンは `done` | 中止の計画は今の順 | — |
| `machine_waits` | `stopped` が数に出て `total` から引かれる | 打ち切ったレーンは `lanes` にも無い | 一覧が無ければ引かない |
| `_lane_items` | `stopping`・`stopped` | 記録の無い待機レーンは `parked` を持たない | — |
| `free_of` | 打ち切りの分が空きになる | — | 一覧が無ければ今と同じ |

## 会話のキャッシュの読み口（`relay/observe`）

満たす決定: 決定 2、受け入れ条件 1

分け方の理由: 使い回せるかは返送の直前と同じ関数（`keep_cache.reusable_cache`）で決め、`observe` は値を一覧の行に足すだけにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `replied_launch` | `relay/observe.py` | 新設 | `(directory: Path, record: Mapping) -> Optional[str]` | 今の起動が自分の応答を終えていれば、その起動の ID。応答の終わりの記録（`activity.json`。Stop の hook が書く）の `launch` が、今の起動の ID（`launch.json`）と同じときだけ返し、違えば None。記録に `launch` の項目が無ければ（旧いバージョンの hook が書いた記録）、記録の時刻 `at` が `launch.json` の更新時刻より後のときだけ今の起動の ID を返す |
| `write_activity` | `relay/signals.py` | 変更 | `launch: Optional[str] = None` を足す | 応答の終わりの記録に、その応答を終えた起動の ID を載せる。Stop の hook（`relay_mark._write_stop`）が、自分の環境の起動の ID（`signals.relay_launch`）を渡す |
| `conductor_activity` | `relay/observe.py` | 変更 | 変えない | 結果に `reusable` と `replied_launch` を足す。どちらも `turn_done` が真で `background` が 0 の行だけで求め、ほかは None。「今の子が応答を終えたか」は `replied_launch` だけで決め、ハブの `_guard` と、受領の無いまま応答を終えた会話の判定（`_check_inherited`）の両方が使う |
| `_turn` | `relay/observe.py` | 変更 | 引数に読んだ末尾（任意）を足す | 渡された末尾があればファイルを読み直さない |

会話の記録の末尾は `conductor_activity` が 1 回読み、`_turn` と `reusable_cache` の両方へ渡す。寿命から差し引く余白の秒は、回答を会話へ返送する直前の判定と同じ `cache.wake` の `seconds` を使う。`NO_ACTIVITY` に `reusable: None` と `replied_launch: None` を足す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `conductor_activity` | 末尾を読めない・キャッシュの量が無い | 壊れた記録 | `_turn`・`reusable_cache` | 読めなければ `turn_done`・`moved`・`background`・`reusable`・`replied_launch` の 5 つとも None。記録は読めて寿命を確かめられなければ `reusable` は偽 | 一覧の値 | 次の読み直し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `conductor_activity` | 寿命 1 時間のキャッシュへの書き込みがあり、その寿命の内なら `reusable` は真 | 余白の境の時刻で `reusable` は偽 | 応答中・背景の作業ありは None |
| `replied_launch` | 今の起動の Stop の記録があれば、その ID | 子を切り替えた直後は、前の起動の応答と記録が残っていても None。前の子が残した背景の作業が切り替えの後に終わっても None。記録に `launch` が無く、`at` が `launch.json` の更新時刻と同じか前なら None | `launch.json` の `launch` が None なら None |
| `write_activity` | Stop の hook が書いた記録に、その起動の ID が載る | ラッパーの外の会話（起動の ID が無い）では `launch` は null | — |

## 照合してから止める（`relay/hub`・`relay/cli`）

満たす決定: 決定 3・4、受け入れ条件 10、I6

分け方の理由: 照合はリレーハブが止める直前に行う。呼ぶ側で比べると、比べてから止めるまでの間に同じ名前の起動が入りうる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_guard` | `relay/hub.py` | 新設 | `(ctx: Context, name: str, req: Mapping) -> Optional[Outcome]` | 動いているラッパーが要求の `pid`・`idle` に合わなければ断る結果、合えば None |
| `handle` | `relay/hub.py` | 変更 | 変えない | 種別 `stop-checked`・`replace-checked` を受ける |
| `_checked_kill` | `relay/hub.py` | 新設 | `(ctx: Context, name: str, req: Mapping, kill: Callable[[], Outcome]) -> Outcome` | 照合から tmux の停止までを、対象のラッパーの `STOP_LOCK`（質問のファイルの排他。ラッパーが子を切り替えるときと、`ndf relay answer` が要求を書くときに取る）の中で行う。待たずに 1 回だけ取り、取れなければ子の切り替えか要求の書き込みの途中なので `busy` で断る。取れたら `_guard` → `_fenced`（印があるとき）→ `kill` の順に進み、`kill` が返ったら放す。ラッパーの終了は放した後に待つ（終わるラッパーも同じ排他を取るため） |
| `stop` | `relay/hub.py` | 変更 | `(ctx, name, req: Mapping = {}) -> Outcome` | 照合の指定があり、ラッパーが動いていれば、`_checked_kill` の中で tmux のセッションを止める。止めた後は今と同じく、ラッパーの終了を示す `registry.LOCK_FILE` のロック解放を待って結果を返す |
| `_fenced` | `relay/hub.py` | 新設 | `(ctx, fences: Sequence[Mapping], kill: Callable[[], Outcome]) -> Outcome` | 印ごとのロックのファイル（値のファイルの拡張子を `.lock` にしたもの）をすべて占有で、待たずに 1 回だけ取る。取れないか値が違えば `changed` で断り、`kill` を呼ばない。すべて合えば占有を持ったまま `kill` を呼び、呼んだ直後に放す。要求に、数えたときに動いていたラッパーの名前（`running`）があれば、`registry.busy_names` で今動いている名前を読み直し、1 つでも動いていなければ `changed` で断る。`hub.listing` と同じ稼働の判定だが、登録簿と各ラッパーの状態のファイルを読まないので、ハブの排他を持つ時間が短い。要求が持つのは印の名前と値だけで、パスは持たない。開く場所は、ハブが `machine.fence_file` で名前から決める（下の「印の場所の決め方」）。名前の形が違えば `invalid`、場所が決まらなければ `changed` で断る。ハブはファイルを作らない。場所の親（`fence/`）を `O_DIRECTORY` と `O_NOFOLLOW` で開き、ロックのファイルと値のファイルを、その記述子を基準に `O_NOFOLLOW` で、`O_CREAT` を付けずに開く。無い・シンボリックリンク・通常のファイルでないなら `changed` で断る |
| `spawn` | `relay/hub.py` | 変更 | 変えない | `replace-checked` を置き換えとして扱う |
| `_replace_ready` | `relay/hub.py` | 変更 | 引数に要求を足す | 照合の指定があり、対象が動いていれば、`_checked_kill` の中で止める |
| `_carries_cap` | `relay/hub.py` | 変更 | 変えない | 続きの起動の指定 `--seated`（行を始める起動が上限の判定を済ませたので、本数を判定し直さない）が付いていない置き換えなら、`replace` と同じく `replace-checked` にも依頼側の上限を載せる |
| `is_replace` | `relay/hub.py` | 新設 | `(kind: object) -> bool` | 種別が `replace` か `replace-checked` か。`handle`・`spawn`・`_carries_cap` が `REPLACE` と直接比べている 3 か所をこの関数に寄せ、照合付きの置き換えだけが置き換えの扱いから漏れないようにする |
| `_hub` | `relay/cli.py` | 変更 | 変えない | `--pid` か `--idle` があれば照合つきの種別で頼み、`--fence` の名前と値を要求の `fences` に、`--running` の名前を `running` に載せる |
| `_parser` | `relay/cli.py` | 変更 | 変えない | `stop` と `spawn` に `--pid <整数>`・`--idle` を足し、`stop` には `--fence <印の名前>=<値>` と `--running <名前>`（どちらも繰り返せる）も足す。`OWN_OPTIONS`・`OWN_FLAGS` にも載せる |
| `_spawn_flags_error` | `relay/cli.py` | 変更 | 変えない | `spawn` の `--pid`・`--idle` は `--replace` を要する。`stop` の `--fence`・`--running` は `--pid` を要する（照合つきの種別でない要求に印を載せない） |

#### 印の場所の決め方

ハブは、停止を頼んだ側からパスを受け取らない。受け取ると、形だけを確かめても、別の領域にある同じ名前のディレクトリや、上のディレクトリのリンクを通して、ハブの権限で関係の無いファイルを開かせられるためである。印の名前は次の 2 種類だけで、場所はハブが自分の状態の保存先から決める。

| 印の名前 | 場所 | 場所を決める元 |
| --- | --- | --- |
| `room` | `<状態の保存先>/parallel/fence/room.json` | ハブの状態の保存先（`ctx.state_dir`） |
| `plan:<計画の ID>` | 計画の DB のファイルの隣の `fence/` の下で、計画の索引のファイルと同じベース名を使う。索引が `example.json` なら、値は `fence/example.json`、ロックは `fence/example.lock`。書き手もハブも、同じ `lane.fence_path` で求める | `<状態の保存先>/parallel/plans/` のマシンの計画の索引。耐久ワークフローが、計画の ID と DB の場所（実ファイルの絶対パス）を書いている。同じ ID の計画が載り、接続先が SQLite のときだけ決まる |

照合つきの要求を別の種別にして `RESENT_KINDS` に足すのは、前のバージョンのリレーハブが `pid` と `idle` を読まずに止めてしまうのを防ぐためである。知らない種別は断られ、対応したバージョンのハブへ送り直される。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_guard` | 状態か会話の記録を読めない | 起動の途中・壊れた記録 | `registry.read_state`・`conductor_activity` が None | 断る（止めない側へ倒す） | `replaced` か `busy` の停止結果 | 打ち直せる |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_guard` | ラッパーが動いていない | None（停止は成功、置き換えは起動へ進む） |
| `_guard` | `pid` の指定があり、状態の `pid` が違うか読めない | 断る（`refused`、項目 `replaced`） |
| `_guard` | `idle` の指定があり、活動の `turn_done` が真でないか `background` が 0 でない | 断る（`refused`、項目 `busy`） |
| `_guard` | `idle` の指定があり、次のどれかに当たる。回答の要求（`answer.json`）が残る。`taking` の試行をラッパーが処理している途中（`signals_attempts.processing`）。今の起動が応答を終えたと確かめられない（活動の `replied_launch` が None） | 断る（`refused`、項目 `busy`）。子を切り替えた直後は、会話の記録の末尾に切り替える前の応答が残り、静かに見えるためである。時刻（`moved`）では比べない。`moved` は前の子が残した背景の作業の終わりでも新しくなるためである |
| `_guard` | 指定が無い、または全部合う | None |
| `_checked_kill` | `STOP_LOCK` を取れない | 断る（`refused`、項目 `busy`）。tmux を止めない |
| `_fenced` | 印のどれかの占有が取れない（書き込みが共有を持つ） | 断る（`refused`、項目 `changed`）。tmux を止めない |
| `_fenced` | 印のどれかの値が要求と違う・ファイルが無い・場所が決まらない | 断る（`refused`、項目 `changed`） |
| `_fenced` | `running` があり、挙げた名前のどれかが動いていない（総数が同じでも、ほかのラッパーが増えていても） | 断る（`refused`、項目 `changed`） |
| `_fenced` | すべて取れて値が同じ | 占有を持ったまま tmux のセッションを止め、止めた直後に放す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `REPLACED`・`BUSY`・`CHANGED` | 定数（断りの語） | `contracts/named_cap.py` | `"replaced"`・`"busy"`・`"changed"` |
| `STOP_CHECKED`・`REPLACE_CHECKED` | 定数（要求の種別） | `relay/hub.py` | `"stop-checked"`・`"replace-checked"` |
| `Guard(pid: Optional[int], idle: bool, fences: tuple[Fence, ...] = (), running: tuple[str, ...] = ())` | 型。`fences` は止める手（`park_lane`）が読んだ印、`running` は足りない本数を数えたときに動いていたラッパーの名前（止める対象自身は除く。空きを作る停止だけが入れる） | `lane/launch.py` | — |
| `Fence(name: str, token: str)` | 型。書き込みの印の名前（`room` か `plan:<計画の ID>`）と読んだ値 | `lane/__init__.py` | — |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 照合つきの停止と、同じ名前の起動・再起動 | tmux のセッション | リレーハブの排他（`hub.lock`）の中で要求を 1 本ずつ処理する。照合と停止は同じ要求の処理の中にある | 止まった後の打ち直しは「動いていない」で成功する |
| 照合つきの停止と、同じラッパーの子の切り替え（続きの 1 行・質問への回答・アカウントの切り替え）と、回答の要求の書き込み | 子と会話 | リレーハブの排他（`hub.lock`）はハブへの要求だけを直列にし、ラッパーの処理は止めない。そのため、ハブは対象のラッパーの `STOP_LOCK` を照合から tmux の停止まで持つ。ラッパーは同じ排他の中で子を止めるので、照合の後に子が切り替わらない。ラッパーが先に取っていれば、ハブは `busy` で断る。ラッパーが子を止めて排他を放してから次の子を起動するまでの間は、起動の記録が None なので `busy` になる | ハブが先に取っていれば、ラッパーは要求を残して次の見回りに回し、その前に止まる。残った要求は、後継のラッパーが入力しない（「同じ会話へ続きの 1 行を返す」の `_answer_line`） |
| 印つきの停止と、計画・空きの要求の書き込み | 書き込みの印のファイル | ハブは占有を待たずに試す。書き込みは共有で取り、保存先のトランザクションを始める前に印を変える。ハブが占有を持つのは tmux を 1 回打つ間だけ | 断った要求は何も変えないので、打ち直してよい |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_guard` | `registry.read_state`・`observe.conductor_activity`・`hub._look`・`hub._session` | `relay/hub.py` を読んだ | すべて使う |
| `_fenced` | `signals.held`・`signals.lock`・`registry.busy_names` | `relay/hub.py`・`relay/signals.py`・`relay/registry.py` を読んだ | 占有の試しは、開いたファイルに `signals.lock(fd, 0)` を使う。`signals.held` は `O_CREAT` で開くので使わない。ハブが印のファイルを作ると、消えた印を新しい印と取り違えるためである。値のファイルは JSON として読む |
| `_checked_kill` | `signals.held`・`signals.STOP_LOCK`・`signals.current_launch`・`signals_attempts.processing` | `relay/signals.py`・`relay/wrapper_stop.py`・`relay/wrapper_answer.py` を読んだ | 使う。ラッパーが子を止めるときと同じ排他である |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_guard` | 合えば None | 動いていなければ None。続きの 1 行が入力済みで、続けた子が応答を終えていれば、試行の状態が `taken` のままでも None | pid 違い・応答中・背景の作業・状態を読めない・回答の要求が残る・取った要求の結果がまだ無い・起動の記録が None・起動の後に応答が無い。起動の後に、前の子が残した背景の作業だけが終わったときも断る |
| `_checked_kill` | 照合の後、`kill` が返るまで `STOP_LOCK` を持つ | 差し替えた `_fenced` の中から `AnswerSteps` の `continue` の手を呼ぶと、排他を取れずに子を切り替えない。ハブより先に `continue` の手が子を切り替えていれば、会話の記録の末尾が静かなままでも `busy` になり、`kill` を呼ばない | ラッパーが `STOP_LOCK` を持っていれば `kill` を呼ばない |
| `handle` | 2 つの種別を処理する | — | 知らない種別は今の文で断る |
| `stop` | 照合と印が合えば止め、ラッパーの終了を待って返す | 指定が無ければ今と同じ | 断ったら tmux を止めない |
| `_fenced` | 値が同じなら `kill` を呼び、呼んだ後に占有を放す | 差し替えた tmux の停止の中で、同じ計画の書き込みを待たない形（`plan_write` の `wait=False`）で試すと、`FenceBusy` になり、印もトランザクションも変わらない。`_fenced` が返った後に同じ書き込みを試すと通り、印が変わる（停止の後の書き込みとして扱われる）。待つ形の書き込みは、停止の処理の中で呼ぶとロックの解放を自分で止めて戻らないので、テストで使わない | 値が違う・書き込みが共有を持っている・`running` に挙げた 1 本が終わり、別の名前の 1 本が増えて総数が同じなら `kill` を呼ばない。名前の代わりにパスを渡す・`plan:` の後に `../` で始まるパスを渡す・索引に無い計画を渡すと断られ、指した先のファイルは開かれない。`fence` や印のファイルがシンボリックリンクなら断られ、リンクの先は開かれず、ファイルも増えない |
| `_replace_ready` | 照合してから止める | 対象が動いていなければ照合しない | — |
| `_carries_cap` | `--seated` の無い `replace-checked` は依頼側の上限を載せる | `--seated` の付いた `replace-checked` は載せない（`replace` と同じ） | 依頼側の上限とハブ側のマシンの設定が違うとき、マシンの設定があればそれを使い、無ければ依頼側の上限で起動を判定する（`replace` と同じ結果） |
| `is_replace` | 2 つの種別で真 | `spawn` は偽 | 知らない種別は偽 |
| `_parser` | 引数を読む | claude の引数との区切りが崩れない | — |
| `_spawn_flags_error` | — | — | `--replace` の無い `--idle` と、`--pid` の無い `--fence`・`--running` を断る |
