# development-workflow: Redmine のチケットを、GitHub の Issue と同じ運用で読み書きできる — 詳細設計（#5418）

- 元の設計書: [design.md](design.md)
- 決定の中身: [design-decisions.md](design-decisions.md)
- 受け入れ条件: [requirements.md](requirements.md)
- 用語: [設計書の「用語」](design.md#用語)（「作業の全体のブランチ」「前景のコマンド」など、この文書で説明せずに使う語の意味）

この詳細設計は、設計書の構成要素をファイルと関数の粒度へ下ろす。新設する関数は 2 つ以上あり、既存の関数の受ける値も変える。`worktree create` は引数を足す。`request_json` は `RequestOptions` に項目を足すが、シグネチャは変えない。そのため、設計書に畳まずに別ファイルにした。以下の「新設」「変更」は、この設計で作る関数・変える関数を指す。

2026-12-08 の設計承認ゲートでの変更要求（書き込みの承認を外す）に合わせて書き直した。前の版の設計書が書き込みの承認のために置いていた次の仕組みは、この設計では作らない。

- 書き込みを溜める仕組み（`outbox.py`）
- 承認（`approval.py`）
- 送る処理（`send.py`）
- 設定の変更を観測する hook（`tickets_config.py`）
- 計画のレーンへの知らせ（`tickets_pending`）
- `ndf relay run` へのキーの戻し（`restored_key_env`）

前の版の設計書へその後のレビューで足した、GitHub の Issue の運用に無い次の仕組みも作らない。

- キーを送る前に、GitHub からベースブランチの設定と承認の証跡を読む `approved_target`・`target_repo`
- URL のハッシュを照らす `url_sha256` と `check_url_approval`
- 書き込みの前にチケットのプロジェクトを照らす `check_project`
- GitHub へ出す前の C5 の承認の `answers.py`・`publish.py`・hook `tickets-publish`
- ブランチの接頭辞の履歴を読む `prefix_history`

## モジュールマップ

触るファイルだけを示す（`*` は新設）。パスは `plugins/ndf/src/ndf/` からの相対である。

```text
ndf/
├── __main__.py                         progress へチケットの読み書きの実装を注入する
├── cli.py                              起動の直後に API キーを取り出す
├── adapters/
│   ├── http.py                         制御文字を許す JSON の読み取りの指定を足す
│   ├── redmine.py *                    REST API の呼び出しと応答の変換・キーの保持
│   └── run_log.py                      保持したキーを伏せ字の対象に足す
├── core/
│   ├── tracker.py *                    管理先の設定・参照の書き方・作業の全体のブランチの判定
│   ├── issue_body.py                   BodyStore の Redmine の実装・本文の NDF のセクションの形
│   ├── refs/__init__.py                redmine では GitHub の Issue を番号で読まない
│   ├── plan/cli.py                     redmine では受け入れ条件を数えるために GitHub の Issue を読まない
│   ├── issue_docs.py / requirements_decide.py / run_trailer_decide.py / worker.py
│   │                                   `redmine#<番号>` の参照を書いて読む・`#<番号>` の形を止める
├── domains/
│   ├── tickets/ *                      __init__.py・read.py・write.py・cli.py・progress_port.py
│   ├── relay/                          session_env.py・hub.py
│   ├── worktree/                       create.py・cli.py・merged_decide.py・cleanup.py
│   ├── loop/ records/ release/ materials/  入力の読み取りと書き込みを管理先の部品に替える
│   ├── records/                        issues_cmd.py・issues_conditions.py・issues_cleanup.py・issues_purge.py・issues_quarantine.py・issues_entry.py（文書の片付け）
│   ├── crossreview/                    leftover.py・cli.py・cli_report.py
│   └── backlog/                        issues_redmine.py *・cli.py・actions.py・reparent.py・settle.py・tables.py
└── progress/                           command.py・run.py・records.py・issue_values.py・invoke.py・
                                        units_criteria.py・units_guard.py・model.py・plan/（idle.py・report.py）・
                                        tickets_port.py *
```

依存の向きは次の順である。上の行のモジュールは下の行のモジュールを import してよく、逆向きの import はしない。隣り合う行のすべての組に依存があるわけではない（どのモジュールが何を読むかは、下の段落とモジュールマップの「依存する先」にある）。`checks/rules.json` の層の順（`contracts` < `adapters` < `core` < `progress` < `domains`）に合わせてある。

1. `__main__.py`・`cli.py`
2. `domains/<工程>/`・`domains/tickets/`
3. `progress/`
4. `core/tracker.py`・`core/issue_body.py`
5. `adapters/redmine.py`
6. `adapters/http.py`

**`progress/` は `domains/tickets/` を import しない。** 構造の検査（`checks/rules.json` の `layers`）が、下の層の `progress` から上の層の `domains` を読むことを止めるためである。progress が使うチケットの読み書きは、`progress/tickets_port.py` に置く Protocol `Tickets` で受ける。実装は `domains/tickets/progress_port.py` に置く。一番上のエントリポイントの `__main__.py` が、`tickets_port.set_tickets(progress_port)` で注入する。今の `command.set_issue_docs`（`progress/issue_docs_port.py` の `IssueDocs`）と同じ形である。口の関数と、それを使う progress の箇所は「工程の記録と差し込み」の「チケットの読み書きの口」にある。

`core/issue_body.py` は `domains/` を読まない。そのため Redmine の読み書きは、呼び出し側が渡す口（Protocol `TicketIO`）で受ける（下の「本文の保存先」）。`domains/crossreview/` と `domains/backlog/` は、`core/tracker.py` を読む。`domains/tickets/` からは、`read.py`・`write.py` の公開する関数だけを読む。`adapters/redmine.py` は直接読まない（設計書の「構成要素」の図）。`core/tracker.py` は HTTP も状態ディレクトリも読まない。

分け方の理由: 決定 2（管理先の部品にインターフェースを集め、Redmine の呼び出しは既存の HTTP の層に作る）・決定 3（各操作が直接書き、書いた後に読み直す）。`domains/tickets/` は、読み取りとコピー（`read.py`）と、書き込みと読み直し（`write.py`）を分ける。読み取りはキーを持たないプロセスでもコピーで答えるが、書き込みはキーを持つ前景のコマンドでしか動かないためである。Redmine へ書く関数（`Client.create`・`update`）を呼ぶのは `write.py` だけにする。そうすると、書いた後の読み直しと識別子の扱いを 1 つのモジュールのテストで縛れる。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `core/tracker.py` | 新設 | 管理先の種類と Redmine の設定を読み、参照の書き方・作業の全体のブランチを判定する | 表 `progress.json`・`core/places.py` | モジュール | `RedmineConfig`・`ConfigError`・`RefError`・`Ticket`・`Note`・`WriteResult`・`WriteError`・`CopyUnavailable`（新設）、`kind_of`・`redmine_config`・`endpoint_of`・`parse_ref`・`ticket_url`・`github_ref`・`bare_refs`・`is_work_branch`・`work_branch_name`（新設） |
| `adapters/redmine.py` | 新設 | REST API を呼び、応答を NDF の語へ変換し、失敗を原因の分かる理由にする | `adapters/http.py` | `Client`・`RedmineError`・`Reply` | `take_key`・`held_key`・`Client.ticket`・`Client.tickets`・`Client.search`・`Client.project_id`・`Client.versions`・`Client.current_user`・`Client.statuses`・`Client.create`・`Client.update`・`to_ticket`・`to_version`（新設） |
| `adapters/http.py` | 変更 | 制御文字を含む JSON を読めるようにする | — | `RequestOptions` | `RequestOptions.strict_json`（新設の項目）、`request_json`（変更） |
| `domains/tickets/__init__.py` | 新設 | 状態ディレクトリと設定と、メインディレクトリ・設定の検査の範囲をまとめた文脈を作る | `core/tracker.py` | `TicketsContext` | `context_of`・`ticket_io`（新設。シグネチャは「チケットの読み書き」と「本文の保存先」） |
| `domains/tickets/read.py` | 新設 | キーを持つプロセスで Redmine を読んでコピーを置き、キーを持たないプロセスではコピーを返す。起票と棚卸しの読み取りの窓口 | `core/tracker.py`・`adapters/redmine.py` | `core/tracker.CopyUnavailable` を投げる | `client_of`・`project_id`・`current_user`・`ticket`・`ensure_copies`・`read_copy`・`drop_copy`・`ticket_list`・`search_all`・`version_list`・`prune_copies`・`closed_states`・`with_closed`（新設） |
| `domains/tickets/write.py` | 新設 | 本文の更新・注記・状態と属性の変更・起票を Redmine へ書き、読み直す唯一の処理。起票と注記の識別子と書き込みの記録を持つ | `read.py`・`core/issue_body.py`・`adapters/redmine.py` | `core/tracker.WriteResult`・`WriteError` を返す・投げる | `ident_of`・`check_statuses`・`allowed_fields`・`update_body`・`edit_human`・`note`・`set_status`・`set_attrs`・`create`・`resolve_unknown`・`save_draft`・`load_draft`（新設） |
| `domains/tickets/cli.py` | 新設 | `ndf tickets` のサブコマンドを受ける | `domains/tickets/*` | モジュール | `main`・`_show`・`_search`・`_list`・`_create`・`_note`・`_edit`・`_status`・`_parent`（新設） |
| `core/issue_body.py` | 変更 | Redmine では本文の NDF のセクションを読み、差し替えて書く | `TicketIO` は呼び出し側が渡す | `RedmineBodies`・`TicketIO`・`SplitBody`・`Written` | `RedmineBodies.read`・`RedmineBodies.read_many`・`RedmineBodies.write`・`split_body`・`join_body`・`encode_block`・`decode_block`・`id_line`・`with_id_line`・`body_store`（新設）、`BodyStore`・`rewrite`（変更） |
| `cli.py` | 変更 | 起動の直後にキーを取り出す | `adapters/redmine.py` | モジュール | `main`（変更） |
| `adapters/run_log.py` | 変更 | 取り出したキーも伏せ字にする | — | モジュール | `add_secret`（新設）、`secret_values`（変更） |
| `domains/relay/session_env.py` | 変更 | 子の環境から `REDMINE_API_KEY` を外す | — | モジュール | `child_env`（変更） |
| `domains/relay/hub.py` | 変更 | spawn する会話の環境で `REDMINE_API_KEY` を空文字にする | — | モジュール | `spawn_env`（変更） |
| `progress/plan/idle.py`・`progress/plan/report.py`・`core/refs/__init__.py` | 変更 | `redmine` では GitHub の Issue を番号で読まない | `core/tracker.py` | モジュール | 名前だけ（呼ぶ前に `kind_of` を見る） |
| `core/plan/cli.py` | 変更 | `redmine` では、受け入れ条件を数えるために GitHub の Issue の本文を読まない | `core/tracker.py` | モジュール | `_criteria_counts`（変更） |
| `domains/worktree/create.py`・`domains/worktree/cli.py` | 変更 | `--ticket` と `--summary` から作業の全体のブランチを作る | `core/tracker.py` | モジュール | `create`（変更）、`ticket_branch`（新設） |
| `progress/model.py`・`progress/units_guard.py`・`domains/worktree/merged_decide.py`・`domains/worktree/cleanup.py` | 変更 | `sprint/` の直接の比較をやめ、`is_work_branch` に聞く | `core/tracker.py` | モジュール | 名前だけ（`startswith(sprint)` の箇所を置き換える） |
| `domains/release/process_pulls.py` | 変更 | 各版の設定から `branch_prefix` も読み、工程の PR を判定する | — | モジュール | `classify_with_history`・`judge`（変更） |
| `progress/command.py`・`progress/run.py`・`progress/records.py`・`progress/issue_values.py`・`progress/invoke.py`・`progress/units_criteria.py`・`progress/units_invoke.py`・`progress/gate/entry.py`・`progress/gate/finishing.py` | 変更 | チケットを指す書き方を受け、管理先の部品を通して読み書きする。子を起動する前にコピーを置く | `core/tracker.py`・`core/issue_body.py`・`progress/tickets_port.py`（`domains/` は読まない） | モジュール | `issue_values`・`issue_text`・`requirements_refs`・`records.retro_notes`・`records.tracker_records`・`units_criteria.count_sprint_criteria`（変更・新設）、ほかは名前だけ |
| `progress/tickets_port.py` | 新設 | progress が使うチケットの読み書きの口の型と、注入された実装へ渡す関数を持つ | `core/tracker.py`・`core/issue_body.py` | `Tickets`（Protocol）・`TicketsMissing` | `set_tickets`・`ticket_io`・`ensure_copies`・`note`・`acceptance_bodies`・`flush_pending`（新設） |
| `domains/tickets/progress_port.py` | 新設 | `Tickets` を満たす実装。メインディレクトリと、呼び出したプロセスの作業ディレクトリから文脈を作り（`context_of(main)`）、`domains/tickets` と `domains/loop/acceptance` の関数へ渡す | `domains/tickets/*`・`domains/loop/acceptance.py` | モジュール | `ticket_io`・`ensure_copies`・`note`・`acceptance_bodies`・`flush_pending`（新設） |
| `__main__.py` | 変更 | `tickets_port.set_tickets(progress_port)` を足す | `progress/tickets_port.py`・`domains/tickets/progress_port.py` | モジュール | 名前だけ |
| `core/issue_docs.py`・`core/requirements_decide.py`・`core/run_trailer_decide.py`・`core/worker.py` | 変更 | `redmine#<番号>` を書いて読み、`#<番号>` だけの参照を止める | `core/tracker.py` | モジュール | `origin_issues`・`closing_commits`・`_cmd_closing`・`_closing_detail`・`system_prompt`・`run_lines`・`parse_trailer`（変更）、`ticket_ref_hits`（新設） |
| `core/worker_outcome.py`・`core/worker.py`・`contracts/worker_kinds.py` | 変更 | 作業の定義の `optional_outputs` を、あれば形を確かめて結果の `outputs` に載せ、無ければ欠けにしない | — | モジュール | `require_outputs`（変更。引数 `optional: Sequence[str] = ()` を足す）、`work_kinds`（docstring の欄の一覧に `optional_outputs` を足すだけ。今のとおり全作業の定義を返し、絞り込まない。`optional_outputs` の欄は、持つ作業の定義にだけある）、ほかは名前だけ。`core/worker.py` の `_cmd_run` は `work_kinds().get(kind, {}).get("optional_outputs", ())` を `require_outputs` へ渡す。`kinds.json` に無い種類（`ndf document-rebuild` が打つ `document-rebuild` など）と、欄を持たない作業は空として扱い、例外にしない |
| `domains/loop/acceptance.py`・`acceptance_release.py`・`domains/records/cli.py`・`close_release.py`・`cleanup_stage.py`・`domains/release/acceptance_prune.py`・`acceptance_record.py`・`record_read.py`・`record.py`・`record_unversioned.py`・`cli.py`・`land.py`・`acceptance_record_decide.py`・`acceptance_ensure.py`（新設）・`domains/materials/cli.py` | 変更 | 判定の規則は変えず、入力の読み取りと書き込みを管理先の部品に替える | `core/tracker.py`・`domains/tickets/` | モジュール | `cleanup_stage.cleanup_tickets`・`acceptance.save_pending`・`pending_records`・`flush_pending`・`acceptance_prune._noted`・`TablePoster`（新設）、`acceptance._record`・`read_bodies`・`acceptance_record.referenced_issues`・`acceptance_record.build_map`・`acceptance_prune.prune_one`・`record.holder_record`・`record.write`・`record_unversioned.write_unversioned`・`_holder_acceptance`・`release/cli.cmd_record`・`_unversioned_result`・`cmd_record_acceptance`・`cmd_records`・`land.Land._record_release`・`_finish`・`close_release.close_release`（変更）、`acceptance_record_decide.Deferred`・`acceptance_command`・`acceptance_ensure.defers_acceptance`・`ensure_of`・`ensure_map`・`deferred_of`・`record_read.representative_of`（新設）、`record_read.read_with_map`・`acceptance_record.read_map`・`acceptance_release`・`requirements_cmd.release_requirements`（変更）、ほかは名前だけ |
| `domains/records/issues_cmd.py`・`issues_conditions.py`・`issues_cleanup.py`・`issues_purge.py`・`issues_quarantine.py`・`issues_entry.py`・`progress/run.py` の `wait` | 変更 | `issues/` の文書の片付けで、`redmine` では課題の開閉をチケットから読み、削除をキーを持つ前景のコマンドの中で進める | `core/tracker.py`・`domains/tickets/read.py` | モジュール | `issues_conditions.states_of`（新設）、`issues_conditions.check`・`_read`・`_verdict`（変更。引数 `states` を足す）、`_repo_states`・`_report`・`drive_entry`・`with_purge`・`Verdict`・`_apply`・`report_warnings`（変更）、`progress/run.wait`・`_cmd_wait`（変更）、ほかは名前だけ |
| `domains/crossreview/leftover.py`・`cli.py`・`cli_report.py` | 変更 | 起票先のインターフェースの Redmine の実装を使う。PR のコメントへは `redmine#<番号>` と公開できる理由だけを書き戻す | `core/tracker.py`・`domains/tickets/read.py`・`write.py` | `RedmineFiling` | `RedmineFiling.search`・`recent`・`issues`・`create`・`issues_url`・`ticket_trusted`、`Port.ticket_trusted`・`Port.account_key`、`GitHubIssues.ticket_trusted`（新設）、`primary_of`（変更） |
| `domains/backlog/issues_redmine.py` | 新設 | 棚卸しの読み書きを Redmine の語で行う | `domains/tickets/` | モジュール | `open_issues`・`closed_since`・`versions`・`issue`・`set_version`・`create_issue`・`parent_of`・`set_parent`・`close_with_comment`・`edit_body`・`resolve_version`・`UNSUPPORTED`（新設） |
| `domains/backlog/cli.py`・`actions.py`・`reparent.py`・`settle.py`・`tables.py` | 変更 | 読み書きのモジュールを管理先で差し替え、対応先の無い操作の理由を報告に出す | `issues_gh.py`・`issues_redmine.py` | モジュール | `issues_module`（新設）、ほかは名前だけ |

次のファイルは関数を持たないので、表に載せない。

- 設定と表
  - `contracts/` のスキーマ・`env.json`・`entrypoints.json`・`ndf-files.json`
  - `limits/redmine.request.json`・`tickets.*.schema.json`
  - `templates/pr.json`・`templates/params.json`・`worker.args.schema.json`・`worker/kinds.json`
  - `schemas/result.schema.json`・`workflow/context.schema.json`・`workflow/stages/retrospective.json`
- 手順書（新設の参照文書 `skills/development-workflow/references/issue-trackers.md` と、抽象化した語へ書き換える各 Skill。下の「設定と表・手順書」）
- テストのファイル

どのファイルを触るかは設計書の「設計の結果」に、足す項目はこの文書の各節の「内部のデータと定数」にある。

## Issue の管理先（`core/tracker.py`）

満たす決定: 決定 1・2・5・15・16、受け入れ条件 2・19・20・21・23・24

分け方の理由: 決定 2 のとおり、GitHub か Redmine かを判定するのはこのモジュールだけにする。この設計で HTTP と状態ディレクトリを読まない純粋な関数にするのは、設定と参照の判定を Redmine のサーバー無しで縛るためである。作業の全体のブランチの判定（`is_work_branch`）は、ブランチの判定を使う 4 か所（承認の検査・マージ済みの判定・後片付け・単位の検査）が同じ答えを返すように、1 つの関数にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `kind_of` | `core/tracker.py` | 新設 | `(main: Path) -> Optional[str]` | `.ndf/project.json` の `issues.primary` を `"redmine"`・`"github"`・そのほかの値のまま返す。未設定・`"unknown"`・空の文字列・読めないファイル（無い・JSON でない）では `None` を返す。今の `primary_of` の 1 つ目の値と同じで、`"github"` とはみなさない |
| `redmine_config` | `core/tracker.py` | 新設 | `(main: Path, env: Mapping[str, str]) -> RedmineConfig` | `issues.redmine` を読み、必須の項目・`branch_prefix` の形を確かめて返す。設定の `url`（任意。GitHub に書く参照の URL）と、`env` の `REDMINE_URL`（キーの送り先）を別の項目として読み、どちらも形（`https://` で始まる）を確かめる。`REDMINE_URL` が無くても、ここでは止めない（参照の形だけを使うコマンドは接続しないため）。接続の可否は `read.client_of` が決める |
| `endpoint_of` | `core/tracker.py` | 新設 | `(url: str) -> str` | 渡した URL をそろえた文字列の SHA-256 の先頭 16 文字を、接続先の識別子として返す。呼び出し側が渡すのは、接続先の URL（環境変数 `REDMINE_URL`。`RedmineConfig.endpoint`）で、設定の `url` ではない（設計書の「保存先と 4 種類のデータ」の `<接続先>`）。コピーと書き込みの記録を接続先ごとに分けるのに使う |
| `parse_ref` | `core/tracker.py` | 新設 | `(text: str, cfg: RedmineConfig) -> int` | `redmine#123`・`<url>/issues/123`・`#123`・`123` をチケット番号にする |
| `ticket_url` | `core/tracker.py` | 新設 | `(cfg: RedmineConfig, number: int) -> str` | チケットの URL を返す |
| `github_ref` | `core/tracker.py` | 新設 | `(number: int) -> str` | GitHub に書く参照 `redmine#<番号>` を返す |
| `bare_refs` | `core/tracker.py` | 新設 | `(text: str, numbers: Collection[int]) -> tuple[str, ...]` | 対象の番号を `#<番号>` だけの形か closing keywords の形で書いた箇所を返す（`redmine#<番号>` は返さない） |
| `is_work_branch` | `core/tracker.py` | 新設 | `(branch: str, main: Path) -> bool` | 作業の全体のブランチかを返す。`sprint/` は今のとおり接頭辞だけで照らす（後ろに `<数字>-` を求めない。`sprint/<名前>` が今の形のため）。`redmine` では、判定する時点の `.ndf/project.json` にある `branch_prefix` を使い、`<branch_prefix><数字>-` で始まる名前も `True` にする。git を読まない |
| `work_branch_name` | `core/tracker.py` | 新設 | `(cfg: RedmineConfig, number: int, summary: str) -> str` | `<branch_prefix><番号>-<要約>` を組み立て、要約の形を確かめる |

この設計では、`kind_of` の返り値を設定の文字列のまま（未設定なら `None`）にする。`markdown` など今の値を `github` に丸めると、今の分岐（`leftover.primary_of`）と違う振る舞いになるためである（受け入れ条件 24）。工程の各コマンドは `kind_of(main) == "redmine"` だけで分け、ほかの値では今の経路を通す。

- `is_work_branch`
  - 事前条件: 呼び出し側は、ブランチの判定を使う 4 か所（承認の検査・マージ済みの判定・後片付け・単位の検査）のどれでも、この関数だけを使う。リリース処理は、PR を開いてからの `.ndf/project.json` の各バージョン（その間のコミットごとの内容。以下「版」）の設定でも照らす（下の「ブランチの判定と作業場所の用意」）
  - 副作用: 無し（設定の読み取りだけ）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `redmine_config` | `ConfigError(field)` | 必須の項目の欠け・`url` が `https://` で始まらない・`branch_prefix` の形の違反か NDF の接頭辞との重なり・`statuses` の値が整数でない | 項目ごとの確かめ | 呼び出し元へ返す | 停止理由に項目名（例: `issues.redmine.statuses.done`）。終了コード 2 | 後始末なし。設定を直して打ち直す |
| `parse_ref` | `RefError(text)` | GitHub の URL・接続先の違う URL・別のベースパス・数字でない | URL をそろえて比べた後 | 呼び出し元へ返す | 正しい書き方（`redmine#<番号>` と `<url>/issues/<番号>`）を示す。終了コード 2 | 書き方を直して打ち直す |
| `work_branch_name` | `RefError(summary)` | 要約が `[a-z0-9]+(-[a-z0-9]+)*` に合わない | 正規表現 | 呼び出し元へ返す | 形を示す。終了コード 2 | 要約を直して打ち直す |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `is_work_branch` | `sprint/` で始まる | `True`（管理先によらない。`redmine` へ切り替える前に始めた作業も保護する） |
| `is_work_branch` | NDF の接頭辞（`feat/`・`design/`・`release/`）で始まる | `False` |
| `is_work_branch` | `redmine`、判定する時点の設定の接頭辞で `<接頭辞><数字>-` に当たる | `True` |
| `is_work_branch` | 上のどれにも当たらない | `False`（`redmine` 以外のリポジトリでは、今と同じ答え） |

リリース処理（`process_pulls.classify_with_history`）は、過去の接頭辞でも照らす。照らすのは、PR を開いてからの `.ndf/project.json` の各バージョン（その間のコミットごとの内容）のうち、`issues.primary` が `redmine` だったものの接頭辞である。手元の判定は、判定する時点の設定の接頭辞だけを見る。そのため参照文書（`references/issue-trackers.md`）のセクション 10「作業の全体のブランチ」に、次のことを書く。作業の全体のブランチが残っている間は、`branch_prefix` を変えない。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `RedmineConfig` | 型（`url`（設定の `url`。無ければ `None`）・`url_public`（`url` が設定にあるか）・`endpoint`（環境変数 `REDMINE_URL`。無ければ `None`）・`project`・`statuses`・`branch_prefix`） | `core/tracker.py` | — |
| `Ticket`・`Note` | 型（チケット番号・題・本文・注記・状態の ID・`is_closed`（`bool`。`read.with_closed` が決めた値）・`closed_on`・プロジェクトの ID・作者の ID と名前（`author_id`・`author_name`）・`to_ticket` のほかの項目・読んだ時刻） | `core/tracker.py` | — |
| NDF の接頭辞 | 表の値 | `contracts/workflow/progress.json` の `branch_prefixes`（今の唯一の保存先を読む） | — |
| 要約の形 | 定数 | `core/tracker.py` の `SUMMARY_FORM` | `[a-z0-9]+(-[a-z0-9]+)*` |

`Ticket` を `core/` に置くのは、`core/issue_body.py` と `domains/` の両方が読む型だからである。今の `adapters/` は `core/` を import しない。そのため、`adapters/redmine.py` の `to_ticket` は `Ticket` でなく NDF の語のキーを持つ `dict` を返す。`Ticket` は、`to_ticket` の辞書と読んだ時刻から `core/tracker.Ticket.of(raw, read_at)` で組み立てる。コピーを読む `read.read_copy` も、この 1 つの組み立て方を使う。一覧の応答をコピーを通さずに返す `read.ticket_list` も同じである（下の「Redmine のアダプター」の分け方の理由）。

書き込みの結果と失敗の型（`WriteResult`・`WriteError`）と、コピーが無いときの例外（`CopyUnavailable`）も、同じ理由で `core/tracker.py` に置く。`core/issue_body.TicketIO` の `update_body` は `WriteResult` を返す。`progress/` は `domains/` を読めないまま、これらの型で結果を受けて例外を捕まえる。そのためである。作って投げるのは `domains/tickets/read.py`・`write.py` である。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `kind_of` | `domains/crossreview/leftover.py` の `primary_of` | `grep -rn "issues.primary\|\"primary\"" src/ndf` | 使う。`primary_of` を `core/tracker.py` へ移し、`leftover.py` からは再輸出する。移した後は、ファイルの位置を `domains/crossreview/settings.settings_path` でなく `core/places.settings_path("project", main)` で求める（`core` は `domains` を読まない） |
| `redmine_config` | `.ndf/project.json` の位置（`core/places.settings_path`） | `grep -n "def settings_path" src/ndf/core/places.py` | 使う。`core/places.settings_path("project", main)` で位置を求め、`kind_of` と同じく `json` で読む。`domains/project/` の読み取りは、`core` が `domains` を読めないので使わない。項目の確かめは Redmine 専用なので新設 |
| `endpoint_of` | `hashlib.sha256` | 標準ライブラリ | 使う |
| `parse_ref`・`ticket_url`・`github_ref` | `core/issue_docs.py` の `origin_issues` | 関数一覧 | 使えない。GitHub の参照だけを読む |
| `bare_refs` | `contracts/closing.py` の `CLOSING` | `grep -rn CLOSING src/ndf` | 使う（closing keywords の形）。`#<番号>` だけの形は新しい正規表現で足す |
| `is_work_branch` | `progress/model.py` の `branch_prefix` | `grep -rn "sprint/" src/ndf` | 使う |
| `work_branch_name` | `domains/worktree/create.py` の名前の確かめ | 関数一覧 | 使えない。今は名前を丸ごと受けるだけ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `kind_of` | `redmine`・`github` を返す | `markdown` は `"markdown"`、未設定・`unknown`・読めないファイルは `None`（どれも今の `primary_of` の 1 つ目の値と同じ） | — |
| `redmine_config` | 設計書の例の設定を読む。`url` と `REDMINE_URL` を別の項目として持つ | `url` の末尾の `/` を除く。`url` が無い設定も読める | 項目ごとの欠け、`https://` で始まらない `url` か `REDMINE_URL`、`branch_prefix` に `feat/`・`feat/x/`・`sprint/` で `ConfigError` |
| `parse_ref` | 4 つの書き方で 123 | 大文字のホスト・末尾の `/`・`:443`・`.json` を受ける | GitHub の URL・別のベースパス・別のポートで `RefError` |
| `bare_refs` | `#123` と `Fixes #123` を返す | `redmine#123` と、対象でない番号の `#9` は返さない | — |
| `is_work_branch` | 今の接頭辞と `sprint/` で `True`。`sprint/foo`（数字の無い今の形）も `True` | `github` のリポジトリの `feature/1-x` は `False` | `feat/issue-1-x` で `False` |
| `work_branch_name` | `feature/123-add-x` | 要約 1 語 | 大文字・空白・連続の `-` で `RefError` |

## Redmine のアダプター（`adapters/redmine.py`・`adapters/http.py`）

満たす決定: 決定 2・8・10、受け入れ条件 1・3・11・22・25

分け方の理由: 設計書の「ドメインモデル」の腐敗防止層として、Redmine の API の形（`issue.subject`・`journals`）はこのモジュールの中だけで扱う。設定は読まず、URL・キー・時間の上限を引数で受ける（設計書の「構成要素」）。`to_ticket` が `core/tracker.Ticket` を返さず NDF の語のキーを持つ `dict` を返すのは、`adapters/` が `core/` を読まない今の層の向きを保つためである。キーの保持（`take_key`・`held_key`）もここに置く。キーを使う唯一の場所は、このモジュールのリクエストの見出しである。ほかのモジュールは、キーの値を読まずに「あるか」だけを聞けば足りる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `take_key` | `adapters/redmine.py` | 新設 | `(environ: MutableMapping[str, str]) -> None` | `REDMINE_API_KEY` を環境から取り除いてモジュールの変数に持ち、伏せ字の対象に足す |
| `held_key` | `adapters/redmine.py` | 新設 | `() -> Optional[str]` | 保持したキーを返す（無ければ `None`） |
| `Client.ticket` | `adapters/redmine.py` | 新設 | `(self, number: int, journals: bool = True) -> dict[str, Any]` | `GET /issues/<番号>.json?include=journals` を読み、`to_ticket` で変換して返す |
| `Client.tickets` | `adapters/redmine.py` | 新設 | `(self, params: Mapping[str, str], max_pages: Optional[int] = None) -> Iterator[dict[str, Any]]` | `GET /issues.json` を 100 件ずつ `total_count` まで読む |
| `Client.search` | `adapters/redmine.py` | 新設 | `(self, project: str, words: str, max_pages: int) -> SearchResult` | `GET /projects/<識別子>/search.json?q=<語>&issues=1&limit=100&offset=<n>` を `total_count` まで読み、開いた・閉じたチケットを探す。`open_issues` は付けない |
| `Client.versions` | `adapters/redmine.py` | 新設 | `(self, project: str) -> list[dict[str, Any]]` | `GET /projects/<識別子>/versions.json` を読み、`to_version` で変換して返す |
| `Client.project_id` | `adapters/redmine.py` | 新設 | `(self, identifier: str) -> Optional[int]` | `GET /projects/<識別子>.json` で数値の ID を返す。404 は `None` |
| `Client.current_user` | `adapters/redmine.py` | 新設 | `(self) -> int` | `GET /users/current.json` の利用者の ID を返す |
| `Client.statuses` | `adapters/redmine.py` | 新設 | `(self) -> dict[int, bool]` | `GET /issue_statuses.json` の状態の ID ごとの `is_closed` を返す |
| `Client.create` | `adapters/redmine.py` | 新設 | `(self, fields: Mapping[str, Any], hooks: SendHooks) -> Reply` | `{"issue": fields}` で `POST /issues.json` を送る |
| `Client.update` | `adapters/redmine.py` | 新設 | `(self, number: int, fields: Mapping[str, Any], hooks: SendHooks) -> Reply` | `{"issue": fields}` で `PUT /issues/<番号>.json` を送る |
| `to_ticket` | `adapters/redmine.py` | 新設 | `(raw: Mapping[str, Any]) -> dict[str, Any]` | 応答を NDF の語へ変換し、改行を LF にそろえる。変換の規則は下の表 |
| `to_version` | `adapters/redmine.py` | 新設 | `(raw: Mapping[str, Any]) -> dict[str, Any]` | バージョンを `id`・`name`・`project_id`（所有するプロジェクト）・`sharing`・`status` にする |
| `request_json` | `adapters/http.py` | 変更 | 変えない（`RequestOptions` に `strict_json: bool = True` を足す） | `strict_json=False` のとき `json.loads(raw, strict=False)` で読む |

`Client.create`・`update` が `hooks` を受けるのは、結果の分からない送信を見分けるためである（設計書の「結果の分からない送信」）。見分けの基準は、ヘッダーを書き終えた後に応答を失ったか（`on_send` が呼ばれたか）である。`on_send` は今の `adapters/http.py` の `RequestOptions.hooks` にある。

**`Client.search` は、`open_issues` を付けずに呼ぶ。** Redmine の検索は、`open_issues` に値があれば（`0` でも）開いたチケットだけに絞る（[検索の処理](https://github.com/redmine/redmine/blob/master/app/controllers/search_controller.rb) の `params[:open_issues].present?`）。閉じたチケットも探すには、パラメーターそのものを省く。検索の結果はページに分かれる（[検索の API](https://www.redmine.org/projects/redmine/wiki/Rest_Search)）。`SearchResult` は、読んだ結果と `complete`（`total_count` まで読み切ったか）を持つ。`max_pages` を超えて読み切れないときは、`complete` を偽にして返す。呼び出し側は、`complete` が偽の結果を「重複が無い」の根拠にしない（起票の前の判断では止まる。下の「起票」）。

**`to_ticket` は、書いた後の読み直しの比較（`write.py` の各関数が、送った項目と読み直した値を比べる処理）で、送った値と比べられる形にそろえる。** 返す辞書のキーと変換は次のとおりである。

| キー | 応答の項目 | 変換 | 応答に項目が無いとき |
| --- | --- | --- | --- |
| `number` | `id` | 整数にする。一覧の応答の 1 件ずつにもある | （必ずある） |
| `subject`・`description` | 同じ名前 | 改行を LF にそろえる | `description` は空文字 |
| `notes` | `journals[].notes` | 改行を LF にそろえ、空の注記を除く | 空の並び |
| `journals` | `journals[]` | `id`・`user_id`・`created_on`・`notes`（改行を LF にそろえる）・`details`（`property`・`name`・`old_value`・`new_value`。`description` の値も改行を LF にそろえる） | 空の並び |
| `last_journal_id` | `journals[].id` の最大 | 整数 | `0`（履歴が無い） |
| `created_on`・`updated_on` | 同じ名前 | そのまま（秒の単位。比べる境目には使わない。`created_on` は、見積もりの手順が参照文書のセクション 3 で実績の経過を読むのに使う） | `None` |
| `status_id`・`tracker_id`・`priority_id`・`assigned_to_id`・`category_id`・`fixed_version_id`・`project_id` | `status`・`tracker`・`priority`・`assigned_to`・`category`・`fixed_version`・`project` の `id` | 入れ子の `{id, name}` を `id` の整数にする。`verify` はこの ID で比べる | `None`（値が無い） |
| `status_name`・`tracker_name`・`priority_name`・`fixed_version_name` | `status`・`tracker`・`priority`・`fixed_version` の `name` | そのまま。表示と棚卸しの分類に使い、読み直しの比較には使わない | `None`（値が無い） |
| `parent_id` | `parent.id` | 整数にする | `None`（親が無い） |
| `start_date`・`due_date`・`estimated_hours`・`done_ratio` | 同じ名前 | そのまま | `None` |
| `custom_fields` | `custom_fields[]` | `{<id>: <value>}` の辞書。複数値の項目は値の並び | その ID のキーを持たない |
| `author_id`・`author_name` | `author` の `id`・`name` | 入れ子の `{id, name}` を ID の整数と名前にする。起票の作者の信用（`RedmineFiling.ticket_trusted`）に使う | `0`・空文字（作者が分からない。信用しない） |
| `is_closed` | `status.is_closed` | そのまま | `None`（不明。`False` にしない） |
| `closed_on` | `closed_on` | そのまま | `None` |

**閉じているかは、`read.with_closed` の 1 か所で決める。** Redmine の版によっては、応答の `status` が `is_closed` を持たない。`to_ticket` がそれを `False` にすると、閉じたチケットが開いていると読まれる。完了の後の読み直しは毎回 `mismatch` になり、開き直しは「閉じているチケットにだけ送る」の前提に合わず送られない。そこで `to_ticket` は項目が無ければ `None` を返す。`to_ticket` の辞書は、すべて `read.with_closed` に通してから `Ticket.of` へ渡す。通すのは、`read.ticket`・`read.ticket_list`・`read.closed_states` と、`write.py` の読み直しである。`with_closed` は、`is_closed` が `None` のときに、`status_id` を状態の一覧（`Client.statuses`。1 プロセスに 1 回読み、`write.check_statuses` と同じ値を使う）と照らして決める。`Ticket.is_closed` は必ず `bool` になり、コピーにも決めた値を書く。状態の一覧に無い ID は、`closed_states` では読めなかった番号にし、ほかでは `RedmineError("unknown_status")` で止める。

送る内容では、値を外すときに空文字（`""`）を送る（Redmine は空文字の `fixed_version_id`・`parent_issue_id` を「無し」として保存する）。読み直しの比較は、送った項目だけを比べる。送った値が空文字なら `None` と、整数の ID なら同じ整数と一致すれば反映とみなす。`parent_issue_id` は `parent_id` と比べる。`custom_fields` は送った ID ごとに比べる。応答にその ID が無いとき（権限で見えないなど）と、送った項目のうち `to_ticket` が持たない名前は、「確かめられない項目」として返す。確かめられない項目がある書き込みは反映済みにしない（起票では「作成済み・未確認」。設計書の「書き込みの記録の状態」）。応答に無い項目を `None` とみなすのは、Redmine の取得の応答が値の無い関連（`fixed_version`・`parent` など）を出さないためである（[チケットの API](https://www.redmine.org/projects/redmine/wiki/Rest_Issues)）。

- `take_key`
  - 事後条件: `environ` に `REDMINE_API_KEY` が無い。`adapters/run_log.secret_values()` が保持したキーを返す
  - 副作用: 渡された環境（`os.environ`）を書き換える
- `Client.*`
  - 事前条件: `Client` は `domains/tickets/read.py` の `client_of` だけが作る。`url` は `RedmineConfig.endpoint`（環境変数 `REDMINE_URL`）から作る。設定の `issues.redmine.url` からは作らない。キーは `held_key()` から読み、キーが無ければ作らずに `no_key` を返す
  - 副作用: HTTP（見出し `X-Redmine-API-Key`。転送を追わない）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `take_key` | キーを保持しない | 環境に無い・空文字 | 環境の読み取り | 既定値で続ける（キーを持たないプロセスとして動く） | 無し | キーを入れた会話で起動し直す |
| `Client.*` | `RedmineError("no_key")` | `held_key()` が `None` | リクエストの前 | 呼び出し元へ返す | `REDMINE_API_KEY` と、キーを持つ会話で打つコマンド | 送らない。キーを入れた会話で打ち直す |
| `Client.*` | `RedmineError("auth" / "forbidden" / "not_found", status)` | 401・403・404 | 状態の番号 | 呼び出し元へ返す | HTTP の状態とチケット番号 | 読み取りでは、呼び出し側（`read.py`）がそのチケットのコピーを消す |
| `Client.create`・`update` | `RedmineError("rejected", 422, errors)` | 入力の拒否 | 状態の番号と `errors` | 呼び出し元へ返す | Redmine が返した `errors` の文 | 内容は下書きに残る。`create --draft --field` で値を足して送り直せる |
| `Client.*` | `RedmineError("timeout" / "connect")` | `request_json` が `(0, None)` を返した | 返り値 | 呼び出し元へ返す。書く処理は、`on_send` が呼ばれたかどうかで扱いを分ける | 時間の上限の秒と、起票と注記の識別子 | 打ち直したときに扱う |
| `Client.*` | `RedmineError("redirect")` | 3xx | 状態の番号 | 呼び出し元へ返す | 状態と、`url` を確かめる案内 | 転送先へキーを送らない |
| `Client.*` | `RedmineError("server", status)` | 5xx | 状態の番号 | 呼び出し元へ返す。書く処理は、`on_send` が呼ばれていれば結果不明として扱う（下の `write.py`） | 状態の番号 | 読み取りは打ち直せる |
| `Client.create` | `RedmineError("no_id")` | 201 だが応答の本文から `issue.id` を読めない | 応答の本文 | 呼び出し元へ返す。書く処理は結果不明として扱う | 起票の識別子 | 打ち直したときに `write.resolve_unknown` が探す |
| `Client.tickets` | `RedmineError("too_many")` | `max_pages` を超えた | ページの数 | 呼び出し元へ返す | 読んだ範囲 | 起票の探索では送り直さずに止まる（`write.resolve_unknown`） |
| `Client.search` | 読み切れない | `max_pages` を超えた | ページの数 | `complete` を偽にして返す | 読んだ範囲 | 起票の前の重複の判断では、重複が無いとは返さない |
| `request_json` | `(状態, None)` | `strict_json=False` でも読めない本文 | `json.loads` | 今のまま | — | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 読み取りと書き込みの時間の上限 | 設定値 | `contracts/limits/redmine.request.json`（新設） | 接続 10 秒・送ってから応答まで 30 秒 |
| 1 ページの件数 | 定数 | `adapters/redmine.py` の `PAGE` | 100（Redmine の上限。STD1） |
| キーの見出しの名前 | 定数 | `adapters/redmine.py` の `KEY_HEADER` | `X-Redmine-API-Key` |
| 環境変数の名前 | 表の値 | `contracts/domains/env.json` の `REDMINE_API_KEY`（`secret: true`） | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Client.*` | `adapters/http.py` の `request_json`・`SendHooks`・`RequestOptions` | `grep -n "SendHooks\|on_start" src/ndf/adapters/http.py` | 使う。`on_send` は #5215 で入っており、足すのは `strict_json` だけ |
| `Client.*` | python-redmine（LIB1） | 設計書の「外部の調査」 | 使えない。requests の依存が増える |
| `take_key`・`held_key` | `adapters/run_log.py` の `secret_values` | 関数一覧 | 使う（`add_secret` を足して保持した値を渡す） |
| `to_ticket`・`to_version` | `domains/backlog/issues_gh.py` の `_issue` | 関数一覧 | 使えない。GitHub の応答の形を読む |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `take_key` | 取り出した後に `os.environ` に無く、`secret_values()` にある | 空文字のキーは保持しない | — |
| `Client.ticket` | 題・本文・注記を変換する | 本文に生の制御文字（`\x01`）を含む応答を読む。CRLF の本文が LF になる | 401・403・404・3xx・無応答で別々の理由 |
| `Client.tickets` | 250 件を 3 ページで読む | ちょうど 100 件で 1 ページ | `max_pages` を超えて `too_many` |
| `Client.search` | 開いた・閉じたチケットを返し、リクエストに `open_issues` が無い | 250 件を 3 ページで読み、`complete` が真 | `max_pages` を超えて `complete` が偽 |
| `to_ticket` | 親・対象バージョン・`custom_fields` を比べられる形にする。一覧の応答の 1 件ずつからチケット番号を残す。状態・トラッカー・優先度・対象バージョンの名前を `*_name` に残す。作者を `author_id`・`author_name` に残す | 対象バージョンと親が無い応答で `None`（ID も名前も）。`status.is_closed` の無い応答で `is_closed` が `None`（`False` でない） | — |
| `Client.create`・`update` | 渡した項目が `issue` の下に送られる | — | 422 で `errors` の文、5xx で `server`、201 で ID の無い本文で `no_id`、見出しにキーがあり本文にキーが無い |
| `request_json` | `strict_json=False` で制御文字を読む | 既定（`True`）では今のとおり `(状態, None)` | — |

テストは `RequestOptions.transport` に差し替えの転送を渡し、実際のサーバーへ接続しない（受け入れ条件 25）。`httpx.MockTransport` は httpcore を通らないので、`on_send` を呼ぶ trace を出さない。そこで、テストの共通の部品に `TracingTransport` を置く。これは、応答を返す関数を呼ぶ前に、要求の `extensions["trace"]` を `http11.send_request_headers.complete` で呼ぶ。今の `tests/adapters/test_claude_usage.py` の差し替えが、同じ形で trace を呼んでいる。結果不明のテストでは、`.complete` の後に例外を投げる差し替えで、`on_send` が呼ばれた後の無応答を作る。

## チケットの読み書き（`domains/tickets/read.py`・`write.py`・`cli.py`）

満たす決定: 決定 3・4・5・8・10・11・12、受け入れ条件 3・4・7・11・12・13・14・22、不変条件 I1・I2・I3・I4・I6

分け方の理由: 決定 3 のとおり、各操作は Redmine へ直接書き、書いた後に読み直す。Redmine へ書く関数を呼ぶのは `write.py` だけにし、読み直しと識別子と書き込みの記録を 1 か所で扱う。`read.py` は、キーを持つかどうかで Redmine かコピーかを選ぶ唯一の場所にする。キーを持たないプロセスが Redmine へ接続しないこと（不変条件 I1）を、`client_of` の 1 か所で縛るためである。

### 関数の仕様（`read.py`）

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `context_of` | `domains/tickets/__init__.py` | 新設 | `(main: Path, cwd: Optional[Path] = None) -> TicketsContext` | 状態ディレクトリ・設定・`main` と、設定の検査の範囲を持つ文脈を作る。`scan_roots` は、`main`・登録済みの作業ツリーの根（`main` の下のものは除く）・今の作業ツリーの根の並びである。登録済みの作業ツリーは、共通管理ディレクトリ `adapters/git_layout.layout_of(main).common` の `worktrees/*/gitdir` に書かれたパスの親である。`main/.git` がファイルの構成（`--separate-git-dir` のリポジトリとサブモジュール）でも、`layout_of` で共通管理ディレクトリを求める。`gitdir` の値が相対パス（`worktree.useRelativePaths`）なら、その `gitdir` ファイルを置いた管理領域 `worktrees/<名前>/` を起点に解く（今の `progress/requirements_stage._links_back` と同じ解き方）。サブモジュールの中で打ったときの `main` はサブモジュール自身（`adapters/git.main_worktree_of`）で、外側のリポジトリの作業ツリーは `scan_roots` に入れない。今の作業ツリーの根は、`cwd`（省けば呼び出したプロセスの作業ディレクトリ `Path.cwd()`）から上へたどり、`.git`（ファイルかディレクトリ）を持つ最初のディレクトリにする。見つからなければ `cwd` にする。`upward_dirs` は、`cwd` からファイルシステムの根までの各ディレクトリである。ただし、利用者の設定の置き場（`~/.claude`・`CLAUDE_CONFIG_DIR`・`~/.codex`・`CODEX_HOME`）にある設定ファイルは、その親（ホームディレクトリなど）が並びに入っても読まない。読めない `gitdir` は飛ばす。git は呼ばない。`ndf` のコマンドと口の実装（`progress_port`）は `cwd` を省いて呼ぶので、メインディレクトリの外の作業ツリーで打ったコマンドも、その作業ツリーの根を持つ |
| `client_of` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext) -> Client` | `RedmineConfig.endpoint`（環境変数 `REDMINE_URL`）と `held_key()` から `Client` を作る。キーが無ければ `RedmineError("no_key")`、`REDMINE_URL` が無ければ `RedmineError("no_endpoint")`。設定に `url` があれば、スキーム・ホスト・ポート・ベースパスをそろえて `REDMINE_URL` と比べ、違えば `RedmineError("endpoint_mismatch")` で、`Client` を作らずに止める（キーを送らない）。設計書の「設定」の検査の範囲の `.claude/settings.json`・`.claude/settings.local.json` を読み、どれかの `env` が接続を変える変数（定数 `PROJECT_FORBIDDEN_ENV`）を定義していれば `RedmineError("endpoint_from_project")` で止める。Claude Code は会話を始めたディレクトリの `.claude/` を読むが、その場所を渡す `CLAUDE_PROJECT_DIR` はシェルツールの環境に無いので（設計書の「設定」）、会話を始めうるディレクトリをすべて読む。ディレクトリをたどるのは 1 プロセスに 1 回で、`.git` の中と、会話を始める場所にならない依存と生成物のディレクトリ（定数 `SCAN_SKIP_DIRS`）の中はたどらない。ディレクトリの再帰では、シンボリックリンクのディレクトリをたどらない。ただし、`.claude`・`.codex` のディレクトリと、その中の `settings.json`・`settings.local.json`・`config.toml` がシンボリックリンクのときは、Claude Code と Codex と同じくリンクの解決先を読む（解決先がリポジトリの外でも読む）。解決先が無い・読めないリンクは、Claude Code と Codex も読めないので、ほかの読めないファイルと同じく飛ばす。検査の範囲は `ctx.scan_roots`（たどる根の並び）と `ctx.upward_dirs`（設定だけを読む上のディレクトリの並び）から読み、`client_of` では git を呼ばない（`context_of` が決める）。読めない・JSON でないファイルは、Claude Code も使わないので飛ばす。同じ範囲のすべての `.codex/config.toml` を `tomllib` で読み、`shell_environment_policy.set` が接続を変える変数を定義していても `endpoint_from_project` で止める（信頼したかどうかは読まない。読めない・TOML でないファイルは飛ばす）。接続先を GitHub の設定や承認の証跡と照らすことはしない（決定 5） |
| `project_id` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext) -> int` | 設定の `project`（識別子）の ID を `GET /projects/<識別子>.json` で 1 プロセスに 1 回読んで返す。起票の `project_id` と、起票の探索の絞り込みに使う |
| `current_user` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext) -> int` | キーの利用者の ID を `GET /users/current.json` で 1 プロセスに 1 回読む。書き込みの記録の行と、結果の分からない起票の探索の絞り込みに使う。キーが必須 |
| `ticket` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, number: int) -> Ticket` | キーがあれば Redmine を `include=journals` で読んでコピーを置き換え、無ければ `read_copy` を返す |
| `ensure_copies` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, numbers: Collection[int], since: datetime) -> None` | キーを持つ前景のコマンドが、子を起動する前に対象のチケットのコピーをそろえる。`since`（工程の開始）より後に読んだコピーがあれば読み直さない。無い・`since` より前なら読む。書く関数は反映を確かめる読み直しの内容と時刻でコピーを置き換えるので、書いた後の呼び出しは GET をしない。`drop_copy` はコピーを消すので、401・403・404 の後の呼び出しは読み直す（設計書の「チケットのコピー」） |
| `read_copy` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, number: int) -> Ticket` | 今の接続先のコピーを返す。無いときは `CopyUnavailable` |
| `drop_copy` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, number: int) -> None` | 401・403・404 のチケットのコピーを消す |
| `ticket_list` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, params: Mapping[str, str], max_pages: Optional[int] = None) -> list[Ticket]` | 一覧を全ページ読む。キーが必須。`params` に `project_id` があれば、`subproject_id=!*` を必ず付け、呼び出し元の `params` では外せない。Redmine の一覧は、既定の設定（サブプロジェクトのチケットを表示する）ではサブプロジェクトのチケットも返すためである。一覧（`ndf tickets list` と棚卸し）の対象は設定のプロジェクトのチケットだけで、サブプロジェクトは含めない。番号を指す読み書きは、チケットのプロジェクトを照らさない（設計書の「起票と検索は、設定のプロジェクトで行う」の段落）。応答の `project_id` で結果を落とす処理は作らず、絞り込みは Redmine の照会に任せる |
| `search_all` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, words: str) -> SearchResult` | 開いた・閉じたチケットを検索する。キーが必須 |
| `version_list` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext) -> list[Version]` | 設定のプロジェクトで使える対象バージョンを返す。キーが必須 |
| `prune_copies` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, numbers: Collection[int]) -> None` | 後片付けで、そのチケットのコピーを消す |
| `closed_states` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, numbers: Iterable[int]) -> ClosedStates` | `issues/` の文書の片付けのために、番号をまとめた一覧の照会で開閉を読む。コピーを読まず、置き換えない（仕様は「`issues/` の文書の片付け」） |
| `with_closed` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, raw: Mapping[str, Any]) -> dict[str, Any]` | `to_ticket` の辞書の `is_closed` が `None` なら、`status_id` を `Client.statuses`（1 プロセスに 1 回）と照らして決めた値を入れて返す。`None` でなければそのまま返す（上の「閉じているかは、`read.with_closed` の 1 か所で決める」） |

