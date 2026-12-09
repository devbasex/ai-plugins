# 並列開発計画: リポジトリに登録して別の PC で一時停止から再開し、ほかの人の計画を一覧で見られるようにする実装計画（#5391）

受け入れ条件のハッシュ値: #5391=4f66b3be7228

## 関連リンク

- 要求仕様: [issue-5391-requirements.md](./issue-5391-requirements.md)
  - 課題: https://github.com/devbasex/ai-plugins/issues/5391
  - 受け入れ条件は `5391:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-5391-design.md](./issue-5391-design.md)
  - データ構造と処理の流れ: [issue-5391-design-behavior.md](./issue-5391-design-behavior.md)
  - 決定: [issue-5391-design-decisions.md](./issue-5391-design-decisions.md)
  - ファイルと関数の粒度（詳細設計書）: [issue-5391-design-detail.md](./issue-5391-design-detail.md)
- モード: `standard`（新しいコマンドと計画の状態を足して公開インタフェースに触れ、触るファイルが 4 を超えるため）

## 修正対象

詳細設計書の「モジュールマップ」と、設計書の「設計の結果」の触るファイル（コントラクト・文書・テスト）から引き写す。関数ごとの仕様は詳細設計書の各セクションにある。

表のパスの起点は次のとおりである。

- コードのパス: `plugins/ndf/src/ndf/` から書く
- コントラクトと文書のパス: `plugins/ndf/` から書く

| ファイル | 変える中身 |
| --- | --- |
| `progress/registry/__init__.py`（新設） | 登録の設定を読む `settings_of` |
| `progress/registry/names.py`（新設） | 計画名を判定する `name_errors` |
| `progress/registry/portable.py`（新設） | 識別子とパスを置き換える `to_portable`・`from_portable` |
| `progress/registry/scan.py`（新設） | 公開してよい形にする `inspect`・`redact_text`・`blocked_names` |
| `progress/registry/lock_decide.py`（新設） | ロックの状態を判定する `parse`・`judge`・`acquirable` |
| `progress/registry/compare.py`（新設） | 手元と登録を比べる `branch`・`relation`・`approval_digest`・`unverified` |
| `progress/registry/record.py`（新設） | 登録の控えと PC の識別値 `load`・`save`・`pc_id`・`checks_lock` |
| `progress/registry/refs.py`（新設） | git ref を読み、コミットして送る `RegistryRefs` |
| `progress/registry/lock.py`（新設） | ロックを取り、手放す `lock_commit`・`acquire`・`release` |
| `progress/registry/export.py`（新設） | 内容を組んで送る `due`・`build`・`run_once`・`final`・`detach` |
| `progress/registry/guard.py`（新設） | 送る直前にロックを確かめる `attach`・`check` |
| `progress/store_transfer.py`（新設） | 計画の下のステートマシンを読み書きする `read_tree`・`write_machine` |
| `progress/store.py` | 種類を絞った最後の事象の読み出し `read_last_of_kinds` を足す |
| `progress/run.py` | `ndf progress next` が工程の区切りで止まる |
| `progress/plan/suspend.py`（新設） | 一時停止の進行と区切りの判定 `blockers`・`step`・`stop_reason`・`boundary_stop` |
| `progress/plan/importing.py`（新設） | 登録から手元を作る `resume` ほか |
| `progress/plan/reconcile.py`（新設） | GitHub と照合する `reconcile`・`approval_holds`・`passed_gates`・`lost_work` |
| `progress/plan/listing.py`（新設） | 登録された計画を並べる `entries` と、保持期間を過ぎたかを決める `expired` |
| `progress/plan/__init__.py` | `suspend_plan`・`finish_suspend`・`hold_plan`・`lift_hold`・`mark_detached`・`mark_reattached` を足し、`start_plan` が一時停止からも始める |
| `progress/plan/cli.py`・`cli_parser.py` | `_cmd_suspend`・`_cmd_list`・`_cmd_prune`・`_cmd_request_ask_handover` を足し、`_check_start`・`_cmd_create`・`_cmd_request_answer`・`_stop_at_boundary` を変える |
| `progress/plan/{run,run_decide,run_state,run_acts}.py` | 書き出しの時機と一時停止の act |
| `progress/plan/{deliver_decide,keep,keep_decide,wait,wait_decide,status_view}.py` | 足した計画の状態の扱い |
| `progress/plan/{release_ports,release_settle,release_shared}.py` | 送らなかった CD の起動を `DispatchBlocked` で扱う。起動の記録が欠けうる引き継ぎの後は、PR の保留と人の再開の許可で送信を決める |
| `progress/plan/release_assemble.py`・`progress/lane/fold.py` | 保留のある組み立ての世代で見つけ直した版上げの PR へ保留を移す。保留・送信の許可・送らなかった起動を畳み込む |
| `domains/release/{cli,land}.py`・`.github/workflows/release-cd.yml` | `release-steps merge` と CD の workflow が、許可に結び付いた HEAD（`expected_head`）と同じときだけマージする |
| `progress/lane/{__init__,types,fold,waits}.py` | 足した事象の畳み込み（`PlanView` の `hold`・`detached`） |
| `progress/lane/launch.py` | レーンの環境へ登録の保存先を渡す `LaneEnv` |
| `domains/loop/cli.py` | `ndf loop get` が工程の区切りで止まる |
| `adapters/github.py`・`github_queue.py`・`github_actions.py` | 本番へ届く要求の直前のフック `landing` と `LandingRefused` |
| `ci_cli.py`・`domains/release/cli.py` | 確認を付けた `GitHub` を渡す |
| `ci_queue.py` | 送らなかった予約の記録を消す |
| `core/release_approval.py`・`domains/release/{approval_decide,dispatch_decide,dispatch}.py` | 送らなかった応答の記録と、送らなかった試行を数えない |
| `domains/relay/{cli,hub}.py` | 登録の保存先をレーンの環境へ渡す |
| `domains/hooks/guards/launch_answer.py` | 再開の承認の回答を記録する |
| `contracts/workflow/progress.json` | 計画の状態と事象（一時停止・保留・外した）を足す |
| `contracts/limits/parallel-registry.export-interval.json`・`parallel-registry.lock-ttl.json`・`parallel-registry.retention.json`（新設） | 書き出しの間隔とロックの期限と、完了・中止した計画の保持期間 |
| `contracts/domains/{ndf-files,entrypoints,env}.json`・`contracts/hooks/guards.json`・`contracts/schemas/io/{lanes,relay}.args.schema.json` | 控えのファイル・新しいサブコマンド・レーンの環境変数・再開の回答の hook・引数 |
| `docs/contracts/commands.md` | `ndf lanes suspend`・`ndf lanes list` |
| `skills/development-workflow/schemas/project.schema.json` | `parallel.registry` の設定 |
| `skills/development-workflow/references/parallel.md`・`skills/issue-plan-strategy/references/parallel-plan.md` | オーガナイザーの手順と計画の作り方 |
| `tests/` の 22 ファイル | 設計書の「設計の結果」のテストのファイル（各タスクの対象ファイルに挙げる） |

設計書の「設計の結果」に無いファイルとして、Task 1・2 のプレリファクタリングで移す先のモジュールが増える。理由は各タスクと「リファクタリングの時機」にある。

## タスク分解

分け方と順番の理由: 設計書の依存の向きの逆順に、下から積む。依存の向きは次のとおりである。

エントリポイント → 計画の操作 → 書き出し・ロック・直前の確認 → git ref の読み書きと控え → 純粋な判定

- **純粋な判定と git ref の読み書きを先に置く。** 時刻・git・GitHub を差し替えずにテストでき、上に積む機能がどれもそれを使うためである
- **機能は、作成（F1）→ 動いている間の書き出し（F2）→ 一時停止（F3）→ 再開（F4）→ 一覧（F5）の順にする。** 一時停止で書いた登録を再開が読み、一覧は再開のための引数の変更と同じファイルを触るためである
- **機能追加なので、最初に今の振る舞いを縛る退行テストを置く。** その前に、上限に近いモジュールを整えるプレリファクタリングを置く。上限は 1 モジュール 1,000 行で、`ndf check` の規則 `structure.max_lines` が見る

### Task 1: 上限に近い計画の遷移と周回のモジュールから、まとまり 1 つずつを別のモジュールへ移す（プレリファクタリング）

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/run.py`（1,000 行）
  - `plugins/ndf/src/ndf/progress/plan/__init__.py`（979 行）
  - `plugins/ndf/src/ndf/progress/plan/run.py`（941 行）
