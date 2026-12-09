# プランのステップの打ち切り: 上限で打ち切ったら、ステップが起動した worker の claude -p まで止まるの実装計画（#5004）

受け入れ条件のハッシュ値: #5004=f1055b9f7f62

## 関連リンク

- 要求仕様: [issue-5004-requirements.md](./issue-5004-requirements.md)
- 設計書: [issue-5004-design.md](./issue-5004-design.md)、詳細設計書: [issue-5004-design-detail.md](./issue-5004-design-detail.md)
- モード: `standard`（スプリントの課題が 5 つ（#4336・#4592・#4806・#5004・#5164）あり、実装計画を省く条件「課題 1」に当たらない）

## 修正対象

詳細設計書の「モジュールマップ」からコピーした。`worker.py` を分ける準備（Task 1）の 2 行は、コピー元に無いので足した（理由は Task 1）。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/core/worker.py` | 準備: 実装計画の書き換え（`_plan_state_dir`〜`list_edits`）を新しいモジュールへ移す。本体: `_cmd_run` が `ndf worker run` の間だけ SIGTERM を中断として受ける（`_sigterm_exits` を新設） |
| `plugins/ndf/src/ndf/core/worker_plan_edit.py` | 新設（準備）。`worker.py` から移した実装計画の書き換え |
| `plugins/ndf/src/ndf/process_group.py` | マーカーを持つプロセスを探して止める `stop_marked`・上限つきで出力を回収する `collect_stderr`・`grace_seconds`・`_marked`・`_marker_of`・`MarkedStop` を新設 |
| `plugins/ndf/src/ndf/core/plan/steps.py` | `run`・`ensure_previous_stopped` を変え、`_launch`・`_write_pid` に引数 `launch`（と `created`）を足し、`_created_of` を新設。マーカーを作って子の環境と子の記録へ書き、打ち切りとやり直しの前にマーカーで止める |
| `plugins/ndf/contracts/domains/env.json` | 環境変数 `NDF_STEP_LAUNCH` の行を足す |
| `plugins/ndf/tests/process_group/test_process_group.py` | `stop_marked`・`collect_stderr` の単体テスト |
| `plugins/ndf/tests/core/plan/test_steps.py` | 打ち切りとやり直しの前の停止のテスト |
| `plugins/ndf/tests/core/test_worker_launch.py` | SIGTERM のテスト。準備では、移した関数を参照するテストの読み込み先を直す |

## タスク分解

分け方と順番の理由は次のとおりである。

- 変更の種類は不具合なので、本体の最初のタスク（Task 2）は、打ち切りで子孫が残ることの再現テストから始める
- その前に、`worker.py`（989 行）を上限 1,000 行より下げる準備（Task 1）を置く。Task 4 の SIGTERM のハンドラを足すと上限を超えるためである
- 止める部品（Task 2）を先に作る。ステップの打ち切り（Task 3）と、同じスプリントの #4806 の見張りの両方が、この部品を呼ぶからである
- SIGTERM のハンドラ（Task 4）は `steps.py` を触らず、Task 2・3 とは独立して確かめられる

### Task 1: `worker.py` から実装計画の書き換えを移す

- **対象ファイル:** `plugins/ndf/src/ndf/core/worker.py`、`plugins/ndf/src/ndf/core/worker_plan_edit.py`（新設）、`plugins/ndf/tests/core/test_worker_launch.py`
- **変更内容:** 実装計画の書き換え（`_plan_state_dir`・`_new_text`・`_backup_path`・`_replace_plan`・`_append_plan_edit`・`edit_plan`・`_rows`・`list_edits`、約 100 行）を `worker_plan_edit.py` へ移し、呼ぶ側の読み込み先を直す。振る舞いは変えない。コピー元に無いファイルを足すのは、`worker.py` が 989 行あるためである。Task 4 の差分で、`ndf check` の行数の上限（`plugins/ndf/src/ndf/checks/rules.json` の `structure.max_lines` 1,000 行）を超える
- **満たす受け入れ条件:** 無し（振る舞いを変えない準備）
- **進め方:** 移す前と後で `plugins/ndf/tests/core/` のテストが同じ結果になることを確かめる。テストを新しく書かないのは、振る舞いを変えないためである

### Task 2: マーカーを持つプロセスを探して止める部品を作る

- **対象ファイル:** `plugins/ndf/src/ndf/process_group.py`、`plugins/ndf/tests/process_group/test_process_group.py`
- **変更内容:** `stop_marked`・`collect_stderr`・`grace_seconds`・`_marked`・`_marker_of`・`MarkedStop` を新設する。止め方は今の組の停止と同じ SIGTERM・猶予・SIGKILL の手順を使う
- **満たす受け入れ条件:** 無し（Task 3 が使う部品。受け入れ条件は Task 3 で縛る）
- **進め方:** 設計書の「テスト設計」の「4」「決定 4（判定の分け方）」「決定 1」「決定 4」の行を、プロセスの一覧を差し替えた失敗するテストとして先に書き、通す最小の実装を足して整理する

### Task 3: ステップの打ち切りとやり直しの前に、マーカーで子孫を止める

- **対象ファイル:** `plugins/ndf/src/ndf/core/plan/steps.py`、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/tests/core/plan/test_steps.py`
- **変更内容:** `run` がマーカーを作って子の環境（`NDF_STEP_LAUNCH`）と子の記録へ書き、打ち切りでは組の停止 → マーカーでの停止 → 出力の回収の順に呼ぶ。`ensure_previous_stopped` は、組が終わっていてもマーカーを持つプロセスを止めてから次の子を起動する
- **満たす受け入れ条件:** 5004:1・5004:3・5004:4・5004:5
- **進め方:** 受け入れ条件 1 の再現テスト（打ち切りでマーカーの停止が呼ばれない今は落ちる）を先に書き、続けて 3・4・5 のテストを書いてから実装する

