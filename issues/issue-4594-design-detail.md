# 実装の工程: ユニットの PR の Draft を外してマージする処理の詳細設計（#4594）

元の設計書: [issue-4594-design.md](./issue-4594-design.md)

## モジュールマップ

```text
plugins/ndf/
├── contracts/
│   ├── causes/checks_pending.json *  停止理由 checks_pending の定義
│   └── schemas/io/ci.args.schema.json 生成物（ndf ci の引数のスキーマ）
├── skills/development-workflow/SKILL.md   手順書の pr-draft の記述
├── src/ndf/
│   ├── ci_cli.py                     ndf ci merge の引数と流れ
│   ├── ci_ready.py *                 Draft の解除・解除の記録・必須のチェックの読み分け
│   ├── adapters/
│   │   ├── github.py                 mutation と、必須のチェック・解除のイベントの読み取り
│   │   ├── github_merge.py           問い合わせの文・応答の読み方・MergeOutcome
│   │   └── github_pulls.py           Pull に Draft と node ID
│   └── progress/
│       ├── units_invoke.py           merge_unit が --ready を渡し、待ちを上げる
│       ├── units_flow.py             待ちの例外と、待ちの打ち直し
│       └── units_queue.py            待ちの一覧に「チェックの待ち」を足す
└── tests/
    ├── adapters/test_ci_cli_merge_ready.py *
    ├── adapters/test_github_mark_ready.py *
    └── progress/test_units_invoke_draft.py *
```

依存の向き: `progress/units_*` → `ndf ci merge`（子プロセス。import はしない）。`ci_cli` → `ci_ready` → `adapters/github`・`adapters/github_merge`・`adapters/github_pulls`・`adapters/ci`。`adapters/github` → `adapters/github_merge`・`adapters/github_pulls`。逆向きの import は無く、循環しない。

分け方の理由:

- Draft の解除と待ちの読み分けは、`ci_cli.py` に書かずに `ci_ready.py` へ分ける。`ci_cli.py` は 984 行あり、`ndf ci merge` の補助を `ci_plan.py`・`ci_queue.py` へ分けている前例に合わせる。表の読み分け（決定 2）は GitHub を呼ばない関数にし、テストで時計と応答を差し替えて表の行ごとに確かめられるようにする
- GitHub の問い合わせの文と応答の読み方は `github_merge.py`、送る処理は `github.py` に置く。管理者の迂回のマージ（`PULL_ID_QUERY`・`ADMIN_MERGE_MUTATION` と `_send_admin_merge`）と同じ分け方である（決定 4）
- 停止理由の値は `contracts/causes/` の 1 ファイルが 1 つの値を持つ。`checks_pending` を結果 JSON に出すため、定義を足す（設計書の「設計の結果」に足した）
- `ndf ci merge` の引数が変わるので、生成物の `contracts/schemas/io/ci.args.schema.json` を作り直す。作り直しは `plugins/ndf/bin/ndf check --write-spec` で行う（手で直さない。設計書の「設計の結果」に足した）

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/adapters/github_pulls.py` | 変更 | PR を読む型に Draft と node ID を足す | 無し | `Pull`、`PULL_FIELDS` | `Pull.from_rest`（変更）、`Pull.from_graphql`（変更） |
| `plugins/ndf/src/ndf/adapters/github_merge.py` | 変更 | Draft の解除と必須のチェックの問い合わせ文・応答の読み方を持つ | `adapters/ci` | `MergeOutcome`、`ReadyMark`（新設）、`RollupRun`（新設） | `ready_mark_of`（新設）、`rollup_runs_of`（新設）、`ready_at_of`（新設） |
| `plugins/ndf/src/ndf/adapters/github.py` | 変更 | Draft を外す mutation と 2 つの読み取りを送る | `github_merge`・`github_pulls` | `GitHub` | `mark_ready`（新設）、`required_rollup`（新設）、`ready_event_at`（新設）、`_merge_with`（変更） |
| `plugins/ndf/src/ndf/ci_ready.py` | 新設 | 解除の記録・Draft の解除・待ちの読み分けを行う | `adapters/github`・`adapters/github_merge`・`adapters/ci`・`core/plan/files` | `ReadyRecord`、`Sorted` | `ReadyRecord.load`、`ReadyRecord.save`、`ReadyRecord.drop`、`mark`、`recover`、`sort_after_ready`、`finish` |
| `plugins/ndf/src/ndf/ci_cli.py` | 変更 | `ndf ci merge` に `--ready` を足し、Draft の解除と読み分けを流れへ入れる | `ci_ready` | モジュール | `_add_merge_options`（変更）、`_invalid_args`（変更）、`_merge`（変更）、`_merge_checked`（新設）、`_after_refusal`（新設） |
| `plugins/ndf/contracts/causes/checks_pending.json` | 新設 | 停止理由 `checks_pending` の意味と打ち直しの扱い | 無し | 契約のファイル | 無し |
| `plugins/ndf/contracts/schemas/io/ci.args.schema.json` | 変更 | 生成し直す | — | 生成物 | — |
| `plugins/ndf/src/ndf/progress/units_invoke.py` | 変更 | `merge_unit` が `--ready` を渡し、`checks_pending` を待ちとして上げる | `units_flow` | モジュール | `merge_unit`（変更）、`_start_unit` の中の `merge`（変更） |
| `plugins/ndf/src/ndf/progress/units_flow.py` | 変更 | チェックの待ちの例外を受け、時刻が来たら打ち直す | `units_queue` | `ChecksPending`（新設）、`_Flow` | `WAIT_KINDS`（変更）、`_Flow.settle`（変更）、`_Flow.poll`（変更）、`_Flow.result`（変更） |
| `plugins/ndf/src/ndf/progress/units_queue.py` | 変更 | 待ちの一覧に、打ち直しの時刻を持つ「チェックの待ち」を足す | 無し | `Board` | `add_pending`（新設）、`due_pending`（新設）、`waiting`（変更）、`_target`（変更） |
| `plugins/ndf/skills/development-workflow/SKILL.md` | 変更 | 「テストを CI に寄せる」の 4 から `pr-draft` を消し、ステップ `pr` の振る舞いを書く | 無し | 手順書 | 無し |

クラス図は描き直さない。設計書には「構造」のセクションが無く、変える型は表のとおり 4 つ（`Pull`・`MergeOutcome`・`Board`・新設の型）である。

## PR を読む型（Draft と node ID）

満たす決定: 決定 1、決定 4、受け入れ条件 1・3

分け方の理由: 決定 1 は「突き合わせの直後に、ほかの読み取りを挟まずに mutation を送る」と決めた。mutation は PR の node ID を引数に取るので、node ID を別に読むと、突き合わせと mutation の間に読み取りが 1 回入る。そこで、`ndf ci merge` がもともと読む PR の選択（`PULL_FIELDS` と REST の応答）から node ID も受け取る。決定 4 の代償の「node ID を読む処理」は、この形で読み取りの回数を増やさずに満たす。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Pull` | `plugins/ndf/src/ndf/adapters/github_pulls.py` | 変更 | 項目 `draft: bool = False`・`node_id: str = ""` を足す | PR の状態に、Draft かどうかと GraphQL の node ID を持たせる |
| `Pull.from_rest` | 同上 | 変更 | `(cls, raw: dict) -> Pull`（変えない） | REST の `draft`（真のときだけ真）と `node_id` を読む |
| `Pull.from_graphql` | 同上 | 変更 | `(cls, raw: dict) -> Pull`（変えない） | GraphQL の `isDraft` と `id` を読む |

