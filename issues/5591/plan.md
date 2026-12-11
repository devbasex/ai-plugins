# NDF が起動する会話と処理: Redmine の API キーを取り除く 3 か所を外す の実装計画（#5591）

受け入れ条件のハッシュ値: #5591=8dc6024672d8

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)（Issue https://github.com/devbasex/ai-plugins/issues/5591 ）。受け入れ条件は `5591:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [design.md](./design.md)。詳細設計は設計書の「どこを変えるか」に畳んだ（新設する関数 0・シグネチャを変える関数 0）
- モード: `standard`（機能追加で、子が受け取る環境変数と停止の理由の文が変わり公開インタフェースに触れ、触るファイルが 35 あるため）

## 修正対象

関数ごとの変える前と後は、設計書の「どこを変えるか」にあるので、ここには写さない。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/__main__.py` | `redmine.take_key(os.environ)` の行と、使わなくなる `import` を消す |
| `plugins/ndf/src/ndf/adapters/redmine.py` | `take_key`・`_held`・`keyed_start_hint` を消す。`held_key` は環境から読み、`no_key_reason` は案内を足さない |
| `plugins/ndf/src/ndf/adapters/run_log.py` | `add_secret`・`_extra_secrets` を消し、`secret_values` は環境の値だけを返す |
| `plugins/ndf/src/ndf/domains/relay/session_env.py` | `child_env` のキーを外す行と、使わなくなる `import` を消す |
| `plugins/ndf/src/ndf/domains/relay/hub.py` | `spawn_env` のキーを空文字にする行と、使わなくなる `import` を消す |
| `plugins/ndf/src/ndf/domains/release/acceptance_record.py`・`domains/records/issues_entry.py`・`domains/records/close_release.py`・`domains/tickets/read.py` | 停止理由の文から `keyed_start_hint()` の連結を外す |
| `plugins/ndf/src/ndf/domains/release/ndf_settings.py`・`testing/command.py`・`domains/crossrefactor/collect.py`・`domains/crossreview/round_tests.py` | 子の出力を外へ出す所で、全文を伏せてから末尾を切る。`ndf route test` は子の出力を 1 行ずつ伏せて呼び手へ写す |
| `plugins/ndf/skills/development-workflow/references/issue-trackers.md` | `command claude` で始める回避と「次のプロセスは API キーを持たない」の表を書き直す |
| テスト | 設計書の「設計の結果」の 21 ファイル。`redmine._held`・`run_log._extra_secrets` の差し替えを環境変数の差し替えに直し、受け入れ条件 1〜5 のテストを足す |

## タスク分解

分け方と順番の理由: 変更は、キーを取り除く処理を外すこと（設計書の決定 1）、古い案内を消すこと（決定 2）、子のコマンドの出力を外へ出す所でキーを伏せること（決定 3）の 3 つである。決定 2 の停止理由のテストは、キーが無い状態を `held_key` の差し替えで作っている。先に決定 1 で `held_key` を環境から読む形にし、テストの差し替えを環境変数へ移しておけば、決定 2 のテストはその形のまま書ける。そのため Task 1 → Task 2 の順にする。Task 3 は Task 1 と同時に入れる（Task 1 だけを入れると、子が表示したキーが結果・端末・AI のプロンプトへ出る）。

### Task 1: Redmine のキーを取り除く 3 か所を外し、使う時に環境から読む

- **対象ファイル:** `plugins/ndf/src/ndf/__main__.py`、`plugins/ndf/src/ndf/adapters/redmine.py`、`plugins/ndf/src/ndf/adapters/run_log.py`、`plugins/ndf/src/ndf/domains/relay/session_env.py`、`plugins/ndf/src/ndf/domains/relay/hub.py` と、`plugins/ndf/tests/` の下の `conftest.py`・`adapters/test_redmine.py`・`adapters/test_redact_output.py`・`domains/relay/test_relay_redmine_key.py`・`progress/test_plan_keep.py`・`progress/test_run_tickets.py`・`core/test_issue_body.py`・`domains/backlog/conftest.py`・`domains/crossreview/test_crossreview_report_redmine.py`・`domains/crossreview/test_crossreview_leftover_issues.py`・`domains/records/test_issues_ticket_states.py`・`domains/tickets/test_read.py`・`domains/tickets/test_cli.py`・`domains/tickets/test_write.py`・`support/tickets_world.py`
- **変更内容:** 設計書の決定 1。`take_key` の呼び出しと `take_key`・`_held`・`add_secret`・`_extra_secrets`、`child_env` と `spawn_env` のキーの行を消し、`held_key` を環境から読む形にする。テストの共通の準備で `REDMINE_API_KEY` を外し、`_held`・`_extra_secrets` を差し替えるテストを `monkeypatch.setenv`・`delenv` に直す
- **満たす受け入れ条件:** 5591:1、5591:2、5591:3、5591:4
- **進め方:** 受け入れ条件 1〜4 のテスト（設計書の「テスト設計」）を先に書き、落ちることを確かめてから 3 か所を外して通す。条件 1・3 は、通常の入口（`ndf.__main__` の起動処理）を通った後も `os.environ` にキーが残ることを合わせて確かめる。実行ログでキーが伏せられることを確かめる `test_redact_output.py` のテストも、キーを環境に残した形で通り続けることを確かめる

### Task 2: ラッパーの会話向けの古い案内を、停止理由と手順書から消す

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/redmine.py`、`plugins/ndf/src/ndf/domains/release/acceptance_record.py`、`plugins/ndf/src/ndf/domains/records/issues_entry.py`、`plugins/ndf/src/ndf/domains/records/close_release.py`、`plugins/ndf/src/ndf/domains/tickets/read.py`、`plugins/ndf/skills/development-workflow/references/issue-trackers.md` と、`plugins/ndf/tests/` の下の `domains/relay/test_relay_redmine_key.py`・`domains/tickets/test_read.py`・`domains/tickets/test_cli.py`・`domains/records/test_issues_ticket_states.py`・`domains/records/test_close_release_tickets.py`・`domains/release/test_acceptance_ensure.py`・`progress/test_run_tickets.py`
- **変更内容:** 設計書の決定 2。`keyed_start_hint` を消し、`no_key_reason` と停止理由を組む 4 か所からその連結を外す。手順書は、キーを入れたシェルから始めればラッパーの会話と作業を任せた AI にも届き、レーンは tmux のサーバーの環境しだいである、と書き直す。「`command claude` が出る」を確かめている今のテストは、案内が出ないことを確かめる形に置き換える
- **満たす受け入れ条件:** 5591:5
- **進め方:** `NDF_RELAY_DIR` がある環境でキーが無いとき、停止理由に案内が出ないテストを先に書き、落ちることを確かめてから案内を消して通す