- **変更内容:** 3 つのモジュールから、責務のまとまり 1 つずつを新しいモジュールへ移し、それぞれ 100 行以上の余地を作る。振る舞いは変えない。移す先のモジュールは設計の結果に無く、このタスクで足す。理由は、この 3 つに Task 10・11・14・15 が関数と分岐を足すと上限を超え、`ndf check` が落ちるためである
- **満たす受け入れ条件:** 無し（振る舞いを変えない）
- **進め方:** 既存のテストを変えずに通すことを確かめとし、テスト駆動にしない。振る舞いを変えない移動なので、テストの差分が 0 件であることが確かめになる

### Task 2: 上限に近い GitHub への送出のモジュールから、まとまり 1 つずつを別のモジュールへ移す（プレリファクタリング）

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/github.py`（989 行）、`plugins/ndf/src/ndf/ci_queue.py`（996 行）
- **変更内容:** Task 1 と同じ形で、2 つのモジュールから責務のまとまり 1 つずつを移す。理由は、Task 12 が `landing` と `LandingRefused` と送らなかった予約の後始末を足すと上限を超えるためである
- **満たす受け入れ条件:** 無し（振る舞いを変えない）
- **進め方:** Task 1 と同じ

### Task 3: 登録を有効にしないときの今の振る舞いを縛る退行テスト

- **対象ファイル:** `plugins/ndf/tests/progress/test_plan_suspend.py`
- **変更内容:** 登録の設定が無いリポジトリで、次の 3 つを縛る（設計書のテスト設計の「決定 5」と 28 の行）
  - `ndf progress next` と `ndf loop get` の 1 回の DB の読み出しの回数
  - レーンに属さない作業単位で計画を読まないこと
  - `ndf lanes` がリモートへ何も送らないこと

  29 は既存のテストが通り続けることで確かめる。既存のテストは、要求仕様書の条件 29 の前提の確認の 2 つである
- **満たす受け入れ条件:** 5391:28・5391:29
- **進め方:** 今の振る舞いで通るテストを書く。後のタスクがこれを壊さないことを確かめる

### Task 4: 登録の設定・名前の規則・ロックの判定・登録の控えを置く

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/registry/__init__.py`、`names.py`、`lock_decide.py`、`record.py`
  - `plugins/ndf/contracts/limits/parallel-registry.export-interval.json`、`parallel-registry.lock-ttl.json`、`parallel-registry.retention.json`
  - `plugins/ndf/contracts/domains/ndf-files.json`
  - `plugins/ndf/skills/development-workflow/schemas/project.schema.json`
  - テスト `test_names.py`・`test_lock_decide.py`・`test_record.py`
