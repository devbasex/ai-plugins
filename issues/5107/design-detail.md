# リリースのコマンド: GitHub が認証を断ったとき、GitHub の誤りとして止まり、確かめる token が分かるようにする詳細設計（#5107）

構成と決定は [設計書](design.md) にある。この文書は、関数の置き場所・仕様・異常系・単体テストの観点を決める。<操作>・<印>・<CI の案内> の中身は、設計書の「入出力のコントラクト」の表に従う。<操作> は失敗した API の操作の名前、<印> は HTTP の状態か GraphQL の誤りの種類を示す短い目印（例: `HTTP 401`）、<CI の案内> は CI で確かめる token の出所の案内である。

この文書の語を次のとおり決めておく。

- 「本文」は、GitHub の応答の本文（REST の応答の本文と GraphQL の `message`）を指す。PR の本文ではない
- 「止まり」は、コマンドが処理を中断したときに返す結果（`status: stopped`。止まりの種類 `cause.kind` と終了コードを持つ）である
- 「書き手の案内」は、リリース記録を書く処理とマージする処理が、書き込みに必要な token を利用者へ案内する文である

## モジュールマップ

```text
plugins/ndf/src/ndf/
├── adapters/
│   ├── github_limits.py      誤りの型
│   ├── github_report.py *    誤りと token の出所から、結果に載せる文を作る
│   └── github.py             要求の送り口
└── domains/release/
    ├── github_stops.py *     GitHub の誤りから release-steps の止まりを作る
    └── cli.py                サブコマンドの起動と止まりの出力
```

依存の向き: `github_report` は `github_limits` だけを使う。`github` と `github_queue` が `github_report` を使い、`github_stops` が `github_queue` と `github_report` を使う。逆向きの依存は作らない。

