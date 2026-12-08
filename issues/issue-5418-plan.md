# development-workflow: Redmine のチケットを、GitHub の Issue と同じ運用で読み書きできるの実装計画（#5418）

受け入れ条件のハッシュ値: #5418=e285edc34995

## 関連リンク

- 要求仕様: [issue-5418-requirements.md](./issue-5418-requirements.md)
  - 課題: https://github.com/devbasex/ai-plugins/issues/5418
  - 受け入れ条件は `5418:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である（取り消し線で変更した条件は、変更後の条件の番号を使う）
- 設計書: [issue-5418-design.md](./issue-5418-design.md)
- 詳細設計書: [issue-5418-design-detail.md](./issue-5418-design-detail.md)
  - 決定の中身: [issue-5418-design-decisions.md](./issue-5418-design-decisions.md)
- モード: `standard`（設定のスキーマと工程の始め方という公開インタフェースに触れ、新設する関数が多いため）

## 修正対象

詳細設計書の「モジュールマップ」と、設計書の「設計の結果」の触るファイルから転記する。パスは `plugins/ndf/` からの相対である。関数ごとの仕様は詳細設計書の各節にある。

| ファイル | 変える中身 |
| --- | --- |
| `src/ndf/core/tracker.py`（新設） | 管理先の種類と Redmine の設定を読み、参照の書き方・作業の全体のブランチを判定する（`kind_of`・`redmine_config`・`parse_ref`・`is_work_branch`・`work_branch_name` ほか） |
| `src/ndf/adapters/redmine.py`（新設）・`src/ndf/adapters/http.py` | REST API の呼び出しと応答の変換・キーの保持。`request_json` に制御文字を許す読み取りの指定 `strict_json` を足す |
| `src/ndf/domains/tickets/`（新設。`__init__.py`・`outbox.py`・`approval.py`・`read.py`・`send.py`・`publish.py`・`cli.py`） | 送信待ち・承認・読み取りの窓口・送る処理・GitHub へ出す前の承認・`ndf tickets` のサブコマンド |
| `src/ndf/core/issue_body.py` | `RedmineBodies`・記録の注記の目印（`encode_block`・`decode_block`）・`body_store` |
| `src/ndf/adapters/launch_records.py`・`src/ndf/domains/hooks/guards/launch_answer.py`・`src/ndf/domains/hooks/guards/tickets_config.py`（新設） | tickets の質問への回答の記録と、設定の変更の観測 |
| `src/ndf/cli.py`・`src/ndf/adapters/run_log.py`・`src/ndf/domains/relay/session_env.py`・`hub.py`・`wrapper_launch.py` | 起動の直後に API キーを取り出し、伏せ字にし、子の環境から外す |
| `src/ndf/progress/plan/__init__.py`・`progress/plan/cli.py` | リクエストの種類 `tickets_pending` と回答 `sent`・`not_sent` |
| `src/ndf/progress/command.py`・`run.py`・`records.py`・`issue_values.py`・`invoke.py`・`units_criteria.py`・`progress/plan/idle.py`・`progress/plan/report.py`・`src/ndf/core/refs/__init__.py` | チケットを指す書き方を受け、管理先の部品を通して読み書きする |
| `src/ndf/domains/loop/`・`domains/records/`・`domains/release/`（`acceptance_*`・`record_read.py`）・`domains/materials/cli.py` | 判定の規則は変えず、入力の読み取りと書き込みを管理先の部品に替える。`cleanup_stage.cleanup_tickets` を新設する |
| `src/ndf/domains/crossreview/leftover.py`・`cli.py`・`cli_report.py` | 起票先の Redmine の実装 `RedmineFiling` |
| `src/ndf/domains/backlog/issues_redmine.py`（新設）・`cli.py`・`actions.py`・`reparent.py`・`settle.py`・`tables.py` | 棚卸しの読み書きを Redmine の語で行い、対応先の無い操作の理由を報告に出す |
| `src/ndf/progress/model.py`・`units_guard.py`・`domains/worktree/`（`create.py`・`cli.py`・`merged_decide.py`・`cleanup.py`）・`domains/release/process_pulls.py` | `sprint/` との直接の比較をやめて `is_work_branch` に聞く。`worktree create --ticket --summary` |
| `src/ndf/core/issue_docs.py`・`requirements_decide.py`・`run_trailer_decide.py`・`worker.py` | `redmine#<番号>` を書いて読み、`#<番号>` だけの参照を止める |
| `src/ndf/domains/hooks/guards/tickets_publish.py`（新設）・`domains/crossreview/push.py`・`domains/crossrefactor/local_gate.py`・`final_gate.py`・`domains/docrebuild/gate.py`・`domains/release/assemble.py`・`src/ndf/adapters/git.py` | push・PR の作成と更新・PR のコメントの前に、C5 の承認を公開先と内容の組で照らす。読み替えの設定を公開の操作ごとに 1 回だけ読む（`Git.rewrite_rules`） |
| `contracts/` の設定・表・スキーマ（`project.schema.json` 2 つ・`env.json`・`entrypoints.json`・`ndf-files.json`・`hooks/guards.json`・`tickets.*.schema.json`・`progress.args`・`worktree.args`・`lanes.args`・`limits/redmine.request.json`・`data/ndf-common-principles.md`）・`docs/contracts/commands.md` | 詳細設計書の「設定と表・手順書」の表のとおり |
| `skills/development-workflow/references/redmine.md`（新設）と各 Skill、`docs/glossary*`（リポジトリの根） | `redmine` の手順の参照 1 本と各 Skill からの 1 行、用語 |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない。数えるコマンドは次のとおりである。

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'
```

## タスク分解

分け方と順番の理由: 種類は機能追加なので、最初に今の振る舞い（`issues.primary` が未設定・`github`・`markdown` のとき）を縛る退行テストを置く。後のタスクは詳細設計書の依存の向き（管理先の判定 → Redmine のアダプター → 送信待ち → 承認 → 送る処理 → コマンド → 工程の各所）の順に積む。書き込みは送信待ちに積み、承認を確かめる 1 つの処理だけが送る（決定 3）ので、工程の各所（記録・クローズ・起票・棚卸し）は送る処理とコマンドができた後に切り替える。工程の各所は互いに触るファイルが重ならないので、共通の部品ができた後は並べて作れる。最後に、要求から棚卸しまでを通すテストで、GitHub の Issue を 1 件も読み書きしないことを確かめる。どのタスクも、終えた時点で今あるテストがすべて通る。

### Task 1: 今の振る舞いを縛る退行テストを足す

- **対象ファイル:**
  - `plugins/ndf/tests/domains/crossreview/test_crossreview_report.py`
  - `plugins/ndf/tests/core/test_issue_body.py`
- **変更内容:** cross-review の起票の判定と Issue の本文の読み書きを縛るテストを足す。`issues.primary` が未設定・`github`・`markdown` のとき、どちらも今と同じ GitHub の呼び出しになることを縛る。どちらのファイルも転記元の表に無いが、受け入れ条件 23・24 の退行を、今の振る舞いを持つ既存のテストの隣で縛るために足す
- **満たす受け入れ条件:** 5418:23・5418:24
- **進め方:** 今のコードで通るテストを書く（退行テストなので最初から通る）。後のタスクで管理先の分岐を入れても通り続けることを確かめる

### Task 2: 管理先の判定と設定のスキーマを作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/core/tracker.py`
  - `plugins/ndf/tests/core/test_tracker.py`
  - `plugins/ndf/contracts/schemas/ndf-settings/project.schema.json`
  - `plugins/ndf/skills/development-workflow/schemas/project.schema.json`
  - `plugins/ndf/contracts/domains/env.json`