`Ticket` は、`adapters/redmine.to_ticket` が返す辞書から `core/tracker.Ticket.of` が組み立てる。題・本文・状態・`is_closed`・`closed_on`・プロジェクトの ID を持つ。加えて、`updated_on` と、注記と履歴の並び（履歴の番号・利用者・時刻・`details`）を持つ。最後の履歴の番号は、本文の更新の境目に使う（設計書の「人の編集との重なり」）。

コピーの書き込みは、同じ番号のファイルを一時ファイルからの置き換えで行う。2 つの前景のコマンドが同時に読んでも、どちらかの読んだ内容が残るだけで、壊れたファイルは残らない。

### 関数の仕様（`write.py`）

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ident_of` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext, target: str, op: str, origin: str) -> str` | 設計書の「書き込みの識別子」のハッシュを返す |
| `update_body` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext, number: int, description: str, read: Ticket) -> WriteResult` | 本文を送り、`include=journals` で 1 回読み直して一致を確かめる。`read.last_journal_id` より後の本文の変更の履歴のうち、`new_value` が送った本文と同じ最後の 1 件を NDF の今回の更新とし、それ以外の本文の変更があれば結果の `overwritten` にその履歴の番号・利用者・時刻を入れる。今回の更新が見つからなければ `overwritten` を「確かめられない」にする。結果の `body` に読み直した本文を入れる |
| `check_statuses` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext) -> None` | `Client.statuses` を 1 プロセスに 1 回読み、`done`・`rejected` の `is_closed` が真、`reopen` が偽でなければ `ConfigError` |
| `allowed_fields` | `domains/tickets/write.py` | 新設 | `(op: str, fields: Mapping[str, Any], source: str) -> dict[str, Any]` | 操作ごとの許可の表（`FIELDS`）と、操作が自分で決める名前（`OWNED`）で照らす。表に無い名前と `OWNED` の名前は、渡した経路（`--file`・`--note-file`・下書き・`--field`）を示して `WriteError("field")` |
| `note` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext, number: int, kind: str, text: str, origin: str, resend: bool = False) -> WriteResult` | 識別子を決め、書き込みの記録を見て、注記を書いて読み直す。読み直しで見えなければ「結果不明」 |
| `set_status` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext, number: int, which: str, origin: str, notes: Optional[str] = None, fields: Mapping[str, Any] = {}, resend: bool = False) -> WriteResult` | `check_statuses` の後に今の状態と履歴を読む。前提（設計書の「操作ごとの書き方」）に合えば `status_id` と理由の注記を 1 回の更新で送る。理由の注記は `origin` から識別子を決めて書き込みの記録に行を足し、同じ `ndf-id` の注記が既にあれば送らない。状態が既に送る先なら、理由の注記だけを送る。読み直しで、状態の ID と `is_closed` と理由の注記を別々に確かめ、結果に分けて返す |
| `edit_human` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext, number: int, human: str, since: int) -> WriteResult` | `include=journals` で読み、`since` より後に本文を変えた履歴があれば書かずに `WriteError("conflict")`。無ければ、`human` の目印の行 `<!-- ndf-block -->` の位置に今の NDF のまとまりを戻した本文を作り（目印の行が無ければ末尾、2 つ以上なら `WriteError("invalid")`）、`update_body` と同じく送って読み直し、上書きの報告を返す。NDF のまとまりの中身は変えない |
| `set_attrs` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext, number: int, attrs: Mapping[str, Any]) -> WriteResult` | 対象バージョン・親チケットを、今の値と違うときだけ送り、読み直す |
| `create` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext, fields: Mapping[str, Any], origin: str, resend: bool = False, keep_last: Optional[str] = None) -> WriteResult` | `allowed_fields` で照らし、`project_id` を設定のプロジェクト（`read.project_id`）にする。識別子を決め、書き込みの記録を見て起票し、返った番号のチケットで送ったすべての項目を確かめる |
| `resolve_unknown` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext, row: WriteRow) -> Optional[WriteResult]` | 結果の分からない起票か注記を識別子で探す（設計書の「結果の分からない送信」）。見つかれば反映済みの結果、見つからなければ `None` |
| `save_draft`・`load_draft` | `domains/tickets/write.py` | 新設 | `(ctx, ident, fields) -> None`・`(ctx, ident) -> Mapping[str, Any]` | 反映済みにならずに止まった起票と注記（理由の注記を含む）の、送ろうとした項目と値を残す・読む。止まった理由は問わない（接続の失敗・401・403・404・422・5xx・無応答・結果不明・読み直しの不一致・`no_key`・`no_endpoint`） |

