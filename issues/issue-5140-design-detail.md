# 工程「要求と受け入れ条件」: まとめ用の Issue の要求仕様書 1 本で完了させる詳細設計（#5140）

元の設計書: [issue-5140-design.md](./issue-5140-design.md)

語と記号は元の設計書に合わせる。

- 記号は設計書の「入出力のコントラクト」の例と同じである。スプリントの Issue を A・B・D、まとめ用の Issue を C・E と書く。`C→A・B` は、C の 1 行目が A と B を挙げることを表す
- 「回」は、要求の工程の 1 回分の区切りである。工程の行で回を変える事象（開始・開き直し・有効に戻す・完了・出力の記録）のうち、最後のものの番号で表す（設計書の不変条件 I5）
- 「移送」は、`move-requirements` がメインディレクトリ（リポジトリを clone したディレクトリ）の要求仕様書を、作業場所の worktree へ移す処理である
- 「工程の行」は、ステートマシンの中で工程ごとに事象を記録する単位（`row_key`）で、レーンの行（計画の中で並行して進める作業の系列の、実行順の表の 1 行）とは別のものである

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
    ├── requirements_stage.py          # 出力の検査・記録の事象・移送
    ├── reopening.py                   # 開き直しで戻す値・keep の比較
    ├── recover.py                     # machine_repo を repo_guard から読む
    ├── command.py                     # new・enable・with_store の呼び出し
    ├── run.py                         # 工程の終わり・next・wait の呼び出し
    ├── gate/finishing.py              # finish・check
    └── plan/touches.py                # 設計書を探す番号
```

依存の向き（`A ← B` は、B が A に依存することを表す）:

- 次の一方向である。`core/issue_docs.py` ← `adapters/github_authors.py` ← `progress/requirements_group.py` ← `progress/requirements_wait.py` ← `progress/requirements_stage.py` ← `progress/reopening.py`・`gate/finishing.py`・`command.py`・`run.py`
- `progress/repo_guard.py` は `adapters/git`・`core/places`・`progress/store` だけを読む。読む側は `command.py`・`recover.py`・`requirements_stage.py` である
- 循環は無い

分け方の理由:

- **待ちの記録を `requirements_wait.py` に分けた。** 設計書は待ちの処理を `requirements_stage.py` に置くとした。今の 720 行に、検査の差し替え・移送の回の結び付け・待ちの記録を足すと、およそ 950 行になり、上限の 1000 行に近づく。待ちの記録は「照会が止まった後をどう再開するか」という独立した責務なので、別のモジュールにする（決定 3 の「照会だけをやり直す」）
- **リポジトリの識別（`repo_id`）を `command.py` から `repo_guard.py` へ移す。** `requirements_stage.py`（`move-requirements` の入口）が照合を呼ぶ。`command.py` は `requirements_stage.py` を import するので、照合が `command.py` を import すると循環になる。`command.py` には `from ndf.progress.repo_guard import repo_id` の 1 行を残し、今の 7 か所の呼び出し（`command.repo_id`）は変えない。`command.py` の行数は約 20 行減り、`new` の停止の扱いを足す余地になる
- **`recover.machine_repo` の本体も `repo_guard.py` へ移す。** `recover.py` は `command.py` を import するので、照合が `recover.py` を import すると同じ循環になる。`recover.py` は `repo_guard.machine_repo` を同じ名前で読み直すだけにし、今の 7 か所の呼び出しは変えない
- **GitHub の照会を `adapters/github_authors.py` に置く。** `adapters/github.py` は 989 行で足せない（設計書の「文脈と制約」）。照会は `GitHub.aliased` と `GitHub.permission_strict` を呼ぶだけで、クライアントの中身を読まない

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/core/issue_docs.py` | 変更 | 本文の 1 行目からまとめた番号を読む | `core/plan/inputs_decide`（`body_lines`・`outside_fences`） | モジュール | `merged_issues`（新設） |
| `plugins/ndf/src/ndf/adapters/github_authors.py` | 新設 | 番号の一覧について、Issue か・本文・作成者・編集した人を 1 回の照会で読む | `adapters/github`（`GitHub.aliased`） | `IssueAuthors`（NamedTuple）、モジュール | `read_authors`、`_selection`、`_parsed` |
| `plugins/ndf/src/ndf/progress/requirements_group.py` | 新設 | スプリントの番号と出力のパスから、受ける番号・まとめの対応・誤りを決める | `core/issue_docs`、`adapters/github_authors`、`adapters/github` | `Resolved`・`Lookup`（NamedTuple）、`LookupStopped`（例外）、モジュール | `resolve`、`github_lookup`、`replaced_issues`、`_extra_numbers`、`_checked_group`、`_overlaps`、`_trusted`、`_stopped_of` |
| `plugins/ndf/src/ndf/progress/requirements_wait.py` | 新設 | 照会の待ちの記録を作り、読んで、再開してよいかを決める | `contracts/causes`、`contracts/result`、`progress/model`、`progress/requirements_group` | `WaitRecord`（NamedTuple）、モジュール | `current_wait`、`wait_drafts`、`waiting_result`、`changed_paths`、`due` |
| `plugins/ndf/src/ndf/progress/repo_guard.py` | 新設 | 保存済みのスプリントの所属と、作業場所のリポジトリが同じかを確かめる | `adapters/git`、`core/places`、`progress/store`、`progress/model` | モジュール | `repo_id`（移設）、`_without_userinfo`（移設）、`machine_repo`（移設）、`ensure_same_repo`、`GUARDED` |
| `plugins/ndf/src/ndf/progress/requirements_stage.py` | 変更 | 要求の工程の出力の検査、記録の事象、移送 | `progress/requirements_group`、`progress/requirements_wait`、`progress/repo_guard` | モジュール | `stage_epoch`（新設）、`checked_output`（変更）、`converted`（変更）、`recorded_docs`（変更）、`creation_finish`（変更）、`finish_requirements`（変更）、`replayed_finish`（新設）、`end_of_stage`（新設）、`effective_completion`（新設）、`move_requirements`・`move_one`・`_last_step`・`_record_move`（変更）、`add_parser`（変更） |
| `plugins/ndf/src/ndf/progress/reopening.py` | 変更 | 開き直しの事象と、開き直しで戻す値 | `progress/requirements_stage` | モジュール | `restored_issues`（新設）、`restore_draft`（新設）、`replayed_enable`（新設）、`approved_target`（新設）、`keep_reopen`（新設）、`plan_reopen`（変更）、`committed_reopen`（変更） |
| `plugins/ndf/src/ndf/progress/recover.py` | 変更 | `machine_repo` を `repo_guard` から読み直す | `progress/repo_guard` | モジュール | `machine_repo`（移設先を読む） |
| `plugins/ndf/src/ndf/progress/command.py` | 変更 | `new`・`enable` と、DB を開く共通の入口 | `progress/repo_guard`、`progress/reopening`、`progress/requirements_stage` | モジュール | `with_store`（変更）、`_prepare_new`（変更）、`_cmd_new`（変更）、`_cmd_toggle`（変更） |
| `plugins/ndf/src/ndf/progress/run.py` | 変更 | 工程の終わりの書き込みと、`next`・`wait` の待ちの判定 | `progress/requirements_stage`、`progress/requirements_wait` | モジュール | `_finish_stage`（変更）、`advance`（変更）、`wait`（変更） |
| `plugins/ndf/src/ndf/progress/gate/finishing.py` | 変更 | `finish`・`check` | `progress/requirements_stage`、`progress/requirements_wait`、`progress/reopening` | モジュール | `_finish_refusal`（変更）、`_cmd_finish`（変更）、`_cmd_check`（変更）、`_append_reopen`（変更） |
| `plugins/ndf/src/ndf/progress/plan/touches.py` | 変更 | 設計書から行の触るファイルを決める | — | モジュール | `_design_from_merge`（変更） |
| `plugins/ndf/contracts/workflow/context.schema.json` | 変更 | `issues` の説明に書き込み元を足す | — | — | — |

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
| `read_authors` | `plugins/ndf/src/ndf/adapters/github_authors.py` | 新設 | `(hub: GitHub, numbers: Sequence[int]) -> dict[int, IssueAuthors]` | 番号ごとの選択を `hub.aliased` に渡し、`github.graphql-batch` 件ずつの照会で読んで、番号ごとの結果を返す |
| `_selection` | 同上 | 新設 | `(number: int) -> str` | 1 つの番号の GraphQL の選択（`issueOrPullRequest` の `__typename` と、`issue` の本文・作成者・関係・`userContentEdits(first: 100)`）を返す |
| `_parsed` | 同上 | 新設 | `(number: int, raw: Optional[Mapping[str, Any]]) -> IssueAuthors` | 1 つの番号の応答を、種類・本文・書き手・特定できない理由へ読む |

