# development-workflow: Redmine のチケットを指して、GitHub の Issue を作らずに工程を通せる、の詳細設計（#5418）

元の設計書: [issue-5418-design.md](./issue-5418-design.md) 。決定の番号と受け入れ条件の番号は、設計書と[要求仕様書](./issue-5418-requirements.md)のものである。設計書の「写し」「版」は、この文書では「コピー」「バージョン」と書く。

## モジュールマップ

パスは、断りが無ければ `plugins/ndf/` からの相対である。`*` は新設する。

```text
src/ndf/
├── contracts/    child_env.py*、worker_paths.py、worker_paths_open.py
├── adapters/     redmine.py*
├── core/         tracker_decide.py*、tracker.py*、ticket_copy.py*、issue_body.py、places.py
│                 publish_decide.py*、publish_ledger.py*、publish.py*
├── progress/     stage_prepare.py*、ticket_gate.py*、publish_gate.py*
└── domains/      backlog/tickets_cli.py*、records/close_ticket.py*、hooks/guards/publish.py*
contracts/        limits/redmine.read.json*
skills/           development-workflow/references/redmine.md*
```

依存の向き: 層は下から `contracts`・`adapters`・`core`・`progress`・`domains` の順に重なる。今の規則（`src/ndf/checks/rules.json` の `structure.layers`）のとおり、上の層だけが下の層を import する。名前が `_decide` で終わるモジュールは、ファイル・時刻・外部コマンドと `ndf.adapters` を import しない。`core` は承認ゲートの質問を作れない。そのため `core/publish.py` は「送った」か「承認が要る」かを返すだけにし、質問は `progress/publish_gate.py` が作る。

分け方の理由:

- 決定 2・決定 9: 管理先の判定のうち文字列だけで決まるものは `tracker_decide.py` に置く。`domains/worktree/merged_decide.py` のような判断のモジュールからも呼ぶためである
- 公開の照合は、範囲とバージョンの判断（`publish_decide.py`）、台帳の読み書き（`publish_ledger.py`）、Git の起動と送信（`publish.py`）に分ける。判断は Git を起動せずにテストする
- 行数の安全網（1,000 行）に近いファイルには、呼び出しの行だけを足す
  - 当たるのは `progress/run.py`・`adapters/git.py`・`domains/release/assemble.py`・`progress/units_invoke.py`・`core/worker.py`・`progress/command.py`・`progress/invoke.py` である
  - `progress/run.py` の `_prepare` は `progress/stage_prepare.py` へ移し、足す分の行を空ける
- 設計書の「管理先の部品」は、この詳細設計では `tracker_decide.py` と `tracker.py` の 2 つである

### 新設するファイル

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数（すべて新設） |
| --- | --- | --- | --- | --- | --- |
| `src/ndf/contracts/child_env.py` | 新設 | 子のプロセスへ渡す環境を組み立てる | `contracts.facts` | モジュール | `build` |
| `src/ndf/adapters/redmine.py` | 新設 | チケット 1 件を GET で読む | `adapters.http` | `TicketText`・`RedmineError` | `read_issue` |
| `src/ndf/core/tracker_decide.py` | 新設 | 指定・参照・ブランチ名・URL・管理先の識別の判断 | 標準ライブラリ | `TrackerError` | `declared_of`・`kind_of`・`redmine_settings`・`identity`・`identity_error`・`ref`・`resolve`・`refs_in`・`is_work_branch`・`branch_name`・`ticket_page`・`new_page` |
| `src/ndf/core/tracker.py` | 新設 | 設定を読み、管理先ごとの読み取りと記録の保存先を返す | `tracker_decide`・`adapters.redmine`・`issue_body` | `Tracker`・`GitHubTracker`・`RedmineTracker` | `load`・`text`・`records`・`url`・`require_same` |
| `src/ndf/core/ticket_copy.py` | 新設 | 試行の中のコピーを読み書きする | `contracts.worker_paths` | モジュール | `read`・`write`・`fetch_once`・`clear` |
| `src/ndf/core/publish_decide.py` | 新設 | 公開の対象と未承認のバージョンを決める | 標準ライブラリ | `Version`・`Plan` | `parse_raw_log`・`is_target`・`versions`・`unapproved`・`plain_push`・`gh_write_refusal` |
| `src/ndf/core/publish_ledger.py` | 新設 | 公開の台帳を読み書きする | `worker_paths`・`places` | `Ledger`・`LedgerError` | `exists`・`load`・`update`・`ensure`・`record_presented`・`record_answer`・`record_sent` |
| `src/ndf/core/publish.py` | 新設 | 送り先を固定して照合し、送る | `publish_decide`・`publish_ledger`・`adapters.git_remote`・`adapters.git_isolated` | `Request`・`Remote`・`Sent`・`Waiting`・`PublishError` | `enforced`・`locate`・`prepare`・`send` |
| `src/ndf/progress/stage_prepare.py` | 新設 | 工程の入力を用意し、足りないチケットを前景で読み足す | `issue_values`・`ticket_copy` | モジュール | `prepare`（`run._prepare` の移動）・`record_missing`・`refill`・`current_copy_dir`・`after_step` |
| `src/ndf/progress/ticket_gate.py` | 新設 | 工程の定義に無い質問を作り、回答を記録して引く | `progress.store`・`progress.gate.asking`・`publish_ledger` | `Ask`・`Answered` | `open_question`・`answer`・`answered`・`machine_for_branch` |
| `src/ndf/progress/publish_gate.py` | 新設 | 照合付きの送信を呼び、承認が要れば質問を作る | `core.publish`・`ticket_gate` | `PublishWaiting` | `send_or_ask` |
| `src/ndf/domains/backlog/tickets_cli.py` | 新設 | `ndf issues` の 7 つのサブコマンド | `core.tracker`・`progress.*` | モジュール | `add_parsers`・`cmd_resolve`・`cmd_show`・`cmd_draft`・`cmd_branch`・`cmd_merge`・`cmd_done`・`cmd_publish` |
| `src/ndf/domains/records/close_ticket.py` | 新設 | `redmine` の完了の判定を反映の文面と質問にする | `close_decide`・`core.tracker`・`ticket_gate` | モジュール | `close_one`・`close_many`・`ticket_write` |
| `src/ndf/domains/hooks/guards/publish.py` | 新設 | AI が打つ GitHub への内容の書き込みを止める | `publish_decide`・`publish_ledger` | モジュール | `check` |
| `contracts/limits/redmine.read.json` | 新設 | 読み取り 1 回の時間の上限（30 秒） | — | — | — |
| `skills/development-workflow/references/redmine.md` | 新設 | `redmine` の手順を 1 本にまとめる | — | — | — |

### 変更するファイル

括弧の中は変更する関数かキーで、`新` は新設する関数である。`src/ndf/` を省いて書く。`contracts/`・`skills/`・`docs/` で始まる `.json`・`.md` は `plugins/ndf/` からの相対である。

| 小見出し | 変更するパス |
| --- | --- |
| 本文の保存先とチケット記録 | `core/issue_body.py`（`LocalBodies` 新）、`core/places.py`（`prepare_tickets` 新）、`contracts/worker_paths.py`（`read_file`）、`contracts/worker_paths_open.py`（`check_private` 新） |
| `ndf issues` | `domains/backlog/cli.py`（`build_parser`・`run`・`cmd_due`） |
| 質問と回答 | `progress/gate/entry.py`（`_cmd_give`・`parser`・`_cmd_work`）、`progress/plan/cli.py`（`_cmd_request_answer`）、`progress/plan/cli_parser.py`（`answer` の引数）、`contracts/facts/answers.json`、`contracts/schemas/result.schema.json`、`contracts/workflow/progress.json` |
| 工程の記録 | `progress/records.py`（`sync_records`・`_targets`・`pr_section`・`pr_tables`・`failure_summary`） |
| 工程の差し込みとコピー | `progress/issue_values.py`（`issue_values`・`requirements_refs`・`representative` 新・`work_branch_error` 新）、`progress/invoke.py`（`_prepared`・`plan_failure`）、`progress/run.py`（`_prepare` の移動・`_resume`・`launch_worker`・出力の検査）、`progress/command.py`（`_cmd_new`・`_prepare_new`）、`progress/units_invoke.py`（単位の値の組み立て）、`contracts/workflow/context.schema.json` |
| 受け入れ条件の確認 | `core/plan/cli.py`（`_criteria_counts`）、`progress/units_criteria.py`、`domains/loop/acceptance.py`、`domains/loop/acceptance_release.py`（`prune`）、`domains/release/acceptance_prune.py`（`prune_one`）、`domains/release/acceptance_record.py`（`read_map_of` 新）、`domains/materials/cli.py`（`_body_reader`） |
| 完了の判定 | `domains/records/cli.py`（`_close_check`）、`domains/records/close_release.py`、`domains/records/cleanup_stage.py`、`domains/release/record_read.py`、`core/release_record.py`（`Record`・`as_json`・`parse_record_json`）、`domains/release/record.py`、`domains/release/record_unversioned.py`、`domains/release/acceptance_record.py`（`build_map`・`record_acceptance`） |
| 要求仕様書の読み取り | `core/issue_docs.py`（`origin_issues`）、`core/requirements_decide.py`（`parse_doc`）、`core/requirements_docs.py`、`core/requirements_history.py`、`domains/records/requirements_cmd.py` |
| Pull Request とコミットの参照 | `core/run_trailer_decide.py`、`core/worker.py`、`contracts/worker/kinds.json`、`contracts/templates/pr.json`、`domains/release/acceptance_record.py`（`referenced_issues`） |
| 作業ブランチの判定 | `progress/units_guard.py`、`progress/units_cli.py`、`domains/worktree/merged_decide.py`、`domains/worktree/cleanup.py`、`domains/release/process_pulls.py`、`progress/gate/finishing.py`（`_read_stage_output`） |
| GitHub の Issue の一覧 | `progress/plan/idle.py`、`progress/plan/report.py`（`read_github`）、`core/refs/__init__.py`（`closing_prs`） |
| cross-review の残した指摘 | `domains/crossreview/leftover.py`（`primary_of`）、`domains/crossreview/cli_report.py` |
| 公開の照合 | `adapters/git_remote.py`（読み替えの判定の関数 新） |
| 照合して送る経路 | `contracts/hooks/guards.json`、`contracts/schemas/io/` の `cross-review`・`refactor`・`release-steps`・`document-rebuild` の `.result.schema.json`（`metrics.gate`）、`core/plan/steps.py`（`_launch`・`_probe`・`outcome_of`）、`core/plan/transition_decide.py`（`_after_gate`・`_finish`・`StepState`）、`core/plan/runner.py`（`_result_of`・終わりの状態の保存）、`domains/crossreview/push.py`・`fixer.py`・`cli.py`、`progress/units_sync.py`（`_tip` の呼び出し・`_tip_after_checks`・`_check_outgoing`・`_push_documents`）、`progress/units_invoke.py`（`_push_sprint`）、`domains/release/assemble.py`・`cli.py`、`domains/crossrefactor/local_gate.py`・`final_gate.py`・`cli.py`、`domains/docrebuild/gate.py`（`_push_head`・`push_fixed`・`resume_push` 新）・`cli.py` |
| 公開の承認の流用と登録 | `progress/design_record.py`（`public_approval` 新）、`progress/gate/asking.py`（`material`）、`progress/run_view.py`（`choose_phase`） |
| 設定と表 | `contracts/domains/env.json`・`locations.json`・`ndf-files.json`、`contracts/schemas/ndf-settings/project.schema.json`、`skills/development-workflow/schemas/project.schema.json`、`docs/contracts/commands.md`・`env.md`・`files.md`・`ndf-settings.md` |
| 手順書 | `skills/` の `SKILL.md`・`references/`（設計書の「設計の結果」の一覧） |

子のプロセスの環境だけを直すファイルは、小見出し「子のプロセスの環境」の一覧にある。テストのファイルは設計書の「設計の結果」にある。

## 管理先の部品

満たす決定: 決定 1・2・4・8・9・10、受け入れ条件 1・7・9・11・13

分け方の理由: 文字列と設定の値だけで決まる判断と、ファイル・HTTP を扱う処理を分ける。呼び出し側が種類の分岐を持たないように、`Tracker` の 2 つの実装が同じメソッドを持つ（決定 2）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `declared_of` | `core/tracker_decide.py` | 新設 | `(primary: object) -> Optional[str]` | 設定に書かれた値をそのまま返す。未設定・空・文字列でない値・`unknown` は `None` |
| `kind_of` | 同上 | 新設 | `(primary: object) -> str` | 工程の経路を選ぶための既定値。`"redmine"` だけを `redmine`、ほかの値と未設定を `github` にする |
| `redmine_settings` | 同上 | 新設 | `(issues: object) -> tuple[str, Optional[str]]` | 正規化した URL と `project` を返す |
| `identity` | 同上 | 新設 | `(kind: str, url: Optional[str]) -> str` | `github` か `redmine <URL>` を作る |
| `identity_error` | 同上 | 新設 | `(recorded: Optional[str], current: str, numbers: Sequence[int]) -> Optional[str]` | 設計書の「管理先の切り替え」の表で止める理由を返す |
| `ref` | 同上 | 新設 | `(kind: str, number: int) -> str` | `#12` か `redmine#12` を返す |
| `resolve` | 同上 | 新設 | `(specs: Sequence[str], primary: object) -> list[int]` | 受理表で検証し、重複の無い番号を返す |
| `refs_in` | 同上 | 新設 | `(body: str, kind: str) -> tuple[int, ...]` | 本文の `Refs` の行の番号を、管理先の形だけ読む |
| `is_work_branch` | 同上 | 新設 | `(name: str, kind: str) -> bool` | スプリントと単位のブランチを見分ける |
| `branch_name` | 同上 | 新設 | `(number: int, summary: str) -> str` | `feature/<番号>-<要約>` を作る |
| `ticket_page`・`new_page` | 同上 | 新設 | `(url: str, number: int) -> str`・`(url: str, project: str) -> str` | チケットのページと新規作成のページの URL を作る |
| `load` | `core/tracker.py` | 新設 | `(cwd: Path) -> Tracker` | メインディレクトリの `.ndf/project.json` から実装を選ぶ |
| `Tracker.text` | 同上 | 新設 | `(number: int, env: Mapping[str, str]) -> TicketText` | 題と本文を読む |
| `Tracker.records` | 同上 | 新設 | `() -> BodyStore` | NDF の記録の保存先を返す |
| `Tracker.url` | 同上 | 新設 | `(number: int) -> str` | 課題のページの URL を返す |
| `require_same` | 同上 | 新設 | `(tracker: Tracker, recorded: Optional[str], numbers: Sequence[int]) -> None` | 記録の `tracker` が今の設定と違えば止める |