`note` と `create` は、識別子ごとのロック（`writes-<識別子>.lock`）を取り、次の順で進める。反映済みにならずに止まるときは、どの手順で止まっても、止まる前に `save_draft` で下書きを残す。`client_of` が `no_key`・`no_endpoint`・`endpoint_mismatch`・`endpoint_from_project` で接続の前に止まるときも同じである。

1. 書き込みの記録の同じ識別子の最後の行を読む。反映済みなら、送らずにその結果を返す
2. 起票で最後の行が「作成済み・未確認」なら、`resend` によらず POST しない。行の番号のチケットを読み直し、違う項目を `Client.update` で直して確かめ直す。すべて一致すれば「反映済み」、確かめられない項目が残れば同じ状態の行を足して、番号とその項目を返して止まる
3. 最後の行が送信中か結果不明なら `resolve_unknown` を呼ぶ。見つかれば反映済みの行を足して返す。見つからず `resend` が偽なら、下書きを残して `WriteError("unknown")` で止まる
4. 「送信中」の行（識別子・操作・宛先・内容のハッシュ・送る Redmine の利用者の ID・時刻）を足す。送る利用者の ID は `read.current_user` で読む
5. 送る。`on_send` が呼ばれる前の失敗と、401・403・404・422 の応答は「失敗」、呼ばれた後の無応答・5xx・番号の無い成功の応答は「結果不明」の行を足して止まる。どちらで止まるときも下書きを残す。起票の応答で番号を受け取ったら、読み直す前に、その番号を持つ「作成済み・未確認」の行を足す（読み直しの前に止まっても、打ち直しで POST しない）
6. 読み直す。すべて一致すれば「反映済み」と結果の番号の行を足す。起票で違う・確かめられない項目があれば「作成済み・未確認」のまま、番号とその項目を返して止まる。注記で同じ `ndf-id` が見えなければ「結果不明」の行を足して止まる。止まるときは下書きを残す

`update_body`・`set_attrs` と、`set_status` の状態の値は、書き込みの記録を使わない。送る前に読んだ値と同じなら送らないので、打ち直しても 2 回は変わらない。`set_status` の理由の注記は、上の 1・3〜6 の手順を `note` と同じく通す。

### 関数の仕様（`cli.py`）

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `main` | `domains/tickets/cli.py` | 新設 | `(argv: Sequence[str]) -> int` | 設計書の「コマンド」の表のサブコマンドを受け、結果 JSON を出す |
| `_show`・`_edit` | `domains/tickets/cli.py` | 新設 | `(ctx, args) -> int` | `_show` は本文を `split_body` で分け、`before`・目印の行 `<!-- ndf-block -->`・`after` をつないだ人の文と、最後の履歴の番号を返す。`split_body` の `sections`（NDF のセクションの中身）は項目 `sections` で、チケットの `created_on`・`closed_on`・親チケット、状態・トラッカー・優先度・対象バージョンの ID と名前もそのまま返す。`_edit` は `--file` の文と `--since` を `write.edit_human` へ渡す |
| `_list` | `domains/tickets/cli.py` | 新設 | `(ctx, args) -> int` | `read.ticket_list` に `project_id`（`read.project_id`）・`status_id`（`--state` の `open`・`closed`・`*`）・`--parent` の `parent_id` を渡して全ページ読む。チケットごとに番号・題・`split_body` の人の文・状態・トラッカー・対象バージョン・優先度（どれも ID と名前。`to_ticket` の `*_id` と `*_name`）と親チケットを返す。コピーは読まず置き換えない。キーが無ければ `no_key` で止まる |
| `_parent` | `domains/tickets/cli.py` | 新設 | `(ctx, args) -> int` | `write.set_attrs(ctx, 子, {"parent_issue_id": 親か None})` を呼び、結果を返す |
| `_create`・`_status`・`_note` | `domains/tickets/cli.py` | 新設 | `(ctx, args) -> int` | 内容のファイルか `--draft` の下書きを読み、`--field` の項目と合わせて、経路の名前を付けたまま `write.create`・`write.set_status`・`write.note` へ渡す。許可の表はここで当てない（`write.allowed_fields`）。`--draft` の下書きの操作の種類と宛先が、サブコマンドと番号に合わなければ止まる。`_note` は、`write.note` の `kind` を `--kind` から決める。受けるのは `NOTE_KINDS`（`retro`・`origin`）だけで、ほかの値は送らずに引数の誤り（終了コード 2）で止まる。`origin` は `<kind>:<--key の値>` にする。`--draft` では `kind` と `origin` を下書きから読み、`--kind` か `--key` を渡して下書きと違えば止まる |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `client_of` | `RedmineError("no_key")` | キーを持たないプロセス | `held_key()` | 呼び出し元へ返す | `REDMINE_API_KEY` と、キーを入れて起動した会話で工程を進めること。終了コード 2 | 接続しない |
| `client_of` | `RedmineError("no_endpoint" / "endpoint_mismatch")` | `REDMINE_URL` が無い・設定の `url` と違う | `client_of` | 呼び出し元へ返す | `REDMINE_URL` と、比べた 2 つの値。終了コード 2 | 接続しない。利用者が `REDMINE_URL` か設定を確かめて打ち直す |
| `client_of` | `RedmineError("endpoint_from_project")` | プロジェクトの `.claude/settings*.json` の `env`、またはプロジェクトの `.codex/config.toml` の `shell_environment_policy.set` が接続を変える変数を定義している | `client_of` | 呼び出し元へ返す | そのファイルのパスと変数の名前と、その変数を利用者のシェルか `~/.claude/settings.json`・`~/.codex/config.toml` に置く案内。終了コード 2 | 接続しない。ファイルから定義を外すか、信頼できない作業ツリーなら使わない |
| `set_status` | `ConfigError` | 状態の ID が無い・`is_closed` が設定の役目と合わない | `check_statuses` | 送らずに止める | 設定の項目名と、その ID の `is_closed` | 設定を直して打ち直す |
| `create`・`set_status` | `WriteError("field")` | 許可の表に無い名前・操作が決める名前を、どれかの経路で渡した | `allowed_fields` | 送らずに止める | 断った名前・渡した経路・許可の表 | 名前を直して打ち直す |
| `read_copy` | `CopyUnavailable` | コピーが無い | ファイルの有無 | 呼び出し元へ返す | キーを持つ会話で打つ `ndf tickets show <番号>` | 読み直した後に打ち直す |
| `ticket` | `RedmineError("auth" / "forbidden" / "not_found")` | 401・403・404 | アダプター | `drop_copy` の後に呼び出し元へ返す | HTTP の状態とチケット番号 | 権限を直して打ち直す |
| `note`・`create` | `WriteError("unknown")` | 結果の分からない 1 件が探しても見つからない・探し切れない・利用者が変わった | `resolve_unknown` | 止める | 探した範囲・下書きの識別子と、Redmine を確かめた後に打つ `--resend` | `--resend` で送り直せる |
| `note`・`create`・`set_status` | `WriteError("rejected", errors)` | 422 | アダプター | 下書きを残して止める | Redmine が返した `errors` の文と下書きの識別子と、操作ごとの打ち直しの案内（設計書の「コマンド」） | 起票と状態の変更は `--draft` と `--field` で値を足して、注記は原因を直して `--draft` で打ち直す |
| `create` | `WriteError("unconfirmed", number, fields)` | 番号を受け取ったが、読み直しで違う・確かめられない項目がある | 読み直し | 「作成済み・未確認」を記録して止める（成功と記録しない） | 起票した番号と項目の名前 | 打ち直しは POST せずに直して確かめ直す |
| `note` | `WriteError("unknown")` | 成功の応答の後の読み直しで、同じ `ndf-id` の注記が見えない | 読み直し | 「結果不明」を記録して止める | 宛先と識別子 | 打ち直しで探す（「結果の分からない送信」） |
| `update_body`・`set_status`・`set_attrs` | `WriteError("mismatch", fields)` | 読み直しで違う（204 で状態が変わらない場合と、`is_closed` が送った状態の役目と合わない場合を含む） | 読み直し | 止める（成功と記録しない） | 対象と、反映されていない項目 | 原因を直して打ち直す |
| `note`・`create`・`set_status` の理由の注記 | `RedmineError`（接続の失敗・401・403・404・5xx・無応答） | 接続・権限・宛先・サーバー | アダプター | 下書きを残して止める（成功と記録しない） | HTTP の状態か時間の上限の秒と、チケット番号・下書きの識別子 | 原因を直して `--draft <識別子>` で打ち直す |
| `note`・`create` | `LockTimeout` | 同じ識別子をほかの処理が書いている | `writes-<識別子>.lock` | 止める | 待った秒 | 打ち直せる |
| `update_body` | 上書きの報告 | 読んでから書くまでの間に別の利用者が本文を変えた | 読み直しの履歴 | 書き込みは成功として続け、結果に `overwritten` を出す | 上書きした履歴の番号・利用者・時刻と、Redmine の履歴から戻す案内 | 自動では戻さない（設計書の「人の編集との重なり」） |
| `edit_human` | `WriteError("conflict")` | `show` の後に本文を変えた履歴がある | 書く前の読み取りの履歴 | 書かずに止める | 本文を変えた履歴の番号・利用者・時刻と、`show` から読み直す案内。終了コード 2 | 読み直して直し、打ち直す |
| `_create`・`_status`・`_note` | 断る | `--draft` の下書きの操作の種類か宛先が合わない | 下書き | 止める | 下書きの種類と宛先 | 合うサブコマンドで打ち直す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `--field` の許可の表 | 定数（操作 → 名前の集合） | `domains/tickets/write.py` の `FIELDS` | 設計書の「`--field` で足せる項目」の表 |
| 操作が自分で決める名前 | 定数（操作 → 名前の集合） | `domains/tickets/write.py` の `OWNED` | 起票は `project_id`・`subject`・`description`・`parent_issue_id`、状態の変更は `status_id`・`notes`、注記は `notes` |
| 接続を変える変数 | 定数（名前の集合。大文字と小文字を区別せずに照らす） | `domains/tickets/read.py` の `PROJECT_FORBIDDEN_ENV` | `REDMINE_URL`・`HTTPS_PROXY`・`HTTP_PROXY`・`ALL_PROXY`・`SSL_CERT_FILE`・`SSL_CERT_DIR` |
| 設定の検査でたどらないディレクトリ | 定数（名前の集合） | `domains/tickets/read.py` の `SCAN_SKIP_DIRS` | `.git`・`node_modules`・`.venv`・`venv`・`__pycache__`・`.tox`・`.nox`・`.mypy_cache`・`.pytest_cache`・`.ruff_cache`・`site-packages`。どれも依存か生成物の置き場で、利用者が会話を始める場所ではない（設計書の「設定」の実測） |
| `ndf tickets note` が受ける注記の種類 | 定数（名前の集合） | `domains/tickets/cli.py` の `NOTE_KINDS` | `retro`・`origin`（理由の注記の `close` は `status` だけが、確認の表を残す注記の `acceptance-table` は `acceptance_prune` だけが書く） |
| 起票の探索のページの上限 | 設定値 | `contracts/limits/redmine.request.json` | 5 ページ |
| 保存先の行 | 表の値 | `contracts/domains/ndf-files.json` の `tickets-root` | `state-root` の下の `tickets/` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `update_body` の手元のロック | `core/issue_body.py` の `BodyLocks`・`rewrite` | `sed -n 1,140p src/ndf/core/issue_body.py` | 使う。GitHub と同じロックの中で読んで書く |
| 識別子ごとのロック | `filelock`（今の依存）と `limits.seconds("locks.append")` | `grep -rn FileLock src/ndf` | 使う |
| 書き込みの記録の追記 | `adapters/launch_records.py` の `write_row`・`whole_rows` | `grep -n "^def " src/ndf/adapters/launch_records.py` | 使う（関数は変えずに呼ぶ） |
| `create` の重複の判断 | 今の `out-of-scope` の手順（AI が検索の結果を読んで決める） | `plugins/ndf/skills/out-of-scope/SKILL.md` | 同じ形にする（決定 12）。`write.py` は判断しない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `client_of` | キーがあれば、`REDMINE_URL` へつなぐ `Client` を作る。設定の `url` が無くても作る | 末尾の `/` だけが違う `url` と `REDMINE_URL` は同じとみなす | `NDF_AI_CHILD` のある環境でキーが無く、接続のリクエストが 0 件。停止理由にキーの値が出ない。`REDMINE_URL` が無い、または設定の `url` と違うと、リクエストが 0 件のまま止まる。検査の範囲のどれかの `.claude/settings.json`・`.claude/settings.local.json` の `env` に、`REDMINE_URL`・`HTTPS_PROXY`・`https_proxy`・`HTTP_PROXY`・`ALL_PROXY`・`SSL_CERT_FILE`・`SSL_CERT_DIR` のどれかがあると、値によらずリクエストが 0 件のまま止まる。今の作業ディレクトリの上に無いサブディレクトリと、`.worktrees/` の下の別の作業ツリーだけに置いたファイルでも、`CLAUDE_PROJECT_DIR` の無い環境で止まる。同じ範囲の `.codex/config.toml` の `[shell_environment_policy]` の `set` にこれらがあっても同じく止まる。`.claude/settings.json` がリポジトリの外のファイルへのシンボリックリンクのとき、`.claude` か `.codex` のディレクトリがシンボリックリンクのときも、解決先にこれらがあれば止まる。壊れた TOML と、解決先の無いリンクは飛ばす。`.git` の中と `SCAN_SKIP_DIRS` の名前のディレクトリの中は読まない。シンボリックリンクのディレクトリ（`.claude`・`.codex` 以外）の先はたどらない |
| `context_of` | 作業ディレクトリを渡すと、上へたどって `.git` のファイルを持つディレクトリを作業ツリーの根にする。共通管理ディレクトリの `worktrees/*/gitdir` からメインディレクトリの外の作業ツリーを `scan_roots` に入れる | `.git` が見つからないと作業ディレクトリを根にする。サブモジュールの中で打つと、`upward_dirs` に外側の作業ツリーの根が入り、外側の作業ツリーは `scan_roots` に入らない。`--separate-git-dir` の `main`（`.git` がファイル）でも、共通管理ディレクトリの `worktrees/` から外の作業ツリーを入れる。`gitdir` の値が相対パスでも、管理領域を起点に解いて外の作業ツリーを入れる。`upward_dirs` に `~/.claude` の持ち主のホームディレクトリがあっても、`~/.claude/settings.json` は読まない | git のプロセスを起動しない |
| `client_of`（範囲） | メインディレクトリの外の作業ツリー A の `.claude/settings.json` に `HTTPS_PROXY` があると、メインディレクトリや別の作業ツリーで打っても接続せずに止まる | サブモジュールの中で打ち、作業ディレクトリから上にある外側の作業ツリーの根の `.codex/config.toml` に `SSL_CERT_FILE` があると止まる。外側の作業ツリーの、作業ディレクトリの上に無いサブディレクトリの設定は読まない | 利用者の `~/.claude/settings.json` の `HTTPS_PROXY` では止まらない |
| `read_copy` | 今の接続先のコピーを返す | — | コピーが無いと `CopyUnavailable`。接続先を変えると旧接続先のコピーを読まない |
| `_list` | 開いたチケットを 250 件、3 ページで読み、本文・トラッカー・対象バージョン・親チケットつきで返す。トラッカー・優先度・対象バージョン・状態は ID と名前を持つ。一覧のリクエストに `project_id` と `subproject_id=!*` がある（応答の中身では絞らないので、確かめるのはリクエストだけ） | `--parent` で子だけ、`--state all` で閉じたものも返す | キーが無いとリクエスト 0 件で `no_key`。コピーを書かない |
| `_parent` | 親を変えて読み直す。`--none` で外す | 今の親と同じなら PUT が 0 件 | 読み直しで違えば `mismatch` |
| `ensure_copies` | 工程の開始より後のコピーがあれば GET が 0 回 | 同じ工程で子を 3 回起動しても GET は 1 回。書いた後の呼び出しでも GET は 0 回（書く関数の読み直しでコピーが置き換わっている） | 工程の開始より前のコピー・404 の後は読み直す |
| `update_body` | NDF のセクションだけが変わった本文を送り、読み直しで一致する。結果に読み直した本文が入る | CRLF で返る本文も一致にする。同じアカウント・同じ秒の別の本文の変更も `overwritten` に出る | 境目の後に別の本文の変更の履歴があると `overwritten` が出る |
| `note`・`create`（下書き） | 反映済みになると下書きが消える | — | 接続の失敗・401・403・404・422・5xx・無応答・結果不明・読み直しの不一致・キーが無い、のどれで止まっても下書きが残る |
| `note`・`create` | 初回は探索の GET が 0 回で送る | 反映済みの記録があれば送らずに結果を返す。結果不明の後の打ち直しで見つかれば 1 件のまま | 見つからなければ送らずに止まり、`--resend` で送る。キーの利用者が変わると見つからなくても送らない。5 ページで終えられなければ止まる。成功の応答の後に注記が見えなければ「失敗」でなく「結果不明」 |
| `create`（作成済み・未確認） | 番号を受け取った後の読み直しで違う項目を、打ち直しで更新して反映済みにする | 読み直しの前にプロセスが止まっても、打ち直しで POST しない | `--resend` でも POST しない。`--field` の `custom_fields` が読めなければ反映済みにしない |
| `with_closed` | 応答の `status.is_closed` があればその値を使い、状態の一覧を読まない | `status.is_closed` の無い応答で、閉じた状態の ID のチケットが閉じていると読まれる。`read.ticket`・`ticket_list`・`closed_states` と `set_status` の読み直しのどれでも同じ値になり、状態の一覧の GET は 1 プロセスに 1 回 | 状態の一覧に無い ID は、`closed_states` で読めなかった番号、ほかで `unknown_status` |
| `set_status` | 開いたチケットを完了にし、状態の ID と `is_closed` と理由の注記を別々に確かめる | 既に閉じていれば送らない。状態だけ反映された後の打ち直しで、理由の注記だけを 1 件送る。`status.is_closed` を返さない Redmine でも、完了の後の読み直しが反映済みになり、閉じたチケットの開き直しが送られる | 204 で状態が変わらなければ `mismatch`。完了の後に `is_closed` が偽なら `mismatch`。`reopen` に閉じた状態の ID を設定すると `ConfigError` |
| `edit_human`・`_show` | `show` の本文を直して `edit` すると、人の部分だけが変わり、NDF のまとまりは同じ位置に同じ中身で残る。`show` の結果の `sections` に `## 進行` が入り、`created_on`・`closed_on` が返る | 目印の行が無い本文ではまとまりが末尾に置かれる | `show` の後に人が本文を変えていると、書かずに `conflict`。目印の行が 2 つで `invalid` |
| `allowed_fields` | 表の名前を通す | `--file`・下書き・`--field` のどれから来ても同じ結果 | `is_private`・`deleted_attachment_ids`・`project_id`・`status_id` を、どの経路でも断る |
| `_note` | `--kind retro --key <コメントの識別子>` で書いた注記が種類 `retro` のまとまりで包まれ、その注記で `close_release._retro_after` が真になる | 同じ `--kind` と `--key` で打ち直すと送らずに前の番号を返す。`--key` だけを変えると新しい注記を書く。`--kind origin` で、由来のチケット番号が同じで範囲外の項目の短い名前が違う 2 件は、同じチケットへ別の注記として 2 件書かれる | `--kind close`・表に無い種類・`--kind` の無い `--file` は、リクエストが 0 件のまま止まる。`--draft` と違う `--kind` を渡すと止まる |