`PULL_FIELDS` には `isDraft id` を足す。応答に項目が無いとき（ほかの選択から作る `Pull`）は、`draft` を偽、`node_id` を空にする。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `Pull.from_rest`・`Pull.from_graphql` | `draft`・`isDraft` が真偽値でない | GitHub の応答の形の変化 | 読む関数の中 | 既定値で続ける（Draft でないとみなす） | 出力なし。今と同じ流れでマージを送り、Draft なら GitHub が断って今と同じ `not_ci` | 後始末なし。打ち直せる |

既定値で続ける理由: Draft でないとみなしても、マージを断られて今と同じ止まり方になるだけで、誤ってマージすることは無い。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Pull.from_rest` | `draft: true` で `draft` が真、`node_id` が応答の値 | `draft` が無い応答で偽 | `draft: null` で偽 |
| `Pull.from_graphql` | `isDraft: true` で真、`id` が node ID | `isDraft` が無い応答で偽 | — |

## GitHub への問い合わせ（Draft の解除・必須のチェック・解除のイベント）

満たす決定: 決定 1、決定 2、決定 3、決定 4、受け入れ条件 1・4

分け方の理由: 決定 4 のとおり、送る処理は `GitHub` のメソッドに置き、書き込みの制御（`write_gate`）と API の上限の扱いを `GitHub.graphql` に任せる。`write_gate` は文書の先頭が `mutation` かで書き込みを見分ける（`write_gate._mutation_kind`）ので、新しい制御は足さない。応答の読み方は GitHub を呼ばない関数にして、応答の形をテストで直接与えられるようにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `MergeOutcome` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 変更 | 項目 `merge_state: str = ""`・`base_ref: str = ""` を足す | 断られた後に読み直した PR の `mergeStateStatus` とマージ先を、呼び出し元へ渡す |
| `ReadyMark` | 同上 | 新設 | `NamedTuple(draft: bool, head_sha: str, base_ref: str, ready_at: Optional[str])` | mutation の応答の PR（Draft か・HEAD・マージ先・最後の解除の時刻）を持つ |
| `RollupRun` | 同上 | 新設 | `NamedTuple(run: dict, required: bool)` | 必須のチェックの問い合わせの 1 件を、REST の check run の形（`ci.check_of` が読む形）と必須かどうかで持つ |
| `ready_mark_of` | 同上 | 新設 | `(data: dict) -> ReadyMark` | mutation の応答の `markPullRequestReadyForReview.pullRequest` を読む |
| `rollup_runs_of` | 同上 | 新設 | `(repo: dict) -> tuple[list[RollupRun], bool]` | PR の HEAD の `statusCheckRollup` の実行を読み、続きのページがあるかを添える |
| `ready_at_of` | 同上 | 新設 | `(repo: dict) -> Optional[str]` | PR の最後の `READY_FOR_REVIEW_EVENT` の `createdAt` を読む |
| `GitHub.mark_ready` | `plugins/ndf/src/ndf/adapters/github.py` | 新設 | `(self, pull: Pull) -> ReadyMark` | `pull.node_id` で mutation `markPullRequestReadyForReview` を 1 回送り、応答を返す |
| `GitHub.required_rollup` | 同上 | 新設 | `(self, number: int) -> tuple[list[RollupRun], bool]` | PR の HEAD のチェックの実行を、必須かどうかと合わせて 1 回の GraphQL の要求で読む |
| `GitHub.ready_event_at` | 同上 | 新設 | `(self, number: int) -> Optional[str]` | PR の最後の Draft 解除のイベントの時刻を 1 回の GraphQL の要求で読む |
| `GitHub._merge_with` | 同上 | 変更 | 変えない | 直接のマージを断られた後の `MergeOutcome` に、読み直した PR の `merge_state` と `base_ref` を入れる（今の読み直し `after` の値を使い、読み取りは増やさない） |

問い合わせの文は `github_merge.py` の定数に置く。

- `MARK_READY_MUTATION`: `markPullRequestReadyForReview(input: {pullRequestId: $id})` の応答から `pullRequest { isDraft headRefOid baseRefName timelineItems(last: 1, itemTypes: [READY_FOR_REVIEW_EVENT]) { nodes { ... on ReadyForReviewEvent { createdAt } } } }` を選ぶ（設計書の決定 2 の「書く時点」。呼び出しは増えない）
- `REQUIRED_ROLLUP_QUERY`: `pullRequest(number:)` の `commits(last: 1)` の `statusCheckRollup { contexts(first: 100) { pageInfo { hasNextPage } nodes { ... on CheckRun { databaseId name status conclusion startedAt completedAt isRequired(pullRequestNumber: $number) } ... on StatusContext { context state createdAt isRequired(pullRequestNumber: $number) } } } }`
- `READY_EVENT_QUERY`: `pullRequest(number:) { timelineItems(last: 1, itemTypes: [READY_FOR_REVIEW_EVENT]) { nodes { ... on ReadyForReviewEvent { createdAt } } } }`

`rollup_runs_of` は、応答の 2 種類の実行を REST の check run の形へ変換する。変換した後の状態と結論は `ci.check_of` で読む（「既存の部品の再利用」）。

| 応答の種類 | 変換の規則 |
| --- | --- |
| `CheckRun` | REST の check run の形（`name`・`status`・`conclusion`・`started_at`・`completed_at`・`id`）へ変換する |
| `StatusContext` | `domains/release/required_checks.status_run` と同じ規則（結論の出ていない `pending` は実行中、ほかは終わった結論）で変換し、始まった時刻を `createdAt` にする |

`status_run` そのものは使えない。`status_run` は REST の commit status（`updated_at`・`id` を持つ）を受けるためである。

- `GitHub.mark_ready`
  - 事前条件: `pull.draft` が真で、呼び出し元が head のブランチ・マージ先・HEAD を突き合わせ終えている。`pull.node_id` が空なら、`PULL_ID_QUERY` で node ID を読んでから送る（読み取りが 1 回入る。`Pull` を node ID の無い選択から作った呼び出し元だけが通る）
  - 副作用: GitHub の PR を Draft でない状態にする（ネットワーク）
- `GitHub.required_rollup`・`GitHub.ready_event_at`
  - 副作用: GitHub の GraphQL の読み取り 1 回（ネットワーク）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `GitHub.mark_ready` | GitHub が要求を断った | 権限が無い・PR が閉じたなど（`GitHubError` の `passing` が偽） | `GitHub.graphql` が `GitHubError` を上げる | 呼び出し元へ返す（`ci_ready.mark` が `precondition` にする） | 呼び出し元の結果に任せる | 呼び出し元が記録を消す。権限が直れば打ち直せる |
| `GitHub.mark_ready` | 応答を受け取れない | 通信の切断・時間切れ・5xx・上限（`passing` が真） | 同上 | 呼び出し元へ返す（`ci_ready.mark` が `infra_wait` にする） | 同上 | 記録は残す。打ち直せる（決定 3） |
| `GitHub.required_rollup`・`GitHub.ready_event_at` | 読めない | 通信・上限・権限 | 同上 | 呼び出し元へ返す | `ndf ci merge` の `main` が今と同じ `_github_stopped`（`retry_after` があれば `infra_wait`、無ければ `unknown`） | 記録は残る。打ち直せる |
| `ready_mark_of` | 応答に `pullRequest` が無い | GitHub の応答の形の変化 | 読む関数の中 | 呼び出し元へ返す（`GitHubError` にする） | 同上 | 同上 |
| `rollup_runs_of` | 続きのページがある | 101 件以上のチェック | 読む関数の中 | 読めた分だけを返し、2 つ目の値（読み残しあり）を真にする | 呼び出し元が「読み切れていない必須のチェックがある」として待ちにする | 後始末なし |

`rollup_runs_of` で続きのページを読まずに待ちにする理由: 読めていない実行に必須のチェックがあるかは分からない。読めた分だけで「すべて通った」と決めると、待つべきチェックを見落としてマージを送る。期限（決定 2）で `not_ci` に止まるので、待ち続けることは無い。リリースの PR の読み取り（`domains/release/gather.py` の `UNREAD_CHECKS`）と同じ倒し方である。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `GitHub.mark_ready` | 無し（結果は呼び出し元が結果 JSON に書く） | — | node ID と token |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `GitHub.mark_ready` | `GitHub._send_admin_merge`（node ID を読んで mutation を送る） | `grep -n "_send_admin_merge\|PULL_ID_QUERY" plugins/ndf/src/ndf/adapters/github*.py` | 送り方（`self.graphql`）と `PULL_ID_QUERY` を使う。マージの関数なので、そのものは使えない |
| `rollup_runs_of` | `domains/release/gather.py` の `PULL_SELECTION`・`_contexts`、`domains/release/required_checks.status_run` | `grep -rn "statusCheckRollup\|def status_run" plugins/ndf/src` | 選択の形と `pending` の扱いに倣う。`_contexts` は結論の文字列だけを返し、始まった時刻と `isRequired` を持たないので使えない。`status_run` は REST の commit status の形を受けるので使えない |
| `ready_at_of`・`ready_event_at` | 無し | `grep -rn "READY_FOR_REVIEW\|timelineItems" plugins/ndf/src` が 0 件 | 新しく作る |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `GitHub.mark_ready` | 差し替えた GraphQL の応答から `ReadyMark` を返し、送った文書が mutation で引数が `pull.node_id` | `node_id` が空なら `PULL_ID_QUERY` を先に 1 回読む | 断られた誤り（`passing` が偽）と応答の無い誤り（`unreached`）を、そのまま `GitHubError` で上げる |
| `rollup_runs_of` | `CheckRun` と `StatusContext` を 1 件ずつ含む応答を、REST の形と `isRequired` に変換する | 実行が 0 件で空の並び | `hasNextPage` が真で 2 つ目の値が真 |
| `ready_at_of` | イベントが 1 件で、その `createdAt` | イベントが 0 件で None | — |
| `GitHub._merge_with` | 405 で断られた後の `MergeOutcome` に、読み直した PR の `merge_state` と `base_ref` が入る | — | — |

## Draft の解除と待ちの読み分け（`ci_ready`）

満たす決定: 決定 1、決定 2、決定 3、受け入れ条件 1・2・4

分け方の理由: 決定 2 の表の読み分けは、GitHub を呼ばない関数 `sort_after_ready` 1 つにする。表の行と期限・登録の猶予の判定を 1 か所に置き、時計と応答を引数で渡してテストで行ごとに確かめるためである。GitHub を呼ぶのは `mark` と `recover` だけにする。解除の記録の読み書きは `ReadyRecord` に集め、消す時点の判定（決定 2 の「消す時点」）は `finish` 1 つに置く。結果 JSON の停止理由から消すかを決めれば、`ndf ci merge` のどの経路で終わっても同じ規則で消える。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ReadyRecord` | `plugins/ndf/src/ndf/ci_ready.py` | 新設 | `NamedTuple(pr: int, reviewed: str, base: str, requested_at: str, ready_at: Optional[str])` | 解除の記録 1 件（時刻は ISO 8601 の UTC） |
| `ReadyRecord.load` | 同上 | 新設 | `(path: Path, pull: Pull, reviewed: str) -> Optional[ReadyRecord]` | 記録を読み、PR・レビューした HEAD・マージ先が今の PR と同じときだけ返す |
| `ReadyRecord.save` | 同上 | 新設 | `(self, path: Path) -> None` | 記録を書く（一時ファイルからの置き換え） |
| `ReadyRecord.drop` | 同上 | 新設 | `(path: Path) -> None` | 記録を消す（無ければ何もしない） |
| `mark` | 同上 | 新設 | `(hub: GitHub, pull: Pull, path: Path, reviewed: str, now: datetime) -> ReadyRecord \| dict` | 記録を書いてから Draft を外し、応答を突き合わせて、解除の時刻を書いた記録か、止まる結果を返す |
| `recover` | 同上 | 新設 | `(hub: GitHub, pull: Pull, record: ReadyRecord, path: Path) -> ReadyRecord` | 解除の時刻が空の記録に、Draft 解除のイベントの時刻（無ければ要求の時刻）を書いて返す |
| `Sorted` | 同上 | 新設 | `NamedTuple(action: str, cause: Optional[str], detail: str, retry_after: Optional[float] = None, behind: bool = False)` | 読み分けの結果。`action` は `merge`・`wait`・`stop` |
| `sort_after_ready` | 同上 | 新設 | `(pull: Pull, merge_state: str, runs: list[RollupRun], unread: bool, record: ReadyRecord, now: datetime, budget: float, grace: float, interval: float) -> Sorted` | 決定 2 の表と期限・登録の猶予で、送る・待つ・止まるを決める |
| `finish` | 同上 | 新設 | `(path: Path, out: dict) -> dict` | 結果 JSON がマージした結果か、`checks_pending`・`infra_wait` 以外の止まりなら記録を消し、`out` をそのまま返す |

