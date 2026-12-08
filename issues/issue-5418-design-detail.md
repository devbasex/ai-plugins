# development-workflow: Redmine のチケットを、GitHub の Issue と同じ運用で読み書きできるの詳細設計（#5418）

- 元の設計書: [issue-5418-design.md](./issue-5418-design.md)
- 決定の中身: [issue-5418-design-decisions.md](./issue-5418-design-decisions.md)
- 受け入れ条件: [issue-5418-requirements.md](./issue-5418-requirements.md)

この詳細設計は、設計書の構成要素をファイルと関数の粒度へ下ろす。新設する関数は 2 つ以上あり、既存の関数のシグネチャも変える（`request_json` の任意の指定・`worktree create`・`answerable_request` の受ける値）。そのため、設計書に畳まずに別ファイルにした。以下の「新設」「変更」は、この設計で作る関数・変える関数を指す。

## モジュールマップ

触るファイルだけを示す（`*` は新設）。パスは `plugins/ndf/src/ndf/` からの相対である。

```text
ndf/
├── cli.py                              起動の直後に API キーを取り出す・設定の変更を観測する
├── adapters/
│   ├── http.py                         制御文字を許す JSON の読み取りの指定を足す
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
│   ├── tickets/ *                      __init__.py・outbox.py・approval.py・send.py・cli.py
│   ├── hooks/guards/launch_answer.py   tickets の質問への回答を記録する
│   ├── hooks/guards/tickets_config.py * ツールの呼び出しのたびに設定の変更を観測する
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

`domains/crossreview/` と `domains/backlog/` は `core/tracker.py` と `domains/tickets/outbox.py`（積む操作）だけを読む。`adapters/redmine.py` は直接読まない（設計書の「構成要素」の図）。`domains/tickets/` から `progress/plan/` へは、`tickets_pending` の回答を記録する 1 本の呼び出しだけがある。`progress/plan/` は `domains/tickets/` を読まないので循環しない。`core/tracker.py` は HTTP も状態ディレクトリも読まない。

分け方の理由: 決定 2（管理先の部品にインターフェースを集め、Redmine の呼び出しは既存の HTTP の層に作る）・決定 3（書き込みは送信待ちに積み、1 つの処理だけが送る）。

`domains/tickets/` は 4 つに分けた。ロックを取って行を足す処理（`outbox.py`）、署名と照合（`approval.py`）、HTTP を出す処理（`send.py`）を別のテストで縛るためである。HTTP を出す関数は `send.py` の中だけに置く。そうすると、不変条件 I1 を「`adapters/redmine.py` の書き込みの関数を呼ぶのは `send.py` だけ」という import の検査で確かめられる。

`launch_answer.py` は `AskUserQuestion` だけに掛かる hook である。そのため、設定の変更の観測の hook は、すべてのツールに掛かる別の hook（`tickets_config.py`）に分けた。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `core/tracker.py` | 新設 | 管理先の種類と Redmine の設定を読み、参照の書き方・作業の全体のブランチを判定する | `adapters/git`・表 `progress.json` | モジュール | `RedmineConfig`・`ConfigError`・`RefError`・`Ticket`・`Note`（新設）、`kind_of`・`redmine_config`・`config_raw`・`endpoint_of`・`parse_ref`・`ticket_url`・`github_ref`・`bare_refs`・`is_work_branch`・`prefix_history`・`work_branch_name`（新設） |
| `adapters/redmine.py` | 新設 | REST API を呼び、応答を NDF の語へ変換し、失敗を原因の分かる理由にする | `adapters/http.py` | `Client`・`RedmineError`・`Reply` | `take_key`・`held_key`・`Client.ticket`・`Client.tickets`・`Client.search`・`Client.project_id`・`Client.current_user`・`Client.create`・`Client.update`・`to_ticket`（新設） |
| `adapters/http.py` | 変更 | 制御文字を含む JSON を読めるようにする | — | `RequestOptions` | `RequestOptions.strict_json`（新設の項目）、`request_json`（変更） |
| `domains/tickets/__init__.py` | 新設 | 状態ディレクトリと設定をまとめた文脈を作る | `core/tracker.py`・`outbox.py` | `TicketsContext` | `context_of`（新設） |
| `domains/tickets/outbox.py` | 新設 | 送信待ち・内容・コピーを保存し、識別子・世代・状態を決める | `core/tracker.py`・`core/issue_body.py`・`adapters/launch_records.py` | `Store`・`Row`・`Entry` | `Store.open`・`base_of`・`enqueue`・`latest`・`append_state`・`current_record`・`pending_rows`・`edit`・`read_copy`・`write_copy`・`drop_copies`・`prune`・`record_queue`（新設） |
| `domains/tickets/approval.py` | 新設 | 接続の承認・質問・回答の署名と照合・端末の確認・設定で許可の範囲を扱う | `outbox.py`・`adapters/launch_records.py` | `ApprovalLine`・`Question` | `SCOPE`・`SCOPE_VERSION`・`config_digest`・`sign`・`current_approval`・`unsigned_approval`・`revoke`・`observe`・`connect_terminal`・`connect_question`・`connect_request`・`write_question`・`write_question_text`・`verified_answer`・`confirm_terminal`・`in_scope`（新設） |
| `domains/tickets/send.py` | 新設 | 承認を確かめた書き込みだけを送り、読み直して状態を足す唯一の処理 | `outbox.py`・`approval.py`・`adapters/redmine.py`・`progress/plan` | `SyncResult`・`Prepared` | `sync`・`send_inner`・`send_one`・`prepare`・`precondition`・`verify`・`resolve_unknown`・`settle_plan_requests`（新設） |
| `domains/tickets/cli.py` | 新設 | `ndf tickets` のサブコマンドを受ける | `domains/tickets/*` | モジュール | `main`・`_connect`・`_revoke`・`_show`・`_search`・`_add`・`_pending`・`_edit`・`_sync`（新設） |
| `core/issue_body.py` | 変更 | Redmine では最新の記録の注記を読み、新しい記録の注記を送信待ちに積む | `domains/tickets/outbox.py` は呼び出し側が渡す | `RedmineBodies`・`RecordQueue` | `RedmineBodies.read`・`RedmineBodies.write`・`encode_block`・`decode_block`・`latest_block`・`id_line`・`body_store`（新設） |
| `adapters/launch_records.py` | 変更 | 起動の承認と tickets の承認が同じ記録の仕組みを使う | — | モジュール | `answer_row`（新設）、`write_row`（変えない） |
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
| `core/issue_docs.py`・`core/requirements_decide.py`・`core/run_trailer_decide.py`・`core/worker.py` | 変更 | `redmine#<番号>` を書いて読み、`#<番号>` だけの参照を止める | `core/tracker.py` | モジュール | `origin_issues`・`closing_commits`（変更）、`ticket_ref_hits`・`publish_check`（新設） |
| `domains/loop/acceptance.py`・`acceptance_release.py`・`domains/records/cli.py`・`close_release.py`・`cleanup_stage.py`・`domains/release/acceptance_prune.py`・`acceptance_record.py`・`record_read.py`・`domains/materials/cli.py` | 変更 | 判定の規則は変えず、入力の読み取りと書き込みを管理先の部品に替える | `core/tracker.py`・`domains/tickets/` | モジュール | `cleanup_stage.cleanup_tickets`（新設）、ほかは名前だけ |
| `domains/crossreview/leftover.py`・`cli.py`・`cli_report.py` | 変更 | 起票先のインターフェースの Redmine の実装を使う | `core/tracker.py`・`domains/tickets/outbox.py` | `RedmineFiling` | `RedmineFiling.search`・`recent`・`issues`・`create`（新設）、`primary_of`（変更） |
| `domains/backlog/issues_redmine.py` | 新設 | 棚卸しの読み書きを Redmine の語で行う | `domains/tickets/` | モジュール | `open_issues`・`closed_since`・`versions`・`issue`・`set_version`・`create_issue`・`parent_of`・`set_parent`・`close_with_comment`・`correction_note`・`UNSUPPORTED`（新設） |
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

分け方の理由: 決定 2 のとおり、GitHub か Redmine かを判定するのはこのモジュールだけにする。HTTP と状態ディレクトリを読まない純粋な関数にしたのは、設定と参照の判定を Redmine のサーバー無しで縛るためである。作業の全体のブランチの判定（`is_work_branch`）は、ブランチの判定を使う 5 か所（設計書の「構成要素」のブランチの判定）が同じ答えを返すように、1 つの関数にした。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `kind_of` | `core/tracker.py` | 新設 | `(main: Path) -> str` | `.ndf/project.json` の `issues.primary` を `"redmine"`・`"github"`・そのほかの値のまま返す。未設定と読めないファイルは `"github"` とみなさず今の `primary_of` と同じ値を返す |
| `redmine_config` | `core/tracker.py` | 新設 | `(main: Path) -> RedmineConfig` | `issues.redmine` を読み、必須の項目・`url` の形・`branch_prefix` の形を確かめて返す |
| `config_raw` | `core/tracker.py` | 新設 | `(main: Path) -> Mapping[str, Any]` | 接続の承認のハッシュに使う `issues.redmine` の全体を 1 回だけ読んで返す |
| `endpoint_of` | `core/tracker.py` | 新設 | `(url: str) -> str` | 接続先（`url` の SHA-256 の先頭 16 文字）を返す |
| `parse_ref` | `core/tracker.py` | 新設 | `(text: str, cfg: RedmineConfig) -> int` | `redmine#123`・`<url>/issues/123`・`#123`・`123` をチケット番号にする |
| `ticket_url` | `core/tracker.py` | 新設 | `(cfg: RedmineConfig, number: int) -> str` | チケットの URL を返す |
| `github_ref` | `core/tracker.py` | 新設 | `(number: int) -> str` | GitHub に書く参照 `redmine#<番号>` を返す |
| `bare_refs` | `core/tracker.py` | 新設 | `(text: str, numbers: Collection[int]) -> tuple[str, ...]` | 対象の番号を `#<番号>` だけの形か closing keywords の形で書いた箇所を返す（`redmine#<番号>` は返さない） |
| `prefix_history` | `core/tracker.py` | 新設 | `(main: Path, base: str) -> Optional[frozenset[str]]` | ベースブランチの `.ndf/project.json` の履歴に現れた `issues.redmine.branch_prefix` の値の集合。読めなければ `None` |
| `is_work_branch` | `core/tracker.py` | 新設 | `(branch: str, main: Path, base: str) -> bool` | 作業の全体のブランチか（`sprint/`、今の接頭辞、履歴の接頭辞のどれかで `<接頭辞><数字>-` に当たるか）を返す |
| `work_branch_name` | `core/tracker.py` | 新設 | `(cfg: RedmineConfig, number: int, summary: str) -> str` | `<branch_prefix><番号>-<要約>` を組み立て、要約の形を確かめる |

`kind_of` の返り値は文字列のままにした。`markdown` など今の値を `github` に丸めると、今の分岐（`leftover.primary_of`）と違う振る舞いになるためである（受け入れ条件 24）。工程の各コマンドは `kind_of(main) == "redmine"` だけで分け、ほかの値では今の経路を通す。

- `prefix_history`
  - 事後条件: 同じプロセスで同じ `(main, base)` を 2 回呼んでも `git log` は 1 回だけ打つ（`functools.lru_cache`）
  - 副作用: `git log --format=%H <base> -- .ndf/project.json` と、各コミットの `git show <sha>:.ndf/project.json`
- `is_work_branch`
  - 事後条件: `prefix_history` が `None` のとき、`redmine` のリポジトリで `sprint/` 以外のブランチも `True` を返す（保護を外す側へ倒さない。設計書の「作業の全体のブランチかの判定は、すべての経路で同じ履歴を使う」）
  - 副作用: `prefix_history` を通して git を読む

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
| `is_work_branch` | `kind_of` が `redmine` でない | 今のとおり `branch.startswith(branch_prefix("sprint"))` |
| `is_work_branch` | `redmine`、`sprint/` で始まる | `True`（切り替える前に始めた作業も保護する） |
| `is_work_branch` | `redmine`、今の接頭辞か履歴の接頭辞で `<接頭辞><数字>-` に当たる | `True` |
| `is_work_branch` | `redmine`、履歴を読めない、NDF の接頭辞（`feat/`・`design/`・`release/`）で始まらない | `True` |
| `is_work_branch` | 上のどれにも当たらない | `False` |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `RedmineConfig` | 型（`url`・`project`・`statuses`・`approval`・`branch_prefix`） | `core/tracker.py` | `approval` は無い・読めない値なら `"each"` |
| `Ticket`・`Note` | 型（題・本文・注記・状態の ID・`is_closed`・`closed_on`・プロジェクトの ID・読んだ時刻） | `core/tracker.py` | — |
| NDF の接頭辞 | 表の値 | `contracts/workflow/progress.json` の `branch_prefixes`（今の唯一の保存先を読む） | — |
| 要約の形 | 定数 | `core/tracker.py` の `SUMMARY_FORM` | `[a-z0-9]+(-[a-z0-9]+)*` |

`Ticket` を `core/` に置くのは、`core/issue_body.py` と `domains/` の両方が読む型だからである。今の `adapters/` は `core/` を import しない。そのため、`adapters/redmine.py` の `to_ticket` は `Ticket` でなく NDF の語のキーを持つ `dict` を返す。`Ticket` を組み立てるのは `domains/tickets/outbox.py` の `read_copy` にする（下の「Redmine のアダプター」の分け方の理由）。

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
| `is_work_branch` | 今の接頭辞と `sprint/` で `True` | 履歴だけにある旧接頭辞で `True` | 履歴を読めないとき `True`、`feat/issue-1-x` で `False` |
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
| `Client.search` | `adapters/redmine.py` | 新設 | `(self, words: str) -> list[dict[str, Any]]` | `GET /search.json?issues=1&open_issues=0` で開いた・閉じたチケットを探す |
| `Client.project_id` | `adapters/redmine.py` | 新設 | `(self, identifier: str) -> Optional[int]` | `GET /projects/<識別子>.json` で数値の ID を返す。404 は `None` |
| `Client.current_user` | `adapters/redmine.py` | 新設 | `(self) -> int` | `GET /users/current.json` の利用者の ID を返す |
| `Client.create` | `adapters/redmine.py` | 新設 | `(self, body: bytes, hooks: SendHooks) -> Reply` | 組み立て済みのバイト列で `POST /issues.json` を送る |
| `Client.update` | `adapters/redmine.py` | 新設 | `(self, number: int, body: bytes, hooks: SendHooks) -> Reply` | 組み立て済みのバイト列で `PUT /issues/<番号>.json` を送る |
| `to_ticket` | `adapters/redmine.py` | 新設 | `(raw: Mapping[str, Any]) -> dict[str, Any]` | 応答を NDF の語（`subject`・`description`・`notes`・`status_id`・`is_closed`・`closed_on`・`project_id`）へ変換し、改行を LF にそろえる |
| `request_json` | `adapters/http.py` | 変更 | 変えない（`RequestOptions` に `strict_json: bool = True` を足す） | `strict_json=False` のとき `json.loads(raw, strict=False)` で読む |

`Client.create`・`update` がバイト列を受けるのは、送るリクエストを承認と照らした内容そのものにするためである（設計書の「送信待ちの排他」の手順 2・4）。辞書を受けて中で直列化すると、送る直前にキーの順や空白が変わり、「送信中」の行のハッシュと送ったバイト列が一致しなくなる。そのため `request_json` に生のバイト列を渡す項目も要る。`RequestOptions` に `content: bytes | None = None` を足し、`body` と同時には渡せないようにする（両方あれば `ValueError`）。

- `take_key`
  - 事後条件: `environ` に `REDMINE_API_KEY` が無い。`adapters/run_log.secret_values()` が保持したキーを返す
  - 副作用: 渡された環境（`os.environ`）を書き換える
- `Client.*`
  - 事前条件: `Client.url` は承認した設定の写しから作る（呼び出し側の `send.py` が満たす）
  - 副作用: HTTP（見出し `X-Redmine-API-Key`。転送を追わない）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `take_key` | キーを保持しない | 環境に無い・空文字 | 環境の読み取り | 既定値で続ける（キーを持たないプロセスとして動く） | 無し | キーを入れた会話で起動し直す |
| `Client.*` | `RedmineError("no_key")` | `held_key()` が `None` | リクエストの前 | 呼び出し元へ返す | `REDMINE_API_KEY` と、キーを持つ会話で打つコマンド | 送らない。キーを入れた会話で打ち直す |
| `Client.*` | `RedmineError("auth" / "forbidden" / "not_found", status)` | 401・403・404 | 状態の番号 | 呼び出し元へ返す | HTTP の状態とチケット番号 | 読み取りではそのチケットのコピーを消す（呼び出し側） |
| `Client.create`・`update` | `RedmineError("rejected", 422, errors)` | 入力の拒否 | 状態の番号と `errors` | 呼び出し元へ返す | Redmine が返した `errors` の文 | 内容は送信待ちに残る。`edit --field` で値を足して送り直せる |
| `Client.*` | `RedmineError("timeout" / "connect")` | `request_json` が `(0, None)` を返した | 返り値 | 呼び出し元へ返す。送る処理は、`on_send` が呼ばれたかどうかで扱いを分ける | 時間の上限の秒と、送信待ちの識別子 | 次の `sync` で扱う |
| `Client.*` | `RedmineError("refused", reason)` | `on_start` が理由を返した（`(-1, None)`） | 返り値 | 呼び出し元へ返す | 取り消されたこと | 送っていないことが確か。送信待ちへ戻る |
| `Client.*` | `RedmineError("redirect")` | 3xx | 状態の番号 | 呼び出し元へ返す | 状態と、`url` を確かめる案内 | 転送先へキーを送らない |
| `Client.tickets` | `RedmineError("too_many")` | `max_pages` を超えた | ページの数 | 呼び出し元へ返す | 読んだ範囲 | 起票の探索では保留にする（送る処理） |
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
| `to_ticket` | `domains/backlog/issues_gh.py` の `_issue` | 関数一覧 | 使えない。GitHub の応答の形を読む |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `take_key` | 取り出した後に `os.environ` に無く、`secret_values()` にある | 空文字のキーは保持しない | — |
| `Client.ticket` | 題・本文・注記を変換する | 本文に生の制御文字（`\x01`）を含む応答を読む。CRLF の本文が LF になる | 401・403・404・3xx・無応答で別々の理由 |
| `Client.tickets` | 250 件を 3 ページで読む | ちょうど 100 件で 1 ページ | `max_pages` を超えて `too_many` |
| `Client.create`・`update` | 渡したバイト列がそのまま送られる | — | 422 で `errors` の文、`on_start` の拒否で `refused`、見出しにキーがあり本文にキーが無い |
| `request_json` | `strict_json=False` で制御文字を読む | 既定（`True`）では今のとおり `(状態, None)` | `body` と `content` の両方で `ValueError` |

テストは `RequestOptions.transport` に `httpx.MockTransport` を渡し、実際のサーバーへ接続しない（受け入れ条件 25）。

## 送信待ちと送る処理（`domains/tickets/`）

満たす決定: 決定 3・4・5・6・7・10・11・12、受け入れ条件 4・11・12・13・14・15・16・17・18、不変条件 I1・I3・I4・I6

分け方の理由: 決定 3 のとおり、Redmine へ書き込む関数（`Client.create`・`update`）を呼ぶのは `send.py` だけにする。`outbox.py` は状態ディレクトリへの読み書きとロックだけを持ち、HTTP を出さない。`approval.py` は署名と照合だけを持ち、送信待ちの状態を変えない。こう分けると、送信待ちの規則（世代・置き換え・`edit`）をサーバー無しで、承認の規則をファイルだけで、送る順序を差し替えたクライアントで、それぞれ別に縛れる。

### 関数の仕様（`outbox.py`）

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Store.open` | `domains/tickets/outbox.py` | 新設 | `(owner: str, repo: str) -> Store` | `tickets/<所有者>/<リポジトリ>/` を `0700` で作り、所有者だけのディレクトリかを確かめて返す |
| `base_of` | `domains/tickets/outbox.py` | 新設 | `(repo: str, endpoint: str, target: str, op: str, origin: str) -> str` | 識別子の基の値（並べた値の SHA-256 の先頭 16 文字）を返す |
| `enqueue` | `domains/tickets/outbox.py` | 新設 | `(store: Store, entry: Entry, content: Mapping[str, Any]) -> Row` | `outbox.lock` の中で、設計書の「データ構造」の積む表に従って新しい世代を積むか既にある 1 件を返す |
| `latest` | `domains/tickets/outbox.py` | 新設 | `(store: Store) -> dict[str, Row]` | 識別子ごとの最後の行を返す |
| `append_state` | `domains/tickets/outbox.py` | 新設 | `(store: Store, ident: str, state: str, **fields: Any) -> Row` | `outbox.lock` の中で状態の行を 1 行足す |
| `current_record` | `domains/tickets/outbox.py` | 新設 | `(store: Store, target: int, copy: Optional[Ticket]) -> Optional[str]` | 宛先の記録の注記の今の内容（未反映の最大の世代か、コピーの最新の記録の注記）を返す |
| `pending_rows` | `domains/tickets/outbox.py` | 新設 | `(store: Store) -> list[Row]` | 反映済み・置き換え済み・取り下げを除いた行を返す |
| `edit` | `domains/tickets/outbox.py` | 新設 | `(store: Store, ident: str, action: EditAction) -> Row` | `--field`・`--duplicate-of`・`--new`・`--retry`・`--drop` を、状態ごとの可否を確かめて行にする |
| `read_copy` | `domains/tickets/outbox.py` | 新設 | `(store: Store, endpoint: str, number: int, keyless: bool) -> Ticket` | コピーを読み、キーを持たないプロセスでは承認の行の番号と 24 時間の期限を確かめる |
| `write_copy` | `domains/tickets/outbox.py` | 新設 | `(store: Store, endpoint: str, number: int, raw: Mapping[str, Any], approval_line: int) -> bool` | `outbox.lock` の中で最後の承認の行が `approval_line` と同じときだけコピーを置き換える |
| `drop_copies` | `domains/tickets/outbox.py` | 新設 | `(store: Store, number: Optional[int] = None) -> None` | 1 件かすべてのコピーを消す |
| `prune` | `domains/tickets/outbox.py` | 新設 | `(store: Store, numbers: Collection[int]) -> None` | 後片付けの時点で、役目を終えた内容・質問・回答・コピーを消す |
| `record_queue` | `domains/tickets/outbox.py` | 新設 | `(main: Path) -> RecordQueue` | `current_record` と記録の注記の `enqueue` を `core/issue_body.RecordQueue` の形で包む |

`enqueue` を 1 つの関数にしたのは、「今の内容を読み、重ね、古い行を置き換え済みにし、追記する」までを 1 回のロックの中で行うためである（設計書の「送信待ちの排他」）。呼び出し側が `latest` と `append_state` を組み合わせると、その間にほかの処理の追記が入る。

- `enqueue`
  - 事前条件: `entry.origin` は操作ごとの由来の鍵（設計書の「データ構造」の表）。範囲外の起票では `add create --key` の値
  - 事後条件: 同じ `entry` と同じ内容で何度呼んでも、送信待ちの行は増えない。記録の注記で新しい世代を積んだとき、同じ宛先の未反映の古い世代（送信中を除く）はすべて「置き換え済み」
  - 副作用: `outbox.jsonl` への追記、`contents/<識別子>.json` の作成（`0600`）
- `write_copy`
  - 事後条件: 返り値が `False` のときファイルは変わらない
  - 副作用: `copies/<接続先>/<番号>.json` の置き換え（一時ファイルから `os.replace`）
- `prune`
  - 副作用: `contents/`・`questions/`・`answers/`・`copies/` のファイルの削除。`outbox.jsonl` は消さない

### 関数の仕様（`approval.py`）

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `config_digest` | `domains/tickets/approval.py` | 新設 | `(raw: Mapping[str, Any]) -> str` | `issues.redmine` の全体と `SCOPE_VERSION` を合わせた値のハッシュを返す |
| `sign` | `domains/tickets/approval.py` | 新設 | `(key: str, payload: Mapping[str, Any]) -> str` | 正規化した JSON に対する HMAC-SHA256 を返す |
| `current_approval` | `domains/tickets/approval.py` | 新設 | `(store: Store, digest: str, key: str) -> Optional[ApprovalLine]` | 設計書の「接続の承認」の条件 1〜4 がそろえば最後の承認の行を返す |
| `unsigned_approval` | `domains/tickets/approval.py` | 新設 | `(store: Store, digest: str) -> Optional[ApprovalLine]` | 条件 1〜3 だけを確かめる（キーを持たないプロセスがコピーを読むとき） |
| `revoke` | `domains/tickets/approval.py` | 新設 | `(store: Store, reason: str) -> None` | ロックを待たずに取り消しの行を足し、このリポジトリのコピーをすべて消す |
| `observe` | `domains/tickets/approval.py` | 新設 | `(main: Path) -> None` | 最後の行が承認の行で、その設定のハッシュが今の設定と違えば `revoke` する |
| `connect_terminal` | `domains/tickets/approval.py` | 新設 | `(store: Store, raw: Mapping[str, Any], key: str) -> ApprovalLine` | 端末の確認で接続の承認を取り、承認の行を足す |
| `connect_question` | `domains/tickets/approval.py` | 新設 | `(store: Store, raw: Mapping[str, Any], session: str) -> Question` | 行の数を入れた質問の文を作り、質問のリクエストを書いて返す |
| `connect_request` | `domains/tickets/approval.py` | 新設 | `(store: Store, rid: str, main: Path, key: str) -> ApprovalLine` | `approvals.lock` の中で設定を 1 回読み、文を作り直して回答と照らし、承認の行を足す |
| `write_question_text` | `domains/tickets/approval.py` | 新設 | `(rows: Sequence[Row], contents: Mapping[str, Mapping[str, Any]], line: ApprovalLine, cfg: RedmineConfig) -> str` | 書き込みの承認の質問の文（宛先の URL・メソッド・項目と値のすべて・識別子・接続の承認の行）を作る |
| `write_question` | `domains/tickets/approval.py` | 新設 | `(store: Store, kind: str, text: str, idents: Sequence[str], session: str, extra: Mapping[str, Any]) -> Question` | 質問のリクエストを書き、同じ種類の古い回答の無い質問を消す |
| `verified_answer` | `domains/tickets/approval.py` | 新設 | `(store: Store, rid: str, text_sha: str, key: str) -> Optional[str]` | 署名の正しい回答の行のうち、質問の文のハッシュが一致するもののラベルを返す |
| `confirm_terminal` | `domains/tickets/approval.py` | 新設 | `(text: str) -> Optional[str]` | 標準入力と標準エラーが tty のときだけ全文を示し、承認者の名前とハッシュの先頭 8 文字を打たせる |
| `in_scope` | `domains/tickets/approval.py` | 新設 | `(op: str, content: Mapping[str, Any], ticket_project: Optional[int], cfg_project: Optional[int]) -> bool` | 設定で許可で質問なしに送れる書き込みかを返す |

`connect_request` が設定を `main` から自分で読むのは、呼び出し側が先に読んだ写しを渡すと、読んだ時点と承認の行を書く時点の間に設定が変わりうるためである（設計書の「接続の承認の質問への回答」の手順 1）。`confirm_terminal` は `domains/settings/launch_config_cli.py` の `_confirm_terminal` と同じ確かめ方である。ただし、起動の設定の `Target` を受ける形なので共通化せず、tty の判定だけを共有する（下の「既存の部品の再利用」）。

- `revoke`・`observe`
  - 事後条件: `approvals.jsonl` の最後の行が取り消しの行で、`copies/` が空
  - 副作用: `approvals.jsonl` への追記（`write_row(..., locked=False)`）、コピーの削除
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
| `settle_plan_requests` | `domains/tickets/send.py` | 新設 | `(store: Store) -> None` | 結果を書き戻す先を持つ行をリクエストごとにまとめ、決まったものに回答を 1 回だけ記録する |

`prepare` は、操作ごとの項目の許可の表から組み立て、表に無い名前で `ValueError` にする。こうして `subject`・`description` を作れない形にするのは、不変条件 I6 をコードの形で守るためである。操作ごとに持つ項目は次のとおりである。

- 記録の注記と注記: `notes` だけ
- 状態: `status_id` と `--field` の項目だけ
- 起票: `project_id`・`subject`・`description`・`parent_issue_id` と `--field` の項目だけ

起票の `subject`・`description` は新しいチケットの値で、既存のチケットの題と本文を送ることにはならない。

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

### 関数の仕様（`cli.py`・`__init__.py`）

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `context_of` | `domains/tickets/__init__.py` | 新設 | `(main: Path) -> TicketsContext` | 設定・接続先・`Store`・キーの有無・キーを持たないプロセスかをまとめる |
| `main` | `domains/tickets/cli.py` | 新設 | `(argv: list[str]) -> int` | `connect`・`revoke`・`show`・`search`・`add`・`pending`・`edit`・`sync` を受け、結果 JSON を出す |

サブコマンドごとの関数（`_connect` など）は、引数を読んで上の関数を呼び、結果 JSON にするだけなので表に載せない。`_pending`・`_edit`・`_sync` は始めに `settle_plan_requests` を呼ぶ（設計書の「送信待ちの状態を書いた後、計画へ回答を書く前に止まっても、次のコマンドが回答を補う」）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `Store.open` | `PermissionError` | ディレクトリかファイルが所有者だけのものでない | `private_to_me` | 止める | 保存先と、所有者と権限を直す案内。終了コード 1 | 読まずに止まる。直して打ち直す |
| `enqueue`・`append_state`・`edit` | `LockTimeout` | `outbox.lock` を `locks.append` の秒まで取れない | `filelock.Timeout` | 止める | 待った秒と保存先。終了コード 1 | 何も足していない。打ち直せる |
| `edit` | `EditRefused(reason)` | 送信中への `--drop`・置き換え済みや結果不明の保留への `--retry`・旧接続先の保留への `--retry`・許可の表に無い `--field` | 状態と許可の表 | 呼び出し元へ返す | 理由。終了コード 2 | 行は変わらない |
| `prune` | 消せない | 権限・既に無い | `OSError` | 既定値で続ける（`FileNotFoundError` は無視、ほかは警告） | 警告に保存先 | 次の後片付けで消す |
| `read_copy` | `CopyUnavailable(number)` | コピーが無い・承認の行の番号が違う・24 時間を過ぎた・承認が無い | ファイルと承認の行 | 呼び出し元へ返す（工程は止まる） | `ndf tickets sync <番号>`。終了コード 1 | キーを持つ会話の `sync` の後に打ち直す |
| `write_copy` | `False` を返す | 読み始めた後に承認が取り消された・し直された | ロックの中の最後の行 | 既定値で続ける（書かない） | 無し | 次の `sync` が読み直す |
| `current_approval` | `None` | 条件 1〜4 のどれかが成り立たない | 最後の行 | 呼び出し元へ返す | `ndf tickets connect`（`cli`） | 承認し直す |
| `current_approval` | 署名が合わない | キーを替えた | HMAC の比較 | `drop_copies` してから `None` | 同上 | 同上 |
| `revoke`・`observe` | 書けない | 権限・ディスク | `write_row` の `OSError` | 止める（取り消せないまま進めない） | 保存先と理由。終了コード 1 | 直して打ち直す |
| `write_question` | 書けない | 権限・ディスク | `OSError` | 止める | 保存先と理由 | 質問を返さない。打ち直せる |
| `connect_request` | `ApprovalRefused(reason)` | 回答が無い・見送り・署名の誤り・文のハッシュの不一致（設定が変わった）・行の数の不一致（取り消しか 2 回目） | 照合 | 止める | 理由と、今の設定で `connect` をやり直す案内。終了コード 1 | 承認の行は足さない |
| `connect_terminal`・`connect_request` | `LockTimeout` | `approvals.lock` を取れない | `filelock.Timeout` | 止める | 待った秒 | 承認を足さない。打ち直せる |
| `confirm_terminal` | `None` | tty でない・名前が空・ハッシュの不一致 | `isatty` と入力 | 呼び出し元へ返す | 端末で打つ案内 | 送らない |
| `sync` | 照合の不一致 | 質問の後に内容・質問のリクエスト・接続の承認が変わった | `verified_answer` | 送らずにもう一度問う | 新しい質問（`gate`） | 行は変わらない |
| `sync` | 1 件で質問に収まらない | 長い本文 | 質問の文の長さ | 質問を返さず止める | 端末で `ndf tickets sync` を打つ案内 | 送信待ちのまま |
| `send_one` | 宛先のロックを取れない | 別の処理が同じ宛先へ送っている | `filelock.Timeout`（待ち 0 秒） | 既定値で続ける（その宛先を飛ばす） | 無し | ロックを持つ側が送る |
| `send_one` | 前提の変化 | `precondition` が理由を返した | 手順 1 | 保留を足す | 変わった前提と `ndf tickets edit <識別子> --retry` | `edit --retry` で戻せる |
| `send_one` | 内容のハッシュの不一致 | 照合した質問の文と、組み立てた内容が違う | 手順 2 | 送らずに送信待ちに残し、もう一度問う | 新しい質問 | 行は変わらない |
| `send_one` | 手順 3 の確かめの不一致 | 状態・世代・接続先・承認の行が変わった | `outbox.lock` の中 | 送らない（接続先の違いは保留） | 接続先が変わったときは積んだ時点の接続先 | 旧接続先の保留は `--drop` だけ |
| `send_one` | `RedmineError("refused")` | `on_start` が取り消しを見た | 手順 4 | 送信待ちへ戻す（新しい世代があれば置き換え済み） | 取り消されたこと | 送っていないことが確か |
| `send_one` | `RedmineError("rejected")` | 422 | 手順 4 | 失敗を足す | `errors` の文 | `edit --field` で値を足して戻せる |
| `send_one` | `RedmineError("auth" / "forbidden" / "not_found")` | 401・403・404 | 手順 4 | 失敗を足し、宛先のコピーを消す | 状態とチケット番号 | `edit --retry` で戻せる |
| `send_one` | 無応答で `on_send` が無い | 接続の失敗 | `on_send` の記録 | 送信待ちへ戻すか失敗 | 時間の上限の秒と識別子 | 送り直せる |
| `send_one` | 無応答で `on_send` がある | 書き始めた後に応答が無い | `on_send` の記録 | 保留（結果不明） | 時間の上限の秒と識別子 | `edit --retry` を受けない。次の `sync` が `resolve_unknown` |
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
| `send_one` | `on_send` の後に応答が無い | 保留（結果不明） |
| `resolve_unknown` | 状態・属性の変更で、読んだ値が送った値と同じ | 反映済み |
| `resolve_unknown` | 状態・属性の変更で、読んだ値が違う | 送信待ち |
| `resolve_unknown` | 起票・注記で `ndf-id` の行が見つかった | 反映済み（起票では見つけたチケットの URL を結果の URL にする） |
| `resolve_unknown` | 起票・注記で見つからない | 保留のまま |
| `in_scope` | `approval` が `setting`、操作が記録の注記・注記、チケットのプロジェクトの ID が設定のプロジェクトの ID と同じ | `True` |
| `in_scope` | `approval` が `setting`、起票、`--field` の項目が無い、親が無いか同じプロジェクト | `True` |
| `in_scope` | 状態・属性の変更、`--field` の項目がある、プロジェクトの ID を解決できない、`each` | `False` |

- 繰り返しの終わる条件: `sync` は、始めに決めた送れる 1 件の一覧を 1 回なめる。宛先のロックを持つ処理は、手放す前に同じ宛先の送れる 1 件をもう一度探し、無くなったら手放す。積み続ける処理があっても、もう一度探すのは手放す前の 1 回だけにする
- 計算量の注意: `latest` は `outbox.jsonl` を毎回先頭から読む。行は監査の記録として消さないので、1 リポジトリで数千行になりうる。1 行は 1 KB 未満なので、10,000 行でも 10 MB 以下で、1 回の読み取りで足りる。行の数が問題になれば、後の課題で索引を足す

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 保存先の場所 | 表の値 | `contracts/domains/ndf-files.json` に `tickets-root`（`state-root` の下の `tickets/`）を足す | — |
| コピーの期限 | 設定値 | `contracts/limits/redmine.request.json` の `copy_ttl_seconds` | 86,400 秒（設計書の 24 時間） |
| 起票の探索のページの上限 | 設定値 | `contracts/limits/redmine.request.json` の `search_pages` | 5 |
| ロックの待ち | 設定値 | 今の `locks.append` の秒を使う | 今の値 |
| `SCOPE`・`SCOPE_VERSION` | 定数 | `domains/tickets/approval.py` | 設計書の「設定で許可の範囲」の 3 行、版 1 |
| `--field` の許可の表 | 定数 | `domains/tickets/outbox.py` の `FIELDS` | 設計書の「`edit --field` で足せる項目」の表 |
| 状態の名前 | 定数 | `domains/tickets/outbox.py` の `States` | 8 つ（設計書の「データ構造」の表） |
| 識別子の長さ | 定数 | `domains/tickets/outbox.py` | SHA-256 の先頭 16 文字 |
| `Proof` | 型（承認の経路・承認者・照らした値・接続の承認の行の番号と署名のハッシュ） | `domains/tickets/send.py` | — |

コピーの期限と探索の上限を `contracts/limits/` に置くのは、今の時間の上限と同じ表で調べられるようにするためである。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 前景のコマンドの積む操作・`edit`・レーンの積む操作 | `outbox.jsonl`・`contents/` | `outbox.lock`（`filelock`、`locks.append` の秒まで待つ） | 識別子が同じなので、打ち直しで行は増えない |
| 端末の `sync` と前景のコマンドの `send_inner` | 同じ宛先の行 | `send-<宛先>.lock`（待たずに飛ばす） | ロックを持つ側が手放す前にもう一度探す |
| `connect` どうし | `approvals.jsonl` | `approvals.lock` | 行の数で 2 回目は承認にならない |
| `revoke`・自動の取り消し と `connect` | `approvals.jsonl` | 取り消しはロックを待たない | 行の数がずれた承認の行は承認にならない |
| hook の回答の追記 | `answers/<識別子>.jsonl` | ロックを取らない（`write_row(..., locked=False)`） | 1 行ずつ署名を確かめるので、書きかけの行はほかの行に響かない |
| `sync` の読み直しと `revoke` | `copies/` | `write_copy` がロックの中で承認の行を確かめる | 失効した承認のコピーを書かない |

`send-<宛先>.lock` を待たずに飛ばすのは、別のチケットへの送信を止めないためと、ロックを持つ側がもう一度探すので飛ばした側が待つ必要が無いためである（設計書の「送信待ちの排他」）。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `send_one` | 識別子・宛先・操作・足した状態・HTTP の状態 | 実行ログ（`INFO`）と結果 JSON | キー・本文と注記の全文（`contents/` だけに置く） |
| `sync`・`pending` | 送信待ちの件数と状態ごとの内訳 | 結果 JSON | キー |
| `send_one` | 「送信中」の行の承認の証跡 | `outbox.jsonl` | 回答の行の署名そのもの（ハッシュだけ） |
| `Client.*` | 失敗の理由 | 結果 JSON の停止理由 | 見出しの値 |

結果 JSON と実行ログは今のとおり `run_log.redact` を通るので、`take_key` が足したキーは伏せ字になる。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Store.open` | `adapters/launch_records.py` の `private_to_me` | 関数一覧 | 使う |
| `enqueue`・`append_state`・`latest` | `launch_records.write_row`・`whole_rows`・`file_lock` | 関数一覧 | 使う（JSON Lines の追記・読み取り・ロック） |
| `enqueue`・`send_one` | DBOS（LIB4） | 設計書の「外部の調査」 | 使えない。送るプロセスを人の承認とキーで限れない |
| `base_of`・`config_digest` | `launch_records.canonical_sha` | 関数一覧 | `config_digest` は使う。`base_of` は先頭 16 文字に切るので `canonical_sha` の値を切って使う |
| `current_record`・`edit`・`pending_rows`・`prune`・`record_queue` | 無し | `grep -rn "outbox\|pending" src/ndf/domains` | 新設 |
| `read_copy`・`write_copy`・`drop_copies` | `core/issue_body.py` の `BodyLocks` | 関数一覧 | 使えない。番号ごとの本文のロックで、承認の行の確かめを持たない |
| `sign`・`verified_answer` | `hmac.compare_digest` | 標準ライブラリ | 使う |
| `current_approval`・`unsigned_approval`・`revoke`・`observe`・`connect_terminal`・`connect_question`・`connect_request`・`write_question_text`・`write_question` | `domains/settings/launch_config_cli.py` の承認の記録 | `grep -n "def " src/ndf/domains/settings/launch_config_cli.py` | 行の追記の部品（`write_row`）は使う。署名と行の数の規則は起動の承認に無いので新設 |
| `confirm_terminal` | `launch_config_cli._confirm_terminal` | 関数一覧 | tty の判定と入力の読み方を使う。`Target` を受ける形なので関数は共通化しない |
| `in_scope` | 無し | — | 新設 |
| `sync`・`send_inner`・`send_one`・`prepare`・`precondition`・`verify`・`resolve_unknown` | `core/issue_body.py` の `rewrite`（読み直しの再試行） | 関数一覧 | 使えない。本文の置き換えの手順で、送信待ちを持たない |
| `settle_plan_requests` | `progress/plan/__init__.py` の `answerable_request` と回答の記録 | `grep -n "def answerable_request" -A20` | 使う（種類 `tickets_pending` を受けるように広げる） |
| `context_of`・`main` | `domains/settings/launch_config_cli.py` の `main` | 関数一覧 | 引数の読み方と結果 JSON の出し方を同じ形にする。関数は新設 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `enqueue` | 世代 1 を積む。同じ内容の打ち直しで行が増えない | 送信中の上に記録の注記を積むと新しい世代が残る。取り下げと同じ内容は積まない。反映済みの後の 2 回目の完了は積む | ロックを持った状態で待ち、待ち切れずに何も足さない |
| `current_record` | 未反映の最大の世代を返す | 古い世代の失敗の行が後から足されても新しい世代を返す | — |
| `edit` | `--retry` で失敗・見送り・取り下げを戻す | 置き換え済みと結果不明の保留を断る | 送信中への `--drop`、許可の表に無い `--field`（`is_private`）で行が変わらない |
| `read_copy` | 承認の行の番号が合うコピーを返す | ちょうど 24 時間で読めない | 取り消しの後・承認し直した後に読めない |
| `write_copy` | 置き換える | — | 読み始めた後に取り消すと書かない |
| `current_approval` | 最後の承認の行を返す | キーを替えた後に `connect` した行は成り立つ | 署名なし・写した行・途中を削った行・取り消しの後で `None` |
| `connect_request` | 回答で承認の行を足す | — | 回答の後に `url` を変える・2 回目・取り消しの後で断る |
| `revoke` | ロックを持った状態でも行を足す | キーが無くても足す | — |
| `verified_answer` | 署名と文のハッシュが合う回答のラベル | 書きかけの行が混ざっても読める | 別の世代の文・写した行で `None` |
| `confirm_terminal` | tty で名前とハッシュを受ける | — | パイプの標準入力で `None` |
| `in_scope` | 記録の注記・注記・起票で `True` | 親が別のプロジェクトで `False` | 解決できないプロジェクトで `False` |
| `prepare` | 操作ごとの項目だけを持つ | 起票の `--field` の項目を足す | 記録の注記・注記・状態の内容に `subject`・`description` があれば `ValueError` |
| `send_one` | 反映済みを足す前にコピーを置き換える | 注記の初回の送信で GET が 0 回 | 取り消しで 2 件目が送信待ちに残り、1 件目は保留。422・不一致で失敗 |
| `resolve_unknown` | `ndf-id` で見つけて反映済み | 閉じた元の起票も見つける | 5 ページで保留。利用者が変わったとき 0 件でも保留 |
| `sync` | 2 件を承認した打ち直しで 2 件目だけを送る | 1 件で収まらない書き込みは質問を返さない | 回答の後に内容を変えると送らない。`revoke` と `connect` の後の古い回答で送らない |
| `settle_plan_requests` | 20 件がすべて反映済みで `sent` を 1 回 | 一部の見送りで `not_sent` | 保留が残る間は回答しない。既に回答があれば何もしない |

## 本文の保存先（`core/issue_body.py`）

満たす決定: 決定 9・10、受け入れ条件 4・5、不変条件 I6

分け方の理由: 決定 9 のとおり、NDF はチケットの本文を書かず、記録は記録の注記で追記する。Redmine の実装は、今の `BodyStore` の `read`・`write` を保ったまま足す。そうすると、進捗記録を書く呼び出し側（`progress/records.py` など）は管理先を判定せずに済む（決定 2）。記録の注記の形（目印・エスケープ）は、このモジュールの関数にまとめる。読む側（`RedmineBodies.read`・`resolve_unknown`）と書く側（`RedmineBodies.write`・注記を積む各コマンド）の両方が使うためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `RedmineBodies.read` | `core/issue_body.py` | 新設 | `(self, number: int) -> str` | 送信待ちの今の内容か、コピーの最新の記録の注記の中身を返す |
| `RedmineBodies.write` | `core/issue_body.py` | 新設 | `(self, number: int, body: str) -> None` | 新しい記録の注記を送信待ちに積む（送らない） |
| `encode_block` | `core/issue_body.py` | 新設 | `(text: str, ident: str) -> str` | 中身をエスケープし、乱数の目印と `ndf-id` の行を付けて `<pre>` で囲む |
| `decode_block` | `core/issue_body.py` | 新設 | `(note: str) -> Optional[tuple[str, Optional[str]]]` | 同じ乱数の開始と終了の目印がそろう注記から、中身と `ndf-id` を取り出す |
| `latest_block` | `core/issue_body.py` | 新設 | `(notes: Sequence[str]) -> Optional[str]` | 注記の並びから最新の記録の注記の中身を返す |
| `id_line` | `core/issue_body.py` | 新設 | `(ident: str) -> str` | 起票と注記の末尾に書く `ndf-id` の行を返す |
| `body_store` | `core/issue_body.py` | 新設 | `(main: Path, queue_of: Callable[[Path], RecordQueue]) -> BodyStore` | `kind_of` が `redmine` なら `RedmineBodies(queue_of(main))`、そのほかは `GitHubBodies` を返す |

今の `core/` は `domains/` を import しない。そのため、`RedmineBodies` は送信待ちを直接読まず、`core/issue_body.py` に置く Protocol `RecordQueue` を受ける。`RecordQueue` は `current(number) -> Optional[str]` と `put(number, text) -> None` の 2 つを持つ。実装は `domains/tickets/outbox.py` の `record_queue(main)` で、`current_record` と `enqueue` を呼ぶ。呼び出し側（`progress/records.py` など）は `body_store(main, outbox.record_queue)` と呼ぶ。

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
| `encode_block`・`decode_block` | 書いて読むと元の中身に戻る | 中身に `</pre>`・`&`・目印と同じ行。CRLF の注記 | 乱数の違う開始と終了の目印で `None` |
| `latest_block` | 最新の記録の注記を返す | 人の注記が後にあっても記録の注記を返す | 記録の注記が無いとき `None` |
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
| `check` | `domains/hooks/guards/tickets_config.py` | 新設 | `(ctx, svc) -> Verdict` | `redmine` のリポジトリで `approval.observe` を呼ぶ。止めない |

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
| `tickets_config.check` | 設定を変えると取り消しの行が足され、戻しても承認は戻らない | `github` のリポジトリでは何もしない | 読めない設定で取り消す |

## API キーの保持（`cli.py`・`adapters/run_log.py`・`domains/relay/`）

満たす決定: 決定 8、受け入れ条件 22、不変条件 I2

分け方の理由: 決定 8 のとおり、`ndf` は起動の直後にキーを環境から取り出すので、子を起動する箇所ごとにキーを外す必要は無い。それでも `session_env.child_env` と `hub.spawn_env` には明示の除外と上書きを足す。利用者のシェルや tmux のグローバル環境から入るキーを止めるためである（設計書の「キーの有無と読み書き」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `main` | `cli.py` | 変更 | 変えない | 引数を読む前に `redmine.take_key(os.environ)` を呼び、`redmine` のリポジトリでは `approval.observe` を呼ぶ |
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
| `main` | `observe` が失敗する | 状態ディレクトリの権限 | `Store.open` | 既定値で続ける（Redmine を使うコマンドが後で止まる） | 無し | — |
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

`progress/command.py`・`records.py`・`invoke.py`・`units_criteria.py` は、モジュールマップに名前だけを置く。`GitHubBodies()` を直に作る箇所を `body_store(main)` に、番号の引数の読み取りを `parse_ref` に置き換えるだけで、シグネチャ・責務・失敗の扱いを変えないためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `issue_text` | `CopyUnavailable` | キーを持たないプロセスでコピーが使えない | `read_copy` | 止める | `ndf tickets sync <番号>` | `sync` の後に打ち直す |
| 結果を待つ書き込みの後 | 送信待ちのまま | 承認が無い・キーが無い | 送信待ちの状態 | 止める（成功と記録しない） | 「Redmine への送信待ち」と識別子とチケットの URL | 送った後に打ち直すと識別子が同じで先へ進む |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `issue_text` | `redmine` でコピーの題と本文、GitHub の呼び出し 0 件 | `github` で今のとおり | コピーが無いと止まる |
| `progress next` | ゲートの前に `ndf tickets sync` を返す | 承認の要らない送信待ちだけなら返さない | — |

## 受け入れ条件・完了・クローズ（`domains/loop/`・`domains/records/`・`domains/release/`・`domains/materials/`）

満たす決定: 決定 9・13、受け入れ条件 5・6・9

分け方の理由: 決定 13 のとおり判定の規則は変えず、状態の ID を設定から使う。クローズは `enqueue` で状態の変更を積み、結果を待つ書き込みにする。後片付けの時点のコピーと内容の削除は、今の後片付けのステージ（`cleanup_stage.py`）に 1 つの関数を足して行う（設計書の「データ構造」の片付けの表）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `cleanup_tickets` | `domains/records/cleanup_stage.py` | 新設 | `(main: Path, numbers: Collection[int]) -> None` | 未反映の送信待ちが無いチケットのコピーと、取り下げ・見送りの内容を消す（`outbox.prune`） |

ほかのファイルは、読み取りを `body_store`・`read_copy` に、クローズとコメントを `enqueue` に置き換えるだけで、シグネチャと判定を変えない。対象は次のとおりである。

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

分け方の理由: 今の `leftover.Port` の起票の 4 つ（`search`・`recent`・`issues`・`create`）は Redmine で実装する。PR のコメントの 4 つ（`comments`・`comment`・`post`・`edit`）は GitHub のまま使う。そのため Redmine の実装は `Port` 全体を持たず、GitHub の実装を受け取って起票の 4 つだけを差し替えるクラスにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `RedmineFiling.search` | `domains/crossreview/leftover.py` | 新設 | `(self, ident: str) -> list[Listed]` | 指摘の識別子でチケットを探す（キーが無ければコピーと送信待ちだけを見る） |
| `RedmineFiling.recent` | `domains/crossreview/leftover.py` | 新設 | `(self, since: str) -> list[Listed]` | 設定のプロジェクトで `since` 以降に作られたチケットを返す |
| `RedmineFiling.issues` | `domains/crossreview/leftover.py` | 新設 | `(self, urls: Sequence[str]) -> dict[str, Optional[Listed]]` | チケットの URL ごとに読んだ結果を返す |
| `RedmineFiling.create` | `domains/crossreview/leftover.py` | 新設 | `(self, title: str, body: str, mark: str) -> str` | PR の番号と指摘の識別子を由来の鍵にして起票を積み、反映済みなら URL、送信待ちなら識別子を返す |
| `primary_of` | `domains/crossreview/leftover.py` | 変更 | 変えない | `core/tracker.kind_of` を呼ぶ（中身を移す） |

`RedmineFiling.create` は、送信待ちのとき URL でなく識別子を返す。今の `_Filing.fail` に「Redmine への送信待ち」を理由として記録し、PR の起票の記録に残すためである（受け入れ条件 8 の「失敗の理由とともにレビューの記録に残る」）。

- `RedmineFiling.create`
  - 副作用: 送信待ちへの追記。キーがあれば `send_inner`

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `RedmineFiling.create` | 送信待ち・保留・失敗・見送り | 承認が無い・重複の候補・422 | 送信待ちの状態 | 呼び出し元へ返す（`_Filing.fail`） | PR の起票の記録に理由 | 打ち直しで識別子が同じ |
| `RedmineFiling.search`・`recent`・`issues` | `RedmineError` | 401・403・404・無応答 | アダプター | 呼び出し元へ返す（今の `_refused`・`_reason`） | 理由 | 打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `RedmineFiling.search`・`RedmineFiling.recent`・`RedmineFiling.issues`・`RedmineFiling.create` | `leftover.Port`・`_Filing` | 関数一覧 | `Port` の形と `_Filing` の記録を使う。Redmine の呼び出しは `domains/tickets` を通す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `RedmineFiling.create` | 残した指摘を 1 件起票する | 2 回目の cross-review で増えない | 送信待ちの理由が PR の記録に残る |
| `RedmineFiling.search` | 閉じたチケットも見つける | — | 401 で理由 |

## 棚卸し（`domains/backlog/`）

満たす決定: 決定 9・14、受け入れ条件 10

分け方の理由: 決定 14 の対応表のとおり、今の `issues_gh.py` と同じ名前の関数を `issues_redmine.py` に置き、`cli.py` が管理先でどちらかのモジュールを選ぶ。呼び出し側（`actions.py`・`reparent.py`・`settle.py`・`tables.py`）はモジュールを引数で受ける。対応先の無い操作は、関数を置かずに `UNSUPPORTED` の表に理由を持たせ、呼び出し側が報告に出す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `open_issues` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext) -> list[dict[str, Any]]` | 設定のプロジェクトの開いたチケットを全ページ読み、棚卸しの形にする |
| `closed_since` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, since: str) -> list[dict[str, Any]]` | `since` 以降に閉じたチケットを返す |
| `versions` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext) -> dict[str, int]` | プロジェクトの対象バージョンの名前と ID を返す |
| `issue` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int) -> dict[str, Any]` | 1 件を棚卸しの形で返す |
| `set_version` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int, version: Optional[int]) -> Row` | 対象バージョンの属性の変更を積む |
| `create_issue` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, title: str, body: str, origin: str) -> Row` | 起票を積む |
| `parent_of` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int) -> Optional[int]` | 親チケットの番号を返す |
| `set_parent` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int, parent: Optional[int]) -> Row` | 親チケットの属性の変更を積む |
| `close_with_comment` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int, body: str) -> list[Row]` | 注記と `rejected` の状態の変更を積む |
| `correction_note` | `domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, n: int, places: str) -> Row` | 本文の訂正の案（直す箇所と直した文）の注記を積む |
| `issues_module` | `domains/backlog/cli.py` | 新設 | `(main: Path) -> ModuleType` | 管理先で `issues_gh` か `issues_redmine` を返す |

`issues_gh` の関数は `gh: GitHub` を、`issues_redmine` の関数は `ctx: TicketsContext` を第 1 引数に取る。呼び出し側は `issues_module` と同時に第 1 引数の値も受け取り、引数の型を見ない。書き込みの関数が `Row` を返すのは、反映済みか送信待ちかを棚卸しの報告に出すためである。

- `set_version`・`create_issue`・`set_parent`・`close_with_comment`・`correction_note`
  - 副作用: 送信待ちへの追記

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `open_issues`・`closed_since`・`versions`・`issue`・`parent_of` | `RedmineError`・`CopyUnavailable` | 読み取りの失敗・キーが無い | アダプター | 止める | 理由 | 打ち直せる |
| `set_version`・`create_issue`・`set_parent`・`close_with_comment`・`correction_note` | 送信待ちのまま | 承認が無い | 送信待ちの状態 | 止める（結果を待つ書き込み） | 「Redmine への送信待ち」と識別子 | `sync` の後に打ち直す |
| `actions.py` など | `UNSUPPORTED` の操作 | 順位の表・マイルストーンの作成・ラベルの付け替え | `UNSUPPORTED` の表 | 既定値で続ける（行わない） | 報告に操作と理由 | — |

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
| `close_with_comment` | 注記と `rejected` を積む | — | — |
| `actions.py` | — | — | 順位の表の操作が報告に理由つきで出る |

## GitHub に書く参照（`core/issue_docs.py`・`requirements_decide.py`・`run_trailer_decide.py`・`worker.py`・`domains/release/`）

満たす決定: 決定 1・16、受け入れ条件 21

分け方の理由: 参照の形を作るのは `core/tracker.github_ref`・`bare_refs` だけにし、各モジュールはそれを呼ぶ。`#<番号>` だけの形の検査は、今の closing keywords の検査（`worker.closing_commits`）と同じ箇所に置く（設計書の「GitHub に書く形」）。公開の前の確かめ（C5）も同じ箇所に置き、承認した文面のハッシュと照らす。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `origin_issues` | `core/issue_docs.py` | 変更 | 変えない | `redmine#<番号>` と `<url>/issues/<番号>` の「元の Issue」も読む |
| `closing_commits` | `core/worker.py` | 変更 | 変えない | `redmine` では `bare_refs` の当たりも `ClosingHit` にする |
| `ticket_ref_hits` | `core/worker.py` | 新設 | `(title: str, body: str, numbers: Collection[int]) -> tuple[str, ...]` | PR の題と本文の `#<番号>` だけの形と closing keywords を返す（題だけでも止める） |
| `publish_check` | `core/worker.py` | 新設 | `(main: Path, parts: Mapping[str, str]) -> Optional[str]` | Redmine から得た部分（「チケットの要約」の節・ブランチ名・PR の題・URL）を承認した文面のハッシュと照らし、変わった部分を返す |

次のファイルは、参照の文字列を `github_ref` で作る・読むだけである。シグネチャは変えない。

- `requirements_decide.py`・`run_trailer_decide.py`・`acceptance_record.py`・`record_read.py`

- `publish_check`
  - 副作用: 承認の記録（承認した文面のハッシュ）の読み取り

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `closing_commits`・`ticket_ref_hits` | 当たりがある | `#<番号>` だけの参照 | 正規表現 | 止める（今の closing keywords と同じ） | 当たった語とコミット | 直して打ち直す |
| `publish_check` | 変わった部分がある・承認が無い | C5 の承認の前か後に変わった | ハッシュの比較 | 止める | 変わった部分と `ndf-ask:redline:C5` の質問 | 承認の後に打ち直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `ticket_ref_hits` | `worker.closing_words`・`tracker.bare_refs` | `grep -rn CLOSING src/ndf` | 使う |
| `publish_check` | 無し | `grep -rn "redline:C5" src/ndf` | 新設 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `ticket_ref_hits` | `redmine#123` だけなら空 | 本文とコミットが正しく題だけに `#123` | 題の `#123` で止まる |
| `publish_check` | 承認した文面のままなら `None` | 承認の後に「チケットの要約」の節を変える | 承認の前の push で止まる。ブランチ名の要約も照らす |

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

分け方の理由: 設計書の「キーを持たないプロセスが結果を待つとき」のとおり、レーンの工程ごとに種類 `tickets_pending` のリクエストを 1 つ開く。回答は NDF のコマンド（`settle_plan_requests`）が記録する。`answerable_request` を広げるのは、オーガナイザーの回答に今は `returned` しか許さないためである。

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

## 設定と表・手順書

満たす決定: 決定 6・8・15、受け入れ条件 3・18

この構成要素は関数を持たない。足す行と項目は次のとおりで、どれも設計書の「入出力のコントラクト」が中身を持つ。

| ファイル | 足すもの |
| --- | --- |
| `contracts/schemas/ndf-settings/project.schema.json`・`skills/development-workflow/schemas/project.schema.json` | `issues.redmine`（`url`・`project`・`statuses`・`approval`・`branch_prefix`） |
| `contracts/domains/env.json` | `REDMINE_API_KEY`（`secret: true`） |
| `contracts/domains/entrypoints.json`・`docs/contracts/commands.md` | `ndf tickets` のサブコマンド |
| `contracts/domains/ndf-files.json` | `tickets-root` |
| `contracts/hooks/guards.json` | `tickets-config`（`PreToolUse`・`PostToolUse`、すべてのツール、止めない） |
| `contracts/schemas/io/tickets.args.schema.json`・`tickets.result.schema.json` | 引数と結果の形、`add` の内容の形 |
| `contracts/schemas/io/progress.args.schema.json`・`worktree.args.schema.json`・`lanes.args.schema.json` | チケットを指す書き方・`--ticket`・`--summary`・`tickets_pending` |
| `contracts/limits/redmine.request.json` | 時間の上限・コピーの期限・探索のページの上限 |
| `contracts/data/ndf-common-principles.md` | C8 の承認の取り方の 1 文（決定 6） |
| `skills/development-workflow/references/redmine.md` と各 Skill | `redmine` の手順の参照 1 本と、各 Skill からの 1 行 |

### 単体テストの観点

| 対象 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| スキーマ | 設計書の例の設定が通る | `approval` の欠け | 必須の項目の欠けで落ちる |
| `guards.json` | `tickets-config` が全ツールに掛かる | — | — |
| 承認ゲート | 定義が 2 つのまま（受け入れ条件 18） | — | — |