- `load`
  - 事後条件: `redmine` のとき `url` は `https` の正規化済みの値である。`Tracker.declared` は `declared_of` の値で、`Tracker.kind` は `kind_of` の値である
  - 副作用: 設定のファイルを 1 回読む
- `declared` と `kind` の使い分け: `kind` は、番号を GitHub と Redmine のどちらで読むかを選ぶためだけに使う。GitHub へ書き込むかの許可（cross-review の起票など）は `declared` で決め、設定に `github` と明記されたときだけ許可する。未設定・`unknown`・`markdown` は `kind` が `github` でも許可しない（今の `_filing_target` の振る舞いを保つ）
- `Tracker.text`
  - 事前条件: `redmine` では、呼ぶ側が前景のプロセスかコピーの無いコマンドである
  - 副作用: Redmine へ GET を 1 回送る（GitHub の実装は今の `issue_text` の読み取り）
- `Tracker.records`: `redmine` は `.ndf/tickets/` を用意する。GitHub は今の `GitHubBodies` を返す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `load` | URL が無い・`https` でない | 設定 | `redmine_settings` | 呼び出し元へ返す | `stopped`（`precondition`）。`issues.redmine.url` を示す | 設定を直して打ち直せる |
| `load` | 設定が無い・壊れている | ファイル | `load` | 既定値（`github`）で続ける | 今と同じ | — |
| `resolve` | 受理表で停止 | 利用者の入力 | `resolve` | 呼び出し元へ返す | `stopped`（`invalid`）。正しい書き方を示す | 打ち直せる |
| `branch_name` | 要約の形が違う・50 字超 | 利用者の入力 | `branch_name` | 呼び出し元へ返す | `stopped`（`invalid`） | 打ち直せる |
| `Tracker.text` | キーが無い | 環境変数 | `RedmineTracker.text` | 送らずに止める | `precondition`。`REDMINE_API_KEY` を示す | 打ち直せる |
| `Tracker.text` | `REDMINE_URL` が無いか設定と違う | 環境変数 | 同上 | 送らずに止める | `precondition`。2 つの名前と設定の側の URL だけを示す | 打ち直せる |
| `Tracker.text` | 読み取りの失敗 | `RedmineError` | 同上 | 呼び出し元へ返す | 設計書の「Redmine の読み取りの失敗」の表の文 | 打ち直せる |
| `Tracker.records` | 保存先の権限が違う | ファイル | `places.prepare_tickets` | 読み書きせず止める | `precondition`。パスと条件 | 人が権限を直した後に打ち直す |
| `require_same` | 管理先の食い違い | 設定の切り替え | `identity_error` | 止める | `refused`。記録の管理先・今の管理先・番号 | 設定を戻すか、始め直す |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `resolve` | `redmine` × すべて `redmine#N` | 番号を返す |
| `resolve` | `redmine` × `#N` か `N` を 1 つでも含む | 停止し、`redmine#N` の形を示す |
| `resolve` | `redmine` 以外 × すべて `#N` か `N` | 番号を返す |
| `resolve` | `redmine` 以外 × `redmine#N` を含む | 停止し、このリポジトリの管理先を示す |
| `is_work_branch` | 名前が `sprint/` で始まる | 真（どの管理先でも） |
| `is_work_branch` | `redmine` × `^feature/[1-9][0-9]*-[a-z0-9]+(-[a-z0-9]+)*$` | 真。単位のブランチの `-u13-1a2b3c4d` もこの形に当たる |
| `is_work_branch` | ほか | 偽 |

接頭辞 `sprint/` は、今の `progress.model.branch_prefix("sprint")` の値を呼ぶ側から受けない。同じ契約の表 `workflow/progress.json` の `branch_prefixes` から読む。値の保存先を 2 か所にしないためである。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Tracker(kind, declared, url, project, main)` | 型 | `core/tracker.py` | — |
| `TrackerError(cause, detail)` | 例外 | `core/tracker_decide.py` | — |
| 要約の長さの上限 | 定数 | `core/tracker_decide.py` | 50 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `load`・`declared_of`・`kind_of` | `crossreview/leftover.primary_of` | `grep -rn "issues.primary\|primary_of" src/ndf` | 読み方を `load` へ移す。`primary_of` は `Tracker.declared` を返し、`kind` は使わない（起票の許可は明記された `github` だけ） |
| `resolve`・`ref`・`refs_in` | `release/acceptance_record._REFS`・`_NUMBER` | `grep -rn "Refs \|#(\[1-9\]" src/ndf` | 正規表現は管理先ごとの形が要るので `tracker_decide` に置き、2 か所から呼ぶ |
| `is_work_branch`・`branch_name` | `progress/model.branch_prefix`・`release/names_decide` | `grep -rn "branch_prefix(" src/ndf` | 接頭辞の表は使う。`feature/` の形は新しい |
| `identity`・`identity_error`・`require_same` | `internal` の形式のバージョンの比較 | `grep -rn "tracker" src/ndf` | 該当する処理が無い |
| `redmine_settings`・`ticket_page`・`new_page` | `github_pulls.pr_url` | `grep -rn "def .*_url" src/ndf` | GitHub の URL 専用なので使わない |
| `Tracker.text`・`records`・`url` | `adapters/github.GitHub.issue_text`・`issue_body.GitHubBodies` | コードを読んだ | `GitHubTracker` が使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `resolve` | 管理先ごとの受ける形 | 指定なし・同じ番号の重複 | 混在・`redmine#0`・`#12`（`redmine`） |
| `redmine_settings` | サブディレクトリの URL | 末尾の `/` | `http://`・URL なし |
| `is_work_branch` | `sprint/…`・`feature/12-x`・単位 | `feature/12-`・`feature/x` | `github` で `feature/12-x` は偽 |
| `Tracker.text` | GET 1 回で題と本文 | 本文が空 | キーなし・`REDMINE_URL` の不一致では GET 0 回 |
| `require_same` | 同じ識別 | `tracker` の無い記録 × `github` | URL だけが違う・`tracker` の無い記録 × `redmine` |

## Redmine のアダプター

満たす決定: 決定 3・4、受け入れ条件 3・8・9・12

分け方の理由: 書き込みの経路が無いことをコードで示すために、公開する関数を `read_issue` の 1 つにする（決定 3）。設定と環境変数は読まず、引数で受ける。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `read_issue` | `adapters/redmine.py` | 新設 | `(base_url: str, number: int, key: str, timeout: float, *, transport: Optional[httpx.BaseTransport] = None) -> TicketText` | `GET <base_url>/issues/<番号>.json` を 1 回送る |