`IssueAuthors` は `number: int`、`kind: str`（`issue`・`pull`・`missing`）、`body: str`、`author: Optional[str]`、`association: str`、`editors: tuple[str, ...]`、`unknown: Optional[str]`（書き手を特定できない理由。特定できれば None）を持つ。

`issueOrPullRequest` を同じ選択に入れる理由: 設計書は `repository.issue` で PR を断るとした。`issue` は PR の番号でも存在しない番号でも null を返すので、それだけでは入出力のコントラクトの「Issue でない」と「Issue が無い」を書き分けられない。`issueOrPullRequest` の `__typename` を同じ照会で読み、照会の回数を増やさずに 2 つを分ける。

- `read_authors`
  - 事前条件: `numbers` は空でない
  - 副作用: GitHub の GraphQL を ceil(N/B) 回呼ぶ（B は `github.graphql-batch`）
- `_parsed`
  - 事後条件: `kind` が `issue` のとき、`unknown` は次のどれかで None でない。編集の `editor` が null の項目がある（アカウントの削除）。`totalCount` が `EDIT_HISTORY_LIMIT` 以上。返った件数が `totalCount` と違う。`pageInfo.hasNextPage` が真

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_authors` | `GitHubError` | 通信の失敗・5xx・利用上限・401・`repository` が null | `GitHub.aliased` | 呼び出し元へそのまま投げる（区分は `requirements_group._stopped_of` が決める） | 無し（呼び出し元が出す） | 何も書かないので再実行できる |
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
| `read_authors` | `GitHub.aliased`・`GitHub.nodes`・`GitHub.issue_body` | `grep -n "def aliased\|def nodes\|def issue_body" adapters/github.py` | `aliased` を使う。`issue_body` は REST の `/issues/<番号>` で PR も返すので使えない（受け入れ条件 12） |
| `_parsed` | `Authored.from_rest` | `grep -n "class Authored" adapters/github_pulls.py` | 使えない。REST の形を読み、編集の履歴を持たない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_authors` | 2 件の番号で `aliased` が 1 回呼ばれる | B＋1 件で 2 回呼ばれる | `aliased` の `GitHubError` がそのまま上がる |
| `_parsed` | 作成者と編集した 2 人がそろう | `totalCount` が 99 と 100。返った件数が `totalCount` より少ない。`hasNextPage` が真 | `issue` が null で `__typename` が `PullRequest` → `pull`。両方 null → `missing`。`editor` が null → `unknown` |

## まとめの解決

満たす決定: 決定 1・3、受け入れ条件 1〜6・10〜12、不変条件 I2・I3