- **変更内容:** 詳細設計書の「Issue の管理先（`core/tracker.py`）」の関数を新設する。設定のスキーマに `issues.redmine`（`url`・`project`・`statuses`・`approval`・`branch_prefix`）を足す。`env.json` には `REDMINE_API_KEY`（`secret: true`）を足す
- **満たす受け入れ条件:** 5418:3・5418:24
- **進め方:** 失敗するテスト（設定の欠けの理由・`markdown` を GitHub と同じに扱う・チケットを指す URL の比較・`is_work_branch` の履歴）→ 通す最小の実装 → 整理

### Task 3: Redmine のアダプターを作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/adapters/http.py`
  - `plugins/ndf/src/ndf/adapters/redmine.py`
  - `plugins/ndf/tests/adapters/test_redmine.py`
  - `plugins/ndf/contracts/limits/redmine.request.json`
- **変更内容:** 詳細設計書の「Redmine のアダプター」の節のとおり。`request_json` に `strict_json` を足し、`Client` の読み書きと、401・403・404・422・無応答を原因の分かる `RedmineError` にする変換を作る
- **満たす受け入れ条件:** 5418:1・5418:3・5418:25
- **進め方:** 失敗するテスト（HTTP を差し替え、制御文字を含む応答・状態ごとの停止理由）→ 実装 → 整理

### Task 4: 送信待ちと記録の注記を作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/tickets/__init__.py`
  - `plugins/ndf/src/ndf/domains/tickets/outbox.py`
  - `plugins/ndf/src/ndf/core/issue_body.py`
  - `plugins/ndf/tests/domains/tickets/test_outbox.py`
  - `plugins/ndf/tests/core/test_issue_body.py`
  - `plugins/ndf/contracts/domains/ndf-files.json`
- **変更内容:** 詳細設計書の「送信待ちと送る処理」の `outbox.py` と「本文の保存先（`core/issue_body.py`）」の節のとおり。識別子・世代・置き換え済み・排他（`outbox.lock`・宛先ごとのロック）を作り、`ndf-files.json` に `tickets-root` を足す
- **満たす受け入れ条件:** 5418:4・5418:12
- **進め方:** 失敗するテスト（世代と置き換え・目印の境界・CRLF・同じ内容の打ち直しで行が増えない・状態ディレクトリが worktree の中なら何も作らない）→ 実装 → 整理。ロックは同じプロセスの中で取って確かめ、本物の時間を待たない