- `ReadyRecord.load`
  - 事後条件: 返した記録の `pr`・`reviewed`・`base` は、`pull.number`・`reviewed`・`pull.base_ref` と同じである。違う記録と壊れた記録は None で、ファイルは消さない（次の `save` が上書きする）
- `mark`
  - 事前条件: `pull.draft` が真で、呼び出し元が head のブランチ・マージ先・HEAD を突き合わせ終えている
  - 事後条件: 返り値が記録なら、PR は Draft でなく、記録の `ready_at` に解除の時刻（応答のイベントの時刻。無ければ要求の時刻）がある。返り値が結果 JSON のとき、`mark` は記録を消さない。後で `finish` が、`infra_wait` のときだけ記録を残し、ほかの停止理由では消す
  - 副作用: 記録のファイル（書く）、GitHub の mutation 1 回
- `recover`
  - 事前条件: `record.ready_at` が None で、`pull.draft` が偽
  - 副作用: 記録のファイル（書く）、GitHub の読み取り 1 回
- `finish`
  - 副作用: 記録のファイル（消す）

`sort_after_ready` が読む値の出所は次のとおりである。

| 引数 | 出所 |
| --- | --- |
| `merge_state` | Draft を外した回は、断られた後の `MergeOutcome.merge_state`。打ち直しの回は、`ndf ci merge` が最初に読んだ PR の `merge_state` |
| `runs`・`unread` | `GitHub.required_rollup` |
| `budget` | テンプレートの値の表（`contracts/templates/params.json`）の `ci_budget` の既定の秒 |
| `grace` | `adapters/ci.py` の `no_checks_limit`（作業場所の設定の `ci.no_checks_seconds`、無ければ上限の設定 `ci.no-checks`） |
| `interval` | `adapters/ci.py` の `check_wait_interval` |

