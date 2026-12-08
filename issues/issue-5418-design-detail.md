# development-workflow: Redmine のチケットを、GitHub の Issue と同じ運用で読み書きできるの詳細設計（#5418）

- 元の設計書: [issue-5418-design.md](./issue-5418-design.md)
- 決定の中身: [issue-5418-design-decisions.md](./issue-5418-design-decisions.md)
- 受け入れ条件: [issue-5418-requirements.md](./issue-5418-requirements.md)

この詳細設計は、設計書の構成要素をファイルと関数の粒度へ下ろす。新設する関数は 2 つ以上あり、既存の関数の受ける値も変える。`worktree create` は引数を足す。`request_json` は `RequestOptions` に項目を足し、`answerable_request` は受ける値を足すが、この 2 つのシグネチャは変えない。そのため、設計書に畳まずに別ファイルにした。以下の「新設」「変更」は、この設計で作る関数・変える関数を指す。

## モジュールマップ

触るファイルだけを示す（`*` は新設）。パスは `plugins/ndf/src/ndf/` からの相対である。

```text
ndf/
├── cli.py                              起動の直後に API キーを取り出す・設定の変更を観測する
├── adapters/
│   ├── http.py                         制御文字を許す JSON の読み取りの指定を足す
│   ├── git.py                          読み替えの設定（insteadOf）を 1 回で読む関数を足す
│   ├── redmine.py *                    REST API の呼び出しと応答の変換・キーの保持
│   ├── launch_records.py               回答の記録の共通部分を tickets の回答にも使う
│   └── run_log.py                      保持したキーを伏せ字の対象に足す
├── core/
│   ├── tracker.py *                    管理先の設定・参照の書き方・作業の全体のブランチの判定
│   ├── issue_body.py                   BodyStore の Redmine の実装・記録の注記の形
│   ├── refs/__init__.py                redmine では GitHub の Issue を番号で読まない
│   ├── issue_docs.py / requirements_decide.py / run_trailer_decide.py / worker.py
│   │                                   `redmine#<番号>` の参照を書いて読む・`#<番号>` の形を止める
├── domains/
│   ├── tickets/ *                      __init__.py・outbox.py・approval.py・read.py・send.py・publish.py・cli.py
│   ├── hooks/guards/launch_answer.py   tickets の質問への回答を記録する
│   ├── hooks/guards/tickets_config.py * ツールの呼び出しのたびに設定の変更を観測する
│   ├── hooks/guards/tickets_publish.py * シェルツールの push と PR・PR のコメントの書き込みの前に公開の承認を照らす
│   ├── relay/                          session_env.py・hub.py・wrapper_launch.py
│   ├── worktree/                       create.py・cli.py・merged_decide.py・cleanup.py
│   ├── loop/ records/ release/ materials/  入力の読み取りと書き込みを管理先の部品に替える
│   ├── crossreview/                    leftover.py・cli.py・cli_report.py
│   └── backlog/                        issues_redmine.py *・cli.py・actions.py・reparent.py・settle.py・tables.py
└── progress/                           command.py・run.py・records.py・issue_values.py・invoke.py・
                                        units_criteria.py・units_guard.py・model.py・plan/（__init__.py・cli.py・idle.py・report.py）
