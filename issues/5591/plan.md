# NDF が起動する会話と処理: Redmine の API キーを取り除く 3 か所を外す の実装計画（#5591）

受け入れ条件のハッシュ値: #5591=ad5896d7db03

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)（Issue https://github.com/devbasex/ai-plugins/issues/5591 ）。受け入れ条件は `5591:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [design.md](./design.md)。詳細設計は設計書の「どこを変えるか」に畳んだ（新設する関数 2・シグネチャを変える関数 0）
- モード: `standard`（機能追加で、子が受け取る環境変数と停止の理由の文が変わり公開インタフェースに触れ、触るファイルが最大 38 あるため（`tmux.py` は案 A、`env.json` は案 B のときだけ触る））

## 修正対象

関数ごとの変える前と後は、設計書の「どこを変えるか」にあるので、ここには写さない。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/__main__.py` | レーンの境界のテストが通った後に、`redmine.take_key(os.environ)` の行と、使わなくなる `import` を消す |
| `plugins/ndf/src/ndf/adapters/redmine.py` | `take_key`・`_held`・`keyed_start_hint` を消す。`held_key` は環境から読み、`no_key_reason` は案内を足さない |
| `plugins/ndf/src/ndf/adapters/run_log.py` | `add_secret`・`_extra_secrets` を消し、`secret_values` は環境の値だけを返す |
| `plugins/ndf/src/ndf/domains/relay/session_env.py` | `__main__.py` と同じ順で、`child_env` のキーを外す行と、使わなくなる `import` を消す |
| `plugins/ndf/src/ndf/domains/relay/hub.py`・`plugins/ndf/src/ndf/domains/relay/tmux.py` | 保留（設計書の「保留中の判断: レーンへのキーの扱い」）。案 A なら、`Tmux._run` が tmux へ渡す環境を `redmine.without_key` に通し、`new_session_args` が起動コマンドの先頭に `env -u REDMINE_API_KEY` を付け、`spawn_env` のキーを空文字にする行を消す。案 B なら、設計書の案 B の成り立つ条件を決めてから、`NDF_REDMINE_PAIR`（`contracts/domains/env.json` の行を含む）と `held_key()` の照合を入れる |
| `plugins/ndf/src/ndf/adapters/redmine.py`（決定 4 の分） | `without_key` を足す |
| `plugins/ndf/src/ndf/testing/slots.py`・`plugins/ndf/src/ndf/testing/command.py`・`plugins/ndf/src/ndf/domains/release/ndf_settings.py`・`plugins/ndf/src/ndf/domains/release/delivery_confirm.py` | `run_command`・`_run_child`・`step_env`・`_limited_env` が、子へ渡す環境を `redmine.without_key` に通す |
| `plugins/ndf/src/ndf/domains/release/acceptance_record.py`・`domains/records/issues_entry.py`・`domains/records/close_release.py`・`domains/tickets/read.py` | 停止理由の文から `keyed_start_hint()` の連結を外す |
| `plugins/ndf/skills/development-workflow/references/issue-trackers.md` | `command claude` で始める回避と「次のプロセスは API キーを持たない」の表を書き直す |
| テスト | 設計書の「設計の結果」の 22 ファイル。`redmine._held`・`run_log._extra_secrets` の差し替えを環境変数の差し替えに直し、受け入れ条件 1〜7 のテストを足す |

## タスク分解

分け方と順番の理由: 変更は、キーを取り除く処理を外すこと（設計書の決定 1）と、古い案内を消すこと（決定 2）の 2 つである。決定 2 の停止理由のテストは、キーが無い状態を `held_key` の差し替えで作っている。先に決定 1 で `held_key` を環境から読む形にし、テストの差し替えを環境変数へ移しておけば、決定 2 のテストはその形のまま書ける。そのため Task 1 → Task 2 の順にする。Task 1 の中では、キーを取り除く処理を外す前に、キーが渡ってはいけない所（プロジェクトが決めるコマンドと、選んだ案のレーンの境界）を先に閉じてテストで守る（設計書の「保留の間に進めてよい作業」）。

### Task 1: Redmine のキーを取り除く 3 か所を外し、使う時に環境から読む

- **対象ファイル:** `plugins/ndf/src/ndf/__main__.py`、`plugins/ndf/src/ndf/adapters/redmine.py`、`plugins/ndf/src/ndf/adapters/run_log.py`、`plugins/ndf/src/ndf/domains/relay/session_env.py`、`plugins/ndf/src/ndf/domains/relay/hub.py`、`plugins/ndf/src/ndf/domains/relay/tmux.py`（案 A のとき）、`plugins/ndf/src/ndf/testing/slots.py`、`plugins/ndf/src/ndf/testing/command.py`、`plugins/ndf/src/ndf/domains/release/ndf_settings.py`、`plugins/ndf/src/ndf/domains/release/delivery_confirm.py` と、`plugins/ndf/tests/` の下の `conftest.py`・`adapters/test_redmine.py`・`adapters/test_redact_output.py`・`domains/relay/test_relay_redmine_key.py`・`progress/test_plan_keep.py`・`progress/test_run_tickets.py`・`core/test_issue_body.py`・`domains/backlog/conftest.py`・`domains/crossreview/test_crossreview_report_redmine.py`・`domains/crossreview/test_crossreview_leftover_issues.py`・`domains/records/test_issues_ticket_states.py`・`domains/tickets/test_read.py`・`domains/tickets/test_cli.py`・`domains/tickets/test_write.py`・`support/tickets_world.py`・`domains/relay/test_relay_hub.py`・`testing/test_slots.py`・`testing/test_command.py`・`domains/release/test_release_files.py`・`domains/release/test_release_delivery.py`
- **変更内容:** 設計書の決定 1・4（決定 3 と `spawn_env` は下の「保留する部分」）。`take_key` の呼び出しと `take_key`・`_held`・`add_secret`・`_extra_secrets`、`child_env` のキーの行を消し、`held_key` を環境から読む形にする。テストの共通の準備で `REDMINE_API_KEY` を外し、`_held`・`_extra_secrets` を差し替えるテストを `monkeypatch.setenv`・`delenv` に直す。`run_command`・`_run_child`・`step_env`・`_limited_env` は、`redmine.without_key` を通した環境で子を起動する。キーを取り除く処理を外すと、レーンとプロジェクトが決めるコマンドへの漏れ口が開くので、この 2 つを閉じてテストで守るまでを Task 1 の完了とする
- **満たす受け入れ条件:** 5591:1、5591:2、5591:3、5591:4、5591:6、5591:7
- **保留する部分:** レーンの境界（`hub.spawn_env`・`tmux.py`・決定 3。条件 5591:2・5591:6 の分）は、設計承認ゲートで案 A か案 B を選ぶまで手を付けない。`take_key` と `child_env` のキーの行を消すことも、境界のテストが通るまで行わない。先に消すと、レーンの中でもキーを取り除く処理が無くなり、共有する tmux のサーバーに残ったキーがレーンで使われ、`has`・`kill`・`send` がキーを tmux のログへ渡すためである。案を選んだら、この Task の対象ファイル・変更内容・受け入れ条件を書き直してから実装する。保留の間に進めてよいのは、決定 4（下の進め方の (1)）だけである。Task 2（決定 2）はレーンの境界に関わらないが、テストの書き方を Task 1 にそろえるため、計画どおり Task 1 の後に進める
- **進め方:** 次の順に進める。(1) 受け入れ条件 7 のテストを書き、`without_key` を 4 か所に入れて通す。(2) 選んだ案のレーンの境界のテスト（案 A なら A-1・A-2）を書き、境界を入れて通す。(3) (1) と (2) のテストが通った後に、受け入れ条件 1〜4 のテストを書き、落ちることを確かめてから `take_key` と `child_env` のキーの行を外して通す。(3) を (2) より先に入れない。条件 1・3 は、通常の入口（`ndf.__main__` の起動処理）を通った後も `os.environ` にキーが残ることを合わせて確かめる。条件 7 は、起動の関数（`subprocess.Popen`・`subprocess.run`）を差し替えて、子へ最終的に渡す環境を見る。実行ログでは、環境に残した作り物のキーの値が出力に残らないことと、名前が秘密の形に当たらない宣言済みの秘密（`AWS_ACCESS_KEY_ID`）の値も伏せられることを、`test_redact_output.py` で確かめる（設計書の「テスト設計」の前提 2 の 2 行）

### Task 2: ラッパーの会話向けの古い案内を、停止理由と手順書から消す

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/redmine.py`、`plugins/ndf/src/ndf/domains/release/acceptance_record.py`、`plugins/ndf/src/ndf/domains/records/issues_entry.py`、`plugins/ndf/src/ndf/domains/records/close_release.py`、`plugins/ndf/src/ndf/domains/tickets/read.py`、`plugins/ndf/skills/development-workflow/references/issue-trackers.md` と、`plugins/ndf/tests/` の下の `domains/relay/test_relay_redmine_key.py`・`domains/tickets/test_read.py`・`domains/tickets/test_cli.py`・`domains/records/test_issues_ticket_states.py`・`domains/records/test_close_release_tickets.py`・`domains/release/test_acceptance_ensure.py`・`progress/test_run_tickets.py`
- **変更内容:** 設計書の決定 2。`keyed_start_hint` を消し、`no_key_reason` と停止理由を組む 4 か所からその連結を外す。手順書は、キーを入れたシェルから始めればラッパーの会話と作業を任せた AI にも届き、レーンは tmux のサーバーの環境しだいである、と書き直す。「`command claude` が出る」を確かめている今のテストは、案内が出ないことを確かめる形に置き換える
- **満たす受け入れ条件:** 5591:5
- **進め方:** `NDF_RELAY_DIR` がある環境でキーが無いとき、停止理由に案内が出ないテストを先に書き、落ちることを確かめてから案内を消して通す