分け方の理由: 解決は GitHub に触れずにテストできるよう、照会を `Lookup`（本文の照会と権限の照会の 2 つの関数）で受ける。GitHub のクライアントから `Lookup` を作るのは `github_lookup` だけにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `resolve` | `plugins/ndf/src/ndf/progress/requirements_group.py` | 新設 | `(issues: Sequence[int], paths: Sequence[str], lookup: Callable[[], Lookup]) -> Resolved` | 出力のパスにスプリントの Issue でない番号があるときだけ照会し、受ける番号・まとめの対応・誤りを返す |
| `github_lookup` | 同上 | 新設 | `(cwd: Path) -> Lookup` | 作業場所のリポジトリの `GitHub` のクライアントを 1 つ作り、`read_authors` と `permission_strict` を `Lookup` にする |
| `replaced_issues` | 同上 | 新設 | `(issues: Sequence[int], merged: Mapping[int, Sequence[int]]) -> list[int]` | 元の並びで、まとめた番号が最初に現れた位置にまとめ用の番号を 1 つだけ置いた並びを返す |
| `_extra_numbers` | 同上 | 新設 | `(issues: Sequence[int], paths: Sequence[str]) -> list[int]` | 要求仕様書の形のパスのうち、スプリントの Issue でない番号を返す |
| `_checked_group` | 同上 | 新設 | `(sprint: frozenset[int], found: IssueAuthors, permission: Callable[[str], str]) -> tuple[Optional[tuple[int, ...]], list[str]]` | 1 つのまとめ用の Issue について、種類・1 行目・スプリントの外の番号・書き手の権限を確かめ、対応か誤りを返す |
| `_overlaps` | 同上 | 新設 | `(merged: Mapping[int, Sequence[int]], given: frozenset[int]) -> list[str]` | 元の Issue とまとめ用の Issue が並ぶ誤りと、2 つのまとめ用の Issue が同じ番号を挙げる誤りを返す |
| `_trusted` | 同上 | 新設 | `(found: IssueAuthors, permission: Callable[[str], str]) -> Optional[str]` | 作成者と編集した全員が write 以上なら None、そうでなければ権限の無い書き手を示す誤りを返す |
| `_stopped_of` | 同上 | 新設 | `(exc: GitHubError, what: str) -> LookupStopped` | GitHub の失敗を、打ち直せば通りうるものは `transient`、ほかは `precondition` の停止にする |

`Resolved` は `issues: tuple[int, ...]`（受ける番号。置き換えの後の並び）、`merged: dict[int, tuple[int, ...]]`、`errors: list[str]` を持つ。`LookupStopped` は `kind: str`（`transient`・`precondition`）、`detail: str`、`retry_after: Optional[float]`、`targets: tuple[str, ...]`（照会できなかった番号か書き手）を持つ。

`resolve` が `Lookup` を関数で受ける理由: 出力がスプリントの Issue のパスだけのときは、クライアントを作らず、GitHub の認証も読まない（受け入れ条件 10）。

- `resolve`
  - 事後条件: `errors` が空なら、`issues` の要求仕様書のパスの集まりが `paths` の集まりと同じである。`errors` が空でないとき、`issues` と `merged` は使わない
  - 副作用: 余分な番号があるときだけ GitHub を読む（本文の照会 ceil(N/B) 回、権限の照会は書き手ごとに 1 回）
- `_checked_group`
  - 事後条件: 作成者の関係が OWNER のときは作成者の権限を照会しない。編集した人は OWNER でも照会する

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `resolve` | 照会の一時的な失敗 | 通信の失敗・5xx・利用上限 | `read_authors` か `permission` の `GitHubError`（`passing` が真） | `LookupStopped`（`transient`）を投げる | 呼び出し元が停止理由 `transient`、番号、残りの秒を出す | 何も書かない。待ちの記録から照会だけをやり直せる |
| `resolve` | 照会する側の不足 | 401・`repository` が null・`PermissionUnknown` | `GitHubError`（`passing` が偽）、`PermissionUnknown` | `LookupStopped`（`precondition`）を投げる | 停止理由 `precondition`、番号か書き手と理由 | 照会する側を直した後、同じ出力でやり直せる |
| `_checked_group` | 確定した誤り | Issue が無い・PR・1 行目が形でない・スプリントの Issue を挙げない・スプリントの外の番号・書き手を特定できない・権限が write 未満 | `IssueAuthors` の値と `permission` の戻り | 誤りの文を返す | 呼び出し元が工程を完了にせず、誤りを並べる | 何も書かない。出力か本文を直して再実行できる |
| `_overlaps` | 重なり | C と A を並べた・2 つの C が同じ A を挙げた | 対応と出力の番号の突き合わせ | 誤りの文を返す | 同上 | 同上 |

`_stopped_of` は、`progress/invoke.py` の `_github_kind` を呼ばずに、`GitHubError.passing` を直接読む。理由は次の 2 つである。

- `_github_kind` は `passing` を 1 行で読むだけで、区分の規則の正は `passing` にある
- `invoke.py` を読むと、要求の工程の検査が工程の起動の部品に依存する

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `resolve` | 余分な番号が無い | 照会せず、`issues` はスプリントの番号のまま、`merged` は空 |
| `resolve` | 余分な番号があり、すべて対応が通り、重なりが無い | `replaced_issues` の並び、`merged` は通った対応 |
| `resolve` | 余分な番号のどれかが誤り | `errors` に番号ごとの理由。パスの欠けの誤り（`要求仕様書のパスが無い`）も、置き換えた後の並びで併せて出す |
| `_checked_group` | `kind` が `pull` | 「Issue でない」 |
| `_checked_group` | `kind` が `missing` | 「Issue が無い」 |
| `_checked_group` | `merged_issues` が None か、スプリントの Issue を 1 つも挙げない | `対象の Issue の要求仕様書でないパス`（今と同じ文） |
| `_checked_group` | 1 行目にスプリントの外の番号がある | 外の番号を示す誤り |
| `_checked_group` | `unknown` がある | 書き手を特定できない理由 |
| `_checked_group` | 上のどれでもなく `_trusted` が誤りを返す | 権限の無い書き手 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `resolve` | `requirements_stage.recorded_docs` | `grep -n "def recorded_docs" progress/requirements_stage.py` | 使う。パスの欠けと読み取りは今のまま `recorded_docs` が見る。`resolve` は受ける番号だけを決める |
| `_trusted` | `GitHub.trusts_strict` | `grep -n "def trusts_strict" adapters/github.py` | 使えない。作成者だけを見る（決定 3 の採らなかった案）。権限の照会（`permission_strict`）と区分の値（`WRITE_PERMISSIONS`・`OWNER_ASSOCIATION`）は使う |
| `_stopped_of` | `invoke._github_kind` | `grep -n "def _github_kind" progress/invoke.py` | 規則の正の `GitHubError.passing` を使う（上の理由） |
| `github_lookup` | `GitHub` の作り方（`finishing.revoker` の `get_hub`） | `grep -rn "GitHub(" progress/gate/finishing.py` | 同じ作り方を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `resolve` | A・B のスプリントで C の 1 本 → `issues` が C、`merged` が C→A・B。A・B・D で C・D → C・D | 余分な番号が無いとき `lookup` を呼ばない | `transient`・`precondition` の停止。C が B を挙げない → B のパスの欠け |
| `replaced_issues` | A・B・D と C→A・B → C・D | まとめた番号が離れている（A・D・B）→ C は A の位置 | — |
| `_checked_group` | 書き手が全員 write | OWNER の作成者は照会しない。OWNER の編集した人は照会する | 上の分岐の表の各行 |
| `_overlaps` | 重ならない | — | C と A。C と E が同じ A |
| `_stopped_of` | 5xx → `transient` | `retry_after` を持つ失敗 | 401 → `precondition` |