`budget` を `params.json` から読むのは、プランの CI の待ちの既定と同じ値を 1 か所に保つためである（ドキュメント再構成の `_ci_watch` も同じ表を読む）。`ndf ci merge` の引数に足さないので、`merge_unit` の渡す引数は `--ready` だけで済む。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `mark` | GitHub が解除を断った | 権限が無いなど（`GitHubError.passing` が偽） | `GitHub.mark_ready` の送出 | 止める | `precondition`。説明に「PR #N は Draft のまま」と GitHub の応答。終了コードは `precondition` の値 | `finish` が記録を消す。権限を直して打ち直せる |
| `mark` | 応答を受け取れない | `GitHubError.passing` が真 | 同上 | 止める | `infra_wait`。説明に「Draft を外す要求の結果を確かめられなかった」。`retry_after` は誤りの値 | 記録は残す。打ち直しで `recover` か `mark` をやり直す |
| `mark` | 応答の HEAD かマージ先が突き合わせた値と違う | 突き合わせた後の push・マージ先の変更 | `mark` の中で `ReadyMark` と突き合わせる | 止める | `refused`。説明に HEAD かマージ先が変わったことと「Draft は外れている」 | `finish` が記録を消す。ユニットの打ち直しは今の `refused` と同じ |
| `recover` | イベントを読めない | 通信・上限 | `GitHub.ready_event_at` の送出 | 呼び出し元へ返す | `main` の `_github_stopped`（`retry_after` があれば `infra_wait`） | 記録は残る。打ち直せる |
| `ReadyRecord.save` | 書けない | ディスク・権限 | `OSError` | 呼び出し元へ返す（上げる） | `ndf ci merge` が例外で落ちる（結果 JSON が無く、`merge_unit` は今と同じ `bad_report`） | mutation の前に書くので、書けなければ Draft は変えていない。打ち直せる |
| `sort_after_ready` | 期限を過ぎた | 要求の時刻＋`budget` を過ぎても待ちの行に当たる | 関数の中 | 止める | `not_ci`。説明に「Draft を外した後の必須のチェックを期限まで待った」と待っていたチェックの名前 | `finish` が記録を消す |