```

依存の向きは次の順である（各行が次の行へ依存する）。

1. `cli.py`・`progress/`・`domains/<工程>/`
2. `domains/tickets/`
3. `core/tracker.py`・`core/issue_body.py`
4. `adapters/redmine.py`
5. `adapters/http.py`

`domains/crossreview/` と `domains/backlog/` は `core/tracker.py` と、`domains/tickets/` の `outbox.py`（積む操作）・`read.py`（読み取り）・`send.py` の `send_inner`（承認の要らない書き込みを送る）だけを読む。`adapters/redmine.py` は直接読まない（設計書の「構成要素」の図）。`domains/tickets/` から `progress/plan/` へは、開いている `tickets_pending` のリクエストを読む呼び出しと、その回答を記録する呼び出しの 2 本だけがある。`progress/plan/` は `domains/tickets/` を読まないので循環しない。`core/tracker.py` は HTTP も状態ディレクトリも読まない。

分け方の理由: 決定 2（管理先の部品にインターフェースを集め、Redmine の呼び出しは既存の HTTP の層に作る）・決定 3（書き込みは送信待ちに積み、1 つの処理だけが送る）。

この設計では、`domains/tickets/` を役割ごとのファイルに分ける。ロックを取って行を足す処理（`outbox.py`）、署名と照合（`approval.py`）、Redmine を読んでコピーを置く処理（`read.py`）、書き込みを出す処理（`send.py`）、GitHub へ出す前の承認（`publish.py`）を別のテストで縛るためである。Redmine へ書き込む関数を呼ぶのは `send.py` の中だけにする。そうすると、不変条件 I1 を「`adapters/redmine.py` の書き込みの関数（`Client.create`・`update`）を呼ぶのは `send.py` だけ」という import の検査で確かめられる。読み取りの関数（`Client.ticket`・`tickets`・`search`・`project_id`・`versions`・`current_user`）を呼ぶのは `read.py` と `send.py` だけにする。起票（`domains/crossreview/`）と棚卸し（`domains/backlog/`）は、この 2 つのファイルの公開する関数だけを使い、Redmine の呼び出しを自分では作らない。

`launch_answer.py` は `AskUserQuestion` だけに掛かる hook である。そのため、設定の変更の観測の hook は、この設計では、すべてのツールに掛かる別の hook（`tickets_config.py`）に分ける。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `core/tracker.py` | 新設 | 管理先の種類と Redmine の設定を読み、参照の書き方・作業の全体のブランチを判定する | `adapters/git`・表 `progress.json` | モジュール | `RedmineConfig`・`ConfigError`・`RefError`・`Ticket`・`Note`（新設）、`kind_of`・`redmine_config`・`config_raw`・`endpoint_of`・`parse_ref`・`ticket_url`・`github_ref`・`bare_refs`・`is_work_branch`・`prefix_history`・`work_branch_name`（新設） |
| `adapters/redmine.py` | 新設 | REST API を呼び、応答を NDF の語へ変換し、失敗を原因の分かる理由にする | `adapters/http.py` | `Client`・`RedmineError`・`Reply` | `take_key`・`held_key`・`Client.ticket`・`Client.tickets`・`Client.search`・`Client.project_id`・`Client.versions`・`Client.current_user`・`Client.create`・`Client.update`・`to_ticket`・`to_version`（新設） |
| `adapters/http.py` | 変更 | 制御文字を含む JSON を読めるようにする | — | `RequestOptions` | `RequestOptions.strict_json`（新設の項目）、`request_json`（変更） |
| `adapters/git.py` | 変更 | push の読み替えの設定とリモートの名前を 1 回で読む | — | `Git` | `Git.rewrite_rules`（新設）、`Git.rewrites_again`（変更） |
| `domains/tickets/__init__.py` | 新設 | 状態ディレクトリと設定をまとめた文脈を作る | `core/tracker.py`・`outbox.py` | `TicketsContext` | `context_of`（新設） |
| `domains/tickets/outbox.py` | 新設 | 送信待ち・内容・コピーを保存し、識別子・世代・状態を決める | `core/tracker.py`・`core/issue_body.py`・`adapters/launch_records.py` | `Store`・`Row`・`Entry` | `Store.open`・`base_of`・`enqueue`・`latest`・`append_state`・`current_record`・`pending_rows`・`edit`・`read_copy`・`write_copy`・`drop_copies`・`revoke_copy`・`prune`・`record_queue`・`reject_secrets`（新設） |
| `domains/tickets/approval.py` | 新設 | 接続の承認・質問・回答の署名と照合・端末の確認・設定で許可の範囲を扱う | `outbox.py`・`adapters/launch_records.py` | `ApprovalLine`・`Question` | `SCOPE`・`SCOPE_VERSION`・`config_digest`・`sign`・`current_approval`・`unsigned_approval`・`revoke`・`observe`・`connect_terminal`・`connect_question`・`connect_request`・`write_question`・`write_question_text`・`verified_answer`・`confirm_terminal`・`in_scope`（新設） |
| `domains/tickets/read.py` | 新設 | キーを持つプロセスで Redmine を読んでコピーを置き、キーを持たないプロセスではコピーを返す。起票と棚卸しの読み取りの窓口 | `outbox.py`・`approval.py`・`adapters/redmine.py` | `CopyResult` | `ensure_copies`・`ticket_list`・`search_all`・`version_list`・`client_for`（新設） |
| `domains/tickets/publish.py` | 新設 | GitHub へ出す前の C5 の承認の質問・回答の照合・承認の記録・公開の前の照合 | `approval.py`・`core/tracker.py` | `PublishTarget`・`PublishLine`・`PushPlan`・`Refusal` | `publish_targets`・`push_plan`・`hold_publish`・`publish_question`・`publish_request`・`publish_check`・`publish_run`・`public_text`・`superseded_ids`・`drop_superseded`・`drop_branch_waits`（新設） |
| `domains/hooks/guards/tickets_publish.py` | 新設 | シェルツールの `git push`・`gh pr create`・`gh pr edit`・`gh pr comment` の前に `publish_check` を呼び、通らなければ公開の待ちを書いて止める。待ちは消さない（消すのは NDF 自身の公開の処理の `drop_superseded`） | `domains/tickets/publish.py` | モジュール | `check`（新設） |
| `domains/tickets/send.py` | 新設 | 承認を確かめた書き込みだけを送り、読み直して状態を足す唯一の処理 | `outbox.py`・`approval.py`・`adapters/redmine.py`・`progress/plan` | `SyncResult`・`Prepared` | `sync`・`send_inner`・`send_one`・`prepare`・`precondition`・`verify`・`resolve_unknown`・`settle_plan_requests`（新設） |
| `domains/tickets/cli.py` | 新設 | `ndf tickets` のサブコマンドを受ける | `domains/tickets/*` | モジュール | `main`・`_connect`・`_revoke`・`_show`・`_search`・`_add`・`_pending`・`_edit`・`_sync`・`_publish`（新設） |
| `core/issue_body.py` | 変更 | Redmine では最新の記録の注記を読み、新しい記録の注記を送信待ちに積む。記録の注記は、GitHub では Issue の本文の `## 進行` などに書いていた NDF の記録を、Redmine のチケットへ注記（journal）として追記したもの | `domains/tickets/outbox.py` は呼び出し側が渡す | `RedmineBodies`・`RecordQueue` | `RedmineBodies.read`・`RedmineBodies.read_many`・`RedmineBodies.write`・`encode_block`・`decode_block`・`latest_block`・`id_line`・`body_store`（新設）、`BodyStore`・`rewrite`（変更） |
| `adapters/launch_records.py` | 変更 | 起動の承認と tickets の承認が同じ記録の仕組みを使う | — | モジュール | `answer_row`・`write_row_at`・`rows_at`（新設。基点のディレクトリの fd と名前で開く）、`write_row`・`whole_rows`（シグネチャは変えず、パスの親を開いて新設の口を呼ぶ） |
| `domains/hooks/guards/launch_answer.py` | 変更 | tickets の質問への回答も、署名を付けて記録する | `domains/tickets/approval.py` | モジュール | `check`（変更）、`_tickets_request`（新設） |
| `domains/hooks/guards/tickets_config.py` | 新設 | ツールの呼び出しのたびに設定のハッシュを照らし、変わっていれば取り消しの行を足す | `domains/tickets/approval.py` | モジュール | `check`（新設） |
| `cli.py` | 変更 | 起動の直後にキーを取り出し、設定の変更を観測する | `adapters/redmine.py`・`domains/tickets/approval.py` | モジュール | `main`（変更） |
| `adapters/run_log.py` | 変更 | 取り出したキーも伏せ字にする | — | モジュール | `add_secret`（新設）、`secret_values`（変更） |
| `domains/relay/session_env.py` | 変更 | 子の環境から `REDMINE_API_KEY` を外す | — | モジュール | `child_env`（変更） |
| `domains/relay/hub.py` | 変更 | spawn する会話の環境で `REDMINE_API_KEY` を空文字にする | — | モジュール | `spawn_env`（変更） |
| `domains/relay/wrapper_launch.py` | 変更 | 利用者が端末で起動したラッパーだけ、起動し直す会話へキーを戻す | `adapters/redmine.py` | モジュール | `restored_key_env`（新設） |
| `progress/plan/__init__.py` | 変更 | `tickets_pending` のリクエストに `sent`・`not_sent` を許す | — | モジュール | `answerable_request`（変更） |
| `progress/plan/cli.py` | 変更 | 種類 `tickets_pending` のリクエストを開く | — | モジュール | 名前だけ（引数の値を 1 つ足す） |
| `progress/plan/idle.py`・`progress/plan/report.py`・`core/refs/__init__.py` | 変更 | `redmine` では GitHub の Issue を番号で読まない | `core/tracker.py` | モジュール | 名前だけ（呼ぶ前に `kind_of` を見る） |
| `domains/worktree/create.py`・`domains/worktree/cli.py` | 変更 | `--ticket` と `--summary` から作業の全体のブランチを作る | `core/tracker.py` | モジュール | `create`（変更）、`ticket_branch`（新設） |
| `progress/model.py`・`progress/units_guard.py`・`domains/worktree/merged_decide.py`・`domains/worktree/cleanup.py` | 変更 | `sprint/` の直接の比較をやめ、`is_work_branch` に聞く | `core/tracker.py` | モジュール | 名前だけ（`startswith(sprint)` の箇所を置き換える） |
| `domains/release/process_pulls.py` | 変更 | 各版の設定から `branch_prefix` も読み、工程の PR を判定する | `core/tracker.py` | モジュール | `classify_with_history`・`judge`（変更） |
| `progress/command.py`・`progress/run.py`・`progress/records.py`・`progress/issue_values.py`・`progress/invoke.py`・`progress/units_criteria.py` | 変更 | チケットを指す書き方を受け、管理先の部品を通して読み書きし、反映と送信待ちを分けて結果に出す | `core/tracker.py`・`core/issue_body.py`・`domains/tickets/` | モジュール | `issue_text`・`requirements_refs`（変更）、ほかは名前だけ |
| `core/issue_docs.py`・`core/requirements_decide.py`・`core/run_trailer_decide.py`・`core/worker.py` | 変更 | `redmine#<番号>` を書いて読み、`#<番号>` だけの参照を止める | `core/tracker.py` | モジュール | `origin_issues`・`closing_commits`（変更）、`ticket_ref_hits`（新設） |
| `domains/crossreview/push.py`・`domains/crossrefactor/local_gate.py`・`final_gate.py`・`domains/docrebuild/gate.py`・`domains/release/assemble.py` | 変更 | `redmine` のリポジトリで、NDF 自身が push する前に公開の承認を照らす | `domains/tickets/publish.py` | モジュール | 名前だけ（push の直前に `publish_check` を呼ぶ） |
| `domains/loop/acceptance.py`・`acceptance_release.py`・`domains/records/cli.py`・`close_release.py`・`cleanup_stage.py`・`domains/release/acceptance_prune.py`・`acceptance_record.py`・`record_read.py`・`domains/materials/cli.py` | 変更 | 判定の規則は変えず、入力の読み取りと書き込みを管理先の部品に替える | `core/tracker.py`・`domains/tickets/` | モジュール | `cleanup_stage.cleanup_tickets`（新設）、ほかは名前だけ |
| `domains/crossreview/leftover.py`・`cli.py`・`cli_report.py` | 変更 | 起票先のインターフェースの Redmine の実装を使う。PR のコメントへ書き戻す前に公開の承認を照らす | `core/tracker.py`・`domains/tickets/outbox.py`・`read.py`・`send.py`・`publish.py` | `RedmineFiling`・`TicketPending` | `RedmineFiling.search`・`recent`・`issues`・`create`・`post`・`edit`（新設）、`primary_of`（変更） |
| `domains/backlog/issues_redmine.py` | 新設 | 棚卸しの読み書きを Redmine の語で行う | `domains/tickets/` | モジュール | `open_issues`・`closed_since`・`versions`・`issue`・`set_version`・`create_issue`・`parent_of`・`set_parent`・`close_with_comment`・`correction_note`・`resolve_version`・`UNSUPPORTED`（新設） |
| `domains/backlog/cli.py`・`actions.py`・`reparent.py`・`settle.py`・`tables.py` | 変更 | 読み書きのモジュールを管理先で差し替え、対応先の無い操作の理由を報告に出す | `issues_gh.py`・`issues_redmine.py` | モジュール | `issues_module`（新設）、ほかは名前だけ |

次のファイルは関数を持たないので、表に載せない。

- 設定と表
  - `contracts/` のスキーマ・`env.json`・`entrypoints.json`・`ndf-files.json`
  - `hooks/guards.json`・`limits/redmine.request.json`・`tickets.*.schema.json`
- 手順書
- テストのファイル

どれを足すかは設計書の「設計の結果」と「内部のデータと定数」（各節）にある。

## Issue の管理先（`core/tracker.py`）

満たす決定: 決定 1・2・15・16、受け入れ条件 2・19・20・21・23・24

分け方の理由: 決定 2 のとおり、GitHub か Redmine かを判定するのはこのモジュールだけにする。この設計で HTTP と状態ディレクトリを読まない純粋な関数にするのは、設定と参照の判定を Redmine のサーバー無しで縛るためである。作業の全体のブランチの判定（`is_work_branch`）は、ブランチの判定を使う 5 か所（設計書の「構成要素」のブランチの判定）が同じ答えを返すように、1 つの関数にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `kind_of` | `core/tracker.py` | 新設 | `(main: Path) -> str` | `.ndf/project.json` の `issues.primary` を `"redmine"`・`"github"`・そのほかの値のまま返す。未設定と読めないファイルは `"github"` とみなさず今の `primary_of` と同じ値を返す |
| `redmine_config` | `core/tracker.py` | 新設 | `(main: Path) -> RedmineConfig` | `issues.redmine` を読み、必須の項目・`url` の形・`branch_prefix` の形を確かめて返す |
| `config_raw` | `core/tracker.py` | 新設 | `(main: Path) -> Mapping[str, Any]` | 接続の承認のハッシュに使う値（`issues.primary` の値と `issues.redmine` の全体）を 1 回だけ読んで、`{"primary": …, "redmine": …}` の形で返す |
| `endpoint_of` | `core/tracker.py` | 新設 | `(url: str) -> str` | 接続先（`url` の SHA-256 の先頭 16 文字）を返す |
| `parse_ref` | `core/tracker.py` | 新設 | `(text: str, cfg: RedmineConfig) -> int` | `redmine#123`・`<url>/issues/123`・`#123`・`123` をチケット番号にする |
| `ticket_url` | `core/tracker.py` | 新設 | `(cfg: RedmineConfig, number: int) -> str` | チケットの URL を返す |
| `github_ref` | `core/tracker.py` | 新設 | `(number: int) -> str` | GitHub に書く参照 `redmine#<番号>` を返す |
| `bare_refs` | `core/tracker.py` | 新設 | `(text: str, numbers: Collection[int]) -> tuple[str, ...]` | 対象の番号を `#<番号>` だけの形か closing keywords の形で書いた箇所を返す（`redmine#<番号>` は返さない） |
| `prefix_history` | `core/tracker.py` | 新設 | `(main: Path, base: str) -> Optional[frozenset[str]]` | ベースブランチの `.ndf/project.json` の履歴のうち、`issues.primary` が `redmine` だった版に現れた `issues.redmine.branch_prefix` の値の集合。読めなければ `None` |
| `is_work_branch` | `core/tracker.py` | 新設 | `(branch: str, main: Path, base: str) -> bool` | 作業の全体のブランチか（`sprint/`、今の接頭辞、履歴の接頭辞のどれかで `<接頭辞><数字>-` に当たるか）を返す。今の管理先が `redmine` でなくても、履歴の接頭辞で照らす |
| `work_branch_name` | `core/tracker.py` | 新設 | `(cfg: RedmineConfig, number: int, summary: str) -> str` | `<branch_prefix><番号>-<要約>` を組み立て、要約の形を確かめる |

この設計では、`kind_of` の返り値を文字列のままにする。`markdown` など今の値を `github` に丸めると、今の分岐（`leftover.primary_of`）と違う振る舞いになるためである（受け入れ条件 24）。工程の各コマンドは `kind_of(main) == "redmine"` だけで分け、ほかの値では今の経路を通す。

- `prefix_history`
  - 事後条件: git の子プロセスの数は、設定を変えたコミットの数によらない。結果の保存先に同じベースのコミットの結果があれば 1 回（`git rev-parse <base>`）、無ければ 3 回（`rev-parse`・`git log`・`git cat-file --batch`）である。同じプロセスで同じ `(main, base)` を 2 回呼んでも 2 回目は git を打たない（`functools.lru_cache`）
  - 副作用: `git rev-parse <base>`、結果が無いときだけ `git log --format=%H <base> -- .ndf/project.json` と、そこで得た全コミットの `<sha>:.ndf/project.json` を標準入力で 1 回に渡す `git cat-file --batch`。結果の保存先（状態ディレクトリの `branch-prefixes/<所有者>/<リポジトリ>.json`。ベースのコミットの SHA と接頭辞の集合）の読み書き
- `is_work_branch`
  - 事前条件: 呼び出し側は、ブランチの判定を使う 5 か所（承認の検査・マージ済みの判定・後片付け・単位の検査・リリース処理）のどれでも、この関数だけを使う
  - 事後条件: `prefix_history` が `None` のとき、`sprint/` と NDF の接頭辞以外のブランチも `True` を返す（保護を外す側へ倒さない。設計書の「作業の全体のブランチかの判定は、すべての経路で同じ履歴を使う」）。管理先を `redmine` から GitHub へ切り替えた後も、履歴にある接頭辞のブランチは `True` のままである。保護が終わるのは、`sprint/` のブランチと同じく、マージされて後片付けで消えたときだけである
  - 副作用: `sprint/` か NDF の接頭辞（`feat/`・`design/`・`release/`）で始まるブランチでは git を読まない。それ以外のブランチでも、下の「履歴を読むリポジトリ」に当たらなければ git を読まない。当たるときだけ `prefix_history` を通して git を読む

**履歴を読むのは、旧接頭辞のブランチがありうるリポジトリだけにする。** 次のどれかに当たるリポジトリである。どれも、ファイルの有無か今の設定の読み取りで分かり、git を起動しない。

- 今の `issues.primary` が `redmine`
- 今の `.ndf/project.json` に `issues.redmine` がある（GitHub へ戻した後も、旧接頭辞のブランチを保護するために残している）
- このマシンの状態ディレクトリに、このリポジトリの `approvals.jsonl` か履歴の結果の保存先がある

Redmine を一度も使っていない GitHub のリポジトリは、どれにも当たらないので、ブランチの判定で git の起動は増えない。管理先を GitHub へ戻すときに `issues.redmine` を消すと、Redmine を使っていない別のマシンでは旧接頭辞のブランチを保護しない。そのため、手順書（`references/redmine.md`）には、管理先を戻した後も、旧接頭辞のブランチを後片付けで消すまでは `issues.redmine` を残すと書く。

結果の保存先を使うのは、`ndf` の CLI と hook が 1 回ずつ別のプロセスで動くためである。プロセスの中だけのキャッシュでは、次のプロセスがまた履歴を読む。ベースのコミットが進まない間は、`rev-parse` の 1 回で済む。保存先を読めない・書けないときは、保存せずに履歴を読んで答える（遅くなるだけで、答えは変わらない）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `redmine_config` | `ConfigError(field)` | 必須の項目の欠け・`url` が `https://` で始まらない・`branch_prefix` の形の違反か NDF の接頭辞との重なり・`statuses` の値が整数でない | 項目ごとの確かめ | 呼び出し元へ返す | 停止理由に項目名（例: `issues.redmine.statuses.done`）。終了コード 2 | 後始末なし。設定を直して打ち直す |
| `parse_ref` | `RefError(text)` | GitHub の URL・接続先の違う URL・別のベースパス・数字でない | URL をそろえて比べた後 | 呼び出し元へ返す | 正しい書き方（`redmine#<番号>` と `<url>/issues/<番号>`）を示す。終了コード 2 | 書き方を直して打ち直す |
| `work_branch_name` | `RefError(summary)` | 要約が `[a-z0-9]+(-[a-z0-9]+)*` に合わない | 正規表現 | 呼び出し元へ返す | 形を示す。終了コード 2 | 要約を直して打ち直す |
| `is_work_branch` | 保護する側へ倒す | `prefix_history` が `None` | 返り値 | 既定値で続ける（`True`） | 無し | 次のプロセスで読み直す |
| `prefix_history` | `None` を返す | git の失敗・履歴の 1 版が JSON として読めない | `git.GitError`・`ValueError` | 既定値で続ける（`is_work_branch` が保護する側へ倒す） | 無し | 次のプロセスで読み直す |

`prefix_history` で読めない版を 1 つでも見つけたら全体を `None` にするのは、読めた版だけの集合で判定すると、読めない版の接頭辞のブランチの保護が外れるためである。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `is_work_branch` | `sprint/` で始まる | `True`（管理先によらない。`redmine` へ切り替える前に始めた作業も保護する） |
| `is_work_branch` | NDF の接頭辞（`feat/`・`design/`・`release/`）で始まる | `False`（git を読まない） |
| `is_work_branch` | `redmine`、今の接頭辞で `<接頭辞><数字>-` に当たる | `True` |
| `is_work_branch` | 履歴を読むリポジトリで、管理先によらず、履歴の接頭辞（`redmine` だった版の `branch_prefix`）で `<接頭辞><数字>-` に当たる | `True`（GitHub へ切り替えた後も、切り替える前に始めた作業を保護する） |
| `is_work_branch` | 履歴を読むリポジトリで、履歴を読めない | `True` |
| `is_work_branch` | 履歴を読むリポジトリでない | `False`（git を読まない。今と同じ答え） |
| `is_work_branch` | 上のどれにも当たらない | `False`（`redmine` を一度も使っていないリポジトリでは、今と同じ答え） |

リリース処理（`process_pulls.classify_with_history`）も、PR を開いてからの版で `issues.primary` が `redmine` だった版の接頭辞で照らし、今の管理先を見ない。そのため、管理先を切り替えた後も、リリース側と後片付け・承認の検査で同じブランチの扱いが一致する。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `RedmineConfig` | 型（`url`・`project`・`statuses`・`approval`・`branch_prefix`） | `core/tracker.py` | `approval` は無い・読めない値なら `"each"` |
| `Ticket`・`Note` | 型（チケット番号・題・本文・注記・状態の ID・`is_closed`・`closed_on`・プロジェクトの ID・`to_ticket` のほかの項目・読んだ時刻） | `core/tracker.py` | — |
| NDF の接頭辞 | 表の値 | `contracts/workflow/progress.json` の `branch_prefixes`（今の唯一の保存先を読む） | — |
| 要約の形 | 定数 | `core/tracker.py` の `SUMMARY_FORM` | `[a-z0-9]+(-[a-z0-9]+)*` |

`Ticket` を `core/` に置くのは、`core/issue_body.py` と `domains/` の両方が読む型だからである。今の `adapters/` は `core/` を import しない。そのため、`adapters/redmine.py` の `to_ticket` は `Ticket` でなく NDF の語のキーを持つ `dict` を返す。`Ticket` は、`to_ticket` の辞書と読んだ時刻から `core/tracker.Ticket.of(raw, read_at)` で組み立てる。コピーを読む `outbox.read_copy` も、一覧の応答をコピーを通さずに返す `read.ticket_list` も、この 1 つの組み立て方を使う（下の「Redmine のアダプター」の分け方の理由）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `kind_of` | `domains/crossreview/leftover.py` の `primary_of` | `grep -rn "issues.primary\|\"primary\"" src/ndf` | 使う。`primary_of` を `core/tracker.py` へ移し、`leftover.py` からは再輸出する |
| `redmine_config`・`config_raw` | `.ndf/project.json` の読み取り（`domains/project/`） | `grep -rn "project.json" src/ndf/domains/project` | 読み取りの関数は使う。項目の確かめは Redmine 専用なので新設 |
| `endpoint_of` | `adapters/launch_records.py` の `canonical_sha` | 関数一覧 | 使えない。`canonical_sha` は JSON の正規化の全文のハッシュで、先頭 16 文字の規則を持たない。`hashlib.sha256` を直に使う |
| `parse_ref`・`ticket_url`・`github_ref` | `core/issue_docs.py` の `origin_issues` | 関数一覧 | 使えない。GitHub の参照だけを読む |
| `bare_refs` | `contracts/closing.py` の `CLOSING` | `grep -rn CLOSING src/ndf` | 使う（closing keywords の形）。`#<番号>` だけの形は新しい正規表現で足す |
| `prefix_history`・`is_work_branch` | `domains/release/process_pulls.py` の `classify_with_history`・`progress/model.py` の `branch_prefix` | `grep -rn "sprint/" src/ndf` | `branch_prefix` は使う。履歴の読み取りは `process_pulls` が PR ごとに GitHub から読むもので、手元の `git log` で読むこの関数とは読む先が違うので新設 |
| `work_branch_name` | `domains/worktree/create.py` の名前の確かめ | 関数一覧 | 使えない。今は名前を丸ごと受けるだけ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `kind_of` | `redmine`・`github` を返す | 未設定・`markdown`・読めないファイルで今の `primary_of` と同じ値 | — |
| `redmine_config` | 設計書の例の設定を読む | `approval` の欠けで `each`、`url` の末尾の `/` を除く | 項目ごとの欠け、`branch_prefix` に `feat/`・`feat/x/`・`sprint/` で `ConfigError` |
| `parse_ref` | 4 つの書き方で 123 | 大文字のホスト・末尾の `/`・`:443`・`.json` を受ける | GitHub の URL・別のベースパス・別のポートで `RefError` |
| `bare_refs` | `#123` と `Fixes #123` を返す | `redmine#123` と、対象でない番号の `#9` は返さない | — |
| `is_work_branch` | 今の接頭辞と `sprint/` で `True` | 履歴だけにある旧接頭辞で `True`。管理先を `github` に戻した後も旧接頭辞で `True` | 履歴を読めないとき `True`、`feat/issue-1-x` で `False`（git を呼ばない） |
| `is_work_branch`（git の回数） | Redmine を使っていない GitHub のリポジトリの `foo/bar` で git を 1 回も起動しない | `issues.redmine` を残した GitHub のリポジトリでは履歴を読む | — |
| `prefix_history` | 設定を変えたコミットが 3 件でも、git の子プロセスは 3 回 | 同じベースのコミットの 2 回目のプロセスは `rev-parse` の 1 回だけ | 1 版でも読めなければ `None` |
| `work_branch_name` | `feature/123-add-x` | 要約 1 語 | 大文字・空白・連続の `-` で `RefError` |

## Redmine のアダプター（`adapters/redmine.py`・`adapters/http.py`）

満たす決定: 決定 2・8・10、受け入れ条件 1・3・11・22・25

分け方の理由: 設計書の「ドメインモデル」の腐敗防止層として、Redmine の API の形（`issue.subject`・`journals`）はこのモジュールの中だけで扱う。設定は読まず、URL・キー・時間の上限を引数で受ける（設計書の「構成要素」）。`to_ticket` が `core/tracker.Ticket` を返さず NDF の語のキーを持つ `dict` を返すのは、`adapters/` が `core/` を読まない今の層の向きを保つためである。キーの保持（`take_key`・`held_key`）をここに置くのは、キーを使う唯一の場所がこのモジュールのリクエストの見出しで、ほかのモジュールはキーの値を読まずに「あるか」だけを聞けば足りるためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `take_key` | `adapters/redmine.py` | 新設 | `(environ: MutableMapping[str, str]) -> None` | `REDMINE_API_KEY` を環境から取り除いてモジュールの変数に持ち、伏せ字の対象に足す |
| `held_key` | `adapters/redmine.py` | 新設 | `() -> Optional[str]` | 保持したキーを返す（無ければ `None`） |
| `Client.ticket` | `adapters/redmine.py` | 新設 | `(self, number: int, journals: bool = True) -> dict[str, Any]` | `GET /issues/<番号>.json?include=journals` を読み、`to_ticket` で変換して返す |
| `Client.tickets` | `adapters/redmine.py` | 新設 | `(self, params: Mapping[str, str], max_pages: Optional[int] = None) -> Iterator[dict[str, Any]]` | `GET /issues.json` を 100 件ずつ `total_count` まで読む |
| `Client.search` | `adapters/redmine.py` | 新設 | `(self, words: str, max_pages: int) -> SearchResult` | `GET /search.json?q=<語>&issues=1&limit=100&offset=<n>` を `total_count` まで読み、開いた・閉じたチケットを探す。`open_issues` は付けない |
| `Client.versions` | `adapters/redmine.py` | 新設 | `(self, project: str) -> list[dict[str, Any]]` | `GET /projects/<識別子>/versions.json` を読み、`to_version` で変換して返す |
| `Client.project_id` | `adapters/redmine.py` | 新設 | `(self, identifier: str) -> Optional[int]` | `GET /projects/<識別子>.json` で数値の ID を返す。404 は `None` |
| `Client.current_user` | `adapters/redmine.py` | 新設 | `(self) -> int` | `GET /users/current.json` の利用者の ID を返す |
| `Client.create` | `adapters/redmine.py` | 新設 | `(self, body: bytes, hooks: SendHooks) -> Reply` | 組み立て済みのバイト列で `POST /issues.json` を送る |
| `Client.update` | `adapters/redmine.py` | 新設 | `(self, number: int, body: bytes, hooks: SendHooks) -> Reply` | 組み立て済みのバイト列で `PUT /issues/<番号>.json` を送る |
| `to_ticket` | `adapters/redmine.py` | 新設 | `(raw: Mapping[str, Any]) -> dict[str, Any]` | 応答を NDF の語へ変換し、改行を LF にそろえる。変換の規則は下の表 |
| `to_version` | `adapters/redmine.py` | 新設 | `(raw: Mapping[str, Any]) -> dict[str, Any]` | バージョンを `id`・`name`・`project_id`（所有するプロジェクト）・`sharing`・`status` にする |
| `request_json` | `adapters/http.py` | 変更 | 変えない（`RequestOptions` に `strict_json: bool = True` を足す） | `strict_json=False` のとき `json.loads(raw, strict=False)` で読む |

`Client.create`・`update` がバイト列を受けるのは、送るリクエストを承認と照らした内容そのものにするためである（設計書の「送信待ちの排他」の手順 2・4）。辞書を受けて中で直列化すると、送る直前にキーの順や空白が変わり、「送信中」の行のハッシュと送ったバイト列が一致しなくなる。そのため `request_json` に生のバイト列を渡す項目も要る。`RequestOptions` に `content: bytes | None = None` を足し、`body` と同時には渡せないようにする（両方あれば `ValueError`）。

**`Client.search` は、`open_issues` を付けずに呼ぶ。** Redmine の検索は、`open_issues` に値があれば（`0` でも）開いたチケットだけに絞る（[検索の処理](https://github.com/redmine/redmine/blob/master/app/controllers/search_controller.rb) の `params[:open_issues].present?`）。閉じたチケットも探すには、パラメーターそのものを省く。検索の結果はページに分かれる（[検索の API](https://www.redmine.org/projects/redmine/wiki/Rest_Search)）。`SearchResult` は、読んだ結果と `complete`（`total_count` まで読み切ったか）を持つ。`max_pages` を超えて読み切れないときは、`complete` を偽にして返す。呼び出し側は、`complete` が偽の結果を「重複が無い」の根拠にしない（起票では保留にする。下の「起票」）。

**`to_ticket` は、`verify` が送った値と比べられる形にそろえる。** 返す辞書のキーと変換は次のとおりである。

| キー | 応答の項目 | 変換 | 応答に項目が無いとき |
| --- | --- | --- | --- |
| `number` | `id` | 整数にする。一覧の応答の 1 件ずつにもある | （必ずある） |
| `subject`・`description` | 同じ名前 | 改行を LF にそろえる | `description` は空文字 |
| `notes` | `journals[].notes` | 改行を LF にそろえ、空の注記を除く | 空の並び |
| `journals` | `journals[]` | `id`・`user_id`・`created_on`・`details`（`property`・`name`・`old_value`・`new_value`） | 空の並び |
| `status_id`・`tracker_id`・`priority_id`・`assigned_to_id`・`category_id`・`fixed_version_id`・`project_id` | `status`・`tracker`・`priority`・`assigned_to`・`category`・`fixed_version`・`project` の `id` | 入れ子の `{id, name}` を `id` の整数にする | `None`（値が無い） |
| `parent_id` | `parent.id` | 整数にする | `None`（親が無い） |
| `start_date`・`due_date`・`estimated_hours`・`done_ratio` | 同じ名前 | そのまま | `None` |
| `custom_fields` | `custom_fields[]` | `{<id>: <value>}` の辞書。複数値の項目は値の並び | その ID のキーを持たない |
| `is_closed`・`closed_on` | `status.is_closed`・`closed_on` | そのまま | `False`・`None` |

送る内容では、値を外すときに空文字（`""`）を送る（Redmine は空文字の `fixed_version_id`・`parent_issue_id` を「無し」として保存する）。`verify` は、送った項目だけを比べる。送った値が空文字なら `None` と、整数の ID なら同じ整数と一致すれば反映とみなす。`parent_issue_id` は `parent_id` と比べる。`custom_fields` は送った ID ごとに比べ、応答にその ID が無いときは「確かめられない」として反映と数えない（失敗にし、理由にその ID を出す）。応答に無い項目を `None` とみなすのは、Redmine の取得の応答が値の無い関連（`fixed_version`・`parent` など）を出さないためである（[チケットの API](https://www.redmine.org/projects/redmine/wiki/Rest_Issues)）。

- `take_key`
  - 事後条件: `environ` に `REDMINE_API_KEY` が無い。`adapters/run_log.secret_values()` が保持したキーを返す
  - 副作用: 渡された環境（`os.environ`）を書き換える
- `Client.*`
  - 事前条件: `Client` は `domains/tickets` の `client_for` だけが作る。`url` は承認した設定の写しから作り、`guard`（`on_start` で呼ぶ承認の確かめ）を必ず渡す。`guard` の無い `Client` は作れない（コンストラクタの必須の引数）
  - 事後条件: ページ送りを含むどのリクエストも、ヘッダーを書き始める直前に `guard` を通る
  - 副作用: HTTP（見出し `X-Redmine-API-Key`。転送を追わない）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `take_key` | キーを保持しない | 環境に無い・空文字 | 環境の読み取り | 既定値で続ける（キーを持たないプロセスとして動く） | 無し | キーを入れた会話で起動し直す |
| `Client.*` | `RedmineError("no_key")` | `held_key()` が `None` | リクエストの前 | 呼び出し元へ返す | `REDMINE_API_KEY` と、キーを持つ会話で打つコマンド | 送らない。キーを入れた会話で打ち直す |
| `Client.*` | `RedmineError("auth" / "forbidden" / "not_found", status)` | 401・403・404 | 状態の番号 | 呼び出し元へ返す | HTTP の状態とチケット番号 | 読み取りでは、呼び出し側（`read.py`）が `revoke_copy` でそのチケットの失効の記録を置いてからコピーを消す |
| `Client.create`・`update` | `RedmineError("rejected", 422, errors)` | 入力の拒否 | 状態の番号と `errors` | 呼び出し元へ返す | Redmine が返した `errors` の文 | 内容は送信待ちに残る。`edit --field` で値を足して送り直せる |
| `Client.*` | `RedmineError("timeout" / "connect")` | `request_json` が `(0, None)` を返した | 返り値 | 呼び出し元へ返す。送る処理は、`on_send` が呼ばれたかどうかで扱いを分ける | 時間の上限の秒と、送信待ちの識別子 | 次の `sync` で扱う |
| `Client.*` | `RedmineError("refused", reason)` | `on_start` が理由を返した（`(-1, None)`） | 返り値 | 呼び出し元へ返す | 取り消されたこと | 送っていないことが確か。送信待ちへ戻る |
| `Client.*` | `RedmineError("redirect")` | 3xx | 状態の番号 | 呼び出し元へ返す | 状態と、`url` を確かめる案内 | 転送先へキーを送らない |
| `Client.*` | `RedmineError("server", status)` | 5xx | 状態の番号 | 呼び出し元へ返す。送る処理は、`on_send` が呼ばれていれば結果不明として扱う（下の `send_one`） | 状態の番号 | 読み取りは打ち直せる |
| `Client.create` | `RedmineError("no_id")` | 201 だが応答の本文から `issue.id` を読めない | 応答の本文 | 呼び出し元へ返す。送る処理は結果不明として扱う | 起票の識別子 | 次の `sync` の `resolve_unknown` |
| `Client.tickets` | `RedmineError("too_many")` | `max_pages` を超えた | ページの数 | 呼び出し元へ返す | 読んだ範囲 | 起票の探索では保留にする（送る処理） |
| `Client.search` | 読み切れない | `max_pages` を超えた | ページの数 | `complete` を偽にして返す | 読んだ範囲 | 起票では保留にする |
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
| `Client.*` | `adapters/http.py` の `request_json`・`SendHooks`・`RequestOptions` | `grep -n "SendHooks\|on_start" src/ndf/adapters/http.py` | 使う。`on_start`・`on_send` は #5215 で入っており、足すのは `strict_json` と `content` だけ |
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
| `to_ticket` | 親・対象バージョン・`custom_fields` を比べられる形にする。一覧の応答の 1 件ずつからチケット番号を残す | 対象バージョンと親が無い応答で `None` | — |
| `Client.create`・`update` | 渡したバイト列がそのまま送られる | — | 422 で `errors` の文、`on_start` の拒否で `refused` かつ差し替えの処理が呼ばれない、5xx で `server`、201 で ID の無い本文で `no_id`、見出しにキーがあり本文にキーが無い |
| `request_json` | `strict_json=False` で制御文字を読む | 既定（`True`）では今のとおり `(状態, None)` | `body` と `content` の両方で `ValueError` |

テストは `RequestOptions.transport` に差し替えの転送を渡し、実際のサーバーへ接続しない（受け入れ条件 25）。`httpx.MockTransport` は httpcore を通らないので、`on_start`・`on_send` を呼ぶ trace を出さない。そこで、テストの共通の部品に `TracingTransport` を置く。これは、応答を返す関数を呼ぶ前に、要求の `extensions["trace"]` を `http11.send_request_headers.started` で呼ぶ。`on_start` が止めれば応答を返す関数を呼ばずに止まり、通せば `.complete` で呼んでから応答を返す。今の `tests/adapters/test_claude_usage.py` の差し替えが、同じ形で trace を呼んでいる。拒否のテストでは、応答を返す関数が 1 回も呼ばれないこと（書き込みを出していないこと）を数えて確かめる。結果不明のテストでは、`.complete` の後に例外を投げる差し替えで、`on_send` が呼ばれた後の無応答を作る。

## 送信待ちと送る処理（`domains/tickets/`）

満たす決定: 決定 3・4・5・6・7・10・11・12、受け入れ条件 4・11・12・13・14・15・16・17・18、不変条件 I1・I3・I4・I6

分け方の理由: 決定 3 のとおり、Redmine へ書き込む関数（`Client.create`・`update`）を呼ぶのは `send.py` だけにする。`outbox.py` は状態ディレクトリへの読み書きとロックだけを持ち、HTTP を出さない。`approval.py` は署名と照合だけを持ち、送信待ちの状態を変えない。こう分けると、送信待ちの規則（世代・置き換え・`edit`）をサーバー無しで、承認の規則をファイルだけで、送る順序を差し替えたクライアントで、それぞれ別に縛れる。

### 関数の仕様（`outbox.py`）

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Store.open` | `domains/tickets/outbox.py` | 新設 | `(owner: str, repo: str) -> Store` | 何かを作る前に、リポジトリ別の保存先 `tickets/<所有者>/<リポジトリ>/` まで解決した実際のパスが Git の作業ツリーの中でないかと、状態ディレクトリより下の階層にシンボリックリンクが無いかを確かめる。それから足りない階層を `0700` で作り、所有者だけのディレクトリかを確かめて返す |
| `base_of` | `domains/tickets/outbox.py` | 新設 | `(repo: str, endpoint: str, target: str, op: str, origin: str) -> str` | 識別子の基の値（並べた値の SHA-256 の先頭 16 文字）を返す |
| `enqueue` | `domains/tickets/outbox.py` | 新設 | `(store: Store, entry: Entry, content: Mapping[str, Any]) -> Row` | `outbox.lock` の中で、設計書の「データ構造」の積む表に従って新しい世代を積むか既にある 1 件を返す。新しい世代を積むときは、送る最終の内容をこの時点で 1 回だけ確定して保存する |
| `latest` | `domains/tickets/outbox.py` | 新設 | `(store: Store) -> dict[str, Row]` | 識別子ごとの最後の行を返す。同じ `Store` の 2 回目からは、前に読んだ位置から後ろだけを読む |
| `reject_secrets` | `domains/tickets/outbox.py` | 新設 | `(content: Mapping[str, Any]) -> None` | 内容の文字列に、保持したキーか秘密の形（`run_log.redact_output` の規則。`redact` のトークンの形に加えて、秘密鍵のブロックと、資格情報を表す名前を持つオプション・JSON のキー・環境変数の代入）があれば `SecretInContent` で断る |
| `append_state` | `domains/tickets/outbox.py` | 新設 | `(store: Store, ident: str, state: str, **fields: Any) -> Row` | `outbox.lock` の中で状態の行を 1 行足す |
| `current_record` | `domains/tickets/outbox.py` | 新設 | `(store: Store, cfg: RedmineConfig, target: int, copy: Optional[Ticket]) -> Optional[str]` | 宛先の記録の注記の今の内容（未反映の最大の世代か、コピーの最新の記録の注記）を返す。候補は、積んだ時点の接続先とプロジェクトが `cfg` と同じで、`pruned` の印を持たない 1 件だけ。積む操作の土台も同じ関数で選ぶ |
| `pending_rows` | `domains/tickets/outbox.py` | 新設 | `(store: Store) -> list[Row]` | 反映済み・置き換え済み・取り下げを除いた行を返す |
| `edit` | `domains/tickets/outbox.py` | 新設 | `(store: Store, ident: str, action: EditAction) -> Row` | `--field`・`--duplicate-of`・`--new`・`--retry`・`--drop` を、状態ごとの可否を確かめて行にする |
| `read_copy` | `domains/tickets/outbox.py` | 新設 | `(store: Store, endpoint: str, number: int, keyless: bool) -> CopyResult` | コピーを読み、キーを持たないプロセスでは承認の行の番号と 24 時間の期限を確かめる。失効の記録があれば、404 は `gone`、401・403 は `unavailable` を返す |
| `write_copy` | `domains/tickets/outbox.py` | 新設 | `(store: Store, endpoint: str, number: int, raw: Mapping[str, Any], approval_line: int, started_at: datetime) -> bool` | `outbox.lock` の中で、最後の承認の行が `approval_line` と同じで、そのチケットに `started_at` より後の失効の記録が無いときだけコピーを置き換える。置き換えたら、`started_at` より前の失効の記録を消す |
| `drop_copies` | `domains/tickets/outbox.py` | 新設 | `(store: Store, number: Optional[int] = None) -> None` | 1 件かすべてのコピーを消す |
| `revoke_copy` | `domains/tickets/outbox.py` | 新設 | `(store: Store, endpoint: str, number: int, status: int) -> None` | `outbox.lock` の中で、そのチケットの失効の記録（状態の番号と今の時刻）を置いてからコピーを消す |
| `prune` | `domains/tickets/outbox.py` | 新設 | `(store: Store, numbers: Collection[int], branches: Collection[str] = ()) -> None` | 後片付けの時点で、役目を終えた内容・質問・回答・コピーを消す。取り下げと見送りの 1 件の内容を消すときは、先に「片付け済み」の印を持つ行を足す |
| `record_queue` | `domains/tickets/outbox.py` | 新設 | `(main: Path) -> RecordQueue` | 記録の注記の読み取りと積む操作を `core/issue_body.RecordQueue` の形で包む。`rewrite` は `outbox.lock` の中で今の内容を読み、`change` を当て、積むまでを行う |

`enqueue` を 1 つの関数にしたのは、「今の内容を読み、重ね、古い行を置き換え済みにし、追記する」までを 1 回のロックの中で行うためである（設計書の「送信待ちの排他」）。呼び出し側が `latest` と `append_state` を組み合わせると、その間にほかの処理の追記が入る。

**記録の注記の読み取りと変更は、同じ `outbox.lock` の中で行う。** 今の `core/issue_body.rewrite` は、番号ごとのロックの中で「読む → `change` で変える → 書く」を行う。`redmine` では番号ごとのロックの代わりに `outbox.lock` を使う（設計書の「送信待ちの排他」の最後の段落）。そのため `record_queue` の `rewrite(number, change)` は、`outbox.lock` を取ってから `current_record` を読み、`change` を当て、変わったときだけ新しい世代を積む。計算済みの本文を受けて積むだけの関数にすると、2 つの工程が同じ古い内容を読んでそれぞれ変え、後から積んだ方が先に積んだ方の進捗を消すためである。

**送る注記の最終の文は、世代ごとに `enqueue` の中で 1 回だけ作る。** 記録の注記と注記では、`enqueue` が新しい世代の識別子を決めた後に、`core/issue_body.encode_block`（目印の乱数・エスケープ・`ndf-id` の行）で最終の `notes` を作り、`contents/<識別子>.json` に保存する。質問の文（`write_question_text`）・照合（`sync --request`）・送るリクエスト（`prepare`）は、どれもこの保存した `notes` を読み、`encode_block` を呼ばない。`encode_block` は呼ぶたびに新しい乱数を作るので、別々に組み立てると、利用者が承認した文と送る文のハッシュが合わなくなるためである。積む表の「積む内容が今の内容と同じか」は、目印を付ける前の中身（`contents/` の `text` の項目にも保存する）で比べる。

**秘密を含む内容は、保存・質問・送信の前に断る。** `enqueue` と `edit --field` は、内容を保存する前に `reject_secrets` を呼ぶ。内容の文字列のどれかに、`held_key()` の値か `run_log` の伏せ字の規則に当たる文字列があれば、`SecretInContent` で断り、何も足さない。伏せ字にして送ると、利用者が承認した文と Redmine に残る文が違ってしまう。そのため、伏せ字にせずに断り、呼び出し側が秘密を除いた内容で積み直す。

- `enqueue`
  - 事前条件: `entry.origin` は操作ごとの由来の鍵（設計書の「データ構造」の表）。範囲外の起票では `add create --key` の値
  - 事後条件: 同じ `entry` と同じ内容で何度呼んでも、送信待ちの行は増えない。記録の注記で新しい世代を積んだとき、同じ宛先の未反映の古い世代（送信中を除く）はすべて「置き換え済み」。「片付け済み」の印を持つ取り下げ・見送りの 1 件は、積む表では「無い」として扱い、新しい世代を積む
  - 副作用: `outbox.jsonl` への追記、`contents/<識別子>.json` の作成（`0600`）
- `latest`
  - 事後条件: 1 回の `sync` の中で `outbox.jsonl` の全体を読むのは 1 回だけである。`Store` は読んだ末尾の位置と識別子ごとの最後の行を持ち、次の呼び出しでは、ファイルが同じ（inode が同じで、大きさが前の位置以上）なら、その位置から後ろに足された行だけを読んで重ねる。違えば先頭から読み直す
- `write_copy`
  - 事後条件: 返り値が `False` のときファイルは変わらない。一時ファイルの `os.replace` は、最後の承認の行を確かめたのと同じ `outbox.lock` の中で行う
  - 副作用: `copies/<接続先>/<番号>.json` の置き換え（一時ファイルから `os.replace`）
- `prune`
  - 副作用: `contents/`・`questions/`・`answers/`・`copies/` のファイルの削除。`outbox.jsonl` は消さない。取り下げ・見送りの 1 件では、内容を消す前に、同じ状態で `pruned: true` を持つ行を `outbox.lock` の中で足す

### 関数の仕様（`approval.py`）

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `config_digest` | `domains/tickets/approval.py` | 新設 | `(raw: Mapping[str, Any]) -> str` | `issues.primary` の値・`issues.redmine` の全体・`SCOPE_VERSION` を合わせた値のハッシュを返す |
| `sign` | `domains/tickets/approval.py` | 新設 | `(key: str, payload: Mapping[str, Any]) -> str` | 正規化した JSON に対する HMAC-SHA256 を返す |
| `current_approval` | `domains/tickets/approval.py` | 新設 | `(store: Store, digest: str, key: str) -> Optional[ApprovalLine]` | 設計書の「接続の承認」の条件 1〜4 がそろえば最後の承認の行を返す |
| `unsigned_approval` | `domains/tickets/approval.py` | 新設 | `(store: Store, digest: str) -> Optional[ApprovalLine]` | 条件 1〜3 だけを確かめる（キーを持たないプロセスがコピーを読むとき） |
| `revoke` | `domains/tickets/approval.py` | 新設 | `(store: Store, reason: str) -> None` | ロックを待たずに取り消しの行を先に足し、その後に `outbox.lock` の中でこのリポジトリのコピーをすべて消す |
| `observe` | `domains/tickets/approval.py` | 新設 | `(main: Path) -> None` | このリポジトリの `approvals.jsonl` があれば（今の管理先によらない）、最後の行が承認の行で、その設定のハッシュが今の設定と違うときに `revoke` する。取り消しの行を書けなければ `RevokeFailed` |
| `connect_terminal` | `domains/tickets/approval.py` | 新設 | `(store: Store, raw: Mapping[str, Any], key: str) -> ApprovalLine` | 端末の確認で接続の承認を取り、承認の行を足す |
| `connect_question` | `domains/tickets/approval.py` | 新設 | `(store: Store, raw: Mapping[str, Any], session: str) -> Question` | 行の数を入れた質問の文を作り、質問のリクエストを書いて返す |
| `connect_request` | `domains/tickets/approval.py` | 新設 | `(store: Store, rid: str, main: Path, key: str) -> ApprovalLine` | `approvals.lock` の中で設定を 1 回読み、文を作り直して回答と照らし、承認の行を足す |
| `write_question_text` | `domains/tickets/approval.py` | 新設 | `(rows: Sequence[Row], contents: Mapping[str, Mapping[str, Any]], line: ApprovalLine, cfg: RedmineConfig) -> str` | 書き込みの承認の質問の文（宛先の URL・メソッド・項目と値のすべて・識別子・接続の承認の行）を作る |
| `write_question` | `domains/tickets/approval.py` | 新設 | `(store: Store, kind: str, text: str, idents: Sequence[str], session: str, extra: Mapping[str, Any]) -> Question` | 質問のリクエストを書き、同じ種類の古い回答の無い質問を消す |
| `verified_answer` | `domains/tickets/approval.py` | 新設 | `(store: Store, rid: str, text_sha: str, key: str) -> Optional[str]` | 署名の正しい回答の行のうち、質問の文のハッシュが一致するもののラベルを返す |
| `confirm_terminal` | `domains/tickets/approval.py` | 新設 | `(text: str) -> Optional[str]` | 標準入力と標準エラーが tty のときだけ全文を示し、承認者の名前とハッシュの先頭 8 文字を打たせる |
| `in_scope` | `domains/tickets/approval.py` | 新設 | `(op: str, content: Mapping[str, Any], ticket_project: Optional[int], cfg_project: Optional[int]) -> bool` | 設定で許可で質問なしに送れる書き込みかを返す |

`connect_request` は設定を `main` から自分で読む（設計書の「接続の承認の質問への回答」の手順 1）。呼び出し側が先に読んだ写しを渡すと、読んだ時点と承認の行を書く時点の間に設定が変わりうるためである。`confirm_terminal` は `domains/settings/launch_config_cli.py` の `_confirm_terminal` と同じ確かめ方である。ただし、起動の設定の `Target` を受ける形なので共通化せず、tty の判定だけを共有する（下の「既存の部品の再利用」）。

- `revoke`・`observe`
  - 事後条件: `approvals.jsonl` の最後の行が取り消しの行で、`copies/` が空
  - 副作用: `approvals.jsonl` への追記（`write_row(..., locked=False)`）、`outbox.lock` の取得とコピーの削除

**取り消しの行は、コピーを消す前に足す。コピーの削除は、`write_copy` と同じ `outbox.lock` の中で行う。** `write_copy` は、`outbox.lock` の中で最後の承認の行を確かめてから `os.replace` するまでを行う。取り消しの行が先に足されていれば、その後にロックを取った `write_copy` は取り消しの行を見て書かない。取り消しの行より前にロックを取った `write_copy` は置き換えを終えてからロックを手放し、その後に `revoke` がロックを取ってコピーを消す。どちらの順でも、取り消した接続で読んだ本文は残らない。`revoke` が `locks.append` の秒までに `outbox.lock` を取れないときは、コピーを消さずに取り消しの行だけを残して終える。残ったコピーは、`read_copy` が承認の行の番号の違いで読まず、次にロックを取ったコマンド（`sync`・後片付け）が消す。

**管理先の選択も接続の承認に含める。** 設定のハッシュに `issues.primary` を含めるので、`redmine` から別の値へ変えると、`issues.redmine` を残していても承認と違う設定になる。`observe` は、`approvals.jsonl` があるリポジトリでは今の管理先によらず照らす。そのため、管理先を `redmine` から外した時点で取り消しの行が足され、後で `redmine` へ戻しても前の承認は戻らない。`approvals.jsonl` が無いリポジトリ（Redmine の承認を一度も取っていない）では、`observe` はファイルの有無を確かめるだけで何も読まない。

**取り消しを書けなかったときは、変更の前の承認を使う処理と、設定を元へ戻す操作だけを止める。** 設定のハッシュが承認と違うと分かったのに取り消しの行を書けない（権限・ディスク）とき、止めるのは次の 2 種類である。設定にも Redmine にも触れない作業（テスト・lint・ほかの工程のコマンド・ファイルの読み取りなど）は、そのまま進める。

- 承認を使う処理: 接続の承認を読むすべての処理（`current_approval`・`unsigned_approval`）は、読む前に `observe` を呼ぶ。`observe` が `RevokeFailed` を返せば、承認を読まずに止まる。`ndf tickets` のサブコマンド、Redmine を読む `read.py`、積む操作と送る処理、公開の照合がこれに当たる
- 設定を元へ戻しうる操作: 取り消しを書けない間に設定を戻されると、前の承認が使えてしまう。そこで、hook の `PreToolUse` は次のツールの呼び出しだけを止める

| 止めるツールの呼び出し | 見分け方 |
| --- | --- |
| ファイルを編集するツール（`Edit`・`Write`・`MultiEdit`・`NotebookEdit`） | 書き込み先が `.ndf/project.json` |
| シェルツール | コマンドに `.ndf/project.json` が現れる。または、作業ツリーのファイルを書き換えうる git のサブコマンド（`checkout`・`switch`・`restore`・`reset`・`revert`・`stash`・`merge`・`rebase`・`pull`・`cherry-pick`・`am`・`apply`）を含む |

| 観測した場所 | 扱い |
| --- | --- |
| `ndf` のコマンドの起動（`cli.main`） | 止めない。理由を警告として標準エラーに出し、コマンドを続ける。承認を使う処理に入ったときに、上のとおりそこで終了コード 1 で止まる |
| hook の `PreToolUse` | 上の表のツールの呼び出しだけを止め、保存先と理由を返す。ほかのツールの呼び出しは通す |
| hook の `PostToolUse` | ツールは既に動いたので止められない。理由を AI へ返す |

この扱いでは、取り消しの行が書けない間も、Redmine と設定に触れない作業は止まらない。AI のツールでは設定を元へ戻せず、承認を使う処理は動かない。取り消しの行を書けるようになった時点で次の観測が行を足すので、その後に設定を戻しても前の承認は戻らない。人がエディタで変えて戻す場合は、取り消しを書けるかどうかによらず「観測の間の変更」の制約（設計書の「設定の変更の観測」）に当たる。設定のハッシュが承認と同じときと、`approvals.jsonl` が無いときは、何も書かないので止めない。
- `connect_terminal`・`connect_request`
  - 事後条件: 承認の行の番号がファイルの行の数と同じ
  - 副作用: `approvals.lock` の取得、`approvals.jsonl` への追記、`connect_request` では使った質問と回答の削除
- `write_question`
  - 副作用: `questions/<識別子>.json` の作成、古い質問のファイルの削除

### 関数の仕様（`send.py`）

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `sync` | `domains/tickets/send.py` | 新設 | `(ctx: TicketsContext, numbers: Sequence[int], request: Optional[str], interactive: bool) -> SyncResult` | 照合・送れる 1 件の決定・送らない宛先のコピーの読み直し・送信・質問の作成を設計書の順に行う |
| `send_inner` | `domains/tickets/send.py` | 新設 | `(ctx: TicketsContext) -> SyncResult` | 前景の工程のコマンドから呼ぶ。質問を返さず、承認の要らない書き込みだけを送る |
| `send_one` | `domains/tickets/send.py` | 新設 | `(ctx: TicketsContext, row: Row, proof: Proof) -> str` | 宛先のロックを持って 1 件を設計書の「送信待ちの排他」の手順 1〜5 で送り、足した状態を返す |
| `prepare` | `domains/tickets/send.py` | 新設 | `(cfg: RedmineConfig, row: Row, content: Mapping[str, Any]) -> Prepared` | 内容から送るリクエスト（メソッド・URL・バイト列・ハッシュ）を組み立てる |
| `precondition` | `domains/tickets/send.py` | 新設 | `(row: Row, content: Mapping[str, Any], ticket: Mapping[str, Any]) -> Optional[str]` | 送る直前に読んだ値が積んだ時点の前提に立つかを確かめ、変わった前提を返す |
| `verify` | `domains/tickets/send.py` | 新設 | `(row: Row, content: Mapping[str, Any], reread: Mapping[str, Any]) -> Optional[str]` | 読み直した値に送った内容が反映されたかを確かめ、反映されていない項目を返す |
| `resolve_unknown` | `domains/tickets/send.py` | 新設 | `(ctx: TicketsContext, row: Row) -> str` | 「送信中」のまま残った 1 件と結果の分からない 1 件を、`on_send` の記録・読み直し・`ndf-id` の探索で分ける |
| `settle_plan_requests` | `domains/tickets/send.py` | 新設 | `(store: Store) -> None` | 開いている `tickets_pending` のリクエストを `progress/plan` から読み、リクエストが持つ識別子の一覧の状態がすべて決まったものに回答を 1 回だけ記録する |

`prepare` は、操作ごとの項目の許可の表から組み立て、表に無い名前で `ValueError` にする。こうして既存のチケットへの更新で `subject`・`description` を作れない形にするのは、不変条件 I6 をコードの形で守るためである。操作ごとに送る項目・値を外すときの値・`verify` が読み直しで比べる項目は次のとおりである。

| 操作（`add` の名前） | メソッド | 送る項目 | 値を外すとき | `verify` が比べる項目（`to_ticket` のキー） |
| --- | --- | --- | --- | --- |
| 記録の注記（`block`）・注記（`note`） | PUT | `notes`（`enqueue` が確定した最終の文） | — | `notes` に同じ文の注記がある |
| 状態（`status`） | PUT | `status_id`、任意で `notes`（理由の注記。`enqueue` が末尾に `ndf-id` の行を付けて確定する）、`--field` の項目 | — | 項目ごとに、`status_id`・`notes` を送ったときはその `ndf-id` の行を持つ注記・`--field` の項目 |
| 属性の変更（`attr`）・対象バージョン | PUT | `fixed_version_id` だけ | `""` | `fixed_version_id`（`""` は `None` と一致） |
| 属性の変更（`attr`）・親チケット | PUT | `parent_issue_id` だけ | `""` | `parent_id`（`""` は `None` と一致） |
| 起票（`create`） | POST | `project_id`・`subject`・`description`・任意で `parent_issue_id`、`--field` の項目 | — | `subject`・`description`（`ndf-id` の行を含む）・`parent_id`・`--field` の項目 |

属性の変更の 1 件は、`fixed_version_id` か `parent_issue_id` のどちらか 1 つだけを持つ。由来の鍵が「属性の名前と変えた後の値」（設計書の「データ構造」）なので、1 件に 2 つの属性を混ぜると識別子が決まらないためである。起票の `subject`・`description` は新しいチケットの値で、既存のチケットの題と本文を送ることにはならない。

**棚卸しの「理由を付けて閉じる」は、注記と状態の変更を 1 回の PUT で送る。** `close_with_comment` は、`notes` に理由を持つ状態の変更を 1 件だけ積む。Redmine は 1 回の更新で注記と状態を同じ履歴に残すので、利用者は 1 つの質問で両方を見て承認するか見送る。見送れば両方とも送らない。

**片方だけが反映されたときは、反映済みの項目を送り直さない。** Redmine がワークフローで状態の変更を無視すると、注記だけが残る。`verify` は項目ごとに比べ、「失敗」の行に反映された項目（`applied: ["notes"]` など）を残す。`edit --retry` は、`applied` を持つ 1 件を同じ内容で送信待ちへ戻さない。代わりに、反映されていない項目（`status_id` と `--field` の項目）だけを内容に持つ新しい世代を積み、古い 1 件を「置き換え済み」にする。内容が変わるので、新しい世代は都度承認で問い直す。そのため、クローズをやり直しても、同じ理由の注記は 1 件のままである。注記が反映されず状態だけが反映された場合も同じく、注記だけの新しい世代を積む。

- `send_one` の送る直前の読み取り（手順 1）
  - 事前条件: 設定で許可で送る 1 件は、その 1 件のために宛先のチケットを読む。同じ `sync` の中で前に読んだ値は使わない。状態と属性の変更も、変える項目の送る前の値を残すために読む
  - 事後条件: 「送信中」の行に、読んだチケットの `project_id` と、状態・属性の変更では変える項目の送る前の値（`before`）を残す
- `sync`
  - 事前条件: `held_key()` がある。無ければ呼び出し側（`cli._sync`）が止まる
  - 事後条件: 照合が一致しなかったとき、どの行の状態も変わらない
  - 副作用: HTTP（読み取りと書き込み）、送信待ちの行の追記、コピーの置き換え、質問のリクエストの作成、計画のリクエストの回答の記録
- `send_one`
  - 事後条件: 足した行が「反映済み」「失敗」「保留」「送信待ち」「置き換え済み」のどれか。「反映済み」を足す前にコピーを置き換えてある
  - 副作用: `send-<宛先>.lock` の取得、HTTP、行の追記
- `resolve_unknown`
  - 副作用: HTTP の読み取り（起票の探索は最大 5 回）
- `settle_plan_requests`
  - 副作用: `progress/plan` の回答の記録

### 関数の仕様（`read.py`）

**チケットを読む関数は `read.py` の 4 つだけにする。** 要求の初回の入力・完了の判定・子の起動の前の用意・起票の重複の探索・棚卸しの一覧が、それぞれ別に Redmine の呼び出しを作らないためである。キーを持つプロセスでは、どの関数も承認を確かめてから Redmine を読む（下の「読み取りの承認の確かめ」）。キーを持たないプロセスでの振る舞いは、関数ごとに違う。コピーはチケットごとにしか置かず、一覧と対象バージョンのコピーは無いためである。

| 関数 | 保存先 | 種類 | シグネチャ | キーを持つプロセス | キーを持たないプロセス |
| --- | --- | --- | --- | --- | --- |
| `ensure_copies` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, numbers: Collection[int], since: Optional[datetime] = None) -> dict[int, CopyResult]` | 番号ごとに、`since` 以降に読んだ有効なコピーがあればそれを使い、無ければ読んでコピーを置く（下の「読み直す条件」） | 有効なコピーを返す。番号ごとの結果は `CopyResult` |
| `ticket_list` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, params: Mapping[str, str], max_pages: Optional[int]) -> list[Ticket]` | 一覧を全ページ読む（棚卸しの開いた・閉じたチケット、起票の `recent`） | 読まずに `RedmineError("no_key")` で止める。呼び出し側は空の一覧として扱わず、停止理由に `REDMINE_API_KEY` とキーを持つ会話で打つコマンドを出し、終了コード 1 で止まる |
| `search_all` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, words: str) -> SearchResult` | `Client.search` を設定のページの上限で呼ぶ | 有効なコピーと、今の接続先の送信待ちだけを探し、`complete` を偽にして返す（呼び出し側は重複なしと判定しない） |
| `version_list` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext) -> list[Version]` | 設定のプロジェクトで使える対象バージョンを、所有するプロジェクトと ID つきで返す | `ticket_list` と同じく `RedmineError("no_key")` で止める（バージョンが無いとは扱わない） |

**`ensure_copies` は、番号ごとに 3 つを区別して返す。** 完了や受け入れ条件の判定は、この結果をそのまま使い、保存先から読み直さない。

| `CopyResult` の種類 | 起きたこと | 判定での扱い |
| --- | --- | --- |
| `ticket` | 有効なコピーがある（`Ticket` を持つ） | 今のとおり判定する |
| `gone` | Redmine が 404 を返した。キーを持たないプロセスでは、404 の失効の記録がある（設計書の「チケットのコピーを読める条件」） | GitHub の「Issue でも PR でもない番号」と同じく、チケットが無いものとして扱う。`sync` を案内しない |
| `unavailable` | 401・403 の失効の記録がある、キーが無くコピーも無い、コピーが古い・承認が違う | 判定を止め、理由（閲覧権限が無い・`ndf tickets sync <番号>`）を出す |

**読み直す条件。** 設計書の「チケットのコピーを置く理由」は、同じ工程の中で子を何度起動しても GET を増やさないとする。そこで、呼び出し元が `since` を渡し、次のどれにも当たらないコピーは読み直さない。

- コピーが無い、または `since` より前に読んだ
- コピーが結び付く接続の承認の行が、今の最後の行と違う（取り消し・承認し直し）
- 読んだ時刻から 24 時間を過ぎた
- そのチケットに 401・403・404 の失効の記録がある

| 呼び出し元 | 呼ぶ時点 | 渡す番号 | `since` |
| --- | --- | --- | --- |
| `progress/command.py`（要求の工程を始めるコマンド） | チケットを指して工程を始めたとき、`issue_text` を呼ぶ前 | 指したチケット | 今の時刻（いつも読む。工程の始めに今の題・本文・権限を取り直す） |
| `progress/invoke.py`（子の起動） | worker・判定・相手役などの子を起動する前 | 工程の対象のチケット | 工程を始めた時刻（同じ工程で読んだコピーを使い、子の数だけ GET を増やさない） |
| `domains/records/cli.py`（`close-check`・`close-release`）・`domains/loop/acceptance.py`・`progress/units_criteria.py` | 完了・クローズ・受け入れ条件を判定する前 | 判定の対象のチケット | 今の時刻（判定は今の状態で行う） |

利用者がキーを入れて初めてチケットを指したときも、前景のコマンドが `ensure_copies` で読むので、コピーが無いことで止まらない。キーを持たないプロセスでコピーが無いときだけ、`unavailable` で `ndf tickets sync <番号>` を停止理由に出す。

**読み取りの承認の確かめ。** `read.py` と `send.py` は、`Client` を `client_for(ctx, line)` で作る。`client_for` は、処理の始めに確かめた設定の写しと接続の承認の行（行の番号と署名のハッシュ）を `Client` に結び付ける。`Client` は、ページ送りの 2 ページ目以降も含め、すべての GET・POST・PUT の直前に `on_start` で `approvals.jsonl` の最後の行がその行と同じかを確かめ、違えば `RedmineError("refused")` で止める。そのため、検索や棚卸しの途中で接続を取り消すと、次のページの GET からキーを送らない。

### 関数の仕様（`cli.py`・`__init__.py`）

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `context_of` | `domains/tickets/__init__.py` | 新設 | `(main: Path) -> TicketsContext` | 設定・接続先・`Store`・キーの有無・キーを持たないプロセスかをまとめる。Redmine は読まない（読むのは `read.py`） |
| `main` | `domains/tickets/cli.py` | 新設 | `(argv: list[str]) -> int` | `connect`・`revoke`・`show`・`search`・`add`・`pending`・`edit`・`sync`・`publish` を受け、結果 JSON を出す |

サブコマンドごとの関数（`_connect` など）は、引数を読んで上の関数を呼び、結果 JSON にするだけなので表に載せない。

**計画のリクエストへの回答は、状態を決めた直後に記録し、コマンドの始めには補う。** `_sync` と `_edit` は、1 件の状態を反映済み・見送り・取り下げに進めるたびに、その識別子を一覧に持つ開いたリクエストについて `settle_plan_requests` を呼ぶ。そのため、最後の 1 件を決めた同じコマンドの中で回答が付き、利用者が別のコマンドを打たなくてもレーンが再開する。`_pending`・`_edit`・`_sync` は始めにも `settle_plan_requests` を呼ぶ。これは、状態を書いた後・回答を書く前に止まったときの補いである（設計書の「送信待ちの状態を書いた後、計画へ回答を書く前に止まっても、次のコマンドが回答を補う」）。

**`main` は、結果 JSON を出す前に `run_log.redact` を明示して通す。** 今の `contracts/result.py` の `emit` は、渡した値を伏せ字にせずにそのまま出す。そこで `main` は、`result.emit` に渡す前の結果の全体（422 の `errors` の文・`pending` に出す送る項目と値・停止理由を含む）に `run_log.redact` を当てる。Redmine の応答や利用者の内容など外から来た値は、この 1 か所で伏せ字の対象になる。キーそのものは `reject_secrets` で送信待ちに入らないので、`pending` に出る値に残るのは、伏せ字の規則に当たる別の秘密の形だけである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `Store.open` | `PermissionError` | ディレクトリかファイルが所有者だけのものでない | `private_to_me` | 止める | 保存先と、所有者と権限を直す案内。終了コード 1 | 読まずに止まる。直して打ち直す |
| `Store.open` | `StoreInWorktree(path)` | `NDF_STATE_HOME`・`XDG_STATE_HOME` で決まる保存先か、既にある `tickets/`・所有者・リポジトリの階層の行き先が Git の作業ツリーの中にある | リポジトリ別の保存先を、既にある階層まで `Path.resolve` で解決した実際のパスから根まで親をたどり、`.git`（ディレクトリかファイル）を持つものがあるか | 何も作らずに止める | 保存先と、作業ツリーの外を指すように環境変数か階層を直す案内。終了コード 1 | 直して打ち直す |
| `Store.open` | `StoreInWorktree(path)` | 状態ディレクトリより下の階層（`tickets/`・所有者・リポジトリ・`publish-pending/`・`questions/`・`answers/` など）がシンボリックリンクである | 状態ディレクトリを `O_DIRECTORY \| O_NOFOLLOW` で開いた fd を基点にし、下の階層を 1 段ずつ `os.open(名前, O_DIRECTORY \| O_NOFOLLOW, dir_fd=親の fd)` で開く（無ければ `os.mkdir(名前, 0o700, dir_fd=親の fd)` で作ってから同じく開く）。開いた後は、ファイルの読み書きを `O_NOFOLLOW` 付きの `dir_fd` で、削除を `os.unlink(名前, dir_fd=...)` で、ロックを `dir_fd` で開いたロックのファイルへの `fcntl.flock`（`locks.append` の秒まで試し直す。`filelock` はパスで開き直すので使わない）で行い、パスの文字列で開き直さない。確かめた後に階層が差し替わっても、`ELOOP`・`ENOTDIR` で止まる | 何も作らずに止める | シンボリックリンクの階層と、それを消す案内。終了コード 1 | 直して打ち直す |
| `enqueue`・`append_state`・`edit` | `LockTimeout` | `outbox.lock` を `locks.append` の秒まで取れない | `Store` のロックの時間切れ | 止める | 待った秒と保存先。終了コード 1 | 何も足していない。打ち直せる |
| `edit` | `EditRefused(reason)` | 送信中への `--drop`・置き換え済みや結果不明の保留への `--retry`・旧接続先の保留への `--retry`・許可の表に無い `--field` | 状態と許可の表 | 呼び出し元へ返す | 理由。終了コード 2 | 行は変わらない |
| `edit` | `EditRefused("pruned")` | 後片付けで内容を消した取り下げ・見送りの 1 件への `--retry` | 最後の行の `pruned` | 呼び出し元へ返す | 「後片付けで送る内容を消した」と、次に取れる操作（積んだ工程のコマンドを打ち直すか `ndf tickets add` で積み直すと、新しい世代として積まれる）。終了コード 2 | 行は変わらない |
| `enqueue`・`edit` | `SecretInContent(field)` | 内容か `--field` の値にキーや秘密の形がある | `reject_secrets` | 呼び出し元へ返す | 項目の名前だけ（値は出さない）と、秘密を除いて積み直す案内。終了コード 2 | 何も足さない |
| `prune` | 消せない | 権限・既に無い | `OSError` | 既定値で続ける（`FileNotFoundError` は無視、ほかは警告） | 警告に保存先 | 次の後片付けで消す |
| `read_copy` | `CopyUnavailable(number)` | コピーが無い・承認の行の番号が違う・24 時間を過ぎた・承認が無い | ファイルと承認の行 | 呼び出し元へ返す（工程は止まる） | `ndf tickets sync <番号>`。終了コード 1 | キーを持つ会話の `sync` の後に打ち直す |
| `write_copy` | `False` を返す | 読み始めた後に承認が取り消された・し直された | ロックの中の最後の行 | 既定値で続ける（書かない） | 無し | 次の `sync` が読み直す |
| `current_approval` | `None` | 条件 1〜4 のどれかが成り立たない | 最後の行 | 呼び出し元へ返す | `ndf tickets connect`（`cli`） | 承認し直す |
| `current_approval` | 署名が合わない | キーを替えた | HMAC の比較 | `drop_copies` してから `None` | 同上 | 同上 |
| `revoke`・`observe` | `RevokeFailed` | 権限・ディスク | `write_row` の `OSError` | 止める（取り消せないまま進めない。止める場所は上の表） | 保存先と理由。終了コード 1 | 直して打ち直す |
| `revoke` | コピーを消せない | `outbox.lock` を取れない | `Store` のロックの時間切れ | 既定値で続ける（取り消しの行は足してある） | 無し | 次にロックを取ったコマンドが消す |
| `write_question` | 書けない | 権限・ディスク | `OSError` | 止める | 保存先と理由 | 質問を返さない。打ち直せる |
| `connect_request` | `ApprovalRefused(reason)` | 回答が無い・見送り・署名の誤り・文のハッシュの不一致（設定が変わった）・行の数の不一致（取り消しか 2 回目） | 照合 | 止める | 理由と、今の設定で `connect` をやり直す案内。終了コード 1 | 承認の行は足さない |
| `connect_terminal`・`connect_request` | `LockTimeout` | `approvals.lock` を取れない | `Store` のロックの時間切れ | 止める | 待った秒 | 承認を足さない。打ち直せる |
| `confirm_terminal` | `None` | tty でない・名前が空・ハッシュの不一致 | `isatty` と入力 | 呼び出し元へ返す | 端末で打つ案内 | 送らない |
| `sync` | 照合の不一致 | 質問の後に内容・質問のリクエスト・接続の承認が変わった | `verified_answer` | 送らずにもう一度問う | 新しい質問（`gate`） | 行は変わらない |
| `sync` | 1 件で質問に収まらない | 長い本文 | 質問の文の長さ | 質問を返さず止める | 端末で `ndf tickets sync` を打つ案内 | 送信待ちのまま |
| `send_one` | 宛先のロックを取れない | 別の処理が同じ宛先へ送っている | `Store` のロックの時間切れ（待ち 0 秒） | 既定値で続ける（その宛先を飛ばす） | 無し | ロックを持つ側が送る |
| `send_one` | 前提の変化 | `precondition` が理由を返した | 手順 1 | 保留を足す | 変わった前提と `ndf tickets edit <識別子> --retry` | `edit --retry` で戻せる |
| `send_one` | 内容のハッシュの不一致 | 照合した質問の文と、組み立てた内容が違う | 手順 2 | 送らずに送信待ちに残し、もう一度問う | 新しい質問 | 行は変わらない |
| `send_one` | 手順 3 の確かめの不一致 | 状態・世代・接続先・承認の行が変わった | `outbox.lock` の中 | 送らない（接続先の違いは保留） | 接続先が変わったときは積んだ時点の接続先 | 旧接続先の保留は `--drop` だけ |
| `send_one` | `RedmineError("refused")` | `on_start` が取り消しを見た | 手順 4 | 送信待ちへ戻す（新しい世代があれば置き換え済み） | 取り消されたこと | 送っていないことが確か |
| `send_one` | `RedmineError("rejected")` | 422 | 手順 4 | 失敗を足す | `errors` の文 | `edit --field` で値を足して戻せる |
| `send_one` | `RedmineError("auth" / "forbidden" / "not_found")` | 401・403・404 | 手順 4 | 失敗を足し、`revoke_copy` で宛先の失効の記録を置いてコピーを消す | 状態とチケット番号 | `edit --retry` で戻せる |
| `send_one` | 無応答で `on_send` が無い | 接続の失敗 | `on_send` の記録 | 送信待ちへ戻すか失敗 | 時間の上限の秒と識別子 | 送り直せる |
| `send_one` | 無応答で `on_send` がある | 書き始めた後に応答が無い | `on_send` の記録 | 保留（結果不明） | 時間の上限の秒と識別子 | `edit --retry` を受けない。次の `sync` が `resolve_unknown` |
| `send_one` | `RedmineError("server")` で `on_send` がある | 5xx（Redmine が書き込みを終えた後に失敗を返すことがある） | 状態の番号と `on_send` の記録 | 保留（結果不明） | 状態の番号と識別子 | 同上 |
| `send_one` | `RedmineError("no_id")` | 起票の応答から番号を読めない | 応答の本文 | 保留（結果不明） | 識別子 | 同上 |
| `send_one` | 読み直しの失敗 | 成功の応答の後の GET が失敗した・`on_start` が止めた | 手順 4 の読み直し | 保留（結果不明）。起票で応答から番号を読めていれば、結果の URL を行に残す | 識別子と読み直しの失敗の理由 | 同上 |
| `send_one` | 移動を見つけた | 設定で許可で送った 1 件の読み直しで、チケットの `project_id` が送る直前に読んだ値と違う | 手順 4 の読み直し | 反映済みにせず失敗を足す | 「送る間にチケットが別のプロジェクトへ移動した」と移動先 | 取り消せない（送った注記は残る）。理由を報告に出す |
| `send_one` | `verify` が項目を返した | 成功の応答だが反映されていない（Redmine が許されない状態を無視した、など） | 手順 4 の読み直し | 失敗を足す | 対象と、反映されていない項目 | `edit --retry` で戻せる |
| `resolve_unknown` | 探し切れない | 5 ページを超えた・読み取りの失敗・利用者が変わった・利用者の ID が無い・接続先が違う | 起票の探索 | 保留のまま残す | 「起票済みか確かめられない」と探した範囲 | `edit --duplicate-of` か `--new` で決める |
| `settle_plan_requests` | 計画のリクエストが無い・既に回答がある | 計画が消えた・ほかのコマンドが先に記録した | `progress/plan` の読み取り | 既定値で続ける（何もしない） | 無し | 打ち直しで重ならない |

### 分岐の条件と結果

`enqueue` の分岐は設計書の「データ構造」の積む表をそのまま実装し、ここでは写さない。`send_one` が足す状態を次の表にまとめる。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `send_one` | 読み直しが一致 | 反映済み |
| `send_one` | 422・401・403・404・読み直しの不一致 | 失敗（同じ宛先にもっと新しい記録の注記の世代があれば置き換え済み） |
| `send_one` | `on_send` の前に止まった | 送信待ち（同上なら置き換え済み） |
| `send_one` | `on_send` の後に応答が無い・5xx・起票の応答に番号が無い・読み直しの失敗 | 保留（結果不明） |
| `resolve_unknown` | 状態・属性の変更で、履歴（`journals[].details`）を読めない | 保留のまま（最初に判定する） |
| `resolve_unknown` | 状態・属性の変更で、「送信中」の時刻より後の履歴に、送った利用者がその項目を送った値へ変えた記録がある | 反映済み（今の値がその後に人の手で変わっていても、送り直さない） |
| `resolve_unknown` | 状態・属性の変更で、その記録が無く、今の値が送った値と同じ | 保留のまま（理由に今の値。利用者が `--drop` で閉じる） |
| `resolve_unknown` | 状態・属性の変更で、「送信中」の時刻より後にその項目を変えた記録が誰のものも無く、今の値が「送信中」の行の `before` と同じ | 送信待ち（未反映を確かめたときだけ、承認した値のまま送り直す） |
| `resolve_unknown` | 状態・属性の変更で、上のどれにも当たらない | 保留のまま。理由に送る前の値・送った値・今の値を出し、利用者が `edit --retry`（今の値を新しい前提にする）か `--drop` で決める |
| `resolve_unknown` | 起票・注記で `ndf-id` の行が見つかった | 反映済み（起票では見つけたチケットの URL を結果の URL にする） |
| `resolve_unknown` | 起票・注記で見つからない | 保留のまま |
| `in_scope` | `approval` が `setting`、操作が記録の注記・注記、`C3_NOTES_ALLOWED` が真、チケットのプロジェクトの ID が設定のプロジェクトの ID と同じ | `True` |
| `in_scope` | 操作が記録の注記・注記、`C3_NOTES_ALLOWED` が偽（下の「内部のデータと定数」の表。C3 の扱いが決まるまでの既定） | `False` |
| `in_scope` | `approval` が `setting`、起票、`--field` の項目が無い、親が無いか同じプロジェクト | `True` |
| `in_scope` | 状態・属性の変更、`--field` の項目がある、プロジェクトの ID を解決できない、`each` | `False` |

- 繰り返しの終わる条件: `sync` は、始めに決めた送れる 1 件の一覧を 1 回なめる。宛先のロックを持つ処理は、手放す前に同じ宛先の送れる 1 件をもう一度探し、無くなったら手放す。積み続ける処理があっても、もう一度探すのは手放す前の 1 回だけにする
- 計算量の注意: 行は監査の記録として消さないので、`outbox.jsonl` は 1 リポジトリで数千行になりうる（1 行は 1 KB 未満で、10,000 行でも 10 MB 以下）。`sync` は 1 件ごとに手順 3 と 5 で `outbox.lock` の中の最新の状態を確かめるので、`latest` を毎回先頭から読むと、N 行のファイルで M 件を送れば M×N 行を読む。そこで `latest` は、同じ `Store` で読んだ末尾の位置を持ち、2 回目からは足された行だけを読む（`outbox.py` の `latest` の事後条件）。1 回の `sync` で読む行は N + （その `sync` の間に足された行）になり、送る件数に比例して全体を読み直さない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 保存先の場所 | 表の値 | `contracts/domains/ndf-files.json` に `tickets-root`（`state-root` の下の `tickets/`）を足す | — |
| コピーの期限 | 設定値 | `contracts/limits/redmine.request.json` の `copy_ttl_seconds` | 86,400 秒（設計書の 24 時間） |
| 起票の探索のページの上限 | 設定値 | `contracts/limits/redmine.request.json` の `search_pages` | 5 |
| ロックの待ち | 設定値 | 今の `locks.append` の秒を使う | 今の値 |
| `SCOPE`・`SCOPE_VERSION` | 定数 | `domains/tickets/approval.py` | 設計書の「設定で許可の範囲」の 3 行、版 1 |
| `C3_NOTES_ALLOWED` | 定数 | `domains/tickets/approval.py` | 偽。C3 は、利用者のデータを変える操作に人の承認を求める共通原則のレッドラインである。既存のチケットへの注記を C3 として 1 件ずつ問うかは、この設計では決めず、設計の承認で決める（設計書の「人へ残す判断」）。決まるまでは偽にして、注記を 1 件ずつ問う。真にする版上げは範囲を広げるので `SCOPE_VERSION` も上げる |
| `--field` の許可の表 | 定数 | `domains/tickets/outbox.py` の `FIELDS` | 設計書の「`edit --field` で足せる項目」の表 |
| 状態の名前 | 定数 | `domains/tickets/outbox.py` の `States` | 8 つ（設計書の「データ構造」の表） |
| 識別子の長さ | 定数 | `domains/tickets/outbox.py` | SHA-256 の先頭 16 文字 |
| `Proof` | 型（承認の経路・承認者・照らした値・接続の承認の行の番号と署名のハッシュ） | `domains/tickets/send.py` | — |

コピーの期限と探索の上限を `contracts/limits/` に置くのは、今の時間の上限と同じ表で調べられるようにするためである。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 前景のコマンドの積む操作・`edit`・レーンの積む操作 | `outbox.jsonl`・`contents/` | `outbox.lock`（`Store` のロック。基点の fd から開いて `fcntl.flock`、`locks.append` の秒まで待つ） | 識別子が同じなので、打ち直しで行は増えない |
| 端末の `sync` と前景のコマンドの `send_inner` | 同じ宛先の行 | `send-<宛先>.lock`（待たずに飛ばす） | ロックを持つ側が手放す前にもう一度探す |
| `connect` どうし | `approvals.jsonl` | `approvals.lock` | 行の数で 2 回目は承認にならない |
| `publish --request` の承認・見送りの行と、`publish --run` の公開中・公開済み・上書きの確認の行 | `publish.jsonl` | 書くすべての経路が `publish.lock` を取り、末尾の検査と 1 行の追記（`write_row_at(..., locked=True)`）の間だけ持つ。`--run` の待ちごとのロック（`publish-pending/<待ちの識別子>.lock`）は同じ待ちの公開を 1 回にするためのもので、台帳の追記の排他には使わない | `publish.lock` を持つ書き手は 1 つなので、末尾の書きかけは中断した追記だけになり、次の追記が `TORN_END` で閉じる。後の見送りの行が前の書きかけとつながって読み飛ばされることはない |
| `revoke`・自動の取り消し と `connect` | `approvals.jsonl` | 取り消しはロックを待たない | 行の数がずれた承認の行は承認にならない |
| hook の回答の追記 | `answers/<識別子>.jsonl` | ロックを取らない（`write_row(..., locked=False)`） | 1 行ずつ署名を確かめるので、書きかけの行はほかの行に響かない |
| `sync` の読み直しと `revoke` | `copies/` | `write_copy` は `outbox.lock` の中で承認の行を確かめてから置き換える。`revoke` は取り消しの行を先に足し、同じ `outbox.lock` の中でコピーを消す | 失効した承認のコピーを書かず、書き終えたコピーも消える |

`send-<宛先>.lock` を待たずに飛ばすのは、別のチケットへの送信を止めないためと、ロックを持つ側がもう一度探すので飛ばした側が待つ必要が無いためである（設計書の「送信待ちの排他」）。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `send_one` | 識別子・宛先・操作・足した状態・HTTP の状態 | 実行ログ（`INFO`）と結果 JSON | キー・本文と注記の全文（`contents/` だけに置く） |
| `sync`・`pending` | 送信待ちの件数と状態ごとの内訳 | 結果 JSON | キー |
| `send_one` | 「送信中」の行の承認の証跡 | `outbox.jsonl` | 回答の行の署名そのもの（ハッシュだけ） |
| `Client.*` | 失敗の理由 | 結果 JSON の停止理由 | 見出しの値 |

実行ログは今のとおり `run_log.redact` を通る。結果 JSON は `emit` が伏せ字にしないので、`domains/tickets/cli.main` が出す前に `run_log.redact` を当てる（上の「関数の仕様（`cli.py`・`__init__.py`）」）。工程のコマンド（`progress/`・`domains/records/` など）が結果に Redmine の値（停止理由の 422 の文など）を載せるときも、載せる前に `run_log.redact` を当てる。`take_key` が足したキーは、どちらの経路でも伏せ字になる。送信待ちの内容・質問の文・送るリクエストは、伏せ字にせず、秘密を含めば `reject_secrets` で積む前に断る。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Store.open` | `adapters/launch_records.py` の `private_to_me` | 関数一覧 | 使う |
| `enqueue`・`append_state`・`latest` | `launch_records.write_row`・`whole_rows`・`file_lock` | 関数一覧 | 1 行の追記の仕方（`TORN_END` での閉じ方・1 回の `write`）と、壊れた行を飛ばす読み方は使う。ただし `Store` は基点の fd から開くので、同じ規則で fd と名前を受ける `write_row_at`・`rows_at` を足して使う。`file_lock` はパスで開き直すので使わず、`Store` のロック（基点の fd から開いたロックのファイルへの `fcntl.flock`）を使う |
| `enqueue`・`send_one` | DBOS（LIB4） | 設計書の「外部の調査」 | 使えない。送るプロセスを人の承認とキーで限れない |
| `base_of`・`config_digest` | `launch_records.canonical_sha` | 関数一覧 | `config_digest` は使う。`base_of` は先頭 16 文字に切るので `canonical_sha` の値を切って使う |
| `current_record`・`edit`・`pending_rows`・`prune`・`record_queue` | 無し | `grep -rn "outbox\|pending" src/ndf/domains` | 新設 |
| `read_copy`・`write_copy`・`drop_copies` | `core/issue_body.py` の `BodyLocks` | 関数一覧 | 使えない。番号ごとの本文のロックで、承認の行の確かめを持たない |
| `sign`・`verified_answer` | `hmac.compare_digest` | 標準ライブラリ | 使う |
| `current_approval`・`unsigned_approval`・`revoke`・`observe`・`connect_terminal`・`connect_question`・`connect_request`・`write_question_text`・`write_question` | `domains/settings/launch_config_cli.py` の承認の記録 | `grep -n "def " src/ndf/domains/settings/launch_config_cli.py` | 行の追記の部品（`write_row`）は使う。署名と行の数の規則は起動の承認に無いので新設 |
| `confirm_terminal` | `launch_config_cli._confirm_terminal` | 関数一覧 | tty の判定と入力の読み方を使う。`Target` を受ける形なので関数は共通化しない |
| `in_scope` | 無し | — | 新設 |
| `sync`・`send_inner`・`send_one`・`prepare`・`precondition`・`verify`・`resolve_unknown` | `core/issue_body.py` の `rewrite`（読み直しの再試行） | 関数一覧 | 使えない。本文の置き換えの手順で、送信待ちを持たない |
| `settle_plan_requests` | `progress/plan/__init__.py` の `answerable_request` と回答の記録・開いているリクエストの読み取り | `grep -n "def answerable_request" -A20` | 使う（種類 `tickets_pending` を受けるように広げる） |
| `context_of`・`main` | `domains/settings/launch_config_cli.py` の `main` | 関数一覧 | 引数の読み方と結果 JSON の出し方を同じ形にする。関数は新設 |
| `reject_secrets`・`main` の伏せ字 | `adapters/run_log.py` の `redact`・`secret_values` | `grep -n "def redact" src/ndf/adapters/run_log.py` | 使う。`reject_secrets` は文字列ごとに `redact_output(value) != value` で秘密の有無を見る。`redact` だけでは秘密鍵のブロックと資格情報の名前を持つ JSON のキーを見つけないためである |
| `ensure_copies`・`ticket_list`・`search_all`・`version_list` | `adapters/redmine.Client` の読み取り | この詳細設計 | 使う。この 4 つは承認の確かめとコピーの置き方を足す口 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Store.open` | 作業ツリーの外の保存先を開く | 状態ディレクトリの根そのものがシンボリックリンクでも、行き先が作業ツリーの外なら開く | `NDF_STATE_HOME` が worktree の中を指すと、何も作らずに `StoreInWorktree`。根は外でも、既にある `tickets/` かリポジトリ別の階層が worktree の中へのシンボリックリンクなら、何も作らずに `StoreInWorktree` |
| `enqueue` | 世代 1 を積む。同じ内容の打ち直しで行が増えない。注記の最終の文を 1 回だけ作り、同じ世代を 2 回読んでも同じ文 | 送信中の上に記録の注記を積むと新しい世代が残る。取り下げと同じ内容は積まない。反映済みの後の 2 回目の完了は積む。片付け済みの取り下げの後は新しい世代を積む | ロックを持った状態で待ち、待ち切れずに何も足さない |
| `current_record` | 未反映の最大の世代を返す | 古い世代の失敗の行が後から足されても新しい世代を返す。片付け済みの見送りの世代を飛ばし、コピーの記録を返す | 旧接続先で積んだ未反映の世代を、新しい接続先の同じ番号の今の内容にしない |
| `edit` | `--retry` で失敗・見送り・取り下げを戻す。注記だけが反映された理由つきクローズの `--retry` は、`status_id` だけの新しい世代を積み、注記を送り直さない | 置き換え済みと結果不明の保留を断る。後片付けの後の取り下げへの `--retry` を理由と次の操作つきで断る | 送信中への `--drop`、許可の表に無い `--field`（`is_private`）で行が変わらない |
| `reject_secrets` | 秘密の無い内容を通す | 保持したキーを注記の途中に含む内容を断る | `--field` の値のトークンの形を断り、`contents/` を作らない |
| `latest` | 2 回目は足された行だけを読む | ファイルが置き換わったら先頭から読む | — |
| `record_queue` の `rewrite` | 読んだ内容に `change` を当てて積む | 2 つの `rewrite` を続けて呼ぶと、2 回目は 1 回目が積んだ内容を土台にする | — |
| `read_copy` | 承認の行の番号が合うコピーを返す | ちょうど 24 時間で読めない | 取り消しの後・承認し直した後に読めない |
| `write_copy` | 置き換える | 失効の記録より後に始めた取得は書き、記録を消す | 読み始めた後に取り消すと書かない。読み始めた後にそのチケットが 403 になると、遅れて終わった取得は書かない |
| `read_copy` | — | 404 の失効の記録で `gone`、403 で `unavailable` | — |
| `current_approval` | 最後の承認の行を返す | キーを替えた後に `connect` した行は成り立つ | 署名なし・写した行・途中を削った行・取り消しの後で `None` |
| `connect_request` | 回答で承認の行を足す | — | 回答の後に `url` を変える・2 回目・取り消しの後で断る |
| `revoke` | `approvals.lock` を持った状態でも行を足す | キーが無くても足す。`write_copy` が承認の行を確かめた直後に `revoke` を呼ぶと、置き換えの後にコピーが消える | `outbox.lock` を取れないとき、取り消しの行だけが残り、コピーは読めない |
| `observe` | 管理先を `github` へ変えると取り消しの行が足される | `issues.redmine` を残したまま `redmine` へ戻しても承認は戻らない。`approvals.jsonl` の無いリポジトリでは何も読まない | 取り消しの行を書けないと `RevokeFailed`。そのとき `current_approval` は止まり、Redmine を使わない `ndf` のコマンドは続く。hook は `.ndf/project.json` の編集と `git checkout` を止め、テストを打つシェルツールは通す |
| `verified_answer` | 署名と文のハッシュが合う回答のラベル | 書きかけの行が混ざっても読める | 別の世代の文・写した行で `None` |
| `confirm_terminal` | tty で名前とハッシュを受ける | — | パイプの標準入力で `None` |
| `in_scope` | 起票で `True`。`C3_NOTES_ALLOWED` が真なら記録の注記・注記も `True` | 既定（`C3_NOTES_ALLOWED` が偽）で記録の注記・注記が `False`。親が別のプロジェクトで `False` | 解決できないプロジェクトで `False` |
| `prepare` | 操作ごとの項目だけを持つ | 起票の `--field` の項目を足す | 記録の注記・注記・状態の内容に `subject`・`description` があれば `ValueError` |
| `send_one` | 反映済みを足す前にコピーを置き換える | 注記の初回の送信で GET が 0 回 | 取り消しで 2 件目が送信待ちに残り、1 件目は保留。422・不一致で失敗 |
| `resolve_unknown` | `ndf-id` で見つけて反映済み | 閉じた元の起票も見つける | 5 ページで保留。利用者が変わったとき 0 件でも保留 |
| `sync` | 2 件を承認した打ち直しで 2 件目だけを送る | 1 件で収まらない書き込みは質問を返さない | 回答の後に内容を変えると送らない。`revoke` と `connect` の後の古い回答で送らない |
| `send_one`（結果不明） | — | 5xx・番号の無い 201・読み直しの失敗で保留（結果不明）になり、`edit --retry` を受けない | 結果不明の起票を `ndf-id` で見つけると、利用者がやり直さずに反映済みになる |
| `send_one`（範囲の確かめ） | 設定で許可の 2 件目でも、送る直前に宛先を読み直す | 読み直しで移動を見つけると失敗 | — |
| `resolve_unknown`（状態・属性） | 履歴に送った記録があれば、今の値が違っても反映済みで送り直さない | 履歴に誰の変更の記録も無く今の値が `before` なら送り直す。今の値が送った値で記録が無ければ保留 | 履歴を読めないと、今の値が `before` でも保留。ほかの利用者の変更の記録があれば保留 |
| `prepare` | 属性の変更で `fixed_version_id` だけ・`parent_issue_id` だけを持つ。理由つきの状態の変更で `status_id` と `notes` を 1 回で送る | 値を外す `""` を送る | 1 件に 2 つの属性があれば `ValueError` |
| `settle_plan_requests` | 20 件がすべて反映済みで `sent` を 1 回。20 件目を反映済みにした同じ `sync` の中で記録される | 一部の見送りで `not_sent`。別の工程が先に積んだ同じ書き込みを待つリクエストにも回答する | 保留が残る間は回答しない。既に回答があれば何もしない |
| `ensure_copies` | キーがあれば読んでコピーを置き、コピーの無いチケットでも要求の工程を始められる | 404 のチケットは `gone` | キーが無くコピーも無いと `unavailable` |
| `main`（伏せ字） | 422 の `errors` に目立つ値のキーを入れた応答で、結果 JSON にキーが出ない | — | — |

## 本文の保存先（`core/issue_body.py`）

満たす決定: 決定 9・10、受け入れ条件 4・5、不変条件 I6

分け方の理由: 決定 9 のとおり、NDF はチケットの本文を書かず、記録は記録の注記で追記する。Redmine の実装は、今の `BodyStore` の `read`・`write` を保ったまま足す。そうすると、進捗記録を書く呼び出し側（`progress/records.py` など）は管理先を判定せずに済む（決定 2）。記録の注記の形（目印・エスケープ）は、このモジュールの関数にまとめる。読む側（`RedmineBodies.read`・`resolve_unknown`）と書く側（`RedmineBodies.write`・注記を積む各コマンド）の両方が使うためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `RedmineBodies.read` | `core/issue_body.py` | 新設 | `(self, number: int) -> str` | 送信待ちの今の内容か、コピーの最新の記録の注記の中身を返す |
| `RedmineBodies.read_many` | `core/issue_body.py` | 新設 | `(self, numbers: Iterable[int]) -> dict[int, Optional[str]]` | 番号ごとに `read` と同じ中身を返す。番号の順に並べ、Redmine に無いチケット（404）は `None` |
| `RedmineBodies.write` | `core/issue_body.py` | 新設 | `(self, number: int, body: str) -> None` | 新しい記録の注記を送信待ちに積む（送らない） |
| `encode_block` | `core/issue_body.py` | 新設 | `(text: str, kind: str, ident: str) -> str` | 中身をエスケープし、注記の種類と乱数を持つ目印と `ndf-id` の行を付けて `<pre>` で囲む。呼ぶのは `outbox.enqueue` だけ |
| `decode_block` | `core/issue_body.py` | 新設 | `(note: str) -> Optional[Block]` | 同じ種類と乱数の開始と終了の目印がそろう注記から、種類・中身・`ndf-id` を取り出す |
| `latest_block` | `core/issue_body.py` | 新設 | `(notes: Sequence[str]) -> Optional[str]` | 注記の並びから、種類が `record` の最新の注記の中身を返す。振り返り・起票の由来など、ほかの種類の注記は候補にしない |
| `id_line` | `core/issue_body.py` | 新設 | `(ident: str) -> str` | 起票と注記の末尾に書く `ndf-id` の行を返す |
| `body_store` | `core/issue_body.py` | 新設 | `(main: Path, queue_of: Callable[[Path], RecordQueue]) -> BodyStore` | `kind_of` が `redmine` なら `RedmineBodies(queue_of(main))`、そのほかは `GitHubBodies` を返す |

今の `core/` は `domains/` を import しない。そのため、`RedmineBodies` は送信待ちを直接読まず、`core/issue_body.py` に置く Protocol `RecordQueue` を受ける。`RecordQueue` は次の 4 つを持つ。実装は `domains/tickets/outbox.py` の `record_queue(main)` である。呼び出し側（`progress/records.py` など）は `body_store(main, outbox.record_queue)` と呼ぶ。

| メソッド | 中身 |
| --- | --- |
| `current(number) -> Optional[str]` | `current_record` を呼ぶ |
| `current_many(numbers) -> dict[int, Optional[str]]` | 番号ごとに `current_record` を呼ぶ。コピーは呼び出し側が先に `read.ensure_copies` で用意する（下の表の 3 か所） |
| `put(number, text) -> None` | 記録の注記を `enqueue` で積む |
| `rewrite(number, change) -> Rewritten` | `outbox.lock` の中で `current_record` を読み、`change` を当て、変わったときだけ積む |

**`BodyStore` に `read_many` を足し、複数のチケットを読む呼び出し元は `body_store` を通す。** 今の `progress/units_criteria.py`（2 か所）と `domains/loop/acceptance.py` は、`GitHubBodies(...).read_many` を直に呼ぶ。`redmine` でこのまま残すと、同じ番号の GitHub の Issue を読んでしまう。そこで `BodyStore` の Protocol に `read_many` を足し、3 か所を `body_store(main, outbox.record_queue).read_many` に置き換える。欠けたチケットの扱いは、どちらの実装でも同じにする。

| 状況 | `GitHubBodies.read_many`（今のまま） | `RedmineBodies.read_many` |
| --- | --- | --- |
| 番号のチケットが無い | `None`（Issue でも PR でもない） | `None`（404。`ensure_copies` が置いた 404 の失効の記録を `read_copy` が `gone` として読む。コピーが消えていても、記録の無いチケットや使えるコピーの無いチケットと取り違えない） |
| 記録の注記がまだ無い | — | 空文字（`read` と同じ） |
| 読めない | `GitHubError` | `CopyUnavailable`（キーが無くコピーも無い・401・403 の失効の記録がある・承認が違う）か `RedmineError` |

**今の `core/issue_body.rewrite` は、`redmine` では `RecordQueue.rewrite` へ渡す。** `rewrite(store, locks, issue, change, ...)` は、`store` が `RedmineBodies` のとき、番号ごとのロック（`BodyLocks`）を取らずに `store.queue.rewrite(issue, change)` を呼ぶ。読み取りから積むまでが `outbox.lock` の中で行われるので、同じチケットへの別の工程の記録が、古い内容を土台にして先の進捗を消すことは無い。`verify` は、積んだ内容に当てる（送るのは後の `sync` なので、Redmine での反映は `send_one` の `verify` が確かめる）。呼び出し側は今の `rewrite` の呼び方を変えない。

- `RedmineBodies.write`
  - 事後条件: 同じ内容を 2 回書いても送信待ちの行は 1 件
  - 副作用: `enqueue` を通した送信待ちへの追記

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `RedmineBodies.read` | `CopyUnavailable` | キーを持たないプロセスでコピーが使えない | `read_copy` | 呼び出し元へ返す | `ndf tickets sync <番号>` | `sync` の後に打ち直す |
| `RedmineBodies.read` | 空文字を返す | 記録の注記がまだ無い | `latest_block` | 既定値で続ける（今の空の本文と同じ） | 無し | — |
| `RedmineBodies.write` | `LockTimeout` | `outbox.lock` | `enqueue` | 呼び出し元へ返す | 待った秒 | 打ち直せる |
| `decode_block` | `None` | 目印がそろわない（人が書き写した注記など） | 目印の照合 | 既定値で続ける（記録の注記として読まない） | 無し | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `RedmineBodies.read`・`RedmineBodies.write`・`body_store` | `core/issue_body.py` の `BodyStore`・`GitHubBodies` | 関数一覧 | `BodyStore` の形を使う。中身は送信待ちを通すので新設 |
| `encode_block`・`decode_block`・`latest_block`・`id_line` | `html.escape`・`secrets.token_hex` | 標準ライブラリ | `html.escape` は `>` と引用符も置き換え、設計書の「`&` と `<` だけ」と違うので使わない。乱数は `secrets` を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `encode_block`・`decode_block` | 書いて読むと元の種類と中身に戻る | 中身に `</pre>`・`&`・目印と同じ行。CRLF の注記 | 乱数か種類の違う開始と終了の目印で `None` |
| `latest_block` | 最新の記録の注記を返す | 人の注記と振り返りの注記が後にあっても、種類 `record` の注記を返す | 記録の注記が無いとき `None` |
| `RedmineBodies.read_many` | 番号の順に中身を返す | 404 のチケットは `None` | キーが無くコピーも無いと `CopyUnavailable` |
| `rewrite`（`redmine`） | `change` を当てた内容を積む | 2 つの工程が続けて `rewrite` しても、後の方が前の方の進捗を土台にする | — |
| `RedmineBodies.write` | 送るリクエストに `subject`・`description` が無い | 同じ内容の 2 回目で行が増えない | — |
| `body_store` | `redmine` で `RedmineBodies` | `markdown`・未設定で `GitHubBodies` | — |

## 回答の記録（`adapters/launch_records.py`・`domains/hooks/guards/launch_answer.py`・`domains/hooks/guards/tickets_config.py`）

満たす決定: 決定 4・5、受け入れ条件 14・17

分け方の理由: 決定 4 のとおり、承認として読むのは hook が記録した回答だけにする。tickets の回答は、起動の承認と同じ hook（`launch-answer`）で記録する。`AskUserQuestion` の回答を読んで照らす手順が同じで、hook を 2 つにすると同じ回答を 2 回読むためである。記録の先は起動の承認と別のファイル（`answers/<識別子>.jsonl`）にし、起動の承認の行の形は変えない（設計書の「データ構造」）。設定の変更の観測は、すべてのツールに掛かる別の hook にする（モジュールマップの分け方の理由）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `answer_row` | `adapters/launch_records.py` | 新設 | `(request: str, label: str, text_sha: str, session: str) -> dict[str, Any]` | 起動の承認と tickets の回答の行の共通の項目を作る |
| `check` | `domains/hooks/guards/launch_answer.py` | 変更 | 変えない（`(ctx, svc) -> Verdict`） | 起動の承認のリクエストに当たらなければ、tickets の質問のリクエストと照らし、署名を付けて記録する |
| `_tickets_request` | `domains/hooks/guards/launch_answer.py` | 新設 | `(store_root: Path, text_sha: str, session: str) -> Optional[tuple[Path, str]]` | 質問の文のハッシュと会話の id が一致する tickets の質問のリクエストを探す |
| `check` | `domains/hooks/guards/tickets_config.py` | 新設 | `(ctx, svc) -> Verdict` | `approvals.jsonl` があるリポジトリ（今の管理先によらない）で `approval.observe` を呼ぶ。止めるのは、取り消しの行を書けないときの、設定を元へ戻しうるツールの呼び出しだけ（「送信待ちと送る処理」の取り消しを書けなかったときの表） |

`launch_answer.check` の責務が広がるので「変更」とした。起動の承認のリクエストに当たったときの振る舞いは変えない（設計書の「影響と危険」の 3 行目）。

- `launch_answer.check`
  - 事前条件: `unattended(env)` が偽の会話（今と同じ）
  - 副作用: `answers/<識別子>.jsonl` への追記（`locked=False`）。署名のキーは会話の環境の `REDMINE_API_KEY` から読む（hook は `ndf` の起動の取り出しを通らない別のプロセスで、会話の環境を受け継ぐ）
- `tickets_config.check`
  - 副作用: `approvals.jsonl` への取り消しの行の追記とコピーの削除

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `launch_answer.check` | キーが無い | 会話にキーが無い | 環境 | 既定値で続ける（tickets の回答を記録しない） | 無し（`sync --request` が「回答が無い」で止まる） | キーを入れた会話で問い直す |
| `launch_answer.check` | 照らせるリクエストが無い | 別の質問への回答 | `_tickets_request` | 既定値で続ける（記録しない） | 無し | — |
| `launch_answer.check` | 書けない | 権限・ディスク | `write_row` | 既定値で続ける（止めない hook） | 無し | 問い直す |
| `tickets_config.check` | 設定を読めない | JSON の誤り | `config_raw` | 取り消しの行を足す（読めない設定は承認と違う設定とみなす） | 無し | `connect` で承認し直す |
| `tickets_config.check` | `RevokeFailed` | 設定が承認と違うのに取り消しの行を書けない | `observe` | `PreToolUse` では、設定を元へ戻しうるツールの呼び出しだけを止める。`PostToolUse` では理由を返す | 保存先と理由 | 権限かディスクを直すと、次の呼び出しで取り消しの行が足されて通る |

`tickets_config.check` が読めない設定で取り消すのは、読めない間に別の内容へ書き換えられ、その後に元へ戻されても、前の承認が残らないようにするためである。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `answer_row` | `launch_answer.check` の行の組み立て | `sed -n 1,80p src/ndf/domains/hooks/guards/launch_answer.py` | 今の行の組み立てをこの関数へ移し、起動の承認からも呼ぶ |
| `_tickets_request` | `launch_answer._request` | 関数一覧 | 照らし方は同じだが、探す先のディレクトリと形が違うので新設 |
| `tickets_config.check` | `contracts/hooks/guards.json` の既存の guard | `grep -n module contracts/hooks/guards.json` | hook の登録の形を使う。照合は `approval.observe` を呼ぶ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `launch_answer.check` | tickets の質問への回答を署名付きで記録する。起動の承認の回答は今のとおり | 4 つの環境変数のどれかがある会話では記録しない | キーの無い会話で記録しない |
| `tickets_config.check` | 設定を変えると取り消しの行が足され、戻しても承認は戻らない。`issues.primary` を `github` へ変えても取り消しの行が足される | `approvals.jsonl` の無い `github` のリポジトリでは何もしない | 読めない設定で取り消す。取り消しの行を書けないとき、`PreToolUse` が止める |

## API キーの保持（`cli.py`・`adapters/run_log.py`・`domains/relay/`）

満たす決定: 決定 8、受け入れ条件 22、不変条件 I2

分け方の理由: 決定 8 のとおり、`ndf` は起動の直後にキーを環境から取り出すので、子を起動する箇所ごとにキーを外す必要は無い。それでも `session_env.child_env` と `hub.spawn_env` には明示の除外と上書きを足す。利用者のシェルや tmux のグローバル環境から入るキーを止めるためである（設計書の「キーの有無と読み書き」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `main` | `cli.py` | 変更 | 変えない | 引数を読む前に `redmine.take_key(os.environ)` を呼び、`approvals.jsonl` があるリポジトリでは（今の管理先によらず）`approval.observe` を呼ぶ |
| `add_secret` | `adapters/run_log.py` | 新設 | `(value: str) -> None` | 環境に無い秘密の値を伏せ字の対象に足す |
| `secret_values` | `adapters/run_log.py` | 変更 | 変えない | 環境の値に加えて `add_secret` で足した値も返す |
| `child_env` | `domains/relay/session_env.py` | 変更 | 変えない | 返す環境から `REDMINE_API_KEY` を外す |
| `spawn_env` | `domains/relay/hub.py` | 変更 | 変えない | 返す環境に `REDMINE_API_KEY=""` を入れる |
| `restored_key_env` | `domains/relay/wrapper_launch.py` | 新設 | `(env: Mapping[str, str]) -> dict[str, str]` | `NDF_RELAY_SPAWNED` が無く、起動したときにキーがあったときだけ、起動し直す会話の環境へキーを戻す |

- `main`
  - 副作用: `os.environ` の書き換え。`observe` による取り消しの行の追記
- `restored_key_env`
  - 事後条件: `NDF_RELAY_SPAWNED` があれば、返す環境にキーが無い

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `main` | `observe` が状態ディレクトリを開けない | 状態ディレクトリの権限 | `Store.open` | 既定値で続ける（承認のファイルを読めないので、Redmine を使うコマンドが後で止まる） | 無し | — |
| `main` | `RevokeFailed` | 設定が承認と違うのに取り消しの行を書けない | `observe` | 既定値で続ける（承認を使う処理に入ったときにそこで止まる） | 警告に保存先と理由 | 権限かディスクを直す |
| `restored_key_env` | キーを戻さない | 起動したときにキーが無かった | `held_key()` | 既定値で続ける | 無し | 利用者がキーを入れて起動し直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `add_secret` | `run_log.secret_values` | 関数一覧 | 使えない。環境の値しか見ないので、取り出した値を足す口を新設する |
| `restored_key_env` | `session_env.key_env` | 関数一覧 | 使えない。`key_env` は Claude の API キーで起動する子の環境を作る別の用途で、キーの値を環境に入れない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `main`・`add_secret` | 目立つ値のキーが出力・書いたファイル・子の環境と引数に現れない | — | — |
| `child_env`・`spawn_env` | 子の環境にキーが無い。spawn の環境は空文字 | 親の環境にキーが残っていても外す | — |
| `restored_key_env` | 端末で起動したラッパーで戻す | — | `NDF_RELAY_SPAWNED` があれば戻さない |

## 工程の記録と差し込み（`progress/`）

満たす決定: 決定 1・2・7・13、受け入れ条件 1・2・4・15

分け方の理由: 決定 1 のとおり番号の型は変えず、`redmine` のリポジトリでは番号をすべてチケット番号として読む。各モジュールは管理先を自分で判定せず、`core/tracker.py` と `core/issue_body.body_store` に聞く（決定 2）。反映と送信待ちの区別（受け入れ条件 15 の「成功と記録しない」）は、工程の結果に `pending` を足して出す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `issue_text` | `progress/issue_values.py` | 変更 | 変えない | `redmine` では GitHub を読まず、コピーの題と本文を返す |
| `requirements_refs` | `progress/issue_values.py` | 変更 | 変えない | `redmine` では `redmine#<番号>` で参照の行を作る |
| `progress next`・`wait` の手の決定 | `progress/run.py` | 変更 | 名前だけ | ゲートの手を返す前に承認の要る送信待ちがあれば `ndf tickets sync` を次の手にする。キーがあれば `send_inner` を呼ぶ |

`progress/command.py`・`records.py`・`invoke.py`・`units_criteria.py` は、モジュールマップに名前だけを置く。シグネチャ・責務・失敗の扱いを変えないためである。置き換えるのは次の箇所である。

- `GitHubBodies()` を直に作る箇所を `body_store(main, outbox.record_queue)` にする。`units_criteria.py` の 2 か所の `GitHubBodies(...).read_many` も、`body_store(...).read_many` にする（「本文の保存先」の `read_many` の表）
- 番号の引数の読み取りを `parse_ref` にする
- `command.py`（要求の工程を始めるとき）・`invoke.py`（子を起動する前）・`units_criteria.py`（受け入れ条件を読む前）で、`redmine` なら `read.ensure_copies` を呼んで対象のチケットのコピーを用意する（「送信待ちと送る処理」の `read.py` の呼び出し元の表）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `issue_text` | `CopyUnavailable` | キーを持たないプロセスでコピーが使えない | `read_copy` | 止める | `ndf tickets sync <番号>` | `sync` の後に打ち直す |
| 結果を待つ書き込みの後 | 送信待ちのまま | 承認が無い・キーが無い | 送信待ちの状態 | 止める（成功と記録しない） | 「Redmine への送信待ち」と識別子とチケットの URL | 送った後に打ち直すと識別子が同じで先へ進む |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `issue_text` | `redmine` でコピーの題と本文、GitHub の呼び出し 0 件 | `github` で今のとおり。キーを持つ前景のコマンドでは、コピーが無くても `ensure_copies` が読んで始められる | キーを持たないプロセスでコピーが無いと止まる |
| `units_criteria` の受け入れ条件の読み取り | `redmine` で複数のチケットを `RedmineBodies.read_many` で読む | — | GitHub の `read_many` を呼ばない |
| `progress next` | ゲートの前に `ndf tickets sync` を返す | 承認の要らない送信待ちだけなら返さない | — |

## 受け入れ条件・完了・クローズ（`domains/loop/`・`domains/records/`・`domains/release/`・`domains/materials/`）

満たす決定: 決定 9・13、受け入れ条件 5・6・9

分け方の理由: 決定 13 のとおり判定の規則は変えず、状態の ID を設定から使う。クローズは `enqueue` で状態の変更を積み、結果を待つ書き込みにする。後片付けの時点のコピーと内容の削除は、今の後片付けのステージ（`cleanup_stage.py`）に 1 つの関数を足して行う（設計書の「データ構造」の片付けの表）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `cleanup_tickets` | `domains/records/cleanup_stage.py` | 新設 | `(main: Path, numbers: Collection[int], branches: Collection[str]) -> None` | 未反映の送信待ちが無いチケットのコピーと、取り下げ・見送りの内容を消す（`outbox.prune`）。待ちを作るときに残した作業のブランチが `branches` のどれかと同じ、残った公開の待ちと質問・回答も消す。公開の待ちは `publish.drop_branch_waits(main, branches)` を呼んで消す。この関数は、待ちごとのロックを取って `publish.jsonl` を読み直し、復旧が済んでいない待ち（「更新と編集の前の本文のハッシュ」の 6 の定義。結果不明と上書きの確認の前の待ちを含む）を消さずに残し、残した待ちの識別子を返す。`cleanup_tickets` は、残した待ちと `ndf tickets publish --run <待ちの識別子>` の案内を警告に出す。消す経路を `--run` と同じロックと判定にそろえるため、`publish.py` を呼ぶ（`publish.py` は `domains/records` を呼ばないので循環しない） |

ほかのファイルは、読み取りを `body_store`・`read.ensure_copies` に、クローズとコメントを `enqueue` に置き換えるだけで、シグネチャと判定を変えない。`acceptance.py` の `GitHubBodies(...).read_many` は `body_store(...).read_many` にする。クローズとコメントは、理由の注記と状態の変更を 1 件の状態の変更（`notes` つき）として積む（「送信待ちと送る処理」の `prepare` の表）。対象は次のとおりである。

- `acceptance.py`・`acceptance_release.py`
- `records/cli.py`・`close_release.py`
- `acceptance_prune.py`・`acceptance_record.py`・`record_read.py`
- `materials/cli.py`

まとめ用のチケットを閉じた後にだけ元を閉じる順序（受け入れ条件 9）は、`close_release.py` が元のチケットの状態の変更を、まとめ用の状態の変更が反映済みになるまで積まないことで守る。

- `cleanup_tickets`
  - 副作用: ファイルの削除

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `cleanup_tickets` | 消せない | 権限 | `OSError` | 既定値で続ける（後片付けを止めない） | 警告に保存先 | 次の後片付けで消す |
| `cleanup_tickets` | 未反映の送信待ちがある | 送っていない書き込み | `pending_rows` | 既定値で続ける（そのチケットのコピーを残す） | `pending` の件数 | `sync` の後の後片付けで消す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `cleanup_tickets` | `domains/tickets/outbox.py` の `prune` | この詳細設計 | 使う。この関数は後片付けのステージから `prune` を呼ぶ口 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `cleanup_tickets` | 反映済みの内容とコピーが消え、送信待ちの行は残る | 未反映のチケットのコピーは残る | 消せないファイルで止まらない |
| クローズ（`close_release.py`） | 閉じてよい判定で `done` の状態の変更を積む | 閉じない判定で積まない | まとめ用が未反映の間は元を積まない |

## 起票（`domains/crossreview/`）

満たす決定: 決定 10・12、受け入れ条件 7・8

分け方の理由: 今の `leftover.Port` の起票の 4 つ（`search`・`recent`・`issues`・`create`）は Redmine で実装する。PR のコメントの 4 つ（`comments`・`comment`・`post`・`edit`）は GitHub のまま使う。そのため Redmine の実装は `Port` 全体を持たず、GitHub の実装を受け取って起票の 4 つを差し替えるクラスにする。`post`・`edit` は GitHub の実装へ渡す前に公開の承認を照らす（下の段落）。

**PR のコメントへの起票の記録の書き戻しも、C5 の公開の確かめに入れる。** 今の `_Filing` は、起票の結果の URL を PR のコメントへ `post`・`edit` で書き戻す。`redmine` で Redmine のチケットの URL をそのまま書くと、非公開でありうる接続先とチケットの URL が、承認を経ずに GitHub の PR の閲覧者に届く。そこで次のとおりにする。

- `RedmineFiling` は、`_Filing` に渡す結果の URL の代わりに `redmine#<番号>` を返す。`_Filing.done` が記録に書くのは `redmine#<番号>` で、URL は書かない
- 送信待ち・保留・失敗の理由には、公開できる文だけを使う（「Redmine への送信待ち」「起票済みか確かめられない」など）。Redmine の `errors` の文・URL・題は入れない。詳しい理由は手元の `ndf tickets pending` で読む
- `RedmineFiling.post`・`edit` は、書き戻す本文を `publish.publish_check` に通す。宛先は、実際に書き込む GitHub のリポジトリ（`GitHub.repo`）と PR の番号である。照らせなければ書き戻さず、`_Filing` は書き戻せなかったことを PR の記録の代わりに cross-review の結果へ出す
- 本文が `redmine#<番号>` と公開できる停止理由だけなら、Redmine から得た部分が無いので、`publish_check` は承認なしで通す（`publish.public_text`）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `RedmineFiling.search` | `domains/crossreview/leftover.py` | 新設 | `(self, ident: str) -> list[Listed]` | 指摘の識別子でチケットを探す（キーが無ければコピーと送信待ちだけを見る） |
| `RedmineFiling.recent` | `domains/crossreview/leftover.py` | 新設 | `(self, since: str) -> list[Listed]` | 設定のプロジェクトで `since` 以降に作られたチケットを返す |
| `RedmineFiling.issues` | `domains/crossreview/leftover.py` | 新設 | `(self, urls: Sequence[str]) -> dict[str, Optional[Listed]]` | チケットの URL ごとに読んだ結果を返す |
| `RedmineFiling.create` | `domains/crossreview/leftover.py` | 新設 | `(self, title: str, body: str, mark: str) -> str` | PR の番号と指摘の識別子を由来の鍵にして起票を積み、キーがあれば `send_inner` で送る。反映済みなら `redmine#<番号>` を返す。反映済みでなければ `TicketPending` を投げる |
| `RedmineFiling.post`・`RedmineFiling.edit` | `domains/crossreview/leftover.py` | 新設 | `Port` の `post`・`edit` と同じ | 本文を `publish_check` に通してから GitHub の実装へ渡す。通らなければ `PublishRefused` を投げる |
| `primary_of` | `domains/crossreview/leftover.py` | 変更 | 変えない | `core/tracker.kind_of` を呼ぶ（中身を移す） |

**`RedmineFiling.create` は、反映済みでない起票を例外で返す。** 今の `_Filing.create` は、`port.create` が正常に返した文字列を URL として `done` に渡し、失敗は例外でだけ認める。そこで、送信待ち・保留・失敗・見送りのときは、文字列を返さずに `TicketPending(ident, reason)` を投げる。`TicketPending` は `Exception` の下位で、`_refused` には当たらない。そのため `_Filing.create` は今の例外の経路で `fail(ident, reason)` を記録し、`entries[ident]` に起票の時刻だけを残す（URL は残さない）。次の cross-review の実行では、今の経路どおり `search` が指摘の識別子でチケットを探す。`RedmineFiling.search` は、送信待ちが反映済みになっていれば `redmine#<番号>` を返すので、`_Filing` は記録をその参照に書き換える（受け入れ条件 8 の「失敗の理由とともにレビューの記録に残る」と「2 回目の実行で増えない」）。

- `RedmineFiling.create`
  - 副作用: 送信待ちへの追記。キーがあれば `send_inner`
- `RedmineFiling.search`
  - 事後条件: 送信待ちに同じ由来の鍵の反映済みの 1 件があれば、その結果を返す。キーがあれば `read.search_all` で Redmine も探し、`complete` が偽なら「重複が無い」とは返さず、探し切れないことを理由に `TicketPending` を投げる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `RedmineFiling.create` | `TicketPending` | 送信待ち・保留・失敗・見送り（承認が無い・重複の候補・422） | 送信待ちの状態 | 例外で呼び出し元へ返す（`_Filing.fail`） | PR の起票の記録に公開できる理由 | 打ち直しで識別子が同じ。反映済みになった後の実行で `redmine#<番号>` に書き換わる |
| `RedmineFiling.post`・`edit` | `PublishRefused` | 本文に Redmine から得た部分があり、C5 の承認が無いか違う | `publish_check` | 呼び出し元へ返す（書き戻さない） | cross-review の結果に、書き戻せなかったことと `ndf tickets publish --question` | 承認の後に打ち直す |
| `RedmineFiling.search`・`recent`・`issues` | `RedmineError` | 401・403・404・無応答 | アダプター | 呼び出し元へ返す（今の `_refused`・`_reason`） | 理由 | 打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `RedmineFiling.search`・`RedmineFiling.recent`・`RedmineFiling.issues`・`RedmineFiling.create` | `leftover.Port`・`_Filing` | 関数一覧 | `Port` の形と `_Filing` の記録を使う。Redmine の呼び出しは `domains/tickets` を通す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `RedmineFiling.create` | 残した指摘を 1 件起票し、記録に `redmine#<番号>` が残り URL が残らない | 2 回目の cross-review で増えない。送信待ちの後に反映済みになると、次の実行で記録が `redmine#<番号>` に書き換わる | 送信待ちで `TicketPending` を投げ、`_Filing` の記録に URL が残らない |
| `RedmineFiling.search` | 閉じたチケットも見つける | 検索の 2 ページ目にある重複も見つける | 読み切れない検索で重複なしとしない。401 で理由 |
| `RedmineFiling.post`・`edit` | `redmine#<番号>` だけの本文は承認なしで書く | — | Redmine の URL を含む本文は承認が無いと書かない |

## 棚卸し（`domains/backlog/`）

満たす決定: 決定 9・14、受け入れ条件 10

分け方の理由: 決定 14 の対応表のとおり、今の `issues_gh.py` と同じ名前の関数を `issues_redmine.py` に置き、`cli.py` が管理先でどちらかのモジュールを選ぶ。呼び出し側（`actions.py`・`reparent.py`・`settle.py`・`tables.py`）はモジュールを引数で受ける。対応先の無い操作は、関数を置かずに `UNSUPPORTED` の表に理由を持たせ、呼び出し側が報告に出す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `open_issues` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext) -> list[dict[str, Any]]` | 設定のプロジェクトの開いたチケットを全ページ読み、棚卸しの形にする |
| `closed_since` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, since: str) -> list[dict[str, Any]]` | `since` 以降に閉じたチケットを返す |
| `versions` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext) -> list[Version]` | 設定のプロジェクトで使える対象バージョンを、ID・名前・所有するプロジェクトつきで返す（`read.version_list`） |
| `resolve_version` | `domains/backlog/issues_redmine.py` | 新設 | `(versions: Sequence[Version], name: str, project_id: int) -> Version` | 名前から 1 つのバージョンを決める。決められなければ `AmbiguousVersion` |
| `issue` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int) -> dict[str, Any]` | 1 件を棚卸しの形で返す |
| `set_version` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int, version: Optional[int]) -> Row` | 対象バージョンの属性の変更を積む |
| `create_issue` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, title: str, body: str, origin: str) -> Row` | 起票を積む |
| `parent_of` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int) -> Optional[int]` | 親チケットの番号を返す |
| `set_parent` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int, parent: Optional[int]) -> Row` | 親チケットの属性の変更を積む |
| `close_with_comment` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int, body: str) -> Row` | 理由の注記（`notes`）を持つ `rejected` の状態の変更を 1 件積む |
| `correction_note` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int, places: str) -> Row` | 本文の訂正の案（直す箇所と直した文）の注記を積む |
| `issues_module` | `domains/backlog/cli.py` | 新設 | `(main: Path) -> ModuleType` | 管理先で `issues_gh` か `issues_redmine` を返す |

`issues_gh` の関数は `gh: GitHub` を、`issues_redmine` の関数は `ctx: TicketsContext` を第 1 引数に取る。呼び出し側は `issues_module` と同時に第 1 引数の値も受け取り、引数の型を見ない。書き込みの関数が `Row` を返すのは、反映済みか送信待ちかを棚卸しの報告に出すためである。読み取りは `domains/tickets/read.py` の関数だけを使い、書き込みは `outbox.enqueue` で積んで、キーがあれば `send.send_inner` を呼ぶ。

**対象バージョンは、名前でなく ID と所有するプロジェクトで持つ。** Redmine のプロジェクト別のバージョンの一覧は、ほかのプロジェクトから共有されたバージョンも返す（[バージョンの API](https://www.redmine.org/projects/redmine/wiki/Rest_Versions)）。そのため、名前から ID への辞書にすると、同じ名前の 2 つを区別できない。`resolve_version` は、次の順で 1 つに決める。

| 同じ名前の候補 | 結果 |
| --- | --- |
| 設定のプロジェクトが所有するものが 1 つ | それを使う |
| 設定のプロジェクトが所有するものが無く、共有されたものが 1 つ | それを使う。質問の文に所有するプロジェクトを示す（属性の変更は都度承認） |
| 設定のプロジェクトが所有するものが 2 つ以上、または所有するものが無く共有されたものが 2 つ以上 | `AmbiguousVersion`。積まずに、候補の ID と所有するプロジェクトを報告に出す |
| 無い | 積まずに、名前が見つからないことを報告に出す |

- `set_version`・`create_issue`・`set_parent`・`close_with_comment`・`correction_note`
  - 副作用: 送信待ちへの追記

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `open_issues`・`closed_since`・`versions`・`issue`・`parent_of` | `RedmineError`・`CopyUnavailable` | 読み取りの失敗・キーが無い | アダプター | 止める | 理由 | 打ち直せる |
| `set_version`・`create_issue`・`set_parent`・`close_with_comment`・`correction_note` | 送信待ちのまま | 承認が無い | 送信待ちの状態 | 止める（結果を待つ書き込み） | 「Redmine への送信待ち」と識別子 | `sync` の後に打ち直す |
| `actions.py` など | `UNSUPPORTED` の操作 | 順位の表・マイルストーンの作成・ラベルの付け替え | `UNSUPPORTED` の表 | 既定値で続ける（行わない） | 報告に操作と理由 | — |
| `resolve_version` | `AmbiguousVersion` | 同じ名前のバージョンが 2 つ以上・見つからない | 候補の数 | 既定値で続ける（そのチケットの対象バージョンを変えない） | 報告に名前と候補の ID・所有するプロジェクト | 利用者が名前か ID を指定し直す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `UNSUPPORTED` | 定数（操作 → 理由） | `domains/backlog/issues_redmine.py` | 決定 14 の表の「対応先なし」と「読み取りだけ」の行 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `open_issues`・`closed_since`・`versions`・`issue`・`set_version`・`create_issue`・`parent_of`・`set_parent`・`close_with_comment`・`correction_note` | `issues_gh` の同じ名前の関数 | `grep -n "^def " src/ndf/domains/backlog/issues_gh.py` | 名前と返す形を合わせる。中身は Redmine の語なので新設 |
| `issues_module` | 無し | — | 新設 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `open_issues` | 開いたチケットを返す | 250 件を全件読む | 読み取りの失敗で止まる |
| `correction_note` | 訂正の案の注記を積み、本文を送らない | — | — |
| `close_with_comment` | 理由の注記と `rejected` を 1 件で積み、質問に両方が並ぶ | 見送ると注記も状態も送らない | — |
| `resolve_version` | 設定のプロジェクトの同じ名前のバージョンを選ぶ | 共有されたものだけが 1 つなら、それを選ぶ | 同じ名前が 2 つで積まない |
| `actions.py` | — | — | 順位の表の操作が報告に理由つきで出る |

## GitHub に書く参照（`core/issue_docs.py`・`requirements_decide.py`・`run_trailer_decide.py`・`worker.py`・`domains/release/`）

満たす決定: 決定 1・16、受け入れ条件 21

分け方の理由: 参照の形を作るのは `core/tracker.github_ref`・`bare_refs` だけにし、各モジュールはそれを呼ぶ。`#<番号>` だけの形の検査は、今の closing keywords の検査（`worker.closing_commits`）と同じ箇所に置く（設計書の「GitHub に書く形」）。公開の前の確かめ（C5）は、承認の質問・回答の照合・記録を `domains/tickets/publish.py` にまとめる。回答の記録の仕組み（`approval.write_question`・`verified_answer`・`launch-answer` の hook）を接続の承認と共有するためで、`core/` からは `domains/` を読めないので `core/worker.py` には置かない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `origin_issues` | `core/issue_docs.py` | 変更 | 変えない | `redmine#<番号>` と `<url>/issues/<番号>` の「元の Issue」も読む |
| `closing_commits` | `core/worker.py` | 変更 | 変えない | `redmine` では `bare_refs` の当たりも `ClosingHit` にする |
| `ticket_ref_hits` | `core/worker.py` | 新設 | `(title: str, body: str, numbers: Collection[int]) -> tuple[str, ...]` | PR の題と本文の `#<番号>` だけの形と closing keywords を返す（題だけでも止める） |
| `public_text` | `domains/tickets/publish.py` | 新設 | `(text: str, cfg: RedmineConfig) -> bool` | 文に Redmine から得た部分（設定の `url` のホスト・`<url>/issues/<番号>`・コピーの題）が無く、`redmine#<番号>` と公開できる定型の文だけかを返す |
| `publish_targets` | `domains/tickets/publish.py` | 新設 | `(main: Path, op: PublishOp) -> list[PublishTarget]` | 公開の処理が実際に使う宛先から、送り先のリポジトリと ref（か PR・コメント）の組をすべて求める。読み替えの設定とリモートの名前は 1 回ずつ読み、すべての URL の検査に使う |
| `Git.rewrite_rules`・`Git.rewrites_again` | `adapters/git.py` | 新設・変更 | `rewrite_rules() -> RewriteRules`、`rewrites_again(url: str, rules: Optional[RewriteRules] = None) -> bool` | 読み替えの設定（`insteadOf`・`pushInsteadOf`）とリモートの名前を 1 回で読んで返す。`rewrites_again` は `rules` を受ければ git を起動せずに判定し、無ければ今と同じく読む |
| `hold_publish` | `domains/tickets/publish.py` | 新設 | `(main: Path, targets: Sequence[PublishTarget], payload: Mapping[str, Any], held: str, branch: str) -> str` | 入力の全文と、差分から抜き出した Redmine から得た部分に `reject_secrets` を当て、秘密の形があれば書かずに止める。通れば、止めた公開の公開先・置き換えの鍵・入力のすべて・待ちの出どころ（`held`）・作業のブランチを `publish-pending/<待ちの識別子>.json` に書き、置き換えの鍵が同じ古い待ちを消して、待ちの識別子を返す。古い待ちは、待ちごとのロックを取って `publish.jsonl` を読み直し、復旧が済んでいない待ち（「更新と編集の前の本文のハッシュ」の 6 の定義。公開中のまま結果が分からない待ちと、上書きの確認が済んでいない更新と編集の待ち）なら消さずに止める。新規のコメントで置き換えの鍵が同じ待ちが既にあれば、新しい待ちを作らずにその識別子を返す |
| `superseded_ids` | `domains/tickets/publish.py` | 新設 | `(main: Path, op: PublishOp) -> tuple[str, ...]` | 公開を実行する前に、置き換えの鍵が同じ待ちの識別子をすべて読んで返す。後で消してよい待ちは、この時点で確定したものだけである |
| `drop_superseded` | `domains/tickets/publish.py` | 新設 | `(main: Path, ids: Sequence[str]) -> None` | 渡した識別子の待ちと、その質問・回答だけを消す。NDF 自身の push か GitHub への書き込みが成功を返した後にだけ、その処理が公開の前に `superseded_ids` で確定した識別子を渡して呼ぶ（下の「消す時点」の表）。シェルツールの公開の後には呼ばない |
| `publish_question` | `domains/tickets/publish.py` | 新設 | `(main: Path, pending: str, session: str) -> Question` | 公開の待ちから、公開先のすべてと公開する部分を並べた C5 の質問の文を作り、`approval.write_question`（種類 `publish`）で質問のリクエストに待ちの識別子とハッシュを残す |
| `publish_request` | `domains/tickets/publish.py` | 新設 | `(main: Path, rid: str, key: str) -> PublishLine` | 公開の待ちから文と待ちのハッシュを作り直し、`approval.verified_answer` で、待ちのハッシュを含む文のハッシュと回答を照らす。承認なら待ちのハッシュを含む署名つきの承認の行を、見送りなら見送りの行を `publish.jsonl` に足す |
| `push_plan` | `domains/tickets/publish.py` | 新設 | `(main: Path, remote: str, argv: Sequence[str], rules: RewriteRules) -> PushPlan` | `git push` の引数と、`rules` と同じ読み取りで得た設定から、下の「push で変わる ref」の正規化を行う。返す `PushPlan` は、リモートの名前、送り先ごとのリポジトリと変わる ref の組（ref・変更後の SHA か削除）と、強制・削除・タグ・サブモジュールの指定の有無を持つ。設定を読めなかったときと、強制・削除・サブモジュールの有無を確定できないときは、`PushPlan` を返さずに止める（下の「push で変わる ref」の手順 1）。シェルツールの hook は打たれたコマンドの引数を、NDF 自身の push は自分が渡す引数を、同じ関数に渡す |
| `publish_check` | `domains/tickets/publish.py` | 新設 | `(main: Path, targets: Sequence[PublishTarget], parts: Mapping[str, str], key: Optional[str], push: Optional[PushPlan] = None) -> Optional[Refusal]`。`Refusal` は、停止理由（`reason`）と、待ちを作るか（`hold: bool`）を持つ | 公開先の組と部分のハッシュが、署名の正しい承認の行と一致するかを照らす。同じハッシュの最後の行が見送りなら一致しないものとする。キーが無ければ署名を確かめられないので、部分があれば「キーを持つ前景のコマンドで `--run`」を返す。`push` が強制か削除の指定を持つ push で、Redmine から得た部分があるときは、承認の行を照らさずに、`hold=False` で止め、利用者が自分の端末で打つ案内を返す（下の「Redmine から得た部分を含む、履歴を書き換える push」）。送り先に別名の ref があり、更新先を拘束できないときも `hold=False` で止める（下の「送り先の ref の拘束」。別名は `push` を作るときの `git ls-remote` の結果から求める）。承認が無い・違う、署名を確かめられないときは `hold=True` を返す。呼び出し側（hook と NDF 自身の処理）は、`hold` が真のときだけ `hold_publish` で待ちを書く |
| `publish_run` | `domains/tickets/publish.py` | 新設 | `(main: Path, pending: str, key: str, repost: bool = False) -> PublishResult` | キーを持つ前景のコマンドで、待ちごとのロックを取り、署名つきの承認の行にその待ちの識別子があるかで照らすハッシュを決めて承認の行を照らし（下の「`--run` が照らすハッシュ」）、URL を求め直して検査し、保存した入力のとおりに公開する。公開中と公開済みの行を `publish.jsonl` に足してから待ちを消す。前の `--run` の結果を復旧したときと、記録済みの結果を返すときも、同じ後片付けをする |
| `check` | `domains/hooks/guards/tickets_publish.py` | 新設 | `(ctx, svc) -> Verdict` | `redmine` のリポジトリで、シェルツールのコマンドが `git push`・`gh pr create`・`gh pr edit`・`gh pr comment` なら、`PreToolUse` では `publish_targets` と部分を求め、`git push` では `push_plan` も作って、`publish_check` を呼び、通らなければ止める。待ちは、返った `Refusal` の `hold` が真のときだけ `hold_publish` で書く。題と本文以外の変更を含む `gh pr edit` は、`publish_check` の前に止め、待ちを作らない（下の「題と本文以外の変更を含む `gh pr edit`」）。同じ鍵の新規のコメントの待ちが残っていれば、`publish_check` の結果によらず止めて `--run` を案内する。同じ対象の更新か編集の待ちが残っていれば、`publish_check` の結果によらず止め、入力が待ちと同じかで `--run` か新しい待ちと `--question` を案内する（扱いは下の「更新と編集の前の本文のハッシュ」の 5 に 1 か所で定める）。Redmine から得た部分を含む履歴を書き換える push は、いつも止めて、利用者が自分の端末で打つ案内を出す。通ったときは何も書かず、待ちも消さない。`PostToolUse` には登録しない（下の「シェルツールで打ち直した公開の後に残る待ち」） |

次のファイルは、参照の文字列を `github_ref` で作る・読むだけである。シグネチャは変えない。

- `requirements_decide.py`・`run_trailer_decide.py`・`acceptance_record.py`・`record_read.py`

**公開の承認では、2 つのハッシュを分けて使う。** 1 つは、質問と回答を止めた 1 回の公開に結び付けるハッシュで、もう 1 つは、後の公開にも使える承認のハッシュである。

| ハッシュ | 何を合わせた値か | 記録する場所 | 使う場面 |
| --- | --- | --- | --- |
| 待ちのハッシュ | 待ちの識別子・公開先の組の全体・送り出す予定の入力の全体（push する SHA と ref、PR の題と本文、コメントの本文の全文、更新と編集の前の本文のハッシュ） | 質問の文（そのため回答の行が署名する質問の文のハッシュに含まれる）、`publish.jsonl` の承認の行（API キーで署名する） | `--request` が回答を照らすとき、`--run` が質問で承認を取った待ちを出す直前 |
| 承認のハッシュ | 公開先の組の全体と、承認した Redmine から得た部分 | `publish.jsonl` の承認の行と見送りの行（API キーで署名する） | `publish_check` が後の公開を通すとき、キーを持たないプロセスが止めた待ちを `--run` が出すとき |

**待ちのハッシュは、署名つきの承認の行まで引き継ぐ。** 質問のリクエストは、`--request` が承認を記録した直後に消す。そのため `--run` はリクエストを読めず、照らす値を承認の行から読む。

1. `publish_question` は、質問の文の末尾に待ちの識別子と待ちのハッシュを載せる。質問のリクエストにも同じ値を残す
2. `launch-answer` の hook は、今と同じく、質問の文のハッシュ（`text_sha`）を含む回答の行に署名する（`answer_row`）。質問の文が待ちのハッシュを含むので、回答の署名は待ちのハッシュにも及ぶ。hook と `answer_row` は変えない
3. `publish_request` は、公開の待ちから質問の文を作り直し（待ちのハッシュも計算し直す）、`verified_answer` でその文のハッシュと回答を照らす。一致すれば、承認の行に待ちの識別子と待ちのハッシュを入れて API キーで署名する
4. `--run` は、承認の行の署名を確かめてから、その行の待ちのハッシュを今の待ちから計算し直した値と照らす

**`--run` が照らすハッシュは、署名つきの承認の行にその待ちの識別子があるかで決まる。** 待ちの出どころ（`held`）は署名していないので、照らし方の選択には使わない。`held` は、停止理由と案内の文を選ぶためだけに使う。

| 署名つきの承認の行 | `--run` が出すのに要る条件 | 承認の後に本文を書き換えた待ち |
| --- | --- | --- |
| その待ちの識別子を持つ行が 1 つでもある（質問で承認を取った待ち） | 待ちの識別子が同じ最後の承認の行で、待ちのハッシュが今の待ちから計算した値と同じであること。加えて、その行より後に、同じ承認のハッシュの見送りの行が無いこと | 待ちのハッシュが変わるので止め、公開をやり直す案内を出す。Redmine 由来でない部分だけを変えても止める。部分のハッシュの照合へは切り替えない |
| その待ちの識別子を持つ行が無い（キーを持たないプロセスが止めた待ち） | 承認のハッシュが、今の待ちの公開先の組と Redmine から得た部分から計算した値と同じ行があること。同じ承認のハッシュの最後の行が見送りなら、承認は無いものとする。PR の更新とコメントの編集では、この経路で出さない（下の「更新と編集の前の本文のハッシュ」） | Redmine から得た部分か公開先が変わっていれば止め、`--question` を案内する。Redmine 由来でない文（AI が書いた本文やコード）だけの書き換えは止めない |

承認の行が無ければ、どちらの待ちでも出さずに止め、`ndf tickets publish --question <待ちの識別子>` を案内する。質問で承認を取った後は、その待ちは「質問で承認を取った待ち」として扱い、「キーを持たないプロセスが止めた待ち」の扱いへは戻さない。

2 つの扱いを分けるのは、利用者が承認した文面が違うためである。

- **質問で承認を取った待ち**: 利用者は、質問に載せた待ちの全文を見て承認した。そのため、見た文面のとおりにだけ出す。部分のハッシュだけで照らすと、承認の後に Redmine 由来でない部分を書き換えた PR やコメントも出てしまう。照らし方を署名の無い `held` で選ぶと、待ちを書けるプロセスが `held` を書き換えて「キーを持たないプロセスが止めた待ち」の扱いへ切り替え、承認の後に差し替えた文面を出させられる。そのため、署名つきの行に待ちの識別子があることだけで「質問で承認を取った待ち」に決める
- **見送りは、どちらの経路でも止める**: 質問で承認を取った待ちでも、その承認の行より後に同じ承認のハッシュの見送りの行があれば出さない。利用者が、別の待ちの質問で同じ公開先と Redmine から得た部分を見送ったことを表すためである
- **キーを持たないプロセスが止めた待ち**: 承認は、前の質問で Redmine から得た部分に対して取ったもので、利用者はこの待ちの全文を見ていない。キーを持つプロセスが同じ公開を直接打てば、`publish_check` は承認のハッシュだけで通す。`--run` もそれと同じ範囲だけを通す。C5 が守るのは Redmine から得た内容の公開で、AI が書いた文はその対象でないためである

**公開先の組は、公開先が同じかどうかだけを表す。** `PublishTarget` は、公開先のリポジトリ（`<所有者>/<名前>`）と、公開の種類ごとの宛先を持つ。`push` では送り先の ref 名（`refs/heads/<ブランチ>`）、`pr` では PR の番号か新規、`comment` では PR の番号と、編集ならコメントの ID である。送り先にその ref が既にあるかは、公開先の組に含めない。最初の push が成功しただけで変わる値なので、含めると、同じリポジトリと ref へコードだけを足す次の push でも、変えていないブランチ名を問い直すことになるためである。ref があるかは、下の「push で照らす部分」で差分の基点を決めるためだけに使う。そのため、あるリポジトリ向けの承認では別のリポジトリへの公開は通らず、同じ公開先への次の公開は、Redmine から得た部分が変わらなければ問い直さない。

**待ちを置き換えるかは、公開先の組ではなく、置き換えの鍵で決める。** 公開先の組は、新規の PR ではリポジトリと「新規」まで、新規のコメントでは PR の番号までしか持たない。これで置き換えを決めると、別のブランチの PR や、同じ PR への別のコメントの待ちと、その回答を消してしまう。新しい待ちを書くときは、置き換えの鍵が同じ待ちだけを置き換える。

| 公開の種類 | 置き換えの鍵 |
| --- | --- |
| `push` | 送り先のリポジトリの組と ref |
| `pr`（新規） | リポジトリ・head のリポジトリとブランチ・base のブランチ |
| `pr`（更新） | リポジトリと PR の番号 |
| `comment`（新規） | リポジトリ・PR の番号・本文のハッシュ（目印を付ける前の本文） |
| `comment`（編集） | リポジトリとコメントの ID |

**新規のコメントは、待ちが残っている間は `--run` だけが投稿する。** 新規のコメントには、投稿した後に待ちと結び付ける番号が無い。承認の後に利用者が元の `gh pr comment` を打ち直し、残った待ちも `--run` で出すと、同じコメントが 2 件になる。そこで、次の契約にする。

- `hold_publish` は、置き換えの鍵（リポジトリ・PR の番号・本文のハッシュ）が同じ新規のコメントの待ちが既にあれば、新しい待ちを作らず、その待ちの識別子を返す。古い待ちを置き換えないのは、その待ちに「公開中」の行があるとき、前の投稿と結び付ける目印を失うためである
- `tickets-publish` の hook は、`gh pr comment`（新規）を打つ前に同じ鍵の待ちを探す。見つかれば、`publish_check` が通るかによらずコマンドを止め、`ndf tickets publish --run <待ちの識別子>` を案内する。`--run` は目印を付けて投稿するので、打ち直しの確かめで前の投稿を見つけられる
- NDF 自身の新規のコメントの書き込み（`RedmineFiling.post`）も、書く前に同じ鍵の待ちを探す。見つかれば書かずに止め、同じく `--run` を案内する。そのため、同じ本文の新規のコメントを投稿する経路は、待ちが残っている間は `--run` の 1 つだけになり、`--run` は待ちの識別子の目印で前の投稿と結び付ける
- 同じ鍵の待ちが無いとき（待ちを作らずに通った公開と、待ちが既に消えた後）は、今のとおり直接打てる

本文の違う新規のコメントは別の鍵になり、待ちは別々に残る。残った待ちは、作業の後片付けで消す（下の「消す時点」の表）。

**公開先は、公開する処理が実際に使う宛先から、すべて求める。** 呼び出し側が名前で渡した値は使わない。

| 公開の処理 | 公開先のリポジトリと宛先の求め方 |
| --- | --- |
| `git push <リモート> [<refspec>…]`（シェルツール・NDF 自身の push） | 送り先の URL は、今の `Git.push_urls`（`git remote get-url --push --all`）で全部を求め、URL ごとに今の `adapters/git_remote.push_url` と同じ検査を当てる。GitHub の受ける形でない URL、認証情報を含む URL、git がもう一度読み替える URL が 1 つでもあれば、公開先を決められないので止める。通った URL からリポジトリ名を読み、送り先ごとに同じ ref の組を公開先に並べる（git は同じ refspec を全部の URL へ送る）。送る ref と更新の種類は、下の「push で変わる ref の求め方」で求める |
| `gh pr create`・`edit`・`comment`（シェルツール） | `--repo` があればその値、無ければ `gh` が使う既定のリポジトリ（`gh repo view --json nameWithOwner`） |
| NDF の GitHub のアダプターの書き込み（`RedmineFiling.post`・`edit`） | 書き込む `GitHub` の `repo`、PR の番号、編集ならコメントの ID |

**読み替えの検査に使う git の設定は、公開の操作ごとに 1 回だけ読む。** 今の `Git.rewrites_again(url)` は、呼ぶたびに読み替えの設定（`git config --null --get-regexp` の `insteadOf`・`pushInsteadOf`）を読み、一致しなければリモートの名前（`git remote`）も読む。URL ごとに呼ぶと、読み替えの無い URL 1 件につき git の起動が 2 回増える。`publish_targets` は、2 つを最初に 1 回ずつ読み、同じ結果ですべての URL を検査する。そのため、読んだ結果を受け取る形（`Git.rewrite_rules()` と `rewrites_again(url, rules)`）を足す。URL が 2 件のリモートでも、git の起動は `push_urls`・設定・リモートの名前の 3 回で済む。`--run` が URL を求め直すときも同じである。

**push で変わる ref は、引数ではなく、git が実際に行う更新から求める。** 引数に現れない設定（`remote.<name>.mirror`・`push.followTags`・`push.recurseSubmodules`）や、複数の ref を消しうる指定（`--prune`・`--mirror`）があると、引数の refspec を読むだけでは、どの ref が送られ、どの ref が消えるかを決められない。そこで、先に引数と設定を正規化してから、次のとおり求める。

1. 引数と設定を正規化する。正規化で決めるのは、強制・削除・タグ・サブモジュールの指定の有無だけである。送る ref と送り先は、手順 4 で引数か git の試行から求める。git の refspec の解決（`--delete` の引数、`tag <名前>`、送り先の無い refspec の `remote.<name>.push` による写し、`push.default`）を NDF の中で再現すると、git と違う ref を承認の対象にしうるためである（[refspec の解決](https://github.com/git/git/blob/v2.53.0/builtin/push.c#L66-L128)）
   - **引数は git と同じ規則で読む。** git は長いオプションの一意な省略形（`--recurse` や `--forc` など）を受け付けるので、`git push` の長いオプションの一覧で完全な名前に戻してから判定する。値を取るオプションは、`--recurse-submodules=no` の形と、名前と値を別の引数にした `--recurse-submodules no` の形の両方を読む。短いオプションのまとめ書き（`-fd` など）は 1 つずつに分ける。完全な名前に戻せないオプション（あいまいな省略形や、知らないオプション）があれば、指定の有無を確定できないので止める（[引数の解析](https://github.com/git/git/blob/v2.53.0/builtin/push.c#L478-L576)）
   - **`remote.<name>.push` が使われうるか**を先に決める。git がこの設定を使わないと引数だけで確定するのは、`--delete` のとき、`--all`・`--branches` のとき、refspec の引数が無く `--tags` があるとき、refspec の引数がすべて送り先を書いた `<送り元>:<送り先>` の形か `tag <名前>` の形のときである（[タグの refspec の追加](https://github.com/git/git/blob/v2.53.0/builtin/push.c#L578-L579)・[設定の適用](https://github.com/git/git/blob/v2.53.0/builtin/push.c#L385-L400)・[タグの解決](https://github.com/git/git/blob/v2.53.0/builtin/push.c#L96-L126)）。`tag <名前>` は git が `refs/tags/<名前>:refs/tags/<名前>` に変えるので、設定を使わない。`--tags` は、git がタグの refspec を先に足してから設定の要否を決めるので、`--tags` だけの push でも設定を使わない。それ以外の push（`--tags` も無い refspec の無い push、`--mirror` だけの push、送り先の無い refspec が 1 つでもある push）では、設定が実際に使われるかを NDF では決めず、使われうるものとして扱う。送り先の無い refspec が `tag <名前>` や `--tags` と混ざる push では、その送り先の無い refspec について設定が使われうるので、使われうる側に入る。書き換えの指定を多めに見積もると、Redmine から得た部分がある push は止まり、利用者に端末での実行を案内する（下の「Redmine から得た部分を含む、履歴を書き換える push」）。止めるときに、待ちも C4 の質問も作らない。少なく見積もると、承認の無い強制の更新や削除を通すため、多めの側に倒す
   - 強制の指定は、`-f`・`--force`・`--force-with-lease`（値の有無によらない）と、`+` で始まる refspec の引数と、設定が使われうる push での `remote.<name>.push` の `+` で始まる値である。`--force-if-includes` は `--force-with-lease` と一緒のときだけ働き、単独では強制の更新を行わないので、単独では強制に数えない
   - 削除の指定は、`-d`・`--delete`・`:<ref>` の refspec の引数・`--prune`・`--mirror`・`remote.<name>.mirror` が真であることと、設定が使われうる push での `remote.<name>.push` の `:<ref>` の値（送り元が空の値）である
   - タグを足す指定は、`--tags` と、タグを足す実効の値が真であることである。実効の値は、`push.followTags` を初期値とし、引数の `--follow-tags`・`--no-follow-tags` を前から順に当てた最後の値である（[オプションの解析](https://github.com/git/git/blob/v2.53.0/builtin/push.c#L520-L560)）。`--no-follow-tags` があるだけでは、後ろに `--follow-tags` があれば偽にならない
   - サブモジュールの公開は、サブモジュールの実効の値が `on-demand` か `only` であることである。実効の値は、git と同じ順で求める。設定の `submodule.recurse`（真なら `on-demand`）と `push.recurseSubmodules` を、git が読む順（設定の出力の順）に当てて後のものを残し、その上に引数の `--recurse-submodules=<値>`・`--no-recurse-submodules` を前から順に当てた最後の値である（[設定の扱い](https://github.com/git/git/blob/v2.53.0/builtin/push.c#L478-L483)）
   - 設定（`remote.<name>.push`・`remote.<name>.mirror`・`push.default`・`push.followTags`・`push.recurseSubmodules`・`submodule.recurse`）は、読み替えの設定を読む同じ `git config --get-regexp` で読み、`RewriteRules` に入れて `push_plan` へ渡す（git の起動は増えない）。読み取りの結果では、設定ごとの値の不在と、読み取りの失敗を分ける。複数の設定をまとめて検索するので、終了コードは検索の全体の結果しか表さない。終了コードが 0 なら、出力に行が無い設定を、値が無いものとする（`push.default` だけが設定されていれば、ほかの設定は出力に無い）。終了コードが 1 なら、どの設定にも値が無い。それ以外の終了コードを、読み取りの失敗とする。値が無いと確かめた設定だけ、git の既定の値を使う。失敗したときは、強制・削除・サブモジュールの有無を確定できないので、試行に回さずに元の push を止め、git の設定を直してから打ち直す案内を出す。試行の時点で早送りだった結果からは、その後の強制の更新を除けないためである
2. サブモジュールの実効の値が、公開しない値（`no`・`check`）だと確かめられなければ、照合の前に止める。`on-demand`・`only` は別のリポジトリへの公開になり、送る ref と宛先をこの照合では確定できない。設定の読み取りの失敗や、引数を読めないことで実効の値が分からないときも、同じく止める。手順 4 の試行は親のリポジトリの ref を求めるだけで、サブモジュールの公開を確かめないので、試行には回さない。停止理由には、`--recurse-submodules=no` を付けて打ち直す案内を出す
3. 強制か削除の指定が 1 つでもあれば、下の「履歴を書き換える push」の扱いにする。試行の結果では決めない。試行の時点で早送りだった強制 push や、消す ref が無かった `--prune` も、本番の push までに送り先が変われば履歴を書き換えうるためである
4. 送る ref を次の表で求める

| push の形 | 求め方 |
| --- | --- |
| 引数だけで送り先が決まる。`--delete` があれば、引数を送り元としてではなく消す ref として読み（`:` の有無を見ない）、引数がすべて `refs/` で始まる完全な名前である。`--delete` が無ければ、refspec の引数がすべて、`<送り元>:refs/…` の完全な送り先を書いた形か、次の条件を満たす送り先の無い形である。完全な送り先とは、`refs/` で始まり、ワイルドカードの `*` を含まない名前である。送り元か送り先に `*` を含む refspec は、ここに当たらない。送り先の無い形の条件は、`remote.<name>.push` が無く、`push.default` が `upstream`（古い別名の `tracking` を含む）でないと読めていて、送り元がローカルのブランチ 1 つ（`refs/heads/<名前>`）だけに一致することで、このとき git は送り先を同じ `refs/heads/<名前>` にする。一致は、送り元の SHA を求める同じ読み取りで確かめ、git の起動を増やさない。よく使う `git push origin <ブランチ>` を試行に回さないためである。どちらでも、`tag <名前>`・`--mirror`・`--prune`・`--all`・`--branches`・`--tags`・タグを足す実効の値が無く、`remote.<name>.mirror` が真でない | 引数を読む。push URL がいくつあっても、git は同じ ref の組を全部の URL へ送るので、送り先ごとに同じ組を並べる |
| 上に当たらない（refspec が無い、上の条件を満たさない送り先の無い refspec か `tag <名前>` がある、`*` を含む refspec か完全な名前でない送り先がある、上の指定がある、`mirror` が真、`--delete` の ref に完全な名前でないものがある） | 同じ引数に `--dry-run --porcelain --no-verify` を足して git に解決させる。出力は push URL ごとに分かれる（`To <URL>` の行の後に、その送り先で変わる ref の行が並ぶ）ので、送り先ごとに実際の ref を求め、公開先の組と書き換える組も送り先ごとに作る。`--no-verify` を足すのは、利用者が設定した `pre-push` hook を照合のための試行で動かさず、本番の push でだけ動かすためである |

`--delete` の ref が完全な名前なら試行しないのは、消す ref が引数だけで決まり、試行は git の起動を 1 回と送り先への接続を push URL ごとに 1 回増やすだけだからである。代わりに、短い名前の削除も引数から推すことはできるが、送り先にある ref と照らさないと、どの ref に当たるかを決められないので採らない。試行が失敗したとき、出力を読めないときは、変わる ref を確定できないので止める。

**`remote.<name>.push` を設定したリモートへの送り先の無い push も、試行に回す。** 試行は、push 1 回につき git の起動を 1 回と、送り先への接続を push URL ごとに 1 回増やす。それでも回すのは、git がこの設定で送り先を写す規則（送り元の `refname_match` による照合、ワイルドカード、一致しないときの `push.default`）を NDF で再現すると、git と違う ref を承認の対象にしうるためである。代わりの案として、設定の値が完全な名前の送り先を持ち、ワイルドカードを含まないときだけ、設定から送り先を写す分岐も考えた。この分岐でも、送り元がどの設定の値に一致するかは `refname_match` の規則で決まり、その再現を誤ると、利用者が確かめた ref と別の ref を照らすことになる。そこで、この分岐は採らない。費用が増えるのは、`remote.<name>.push` を設定したリポジトリで、送り先を書かずに push するときだけである。送り先を書いた `<送り元>:refs/heads/<名前>` の形で push すれば、試行は要らない。

**push で照らす部分には、送り先の ref 名をいつも含める。** 部分は、送り先の ref 名と、push するコミットの範囲（`<基点>..<push するコミット>`）の差分とコミットメッセージから、`public_text` に当たらない文を抜き出したものである。基点は、照らす時点の送り先の ref の SHA で、送り先に無い ref ではベースブランチの送り先の SHA である。送り先の ref とベースブランチの今の SHA は、push URL ごとに 1 回の `git ls-remote <push URL> <ref>…` でまとめて読む。読んだ結果では、送り先に ref が無いこと（出力にその ref の行が無い）と、読み取りの失敗（終了コードが 0 でない）を分ける。失敗なら、基点を決められないので止める。この読み取りは、下の「送り先の ref の拘束」にも使う。公開の待ちには送り先ごとの基点を保存し、`--run` は保存した基点で部分を計算し直す（下の「push の基点を保存する理由」）。ref 名は、差分が空でも、既存のコミットから新しいブランチを作って push するときでも照らす。作業の全体のブランチの名前（`<branch_prefix><番号>-<要約>`）の要約は Redmine の題から作るので、`public_text` に当たらず、承認が要る。抜き出した部分が無いとき（送り先の ref 名も含めて Redmine から得たものが無い）だけ、承認なしで通す。

**送り先の ref は、git が実際に更新する ref と同じになるように拘束する。** git は、完全な名前の送り先でも、その名前の ref が送り先に無く、`refname_match` で一致する別名の ref（`refs/heads/refs/heads/<名前>` など）があれば、そちらを更新先に選ぶ（[送り先の解決](https://github.com/git/git/blob/v2.53.0/remote.c#L1187-L1229)）。早送りの push でも同じである。そのため、承認した ref 名と、実際に更新される ref が違いうる。次の 3 か所で拘束し、拘束できないときは公開しない。

| 時点 | 確かめること | 違ったとき |
| --- | --- | --- |
| 照合（hook と NDF 自身の push の直前） | 上の `git ls-remote` には送り先の ref 名をそのまま渡すので、git は名前の末尾が一致する ref をすべて返す。返った ref のうち、送り先の ref と違う名前で、`refname_match` が送り先の名前に一致するもの（別名）が無いこと。読み取りは基点と同じ 1 回で、増えない | 更新先を拘束できないので止める。待ちは作らない（`hold=False`）。停止理由に別名の ref を示す |
| `--run` の push の直前 | 基点の確かめで読む同じ `git ls-remote` の結果で、別名が無いこと | 公開せずに止める |
| `--run` の push の後 | `--porcelain` を付けた push の出力が示す更新先の ref が、承認した ref と同じこと | 「公開済み」とせず、承認していない ref へ送ったことと、その ref を出して止める。戻すかは利用者が決める |

照合と push の間に別名の ref が作られる場合は、シェルツールの push では防げない（hook は push の後に動かない）。`--run` では push の後の確かめで見つける。別名の ref は、完全な名前の ref を名前に含む ref で、ふだんの作業では作られない。

**ref の削除は、送る SHA を持たない操作として扱う。** 削除では送るコミットが無いので、部分は送り先の ref 名だけにし、コミットの範囲と基点は計算しない。削除は履歴を書き換える push なので、Redmine の題を含むブランチを消す push は、下の「Redmine から得た部分を含む、履歴を書き換える push」のとおり止めて、利用者が端末で打つ。

**止めた公開は、そのまま再現できる形で保存する。ただし、URL・秘密・履歴を書き換える指定は保存しない。** 照合が通らないとき、止めた側（hook か NDF 自身の公開の直前）は、公開の待ちを `publish-pending/<待ちの識別子>.json`（状態ディレクトリの `tickets/<所有者>/<リポジトリ>/`、`0600`）に書く。公開の待ちは、公開先の組の全体、置き換えの鍵、送り出す予定の入力のすべて、待ちの出どころ（`held`）、待ちを作った作業のブランチを持つ。

**入力の全文は、保存する前に秘密の形を検査する。** `hold_publish` は、PR の題と本文、コメントの本文、push するコミットメッセージと、差分から抜き出した Redmine から得た部分に、送信待ちと同じ `reject_secrets` を当てる。当たれば待ちを書かずに止め、停止理由には当たった項目の名前（`pr.body` など）だけを出す。値は、停止理由にも質問にも出さない。下書きに混ざったトークンが、まだ GitHub に出ていなくても、待ちのファイルと承認の質問を通じて会話に平文で残るためである。利用者は、秘密を除いてから公開を打ち直す。待ちのファイルは書いた後にも変えられるので、`publish_question` も、質問の文を返す前と端末に表示する前に、組み立てた文の全体（差分から抜き出した部分と、待ちから読み直した値を含む）に同じ検査を当てる。当たれば、項目の名前だけを出して質問を返さずに止める。

| 公開の種類 | 保存する入力 |
| --- | --- |
| `push` | リモートの名前、送り先ごとのリポジトリ名（URL は保存しない）、送るコミットの SHA と送り先の ref 名の組（`<SHA>:<ref>`。削除では SHA の無い `:<ref>`）、送り先ごとの基点の SHA と、基点を取った ref の名前（送り先の ref か、送り先に無い ref ではベースブランチ）。履歴を書き換える push の待ちは作らない |
| `pr`（新規） | 題と本文の全文、head のリポジトリとブランチ、base のブランチ |
| `pr`（更新） | 題と本文の全文、PR の番号、待ちを書いた時点の GitHub の題と本文のハッシュ |
| `comment`（新規） | 本文の全文、PR の番号。投稿する本文の末尾には、待ちの識別子を持つ目印（`<!-- ndf-publish-id: <待ちの識別子> -->`）を付ける |
| `comment`（編集） | 本文の全文、PR の番号、コメントの ID、待ちを書いた時点の GitHub の本文のハッシュ。本文の末尾に新規と同じ目印を付ける |

**題と本文以外の変更を含む `gh pr edit` は、待ちにせず、コマンドを打った AI が 2 つに分けて打ち直す。** PR の更新の待ちは題と本文だけを保存し、`--run` もそれだけを書く。`gh pr edit` に、題と本文のオプション（`--title`・`--body`・`--body-file`）以外の変更（`--add-label`・`--add-reviewer`・`--base` など）が混ざっているとき、そのまま待ちにすると、`--run` で出したときにほかの変更が反映されない。そこで、`tickets-publish` の hook は、そうした `gh pr edit` を、`publish_check` の前に待ちを作らずに止める。止めるときは、元のコマンドを 2 つに分けたコマンドを組み立てて、停止理由としてコマンドを打った AI へ返す。1 つは題と本文のオプションだけ、もう 1 つは残りのオプションだけを持つ。分け方は、オプションの名前で決まるので機械的に決められる。AI はそのまま 2 つを打ち直し、利用者に分割や打ち直しを求めない。題と本文のコマンドは、ほかの更新と同じく照合し、要れば待ちにして公開の承認を利用者に求める。利用者に求めるのは、この公開の承認だけである

- **作業のブランチを残す理由**: コメントの待ちは PR の番号とコメントの ID しか持たないので、公開先からは、どの作業が作った待ちかを決められない。待ちを作るときに作業のブランチを残し、後片付けは、終えた作業のブランチと一致する待ちを消す。作業のブランチは、hook では作業場所の今のブランチ、NDF 自身の処理では対象の PR の head のブランチ（push では送るブランチ）である
- **更新と編集の前の本文のハッシュ**: 承認を待つ間に共同作業者が PR やコメントを編集すると、`--run` が古い入力で上書きしてしまう。そこで、競合を確かめる基準（更新する PR の番号かコメントの ID と、更新の前の本文のハッシュ）を、待ちを書けるプロセスが変えられない署名つきの承認の行に記録する。待ちのファイルの値は、署名されていないので基準に使わない
  1. `publish_question` は、更新と編集の待ちでは、質問を作る前に GitHub の今の本文を読む。ハッシュが待ちの値と違えば質問を作らず、待ちの本文と今の本文の差分を示して止める（古い待ちの消し方は下の 6、出力の検査は 7）。同じなら、更新の対象と前の本文のハッシュを質問の文に載せる（回答の署名が及ぶ）
  2. `publish_request` は、承認の行に更新の対象と前の本文のハッシュを入れて署名する
  3. `--run` は、更新と編集の直前に今の本文を読み、ハッシュを承認の行の値と照らす。違えば上書きせず、差分を示して止める
  4. キーを持たないプロセスが止めた更新と編集の待ちは、待ちの識別子を持つ承認の行が無いので、承認のハッシュだけでは出さない。`--run` は `--question` を案内して止める
  5. **同じ対象の更新か編集の待ちが残っている間は、その対象への更新と編集をすべて `--run` から出す。** 打ち直した元のコマンドは `publish_check` を通りうるが、`publish_check` は公開先と Redmine から得た部分だけを照らし、前の本文のハッシュを照らさない。題や本文を変えた編集でも、公開先と Redmine から得た部分が同じなら古い承認の署名で通り、承認を待つ間に共同作業者が保存した本文を上書きしうる。そのため、`tickets-publish` の hook と NDF 自身の書き込み（`RedmineFiling.edit`）は、`gh pr edit` とコメントの編集を打つ前に、同じ対象（リポジトリと PR の番号か、コメントの ID。置き換えの鍵と同じ）の待ちを探し、見つかれば `publish_check` の結果によらず止める。止めた後の扱いは、入力が待ちと同じかで分ける。同じ入力とは、PR の更新では題と本文のハッシュが、コメントの編集では本文のハッシュが、待ちの値と同じことである

     | 入力 | 扱い | 案内 |
     | --- | --- | --- |
     | 待ちと同じ | 新しい待ちを作らない | `ndf tickets publish --run <待ちの識別子>` |
     | 待ちと違う | 新しい編集として `hold_publish` で新しい待ちを書き、置き換えの鍵が同じ古い待ちを置き換える。新しい待ちは識別子とハッシュが違うので古い承認を引き継がず、新しい質問で、新しい入力と今の GitHub の本文のハッシュを結び付けた承認を取る | `ndf tickets publish --question <新しい待ちの識別子>` |

  6. **GitHub の今の本文が待ちの前の本文と違う待ちは、復旧が済んでいない待ちでないと確かめてから消す。** `--run` と `--question` はこのとき、上書きも質問もしない。消すのは、利用者が古い待ちを手で片付けなくても、今の本文に合わせて打ち直した編集が承認の手順に進めるようにするためである。消す前に、`--run` と同じ待ちごとのロックを取り、`publish.jsonl` を読み直して、復旧が済んでいない待ちかを確かめる。復旧が済んでいない待ちとは、次のどちらかに当たる待ちである。(a) 「公開中」の行があり、その後に「公開済み」の行も「未着手」の行も無い。本文の違いが前の `--run` 自身の書き込みかもしれない。結果不明の待ちもここに入る。(b) 更新と編集で「公開済み」の行があり、「上書きの確認」の行が無い。前の書き込みで失われた共同作業者の編集を、まだ調べていない。復旧が済んでいない待ちは、待ちも承認の記録も消さず、`ndf tickets publish --run <待ちの識別子>` で復旧する案内を出す。それ以外なら、その待ちと質問・回答を消す。上の 5 の表で `hold_publish` が古い待ちを置き換えるときも、同じロックの中で同じ確かめを行い、復旧が済んでいない待ちは置き換えずに止めて、`--run` での復旧を案内する
  7. **競合を知らせる出力にも、秘密の形の検査を当てる。** 6 の出力には、待ちの題と本文の全文、今の GitHub の本文との差分、今の本文に合わせた編集を打ち直すと新しい待ちになることを出す。その前に、差分を組み立てる前の GitHub の今の題と本文と、出力する待ちの全文に、`hold_publish` と同じ `reject_secrets` を当てる。待ちを書いた後に混ざった秘密や、共同作業者が GitHub の本文に書いた秘密を、会話と実行の記録に平文で残さないためである。当たれば、全文と差分を出さず、当たった項目の名前（`pr.body`・`github.title`・`github.body` など）だけを出す。`--question` は競合を見つけると質問を組み立てずに終わるので、質問を返す前の検査とは別に、この出力の前に検査する
- **書き込みの間の編集は防げず、書いた後に見つける**: 本文を読む操作と書き込む操作は別の API 呼び出しで、GitHub の PR とコメントの更新には、版を照らして書く方式が無い。そのため、`--run` の読み取りと書き込みの間に保存された編集は、上の照合では防げない。`--run` は、書き込みの後に編集の履歴を 1 回の GraphQL の問い合わせで読む。読むのは、本文の編集（`userContentEdits`）と、PR では題の変更（タイムラインの `RenamedTitleEvent`。[PR のスキーマ](https://docs.github.com/en/graphql/reference/pulls#pullrequest)・[題の変更](https://docs.github.com/en/graphql/reference/issues#renamedtitleevent)）である。題は `userContentEdits` に載らないので、題だけの変更を見落とさないために一緒に読む。読み取りの時刻（手順 5）の後・自分の書き込みの時刻の前に、別の編集者の本文の編集か題の変更があれば、「上書きした可能性がある」と出す。出力には、上書きされた本文か変更前の題（`RenamedTitleEvent` の `previousTitle`）と編集者を添え、利用者が戻せるようにする。ただし、編集の履歴から得た本文は、出力する前と `publish.jsonl` に足す前に `reject_secrets` を当てる。題にも同じ検査を当てる。当たれば、本文や題を出力にも記録にも残さず、編集の ID（`userContentEdits` か `RenamedTitleEvent` のノードの ID）・編集者・時刻と、当たった項目の名前だけを残す。利用者は、その ID で GitHub の編集の履歴を開いて戻せる。共同作業者が本文に書いた資格情報を、会話と追記だけの台帳に平文で残さないためである。書き込みの結果と、この確かめの結果は別の行に記録する。「公開済み」の行には、書き込みの結果と、読み取りと書き込みの時刻を入れ、確かめが済んでいないこと（`edits_checked: false`）を残す。確かめが済んだら「上書きの確認」の行（待ちの識別子・`overwrite_suspected`・見つけた編集。本文は上の検査を通ったものだけ）を足す。履歴の読み取りが失敗したときは、「上書きの確認」の行を足さず、待ちも消さずに止め、理由と打ち直しの案内を出す。打ち直した `--run` は、「公開済み」の行があり「上書きの確認」の行が無いことを見て、公開を繰り返さずに確かめだけを行う（下の手順 2）。この確かめは、更新と編集の `--run` 1 回につき GitHub の読み取りを 1 回増やす。打ち直しの確かめ（下の「更新と編集の書き込んだかの確かめ」）で同じ履歴を既に読み、その結果が読み取りの時刻から今までを覆っていれば、それを使い、もう読まない
- **push の基点を保存する理由**: push が成功した後、「公開済み」の行を書く前に `--run` が止まると、送り先の ref は送った SHA まで進んでいる。打ち直した `--run` が今の送り先の ref から部分を計算すると、差分が空か別のものになり、承認の照合に通らず、既に公開したかを確かめる所まで進めない。そこで、待ちを書いた時点の基点を保存して部分を計算する。保存した基点は待ちを書けるプロセスが変えうるので、`--run` は、基点が既に公開されたコミットであることを `git merge-base --is-ancestor` で確かめ、辿れなければ止める。辿る元は、送り先にその ref があれば今の送り先の ref の SHA、無ければ待ちに保存した「基点を取った ref」（ベースブランチ）の今の送り先の SHA である。初回の push では送り先の ref がまだ無いので、ベースブランチから辿る。push が成功した後に止まった `--run` の打ち直しでは、送り先の ref が送った SHA になっており、基点はその祖先なので通る。既に公開されたコミットを基点にすれば、基点より前の内容は新たに公開されないので、照らす部分から漏れない
- **URL を保存しない理由**: push の URL は認証情報を含みうる。保存すると、トークンが待ちのファイルに平文で残り、再開のときに git の引数として同じ利用者のほかのプロセスから見える。`--run` は、保存したリモートの名前から URL を求め直し、上の表と同じ検査（認証情報・読み替え・リポジトリ名が保存した名前と同じか）を通った URL だけを `git push` に渡す。検査を通らなければ公開しない。そのため、承認した送り先と、再開した git が実際に接続する送り先は同じである。認証情報を含む URL のリモートでは、公開の待ちを作らずに止める
- **Redmine から得た部分を含む、履歴を書き換える push は、AI からは行わない。利用者が自分の端末で打つ**: 強制 push と ref の削除（上の「push で変わる ref」の正規化で、強制か削除の指定があった push。`-f`・`--mirror`・`--prune`・`remote.<name>.mirror` と、設定から引き継ぐ `+`・`:<ref>` を含み、試行の結果によらない）は、共通原則の C4（戻せない操作）に当たる。今の hook の登録（`contracts/hooks/guards.json`）には、強制 push と ref の削除で人の承認を確かめる guard が無い。そこで、Redmine から得た部分を含む書き換えの push は、承認があってもなくても、AI のシェルツールからも NDF 自身の処理からも実行しない。扱いは次の 4 つである
  - **hook と NDF 自身の push は、いつも止める**: `publish_check` は、`PushPlan` が強制か削除の指定を持ち、Redmine から得た部分があれば、承認の行を照らさずに止める。公開の待ちも C4 の質問も作らない。停止理由には、書き換える送り先のリポジトリと ref、強制で更新するか削除するか、Redmine から得た部分の全文（秘密の形の検査を当てた後）を並べ、利用者が自分の端末で元の push を打つ案内を出す。キーを持たないプロセスで止めたときも同じ案内にする
  - **AI が承認を取って実行する経路を作らない理由**: 承認した後に AI が打つ push を、承認した ref と変更前の SHA に固定することを試みた。しかし、`git push` は完全な名前の送り先も `count_refspec_match` で解決し、その名前の ref が送り先に無ければ、別名で一致する ref（`refs/heads/refs/heads/<名前>` など）を更新先に選ぶ（[送り先の解決](https://github.com/git/git/blob/v2.53.0/remote.c#L1187-L1229)）。lease の名前も同じ別名に一致する。そのため、実際に更新される ref が承認した完全な名前と同じであることを、更新の時点で保証できない。保証できない操作を AI に任せず、利用者が自分の目で確かめて打つ。利用者が端末で打つ push は AI のツールの呼び出しではないので、hook を通らず、利用者自身の判断で実行される
  - **`--run` は書き換えを行わない**: 公開の待ちのファイルは署名されていないので、待ちを書けるプロセスが削除や強制の組を書き込むことも考える。そのため `--run` は、push の直前に、待ちの組ごとに入力の形を検査する。送り元が空でなく、40 桁の SHA で、コミットであること、送り先が `refs/` で始まり `*` を含まない完全な名前であること、`+` で始まらないことを確かめ、1 つでも外れれば push しない。コミットかどうかは、重複を除いた送り元の SHA を標準入力で 1 回に渡す `git cat-file --batch-check` で確かめる。SHA ごとに git を起動しないので、送る組の数によらず git の起動は 1 回である。`--run` の push は強制の指定を付けないので、早送りでない更新は git が拒む。そのため、待ちを書けるプロセスが公開の承認だけで、削除や強制の更新を `--run` に渡すことはできない
  - 変わる ref を確定できない push は、C5 の照合の前に止める

  Redmine から得た部分を含まない履歴を書き換える push は、C5 の照合を承認なしで通るので、この設計では止めない。どのリポジトリでも強制 push と ref の削除の前に人の承認を確かめる guard は、この設計の範囲の外として別の課題（ https://github.com/devbasex/ai-plugins/issues/5441 ）で扱う

履歴を書き換える push のほかは、停止理由には `ndf tickets publish --question <待ちの識別子>` を出す。PR の本文やコメントの本文はまだどこにも投稿されていないが、公開の待ちに全文があるので、利用者は実際に出そうとした文面で承認できる。

**承認の記録と照合の流れは、接続の承認の質問と同じ部品を使う。**

1. `ndf tickets publish --question <待ちの識別子>` は、公開の待ちから `publish_question` で区分 `ndf-ask:redline:C5` の質問を `gate` で返す。質問の文には、公開先のすべて（送り先のリポジトリと ref の組）、Redmine から得た部分の全文、PR の題と本文の全文、コメントの本文の全文を載せる。全文は参照先へのリンクで代えない。利用者が見た文面と、承認の行が結び付く文面を同じにするためである。push では差分の全体は載せず、送るコミットの範囲と、差分を見るコマンド（`git diff <基点>..<SHA>`）を添える。差分のうち Redmine から得た部分は全文を載せる。質問のリクエストには、待ちの識別子と待ちのハッシュを残す
   - 質問の文が、送信待ちの `sync` と同じ質問の長さの上限を超えるときは、切り詰めて問わない。質問を返さず、利用者が端末で `ndf tickets publish --question <待ちの識別子>` を打つよう求める停止理由を返す。端末（標準入力と標準エラーが tty）で打たれたときは、端末に質問の文の全文と、その質問の文のハッシュを表示する。`confirm_terminal` は、承認者の名前と、表示した質問の文のハッシュの先頭 8 文字を照らす。一致すれば、表示した質問の文に含まれる待ちの識別子と待ちのハッシュを入れて、`publish_request` と同じ承認の行（承認の経路は `terminal`）を署名して足す。質問の文が待ちのハッシュを含むので、利用者が打った値は待ちの入力の全体に結び付く。そのため、長い PR やコメントでも、利用者は全文を読み、同じ入力に承認を結び付けられる
2. 利用者の回答は、`launch-answer` の hook が `answers/<リクエストの識別子>.jsonl` に署名つきで記録する（tickets の質問への回答と同じ。「回答の記録」）。質問の文が待ちの識別子と待ちのハッシュを含むので、回答の署名はそれにも及ぶ
3. `ndf tickets publish --request <ID>` は `publish_request` で、公開の待ちから文と待ちのハッシュを作り直し、文のハッシュで回答を照らす。承認なら `publish.jsonl` に、承認のハッシュ・待ちの識別子・待ちのハッシュ・承認者・時刻・使ったリクエストの識別子を持つ承認の行を、API キーで署名して足す。見送りなら、同じ値を持つ見送りの行を署名して足し、公開の待ちとその質問・回答を消す
4. 公開を打ち直すと、`publish_check` が承認のハッシュで承認の行を探す。同じ承認のハッシュの最後の行が見送りなら、承認は無いものとして止める。公開先か Redmine から得た部分が変わっていれば一致しないので、もう一度止まる

**見送りの行を残すのは、見送った公開を古い承認で通さないためである。** キーを持たないプロセスは、承認済みの公開先と部分でも待ちを作って止まる。利用者がその待ちを見送った後に、キーを持つ会話から同じ公開を打ち直すと、見送りの記録が無ければ前の承認で通ってしまう。後で同じ承認のハッシュをもう一度承認すれば、その承認の行が最後の行になるので、また通る。

**`--run` は、待ちごとの排他の中で、公開の結果を記録してから公開の待ちを消す。** 公開の結果を `publish.jsonl` に残すのは、同じ承認でどのコミット・PR・コメントを出したかを後からたどるためと、途中で止まった `--run` の打ち直しで 2 回出さないためである。同じ待ちに `--run` を 2 つの端末で打っても 1 回だけ出すため、`--run` は次の順で進める。

1. 待ちごとのロック（`publish-pending/<待ちの識別子>.lock`。`outbox.lock` と同じく `locks.append` の秒まで待つ）を取る。取れなければ、ほかの `--run` が進めていると出して止める
2. ロックの中で `publish.jsonl` と公開の待ちを読み直す。その待ちの識別子に「公開済み」の行があれば、公開はしない。更新と編集で「上書きの確認」の行が無ければ手順 7 の確かめだけを行い、手順 8 の後片付けをしてから、記録した結果を返す。待ちが無く「公開済み」の行も無ければ、待ちが無いと出して止める
3. 今の待ちに対応する実行の記録を決める。実行の記録は、待ちの識別子と待ちのハッシュが今の待ちと同じ「公開中」の行のうち、最後の行である。実行の記録があれば、下の「打ち直しの確かめ」を先に行う。全部が既に出ていれば、承認を照らし直さずに「公開済み」を足し、手順 7 と手順 8 へ進む。前の `--run` は「公開中」の行を足す前に承認を照らしており、出たものはその時の入力と同じだと確かめたためである
4. 実行の記録が無く、待ちの識別子が同じでハッシュの違う「公開中」の行が残っているときは、前の入力での公開の結果が分からない。新規のコメントでは、その待ちの識別子の目印を持つコメントを探す。見つかれば、前の入力で投稿済みとしてそのコメントを示して止める。見つからなければ、下の「結果を確定できない」と同じく止める。ほかの種類は、手順 5 へ進む（push は同じ SHA を同じ ref へ送るだけなので結果は変わらない。新規の PR は、同じ head と base の開いた PR があれば GitHub が作成を断る。更新と編集は、前の本文のハッシュの照合で上書きを止める）
5. 承認の行を照らす（上の「`--run` が照らすハッシュ」の表）。push の部分は、保存した基点から計算する。更新と編集では、「公開中」の行を足す前に GitHub の今の本文を読み、承認の行の前の本文のハッシュと照らす。違えば「公開中」の行を足さず、上の「更新と編集の前の本文のハッシュ」の 6 の扱いにする。書き込みに着手していない待ちに「公開中」の行を残すと、打ち直しても同じ競合で止まり続けるためである。同じなら、この読み取りを手順 6 の書き込みの直前の読み取りとして使う（読み取りは 1 回）。実行の記録が無ければ、`publish.jsonl` に新しい「公開中」の行（待ちの識別子・待ちのハッシュ・承認の行の番号・公開先の組。更新と編集では、この手順の読み取りの時刻 `read_at` も）を足し、これを実行の記録にする
6. 公開する（手順 3 で出ていないと分かったものだけ）。push は `git push --porcelain --no-follow-tags --recurse-submodules=no <検査を通った URL> <SHA>:<ref>` を送り先ごとに打ち（直前と直後に上の「送り先の ref の拘束」を確かめる）、保存した ref 以外を送らない。`push.followTags` や `push.recurseSubmodules` の設定があっても、承認に出ていないタグやサブモジュールを送らないためである（今の `progress/units_sync.py` と同じ指定）。PR の更新とコメントの編集は、手順 5 の読み取りで前の本文と照らした後、続けて書き込む。書いた後、「公開済み」の行（待ちの識別子・承認の行の番号・公開先の組・結果）を足す。結果は、push では送り先ごとの ref と送った SHA、PR では PR の番号と URL、コメントではコメントの ID である。更新と編集では、読み取りと書き込みの時刻と `edits_checked: false` も入れる
7. 更新と編集では、上の「書き込みの間の編集」の確かめを行い、「上書きの確認」の行を足す。読み取りが失敗すれば、待ちを残して止める
8. 公開の待ちと、その質問・回答を消し、ロックを放す。手順 2 で記録した結果を返すときと、手順 3 で前の結果を復旧したときも、この後片付けを通る

**打ち直しの確かめは、出たものが待ちと同じだと確かめられたときだけ成功とする。** 「公開中」の行があって「公開済み」の行が無い待ちは、前の `--run` の結果が分からない 1 件である。出す前に、既に出ているかを次のとおり確かめる。

| 公開の種類 | 既に出ているかの確かめ方 | 同じものが出ていたとき | 見つからないとき |
| --- | --- | --- | --- |
| `push` | 送り先ごとに `git ls-remote <URL> <ref>` の SHA が送る SHA と同じか | その送り先は送り直さない。全部が同じなら「公開済み」を足して終える | 違う送り先だけを push する（同じ SHA を同じ ref へ送るので、2 回出ても結果は変わらない） |
| `pr`（新規） | head のリポジトリとブランチ・base のブランチ・題・本文が、すべて待ちと同じ開いた PR があるか | その PR を結果にする | 同じ head の開いた PR が無ければ作る。同じ head で base・題・本文のどれかが違う PR があれば、結果にせず止める |
| `pr`（更新） | 今の値では決めず、下の段落の「書き込んだかの確かめ」で編集の履歴から決める | 書き込み済みなら、履歴の編集の時刻で「公開済み」を足す | 未実行か結果不明の扱いにする |
| `comment`（新規） | PR のコメントに、待ちの識別子の目印を持ち、本文が待ちと同じものがあるか | そのコメントを結果にし、もう投稿しない | 保留にして止める（下の段落） |
| `comment`（編集） | 今の値では決めず、下の段落の「書き込んだかの確かめ」で編集の履歴から決める | 書き込み済みなら、履歴の編集の時刻で「公開済み」を足す | 未実行か結果不明の扱いにする |

**更新と編集の書き込んだかの確かめは、今の値ではなく編集の履歴で決める。** 今の題と本文が承認の時点の値に戻っていても、前の書き込みが行われなかった証拠にはならない。前の書き込みの後に、共同作業者が元へ戻したこともありうるためである。そこで、「公開中」の行があり「公開済み」も「未着手」も無い更新と編集では、今の値によらず、上の「書き込みの間の編集」と同じ 1 回の問い合わせで、`read_at` より後の編集の履歴を読む。結果を次の 3 つに分ける。

| 分け方 | 条件 | 扱い |
| --- | --- | --- |
| 書き込み済み | `read_at` より後に、この認証の利用者による、待ちで変える題か本文を待ちの値にする編集（変える方の本文の編集か題の変更。両方を変える待ちでは両方）がある | その編集の時刻を書き込みの時刻として「公開済み」を足す。読み取りの時刻は「公開中」の行の `read_at` を使う。手順 7 の上書きの確かめは、同じ読み取りの結果が `read_at` から今までを覆っていれば、それで行う。覆っていなければ、足りない区間だけ読む |
| 未実行 | 履歴を `read_at` より前まで欠けずに読めて、上の編集が無い | 「未着手」の行（待ちの識別子と理由）を足して「公開中」を閉じ、上の「更新と編集の前の本文のハッシュ」の 6 の扱いにする |
| 結果不明 | 履歴の読み取りが失敗した、ページを `read_at` まで辿れなかった、`read_at` が無い古い行である | 書き込みも待ちの削除もせずに止める。停止理由には、GitHub の編集の履歴を確かめる方法を出す。書かれていないと利用者が確かめたときだけ、`--repost` を付けた `--run` で書き込む（重複でなく上書きになりうることを承知のうえで選ぶ） |


照らせなかったもの（目印はあるが本文が違うコメント、base の違う PR）は、今回の公開の結果として記録しない。確かめる読み取りが失敗したときも、出さずに止まり、理由を出す（打ち直せる）。

**新規のコメントで目印が見つからないときは、自動で投稿し直さない。** 前の投稿のリクエストを GitHub がまだ処理している間は、コメントの一覧に目印が無くても、投稿されていないとは言えない。投稿し直すと、先の投稿と後の投稿の両方が残りうる。そこで `--run` は、「結果を確定できない」と出して止め、待ちを残す。GitHub で投稿が見えないことを確かめても、処理中の前のリクエストが後から反映されないとは確定できない。そのため、`--repost` は 1 回だけ出すことを保証する操作として扱わず、重複しうることを承知した利用者が選ぶ操作と定める。

- 止めるときの出力には、「前の投稿が後から反映されると、同じコメントが 2 件になりうる」ことと、目印（`ndf-publish-id: <待ちの識別子>`）でコメントを探す方法を出す
- 利用者が `ndf tickets publish --run <待ちの識別子> --repost` を打ったときだけ、新しい「公開中」の行を足して、同じ目印で投稿する
- 投稿の後に同じ目印のコメントが 2 件あれば、`--run` は両方の URL を出し、どちらを消すかを利用者に委ねる。NDF は利用者の確かめなしにコメントを消さない
- `--repost` は、目印が見つからない新規のコメントの待ちと、更新と編集の結果不明の待ち（上の「更新と編集の書き込んだかの確かめ」）にだけ効き、ほかの待ちでは断る

**承認の署名を確かめられるのは、キーを持つプロセスだけである。そのため、キーを持たないプロセスの公開は、キーを持つ前景のコマンドに任せる。** NDF が起動した AI・レーン・前景のコマンドの子は、承認の行の署名を確かめられない。署名を確かめずに承認の行を信じると、キーを読まずに書いた偽の行でも公開が通ってしまう（設計書の「承認とキーで防げる範囲」）。そこで、キーを持たないプロセスで照合が必要な公開（Redmine から得た部分がある公開）は、承認の行があってもその場では出さず、`held: "keyless"` の公開の待ちを書いて止まる。停止理由には `ndf tickets publish --run <待ちの識別子>` を出す。ただし、Redmine から得た部分を含む履歴を書き換える push は、待ちを作らず、前景の会話でも AI からは打たないので、利用者が自分の端末で打つ案内を出す。キーを持つ前景のコマンドで `--run` を打つと、上の順で公開する。承認の行が無いか、公開先か Redmine から得た部分が承認と違えば、出さずに `--question` の手順を案内する。Redmine から得た部分が無い公開（コードの push など）は照合が要らないので、キーを持たないプロセスでもそのまま出せる。キーを持たないプロセスの止まり方と再開の仕方は、送信待ちの「キーを持たないプロセスが結果を待つとき」と同じである（設計書の同じ節）。

**公開の待ちと、公開の質問・回答は、公開が成功したと分かった後か、要らなくなった時点で消す。** 公開の前に消すと、認証切れや push の拒否で公開が失敗したときに、利用者が承認した入力を `--run` で再開できなくなるためである。

| 起きたこと | 消すもの | 消すコマンド |
| --- | --- | --- |
| `--run` が「公開済み」を足した（更新と編集では「上書きの確認」も足した）。記録済みの結果を返したときと、前の結果を復旧したときも含む | その待ち・質問・回答 | `publish --run` |
| `--request` が見送りの回答を照らした | その待ち・質問・回答（見送りの行は残す） | `publish --request` |
| 置き換えの鍵が同じ新しい公開の待ちを書いた | 古い待ちと、その質問・回答 | 新しい待ちを書いた hook か NDF の処理（`hold_publish`） |
| 更新か編集の待ちで、GitHub の今の本文が待ちの前の本文と違うと分かった（復旧が済んでいない待ちでないときだけ） | その待ち・質問・回答 | `publish --run`・`publish --question`。待ちごとのロックの中で確かめてから消す |
| 承認の行を足した | 質問と回答（待ちは `--run` か打ち直しの公開が成功するまで残す） | `publish --request` |
| NDF 自身の push か GitHub の書き込みが照合を通り、成功を返した | 公開の前に `superseded_ids` で確定した識別子の待ちと、その質問・回答だけ | その処理が、公開の前に `superseded_ids(main, op)` で識別子を確定し、`--dry-run` を付けない push か書き込みが成功を返した後に、その識別子で `publish.drop_superseded` を呼ぶ。公開の間に別の端末が同じ鍵で書いた新しい待ちは、識別子が違うので消えない |
| 作業の後片付け | 作業のブランチが、終えた作業のブランチと同じ待ちと、その質問・回答。復旧が済んでいない待ちは残す | 後片付け（`domains/records/cleanup_stage.py` の `cleanup_tickets`） |


**シェルツールで打ち直した公開の後に残る待ち。** AI がシェルツールで打った公開が照合を通っても、`tickets-publish` の hook は待ちを消さない。消さないのは、次の 3 つを hook の入力だけでは満たせないためである。

- 試行を除くこと: `git push --dry-run` も、終了コード 0 で正常に終わる。成功の情報だけでは、実際に公開したかを区別できない
- 反映を確かめること: push では送り先の SHA を `git ls-remote` で読み、PR やコメントでは GitHub を読み直す必要がある。消す待ちがあるたびに、git の起動か GitHub の読み取りが増える
- 呼び出しを結び付けること: `contracts/hooks/runtimes.json` では、Codex の `PostToolUse` に `tool_use_id` が無い（`turn_id` だけで、同じターンの複数の呼び出しを分けられない）。`PreToolUse` で決めた消す候補を、どの `PostToolUse` に結び付けるかを決められない

残った待ちは、次のとおり害が無く、作業の後片付け（`cleanup_tickets`）で消える。

| 公開の種類 | 残った待ちを `--run` で打ったとき |
| --- | --- |
| `push` | 送り先が同じ SHA なら変化は無い。送り先が先へ進んでいれば早送りでないので git が断る（強制は `--run` で行わない） |
| `pr`（新規） | 同じ head と base の開いた PR が既にあるので、GitHub が作成を断る |
| `pr`（更新）・`comment`（編集） | GitHub の今の本文のハッシュが承認の行の値と違うので上書きしない |
| `comment`（新規） | 待ちが残っている間は hook が直接の投稿を止めるので、シェルツールで打ち直した投稿は無い（上の「新規のコメントは、待ちが残っている間は `--run` だけが投稿する」） |

- `publish_check`
  - 副作用: `publish.jsonl` の読み取り
- `publish_request`
  - 副作用: `publish.jsonl` への承認の行か見送りの行の追記（`publish.lock` の中）、使った質問と回答の削除、見送りでは待ちの削除
- `publish_run`
  - 事前条件: push の組がすべて、コミットの SHA を送り元に持ち、完全な名前の送り先を持ち、`+` で始まらない（強制 push と ref の削除は行わない）
  - 事後条件: `--repost` を付けずに同じ待ちの識別子で何度打っても、どの端末から打っても、push・PR・コメントは 1 回だけ出る。結果を確定できない新規のコメントは、`--repost` が無ければ出さない。`--repost` は、利用者が重複しうると承知して選ぶ操作なので、この保証の外にある（前の投稿が後から反映されれば 2 件になる）
  - 副作用: 待ちごとのロック、git の push か GitHub への書き込み、`publish.jsonl` への公開中・公開済み・上書きの確認の行の追記（`publish.lock` の中）、公開を終えた待ちと質問・回答の削除（記録した結果を返すときと、前の結果を復旧したときも消す）
- `hold_publish`
  - 副作用: `publish-pending/` への書き込み、置き換えの鍵が同じ古い待ちと質問・回答の削除

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `closing_commits`・`ticket_ref_hits` | 当たりがある | `#<番号>` だけの参照 | 正規表現 | 止める（今の closing keywords と同じ） | 当たった語とコミット | 直して打ち直す |
| `publish_check` | 変わった部分がある・承認が無い・公開先が違う | C5 の承認の前か後に部分が変わった、承認と別のリポジトリへ出そうとした、push 先の 1 つだけを承認した | ハッシュの比較 | `hold=True` で止め、呼び出し側が公開の待ちを書く | 公開先・変わった部分と `ndf tickets publish --question <待ちの識別子>` | 承認の後に打ち直す |
| `publish_check` | 署名を確かめられない | キーを持たないプロセスの、Redmine から得た部分がある公開 | キーの有無 | `hold=True` で止め、呼び出し側が公開の待ちを書く | `ndf tickets publish --run <待ちの識別子>` をキーを持つ会話で打つ案内 | 前景のコマンドが公開する |
| `publish_check` | 履歴を書き換える push | `PushPlan` が強制か削除の指定を持ち、Redmine から得た部分がある | `push_plan` の正規化 | `hold=False` で止める（呼び出し側は待ちを作らず、承認の行も照らさない） | 書き換える送り先のリポジトリと ref、強制か削除か、Redmine から得た部分（秘密の形の検査の後）と、利用者が自分の端末で元の push を打つ案内 | 利用者が端末で打つ |
| `publish_run` | 承認が無い・違う | 署名つきの承認の行に待ちの識別子がある待ちで、待ちのハッシュがその最後の行と違う（承認の後に本文を書き換えた。`held` を書き換えても、照らし方は変わらない）。識別子を持つ承認の行が無い待ちで、承認のハッシュに一致する行が無いか、最後の行が見送り。どちらの待ちかは `held` ではなく承認の行で決める | 承認の行の照合 | 止める（公開しない） | 理由と `ndf tickets publish --question <待ちの識別子>` | 承認の後に打ち直す |
| `publish_run` | 入力が今と違う | 待ちを書いた後に送るコミットが消えた・PR が閉じた | 公開の直前の確かめ | 止める | 理由と、公開をやり直す案内 | 待ちを消してやり直す |
| `publish_run` | GitHub の本文が変わった | 承認を待つ間に、更新する PR か編集するコメントを誰かが編集した | 更新と編集の直前に読んだ本文のハッシュと、署名つきの承認の行にある前の本文のハッシュの比較（待ちのファイルの値は使わない） | 止める（上書きしない。「公開中」の行は足さない）。復旧が済んでいない待ちでなければ、古い待ちと質問・回答を `--run` が消す。復旧が済んでいない待ちなら消さずに復旧を案内する | 待ちの題と本文の全文、今の本文との差分、今の本文に合わせた編集を打ち直す案内。秘密の形に当たれば項目の名前だけ | 打ち直した編集が新しい待ちになり、新しい質問で承認を取る |
| `publish_run` | ロックを取れない | 同じ待ちの `--run` がほかの端末で進んでいる | 待ちごとのロック | 止める（公開しない） | ほかの `--run` が進めていること | 終わった後に打てば、記録した結果を返す |
| `publish_run` | 結果を確定できない | 前の `--run` が新規のコメントの公開中で止まり、目印のコメントが見つからない | 公開中の行と確かめの読み取り | 止める（投稿し直さない） | 理由と、前の投稿が後から反映されると 2 件になりうること、目印でコメントを探す方法、それを承知のうえで `--repost` を付けて打つ案内 | `--repost` で打ち直せる（重複しうる） |
| `publish_run` | 照らせない公開がある | 同じ head で base・題・本文のどれかが違う開いた PR がある | 打ち直しの確かめ | 止める（結果として記録しない） | 見つかった PR と待ちとの違い | 利用者が直して打ち直す |
| `publish_run` | 送り先の URL を使えない | 求め直した URL が認証情報を含む・git が読み替える・リポジトリ名が保存した名前と違う | `git_remote.push_url` と同じ検査 | 止める（公開しない） | 理由と、認証情報の無い URL を `git remote set-url --push` で設定する案内 | 直して打ち直す |
| `publish_run` | 書き換えの形の組がある | 待ちの組に、コミットでない送り元・空の送り元（削除）・`+` で始まる組・完全な名前でない送り先がある（待ちのファイルを書き換えた） | push の直前の入力の形の検査 | 断る（push しない） | 理由と、公開をやり直す案内 | 待ちを消してやり直す |
| `publish_run` | 既に出ているかを確かめられない | 前の `--run` が公開中で止まり、確かめの読み取りが失敗した | 公開中の行と確かめの読み取り | 止める（出さない） | 理由 | 打ち直せる |
| `publish_run` | 上書きの確認ができない | 更新か編集の書き込みの後に、編集の履歴の読み取りが失敗した | 手順 7 の読み取り | 止める（「公開済み」の行は残し、「上書きの確認」の行は足さず、待ちを残す） | 書き込みは済んだことと、上書きの確認が残っていること、打ち直しの案内 | 打ち直すと、公開を繰り返さずに確認だけを行う |
| `publish_run` | 前の入力の結果が分からない | 待ちのハッシュが違う「公開中」の行だけが残る新規のコメント | 手順 4 の目印の探索 | 止める（投稿しない） | 目印のコメントがあればその URL、無ければ「結果を確定できない」と同じ案内 | 利用者が確かめて `--repost` か、待ちを消してやり直す |
| `publish_question` | `SecretInContent(field)` | 組み立てた質問の文（差分から抜き出した部分・待ちから読み直した値）に秘密の形がある | `reject_secrets` | 質問を返さず、端末にも表示せずに止める | 項目の名前だけ（値は出さない）と、秘密を除いて公開をやり直す案内 | 待ちを消してやり直す |
| `hold_publish` | 待ちを作らない | push の URL が認証情報を含む・読み替えられる | `git_remote.push_url` と同じ検査 | 待ちを書かずに止める | 理由と、URL を直す案内 | 直して打ち直す |
| `publish_request` | `ApprovalRefused(reason)` | 回答が無い・見送り・署名の誤り・待ちのハッシュの不一致（質問の後に待ちの公開先か入力が変わった） | 照合 | 止める | 理由と、問い直す案内 | 承認の行は足さない（見送りでは見送りの行を足す） |
| `tickets_publish.check` | 公開先を求められない | リモートの URL が GitHub でない・`gh` の既定のリポジトリが無い | `git remote get-url`・`gh repo view` | 止める（公開先の分からない公開を通さない） | 理由と、`--repo` かリモートを指定する案内 | 指定して打ち直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `ticket_ref_hits` | `worker.closing_words`・`tracker.bare_refs` | `grep -rn CLOSING src/ndf` | 使う |
| `publish_question`・`publish_request` | `domains/tickets/approval.py` の `write_question`・`verified_answer`・`sign` | この詳細設計 | 使う。種類 `publish` の質問として同じ回答の記録を通す |
| `publish_check` | 無し | `grep -rn "redline:C5" src/ndf` | 新設 |
| `Git.rewrite_rules` | `adapters/git.py` の `Git.rewrites_again` | `grep -n rewrites_again src/ndf/adapters/git.py` | 読む処理を分けて使う |
| `tickets_publish.check` | `contracts/hooks/guards.json` の既存の guard（`heredoc` など、シェルツールのコマンドを読むもの） | `grep -n module contracts/hooks/guards.json` | hook の登録の形とコマンドの読み方を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `ticket_ref_hits` | `redmine#123` だけなら空 | 本文とコミットが正しく題だけに `#123` | 題の `#123` で止まる |
| `publish_check` | 承認した公開先と文面のままなら `None` | 承認の後に「チケットの要約」の節を変えると止まる。差分の無い新しいブランチの push でも、要約を含むブランチ名で止まる | 承認の前の push で止まる。リポジトリ A 向けの承認で、リポジトリ B のリモートへの push が止まる。push URL を 2 つ持つリモートで 1 つ目だけの承認では止まる。キーが無いと、承認の行があっても `--run` を返す |
| `publish_request` | 公開の待ちから作った質問への回答で、待ちのハッシュを含む承認の行を足し、打ち直した push が通る。質問のリクエストを消した後も、`--run` が承認の行だけで照らせる | 公開先と Redmine から得た部分に加えて、未投稿の PR の題と本文、コメントの本文の全文が質問に出る | 回答の後に push 先のリモートを変えると承認にならない。質問の後に待ちの本文を書き換えると、作り直した文のハッシュが回答と違うので承認にならない |
| `publish_run` | 承認のある待ちを、保存した SHA と ref のとおりに `--no-follow-tags --recurse-submodules=no` で push し、公開済みの行に SHA を残してから待ちを消す。キーを持たないプロセスが止めた待ちは、承認のハッシュが一致すれば、Redmine 由来でない本文を変えていても出す | 公開中で止めた後の打ち直しで、目印と本文が同じコメントを見つけて 2 回目を投稿しない。目印が見つからなければ `--repost` が無い限り投稿しない。push 済みの ref は送り直さない。同じ待ちの `--run` を 2 つ同時に打っても、コメントは 1 件だけ出る。`push.followTags` が真でもタグを送らない | 承認の無い待ち、質問で承認を取った後に本文を書き換えた待ち、見送りの行が最後の待ち、認証情報を含む URL・読み替えられる URL・強制 push の待ちでは公開しない。承認を待つ間に GitHub で編集された PR とコメントを上書きしない。base の違う PR、目印はあるが本文の違うコメントを結果として記録しない |
| `hold_publish` | 公開先と入力と作業のブランチを保存し、URL とトークンを保存しない。Redmine から得た部分を含む強制 push と削除では待ちを作らない | 置き換えの鍵が同じ新しい待ちで古い待ちと質問が消える。別のブランチの新規の PR、同じ PR への別の新規のコメントの待ちは消えない | 認証情報を含む push URL では待ちを作らない |
| `publish_targets` | URL が 2 件のリモートでも、git の起動は 3 回 | 読み替えの設定が無い | 2 件目の URL だけが読み替えられても止まる |
| `drop_superseded`（NDF 自身の公開） | 公開の前に確定した識別子の待ちだけが、成功の後に消える | 公開の間に同じ鍵で書いた新しい待ちは残る | 公開が失敗すれば、どの待ちも消えない |
| `tickets_publish.check`（シェルツールの公開の後） | 照合を通った `git push` の後も、同じ鍵の待ちは残る（`PostToolUse` に登録しない） | `git push --dry-run` の後も待ちは残る | — |
| `publish_check`（同じ公開先） | 承認した ref へコードだけを足す 2 回目の push は問い直さない | — | — |
| `publish_request`（見送り） | — | — | 見送りで待ち・質問・回答が消え、承認の行は足されず、見送りの行が足される。その後、キーを持つ会話で同じ公開を打ち直しても、前の承認では通らない |
| `tickets_publish.check` | `redmine#<番号>` だけの PR の本文は通す | `github` のリポジトリでは何もしない | Redmine の URL を含む `gh pr comment` を承認の前に止める |

## ブランチの判定と作業場所の用意（`progress/model.py`・`units_guard.py`・`domains/worktree/`・`domains/release/process_pulls.py`）

満たす決定: 決定 15、受け入れ条件 19・20

分け方の理由: 決定 15 のとおり、作業の全体のブランチの名前は `<branch_prefix><番号>-<要約>` にし、`sprint/` と同じに扱う。判定は `core/tracker.is_work_branch` だけが行う（「Issue の管理先」の分け方の理由）。`process_pulls` だけは PR を開いてからの版の設定も照らすので、今の `classify_with_history` を広げる。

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
| `ticket_branch` | `feature/123-add-x` を作る | 既にある `sprint/…` と `feature/foo` は作れる | 新しい `sprint/x` と `feature/foo` で止まる |
| `classify_with_history` | 旧接頭辞の PR を工程の PR と判定する | 今の接頭辞だけ変えた PR | 読めない版があれば `UNDECIDED` |
| `merged_decide`・`cleanup`・`units_guard` | `feature/123-x` を `sprint/` と同じに保護する | 履歴だけにある接頭辞 | — |

## 計画のレーンへの知らせ（`progress/plan/__init__.py`・`progress/plan/cli.py`）

満たす決定: 決定 3・7、受け入れ条件 15

分け方の理由: 設計書の「キーを持たないプロセスが結果を待つとき」のとおり、レーンの工程ごとに種類 `tickets_pending` のリクエストを 1 つ開く。回答は NDF のコマンド（`settle_plan_requests`）が記録する。レーンは、並列開発の計画で 1 つの作業を受け持つ別の会話である。計画のリクエストは、レーンが計画を進める側（オーガナイザー）へ判断や作業を頼む記録である。`answerable_request` を広げるのは、オーガナイザーがリクエストに付ける回答の値として、今は `returned` しか許さないためである。

**待つ書き込みの正本は、リクエストが持つ識別子の一覧である。** 工程のコマンドは、結果を待つ書き込みをすべて `enqueue` で積んだ後に、返った識別子のすべて（新しく積んだものも、既にあって返されたものも）を中身に持つリクエストを開く。リクエストのキーは工程から決まるので、積んだ後・開く前に止まった工程を打ち直すと、`enqueue` は同じ識別子を返し、同じキーのリクエストを開き直す（既にあれば開かない）。`settle_plan_requests` は、送信待ちの行からリクエストを逆に引かず、開いている `tickets_pending` のリクエストを読み、その一覧の識別子ごとの最新の状態で回答を決める。そのため、別の工程が先に積んだ同じ書き込みを待つ 2 つ目のリクエストにも、同じ送信の結果で回答が付く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `answerable_request` | `progress/plan/__init__.py` | 変更 | 変えない（受ける `answer` の値に `sent`・`not_sent` を足す） | 種類 `tickets_pending` のリクエストに限り `sent`・`not_sent` を許し、一覧の状態がその値に合うかを確かめる |

`answerable_request` がリクエストの中身の一覧と送信待ちの状態を照らすには、`domains/tickets` を読む必要がある。しかし、`progress/plan` から `domains/tickets` を読むと循環する。そこで一覧の状態は `settle_plan_requests` が回答に添える。`answerable_request` は、添えた 1 件ずつの結果が値に合うか（すべて `sent` なら `sent`、見送りか取り下げがあれば `not_sent`）だけを確かめる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `answerable_request` | 回答を断る | ほかの種類に `sent`、1 件ずつの結果と値が合わない、保留・失敗を含む | 値と種類の照合 | 呼び出し元へ返す（今の断り方） | 理由 | 送信待ちが決まった後に補われる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `answerable_request` | `tickets_pending` に `sent`・`not_sent` を受ける | ほかの種類は今のとおり `returned` だけ | 保留を含む一覧の `sent` を断る。`human` で記録しない |
| `settle_plan_requests` と工程の打ち直し | 同じ書き込みを待つ 2 つのリクエストの両方に回答する | 積んだ後・開く前に止めた工程を打ち直すと、リクエストが 1 つ開き、行は増えない | — |

## 設定と表・手順書

満たす決定: 決定 6・8・15、受け入れ条件 3・18

この構成要素は関数を持たない。足す行と項目は次のとおりで、どれも設計書の「入出力のコントラクト」が中身を持つ。

| ファイル | 足すもの |
| --- | --- |
| `contracts/schemas/ndf-settings/project.schema.json`・`skills/development-workflow/schemas/project.schema.json` | `issues.redmine`（`url`・`project`・`statuses`・`approval`・`branch_prefix`） |
| `contracts/domains/env.json` | `REDMINE_API_KEY`（`secret: true`） |
| `contracts/domains/entrypoints.json`・`docs/contracts/commands.md` | `ndf tickets` のサブコマンド |
| `contracts/domains/ndf-files.json` | `tickets-root` |
| `contracts/hooks/guards.json` | `tickets-config`（`PreToolUse`・`PostToolUse`、すべてのツール。止めるのは取り消しの行を書けないときだけ）、`tickets-publish`（`PreToolUse` だけ、シェルツール。待ちは消さない） |
| `contracts/schemas/io/tickets.args.schema.json`・`tickets.result.schema.json` | 引数と結果の形、`add` の内容の形 |
| `contracts/schemas/io/progress.args.schema.json`・`worktree.args.schema.json`・`lanes.args.schema.json` | チケットを指す書き方・`--ticket`・`--summary`・`tickets_pending` |
| `contracts/limits/redmine.request.json` | 時間の上限・コピーの期限・探索のページの上限 |
| `contracts/data/ndf-common-principles.md` | C8 の承認の取り方の 1 文（決定 6） |
| `skills/development-workflow/references/redmine.md` と各 Skill | `redmine` の手順の参照 1 本と、各 Skill からの 1 行 |

### 単体テストの観点

| 対象 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| スキーマ | 設計書の例の設定が通る | `approval` の欠け | 必須の項目の欠けで落ちる |
| `guards.json` | `tickets-config` が全ツールに、`tickets-publish` がシェルツールに掛かる | — | — |
| 承認ゲート | 定義が 2 つのまま（受け入れ条件 18） | — | — |