テストは `RequestOptions.transport` に差し替えの転送（`TracingTransport`）を渡し、実際のサーバーへ接続しない（受け入れ条件 25）。

## 本文の保存先（`core/issue_body.py`）

満たす決定: 決定 9・10、受け入れ条件 4・5・10、不変条件 I6

分け方の理由: 決定 9 のとおり、工程の記録は GitHub と同じくチケットの本文のセクションに書く。Redmine の実装は、今の `BodyStore` の `read`・`write` を保ったまま足す。そうすると、進捗記録を書く呼び出し側（`progress/records.py` など）は管理先を判定せずに済む（決定 2）。本文の NDF のセクションの形（目印・エスケープ・人が書いた部分との分け方）は、このモジュールの関数にまとめる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `RedmineBodies.read` | `core/issue_body.py` | 新設 | `(self, number: int) -> str` | `TicketIO.ticket` で読んだ本文を `split_body` で分け、`join_body` で GitHub の本文と同じ形の文にして返す |
| `RedmineBodies.read_many` | `core/issue_body.py` | 新設 | `(self, numbers: Iterable[int]) -> dict[int, Optional[str]]` | 番号ごとに `read` と同じ文を返す。番号の順に並べ、Redmine に無いチケット（404）は `None` |
| `RedmineBodies.write` | `core/issue_body.py` | 新設 | `(self, number: int, body: str) -> Written` | 受け取った文を、直前の `read` の人が書いた部分と NDF のセクションに分け、NDF のセクションを包み直した本文を `TicketIO.update_body` で書く。返す `Written` は、読み直した本文を `read` と同じ形にした文（`body`）と、`WriteResult.overwritten` を持つ |
| `BodyStore.write` | `core/issue_body.py` | 変更 | `(self, number: int, body: str) -> Optional[Written]` | Protocol の戻り値を変える。`GitHubBodies.write` は今のとおり `None` を返す |
| `rewrite` | `core/issue_body.py` | 変更 | 変えない（戻り値の `Rewritten` に `overwritten: tuple[Overwrite, ...] = ()` を足す） | `store.write` が `Written` を返したら、その `body` を書いた後の本文として、`rewrite` の引数 `verify`（書いた後の本文を確かめる関数）に当て、`store.read` で読み直さない（GET を増やさない）。`overwritten` を `Rewritten` に集めて返す。`None` なら今のとおり読み直す |
| `split_body` | `core/issue_body.py` | 新設 | `(description: str) -> SplitBody` | 本文を、まとまりの前の人の文（`before`）・NDF のまとまりの中身（`sections`）・まとまりの後ろの人の文（`after`）に分ける。まとまりは位置を問わず、同じ乱数の開始と終了の目印がそろうものを探す。2 つ以上あれば最後のものを使い、ほかは `before` に含める。無ければ `before` が本文の全体で、`sections` と `after` は空 |
| `join_body` | `core/issue_body.py` | 新設 | `(split: SplitBody) -> str` | `before` と `after` をつないだ人の文の後ろに、区切りの行（`<!-- ndf-sections -->`）と NDF のセクションの中身を並べる（`read` が返す形） |
| `encode_block`・`decode_block` | `core/issue_body.py` | 新設 | `(text: str, kind: str) -> str`・`(text: str) -> Optional[Block]` | 中身をエスケープし、種類と乱数の目印を付けて `<pre>` で囲む・取り出す |
| `id_line` | `core/issue_body.py` | 新設 | `(ident: str) -> str` | 起票と注記の末尾に書く `ndf-id` の行を返す |
| `with_id_line` | `core/issue_body.py` | 新設 | `(body: str, ident: str, keep_last: Optional[str] = None) -> str` | 本文の末尾に `ndf-id` の行を足す。`keep_last` の行（cross-review の指摘の目印）で本文が終わるときは、その行の前に入れる |
| `body_store` | `core/issue_body.py` | 新設 | `(main: Path, io_of: Callable[[Path], TicketIO]) -> BodyStore` | `kind_of` が `redmine` なら `RedmineBodies(io_of(main))`、そのほかは `GitHubBodies` を返す |

今の `core/` は `domains/` を import しない。そのため、`RedmineBodies` は `domains/tickets` を直接読まず、`core/issue_body.py` に置く Protocol `TicketIO` を受ける。`TicketIO` は 2 つの関数を持つ。1 つは `ticket(number) -> Ticket`（`read.ticket`）である。もう 1 つは `update_body(number, description, read) -> WriteResult`（`write.update_body`）である。実装は `domains/tickets/__init__.py` の `ticket_io(main)` である。`domains/` の呼び出し側は `body_store(main, tickets.ticket_io)` と呼ぶ。`progress/` の呼び出し側は `domains/tickets` を読めない。そのため、差し込まれた口を通して `body_store(main, tickets_port.ticket_io)` と呼ぶ（「工程の記録と差し込み」の「チケットの読み書きの口」）。

**`write` が受け取る文は、`join_body` の区切りの行で分ける。** 呼び出し側の `change` は、`read` が返した文の NDF のセクション（`## 進行` など）を差し替えるか、末尾に足す。区切りの行より前は人が書いた部分で、`read` のときと同じでなければならない。同じでなければ、`write` は書かずに `ValueError` を投げる（呼び出し側が人の部分を変えたことになるため。棚卸しの本文の訂正は、人の部分を変える専用の関数 `issues_redmine.edit_body` で行う）。区切りの行の後ろが NDF のセクションで、`encode_block` で包み直す。送る本文は、`read` のときの `before`・包み直したまとまり・`after` の順につなぐ。まとまりが無かった本文では `after` が空なので、末尾に足すことになる。

**`BodyStore` に `read_many` を足し、複数のチケットを読む呼び出し元は `body_store` を通す。** 今の `progress/units_criteria.py` は、`GitHubBodies(...).read_many` を直に呼ぶ。呼ぶのは `count_sprint_criteria`（95 行）と `all_recorded`（134 行）である。`domains/loop/acceptance.py` も同じである。`redmine` でこのまま残すと、同じ番号の GitHub の Issue を読んでしまう。そこで `BodyStore` の Protocol に `read_many` を足し、3 か所を次のように置き換える。

| 箇所 | 置き換えた後 |
| --- | --- |
| `units_criteria.count_sprint_criteria`（`legacy-refactor` の条件の数。工程「実装」の `read_units` と `units_invoke.py` の 180 行が呼ぶ） | `body_store(main, tickets_port.ticket_io).read_many`。今の引数 `(g, remote, issues)` には `main` が無いので、`(g: Git, remote: str, issues: Sequence[int], main: Path)` にし、2 か所の呼び出し元が `places.main_dir(root)` を渡す |
| `units_criteria.all_recorded`（スプリントの PR の前の全件確認） | `tickets_port.acceptance_bodies`。確認の表は、キーの無い worker の手元の記録も重ねて数えるため（「受け入れ条件・完了・クローズ」） |
| `domains/loop/acceptance.read_bodies` | `body_store(main, tickets.ticket_io).read_many` に、手元の記録を重ねる（同上） |

**今の `core/issue_body.rewrite` は、`redmine` でも同じ流れで使う。** 番号ごとのロック（`BodyLocks`）の中で `read` し、`change` を当て、変わったときだけ `write` する。GitHub と同じロックなので、同じチケットへの別の工程の記録が、古い内容を土台にして先の進捗を消すことは無い。`rewrite` の引数 `verify` は、書いた後の本文に当てる。Redmine では、`write.update_body` が書いた後に `include=journals` で読み直している。その本文を `Written.body` で返すので、`rewrite` はもう 1 回読まない。

**上書きの報告は、工程のコマンドの結果まで運ぶ。** `RedmineBodies.write` が返す `overwritten` は、`rewrite` の `Rewritten.overwritten` に入る。`rewrite` を呼ぶ側は、上書きが空でなければ、工程の結果の JSON の `overwritten` にチケット番号・履歴の番号・利用者・時刻を足す。進捗記録で呼ぶ側は、`progress/records.py` である。受け入れ条件の確認の表とクリーンアップの記録で呼ぶ側は、`domains/loop/acceptance.py`・`domains/records/cleanup_stage.py` である。棚卸しで呼ぶ側は、`issues_redmine.edit_body` である。呼ぶ側の振り分けは、計画の作業 5（`rewrite` と `Rewritten`）と作業 8・9・11（呼ぶ側）に分ける。

- `RedmineBodies.write`
  - 事前条件: 同じロックの中で、直前に同じ番号の `read` を呼んでいる
  - 事後条件: 人が書いた部分は `read` のときのまま送られる。戻り値の `body` は書いた後に読み直した本文で、`overwritten` は設計書の「人の編集との重なり」の結果
  - 副作用: `write.update_body` による Redmine への書き込み

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `RedmineBodies.read` | `CopyUnavailable` | キーを持たないプロセスでコピーが使えない | `read_copy` | 呼び出し元へ返す | キーを持つ会話で打つ `ndf tickets show <番号>` | 読んだ後に打ち直す |
| `RedmineBodies.read` | NDF のセクションを空として返す | まとまりがまだ無い・目印がそろわない（人が書き写した文など） | `split_body` | 既定値で続ける（今の空の本文と同じ） | 無し | — |
| `RedmineBodies.write` | `ValueError` | 区切りの行より前（人の部分）が `read` と違う | `split_body` | 書かずに呼び出し元へ返す | 呼び出し側の誤りとして理由 | 呼び出し側を直す |
| `RedmineBodies.write` | `RedmineError("no_key")` | キーを持たないプロセス | `client_of` | 呼び出し元へ返す | キーを入れて起動した会話で進めること | 前景のコマンドが次に書く |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `RedmineBodies.read`・`RedmineBodies.write`・`body_store` | `core/issue_body.py` の `BodyStore`・`GitHubBodies`・`rewrite`・`BodyLocks` | 関数一覧 | `BodyStore` の形・`rewrite`・ロックを使う。Redmine の読み書きは新設 |
| `encode_block`・`decode_block`・`id_line` | `html.escape`・`secrets.token_hex` | 標準ライブラリ | `html.escape` は `>` と引用符も置き換え、設計書の「`&` と `<` だけ」と違うので使わない。乱数は `secrets` を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `encode_block`・`decode_block` | 書いて読むと元の種類と中身に戻る | 中身に `</pre>`・`&`・目印と同じ行。CRLF の本文 | 乱数か種類の違う開始と終了の目印で `None` |
| `split_body`・`join_body` | 人が書いた部分と NDF のセクションに分け、つなぐと元に戻る | まとまりが無い本文。人が目印を書き写した本文。まとまりの後ろに人が追記した本文（`after` に入る） | — |
| `RedmineBodies.write`（後ろへの追記） | まとまりの後ろに人の追記がある本文で `## 進行` を差し替えると、追記がまとまりの後ろにそのまま残り、まとまりは 1 つのまま | 目印のそろったまとまりが 2 つある本文は、最後のものだけを差し替え、前のものは人の文として残す | 追記を落とすか、末尾に 2 つ目のまとまりを足すと落ちる |
| `rewrite`（`redmine`） | `## 進行` を差し替えた本文を送り、人が書いた部分は変わらない。書いた後の GET が `update_body` の読み直しの 1 回だけ | 2 つの工程が続けて `rewrite` しても、後の方が前の方の進捗を土台にする。`Rewritten.overwritten` に上書きが入る | 人の部分を変えた `change` は `ValueError` |
| `rewrite`（`github`） | 今のとおり書いた後に読み直す | `Rewritten.overwritten` は空 | — |
| `RedmineBodies.read_many` | 番号の順に文を返す | 404 のチケットは `None` | キーが無くコピーも無いと `CopyUnavailable` |
| `body_store` | `redmine` で `RedmineBodies` | `markdown`・未設定で `GitHubBodies` | — |

## API キーの保持（`cli.py`・`adapters/run_log.py`・`domains/relay/`）

満たす決定: 決定 8、受け入れ条件 22、不変条件 I1・I2

分け方の理由: 決定 8 のとおり、`ndf` は起動の直後にキーを環境から取り出すので、子を起動する箇所ごとにキーを外す必要は無い。それでも `session_env.child_env` と `hub.spawn_env` には明示の除外と上書きを足す。利用者のシェルや tmux のグローバル環境から入るキーを止めるためである（設計書の「キーの有無と読み書き」）。`ndf relay run` が起動する会話（最初の会話を含む）へキーを戻す関数は作らない。`ndf relay run` も `ndf` のプロセスなので、`main` の `take_key` で最初の会話の起動の前にキーが環境から外れる。キーを渡すかは利用者の判断に残す（設計書の「人へ残す判断」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `main` | `cli.py` | 変更 | 変えない | 引数を読む前に `redmine.take_key(os.environ)` を呼ぶ |
| `add_secret` | `adapters/run_log.py` | 新設 | `(value: str) -> None` | 環境に無い秘密の値を伏せ字の対象に足す |
| `secret_values` | `adapters/run_log.py` | 変更 | 変えない | 環境の値に加えて `add_secret` で足した値も返す |
| `child_env` | `domains/relay/session_env.py` | 変更 | 変えない | 返す環境から `REDMINE_API_KEY` を外す |
| `spawn_env` | `domains/relay/hub.py` | 変更 | 変えない | 返す環境に `REDMINE_API_KEY=""` を入れる |

- `main`
  - 副作用: `os.environ` の書き換え

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `main` | キーを保持しない | 環境に無い・空文字 | `take_key` | 既定値で続ける（キーを持たないプロセスとして動く） | 無し（Redmine へ接続するコマンドが `no_key` で止まる。`NDF_RELAY_DIR` があれば、停止理由に `ndf relay run` が起動した会話にはキーを渡さないことと `command claude` からの起動を出す） | キーを入れたシェルから `command claude` で起動した会話で打ち直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `add_secret` | `run_log.secret_values` | 関数一覧 | 使えない。環境の値しか見ないので、取り出した値を足す口を新設する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `main`・`add_secret` | 目立つ値のキーが出力・書いたファイル・子の環境と引数に現れない | — | — |
| `child_env`・`spawn_env` | 子の環境にキーが無い。spawn の環境は空文字 | 親の環境にキーが残っていても外す | — |
| `ndf relay run` | 利用者のシェルにキーがあっても、最初の会話と起動し直す会話の環境にキーが無い | — | `NDF_RELAY_DIR` のある環境の `no_key` の停止理由が `command claude` を案内する |

## 工程の記録と差し込み（`progress/`）

満たす決定: 決定 1・2・8・9・13、受け入れ条件 1・2・4

分け方の理由: 決定 1 のとおり番号の型は変えず、`redmine` のリポジトリでは番号をすべてチケット番号として読む。各モジュールは管理先を自分で判定せず、`core/tracker.py` と `core/issue_body.body_store` に聞く（決定 2）。

この節の「差し込み」は、工程が PR やコミットのテンプレート（`contracts/templates/pr.json` など）へ渡す値である。値は、題 `title`・本文のファイル `body_file`・番号 `issue`・参照の接頭辞 `ref_prefix` である。`issue_values` が作る。`redmine` ではチケットの題と本文を差し込みに写さず、PR の題を AI が書き直す。Redmine のチケットは公開の範囲が GitHub と違い、原文をそのまま GitHub へ出すと見える範囲を広げてしまうためである（決定 16）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `issue_values` | `progress/issue_values.py` | 変更 | 変えない（工程の入力 `pr_title` を `inputs` から読む） | `redmine` では GitHub を読まず、チケットの題と本文を差し込みに写さない。`title` は工程の入力 `pr_title`（`ndf progress` の引数 `--pr-title`。AI がチケットの題を書き直した題）にし、無ければ `ValueError` で止める。`ticket_ref_hits` に当たれば止める。`body_file` は `requirements_refs(docs=(), issues, repo, cfg)` の参照の行だけを書いたファイルにする |
| `issue_text` | `progress/issue_values.py` | 変更 | 変えない | `redmine` では呼ばない（`issue_values` が先に分ける）。チケットの題と本文が要る worker はコピーを読む |
| `requirements_refs` | `progress/issue_values.py` | 変更 | `(docs, issues, repo, cfg: Optional[RedmineConfig] = None) -> str` | `cfg` があれば `Refs redmine#<番号>` で参照の行を作り、`cfg.url_public` なら番号ごとのチケットの URL の行も足す。`cfg` が無ければ今のとおり `Refs #<番号>`。呼ぶ `domains/records/requirements_cmd.py` は `kind_of` が `redmine` のときだけ `redmine_config` を渡す |

`progress/command.py`・`run.py`・`records.py`・`invoke.py`・`units_criteria.py` は、モジュールマップに名前だけを置く。シグネチャ・責務・失敗の扱いを変えないためである。置き換えるのは次の箇所である。

- 課題の本文を読み書きするために `GitHubBodies()` を直に作る箇所を `body_store(main, tickets_port.ticket_io)` にする。`units_criteria.py` の 2 か所の `GitHubBodies(...).read_many` は、「本文の保存先」の表のとおり置き換える。`count_sprint_criteria` は、`main` を引数に足して `body_store(...).read_many` にする。`all_recorded` は、`redmine` で `tickets_port.acceptance_bodies` を読む
- **Pull Request の本文は、`redmine` でも `GitHubBodies` のまま書く。** 今の `records.sync_records` は、課題の `## 進行` と PR の `## 通した工程` の両方を、1 つの `BodyStore` に番号を渡して書いている。課題と PR は `_targets` が返し、`BodyStore` は `make(cwd)` が作る。この 1 つを `body_store` に置き換えると、`redmine` では PR の番号と同じ番号のチケットの本文に「通した工程」が書かれ、PR の本文には書かれない。そこで `run.Env.records` の型を、書き先の種類（`issue`・`pr`）から保存先を返す関数（`Callable[[Path], Callable[[str], Records]]`）に変える。種類が `issue` の書き先は、`body_store(main, tickets_port.ticket_io)` に書く。種類が `pr` の書き先は、管理先によらず今の `github_records` の `GitHubBodies` に書く。この種類ごとの保存先は、関数 `tracker_records(cwd: Path) -> Callable[[str], Records]` として 1 つだけ置く。置き場所は `progress/records.py` である。`run.Env.records` の既定値にする
- **承認ゲートの回答と工程の開き直しも、同じ種類ごとの保存先で書く。** 今の `progress/gate/entry.py` の `_cmd_give`（728 行）と `progress/gate/finishing.py` の `_reopen_stage`（135 行。`retry --later` が通る）は、`run.Env` を通さずに `sync_records(..., cwd, github_records)` を直に呼ぶ。このままでは `redmine` で、チケットと同じ番号の GitHub の Issue の本文へ `## 進行` を書き、チケットには書かない。そこで 2 か所とも、`github_records` を `records.tracker_records` に置き換える。種類 `issue` は `body_store(main, tickets_port.ticket_io)`、種類 `pr` は `GitHubBodies` に書く。`github_records` を両方の種類に渡す呼び出しは残さない
- 番号の引数の読み取りを `parse_ref` にする
- **`ndf plan units` の受け入れ条件の数は、`redmine` ではチケットの本文から数える。** 今の `core/plan/cli._criteria_counts` は、エントリポイントが渡す `units_criteria.requirement_counts` を使う。この関数は `None` を返すことがある（要求仕様書を持たない `legacy-refactor`）。そのときは、`_hub(root).nodes(issues, "issue", "body")` で GitHub の Issue の本文を読んで数える。`redmine` でこのまま残すと、同じ番号の無関係な GitHub の Issue の条件数を使うか、「本文を読めない」で止まる。そこで `requirement_counts` は、`redmine` の `legacy-refactor` では `None` を返さない。`body_store(main, tickets_port.ticket_io).read_many` でチケットの本文を読み、`inputs_decide.criteria` で数えて返す。読めない番号は `CriteriaStopped` で止める。`_criteria_counts` は、`tracker.kind_of(root)` が `redmine` なのに `None` を受けたときは、`_hub` を呼ばずに止める。`core/` は `domains/` を読まないので、`_criteria_counts` はチケットを読まない
- `command.py` は引数 `--pr-title <題>` を受け、工程の入力 `pr_title` に持つ（`progress.args.schema.json`）。`redmine` で無ければ工程に入らずに止まる。`invoke.py` は、`redmine` のとき差し込みの値 `ref_prefix` に `redmine` を入れる（`pr.json` が読む。「GitHub に書く参照」）。`progress/units_invoke.py` も `issue_values` を呼ぶが、分ける処理は `issue_values` の中にあるので変えない
- `run.py` が工程に入るときに、工程の開始の時刻を手元の進行の状態に記録する。`redmine` なら、`invoke.py` が子を起動する前に `tickets_port.ensure_copies(main, numbers, since=<工程の開始>)` を呼ぶ。これで対象のチケットのコピーをそろえる。同じ工程の中で子を何度起動しても、401・403・404 の後を除いて読み直さない。書いた後は、書く関数の読み直しでコピーが新しくなっている（設計書の「チケットのコピー」）
- **工程 `振り返り` では、worker の結果の `retro_url` から、対象のチケットごとに指す注記を書く（設計書の「振り返りの記録」）。** `progress/records.py` に、関数 `retro_notes` を足す。シグネチャは `retro_notes(main: Path, numbers: Sequence[int], pr: int, url: str) -> list[WriteResult]` である。`WriteResult` は `core/tracker` の型である。`url` が `https://github.com/<このリポジトリ>/pull/<pr>#issuecomment-<識別子>` の形でなければ（別の PR のコメントを含む）、書かずに止まる。形が合えば、番号ごとに `tickets_port.note(main, number, "retro", "振り返り: <url>", origin="retro:<識別子>")` を呼ぶ。実装は `write.note` である。`run.py` は、`振り返り` の工程の worker の結果を受けた後に、`redmine` なら `retro_url` を手元の進行の状態に残してから `retro_notes` を呼ぶ。`RedmineError("no_key")` なら書かずに続け、次の前景のコマンドが、残った URL から工程の記録と同じく書き直す。`retro_url` が無ければ、注記を書かずに工程を止め、worker が振り返りの全文を PR のコメントへ投稿していないことを停止理由に出す。`redmine` で文脈に `pr` が無ければ、`run.py` は工程 `振り返り` の worker を起動する前に止まる。`github` では `retro_url` も `pr` も求めず、今のとおり進める
- NDF が起動した AI の結果に、書き込みの案（書き先・題・本文・由来の鍵）があれば、起動したコマンドは自分では書かず、結果に案をそのまま載せて前景の会話の AI へ返す。前景の会話の AI は、範囲外の起票の手順（`out-of-scope` の Skill）で書く。その手順では、`ndf tickets search` で探す。重複があれば `ndf tickets note <重複先> --kind origin --key <元のチケット番号>-<範囲外の項目の短い名前>` で由来の注記を書く。無ければ `ndf tickets create` を打つ。由来の注記の `--key` は起票の `--key` と同じ値にし、同じ重複先へ別の項目を足すときに別の注記になるようにする。案を検索なしで `write.create` へ渡す経路は作らない（決定 12）。この結果の形は、今の `out-of-scope` の Skill が返す案と同じ項目にする


### チケットの読み書きの口（`progress/tickets_port.py`）

`progress/` は `domains/` を import できないので、progress がチケットを読み書きする箇所は、次の関数だけを通す。各関数は、`__main__.py` が `set_tickets` で注入した実装（`domains/tickets/progress_port.py`）へ同じ引数で渡す。注入されていなければ `TicketsMissing` を投げ、工程は `invalid` で止まる（停止理由に「Redmine の読み書きの部品が差し込まれていない」）。`github` の経路はこれらを呼ばない。`body_store` は、管理先が `redmine` のときだけ `io_of` を呼ぶ。そのため、`body_store(main, tickets_port.ticket_io)` と書いても `github` では何も呼ばれない。

| 関数 | シグネチャ | 実装（`progress_port`）が呼ぶもの | 呼ぶ progress の箇所 |
| --- | --- | --- | --- |
| `set_tickets` | `(impl: Optional[Tickets]) -> None` | — | `__main__.py`（注入）・テスト（差し替え） |
| `ticket_io` | `(main: Path) -> TicketIO` | `domains/tickets.ticket_io(main)`（中で `context_of(main)`） | `body_store(main, tickets_port.ticket_io)` を作る箇所（`records.tracker_records` の種類 `issue`。これを使う `run.Env.records`・`gate/entry._cmd_give`・`gate/finishing._reopen_stage`。ほかに `command.py`・`run.py`・`invoke.py`・`units_criteria.requirement_counts`・`units_criteria.count_sprint_criteria`） |
| `ensure_copies` | `(main: Path, numbers: Collection[int], since: datetime) -> None` | `read.ensure_copies(context_of(main), numbers, since)` | `invoke.py`（子を起動する前） |
| `note` | `(main: Path, number: int, kind: str, text: str, origin: str) -> WriteResult` | `write.note(context_of(main), number, kind, text, origin)` | `records.retro_notes` |
| `acceptance_bodies` | `(main: Path, issues: Sequence[int]) -> dict[int, str]` | `domains/loop/acceptance.read_bodies(main, issues)`（手元の記録を重ねた本文） | `units_criteria.all_recorded` |
| `flush_pending` | `(main: Path, issue: int) -> Rewritten` | `domains/loop/acceptance.flush_pending(main, issue)` | `records.sync_records`（キーを持つプロセスで工程の記録を書くとき） |

例外の型は、progress から読める層にある。`RedmineError` は `adapters/redmine` に、`WriteError`・`CopyUnavailable` は `core/tracker` にある。そのため、progress は実装の例外をそのまま捕まえる。