## レビューの単位

分け方の理由: 合わせた見込みは約 380 行で、目安の 400 行に収まる。2 つのタスクは同じファイル `adapters/redmine.py` と同じテストのファイルを触るので、1 つの単位にした。

行数は `git diff --shortstat <ベース>...HEAD -- . ':(exclude)uv.lock'` で数える。

<!-- ndf plan units render が書き直す -->

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Redmine のキー | Task 1・2 | 5591:1・5591:2・5591:3・5591:4・5591:5・5591:6・5591:7 | 380 | 1 | 無し | 1 |  |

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
| キーを取り除かなくなると、テスト・静的解析のコマンド・リリースの設定の手順・配布結果の確認のコマンドにキーが渡り、失敗の出力から修正担当の AI と `release-steps` の結果へ書き出される | Task 1 で `run_command`・`_run_child`・`step_env`・`_limited_env` が `without_key` でキーを外し、受け入れ条件 7 のテストで縛る（設計書の決定 4）。Redmine のキー以外の資格情報の許可リストは [#5610](https://github.com/devbasex/ai-plugins/issues/5610) で扱う |
| レーンで、依頼元と違うキーと `REDMINE_URL` の組（tmux の `update-environment` で接続先だけ入れ替わった組や、別の Redmine のために起動したサーバーの組）を使い、キーが別の Redmine へ送られるか、別のチケットを読み書きする | 保留（設計書の「保留中の判断」）。案 A なら、Task 1 で tmux へ渡す環境とラッパーの起動の直前でキーを外し、A-1・A-2 のテストで縛る。案 B なら、成り立つ条件を決めてから照合を入れる。どちらでも、境界のテストが通るまで `take_key` と `child_env` の行を消さない |
| [#5574](https://github.com/devbasex/ai-plugins/issues/5574) が同じ Redmine のアダプターを消す予定である | 先に入れた方に後の方が合わせる。この変更は削るものが中心で、競合は小さい |

## 切り戻し手順

- 単位の PR を revert すれば戻る。データの形は変えないので、ほかの操作は要らない

## 完了の定義

- [ ] 受け入れ条件（5591:1〜7）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 要求仕様書の「検証手段」のテストが通る
