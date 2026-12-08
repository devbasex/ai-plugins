# 工程「要求と受け入れ条件」: まとめ用の Issue の要求仕様書 1 本で完了させる詳細設計（#5140）

元の設計書: [issue-5140-design.md](./issue-5140-design.md)

語と記号は元の設計書に合わせる。

- 記号は設計書の「入出力のコントラクト」の例と同じである。スプリントの Issue を A・B・D、まとめ用の Issue を C・E と書く。`C→A・B` は、C の 1 行目が A と B を挙げることを表す
- 「回」は、要求の工程の 1 回分の区切りである。工程の行で回を変えるイベント（開始・開き直し・有効に戻す・完了・出力の記録）のうち、最後のものの番号で表す（設計書の不変条件 I5）
- 「移送」は、`move-requirements` がメインディレクトリ（リポジトリを clone したディレクトリ）の要求仕様書を、作業場所の worktree へ移す処理である
- 「工程の行」は、ステートマシンの中で工程ごとにイベントを記録する単位（`row_key`）で、レーンの行（計画の中で並行して進める作業の系列の、実行順の表の 1 行）とは別のものである

## モジュールマップ

この詳細設計では、新しい処理を 4 つの新設のモジュールに置く。行数の上限（1 ファイル 1000 行）に近い `run.py`（1000 行）・`command.py`（985 行）・`adapters/github.py`（989 行）には呼び出しだけを足し、足した行数はほかの行を移して埋める。`*` は新設である。

```text
plugins/ndf/src/ndf/
├── core/issue_docs.py                 # 1 行目 `まとめ: #A #B` の形
├── adapters/github_authors.py *       # 本文・作成者・編集した人の照会
└── progress/
    ├── requirements_group.py *        # まとめの解決（受ける番号・対応・誤り）
    ├── requirements_wait.py *         # 照会の待ちの記録と再開の判定
    ├── repo_guard.py *                # 所属の照合と、リポジトリの識別
    ├── requirements_stage.py          # 出力の検査・記録のイベント・移送
    ├── reopening.py                   # 開き直しで戻す値・keep の比較・要求の工程の完了に共通の確定
    ├── recover.py                     # machine_repo を repo_guard から読む
    ├── command.py                     # new・enable・with_store の呼び出し
    ├── run.py                         # 工程の終わり・next・work・wait の呼び出し
    ├── gate/finishing.py              # finish・check
    └── plan/touches.py                # 設計書を探す番号
```

依存の向き（`A ← B` は、B が A に依存することを表す）は、既存の依存も含めて次のとおりである。

- 新しく足す一方向の依存: `core/issue_docs.py` ← `adapters/github_authors.py` ← `progress/requirements_group.py` ← `progress/requirements_wait.py` ← `progress/requirements_stage.py` ← `progress/reopening.py` ← `run.py`・`command.py`・`gate/finishing.py`
- 既存の依存（変えない）: `run.py` は `command.py` と `requirements_stage.py` を読む。`command.py` は `requirements_stage.py` を読む。`gate/finishing.py` は `run.py`・`command.py`・`reopening.py` を読む
- 既存の依存のうち外すもの: これまで、`reopening.py` は `run.py` を読んでいた（`work_stopped` が `run.launching` を呼ぶ 1 か所だけ。`run.launching` は `store.launching` と同じ関数）。この設計では、`work_stopped` が `store.launching` を直接呼び、`reopening.py` から `run.py` への依存を外す。外さないと、`run.py`（自動の完了）と `command.py` が `reopening.py` を読んだときに、`reopening` → `run` → `reopening` と `reopening` → `run` → `command` → `reopening` の輪ができる
- `reopening.py` が読むのは `requirements_stage`・`requirements_wait`・`run_view`・`stages`・`model`・`store`・`approval_decide`・`core/merge_approval`・`adapters/github` だけで、`run`・`command`・`gate` を読まない
- 要求の工程の完了に共通の比較と状態遷移の確定（`reopening.complete_requirements`。下の「開き直しで戻す値と keep の比較」）は、`reopening.py` に置く。呼ぶ側は `run.py`（自動の完了と、待ちからの再開）と `gate/finishing.py`（`finish`）で、どちらも上の層から下の層を読む向きである
- `progress/repo_guard.py` は `adapters/git`・`core/places`・`progress/store` だけを読む。読む側は `command.py`・`recover.py`・`requirements_stage.py` である。`requirements_group.py` は `repo_guard.py` を読まず、照会先のリモートの URL を文字列で受ける
- 循環は無い。実装の後に、`python -c "import ndf.progress.gate.entry"` と `ndf progress --help` の起動で、循環 import が無いことを確かめる

分け方の理由:

- **待ちの記録を `requirements_wait.py` に分けた。** 設計書は待ちの処理を `requirements_stage.py` に置くとした。今の 720 行に、検査の差し替え・移送の回の結び付け・待ちの記録を足すと、およそ 950 行になり、上限の 1000 行に近づく。待ちの記録は「照会が止まった後をどう再開するか」という独立した責務なので、別のモジュールにする（決定 3 の「照会だけをやり直す」）
- **リポジトリの識別（`repo_id`）を `command.py` から `repo_guard.py` へ移す。** `requirements_stage.py`（`move-requirements` の入口）が照合を呼ぶ。`command.py` は `requirements_stage.py` を import するので、照合が `command.py` を import すると循環になる。`command.py` には `from ndf.progress.repo_guard import repo_id` の 1 行を残し、今の 7 か所の呼び出し（`command.repo_id`）は変えない。`command.py` の行数は約 20 行減り、`new` の停止の扱いを足す余地になる
- **`recover.machine_repo` の本体も `repo_guard.py` へ移す。** `recover.py` は `command.py` を import するので、照合が `recover.py` を import すると同じ循環になる。`recover.py` は `repo_guard.machine_repo` を同じ名前で読み直すだけにし、今の 7 か所の呼び出しは変えない
- **承認の取り消しのエントリポイント（`revoker`）を `gate/finishing.py` から `reopening.py` へ移す。** 自動の完了（`run.py`）も、`keep` で開き直した要求の工程の完了で承認を取り消す。`run.py` は `gate/finishing.py` に読まれる側なので、`gate/finishing.py` を読むと輪になる。`gate/finishing.py` には同じ名前で読み直す 1 行を残し、今の 5 か所の呼び出しは変えない
- **GitHub の照会を `adapters/github_authors.py` に置く。** `adapters/github.py` は 989 行で足せない（設計書の「文脈と制約」）。照会は `GitHub.repository`（`every_error` を真にした別名のクエリ）と `GitHub.permission_strict` を呼ぶだけで、クライアントの中身を読まない。`adapters/github.py` で変えるのは、GraphQL の誤りの `path` と種類の組を `GitHubError` に残す 1 行だけで、989 行から 990 行になる（下の「別名ごとの不存在と、ほかの誤りの見分け」）

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/core/issue_docs.py` | 変更 | 本文の 1 行目からまとめた番号を読む | `core/plan/inputs_decide`（`body_lines`・`outside_fences`） | モジュール | `merged_issues`（新設） |
| `plugins/ndf/src/ndf/adapters/github_authors.py` | 新設 | 番号の一覧について、Issue か・本文・作成者・編集した人を 1 回の照会で読む | `adapters/github`（`GitHub.repository`）、`adapters/github_pulls`（`aliased_query`・`alias`）、`adapters/github_limits`（`GitHubError.typed_paths`） | `IssueAuthors`（NamedTuple）、モジュール | `read_authors`、`_selection`、`_parsed`、`_missing_of` |
| `plugins/ndf/src/ndf/progress/requirements_group.py` | 新設 | スプリントの番号と出力のパスから、受ける番号・まとめの対応・誤りを決める | `core/issue_docs`、`adapters/github_authors`、`adapters/github`、`adapters/git`（`repo_of_url`） | `Resolved`・`Lookup`（NamedTuple）、`LookupStopped`（例外）、モジュール | `resolve`、`github_lookup`、`replaced_issues`、`_extra_numbers`、`_checked_group`、`_overlaps`、`_trusted`、`_stopped_of` |
| `plugins/ndf/src/ndf/progress/requirements_wait.py` | 新設 | 照会の待ちの記録を作り、読んで、再開してよいかを決める | `contracts/causes`、`contracts/result`、`progress/model`、`progress/store`（`run_lock`）、`progress/requirements_group` | `WaitRecord`（NamedTuple）、モジュール | `current_wait`、`wait_drafts`、`waiting_result`、`changed_paths`、`due`、`claimed_resume`、`retry_used`、`retry_seconds` |
| `plugins/ndf/src/ndf/progress/repo_guard.py` | 新設 | 保存済みのスプリントの所属と、作業場所のリポジトリが同じかを確かめる | `adapters/git`、`core/places`、`progress/store`、`progress/model` | `Affiliation`（NamedTuple）、モジュール | `repo_id`（移設）、`_without_userinfo`（移設）、`machine_repo`（移設）、`ensure_same_repo`、`same_repo`、`lazy_affiliation`、`GUARDED` |
| `plugins/ndf/src/ndf/progress/requirements_stage.py` | 変更 | 要求の工程の出力の検査、記録のイベント、移送 | `progress/requirements_group`、`progress/requirements_wait`、`progress/repo_guard` | モジュール | `stage_epoch`（新設）、`checked_output`（変更）、`converted`（変更）、`recorded_docs`（変更）、`creation_finish`（変更）、`finish_requirements`（変更）、`guarded_write`（新設）、`replayed_finish`（新設）、`end_of_stage`（新設）、`effective_completion`（新設）、`move_state`（新設）、`move_requirements`・`move_one`・`_last_step`・`_record_move`・`_continue_move`（変更）、`add_parser`（変更） |
| `plugins/ndf/src/ndf/progress/reopening.py` | 変更 | 開き直しのイベントと、開き直しで戻す値。要求の工程の完了に共通の比較と確定 | `progress/requirements_stage`、`progress/requirements_wait`、`progress/run_view`、`progress/store`、`adapters/github` | `RevokeStopped`（例外）、モジュール | `restored_issues`（新設）、`restore_draft`（新設）、`replayed_enable`（新設）、`approved_target`（新設）、`keep_reopen`（新設）、`complete_requirements`（新設）、`revoker`（移設）、`plan_reopen`（変更）、`committed_reopen`（変更）、`work_stopped`（変更） |
| `plugins/ndf/src/ndf/progress/recover.py` | 変更 | `machine_repo` を `repo_guard` から読み直す | `progress/repo_guard` | モジュール | `machine_repo`（移設先を読む） |
| `plugins/ndf/src/ndf/progress/command.py` | 変更 | `new`・`enable` と、DB を開く共通の入口 | `progress/repo_guard`、`progress/reopening`、`progress/requirements_stage` | モジュール | `with_store`（変更）、`_new_drafts`（変更）、`_prepare_new`（変更）、`_check_carry`（変更）、`_cmd_new`（変更）、`_cmd_toggle`（変更） |
| `plugins/ndf/src/ndf/progress/run.py` | 変更 | 工程の終わりの書き込みと、`next`・`work`・`wait` の待ちの判定 | `progress/requirements_stage`、`progress/requirements_wait`、`progress/reopening` | モジュール | `_finish_stage`（変更）、`_resume`（変更）、`_drive`（変更）、`advance`（変更）、`work`（変更）、`wait`（変更） |
| `plugins/ndf/src/ndf/progress/gate/finishing.py` | 変更 | `finish`・`check` | `progress/requirements_stage`、`progress/requirements_wait`、`progress/reopening` | モジュール | `_finish_refusal`（変更）、`_cmd_finish`（変更）、`_cmd_check`（変更）、`_append_reopen`（変更）、`revoker`（移設先を読む） |
| `plugins/ndf/src/ndf/progress/gate/asking.py` | 変更 | 設計承認ゲートの資料と提示の記録に、要求の版（`issues`、要求仕様書のパスと SHA-256）を載せる | `progress/run_view` | モジュール | `material`・`_write_pair`・`presented_stale`（変更） |
| `plugins/ndf/src/ndf/progress/gate/answering.py` | 変更 | 回答の確定で提示の版を今の文脈と照合し、回答のイベントに `requirements` を載せる | `progress/gate/asking` | モジュール | `_check_presented`・`_commit_answer`（変更） |
| `plugins/ndf/src/ndf/progress/run_approval.py` | 変更 | `service:mvv` の回答に、判定の基にした文脈の要求の版を載せる | — | モジュール | `_pass_without_answer`（変更） |
| `plugins/ndf/src/ndf/core/merge_approval.py` | 変更 | 承認の取り消しの PR ごとの結果を返す | `adapters/github`（`GitHub.dequeue`） | `RevokeOutcome`（NamedTuple）、モジュール | `write_revocations`（変更。`hub.dequeue` の結果を捨てずに返す） |
| `plugins/ndf/src/ndf/adapters/github_merge.py` | 変更 | キューから外した結果に、失敗した操作と理由を足す | — | `Dequeued`（NamedTuple。`operation`・`reason` を足す）、モジュール | `dequeue_decision`（変更。項目の欠けに操作と理由を入れる） |
| `plugins/ndf/src/ndf/adapters/github_queue.py` | 変更 | キューの照会と取り外しの失敗に、操作と理由を入れる | `adapters/github_merge` | モジュール | `_failed`（変更。操作を受ける）、`dequeue`（変更） |
| `plugins/ndf/src/ndf/progress/plan/touches.py` | 変更 | 設計書から行の触るファイルを決める | — | モジュール | `_design_from_merge`（変更） |
| `plugins/ndf/contracts/workflow/context.schema.json` | 変更 | `issues` の説明に書き込み元を足す | — | — | — |
| `plugins/ndf/contracts/workflow/progress.json` | 変更 | イベントの遷移 | — | — | `manual_finished` の `from` に `running` を足す（下の「入口の呼び出し」の `finish` の再提出） |

型の関係は設計書の「構成要素」の図にある。

## まとめ用の Issue の 1 行目の形

満たす決定: 決定 1、受け入れ条件 4

分け方の理由: 1 行目の形は、要求仕様書のパスの形（`requirements_path`）と同じく、文書の形の決まりなので `core/issue_docs.py` に置く（決定 1。一覧の正は 1 行目だけ）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `merged_issues` | `plugins/ndf/src/ndf/core/issue_docs.py` | 新設 | `(text: str) -> Optional[tuple[int, ...]]` | 本文の 1 行目が `まとめ: #A #B` の形なら番号を書いた順に返し、形でなければ None を返す |

- `merged_issues`
  - 事後条件: 1 行目だけを読む（2 行目より後に同じ形があっても読まない）。番号が 1 つも無い `まとめ:` は None。同じ番号の重なりは最初の 1 つだけ残す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `merged_issues` | 形でない | 1 行目が別の文・空の本文・`まとめ:` の後に番号でない語 | 正規表現の不一致 | None を返す（呼び出し元が「まとめの形でない」として断る） | 無し（呼び出し元が `対象の Issue の要求仕様書でないパス` を出す） | 後始末は無い。何度でも呼べる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `merged_issues` | `まとめ: #3 #5` → `(3, 5)` | 番号 1 つ・前後の空白・同じ番号の重なり・2 行目にある形 | 空の本文・`まとめ:` だけ・`#0`・`#abc` → None |

## Issue の書き手の照会

満たす決定: 決定 3、受け入れ条件 6・12、不変条件 I3

分け方の理由: 照会の組み立て（`_selection`）と応答の読み取り（`_parsed`）を分ける。応答の読み取りは GitHub に触れずにテストでき、履歴がそろったかの判定（設計書の「履歴がそろったことの確かめ」）をそこで固定できる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `read_authors` | `plugins/ndf/src/ndf/adapters/github_authors.py` | 新設 | `(hub: GitHub, numbers: Sequence[int]) -> dict[int, IssueAuthors]` | 番号ごとの選択を `github.graphql-batch` 件ずつ別名のクエリ（`github_pulls.aliased_query`）にし、`hub.repository(query, every_error=True)` で読んで、番号ごとの結果を返す |
| `_missing_of` | 同上 | 新設 | `(exc: GitHubError, aliases: Mapping[str, int]) -> Optional[frozenset[int]]` | 1 回の照会の失敗が、別名ごとの明示的な不存在だけかを判定する。だけなら存在しない番号の集まりを、ほかの誤りを含めば None を返す |
| `_selection` | 同上 | 新設 | `(number: int) -> str` | 1 つの番号の GraphQL の選択を、1 つのフィールドの選択文字列として返す（下の形） |
| `_parsed` | 同上 | 新設 | `(number: int, raw: Mapping[str, Any]) -> IssueAuthors` | 1 つの番号の応答（null でない別名 1 つの値）を、種類・本文・書き手・特定できない理由へ読む。null は受けない（null の扱いは `read_authors` が決める） |

`IssueAuthors` は `number: int`、`kind: str`（`issue`・`pull`・`missing`）、`body: str`、`author: Optional[str]`、`association: str`、`editors: tuple[str, ...]`、`unknown: Optional[str]`（書き手を特定できない理由。特定できれば None）を持つ。

**1 番号 1 選択の形**: `GitHub.aliased` は、辞書の値 1 個を `repository` の直下の別名付きフィールド 1 個として送り、結果もその別名の値だけを返す（`github_pulls.read_aliased`）。このため、`issueOrPullRequest` と `issue` の 2 フィールドを 1 つの選択文字列に並べると、別名が前のフィールドにしか付かず、`_parsed` は両方を 1 つの値として受け取れない。この設計では、`issueOrPullRequest` の 1 フィールドに、種類と本文・履歴をまとめる。

```graphql
issueOrPullRequest(number: 5335) {
  __typename
  ... on Issue {
    body
    author { login }
    authorAssociation
    userContentEdits(first: 100) { totalCount pageInfo { hasNextPage } nodes { editor { login } } }
  }
}
```