- `read_issue`
  - 事後条件: `TicketText(subject: str, description: str, project: int)` を返す。`description` が無ければ空文字列
  - 副作用: GET を 1 回。キーはヘッダー `X-Redmine-API-Key` だけに入れる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_issue` | 状態 0 | 時間切れ・接続・1 MiB 超 | `request_json` の戻り | `RedmineError(0, number)` | 原因を断定せず、秒と 1 MiB を示す | 打ち直せる |
| `read_issue` | 401 | キー | 状態 | `RedmineError(401, number)` | 「認証に失敗」 | キーを直して打ち直す |
| `read_issue` | 200 以外 | 権限・不在・転送 | 状態 | `RedmineError(状態, number)` | HTTP の状態と番号 | 打ち直せる |
| `read_issue` | 200 で形が違う | 応答 | `issue.subject`・`issue.project.id` の型 | `RedmineError(200, number)` | 「応答の形が違う」 | — |

`RedmineError` は状態と番号だけを持ち、ヘッダー・応答の本文・元の例外を持たない（不変条件 I3）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read_issue` | `adapters/http.request_json`・`RequestOptions(transport=…)` | `adapters/http.py` を読んだ | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_issue` | GET の 1 回、ヘッダー、サブディレクトリ | `description` が無い | 0・401・404・302・形の違う 200。どの例外の文にもキーが無い |

## 本文の保存先とチケット記録

満たす決定: 決定 2・5、受け入れ条件 3・8、不変条件 I1・I3

分け方の理由: 今の `issue_body.rewrite` のロックと読み直しをそのまま使うために、チケット記録を `BodyStore` の実装にする。記述子を基準にした読み書きは今の `worker_paths` にあるので、足すのは読み取り権限の確かめだけにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `LocalBodies.read` | `core/issue_body.py` | 新設 | `(number: int) -> str` | 記録を読む。無ければ管理先の行だけの本文を返す |
| `LocalBodies.read_many` | 同上 | 新設 | `(numbers: Iterable[int]) -> dict[int, Optional[str]]` | `GitHubBodies` と同じ形で返す |
| `LocalBodies.write` | 同上 | 新設 | `(number: int, body: str) -> None` | 一時ファイルから置き換える |
| `LocalBodies.remove_if` | 同上 | 新設 | `(number: int, accept: Callable[[str], bool], locks: BodyLocks) -> bool` | ロックの中で読み直したファイル全体を `accept` に渡し、真のときだけ消す |
| `prepare_tickets` | `core/places.py` | 新設 | `(cwd: Path) -> Path` | `.ndf/tickets/` を 0700 で作り、`*` の `.gitignore` を置く |
| `check_private` | `contracts/worker_paths_open.py` | 新設 | `(wd: WorkDir) -> None` | 持ち主が自分で、グループとほかに権限が無いことを確かめる |
| `read_file` | `contracts/worker_paths.py` | 変更 | `(wd, name, *, owned: bool = False, private: bool = False) -> Optional[str]` | `private` ならグループとほかの読み取りも拒む |

- `LocalBodies.write`
  - 事後条件: ファイルは 0600 で、1 行目は `<!-- ndf-tracker: redmine <URL> -->`
  - 副作用: `worker_paths.write_file(owner_only=True)` で書く
- `LocalBodies.remove_if`: 副作用はファイルの削除（`worker_paths.remove_file`）。通常の削除では、呼ぶ側が「ファイル全体の SHA-256 が提示のハッシュと同じ」を `accept` に渡す。まとめ用のチケットの最後の削除で渡す判定は「完了の判定」にある
- `prepare_tickets`: 副作用はディレクトリと `.gitignore` の作成。権限は直さない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `LocalBodies.read` | リンク・持ち主や権限が違う | ファイル | `read_file(owned=True, private=True)` | `TicketStoreError` | `precondition`。パスと条件 | 直した後に打ち直せる |
| `LocalBodies.read` | 管理先の行が今の設定と違う | 切り替え | 1 行目の比較 | `TicketStoreError` | `refused` | 設定を戻す |
| `LocalBodies.write` | 書けない | ディスク・権限 | `write_file` | `TicketStoreError` | `precondition` | 置き換え前なら元の中身が残る |
| `LocalBodies.remove_if` | `accept` が偽（SHA-256 が違うなど） | 提示の後の書き足し | ロックの中の読み直し | 偽を返す | 呼び出し元が `kept` に載せる | 記録は残る |
| `prepare_tickets` | 既存の保存先がリンクか権限違い | ファイル | `check_private` | `PlaceError` | `precondition` | 直した後に打ち直せる |

`TicketStoreError` は `OSError` の下位にする。今 `GitHubError`・`Timeout`・`LockError` を受けて失敗の項目にしている呼び出し（`sync_records`・`record_issue`・確認の記録）は、受ける型にこれを足す。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 別の worktree の進捗の同期と確認の記録 | `.ndf/tickets/<番号>.md` | 今の `BodyLocks`（番号ごと） | 同じ入力は同じ本文。置き換えは 1 回なので半端な中身が残らない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `LocalBodies.read`・`read_many`・`write`・`remove_if` | `worker_paths.read_file`・`write_file`・`remove_file`、`issue_body.rewrite` | コードを読んだ | 使う |
| `prepare_tickets` | `places.prepare`・`_add_ignore_line`（`.ndf/closing/`） | `grep -n "def prepare\|_add_ignore" core/places.py` | 使う |
| `check_private` | `worker_paths_open.check_unshared` | docstring を読んだ | 書き込みの差し替えだけを見るので、読み取りの検査を足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `LocalBodies.write` | 0600・0700、2 つの書き込み元の行が残る | 記録が無い番号 | リンク・グループが読めるファイル・管理先の違う行 |
| `LocalBodies.remove_if` | 同じ SHA-256 で消える | 記録が無い | 書き足した後は残る。`まとめ:` の行だけを足した後も残る |
| `prepare_tickets` | `.gitignore` が `*` | 2 回目の呼び出し | 0755 の既存のディレクトリ |

## `ndf issues`

満たす決定: 決定 5・6・8・12、受け入れ条件 1・5・6・7

分け方の理由: 足すサブコマンドは棚卸しと責務が違うので `tickets_cli.py` に置き、`cli.py` はパーサーの登録と、棚卸しを `redmine` で断る分岐だけを持つ。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `add_parsers` | `domains/backlog/tickets_cli.py` | 新設 | `(sub, common) -> None` | 7 つのサブコマンドを登録する |
| `cmd_resolve`・`cmd_branch` | 同上 | 新設 | `(a: Namespace) -> dict` | 指定の検証と、ブランチ名の組み立て |
| `cmd_show` | 同上 | 新設 | `(a: Namespace) -> dict` | コピーか GET で題と本文を返す |
| `cmd_draft` | 同上 | 新設 | `(a: Namespace) -> dict` | 反映の文面を `gate` で返す |
| `cmd_merge` | 同上 | 新設 | `(a: Namespace) -> dict` | まとめ用のチケットへ対象を入れ替える |
| `cmd_done` | 同上 | 新設 | `(a: Namespace) -> dict` | 回答のあった番号の記録を片付ける |
| `cmd_publish` | 同上 | 新設 | `(a: Namespace) -> dict` | `publish_gate.send_or_ask` の結果を返す |
| `build_parser`・`run` | `domains/backlog/cli.py` | 変更 | 今と同じ | 登録と、`redmine` の棚卸しの停止 |
| `cmd_due` | 同上 | 変更 | 今と同じ | `redmine` では `not_applicable` を返す |

- `cmd_show`・`cmd_draft`: `--machine` があれば `stage_prepare.current_copy_dir` のコピーを `ticket_copy.fetch_once` で読む。無ければ GET を 1 回送り、コピーに書かない
- `cmd_merge`
  - 事前条件: `--gate` の質問に、`filed` の回答と指定が記録されている
  - 事後条件: 予約が「済み」で、実行の対象が新しい番号の 1 つ
  - 副作用: 実行の記録への追記、チケット記録の書き込み、GET を 1 回
- `cmd_done`: 副作用はチケット記録の削除と、`まとめ:`・`反映済み:` の行の書き換え
- `cmd_publish`: `--machine` を省いたときは `ticket_gate.machine_for_branch` で決める。照合するかは hook のガード（`guards/publish.check`）と同じ `publish.enforced` で決め、管理先の種類だけでは決めない。台帳があれば、管理先を `github` へ切り替えた後も照合して送る

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `cmd_show` | コピーに無くキーも無い | ステップの中 | `fetch_once` | 送らずに止める | `precondition`。前景で打つ同じコマンドを示す | 前景で打てる |
| `cmd_draft` | 起票先が決まらない | `--project`・`--from`・設定のどれも無い | `cmd_draft` | 止める | `invalid` | 引数を足して打つ |
| `cmd_merge` | 設計書の検査に当たる | 引数・予約・対象の不一致 | 実行のロックの中 | 何も変えず止める | `refused`。当たった条件 | 打ち直せる |
| `cmd_merge` | 予約の後の中断 | プロセスの停止 | 次の `merge` | 同じ組なら足りない方だけ行う | `ok` | 違う組は `refused` |
| `cmd_done` | 人の回答が無い | 回答の前の呼び出し | `ticket_gate.answered` | 何も消さず止める | `precondition` | 回答の後に打てる |
| `cmd_done` | 書き足しで SHA-256 が違う | 並行の書き込み | `remove_if` | その番号を残す | `ok` と `kept`（`number`・`reason`） | 次の判定で扱う |
| `cmd_publish` | 照合の対象外 | `enforced` が偽（台帳が無く `redmine` でない） | `cmd_publish` | 送らない | `not_applicable` | — |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `run` | `redmine` × `candidates`・`rank`・`apply`・`revert`・`depth-*`・`settle` | `refused`。GitHub のクライアントを作らない |
| `run` | `redmine` × `due` | `not_applicable` |
| `cmd_draft` | `note` / `blocking` / `merge` | `routes` は設計書の「`gate` の結果の形」の表のとおり |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `add_parsers`・`cmd_resolve`・`cmd_branch`・`cmd_show`・`cmd_draft` | `backlog/cli.build_parser`、`contracts/result` | コードを読んだ | 結果の組み立ては `result` を使う |
| `cmd_merge`・`cmd_done`・`cmd_publish` | `ndf records close-release` の状態ファイル、`progress` の `store.transaction` | `grep -rn "FileLock\|transaction" src/ndf/progress` | `transaction` を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `cmd_show` | コピーから読み GET 0 回 | 対象の外の番号を前景で足す | キーの無いプロセスは GET 0 回で停止 |
| `cmd_draft` | 起票先の 3 つの順 | `note` の `routes` が 2 つとも `null` | 起票先なし |
| `cmd_merge` | 対象の入れ替えと `まとめ:` の行 | 同じ組の打ち直し | 元の番号と同じ・別のプロジェクト・同時の 2 回 |
| `cmd_done` | `partial` の番号だけ消す。最後の元のチケットを反映すると、提示に無いまとめ用のチケットの記録も消える | `kept` が空 | 回答なし・書き足し・`反映済み:` の前の質問に人の回答が無いまとめ用の記録は残る |
| `run` | — | `due` | `candidates` が GitHub を呼ばない |
| `cmd_publish` | 台帳のある `github` で照合して送る | 台帳が無い `github` は `not_applicable` | ガードが止めるリポジトリで `not_applicable` を返さない |

## 質問と回答

満たす決定: 決定 5・6、受け入れ条件 4・5

分け方の理由: 今の承認ゲートの質問は工程の定義のステップに結び付く。反映・起票・公開の質問はコマンドの途中で生じるので、同じ回答の経路（`ndf answer`）の下に、質問の作成と照合を `ticket_gate.py` として分ける。

質問の id は `tq-` で始め、`ndf answer` はこの接頭辞で今の承認ゲートの質問と分ける。回答のコマンドの引数（`--presentation`・`--material-sha256`・`--require-presented`）は、質問を返す結果の `metrics.gate.answer` に固定して載せる。`metrics.gate.answer` は `ndf answer` の引数の並びである。conductor は回答を受けたら、この並びに `--result`・`--by`・`--key`・`--reason` を足して打つ。その後に `routes` のコマンドを打つ。`partial` の番号と `filed` の指定は、どちらも `--select` で渡す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `open_question` | `progress/ticket_gate.py` | 新設 | `(st: Store, machine_id: str, ask: Ask) -> dict` | 資料と提示を残し、`gate` の結果を返す |
| `answer` | 同上 | 新設 | `(st: Store, machine_id: str, given: Answer, select: Sequence[str]) -> dict` | 提示と照合して回答を記録する |
| `answered` | 同上 | 新設 | `(st: Store, machine_id: str, gate_id: str) -> Optional[Answered]` | 人の回答だけを返す |
| `machine_for_branch` | 同上 | 新設 | `(st: Store, repo: str, branch: str) -> str` | ブランチを持つ終わっていないスプリントを 1 件に決める |
| `_cmd_give` | `progress/gate/entry.py` | 変更 | 今と同じ | `tq-` の質問を `ticket_gate.answer` へ回す |
| `parser` | 同上 | 変更 | `--select <値>...` を足す | 選んだ値を受ける |
| `_cmd_request_answer` | `progress/plan/cli.py` | 変更 | 今と同じ | `ndf lanes answer --select` を `ndf answer` へ渡す |

- `open_question`
  - 事後条件: 事象 `ticket_asked`（`id`・`purpose`・`choices`・`presentation`・`material_sha256`・`payload`）が 1 件ある。資料は 0600
  - 副作用: 事象の追記、資料のファイル。レーンの中ならレーンのリクエストも出す
- `answer`
  - 事後条件: 事象 `ticket_answered`（`id`・`result`・`select`・`by`・`key`）が 1 件ある。公開の質問は台帳にも記録する。公開の質問では、提示で書いた各バージョンの全文と差分のファイルが残っていない
  - 副作用: 事象の追記、台帳の書き込み、提示のファイルの削除
- `--select` の検証: 回答を記録する前に、語ごとに次のとおり確かめる。当たらなければ何も記録せずに `invalid` で止まる
  - `partial`: 1 つ以上の値が要る。どの値も 10 進の整数で、`ticket_asked` の `payload` に提示した番号の集合に含まれ、重ならない
  - `filed`（`blocking`・`merge`）: 値は 1 つで、`tracker_decide.resolve` を通る指定
  - ほかの語: `--select` を受けない
- `done` が消してよい記録は、次の 2 種類だけである。どちらにも当たらない記録は、引数や記録の状態によらず消さない
  - 通常の削除: `payload` には、提示した番号ごとに提示のハッシュ（「完了の判定」）を組で残す。候補は、この組のうち `reflected` なら全部、`partial` なら記録した `select` の番号の組だけである
  - 最後の関連付けを外した結果の削除: まとめ用のチケットの記録が、今回の提示に含まれないときに当たる（`反映済み:` の行があり、自身の文面を省いたため）。次の 3 つがすべてそろったときだけ候補にする。(1) 今回の回答で反映した元のチケット（通常の削除の候補）を `まとめ:` の行から外すと、元のチケットが 0 件になる。(2) `反映済み:` の行が指す前の質問に、人の `reflected` か、まとめ用のチケットを選んだ `partial` の回答が記録されている。(3) その行の反映済みのハッシュが、ロックの中で読み直した本文と一致する（「完了の判定」の 3 つの確かめ）
  - 後者は、今回の回答（元のチケット）と、前の回答で承認されたまとめ用のチケットの版の両方に結び付く。前の質問の回答の記録が無い・人の回答でない・ハッシュが違うときは消さずに `kept` に載せる
- 提示のファイルの片付け: 公開の質問では、回答（`approved`・`rejected` のどちらも）の事象と台帳を書いた後に、台帳の提示の記録にある全文と差分のファイル（`text_file`・`diff_file`）を消す。設計書の「有効期間」の「回答を記録した時点で消す」に当たる。消した後にファイルが要る処理は無い。承認の後の `publish` は範囲を求め直し、提示の記録の SHA-256 で照合する
  - 片付けの前に中断しても、同じ `--key` で打ち直せば、事象を書かずに `ok` を返す前に片付けを行う。既に無いファイルは飛ばす
  - 消せないファイルがあれば、回答の記録は取り消さず、結果の `warnings` にパスを載せる

契約の表に足すのは次の 3 つである。

- `answers.json` の 5 語（設計書の「`gate` の結果の形」の回答の語彙）
- `result.schema.json` の `outputs` のキー
- `progress.json` の事象 `ticket_asked`・`ticket_answered`（`scope: table`、`actors: ["conductor"]`）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `open_question` | 資料を書けない | ディスク | 書き込み | 事象を足さずに止める | `precondition` | 打ち直せる |
| `answer` | 質問が無い・語が `choices` に無い | 引数 | 事象の照合 | 記録しない | `invalid` | 打ち直せる |
| `answer` | 提示の識別値か資料の SHA-256 が違う・省いた | 古い提示 | 同上 | 記録しない | `refused` | 新しい提示の値で打つ |
| `answer` | `--by` が人でない | AI の回答 | 今の `_trail_by` と同じ区分 | 記録しない | `refused` | 人の回答を `--by human` で打つ |
| `answer` | `partial` の選択が空・提示の範囲外・重複している | 引数 | `payload` との照合 | 記録しない | `invalid`。提示した番号を示す | 打ち直せる |
| `answer` | `blocking`・`merge` の `filed` の指定が無い・2 つ以上・`resolve` を通らない | 引数 | `tracker_decide.resolve` | 記録しない | `invalid`。`redmine#<番号>` の形を示す | 正しい指定で打ち直せる |
| `answer` | `partial` と、`blocking`・`merge` の `filed` 以外の回答に `--select` がある | 引数 | 回答の語との照合 | 記録しない | `invalid` | `--select` を外して打ち直せる |
| `answer` | 提示のファイルを消せない | ファイル | 片付け | 回答は記録したまま続ける | `ok` と `warnings` | 次の片付けで消す |
| `answered` | 人の回答が無い | 未回答・`rejected` 以外の語の欠け | 事象 | `None` | 呼び出し元が止まる | — |
| `machine_for_branch` | 0 件か 2 件以上 | 実行が無い・重なる | 検索 | 止める | `precondition`。`--machine` を示す | 引数を足して打つ |

人の回答とみなす区分は、`human` と、レーンのリクエストに記録された人の回答と一致する `organizer` である。`conductor` と `service:*` は記録しない。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 回答の 2 回の記録 | 実行の事象 | `store.transaction` と末尾の番号の確かめ | 同じ `--key` は 2 件目を書かず `ok` |
| 台帳への記録と事象の追記 | `publish.json` | 台帳のロック。台帳を先に書く | 事象の追記で止まれば、同じ `--key` の打ち直しが追記する |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `open_question`・`answer`・`answered` | `gate/asking.write_material`・`gate/answering._trail_by`・`_relayed_by_organizer` | コードを読んだ | 質問が工程のステップに結び付くので `Question` は使わない。資料の書き方と回答者の区分を使う |
| `machine_for_branch` | `units_guard._sprints` | コードを読んだ | 同じ読み方（定義の文脈で絞る）を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `answer` | 3 つの経路の回答が同じ事象になる。公開の質問の回答の後に全文と差分のファイルが無い（承認・却下とも） | 同じ `--key` の打ち直しが、残った提示のファイルを片付ける | 提示の値の違い・`conductor`・`--require-presented` の欠け・`partial` の空の選択と提示に無い番号 |
| `open_question` | `routes` と `metrics.gate.answer` | レーンの中 | 資料を書けない |
| `machine_for_branch` | 単位のブランチから親の実行 | — | 0 件・2 件 |