`ReadyRecord.save` の失敗を捕まえない理由: 記録を書けないまま mutation を送ると、応答を失ったときに解除後の待ちへ戻れない（決定 3）。書く前に落ちれば Draft は変わらず、打ち直しで同じ流れをやり直せる。

### 分岐の条件と結果

`sort_after_ready` は、上の行から順に当てて最初に当たった行の結果を返す。表の行は設計書の決定 2 の表と同じ順で、期限と猶予の判定を加えたものである。「必須のチェック」は `RollupRun.required` が真の実行を、名前ごとに `started_at` が最も新しい 1 件へ畳んだものを指す。状態と結論は `ci.check_of` で読む。「新しい実行」は、`started_at` が記録の `ready_at` より後の実行である。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `sort_after_ready` | PR の HEAD が記録の `reviewed` と違うか、マージ先が記録の `base` と違う | `stop`・`refused` |
| `sort_after_ready` | `merge_state` が `clean`・`has_hooks`・`unstable` | `merge` |
| `sort_after_ready` | `merge_state` が `dirty` | `stop`・`base_conflict` |
| `sort_after_ready` | `merge_state` が `behind` | `stop`・`not_ci`・`behind` が真 |
| `sort_after_ready` | `merge_state` が `unknown` | 待ちの行（下の「待ちの行の扱い」） |
| `sort_after_ready` | `merge_state` が上のどれでもなく `blocked` でもない（`draft` など） | `stop`・`github_merge.refusal_kind` と同じ種類 |
| `sort_after_ready` | `blocked` で、落ちた必須のチェックがある | `stop`・`check_failed`。説明に落ちたチェックの名前 |
| `sort_after_ready` | `blocked` で、進行中か待ちの必須のチェックがあるか、`unread` が真 | 待ちの行 |
| `sort_after_ready` | `blocked` で、必須のチェックがすべて通っていて、新しい実行の無い必須のチェックがある | 要求の時刻＋`grace` の内なら待ちの行。過ぎたら `stop`・`not_ci`。説明に「Draft を外した後に走り直さなかった必須のチェック（名前）があり、マージ先の規則が断った」 |
| `sort_after_ready` | `blocked` で、必須のチェックのすべてに新しい実行があり、すべて通っている（必須のチェックが 0 件を含む） | `stop`・`not_ci`。説明に「必須のチェックは Draft を外した後に走り直して通っているが、マージ先の規則が断った」 |

