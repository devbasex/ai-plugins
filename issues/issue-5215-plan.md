# #5215: 一覧と最初のセグメントの選択を打った時点の使用率で行う

受け入れ条件のハッシュ値: #5215=5b9401d6743f

## 関連リンク
- 要求仕様: [issue-5215-requirements.md](./issue-5215-requirements.md)。受け入れ条件は番号で指す
- 設計書: [issue-5215-design.md](./issue-5215-design.md)、詳細設計 [issue-5215-design-detail.md](./issue-5215-design-detail.md)
- モード: `standard`（conductor の判定。一覧の結果 JSON の形を変える）

## 修正対象

詳細設計の「地図」の表と同じ。

## タスク分解

### Task 1: 打った時点の使用率を取る
- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/accounts.py`、`plugins/ndf/src/ndf/adapters/http.py`、`plugins/ndf/src/ndf/adapters/claude_usage.py`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/tests/adapters/test_claude_usage.py`、`plugins/ndf/src/ndf/domains/relay/wrapper_fetch.py`、`plugins/ndf/contracts/limits/relay.usage-fresh-wait.json`、`plugins/ndf/contracts/limits/relay.usage-busy-retry.json`、`plugins/ndf/tests/domains/relay/test_accounts_fresh.py`、`plugins/ndf/tests/domains/relay/test_wrapper_fetch.py`
- **変更内容:** `Fresh`（使用率の行を持つ。使用率のキー（`five_hour`・`seven_day`）があり、値が `null` でも `extra_usage.spend_limit_reached` が真なら上限の行にする。使用率のキーが無い応答は、今どおり `shape` の失敗とする）・`fetch_fresh`（`since` 以後の成功と失敗の共有）・`fetch_fresh_all`（`daemon` のスレッドと締切。0 件は空。POST を始めた更新と始めた書き戻しの保存だけを待つ。取れなかった名前の再ログインの印）・`FreshRunner`・`fresh_rows`・`fresh_deadline`、`FetchGate` の 2 つの期限（`get_until`・`refresh_until`）と、その場の時計で判定する `start_get`・`begin_refresh`・`lock_wait`・`wait_started`、`_fetch_locked` が期限のあるゲートで取得の初めの `at` を書かないこと、取得の記録の `failed_at`（`_mark` が `error` と同じ書き込みで書き、`write_fetch` と、GET を送った直後の記録が消す）と、それによる失敗の共有、`request_json` の `on_start`・`on_send`（httpcore の trace の `send_request_headers` の `.started` で締切を判定し、`.complete` でだけ `at` を書く。`b"CONNECT"` の要求は除く）と `_send` の `at` の書き込みの移し替え、`_ready` が期限のあるゲートで保留の書き戻しの前に `begin_write` を通すことと、通らないときの `HELD_PENDING` を `_credentials`・`_refresh_check` の両方が扱うこと、`FetchGate.begin_write`・`end_write` と `refresh_oauth` の `on_start`（POST の開始も `refresh_until` まで。真偽値を理由の文字列へ変えて渡す）と `get_usage` が `on_start` の理由も受けること、`FetchGate.halt` と `fetch_fresh_all` の中断（Ctrl+C）の扱い（ゲートを作った後の全体を 1 つの後始末で囲み、新しい GET・予約・POST・書き戻しを止め、始めた書き込みの保存だけを待ってから投げ直す）、`_credentials`・`_refresh_begin` の登録の排他の待ちの上限、`fetch_usage` の `force` のときの `LOCK_BUSY` と `since` 以後の成功の使い回し、`wrapper_fetch.Fetcher` が結果のキューで渡す保留と、`_drain_fetch` の保留・`_queue_fetch` の間隔を置いた入れ直し、コントラクト 2 つ
- **満たす受け入れ条件:** 7・8・9
- **進め方:** 機能追加なので、最初に `wrapper_fetch`・`wrapper_guard` の今のテストが通ることを確かめてから、失敗するテスト → 通す最小実装 → 整理