- **変更内容:** 詳細設計書の「登録の設定」「名前の規則」「計画のロック」の `lock_decide`・`record` の関数を置く。設定の項目と、書き出しの間隔とロックの期限の値をコントラクトに置く
- **満たす受け入れ条件:** 5391:2・5391:19・5391:20・5391:21（判定の部分。コマンドを通した確かめは Task 7・9・17）
- **進め方:** 詳細設計書の単体テストの観点の表から失敗するテスト → 通す最小の実装 → 整理

### Task 5: 計画の下のステートマシンを読み書きし、持ち運べる形へ変換する

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/store_transfer.py`
  - `plugins/ndf/src/ndf/progress/registry/portable.py`
  - テスト `test_store_transfer.py`・`test_portable.py`
- **変更内容:** 詳細設計書の「持ち運べる形への変換」の 4 つの関数を置く。事象の番号と時刻を保って書くため、`append_events` を使わない（詳細設計書の分け方の理由）
- **満たす受け入れ条件:** 5391:15
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 6: 書き出す内容を公開してよい形にする検査を置く

- **対象ファイル:** `plugins/ndf/src/ndf/progress/registry/scan.py`、テスト `test_scan.py`
- **変更内容:** 詳細設計書の「公開の検査」の 3 つの関数を置く
- **満たす受け入れ条件:** 5391:26・5391:27（検査の部分。送る内容での確かめは Task 8）
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 7: 登録の git ref を読み書きし、ロックを取って手放す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/registry/refs.py`、`lock.py`、テスト `test_refs.py`・`test_lock.py`
- **変更内容:** 詳細設計書の「登録の読み書き」と「計画のロック」の `lock` の関数を置く。送る処理のテストは手元の bare リポジトリをリモートにし、確かめの関数を引数で差し替える。送り先の確かめ（`push_target`）のテストは `Git` の応答を差し替える
- **満たす受け入れ条件:** 5391:6・5391:19・5391:21
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 8: 計画の記録と引継ぎ文書を組んで書き出す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/registry/export.py`、テスト `test_export.py`
- **変更内容:** 詳細設計書の「書き出し」の 5 つの関数を置く
- **満たす受け入れ条件:** 5391:4・5391:5・5391:6・5391:8・5391:26・5391:27
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 9: 登録を有効にしたリポジトリで、計画の作成で名前を判定して登録する

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/cli.py`（`_cmd_create`）、テスト `test_names.py`
- **変更内容:** 詳細設計書の「取り込み」の `_cmd_create` の行のとおり、有効なら名前を判定し、`run_once` で登録する（`init` は `hold=False`）。単独のスプリント実行計画から作る計画にも同じ規則を当てる
- **満たす受け入れ条件:** 5391:2・5391:3・5391:28
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 10: 耐久ワークフローが区切りと 10 分ごとに書き出し、ロックを更新する

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/plan/run.py`、`run_decide.py`、`run_state.py`、`run_acts.py`
  - テスト `test_export.py`
- **変更内容:** 周回の判定に書き出しの act を足し、区切りの事象と間隔で `due` を判定する。失敗は `registry_failed` で知らせ、周回を止めない
- **満たす受け入れ条件:** 5391:7・5391:8・5391:9・5391:19・5391:22
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 11: ロックを失ったときと登録を外す移行の間、計画を保留にする

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/plan/__init__.py`（`hold_plan`・`lift_hold`・`mark_detached`・`mark_reattached`）、`run_decide.py`、`run_acts.py`
  - `plugins/ndf/contracts/workflow/progress.json`
  - `plugins/ndf/src/ndf/progress/lane/{__init__,types,fold,waits,launch}.py`
  - `plugins/ndf/src/ndf/domains/relay/{cli,hub}.py`
  - `plugins/ndf/contracts/domains/env.json`
  - `plugins/ndf/contracts/schemas/io/relay.args.schema.json`
  - テスト `test_lane_launch.py`・`test_relay_hub.py`
- **変更内容:**
  - 保留の事象と、登録を外したことを示す事象を足して畳み込む
  - 保留の間は新しい作業単位・レーンを始めず、ラッパーが次のセッションを起動しない
  - 登録を外す移行（`detach`）を周回から呼ぶ。登録を有効に戻した計画の再登録が受け付けられたら `plan_reattached` を書き、ロックの確認と更新を再び有効にする
  - レーンの環境へ登録の保存先と控えの場所を渡す