### Task 3: 子のコマンドの出力を NDF が外へ出す所で、キーの値を伏せる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/release/ndf_settings.py`、`plugins/ndf/src/ndf/testing/command.py`、`plugins/ndf/src/ndf/domains/crossrefactor/collect.py`、`plugins/ndf/src/ndf/domains/crossreview/round_tests.py` と、`plugins/ndf/tests/` の下の `domains/release/test_release_files.py`・`testing/test_command.py`・`domains/crossrefactor/test_added_tests_collected.py`・`domains/crossreview/test_crossreview_round_tests.py`
- **変更内容:** 設計書の決定 3。子へ渡す環境は変えず、出力を外へ出す所で `run_log.redact_output` を掛ける。末尾だけを出す所（`run_step` の 500 文字・`_collect` の 400 文字・`_output_tail` の末尾の行）は、**全文を伏せてから末尾を切る**。`ndf route test` の `_run_child` は、子の出力を管で受け、新設する `_pass_masked` で 1 行ずつ伏せて呼び手へ写す
- **満たす受け入れ条件:** 無し（Task 1 で開く書き出しの経路を塞ぐ。要求仕様書の非機能の条件「セキュリティ（書き出し）」）
- **進め方:** テストは子のプロセスを起動しない（`tdd-cycle` の「テストに書かないもの」）。`run_step` は同じプロセスで呼び、`ndf_settings` の `subprocess.run` を、非ゼロの終了コードとダミーの標準エラーを返す偽物に差し替える。`_collect` は `slots.run_command` を偽物に差し替える。`_pass_masked` と `_output_tail` には、メモリ上の入出力と `CompletedProcess` を渡す。同じファイルにある、`false` や `sh` を起動する既存のテストの形にはならわない。キーが末尾の境目にまたがる場合を含めたテストを先に書き、落ちることを確かめてから伏せる処理を足して通す

## レビューの単位

分け方の理由: 合わせた見込みは約 390 行で、目安の 400 行に収まる。Task 1・2 は同じファイル `adapters/redmine.py` と同じテストのファイルを触る。Task 3 は Task 1 と同時に入れる必要がある。そのため 1 つの単位にした。

行数は `git diff --shortstat <ベース>...HEAD -- . ':(exclude)uv.lock'` で数える。

<!-- ndf plan units render が書き直す -->

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Redmine のキー | Task 1・2・3 | 5591:1・5591:2・5591:3・5591:4・5591:5 | 390 | 1 | 無し | 1 |  |

## 並列と直列

<!-- ndf plan units render が書き直す -->

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | Redmine のキー | Redmine のキー: 無し | 無し |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 変更は行を消すことが中心で、1 つのファイルにタスクが集まる形ではない |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | しない | 単位が 1 つで、単位をまたぐ重複が生じない |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 開発者のシェルに実物の `REDMINE_API_KEY` があると、テストがそのキーを読む | Task 1 でテストの共通の準備から外す |
| キーを取り除かなくなると、`ndf route test`・cross-refactoring のテスト・リリースの設定の手順には常に、cross-review のテストと配布結果の確認には設定で許可したときにキーが渡る | 渡る範囲は設計承認ゲートで利用者が判断する（設計書の「人へ残す判断」）。子が表示したキーは Task 3 で、外へ出す前に伏せる。資格情報すべての受け渡しを絞ることは [#5610](https://github.com/devbasex/ai-plugins/issues/5610) で扱う |
| [#5574](https://github.com/devbasex/ai-plugins/issues/5574) が同じ Redmine のアダプターを消す予定である | 先に入れた方に後の方が合わせる。この変更は削るものが中心で、競合は小さい |

## 切り戻し手順

- 単位の PR を revert すれば戻る。データの形は変えないので、ほかの操作は要らない

## 完了の定義

- [ ] 受け入れ条件（5591:1〜5）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 要求仕様書の「検証手段」のテストが通る
