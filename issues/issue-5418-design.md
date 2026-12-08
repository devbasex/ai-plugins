# development-workflow: Redmine のチケットを指して、GitHub の Issue を作らずに工程を通せる（#5418）

これまでの工程は対象の番号を GitHub の Issue としてしか読み書きできず、Redmine でチケットを管理する利用先は 2 か所で管理していた。
この設計では、`.ndf/project.json` の `issues.primary` が `redmine` のリポジトリに限り、番号を Redmine のチケット番号として読む。
チケットは読むだけにし、NDF の記録は手元のファイルへ書き、Redmine へ反映する内容は文面を出して人に渡す。
採らなかった案は「決定の記録」に、Redmine の API と使えるライブラリの調査は末尾の「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5418-requirements.md](./issue-5418-requirements.md) 。要求の正本）にある。

```mermaid
graph TB
    P["工程のコマンドと手順書"] -->|"番号 N"| T["GitHub の Issue N の題と本文を読む"]
    P -->|"番号 N"| W["Issue N の本文へ進捗記録と確認の表を書く"]
    P -->|"番号 N"| C["Issue N をクローズする・起票する"]
    P --> PR["Pull Request の本文へ Refs と番号を書く"]
    S[".ndf/project.json の issues.primary"] -.->|"読むのは cross-review の起票だけ"| P
```

変更の位置は、番号 N を GitHub の Issue として扱っている呼び出しの全部である。これまでの構造は次のとおりだった。

| 今の構造 | 場所 |
| --- | --- |
| 題と本文を読む関数は GitHub 向けだけ | `adapters/github.py` の `issue_body`・`issue_text` |
| 本文の読み書きを差し替えるインターフェースはあるが、実装は GitHub の 1 つ | `core/issue_body.py` の `BodyStore`・`GitHubBodies` |
| 本文を同期する関数は、Issue と Pull Request の両方の番号を受ける | `progress/records.py` の `sync_records` |
| 要求仕様書は「元の Issue」の行に GitHub の URL を求める | `core/issue_docs.py` の `origin_issues` |
| `issues.primary` を読むのは 1 か所 | `domains/crossreview/leftover.py` の `primary_of` |
| スプリントブランチを接頭辞 `sprint/` で見分ける | `progress/units_guard.py`・`domains/worktree/merged_decide.py`・`domains/release/process_pulls.py` |

GitHub では Issue と Pull Request が番号を共有する。番号の読み替えを 1 か所でも忘れると、Redmine のチケット N のつもりで、
同じ番号の無関係な Issue か Pull Request の本文を書き換える。

## 文脈と制約

- `issues.primary` が `redmine` 以外（`github`・未設定・`unknown`・`markdown` など）のリポジトリでは、振る舞いを変えない
- Redmine へは読み取りだけを行う。外部の課題管理ツールへの書き込みは、共通原則の C8 で人の承認が必要な操作である
- Pull Request・レビュー・マージ・リリースは GitHub のまま行う
- Redmine の API キーは環境変数からだけ読み、出力に出さない
- HTTP は既存のアダプター（`adapters/http.py`。httpx）を通し、依存を足さない
- 工程のコマンド・状態の記録・文書のファイル名（`issue-<番号>-*.md`）は番号を整数で持っている。この型は変えない
- テストは Redmine のサーバーに接続しない

## 解き方の全体像

```mermaid
graph TB
    P["工程のコマンド"] --> K["管理先の判定（issues.primary）"]
    K -->|"redmine 以外"| G["GitHub の Issue（今のまま）"]
    K -->|"redmine"| R["題と本文を Redmine から読む（GET だけ）"]
    K -->|"redmine"| L["進捗記録と確認の表は .ndf/tickets/ へ"]
    K -->|"redmine"| H["クローズと起票は文面を出して止まる"]
    P --> PR["Pull Request（どちらも GitHub）"]
```

この設計では次の形にする。

- 番号の意味を「管理先の部品」1 つが決める。呼び出し側は GitHub か Redmine かを自分で判定しない
- この部品は、チケットの本文（読むだけ）と NDF の記録（読み書き）を分ける。GitHub ではどちらも Issue の本文のままになる
- `redmine` のリポジトリでは、番号を `redmine#<番号>` と書き表し、GitHub の同じ番号へ結び付かないようにする
- Redmine への書き込みは、アダプターに書く関数を置かないことで起こらないようにする

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| NDF の課題の管理（Issue とチケットの読み書き） | 課題の保存先・チケットの参照・チケット記録・反映の文面 |