### Task 5: 承認と設定の変更の観測を作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/tickets/approval.py`
  - `plugins/ndf/src/ndf/adapters/launch_records.py`
  - `plugins/ndf/src/ndf/domains/hooks/guards/launch_answer.py`
  - `plugins/ndf/src/ndf/domains/hooks/guards/tickets_config.py`
  - `plugins/ndf/contracts/hooks/guards.json`
  - `plugins/ndf/tests/domains/tickets/test_approval.py`
- **変更内容:** 詳細設計書の `approval.py`・「回答の記録」の節のとおり。接続の承認・質問（区分 `ndf-ask:redline:C8`）・署名と照合・取り消し・設定で許可の範囲を作り、全ツールに掛かる hook `tickets-config` を足す
- **満たす受け入れ条件:** 5418:14・5418:16・5418:17
- **進め方:** 失敗するテスト（未設定は都度承認・設定を戻しても承認が戻らない・写した行と削った行は承認にならない・範囲の外は問う）→ 実装 → 整理

### Task 6: 送る処理とレーンへの知らせを作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/tickets/send.py`
  - `plugins/ndf/src/ndf/domains/tickets/read.py`
  - `plugins/ndf/src/ndf/progress/plan/__init__.py`
  - `plugins/ndf/src/ndf/progress/plan/cli.py`
  - `plugins/ndf/contracts/schemas/io/lanes.args.schema.json`
  - `plugins/ndf/tests/domains/tickets/test_send.py`
- **変更内容:** 詳細設計書の `send.py`・`read.py` と「計画のレーンへの知らせ」の節のとおり。承認を確かめた書き込みだけを送り、読み直して状態を足す。結果の分からない送信（5xx・番号の無い成功の応答・読み直しの失敗を含む）を保留にする。読み取りの窓口（`ensure_copies`・`ticket_list`・`search_all`・`version_list`）と、承認の行を結び付けた `Client` を作る `client_for` を作り、起票と棚卸しがこの窓口と `send_inner` だけで Redmine を読み書きできるようにする。リクエストの種類 `tickets_pending` と回答 `sent`・`not_sent` を足す。HTTP の差し替えには、`on_start`・`on_send` を呼ぶ trace を出す `TracingTransport` を使う
- **満たす受け入れ条件:** 5418:11・5418:12・5418:13・5418:15
- **進め方:** 失敗するテスト → 実装 → 整理。失敗するテストで確かめるのは次のとおりである
  - 承認の無い書き込みの HTTP が 0 件
  - 204 で状態が変わらない応答は失敗
  - 応答を失った起票のやり直しで 1 件のまま
  - 422 で値を作らない
  - 前提の変化で保留
  - `on_start` が止めたとき、差し替えの応答を返す関数が 1 回も呼ばれない
  - 結果の分からない状態の変更は、履歴で反映か未反映を示せなければ保留

### Task 7: `ndf tickets` のコマンドを作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/tickets/cli.py`
  - `plugins/ndf/contracts/schemas/io/tickets.args.schema.json`
  - `plugins/ndf/contracts/schemas/io/tickets.result.schema.json`
  - `plugins/ndf/contracts/domains/entrypoints.json`
  - `plugins/ndf/docs/contracts/commands.md`
  - `plugins/ndf/tests/domains/tickets/test_cli.py`
- **変更内容:** `connect`・`revoke`・`show`・`search`・`add`・`pending`・`edit`・`sync` のサブコマンドと、引数と結果の形を作る。`--field` の許可の表を置く
- **満たす受け入れ条件:** 5418:14・5418:15
- **進め方:** 失敗するテスト（`sync --request` が質問を返す・人へ問えない実行は書かずに内容が残る・表に無い `--field` を断る）→ 実装 → 整理

### Task 8: API キーを保持し、子のプロセスへ渡さない

- **対象ファイル:**
  - `plugins/ndf/src/ndf/cli.py`
  - `plugins/ndf/src/ndf/adapters/run_log.py`
  - `plugins/ndf/src/ndf/domains/relay/session_env.py`
  - `plugins/ndf/src/ndf/domains/relay/hub.py`
  - `plugins/ndf/src/ndf/domains/relay/wrapper_launch.py`
  - `plugins/ndf/tests/domains/relay/test_relay_env_key.py`
- **変更内容:** 詳細設計書の「API キーの保持」の節のとおり。起動の直後にキーを取り出して伏せ字の対象に足し、設定の変更を観測する。spawn の環境ではキーを空文字にする。テストのファイルは転記元の表に無いが、子の環境の既存のテストの隣で目立つ値のキーを検索するために足す
- **満たす受け入れ条件:** 5418:22
- **進め方:** 失敗するテスト（目立つ値のキーが出力・書いたファイル・子の環境と引数に現れない）→ 実装 → 整理