応答の別名の値は、Issue なら `{"__typename": "Issue", "body": ..., "author": {...}, ...}`、PR なら `{"__typename": "PullRequest"}` である。`_parsed` は `__typename` で `kind` を決め、`Issue` のときだけ本文と履歴を読む（[GitHub の Repository 型](https://docs.github.com/en/graphql/reference/repos#repository) の `issueOrPullRequest`）。`repository.issue` は使わない。PR の番号でも存在しない番号でも null を返し、「Issue でない」と「Issue が無い」を書き分けられないためである。

**別名ごとの不存在と、ほかの誤りの見分け**: 存在しない番号では、GitHub はその別名の値を null にし、`path` がその別名を指す誤り（種類 `NOT_FOUND`）を返す。権限の不足では、種類が `FORBIDDEN` などの誤りが、同じく別名を指して返る。既存の読み方では、この 2 つを見分けられない。

- 通常の `GitHub.graphql`（`aliased`・`aliased_partial` が使う）は、誤りがすべて `NOT_FOUND` なら誤りを捨てて応答を返し、その別名の値は null になる。別の誤りと混ざれば、`NOT_FOUND` の `path` を `GitHubError.paths` から除く
- `github_pulls.points_only_at` は `path` が別名を指すかだけを見て、誤りの種類を見ない

このため、`aliased_partial` の `Unread` や別名の値が null であることを不存在の判定に使うと、権限の不足で読めない Issue を「Issue が無い」と断ってしまう。この設計では、`read_authors` は `aliased`・`aliased_partial` を使わず、次の応答の契約で読む。

1. `hub.repository(query, every_error=True)` で読む。`every_error` が真なら、`graphql` は `NOT_FOUND` だけの応答でも `GitHubError` を投げ、すべての誤りの `path` を `paths` に載せる（既存の振る舞い）
2. `GitHub.graphql` は、`paths` と同じ並びで誤りの種類を組にした `typed_paths`（`(path, 種類)` の組の並び。種類が無い誤りは None）も `GitHubError` に残す。`adapters/github.py` の変更はこの 1 行で、`github_limits.GitHubError` に既定値が空の `typed_paths` を足す
3. 照会が通れば、null でない別名の値を `_parsed` に渡す。誤りの無い応答で値が null の別名は、不存在と決められないので `GitHubError` として投げる（区分は `precondition`）
4. 照会が `GitHubError` になれば、`_missing_of` で判定する。次をすべて満たすときだけ、誤りが指す番号を `missing` とし、ほかの別名は `GitHubError.partial` の値から読む。ほかの別名のうち値が null のもの（対応する `NOT_FOUND` が無い null）は、3 と同じく `missing` にせず `GitHubError`（`precondition`）として投げる
   - `partial` の `repository` が null でない
   - `typed_paths` が空でなく、すべての組の `path` が `repository` の下の別名を指す
   - すべての組の種類が `NOT_FOUND` である
   - 誤りが指す別名の値が、`partial` の中で null である
`missing` にするのは、その別名を指す `NOT_FOUND` がある null だけである。成功の応答でも部分の応答でも、対応する `NOT_FOUND` の無い null は、権限や照会の問題で読めなかった可能性があるので、利用者に照会を直して再開する案内（`precondition`）を返す。

5. 1 つでも満たさなければ（種類が `FORBIDDEN` などの誤りが 1 つでもある・`path` の無い誤り・`repository` が null・`partial` が無い）、その `GitHubError` をそのまま投げる。区分は `requirements_group._stopped_of` が `passing` で決めるので、権限の不足は `precondition` で止まり、利用者に認証を直して再開する案内が返る

- `read_authors`
  - 事前条件: `numbers` は空でない
  - 副作用: GitHub の GraphQL を ceil(N/B) 回呼ぶ（B は `github.graphql-batch`）
- `_parsed`
  - 事後条件: `kind` が `issue` のとき、`unknown` は次のどれかで None でない。`author` が null か、`author` はあるが `login` が文字列でない（作成者を特定できない）。編集の `editor` が null の項目がある（アカウントの削除）。`editor` はあるが `login` が文字列でない。`totalCount` が `EDIT_HISTORY_LIMIT` 以上。返った件数が `totalCount` と違う。`pageInfo.hasNextPage` が真
  - 事後条件: `unknown` が None なら、`author` は None でない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_authors` | `GitHubError` | 通信の失敗・5xx・利用上限・401・`repository` が null・別名を指す `NOT_FOUND` 以外の誤り（`FORBIDDEN` など）・`path` の無い誤り・誤りの無い null | `hub.repository` の `GitHubError` のうち、`_missing_of` が None を返したもの | 呼び出し元へそのまま投げる（区分は `requirements_group._stopped_of` が決める） | 無し（呼び出し元が出す） | 何も書かないので再実行できる |
| `_parsed` | 応答の形が違う | GitHub の応答の変化 | キーの欠け | `unknown` に理由を入れて返す（書き手を特定できないとして断る側へ倒す） | 呼び出し元が番号と理由を出す | 再実行できる |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `EDITS_PAGE` | 定数 | `plugins/ndf/src/ndf/adapters/github_authors.py` | 100（接続 1 つで読める最大の件数。設計書の「履歴がそろったことの確かめ」） |
| `EDIT_HISTORY_LIMIT` | 定数 | 同上 | 100（GitHub が残す編集の履歴の件数。元の内容と直近の 99 件） |

2 つは同じ 100 だが、意味が違う（読む件数と、GitHub が残す件数）ので別の名前にする。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read_authors` | `GitHub.aliased`・`GitHub.aliased_partial`・`github_pulls.points_only_at`・`GitHub.repository`・`GitHub.nodes`・`GitHub.issue_body` | `grep -n "def aliased\|def repository\|def nodes\|def issue_body\|def graphql" adapters/github.py`、`grep -n "def points_only_at" adapters/github_pulls.py` | `aliased`・`aliased_partial` は使えない。通常の `graphql` が `NOT_FOUND` だけの誤りを捨て、混在した誤りから `NOT_FOUND` の `path` を除くので、不存在と権限の不足を見分けられない。`points_only_at` も誤りの種類を見ない。`GitHub.repository` の `every_error` と `github_pulls.aliased_query` を使う。`nodes` は 1 つの節点の名前しか選べず、`__typename` で分けられない。`issue_body` は REST の `/issues/<番号>` で PR も返すので使えない（受け入れ条件 12） |
| `_parsed` | `Authored.from_rest` | `grep -n "class Authored" adapters/github_pulls.py` | 使えない。REST の形を読み、編集の履歴を持たない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_authors` | 2 件の番号で `hub.repository` が `every_error` を真にして 1 回呼ばれ、送るクエリの各別名の選択が `issueOrPullRequest` の 1 フィールドである（GitHub へ送る文字列を記録して確かめる） | B＋1 件で 2 回呼ばれる。存在しない番号の別名だけを指す `NOT_FOUND` → その番号が `missing`、ほかの番号は読める | 1 つの別名に `FORBIDDEN`、別の別名に `NOT_FOUND` → どちらも `missing` にせず `GitHubError` が上がる。1 つの別名に `NOT_FOUND`、別の別名が誤りの無い null → `NOT_FOUND` の番号だけでなく全体を `GitHubError`（`precondition`）にし、null の番号を `missing` にしない。誤りの無い応答で null → `GitHubError`（`precondition`）。`FORBIDDEN` だけ → `GitHubError`。`path` の無い誤り・`repository` が null・誤りの無い null → `GitHubError` がそのまま上がる |
| `_missing_of` | `NOT_FOUND` だけで、指す別名の値が null → その番号の集まり | 種類の無い誤りが混ざる → None | `FORBIDDEN` が混ざる → None。`path` が別名を指さない → None |
| `_parsed` | GitHub の実際の応答の形（別名の値 1 つに `__typename`・本文・作成者・履歴が入る）から、作成者と編集した 2 人がそろう | `totalCount` が 99 と 100。返った件数が `totalCount` より少ない。`hasNextPage` が真 | `__typename` が `PullRequest` → `pull`。`author` が null → `unknown`。`author` はあるが `login` が無い → `unknown`。`editor` が null → `unknown`。`editor` はあるが `login` が無い → `unknown` |

## まとめの解決

満たす決定: 決定 1・3、受け入れ条件 1〜6・10〜12、不変条件 I2・I3

分け方の理由: 解決は GitHub に触れずにテストできるよう、照会を `Lookup`（本文の照会と権限の照会の 2 つの関数）で受ける。GitHub のクライアントから `Lookup` を作るのは `github_lookup` だけにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `resolve` | `plugins/ndf/src/ndf/progress/requirements_group.py` | 新設 | `(issues: Sequence[int], paths: Sequence[str], lookup: Optional[Callable[[], Lookup]]) -> Resolved` | 出力のパスにスプリントの Issue でない番号があるときだけ照会し、受ける番号・まとめの対応・誤り（パスの欠けを含む）を返す。`lookup` が None（作業場所のリポジトリにリモートが無く、照会先を求められない）で余分な番号があれば、照会せずに `LookupStopped`（`precondition`）を投げる |
| `github_lookup` | 同上 | 新設 | `(remote_url: str) -> Lookup` | 所属の照合で得たリモートの URL（`Affiliation.remote_url`）から `<所有者>/<リポジトリ>` を `repo_of_url` で求め、`GitHub` のクライアントを 1 つ作り、`read_authors` と `permission_strict` を `Lookup` にする。Git を起動しない。`Lookup` は検査 1 回ごとに作り直し、書き手の権限の保存（クライアントの `permission`）を別の検査へ持ち越さない。リモートの URL は同じプロセスの照合の結果を使い回してよい |
| `replaced_issues` | 同上 | 新設 | `(issues: Sequence[int], merged: Mapping[int, Sequence[int]]) -> list[int]` | 元の並びで、まとめた番号が最初に現れた位置にまとめ用の番号を 1 つだけ置いた並びを返す |
| `_extra_numbers` | 同上 | 新設 | `(issues: Sequence[int], paths: Sequence[str]) -> list[int]` | 要求仕様書の形のパスのうち、スプリントの Issue でない番号を返す |
| `_checked_group` | 同上 | 新設 | `(sprint: frozenset[int], found: IssueAuthors, permission: Callable[[str], str]) -> tuple[Optional[tuple[int, ...]], list[str]]` | 1 つのまとめ用の Issue について、種類・1 行目・スプリントの外の番号・書き手の権限を確かめ、対応か誤りを返す |
| `_overlaps` | 同上 | 新設 | `(merged: Mapping[int, Sequence[int]], given: frozenset[int]) -> list[str]` | 元の Issue とまとめ用の Issue が並ぶ誤りと、2 つのまとめ用の Issue が同じ番号を挙げる誤りを返す |
| `_trusted` | 同上 | 新設 | `(found: IssueAuthors, permission: Callable[[str], str]) -> Optional[str]` | 作成者と編集した全員を特定でき、全員が write 以上なら None、そうでなければ特定できない書き手か権限の無い書き手を示す誤りを返す |
| `_stopped_of` | 同上 | 新設 | `(exc: GitHubError, what: str) -> LookupStopped` | GitHub の失敗を、打ち直せば通りうるものは `transient`、ほかは `precondition` の停止にする |

`Resolved` は `issues: tuple[int, ...]`（受ける番号。置き換えの後の並び）、`merged: dict[int, tuple[int, ...]]`、`errors: list[str]` を持つ。`LookupStopped` は `kind: str`（`transient`・`precondition`）、`detail: str`、`retry_after: Optional[float]`、`targets: tuple[str, ...]`（照会できなかった番号か書き手）、`outputs: tuple[dict[str, str], ...]`（照会の前に確定した出力のパスと SHA-256 の組。`resolve` は空で投げ、`recorded_docs` が詰め直して投げ直す）を持つ。

`resolve` が `Lookup` を関数で受ける理由: 出力がスプリントの Issue のパスだけのときは、クライアントを作らず、GitHub の認証も読まない（受け入れ条件 10）。

`github_lookup` が URL を受ける理由: 所属の照合（`ensure_same_repo`）は、同じ呼び出しの中で既にリモートの URL を Git から読んでいる。照会先をそこから求めれば、まとめる経路でも同じ URL を得るための Git の起動を増やさない（設計書の「GitHub を読む回数の上限」の Git の起動の表）。所属を確かめた URL と照会先が同じリポジトリであることも、同じ値から求めるので保たれる。

**パスの欠けの検出は `resolve` だけが行う。** `recorded_docs` はパスの欠けを見ず、`resolve` が返した受ける番号のパスのファイルを読むだけにする。欠けの文は今と同じ `要求仕様書のパスが無い: issues/issue-<番号>-requirements.md` で、`resolve` が `errors` に入れる。

- `resolve`
  - 事後条件: `errors` が空なら、`issues` の要求仕様書のパスの集まりが `paths` の集まりと同じである（受ける番号をすべて覆う）。余分な番号が無いときも、スプリントの Issue のうちパスの無い番号を欠けとして `errors` に入れる。`errors` が空でないとき、`issues` と `merged` は使わない
  - 副作用: 余分な番号があるときだけ GitHub を読む（本文の照会 ceil(N/B) 回、権限の照会は書き手ごとに 1 回）
- `_checked_group`
  - 事後条件: 作成者を特定できない（`author` が None）ときは、関係（`association`）の値にかかわらず「書き手を特定できない」として断り、権限を照会しない。作成者を特定でき、その関係が OWNER のときだけ、作成者の権限を照会しない。編集した人は OWNER でも照会する

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `resolve` | 照会の一時的な失敗 | 通信の失敗・5xx・利用上限 | `read_authors` か `permission` の `GitHubError`（`passing` が真） | `LookupStopped`（`transient`）を投げる | 呼び出し元が停止理由 `transient`、番号、残りの秒を出す | 何も書かない。待ちの記録から照会だけをやり直せる |
| `resolve` | 照会する側の不足 | 401・`repository` が null・`PermissionUnknown` | `GitHubError`（`passing` が偽）、`PermissionUnknown` | `LookupStopped`（`precondition`）を投げる | 停止理由 `precondition`、番号か書き手と理由。認証か権限の不足なら、GitHub の token とリポジトリの権限を管理する人に確認と修正を頼む案内（conductor は token も権限も変えない） | 権限を管理する人が直した後、同じ出力でやり直せる |
| `resolve` | 照会先が無い | 作業場所のリポジトリにリモートが無い（`Affiliation.remote_url` が None） | `lookup` が None で余分な番号がある | 照会せずに `LookupStopped`（`precondition`）を投げる | 停止理由 `precondition`、照会先のリポジトリを求められないのでまとめによる対象の置き換えをしないこと | 何も書かない。続け方は、スプリントを作る前（`new`）か作った後（`finish`・`next`・`work`）かで違う。作る前なら、GitHub のリモートを設定してから同じ `new` を打ち直せる。作った後は、リモートを設定しても同じ出力ではやり直せない。リモートの無い作業場所で作ったスプリントは、記録の `repo` がローカルのパスで、リモートを設定した後の識別（`repo_id`）は URL になるので、`ensure_same_repo` が `resolve` より先に所属の違いとして断るためである。このため、案内は次の 2 つを示す。(1) 元の Issue（スプリントの Issue）のパスだけの出力で `finish` する。まとめずに今と同じく完了できる。(2) まとめが必要なら、GitHub のリモートを設定してから、`new` でスプリントを作り直す |
| `_checked_group` | 確定した誤り | Issue が無い・PR・1 行目が形でない・スプリントの Issue を挙げない・スプリントの外の番号・書き手（作成者か編集した人）を特定できない・権限が write 未満 | `IssueAuthors` の値と `permission` の戻り | 誤りの文を返す | 呼び出し元が工程を完了にせず、誤りを並べる | 何も書かない。出力か本文を直して再実行できる |
| `_overlaps` | 重なり | C と A を並べた・2 つの C が同じ A を挙げた | 対応と出力の番号の突き合わせ | 誤りの文を返す | 同上 | 同上 |

`_stopped_of` は、`progress/invoke.py` の `_github_kind` を呼ばずに、`GitHubError.passing` を直接読む。理由は次の 2 つである。

- `_github_kind` は `passing` を 1 行で読むだけで、区分の規則の正は `passing` にある
- `invoke.py` を読むと、要求の工程の検査が工程の起動の部品に依存する

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `resolve` | 余分な番号が無く、スプリントの Issue のパスがそろう | 照会せず、`issues` はスプリントの番号のまま、`merged` は空 |
| `resolve` | 余分な番号が無く、スプリントの Issue のパスが欠ける | 照会せず、`errors` に欠けた番号ごとの `要求仕様書のパスが無い`（今と同じ文） |
| `resolve` | 余分な番号があり、すべて対応が通り、重なりが無く、置き換えた後の並びのパスがそろう | `replaced_issues` の並び、`merged` は通った対応 |
| `resolve` | 余分な番号があり、対応は通るが、置き換えた後の並びのパスが欠ける | `errors` にパスの欠け（例: C が A だけを挙げ、出力が C だけ → B の欠け） |
| `resolve` | 余分な番号のどれかが誤り | `errors` に番号ごとの理由。パスの欠けの誤りも、置き換えた後の並びで併せて出す |
| `resolve` | 余分な番号があり、`lookup` が None | 照会せずに `LookupStopped`（`precondition`） |
| `_checked_group` | `kind` が `pull` | 「Issue でない」 |
| `_checked_group` | `kind` が `missing` | 「Issue が無い」 |
| `_checked_group` | `merged_issues` が None か、スプリントの Issue を 1 つも挙げない | `対象の Issue の要求仕様書でないパス`（今と同じ文） |
| `_checked_group` | 1 行目にスプリントの外の番号がある | 外の番号を示す誤り |
| `_checked_group` | `unknown` がある（作成者を特定できないときを含む。関係が OWNER でも同じ） | 書き手を特定できない理由。権限は照会しない |
| `_checked_group` | 上のどれでもなく `_trusted` が誤りを返す | 権限の無い書き手 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `resolve` | `requirements_stage.recorded_docs` | `grep -n "def recorded_docs" progress/requirements_stage.py` | パスの欠けの検出と文を `recorded_docs` から `resolve` へ移す（文は変えない）。`recorded_docs` はファイルの読み取りと SHA-256 だけを残す |
| `_trusted` | `GitHub.trusts_strict` | `grep -n "def trusts_strict" adapters/github.py` | 使えない。作成者だけを見る（決定 3 の採らなかった案）。権限の照会（`permission_strict`）と区分の値（`WRITE_PERMISSIONS`・`OWNER_ASSOCIATION`）は使う |
| `_stopped_of` | `invoke._github_kind` | `grep -n "def _github_kind" progress/invoke.py` | 規則の正の `GitHubError.passing` を使う（上の理由） |
| `github_lookup` | `GitHub` の作り方（`answering.SharedHub`）、`Git.remote_repo`・`git.repo_of_url` | `grep -rn "GitHub(" progress/gate/answering.py`、`grep -n "def remote_repo\|def repo_of_url" adapters/git.py` | `GitHub` は同じ作り方を使う。`Git.remote_repo` は URL を Git から読み直すので使わず、受けた URL に `repo_of_url` を当てる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `resolve` | A・B のスプリントで C の 1 本 → `issues` が C、`merged` が C→A・B。A・B・D で C・D → C・D | 余分な番号が無いとき `lookup` を呼ばない | `transient`・`precondition` の停止。A・B のスプリントで A だけを渡す → `lookup` を呼ばずに B のパスの欠け。C が A だけを挙げ、C だけを渡す → B のパスの欠け。`lookup` が None（リモートの無いリポジトリ）で C を渡す → `precondition`。A・B だけで `lookup` が None → 今と同じく受ける |
| `replaced_issues` | A・B・D と C→A・B → C・D | まとめた番号が離れている（A・D・B）→ C は A の位置 | — |
| `_checked_group` | 書き手が全員 write | 作成者を特定できた OWNER は照会しない。OWNER の編集した人は照会する | 上の分岐の表の各行。作成者が null で関係が OWNER → 照会せずに断る |
| `github_lookup` | `https://github.com/o/r.git` から `o/r` のクライアントを作る | — | Git を起動しない（`Git` を差し替えて呼ばれないことを確かめる） |
| `_overlaps` | 重ならない | — | C と A。C と E が同じ A |
| `_stopped_of` | 5xx → `transient` | `retry_after` を持つ失敗 | 401 → `precondition` |

## 照会の待ちの記録

満たす決定: 決定 3、受け入れ条件 6・10、不変条件 I5

分け方の理由: 待ちの記録を作る・読む・判定する処理を 1 つのモジュールに集め、`next`・`work`・`finish`・`check`・`wait` の入口はこのモジュールの関数を呼ぶだけにする（設計書の「待つ間と再開の経路」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `current_wait` | `plugins/ndf/src/ndf/progress/requirements_wait.py` | 新設 | `(events: Sequence[model.Event], rev: int, epoch: int) -> Optional[WaitRecord]` | 要求の工程の行の最後の待ちの記録が、今の回のもので閉じていなければ返す。待ちの記録より後に同じ行の `failed`・`retry`・`disabled`・`cancelled` があるか、スプリント全体が中止済み（`model.is_terminal`）なら、閉じたものとして None を返し、呼び出し元は通常の状態の判定（中止なら中止の結果）へ進む。`disabled` を入れるのは、利用者が照会待ちの要求の工程を無効にした後に、古い待ちから `manual_finished`（`disabled` からも書ける）を書かないためである |
| `wait_drafts` | 同上 | 新設 | `(stop: Stopped, epoch: int, outputs: Sequence[Mapping[str, str]], previous: Optional[WaitRecord], now: datetime, rev: int, *, entry: str, reason: Optional[str], row_state: str) -> list[model.EventDraft]` | 待ちの記録を書き直すイベントか、回数を使い切ったときの「待ちを閉じるイベント（行が実行中なら `transient` の失敗のイベントも）」を返す。`entry` と `reason` は今回の照会を始めた入口（`work` か `finish`）と、`finish` の `--reason` で、記録にはいつも今回の値を書く。初回の `finish` は `previous` が無いので、理由はこの引数からしか得られない。`row_state` は書く時点の行の状態で、上限に達したときの処理を決める |
| `retry_used` | 同上 | 新設 | `(failures: int) -> int` | `causes.retry_delay` に渡す再実行済みの回数（`failures - 1`）を返す |
| `retry_seconds` | 同上 | 新設 | `(failures: int, retry_after: Optional[float]) -> Optional[float]` | 続けて失敗した照会の数 `failures` から、次の照会までの秒を返す。`retry_delay({"kind": "transient"}, retry_used(failures))` と `retry_after` の長いほう。`retry_delay` が None（回数を使い切った）なら None。`wait_drafts` の時刻と、`_cmd_new` の打ち直しの両方がこの関数だけで求める |
| `claimed_resume` | 同上 | 新設 | `(st: store.Store, machine_id: str, record: WaitRecord, *, held: bool) -> ContextManager[Optional[WaitRecord]]` | 照会の再開を 1 つの呼び出しに限る（`next`・`work`・`finish` のどれから呼んでも同じ。`wait` は呼ばない）。`store.run_lock` を待たずに取り、取れなければ None を渡す。呼び出し元が既に同じ排他を持つとき（`held` が真。`work` と、`reopening.work_stopped` の中の `finish`）は取り直さない。取れたら待ちの記録を読み直し、`seq` が同じで時刻を過ぎていればその記録を、変わっていれば読み直した記録を渡す |
| `waiting_result` | 同上 | 新設 | `(machine_id: str, record: WaitRecord, now: datetime) -> dict[str, Any]` | 停止理由・残りの秒（`cause.retry_after`）・結果の `next` を持つ結果 JSON を返す。`transient` の `next` は `ndf progress wait <ID>`（時刻まで待って再開するのは `wait`。設計書の「待つ間と再開の経路」）、`precondition` は結果に `next` を載せず、直した後に打つ `ndf progress next <ID>` を `routes` と文にだけ載せる（既存の手順は `next` だけがあれば自動で打つので、修正の前に照会が繰り返されないようにする）。呼ぶ前に、呼び出し元が所属の照合（`lazy_affiliation`）を通す |
| `wait_until_due` | 同上 | 新設 | `(record: WaitRecord, deadline: float, clock: Callable[[], float], now: Callable[[], datetime], sleep: Callable[[float], None], reread: Callable[[], Optional[WaitRecord]]) -> tuple[str, Optional[WaitRecord]]` | `run._cmd_wait` が使う。2 つの残りの秒を別々の時計で求めて比べる。再開までの秒は日時の `record.retry_at - now()`、上限までの秒は単調な時計の `deadline - clock()` である（`deadline` は既存の `wait` と同じく `time.monotonic()` から作る値で、日時と直接比べない）。一度に眠らず、作業の稼働を待つときと同じ間隔（`WAIT_POLL` の `interval`。1 秒）と残りの秒の短いほうずつ眠り、眠るたびに `reread()` を呼ぶ。`reread()` は、最後に読んだイベントの番号より後にイベントが増えていなければ、前の判定をそのまま返す（下の「待つ間の読み直しの量」）。増えていれば、増えた分だけを読んで `current_wait` を判定し直す。別の呼び出しが待ちを書き直した（`seq` が変わったが、今の回の有効な待ちがある）ときは、新しい記録の停止理由で分ける。新しい記録が `transient` なら、その `retry_at` で、元の `wait` の上限の内で待ち直す。`precondition`（`retry_at` を持たない）なら、待つのをやめて `precondition` を返し、呼び出し元は修正の案内を返す（結果に自動で打つ `next` は載せない）。`closed` を返すのは、有効な待ちが無くなった（無効にした・中止した・流し直した・完了した・上限で閉じた）ときだけで、呼び出し元は通常の状態の判定へ進む。再開の時刻に達したら `due`、上限が先なら `deadline` を返す（戻り値は `due`・`deadline`・`closed`・`precondition` の 4 つの値の文字列。`closed` 以外のときは、最後に読み直した記録も返す）。`due` を返す直前にも読み直す。時計・眠り・読み直しは引数で受け、テストで本物の時間を待たない |
| `due` | 同上 | 新設 | `(record: WaitRecord, now: datetime) -> bool` | やり直してよい時刻を過ぎたかを返す（`precondition` の記録は時刻を持たず、いつも真） |
| `changed_paths` | 同上 | 新設 | `(record: WaitRecord, root: Path) -> list[str]` | 残した出力のパスのファイルをメインディレクトリから読み直し、SHA-256 が違うパスを返す |

`WaitRecord` は `seq: int`（記録のイベントの番号）、`step: str`（止まった処理。照会なら `lookup`、承認の取り消しなら `revoke`）、`kind: str`、`detail: str`、`targets: tuple[str, ...]`、`retry_after: Optional[float]`（GitHub が示した秒）、`revocations: tuple[dict[str, Any], ...]`（`step` が `revoke` のときの取り消しの対象。PR の番号と承認の記録）、`revoked: tuple[dict[str, Any], ...]`（コメントを書きキューから外したことまで応答で確かめた取り消しの識別子。PR の番号・承認の対象・`approvals` の組）、`merged_prs: tuple[dict[str, Any], ...]`（取り消しの途中でマージ済みと分かった PR の番号とマージのコミット。完了を書くときの警告に使う）、`epoch: int`、`issues: tuple[int, ...]`（検査に使った文脈の `issues`）、`outputs: tuple[dict[str, str], ...]`（パスと SHA-256）、`failures: int`、`retry_at: Optional[datetime]`、`entry: str`（照会が止まった入口。`work` か `finish`）、`reason: Optional[str]`（`entry` が `finish` のときの `--reason`）を持つ。再開で照会が通ったときに書くイベントは、行の状態でなく `entry` で決める。回数を使い切ったときの書き込みは、`entry` でなく書く時点の行の状態で決め、実行中なら工程を失敗にし、開始前・失敗済みなら状態を変えない（設計書の「止まった入口で分ける再開の書き込み」、`wait_drafts` の事後条件）。`entry` が `work` なら出力のイベントと `finished`、`finish` なら出力のイベントと、`reason` を載せた `manual_finished` を書く。`Stopped` は `LookupStopped` と `reopening.RevokeStopped` のどちらかで、どちらも `kind`・`detail`・`targets`・`retry_after` を持つ。

**待つ間の読み直しの量**: `wait` は、待ちが閉じたことを時刻の前に知るために、1 秒ごとに読み直す。待つ時間の上限が W 秒なら、1 回の `wait` で最大 W 回読む（上限が 50 分なら約 3,000 回）。既存の `run.read` は、定義のスナップショットとスプリントの全イベントを読むので、毎回これを使うと、読む量がイベントの数に比例して増える。この設計では、毎回の読み直しを、最後のイベントの番号（既存の `store.last_seq`。1 行を返す問い合わせ）だけにする。番号が増えたときだけ、増えた分のイベント（既存の `store.read_events` の `after`）を読み、前の判定に重ねて `current_wait` を判定し直す。

| 読み方 | 1 回の読み直しで読む量 | 採るか |
| --- | --- | --- |
| 最後の番号だけを読み、増えた分だけを足す（この設計） | ふつうは 1 行。イベントが増えた回だけ、その件数 | 採る |
| 毎回 `run.read` で全履歴を読む | 定義と全イベント | 採らない。同じ判定に、毎秒イベントの数だけの読み取りが要る |
| 読み直さず、時刻か上限まで一度に眠る（前の案） | 0 | 採らない。待ちを閉じても、時刻か上限まで進行役に結果が届かない |

既存の作業の稼働の待ち（`is_live`）も 1 秒ごとに排他の状態を問い合わせており、問い合わせの回数の桁はそれと同じである。

- `wait_drafts`
  - 事後条件: `failures` は `previous` の値に 1 を足した値（`previous` が別の回のものなら 1）。`failures` は初回の失敗を含めた、続けて失敗した照会の数である。`retry_at` は、`now` に `retry_seconds(failures, stop.retry_after)` の秒を足した時刻（設定の間隔と GitHub が示した秒の長いほう）
  - 事後条件: 書く記録の `entry` と `reason` は、引数の今回の値である。`previous` の `entry` が `work` で今回が `finish` なら、`finish` の値に書き直る
  - 事後条件: `retry_seconds` が None（回数を使い切った）なら、待ちの記録の代わりに、待ちを閉じるイベント（payload の `closed` が真、`seq` は閉じる待ちの記録の番号）を返す。`row_state` が実行中なら、`entry` によらず、同じ下書きの続きに停止理由 `transient` の工程の失敗のイベントを足す。待ちだけを閉じて実行中に残すと、`finish` も `retry` も受けられず、次の `next` が残った作業の結果から照会を始めるためである。開始前・失敗済みなら失敗のイベントを足さず、行の状態を変えない（開始前の行から失敗への遷移は無い）。閉じた後の `current_wait` は None を返す
  - 事後条件: `precondition` は回数を数えず、`retry_at` を持たない
- `claimed_resume`
  - 副作用: `store.run_lock` を、照会の前から、完了か新しい待ちの記録を書き終えるまで持つ。照会が戻ってから書き終えるまでに外すと、DB に古い `seq` の待ちの記録が残り、別の再開が同じ照会を送るためである。プロセスが中断すれば排他は外れる（SQLite は flock、PostgreSQL は接続ごとの advisory lock）。中断した照会は何も書いていないので、次の `next` か `finish` が同じ待ちの記録から引き継ぐ
  - 事後条件: 排他を取った後に、待ちの記録の `seq`・回・行の状態を読み直し、`current_wait` が None を返す（閉じた・無効にした・流し直した）なら None を渡す。呼び出し元は照会も書き込みもしない
- `changed_paths`
  - 副作用: メインディレクトリのファイルを読む

**失敗の数と再実行済みの回数の対応**: 既存の `invoke.retrying` は、初回の失敗に `used=0` を渡して 2 秒待ち、`used` が `attempts`（5）に達するまで再実行する。初回を含めて 6 回呼び、再実行は 5 回である。照会の待ちもこれと同じ数え方にするため、`retry_delay` には失敗の数でなく再実行済みの回数（`failures - 1`）を渡す。

| 続けて失敗した照会の数（`failures`） | `retry_delay` に渡す回数 | 次の照会までの間隔（設定の値） | 結果 |
| --- | --- | --- | --- |
| 1（初回） | 0 | 2 秒 | 待ちの記録を書く |
| 2 | 1 | 4 秒 | 待ちの記録を書き直す |
| 3 | 2 | 8 秒 | 同上 |
| 4 | 3 | 16 秒 | 同上 |
| 5 | 4 | 32 秒 | 同上 |
| 6 | 5 | None | 待ちを閉じ、工程を `transient` で失敗にする |

GitHub が回復までの秒を示したときは、表の間隔とその秒の遅いほうを待つ。

`retry_delay` を使う理由: 回数・最初の間隔・倍率・頭打ちは `contracts/limits/cause.transient.json` が持つ。設計書は新しい設定を足さないと決めた。`transient` は `requires_retry_after` を持たないので、`retry_delay` は設定の間隔だけを返す。GitHub の示した秒との遅いほうを採るのはこの関数の中で行う。

**承認の取り消しで止まったときの再開**: `keep` で開き直した要求の工程の完了で承認の取り消しを GitHub へ送れなかったときも、同じ待ちの記録を書く。`step` を `revoke` にし、取り消しの対象（`revocations`）と、送れなかった理由の区分（`kind`）・GitHub が示した秒（`retry_after`）を残す。`revoke` は、PR ごとにコメントの書き込みとキューからの取り外しの結果を確かめ、取り消し済みと言える PR の番号を順に集める。

これまでの `merge_approval.write_revocations` は、`hub.dequeue` の戻り値を捨てていた。`hub.dequeue` は、照会や取り外しに失敗しても例外を投げず、結果 `failed` を返すことがある。このため、関数が正常に戻っても、PR をキューから外せたとは言えない。この設計では、`write_revocations` が PR ごとの結果（`RevokeOutcome`）を返すように変え、`revoker` がそれを次の表で振り分ける。`RevokeOutcome` は次の 4 つを持つ。

- PR の番号
- 取り消しごとの行の状態。取り消しの識別子（下の「取り消しの識別子」）と組にして持つ
- `hub.dequeue` の結果。外す必要が無かった PR は None
- `holders`: 失効させていない承認を持つ別のアカウント（既存の `_other_holders` の結果を PR ごとに集めたもの）。これまでは全 PR の分を 1 つにまとめ、最後に `TrailError` を投げていた。この設計では PR ごとに持ち、`RevocationsStopped.outcomes` から回収するときも PR ごとに判定できるようにする。すべての PR を処理し終えた後に `holders` のある PR があれば、これまでどおり `TrailError` に当たる停止にする

**取り消しの識別子**: 1 つの PR に、承認の対象（`MergeTarget`）の違う取り消しが複数ありうる。取り消し済みの記録は PR の番号だけでなく、取り消しごとに、PR の番号・承認の対象（マージ先と HEAD）・取り消す承認の識別子（`approvals`）の組で持つ。再開で引き継ぐのは、この組が求め直した取り消しと一致するものだけである。

下の表の「行がそろった」の行のうち、取り消し済みにするのは `holders` が空の PR だけである。

PR ごとの行の状態は、次の 4 つである。1 つの PR に取り消しが複数あれば、すべての状態がこの 4 つのどれかのときに「行がそろった」とする。

- `written`: この呼び出しで書いた
- `present`: 既にあった
- `absent`: 未確定の取り消しで、PR に承認の行も失効の行も無く、取り消す承認がもともと無いと確かめた（既存の `_traced` が偽で何も書かない場合）
- `gone`: 確定済みの取り消しで、取り消す承認のコメントが削除か編集されて承認の行として数えられず、失効の行も無い（既存の `_not_voided` が偽で何も書かない場合）。`merge_approval` は編集・削除されたコメントを承認に数えないので（`_unedited_rows`）、取り消す承認はもう効いていない。`gone` で省くのは失効の行の書き込みだけである。キューから外すかの判定は、既存の `_revoke_one` のとおり行う（残すべき承認が無いか、別のアカウントの承認が残れば外す）。承認のコメントが編集・削除されても、PR はキューに入ったままのことがあるためである。書く行が無いので行がそろったとして扱い、キューの結果で振り分ける

| PR ごとの結果 | 扱い |
| --- | --- |
| 行がそろった。外す必要が無かった（`dequeue` の結果が None。`absent` だけの PR と、`_revoke_one` が残すべき承認があると判定した PR が入る。`gone` の PR も、`_revoke_one` が外すと判定すれば下の `dequeue` の結果の行で振り分ける）。別のアカウントの承認は残っていない | 取り消し済み（`revoked` に入れる） |
| 行がそろったが、別のアカウントに失効させていない承認が残る（`RevokeOutcome.holders` が空でない。既存の `_other_holders`） | `dequeue` の結果によらず取り消し済みにしない。そのアカウントの `ndf ci merge` は古い承認で通るためである。`RevokeStopped`（`precondition`）で止め、案内は既存の `TrailError` と同じく、承認を書いたアカウントで打ち直すよう求める。`dequeue` の結果が `merged` なら、マージ済みの警告にも載せる |
| 行がそろった。`dequeue` の結果が `removed`（外した）か `not_queued`（キューに無い） | 取り消し済み |
| 行がそろった。`dequeue` の結果が `superseded`（今のマージ先と HEAD に有効な別の承認があり、外さないと決めた） | 取り消し済み。既存の `_queued_on_another` の判断のとおり |
| 行がそろった。`dequeue` の結果が `merged`（マージ済み） | 取り消し済み。キューに外す対象が無いので待っても変わらない。PR の番号とマージのコミットを `RevokeOutcome` から集める。後の PR で止まったときは、待ちの記録の `merged_prs` に残し、再開で完了を書くときの警告に載せる。止まらなければ、その呼び出しの結果の警告に載せる。どちらも conductor が利用者へ伝える。既存の呼び出し元（`retry` の開き直し・設計承認ゲートの回答・承認の待ちの書き直し）も、`revoker` が返す警告を結果の警告に足す。開き直した設計の工程は、マージ済みの設計を作り直す既存の経路（`progress/redo_decide.py` の `redo_needed`）で進む。以前からマージ済みの設計でも、取り消しの途中でマージされた設計でも、マージは戻せず、作り直しで直すことは同じなので、2 つを分けずに作り直しへ進める |
| `dequeue` の結果が `failed` で、原因（`Dequeued.cause`）が `transient` | 取り消し済みにしない。`RevokeStopped`（`transient`）で止め、`Dequeued.retry_after` を `RevokeStopped.retry_after` に載せて待ちの記録の時刻まで引き継ぐ（設定の間隔との長いほう）。再開でこの PR から送り直す |
| `dequeue` の結果が `failed` で、原因が `permission`（キューを操作する権限が無い） | 取り消し済みにしない。`RevokeStopped`（`precondition`）で止め、自動ではやり直さない。案内は、マージキューを操作する権限が無いことと PR の番号を示し、リポジトリの権限を管理する人に権限の確認を頼み、直った後に同じ `next` か `finish` を打つ |
| `dequeue` の結果が `failed` で、原因が `other`（読めなかった応答・想定外の状態） | 取り消しにしない。`RevokeStopped`（`precondition`）で止め、自動ではやり直さない。案内は、権限の問題とは書かず、PR の番号と、失敗した操作（キューの状態の照会か取り外し）と、`Dequeued` が示した理由を示し、原因を解消してから同じ `next` か `finish` を打つ。これまでの `Dequeued` は区分（`cause`）と待ちの秒しか持たないので、下の「`Dequeued` に失敗した操作と理由を足す」の変更で渡す |
| `dequeue` の結果が `entry_changed`（照会の間にキューの項目が変わった） | 取り消し済みにしない。`RevokeStopped`（`transient`）で止め、再開でこの PR から送り直す |
| 行を書く前に例外で止まった・応答が分からない | 取り消し済みにしない。例外の区分（`GitHubError.passing`）で `transient` か `precondition` にし、再開で送り直す。例外より前の PR の結果は捨てない（下の「途中で例外が出たときの結果」） |

**途中で例外が出たときの結果**: `write_revocations` は PR を順に処理するので、2 件目で `GitHubError` が出ても、1 件目の行とキューの結果は確定している。例外だけを上げると、1 件目の結果が失われ、再開で 1 件目へも送り直す。このため、例外を `RevocationsStopped`（`outcomes`: 例外までに確定した PR ごとの `RevokeOutcome`、`cause`: 元の例外）に包んで投げる。`revoker` は `outcomes` を上の表で振り分けて（`holders` が残る PR は `revoked` に入れない）`revoked` と `merged_prs` に入れ、`cause` の区分で `RevokeStopped` を作る。例外が出た PR は結果を持たないので、再開で送り直す。

**`Dequeued` に失敗した操作と理由を足す**: これまでの `github_queue._failed` は、例外から区分（`cause`）と待ちの秒（`retry_after`）だけを残し、応答に必須の項目が欠けたとき（`github_merge.dequeue_decision`）は区分 `other` だけを返していた。これでは、案内でキューの照会と取り外しのどちらに失敗したかを示せない。この設計では、`Dequeued` に次の 2 つを足し、失敗を返す 3 か所がそれぞれ値を入れる。

| 足す値 | 中身 | 入れる箇所 |
| --- | --- | --- |
| `operation` | 失敗した操作。`query`（キューの状態の照会）か `leave`（キューからの取り外し） | `dequeue` の照会の失敗は `query`、外す変更の失敗（`_after_failed_leave` に渡す結果）は `leave`、`dequeue_decision` の項目の欠けは `query` |
| `reason` | 案内に出す短い理由。HTTP の状態コードか、欠けていた項目の名前だけで組み立てる。応答の本文はそのまま載せない | `_failed` は例外の状態コードから、`dequeue_decision` は欠けていた項目（`merged`・`isInMergeQueue`）の名前から作る |

`_failed` は操作を引数で受ける（`_failed(exc, operation)`）。`Dequeued` の既存の値は変えないので、`ndf ci merge` などの既存の呼び出し元は今と同じに動く。

`write_revocations` の結果を見て止めるのは、既存の開き直し（`retry` の開き直し・設計承認ゲートの回答）の取り消しにも当たる。これらも `revoker` を通るので、キューから外せなかった PR を外せたと扱うことは、どの経路でも無くなる。

止まったときは、取り消し済みと確かめた取り消しの識別子（PR の番号・承認の対象・`approvals` の組）を `RevokeStopped.revoked` に載せ、待ちの記録の `revoked` に残す。前の待ちの記録の `revoked` からは、今回求め直した取り消しと識別子が一致するものだけを引き継いで足す。同じ PR でも、取り消す承認が別のものに変わっていれば、旧い承認の記録は引き継がない。応答が分からないまま止まった取り消しと、`holders` が残る PR の取り消しは載せない。

**再開は検査からやり直す**: 再開した `next` か `finish` は、`step` が `revoke` でも、`lookup` の待ちと同じく、照会を含む検査を最初からやり直す。検査の結果を待ちの記録に残して照会を飛ばすと、待つ間に C の本文が編集されても気づかない（たとえば `precondition` で止まっている間に、write の無い人が C の 1 行目を書き換える）。I3 の本文と書き手の権限は、完了を書く回ごとに確かめる必要がある。照会は、余分なパスがある回だけで、回数は「GitHub を読む回数の上限」の 1 回分の検査と同じである。

- `next` の再開では、残した出力（`outputs`。パスと SHA-256）のファイルを読み直し、SHA-256 が違えば、`lookup` の待ちと同じく `bad_report` で `finish` での渡し直しを案内する
- やり直した検査の結果で、`keep` の比較から取り消しの対象を求め直す
- 求め直した取り消しを 1 件ずつ、待ちの記録の `revoked` の識別子（PR の番号・承認の対象・`approvals`）と照合する。一致する取り消しは取り消し済みとして引き継ぎ、送り直さない。PR のすべての取り消しが一致したときだけ、その PR を飛ばし、コメント一覧も読まない。一致しない取り消しが 1 件でもある PR は送り直す（一致した取り消しの行は既にあるので、書き足されない）
- 対象から外れた PR の `revoked` は捨てる（取り消した行は PR に残るが、取り消しは打ち直しても状態が変わらない）
- 既に取り消しを書いた PR へ送り直しても状態は変わらない（`merge_approval.write_revocations` は、取り消しの記録が既にある PR には書き足さない。実装で確かめ、書き足すなら PR ごとに読んでから送る）

**確定した結果は止まった処理の種類によらず持ち越す**: 再開は照会からやり直すので、取り消しで止まった後の再開で照会が一時的に失敗すると、新しい待ちの記録は `step` が `lookup` になる。`revoked` と `merged_prs` を `step` が `revoke` の記録だけに置くと、この時点で確定済みのマージと取り消しの記録が失われる。この設計では、`wait_drafts` が同じ回（`epoch` が同じ）の前の待ちの記録から、`step` によらず `merged_prs` と `revoked` を新しい記録へ写す。`merged_prs` は、完了を書くときに警告へ載せてから捨てる。`revoked` は、上のとおり再開の照合で一致するものだけを使う。回が変われば、どちらも写さない。

出力のパスと SHA-256 は、待ちの記録の `outputs` の 1 か所だけに置く。検査の結果は記録しないので、同じ値を 2 か所に持たない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `wait_drafts` | 回数を使い切った | `transient` が設定の回数だけ続いた | `retry_seconds` が None | 行が実行中なら、待ちを閉じるイベントと工程の失敗のイベントを、同じ書き込みで返す。開始前・失敗済みなら待ちを閉じるイベントだけを返す | 停止理由 `transient`。入口が `work` なら `failed_routes` に従う続け方、`finish` なら同じ `finish` を打ち直す案内 | 待ちは閉じ、実行中だった行は失敗になっているので、次の `next` は照会を始めない。失敗の行は `ndf progress retry` か `finish`（同じ出力と理由で打ち直せる）で続ける。開始前の行は `finish` の打ち直しか通常の `next` で続ける |
| `claimed_resume` | ほかの呼び出しが再開している | 同じ時刻に `next` と `finish` が再開した | `store.run_lock` を取れない | None を渡す。呼び出し元は照会せず、`waiting_result`（残りの秒は 0）を返す | 停止理由 `transient`、結果の `next` に `ndf progress wait <ID>`。その `wait` は、先の再開が排他を持つ間は同じプロセスで待ち、外れた後の記録から結果を返すので、待つ間に CLI を起動し直さない | 何も書かない。先の再開が終わった後に打ち直せる |
| `changed_paths` | ファイルを読めない | 待つ間に消した・移した | `OSError` | 違うパスとして返す | 呼び出し元が `bad_report` と変わったパスを出す | 待ちの記録は残る。`finish` で渡し直せる |
| `current_wait` | 記録の形が違う | 手で書いた記録・形の変更 | payload のキーの欠け | 待ちの記録が無いとして None を返さず、`internal.InternalError` で止める（黙って照会を始めると上限を越えて打つため） | 停止理由 `internal` | 記録を直すまで再実行できない |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 待ちの記録のイベントの種類 | 定数 | `plugins/ndf/src/ndf/progress/requirements_wait.py` | 設計書の「未確認のまま残ること」のとおり、今ある待ちの状態から実装で選ぶ。`requirements_stage.EPOCH_KINDS` に入れない |
| 待ちの記録の payload | 型 | 同上 | `{"step": "lookup" \| "revoke", "cause": {"kind", "detail", "targets", "retry_after"?}, "revocations"?: [...], "revoked"?: [{"pr", "target", "approvals"}], "merged_prs"?: [{"pr", "commit"}], "epoch", "issues", "outputs": [{"path", "sha256"}], "failures", "retry_at"?, "entry": "work" \| "finish", "reason"?}`。待ちを閉じるイベントは `{"closed": true, "seq": <閉じる待ちの記録の番号>}` |
| 回数・間隔の上限 | 設定値 | `plugins/ndf/contracts/limits/cause.transient.json` | 今の値（回数 5・最初の間隔 2 秒・倍率 2・頭打ち 60 秒）。新しい設定は足さない |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 2 つの `next`、`next` と `finish`、`work` と `finish` | 要求の工程の行の待ちの記録と、GitHub への照会 | 照会の前に `claimed_resume` で `store.run_lock` を取り、取った 1 つの呼び出しだけが照会する。取れなかった呼び出しはネットワークへ進まない。取った後に待ちの記録の `seq` と回を読み直し、変わっていれば新しい記録から判定し直す。書き込みのトランザクション（`run.append` の `build`）の中でも `seq` を読み直す | 時刻の前の打ち直しは何も書かない。中断すれば排他が外れ、次の呼び出しが同じ待ちの記録から引き継ぐ。`work` は工程を流す間ずっと同じ排他を持つので、`work` が照会している間の `next` と `finish` は照会しない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `wait_drafts` | `causes.retry_delay`・`causes.policy_of` | `grep -n "def retry_delay\|def policy_of" contracts/causes.py` | `retry_delay` を使う |
| `waiting_result` | `result.stopped`・`result.command` | `grep -n "def stopped\|def command" contracts/result.py` | 使う |
| `changed_paths` | `requirements_docs.worktree_candidates`（`recorded_docs` が使う読み取り） | `grep -n "worktree_candidates" progress/requirements_stage.py` | 使う |
| `current_wait` | `units_wait`（作業の単位の止まり） | `grep -n "^def " progress/units_wait.py` | 使えない。作業の単位のファイルを読み、工程の行のイベントを読まない |
| `due` | — | 時刻の比較だけで、部品は不要 | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `current_wait` | 今の回の記録を返す | 記録の後に回が変わった → None。閉じた記録 → None。記録の後に `failed`・`retry`・`disabled`・`cancelled` → None。照会待ちのスプリントを `ndf progress cancel` で中止 → `wait` は再開のコマンドを返さず中止の結果を返す。開始前の行への `finish` の待ちの後に `ndf progress disable` → `wait` の後の `next` が排他を取った後に読み直し、照会も `manual_finished` も書かない | 形の違う記録 → `InternalError` |
| `wait_drafts` | 1 回目 → `failures` 1、2 秒後 | 上の対応の表の各行の間隔。`retry_after` 60 秒と間隔 2 秒 → 60 秒後。時刻付きの失敗だけが続いても 6 回目の失敗で、待ちを閉じるイベントと失敗のイベントを同じ下書きで返す（行が実行中）。入口が `work` の待ちの後に実行中の行へ `finish` を打ち、その照会で 6 回目に達する → 待ちを閉じ、行を失敗にし、その後の `next` は照会を始めない。開始前の行への初回の `finish` の理由が、引数から記録に入る。開始前の行で 6 回目 → 待ちを閉じるだけ | `precondition` は回数を増やさない |
| `retry_used` | 1 → 0 | 6 → 5 | — |
| `retry_seconds` | 1 回目で GitHub が 30 秒 → 30。示さない → 2 | 5 回目 → 32 | 6 回目 → None |
| `claimed_resume` | 排他が空いていれば記録を渡す | 取った後に `seq` が変わっていた → 読み直した記録 | 排他を取れない → None |
| `waiting_result` | `transient` と残りの秒と `next` | 時刻を過ぎた → 残りの秒 0 | — |
| `due` | 時刻の後 → 真 | ちょうどの時刻 | `retry_at` が無い → 真 |
| `changed_paths` | 同じ内容 → 空 | 1 本だけ違う | ファイルが無い → そのパス |

## 要求の工程の記録

満たす決定: 決定 1・2・5、受け入れ条件 1・2・7・8、不変条件 I1・I4〜I6

分け方の理由: 出力の検査・記録のイベント・移送は今のとおりこのモジュールが持つ（決定 2。置き換えは要求の工程の記録だけが行う）。受ける番号の決め方は `resolve` に任せ、このモジュールは結果をイベントにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `stage_epoch` | `plugins/ndf/src/ndf/progress/requirements_stage.py` | 新設 | `(events: Sequence[model.Event], rev: int) -> int` | 要求の工程の行で回を変えるイベント（開始・開き直し・有効に戻す・完了・出力の記録）のうち最後のものの番号を返す |
| `recorded_docs` | 同上 | 変更 | `(root: Path, issues: Sequence[int], paths: Sequence[str], lookup: Optional[Callable[[], Lookup]]) -> tuple[list[dict[str, str]], Resolved]` | 渡されたパスのファイルを照会の前にすべて読み、パスと SHA-256 の組を確定してから `resolve` を呼ぶ。`resolve` が `LookupStopped` を投げれば、確定した組を `outputs` に詰めて投げ直す |
| `converted` | 同上 | 変更 | `(output: Mapping[str, Any], cwd: Path, issues: Sequence[int], lookup: Callable[[], Lookup]) -> tuple[dict[str, Any], list[str], Optional[Resolved]]` | 渡された `issues` と `merged` を外して警告に載せ、`requirements_docs` を組にし、解決の結果を返す |
| `checked_output` | 同上 | 変更 | `(stage, output, cwd, issues, *, handwritten=False, no_release=False, lookup=None) -> tuple[Any, list[str], list[tuple[str, Optional[str]]], Optional[Resolved]]` | 今の検査に、解決の結果を返す値を足す。`lookup` は呼び出し元が所属の照合の結果（`Affiliation`）から作って渡す。作業場所のリポジトリにリモートが無いときは None を渡す |
| `end_of_stage` | 同上 | 新設 | `(v: View, s: stages.StageDef, out: Any, merged: Mapping[str, Any], cwd: Path, lookup: Optional[Callable[[], Lookup]]) -> StageEnd` | 工程の終わりの検査と、書くイベント（置き換えを載せた出力のイベントと終了）か失敗か待ちを決める。`run._finish_stage` から移す |
| `creation_finish` | 同上 | 変更 | `(snap, path, output, cwd, issues, lookup) -> tuple[list[tuple[str, str]], dict[str, Any], Optional[model.EventDraft]]` | 今の 2 つの値に、置き換えと `merged` を載せた出力のイベント（置き換えが無ければ None）を足す |
| `finish_requirements` | 同上 | 変更 | `(rev, events, done, draft, created, *, epoch: int, issues: Sequence[int]) -> list[model.EventDraft]` | `guarded_write` と同じ照合をしたうえで、完了済みの工程へのパスの違う出力を断る |
| `guarded_write` | 同上 | 新設 | `(end: StageEnd) -> Callable[[View], list[model.EventDraft]]` | 書き込みのトランザクションの中で `stage_epoch` と文脈の `issues` を読み直し、検査に使った値（`end.epoch`・`end.issues`）と違えば `EpochMoved` を投げる。待ちから再開した書き込み（`end.resumed` に使った待ちの記録の番号がある）では、その待ちの記録が今も `current_wait` で有効か（後に `disabled`・`cancelled` などが無いか）も照合し、無効なら書かずに `EpochMoved` を投げる。同じなら `end.drafts` を返す `build` を作る |
| `replayed_finish` | 同上 | 新設 | `(st: store.Store, events: Sequence[model.Event], rev: int, created: Mapping[str, Any], paths: Sequence[str], root: Path) -> Optional[Replay]` | 要求仕様書を記録した有効な完了がある要求の工程（行が完了済みか、引き継いで `disabled` のまま）へ、同じパスの集まりで `finish` が打ち直されたときを扱う。パスごとに `move_state` を呼ぶ。移送が進んでいる（下の「移送が進んでいるとみなす条件」）パスはファイルを読まず、記録の SHA-256 を使う。進んでいないパスだけを読んで SHA-256 を比べる。すべて同じ（か、すべて進んでいる）なら空のイベントを返し、違うパスがあれば、そのパスだけ新しい SHA-256 にし、ほかのパスは記録の値のままの組で、1 つのイベントを返す |
| `effective_completion` | 同上 | 新設 | `(events: Sequence[model.Event], rev: int, created: Mapping[str, Any]) -> Optional[model.Event]` | 最後の開き直しか有効に戻すイベントより後の、最後の完了のイベントを返す。完了のイベントが無く、要求仕様書を引き継いだ引き継ぎのイベント（payload に `carried_requirements` を持つ。下の「入口の呼び出し」）があり、その後に開き直しも有効に戻すイベントも無ければ、引き継ぎのイベントを返す。どちらも無く、旧版の引き継ぎ（`created` に `requirements_docs` があり、要求の工程の行に作成と同じ書き込みの `disabled` があり、その後に `reopened` も `enabled` も無い。下の「旧版の記録から続ける」）なら、その `disabled` のイベントを返す。旧版の引き継ぎの後に `reopened` か `enabled` があれば、その後の新しい完了が書かれるまで None を返す（有効に戻した後は、以前の要求仕様書を移送の対象にしない）。`created` は作成の時点の定義の改訂のスナップショットの文脈で、旧版はこの値をイベントに載せていないので引数で受ける |
| `move_requirements` | 同上 | 変更 | 変えない | 始めに作成の時点の文脈（`created`）を読み、`effective_completion(events, rev, created)` の番号を覚え、移送の記録に載せる。`created` は `move_one` の退避の前の読み直しにも渡す |
| `move_state` | 同上 | 新設 | `(events: Sequence[model.Event], completion: model.Event, entry: Mapping[str, str], place: StashPlace) -> MoveState` | 1 つのパスについて、採る進捗の記録と、使う退避先を決める。`move_one`・`_continue_move` と `replayed_finish` の両方がこの関数だけで決める（下の「採る進捗と退避先の選び方」） |
| `move_one` | 同上 | 変更 | 変えない | 退避の前に `store.approval_lock` を取り、その内側で、始めと同じ `created` を渡した `effective_completion` で完了の番号を読み直す。退避先のファイルの名前に完了の番号を入れる。進捗と退避先は `move_state` で決める |
| `_last_step` | 同上 | 変更 | `(events, path, sha256, completion: model.Event) -> tuple[Optional[MoveStep], Optional[str], Optional[bool]]` | 同じ完了の番号の記録だけを読む。番号の無い記録は、`completion` が更新より前の版の完了（payload に `move_binding` が無い）のときだけ、完了より後に書かれたものを読む。3 つ目の値は、採った最後の記録が完了の番号を持っていたか（記録が無ければ None）で、`move_state` が退避先の選択に使う |
| `_record_move` | 同上 | 変更 | 変えない | 移送の記録に完了の番号（`completion`）を載せる。`_Place` に `completion` を足す |
| `_continue_move` | 同上 | 変更 | 変えない | `move_state` が選んだ退避先を使う。旧い名前の退避先が選ばれたら、今の番号の名前へ改名してから続ける。選ばれなかった退避先は触らずに残し、警告にそのパスを載せる |
| `add_parser` | 同上 | 変更 | 変えない | `set_defaults(action=ACTION)` を足し、所属の照合が入口を見分けられるようにする |

`StageEnd` は `drafts: list[model.EventDraft]`、`failure: Optional[model.EventDraft]`、`waiting: Optional[LookupStopped]`（`outputs` に照会の前に確定したパスと SHA-256 の組を持つ）、`warnings: list[str]`、`epoch: int`（検査に使った回）、`issues: tuple[int, ...]`（検査に使った文脈の `issues`）、`approval: Optional[int]`（検査の時点の `reopening.design_approval(v)` が返すイベントの番号。無ければ None）、`resumed: Optional[int]`（待ちから再開した書き込みなら、使った待ちの記録のイベントの番号）、`target: Optional[Target]`（完了する対象。`reopening.complete_requirements` が `keep` の比較に使う）を持つ。`Replay` は `drafts: list[model.EventDraft]`（何も書かないときは空）を持つ。`EpochMoved` は例外で、受けた呼び出し元（`finishing._cmd_finish`・`run._finish_stage`・待ちからの再開）が検査からやり直す。

**照会と読み取りの順**: 検査は、(1) 出力の形を確かめ、(2) 渡されたパスのファイルをすべて読んでパスと SHA-256 の組を確定し、(3) その後で `resolve` を呼んで照会する。照会が止まると、(2) で確定した組が `LookupStopped.outputs` に入り、`StageEnd.waiting` と `finish` の停止の結果から待ちの記録へ渡る。初回の照会で止まっても、比較元の SHA-256 が待ちの記録に残るので、再開のときに待つ間の直しを見つけられる（`changed_paths`）。(2) で読めないファイルがあれば、照会せずに今と同じ読み取りの誤りで断る。

**書き込みの時点の照合を全経路に当てる**: 既存の `run._finish_stage` の `d.write` は、追記の時点で最新の履歴を読むが、渡された下書きを作り直さない。このため、検査の後に別の書き込みがあっても、古い検査の結果をそのまま書く。この設計では、要求の工程の完了を書く経路（自動の完了・待ちからの再開・`finish`）はすべて `guarded_write` の `build` で書く。照合するのは、要求の工程の回（`stage_epoch`）と文脈の `issues` の 2 つである。回が同じでも、別の工程の行のイベント（設計承認ゲートで外す回答）が `issues` を変えることがあるので、`issues` も比べる。違えば検査からやり直し、2 回続けて違えば書かない。`finish` は断り、自動の完了と待ちからの再開は工程を失敗にせず、何も書かずに駆動のループへ戻して最新の状態から次の手を決め直す（開き直されていれば、開き直した後の工程を流す）。

**移送が進んでいるとみなす条件**: 移送の記録があるだけでは、移送が進んでいるとはみなさない。今の移送は「退避した」（`stashed`）を記録してから SHA-256 を確かめ、違えばファイルをメインディレクトリへ戻す（`_return_stash`）。このときも `stashed` の記録は残る。`replayed_finish` は、`move_state`（下の「採る進捗と退避先の選び方」。`move-requirements` と同じ関数）の結果が次のどれかのときだけ、移送が進んでいるとみなす。

- 採った記録の最後の進捗が「終えた」（`done`）か、「書いた」（`written`）で下の巻き戻しに当たらない。旧版の完了の後に旧版が書いた番号の無い記録も、採った記録に入る。このため、旧版で移し終えた後に版を上げて同じ `finish` を打ち直しても、移したファイルをメインディレクトリから読み直さない
- 退避先が選ばれ（今の番号の名前の退避先か、条件を満たす旧い名前の退避先）、その退避先のファイル（か `.unlinking`）の SHA-256 が記録の SHA-256 と同じである。採った記録が無くても（旧版が元の名前を外した後、「退避した」を記録する前に中断した場合）、この 2 つを満たせば進んでいるとみなす
- 最後の進捗が「書いた」で、退避ファイルが無く、記録の移送先に記録した内容があり、メインディレクトリの元の名前のファイルが追跡済みのコミット済みの旧版（`MoveTarget.committed` のそのパスの内容）と同じである。正常な移送では、`_restore_main` が空いた元の名前に追跡済みの旧版を戻し、その後に「終えた」を記録する。この間に中断すると、元の名前にはファイルがあるが、それは移した本文ではない。移送の仕上げ（「終えた」の記録）を再開できる状態なので、メインディレクトリの旧版を読まず、記録の SHA-256 を使う。元が未追跡（`committed` が None）なら `_restore_main` はファイルを作らないので、この場合には当たらない

**退避先の存在と内容を分ける**: 今の移送は、SHA-256 を確かめる前にファイルを退避する（`_stash_original` の後に `_stash_verified`）。このため、今の番号の名前の退避先に、要求の工程の完了の後に編集した別の内容が残ることがある。退避先があるだけで進んでいるとみなすと、`replayed_finish` は本文に合わない SHA-256 のまま成功を返し、次の移送が SHA-256 の違いで止まる。この設計では、退避先の内容の SHA-256 が記録と違えば、`replayed_finish` は何も書かずに `precondition` で止まる。案内には退避先のパスを示し、`move-requirements` を打つと退避先の本文がメインディレクトリへ戻ること（既存の `_return_stash`）と、戻った後に同じ `finish` を打てば新しい SHA-256 を記録することを示す。`move_state` が退避先を選ぶ規則（下の 2）は変えない。内容を照合するのは `replayed_finish` の側である

最後の進捗が「退避した」か「書いた」で、退避ファイルが無く、メインディレクトリに同じパスのファイルがあり、上の 3 つ目の箇条（移送の仕上げを再開できる状態）に当たらないときは、巻き戻した移送として扱い、SHA-256 を比べる。違えば新しい SHA-256 を記録し、続く `move-requirements` が新しい SHA-256 の記録として移し直す（移送の記録はパスと SHA-256 の組で引くので、古い記録に縛られない）。「書いた」の後でも巻き戻しは起きる。今の `move_one` は、「書いた」の後に移送先が替わったか書いた内容が無くなっていると、退避ファイルから書き直し、失敗すると `_return_stash` で本文をメインディレクトリへ戻す。このとき最後の進捗は「書いた」のまま残る（既存の `_written_resume` が、退避ファイルが無く元の名前に記録した内容があれば最初から移し直すのと同じ判定）。

**退避先のファイルを完了に結び付ける**: これまで、退避先のファイルの名前は、ステートマシンの ID とパスだけで決まっていた（`STASH_PREFIX`＋`run_mark(machine_id)`＋ファイル名）。`_continue_move` は、有効な進捗のイベントが無くても、残った退避ファイルを使う。このため、前回の移送が退避した直後に中断し、同じパスで要求の工程を完了し直すと、新しい移送が古い退避ファイルを今回の内容として使う。この設計では、退避先の名前に完了の番号を入れる（`STASH_PREFIX`＋`run_mark(machine_id)`＋`-c<完了の番号>-`＋ファイル名。`.unlinking` はその後ろに付くので同じく結び付く）。今回の移送は今回の番号の名前だけを使い、古い番号の退避ファイルは消さずに残して、そのパスを警告に載せる。古い退避ファイルは、前回の内容を保全するものとして利用者が確かめてから消す。

**更新の時点で動いている旧版の移送**: 更新の前から動いている旧版のプロセスは、新しい排他（`store.approval_lock`）を取らず、新しい完了の後にも番号の無い移送の記録を書きうる。書いた時刻だけでは、その記録を今回の回の記録と見分けられない。この設計では、更新の後の版が書く完了のイベント（`finished`・`manual_finished`・引き継ぎのイベント）の payload に `move_binding: true` を載せる。`move_binding` を持つ完了が有効な間は、番号の無い記録を読まない。番号の無い記録を読むのは、有効な完了が更新より前の版のもの（`move_binding` が無い）のときだけである。旧版の移送がファイルを前回の作業場所へ動かしていたときは、今回の移送は元のファイルが無いとして `precondition` で止まり、読まなかった番号の無い記録の移送先を示す。利用者は、そのファイルをメインディレクトリへ戻してから `move-requirements` を打ち直す。旧版の移送も、パスごとの同じファイルの排他（`lock_path`）を取るので、同じパスを同時に動かすことは無い。

**旧版の記録から続ける**: 有効な完了が `move_binding` を持たないときは、旧版が残した状態からも続ける（設計書の「更新より前の移送の記録」「更新より前の版で引き継いだスプリント」）。

- 旧版の引き継ぎ: `effective_completion` は、完了のイベントも要求仕様書を引き継いだ引き継ぎのイベントも無く、`created`（作成の時点の定義の改訂のスナップショットの文脈）に `requirements_docs` があり、要求の工程の行に作成と同じ書き込みの `disabled` があり、その後に `reopened` も `enabled` も無ければ、その `disabled` を返す。旧版の作成の処理は `requirements_docs` をスナップショットに保存し、イベントには載せないので、`created` を引数で受ける。移送の始めと、退避の前の排他の内側の読み直しには、同じ `created` を渡す。`disabled` は `move_binding` を持たないので、以後はマーカーの無い完了として扱う

**採る進捗と退避先の選び方**: `move_state` は、1 つのパスについて次の順に決め、`MoveState`（採った最後の進捗、そのときの移送先、その記録が完了の番号を持っていたか、使う退避先: 今の名前・旧い名前・無し）を返す。`move_one`（パスごとのファイルの排他 `lock_path` の内側）と `replayed_finish` が同じ関数を呼ぶので、2 つの入口で採る記録と退避先が食い違わない。

1. 採る記録は `_last_step` で選ぶ。今の完了の番号を持つ記録と、完了が `move_binding` を持たないときに限り完了より後の番号の無い記録である
2. 今の番号の名前の退避先にファイル（か `.unlinking`）があれば、それを使う
3. 無ければ、旧い名前（`STASH_PREFIX`＋`run_mark(machine_id)`＋`-`＋ファイル名）の退避先を、次をすべて満たすときだけ使う
   - 有効な完了が `move_binding` を持たない
   - 採った最後の記録が無いか、番号の無い記録で、その進捗が「退避した」か「書いた」である。採った最後の記録が完了の番号を持つ（更新の後の版が書いた）ときは、旧い名前の退避先を使わない
   - 旧い名前の退避先のファイル（か `.unlinking`）の SHA-256 が、有効な完了の記録のそのパスの SHA-256 と同じである
   - メインディレクトリの元の名前にファイルが無いか、退避先のファイルと同じ inode である（元の名前を外す途中）
4. どれにも当たらなければ、退避先は無しとする。旧い名前の退避先が残っていれば（SHA-256 が違う旧版の別の回の退避物など）、触らずに残して警告にパスを載せる。メインディレクトリの元の名前に今回の SHA-256 と同じファイルがあれば、そのファイルから今と同じ手順で移送を続ける。元の名前にファイルが無く、使える退避先も無いときだけ `MoveStopped`（`precondition`）で止まり、残した退避先のパスを示す

採った記録が無くても 3 で旧い名前の退避先を使うのは、旧版の `_stash_original` が、元の名前を `.unlinking` 経由で外してから「退避した」を記録するためである。外す途中で中断すると、記録が無いまま、元の名前が無く退避先に本文だけが残る。作成の時点から要求の工程が無効の旧版の引き継ぎでも、記録済みの SHA-256 と照合して同じなら、その本文は今回の内容である。

旧い名前の退避先を使うときは、`_continue_move` が今の番号の名前へ改名してから（同じ親ディレクトリの中の `rename`。退避先の中の `.unlinking` も一緒に移る）、完了の番号を載せた「退避した」を記録し、今と同じ手順で続ける。改名は退避先の名前だけを変え、メインディレクトリの元の名前には触れない。改名の後に中断しても、次の移送は今の番号の名前の退避先から続ける。

`end_of_stage` を新設して `run._finish_stage` の本体を移す理由: `run.py` は 1000 行で、待ちの扱いを足す行が無い。工程の終わりの検査とイベントの組み立てを移し、`run._finish_stage` は書くか失敗か待ちかの振り分けだけにする。`run.py` の行数は今より増やさない。

- `converted`
  - 事後条件: 返す `outputs` に `issues` と `merged` は無い。置き換えがあれば、置き換えの値は `Resolved` からイベントを組む側が載せる
- `end_of_stage`
  - 事後条件: 置き換えがあれば、`outputs_recorded` の payload を `{"outputs": {..., "issues": [...]}, "merged": {"<C>": [A, B]}}` にし、終了と同じ並びで返す。`merged` は文脈へ入れない（`stages.recorded_outputs` が `outputs` だけを重ねる）
  - 副作用: メインディレクトリのファイルを読む。余分な番号があれば GitHub を読む
- `move_one`
  - 事前条件: 呼ぶ側が `completion`（始めに覚えた完了の番号）を渡す
  - 副作用: ファイルの退避・移動。排他 `store.approval_lock` を退避の終わりまで持つ

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `end_of_stage` | 照会が止まった | `LookupStopped` | `checked_output` | `waiting` に入れて返す。`run` が待ちの記録を書き、工程は失敗にしない | `wait` と `next` が `transient` か `precondition`、残りの秒、`next` | 待ちの記録から照会だけをやり直せる |
| `end_of_stage` | 確定した誤り | `resolve` の `errors`・パスの欠け | `checked_output` の誤り | `failure` に `bad_report` を入れる（今と同じ） | 工程の失敗 | 今と同じく `retry` か `finish` |
| `end_of_stage` | C の 1 行目の編集が先に必要 | 作業の結果の出力に `merge_edits`（C の番号・変える前と後の 1 行目）がある（設計書の「一部の番号だけを外す回の流れ」） | `checked_output` の前に、未選別の `merged`（ステップが出した出力のすべて）の `merge_edits` を見る。`out.outputs` は見ない。`folding.stage_output` が工程で宣言したキーだけを `out.outputs` に残すので、`merge_edits` は `out` に届かないためである | 検査も照会もせずに、`failure` に `precondition` を入れる | 工程の失敗。理由に変更案 | conductor が利用者の権限を確かめて編集を頼み、`ndf progress finish <ID> 要求と受け入れ条件 --reason '<理由>' --from-work` を打つ。CLI が記録済みの作業の結果から `folding.stage_output` で出力を組み立てる（`merge_edits` は宣言の外なので入らない） |
| `finish_requirements`・`guarded_write` | 回か `issues` が変わった | 検査の後に開き直し・ほかの `finish`・設計承認ゲートで外す回答 | `stage_epoch` と文脈の `issues` の読み直し | `EpochMoved` を投げる。呼び出し元が検査からやり直す（2 回続けば、`finish` は断り、自動の完了と待ちからの再開は何も書かずに最新の状態から決め直す） | `finish` の 2 回目は `refused`、打ち直しを求める | 何も書かない。打ち直せる |
| `move_one` | 元のファイルが無い | 更新の前から動いていた旧版の移送が、前回の作業場所へ動かした | 退避の前の存在の確かめ | `MoveStopped`（`precondition`） | 読まなかった番号の無い記録の移送先と、ファイルを戻して打ち直す案内 | ファイルを戻せば今の回で打ち直せる |
| `finish_requirements` | 完了済みにパスの違う出力 | 開き直さずに対象を変えようとした | 記録の `requirements_docs` のパスの集まりとの比較 | `model.Refused` | `refused`、`ndf progress retry <ID> 要求と受け入れ条件 --reason '<理由>' --later reopen` の案内 | 何も書かない |
| `move_one` | 古い回の移送 | 移送が文脈を読んだ後に開き直しと完了し直しがあった | 排他の内側の完了の番号の読み直し | ファイルを動かさずに `MoveStopped`（`precondition`） | 古い回の移送であることと、`move-requirements` の打ち直し | 退避の前なので後始末は無い。今の回で打ち直せる |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `EPOCH_KINDS` | 定数 | `plugins/ndf/src/ndf/progress/requirements_stage.py` | 開始・`reopened`・`enabled`・完了（`finished`・`manual_finished`）・`outputs_recorded` の種類の名前。待ちの記録の種類は入れない |
| `MERGED` | 定数 | 同上 | `"merged"`（出力のイベントの payload のキー。文脈のキーではない） |
| 移送の記録の `completion` | payload のキー | `requirements_move` のイベント | 有効な完了のイベントの番号。更新より前の記録には無い |
| 完了のイベントの `move_binding` | payload のキー | `finished`・`manual_finished`・引き継ぎのイベント | 真。更新の後の版が書いた完了であることを表す |
| 退避先のファイルの名前 | 形 | `requirements_stage.py` | `STASH_PREFIX`＋`run_mark(machine_id)`＋`-c<完了の番号>-`＋ファイル名 |

`merged` のキーを文字列の番号にする理由: イベントの payload は JSON で保存するので、整数のキーは文字列に変わる。書く側で文字列にし、読む側で整数へ戻す 1 か所の関数を `requirements_stage.py` に置く。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 要求の工程の完了（自動の完了・待ちからの再開・`finish`）と、`retry` の開き直し・ほかの `finish`・設計承認ゲートの回答 | 要求の工程の行のイベントと文脈の `issues` | `guarded_write` の `build` の中で `stage_epoch` と文脈の `issues` を読み直す | 両方が同じなら書く。違えば検査からやり直す |
| 古い `move-requirements` と、開き直しの後の `move-requirements` | メインディレクトリの要求仕様書 | 退避の前に `store.approval_lock` を取り、内側で完了の番号を読み直す | 番号の違う移送はファイルを動かさない。今の回の移送は記録の進捗から続ける |

`store.approval_lock` を選ぶ理由: 開き直し（`finishing._append_reopen`）が既に同じ排他を取る。新しい排他を作ると、開き直しの側も取り直す必要があり、取る順序の取り違えでデッドロックしうる。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `converted` | 渡された `issues`・`merged` を外したこと | 結果 JSON の `warnings` | 外した値の中身は出さない（番号の一覧だけ） |
| `end_of_stage` | 置き換えた番号と `merged` | 進捗記録（`outputs_recorded`） | 本文の中身・書き手の login 以外の情報 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `stage_epoch` | `stages.reopened_at`、`model.fold` | `grep -n "def reopened_at" progress/stages.py` | 使えない。`reopened_at` は開き直しの番号だけを返し、完了や有効に戻すイベントを数えない |
| `end_of_stage` | `stages.outputs_draft` | `grep -n "def outputs_draft" progress/stages.py` | 使う。ただし `outputs_draft` は工程で宣言していないキーを落とし、要求の工程は `issues` を宣言していない。このため、`outputs_draft` が組んだイベントの payload に、組み立ての後で、検査で確定した `issues` を `outputs` へ、`merged`（と `split_notes`）を `outputs` の外へ足す（事後条件の形）。このイベントは終了のイベントと同じ書き込みで保存する。置き換えを別のイベントにはしない |
| `replayed_finish` | `finish_requirements` の「同じ値なら書かない」 | 読んで確かめた | 使えない。ファイルを読む前に移送の記録を見る必要がある |
| `effective_completion` | `reopening._since_reopened` | 読んで確かめた | 使えない。`enabled` を区切りに数えない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `stage_epoch` | 完了の後 → 完了の番号 | 待ちの記録の後でも変わらない。番号が同じ並びのまま開き直す → 変わる | — |
| `converted` | `outputs.issues`・`outputs.merged` を外し警告を出す | 置き換えの無い経路でも外す | 形の誤り → 今と同じ誤り |
| `end_of_stage` | C の 1 本 → 出力のイベント（payload が `{"outputs": {..., "issues": [C]}, "merged": {"<C>": [A, B]}}`）と終了のイベントの 2 つを、同じ書き込みの並びで返す。置き換えだけの 3 つ目のイベントは無い | A・B だけ → 照会せず今と同じイベント。C・B の出力に `merge_edits` がある → `lookup` を呼ばずに `precondition` の失敗。作業の結果を記録してから工程を終える経路（`run._finish_stage` が `folding.stage_output` で `out` と `merged` を作る）で、工程の出力に `merge_edits` を宣言していなくても、`lookup` を呼ばずに `precondition` で止まる | 初回の照会の停止 → `waiting` の `outputs` に照会の前に読んだパスと SHA-256。誤り → `bad_report` |
| `creation_finish` | C の 1 本 → 置き換えのイベント | 置き換えが無い → None | 照会の停止 → `LookupStopped` が上がる |
| `finish_requirements` | 未完了 → 終了と出力 | 回が変わる → `EpochMoved`。要求の工程の行のイベントは変わらず、設計の行の外す回答で `issues` だけが変わる → `EpochMoved` | 完了済みにパスの違う出力 → `Refused` |
| `guarded_write` | 回と `issues` が同じ → 下書きを返す | 要求の工程の行のイベントは変わらず、別の行の設計承認の回答で `issues` が変わる → `EpochMoved`（自動の完了と待ちからの再開の両方で、外された Issue を戻さない） | 回が変わる → `EpochMoved` |
| `replayed_finish` | 有効な完了の記録が「書いた」か「終えた」→ 空のイベント（成功）。2 本のうち 1 本だけを移した後、移していない 1 本を直して `finish` → 移した 1 本は読まずに記録の SHA-256 のまま、直した 1 本だけ新しい SHA-256 のイベント。続く `move-requirements` が直した 1 本を移す。旧版の完了の後に旧版が「終えた」を書き、版を上げてから同じ `finish` → メインディレクトリのファイルを読まずに空のイベント | 移送の記録が無く同じ SHA-256 → 空。「退避した」で今回の番号の退避ファイルがあり、内容が記録の SHA-256 と同じ → 空。追跡済みの要求仕様書を移し、`_restore_main` が元の名前に旧版を戻した直後で「終えた」の記録の前に中断した → メインディレクトリの旧版を読まずに空のイベント | 今回の番号の退避ファイルの内容が、完了の後に編集した別の内容 → 何も書かずに `precondition`、退避先のパスと `move-requirements` で戻す案内。「退避した」の後に SHA-256 の違いで巻き戻され、退避ファイルが無い → 新しい SHA-256 のイベントを返し、続く `move-requirements` が新しい内容を移す。「書いた」の後に別の移送先への書き直しが失敗して本文がメインディレクトリへ戻り、利用者がそのファイルを直した → メインディレクトリを読み、新しい SHA-256 のイベント。旧版が元の名前を `.unlinking` へ外した直後で進捗のイベントが無く、記録と同じ SHA-256 の旧い名前の退避先がある → メインディレクトリを読まずに空のイベント。移送の記録が無く違う SHA-256 → 新しい SHA-256 と前回の `issues`・`merged` |
| `effective_completion` | 開き直しの後の完了 | `enabled` の後の完了。完了が無く要求仕様書を引き継いだ引き継ぎのイベントだけ → 引き継ぎのイベント。要求の工程を無効にしない `--carry` の引き継ぎのイベント（`origin` だけ）→ 完了として扱わない。引き継ぎの後に `enabled` → None。旧版の `--carry --disable` の記録（完了も引き継ぎのイベントも無く、文脈に `requirements_docs`）→ 作成の書き込みの `disabled`。その後に `enabled` → None | 開き直しの後に完了が無い → None。文脈に `requirements_docs` が無い `disabled` → None |
| `move_one` | 同じ完了の番号 → 移す | `move_binding` の無い完了の後の番号の無い記録 → 続ける。前 → 読まない。`move_binding` のある完了の後の番号の無い記録 → 読まない | 排他の内側で番号が違う → `precondition` で止まりファイルは動かない。旧版の移送が元のファイルを動かした → `precondition` で移送先を示す |
| `_continue_move` | 今回の番号の退避ファイルから続ける | 旧い回の移送を退避の直後に中断し、同じパスで完了し直す → 旧い退避ファイルを残したまま、今回のメインディレクトリのファイルを移す。`move_binding` の無い完了の後、旧版の移送が退避した直後（`.unlinking` が残った場合も）→ 旧い名前の退避ファイルを今の番号の名前へ改名して移し終える。旧版の引き継ぎで、旧版の移送が元の名前を `.unlinking` へ外した直後（「退避した」の記録が無い）に版を上げる → 記録済みの SHA-256 と同じなら旧い名前の退避先から移し終える | 旧い名前の退避ファイルの SHA-256 が記録と違い、メインディレクトリに今回の SHA-256 のファイルがある → 退避ファイルを残して警告し、メインディレクトリのファイルを移す。旧い名前の退避ファイルの SHA-256 が記録と違い、メインディレクトリにもファイルが無い → 触らずに `precondition`。`move_binding` のある完了の後の旧い名前の退避ファイル → 使わずに残す。採った最後の記録が完了の番号を持つ（更新の後に書いた）とき → 旧い名前の退避先を使わない |
| `move_state` | 今の名前の退避先 → 今の名前 | 採った記録が無く、旧い名前の退避先の SHA-256 が記録と同じ → 旧い名前。`move_one` と `replayed_finish` に同じイベントと退避先を渡すと同じ結果 | 採った最後の記録が番号付き → 旧い名前を選ばない |

## 開き直しで戻す値と keep の比較

満たす決定: 決定 5、不変条件 I6

`keep` は、`ndf progress retry` の `--later keep` である。完了済みの設計と承認を残したまま、要求の工程だけを開き直す（設計書の「`--later keep` で開き直したとき」）。

分け方の理由: 戻す値を求める関数（`restored_issues`）と、イベントを組む関数（`restore_draft`）を分ける。`retry` の開き直しと `enable` は、どちらも同じ値を別のイベントに結び付けて書くので、値の求め方を 1 か所に置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `restored_issues` | `plugins/ndf/src/ndf/progress/reopening.py` | 新設 | `(v: View, created: Mapping[str, Any]) -> list[int]` | 起点の番号（引き継ぎの起点か作成の時点の `issues`）から、設計承認ゲートで外した番号を古い順に引いた値を返す |
| `restore_draft` | 同上 | 新設 | `(v: View, created: Mapping[str, Any], bound_seq: int, bound_kind: str) -> model.EventDraft` | 戻した値の `outputs_recorded` を、同じ書き込みの `reopened` か `enabled` の番号を payload に載せて組む |
| `replayed_enable` | 同上 | 新設 | `(v: View) -> bool` | 要求の工程の最後のイベントが、`enabled` と、それに結び付いた戻した値の `outputs_recorded` の組であり、その後に工程の開始が無いかを返す |
| `design_approval` | 同上 | 新設 | `(v: View) -> Optional[model.Event]` | 比べる承認を 1 か所で選ぶ。設計承認ゲートを持つ工程（`standard` の設計、`documentation` の設計の工程）の行の履歴に、既存の有効性の判定をそのまま当てて、今も有効な承認の回答のイベントを返す。判定は `approval_decide.counted_approval`（質問を待ちに戻した記録を境界にし、その後の最新の回答が承認で、その後に却下か変更要求の投稿を試みた記録が無いときだけ返す）と `approval_decide.latest_stands`（工程を閉じるだけの確認と、今の対象と違う PR を見た回答を除く）である。開き直しの記録だけを境界にしない。質問を出し直した後や、却下の投稿を試みた後は、開き直しがまだ記録されていなくても以前の回答を比較に使わないためである。要求の工程の完了の前後では選ばない。`keep` は設計の承認を残したまま要求の工程を開き直すので、`keep` を繰り返すと、残した承認が要求の工程の最後の完了より前に来るためである。`effective_completion` も使わない（開き直しより後の完了だけを返し、`keep` で開き直してから完了し直すまで基準を失う）。リリース承認など、ほかの承認ゲートの回答は選ばない。リリース承認まで済んだスプリントでも、設計を承認した時に利用者が見た要求仕様の版と比べるためである。人の回答も、MVV 判定が人の承認を省いた `service:mvv` の回答も、同じに選ぶ。その承認がどの要求仕様を対象にしたかは、`approved_target` が回答のイベントから読む。`StageEnd.approval`（検査の時点）、`complete_requirements` の排他を取った後の読み直し、`approved_target` は、どれもこの関数で選ぶ |
| `approved_target` | 同上 | 新設 | `(v: View) -> Target` | 設計の承認が対象とした要求の版を返す。`design_approval` が返す回答のイベントの payload の `requirements`（承認した `issues` と、要求仕様書のパスと SHA-256 の組）から、その後の設計承認ゲートで外した番号を除いた値と、前回の完了の記録の `merged` を返す。回答のイベントの直前の履歴からも、提示の記録（`<質問の ID>.target.json`）からも復元しない。提示の記録は同じ質問で `os.replace` により差し替わるので、回答が指した版を後から読めないことがある。また、`ndf progress restore` が戻すのは DB だけである。回答のイベントは DB へ追記だけで残るので、復旧した後の `--later keep` も同じ比較結果になる。回答のイベントへ版を載せる処理は、次の 3 つである。(1) 提示: 設計承認ゲートの資料（`write_material`）に、対象の Issue と、要求仕様書のパスと SHA-256 を載せる。承認者は、資料のパスのファイルを開き、その SHA-256 が資料と同じであることで、承認する版の本文を見ていると確かめられる。資料の隣の提示の記録にも、同じ版のパスと SHA-256 と `issues` を保存する。既存の `presented_stale` は、提示した対象のマージ先・HEAD に加えて、この版が今の文脈と違えば資料を書き直して出し直す。(2) 回答の確定: `answering._check_presented` は、提示の記録の版を今の文脈の `issues` と `requirements_docs` と比べ、違えば証跡を送る前に断る（質問の後に要求仕様書が更新されたので、出し直した資料で回答し直す）。照合は、回答の確かめから DB の確定までを包む既存の排他 `store.approval_lock` の中で行う。要求の版を更新する書き込み（`replayed_finish` のイベントと `complete_requirements`）も同じ排他の中で書くので、照合してから確定するまでの間に版は変わらない。通ったら、提示の記録の版を回答のイベントの payload の `requirements` に写して、回答と同じ追記で書く。(3) 自動の承認: `run_approval._pass_without_answer` が書く `service:mvv` の回答には提示の記録が無い。この回答には、書き込みの基にした記録 `v` の文脈の `issues` と `requirements_docs` を `requirements` として載せる。既存の `_write_after_answers` は、同じ排他の中で `v` の後にイベントが増えていないときだけ書くので、判定した版と書いた版は同じである。同じ版で `keep` を完了すれば、設計から後の工程は残る。回答のイベントに `requirements` が無い（この更新より前に確定した回答）ときは、承認した版を確かめられないので、`keep_reopen` は対象が違うとみなして開き直す。設計の承認が無いときは、有効な完了のイベントの時点の値（引き継ぎなら作成の時点の文脈）を返す |
| `keep_reopen` | 同上 | 新設 | `(v: View, done: Target) -> Optional[Reopen]` | `keep` で開き直した要求の工程の完了の対象が `approved_target` と違えば、後の工程を `--later reopen` と同じに開き直す `Reopen` を返す |
| `complete_requirements` | 同上 | 新設 | `(st: store.Store, machine_id: str, end: StageEnd, revoke: Revoke) -> CompletionResult` | 要求の工程の完了に共通の比較と確定。`store.approval_lock_after_answer` で排他を取る（既存の `approval_lock` は、ほかの承認の操作が持っていると即座に `Refused` を投げるので、回答と重なっても止まらないよう、上限付きで取り直す既存の関数を使う）。取った直後に、要求の工程の回（`stage_epoch`）・文脈の `issues`・`design_approval` が返す回答のイベントの番号を読み直し、検査に使った値（`end.epoch`・`end.issues`・`end.approval`）と照合する。どれか 1 つでも違えば、GitHub へ何も送らずに `EpochMoved` を投げる。回と `issues` が同じまま設計の承認だけが更新された場合も、承認の番号が変わるので検査からやり直す。同じときだけ、読み直した記録で `keep_reopen` を比べ、開き直しが必要なら同じ排他の内側で承認の取り消しを送り、`guarded_write` の下書きに開き直しの下書きを足して 1 回で書く。取り消しを送れなければ何も書かずに `RevokeStopped` を返す |
| `revoker` | 同上 | 移設 | `(get_hub: Callable[[], GitHub], not_done: str) -> Revoke` | `gate/finishing.py` から移す。送れなければ `RevokeStopped` を投げる |
| `work_stopped` | 同上 | 変更 | 変えない | `run.launching` の代わりに `store.launching` を呼ぶ（`run` への依存を外す） |
| `plan_reopen` | 同上 | 変更 | 変えない | 開き直す工程に要求の工程が入るとき、`restore_draft` を同じ下書きに足す |
| `committed_reopen` | 同上 | 変更 | 変えない | 開き直しの後に別の記録があるかで、再送かどうかを見分ける。戻した値のイベントのうち、payload の `bound_seq` がその開き直しを指すものは、この「その後の記録」に数えない |

`Target` は `issues: frozenset[int]`、`paths: frozenset[str]`、`digests: frozenset[tuple[str, str]]`（パスと SHA-256 の組）、`merged: frozenset[tuple[int, frozenset[int]]]` を持つ。`CompletionResult` は `seqs: list[int]`（書いたイベントの番号。書かなければ空）と `stopped: Optional[RevokeStopped]` を持つ。`RevokeStopped` は `model.Refused` の派生の例外で、`kind`（`transient`・`precondition`）・`detail`・`targets`（送れなかった PR の番号）・`retry_after`・`revocations`（送る対象のすべて）・`revoked`（この呼び出しで、「承認の取り消しで止まったときの再開」の表のとおり取り消し済みと確かめた取り消しの識別子。PR の番号・承認の対象・`approvals` の組）を持つ。`model.Refused` の派生にするので、今の 5 か所の呼び出し元（開き直し・回答・承認の待ちの書き直し）は、これまでどおり断りとして扱える。

**完了の経路をすべて `complete_requirements` に通す**: `keep_reopen` を `_cmd_finish` だけに置くと、自動の完了（`run._finish_stage`）と、待ちからの再開（`run.advance`・`run.work`）には当たらない。すると、`finish` では承認を取り直す対象の変更を、`next` と `work` では以前の承認のまま進められる。この設計では、要求の工程の完了を書く経路（`run._finish_stage`・待ちからの再開・`finishing._cmd_finish`）は、`end_of_stage` の結果を `complete_requirements` に渡して書く。`complete_requirements` は `reopening.py` にあり、`run.py` と `gate/finishing.py` のどちらからも上から下へ読む（モジュールマップの依存の向き）。

**内容の違いも比べる**: これまでの設計の案では、同じ番号・同じパス・同じ `merged` なら、受け入れ条件を書き換えても以前の承認を残すとしていた。この設計では、設計の承認が対象とした要求仕様書の内容の識別子（承認の回答のイベントに載せた SHA-256）も比べる。内容が違えば、人が新しい内容を見ていないので、後の工程と承認を開き直す。

**取り消しの失敗の区分を残す**: これまでの `finishing.revoker` は、`GitHubError` を `model.Refused` に包むので、通信の失敗と権限の不足の区別と、GitHub が示した待ちの秒が失われていた。この設計では、`revoker` が `GitHubError.passing` で区分を決め（真なら `transient`、偽なら `precondition`。`TrailError`・`GitError` は `precondition`）、`retry_after` と送る対象を `RevokeStopped` に載せる。`complete_requirements` は、これを待ちの記録（`step` が `revoke`）にして返す。

`restore_draft` が `bound_seq` を受ける理由: イベントの番号は追記の時点で決まる。`store.append_events` は、読んだ最後の番号の続きから番号を振るので、組む側が「最後の番号＋並びの位置」で同じ書き込みの `reopened` か `enabled` の番号を求められる。

- `restored_issues`
  - 事後条件: 外した番号がまとめ用の番号なら、その回の記録の `merged` で元の番号へ広げてから引く
- `keep_reopen`
  - 副作用: 無い（承認の取り消しは `complete_requirements` が DB に書く前に送る）
- `complete_requirements`
  - 副作用: 開き直しが必要なときだけ GitHub へ承認の取り消しを送る。排他 `store.approval_lock` を、照合の読み直しから書き終えるまで持つ
  - 事前条件（取り消しを送る前）: 排他を取った後に読み直した回・`issues`・承認の回答のイベントの番号が、検査に使った値（`end.epoch`・`end.issues`・`end.approval`）と同じである。設計承認ゲートの回答（`answering` の回答の確定）と `retry` の開き直しも同じ `store.approval_lock` を取るので、排他を持つ間は対象が変わらない。検査の後、排他を取る前に対象が変われば、この照合で `EpochMoved` になり、GitHub の取り消しもキューからの取り外しも送らない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `complete_requirements` | 承認の排他を取れない | 設計承認ゲートの回答などが排他を持ち続け、`approval_lock_after_answer` の待ちの上限を越えた | `approval_lock_after_answer` の `Refused` | 照会が通っていても何も書かず、GitHub へも送らない。呼び出し元は、照会の一時的な失敗と同じく、出力を待ちの記録（`transient`）に残して止まる | 停止理由 `transient`、残りの秒、結果の `next` に `ndf progress wait <ID>` | 再開は検査からやり直し、同じ `complete_requirements` を通る。`work` は待ちの記録を書いて駆動のループを抜けるので、進行役は `wait` で停止を受け取る |
| `complete_requirements` | GitHub へ送れない | 通信の失敗・5xx・利用上限（`transient`）、権限の不足・証跡の誤り（`precondition`） | `revoke` が投げる `RevokeStopped` | 何も書かずに `RevokeStopped` を返し、呼び出し元が出力・取り消しの対象・区分・`retry_after` を待ちの記録（`step` が `revoke`）に残す | 停止理由（`transient` は残りの秒も）と `next` | 打ち直した `next` か `finish` は照会を含む検査をやり直し、求め直した対象のうち `revoked` に無い PR だけに取り消しを送ってから完了を書く。一部の PR へ送った後に止まっても、同じ PR・同じ承認の取り消し済みの PR を飛ばし、残りを送り終えてから確定する |
| `restored_issues` | 起点が無い | 記録の欠け | 作成の時点の文脈に `issues` が無い | `internal.InternalError` | 停止理由 `internal` | 記録を直すまで再実行できない |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `keep_reopen` | `issues`・パス・SHA-256・`merged` がすべて同じ | None（完了し、後の工程と承認を残す） |
| `keep_reopen` | どれか 1 つが違う（同じパスで受け入れ条件だけを書き換えた場合も、SHA-256 が違う） | 要求の工程の次の工程から、進みのある工程を開き直す `Reopen` |
| `keep_reopen` | 開き直しが `keep` でない | 呼ばない（`reopen` は既に後の工程を開き直している） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `restored_issues` | `answering._kept`・`_dropped` | `grep -n "def _kept\|def _dropped" progress/gate/answering.py` | 使えない。今の文脈から外すだけで、起点から求め直さない。外した番号は `_dropped` が書いたイベントから読む |
| `keep_reopen` | `plan_reopen` | 読んで確かめた | 使う。次の工程を `later=REOPEN` で渡す |
| `complete_requirements` | `finishing._append_reopen`・`reopening.revoke_approvals` | 読んで確かめた | `revoke_approvals` を使う。`_append_reopen` は `retry` の引数を読むので使えない |
| `approved_target` | `stages.recorded_outputs` | 読んで確かめた | 使えない。`merged` は `outputs` の外にある |
| `replayed_enable` | `committed_reopen` | 読んで確かめた | 使えない。`reopened` しか見ない |
| `restore_draft` | `stages.outputs_draft` | 読んで確かめた | 使えない。工程の定義の `outputs` に無い `issues` を捨てる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `restored_issues` | A・B → C → 開き直し → A・B | A・B・D → C・D → D を外す → A・B。`--carry` の起点 A・B | 起点が無い → `InternalError` |
| `restore_draft` | `bound_seq` が同じ書き込みの `reopened` | `enabled` に結び付く | — |
| `replayed_enable` | 組の後に開始が無い → 真 | 組の後に開始がある → 偽 | — |
| `approved_target` | 版 X の資料を提示した後、回答の記録の前に同じパスの `finish` の打ち直しで Y が記録される → 資料は出し直され、X への回答は使われない。Y の資料への回答なら Y を返す。版 X の資料を提示した後に `finish` の打ち直しで Y が記録され、質問を出し直さずに X の資料への回答を送る → `_check_presented` が版の違いで断り、証跡を送らず、回答を書かない。`service:mvv` が版 X で設計の承認を書いた後、`keep` を X のまま完了 → X を返し、開き直さない。`ndf progress restore` で DB を戻し、提示の記録のファイルが無い → 回答のイベントから同じ版を返す。C・D の後に D を外す → C | 外した番号が無い。設計の承認の後に同じパスの `finish` の打ち直しで SHA-256 が更新された → 承認の回答に載せた SHA-256 を返す（後の `keep` が開き直す）。設計の承認の前に同じパスの `finish` の打ち直しで SHA-256 が X から Y に更新され、Y で承認された → `keep` で開き直した後も Y を返し、X に戻した要求仕様書で完了すると開き直す。`--carry --disable` で作り、X の提示の後に `finish` が Y を記録し、出し直した Y の資料で承認された → Y を返す | 回答のイベントに `requirements` が無い（更新より前の回答）→ 開き直す |
| `design_approval` | `keep` で開き直した後、完了し直す前 → 残っている設計承認の回答を返す。要求の完了 → 設計の承認 → `keep` を同じ内容で完了 → 2 回目の `keep` → 1 回目の承認を返す（2 回目の基準の完了より前でも除外しない） | リリース承認まで済んだスプリント → リリース承認でなく設計承認の回答。開き直しで取り消された設計承認は返さない。承認の後に質問を待ちに戻した記録か、却下の投稿を試みた記録があり、開き直しはまだ無い → 返さない | 設計承認が無い → None |
| `keep_reopen` | C → A・B → 開き直す | C→A・B・E→D と C→A・D・E→B → 開き直す。同じ番号・同じパスで受け入れ条件だけを書き換える（SHA-256 が違う）→ 開き直す | 番号・パス・SHA-256・`merged` がすべて同じ → None |
| `complete_requirements` | `keep` の後の対象の変更で、自動の完了（`run._finish_stage`）・待ちからの再開（`wait` が返した `next`）・`finish` のどれでも後の工程が開き直され、以前の承認が使われない | 開き直しが必要でない → 取り消しを送らずに完了だけを書く。検査の後、排他を取る前に、`issues` を変えずに設計の承認の回答が書き直される → GitHub の取り消しもキューからの取り外しも呼ばずに `EpochMoved`。回答が排他を持ち続けて取り直しの上限を越える → 何も書かず GitHub も呼ばず、待ちの記録を残して停止 | 2 件の PR の 1 件目の取り消しとキューからの取り外しを確かめた後、2 件目で `transient` で止まる → 待ちの記録に区分・`retry_after`・2 件の対象と、`revoked` に 1 件目が残る。再開した `next` は検査をやり直し、1 件目へ送らず（1 件目のコメント一覧を読まない）、2 件目を送り終えてから完了を書く。2 件目で `write_revocations` が例外を投げる → 1 件目の結果が `RevocationsStopped.outcomes` から `revoked` に入る。2 件目の応答が分からないまま止まる → 2 件目は `revoked` に入らず、再開で送り直す。403 → `precondition` |
| 取り消しの待ちからの再開 | C→A・B と E→D を確かめた後に取り消しで止まり、同じプロセスで待ちの記録から `next` の入口（`run.main`）を呼ぶと、照会を含む検査をやり直し、C・E と同じ `merged` で完了を書く（プロセスの起こし直しは、待ちの記録が DB にあることだけで表し、テストは同じプロセスで入口を呼ぶ） | 待つ間に要求仕様書の SHA-256 が変わった → `bad_report`。`finish` に違うパスを渡す → 前の `revoked` のうち同じ PR・同じ承認の記録の PR へは送らない。`precondition` で止まっている間に、write の無い人が C の 1 行目を書き換えた → 再開の検査で断る。1 件目の PR が `merged` で 2 件目の取り消しで止まり、再開の照会が `transient` で止まり（`step` が `lookup` になる）、次の再開で完了する → 完了の警告に 1 件目の PR とマージのコミットが載る（`revoke → lookup → 完了`）。同じ PR の取り消しが承認 X で成功し、開き直しの後の再開で取り消す承認が Y に変わって失敗した → 次の再開は Y の取り消しを送り直す（X の取り消し済みの記録で飛ばさない） | 回か文脈の `issues` が変わった → 古い結果を書かずに検査からやり直す |
| `revoker` | 送れたら何も投げない。`write_revocations` の PR ごとの結果が `removed`・`not_queued`・`superseded`・外す必要なしの PR だけが `revoked` に入る | `dequeue` が `failed`（原因 `transient`、`retry_after` 30 秒）を返す（例外は投げない）→ その PR は `revoked` に入らず `RevokeStopped`（`transient`、`retry_after` 30）で、待ちの記録の時刻が 30 秒以上後。原因 `permission` → `RevokeStopped`（`precondition`）で、再開までに試行しない。`entry_changed` → `transient`。`merged` → 取り消し済みで警告に PR とマージのコミット。`merged` の後に別の PR で止まる → 待ちの記録の `merged_prs` に残り、再開の完了の結果の警告に載る。`retry` の開き直しで `merged` → その結果の警告に載る。未確定の取り消しで承認も失効の行も無い（`absent`）PR → 取り消し済み。確定済みの承認のコメントが削除・編集され、失効の行も無い（`gone`）PR → キューの結果が問題なければ取り消し済み。原因 `other` → 案内に権限の語が無く、失敗した操作（照会か取り外し）と理由が載る。照会の応答で `isInMergeQueue` が欠けた → 操作が照会、理由に欠けた項目の名前。確定済みの承認のコメントが削除され（`gone`）、残すべき承認も無い PR → キューから外す（`dequeue` を呼ぶ）。別のアカウントの承認が残る PR → `dequeue` が `removed` でも `revoked` に入らず `precondition`。2 件目で例外が出て `RevocationsStopped.outcomes` から回収した 1 件目に別のアカウントの承認が残る → 1 件目も `revoked` に入らない | 5xx → `RevokeStopped`（`transient`、`retry_after`）。権限の不足 → `RevokeStopped`（`precondition`）。既存の呼び出し元は `model.Refused` として受ける |
| `committed_reopen` | 戻した値があっても再送と見分ける | 戻した値の後に別のイベント → 空 | — |

## 所属の照合

満たす決定: 決定 3、設計書の「処理の流れ」の所属の照合

分け方の理由: 照合を入口ごとに書かず、DB を開く共通の入口（`command.with_store`）で、照合を後から 1 回だけ行う関数を用意する。照合そのものは、所属を確かめる必要がある処理に入るまで行わない（設計書の「GitHub を読む回数の上限」の Git の起動の表）。`next`・`work`・`finish`・`check`・`move-requirements` は、どれも `with_store` を通る（`run.main`・`finishing.main`・`gate/entry.py` の `move_parser` の経路）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ensure_same_repo` | `plugins/ndf/src/ndf/progress/repo_guard.py` | 新設 | `(st: store.Store, machine_id: str, cwd: Path) -> Affiliation` | ステートマシンの記録の `repo` と、作業場所のリポジトリの識別が違えば断る。記録の `repo` が空でも断る（既存の `command.read_own_current` と同じ）。同じなら、照合に使ったリモートの URL を返す |
| `same_repo` | 同上 | 新設 | `(recorded: str, repo: str) -> bool` | 記録の `repo` が空でなく、`repo` と同じときだけ真を返す。`ensure_same_repo` と `command._check_carry` が使う |
| `repo_id` | 同上 | 移設 | 変えない | `command.py` から移す |
| `machine_repo` | 同上 | 移設 | 変えない | `recover.py` から移す |
| `with_store` | `plugins/ndf/src/ndf/progress/command.py` | 変更 | 変えない | `a.action` が `GUARDED` にあれば、`handler` を呼ぶ前に `repo_guard.lazy_affiliation` を `a.affiliation` に置く。照合はまだ行わない。`show`・`wait` も `GUARDED` に入るので（`run.main` から `with_store` を通る）、`_cmd_show`・`_cmd_wait` は `a.affiliation` を `guard_new_data` に渡す |
| `lazy_affiliation` | `plugins/ndf/src/ndf/progress/repo_guard.py` | 新設 | `(st: store.Store, machine_id: str, cwd: Path) -> Callable[[], Affiliation]` | 最初に呼ばれたときだけ `ensure_same_repo` を呼び、結果をプロセスの中で保存して返す関数を作る。呼ぶのは、`end_of_stage`（要求の工程のときだけ）・待ちの記録から結果を返す前（`waiting_result` を組む前。再開の時刻の前も後も。`next`・`work`・`wait`・`finish`・`check` のどれでも）・待ちからの再開（`claimed_resume` の前）・要求の工程への `_cmd_finish`・`_cmd_check`・`move_requirements` で、どれもファイルか本文か待ちの記録の中身を読む前に呼ぶ。`guard_new_data` からは、返すデータに新設の項目があるときだけ呼ぶ。照会先の `github_lookup` は、返った `remote_url` から作る |
| `guard_new_data` | 同上 | 新設 | `(affiliation: Callable[[], Affiliation], payloads: Iterable[Mapping[str, Any]]) -> None` | `show`（`run._cmd_show`）と `wait`（`run._cmd_wait`）が返す前に呼ぶ。返すイベントか結果に、この設計で足すデータ（要求の工程の待ちの記録、出力のイベントの `merged`・`split_notes`）があるときだけ `affiliation()` を呼び、違えば所属を伏せて `Refused` を投げる。無ければ照合しない（Git を起動しない） |

`Affiliation` は `remote_url: Optional[str]`（照合に使った、userinfo を外したリモートの URL。リモートの無いリポジトリでは None）を持つ。結果 JSON・警告・ログには載せない。

- `ensure_same_repo`
  - 事後条件: 本文もファイルも読む前に呼ばれる
  - 事後条件: 断る文には、どちらのリポジトリの識別も、リモートの URL も載せない。既存の `command.read_own_current` と同じ文（`ステートマシン <ID> はこのリポジトリのものでない`）にする。共有の DB を使う別のリポジトリの利用者に、非公開のリポジトリの名前や、リモートの URL に含まれうる認証情報（userinfo だけでなく、クエリやフラグメントに入れたトークン）を返さないためである。`repo_id` が外すのは URL の userinfo だけなので、識別そのものを出さないことで守る
  - 副作用: git を 1〜2 回打つ（リモートの名前と URL）。`lazy_affiliation` から呼ぶので、1 つのプロセスで 1 回だけである。要求の工程に関わらない `next`・`work` と、ほかの工程への `finish`・`check` では呼ばれない。まとめる経路では、照会先をこの URL から求めるので、照会のために Git を起動し直さない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `ensure_same_repo` | リポジトリが違う | 共有の DB で別のリポジトリのスプリントを指した | 識別の比較 | `model.Refused`（所属を伏せた文） | `refused`、`ステートマシン <ID> はこのリポジトリのものでない`。どちらのリポジトリも示さない | 何も書かない。正しい作業場所で打ち直せる |
| `ensure_same_repo` | 記録に `repo` が無い | 空の文字列の記録（今の保存の形では `repo` は必須で、新しく作る記録には当たらない） | `same_repo` が偽 | `model.Refused`（上の行と同じ、所属を伏せた文） | 上の行と同じ | 何も書かない |
| `ensure_same_repo` | 識別を求められない | git の外 | `places.PlaceError` | そのまま上げる（今の `repo_id` と同じ） | `precondition` | 作業場所を直して打ち直せる |

**所属が空の記録を断る理由**: 記録の `repo` が空のステートマシンには、所属を示す記録が無い。ID の短いキー（`<階層>:<リポジトリの短いキー>:<名前>` の、作成の時点の識別の SHA-256 の先頭 12 桁。`model.machine_id`）は、同じキーを持つ別のリポジトリを作れないことを保証しない。親のステートマシンの `repo` も、`--parent` が親子のリポジトリを照合せずに保存するので、子の所属の証明にならない。一方で、`repo` は 11.0.0 から保存の形で必須で、`command.repo_id` は空の文字列を返さないので、空の記録は DB を直接書き換えない限りできない。既存の `command.read_own_current` も空の記録を断っている。実例の無い状態のために、所属を後から確定するコマンドと、確定するまでの停止・承認・退避物の扱いを足すと、どれも人の承認と復旧の経路の設計が必要になる。このため、空の記録は、所属が違う記録と同じく所属を伏せた文で断る。

**`--carry` の所属の照合**: これまでの `command._check_carry` は、写し元の記録の `repo` と作成先の識別を文字列で比べ、所属が空の写し元を断っていた。この設計では、`_check_carry` も `same_repo` で比べ、真のときだけ通す。所属が空の写し元を断るのは今と同じである。

断る文には、どちらのリポジトリの識別も載せない。これまでの文（`--carry のステートマシンのリポジトリ <写し元> が作る先 <作成先> と違う`）は、両方の識別を載せていた。`repo_id` が外すのは URL の userinfo だけなので、クエリやフラグメントに入れたトークンがコマンドの結果に出ていた。この設計では、`ensure_same_repo` と同じく所属を伏せた文（`--carry のステートマシンはこのリポジトリのものでない`）にする。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `GUARDED` | 定数 | `plugins/ndf/src/ndf/progress/repo_guard.py` | `{"next", "work", "finish", "check", "move-requirements", "show", "wait"}`。`show`・`wait` は、返すデータに新設の項目があるときだけ `guard_new_data` が照合する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `ensure_same_repo` | 同じリポジトリ → 通り、照合に使った URL を返す | リモートの無いリポジトリ → 通り、`remote_url` が None | 違うリポジトリ → `Refused`。記録に `repo` が無い → ID の短いキーが作業場所のキーと同じでも、親の記録の `repo` が作業場所と同じでも `Refused`（`finish` で進捗も SHA-256 も書かず、照会もしない）。5 つの入口のどれでも、要求の工程の出力のファイルと本文を読む前（`move-requirements` ではファイルを動かす前）に断る。記録の `repo` と作業場所のリモートの URL に、userinfo（`https://user:tok@…`）・クエリ（`?token=…`）・フラグメント（`#…`）を入れても、断る文・結果 JSON・警告・ログのどこにも、どちらの識別も URL の一部も出ない（既存の `test_a_machine_of_another_repo_is_refused_before_reading_it` と同じ確かめ方） |
| `lazy_affiliation` | 要求の工程の終わりで 1 回だけ照合する（Git の起動を数える） | 同じプロセスで 2 回呼んでも Git は 1〜2 回だけ。設計の工程の `next`・`work` と、設計の工程への `finish` では Git を起動しない（`Git` を差し替えて数える） | 違うリポジトリ → 要求の工程の出力のファイルと本文を読む前に `Refused` |
| `guard_new_data` | 同じリポジトリで待ちの記録のあるスプリントの `show` → 記録を返す | 待ちの記録も `merged`・`split_notes` も無いスプリントの `show`・`wait` → Git を起動しない | 違うリポジトリから、マージ済みの PR を持つ待ちの記録のあるスプリントを `show`・`wait` → PR の番号もマージのコミットも返さずに `Refused` |
| `same_repo` | 記録の `repo` が同じ → 真 | 記録が空で、`repo` も空 → 偽 | 記録の `repo` が違う → 偽。記録が空 → 偽 |
| `command._check_carry` | 記録の `repo` が同じ写し元 → 引き継げる | 所属が空の写し元（ID のキーが一致していても）→ 断る | 記録の `repo` が違う写し元 → 断る。記録の `repo` と作成先のリモートの URL に、userinfo・クエリ（`?token=…`）・フラグメント（`#…`）を入れても、断る文・結果 JSON のどこにも、どちらの識別も URL の一部も出ない |

## 入口の呼び出し

満たす決定: 決定 2・3・5、受け入れ条件 6・8・10

分け方の理由: 行数の上限に近い `run.py`・`command.py` には、ほかのモジュールの関数を呼ぶ行だけを置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_finish_stage` | `plugins/ndf/src/ndf/progress/run.py` | 変更 | `(d: Drive, v: View, s: stages.StageDef) -> Optional[dict[str, Any]]` | `requirements_stage.end_of_stage` を呼び、`reopening.complete_requirements` で完了を書くか、失敗を書くか、待ちの記録（止まった入口 `work`）を書く。待ちを書いたときは `waiting_result` の停止結果を返し、ほかは None を返す |
| `_resume` | 同上 | 変更 | 変えない | `_finish_stage` が停止結果を返したら、それをそのまま返す（これまでは `_finish_stage` の後にいつも None を返していた） |
| `_drive` | 同上 | 変更 | 変えない | `_resume` が返した停止結果で駆動のループを抜ける |
| `advance` | 同上 | 変更 | 変えない | 作業のプロセスを起こす前に `current_wait` を読む（行が開始前・失敗済みでも、今の回の待ちの記録があれば工程を始めない）。記録があれば所属を照合し、時刻の前なら `waiting_result`（結果の `next` は `ndf progress wait <ID>`）を返し、後なら `claimed_resume` を取ってから照会だけをやり直す |
| `work` | 同上 | 変更 | 変えない | 排他を取った後、駆動のループに入る前に `current_wait` を読み、`advance` と同じく時刻と回数で判定する。時刻の前なら照会せずに `waiting_result` を返し、後なら照会だけをやり直す（`claimed_resume` は `held` を真で呼ぶ） |
| `wait` | 同上 | 変更 | 変えない | `run.wait` に照会・完了の書き込み・承認の取り消しを足さない（公開の入口 `gate/entry.py` の `_progress` が前に行う既存の処理は変えない）。作業のプロセスか再開の照会が排他（`run_lock`）を持つ間は、今と同じく `is_live` で待つ。外れた後、今の回の待ちの記録があれば所属を照合する。`precondition` なら `waiting_result`（`next` は無い）を返す。`transient` なら `wait_until_due` で待つ。`wait_until_due` が `precondition` を返したら、同じく `next` の無い `waiting_result` を返す。`closed`（有効な待ちが無くなった）なら、最新の状態を読み直し、これまでの `wait` の結果の判定（`run_view.peek_phase` のフェーズの境の待ちを含む、`run.wait` の末尾の判定）へ戻る。`run.report` だけに戻すと、別の呼び出しが要求を完了して後のフェーズがほかのレーンを待つときの結果を返せないためである。`deadline` なら `wait_timeout` でなく、最後に読み直した記録の `waiting_result`（`transient`、残りの秒、`next` に `ndf progress wait <ID>`）を返す。別の呼び出しが待ちを書き直しても、`wait_until_due` が新しい記録で待ち続けるので、`run.report` へは戻らない。`wait_timeout` はレーンの稼働確認（`lane/liveness.py`）が作業のプロセスの稼働と読むので、照会の待ちには使わない。`due` なら、`next` を返す前に `is_live` を確かめる。照会中はイベントが増えないので、別の `next` か `finish` が排他を持って再照会していても、読み直しだけでは分からないためである。動いていれば、元の上限の内で稼働を待つ。外れたら、最新の記録を読み直して、この行の最初の分岐に戻る。今の回の待ちの記録が無ければ（別の呼び出しが完了した）`closed` と同じ通常の判定、`precondition` なら `next` の無い `waiting_result`（修正の案内）、`transient` なら新しい記録で `wait_until_due` に進む。`wait_until_due` に最新の記録をそのまま渡さないのは、この関数が入力の `retry_at` で時刻を計算し、`precondition` を扱うのは `reread` が別の記録を返したときだけだからである。動いていなければ、稼働なしを確かめた後に、もう一度待ちの記録を読み直す。`due` を返す直前の読み直しから `is_live` の確認までの間に、別の `next` が照会と完了を書いて排他を外しうるためである。読み直した記録が `due` を返したときの記録と同じなら、結果 `ok` と、結果の `next` に `ndf progress next <ID>` を返す。違えば、同じく最初の分岐に戻る（待ちが閉じていれば、フェーズの境の待ちを含む通常の判定へ進む）。呼び出し側の手順書（`approval-answer.md` の「工程の作業を待つ」）は変えない |
| `_new_drafts` | `plugins/ndf/src/ndf/progress/command.py` | 変更 | 変えない | `--carry` のとき、引き継ぎのイベント（要求の工程の行の `outputs_recorded`）を、`created` の直後で `disabled` より前に置く |
| `_prepare_new` | 同上 | 変更 | 変えない | `creation_finish` の置き換えのイベントを完了と同じ書き込みに載せ、`--carry` では引き継ぎの起点と `merged` を引き継ぎのイベントにコピーし、要求の工程を無効にしたときだけマーカー `carried_requirements` と `move_binding` も載せる（要求仕様書の値は作成の時点の文脈だけに置く） |
| `_cmd_new` | 同上 | 変更 | 変えない | `LookupStopped` を受けたら、ステートマシンを作らない。`transient` なら `requirements_wait.retry_seconds` で秒を求め、秒が None でなく、GitHub が示した秒が設定の頭打ち（`max_interval`。60 秒）以下なら、`requirements_wait.SLEEP` で眠って検査を最初からやり直す。1 回の `new` の眠りの合計は 5×60＝300 秒を超えない。公開の `new` は `finishing.main` から `command._dispatch` を通り、`env` を持たない引数で呼ばれるので、`a.env` は使わない。`SLEEP` はモジュールの値（既定は `time.sleep`）で、テストが差し替える。秒が None か、GitHub が示した秒が頭打ちより長ければ、眠らずに `transient` と `cause.retry_after` を返す。`precondition` は打ち直さずに返す。止まった結果には `next` を載せず、同じ `new` を `routes` に載せる |
| `_cmd_toggle` | 同上 | 変更 | 変えない | 要求の工程に今の回の待ちの記録があるときの `disable` は、再開と同じ排他（`store.run_lock`）を待たずに取ってから書く。`work` で止まった待ちの行は実行中（`running`）で、これまでの `disabled` の遷移は開始前と失敗済みからだけだった。この設計では、`progress.json` の `disabled` の `from` に `running` を足し、`_cmd_toggle` が実行中の行の `disable` を通すのは、要求の工程で今の回の有効な待ちの記録があるときだけにする。ほかの実行中の行（作業が流れている）は、これまでどおり遷移の検査で断る。取れなければ（再開が照会している）、何も書かずに断り、再開の結果を待って打ち直すよう案内する。照会と完了の書き込みの間に無効にされても、完了の書き込みは `guarded_write` の待ちの照合で止まる。`enable` で要求の工程を有効に戻すとき、`replayed_enable` が真なら何も書かずに成功し、偽なら `restore_draft` を同じ書き込みに足す |
| `_finish_refusal` | `plugins/ndf/src/ndf/progress/gate/finishing.py` | 変更 | 変えない | 要求の工程に要求仕様書を記録した有効な完了がある（`effective_completion` が完了のイベント・`carried_requirements` を持つ引き継ぎのイベント・旧版の引き継ぎの `disabled` のどれかを返す。行が `disabled` のままでもよい）ときの `finish` は、パスが同じなら通し（`replayed_finish` が扱う）、違えば開き直し（無効の行なら `enable`）を案内して断る。実行中の要求の工程への `finish` は、今の回の待ちの記録（`current_wait`）があるときだけ通し、無ければ今と同じく断る |
| `_cmd_finish` | 同上 | 変更 | 変えない | 待ちの記録の判定、`claimed_resume`、`replayed_finish`、`EpochMoved` のやり直し、`complete_requirements` を呼ぶ。`replayed_finish` が返したイベントは、`store.approval_lock_after_answer` で排他を取り、読み直した記録が `replayed_finish` に渡した記録から増えていないときだけ書く（増えていれば検査からやり直す）。要求の版を更新するこの書き込みと、設計承認ゲートの回答の版の照合（`approved_target`）が同じ排他を共有するためである |
| `_cmd_finish`（`--from-work`） | 同上 | 変更 | `--output` と排他の `--from-work` を受ける（`command._add_stage_writes`） | `--from-work` なら、要求の工程の最後の回の作業の結果（`step_progress`）から `folding.stage_output` で工程の出力を組み立て、`--output` で渡されたときと同じ検査に渡す。済んでいないステップがあれば `precondition` で断り、何も書かない。要求の工程のほかの工程では受けない |
| `_cmd_check` | 同上 | 変更 | 変えない | 今の回の待ちの記録があれば GitHub を呼ばずに `waiting_result` を返す |
| `_append_reopen` | 同上 | 変更 | 変えない | 要求の工程を開き直す下書きには、`restore_draft` のイベントも入る。再送の判定では、`committed_reopen` と同じ規則でこのイベントを数えない |
| `_design_from_merge` | `plugins/ndf/src/ndf/progress/plan/touches.py` | 変更 | 変えない | 設計書を探す番号を `target.row.issues()` から `target.context["issues"]` に変える（文脈に無ければ行の番号） |

**`--carry` の引き継ぎのイベント**: 作成の書き込みで、要求の工程の行に `outputs_recorded` を 1 つ書き、payload を `{"outputs": {}, "origin": [A, B], "merged": {...}}` にする。要求の工程を無効にした `--carry`（写し元の `requirements_docs` を文脈へコピーする経路）に限り、`"carried_requirements": true` と `"move_binding": true` を足す。要求仕様書のパスと SHA-256 はイベントに写さず、同じ書き込みの作成の時点の文脈の `requirements_docs`（既存の `_carried` がコピーする値）だけに置く。移送と打ち直し（`replayed_finish`）がこの完了の要求仕様書を読むときは、今の文脈の `requirements_docs`（作成の時点の値に、後の `outputs_recorded` を重ねた値。最新の値）から読む。`keep` の比較（`approved_target`）は今の文脈から読まない。`replayed_finish` は承認を取り消さずに SHA-256 を更新するので、今の文脈には人が承認の時に見ていない版の SHA-256 が入りうるためである。`approved_target` は、`--carry --disable` で作った記録でも、設計の承認があれば回答のイベントに載せた版（提示した資料の版か、`service:mvv` が判定した版）を使い、回答より前の履歴から文脈を復元しない（「関数の仕様」の `approved_target`）。設計の承認が無ければ、有効な完了のイベントの時点の値（引き継ぎなら作成の時点の文脈）を使う。要求の工程を無効にしない `--carry` は `requirements_docs` を求めないので、写し元に無くても作成は今と同じく通る（既存の `test_carry_copies_the_run_of_the_source`）。`origin`・`merged`・`carried_requirements` は `outputs` の外に置くので、文脈のキーにならない。文脈の定義（`context.schema.json`）に新しいキーを足さずに済む。

- **書く順序**: 作成の書き込みでは、要求の工程の行に `created`、引き継ぎの `outputs_recorded`、`disabled` の順に書く。既存の `_new_drafts` は `created` の後に `disabled` を書く。これまでの状態遷移の表（`contracts/workflow/progress.json`）では、`outputs_recorded` を書けるのは `pending`・`running`・`failed`・`finished` の行で、`disabled` の行には書けなかった。このため、引き継ぎのイベントは、行が `pending` の間、つまり `created` の直後で `disabled` より前に置く。末尾に足すと、要求の工程を無効にして `--carry` したときに作成のトランザクションが断られる。下の「無効のまま直したときの記録」で `disabled` からの `outputs_recorded` を許した後も、作成の書き込みではこの順序を変えない
- **無効のまま直したときの記録**: 引き継いで無効のままの要求の工程へ、移す前に同じパスのファイルを直して `finish` すると、`replayed_finish` は新しい SHA-256 を記録する。今の状態遷移の表では、`disabled` の行に `outputs_recorded` を書けない。この設計では、`progress.json` の `outputs_recorded` を書ける状態に `disabled` を足す。`disabled` の行へ書くのは `replayed_finish` だけで、ほかの経路は今と同じく書かない（`outputs_recorded` は状態を変えない遷移なので、行は `disabled` のまま）。イベントの payload は `{"outputs": {"requirements_docs": [<パスと SHA-256 の組>]}}` で、`stages.recorded_outputs` が文脈に重ねる。移送は、作成の時点の値でなく今の文脈の `requirements_docs` を読むので、直した SHA-256 で移す。有効な完了（`effective_completion` が返す引き継ぎのイベントか旧版の `disabled`）は変わらないので、移送の記録と退避先の結び付きも変わらない。つまり、`disabled` からの `outputs_recorded` を許すのは、無効にした後の同じパスへの `finish` で、`disabled` のまま SHA-256 だけを記録するときに限る。作成の時点の引き継ぎのイベントは、上の「書く順序」のとおり `disabled` より前に書く
- **移送の完了の識別子**: 要求の工程を無効にして引き継ぐ既存の経路は、文脈に `requirements_docs` をコピーするが、要求の工程の行には `finished` も `manual_finished` も無い。この設計では、`carried_requirements` を持つ引き継ぎのイベントの番号を、移送が使う完了の識別子にする（`effective_completion` が返す）。`carried_requirements` を持たない引き継ぎのイベントは、移送の完了にしない。要求の工程を `enable` で有効に戻すと、`enabled` が後に来るので、引き継ぎのイベントは有効な完了でなくなる

**`finish` の再提出**: `work` の工程の終わりで止まった待ちの記録が残った要求の工程は実行中（`running`）である。`finish` で止まった待ちの記録の行は、`finish` を打った時点の状態（開始前・失敗済み・実行中）のままである。これまでの `_finish_refusal` は実行中の工程への `finish` を断り、`manual_finished` の遷移の `from` にも `running` が無かった。このため、待つ間に要求仕様書を直した利用者が案内どおり `finish` を打っても断られる。この設計では、次の 2 つを変える。

- `_finish_refusal` は、要求の工程が実行中で、今の回の待ちの記録があるときだけ `finish` を通す。待ちの記録が無い実行中の工程（作業が流れている）は、今と同じく断る
- `progress.json` の `manual_finished` の `from` に `running` を足す。実行中の行からの `manual_finished` を書くのは、上の条件を通った `finish` だけである（ほかの工程は `_finish_refusal` が今と同じく断る）。照会が通れば、`manual_finished` と出力のイベントと待ちを閉じるイベントを 1 回で書き、その回を完了させる
- 照会が止まったときは、待ちの記録に止まった入口 `finish` と `--reason` の値を書く。後で `wait` が返した `next`（か `finish`・`work`）が再開しても、照会が通れば待ちの記録の `reason` を載せた `manual_finished` を書く。開始前と失敗済みからの `manual_finished` は既存の遷移なので、`progress.json` に足すのは実行中からだけである。回数を使い切ったときは、行が実行中なら入口によらず工程を失敗にし、開始前・失敗済みなら待ちを閉じるだけで行の状態を変えない（`wait_drafts`）

- `advance`・`work`
  - 副作用: 時刻を過ぎていれば GitHub を読む（作業のプロセスは起こさない）
- `_cmd_finish`
  - 副作用: 承認の取り消しがあれば、DB に書く前に GitHub へ送る（`store.approval_lock` の内側）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `advance` | 待つ間に要求仕様書が直された | 利用者か担当がファイルを書き換えた | `changed_paths` | 照会せず、完了も書かない | `bad_report`、変わったパス、`finish` で渡し直す案内 | 待ちの記録は残り、時刻と回数を引き継ぐ |
| `_cmd_new` | 照会が止まった | `LookupStopped` | `creation_finish` | ステートマシンを作らず、`transient` は同じプロセスで打ち直す | 打ち切った `transient` か `precondition` だけが返る。`cause.retry_after`（`transient` のとき）と、`routes` に同じ `new`。`next` は載せない | 何も書かないので、打ち直してもステートマシンが二重にできることは無い |
| `_cmd_finish` | 回が 2 回続けて変わった | 開き直しが続いた | `EpochMoved` | 断る | `refused`、打ち直しの案内 | 何も書かない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_finish_stage` | C の 1 本で完了し、文脈の `issues` が C | A・B だけで GitHub を読まない | 照会の停止で工程が失敗にならず、待ちの記録が書かれ、停止結果が返る |
| `work` | 最初の照会で止まった `work` が、待ちを書いた後に停止結果を返して駆動のループを抜ける（照会は 1 回だけ） | 待ちの記録がある状態で `work` を起こす → 時刻の前なら照会せずに `waiting_result` | 駆動のループの手数の上限に当たらない |
| `advance` | 時刻の後に照会が通り、出力と終了を 1 回で書く | 時刻の前は作業も照会も起こさない | SHA-256 の違い → `bad_report`。上限に達した直後の `next` → 照会せず、失敗の続け方を返す。明示的な `retry` の後の `next` → 古い待ちから照会を再開しない |
| 照会の再開の競合 | 同じ時刻に `next` と `finish` を打つ → GitHub の呼び出しは 1 組だけ、書き込みは 1 回だけ（呼び出しと書き込みの件数を数えて確かめる）。先の再開が照会を終えて書き込む前に後の再開が入る → 後の再開は排他を取れず、照会を送らない | 照会の途中で中断 → 次の `next` が同じ待ちの記録から引き継ぐ | — |
| `wait` | 待ちの記録（`transient`）→ 時刻まで眠り（日時と単調な時計と眠りを差し替えて本物の時間を待たない）、`ok` と結果の `next` に `ndf progress next <ID>`。DB に書かず GitHub も呼ばない（書き込みと GitHub の呼び出しを数えて 0）。時刻の前に `next` を打つ → 作業も照会も起こさず、結果の `next` が `ndf progress wait <ID>` | `precondition` の記録 → 照会せずに `precondition`、結果に `next` が無く `routes` に `ndf progress next <ID>`。待つ時間の上限が時刻より先 → `wait_timeout` でなく `transient` と `next` に `wait` で戻り、`lane/liveness.py` の稼働の判定は偽になる。待つ間に `disable` か `cancel` が待ちを閉じる → 次の読み直しの間隔の内に、時刻を待たずに今の状態の結果を返す。失敗済みの工程へ打った `finish` の再照会が待つ間に新しい待ちを書く → 工程の失敗を返さず、新しい記録の時刻で待ち続ける。待つ間に別の再照会が `precondition` の記録に書き直す → 時刻の計算をせず、`next` の無い `precondition` と修正の案内を返す。時刻に達したとき別の `next` が排他を持って照会している → `next` を返さず稼働を待ち、照会が完了を書けばフェーズの境の判定を含む通常の結果を返す。別の呼び出しが要求を完了し、後のフェーズがほかのレーンを待つ → `peek_phase` の待ちの結果を返す。イベントが増えない間の読み直しは最後の番号の問い合わせだけ（読んだイベントの件数を数えて確かめる）。時刻に達した直前に待ちが閉じた → `next` を返さない。公開の入口（`gate/entry.py` の `main`）から照会の待ちの `wait` を打つ → この設計で足した照会・完了・取り消しを呼ばない（GitHub の照会と取り消しの呼び出しを数える）。時刻の後に別の `next` が排他を持って照会している → `wait` は排他が外れるまで同じプロセスで待ち、外れた後の記録（完了か新しい待ち）から結果を返す | 違うリポジトリの作業場所から、待ちの記録のあるスプリントの `wait`・`next`（時刻の前）→ 停止理由も番号も返さずに `Refused` |
| `_cmd_new` | `--requirements` で C → 作成の時点の `issues` は A・B、`show` に `merged` | `--carry` で起点がコピーされる。要求の工程を無効にしない `--carry` で、写し元に `requirements_docs` が無くても作成が通り、引き継ぎのイベントに `carried_requirements` が無い。要求の工程を無効にした `--carry` の引き継ぎのイベントに、要求仕様書のパスと SHA-256 が無い（作成の時点の文脈にだけある）。`new --carry --disable` の実際の作成の処理で、引き継ぎのイベントが `disabled` より前に書かれ、トランザクションが通る。1 回目の `transient`（GitHub が 30 秒を示す）→ 30 秒眠って打ち直し、2 回目で通ればステートマシンが 1 つできる（眠りを差し替えて秒を数える）。6 回続けて `transient` → 眠りは 2・4・8・16・32 秒で、`next` の無い `transient`。GitHub が 120 秒を示す → 眠らずに `transient` と `cause.retry_after` 120。どれも公開の入口（`finishing.main(["new", ...])`）から打ち、`requirements_wait.SLEEP` を差し替えて眠った秒を数える。`precondition` → 打ち直さず、`next` が無い | 停止 → ステートマシンが無い |
| `_cmd_toggle` | `enable` で A・B に戻る | 打ち直し → 何も書かない | — |
| `_cmd_finish`・`_cmd_check` | 待ちの記録の前後の扱い（設計書の「`finish` と `check` の扱い」） | `check` は時刻の後も GitHub を呼ばない。待ちのある実行中の要求の工程へ、直した出力で `finish` → 照会が通れば `manual_finished` でその回が完了する。開始前の要求の工程への `finish` の照会が止まり、時刻の後に `wait` か `next` で再開 → 開始前から `manual_finished` を書き、その `finish` の `--reason` が載る。同じ記録で回数を使い切る → 待ちを閉じ、行は開始前のまま | パスの違う出力 → `Refused`。待ちの無い実行中の要求の工程への `finish` → 今と同じく断る。違うリポジトリの作業場所から、待ちのある工程への `finish`・`check` → 待ちの理由も番号も返さずに `Refused` |
| 移送（`--carry`） | 要求を無効にして `--carry` で引き継いだ後、`move-requirements` が引き継ぎのイベントの番号で要求仕様書を移す。旧版の `--carry` で作った記録でも、作成の書き込みの `disabled` の番号で移す（作成の時点の文脈はスナップショットから読む） | 要求の工程を `enable` した後 → 引き継ぎのイベントの番号では移さない | — |
| `_design_from_merge` | 文脈の C で設計書を探す | 文脈に `issues` が無い → 行の番号 | — |
