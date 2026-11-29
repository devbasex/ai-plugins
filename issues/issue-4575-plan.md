# #4575: 消えたレーンを `ndf lanes start` 1 つで止まった所から再開する（実装計画）

## 関連リンク

- 要求仕様: [issue-4575-requirements.md](./issue-4575-requirements.md)（正は [#4575](https://github.com/devbasex/ai-plugins/issues/4575) の本文）。受け入れ条件は番号で指す
- 設計書: [issue-4575-design.md](./issue-4575-design.md)、詳細設計書: [issue-4575-design-detail.md](./issue-4575-design-detail.md)
- モード: `standard`（公開インタフェースに触れ、新設する関数が 2 つ以上ある）

## 修正対象

触るファイルと関数の一覧は、詳細設計書の[「地図」](./issue-4575-design-detail.md#地図)が正本である。この文書には写さない。下の「対象ファイル」のパスは、断りが無ければ `plugins/ndf/src/ndf/` か `plugins/ndf/` からの相対である。

## タスク分解

どのタスクも、テストは `plugins/ndf/tests/` に置く。本物の時間の待ちと子プロセスは持ち込まない（範囲は設計書の[「テスト設計」](./issue-4575-design.md#テスト設計)）。このリポジトリはテストを CI に寄せる（`.ndf/project.json` の `test.ci.only`）。手元では走らせない。実装の最初のコミットの push の直後に Draft の Pull Request を出し、CI の結果で確かめる。引数か結果の形を変えるタスクは、同じタスクでスキーマと `plugins/ndf/docs/contracts/` を直し、`ndf check --write-spec` を打つ。

### Task 1: 今の振る舞いを縛る退行テスト

- **対象ファイル:** `tests/progress/test_plan_run.py`、`tests/domains/relay/test_relay_hub.py`
- **変更内容:** 指示の項目を持たないスナップショットの並びから出る操作の列、指示の無い消えたレーンは知らせだけ、別の席の登録は項目なしで断る、混在の断り（違うメジャー・10.x）を縛る。既にあるテストが縛る分は足さない
- **満たす受け入れ条件:** 6・10 の前提、非機能の移行性
- **進め方:** テストの追加だけ（今のコードで通ることを CI で見る）

### Task 2: 起動の直後のバージョンの確認

- **対象ファイル:**
  - `domains/relay/registry.py`・`hub.py`・`wrapper.py`
  - `contracts/limits/relay.version-wait.json`
  - `tests/domains/relay/`
- **変更内容:** `settled`、ハブの起動と再起動の読み直し（旧版の一覧と今のバージョンの一覧から置き換え対象を除いてから判定する）、ラッパーがロックの直後に状態を書く
- **満たす受け入れ条件:** 14
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 3: 席が無い続きの起動

- **対象ファイル:**
  - `domains/relay/hub.py`
  - `contracts/named_cap.py`
  - `progress/lane/launch.py`（`read_spawn`）
  - `progress/lane/machine.py`（`lanes_of`・`own_only_split`・`own_only_detail`・`waiting`・`wait_values`・`over_cap`・`admitted` の、同じ計画だけで上限に達したことの理由と、数えたレーンの内訳と対処）
  - `progress/plan/run.py`（`launch_lane` の打ち直し）
  - `contracts/schemas/io/relay.result.schema.json`
  - `tests/domains/relay/test_relay_hub.py`
  - `tests/progress/test_plan_run.py`・`test_lane_launch.py`・`test_lane_machine.py`
- **変更内容:** `no-seat` の断りと、起動の許可を通した打ち直し。打ち直しは同じステップで選んだ導入先を使う（`launch.replace` の `entry`）
- **満たす受け入れ条件:** 13
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 4: 順番表の指示、分類、判断

- **対象ファイル:**
  - `plugins/ndf/contracts/workflow/progress.json`
  - `progress/lane/__init__.py`・`types.py`・`fold.py`・`liveness.py`
  - `progress/plan/run_decide.py`
  - `tests/progress/test_lane.py`・`test_lane_liveness.py`・`test_plan_run.py`
- **変更内容:** 事象と畳み込み、`request_recovery`、`classify`、`working_result`、型の項目、`with_recovery` の計画の状態の置き換え、`_settle` と起動し直しの候補。指示を書く呼び手はまだ無いので、利用者から見た動きは変わらない
- **満たす受け入れ条件:** 3・6・8・9・10・11・12 の判断の側、不変条件 I1・I2・I3
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 5: 起動し直しと開発ループの引き継ぎ

- **対象ファイル:**
  - `progress/plan/run.py`
  - `progress/plan/__init__.py`（`machine_waits`）・`wait.py`・`wait_decide.py`
  - `progress/lane/launch.py`
  - `domains/loop/cli.py`・`control_decide.py`
  - `contracts/schemas/io/loop.args.schema.json`（生成）
  - `tests/progress/test_plan_run.py`・`test_lane_launch.py`・`test_plan.py`・`test_plan_wait.py`
  - `tests/domains/loop/`
- **変更内容:** `_recovering`・`_observed_state`・`_sprint_state`・`_perform` が `settled` を渡すこと・`first_input`・起動の直前の確かめ・`_log_recovery`・`_log_capped`・上限の待ちの知らせを重ねて開かない `write_report`・閉じる理由を受ける `withdraw_report`、`takeover_command`、`loop start --takeover`。中止を待つレーンの上限の待ちを `status` と `wait` に出す。順番表へ指示を直に書いたテストで、起動し直しを端から端まで確かめる
- **満たす受け入れ条件:** 2・3・7・8・9・11、非機能の運用・保守性
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 6: `start` と `run` の起動し直し

- **対象ファイル:**
  - `core/durable.py`
  - `progress/plan/__init__.py`・`cli.py`・`run.py`（`advance`・`detach`）
  - `contracts/schemas/io/lanes.result.schema.json`
  - `tests/core/test_durable.py`
  - `tests/progress/test_plan.py`
- **変更内容:** `start` が実行中を受け付けて指示を書く、実行のキーのロックを試して起動する、`run --instructed`、`session` の `before`。ロックと起動は差し替える
- **満たす受け入れ条件:** 1・4・5・12
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 7: 手順書

- **対象ファイル:** `plugins/ndf/skills/development-workflow/references/parallel.md`
- **変更内容:** 詳細設計書の「手順書」の項目を書く。設計書の決定 9 で外した仕組みの代わりに、手で行う次の対処と、オーガナイザーが知っておくことを含める
  - 再開の指示が未処理のレーンを止めると、後で起動し直されることがある。止めたままにするには、再開して `alive` になったことを確かめてから `ndf relay stop` を実行する
  - 席が無く上限を待つレーンは、枠が空いた読み直しで自動で起動し直される。オーガナイザーの操作は要らない。待ちが続く間は「レーンが止まった」のリクエストに待ちの理由が載る（中止した計画では `ndf lanes status` の `machine_wait` と `ndf lanes wait` の知らせ）。ほかの計画や手で起動した会話が枠を使っているときは、別のレーンや実行環境への割り当てを見直す。待ちの理由に、数えたレーンがどれもこの計画のレーンだとあるときは、`ndf lanes status <計画名>` の `machine_wait` が示す今の対処に従う。`wait` なら、作業中のレーンか続きの起動が予定されたレーンが終えるのを待つ。`recover` なら、停止状態のレーンを復旧するか、作業の無いラッパーを止めるか、続きの起動が予定されていないレーンを再開する（中止した計画では再開しない）。`raise-cap` なら、レーン数の上限を示された値以上へ引き上げる。`resolve-seat` なら、登録簿に別の作業の席が残るレーンの登録を確かめて食い違いを解く（示された値以上へ上限を引き上げても起動できるが、食い違いは別に解く）。中止の起動を使い切ったレーンがあると示されたら、`ndf lanes run` が `cancel_failed` で終わった後に `ndf lanes run <計画名>` を打ち直す。そのレーンに別の作業の席も残ると示されたら、打ち直す前に食い違いを解く。内訳と対処の決め方は、設計書の[「席が無い続きの起動」](./issue-4575-design.md#席が無い続きの起動)を参照する
  - 「起動に失敗した」のリクエストは、オーガナイザーが閉じること
  - リリース承認のリクエストは、回答せずに閉じないこと
- **満たす受け入れ条件:** 15
- **進め方:** 文書だけ（文言のテストは書かない）。書くコマンドは打って確かめる

## レビューの単位

どの単位も、終えた時点でテストが通り、今の動きが壊れない。指示を書く呼び手は単位「開始」で入るので、その前の単位までは再開の動きは変わらない。

| 単位 | 含むタスク | 満たす受け入れ条件 | 実行順 | 見込みの差分の行数 | 実際の行数 |
| --- | --- | --- | --- | --- | --- |
| 中継 | Task 1・2・3 | 13・14 | 1 | 約 350 | |
| 指示と判断 | Task 4 | 無し | 2 | 約 400 | |
| 起動し直し | Task 5 | 2・3・6・7・8・9・10・11 | 3 | 約 400 | |
| 開始 | Task 6 | 1・4・5・12 | 4 | 約 200 | |
| 手順書 | Task 7 | 15 | 5 | 約 40 | |

行数は、テストを含む追加と削除の和の見込みである。次のコマンドで数える（生成するファイルは数えない）。

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude)plugins/ndf/docs/contracts' ':(exclude)plugins/ndf/contracts/schemas/io/*.args.schema.json'
```

実装で 1 つの単位が 1,000 行を超えそうなら、タスクの境で分け直す。

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 行数の安全網（1,000 行）に近い `domains/relay/wrapper.py`（953 行）と `core/durable.py`（877 行）は、増分が数行で収まる |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `progress/plan/run.py` の分類の材料と生死の判定の読み取りの重複、`run_decide.py` の起動のキーの組み立て | 複数の単位が同じファイルを触り、同じ形の処理が 2 か所にできうる |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 前のバージョンの耐久の記録の再生が、新しいコードで別の操作の列になる | Task 1 の退行テストを先に置き、新しい操作はスナップショットの新しい項目があるときだけ打つ。11.0.52 が残した記録からの再開は、リリースの承認の前の試用で確かめる（設計書の「テスト設計」の手順） |
| 工程の処理の確かめが、`ndf progress wait` の判定と食い違う | 同じ関数（`progress/run` の `read`・`is_live`）を使う |
| #4522・#4680・#4261 と同じファイルを触る | 単位の Pull Request のマージで差分を合わせる |

## 切り戻し手順

新しいバージョンが打った起動し直しを含む途中の耐久の記録は、前のバージョンでは再生できない。そこで、戻す前に計画の耐久ワークフローを終わらせる。耐久の記録のファイルは移さず、消さない。AI が行う場合は、下の中止（`--now`）とバージョンを戻す操作の前に、人の承認を確かめる。

1. 新しいバージョンのまま、実行中の計画ごとに `ndf lanes stop <計画名> --reason "切り戻しのため区切り停止"` を打つ
2. 戻す計画ごとに、次の 2 つを確かめる。1 つ目は、対象の `ndf lanes run <計画名>` のプロセスが終わったことである。2 つ目は、対象の計画の未完了の耐久ワークフローが残っていないことである。2 つ目は次の順に確かめる
   1. 対象の計画の記録の名前を求める。名前は、実行のキー `lanes-<計画名>` から `durable.run_name` で得る値で、`run-` の後に `printf '%s' 'lanes-<計画名>' | sha256sum` の先頭 32 文字を続けたものである
   2. 対象のリポジトリで `env -u NDF_PROGRESS_DB ndf plan pending` を打つ。`env -u` を付けるのは、別の DB ではなく手元の耐久の記録を読むためである。`items` のうち `run` が 1 の名前と完全に一致する項目を選び、その項目の `workflow`（耐久ワークフローの ID。`<名前>-lanes` か `<名前>-lanes-<番号>`）を確かめる。選んだ項目が無ければ、残っていない。計画名は `items` に出ず、ID の末尾は計画の種類しか示さないので、末尾だけで照らすと別の計画の項目と取り違える。このコマンドはほかの種類の待ちも返す
   3. コマンドが失敗した場合は、残っていないとは判断せず切り戻しを保留する
   4. 標準エラーに警告（「待ちの一覧で読めないファイルがあった」）が出た場合は、対象の計画の DB を直接読む。警告が出てもコマンドは成功を返し、読めなかったファイルを一覧から外すためである。警告に載るファイルは先頭の 10 件までなので、警告に対象の DB の名前が無くても、対象を読めたことの確かめにはならない。ほかの計画の DB が読めないことは、この計画の判断に使わない。対象の DB は、保存先（`durable.store_root`）の下の次の 2 か所を、この順に探す。どちらも `sqlite3 'file:<パス>?mode=ro' "<問い合わせ>"` のように読み取り専用で開き、記録を書き換えない
      - 稼働中の DB `dbos/<1 の名前>.sqlite`: `workflow_status` 表に、`status` が `PENDING`・`ENQUEUED`・`DELAYED` のどれかの行が無ければ、残っていない
      - 稼働中の DB が無い場合は、退避した DB `dbos/retired/<1 の名前>*.sqlite`: `ndf lanes run` が正常に終わり、未完了の耐久ワークフローが無いと、その DB はここへ移される（同じ名前があれば後ろに時刻が付く）。いちばん新しいものを開き、`workflow_status` 表に上の 3 つの `status` の行が無ければ、対象は正常に終わっているので残っていない
   5. 対象の DB を開けないか読めない場合と、稼働中の DB も退避した DB も見つからない場合は、残っていないとは判断せず切り戻しを保留する
   - 実行中の作業は終わりまで流れる。回答を待つ作業には回答する。`ndf lanes run` が動いていなければ `ndf lanes run <計画名>` を打つ。この形は指示を書くので、消えたレーン（意図して止めたものを含む）は起動し直される
   - 作業を終わらせられない計画は、切り戻しを後にするか、`ndf lanes stop <計画名> --now --reason <理由>` で中止して終わらせる
3. 単位ごとの Pull Request を新しい順に revert して出し直し、そのバージョンを入れる。続ける計画は `ndf lanes start <計画のファイル>` を打つ

書いた `row_recovery_requested` の事象は、前のバージョンが読み飛ばすので残してよい。記録の形の番号は変えず、移行は無い。

## 完了の定義

- [ ] 受け入れ条件 1〜15 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] 非機能の条件（移行性・運用と保守性）を、設計書の「テスト設計」の表の行の自動テストで確かめている。移行性について実装の完了の時点で確かめるのは、指示の項目を持たない前の形のスナップショットの並びから、前と同じ操作の列が出ることだけである
- [ ] CI の pytest・構造と規約の検査・lint が通る
- [ ] 手動の確認（2 本以上のレーンのラッパーと `ndf lanes run` を終了させてから `start`）を行うか、行っていないことを記録する
- [ ] 11.0.52 の実際の記録を使う再開の試験を、版上げの Pull Request の試用へ引き継いだ。この試験は実装の完了の条件に含めず、実装の完了は版上げの Pull Request を待たない。試用は、版上げの Pull Request の head から NDF を導入し、リリースの承認の前に行う（手順は設計書の「テスト設計」）。結果はリリースの承認の資料に載せ、行えなければ未確認と載せる
- [ ] 設計書の「配布後の確認」は、リリース後テストへ渡す