### Task 9: 工程の読み書きを管理先の部品に替える

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/command.py`
  - `plugins/ndf/src/ndf/progress/run.py`
  - `plugins/ndf/src/ndf/progress/records.py`
  - `plugins/ndf/src/ndf/progress/issue_values.py`
  - `plugins/ndf/src/ndf/progress/invoke.py`
  - `plugins/ndf/src/ndf/progress/units_criteria.py`
  - `plugins/ndf/src/ndf/progress/plan/idle.py`
  - `plugins/ndf/src/ndf/progress/plan/report.py`
  - `plugins/ndf/src/ndf/core/refs/__init__.py`
  - `plugins/ndf/contracts/schemas/io/progress.args.schema.json`
  - `plugins/ndf/tests/progress/test_run.py`
- **変更内容:** 詳細設計書の「工程の記録と差し込み」の節のとおり。`GitHubBodies()` を直に作る箇所を `body_store(main)` に、番号の引数の読み取りを `parse_ref` に置き換える。`units_criteria.py` の 2 か所の `GitHubBodies(...).read_many` も `body_store(...).read_many` にする。要求の工程を始めるとき・子を起動する前・受け入れ条件を読む前に `read.ensure_copies` でコピーを用意する。`progress next` は承認の要る送信待ちがあれば `ndf tickets sync` を次の手にする。テストのファイルは転記元の表に無いが、次の手の決定を今のテストの隣で縛るために足す
- **満たす受け入れ条件:** 5418:1・5418:4
- **進め方:** 失敗するテスト（チケットを指して始めると題と本文が入力になる・工程に入るたびに記録の注記が積まれる）→ 実装 → 整理

### Task 10: 受け入れ条件の確認・完了・クローズを管理先の部品に替える

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/loop/acceptance.py`
  - `plugins/ndf/src/ndf/domains/loop/acceptance_release.py`
  - `plugins/ndf/src/ndf/domains/records/cli.py`
  - `plugins/ndf/src/ndf/domains/records/close_release.py`
  - `plugins/ndf/src/ndf/domains/records/cleanup_stage.py`
  - `plugins/ndf/src/ndf/domains/release/acceptance_prune.py`
  - `plugins/ndf/src/ndf/domains/release/acceptance_record.py`
  - `plugins/ndf/src/ndf/domains/release/record_read.py`
  - `plugins/ndf/src/ndf/domains/materials/cli.py`
  - `plugins/ndf/tests/domains/records/test_close_release.py`
- **変更内容:** 詳細設計書の「受け入れ条件・完了・クローズ」の節のとおり。判定の規則は変えず、読み取りと書き込みだけを替える。`acceptance.py` の `GitHubBodies(...).read_many` は `body_store(...).read_many` にし、判定の前に `read.ensure_copies` を呼ぶ。まとめ用のチケットを閉じた後にだけ元を閉じる。テストのファイルは転記元の表に無いが、クローズの順序を今のテストの隣で縛るために足す
- **満たす受け入れ条件:** 5418:5・5418:6・5418:9
- **進め方:** 失敗するテスト（閉じてよい判定で完了の状態が積まれ、閉じない判定では積まれない・まとめ用の 1 行目に元の一覧）→ 実装 → 整理

### Task 11: cross-review と範囲外の起票を Redmine にする

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/crossreview/leftover.py`
  - `plugins/ndf/src/ndf/domains/crossreview/cli.py`
  - `plugins/ndf/src/ndf/domains/crossreview/cli_report.py`
  - `plugins/ndf/tests/domains/crossreview/test_crossreview_leftover_issues.py`
- **変更内容:** 詳細設計書の「起票」の節のとおり。`RedmineFiling` を新設し、`primary_of` が `redmine` を受ける。読み取りは `read.search_all`・`ticket_list`、送信は `send.send_inner` だけを使う。反映済みでない起票は `TicketPending` で返し、PR のコメントへ書き戻すのは `redmine#<番号>` と公開できる理由だけにする。`post`・`edit` の前に `publish_check` を呼ぶ。テストのファイルは転記元の表に無いが、起票の既存のテストの隣で 2 回目の実行で増えないことを縛るために足す
- **満たす受け入れ条件:** 5418:7・5418:8
- **進め方:** 失敗するテスト（重複が無ければ 1 件・あれば由来の注記・2 回目で増えない・失敗の理由が記録に残る・送信待ちの間は記録に URL が無く、反映済みの後の実行で `redmine#<番号>` になる）→ 実装 → 整理

### Task 12: 棚卸しを Redmine にする

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/backlog/issues_redmine.py`
  - `plugins/ndf/src/ndf/domains/backlog/cli.py`
  - `plugins/ndf/src/ndf/domains/backlog/actions.py`
  - `plugins/ndf/src/ndf/domains/backlog/reparent.py`
  - `plugins/ndf/src/ndf/domains/backlog/settle.py`
  - `plugins/ndf/src/ndf/domains/backlog/tables.py`
  - `plugins/ndf/tests/domains/backlog/test_issues_redmine.py`
- **変更内容:** 詳細設計書の「棚卸し」の節のとおり。開いているチケットを全ページ読み、本文の訂正は訂正の案の注記にし、対応先の無い操作の理由を報告に出す。読み取りは `read.ticket_list`・`version_list`、送信は `send.send_inner` だけを使う。対象バージョンは ID と所有するプロジェクトで持ち、名前を 1 つに決められなければ積まない
- **満たす受け入れ条件:** 5418:10
- **進め方:** 失敗するテスト（1 回の応答の上限を超える件数を全件読む・本文を送らない・行わなかった操作が報告に出る）→ 実装 → 整理

### Task 13: 作業の全体のブランチを設定の接頭辞で作り、`sprint/` と同じに扱う

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/worktree/create.py`
  - `plugins/ndf/src/ndf/domains/worktree/cli.py`
  - `plugins/ndf/contracts/schemas/io/worktree.args.schema.json`
  - `plugins/ndf/src/ndf/progress/model.py`
  - `plugins/ndf/src/ndf/progress/units_guard.py`
  - `plugins/ndf/src/ndf/domains/worktree/merged_decide.py`
  - `plugins/ndf/src/ndf/domains/worktree/cleanup.py`
  - `plugins/ndf/src/ndf/domains/release/process_pulls.py`
  - `plugins/ndf/tests/domains/worktree/test_worktree_cli.py`