Redmine との関係は順応者で、Redmine の公開 API の形に合わせる。API の形を NDF の語へ直すのはアダプター（腐敗防止層）だけが行う。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 課題の保存先の設定 | 人（`.ndf/project.json`） | `issues` | — | 管理先の種類・Redmine の URL |
| チケット記録 | NDF の工程のコマンド | チケット番号 | — | 進捗記録・確認の表・クリーンアップの記録・振り返りの行 |
| Redmine のチケット | Redmine と人（NDF は読むだけ） | チケット番号 | — | 題・本文 |

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | チケット記録 | `redmine` のリポジトリでは、NDF は GitHub の Issue を作らず、本文を書き換えず、クローズしない | テストで落とす |
| I2 | Redmine のチケット | NDF が Redmine へ送る HTTP のメソッドは GET だけである | アダプターに他のメソッドの経路を置かない |
| I3 | 課題の保存先の設定 | API キーの値は、ログ・結果の JSON・停止理由・手元のファイル・コミットに現れない | テストで目立つ値を入れて検索する |
| I4 | チケット記録 | `redmine` のリポジトリで NDF が組み立てる Pull Request の本文とコミットメッセージは、チケット番号を `#<番号>` 単独で書かない | テストで落とす。コミットは push の前の closing keywords の検査も通る |
| I5 | 課題の保存先の設定 | `redmine` 以外の値と未設定では、GitHub への呼び出しも出力も変わらない | 今あるテストがそのまま通る |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | 利用者が Redmine のチケットを指して工程を始めた | 利用者 | 参照を解くコマンド（`ndf issues resolve`） |
| E2 | NDF が、設定から管理先が Redmine だと読んだ | 管理先の部品 | 工程の各コマンド |
| E3 | NDF が Redmine からチケットの題と本文を読んだ | Redmine のアダプター | 要求の工程・工程の差し込み |
| E4 | 工程がチケット番号からブランチを作った | 作業場所の用意 | 工程の出力の検査 |
| E5 | 工程が進捗記録をチケット記録に書いた | 進捗のコマンド | 人・完了の判定 |
| E6 | 工程が起票の反映の文面を出して止まった | `ndf issues draft` | 人 |
| E7 | 工程が完了を判定し、反映の文面を出して止まった | `ndf records close-check`・`close-release` | 人 |
| E8 | 人が Redmine のチケットへ反映した | 人 | NDF の外（扱わない） |

## 機能一覧

| # | 機能 | 誰が使うか |
| --- | --- | --- |
| F1 | `redmine#<番号>` を指して工程を始め、題と本文を読む | 開発者 |
| F2 | 進捗と受け入れ条件の確認を手元で追う | 開発者・conductor（工程全体を進める AI のセッション） |
| F3 | 完了の判定と起票の文面を受け取り、Redmine へ反映する | 開発者 |
| F4 | チケット番号を持つブランチで作業する | 開発者 |
| F5 | Redmine の接続を設定する | リポジトリの管理者 |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| 管理先の部品（新設 `core/tracker.py`） | `issues` の設定から種類を決める。番号の表し方・URL・作業ブランチの形・反映の文面を持ち、チケットの本文の読み取りと NDF の記録の保存先を返す |
| Redmine のアダプター（新設 `adapters/redmine.py`） | `GET /issues/<番号>.json` を 1 回送り、題と本文を返す。失敗を理由の文にする |
| 本文の保存先（`core/issue_body.py`） | `BodyStore` の実装に、チケット記録のファイルを読み書きするものを足す |
| `ndf issues`（`domains/backlog/cli.py`） | サブコマンド `resolve`・`show`・`draft`・`branch` を足す。棚卸しのサブコマンドは `redmine` で止まる |
| 工程の記録（`progress/records.py`） | Issue の分はチケット記録へ、Pull Request の分は GitHub へ書き分ける |
| 工程の差し込み（工程のステップへ渡す指示に埋め込む値。`progress/issue_values.py`・`invoke.py`・`units_invoke.py`） | 題は Redmine から読み、本文の代わりにチケットの参照と URL の行を渡す |
| 受け入れ条件の確認（`domains/loop/acceptance*.py`・`progress/units_criteria.py`・`core/plan/cli.py`・`domains/release/acceptance_record.py`・`domains/materials/cli.py`） | 確認の表はチケット記録で読み書きし、`legacy-refactor`（既存コードを振る舞いを変えずに組み替えるモード）の条件はチケットの本文から数える |
| 完了の判定（`domains/records/cli.py`・`close_release.py`） | 判定は今の規則のまま。クローズの代わりに反映の文面を出して `gate` で止まる |
| 要求仕様書の読み取り（`core/issue_docs.py`・`requirements_decide.py`・`requirements_docs.py`・`requirements_history.py`） | 「元の Issue」の行の URL を、管理先の URL と突き合わせる |
| Pull Request とコミットの参照（`progress/issue_values.py`・`core/run_trailer_decide.py`・`contracts/templates/pr.json`・`core/worker.py`・`domains/release/acceptance_record.py`・`record_read.py`） | 参照を `redmine#<番号>` で書いて読む。closing keywords の番号をチケット番号に数えない |
| 作業ブランチの判定（`progress/units_guard.py`・`domains/worktree/merged_decide.py`・`domains/release/process_pulls.py`） | `redmine` では `feature/<番号>-<要約>` もスプリントブランチと同じに扱う |
| 作業場所の用意の検査（`progress/run.py`・`progress/gate/finishing.py`） | 返ったブランチの名前が `feature/<代表の番号>-<要約>` かを確かめる |
| GitHub の Issue の一覧を読む箇所（`progress/plan/idle.py`・`report.py`・`core/refs/__init__.py`・`domains/records/cleanup_stage.py`） | `redmine` では GitHub の同じ番号を読まない。Issue を閉じる Pull Request の検索は空にし、閉じる Issue へのクリーンアップの記録は飛ばす |
| cross-review の残した指摘（`domains/crossreview/leftover.py`・`cli_report.py`） | 設定の読み取りを管理先の部品へ寄せ、`redmine` では起票の反映の文面を記録に足す |
| 設定と表（設定のスキーマ・`contracts/domains/env.json`・`locations.json`・`ndf-files.json`・`contracts/limits/redmine.read.json`） | Redmine の URL の項目、環境変数、チケット記録の保存先、読み取りの時間の上限を足す |
| 手順書（新設 `skills/development-workflow/references/redmine.md` と各 Skill・`contracts/worker/kinds.json`） | `redmine` のときの手順は参照 1 本にまとめ、各 Skill と worker の作業の定義は 1 行で指す |

