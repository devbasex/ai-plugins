# development-workflow: Redmine のチケットを、GitHub の Issue と同じ運用で読み書きできる（#5418）

これまでの工程は、対象を GitHub の Issue としてしか読み書きできなかった。
Redmine でチケットを管理する利用先は、チケットごとに GitHub の Issue を作って 2 か所で管理していた。
この設計が働くのは、`.ndf/project.json` の `issues.primary` が `redmine` のリポジトリである。
そこでは、読み取り・進捗記録・クローズ・起票・棚卸しを Redmine のチケットに対して行う。
この設計では、Redmine への書き込みを GitHub の Issue と同じく工程の各操作の中で直接行い、書き込みごとの承認は求めない。書いた後には読み直して反映を確かめる。
採らなかった案は「決定の記録」に、Redmine の API と使えるライブラリの調査は末尾の「外部の調査」にある。

2026-12-08 の設計承認ゲートで、利用者は書き込みの承認を外すよう求めた（決定の記録の冒頭に原文がある）。この版は、その変更要求に合わせて書き直したものである。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5418-requirements.md](./issue-5418-requirements.md) 。要求はこちらを正とする）にある。

```mermaid
graph TB
    P["工程のコマンドと手順書"] -->|"番号 N"| R["GitHub の Issue N を読む"]
    P -->|"番号 N"| W["Issue N の本文へ記録を書く"]
    P -->|"番号 N"| C["Issue N をクローズする・起票する"]
    S["issues.primary"] -.->|"読むのは cross-review の起票だけ"| P
```

変更の位置は、番号 N を GitHub の Issue として扱う呼び出しの全部である。今の構造は次のとおりである。

| 今の構造 | 場所（`plugins/ndf/src/ndf/` の下） |
| --- | --- |
| 本文の読み書きを差し替えるインターフェース（`BodyStore`）はあるが、実装は GitHub の 1 つ。本文の更新は番号ごとの手元のロックの中で読んで書き、画面での同時の編集は防げない（GitHub の編集履歴から戻す） | `core/issue_body.py` |
| 起票先のインターフェースはあるが、実装は GitHub の 1 つ | `domains/crossreview/leftover.py` |
| 棚卸しの読み書きは GitHub 向けの 1 モジュールに集まる | `domains/backlog/issues_gh.py` |
| 起動の設定（`.ndf/launch.json`）の承認では、利用者の回答を hook が記録し、その記録だけを承認とする仕組みがある | `adapters/launch_records.py`・`domains/hooks/guards/launch_answer.py` |
| HTTP は 1 つのアダプターが持つ。`request_json` はリダイレクトを追わず、時間の上限を持つ | `adapters/http.py` |
| 共通原則の C8 は、GitHub Issues 以外の外部の課題管理への書き込みを、必ず人の承認が要る操作にしている | `contracts/data/ndf-common-principles.md` |

## 文脈と制約

- `issues.primary` が `redmine` 以外（`github`・未設定・`markdown` など）のリポジトリでは、振る舞いを変えない
- 承認ゲート（設計とリリースの 2 つ）は増やさない。Redmine への書き込みに、書き込みごとの承認を足さない（2026-12-08 の変更要求）
- Redmine の API キーは環境変数からだけ読み、NDF が起動する子のプロセスと出力に出さない（受け入れ条件 22）
- Pull Request・レビュー・マージ・リリースは GitHub のまま行う
- 工程のコマンド・状態の記録・文書のファイル名は番号を整数で持つ。この型は変えない
- HTTP は既存のアダプター（httpx）を通し、依存を足さない
- Redmine の本文の書式（Textile か Markdown か）は利用先の設定で決まり、NDF からは分からない
- テストは Redmine のサーバーに接続しない

## 解き方の全体像

```mermaid
graph TB
    CMD["工程のコマンド（キーを持つ前景のコマンド）"] --> TR["Issue の管理先（issues.primary で選ぶ）"]
    TR -->|"redmine 以外"| GH["GitHub の Issue（今のまま）"]
    TR -->|"redmine"| RM["Redmine（書いて読み直す）"]
    CMD -->|"子を起動する前"| CP["チケットのコピー"]
    CH["NDF が起動した AI"] -->|"読む"| CP
    CH -->|"書き込みの案を返す"| CMD
```

この設計では次の形にする。

- 番号の意味と読み書きの先は「Issue の管理先」の部品 1 つが決め、工程の各コマンドは GitHub か Redmine かを自分で判定しない
- 各操作は、GitHub の Issue へ書く今の操作と同じ位置で、Redmine へ直接書く。書いた後に読み直し、反映を確かめてから成功にする（決定 3）
- 書き込みごとの承認は求めない。共通原則の C8 は、`issues.primary` で正本と宣言した課題管理への工程の通常の操作を外す形に改める（決定 4・6）
- 工程の記録は、GitHub と同じくチケットの本文のセクションに書く。GitHub でコメントにしている記録は注記にする（決定 9）
- API キーを使うのは、利用者が `REDMINE_API_KEY` を入れて始めた会話で打つ `ndf` のコマンドだけである。NDF が起動する AI はコピーを読み、書き込みの案を呼び出し元へ返す（決定 8）

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| NDF の開発ワークフロー | Issue の管理先・本文の NDF のセクション・書き込みの記録・チケットのコピー |

Redmine との関係は腐敗防止層（Anticorruption Layer）にする。Redmine の API の形（`issue.subject`・`journals` など）は、Redmine のアダプターの中だけで扱う。ほかのモジュールは NDF の語（題・本文・注記・閉じているか）を受け取る。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 管理先の設定 | 人（`.ndf/project.json`） | `issues` | — | 管理先の種類・URL・プロジェクト・状態の ID・ブランチの接頭辞 |
| チケット | Redmine（NDF は工程の操作で書く） | チケット番号 | 注記 | 題・人が書いた本文・本文の NDF のセクション・状態 |
| 書き込みの記録 | 書き込む前景のコマンド | 起票と注記の識別子 | 状態の行（追記だけ） | 操作・宛先・結果 |
| チケットのコピー | Redmine を読んだ前景のコマンド | チケット番号 | — | 題・本文・注記・状態 |

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | チケット | NDF が Redmine へ出すリクエストは、キーを持つ前景のコマンドだけが出す。キーを持たないプロセスは Redmine へ接続しない | テストで落とす |
| I2 | 管理先の設定 | API キーは、設定の `url` にだけ送り、転送を追わない | 送らずに止まる |
| I3 | チケット | 読み直して反映を確かめるまで、書き込みを成功にしない | 失敗として理由を出す |
| I4 | 書き込みの記録 | 同じ識別子の起票と注記は、Redmine に 2 件にならない | 応答を受け取れなかった 1 件は、打ち直しのときに識別子を探す。見つからないときは送り直さずに止まる |
| I5 | 管理先の設定 | `redmine` のリポジトリでは、NDF は GitHub の Issue を作らず・書き換えず・クローズしない | テストで落とす |
| I6 | チケット | NDF が本文を更新するときは、NDF のセクションだけを差し替え、人が書いた部分を NDF が直して送ることはない（棚卸しの本文の訂正を除く）。書いた後の読み直しで、読んでから書くまでの間の人の編集を上書きしたと分かれば、それを結果に出す | テストで落とす |
| I7 | 管理先の設定 | `redmine` 以外の値と未設定では、GitHub への呼び出しも出力も変わらない | 今あるテストがそのまま通る |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | 利用者が Redmine のチケットを指して工程を始めた | 利用者 | 参照を解く処理 |
| E2 | NDF が設定から管理先が Redmine だと読んだ | 管理先の部品 | 工程の各コマンド |
| E3 | NDF がチケットの題と本文を読んだ | Redmine のアダプター | 要求の工程・工程の差し込み |
| E4 | 工程がチケット番号からブランチを作った | 作業場所の用意 | 工程の出力の検査 |
| E6 | NDF がチケットへ記録を書いた | 工程の記録・確認・振り返り | 呼び出し側の結果・PR の記録 |
| E7 | NDF がチケットを起票した | 範囲外の起票・cross-review・まとめ | 呼び出し側の結果 |
| E8 | NDF がチケットの状態を完了へ変えた | 完了の判定 | 完了の判定の結果 |
| E9 | 棚卸しがチケットの判定を反映した | 棚卸し | 棚卸しの報告 |

E5（NDF が書き込みの承認を得た）は、書き込みごとの承認を求めないので、この版では無い。番号は要求仕様書のドメインイベントにそろえて残す。

## 機能一覧

| # | 機能 | 誰が使うか |
| --- | --- | --- |
| F1 | Redmine のチケットを指して工程を始め、完了まで通す | 開発者 |
| F3 | 接続先とプロジェクトを設定する | リポジトリの管理者 |
| F4 | 範囲外の起票・残した指摘の起票・まとめ・棚卸しを Redmine に行う | 開発者 |

F2（Redmine への書き込みの内容を見て、承認するか見送る）は、書き込みごとの承認を求めないので、この版では無い。

## 構成要素