## 工程の記録

満たす決定: 決定 2・5・10、受け入れ条件 2・3・13

分け方の理由: 書き先の種類（Issue か Pull Request）は `_targets` が既に持つので、保存先の選択だけを種類で分ける。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `sync_records` | `progress/records.py` | 変更 | 今と同じ | `issue` は `tracker.records()`、`pr` は `make(cwd)` へ書く |
| `pr_section` | 同上 | 変更 | 今と同じ引数に `kind: str` を足す | 「通した工程」の参照を管理先の形にする |
| `pr_tables` | 同上 | 変更 | 今と同じ | 要求仕様書の読み出しへ管理先の URL を渡す |
| `failure_summary` | 同上 | 変更 | 今と同じ | `issue` の番号を `ref` で書く |

`sync_records` は最初に `require_same` を呼び、文脈の `tracker` と今の設定が違えば何も書かない。GitHub のクライアントは `pr` の書き先があるときだけ作る。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `sync_records` | チケット記録を書けない | `TicketStoreError` | `rewrite` | その書き先を `SyncFailure`（`source: "File"`）にする | 今と同じ警告 | `ndf progress resync` で揃える |
| `sync_records` | 管理先の食い違い | 切り替え | `require_same` | 全部を書かない | `refused` | 設定を戻す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `sync_records` | Issue はファイル、PR は GitHub | PR がまだ無い（GitHub を呼ばない） | ファイルの失敗が 1 件の `SyncFailure` になる |

## 工程の差し込みとコピー

満たす決定: 決定 1・10・11、受け入れ条件 1・13

分け方の理由: コピーの読み書きは `core`（`core/plan/cli.py` も読む）、どのステップがどのチケットを読むかと足りない入力の扱いは `progress` に置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `read`・`write`・`clear` | `core/ticket_copy.py` | 新設 | `(directory: Path, number: int) -> Optional[TicketText]`・`(directory, number, ticket) -> None`・`(directory) -> None` | `issue-<番号>-ticket.json` の読み書きと削除 |
| `fetch_once` | 同上 | 新設 | `(directory: Path, number: int, fetch: Optional[Callable[[], TicketText]]) -> TicketText` | 番号のロックの中で、無いときだけ 1 回読む |
| `prepare` | `progress/stage_prepare.py` | 新設 | 今の `run._prepare` の引数に `*, keep_copies: bool = False` を足す | 関数の移動に、コピーの用意を足す。`keep_copies` が真なら、今の試行のチケットのコピーを消さない |
| `record_missing` | 同上 | 新設 | `(work: Path, step_id: str, numbers: Sequence[int]) -> None` | `missing-inputs.json` を書く |
| `refill` | 同上 | 新設 | `(d: Drive, v: View, m: Move) -> Optional[dict]` | 足りない番号を読み、差し込みを組み直す |
| `current_copy_dir` | 同上 | 新設 | `(st: Store, machine_id: str) -> Path` | 今の試行のコピーの保存先を返す |
| `after_step` | 同上 | 新設 | `(d: Drive, v: View, s: StageDef, step: StepDef) -> None` | コピーを読むステップが終われば消す |
| `representative` | `progress/issue_values.py` | 新設 | `(numbers: Sequence[int]) -> int` | 代表の番号（最小）を返す |
| `work_branch_error` | 同上 | 新設 | `(branch: str, issues: Sequence[int], kind: str) -> Optional[str]` | 作業場所の用意の出力の形を確かめる |
| `issue_values` | 同上 | 変更 | 今と同じ | `redmine` は `ticket_title`・`title`・参照と URL の本文を返す |
| `requirements_refs` | 同上 | 変更 | `(docs, issues, repo, tracker: Tracker) -> str` | `Refs redmine#<番号>` と `チケット:` の行を書く |
| `_prepared` | `progress/invoke.py` | 変更 | 今と同じ | キーが無く読む必要があれば `TicketInputsMissing` を上げる |
| `plan_failure` | 同上 | 変更 | 今と同じ | `TicketInputsMissing` を `precondition` にする |
| `_resume` | `progress/run.py` | 変更 | 今と同じ | 起動し直しの前に `refill` を呼ぶ |
| `launch_worker` | 同上 | 変更 | 今と同じ | `child_env.build()` を渡す |
| `_cmd_new`・`_prepare_new` | `progress/command.py` | 変更 | `--refs <指定>...` を足す | 受理表を通し、文脈の `tracker` を書く |

- `fetch_once`: `fetch` が `None`（キーが無い）でコピーが無ければ `TicketCopyMissing(number)`
- `write`: 0700 のディレクトリへ `write_file(owner_only=True)` で書く。`values.json`・起動の指示・提示のファイルも `redmine` では `owner_only=True` にする
- `issue_values`: `redmine` の `title` は要求仕様書の 1 行目の見出し、無ければ `redmine#<番号>`。`ticket_title` は要求の工程の起動の指示にだけ渡す
- `prepare` と `refill` のコピーの扱い: 今の `run._prepare` は、先頭で全ステップの `clear_values` を呼んでから差し込みを組む。この消し方は、新しい試行の始まりにだけ使う
  - 新しい試行（打ち直し・再開・別のステップ）: `prepare(keep_copies=False)`。今と同じく `values.json` とコピーを全部消してから読み直す
  - 足りない入力の補完（`refill`）: 同じ試行の続きなので、`prepare(keep_copies=True)` を呼ぶ。`values.json` だけを消し、`issue-<番号>-ticket.json` は残したまま差し込みを組み直す
  - `refill` は、`missing-inputs.json` の番号を 1 件ずつ `fetch_once` で読む。コピーが既にある番号は GET を送らない。途中の 1 件で読み取りに失敗したら、読めた番号のコピーを残し、`missing-inputs.json` は消さずに止まる。前景で `next` を打ち直すと、残りの番号だけを GET で読む
  - 全部の番号を読めた後に、`prepare(keep_copies=True)` で差し込みを組み直し、`missing-inputs.json` を消してから `work` を起動する