待ちの行の扱い: 今の時刻が要求の時刻＋`budget` を過ぎていれば `stop`・`not_ci`（異常系の表の期限の行）。過ぎていなければ `wait`・`checks_pending` で、返す値は次のとおりである。

| 値 | 中身 |
| --- | --- |
| `retry_after` | `interval` を、「期限まで」と「猶予の終わりまで（登録待ちの行だけ）」の近いほうの残りの秒で切り詰めた値（1 秒より短くしない） |
| 説明 | 待っているチェックの名前（登録待ちなら新しい実行の無いチェックの名前） |

分け方の理由: 期限の判定を行ごとに書かず「待ちの行の扱い」にまとめたのは、設計書の決定 2 の「期限」が、表で待ちになる行すべてに同じ規則で当たるためである。

- 繰り返しの終わる条件: 繰り返しは無い。待ちは `ndf ci merge` を終えて工程へ返す
- 計算量の注意: 実行の件数は 100 件まで（1 ページ）で、名前ごとの畳み込みは 1 回の走査である

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `CHECKS_PENDING` | 定数（停止理由の値 `checks_pending`） | `plugins/ndf/src/ndf/adapters/github_merge.py`（`MERGE_QUEUE_PENDING` の隣。`units_flow` と `ci_ready` が読む） | — |
| 解除の記録のファイル | 設定値（`--ready` の値） | `merge_unit` が決める回の保存先の `ready.json` | — |
| `checks_pending` の定義 | 契約 | `plugins/ndf/contracts/causes/checks_pending.json` | `ci_pending.json` と同じ `std_type`・`exit`・`route`・`retry`・`exhausted` で、`meaning` を「Draft を外した後に走り直した必須のチェックの結論を待っている」にする |

`checks_pending.json` の値を `ci_pending.json` に合わせる理由: どちらも「CI のチェックの結論が出ていない待ち」で、打ち直しの扱いを分ける理由が無い。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じユニットの `ndf ci merge` の打ち直し | 回の保存先の `ready.json` | 取らない。1 つのユニットのマージは `units_flow` が 1 本ずつ打つ（同じキーの `_Flow.settle` は同時に走らない） | mutation の前に記録を書くので、どこで中断しても、打ち直しは PR を読み直して Draft なら `mark`、Draft でなければ `recover` から続く |
| 別のユニットの `ndf ci merge` | 無し（回の保存先はユニットごとに別） | 不要 | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `ReadyRecord.load` | 同じ PR・HEAD・マージ先の記録を返す | ファイルが無いと None | PR・HEAD・マージ先のどれかが違う記録と、JSON として読めない記録で None |
| `mark` | 記録を書いた後に mutation を呼び、応答の解除の時刻を書いた記録を返す（記録を書いた時点で mutation がまだ呼ばれていないことを確かめる） | 応答にイベントが無ければ `ready_at` が要求の時刻 | 断られた誤りで `precondition`（説明に「Draft のまま」）、応答の無い誤りで `infra_wait`（「Draft のまま」と書かない。記録が残る）、応答の HEAD 違いで `refused`（説明に「Draft は外れている」） |
| `recover` | イベントの時刻を記録に書く | イベントが無ければ要求の時刻 | 読めない誤りをそのまま上げ、記録を変えない |
| `sort_after_ready` | 表の 10 行のそれぞれ（設計書のテスト設計の受け入れ条件 1 の各行を、この関数の入力で与える） | 期限ちょうどの時刻で止まりの側、猶予ちょうどで止まりの側。必須のチェック A は新しい実行があり B は前の成功だけのとき待ち（時間差の登録）。`retry_after` が期限までの残りで切り詰められる | `unread` が真で待ち |
| `finish` | マージした結果で記録を消す | `checks_pending`・`infra_wait` で記録を残す | `precondition`・`refused`・`not_ci`・`check_failed`・`base_conflict` で記録を消す |

## `ndf ci merge` の流れ（`--ready`）

満たす決定: 決定 1、決定 2、決定 3、受け入れ条件 1・2・3・4