| 要素 | 責務 |
| --- | --- |
| Issue の管理先（新設 `core/tracker.py`） | 設定から種類を決める。参照の書き方・URL・GitHub に書く形・作業の全体のブランチかの判定を持つ。HTTP を知らない |
| Redmine のアダプター（新設 `adapters/redmine.py`） | REST API の呼び出しと応答の変換。失敗を原因の分かる理由にする。設定は読まず、URL・キー・時間の上限を引数で受ける |
| チケットの読み書き（新設 `domains/tickets/`） | 読み取りとコピー（`read.py`）、書き込みと読み直し・識別子・書き込みの記録（`write.py`）、`ndf tickets` のサブコマンド（`cli.py`）、GitHub へ出す前の C5 の承認（`publish.py`・`answers.py`） |
| 本文の保存先（`core/issue_body.py`） | `BodyStore` の Redmine の実装を足す。本文の NDF のセクションを読み、差し替えて書く |
| 回答の記録（`adapters/launch_records.py`・`domains/hooks/guards/launch_answer.py`） | 起動の承認と、GitHub へ出す前の C5 の承認（決定 16）が同じ記録の仕組みを使うように広げる |
| API キーの保持（`cli.py`・`adapters/run_log.py`・`domains/relay/session_env.py`・`hub.py`） | 起動の直後に環境変数から取り出してメモリに持ち、伏せ字の対象に足す。子の環境から外す |
| 工程の記録と差し込み（`progress/command.py`・`run.py`・`records.py`・`issue_values.py`・`invoke.py`・`units_criteria.py`） | チケットを指す書き方を受け、管理先の部品を通して読み書きする。子を起動する前にコピーを置く |
| 受け入れ条件・完了・クローズ（`domains/loop/acceptance*.py`・`domains/records/cli.py`・`close_release.py`・`cleanup_stage.py`・`domains/release/acceptance_prune.py`・`domains/materials/cli.py`） | 判定の規則は変えず、入力の読み取りと書き込みを管理先の部品に替える |
| 起票（`domains/crossreview/leftover.py`・`cli.py`・`cli_report.py`） | 起票先のインターフェースの Redmine の実装を使う。結果を PR の起票の記録に書き戻す |
| 棚卸し（`domains/backlog/`） | 読み書きを GitHub の実装と Redmine の実装で差し替える（新設 `issues_redmine.py`）。対応先の無い操作は理由を報告に出す |
| GitHub に書く参照（`progress/issue_values.py`・`core/issue_docs.py`・`requirements_decide.py`・`run_trailer_decide.py`・`worker.py`・`domains/release/acceptance_record.py`・`record_read.py`） | `redmine#<番号>` と URL を書いて読む。`#<番号>` だけの形を検査で止める |
| ブランチの判定（`progress/model.py`・`units_guard.py`・`domains/worktree/merged_decide.py`・`cleanup.py`・`domains/release/process_pulls.py`） | `sprint/` を自分で比べるのをやめ、作業の全体のブランチかを 1 つの関数に聞く |
| GitHub の Issue を番号で読む箇所（`progress/plan/idle.py`・`report.py`・`core/refs/__init__.py`） | `redmine` では読まない |
| 設定と表（`contracts/` のスキーマ・環境変数・サブコマンド・状態のファイル・時間の上限） | 設定の項目・`REDMINE_API_KEY`・新しいサブコマンドと保存先を足す |
| 共通原則と手順書（`contracts/data/ndf-common-principles.md`・新設 `skills/development-workflow/references/redmine.md`・各 Skill） | C8 の行を改める（決定 6）。`redmine` の手順は参照 1 本にまとめ、各 Skill は 1 行で指す |

```mermaid
graph TB
    CMD["progress・domains の各コマンド"] --> TR["core/tracker"]
    CMD --> TK["domains/tickets（読み取り・書き込み）"]
    CMD --> IB["core/issue_body"]
    IB --> TK
    TK --> TR
    TK --> RM["adapters/redmine"]
    RM --> HTTP["adapters/http"]
```

依存は上から下だけにする。`domains/crossreview` と `domains/backlog` は `domains/tickets` の公開する関数だけを使い、Redmine のアダプターを直接読まない。

## データ構造

### 保存先と 6 種類のデータ

次の表の 6 種類を、状態ディレクトリの `tickets/<所有者>/<リポジトリ>/` に保存する。状態ディレクトリは、表 `contracts/domains/ndf-files.json` の場所 `state-root` である。既定は `~/.local/state/ndf/` で、`NDF_STATE_HOME` か `XDG_STATE_HOME` があればその下になる。ファイルは `0600`、ディレクトリは `0700` で作る。どれも Redmine の本文か書き込み先を含みうるためである。開いた後に、起動の承認の記録と同じく所有者だけのファイルかを確かめる（`adapters/launch_records.py` の `private_to_me`）。違えば読まずに止まる。

**この保存先は、リポジトリと worktree の中に作らない。** 作業ツリーの中に置くと、まとめてステージしたときに Redmine の本文が Git の履歴に入り、push 先の閲覧者に届くためである。何かを作る前に、リポジトリ別の保存先まで既にある階層を解決した実際のパスを求める。それが Git の作業ツリーの中にあるとき、または状態ディレクトリより下の階層にシンボリックリンクがあるときは、何も作らずに止まり、環境変数か階層を直すよう停止理由に出す。確かめた状態ディレクトリを開いた fd を基点にし、下の階層もリンクをたどらずに 1 階層ずつ開く。ファイルの読み書き・ロック・削除は、すべてその基点から行う。

表の `<接続先>` は、設定の `url` の SHA-256 の先頭 16 文字である。Redmine のチケット番号はサーバーごとの番号なので、接続先を切り替えたときに旧サーバーのコピーを新サーバーの同じ番号のチケットとして読まないように、接続先ごとに分ける。

| データ | 保存先（`tickets/<所有者>/<リポジトリ>/` の下） | 形 | 主な項目 | 書き方 |
| --- | --- | --- | --- | --- |
| 書き込みの記録 | `writes.jsonl` | JSON Lines | 起票と注記の識別子・操作・接続先・宛先・内容のハッシュ・状態（送信中・反映済み・結果不明・失敗）・送った Redmine の利用者の ID・時刻・結果の番号。本文・題・注記の全文は持たない | 状態が変わるたびに 1 行足す。今の値は同じ識別子の最後の行 |
| 下書き | `drafts/<識別子>.json` | 1 件ごとの JSON | 送ろうとした起票か注記の項目と値のすべて | 422・無応答・読み直しの不一致で止まったときに 1 回書く。反映済みになったら消す |
| チケットのコピー | `copies/<接続先>/<番号>.json` | チケットごとの JSON | 題・本文・注記・状態と `is_closed`・`closed_on`・プロジェクト・読んだ時刻 | 前景のコマンドが読んだら置き換える |
| 公開の承認と結果 | `publish.jsonl` | JSON Lines | 承認の行と見送りの行は、承認のハッシュ（公開先の組の全体と、承認した Redmine から得た部分）・待ちの識別子・待ちのハッシュ・承認者・時刻・使った質問のリクエストの識別子・行の署名。結果の行は、公開中か公開済みか未着手か上書きの確認か・待ちの識別子・待ちのハッシュ・承認の行の番号・公開先の組・公開した結果（送った SHA、PR とコメントの番号）。PR の更新とコメントの編集では、書き込みの結果（公開済み）と、書いた後の編集の履歴の確かめの結果（上書きの確認）を別の行にする | 追記だけ。どの行も、`publish.jsonl` を書くすべての経路が共有する `publish.lock` を、末尾の検査と 1 行の追記の間だけ取って足す。`publish --run` が取る待ちごとのロックは、同じ待ちの公開を 1 回にするためのもので、台帳の追記の排他には使わない |
| 公開の待ち | `publish-pending/<待ちの識別子>.json` | 待ちごとの JSON | 止めた公開の公開先のすべて（リモートの名前、送り先のリポジトリ名と ref、PR、コメント）、置き換えの鍵（同じ公開のやり直しかを見分ける値。push なら送り先のリポジトリと ref、新規のコメントならリポジトリ・PR の番号・本文のハッシュなど、公開の種類ごとの作り方は詳細設計書の `publish.py` の関数の仕様にある）、送り出す予定の入力のすべて（送るコミットの SHA と ref、PR とコメントの本文の全文、更新と編集の前の GitHub の本文のハッシュ）、待ちの出どころ、待ちを作った作業のブランチ。push の URL は保存しない。Redmine から得た部分を含む強制 push・削除では待ちを作らない | 公開を止めた hook か NDF の処理が 1 回だけ書く。消す時点は「公開の前の確かめ」と詳細設計書の `publish.py`・`cleanup_tickets` にある |
| 公開の質問と回答 | `questions/<リクエストの識別子>.json`・`answers/<リクエストの識別子>.jsonl` | リクエストごとの JSON と JSON Lines | 質問のリクエストの識別子・質問の文のハッシュ・公開先と公開する部分のハッシュ・会話の id・時刻。回答の行は選んだラベルと、API キーを鍵にした署名 | `publish --question` が質問を、hook が回答を書く |

公開の承認と、その質問と回答は、GitHub へ出す前の C5 の承認（決定 16）だけに使う。Redmine への書き込みには承認の記録を使わない。

### 書き込みの識別子

**起票と注記の識別子は、同じ書き込みなら何度打っても同じ値になるように決める。** 識別子は、リポジトリ・接続先・宛先・操作・由来の鍵を並べた値のハッシュ（SHA-256 の先頭 16 文字）である。内容（AI が書く本文や題）は、打ち直しのたびに言い回しが変わりうるので含めない。由来の鍵は、書くコマンドが次の表のとおりに作る。

| 操作 | 由来の鍵 |
| --- | --- |
| 注記 | 注記の種類（振り返り・起票の由来・クローズの理由など）と、その注記の元になった工程の対象（PR の番号や由来のチケット番号） |
| 起票 | cross-review の残した指摘では PR の番号と指摘の識別子。まとめでは元のチケット番号の並び。範囲外の起票では、`ndf tickets create --key <鍵>` で呼び出し側の AI が渡す鍵（元のチケット番号と、範囲外の項目の短い名前） |

起票と注記の末尾には `ndf-id: <識別子>` の行を入れる。本文の更新と状態・属性の変更は識別子を持たない。読んで同じ値なら送らないので、打ち直しても 2 回変わることが無いためである。

### 書き込みの記録の状態

| 状態 | 意味 | 同じ識別子でもう一度打ったとき |
| --- | --- | --- |
| 無い | まだ送っていない | 探さずに送る |
| 送信中 | リクエストを書き始めた後に、結果を記録する前に止まった | 「結果の分からない送信」の手順で探す |
| 結果不明 | リクエストを書き始めた後に応答を受け取れなかった | 同じ |
| 失敗 | 送っていないか、反映されなかったことが確か（拒否の応答・書き始める前の接続の失敗・読み直しの不一致） | 送り直す |
| 反映済み | 読み直しで反映を確かめた | 送らずに結果の番号を返す |

記録の行は、後から対象のチケット・操作・結果を手元でたどるために残す（要求仕様書の非機能の条件の運用・保守性）。キーは書かない。

### 本文の NDF のセクション

**NDF のセクションは、本文の末尾に 1 つのまとまりとして置く。** 中身は GitHub の Issue の本文に書くのと同じ Markdown（`## 進行`・受け入れ条件の確認の表・クリーンアップの記録など）である。全体を `<pre>` と `</pre>` で囲み、利用先の書式が Textile でも Markdown でも同じ見た目で読めるようにする（前提 4）。まとまりの前の部分は、人が書いた本文である。

