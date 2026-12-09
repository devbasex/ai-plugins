# プランのステップ: 子が結果を書かずに消えたら、親が待ちを抜けてステップを失敗で返すの実装計画（#5164）

受け入れ条件のハッシュ値: #5164=f83d18191688

## 関連リンク

- 要求仕様: [issue-5164-requirements.md](./issue-5164-requirements.md)
- 設計書: [issue-5164-design.md](./issue-5164-design.md)、詳細設計書: [issue-5164-design-detail.md](./issue-5164-design-detail.md)
- モード: `standard`（スプリントの課題が 5 つ（#4336・#4592・#4806・#5004・#5164）あり、実装計画を省く条件「課題 1」に当たらない）

## 修正対象

詳細設計書の「モジュールマップ」から引き写した。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/core/plan/steps.py` | `run`・`_keep_stderr`・`StepContext`（`run_id`・`stalled`・`nth` を足す）を変え、`finish_mark`・`_mark_finished`・`clear_mark`・`own_children`・`_read_record`（`_live_start` と共有）・`keep_outcome`・`_kept_outcome`・`input_digest`・`drop_kept_outcomes`・`_signal_outcome`・`FinishMark`・`KeptOutcome`・`StalledCall` を新設する。終わりを受けたマーカー・読み終えた結果のファイル・シグナルの停止理由・ログの失敗の扱い |
| `plugins/ndf/src/ndf/core/plan/runner.py` | `_watch`・`assemble`・`_spec`・`run_step`・`advance`（引数名 `on_gate` → `exit_with`）・`_finish`・`_perform` を変え、`judge_children`・`_observe`・`_settle_vanished`・`_vanished_result`・`_cancel_leftover`・`_has_result`・`_resume_same`・`_stalled_call`・`ChildSight`・`Vanish`・`Streak`・`RecordCache` を新設する。主の流れの見回り・消えた子の結果・取り消せなかったマーカー・1 つ前の回の識別子（`prev`）の受け渡し・終わっていない回の続け方 |
| `plugins/ndf/src/ndf/core/durable.py` | 動いている耐久ワークフローを取り消す `cancel` と、応答の期限つきで呼ぶ `within` を新設 |
| `plugins/ndf/contracts/limits/plan.step-finish.json` | 新設。子の終わりを受けてから耐久ステップの結果の保存が終わるまでを待つ上限（`seconds` 30）と、取り消しの応答を待つ上限（`cancel` 10） |
| `plugins/ndf/contracts/schemas/io/plan.result.schema.json` | `metrics.step_outcome` と `metrics.step_call` を足す |
| `plugins/ndf/tests/core/plan/test_steps.py` | マーカー・読み終えた結果・シグナル・ログの失敗のテスト |
| `plugins/ndf/tests/core/plan/test_runner.py` | 見回り・取り消し・取り消せなかったマーカーのテスト |

## タスク分解

分け方と順番の理由:

- 変更の種類は不具合なので、子が消えたことの再現テストを、見回りを足すタスク（Task 2）の最初に置く
- その前に、終わりを受けたマーカーと読み終えた結果（Task 1）を作る。主の流れの見回り（Task 2）は、子が結果を書いて終わった途中の状態をマーカーで見分ける。マーカーが無いと、受け入れ条件 6（退行しない）を確かめられないためである
- 消えた子の結果と取り消し（Task 3）は、見回りが「消えた」と決めた後の処理なので最後に置く
- `steps.py`・`runner.py`・`plan.result.schema.json` は、同じスプリントの #5004 と #4806 が先に変える。そのため、この課題は #4806 の単位の後に始める（設計書の「影響と危険」の実装の順 #5004 → #4806 → #5164）

### Task 1: 終わりを受けたマーカーと読み終えた結果を残す

- **対象ファイル:** `plugins/ndf/src/ndf/core/plan/steps.py`、`plugins/ndf/tests/core/plan/test_steps.py`
- **変更内容:** `run` が子の終わりを受けたらマーカーを書き（`_mark_finished`）、結果を読み終えたらマーカーに足す。`run` は結果をファイルへ書かず、マーカーも消さない。マーカーを消すのは、耐久ステップの結果の保存が終わった後の `runner._perform`（Task 2）である。読み終えた結果を `steps/<ステップ>.outcome.json` に書く `keep_outcome` は、保存の止まりで打ち切ったときに `runner._settle_vanished`（Task 3）だけが呼ぶ。このタスクでは関数とその単体テストだけを足す。`StepContext` に、この回の識別子 `run_id`、1 つ前の回が結果の保存の止まりで打ち切られたときに保存が止まった呼び出し（回・ステップ・`nth` を持つ `StalledCall`）`stalled`（そうでなければ None）、この回でそのステップを打つ何回目か `nth` を足す。ステップの入力の要約値（埋めた引数の列・作業場所・差し込みの値の `mode` の SHA-256。照合の規則は詳細設計の `input_digest`）を返す `input_digest` を足す。`run` は、保存した結果のステップと入力の要約値が今の呼び出しと一致し、次のどちらかに当たるときだけ、その結果を返す（`_kept_outcome`）。1 つは、ファイルの回・ステップ・`nth` が `StepContext.stalled` と一致し、今の呼び出しの `nth` が 1 のとき（打ち切った回の再試行。照合の規則は詳細設計の「読み終えた結果を使う呼び出し」の表）。もう 1 つは、ファイルの回の識別子が `StepContext.run_id` と一致し、ファイルの `nth` が `StepContext.nth` と一致するとき（回を終えずに抜けた同じ回の回復。2 回目以降の呼び出しでも使う）。同じ回の通常の再試行は次の `nth` へ進むので使わない。`--after` の有無は条件にしない（`stalled` を決めて渡すのは Task 3）。結果を返すときも、ファイルにある元の子の pid と結果でマーカーを付ける。`_mark_finished` は初回に終わった子の pid・`nth`・入力の要約値を受け取り、時刻と一緒に持つ。回を終えるときに、指定した回の識別子のファイルを消す `drop_kept_outcomes` も足す（呼ぶのは Task 3 の `runner`）。子が普通に終わったときと普通に失敗したときはファイルを書かないので、普通の失敗の後のやり直しはコマンドを打ち直す。シグナルで終わった子の停止理由を `_signal_outcome` で決める。ステップのログの保存先が無いときは、`_keep_stderr` が例外を上げずに結果を返す。`own_children` と `_read_record` は Task 2 の見回りが読む
- **満たす受け入れ条件:** 無し（Task 2・3 が読むマーカーと結果。設計書の「テスト設計」の「決定 1（保存の止まり）」の steps の側と「決定 4」の行をここで縛る）
- **進め方:** 「決定 4」の行と、マーカーと読み終えた結果の単体テストを失敗するテストとして先に書き、通す最小の実装を足す。テストには次を入れる。子が普通に終わったときと普通に失敗したときに `steps/<ステップ>.outcome.json` が書かれないこと。普通の失敗の後に同じステップをやり直すと、子の起動の差し替えが呼ばれること。前の回と違う回に向けた結果のファイルは使われないこと。前の回が結果の保存の止まりで打ち切られ、その呼び出しが `stalled` に渡っていれば、`--after` を付けずに作った回でも保存した結果が返ること。同じ回の 2 回目（`nth` が 2）は子の起動の差し替えが呼ばれること。結果を返したときにマーカーが残ること。`drop_kept_outcomes` がプロセスの中の値に頼らず、指定した回の識別子のファイルを消すこと。差し込みの値を変えて引数の列が変わると、`stalled` がファイルの回・ステップ・`nth` と一致していても子の起動の差し替えが呼ばれること。引数に現れない `mode` だけを変えたときも、子の起動の差し替えが呼ばれること。ほかのステップだけが使う差し込みの値を変えたときは、子の起動の差し替えを呼ばずに保存した結果が返ること。ファイルの回が `run_id` で `nth` が同じなら（同じ回の回復）、`nth` が 2 でも保存した結果が返ること。`stalled` が None なら、`run` が前の回のファイルがあっても子の起動の差し替えが呼ばれること。ファイルのステップか `nth` が `stalled` と違えば、回が一致していても子の起動の差し替えが呼ばれること

### Task 2: 主の流れの見回りで、子が消えたことに気づく

- **対象ファイル:** `plugins/ndf/src/ndf/core/plan/runner.py`、`plugins/ndf/tests/core/plan/test_runner.py`
- **変更内容:** 見回りごとの観測（記録の有無・組の生死・終わりを受けたマーカー・時刻）を引数に取る純粋な関数 `judge_children` を新設する。型 `ChildSight`・`Vanish`・`Streak`・`RecordCache` も新設する。`_watch` は 1 秒ごとに `_observe` で観測し（記録は stat が変わったときだけ読み直す）、2 回続けて「消えた」と見たら待ちを抜ける。`parent` が別の pid の記録は対象にしない。`_perform` は `run_step` の後に `steps.clear_mark` でマーカーを消す。記録の無いマーカー（読み終えた結果を返したステップを含む）も観測に入れ、マーカーの時刻から結果の保存の上限を過ぎたら `stuck` と決める
- **満たす受け入れ条件:** 5164:1・5164:2・5164:5・5164:6
- **進め方:** 受け入れ条件 1 の再現テスト（組の生死を「終わった」に差し替えても今は待ちを抜けずに落ちる）を先に書き、続けて 2・5・6 と「決定 1」の行のテストを書いてから実装する。時計と観測を差し替え、見回りを回数で進める

### Task 3: 消えた子の結果を返し、耐久ワークフローを取り消す

- **対象ファイル:** `plugins/ndf/src/ndf/core/durable.py`、`plugins/ndf/src/ndf/core/plan/runner.py`、`plugins/ndf/contracts/limits/plan.step-finish.json`、`plugins/ndf/contracts/schemas/io/plan.result.schema.json`、`plugins/ndf/tests/core/plan/test_runner.py`
- **変更内容:** `durable.cancel` と `durable.within` を新設する。`_settle_vanished` は、取り消しを確かめていない耐久ワークフローのマーカー（`steps/cancel-pending.json`）を書き、耐久ワークフロー（`<run_id>-plan`）の取り消しを試す。取り消しかマーカーの保存を確かめられたときだけ、停止結果を回の結果のファイルへ書き、`exit_with` で抜ける。どちらも確かめられなければ、回の結果を保存せずに `exit_with` で抜け、停止結果の再試行のコマンドを `_resume_same` で組む（詳細設計の `_settle_vanished` の手順 1〜7）。停止結果は `_vanished_result` が組む。取り消せずにマーカーが残ったときは、次の `ndf plan next` の `_cancel_leftover` が取り消しを試し、失敗し続ける間は `refused` で止める。終わりを受けたマーカーを置いたまま結果の保存の上限を過ぎたら `interrupted` を返し、`metrics.step_outcome` にマーカーの結果を載せ、取り消しを試す前に `keep_outcome` で結果・子の pid・`nth`・入力の要約値を残す。読み終えた結果を次の回で使えるように、次の 4 か所を変える
  - `assemble`: `restart` の条件に `_has_result`（前の回の結果のファイルがある）を足す。前の回の記録と違うキーを選んだら、`--after` の有無によらず、前の回の識別子を `prev` として回の記録へ書く
  - `_settle_vanished`: 保存の止まりで回の結果を書くときに、終わりを受けたマーカーのステップと `nth` を `metrics.step_call` として停止結果に載せる
  - `_stalled_call`・`_spec`・`run_step`: 1 つ前の回の結果のファイルに `metrics.step_call` があるときだけ、`prev` とそのステップと `nth` を `stalled` として `spec` に入れる。`StepContext.run_id`・`StepContext.stalled`・`StepContext.nth` として `steps.run` へ渡す
  - `_finish`: 回の結果を書いた後に、回の記録の `prev` とこの回の識別子を渡して `steps.drop_kept_outcomes` を呼ぶ。回の結果を書いた `_settle_vanished` は、手順 1 で書いたファイルを残すため `prev` だけを渡して呼ぶ
- **満たす受け入れ条件:** 5164:3・5164:4
- **進め方:** 受け入れ条件 3・4 と「決定 1（保存の止まり）」「決定 2」の行を失敗するテストとして先に書き、実装する。テストには次も入れる。プランの途中のステップで保存の止まりが起きた後、`_restart_of` が返す `--after` の無い `next` で再試行すると、新しい回の `stalled` が、回の記録の `prev`（打ち切った回）と前の回の結果のファイルの `metrics.step_call`（そのステップと保存の止まった `nth`）から作られ、そのステップは子の起動の差し替えを呼ばずに保存した結果を返すこと（`--after` 付きの再試行でも同じ）。ステップ A の結果を同じ回の回復で使った後にステップ B で保存が止まった回を、A から再試行すると、A は子の起動の差し替えを呼ぶこと。同じ回の回復で結果を使った回が正常に終わり、`_finish` の削除を失敗に差し替えてファイルが残っても、同じ入力で始めた次の回では子の起動の差し替えが呼ばれること。詳細設計の「終わっていない回の続け方」の `assemble` のテスト（PostgreSQL の URL での `--after` の再試行、`_resume_same` のコマンドと `--after <この回>` が同じキーを選ぶこと）。結果を保存した後に `_finish` だけを呼んでも、`run` が `prev` かこの回のファイルが消えること。マーカーの書き込みと取り消しを両方失敗に差し替えると回の結果のファイルが無く、停止結果のコマンドで同じ回を回復すると、保存の止まったステップが子の起動の差し替えを呼ばずに保存した結果を返すこと

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 終わりを受けたマーカーと読み終えた結果 | Task 1 | 無し | 320 | 4 | やり直しの前の判定と起動（#4806。#4806 が steps.run を見張り経由に変えた後に、終わりを受けたマーカーを足す。steps.py と test_steps.py を両方が変える） | 10 |  |
| 子の消失の見回りと結果 | Task 2・3 | 5164:1・5164:2・5164:3・5164:4・5164:5・5164:6 | 560 | 5 | 終わりを受けたマーカーと読み終えた結果（見回りが steps の終わりを受けたマーカー・own_children・_read_record を読む）、停止結果と工程の失敗の結果（#4806。runner.py・plan.result.schema.json・test_runner.py を両方が変える。#4806 の停止結果の欄の後に足す）、runner.py を分ける（#4806。runner.py を 1,000 行の上限より下げてから見回りを足す） | 12 |  |

分け方の理由: 課題 1 つの見込みは約 850 行で、目安 400 行を超える。そのため、詳細設計の依存の向き（`runner` → `steps`。`steps` は `runner` を読まない）で 2 つに分ける。

- マーカーと読み終えた結果（Task 1）は `steps.py` だけを変え、単独でテストが通る
- 見回りと消えた子の結果（Task 2・3）は、どちらも `runner.py` の `_watch` から続く 1 つの流れである。見回りだけでは待ちを抜けた後の結果を確かめられないので、1 つの単位にまとめる

数えないパスは無い。

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 4 | 終わりを受けたマーカーと読み終えた結果 | 終わりを受けたマーカーと読み終えた結果: incomplete の欠けの受け渡しのテスト（#4336）、runner.py を分ける（#4806）、run.py と command.py を分ける（#4806）、停止結果と工程の失敗の結果（#4806）、記録を外すやり直し（#4806）、worker のエントリポイントを分ける（#5004）、worker の SIGTERM（#5004） | やり直しの前の判定と起動（#4806） → 終わりを受けたマーカーと読み終えた結果: #4806 が steps.run を見張り経由に変えた後に、終わりを受けたマーカーを足す。steps.py と test_steps.py を両方が変える |
| 5 | 子の消失の見回りと結果 | 子の消失の見回りと結果: incomplete の欠けの受け渡しのテスト（#4336）、記録を外すやり直し（#4806）、worker のエントリポイントを分ける（#5004）、worker の SIGTERM（#5004） | 終わりを受けたマーカーと読み終えた結果 → 子の消失の見回りと結果: 見回りが steps の終わりを受けたマーカー・own_children・_read_record を読む<br>停止結果と工程の失敗の結果（#4806） → 子の消失の見回りと結果: runner.py・plan.result.schema.json・test_runner.py を両方が変える。#4806 の停止結果の欄の後に足す<br>runner.py を分ける（#4806） → 子の消失の見回りと結果: runner.py を 1,000 行の上限より下げてから見回りを足す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 測った値: `runner.py` 952 行・`durable.py` 903 行・`steps.py` 319 行。`runner.py` は、#4806 のプレリファクタリングの単位（回答と提示・状態の保存先の解決を移す）で上限 1,000 行より十分に下がる。その後に、この課題が足す。`durable.py` は `cancel` の約 25 行を足しても上限を超えない。同じファイルを触るタスクの割合は `runner.py` が 3 つのうち 2 つ（Task 2・3）。既存のテストは `test_runner.py` 40 件・`test_steps.py` 12 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | 子の終わりの受け取り（この課題の `runner._watch`・`steps._signal_outcome` と、#4806 の `steps._read_notice`）。子の記録の読み取り（この課題の `_read_record` と、#4806 の `judge_record`・`_read_bytes`、#5004 の `_created_of`） | 同じスプリントの 3 つの課題が、同じ子の記録と子の終わり方を別々の関数で読む。単位をまたいだ重複を見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| #4806 の見張りが子の記録の `pid` を見張りのプロセスにし、予約（`state` が `reserved` で `pid` が空）を足す | 見回りは予約を対象にしない（設計書の「影響と危険」）。#4806 の単位をマージした後のコードに足すので、そのテストが通り続けることを範囲のテストで確かめる |
| 実プロセスへのシグナルで子が消えることは、自動テストで確かめない | 要求仕様書の手動確認で確かめる |

## 完了の定義

- [ ] 受け入れ条件（5164:1〜5164:6）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `standard` の確かめの段階（範囲のテスト・`ndf check`・cross-review の収束）を通す。詳しくは `quality-gates`