- **変更内容:** 詳細設計書の「ブランチの判定と作業場所の用意」の節のとおり。`worktree create --ticket --summary` を足し、`startswith(sprint)` の箇所を `is_work_branch` に置き換える。テストのファイルは転記元の表に無いが、作業場所の用意の既存のテストの隣で名前の形を縛るために足す
- **満たす受け入れ条件:** 5418:19・5418:20
- **進め方:** 失敗するテスト（`<branch_prefix><番号>-<要約>` になる・旧接頭辞の PR も工程の PR と判定される）→ 実装 → 整理

### Task 14: GitHub に書く参照を `redmine#<番号>` にする

- **対象ファイル:**
  - `plugins/ndf/src/ndf/core/issue_docs.py`
  - `plugins/ndf/src/ndf/core/requirements_decide.py`
  - `plugins/ndf/src/ndf/core/run_trailer_decide.py`
  - `plugins/ndf/src/ndf/core/worker.py`
  - `plugins/ndf/tests/core/test_issue_docs.py`
  - `plugins/ndf/src/ndf/domains/tickets/publish.py`
  - `plugins/ndf/src/ndf/domains/tickets/cli.py`
  - `plugins/ndf/src/ndf/domains/hooks/guards/tickets_publish.py`
  - `plugins/ndf/contracts/hooks/guards.json`
  - `plugins/ndf/src/ndf/domains/crossreview/push.py`
  - `plugins/ndf/src/ndf/domains/crossrefactor/local_gate.py`
  - `plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py`
  - `plugins/ndf/src/ndf/domains/docrebuild/gate.py`
  - `plugins/ndf/src/ndf/domains/release/assemble.py`
  - `plugins/ndf/src/ndf/adapters/git.py`
  - `plugins/ndf/tests/domains/tickets/test_publish.py`
- **変更内容:** 詳細設計書の「GitHub に書く参照」の節のとおり。`ticket_ref_hits` を新設し、`#<番号>` だけの参照と closing keywords の形を止める。C5 の承認を、次の 3 つに分けて作る
  - 承認の取り方: 止めた公開を `hold_publish` で公開の待ちとして保存し、`publish.py` の `publish_question`・`publish_request` と `ndf tickets publish --question|--request` で承認を取る。回答は `launch-answer` の hook が記録したものだけを読み、待ちのハッシュと承認のハッシュを `publish.jsonl` の承認の行に署名つきで残す。見送りは見送りの行として残す
  - 照合: `publish_check`。公開先は、公開する処理が実際に使う宛先（push するリモートのすべての push URL と送り先の ref・`gh` の対象のリポジトリ）から求める。送り先の ref 名は差分が空でも照らす。読み替えの設定とリモートの名前は公開の操作ごとに 1 回だけ読む（`adapters/git.py` に `Git.rewrite_rules` を足す）
  - 止める呼び出し元: シェルツールの `git push`・`gh pr create`・`gh pr edit`・`gh pr comment` を止める hook `tickets-publish`（`PreToolUse` だけ。シェルツールの結果からは試行か実際の公開かを確かめられないので、`PostToolUse` には登録せず、照合を通った後も待ちを消さない。残った待ちは作業の後片付けで消す）と、NDF 自身が push する 5 つのファイルの push の直前
  - 再開: キーを持たないプロセスが止めた公開は、キーを持つ会話の `ndf tickets publish --run` が署名を確かめて出す。`--run` は待ちごとのロックの中で進め、照らすハッシュは待ちの出どころで決める（詳細設計書の「`--run` が照らすハッシュ」の表）
  - テストのファイルのうち `test_issue_docs.py` は転記元の表に無いが、参照の読み書きの既存のテストの隣で縛るために足す