分け方の理由: `github.py`（今 989 行）と `cli.py`（今 988 行）は、行数の上限（1000 行）に近く、足す処理が入らない。そこでこの設計では、文を作る関数の本体を新設の `github_report.py` に置く。設計書は、これらの関数を `adapters/github.py` の名前で呼ぶと決めている。そのため `github.py` は、`github_reason`・`token_hint`・`TOKEN_ENV` を同じ名前で取り込み、呼び出し側には `github.py` の名前として見せる。`github_queue.py` は `github.py` から取り込まれる側なので、`github_report` を直接使って循環を避ける。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/adapters/github_limits.py` | 変更 | 誤りが、応答を含まない文と操作の名前を持つ | 変わらない | `Failure`・`GitHubError` | `local`（新設）、`of`・`failure_of`・`busy_failure` |
| `plugins/ndf/src/ndf/adapters/github_report.py` | 新設 | 結果に載せる理由の文と token の案内を作る | `github_limits` | `github_report` | `rest_operation`・`graphql_operation`・`github_reason`・`token_hint` |
| `plugins/ndf/src/ndf/adapters/github.py` | 変更 | 要求を送る所で、操作の名前を誤りに持たせる | `github_report` ほか | `GitHub` | `_translating`・`graphql`・マージの結果を作る所 |
| `plugins/ndf/src/ndf/adapters/github_queue.py` | 変更 | キューの操作の失敗の文を、本文なしで作る | `github_report` ほか | `github_queue` | `leave_unverified`・`update_ref` |
| `plugins/ndf/src/ndf/adapters/github_actions.py`・`github_rules.py`・`merge_queue.py`、`plugins/ndf/src/ndf/core/release_config.py` | 変更 | NDF が作る誤りを `GitHubError.local` で作る | 変わらない | — | — |
| `plugins/ndf/src/ndf/domains/release/github_stops.py` | 新設 | GitHub の誤りの止まりの種類と理由の文を決める | `github`・`github_queue`・`github_merge`・`result` | `github_stops` | `summary_of`・`stopped_of` |
| `plugins/ndf/src/ndf/domains/release/cli.py` | 変更 | `GitHubError` の止まりを `github_stops` に任せる | `github_stops` ほか | `cli` | `_stopped_of` |
| `plugins/ndf/src/ndf/domains/release/` の `land.py`・`land_outcome.py`・`record.py`・`record_unversioned.py`・`assemble.py`・`notes.py`・`tagging.py`・`trail.py`・`dispatch.py`・`assembled_pulls.py` | 変更 | `GitHubError` を包み直す所と書き手の案内を、共通の文にする | `github`（`github_reason`・`token_hint`）、`tagging` は `github_stops` も | — | 「包み直す所」の表 |
| `.github/workflows/release-cd.yml`・`.github/workflows/ndf-release-reusable.yml` | 変更 | token の出所を宣言する | — | — | — |
| `plugins/ndf/tests/domains/release/test_release_steps_cli.py`・`test_release_approval.py` | 変更 | 止まりの種類と文を確かめる | `release` | — | — |

## 誤りの値

満たす決定: 決定 3、受け入れ条件 3

分け方の理由: 理由の文を本文なしで作るには、誤りが作られた時点で「本文を含まない値」を持つ必要がある。型のある `github_limits` に足す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `GitHubError.local` | `github_limits.py` | 新設 | `local(cls, detail: str, status: int = 0) -> GitHubError`（クラスメソッド。子クラスでは子の型を返す） | NDF 自身が作る誤りを、`detail` を `plain` にも入れて作る |
| `GitHubError.of` | `github_limits.py` | 変更 | 変えない | `Failure.plain` も写す |
| `failure_of`・`busy_failure` | `github_limits.py` | 変更 | 変えない | `failure_of` は、HTTP 200 の GraphQL の一次レート制限に種類 `RATE_LIMITED` を持たせる。`busy_failure`（NDF の中の書き込みの順番待ちで送れなかったときの誤り）は、リクエストの名前（メソッドとパス）を含まない `plain` を持たせる |

### 内部のデータと定数

| 属性 | 型 | 中身 | 入れる所 |
| --- | --- | --- | --- |
| `plain` | `Optional[str]` | 応答を含まない決まった文。NDF が作った誤りだけが持つ | `local`・`busy_failure` |
| `operation` | `str`（既定は空） | <操作> | 要求の送り口 |
| `note` | `str`（既定は空） | 理由の文の後ろに足す、本文を含まない補足 | `leave_unverified` |

`Failure` には `plain: Optional[str] = None` を足す。`str(exc)` の中身は変えない。内部の見分け（`NOTHING_TO_SYNC_TEXT`・`TRANSIENT_PHRASES`）がこれを読むためである。

`GitHubError(...)` を直接作っている所は、`GitHubError.local(...)` に替える。2026-12-07 の時点で、次のファイルにある。

- `github.py`・`github_actions.py`・`github_queue.py`・`github_rules.py`・`merge_queue.py`
- `release/notes.py`・`core/release_config.py`

子の `PermissionUnknown` の `plain` は、利用者の login を含まない決まった文にする。`cli_floor.refuse_old("gh", "gh", GitHubError)` には、`GitHubError.local` を渡す。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `GitHubError.local` | `plain` と `str(exc)` が同じ文になる | 子クラスから呼ぶと子の型になる | — |
| `GitHubError.of` | `plain` が写る | `plain` の無い `Failure` は None のまま | — |
| `failure_of`・`busy_failure` | 一次レート制限が `RATE_LIMITED` を持つ | 順番待ち（`busy_failure`）の `plain` にリクエストの名前（メソッドとパス）が無い | — |

## 理由の文と token の案内

満たす決定: 決定 2、決定 3、受け入れ条件 2、3

分け方の理由: 結果に載せる文を作る規則を 1 つのモジュールに集める。ここで本文と秘密を落とせば、呼ぶ側は気にしなくてよい。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `rest_operation` | `github_report.py` | 新設 | `rest_operation(method: str, path: str) -> str` | REST の <操作>（パスのひな形）を作る |
| `graphql_operation` | `github_report.py` | 新設 | `graphql_operation(query: str) -> str` | GraphQL の <操作>（`query` か `mutation` と、あれば照会の名前）を作る |
| `github_reason` | `github_report.py` | 新設 | `github_reason(exc: GitHubError) -> str` | `<操作>・<印>` と `note` を返す。`plain` があれば `plain` と `note` だけを返す |
| `token_hint` | `github_report.py` | 新設 | `token_hint(user_only: bool = False) -> str` | `NDF_TOKEN_SOURCE` を確かめ、<CI の案内> を返す。`user_only` なら `github.token` を外した文にする |

`rest_operation` の事後条件: クエリ文字列を含まない。`/repos/<owner>/<repo>` は `/repos/{owner}/{repo}`、数字だけの部分は `{number}` になる。残りの部分は、NDF が決めた API の語の一覧（`pulls`・`git`・`refs` など、NDF が呼ぶ API のパスに出る語。`rest_operation` と同じ `github_report.py` に定数で持つ）にあるものだけを残し、ほかは `{name}` にする。ブランチ名・ファイル名・利用者名を結果に出さないためである。

`github_reason` の事後条件: `str(exc)`・`exc.reasons` と、設計書の決定 3 の GraphQL の誤りの種類の一覧（`FORBIDDEN`・`INSUFFICIENT_SCOPES`・`NOT_FOUND`・`RATE_LIMITED`）の外の `exc.types` を含まない。<印> は設計書の「入出力のコントラクト」の <印> の表の上の行から順に当てはめて決める。

`token_hint` の事後条件: 返す文は、`GH_TOKEN`・`GITHUB_TOKEN` の値を含まない。

### 異常系の処理

4 つの関数は例外を送出しない。`token_hint` は、`NDF_TOKEN_SOURCE` が無いか形に合わないときに、値を載せない決まった案内を返す。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `GitHubError.local` | `GitHubError.of`・`__init__` | `github_limits.py` を読んだ | `of` は応答を写した `Failure` から作るメソッドで、NDF が作る文と区別できない。作るメソッドを分ける |
| `rest_operation` | `_translating` に渡す名前 `f"{method} {path}"` | `github.py` を読んだ | 実際のリポジトリ名・ブランチ名・クエリを含むので、結果には使えない |
| `graphql_operation` | 定数 `GRAPHQL` | `github.py` を読んだ | `query` と `mutation` を区別しないので、そのままは使えない |
| `github_reason` | `failure_kind` | `github_queue.py` を読んだ | 種類を分ける関数で、文は作らない |
| `token_hint` | `record.py`・`land.py` の案内の文、`TOKEN_ENV` | `grep -rn "NDF_RELEASE_TOKEN" src` | 秘密の名前を文字列で書いた案内が 2 か所にあるだけで、共通の関数は無い。`TOKEN_ENV` は `github_report` へ移して使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `rest_operation` | `GET /repos/{owner}/{repo}/pulls/{number}` になる | クエリ付き、`/` を含むブランチ名、リポジトリの外のパス | — |
| `graphql_operation` | 名前付きの `mutation` | 名前の無い `query` | — |
| `github_reason` | HTTP 401 の印 | 二次レート制限、決まった種類が複数、種類が決定 3 の一覧の外だけ、`plain`、`unreached`（要求が GitHub へ届かなかった誤り）、`note` | 本文と未知の種類に偽の秘密を入れても現れない |
| `token_hint` | `NDF_TOKEN_SOURCE` が `secrets.X \|\| github.token` なら、`secrets.X（無ければ github.token）` を含む案内になる | 未設定、`user_only` で秘密が残る場合と残らない場合 | 形に合わない値、受けた token を含む値が現れない |

## 要求の送り口

満たす決定: 決定 3

分け方の理由: 操作の名前を知っているのは、要求を送る所だけである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_translating` | `github.py` | 変更 | `_translating(label: str, detail_body: bool = False, gate: Optional[write_gate.WriteGate] = None, operation: str = "")` | 送出する `GitHubError` に `operation` を持たせる。`plain` のある誤りには持たせない |