### Task 2: 一覧を打った時点の使用率で出す
- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/account_registry.py`、`plugins/ndf/src/ndf/domains/relay/cli_account.py`、`plugins/ndf/tests/domains/relay/test_cli_account.py`
- **変更内容:** `list_rows`・`_oauth_rows`（再ログインが要る登録は「再登録が要る」を残す。締切をまたいで更新が拒まれた `timeout` の行も同じ）・`_acc_list`。締切の直前に始まった更新が締切の後に拒まれる一覧のテスト（差し替えた時計と転送）
- **満たす受け入れ条件:** 1・2・3・7・9
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 3: 最初のセグメントを打った時点の使用率で選ぶ
- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/account_decide.py`、`plugins/ndf/src/ndf/domains/relay/wrapper_launch.py`、`plugins/ndf/src/ndf/domains/relay/launch_inputs.py`、`plugins/ndf/src/ndf/domains/relay/launch_target.py`、`plugins/ndf/src/ndf/domains/relay/cli.py`（`_run` の割り込みの信号）、`plugins/ndf/tests/domains/relay/test_account_decide.py`、`plugins/ndf/tests/domains/relay/test_wrapper_launch.py`
- **変更内容:** `Pool.unknown`・`_start`・`_initial`（明示によらずいつも OAuth の使用率を取る。明示した従量の接続は並びに入れず替え先 `Choice.fallback` に入れ、今の「並びの前に試す」振る舞いを消す）・`Choice.rows`・`_launch_target` と `Inputs.excluded`（上限を取得の結果の行で判定する）・`_fallback`（既定のログインで引き継ぐ認証・提供元・設定の選択・接続先の変数の名前を、`account-drop` の表と `ANTHROPIC_BASE_URL` から 1 行に出す）・全件取得の失敗で、環境変数の従量の接続と保存した OAuth のアカウントが両方あるときは、保存した OAuth のアカウント → 従量の接続 → 既定のログインの順・`relay.cli._run`（取得が返るまで `ISIG` を残す）
- **満たす受け入れ条件:** 4・5・6・7・10
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 使用率の取得 | Task 1 | 5215:7・5215:8・5215:9 | 480 | 1 | 無し | 3 |  |
| 一覧 | Task 2 | 5215:1・5215:2・5215:3・5215:7・5215:9 | 220 | 2 | 使用率の取得（一覧が fetch_fresh_all と fresh_rows を呼ぶ） | 5 |  |
| 起動の選択 | Task 3 | 5215:4・5215:5・5215:6・5215:7・5215:10 | 280 | 2 | 使用率の取得（最初のセグメントが fetch_fresh_all と fresh_rows を呼ぶ） | 6 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 使用率の取得 | 使用率の取得: ランチャー（#5214）、片付け（#5214）、自分の導入（#5214） | 無し |
| 2 | 一覧、起動の選択 | 一覧: ランチャー（#5214）、片付け（#5214）、自分の導入（#5214）、古い経路の撤去（#5214）、起動の選択<br>起動の選択: ランチャー（#5214）、片付け（#5214）、自分の導入（#5214）、一覧 | 使用率の取得 → 一覧: 一覧が fetch_fresh_all と fresh_rows を呼ぶ<br>使用率の取得 → 起動の選択: 最初のセグメントが fetch_fresh_all と fresh_rows を呼ぶ |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | `accounts.py`（784 行）には関数を足し、`FetchGate`・`_fetch_locked`・`fetch_usage` は数行ずつ変えるだけで、今の構造の上に積める |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | しない | 単位どうしは `fetch_fresh_all` を呼ぶだけで、同じ形の処理が重ならない |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| #5138 が `accounts.py`・`account_*.py` を同時に変える | 後から入る側がマージで解く |
| 並行の取得で 429 が増える | 取れなかった行として出し、止めない。リリース後テストで `error` の件数を見る |

## 完了の定義
- [ ] 受け入れ条件 1〜10 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] 非機能の条件をテストで確かめた（本物の時間は待たない）。取得の結果を待つのは 4 件で 15 秒まで（締切を過ぎた取得は `timeout` にして待たない）。例外として、開始から 12 秒までに始めた 3 つの書き込み（POST を始めたトークンの更新、始めた保留の資格情報の書き戻し、POST を送らずに書く `needs_relogin` の記録）は、締切を過ぎても保存まで待ってから終わる。12 秒の後は 3 つとも新しく始めない。予約しただけで POST を始めていない更新は待たない。GET は 1 件につき 2 回まで
- [ ] 全体のテストと静的解析が通る