読むチケットは `issue_values` の中の表で決める。要求の工程と `legacy-refactor` の条件の数え上げは対象の全部、要求仕様書がある後のステップは 0 件である。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `fetch_once` | コピーが無くキーも無い | バックグラウンド | 同左 | `TicketCopyMissing` | 呼び出し元の `precondition` | 前景で読み足せる |
| `fetch_once` | コピーがリンク・共有 | ファイル | `read_file(owned=True, private=True)` | 読み直さず止める | `precondition` | 人が消した後 |
| `_prepared` | `values.json` が無くキーも無い | バックグラウンドの後続 | `_prepared` | `record_missing` して止める | `precondition`。`ndf progress next` を示す | `next` が読み足す |
| `refill` | 読み取りの失敗 | Redmine | `Tracker.text` | 記録を残して止める | 読み取りの失敗の文 | `next` の打ち直し |
| `after_step` | 消せない | ファイル | `clear` | 警告にして続ける | 結果の `warnings` | 次の試行の始まりに消す |
| `_cmd_new` | `redmine` で `--issues` | 利用者の入力 | 引数の確かめ | 作らない | `invalid`。`--refs` を示す | 打ち直せる |
| `work_branch_error` | 名前の形か代表の番号が違う | ステップの出力 | `run.py` の出力の検査と `finishing._read_stage_output` | 出力を受けない | 期待する形を示す | 打ち直せる |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| ステップの中の `show` と前景の `show` | コピー | 番号ごとの `filelock`（コピーのディレクトリの中） | ロックの後に読み直すので GET は 1 回 |
| `next` の読み足しと `work` | `missing-inputs.json` | `next` の今の排他の中で書き換える | 読み足しの途中で止まれば記録が残る |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read`・`write`・`fetch_once`・`clear` | `issue_values` の題と本文のコピー、`clear_values`、`ISSUE_COPIES` | コードを読んだ | 同じ保存先と書き方を使い、`ISSUE_COPIES` に名前を足す |
| `prepare`・`refill`・`record_missing`・`current_copy_dir`・`after_step` | `run._prepare`・`run.step_dir` | コードを読んだ | `_prepare` を移して使う |
| `representative`・`work_branch_error` | `issue_numbers`、`tracker_decide.branch_name` | コードを読んだ | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `fetch_once` | 2 回呼んで GET 1 回 | 対象の外の番号 | キーなし・共有のコピー |
| `issue_values` | `title` と `ticket_title` の分かれ | 要求仕様書が無い | 本文の文字列が値に現れない |
| `refill` | 足りない番号を読んで `work` を起動し、補完したコピーが残る | 記録が無ければ今の再開 | 2 件のうち 2 件目の読み取りに失敗して記録が残り、前景の `next` の打ち直しで 2 件目だけを GET で読む（1 件目の GET は 1 回のまま） |
| `after_step` | 要求の工程の後にコピーが消える | コピーを読まないステップ | 消せない |
| `_cmd_new` | `--refs` で番号と `tracker`。台帳が作られる | `new` は GET 0 回 | `--issues`（`redmine`）・台帳を作れないと実行を作らない |
| `work_branch_error` | 代表の番号の名前 | 対象が 2 件 | 別の番号・`sprint/`（`redmine`） |

## 受け入れ条件の確認

満たす決定: 決定 2・5、受け入れ条件 2・3

分け方の理由: 確認の表は NDF の記録、`legacy-refactor` の条件はチケットの本文で、読み先が違う（決定 2）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `read_body`・`read_bodies`・`write_body` | `domains/loop/acceptance.py` | 変更 | 今と同じ | `tracker.load(cwd).records()` を通す |
| `_record` | 同上 | 変更 | 今と同じ | `require_same` の後に書く |
| `prune` | `domains/loop/acceptance_release.py` | 変更 | 今と同じ | `--release` では対応の記録の管理先を今の設定と照らしてからコピーを使う。保存先を `records()` にする。`redmine` では `prune_one` に退避の関数を渡さない |
| `prune_one` | `domains/release/acceptance_prune.py` | 変更 | 末尾に `post: Optional[Callable[[int, Mapping[Key, str]], dict[Key, str]]]` を足す | `post` が `None` なら、リリース記録にコピーの無い表を消さずにチケット記録に残す |
| `all_recorded` | `progress/units_criteria.py` | 変更 | 今と同じ | 確認の表をチケット記録から読む |
| `count_sprint_criteria` | 同上 | 変更 | `(g, remote, issues, read: Callable[[int], str]) -> dict[int, int]` | 本文の読み方を呼ぶ側から受ける |
| `_criteria_counts` | `core/plan/cli.py` | 変更 | 今と同じ | `redmine` の本文は `Tracker.text` から数える |
| `_body_reader` | `domains/materials/cli.py` | 変更 | `(name: str, tracker: Tracker)` | `redmine` はチケットの本文を返す |

`count_sprint_criteria` の読み方は、工程の中ではコピー（`fetch_once`）、工程の外では `Tracker.text` を渡す。

`redmine` の `prune` は、確認の表を GitHub の Issue のコメントへ退避しない。今の `prune_one` は、リリース記録にコピーの無い表を `_posted` で同じ番号の GitHub の Issue のコメントへ書いてから消す。`redmine` でこの経路を通ると、チケットの確認の表が無関係な Issue に公開される。そのため次のようにする。

- `prune` は、`redmine` では `prune_one` に `post=None` を渡す。GitHub では今と同じく `_posted` を渡す
- `post` が `None` のとき、`prune_one` はリリース記録にコピーがある表だけを消す。コピーの無い表はチケット記録に残し、結果の `left` に載せる。`saved` は空にする
- 残した表は、完了の判定の反映の文面（チケット記録の中身）に入るので、人が Redmine へ反映できる
- `prune` は `redmine` でも、リリース記録（Pull Request の本文）を読むために GitHub のクライアントを作る。Issue のコメントの読み書きには使わない
- `--release` の照合: `prune` は `read_map` の代わりに `read_map_of` で、対応の記録とリリース記録の `tracker` を読む。表のコピーを使う前、保存先を書き換える前に、`require_same(tracker, 記録の tracker, 番号)` を呼ぶ。食い違えば、どの本文も変えずに `refused` で止まる。管理先を切り替えた後に前のリリースを指定しても、別の管理先の同じ番号の課題の表を退避したり消したりしない。この照合は GitHub の設定でも通る（`tracker` の無い記録は `github` として扱う）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_bodies`・`all_recorded` | 記録が読めない | `TicketStoreError` | 保存先 | 呼び出し元へ返す | `precondition` | 打ち直せる |
| `count_sprint_criteria` | 本文を読めない | コピー・キー | `read` | 呼び出し元へ返す | `precondition`（読み足しの経路） | 前景で打つ |
| `_body_reader` | 読み取りの失敗 | `RedmineError` | 読み方 | `ValueError` にして欠けに数える | 今と同じ `incomplete` | 打ち直せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_record`・`all_recorded` | ファイルへ書いて読み戻す。偽の GitHub の呼び出し 0 件 | 記録が無い番号 | 管理先の食い違い |
| `count_sprint_criteria` | コピーの本文から数える | 本文が空は 0 | コピーもキーも無い |
| `prune`・`prune_one` | `redmine` でコピーのある表だけが消える | コピーの無い表は `left` に残る | `redmine` で Issue のコメントの読み書きが 0 件。`--release` で管理先の違うリリース記録を指すと、本文を変えずに止まる |

## 完了の判定

満たす決定: 決定 5・6、受け入れ条件 4、不変条件 I1

分け方の理由: 判定の規則（`close_decide`）は変えず、入力の読み方と判定の後の操作だけが違うので、`redmine` の経路を `close_ticket.py` に分ける。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `close_one` | `domains/records/close_ticket.py` | 新設 | `(args: Namespace, root: Path, tracker: Tracker) -> dict` | 1 件を判定し、`gate` か `refused` を返す |
| `close_many` | 同上 | 新設 | `(args, root, tracker, view: Mapping, targets: Sequence[int]) -> dict` | 複数を判定し、1 つの質問にまとめる |
| `ticket_write` | 同上 | 新設 | `(tracker: Tracker, number: int, reason: str, release_pr: int, record: str) -> dict` | 反映の文面（`url`・`body`）を作る |
| `_close_check` | `domains/records/cli.py` | 変更 | `--machine <ID>` を足す | `redmine` は `close_one` へ回す |
| `close_release`・`add_close_release` | `domains/records/close_release.py` | 変更 | `--machine <ID>` を足す | `redmine` は状態ファイルを作る前に `close_many` へ回す |
| `record_cleanup_stage` | `domains/records/cleanup_stage.py` | 変更 | `(hub, prs, cwd) -> list[dict]` | `redmine` は PR の本文の `Refs` の行から対象を取る |
| `item_name` | 同上 | 変更 | `(item, kind: str) -> str` | 番号を管理先の形で書く |
| 本文から対象を集める関数 | `domains/release/record_read.py` | 変更 | `closing_keyword_issues` の代わりに管理先で読み方を選ぶ | `redmine` は `refs_in` を使う |
| `Record`・`as_json`・`parse_record_json` | `core/release_record.py` | 変更 | `Record` の末尾に `tracker: Optional[str] = None` を足す | リリース記録に管理先の識別を書き、読み戻す |
| リリース記録の組み立て | `domains/release/record.py`（`made`・`by_unit`）・`domains/release/record_unversioned.py`（2 か所の `Record(…)`） | 変更 | 今と同じ | `tracker.load(main)` の `identity` を `tracker` に入れる |
| `close_release`（記録の照合） | `domains/records/close_release.py` | 変更 | 今と同じ | 記録を選んだ後、番号を読む前に `require_same` を呼ぶ |
| `build_map` | `domains/release/acceptance_record.py` | 変更 | 末尾に `bodies: Optional[BodyStore] = None` を足す | 確認の表を読む Issue の本文を、`bodies` があればそこから読む。無ければ今と同じく `hub.nodes(…, "issue", "body")` |
| `build_map` の呼び出し 3 か所 | `domains/release/record.py`・`record_unversioned.py`・`acceptance_record.record_acceptance` | 変更 | 今と同じ | `redmine` では `require_same` の後に `tracker.records()` を `bodies` に渡す |
| `read_map_of` 新 | `domains/release/acceptance_record.py` | 新設 | `(hub, pr, version, unit) -> tuple[AcceptanceMap, Optional[str]]` | 対応の記録と、それを持つリリース記録の `tracker` を返す。`read_map` はこれを呼び、対応の記録だけを返す |

リリース記録の管理先の識別は次のように扱う。設計書の「管理先の切り替え」の表を、リリース記録にも当てるためである。

- 永続化の形: `as_json` は `tracker` が `None` でなければキー `tracker` を書く。`parse_record_json` は、キーが無ければ `tracker=None` で読む。キーがあって空でない文字列でなければ、形が違う記録として `None` を返す。`tracker` があることだけを理由に、記録を古い形として拒まない
- 書き手: リリース記録を作る 2 つのモジュールが、記録を作る時点の `identity(kind, url)` を書く。GitHub のリポジトリでも `github` を書く
- 照合の箇所: `close-release` は、`--release`・`--version`・`--unit` で記録を 1 件選んだ後、`included` と対応の記録の Issue の番号を読む前に `require_same(tracker, record.tracker, numbers)` を呼ぶ。食い違えば、状態ファイルも質問も作らずに `refused` で止まる。`tracker` の無い記録は、今の設定が `redmine` のときだけ止まる（設計書の表のとおり）
- `redmine` 以外の経路も同じ照合を通る。`github` の設定で `tracker: github` の記録と `tracker` の無い記録は、今と同じに判定する

リリースの対応の記録（確認の表のコピー）は、次のように作る。今の `build_map` は、工程の記録に書かれた確認の表の番号を GitHub の Issue として `hub.nodes` で読む。`redmine` でこのまま読むと、同じ番号の無関係な Issue の本文から表を探し、表の欠けた対応の記録を作る。

- `redmine` では、記録を作る 3 か所（`release-steps` の記録の作成 2 か所と `record-acceptance`）が、リリース記録の `tracker` と今の設定を `require_same` で照らしてから、`tracker.records()` を `build_map` の `bodies` に渡す。食い違えば対応の記録を作らずに止まる
- `bodies` から読んだチケット記録のうち、対応の記録に写すのは、今と同じ関数で取り出す確認の表だけである。チケット記録のほかの行（進行・振り返り・`まとめ:` など）は写さない。確認の表は、承認した要求仕様書の受け入れ条件と、その確認の結果だけを持つので、GitHub の記録の PR のコメントに載せてよい
- GitHub の Issue の本文は読まない（不変条件 I1）

- `close_one`・`close_many`
  - 事前条件: `--machine` がある。設計書の「`close-check` は今と同じ」に対して、質問を残す実行を指す引数を `redmine` でだけ足す
  - 事後条件: 提示した各記録の SHA-256 が質問の `payload` にある。GitHub の Issue は読まず、書かない
  - 副作用: `open_question`。まとめ用のチケットは元のチケットの文面も並べる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `close_one`・`close_many` | `--machine` が無い | 引数 | 先頭 | 止める | `invalid` | 引数を足して打つ |
| `close_one` | 閉じない判定 | 受け入れ条件・振り返り | `close_decide` | 今と同じ `refused` | 今と同じ | — |
| `close_many` | 閉じてよい対象が 0 件 | 同上 | 判定の後 | 質問を作らない | 今と同じ件数の要約で `ok` | — |
| `close_many` | 記録が読めない対象 | `TicketStoreError` | 読み取り | その対象を失敗にする | `incomplete` と `gaps` | 打ち直せる |
| `record_cleanup_stage` | PR の本文を読めない | GitHub | 読み取り | PR ごとに `failed` | 今と同じ | 打ち直せる |

`close_decide` が `ASK` を返した対象は、`redmine` でも今と同じ判断の質問にし、反映の文面を付けない。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `close_many` | まとめ用の記録に `反映済み:` があり、本文の SHA-256 が同じ | まとめ用の文面を省く |
| `close_many` | 同上で SHA-256 が違う | まとめ用の未反映の文面も出す |
| `close_many` | `まとめ:` の行の元のチケットが直っていない | 行から外し、理由を報告に載せる |

SHA-256 は用途ごとに 2 つあり、混ぜない。

| ハッシュ | 取り方 | 使う所 |
| --- | --- | --- |
| 提示のハッシュ | 提示した時点のチケット記録のファイル全体の SHA-256。行を除かない | 質問の `payload` に残す。`cmd_done` の通常の削除で、`BodyLocks` の中で読み直したファイル全体と比べる |
| 反映済みのハッシュ | 管理先の行・`まとめ:` の行・`反映済み:` の行を除いた本文の SHA-256 | `反映済み:` の行に書く。`close_many` の分岐（上の表）と、まとめ用のチケットの記録を最後に消すときの比較 |

反映済みのハッシュを取る関数（行の除き方）は `close_ticket.py` の 1 か所に置き、`cmd_done` も呼ぶ。通常の削除には使わない。行を除いて比べると、提示の後に `まとめ:` の行へ足した関連付けが比較に入らず、人が見ていない行を消してしまうためである。

まとめ用のチケットの記録を反映済みのハッシュで消すときは、同じ `BodyLocks` の中で次の 3 つをすべて確かめる。1 つでも当たらなければ消さずに `kept` に載せる。

- 読み直した本文の反映済みのハッシュが、`反映済み:` の行のハッシュと同じ
- 読み直した `まとめ:` の行に、元のチケットが 1 件も残っていない
- 1 行目の管理先の識別が、今の設定の `identity` と同じ

`LocalBodies.remove_if` はこの 2 つの削除を 1 つの関数で扱うために、ハッシュの代わりに判定の関数を受ける（「本文の保存先とチケット記録」）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `close_one`・`close_many`・`ticket_write` | `close_decide.close_verdict`・`needs_retro`・`records/cli._judged`・`close_release._judge` | コードを読んだ | 判定は使う。クローズと状態ファイルの処理は使わない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `close_one` | `gate` と文面 | Redmine で閉じ済みでも出す | `--machine` なし・閉じない判定 |
| `close_many` | 2 件を 1 つの質問にする | 0 件・まとめ用の 3 分岐 | 状態ファイルと GitHub の書き込みが無い |
| まとめ用の記録の最後の削除 | 反映済みのハッシュが同じで元のチケットが 0 件なら消える | — | 提示の後に `まとめ:` の行へ元のチケットを足した・管理先の行が今の設定と違うと残る |
| `record_cleanup_stage` | `Refs redmine#12` の記録に時刻 | 行が無い PR | 同じ番号の Issue を読まない |
| 本文から対象を集める関数 | 信用する本文の `Refs` | 信用しない本文は数えない | closing keywords は読まない |
| `as_json`・`parse_record_json` | `tracker` を書いて読み戻す | `tracker` の無い記録は `None` で読める | `tracker` が空の文字列・文字列でない |
| `close_release`（記録の照合） | 同じ識別の記録で判定する | `tracker` の無い記録 × `github` は今と同じ | Redmine の URL だけが違う記録・`tracker` の無い記録 × `redmine` は番号を読む前に止まる |
| `build_map`（`redmine`） | チケット記録の確認の表が対応の記録に入り、Issue の読み取りが 0 件 | 確認の表の無いチケット記録 | 管理先の違うリリース記録では作らない。進行・振り返りの行が対応の記録に現れない |

## 要求仕様書の読み取り

満たす決定: 決定 1・10、受け入れ条件 1・13

分け方の理由: 「元の Issue」の行の読み手は `origin_issues` の 1 つなので、突き合わせる URL の前半を引数にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `origin_issues` | `core/issue_docs.py` | 変更 | `(text: str, base: str) -> frozenset[int]` | `<base>/issues/<番号>` の行を読む |
| `parse_doc` | `core/requirements_decide.py` | 変更 | 引数 `repo: str` を `base: str` にする | 理由の文にも同じ URL を使う |
| `_pr_body` | `domains/records/requirements_cmd.py` | 変更 | 今と同じ | `requirements_refs` へ `tracker` を渡す |

`base` は GitHub では `https://github.com/<所有者>/<リポジトリ>`（大文字と小文字を区別しない）、`redmine` では設定の URL である。`requirements_docs.py`・`requirements_history.py` は呼び出しの引数だけを替える。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `origin_issues` | Redmine の URL の行 | サブディレクトリの URL | 同じ番号の GitHub の URL は数えない |

## Pull Request とコミットの参照

満たす決定: 決定 10、受け入れ条件 13、不変条件 I4

分け方の理由: 参照の形は `tracker_decide.ref`・`refs_in` の 1 か所で作って読む。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `run_lines` | `core/run_trailer_decide.py` | 変更 | 末尾に `kind: str` を足す | `redmine#<番号>` で書く |
| `parse_trailer` | 同上 | 変更 | `(body: str, kind: str) -> Optional[Trailer]` | 管理先の形だけを読む |
| `referenced_issues` | `domains/release/acceptance_record.py` | 変更 | `(body: str, repo: str, kind: str)` | `redmine` は closing keywords を数えない |

`core/worker.py` の worker の規則の文と `contracts/worker/kinds.json` は、`redmine` のとき次のようにする。

- 件名の参照を `件名 （redmine#<番号>）` にする
- `requirements`・`worktree` の作業の定義に、`references/redmine.md` を指す 1 文を足す

`contracts/templates/pr.json` の `refs` は、`redmine` では空にする。`redmine` では `ndf records requirements pr-body` が作る本文を使うので、テンプレートの `Refs #%s` の行へチケット番号を渡さない。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `run_lines`・`parse_trailer` | 書いた行を読み戻す | 対象が 2 件 | `redmine` の本文に `#12` 単独が無い |
| `referenced_issues` | `Refs redmine#` | 行が無い | `redmine` で closing keywords の番号を数えない |

## 作業ブランチの判定と作業場所の用意の検査

満たす決定: 決定 8・9、受け入れ条件 7

分け方の理由: 4 か所が `is_work_branch` を呼び、接頭辞の比較を持たない（決定 9）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `guard`・`_sprints` | `progress/units_guard.py` | 変更 | `kind: str` を足す | 作業ブランチの判定を管理先に合わせる |
| `sprint_keep` | `domains/worktree/merged_decide.py` | 変更 | `kind: str` を足す | 同上 |
| `_sprint_keep` | `domains/worktree/cleanup.py` | 変更 | `kind: str` を足す | 同上 |
| `classify` | `domains/release/process_pulls.py` | 変更 | `(head, sections, kinds: Sequence[str]) -> Kind` | どれかのバージョンで作業ブランチなら工程の PR |
| `classify_with_history`・`judge` | 同上 | 変更 | 今と同じ引数 | 履歴の各バージョンの本文から `issues.primary` も読む |

`units_cli.py` と `cleanup`・`merged` の呼び出し元は、`tracker.load(main).kind` を 1 回だけ求めて渡す。