分け方の理由: 今の `_merge` の本体を `_merge_checked` へ移し、`_merge` は `--ready` があれば `ci_ready.finish` で包むだけにする。記録を消す判定を、`_merge_checked` のいくつもの `return` に散らさないためである。断られた後の読み分けと送り直しは `_after_refusal` 1 つに置く。送り直しを 1 回に限る規則（決定 2 の「送るマージの回数」）を 1 か所で守るためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_add_merge_options` | `plugins/ndf/src/ndf/ci_cli.py` | 変更 | 変えない | 引数 `--ready <ファイル>` を足す（help に、突き合わせの後に Draft を外すこと、4 つの引数が必要なこと、`checks_pending` を返すことを書く） |
| `_invalid_args` | 同上 | 変更 | 変えない | `--ready` があり `--pr`・`--branch`・`--base`・`--reviewed` のどれかが無ければ、PR を読む前に `invalid` を返す |
| `_merge` | 同上 | 変更 | 変えない | `--ready` があれば `ci_ready.finish(Path(args.ready), _merge_checked(args))`、無ければ `_merge_checked(args)` を返す |
| `_merge_checked` | 同上 | 新設 | `(args: argparse.Namespace) -> dict` | 今の `_merge` の本体。`_before_reading` の直後に、Draft の PR は `ci_ready.mark`、記録のある Draft でない PR は `ci_ready.recover` と `sort_after_ready` を通し、送るときだけ今の流れへ進む |
| `_after_refusal` | 同上 | 新設 | `(args: argparse.Namespace, hub: GitHub, got: _Reading, outcome: MergeOutcome, record: ReadyRecord, resend: Callable[[], MergeOutcome]) -> dict` | Draft を外した回で直接のマージを断られたとき、必須のチェックを読み分け、送るなら 1 回だけ送り直し、待つなら `checks_pending` を返す |

- `_merge_checked`
  - 事後条件: Draft を外した回で送ったマージは最大 2 回、打ち直しの回は最大 1 回である。`--ready` が無い呼び出しと、記録の無い Draft でない PR では、今と同じ読み取りと送り方になる
  - 副作用: `ci_ready.mark`・`recover` を通じて記録のファイルと GitHub

`_merge_checked` で Draft の解除を置く場所は、`_before_reading` の直後で、`release_config.read_pair_of` より前である。`_before_reading` は `--match-head-commit` と `--reviewed` を突き合わせる。head のブランチとマージ先の突き合わせ（`_foreign`）は、その前の `_numbered_target` で済んでいる。設定の読み取りより前に置くのは、決定 1 の「突き合わせの直後に、ほかの読み取りを挟まない」ためである。

断られた後に `_after_refusal` へ入るのは、Draft を外した回で、`MergeOutcome` がマージされていないときだけである。ただし、`MergeOutcome` の種類が次のどれかなら入らない。キューの待ち（`MERGE_QUEUE_PENDING`）・`TARGET_MOVED`・方式の断り（`METHOD_REFUSED`）・承認の取り直しである。キューの待ちは今と同じ結果を返す（設計書のテスト設計の「キュー」の行）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_invalid_args` | `--ready` の組の引数が足りない | 呼び出し元の誤り | 引数の確かめ | 止める | `invalid`。説明に「--ready は --pr・--branch・--base・--reviewed と組で渡す」 | 記録に触れない。引数を直して打ち直す |
| `_after_refusal` | 送り直しも断られた | チェックの再実行・規則の変化 | `resend` の `MergeOutcome` | 止める | 今の分類（`_merged` が組む `refusal_kind` の種類） | `finish` が記録を消す |
| `_after_refusal` | 必須のチェックを読めない | 通信・上限 | `GitHub.required_rollup` の送出 | 呼び出し元へ返す | `main` の `_github_stopped` | 記録は残る。打ち直しで読み分けから続く |

### 単体テストの観点