- **満たす受け入れ条件:** 5391:21・5391:23
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 12: マージと CD の起動の要求を送る直前にロックを確かめる

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/registry/guard.py`
  - `plugins/ndf/src/ndf/adapters/{github,github_queue,github_actions}.py`
  - `plugins/ndf/src/ndf/ci_cli.py`（`_hub`）
  - `plugins/ndf/src/ndf/domains/release/cli.py`（`main`）
  - `plugins/ndf/src/ndf/ci_queue.py`（`_put_in_queue`）
  - テスト `test_guard.py`・`test_github.py`・`test_github_actions.py`
- **変更内容:** 詳細設計書の `attach`・`check`・`GitHub.landing` と、送る側を `landing()` にする変更を入れる
- **満たす受け入れ条件:** 5391:23
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 13: 直前の確認で送らなかった CD の起動を試行に数えない

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/plan/{release_ports,release_settle,release_shared}.py`
  - `plugins/ndf/src/ndf/core/release_approval.py`
  - `plugins/ndf/src/ndf/domains/release/{approval_decide,dispatch_decide,dispatch}.py`
  - テスト `test_plan_release_retry.py`・`test_plan_release_ports.py`・`test_dispatch.py`
- **変更内容:** 詳細設計書の `dispatch`・`_dispatch_merge`・`send_once`・`render_dispatch_unsent`・`next_turn`・`segment` の行のとおり
- **満たす受け入れ条件:** 5391:23
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 14: 一時停止の途中と保留の計画で、レーンの作業単位が工程の区切りで止まる

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/store.py`（`read_last_of_kinds`）
  - `plugins/ndf/src/ndf/progress/plan/suspend.py`
  - `plugins/ndf/src/ndf/progress/run.py`
  - `plugins/ndf/src/ndf/domains/loop/cli.py`（`_get`）
  - テスト `test_plan_suspend.py`
- **変更内容:** 詳細設計書の「工程の区切りでの停止」の 3 つの関数を置き、`ndf progress next` と `ndf loop get` から呼ぶ。Task 3 の退行テストを通したまま足す
- **満たす受け入れ条件:** 5391:10
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 15: 計画を一時停止し、最後の書き出しとロックの解放で終える

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/plan/suspend.py`、`__init__.py`（`suspend_plan`・`finish_suspend`・`start_plan`）
  - 同じディレクトリの `cli.py`（`_cmd_suspend`・`_stop_at_boundary`）、`cli_parser.py`
  - 同じディレクトリの `run_decide.py`、`run_acts.py`、`deliver_decide.py`、`keep.py`
  - 同じディレクトリの `keep_decide.py`、`wait.py`、`wait_decide.py`、`status_view.py`
  - `plugins/ndf/contracts/workflow/progress.json`
  - `plugins/ndf/contracts/schemas/io/lanes.args.schema.json`
  - `plugins/ndf/contracts/domains/entrypoints.json`
  - `plugins/ndf/docs/contracts/commands.md`
  - テスト `test_plan_suspend.py`
- **変更内容:** 詳細設計書の「一時停止の進行」のとおり。計画の状態で分岐する箇所（設計書の「影響と危険」）に一時停止の状態を足す
- **満たす受け入れ条件:** 5391:10・5391:11・5391:12・5391:21
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 16: 再開で手元と登録の事象の列を比べ、承認の対象を求める