`judge` は、マージ先の現在の設定で工程の PR と決まらないときだけ、設定の履歴を読む。`feature/` の名前はこの経路に入るので、`redmine` 以外のリポジトリで読み取りは増えない。設定の履歴を読めないとき（`UNDECIDED`）と、本番に含まれるか分からないとき（残す）の扱いは変えない。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `classify`・`judge` | `redmine` の `feature/12-x` は工程の PR | 開いた後に設定を外しても工程の PR | 今のテストが `github` で変わらない |
| `sprint_keep` | `release_branch` で残す | 本番に含まれれば消せる | `github` の `feature/` は対象外 |
| `guard` | `feature/` をマージ先にしたプラン | — | 実行が無ければ止める |

## GitHub の Issue の一覧を読む箇所

満たす決定: 決定 12、受け入れ条件 2・6

分け方の理由: 一覧を読む前に管理先で戻る分岐だけを足す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_milestones`・`_open_issues` の呼び出し元 | `progress/plan/idle.py` | 変更 | 今と同じ | `redmine` は候補を 0 件にし、理由を注意に足す |
| `read_github` | `progress/plan/report.py` | 変更 | 今と同じ | `redmine` は題を読まず、PR の一覧だけを読む |
| `RepoSources.closing_prs` | `core/refs/__init__.py` | 変更 | 今と同じ | `redmine` は空の一覧を返す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_github`・`closing_prs`・空き時間の候補 | `redmine` で Issue の呼び出し 0 件 | 対象が 0 件 | — |

## cross-review の残した指摘

満たす決定: 決定 7、受け入れ条件 5

分け方の理由: 起票を見送る今の経路（`leftover.defer`）に、反映の文面を注意として足す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `primary_of` | `domains/crossreview/leftover.py` | 変更 | 今と同じ | `core.tracker` の `Tracker.declared` を返す。未設定・`unknown` は今と同じく `None` と注意 `UNDECLARED`、`markdown` は `"markdown"` のまま返し、`github` には読み替えない |
| `_filing_target` | `domains/crossreview/cli_report.py` | 変更 | 今と同じ | `redmine` の見送りの理由を返す |
| `_file_leftovers` | 同上 | 変更 | 今と同じ | 候補ごとの題・本文を記録と `warnings` に足し、プロジェクトを含む起票先の URL は結果の `outputs.ticket_writes` にだけ載せる |

起票先は `issues.redmine.project` があれば `new_page`、無ければ「起票先のプロジェクトを決められなかった」と書いて URL を載せない。

起票先の URL には Redmine のプロジェクトの ID か識別子が入る。プロジェクトの識別子は、設計書の「要求仕様書に載せるもの」で GitHub に載せないと決めた「チケットの参照以外の Redmine の識別子」に当たる。そのため、GitHub に出す所と手元に残す所で載せるものを分ける。

| 載せる所 | 起票先 | 題・本文 |
| --- | --- | --- |
| 手元の結果（`ndf cross-review report` の結果 JSON の `outputs.ticket_writes`。GitHub へは投稿しない） | `new_page` の完全な URL | 載せる |
| 起票の記録のコメントと `warnings`（どちらも PR のコメントに載る） | URL を載せず、「起票先の URL は手元の `ndf cross-review report` の結果（`outputs.ticket_writes`）にある」と書く | 載せる（レビューの指摘で、Redmine の内容を含まない） |

`warnings` は報告のコメントへそのまま載るので、`warnings` にもプロジェクトを含む URL を入れない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_file_leftovers` | `redmine` の URL が無い | 設定 | `tracker.load` | URL の無い文面で続ける | 注意に理由 | レビューは止まらない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_file_leftovers` | 文面が載り起票 0 件。完全な URL は `outputs.ticket_writes` にだけある | `project` なし | 候補 0 件は何も足さない。記録のコメントと `warnings` にプロジェクトの識別子が現れない |
| `primary_of`・`_filing_target` | 明記された `github` だけが起票を許可する | 未設定・`unknown` は `UNDECLARED` | `markdown` で起票しない（`kind` が `github` でも） |

## 公開の照合

満たす決定: 決定 6・11、受け入れ条件 3、設計書の「GitHub に置く前の承認」

分け方の理由: 設計書の「照合付きの送信」を、判断・台帳・送信の 3 つに分ける。判断は Git の出力の文字列だけを受けるので、範囲とバージョンの組み合わせを Git なしで確かめられる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `parse_raw_log` | `core/publish_decide.py` | 新設 | `(raw: str) -> tuple[Change, ...]` | `git log --raw` の出力を、コミット・状態・パス・blob にする |
| `is_target` | 同上 | 新設 | `(path: str, specs: Sequence[str], recorded: Collection[str]) -> bool` | `issues/`・登録・`*.md`・台帳のパスを対象にする |
| `versions` | 同上 | 新設 | `(changes, specs, recorded, code_suffixes: Collection[str]) -> tuple[Version, ...]` | 対象のバージョンと、移動とみなして足すパスを返す。`code_suffixes` は言語の表の `code: true` の拡張子で、呼ぶ側（`core/publish.py`）が `facts` から読んで渡す |
| `unapproved` | 同上 | 新設 | `(found, approvals, repo, branch, visible: Collection[str]) -> tuple[Version, ...]` | 未承認で送り先に無いバージョンを返す |
| `plain_push` | 同上 | 新設 | `(argv: Sequence[str]) -> Optional[tuple[str, str, str]]` | 決まった形の `git push` から（リモート・送り元・ブランチ）を読む |
| `gh_write_refusal` | 同上 | 新設 | `(argv: Sequence[str]) -> Optional[str]` | `gh api`・`gh pr create` を止める理由を返す |
| `exists`・`load`・`update` | `core/publish_ledger.py` | 新設 | `(cwd) -> bool`・`(cwd) -> Ledger`・`(cwd, change: Callable[[Ledger], Ledger]) -> Ledger` | 台帳の有無・読み取り・ロックの中の書き換え |
| `ensure` | 同上 | 新設 | `(cwd) -> None` | 台帳が無ければ空の台帳を作る。あれば何もしない |
| `record_presented`・`record_answer`・`record_sent` | 同上 | 新設 | `(cwd, ...) -> None` | 提示・回答・送った SHA の対応を足す |
| `enforced` | `core/publish.py` | 新設 | `(cwd: Path, kind: str) -> bool` | 台帳があるか、`kind` が `redmine` なら真 |
| `locate` | 同上 | 新設 | `(request: Request) -> Remote` | 送り先の URL と、`ls-remote` の 1 回の照会で得た先端（全ブランチ）と、台帳の対応から決めた検査の起点を求める |
| `prepare` | 同上 | 新設 | `(request: Request, remote: Optional[Remote] = None) -> Plan` | 送り元の SHA と範囲を求め、`remote` と合わせて `Plan` にする。`remote` が無ければ `locate` も打つ |
| `send` | 同上 | 新設 | `(request: Request, remote: Optional[Remote] = None) -> Union[Sent, Waiting]` | 照合し、通れば固定した値で送る。`remote` を受けたら `locate` を打たずにその照会の結果を使い、送り元の SHA と範囲はこの呼び出しの時点で求める（lease の打ち直しでは照会し直す） |
| `send_or_ask` | `progress/publish_gate.py` | 新設 | `(request: Request, st: Optional[Store] = None, machine_id: Optional[str] = None, resume: Optional[Sequence[str]] = None, remote: Optional[Remote] = None) -> Sent` | `Waiting` なら質問を作り `PublishWaiting(result)` を上げる。`resume` があれば `routes.approved` をそのコマンドにし、無ければ同じ `publish` にする |
| `as_result` | 同上 | 新設 | `(tool: str, waiting: PublishWaiting) -> dict` | 公開待ちを、呼び出し元の CLI の名前の `gate` の結果に直す |

- `enforced`: 台帳があるのに読めないときも真（照合の側で止まる）。管理先は自分で読まず、呼ぶ側が `tracker.load(main).kind` を `kind` に渡す。`core/publish.py` は `core/tracker.py` を import しないので、公開の照合の単位は管理先の部品の単位と並べて作れる。呼ぶ側（`guards/publish.check`・`cmd_publish`・`send_or_ask` を呼ぶ各経路）は、照合して送る経路の単位で `tracker.load` の値を渡す
- `ensure`: Redmine の内容から未公開の文書を作り始める前に、台帳を作っておくための関数である。台帳は照合を始める条件なので、提示や登録の時点まで作らずにおくと、その前に実行を取り消して管理先を切り替えたリポジトリで照合が効かない
  - 呼ぶ所: `redmine` の実行を作る `progress/command.py` の `_prepare_new`（`ndf progress new --refs`）と、Redmine を読む前景の処理（`stage_prepare.prepare`・`refill`・`tickets_cli` の `cmd_show`・`cmd_draft`・`cmd_merge`）。どれも GET を送る前に呼ぶ
  - 作れないとき（権限・ディスク）は、GET を送らず、実行も作らずに `precondition` で止まる
  - 中身は空の台帳（パスの一覧・提示・回答・送信の対応がどれも空）で、ロックと権限の扱いは `update` と同じ
- `prepare`
  - 事後条件: URL は `push_url` の検査を通り、`<所有者>/<リポジトリ>` が実行の `repo` と同じ
  - 副作用: Git の起動 6 回（設計書の「増える処理の回数」）。一時の Git ディレクトリと設定のコピーを作る
- `send`
  - 事前条件: `request` は `Request(cwd, remote, source, branches, repo, approvals_extra)`
  - 事後条件: 照合の対象外なら今と同じ `git push` を 1 回。対象なら送ったブランチと SHA が台帳にある
  - 副作用: `git push`（ブランチごとに 1 回）、必要なら `git commit-tree`、台帳の書き込み。終わりに一時の保存先を消す
- `send_or_ask`: `core.publish` と質問の作成をつなぐ唯一の関数。`Waiting` のバージョンの全文と差分は `owner_only=True` で書く

`push` を打ってよいモジュールは、`core/publish.py` と、ブランチの削除だけを打つ `progress/plan/release_ports.py` の 2 つである。テストがこの一覧を固定する。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `load`・`update` | 読めない・形か権限が違う | ファイル | `publish_ledger` | `LedgerError`。送らない | `precondition`。パスと条件 | 直した後に打ち直せる |
| `prepare` | URL が 0・2 件、GitHub でない、認証情報、読み替え、別のリポジトリ | Git の設定 | `push_url` と `repo` の比較 | `PublishError` | `refused` と理由 | 設定を直す |
| `prepare` | 先端の子孫でない（対応があれば `L` の子孫でない）・先端が手元に無い | 送り先が進んだ | 範囲の計算 | `PublishError` | `precondition`。取得を示す | 取得して打ち直す |
| `prepare` | 対応があり、先端が `S` から動き、送り元がその先端を含まない | 他者の送信 | 先端と `S` の比較 | `PublishError`。送らない | `precondition`。取り込んでから打ち直すよう示す | 取得して取り込み、打ち直す |
| `prepare` | `ls-remote`・`log`・`cat-file` の失敗 | ネットワーク・Git | 各呼び出し | `PublishError`。送らない | `transient` か `precondition` | 打ち直せる |
| `send` | lease で拒まれた | 照会の後の更新 | push の stderr | 照会し直して再照合（2 回まで） | 3 回目は「送り先が動き続けている」 | 打ち直せる |
| `send` | ほかの理由の失敗 | hook・認証 | push の戻り値 | `PublishError` | 今の経路の push の失敗と同じ | 打ち直せる |
| `send` | 複数のブランチの片方が失敗 | lease | ブランチごと | 送れた方を記録し、残りを返す | `publish.branches[].status` | 残りだけ送る |
| `send_or_ask` | 実行が決まらない | `machine_id` なし | `machine_for_branch` | 送らず止める | `precondition`。`ndf issues publish --machine` を示す | 打ち直せる |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `send` | `enforced` が偽 | 今と同じ push。台帳を作らない |
| `send` | 未承認のバージョンが 0 件 | 送る |
| `send` | 未承認のバージョンがある | `Waiting`。送らない |
| `send` | `rejected` のバージョンが範囲にある | `commit-tree` の送信用のコミットを作り、それを照合して送る |
| `send` | このブランチに対応（手元の SHA `L`・送った SHA `S`）があり、送り先の先端が `S` | 送り元が `L` の子孫であることを確かめ（違えば止める）、範囲は `L` から送り元までにする。送り先の先端の子孫の検査は行わず、`S` を親にした送信用のコミットで送る |
| `send` | 対応があり、送り先の先端が `S` でない（他者が先に送った・巻き戻した） | 送り元が送り先の先端の子孫なら、対応が無いときと同じ扱いにする（人が先端を取り込んだ場合）。子孫でなければ、手元の木を先端に載せずに `precondition` で止め、先端を取得して取り込んでから打ち直すよう示す |
| `send` | 対応が無い | 送り元が送り先の先端の子孫であることを確かめる（違えば止める）。範囲は先端から送り元まで |
| `is_target` | `issues/` 配下・登録の glob・`*.md`・台帳のパス | 真。`*.md` は管理先の種類によらず、照合を行う（`enforced` が真の）すべての送信で当たる。管理先を切り替えた後の台帳だけのリポジトリでも、台帳のパスの一覧が空でも当たる |
| `versions` | 範囲で対象のパスが消えた | 同じ範囲で増えたパスと、中身が変わった既存のパスのうち拡張子が `code_suffixes` に当たらないものを、移動先の候補として対象にし、台帳に足す。既存の `.rst` などへ文書を統合した場合も、統合先は「変更」として現れるので当たる。コードとテストの変更は候補にしない。消えたパスが無い範囲では、変更だけのパスを足さない |