`_translating` を呼ぶ REST の 3 か所は `rest_operation` の値を、`graphql` は `graphql_operation` の値を渡す。`github.py` がマージの結果（`MergeOutcome`）の説明に入れている `str(exc)` は、`github_reason` に替える。この説明は `ndf ci merge` の出力にも出る。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_translating` | 要求が失敗した | GitHub の拒否・不達・順番待ち | これまでと同じ | これまでと同じく `GitHubError` を送出する | 呼んだ側の止まりで決まる | 変わらない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_translating` | REST と GraphQL の誤りが `operation` を持つ | `plain` のある誤りは `operation` が空のまま | — |

## release-steps の止まり

満たす決定: 決定 1、決定 3、受け入れ条件 1、2、4、5、6

分け方の理由: 止まりの種類と理由の文は、`cli.py` の `_stopped_of` だけでなく、`tagging.py` のリリースを公開する処理（`PublishStopped`）も使う。`cli.py` を取り込まずに済むモジュールに置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `summary_of` | `github_stops.py` | 新設 | `summary_of(exc: GitHubError) -> str` | 権限の不足なら案内の文、ほかは「GitHub の誤りで止まった（…）」を作る。待ちの目安があれば秒を足す |
| `stopped_of` | `github_stops.py` | 新設 | `stopped_of(tool: str, exc: GitHubError, command: Optional[str]) -> dict` | 止まりの結果を作る。理由は `summary_of`、`retry_after` は誤りの値 |
| `_stopped_of` | `cli.py` | 変更 | 変えない | `PairMoved` を先に扱うのはこれまでどおりで、ほかの `GitHubError` は `stopped_of` に任せる |

### 分岐の条件と結果