## 照会の待ちの記録

満たす決定: 決定 3、受け入れ条件 6・10、不変条件 I5

分け方の理由: 待ちの記録を作る・読む・判定する処理を 1 つのモジュールに集め、`next`・`work`・`finish`・`check`・`wait` の入口はこのモジュールの関数を呼ぶだけにする（設計書の「待つ間と再開の経路」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `current_wait` | `plugins/ndf/src/ndf/progress/requirements_wait.py` | 新設 | `(events: Sequence[model.Event], rev: int, epoch: int) -> Optional[WaitRecord]` | 要求の工程の行の最後の待ちの記録が、今の回のもので閉じていなければ返す |
| `wait_drafts` | 同上 | 新設 | `(stop: LookupStopped, epoch: int, outputs: Sequence[Mapping[str, str]], previous: Optional[WaitRecord], now: datetime, rev: int) -> list[model.EventDraft]` | 待ちの記録を書き直す事象か、回数を使い切ったときの `transient` の失敗の事象を返す |
| `waiting_result` | 同上 | 新設 | `(machine_id: str, record: WaitRecord, now: datetime) -> dict[str, Any]` | 停止理由・残りの秒（`cause.retry_after`）・再開に打つ `next` を持つ結果 JSON を返す |
| `due` | 同上 | 新設 | `(record: WaitRecord, now: datetime) -> bool` | やり直してよい時刻を過ぎたかを返す（`precondition` の記録は時刻を持たず、いつも真） |
| `changed_paths` | 同上 | 新設 | `(record: WaitRecord, root: Path) -> list[str]` | 残した出力のパスのファイルをメインディレクトリから読み直し、SHA-256 が違うパスを返す |

`WaitRecord` は `seq: int`（記録の事象の番号）、`kind: str`、`detail: str`、`targets: tuple[str, ...]`、`epoch: int`、`outputs: tuple[dict[str, str], ...]`（パスと SHA-256）、`failures: int`、`retry_at: Optional[datetime]` を持つ。

- `wait_drafts`
  - 事後条件: `failures` は `previous` の値に 1 を足した値（`previous` が別の回のものなら 1）。`retry_at` は、`stop.retry_after` の時刻と、`causes.retry_delay({"kind": "transient"}, failures)` の秒の後の時刻の遅いほう。`retry_delay` が None（回数を使い切った）なら、待ちの記録でなく停止理由 `transient` の工程の失敗の事象を返す。`precondition` は回数を数えず、`retry_at` を持たない
- `changed_paths`
  - 副作用: メインディレクトリのファイルを読む

`retry_delay` を使う理由: 回数・最初の間隔・倍率・頭打ちは `contracts/limits/cause.transient.json` が持つ。設計書は新しい設定を足さないと決めた。`transient` は `requires_retry_after` を持たないので、`retry_delay` は設定の間隔だけを返す。GitHub の示した秒との遅いほうを採るのはこの関数の中で行う。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `wait_drafts` | 回数を使い切った | `transient` が設定の回数だけ続いた | `retry_delay` が None | 工程の失敗の事象を返す | 停止理由 `transient`、`failed_routes` に従う続け方 | `ndf progress retry` か `finish` で続ける |
| `changed_paths` | ファイルを読めない | 待つ間に消した・移した | `OSError` | 違うパスとして返す | 呼び出し元が `bad_report` と変わったパスを出す | 待ちの記録は残る。`finish` で渡し直せる |
| `current_wait` | 記録の形が違う | 手で書いた記録・形の変更 | payload のキーの欠け | 待ちの記録が無いとして None を返さず、`internal.InternalError` で止める（黙って照会を始めると上限を越えて打つため） | 停止理由 `internal` | 記録を直すまで再実行できない |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 待ちの記録の事象の種類 | 定数 | `plugins/ndf/src/ndf/progress/requirements_wait.py` | 設計書の「未確認のまま残ること」のとおり、今ある待ちの状態から実装で選ぶ。`requirements_stage.EPOCH_KINDS` に入れない |
| 待ちの記録の payload | 型 | 同上 | `{"cause": {"kind", "detail", "targets", "retry_after"?}, "epoch", "outputs": [{"path", "sha256"}], "failures", "retry_at"?, "closed"?}` |
| 回数・間隔の上限 | 設定値 | `plugins/ndf/contracts/limits/cause.transient.json` | 今の値（回数 5・最初の間隔 2 秒・倍率 2・頭打ち 60 秒）。新しい設定は足さない |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 2 つの `next`、`next` と `finish` | 要求の工程の行の待ちの記録 | 書き込みのトランザクション（`run.append` の `build`）の中で、読んだ待ちの記録の `seq` を読み直し、変わっていれば書かずに新しい記録から判定し直す | 時刻の前の打ち直しは何も書かない。照会の後の書き込みは、待ちの記録の `seq` が同じときだけ |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `wait_drafts` | `causes.retry_delay`・`causes.policy_of` | `grep -n "def retry_delay\|def policy_of" contracts/causes.py` | `retry_delay` を使う |
| `waiting_result` | `result.stopped`・`result.command` | `grep -n "def stopped\|def command" contracts/result.py` | 使う |
| `changed_paths` | `requirements_docs.worktree_candidates`（`recorded_docs` が使う読み取り） | `grep -n "worktree_candidates" progress/requirements_stage.py` | 使う |
| `current_wait` | `units_wait`（作業の単位の止まり） | `grep -n "^def " progress/units_wait.py` | 使えない。作業の単位のファイルを読み、工程の行の事象を読まない |
| `due` | — | 時刻の比較だけで、部品は要らない | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `current_wait` | 今の回の記録を返す | 記録の後に回が変わった → None。閉じた記録 → None | 形の違う記録 → `InternalError` |
| `wait_drafts` | 1 回目 → `failures` 1 | `retry_after` 60 秒と間隔 2 秒 → 60 秒後。時刻付きの失敗だけが続いても 5 回目で失敗の事象 | `precondition` は回数を増やさない |
| `waiting_result` | `transient` と残りの秒と `next` | 時刻を過ぎた → 残りの秒 0 | — |
| `due` | 時刻の後 → 真 | ちょうどの時刻 | `retry_at` が無い → 真 |
| `changed_paths` | 同じ内容 → 空 | 1 本だけ違う | ファイルが無い → そのパス |