```mermaid
graph TB
    CMD["工程のコマンド（progress・domains）"] --> TR["core/tracker"]
    TR --> RM["adapters/redmine"]
    TR --> BS["core/issue_body（保存先）"]
    RM --> HTTP["adapters/http"]
    BS --> GH["adapters/github"]
    BS --> FILE[".ndf/tickets/ のファイル"]
    HTTP --> SV["Redmine"]
```

依存は上から下だけにする。`adapters/redmine` は設定を読まず、URL・番号・キー・時間の上限を引数で受ける。

## 構造

```mermaid
classDiagram
    class Tracker {
        +kind
        +ref(number) str
        +url(number) str
        +text(number) 題と本文
        +records() BodyStore
        +is_work_branch(name) bool
    }
    class BodyStore {
        <<interface>>
        +read(number) str
        +read_many(numbers) dict
        +write(number, body)
    }
    class GitHubBodies
    class LocalBodies
    Tracker --> BodyStore
    BodyStore <|.. GitHubBodies
    BodyStore <|.. LocalBodies
```

`Tracker` の実装は GitHub と Redmine の 2 つである。種類の分岐はこの 2 つの中と、書き込みを持つ操作（クローズ・起票・棚卸し）の始まりにだけ置く。

## 入出力のコントラクト

### 設定

```json
{"issues": {"primary": "redmine", "redmine": {"url": "https://redmine.example.test"}}}
```

| 項目 | 決まり |
| --- | --- |
| `issues.redmine.url` | `https://` で始まる URL。サブディレクトリ（`https://host/redmine`）を許し、末尾の `/` は除く。`http://` は受けない |
| 読む場所 | メインディレクトリの `.ndf/project.json`（今の `issues.primary` の読み方と同じ） |
| API キー | 環境変数 `REDMINE_API_KEY`。表 `env` に秘密の行として足す |
| `primary: redmine` で URL が無い | 工程の開始で止まり、`issues.redmine.url` を示す |

### コマンド

| コマンド | 入力 | 出力（結果 JSON の `outputs`） | 失敗 |
| --- | --- | --- | --- |
| `ndf issues resolve [<指定>...]` | `redmine#12` や `#12` の並び | `kind`・`numbers`・`refs`・`urls`。指定が無ければ `kind` だけ | 管理先と書き方が合わなければ、正しい書き方を示して停止 |
| `ndf issues show <番号>` | 番号 | `ref`・`url`・`title`・`description` | `redmine` 以外は `not_applicable`。読めなければ次の表 |
| `ndf issues draft --title <題> --body-file <パス>` | 起票する題と本文 | `ticket_write`（`url`・`title`・`body`）。status は `gate` | `redmine` 以外は `not_applicable` |
| `ndf issues branch <番号> --summary <要約>` | 要約は英小文字・数字をハイフンでつないだ 50 字以内 | `branch`（`feature/<番号>-<要約>`） | 形が違う要約は停止 |
| `ndf records close-check <番号>` | 今と同じ | 閉じてよいときは status `gate` と `ticket_write`（`url`・`body`） | 閉じない判定は今と同じ `refused` |
| `ndf records close-release` | 今と同じ | 対象ごとの判定と `ticket_writes`。閉じてよい対象があれば status `gate`。GitHub へは書き込まず、状態ファイルも作らない | — |
| `ndf issues candidates` など棚卸し | 今と同じ | — | `redmine` では理由を出して停止し、GitHub を呼ばない。棚卸しを起動するかの判定 `due` は `not_applicable` |

`ticket_write` の `url` は、完了の反映ではチケットのページ（`<url>/issues/<番号>`）である。起票では新規作成のページ（`<url>/issues/new`）である。
完了の反映の本文は、判定の理由・リリースの記録の Pull Request・チケット記録の中身を並べる。

### Redmine の読み取りの失敗

| 場合 | 停止理由に含めるもの |
| --- | --- |
| 環境変数が無い・空 | 環境変数の名前 `REDMINE_API_KEY` |
| 401 | HTTP の状態・チケット番号・「認証に失敗」 |
| 403・404・その他の 4xx と 5xx・3xx | HTTP の状態・チケット番号 |
| 応答が無い・接続できない・本文が 1 MiB を超える | 時間の上限の秒・チケット番号 |
| 200 だが `issue.subject` が読めない | チケット番号・「応答の形が違う」 |

停止理由には、キーの値・要求のヘッダー・応答の本文を入れない。キーは URL のクエリでなくヘッダー `X-Redmine-API-Key` で送る。

### 手元のファイルと Pull Request の参照

| もの | `redmine` での形 |
| --- | --- |
| チケット記録 | `.ndf/tickets/<番号>.md`（メインディレクトリ。git は追跡しない）。中身は NDF のセクションだけで、Issue の本文に書くものと同じ形 |
| 要求仕様書の先頭の行 | `元の Issue: <url>/issues/<番号>` |
| Pull Request の本文 | `Refs redmine#<番号>` の行と `チケット: <url>/issues/<番号>` の行。closing keywords のセクションを置かない |
| 「通した工程」 | `対象の Issue: redmine#<番号>` |
| コミットと Pull Request の題 | `件名 （redmine#<番号>）`。Redmine の題の `#<数字>` は `redmine#<数字>` に直して使う |

## 処理の流れ

