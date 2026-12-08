# development-workflow: Redmine のチケットを、GitHub の Issue と同じ運用で読み書きできるの詳細設計（#5418）

- 元の設計書: [issue-5418-design.md](./issue-5418-design.md)
- 決定の中身: [issue-5418-design-decisions.md](./issue-5418-design-decisions.md)
- 受け入れ条件: [issue-5418-requirements.md](./issue-5418-requirements.md)

この詳細設計は、設計書の構成要素をファイルと関数の粒度へ下ろす。新設する関数は 2 つ以上あり、既存の関数の受ける値も変える。`worktree create` は引数を足す。`request_json` は `RequestOptions` に項目を足すが、シグネチャは変えない。そのため、設計書に畳まずに別ファイルにした。以下の「新設」「変更」は、この設計で作る関数・変える関数を指す。

2026-12-08 の設計承認ゲートでの変更要求（書き込みの承認を外す）に合わせて書き直した。書き込みの承認のために置いていた送信待ち（`outbox.py`）・承認（`approval.py`）・送る処理（`send.py`）・設定の変更を観測する hook（`tickets_config.py`）・計画のレーンへの知らせ（`tickets_pending`）・`ndf relay run` へのキーの戻し（`restored_key_env`）は、この版では作らない。

## モジュールマップ

触るファイルだけを示す（`*` は新設）。パスは `plugins/ndf/src/ndf/` からの相対である。

```text
ndf/
├── cli.py                              起動の直後に API キーを取り出す
├── adapters/
│   ├── http.py                         制御文字を許す JSON の読み取りの指定を足す
│   ├── git.py                          読み替えの設定（insteadOf）を 1 回で読む関数を足す
│   ├── redmine.py *                    REST API の呼び出しと応答の変換・キーの保持
│   ├── launch_records.py               回答の記録の共通部分を公開の承認の回答にも使う
│   └── run_log.py                      保持したキーを伏せ字の対象に足す
├── core/
│   ├── tracker.py *                    管理先の設定・参照の書き方・作業の全体のブランチの判定
│   ├── issue_body.py                   BodyStore の Redmine の実装・本文の NDF のセクションの形
│   ├── refs/__init__.py                redmine では GitHub の Issue を番号で読まない
│   ├── issue_docs.py / requirements_decide.py / run_trailer_decide.py / worker.py
│   │                                   `redmine#<番号>` の参照を書いて読む・`#<番号>` の形を止める
├── domains/
│   ├── tickets/ *                      __init__.py・read.py・write.py・cli.py・answers.py・publish.py
│   ├── hooks/guards/launch_answer.py   公開の承認の質問への回答を記録する
│   ├── hooks/guards/tickets_publish.py * シェルツールの push と PR・PR のコメントの書き込みの前に公開の承認を照らす
│   ├── relay/                          session_env.py・hub.py
│   ├── worktree/                       create.py・cli.py・merged_decide.py・cleanup.py
│   ├── loop/ records/ release/ materials/  入力の読み取りと書き込みを管理先の部品に替える
│   ├── crossreview/                    leftover.py・cli.py・cli_report.py
│   └── backlog/                        issues_redmine.py *・cli.py・actions.py・reparent.py・settle.py・tables.py
└── progress/                           command.py・run.py・records.py・issue_values.py・invoke.py・
                                        units_criteria.py・units_guard.py・model.py・plan/（idle.py・report.py）
