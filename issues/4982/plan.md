# 並列開発計画: 待機レーンの claude をキャッシュの寿命まで残し、尽きたら止めて起動し直すための実装計画（#4982）

受け入れ条件のハッシュ値: #4982=d6560334be25

## 関連リンク

- 要求仕様: [requirements.md](requirements.md)。受け入れ条件は `4982:<番号>` で指し、番号は要求仕様書の受け入れ条件の番号である
- 設計書: [design.md](design.md)。詳細設計書: [design-detail.md](design-detail.md)。関数の仕様・失敗したときの扱い・単体テストの観点は詳細設計書にあり、この文書には写さない
- モード: `standard`（`ndf lanes` と `ndf relay` の公開の引数と出力、マシン全体の数え方を変えるため）

以降に出る主な語は次の意味で使う。ほかの語は設計書の「用語」と、詳細設計書の冒頭の表にある。

| 語 | 意味 |
| --- | --- |
| 待機レーン | 承認の回答か、ほかの作業の終わりを待っているレーン |
| 記録 | 待機レーンの claude を止めると決めた記録（計画の事象 `standby_parked`） |
| 待機を出る手 | 待ちがすべて解けた待機レーンを、予約してから再開させる操作 |
| 印 | 計画を書く前に必ず値が変わるファイル。止める直前に、ほかの書き込みが無かったかを確かめるために使う |

## 修正対象

詳細設計書の「モジュールマップ」から引き写した。パスは `plugins/ndf/` からの相対で、リポジトリの根から書くものには `（根）` を付ける。右の列は、そのファイルを変えるタスクの番号である。

| ファイル | 変える中身 | タスク |
| --- | --- | --- |
| `contracts/workflow/progress.json` | 事象 `standby_parked`・`resume_retried` と、待機の予約・試行の中身 | 3 |
| `contracts/limits/cache.wake.json`・`parallel-run.launch.json` | 読むモジュールを足す | 4・11 |
| `src/ndf/contracts/named_cap.py` | 断りの語 `replaced`・`busy`・`changed` | 5 |
| `src/ndf/progress/lane/__init__.py` | 印の部品 `plan_write`・`fence_of`・`drop_fence`・`fence_path` | 8 |
| `src/ndf/progress/lane/types.py`・`fold.py` | 新しい記録の型と畳み込み | 3 |
| `src/ndf/progress/lane/waits.py` | 記録が有効か・待ち・旧いリリースの待ち・回復の状態 | 10・21 |
| `src/ndf/progress/lane/machine.py` | 数え方・起動の許可・空きの要求・印の場所 | 8・11・12・17 |
| `src/ndf/progress/lane/liveness.py` | 静かさの判定と、判定 `parked` | 4・14 |
| `src/ndf/progress/lane/launch.py` | 照合つきの停止と置き換え | 6・31 |
| `src/ndf/progress/plan/run_park.py`（新設） | 止める対象の選択と、記録して止める手 | 30・31 |
| `src/ndf/progress/plan/run_room.py`（新設） | 空きを待つ起動の本数と、空きが必要な手の見分け | 13 |
| `src/ndf/progress/plan/run_recover.py`（新設） | 受領の直後に落ちたレーンの回復 | 28 |
| `src/ndf/progress/plan/recovery_decide.py`（新設） | 再開の指示の判断を `run_decide.py` から移し、回復を足す | 27・29 |
| `src/ndf/progress/plan/run.py`・`run_decide.py`・`run_snapshot.py`・`run_acts.py` | 観測・判断・手の型の配線 | 9・14・16・17・24・27・29・32 |
| `src/ndf/progress/plan/run_leave.py`・`run_standby.py`・`deliver.py` | 起動し直しと、同じ会話へ続きの 1 行を返す手。`run_standby.py` はモジュールマップに無い（理由は Task 16） | 9・15・16・17・21・24・25・26 |
| `src/ndf/progress/plan/__init__.py`・`release_shared.py`・`release_settle.py`・`release_answer.py`・`cli.py` | リリースの結果の記録 | 9・18・19・20 |
| `src/ndf/progress/plan/status_view.py`・`idle.py` | 止めた状態と数の表示、空きの数え方 | 9・11・14 |
| `src/ndf/progress/gate/release.py`・`answering.py` | 回答の冪等のキーと、変更要求で閉じる経路 | 9・20 |
| `src/ndf/domains/relay/observe.py` | 会話を使い回せるか `reusable` と、応答を終えた起動の ID `replied_launch` | 4 |
| `src/ndf/domains/relay/hub.py`・`cli.py` | 照合してから止める操作と、`ndf relay answer --continue` | 5・7・23 |
| `src/ndf/domains/relay/signals_attempts.py`・`switch_decide.py`・`wrapper_answer.py` | 質問の開いていない会話へ 1 行を渡す手 | 22 |
| `src/ndf/domains/relay/signals.py`・`src/ndf/domains/hooks/guards/relay_mark.py` | 応答の終わりの記録に、起動の ID を足す | 4 |
| `src/ndf/domains/hooks/main.py` | 保持期限を過ぎた入力の記録の片付け | 22 |
| `src/ndf/domains/relay/leave_probe.py`・`src/ndf/progress/plan/leave_probe.py` | 予約のキーの入力の記録の読み口 | 24 |
| `docs/specifications/` の 4 本・`docs/glossary/glossary.json`・`docs/glossary.md`・`docs/glossary/ndf-parallel.md`（根）、`skills/development-workflow/references/parallel.md`・`parallel-checks.md` | 止める待機レーン・数え方・生死の判定。`parallel.md` の「まとめたリリース」は Task 19 で直す | 19・33 |

モジュールマップに無く、この計画で足すファイルは次のとおりである。足す理由は、各タスクの「補足」にある。

| ファイル | 変える中身 | タスク |
| --- | --- | --- |
| `src/ndf/progress/plan/release_assemble.py`・`keep.py`・`touches.py`、`src/ndf/progress/gate/finishing.py`・`rechecking.py`、`src/ndf/progress/run.py`・`run_view.py` | 計画の書き込みを印つきで開く | 9 |
| `contracts/schemas/io/relay.args.schema.json`・`relay.result.schema.json`・`lanes.result.schema.json`、`contracts/causes/busy.json`・`question_open.json`（新設）、`docs/contracts/commands.md`・`exit-codes.md` | 引数・結果・原因のコントラクトと、その説明 | 4・5・7・11・14・23 |
| `issues/4982/measure-resume.py`（根。新設） | 測定のスクリプト | 2・26 |

テストは各タスクの「対象ファイル」にある。`test_plan.py`・`test_plan_run.py`・`test_lane_machine.py` は行数の検査の上限 1,000 に届いているか近いので、足すテストは新しいファイルに書く。