## 要求の工程の記録

満たす決定: 決定 1・2・5、受け入れ条件 1・2・7・8、不変条件 I1・I4〜I6

分け方の理由: 出力の検査・記録の事象・移送は今のとおりこのモジュールが持つ（決定 2。置き換えは要求の工程の記録だけが行う）。受ける番号の決め方は `resolve` に任せ、このモジュールは結果を事象にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `stage_epoch` | `plugins/ndf/src/ndf/progress/requirements_stage.py` | 新設 | `(events: Sequence[model.Event], rev: int) -> int` | 要求の工程の行で回を変える事象（開始・開き直し・有効に戻す・完了・出力の記録）のうち最後のものの番号を返す |
| `recorded_docs` | 同上 | 変更 | `(root: Path, issues: Sequence[int], paths: Sequence[str], lookup: Callable[[], Lookup]) -> tuple[list[dict[str, str]], Resolved]` | `resolve` が決めた番号で受けるパスを決め、パスと SHA-256 の組と解決の結果を返す |
| `converted` | 同上 | 変更 | `(output: Mapping[str, Any], cwd: Path, issues: Sequence[int], lookup: Callable[[], Lookup]) -> tuple[dict[str, Any], list[str], Optional[Resolved]]` | 渡された `issues` と `merged` を外して警告に載せ、`requirements_docs` を組にし、解決の結果を返す |
| `checked_output` | 同上 | 変更 | `(stage, output, cwd, issues, *, handwritten=False, no_release=False, lookup=None) -> tuple[Any, list[str], list[tuple[str, Optional[str]]], Optional[Resolved]]` | 今の検査に、解決の結果を返す値を足す（`lookup` が None なら `github_lookup(cwd)` を使う） |
| `end_of_stage` | 同上 | 新設 | `(v: View, s: stages.StageDef, out: Any, merged: Mapping[str, Any], cwd: Path) -> StageEnd` | 工程の終わりの検査と、書く事象（出力・置き換え・終了）か失敗か待ちを決める。`run._finish_stage` から移す |
| `creation_finish` | 同上 | 変更 | `(snap, path, output, cwd, issues) -> tuple[list[tuple[str, str]], dict[str, Any], Optional[model.EventDraft]]` | 今の 2 つの値に、置き換えと `merged` を載せた出力の事象（置き換えが無ければ None）を足す |
| `finish_requirements` | 同上 | 変更 | `(rev, events, done, draft, created, *, epoch: int) -> list[model.EventDraft]` | 書き込みの時点で `stage_epoch` を読み直し、`epoch` と違えば `EpochMoved` を投げる。完了済みの工程へのパスの違う出力を断る |
| `replayed_finish` | 同上 | 新設 | `(events: Sequence[model.Event], rev: int, paths: Sequence[str], root: Path) -> Optional[Replay]` | 完了済みの要求の工程へ、同じパスの集まりで `finish` が打ち直されたときを扱う。移送の記録があるか SHA-256 が同じなら、何も書かない（空の事象）。移送の前に要求仕様書の内容が変わっていれば、新しい SHA-256 の事象を返す |
| `effective_completion` | 同上 | 新設 | `(events: Sequence[model.Event], rev: int) -> Optional[model.Event]` | 最後の開き直しか有効に戻す事象より後の、最後の完了の事象を返す |
| `move_requirements` | 同上 | 変更 | 変えない | 始めに `effective_completion` の番号を覚え、移送の記録に載せる |
| `move_one` | 同上 | 変更 | 変えない | 退避の前に `store.approval_lock` を取り、その内側で完了の番号を読み直す |
| `_last_step` | 同上 | 変更 | `(st, machine_id, path, sha256, completion: int) -> tuple[Optional[MoveStep], Optional[str]]` | 同じ完了の番号の記録と、番号の無い記録のうち完了より後に書かれたものだけを読む |
| `_record_move` | 同上 | 変更 | 変えない | 移送の記録に完了の番号（`completion`）を載せる。`_Place` に `completion` を足す |
| `add_parser` | 同上 | 変更 | 変えない | `set_defaults(action=ACTION)` を足し、所属の照合が入口を見分けられるようにする |

