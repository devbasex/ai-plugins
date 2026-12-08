# development-workflow: Redmine のチケットを、GitHub の Issue と同じ運用で読み書きできる（#5418）

これまでの工程は対象を GitHub の Issue としてしか読み書きできず、Redmine でチケットを管理する利用先は、チケットごとに GitHub の Issue を作って 2 か所で管理していた。
この設計では、`.ndf/project.json` の `issues.primary` が `redmine` のリポジトリで、読み取り・進捗記録・クローズ・起票・棚卸しを Redmine のチケットに対して行う。
Redmine への書き込みはすべて「送信待ち」（まだ送っていない書き込みの記録）に積み、承認を確かめる 1 つの処理だけが送って読み直す。
採らなかった案は「決定の記録」に、Redmine の API と使えるライブラリの調査は末尾の「外部の調査」にある。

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
| 本文の読み書きを差し替えるインターフェース（`BodyStore`）はあるが、実装は GitHub の 1 つ | `core/issue_body.py` |
| 起票先のインターフェースはあるが、実装は GitHub の 1 つ | `domains/crossreview/leftover.py` |
| 棚卸しの読み書きは GitHub 向けの 1 モジュールに集まる | `domains/backlog/issues_gh.py` |
| 利用者の回答を hook が記録し、その記録だけを承認とする仕組みがある（起動の設定 `.ndf/launch.json` の承認） | `adapters/launch_records.py`・`domains/hooks/guards/launch_answer.py` |
| HTTP は 1 つのアダプターが持つ。`request_json` はリダイレクトを追わず、時間の上限を持つ | `adapters/http.py` |

## 文脈と制約

- `issues.primary` が `redmine` 以外（`github`・未設定・`markdown` など）のリポジトリでは、振る舞いを変えない
- 外部のチケット管理への書き込みは、共通原則の C8 で人の承認が必要な操作である。承認ゲート（設計とリリースの 2 つ）は増やさない
- Redmine の API キーは環境変数からだけ読み、NDF が起動する子のプロセスと出力に出さない
- Pull Request・レビュー・マージ・リリースは GitHub のまま行う
- 工程のコマンド・状態の記録・文書のファイル名は番号を整数で持つ。この型は変えない
- HTTP は既存のアダプター（httpx）を通し、依存を足さない
- Redmine の本文の書式（Textile か Markdown か）は利用先の設定で決まり、NDF からは分からない
- テストは Redmine のサーバーに接続しない

## 解き方の全体像

```mermaid
graph TB
    CMD["工程のコマンド"] --> TR["Issue の管理先（issues.primary で選ぶ）"]
    TR -->|"redmine 以外"| GH["GitHub の Issue（今のまま）"]
    TR -->|"redmine の読み取り"| CP["チケットのコピー"]
    TR -->|"redmine の書き込み"| Q["送信待ち"]
    Q --> SD["送る処理（承認を確かめる）"]
    SD --> RM["Redmine（送って読み直す）"]
    RM --> CP
```

この設計では次の形にする。

- 番号の意味と読み書きの先は「Issue の管理先」の部品 1 つが決め、工程の各コマンドは GitHub か Redmine かを自分で判定しない
- Redmine へ書き込むリクエストを出すのは、送信待ちを送る処理だけにする。承認の確認・二重の防止・読み直しをここに 1 回だけ作る
- 承認は、hook が記録した利用者の回答か、利用者が端末で打つ確認だけで成り立つ。AI がコマンドの引数や設定を変えても成り立たない。この設計で防げない手段は「承認とキーで防げる範囲」に書く
- API キーを持つのは、利用者が `REDMINE_API_KEY` を入れて始めた会話と、そこで打つ `ndf` のコマンドだけにする。NDF が起動するほかのプロセスはコピーを読み、書き込みを送信待ちに積む

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| NDF の開発ワークフロー | Issue の管理先・記録ブロック・送信待ち・接続の承認・チケットのコピー |

Redmine との関係は腐敗防止層（Anticorruption Layer）にする。Redmine の API の形（`issue.subject`・`journals` など）は、Redmine のアダプターの中だけで扱う。ほかのモジュールは NDF の語（題・本文・注記・閉じているか）を受け取る。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 管理先の設定 | 人（`.ndf/project.json`） | `issues` | — | 管理先の種類・URL・プロジェクト・状態の ID・承認の取り方 |
| 接続の承認 | 人の回答（記録するのは hook か端末の確認） | リポジトリと設定のハッシュ | 承認の行 | 承認者・時刻 |
| 送信待ち | 積むのは工程のコマンド、状態を進めるのは送る処理 | 書き込み 1 件の識別子 | 状態の行（追記だけ） | 操作・宛先・内容 |
| チケットのコピー | Redmine を読んだコマンド | チケット番号 | — | 題・本文・記録ブロック・注記・状態 |

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | 送信待ち | NDF が出す Redmine への POST・PUT・PATCH・DELETE は送る処理だけが出し、接続の承認と、承認の取り方（都度承認・設定で許可）に応じた承認を確かめた書き込みだけを送る。会話の AI が NDF を通さずに出すリクエストは、この条件の外である（「承認とキーで防げる範囲」） | 送らずに送信待ちに残す |
| I2 | 接続の承認 | API キーは、承認した設定の URL にだけ送る | 送らずに止まる |
| I3 | 送信待ち | 読み直して反映を確かめるまで、反映済みにしない | 失敗の状態にして理由を残す |
| I4 | 送信待ち | 同じ識別子の起票と注記は、Redmine に 2 件にならない | 送る前に識別子を探し、あれば送らない |
| I5 | 管理先の設定 | `redmine` のリポジトリでは、NDF は GitHub の Issue を作らず・書き換えず・クローズしない | テストで落とす |
| I6 | 送信待ち | 進捗記録などの記録は、本文の記録ブロックの外を変えない | 区画を特定できなければ送らずに止まる |
| I7 | 管理先の設定 | `redmine` 以外の値と未設定では、GitHub への呼び出しも出力も変わらない | 今あるテストがそのまま通る |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | 利用者が Redmine のチケットを指して工程を始めた | 利用者 | 参照を解く処理 |
| E2 | NDF が設定から管理先が Redmine だと読んだ | 管理先の部品 | 工程の各コマンド |
| E3 | NDF がチケットの題と本文を読んでコピーに置いた | Redmine のアダプター | 要求の工程・工程の差し込み |
| E4 | 工程がチケット番号からブランチを作った | 作業場所の用意 | 工程の出力の検査 |
| E5 | NDF が書き込みの承認を得た | hook・端末の確認・接続の承認 | 送る処理 |
| E6 | NDF がチケットへ記録を書いた | 送る処理 | 呼び出し側の結果・PR の記録 |
| E7 | NDF がチケットを起票した | 送る処理 | 範囲外の起票・cross-review・まとめ |
| E8 | NDF がチケットの状態を完了へ変えた | 送る処理 | 完了の判定 |
| E9 | 棚卸しがチケットの判定を反映した | 送る処理 | 棚卸しの報告 |

## 機能一覧

| # | 機能 | 誰が使うか |
| --- | --- | --- |
| F1 | Redmine のチケットを指して工程を始め、完了まで通す | 開発者 |
| F2 | Redmine への書き込みの内容を見て、承認するか見送る | 開発者 |
| F3 | 承認の取り方と接続先を設定し、このマシンで承認する | リポジトリの管理者・開発者 |
| F4 | 範囲外の起票・残した指摘の起票・まとめ・棚卸しを Redmine に行う | 開発者 |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| Issue の管理先（新設 `core/tracker.py`） | 設定から種類を決める。参照の書き方・URL・GitHub に書く形・作業の全体のブランチかの判定と、操作のインターフェースを持つ。HTTP を知らない |
| Redmine のアダプター（新設 `adapters/redmine.py`） | REST API の呼び出しと応答の変換。失敗を原因の分かる理由にする。設定は読まず、URL・キー・時間の上限を引数で受ける |
| 送信待ちと送る処理（新設 `domains/tickets/`） | 送信待ちの記録・記録ブロックの重ね合わせ・承認の確認・二重の防止・送信・読み直し。`ndf tickets` のサブコマンドを持つ |
| 本文の保存先（`core/issue_body.py`） | `BodyStore` の Redmine の実装を足す。読み書きの対象は記録ブロックだけである |
| 回答の記録（`adapters/launch_records.py`・`domains/hooks/guards/launch_answer.py`） | 起動の承認と接続・書き込みの承認が同じ記録の仕組みを使うように広げる |
| API キーの保持（`cli.py`・`adapters/run_log.py`・`domains/relay/session_env.py`） | 起動の直後に環境変数から取り出してメモリに持ち、伏せ字の対象に足す |
| 工程の記録と差し込み（`progress/command.py`・`run.py`・`records.py`・`issue_values.py`・`invoke.py`・`units_criteria.py`） | チケットを指す書き方を受け、管理先の部品を通して読み書きする。反映と送信待ちを区別して結果に出す |
| 受け入れ条件・完了・クローズ（`domains/loop/acceptance*.py`・`domains/records/cli.py`・`close_release.py`・`cleanup_stage.py`・`domains/release/acceptance_prune.py`・`domains/materials/cli.py`） | 判定の規則は変えず、入力の読み取りと書き込みを管理先の部品に替える |
| 起票（`domains/crossreview/leftover.py`・`cli.py`・`cli_report.py`） | 起票先のインターフェースの Redmine の実装を使う。結果を PR の起票の記録に書き戻す |
| 棚卸し（`domains/backlog/`） | 読み書きを GitHub の実装と Redmine の実装で差し替える（新設 `issues_redmine.py`）。対応先の無い操作は理由を報告に出す |
| GitHub に書く参照（`progress/issue_values.py`・`core/issue_docs.py`・`requirements_decide.py`・`run_trailer_decide.py`・`worker.py`・`domains/release/acceptance_record.py`・`record_read.py`） | `redmine#<番号>` と URL を書いて読む。`#<番号>` だけの形を検査で止める |
| ブランチの判定（`progress/model.py`・`units_guard.py`・`domains/worktree/merged_decide.py`・`cleanup.py`・`domains/release/process_pulls.py`） | `sprint/` を自分で比べるのをやめ、作業の全体のブランチかを 1 つの関数に聞く |
| GitHub の Issue を番号で読む箇所（`progress/plan/idle.py`・`report.py`・`core/refs/__init__.py`） | `redmine` では読まない |
| 設定と表（`contracts/` のスキーマ・環境変数・サブコマンド・状態のファイル・時間の上限） | 設定の項目・`REDMINE_API_KEY`・新しいサブコマンドと保存先を足す |
| 共通原則と手順書（`contracts/data/ndf-common-principles.md`・新設 `skills/development-workflow/references/redmine.md`・各 Skill） | C8 の承認の取り方を 1 文足す。`redmine` の手順は参照 1 本にまとめ、各 Skill は 1 行で指す |