- 内側の 1 行目を開始の目印 `ndf-block-begin record <乱数>`、最後の行を終了の目印 `ndf-block-end record <乱数>` にする。乱数は 16 文字の英数字で、中身に同じ文字列があれば作り直す
- 中身の `&` を `&amp;`、`<` を `&lt;` に置き換えて書き、読むときに戻す。中身の `</pre>` は `&lt;/pre>` になるので、Redmine の画面でも `<pre>` がそこで閉じない
- 同じ乱数の開始と終了の目印がそろわないまとまりは、NDF のセクションとして読まない（人が目印を書き写した文を取り違えない）
- 注記（振り返り・起票の由来・クローズの理由）も同じ形で書き、種類の語（`retro`・`origin`・`close`）だけを変える。注記の末尾には `ndf-id` の行を入れる

`BodyStore` の呼び出し側（`progress/records.py` など）には、Redmine の本文を GitHub の本文と同じ形で見せる。読むときは、人が書いた部分の後ろに、NDF のセクションの中身を戻して並べた文を返す。書くときは、受け取った文を人が書いた部分と NDF のセクションに分け、NDF のセクションだけを `<pre>` のまとまりに包み直して、人が書いた部分の後ろに置く。分け方は詳細設計の「本文の保存先」にある。

### チケットのコピー

**コピーは、キーを持たないプロセスが Redmine を読むための唯一の経路として置く。** キーを子に渡さない（受け入れ条件 22）ので、子が Redmine を直接読む経路は作れない。前景のコマンドは、子を起動する前に対象のチケットを読み、コピーを置く。比べる相手は、同じ情報を子の起動の引数や入力で渡す経路である。

| 経路 | GET の回数 | 手元に残るもの |
| --- | --- | --- |
| コピー（この設計） | 対象のチケット 1 件につき、前景のコマンドが子を起動する前に 1 回。同じ工程の中で子を何度起動しても増えない | 作業の後片付けまで、所有者だけが読めるファイル |
| 子の起動ごとに引数や入力で渡す | 子を起動するたびに 1 回。worker・判定・相手役と、工程の中で何度も起動する | 残らないが、渡した内容は子の会話の記録に残る |

キーを持たないプロセスに返すコピーは、読んだ時刻から 24 時間以内のものに限る。古いコピーは返さず、キーを持つ会話で `ndf tickets show <番号>` を打つよう停止理由に出す。Redmine 側の閲覧権限の変更を、遅くとも 24 時間で反映するためである。前景のコマンドが読んだチケットが 401・403・404 になったときは、そのチケットのコピーを消す。コピーは、その作業の後片付けの時点で消す。

## 入出力のコントラクト

### 設定

```json
{"issues": {"primary": "redmine", "redmine": {
  "url": "https://redmine.example.test", "project": "sample",
  "statuses": {"done": 5, "rejected": 6, "reopen": 2},
  "branch_prefix": "feature/"}}}
```

| 項目 | 決まり |
| --- | --- |
| `url` | 必須。`https://` で始まる URL（サブディレクトリ可。末尾の `/` は除く） |
| `project` | 必須。起票と一覧の対象のプロジェクトの識別子 |
| `statuses.done`・`rejected`・`reopen` | 必須。完了・やらない・開き直しに使う状態の ID |
| `branch_prefix` | 必須。作業の全体のブランチの名前の接頭辞（例: `feature/`）。英小文字・数字・ハイフン・`/` だけで、`/` で終わる。NDF が自分のブランチに使う接頭辞（進行の表 `contracts/workflow/progress.json` の `branch_prefixes` の値。今は `sprint/`・`feat/`・`design/`・`release/`）と同じ値、およびそれらと片方がもう片方で始まる値（`feat/x/` など）は、設定の検査で止める。課題ごとのブランチや設計のブランチが、作業の全体のブランチの形の検査に当たらないためである。ブランチの名前は `<branch_prefix><番号>-<要約>` になる |
| 読む場所 | メインディレクトリの `.ndf/project.json`（今の `issues.primary` と同じ） |
| API キー | 環境変数 `REDMINE_API_KEY`。表 `env` に秘密の行として足す |

必須の項目が欠ければ、項目名を示して止まる。書き込みの承認の取り方の項目（変更要求の前の `approval`）は持たない。

### チケットを指す書き方

| 書き方 | `redmine` での扱い |
| --- | --- |
| `redmine#123`・`<url>/issues/123`・`#123`・`123` | チケット 123 |
| GitHub の Issue の URL・設定の `url` と接続先が違う URL | 正しい書き方を示して止まる |

URL は、スキーム・ホスト・ポート・ベースパス（設定の `url` のパスの部分）の 4 つをそろえてから比べる。4 つがすべて設定と一致し、その後ろが `/issues/<数字>`（末尾の `.json` などの形式の指定を除く）だけのときに受ける。そろえ方は、スキームとホストを小文字にし、既定のポート（`https` の 443）を省き、パスの末尾の `/` を除く。同じホストの別のベースパス（`https://host/a` と `https://host/b`）の URL は、ホストが同じでも止める。

### コマンド

新しいサブコマンドの組 `ndf tickets` を足す。GitHub の Issue で AI が打つ `gh issue view`・`list`・`create`・`comment`・`edit`・`close` に当たる。結果は今の結果 JSON の形である。どのサブコマンドも、Redmine へ接続するものはキーを要る。

| コマンド | すること | 当たる `gh` の操作 |
| --- | --- | --- |
| `show <番号>` | 題・本文・状態・注記を返し、コピーを置き換える | `gh issue view` |
| `search <語>` | 開いたチケットと閉じたチケットを検索する | `gh issue list --search` |
| `create --file <内容> --key <鍵> [--field k=v…] [--draft <識別子>] [--resend]` | 設定のプロジェクトに起票し、読み直して番号を返す。`<内容>` は題・本文・親チケットを持つ JSON のファイル（形は `tickets.args.schema.json`）。`--draft` は、前に止まった起票の下書きを使う。`--resend` は「結果の分からない送信」で止まった 1 件を送り直す | `gh issue create` |
| `note <番号> --file <内容> --key <鍵> [--resend]` | 注記を書き、読み直す | `gh issue comment` |
| `status <番号> done\|rejected\|reopen [--note-file <内容>]` | 状態を変え、理由の注記を同じ更新で付けて、読み直す | `gh issue close`・`reopen` |
| `publish [--question <待ちの識別子> \| --request <ID> \| --run <待ちの識別子> [--repost]]` | GitHub へ出す前の C5 の承認を取り、止めた公開を再開する（「公開の前の確かめ」） | — |

本文の更新は、工程のコマンドが `BodyStore` を通して行うので、サブコマンドを持たない。対象バージョンと親チケットの変更は、棚卸しのコマンド（`ndf backlog`）が行う。

#### `--field` で足せる項目