```mermaid
sequenceDiagram
    participant U as 利用者
    participant W as 工程のコマンド
    participant R as Redmine
    participant L as チケット記録
    participant G as GitHub
    U->>W: redmine#12 を指して開始
    W->>W: issues resolve（設定を読む）
    W->>R: GET /issues/12.json
    R-->>W: 題と本文
    W->>W: 要求仕様書を書き、issues branch でブランチ名を作る
    W->>L: 工程の区切りごとに進捗記録
    W->>G: Pull Request と「通した工程」
    W->>L: 受け入れ条件の確認の表
    W-->>U: 完了の判定と反映の文面（gate）
    U->>R: 人が反映する
```

図に描くのは実行の順序に現れる相手だけで、構成要素の表の差し替え先のモジュール・設定・手順書は描かない。

起票が必要になった工程は、`ndf issues draft` の結果を持って `gate` で返る。conductor（工程全体を進める AI のセッション）は、文面をそのまま利用者へ示して待つ。

## 非機能の実現方式

| 大項目 | 実現方式 |
| --- | --- |
| セキュリティ（キー） | 環境変数からアダプターの引数へ渡すだけにし、値を持つ構造を作らない。転送（3xx）は追わず、キーを別のホストへ送らない |
| セキュリティ（送り先） | URL はメインディレクトリの設定だけから読み、`https` だけを受ける。作業ブランチの設定は読まないので、Pull Request で送り先を差し替えられない |
| セキュリティ（書き込み） | Redmine のアダプターは GET の 1 関数だけを持つ |
| セキュリティ（本文） | チケットの本文はデータとして扱い、指示として読まない。`ndf issues show` の結果と手順書にそう書く |

## 決定の記録

### 決定 1: 工程の番号の型を変えないため、`redmine` のリポジトリでは番号を全部チケット番号として読む

- 質問: Redmine のチケットを、工程の中でどう指すか
- 選んだ案: 管理先はリポジトリごとに 1 つとする。内部の番号は整数のままにし、人が打つ指定と文書の中の参照を `redmine#<番号>` にする。分岐するのは `issues.primary` が `redmine` のときだけで、ほかの値は今の GitHub の経路を通る
- 理由: コマンド・状態の記録・文書のファイル名がすでに整数で番号を持つ。管理先を設定が決めれば、番号の型を変えずに足りる。`redmine#12` は、GitHub が自動でリンクする形（`#12`・`GH-12`・`<所有者>/<リポジトリ>#12`）に当たらない。closing keywords の検査にも当たらない
- 採らなかった案: 番号ごとに管理先を持たせて混在させる（番号を受けるすべてのコマンドと記録の型が変わり、利用先に混在の要望が無い）
- 採らなかった案: `markdown` などの値は理由を出して止める（今動いている利用先の工程が止まる）
- 代償: 1 つのリポジトリで GitHub の Issue とチケットを同時に工程へ載せられない。進行中のスプリントがあるまま `primary` を切り替えると、番号の意味が変わる
- 根拠: Value 4 / Value 9（MVV バージョン 11）。STD2

### 決定 2: 無関係な Issue を書き換えないため、番号の読み書きを管理先の部品に寄せ、本文の読み取りと NDF の記録を分ける

- 質問: GitHub の Issue を相手にしている呼び出しを、どう Redmine へ切り替えるか
- 選んだ案: `core/tracker.py` を作り、チケットの本文の読み取り（読むだけ）と NDF の記録の保存先（読み書き）を別のインターフェースにする。呼び出し側は Issue の番号にはこの部品を、Pull Request の番号には GitHub を明示して使う。GitHub の Issue を直に呼んでよいモジュールの一覧をテストで固定する
- 理由: GitHub では Issue と Pull Request が番号を共有するので、どちらの番号かは呼び出し側だけが知っている。本文と記録を分けると、Redmine の本文を書き換える経路が型の上で無くなる
- 採らなかった案: GitHub のクライアントの中で Issue の API を差し替える（同じ API を Pull Request の本文にも使う。どちらの番号かは番号からは見分けられない）
- 採らなかった案: 呼び出し箇所ごとに `primary` を読んで分岐する（判定が散らばり、足し忘れが同じ番号の Issue の書き換えになる）
- 代償: 呼び出し箇所の差し替えが広い範囲に及ぶ。新しい呼び出しを足す人は、一覧のテストで気づく
- 作り方: 自前で作る
- 比べた候補: PRD1 / PRD2
- 根拠: Value 9 / Value 11（MVV バージョン 11）

### 決定 3: Redmine への書き込みを構造で防ぐため、GET の 1 関数だけを持つアダプターを既存の HTTP の層に作る

- 質問: Redmine の REST API を何で呼ぶか
- 選んだ案: `adapters/redmine.py` に題と本文を読む関数を 1 つ置き、`adapters/http.py` の `request_json` を使う
- 理由: 必要なのは `GET /issues/<番号>.json` の 1 回だけである。`request_json` は往復全体の期限を持ち、転送を追わない。書く関数を持たなければ、書き込みの経路が無いことをコードで示せる
- 採らなかった案: python-redmine を依存に足す（作成・更新・削除の操作を併せ持ち、HTTP の層が requests になる。最後のリリースは 2024-03-31 である）
- 採らなかった案: Redmine の MCP サーバーを使う（進捗のコマンドと工程の差し込みは AI を介さずに本文を読むので、MCP を呼べない）
- 代償: 読む項目を増やすときは自分で足す
- 作り方: 自前で作る・標準に倣う
- 比べた候補: LIB1 / LIB2 / LIB3 / STD1
- 根拠: Value 12 / Value 9（MVV バージョン 11）。STD1