```mermaid
graph TB
    CMD["progress・domains の各コマンド"] --> TR["core/tracker"]
    CMD --> TK["domains/tickets（送信待ち・承認・送る処理）"]
    TK --> TR
    TK --> RM["adapters/redmine"]
    TK --> AP["adapters/launch_records（回答の記録）"]
    RM --> HTTP["adapters/http"]
```

依存は上から下だけにする。`domains/crossreview` と `domains/backlog` は管理先の部品のインターフェースを受け取り、Redmine のアダプターを直接読まない。

## データ構造

送信待ち・接続の承認・チケットのコピーの 3 つは、Redmine の本文や承認を含むので、利用者の状態の保存先に置き、所有者だけが読み書きできるようにする。保存先は表 `contracts/domains/ndf-files.json` の場所 `state-root`（既定は `~/.local/state/ndf/`。`NDF_STATE_HOME` か `XDG_STATE_HOME` があればその下）の `tickets/<所有者>/<リポジトリ>/` で、ファイルは `0600`、ディレクトリは `0700` で作る。開いた後に、起動の承認の記録と同じく所有者だけのファイルかを確かめ（`adapters/launch_records.py` の `private_to_me`）、違えば読まずに止まる。リポジトリと worktree の中には置かない。

| データ | 保存先（`tickets/<所有者>/<リポジトリ>/` の下） | 形 | 主な項目 | 書き方 |
| --- | --- | --- | --- | --- |
| 送信待ち | `outbox.jsonl` | JSON Lines | 識別子・操作（記録ブロック / 注記 / 状態 / 起票 / 属性の変更 / 本文の差し替え）・宛先・内容・結果を待つか・承認の取り方と承認の識別子・状態・理由・結果の URL・結果を書き戻す先・本文の差し替えでは積んだ時点の区画の外の本文のハッシュ | 状態が変わるたびに 1 行足す。今の値は同じ識別子の最後の行 |
| 接続の承認 | `approvals.jsonl` | JSON Lines | 設定のハッシュ・承認か取り消しか・承認者・時刻・承認の行の署名 | 追記だけ。有効なのは最後の 1 行だけ（下の段落） |
| チケットのコピー | `copies/<番号>.json` | チケットごとの JSON | 題・本文・注記・状態と `is_closed`・`closed_on`・プロジェクト・読んだ時刻 | 読んだら置き換える |

送信待ちの行は消さない。書き込みを後から「対象・操作・承認の取り方」でたどる記録を兼ねる（要求仕様の非機能の条件）。

**送信待ちの識別子は、同じ書き込みなら何度積んでも同じ値になるように決める。** 識別子は、リポジトリ・宛先・操作・由来の鍵を並べた値のハッシュ（SHA-256 の先頭 16 文字）である。内容（AI が書く本文や題）は、打ち直しのたびに言い回しが変わりうるので含めない。由来の鍵は、積むコマンドが次の表のとおりに作る。

| 操作 | 由来の鍵 |
| --- | --- |
| 記録ブロック | 無し（宛先ごとに 1 件で、新しい内容は古い行を置き換える。下の段落） |
| 注記 | 注記の種類（振り返り・クリーンアップ・起票の由来など）と、その注記の元になった工程の対象（PR の番号や由来のチケット番号） |
| 状態 | 変える先の状態の ID |
| 起票 | cross-review の残した指摘では PR の番号と指摘の識別子。まとめでは元のチケット番号の並び。範囲外の起票では、`add create --key <鍵>` で呼び出し側の AI が渡す鍵（元のチケット番号と、範囲外の項目の短い名前） |
| 属性の変更 | 属性の名前と変えた後の値 |
| 本文の差し替え | 差し替えた後の本文のハッシュ |

積む操作は、同じ識別子の行が「取り下げ」以外の状態で既にあれば、積まずにその行の状態と結果の URL を返す。「取り下げ」なら積まずに、取り下げ済みと返す（利用者が取り下げたものを AI の打ち直しで戻さない。戻すのは `edit --retry` だけ）。起票と注記の末尾に書く `ndf-id` の行（決定 10）にも、この識別子を使う。そのため、止まった工程のコマンドを打ち直しても、応答を失った後に打ち直しても、cross-review を打ち直しても、行は増えず、反映済みなら結果の URL を読んで先へ進める。

送信待ちの 1 件の状態は、次の 8 つである。

| 状態 | 意味 | 送る処理が送るか | `pending` に出すか |
| --- | --- | --- | --- |
| 送信待ち | まだ送っていない。キーを持たないプロセスが積んだ行と、人へ問えない実行で積んだ行もこの状態のまま残る | 承認があれば送る | 出す |
| 送信中 | 送る処理が送り始めた | — | 出す |
| 保留 | 重複の候補か、積んだ後に前提が変わった | 送らない | 出す |
| 失敗 | 拒否・無応答・読み直しの不一致 | 送らない | 出す |
| 見送り | `sync` が承認の質問を返し、利用者が「見送り」と答えた（`sync --request` が照らした回答）。または端末の確認で利用者が承認しなかった | 送らない | 出す |
| 反映済み | 読み直しで反映を確かめた | 送らない | 出さない |
| 置き換え済み | 同じ宛先の記録ブロックの新しい 1 件に中身を引き継いだ | 送らない | 出さない |
| 取り下げ | 利用者が取り下げた | 送らない | 出さない |

「見送り」になるのは、利用者に問うて断られたときだけである。キーを持たないプロセスや人へ問えない実行（「キーの有無と読み書き」の表の 3 行目以降）は質問を作らないので、その書き込みは「送信待ち」のまま残り、後でキーを持つ会話の `sync` が送る。受け入れ条件 15 の「人へ問えない実行のときは書き込まない。内容は残り、成功と記録しない」は、この「送信待ちのまま残り、積んだ工程は成功と記録せずに止まる」ことで満たす。

**接続の承認は、リポジトリごとに最後の 1 行だけが有効である。** 最後の行が承認で、そのハッシュが今の設定のハッシュと同じで、署名が正しいときだけ承認がある。署名は、承認の行の中身に対する API キーを鍵にした HMAC-SHA256 である。承認の行を書く `connect` と、都度承認の回答を記録する hook は、キーを持つ会話の中で動くので署名を作れる。キーを持たないレーンや NDF が起動した AI が承認の記録のファイルへ直接行を書いても、署名を作れないので承認にならない。利用者がキーを替えたときは、前の承認は無効になり、承認し直す。設定のハッシュが最後の承認と違うことに気づいたコマンドは、取り消しの行を足す。そのため、設定を変えた後にブランチの切り替え・revert・AI の編集で前の内容へ戻っても、前の承認は戻らない。利用者は `ndf tickets revoke` で、いつでも取り消しの行を足せる。

記録ブロックは、チケットの本文の末尾に NDF が持つ 1 区画で、`<pre>` と `</pre>` で囲み、内側の 1 行目に区画の目印を置く。中身は GitHub の Issue の本文に書くのと同じ Markdown（`## 進行`・受け入れ条件の確認の表など）である。