### Task 4: `ndf worker run` が SIGTERM を受けたら、worker を止めてから終わる

- **対象ファイル:** `plugins/ndf/src/ndf/core/worker.py`、`plugins/ndf/tests/core/test_worker_launch.py`
- **変更内容:** `_cmd_run` の間だけ SIGTERM のハンドラーを置く（`_sigterm_exits` を新設）。SIGTERM を受けたら、今の `adapters/claude._read_answer` の停止の経路を通して、終了コード 143 で終わる
- **満たす受け入れ条件:** 5004:2
- **進め方:** SIGTERM のハンドラーを直に呼ぶ失敗するテストを先に書き、通す最小の実装を足す

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| worker のエントリポイントを分ける | Task 1 | 無し | 220 | 1 | 無し | 3 |  |
| 打ち切りで子孫を止める | Task 2・3 | 5004:1・5004:3・5004:4・5004:5 | 480 | 1 | 無し | 4 |  |
| worker の SIGTERM | Task 4 | 5004:2 | 80 | 2 | worker のエントリポイントを分ける（worker.py を 1,000 行の上限より下げてから SIGTERM のハンドラを足す） | 7 |  |

分け方の理由: 準備（Task 1）は振る舞いを変えないので、ほかと混ぜずに 1 つの単位にする。根拠は `implementation-plan` の `pre-refactoring.md` の「別の Pull Request へ分ける」である。止める部品とステップの打ち切り（Task 2・3）は、部品を使う側が無いと受け入れ条件を確かめられないので 1 つの単位にまとめる。SIGTERM のハンドラ（Task 4）は別のファイルを触り単独でテストが通るので、別の単位にして準備の後に並列に流す。数えないパスは無い。

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | worker のエントリポイントを分ける、打ち切りで子孫を止める | worker のエントリポイントを分ける: incomplete の欠けの受け渡しのテスト（#4336）、runner.py を分ける（#4806）、run.py と command.py を分ける（#4806）、期限の方針と見張り（#4806）、やり直しの前の判定と起動（#4806）、停止結果と工程の失敗の結果（#4806）、記録を外すやり直し（#4806）、打ち切りで子孫を止める、終わりを受けたマーカーと読み終えた結果（#5164）、子の消失の見回りと結果（#5164）<br>打ち切りで子孫を止める: incomplete の欠けの受け渡しのテスト（#4336）、runner.py を分ける（#4806）、run.py と command.py を分ける（#4806）、worker のエントリポイントを分ける、worker の SIGTERM | 無し |
| 2 | worker の SIGTERM | worker の SIGTERM: incomplete の欠けの受け渡しのテスト（#4336）、runner.py を分ける（#4806）、run.py と command.py を分ける（#4806）、期限の方針と見張り（#4806）、やり直しの前の判定と起動（#4806）、停止結果と工程の失敗の結果（#4806）、記録を外すやり直し（#4806）、打ち切りで子孫を止める、終わりを受けたマーカーと読み終えた結果（#5164）、子の消失の見回りと結果（#5164） | worker のエントリポイントを分ける → worker の SIGTERM: worker.py を 1,000 行の上限より下げてから SIGTERM のハンドラを足す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | `worker.py` の実装計画の書き換えを `worker_plan_edit.py` へ移す（Task 1） | 測った値: `worker.py` 989 行・`steps.py` 319 行・`process_group.py` 158 行。`worker.py` は Task 4 の差分で行数の上限（1,000 行）を超える。同じファイルを触るタスクの割合は `worker.py` が 4 つのうち 2 つ（Task 1・4）、`steps.py` が 4 つのうち 1 つ。既存のテストは `test_steps.py` 12 件。`steps.py` は同じスプリントの 3 課題が触るが、#4806 が見張りを `lease.py` へ分けるので、ここでは整えない |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `steps.py` の子の記録の読み書き（この課題の `_created_of`・`_write_pid`、#4806 の `judge_record`・`_read_bytes`、#5164 の `_read_record`）と、`test_steps.py` のプロセスの一覧・子の起動の差し替え | 同じスプリントの 3 つの課題が、同じ子の記録を別々の関数で読み、同じテストのファイルに似た差し替えを足す。単位をまたいだ重複を見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `steps.py` を同じスプリントの #4806・#5164 も変え、並列に流すと衝突する | 単位のファイルの依存で #5004 → #4806 → #5164 の順に直列にする（設計書の「影響と危険」） |
| 別のセッションの孫まで OS が本当に止めるかは、自動テストで確かめない | 設計書の「未確認のまま残ること」の手動確認をリリース後に行う |

## 完了の定義

- [ ] 受け入れ条件（5004:1〜5004:5）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `standard` の確かめの段階（範囲のテスト・`ndf check`・cross-review の収束）を通す。詳しくは `quality-gates`