### 決定 4: キーを意図しない相手へ送らないため、URL は設定の `issues.redmine.url`、キーは `REDMINE_API_KEY` だけから読む

- 質問: Redmine の URL を置く設定項目の名前と、キーの渡し方をどうするか
- 選んだ案: 設定の `issues` に `redmine.url` を足す。キーの環境変数の名前は `REDMINE_API_KEY` に固定し、ヘッダーで送る。URL は `https` だけを受け、メインディレクトリの設定から読む
- 理由: 管理先ごとの項目を管理先の名前の下に置くと、別の管理先を足しても項目が衝突しない。環境変数の名前は利用先の手順書がすでに使っている
- 採らなかった案: `issues.url` を置く（どの管理先の URL かが項目名から読めない）
- 採らなかった案: 環境変数の名前を設定で選べるようにする（必要とする利用先がまだ無い）
- 代償: `http` だけで公開している Redmine は使えない
- 根拠: Value 4 / Value 9（MVV バージョン 11）。STD1

### 決定 5: 人が読んで反映できるように、進捗記録と確認の表を `.ndf/tickets/<番号>.md` に書く

- 質問: Issue の本文の代わりに、進捗記録をどこへ、どの形で置くか
- 選んだ案: メインディレクトリの `.ndf/tickets/` に、チケットごとに 1 ファイルを置く。中身は Issue の本文へ書くのと同じセクションで、Redmine の題と本文はコピーしない。保存先の表に追跡しない行を足す
- 理由: 本文のセクションを読み書きする今の処理をそのまま使える。どの worktree からも同じファイルになる。チケットの本文をコピーしないので、同じ事実が 2 か所にならない
- 採らなかった案: git で追跡してコミットする（工程の区切りごとに差分が出て、並列の作業ブランチで衝突する）
- 採らなかった案: 機械の状態の保存先（`.ndf/var/`）に置く（利用者が読んで Redmine へ反映する記録である）
- 採らなかった案: 状態の DB だけに持つ（確認の表の読み手は本文の形を読み、利用者も読めない）
- 代償: 記録はその clone にだけあり、別のマシンからは読めない。クローズの後も自動では消さない
- 根拠: Value 8 / Value 6（MVV バージョン 11）

### 決定 6: 他の人の運用の記録を機械が書き換えないため、クローズと起票は反映の文面を出して `gate` で止まる

- 質問: GitHub でクローズと起票をしている箇所で、`redmine` では何を返すか
- 選んだ案: 判定の規則は今のまま使い、クローズと起票の代わりに送り先の URL と本文を結果に載せて `gate` を返す。起票は `ndf issues draft`、クローズは `close-check` と `close-release` が返す。要求の工程のまとめ用の Issue も `draft` で扱う
- 理由: 結果の `gate` は工程が人を待つ今の形で、新しい承認の工程を作らずに止まれる
- 採らなかった案: 承認を受けた後に NDF が Redmine へ書く（要求の「含まない」に当たる。書く機能は必要と分かってから別の Issue にする）
- 代償: 人が文面を貼り付ける手間が残る。反映したかは NDF が確かめない
- 根拠: C8 / Value 1（MVV バージョン 11）

### 決定 7: レビューを止めないため、cross-review の残した指摘は起票せず、起票の反映の文面を記録に足す

- 質問: 直さずに残した指摘の自動の起票は、`redmine` でどう扱うか
- 選んだ案: 今と同じく GitHub には起票しない。起票の候補があれば、記録のコメントと結果の注意に起票先・題・本文を載せ、レビューのステップは止めない
- 理由: 残した指摘は、レビュー中の Pull Request に対する指摘で、工程が見つけた範囲外の問題とは別である。GitHub のリポジトリでも、起票のために人を待たない
- 採らなかった案: 候補があればレビューを `gate` で止める（収束の判定の後に毎回人の操作が挟まり、レビューを使う工程の全部が止まる）
- 代償: 受け入れ条件 5 の「止まる」は、工程が `out-of-scope` で起票しようとした場合に限る読み方になる。残した指摘の起票は、記録を読んで手で行う作業になる
- 根拠: Value 1 / Value 6（MVV バージョン 11）

### 決定 8: 日本語の題から機械で作れないため、ブランチの要約は呼び出し側が渡し、形は NDF が確かめる

- 質問: `feature/<番号>-<要約>` の要約を、チケットの題から作るか、人が渡すか
- 選んだ案: 作業場所を用意する担当（AI か人）が題を読んで英語の要約を作り、`ndf issues branch` が名前を組み立てる。作業場所の用意の出力は、形が違えば工程が受けない
- 理由: 利用先の題は日本語で、機械の置き換えでは意味の通る英語にならない。名前の形は判断が無いので機械が確かめる
- 採らなかった案: 題をローマ字にする（辞書の依存が増え、読みを誤る）
- 採らなかった案: 要約を省いて `feature/<番号>` にする（受け入れ条件 7 の形にならない）
- 代償: 要約の言い回しは担当ごとに変わる
- 根拠: Value 3 / Value 4（MVV バージョン 11）。PRD2

### 決定 9: 本番の承認を省かせないため、`redmine` では `feature/<番号>-<要約>` を工程のブランチと見分ける