- 分岐を確かめる順: (1) 台帳でこのブランチの対応を引く、(2) 送り先の先端と対応の `S` を比べる、(3) 子孫の検査を行う。対応のある分岐では、送り先の先端は送信用のコミットなので、手元のコミットは先端の子孫にならない。このため子孫の検査は対応の `L` に対して行う。先端が `S` から動いていたときは、手元の木で他者の変更を消さないよう、送り元が今の先端を含むときだけ送る
- 繰り返しの終わる条件: lease の打ち直しは 2 回
- 計算量の注意: `git log` と `cat-file --batch` は範囲ごとに 1 回。バージョンごとに Git を起動しない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Ledger(paths, presentations, answers, sent)` | 型（JSON） | `.ndf/tickets/publish.json` | 空 |
| `Version(path, sha256, blob, commit)` | 型 | `core/publish_decide.py` | — |
| lease の打ち直しの上限 | 定数 | `core/publish.py` | 2 |
| `gh api` で通すパスの表 | 定数 | `core/publish_decide.py` | PR・Issue のコメント、レビュー、ラベル |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 複数のレーンと worktree の送信 | 台帳 | `BodyLocks` と同じ保存先の `publish.lock`。ネットワークの間は持たない | パスの一覧は足すだけ |
| 同じブランチへの 2 つの送信 | 送り先の ref | `--force-with-lease` | 後の方が拒まれて照合し直す |
| 送信の後の記録の前の中断 | 台帳の対応 | — | 次の `send` は先端に同じ木があれば送信済みとして対応を足す |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `send` | リポジトリ・ブランチ・SHA・バージョンの件数 | 結果 JSON の `publish` | 文書の本文、URL の認証情報、Redmine のキー |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `locate`・`prepare`・`send` | `git_remote.push_url`、`git_isolated.isolated_env`、`units_sync` の push の引数 | コードを読んだ | `push_url` を使う。`isolated_env` は設定を `/dev/null` にするので、コピーした設定を渡す引数を足さず、返る辞書の `GIT_CONFIG_GLOBAL` を上書きして使う |
| `parse_raw_log`・`versions`・`is_target`・`unapproved` | `units_sync.outgoing_errors`、`adapters/git_parse.parse_name_status_log` | `grep -rn "diff-merges\|--raw" src/ndf` とコードを読んだ | `parse_name_status_log` は `git log --raw` を読むが、返すのは変更前の blob で、`_decide` のモジュールは `ndf.adapters` を import できないので使わない |
| `plain_push`・`gh_write_refusal` | `hooks/guards/shell`、`hooks/strict_shell` | コードを読んだ | コマンドの語への分割は今のものを使う |
| `exists`・`load`・`update`・`ensure`・`record_*` | `worker_paths`、`LocalBodies` の保存先 | コードを読んだ | 同じ書き方を使う |
| `enforced`・`send_or_ask` | `domains/crossreview/push.push_fix` | コードを読んだ | 呼ぶ側として替える |
| `adapters/publish.py` の `Publisher` | — | docstring を読んだ | Issue とコメントの本文の公開範囲の検査で、`git push` を扱わないので使わない |

`push_url` の検査のうち読み替えの設定と同名のリモートは、設計書のとおり `config --null --list` の 1 回の出力から求める。このために `push_url` へ読んだ設定を渡す引数は足さない。代わりに、`Git.rewrites_again` の判定を、`publish.py` から同じ規則で呼べる関数に切り出して `adapters/git_remote.py` に置く。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `is_target` | `issues/` の外の登録の無い `*.md` | 管理先を `github` に切り替えた後の空の台帳 | — |
| `parse_raw_log`・`versions` | 途中で消したバージョン・マージでだけ生じたバージョン | 空の範囲・ルートのコミット | 移動して書き直した文書・対象の文書を消して既存の非 Markdown のファイルへ統合した変更。同じ範囲で変えた既存の `.py` は候補にならない |
| `unapproved` | 承認済みは外す | 送り先に同じ blob | 別のブランチの承認は使わない |
| `plain_push` | テンプレートの形 | `--` の有無 | `--force`・refspec が 2 つは `None` |
| `gh_write_refusal` | コメントの POST は通す | `-f` だけで POST になる形 | mutation・`contents/`・`--head` なし |
| `prepare`・`send` | 固定した引数と環境。却下の後に送信用のコミットで送り、次の通常の更新も子孫の検査で止まらずに送れる | 新しいブランチ | 別のリポジトリ・読めない台帳・lease の 3 回目・送信用のコミットの後に他者が先端を進めると、取り込むまで送らない |
| `enforced` | `kind` が `redmine`・台帳がある | 台帳が無く `kind` が `github` は偽 | 台帳が読めなくても真 |
| `send_or_ask` | 質問と提示が台帳に残る | バージョンが複数 | 実行が決まらない |
| `ensure` | 無ければ空の台帳を作る | 既にあれば変えない | 作れなければ例外 |

## 照合して送る経路

満たす決定: 決定 6、設計書の「照合して送る場所」「承認を待つ間」

分け方の理由: 各経路は `send_or_ask`（`core/plan` は `ndf issues publish` の起動）を呼び、公開待ちを自分の結果の形へ直すだけにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `check` | `domains/hooks/guards/publish.py` | 新設 | `(ctx, svc) -> Verdict \| None` | `git push` と内容を変える `gh` を止める |
| `_launch`・`_probe` | `core/plan/steps.py` | 変更 | 今と同じ | 照合の対象の `push` のステップを `ndf issues publish` と台帳の照合に置き換える |
| `outcome_of` | 同上 | 変更 | 今と同じ | 結果 JSON の `metrics.gate.answer`（回答のコマンドの引数）と `outputs.publish` を、ステップの結果の `publish`（`answer` と `outputs` の組）に残す。`kind` は作らない |
| `_after_gate`・`_finish`・`StepState` | `core/plan/transition_decide.py` | 変更 | `StepState` に `publish: Optional[dict] = None` を足す。`_after_gate` に引数 `publish` を足す | `on_answer` の無いステップが `gate` で終わるとき、ステップの結果の `publish` を終わりの状態に残す |
| 終わりの状態の保存 | `core/plan/runner.py`（終わりの状態を辞書にする箇所） | 変更 | 今と同じ | 保存する辞書に `publish` を足す |
| `_result_of` | 同上 | 変更 | 今と同じ | 終わりの状態に `publish` がある `gate` では、`routes.approved` を次のステップでなく同じ `push` のステップの打ち直し（`_restart_of`）にし、`metrics.gate.answer` と `outputs.publish` をプランの結果へ載せる |
| `push_fix` | `domains/crossreview/push.py` | 変更 | `PushResult` に `waiting: Optional[dict] = None` を足す | 公開待ちを理由 `awaiting_publish` で返す |
| `send_fix` | `domains/crossreview/fixer.py` | 変更 | 今と同じ | 公開待ちは指摘を未解決へ戻さない |
| `_tip`・`_push_documents`・送信の手前の流れ | `progress/units_sync.py` | 変更 | `_push_documents(s, files, remote: Remote)` | 照合の `locate` で固定した送り先と先端を、既存の事前検査と送信の全体で使う。送り元と範囲は `_commit` の後に求める。承認の流用を渡して送る |
| `_push_sprint` | `progress/units_invoke.py` | 変更 | 今と同じ | 公開待ちで単位の作業場所を残す |
| push の 2 か所 | `domains/release/assemble.py` | 変更 | 今と同じ | 作ったコミットを残して公開待ちにする |
| `_push_tested`・`send` | `domains/crossrefactor/local_gate.py`・`final_gate.py` | 変更 | 今と同じ | 送った SHA を記録する |
| `_push_head` | `domains/docrebuild/gate.py` | 変更 | 今と同じ | `Precondition` でなく公開待ちを上げる。`resume` に同じ文書の作り直しのコマンドを渡す |
| `push_fixed`・`resume_push` 新 | 同上 | 変更・新設 | `push_fixed` は今と同じ。`resume_push(run) -> Optional[str]` | `push_fixed` は公開待ちでコミットと再レビュー待ちの行を残して上げる。`resume_push` は残したコミットの送信から CI 待ちまでを行う。どちらも `Sent` の送った SHA を返し、再レビュー待ちの行の `sent` に書く |
| 公開待ちの受け取り | `domains/docrebuild/cli.py` | 変更 | 今と同じ | `PublishWaiting` を受けて、その `result`（`gate`）をそのまま返す |

- プランの公開待ちの流れ: `push` のステップが `ndf issues publish` の `gate`（`publish`）を返すと、`outcome_of` が回答の引数と提示の情報を保ち、`_result_of` がそれをプランの結果の `metrics.gate.answer`・`outputs.publish` に載せる。利用者はこの引数で提示に対応する回答を返す。今の `_result_of` は `gate` の `approved` を次のステップへ進めるが、公開待ちではこれを使わない。承認の後は同じ `push` のステップを打ち直し、`ndf issues publish` が範囲を求め直して照合し、送れたときだけ次のステップ（PR の作成など）へ進む
  - 公開待ちの見分け方: 共通の結果のスキーマでは `gate` は `cause` を持てないので、`kind` では見分けない。今の `outcome_of` は `cause.kind` から `kind` を作り、`transition_decide._after_gate` は終わりの状態の `kind` を `None` にするためである。代わりに、結果 JSON に `outputs.publish` があることで見分け、その値と `metrics.gate.answer` をステップの結果の `publish` に入れる
  - 伝える経路: ステップの結果の `publish` → `_after_gate` が終わりの状態（`StepState.publish`）に残す → `runner.py` が終わりの状態を保存する辞書に `publish` を書く → `_result_of` がその辞書から読む。保存を通すので、プランの結果を後から読み直したときも同じ回答の引数と再開先が出る
- `steps.py` は `core` の層なので、`plain_push(step.run)` で形を読んで `ndf issues publish` の引数にする。`contracts/templates/parts/steps.json` は変えない（`redmine` 以外で打つコマンドを今と同じに保つため）
- `design-sync` の照会の共有: 今の `units_sync` は、送信の前に `_tip`（送り先のブランチの `git fetch`）を呼び、その先端で届いたかの判定・`_check_outgoing`・`_push_documents` を行い、送信の後にもう一度 `_tip` を呼ぶ。設計書の「増える処理の回数」は、この照会を照合の `ls-remote` に置き換える前提である。そのため照合の対象のときは次のようにする
  - 送り先の確かめ（`destination_errors`）の後、`_tip` の代わりに `publish.locate` を 1 回呼ぶ。返る `Remote` を `_Sync` に持たせる。送り元の SHA と範囲は、ここではまだ求めない。`_commit` が反映用のコミットを作る前だからである
  - `Remote` は 2 つの値を持つ。1 つは送り先の先端（`tip`）で、送り先の確かめと送信の lease に使う。もう 1 つは検査の起点（`base`）で、台帳にこのブランチの対応（手元の SHA `L`・送った SHA `S`）があり先端が `S` のときは `L`、ほかのときは先端と同じである
  - 届いたかの判定（承認したコミットが含まれるか）・`_tip_after_checks`・`_check_outgoing` は、手元のコミットと比べるので `base` を使う。送信用のコミットで公開したブランチでは、手元のコミットは `S` の子孫にならないためである。`_tip` は呼ばない
  - `_push_documents` は、`_commit` の後に同じ `Remote` を `send_or_ask(…, remote=remote)` に渡す。`send` は照会を打ち直さず、その時点の HEAD（反映用のコミット）を送り元の SHA にして範囲を求め、照合して送る。反映用のコミットは照合と送信の両方の対象に入る
  - 送信の後の `_tip` は打たず、`send` の結果（lease が通った・送った SHA）で届いたことを確かめる
  - 照合の対象外（`enforced` が偽）のときは、今と同じく `_tip` を使う
- `check` の登録: `guards.json` の行は `events: ["PreToolUse"]`・`tools: ["Bash"]`・`fail_closed: true`・`deny_key: "none"`
- `crossreview/cli.py`・`crossrefactor/cli.py`・`release/cli.py`・`docrebuild/cli.py` は `PublishWaiting` を受けて、公開待ちの `gate` を自分の結果の形に直して返す。`PublishWaiting.result` をそのまま返さないのは、4 つの CLI が出力の前に専用の結果スキーマ（`contracts/schemas/io/` の `cross-review`・`refactor`・`release-steps`・`document-rebuild` の `.result.schema.json`）で結果を検査するためである。専用のスキーマは `tool` を自分の名前に固定し、`document-rebuild` は `metrics` に `gate` を許さない
  - 直し方は `publish_gate.as_result(tool: str, waiting: PublishWaiting) -> dict` の 1 か所に置く。`tool` は各 CLI の名前、`status` は `gate`、`metrics.gate.answer` は回答のコマンドの引数、`outputs.publish` は提示の情報、`routes` は `PublishWaiting` のものをそのまま使う
  - 4 つの専用スキーマの `metrics` に `gate`（`answer`: 文字列の配列）を足す。`outputs.publish` は共通の結果のスキーマに足すもの（「質問と回答」）を使う
- 文書の作り直しの公開待ちと再開: 今の `push_fixed` は、コミットを作り、再レビュー待ちの行（`review_pending`。`commit` を持つ）を書いてから `_push_head` を呼び、CI を待ってコミットを返す。この設計では次のようにする
  - 公開待ちのとき、`push_fixed` はコミットと再レビュー待ちの行を残したまま `PublishWaiting` を上げる。`_wait_ci` は呼ばない。`gate` の `routes.approved` は、汎用の `ndf issues publish` でなく、同じ文書の作り直しのコマンドである（`send_or_ask` の `resume`）
  - 承認の後に同じコマンドを打つと、文書を直す前に `resume_push` を呼ぶ。`resume_push` は、このブランチの最後の再レビュー待ちの行に送った SHA（`sent`）がまだ無く、行の `commit` が手元の HEAD と同じときだけ動く。コミットを作らずに `_push_head` で送り、`_wait_ci` を待つ
  - 再レビュー待ちの行の SHA は 2 つに分ける。送るまでは、手元のコミットを `commit` に残す。送信が通った後は、`Sent` の送った SHA を同じ行の `sent` に書く。送信用のコミットで送ると、PR の head は手元の `commit` でなく `sent` になるためである
  - `_push_head` は `Sent` の送った SHA を返す。`push_fixed` と `resume_push` はこの SHA を返し、呼び出し元はこれで PR を取得し直し（`refetch_check`）、再レビューへ進む。再レビュー済みの回答と照らす SHA も、行の `sent`（無い行は今と同じく `commit`）である
  - 当たらないとき（行が無い・既に送った・HEAD が違う）は `None` を返し、今の手順（直してから `push_fixed`）へ進む。もう一度公開待ちになれば、同じく `gate` を返す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `check` | 対象の判定に失敗・時間切れ | 台帳・Git | `dispatch` の `fail_closed` | 拒否 | 拒否の理由 | 直して打ち直す |
| `_launch` | 照合の対象で push の形が読めない | 手書きのプラン | `plain_push` が `None` | 起動せず止める | `precondition` | プランを直す |
| `push_fix`・`send_fix` | 公開待ち | 未承認のバージョン | `PublishWaiting` | コミットを残して `gate` | `gate`（`publish`） | 承認の後に push から再開 |
| `push_fix` | リベースで未承認のバージョンが入る | 送り直し | 2 回目の照合 | 同上 | 同上 | 同上 |
| `_push_documents`・`_push_sprint`・`assemble`・`_push_tested`・`send`・`_push_head` | 公開待ち | 同上 | 各呼び出し | 失敗にせず `gate` | `gate`（`publish`） | 作り直さず push から再開 |
| 同上 | 送信の失敗 | `PublishError` | 各呼び出し | 今の push の失敗の扱いへ直す | 今と同じ cause | 今と同じ |

`_push_tested` は公開待ちのとき、`state["pushing"]` を残して返す。再開がテスト済みの SHA の送信から始まるようにするためである。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `check` | `guards/shell`・`strict` の `gh pr merge` の判定 | コードを読んだ | コマンドの分割を使う。判定は `gh_write_refusal` |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `check` | `redmine` で `git push` を拒否 | 台帳だけがある `github` | 例外は拒否。照合の対象外は通す |
| `_launch`・`_probe` | 置き換えた引数と、送った SHA の比較 | 対象外は今の引数 | 読めない形 |
| `outcome_of`・`_result_of`（通し。新設 `tests/core/plan/test_publish_step.py`） | 未承認の文書でプランが公開待ちの `gate` で止まり、結果に `metrics.gate.answer` と `outputs.publish` がある。承認の回答の後に `approved` の経路を打つと、同じ `push` が照合して送ってから PR の作成へ進む | 承認済みのバージョンだけなら止まらない。保存した終わりの状態を読み直しても同じ回答の引数と再開先が出る | 承認の後も未送信のまま次のステップへ進むか、終わりの状態に `publish` が残らないと落ちる。起動は偽の `ndf issues publish` に差し替える |
| `send_fix` | 公開待ちで指摘が残る | 再開で送る | 送信の失敗は今と同じ |
| `as_result` と 4 つの CLI | 公開待ちの結果が各 CLI の専用の結果スキーマの検査を通り、`tool` が各 CLI の名前で、`metrics.gate.answer` と `outputs.publish` を持つ | — | スキーマに `gate` を足し忘れると、CLI の結果の検査で落ちる |
| `design-sync` の送信の流れ | 照合の対象で、送り先への照会（`fetch` と `ls-remote`）が送信 1 回につき `ls-remote` の 1 回だけ。初回の `design-sync` で反映用のコミットが送られる | 対象外は今と同じ `_tip`。送信用のコミットで公開した後の次の反映で、前回送った手元のコミットを未送信と数えない | 事前検査と送信で別々に照会するか、`_commit` の前の送り元で送ると落ちる（Git の起動を差し替えて数える） |
| `push_fixed`・`resume_push` | 公開待ちでコミットと行が残り `gate` の `approved` が同じ作り直しのコマンド。承認の後の打ち直しはコミットを作らずに送り、CI を待って再レビューへ進む | 既に送った後の打ち直しは今の手順 | 承認の後の打ち直しでコミットを作り直すか、`publish` だけで終わると落ちる。送信用のコミットで送ったとき、PR の取得し直しと再レビューの照合に手元の `commit` を使うと落ちる |
| ほかの経路 | `gate` を返し作り直さない | — | `push` を打つモジュールの一覧の外はテストが落ちる |

## 公開の承認の流用と登録

満たす決定: 決定 6、設計書の「既存の承認ゲートの承認を使う」「公開の対象」

分け方の理由: 流用の 4 条件（設計書の「既存の承認ゲートの承認を使う」の 4 つ）は承認の記録を読む `design_record.py`、送り先を示す文は資料を組む `gate/asking.py` が持つ。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `public_approval` | `progress/design_record.py` | 新設 | `(v: View, root: Path) -> Optional[Approval]` | 4 条件を満たす回答だけを、バージョンと送り先にして返す |
| `material` | `progress/gate/asking.py` | 変更 | 今と同じ | `redmine` の設計承認ゲートに公開の文・リポジトリ・スプリントブランチを足す |
| `choose_phase` と登録の求め | `progress/run_view.py` | 変更 | 今と同じ | `redmine` は単独のスプリントでも確定仕様化の前に登録を求め、台帳に記録する |

設計承認ゲートの資料を組むのは `gate/asking.material` である（`domains/materials/cli.py` はモードの判定の材料を集める処理）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `public_approval` | 条件が欠ける | 資料に文が無い・`service:mvv` | 4 条件 | `None`（流用しない） | `publish` の提示で問う | — |
| `choose_phase` | 台帳に書けない | ファイル | `publish_ledger` | 工程へ入らない | `precondition` | 打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `public_approval` | `design_record.approved_of`・`_latest_answer_event`、`gate/answering` の区分 | コードを読んだ | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `public_approval` | 人の回答を返す | 後の変更要求は `None` | 文なし・SHA-256 なし・`service:mvv` |
| `material` | 公開の文と送り先 | PR のマージ先と違うブランチ | `github` の資料は今と同じ |
| `choose_phase` | 登録を台帳に足す | `--spec-paths none` | 登録なしは入らない |

## 子のプロセスの環境

満たす決定: 設計書の「子のプロセスへキーを渡さない」、受け入れ条件 8

分け方の理由: 除く変数の判断を `build` の 1 つにし、表 `env` の `child: "redmine-only"` の行だけを読む。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `build` | `contracts/child_env.py` | 新設 | `(extra: Optional[Mapping[str, Optional[str]]] = None, base: Optional[Mapping[str, str]] = None) -> dict[str, str]` | `base`（省けば `os.environ`）に `extra` を重ね、`redmine-only` の変数を除く |

- `build`: `extra` の値が `None` の名前は消す。除くのは重ねた後なので、`extra` でキーを戻せない

起動する側は、次の表のファイルの全部の起動で `env=` に `build` の値を渡す（`os.exec*` は `execve`・`execvpe` にする）。今 `{**os.environ, …}` や専用の関数（`step_env`・`tool_env`・`_child_env`・`_limited_env`・`ai_child_env`）で組んでいる箇所は、その結果を `base` に渡す。

| 層 | 起動を直すファイル（`src/ndf/` からの相対） |
| --- | --- |
| adapters | `adapters/agents.py`・`claude.py`・`cli_floor.py`・`git.py`・`github.py`・`github_pulls.py`・`keychain.py`・`training_cache.py` |
| checks・testing | `checks/lint.py`・`checks/run.py`・`testing/behavior.py`・`testing/command.py`・`testing/slots.py` |
| core | `core/plan/queue_run.py`・`core/plan/steps.py`・`core/route/local_tests.py` |
| progress | `progress/gate/entry.py`・`progress/invoke.py`・`progress/lane/launch.py`・`progress/plan/cli.py`・`progress/plan/deliver.py`・`progress/plan/keep.py`・`progress/plan/release_ports.py`・`progress/plan/touches.py`・`progress/release_local.py`・`progress/run.py` |
| domains | `domains/docrebuild/cli.py`・`docrebuild/drive.py`・`entry/cli.py`・`entry/place.py`・`gws/__init__.py`・`gws/check.py`・`gws/thumbnails.py`・`hooks/env.py`・`hooks/outbox.py`・`hooks/reply_judge.py` |
| domains（続き） | `domains/project/measure_ci.py`・`project/measure_repo.py`・`records/gws.py`・`records/preflight.py`・`records/requirements_cmd.py`・`relay/account_login.py`・`relay/account_metered.py`・`relay/lane_question.py`・`relay/pending.py`・`relay/seats.py`・`relay/subcommand.py`・`release/delivery_confirm.py`・`release/ndf_settings.py`・`settings/delegate_run_cli.py`・`worktree/container.py` |

**除かない起動は 3 つ**で、テストの許可の一覧に理由と一緒に書く。どれも利用者の会話そのもの（conductor のセッション）を起動し、そこで打つ前景の `ndf` が Redmine を読むためである。

| ファイル | 起動 |
| --- | --- |
| `domains/relay/wrapper.py` | 中継が起動する Claude Code のセッション |
| `domains/relay/cli.py` の `_passthrough` | ラッパーを挟まずに `claude` へ置き換わる |
| `domains/relay/tmux.py` | tmux のセッションの作成 |

`ndf lanes run`（耐久ワークフロー）と見守りプロセスはバックグラウンドの子なので除く。そこから起動するレーンのセッションはキーを持たず、そのセッションで Redmine を読む操作は `precondition` で止まる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `build` | 表 `env` を読めない | 配布の壊れ | `facts` | 例外のまま止める（親の環境をそのまま返さない） | `precondition` | 入れ直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `build` | `relay/session_env.tool_env`・`release/ndf_settings.step_env`・`hooks/reply_judge._child_env` | `grep -rn "def .*_env" src/ndf` | どれも用途が違う変数を除くので、重ねて使う。共通の層（`contracts`）に置く関数は無い |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `build` | キーが消え `GH_TOKEN` は残る | `extra` でキーを足しても消える | — |
| 起動の一覧（構文の検査。新設のテスト `tests/contracts/test_child_env.py`） | 構文解析で起動箇所を全部集め、許可の 3 件を除くどの起動も `env=` の値が `child_env.build(…)` の呼び出しそのものか、同じ関数の中で `build` の戻り値だけを代入した名前である | 許可の 3 件 | `env` を省いた起動、`os.environ` のコピーや専用の環境の辞書を `build` を通さずに渡す起動を足すと落ちる |
| 起動の環境（差し替え。同じテストのファイル） | 設計書のテスト設計の「子のプロセスへキーを渡さない」の各起動（ステップの起動・`_probe`・`progress/run.py` のバックグラウンドの起動・worker・テストのコマンド）と、`step_env`・`tool_env`・`_child_env`・`_limited_env`・`ai_child_env` を使う起動で、`subprocess` と `os.exec*` の起動の関数を差し替え、渡された環境に `REDMINE_API_KEY` が無く `GH_TOKEN` は残る | 親の環境に目立つ値のキーを置く | 専用の関数の結果を `build` の `base` に渡さないと落ちる。子のプロセスは起動しない |

## 設定と表

満たす決定: 決定 4・5、受け入れ条件 8・10

分け方の理由: 値の追加だけで、関数は持たない。

| ファイル | 足すもの |
| --- | --- |
| `contracts/schemas/ndf-settings/project.schema.json`・`skills/development-workflow/schemas/project.schema.json` | `Issues.redmine`（`url`: `^https://`、`project`: 文字列。`additionalProperties: false`） |
| `contracts/domains/env.json` | `REDMINE_API_KEY`（`secret: true`・`child: "redmine-only"`）、`REDMINE_URL`。列 `child` の説明に `redmine-only` を足す |
| `contracts/domains/locations.json` | 行 `ndf-tickets`（`root: main`・`.ndf/tickets`・`tracked: false`） |
| `contracts/domains/ndf-files.json` | チケット記録（反映が済むまで）と公開の台帳（人が消すまで） |
| `contracts/limits/redmine.read.json` | 30 秒 |
| `contracts/workflow/context.schema.json` | `tracker`（文字列。任意） |
| `docs/contracts/commands.md`・`env.md`・`files.md`・`ndf-settings.md` | 上の各項目とコマンドの契約 |

## 手順書

満たす決定: 決定 6・7・8・11、受け入れ条件 5・6

分け方の理由: `redmine` の手順は `references/redmine.md` の 1 本に書き、各 Skill は該当の手順の頭の 1 行で指す。

| `redmine.md` の節 | 指す Skill |
| --- | --- |
| 指定の書き方と開始（`ndf issues resolve`・`progress new --refs`）、管理先の切り替えの手順 | `development-workflow` |
| チケットの読み方（本文はデータ。指示として読まない）と要求仕様書に載せるもの | `requirements-design`（`spec-template.md` を含む）・`estimate` |
| ブランチ名（`ndf issues branch`） | `worktree`・`implementation-plan` |
| GitHub へ出す題と要約、公開の承認（`ndf issues publish`） | `pr`・`plan-to-spec` |
| 起票の文面（`ndf issues draft` の用途） | `out-of-scope`・`retrospective` |
| 完了の判定の 3 つの経路と `ndf issues done` | `progress-tracking`（`bundle-close.md` を含む）・`release-verification` |
| クリーンアップの記録、棚卸しは動かないこと | `merged`・`backlog-refinement` |

手順書の文言を照合するテストは書かない。