設計書のテスト設計の受け入れ条件 1〜4 と「`Pull` の読み方」の行を確かめる。`ndf ci merge` を `main` から呼び、GitHub を差し替える（`plugins/ndf/tests/adapters/test_ci_cli_merge_ready.py`）。関数ごとの観点は次のとおりである。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_invalid_args` | 4 つの引数がそろえば通る | `--ready` が無ければ 4 つが無くても通る（今の呼び出し） | 1 つ欠けるごとに `invalid` で、PR を読む呼び出しが 0 回 |
| `_merge_checked` | Draft の PR で、mutation → マージの順に 1 回ずつ呼ばれる | 記録の無い Draft でない PR で、PR の読み取り 1 回・チェックとイベントの読み取り 0 回・mutation 0 回 | HEAD の違う PR で mutation 0 回・`refused` |
| `_after_refusal` | 断られた後に `clean` を読めば 1 回だけ送り直す | `unknown` で送り直さず `checks_pending` | 送り直しも断られれば今の分類で止まり、表を 2 度使わない（マージの呼び出しが 2 回） |

## 工程の待ち（`merge_unit` と待ちの一覧）

満たす決定: 決定 2（工程の側の待ち）、受け入れ条件 1

分け方の理由: 決定 2 は、`checks_pending` をマージキューの待ちと区別できる種類で待ちの一覧に載せると決めた。キューの待ちの例外 `Queued` を流用すると、`units_flow` の `except Queued` が受けてキューの一覧へ入れる。すると `units_queue.action` が、「キューに無い開いた PR」を打ち直し 1 回の後に失敗にする。そこで、例外 `ChecksPending` と一覧の欄を別に足し、打ち直しの時刻だけで動かす。期限は `ndf ci merge` が記録から決めるので、一覧の欄は期限を持たない（決定 2）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `merge_unit` | `plugins/ndf/src/ndf/progress/units_invoke.py` | 変更 | 変えない | `ndf ci merge` に `--ready <round_dir>/ready.json` を足し、結果が `checks_pending` なら `units_flow.ChecksPending` を上げる |
| `_start_unit` の中の `merge` | 同上 | 変更 | 変えない | `Queued` と同じく、`ChecksPending` にも打ち直しの `Ticket` を付けて上げ直す |
| `ChecksPending` | `plugins/ndf/src/ndf/progress/units_flow.py` | 新設 | `class ChecksPending(UnitsStopped)`（項目 `ticket: units_queue.Ticket`） | Draft を外した後のチェックの待ちで止まったユニット |
| `WAIT_KINDS` | 同上 | 変更 | `("infra_wait", MERGE_QUEUE_PENDING, CHECKS_PENDING)` | 打ち直しで続く停止理由に `checks_pending` を足す |
| `_Flow.settle` | 同上 | 変更 | 変えない | `ChecksPending` を受けたら `board.add_pending` へ載せる |
| `_Flow.poll` | 同上 | 変更 | 変えない | 打ち直しの時刻が来たチェックの待ちを一覧から外し、`settle(key, ticket.resend)` で打ち直す。キューの待ちの読み取りとは別に、時刻だけで決める |
| `_Flow.result` | 同上 | 変更 | 変えない | 終わる時点で一覧に残るチェックの待ちを、停止理由 `checks_pending` の失敗にする（次の起動で `remerge` から打ち直す） |
| `Board.add_pending` | `plugins/ndf/src/ndf/progress/units_queue.py` | 新設 | `(self, key: str, ticket: Ticket) -> None` | チェックの待ちを、今の時刻＋`ticket.retry_after` 秒の打ち直しの時刻と合わせて載せる |
| `Board.due_pending` | 同上 | 新設 | `(self) -> list[str]` | 打ち直しの時刻が来たチェックの待ちのキーを、一覧から外して返す |
| `Board.waiting`・`Board._target` | 同上 | 変更 | 変えない | 待ちの有無と次に起きる時刻に、チェックの待ちの打ち直しの時刻を含める |

- `merge_unit`
  - 副作用: `ndf ci merge` の子プロセス（今と同じ）。回の保存先の `ready.json` は子プロセスが書く
- `Board.add_pending`
  - 事前条件: `ticket.retry_after` が数値（`ndf ci merge` の `retry_after`）。無ければ方針 `test-triage.check-wait` の最初の間隔を使う

中断から起動し直したときは、今の `land(None)` → `units_flow.remerge` を通る。PR は開いたままキューに無いので、`queue.json` の無いユニットは `ticket.resend()`（`merge_unit`）を打つ。`ndf ci merge` は同じ `ready.json` から読み分けを続ける。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `merge_unit` | `ndf ci merge` が `checks_pending` を返した | 走り直したチェックが進行中 | 結果 JSON の停止理由 | 呼び出し元へ返す（`ChecksPending`） | 工程の結果には出ない（待ちの間）。終わる時点で残れば、ユニットの停止理由 `checks_pending` | 記録は `ndf ci merge` が残す。時刻が来たら打ち直す |
| `_Flow.poll` | 打ち直しも `checks_pending` | まだ進行中 | `settle` の例外 | 待ちに戻す（新しい `retry_after` で） | 同上 | 期限は `ndf ci merge` が決め、過ぎれば `not_ci` で止まる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `merge_unit` | `ndf ci merge` の引数に `--ready` と回の保存先の `ready.json` が入る | — | 結果が `checks_pending` で `ChecksPending`（`Queued` でない）を上げる |
| `_Flow`（待ちとほかのユニット） | チェックの待ちの間に別のユニットの起動とマージが進み、`retry_after` 秒の後（差し替えた時計）に同じ `--ready` で打ち直す | 打ち直しの時刻ちょうどで打ち直す | チェックの待ちを `units_queue.action` で扱うと「キューから外れた」で失敗になるので、その経路を通らないことを確かめる |
| `Board.due_pending` | 時刻が来たキーだけを返して一覧から外す | 時刻の前は空 | — |

## 手順書の記述

満たす決定: 決定 5、受け入れ条件 5

分け方の理由: 決定 5 のとおり、手順書を実装に合わせる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| 手順書の「テストを CI に寄せる」の 4 | `plugins/ndf/skills/development-workflow/SKILL.md` | 変更 | — | 「実装のプランは実装の後に Draft でない PR を出す（ステップ `pr`）」と「Draft の PR でも、ユニットのマージの前に工程が Draft を外す」を書き、`pr-draft` を消す |

### 異常系の処理

文書の変更なので、関数の失敗は無い。

### 単体テストの観点

`.md` の文言は照合しない（設計書のテスト設計の最後の段落）。設計 PR と実装 PR のレビューで、`pr-draft` が無く記述がステップ `pr` の振る舞いと合うことを読んで確かめる。