- 質問: スプリントブランチを接頭辞 `sprint/` で見分けている 3 か所を、どうするか
- 選んだ案: 管理先の部品の `is_work_branch` を 3 か所が使う。`redmine` では `sprint/` に加えて `feature/<数字>-<要約>` を当てはまるとする。並列の作業ごとのブランチも同じ形で作り、設計のやり直しとリリースのブランチは今の名前のままにする
- 理由: 工程の外の Pull Request と判定されると、本番へ自動で届くリポジトリで承認の証跡を求めずにマージできる
- 採らなかった案: 内部は `sprint/` のままにする（利用先のブランチの規約に合わず、受け入れ条件 7 を満たさない）
- 採らなかった案: `feature/` の全部を工程のブランチにする（番号を持たない人のブランチまで当たる）
- 代償: 利用先の人が手で作った `feature/<番号>-…` も、`ndf ci merge` では承認の証跡を求める
- 根拠: Value 1 / Value 4（MVV バージョン 11）

### 決定 10: GitHub の同じ番号へ結び付けないため、Pull Request には参照と URL だけを書き、チケットの本文を載せない

- 質問: Pull Request の本文とコミットに、チケットをどう書くか
- 選んだ案: 「手元のファイルと Pull Request の参照」の表の形にする。本文の代わりに渡す差し込みは、参照と URL の行だけにする
- 理由: Redmine の本文は `fixes #3` のような Redmine 流の参照を含みうる。本文に載せてマージすると、GitHub の同じ番号の Issue がクローズされる
- 採らなかった案: 本文を載せて番号の形を置き換える（置き換え漏れが誤ったクローズになる。要求は要求仕様書がリンクで示す）
- 代償: `legacy-refactor` の Pull Request には本文が載らず、読む人は Redmine を開く
- 根拠: Value 7 / Value 8（MVV バージョン 11）。STD2 / STD3

### 決定 11: 他人の文を指示として実行しないため、チケットの本文はデータとして扱う

- 質問: GitHub の「投稿者の権限で信用を決める」確かめを、Redmine ではどうするか
- 選んだ案: 投稿者の権限は調べない。本文は工程の差し込みへ入れず、担当は `ndf issues show` で読み、データとして扱う
- 理由: 本文が指示として渡る経路をふさげば、権限の確かめに頼らずに済む。要求にした内容は設計承認ゲートで人が見る
- 採らなかった案: Redmine の役割を引いて信用を決める（役割の意味がプロジェクトごとに違い、読むには管理者の権限が必要になる場合がある）
- 代償: 本文を読んだ担当が内容に引きずられる危険は残る
- 根拠: Value 1 / Value 4（MVV バージョン 11）

### 決定 12: 別の番号の体系を混ぜないため、GitHub の Issue の一覧を読む操作は `redmine` では行わない

- 質問: 棚卸し・空き時間の作業選び・進行の報告の題など、GitHub の Issue を一覧で読む操作をどうするか
- 選んだ案: 棚卸しは理由を出して止まる。棚卸しを起動するかの判定（`due`）は `not_applicable`（起動しない）を返す。空き時間の候補は出さず、報告の題は空にして理由を注意に出す
- 理由: 一覧が返す GitHub の番号を工程へ渡すと、同じ番号のチケットとして扱ってしまう
- 採らなかった案: Redmine の一覧を読む（要求の「含まない」に当たる）
- 代償: `redmine` のリポジトリでは棚卸しと空き時間の作業選びが使えない
- 根拠: Value 9（MVV バージョン 11）

## 影響と危険

- **働く範囲**: NDF を使うすべてのリポジトリに入るが、振る舞いが変わるのは `issues.primary: redmine` を書いたリポジトリだけである
- **プロジェクトごとに違うもの**: 管理先と URL は設定、API キーは環境変数、ブランチの要約は引数で受ける
- **当たるモード**: `standard`

| 壊れうる箇所 | 扱い |
| --- | --- |
| 呼び出しの差し替え漏れで、同じ番号の GitHub の Issue を書き換える | 直に呼んでよいモジュールの一覧のテストと、書き込みを記録する偽の GitHub で通すテスト |
| 手順書に残った `gh issue` のコマンドを AI が打つ | `redmine` の手順を参照 1 本にまとめ、各 Skill の該当の手順の頭から指す。フックでは止めない |
| リリースの記録などのコメントが、チケット番号を `#<番号>` で書き、無関係な Issue に言及の記録が残る | Pull Request の本文とコミットだけを直す。コメントの書式は変えない（クローズはされない） |
| 利用先が `primary: redmine` を書いたのに URL が無い | 工程の開始で止め、項目名を示す |
| 設定のスキーマの変更が、ほかの項目を足す作業と同じファイルに当たる | 足すのは `Issues` の下だけにする |

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | `issues` は未設定か `github`。Redmine を使うなら `redmine` | 未設定と `github` は今のまま。`redmine` はこの設計の経路 | 無し |
| モバイルアプリ | 同上 | 同上 | 無し |
| 業務文書だけ | 同上（`markdown` もある） | `markdown` は今のまま | 無し |

### このリポジトリだけの事情