- **対象ファイル:** `plugins/ndf/src/ndf/progress/registry/compare.py`、テスト `test_compare.py`
- **変更内容:** 詳細設計書の「取り込み」の `branch`・`relation`・`approval_digest`・`unverified` を置く
- **満たす受け入れ条件:** 5391:13・5391:14（判定の部分）
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 17: 別の PC の再開で、登録から手元の記録と作業場所を作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/plan/importing.py`、`cli.py`（`_check_start`・`_cmd_request_answer`・`_cmd_request_confirm`）、`cli_parser.py`
  - `plugins/ndf/contracts/schemas/io/lanes.args.schema.json`
  - `plugins/ndf/src/ndf/domains/hooks/guards/launch_answer.py`（`check`）
  - `plugins/ndf/contracts/hooks/guards.json`
  - テスト `test_plan_registry_resume.py`
- **変更内容:** 詳細設計書の「取り込み」の段階 1〜3 と、`--force`・`--adopt`・`--approved` の引数を入れる。種類 `resume_inputs` の回答は、`ndf lanes answer` でも人の回答の記録とダイジェストで確かめる（`_cmd_request_answer`）。人の回答は、hook が残す記録に加えて、人が端末で打つ `ndf lanes request confirm`（`confirm_terminal`）でも残せるようにし、Codex・Factory から再開した計画でも承認を完結できることをテストで確かめる。テストは 2 つの clone（それぞれ別の状態の保存先）で確かめる
- **満たす受け入れ条件:** 5391:13・5391:15・5391:16・5391:17・5391:20・5391:21
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 18: 再開のたびに GitHub と照合し、承認の引継ぎと済んだマージ・リリースを決める

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/reconcile.py`、`importing.py`（`resume`・`relaunch_lane`）、`run_decide.py`、`run_acts.py`、テスト `test_plan_reconcile.py`
- **変更内容:** 詳細設計書の「再開の照合」の 4 つの関数を置き、`resume` の段階 4 として呼ぶ。1 本のレーンの起動の入力を人の承認で待つ間は、そのレーンと後に続くレーンだけを止めてほかのレーンを起動する。回答の後に耐久ワークフローが `relaunch_lane` で記録・ダイジェスト・組を照合し直し、そのレーンの照合を済ませてから起動する。テストは、承認待ちの間に依存の無いレーンが起動することと、回答の後にそのレーンだけが起動することを確かめる
- **満たす受け入れ条件:** 5391:14・5391:16・5391:18
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 19: 登録された計画を一覧で見て、保持期間を過ぎた計画を人の承認で消す

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/plan/listing.py`、`cli.py`（`_cmd_list`・`_cmd_prune`）、`cli_parser.py`、`progress/registry/refs.py`（`RegistryRefs.delete`）
  - `plugins/ndf/contracts/schemas/io/lanes.args.schema.json`
  - `plugins/ndf/contracts/domains/entrypoints.json`
  - `plugins/ndf/docs/contracts/commands.md`
  - テスト `test_plan_listing.py`
- **変更内容:** 詳細設計書の「一覧」のとおり。保持期間を過ぎた完了・中止の計画に印を付け、`ndf lanes prune` で人の肯定の回答の後に 2 つの git ref を消す（決定 8）。削除の対象のダイジェストに削除先のリポジトリを入れ、消す直前に実際の push 先と照らす契約は、詳細設計書の `_cmd_prune` と `RegistryRefs.delete` のとおりである。テストは、保持期間・承認の対象・前提が合わないときに両方の git ref が残ることを確かめる
- **満たす受け入れ条件:** 5391:1・5391:3・5391:24・5391:25・5391:30
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 20: オーガナイザーの手順書と計画の作り方に、登録・一時停止・再開・一覧を書く

- **対象ファイル:**
  - `plugins/ndf/skills/development-workflow/references/parallel.md`
  - `plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md`
- **変更内容:** 名前の規則、一時停止と再開の打ち方、再開で問われる承認、一覧の見方を書く。書くコマンドは打って確かめてから書く
- **満たす受け入れ条件:** 無し（手順書。振る舞いは Task 1〜19 と Task 21 が満たす）
- **進め方:** 手順書の変更なのでテスト駆動にしない。`.md` の文言を照合するテストは書かない

### Task 21: 引き継ぎ後に起動済みか分からないリリース CD は、人が CD の再起動を承認するたびに、起動要求を最大 1 回送る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/plan/{release_settle,release_assemble}.py`、`progress/lane/fold.py`
  - `plugins/ndf/src/ndf/progress/plan/__init__.py`（`resume_handover`）、`cli.py`（`_cmd_request_close`・`_cmd_request_ask_handover`）、`importing.py`（`handover_targets`・`handover_answer`）
  - `plugins/ndf/src/ndf/progress/registry/lock.py`（取得と解放のコミットの `handover_from`・`released_by`）
  - `plugins/ndf/src/ndf/domains/release/{cli,land}.py`（`release-steps merge --expected-head`）、`.github/workflows/release-cd.yml`（入力 `expected_head`）
  - 利用先へ配る CD の workflow の雛形 `plugins/ndf/skills/release/assets/workflows/ndf-release.yml`（入力 `expected_head` を足し、`step=merge` で `release-steps merge --expected-head` に渡す）と、そのテスト `test_release_cd.py`
  - テスト `test_plan_release_handover.py`
- **変更内容:** 詳細設計書の `_settle_seen`・`_after_dispatch`・`_stuck_reason`・`handover_digest`・`resume_handover`・`_cmd_request_close`・`_cmd_request_ask_handover`・`_fold_closed`・`_fold`・`handover_targets`・`handover_answer`・`_assembling_seen`・`release-steps merge`・CD の workflow・`acquire`・`release` の行のとおり。テストは、取得の直後に落として打ち直しても保留が残ること、承認前・組み立て中・開き直した PR にも保留が効くこと、否定の回答と取り込んだ閉じる事象では送らないこと、GitHub が断った後に送り直さないこと、HEAD が動いたら CD がマージしないこと、配る雛形から作った workflow が入力 `expected_head` をマージの工程に渡すことを確かめる。計画自体の再開（`ndf lanes start --resume`）は CD の再起動の承認に数えず、計画を再開しただけでは CD を起動しないことも確かめる。引き継ぐ前から止まりの知らせが開いていた計画で `ask-handover` を使えること、同じ会話で 2 つの PR の質問を登録しても回答が取り違えられないこと、PR の番号の無い複数の世代の保留が別々に残ること、マージ済みで後処理が済んでいない PR が既存の判定で続くことも確かめる
- **満たす受け入れ条件:** 5391:18
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

分け方の理由: 見込みの差分は全体で約 9,000 行あり、1 つの単位では上限の 1,000 行を超える。そのため、タスクの依存の向きで 19 の単位に分ける。どの単位も、先に要る単位をマージした後に単独でテストが通る。