```

依存の向きは次の順である（各行が次の行へ依存する）。

1. `cli.py`・`progress/`・`domains/<工程>/`
2. `domains/tickets/`
3. `core/tracker.py`・`core/issue_body.py`
4. `adapters/redmine.py`
5. `adapters/http.py`

`core/issue_body.py` は `domains/` を読まないので、Redmine の読み書きは呼び出し側が渡す口（Protocol `TicketIO`）で受ける（下の「本文の保存先」）。`domains/crossreview/` と `domains/backlog/` は `core/tracker.py` と、`domains/tickets/` の `read.py`・`write.py` の公開する関数だけを読む。`adapters/redmine.py` は直接読まない（設計書の「構成要素」の図）。`core/tracker.py` は HTTP も状態ディレクトリも読まない。

分け方の理由: 決定 2（管理先の部品にインターフェースを集め、Redmine の呼び出しは既存の HTTP の層に作る）・決定 3（各操作が直接書き、書いた後に読み直す）。`domains/tickets/` は、読み取りとコピー（`read.py`）と、書き込みと読み直し（`write.py`）を分ける。読み取りはキーを持たないプロセスでもコピーで答えるが、書き込みはキーを持つ前景のコマンドでしか動かないためである。Redmine へ書く関数（`Client.create`・`update`）を呼ぶのは `write.py` だけにする。そうすると、書いた後の読み直しと識別子の扱いを 1 つのモジュールのテストで縛れる。GitHub へ出す前の C5 の承認（決定 16）は、質問と回答の記録（`answers.py`）と公開の照合（`publish.py`）に分ける。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `core/tracker.py` | 新設 | 管理先の種類と Redmine の設定を読み、参照の書き方・作業の全体のブランチを判定する | `adapters/git`・表 `progress.json` | モジュール | `RedmineConfig`・`ConfigError`・`RefError`・`Ticket`・`Note`（新設）、`kind_of`・`redmine_config`・`endpoint_of`・`parse_ref`・`ticket_url`・`github_ref`・`bare_refs`・`is_work_branch`・`prefix_history`・`work_branch_name`（新設） |
| `adapters/redmine.py` | 新設 | REST API を呼び、応答を NDF の語へ変換し、失敗を原因の分かる理由にする | `adapters/http.py` | `Client`・`RedmineError`・`Reply` | `take_key`・`held_key`・`Client.ticket`・`Client.tickets`・`Client.search`・`Client.project_id`・`Client.versions`・`Client.current_user`・`Client.statuses`・`Client.create`・`Client.update`・`to_ticket`・`to_version`（新設） |
| `adapters/http.py` | 変更 | 制御文字を含む JSON を読めるようにする | — | `RequestOptions` | `RequestOptions.strict_json`（新設の項目）、`request_json`（変更） |
| `adapters/git.py` | 変更 | push の読み替えの設定とリモートの名前を 1 回で読む。`ndf ci` と Redmine の照合が同じ規則で対象のリポジトリを決める | — | `Git` | `Git.rewrite_rules`・`target_repo`（新設）、`Git.rewrites_again`（変更） |
| `ci_cli.py`・`progress/gate/asking.py`・`progress/gate/answering.py` | 変更 | 対象のリポジトリを `target_repo` で決める。`url_sha256` を変える PR では、質問を出す前と承認の行を書く前に `check_url_approval` を呼び、理由が返れば止める | `adapters/git.py`・`domains/tickets/read.py` | モジュール | `_target_repo`（`target_repo` を呼ぶ形に変更）、質問と回答の処理（`check_url_approval` の呼び出しを足す） |
| `domains/tickets/__init__.py` | 新設 | 状態ディレクトリと設定をまとめた文脈を作る | `core/tracker.py` | `TicketsContext` | `context_of`（新設） |
| `domains/tickets/read.py` | 新設 | キーを持つプロセスで Redmine を読んでコピーを置き、キーを持たないプロセスではコピーを返す。起票と棚卸しの読み取りの窓口 | `core/tracker.py`・`adapters/redmine.py` | `CopyUnavailable` | `client_of`・`approved_target`・`project_id`・`check_url_approval`・`current_user`・`ticket`・`ensure_copies`・`read_copy`・`drop_copy`・`ticket_list`・`search_all`・`version_list`・`prune_copies`（新設） |
| `domains/tickets/write.py` | 新設 | 本文の更新・注記・状態と属性の変更・起票を Redmine へ書き、読み直す唯一の処理。起票と注記の識別子と書き込みの記録を持つ | `read.py`・`core/issue_body.py`・`adapters/redmine.py` | `WriteResult`・`WriteError` | `ident_of`・`check_project`・`check_statuses`・`allowed_fields`・`update_body`・`note`・`set_status`・`set_attrs`・`create`・`resolve_unknown`・`save_draft`・`load_draft`（新設） |
| `domains/tickets/cli.py` | 新設 | `ndf tickets` のサブコマンドを受ける | `domains/tickets/*` | モジュール | `main`・`_show`・`_search`・`_create`・`_note`・`_status`・`_publish`（新設） |
| `domains/tickets/answers.py` | 新設 | 公開の承認（C5）の質問・回答の署名と照合・端末の確認・秘密の形の検査 | `adapters/launch_records.py`・`adapters/redmine.py` | `Question` | `QUESTION_LIMIT`・`sign`・`write_question`・`verified_answer`・`confirm_terminal`・`reject_secrets`（新設） |
| `domains/tickets/publish.py` | 新設 | GitHub へ出す前の C5 の承認の質問・回答の照合・承認の記録・公開の前の照合 | `answers.py`・`core/tracker.py` | `PublishTarget`・`PublishLine`・`PushPlan`・`Refusal`・`RedmineMarks`・`Part` | `publish_targets`・`push_plan`・`redmine_marks`・`redmine_parts`・`hold_publish`・`publish_question`・`publish_request`・`publish_check`・`publish_run`・`public_text`・`superseded_ids`・`drop_superseded`・`drop_branch_waits`（新設） |
| `domains/hooks/guards/tickets_publish.py` | 新設 | シェルツールの `git push`・`gh pr create`・`gh pr edit`・`gh pr comment` の前に `publish_check` を呼び、通らなければ公開の待ちを書いて止める。待ちは消さない（消すのは NDF 自身の公開の処理の `drop_superseded`） | `domains/tickets/publish.py` | モジュール | `check`（新設） |
| `core/issue_body.py` | 変更 | Redmine では本文の NDF のセクションを読み、差し替えて書く | `TicketIO` は呼び出し側が渡す | `RedmineBodies`・`TicketIO`・`SplitBody`・`Written` | `RedmineBodies.read`・`RedmineBodies.read_many`・`RedmineBodies.write`・`split_body`・`join_body`・`encode_block`・`decode_block`・`id_line`・`body_store`（新設）、`BodyStore`・`rewrite`（変更） |
| `adapters/launch_records.py` | 変更 | 起動の承認と公開の承認が同じ記録の仕組みを使う | — | モジュール | `answer_row`・`write_row_at`・`rows_at`（新設。基点のディレクトリの fd と名前で開く）、`write_row`・`whole_rows`（シグネチャは変えず、パスの親を開いて新設の口を呼ぶ） |
| `domains/hooks/guards/launch_answer.py` | 変更 | 公開の承認の質問への回答も、署名を付けて記録する | `domains/tickets/answers.py` | モジュール | `check`（変更）、`_publish_request`（新設） |
| `cli.py` | 変更 | 起動の直後にキーを取り出す | `adapters/redmine.py` | モジュール | `main`（変更） |
| `adapters/run_log.py` | 変更 | 取り出したキーも伏せ字にする | — | モジュール | `add_secret`（新設）、`secret_values`（変更） |
| `domains/relay/session_env.py` | 変更 | 子の環境から `REDMINE_API_KEY` を外す | — | モジュール | `child_env`（変更） |
| `domains/relay/hub.py` | 変更 | spawn する会話の環境で `REDMINE_API_KEY` を空文字にする | — | モジュール | `spawn_env`（変更） |
| `progress/plan/idle.py`・`progress/plan/report.py`・`core/refs/__init__.py` | 変更 | `redmine` では GitHub の Issue を番号で読まない | `core/tracker.py` | モジュール | 名前だけ（呼ぶ前に `kind_of` を見る） |
| `domains/worktree/create.py`・`domains/worktree/cli.py` | 変更 | `--ticket` と `--summary` から作業の全体のブランチを作る | `core/tracker.py` | モジュール | `create`（変更）、`ticket_branch`（新設） |
| `progress/model.py`・`progress/units_guard.py`・`domains/worktree/merged_decide.py`・`domains/worktree/cleanup.py` | 変更 | `sprint/` の直接の比較をやめ、`is_work_branch` に聞く | `core/tracker.py` | モジュール | 名前だけ（`startswith(sprint)` の箇所を置き換える） |
| `domains/release/process_pulls.py` | 変更 | 各版の設定から `branch_prefix` も読み、工程の PR を判定する | `core/tracker.py` | モジュール | `classify_with_history`・`judge`（変更） |
| `progress/command.py`・`progress/run.py`・`progress/records.py`・`progress/issue_values.py`・`progress/invoke.py`・`progress/units_criteria.py` | 変更 | チケットを指す書き方を受け、管理先の部品を通して読み書きする。子を起動する前にコピーを置く | `core/tracker.py`・`core/issue_body.py`・`domains/tickets/` | モジュール | `issue_text`・`requirements_refs`（変更）、ほかは名前だけ |
| `core/issue_docs.py`・`core/requirements_decide.py`・`core/run_trailer_decide.py`・`core/worker.py` | 変更 | `redmine#<番号>` を書いて読み、`#<番号>` だけの参照を止める | `core/tracker.py` | モジュール | `origin_issues`・`closing_commits`（変更）、`ticket_ref_hits`（新設） |
| `domains/crossreview/push.py`・`domains/crossrefactor/local_gate.py`・`final_gate.py`・`domains/docrebuild/gate.py`・`domains/release/assemble.py` | 変更 | `redmine` のリポジトリで、NDF 自身が push する前に公開の承認を照らす | `domains/tickets/publish.py` | モジュール | 名前だけ（push の直前に `publish_check` を呼ぶ） |
| `domains/loop/acceptance.py`・`acceptance_release.py`・`domains/records/cli.py`・`close_release.py`・`cleanup_stage.py`・`domains/release/acceptance_prune.py`・`acceptance_record.py`・`record_read.py`・`domains/materials/cli.py` | 変更 | 判定の規則は変えず、入力の読み取りと書き込みを管理先の部品に替える | `core/tracker.py`・`domains/tickets/` | モジュール | `cleanup_stage.cleanup_tickets`（新設）、ほかは名前だけ |
| `domains/crossreview/leftover.py`・`cli.py`・`cli_report.py` | 変更 | 起票先のインターフェースの Redmine の実装を使う。PR のコメントへ書き戻す前に公開の承認を照らす | `core/tracker.py`・`domains/tickets/read.py`・`write.py`・`publish.py` | `RedmineFiling` | `RedmineFiling.search`・`recent`・`issues`・`create`・`post`・`edit`（新設）、`primary_of`（変更） |
| `domains/backlog/issues_redmine.py` | 新設 | 棚卸しの読み書きを Redmine の語で行う | `domains/tickets/` | モジュール | `open_issues`・`closed_since`・`versions`・`issue`・`set_version`・`create_issue`・`parent_of`・`set_parent`・`close_with_comment`・`edit_body`・`resolve_version`・`UNSUPPORTED`（新設） |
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
| `endpoint_of` | `core/tracker.py` | 新設 | `(url: str) -> str` | 接続先（`url` の SHA-256 の先頭 16 文字）を返す。コピーと書き込みの記録を接続先ごとに分けるのに使う |
| `parse_ref` | `core/tracker.py` | 新設 | `(text: str, cfg: RedmineConfig) -> int` | `redmine#123`・`<url>/issues/123`・`#123`・`123` をチケット番号にする |
| `ticket_url` | `core/tracker.py` | 新設 | `(cfg: RedmineConfig, number: int) -> str` | チケットの URL を返す |
| `github_ref` | `core/tracker.py` | 新設 | `(number: int) -> str` | GitHub に書く参照 `redmine#<番号>` を返す |
| `bare_refs` | `core/tracker.py` | 新設 | `(text: str, numbers: Collection[int]) -> tuple[str, ...]` | 対象の番号を `#<番号>` だけの形か closing keywords の形で書いた箇所を返す（`redmine#<番号>` は返さない） |
| `prefix_history` | `core/tracker.py` | 新設 | `(main: Path, base: str) -> Optional[frozenset[str]]` | ベースブランチの `.ndf/project.json` の履歴のうち、`issues.primary` が `redmine` だった版に現れた `issues.redmine.branch_prefix` の値の集合。読めなければ `None` |
| `is_work_branch` | `core/tracker.py` | 新設 | `(branch: str, main: Path, base: str) -> bool` | 作業の全体のブランチかを返す。`sprint/` は今のとおり接頭辞だけで照らす（後ろに `<数字>-` を求めない。`sprint/<名前>` が今の形のため）。`<数字>-` の形を求めるのは、Redmine の接頭辞（今の接頭辞と履歴の接頭辞）だけである。今の管理先が `redmine` でなくても、履歴の接頭辞で照らす |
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
- このマシンの状態ディレクトリに、このリポジトリの書き込みの記録（`writes.jsonl`）か履歴の結果の保存先がある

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
| `RedmineConfig` | 型（`url`・`project`・`statuses`・`branch_prefix`） | `core/tracker.py` | — |
| `Ticket`・`Note` | 型（チケット番号・題・本文・注記・状態の ID・`is_closed`・`closed_on`・プロジェクトの ID・`to_ticket` のほかの項目・読んだ時刻） | `core/tracker.py` | — |
| NDF の接頭辞 | 表の値 | `contracts/workflow/progress.json` の `branch_prefixes`（今の唯一の保存先を読む） | — |
| 要約の形 | 定数 | `core/tracker.py` の `SUMMARY_FORM` | `[a-z0-9]+(-[a-z0-9]+)*` |

`Ticket` を `core/` に置くのは、`core/issue_body.py` と `domains/` の両方が読む型だからである。今の `adapters/` は `core/` を import しない。そのため、`adapters/redmine.py` の `to_ticket` は `Ticket` でなく NDF の語のキーを持つ `dict` を返す。`Ticket` は、`to_ticket` の辞書と読んだ時刻から `core/tracker.Ticket.of(raw, read_at)` で組み立てる。コピーを読む `read.read_copy` も、一覧の応答をコピーを通さずに返す `read.ticket_list` も、この 1 つの組み立て方を使う（下の「Redmine のアダプター」の分け方の理由）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `kind_of` | `domains/crossreview/leftover.py` の `primary_of` | `grep -rn "issues.primary\|\"primary\"" src/ndf` | 使う。`primary_of` を `core/tracker.py` へ移し、`leftover.py` からは再輸出する |
| `redmine_config` | `.ndf/project.json` の読み取り（`domains/project/`） | `grep -rn "project.json" src/ndf/domains/project` | 読み取りの関数は使う。項目の確かめは Redmine 専用なので新設 |
| `endpoint_of` | `adapters/launch_records.py` の `canonical_sha` | 関数一覧 | 使えない。`canonical_sha` は JSON の正規化の全文のハッシュで、先頭 16 文字の規則を持たない。`hashlib.sha256` を直に使う |
| `parse_ref`・`ticket_url`・`github_ref` | `core/issue_docs.py` の `origin_issues` | 関数一覧 | 使えない。GitHub の参照だけを読む |
| `bare_refs` | `contracts/closing.py` の `CLOSING` | `grep -rn CLOSING src/ndf` | 使う（closing keywords の形）。`#<番号>` だけの形は新しい正規表現で足す |
| `prefix_history`・`is_work_branch` | `domains/release/process_pulls.py` の `classify_with_history`・`progress/model.py` の `branch_prefix` | `grep -rn "sprint/" src/ndf` | `branch_prefix` は使う。履歴の読み取りは `process_pulls` が PR ごとに GitHub から読むもので、手元の `git log` で読むこの関数とは読む先が違うので新設 |
| `work_branch_name` | `domains/worktree/create.py` の名前の確かめ | 関数一覧 | 使えない。今は名前を丸ごと受けるだけ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `kind_of` | `redmine`・`github` を返す | 未設定・`markdown`・読めないファイルで今の `primary_of` と同じ値 | — |
| `redmine_config` | 設計書の例の設定を読む | `url` の末尾の `/` を除く | 項目ごとの欠け、`branch_prefix` に `feat/`・`feat/x/`・`sprint/` で `ConfigError` |
| `parse_ref` | 4 つの書き方で 123 | 大文字のホスト・末尾の `/`・`:443`・`.json` を受ける | GitHub の URL・別のベースパス・別のポートで `RefError` |
| `bare_refs` | `#123` と `Fixes #123` を返す | `redmine#123` と、対象でない番号の `#9` は返さない | — |
| `is_work_branch` | 今の接頭辞と `sprint/` で `True`。`sprint/foo`（数字の無い今の形）も `True` | 履歴だけにある旧接頭辞で `True`。管理先を `github` に戻した後も旧接頭辞で `True` | 履歴を読めないとき `True`、`feat/issue-1-x` で `False`（git を呼ばない） |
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

`Client.create`・`update` が `hooks` を受けるのは、ヘッダーを書き終えた後に応答を失ったか（`on_send` が呼ばれたか）で、結果の分からない送信を見分けるためである（設計書の「結果の分からない送信」）。`on_send` は今の `adapters/http.py` の `RequestOptions.hooks` にある。

**`Client.search` は、`open_issues` を付けずに呼ぶ。** Redmine の検索は、`open_issues` に値があれば（`0` でも）開いたチケットだけに絞る（[検索の処理](https://github.com/redmine/redmine/blob/master/app/controllers/search_controller.rb) の `params[:open_issues].present?`）。閉じたチケットも探すには、パラメーターそのものを省く。検索の結果はページに分かれる（[検索の API](https://www.redmine.org/projects/redmine/wiki/Rest_Search)）。`SearchResult` は、読んだ結果と `complete`（`total_count` まで読み切ったか）を持つ。`max_pages` を超えて読み切れないときは、`complete` を偽にして返す。呼び出し側は、`complete` が偽の結果を「重複が無い」の根拠にしない（起票の前の判断では止まる。下の「起票」）。

**`to_ticket` は、`verify` が送った値と比べられる形にそろえる。** 返す辞書のキーと変換は次のとおりである。

| キー | 応答の項目 | 変換 | 応答に項目が無いとき |
| --- | --- | --- | --- |
| `number` | `id` | 整数にする。一覧の応答の 1 件ずつにもある | （必ずある） |
| `subject`・`description` | 同じ名前 | 改行を LF にそろえる | `description` は空文字 |
| `notes` | `journals[].notes` | 改行を LF にそろえ、空の注記を除く | 空の並び |
| `journals` | `journals[]` | `id`・`user_id`・`created_on`・`notes`（改行を LF にそろえる）・`details`（`property`・`name`・`old_value`・`new_value`。`description` の値も改行を LF にそろえる） | 空の並び |
| `last_journal_id` | `journals[].id` の最大 | 整数 | `0`（履歴が無い） |
| `updated_on` | `updated_on` | そのまま（秒の単位。比べる境目には使わない） | `None` |
| `status_id`・`tracker_id`・`priority_id`・`assigned_to_id`・`category_id`・`fixed_version_id`・`project_id` | `status`・`tracker`・`priority`・`assigned_to`・`category`・`fixed_version`・`project` の `id` | 入れ子の `{id, name}` を `id` の整数にする | `None`（値が無い） |
| `parent_id` | `parent.id` | 整数にする | `None`（親が無い） |
| `start_date`・`due_date`・`estimated_hours`・`done_ratio` | 同じ名前 | そのまま | `None` |
| `custom_fields` | `custom_fields[]` | `{<id>: <value>}` の辞書。複数値の項目は値の並び | その ID のキーを持たない |
| `is_closed`・`closed_on` | `status.is_closed`・`closed_on` | そのまま | `False`・`None` |

送る内容では、値を外すときに空文字（`""`）を送る（Redmine は空文字の `fixed_version_id`・`parent_issue_id` を「無し」として保存する）。`verify` は、送った項目だけを比べる。送った値が空文字なら `None` と、整数の ID なら同じ整数と一致すれば反映とみなす。`parent_issue_id` は `parent_id` と比べる。`custom_fields` は送った ID ごとに比べる。応答にその ID が無いとき（権限で見えないなど）と、送った項目のうち `to_ticket` が持たない名前は、「確かめられない項目」として返す。確かめられない項目がある書き込みは反映済みにしない（起票では「作成済み・未確認」。設計書の「書き込みの記録の状態」）。応答に無い項目を `None` とみなすのは、Redmine の取得の応答が値の無い関連（`fixed_version`・`parent` など）を出さないためである（[チケットの API](https://www.redmine.org/projects/redmine/wiki/Rest_Issues)）。

- `take_key`
  - 事後条件: `environ` に `REDMINE_API_KEY` が無い。`adapters/run_log.secret_values()` が保持したキーを返す
  - 副作用: 渡された環境（`os.environ`）を書き換える
- `Client.*`
  - 事前条件: `Client` は `domains/tickets/read.py` の `client_of` だけが作る。`url` は、設定の `issues.redmine.url`、`url_sha256` のリポジトリでは環境変数 `REDMINE_URL` から作る。キーは `held_key()` から読み、キーが無ければ作らずに `no_key` を返す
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
| `to_ticket` | 親・対象バージョン・`custom_fields` を比べられる形にする。一覧の応答の 1 件ずつからチケット番号を残す | 対象バージョンと親が無い応答で `None` | — |
| `Client.create`・`update` | 渡した項目が `issue` の下に送られる | — | 422 で `errors` の文、5xx で `server`、201 で ID の無い本文で `no_id`、見出しにキーがあり本文にキーが無い |
| `request_json` | `strict_json=False` で制御文字を読む | 既定（`True`）では今のとおり `(状態, None)` | — |

テストは `RequestOptions.transport` に差し替えの転送を渡し、実際のサーバーへ接続しない（受け入れ条件 25）。`httpx.MockTransport` は httpcore を通らないので、`on_send` を呼ぶ trace を出さない。そこで、テストの共通の部品に `TracingTransport` を置く。これは、応答を返す関数を呼ぶ前に、要求の `extensions["trace"]` を `http11.send_request_headers.complete` で呼ぶ。今の `tests/adapters/test_claude_usage.py` の差し替えが、同じ形で trace を呼んでいる。結果不明のテストでは、`.complete` の後に例外を投げる差し替えで、`on_send` が呼ばれた後の無応答を作る。

## チケットの読み書き（`domains/tickets/read.py`・`write.py`・`cli.py`）

満たす決定: 決定 3・4・8・10・11・12、受け入れ条件 3・4・7・11・12・13・14・22、不変条件 I1・I3・I4・I6

分け方の理由: 決定 3 のとおり、各操作は Redmine へ直接書き、書いた後に読み直す。Redmine へ書く関数を呼ぶのは `write.py` だけにし、読み直しと識別子と書き込みの記録を 1 か所で扱う。`read.py` は、キーを持つかどうかで Redmine かコピーかを選ぶ唯一の場所にする。キーを持たないプロセスが Redmine へ接続しないこと（不変条件 I1）を、`client_of` の 1 か所で縛るためである。

### 関数の仕様（`read.py`）

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `client_of` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext) -> Client` | 手元の接続先（設定の `url`、または `REDMINE_URL`）と `held_key()` から `Client` を作る。キーが無ければ `RedmineError("no_key")`。作る前に、手元の接続先が `approved_target` の値と一致するかを確かめ、違えば `RedmineError("unapproved_url")` |
| `approved_target` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext) -> ApprovedTarget` | 既存の承認ゲートで人が承認した Redmine の設定（`issues.primary` と `issues.redmine`）を、GitHub の GraphQL API の 1 回の要求で求める。照らすリポジトリは `target_repo`（`ndf ci` と同じ規則）で決める。`refs/heads/<ベースブランチ>` の先端の `.ndf/project.json` と、`history(path: ".ndf/project.json")` の各コミットについて、コミットと最初の親のファイル・`associatedPullRequests` の番号・マージ先・ベースのリポジトリ・最後のコミットとそのファイル・コメント（`viewer` と合わせて）を、同じ `target` の下から読む（`adapters/github_pulls.py` の `CONFIG_AT_TIP` と同じ形）。履歴か PR のコメントがページに収まらないときだけ続きを読む。先端の Redmine の設定を最後に変えたコミットの PR に、`merge_approval.counted_rows` と `merge_judgment` で有効な人の承認があり、証跡の対象（リポジトリ・PR の番号・マージ先・HEAD）がその PR の値と一致し、承認した HEAD の Redmine の設定が先端と同じときだけ返す。返す `ApprovedTarget` は、照らしたリポジトリとブランチ・先端のコミット・設定を入れたコミットと PR の番号・承認済みの `primary`・`url`（末尾の `/` を除く）か `url_sha256`・`project` を持つ。手元の Git の参照と作業ツリーの設定は読まない。1 プロセスに 1 回読む。読めない・ブランチが無い・Redmine の設定が無い・承認済みとできないときは `RedmineError("unapproved_url")` を、理由と一緒に投げる |
| `target_repo` | `adapters/git.py` | 新設 | `(explicit: Optional[str]) -> str` | 今の `ci_cli._target_repo` の規則を移したもの。`explicit`（`--repo`）があればその値、無ければ `Git().remote_repo()`（`remote_of` のリモートの取得用の URL）から読む。push 用の URL は読まない。URL はリポジトリ名を読むだけで git にも GitHub にも渡さないので、`git_remote.push_url` の検査（`rewrites_again` を含む）は当てない。同じプロセスで求めた値を使い回す。`ci_cli._target_repo` もこの関数を呼ぶ |
| `project_id` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext) -> int` | `approved_target(ctx).project`（承認済みの識別子）の ID を `GET /projects/<識別子>.json` で 1 プロセスに 1 回読んで返す。手元の `project` は使わない（`client_of` で承認済みの値と同じことを確かめ済み） |
| `check_url_approval` | `domains/tickets/read.py` | 新設 | `(base_config: Mapping[str, Any], head_config: Mapping[str, Any], env: Mapping[str, str]) -> Optional[str]` | 承認ゲートが質問を出す前と承認の行を書く前に呼ぶ。HEAD の `issues.redmine.url_sha256` がベースと同じなら `None`。違うとき、`REDMINE_URL` が無いか、そろえた値のハッシュが HEAD の値と違えば停止の理由を返す（`REDMINE_URL` の値は理由に入れない）。一致すれば `None` |
| `current_user` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext) -> int` | キーを持つプロセスでは `GET /users/current.json` で 1 プロセスに 1 回読む。キーを持たないプロセスでは環境変数 `NDF_REDMINE_USER` の値を返し、無ければ `CopyUnavailable` |
| `ticket` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, number: int) -> Ticket` | キーがあれば Redmine を `include=journals` で読んでコピーを置き換え、無ければ `read_copy` を返す |
| `ensure_copies` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, numbers: Collection[int], since: datetime) -> None` | キーを持つ前景のコマンドが、子を起動する前に対象のチケットのコピーをそろえる。今の利用者の下に `since`（工程の開始）より後に読んだコピーがあれば読み直さない。無い・`since` より前なら読む。書く関数は読み直しの内容でコピーを置き換え、`drop_copy` は消すので、書いた後と 401・403・404 の後は次の呼び出しで読み直す（設計書の「チケットのコピー」） |
| `read_copy` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, number: int) -> Ticket` | `current_user` の利用者の下の、24 時間以内のコピーを返す。無い・古いときは `CopyUnavailable` |
| `drop_copy` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, number: int) -> None` | 401・403・404 のチケットのコピーを消す |
| `ticket_list` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, params: Mapping[str, str], max_pages: Optional[int] = None) -> list[Ticket]` | 一覧を全ページ読む。キーが必須 |
| `search_all` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, words: str) -> SearchResult` | 開いた・閉じたチケットを検索する。キーが必須 |
| `version_list` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext) -> list[Version]` | 設定のプロジェクトで使える対象バージョンを返す。キーが必須 |
| `prune_copies` | `domains/tickets/read.py` | 新設 | `(ctx: TicketsContext, numbers: Collection[int]) -> None` | 後片付けで、そのチケットのコピーを消す |

- `client_of`
  - 事前条件: `approved_target(ctx)` が読めて、次の 2 つを満たす。どのリポジトリとブランチを読んだかは承認の根拠にしない。根拠は、設定を入れた PR の人の承認の証跡である。満たさなければ、Redmine へリクエストを 1 件も出さずに `RedmineError("unapproved_url")`（決定 5）
    - 手元の接続先が、読んだ `url` と同じ（そろえ方は「チケットを指す書き方」と同じ）か、そろえた値の SHA-256 が読んだ `url_sha256` と同じ
    - 手元の `issues.primary` が `redmine` で、手元の `issues.redmine.project` が承認済みの `project` と同じ（同じ Redmine の未承認のプロジェクトへ書かない。決定 6）

`Ticket`（`adapters/redmine.to_ticket` が作る）は、題・本文・状態・`is_closed`・`closed_on`・プロジェクトの ID に加えて、`updated_on` と、注記と履歴の並び（履歴の番号・利用者・時刻・`details`）を持つ。最後の履歴の番号は、本文の更新の境目に使う（設計書の「人の編集との重なり」）。

コピーの書き込みは、同じ番号のファイルを一時ファイルからの置き換えで行う。2 つの前景のコマンドが同時に読んでも、どちらかの読んだ内容が残るだけで、壊れたファイルは残らない。

### 関数の仕様（`write.py`）

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ident_of` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext, target: str, op: str, origin: str) -> str` | 設計書の「書き込みの識別子」のハッシュを返す |
| `update_body` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext, number: int, description: str, read: Ticket) -> WriteResult` | `read` のプロジェクトを `check_project` で照らし、本文を送り、`include=journals` で 1 回読み直して一致を確かめる。`read.last_journal_id` より後の本文の変更の履歴のうち、`new_value` が送った本文と同じ最後の 1 件を NDF の今回の更新とし、それ以外の本文の変更があれば結果の `overwritten` にその履歴の番号・利用者・時刻を入れる。今回の更新が見つからなければ `overwritten` を「確かめられない」にする。結果の `body` に読み直した本文を入れる |
| `check_project` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext, ticket: Ticket) -> None` | チケットの `project_id` が `read.project_id(ctx)`（承認済みの `project` の ID）と違えば `WriteError("other_project")` |
| `check_statuses` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext) -> None` | `Client.statuses` を 1 プロセスに 1 回読み、`done`・`rejected` の `is_closed` が真、`reopen` が偽でなければ `ConfigError` |
| `allowed_fields` | `domains/tickets/write.py` | 新設 | `(op: str, fields: Mapping[str, Any], source: str) -> dict[str, Any]` | 操作ごとの許可の表（`FIELDS`）と、操作が自分で決める名前（`OWNED`）で照らす。表に無い名前と `OWNED` の名前は、渡した経路（`--file`・`--note-file`・下書き・`--field`）を示して `WriteError("field")` |
| `note` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext, number: int, kind: str, text: str, origin: str, resend: bool = False) -> WriteResult` | 宛先を読んで（同じプロセスで読んだものがあれば使う）`check_project` で照らし、識別子を決め、書き込みの記録を見て、注記を書いて読み直す。読み直しで見えなければ「結果不明」 |
| `set_status` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext, number: int, which: str, origin: str, notes: Optional[str] = None, fields: Mapping[str, Any] = {}, resend: bool = False) -> WriteResult` | `check_statuses` の後に今の状態と履歴を読み、`check_project` で照らす。前提（設計書の「操作ごとの書き方」）に合えば `status_id` と理由の注記を 1 回の更新で送る。理由の注記は `origin` から識別子を決めて書き込みの記録に行を足し、同じ `ndf-id` の注記が既にあれば送らない。状態が既に送る先なら、理由の注記だけを送る。読み直しで、状態の ID と `is_closed` と理由の注記を別々に確かめ、結果に分けて返す |
| `set_attrs` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext, number: int, attrs: Mapping[str, Any]) -> WriteResult` | `check_project` で照らし、対象バージョン・親チケットを、今の値と違うときだけ送り、読み直す。親チケットは、親を読んで `check_project` で照らしてから送る |
| `create` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext, fields: Mapping[str, Any], origin: str, resend: bool = False, keep_last: Optional[str] = None) -> WriteResult` | `allowed_fields` で照らし、`project_id` を設定のプロジェクトにし、親チケットがあれば `check_project` で照らす。識別子を決め、書き込みの記録を見て起票し、返った番号のチケットで送ったすべての項目を確かめる |
| `resolve_unknown` | `domains/tickets/write.py` | 新設 | `(ctx: TicketsContext, row: WriteRow) -> Optional[WriteResult]` | 結果の分からない起票か注記を識別子で探す（設計書の「結果の分からない送信」）。見つかれば反映済みの結果、見つからなければ `None` |
| `save_draft`・`load_draft` | `domains/tickets/write.py` | 新設 | `(ctx, ident, fields) -> None`・`(ctx, ident) -> Mapping[str, Any]` | 422・結果不明・読み直しの不一致で止まった起票と注記の、送ろうとした項目と値を残す・読む |

`note` と `create` は、識別子ごとのロック（`writes-<識別子>.lock`）を取り、次の順で進める。

1. 書き込みの記録の同じ識別子の最後の行を読む。反映済みなら、送らずにその結果を返す
2. 起票で最後の行が「作成済み・未確認」なら、`resend` によらず POST しない。行の番号のチケットを読み直し、違う項目を `Client.update` で直して確かめ直す。すべて一致すれば「反映済み」、確かめられない項目が残れば同じ状態の行を足して、番号とその項目を返して止まる
3. 最後の行が送信中か結果不明なら `resolve_unknown` を呼ぶ。見つかれば反映済みの行を足して返す。見つからず `resend` が偽なら、下書きを残して `WriteError("unknown")` で止まる
4. 「送信中」の行（識別子・操作・宛先・内容のハッシュ・送る Redmine の利用者の ID・時刻）を足す。送る利用者の ID は `read.current_user` で読む
5. 送る。`on_send` が呼ばれる前の失敗と、401・403・404・422 の応答は「失敗」、呼ばれた後の無応答・5xx・番号の無い成功の応答は「結果不明」の行を足して止まる。起票の応答で番号を受け取ったら、読み直す前に、その番号を持つ「作成済み・未確認」の行を足す（読み直しの前に止まっても、打ち直しで POST しない）
6. 読み直す。すべて一致すれば「反映済み」と結果の番号の行を足す。起票で違う・確かめられない項目があれば「作成済み・未確認」のまま、番号とその項目を返して止まる。注記で同じ `ndf-id` が見えなければ「結果不明」の行を足して止まる。止まるときは下書きを残す

`update_body`・`set_attrs` と、`set_status` の状態の値は、書き込みの記録を使わない。送る前に読んだ値と同じなら送らないので、打ち直しても 2 回は変わらない。`set_status` の理由の注記は、上の 1・3〜6 の手順を `note` と同じく通す。

### 関数の仕様（`cli.py`）

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `main` | `domains/tickets/cli.py` | 新設 | `(argv: Sequence[str]) -> int` | 設計書の「コマンド」の表のサブコマンドを受け、結果 JSON を出す |
| `_create`・`_status`・`_note` | `domains/tickets/cli.py` | 新設 | `(ctx, args) -> int` | 内容のファイルか `--draft` の下書きを読み、`--field` の項目と合わせて、経路の名前を付けたまま `write.create`・`write.set_status`・`write.note` へ渡す。許可の表はここで当てない（`write.allowed_fields`）。`--draft` の下書きの操作の種類と宛先が、サブコマンドと番号に合わなければ止まる |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `client_of` | `RedmineError("no_key")` | キーを持たないプロセス | `held_key()` | 呼び出し元へ返す | `REDMINE_API_KEY` と、キーを入れて起動した会話で工程を進めること。終了コード 2 | 接続しない |
| `client_of` | `RedmineError("unapproved_url")` | 手元の接続先・`primary`・`project` が承認済みの値と違う | `approved_target` との比較 | キーを送らずに呼び出し元へ返す | 照らしたリポジトリとベースブランチ、手元の値と読んだ値（`url_sha256` のときはハッシュだけを出し、`REDMINE_URL` の値は出さない）、接続先の変更を承認ゲートでマージした後に打ち直すこと。終了コード 2 | 接続しない。マージの後に打ち直せば、手元の参照を更新しなくてもつながる |
| `approved_target` | `RedmineError("unapproved_url")` | GitHub に届かない・断られた・ベースブランチが無い・`issues.redmine` が無い・リモートの URL が GitHub のリポジトリでない・設定を入れたコミットに PR が無い・PR に有効な人の承認が無い・承認した HEAD の設定が先端と違う | GraphQL の応答と `merge_approval` の判定 | キーを送らずに呼び出し元へ返す | 届かなかったか断られたか、照らしたリポジトリとベースブランチ。承認済みとできないときは、設定を入れたコミットと PR、`--repo` の案内。終了コード 2 | 接続しない。GitHub に届くようになってから、または設定を承認ゲートを通る PR で入れ直してから打ち直す |
| 書く関数のすべて | `WriteError("other_project")` | 書く先のチケット・親チケットが設定のプロジェクトにない | `check_project` | 送らずに止める | チケットのプロジェクトと設定のプロジェクト | 送らない |
| `set_status` | `ConfigError` | 状態の ID が無い・`is_closed` が設定の役目と合わない | `check_statuses` | 送らずに止める | 設定の項目名と、その ID の `is_closed` | 設定を直して打ち直す |
| `create`・`set_status` | `WriteError("field")` | 許可の表に無い名前・操作が決める名前を、どれかの経路で渡した | `allowed_fields` | 送らずに止める | 断った名前・渡した経路・許可の表 | 名前を直して打ち直す |
| `read_copy` | `CopyUnavailable` | コピーが無い・24 時間を過ぎた | ファイルの有無と時刻 | 呼び出し元へ返す | キーを持つ会話で打つ `ndf tickets show <番号>` | 読み直した後に打ち直す |
| `ticket` | `RedmineError("auth" / "forbidden" / "not_found")` | 401・403・404 | アダプター | `drop_copy` の後に呼び出し元へ返す | HTTP の状態とチケット番号 | 権限を直して打ち直す |
| `note`・`create` | `WriteError("unknown")` | 結果の分からない 1 件が探しても見つからない・探し切れない・利用者が変わった | `resolve_unknown` | 止める | 探した範囲・下書きの識別子と、Redmine を確かめた後に打つ `--resend` | `--resend` で送り直せる |
| `note`・`create`・`set_status` | `WriteError("rejected", errors)` | 422 | アダプター | 下書きを残して止める | Redmine が返した `errors` の文と下書きの識別子と、操作ごとの打ち直しの案内（設計書の「コマンド」） | 起票と状態の変更は `--draft` と `--field` で値を足して、注記は原因を直して `--draft` で打ち直す |
| `create` | `WriteError("unconfirmed", number, fields)` | 番号を受け取ったが、読み直しで違う・確かめられない項目がある | 読み直し | 「作成済み・未確認」を記録して止める（成功と記録しない） | 起票した番号と項目の名前 | 打ち直しは POST せずに直して確かめ直す |
| `note` | `WriteError("unknown")` | 成功の応答の後の読み直しで、同じ `ndf-id` の注記が見えない | 読み直し | 「結果不明」を記録して止める | 宛先と識別子 | 打ち直しで探す（「結果の分からない送信」） |
| `update_body`・`set_status`・`set_attrs` | `WriteError("mismatch", fields)` | 読み直しで違う（204 で状態が変わらない場合と、`is_closed` が送った状態の役目と合わない場合を含む） | 読み直し | 止める（成功と記録しない） | 対象と、反映されていない項目 | 原因を直して打ち直す |
| `note`・`create` | `LockTimeout` | 同じ識別子をほかの処理が書いている | `writes-<識別子>.lock` | 止める | 待った秒 | 打ち直せる |
| `update_body` | 上書きの報告 | 読んでから書くまでの間に別の利用者が本文を変えた | 読み直しの履歴 | 書き込みは成功として続け、結果に `overwritten` を出す | 上書きした履歴の番号・利用者・時刻と、Redmine の履歴から戻す案内 | 自動では戻さない（設計書の「人の編集との重なり」） |
| `_create`・`_status`・`_note` | 断る | `--draft` の下書きの操作の種類か宛先が合わない | 下書き | 止める | 下書きの種類と宛先 | 合うサブコマンドで打ち直す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `--field` の許可の表 | 定数（操作 → 名前の集合） | `domains/tickets/write.py` の `FIELDS` | 設計書の「`--field` で足せる項目」の表 |
| 操作が自分で決める名前 | 定数（操作 → 名前の集合） | `domains/tickets/write.py` の `OWNED` | 起票は `project_id`・`subject`・`description`・`parent_issue_id`、状態の変更は `status_id`・`notes`、注記は `notes` |
| コピーの期限 | 設定値 | `contracts/limits/redmine.request.json` | 24 時間 |
| 起票の探索のページの上限 | 設定値 | 同上 | 5 ページ |
| 保存先の行 | 表の値 | `contracts/domains/ndf-files.json` の `tickets-root` | `state-root` の下の `tickets/` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `update_body` の手元のロック | `core/issue_body.py` の `BodyLocks`・`rewrite` | `sed -n 1,140p src/ndf/core/issue_body.py` | 使う。GitHub と同じロックの中で読んで書く |
| 識別子ごとのロック | `filelock`（今の依存）と `limits.seconds("locks.append")` | `grep -rn FileLock src/ndf` | 使う |
| 書き込みの記録の追記 | `adapters/launch_records.py` の `write_row_at` | この詳細設計 | 使う（基点の fd から開く） |
| `create` の重複の判断 | 今の `out-of-scope` の手順（AI が検索の結果を読んで決める） | `plugins/ndf/skills/out-of-scope/SKILL.md` | 同じ形にする（決定 12）。`write.py` は判断しない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `client_of`・`approved_target` | キーがあり、Redmine の設定を入れた PR に有効な人の承認があり、手元の `url`・`project` が承認済みの値と同じなら作る。`REDMINE_URL` のハッシュが承認済みの `url_sha256` と同じなら作る。`.ndf/worktree.json` の `remote` が `origin` 以外でも、そのリモートの取得用の URL のリポジトリを読む。`--repo` があればそのリポジトリを読む | 末尾の `/` だけが違う `url` は同じとみなす。GitHub 上の値を変えた PR をマージした後は、手元の追跡ブランチが古いままでも、新しい値でつながる。Redmine の設定を変えない PR が後から `.ndf/project.json` を変えても、設定を入れた PR の承認でつながる。push 用の URL だけが違うリモートでも、取得用の URL のリポジトリを読む。リポジトリを求めるのに、`git remote get-url` 以外の git を起動しない | `NDF_AI_CHILD` のある環境でキーが無く、接続のリクエストが 0 件。作業ツリーの `url` か `project` だけを書き換えると、Redmine へのリクエストが 0 件で止まる。手元の追跡ブランチと作業ツリーの両方を未承認の値にしても、0 件で止まる。作業ツリーの `remote` かベースブランチを、承認の証跡の無い設定のブランチへ向けると止まる。ベースブランチの先端の設定が、PR の無いコミットか、人の承認の無い PR で入ったときは止まる。承認した HEAD の後に設定が変わった PR でも止まる。GitHub の読み取りの失敗・ベースブランチに `issues.redmine` が無いときは、0 件で止まる。`url` と `url_sha256` の両方があると止まる。停止理由に `REDMINE_URL` の値が出ない |
| `check_url_approval` | `url_sha256` を変えない PR では `None`。`REDMINE_URL` のハッシュが HEAD の値と同じなら `None` | 末尾の `/` だけが違う `REDMINE_URL` も同じハッシュになる | `REDMINE_URL` が無い・ハッシュが違うときは理由を返し、承認ゲートは質問を出さず、承認の行を書かない。理由に `REDMINE_URL` の値が出ない |
| `read_copy` | 24 時間以内のコピーを返す | ちょうど 24 時間 | 期限を過ぎたコピーで `CopyUnavailable`。接続先を変えると旧接続先のコピーを読まない。`NDF_REDMINE_USER` が別の利用者だと、前の利用者のコピーを読まない。変数が無いと読まない |
| `ensure_copies` | 工程の開始より後のコピーがあれば GET が 0 回 | 同じ工程で子を 3 回起動しても GET は 1 回 | 工程の開始より前のコピー・書いた後・404 の後は読み直す |
| `update_body` | NDF のセクションだけが変わった本文を送り、読み直しで一致する。結果に読み直した本文が入る | CRLF で返る本文も一致にする。同じアカウント・同じ秒の別の本文の変更も `overwritten` に出る | 境目の後に別の本文の変更の履歴があると `overwritten` が出る。ほかのプロジェクトのチケットには送らない |
| `note`・`create` | 初回は探索の GET が 0 回で送る | 反映済みの記録があれば送らずに結果を返す。結果不明の後の打ち直しで見つかれば 1 件のまま | 見つからなければ送らずに止まり、`--resend` で送る。キーの利用者が変わると見つからなくても送らない。5 ページで終えられなければ止まる。成功の応答の後に注記が見えなければ「失敗」でなく「結果不明」 |
| `create`（作成済み・未確認） | 番号を受け取った後の読み直しで違う項目を、打ち直しで更新して反映済みにする | 読み直しの前にプロセスが止まっても、打ち直しで POST しない | `--resend` でも POST しない。`--field` の `custom_fields` が読めなければ反映済みにしない |
| `set_status` | 開いたチケットを完了にし、状態の ID と `is_closed` と理由の注記を別々に確かめる | 既に閉じていれば送らない。状態だけ反映された後の打ち直しで、理由の注記だけを 1 件送る | 204 で状態が変わらなければ `mismatch`。完了の後に `is_closed` が偽なら `mismatch`。`reopen` に閉じた状態の ID を設定すると `ConfigError` |
| `allowed_fields` | 表の名前を通す | `--file`・下書き・`--field` のどれから来ても同じ結果 | `is_private`・`deleted_attachment_ids`・`project_id`・`status_id` を、どの経路でも断る |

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
| `rewrite` | `core/issue_body.py` | 変更 | 変えない（戻り値の `Rewritten` に `overwritten: tuple[Overwrite, ...] = ()` を足す） | `store.write` が `Written` を返したら、その `body` を書いた後の本文として `verify` に当て、`store.read` で読み直さない（GET を増やさない）。`overwritten` を `Rewritten` に集めて返す。`None` なら今のとおり読み直す |
| `split_body` | `core/issue_body.py` | 新設 | `(description: str) -> SplitBody` | 本文を、人が書いた部分と、末尾の NDF のまとまりの中身に分ける。目印のそろったまとまりが無ければ、中身は空 |
| `join_body` | `core/issue_body.py` | 新設 | `(split: SplitBody) -> str` | 人が書いた部分の後ろに、区切りの行（`<!-- ndf-sections -->`）と NDF のセクションの中身を並べる |
| `encode_block`・`decode_block` | `core/issue_body.py` | 新設 | `(text: str, kind: str) -> str`・`(text: str) -> Optional[Block]` | 中身をエスケープし、種類と乱数の目印を付けて `<pre>` で囲む・取り出す |
| `id_line` | `core/issue_body.py` | 新設 | `(ident: str) -> str` | 起票と注記の末尾に書く `ndf-id` の行を返す |
| `with_id_line` | `core/issue_body.py` | 新設 | `(body: str, ident: str, keep_last: Optional[str] = None) -> str` | 本文の末尾に `ndf-id` の行を足す。`keep_last` の行（cross-review の指摘の目印）で本文が終わるときは、その行の前に入れる |
| `body_store` | `core/issue_body.py` | 新設 | `(main: Path, io_of: Callable[[Path], TicketIO]) -> BodyStore` | `kind_of` が `redmine` なら `RedmineBodies(io_of(main))`、そのほかは `GitHubBodies` を返す |

今の `core/` は `domains/` を import しない。そのため、`RedmineBodies` は `domains/tickets` を直接読まず、`core/issue_body.py` に置く Protocol `TicketIO` を受ける。`TicketIO` は `ticket(number) -> Ticket`（`read.ticket`）と `update_body(number, description, read) -> WriteResult`（`write.update_body`）の 2 つを持つ。実装は `domains/tickets/__init__.py` の `ticket_io(main)` である。呼び出し側は `body_store(main, tickets.ticket_io)` と呼ぶ。

**`write` が受け取る文は、`join_body` の区切りの行で分ける。** 呼び出し側の `change` は、`read` が返した文の NDF のセクション（`## 進行` など）を差し替えるか、末尾に足す。区切りの行より前は人が書いた部分で、`read` のときと同じでなければならない。同じでなければ、`write` は書かずに `ValueError` を投げる（呼び出し側が人の部分を変えたことになるため。棚卸しの本文の訂正は、人の部分を変える専用の関数 `issues_redmine.edit_body` で行う）。区切りの行の後ろが NDF のセクションで、`encode_block` で包み直す。

**`BodyStore` に `read_many` を足し、複数のチケットを読む呼び出し元は `body_store` を通す。** 今の `progress/units_criteria.py`（2 か所）と `domains/loop/acceptance.py` は、`GitHubBodies(...).read_many` を直に呼ぶ。`redmine` でこのまま残すと、同じ番号の GitHub の Issue を読んでしまう。そこで `BodyStore` の Protocol に `read_many` を足し、3 か所を `body_store(main, tickets.ticket_io).read_many` に置き換える。

**今の `core/issue_body.rewrite` は、`redmine` でも同じ流れで使う。** 番号ごとのロック（`BodyLocks`）の中で `read` し、`change` を当て、変わったときだけ `write` する。GitHub と同じロックなので、同じチケットへの別の工程の記録が、古い内容を土台にして先の進捗を消すことは無い。`verify` は書いた後の本文に当てる。Redmine では、`write.update_body` が書いた後に `include=journals` で読み直しているので、その本文を `Written.body` で返し、`rewrite` はもう 1 回読まない。

**上書きの報告は、工程のコマンドの結果まで運ぶ。** `RedmineBodies.write` が返す `overwritten` は、`rewrite` の `Rewritten.overwritten` に入る。`rewrite` を呼ぶ側（進捗記録の `progress/records.py`、受け入れ条件の確認の表とクリーンアップの記録の `domains/loop/acceptance.py`・`domains/records/cleanup_stage.py`、棚卸しの `issues_redmine.edit_body`）は、空でなければ工程の結果の JSON の `overwritten` に、チケット番号・履歴の番号・利用者・時刻を足す。呼ぶ側の振り分けは、計画の作業 5（`rewrite` と `Rewritten`）と作業 8・9・11（呼ぶ側）に分ける。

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
| `split_body`・`join_body` | 人が書いた部分と NDF のセクションに分け、つなぐと元に戻る | まとまりが無い本文。人が目印を書き写した本文 | — |
| `rewrite`（`redmine`） | `## 進行` を差し替えた本文を送り、人が書いた部分は変わらない。書いた後の GET が `update_body` の読み直しの 1 回だけ | 2 つの工程が続けて `rewrite` しても、後の方が前の方の進捗を土台にする。`Rewritten.overwritten` に上書きが入る | 人の部分を変えた `change` は `ValueError` |
| `rewrite`（`github`） | 今のとおり書いた後に読み直す | `Rewritten.overwritten` は空 | — |
| `RedmineBodies.read_many` | 番号の順に文を返す | 404 のチケットは `None` | キーが無くコピーも無いと `CopyUnavailable` |
| `body_store` | `redmine` で `RedmineBodies` | `markdown`・未設定で `GitHubBodies` | — |

## 公開の承認の回答の記録（`domains/tickets/answers.py`・`adapters/launch_records.py`・`domains/hooks/guards/launch_answer.py`）

満たす決定: 決定 16

分け方の理由: GitHub へ出す前の C5 の承認（決定 16）では、承認として読むのは hook が記録した回答か端末の確認だけにする。回答は、起動の承認と同じ hook（`launch-answer`）で記録する。`AskUserQuestion` の回答を読んで照らす手順が同じで、hook を 2 つにすると同じ回答を 2 回読むためである。記録の先は起動の承認と別のファイル（`answers/<識別子>.jsonl`）にし、起動の承認の行の形は変えない。Redmine への書き込みは、この記録を使わない（決定 4）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `sign` | `domains/tickets/answers.py` | 新設 | `(payload: Mapping[str, Any]) -> str` | API キーを鍵にした HMAC-SHA256 を返す |
| `write_question` | `domains/tickets/answers.py` | 新設 | `(ctx: TicketsContext, kind: str, text: str, extra: Mapping[str, Any], session: str) -> Question` | 質問のリクエスト（質問の文のハッシュ・会話の id・時刻・種類ごとの項目）を書く |
| `verified_answer` | `domains/tickets/answers.py` | 新設 | `(ctx: TicketsContext, rid: str, text_sha: str) -> Optional[str]` | 署名の正しい回答の行のうち、質問の文のハッシュが一致するものの選んだラベルを返す |
| `confirm_terminal` | `domains/tickets/answers.py` | 新設 | `(text: str) -> Optional[str]` | 標準入力と標準エラーがどちらも tty のときだけ、全文とハッシュを表示し、承認者の名前とハッシュの先頭 8 文字を打たせる。今の `domains/settings/launch_config_cli.py` の `_confirm_terminal` と同じ形 |
| `reject_secrets` | `domains/tickets/answers.py` | 新設 | `(fields: Mapping[str, str]) -> None` | 秘密の形があれば、項目の名前だけを持つ `SecretInContent` を投げる |
| `answer_row` | `adapters/launch_records.py` | 新設 | `(request: str, label: str, text_sha: str, session: str) -> dict[str, Any]` | 起動の承認と公開の承認の回答の行の共通の項目を作る |
| `check` | `domains/hooks/guards/launch_answer.py` | 変更 | 変えない（`(ctx, svc) -> Verdict`） | 起動の承認のリクエストに当たらなければ、公開の承認の質問のリクエストと照らし、署名を付けて記録する |
| `_publish_request` | `domains/hooks/guards/launch_answer.py` | 新設 | `(store_root: Path, text_sha: str, session: str) -> Optional[tuple[Path, str]]` | 質問の文のハッシュと会話の id が一致する公開の承認の質問のリクエストを探す |

`launch_answer.check` の責務が広がるので「変更」とした。起動の承認のリクエストに当たったときの振る舞いは変えない。

- `launch_answer.check`
  - 事前条件: `unattended(env)` が偽の会話（今と同じ）
  - 副作用: `answers/<識別子>.jsonl` への追記（`locked=False`）。署名のキーは会話の環境の `REDMINE_API_KEY` から読む（hook は `ndf` の起動の取り出しを通らない別のプロセスで、会話の環境を受け継ぐ）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `launch_answer.check` | キーが無い | 会話にキーが無い | 環境 | 既定値で続ける（回答を記録しない） | 無し（`publish --request` が「回答が無い」で止まる） | キーを入れた会話で問い直す |
| `launch_answer.check` | 照らせるリクエストが無い | 別の質問への回答 | `_publish_request` | 既定値で続ける（記録しない） | 無し | — |
| `launch_answer.check` | 書けない | 権限・ディスク | `write_row` | 既定値で続ける（止めない hook） | 無し | 問い直す |
| `verified_answer` | `None` | 署名が合わない・ハッシュが合わない | 署名の照合 | 呼び出し元へ返す | 回答が無いこと | 問い直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `answer_row` | `launch_answer.check` の行の組み立て | `sed -n 1,80p src/ndf/domains/hooks/guards/launch_answer.py` | 今の行の組み立てをこの関数へ移し、起動の承認からも呼ぶ |
| `_publish_request` | `launch_answer._request` | 関数一覧 | 照らし方は同じだが、探す先のディレクトリと形が違うので新設 |
| `confirm_terminal` | `launch_config_cli._confirm_terminal` | 関数一覧 | 形を合わせる。照らす値が質問の文のハッシュなので新設 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `launch_answer.check` | 公開の承認の質問への回答を署名付きで記録する。起動の承認の回答は今のとおり | 4 つの環境変数のどれかがある会話では記録しない | キーの無い会話で記録しない |
| `verified_answer` | 署名とハッシュが合う回答のラベルを返す | — | 署名の無い行・ハッシュの違う行で `None` |
| `confirm_terminal` | tty で承認者とハッシュの先頭 8 文字が合えば承認 | — | 標準入力が tty でなければ受けない |

## API キーの保持（`cli.py`・`adapters/run_log.py`・`domains/relay/`）

満たす決定: 決定 8、受け入れ条件 22、不変条件 I1・I2

分け方の理由: 決定 8 のとおり、`ndf` は起動の直後にキーを環境から取り出すので、子を起動する箇所ごとにキーを外す必要は無い。それでも `session_env.child_env` と `hub.spawn_env` には明示の除外と上書きを足す。利用者のシェルや tmux のグローバル環境から入るキーを止めるためである（設計書の「キーの有無と読み書き」）。`ndf relay run` が起動し直す会話へキーを戻す関数は作らない。キーを渡すかは利用者の判断に残す（設計書の「人へ残す判断」）。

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
| `main` | キーを保持しない | 環境に無い・空文字 | `take_key` | 既定値で続ける（キーを持たないプロセスとして動く） | 無し（Redmine へ接続するコマンドが `no_key` で止まる） | キーを入れた会話で打ち直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `add_secret` | `run_log.secret_values` | 関数一覧 | 使えない。環境の値しか見ないので、取り出した値を足す口を新設する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `main`・`add_secret` | 目立つ値のキーが出力・書いたファイル・子の環境と引数に現れない | — | — |
| `child_env`・`spawn_env` | 子の環境にキーが無い。spawn の環境は空文字 | 親の環境にキーが残っていても外す | — |
| `ndf relay run` | 起動し直す会話の環境にキーが無い | — | — |

## 工程の記録と差し込み（`progress/`）

満たす決定: 決定 1・2・8・9・13、受け入れ条件 1・2・4

分け方の理由: 決定 1 のとおり番号の型は変えず、`redmine` のリポジトリでは番号をすべてチケット番号として読む。各モジュールは管理先を自分で判定せず、`core/tracker.py` と `core/issue_body.body_store` に聞く（決定 2）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `issue_text` | `progress/issue_values.py` | 変更 | 変えない | `redmine` では GitHub を読まず、`read.ticket` の題と本文を返す |
| `requirements_refs` | `progress/issue_values.py` | 変更 | 変えない | `redmine` では `redmine#<番号>` で参照の行を作る |

`progress/command.py`・`run.py`・`records.py`・`invoke.py`・`units_criteria.py` は、モジュールマップに名前だけを置く。シグネチャ・責務・失敗の扱いを変えないためである。置き換えるのは次の箇所である。

- `GitHubBodies()` を直に作る箇所を `body_store(main, tickets.ticket_io)` にする。`units_criteria.py` の 2 か所の `GitHubBodies(...).read_many` も、`body_store(...).read_many` にする（「本文の保存先」）
- 番号の引数の読み取りを `parse_ref` にする
- `run.py` が工程に入るときに、工程の開始の時刻を手元の進行の状態に記録する。`invoke.py`（子を起動する前）で、`redmine` なら `read.ensure_copies(ctx, numbers, since=<工程の開始>)` を呼んで対象のチケットのコピーをそろえる。同じ工程の中で子を何度起動しても、書いた後と 401・403・404 の後を除いて読み直さない（設計書の「チケットのコピー」）。子の環境には `NDF_REDMINE_USER` に `read.current_user` の ID を入れる
- NDF が起動した AI の結果に、書き込みの案（書き先・題・本文・由来の鍵）があれば、起動したコマンドは自分では書かず、結果に案をそのまま載せて前景の会話の AI へ返す。前景の会話の AI は、範囲外の起票の手順（`out-of-scope` の Skill。`ndf tickets search` で探し、重複があれば `ndf tickets note` で由来の注記、無ければ `ndf tickets create`）で書く。案を検索なしで `write.create` へ渡す経路は作らない（決定 12）。この結果の形は、今の `out-of-scope` の Skill が返す案と同じ項目にする

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `issue_text` | `CopyUnavailable` | キーを持たないプロセスでコピーが使えない | `read_copy` | 止める | キーを持つ会話で打つ `ndf tickets show <番号>` | 読んだ後に打ち直す |
| 工程の記録 | `RedmineError("no_key")` | キーを持たないプロセス（バックグラウンドで続く工程など） | `client_of` | その記録を書かずに続ける | 無し。手元の進行の状態は残る | 次の前景のコマンドが、手元の進行の状態から記録を書き直す |
| 工程の記録 | `RedmineError`（401・403・無応答） | 接続・権限 | アダプター | 止める（成功と記録しない） | 理由 | 直して打ち直すと、手元の進行の状態から書き直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `issue_text` | `redmine` でチケットの題と本文、GitHub の呼び出し 0 件 | `github` で今のとおり | キーを持たないプロセスでコピーが無いと止まる |
| `units_criteria` の受け入れ条件の読み取り | `redmine` で複数のチケットを `RedmineBodies.read_many` で読む | — | GitHub の `read_many` を呼ばない |
| 工程の記録 | 工程に入るたびに本文の `## 進行` が更新される | 書けなかった記録を、次の前景のコマンドが書き直す | — |

## 受け入れ条件・完了・クローズ（`domains/loop/`・`domains/records/`・`domains/release/`・`domains/materials/`）

満たす決定: 決定 9・13、受け入れ条件 5・6・9

分け方の理由: 決定 13 のとおり判定の規則は変えず、状態の ID を設定から使う。クローズは `write.set_status` で直接送り、読み直す。後片付けの時点のコピーと下書きの削除は、今の後片付けのステージ（`cleanup_stage.py`）に 1 つの関数を足して行う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `cleanup_tickets` | `domains/records/cleanup_stage.py` | 新設 | `(main: Path, numbers: Collection[int], branches: Collection[str]) -> None` | そのチケットのコピーと反映済みの下書きを消す（`read.prune_copies`）。待ちを作るときに残した作業のブランチが `branches` のどれかと同じ、残った公開の待ちと質問・回答も消す。公開の待ちは `publish.drop_branch_waits(main, branches)` を呼んで消す（この呼び出しは、`publish.py` を作る計画の作業 14 が足す。作業 9 はコピーと下書きの削除だけを作る）。この関数は、待ちごとのロックを取って `publish.jsonl` を読み直し、復旧が済んでいない待ち（「更新と編集の前の本文のハッシュ」の 6 の定義。結果不明と上書きの確認の前の待ちを含む）を消さずに残し、残した待ちの識別子を返す。`cleanup_tickets` は、残した待ちと `ndf tickets publish --run <待ちの識別子>` の案内を警告に出す |

ほかのファイルは、読み取りを `body_store`・`read.ticket` に、クローズを `write.set_status` に、コメントを `write.note` に置き換えるだけで、シグネチャと判定を変えない。`acceptance.py` の `GitHubBodies(...).read_many` は `body_store(...).read_many` にする。受け入れ条件の確認の表とクリーンアップの記録は、GitHub と同じく本文の NDF のセクションに書く（`rewrite` を通す）。クローズとその理由のコメントは、理由の注記を持つ 1 回の状態の変更（`set_status(..., notes=...)`）にする。対象は次のとおりである。

- `acceptance.py`・`acceptance_release.py`
- `records/cli.py`・`close_release.py`
- `acceptance_prune.py`・`acceptance_record.py`・`record_read.py`
- `materials/cli.py`

まとめ用のチケットを閉じた後にだけ元を閉じる順序（受け入れ条件 9）は、`close_release.py` が、まとめ用の `set_status` が反映済みを返した後にだけ、元のチケットの `set_status` を呼ぶことで守る。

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
| `cleanup_tickets` | `domains/tickets/read.py` の `prune_copies`・`publish.drop_branch_waits` | この詳細設計 | 使う。この関数は後片付けのステージから呼ぶ口。`prune_copies` は作業 9、`drop_branch_waits` の呼び出しは作業 14 で足す（作業 14 は作業 9 の後） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `cleanup_tickets` | コピーと反映済みの下書きが消え、書き込みの記録の行は残る | — | 消せないファイルで止まらない |
| クローズ（`close_release.py`） | 閉じてよい判定で `done` になる | 閉じない判定で状態を送らない。人が先に閉じたチケットに送らない | まとめ用が反映済みにならなければ元を閉じない |

## 起票（`domains/crossreview/`）

満たす決定: 決定 10・12、受け入れ条件 7・8

分け方の理由: 今の `leftover.Port` の起票の 4 つ（`search`・`recent`・`issues`・`create`）は Redmine で実装する。PR のコメントの 4 つ（`comments`・`comment`・`post`・`edit`）は GitHub のまま使う。そのため Redmine の実装は `Port` 全体を持たず、GitHub の実装を受け取って起票の 4 つを差し替えるクラスにする。`post`・`edit` は GitHub の実装へ渡す前に公開の承認を照らす（下の段落）。

**PR のコメントへの起票の記録の書き戻しも、C5 の公開の確かめに入れる。** 今の `_Filing` は、起票の結果の URL を PR のコメントへ `post`・`edit` で書き戻す。`redmine` で Redmine のチケットの URL をそのまま書くと、非公開でありうる接続先とチケットの URL が、承認を経ずに GitHub の PR の閲覧者に届く。そこで次のとおりにする。

- `RedmineFiling` は、`_Filing` に渡す結果の URL の代わりに `redmine#<番号>` を返す。`_Filing.done` が記録に書くのは `redmine#<番号>` で、URL は書かない
- 失敗の理由には、公開できる文だけを使う（「起票に失敗した」「起票済みか確かめられない」など）。Redmine の `errors` の文・URL・題は入れない。詳しい理由は cross-review の手元の結果に出す
- `RedmineFiling.post`・`edit` は、書き戻す本文を `publish.publish_check` に通す。宛先は、実際に書き込む GitHub のリポジトリ（`GitHub.repo`）と PR の番号である。照らせなければ書き戻さず、`_Filing` は書き戻せなかったことを PR の記録の代わりに cross-review の結果へ出す
- 本文が `redmine#<番号>` と公開できる停止理由だけなら、Redmine から得た部分が無いので、`publish_check` は承認なしで通す（`publish.public_text`）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `RedmineFiling.search` | `domains/crossreview/leftover.py` | 新設 | `(self, ident: str) -> list[Listed]` | 指摘の識別子でチケットを探す（`read.search_all`） |
| `RedmineFiling.recent` | `domains/crossreview/leftover.py` | 新設 | `(self, since: str) -> list[Listed]` | 設定のプロジェクトで `since` 以降に作られたチケットを返す |
| `RedmineFiling.issues` | `domains/crossreview/leftover.py` | 新設 | `(self, urls: Sequence[str]) -> dict[str, Optional[Listed]]` | 記録にある参照（`redmine#<番号>`。設定の `url` のチケットの URL も受ける）ごとに読んだ結果を、受け取った文字列をキーにして返す。`Listed.url` も `redmine#<番号>` にする |
| `RedmineFiling.create` | `domains/crossreview/leftover.py` | 新設 | `(self, title: str, body: str, mark: str) -> str` | PR の番号と指摘の識別子を由来の鍵にして `write.create` で起票し、`redmine#<番号>` を返す。本文は、`body` の後ろに `ndf-id` の行、最後の行に目印（`mark`）の順に並べる |
| `RedmineFiling.post`・`RedmineFiling.edit` | `domains/crossreview/leftover.py` | 新設 | `Port` の `post`・`edit` と同じ | 本文を `publish_check` に通してから GitHub の実装へ渡す。通らなければ `PublishRefused` を投げる |
| `primary_of` | `domains/crossreview/leftover.py` | 変更 | 変えない | `core/tracker.kind_of` を呼ぶ（中身を移す） |

**起票した本文の最後の行は、指摘の目印にする。** 今の `leftover_decide.matches_finding` は、目印が本文の最後の行であることを求める（`_final_line(listed.body) == issue_mark(ident)`）。`write.create` が本文の末尾に `ndf-id` の行を足すと、目印が最後の行でなくなり、次の cross-review の実行で自分の起票を見つけられずに 2 件目を起票する。そこで `RedmineFiling.create` は目印を `write.create` の `keep_last` に渡し、`write.create` は `with_id_line` で `ndf-id` の行を目印の行の前に入れる（「本文の保存先」）。`matches_finding` は変えない。

**記録の参照は `redmine#<番号>` のまま往復する。** `_Filing.done` が記録に書いた `redmine#<番号>` は、次の実行で `issues` に渡る。`RedmineFiling.issues` は、この形を受けて番号を読み、返す辞書のキーを受け取った文字列のままにする。別の worktree で同じ PR の cross-review を走らせても、記録（PR のコメント）だけを読んで同じ結果になる。

`RedmineFiling.create` の失敗（`WriteError`・`RedmineError`）は、今の `_Filing.create` の例外の経路で `fail(ident, reason)` として記録する。次の cross-review の実行では、今の経路どおり `search` が指摘の識別子でチケットを探す。応答を受け取れなかった起票も、`write.create` が同じ識別子の書き込みの記録で見つけるので、2 件にならない（受け入れ条件 8）。

- `RedmineFiling.search`
  - 事後条件: `read.search_all` の `complete` が偽なら「重複が無い」とは返さず、探し切れないことを理由に例外を投げる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `RedmineFiling.create` | `WriteError` | 422・結果不明・読み直しの不一致 | `write.create` | 例外で呼び出し元へ返す（`_Filing.fail`） | PR の起票の記録に公開できる理由 | 打ち直しで識別子が同じ。反映済みなら送らない |
| `RedmineFiling.post`・`edit` | `PublishRefused` | 本文に Redmine から得た部分があり、C5 の承認が無いか違う | `publish_check` | 呼び出し元へ返す（書き戻さない） | cross-review の結果に、書き戻せなかったことと `ndf tickets publish --question` | 承認の後に打ち直す |
| `RedmineFiling.search`・`recent`・`issues` | `RedmineError` | 401・403・404・無応答・キーが無い | アダプター | 呼び出し元へ返す（今の `_refused`・`_reason`） | 理由 | 打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `RedmineFiling.search`・`RedmineFiling.recent`・`RedmineFiling.issues`・`RedmineFiling.create` | `leftover.Port`・`_Filing` | 関数一覧 | `Port` の形と `_Filing` の記録を使う。Redmine の呼び出しは `domains/tickets` を通す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `RedmineFiling.create` | 残した指摘を 1 件起票し、記録に `redmine#<番号>` が残り URL が残らない。起票した本文の最後の行が目印で、`matches_finding` が真 | 2 回目の cross-review で増えない。別の worktree で、手元の書き込みの記録が無いまま同じ PR の cross-review を走らせても増えない（記録の `redmine#<番号>` を `issues` で読み、検索でも目印で見つける）。応答を失った起票の打ち直しで 1 件のまま | 422 で `_Filing` の記録に公開できる理由が残る |
| `RedmineFiling.issues` | `redmine#<番号>` を受けて、同じ文字列をキーにした結果を返す | チケットの URL でも同じ番号を読む | 404 のチケットは `None` |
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
| `open_issues` | 開いたチケットを返す | 250 件を全件読む | 読み取りの失敗で止まる |
| `edit_body` | 人が書いた部分が訂正され、NDF のセクションは変わらない | 進捗記録の更新と続けて呼んでも、どちらの変更も残る | — |
| `close_with_comment` | 理由の注記と `rejected` を 1 回の更新で送る | 既に閉じていれば送らない | — |
| `resolve_version` | 設定のプロジェクトの同じ名前のバージョンを選ぶ | 共有されたものだけが 1 つなら、それを選ぶ | 同じ名前が 2 つで変えない |
| `actions.py` | — | — | 順位の表の操作が報告に理由つきで出る |

## GitHub に書く参照（`core/issue_docs.py`・`requirements_decide.py`・`run_trailer_decide.py`・`worker.py`・`domains/release/`）

満たす決定: 決定 1・16、受け入れ条件 21

分け方の理由: 参照の形を作るのは `core/tracker.github_ref`・`bare_refs` だけにし、各モジュールはそれを呼ぶ。`#<番号>` だけの形の検査は、今の closing keywords の検査（`worker.closing_commits`）と同じ箇所に置く（設計書の「GitHub に書く形」）。公開の前の確かめ（C5）は、承認の質問・回答の照合・記録を `domains/tickets/publish.py` にまとめる。回答の記録の仕組み（`answers.write_question`・`verified_answer`・`launch-answer` の hook）を使うためで、`core/` からは `domains/` を読めないので `core/worker.py` には置かない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `origin_issues` | `core/issue_docs.py` | 変更 | 変えない | `redmine#<番号>` と `<url>/issues/<番号>` の「元の Issue」も読む |
| `closing_commits` | `core/worker.py` | 変更 | 変えない | `redmine` では `bare_refs` の当たりも `ClosingHit` にする |
| `ticket_ref_hits` | `core/worker.py` | 新設 | `(title: str, body: str, numbers: Collection[int]) -> tuple[str, ...]` | PR の題と本文の `#<番号>` だけの形と closing keywords を返す（題だけでも止める） |
| `public_text` | `domains/tickets/publish.py` | 新設 | `(text: str, marks: RedmineMarks) -> bool` | 文に、`marks` の Redmine から得た印（設定の `url` のホストとベースパス・`<url>/issues/<番号>`・対象のチケットの題）が 1 つも無いかを返す。`redmine#<番号>` は印に数えない |
| `redmine_marks` | `domains/tickets/publish.py` | 新設 | `(ctx: TicketsContext, numbers: Collection[int]) -> RedmineMarks` | 設定の `url` と、対象のチケットのコピーの題から印を作る。コピーが無い・古いときは `CopyUnavailable`（呼び出し側は「決められない」として止める） |
| `redmine_parts` | `domains/tickets/publish.py` | 新設 | `(main: Path, commits: Sequence[str], ref: str, marks: RedmineMarks) -> tuple[Part, ...]` | push する新しいコミットの 1 つずつについて、下の「Redmine から得た部分の決め方」の規則で部分を抜き出す。送り先の ref 名も部分に入れる（作業の全体のブランチの要約） |
| `publish_targets` | `domains/tickets/publish.py` | 新設 | `(main: Path, op: PublishOp) -> list[PublishTarget]` | 公開の処理が実際に使う宛先から、送り先のリポジトリと ref（か PR・コメント）の組をすべて求める。読み替えの設定とリモートの名前は 1 回ずつ読み、すべての URL の検査に使う |
| `Git.rewrite_rules`・`Git.rewrites_again` | `adapters/git.py` | 新設・変更 | `rewrite_rules() -> RewriteRules`、`rewrites_again(url: str, rules: Optional[RewriteRules] = None) -> bool` | 読み替えの設定（`insteadOf`・`pushInsteadOf`）とリモートの名前を 1 回で読んで返す。`rewrites_again` は `rules` を受ければ git を起動せずに判定し、無ければ今と同じく読む |
| `hold_publish` | `domains/tickets/publish.py` | 新設 | `(main: Path, targets: Sequence[PublishTarget], payload: Mapping[str, Any], held: str, branch: str) -> str` | 入力の全文と、差分から抜き出した Redmine から得た部分に `reject_secrets` を当て、秘密の形があれば書かずに止める。通れば、止めた公開の公開先・置き換えの鍵・入力のすべて・待ちの出どころ（`held`）・作業のブランチを `publish-pending/<待ちの識別子>.json` に書き、置き換えの鍵が同じ古い待ちを消して、待ちの識別子を返す。古い待ちは、待ちごとのロックを取って `publish.jsonl` を読み直し、復旧が済んでいない待ち（「更新と編集の前の本文のハッシュ」の 6 の定義。公開中のまま結果が分からない待ちと、上書きの確認が済んでいない更新と編集の待ち）なら消さずに止める。新規のコメントで置き換えの鍵が同じ待ちが既にあれば、新しい待ちを作らずにその識別子を返す |
| `superseded_ids` | `domains/tickets/publish.py` | 新設 | `(main: Path, op: PublishOp) -> tuple[str, ...]` | 公開を実行する前に、置き換えの鍵が同じ待ちの識別子をすべて読んで返す。後で消してよい待ちは、この時点で確定したものだけである |
| `drop_superseded` | `domains/tickets/publish.py` | 新設 | `(main: Path, ids: Sequence[str]) -> None` | 渡した識別子の待ちと、その質問・回答だけを消す。NDF 自身の push か GitHub への書き込みが成功を返した後にだけ、その処理が公開の前に `superseded_ids` で確定した識別子を渡して呼ぶ（下の「消す時点」の表）。シェルツールの公開の後には呼ばない |
| `publish_question` | `domains/tickets/publish.py` | 新設 | `(main: Path, pending: str, session: str) -> Question` | 公開の待ちから、公開先のすべてと公開する部分を並べた C5 の質問の文を作り、`answers.write_question`（種類 `publish`）で質問のリクエストに待ちの識別子とハッシュを残す |
| `publish_request` | `domains/tickets/publish.py` | 新設 | `(main: Path, rid: str, key: str) -> PublishLine` | 公開の待ちから文と待ちのハッシュを作り直し、`answers.verified_answer` で、待ちのハッシュを含む文のハッシュと回答を照らす。承認なら待ちのハッシュを含む署名つきの承認の行を、見送りなら見送りの行を `publish.jsonl` に足す |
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
2. `launch-answer` の hook は、質問の文のハッシュ（`text_sha`）を含む回答の行に署名して記録する。記録の仕方（hook の変更・`answer_row`・署名）は、計画の作業 13 で作る「公開の承認の回答の記録」の節だけに定め、この節では繰り返さない。この節が使うのは、回答の行が質問の文のハッシュを持つことだけである。質問の文が待ちのハッシュを含むので、回答の署名は待ちのハッシュにも及ぶ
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

**Redmine から得た部分の決め方。** Redmine から得た内容は、要求仕様書の「チケットの要約」の節と、そこから作る値（PR の題・作業の全体のブランチの要約・URL）に限って置く（決定 16）。照合は、この約束を前提に、次の単位で部分を決める。

| 単位 | 部分にするもの |
| --- | --- |
| 要求仕様書（`issues/issue-<番号>-requirements.md`）の「チケットの要約」の節 | そのコミットでの節の全文。節が変わっていないコミットでも、節があれば部分に入れる（承認のハッシュがその全文で決まる） |
| 送り先の ref 名 | 作業の全体のブランチの形（`<branch_prefix><番号>-<要約>`）なら、ref 名の全体 |
| PR の題 | 題の全体 |
| ほかのファイルの差分の行とコミットメッセージ | `public_text` が偽の行（Redmine の URL や対象のチケットの題を含む行）だけ |

この規則では、コードやテストだけを変えるコミット（Redmine の URL も題も含まない）は部分を持たず、承認なしで出る。決められないのは、対象のチケットのコピーが無くて題の印を作れないとき（`CopyUnavailable`）と、あるコミットの要求仕様書を読めないときで、どちらも「Redmine から得た部分があるかを決められない」として承認なしでは出さない（待ちを作って止める）。AI が節の外へ Redmine の内容を言い換えて書いたものは、この規則では見つけられない。それを防ぐのは手順書の約束（節の外に書かない）と、設計の承認ゲートでの人の確かめである。この限界は「人へ残す判断」の C5 の行に含める。

**push で照らす部分には、送り先の ref 名をいつも含める。** 部分は、送り先の ref 名と、送り先にまだ無い新しいコミットの 1 つずつから、`redmine_parts` で抜き出したものである。新しいコミットは `git rev-list <push するコミット> --not <基点>` で並べる。範囲の全体の差分（`<基点>..<push するコミット>`）だけで照らすと、途中のコミットで足して後のコミットで消した内容を見落とす。途中のコミットも送り先に公開されるので、コミットごとに、そのコミットの差分（親との差分）とコミットメッセージを照らす。基点は、照らす時点の送り先の ref の SHA で、送り先に無い ref ではベースブランチの送り先の SHA である。送り先の ref とベースブランチの今の SHA は、push URL ごとに 1 回の `git ls-remote <push URL> <ref>…` でまとめて読む。読んだ結果では、送り先に ref が無いこと（出力にその ref の行が無い）と、読み取りの失敗（終了コードが 0 でない）を分ける。失敗なら、基点を決められないので止める。この読み取りは、下の「送り先の ref の拘束」にも使う。公開の待ちには送り先ごとの基点を保存し、`--run` は保存した基点で部分を計算し直す（下の「push の基点を保存する理由」）。ref 名は、差分が空でも、既存のコミットから新しいブランチを作って push するときでも照らす。作業の全体のブランチの名前（`<branch_prefix><番号>-<要約>`）の要約は Redmine の題から作るので、承認が要る。抜き出した部分が無いとき（送り先の ref 名も含めて Redmine から得たものが無い）だけ、承認なしで通す。

**送り先の ref は、git が実際に更新する ref と同じになるように拘束する。** git は、完全な名前の送り先でも、その名前の ref が送り先に無く、`refname_match` で一致する別名の ref（`refs/heads/refs/heads/<名前>` など）があれば、そちらを更新先に選ぶ（[送り先の解決](https://github.com/git/git/blob/v2.53.0/remote.c#L1187-L1229)）。早送りの push でも同じである。そのため、承認した ref 名と、実際に更新される ref が違いうる。次の 3 か所で拘束し、拘束できないときは公開しない。

| 時点 | 確かめること | 違ったとき |
| --- | --- | --- |
| 照合（hook と NDF 自身の push の直前） | 上の `git ls-remote` には送り先の ref 名をそのまま渡すので、git は名前の末尾が一致する ref をすべて返す。返った ref のうち、送り先の ref と違う名前で、`refname_match` が送り先の名前に一致するもの（別名）が無いこと。読み取りは基点と同じ 1 回で、増えない | 更新先を拘束できないので止める。待ちは作らない（`hold=False`）。停止理由に別名の ref を示す |
| `--run` の push の直前 | 基点の確かめで読む同じ `git ls-remote` の結果で、別名が無いこと | 公開せずに止める |
| `--run` の push の後 | `--porcelain` を付けた push の出力が示す更新先の ref が、承認した ref と同じこと | 「公開済み」とせず、承認していない ref へ送ったことと、その ref を出して止める。戻すかは利用者が決める |

照合と push の間に別名の ref が作られる場合は、シェルツールの push では防げない（hook は push の後に動かない）。`--run` では push の後の確かめで見つける。別名の ref は、完全な名前の ref を名前に含む ref で、ふだんの作業では作られない。

**ref の削除は、送る SHA を持たない操作として扱う。** 削除では送るコミットが無いので、部分は送り先の ref 名だけにし、コミットの範囲と基点は計算しない。削除は履歴を書き換える push なので、Redmine の題を含むブランチを消す push は、下の「Redmine から得た部分を含む、履歴を書き換える push」のとおり止めて、利用者が端末で打つ。

**止めた公開は、そのまま再現できる形で保存する。ただし、URL・秘密・履歴を書き換える指定は保存しない。** 照合が通らないとき、止めた側（hook か NDF 自身の公開の直前）は、公開の待ちを `publish-pending/<待ちの識別子>.json`（状態ディレクトリの `tickets/<所有者>/<リポジトリ>/`、`0600`）に書く。公開の待ちは、公開先の組の全体、置き換えの鍵、送り出す予定の入力のすべて、待ちの出どころ（`held`）、待ちを作った作業のブランチを持つ。

**入力の全文は、保存する前に秘密の形を検査する。** `hold_publish` は、PR の題と本文、コメントの本文、push するコミットメッセージと、差分から抜き出した Redmine から得た部分に、`answers.reject_secrets` を当てる。当たれば待ちを書かずに止め、停止理由には当たった項目の名前（`pr.body` など）だけを出す。値は、停止理由にも質問にも出さない。下書きに混ざったトークンが、まだ GitHub に出ていなくても、待ちのファイルと承認の質問を通じて会話に平文で残るためである。利用者は、秘密を除いてから公開を打ち直す。待ちのファイルは書いた後にも変えられるので、`publish_question` も、質問の文を返す前と端末に表示する前に、組み立てた文の全体（差分から抜き出した部分と、待ちから読み直した値を含む）に同じ検査を当てる。当たれば、項目の名前だけを出して質問を返さずに止める。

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

**承認の記録と照合の流れは、`answers.py` の部品を使う。**

1. `ndf tickets publish --question <待ちの識別子>` は、公開の待ちから `publish_question` で区分 `ndf-ask:redline:C5` の質問を `gate` で返す。質問の文には、公開先のすべて（送り先のリポジトリと ref の組）、Redmine から得た部分の全文、PR の題と本文の全文、コメントの本文の全文を載せる。全文は参照先へのリンクで代えない。利用者が見た文面と、承認の行が結び付く文面を同じにするためである。push では差分の全体は載せず、送るコミットの範囲と、差分を見るコマンド（`git diff <基点>..<SHA>`）を添える。差分のうち Redmine から得た部分は全文を載せる。質問のリクエストには、待ちの識別子と待ちのハッシュを残す
   - 質問の文が、質問の長さの上限（`answers.QUESTION_LIMIT`）を超えるときは、切り詰めて問わない。質問を返さず、利用者が端末で `ndf tickets publish --question <待ちの識別子>` を打つよう求める停止理由を返す。端末（標準入力と標準エラーが tty）で打たれたときは、端末に質問の文の全文と、その質問の文のハッシュを表示する。`confirm_terminal` は、承認者の名前と、表示した質問の文のハッシュの先頭 8 文字を照らす。一致すれば、表示した質問の文に含まれる待ちの識別子と待ちのハッシュを入れて、`publish_request` と同じ承認の行（承認の経路は `terminal`）を署名して足す。質問の文が待ちのハッシュを含むので、利用者が打った値は待ちの入力の全体に結び付く。そのため、長い PR やコメントでも、利用者は全文を読み、同じ入力に承認を結び付けられる
2. 利用者の回答は、`launch-answer` の hook が `answers/<リクエストの識別子>.jsonl` に署名つきで記録する（tickets の質問への回答と同じ。「回答の記録」）。質問の文が待ちの識別子と待ちのハッシュを含むので、回答の署名はそれにも及ぶ
3. `ndf tickets publish --request <ID>` は `publish_request` で、公開の待ちから文と待ちのハッシュを作り直し、文のハッシュで回答を照らす。承認なら `publish.jsonl` に、承認のハッシュ・待ちの識別子・待ちのハッシュ・承認者・時刻・使ったリクエストの識別子を持つ承認の行を、API キーで署名して足す。見送りなら、同じ値を持つ見送りの行を署名して足し、公開の待ちとその質問・回答を消す
4. 公開を打ち直すと、`publish_check` が承認のハッシュで承認の行を探す。同じ承認のハッシュの最後の行が見送りなら、承認は無いものとして止める。公開先か Redmine から得た部分が変わっていれば一致しないので、もう一度止まる

**見送りの行を残すのは、見送った公開を古い承認で通さないためである。** キーを持たないプロセスは、承認済みの公開先と部分でも待ちを作って止まる。利用者がその待ちを見送った後に、キーを持つ会話から同じ公開を打ち直すと、見送りの記録が無ければ前の承認で通ってしまう。後で同じ承認のハッシュをもう一度承認すれば、その承認の行が最後の行になるので、また通る。

**`--run` は、待ちごとの排他の中で、公開の結果を記録してから公開の待ちを消す。** 公開の結果を `publish.jsonl` に残すのは、同じ承認でどのコミット・PR・コメントを出したかを後からたどるためと、途中で止まった `--run` の打ち直しで 2 回出さないためである。同じ待ちに `--run` を 2 つの端末で打っても 1 回だけ出すため、`--run` は次の順で進める。

1. 待ちごとのロック（`publish-pending/<待ちの識別子>.lock`。`locks.append` の秒まで待つ）を取る。取れなければ、ほかの `--run` が進めていると出して止める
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

**承認の署名を確かめられるのは、キーを持つプロセスだけである。そのため、キーを持たないプロセスの公開は、キーを持つ前景のコマンドに任せる。** NDF が起動した AI・レーン・前景のコマンドの子は、承認の行の署名を確かめられない。署名を確かめずに承認の行を信じると、キーを読まずに書いた偽の行でも公開が通ってしまう（設計書の「承認とキーで防げる範囲」）。そこで、キーを持たないプロセスで照合が必要な公開（Redmine から得た部分がある公開）は、承認の行があってもその場では出さず、`held: "keyless"` の公開の待ちを書いて止まる。停止理由には `ndf tickets publish --run <待ちの識別子>` を出す。ただし、Redmine から得た部分を含む履歴を書き換える push は、待ちを作らず、前景の会話でも AI からは打たないので、利用者が自分の端末で打つ案内を出す。キーを持つ前景のコマンドで `--run` を打つと、上の順で公開する。承認の行が無いか、公開先か Redmine から得た部分が承認と違えば、出さずに `--question` の手順を案内する。Redmine から得た部分が無い公開（コードの push など）は照合が要らないので、キーを持たないプロセスでもそのまま出せる。止まった公開は、呼び出し元のキーを持つ会話が `--run` を打って再開する（設計書の「キーの有無と読み書き」）。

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
| `publish_question`・`publish_request` | `domains/tickets/answers.py` の `write_question`・`verified_answer`・`sign` | この詳細設計 | 使う。種類 `publish` の質問として回答の記録を通す |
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
| `redmine_parts` | コードとテストだけを変えるコミットは部分を持たない（`sprint/` か NDF の接頭辞のブランチへの、承認の前の push が通る） | 「チケットの要約」の節を持つコミットは、節を変えていなくても節の全文が部分に入る | 1 つ目のコミットでチケットの題を足し、2 つ目で消した 2 コミットの push は、範囲の全体の差分が空でも止まる。コピーが無く題の印を作れないと、決められないとして止まる |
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


## 設定と表・手順書

満たす決定: 決定 6・8・15、受け入れ条件 3・15・18

この構成要素は関数を持たない。足す行と項目は次のとおりで、どれも設計書の「入出力のコントラクト」が中身を持つ。

| ファイル | 足すもの |
| --- | --- |
| `contracts/schemas/ndf-settings/project.schema.json`・`skills/development-workflow/schemas/project.schema.json` | `issues.redmine`（`url`・`project`・`statuses`・`branch_prefix`） |
| `contracts/domains/env.json` | `REDMINE_API_KEY`（`secret: true`） |
| `contracts/domains/entrypoints.json`・`docs/contracts/commands.md` | `ndf tickets` のサブコマンド（`show`・`search`・`create`・`note`・`status`・`publish`） |
| `contracts/domains/ndf-files.json` | `tickets-root` |
| `contracts/hooks/guards.json` | `tickets-publish`（`PreToolUse` だけ、シェルツール。待ちは消さない） |
| `contracts/schemas/io/tickets.args.schema.json`・`tickets.result.schema.json` | 引数と結果の形、`create`・`note` の内容の形、NDF が起動した AI が返す書き込みの案の形 |
| `contracts/schemas/io/progress.args.schema.json`・`worktree.args.schema.json` | チケットを指す書き方・`--ticket`・`--summary` |
| `contracts/limits/redmine.request.json` | 時間の上限・コピーの期限・探索のページの上限 |
| `contracts/data/ndf-common-principles.md` | C8 の行の改訂（決定 6） |
| `skills/development-workflow/references/redmine.md` と各 Skill | `redmine` の手順の参照 1 本と、各 Skill からの 1 行。キーを入れて起動した会話で工程を進めること、`ndf relay run`・並列開発計画のレーン・Factory では工程を通せないことを書く |

### 単体テストの観点

| 対象 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| スキーマ | 設計書の例の設定が通る | — | 必須の項目の欠けで落ちる |
| `guards.json` | `tickets-publish` がシェルツールに掛かる | — | — |
| 承認ゲート | 定義が 2 つのまま（受け入れ条件 18） | — | — |