`StageEnd` は `drafts: list[model.EventDraft]`、`failure: Optional[model.EventDraft]`、`waiting: Optional[LookupStopped]`、`warnings: list[str]` を持つ。`Replay` は `drafts: list[model.EventDraft]`（何も書かないときは空）を持つ。`EpochMoved` は例外で、`finishing._cmd_finish` が受けて検査からやり直す。

`end_of_stage` を新設して `run._finish_stage` の本体を移す理由: `run.py` は 1000 行で、待ちの扱いを足す行が無い。工程の終わりの検査と事象の組み立てを移し、`run._finish_stage` は書くか失敗か待ちかの振り分けだけにする。`run.py` の行数は今より増やさない。

- `converted`
  - 事後条件: 返す `outputs` に `issues` と `merged` は無い。置き換えがあれば、置き換えの値は `Resolved` から事象を組む側が載せる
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
| `finish_requirements` | 回が変わった | 検査の後に開き直し・ほかの `finish` | `stage_epoch` の読み直し | `EpochMoved` を投げる。呼び出し元が検査からやり直す（2 回続けば断る） | 2 回目は `refused`、打ち直しを求める | 何も書かない。打ち直せる |
| `finish_requirements` | 完了済みにパスの違う出力 | 開き直さずに対象を変えようとした | 記録の `requirements_docs` のパスの集まりとの比較 | `model.Refused` | `refused`、`ndf progress retry <ID> 要求と受け入れ条件 --reason '<理由>' --later reopen` の案内 | 何も書かない |
| `move_one` | 古い回の移送 | 移送が文脈を読んだ後に開き直しと完了し直しがあった | 排他の内側の完了の番号の読み直し | ファイルを動かさずに `MoveStopped`（`precondition`） | 古い回の移送であることと、`move-requirements` の打ち直し | 退避の前なので後始末は無い。今の回で打ち直せる |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `EPOCH_KINDS` | 定数 | `plugins/ndf/src/ndf/progress/requirements_stage.py` | 開始・`reopened`・`enabled`・完了（`finished`・`manual_finished`）・`outputs_recorded` の種類の名前。待ちの記録の種類は入れない |
| `MERGED` | 定数 | 同上 | `"merged"`（出力の事象の payload のキー。文脈のキーではない） |
| 移送の記録の `completion` | payload のキー | `requirements_move` の事象 | 有効な完了の事象の番号。更新より前の記録には無い |

`merged` のキーを文字列の番号にする理由: 事象の payload は JSON で保存するので、整数のキーは文字列に変わる。書く側で文字列にし、読む側で整数へ戻す 1 か所の関数を `requirements_stage.py` に置く。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `finish` と、`retry` の開き直し・ほかの `finish` | 要求の工程の行の事象 | `command._append` の `build` の中で `stage_epoch` を読み直す | 回が同じなら書く。違えば検査からやり直す |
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
| `stage_epoch` | `stages.reopened_at`、`model.fold` | `grep -n "def reopened_at" progress/stages.py` | 使えない。`reopened_at` は開き直しの番号だけを返し、完了や有効に戻す事象を数えない |
| `end_of_stage` | `stages.outputs_draft` | `grep -n "def outputs_draft" progress/stages.py` | 使う。返した事象の payload に `merged` を足す |
| `replayed_finish` | `finish_requirements` の「同じ値なら書かない」 | 読んで確かめた | 使えない。ファイルを読む前に移送の記録を見る必要がある |
| `effective_completion` | `reopening._since_reopened` | 読んで確かめた | 使えない。`enabled` を区切りに数えない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `stage_epoch` | 完了の後 → 完了の番号 | 待ちの記録の後でも変わらない。番号が同じ並びのまま開き直す → 変わる | — |
| `converted` | `outputs.issues`・`outputs.merged` を外し警告を出す | 置き換えの無い経路でも外す | 形の誤り → 今と同じ誤り |
| `end_of_stage` | C の 1 本 → 出力・置き換え・終了の 3 つの事象 | A・B だけ → 照会せず今と同じ事象 | 照会の停止 → `waiting`。誤り → `bad_report` |
| `creation_finish` | C の 1 本 → 置き換えの事象 | 置き換えが無い → None | 照会の停止 → `LookupStopped` が上がる |
| `finish_requirements` | 未完了 → 終了と出力 | 回が変わる → `EpochMoved` | 完了済みにパスの違う出力 → `Refused` |
| `replayed_finish` | 移送の記録がある → 空の事象（成功） | 移送の記録が無く同じ SHA-256 → 空 | 移送の記録が無く違う SHA-256 → 新しい SHA-256 と前回の `issues`・`merged` |
| `effective_completion` | 開き直しの後の完了 | `enabled` の後の完了 | 開き直しの後に完了が無い → None |
| `move_one` | 同じ完了の番号 → 移す | 番号の無い記録が完了の後 → 続ける。前 → 読まない | 排他の内側で番号が違う → `precondition` で止まりファイルは動かない |

## 開き直しで戻す値と keep の比較

満たす決定: 決定 5、不変条件 I6

`keep` は、`ndf progress retry` の `--later keep` である。完了済みの設計と承認を残したまま、要求の工程だけを開き直す（設計書の「`--later keep` で開き直したとき」）。