**`--field` で足せる項目は、操作ごとに次の業務の項目に限る。** Redmine の更新は、DELETE のメソッドを使わずに別の操作に当たる属性も受け付けるためである。例は、添付の削除（`deleted_attachment_ids`）と公開範囲の変更（`is_private`）である。根拠は [Redmine の `Issue` の更新できる属性](https://github.com/redmine/redmine/blob/master/app/models/issue.rb) である。2026-12-08 に現行のソースで確かめた。表に無い名前は、理由を示して断る。

| 操作 | `--field` で足せる項目 |
| --- | --- |
| 起票 | `tracker_id`・`priority_id`・`assigned_to_id`・`category_id`・`fixed_version_id`・`start_date`・`due_date`・`estimated_hours`・`done_ratio`・`custom_fields` |
| 状態の変更 | 起票と同じ一覧から `tracker_id` を除いたもの（Redmine のワークフローが状態ごとに必須にする項目を補うため） |
| 注記 | 無し（422 になったら失敗として理由を出す） |

どの操作でも、`deleted_attachment_ids`・`uploads`・`project_id`・`is_private`・`private_notes`・`watcher_user_ids`・`notes`・`subject`・`description`・`status_id`・`parent_issue_id`・`lock_version` は断る。題・本文・状態・親チケットは、それぞれの操作の内容として渡す。

### 失敗の形

| 起きたこと | 停止理由に出すもの |
| --- | --- |
| 必須の設定の欠け | 設定の項目名 |
| キーが無い | 環境変数の名前と、キーを入れて起動した会話で打つこと |
| 401・403・404 | HTTP の状態とチケット番号 |
| 422 | Redmine が返した `errors` の文と、下書きの識別子。送ろうとした題と本文は下書きに残る |
| 応答が無い・接続できない | 時間の上限の秒と、識別子（起票と注記） |
| 成功の応答だが読み直しで違う | 対象と、反映されていない項目 |
| キーを持たないプロセスでコピーが無い・古い | キーを持つ会話で打つ `ndf tickets show <番号>` |
| キーを持たないプロセスで書き込みが要る | 書き先・題・本文の案（NDF が起動した AI）か、キーを持たないので止まったこと（「キーの有無と読み書き」の表） |
| 結果の分からない起票か注記が見つからない | 探した範囲と、Redmine を確かめた後に打つ `--resend` |

### GitHub に書く形

| 場所 | `redmine` での形 |
| --- | --- |
| PR の本文の参照の行 | `Refs redmine#123`。C5 の承認の後にチケットの URL を足す |
| コミットの件名と本文 | `件名 （redmine#123）` |
| 要求仕様書の「元の Issue」の行 | `元の Issue: redmine#123`。C5 の承認の後に `<url>/issues/123` を足す |
| 作業の全体のブランチ | `<branch_prefix>123-<要約>`（設定の例では `feature/123-<要約>`。要約は英小文字・数字・ハイフン） |

対象のチケット番号を `#123` だけの形や closing keywords の形で書いたコミット、PR の題、PR の本文は、push と PR の作成・更新の前に止める。PR の題は、本文やコミットが正しくても、それだけで止める。止める場所は、今の closing keywords の検査と同じで、PR の作成と更新の検査に題を足す。

#### 公開の前の確かめ

**Redmine から得た内容は、GitHub へ出す前に人が確かめる（決定 16）。** `redmine` のリポジトリでは、GitHub へ出るものの全体を、出す前に C5 の承認と照らす。

| 出るもの | 照らす時点 |
| --- | --- |
| push する差分（文書・コード・コミットメッセージ） | 各 push の前 |
| ブランチ名（`<branch_prefix><番号>-<要約>` の要約） | そのブランチを初めて push する前 |
| PR の題と本文 | PR の作成と更新の前 |
| PR のコメント（cross-review が起票の結果を書き戻す記録を含む） | コメントの投稿と編集の前 |

承認の前に書いてよい参照は、`redmine#<番号>` の形の番号だけである。Redmine の URL（接続先のホストやパスは公開していない情報でありうる）、題から作った要約、Redmine から書き直した文は、承認を経た後にだけ出す。cross-review が起票の結果を PR のコメントへ書き戻すときも同じで、承認の前は `redmine#<番号>` と公開できる停止理由（「起票に失敗した」など）だけを書き、URL・Redmine の `errors` の文・題は書かない。

承認は、区分 `ndf-ask:redline:C5` の質問で取る（`ndf tickets publish --question`）。公開を止めた処理は、止めた公開の公開先と送り出す予定の入力のすべて（push する SHA と ref、まだ投稿していない PR やコメントの本文）を「公開の待ち」として保存する。質問は公開の待ちから作り、公開先のすべて（送り先のリポジトリと ref）、出すブランチ名・PR の題、Redmine から得た内容を含む文面（URL・要約・書き直した文）を示す。Redmine から得た内容は、要求仕様書の「チケットの要約」の節と、そこから作る題・ブランチ名・URL に限って置く。ほかの文書と PR は、その節を参照する。利用者の回答は、起動の承認と同じく hook が記録し、API キーを鍵にした署名を付ける（「データ構造」の公開の質問と回答）。`ndf tickets publish --request <ID>` がその回答を照らして承認の行を足す。ハッシュは 2 つを分けて使う。

| ハッシュ | 何を合わせた値か | 記録する場所 |
| --- | --- | --- |
| 待ちのハッシュ | 公開の待ちの識別子と、その公開先・送り出す予定の入力の全体 | 質問の文（回答の署名が及ぶ）・公開の承認の行。質問と回答と承認を、止めた 1 回の公開に結び付ける |
| 承認のハッシュ | 実際の公開先の組と、承認した Redmine から得た部分 | 公開の承認の行と見送りの行（API キーで署名する）。後の公開でも、公開先と部分が同じで、最後の行が見送りでなければ使える |

質問には、公開先のすべてと Redmine から得た部分に加えて、PR の題と本文、コメントの本文の全文を載せる。利用者が、実際に投稿される文面を見て承認できるようにするためである。

`--run` が照らすハッシュは、署名つきの承認の行にその待ちの識別子があるかで決まる。待ちのファイルにある出どころ（`held`。誰が待ちを作ったか）は署名していないので、照らし方を選ぶのには使わない。公開先の組は、push の送り先のリポジトリと ref、PR やコメントの対象のリポジトリと番号など、実際の宛先を並べたものである。

| 待ち | 照らすハッシュ | 承認の後に本文が変わっていたら |
| --- | --- | --- |
| 署名つきの承認の行にその待ちの識別子がある（質問で承認を取った待ち） | 承認の行にある待ちのハッシュ（待ちの全文から作る） | 出さない。部分のハッシュの照合へは切り替えない（利用者が見た文面のとおりにだけ出す） |
| 識別子を持つ承認の行が無い（キーを持たないプロセスが止めた待ち） | 承認のハッシュ（公開先の組と Redmine から得た部分から作る）。キーを持つプロセスが直接打つときと同じ照らし方。この行で出せるのは、push・PR の新規作成・コメントの新規投稿である。PR の更新とコメントの編集は、この行の待ちを承認のハッシュだけでは出さない。質問で承認を取り、待ちの識別子を持つ承認の行ができた後に、1 行目の照合で出す | Redmine から得た部分か公開先が変わっていれば出さない。利用者はまだ全文を見ていないので、Redmine 由来でない文の書き換えは止めない |

どちらでも、承認の行が無ければ出さずに `--question` を案内する。見送った公開は `publish.jsonl` に見送りの行を残し、同じ承認のハッシュの古い承認では通さない。公開先の組は公開先が同じかだけを表し、送り先に ref が既にあるかは含めない。そのため、あるリポジトリ向けの承認では別のリポジトリへは出せず、同じ公開先へコードだけを足す次の push では問い直さない。

以後の push・PR の作成と更新・PR のコメントの投稿と編集の前には、公開先と、出す内容の中の Redmine から得た部分の組を、承認の行のハッシュと照らす。公開先は、呼び出し側が名前で渡した値ではなく、公開する処理が実際に使う宛先（push するリモートのすべての push URL と送り先の ref、`gh` の対象のリポジトリ、NDF の GitHub のアダプターの書き込み先）から求める。リモートが複数の push URL を持てば、すべての送り先の承認が要る。Redmine から得た部分とは、「チケットの要約」の節・送り先のブランチ名・PR の題・URL・書き戻す本文の Redmine の値である。ブランチ名は、差分が空の新しいブランチの push でも照らす。変わっていなければ問わずに出し、公開先が違う・部分が変わった・増えたときだけ、変わった部分を示してもう一度問う。見送られたら出さずに止まり、見送られたことを停止理由に出す。

照らす処理を必ず通すため、呼び出し元を 2 つにする。AI がシェルツールで打つ `git push`・`gh pr create`・`gh pr edit`・`gh pr comment` は、新しい hook（`tickets-publish`）が `PreToolUse` で照らして止める。この hook は公開の待ちを消さない。シェルツールの結果からは、試行（`--dry-run`）か、実際に反映したかを確かめられず、ランタイムによっては実行の前後で同じ呼び出しを結び付ける識別子も無いためである。打ち直しの公開が通った後に残る待ちは、作業の後片付けで消える。NDF 自身が push する処理（cross-review・cross-refactoring・文書の作り直し・リリースの組み立て）と、cross-review の PR のコメントの書き戻しは、公開の直前に同じ照合を呼ぶ。どちらも `redmine` のリポジトリでだけ働く。手順は `references/redmine.md` の要求の工程の節に書く。

公開の待ちには、push の URL を保存しない。URL は認証情報を含みうるためで、`--run` は保存したリモートの名前から URL を求め直し、認証情報を含む URL と、git がもう一度読み替える URL では公開しない。認証情報を含む URL のリモートでは、公開の待ちを作らない。強制 push と ref の削除は共通原則の C4（戻せない操作）に当たる。Redmine から得た部分を含む強制 push と削除は、承認の有無によらず AI からは行わず、hook と NDF 自身の push の直前の照合が止めて、利用者が自分の端末で打つ案内を出す。`git push` は送り先の名前を別名の ref に解決しうるので、承認した ref だけが更新されることを、AI が打つ push では保証できないためである。`--run` の push は、保存した `<SHA>:<ref>` だけを `--no-follow-tags --recurse-submodules=no` で送り、承認に出ていないタグやサブモジュールを送らない。PR の更新とコメントの編集では、承認を待つ間に GitHub で本文が変わっていれば上書きせずに止める。この照合は `--run` だけが行うので、更新か編集の待ちが残っている間は、hook は元の編集コマンドの打ち直しを止めて `--run` を案内する。`--run` は、待ちごとのロックの中で、公開した結果（送った SHA、PR とコメントの番号）を承認の行と結び付けて `publish.jsonl` に記録してから、公開の待ちを消す。途中で止まった `--run` を打ち直したときは、待ちと同じものが既に出ているかを確かめてから出す。新規のコメントで前の投稿を確かめられないときは、自動で投稿し直さない。前の投稿が後から反映されないとは確定できないので、`--repost` は「2 件になりうる」と承知した利用者が選ぶ操作とし、1 回だけ出ることを保証する対象から外す。

承認の行の署名を確かめられるのは、キーを持つプロセスだけである。キーを持たないプロセス（NDF が起動した AI・レーン・前景のコマンドの子）で、Redmine から得た部分がある公開は、承認の行があってもその場では出さず、公開の待ちを書いて止まる。キーを持つ会話で `ndf tickets publish --run <待ちの識別子>` を打つと、署名つきの承認を確かめてから、保存した入力のとおりに公開する。署名を確かめずに承認の行を信じると、キーを読まずに書いた偽の行で公開が通ってしまうためである（「承認とキーで防げる範囲」）。Redmine から得た部分が無い公開（コードの push など）は、キーを持たないプロセスでもそのまま出せる。

### 作業の全体のブランチを作るコマンド

`redmine` のリポジトリでは、作業の全体のブランチの名前を NDF が組み立てて確かめる。受け取るのは今の `ndf worktree create` で、引数を足す。

| 引数・場面 | 扱い |
| --- | --- |
| `ndf worktree create --ticket <番号> --summary <要約>` | 名前を `<branch_prefix><番号>-<要約>` に組み立てて作る。`<要約>` は英小文字・数字を `-` でつないだ形（`[a-z0-9]+(-[a-z0-9]+)*`）だけを受け、違えば形を示して止まる |
| 名前を丸ごと渡す `ndf worktree create <ブランチ名>` で、`sprint/` から始まる名前を新しく切る | `redmine` のリポジトリでは止め、`--ticket` と `--summary` を示す |
| 名前を丸ごと渡す形で、`<branch_prefix>` から始まるが `<branch_prefix><数字>-<要約>` の形でない名前を新しく切る | 形を示して止める（作業の全体のブランチと判定されない名前を作らない） |
| ローカルか origin に既にあるブランチ（利用者が前から持つ `feature/foo`、`redmine` へ切り替える前に始めた `sprint/…` とその単位のブランチなど） | 上の 2 行の停止を当てず、今のとおりそのブランチの作業場所を作る。停止は新しく切るときだけに当てる |
| 課題ごとのブランチ（`feat/issue-<番号>-<名前>`） | 今のまま名前を丸ごと受ける |
| 1 つのスプリントに複数のチケットがある | `<番号>` には、スプリント実行計画の対象の先頭のチケット番号を使う。ほかのチケットは今と同じく計画と PR の本文の参照で結び付ける |
| 進め方 `fast`（スプリントブランチを作らず、実装の PR がベースブランチへ直接入る） | その実装の PR のブランチを `<branch_prefix><番号>-<要約>` にする。利用先の規約のブランチ名は、ベースブランチへ入るブランチに付くためである。作業の全体のブランチと同じく承認の検査と後片付けの保護の対象になる |

`<要約>` は呼び出し側の AI が題から作って渡す（決定 15）。

**PR が工程の PR かの判定では、`branch_prefix` を設定の履歴とも照らす。** 今の `domains/release/process_pulls.py` は、PR の head を今の設定で見分ける。工程の PR と決まらなければ、PR を開いてからマージ先が指した各コミットの `.ndf/project.json` でも見分け直す（`judge`）。この設計では、各版の設定から、`branch_strategy` に加えて `issues.primary` と `issues.redmine.branch_prefix` も読む。どれかの版で `redmine` かつ head が `<branch_prefix><数字>-` で始まれば、工程の PR とする。PR を開いた後に接頭辞を変えても、旧接頭辞の PR は工程の PR のまま承認の証跡を求められる。ある版の設定を読めない、または `issues.redmine` が壊れていて接頭辞を読めないときは、その版を「読めない版」として扱う。ほかの版で工程の PR と決まらなければ「決められない」（`UNDECIDED`）にし、工程の外とは確定しない。

**作業の全体のブランチかの判定は、すべての経路で同じ履歴を使う。** 管理先の部品の 1 つの関数（「構成要素」のブランチの判定）が、承認の検査・マージ済みの判定・後片付け・リリース処理のすべてに答える。この関数は、今の設定の接頭辞に加えて、ベースブランチの `.ndf/project.json` の履歴に現れたすべての `issues.redmine.branch_prefix` の値でも照らす。履歴は手元の `git log` で 1 回読み、同じプロセスの中では使い回す（GitHub の API は呼ばない）。履歴を読めないときは、作業の全体のブランチとして扱う（保護を外す側へ倒さない）。リリース処理は、これに加えて上の段落の PR を開いてからの版でも照らす。そのため、作業の途中で接頭辞を変えても、旧接頭辞のブランチは、どの経路でも `sprint/` と同じ保護を受ける。


## 処理の流れ

### 書き込み 1 件の流れ

```mermaid
sequenceDiagram
    participant C as 工程のコマンド（前景）
    participant L as 書き込みの記録
    participant R as Redmine
    C->>L: 起票・注記なら、同じ識別子の行を読む
    alt 反映済み
        L-->>C: 結果の番号を返す（送らない）
    else 送信中・結果不明
        C->>R: 識別子を探す
    end
    C->>L: 起票・注記なら「送信中」を足す
    C->>R: 書き込む
    C->>R: 読み直す
    C->>L: 反映済み・失敗・結果不明を足す
```

本文の更新と状態の変更は、書く前に対象を読み、同じ値なら送らない。書き込みの記録は使わない。図が描くのは書き込み 1 件の流れだけである。管理先の部品・各コマンドの読み書きの置き換え・ブランチの判定・API キーの保持・設定と表・手順書は図に含めない。

### 操作ごとの書き方

| 操作 | 書く前に読むもの | 送るもの | 読み直して確かめること |
| --- | --- | --- | --- |
| 本文の更新（進捗記録・確認の表・クリーンアップの記録・棚卸しの訂正） | チケットの本文と `updated_on`（番号ごとの手元のロックの中） | `PUT /issues/<番号>.json` の `description` だけ | 本文が送った値と同じ。読んでから書くまでの間に、別の利用者が本文を変えた履歴が無い（あれば上書きを結果に出す。下の「人の編集との重なり」） |
| 注記 | 「結果の分からない送信」のときだけ、注記の並び | `PUT /issues/<番号>.json` の `notes` だけ | 注記の並びに、同じ `ndf-id` の注記がある |
| 状態の変更（完了・やらない・開き直し） | 今の状態と `is_closed`・`closed_on` | `status_id` と、理由の注記があれば `notes` | 状態が送った ID と同じ（Redmine は許されない状態を黙って無視するので、204 でも確かめる） |
| 起票 | 無し（重複の判断は前に AI が行う。決定 12） | `POST /issues.json` の題・本文・親チケット・`--field` の項目 | 返った番号のチケットの題・本文・親チケットが送った値と同じ |
| 属性の変更（対象バージョン・親チケット） | 今の値 | 変える項目だけ | 変えた項目が送った値と同じ |

状態の変更の前提は、GitHub の今の扱いにそろえる。完了とやらないは、開いているチケットにだけ送る。既に閉じていれば送らず、閉じていたことを結果に出す。開き直しは、閉じているチケットにだけ送る。

### 人の編集との重なり

**本文の更新は、今の GitHub の本文の更新と同じく、読んでから書くまでの間の画面での編集を防げない。** Redmine の取得の応答は `lock_version` を返さないので（STD3）、「読んだ後に変わっていなければ書く」という更新を API だけでは作れない。NDF の工程どうしの重なりは、番号ごとの手元のロック（今の `BodyLocks`）で防ぐ。

その間に人が編集した場合は、上書きを見つけて結果に出す。書いた後の読み直しは `include=journals` で 1 回だけ読み、次の 2 つを確かめる。

- 本文が、送った値と同じか（反映の確かめ）
- 読んだときの `updated_on` より後に、NDF の今回の更新より前の履歴で、本文（`details` の `attr` の `description`）を変えたものがあるか

後者があれば、上書きしたことと、その履歴の番号・利用者・時刻を工程の結果に出し、Redmine の履歴から戻すよう案内する。NDF は自動で戻さない。戻す書き込みが、さらに別の編集と重なりうるためである。この扱いでよいかは「人へ残す判断」で利用者に問う。

### 結果の分からない送信

**送った結果が分からない起票と注記は、次に同じ操作を打ったときに識別子で探す。** 次の 2 つを分ける。

| 1 件 | 見分け方 | 扱い |
| --- | --- | --- |
| 送っていないことが確か | `on_send`（今の `adapters/http.py` の `RequestOptions.hooks`。ヘッダーを書き終えた直後に呼ばれる）が呼ばれる前に止まった。接続できなかった | 「失敗」にする。打ち直せば送る |
| 結果が分からない | `on_send` が呼ばれた後に応答が無い・プロセスが止まった（「送信中」のまま）。`on_send` の後に 5xx が返った。起票の成功の応答から番号を読めない。成功の応答の後の読み直しが失敗した | 「結果不明」にして止まる。打ち直したときに探す |

拒否の応答（401・403・404・422）は、Redmine が書き込みを受け付けなかったことが確かなので「失敗」にする。

打ち直したときの探し方は次のとおりである。初回の送信（記録の行が無い）では探さない。

| 1 件 | 探し方 | 読み取りの回数 |
| --- | --- | --- |
| 注記 | 宛先のチケットの注記を読む（`include=journals`） | 1 回 |
| 起票 | 設定のプロジェクトのチケットを、状態を問わず（`status_id=*`）、作成者が記録の行の利用者、作成日が記録の行の日付の前日以降に絞り、新しい順に 100 件ずつ読む | 絞った件数を 100 で割って切り上げた回数。上限は 5 回 |

見つかれば反映済みにして結果の番号を返す。見つからないとき、探索を上限まで読んでも終えられないとき、読み取りが失敗したとき、今のキーの利用者が記録の行の利用者と違うときは、送り直さずに止まる。理由には、探した範囲と、Redmine で確かめた後に `--resend` を付けて打ち直すことを出す。Redmine 側の処理が応答の後も続いていた可能性と、今のキーの利用者に見えないだけの可能性を消せないためである。Redmine の一覧は、今のキーの利用者が見えないチケットを、エラーにせず結果から除く（[一覧の権限の絞り込み](https://github.com/redmine/redmine/blob/master/app/models/issue_query.rb)）。

同じ識別子の書き込みを 2 つのプロセスが同時に始めないように、識別子ごとのロック（`writes-<識別子>.lock`。`filelock`）を、記録の行を読んでから結果の行を足すまで持つ。取れなければ、ほかの処理が書いていると出して止まる。

### キーの有無と読み書き

API キーを使うのは、利用者が `REDMINE_API_KEY` を入れて始めた会話で打つ `ndf` のコマンドだけである。`ndf` は起動の直後にキーを環境から取り出すので、`ndf` が起動する子には渡らない。プロセスごとの起動元・見分け方・読み書きは次のとおりである。

次の表の呼び名は NDF の並列開発の仕組みのものである。並列開発計画は、1 つのスプリントの作業を複数の会話へ分けて同時に進める計画である。レーンは、その計画で 1 つの作業を受け持つ会話である。リレーハブは、利用者の端末でレーンの会話を起動する `ndf relay` のプロセスである。外のオーガナイザーは、別のマシンからレーンを動かすものを指す。

| プロセス | 起動元と見分け方 | キー | 読み取り | 書き込み |
| --- | --- | --- | --- | --- |
| 前景のコマンド | 利用者がキーを入れて起動した会話で、AI がシェルツールで打つか、利用者が端末で打つ `ndf`。会話の中のサブエージェントが打つ `ndf` も含む。下の 4 つの環境変数のどれも無い | 持つ（起動の直後に取り出してメモリに持つ） | Redmine を読み、子を起動する前にコピーを置く | 直接書いて読み直す |
| 前景のコマンドが起動する子（git・gh・テスト・バックグラウンドで続く工程） | `ndf` の子。環境は `domains/relay/session_env.py` が作る | 持たない | コピーを読む | 書かない。工程の記録は手元の進行の状態から作るので、次の前景のコマンドが書く |
| NDF が起動した AI（worker・判定・相手役・修正担当・委譲の `claude -p`、Codex などの外部の AI） | `ndf` の子。`NDF_AI_CHILD` がある | 持たない | コピーを読む | 書き先・題・本文の案を結果で呼び出し元へ返す。キーを持つ呼び出し元が書く |
| `ndf relay run` が起動し直した会話 | `ndf relay run`（利用者の端末で Claude Code を動かし、文脈が一杯になる前に会話を起動し直すラッパー）の子 | 持たない | 止まる | 止まる |
| 並列開発計画のレーン（`ndf relay spawn` が起動する会話と、外のオーガナイザーのレーン） | `NDF_RELAY_PLAN` か `NDF_ORGANIZER_DIR` がある | 持たない | 止まる | 止まる |
| 人のいない実行（Factory の実行ジョブ） | `NDF_FACTORY_RUN` がある | 持たない | 止まる | 止まる |

見分けに使う 4 つの環境変数（`NDF_AI_CHILD`・`NDF_FACTORY_RUN`・`NDF_RELAY_PLAN`・`NDF_ORGANIZER_DIR`）は、今の `adapters/launch_records.py` の `unattended` が使うものと同じである。

**下の 3 行は、`redmine` のリポジトリでは工程を通せない。** 止まるときは、キーを持たないこと・キーを渡さない理由（受け入れ条件 22）・キーを入れて起動した会話で工程を進めることを停止理由に出す。`domains/relay/hub.py` の `spawn_env` は `REDMINE_API_KEY` を空文字で明示的に入れる。tmux の `new-session` は渡した名前だけを上書きするので、渡さないと、利用者がキーを入れたシェルで立てた tmux サーバーのグローバル環境のキーが、spawn した会話に残るためである。`ndf relay run` は、起動し直す会話へキーを戻さない。これらのプロセスへキーを渡すかは、受け入れ条件 22 の例外になる。この設計では実装を予定せず、「人へ残す判断」で利用者に問う。

前景の会話の中のサブエージェントは、会話の環境を受け継ぐのでキーを持つ。そのため、1 つの会話の中で並列に作業を進める使い方は、`redmine` のリポジトリでもそのまま使える。

### 承認とキーで防げる範囲

この設計が構造で防ぐのは、NDF が起動する子の環境へキーが渡ることと、キーが設定の `url` 以外へ送られることである。同じ利用者の権限で動くプロセスが、意図してキーを読み出す操作は防がない。キーを入れた会話の AI のシェルツールとサブエージェントは、環境変数からキーを読める。キーを持たないプロセスも、利用者と同じ権限で動くので、次の場所からキーを読める。

- キーを持つ会話の Claude Code や親の `ndf` の環境（`/proc/<pid>/environ`。`ndf` が起動の後に環境から取り出しても、この内容は残る）
- tmux サーバーのグローバル環境（`tmux show-environment -g`）

| AI が取りうる手段 | 防ぐか | 理由 |
| --- | --- | --- |
| NDF が起動した AI が、NDF のコマンドで Redmine へ接続する | 防ぐ | キーを持たないので、`ndf` が接続を断る |
| 転送（3xx）でキーを別のホストへ送らせる | 防ぐ | 転送を追わない |
| `.ndf/project.json` の `url` を書き換え、その場で `ndf` のコマンドを打つ | 防がない | 書き換えは C7 に当たり承認ゲートで人が見るが、PR が承認ゲートへ届く前に打ったコマンドはキーを書き換えた先へ送る（決定 5） |
| キーを読み出して、`curl` などで Redmine へ直接書く・キーを出力に出す | 防がない | キーを入れた会話の AI は環境変数から、キーを持たないプロセスは上の場所から、キーを読める |
| キーを読み出して、公開の承認（C5）の記録へ署名した偽の行を書く | 防がない | 同じ |

防ぐには、AI を動かすプロセスを別の利用者やコンテナに分けるか、会話の AI がキーを読めない置き方にする必要がある。後者は要求仕様書の「API キーは環境変数からだけ読む」（受け入れ条件 22）と両立しない。この危険をどう扱うかは「人へ残す判断」に置く。

## 非機能の実現方式

| 大項目 | 実現の仕方 |
| --- | --- |
| セキュリティ | キーはヘッダー（`X-Redmine-API-Key`）で渡し、転送を追わない。設定の `url` にだけ送る。起動の直後に環境変数から取り出すので、git・gh・AI などの子に渡らない |
| 運用・保守性 | 起票と注記は書き込みの記録が、対象・操作・結果を持つ。本文の更新と状態の変更は、Redmine の履歴に NDF のキーの利用者の変更として残る。キーは書かない |
| 可用性 | 1 回の読み書きに時間の上限（`contracts/limits/`）を掛ける。書けなかった起票と注記は下書きに残る。工程の記録は手元の進行の状態から作るので、次のコマンドが書き直す |

## 決定の記録

決定 1〜16 は [issue-5418-design-decisions.md](./issue-5418-design-decisions.md) にある。決定 7 は欠番である。承認する人が先に確かめるのは、次の 5 つである。

- 書き込みごとの承認を求めず、各操作が直接書くこと（決定 3・4）
- 共通原則の C8 の改め方（決定 6）
- 工程の記録をチケットの本文に書くこと（決定 9）
- API キーを渡す範囲（決定 8）
- GitHub に載せる内容（決定 16）

## 影響と危険

- **働く範囲**: NDF を使うリポジトリのうち、`issues.primary` が `redmine` のもの。ほかのリポジトリに及ぶ変更は、共通原則の C8 の行の改訂と、ブランチ・回答の記録の判定を 1 か所へ寄せる内部の変更だけである
- **プロジェクトごとに違うもの**: 接続先・プロジェクト・状態の ID・ブランチの接頭辞は設定で、API キーは環境変数で、必須の項目の値は書き込みごとの引数で受ける
- **当たるモード**: 工程を通すすべてのモード

| 壊れうる箇所 | 扱い |
| --- | --- |
| 番号を GitHub の Issue として読む呼び出しが残り、同じ番号の無関係な Issue か PR を書き換える | `redmine` の工程を通すテストで、GitHub の Issue の API への呼び出しが 0 件かを確かめる |
| 本文の更新で人の編集を上書きする | NDF のセクションだけを差し替える。画面での同時の編集は防げないので、読み直しで見つけて結果に出す（「人の編集との重なり」） |
| 共通原則の C8 の改訂で、正本でない課題管理への書き込みまで承認なしになる | 改訂の文は、正本と宣言した課題管理への工程の通常の操作だけを外す（決定 6）。設計とリリースの承認ゲートで人が文を確かめる |
| 回答の記録の仕組みを公開の承認へ広げて、起動の承認が壊れる | 構造を変える前に、起動の承認の今の振る舞いのテストを通す |
| 起動の直後の取り出しで、伏せ字の対象からキーが落ちる | 保持した値を伏せ字の対象に足し、テストで目立つ値を検索する |
| Redmine が本文と注記の改行を CRLF に変えて保存し、読み直しと目印の特定が外れる | 比べる前と目印を探す前に、改行を LF にそろえる（決定 10） |
| [Pull Request #5421](https://github.com/devbasex/ai-plugins/pull/5421) の設計（Redmine へ書き込まない前提）が、この設計書と同じパスに設計書を置いている | この設計は #5421 を前提にしない。両方をマージすると衝突するので、#5421 はマージしない |

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | Redmine で管理するなら `issues.primary: redmine` | 工程の記録と起票が Redmine になる。GitHub で管理するなら変わらない | `redmine` では、並列開発計画のレーン・`ndf relay run` の起動し直し・Factory で工程を通せない（決定 8） |
| モバイルアプリ | 同上 | 同上 | 同上 |
| 業務文書だけ | 同上 | `documentation` モードの記録もチケットになる | 同上 |

### このリポジトリだけの事情

- 無し（このリポジトリの `issues.primary` は GitHub のままで、設定を足さない）

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| Issue の管理先 | Issue かチケットを読み書きする先。`.ndf/project.json` の `issues.primary` が決める | 追加 |
| 本文の NDF のセクション | NDF が進捗記録と確認の表を書く、Redmine のチケットの本文の末尾の `<pre>` のまとまり。GitHub の Issue の本文の `## 進行` などに当たる | 追加 |
| 書き込みの記録 | 起票と注記ごとに、送ったかと結果を手元に残す記録。応答を受け取れなかった書き込みを打ち直すときに使う | 追加 |
| チケットのコピー | 前景のコマンドが Redmine から読んで手元に置いた題・本文・状態。キーを持たないプロセスが読む | 追加 |
| 前景のコマンド | 利用者がキーを入れて起動した会話で、AI がシェルツールで打つか、利用者が端末で打つ `ndf` のコマンド。NDF が起動した AI・レーン・人のいない実行の印の環境変数を持たない | 追加 |
| 作業の全体のブランチ | 1 回のスプリントの作業を集め、承認ゲートを通ってベースブランチへ入るブランチ。今は `sprint/<名前>` で、課題ごとのブランチ（`feat/issue-<番号>-<名前>`）はここから切る。`redmine` のリポジトリでは `<branch_prefix><番号>-<要約>` も含む | 追加 |

## テスト設計

Redmine の応答は差し替える。

### 受け入れ条件 1〜13

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| AC1 | チケットを指して始めると、題と本文が要求の工程の入力になる。生の制御文字を含む応答も読める | 制御文字を許さない JSON の読み取りに戻す |
| AC2・I5 | 要求から完了・クローズ・棚卸しまで通して、GitHub の Issue の作成・読み取り・書き換えが 0 件 | どれか 1 つの呼び出しを GitHub の実装に固定する |
| AC3 | 設定の欠け・キーの欠け・401・403・404・422・無応答が、それぞれ原因の分かる停止理由になる | 状態を 1 つの文にまとめる |
| AC4・I6 | 工程に入るたびに本文の NDF のセクションの `## 進行` が変わり、人が書いた部分と注記は変わらない。中身に `</pre>`・目印と同じ行を含んでも元の中身に戻る。人が目印を書き写した文を NDF のセクションと取り違えない。読んでから書くまでの間に別の利用者が本文を変えた履歴があると、上書きが結果に出る。改行が CRLF で返る本文でも目印を特定できる | 人が書いた部分を送り直す前に書き換える。目印を固定の文字列にする。履歴の確かめを外す。改行をそろえずに比べる |
| AC5 | 受け入れ条件の確認・クリーンアップは本文の NDF のセクションに、振り返り・起票の由来は注記に残る | 記録 1 種類を GitHub のままにする |
| AC6 | 閉じてよい判定で完了の状態になり、閉じない判定では状態が変わらない。人が先に閉じたチケットには送らない | 判定を見ずに状態を送る |
| AC7 | 重複が無ければ 1 件起票し、あれば起票せず由来の注記になる。検索を読み切れなければ重複なしとしない | 検索を閉じたチケット抜きにする |
| AC8 | 残した指摘が起票され、2 回目の実行で増えない。失敗の理由が PR の記録に残る | 指摘の識別子の検索を外す。書き戻しを外す |
| AC9 | まとめ用のチケットの 1 行目に元の一覧があり、まとめ用を閉じた後にだけ元を閉じる | 順序を入れ替える |
| AC10 | 1 回の応答の上限を超える件数の開いたチケットを全件読み、本文の訂正は本文に反映され、行わなかった操作と理由が報告に出る | 1 ページだけ読む。対応先の無い操作を黙って捨てる |
| AC11・I3 | 204 で状態が変わらない応答を失敗にする。CRLF で返る本文は、反映されていれば一致にする | 読み直しを外す。改行をそろえずに比べる |
| AC12・I4 | 応答を失った起票と注記を打ち直しても 1 件のまま。初回の送信では探索の GET が 0 回。見つからなければ送り直さずに止まり、`--resend` で送る。起票の探索は状態を問わず作成者と作成日で絞り、5 ページで終えられなければ止まる。キーの利用者が変わった後は、一覧が 0 件でも送り直さない | 送る前の識別子の検索を外す。識別子を呼び出しごとの乱数にする。初回でも探す。0 件を「無い」とする |
| AC13 | 422 で値を作らず下書きが残り、`--draft` と `--field` で値を足すと起票できる。表に無い `--field` を断る | 既定値を入れる。下書きを消す。許可の表を外す |

### 受け入れ条件 14〜25

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| AC14 | `redmine` の工程を通す間に、`AskUserQuestion` の質問が出ず、書き込みが止まらない | 書き込みの前に質問を返す |
| AC15 | 共通原則の C8 の行が、正本と宣言した課題管理への工程の通常の操作を外す文になっている（文書の確かめ。`.md` の文言を固定するテストは書かない） | — |
| AC16・I1 | `NDF_AI_CHILD`・`NDF_RELAY_PLAN`・`NDF_FACTORY_RUN` のある環境と、`ndf relay run` が起動し直した会話の `ndf` は、Redmine への接続が 0 件で、キーが無いことを理由に止まる。NDF が起動した AI が返した書き込みの案は、起動したコマンドが書く | キーの無いプロセスでコピーの代わりに接続する。書き込みの案を捨てる |
| AC17 | Redmine が無応答のとき、工程の記録は手元の進行の状態に残り、次のコマンドで本文に書き直される。起票と注記は下書きに残る | 書けなかった記録を捨てる。下書きを残さない |
| AC18 | 承認ゲートの定義が 2 つのまま | 承認ゲートを足す |
| AC19 | 作業の全体のブランチが、設定の `branch_prefix` を使った `<branch_prefix><番号>-<要約>` になる（`ndf worktree create --ticket --summary`。`fast` の実装の PR のブランチも同じ）。新しく切る、要約の形が違う名前と、`redmine` での `sprint/` の名前は止まる。既にあるブランチの作業場所は作れる。`branch_prefix` に `feat/` など NDF の接頭辞を設定すると、設定の検査で止まる | `sprint/` を作る。接頭辞を `feature/` に固定する。要約の形を確かめない |
| AC20 | そのブランチが承認の検査・マージ済みの判定・後片付けで `sprint/` と同じ扱いになる。PR を開いた後に `branch_prefix` を変えても、旧接頭辞の PR は工程の PR と判定される。接頭辞を読めない版がある PR は工程の外と確定しない | どれか 1 か所を接頭辞の直接の比較に戻す。今の設定の接頭辞だけで見分ける |
| AC21 | 対象の番号を `#<番号>` や closing keywords で書いたコミット・PR の題・PR の本文が止まる。本文とコミットが正しく、題だけに `#<番号>` がある PR の作成と更新も止まる | 参照の形を `#<番号>` にする。題の検査を外す |
| AC22・I1・I2 | 目立つ値のキーが、出力・書いたファイル・送る本文・子の環境と引数に現れない。`ndf relay spawn` の環境は `REDMINE_API_KEY` を空文字で持ち、`ndf relay run` は起動し直す会話にキーを戻さない。NDF が起動した AI とレーンの `ndf` は Redmine へ接続せずに止まる。設定の `url` と違うホストへの転送を追わない | 取り出しを外す。伏せ字の対象に足さない。spawn の環境でキーを上書きしない。キーの無いプロセスで接続する |
| AC23・AC24・I7 | 今あるテストがすべて通り、`markdown` の値でも今と同じ呼び出しになる | `redmine` 以外を管理先の分岐で変える |
| AC25 | テストが実際のサーバーへ接続しない | 差し替えを外すと接続の拒否で落ちる |
| 公開の前の確かめ | C5 の承認の前に push する差分・ブランチ名・PR の題・PR のコメント（cross-review の起票の記録を含む）に、Redmine の URL・題から作った要約・書き直した文が出ない。承認の後に「チケットの要約」の節を変えると、push の前にもう一度問う。リポジトリ A 向けの承認では、リポジトリ B のリモートへの push が止まる。シェルツールの `git push` と NDF 自身の push の両方が止まる | 最初の push だけを確かめる。ブランチ名を確かめない。公開先をハッシュから外す。PR のコメントを確かめない |
| ブランチの保護の履歴 | 作業の途中で `branch_prefix` を変えても、旧接頭辞のブランチが承認の検査・マージ済みの判定・後片付けで保護される | 今の設定の接頭辞だけで判定する |
| チケットを指す URL | 同じホストで別のベースパスの URL、ポートの違う URL を止め、大文字のホストと末尾の `/` は受ける | ホストだけで比べる |
| コピーの期限 | 24 時間を過ぎたコピーをキーの無いプロセスが読めない。401・403・404 の後にそのチケットのコピーが消える。接続先を変えると、旧接続先のコピーを読まない | 期限を外す。コピーを番号だけで置く |


詳細設計は [issue-5418-design-detail.md](./issue-5418-design-detail.md) にある。新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるので、別ファイルにした。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5418 | 実装する | — | `plugins/ndf/src/ndf/core/tracker.py`、`plugins/ndf/src/ndf/adapters/redmine.py`、`plugins/ndf/src/ndf/adapters/http.py`、`plugins/ndf/src/ndf/adapters/git.py`、`plugins/ndf/src/ndf/domains/tickets/__init__.py`、`plugins/ndf/src/ndf/domains/tickets/read.py`、`plugins/ndf/src/ndf/domains/tickets/write.py`、`plugins/ndf/src/ndf/domains/tickets/cli.py`、`plugins/ndf/src/ndf/domains/tickets/answers.py`、`plugins/ndf/src/ndf/domains/tickets/publish.py`、`plugins/ndf/src/ndf/core/issue_body.py`、`plugins/ndf/src/ndf/adapters/launch_records.py`、`plugins/ndf/src/ndf/domains/hooks/guards/launch_answer.py`、`plugins/ndf/src/ndf/domains/hooks/guards/tickets_publish.py`、`plugins/ndf/src/ndf/cli.py`、`plugins/ndf/src/ndf/adapters/run_log.py`、`plugins/ndf/src/ndf/domains/relay/session_env.py`、`plugins/ndf/src/ndf/domains/relay/hub.py`、`plugins/ndf/src/ndf/domains/worktree/create.py`、`plugins/ndf/src/ndf/domains/worktree/cli.py`、`plugins/ndf/contracts/schemas/io/worktree.args.schema.json`、`plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/src/ndf/progress/records.py`、`plugins/ndf/src/ndf/progress/issue_values.py`、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/units_criteria.py`、`plugins/ndf/src/ndf/progress/units_guard.py`、`plugins/ndf/src/ndf/progress/model.py`、`plugins/ndf/src/ndf/progress/plan/idle.py`、`plugins/ndf/src/ndf/progress/plan/report.py`、`plugins/ndf/src/ndf/core/refs/__init__.py`、`plugins/ndf/src/ndf/core/issue_docs.py`、`plugins/ndf/src/ndf/core/requirements_decide.py`、`plugins/ndf/src/ndf/core/run_trailer_decide.py`、`plugins/ndf/src/ndf/core/worker.py`、`plugins/ndf/src/ndf/domains/loop/acceptance.py`、`plugins/ndf/src/ndf/domains/loop/acceptance_release.py`、`plugins/ndf/src/ndf/domains/records/cli.py`、`plugins/ndf/src/ndf/domains/records/close_release.py`、`plugins/ndf/src/ndf/domains/records/cleanup_stage.py`、`plugins/ndf/src/ndf/domains/release/acceptance_record.py`、`plugins/ndf/src/ndf/domains/release/acceptance_prune.py`、`plugins/ndf/src/ndf/domains/release/record_read.py`、`plugins/ndf/src/ndf/domains/release/process_pulls.py`、`plugins/ndf/src/ndf/domains/release/assemble.py`、`plugins/ndf/src/ndf/domains/materials/cli.py`、`plugins/ndf/src/ndf/domains/crossreview/leftover.py`、`plugins/ndf/src/ndf/domains/crossreview/cli.py`、`plugins/ndf/src/ndf/domains/crossreview/cli_report.py`、`plugins/ndf/src/ndf/domains/crossreview/push.py`、`plugins/ndf/src/ndf/domains/crossrefactor/local_gate.py`、`plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py`、`plugins/ndf/src/ndf/domains/docrebuild/gate.py`、`plugins/ndf/src/ndf/domains/backlog/issues_redmine.py`、`plugins/ndf/src/ndf/domains/backlog/cli.py`、`plugins/ndf/src/ndf/domains/backlog/actions.py`、`plugins/ndf/src/ndf/domains/backlog/reparent.py`、`plugins/ndf/src/ndf/domains/backlog/settle.py`、`plugins/ndf/src/ndf/domains/backlog/tables.py`、`plugins/ndf/src/ndf/domains/worktree/merged_decide.py`、`plugins/ndf/src/ndf/domains/worktree/cleanup.py`、`plugins/ndf/contracts/schemas/ndf-settings/project.schema.json`、`plugins/ndf/skills/development-workflow/schemas/project.schema.json`、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/contracts/domains/entrypoints.json`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/hooks/guards.json`、`plugins/ndf/contracts/schemas/io/tickets.args.schema.json`、`plugins/ndf/contracts/schemas/io/tickets.result.schema.json`、`plugins/ndf/contracts/schemas/io/progress.args.schema.json`、`plugins/ndf/contracts/limits/redmine.request.json`、`plugins/ndf/contracts/data/ndf-common-principles.md`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/skills/development-workflow/references/redmine.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/skills/out-of-scope/SKILL.md`、`plugins/ndf/skills/requirements-design/SKILL.md`、`plugins/ndf/skills/backlog-refinement/SKILL.md`、`plugins/ndf/skills/progress-tracking/SKILL.md`、`plugins/ndf/skills/retrospective/SKILL.md`、`plugins/ndf/skills/worktree/SKILL.md`、`plugins/ndf/tests/core/test_tracker.py`、`plugins/ndf/tests/adapters/test_redmine.py`、`plugins/ndf/tests/domains/tickets/test_write.py`、`plugins/ndf/tests/domains/tickets/test_cli.py`、`plugins/ndf/tests/domains/tickets/test_publish.py`、`plugins/ndf/tests/domains/tickets/test_workflow.py`、`plugins/ndf/tests/domains/backlog/test_issues_redmine.py`、`docs/glossary/glossary.json`、`docs/glossary.md`、`docs/glossary/ndf-workflow.md` |

## 人へ残す判断

次の判断は、NDF の共通原則で必ず人の承認が要る操作（レッドライン）に当たるか、利用者の要求の範囲を決めるので、この設計では決めず、設計の承認で決める。区分はどれも `needs_user` である。表の C の番号はレッドラインの番号である。

- C1: 秘密（トークン・キー・認証情報）に触れる
- C5: 他のリポジトリへ公開する
- C7: 利用者の設定（`.ndf/`）を書き換える
- C8: 外部の課題管理（Redmine など）へ書き込む

| 判断 | 当たるレッドライン | なぜ当たるか |
| --- | --- | --- |
| 共通原則の C8 の行を「`issues.primary` で正本と宣言した課題管理への工程の通常の操作（起票・注記・状態の変更・本文の更新・クローズ）は除く」と改める（決定 6）。この設計 PR の設計承認ゲートで文を確かめ、その版のリリース承認ゲートでもう一度確かめる | C8 | 必ず人の承認が要る操作の表を改める |
| 本文の更新で、読んでから書くまでの間の画面での人の編集を上書きしうる。今の GitHub の本文の更新と同じ扱いで、上書きは読み直しで見つけて結果に出し、自動では戻さない。この扱いでよいか、同時の編集を保護できない更新は書かずに止めるかを決める（決定 9・「人の編集との重なり」） | C8 | 正本の本文で、人の編集が NDF の書き込みに置き換わりうる |
| `ndf relay run` が起動し直した会話・並列開発計画のレーン・外部のオーガナイザーのレーン・Factory の実行には API キーを渡さず、`redmine` のリポジトリではこれらで工程を通せない（決定 8）。渡すなら受け入れ条件 22 の例外になり、どのプロセスにどう渡すかの設計が別に要る。前のレビューで保留にした 2 件（Factory と、外部のオーガナイザーのレーンからの送信）も、送信待ちを外した後に再判定した。キーを持たないので書けないことは変わらず、同じこの判断にまとまった | C1 | 秘密を渡すプロセスの範囲を決める |
| API キーは設定の `url` にだけ送り、接続先の変更は `.ndf/` の変更として承認ゲートで人が見る（決定 5）。AI が作業の中で `url` を書き換えて打ったコマンドは、承認ゲートの前にキーを書き換えた先へ送りうる | C1・C7 | 秘密の送り先を決める設定の守り方を決める |
| Redmine から読んだ内容を書き直して GitHub の文書へ載せる（原文は載せない。初めて push する前に、載せる先と文面を C5 の質問で確かめる。決定 16） | C5 | Redmine の読み手に限られた内容が、別の読み手を持つ場所へ出る |
| 同じ利用者の権限で動く AI が、意図してキーを読み出し、NDF を通さずに Redmine へ書く・キーを出力に出す・公開の承認の記録へ偽の行を書く危険を残す（「承認とキーで防げる範囲」）。手当ての候補は、AI を動かすプロセスを別の利用者やコンテナに分けること、hook でシェルツールの `REDMINE_API_KEY` の参照を止めること（言い換えた呼び出しは止められない）、会話にキーを入れない置き方へ要求を変えること（受け入れ条件 22 の「環境変数からだけ読む」を変える）である | C1 | 秘密が会話の AI に見える |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 実在の Redmine での 1 件の取得と書き込みの権限 | 要求仕様の前提 1・2。リリース後テストで、試してよいチケット 1 件で分かる |
| 利用先の Redmine のバージョンでの応答の形（`status.is_closed`・`closed_on`・親チケット・`journals` の `details`） | 現行のソースで確かめた。利用先のバージョンはリリース後テストで分かる |
| `<pre>` の NDF のセクションの画面での見え方 | ソースでは両方の書式が中身を加工しない。利用先の画面はリリース後テストで分かる |
| コピーを作る GET の時間と、工程 1 回の GET の回数 | テストはサーバーに接続しないので測れない。リリース後テストで、実在のチケット 1 件で工程を通して測る |
| 必須の項目の 422 の文から、利用者が項目の指定の名前を決められるか | 利用先の言語と項目の定義で変わる。リリース後テストの起票で分かる |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | Redmine の API の約束と、確実な送信の形が設計を決める |
| 主要な製品 | 調べる | 外部のチケットと GitHub の併用と、AI の操作の許可の持ち方に先例がある |
| ライブラリとサービス | 調べる | Redmine のクライアントと、確実な送信の仕組みに既存のものを使うかを決める |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | Redmine REST API | キーはヘッダー `X-Redmine-API-Key` で渡せる。一覧は 1 回 100 件までで `total_count` を返す。入力の誤りは 422 と `errors`。取得は注記（journals）を含められ、検索の API は開いた・閉じた Issue を対象にできる | 全件はページを送って読む。422 の文をそのまま出す | https://www.redmine.org/projects/redmine/wiki/Rest_api 、https://www.redmine.org/projects/redmine/wiki/Rest_Issues 、https://www.redmine.org/projects/redmine/wiki/Rest_Search （2026-12-08） |
| STD2 | Redmine の書式の処理 | Textile は `pre` の中を加工しない。注記を更新する API（`PUT /journals/:id`）が現行のソースにある | 記録を `pre` で囲む。注記の更新は使わない | https://raw.githubusercontent.com/redmine/redmine/master/lib/redmine/wiki_formatting/textile/redcloth3.rb 、https://raw.githubusercontent.com/redmine/redmine/master/config/routes.rb （2026-12-08） |
| STD3 | Redmine の現行のソース | 許されない状態の指定は無視して成功にする。取得の応答は `status.is_closed` と `closed_on` を持ち、`lock_version` を持たない。バージョンの説明は 255 文字まで。本文は保存のときに改行を CRLF へそろえる（`Issue#description=`） | 読み直しを必須にする。順位の表を書かない。比べる前に改行を LF にそろえる | https://raw.githubusercontent.com/redmine/redmine/master/app/models/issue.rb 、同 `app/views/issues/show.api.rsb` 、同 `app/models/version.rb` （2026-12-08） |
| STD4 | Transactional Outbox と Idempotency-Key | 送る内容を先に記録してから別の処理が送る。再送がありうるので受け手か送り手が識別子で重複を除く。冪等キーのヘッダーは IETF の草案の段階 | 起票と注記の識別子の行と、書き込みの記録。送る内容を溜めて別の処理が送る Outbox の形は採らない（決定 3） | https://microservices.io/patterns/data/transactional-outbox.html 、https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/ （2026-12-08） |
| STD5 | CommonMark と GitHub の自動リンク | `pre` で始まる HTML ブロックは中身を Markdown として解釈しない。GitHub は `#番号` を Issue と PR へリンクする | Markdown の利用先でも `pre` を使う。GitHub には `redmine#番号` を書く | https://spec.commonmark.org/0.31.2/ 、https://raw.githubusercontent.com/github/docs/main/content/get-started/writing-on-github/working-with-advanced-formatting/autolinked-references-and-urls.md （2026-12-08） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | Linear の GitHub 連携 | ブランチ名の形を設定で選び、PR とコミットの語で結び付ける。Issue の同期は両方にコピーを作る | ブランチ名に番号を持たせる。コピーを作る同期は採らない（2 か所の管理が残る） | https://linear.app/docs/github （2026-12-08） |
| PRD2 | Claude Code の許可 | 操作の前に利用者へ問い、「以後は聞かない」の許可は利用者の手元の設定に保存する | 変更要求の前は、先の許可を利用者のマシンの記録に持つ案に使った。この版では書き込みごとの許可を持たないので使わない（決定 4） | https://code.claude.com/docs/en/permissions.md （2026-12-08） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | python-redmine | 2.5.0 | Apache 2.0 | 2024-03-31 | 無し（アーカイブされていない） | 読み書きできるが、requests の依存が増える | https://pypi.org/pypi/python-redmine/json 、`gh api repos/maxtepkeev/python-redmine` （2026-12-08） |
| LIB2 | httpx（今の依存。0.28.1 に固定） | 最新は 0.29.0 | BSD-3-Clause | 2026-11-26 | 無し | 満たす。今のアダプターを使う | https://pypi.org/pypi/httpx/json 、`plugins/ndf/pyproject.toml` （2026-12-08） |
| LIB3 | mcp-redmine（MCP サーバー） | 2026.10.15.204909 | MPL-2.0 | 2026-10-15 | 無し（アーカイブされていない） | AI の外のコマンドから呼べない | https://pypi.org/pypi/mcp-redmine/json 、`gh api repos/runekaagaard/mcp-redmine` 、ライセンスは同コマンドの `license.spdx_id` （2026-12-08） |
| LIB4 | DBOS（今の依存。3.4.0 に固定） | 最新は 3.7.0 | MIT | 2026-11-24 | 無し | 再開と再試行は満たすが、この設計は書いた後の読み直しと識別子で足り、キューを要らない（決定 3） | https://pypi.org/pypi/dbos/json 、`plugins/ndf/pyproject.toml` （2026-12-08） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| 注記の更新の API が入った Redmine のバージョン | 現行のソースの経路の定義を読んだ | 導入のバージョンは調べていない。注記の更新は使わない |

調べた量: 候補 11 件・取得の試み 30 回。