**口の関数は `main` だけを受け、作業ツリーの根は実装の側で決める。** 実装（`progress_port`）は、`context_of(main)` を `cwd` を省いて呼ぶ。そのため、作業ツリーの根は `ndf` を打ったプロセスの作業ディレクトリから決まる（「チケットの読み書き」の `context_of`）。`ndf progress` などの工程のコマンドは、作業ディレクトリを変えずに口を呼ぶ。そのため、メインディレクトリの外の作業ツリーで打ったコマンドでも、その作業ツリーの設定が `client_of` の検査に入る。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `issue_text` | `CopyUnavailable` | キーを持たないプロセスでコピーが使えない | `read_copy` | 止める | キーを持つ会話で打つ `ndf tickets show <番号>` | 読んだ後に打ち直す |
| 工程の記録 | `RedmineError("no_key")` | キーを持たないプロセス（バックグラウンドで続く工程など） | `client_of` | その記録を書かずに続ける | 無し。手元の進行の状態は残る | 次の前景のコマンドが、手元の進行の状態から記録を書き直す |
| 工程の記録 | `RedmineError`（401・403・無応答） | 接続・権限 | アダプター | 止める（成功と記録しない） | 理由 | 直して打ち直すと、手元の進行の状態から書き直す |
| `retro_notes` | 止める | `redmine` で `retro_url` が無い、または文脈の `pr` の PR のコメントの URL でない | `run.py`・`retro_notes` | 注記を書かずに工程を止める | 受け取った値と、全文を PR のコメントへ投稿し直すこと | 振り返りの工程を打ち直す（新しいコメントになり、新しい識別子で書く） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `issue_values` | `redmine` で `title` が `--pr-title` の値、`body_file` が参照の行だけで、どちらにもチケットの題と本文が無い。GitHub の呼び出し 0 件 | `github` で今のとおり課題の題と本文。`legacy-refactor` でも `redmine` ではチケットの本文を写さない | `redmine` で `--pr-title` が無い・`#<番号>` を含むと止まる |
| `requirements_refs` | `cfg` を渡すと `Refs redmine#123`。`url_public` なら URL の行も | `cfg` が無ければ今のとおり `Refs #123` | — |
| `units_criteria` の受け入れ条件の読み取り | `redmine` で複数のチケットを `RedmineBodies.read_many` で読む | — | GitHub の `read_many` を呼ばない |
| 工程の記録 | 工程に入るたびに本文の `## 進行` が更新される | 書けなかった記録を、次の前景のコマンドが書き直す | — |
| `_criteria_counts`・`requirement_counts`（`redmine`・`legacy-refactor`） | チケットの本文の受け入れ条件の数を返し、GitHub の読み取り（`_hub(...).nodes`）が 0 件 | `github` では今のとおり GitHub の Issue の本文から数える | `redmine` で `requirement_counts` が `None` を返すと、GitHub を読まずに止まる |
| `retro_notes` | `retro_url` を受けると、対象のチケットごとに `振り返り: <URL>` の 1 行の種類 `retro` の注記が 1 件ずつ書かれ、全文は書かれない | 同じ URL で工程を打ち直しても注記は増えない。振り返りの後にリリースの記録が新しくなり、打ち直しで新しいコメントの URL を受けると、新しい注記が書かれて `_retro_after` が真になる | キーが無いと書かずに URL が手元に残り、次の前景のコマンドが書く。別のリポジトリの URL・形の違う URL・`retro_url` の無い結果では、リクエストが 0 件のまま止まる。`redmine` で文脈に `pr` が無いと worker を起動しない |
| 振り返りの出力の受け渡し（本物の定義を読む） | `redmine` で、実際の `kinds.json`・`result.schema.json`・`context.schema.json`・`stages/retrospective.json` を読み、worker の結果ファイルの `retro_url` が `require_outputs` と `plan_runs.finished` を通って `retro_notes` に届く | `github` で `retro_url` の無い結果が ok のまま通り、注記の書き込みも停止も起きない | 結果 JSON の形か文脈の語彙か工程の `outputs` のどれかに `retro_url` が無いと、incomplete になるか値が捨てられて落ちる |
| `require_outputs`（`optional`） | `optional` の名前が結果ファイルにあれば、形を確かめて `outputs` に載せる | 無ければ欠けにしない | 形の違う値は欠けにする |
| 振り返りの起動指示（`redmine`） | 起動指示の作業の行が、`kinds.json` から読んだ `retrospective` の `summary`（チケットの題を含む原文を書かない公開の制限を含む）と一致する。入力の `pr` が起動指示に載る | — | — |
| `require_outputs` の呼び出し（`_cmd_run`） | `retrospective` の `retro_url` が `optional` として渡る | `kinds.json` に無い種類（`document-rebuild`）と `optional_outputs` を持たない作業（`impl`）で、worker の終了後に例外にならず今のとおりの結果になる | — |
| `tickets_port`（注入） | `__main__.py` を通した起動で、`redmine` の工程の記録・コピーの用意・振り返りの注記・全件確認・手元の記録の書き込みが、注入した実装を通る | `github` では、注入されていなくても今のとおり動き、口の関数が呼ばれない | `redmine` で注入されていないと `invalid` で止まる。`progress/` のモジュールが `ndf.domains` を import すると、今の構造の検査（`checks/rules.json` の `layers`）で落ちる |
| `sync_records` の PR の書き先 | `redmine` で PR を持つ工程を記録すると、`## 通した工程` が GitHub の PR の本文に書かれる | PR の番号と同じ番号のチケットがあっても、そのチケットの本文への PUT と GET が 0 件 | PR の書き先を `body_store` にすると落ちる |
| `gate/entry._cmd_give`・`gate/finishing._reopen_stage`（`redmine`） | 承認ゲートに回答すると、`## 進行` がチケットの本文に書かれる。`retry --later` で工程を開き直しても同じ | 同じ番号の GitHub の Issue の本文への読み書きが 0 件。PR の `## 通した工程` は GitHub の PR の本文に書かれる | `github_records` を渡したままだと落ちる |
| `count_sprint_criteria`（`redmine`・`legacy-refactor`） | 工程「実装」の `read_units` と `units_invoke` の単位の読み取りが、チケットの本文から受け入れ条件を数える | GitHub の `read_many` の呼び出しが 0 件 | 読めないチケットは `CopyUnavailable` で止まり、GitHub を読まない |
| 口を通した設定の検査（作業ツリーがメインディレクトリの外） | — | メインディレクトリの外の作業ツリーを作業ディレクトリにして `tickets_port.ensure_copies` を呼ぶと、その作業ツリーの `.claude/settings.json` の `HTTPS_PROXY` で `endpoint_from_project` になり、リクエストが 0 件 | 作業ツリーの根を `main` にすると落ちる |

## 受け入れ条件・完了・クローズ（`domains/loop/`・`domains/records/`・`domains/release/`・`domains/materials/`）

満たす決定: 決定 9・13、受け入れ条件 5・6・9

この節は、リリースの記録の言葉を次の意味で使う（[release-steps.md](../../plugins/ndf/skills/release/references/release-steps.md)）。

| 言葉 | 意味 |
| --- | --- |
| リリース記録 | 本番へ出した後に、含めた PR の各々へコメントで足す `## リリース記録`（バージョン・日時など）。CD の workflow が `ndf release-steps record` で書く |
| 記録の PR | リリースに含めた PR のうち番号が最も小さい PR。対応の記録は、この PR のリリース記録にだけ入る |
| 対応の記録 | 記録の PR のリリース記録に入る項目 `acceptance`。本番へ入れたコミットの要求仕様書と、Issue ごとの確認の表のコピーを指し、リリース後テストと課題を閉じる処理が読む。後から足すときは `ndf release-steps record-acceptance` を打つ |
| 単位 | 1 つのリポジトリの中で別々にバージョンを持つリリースの対象（プラグインごとなど）。単位が 1 つのリポジトリでは省く |

分け方の理由: 決定 13 のとおり判定の規則は変えず、状態の ID を設定から使う。クローズは `write.set_status` で直接送り、読み直す。後片付けの時点のコピーと下書きの削除は、今の後片付けのステージ（`cleanup_stage.py`）に 1 つの関数を足して行う。`ndf records cleanup-stage` は、`redmine` では `closing_issues` が集めたチケットごとに、クリーンアップの記録を本文の NDF のセクションへ書く。書けたチケットについてだけ、その後に `cleanup_tickets` を呼ぶ。記録を書けなかったチケットのコピーと下書きは、打ち直しのために残す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `closing_issues` | `domains/records/cleanup_stage.py` | 変更 | `(hub: GitHub, prs: Iterable[int], prefix: str = "") -> dict[int, list[int]]` | `prefix` が空なら今のとおり PR の `closingIssuesReferences` から集める。`redmine` では PR が closing keywords を持たず結果が常に 0 件になるので、`prefix` が `redmine` のときは同じ 1 回の照会で PR の `body` を読み、`acceptance_record.referenced_issues(body, hub.repo, prefix=prefix)` で `Refs redmine#<番号>` の番号を集める。呼ぶ `ndf records cleanup-stage <PR番号>` は、`kind_of` が `redmine` のとき `redmine` を渡す |
| `cleanup_tickets` | `domains/records/cleanup_stage.py` | 新設 | `(main: Path, numbers: Collection[int]) -> None` | そのチケットのコピーと反映済みの下書きを消す（`read.prune_copies`）。送れていない下書きと、書き込みの記録の行は残す。下書きが反映済みかは、書き込みの記録の同じ識別子の最後の行で決める |

ほかのファイルは、読み取りを `body_store`・`read.ticket` に、クローズを `write.set_status` に置き換えるだけで、シグネチャと判定を変えない。確認の表を整理するときに残す表の保存（`acceptance_prune.prune_one`・`_posted`）だけは、シグネチャと保存の仕方を変える（下の「確認の表を整理するときに残す表」）。`acceptance.py` の `GitHubBodies(...).read_many` は `body_store(...).read_many` にする。受け入れ条件の確認の表とクリーンアップの記録は、GitHub と同じく本文の NDF のセクションに書く（`rewrite` を通す）。クローズとその理由のコメントは、理由の注記を持つ 1 回の状態の変更（`set_status(..., notes=...)`）にする。対象は次のとおりである。

- `acceptance.py`・`acceptance_release.py`
- `records/cli.py`・`close_release.py`
- `acceptance_prune.py`・`acceptance_record.py`・`record_read.py`
- `materials/cli.py`

**この設計では、受け入れ条件の確認の記録を、キーを持たない worker が打っても手元に残し、`check` がそれを読むようにする。** 今の実装では、worker（`NDF_AI_CHILD` を持つ AI）が条件ごとに `ndf loop acceptance record` を打つ。これで課題の本文の確認の表へ書く（`core/worker.py` の `ACCEPTANCE_RULES`）。直後の `ndf loop acceptance check` は、記録の無い条件があれば止まる。`redmine` では worker はキーを持たないので、本文へ書く `RedmineBodies.write` は `no_key` になる。この記録は、書き込みの案として呼び出し元へ返す起票と注記と違い、手元の進行の状態から作り直すこともできない。そこで次のようにする。

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_record` | `domains/loop/acceptance.py` | 変更 | 変えない | `redmine` で `held_key()` が `None` なら、本文を書かずに、`recorded_body` へ渡す引数（実行・要求仕様書のパス・条件の一覧・`--pre-merge`・`--post-release`）を `save_pending` で手元に足し、結果に「手元に記録した」と出す。キーがあれば、先に `flush_pending` で手元の記録を本文へ書き、続けて今のとおり `rewrite` で書く |
| `save_pending` | `domains/loop/acceptance.py` | 新設 | `(main: Path, issue: int, entry: PendingRecord) -> None` | 状態ディレクトリの `tickets/<所有者>/<リポジトリ>/acceptance/<接続先>/<番号>.jsonl` に、行ごとの識別子（`secrets.token_hex`）を付けた 1 行を、番号ごとのロック（`acceptance-<接続先>-<番号>.lock`。`filelock`）の中で足す（`0600`）。キーとチケットの本文は持たない |
| `pending_records` | `domains/loop/acceptance.py` | 新設 | `(main: Path, issue: int) -> list[PendingRecord]` | 手元の記録を足した順に返す。無ければ空 |
| `flush_pending` | `domains/loop/acceptance.py` | 新設 | `(main: Path, issue: int) -> Rewritten` | キーを持つプロセスで、手元の記録を読み、足した順に `recorded_body` で当てた本文を 1 回の `rewrite` で書く。読み直して確かめた後に、同じロックを取り直し、読んだときの識別子の行だけを取り除いてファイルを書き直す（一時ファイルからの置き換え）。読んだ後に worker が足した行は残り、次の `flush_pending` で書く。ファイルごと消さない。書けなければ何も取り除かない。ロックは読む間と取り除く間だけ持ち、Redmine へ書く間は持たない（worker の `record` を Redmine の応答の間待たせない） |
| `read_bodies` | `domains/loop/acceptance.py` | 変更 | 変えない（`(cwd: Path, issues: Sequence[int]) -> dict[int, str]`） | `redmine` では、`body_store(main, tickets.ticket_io).read_many` で本文（キーが無ければコピー）を読み、番号ごとに `pending_records` を足した順に `recorded_body` で当てた文を返す。手元にだけある記録も、記録した条件として数えられる。キーがあれば、読む前に手元の記録のある番号ごとに `flush_pending` で本文へ書く。`github` では今のとおり |
| `_check`・`_show`（`--run`） | `domains/loop/acceptance.py` | 変更 | 変えない | 今のとおり `read_bodies` で読む（手元の記録を重ねるのは `read_bodies` の中なので、2 つは変えない） |

**この設計では、スプリントの PR の前の全件確認（`progress/units_criteria.all_recorded`）も、同じ `read_bodies` で数えるように変える。** `all_recorded` は `units_invoke.sprint_pr` から、キーを持たないバックグラウンドの `work` の中で呼ばれる。そのため、この設計で手を入れなければ、本文を読むだけでは手元の記録が入らず、`flush_pending` もできない。各単位の `check` は通るのに、ここで記録が無いとして `incomplete` で止まってしまう。そこでこの設計では、`redmine` のときに `all_recorded` が `tickets_port.acceptance_bodies`（実装は `read_bodies`）を呼ぶようにする。`domains/loop` を直接呼ばないのは、`progress` が `domains/loop` を読めないためである。コピーは工程の開始のときに前景のコマンドが `ensure_copies` でそろえている。コピーが無ければ `CopyUnavailable` で止まり、停止理由にキーを持つ会話で打つ `ndf tickets show <番号>` を出す。手元の記録の保存先と読み方は `domains/loop/acceptance.py` の 1 か所に置き、progress には置かない。

手元の記録は、キーを持つプロセスが次にそのチケットの工程の記録を書くときにも本文へ書く（`progress/records.py` の `sync_records`）。書くのは `tickets_port.flush_pending` である。工程の記録と同じ時機に書くので、書き先と時機は工程の記録の扱い（「工程の記録と差し込み」の異常系）に従う。後片付けの `cleanup_tickets` は、手元の記録が残るチケットのコピーと下書きを消さない（打ち直しのために残す）。

**確認の表を整理するときに残す表は、`redmine` ではそのチケットの注記に残す。** 今の `acceptance_prune.prune_one` は、閉じた Issue の本文から確認の表を消すとき、対応の記録のコピーと行が違う表を先に Issue のコメントへ残す。`_posted` は `hub.comments` で、同じ目印（`TABLE_MARK` と表のハッシュ）と同じ表を持つコメントを探す。書き手を `hub.trusts` で確かめ、無ければ投稿して、そのコメントの URL を結果の `saved` に返す。`redmine` で GitHub のコメントのまま残すと、チケットと同じ番号の無関係な GitHub の Issue か PR へ表が投稿される。そこで、表の保存先を引数で受ける形にし、`redmine` ではチケットの注記へ残す。

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `prune_one` | `domains/release/acceptance_prune.py` | 変更 | `(post: TablePoster, bodies: issue_body.BodyStore, locks: issue_body.BodyLocks, issue: int, copies: Mapping[Key, Sequence[CopyRow]]) -> dict[str, Any]` | 第 1 引数を `hub: GitHub` から `post` に替える。表を残す処理を `post(issue, saved)` で呼ぶほかは今のとおり。呼ぶ `close_release.py`・`acceptance_release.py` は、管理先（`tracker.kind_of`）で次の 2 つのどちらかを渡す |
| `TablePoster` | `domains/release/acceptance_prune.py` | 新設 | `Callable[[int, Mapping[Key, str]], dict[Key, str]]` | 残す表ごとの参照を返す保存の処理の型 |
| `_posted` | `domains/release/acceptance_prune.py` | 変更 | `(hub: GitHub, issue: int, saved: Mapping[Key, str]) -> dict[Key, str]`（変えない） | `github` で `functools.partial(_posted, hub)` として渡す。中身は今のとおり |
| `_noted` | `domains/release/acceptance_prune.py` | 新設 | `(ctx: TicketsContext, issue: int, saved: Mapping[Key, str]) -> dict[Key, str]` | `redmine` で `functools.partial(_noted, ctx)` として渡す。下の手順で表をチケットの注記に残し、表ごとの参照を返す |

`_noted` は次のとおり進める。

1. `read.ticket(ctx, issue)` でチケットを 1 回読む（`include=journals`。キーが要る）
2. 残す表ごとに、由来の鍵 `acceptance-table:<実行>:<パス>:<table_digest(表)>` を作る（設計書の「書き込みの識別子」）
3. 既に保存済みかを探す。注記のうち、`decode_block` の種類が `acceptance-table` で、中身が表と同じで、`ndf-id` の行がその鍵の識別子と同じものを探す。信用するのは、注記の利用者（`journals[].user_id`）が今のキーの利用者（`read.current_user`）と同じ注記だけである。GitHub の権限は使わない。目印を書き写した人の注記を保存済みと取り違えないためである。ほかの利用者が残した注記しかなければ、新しく書く（同じ表の注記が 2 件になるだけで、表は失われない）
4. 見つからなければ `write.note(ctx, issue, "acceptance-table", 表, origin=<鍵>)` で書く。同じ鍵で打ち直しても、`write.note` は書き込みの記録で同じ注記を 2 件にしない
5. 参照として `redmine#<番号>#change-<注記の履歴の ID>` を返す。結果の `saved` の `url` の欄にこの値が入る。Redmine の画面では、チケットの URL の後ろに `#change-<履歴の ID>` を付けるとその注記へ移る

`_noted` が `WriteError`・`RedmineError` で止まったときは、今の GitHub の失敗と同じく例外のまま返し、2 回目の `rewrite` を行わない。表は本文に残り、次の整理で残し直す。読み取りは 1 回の `read.ticket` と、1 プロセスに 1 回の `read.current_user` である。

**この設計では、CD の workflow がキーを持たずに打つ `record` が、対応の記録を作らずにリリース記録を書くようにする（設計書の「キーの有無と読み書き」）。** 今の実装では、対応の記録（`acceptance_record.build_map`）を作る経路が 2 つある。バージョン番号を持つリポジトリでは `record.write` が `holder_record` を通して作る。持たないリポジトリ（`release-steps record --version`）では、`record_unversioned.write_unversioned` が作る。こちらは `_holder_acceptance` を通す。どちらも、PR の本文の「確認の表」の課題の本文を `hub.nodes` で読み、どの PR へ書く前にすべての単位の分を作る。`redmine` ではその本文がチケットにあり、workflow はキーもコピーも持たない。この設計では、2 つの経路と、それを呼ぶ 3 か所を同じ形で変える。

後回しにするかは、呼び出し側が 1 つの関数 `acceptance_ensure.defers_acceptance(main)` で決めて渡す。この関数は、`tracker.kind_of(main)` が `redmine` で、`held_key()` が `None` なら真を返す。`record.py`・`record_unversioned.py` は設定もキーも読まない。後回しにした単位は `Deferred`（記録の PR・値・単位・本番へ入れたコミット・本番の PR・含めた PR）で返す。

**後回しにした対応の記録は、それを読むキーを持つコマンドが同じプロセスで足して続きへ進む。** 対応の記録の無いリリース記録は、`redmine` の CD では通常の経路になる。足すのに要る引数（記録の PR・値・単位・含めた PR・本番の PR・コミット）は、リリース記録と本番ブランチから機械的に決まる。そこで、利用者や AI に `record-acceptance` を打たせずに、対応の記録を読むコマンドが足す（MVV の Value 3「判断の要らない手順は仕組みが進める」）。止まるのは、キーが無いときと、コミットを決められないときだけである。

**足す処理は、`record.py` より上の新しいモジュール `domains/release/acceptance_ensure.py` にまとめる。** 今の `record.py` は `acceptance_record` と `record_read` を import している。そのため、`acceptance_record`・`record_read` の中から `record` の関数を呼ぶと、import の輪ができる。`record.require_trusted_writer`・`record._squashed_commit`・`record.landed_commit` のどれでも同じである。構造の検査 `cycle` は関数の中の import も数えるので、遅延 import でも避けられない（MVV の Value 9「依存の輪が無い」）。今の `record_acceptance` が書き手の確かめ（`require_writer`）を呼び手から受けているのも、この輪を避けるためである。そこで、モジュールを次のように分ける。

| モジュール | 置くもの | import してよい相手 | 読んではいけない相手 |
| --- | --- | --- | --- |
| `acceptance_record_decide.py`（今ある。副作用の無い判定） | `Deferred`・`acceptance_command`。`AcceptanceError` に `command` を足す | 今のとおり（`record_decide`・`contracts` など） | `record`・`record_read`・`acceptance_record`・`acceptance_ensure` |
| `record_read.py`・`acceptance_record.py`（今ある） | `read_with_map`・`read_map` の口（`ensure` を受ける）。`record_read.representative_of`（新設） | 今のとおり（`acceptance_record_decide` から `Deferred` を読む）。`acceptance_record.py` は、`ensure` に渡すリリース記録を選ぶために `record_read` を新たに読む（`record_read` は `acceptance_record` を読まないので輪にならない） | `record`・`acceptance_ensure`。`record_read` は `acceptance_record` も読まない |
| `record.py`・`record_unversioned.py`（今ある） | `write`・`write_unversioned`（`Deferred` を返す） | 今のとおり | `acceptance_ensure` |
| `acceptance_ensure.py`（新設） | `defers_acceptance`・`ensure_of`・`ensure_map`・`deferred_of` | `record`・`record_read`・`acceptance_record`・`acceptance_record_decide`・`core/branch_strategy`・`core/tracker`・`adapters/redmine`・`domains/tickets` | — |

`acceptance_ensure.py` を読むのは、呼び出し側だけである。呼び出し側は、`release/cli.py`・`land.py`・`records/close_release.py`・`loop/acceptance_release.py`・`records/requirements_cmd.py` である。`read_with_map`・`read_map` は `acceptance_ensure` を読まず、呼び出し側から `ensure` の関数を受ける。