**記録ブロックの今の内容は、同じ宛先の記録ブロックで「送信待ち・送信中・保留・失敗・見送り」の最後の行の内容とし、その行が無ければ Redmine の内容（コピー）とする。** 送られる前や送れなかった後に工程が記録ブロックをもう一度書き換えても、前の書き換えが落ちないためである。新しい内容を積むときは、同じ宛先の「送信待ち・保留・失敗・見送り」の行に「置き換え済み」の行を足し、新しい 1 件だけを送る対象に残す。「送信中」の行は送る処理が扱っているので置き換えず、新しい 1 件はその内容の上に重ねて積む。

### 送信待ちの排他

前景のコマンド・端末の `sync`・並列開発計画のレーンは、同じリポジトリの送信待ちを同時に読み書きしうる。そこで、リポジトリごとに次の 2 つのロック（`filelock`。保存先は送信待ちと同じディレクトリ）を使う。

| ロック | 持つ処理 | 守ること | 取れないとき |
| --- | --- | --- | --- |
| `outbox.lock` | 積む操作（今の内容を読み、重ね、古い行を置き換え済みにし、追記するまで）・`edit` のすべて（`--field`・`--duplicate-of`・`--new`・`--retry`・`--drop`）・送る処理が行の状態を足す 1 回ずつ | 読んでから追記するまでの間に、ほかの処理の追記が入らない | `locks.append` の秒まで待ち、待ち切れなければ何も足さずに止まる |
| `send.lock` | 送る処理（`sync` と、前景のコマンドが内側で呼ぶ送信）の全体 | 同じ行を 2 つの処理が読んで、起票や注記を 2 回送らない | 待たずに送信を飛ばし、結果に「ほかの処理が送信中」と出す。積んだ内容は残る |

送る処理は、1 件ごとに次の順で進める。HTTP のリクエストを出す間は `outbox.lock` を持たない。

1. `outbox.lock` の中で、その行の最新の状態を読み直す。「送信待ち」でなければ（取り下げ・置き換え済みなど）送らない。「送信待ち」なら「送信中」の行を足す
2. ロックの外で送り、読み直す
3. `outbox.lock` の中で、読み直した内容でチケットのコピーを置き換え、その後に「反映済み」か「失敗」の行を足す

`edit --drop` と、新しい記録ブロックによる置き換えは、「送信中」の行には効かない（`edit --drop` は理由を示して断る）。3 のとおりコピーの置き換えと「反映済み」を同じロックの中で行うので、「反映済み」を見た積む操作は、必ず新しいコピーを土台にする。

Redmine の本文を書き換えるのは `send.lock` を持つ送る処理だけなので、`redmine` のリポジトリでは今の `core/issue_body.py` の番号ごとの本文のロックの代わりに、この 2 つを使う。

## 入出力のコントラクト

### 設定

```json
{"issues": {"primary": "redmine", "redmine": {
  "url": "https://redmine.example.test", "project": "sample",
  "statuses": {"done": 5, "rejected": 6, "reopen": 2}, "approval": "each",
  "branch_prefix": "feature/"}}}
```

| 項目 | 決まり |
| --- | --- |
| `url` | 必須。`https://` で始まる URL（サブディレクトリ可。末尾の `/` は除く） |
| `project` | 必須。起票と一覧の対象のプロジェクトの識別子 |
| `statuses.done`・`rejected`・`reopen` | 必須。完了・やらない・開き直しに使う状態の ID |
| `approval` | `each`（都度承認）か `setting`（設定で許可）。無い・読めない値は `each`。`setting` で質問なしに送るのは、下の「設定で許可の範囲」の書き込みだけ |
| `branch_prefix` | 必須。作業の全体のブランチの名前の接頭辞（例: `feature/`）。英小文字・数字・ハイフン・`/` だけで、`/` で終わり、`sprint/` と同じでない。ブランチの名前は `<branch_prefix><番号>-<要約>` になる |
| 読む場所 | メインディレクトリの `.ndf/project.json`（今の `issues.primary` と同じ） |
| API キー | 環境変数 `REDMINE_API_KEY`。表 `env` に秘密の行として足す |

必須の項目が欠ければ、項目名を示して止まる。

### 設定で許可の範囲

`approval` が `setting` でも、質問なしで送るのは次の表の範囲の書き込みだけである。範囲の外の書き込みは、都度承認と同じく 1 件ずつ問う。

| 操作 | 質問なしで送る範囲 |
| --- | --- |
| 記録ブロック | 設定の `project` のチケットの、記録ブロックの中だけ |
| 注記 | 設定の `project` のチケットへの注記の追加 |
| 状態 | 設定の `project` のチケットを、`statuses` の 3 つの ID のどれかへ変える |
| 起票 | 設定の `project` への起票で、題・本文・親チケットだけを持つもの。親チケットを付けるときは、親も設定の `project` のチケットに限る |
| 属性の変更 | 設定の `project` のチケットの、対象バージョン（既にあるもの）と親チケットの付け替えだけ。付け替え先の親も設定の `project` のチケットに限る |

範囲の外として必ず問うのは、本文の差し替え（人が書いた本文を書き換える）、`edit --field` で項目を足した書き込み（受け入れ条件 13 のとおり人が値を渡したことを、値を示した質問で確かめる）、設定の `project` 以外のチケットへの書き込みである。DELETE はどの操作にも無く、送る処理は出さない。

チケットが設定の `project` のものかは、数値の ID どうしで比べる。設定の `project` は識別子（`sample` など）だが、チケットの応答の `project` は数値の `id` と `name` しか持たないためである。送る処理は、設定の識別子を `GET /projects/<識別子>.json` で数値の `id` に解決し（同じ `sync` の中では 1 回だけ読む）、送る直前に読んだチケット（親チケットを付けるときは親も）の `project.id` と比べる。解決できなければ、すべての書き込みを範囲の外として問う。テストの差し替えの応答も、この実際の形（`project` に `id` と `name`）にする。

### チケットを指す書き方

| 書き方 | `redmine` での扱い |
| --- | --- |
| `redmine#123`・`<url>/issues/123`・`#123`・`123` | チケット 123 |
| GitHub の Issue の URL・設定と違うホストの URL | 正しい書き方を示して止まる |

### コマンド

新しいサブコマンドの組 `ndf tickets` を足す。結果は今の結果 JSON の形である。

| コマンド | すること | キー |
| --- | --- | --- |
| `connect [--question \| --request <ID>]` | 接続先・プロジェクト・状態の ID・承認の取り方・設定のハッシュを示し、接続の承認を取る。引数が無ければ端末の確認で取る（「端末の確認」）。`--question` は、端末の確認の代わりに区分 `ndf-ask:redline:C7` の質問を `gate` で返し、質問のリクエストの識別子を残す。`--request <ID>` は、その識別子の質問に hook が記録した回答を照らし、承認なら承認の行を足す | 必須（承認の行に署名する） |
| `revoke` | このリポジトリの接続の承認を取り消す（取り消しの行を足す） | 不要 |
| `show <番号>` | 題・本文・状態を返す。キーがあれば読んでコピーを置き換える | あれば使う |
| `search <語>` | 開いたチケットと閉じたチケットを検索する | 必須 |
| `add <操作> <宛先> --file <内容> [--key <鍵>] [--wait]` | 書き込みを送信待ちに積む。`<操作>` は `block`・`note`・`status`・`create`・`attr`・`body`、`<宛先>` はチケット番号（起票ではプロジェクト）、`<内容>` は操作ごとの項目を持つ JSON のファイル（形は `tickets.args.schema.json`）。`--key` は識別子の由来の鍵（「データ構造」の表。範囲外の起票では必須）。`--wait` を付けると結果を待つ書き込みになる。同じ識別子の行が既にあれば積まずにその状態を返す | 不要 |
| `pending` | 反映済み・置き換え済み・取り下げを除いた送信待ちの一覧（送信待ち・送信中・保留・失敗・見送りを、識別子・宛先・操作・送る項目と値・状態・理由とともに出す） | 不要 |
| `edit <識別子> --field k=v \| --duplicate-of <番号> \| --new \| --retry \| --drop` | 必須の項目の値を足す・重複の判断・やり直し・取り下げ。`<識別子>` は送信待ちの識別子。`--retry` は、失敗・見送り・前提が変わった保留を、今の Redmine から前提を取り直して送信待ちへ戻す | 不要 |
| `sync [<番号>…] [--request <ID>]` | `<番号>` のチケット（省けば送信待ちの宛先すべて）のコピーを読み直し、承認の要らない送信待ちを送る。承認の要る書き込みがあれば、端末なら端末の確認で 1 件ずつ問い、端末でなければ `gate` で質問を返して質問のリクエストの識別子を残す。`--request <ID>` は、その識別子の質問に hook が記録した回答を照らし、承認ならその質問に並べた書き込みだけを送り、見送りならそれらを見送りにする | 必須 |

**端末の確認**は、標準入力と標準エラーがどちらも端末（tty）のときだけ受ける。今の起動の承認（`domains/settings/launch_config_cli.py` の `_confirm_terminal`）と同じ形で、内容の全文を表示し、承認者の名前と内容のハッシュの先頭 8 文字を打たせる。パイプ・引数・環境変数からは受けない。Claude Code のシェルツールは端末を持たないので、AI がシェルツールで打っても端末の確認は成り立たない。