分け方の理由: 戻す値を求める関数（`restored_issues`）と、事象を組む関数（`restore_draft`）を分ける。`retry` の開き直しと `enable` は、どちらも同じ値を別の事象に結び付けて書くので、値の求め方を 1 か所に置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `restored_issues` | `plugins/ndf/src/ndf/progress/reopening.py` | 新設 | `(v: View, created: Mapping[str, Any]) -> list[int]` | 起点の番号（引き継ぎの起点か作成の時点の `issues`）から、設計承認ゲートで外した番号を古い順に引いた値を返す |
| `restore_draft` | 同上 | 新設 | `(v: View, created: Mapping[str, Any], bound_seq: int, bound_kind: str) -> model.EventDraft` | 戻した値の `outputs_recorded` を、同じ書き込みの `reopened` か `enabled` の番号を payload に載せて組む |
| `replayed_enable` | 同上 | 新設 | `(v: View) -> bool` | 要求の工程の最後の事象が、`enabled` と、それに結び付いた戻した値の `outputs_recorded` の組であり、その後に工程の開始が無いかを返す |
| `approved_target` | 同上 | 新設 | `(v: View) -> Target` | 前回の完了の記録から、その後の設計承認ゲートで外した番号を除いた `issues`・パス・`merged` を返す |
| `keep_reopen` | 同上 | 新設 | `(v: View, done: Target) -> Optional[Reopen]` | `keep` で開き直した要求の工程の完了の対象が `approved_target` と違えば、後の工程を `--later reopen` と同じに開き直す `Reopen` を返す |
| `plan_reopen` | 同上 | 変更 | 変えない | 開き直す工程に要求の工程が入るとき、`restore_draft` を同じ下書きに足す |
| `committed_reopen` | 同上 | 変更 | 変えない | 開き直しの後に別の記録があるかで、再送かどうかを見分ける。戻した値の事象のうち、payload の `bound_seq` がその開き直しを指すものは、この「その後の記録」に数えない |

`Target` は `issues: frozenset[int]`、`paths: frozenset[str]`、`merged: frozenset[tuple[int, frozenset[int]]]` を持つ。

`restore_draft` が `bound_seq` を受ける理由: 事象の番号は追記の時点で決まる。`store.append_events` は、読んだ最後の番号の続きから番号を振るので、組む側が「最後の番号＋並びの位置」で同じ書き込みの `reopened` か `enabled` の番号を求められる。

- `restored_issues`
  - 事後条件: 外した番号がまとめ用の番号なら、その回の記録の `merged` で元の番号へ広げてから引く
- `keep_reopen`
  - 副作用: 無い（承認の取り消しは呼び出し元が `revoke_approvals` で DB に書く前に送る）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `keep_reopen` の後の `revoke_approvals` | GitHub へ送れない | 通信の失敗・権限の不足 | `revoke` が投げる `model.Refused` か `GitHubError` | 何も書かずに止まり、出力を待ちの記録に残す（停止理由は `transient` か `precondition`） | 停止理由と `next` | 打ち直した `next` か `finish` が取り消しからやり直す |
| `restored_issues` | 起点が無い | 記録の欠け | 作成の時点の文脈に `issues` が無い | `internal.InternalError` | 停止理由 `internal` | 記録を直すまで再実行できない |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `keep_reopen` | `issues`・パス・`merged` がすべて同じ | None（完了し、後の工程と承認を残す） |
| `keep_reopen` | どれか 1 つが違う | 要求の工程の次の工程から、進みのある工程を開き直す `Reopen` |
| `keep_reopen` | 開き直しが `keep` でない | 呼ばない（`reopen` は既に後の工程を開き直している） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `restored_issues` | `answering._kept`・`_dropped` | `grep -n "def _kept\|def _dropped" progress/gate/answering.py` | 使えない。今の文脈から外すだけで、起点から求め直さない。外した番号は `_dropped` が書いた事象から読む |
| `keep_reopen` | `plan_reopen` | 読んで確かめた | 使う。次の工程を `later=REOPEN` で渡す |
| `approved_target` | `stages.recorded_outputs` | 読んで確かめた | 使えない。`merged` は `outputs` の外にある |
| `replayed_enable` | `committed_reopen` | 読んで確かめた | 使えない。`reopened` しか見ない |
| `restore_draft` | `stages.outputs_draft` | 読んで確かめた | 使えない。工程の定義の `outputs` に無い `issues` を捨てる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `restored_issues` | A・B → C → 開き直し → A・B | A・B・D → C・D → D を外す → A・B。`--carry` の起点 A・B | 起点が無い → `InternalError` |
| `restore_draft` | `bound_seq` が同じ書き込みの `reopened` | `enabled` に結び付く | — |
| `replayed_enable` | 組の後に開始が無い → 真 | 組の後に開始がある → 偽 | — |
| `approved_target` | C・D の後に D を外す → C | 外した番号が無い | — |
| `keep_reopen` | C → A・B → 開き直す | C→A・B・E→D と C→A・D・E→B → 開き直す | 同じ対象で内容だけ → None |
| `committed_reopen` | 戻した値があっても再送と見分ける | 戻した値の後に別の事象 → 空 | — |

## 所属の照合

満たす決定: 決定 3、設計書の「処理の流れ」の所属の照合