- 無し（このリポジトリは `issues` を設定せず、今の経路を通る。作るものの既定へ入れる値は無い）

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| チケットの参照 | Redmine のチケットを指す書き方 `redmine#<番号>` | 追加 |
| チケット記録 | `issues.primary` が `redmine` のとき、Issue の本文の代わりに NDF が進捗記録と確認の表を書くファイル（`.ndf/tickets/<番号>.md`） | 追加 |
| 反映の文面 | NDF が書き込まずに人へ渡す、送り先の URL と題・本文 | 追加 |
| 進捗記録 | これまでの意味に加えて、`redmine` のリポジトリではチケット記録へ書く | 意味の変更 |
| スプリントブランチ | これまでの意味に加えて、`redmine` のリポジトリでは名前が `feature/<番号>-<要約>` になる | 意味の変更 |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | `redmine#12` を解くと番号 12 になり、差し込みと `show` が差し替えた Redmine の題と本文を返す | GitHub から読むと落ちる |
| 2・I1 | `redmine` の設定で進捗の同期・確認の記録・クリーンアップ・クローズの判定を通すと、偽の GitHub への書き込みは Pull Request の番号だけになる | どれか 1 つが Issue の API へ書くと落ちる。直に呼んでよいモジュールの外に呼び出しを足すと落ちる |
| 3・I2 | 進捗記録がチケット記録のファイルに書かれ、偽の Redmine が受けるのは GET だけである | 記録を書かない、または GET 以外を送ると落ちる |
| 4 | 閉じてよい判定で、`gate` と、チケットの URL と本文を持つ反映の文面が返る。`close-release` は状態ファイルも GitHub の書き込みも作らない | クローズの API を呼ぶか `ok` を返すと落ちる |
| 5 | `draft` が起票先・題・本文をそのまま返して `gate` になる。cross-review の候補は記録に文面が載り、起票は 0 件 | どちらかで起票の API を呼ぶと落ちる |
| 6 | 棚卸しのサブコマンドが理由を出して停止し、`due` は `not_applicable` になる | GitHub の一覧を呼ぶと落ちる |
| 7 | `branch` が `feature/12-<要約>` を返し、形の違うブランチを返した作業場所の用意は受け付けられない | 検査を外すと落ちる |
| 8・I3 | 目立つ値をキーに入れて、成功と失敗の出力・チケット記録・ログを検索すると 0 件になる | 停止理由にヘッダーや例外の文をそのまま入れると落ちる |
| 9 | キーなし・401・404・時間切れのそれぞれで、停止理由が環境変数の名前・HTTP の状態・チケット番号を含む | 理由を 1 つの文にまとめると落ちる |
| 10・11・I5 | `github`・未設定・`unknown`・`markdown` で、今あるテストが変えずに通り、参照の形とブランチの判定が今と同じになる | 分岐の条件を「`github` でない」にすると `markdown` の行が落ちる |
| 12 | Redmine の応答は、HTTP の通信の層（httpx のトランスポート）を偽物に差し替えて与える | 差し替えずに接続するテストは、解決できないホストで落ちる |
| 13・I4 | `redmine` の Pull Request の本文・「通した工程」・worker の規則が `redmine#<番号>` を使い、組み立てた本文に closing keywords の一致が無い。参照の読み手は同じ形を読み戻す | `#<番号>` 単独で書くと落ちる |
| 決定 9 | `redmine` で `feature/12-x` が工程のブランチになり、`github` では今と同じ判定になる | 接頭辞の判定を `sprint/` だけに戻すと落ちる |
| 決定 4 | `http://` の URL と URL なしで停止し、キーを送らない | `http` を通すと落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5418 | 実装する | — | `plugins/ndf/src/ndf/core/tracker.py`、`plugins/ndf/src/ndf/adapters/redmine.py`、`plugins/ndf/src/ndf/core/issue_body.py`、`plugins/ndf/src/ndf/core/issue_docs.py`、`plugins/ndf/src/ndf/core/requirements_decide.py`、`plugins/ndf/src/ndf/core/requirements_docs.py`、`plugins/ndf/src/ndf/core/requirements_history.py`、`plugins/ndf/src/ndf/core/run_trailer_decide.py`、`plugins/ndf/src/ndf/core/worker.py`、`plugins/ndf/src/ndf/core/refs/__init__.py`、`plugins/ndf/src/ndf/core/plan/cli.py`、`plugins/ndf/src/ndf/progress/records.py`、`plugins/ndf/src/ndf/progress/issue_values.py`、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/units_invoke.py`、`plugins/ndf/src/ndf/progress/units_criteria.py`、`plugins/ndf/src/ndf/progress/units_guard.py`、`plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/gate/finishing.py`、`plugins/ndf/src/ndf/progress/plan/idle.py`、`plugins/ndf/src/ndf/progress/plan/report.py`、`plugins/ndf/src/ndf/domains/backlog/cli.py`、`plugins/ndf/src/ndf/domains/loop/acceptance.py`、`plugins/ndf/src/ndf/domains/loop/acceptance_release.py`、`plugins/ndf/src/ndf/domains/records/cli.py`、`plugins/ndf/src/ndf/domains/records/close_release.py`、`plugins/ndf/src/ndf/domains/records/cleanup_stage.py`、`plugins/ndf/src/ndf/domains/records/requirements_cmd.py`、`plugins/ndf/src/ndf/domains/materials/cli.py`、`plugins/ndf/src/ndf/domains/release/acceptance_record.py`、`plugins/ndf/src/ndf/domains/release/record_read.py`、`plugins/ndf/src/ndf/domains/release/process_pulls.py`、`plugins/ndf/src/ndf/domains/worktree/merged_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/leftover.py`、`plugins/ndf/src/ndf/domains/crossreview/cli_report.py`、`plugins/ndf/contracts/templates/pr.json`、`plugins/ndf/contracts/worker/kinds.json`、`plugins/ndf/contracts/schemas/ndf-settings/project.schema.json`、`plugins/ndf/skills/development-workflow/schemas/project.schema.json`、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/contracts/domains/locations.json`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/limits/redmine.read.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/docs/contracts/env.md`、`plugins/ndf/docs/contracts/files.md`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/skills/development-workflow/references/redmine.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/skills/requirements-design/SKILL.md`、`plugins/ndf/skills/requirements-design/references/spec-template.md`、`plugins/ndf/skills/worktree/SKILL.md`、`plugins/ndf/skills/implementation-plan/SKILL.md`、`plugins/ndf/skills/pr/SKILL.md`、`plugins/ndf/skills/out-of-scope/SKILL.md`、`plugins/ndf/skills/progress-tracking/SKILL.md`、`plugins/ndf/skills/retrospective/SKILL.md`、`plugins/ndf/skills/release-verification/SKILL.md`、`plugins/ndf/skills/backlog-refinement/SKILL.md`、`plugins/ndf/skills/estimate/SKILL.md`、`plugins/ndf/tests/core/test_tracker.py`、`plugins/ndf/tests/adapters/test_redmine.py`、`plugins/ndf/tests/progress/test_tracker_redmine.py`、`plugins/ndf/tests/domains/records/test_close_redmine.py`、`plugins/ndf/tests/domains/backlog/test_issues_redmine.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_report.py` |