上から順に見る。権限の不足は `github_queue.failure_kind` が `github_merge.PERMISSION` を返すことである。種類ごとの終了コードと回し先は、結果の約束（`contracts/causes/`）が決める。権限の不足のほかの行は、これまでの分け方をそのまま残す。`assemble` と `notes` がどの GitHub の誤りでも `github` になるのは、これまでと同じである（設計書の決定 1 の代償）。

| 条件 | 種類 | 終了コード |
| --- | --- | --- |
| `PairMoved` | `refused`（これまでと同じ） | 1 |
| 権限の不足 | `github` | 1 |
| サブコマンドが `assemble` か `notes` | `github` | 1 |
| `retry_after` がある | `infra_wait` | 75 |
| ほか | `unknown` | 1 |

### 異常系の処理

2 つの新設関数は結果を作るだけで、例外を送出せず、副作用も持たない。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `summary_of` | `land_outcome.sync_stop` | `land_outcome.py` を読んだ | マージの後処理だけの文と、種類 `precondition` を作るので使えない。見分けの `failure_kind` は共通で使う |
| `stopped_of` | `_stopped_of`・`result.stopped` | `cli.py` を読んだ | これまでの `_stopped_of` の `GitHubError` の分岐を移す。結果の形は `result.stopped` を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `summary_of` | 401 の案内に `HTTP 401` と `GH_TOKEN` がある | 待ちの目安のある上限の文 | 本文の偽の秘密が現れない |
| `stopped_of` | 401 はどのサブコマンドでも `github` | 上限の 403 は `infra_wait`、`assemble` の 404 は `github`、`approval-check` の 404 は `unknown` | — |

## 包み直す所と書き手の案内

満たす決定: 決定 2、決定 3

分け方の理由: 新しいモジュールは作らず、`GitHubError` を文へ変えている所を、その場で `github_reason` に替える。止まりの種類と再試行の目安は変えない。

### 包み直す所

2026-12-07 に `GitHubError` を受ける `except` 節を調べた結果である。設計書の決定 3 が挙げる所のほかにも、同じ形があった。見つけた所は `notes.py`・`tagging.py`・`trail.py`・`dispatch.py`・`assembled_pulls.py`・`github_queue.py`・`github.py` である。

| ファイル | 所 | 替える中身 |
| --- | --- | --- |
| `land_outcome.py` | `sync_stop`、`unconfirmed_note` | `github_reason` |
| `land.py` | `_resume_merged`・`_record_release`・`_finish` の記録の失敗 | `GitHubError` の分だけ `github_reason`。`NOTHING_TO_SYNC_TEXT` の見分けは `str(exc)` のまま |
| `land.py`・`record.py` | `require_trusted_writer` と同じ内容の案内 | 「write 以上の権限を持つ利用者の token」を残し、`secrets.NDF_RELEASE_TOKEN` を `token_hint(user_only=True)` に替える |
| `assemble.py` | PR を作った後の照会の失敗（`BodyUnwritten`） | `github_reason` |
| `notes.py` | `BodyUnwritten` | `github_reason` |
| `record_unversioned.py` | 照会の失敗の `RecordError`、`CommentLeft` | `github_reason`。`CommentLeft` は組んだ文を `plain` にも入れる |
| `tagging.py` | `PublishStopped` の 2 か所 | `github_stops.summary_of` |
| `trail.py`・`dispatch.py`・`assembled_pulls.py` | 誤りを文へ入れる所 | `github_reason` |
| `github_queue.py` | `leave_unverified`、`update_ref` の戻り値 | `leave_unverified` は `exc.note` にも本文なしの補足を足す。`update_ref` は `github_reason` を返す |

`github.py` と `github_queue.py` は `ndf ci merge` も使うので、そのコマンドの失敗の文からも本文が無くなる。

### 異常系の処理

どの所も、失敗の扱い（送出する型・止まりの種類・後始末）は変えない。変わるのは文だけである。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 上の表の経路 | 結果に <操作> と <印> がある | 記録の失敗が `GitHubError` でないときは、これまでの文のまま | 本文の偽の秘密が、結果 JSON と標準出力に現れない |
| `require_trusted_writer` | 案内に宣言した秘密が出る | 宣言が `github.token` だけなら、利用者の token を割り当てる案内になる | — |

## ワークフローの宣言

満たす決定: 決定 2

分け方の理由: 出所はステップごとに違うので、`GH_TOKEN` と同じ `env` に置く。

`NDF_TOKEN_SOURCE` は `${{ }}` で囲まない文字列で書く。囲むと、GitHub Actions が秘密の値を展開して入れてしまうためである（設計書の決定 2）。どのステップに何を書くかは、設計書の決定 2 のとおりである。
