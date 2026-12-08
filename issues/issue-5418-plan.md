# development-workflow: Redmine のチケットを指して、GitHub の Issue を作らずに工程を通せる、の実装計画（#5418）

受け入れ条件のハッシュ値: #5418=22b9fbfdb60a

## 関連リンク

- 要求仕様: [issue-5418-requirements.md](./issue-5418-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/5418 ）
  - 受け入れ条件は `5418:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
  - 取り消し線で消した旧い 5 と 7 は数えない
- 設計書: [issue-5418-design.md](./issue-5418-design.md)。関数の仕様・異常系・単体テストの観点は詳細設計書 [issue-5418-design-detail.md](./issue-5418-design-detail.md) にある
- モード: `standard`（設定のスキーマと工程の始め方という公開インタフェースを変え、触るファイルが 4 を超えるため、設計書も実装計画も省けない）

## 修正対象

詳細設計書の「モジュールマップ」から引き写す。パスは `plugins/ndf/` からの相対で、`src/ndf/` の下のファイルは `src/ndf/` も省く。関数の仕様は、詳細設計書の右の列の小見出しにある。

### 新設するファイル

| ファイル | 変える中身 | 詳細設計書の小見出し |
| --- | --- | --- |
| `contracts/child_env.py` | 子のプロセスへ渡す環境を組み立てる `build` | 子のプロセスの環境 |
| `adapters/redmine.py` | チケット 1 件を GET で読む `read_issue` と `TicketText`・`RedmineError` | Redmine のアダプター |
| `core/tracker_decide.py` | 指定・参照・ブランチ名・URL・管理先の識別の判断（`declared_of`・`kind_of`・`redmine_settings`・`identity`・`identity_error`・`ref`・`resolve`・`refs_in`・`is_work_branch`・`branch_name`・`ticket_page`・`new_page`） | 管理先の部品 |
| `core/tracker.py` | 設定を読み、管理先ごとの読み取りと記録の保存先を返す（`load`・`Tracker.text`・`Tracker.records`・`Tracker.url`・`require_same`） | 管理先の部品 |
| `core/ticket_copy.py` | 試行の中のコピーの読み書き（`read`・`write`・`fetch_once`・`clear`） | 工程の差し込みとコピー |
| `core/publish_decide.py` | 公開の対象と未承認のバージョンの判断（`parse_raw_log`・`is_target`・`versions`・`unapproved`・`plain_push`・`gh_write_refusal`） | 公開の照合 |
| `core/publish_ledger.py` | 公開の台帳の読み書き（`exists`・`load`・`update`・`ensure`・`record_presented`・`record_answer`・`record_sent`） | 公開の照合 |
| `core/publish.py` | 送り先を固定して照合し、送る（`enforced`・`locate`・`prepare`・`send`） | 公開の照合 |
| `progress/stage_prepare.py` | 工程の入力の用意（`run._prepare` を移した `prepare`）と、足りないチケットを前景で読み足す `record_missing`・`refill`・`current_copy_dir`・`after_step` | 工程の差し込みとコピー |
| `progress/ticket_gate.py` | 工程の定義に無い質問を作り、回答を記録して引く（`open_question`・`answer`・`answered`・`machine_for_branch`） | 質問と回答 |
| `progress/publish_gate.py` | 照合付きの送信を呼び、承認が要れば質問を作る `send_or_ask` と、公開待ちを各 CLI の結果に直す `as_result` | 公開の照合 |
| `domains/backlog/tickets_cli.py` | `ndf issues` の 7 つのサブコマンド（`resolve`・`show`・`draft`・`branch`・`merge`・`done`・`publish`） | `ndf issues` |
| `domains/records/close_ticket.py` | `redmine` の完了の判定を反映の文面と質問にする（`close_one`・`close_many`・`ticket_write`） | 完了の判定 |
| `domains/hooks/guards/publish.py` | AI が打つ GitHub への内容の書き込みを止める `check` | 照合して送る経路 |
| `contracts/limits/redmine.read.json` | 読み取り 1 回の時間の上限（30 秒） | 設定と表 |
| `skills/development-workflow/references/redmine.md` | `redmine` の手順を 1 本にまとめる | 手順書 |

### 変更するファイル

| ファイル | 変える中身 | 詳細設計書の小見出し |
| --- | --- | --- |
| `core/issue_body.py`・`core/places.py`・`contracts/worker_paths.py`・`contracts/worker_paths_open.py` | `LocalBodies` と `prepare_tickets`・`check_private` を新設し、`read_file` を変える | 本文の保存先とチケット記録 |
| `domains/backlog/cli.py` | `build_parser`・`run` に `ndf issues` の新しいサブコマンドを登録し、`cmd_due` を `redmine` で `not_applicable` にする | `ndf issues` |
| `progress/gate/entry.py`・`progress/plan/cli.py`・`progress/plan/cli_parser.py`・`contracts/facts/answers.json`・`contracts/schemas/result.schema.json`・`contracts/workflow/progress.json` | 工程の定義に無い質問の回答を受ける（`_cmd_give`・`parser`・`_cmd_work`・`_cmd_request_answer`） | 質問と回答 |
| `progress/records.py` | `sync_records`・`_targets`・`pr_section`・`pr_tables`・`failure_summary` で Issue の分をチケット記録へ書き分ける | 工程の記録 |
| `progress/issue_values.py`・`progress/invoke.py`・`progress/run.py`・`progress/command.py`・`progress/units_invoke.py`・`contracts/workflow/context.schema.json` | 差し込みに Redmine の題と参照・URL の行を渡す。`representative`・`work_branch_error` を新設する | 工程の差し込みとコピー |
| `core/plan/cli.py`・`progress/units_criteria.py`・`domains/loop/acceptance.py`・`domains/loop/acceptance_release.py`・`domains/release/acceptance_prune.py`・`domains/release/acceptance_record.py`・`domains/materials/cli.py` | 確認の表をチケット記録で読み書きし、`redmine` では確認の表を GitHub の Issue のコメントへ退避しない | 受け入れ条件の確認 |
| `domains/records/cli.py`・`domains/records/close_release.py`・`domains/records/cleanup_stage.py`・`domains/release/record_read.py`・`core/release_record.py`・`domains/release/record.py`・`domains/release/record_unversioned.py`・`domains/release/acceptance_record.py` | 完了の判定の入力の取り方を替え、クローズの代わりに反映の文面で `gate` にする。リリース記録に管理先の識別を書き、`close-release` が番号を読む前に照合する。`redmine` の対応の記録は、チケット記録の確認の表から作る | 完了の判定 |
| `core/issue_docs.py`・`core/requirements_decide.py`・`core/requirements_docs.py`・`core/requirements_history.py`・`domains/records/requirements_cmd.py` | 「元の Issue」の行の URL を管理先の URL と突き合わせる | 要求仕様書の読み取り |
| `core/run_trailer_decide.py`・`core/worker.py`・`contracts/worker/kinds.json`・`contracts/templates/pr.json`・`domains/release/acceptance_record.py` | 参照を `redmine#<番号>` で書き、読み戻す | Pull Request とコミットの参照 |
| `progress/units_guard.py`・`progress/units_cli.py`・`domains/worktree/merged_decide.py`・`domains/worktree/cleanup.py`・`domains/release/process_pulls.py`・`progress/gate/finishing.py` | `feature/<番号>-<要約>` を工程のブランチと見分ける | 作業ブランチの判定と作業場所の用意の検査 |
| `progress/plan/idle.py`・`progress/plan/report.py`・`core/refs/__init__.py` | `redmine` では GitHub の Issue の一覧を読まない | GitHub の Issue の一覧を読む箇所 |
| `domains/crossreview/leftover.py`・`domains/crossreview/cli_report.py` | 残した指摘を起票せず、起票の文面を記録に足す | cross-review の残した指摘 |
| `adapters/git_remote.py` | 読み替えの判定の関数を新設する | 公開の照合 |
| `contracts/hooks/guards.json`・`contracts/schemas/io/` の 4 つの `.result.schema.json`・`core/plan/steps.py`・`core/plan/transition_decide.py`・`core/plan/runner.py`・`domains/crossreview/push.py`・`fixer.py`・`cli.py`・`progress/units_sync.py`・`progress/units_invoke.py`・`domains/release/assemble.py`・`cli.py`・`domains/crossrefactor/local_gate.py`・`final_gate.py`・`cli.py`・`domains/docrebuild/gate.py`・`cli.py` | push を照合付きの送信に替える。文書の作り直しは、承認の後に残したコミットの送信から CI 待ちと再レビューへ戻る | 照合して送る経路 |
| `progress/design_record.py`・`progress/gate/asking.py`・`progress/run_view.py` | `public_approval` を新設し、既存の承認ゲートの承認を公開の承認に使う | 公開の承認の流用と登録 |
| 子のプロセスを起動する 51 のファイル（Task 5 の対象ファイル） | すべての起動で `env=` に `build` の値を渡す | 子のプロセスの環境 |
| `contracts/schemas/ndf-settings/project.schema.json`・`skills/development-workflow/schemas/project.schema.json`・`contracts/domains/env.json`・`locations.json`・`ndf-files.json`・`docs/contracts/commands.md`・`env.md`・`files.md`・`ndf-settings.md` | `Issues.redmine`・`REDMINE_API_KEY`・`REDMINE_URL`・`.ndf/tickets` の行とコマンドの契約を足す | 設定と表 |
| 手順書（Task 24 の対象ファイル） | 各 Skill の該当の手順の頭から `references/redmine.md` を指す | 手順書 |

テストのファイルは設計書の「設計の結果」にあり、各タスクの対象ファイルに割り振った。

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

分け方と順番の理由:

- 種類は機能追加である。そのため、`github`・未設定・ほかの値のリポジトリの今の振る舞いを縛る退行テスト（Task 2）を、振る舞いを変えるどのタスクよりも前に置く
- その前に、準備のリファクタリング（Task 1）を置く。行数の安全網（1,000 行）にちょうど達している `progress/run.py` から、工程の入力の用意を移す（理由は「リファクタリングの時機」）
- 後は詳細設計書の依存の向きどおり、下の層から順に作る
  1. 設定の項目と共通の部品を作る（Task 3〜8）
  2. それを使う工程の各操作を切り替える（Task 10〜20）
  3. 公開の照合を送信の経路へつなぐ（Task 21・22）
  4. 契約の文書と手順書を書く（Task 23・24）
- 公開の照合（Task 9）を質問と回答（Task 10）より前に置くのは、質問の記録が公開の台帳を読むためである
- 各タスクは詳細設計書の小見出し 1 つか 2 つに当てる。タスクの終わりごとに、その小見出しの単体テストの観点で単独で確かめられるようにする

### Task 1: 工程の入力を用意する処理を新しいモジュールへ移す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/run.py`・`plugins/ndf/src/ndf/progress/stage_prepare.py`
- **変更内容:** `run._prepare` を `stage_prepare.prepare` へそのまま移し、`run.py` からは呼ぶだけにする（詳細設計書の「モジュールマップ」の分け方の理由）。振る舞いは変えない
- **満たす受け入れ条件:** 無し（準備のリファクタリング）
- **進め方:** 振る舞いを変えないので新しいテストは書かない。移す前と後で `tests/progress/test_run*.py` が変えずに通ることで確かめる

### Task 2: 今の振る舞いを縛る退行テスト

- **対象ファイル:** `plugins/ndf/tests/core/test_tracker.py`・`plugins/ndf/tests/domains/crossreview/test_crossreview_report.py`
- **変更内容:** 今の関数で縛るテストを足す（設計書のテスト設計の「10・11・I5」）。縛るのは、`issues.primary` が `github`・未設定・`unknown`・`markdown` のときの、参照の形・作業ブランチの判定（`sprint/` の接頭辞）・cross-review の起票の判定である。`test_tracker.py` はこの時点では今の関数だけを読み、管理先の部品は Task 8 で足す
- **満たす受け入れ条件:** 5418:10・5418:11
- **進め方:** 今のコードで通るテストを書いてコミットする。以後のタスクで変えずに通り続けることを確かめる

### Task 3: Redmine の接続の設定項目と表を足す

- **対象ファイル:** `plugins/ndf/contracts/schemas/ndf-settings/project.schema.json`・`plugins/ndf/skills/development-workflow/schemas/project.schema.json`・`plugins/ndf/contracts/domains/env.json`・`plugins/ndf/contracts/domains/locations.json`・`plugins/ndf/contracts/domains/ndf-files.json`・`plugins/ndf/contracts/limits/redmine.read.json`
- **変更内容:** 詳細設計書の「設定と表」のとおり、次を足す。`Issues.redmine`（`url`・`project`）、`REDMINE_API_KEY`（`child: "redmine-only"`）と `REDMINE_URL`、保存先 `ndf-tickets`、チケット記録と公開の台帳の行、読み取りの上限 30 秒である。`context.schema.json` の `tracker` は使う側と一緒に Task 11 で足す
- **満たす受け入れ条件:** 5418:8・5418:10
- **進め方:** 失敗するテスト（`redmine` の項目を持つ設定が読める・`url` が `http://` だと拒まれる・今の設定がそのまま読める）→ 表を足す → 整理

### Task 4: 子のプロセスの環境から API キーを除く共通の関数を置く

- **対象ファイル:** `plugins/ndf/src/ndf/contracts/child_env.py`・`plugins/ndf/tests/contracts/test_child_env.py`
- **変更内容:** `build` を新設する（詳細設計書の「子のプロセスの環境」）
- **満たす受け入れ条件:** 5418:8
- **進め方:** 失敗するテスト（キーが消え `GH_TOKEN` は残る・`extra` でキーを足しても消える）→ 最小の実装 → 整理

### Task 5: すべての子のプロセスの起動に共通の関数の環境を渡す

- **対象ファイル:** 詳細設計書の「子のプロセスの環境」の起動を直すファイルの表の 51 ファイル（単位のファイルの T5 に全部のパスがある）と `plugins/ndf/tests/contracts/test_child_env.py`
- **変更内容:** 全部の起動で `env=` に `build` の値を渡し、`os.exec*` は `execve`・`execvpe` にする。今の専用の関数（`step_env`・`tool_env` など）の結果は `base` に渡す。除かない起動 3 つ（中継が起動する会話）はテストの許可の一覧に理由と書く
- **満たす受け入れ条件:** 5418:8
- **進め方:** 失敗するテストを 2 種類書く → 起動を書き換える → 整理。1 つは構文の検査で、起動箇所を全部集め、許可の 3 件を除くどの起動も `env=` に `child_env.build` の戻り値を渡すことを確かめる（`env=` があるだけでは通さない）。もう 1 つは起動の関数の差し替えで、ステップ・`_probe`・バックグラウンドの起動・worker・テストのコマンドと、専用の環境の関数を使う起動が実際に渡す環境から `REDMINE_API_KEY` が除かれ、`GH_TOKEN` が残ることを確かめる。子のプロセスは起動しない

### Task 6: Redmine のチケット 1 件を読むアダプターを作る

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/redmine.py`・`plugins/ndf/tests/adapters/test_redmine.py`
- **変更内容:** `read_issue` を新設する（詳細設計書の「Redmine のアダプター」）。GET だけを持ち、失敗を原因の分かる理由の文にする
- **満たす受け入れ条件:** 5418:3・5418:8・5418:9・5418:12
- **進め方:** 失敗するテスト（httpx のトランスポートを偽物に差し替え、成功・キーなし・401・404・時間切れ・目立つキーの値が出力に出ない）→ 最小の実装 → 整理

### Task 7: チケット記録を手元のファイルへ読み書きする

- **対象ファイル:** `plugins/ndf/src/ndf/core/issue_body.py`・`plugins/ndf/src/ndf/core/places.py`・`plugins/ndf/src/ndf/contracts/worker_paths.py`・`plugins/ndf/src/ndf/contracts/worker_paths_open.py`・`plugins/ndf/tests/core/test_tracker.py`
- **変更内容:** `LocalBodies`・`prepare_tickets`・`check_private` を新設し、`read_file` を変える（詳細設計書の「本文の保存先とチケット記録」）
- **満たす受け入れ条件:** 5418:3・5418:8
- **進め方:** 失敗するテスト（2 つの書き手の行が両方残る・0700 と 0600 で作る・リンクや共有されたディレクトリでは止まる・`.gitignore` が置かれる）→ 最小の実装 → 整理

### Task 8: 管理先の部品を作る

- **対象ファイル:** `plugins/ndf/src/ndf/core/tracker_decide.py`・`plugins/ndf/src/ndf/core/tracker.py`・`plugins/ndf/tests/core/test_tracker.py`
- **変更内容:** 詳細設計書の「管理先の部品」の関数を新設する
- **満たす受け入れ条件:** 5418:1・5418:7・5418:9・5418:11・5418:13
- **進め方:** 失敗するテスト（受理表の指定・`feature/12-<要約>` の判定・`http://` と URL なしと `REDMINE_URL` の不一致でキーを送らない・`markdown` は今と同じ・記録の `tracker` と設定が違えば止まる）→ 最小の実装 → 整理。Task 2 のテストが変えずに通ることも確かめる

### Task 9: 公開の照合を作る

- **対象ファイル:** `plugins/ndf/src/ndf/core/publish_decide.py`・`plugins/ndf/src/ndf/core/publish_ledger.py`・`plugins/ndf/src/ndf/core/publish.py`・`plugins/ndf/src/ndf/adapters/git_remote.py`・`plugins/ndf/tests/core/test_publish_check.py`
- **変更内容:** 詳細設計書の「公開の照合」の関数を新設する。判断は `publish_decide` に置き、Git を起動せずにテストする。`enforced` は管理先の種類を引数 `kind` で受け、`core/tracker.py` を使わない。そのため Task 8 と並べて作れる。`tracker.load` の値を渡すのは Task 21 である
- **満たす受け入れ条件:** 5418:3
- **進め方:** 失敗するテスト（設計書のテスト設計の「要求仕様書に載せるもの」「公開の照合の範囲と送り先」の入力どおり）→ 最小の実装 → 整理。見込みが単位の上限に近いので、800 行を超えそうなら判断（`publish_decide`）と送信（`publish.py`）の間でタスクを分け直すかを、実装を始める前に conductor へ返す

### Task 10: 工程の定義に無い質問と回答

- **対象ファイル:** `plugins/ndf/src/ndf/progress/ticket_gate.py`・`plugins/ndf/src/ndf/progress/gate/entry.py`・`plugins/ndf/src/ndf/progress/plan/cli.py`・`plugins/ndf/src/ndf/progress/plan/cli_parser.py`・`plugins/ndf/contracts/facts/answers.json`・`plugins/ndf/contracts/schemas/result.schema.json`・`plugins/ndf/contracts/workflow/progress.json`・`plugins/ndf/tests/progress/test_ticket_gate.py`
- **変更内容:** 詳細設計書の「質問と回答」のとおり、`ticket_gate` を新設し、回答のコマンドが工程の定義に無い質問の回答を受けるようにする
- **満たす受け入れ条件:** 5418:4・5418:5
- **進め方:** 失敗するテスト（設計書のテスト設計の「結果と回答の契約」と「決定 5（保持）」の 3 つの回答の経路）→ 最小の実装 → 整理

### Task 11: 工程の差し込みとコピー

- **対象ファイル:** `plugins/ndf/src/ndf/core/ticket_copy.py`・`plugins/ndf/src/ndf/progress/stage_prepare.py`・`plugins/ndf/src/ndf/progress/issue_values.py`・`plugins/ndf/src/ndf/progress/invoke.py`・`plugins/ndf/src/ndf/progress/run.py`・`plugins/ndf/src/ndf/progress/command.py`・`plugins/ndf/src/ndf/progress/units_invoke.py`・`plugins/ndf/contracts/workflow/context.schema.json`・`plugins/ndf/tests/progress/test_tracker_redmine.py`
- **変更内容:** 詳細設計書の「工程の差し込みとコピー」のとおり。差し込みは Redmine の題と、本文の代わりにチケットの参照と URL の行を渡す。行数の安全網に近いファイル（`run.py`・`invoke.py`・`command.py`・`units_invoke.py`）には呼び出しの行だけを足す
- **満たす受け入れ条件:** 5418:1・5418:13
- **進め方:** 失敗するテスト（設計書のテスト設計の「1（入力の補い）」「1（工程の差し込み）」「1（読み取りの回数）」「受理表」の `progress new` の分）→ 最小の実装 → 整理

### Task 12: `ndf issues` の読み取りと起票のサブコマンド

- **対象ファイル:** `plugins/ndf/src/ndf/domains/backlog/tickets_cli.py`・`plugins/ndf/src/ndf/domains/backlog/cli.py`・`plugins/ndf/tests/domains/backlog/test_issues_redmine.py`
- **変更内容:** `resolve`・`show`・`draft`・`branch` を足し、棚卸しのサブコマンドを `redmine` で止める（詳細設計書の「`ndf issues`」）。`merge`・`done` は Task 15、`publish` は Task 21 で足す
- **満たす受け入れ条件:** 5418:1・5418:5・5418:6・5418:7
- **進め方:** 失敗するテスト（`show` が差し替えた Redmine の題と本文を返す・`draft` の用途ごとの `routes`・`due` が `not_applicable`・`branch` が `feature/12-<要約>` を返す）→ 最小の実装 → 整理

### Task 13: 工程の記録を書き分ける

- **対象ファイル:** `plugins/ndf/src/ndf/progress/records.py`・`plugins/ndf/tests/progress/test_tracker_redmine.py`
- **変更内容:** 詳細設計書の「工程の記録」のとおり、Issue の分はチケット記録へ、Pull Request の分は GitHub へ書く
- **満たす受け入れ条件:** 5418:2・5418:3・5418:13
- **進め方:** 失敗するテスト（進捗の同期で偽の GitHub への書き込みが Pull Request の番号だけになり、偽の Redmine が受けるのは GET だけ）→ 最小の実装 → 整理

### Task 14: 受け入れ条件の確認をチケット記録で読み書きする

- **対象ファイル:** `plugins/ndf/src/ndf/domains/loop/acceptance.py`・`plugins/ndf/src/ndf/domains/loop/acceptance_release.py`・`plugins/ndf/src/ndf/domains/release/acceptance_prune.py`・`plugins/ndf/src/ndf/domains/release/acceptance_record.py`・`plugins/ndf/src/ndf/progress/units_criteria.py`・`plugins/ndf/src/ndf/core/plan/cli.py`・`plugins/ndf/src/ndf/domains/materials/cli.py`・`plugins/ndf/tests/progress/test_tracker_redmine.py`
- **変更内容:** 詳細設計書の「受け入れ条件の確認」のとおり
- **満たす受け入れ条件:** 5418:2・5418:3
- **進め方:** 失敗するテスト（確認の記録で GitHub の Issue を読まず書かない・`prune` がコピーの無い表を Issue のコメントへ退避せずチケット記録に残す・`prune --release` が管理先の違うリリース記録で止まる・`legacy-refactor` の条件をチケットの本文から数える）→ 最小の実装 → 整理

### Task 15: 完了の判定を反映の文面にする

- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/close_ticket.py`・`plugins/ndf/src/ndf/domains/records/cli.py`・`plugins/ndf/src/ndf/domains/records/close_release.py`・`plugins/ndf/src/ndf/domains/records/cleanup_stage.py`・`plugins/ndf/src/ndf/domains/release/record_read.py`・`plugins/ndf/src/ndf/core/release_record.py`・`plugins/ndf/src/ndf/domains/release/record.py`・`plugins/ndf/src/ndf/domains/release/record_unversioned.py`・`plugins/ndf/src/ndf/domains/release/acceptance_record.py`・`plugins/ndf/src/ndf/domains/backlog/tickets_cli.py`・`plugins/ndf/tests/domains/records/test_close_redmine.py`・`plugins/ndf/tests/domains/backlog/test_issues_redmine.py`
- **変更内容:** 詳細設計書の「完了の判定」と、「`ndf issues`」の `cmd_merge`・`cmd_done` のとおり
- **満たす受け入れ条件:** 5418:2・5418:4
- **進め方:** 失敗するテスト（設計書のテスト設計の「2・I1」「4」「決定 6（まとめ用のチケット）」「決定 5（保持）」「対応の記録が無いリリース」）→ 最小の実装 → 整理

### Task 16: 要求仕様書の「元の Issue」を管理先の URL と突き合わせる

- **対象ファイル:** `plugins/ndf/src/ndf/core/issue_docs.py`・`plugins/ndf/src/ndf/core/requirements_decide.py`・`plugins/ndf/src/ndf/core/requirements_docs.py`・`plugins/ndf/src/ndf/core/requirements_history.py`・`plugins/ndf/src/ndf/domains/records/requirements_cmd.py`・`plugins/ndf/tests/core/test_tracker.py`
- **変更内容:** 詳細設計書の「要求仕様書の読み取り」のとおり
- **満たす受け入れ条件:** 5418:1・5418:13
- **進め方:** 失敗するテスト（`redmine` の「元の Issue」の行のチケットの URL を読み、GitHub の URL として読まない）→ 最小の実装 → 整理

### Task 17: Pull Request とコミットの参照を `redmine#<番号>` で書く

- **対象ファイル:** `plugins/ndf/src/ndf/core/run_trailer_decide.py`・`plugins/ndf/src/ndf/core/worker.py`・`plugins/ndf/src/ndf/domains/release/acceptance_record.py`・`plugins/ndf/contracts/worker/kinds.json`・`plugins/ndf/contracts/templates/pr.json`・`plugins/ndf/tests/core/test_tracker.py`
- **変更内容:** 詳細設計書の「Pull Request とコミットの参照」のとおり
- **満たす受け入れ条件:** 5418:13
- **進め方:** 失敗するテスト（組み立てた本文に closing keywords の一致が無く、参照の読み手が同じ形を読み戻す）→ 最小の実装 → 整理

### Task 18: 作業ブランチの判定と作業場所の用意の検査

- **対象ファイル:** `plugins/ndf/src/ndf/progress/units_guard.py`・`plugins/ndf/src/ndf/progress/units_cli.py`・`plugins/ndf/src/ndf/domains/worktree/merged_decide.py`・`plugins/ndf/src/ndf/domains/worktree/cleanup.py`・`plugins/ndf/src/ndf/domains/release/process_pulls.py`・`plugins/ndf/src/ndf/progress/gate/finishing.py`・`plugins/ndf/tests/core/test_tracker.py`
- **変更内容:** 詳細設計書の「作業ブランチの判定と作業場所の用意の検査」のとおり
- **満たす受け入れ条件:** 5418:7
- **進め方:** 失敗するテスト（設計書のテスト設計の「7」と「決定 9」）→ 最小の実装 → 整理

### Task 19: GitHub の Issue の一覧を読まない

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/idle.py`・`plugins/ndf/src/ndf/progress/plan/report.py`・`plugins/ndf/src/ndf/core/refs/__init__.py`・`plugins/ndf/tests/core/test_tracker.py`
- **変更内容:** 詳細設計書の「GitHub の Issue の一覧を読む箇所」のとおり
- **満たす受け入れ条件:** 5418:2・5418:6
- **進め方:** 失敗するテスト（`redmine` で一覧の関数を呼ぶと落ちる偽物を置いて通す）→ 最小の実装 → 整理

### Task 20: cross-review の残した指摘を起票の文面にする

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/leftover.py`・`plugins/ndf/src/ndf/domains/crossreview/cli_report.py`・`plugins/ndf/tests/domains/crossreview/test_crossreview_report.py`
- **変更内容:** 詳細設計書の「cross-review の残した指摘」のとおり
- **満たす受け入れ条件:** 5418:5
- **進め方:** 失敗するテスト（候補が記録に文面で載り、起票は 0 件でレビューは止まらない）→ 最小の実装 → 整理。Task 2 のテストが変えずに通ることも確かめる

### Task 21: 照合して送る経路と GitHub への書き込みの hook

- **対象ファイル:** `plugins/ndf/src/ndf/progress/publish_gate.py`・`plugins/ndf/src/ndf/domains/hooks/guards/publish.py`・`plugins/ndf/contracts/hooks/guards.json`・`plugins/ndf/contracts/schemas/io/cross-review.result.schema.json`・`plugins/ndf/contracts/schemas/io/refactor.result.schema.json`・`plugins/ndf/contracts/schemas/io/release-steps.result.schema.json`・`plugins/ndf/contracts/schemas/io/document-rebuild.result.schema.json`・`plugins/ndf/src/ndf/core/plan/steps.py`・`plugins/ndf/src/ndf/core/plan/transition_decide.py`・`plugins/ndf/src/ndf/core/plan/runner.py`・`plugins/ndf/src/ndf/domains/crossreview/push.py`・`fixer.py`・`cli.py`・`plugins/ndf/src/ndf/progress/units_sync.py`・`plugins/ndf/src/ndf/progress/units_invoke.py`・`plugins/ndf/src/ndf/domains/release/assemble.py`・`cli.py`・`plugins/ndf/src/ndf/domains/crossrefactor/local_gate.py`・`final_gate.py`・`cli.py`・`plugins/ndf/src/ndf/domains/docrebuild/gate.py`・`plugins/ndf/src/ndf/domains/docrebuild/cli.py`・`plugins/ndf/src/ndf/domains/backlog/tickets_cli.py`・`plugins/ndf/tests/domains/hooks/test_publish_guard.py`・`plugins/ndf/tests/core/test_publish_check.py`・`plugins/ndf/tests/core/plan/test_publish_step.py`
- **変更内容:** 詳細設計書の「照合して送る経路」のとおり、push を `send_or_ask` に替え、hook のガードを足し、`ndf issues publish` を足す。ガード・`cmd_publish`・各経路は、`tracker.load(main).kind` を `publish.enforced` に渡す
- **満たす受け入れ条件:** 無し（設計書の「GitHub に置く前の承認」。人へ残す判断の C3 を守る仕組みで、受け入れ条件の番号を持たない）
- **進め方:** 失敗するテスト（設計書のテスト設計の「公開の承認の流用と GitHub の書き込み」の hook と公開待ちの `gate` の分。プラン経由で公開待ちに当たり、回答の引数が結果に残り、承認の後に同じ `push` を照合してから次のステップへ進む通しのテスト。4 つの CLI の公開待ちの結果が専用の結果スキーマの検査を通るテスト。文書の作り直しが公開待ちで `gate` を返し、承認の後の打ち直しがコミットを作らずに送って CI 待ちと再レビューへ戻るテスト）→ 最小の実装 → 整理

### Task 22: 既存の承認ゲートの承認を公開の承認に使う

- **対象ファイル:** `plugins/ndf/src/ndf/progress/design_record.py`・`plugins/ndf/src/ndf/progress/gate/asking.py`・`plugins/ndf/src/ndf/progress/run_view.py`・`plugins/ndf/tests/progress/test_ticket_gate.py`
- **変更内容:** 詳細設計書の「公開の承認の流用と登録」のとおり
- **満たす受け入れ条件:** 無し（Task 21 と同じ理由）
- **進め方:** 失敗するテスト（資料に公開の文と送り先が無い・資料の SHA-256 が記録に無い・回答者が `service:mvv` のときは流用しない）→ 最小の実装 → 整理

### Task 23: 契約の文書に redmine の項目を足す

- **対象ファイル:** `plugins/ndf/docs/contracts/commands.md`・`env.md`・`files.md`・`ndf-settings.md`
- **変更内容:** 詳細設計書の「設定と表」の文書の行のとおり、設定・環境変数・ファイル・コマンドの契約を書く
- **満たす受け入れ条件:** 5418:8・5418:10
- **進め方:** 文書の変更なのでテスト駆動にしない（`.md` の文言を照合するテストは書かない）。書いたコマンドは打って結果を確かめる

### Task 24: redmine の手順書を書き、各 Skill から指す

- **対象ファイル:** `plugins/ndf/skills/development-workflow/references/redmine.md` と、詳細設計書の「手順書」の表の Skill の `SKILL.md`・`references/`（単位のファイルの T24 に全部のパスがある）
- **変更内容:** 詳細設計書の「手順書」のとおり
- **満たす受け入れ条件:** 5418:5・5418:6
- **進め方:** Task 23 と同じ

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

分け方の理由:

- 見込みの差分は全体で約 8,700 行ある。1 つの課題を 1 つの単位にすると、上限の 1,000 行を大きく超える
- そのため、タスクの依存の向き（設定と共通の部品 → 工程の各操作の切り替え → 送信の経路 → 文書）で 16 の単位に分けた
- 単位は、詳細設計書の小見出し 1 つか、片方がもう片方の部品を使う小見出し 2〜3 つにまとめた。どの単位も、その小見出しの単体テストが単独で通る
- 13 の単位が目安の 400 行を超えるが、どれも上限の 1,000 行の内にある
- `render` の分け方の案（タスクごとに単位を分ける）は採らなかった。案どおりに分けると単位が 22 になる。分けた片方（例: アダプターだけ、表の読み書きだけ）は使う側が無いまま単独でレビューされ、何のための部品かを読み手が追えない
- 同じテストのファイルを触る単位どうしは直列にした。依存の理由には「同じ〜を触る」と書いた

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 準備のリファクタリング | Task 1 | 無し | 140 | 1 | 無し | 1 |  |
| 退行テストと設定の項目 | Task 2・3 | 5418:8・5418:10・5418:11 | 240 | 1 | 無し | 2 |  |
| 子のプロセスの環境 | Task 4・5 | 5418:8 | 460 | 2 | 準備のリファクタリング（同じ progress/run.py を触り、移した後の起動に環境を渡す）、退行テストと設定の項目（共通の関数が環境変数の表の child の列を読む） | 3 |  |
| Redmine の読み取りとチケット記録 | Task 6・7 | 5418:3・5418:8・5418:9・5418:12 | 560 | 2 | 退行テストと設定の項目（読み取りの時間の上限と保存先の表を読む。同じ test_tracker.py も触る） | 4 |  |
| 管理先の部品 | Task 8 | 5418:1・5418:7・5418:9・5418:11・5418:13 | 480 | 3 | Redmine の読み取りとチケット記録（管理先の部品がアダプターと本文の保存先を使う） | 5 |  |
| 公開の照合 | Task 9 | 5418:3 | 850 | 3 | Redmine の読み取りとチケット記録（公開の台帳が保存先の権限の検査（check_private）と保存先の表を使う） | 6 |  |
| 質問と回答 | Task 10 | 5418:4・5418:5 | 420 | 4 | 公開の照合（質問の記録が公開の台帳を読む）、管理先の部品（質問が管理先の種類を読む）、子のプロセスの環境（同じ progress/gate/entry.py と progress/plan/cli.py を触る） | 7 |  |
| 工程の差し込みとコピー | Task 11 | 5418:1・5418:13 | 700 | 4 | 管理先の部品（差し込みが管理先の部品で題を読む）、子のプロセスの環境（同じ progress/run.py と progress/invoke.py を触る）、公開の照合（Redmine を読む前に publish_ledger.ensure で公開の台帳を作る） | 8 |  |
| ndf issues の読み取りと起票 | Task 12 | 5418:1・5418:5・5418:6・5418:7 | 650 | 5 | 質問と回答（起票の文面が質問を作って gate で止まる）、工程の差し込みとコピー（show が試行の中のコピーを読む） | 10 |  |
| 工程の記録と受け入れ条件の確認 | Task 13・14 | 5418:2・5418:3・5418:13 | 580 | 5 | 工程の差し込みとコピー（同じ test_tracker_redmine.py を触る）、要求仕様書と参照の形（同じ domains/release/acceptance_record.py を触る（read_map_of を足す）） | 11 |  |
| 完了の判定 | Task 15 | 5418:2・5418:4 | 750 | 6 | ndf issues の読み取りと起票（同じ tickets_cli.py にサブコマンドを足す）、工程の記録と受け入れ条件の確認（完了の判定が確認の表をチケット記録から読む）、要求仕様書と参照の形（同じ domains/release/acceptance_record.py を触る（参照の読み方の後に、対応の記録の確認の表の読み方を替える）） | 13 |  |
| 要求仕様書と参照の形 | Task 16・17 | 5418:1・5418:13 | 420 | 4 | 管理先の部品（参照の形と URL を管理先の部品から作る。同じ test_tracker.py も触る）、子のプロセスの環境（同じ domains/records/requirements_cmd.py を触る） | 9 |  |
| 作業ブランチと GitHub の一覧と残した指摘 | Task 18・19・20 | 5418:2・5418:5・5418:6・5418:7 | 570 | 5 | 要求仕様書と参照の形（同じ test_tracker.py を触る）、退行テストと設定の項目（同じ test_crossreview_report.py を触る） | 12 |  |
| 照合して送る経路 | Task 21 | 無し | 750 | 7 | 質問と回答（承認が要るときに質問を作る）、ndf issues の読み取りと起票（同じ tickets_cli.py に publish を足す）、完了の判定（同じ tickets_cli.py のサブコマンドの登録を触る）、工程の差し込みとコピー（同じ progress/units_invoke.py を触る）、子のプロセスの環境（同じ core/plan/steps.py を触る）、公開の照合（照合付きの送信を呼ぶ。同じ test_publish_check.py も触る） | 14 |  |
| 公開の承認の流用と登録 | Task 22 | 無し | 300 | 8 | 照合して送る経路（公開待ちの gate の後の再開に承認の流用を足す。同じ test_ticket_gate.py も触る） | 15 |  |
| 契約の文書と手順書 | Task 23・24 | 5418:5・5418:6・5418:8・5418:10 | 850 | 9 | 完了の判定（文書が完了の判定のコマンドの契約を書く）、作業ブランチと GitHub の一覧と残した指摘（文書がブランチ名と棚卸しの扱いを書く）、公開の承認の流用と登録（文書が公開の承認の手順を書く）、要求仕様書と参照の形（文書が参照の形を書く） | 16 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 準備のリファクタリング、退行テストと設定の項目 | 準備のリファクタリング: 退行テストと設定の項目、Redmine の読み取りとチケット記録、管理先の部品、公開の照合<br>退行テストと設定の項目: 準備のリファクタリング | 無し |
| 2 | 子のプロセスの環境、Redmine の読み取りとチケット記録 | 子のプロセスの環境: Redmine の読み取りとチケット記録、管理先の部品、公開の照合<br>Redmine の読み取りとチケット記録: 準備のリファクタリング、子のプロセスの環境 | 準備のリファクタリング → 子のプロセスの環境: 同じ progress/run.py を触り、移した後の起動に環境を渡す<br>退行テストと設定の項目 → 子のプロセスの環境: 共通の関数が環境変数の表の child の列を読む<br>退行テストと設定の項目 → Redmine の読み取りとチケット記録: 読み取りの時間の上限と保存先の表を読む。同じ test_tracker.py も触る |
| 3 | 管理先の部品、公開の照合 | 管理先の部品: 準備のリファクタリング、子のプロセスの環境、公開の照合<br>公開の照合: 準備のリファクタリング、子のプロセスの環境、管理先の部品、要求仕様書と参照の形、作業ブランチと GitHub の一覧と残した指摘 | Redmine の読み取りとチケット記録 → 管理先の部品: 管理先の部品がアダプターと本文の保存先を使う<br>Redmine の読み取りとチケット記録 → 公開の照合: 公開の台帳が保存先の権限の検査（check_private）と保存先の表を使う |
| 4 | 質問と回答、工程の差し込みとコピー、要求仕様書と参照の形 | 質問と回答: 工程の差し込みとコピー、工程の記録と受け入れ条件の確認、要求仕様書と参照の形、作業ブランチと GitHub の一覧と残した指摘<br>工程の差し込みとコピー: 質問と回答、要求仕様書と参照の形、作業ブランチと GitHub の一覧と残した指摘<br>要求仕様書と参照の形: 公開の照合、質問と回答、工程の差し込みとコピー、ndf issues の読み取りと起票 | 公開の照合 → 質問と回答: 質問の記録が公開の台帳を読む<br>管理先の部品 → 質問と回答: 質問が管理先の種類を読む<br>子のプロセスの環境 → 質問と回答: 同じ progress/gate/entry.py と progress/plan/cli.py を触る<br>管理先の部品 → 工程の差し込みとコピー: 差し込みが管理先の部品で題を読む<br>子のプロセスの環境 → 工程の差し込みとコピー: 同じ progress/run.py と progress/invoke.py を触る<br>公開の照合 → 工程の差し込みとコピー: Redmine を読む前に publish_ledger.ensure で公開の台帳を作る<br>管理先の部品 → 要求仕様書と参照の形: 参照の形と URL を管理先の部品から作る。同じ test_tracker.py も触る<br>子のプロセスの環境 → 要求仕様書と参照の形: 同じ domains/records/requirements_cmd.py を触る |
| 5 | ndf issues の読み取りと起票、工程の記録と受け入れ条件の確認、作業ブランチと GitHub の一覧と残した指摘 | ndf issues の読み取りと起票: 工程の記録と受け入れ条件の確認、要求仕様書と参照の形、作業ブランチと GitHub の一覧と残した指摘<br>工程の記録と受け入れ条件の確認: 質問と回答、ndf issues の読み取りと起票、作業ブランチと GitHub の一覧と残した指摘<br>作業ブランチと GitHub の一覧と残した指摘: 公開の照合、質問と回答、工程の差し込みとコピー、ndf issues の読み取りと起票、工程の記録と受け入れ条件の確認、完了の判定、照合して送る経路、公開の承認の流用と登録 | 質問と回答 → ndf issues の読み取りと起票: 起票の文面が質問を作って gate で止まる<br>工程の差し込みとコピー → ndf issues の読み取りと起票: show が試行の中のコピーを読む<br>工程の差し込みとコピー → 工程の記録と受け入れ条件の確認: 同じ test_tracker_redmine.py を触る<br>要求仕様書と参照の形 → 工程の記録と受け入れ条件の確認: 同じ domains/release/acceptance_record.py を触る（read_map_of を足す）<br>要求仕様書と参照の形 → 作業ブランチと GitHub の一覧と残した指摘: 同じ test_tracker.py を触る<br>退行テストと設定の項目 → 作業ブランチと GitHub の一覧と残した指摘: 同じ test_crossreview_report.py を触る |
| 6 | 完了の判定 | 完了の判定: 作業ブランチと GitHub の一覧と残した指摘 | ndf issues の読み取りと起票 → 完了の判定: 同じ tickets_cli.py にサブコマンドを足す<br>工程の記録と受け入れ条件の確認 → 完了の判定: 完了の判定が確認の表をチケット記録から読む<br>要求仕様書と参照の形 → 完了の判定: 同じ domains/release/acceptance_record.py を触る（参照の読み方の後に、対応の記録の確認の表の読み方を替える） |
| 7 | 照合して送る経路 | 照合して送る経路: 作業ブランチと GitHub の一覧と残した指摘 | 質問と回答 → 照合して送る経路: 承認が要るときに質問を作る<br>ndf issues の読み取りと起票 → 照合して送る経路: 同じ tickets_cli.py に publish を足す<br>完了の判定 → 照合して送る経路: 同じ tickets_cli.py のサブコマンドの登録を触る<br>工程の差し込みとコピー → 照合して送る経路: 同じ progress/units_invoke.py を触る<br>子のプロセスの環境 → 照合して送る経路: 同じ core/plan/steps.py を触る<br>公開の照合 → 照合して送る経路: 照合付きの送信を呼ぶ。同じ test_publish_check.py も触る |
| 8 | 公開の承認の流用と登録 | 公開の承認の流用と登録: 作業ブランチと GitHub の一覧と残した指摘 | 照合して送る経路 → 公開の承認の流用と登録: 公開待ちの gate の後の再開に承認の流用を足す。同じ test_ticket_gate.py も触る |
| 9 | 契約の文書と手順書 | 契約の文書と手順書: 無し | 完了の判定 → 契約の文書と手順書: 文書が完了の判定のコマンドの契約を書く<br>作業ブランチと GitHub の一覧と残した指摘 → 契約の文書と手順書: 文書がブランチ名と棚卸しの扱いを書く<br>公開の承認の流用と登録 → 契約の文書と手順書: 文書が公開の承認の手順を書く<br>要求仕様書と参照の形 → 契約の文書と手順書: 文書が参照の形を書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | `progress/run.py` の `_prepare` を `progress/stage_prepare.py` へ移す（Task 1） | `run.py` は 1,000 行で行数の安全網にちょうど達しており、Task 5・Task 11 がこのファイルに行を足す。移さないと足す行の置き場が無い。24 タスクのうち `run.py` を触るのは 3 つ（13%）だが、覆うテストは `tests/progress/test_run*.py` の 9 ファイル（`def test` で 165 件）あり、振る舞いを変えないことをテストの差分 0 件で確かめられる。ほかの安全網に近いファイル（`adapters/git.py` 1,000 行・`domains/release/assemble.py` 997 行・`progress/units_invoke.py` 990 行・`core/worker.py` 989 行・`progress/command.py` 985 行・`progress/invoke.py` 940 行）は、詳細設計書のとおり呼び出しの行だけを足すので整えない |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `domains/backlog/tickets_cli.py` のサブコマンドの登録と共通の前処理、照合付きの送信を呼ぶ 6 か所（`crossreview/push.py`・`fixer.py`・`units_sync.py`・`units_invoke.py`・`crossrefactor/local_gate.py`・`final_gate.py`・`docrebuild/gate.py`）の呼び方 | `tickets_cli.py` は 3 つの単位（読み取りと起票・完了の判定・照合して送る経路）がサブコマンドを足し、前処理（設定の読み込みと管理先の照合）が重なりやすい。送信の呼び出しは同じ形の処理が単位の中で一度に増えるため、単位をまたいで重複と呼び方のずれを見る候補にする |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 公開の照合（Task 9）と照合して送る経路（Task 21）の見込みが 750〜850 行で、単位の上限 1,000 行に近い | 実装の途中で上限を超えそうになったら、単位の中で直すのでなく、判断・台帳・送信の境で分け直すかを conductor に返す（承認の後に分け方を直すには承認を取り直す） |
| Task 5 は 51 ファイルの起動を一度に書き換え、ほかの多くの単位がその後に流れる | 構文解析のテストで起動の漏れと `build` を通さない環境の渡し方を機械で見つけ、単位を早く通す。後の単位で起動を足すときも同じテストが落ちる |
| `tickets_cli.py` を 3 つの単位が触り、直列に流れる | 依存を単位のファイルに書いて直列にし、並列のマージの衝突を避ける |

## 完了の定義

- [ ] 受け入れ条件 5418:1〜13 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 要求仕様書の「リリース後の確認の計画」の 3 つ（実在のチケットの取得・GitHub の Issue が作られない・Redmine への書き込みが 0 件）をリリース後テストで確かめ、結果を記録する
- [ ] `standard` の検証の段階（`quality-gates`）を通している
