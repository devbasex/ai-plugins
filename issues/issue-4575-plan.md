# #4575: 消えたレーンを `ndf lanes start` 1 つで止まった所から再開する（実装計画）

## 関連リンク

- 要求仕様: [issue-4575-requirements.md](./issue-4575-requirements.md)（正は [#4575](https://github.com/devbasex/ai-plugins/issues/4575) の本文）。受け入れ条件は番号で指す
- 設計書: [issue-4575-design.md](./issue-4575-design.md)、詳細設計書: [issue-4575-design-detail.md](./issue-4575-design-detail.md)
- モード: `standard`（公開インタフェースに触れ、新設する関数が 2 つ以上ある）

## 修正対象

触るファイルと関数の一覧は、詳細設計書の[「地図」](./issue-4575-design-detail.md#地図)が正本である。この文書には写さない。どのタスクがどのファイルを担当するかは、下の「タスク分解」の各タスクの「対象ファイル」に書く。「対象ファイル」のパスは、断りが無ければ `plugins/ndf/src/ndf/` か `plugins/ndf/` からの相対である。

## タスク分解

どのタスクも、テストは `plugins/ndf/tests/` に置き、本物の時間の待ちと子プロセスを持ち込まない（範囲は設計書の[「テスト設計」](./issue-4575-design.md#テスト設計)）。このリポジトリはテストを CI に寄せる（`.ndf/project.json` の `test.ci.only`）。手元では走らせない。実装の最初のコミットの push の直後に Draft の Pull Request を出し、CI の結果で確かめる。引数か結果の形を変えるタスクは、同じタスクでスキーマと `plugins/ndf/docs/contracts/` を直し、`ndf check --write-spec` を打つ。

### Task 1: 今の振る舞いを縛る退行テスト

- **対象ファイル:** `tests/progress/test_plan_run.py`、`tests/domains/relay/test_relay_hub.py`
- **変更内容:** 指示の項目を持たないスナップショットの並びから出る操作の列、指示の無い消えたレーンは知らせだけ、別の席の登録は項目なしで断る、混在の断り（違うメジャー・10.x）を縛る。既にあるテストが縛る分は足さない
- **満たす受け入れ条件:** 6・10 の前提、非機能の移行性
- **進め方:** テストの追加だけ（今のコードで通ることを CI で見る）。テスト駆動の「先に落ちる」は当てない

### Task 2: 起動の途中のラッパーをバージョンの記録を待って判定する

- **対象ファイル:** `domains/relay/registry.py`・`hub_decide.py`・`hub.py`・`wrapper.py`、`contracts/named_cap.py`、`contracts/limits/relay.version-wait.json`、`tests/domains/relay/test_relay_decide.py`・`test_relay_hub.py`・`test_relay_wrapper.py`
- **変更内容:** `_version`・`running`・`unrecorded`・`settled`、ハブの `_unready`・`_resend`・`submit`、ラッパーがロックの直後に状態を書く
- **満たす受け入れ条件:** 14
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 3: 起動の入力の形とリポジトリの識別を共通の部品にする

- **対象ファイル:** `contracts/conductor_input.py`、`core/repo_identity.py`、`progress/command.py`、`progress/lane/launch.py`、`tests/progress/test_lane_launch.py`
- **変更内容:** `compose`・`parse`・`advances`・`of_checkout`。`repo_id` を `core` へ移し、`launch.prompt` は `compose` を呼ぶ（文は変えない）
- **満たす受け入れ条件:** 無し（Task 4・8 の前提）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 4: リレーハブの止めない置き換え・停止の時刻・断りの項目

- **対象ファイル:** `domains/relay/hub.py`・`registry.py`・`cli.py`・`wrapper.py`（起動の試行の識別子を状態に残す）、`contracts/named_cap.py`、`contracts/limits/relay.stop-record.json`・`relay.launch-record.json`、`contracts/schemas/io/relay.result.schema.json`、`tests/domains/relay/`
- **変更内容:** 新しい種別 `replace-guarded`（`--if-stopped`・`--keep-seat`・`--attempt`）、`--repeat-only` と起動の控え（書く・戻す・消す、所有者だけが読める権限）、停止の要求の種別 `stop-recorded`、`older-hub`、`_occupied`・`_same_work`、`no-seat`、`record_stop`・`read_stops`・`stopped_since`、`--repo-id`、`--unless-stopped-since`・`--no-wait`、`ls` の `metrics.stops`
- **満たす受け入れ条件:** 7・13 のハブの側
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 5: 順番表の指示と、回答の番号の照合

- **対象ファイル:** `plugins/ndf/contracts/workflow/progress.json`、`progress/lane/__init__.py`・`types.py`・`fold.py`、`progress/plan/cli.py`（`row resumed`）、`progress/plan/run.py`（`last_moved`・`first_input`）、`progress/lane/launch.py`（`resume_commands`・`with_answer`）、`progress/gate/entry.py`、`domains/loop/cli.py`・`control_decide.py`、`progress/store.py`（`open_readonly`）、スキーマ（`lanes.result`・`loop.result`・`progress.result`）、関係するテスト
- **変更内容:** 事象と畳み込み、`request_recovery`（呼び手は Task 9）、`record_resumed` の照合、`progress next` と `loop get` の断り、`loop start --takeover`、回答の後の入力が番号と本文を持つ。番号を出す側と照らす側は同じタスクで入れる
- **満たす受け入れ条件:** 8 の入力の側、不変条件 I1
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 6: リリースのリクエストの開き直し

- **対象ファイル:** `progress/gate/asking.py`・`release.py`、`progress/plan/__init__.py`（`record_release`・`RELEASE_KIND`）、`tests/progress/gate/test_gate_release.py`、`tests/progress/test_plan.py`
- **変更内容:** `plan_request` が同じ `id` のうち回答を持つもの、無ければ開いているものを返し、回答なしで閉じたものを無いとする（選ぶ順は詳細設計書）。`record_release` は同じ提示への回答を 1 つにする
- **満たす受け入れ条件:** 9
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 7: 指示の扱いの判断

- **対象ファイル:** `progress/plan/run_types.py`・`recovery_decide.py`・`run_decide.py`、`progress/lane/liveness.py`、`tests/progress/test_plan_run.py`・`test_plan_run_stall.py`・`test_lane_liveness.py`、`tests/progress/test_plan_recovery_decide.py`（新設）
- **変更内容:** 型を移して項目を足し、`classify`・`asking_open`・`settle`・`candidates`・`after_launch`・`old_failures`・`stale`・`woken`・`waits_from` を入れる。指示を書く呼び手はまだ無いので、動きは変わらない
- **満たす受け入れ条件:** 6・9・10・11 の判断の側
- **進め方:** 型の移動（振る舞いを変えない）を先に 1 コミットにし、その後は失敗するテスト → 通す最小実装

### Task 8: 耐久ワークフローの読み取りと起動し直し

- **対象ファイル:** `progress/plan/recovery.py`・`run.py`、`progress/lane/launch.py`・`machine.py`、`tests/progress/test_plan_run.py`・`test_lane_launch.py`、`tests/progress/test_plan_recovery.py`（新設）
- **変更内容:** `targets`・`facts_for`・`log_recovery`、`observe`・`launch_lane`・`first_input`、`replace`・`read_spawn`・`listing`・`recover_commands`。順番表へ指示を直に書いたテストで、起動し直しを端から端まで確かめる
- **満たす受け入れ条件:** 2・3・6・7・8・9・10・11・13、非機能の運用・保守性
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 9: `start`・`run` の起動し直しと引き継ぎ

- **対象ファイル:** `core/durable.py`・`durable_locks.py`・`durable_sweep.py`、`progress/plan/handoff.py`・`run.py`（`advance`・`target_id`・`detach`）・`__init__.py`・`cli.py`、`contracts/limits/parallel-run.handoff.json`、`contracts/schemas/io/lanes.result.schema.json`、`tests/core/test_durable.py`、`tests/progress/test_plan.py`、`tests/progress/test_plan_handoff.py`（新設）
- **変更内容:** `session` の差し替え、`resume`・`send_to`・`steps`、引き継ぎ中の印と `restore_retired`・`holds_runs`（印を見ない退避の後でも同じ実行を再開するテストと、復元の途中の中断のテストを含む）、`start_run` ほか、`run` の 3 つの引数、引き継ぎの待ちの間隔と上限、`status` の `handover` と `handover` の知らせ。`start_run` と引き継ぎの待ちは、起動・ロック・時計を差し替える。依存の定義の DBOS を実際に動かすテストは、設計書の「テスト設計」が定める 2 本までにする
- **満たす受け入れ条件:** 1・4・5・12
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 10: 起動し直しの待ちの表示

- **対象ファイル:** `progress/plan/recovery.py`（`waits`）・`__init__.py`・`cli.py`、`tests/progress/test_plan.py`・`test_plan_recovery.py`
- **変更内容:** `status` が耐久の記録を読み、上限で待つ起動し直しに `machine_wait` を載せる
- **満たす受け入れ条件:** 非機能の運用・保守性（待ち）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 11: 手順書

- **対象ファイル:** `plugins/ndf/skills/development-workflow/references/parallel.md`
- **変更内容:** 詳細設計書の「手順書」の項目を書く
- **満たす受け入れ条件:** 15
- **進め方:** 文書だけ（テスト駆動を当てない。文言のテストは書かない）。書くコマンドは打って確かめる

## レビューの単位

どの単位も、終えた時点でテストが通り、今の動きが壊れない。指示を書く呼び手は単位 6 で入るので、単位 5 までは利用者の再開の動きは変わらない。

| 単位 | 含むタスク | 満たす受け入れ条件 | 実行順 | 見込みの差分の行数 | 実際の行数 |
| --- | --- | --- | --- | --- | --- |
| 起動直後の判定 | Task 1・2 | 14 | 1 | 約 400 | |
| ハブの要求 | Task 3・4 | 無し | 2 | 約 850 | |
| 順番表と回答の番号 | Task 5・6 | 無し | 3 | 約 750 | |
| 指示の扱いの判断 | Task 7 | 無し | 4 | 約 900 | |
| 起動し直し | Task 8 | 2・6・7・8・9・10・11・13 | 5 | 約 850 | |
| 開始と引き継ぎ | Task 9・10 | 1・3・4・5・12 | 6 | 約 950 | |
| 手順書 | Task 11 | 15 | 7 | 約 60 | |

行数は、テストを含む追加と削除の和の見込みである。次のコマンドで数える（生成するファイルは数えない）。

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude)plugins/ndf/docs/contracts' ':(exclude)plugins/ndf/contracts/schemas/io/*.args.schema.json'
```

400 行を超える単位は、依存の途中で切ると単独で動かないので分けない。実装で 1,000 行を超えそうなら、タスクの境で単位を分け直す。

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 行数の安全網（1,000 行）に近いのは `progress/command.py`（1,000 行）・`domains/relay/wrapper.py`（953 行）・`core/durable.py`（877 行）。`command.py` は Task 3 で `repo_id` が出て減る。`wrapper.py` の増分は数行、`durable.py` は約 50 行で収まる。判断の型の分割（`run_types.py`）は Task 7 の最初のコミットで行う |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `progress/plan/run.py` と `recovery.py` の読み取りの重複、`gate/entry.py` と `domains/loop/cli.py` の回答の断りの結果の組み立て、`hub.py` の断りの項目の組み立て | 複数の単位が同じファイルを触り、同じ形の処理が 2 か所にできる |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 途中の耐久の記録の再生が、新しいコードで別の操作の列になる | Task 1 の退行テストを先に置き、新しい操作はスナップショットの新しい項目があるときだけ打つ |
| DBOS の取り消しと再開が、依存の定義のバージョンで確かめと違う | Task 9 で、DBOS を実際に動かすテスト（2 本まで）を置いて確かめる。違えば設計へ戻す |
| `ndf relay spawn` を打つ導入が、新しい引数を知らないバージョンになる（バージョンを戻した直後） | 起動の失敗として知らせる（今の失敗の扱い）。打ち直しは新しいバージョンで通る |
| 更新の前から動くハブが停止の時刻を書かない | 停止の記録が無ければ起動する側に倒れる。配布後の確認で、バージョンをまたぐ再開を見る |
| `core/durable.py` が行数の安全網を超える | 超える場合は、待ちの一覧の関数を別のモジュールへ移す |
| #4522・#4680・#4261 と同じファイルを触る | 単位の Pull Request のマージで差分を合わせる |

## 切り戻し手順

新しいバージョンが書いた途中の耐久の記録は、前のバージョンでは再生できない。起動し直しの操作などを打った位置で、前のバージョンの判断は別の操作を打つので、DBOS が再生を止める。そこで、前のバージョンへ戻す前に、途中の記録を終わらせる。前のバージョンは、区切り停止で終わった記録を再生せず、次の番号の ID で新しく始める（今の `advance` の `OUTCOMES_RESTARTABLE`）。

1. 新しいバージョンのまま、実行中の計画ごとに `ndf lanes stop <計画名> --reason "切り戻しのため区切り停止"` を打つ。区切りで止めた計画と中止した計画には打たない（今の `stop` は区切りで止められずに断る）
2. すべての耐久ワークフローが終わったことを、`env -u NDF_PROGRESS_DB ndf plan pending` で確かめる。このコマンドは、終わっていない実行（`PENDING`・`ENQUEUED`・`DELAYED`）を耐久の記録から読むだけで、何も起動せず、指示も書かない。`env -u` は、`NDF_PROGRESS_DB` があると別の DB を読み、計画の耐久の記録を見ないためである
   - 計画の実行は、`run` の欄がその計画の記録の名前である行（下の「記録の名前の求め方」）。行が無ければ終わっている。区切り停止と中止の断念で終わった記録も、行は出ない。`ndf lanes status` の計画の状態は、停止を要求した時点で区切り停止になるので、この確認には使わない
   - 行があり、`ndf lanes run` が動いていれば、終わるのを待つ。実行中の作業は終わりまで流れるので、回答を待つ作業には回答する
   - 行があり、`run` が動いていない計画だけ、下の「`--instructed` の `run` を打つ前の確かめ」を済ませてから、`ndf lanes run <計画名> --instructed` で進める。行の無い計画には打たない。終わった記録に打つと、次の番号の ID で新しい実行を作るためである
   - ラッパーが消えたレーン（`ndf lanes status` の生死の判定が `ended`）は、処理の済んでいない再開の指示が無ければ、`--instructed` で進めても起動し直されない。作業が終わらず、行も消えない。`ended` のレーンが残って行が消えない場合は、下の「消えたレーンが残る場合」で分ける
   - 警告に読めないファイルがあれば、その記録は確かめられていない。原因を直して打ち直す
   - 引き継ぎ中の印（`<記録の名前>.handover`）が残る計画は、行が無くても終わっていない。取り消した記録は行に出ないためである。上の「行の無い計画には打たない」より、下の「引き継ぎ中の印が残る場合」を先に当てる

   **`--instructed` の `run` を打つ前の確かめ**: `--instructed` は再開の指示を新しく書かないが、前に打った `ndf lanes start` が書いた指示は処理する。`start` は指示を記録してから引き継ぎ中の印を書くので、印が無くても、中断した `start` の指示が残っていることがある。指示が処理済みかは外から確かめにくいので、印の有無にかかわらず残っているものとして扱う。

   1. `ndf lanes status` で、生死の判定が `ended` のレーンを調べる
   2. その中に起動し直せないレーン（意図して止めたもの）があれば、`run` を打つ前に `ndf relay stop <名前>` を打ち直す（ラッパーの名前は `ndf relay ls` と `run.log` で確かめる）。ラッパーが動いていなくても停止の時刻が残り、指示より後の停止は、その指示での起動を取り消す。止めたままのレーンの作業は終わらないので、行が残る場合は「消えたレーンが残る場合」で分ける

   **引き継ぎ中の印が残る場合**: `ndf lanes start` は打たない。再開の指示を書き、区切りで止めた計画を実行中に戻すので、意図して止めたレーンが起動し直され、次の作業も始まる。次の順で、区切り停止のまま引き継ぎを終わらせる。

   1. `ndf lanes status` の `handover` が `waiting` なら、引き継ぎを行う `run` が動いているので、終わるのを待つ
   2. 上の「`--instructed` の `run` を打つ前の確かめ」を行う
   3. `ndf lanes run <計画名> --instructed` を打つ。この `run` は、実行のキーのロックを取った後に、退避された記録を戻し、取り消した実行を再開して印を消す。指示は書かず、計画の状態も変えないので、次の作業は始まらない。前のバージョンの `run` がロックを持ったままで止める場合は、設計書の[「止めてよいプロセスの確かめ」](./issue-4575-design.md#前のバージョンの-run-からの引き継ぎ)で今のロックの持ち主を特定してから止める。`run.log` の pid だけでは止めない
   4. `env -u NDF_PROGRESS_DB ndf plan pending` を再実行し、未完了の計画が残っていないかを確かめる

   **消えたレーンが残る場合**: 再開の指示は計画の単位でしか書けず、レーンを選べない。指示を書くと、停止した後の指示になるので、意図して止めたレーンも起動し直される。そこで、その計画の消えたレーンを次のように分ける

   | 消えたレーン | すること |
   | --- | --- |
   | どれも起動し直してよい | `ndf lanes run` が動いていれば終了させ、`ndf lanes run <計画名>`（`--instructed` を付けない）を打つ。この形は実行中の作業へ指示を書き、計画は区切り停止のままなので次の作業は始まらない。その後、`env -u NDF_PROGRESS_DB ndf plan pending` を再実行し、未完了の計画が残っていないかを確かめる |
   | 起動し直せないもの（意図して止めたもの）が 1 つでもある | 切り戻しを中断する。版は戻さず、revert もしない。記録はそのまま残り、新しいバージョンで使い続けられる。その計画を続けると決めた時点で `ndf lanes start <計画のファイル>` を打つ（止めたレーンも起動し直される）。切り戻しは、その作業が終わってから手順 1 でやり直す |

3. 版を戻す直前に、手順 2 を終えたかに関わらず、計画の耐久の記録の写しを取る。写し先は `<Git 共通ディレクトリ>/ndf/state/dbos/rollback-backup/<日時>/<記録の名前>.sqlite` で、片付けは `rollback-backup/` の下を消さない。`<日時>` は手順 3 を打つたびに変え、`mkdir -p -m 700` で作る。記録のファイルが既に無い計画（終わって退避された記録）は写さない。手順 2 を飛ばす場合は、先に `ndf lanes run` を終了させる

   次の「写しのコマンド」は、写し先の名前に `.partial` を付けた別名のファイルへ写し、整合性の確認（`PRAGMA quick_check`）が通ってから写し先の名前へ改名する。改名まで終わった写しを「確定済みの写し」と呼ぶ。中断や容量不足で止まった場合は `.partial` だけが残り、写し先の名前のファイルはできない。`.partial` は復元に使わず、`<日時>` を変えて打ち直す。コマンドが 0 でない終了コードで終わったら、手順 4 へ進まない。

   別名のファイルは、所有者だけが読み書きできる権限（`0600`）で先に作る。`sqlite3.connect` に作らせると、権限がそのときの umask で決まり、共有の環境では、記録に残る非公開の計画や工程の結果をほかの利用者が読めるようになるためである。写し先か別名のファイルが既にあれば、何も書かずに失敗する。`cp` では代えない（WAL の内容が漏れ、権限も保証できない）

   ```bash
   python3 -c 'import os,pathlib,sqlite3,sys
   src,dst=sys.argv[1:3]; tmp=dst+".partial"
   if os.path.exists(dst): sys.exit("写し先が既にある: "+dst)
   os.close(os.open(tmp, os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600))
   s=sqlite3.connect(pathlib.Path(src).resolve().as_uri()+"?mode=ro", uri=True); d=sqlite3.connect(tmp); s.backup(d)
   ok=d.execute("PRAGMA quick_check").fetchone()[0]; d.close()
   if ok!="ok": sys.exit("写しが壊れている: "+tmp)
   os.rename(tmp,dst)' <写す元> <写し先>
   ```

   この「切り戻し手順」と下の復旧の節のコマンドは、どれも SQLite へ渡すパスを `Path(...).resolve().as_uri()` で URI に直す。パスをそのまま `file:` の後ろへ埋め込むと、`?` や `#` を含むパスでは別のパスが開かれるためである。

   写しが確定したら、**今回の切り戻しの控え**として、写しの `<日時>` と、戻す対象の実行（終わっていない実行）の ID と作成の時刻を残す。復元のときに、使う写しがこの実行を持つことを確かめるためである。次のコマンドの出力（1 行が 1 件の「ID 作成の時刻」）を、写しの名前に `.runs` を足したファイル（`<記録の名前>.sqlite.runs`）に書く。コマンドが 0 でない終了コードで終わったら、手順 4 へ進まない。出力が空なら終わっていない実行は無く、下の「戻した後に再生で止まった場合」の対象にならない。

   ```bash
   python3 -c 'import pathlib,sqlite3,sys
   c=sqlite3.connect(pathlib.Path(sys.argv[1]).resolve().as_uri()+"?mode=ro", uri=True)
   for r in c.execute("select workflow_uuid, created_at from workflow_status where status in (?,?,?)", ("PENDING","ENQUEUED","DELAYED")): print(*r)' <写し> > <写し>.runs
   ```
4. 単位ごとの Pull Request を新しい順に revert して出し直し、そのバージョンで `ndf lanes start <計画のファイル>` を打つ

記録の形の番号は変えず、移行は無い。書いた `row_recovery_requested` の事象は、前のバージョンが読み飛ばすので残してよい。`stops.json`、起動の控え（`launches/`）、引き継ぎ中の印は読まれないだけになる。

**記録の名前の求め方**: `python3 -c 'import hashlib; print("run-" + hashlib.sha256(b"lanes-<計画名>").hexdigest()[:32])'`。記録のファイルは `<Git 共通ディレクトリ>/ndf/state/dbos/<記録の名前>.sqlite` である。

### 戻した後に再生で止まった場合

終わっていない実行を残して版を戻すと、DBOS は再生の失敗を実行の `ERROR` として記録し、`ERROR` の実行は再開できない。この場合は、「切り戻し手順」の手順 3 で取った写しへ記録を戻し、新しいバージョンで続ける。写しは、起動済みのステップの結果、起動の回数、停止を適用済みとする判断を持つ。作業の並びと回答は順番表（ステートマシンの DB）にあるので失われない。

1. 新しいバージョンを入れ直す
2. 計画の `ndf lanes run` が動いていないことを確かめる
3. 今の記録を移す前に、使う写しを確かめる。使うのは、今回の切り戻しの控えを残した `<日時>` の確定済みの写し（`.partial` の付かない `<記録の名前>.sqlite`）である。それより前の `<日時>` の写しは使わない。同じ名前の計画の別の実行や、同じ実行の古い位置を持つことがあり、済んだ起動や停止の判断を失うためである。`<記録の名前>.sqlite.runs` の各行について次のコマンドを打ち、どれも `ok` を出すことを確かめる。コマンドは、整合性、DBOS の表（`workflow_status`・`operation_outputs`）、その ID と作成の時刻を持つ終わっていない実行の 3 つを確かめる。空の SQLite も整合性の確認だけなら通るので、実行まで照らす。控えが無いか、1 行でも `ok` を出さなければ、今の記録を移さずにここで中断する

   ```bash
   python3 -c 'import pathlib,sqlite3,sys
   path,wid,created=sys.argv[1:4]
   c=sqlite3.connect(pathlib.Path(path).resolve().as_uri()+"?mode=ro", uri=True)
   if c.execute("PRAGMA quick_check").fetchone()[0]!="ok": sys.exit("写しが壊れている")
   tables={r[0] for r in c.execute("select name from sqlite_master where type=?", ("table",))}
   if not {"workflow_status","operation_outputs"}<=tables: sys.exit("DBOS の表が無い")
   q="select 1 from workflow_status where workflow_uuid=? and created_at=? and status in (?,?,?)"
   if c.execute(q,(wid,int(created),"PENDING","ENQUEUED","DELAYED")).fetchone() is None: sys.exit("対象の実行が無い: "+wid)
   print("ok")' <写し> <ID> <作成の時刻>
   ```
4. `dbos/` の下に `replay-error/` を作り、今の記録（`<記録の名前>.sqlite` と、同じ名前で始まる `-wal`・`-shm`・`-journal`）を移す。消さない
   - そのうえで、「切り戻し手順」の手順 3 にある「写しのコマンド」で、確かめた確定済みの写しを `dbos/<記録の名前>.sqlite` へ戻す（写す元が写し、写し先が `dbos/` の下）。戻した記録も `0600` になる。写しは残す。途中で止まって `dbos/<記録の名前>.sqlite.partial` が残った場合は、それを消してから打ち直す
5. `ndf lanes run <計画名> --instructed` を打つ。写しを取った時点の実行から続く。再開の指示を書かないので、停止を適用済みとする判断はそのまま効く。消えたレーンが残る場合は、`ndf lanes start` を打たず、「切り戻し手順」の「消えたレーンが残る場合」で分ける
6. この節の復旧が済んだら、「切り戻し手順」の手順 1 からやり直す

## 完了の定義

- [ ] 受け入れ条件 1〜15 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] 非機能の条件（移行性・運用と保守性）を、設計書の「テスト設計」の行で確かめている
- [ ] CI の pytest・構造と規約の検査・lint が通る
- [ ] 手動の確認（2 本以上のレーンのラッパーと `ndf lanes run` を終了させてから `start`）を行うか、行っていないことを記録する
- [ ] 「切り戻し手順」を実物の 11.0.52 で確かめる（新しいバージョンで起動し直しを記録した計画を区切りで止め、`plan pending` で終了を確かめて、11.0.52 の `start` で再開できる。また、終わっていない実行を残して 11.0.52 へ戻して再生で失敗させ、「戻した後に再生で止まった場合」の手順で写しから続けられる）か、行っていないことを記録する
- [ ] 設計書の「配布後の確認」の 4 つは、リリース後テストへ渡す