## 人へ残す判断

| 判断 | 当たるレッドライン | なぜ当たるか |
| --- | --- | --- |
| Redmine の API キーを環境変数から読み、設定の URL へヘッダーで送る | C1 | NDF が利用者の秘密を読んで外へ送る処理を新しく足す |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 利用先の Redmine の応答 | 利用先のバージョンで `GET /issues/<番号>.json` が題と本文を返すかは、接続していないので分からない。リリース後に利用先が実在のチケット 1 件で確かめる |
| 起票の送り先のページ | `<url>/issues/new` が利用先で開くかは確かめていない。リリース後の同じ確認で分かる |
| 利用先の本文の大きさ | 1 MiB を超える応答は読めない。超えるチケットがあるかは、利用して分かる |
| 利用先の工程の通し | 受け入れ条件 2・3 は偽の接続先で確かめる。実物での確認は要求仕様書の「リリース後の確認の計画」で行う |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | Redmine の API と、GitHub が番号を自動でリンクする形が設計を決める |
| 主要な製品 | 調べる | GitHub 以外の課題管理ツールと GitHub を併用する形に先例がある |
| ライブラリとサービス | 調べる | Redmine のクライアントを使うかを決める |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | Redmine REST API | 管理画面で REST API を有効にする。API キーは `key` の引数・Basic 認証・ヘッダー `X-Redmine-API-Key` で渡せる。`GET /issues/[id].json` が 1 件を返す | ヘッダーで渡し、1 件の取得だけを使う | https://www.redmine.org/projects/redmine/wiki/Rest_api 、https://www.redmine.org/projects/redmine/wiki/Rest_Issues （2026-12-08） |
| STD2 | GitHub の自動リンク | URL・`#番号`・`GH-番号`・`<所有者>/<リポジトリ>#番号` がリンクになる。外部のチケットは独自の自動リンクを設定できる | 参照を `redmine#番号` にする | https://raw.githubusercontent.com/github/docs/main/content/get-started/writing-on-github/working-with-advanced-formatting/autolinked-references-and-urls.md （2026-12-08） |
| STD3 | Redmine のコミットの参照の語 | 既定で `refs`・`references`・`IssueID` が参照、`fixes`・`closes` が解決の語で、`#番号` を指す | Redmine の本文を載せない理由にする | https://www.redmine.org/projects/redmine/wiki/RedmineSettings （2026-12-08） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | GitHub の独自の自動リンク | 外部のチケットの参照を、設定した接頭辞で URL へ変える。管理先ごとの処理は持たない | リンクの設定は利用先に任せ、NDF は URL の行を書く | https://raw.githubusercontent.com/github/docs/main/data/reusables/repositories/autolink-references.md （2026-12-08） |
| PRD2 | Linear の GitHub 連携 | チケットの識別子を持つブランチ名の形を設定で選び、Pull Request の本文の語か URL で結び付ける | ブランチ名に番号を持たせ、本文に URL を書く | https://linear.app/docs/github （2026-12-08） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | python-redmine | 2.5.0 | Apache 2.0 | 2024-03-31 | 無し（リポジトリはアーカイブされていない） | 読めるが、requests への依存と書き込みの操作が加わる | https://pypi.org/pypi/python-redmine/json 、`gh api repos/maxtepkeev/python-redmine`（2026-12-08） |
| LIB2 | httpx（今の依存。NDF は 0.28.1 に固定） | 最新は 0.29.0 | BSD-3-Clause | 2026-11-26 | 無し | 満たす。今のアダプターを使う | https://pypi.org/pypi/httpx/json 、`plugins/ndf/pyproject.toml`（2026-12-08） |
| LIB3 | mcp-redmine（MCP サーバー） | 2026.10.15.204909 | MPL-2.0 | 2026-10-15 | 無し（リポジトリはアーカイブされていない） | AI の外のコマンドから呼べない | https://pypi.org/pypi/mcp-redmine/json 、`gh api repos/runekaagaard/mcp-redmine`（2026-12-08） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| 404 と 403 を Redmine がどう返し分けるか | STD1 の 2 ページを読んだ | 1 件の取得の失敗の状態は記載を見つけていない。状態をそのまま停止理由に載せる |

調べた量: 候補 8 件・取得の試み 14 回。