前景のコマンドとは、利用者の会話の AI がシェルツールで打つか、利用者が端末で打つ `ndf` のコマンドである（「キーの有無と読み書き」の表の 1 行目）。前景の `ndf progress next`・`wait` と `ndf records close-check`・`close-release` は、キーがあれば `sync` と同じ送る処理を内側で呼ぶ。内側の呼び出しは質問を返さず、承認の要らない書き込み（設定で許可の範囲のものと、承認の記録が済んだもの）だけを送る。承認の要る書き込みは積んだまま進み、「承認を求める時点」の表にあるコマンドが問う。

### 失敗の形

| 起きたこと | 停止理由に出すもの |
| --- | --- |
| 必須の設定の欠け | 設定の項目名 |
| キーが無い | 環境変数の名前と、キーを持つ会話で打つコマンド |
| 接続の承認が無い・設定が変わった | `ndf tickets connect` |
| 401・403・404 | HTTP の状態とチケット番号 |
| 422 | Redmine が返した `errors` の文。送ろうとした題と本文は送信待ちに残る |
| 応答が無い・接続できない | 時間の上限の秒と、送信待ちの識別子 |
| 成功の応答だが読み直しで違う | 対象と、反映されていない項目 |
| キーを持たないプロセスでコピーが無い | `ndf tickets sync <番号>` |
| 送る直前に前提が変わった | 変わった前提と、`ndf tickets edit <識別子> --retry` |

### GitHub に書く形

| 場所 | `redmine` での形 |
| --- | --- |
| PR の本文の参照の行 | `Refs redmine#123` と、チケットの URL |
| コミットの件名と本文 | `件名 （redmine#123）` |
| 要求仕様書の「元の Issue」の行 | `元の Issue: <url>/issues/123` |
| 作業の全体のブランチ | `<branch_prefix>123-<要約>`（設定の例では `feature/123-<要約>`。要約は英小文字・数字・ハイフン） |

対象のチケット番号を `#123` だけの形や closing keywords の形で書いたコミットと PR の本文は、push と PR の作成の前に止める。止める場所は、今の closing keywords の検査と同じである。

### 作業の全体のブランチを作るコマンド

`redmine` のリポジトリでは、作業の全体のブランチの名前を NDF が組み立てて確かめる。受け取るのは今の `ndf worktree create` で、引数を足す。

| 引数・場面 | 扱い |
| --- | --- |
| `ndf worktree create --ticket <番号> --summary <要約>` | 名前を `<branch_prefix><番号>-<要約>` に組み立てて作る。`<要約>` は英小文字・数字を `-` でつないだ形（`[a-z0-9]+(-[a-z0-9]+)*`）だけを受け、違えば形を示して止まる |
| 名前を丸ごと渡す `ndf worktree create <ブランチ名>` で、`sprint/` から始まる名前 | `redmine` のリポジトリでは止め、`--ticket` と `--summary` を示す |
| 名前を丸ごと渡す形で、`<branch_prefix>` から始まるが `<branch_prefix><数字>-<要約>` の形でない名前 | 形を示して止める（作業の全体のブランチと判定されない名前を作らない） |
| 課題ごとのブランチ（`feat/issue-<番号>-<名前>`） | 今のまま名前を丸ごと受ける |
| 1 つのスプリントに複数のチケットがある | `<番号>` には、スプリント実行計画の対象の先頭のチケット番号を使う。ほかのチケットは今と同じく計画と PR の本文の参照で結び付ける |
| 進め方 `fast`（スプリントブランチを作らず、実装の PR がベースブランチへ直接入る） | その実装の PR のブランチを `<branch_prefix><番号>-<要約>` にする。利用先の規約のブランチ名は、ベースブランチへ入るブランチに付くためである。作業の全体のブランチと同じく承認の検査と後片付けの保護の対象になる |

`<要約>` は呼び出し側の AI が題から作って渡す（決定 15）。

## 処理の流れ

```mermaid
sequenceDiagram
    participant C as 工程のコマンド
    participant Q as 送信待ち
    participant U as 利用者
    participant S as 送る処理
    participant R as Redmine
    C->>Q: 書き込みを積む
    S->>Q: 未送信を読む
    S->>U: 承認が要るなら、送る項目と値をすべて問う
    U-->>S: 承認（hook が回答を記録）
    S->>R: 二重が無いか読む
    S->>R: 書き込む
    S->>R: 読み直す
    S->>Q: 反映済みか失敗を足す
```

```mermaid
stateDiagram-v2
    [*] --> 送信待ち
    送信待ち --> 送信中: 承認を確かめた
    送信待ち --> 見送り: 承認しない
    送信待ち --> 保留: 重複の候補・前提が変わった
    送信中 --> 反映済み: 読み直しが一致
    送信中 --> 失敗: 拒否・無応答・不一致
    送信中 --> 送信待ち: 止まった送信で、反映されていなかった
    失敗 --> 送信待ち: やり直し・値の追加
    保留 --> 送信待ち: 重複かを判断した・前提を取り直した（edit --retry）
    見送り --> 送信待ち: やり直し
    送信待ち --> 置き換え済み: 同じ宛先の記録ブロックを新しく積んだ
    保留 --> 置き換え済み: 同じ
    失敗 --> 置き換え済み: 同じ
    見送り --> 置き換え済み: 同じ
    送信待ち --> 取り下げ: 取り下げ
    失敗 --> 取り下げ: 取り下げ
    見送り --> 取り下げ: 取り下げ
    保留 --> 取り下げ: 取り下げ
    反映済み --> [*]
    置き換え済み --> [*]
    取り下げ --> [*]
```

「送信中」のまま残った行（途中で止まった）は、次の送る処理が `send.lock` を取った後、送る前に Redmine を読む。反映されていれば反映済みにし、反映されていなければ送信待ちへ戻す。

2 つの図が描くのは書き込み 1 件の流れだけである。管理先の部品・各コマンドの読み書きの置き換え・ブランチの判定・API キーの保持・設定と表・手順書は図に含めない。

### 承認を求める時点

承認の要る書き込み（都度承認のすべてと、設定で許可の範囲の外）は、次の時点で、次のコマンドが問う。工程の中で `sync` を内側で呼ぶコマンドは問わない。

| 書き込み | 問う時点 | 質問を返すコマンド | 設定で許可の範囲の内で送る時点 |
| --- | --- | --- | --- |
| 待たずに進めるもの（進捗記録・確認の表・記録の注記） | 次に利用者が止まる所でまとめて 1 回 | 承認ゲート 2 つの前: `ndf progress next` がゲートの手を返す前に、承認の要る送信待ちがあれば `ndf tickets sync` を次の手として返し、AI が打つ。区分つきの質問の前・工程の終わり・会話の切れ目: 手順書（`references/redmine.md`）に従って AI が `ndf tickets sync` を打つ | キーを持つ前景のコマンドが動くたび |
| 結果を待つもの（起票・状態の変更・まとめ・棚卸しの反映） | その操作の時点。同じ時点の分はまとめて 1 回 | 積んだコマンドが「結果を待つ書き込みが送信待ち」として止まり、`ndf tickets sync` を次の手として返す。AI が打つ | 同じ |

`sync` が返す質問の文はコマンドが作る。書き込みごとに、宛先の URL・HTTP のメソッド・操作と、送るリクエストの項目と値のすべて（題・本文・注記の全文、変える先の状態の ID と名前、属性の値、`edit --field` で足した項目）を並べる。区分は `ndf-ask:redline:C8`（C8 に当たる書き込みの承認の質問）、選択肢は承認と見送りである。質問のリクエストには、並べたリクエストの全体のハッシュを残す。送る処理は送る直前にリクエストを組み直してハッシュを比べ、違えば送らずに送信待ちへ戻す。

複数の書き込みが質問に収まらないときは、収まる件数で分けて問う。1 件だけで質問に収まらないとき（長い本文の差し替えや記録ブロックなど）は、切り詰めて問わない。切り詰めた質問への回答は承認にしない。その書き込みには質問を返さず、利用者が端末で `ndf tickets sync` を打つよう求める停止理由を返す。端末の確認は全文を表示する。

結果を待つ書き込みが承認されていない工程は、成功と記録せずに止まる。待たずに進める書き込みだけが残るときは、工程を続ける。工程の終わりと会話の切れ目では、`pending` の件数を報告に出す。

### キーの有無と読み書き

API キーを持つのは、利用者が `REDMINE_API_KEY` を入れて始めた会話の中のプロセスだけである。`ndf` は起動の直後にキーを環境から取り出すので、`ndf` が起動する子には渡らない。プロセスごとの起動元・見分け方・キーの有無は次のとおりである。見分けに使う 4 つの環境変数（`NDF_AI_CHILD`・`NDF_FACTORY_RUN`・`NDF_RELAY_PLAN`・`NDF_ORGANIZER_DIR`）は、回答を人でなく AI が返しうる会話の印として、今の `adapters/launch_records.py` の `unattended` が使うものと同じである。

