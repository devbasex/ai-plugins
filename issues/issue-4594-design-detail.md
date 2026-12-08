# 実装の工程: ユニットの PR の Draft を外してマージする処理の詳細設計（#4594）

元の設計書: [issue-4594-design.md](./issue-4594-design.md)

この文書で使う語:

- **回**: ユニットの作業の 1 区切り。同じ HEAD についての実装のプランとマージの試みを束ねる。ユニットを始め直すと新しい回になり、HEAD が変われば `resume_of` が新しい回を始める。そのため、回の中では HEAD が変わらない
- **回の保存先**: 回ごとに別のディレクトリ（コードの `round_dir`）。その回の実装のプランの結果・レビューした HEAD（`reviewed-head`）・マージの結果の記録（`merge.json`）・解除の記録（`ready.json`）を置く。`--ready` の値はこのディレクトリである
- **呼び出し**: `ndf ci merge` を 1 回起動すること。1 つの回の中で、打ち直しのたびに新しい呼び出しになる。「Draft を外した呼び出し」は Draft を外す mutation を送った呼び出し、「打ち直しの呼び出し」は解除の記録がある状態で始まった呼び出しを指す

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
│   │   ├── ci.py                     名前ごとに選んだ実行を返す関数と、待ちの間隔の関数を公開する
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

依存の向き: `progress/units_*` → `ndf ci merge`（子プロセス。import はしない）。`ci_cli` → `ci_ready` → `adapters/github`・`adapters/github_merge`・`adapters/github_pulls`・`adapters/ci`・`progress/units_flow`・`core/plan/units_files`（`progress` の側は `ci_ready` を import しない）。`adapters/github` → `adapters/github_merge`・`adapters/github_pulls`。逆向きの import は無く、循環しない。

分け方の理由:

- Draft の解除と待ちの読み分けは、`ci_cli.py` に書かずに `ci_ready.py` へ分ける。`ci_cli.py` は 984 行あり、`ndf ci merge` の補助を `ci_plan.py`・`ci_queue.py` へ分けている前例に合わせる。表の読み分け（決定 2）は GitHub を呼ばない関数にし、テストで時計と応答を差し替えて表の行ごとに確かめられるようにする
- GitHub の問い合わせの文と応答の読み方は `github_merge.py`、送る処理は `github.py` に置く。管理者の迂回のマージ（`PULL_ID_QUERY`・`ADMIN_MERGE_MUTATION` と `_send_admin_merge`）と同じ分け方である（決定 4）
- 停止理由の値は `contracts/causes/` の 1 ファイルが 1 つの値を持つ。`checks_pending` を結果 JSON に出すため、定義を足す（設計書の「設計の結果」に足した）
- `ndf ci merge` の引数が変わるので、生成物の `contracts/schemas/io/ci.args.schema.json` を作り直す。作り直しは `plugins/ndf/bin/ndf check --write-spec` で行う（手で直さない。設計書の「設計の結果」に足した）

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/adapters/github_pulls.py` | 変更 | PR を読む型に Draft と node ID を足す | 無し | `Pull`、`PULL_FIELDS` | `Pull.from_rest`（変更）、`Pull.from_graphql`（変更） |
| `plugins/ndf/src/ndf/adapters/github_merge.py` | 変更 | Draft の解除と必須のチェックの問い合わせ文・応答の読み方を持つ | `adapters/ci` | `MergeOutcome`、`ReadyMark`（新設）、`RollupRun`（新設）、`Rollup`（新設） | `ready_mark_of`（新設）、`rollup_runs_of`（新設）、`ready_at_of`（新設） |
| `plugins/ndf/src/ndf/adapters/ci.py` | 変更 | `latest` の畳み方と待ちの間隔の規則を `ci_ready` からも使えるようにする | 無し | モジュール | 名前ごとに選んだ実行を返す関数（新設。`latest` はこれを使う）、`next_interval`（`_next_interval` を公開） |
| `plugins/ndf/src/ndf/adapters/github.py` | 変更 | Draft を外す mutation と 2 つの読み取りを送る | `github_merge`・`github_pulls` | `GitHub` | `mark_ready`（新設）、`required_rollup`（新設。ページを読む）、`ready_event_at`（新設）、`_merge_with`（変更） |
| `plugins/ndf/src/ndf/ci_ready.py` | 新設 | 回の保存先の証跡の確かめ・解除の記録・Draft の解除・待ちの読み分けを行う | `adapters/github`・`adapters/github_merge`・`adapters/ci`・`core/plan/files`・`core/plan/units_files`・`progress/units_flow` | `ReadyRecord`、`ReadyHeld`、`Sorted`、`Undrafted` | `round_evidence`、`ReadyRecord.load`、`ReadyRecord.save`、`ReadyRecord.drop`、`mark`、`recover`、`read_failure`、`sort_after_ready`、`finish` |
| `plugins/ndf/src/ndf/ci_cli.py` | 変更 | `ndf ci merge` に `--ready` を足し、Draft の解除と読み分けを流れへ入れる | `ci_ready` | モジュール | `_add_merge_options`（変更）、`_invalid_args`（変更）、`_merge`（変更）、`_merge_checked`（新設）、`_after_refusal`（新設） |
| `plugins/ndf/contracts/causes/checks_pending.json` | 新設 | 停止理由 `checks_pending` の意味と打ち直しの扱い | 無し | 契約のファイル | 無し |
| `plugins/ndf/contracts/schemas/io/ci.args.schema.json` | 変更 | 生成し直す | — | 生成物 | — |
| `plugins/ndf/src/ndf/progress/units_invoke.py` | 変更 | `merge_unit` が `--ready` と `--ready-budget` を渡し、`checks_pending` を待ちとして上げる | `units_flow` | モジュール | `merge_unit`（変更）、`_start_unit`（変更。前のバージョンの回で PR が Draft のときだけ、`review_base_blocks` を見てからレビューのステップから再開する）、`review_base_blocks`（新設）、`_ci_budget`（新設）、`_watching`（変更）、`_start_unit` の中の `merge`（変更）、`_start_unit` の中の `land`（変更） |
| `plugins/ndf/src/ndf/progress/units_flow.py` | 変更 | チェックの待ちの例外を受け、時刻が来たら打ち直す。起動し直した後も打ち直しの時刻を守る | `units_queue` | `MergeRetry`（新設）、`RetryNote`（新設）、`_Flow` | `merge_only`（新設）、`resume_of`（変更）、`WAIT_KINDS`（変更）、`remerge`（変更）、`_Flow.settle`（変更）、`_Flow.poll`（変更）、`_Flow.result`（変更） |
| `plugins/ndf/src/ndf/core/route/launch_scripts.py` | 変更 | ユニットのレビューの起動が、レビューが使った比較元を回の保存先（`reviewed-base`）へ書かせる | 無し | モジュール | `UNIT_REVIEW`（変更。`--reviewed-base-out` を足す） |
| `plugins/ndf/src/ndf/domains/crossreview/cli_args.py`・`cli.py` | 変更 | `ndf cross-review run` が、差分を取った起点をブランチかコミットかを区別して `--reviewed-base-out` のファイルへ書く | `domains/crossreview/outputs` | モジュール | 引数 `--reviewed-base-out`（新設）、`_output_paths`（変更）、`_write_reviewed`（変更） |
| `plugins/ndf/src/ndf/progress/units_queue.py` | 変更 | 待ちの一覧に、打ち直しの時刻を持つ「チェックの待ち」を足す | 無し | `Board`、`State` | `add_pending`（新設）、`due_pending`（新設）、`waiting`（変更）、`_target`（変更）、`_state_from_pull`（変更。`State.draft` に `Pull.draft` を入れる） |
| `plugins/ndf/skills/development-workflow/SKILL.md` | 変更 | 「テストを CI に寄せる」の 4 から `pr-draft` を消し、ステップ `pr` の振る舞いを書く | 無し | 手順書 | 無し |

クラス図は描き直さない。設計書には「構造」のセクションが無く、変える型は表の範囲に収まる。

| 種類 | 数 | 型 |
| --- | --- | --- |
| 項目を足す既存の型 | 2 | `Pull`・`MergeOutcome` |
| メソッドを足すか変える既存のクラス | 3 | `GitHub`・`_Flow`・`Board` |
| 新設の型 | 8 | `ReadyMark`・`RollupRun`・`Rollup`（`github_merge.py`）、`ReadyRecord`・`ReadyHeld`・`Sorted`（`ci_ready.py`）、`MergeRetry`・`RetryNote`（`units_flow.py`） |

## PR を読む型（Draft と node ID）

満たす決定: 決定 1、決定 4、受け入れ条件 1・3

分け方の理由: mutation は PR の node ID を引数に取るので、node ID を別に読むと、Draft の PR のマージで読み取りが 1 回増える。そこで、`ndf ci merge` がもともと読む PR の選択（`PULL_FIELDS` と REST の応答）から node ID も受け取る。決定 4 の代償の「node ID を読む処理」は、この形で読み取りの回数を増やさずに満たす。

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
| `rollup_runs_of` | 同上 | 新設 | `(repo: dict) -> tuple[list[RollupRun], Optional[str]]` | 1 ページの応答の `statusCheckRollup` の実行を読み、続きのページがあればその `endCursor` を添える |
| `ready_at_of` | 同上 | 新設 | `(repo: dict) -> Optional[str]` | PR の最後の `READY_FOR_REVIEW_EVENT` の `createdAt` を読む |
| `GitHub.mark_ready` | `plugins/ndf/src/ndf/adapters/github.py` | 新設 | `(self, pull: Pull) -> ReadyMark` | `pull.node_id` で mutation `markPullRequestReadyForReview` を 1 回送り、応答を返す |
| `Rollup` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `NamedTuple(head_sha: str, base_ref: str, runs: list[RollupRun], unread: bool, review_decision: Optional[str] = None)` | チェックを読んだときの PR の HEAD・マージ先と、そのコミットのチェックの実行、読み残しの有無を 1 つの応答の値として持つ |
| `GitHub.required_rollup` | 同上 | 新設 | `(self, number: int) -> Rollup` | PR の HEAD・マージ先と、その HEAD のチェックの実行を、必須かどうかと合わせて読む。続きのページは `endCursor` から読む（上限は下の定数） |
| `GitHub.ready_event_at` | 同上 | 新設 | `(self, number: int) -> Optional[str]` | PR の最後の Draft 解除のイベントの時刻を 1 回の GraphQL の要求で読む |
| `GitHub._merge_with` | 同上 | 変更 | 変えない | 直接のマージを断られた後の `MergeOutcome` に、読み直した PR の `merge_state` と `base_ref` を入れる（今の読み直し `after` の値を使い、読み取りは増やさない） |

問い合わせの文は `github_merge.py` の定数に置く。

- `MARK_READY_MUTATION`: `markPullRequestReadyForReview(input: {pullRequestId: $id})` の応答から `pullRequest { isDraft headRefOid baseRefName timelineItems(last: 1, itemTypes: [READY_FOR_REVIEW_EVENT]) { nodes { ... on ReadyForReviewEvent { createdAt } } } }` を選ぶ（設計書の決定 2 の「書く時点」。呼び出しは増えない）
- `REQUIRED_ROLLUP_QUERY`: `pullRequest(number:) { headRefOid baseRefName reviewDecision commits(last: 1) { nodes { commit { oid statusCheckRollup { contexts(first: 100, after: $cursor) { pageInfo { hasNextPage endCursor } nodes { ... on CheckRun { databaseId name status conclusion startedAt completedAt isRequired(pullRequestNumber: $number) } ... on StatusContext { context state createdAt isRequired(pullRequestNumber: $number) } } } } } } }`。PR の HEAD・マージ先とチェックを同じ要求で読むので、HEAD を読んだ時点とチェックを読んだ時点がずれない。2 ページ目からは、1 ページ目で読んだコミットの `oid` を `object(oid:)` で指してチェックの続きを読む（その間に push があっても、同じコミットのチェックを読み続ける）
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
- `GitHub.required_rollup`
  - 副作用: GitHub の GraphQL の読み取り 1 回。チェックが 100 件を超えるときは、ページの数だけ（`ROLLUP_PAGES` 回まで）
- `GitHub.ready_event_at`
  - 副作用: GitHub の GraphQL の読み取り 1 回（ネットワーク）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `GitHub.mark_ready` | GitHub が要求を断った | 権限が無い・PR が閉じたなど（`GitHubError` の `passing` が偽） | `GitHub.graphql` が `GitHubError` を上げる | 呼び出し元へ返す（`ci_ready.mark` が `precondition` にする） | 呼び出し元の結果に任せる | 呼び出し元が記録を消す。権限が直れば打ち直せる |
| `GitHub.mark_ready` | 応答を受け取れない | 通信の切断・時間切れ・5xx・上限（`passing` が真） | 同上 | 呼び出し元へ返す（`ci_ready.mark` が `infra_wait` にする） | 同上 | 記録は残す。打ち直せる（決定 3） |
| `GitHub.required_rollup`・`GitHub.ready_event_at` | 読めない | 通信・上限・権限 | 同上 | 呼び出し元へ返す | 呼び出し元の `ci_ready.read_failure` が結果を決める（下の「Draft の解除と待ちの読み分け」の異常系の表） | 同上 |
| `ready_mark_of` | 応答に `pullRequest` が無い | GitHub の応答の形の変化 | 読む関数の中 | 呼び出し元へ返す（`GitHubError` にする） | 同上 | 同上 |
| `GitHub.required_rollup` | 上限のページ数を読んでも続きがある | 1,000 件を超えるチェック | ページを読む繰り返しの中 | 読めた分を返し、`Rollup.unread` を真にする | 呼び出し元が、落ちたチェックがあっても止めずに待ちにする。期限で止まるときの説明に「チェックが多く、読み切れなかった」と読んだ件数を書く | 後始末なし |

続きのページを読んでから分類する理由: 同じ名前の実行は、新しいものが後のページに載ることがある。1 ページ目だけで分類すると、後のページの成功で覆った失敗で `check_failed` に止まるか、再試行のたびに同じ 1 ページ目を読んで期限まで待つ。そこで、分類の前に `endCursor` から続きを読み、すべてのページを合わせてから同じ名前の実行を比べる。ページ数には上限（`ROLLUP_PAGES`）を置き、読み切れなければ読み残しとして待ちに倒す。読み残しがあるときに落ちたチェックで止めないのは、読めていないページに同じ名前の新しい成功があるかもしれないためである。読み残しのまま期限に達したら `not_ci` で止まり、説明に読み残しを明示する。リリースの PR の読み取り（`domains/release/gather.py` の `UNREAD_CHECKS`）と同じ倒し方である。続きのページを読むのは、チェックが 100 件を超える PR だけである。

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
| `rollup_runs_of` | `CheckRun` と `StatusContext` を 1 件ずつ含む応答を、REST の形と `isRequired` に変換する。`startedAt` が null の `CheckRun` は `started_at` を空にする | 実行が 0 件で空の並び | `hasNextPage` が真で 2 つ目の値が `endCursor` |
| `GitHub.required_rollup` | 2 ページの応答を合わせた実行と、1 ページ目の `headRefOid`・`baseRefName`・`reviewDecision` を返す。2 ページ目の要求は 1 ページ目の `endCursor` とコミットの `oid` を引数に持つ | 1 ページで終われば要求は 1 回 | `ROLLUP_PAGES` ページを読んでも続きがあれば `unread` が真 |
| `ready_at_of` | イベントが 1 件で、その `createdAt` | イベントが 0 件で None | — |
| `GitHub._merge_with` | 405 で断られた後の `MergeOutcome` に、読み直した PR の `merge_state` と `base_ref` が入る | — | — |

## Draft の解除と待ちの読み分け（`ci_ready`）

満たす決定: 決定 1、決定 2、決定 3、受け入れ条件 1・2・4

分け方の理由: 決定 2 の表の読み分けは、GitHub を呼ばない関数 `sort_after_ready` 1 つにする。表の行と期限・登録の猶予の判定を 1 か所に置き、時計と応答を引数で渡してテストで行ごとに確かめるためである。GitHub を呼ぶのは `mark` と `recover` だけにする。解除の記録の読み書きは `ReadyRecord` に集め、消す時点の判定（決定 2 の「消す時点」）は `finish` 1 つに置く。結果 JSON の停止理由から消すかを決めれば、`ndf ci merge` のどの経路で終わっても同じ規則で消える。`ndf ci merge` が書く・消すファイルは、`--ready` が指すユニットの回の保存先の `ready.json` 1 つだけにする。ファイル名は `ci_ready` が決め、呼び手は選ばない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ReadyRecord` | `plugins/ndf/src/ndf/ci_ready.py` | 新設 | `NamedTuple(repo: str, pr: int, reviewed: str, base: str, requested_at: str, ready_at: Optional[str], interval: Optional[float] = None, seen: Optional[str] = None)` | 解除の記録 1 件（時刻は ISO 8601 の UTC）。`interval` と `seen` は、前の待ちで返した間隔と、そのときの待ちの状態の要約（下の「待ちの行の扱い」） |
| `round_evidence` | 同上 | 新設 | `(round_dir: Path, repo: str, pr: int, base: str, reviewed: str) -> Optional[dict]` | Draft の PR を外す前に、`--ready` が指すディレクトリが、ユニットの最新の回の保存先で、その回がマージだけを打ち直せる状態（`units_flow.merge_only` が真）かを確かめる。加えて、その回のレビューが読んだ PR（`reviewed-pr`）が対象のリポジトリの `--pr`、レビューが実際に使った比較元のブランチ（`reviewed-base`）が `--base` と同じかを確かめる。`repo` は、GitHub の照会と同じく `_target_repo` が決めたリポジトリである。違えば止まる結果（`precondition`）を返す |
| `ReadyRecord.load` | 同上 | 新設 | `(round_dir: Path, repo: str, pr: int, reviewed: str, base: str) -> Optional[ReadyRecord] \| dict` | 記録を読む。無ければ None。リポジトリ・PR・レビューした HEAD・マージ先が今の対象と同じ記録だけを返し、ほかの中身のファイルには止まる結果（`precondition`）を返す |
| `ReadyRecord.save` | 同上 | 新設 | `(self, round_dir: Path) -> None` | 記録を書く（一時ファイルからの置き換え） |
| `ReadyRecord.drop` | 同上 | 新設 | `(self, round_dir: Path) -> None` | ファイルの中身が自分と同じリポジトリ・PR・HEAD・マージ先の記録のときだけ消す |
| `mark` | 同上 | 新設 | `(hub: GitHub, pull: Pull, held: ReadyHeld, reviewed: str, now: datetime) -> ReadyRecord \| Undrafted \| dict` | PR を読み直して対象が変わっていないことを確かめ、記録を書いてから Draft を外し、応答を突き合わせて、解除の時刻を書いた記録か、止まる結果を返す。読み直した PR がもう Draft でなければ、何も送らず書かずに `Undrafted` を返す。記録を書いた直後に `held.record` へ入れる |
| `Undrafted` | 同上 | 新設 | `NamedTuple(pull: Pull)` | `mark` の再確認で PR がもう Draft でなかったことと、読み直した PR。呼び出し元は記録の有無で `recover`・`sort_after_ready` か今の流れへ分ける |
| `recover` | 同上 | 新設 | `(hub: GitHub, pull: Pull, held: ReadyHeld, now: datetime) -> ReadyRecord \| dict` | 解除の時刻が空の記録に、Draft 解除のイベントの時刻（無ければ要求の時刻）を書いて返す。読めなければ `read_failure` の結果を返す |
| `read_failure` | 同上 | 新設 | `(exc: GitHubError, what: str, record: ReadyRecord, now: datetime, budget: float) -> dict` | Draft を外す要求（`mark`）と、解除の後の読み取り（イベント・必須のチェック）の失敗を、打ち直せる `infra_wait` と、止まる `precondition`・`not_ci` に分ける。期限（記録の要求の時刻＋`budget`）までに打ち直せなければ、一時的な失敗でも `infra_wait` を返さない（下の「打ち直しの時刻と期限」） |
| `Sorted` | 同上 | 新設 | `NamedTuple(action: str, cause: Optional[str], detail: str, retry_after: Optional[float] = None, behind: bool = False, record: Optional[ReadyRecord] = None)` | 読み分けの結果。`action` は `merge`・`wait`・`stop`。待ちのときは、間隔と待ちの状態の要約を書き足した記録を `record` に持つ |
| `sort_after_ready` | 同上 | 新設 | `(merge_state: str, rollup: Rollup, record: ReadyRecord, now: datetime, budget: float, grace: float) -> Sorted` | 決定 2 の表と期限・登録の猶予で、送る・待つ・止まるを決める |
| `finish` | 同上 | 新設 | `(round_dir: Path, record: Optional[ReadyRecord], out: dict) -> dict` | この呼び出しが読んだか書いた記録があり、結果 JSON がマージした結果か、`checks_pending`・`infra_wait` 以外の止まりなら、その記録を消す。`out` をそのまま返す |

- `round_evidence`
  - 読むもの: `units_flow.round_state(round_dir.parent)` が返す回の状態（実装のプランの結果・マージの結果の記録 `merge.json` の種類・`reviewed-head`）と、回の保存先の `reviewed-pr`・`reviewed-base`。`round_state` が選んだ最新の回が `round_dir` でなければ止まる。古い回の保存先を指せば、その後に始まった回の結果を見ずに済んでしまうためである。`ci_ready` → `progress.units_flow` の向きで、`progress` は `ci_ready` を import しないので循環しない
  - 判定の共有: マージだけを打ち直せる回の条件は、`units_flow` に新設する `merge_only(state: RoundState, head: str) -> bool` 1 つに置き、`resume_of` と `round_evidence` の両方が使う。条件は、今の `resume_of` が `merge` を返す条件そのままである。実装のプランが成功し、マージの結果の記録が無いか待ちの停止理由（`WAIT_KINDS`。この設計で `checks_pending` を足す）で、`reviewed-head` が `head` と同じことである。比較元の記録（`reviewed-base`）は条件にしない。Draft を外さない PR のマージ再開を、今と同じに保つためである。`round_evidence` は `head` に `--reviewed` を渡す。プランの成功と HEAD だけで判定すると、マージが `refused`・`check_failed` などで止まった回も通る。その回は、工程では静的解析などから流し直す（`resume_of` の表）。手で `--ready` を付けた呼び出しがその工程を飛ばして Draft を外し、マージへ進むことになる
  - 呼ぶ時点: Draft の PR で、承認と方式の確かめの後、`mark` の前に 1 回呼ぶ（下の「`ndf ci merge` の流れ」の順 9）。Draft でない PR では呼ばない。Draft を変えない PR のマージは、`--ready` が無い今のマージと同じ条件で進めるためである。解除の記録がある Draft でない PR は、記録を書いた呼び出しがこの確かめを通っている
  - 対象の照合: 回のレビューと CI の対象だったリポジトリ・PR の番号・比較元を、初回の解除の前に照合する。どれかの記録が無いか違えば止まる。`ready.json` による対象の照合は、記録のまだ無い初回には効かないためである。値ごとの記録は次のとおりである
    - リポジトリと PR の番号: 今の `reviewed-pr`（`<所有者>/<リポジトリ>#<番号>`）を、対象のリポジトリと `--pr` と比べる（所有者とリポジトリの名前は大文字と小文字を区別しない）。対象のリポジトリは、今の `ndf ci merge` が GitHub を照会する先と同じく `_target_repo` で決める。`--repo` があればその値、無ければ作業場所の remote から決めた値である。`_merge_checked` は 1 回だけ決め、GitHub の照会（`_hub`）・`round_evidence`・`ReadyRecord.load`・解除の記録の `repo` に同じ値を渡す。`--repo` を省いた手での呼び出しでも、照会する先と照合する先が食い違わない。`reviewed-pr` は、ユニットのレビューの起動（`launch_scripts.UNIT_REVIEW`）が `ndf cross-review run --reviewed-pr-out` で書かせ、`pr-number` の PR と同じだと確かめた値である。違えば今も `reviewed-head` を消してプランを止めるので、プランが成功した回には、レビューが読んだ PR として必ず残る。同じコミットを別のリポジトリや別の番号の PR に出しても、この値は変わらない
    - 比較元: この設計で、`ndf cross-review run` に `--reviewed-base-out <ファイル>` を足す。レビューが差分を取った起点を、ブランチかコミットかを区別して 1 行で書く。書く値は次のとおりである
      - `--base` にブランチを渡した起動: `branch <ブランチ名>`。差分の起点はそのブランチの先頭で、マージ先との差分の全体をレビューしている
      - `--follow-base` の起動: `branch <PR のマージ先として読んだブランチ名>`。差分の起点は PR のマージ先で、上と同じく差分の全体をレビューしている
      - `--base` にコミットを渡した起動: `commit <SHA>`。差分の起点は利用者が渡したコミットで、PR のマージ先は MVV を読む先と、マージ先から入った変更を差し引くためにだけ使う（`reviewed_pr.synced_base`）。PR の途中のコミットを渡すと末尾だけのレビューになる
    - `round_evidence` は `branch <--base>` だけを受け付ける。`commit` の値は、渡したコミットがマージ先の先頭と同じでも受け付けない。マージ先との差分の全体をレビューしたと、記録からは確かめられないためである。ブランチ名が `--base`（`merge_unit` はスプリントのブランチを渡す）と違う値も受け付けない。別のブランチとの差分しかレビューしていない PR の Draft を外さないためである。どちらも `precondition` で止まり、説明にレビューの比較元と `--base` を書く
    - 書く時点: `--reviewed-out` を書く条件と同じ条件で、`--reviewed-out` より先に書く（`cli.py` の `_write_reviewed`）。そのため、新しいバージョンの回では、`reviewed-head` があれば必ず `reviewed-base` もある。`reviewed-head` があって `reviewed-base` が無い回は、前のバージョンの回だと見分けられる
    - 出力先の検査と片付け: `--reviewed-base-out` を今の `_output_paths` に加える。そのため、今の `_begin_run` の検査が、`--reviewed-out`・`--reviewed-pr-out` と同じく比較元の出力先にも当たる。出力先どうしが重なるか、どれかが `--findings` と同じファイルなら、片付けの前に止まる。前の起動が書いた比較元の出力も、`outputs.check` で確かめてから `outputs.clear_previous` で空に戻す。書くのは `outputs.write_recorded` で、ほかの 2 つの出力と同じ規則で記録を残す
    - ユニットのレビューの起動（`UNIT_REVIEW`）は、`--reviewed-pr-out` と並べて `--reviewed-base-out "$d/reviewed-base"` を足す。設定（`workflow.launch.review`）で起動を変えても、記録はレビューが実際に使った起点になる。PR のマージ先を後から変えても PR の番号と HEAD は変わらないが、`reviewed-base` はレビューの時点の値のまま残る。そのため、変更後のマージ先を `--base` に渡した手での呼び出しも止まる。`--base` を元のマージ先のままにすれば、読んだ PR のマージ先との照合（流れの順 4。`_foreign`）で `refused` になる
    - HEAD: `reviewed-head` と、読んだ PR の HEAD の両方で照合する（順 5 と順 9）
  - 前のバージョンの回: `reviewed-base` を書く前のバージョンで作られた回は、`reviewed-base` を持たない。工程は、PR が Draft のときだけレビューから再開して記録を作る（下の「工程の待ち」の「前のバージョンの回」）。過去のレビューがどの比較元を読んだかは記録に無いので、今の設定から記録を補うことはしない。手で `--ready` を付けた Draft の PR の呼び出しは、`round_evidence` が `precondition` で止まり、説明に工程から打ち直せばレビューをやり直すことを書く
  - 事後条件: None を返したとき、`round_dir` はユニットの最新の回で、その回はマージだけを打ち直せる状態（実装のプランが成功し、マージが止まっていない）で、レビューした HEAD は `--reviewed`、レビューが読んだ PR は `--repo` の `--pr`、レビューのマージ先は `--base` と同じである
  - 理由: `ndf ci merge` は公開のコマンドなので、`merge_unit` 以外から `--ready` を付けて呼ばれうる。`--reviewed` と `--pr` は呼び手が渡す値で、ユニットのレビューや CI を経た証拠にならない。回の保存先の記録を、工程と同じ条件で確かめれば、手で呼んだときも、レビューと CI を経ていない PR の Draft を外さない。`ready.json` による対象の照合は、記録のまだ無い初回には効かないので、初回の照合は `round_evidence` が受け持つ
- `ReadyRecord.load`
  - 事後条件: 返した記録の `repo`・`pr`・`reviewed`・`base` は、今の対象と同じである
  - 比べる値は、リポジトリが `_target_repo` の値（`--repo` があればその値、無ければ作業場所の remote から決めた値。GitHub の照会と同じ値）、ほかが引数（`--pr`・`--reviewed`・`--base`）である。remote から決めるときも git を読むだけで GitHub は呼ばない。PR を読まずに比べられるので、`ndf ci merge` は PR を読む前に記録を読む（下の「`ndf ci merge` の流れ」の順 2）
  - JSON として読めないファイル、解除の記録の形でないファイル、別のリポジトリ・PR・HEAD・マージ先の記録では、ファイルを書き換えず消さずに `precondition` を返す。回の保存先は回ごとに別で、同じ回の中では HEAD が変わらない（HEAD が変われば `resume_of` が新しい回を始める）ので、正しく使われていれば違う記録は置かれない
- `mark`
  - 事前条件: `pull.draft` が真で、呼び出し元が突き合わせ・承認の証跡・方式の確かめを終えている（下の「`ndf ci merge` の流れ」）
  - 期限: `held.record` に同じ対象の前の記録があり、その要求の時刻＋`budget` を今の時刻が過ぎていれば、Draft を外す要求を送らず、記録も書き直さずに `not_ci` を返す。説明に「Draft を外す要求の結果を期限まで確かめられなかった」と書く。`finish` が記録を消し、打ち直しは予約されない
  - 送る直前の再確認: 期限の判定の後、記録を書く前に、PR を順 4 と同じ読み取りでもう 1 度読む。最初の照合（順 4・5）の後には承認の証跡と方式の照会が挟まり、その間に push されうるためである。読み直した PR に応じて、次のように分ける
    - HEAD が `--reviewed`、マージ先が `--base`、head のブランチが `--branch` のどれかと違う: 記録を書かず mutation も送らずに `refused` で止まる。説明に、最初の照合の後に HEAD かマージ先が変わったことと「Draft は変えていない」を書く
    - もう Draft でない: mutation を送らず、記録も書かずに、読み直した PR を `Undrafted` に包んで返す。前の呼び出しの解除の要求が、応答を失った後に GitHub で反映されていた場面と、人が外した場面である。呼び出し元の `_merge_checked` は、`held.record` があれば、最初から Draft でなかった記録のある PR と同じく `recover`（`ready_at` が空のときだけ）と `sort_after_ready` を通し、表が `merge` のときだけ送る。記録が無ければ、記録の無い Draft でない PR と同じ今の流れへ進む。前の要求で外れた PR を記録の無い流れへ進めると、走り直した必須のチェックを待たずにマージを送り、断られて工程が止まるためである
  - 再確認の読み取りの失敗: 順 4 の PR の照会の失敗と同じく、`held.record` の有無で分ける（下の「`ndf ci merge` の流れ」の、順 4〜7 の失敗の段落）。前の `infra_wait` で残った記録があれば `read_failure` に渡し、記録の要求の時刻からの期限と、GitHub の示した秒を当てる。記録が無ければ（初回の解除の前）、今と同じ `_github_stopped` である。`mark` は再確認の後に記録を書くので、初回の再確認の失敗では記録が無い
  - 再確認で防げない範囲: GitHub の `markPullRequestReadyForReview` は HEAD やマージ先を条件に取らない（設計書の決定 1 の「設計上の制約」）。そのため、再確認の読み取りの応答から mutation が GitHub に届くまでの短い間の push は防げない。この場合は、mutation の応答の HEAD とマージ先で気づき、マージを送らずに `refused` で止まる（異常系の表）。Draft は外れたままで、`ready_for_review` で動くワークフローやレビューの依頼は取り消せない
  - 応答を受け取れない失敗は `read_failure` に渡し、期限の判定と待つ秒の決め方を解除の後の読み取りと同じにする
  - 記録の持ち回り: `ReadyRecord.save` が成功した直後、mutation を送る前に `held.record` へ書いた記録を入れる。そのため、`mark` が止まる結果（dict）を返したときも、`_merge` は書いた記録を持っており、`finish` が停止理由に応じて消すか残すかを決められる。`held.record` に既に同じ対象の記録（前の `infra_wait` で残ったもの）があれば、その要求の時刻を引き継いで書く。打ち直すたびに要求の時刻を新しくすると、期限が延び続けるためである
  - 事後条件: 返り値が記録なら、PR は Draft でなく、記録の `ready_at` に解除の時刻（応答のイベントの時刻。無ければ要求の時刻）がある。返り値が `Undrafted` なら、mutation は送っておらず、記録のファイルも `held.record` も変えていない。返り値が結果 JSON のとき、`mark` は記録を消さない。後で `finish` が、`infra_wait` のときだけ記録を残し、ほかの停止理由では消す
  - 副作用: 記録のファイル（書く）、GitHub の PR の読み取り 1 回（送る直前の再確認）と mutation 1 回
- `recover`
  - 事前条件: `held.record` に、`ReadyRecord.load` が読んだ記録が入っている。その `ready_at` が None で、`pull.draft` が偽
  - 副作用: 記録のファイル（書く）、GitHub の読み取り 1 回
- `finish`
  - 副作用: 記録のファイル（消す）。この呼び出しが記録を読んでも書いてもいないとき（引数の誤り・回の保存先の確かめで止まった・別の中身のファイルで止まった）は、ファイルに触れない

`sort_after_ready` が読む値の出所は次のとおりである。

| 引数 | 出所 |
| --- | --- |
| `merge_state` | Draft を外した呼び出しでは、断られた後の `MergeOutcome.merge_state`。打ち直しの呼び出しでは、`ndf ci merge` が最初に読んだ PR の `merge_state` |
| `rollup` | `GitHub.required_rollup`。PR の HEAD・マージ先と、そのコミットのチェックを同じ応答から読んだもの |
| `budget` | `ndf ci merge` の引数 `--ready-budget`（秒）。無ければテンプレートの値の表（`contracts/templates/params.json`）の `ci_budget` の既定の秒 |
| `grace` | `adapters/ci.py` の `no_checks_limit`（作業場所の設定の `ci.no_checks_seconds`、無ければ上限の設定 `ci.no-checks`） |

`budget` を引数で受ける理由: 利用者はスプリントの実行で `ci_budget` を変えられる（`ctx.run.overrides`）。`units_invoke._watching` はマージキューの待ちにその値を使っている。Draft を外した後の待ちだけが既定の秒で決まると、指定より長く待つか、早く打ち切る。そこで `merge_unit` が `_watching` と同じ規則で求めた秒を `--ready-budget` で渡す。規則は `units_invoke` の 1 つの関数にまとめ、`_watching` と `merge_unit` の両方が使う。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `round_evidence` | 最新の回の保存先でない・マージだけを打ち直せる回でない（プランが成功していない・マージが止まった）・`reviewed-head` が違う・`reviewed-pr` か `reviewed-base` が無いか対象と違う | 手で呼んだときの誤り、レビューや CI を経ていない回、工程では流し直す回、別のリポジトリ・PR・マージ先に対する呼び出し、別のブランチと比べたレビュー、手で呼んだ前のバージョンの回 | 関数の中 | 止める | `precondition`。説明に、確かめられなかった証跡（最新の回・プランの成功・マージの結果・レビューした HEAD・レビューした PR・レビューの比較元）と「Draft は変えていない」。`reviewed-base` が無ければ、工程から打ち直せば前のバージョンの回を移すこと | ファイルに触れない。証跡がそろってから打ち直す |
| `ReadyRecord.load` | 解除の記録でないか、別の対象の記録がある | 誤ったパスの指定 | 関数の中 | 止める | `precondition`。説明に「`ready.json` が今の PR の解除の記録でない」とファイルのパス | ファイルに触れない |
| `mark` | GitHub が解除を断った | 権限が無いなど（`GitHubError.passing` が偽） | `GitHub.mark_ready` の送出 | 止める | `precondition`。説明に「PR #N は Draft のまま」と GitHub の応答。終了コードは `precondition` の値 | `finish` が記録を消す。権限を直して打ち直せる |
| `mark` | 応答を受け取れない | `GitHubError.passing` が真 | 同上 | `read_failure` に渡す | 期限までに打ち直せれば `infra_wait`。説明に「Draft を外す要求の結果を確かめられなかった」。`retry_after` は下の「打ち直しの時刻と期限」で決める。打ち直せなければ `not_ci` | `infra_wait` では記録を残し、打ち直しで `recover` か `mark` をやり直す。`not_ci` では `finish` が記録を消す |
| `mark` | 前の記録の期限を過ぎている | 解除の要求が期限まで届かなかった | `mark` の最初で `held.record` の要求の時刻を見る | 止める（要求を送らない） | `not_ci`。説明に「Draft を外す要求の結果を期限まで確かめられなかった」 | `finish` が記録を消す。打ち直しは予約されない |
| `mark` | 送る直前の再確認で、PR の HEAD・マージ先・head のブランチが引数と違う | 最初の照合の後の push・マージ先の変更 | `mark` の中の PR の読み直し | 止める（要求を送らず、記録を書かない） | `refused`。説明に、最初の照合の後に HEAD かマージ先が変わったことと「Draft は変えていない」 | ファイルに触れない（前の記録があれば `finish` が消す）。ユニットの打ち直しは今の `refused` と同じ |
| `mark` | 応答の HEAD かマージ先が突き合わせた値と違う | 再確認の読み取りから mutation が届くまでの間の push・マージ先の変更 | `mark` の中で `ReadyMark` と突き合わせる | 止める | `refused`。説明に HEAD かマージ先が変わったことと「Draft は外れている」 | `finish` が記録を消す。ユニットの打ち直しは今の `refused` と同じ |
| `recover`・`_after_refusal` | イベントか必須のチェックを一時的に読めない（期限の前） | 通信の切断・時間切れ・5xx・上限（`GitHubError.passing` が真） | `GitHub.ready_event_at`・`GitHub.required_rollup` の送出 | `read_failure` が `infra_wait` を返す | `infra_wait`。`retry_after` は誤りの値、無ければ `check_wait_interval()`。説明に「Draft を外した後の読み取りに失敗した」と読んだもの | 記録は残る。`infra_wait` は `units_flow.WAIT_KINDS` に入るので、工程が時刻を置いてマージだけを打ち直す |
| `recover`・`_after_refusal` | イベントか必須のチェックを一時的に読めない（期限の後） | 同上 | 同上 | `read_failure` が `not_ci` を返す（打ち直しを予約しない） | `not_ci`。説明に「Draft を外した後の読み取りが期限まで失敗し続けた」と最後の GitHub の誤り | `finish` が記録を消す |
| `recover`・`_after_refusal` | 権限などで読めない | `GitHubError.passing` が偽 | 同上 | `read_failure` が `precondition` を返す | `precondition`。説明に GitHub の応答 | `finish` が記録を消す。権限を直して打ち直すと、Draft でない PR の今の流れになる |
| `ReadyRecord.save` | 書けない | ディスク・権限 | `OSError` | 呼び出し元へ返す（上げる） | `ndf ci merge` が例外で落ちる（結果 JSON が無く、`merge_unit` は今と同じ `bad_report`） | mutation の前に書くので、書けなければ Draft は変えていない。打ち直せる |
| `sort_after_ready` | 期限を過ぎた | 要求の時刻＋`budget` を過ぎても待ちの行に当たる | 関数の中 | 止める | `not_ci`。説明に「Draft を外した後の必須のチェックを期限まで待った」と待っていたチェックの名前。読み残しがあれば「チェックが多く、読み切れなかった」と読んだ件数 | `finish` が記録を消す |

`read_failure` を `main` の `_github_stopped` に任せない理由: `_github_stopped` は `retry_after` の無い失敗（通信の切断・5xx）を `unknown` にする。`unknown` は `WAIT_KINDS` に無いので、Draft 解除の応答を失った後に一時的な失敗が重なると、工程は記録から自動で続けずに止まる。解除の後の読み取りは、記録が残っていればやり直せるので、一時的な失敗を打ち直せる待ちにする。ただし打ち直しには、チェックの待ちと同じ期限（要求の時刻＋`budget`）を当てる。期限は `sort_after_ready` の待ちの行だけでなく、`read_failure` でも確かめる。照会が失敗し続けるユニットが、`ci_budget` を過ぎても `ndf ci merge` の起動と GitHub の照会を繰り返さないためである（Value 2「費用・時間・繰り返しの上限に当たれば、手を広げずにやめるか縮める」）。`mark` の応答を受け取れない失敗も、同じ `read_failure` に通す。PR が Draft のままなら打ち直しは `recover` を通らないので、`mark` の側でも期限を見ないと、解除の要求が届かないユニットが `ci_budget` の後も起動・PR の照会・解除の要求の再送を繰り返すためである。

打ち直しの時刻と期限: `read_failure` は、一時的な失敗の次に読み直す時刻を次の表で決める。期限は記録の要求の時刻＋`budget` である。

| 失敗の種類 | 次に読み直すまでの秒 | 期限との関係 |
| --- | --- | --- |
| GitHub が再開までの秒を示した（`GitHubError.retry_after` がある。利用上限など） | GitHub が示した秒をそのまま使い、切り詰めない | 示された再開の時刻が期限以降なら、照会を予約せずに `not_ci` で止まる。説明に「GitHub の利用上限の回復が期限より後」と回復の時刻 |
| GitHub が秒を示さない（通信の切断・5xx） | `check_wait_interval()` を期限までの残りで切り詰めた秒（1 秒より短くしない） | 今の時刻が期限以降なら `not_ci` で止まる |

GitHub が示した秒を切り詰めない理由: 期限の時刻に起動しても、利用のクォータはまだ戻っておらず、同じ失敗で起動を 1 回余分に使うだけである。

`ReadyRecord.save` の失敗を捕まえない理由: 記録を書けないまま mutation を送ると、応答を失ったときに解除後の待ちへ戻れない（決定 3）。書く前に落ちれば Draft は変わらず、打ち直しで同じ流れをやり直せる。

### 分岐の条件と結果

`sort_after_ready` は、上の行から順に当てて最初に当たった行の結果を返す。表の行は設計書の決定 2 の表と同じ順で、期限と猶予の判定を加えたものである。

「必須のチェック」は、`RollupRun.required` が真の実行を名前ごとに 1 件へ畳んだものを指す。畳み方は `ndf ci watch` と同じ `adapters/ci.py` の規則を使う（#3594 で直した後の `latest`）。

- 同じ名前に skipped でない実行があれば、skipped の実行を候補から外す（#3594）
- 残りから `_newness` の順で最も新しい 1 件を選ぶ。始まった時刻も終わった時刻も無い実行（キューに入った再実行）は最も新しいとみなす

`ci_ready` は畳んだ実行の時刻も使うので、`ci.py` に「名前ごとに選んだ実行そのものを返す関数」を置き、`latest` もそれを使うように分ける。規則を 2 か所に書かない。状態と結論は `ci.check_of` で読む。

「新しい実行」は、選んだ実行の始まった時刻が記録の `ready_at` より後のもの、または始まった時刻が無いもの（まだ始まっていない再実行。登録は解除の後である）である。実行を選ぶ順序（上の畳み方）と、新しい実行かどうかの判定は、別の情報として扱う。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `sort_after_ready` | `rollup` の HEAD が記録の `reviewed` と違うか、マージ先が記録の `base` と違う | `stop`・`refused`。チェックは分類に使わない |
| `sort_after_ready` | `merge_state` が `clean`・`has_hooks`・`unstable` | `merge` |
| `sort_after_ready` | `merge_state` が `dirty` | `stop`・`base_conflict` |
| `sort_after_ready` | `merge_state` が `behind` | `stop`・`not_ci`・`behind` が真 |
| `sort_after_ready` | `merge_state` が `unknown` | 待ちの行（下の「待ちの行の扱い」） |
| `sort_after_ready` | `merge_state` が上のどれでもなく `blocked` でもない（`draft` など） | `stop`・`github_merge.refusal_kind` と同じ種類 |
| `sort_after_ready` | `blocked` で、`rollup.unread` が真 | 待ちの行（読めたページの失敗では止めない） |
| `sort_after_ready` | `blocked` で、新しい実行で落ちた必須のチェックがある | `stop`・`check_failed`。説明に落ちたチェックの名前 |
| `sort_after_ready` | `blocked` で、`rollup.review_decision` が `REVIEW_REQUIRED` か `CHANGES_REQUESTED` | 猶予を待たずに `stop`・`not_ci`。説明に「必須のレビューがそろっていない（GitHub の `reviewDecision` の値）ため、マージ先の規則が断った」。チェックの状態や登録を待っても、レビューがそろわない限りマージできないためである。新しい実行で落ちたチェックの行の次、解除の時刻以前に始まった実行の失敗の行と、チェックの進行中・登録待ちの行より先に当てる（新しい実行で落ちたチェックがあれば、修正の経路へ進む `check_failed` を優先する） |
| `sort_after_ready` | `blocked` で、失敗した必須のチェックがあり、その実行の開始時刻がすべて記録の `ready_at` 以前である（「新しい実行」に当たらない。`ready_at` と同じ時刻もこの行） | 要求の時刻＋`grace` の内なら待ちの行（解除の後の実行がまだ登録されていないかもしれない。説明に、新しい実行を待っているチェックの名前）。過ぎたら `stop`・`check_failed`。説明に落ちたチェックの名前と「Draft を外した後の実行が現れなかった」 |
| `sort_after_ready` | `blocked` で、進行中か待ちの必須のチェックがある | 待ちの行 |
| `sort_after_ready` | `blocked` で、必須のチェックが一覧に 1 件も無い | 要求の時刻＋`grace` の内なら待ちの行（必須のチェックがまだ登録されていないかもしれない）。過ぎたら `stop`・`not_ci`。説明に「Draft を外した後、必須のチェックが一覧に 1 件も現れず、マージ先の規則が断った」 |
| `sort_after_ready` | `blocked` で、必須のチェックがすべて通っていて、新しい実行の無い必須のチェックがある | 要求の時刻＋`grace` の内なら待ちの行。過ぎたら `stop`・`not_ci`。説明に「Draft を外した後に走り直さなかった必須のチェック（名前）があり、マージ先の規則が断った」 |
| `sort_after_ready` | `blocked` で、必須のチェックが 1 件以上あり、そのすべてに新しい実行があり、すべて通っている（断る理由を応答から特定できない） | 要求の時刻＋`grace` の内なら待ちの行（まだ一覧に現れていない必須のチェックがあるかもしれない）。過ぎたら `stop`・`not_ci`。説明に「一覧の必須のチェックは Draft を外した後に走り直して通っているが、マージ先の規則が断った」と通ったチェックの名前 |

開始時刻が解除の時刻以前の実行の失敗で、すぐに止めない理由: 名前ごとに選ぶのは最も新しい実行なので、選んだ実行の開始時刻が解除の時刻以前なら、その名前の解除の後の実行はまだ一覧に無い。Draft を外す前に成功を確かめた後でも、外す前に始まった別の実行（別のイベントで動いた実行など）が後から失敗で終わり、一覧に現れることがある。解除の後の実行は順に登録されるので、登録前に止めると、解除の後の実行が通るはずの PR までマージの工程が止まる。そこで、この行は登録待ちの行と同じく猶予の内は待ち、`retry_after` も猶予の終わりまでの残りで切り詰める。猶予を過ぎても新しい実行が無ければ、走り直さないチェックの失敗として確定させる。新しい実行で落ちたチェックは、解除の後の結果なので待たずに止める。この行をレビューの不足の行より後に置くのは、レビューの不足が分かっている PR で登録の猶予を待たず、打ち直しの起動と照会を増やさないためである（Value 2）。猶予を待つと、レビューを手配できる利用者への知らせも遅れる（Value 5）。

一覧の必須のチェックがすべて新しい成功でも猶予まで待つ理由: `isRequired` は一覧に載った実行にしか付かないので、一覧から「必須の名前がすべてそろった」とは確かめられない。必須のチェック A が先に登録されて通り、B がまだ一度も一覧に現れていない場面も、この行に入る。すぐに止めると、後から B が登録されて通る PR まで `not_ci` で止める。代償として、レビューの不足など本当にチェック以外の理由で断られた場面も、猶予の分だけ止まるのが遅れる。

必須のチェックが 0 件のときに猶予まで待つ理由: `isRequired` は一覧に載った実行に付く値である。Draft を外した直後は、必須のチェックがまだ 1 件も登録されていないことがあり、0 件を「必須のチェックが無い」と読むと、走り始める前に `not_ci` で止まる。必須のチェックの規則を別に読む方法（ブランチの保護の照会）は、読み取りが 1 回増え、規則の種類（ruleset・保護）ごとに読み方が分かれるので採らない。本当に必須のチェックが無いリポジトリでは、`blocked` の理由はチェックでないので、猶予の分だけ止まるのが遅れる（設計書の決定 2 の代償と同じ）。

待ちの行の扱い: 今の時刻が要求の時刻＋`budget` を過ぎていれば `stop`・`not_ci`（異常系の表の期限の行）。過ぎていなければ `wait`・`checks_pending` で、返す値は次のとおりである。

| 値 | 中身 |
| --- | --- |
| `retry_after` | 次の間隔を、「期限まで」と「猶予の終わりまで（登録待ちの行と、開始時刻が解除の時刻以前の実行の失敗の行だけ）」の近いほうの残りの秒で切り詰めた値（1 秒より短くしない） |
| 次の間隔 | `Watch` と `units_queue.Board` と同じ方針 `test-triage.check-wait` の規則（`adapters/ci.py` の `_next_interval` を公開の関数にして使う）。記録に前の間隔が無ければ最初の間隔、待ちの状態の要約が前と同じなら倍率で伸ばし（上限は `max_interval`）、変わっていれば縮める |
| 待ちの状態の要約（`seen`） | `merge_state` と、必須のチェックの名前・状態・結論の並び。記録に書き、次の打ち直しで比べる |
| 説明 | 待っているチェックの名前（登録待ちなら新しい実行の無いチェックの名前） |

間隔を記録に持つ理由: 待ちの打ち直しのたびに、`ndf ci merge` の起動 1 回・PR の読み取り 1 回・チェックの読み取り 1 回が起きる。毎回最初の間隔に戻すと、状態の変わらない長い CI の間も最初の間隔で打ち直し続ける。`ndf ci merge` は打ち直しのたびに新しいプロセスなので、前の間隔と状態は記録に置く。

分け方の理由: 期限の判定を行ごとに書かず「待ちの行の扱い」にまとめたのは、設計書の決定 2 の「期限」が、表で待ちになる行すべてに同じ規則で当たるためである。

- 繰り返しの終わる条件: 繰り返しは無い。待ちは `ndf ci merge` を終えて工程へ返す
- 計算量の注意: 実行の件数は `ROLLUP_PAGES` ページ分まで（1 ページ 100 件）で、名前ごとの畳み込みは 1 回の走査である

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `CHECKS_PENDING` | 定数（停止理由の値 `checks_pending`） | `plugins/ndf/src/ndf/adapters/github_merge.py`（`MERGE_QUEUE_PENDING` の隣。`units_flow` と `ci_ready` が読む） | — |
| `READY_FILE` | 定数（解除の記録のファイル名） | `plugins/ndf/src/ndf/ci_ready.py` | `ready.json`（`--ready` が指す回の保存先の中） |
| `ROLLUP_PAGES` | 定数（必須のチェックを読むページの上限） | `plugins/ndf/src/ndf/adapters/github_merge.py` | 10（1,000 件） |
| 記録の形のマーカー | 記録のファイルの項目 `kind` | `ready.json` | `ndf-ready-record`。この値の無いファイルは解除の記録とみなさない |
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
| `round_evidence` | プランが成功し、`reviewed-head` が `--reviewed`、`reviewed-pr` が対象のリポジトリの `--pr`、`reviewed-base` が `--base` と同じ最新の回で None（`reviewed-pr` の所有者の大文字と小文字だけが違っても None）。`merge.json` が `checks_pending`・`infra_wait`・`merge_queue_pending` の回でも None | — | 結果の無い回・止まった回・`reviewed-head` の違う回・`reviewed-pr` の無い回か違う回（同じ HEAD で別の PR か別のリポジトリ）・`reviewed-base` の無い回・`branch` で値が `--base` と違う回（PR のマージ先を後から変えて変更後の値を `--base` に渡した呼び出しと、設定で別のブランチと比べたレビュー）・`commit <SHA>` の回（SHA がマージ先の先頭と同じでも）・`merge.json` が `refused` か `check_failed` の回・後に新しい回がある古い回・回の保存先でないディレクトリで `precondition`（どれもファイルを作らない）。`merge_only` を `resume_of` と同じ入力で呼び、`resume_of` が `merge` を返すときだけ真 |
| `ReadyRecord.load` | 同じリポジトリ・PR・HEAD・マージ先の記録を、PR を読まずに引数の値と比べて返す | ファイルが無いと None | 別の PR の記録・`kind` の無い JSON・JSON として読めないファイルで `precondition`。どのファイルも中身と更新時刻が変わらない |
| `mark` | PR を読み直した後に記録を書き、その後に mutation を呼び、応答の解除の時刻を書いた記録を返す（記録を書いた時点で mutation がまだ呼ばれていないことと、`held.record` に記録が入っていることを確かめる） | 応答にイベントが無ければ `ready_at` が要求の時刻。前の `infra_wait` の記録があれば、その要求の時刻を引き継ぐ | 断られた誤りで `precondition`（説明に「Draft のまま」）、応答の無い誤りで `infra_wait`（「Draft のまま」と書かない。記録が残る）、応答の HEAD 違いで `refused`（説明に「Draft は外れている」）。読み直した PR の HEAD かマージ先が引数と違えば、記録を書かず mutation の呼び出しが 0 回で `refused`（説明に「Draft は変えていない」）。読み直した PR が Draft でなければ mutation の呼び出しが 0 回で `Undrafted` を返す。前の `infra_wait` の記録がある打ち直しで読み直した PR が Draft でなければ、`_merge_checked` は `recover`（イベントの読み取り）と `sort_after_ready` を通し、必須のチェックが進行中なら `checks_pending` を返してマージを送らない。記録の無い呼び出しでは今の流れでマージを送る。再確認の読み取りの一時的な失敗は、前の記録があれば `read_failure` の `infra_wait`（期限の後は `not_ci`）、無ければ `_github_stopped` の結果。前の記録の期限を過ぎた打ち直し（PR は Draft のまま）では、要求を送らず（mutation の呼び出しが 0 回）、記録を書き直さずに `not_ci`。期限の前に応答を受け取れない失敗が続けば `infra_wait`、期限を過ぎた時刻の失敗では `not_ci` |
| `read_failure` | GitHub が秒を示さない失敗で、`check_wait_interval()` を期限までの残りで切り詰めた `infra_wait` | GitHub が示した秒（`retry_after`）は切り詰めずにそのまま返す。示された再開の時刻がちょうど期限なら `not_ci` | 示された再開の時刻が期限より後なら、`infra_wait` を返さず `not_ci`（説明に回復の時刻）。権限の誤りで `precondition` |
| `recover` | イベントの時刻を記録に書く | イベントが無ければ要求の時刻 | `retry_after` の無い 5xx と通信の切断で `infra_wait`（`retry_after` は `check_wait_interval()` を期限までの残りで切り詰めた値）、権限の誤りで `precondition`。どちらも記録の中身を変えない。期限を過ぎた時刻（差し替えた時計）で一時的な失敗を受けると、`infra_wait` を返さず `not_ci` |
| `sort_after_ready` | 表の各行（設計書のテスト設計の受け入れ条件 1 の各行を、この関数の入力で与える） | 期限ちょうどの時刻で止まりの側、猶予ちょうどで止まりの側。必須のチェック A は新しい実行があり B は前の成功だけのとき待ち（時間差の登録）。A だけが一覧にあって新しい成功で、B がまだ一覧に一度も現れていないときも、猶予の内は待ち。次の読み取りで B が初めて現れて進行中なら待ち、通って `clean` なら `merge`。`retry_after` が期限までの残りで切り詰められる。状態の要約が前と同じなら間隔が倍率で伸び、変われば縮む | `unread` が真で、読めたページに落ちた必須のチェックがあっても待ち。`rollup` の HEAD が記録と違えば、チェックに落ちたものがあっても `refused`。`blocked` で必須のチェックが 0 件なら猶予の内は待ち、過ぎたら `not_ci`。`blocked` で `review_decision` が `REVIEW_REQUIRED` なら、必須のチェックが 0 件・進行中・登録待ち・解除の時刻以前に始まった実行の失敗だけでも、猶予を待たずに `not_ci`（新しい実行で落ちた必須のチェックがあれば `check_failed`）。前の失敗の後に `startedAt` の無い再実行があれば待ち（`check_failed` にしない）。開始時刻が `ready_at` 以前（同じ時刻を含む）の実行の失敗だけが見え、その名前の新しい実行がまだ無いときは、猶予の内は待ち、猶予ちょうどで `check_failed`。同じ場面で次の読み取りに新しい実行が現れて通れば、`check_failed` にせず次の行へ進む。前の失敗の後に同じ名前の skipped があれば `check_failed` |
| `finish` | マージした結果で記録を消す。`mark` が `precondition` か `refused` を返した呼び出しでも、`held.record` を通じて記録を消す | `checks_pending`・`infra_wait` で記録を残す | `precondition`・`refused`・`not_ci`・`check_failed`・`base_conflict` で記録を消す。記録を読んでも書いてもいない呼び出しでは、どの停止理由でもファイルに触れない |

## `ndf ci merge` の流れ（`--ready`）

満たす決定: 決定 1、決定 2、決定 3、受け入れ条件 1・2・3・4

分け方の理由: 今の `_merge` の本体を `_merge_checked` へ移し、`_merge` は引数を確かめた後、`--ready` があれば `ci_ready.finish` で包むだけにする。記録を消す判定を、`_merge_checked` のいくつもの `return` に散らさないためである。引数の確かめを `finish` の外に置くのは、引数の誤りでファイルに触れないためである。断られた後の読み分けと送り直しは `_after_refusal` 1 つに置く。送り直しを 1 回に限る規則（決定 2 の「送るマージの回数」）を 1 か所で守るためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_add_merge_options` | `plugins/ndf/src/ndf/ci_cli.py` | 変更 | 変えない | 引数 `--ready <ユニットの回の保存先>` と `--ready-budget <秒>` を足す（help に、回の保存先の記録と承認を確かめた後に Draft を外すこと、4 つの引数が必要なこと、`checks_pending` を返すこと、`--ready-budget` は `--ready` と組で使うことを書く） |
| `_invalid_args` | 同上 | 変更 | 変えない | `--ready` があり `--pr`・`--branch`・`--base`・`--reviewed` のどれかが無いか、`--ready-budget` が `--ready` なしで渡されたか正の数でなければ、PR を読む前に `invalid` を返す |
| `_merge` | 同上 | 変更 | 変えない | まず `_invalid_args` を通す。誤りがあれば、`finish` を呼ばずにその結果を返す。`--ready` があれば `_merge_checked` に記録の入れ物を渡し、終わった後に `ci_ready.finish(回の保存先, 読んだか書いた記録, 結果)` を返す。無ければ `_merge_checked(args)` を返す |
| `_merge_checked` | 同上 | 新設 | `(args: argparse.Namespace, held: Optional[ReadyHeld] = None) -> dict` | 今の `_merge` の本体。対象のリポジトリ（`_target_repo`）を 1 回だけ決め、GitHub の照会・証跡の照合・解除の記録に同じ値を使う。承認の証跡と方式の確かめ（`_approval_of`・`ci_plan.method_check`）の後、`_send_merge` の直前に、Draft の PR は `ci_ready.round_evidence` を通してから `ci_ready.mark`、記録のある Draft でない PR は `ci_ready.recover` と `sort_after_ready` を通し、送るときだけ今の流れへ進む。`mark` が `Undrafted` を返したら、読み直した PR で、記録があれば `recover` と `sort_after_ready` へ、無ければ今の流れへ進む。読んだか書いた記録は `held` に入れる |
| `ReadyHeld` | `plugins/ndf/src/ndf/ci_ready.py` | 新設 | `dataclass(round_dir: Path, budget: float, record: Optional[ReadyRecord] = None)` | 1 回の `ndf ci merge` で使う回の保存先・期限の秒と、読んだか書いた記録を、`_merge` と `_merge_checked` の間で受け渡す |
| `_after_refusal` | 同上 | 新設 | `(args: argparse.Namespace, hub: GitHub, got: _Reading, outcome: MergeOutcome, record: ReadyRecord, resend: Callable[[], MergeOutcome]) -> dict` | Draft を外した呼び出しで直接のマージを断られたとき、必須のチェックを読み分け、送るなら 1 回だけ送り直し、待つなら `checks_pending` を返す |

- `_merge_checked`
  - 事後条件: 送るマージは、Draft を外した呼び出しで最大 2 回、打ち直しの呼び出しで最大 1 回である。`--ready` が無い呼び出しと、記録の無い Draft でない PR では、今と同じ読み取りと送り方になる
  - 副作用: `ci_ready.mark`・`recover` を通じて記録のファイルと GitHub

`_merge_checked` で PR の状態を変える前に確かめる証跡と順序は、次のとおりである。どれかで止まれば、mutation は送らない。

| 順 | 確かめ | 確かめる関数 | 止まるときの停止理由 |
| --- | --- | --- | --- |
| 1 | 引数がそろっている | `_invalid_args`（`_merge` が先に通す） | `invalid` |
| 2 | 回の保存先の記録が今の対象のものか。リポジトリは `_target_repo` が決めた値、PR・HEAD・マージ先は引数と比べる。記録があれば、その期限（要求の時刻＋`budget`）を過ぎているかを見て、この呼び出しが「最後の確かめ」かを決める | `ReadyRecord.load` と期限の判定（PR を読む前。GitHub を呼ばない） | 記録が違えば `precondition`。期限を過ぎていても、ここでは止めない（下の「打ち直しの最初の確かめ」） |
| 3 | 作業場所の HEAD が `--reviewed` と同じ | `_worktree_head`（今と同じ） | `refused` |
| 4 | PR の head のブランチ・マージ先・リポジトリ | `_numbered_target`・`_foreign`（今と同じ） | `refused`。照会の一時的な失敗は下の段落 |
| 5 | PR の HEAD が `--reviewed`・`--match-head-commit` と同じ | `_before_reading`（今と同じ） | `refused` |
| 6 | 承認が必要なマージなら承認の証跡がある | `_approval_of`（今と同じ） | 今の結果（`approval_stale` など） |
| 7 | マージの方式が規則と合う | `ci_plan.method_check`（今と同じ） | 今の結果 |
| 8 | Draft の PR でだけ: ユニットの最新の回の保存先で、マージだけを打ち直せる回（実装のプランが CI の待ちとレビューを含めて成功し、マージが止まっていない）で、レビューした HEAD が `--reviewed`、レビューした PR が対象のリポジトリの `--pr`、レビューが使った比較元が `--base` と同じ。Draft でない PR では確かめない | `ci_ready.round_evidence`（GitHub を呼ばない） | `precondition`（Draft は変えない） |
| 9 | 送る直前に PR を読み直し、HEAD・マージ先・head のブランチが変わっていない | `ci_ready.mark` の最初（記録を書く前） | `refused`（Draft は変えない） |
| 10 | Draft を外す | `ci_ready.mark` | 異常系の表 |

打ち直しの最初の確かめ: 記録の対象と期限は、PR を読む前（順 2）に確かめる。期限を過ぎていれば、この呼び出しを「最後の確かめ」とし、次のように扱う。

- PR とチェックを今と同じ回数で 1 回だけ読み、決定 2 の表で読み分ける。表が `merge` なら（`clean` など）マージを送る。期限は表で待ちになる行だけに当たるので（設計書の決定 2 の「期限」）、チェックが通ったレビュー済みのユニットは、期限の後でもマージされる
- 表が待ちになる行なら、待ちを返さずに `not_ci` で止まる（`sort_after_ready` の期限の行と同じ）
- 最後の確かめの中の一時的な読み取りの失敗は、`read_failure` が `not_ci` にする（期限を過ぎているので打ち直しを予約しない）
- どの場合も `finish` が記録を消すので、期限の後の打ち直しは 1 回で終わる。期限の後に起動と照会が繰り返されることは無い（Value 2）

期限切れの説明に載せるチェックの名前は、次の順に取る。期限切れの説明を作るためだけに GitHub を読み直すことはしない。

| この呼び出しで読めたもの | 説明に載せる名前 |
| --- | --- |
| 必須のチェックを読めた | 読んだチェックのうち、待ちの行に当たったチェックの名前（今と同じ） |
| 必須のチェックを読めず、記録に前の待ちの要約（`seen`）がある | `seen` に残る、前の待ちで待っていたチェックの名前。説明に「前回の確かめの時点」と添える |
| 必須のチェックを読めず、`seen` も無い（一度もチェックを読めていない） | 名前は載せず、「Draft を外した後の必須のチェックを一度も読めなかった」と書く |

解除の記録がある打ち直しでは、PR の取得から承認・マージの方式の確かめまで（順 4〜7）に起きた一時的な読み取りの失敗を、`main` の `_github_stopped` に任せず `ci_ready.read_failure` に渡す。PR の取得のほか、マージ先の設定の読み取り（`release_config.read_pair_of`）・判定の読み取り（`merge_rejudge.verdict_of`）・承認の証跡の読み取り（`_approval_of`）・方式の確かめ（`ci_plan.method_check`）の照会が対象である。期限と GitHub の示した秒は同じ規則で扱う。承認の不足や方式の不一致は読み取りの失敗ではないので、今と同じ停止理由を返す。記録が無ければ（Draft を外す前の段階の失敗）、今と同じ `_github_stopped` である。その打ち直しの上限は、工程の側が決める（下の「工程の待ち」の再試行の上限）。

承認と方式の確かめ（6・7）の後に置くのは、NDF が承認の不足や方式の誤りでマージを断る PR の Draft を外さないためである。6・7 の読み取りは突き合わせと mutation の間に入るが、その間の push とマージ先の変更は、`mark` の送る直前の再確認（9）で見つけ、Draft を外さない。再確認の後から mutation が届くまでの間の変更は、mutation の応答の HEAD とマージ先の突き合わせ（`mark`）で見つける。手で呼んだときも同じ順で確かめる。`--reviewed` の値だけでは、ユニットのレビューや CI を経た証拠にならないので、Draft を外す前に 8 で回の保存先の記録を確かめる。8 を承認と方式の確かめの後に置くのは、Draft でない PR のマージを、`--ready` が無い今のマージと同じ条件で進めるためである。8 は回の保存先のファイルだけを読み、GitHub を呼ばない

断られた後に `_after_refusal` へ入るのは、Draft を外した呼び出しで、`MergeOutcome` がマージされていないときだけである。ただし、`MergeOutcome` の種類が次のどれかなら入らない。キューの待ち（`MERGE_QUEUE_PENDING`）・`TARGET_MOVED`・方式の断り（`METHOD_REFUSED`）・承認の取り直し（`merge_approval.STALE_KIND`。停止理由 `approval_stale`）である。キューの待ちは今と同じ結果を返す（設計書のテスト設計の「キュー」の行）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_invalid_args` | `--ready` の組の引数が足りない | 呼び出し元の誤り | 引数の確かめ | 止める | `invalid`。説明に「--ready は --pr・--branch・--base・--reviewed と組で渡す」 | `finish` を呼ばないので、`--ready` が指すディレクトリのファイルに触れない。引数を直して打ち直す |
| `_after_refusal` | 送り直しも断られた | チェックの再実行・規則の変化 | `resend` の `MergeOutcome` | 止める | 今の分類（`_merged` が組む `refusal_kind` の種類） | `finish` が記録を消す |
| `_after_refusal` | 必須のチェックを読めない | 通信・上限・権限 | `GitHub.required_rollup` の送出 | `ci_ready.read_failure` の結果を返す | 一時的な失敗は `infra_wait`、権限などは `precondition`（上の `ci_ready` の異常系の表） | `infra_wait` では記録が残り、打ち直しで読み分けから続く |

### 単体テストの観点

設計書のテスト設計の受け入れ条件 1〜4 と「`Pull` の読み方」の行を確かめる。`ndf ci merge` を `main` から呼び、GitHub を差し替える（`plugins/ndf/tests/adapters/test_ci_cli_merge_ready.py`）。関数ごとの観点は次のとおりである。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_invalid_args` | 4 つの引数がそろえば通る | `--ready` が無ければ 4 つが無くても通る（今の呼び出し） | 1 つ欠けるごとに `invalid` で、PR を読む呼び出しが 0 回。`--ready` が既存のファイルのあるディレクトリを指していても、ファイルの中身と有無が変わらない |
| `_merge_checked`（打ち直しの最初） | 記録の期限の前なら今と同じく PR を読む | 期限ちょうどの時刻（差し替えた時計）で最後の確かめになる | 期限を過ぎた記録で、PR が `clean` ならマージを送る。`blocked` で必須のチェックが進行中なら `not_ci` で、説明に読んだチェックの名前。最後の確かめで必須のチェックの照会が失敗すれば `not_ci` で、`seen` があればその名前と「前回の確かめの時点」、`seen` が無ければ「一度も読めなかった」。どの場合も記録が消え、2 回目の打ち直しは起きない。期限の前に、PR の取得・マージ先の設定・承認の証跡の照会が回復の秒付きの上限で失敗すれば、`retry_after` を切り詰めない `infra_wait`（回復が期限以降なら `not_ci`）。承認の不足は今と同じ停止理由 |
| `_merge_checked` | Draft の PR で、PR の読み直し → mutation → マージの順に 1 回ずつ呼ばれる。`--ready-budget` の秒が期限に使われる | 記録の無い Draft でない PR で、PR の読み取り 1 回・チェックとイベントの読み取り 0 回・mutation 0 回で、回の保存先の証跡を読まない（`reviewed-base` の無い回でも今と同じくマージを送る）。`--repo` を省いた呼び出しで、作業場所の remote から決めたリポジトリが `reviewed-pr` と同じなら、Draft の PR を外してマージまで進む（GitHub を照会したリポジトリと、証跡・解除の記録の `repo` が同じ値） | mutation 0 回になるケース: HEAD の違う PR（`refused`）、プランの結果の無い回・止まった回・マージが止まった回・`reviewed-head`・`reviewed-pr`・`reviewed-base` のどれかが違う回（`precondition`）、`--repo` を省き、作業場所の remote が `reviewed-pr` と違うリポジトリを指す呼び出し（`precondition`）、承認の証跡が無く NDF が断る PR（今の承認の結果）、方式の断り（今の結果）、別の対象の記録のある回（`precondition`、ファイルは変わらない） |
| `_after_refusal` | 断られた後に `clean` を読めば 1 回だけ送り直す | `unknown` で送り直さず `checks_pending` | 送り直しも断られれば今の分類で止まり、表を 2 度使わない（マージの呼び出しが 2 回） |

## 工程の待ち（`merge_unit` と待ちの一覧）

満たす決定: 決定 2（工程の側の待ち）、受け入れ条件 1

分け方の理由: 決定 2 は、`checks_pending` をマージキューの待ちと区別できる種類で待ちの一覧に載せると決めた。キューの待ちの例外 `Queued` を流用すると、`units_flow` の `except Queued` が受けてキューの一覧へ入れる。すると `units_queue.action` が、「キューに無い開いた PR」を打ち直し 1 回の後に失敗にする。そこで、例外 `MergeRetry` と一覧の欄を別に足し、打ち直しの時刻だけで動かす。期限は `ndf ci merge` が記録から決めるので、一覧の欄は期限を持たない（決定 2）。

`MergeRetry` に載せるのは、チェックの待ち（`checks_pending`）だけでなく、`ndf ci merge --ready` が `retry_after` 付きで返した `infra_wait` も含める。Draft を外す要求や、解除の後の読み取りの一時的な失敗である。これまで `infra_wait` は `settle` でユニットの失敗として保存され、`WAIT_KINDS` によって工程を起動し直したときにマージだけを打ち直していた。その扱いのままだと、期限の内に GitHub が回復しても、利用者が工程を起動し直すまでマージが再開しない（Value 1「ワークフロー上の課題で、利用者に操作を求めない」）。`retry_after` の無い `infra_wait` は今と同じく失敗として保存する。

前のバージョンの回: 版上げの前に実装・CI・レビューを済ませ、マージを待っていたユニットは、版上げの後もマージから再開する。Draft を外す必要がある PR だけ、足りない検証であるレビューから再開する（Value 3）。前のバージョンの回は、レビューの比較元の記録（`reviewed-base`）を持たない。過去のレビューがどの比較元を読んだかは、どの記録からも確かめられない。今の設定（`ctx.review`）は版上げの後に変わっているかもしれず、過去のレビューの証跡にならない。そこで、確かめていない比較元を記録に補わない（Value 13）。

この設計では、次のように扱う。

- `merge_only` は比較元の記録を条件にしない。前のバージョンの回も、今と同じく `resume_of` が `merge` を返し、マージから再開する。Draft でない PR は、`--ready` が無い今のマージと同じ条件でマージする（受け入れ条件 3）。比較元の記録を確かめるのは、Draft を外すときの `round_evidence` だけである
- `_start_unit` は、`resume_of` が `merge` を返した回のうち、`reviewed-head` があり `reviewed-base` が無い回（以下「前のバージョンの回」）でだけ、`remerge` が読む PR の状態（`units_queue.read`）を先に読む。この設計で `units_queue.State` に `draft` を足す。`units_queue.read` が読む `Pull` は Task 1 で Draft を持つので、照会の文も回数も変わらない。読んだ状態は `remerge` に渡し、`remerge` は同じ PR を読み直さない
- PR が Draft でなければ、今と同じくマージから再開する。Draft なら、下の表の比較元を見てから、新しい回でレビューのステップから再開する。再開の位置は `_start_unit` が `Resume("run", True, "review")` と明示して決める。`resume_of` の成功した回の行は通さない。その行は、プランが成功した直後で `land` が `stopped-head` を書く前に中断した回を、HEAD が動いたとみなして `test` から流し直すためである。前のバージョンの回では、レビューした HEAD（`reviewed-head`）が今の HEAD と同じことを `merge_only` が確かめている。そのため、実装・テスト・静的解析・push の結果はそのまま使え、足りないのは比較元を確かめたレビューだけである
- 新しい回には、前の回の `pr-number` を書いてからプランを起動する。前の回の `reviewed-pr` が `<スプリントのリポジトリ>#<pr-number>` と同じことを確かめた値だけを書き、違えば `precondition` で止まる。`pr` のステップより後から始めるので、`UNIT_REVIEW` が読む番号を `pr` のステップが書かないためである。新しい回のレビューは、その番号の PR をレビューし、`reviewed-pr`・`reviewed-base`・`reviewed-head` を書く
- レビューの後の CI の待ちのステップは、プランのとおりに流す。レビューが修正を push しなければ、HEAD は前の回と同じなので、そのステップは結論の出たチェックを読んで返る。CI は走らず、待ちも生じない。レビューが修正を push したときだけ、その HEAD の CI を待つ。新しいコミットを CI を経ずにマージしないためである
- 費用は、前のバージョンの回で PR が Draft のユニットごとに、レビューが 1 回と、CI の結論の読み取りが 1 回増える。PR の状態の読み取りは、`remerge` が今も読む 1 回を先に回すだけである。Draft でない PR のユニットは、今と同じ回数である

Draft の PR で、レビューをやり直しても Draft を外せない設定のときは、やり直す前に止める。やり直したレビューの比較元が `round_evidence` を通らず、レビューの費用だけを使うためである。`_start_unit` は、レビューから再開する前に、これから起動するレビュー（`ctx.review`）の比較元を次の表で見る（`review_base_blocks`）。ここで見るのは過去のレビューの証跡ではなく、これから起動するレビューなので、今の設定を使う。Draft でない PR では、この表を見ない。

| これから起動するレビューの比較元 | 扱い |
| --- | --- |
| `--follow-base` を持つ | レビューから再開する。比較元は PR のマージ先になる |
| `--base` がスプリントのブランチ（設定が無いときの既定の起動を含む） | レビューから再開する |
| `--base` が別のブランチかコミット | 再開せずに `precondition` で止まる。説明に、レビューの比較元が `<値>` で、スプリントのブランチとの差分の全体をレビューしないため Draft を外せないことと、`workflow.launch.review` の `--base` をスプリントのブランチにするか `--follow-base` にすれば続けられることを書く |

利用者の設定は書き換えない。設定どおりのレビューでは Draft を外す条件を満たせないことを、レビューを起動する前に返す。

打ち直しの時刻と上限は、工程を起動し直した後も守る。`merge_unit` は `MergeRetry` を上げる前に、回の保存先の `merge.json` に次の 4 つを書く。

| 項目 | 中身 |
| --- | --- |
| `kind`・`detail` | `ndf ci merge` が返した停止理由と説明 |
| `retry_at` | 打ち直しの時刻（今の時刻＋`retry_after`。UTC） |
| `retry_since` | この回で最初に `MergeRetry` を上げた時刻（UTC）。前の `merge.json` にあれば引き継ぐ |

再試行の上限: `retry_at` が `retry_since`＋スプリントで有効な `ci_budget`（`_ci_budget`）以降になるなら、`merge_unit` は `MergeRetry` を上げずに、今と同じ `UnitsStopped`（停止理由は `ndf ci merge` が返したもの）で止める。打ち直しは予約しない。解除の記録が無い段階の `infra_wait`（初めの PR の照会から利用上限が続く場合など）は `ndf ci merge` の期限の判定を通らないので、工程の側でこの上限をかける。解除の記録がある場合は、`ndf ci merge` の期限とこの上限の早いほうで止まる。

起動し直したときの順序: `land` は、`_start_unit` の中でプランの呼び出しの結果を受け取り、マージへ進める関数である（起動し直したときは結果が無い `land(None)` で呼ばれる）。起動し直したときは、次の順に進む。

1. `land` が、回の保存先の `merge.json` から `kind`・`detail`・`retry_at`・`retry_since` を読む
2. `land` が、読んだ値を `RetryNote` にして `remerge` に渡す
3. `remerge` が、PR を読む（`read([number])`）より前に `RetryNote.retry_at` を見る
4. `retry_at` がまだ来ていなければ、`remerge` は PR も読まず `ndf ci merge` も打たずに、`MergeRetry` を上げる。その `MergeRetry` には、保存した `kind`・`detail` と `Ticket` を付ける。`Ticket` は、元の `Ticket` を `_replace(retry_after=残りの秒)` で写したもので、残りの秒は `RetryNote.retry_at`−今の時刻である
5. `retry_at` を過ぎていれば、`remerge` は今と同じく PR を読み、`ticket.resend()` を打つ

`merge.json` を `land` が読む理由: `land` は回の保存先を持っている。`remerge` が受ける `Ticket.record` はユニットの下の `queue.json` を指し、回の `merge.json` を指さない。そのため、`remerge` 自身には探させない。

`remerge` が PR を読む前に時刻を見る理由: GitHub が示した時刻より早く照会を送らないためである。

秒を `Ticket` に入れる理由: 待ちの一覧へ載せる `Board.add_pending` は `ticket.retry_after` だけを読み、`MergeRetry`（`UnitsStopped`）自身の `retry_after` は読まない。元の `Ticket` をそのまま付けると残りの秒が捨てられ、方針 `test-triage.check-wait` の最初の間隔の後に `_Flow.poll` が `ticket.resend()` を打ってしまう。`merge_unit` が上げた `MergeRetry` も同じで、`_start_unit` の中の `merge` が付ける `Ticket` の `retry_after` に、`ndf ci merge` が返した `retry_after` を入れる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `merge_unit` | `plugins/ndf/src/ndf/progress/units_invoke.py` | 変更 | 変えない | `ndf ci merge` に `--ready <round_dir>` と `--ready-budget <秒>` を足す。結果が `checks_pending` か、`retry_after` 付きの `infra_wait` なら、再試行の上限の内のときだけ、`merge.json` に `kind`・`detail`・`retry_at`・`retry_since` を書いて `units_flow.MergeRetry` を上げる。上限を超えるなら今と同じ `UnitsStopped` |
| `land`（`_start_unit` の中） | 同上 | 変更 | 変えない | 打ち直しのとき、回の保存先の `merge.json` から `RetryNote` を作り、`remerge` に渡す |
| `RetryNote` | `plugins/ndf/src/ndf/progress/units_flow.py` | 新設 | `NamedTuple(kind: str, detail: str, retry_at: float, since: float)` | 起動し直した後の打ち直しに渡す、保存済みの停止理由・打ち直しの時刻・再試行を始めた時刻 |
| `_ci_budget` | `plugins/ndf/src/ndf/progress/units_invoke.py` | 新設 | `(ctx: Context) -> float` | スプリントで有効な `ci_budget` の秒（`ctx.run.overrides` にあればその値、無ければ `params.json` の既定）。`_watching` と `merge_unit` が使う |
| `_start_unit` の中の `merge` | `plugins/ndf/src/ndf/progress/units_invoke.py` | 変更 | 変えない | `Queued` と同じく、`MergeRetry` にも打ち直しの `Ticket` を付けて上げ直す。`Ticket.retry_after` には `MergeRetry` の `retry_after`（`ndf ci merge` が返した秒）を入れる |
| `MergeRetry` | `plugins/ndf/src/ndf/progress/units_flow.py` | 新設 | `class MergeRetry(UnitsStopped)`（項目 `ticket: units_queue.Ticket`。`kind` は `checks_pending` か `infra_wait`） | 時刻を置いてマージだけを打ち直すユニット（Draft を外した後のチェックの待ちと、Draft の解除・解除の後の読み取りの一時的な失敗） |
| `remerge` | 同上 | 変更 | 引数 `retry: Optional[RetryNote] = None` と `state: Optional[units_queue.State] = None` を足す。`state` があれば PR を読み直さずに使う（前のバージョンの回で `_start_unit` が先に読んだ状態） | PR を読む前に `retry.retry_at` を見る。まだ来ていなければ、PR を読まず `ndf ci merge` も打たずに、`retry.kind`・`retry.detail` と、残りの秒を `retry_after` に入れた `Ticket`（元の `Ticket` の `_replace`）を付けた `MergeRetry` を上げる。`ticket.resend()` が上げた `MergeRetry` は `Unconfirmed` に包まずにそのまま上げる |
| `WAIT_KINDS` | 同上 | 変更 | `("infra_wait", MERGE_QUEUE_PENDING, CHECKS_PENDING)` | 打ち直しで続く停止理由に `checks_pending` を足す |
| `merge_only` | 同上 | 新設 | `(state: RoundState, head: str) -> bool` | 回がマージだけを打ち直せる状態か（実装のプランが成功し、`merge.json` が無いか `WAIT_KINDS` の種類で、`reviewed-head` が `head` と同じ）。`resume_of` の `merge` の行と `ci_ready.round_evidence` が使い、条件を 2 か所に書かない。比較元の記録は条件にしない。`RoundState` に項目 `reviewed_base` を足し、`round_state` が回の保存先の `reviewed-base` を読む（`_start_unit` が前のバージョンの回を見分けるのに使う） |
| `review_base_blocks` | `plugins/ndf/src/ndf/progress/units_invoke.py` | 新設 | `(review: Sequence[str], base: str) -> Optional[str]` | これから起動するレビュー `review`（`ctx.review`）の比較元が、`--follow-base` かスプリントのブランチ `base` なら None、ほかの値（別のブランチかコミット）なら止める理由の説明。`_start_unit` が、前のバージョンの回で PR が Draft のときだけ、レビューから再開する前に呼ぶ |
| `resume_of` | 同上 | 変更 | 変えない | `merge` を返す行の条件を `merge_only` の呼び出しに置き換える。振る舞いは変えない |
| `_Flow.settle` | 同上 | 変更 | 変えない | `MergeRetry`（`checks_pending` と `infra_wait` のどちらも）を受けたら `board.add_pending` へ載せる |
| `_Flow.poll` | 同上 | 変更 | 変えない | 打ち直しの時刻が来たチェックの待ちを一覧から外し、`settle(key, ticket.resend)` で打ち直す。キューの待ちの読み取りとは別に、時刻だけで決める |
| `_Flow.result` | 同上 | 変更 | 変えない | 終わる時点で一覧に残る待ちを、`MergeRetry` の停止理由（`checks_pending` か `infra_wait`）の失敗にする（次の起動で `remerge` から打ち直す。`merge.json` の `retry_at` を守る） |
| `Board.add_pending` | `plugins/ndf/src/ndf/progress/units_queue.py` | 新設 | `(self, key: str, ticket: Ticket) -> None` | チェックの待ちを、今の時刻＋`ticket.retry_after` 秒の打ち直しの時刻と合わせて載せる |
| `Board.due_pending` | 同上 | 新設 | `(self) -> list[str]` | 打ち直しの時刻が来たチェックの待ちのキーを、一覧から外して返す |
| `Board.waiting`・`Board._target` | 同上 | 変更 | 変えない | 待ちの有無と次に起きる時刻に、チェックの待ちの打ち直しの時刻を含める |

- `merge_unit`
  - 副作用: `ndf ci merge` の子プロセス（今と同じ）。回の保存先の `ready.json` は子プロセスが書く
- `Board.add_pending`
  - 事前条件: `ticket.retry_after` が数値（`ndf ci merge` の `retry_after`）。無ければ方針 `test-triage.check-wait` の最初の間隔を使う

中断から起動し直したときは、今の `land(None)` → `units_flow.remerge` を通る。PR は開いたままキューに無いので、`queue.json` の無いユニットは `ticket.resend()`（`merge_unit`）を打つ。ただし `merge.json` の `retry_at` がまだ来ていなければ、打たずに残りの秒で待ちの一覧に載せる。`ndf ci merge` は同じ `ready.json` から読み分けを続ける。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `merge_unit` | `ndf ci merge` が `checks_pending` を返した | 走り直したチェックが進行中 | 結果 JSON の停止理由 | 呼び出し元へ返す（`MergeRetry`） | 工程の結果には出ない（待ちの間）。終わる時点で残れば、ユニットの停止理由 `checks_pending` | 記録は `ndf ci merge` が残す。時刻が来たら打ち直す |
| `_Flow.poll` | 打ち直しも `checks_pending` か `retry_after` 付きの `infra_wait` | まだ進行中・GitHub がまだ回復しない | `settle` の例外 | 待ちに戻す（新しい `retry_after` で） | 同上 | 期限は `ndf ci merge` が決め、過ぎれば `not_ci` で止まる |
| `merge_unit` | `ndf ci merge` が `retry_after` の無い `infra_wait` を返した | 解除の記録より前の段階の失敗など | 結果 JSON | 今と同じく `UnitsStopped` | 今と同じ | 今と同じ（次の起動で `remerge`） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `merge_unit` | `ndf ci merge` の引数に `--ready` と回の保存先、`--ready-budget` とスプリントで有効な `ci_budget` の秒（`ctx.run.overrides` で変えた値）が入る | 上書きが無ければ `params.json` の既定の秒 | 結果が `checks_pending` か `retry_after` 付きの `infra_wait` で `MergeRetry`（`Queued` でない）を上げ、`merge.json` に `kind`・`detail`・`retry_at`・`retry_since` が書かれる。2 回目以降は `retry_since` を引き継ぐ。解除の記録の無い `infra_wait` が続き、`retry_at` が `retry_since`＋`ci_budget` 以降になると、`MergeRetry` を上げず `UnitsStopped` で止まる（差し替えた時計）。`retry_after` の無い `infra_wait` は今と同じ `UnitsStopped` |
| `remerge` | `RetryNote.retry_at` を過ぎていれば、今と同じく PR を読んで `ticket.resend()` を打つ | `retry_at` ちょうどで打つ。`RetryNote` が無ければ今と同じ | `retry_at` の前（差し替えた時計）では、PR を読む `read` の呼び出しも `ndf ci merge` も 0 回で、保存した `kind`・`detail` と、`retry_after` が残りの秒の `Ticket` を持つ `MergeRetry` を上げる。その `MergeRetry` を `_Flow.settle` が受けると、`add_pending` が載せる打ち直しの時刻が `RetryNote.retry_at` と一致する（方針の最初の間隔にならない）。`ticket.resend()` の `MergeRetry` が `Unconfirmed` に包まれない |
| `land`（打ち直し） | 回の保存先の `merge.json` の値で `RetryNote` を作って `remerge` に渡す（`Ticket.record` の `queue.json` は読まない） | `merge.json` に `retry_at` が無ければ `RetryNote` は None | — |
| `_Flow`（待ちとほかのユニット） | チェックの待ちの間に別のユニットの起動とマージが進み、`retry_after` 秒の後（差し替えた時計）に同じ `--ready` で打ち直す。`retry_after` 付きの `infra_wait` も同じく、工程を起動し直さずに `retry_after` 秒の後に打ち直す | 打ち直しの時刻ちょうどで打ち直す | チェックの待ちを `units_queue.action` で扱うと「キューから外れた」で失敗になるので、その経路を通らないことを確かめる |
| `Board.due_pending` | 時刻が来たキーだけを返して一覧から外す | 時刻の前は空 | — |
| `_start_unit`（前のバージョンの回） | `reviewed-base` の無い成功した回で PR が Draft でなければ、`resume_of` のとおりマージから再開し、`ndf ci merge` を今と同じ引数で打つ。PR の状態の読み取りは 1 回で、`remerge` は読み直さない | プランが成功した直後で `land` が `stopped-head` を書く前に中断した前のバージョンの回で、PR が Draft なら、`test` ではなく新しい回のレビューのステップから再開する（`Resume("run", True, "review")`）。新しい回には前の回の `pr-number` が書かれ、レビューは空の新しい回から起動する。レビューが HEAD を変えなければ、CI の待ちのステップは新しい CI を待たずに返る | 前の回の `reviewed-pr` が `pr-number` と合わなければ `precondition`。`review_base_blocks` が説明を返せばレビューを起動せずに `precondition` |
| `review_base_blocks` | `--follow-base` の起動と、`--base` がスプリントのブランチの起動で None | 設定が無いときの既定の起動で None | `--base` が別のブランチかコミットの設定で説明を返し、`_start_unit` はレビューを起動せずに `precondition` で止まる |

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