**本番ブランチの名前は、`ensure_of` が `main` の設定から読む。** `read_with_map`・`read_map`・`read_release` は本番ブランチを受けない。`ensure` はリリース記録を受け、`Deferred` を作るのは `ensure_of` が返す関数の中である。そのため、本番ブランチの名前が違うリポジトリでも、呼び出し側ごとに取得元を決める必要が無い。

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Deferred`・`acceptance_command` | `domains/release/acceptance_record_decide.py` | 新設 | `Deferred(pr: int, version: str, unit: Optional[str], commit: Optional[str], release_pr: Optional[int], included: tuple[int, ...])`・`(d: Deferred) -> dict[str, Any]` | 後回しにした単位と、打つコマンド。コマンドは結果 JSON のコマンドの形（`contracts/schemas/result.schema.json` の `command`）で、`contracts/result.command("release-steps", "record-acceptance", "--pr", …)` で組む。`--included` は含めた PR の番号ごとに `--included <番号>` を繰り返す（引数は `action="append"`）。`commit` が `None` なら `--commit` を argv に入れず、`ask=("commit",)` にする |
| `AcceptanceError` | `domains/release/acceptance_record_decide.py` | 変更 | 属性 `command: Optional[dict[str, Any]] = None` を足す | 呼び出し側が結果の `next` に載せるコマンド |
| `defers_acceptance` | `domains/release/acceptance_ensure.py` | 新設 | `(main: Path) -> bool` | 上のとおり。呼ぶのは `release/cli.py` の `cmd_record`・`_unversioned_result` と、`land` を組み立てる箇所 |
| `ensure_of` | `domains/release/acceptance_ensure.py` | 新設 | `(main: Path, hub: GitHub) -> Optional[Callable[[int, Record], AcceptanceMap]]` | `github` なら `None`（今のとおり）。`redmine` なら、本番ブランチの名前を `branch_strategy.load(main).production` で 1 回読み、記録の PR とリリース記録を受ける関数を返す。その関数は `deferred_of(hub, pr, rec, production)` で `Deferred` を作る。キーがあれば `ensure_map(hub, d, body_store(main, tickets.ticket_io).read_many)` を呼ぶ。キーが無ければ、書かずに `command`（`acceptance_command(d)`）付きの `AcceptanceError` を投げる |
| `ensure_map` | `domains/release/acceptance_ensure.py` | 新設 | `(hub: GitHub, d: Deferred, read_bodies: Callable[[Sequence[int]], dict[int, str]]) -> AcceptanceMap` | `d.commit` があれば、`acceptance_record.record_acceptance(hub, Given(d から作る。reason は None), record.require_trusted_writer, read_bodies=read_bodies)`（`record_acceptance` に、`build_map` へ渡すキーワード引数 `read_bodies` を足す）を呼んで対応の記録を書き、その記録を返す。書き手の確かめは、今のとおり `record_acceptance` に関数として渡す。`d.commit` が `None` なら書かずに、`command` 付きの `AcceptanceError` を投げる |
| `deferred_of` | `domains/release/acceptance_ensure.py` | 新設 | `(hub: GitHub, pr: int, rec: Record, production: str) -> Deferred` | 対応の記録の無いリリース記録 `rec` から `Deferred` を作る。コミットは下の「コミットの求め方」で決め（`record._squashed_commit`・`record.landed_commit` を呼ぶ）、決められなければ `None` にする |
| `representative_of` | `domains/release/record_read.py` | 新設 | `(hub: GitHub, number: int, select: Selection, comments: Sequence[Authored]) -> tuple[Candidates, Optional[Record]]` | 今の `read_with_map` の中にある代表の選び方を切り出す。`candidates`（書き手を `trusts_strict` で確かめ、値とコミットの組の誤った記録を除く）で候補を読み、渡した値（無ければ最後の有効な記録の値）の記録から `record_decide.representative` で 1 件を選ぶ。`read_with_map` と `read_map` がこれを使い、同じ 1 件を選ぶ |
| `read_with_map`・`read_map` | `domains/release/record_read.py`・`acceptance_record.py` | 変更 | 引数 `ensure: Optional[Callable[[int, Record], AcceptanceMap]] = None` を足す。`read_release` も同じ引数を受けて `read_with_map` へ渡す | 選んだ値と単位のリリース記録に対応の記録が無く、`ensure` があれば、記録の PR とそのリリース記録を `ensure` に渡し、返った対応の記録で続ける。読み直しはしない（`ensure_map` が書いた記録をそのまま使う）。`ensure` が `None` なら今のとおり。どちらも `acceptance_ensure` と `record` を読まない |
| `build_map` | `domains/release/acceptance_record.py` | 変更 | 引数 `read_bodies: Callable[[Sequence[int]], dict[int, str]]` を足す（必須） | 課題の本文を `read_bodies` で読む。`github` の呼び出し側は今の `hub.nodes` を包んだ関数を、`redmine` の呼び出し側は `body_store(main, tickets.ticket_io).read_many` を渡す。呼ぶのは `holder_record`・`_holder_acceptance`・`record_acceptance` の 3 つで、どれも呼び出し側から受けた `read_bodies` をそのまま渡す |
| `holder_record` | `domains/release/record.py` | 変更 | 引数 `read_bodies` と `defer: bool` を足す | `defer` が真なら `build_map` を呼ばずに対応の記録の無い `rec` を返す |
| `write` | `domains/release/record.py` | 変更 | `(hub, number, production, formats, production_sha, read_bodies, defer: bool = False) -> tuple[Record, list[Written], list[Deferred]]` | `main` は受けない（管理先は呼び出し側が決める）。`defer` が真なら、記録の PR へ書く単位ごとに `Deferred` を返す。コミットは `landed.merge_sha` で、API の呼び出しは増えない。返り値を 3 つにする |
| `write_unversioned` | `domains/release/record_unversioned.py` | 変更 | 引数 `read_bodies` と `defer: bool = False` を足す。`Outcome` に `deferred: Optional[Deferred]` を足す | `_holder_acceptance` へ 2 つを渡す。後回しにしたら `Outcome.deferred` に入れる（コミットは `shape.commit`） |
| `_holder_acceptance` | `domains/release/record_unversioned.py` | 変更 | `(hub, shape, version, read_bodies, defer: bool) -> tuple[Optional[dict[str, Any]], bool]` | 対応の記録と、後回しにしたかを返す。記録の PR に有効な対応の記録が既にあれば今のとおり `(None, False)`。無くて `defer` が真なら、`build_map` を呼ばずに `(None, True)` を返し、`write_unversioned` が `Deferred` を作る。無くて `defer` が偽なら、`read_bodies` を渡して `build_map` で作る |
| `cmd_record`・`_unversioned_result` | `domains/release/cli.py` | 変更 | 変えない | `--root` のメインディレクトリで `defers_acceptance` と `read_bodies` を決めて渡す。`cmd_record` は `write` の 3 つの返り値を受ける。後回しにした単位は、記録の PR の `items[]` の項目に `acceptance_deferred: true` と `acceptance_command`（`acceptance_command(d)`）を足して載せ、`detail` に「対応の記録は、次にキーを持つ会話で読むときに足す」と書く。`next` には載せない（単位が 2 つ以上でも 1 単位ずつ `items[]` に残り、`next` は 1 件しか持てないため。会話の側は打たなくてよい） |
| `cmd_record_acceptance` | `domains/release/cli.py` | 変更 | 変えない | `record_acceptance` に、管理先で選んだ `read_bodies` を渡す。`redmine` でキーが無ければ `no_key` で止まる。手で訂正するときに使う |
| `Land`（`_record_release`・`_finish`） | `domains/release/land.py` | 変更 | `Land` に `read_bodies` と `defer: bool` を足し、`_record_release` の返り値を `tuple[Optional[str], list[Deferred]]` にする | `--approval` の実行で `record.write` に 2 つを渡し、返る `Deferred` を受ける。`_finish` は、後回しにした単位があっても本番とリリース記録は終えたものとして完了の記録を書き、`detail` に後回しにした単位を書く。`next` には載せない |
| `cmd_records`（`--version`・`--release`・`--unit`・`--bodies`・`--issues` のどれかを渡す経路） | `domains/release/cli.py` | 変更 | 変えない | `read_release` に `ensure_of(main, hub)` を渡す。`AcceptanceError` に `command` があれば、`precondition` で止まり、そのコマンドを `next` に載せる。絞り込みの引数の無い `records --pr`（`record.read`）は対応の記録を読まないので変えない |
| `acceptance_release`（`show --release`・整理）・`requirements_cmd.release_requirements` | `domains/loop/acceptance_release.py`・`domains/records/requirements_cmd.py` | 変更 | 変えない | `read_map` に `ensure_of(main, hub)` を渡す。止まるときは上と同じく `next` を載せる |

**この設計では、`read_map` が `ensure` を呼ぶ前に、`read_with_map` と同じ 1 件のリリース記録を選ぶようにする。** 今の `read_map(hub, pr, version, unit)` は、`held_map` で対応の記録だけを読み、リリース記録を選ばない。この設計では、対応の記録が無く `ensure` があるときだけ、`read_map` が記録の PR のコメントを `hub.comments` で 1 回読む。続けて `record_read.representative_of(hub, pr, Selection(version, None, unit), comments)` でリリース記録を選ぶ。選んだ記録を `ensure` に渡す。書き手の確かめを省いてコメントを解析すると、書き込み権限の無い人が置いたリリース記録の `included`・`commit` から、信用される対応の記録が作られるためである。選べるリリース記録が無ければ、`ensure` を呼ばずに今の `AcceptanceError`（「release-steps record-acceptance を打つ」）を投げる。選べるリリース記録が無いのは、記録が無い・信用しない書き手の記録だけ・正の一覧と合わない記録だけのときである。対応の記録がある場合と `ensure` が `None` の場合は、今のとおりコメントの読み取りは 1 回で、増えない。

対応の記録を読むコマンドは、どれも 1 つの値と単位（`--version`・`--unit`）を選んで読む。単位が 2 つ以上のリリースでは、手順書が単位ごとに打つので、`ensure` も単位ごとに 1 回ずつ働く。どの単位も、最初に読んだコマンドが足す。

**足すときのコミットは、次の順に求める。** リリース記録が書かれた後に読むので、書く側の値は残っていない。

| リリース記録 | コミットの求め方 | API の呼び出し |
| --- | --- | --- |
| バージョン番号を持たないリポジトリの記録 | 記録の `commit` | 0 回 |
| バージョン番号を持つリポジトリの記録（`commit` を持たない）で、本番の PR がマージ済み | 記録の `release`（本番の PR）を `hub.pull` で読み、その `merge_sha` | 1 回 |
| 同じく、本番の PR が `strict` の squash で閉じた（マージ済みにならない） | `record._squashed_commit(hub, production, 本番の PR)` で本番ブランチの直近のコミットから探し、`record.landed_commit(hub, 本番の PR, production, その値, pull)` で正規の squash かを確かめた値。PR の `merge_commit_sha` をそのまま使わない（squash では本番へ入れたコミットと違う） | 6 回（`hub.pull`・コミットの一覧 1 ページ・`landed_squash` の中のコミット・PR の読み直し・head のコミット・`compare`）。正規の squash の確かめ（木の一致と本番の履歴にあること）は省かない |

squash の探索で見つからない（本番ブランチの直近の 1 ページより古い）か、正規の squash と確かめられなければ、`Deferred.commit` を `None` にする。このときは書かずに止まり、`next` は `--commit` を打つ側が埋めるコマンド（`ask` に `commit`）になる。これらの読み取りと `record_acceptance` の読み書きは、対応の記録の無い記録を読んだときに 1 回だけ起きる。`github` のリポジトリと、対応の記録がある記録では呼び出しは増えない。

**`close-release` は、`redmine` で対応の記録が無ければ、足してから閉じる判定へ進む。** 今の `close_release.close_release` は、`read_map` でなく `record_read.read_with_map` を使う。対応の記録が無いと、`not_applicable` で「records close-check --records と gh issue close の手順で閉じる」と案内する。この案内は、更新より前の workflow が書いた GitHub の記録のためのものである。`redmine` でこの案内に従うと、チケットと同じ番号の無関係な GitHub の Issue を閉じる。そこで、`close_release` の順 1 と順 4 は、`read_with_map` に `ensure_of(root, hub)` を渡す。キーがあってコミットが決まれば、同じプロセスで対応の記録を書いて閉じる判定へ進む。キーが無いかコミットを決められなければ、何も閉じずに `precondition` で止まり、`AcceptanceError` の `command` を結果の `next` に載せる。`gh issue close` と `close-check --records` は案内しない。`github` では `ensure` が `None` なので、今のとおり `not_applicable` で今の案内を出す。

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `close_release` | `domains/records/close_release.py` | 変更 | 変えない | 上のとおり。本番ブランチの名前は `ensure_of(root, hub)` が `root` の設定から読むので、`close_release` は渡さない |

**`close-release` の `precondition` を読む手順書も直す。** `skills/progress-tracking/SKILL.md` の `close-release` の結果の表には、`stopped`（`precondition`）の行がある。これまでその行は、「何も閉じていないか、状態ファイルを読めない。理由を報告の『失敗』に載せる」としていた。この設計では、この行に「結果に `next` があれば、それを打ってから `close-release` を打ち直す（`ask` のキーがあれば、`summary` の案内に従って値を埋める）」を足す。課題管理ツールごとの分岐にはしない。

**振り返りの判定は、`redmine` ではチケットの注記から読む（設計書の「振り返りの記録」）。** `close_release._retro_after` に引数 `notes: Sequence[Note] = ()` を足す。`redmine` のとき、呼ぶ `_judge` は、`read.ticket` で読んだチケットの注記を渡す。`_retro_after` は本文の `RETRO_LINE` を読まない。`decode_block` が種類 `retro` を返す注記の `created_on` を、最後のリリースの記録の時刻と比べる。時刻はどちらも `datetime` に直して比べる（Redmine は `2026-12-08T01:02:03Z`、記録は今の形）。`github` では今のとおり `RETRO_LINE` と `hub.comment` を使う。数える注記は、工程のコマンドの `retro_notes` か `ndf tickets note --kind retro` が書いたもので、どちらも同じ種類 `retro` のまとまりである。

まとめ用のチケット（複数のチケットを 1 件にまとめて扱うために起票し、本文の 1 行目に元のチケットの一覧を持つチケット）を閉じた後にだけ、元のチケットを閉じる。この順序（受け入れ条件 9）は、`close_release.py` が、まとめ用の `set_status` が反映済みを返した後にだけ、元のチケットの `set_status` を呼ぶことで守る。

- `cleanup_tickets`
  - 副作用: ファイルの削除

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `cleanup_tickets` | 消せない | 権限 | `OSError` | 既定値で続ける（後片付けを止めない） | 警告に保存先 | 次の後片付けで消す |
| クローズ | `WriteError` | 422・読み直しの不一致 | `write.set_status` | 止める（成功と記録しない） | 理由 | 直して打ち直す（状態が既に変わっていれば送らない） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `cleanup_tickets` | `domains/tickets/read.py` の `prune_copies` | この詳細設計 | 使う。この関数は後片付けのステージから呼ぶ口 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `closing_issues`（`redmine`） | PR の本文の `Refs redmine#7` と `Refs redmine#9` から `[7, 9]` を返し、`cleanup-stage` がその 2 件にクリーンアップの記録を書いて `cleanup_tickets` を呼ぶ | `prefix` が空なら今のとおり `closingIssuesReferences` から集める。GitHub の照会は今と同じ 1 回 | `redmine` で `closingIssuesReferences` だけを読むと 0 件になって落ちる。`Refs #7` の行は拾わない |
| `cmd_record`（`record.write`。`redmine`・キーなし） | 含めた PR の各々へリリース記録が書かれ、チケットへのリクエストが 0 件。記録の PR の `items[]` の項目に `acceptance_deferred` と `acceptance_command` が載り、その argv の `--commit` が本番へ入れたコミット、`--included` が番号ごとに繰り返される。結果 JSON がスキーマに合う | 単位が 2 つのリリースで、`items[]` に単位ごとのコマンドが 2 件載り、`next` が無い。キーを持つプロセスでは今のとおり対応の記録まで作る。`github` では `defer` が偽のまま、返り値の 3 つ目が空 | `build_map` が `hub.nodes` でチケットの番号を読むと、同じ番号の GitHub の Issue を読んで落ちる。`next` に文字列か配列を入れるとスキーマの検査で落ちる |
| `_unversioned_result`（`write_unversioned`・`_holder_acceptance`。`redmine`・キーなし） | `release-steps record --version` で、バージョンの無いリリース記録が書かれ、`build_map` を呼ばず、`items[]` に `--commit <shape.commit>` のコマンドが載る | 記録の PR に有効な対応の記録が既にあれば載せない | `read_bodies` を渡さずに `build_map` を呼ぶと型の誤りで落ちる。GitHub の `hub.nodes` の呼び出しが 1 回でもあれば落ちる |
| `Land._record_release`・`_finish`（`redmine`・キーなし） | `--approval` の実行でリリース記録と完了の記録を書き、`detail` に後回しにした単位が載る | `github` では今のとおり | `record.write` の返り値を 2 つで受けると落ちる |
| `ensure_map`・`deferred_of`（`redmine`・キーあり） | `records --pr <記録の PR> --version <値> --bodies` で、対応の記録の無い記録に、同じプロセスで対応の記録が書かれ、続けて `acceptance_targets` を含む結果が返る。マージ済みの本番の PR では API 1 回でコミットを決める。バージョンの無い記録では記録の `commit` を使い 0 回 | `strict` の squash の本番の PR で、本番ブランチから探して正規の squash と確かめたコミットを使い、PR の `merge_commit_sha` を使わない（コミットを決める呼び出しは 6 回）。単位が 2 つのリリースで、`--unit` ごとに 1 回ずつ足す。対応の記録がある記録・`github` では足す処理の呼び出しが 0 回 | squash のコミットが直近の 1 ページに無ければ書かずに `precondition` で止まり、`next` の argv に `--commit` が無く `ask` が `["commit"]`。キーが無ければ書かずに止まり、`next` にコマンドが載る |
| `read_map`（`ensure` あり） | 対応の記録が無いとき、`read_with_map` と同じリリース記録を選んで `ensure` に渡す | 単位が 2 つのリリースで、`unit` に合う記録を渡す | 書き込み権限の無い書き手が置いたリリース記録だけがあるときは `ensure` を呼ばず、`AcceptanceError` で止まる。対応の記録を書く呼び出しが 0 回 |
| `requirements_cmd.release_requirements`（`redmine`・キーあり） | `--release` で読む対応の記録が無いリリースで、同じプロセスで対応の記録を書き、要求仕様書を返す | 対応の記録がある記録では、足す処理の呼び出しが 0 回 | キーが無ければ書かずに `precondition` で止まり、`next` に `record-acceptance` のコマンドが載る |
| `close_release`（`redmine`・対応の記録なし） | キーがあれば、対応の記録を書いてから閉じる判定へ進み、`not_applicable` で止まらない | キーが無ければ何も閉じずに `precondition` で止まり、`next` に `record-acceptance` のコマンドが載る。`github` では今のとおり `not_applicable` と `close-check --records` の案内 | `detail` か `next` に `gh issue close` が出れば落ちる。GitHub の Issue を閉じる呼び出しが 1 回でもあれば落ちる |
| `prune_one`・`_noted`（`redmine`） | コピーと行が違う表が、そのチケットに種類 `acceptance-table` の注記として 1 件残り、本文から消える。結果の `saved` の `url` が `redmine#<番号>#change-<履歴の ID>`。GitHub のコメントの読み書きが 0 件 | 同じ表で打ち直しても注記は増えない。ほかの利用者が同じ表と目印を書いた注記だけがあるときは、保存済みとせずに新しく書く。内容の違う表は別の注記になる | 注記を書けないと、表を本文から消さない。`hub` を渡したままだと、同じ番号の GitHub の Issue へ投稿して落ちる |
| `cleanup_tickets` | コピーと反映済みの下書きが消え、書き込みの記録の行は残る | 送れていない（反映済みでない）下書きは残る | 消せないファイルで止まらない |
| `_record`・`_check`・`_show`（`redmine`・キーなし） | `NDF_AI_CHILD` のある環境でキーが無いとき、`acceptance record` が Redmine へのリクエスト 0 件のまま手元に記録し、続く `acceptance check` が記録した条件を数えて止まらない。`acceptance show --run` も手元の記録を載せる | 同じ条件を 2 回記録すると、本文と同じく後の記録が残る。キーを持つプロセスの `flush_pending` の後は書いた行が手元から消え、本文の確認の表に同じ行がある。`flush_pending` が読んだ後、取り除く前に `save_pending` で 1 行足すと、その行は手元に残り、次の `flush_pending` で本文に書かれる（`rewrite` の差し替えで足して確かめる） | 本文へ書けなければ手元の記録を消さない |
| `all_recorded`（`redmine`・キーなし） | 各単位の worker が手元にだけ記録した条件を、バックグラウンドの `work` の中の全件確認が記録ありに数え、スプリントの PR へ進む。注入した `Tickets` の `acceptance_bodies` を 1 回呼び、`GitHubBodies` を呼ばない | 本文の確認の表と手元の記録の両方にある条件は 1 つに数える | コピーが無いと `CopyUnavailable` で止まる。`Tickets` が注入されていないと `invalid` で止まる |
| `_retro_after`（`redmine`） | 最後のリリースの記録より後に書いた種類 `retro` の注記があれば真で、最終工程が `振り返り` のチケットが閉じる。`ndf tickets note --kind retro` で書いた注記でも真になる | リリースの記録より前の注記だけなら偽。種類 `retro` でない注記・人が目印を書き写しただけの注記は数えない。GitHub の `hub.comment` の呼び出しが 0 件 | 注記を読まずに本文の `RETRO_LINE` だけを見ると、`NO_RETRO` で閉じずに落ちる |
| クローズ（`close_release.py`） | 閉じてよい判定で `done` になる | 閉じない判定で状態を送らない。人が先に閉じたチケットに送らない | まとめ用が反映済みにならなければ元を閉じない |

## 起票（`domains/crossreview/`）

満たす決定: 決定 10・12、受け入れ条件 7・8

分け方の理由: 今の `leftover.Port` の起票の 4 つ（`search`・`recent`・`issues`・`create`）は Redmine で実装する。PR のコメントの 4 つ（`comments`・`comment`・`post`・`edit`）は GitHub のまま使う。そのため Redmine の実装は `Port` 全体を持たず、GitHub の実装を受け取って起票の 4 つを差し替えるクラスにする。

**PR のコメントへ書き戻すのは、`redmine#<番号>` と公開できる理由だけにする（決定 16）。** 今の `_Filing` は、起票の結果の URL を PR のコメントへ `post`・`edit` で書き戻す。

- `RedmineFiling` は、`_Filing` に渡す結果の URL の代わりに `redmine#<番号>` を返す。`_Filing.done` が記録に書くのは `redmine#<番号>` で、URL は書かない
- 失敗の理由には、公開できる文だけを使う（「起票に失敗した」「起票済みか確かめられない」など）。Redmine の `errors` の文・URL・題は入れない。詳しい理由は cross-review の手元の結果に出す
- `post`・`edit` は GitHub の実装をそのまま使い、書き戻す前の追加の照合はしない

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `RedmineFiling.search` | `domains/crossreview/leftover.py` | 新設 | `(self, ident: str) -> list[Listed]` | 指摘の識別子でチケットを探す（`read.search_all`）。検索の結果は作者と本文の全文を持たないので、見つけた番号を `read.ticket_list({"issue_id": "<番号,…>", "status_id": "*"})` で読み直し、その結果から `Listed` を作る |
| `RedmineFiling.recent` | `domains/crossreview/leftover.py` | 新設 | `(self, since: str) -> list[Listed]` | 設定のプロジェクトで `since` 以降に作られたチケットを返す |
| `RedmineFiling.issues` | `domains/crossreview/leftover.py` | 新設 | `(self, urls: Sequence[str]) -> dict[str, Optional[Listed]]` | 記録にある参照（`redmine#<番号>`。設定の `url` のチケットの URL も受ける）ごとに読んだ結果を、受け取った文字列をキーにして返す。`Listed.url` も `redmine#<番号>` にする |
| `RedmineFiling.create` | `domains/crossreview/leftover.py` | 新設 | `(self, title: str, body: str, mark: str) -> str` | PR の番号と指摘の識別子を由来の鍵にして `write.create` で起票し、`redmine#<番号>` を返す。本文は、`body` の後ろに `ndf-id` の行、最後の行に目印（`mark`）の順に並べる |
| `RedmineFiling.issues_url` | `domains/crossreview/leftover.py` | 新設 | `(self) -> str` | `"redmine#"` を返す。`record_body` と `record_entries` が記録の番号を `redmine#<番号>` の形で書いて読む |
| `RedmineFiling.ticket_trusted` | `domains/crossreview/leftover.py` | 新設 | `(self, listed: Listed, recorded: Collection[int]) -> bool` | Redmine のチケットの作者を信用するか。下の「チケットの作者の信用」 |
| `Port.ticket_trusted`・`GitHubIssues.ticket_trusted` | `domains/crossreview/leftover.py` | 新設 | 同上 | `Port` に足す。`recorded` は、`_Filing` が記録の `Port.account_key` の並びから渡す。GitHub の実装は、今の `_trusts` と同じ判定（作者の ID が `viewer().account_id` か `recorded` にあるか、`trusts(author, association)` が真）にする |
| `Port.account_key` | `domains/crossreview/leftover.py` | 新設 | 属性 `account_key: str` | 起票に使った利用者の ID を記録に持つキー。`GitHubIssues` は今の `issue_account_ids`、`RedmineFiling` は `ticket_account_ids`。`_Filing.done` は、このキーの並びに今の利用者の ID を足す |
| `primary_of` | `domains/crossreview/leftover.py` | 変更 | 変えない | `core/tracker.kind_of` を呼ぶ（中身を移す） |

**起票した本文の最後の行は、指摘の目印にする。** 今の `leftover_decide.matches_finding` は、目印が本文の最後の行であることを求める。判定は `_final_line(listed.body) == issue_mark(ident)` である。`write.create` が本文の末尾に `ndf-id` の行を足すと、目印が最後の行でなくなり、次の cross-review の実行で自分の起票を見つけられずに 2 件目を起票する。そこで `RedmineFiling.create` は、目印を `write.create` の `keep_last` に渡す。`write.create` は、`with_id_line` で `ndf-id` の行を目印の行の前に入れる（「本文の保存先」）。`matches_finding` は変えない。

**記録の参照は `redmine#<番号>` のまま往復する。** 今の `leftover_decide.record_body` は、`port.issues_url()` で始まる URL からだけ番号を取り出して記録に書き、ほかの形は捨てる。`port.issues_url()` は、GitHub の Issue の URL の番号より前の部分である。読み戻す `_entry` は `issues_url` に番号をつないで URL を組む。そのため、起票の 4 つだけを差し替えると、`redmine#<番号>` は記録に残らない。そこで `RedmineFiling` は `issues_url` も差し替え、`"redmine#"` を返す。`record_body` は `redmine#123` から 123 を記録に書き、`_entry` は `redmine#123` を組み直す。`leftover_decide` の 2 つの関数は変えない。`_Filing.done` が記録に書いた `redmine#<番号>` は、次の実行で `issues` に渡る。`RedmineFiling.issues` は、この形を受けて番号を読み、返す辞書のキーを受け取った文字列のままにする。別の worktree で同じ PR の cross-review を走らせても、記録（PR のコメント）だけを読んで同じ結果になる。

**チケットの作者の信用は、Redmine の利用者 ID で照らす。** 今の `_Filing._match`・`_named` は、見つけた Issue の作者を `_trusts` で確かめる。`_trusts` は、作者のアカウント ID が次のどちらかなら信用する。実行中の GitHub のアカウント（`port.viewer()`）か、前に起票に使ったアカウント（記録の `issue_account_ids`）である。外れれば、GitHub の権限（`port.trusts`）で確かめる。Redmine の作者の ID は GitHub のアカウント ID と別の番号なので、このままでは自分の起票がすべて捨てられる。逆に無条件で信用すると、目印を書いたチケットを誰でも作って起票を抑えられる。そこで次のように分ける。