- **満たす受け入れ条件:** 5418:21
- **進め方:** 失敗するテスト（題だけに `#<番号>` がある PR の作成と更新も止まる・承認の前の push と PR のコメントが止まる・リポジトリ A 向けの承認でリポジトリ B への push が止まる・push URL を 2 つ持つリモートで 1 つ目だけの承認では止まる・差分の無い新しいブランチの名前の要約で止まる・回答の後に承認の行が足され、打ち直した push が通る・キーの無いプロセスの push は `--run` で出る・`--run` を公開中で止めて打ち直してもコメントが 1 件・同じ待ちの `--run` を 2 つ同時に打ってもコメントが 1 件・目印の見つからない新規のコメントは `--repost` が無ければ投稿しない・承認を待つ間に GitHub で編集された PR を上書きしない・`push.followTags` が真でもタグを送らない・認証情報を含む URL では待ちを作らない・Redmine から得た部分を含む強制 push と削除は承認があっても止まり、待ちを作らずに端末で打つ案内を出す・`remote.<name>.push` の `+`（強制）と `:<ref>`（削除）を、refspec を省いた push で書き換えとして扱う（1 つのパラメータ化したテスト。`--all`・`--tags` だけ・`tag <名前>` だけでは設定を使わない）・見送りで待ちが消え、同じ公開を古い承認で通さない・別のブランチの新規の PR の待ちで古い待ちが消えない・`PreToolUse` で通った push が失敗すると待ちが残る・`git push --dry-run` の後も待ちが残る・送り先の無い refspec が `remote.<name>.push` の `+` を引き継ぐと書き換えとして扱う・`--force-if-includes` だけの push は書き換えとして扱わない・更新か編集の待ちが残る間は、同じ題と本文の編集コマンドの打ち直しを止めて `--run` を案内し、本文の違う新しい編集は新しい待ちとして古い待ちを置き換える・承認を待つ間に共同作業者が編集した更新の待ちは、初回の `--run` が「公開中」を足さずに消し、今の本文に合わせた編集を打ち直すと新しい待ちになり、質問の承認の後の `--run` で出る・「公開中」の後に書き込まずに止まった更新の打ち直しは、編集の履歴で未着手と確かめて「未着手」の行を足す・上書きの確認が済んでいない待ちは置き換えない・`--no-follow-tags` の後ろに `--follow-tags` がある push はタグを足すものとして扱う・待ちの組を削除の形に書き換えると `--run` が断る・`--run` の型の検査で git の起動が 1 回・`submodule.recurse` が真の push をサブモジュールの公開として止める・`push.default=upstream` の送り先の無い push は試行に回す・`*` を含む refspec は試行に回す・同じ対象の待ちがある間は題か本文を変えた編集も止めて新しい待ちにする・「公開中」の行が残る待ちは `--question` も置き換えも消さない・競合の出力に秘密があれば項目の名前だけを出す・送り先に別名の ref があれば push を止め、`--run` の push の出力の更新先が承認した ref と違えば公開済みにしない・`push.default` だけを設定したリポジトリの通常の push が止まらない・書き換えの push と題と本文以外を混ぜた `gh pr edit` では待ちを作らない・混ぜた `gh pr edit` の停止理由に分けた 2 つのコマンドが入る・共同作業者が題だけを変えた PR の更新で上書きを報告し、変更前の題を出す・書き込みの後に元の本文へ戻された更新の打ち直しで再び書かない・履歴を `read_at` まで辿れない更新の打ち直しは書かずに待ちを残す・後片付けで結果不明と上書きの確認の前の待ちが残る・打ち直しで読んだ履歴が区間を覆えば上書きの確かめで読み直さない）→ 実装 → 整理

### Task 15: 手順書・共通原則・用語を書く

- **対象ファイル:**
  - `plugins/ndf/skills/development-workflow/references/redmine.md`
  - `plugins/ndf/skills/development-workflow/SKILL.md`
  - `plugins/ndf/skills/out-of-scope/SKILL.md`
  - `plugins/ndf/skills/requirements-design/SKILL.md`
  - `plugins/ndf/skills/backlog-refinement/SKILL.md`
  - `plugins/ndf/skills/progress-tracking/SKILL.md`
  - `plugins/ndf/skills/retrospective/SKILL.md`
  - `plugins/ndf/skills/worktree/SKILL.md`
  - `plugins/ndf/contracts/data/ndf-common-principles.md`
  - `docs/glossary/glossary.json`
  - `docs/glossary.md`
  - `docs/glossary/ndf-workflow.md`
- **変更内容:** `redmine` の手順の参照 1 本と各 Skill からの 1 行を書き、共通原則に C8 の承認の取り方の 1 文（決定 6）を足し、用語を足す。承認ゲートの定義は変えない
- **満たす受け入れ条件:** 5418:18
- **進め方:** 文書なのでテスト駆動にしない。書いたコマンドは打って結果を確かめ、承認ゲートの定義が 2 つのままであることを既存の検査で確かめる

### Task 16: 要求から棚卸しまでを通して確かめる

- **対象ファイル:** `plugins/ndf/tests/domains/tickets/test_workflow.py`
- **変更内容:** Redmine の応答を差し替え、要求・記録・完了・クローズ・起票・棚卸しを通す。GitHub の Issue の作成・読み取り・書き換えが 0 件であることを確かめる。チケット番号と同じ番号の GitHub の Issue と PR を読まないことも確かめる
- **満たす受け入れ条件:** 5418:2・5418:23
- **進め方:** 通しのテストを書き、落ちたらその箇所のタスクの側を直す

## レビューの単位

