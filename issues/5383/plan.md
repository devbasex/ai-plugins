# 並列開発: NDF のバージョンが上がったら、見守りプロセス・耐久ワークフロー・レーンを新しいバージョンにそろえる実装計画（#5383）

受け入れ条件のハッシュ値: #5383=743c07fd0e75

## 関連リンク

- 要求仕様: [requirements.md](requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/5383 ）。受け入れ条件は `5383:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [design.md](design.md)。詳細設計書: [design-detail.md](design-detail.md)
- モード: `standard`（公開インタフェースが変わり、触るファイルが 4 を超えるため、設計書と実装計画を省かない）

## 修正対象

詳細設計書の「モジュールマップ」と、構成要素ごとの関数の仕様から引き写す。テストのファイルは設計書の「設計の結果」から引き写す。パスは `plugins/ndf/` から書く。

| ファイル | 変える中身 |
| --- | --- |
| `src/ndf/version_env.py`（新設） | 環境を 1 つのバージョンにそろえる規則。`align`・`apply`・`same_major`・`_foreign` を新設し、`_resolve`・`_venv_home` を `session_env` から移す（決定 2） |
| `src/ndf/upgrade_handoff.py`（新設） | 引き継ぎ（`handoff.json`）と保留（`hold.json`）のファイル、プロセスの照合、記録の行。`process_started`・`ndf_command`・`same_lock_fd`・`write_private`・`handoff_path`・`read_handoff`・`read_hold`・`write_hold`・`next_hold`・`retry_seconds`・`log_line`。標準ライブラリだけで動かす |
| `bin/keep_back.py`（新設） | 見守りプロセスを N へ戻す戻り用のスクリプト。`go_back`（決定 6 の 4） |
| `bin/start.py` | `run_guarded` を新設し、移行直後の `lanes keep` の開始時の失敗を受けて N へ戻す。`main` から呼ぶ |
| `bin/ndf` | `stop_sync_failed` を新設し、依存の用意の失敗では uv の終了コード・理由・引数を `start.sync_failed` へ渡すだけにする（分岐は持たない） |
| `src/ndf/core/durable_locks.py` | 実行のロックの今の持ち主を返す `Holder`・`uses_file`・`run_holder` を新設する（決定 3） |
| `src/ndf/core/durable.py` | ロックのパスを 1 か所で作る `run_lock_path` を新設し、`run_lock` から呼ぶ |
| `src/ndf/progress/plan/keep_leftover.py`（新設） | 残った耐久ワークフローを照合して止める。`judge`・`look`・`stop_tree`・`remaining` |
| `src/ndf/progress/plan/keep_output.py`（新設） | 確かめの期間の子の出力を受けて分類する。`open_capture`・`relay_tail`・`classify` |
| `src/ndf/progress/plan/keep_upgrade.py`（新設） | 移行・保留・`lanes status` の項目。`Upgrade`・`arrive`・`child_env`・`save_hold`・`find_keeper`・`formats_for` |
| `src/ndf/progress/plan/keep.py` | `probe`・`_popen_run`・`_run_down_told`・`_observe_child`・`_hand_start`・`_hand_tell`・`_hand_migrate`・`run`・`hold_lock` を変える。`_hand_stop_leftover`・`_hand_fall_back`・`_hand_retry_new`・`_hand_settle`・`_hand_settle_origin` を新設し、`_stop_child`・`_read_outcome` を消す |
| `src/ndf/progress/plan/keep_decide.py` | `needs_probe`・`decide`・`_exited`・`_probed` を変え、`_no_child` を新設する。メジャーの違いで移らない判断と、残りを止める手・N での継続の判断を足す（決定 4・決定 6） |
| `src/ndf/progress/plan/cli.py` | `_cmd_keep`・`_cmd_run` の開始時に環境をそろえる。`_cmd_status` に `major`・`hold` の項目と `handoff.json` の書き込みを足す |
| `src/ndf/progress/plan/run_upgrade.py`（新設） | 耐久ワークフローの記録の行と合図の送信。`first_execution`・`entered`・`failed_before_resume`・`signal_lanes` |
| `src/ndf/progress/plan/run.py` | `observe` から `signal_lanes` を呼ぶ。ほかの耐久ステップには `first_execution` のデコレータを足すだけ。耐久ステップの並びと戻り値は変えない |
| `src/ndf/progress/plan/run_assemble.py` | 組み立てと承認の後のマージの 4 つの耐久ステップ（`assemble_release`・`give_up_assembly`・`settle_release`・`give_up_settlement`）に `first_execution` のデコレータを足すだけ。名前と戻り値は変えない |
| `src/ndf/progress/plan/run_decide.py` | 合図の宛先を選ぶ `upgrade_targets` を新設する |
| `src/ndf/progress/lane/launch.py` | `ndf relay upgrade` を 1 回打つ `upgrade` を新設する |
| `src/ndf/domains/relay/signals.py` | `upgrade.json`・`loaded.json` の読み書き。`write_upgrade`・`read_upgrade`・`update_upgrade`・`write_loaded`・`read_loaded` |
| `src/ndf/domains/relay/cli_upgrade.py`（新設） | `ndf relay upgrade`。`parser`・`run`・`check_target` |
| `src/ndf/domains/relay/cli.py` | `_parser` にサブコマンドを登録し、`HANDLERS` に 1 行足す |
| `src/ndf/domains/relay/switch_decide.py` | `judge_signal`・`_upgrade` を新設し、`decide` に `upgrade` の手を足す。`SectionState` に `upgrade_safe` を足す |
| `src/ndf/domains/relay/wrapper_upgrade.py`（新設） | 起動し直し・N での継続・読み込みの確かめ。`UpgradeSteps` の `_upgrade_state`・`_on_upgrade`・`_restart_pinned`・`_fall_back`・`_check_loaded`・`_hook_ready`・`_log_restart`・`managed_enabled` |
| `src/ndf/domains/relay/wrapper.py` | `_relaunch`・`_start`・`_state`・`_loop`・`_write_state` を変え、起動先の指定と状態の項目（`launched`・`launch`・`upgrade`）を足す |
| `src/ndf/domains/relay/wrapper_launch.py` | `LaunchFailure` を新設し、起動先を指定した起動し直しでは `_spawn_target` が失敗を区分で返す |
| `src/ndf/domains/relay/session_env.py` | `with_launched_ndf` を `version_env` を呼ぶ形にし、`should_drop`・`_resolve`・`_venv_home` を消す |
| `src/ndf/domains/relay/plugin_update.py` | `major_changed` の中身を `version_env.same_major` を呼ぶ形にする |
| `src/ndf/domains/relay/hub.py` | `listing` に `launched`・`launch`・`upgrade` を足す |
| `src/ndf/domains/hooks/guards/relay_busy.py` | `check` で、SessionStart のときに読み込んだバージョンを `loaded.json` に書く |
| `src/ndf/contracts/limits.py`・`contracts/schemas/limits.schema.json` | 上限の項目 `loaded_seconds` を足す |
| `contracts/limits/parallel-run.upgrade.json`（新設） | 試し直しの間隔と上限の回数、読み込みの記録を待つ秒 |
| `contracts/domains/env.json` | 列 `upgrade` と、変数 `NDF_UPGRADE_FROM`・`NDF_UPGRADE_ATTEMPT` を足す |
| `contracts/domains/ndf-files.json`・`contracts/hooks/guards.json` | 足すファイル（`stopping.json`・`handoff.json`・`hold.json`・`child-<回>.out`・`keep-back.out`・`upgrade.json`・`loaded.json`）と hook の説明 |
| `src/ndf/checks/children.json` | T1 の `packages` に `ndf.upgrade_handoff`・`ndf.version_env` を足す（設計書の「子の表の変更」） |
| `skills/development-workflow/references/parallel.md`・`relay.md` | 手で起動し直さなくてもそろう振る舞いに合わせる |
| `tests/identity/test_version_env.py`・`tests/domains/relay/test_relay_parts.py`・`tests/domains/relay/test_relay_decide.py`・`tests/domains/relay/test_relay_wrapper_upgrade.py`・`tests/domains/relay/test_relay_cli.py`・`tests/progress/test_plan_keep.py`・`tests/progress/test_plan_run_upgrade.py`・`tests/core/test_durable_locks.py`・`tests/bin/test_start.py` | 設計書の「テスト設計」の行を縛るテスト |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

分け方と順番の理由: 種類は不具合である（レーンの起動し直しは機能追加の部分）。そのため、最初に不具合を再現するテストを置く。不具合は、耐久ワークフローのコマンドが始まった後でも、名前 `ndf` が起動した側の古い `bin` を指すことである。続く順は、依存の向き（共有の部品 → 使う側 → 受け手）に合わせる。

1. 環境をそろえる規則（`version_env`）を先に作る。見守りプロセス・耐久ワークフロー・中継のすべてがこの規則を読むためである
2. 進行の側を、残りを止める → 移ってよいかの確かめ → N での継続の順に積む。残りを止める関数（`stop_tree`）は移行の手と N での継続の両方が使い、N での継続は移行の確かめが書く `handoff.json` を読むためである
3. 中継の側を、合図の受け口（`ndf relay upgrade` とシグナルファイル・ラッパーの状態の項目）→ 耐久ワークフローからの送信 → ラッパーの起動し直し → N での継続の順に積む。送る側は受け口のコマンドの約束に依存し、起動し直しは合図のファイルと状態の項目に依存するためである

どのタスクも 1 つの責務に閉じ、終わった時点で単独でテストが通るように分けた。

### Task 1: 耐久ワークフローのコマンドが始まった後でも `ndf` が古い `bin` を指す不具合の再現テスト

- **対象ファイル:** `plugins/ndf/tests/progress/test_plan_keep.py`
- **変更内容:** 次の振る舞いを縛るテストを足す。`PATH` の先頭が N の `bin` で、`NDF_CALLER_PATH` も N を指す環境から、`lanes keep`・`lanes run` のコマンドを開始する。そのとき、子へ渡す環境で `shutil.which("ndf")` が自分の根の `bin/ndf` を返す
- **満たす受け入れ条件:** 5383:1・5383:2
- **進め方:** 失敗するテストを書き、直す前のコードで落ちることを確かめてコミットする

### Task 2: 環境をそろえる規則を共通のモジュールへ移す

- **対象ファイル:** `plugins/ndf/src/ndf/version_env.py`・`plugins/ndf/src/ndf/domains/relay/session_env.py`・`plugins/ndf/src/ndf/domains/relay/plugin_update.py`・`plugins/ndf/contracts/domains/env.json`・`plugins/ndf/src/ndf/checks/children.json`・`plugins/ndf/tests/identity/test_version_env.py`・`plugins/ndf/tests/domains/relay/test_relay_parts.py`
- **変更内容:** `align`・`apply`・`same_major`・`_foreign` を新設し、`session_env` の `_resolve`・`_venv_home` を移す（決定 2）。`with_launched_ndf` と `major_changed` は新しい関数を呼ぶ形にする。環境変数の宣言に列 `upgrade` を足し、値を残す変数に `keep` を付ける。あわせて `NDF_UPGRADE_FROM`・`NDF_UPGRADE_ATTEMPT` を `set_by: ndf` で足す
- **満たす受け入れ条件:** 5383:1・5383:5・5383:6
- **進め方:** 失敗するテスト（設計書のテスト設計の 1・I1、1・決定 2、5、6、6・決定 2 の行）→ 通す最小の実装 → 整理。中継の既存のテスト（`test_relay_parts.py`・`test_relay_key_recovery.py`）が変えずに通ることで、中継の振る舞いが変わらないことを確かめる

### Task 3: 見守りプロセスと耐久ワークフローのコマンドの開始時に環境をそろえる

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/cli.py::_cmd_keep`・`plugins/ndf/src/ndf/progress/plan/cli.py::_cmd_run`・`plugins/ndf/tests/progress/test_plan_keep.py`
- **変更内容:** 両方のコマンドの開始時に、最初に `version_env.apply(os.environ, identity.ROOT)` を呼ぶ（決定 1）
- **満たす受け入れ条件:** 5383:1・5383:2・5383:3・5383:4
- **進め方:** 失敗するテスト（設計書のテスト設計の 2・3・4 の行）→ 通す最小の実装（Task 1 のテストも通る）→ 整理

### Task 4: 実行のロックの今の持ち主を返す

- **対象ファイル:** `plugins/ndf/src/ndf/core/durable_locks.py`・`plugins/ndf/src/ndf/core/durable.py::run_lock_path`・`plugins/ndf/src/ndf/core/durable.py::run_lock`・`plugins/ndf/tests/core/test_durable_locks.py`
- **変更内容:** `Holder`・`uses_file`・`run_holder` を新設し、ロックを取る側（`run_lock`）と同じ分岐で持ち主を返す。ロックのパスは `run_lock_path` の 1 か所で作る（決定 3 の 1）
- **満たす受け入れ条件:** 5383:7
- **進め方:** 失敗するテスト（設計書のテスト設計の 7・決定 3 の読み先の行）→ 通す最小の実装 → 整理

### Task 5: 残った耐久ワークフローを照合して止める

- **対象ファイル:** `plugins/ndf/src/ndf/upgrade_handoff.py::process_started`・`plugins/ndf/src/ndf/upgrade_handoff.py::ndf_command`・`plugins/ndf/src/ndf/upgrade_handoff.py::write_private`・`plugins/ndf/src/ndf/upgrade_handoff.py::log_line`・`plugins/ndf/src/ndf/progress/plan/keep_leftover.py`・`plugins/ndf/src/ndf/progress/plan/keep.py`・`plugins/ndf/src/ndf/progress/plan/keep_decide.py`・`plugins/ndf/contracts/domains/ndf-files.json`・`plugins/ndf/tests/progress/test_plan_keep.py`
- **変更内容:** `judge`・`look`・`stop_tree`・`remaining` を新設する（決定 3 の 2〜4）。`judge` の起動引数の照合（`argv`）は `ndf_command` で引数を取り出して行うので、`ndf_command` もこのタスクで作る（Task 7 の祖先の探索も同じ関数を使う）。ロックのファイルを開いているかの照合（`no_lock_file`）は相手のプロセスの `open_files()` を読むもので、自分のディスクリプタを確かめる `same_lock_fd` は使わない。そのため `same_lock_fd` は、使う `read_handoff` と同じ Task 8 で作る。見守りプロセスは子の起動の前に `look` で残りを調べ、`_hand_stop_leftover` で止める。移行の手（`_hand_migrate`）も `_stop_child` に代えて `stop_tree` を使う。停止の行を `run.log` に書く（決定 8）。`stopping.json` を保存先の宣言に足す
- **満たす受け入れ条件:** 5383:7・5383:8・5383:15
- **進め方:** 失敗するテスト（設計書のテスト設計の 7・I2、7・決定 3 の止め方の行）→ 通す最小の実装 → 整理

### Task 6: 外部へ操作する耐久ステップが、済んだ操作を打ち直さないことを確かめる

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/run.py`・`plugins/ndf/tests/progress/test_plan_run_upgrade.py`
- **変更内容:** 次の各耐久ステップが、打つ前に外部の状態を読むかを 1 つずつ確かめる（設計書の「未確認のまま残ること」）。対象は、レーンの起動（`launch_lane`）・組み立ての Pull Request の作成・承認の後のマージである。確かめがあるものはテストだけを足し、無いものに足す。`run.py` の外のファイルを直すことになったら、このタスクの変更内容に足す理由を書く
- **満たす受け入れ条件:** 5383:8
- **進め方:** 失敗するテスト（設計書のテスト設計の 8・決定 3 の行。外部の状態は偽の口で与える）→ 通す最小の実装 → 整理

### Task 7: メジャーバージョンが違う導入へは移らない

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/keep_decide.py`・`plugins/ndf/src/ndf/progress/plan/keep.py`・`plugins/ndf/src/ndf/progress/plan/keep_upgrade.py::find_keeper`・`plugins/ndf/src/ndf/progress/plan/keep_upgrade.py::formats_for`・`plugins/ndf/src/ndf/progress/plan/cli.py::_cmd_status`・`plugins/ndf/tests/progress/test_plan_keep.py`
- **変更内容:** 見守りプロセスの判断がメジャーを比べ、違えば移らず、導入済みのバージョンごとに 1 回だけ知らせる（`_probed`・`_hand_tell`・`_run_down_told`）。`lanes status` は祖先の見守りプロセスのメジャーが違えば、形の番号に `major` を足して返す（決定 4 の 1・2）
- **満たす受け入れ条件:** 5383:11
- **進め方:** 失敗するテスト（設計書のテスト設計の 11、11・決定 4 の行）→ 通す最小の実装 → 整理

### Task 8: 確かめた起動先へ移り、移った先で移行元を読む

- **対象ファイル:** `plugins/ndf/src/ndf/upgrade_handoff.py::handoff_path`・`plugins/ndf/src/ndf/upgrade_handoff.py::read_handoff`・`plugins/ndf/src/ndf/upgrade_handoff.py::same_lock_fd`・`plugins/ndf/src/ndf/progress/plan/keep_upgrade.py::Upgrade`・`plugins/ndf/src/ndf/progress/plan/keep_upgrade.py::arrive`・`plugins/ndf/src/ndf/progress/plan/keep_upgrade.py::child_env`・`plugins/ndf/src/ndf/progress/plan/keep_leftover.py::assembling`・`plugins/ndf/src/ndf/progress/plan/keep.py`・`plugins/ndf/src/ndf/progress/plan/keep_decide.py`・`plugins/ndf/src/ndf/progress/plan/cli.py::_cmd_status`・`plugins/ndf/contracts/limits/parallel-run.upgrade.json`・`plugins/ndf/src/ndf/contracts/limits.py`・`plugins/ndf/contracts/schemas/limits.schema.json`・`plugins/ndf/contracts/domains/ndf-files.json`・`plugins/ndf/tests/progress/test_plan_keep.py`
- **変更内容:** 移行の手は、子を止める前に導入済みの起動先を読み直し、確かめた起動先と同じときだけ移る。`execve` の引数は `lanes keep <計画> --lock-fd <fd>` だけにし、環境は確かめた起動先の根で `version_env.align` したものを渡す（決定 1。この変更を含まない古いバージョンへ戻すときも移行先の `ndf` を打たせるため）。`OSError` なら N のまま子を起動し直す（決定 6 の 1・3）。`lanes status` は、移ってよい結果を返すときに `handoff.json` を書く。M の見守りプロセスは、照合が合うときだけ移行元として読み、コマンドの開始の行を書く（決定 6 の 2、決定 8）。子へ `NDF_UPGRADE_FROM`・`NDF_UPGRADE_ATTEMPT` を渡す。上限の設定 `parallel-run.upgrade` を新設する。子の子孫に組み立てのプランがある間は、`lanes status` を打たず移行しない（決定 3 の 7。`assembling` と `needs_probe`）
- **満たす受け入れ条件:** 5383:4・5383:8・5383:14・5383:15
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは、設計書のテスト設計の 4・決定 1 の古いバージョンへ戻す移行と、8・決定 3 の組み立てのプランが走る間の待ちの行から書く。14 の起動先の確かめ、14・決定 6 の引数の形と `handoff.json` の照合、15・決定 8 の試みとコマンドの開始の行からも書く

### Task 9: 確かめの期間に M の子が動かなければ N の子で続ける

- **対象ファイル:** `plugins/ndf/src/ndf/upgrade_handoff.py::read_hold`・`plugins/ndf/src/ndf/upgrade_handoff.py::write_hold`・`plugins/ndf/src/ndf/upgrade_handoff.py::next_hold`・`plugins/ndf/src/ndf/upgrade_handoff.py::retry_seconds`・`plugins/ndf/src/ndf/progress/plan/keep_output.py`・`plugins/ndf/src/ndf/progress/plan/keep_upgrade.py::save_hold`・`plugins/ndf/src/ndf/progress/plan/keep.py`・`plugins/ndf/src/ndf/progress/plan/keep_decide.py`・`plugins/ndf/src/ndf/progress/plan/cli.py::_cmd_status`・`plugins/ndf/tests/progress/test_plan_keep.py`
- **変更内容:** 確かめの期間の子の出力を 0600 の一時ファイルへつなぎ、分類と終了コードだけを `run.log` に書く（決定 8）。期間の中で M の子が上限まで失敗したら、`handoff.json` の N の `bin/ndf` から子を起動し、`hold.json` に保留と次に試す時刻を書く（決定 6 の 5〜7）。`lanes status` は保留中の M について形の番号に `hold`（次に試す時刻と上限に達したか）を足す。見守りプロセスは `held` を受けたら、次に試す時刻まで `lanes status` を打たない（時刻は壁時計の秒で比べる）。上限なら打ち直さない。そのバージョンを知らせていなければ、`upgrade_failed` を 1 回書く。保留の状態は `hold.json` の `version` が自分のときだけ作る。`fall_back` と `retry_new` で失敗の回数を 0 に戻す。`retry_new` は、子の子孫に組み立てのプランがある間は選ばない（決定 3 の 7）。確かめの期間を越えた M の子は `settle` で `hold.json` を消し、N の子は `settle_origin` で `hold.json` を残して出力の写しだけを始める。`_read_outcome` を消して `summary` を写さない
- **満たす受け入れ条件:** 5383:6・5383:14・5383:15
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは、設計書のテスト設計の 6・決定 8 の子の出力、14 の N での継続、14・決定 6 の保留の試し直しと見守りプロセスの入れ替わりの行から書く。N での継続の前に照会しないことのテストも書く

### Task 10: M の見守りプロセスがコマンドの開始時に失敗したら N へ戻る

- **対象ファイル:** `plugins/ndf/bin/ndf`・`plugins/ndf/bin/start.py`・`plugins/ndf/bin/keep_back.py`・`plugins/ndf/src/ndf/progress/plan/keep.py::run`・`plugins/ndf/src/ndf/progress/plan/keep.py::hold_lock`・`plugins/ndf/tests/bin/test_start.py`
- **変更内容:** `bin/ndf` は依存の用意の失敗で、uv の終了コード・理由・引数を `exec python3 -I` で `start.sync_failed` へ渡すだけにする。`sync_failed` は、`lanes keep`・`lanes run` では uv の出力を載せず、`deps_missing` と終了コードだけを返す。`lanes keep <計画> --lock-fd <fd>` なら、`keep_back.go_back` を呼ぶ。分岐を Python の関数に置き、bash を起動せずにテストで確かめる。`start.py` は `lanes keep` の開始時の例外を受け、照合の合う `handoff.json` があれば `hold.json` を書いて N へ戻る（決定 6 の 4、決定 8）。`hold_lock` は、引き継いだディスクリプタを `closefd=False` で開く。`keep.run` は、ループに入る前の例外では、排他のディスクリプタを閉じずに上げる。そして、戻りの `execv` の前に継承する設定へ戻す。`go_back` は Task 9 の `next_hold`（`save_hold` と同じ関数）で次の保留を作り、移り直した M の `arrive` はその回数を引き継ぐ。戻る前に、環境を `NDF_CALLER_*` から呼び出し元の値へ戻す（`run_guarded` の経路では `version_env.apply` の前の写しを使う）
- **満たす受け入れ条件:** 5383:6・5383:14
- **進め方:** 失敗するテスト（設計書のテスト設計の 6・決定 8 の `bin/ndf` の行は `start.sync_failed` を呼んで確かめる。14・決定 6 の開始時の例外と依存の用意の失敗の行。`execv` と uv は偽の口で与え、bash も起動しない）→ 通す最小の実装 → 整理

### Task 11: `ndf relay upgrade` と合図のファイルを足す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/signals.py::write_upgrade`・`plugins/ndf/src/ndf/domains/relay/signals.py::read_upgrade`・`plugins/ndf/src/ndf/domains/relay/signals.py::update_upgrade`・`plugins/ndf/src/ndf/domains/relay/cli_upgrade.py`・`plugins/ndf/src/ndf/domains/relay/cli.py::_parser`・`plugins/ndf/src/ndf/domains/relay/cli.py::HANDLERS`・`plugins/ndf/contracts/domains/ndf-files.json`・`plugins/ndf/tests/domains/relay/test_relay_cli.py`
- **変更内容:** 複数の宛先を受け、宛先ごとに確かめて `upgrade.json` を書くコマンドを足す。`precondition` にする宛先は、`--to` が自分のバージョンでない宛先と、計画の記録の形の番号が違う宛先である。実行のロックの今の持ち主が `--to` のバージョンで動いていない宛先も `precondition` にする（決定 4 の 4、決定 6 の「記録の形の番号の扱い」）
- **満たす受け入れ条件:** 5383:11・5383:13・5383:14
- **進め方:** 失敗するテスト（設計書のテスト設計の 11・決定 6 の `ndf relay upgrade` の部分、14・決定 4 の直接打った合図）→ 通す最小の実装 → 整理

### Task 12: ラッパーの状態と一覧に起動したバージョンを載せ、読み込んだバージョンを記録する

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/signals.py::write_loaded`・`plugins/ndf/src/ndf/domains/relay/signals.py::read_loaded`・`plugins/ndf/src/ndf/domains/relay/wrapper.py::Wrapper._write_state`・`plugins/ndf/src/ndf/domains/relay/hub.py::listing`・`plugins/ndf/src/ndf/domains/hooks/guards/relay_busy.py::check`・`plugins/ndf/contracts/hooks/guards.json`・`plugins/ndf/contracts/domains/ndf-files.json`・`plugins/ndf/tests/domains/relay/test_relay_wrapper_upgrade.py`
- **変更内容:** `wrapper.json` と `ndf relay ls` に `launched`・`launch`・`upgrade` を足す。SessionStart の `relay-busy` が、起動の ID と自分の `plugin.json` のバージョンを `loaded.json` に書く（決定 6 の 9）
- **満たす受け入れ条件:** 5383:9・5383:15
- **進め方:** 失敗するテスト（状態と一覧の 3 項目、古いラッパーでは `launched` が null、`loaded.json` の中身）→ 通す最小の実装 → 整理

### Task 13: 耐久ワークフローのコマンドの開始・再開・再開の前の失敗を記録する

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/run_upgrade.py::entered`・`plugins/ndf/src/ndf/progress/plan/run_upgrade.py::first_execution`・`plugins/ndf/src/ndf/progress/plan/run_upgrade.py::failed_before_resume`・`plugins/ndf/src/ndf/progress/plan/run.py`・`plugins/ndf/src/ndf/progress/plan/run_assemble.py`・`plugins/ndf/src/ndf/progress/plan/cli.py::_cmd_run`・`plugins/ndf/tests/progress/test_plan_run_upgrade.py`
- **変更内容:** 次の 3 つの行を書く。コマンドの開始の行と、再開の行と、再開の前の失敗の行（`lock_busy`・`dbos_init_failed`・`recover_failed`）である。再開の行は、記録に無い最初の耐久ステップを実行し始めたときに書き、子へ渡す環境で解決した `ndf` のパスとバージョンを含む。`run.py` と `run_assemble.py` の耐久ステップにはデコレータを足すだけで、名前と順序は変えない（決定 8）
- **満たす受け入れ条件:** 5383:2・5383:8・5383:15
- **進め方:** 失敗するテスト（設計書のテスト設計の 8 の N の記録の再開、15・決定 8 の再開の行。DBOS は手元の SQLite で動かす）→ 通す最小の実装 → 整理

### Task 14: 耐久ワークフローが観測の中でレーンへ合図を送る

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/run_decide.py::upgrade_targets`・`plugins/ndf/src/ndf/progress/plan/run_upgrade.py::signal_lanes`・`plugins/ndf/src/ndf/progress/plan/run.py::observe`・`plugins/ndf/src/ndf/progress/lane/launch.py::upgrade`・`plugins/ndf/tests/progress/test_plan_run_upgrade.py`
- **変更内容:** 既存の耐久ステップ `observe` の中で、ラッパーの一覧を読んだ後に宛先を選び、1 回の `ndf relay upgrade` にまとめて送る。組が同じ合図が残る宛先へは送らず、失敗した宛先だけを間隔を空けて試し直し、上限で 1 回知らせる（決定 4 の 3〜7）
- **満たす受け入れ条件:** 5383:10・5383:11・5383:13
- **進め方:** 失敗するテスト（設計書のテスト設計の 11 の耐久ワークフローの部分、13・I4、13・決定 4 の 2 行）→ 通す最小の実装 → 整理

### Task 15: 切り替えの判断に `upgrade` の手を足す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/switch_decide.py`・`plugins/ndf/tests/domains/relay/test_relay_decide.py`
- **変更内容:** `judge_signal` で合図を受理するかを決める（起動の ID・送った耐久ワークフローの生存・`to`・メジャー・次に試す時刻）。`upgrade` の手を返すのは、`upgrade_safe` が真で作業が 0 件で、既存の手のどれにも当たらないときだけである（決定 5、決定 6 のラッパーの 1〜4）
- **満たす受け入れ条件:** 5383:9・5383:10・5383:11・5383:12・5383:13
- **進め方:** 失敗するテスト（設計書のテスト設計の 9・I3、10、11・決定 6 のラッパーの部分、12、13・I4 の行）→ 通す最小の実装 → 整理

### Task 16: 確かめた起動先で同じ会話を `--resume` で起動し直す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/wrapper_upgrade.py`・`plugins/ndf/src/ndf/domains/relay/wrapper.py::Wrapper._relaunch`・`plugins/ndf/src/ndf/domains/relay/wrapper.py::Wrapper._start`・`plugins/ndf/src/ndf/domains/relay/wrapper.py::Wrapper._loop`・`plugins/ndf/src/ndf/domains/relay/wrapper.py::Wrapper._state`・`plugins/ndf/tests/domains/relay/test_relay_wrapper_upgrade.py`
- **変更内容:** 子を止める前に、導入の一覧で M を確かめ、N の起動先を控える。止める直前の照合（`_stop_if_clear` の `allow`）を通してから、確かめた起動先で `--plugin-dir` を渡して起動する。次の 3 つの確かめを足し、`version_restart` の行を書く（決定 6 のラッパーの 5〜7・9、決定 8）
  - 管理設定の判定
  - 子を止める前の M の hook の仮想環境の確かめ（`_hook_ready`）
  - `loaded.json` による読み込みの確かめ
- **満たす受け入れ条件:** 5383:9・5383:12・5383:13・5383:15
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは、設計書のテスト設計の 9・決定 6、12・決定 6、13・I4 の戻した後の入れ直し、14・決定 6 の `--plugin-dir` と管理設定の行から書く

### Task 17: M で起動できないレーンを N で同じ会話のまま続ける

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/wrapper_launch.py`・`plugins/ndf/src/ndf/domains/relay/wrapper_upgrade.py`・`plugins/ndf/tests/domains/relay/test_relay_wrapper_upgrade.py`
- **変更内容:** 起動先を指定した起動し直しでは、`_spawn_target` が失敗を `LaunchFailure`（`stopped`・`child_left`・`start_failed` と終了コード）で返す。`start_failed` のときと、M の起動で読み込みを確かめられない（`load_unconfirmed`）ときは、控えた N で起動する。そして合図の起動の ID を書き換え、失敗の回数と次に試す時刻を引き継ぐ。理由は区分と終了コードから作り、例外の文を写さない（決定 6 のラッパーの 8、決定 8）
- **満たす受け入れ条件:** 5383:6・5383:14・5383:15
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは、設計書のテスト設計の 6・決定 8 の起動の失敗の行と、14・決定 6 のラッパーの行から書く。14・決定 6 で書くのは、N での継続・往復・`loaded.json` の無い N・`_spawn_target` の区分の行である

### Task 18: 手順書を手で起動し直さなくてもそろう振る舞いに合わせる

- **対象ファイル:** `plugins/ndf/skills/development-workflow/references/parallel.md`・`plugins/ndf/skills/development-workflow/references/relay.md`
- **変更内容:** `parallel.md` の見出し「この設計のバージョンへの入れ替え」と、`relay.md` の見出し「プラグインの更新とラッパーのバージョン」を、合図と起動し直しの振る舞いに合わせる
- **満たす受け入れ条件:** 無し（要求仕様書の検証手段の「手動確認（マージ前）」で、レビューする人が読んで確かめる）
- **進め方:** 手順書の変更なのでテスト駆動にしない（`.md` の文言を照合するテストは書かない）。書いた後、Task 14〜17 の振る舞いと手順書が合うことを読んで確かめる

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

分け方の理由: 見込みの差分は全体で 4,500 行ほどで、1 単位の上限の 1,000 行を超える。そのため、タスクの依存の向きで 8 つの単位に分ける。進行の側（環境 → 残りの停止 → 移行の確かめ → N での継続）と中継の側（合図の受け口 → 送信 → 起動し直し → N での継続）を、それぞれ共有の部品から使う側への順に並べた。どの単位も単独でテストが通り、終えた後も今の振る舞いを壊さない。同じファイルを名前の指定なしに触る単位の間には、どちらかを先にする依存を書いた。そのファイルは `test_plan_keep.py`・`keep.py`・`ndf-files.json`・`run.py`・`wrapper_upgrade.py` などである。7 つの単位が目安の 400 行を超える（警告）。`render` の分け方の案は、タスクごとに 1 単位へ割るもので、18 本の Pull Request になる。同じ `keep.py` と `test_plan_keep.py` を触る単位が直列に並ぶだけで、並列には流れない。そのため、上限の 1,000 行を超えない範囲で、1 つの判断と 1 つの記録の経路が 1 単位で読み切れるまとまりを残した。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 環境をそろえる | Task 1・2・3 | 5383:1・5383:2・5383:3・5383:4・5383:5・5383:6 | 480 | 1 | 無し | 1 |  |
| 残った耐久ワークフローを止める | Task 4・5・6 | 5383:7・5383:8・5383:15 | 690 | 2 | 環境をそろえる（同じ test_plan_keep.py を触る。止めた後に起動する子は、コマンドの開始時にそろえた環境で動く必要がある） | 2 |  |
| 移ってよいかの確かめ | Task 7・8 | 5383:4・5383:8・5383:11・5383:14・5383:15 | 640 | 3 | 残った耐久ワークフローを止める（移行の手が stop_tree で旧版の子を止める。keep.py・keep_decide.py・ndf-files.json・test_plan_keep.py も触る） | 3 |  |
| N での継続と戻り | Task 9・10 | 5383:6・5383:14・5383:15 | 730 | 4 | 移ってよいかの確かめ（N での継続が handoff.json と確かめた起動先を読む。keep.py・cli.py の _cmd_status・test_plan_keep.py も触る） | 4 |  |
| 合図の受け口 | Task 11・12 | 5383:9・5383:11・5383:13・5383:14・5383:15 | 530 | 4 | 残った耐久ワークフローを止める（ndf relay upgrade が実行のロックの持ち主（run_holder）を読む）、移ってよいかの確かめ（同じ ndf-files.json を触る） | 5 |  |
| 合図を送る | Task 13・14 | 5383:2・5383:8・5383:10・5383:11・5383:13・5383:15 | 520 | 5 | 合図の受け口（送る側が ndf relay upgrade の結果の形と一覧の launched を読む）、残った耐久ワークフローを止める（同じ run.py と test_plan_run_upgrade.py を触り、記録の行に upgrade_handoff.log_line を使う）、環境をそろえる（同じ cli.py の _cmd_run を触る） | 6 |  |
| レーンを起動し直す | Task 15・16 | 5383:9・5383:10・5383:11・5383:12・5383:13・5383:15 | 650 | 5 | 合図の受け口（upgrade.json・loaded.json の読み書きと、wrapper.py の状態の項目を使う。同じ test_relay_wrapper_upgrade.py を触る）、移ってよいかの確かめ（上限の設定 parallel-run.upgrade の loaded_seconds を読む） | 7 |  |
| N で続けるレーンと手順書 | Task 17・18 | 5383:6・5383:14・5383:15 | 340 | 6 | レーンを起動し直す（N での継続が wrapper_upgrade の起動し直しの上に積む。同じ wrapper_upgrade.py と test_relay_wrapper_upgrade.py を触る）、合図を送る（手順書が合図の送信の振る舞いを書く） | 8 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 環境をそろえる | 環境をそろえる: 無し | 無し |
| 2 | 残った耐久ワークフローを止める | 残った耐久ワークフローを止める: 無し | 環境をそろえる → 残った耐久ワークフローを止める: 同じ test_plan_keep.py を触る。止めた後に起動する子は、コマンドの開始時にそろえた環境で動く必要がある |
| 3 | 移ってよいかの確かめ | 移ってよいかの確かめ: 無し | 残った耐久ワークフローを止める → 移ってよいかの確かめ: 移行の手が stop_tree で旧版の子を止める。keep.py・keep_decide.py・ndf-files.json・test_plan_keep.py も触る |
| 4 | N での継続と戻り、合図の受け口 | N での継続と戻り: 合図の受け口、合図を送る、レーンを起動し直す、N で続けるレーンと手順書<br>合図の受け口: N での継続と戻り | 移ってよいかの確かめ → N での継続と戻り: N での継続が handoff.json と確かめた起動先を読む。keep.py・cli.py の _cmd_status・test_plan_keep.py も触る<br>残った耐久ワークフローを止める → 合図の受け口: ndf relay upgrade が実行のロックの持ち主（run_holder）を読む<br>移ってよいかの確かめ → 合図の受け口: 同じ ndf-files.json を触る |
| 5 | 合図を送る、レーンを起動し直す | 合図を送る: N での継続と戻り、レーンを起動し直す<br>レーンを起動し直す: N での継続と戻り、合図を送る | 合図の受け口 → 合図を送る: 送る側が ndf relay upgrade の結果の形と一覧の launched を読む<br>残った耐久ワークフローを止める → 合図を送る: 同じ run.py と test_plan_run_upgrade.py を触り、記録の行に upgrade_handoff.log_line を使う<br>環境をそろえる → 合図を送る: 同じ cli.py の _cmd_run を触る<br>合図の受け口 → レーンを起動し直す: upgrade.json・loaded.json の読み書きと、wrapper.py の状態の項目を使う。同じ test_relay_wrapper_upgrade.py を触る<br>移ってよいかの確かめ → レーンを起動し直す: 上限の設定 parallel-run.upgrade の loaded_seconds を読む |
| 6 | N で続けるレーンと手順書 | N で続けるレーンと手順書: N での継続と戻り | レーンを起動し直す → N で続けるレーンと手順書: N での継続が wrapper_upgrade の起動し直しの上に積む。同じ wrapper_upgrade.py と test_relay_wrapper_upgrade.py を触る<br>合図を送る → N で続けるレーンと手順書: 手順書が合図の送信の振る舞いを書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 1,000 行の上限に近いファイル（`run.py` 941 行・`wrapper.py` 926 行・`durable.py` 903 行・`signals.py` 885 行）へは呼ぶ行と短い関数だけを足し、足す処理は詳細設計書のとおり責務ごとの新しいファイル（`keep_leftover`・`keep_output`・`keep_upgrade`・`run_upgrade`・`cli_upgrade`・`wrapper_upgrade`）へ置く。同じコードのファイルを触るタスクで最も多いのは `keep.py` の 4 つ（18 タスクの 22%）で、`keep.py` は 453 行。覆うテストは `test_plan_keep.py`（43 件）・`test_relay_parts.py`（59 件）・`test_relay_decide.py`（58 件）・`test_relay_cli.py`（55 件）・`test_durable_locks.py`（9 件）・`test_start.py`（9 件）にある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `keep.py` の手の表（Task 5・7・8・9 が手を足す）と、`upgrade_handoff` を読む 3 か所（`keep_upgrade`・`run_upgrade`・`bin/keep_back.py`）。`wrapper_upgrade` の起動し直しと `wrapper.py` の既存の同じ会話を続ける手（`_relaunch`・アカウントの切り替え） | 複数の単位が同じ手の表と同じ記録の行の部品を触るので、手の判断と記録の行の組み立てが重複していないかを単位をまたいで見る。起動し直しの経路は #5339（ https://github.com/devbasex/ai-plugins/issues/5339 。新しい会話と `--resume` の使い分け）も `_relaunch` を触るため、マージの後に重なりを見る候補にする |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 同じファイルを触る別の変更が開いている。`switch_decide.py`・`wrapper.py` の同じ会話を続ける手は #5339（ https://github.com/devbasex/ai-plugins/issues/5339 ）が、耐久ワークフローの起動は #3918（ https://github.com/devbasex/ai-plugins/issues/3918 ）が触る（設計書の「影響と危険」） | 先にマージした方へ後の方が合わせる。Task 15〜17 の単位を始める前に、2 つの課題の状態を確かめる |
| 照合を誤ると、別のチェックアウトの計画・使い回された pid・利用者が前景で進めている実行を止める | Task 5 で、照合の条件を 1 つずつ外したテストを置いてから、止める処理を書く |
| 外部へ操作する耐久ステップの確かめが今あるかは、設計の時点で確かめていない（設計書の「未確認のまま残ること」） | Task 6 で 1 つずつ確かめ、無いものに足す。`run.py` の外を直すときは Task 6 に理由を書く |
| `--plugin-dir` が導入済みのプラグインより優先されることは文書でだけ確かめた（設計書の「未確認のまま残ること」） | Task 16 の実装の工程で実機の振る舞いを確かめ、違えば設計へ戻す |
| レーンの起動し直し（条件 9・10・15）は、この変更を含むバージョンの次のバージョンが出るまで実機で確かめられない | テストで判断と引数の組み立てを縛り、実機の確かめは要求仕様書の「リリース後の確認の計画」に従う |

## 完了の定義

- [ ] 受け入れ条件 5383:1〜15 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/domains/relay plugins/ndf/tests/progress plugins/ndf/tests/identity plugins/ndf/tests/core plugins/ndf/tests/bin -q -n 4` と `bash scripts/check-lint.sh` が通る
- [ ] 手順書の変更を、レビューする人が読んで確かめている（要求仕様書の検証手段の「手動確認（マージ前）」）
- [ ] 要求仕様書の「リリース後の確認の計画」の条件 1・4・7・8 をこのリリースの後に、条件 9・10・15 を次のリリースの後に確かめ、結果を記録する
- [ ] `standard` の検証の段階（`quality-gates`）を通している