- PR のコメント（起票の記録）の作者は、今のとおり GitHub のアカウントで `_trusts` を当てる
- 検索・一覧・記録で見つけたチケットの作者は、`port.ticket_trusted(listed, recorded)` で確かめる。`_match`・`_named` はこれを呼ぶ。GitHub の実装は今の `_trusts` と同じ判定にする
- `RedmineFiling` の `Listed` は、`Ticket` の `author_name` を `author` に、`author_id` を `author_id` に入れる。`association` は空文字で埋める。`Ticket` の作者は `to_ticket` が応答の `author.id`・`author.name` から取る（「Redmine のアダプター」の変換の表）。`domains/crossreview` は Redmine の応答の形を読まず、`read.py` が返す `Ticket` だけを使う
- `RedmineFiling.search` は、検索の API（`read.search_all`）の結果から番号だけを取る。検索の結果は作者を持たず、本文も全文でないためである。見つけた番号は、一覧の照会（`read.ticket_list` に `issue_id` と `status_id=*` を渡す）で 100 件ずつ読み直し、その `Ticket` から `Listed` を作る。読み取りの回数は、検索のページの数に、見つけた番号の数を 100 で割って切り上げた回数を足したものである（ふつうは検索 1 回と読み直し 1 回）。番号ごとの `read.ticket` は使わない。読み直しの照会に無い番号（権限で見えないもの）は結果に入れない
- `RedmineFiling.recent` と `issues` も、一覧の照会か `read.ticket` で読んだ `Ticket` から `Listed` を作るので、作者が入る
- `RedmineFiling.ticket_trusted` は、`author_id` が 0 より大きく、今のキーの Redmine の利用者（`read.current_user`。1 プロセスに 1 回読む）か、記録の `ticket_account_ids` の値のときだけ真を返す。GitHub の権限では確かめない
- `_Filing.done` は、`redmine` のとき今の Redmine の利用者 ID を記録の `ticket_account_ids` に足す。GitHub の ID の `issue_account_ids` と同じ並びに入れないのは、別の番号の空間で、同じ数が別の人を指しうるためである。この記録は GitHub の信用できるアカウントが書いた PR のコメントにあるので、別のマシンや状態の無い環境で別の利用者が打ち直しても、前に起票した利用者のチケットを信用できる

`RedmineFiling.create` の失敗（`WriteError`・`RedmineError`）は、今の `_Filing.create` の例外の経路で記録する。記録の形は `fail(ident, reason)` である。次の cross-review の実行では、今の経路どおり `search` が指摘の識別子でチケットを探す。応答を受け取れなかった起票も、`write.create` が同じ識別子の書き込みの記録で見つけるので、2 件にならない（受け入れ条件 8）。

- `RedmineFiling.search`
  - 事後条件: `read.search_all` の `complete` が偽なら「重複が無い」とは返さず、探し切れないことを理由に例外を投げる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `RedmineFiling.create` | `WriteError` | 422・結果不明・読み直しの不一致 | `write.create` | 例外で呼び出し元へ返す（`_Filing.fail`） | PR の起票の記録に公開できる理由 | 打ち直しで識別子が同じ。反映済みなら送らない |
| `RedmineFiling.search`・`recent`・`issues` | `RedmineError` | 401・403・404・無応答・キーが無い | アダプター | 呼び出し元へ返す（今の `_refused`・`_reason`） | 理由 | 打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `RedmineFiling.search`・`RedmineFiling.recent`・`RedmineFiling.issues`・`RedmineFiling.create` | `leftover.Port`・`_Filing` | 関数一覧 | `Port` の形と `_Filing` の記録を使う。Redmine の呼び出しは `domains/tickets` を通す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `RedmineFiling.create` | 残した指摘を 1 件起票し、記録に `redmine#<番号>` が残り URL が残らない。起票した本文の最後の行が目印で、`matches_finding` が真 | 2 回目の cross-review で増えない。別の worktree で、手元の書き込みの記録が無いまま同じ PR の cross-review を走らせても増えない（記録の `redmine#<番号>` を `issues` で読み、検索でも目印で見つける）。応答を失った起票の打ち直しで 1 件のまま | 422 で `_Filing` の記録に公開できる理由が残る |
| `record_body`・`record_entries`（`RedmineFiling.issues_url`） | `redmine#123` を書いた記録を読み戻すと `redmine#123` になる | — | `issues_url` を GitHub の URL のままにすると記録から番号が消えて落ちる |
| `RedmineFiling.ticket_trusted` | 今の Redmine の利用者か、記録の `ticket_account_ids` の利用者が作ったチケットを信用し、同じ指摘を 2 件にしない | 別の利用者が状態の無い環境で打ち直しても、記録の `ticket_account_ids` の利用者のチケットを信用する。GitHub の ID と同じ数の Redmine の利用者 ID は、`issue_account_ids` にあっても信用しない | ほかの利用者が目印を書いたチケットは信用せず、起票を抑えられない。`author_id` が 0 なら信用しない |
| `RedmineFiling.issues` | `redmine#<番号>` を受けて、同じ文字列をキーにした結果を返す | チケットの URL でも同じ番号を読む | 404 のチケットは `None` |
| `RedmineFiling.search` | 閉じたチケットも見つける。見つけたチケットの `Listed` に作者の ID と名前が入り、今の利用者の起票を `ticket_trusted` が信用して 2 件目を起票しない | 検索の 2 ページ目にある重複も見つける。見つけた 3 件を 1 回の一覧の照会で読み直し、番号ごとの GET が 0 件 | 読み切れない検索で重複なしとしない。401 で理由。読み直しで作者を取らずに検索の結果から `Listed` を作ると、`author_id` が 0 で信用されず落ちる |

## 棚卸し（`domains/backlog/`）

満たす決定: 決定 9・14、受け入れ条件 10

分け方の理由: 決定 14 の対応表のとおり、今の `issues_gh.py` と同じ名前の関数を `issues_redmine.py` に置き、`cli.py` が管理先でどちらかのモジュールを選ぶ。呼び出し側（`actions.py`・`reparent.py`・`settle.py`・`tables.py`）はモジュールを引数で受ける。対応先の無い操作は、関数を置かずに `UNSUPPORTED` の表に理由を持たせ、呼び出し側が報告に出す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `open_issues` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext) -> list[dict[str, Any]]` | 設定のプロジェクトの開いたチケットを `read.ticket_list`（`subproject_id=!*` つき。サブプロジェクトのチケットを含めない）で全ページ読み、棚卸しの形にする。棚卸しの形のトラッカー・優先度・対象バージョンは、ID と名前（`to_ticket` の `*_name`）を持つ |
| `closed_since` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, since: str) -> list[dict[str, Any]]` | `since` 以降に閉じた、設定のプロジェクトのチケットを返す（`read.ticket_list`。サブプロジェクトのチケットを含めない） |
| `versions` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext) -> list[Version]` | 設定のプロジェクトで使える対象バージョンを、ID・名前・所有するプロジェクトつきで返す（`read.version_list`） |
| `resolve_version` | `domains/backlog/issues_redmine.py` | 新設 | `(versions: Sequence[Version], name: str, project_id: int) -> Version` | 名前から 1 つのバージョンを決める。決められなければ `AmbiguousVersion` |
| `issue` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int) -> dict[str, Any]` | 1 件を棚卸しの形で返す |
| `set_version` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int, version: Optional[int]) -> WriteResult` | 対象バージョンを `write.set_attrs` で変える |
| `create_issue` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, title: str, body: str, origin: str) -> WriteResult` | `write.create` で起票する |
| `parent_of` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int) -> Optional[int]` | 親チケットの番号を返す |
| `set_parent` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int, parent: Optional[int]) -> WriteResult` | 親チケットを `write.set_attrs` で変える |
| `close_with_comment` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int, body: str) -> WriteResult` | 理由の注記を持つ `rejected` の状態の変更を `write.set_status` で送る |
| `edit_body` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int, human_text: str) -> WriteResult` | 本文の訂正として、人が書いた部分を `human_text` に置き換え、NDF のセクションはそのまま残して `write.update_body` で送る。GitHub の `gh issue edit --body` に当たる |
| `issues_module` | `domains/backlog/cli.py` | 新設 | `(main: Path) -> ModuleType` | 管理先で `issues_gh` か `issues_redmine` を返す |

`issues_gh` の関数は `gh: GitHub` を、`issues_redmine` の関数は `ctx: TicketsContext` を第 1 引数に取る。呼び出し側は `issues_module` と同時に第 1 引数の値も受け取り、引数の型を見ない。読み取りは `domains/tickets/read.py` の関数だけを、書き込みは `write.py` の関数だけを使う。

**`edit_body` は、本文の更新と同じ番号ごとのロック（`BodyLocks`）の中で読んで書く。** 進捗記録の更新と重なっても、どちらかの書き込みが他方の変更を消さないためである。画面での人の編集との重なりは、設計書の「人の編集との重なり」のとおり結果に出す。