見込みの行数は追加と削除の和で、生成物と課題の文書は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/4982/*.md' ':(exclude)issues/4982/plan.units.json' ':(exclude)plugins/ndf/docs/contracts' ':(exclude)plugins/ndf/contracts/schemas/io/relay.args.schema.json' ':(exclude)docs/glossary.md' ':(exclude)docs/glossary/ndf-parallel.md'`）。

## タスク分解

分け方と順番の理由: 機能追加なので、最初に、変えない振る舞いを退行テストで縛る（Task 1）。その後は「部品を作る → 起こす側と数える側を替える → 止める手を最後につなぐ」の順に並べる。

- **止める手をつなぐのは、ほかのコードの最後にする（Task 32）。** 起動し直す経路・同じ会話へ返す経路・数え方・落ちたときの回復が無いまま止めると、止めたレーンが待ちの解けた後も残るためである。それまでに入るコードは、記録 `standby_parked` が 1 件も無ければ今の動きを変えない。例外は、次の 2 つの項目に挙げる変更である
- **全部の単位をそろえて 1 回でリリースする。** 単位の Pull Request はスプリントブランチへマージし、リリースはすべての単位が入った後に行う。途中の組み合わせだけを利用者へ配らない。たとえば Task 19・20 だけを配ると、旧いバージョンの `ndf lanes release` が閉じたリクエストの結果は、`ndf lanes answered` を断られ、Task 21 の新しい経路も無いので、レーンへ届かなくなる。Task 19〜21 を同じリリースに入れれば、`ndf lanes answered` を断り始めるのと同時に、閉じたリクエストを拾う経路が働く。1 つの単位にまとめないのは、Task 21 が Task 16 の起動し直しの上に足すもので、まとめると約 730 行になるためである
- **止める手が無くても先に効く変更がある。** リリースの結果の記録（Task 19〜21）、同じ会話へ返す経路（Task 26）、ほかの作業の終わりだけを待つ落ちたレーンの扱い（Task 17）は、止める手が入る前から働く
- **待つ起動が増える変更は 1 つだけある。** ほかの作業の終わりだけを待つ落ちたレーンは、起こすときに残りうる数の上限も通るようになる（Task 17）
- **会話のキャッシュの測定は最初に行う（Task 2）。** 当たらなければ、同じ会話へ返す経路（Task 22〜26）の利点がほとんど無くなるためである。止める側の部品はこの結果を待たずに進められるので、依存を付けない。止め始めるタスク（Task 32）だけは、同じ会話へ返す経路（Task 26）の後に置く。止めると決めた記録のあるレーンは Task 16 により新しい会話で起動し直すので、Task 26 が無いまま止め始めると、空きを作る停止を見送ったレーンで、使い回せるキャッシュを捨てて読み直すためである
- 中継（`domains/relay`）の変更、印の部品、リリースの記録の統合、判断の移動は、計画の数え方と独立しているので、早くから並列に進める

### 測定の進め方

設計書の「未確認のまま残ること」のうち、実装の工程で行うとしている 2 つを測る。結果は、それぞれの単位の Pull Request の本文に書く。

| | 子を止めて続けた会話のキャッシュ（Task 2） | 再開の 3 経路の所要時間（Task 26） |
| --- | --- | --- |
| 確かめること | 同じアカウントで、ラッパーが子を止めてから寿命の内に `claude --resume <ID> <1 行>` で続けた会話が、キャッシュに当たるか | 同じ会話へ返す・失効後に同じ会話を `--resume` で続ける・新しい会話で始める、の 3 つで、再開までの秒がどう違うか |
| 手順 | 今の回答の渡し方（`ndf relay answer --tool-use-id`）で、質問を開いた会話へ回答を渡す。直前の応答からの間隔を、2 分・15 分・40 分の 3 通りにする。アカウントが変わっていないことも確かめる | 経路ごとに 3 回ずつ、同じ開始点（再開のコマンドを打つ直前）から、同じ終点（最初の `ndf progress next` の結果を読む呼び出し）まで測る。同じ会話へ返す経路の開始点は `ndf relay answer --continue` の直前に書く `standby_tried`（`sending`）の時刻、新しい会話の経路は起動の直前に書く `standby_tried`（`launching`）の時刻とする。失効後の `--resume` は製品の経路に無いので、測定のスクリプトが時刻を残してすぐに `claude --resume <ID> <1 行>` を打つ。予約を書くまでの時間は、3 経路とも含めない |
| 読む値 | 続けた後の最初の応答の `cache_read_input_tokens` と、直前の応答の文脈の大きさ（入力・書き込み・読み出しの合計） | 秒と、終点までの呼び出しの `usage` |
| 当たりか・良いかの判定 | 読み出しが直前の文脈の 0.9 倍以上なら当たり（設計書の実測 M2 と同じ） | 同じ会話へ返す経路の中央値が、新しい会話で始める経路より遅くない |
| 完了の条件 | 3 通りとも当たった。渡した 1 行の利用者の発言が、同じ会話の記録のファイルに、続けた後の最初の応答より前にある（渡した 1 行が、続けた会話への入力として受け取られたことの確かめ）。条件・間隔・値・判定を表にして Pull Request の本文に書いた | 9 回の値と中央値を表にして Pull Request の本文に書いた |
| 外れたとき | **1 つでも外れたら、単位「会話のキャッシュの測定」の Pull Request をマージせず、人へ戻す。** 人が決めるのは、決定 10（キャッシュが生きている間は同じ会話へ返す）を見直すかである。単位「続きの 1 行を入力するラッパーの手」はこの単位のマージを待つので、見直しの前には始まらない | 単位「同じ会話へ返す経路」の Pull Request をマージせず、人へ戻す。人が決めるのは、決定 10 の経路の選び方を見直すかである。単位「止める手の配線」はこの単位のマージを待つので、見直しの前には止め始めない |

15 分と 40 分を入れるのは、キャッシュの寿命が 5 分か 1 時間のどちらで効いているかを見分けるためである。

### Task 1: 変えない振る舞いを縛る退行テスト

- **対象ファイル:** `tests/progress/test_plan_run_standby_kept.py`
- **変更内容:** 今のコードで通るテストとして、次を縛る。止めると決めた記録の無い待機レーンは残りうる数に 1 本と数える。開発ループの行・一時レーン・計画の外のラッパー・承認ゲートでない質問を待つ行は稼働中に数える。中止の起動は上限で待たない。待機を出る手は稼働中の数の上限だけを通り、開いた質問への回答は同じ会話へ返す
- **補足:** 受け入れ条件には当てない。以降のどのタスクでも、このテストを落とさない
- **満たす受け入れ条件:** 無し
- **進め方:** 今のコードで通ることを確かめてから次へ進む（変えない振る舞いを縛るテストなので、失敗から始めない）

### Task 2: 測定: 子を止めてから寿命の内に続けた会話が、キャッシュに当たるかを確かめる

- **対象ファイル:** `issues/4982/measure-resume.py`（根）
- **変更内容:** 会話の記録を読み、指定した時刻の後の最初の応答の `cache_read_input_tokens`・`cache_creation_input_tokens`・`input_tokens` と、直前の応答の文脈の大きさを JSON で出すスクリプトを置き、それで 1 回測る。測り方と完了の条件は、下の「測定の進め方」にある
- **補足:** モジュールマップに無いファイルを足すのは、設計書の実測を測り直せるように置いた `measure-waits.py` と同じく、PR の本文に書いた値へ辿り直すためである
- **満たす受け入れ条件:** 無し
- **進め方:** スクリプトは、作った会話の記録 2 件（当たりと外れ）を読ませて値を確かめる。製品のコードではないのでテストファイルは足さない。測定そのものは実機で行う

### Task 3: 止めると決めた記録と回復の試行を、契約に足して畳み込む

- **対象ファイル:** `contracts/workflow/progress.json`、`src/ndf/progress/lane/types.py`、`src/ndf/progress/lane/fold.py`、`tests/progress/test_lane_fold_dispatch.py`
- **変更内容:** 詳細設計書の「事象と畳み込み」の全部。事象 `standby_parked`・`resume_retried`、`standby_left` の `handover`、`standby_returned` の `cause` の値 `replaced`・`busy`、`release_recorded` の書き込み元 `organizer`。キーの無い回答を `@<番号>` で積む形への変更と `LaneRow.progress` も含む。あわせて、後のタスクが使う `standby_tried` の `outcome` の値 `sending`・`refused` と任意の欄 `cause` を契約に足し、`PlanView.standby_tries` に `cause` を残す
- **補足:** `standby_tried` の変更は詳細設計書では `_write_tried` の行にある。契約を触る単位を 1 つにして後の単位を並列に流すため、ここへ寄せる
- **満たす受け入れ条件:** 無し
- **進め方:** 詳細設計書の観点の失敗するテスト → 契約と畳み込み → 整理

### Task 4: 会話を使い回せるかを一覧に載せ、静かさの判定を 1 か所にする

- **対象ファイル:** `src/ndf/domains/relay/observe.py`（`NO_ACTIVITY`・`conductor_activity`・`_turn`・`replied_launch`）、`src/ndf/domains/relay/signals.py`（`write_activity`）、`src/ndf/domains/hooks/guards/relay_mark.py`（`_write_stop`）、`contracts/limits/cache.wake.json`、`contracts/schemas/io/relay.result.schema.json`、`src/ndf/progress/lane/liveness.py`（`quiet`・`_idle_for`）、`tests/domains/relay/test_relay_observe.py`、`tests/domains/hooks/test_relay_mark.py`、`tests/progress/test_lane_liveness.py`
- **変更内容:** `ndf relay ls --activity` の行に `reusable` を足す。会話の末尾は 1 回だけ読む。`liveness.quiet`（応答が終わり、背景の作業が 0 件）を取り出し、`_idle_for` も同じ式にする。今の起動が自分の応答を終えたかを見分けるため、Stop の hook の記録に起動の ID を足し、今の起動の ID と同じときだけ `replied_launch` に載せる
- **補足:** 結果のスキーマ `relay.result.schema.json` はモジュールマップに無いが、一覧の行の項目を定めているので足す
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（余白の境の時刻で偽・応答中は null・末尾の読み取りが 1 回・子を切り替えた後は、前の子の応答や背景の作業の終わりがあっても `replied_launch` が null）→ 実装 → 整理

### Task 5: 止める直前に、リレーハブがプロセス ID と静かさを照合する

- **対象ファイル:** `src/ndf/contracts/named_cap.py`、`src/ndf/domains/relay/hub.py`（`STOP_CHECKED`・`REPLACE_CHECKED`・`RESENT_KINDS`・`_guard`・`handle`・`stop`・`spawn`・`_checked_kill`・`_replace_ready`・`_carries_cap`・`is_replace`）、`src/ndf/domains/relay/cli.py`（`OWN_OPTIONS`・`OWN_FLAGS`・`_hub`・`_stop_one`・`_parser`・`_spawn_flags_error`）、`contracts/schemas/io/relay.args.schema.json`、`docs/contracts/commands.md`、`tests/domains/relay/test_relay_hub_checked.py`
- **変更内容:** `ndf relay stop` と置き換えの起動（`spawn --replace`）に `--pid`・`--idle` を足す。指定があれば照合つきの種別 `stop-checked`・`replace-checked` で頼み、違えば `replaced`・`busy` で断る。指定が無ければ今と同じに動く。照合から tmux の停止までは、ラッパーが子を切り替えるときと同じ排他（`STOP_LOCK`）を持つ。子を切り替えた直後の、まだ応答の無い会話は、一覧の `replied_launch` が null であることで見分ける。`ls --activity` の説明に `reusable` を足す
- **補足:** 公開の引数が変わるので、引数のスキーマと、`ndf check --write-spec` が作る `commands.md` を足す。`test_relay_cli.py` は 903 行あり、行数の検査の上限 1,000 に近いので、新しいテストファイルに書く
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（プロセス ID の違い・応答中・背景の作業・状態を読めないときは tmux を打たない。照合の後に同じ名前の再起動が来ても、止めるのは照合したプロセスだけ。照合の後にラッパーが子を切り替えようとしても切り替わらず、先に切り替えていれば `busy` で止めない）→ 実装 → 整理

### Task 6: 止める手と置き換えの依頼に、照合の指定を付けられるようにする

- **対象ファイル:** `src/ndf/progress/lane/launch.py`（`Guard`・`Seat`・`stop`・`replace`・`read_spawn`）、`tests/progress/test_lane_launch.py`
- **変更内容:** `Guard(pid, idle)` を足し、`stop`・`replace` が `--pid`・`--idle` を付ける。断り `replaced`・`busy`・`changed` を `refused` として読む。印の欄 `fences` と、ラッパーの名前の欄 `running` は Task 31 で足す
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（`guard` の有無で引数が変わる・知らない断りは失敗）→ 実装 → 整理

### Task 7: 止める直前に、リレーハブが書き込みの印と、数えたラッパーが動いているかを照合する

- **対象ファイル:** `src/ndf/domains/relay/hub.py`（`_fenced`・`stop`）、`src/ndf/domains/relay/cli.py`（`OWN_OPTIONS`・`_hub`・`_parser`・`_spawn_flags_error`）、`contracts/schemas/io/relay.args.schema.json`、`docs/contracts/commands.md`、`tests/domains/relay/test_relay_hub_fence.py`
- **変更内容:** `ndf relay stop` に `--fence <印の名前>=<値>` と `--running <名前>`（どちらも繰り返せる）を足す。`--running` には、足りない本数を数えたときに動いていたラッパーの名前をすべて付ける。印のロックを待たずに占有で取り、値が同じで、付けた名前がすべて動いているときだけ、占有を持ったまま tmux を止める。ほかは `changed` で断る。総数でなく名前で比べるのは、1 本が終わる間に別の 1 本が増えると、空きができても総数が変わらないためである。印のファイルの場所は要求から受け取らず、ハブが `machine.fence_file` で名前から決める。ファイルは、作らずに、シンボリックリンクをたどらずに開く
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（値の違い・書き込みの途中では止めない。名前の代わりにパスを渡しても、索引に無い計画の名前を渡しても断り、指した先を開かない。印がシンボリックリンクでも断り、どこにもファイルが増えない。数えたラッパーが 1 本終わり、別の 1 本が増えて総数が同じときも止めない。止めている間に始めた書き込みは、停止が返るまで待つ）→ 実装 → 整理

### Task 8: 計画を書く前に必ず変わる印の部品を作る

- **対象ファイル:** `src/ndf/progress/lane/__init__.py`（`Fence`・`FenceBusy`・`FENCE_DIR`・`fence_path`・`plan_write`・`fence_of`・`drop_fence`）、`src/ndf/progress/lane/machine.py`（`ROOM_FENCE`・`fence_file`）、`tests/progress/test_lane_plan_write.py`
- **変更内容:** 詳細設計書の「停止と計画の書き込みの直列化」の部品。印の名前から場所を決める `fence_file` も、書く側と同じ関数（`fence_path`）で作る。`plan_write` は印を変えてからトランザクションを始める。保存先が PostgreSQL なら印に触れない
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（書き込み同士は待ち合わない・例外で抜けても印は変わったまま・占有の間は待ち、`deadline` があれば締め切り切れ・`wait` が偽なら `FenceBusy`・ロックのファイルが消されていれば開き直す）→ 実装 → 整理

### Task 9: 計画の排他を取る書き込みを、すべて印つきで開く

- **対象ファイル:** `src/ndf/progress/plan/release_shared.py`（`plan_write_conn`）、`src/ndf/progress/plan/run.py`（`report`・`withdraw`・`release_touches`・`order_overlap`・`lift_order`・`deliver`・`_delivered`・`record_delivery`・`complete`・`assign_idle`）、`src/ndf/progress/plan/run_leave.py`（`_deliver_leave`・`_launch_leave`・`_pending_try`・`_record_received`・`leave_standby`・`_reserving`・`_give_back`）、`src/ndf/progress/plan/release_settle.py`（`_settling`）、`src/ndf/progress/plan/release_assemble.py`（`_open_in`・`_write_started`・`_write_dispatched`・`_reassemble`）、`src/ndf/progress/plan/cli.py`（`_record_request_answer`・`_idle_set`・`_dispatch`・`_instruct`）、`src/ndf/progress/plan/idle.py`（`_record`）、`src/ndf/progress/plan/keep.py`（`_open_run_down`・`_replace_run_down`）、`src/ndf/progress/plan/touches.py`（`compare_overlaps`・`_compare_body`）、`src/ndf/progress/gate/release.py`（`_open_request`・`_reissue`）、`src/ndf/progress/gate/answering.py`（`_answer_locked`・`_post_then_commit`）、`src/ndf/progress/gate/finishing.py`（`_append_reopen`）、`src/ndf/progress/gate/rechecking.py`（`_send_back`・`_reopen_unbound`）、`src/ndf/progress/run.py`（`append`・`_complete`）、`src/ndf/progress/run_view.py`（`_border_hold`・`choose_phase`・`note_drift_review`）、`tests/progress/conftest.py`、`tests/progress/test_plan_write_sites.py`
- **変更内容:** `lane.lock_plan` を通る書き込みのトランザクションを、`lane.plan_write` で開く形へ替える。`touches.record_touches` だけは替えない。`_dispatch` と `release_shared.plan_conn` は読むだけの呼び出しも通るので、書くときだけ印つきで開く（読むだけで印が変わると、止める手が無駄に見送られる）。スプリントの側から行を書く経路（`gate/`・`run.py`・`run_view.py`）は、計画の ID を `lane.sprint_row` で先に読んでから開き、計画に載っていないスプリントでは今のまま開く
- **補足:** 書き込み元のファイルは、詳細設計書の「印を書き換える書き込み」が「計画の排他を取る書き込みのすべて」と定めているが、モジュールマップには挙がっていない。`lock_plan`・`table._append`・`table.open_request`・`table.close_request` の呼び出しを検索して挙げた
- **満たす受け入れ条件:** 無し
- **進め方:** `conftest.py` で `lock_plan` を包み、SQLite で `plan_write` の外から呼ばれたら落ちるようにする（`record_touches` は除く）。落ちた箇所を替え、最後に既存のテストをすべて通す。これで下の一覧に漏れた箇所も見つかる

### Task 10: 記録が有効か・待ちが残るか・回復の途中かを判定する

- **対象ファイル:** `src/ndf/progress/lane/waits.py`（`Recovery`・`park_of`・`plain_question_open`・`recovery_of`・`standby_of`）、`tests/progress/test_lane_waits_park.py`
- **変更内容:** `park_of`・`plain_question_open`・`recovery_of` を足し、`standby_of` に `running_pid` と、有効な記録の待ちを足す。旧いリリースの待ち（`legacy_releases`・`handover_of`）は Task 21 で足す
- **満たす受け入れ条件:** 無し
- **進め方:** 詳細設計書の観点の失敗するテスト（同じ行で 2 つ目の待機の受領の直後に落ちたときは、2 つ目の受領が回復の起点になる、を含む）→ 実装 → 整理。記録が 1 件も無いレーンの結果が今と同じことを Task 1 のテストで確かめる

### Task 11: 止めたと確かめたレーンと、回復を打ち切ったレーンを数から外す

- **対象ファイル:** `src/ndf/progress/lane/machine.py`（`Parked`・`PlanLanes`・`Count`・`lanes_of`・`stopped_seats`・`count`・`held_seats`・`machine_seats`・`machine_count`・`admitted`・`recounted`）、`contracts/limits/parallel-run.launch.json`、`src/ndf/progress/plan/status_view.py`（`machine_waits`）、`src/ndf/progress/plan/idle.py`（`free_of`）、`contracts/schemas/io/lanes.result.schema.json`、`tests/progress/test_lane_machine_parked.py`、`tests/progress/test_lane_machine.py`、`tests/progress/test_plan_run_deliver.py`
- **変更内容:** `count` が一覧（読めなければ None）を受け、記録が有効でラッパーが動いていないレーンを残りうる数から、打ち切ったレーンを両方の数と `held` から外す。`metrics.machine` に `stopped` を足す。`dormant` の欄は Task 17 で足す
- **補足:** `test_lane_machine.py` は 982 行で足せないので、足すテストは新しいファイルに書き、`count`・`held_seats` を直接呼ぶ今のテストは引数だけを直す。`lanes.result.schema.json` は `ndf lanes status` の項目を定めているので足す
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（記録だけでは引かない・一覧が None なら引かない・プロセス ID の違うラッパーが動けば記録を無いものと扱う・`standby` は止めたレーンを含んだまま）→ 実装 → 整理

### Task 12: 空きの要求を書き、足りない本数を数える

- **対象ファイル:** `src/ndf/progress/lane/machine.py`（`ROOM_PATH`・`room_fence`・`_admit_lock`・`admit_lock`・`admitted`・`recounted`・`shortage`・`expected_stops`・`write_room`・`read_rooms`・`consume_room`）、`tests/progress/test_lane_machine_room.py`
- **変更内容:** 空きの要求のファイルの読み書きと、空きの要求の印（まだ無ければ、最初に要求を書くか値を読むときに作る）、`shortage`・`expected_stops` を足す。`admitted` は、通した起動の分だけ要求を減らし、稼働中の数の空きが要求の和より小さくなれば印を変える
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（印のファイルが無い状態から最初の要求を書くと印ができ、読んだ値で照合が通る・同じ本数の上書きでは印が変わらない・減るか消えると変わる・稼働中の数に空きが無ければ、残りうる数が上限を超えていても不足は 0・停止を打ち切ったレーンは止める見込みに入れない・古いファイルと壊れたファイルは飛ばす）→ 実装 → 整理

### Task 13: 残りうる数の上限だけで待つ起動の本数を数えて書く

- **対象ファイル:** `src/ndf/progress/plan/run_room.py`、`tests/progress/test_plan_run_room.py`
- **変更内容:** `waiting_starts`・`short_of_seat`・`publish`。この時点では観測から呼ばない（呼ぶのは Task 32）
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（稼働中の数の空きを超えて数えない・`machine-lanes` で待つ起動は数えない・空きが必要な手だけを、打つ順に割り当てて見分ける・排他を取れなければ書かずに戻る）→ 実装 → 整理

### Task 14: 止めたレーンを停滞として知らせず、状態を表示する

- **対象ファイル:** `src/ndf/progress/lane/liveness.py`（`Materials`・`judge_lanes`・`classify`）、`src/ndf/progress/plan/run.py`（`_judge`・`_recovering`・`snapshot_of`）、`src/ndf/progress/plan/status_view.py`（`_lane_items`・`status_of`）、`contracts/schemas/io/lanes.result.schema.json`、`tests/progress/test_plan_held_status.py`
- **変更内容:** 記録が有効なレーンの生死の判定を `parked`（停滞でない）にし、再開の指示は `done` と分類する。`ndf lanes status` のレーンの行に `parked`（`stopping`・`stopped`）を載せる
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（止めたレーンは停滞にならない・中止の計画の分類は今の順・一覧を読めなければ `stopping`）→ 実装 → 整理

### Task 15: 起動し直しと回復で会話へ渡す文を組む

- **対象ファイル:** `src/ndf/progress/plan/deliver.py`（`_resume_line`・`leave_line`・`recovery_line`）、`tests/progress/test_plan_deliver.py`
- **変更内容:** 回答も結果も無く閉じたリクエストを「取り下げられた質問」の欄にキーだけ載せる。`leave_line` に、受領の引数へ足す `extra` を通す。受領の後の回復に使う `recovery_line`（受領のコマンドを付けない）を足す
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（回答と取り下げが混じる・`returned` で閉じたものは取り下げの欄・開発ループは引き継ぎが先頭）→ 実装 → 整理

### Task 16: 止めたレーンを、上限の判定を通して新しい会話で起動し直す

- **対象ファイル:** `src/ndf/progress/plan/run_standby.py`（`leave_targets`・`_standby_item`・`covered_requests`）、`src/ndf/progress/plan/run_acts.py`（`Leave`）、`src/ndf/progress/plan/run_leave.py`（`_leave_of`・`_act_body`・`_reserve`・`_launch_leave`・`leave_standby`・`_return_reservation`）、`src/ndf/progress/plan/run_decide.py`（`_leave_acts`・`_launches`・`_after_leave`）、`src/ndf/progress/plan/run.py`（`LANES_REVISION`）、`tests/progress/test_plan_run_relaunch.py`、`tests/progress/test_plan_run_revision.py`
- **変更内容:** 記録が有効なレーンは続きの起動に固定し、返送と `/goal` の入れ直しをしない。止めたと読めたレーンは残りうる数の上限も通す。止めている途中は、`Guard` で照合する置き換えにする。入力の先頭に `/goal` の行を付ける。`replaced`・`busy` は予約を戻し、失敗に数えない。`Leave` に `parked`・`stopped`・`pid`・`handover`・`rested` を足す（`rested` は静かなラッパーの最後の応答の時刻で、Task 25 が使う）。`LANES_REVISION` を 4 にする
- **補足:** `leave_targets`・`_standby_item`・`covered_requests`（詳細設計書の `_covered_requests`）は、詳細設計書では `run.py` から `run_leave.py` へ移すことになっているが、今のコードでは `plan/run_standby.py` に移し終わっている。移す目的（`run.py` を行数の上限に収める）は済んでいるので、今ある場所で変える
- **満たす受け入れ条件:** 4982:2・4982:5・4982:6・4982:8
- **進め方:** 止める手はまだ無いので、記録 `standby_parked` をテストで書いて始める。失敗するテスト（上限なら待ち、空けば 1 回だけ起動・失敗は回数で打ち切って知らせる・設計承認とリリース承認のそれぞれで、リクエストが閉じていても起動の失敗の後に稼働中へ残らない・レーンが 1 本だけの計画で受領の前に落ちても同じ予約を打ち直す・予約の後に登録簿の行が消えても別の計画が上限を超えない）→ 実装 → 整理

### Task 17: ほかの作業の終わりだけを待つ落ちたレーンを、待ちが解けるまで起こさない

- **対象ファイル:** `src/ndf/progress/lane/machine.py`（`PlanLanes`・`lanes_of`・`stopped_seats`・`count`）、`src/ndf/progress/plan/run_standby.py`（`leave_targets`）、`src/ndf/progress/plan/run.py`（`snapshot_of`）、`tests/progress/test_plan_run_dormant.py`
- **変更内容:** `dormant` の分類を `lanes_of` だけで行う（保存先が SQLite で、記録が無く、残る待ちがフェーズの待ちだけ）。一覧で動いていないと読めたら、残りうる数から外し、`/goal` の入れ直しの対象からも外す。待ちが解けたら、両方の上限を通して 1 回だけ起動する
- **補足:** 数から外すことと、上限を通して起こすことを同じタスクに入れる。片方だけでは、数えていない claude が上限を通らずに増える
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（PostgreSQL の計画と、承認の待ちが残るレーンは今のとおり入れ直す・一覧を読めなければ今のとおり扱う・残りうる数が上限いっぱいなら `machine-total` で待つ）→ 実装 → 整理

### Task 18: リリースの結果を書く処理を 1 つにまとめる

- **対象ファイル:** `src/ndf/progress/plan/release_shared.py`（`record_results`・`return_requests`）、`src/ndf/progress/plan/release_settle.py`（`_record`）、`tests/progress/test_plan_release_settle.py`
- **変更内容:** `release_settle._record` と `release_shared.return_requests` に重なる書き込みを `record_results` に移す。振る舞いは変えない
- **満たす受け入れ条件:** 無し
- **進め方:** 既存のテストが通ることを保って移し、`record_results` の観点のテストを足す

### Task 19: `ndf lanes release` だけでリリースの結果を記録する

- **対象ファイル:** `src/ndf/progress/plan/__init__.py`（`record_release`）、`src/ndf/progress/plan/release_answer.py`（`conflicts`）、`src/ndf/progress/plan/cli.py`（`_cmd_release`・`_cmd_answered`）、`skills/development-workflow/references/parallel.md`、`tests/progress/test_plan_release_record.py`、`tests/progress/test_plan.py`、`tests/progress/test_run_hold.py`
- **変更内容:** 結果を記録した時点ではリクエストを閉じず、結果とキー付きの回答を書く。打ち直しは、食い違いが 1 件でもあれば全体を断り、無ければ結果の無いリクエストにだけ書く。リリースのリクエストがあるスプリントへの `ndf lanes answered` は断る。同じ変更で、手順書の「まとめたリリース」を、`ndf lanes release` だけで結果を記録する手順に直し、`ndf lanes answered` を打つ手順 4 を外す。断られるコマンドを案内する手順を残さないためである
- **補足:** `test_plan.py` は 1,000 行ちょうどで足せないので、足すテストは新しいファイルに書き、リクエストが閉じることを確かめている今のテストは新しい振る舞いへ直す。`plan/__init__.py` は 992 行なので、足す処理は `release_shared.py`・`release_answer.py` に置く
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（設計書の「決定 6（届け方）」「決定 6（打ち直し）」の行）→ 実装 → 整理

### Task 20: 承認ゲートの側の記録を、新しい形にそろえる

- **対象ファイル:** `src/ndf/progress/plan/release_shared.py`（`close_rejected`）、`src/ndf/progress/gate/release.py`（`take_reply`）、`src/ndf/progress/gate/answering.py`（`_reject_release`）、`tests/progress/gate/test_gate_release.py`
- **変更内容:** リリースの回答の冪等のキーを `lanes:<リクエストのキー>` にする。会話で直接変更を要求したときだけ、結果を書いてリクエストを閉じる（`close_rejected`）
- **補足:** Task 19 で `record_release` がリクエストを閉じなくなるので、閉じる経路を保つこのタスクは同じ単位に入れる
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（同じ結果を 2 回書かない・外のオーガナイザーは今のキー・記録済みの `rejected` を適用した回答では閉じない）→ 実装 → 整理

### Task 21: 旧いバージョンで記録したリリースの結果を、1 回だけレーンへ届ける

- **対象ファイル:** `src/ndf/progress/lane/waits.py`（`legacy_releases`・`handover_of`・`standby_of`）、`src/ndf/progress/plan/run_standby.py`（`_standby_item`）、`src/ndf/progress/plan/run_leave.py`（`_reserve`・`_launch_input`）、`tests/progress/test_plan_run_legacy_release.py`
- **変更内容:** 旧いバージョンが結果を持って閉じ、レーンがまだ受け取っていないリクエストを、解けた承認の待ちとして待機を出る手へ渡す。対応するキーの無い回答の番号を `handover` として予約に載せ、受領でその 1 件だけを外す
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（設計書の「決定 6（旧いバージョン）」の行）→ 実装 → 整理

### Task 22: ラッパーが、質問の開いていない会話へ続きの 1 行を渡す

- **対象ファイル:** `src/ndf/domains/relay/signals_attempts.py`（`ANSWER_FEATURES`・`write_answer`・`withdraw_answer`・`note_sending`・`note_passing`・`note_entered`・`forget_key`・`key_state`・`processing`・`prune_keys`）、`src/ndf/domains/relay/switch_decide.py`（`decide`）、`src/ndf/domains/relay/wrapper_answer.py`、`src/ndf/domains/hooks/main.py`（`_session_start`）、`tests/domains/relay/test_relay_answer_continue.py`、`tests/domains/relay/test_relay_answer_keys.py`
- **変更内容:** ラッパーの見回りが、質問の無い会話でも続きの要求を実行するようにする。`switch_decide.decide` は今、質問が開いているときだけ `answer` の手を作るので、質問が無く続きの要求の行がある分岐を足し、同じ `answer` の手を返す。`AnswerSteps._answer_line` は今、質問が無い見回りで読んだ要求を消すので、続きの要求は消さずに行を返す。`AnswerSteps` に `continue` の手を足す。入力済みか・質問が開いていないか・子が静かか・キャッシュが生きているかを、子を止める前に排他の中で確かめ、そろえば子を止めて同じ会話を 1 行で続ける。入力済みかは、予約のキーごとに 1 つ置く入力の記録だけで決め、試行の正本と `answer-result.json` には書かない。入力の記録は、子を止める前と、1 行を付けた子を起動する直前に書く。ラッパーが途中で終わっても、子を起動する前なら入力されていないと決め、起動した後かもしれなければ入力済みと同じに扱って送り直さない。最後の更新から 14 日を過ぎた記録は、SessionStart の片付けで消す。保存先を調べるのは、前回から 1 日以上たったときだけにする。期限の切れた記録は、その後の最初のセッションの開始で消える。それ以外の開始では、前回調べた時刻を確かめるだけである。要求に載ったラッパーのプロセス ID が自分と違えば入力しない。`ANSWER_FEATURES` に `continue` を足す
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（質問の無い会話で続きの要求を書き、ラッパーの通常の見回りを通すと 1 行が入る・質問も要求も無い見回りは今と同じ手・同じ予約のキーは 2 回入力しない・残った試行が 100 件あっても、入力済みかを確かめるために読むのは 1 ファイル・前のラッパーに宛てた要求は入力しない・子を起動する直前の記録のままラッパーが終われば、送り直さない・子を起動する前の記録のまま終わったときだけ、入力されていないと読む・読んだ後に要求が取り下げられるか別の要求に替われば、入力の記録を書かず子も止めない・子の切り替えの直後で今の起動の応答が無ければ断る・子の終わりを確かめられなければ、会話を続けずに失敗を記録する・保持期限を過ぎた記録だけを消す・前回の片付けから 1 日たっていなければ保存先を調べない・片付けの期限の後に複数のセッションが始まっても、保存先を調べるのは 1 つだけ・要求を消せずに子を残したら、起動の記録を元に戻し、次の見回りで入力できる・応答中、質問が開いている、キャッシュの失効のときは子を止めない）→ 実装 → 整理

### Task 23: `ndf relay answer --continue` を足す

- **対象ファイル:** `src/ndf/domains/relay/cli.py`（`_parser`・`_answer`・`_answer_args_error`・`_wait_result`・`_answer_outcome`）、`contracts/schemas/io/relay.args.schema.json`、`contracts/causes/busy.json`、`contracts/causes/question_open.json`、`docs/contracts/commands.md`、`docs/contracts/exit-codes.md`、`tests/domains/relay/test_relay_cli_continue.py`
- **変更内容:** `--continue <予約のキー>`（`--tool-use-id` と排他）と `--attempt <試行 ID>`・`--pid <ラッパーのプロセス ID>` を足す。後ろの 2 つは、1 行を送る形では必須で、取り下げる形（`--withdraw`）では付けられない。対応しないラッパーには要求を書かずに `unsupported` を返す。原因 `busy`・`question_open` を区別して返す
- **補足:** 原因のコントラクト 2 件と生成物は、CLI が返す原因と引数が増えるので足す（モジュールマップに無い）
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（引数の組み合わせの断り・旧いラッパー・`failed` の詳細ごとの原因）→ 実装 → 整理

### Task 24: 待機を出る手から、続きの 1 行を打つ

- **対象ファイル:** `src/ndf/progress/plan/deliver.py`（`continue_line`・`to_wrapper`・`withdraw_attempt`）、`src/ndf/progress/plan/run_acts.py`（`Leave`）、`src/ndf/progress/plan/run_leave.py`（`_deliver_leave`・`_pending_try`・`_write_tried`・`_launch_leave`・`_key_held`）、`src/ndf/progress/plan/leave_probe.py`（`Probe`）、`src/ndf/domains/relay/leave_probe.py`、`tests/progress/test_plan_run_leave_continue.py`
- **変更内容:** `route` が `continue` の手で、試行 ID を記録してから CLI を打つ。確定して入らなければ、同じ予約のまま照合つきの続きの起動へ進む。進む直前に、前の試行も含めて予約のキーを照合し（`_key_held`）、入力済みか処理の途中なら起動せずに待つ。この時点では `continue` の経路を選ぶ側が無いので、今の動きは変わらない
- **満たす受け入れ条件:** 無し
- **進め方:** `route` が `continue` の手をテストで作って始める。失敗するテスト（入れば起動しない・`cache_expired` と `unsupported` の後の起動は 1 回で `--pid`・`--idle` が付く・`busy` では起動しない・`sending` を書けなければ CLI を打たない・`handover` があれば受領の引数に載る・旧い試行をラッパーが処理している途中なら、新しい試行が入らなくても置き換えの依頼は 0 回・`to_wrapper` と `withdraw_attempt` の引数が、そのまま CLI の解析器を通る）→ 実装 → 整理

### Task 25: 中断の後に予約を引き継いだとき、続きの 1 行の結果を照合する

- **対象ファイル:** `src/ndf/progress/plan/run_leave.py`（`_check_inherited`・`_inherited_verdict`・`_settled_try`・`_in_flight`・`_received_keys`・`leave_standby`）、`tests/progress/test_plan_run_leave_inherited.py`
- **変更内容:** 詳細設計書の「予約を引き継いだときの照合」の表 1・表 2 のとおりに判定する。入力済みを受領に数えず、同じ試行を 2 回数えない。続きの起動へ切り替える前に、最新の試行だけでなく予約のキーで入力済みかを確かめ、旧い試行が入力済みなら起動しない。続きの 1 行を入力した後は、会話が動いている間だけ受領を待つ。会話が入力の後に応答を終え、背景の作業も無いのに受領が無ければ、1 行を打ち直さずに、試行を 1 回使って照合つきの続きの起動へ進む。回数が尽きれば予約を戻し、`launch_failed` で知らせる
- **満たす受け入れ条件:** 無し
- **進め方:** 表の行ごとに失敗するテストを 1 つ書き、通す。入力の後に応答を終えた会話では、応答を終えた起動が子を止める前の起動と同じなら待ち、違えば続きの起動へ進むことと、回数が尽きると予約が戻って枠が空くことを確かめる。旧い試行の入力が通った後に最新の試行を取り下げても、続きの起動が 0 回であることも確かめる。続きの 1 行を子へ渡した後、入力を記録する前にラッパーが終わった中断点から引き継ぎ、1 行が送り直されないことも確かめる。返送と続きの起動の予約の判定が今と同じことも確かめる

### Task 26: キャッシュが生きている間に解けた待ちを、同じ会話へ返す経路に切り替える

- **対象ファイル:** `src/ndf/progress/plan/run_standby.py`（`leave_targets`・`_returnable`）、`src/ndf/progress/plan/run_leave.py`（`_launch_leave`）、`tests/progress/test_plan_run_leave_route.py`、`issues/4982/measure-resume.py`（根）
- **変更内容:** フェーズの待ちとリリースの結果だけが解けた、止めていないレーンの `route` を `continue` にする。一覧の `reusable` が偽なら失効が分かっているので、`ndf relay answer` を打たず、照合つきの続きの起動へ直接進む。記録があっても `_returnable` が真なら同じ経路を選ぶ。経路が動いたら、再開の 3 経路の所要時間を同じ終点で測る。測り方は、下の「測定の進め方」にある
- **満たす受け入れ条件:** 4982:11
- **進め方:** 失敗するテスト（設計書の「11・決定 10（同じ会話へ返す）」の行を、実行から受領まで通す。一覧で失効が分かっていれば `ndf relay answer` の起動が 0 回であること、一覧の後に失効すれば断られてから続きの起動が 1 回打たれること、記録の後に停止を見送ったレーンがキャッシュを使い回すことを含む）→ 実装 → 整理 → 測定

### Task 27: 再開の指示の判断を `recovery_decide.py` へ移す

- **対象ファイル:** `src/ndf/progress/plan/recovery_decide.py`、`src/ndf/progress/plan/run_decide.py`（`Recovered`・`with_recovery`・`_lane_order`・`_instruction`・`_open_works`・`_recoveries`・`_forget`・`_settle`）
- **変更内容:** `Recovered`・`with_recovery`・`_recoveries` と、それだけが使う関数を移し、`run_decide` から同じ名前で公開し続ける。振る舞いは変えない
- **満たす受け入れ条件:** 無し
- **進め方:** テストは変えずに通す（純粋な移動。テスト駆動にしない）

### Task 28: 受領の直後に落ちたレーンを、回数を限って起こす手を作る

- **対象ファイル:** `src/ndf/progress/plan/run_recover.py`、`tests/progress/test_plan_run_recover.py`
- **変更内容:** `targets` と `resume_lane`。起動の許可 → アカウントの確認 → `resume_retried` の記録 → 起動の順に打つ。この時点では観測から呼ばない
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（上限を待つ間は回数を使わず、アカウントも確かめない・入力に起点の回答が載り受領のコマンドが無い・打ち切った区切りへの再開の指示は新しい区切りの 1 回目を書く・同じ指示では 2 回進めない）→ 実装 → 整理

### Task 29: 回復と打ち切りを、観測・判断・知らせにつなぐ

- **対象ファイル:** `src/ndf/progress/plan/run_acts.py`（`Recover`・`Act`）、`src/ndf/progress/plan/run_snapshot.py`（`Snapshot`・`with_stopped`）、`src/ndf/progress/plan/recovery_decide.py`（`_recoveries`）、`src/ndf/progress/plan/run_decide.py`（`_candidates`・`_after_launch`・`_notice_stalls`・`_withdrawable`・`_lost_stalls`・`decide`）、`src/ndf/progress/plan/run.py`（`snapshot_of`・`_perform`）、`tests/progress/test_plan_run_recovery.py`
- **変更内容:** 回復の対象と打ち切ったレーンをスナップショットに載せ、`Recover` の手を並べる。打ち切りは根拠を添えて `lane_stalled` で 1 回だけ知らせ、再開の指示 1 回で区切りを 1 つだけ進める
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（設計書の「決定 9」の 5 行。作業を始めてから落ちたレーンは回復せず停滞・終わった行の起点を次の行へ引き継がない・耐久ワークフローを起動し直しても回数が戻らない）→ 実装 → 整理

### Task 30: 止める対象と順番を選ぶ

- **対象ファイル:** `src/ndf/progress/plan/run_park.py`（`KIND_ORDER`・`targets`）、`tests/progress/test_plan_run_park.py`
- **変更内容:** 止める条件 1〜6 がそろうレーンを選ぶ純粋な関数。キャッシュを使い回せるレーンは、空きの要求があるときだけ、待ちの種類の順と最後の応答の古い順に並べて足す。保存先が SQLite でなければ空を返す
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（条件を 1 つずつ崩すと選ばない・待ちの種類で止める時点を変えない・承認ゲートの質問とフェーズの待ちを両方持つレーンは承認ゲートの質問として並ぶ）→ 実装 → 整理

### Task 31: 記録を書いてから、照合してラッパーを止める

- **対象ファイル:** `src/ndf/progress/plan/run_park.py`（`park_lane`）、`src/ndf/progress/lane/launch.py`（`Guard`・`stop`）、`tests/progress/test_plan_run_park_lane.py`
- **変更内容:** 条件を読み直して `standby_parked` を書き、計画を索引に書き、印を読み、もう一度条件を読み直してから、`--pid`・`--idle`・`--fence` を付けて停止を頼む。空きを作る停止では、空きの要求の印と、数えたときに動いていたラッパーの名前（`--running`）も付ける。停止を頼む間はどの排他も持たない。この時点では判断が止める手を出さない
- **満たす受け入れ条件:** 無し
- **進め方:** 失敗するテスト（記録の後に中断した再実行が同じラッパーを止める・記録の後に回答、新しい質問、行の進みがあれば止めない・`replaced`・`busy`・`changed` は失敗に数えない・空きを作る停止は 2 計画で合わせて 1 本・数えたラッパーの名前が `launch.stop` を通ってハブへの要求に載る・数えた後に別のレーンが終わって不足が解消すれば、中止用のラッパーが増えて総数が同じでも止めず、会話を残す）→ 実装 → 整理

### Task 32: 止める手を出し始める

- **対象ファイル:** `src/ndf/progress/plan/run_acts.py`（`Launch`・`Leave`・`Recover`）、`src/ndf/progress/plan/run_decide.py`（`_launches`・`_candidates`・`_after_launch`・`_fail`）、`src/ndf/progress/plan/run.py`（`NOTICE_REASONS`・`snapshot_of`・`observe`・`launch_lane`・`_indexed_until_done`・`advance`）、`tests/progress/test_plan_run_park_flow.py`
- **変更内容:** 止める対象をスナップショットに載せ、`Launch(halt=True, park=…)` の手として並べる。待ちがすべて解けたレーンには止める手を作らず、待機を出る手だけを作る。別のレーンの止める手があれば、空きを待つ手だけをその後に並べ、今の空きで打てる再開・受領の照合・回復は先に並べる。観測の後に空きの要求を書き、耐久ワークフローの終わりに空きの要求と計画の印を消す。知らせ `halt_failed` の文を、待機レーンにも読める形にする
- **満たす受け入れ条件:** 4982:1・4982:3・4982:4・4982:9・4982:10
- **進め方:** 失敗するテスト（待ちの種類ごとに、キャッシュの失効で止まり停滞を知らせない・PostgreSQL の計画では空きを作るためにも止めない・記録の後、停止の後、予約の後、起動の後のそれぞれで中断しても次の読み直しが続きを打つ・1 つ目の回答の後に 2 つ目の承認ゲートを待つレーンも止まる・表の D-1〜D-4・止める手があっても、空きの足りている再開と受領の照合が先に打たれる・空きの要求の印が無い状態から、空きを作る最初の停止が通る）→ 実装 → 整理

### Task 33: 確定仕様・手順書・用語集を、実装と同じ規則で書き直す

- **対象ファイル:** `docs/specifications/ndf-parallel-machine-plan-limit.md`（根）、`docs/specifications/ndf-parallel-plan-phases-and-idle-list.md`（根）、`docs/specifications/ndf-parallel-resume-lost-lanes.md`（根）、`docs/specifications/ndf-reading-check-before-approval-gate.md`（根）、`skills/development-workflow/references/parallel.md`、`skills/development-workflow/references/parallel-checks.md`、`docs/glossary/glossary.json`（根）、`docs/glossary.md`（根）、`docs/glossary/ndf-parallel.md`（根）
- **変更内容:** 「待機レーンの claude は止めずに残す」の記述、数え方、生死の判定を書き直す。手順書の「まとめたリリース」は Task 19 で直してあるので、ここでは実装と合うかだけを読み合わせる。用語集の「待機レーン」「待機中のレーンの一時停止」「一時停止中のレーンの再開」から、まだ実装していないという注記を外す
- **補足:** `ndf-parallel-resume-lost-lanes.md` と `ndf-reading-check-before-approval-gate.md` は設計書の一覧に無いが、`ndf lanes release` の後に `ndf lanes answered` を打つと書いているので足す
- **満たす受け入れ条件:** 4982:7
- **進め方:** テスト駆動にしない（文書で、文言を照合するテストは書かない決まりのため）。`machine.py`・`waits.py`・`liveness.py`・`run_park.py` と読み合わせる。用語集の 2 ファイルは `ndf records glossary render` で作り直す

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 事象と畳み込み | Task 1・3 | 無し | 390 | 1 | 無し | 1 |  |
| 会話のキャッシュの測定 | Task 2 | 無し | 120 | 1 | 無し | 2 |  |
| 会話の状態の読み口 | Task 4 | 無し | 240 | 1 | 無し | 3 |  |
| プロセスと静かさを照合する停止 | Task 5・6 | 無し | 450 | 2 | 会話の状態の読み口（今の起動が応答を終えたかを、一覧の replied_launch で照合する） | 8 |  |
| 印を照合する停止 | Task 7 | 無し | 260 | 3 | プロセスと静かさを照合する停止（照合つきの停止の種別と _guard に、印の照合を重ねる）、計画の書き込みの印（印の場所を fence_file で決める） | 13 |  |
| 計画の書き込みの印 | Task 8 | 無し | 300 | 1 | 無し | 4 |  |
| 印つきの書き込みへの切り替え | Task 9 | 無し | 260 | 2 | 計画の書き込みの印（切り替え先の plan_write を使う） | 9 |  |
| 記録と待ちの判定 | Task 10 | 無し | 350 | 2 | 事象と畳み込み（畳み込んだ記録 parks・resumes と行の進みを読む） | 10 |  |
| 止めたレーンの数え方 | Task 11 | 無し | 380 | 3 | 記録と待ちの判定（park_of・recovery_of・standby_of の結果で数える） | 14 |  |
| 空きの要求 | Task 12・13 | 無し | 470 | 4 | 止めたレーンの数え方（不足を、新しい残りうる数と stopped_seats から数える）、計画の書き込みの印（空きの要求の印を、計画の印と同じロックと書き方の部品で作る） | 16 |  |
| 生死の判定と表示 | Task 14 | 無し | 230 | 4 | 止めたレーンの数え方（止まったかを stopped_seats で決めて表示する） | 17 |  |
| 起動し直しの入力の文 | Task 15 | 無し | 180 | 1 | 無し | 5 |  |
| 止めたレーンの起動し直し | Task 16 | 4982:2・4982:5・4982:6・4982:8 | 380 | 4 | 止めたレーンの数え方（起動の許可が、止めたレーンを引いた残りうる数で判定する）、プロセスと静かさを照合する停止（止めている途中の置き換えに Guard を付ける）、印つきの書き込みへの切り替え（run_leave.py の同じ関数の、保存先の開き方を先に替える）、起動し直しの入力の文（取り下げられた質問の欄を持つ入力を使う） | 18 |  |
| フェーズの待ちで落ちたレーン | Task 17 | 無し | 230 | 5 | 止めたレーンの起動し直し（待ちが解けた後の起動を、stopped が真の起動し直しで打つ）、生死の判定と表示（同じ snapshot_of で、記録が有効なレーンを先に分けておく） | 21 |  |
| 結果を書く処理の統合 | Task 18 | 無し | 180 | 1 | 無し | 6 |  |
| 手で記録するリリースの結果 | Task 19・20 | 無し | 410 | 2 | 事象と畳み込み（閉じた時刻 closed_release_at と、オーガナイザーが書く release_recorded を使う）、結果を書く処理の統合（手の記録が record_results を呼ぶ） | 11 |  |
| 旧いバージョンのリリースの結果 | Task 21 | 無し | 330 | 5 | 止めたレーンの起動し直し（Leave.handover と、記録を見る _reserve の上に足す）、手で記録するリリースの結果（先に入れると、今の ndf lanes release が閉じたリクエストも旧い結果と読み、ndf lanes answered と合わせて 2 回起動する） | 22 |  |
| 続きの 1 行を入力するラッパーの手 | Task 22 | 無し | 500 | 2 | 会話のキャッシュの測定（当たらなければこの経路を作らず、決定 10 を見直す） | 12 |  |
| 会話へ続きの 1 行を渡すコマンド | Task 23 | 無し | 170 | 4 | 続きの 1 行を入力するラッパーの手（コマンドが書いた要求を、この手が実行して入力の記録を書く）、印を照合する停止（同じ relay/cli.py の引数の定義と、生成する引数のスキーマを触る） | 19 |  |
| 続きの 1 行を打つ手 | Task 24 | 無し | 420 | 5 | 会話へ続きの 1 行を渡すコマンド（ndf relay answer --continue を打つ）、止めたレーンの起動し直し（返せなかった後の起動に、照合つきの置き換えを使う） | 23 |  |
| 続きの 1 行の引き継ぎ | Task 25 | 無し | 460 | 6 | 続きの 1 行を打つ手（その手が残した試行の記録を照合する） | 25 |  |
| 同じ会話へ返す経路 | Task 26 | 4982:11 | 330 | 7 | 続きの 1 行の引き継ぎ（中断しても 2 回起動しない照合が入ってから、経路を選び始める）、旧いバージョンのリリースの結果（リリースの結果の経路を替えるので、handover を載せる側を先に入れる）、フェーズの待ちで落ちたレーン（同じ leave_targets で、落ちたレーンの分類を先に入れる） | 27 |  |
| 再開の指示の判断の移動 | Task 27 | 無し | 280 | 1 | 無し | 7 |  |
| 受領の直後の回復の手 | Task 28 | 無し | 340 | 4 | 止めたレーンの数え方（回復の状態と、両方の上限を見る起動の許可を使う）、起動し直しの入力の文（recovery_line を起動の入力に使う） | 20 |  |
| 回復と打ち切りの配線 | Task 29 | 無し | 390 | 6 | 受領の直後の回復の手（判断が出す Recover を resume_lane で打つ）、再開の指示の判断の移動（移した先の _recoveries に足す。移さないと run_decide.py が行数の上限を超える）、手で記録するリリースの結果（回答を反映済みかを、新しい冪等のキーで決める）、フェーズの待ちで落ちたレーン（次の待ちに入ってから落ちたレーンを回復の対象にしない分類を使う） | 26 |  |
| 止める対象の選び方 | Task 30 | 無し | 280 | 3 | 会話の状態の読み口（reusable と quiet で選ぶ）、記録と待ちの判定（待機かと、承認ゲートでない質問があるかを読む） | 15 |  |
| 記録して止める手 | Task 31 | 無し | 390 | 5 | 止める対象の選び方（選んだ項目 order を受け取る）、印を照合する停止（--fence・--running を付けて頼む）、印つきの書き込みへの切り替え（全部の書き込みが印を変えないと、読み直しの後の回答を見落として止める）、空きの要求（足りない本数と、止める見込みの並びで決める） | 24 |  |
| 止める手の配線 | Task 32 | 4982:1・4982:3・4982:4・4982:9・4982:10 | 430 | 8 | 記録して止める手（判断が出した手を park_lane で打つ）、回復と打ち切りの配線（止めたレーンを起こし、落ちても回復する経路が先に無いと、止めたまま残る）、同じ会話へ返す経路（止めると決めた記録のあるレーンは新しい会話で起動し直すので、停止を見送ってキャッシュが残ったレーンを同じ会話へ返す例外が先に無いと、使い回せる会話を読み直す） | 28 |  |
| 確定仕様と手順書 | Task 33 | 4982:7 | 320 | 9 | 止める手の配線（実装した止め方と数え方を書く）、同じ会話へ返す経路（実装した再開の経路を書く） | 29 |  |

| 単位 |
| --- |

分け方の理由: どの単位も目安の 400 行の前後（最大 500 行）に収め、単独で読んで確かめられる境で切った。部品を作る単位と、それを観測や判断につなぐ単位を分けたのは、つなぐ側の差分を、動きが変わる所だけに絞って読めるようにするためである。受け入れ条件は、その条件を最後に満たす単位にだけ書いた。同じファイルを触っても、変える関数が重ならない単位は並列に流す。

## 並列と直列

表の 3 列目は、`plan.units.json` の各タスクの `files` から単位ごとの変更範囲を集め、互いに依存せず、変更範囲も重ならない単位の組み合わせを示す。同じファイルを変える単位どうしでも、変更範囲が重ならなければこの列に載る。同じファイルの変更範囲が重なるのは、次のどちらかの場合である。

- 片方が、関数・クラス・定数などの名前（`::` の後ろ）を書かずに、ファイル全体を指定している
- 両方が名前を書いていて、その名前が同じか、一方がもう一方の内側にある（クラスとそのメソッドなど）

表は見出しも含めて `ndf plan units render` が書き、`ndf plan units check --docs` が同じ版の文と照らす。3 列目の見出しの文は NDF の版で違う。

| NDF の版 | 3 列目の見出し |
| --- | --- |
| 11.4.7 まで（今の表を書いた版） | 並列に流れる単位（依存が無く、触るファイルが重ならない） |
| 11.4.7 より後（`main` のコミット `80ac4e4c48` を含む版） | 並列に進められる単位（互いに依存せず、同じファイルでも変更箇所が重ならない） |

NDF を上げた後は、今の表の見出しは照合に通らない。手で直さず、上げた版で `ndf plan units render --issue 4982` を打って書き直す。どちらの見出しでも、列の意味は上の説明のとおりである。

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 事象と畳み込み、会話のキャッシュの測定、会話の状態の読み口、計画の書き込みの印、起動し直しの入力の文、結果を書く処理の統合、再開の指示の判断の移動 | 事象と畳み込み: 会話のキャッシュの測定、会話の状態の読み口、プロセスと静かさを照合する停止、印を照合する停止、計画の書き込みの印、印つきの書き込みへの切り替え、起動し直しの入力の文、結果を書く処理の統合、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、再開の指示の判断の移動<br>会話のキャッシュの測定: 事象と畳み込み、会話の状態の読み口、プロセスと静かさを照合する停止、印を照合する停止、計画の書き込みの印、印つきの書き込みへの切り替え、記録と待ちの判定、止めたレーンの数え方、空きの要求、生死の判定と表示、起動し直しの入力の文、止めたレーンの起動し直し、フェーズの待ちで落ちたレーン、結果を書く処理の統合、手で記録するリリースの結果、旧いバージョンのリリースの結果、再開の指示の判断の移動、受領の直後の回復の手、回復と打ち切りの配線、止める対象の選び方、記録して止める手<br>会話の状態の読み口: 事象と畳み込み、会話のキャッシュの測定、計画の書き込みの印、印つきの書き込みへの切り替え、記録と待ちの判定、止めたレーンの数え方、空きの要求、生死の判定と表示、起動し直しの入力の文、結果を書く処理の統合、手で記録するリリースの結果、続きの 1 行を入力するラッパーの手、再開の指示の判断の移動、受領の直後の回復の手<br>計画の書き込みの印: 事象と畳み込み、会話のキャッシュの測定、会話の状態の読み口、プロセスと静かさを照合する停止、記録と待ちの判定、止めたレーンの数え方、生死の判定と表示、起動し直しの入力の文、結果を書く処理の統合、手で記録するリリースの結果、続きの 1 行を入力するラッパーの手、再開の指示の判断の移動、受領の直後の回復の手、止める対象の選び方<br>起動し直しの入力の文: 事象と畳み込み、会話のキャッシュの測定、会話の状態の読み口、プロセスと静かさを照合する停止、印を照合する停止、計画の書き込みの印、印つきの書き込みへの切り替え、記録と待ちの判定、止めたレーンの数え方、空きの要求、生死の判定と表示、結果を書く処理の統合、手で記録するリリースの結果、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、再開の指示の判断の移動、止める対象の選び方、記録して止める手<br>結果を書く処理の統合: 事象と畳み込み、会話のキャッシュの測定、会話の状態の読み口、プロセスと静かさを照合する停止、印を照合する停止、計画の書き込みの印、印つきの書き込みへの切り替え、記録と待ちの判定、止めたレーンの数え方、空きの要求、生死の判定と表示、起動し直しの入力の文、止めたレーンの起動し直し、フェーズの待ちで落ちたレーン、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、続きの 1 行を打つ手、続きの 1 行の引き継ぎ、再開の指示の判断の移動、受領の直後の回復の手、止める対象の選び方、記録して止める手<br>再開の指示の判断の移動: 事象と畳み込み、会話のキャッシュの測定、会話の状態の読み口、プロセスと静かさを照合する停止、印を照合する停止、計画の書き込みの印、印つきの書き込みへの切り替え、記録と待ちの判定、止めたレーンの数え方、空きの要求、生死の判定と表示、起動し直しの入力の文、止めたレーンの起動し直し、フェーズの待ちで落ちたレーン、結果を書く処理の統合、手で記録するリリースの結果、旧いバージョンのリリースの結果、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、続きの 1 行を打つ手、続きの 1 行の引き継ぎ、同じ会話へ返す経路、受領の直後の回復の手、止める対象の選び方、記録して止める手 | 無し |
| 2 | プロセスと静かさを照合する停止、印つきの書き込みへの切り替え、記録と待ちの判定、手で記録するリリースの結果、続きの 1 行を入力するラッパーの手 | プロセスと静かさを照合する停止: 事象と畳み込み、会話のキャッシュの測定、計画の書き込みの印、印つきの書き込みへの切り替え、記録と待ちの判定、止めたレーンの数え方、空きの要求、生死の判定と表示、起動し直しの入力の文、結果を書く処理の統合、手で記録するリリースの結果、続きの 1 行を入力するラッパーの手、再開の指示の判断の移動、受領の直後の回復の手、止める対象の選び方<br>印つきの書き込みへの切り替え: 事象と畳み込み、会話のキャッシュの測定、会話の状態の読み口、プロセスと静かさを照合する停止、印を照合する停止、記録と待ちの判定、止めたレーンの数え方、空きの要求、生死の判定と表示、起動し直しの入力の文、結果を書く処理の統合、手で記録するリリースの結果、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、再開の指示の判断の移動、受領の直後の回復の手、止める対象の選び方<br>記録と待ちの判定: 会話のキャッシュの測定、会話の状態の読み口、プロセスと静かさを照合する停止、印を照合する停止、計画の書き込みの印、印つきの書き込みへの切り替え、起動し直しの入力の文、結果を書く処理の統合、手で記録するリリースの結果、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、再開の指示の判断の移動<br>手で記録するリリースの結果: 会話のキャッシュの測定、会話の状態の読み口、プロセスと静かさを照合する停止、印を照合する停止、計画の書き込みの印、印つきの書き込みへの切り替え、記録と待ちの判定、止めたレーンの数え方、空きの要求、生死の判定と表示、起動し直しの入力の文、止めたレーンの起動し直し、フェーズの待ちで落ちたレーン、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、続きの 1 行を打つ手、続きの 1 行の引き継ぎ、再開の指示の判断の移動、受領の直後の回復の手、止める対象の選び方、記録して止める手<br>続きの 1 行を入力するラッパーの手: 事象と畳み込み、会話の状態の読み口、プロセスと静かさを照合する停止、印を照合する停止、計画の書き込みの印、印つきの書き込みへの切り替え、記録と待ちの判定、止めたレーンの数え方、空きの要求、生死の判定と表示、起動し直しの入力の文、止めたレーンの起動し直し、フェーズの待ちで落ちたレーン、結果を書く処理の統合、手で記録するリリースの結果、旧いバージョンのリリースの結果、再開の指示の判断の移動、受領の直後の回復の手、回復と打ち切りの配線、止める対象の選び方、記録して止める手 | 会話の状態の読み口 → プロセスと静かさを照合する停止: 今の起動が応答を終えたかを、一覧の replied_launch で照合する<br>計画の書き込みの印 → 印つきの書き込みへの切り替え: 切り替え先の plan_write を使う<br>事象と畳み込み → 記録と待ちの判定: 畳み込んだ記録 parks・resumes と行の進みを読む<br>事象と畳み込み → 手で記録するリリースの結果: 閉じた時刻 closed_release_at と、オーガナイザーが書く release_recorded を使う<br>結果を書く処理の統合 → 手で記録するリリースの結果: 手の記録が record_results を呼ぶ<br>会話のキャッシュの測定 → 続きの 1 行を入力するラッパーの手: 当たらなければこの経路を作らず、決定 10 を見直す |
| 3 | 印を照合する停止、止めたレーンの数え方、止める対象の選び方 | 印を照合する停止: 事象と畳み込み、会話のキャッシュの測定、印つきの書き込みへの切り替え、記録と待ちの判定、止めたレーンの数え方、空きの要求、生死の判定と表示、起動し直しの入力の文、止めたレーンの起動し直し、フェーズの待ちで落ちたレーン、結果を書く処理の統合、手で記録するリリースの結果、旧いバージョンのリリースの結果、続きの 1 行を入力するラッパーの手、再開の指示の判断の移動、受領の直後の回復の手、回復と打ち切りの配線、止める対象の選び方<br>止めたレーンの数え方: 会話のキャッシュの測定、会話の状態の読み口、プロセスと静かさを照合する停止、印を照合する停止、計画の書き込みの印、印つきの書き込みへの切り替え、起動し直しの入力の文、結果を書く処理の統合、手で記録するリリースの結果、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、再開の指示の判断の移動、止める対象の選び方<br>止める対象の選び方: 会話のキャッシュの測定、プロセスと静かさを照合する停止、印を照合する停止、計画の書き込みの印、印つきの書き込みへの切り替え、止めたレーンの数え方、空きの要求、生死の判定と表示、起動し直しの入力の文、止めたレーンの起動し直し、フェーズの待ちで落ちたレーン、結果を書く処理の統合、手で記録するリリースの結果、旧いバージョンのリリースの結果、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、続きの 1 行を打つ手、続きの 1 行の引き継ぎ、同じ会話へ返す経路、再開の指示の判断の移動、受領の直後の回復の手、回復と打ち切りの配線 | プロセスと静かさを照合する停止 → 印を照合する停止: 照合つきの停止の種別と _guard に、印の照合を重ねる<br>計画の書き込みの印 → 印を照合する停止: 印の場所を fence_file で決める<br>記録と待ちの判定 → 止めたレーンの数え方: park_of・recovery_of・standby_of の結果で数える<br>会話の状態の読み口 → 止める対象の選び方: reusable と quiet で選ぶ<br>記録と待ちの判定 → 止める対象の選び方: 待機かと、承認ゲートでない質問があるかを読む |
| 4 | 空きの要求、生死の判定と表示、止めたレーンの起動し直し、会話へ続きの 1 行を渡すコマンド、受領の直後の回復の手 | 空きの要求: 会話のキャッシュの測定、会話の状態の読み口、プロセスと静かさを照合する停止、印を照合する停止、印つきの書き込みへの切り替え、生死の判定と表示、起動し直しの入力の文、止めたレーンの起動し直し、フェーズの待ちで落ちたレーン、結果を書く処理の統合、手で記録するリリースの結果、旧いバージョンのリリースの結果、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、続きの 1 行を打つ手、続きの 1 行の引き継ぎ、同じ会話へ返す経路、再開の指示の判断の移動、受領の直後の回復の手、回復と打ち切りの配線、止める対象の選び方<br>生死の判定と表示: 会話のキャッシュの測定、会話の状態の読み口、プロセスと静かさを照合する停止、印を照合する停止、計画の書き込みの印、印つきの書き込みへの切り替え、空きの要求、起動し直しの入力の文、止めたレーンの起動し直し、結果を書く処理の統合、手で記録するリリースの結果、旧いバージョンのリリースの結果、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、続きの 1 行を打つ手、続きの 1 行の引き継ぎ、再開の指示の判断の移動、受領の直後の回復の手、止める対象の選び方、記録して止める手<br>止めたレーンの起動し直し: 会話のキャッシュの測定、印を照合する停止、空きの要求、生死の判定と表示、結果を書く処理の統合、手で記録するリリースの結果、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、再開の指示の判断の移動、受領の直後の回復の手、止める対象の選び方、記録して止める手<br>会話へ続きの 1 行を渡すコマンド: 事象と畳み込み、印つきの書き込みへの切り替え、記録と待ちの判定、止めたレーンの数え方、空きの要求、生死の判定と表示、起動し直しの入力の文、止めたレーンの起動し直し、フェーズの待ちで落ちたレーン、結果を書く処理の統合、手で記録するリリースの結果、旧いバージョンのリリースの結果、再開の指示の判断の移動、受領の直後の回復の手、回復と打ち切りの配線、止める対象の選び方、記録して止める手<br>受領の直後の回復の手: 会話のキャッシュの測定、会話の状態の読み口、プロセスと静かさを照合する停止、印を照合する停止、計画の書き込みの印、印つきの書き込みへの切り替え、空きの要求、生死の判定と表示、止めたレーンの起動し直し、フェーズの待ちで落ちたレーン、結果を書く処理の統合、手で記録するリリースの結果、旧いバージョンのリリースの結果、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、続きの 1 行を打つ手、続きの 1 行の引き継ぎ、同じ会話へ返す経路、再開の指示の判断の移動、止める対象の選び方、記録して止める手 | 止めたレーンの数え方 → 空きの要求: 不足を、新しい残りうる数と stopped_seats から数える<br>計画の書き込みの印 → 空きの要求: 空きの要求の印を、計画の印と同じロックと書き方の部品で作る<br>止めたレーンの数え方 → 生死の判定と表示: 止まったかを stopped_seats で決めて表示する<br>止めたレーンの数え方 → 止めたレーンの起動し直し: 起動の許可が、止めたレーンを引いた残りうる数で判定する<br>プロセスと静かさを照合する停止 → 止めたレーンの起動し直し: 止めている途中の置き換えに Guard を付ける<br>印つきの書き込みへの切り替え → 止めたレーンの起動し直し: run_leave.py の同じ関数の、保存先の開き方を先に替える<br>起動し直しの入力の文 → 止めたレーンの起動し直し: 取り下げられた質問の欄を持つ入力を使う<br>続きの 1 行を入力するラッパーの手 → 会話へ続きの 1 行を渡すコマンド: コマンドが書いた要求を、この手が実行して入力の記録を書く<br>印を照合する停止 → 会話へ続きの 1 行を渡すコマンド: 同じ relay/cli.py の引数の定義と、生成する引数のスキーマを触る<br>止めたレーンの数え方 → 受領の直後の回復の手: 回復の状態と、両方の上限を見る起動の許可を使う<br>起動し直しの入力の文 → 受領の直後の回復の手: recovery_line を起動の入力に使う |
| 5 | フェーズの待ちで落ちたレーン、旧いバージョンのリリースの結果、続きの 1 行を打つ手、記録して止める手 | フェーズの待ちで落ちたレーン: 会話のキャッシュの測定、印を照合する停止、空きの要求、結果を書く処理の統合、手で記録するリリースの結果、旧いバージョンのリリースの結果、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、続きの 1 行を打つ手、続きの 1 行の引き継ぎ、再開の指示の判断の移動、受領の直後の回復の手、止める対象の選び方、記録して止める手<br>旧いバージョンのリリースの結果: 会話のキャッシュの測定、印を照合する停止、空きの要求、生死の判定と表示、フェーズの待ちで落ちたレーン、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、続きの 1 行を打つ手、続きの 1 行の引き継ぎ、再開の指示の判断の移動、受領の直後の回復の手、回復と打ち切りの配線、止める対象の選び方、記録して止める手<br>続きの 1 行を打つ手: 空きの要求、生死の判定と表示、フェーズの待ちで落ちたレーン、結果を書く処理の統合、手で記録するリリースの結果、旧いバージョンのリリースの結果、再開の指示の判断の移動、受領の直後の回復の手、回復と打ち切りの配線、止める対象の選び方、記録して止める手<br>記録して止める手: 会話のキャッシュの測定、生死の判定と表示、起動し直しの入力の文、止めたレーンの起動し直し、フェーズの待ちで落ちたレーン、結果を書く処理の統合、手で記録するリリースの結果、旧いバージョンのリリースの結果、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、続きの 1 行を打つ手、続きの 1 行の引き継ぎ、同じ会話へ返す経路、再開の指示の判断の移動、受領の直後の回復の手、回復と打ち切りの配線 | 止めたレーンの起動し直し → フェーズの待ちで落ちたレーン: 待ちが解けた後の起動を、stopped が真の起動し直しで打つ<br>生死の判定と表示 → フェーズの待ちで落ちたレーン: 同じ snapshot_of で、記録が有効なレーンを先に分けておく<br>止めたレーンの起動し直し → 旧いバージョンのリリースの結果: Leave.handover と、記録を見る _reserve の上に足す<br>手で記録するリリースの結果 → 旧いバージョンのリリースの結果: 先に入れると、今の ndf lanes release が閉じたリクエストも旧い結果と読み、ndf lanes answered と合わせて 2 回起動する<br>会話へ続きの 1 行を渡すコマンド → 続きの 1 行を打つ手: ndf relay answer --continue を打つ<br>止めたレーンの起動し直し → 続きの 1 行を打つ手: 返せなかった後の起動に、照合つきの置き換えを使う<br>止める対象の選び方 → 記録して止める手: 選んだ項目 order を受け取る<br>印を照合する停止 → 記録して止める手: --fence・--running を付けて頼む<br>印つきの書き込みへの切り替え → 記録して止める手: 全部の書き込みが印を変えないと、読み直しの後の回答を見落として止める<br>空きの要求 → 記録して止める手: 足りない本数と、止める見込みの並びで決める |
| 6 | 続きの 1 行の引き継ぎ、回復と打ち切りの配線 | 続きの 1 行の引き継ぎ: 空きの要求、生死の判定と表示、フェーズの待ちで落ちたレーン、結果を書く処理の統合、手で記録するリリースの結果、旧いバージョンのリリースの結果、再開の指示の判断の移動、受領の直後の回復の手、回復と打ち切りの配線、止める対象の選び方、記録して止める手<br>回復と打ち切りの配線: 会話のキャッシュの測定、印を照合する停止、空きの要求、旧いバージョンのリリースの結果、続きの 1 行を入力するラッパーの手、会話へ続きの 1 行を渡すコマンド、続きの 1 行を打つ手、続きの 1 行の引き継ぎ、同じ会話へ返す経路、止める対象の選び方、記録して止める手 | 続きの 1 行を打つ手 → 続きの 1 行の引き継ぎ: その手が残した試行の記録を照合する<br>受領の直後の回復の手 → 回復と打ち切りの配線: 判断が出す Recover を resume_lane で打つ<br>再開の指示の判断の移動 → 回復と打ち切りの配線: 移した先の _recoveries に足す。移さないと run_decide.py が行数の上限を超える<br>手で記録するリリースの結果 → 回復と打ち切りの配線: 回答を反映済みかを、新しい冪等のキーで決める<br>フェーズの待ちで落ちたレーン → 回復と打ち切りの配線: 次の待ちに入ってから落ちたレーンを回復の対象にしない分類を使う |
| 7 | 同じ会話へ返す経路 | 同じ会話へ返す経路: 空きの要求、再開の指示の判断の移動、受領の直後の回復の手、回復と打ち切りの配線、止める対象の選び方、記録して止める手 | 続きの 1 行の引き継ぎ → 同じ会話へ返す経路: 中断しても 2 回起動しない照合が入ってから、経路を選び始める<br>旧いバージョンのリリースの結果 → 同じ会話へ返す経路: リリースの結果の経路を替えるので、handover を載せる側を先に入れる<br>フェーズの待ちで落ちたレーン → 同じ会話へ返す経路: 同じ leave_targets で、落ちたレーンの分類を先に入れる |
| 8 | 止める手の配線 | 止める手の配線: 無し | 記録して止める手 → 止める手の配線: 判断が出した手を park_lane で打つ<br>回復と打ち切りの配線 → 止める手の配線: 止めたレーンを起こし、落ちても回復する経路が先に無いと、止めたまま残る<br>同じ会話へ返す経路 → 止める手の配線: 止めると決めた記録のあるレーンは新しい会話で起動し直すので、停止を見送ってキャッシュが残ったレーンを同じ会話へ返す例外が先に無いと、使い回せる会話を読み直す |
| 9 | 確定仕様と手順書 | 確定仕様と手順書: 無し | 止める手の配線 → 確定仕様と手順書: 実装した止め方と数え方を書く<br>同じ会話へ返す経路 → 確定仕様と手順書: 実装した再開の経路を書く |

| 実行順 |
| --- |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | 再開の指示の判断を `run_decide.py` から `recovery_decide.py` へ移す（Task 27）。リリースの結果を書く処理を 1 つにまとめる（Task 18） | `run_decide.py` は 959 行で、4 タスクが触る。回復の判断を足すと、行数の検査の上限 1,000 を超える。結果を書く処理は 2 か所に重なり、手で打つ経路を足すと 3 か所になる。どちらも設計で決めた形で、振る舞いを変えないので独立した単位にし、それを使う単位の前に置く |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `run_leave.py` の `_reserve`、`run_park.py` の `park_lane`、`run_recover.py` の `resume_lane` にある、計画の排他の中で読み直して照合してから書く処理。`run.py` の `snapshot_of` に集まる配線 | 3 つの単位が同じ形の処理を別々に足す。`snapshot_of` は 4 タスクが触り、`run.py` は今 961 行ある |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 続けた会話がキャッシュに当たらない | 単位「会話のキャッシュの測定」で最初に測り、外れたら同じ会話へ返す経路の単位を始める前に人へ戻す。止める側の部品の単位は続けられるが、止め始める単位「止める手の配線」は、経路を見直して同じ会話へ返す経路の単位が入るまで待つ |
| 印を変えない書き込みが残り、回答が書かれた直後のレーンを止める | Task 9 で、`plan_write` の外から `lock_plan` を呼ぶとテストが落ちるようにする。止める手（Task 31）は、この単位の後に置く |
| `run.py`（961 行）と `plan/__init__.py`（992 行）が、行数の検査の上限 1,000 を超える | 足す処理は新設のモジュールと `release_shared.py` に置き、この 2 つには呼び出しだけを足す。超えるときは、配線を新設のモジュールへ移す |
| 上限を超えうる 3 つの場合（受け入れ条件 3 の表の A〜C）が残る | 設計で受け入れた（決定 8）。この計画では塞がない。塞ぐのは #4103（ https://github.com/devbasex/ai-plugins/issues/4103 ） |

## 完了の定義

- [ ] 受け入れ条件 4982:1〜11 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 2 つの測定の結果が、それぞれの単位の Pull Request の本文にある
- [ ] `standard` の検証の段階（`quality-gates`）を通している