分け方の理由: 照合を入口ごとに書かず、DB を開く共通の入口（`command.with_store`）から呼ぶ。`next`・`work`・`finish`・`check`・`move-requirements` は、どれも `with_store` を通る（`run.main`・`finishing.main`・`gate/entry.py` の `move_parser` の経路）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ensure_same_repo` | `plugins/ndf/src/ndf/progress/repo_guard.py` | 新設 | `(st: store.Store, machine_id: str, cwd: Path) -> None` | ステートマシンの記録の `repo` と、作業場所のリポジトリの識別が違えば断る |
| `repo_id` | 同上 | 移設 | 変えない | `command.py` から移す |
| `machine_repo` | 同上 | 移設 | 変えない | `recover.py` から移す |
| `with_store` | `plugins/ndf/src/ndf/progress/command.py` | 変更 | 変えない | `a.action` が `GUARDED` にあれば、`handler` を呼ぶ前に `ensure_same_repo` を呼ぶ |

- `ensure_same_repo`
  - 事後条件: 本文もファイルも読む前に呼ばれる
  - 副作用: git を 1〜2 回打つ（リモートの名前と URL）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `ensure_same_repo` | リポジトリが違う | 共有の DB で別のリポジトリのスプリントを指した | 識別の比較 | `model.Refused` | `refused`、2 つのリポジトリ | 何も書かない。正しい作業場所で打ち直せる |
| `ensure_same_repo` | 記録に `repo` が無い | 古いステートマシン | `machine_repo` が None | 照合を通す（作成の時点の値が無く、比べられない） | 無し | — |
| `ensure_same_repo` | 識別を求められない | git の外 | `places.PlaceError` | そのまま上げる（今の `repo_id` と同じ） | `precondition` | 作業場所を直して打ち直せる |

記録に `repo` が無いときに通す理由: 断ると、更新の前に作ったステートマシンが流せなくなる（設計書の「文脈と制約」の「NDF の更新より前に作ったステートマシンも、同じ経路で働く」）。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `GUARDED` | 定数 | `plugins/ndf/src/ndf/progress/repo_guard.py` | `{"next", "work", "finish", "check", "move-requirements"}` |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `ensure_same_repo` | 同じリポジトリ → 通る | 記録に `repo` が無い → 通る | 違うリポジトリ → `Refused`。5 つの入口のどれでも、本文とファイルを読む前に断る |

## 入口の呼び出し

満たす決定: 決定 2・3・5、受け入れ条件 6・8・10

分け方の理由: 行数の上限に近い `run.py`・`command.py` には、ほかのモジュールの関数を呼ぶ行だけを置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_finish_stage` | `plugins/ndf/src/ndf/progress/run.py` | 変更 | 変えない | `requirements_stage.end_of_stage` を呼び、事象を書くか、失敗を書くか、待ちの記録を書いて抜ける |
| `advance` | 同上 | 変更 | 変えない | 作業のプロセスを起こす前に `current_wait` を読み、時刻の前なら `waiting_result` を返し、後なら照会だけをやり直す |
| `wait` | 同上 | 変更 | 変えない | 作業のプロセスが止まった後、今の回の待ちの記録があれば `waiting_result` を返す |
| `_prepare_new` | `plugins/ndf/src/ndf/progress/command.py` | 変更 | 変えない | `creation_finish` の置き換えの事象を完了と同じ書き込みに載せ、`--carry` では引き継ぎの起点と `merged` をコピーする |
| `_cmd_new` | 同上 | 変更 | 変えない | `LookupStopped` を受け、ステートマシンを作らずに停止理由と、打ったのと同じ `new` を `next` に載せた結果を返す |
| `_cmd_toggle` | 同上 | 変更 | 変えない | `enable` で要求の工程を有効に戻すとき、`replayed_enable` が真なら何も書かずに成功し、偽なら `restore_draft` を同じ書き込みに足す |
| `_finish_refusal` | `plugins/ndf/src/ndf/progress/gate/finishing.py` | 変更 | 変えない | 完了済みの要求の工程への `finish` は、パスが同じなら通し（`replayed_finish` が扱う）、違えば開き直しを案内して断る |
| `_cmd_finish` | 同上 | 変更 | 変えない | 待ちの記録の判定、`replayed_finish`、`EpochMoved` のやり直し、`keep_reopen` と承認の取り消しを呼ぶ |
| `_cmd_check` | 同上 | 変更 | 変えない | 今の回の待ちの記録があれば GitHub を呼ばずに `waiting_result` を返す |
| `_append_reopen` | 同上 | 変更 | 変えない | 要求の工程を開き直す下書きには、`restore_draft` の事象も入る。再送の判定では、`committed_reopen` と同じ規則でこの事象を数えない |
| `_design_from_merge` | `plugins/ndf/src/ndf/progress/plan/touches.py` | 変更 | 変えない | 設計書を探す番号を `target.row.issues()` から `target.context["issues"]` に変える（文脈に無ければ行の番号） |

`--carry` の引き継ぎの起点の保存先: 作成の書き込みで、要求の工程の行に `outputs_recorded` を 1 つ書き、payload を `{"outputs": {}, "origin": [A, B], "merged": {...}}` にする。`origin` と `merged` は `outputs` の外に置くので、文脈のキーにならない。文脈の定義（`context.schema.json`）に新しいキーを足さずに済む。

- `advance`
  - 副作用: 時刻を過ぎていれば GitHub を読む（作業のプロセスは起こさない）
- `_cmd_finish`
  - 副作用: 承認の取り消しがあれば、DB に書く前に GitHub へ送る（`store.approval_lock` の内側）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `advance` | 待つ間に要求仕様書が直された | 利用者か担当がファイルを書き換えた | `changed_paths` | 照会せず、完了も書かない | `bad_report`、変わったパス、`finish` で渡し直す案内 | 待ちの記録は残り、時刻と回数を引き継ぐ |
| `_cmd_new` | 照会が止まった | `LookupStopped` | `creation_finish` | ステートマシンを作らない | `transient`（`cause.retry_after` は GitHub が示したときだけ）か `precondition`、`next` は同じ `new` | 何も書かないので、打ち直してもステートマシンが二重にできることは無い |
| `_cmd_finish` | 回が 2 回続けて変わった | 開き直しが続いた | `EpochMoved` | 断る | `refused`、打ち直しの案内 | 何も書かない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_finish_stage` | C の 1 本で完了し、文脈の `issues` が C | A・B だけで GitHub を読まない | 照会の停止で工程が失敗にならず、待ちの記録が書かれる |
| `advance` | 時刻の後に照会が通り、出力と終了を 1 回で書く | 時刻の前は作業も照会も起こさない | SHA-256 の違い → `bad_report` |
| `wait` | 待ちの記録 → `transient` と残りの秒と `next` | `precondition` の記録 | — |
| `_cmd_new` | `--requirements` で C → 作成の時点の `issues` は A・B、`show` に `merged` | `--carry` で起点がコピーされる | 停止 → ステートマシンが無い |
| `_cmd_toggle` | `enable` で A・B に戻る | 打ち直し → 何も書かない | — |
| `_cmd_finish`・`_cmd_check` | 待ちの記録の前後の扱い（設計書の「`finish` と `check` の扱い」） | `check` は時刻の後も GitHub を呼ばない | パスの違う出力 → `Refused` |
| `_design_from_merge` | 文脈の C で設計書を探す | 文脈に `issues` が無い → 行の番号 | — |