**対象バージョンは、名前でなく ID と所有するプロジェクトで持つ。** Redmine のプロジェクト別のバージョンの一覧は、ほかのプロジェクトから共有されたバージョンも返す（[バージョンの API](https://www.redmine.org/projects/redmine/wiki/Rest_Versions)）。そのため、名前から ID への辞書にすると、同じ名前の 2 つを区別できない。`resolve_version` は、次の順で 1 つに決める。

| 同じ名前の候補 | 結果 |
| --- | --- |
| 設定のプロジェクトが所有するものが 1 つ | それを使う |
| 設定のプロジェクトが所有するものが無く、共有されたものが 1 つ | それを使う。報告に所有するプロジェクトを示す |
| 設定のプロジェクトが所有するものが 2 つ以上、または所有するものが無く共有されたものが 2 つ以上 | `AmbiguousVersion`。変えずに、候補の ID と所有するプロジェクトを報告に出す |
| 無い | 変えずに、名前が見つからないことを報告に出す |

- `set_version`・`create_issue`・`set_parent`・`close_with_comment`・`edit_body`
  - 副作用: Redmine への書き込み

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `open_issues`・`closed_since`・`versions`・`issue`・`parent_of` | `RedmineError` | 読み取りの失敗・キーが無い | アダプター | 止める | 理由 | 打ち直せる |
| `set_version`・`create_issue`・`set_parent`・`close_with_comment`・`edit_body` | `WriteError` | 422・読み直しの不一致・結果不明 | `write.py` | そのチケットの反映を止め、ほかのチケットは続ける | 報告にチケットと理由 | 打ち直せる（同じ値なら送らない） |
| `actions.py` など | `UNSUPPORTED` の操作 | 順位の表・マイルストーンの作成・ラベルの付け替え | `UNSUPPORTED` の表 | 既定値で続ける（行わない） | 報告に操作と理由 | — |
| `resolve_version` | `AmbiguousVersion` | 同じ名前のバージョンが 2 つ以上・見つからない | 候補の数 | 既定値で続ける（そのチケットの対象バージョンを変えない） | 報告に名前と候補の ID・所有するプロジェクト | 利用者が名前か ID を指定し直す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `UNSUPPORTED` | 定数（操作 → 理由） | `domains/backlog/issues_redmine.py` | 決定 14 の表の「対応先なし」と「読み取りだけ」の行 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `open_issues`・`closed_since`・`versions`・`issue`・`set_version`・`create_issue`・`parent_of`・`set_parent`・`close_with_comment`・`edit_body` | `issues_gh` の同じ役目の関数 | `grep -n "^def " src/ndf/domains/backlog/issues_gh.py` | 名前と返す形を合わせる。中身は Redmine の語なので新設 |
| `issues_module` | 無し | — | 新設 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `open_issues` | 開いたチケットを、トラッカーと優先度の名前つきで返す | 250 件を全件読む。一覧のリクエストに `subproject_id=!*` がある（確かめるのはリクエストだけ） | 読み取りの失敗で止まる |
| `edit_body` | 人が書いた部分が訂正され、NDF のセクションは変わらない | 進捗記録の更新と続けて呼んでも、どちらの変更も残る | — |
| `close_with_comment` | 理由の注記と `rejected` を 1 回の更新で送る | 既に閉じていれば送らない | — |
| `resolve_version` | 設定のプロジェクトの同じ名前のバージョンを選ぶ | 共有されたものだけが 1 つなら、それを選ぶ | 同じ名前が 2 つで変えない |
| `actions.py` | — | — | 順位の表の操作が報告に理由つきで出る |

## GitHub に書く参照（`core/issue_docs.py`・`requirements_decide.py`・`run_trailer_decide.py`・`worker.py`・`domains/release/`）

満たす決定: 決定 1・16、受け入れ条件 21

分け方の理由: 参照の形を作るのは `core/tracker.github_ref`・`bare_refs` だけにし、各モジュールはそれを呼ぶ。`#<番号>` だけの形の検査は、今の closing keywords の検査（`ndf worker closing-check`）を広げて置く。止める場所と対象の番号の出所は、設計書の「GitHub に書く形」の表のとおりである。GitHub へ出す前の追加の照合は置かない（決定 16）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `origin_issues` | `core/issue_docs.py` | 変更 | 変えない | `redmine#<番号>` と `<url>/issues/<番号>` の「元の Issue」も読む |
| `closing_commits` | `core/worker.py` | 変更 | `(repo: git.Git, base: str, numbers: Collection[int] = ()) -> list[ClosingHit]` | `numbers` が空でなければ、件名と本文の `bare_refs(text, numbers)` の当たりも `ClosingHit` にする。空なら今のとおり |
| `ticket_ref_hits` | `core/worker.py` | 新設 | `(title: str, body: str, numbers: Collection[int]) -> tuple[str, ...]` | PR の題と本文の `#<番号>` だけの形と closing keywords を返す（題だけでも止める）。呼ぶのは `_cmd_closing`（`--title`・`--body-file` があるとき）と `progress/issue_values.issue_values`（`--pr-title`） |
| `_cmd_closing` | `core/worker.py` | 変更 | 引数 `--ticket <番号>`（繰り返し可）・`--title <題>`・`--body-file <本文>` を足す | `redmine` で `--ticket` が無ければ `invalid` で止まる。`--ticket` の番号を `closing_commits` に渡し、`--title` か `--body-file` があれば `ticket_ref_hits` も当てる。`redmine` 以外では、足した引数が無ければ今のとおり |
| `_closing_detail` | `core/worker.py` | 変更 | `(hits, prefix: str = "") -> str` | `prefix` が `redmine` なら `（redmine#番号）` の形へ直すよう案内する。空なら今のとおり `（#番号）` |
| `system_prompt` | `core/worker.py` | 変更 | `(kind, state_dir, skills_dir, sources=(), ref_prefix: str = "") -> str` | worker へ渡す規則文（`WORK_RULES`）の「課題は `件名 （#12）` の参照の形で指す」を、`件名 （{ref_prefix}#12）` の差し込みにする。`ref_prefix` が `redmine` なら `件名 （redmine#12）` と指示する。空なら今のとおり。呼ぶ `ndf worker run`（`_cmd_run`）は、作業場所のメインディレクトリの `kind_of` が `redmine` のとき `redmine` を渡す。`closing-check` と `pr.json` が `（#123）` のコミットを止めるので、指示を変えないと worker が指示どおりに書いたコミットで PR の作成が止まる |
| `run_lines` | `core/run_trailer_decide.py` | 変更 | 引数 `prefix: str = ""` を足す | PR の本文の「通した工程」の「対象の Issue」と「確認の表」の行で、番号を `{prefix}#<番号>` で書く（`redmine` では `対象の Issue: redmine#7 redmine#9`・`確認の表: redmine#7 <パス>`）。`Refs` の行は書かない。呼ぶ `progress/records.py` は `redmine` のとき `redmine` を渡す |
| `parse_trailer` | `core/run_trailer_decide.py` | 変更 | `(body: str, prefix: str = "") -> Optional[Trailer]` | 「対象の Issue」と「確認の表」の番号を `prefix` から組んだ形（`_NUMBER`・`_TABLE` を `^{prefix}#([1-9][0-9]*)$`・`^{prefix}#([1-9][0-9]*) (\S+)$` にする）で読む。`prefix` が空なら今のとおり。呼ぶ `acceptance_record.py` は、`referenced_issues` と同じ `prefix` を渡す |
| `referenced_issues` | `domains/release/acceptance_record.py` | 変更 | 引数 `prefix: str = ""` を足す | `_REFS` を `prefix` から組み、`redmine` では `Refs redmine#<番号>` の行だけを拾う（GitHub の closing keywords の番号は拾わない）。呼ぶ側は記録を作るリポジトリの `kind_of` で渡す |

`worker.args.schema.json` の `closing-check` に、`--ticket`・`--title`・`--body-file` を足す。

**この設計では、`pr.json` を差し込みの値 `ref_prefix` で、書き方と確かめ方を切り替えるように変える。** これまでの `pr.json` は、`run` が本文に `Refs #<番号>` を足し、`probe` が既存の PR の本文にその形の行があるかを確かめていた。`params.json` に `ref_prefix`（既定は空）を足し、`refs` の説明を「`Refs <ref_prefix>#<番号>` で載せる」に改める。`ndf progress` は `redmine` で `redmine` を入れる（`progress/invoke.py`）。変えた後の `pr.json` の `run` は、`Refs ${ref_prefix}#<番号>` を本文に足す。`probe` は、既存の PR の本文に `Refs ${ref_prefix}#<番号>` の行があるかを確かめる。`ref_prefix` が空でなければ、`run` は題と本文にするコミットの件名と本文から `redmine#` を除く。除いた文に `#<番号>` が残るときは、PR を作らずに `stopped`（`cause.kind` は `invalid`）で止まる。シェルの中の比べだけなので、起動の回数は増えない。

次のファイルは、参照の文字列を `github_ref` で作る・読むだけである。シグネチャは変えない。設定に `url` を置いたリポジトリ（`RedmineConfig.url_public` が真）でだけ、`ticket_url` の URL も書く。

- `requirements_decide.py`・`record_read.py`

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `closing_commits`・`ticket_ref_hits` | 当たりがある | `#<番号>` だけの参照 | 正規表現 | 止める（今の closing keywords と同じ） | 当たった語とコミットか題・本文 | 直して打ち直す |
| `_cmd_closing` | `invalid` | `redmine` で `--ticket` が無い | 引数 | 止める | `--ticket` を足して打つ案内。終了コード 2 | 打ち直す |
| `pr.json` の `run` | `stopped` | `ref_prefix` があり、件名と本文に `#<番号>` が残る | シェル | PR を作らずに止める | 当たったコミットの件名 | コミットを直して打ち直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `ticket_ref_hits` | `worker.closing_words`・`tracker.bare_refs` | `grep -rn CLOSING src/ndf` | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `ticket_ref_hits` | `redmine#123` だけなら空 | 本文とコミットが正しく題だけに `#123` | 題の `#123` で止まる |
| `closing_commits` | `numbers` が空なら今のとおり | `redmine#123` のコミットは当たらない | `numbers=(123,)` で `（#123）` のコミットが当たる |
| `system_prompt` | `ref_prefix="redmine"` の規則文が `（redmine#12）` の形を指示する | `ref_prefix` が空で今のとおり `（#12）` | `redmine` の規則文に `（#12）` の形の指示が無い |
| `_cmd_closing` | `redmine` で `--ticket 123 --title 題` を受ける | `github` で足した引数が無くても今のとおり | `redmine` で `--ticket` が無いと `invalid`。`--title` の `#123` で止まる |
| `referenced_issues` | `prefix="redmine"` で `Refs redmine#123` を読んで 123 を返す | `prefix` が空で今のとおり | `redmine` で `Refs #123` を拾わない |
| `run_lines`・`parse_trailer` | `prefix="redmine"` で書いた「対象の Issue」と「確認の表」の行を、同じ `prefix` で読むと番号とパスが戻る | `prefix` が空で今のとおり `#7` の形 | `prefix="redmine"` で書いた行に `#<番号>` だけの形が無い。`prefix="redmine"` で `対象の Issue: #7` の行を読むと None |
| `pr.json` | `ref_prefix=redmine` で本文に `Refs redmine#123`、既存の PR の確かめも同じ形 | `ref_prefix` が空で今のとおり | 件名に `（#123）` を持つコミットから PR を作らない |
| 参照の行（`requirements_decide`） | `url` を設定に置いたリポジトリで `redmine#123` と URL を書く | 設定に `url` を置かないリポジトリでは URL を書かない | — |

## ブランチの判定と作業場所の用意（`progress/model.py`・`units_guard.py`・`domains/worktree/`・`domains/release/process_pulls.py`）

満たす決定: 決定 15、受け入れ条件 19・20

分け方の理由: 決定 15 のとおり、作業の全体のブランチの名前は `<branch_prefix><番号>-<要約>` にし、`sprint/` と同じに扱う。手元の判定は `core/tracker.is_work_branch` だけが行う（「Issue の管理先」の分け方の理由）。`process_pulls` は今も、PR を開いてからの `.ndf/project.json` の各バージョンの設定を読んでいるので、今の `classify_with_history` が読む項目を足す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `create` | `domains/worktree/create.py` | 変更 | `ticket: Optional[int] = None, summary: Optional[str] = None` を足す | `--ticket` と `--summary` から名前を組み立て、`redmine` で新しく切る `sprint/` と形の違う名前を止める |
| `ticket_branch` | `domains/worktree/create.py` | 新設 | `(main: Path, name: Optional[str], ticket: Optional[int], summary: Optional[str], exists: bool) -> str` | 設計書の「作業の全体のブランチを作るコマンド」の表に従って名前を決めるか、理由を示して止める |
| `classify_with_history` | `domains/release/process_pulls.py` | 変更 | 変えない | 各版の設定から `issues.primary` と `issues.redmine.branch_prefix` も読む |
| `judge` | `domains/release/process_pulls.py` | 変更 | 変えない | 接頭辞を読めない版があり、ほかの版で決まらなければ `UNDECIDED` を返す |

次のモジュールは、`startswith(branch_prefix("sprint"))` の箇所を `is_work_branch` に置き換えるだけである。

- `progress/model.py`・`units_guard.py`・`merged_decide.py`・`cleanup.py`

`merged_decide.SPRINT_PREFIX` は定数のまま残すと別の判定が増えるので消す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `ticket_branch` | `RefError` | 要約の形・`redmine` で新しく切る `sprint/`・`<branch_prefix>` で始まり形が違う名前 | 表の条件 | 止める | 形と `--ticket`・`--summary` の案内。終了コード 2 | 何も作らない |
| `judge` | `UNDECIDED` | 読めない版 | 各版の読み取り | 呼び出し元へ返す（今の `UNDECIDED` の扱い） | 今のとおり | 今のとおり |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `ticket_branch` | `--ticket` と `--summary` | `work_branch_name` の名前 |
| `ticket_branch` | 名前を丸ごと、既にある | 今のとおりその名前 |
| `ticket_branch` | 名前を丸ごと、新しく、`redmine`、`sprint/` で始まる | 止める |
| `ticket_branch` | 名前を丸ごと、新しく、`<branch_prefix>` で始まり `<branch_prefix><数字>-<要約>` でない | 止める |
| `ticket_branch` | `feat/issue-<番号>-<名前>`、または `redmine` でない | 今のとおりその名前 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `ticket_branch` | `domains/worktree/create.py` の名前の受け取り | 関数一覧 | 既にあるかの判定（ローカルと origin）は使う。名前の組み立ては `tracker.work_branch_name` を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `ticket_branch` | `feature/123-add-x` を作る | 既にあるブランチ `sprint/…` と、既にあるブランチ `feature/foo` は、その名前のまま作れる | 新しく切る `sprint/x` と、新しく切る `feature/foo`（`<branch_prefix><数字>-<要約>` の形でない）は止まる |
| `classify_with_history` | 旧接頭辞の PR を工程の PR と判定する | PR を開いた後に `issues.primary` は `redmine` のまま `branch_prefix` だけを `feature/` から `ticket/` へ変えた履歴で、head `feature/123-x`（旧接頭辞）も head `ticket/123-x`（今の接頭辞）も工程の PR（`PROCESS`）。`issues.primary` が `github` だった版の `branch_prefix` だけに合う head は工程の PR にしない（`OUTSIDE`） | 読めない版があれば `UNDECIDED` |
| `merged_decide`・`cleanup`・`units_guard` | `feature/123-x` を `sprint/` と同じに保護する | — | — |


## `issues/` の文書の片付け（`domains/records/issues_cmd.py`・`issues_conditions.py`・`issues_entry.py`・`domains/tickets/read.py`）

満たす決定: 決定 1・2・8、受け入れ条件 2、不変条件 I1・I5

分け方の理由: `ndf records issues check`・`propose`・`cleanup`・`cleanup --purge` は、`issues/<番号>/` の番号で課題の開閉を読む。閉じていれば、文書を片付けの候補にする。完全に削除する直前の確かめ（`issues_conditions.check`）も同じ値を使う。今の実装は、この番号を GitHub の Issue として読む。読むのは、`issues_cmd.issue_states` と、`issues_conditions._read` の `issue(number:)` の照会である。`redmine` のリポジトリでは番号はチケット番号なので、このまま残すと、同じ番号の無関係な GitHub の Issue が閉じているだけで、作業中のチケットの文書が退避と削除へ進む。削除は戻せないので、開閉はチケットから読み、読めなければ「確かめられない」にして進めない。

**この設計では、開閉の読み取りを `domains/tickets/read.py` の 1 つの関数に置き、片付けの各モジュールはそれを引数で受ける。** 今の `issues_cmd.py` は `issues_cleanup` と `issues_purge` を import している。開閉を読む関数を `issues_cmd.py` に置くと、下の 2 つが `issues_cmd` を import し返して依存の輪ができる（Value 9）。`domains/tickets/` は `domains/records/` を読まないので、`read.py` に置けば輪は生じない。`issues_conditions.py` は、メインディレクトリの管理先から、渡す関数を 1 つ決める（`states_of`）。

**管理先は、片付けのどのコマンドでも、根ごとにそのメインディレクトリ（`places.main_dir(root)`）の設定で決める。** `kind_of` は渡した場所の `.ndf/project.json` を読む。Skill `worktree` は、`ndf records issues check --root "$main_dir" --root "$wt"` を打つ。その `$wt` の worktree が、設定を持たないことがある（`redmine` へ切り替える前のブランチなど）。根そのものの設定で決めると、その根だけが GitHub の Issue を読んでしまう。一方、`check` は `--root` に別のリポジトリの作業場所も並べて受け、番号をリポジトリごとに分けて読む。そのため、最初の根の 1 つの設定ですべての根を決めてもいけない。読み取りの単位は次のとおりにする。

- `redmine` のメインディレクトリを持つ根: メインディレクトリごとに 1 回、そのメインディレクトリの `states_of` で読む
- ほかの根: 今のとおり GitHub のリポジトリごとに 1 回、`issue_states` で読む

**開閉は、番号をまとめた一覧の照会で読む。** 片付けに要るのは閉じているかだけなので、`read.ticket`（注記つきの 1 件ずつの GET）は使わない。`GET /issues.json?issue_id=<番号をカンマで並べる>&status_id=*` を 1 ページの上限（100 件）ごとに読む。GitHub の今の読み取り（1 回の GraphQL の照会）と同じく、片付けのコマンドを 1 回打つごとの呼び出しは、チケットが 100 件までなら 1 回である。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `closed_states` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, numbers: Iterable[int]) -> ClosedStates` | 番号ごとに閉じているか（`closed`）、読めなかった番号（`unread`）、読めなかった理由と直し方の文（`reason`。すべて読めたら `None`）を返す。`reason` は `RedmineError` の種類から作る（`no_key` は `REDMINE_API_KEY` とキーを入れた会話で打つこと、`no_endpoint`・`endpoint_mismatch` は `REDMINE_URL` と比べた値、`endpoint_from_project` はそのファイルのパス、401・403 は HTTP の状態と権限、無応答は時間の上限の秒、応答に無い番号はその番号が見えないこと）。`Client.tickets({"issue_id": "<番号,…>", "status_id": "*"})` を 100 件ずつ読む。閉じているかは、各チケットを `with_closed` に通して決める（応答の `status.is_closed` があればその値、無ければ `Client.statuses` の状態の ID ごとの `is_closed`）。状態の一覧に無い ID のチケットは読めなかった番号にする。応答に無い番号（404・権限で見えないもの）は読めなかった番号にする。`read.ticket` は呼ばず、コピーを読まず・置き換えない。キーが無いプロセスと、`client_of` が止まるとき（`no_endpoint` など）、照会の失敗（401・403・無応答）では、すべての番号を読めなかった番号にする |
| `states_of` | `domains/records/issues_conditions.py` | 新設 | `(main: Path) -> Optional[StatesFn]` | `tracker.kind_of(main)` が `redmine` なら、`closed_states` に `tickets.context_of(main)` を結び付けた関数を返し、ほかは `None` を返す。`StatesFn` は `Callable[[Iterable[int]], ClosedStates]` |
| `_repo_states` | `domains/records/issues_cmd.py` | 変更 | `(dirs, hubs, states_for: Callable[[Path], Optional[StatesFn]]) -> dict[str, ClosedStates]` | 根ごとに `states_for(places.main_dir(root))` を求める。`StatesFn` が返った根は、読み取りのキーを `redmine:<メインディレクトリ>` にして、メインディレクトリごとに 1 回その関数で読む。`None` の根は、今のとおり GitHub のリポジトリごとに 1 回 `issue_states` で読み、`reason` は `None` にする。呼ぶ `check` は `states_for` に `issues_conditions.states_of` を渡し、根ごとの読み取りのキーで結果を引く |
| `_report` | `domains/records/issues_cmd.py` | 変更 | `(items, unread, reasons: Mapping[str, str] = {}) -> dict[str, Any]` | 読めなかった番号があるとき、`reasons`（読み取りのキーごとの `reason`）が空なら今のとおり「開閉を GitHub から読めなかった」の文にする。空でなければ「チケット N 件の開閉を Redmine から読めなかった」に、理由と直し方の文を並べる |
| `issues_conditions.check` | `domains/records/issues_conditions.py` | 変更 | `(hub, targets, states: Optional[StatesFn] = None)` | `states` があれば、課題の開閉を GitHub の照会に入れず（`_read` の `i:<番号>` の選択を作らない）、`states` で読む。移した先が今もあるかの確かめは今のとおり GitHub で読む。`states` が無ければ今のとおり |
| `_verdict` | `domains/records/issues_conditions.py` | 変更 | 開閉を引数で受ける | 読めなかった番号は今の `None` と同じく `unknown` にし、`Verdict.reason` は今のとおり符号 `UNREADABLE` のままにする（`issues_purge._report` が完全一致で読めなかった行を選び、`_apply` が行の `reason` に保存するため）。`ClosedStates.reason` があれば、その文を `Verdict` に足す欄 `detail: Optional[str] = None` に入れる |
| `Verdict`・`_apply`・`report_warnings` | `domains/records/issues_conditions.py`・`issues_purge.py`・`issues_quarantine.py` | 変更 | `Verdict` に `detail` を足す | `_apply` は `Verdict.detail` を結果の行の欄 `detail` に写す（行の `reason` には今のとおり符号を入れる）。`report_warnings` は、行に `detail` があれば、残した文書の文の後ろにその文を並べる |
| `cleanup_list`・`purge` | `domains/records/issues_cleanup.py`・`issues_purge.py` | 変更 | 変えない | 受けたメインディレクトリで `states_of(main_dir)` を呼び、`issues_conditions.check` へ渡す。`issues_cmd` は import しない |
| `drive_entry` | `domains/records/issues_entry.py` | 変更 | 変えない | `redmine` では背景の削除を起動しない。キーを持つプロセス（前景の `next`）では、今と同じ `due_lists` で対象があるときだけ、同じプロセスの中で `purge(st, main, hub, None)` を 1 回打つ（`--due` と同じ対象。確かめられなかった行（`tried`）は確かめ直さない）。キーを持たないプロセス（背景の `work`）では何もしない |
| `with_purge` | `domains/records/issues_entry.py` | 変更 | 変えない | `redmine` では背景の削除を起動しない。キーを持つプロセスでは、今の `purge_ended`（`purge(st, main, hub, <ID>, include_retries=True)` を 1 回）を同じプロセスで打つ。キーを持たないプロセスでは打たず、`warnings` に `ndf records issues cleanup --purge --machine <ID> --with-retries` を載せ、`out["next"]` にも同じコマンド（`_cleanup_command` が作る形。今の `purge` が止まったときに `next` へ入れるものと同じ）を入れる。`wait` はこの `out` をそのまま返すので、完了の結果の `next` に続きのコマンドが出る |
| `wait`・`_cmd_wait` | `progress/run.py` | 変更 | `wait(st, machine_id, timeout, sleep, *, clock, env, cwd: Optional[Path] = None)`。`_cmd_wait` は今捨てている `_cwd` を `cwd` に渡す | `redmine`（`tracker.kind_of(places.main_dir(cwd))`）で、返す結果がステートマシンの完了か中止のとき（`report` の `Action.DONE` と中止）、`command.issue_docs`（`progress/issue_docs_port.py` の `IssueDocs`。注入されていなければ何もしない）の今ある口 `with_purge(out, st, cwd, machine_id, warnings)` を `launched=False` で呼ぶ。`progress` は `domains` を読まないので、`issues_entry` を直接呼ばない。キーの有無による扱い（あれば同じプロセスで `purge_ended`、無ければ `cleanup --purge --machine <ID> --with-retries` を `warnings` と `next` に載せる）は `with_purge` の `redmine` の分岐が持つ。`IssueDocs` の型は変えない。`cwd` が `None` なら今のとおり |
| `issues_purge.py` の選び方 | `domains/records/issues_purge.py` | 変えない | — | `due_lists`・`_is_due`・`_select_lists`・`_retriable` はそのまま使う。`next` の入口は `due_lists`（未試行の行だけ）、完了・中止の後は `machine_id` と `include_retries=True` で選ぶ今の 2 つの選び方を、呼ぶ側が使い分ける |

`ClosedStates` は、`domains/tickets/read.py` に置く `NamedTuple` である。項目は `closed: dict[int, bool]`・`unread: frozenset[int]`・`reason: Optional[str]` である。今の `issue_states` の 2 つの値に、Redmine の停止の理由を運ぶ `reason` を足した形である。`_repo_states` は、GitHub の結果も `reason=None` の同じ型にそろえる。

**`redmine` では、退避した文書の削除はキーを持つ前景のコマンドの中で進める。** これまで、`next`・`work` の入口は、続きの要る一覧があれば削除を背景のプロセスへ回していた。完了・中止の後の削除は、入口が背景の削除を起動していなければ同じプロセスで同期に打ち、起動していれば背景へ回していた。ただし、スプリントの完了はふつう `next` が起動した背景の `work` の中で起きる。この設計で手を入れなければ、`redmine` では背景のプロセスも `work` もキーを持たないので、開閉を毎回確かめられずに `unknown` になる。その結果、承認して退避した文書が自動では片付かない（Value 6）。`work` の出力は `work.log` へ追記されるだけなので、`work` の警告に載せたコマンドも利用者に届かない。受け入れ条件 22 が禁じるのは子へキーを渡すことで、キーを持つ前景のプロセス自身が削除することは禁じていない。そこで、この設計では `redmine` で次のようにする。

| 時機 | 打つ所 | 対象 | Redmine の照会 |
| --- | --- | --- | --- |
| 前景の `next` の入口 | `drive_entry` | `due_lists` で選ぶ一覧（未試行の行だけ。`tried` の行は確かめ直さない） | 対象があるときだけ、`purge` 1 回の中でメインディレクトリごとに 1 回（100 件まで） |
| 前景の `wait` が完了・中止を返すとき | `wait` → `IssueDocs.with_purge` → `purge_ended` | そのスプリントの一覧と、ほかの終わったスプリントの `tried` の行（今の完了・中止の後と同じ） | `purge` 1 回の中で 1 回 |
| 前景で完了・中止を記録したとき（`next` の中で完了したときなど） | `with_purge` → `purge_ended` | 同上 | 同上 |
| 利用者か AI が手で打つ | `ndf records issues cleanup --purge --machine <ID> --with-retries` | 同上 | 同上 |
| 背景の `work` | 打たない | — | 0 回 |

**確かめられなかった行（`tried`）を確かめ直すのは、完了・中止の後と手のコマンドだけにする。** 削除されたチケットや権限で見えないチケットは一覧の照会の応答に無いので、何度読んでも `unknown` のまま残る。`next` の入口でも確かめ直すと、そうした行が 1 つ残るだけで、以後の `next` のたびに Redmine と GitHub（移した先）の照会が走り、応答も遅れる。今の GitHub の扱い（`tried` の行は完了・中止の後と手で打ったときだけ確かめ直す）と同じ上限にする。`next` の入口では `due_lists` が `tried` の行を数えないので、未試行の行が無ければ照会は 0 回である。

**開閉を確かめられずに残した行には、続けるコマンドを警告に載せる。** 今の削除は、`unknown` の行を `tried=True` にして残し、停止にはしない。`--due` の削除（`_is_due`・`_candidates(retry_tried=False)`）は `tried` の行を対象から外すので、`--due` を打っても進まない。そのため、`redmine` で開閉を読めなかった行（理由 `UNREADABLE`）があれば、削除の報告の警告にコマンドを載せる。載せるのは、そのスプリントの `ndf records issues cleanup --purge --machine <ID> --with-retries` である。手順書にも、この形で打つことを書く。手順書は、課題管理ツールごとの事情の参照文書 `skills/development-workflow/references/issue-trackers.md` である。`--purge` だけでは引数の誤りになり、`--due` では `tried` の行が進まない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `closed_states` | 読めなかった番号 | キーが無い・401・403・無応答・`REDMINE_URL` が無い・設定の `url` と違う・プロジェクトの設定が `REDMINE_URL` を定義している・応答に無い番号 | `client_of` と照会の例外・応答の番号 | 既定値で続ける（その番号の開閉を「確かめられない」にし、`reason` に理由と直し方を入れる） | `check` は「チケット N 件の開閉を Redmine から読めなかった」と `reason` の文（`_report`）。削除は警告に `reason` の文 | `reason` のとおり直して、キーを入れた会話で打ち直す |
| `issues_conditions.check` | `unknown` | 開閉を確かめられない | `_verdict` | 退避と削除をしない（行は `tried=True`、`reason` は `UNREADABLE` で残る） | 今の `UNREADABLE` の報告に、行の `detail`（Redmine の理由と直し方）と、警告の `ndf records issues cleanup --purge --machine <ID> --with-retries` を足したもの | キーを入れた会話でそのコマンドを打つ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `closed_states` | 3 件の番号を 1 回の `GET /issues.json?issue_id=…&status_id=*` で読み、閉じているかを返す。`include=journals` の GET とコピーの書き込みが 0 件 | 250 件を 3 回の照会で読む。`status.is_closed` の無い応答では状態の一覧で決める | 応答に無い番号は読めなかった番号。キーの無いプロセスでは、コピーがあってもリクエスト 0 件ですべて読めなかった番号になり、`reason` に `REDMINE_API_KEY` の案内が入る。`no_endpoint`・`endpoint_mismatch`・`endpoint_from_project`・401 で、それぞれ違う `reason` になる |
| `check`・`_repo_states`（`redmine`） | 閉じたチケットの文書だけが片付けの候補になり、GitHub の Issue の照会が 0 件 | 設定の無い worktree をメインディレクトリと並べて `--root` に渡しても、その根の番号もチケットから読む。同じ番号の閉じた GitHub の Issue があっても、開いたチケットの文書は候補にならない。`redmine` のリポジトリと `github` のリポジトリの根をどちらの順で並べても、前者はチケットから、後者は GitHub の Issue から読む | キーが無いと、停止の文が「Redmine から読めなかった」と `REDMINE_API_KEY` の案内になり、「GitHub から読めなかった」にならない |
| `issues_conditions.check`（`redmine`） | 完全な削除の前の確かめで、閉じたチケットと移した先があれば `ok` | `github` では今のとおり 1 回の照会で開閉と移した先を読む | 開いたチケットは `broken`、読めないチケットは `unknown` で、削除しない |
| `drive_entry`・`with_purge`・`wait`（`redmine`） | キーを持つ `next` の入口で、終わったスプリントの未試行の行の文書が同じプロセスの中で削除され、背景のプロセスを起動しない。背景の `work` で完了したスプリントは、前景の `wait` が完了を返すときに削除される | `tried` の行だけが残る一覧では、`next` の入口の Redmine と GitHub の照会が 0 件。`tried` の行は、完了を返す `wait` と `cleanup --purge --machine <ID> --with-retries` で削除まで進む。`purge` の呼び出しは時機ごとに 1 回 | キーを持たない `work` では削除しない。開閉を読めずに残した行の報告の警告と、完了を返す `wait` の `warnings`・`next` に `cleanup --purge --machine <ID> --with-retries` が載る。キーの無いプロセスの `with_purge` が、返す `out` の `next` にそのコマンドを入れる（`issues_entry` の単体で確かめる） |
| `_verdict`・`_apply`・`report_warnings`（`redmine`） | Redmine を読めずに残した行の `reason` が `UNREADABLE` のままで、`issues_purge._report` が読めなかった行に数え、警告に `--with-retries` のコマンドと `detail` の理由が並ぶ | `detail` が無い行（`github`）の警告は今のまま | — |
| 依存の向き | `issues_cleanup`・`issues_purge`・`issues_conditions` が `issues_cmd` を import しない（今の import の検査で確かめる） | — | — |
| `wait`（`redmine`） | 完了を返す `wait` が、注入した `IssueDocs` の `with_purge` を `launched=False` で 1 回呼ぶ | `cwd` を渡さない呼び出しと `github` では呼ばない | 注入されていなければ何もしない |

## 設定と表・手順書

満たす決定: 決定 6・8・15・17、受け入れ条件 3・15・18・26

この構成要素は関数を持たない。足す行と項目は次のとおりで、どれも設計書の「入出力のコントラクト」が中身を持つ。

| ファイル | 足すもの |
| --- | --- |
| `contracts/schemas/ndf-settings/project.schema.json`・`skills/development-workflow/schemas/project.schema.json` | `issues.redmine`（`url`（任意）・`project`・`statuses`・`branch_prefix`） |
| `contracts/domains/env.json` | `REDMINE_API_KEY`（`secret: true`）・`REDMINE_URL` |
| `contracts/domains/entrypoints.json`・`docs/contracts/commands.md` | `ndf tickets` のサブコマンド（`show`・`search`・`list`・`create`・`note`・`edit`・`status`・`parent`） |
| `contracts/domains/ndf-files.json` | `tickets-root` |
| `contracts/schemas/io/tickets.args.schema.json`・`tickets.result.schema.json` | 引数と結果の形、`create`・`note` の内容の形、NDF が起動した AI が返す書き込みの案の形 |
| `contracts/schemas/io/progress.args.schema.json`・`worktree.args.schema.json` | チケットを指す書き方・`--pr-title`・`--ticket`・`--summary` |
| `contracts/limits/redmine.request.json` | 時間の上限・探索のページの上限 |
| `contracts/templates/pr.json`・`params.json` | 差し込みの値 `ref_prefix` と、それで切り替える `Refs` の行の書き方・確かめ方・件名の検査（「GitHub に書く参照」） |
| `contracts/schemas/io/worker.args.schema.json` | `closing-check` の `--ticket`・`--title`・`--body-file` |
| `contracts/worker/kinds.json` | 作業の定義の欄 `optional_outputs`（結果ファイルにあれば形を確かめて渡し、無くても欠けにしないキー。先頭の `summary` の欄の説明にも足す）。`retrospective` は `outputs` を空のまま、`optional_inputs` に `pr`、`optional_outputs` に `retro_url`（振り返りの全文を投稿した PR のコメントの URL）を持つ。`summary` には、全文の置き場とチケットへ辿る経路は参照文書のセクション 8「振り返りの置き場」に、全文に載せる内容はセクション 9「GitHub に載せる内容」に従うことを、`redmine` の分岐を書かずに足す（決定 17。`redmine` で入力の `pr` の PR のコメントへ投稿して `retro_url` を返すことは、セクション 8 が持つ。設計書の「振り返りの記録」） |
| `contracts/schemas/result.schema.json` | `$defs/outputs` の `retro_url`（`https://github.com/<所有者>/<リポジトリ>/pull/<番号>#issuecomment-<識別子>` の形の文字列）。`additionalProperties: false` なので、無いと `require_outputs` が形の違う値と判定する |
| `contracts/workflow/context.schema.json` | 文脈のキー `retro_url`（同じ形）。工程の値の確かめが閉じた語彙で照らすため |
| `contracts/workflow/stages/retrospective.json` | `metadata.ndf` の `optional_inputs` に `pr`、`outputs` と `optional_outputs` に `retro_url`。`outputs` に無いと、`plan_runs.finished` が結果の `retro_url` を捨てる |
| `skills/development-workflow/references/issue-trackers.md`（新設） | 課題管理ツールごとの事情の参照文書（決定 17）。目次と各セクションの中身は設計書の「手順と課題管理ツールごとの事情」の表のとおりで、どのセクションも GitHub Issues と Redmine の 2 列で書く。手順の本文で使う語とセクションの対応の表を冒頭に置く。手順の文書の中でこの文書だけが `gh issue` と `ndf tickets` のコマンドを並べ、`redmine` の事情（接続の設定・キーを持つ会話の始め方・工程を通せない起動の形・`branch_prefix` を変えないこと・原文を引用しないこと）を持つ |
| `contracts/worker/kinds.json` の `requirements`・`design`・`design-detail` | `summary` に、チケットの原文の扱いとチケットを指す書き方は参照文書のセクション 9「GitHub に載せる内容」とセクション 2「チケットを指す書き方」に従うことを足す。`redmine` の分岐は書かない（決定 17）。これらの worker は Skill を読んで書くが、起動指示にもセクションを指す 1 文を載せ、Skill の手順を読み落としても原文を書かないようにする（`retrospective` と同じ扱い） |
| `contracts/data/ndf-common-principles.md` | C8 の行の改訂（決定 6） |

**各手順書は、次の表のとおり、GitHub 固有の書き方を抽象化した語と参照文書のセクションへ寄せる（決定 17）。** どの行も `redmine` の分岐を足さない。書き換えた後の手順は、GitHub Issues のリポジトリでも、参照文書の GitHub Issues の列のコマンドで今と同じ操作になる。

| 手順書 | 今の GitHub 固有の書き方 | 書き換えた後の語 | 指すセクション |
| --- | --- | --- | --- |
| `skills/development-workflow/SKILL.md` | 範囲外の起票・作業の全体のブランチ（`sprint/<名前>`）の書き方 | 課題管理ツールにチケットを起票する・作業の全体のブランチを作る | 4・10 |
| `skills/development-workflow/references/context-window.md` | 「状態を戻す」の表の行 1 の `gh issue view <番号> --json body` と、行 3 の `closedByPullRequestsReferences` | チケットの進行を読む・チケットの実装の PR を引く | 3 |
| `skills/out-of-scope/SKILL.md` | 起票先が開発対象のときの `gh issue list --search`・`gh issue comment`・`gh issue create` | チケットを探す・チケットに由来を残す・課題管理ツールにチケットを起票する（上流のリポジトリへの起票は今のまま） | 4 |
| `skills/requirements-design/SKILL.md`・`references/spec-template.md` | 手順 1 と「リクエスト（原文）」の欄の原文の引用、題の `（#<番号>）` | チケットの内容を載せる・チケットを指す書き方で書く | 9・2 |
| `skills/design/SKILL.md` | 手順 3・6 で設計書にチケットの内容を載せる所、closing keywords を書かない理由 | チケットの内容を載せる・チケットを指す書き方で書く | 9・2 |
| `skills/backlog-refinement/SKILL.md`・`references/no-work.md`・`references/overhaul.md` | `gh issue list --state open`（`SKILL.md` の手順 2A の前に本文の欠けを一度に読む所と、`overhaul.md` の手順 1 で未完了の全件を固定する所）・`gh issue close --reason "not planned"`・`SKILL.md` の親 issue の候補の `gh api .../sub_issues` | 開いたチケットを全件読む・やらないとして閉じる・親の子を読む（マイルストーン・sub-issue・ラベルは NDF の語のまま） | 3・6・7 |
| `skills/backlog-refinement/SKILL.md` の「課題の保存先が GitHub でないときは検査せず」 | 本文の欠けの検査を GitHub だけで行う分岐 | 「課題管理ツールが開いたチケットの全件を本文つきで返せないとき（`markdown`）は検査せず」に改める。`redmine` では `ndf tickets list` の本文で、GitHub と同じく検査する | 3 |
| `skills/backlog-refinement/references/grouping.md` | 親子を結ぶ `gh api --method POST .../sub_issues`・親の子を読む `gh api .../sub_issues`・子の親を読む GraphQL の `parent` | 親子を結ぶ・親の子を読む・子の親を読む | 7 |
| `skills/progress-tracking/SKILL.md` | `gh issue close --comment`（Redmine の列では `--note-file` に当たる）・`gh issue view --json state`・`gh issue reopen`・まとめ用の 1 行目の一覧の `gh issue edit --body-file`・閉じる条件 3 の本文の「振り返り:」の行 | チケットを閉じる・開き直す・チケットの本文を直す・振り返りへ辿る記録がチケットにある | 6・5・8 |
| `skills/progress-tracking/SKILL.md` の `close-release` の結果の表 | `stopped`（`precondition`）の行の「何も閉じていないか、状態ファイルを読めない。理由を報告の『失敗』に載せる」 | 「結果に `next` があれば、それを打ってから `close-release` を打ち直す（`ask` のキーがあれば `summary` の案内に従って埋める）。`next` が無ければ、理由を報告の『失敗』に載せる」に改める。課題管理ツールごとの分岐にしない | 5・6 |
| `skills/retrospective/SKILL.md` | 本文へ「振り返り:」の行を足す `gh issue view`・`gh issue edit --body-file`、Issue へのコメント、起票済みの課題を本文とコメントから探す `gh search issues --match body --match comments` | 振り返りを置く・振り返りへ辿る経路をチケットに作る・チケットを探す | 8・9・4 |
| `skills/worktree/SKILL.md` | `ndf worktree create sprint/<名前>` | 作業の全体のブランチを作る | 10 |
| `skills/pr/SKILL.md` | コミットの `（#123）`・PR の本文の `Refs #<番号>`・`closing-check` の引数 | チケットを指す書き方で書く | 2 |
| `skills/merged/SKILL.md` | 本文の `Refs #N` からの拾い方・`gh issue view --json state` | チケットを指す書き方を読む・チケットを読む | 2・3 |
| `skills/estimate/SKILL.md`・`references/rules.md` | 手順 1 の `gh issue view`・手順 4 の `gh issue list --state closed --search`・手順 5 の `createdAt`・`closedAt`・`rules.md` の `gh issue edit --body-file` | チケットを読む・チケットを探す・チケットの本文を直す | 3・4・5 |
| `skills/issue-plan-strategy/SKILL.md`・`references/parallel-plan.md` | `gh issue view <num>`・重複の統合の `gh issue close --duplicate-of` | チケットを読む・重複として閉じる | 3・6 |
| `skills/issue-plan-strategy/references/sprint-plan.md` | マイルストーンの説明の「並列の組」の表を読む `gh api repos/{owner}/{repo}/milestones` | マイルストーンの説明を読む（Redmine では表が無いときの手順で進める） | 7 |
| `skills/plan-to-spec/SKILL.md` | 手順 2 の `gh issue view` | チケットを読む | 3 |

### 単体テストの観点

| 対象 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| スキーマ | 設計書の例の設定が通る | — | 必須の項目の欠けで落ちる |
| 承認ゲート | 定義が 2 つのまま（受け入れ条件 18） | — | — |