分け方の理由: 課題は 1 つだが、見込みの差分は全体で約 8,000 行あり、上限の 1,000 行を超えるので、タスクの依存の向きで分ける。共通の部品（管理先の判定 → アダプター → 送信待ち → 承認 → 送る処理 → コマンド）を先に、それを使う工程の各所を後にする。送信待ちと承認と送る処理は、どれも 1 単位で 800 行前後になるので別の単位にした。工程の各所（記録・クローズ・起票・棚卸し・ブランチ・参照）は触るファイルが重ならないので、共通の部品の後に並べて流せる。手順書は、書く対象のコマンドとブランチの扱いができた後にする。目安の 400 行を超える単位は、送信待ち・承認・送る処理のように、1 つの不変条件を 1 か所のテストで縛るために分けない方がよいものである。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 退行テストと管理先の判定 | Task 1・2 | 5418:3・5418:23・5418:24 | 600 | 1 | 無し | 1 |  |
| Redmine のアダプター | Task 3 | 5418:1・5418:3・5418:25 | 650 | 2 | 退行テストと管理先の判定（アダプターが管理先の判定の型（RedmineConfig・Ticket・Note）を使う） | 2 |  |
| 送信待ち | Task 4 | 5418:4・5418:12 | 820 | 3 | Redmine のアダプター（記録の注記の読み取りがアダプターの応答の変換を使う） | 4 |  |
| 承認 | Task 5 | 5418:14・5418:16・5418:17 | 880 | 4 | 送信待ち（承認の照合が送信待ちの行と識別子を読む） | 5 |  |
| 送る処理 | Task 6 | 5418:11・5418:12・5418:13・5418:15 | 960 | 5 | 承認（承認を確かめた書き込みだけを送る） | 6 |  |
| tickets のコマンド | Task 7 | 5418:14・5418:15 | 560 | 6 | 送る処理（sync と pending が送る処理を呼ぶ） | 8 |  |
| API キーの保持 | Task 8 | 5418:22 | 300 | 5 | Redmine のアダプター（起動の直後にアダプターの take_key でキーを取り出す）、承認（起動のたびに承認の observe で設定の変更を観測する） | 7 |  |
| 工程の読み書き | Task 9 | 5418:1・5418:4 | 480 | 7 | tickets のコマンド（progress next が ndf tickets sync を次の手にする） | 10 |  |
| 完了とクローズ | Task 10 | 5418:5・5418:6・5418:9 | 420 | 7 | tickets のコマンド（完了とクローズの書き込みを送信待ちに積み、コマンドで送る） | 11 |  |
| 起票 | Task 11 | 5418:7・5418:8 | 420 | 8 | 送る処理（起票を積んで send_inner で送り、重複の探索に read.search_all を使う）、GitHub への参照（PR のコメントへの書き戻しの前に publish_check を呼ぶ） | 13 |  |
| 棚卸し | Task 12 | 5418:10 | 640 | 6 | 送る処理（一覧と対象バージョンを read.py で読み、書き込みを積んで send_inner で送る） | 9 |  |
| ブランチ | Task 13 | 5418:19・5418:20 | 380 | 2 | 退行テストと管理先の判定（is_work_branch と work_branch_name を使う） | 3 |  |
| GitHub への参照 | Task 14 | 5418:21 | 760 | 7 | tickets のコマンド（C5 の承認を ndf tickets publish のサブコマンドで取り、承認の質問と回答の照合の部品を使う） | 12 |  |
| 手順書 | Task 15 | 5418:18 | 450 | 8 | tickets のコマンド（手順書が ndf tickets のサブコマンドを書く）、ブランチ（手順書が worktree create --ticket --summary を書く）、GitHub への参照（手順書が ndf tickets publish と公開の前の確かめを書く） | 14 |  |
| 通しの確かめ | Task 16 | 5418:2・5418:23 | 260 | 9 | API キーの保持（通しのテストがこの単位の振る舞いを通る）、工程の読み書き（通しのテストがこの単位の振る舞いを通る）、完了とクローズ（通しのテストがこの単位の振る舞いを通る）、起票（通しのテストがこの単位の振る舞いを通る）、棚卸し（通しのテストがこの単位の振る舞いを通る）、ブランチ（通しのテストがこの単位の振る舞いを通る）、GitHub への参照（通しのテストがこの単位の振る舞いを通る） | 15 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 退行テストと管理先の判定 | 退行テストと管理先の判定: 無し | 無し |
| 2 | Redmine のアダプター、ブランチ | Redmine のアダプター: ブランチ<br>ブランチ: Redmine のアダプター、送信待ち、承認、送る処理、tickets のコマンド、API キーの保持、工程の読み書き、完了とクローズ、起票、棚卸し、GitHub への参照 | 退行テストと管理先の判定 → Redmine のアダプター: アダプターが管理先の判定の型（RedmineConfig・Ticket・Note）を使う<br>退行テストと管理先の判定 → ブランチ: is_work_branch と work_branch_name を使う |
| 3 | 送信待ち | 送信待ち: ブランチ | Redmine のアダプター → 送信待ち: 記録の注記の読み取りがアダプターの応答の変換を使う |
| 4 | 承認 | 承認: ブランチ | 送信待ち → 承認: 承認の照合が送信待ちの行と識別子を読む |
| 5 | 送る処理、API キーの保持 | 送る処理: API キーの保持、ブランチ<br>API キーの保持: 送る処理、tickets のコマンド、工程の読み書き、完了とクローズ、起票、棚卸し、ブランチ、GitHub への参照、手順書 | 承認 → 送る処理: 承認を確かめた書き込みだけを送る<br>Redmine のアダプター → API キーの保持: 起動の直後にアダプターの take_key でキーを取り出す<br>承認 → API キーの保持: 起動のたびに承認の observe で設定の変更を観測する |
| 6 | tickets のコマンド、棚卸し | tickets のコマンド: API キーの保持、棚卸し、ブランチ<br>棚卸し: tickets のコマンド、API キーの保持、工程の読み書き、完了とクローズ、起票、ブランチ、GitHub への参照、手順書 | 送る処理 → tickets のコマンド: sync と pending が送る処理を呼ぶ<br>送る処理 → 棚卸し: 一覧と対象バージョンを read.py で読み、書き込みを積んで send_inner で送る |
| 7 | 工程の読み書き、完了とクローズ、GitHub への参照 | 工程の読み書き: API キーの保持、完了とクローズ、起票、棚卸し、ブランチ、GitHub への参照、手順書<br>完了とクローズ: API キーの保持、工程の読み書き、起票、棚卸し、ブランチ、GitHub への参照、手順書<br>GitHub への参照: API キーの保持、工程の読み書き、完了とクローズ、棚卸し、ブランチ | tickets のコマンド → 工程の読み書き: progress next が ndf tickets sync を次の手にする<br>tickets のコマンド → 完了とクローズ: 完了とクローズの書き込みを送信待ちに積み、コマンドで送る<br>tickets のコマンド → GitHub への参照: C5 の承認を ndf tickets publish のサブコマンドで取り、承認の質問と回答の照合の部品を使う |
| 8 | 起票、手順書 | 起票: API キーの保持、工程の読み書き、完了とクローズ、棚卸し、ブランチ、手順書<br>手順書: API キーの保持、工程の読み書き、完了とクローズ、起票、棚卸し、通しの確かめ | 送る処理 → 起票: 起票を積んで send_inner で送り、重複の探索に read.search_all を使う<br>GitHub への参照 → 起票: PR のコメントへの書き戻しの前に publish_check を呼ぶ<br>tickets のコマンド → 手順書: 手順書が ndf tickets のサブコマンドを書く<br>ブランチ → 手順書: 手順書が worktree create --ticket --summary を書く<br>GitHub への参照 → 手順書: 手順書が ndf tickets publish と公開の前の確かめを書く |
| 9 | 通しの確かめ | 通しの確かめ: 手順書 | API キーの保持 → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>工程の読み書き → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>完了とクローズ → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>起票 → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>棚卸し → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>ブランチ → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>GitHub への参照 → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触る既存のファイルで大きいのは `progress/run.py`（1,000 行・テスト 63 件）、`core/worker.py`（989 行）、`progress/command.py`（985 行・テスト 86 件）、`progress/plan/__init__.py`（979 行）、`domains/crossreview/cli.py`（949 行）、`progress/invoke.py`（940 行・テスト 67 件）。どれも変えるのは `GitHubBodies()` の生成・番号の読み取り・ブランチの比較の置き換えか、関数 1 つの追加である。同じファイルを触るタスクは、`tests/core/test_issue_body.py`（Task 1・4）、`contracts/hooks/guards.json`（Task 5・14）、`domains/tickets/cli.py`（Task 7・14）を除いて 16 のうち 1 つだけで、集中していない。重なる 3 つは、どれも後のタスクが前のタスクの完了を待つ依存の向きにあり、同時には触らない。新しい処理は新設のモジュール（`core/tracker.py`・`adapters/redmine.py`・`domains/tickets/`）に置くので、大きいファイルの上へは積まない |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `RedmineFiling`（`domains/crossreview/leftover.py`）と `domains/backlog/issues_redmine.py` の検索と起票、`domains/records/cleanup_stage.py` の記録の積み方 | 起票・棚卸し・クローズの 3 つの単位が、それぞれ送信待ちへ積む処理とチケットの検索を書く。単位をまたいで同じ形の処理が重複していないかを見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 共通の部品の単位（送信待ち・承認・送る処理）のインターフェースが、後の工程の各所の単位で足りないと分かる | 後の単位で足りない引数や関数が見つかったら、その単位の中で共通の部品へ足し、足した理由をその単位の PR に書く。シグネチャを変える場合は詳細設計書に照らし、設計と食い違うなら止めて判断を求める |
| 見込みの行数が外れ、1 つの単位が 1,000 行を超える | 実装の途中で超えると分かったら、承認した分け方は変えずに報告し、扱いを判断してもらう（承認の後に分け方を直すには承認を取り直す） |

## 完了の定義

- [ ] 受け入れ条件（5418:1〜5418:25）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 範囲のテストが単位ごとに通り、スプリントの終わりに全体のテストが通る（受け入れ条件 23）
  - 範囲のテストのコマンドは次のとおりである

    ```bash
    uv run --frozen --project plugins/ndf pytest -c plugins/ndf/pyproject.toml --rootdir plugins/ndf <変更した範囲のテスト> -q
    ```

- [ ] テストが実際の Redmine のサーバーに接続しない（受け入れ条件 25）