| プロセス | 起動元と見分け方 | キー | 読み取り | 書き込み |
| --- | --- | --- | --- | --- |
| 前景のコマンド | 利用者の会話の AI がシェルツールで打つか、利用者が端末で打つ `ndf`。4 つの変数のどれも無い | 持つ（起動の直後に取り出してメモリに持つ） | Redmine を読み、コピーを置く | 積んで、承認の範囲で送る |
| 利用者の会話の AI のシェルツールと、会話の中のサブエージェント | 利用者が端末で起動した Claude Code（`ndf relay run` が起動し直したものを含む）と、その環境を引き継ぐ子 | 環境変数のまま持つ（NDF は取り出せない） | NDF を通さずに読めてしまう | 「承認とキーで防げる範囲」のとおり、NDF を通さない書き込みは防げない |
| 前景のコマンドが起動する子（git・gh・テスト・バックグラウンドで続く工程） | `ndf` の子。環境は `domains/relay/session_env.py` が作る | 持たない | コピーを読む | 積むだけ |
| NDF が起動した AI（worker・判定・相手役・修正担当・委譲の `claude -p`、Codex などの外部の AI） | `ndf` の子。`NDF_AI_CHILD` がある | 持たない | コピーを読む | 積むだけ |
| 並列開発計画のレーン（リレーハブが `ndf relay spawn --plan` で起動する Claude Code と、外のオーガナイザーのレーン） | `NDF_RELAY_PLAN` か `NDF_ORGANIZER_DIR` がある | 持たない | コピーを読む | 積むだけ |
| 人のいない実行（サービスの実行ジョブ） | `NDF_FACTORY_RUN` がある | 持たない | コピーを読む | 積むだけ |

`ndf relay run` は、利用者の端末で Claude Code を動かし続けるラッパーで、会話の文脈が一杯になる前に会話を起動し直して作業を続けさせる。ラッパー自身も `ndf` なので起動の直後にキーを取り出しており、そのままでは起動し直した会話がキーを失い、利用者の会話から Redmine へ何も送れなくなる。そこで、キーを戻すのは端末で利用者が起動したラッパー（`NDF_RELAY_SPAWNED` が無い `ndf relay run`）に限り、起動したときの環境にキーがあった場合だけ、起動し直す利用者の会話の環境へ戻す。リレーハブが `ndf relay spawn` で起動する名前つきのラッパー（`--plan` の有無によらず `NDF_RELAY_SPAWNED` がある）は、キーを戻さない。さらに `domains/relay/hub.py` の `spawn_env` は `REDMINE_API_KEY` を空文字で明示的に入れる。tmux の `new-session` は渡した名前だけを上書きするので、渡さないと、利用者がキーを入れたシェルで立てた tmux サーバーのグローバル環境のキーが、spawn した会話に残るためである。NDF が起動した AI・ほかの子にも戻さない。戻す相手は、利用者が最初にキーを入れた会話の続きだけなので、キーを持つプロセスの範囲は起動し直す前と変わらない。

前景のコマンドは、子を起動する前に対象のチケットのコピーを用意する。クローズの判定などをキーを持たないプロセスが行うときは、コピーで判定する。

**送る処理は、送る直前に Redmine を読み、その操作が積んだ時点の前提に立っているかを確かめる。** 確かめる前提は操作ごとに違う。前提が変わっていれば送らずに保留にし、変わった前提と `edit --retry` を理由に出す。利用者が内容を見て `edit --retry` を打つと、今の Redmine から前提を取り直して送信待ちへ戻る。

| 操作 | 確かめる前提 |
| --- | --- |
| 記録ブロック・注記 | 無し（閉じたチケットへの完了後の記録も送る）。記録ブロックは送る直前に読んだ本文の区画だけを差し替える |
| 状態（`done`・`rejected`） | 積んだ時点で開いていて、今も開いている |
| 状態（`reopen`） | 積んだ時点で閉じていて、`closed_on` が積んだ時点と同じ |
| 起票 | 無し（重複は識別子と検索で見る） |
| 属性の変更 | 無し |
| 本文の差し替え | 記録ブロックの外の本文のハッシュが、積んだ時点と同じ |

同じ送る処理の中で NDF 自身が送った書き込み（完了への変更など）で変わった値は、前提の変化に数えない。送る処理は、反映済みにした書き込みの読み直しの値で、同じチケットの後の行の前提を取り直す。記録ブロックは、積んだ後の人の編集も残る。直前の読み取りから送るまでの間の編集だけは上書きしうる（決定 9 の代償）。

### キーを持たないプロセスが結果を待つとき

キーを持たないプロセスが結果を待つ書き込み（起票・クローズなど）を積んだときは、止まったことを知らせ、キーを持つ会話に送らせてから続ける。どのプロセスでも、積んだコマンドは「Redmine への送信待ち」を停止理由にし、送信待ちの識別子とチケットの URL を結果に出し、成功とは記録しない。打ち直したコマンドは、識別子が同じなので新しい行を積まず、反映済みなら結果の URL を読んで先へ進む（「データ構造」）。保留・失敗・見送りになったときも、同じ経路で知らせる。

| プロセス | 知らせる先と手段 | 送る人 | 再開の仕方 |
| --- | --- | --- | --- |
| 前景のコマンドが起動する子（バックグラウンドで続く工程） | 工程の記録の停止理由。利用者の会話が `ndf progress wait` で読む | 利用者の会話の AI が `ndf tickets sync` を打つ（承認が要れば利用者に問う） | `wait` の次の手に従い、利用者の会話が工程のコマンドを打ち直す |
| NDF が起動した AI | その AI を起動したコマンドの結果（worker の報告など）。呼び出し元の会話が読む | 呼び出し元が利用者の会話なら、その AI が `ndf tickets sync` を打つ。呼び出し元がレーンなら、下のレーンの行と同じ | 呼び出し元が止まった工程のコマンドを打ち直す |
| 並列開発計画のレーン（`NDF_RELAY_PLAN`） | 計画のリクエスト。新しい種類 `tickets_pending` を足し、中身に送信待ちの識別子・状態・チケットの URL を持つ | 計画を動かす conductor（利用者の会話。キーを持つ）が `ndf tickets sync` を打つ。都度承認なら利用者に問い、設定で許可なら問わない。保留の重複の判断も conductor の会話の AI が行う | conductor が送信の結果を `ndf lanes answer <計画> <リクエスト> --result sent --by organizer` で記録する。回答は今の返送の仕組み（`progress/plan/deliver.py`。開いた質問の画面への入力か、起動し直し）でレーンへ届き、レーンは止まった工程のコマンドを打ち直す |
| 外のオーガナイザーのレーン（`NDF_ORGANIZER_DIR`） | オーガナイザーへの知らせ（`organizer-notice`）に、送信待ちの識別子・URL と「このマシンのキーを持つ会話で `ndf tickets sync` を打つ」を書く | 扱えない。送信待ちはレーンのマシンの状態の保存先にあり、外のオーガナイザー（サービス）は送れない | 送れないので止まったままにする。そのマシンで利用者がキーを持つ会話から `sync` を打った後に、レーンの工程を打ち直す |
| 人のいない実行（`NDF_FACTORY_RUN`） | 実行の結果の停止理由 | 扱えない。人も、キーを持つ会話もいない | 止まったままにし、理由を出す。送信待ちは残る |

`tickets_pending` の回答は承認ではなく「送信が終わった」ことの記録なので、回答者はオーガナイザー（`--by organizer`）とし、回答の値は `sent` だけにする。今の `progress/plan/__init__.py` の `answerable_request` は、`--by organizer` に `returned` しか許さない。この設計では、種類が `tickets_pending` のリクエストに限り `--by organizer` の `sent` を許すように広げる。利用者に問うていない回答を `--by human` として記録しない。`sent` を記録する前に、`ndf lanes answer` はリクエストの識別子の送信待ちが反映済みかを確かめ、違えば断る。

待つ間、レーンはその結果を使わない作業を先に進める。無ければ止まって待つ。設定で許可でも、レーンはキーを持たないので同じ流れになる。

### 承認とキーで防げる範囲

この設計が構造で防ぐのは、NDF を通る書き込みが承認を経ずに送られることと、NDF が起動する子へキーが渡ることである。利用者のキーを入れた会話の AI が、NDF を通さずに自分のシェルツールで行う操作は防がない。

| AI が取りうる手段 | 防ぐか | 理由 |
| --- | --- | --- |
| コマンドの引数・標準入力・環境変数で「承認された」と伝える | 防ぐ | 承認として読むのは、hook の記録と端末の確認だけである |
| `.ndf/project.json` を書き換えて `setting` にする・接続先を変える | 防ぐ | 設定のハッシュが変わり、接続の承認がやり直しになる |
| AI が返しうる会話（4 つの変数のどれかがある会話）で質問に自分で答える | 防ぐ | hook がその会話の回答を記録しない |
| シェルツールから端末の確認を通す | 防ぐ | 端末の確認は tty でしか受けず、シェルツールは tty を持たない |
| キーを持たないプロセス（レーン・NDF が起動した AI など）が、承認の記録のファイル（接続の承認と回答の記録）へ偽の行を書く | 防ぐ | 承認の行と、tickets の質問への回答の行は、API キーを鍵にした署名（HMAC-SHA256）を持つ。キーを持たないプロセスは署名を作れず、送る処理は署名の無い行・合わない行を承認にしない |
| キーを持たないプロセスが、擬似端末を作って端末の確認を打つ | 防ぐ | 端末の確認を受ける `sync` はキーが無いと動かない |
| キーを入れた会話の AI が、擬似端末（`script` など）を作って端末の確認を打つ | 防がない | 利用者の権限のプロセスの tty と人の操作は見分けられない |
| キーを入れた会話の AI が、署名を作って承認の記録のファイルを直接書く | 防がない | その会話はキーを読めるので署名を作れる |
| キーを入れた会話の AI が、環境変数のキーを読み、`curl` などで Redmine へ直接書く・キーを出力に出す | 防がない | キーを入れた会話では、AI のシェルツールとサブエージェントが環境変数を読める |