- **純粋な判定と git ref の読み書きは並列に流す。** 登録の基礎・持ち運べる形・公開の検査・git ref とロックは、互いに依存が少ないためである
- **計画の操作は依存で順序を付ける。** 作成・書き出しの時機・保留・一時停止・再開・一覧は、同じ `plan/` のファイルを触るためである
- **プレリファクタリングは、それぞれ独立の単位にする。** 振る舞いを変えない変更をレビューで区別できるようにするためである

見込みの行数は追加と削除の和で、テストを含む。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| プレリファクタリング: 計画の遷移と周回 | Task 1 | 無し | 600 | 1 | 無し | 1 |  |
| プレリファクタリング: GitHub への送出 | Task 2 | 無し | 400 | 1 | 無し | 2 |  |
| 登録の基礎 | Task 3・4 | 5391:2・5391:19・5391:20・5391:21・5391:28・5391:29 | 630 | 1 | 無し | 3 |  |
| 持ち運べる形 | Task 5 | 5391:15 | 450 | 1 | 無し | 4 |  |
| 公開の検査 | Task 6 | 5391:26・5391:27 | 300 | 1 | 無し | 5 |  |
| git ref とロック | Task 7 | 5391:6・5391:19・5391:21 | 500 | 2 | 登録の基礎（ロックの取得が、ロックの判定と登録の控えの PC の識別値を使う） | 6 |  |
| 書き出し | Task 8 | 5391:4・5391:5・5391:6・5391:8・5391:26・5391:27 | 600 | 3 | 持ち運べる形（書き出しが、ステートマシンの一式の読み出しと持ち運べる形への変換を使う）、公開の検査（書き出しが、送る前に公開の検査を通す）、git ref とロック（書き出しが、git ref の不可分な push とロックの子のコミットを使う） | 8 |  |
| 計画の作成の登録 | Task 9 | 5391:2・5391:3・5391:28 | 250 | 4 | 書き出し（計画の作成が、初めての書き出しで登録する） | 9 |  |
| 書き出しの時機 | Task 10 | 5391:7・5391:8・5391:9・5391:19・5391:22 | 450 | 4 | プレリファクタリング: 計画の遷移と周回（耐久ワークフローのモジュールを先に上限から離し、同じファイルを触る）、書き出し（耐久ワークフローが、書き出しの 1 回分を呼ぶ） | 10 |  |
| 保留と登録を外す移行 | Task 11 | 5391:21・5391:23 | 500 | 5 | 書き出しの時機（ロックを失ったことと外しの移行の失敗を、書き出しの結果から知る。同じ周回の判定と act のファイルも触る） | 11 |  |
| 直前のロックの確認 | Task 12 | 5391:23 | 450 | 6 | プレリファクタリング: GitHub への送出（GitHub の送出のモジュールを先に上限から離し、同じファイルを触る）、git ref とロック（直前の確認が、ロックの判定と登録の控えを使う）、保留と登録を外す移行（直前の確認で送らなかったときに、計画の保留を書く） | 12 |  |
| 送らなかった CD の起動 | Task 13 | 5391:23 | 400 | 7 | 直前のロックの確認（直前の確認が投げる断りの例外を、CD の起動の側で受ける） | 14 |  |
| 工程の区切りでの停止 | Task 14 | 5391:10 | 250 | 6 | プレリファクタリング: 計画の遷移と周回（ndf progress next のモジュールを先に上限から離し、同じファイルを触る）、登録の基礎（同じ退行テストのファイルに、区切りでの停止のテストを足す）、保留と登録を外す移行（区切りでの停止が、保留の事象を読む） | 13 |  |
| 一時停止の進行 | Task 15 | 5391:10・5391:11・5391:12・5391:21 | 650 | 7 | 工程の区切りでの停止（一時停止が、レーンを工程の区切りで止める判定を使う。同じ suspend.py と退行テストのファイルを触る） | 15 |  |
| 再開の比較 | Task 16 | 5391:13・5391:14 | 300 | 2 | 登録の基礎（再開の分岐の判定が、登録の控えを読む） | 7 |  |
| 取り込み | Task 17 | 5391:13・5391:15・5391:16・5391:17・5391:20・5391:21 | 700 | 8 | 書き出し（取り込みのテストが、書き出した登録を読む）、一時停止の進行（一時停止した計画を再開する。同じ cli_parser.py と ndf lanes の引数のスキーマも触る）、再開の比較（取り込みが、手元と登録の比較と承認の対象を使う） | 16 |  |
| 再開の照合 | Task 18 | 5391:14・5391:16・5391:18 | 550 | 9 | 取り込み（照合を、取り込みの最後の段階として resume から呼ぶ） | 17 |  |
| 一覧 | Task 19 | 5391:1・5391:3・5391:24・5391:25・5391:30 | 250 | 9 | git ref とロック（一覧が、登録された計画名とロックを git ref から読む）、取り込み（同じ cli_parser.py と ndf lanes の引数のスキーマを触る） | 18 |  |
| 手順書 | Task 20 | 無し | 150 | 10 | 一時停止の進行（手順書が、一時停止のコマンドと結果の形を書く）、再開の照合（手順書が、再開で止まる場面と問われる承認を書く）、一覧（手順書が、一覧のコマンドを書く） | 20 |  |
| CD の引き継ぎの保留 | Task 21 | 5391:18 | 650 | 9 | 送らなかった CD の起動（保留の送信の許可を、送らなかった起動の記録（release_unsent）で戻す。同じ release_settle.py を触る）、取り込み（再開の段階 1 で、取り込みと同じトランザクションに保留を書く） | 19 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | プレリファクタリング: 計画の遷移と周回、プレリファクタリング: GitHub への送出、登録の基礎、持ち運べる形、公開の検査 | プレリファクタリング: 計画の遷移と周回: プレリファクタリング: GitHub への送出、登録の基礎、持ち運べる形、公開の検査、git ref とロック、書き出し、計画の作成の登録、再開の比較<br>プレリファクタリング: GitHub への送出: プレリファクタリング: 計画の遷移と周回、登録の基礎、持ち運べる形、公開の検査、git ref とロック、書き出し、計画の作成の登録、書き出しの時機、保留と登録を外す移行、工程の区切りでの停止、一時停止の進行、再開の比較、取り込み、再開の照合、一覧、手順書<br>登録の基礎: プレリファクタリング: 計画の遷移と周回、プレリファクタリング: GitHub への送出、持ち運べる形、公開の検査<br>持ち運べる形: プレリファクタリング: 計画の遷移と周回、プレリファクタリング: GitHub への送出、登録の基礎、公開の検査、git ref とロック、再開の比較<br>公開の検査: プレリファクタリング: 計画の遷移と周回、プレリファクタリング: GitHub への送出、登録の基礎、持ち運べる形、git ref とロック、再開の比較 | 無し |
| 2 | git ref とロック、再開の比較 | git ref とロック: プレリファクタリング: 計画の遷移と周回、プレリファクタリング: GitHub への送出、持ち運べる形、公開の検査、再開の比較<br>再開の比較: プレリファクタリング: 計画の遷移と周回、プレリファクタリング: GitHub への送出、持ち運べる形、公開の検査、git ref とロック、書き出し、計画の作成の登録、書き出しの時機、保留と登録を外す移行、直前のロックの確認、送らなかった CD の起動、工程の区切りでの停止、一時停止の進行 | 登録の基礎 → git ref とロック: ロックの取得が、ロックの判定と登録の控えの PC の識別値を使う<br>登録の基礎 → 再開の比較: 再開の分岐の判定が、登録の控えを読む |
| 3 | 書き出し | 書き出し: プレリファクタリング: 計画の遷移と周回、プレリファクタリング: GitHub への送出、再開の比較 | 持ち運べる形 → 書き出し: 書き出しが、ステートマシンの一式の読み出しと持ち運べる形への変換を使う<br>公開の検査 → 書き出し: 書き出しが、送る前に公開の検査を通す<br>git ref とロック → 書き出し: 書き出しが、git ref の不可分な push とロックの子のコミットを使う |
| 4 | 計画の作成の登録、書き出しの時機 | 計画の作成の登録: プレリファクタリング: 計画の遷移と周回、プレリファクタリング: GitHub への送出、書き出しの時機、保留と登録を外す移行、直前のロックの確認、送らなかった CD の起動、工程の区切りでの停止、一時停止の進行、再開の比較、取り込み、再開の照合、一覧、手順書、CD の引き継ぎの保留<br>書き出しの時機: プレリファクタリング: GitHub への送出、計画の作成の登録、再開の比較 | 書き出し → 計画の作成の登録: 計画の作成が、初めての書き出しで登録する<br>プレリファクタリング: 計画の遷移と周回 → 書き出しの時機: 耐久ワークフローのモジュールを先に上限から離し、同じファイルを触る<br>書き出し → 書き出しの時機: 耐久ワークフローが、書き出しの 1 回分を呼ぶ |
| 5 | 保留と登録を外す移行 | 保留と登録を外す移行: プレリファクタリング: GitHub への送出、計画の作成の登録、再開の比較 | 書き出しの時機 → 保留と登録を外す移行: ロックを失ったことと外しの移行の失敗を、書き出しの結果から知る。同じ周回の判定と act のファイルも触る |
| 6 | 直前のロックの確認、工程の区切りでの停止 | 直前のロックの確認: 計画の作成の登録、工程の区切りでの停止、一時停止の進行、再開の比較、取り込み、再開の照合、一覧、手順書<br>工程の区切りでの停止: プレリファクタリング: GitHub への送出、計画の作成の登録、直前のロックの確認、送らなかった CD の起動、再開の比較 | プレリファクタリング: GitHub への送出 → 直前のロックの確認: GitHub の送出のモジュールを先に上限から離し、同じファイルを触る<br>git ref とロック → 直前のロックの確認: 直前の確認が、ロックの判定と登録の控えを使う<br>保留と登録を外す移行 → 直前のロックの確認: 直前の確認で送らなかったときに、計画の保留を書く<br>プレリファクタリング: 計画の遷移と周回 → 工程の区切りでの停止: ndf progress next のモジュールを先に上限から離し、同じファイルを触る<br>登録の基礎 → 工程の区切りでの停止: 同じ退行テストのファイルに、区切りでの停止のテストを足す<br>保留と登録を外す移行 → 工程の区切りでの停止: 区切りでの停止が、保留の事象を読む |
| 7 | 送らなかった CD の起動、一時停止の進行 | 送らなかった CD の起動: 計画の作成の登録、工程の区切りでの停止、一時停止の進行、再開の比較、取り込み、再開の照合、一覧、手順書<br>一時停止の進行: プレリファクタリング: GitHub への送出、計画の作成の登録、直前のロックの確認、送らなかった CD の起動、再開の比較 | 直前のロックの確認 → 送らなかった CD の起動: 直前の確認が投げる断りの例外を、CD の起動の側で受ける<br>工程の区切りでの停止 → 一時停止の進行: 一時停止が、レーンを工程の区切りで止める判定を使う。同じ suspend.py と退行テストのファイルを触る |
| 8 | 取り込み | 取り込み: プレリファクタリング: GitHub への送出、計画の作成の登録、直前のロックの確認、送らなかった CD の起動 | 書き出し → 取り込み: 取り込みのテストが、書き出した登録を読む<br>一時停止の進行 → 取り込み: 一時停止した計画を再開する。同じ cli_parser.py と ndf lanes の引数のスキーマも触る<br>再開の比較 → 取り込み: 取り込みが、手元と登録の比較と承認の対象を使う |
| 9 | 再開の照合、一覧、CD の引き継ぎの保留 | 再開の照合: プレリファクタリング: GitHub への送出、計画の作成の登録、直前のロックの確認、送らなかった CD の起動、一覧、CD の引き継ぎの保留<br>一覧: プレリファクタリング: GitHub への送出、計画の作成の登録、直前のロックの確認、送らなかった CD の起動、再開の照合、CD の引き継ぎの保留<br>CD の引き継ぎの保留: 計画の作成の登録、再開の照合、一覧、手順書 | 取り込み → 再開の照合: 照合を、取り込みの最後の段階として resume から呼ぶ<br>git ref とロック → 一覧: 一覧が、登録された計画名とロックを git ref から読む<br>取り込み → 一覧: 同じ cli_parser.py と ndf lanes の引数のスキーマを触る<br>送らなかった CD の起動 → CD の引き継ぎの保留: 保留の送信の許可を、送らなかった起動の記録（release_unsent）で戻す。同じ release_settle.py を触る<br>取り込み → CD の引き継ぎの保留: 再開の段階 1 で、取り込みと同じトランザクションに保留を書く |
| 10 | 手順書 | 手順書: プレリファクタリング: GitHub への送出、計画の作成の登録、直前のロックの確認、送らなかった CD の起動、CD の引き継ぎの保留 | 一時停止の進行 → 手順書: 手順書が、一時停止のコマンドと結果の形を書く<br>再開の照合 → 手順書: 手順書が、再開で止まる場面と問われる承認を書く<br>一覧 → 手順書: 手順書が、一覧のコマンドを書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | `progress/run.py`・`progress/plan/__init__.py`・`progress/plan/run.py`（Task 1）、`adapters/github.py`・`ci_queue.py`（Task 2） | 5 つとも 941〜1,000 行で、`ndf check` の上限（1 モジュール 1,000 行）に近い。後のタスクが関数と分岐を足すと上限を超えるため、先に責務のまとまりを移して余地を作る。覆うテストは `progress.plan` を読むテストで 1,047 件、`test_github.py` 69 件、`test_ci_cli_queue_self.py` 65 件。ほかの上限に近いモジュール（`ci_cli.py` 984 行・`domains/release/cli.py` 988 行・`store.py` 963 行）は、足すのが数行から 25 行で上限に収まる見込みなので整えない |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `progress/plan/cli.py`・`cli_parser.py`（Task 9・15・17・19 の 4 タスクが触る）と、計画の状態で分岐する `progress/plan/{run_decide,run_acts,keep_decide,deliver_decide,wait_decide,status_view}.py`（Task 10・11・15 が状態を足す） | 4 つの単位が別々に引数と状態の分岐を足すので、同じ形の分岐の重複と、状態ごとの扱いが 1 か所にそろっているかを単位をまたいで見る候補にする |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| GitHub がブランチでない git ref の push か `--atomic` の push を断る、git ref の push で CI が起動する、マージの直前の確認の GraphQL の照会でロックの git ref を読めない。手元の bare リポジトリではどれも確かめられない（設計書の「影響と危険」） | 設計書のテスト設計の「配布前の確認」を、リリース承認の前に検証用リポジトリ（決定 15）で行う。成り立たなければ、要求の前提 4 の代わりの形を採るかを人へ戻す |
| `progress/plan/run.py` と `run_decide.py` は並列開発のほかの変更も多く触る（設計書の「影響と危険」） | 並列開発計画の touches にこの 2 ファイルを入れ、同じファイルを触るレーンとの順序を付ける |
| プレリファクタリングで移す先を誤ると、依存の循環が見つかる | 移した単位を先にマージし、`ndf check` の層の規則と既存のテストで確かめてから、上に積む単位を始める |

## 完了の定義

- [ ] 受け入れ条件 5391:1〜30 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 設計書のテスト設計の「配布前の確認」にある手順をすべて検証用リポジトリで行い、どの手順も期待する結果になった
- [ ] 要求仕様書の「リリース後の確認の計画」の条件 6・13・15・18 は、リリースの後に配ったバージョンで確かめ、結果を記録する
- [ ] `standard` の検証の段階（`quality-gates`）を通している