防がない 3 つは、どれもキーを入れた会話の AI がキーを読めることから生じ、会話にキーを入れる限り残る危険である。防ぐには、会話の AI がキーを読めない置き方（会話の外のプロセスだけがキーを持つ）が要り、要求仕様書の「API キーは環境変数からだけ読む」（受け入れ条件 22）と両立しない。この危険をどう扱うかは「人へ残す判断」に置く。

回答を記録する hook は、利用者の会話の Claude Code の子として動き、会話の環境のキーを読めるので、tickets の質問への回答の行に署名を足す。起動の承認の回答の行は今のまま（署名を持たない）で、起動の承認の振る舞いは変えない。

## 非機能の実現方式

| 大項目 | 実現の仕方 |
| --- | --- |
| セキュリティ | キーはヘッダー（`X-Redmine-API-Key`）で渡し、転送を追わない。承認した URL にだけ送る。起動の直後に環境変数から取り出すので、git・gh・AI などの子に渡らない |
| 運用・保守性 | 送信待ちの行が、対象・操作・承認の取り方・承認の識別子・結果を持つ。キーは書かない |
| 可用性 | 1 回の読み書きに時間の上限（`contracts/limits/`）を掛ける。書けなかった内容は送信待ちに残る |

## 決定の記録

決定 1〜16 は [issue-5418-design-decisions.md](./issue-5418-design-decisions.md) にある。承認する人が先に確かめるのは、書き込みを 1 経路にすること（決定 3）、承認の成り立たせ方（決定 4・5・6）、API キーを渡す範囲（決定 8）、GitHub に載せる内容（決定 16）である。

## 影響と危険

- **働く範囲**: NDF を使うリポジトリのうち、`issues.primary` が `redmine` のもの。ほかのリポジトリに及ぶ変更は、共通原則の 1 文と、ブランチ・回答の記録の判定を 1 か所へ寄せる内部の変更だけである
- **プロジェクトごとに違うもの**: 接続先・プロジェクト・状態の ID・承認の取り方・ブランチの接頭辞は設定で、API キーは環境変数で、必須の項目の値は書き込みごとの引数で受ける
- **当たるモード**: 工程を通すすべてのモード

| 壊れうる箇所 | 扱い |
| --- | --- |
| 番号を GitHub の Issue として読む呼び出しが残り、同じ番号の無関係な Issue か PR を書き換える | `redmine` の工程を通すテストで、GitHub の Issue の API への呼び出しが 0 件かを確かめる |
| 本文の更新で人の編集を上書きする | 記録ブロックだけを差し替え、直前に読む。Redmine の履歴から戻せる |
| 回答の記録の仕組みを広げて、起動の承認が壊れる | 構造を変える前に、起動の承認の今の振る舞いのテストを通す |
| 起動の直後の取り出しで、伏せ字の対象からキーが落ちる | 保持した値を伏せ字の対象に足し、テストで目立つ値を検索する |
| 送信待ちが送られないまま残る | 工程の終わりと会話の切れ目で `pending` の件数を報告に出す |
| 送る処理が 2 つ同時に動き、起票や注記を 2 回送る | `send.lock` を持つ処理だけが送る（「送信待ちの排他」） |
| Redmine が本文の改行を CRLF に変えて保存し、読み直しと区画の特定が外れる | 比べる前と区画を探す前に、改行を LF にそろえる（決定 10） |
| [Pull Request #5421](https://github.com/devbasex/ai-plugins/pull/5421) の設計（Redmine へ書き込まない前提）が、この設計書と同じパスに設計書を置いている | この設計は #5421 を前提にしない。両方をマージすると衝突するので、#5421 はマージしない |

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | Redmine で管理するなら `issues.primary: redmine` | 工程の記録と起票が Redmine になる。GitHub で管理するなら変わらない | 無し |
| モバイルアプリ | 同上 | 同上 | 無し |
| 業務文書だけ | 同上 | `documentation` モードの記録もチケットになる | 無し |

### このリポジトリだけの事情

- 無し（このリポジトリの `issues.primary` は GitHub のままで、設定を足さない）

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| Issue の管理先 | Issue かチケットを読み書きする先。`.ndf/project.json` の `issues.primary` が決める | 追加 |
| 記録ブロック | Redmine のチケットの本文の末尾に NDF が持つ 1 区画。進捗記録と確認の表を置く | 追加 |
| 送信待ち | 外部のチケット管理へまだ送っていない書き込みの記録。承認を確かめる処理だけが送る | 追加 |
| 接続の承認 | 利用者がそのマシンで、接続先と書き込みの許可の設定を認めた記録。設定のハッシュで持つ | 追加 |
| チケットのコピー | 前景のコマンドが Redmine から読んで手元に置いた題・本文・状態。キーを持たないプロセスが読む | 追加 |
| 前景のコマンド | 利用者の会話の AI がシェルツールで打つか、利用者が端末で打つ `ndf` のコマンド。NDF が起動した AI・レーン・人のいない実行の印の環境変数を持たない | 追加 |
| 作業の全体のブランチ | 1 回のスプリントの作業を集め、承認ゲートを通ってベースブランチへ入るブランチ。今は `sprint/<名前>` で、課題ごとのブランチ（`feat/issue-<番号>-<名前>`）はここから切る。`redmine` のリポジトリでは `<branch_prefix><番号>-<要約>` も含む | 追加 |

## テスト設計

Redmine の応答は差し替える。

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| AC1 | チケットを指して始めると、題と本文が要求の工程の入力になる。生の制御文字を含む応答も読める | 制御文字を許さない JSON の読み取りに戻す |
| AC2・I5 | 要求から完了・クローズ・棚卸しまで通して、GitHub の Issue の作成・読み取り・書き換えが 0 件 | どれか 1 つの呼び出しを GitHub の実装に固定する |
| AC3 | 設定の欠け・キーの欠け・401・403・404・422・無応答が、それぞれ原因の分かる停止理由になる | 状態を 1 つの文にまとめる |
| AC4・I6 | 工程に入るたびに記録ブロックの進行が変わり、区画の外の本文と注記は変わらない。送信待ち・失敗・見送りの上に重ねた変更が落ちず、古い行は置き換え済みになって送られず `pending` にも出ない。改行が CRLF で返る本文でも区画を特定できる | 本文全体を差し替える。重ね合わせを外す。古い行を送信待ちのまま残す。改行をそろえずに比べる |
| 排他 | `outbox.lock` を持った状態で積む操作と `edit` を呼ぶと待ち、`send.lock` を持った状態で `sync` を呼ぶと送らずに「ほかの処理が送信中」を返す。「送信中」を足す前に取り下げた行は送らない。コピーの置き換えより先に「反映済み」が見えない（ロックは同じプロセスの中で取って確かめ、本物の時間を待たない） | ロックを外す。送信中へ進める前の読み直しを外す。反映済みをコピーの置き換えより先に足す |
| 前提の変化 | 積んだ後に区画の外の本文が変わった本文の差し替え、人が閉じたチケットへの `done`、`closed_on` が変わったチケットへの `reopen` は送らずに保留になり、`edit --retry` で送信待ちへ戻る。閉じたチケットへの記録ブロックと注記、同じ `sync` で NDF が完了にした後の記録ブロックは保留にならない | 送る直前の確かめを外す。どの操作にも開いていることを求める |
| AC5 | 受け入れ条件の確認・クリーンアップ・振り返り・起票の由来がチケットに残る | 記録 1 種類を GitHub のままにする |
| AC6 | 閉じてよい判定で完了の状態になり、閉じない判定では状態が変わらない | 判定を見ずに状態を送る |
| AC7 | 重複が無ければ 1 件起票し、あれば起票せず由来の注記になる | 検索を閉じたチケット抜きにする。保留を外す |
| AC8 | 残した指摘が起票され、2 回目の実行で増えない。失敗の理由が PR の記録に残る | 指摘の識別子の検索を外す。書き戻しを外す |
| AC9 | まとめ用のチケットの 1 行目に元の一覧があり、まとめ用を閉じた後にだけ元を閉じる | 順序を入れ替える |
| AC10 | 1 回の応答の上限を超える件数の開いたチケットを全件読み、行わなかった操作と理由が報告に出る | 1 ページだけ読む。対応先の無い操作を黙って捨てる |
| AC11・I3 | 204 で状態が変わらない応答を失敗にする。CRLF で返る本文は、反映されていれば一致にする | 読み直しを外す。改行をそろえずに比べる |
| AC12・I4 | 応答を失った起票と注記をやり直しても 1 件のまま。同じコマンドを打ち直しても（止まった工程の打ち直し・cross-review の打ち直し）送信待ちの行が増えず、反映済みなら結果の URL を返す | 送る前の識別子の検索を外す。識別子を呼び出しごとの乱数にする |
| AC13 | 422 で値を作らず内容が残り、値を足すと起票できる | 既定値を入れる。失敗の行を消す |
| AC14・I1 | 都度承認で承認の記録が無いとき、POST・PUT・PATCH・DELETE が 0 件。質問は宛先の URL・メソッドと、送る項目と値のすべて（題・本文・状態・属性・`--field` の項目）を持ち、区分は C8。質問の後で送る内容が変わると送らない。1 件で質問に収まらない書き込みは質問を返さず、端末の確認を求める。標準入力が端末でない `sync` は端末の確認を受けない | 承認の確認を外す。質問の後で内容を変える。質問から題や状態を省く。本文を切り詰めて問う |
| AC15 | 見送りと人へ問えない実行で書かず、内容が残り、成功と記録しない。人へ問えない実行とキーを持たないプロセスが積んだ行は「送信待ち」のまま残り、後でキーを持つ会話の `sync` が送る | 見送りを反映済みにする。キーを持たないプロセスの行を見送りにする |
| AC16 | 承認した設定の `setting` では、「設定で許可の範囲」の書き込みを質問なしで送る。範囲の外（本文の差し替え・`--field` を足した書き込み・別のプロジェクトのチケットと親チケット）は問う。プロジェクトは識別子を数値の ID に解決して比べ、解決できなければ問う（差し替えの応答の `project` は `id` と `name` だけを持つ） | 常に質問を返す。範囲の検査を外す。`name` と識別子を比べる |
| AC17 | 未設定・読めない値・承認後に書き換えた設定では、質問なしで送らない。承認の後に設定を変えてから前の内容へ戻しても、`revoke` の後も、承認し直すまで質問なしで送らない。署名の無い・合わない承認の行と回答の行は承認にならない | ハッシュを照らさない。最後の行でなく、同じハッシュの承認の行を探す。署名を確かめない |
| AC18 | 承認ゲートの定義が 2 つのまま | 承認ゲートを足す |
| AC19 | 作業の全体のブランチが、設定の `branch_prefix` を使った `<branch_prefix><番号>-<要約>` になる（`ndf worktree create --ticket --summary`。`fast` の実装の PR のブランチも同じ）。要約の形が違う名前と、`redmine` での `sprint/` の名前は止まる | `sprint/` を作る。接頭辞を `feature/` に固定する。要約の形を確かめない |
| AC20 | そのブランチが承認の検査・マージ済みの判定・後片付けで `sprint/` と同じ扱いになる | どれか 1 か所を接頭辞の直接の比較に戻す |
| AC21 | 対象の番号を `#<番号>` や closing keywords で書いたコミットと PR の本文が止まる | 参照の形を `#<番号>` にする |
| AC22・I2 | 目立つ値のキーが、出力・書いたファイル・送る本文・子の環境と引数に現れない。承認していない URL へ送らない。`ndf relay spawn` の環境は `REDMINE_API_KEY` を空文字で持ち、`NDF_RELAY_SPAWNED` のあるラッパーは起動し直す会話にキーを戻さない | 取り出しを外す。伏せ字の対象に足さない。spawn の環境でキーを上書きしない。spawn のラッパーでもキーを戻す |
| レーンの送信待ち | レーンが結果を待つ書き込みを積むと、種類 `tickets_pending` のリクエストが開く。`ndf lanes answer --result sent --by organizer` は、その送信待ちが反映済みのときだけ記録でき、ほかの種類のリクエストでは今のとおり `returned` しか受けない。外のオーガナイザーのレーンと人のいない実行は、送らずに理由を出して止まる | `sent` を `--by human` で記録する。反映済みを確かめない。ほかの種類にも `sent` を許す |
| AC23・AC24・I7 | 今あるテストがすべて通り、`markdown` の値でも今と同じ呼び出しになる | `redmine` 以外を管理先の分岐で変える |
| AC25 | テストが実際のサーバーへ接続しない | 差し替えを外すと接続の拒否で落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5418 | 実装する | — | `plugins/ndf/src/ndf/core/tracker.py`、`plugins/ndf/src/ndf/adapters/redmine.py`、`plugins/ndf/src/ndf/adapters/http.py`、`plugins/ndf/src/ndf/domains/tickets/__init__.py`、`plugins/ndf/src/ndf/domains/tickets/cli.py`、`plugins/ndf/src/ndf/domains/tickets/outbox.py`、`plugins/ndf/src/ndf/domains/tickets/approval.py`、`plugins/ndf/src/ndf/domains/tickets/send.py`、`plugins/ndf/src/ndf/core/issue_body.py`、`plugins/ndf/src/ndf/adapters/launch_records.py`、`plugins/ndf/src/ndf/domains/hooks/guards/launch_answer.py`、`plugins/ndf/src/ndf/cli.py`、`plugins/ndf/src/ndf/adapters/run_log.py`、`plugins/ndf/src/ndf/domains/relay/session_env.py`、`plugins/ndf/src/ndf/domains/relay/hub.py`、`plugins/ndf/src/ndf/domains/relay/wrapper_launch.py`、`plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/domains/worktree/create.py`、`plugins/ndf/src/ndf/domains/worktree/cli.py`、`plugins/ndf/contracts/schemas/io/worktree.args.schema.json`、`plugins/ndf/contracts/schemas/io/lanes.args.schema.json`、`plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/src/ndf/progress/records.py`、`plugins/ndf/src/ndf/progress/issue_values.py`、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/units_criteria.py`、`plugins/ndf/src/ndf/progress/units_guard.py`、`plugins/ndf/src/ndf/progress/model.py`、`plugins/ndf/src/ndf/progress/plan/idle.py`、`plugins/ndf/src/ndf/progress/plan/report.py`、`plugins/ndf/src/ndf/core/refs/__init__.py`、`plugins/ndf/src/ndf/core/issue_docs.py`、`plugins/ndf/src/ndf/core/requirements_decide.py`、`plugins/ndf/src/ndf/core/run_trailer_decide.py`、`plugins/ndf/src/ndf/core/worker.py`、`plugins/ndf/src/ndf/domains/loop/acceptance.py`、`plugins/ndf/src/ndf/domains/loop/acceptance_release.py`、`plugins/ndf/src/ndf/domains/records/cli.py`、`plugins/ndf/src/ndf/domains/records/close_release.py`、`plugins/ndf/src/ndf/domains/records/cleanup_stage.py`、`plugins/ndf/src/ndf/domains/release/acceptance_record.py`、`plugins/ndf/src/ndf/domains/release/acceptance_prune.py`、`plugins/ndf/src/ndf/domains/release/record_read.py`、`plugins/ndf/src/ndf/domains/release/process_pulls.py`、`plugins/ndf/src/ndf/domains/materials/cli.py`、`plugins/ndf/src/ndf/domains/crossreview/leftover.py`、`plugins/ndf/src/ndf/domains/crossreview/cli.py`、`plugins/ndf/src/ndf/domains/crossreview/cli_report.py`、`plugins/ndf/src/ndf/domains/backlog/issues_redmine.py`、`plugins/ndf/src/ndf/domains/backlog/cli.py`、`plugins/ndf/src/ndf/domains/backlog/actions.py`、`plugins/ndf/src/ndf/domains/backlog/reparent.py`、`plugins/ndf/src/ndf/domains/backlog/settle.py`、`plugins/ndf/src/ndf/domains/backlog/tables.py`、`plugins/ndf/src/ndf/domains/worktree/merged_decide.py`、`plugins/ndf/src/ndf/domains/worktree/cleanup.py`、`plugins/ndf/contracts/schemas/ndf-settings/project.schema.json`、`plugins/ndf/skills/development-workflow/schemas/project.schema.json`、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/contracts/domains/entrypoints.json`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/hooks/guards.json`、`plugins/ndf/contracts/schemas/io/tickets.args.schema.json`、`plugins/ndf/contracts/schemas/io/tickets.result.schema.json`、`plugins/ndf/contracts/schemas/io/progress.args.schema.json`、`plugins/ndf/contracts/limits/redmine.request.json`、`plugins/ndf/contracts/data/ndf-common-principles.md`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/skills/development-workflow/references/redmine.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/skills/out-of-scope/SKILL.md`、`plugins/ndf/skills/requirements-design/SKILL.md`、`plugins/ndf/skills/backlog-refinement/SKILL.md`、`plugins/ndf/skills/progress-tracking/SKILL.md`、`plugins/ndf/skills/retrospective/SKILL.md`、`plugins/ndf/skills/worktree/SKILL.md`、`plugins/ndf/tests/core/test_tracker.py`、`plugins/ndf/tests/adapters/test_redmine.py`、`plugins/ndf/tests/domains/tickets/test_outbox.py`、`plugins/ndf/tests/domains/tickets/test_approval.py`、`plugins/ndf/tests/domains/tickets/test_send.py`、`plugins/ndf/tests/domains/tickets/test_cli.py`、`plugins/ndf/tests/domains/tickets/test_workflow.py`、`plugins/ndf/tests/domains/backlog/test_issues_redmine.py`、`docs/glossary/glossary.json`、`docs/glossary.md`、`docs/glossary/ndf-workflow.md` |

## 人へ残す判断

次の判断は、NDF の共通原則で必ず人の承認が要る操作（レッドライン）に当たるので、設計の承認で人が決める。表の C の番号はレッドラインの番号で、C1 は秘密（トークン・キー・認証情報）に触れる、C5 は他のリポジトリへ公開する、C7 は利用者の設定（`.ndf/`）を書き換える、C8 は外部の課題管理（Redmine など）へ書き込む、である。

| 判断 | 当たるレッドライン | なぜ当たるか |
| --- | --- | --- |
| Redmine から読んだ内容を書き直して GitHub の文書へ載せる（原文は載せない。決定 16） | C5 | Redmine の読み手に限られた内容が、別の読み手を持つ場所へ出る |
| 共通原則に、設定の承認で C8 の書き込みを先に許す 1 文を足す（決定 6） | C8 | 外部のチケット管理への書き込みで、1 件ずつの人の承認が無い経路を認める |
| 「設定で許可」で質問なしに送るのを「設定で許可の範囲」の表の書き込みに限り、範囲の外は問う。受け入れ条件 16 の「この要求の範囲の書き込み」を、この表の範囲と読む | C8 | 1 件ずつの人の承認が無い書き込みの範囲を決める |
| 「設定で許可」は、承認ゲートの通過ではなく接続の承認の質問への回答で成り立たせる（決定 5）。要求仕様書の表の「承認ゲートで承認した」とは、承認を取る場所が違う | C7 | 書き込みの許可を持つ `.ndf/` の設定を、人がどこで承認するかを決める |
| `ndf relay run`（利用者の端末で Claude Code を動かし、文脈が一杯になる前に会話を起動し直すラッパー）を利用者が端末で起動したとき（`NDF_RELAY_SPAWNED` が無い）にだけ、起動し直す利用者の会話へ API キーを戻し、`ndf relay spawn` が起動する会話・レーン・NDF が起動した AI・ほかの子には渡さない（決定 8。「キーの有無と読み書き」）。受け入れ条件 22 の「子のプロセス」から、この会話を除く読み方になる | C1 | 秘密を渡すプロセスの範囲を決める |
| キーを入れた会話の AI が、シェルツールやサブエージェントからキーを読み、NDF を通さずに Redmine へ書く・キーを出力に出す・キーで署名した偽の承認の行を書く・擬似端末から端末の確認を打つ危険を残す（「承認とキーで防げる範囲」）。この設計はこれを防がない。キーを持たないレーンや NDF が起動した AI が偽の承認の行を書く経路は、承認の行の署名で防ぐ。手当ての候補は、hook でシェルツールの `REDMINE_API_KEY` の参照と設定の URL への直接の呼び出しを止めること（言い換えた呼び出しは止められない）と、会話にキーを入れない置き方へ要求を変えること（受け入れ条件 22 の「環境変数からだけ読む」を変える）である | C1・C8 | 秘密が会話の AI に見え、承認を経ない外部の課題管理への書き込みの経路が残る |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 実在の Redmine での 1 件の取得と書き込みの権限 | 要求仕様の前提 1・2。リリース後テストで、試してよいチケット 1 件で分かる |
| 利用先の Redmine のバージョンでの応答の形（`status.is_closed`・`closed_on`・親チケット） | 現行のソースで確かめた。利用先のバージョンはリリース後テストで分かる |
| `<pre>` の記録ブロックの画面での見え方 | ソースでは両方の書式が中身を加工しない。利用先の画面はリリース後テストで分かる |
| 必須の項目の 422 の文から、利用者が項目の指定の名前を決められるか | 利用先の言語と項目の定義で変わる。リリース後テストの起票で分かる |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | Redmine の API の約束と、確実な送信の形が設計を決める |
| 主要な製品 | 調べる | 外部のチケットと GitHub の併用と、AI の操作の許可の持ち方に先例がある |
| ライブラリとサービス | 調べる | Redmine のクライアントと、送信の仕組みに既存のものを使うかを決める |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | Redmine REST API | キーはヘッダー `X-Redmine-API-Key` で渡せる。一覧は 1 回 100 件までで `total_count` を返す。入力の誤りは 422 と `errors`。取得は注記（journals）を含められ、検索の API は開いた・閉じた Issue を対象にできる | 全件はページを送って読む。422 の文をそのまま出す | https://www.redmine.org/projects/redmine/wiki/Rest_api 、https://www.redmine.org/projects/redmine/wiki/Rest_Issues 、https://www.redmine.org/projects/redmine/wiki/Rest_Search （2026-12-08） |
| STD2 | Redmine の書式の処理 | Textile は `pre` の中を加工しない。注記を更新する API（`PUT /journals/:id`）が現行のソースにある | 記録を `pre` で囲む。注記の更新は使わない | https://raw.githubusercontent.com/redmine/redmine/master/lib/redmine/wiki_formatting/textile/redcloth3.rb 、https://raw.githubusercontent.com/redmine/redmine/master/config/routes.rb （2026-12-08） |
| STD3 | Redmine の現行のソース | 許されない状態の指定は無視して成功にする。取得の応答は `status.is_closed` と `closed_on` を持ち、`lock_version` を持たない。バージョンの説明は 255 文字まで。本文は保存のときに改行を CRLF へそろえる（`Issue#description=`） | 読み直しを必須にする。順位の表を書かない。比べる前に改行を LF にそろえる | https://raw.githubusercontent.com/redmine/redmine/master/app/models/issue.rb 、同 `app/views/issues/show.api.rsb` 、同 `app/models/version.rb` （2026-12-08） |
| STD4 | Transactional Outbox と Idempotency-Key | 送る内容を先に記録してから別の処理が送る。再送がありうるので受け手か送り手が識別子で重複を除く。冪等キーのヘッダーは IETF の草案の段階 | 送信待ちと識別子の行 | https://microservices.io/patterns/data/transactional-outbox.html 、https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/ （2026-12-08） |
| STD5 | CommonMark と GitHub の自動リンク | `pre` で始まる HTML ブロックは中身を Markdown として解釈しない。GitHub は `#番号` を Issue と PR へリンクする | Markdown の利用先でも `pre` を使う。GitHub には `redmine#番号` を書く | https://spec.commonmark.org/0.31.2/ 、https://raw.githubusercontent.com/github/docs/main/content/get-started/writing-on-github/working-with-advanced-formatting/autolinked-references-and-urls.md （2026-12-08） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | Linear の GitHub 連携 | ブランチ名の形を設定で選び、PR とコミットの語で結び付ける。Issue の同期は両方にコピーを作る | ブランチ名に番号を持たせる。コピーを作る同期は採らない（2 か所の管理が残る） | https://linear.app/docs/github （2026-12-08） |
| PRD2 | Claude Code の許可 | 操作の前に利用者へ問い、「以後は聞かない」の許可は利用者の手元の設定に保存する | 先の許可は利用者のマシンの記録に持ち、共有のリポジトリのファイルだけでは成り立たせない | https://code.claude.com/docs/en/permissions.md （2026-12-08） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | python-redmine | 2.5.0 | Apache 2.0 | 2024-03-31 | 無し（アーカイブされていない） | 読み書きできるが、requests の依存が増える | https://pypi.org/pypi/python-redmine/json 、`gh api repos/maxtepkeev/python-redmine` （2026-12-08） |
| LIB2 | httpx（今の依存。0.28.1 に固定） | 最新は 0.29.0 | BSD-3-Clause | 2026-11-26 | 無し | 満たす。今のアダプターを使う | https://pypi.org/pypi/httpx/json 、`plugins/ndf/pyproject.toml` （2026-12-08） |
| LIB3 | mcp-redmine（MCP サーバー） | 2026.10.15.204909 | MPL-2.0 | 2026-10-15 | 無し（アーカイブされていない） | AI の外のコマンドから呼べない | https://pypi.org/pypi/mcp-redmine/json 、`gh api repos/runekaagaard/mcp-redmine` 、ライセンスは同コマンドの `license.spdx_id` （2026-12-08） |
| LIB4 | DBOS（今の依存。3.4.0 に固定） | 最新は 3.7.0 | MIT | 2026-11-24 | 無し | 再開と再試行は満たすが、送るプロセスを人の承認とキーで限れない | https://pypi.org/pypi/dbos/json 、`plugins/ndf/pyproject.toml` （2026-12-08） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| 注記の更新の API が入った Redmine のバージョン | 現行のソースの経路の定義を読んだ | 導入のバージョンは調べていない。注記の更新は使わない |

調べた量: 候補 11 件・取得の試み 30 回。
