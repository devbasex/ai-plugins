# Redmine のチケットを、GitHub の Issue と同じ運用で読み書きする（`issues.primary: redmine`）

## 概要

**`.ndf/project.json` の `issues.primary` が `redmine` のリポジトリでは、工程はチケットの読み取り・進捗の記録・クローズ・起票・棚卸しを Redmine に対して行う。** 書き込みは GitHub の Issue へ書くのと同じ位置で直接行い、書き込みごとの承認は求めない。書いた後には読み直し、反映を確かめてから成功にする。`redmine` 以外の値と未設定のリポジトリでは、振る舞いは変わらない。

例: 利用先のリポジトリで、チケット 123 を指して工程を始める。工程のコマンドは `GET /issues/123.json` で題と本文を読み、要求の工程の入力にする。工程に入るたびに、本文の末尾の `<pre>` のまとまり（本文の NDF のセクション）の `## 進行` を差し替える。作業の全体のブランチは `feature/123-<要約>`（`branch_prefix` が `feature/` のとき）になる。PR の本文には `Refs redmine#123` と書き、`#123` とは書かない。完了の判定で閉じてよいとなれば、設定の `statuses.done` の状態へ変え、理由の注記を同じ更新で付ける。

**API キーを使うのは、利用者が `REDMINE_API_KEY` を入れて始めた会話で打つ `ndf` のコマンド（前景のコマンド）だけである。** `ndf` は起動の直後にキーを環境から取り出すので、NDF が起動する子（git・gh・テスト・AI）には渡らない。子は、前景のコマンドが起動の前に置いたチケットのコピーを読む。

**手順書（Skill の本文と references・エージェント定義・worker の作業の定義）は、課題管理ツールを抽象化した語で書き、`github` と `redmine` の分岐を書かない。** ツールごとのコマンドと書き方は、参照文書 [課題管理ツールごとの事情](../../plugins/ndf/skills/development-workflow/references/issue-trackers.md) の 1 か所にまとめる。

| 何を | どこが正か |
| --- | --- |
| 手順を読む AI が打つコマンドと書く形（GitHub Issues と Redmine を並べた 10 のセクション） | [development-workflow の references/issue-trackers.md](../../plugins/ndf/skills/development-workflow/references/issue-trackers.md) |
| `ndf tickets` の引数と結果 | [plugins/ndf/docs/contracts/commands.md](../../plugins/ndf/docs/contracts/commands.md)・`plugins/ndf/contracts/schemas/io/tickets.args.schema.json`・`tickets.result.schema.json` |
| 設定の項目 | `plugins/ndf/contracts/schemas/ndf-settings/project.schema.json` の `issues.redmine` |
| 環境変数・保存先・時間の上限 | `plugins/ndf/contracts/domains/env.json`・`ndf-files.json` の `tickets-root`・`plugins/ndf/contracts/limits/redmine.request.json` |
| 必ず人の承認が要る操作（C8） | `plugins/ndf/contracts/data/ndf-common-principles.md` |

## 用語

用語の定義は、用語集の設定（`.ndf/glossary.json` の `document`）が指す [docs/glossary.md](../glossary.md) にある（開発ワークフローの語は [docs/glossary/ndf-workflow.md](../glossary/ndf-workflow.md)）。「Issue の管理先」「本文の NDF のセクション」「書き込みの記録」「チケットのコピー」「前景のコマンド」「チケット」「作業の全体のブランチ」は、この文書が SSOT である。

Redmine との関係は腐敗防止層（Anticorruption Layer）にする。Redmine の API の形（`issue.subject`・`journals` など）は Redmine のアダプターの中だけで扱い、ほかのモジュールは NDF の語（題・本文・注記・閉じているか）を受け取る。

## 背景

**Redmine でチケットを管理する利用先は、チケットごとに GitHub の Issue を作り、2 か所で管理していた。** 工程が対象を GitHub の Issue としてしか読み書きできなかったためである（[#5418](https://github.com/devbasex/ai-plugins/issues/5418)）。

設計で決めたことと理由は次のとおりである。設計は [PR #5435](https://github.com/devbasex/ai-plugins/pull/5435) で承認し、実装は [PR #5536](https://github.com/devbasex/ai-plugins/pull/5536) で入った。

| 決めたこと | 理由 |
| --- | --- |
| 工程の番号は整数のまま持ち、`redmine` のリポジトリではすべてチケット番号として読む | 状態の記録と文書のファイル名を変えずに済む。代わりに、そのリポジトリでは残っている GitHub の Issue を工程の対象にできない |
| 番号の意味と読み書きの先は Issue の管理先の部品 1 つが決め、Redmine の呼び出しは既存の HTTP の層（httpx）に自前で作る | 呼び出し側の分岐を無くすため。python-redmine は別の HTTP の依存が増え、MCP サーバーは AI の外の `ndf` から呼べない |
| 書き込みは各操作の中で直接行い、書き込みごとの承認を求めない | 2026-12-08 の設計承認ゲートで、利用者が「GitHub の Issue の運用以上の制約を掛けない」よう求めた。書き込みを溜めて別の処理が送る形（Transactional Outbox）は採らない |
| 共通原則の C8 の「外部の課題管理」から、GitHub Issues と `issues.primary` で設定した課題管理を除く | 設定した課題管理はそのリポジトリの課題管理で、C8 が防ぐ「他者の運用の記録を機械が書き換える」に当たらない。GitHub Issues は `issues.primary` の値によらず除く（`markdown` などのリポジトリの振る舞いを変えないため） |
| 工程の記録はチケットの本文に書き、GitHub でコメントにしている記録は注記にする | GitHub の Issue と同じ場所に同じ記録を残すため。Redmine は本文の変更も履歴に残す |
| キーの送り先は利用者の環境変数 `REDMINE_URL` で決め、リポジトリのファイルだけでは変えない | `gh` と同じく、キーと送り先を利用者の側に置くため。リポジトリの設定で送り先が決まると、書き換えられた作業ツリーで打ったときにキーが別のホストへ送られる |
| 起票と注記に識別子を付け、送った後に読み直す | Redmine は冪等キーのヘッダーを持たず、許されない状態の指定を黙って無視する |
| 必須の項目の値は設定に既定値を持たず、人がその書き込みに足す | 期日や利用先固有の項目の値はチケットごとに違う |
| GitHub には書き直した事実と参照だけを載せ、チケットの原文を載せない | Redmine はリポジトリと読める人の範囲が違いうる |
| 手順書は抽象化した語で書き、ツールごとの事情を 1 つの参照文書にまとめる（2026-12-09 の利用者の変更要求） | 手順ごとに分岐を書くと、課題管理ツールを 1 つ足すたびに全手順を直すことになり、直し漏れた手順は黙って GitHub の Issue を読み書きする |

## 対象範囲

| 対象 | 内容 |
| --- | --- |
| 働くリポジトリ | `issues.primary` が `redmine` のもの |
| ほかのリポジトリにも及ぶ変更 | 共通原則の C8 の行の改訂、作業の全体のブランチの判定を 1 か所へ寄せた内部の変更、手順書を抽象化した語へ書き換えた変更（操作は変えない） |
| 当たるモード | 工程を通すすべてのモード |
| GitHub のまま | Pull Request・レビュー・マージ・リリース |
| 対象外 | 上流のリポジトリへの起票（`out-of-scope/references/issue-target.md`）と、別のリポジトリへ渡る並列開発計画（`development-workflow/references/parallel-cross-repo.md`）。相手が GitHub のリポジトリそのものなので `gh` のまま |

## 仕様

### 構成要素と責務

| 要素 | 責務 | 場所（`plugins/ndf/src/ndf/` の下） |
| --- | --- | --- |
| Issue の管理先 | 設定から種類を決める（`kind_of`）。参照の書き方の解釈（`parse_ref`）・URL・GitHub に書く形（`ref_prefix`・`bare_refs`）・作業の全体のブランチの判定（`is_work_branch`）と名前（`work_branch_name`）を持つ。HTTP を知らない | `core/tracker.py` |
| Redmine のアダプター | REST API の呼び出しと応答の変換。失敗を原因の分かる理由にする。設定は読まず、URL・キー・時間の上限を引数で受ける。キーの取り出しと保持もここ | `adapters/redmine.py` |
| チケットの読み書き | 読み取りとコピー（`read.py`）、書き込みと読み直し・識別子・書き込みの記録（`write.py`）、`ndf tickets`（`cli.py`）、接続の前提と検査の範囲（`context.py` の `TicketsContext`） | `domains/tickets/` |
| 本文の保存先 | `BodyStore` の Redmine の実装（`RedmineBodies`）。本文の NDF のセクションを読み、差し替えて書く | `core/issue_body.py` |
| 工程の口 | `progress` と `core` は `domains/tickets` を直接読まず、Protocol（`progress/tickets_port.Tickets`・`core/issue_body.TicketIO`）で受ける。実装は `__main__.py` が差し込む | `progress/tickets_port.py`・`domains/tickets/progress_port.py` |
| 起票 | cross-review の残した指摘を、起票先のインターフェースの Redmine の実装で起票し、結果を PR の起票の記録に書き戻す | `domains/crossreview/leftover.py` |
| 棚卸し | 読み書きを GitHub の実装と Redmine の実装で差し替える。対応先の無い操作は理由を報告に出す | `domains/backlog/issues_redmine.py` |
| 課題管理ツールごとの事情 | 手順を読む AI が打つコマンドと書く形を、GitHub Issues と Redmine の 2 列でセクションごとに並べる唯一の文書 | `plugins/ndf/skills/development-workflow/references/issue-trackers.md` |

依存は層の順（`adapters` < `core` < `progress` < `domains`。`checks/rules.json` の `layers`）のとおり上から下だけにする。`domains/crossreview` と `domains/backlog` は `domains/tickets` の公開する関数だけを使い、Redmine のアダプターを直接読まない。

### 常に成り立つ条件

| # | 条件 |
| --- | --- |
| I1 | Redmine へリクエストを出すのは、キーを持つ前景のコマンドだけである。キーを持たないプロセスは接続しない |
| I2 | キーは、利用者が `REDMINE_URL` に入れた接続先にだけ送り、転送を追わない。設定に `url` があって `REDMINE_URL` と違えば送らない。検査の範囲のプロジェクトの設定が接続を変える変数を定義していれば送らない（「キーの送り先と検査の範囲」） |
| I3 | 読み直して反映を確かめるまで、書き込みを成功にしない |
| I4 | 同じ識別子の起票と注記は、Redmine に 2 件にならない |
| I5 | `redmine` のリポジトリでは、NDF は GitHub の Issue を作らず・書き換えず・クローズしない |
| I6 | 本文の更新は NDF のセクションだけを差し替える（棚卸しの本文の訂正と `ndf tickets edit` を除く）。読んでから書くまでの間の人の編集を上書きしたと分かれば、結果に出す |
| I7 | `redmine` 以外の値と未設定では、GitHub への呼び出しも出力も変わらない |

### チケットを指す書き方

`redmine` のリポジトリでは、`redmine#123`・`<接続先>/issues/123`・`#123`・`123` をチケット 123 として受ける。GitHub の Issue の URL と、接続先と違う URL は、正しい書き方を示して止まる。

URL は、スキームとホストを小文字にし、既定のポート（443）を省き、パスの末尾の `/` を除いてから、接続先と比べる。スキーム・ホスト・ポート・ベースパスがすべて一致し、その後ろが `/issues/<数字>`（`.json` などの形式の指定を除く）だけのときに受ける。同じホストでもベースパスが違えば止める。

### `ndf tickets`

GitHub の Issue で AI が打つ `gh issue` の操作に当たるサブコマンドの組である。Redmine へ接続するものはキーを要る。

| コマンド | すること | 当たる `gh` の操作 |
| --- | --- | --- |
| `show <番号>` | 題・人が書いた本文・状態・注記・最後の履歴の番号を返し、コピーを置き換える。本文の NDF のまとまりの位置には目印の行 `<!-- ndf-block -->` を置き、まとまりの中身は `sections` で返す。注記は作成時刻（`created_on`）と、NDF のまとまりで包んだものは種類を持つ。親チケット（`parent`）と作成・完了の時刻（`created_on`・`closed_on`）も返す | `gh issue view` |
| `search <語>` | 設定のプロジェクトの開いた・閉じたチケットを検索する | `gh issue list --search` |
| `list [--state open\|closed\|all] [--parent <番号>]` | 設定のプロジェクト（サブプロジェクトは含めない）のチケットを全ページ読み、番号・題・人が書いた本文・親チケット・状態・トラッカー・対象バージョン・優先度を返す。既定は開いたチケット。コピーは置き換えない | `gh issue list --json`・`gh api .../sub_issues` |
| `parent <子> (<親>\|--none)` | 親チケットを変え（外し）、読み直す。今の親と同じなら送らない | `gh api --method POST .../sub_issues` |
| `create --file <内容> --key <鍵> [--field k=v…] [--draft <識別子>] [--resend]` | 設定のプロジェクトに起票し、読み直して番号を返す | `gh issue create` |
| `note <番号> (--kind retro\|origin --file <内容> --key <鍵> \| --draft <識別子>) [--resend]` | 注記を種類のまとまりで包んで書き、読み直す。種類は `retro`（振り返りを指す）と `origin`（起票の由来）だけを受ける | `gh issue comment` |
| `edit <番号> --file <本文> --since <履歴の番号>` | 人が書いた部分を置き換え、NDF のまとまりはそのまま残して、読み直す。`--since` より後に本文を変えた履歴があれば書かずに止まる | `gh issue edit --body-file` |
| `status <番号> done\|rejected\|reopen --key <鍵> [--note-file <内容>] [--field k=v…] [--draft <識別子>] [--resend]` | 状態を変え、理由の注記を同じ更新で付けて、読み直す | `gh issue close`・`reopen` |

`--draft` は、止まった書き込みの下書き（操作の種類・宛先・由来の鍵・送ろうとした項目）を使う。下書きの操作の種類と宛先が、打ったサブコマンドと番号に合わなければ止まる。`--resend` は、結果の分からない送信で止まった 1 件を送り直す。

工程の記録の更新は、工程のコマンドが `BodyStore` を通して行う。棚卸しの中での対象バージョンと親チケットの変更は、棚卸しのコマンド（`ndf issues`）が行う。

#### `--field` で足せる項目

| 操作 | 足せる項目 |
| --- | --- |
| 起票 | `tracker_id`・`priority_id`・`assigned_to_id`・`category_id`・`fixed_version_id`・`start_date`・`due_date`・`estimated_hours`・`done_ratio`・`custom_fields` |
| 状態の変更 | 起票の一覧から `tracker_id` を除いたもの（ワークフローが状態ごとに必須にする項目を補う） |
| 注記 | 無し |

**許可の表は、送る項目を組み立てる `write.create` と `write.set_status` の 1 か所で当てる。** 項目は `--field` のほかに内容のファイルと下書きからも来るためである。Redmine の更新は、添付の削除（`deleted_attachment_ids`）や公開範囲の変更（`is_private`）のような別の操作に当たる属性も受け付ける。表に無い名前は理由を示して断り、操作が自分で決める値（起票の `project_id`、状態の変更の `status_id`・`notes` など）はどの経路からも上書きさせない。

### 本文の NDF のセクション

**NDF のセクションは、本文に 1 つの `<pre>` のまとまりとして置く。** 初めて書くときは本文の末尾に足す。中身は GitHub の Issue の本文に書くのと同じ Markdown（`## 進行`・受け入れ条件の確認の表・クリーンアップの記録など）である。`<pre>` で囲むのは、利用先の書式が Textile でも Markdown でも、中身が加工されずに同じ見た目で読めるからである。

```text
<pre>
ndf-block-begin record <16 文字の英数字の乱数>
（中身。& を &amp;、< を &lt; に置き換えたもの）
ndf-block-end record <同じ乱数>
</pre>
```

- 乱数は、中身に同じ文字列があれば作り直す。同じ乱数の開始と終了の目印がそろわないまとまりは、NDF のセクションとして読まない（人が目印を書き写した文を取り違えない）
- まとまりは位置を問わず目印で探す。前と後ろはどちらも人が書いた本文として残し、まとまりだけを元の位置で差し替える。目印のそろったまとまりが 2 つ以上あれば、最後のものを NDF のセクションとする
- 比べる前と目印を探す前に、改行を LF にそろえる（Redmine は本文の保存のときに改行を CRLF へ変える）
- 注記（振り返り・起票の由来・クローズの理由・確認の表を残す注記）も同じ形で書き、種類の語（`retro`・`origin`・`close`・`acceptance-table`）だけを変える

`BodyStore` の呼び出し側には、Redmine の本文を GitHub の本文と同じ形で見せる。読むときは人が書いた部分の後ろに NDF のセクションの中身を戻した文を返し、書くときは受け取った文を分けて、NDF のセクションだけを包み直して元の位置へ戻す。

### 操作ごとの書き方

| 操作 | 書く前に読むもの | 送るもの | 読み直して確かめること |
| --- | --- | --- | --- |
| 本文の更新 | 本文・`updated_on`・履歴（`include=journals`。番号ごとの手元のロックの中） | `PUT /issues/<番号>.json` の `description` だけ | 本文が送った値と同じ。読んだときの最後の履歴より後に、NDF の今回の更新でない本文の変更が無い |
| 注記 | 無し（結果の分からない送信では注記の並び） | `notes` だけ | 同じ `ndf-id` の注記がある |
| 状態の変更 | 今の状態・`is_closed`・`closed_on`・履歴 | `status_id` と、理由の注記があれば `notes`（同じ `ndf-id` の注記が既にあれば送らない） | 状態の ID が送った値と同じ。`is_closed` が完了とやらないの後は真、開き直しの後は偽。理由の注記がある |
| 起票 | 無し（重複の判断は前に AI が行う） | `POST /issues.json` の設定のプロジェクト・題・本文・親チケット・`--field` の項目 | 送ったすべての項目が同じ。応答で読めない項目は確かめられない項目として出し、反映済みにしない |
| 属性の変更（対象バージョン・親チケット） | 今の値 | 変える項目だけ | 変えた項目が同じ |

- 本文の更新と状態・属性の変更は、読んで同じ値なら送らない。打ち直しても 2 回変わることが無いので、識別子を持たない
- 状態の変更の前に `GET /issue_statuses.json` を 1 プロセスに 1 回読み、`statuses.done`・`rejected` が閉じた状態、`reopen` が開いた状態であることを確かめる。違えば送らずに止まる
- 完了とやらないは開いているチケットにだけ、開き直しは閉じているチケットにだけ送る。既に閉じていれば送らず、そのことを結果に出す。打ち直しで状態だけが反映済みなら、理由の注記だけを送る
- 起票と検索は設定のプロジェクトで行う。本文の更新・注記・状態の変更・属性の変更は、工程が指したチケットへそのまま送り、チケットのプロジェクトを照らさない

### 書き込みの識別子

**起票と注記の識別子は、同じ書き込みなら何度打っても同じ値になる。** リポジトリ・接続先・宛先・操作・由来の鍵を並べた値の SHA-256 の先頭 16 文字である。AI が書く本文や題は打ち直しで言い回しが変わりうるので含めない。起票と注記の末尾には `ndf-id: <識別子>` の行を入れる。

| 操作 | 由来の鍵 |
| --- | --- |
| 注記 | `<種類>:<対象>`。振り返りでは全文を置いた PR のコメントの識別子、起票の由来では由来のチケット番号と範囲外の項目の短い名前 |
| 状態の変更に付ける理由の注記 | `close` と宛先・変える先と、元になった工程の対象（閉じる判定をした PR の番号・リリースの識別子・棚卸しの実行の識別子。`--key` で渡す） |
| 確認の表を残す注記 | `acceptance-table:<実行>:<パス>:<表の内容のハッシュ>`（`acceptance_prune` が作る） |
| 起票 | cross-review の残した指摘では PR の番号と指摘の識別子。まとめでは元のチケット番号の並び。範囲外の起票では `--key` で渡す鍵 |

cross-review の残した指摘の起票では、`ndf-id` の行を指摘の目印（`issue_mark`）の行の前に置く。目印が本文の最後の行であることを `leftover_decide.matches_finding` が求めるためである。

### 書き込みの記録と結果の分からない送信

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

| 状態 | 意味 | 同じ識別子でもう一度打ったとき |
| --- | --- | --- |
| 無い | まだ送っていない | 探さずに送る |
| 送信中 | 書き始めた後、結果を記録する前に止まった | 識別子で探す |
| 結果不明 | 書き始めた後に応答を受け取れなかった。5xx。起票の成功の応答から番号を読めない。成功の応答の後の読み直しの失敗。注記が読み直しで見えない | 識別子で探す |
| 作成済み・未確認（起票だけ） | 番号を受け取ったが、読み直しで送った項目と違うか、確かめられない項目がある | POST しない（`--resend` でも）。その番号を読み直し、違う項目を更新で直す。確かめられない項目が残れば止まる |
| 失敗 | 送っていないか、Redmine が受け付けなかったことが確か（ヘッダーを書き終える前の接続の失敗、401・403・404・422） | 送り直す |
| 反映済み | 読み直しで反映を確かめた | 送らずに結果の番号を返す |

送ったかどうかは、`adapters/http.py` の `RequestOptions.hooks` の `on_send`（ヘッダーを書き終えた直後に呼ばれる）で分ける。

| 探す対象 | 探し方 | 読み取りの回数 |
| --- | --- | --- |
| 注記 | 宛先のチケットの注記を読む | 1 回 |
| 起票 | 設定のプロジェクトのチケットを、状態を問わず（`status_id=*`）、作成者と作成日（記録の日付の前日以降）で絞って新しい順に 100 件ずつ読む | 最大 5 回（`limits/redmine.request.json` の `pages`） |

**見つからないときは送り直さずに止まる。** 上限まで読んでも終えられないとき、読み取りが失敗したとき、今のキーの利用者が記録の利用者と違うときも同じである。Redmine の一覧は、キーの利用者に見えないチケットをエラーにせず除くので、0 件でも「無い」とは決められない。停止理由には探した範囲と、Redmine で確かめた後に `--resend` で打つことを出す。

同じ識別子の書き込みを 2 つのプロセスが同時に始めないように、識別子ごとのロック（`writes-<識別子>.lock`）を、記録を読んでから結果の行を足すまで持つ。

### 人の編集との重なり

**本文の更新は、読んでから書くまでの間の画面での人の編集を防げない。** Redmine の取得の応答は `lock_version` を返さないので、API だけでは条件付きの更新を作れない。これは GitHub の本文の更新と同じ扱いである。NDF の工程どうしの重なりは、番号ごとの手元のロック（`BodyLocks`）で防ぐ。

人の編集を上書きしたかは、時刻でなく履歴の番号で見分ける（`updated_on` は秒の単位で、同じ秒の編集を分けられない）。書く前に最後の履歴の番号を持ち、書いた後に `include=journals` で 1 回読み直す。境目より後の本文の変更（`details` の `attr` が `description`）のうち、`new_value` が送った本文と同じ最後の 1 件を NDF の今回の更新とし、ほかに本文の変更が 1 件でもあれば上書きとする。NDF の今回の更新が見つからないのに本文が送った値と同じなら、「確かめられない」とする。

上書きがあれば、その履歴の番号・利用者・時刻を工程の結果に出し、Redmine の履歴から戻すよう案内する。NDF は自動で戻さない。戻す書き込みが、さらに別の編集と重なりうるためである。

### キーの有無と読み書き

| プロセス | 見分け方 | キー | 読み取り | 書き込み |
| --- | --- | --- | --- | --- |
| 前景のコマンド | 利用者がキーを入れて起動した会話で AI か利用者が打つ `ndf`（会話の中のサブエージェントを含む）。下の環境変数のどれも無い | 持つ | Redmine を読み、子を起動する前にコピーを置く | 直接書いて読み直す |
| 前景のコマンドの子（git・gh・テスト・バックグラウンドで続く工程） | `ndf` の子。環境は `domains/relay/session_env.py` が作る | 持たない | コピーを読む | 書かない。工程の記録は手元の進行の状態から作り、次の前景のコマンドが書く |
| NDF が起動した AI（worker・判定・相手役・修正担当・委譲の AI） | `NDF_AI_CHILD` | 持たない | コピーを読む | 書き先・題・本文の案を呼び出し元へ返す。前景の会話の AI が範囲外の起票の手順で書く。振り返りは例外で、worker が PR へ全文を投稿し、工程のコマンドが注記を書く |
| `ndf relay run` が起動した会話（最初の会話を含む） | `NDF_RELAY_DIR` | 持たない | 止まる | 止まる |
| 並列開発計画のレーン | `NDF_RELAY_PLAN`・`NDF_ORGANIZER_DIR` | 持たない | 止まる | 止まる |
| 人のいない実行（Factory） | `NDF_FACTORY_RUN` | 持たない | 止まる | 止まる |
| CD の workflow（`ndf release-steps`） | 会話を持たない | 持たない（secrets から渡さない） | チケットを読まない | チケットへは書かない。リリース記録は対応の記録を作らずに書く |

- `ndf` は起動の直後に `REDMINE_API_KEY` を環境から取り除いてメモリに持ち、ログの伏せ字の対象に足す（`adapters/redmine.py`）。子の環境からも外す（`session_env.py`）
- `ndf relay spawn` の環境は `REDMINE_API_KEY` を空文字で持つ（`hub.py`）。tmux の `new-session` は渡した名前だけを上書きするので、渡さないと tmux サーバーのグローバル環境のキーが残る
- `ndf self install` が置くシェル関数は `claude` を `ndf relay run` にするので、`redmine` のリポジトリで工程を進める会話は、キーを入れたシェルから `command claude` で起動する。`NDF_RELAY_DIR` のある会話で止まるときは、停止理由にこのことを出す
- 前景の会話の中のサブエージェントは会話の環境を受け継ぐので、1 つの会話の中で並列に作業を進める使い方はそのまま使える

**CD の workflow が後回しにした対応の記録は、次にそれを読むキーを持つコマンドが同じプロセスで足してから続きへ進む。** 読むコマンドは `ndf release-steps records`、`ndf loop acceptance show --release`、`ndf records close-release` である。足すのに要る引数はリリース記録と本番ブランチから決まるので、利用者や AI に打たせない。キーが無いか、本番へ入れたコミットを決められないときだけ止まり、結果の `next` に足すコマンドを載せる。`redmine` では、`gh issue close` で閉じる案内を出さない（同じ番号の無関係な GitHub の Issue を閉じるため）。

### チケットのコピー

**コピーは、キーを持たないプロセスが Redmine を読むための唯一の経路である。** 前景のコマンドは、子を起動する前に対象のチケットのコピーを置く（`read.ensure_copies`）。

同じ工程の中では、工程の開始より後に読んだコピーを使い回し、子を何度起動しても GET は 1 回にする。次のときは読み直す。

- コピーが無いか、工程の開始より前に読んだもの
- そのプロセスがそのチケットへ書いた後（読み直しの内容で置き換える）
- 読み取りが 401・403・404 になった後（コピーを消す）

工程の開始は、工程のコマンドが工程に入った時刻で、手元の進行の状態に記録する。コピーは作業の後片付けで消す。

### GitHub に書く形

| 場所 | `redmine` での形 |
| --- | --- |
| PR の題 | AI がチケットの題を書き直した題（工程の引数 `--pr-title`。`redmine` では必須で、無ければ工程に入らない） |
| PR の本文 | `Refs redmine#123` の行と、要求仕様書を持つモードでは要求仕様書へのリンク。チケットの本文を入れない |
| コミットの件名と本文 | `件名 （redmine#123）` |
| 要求仕様書の「元の Issue」の行 | `元の Issue: redmine#123`（設定に `url` があれば `<url>/issues/123` も） |
| PR の本文の「通した工程」の行 | `対象の Issue: redmine#7 redmine#9`・`確認の表: redmine#7 <パス>`（`run_trailer_decide.run_lines` が書き、`parse_trailer` が読む） |
| 作業の全体のブランチ | `<branch_prefix>123-<要約>` |

**`Refs` の行と「通した工程」の行は、書く所と読む所を同じ形に切り替える。** 片方だけを切り替えると、書いた参照を読む所が見つけられない。

| 場所 | 役割 | 管理先の渡し方 |
| --- | --- | --- |
| `contracts/templates/pr.json` | 書いて、既存の PR を確かめる | 差し込みの値 `ref_prefix`（`params.json`。既定は空。`ndf progress` が `redmine` を入れる） |
| `progress/issue_values.requirements_refs` | 書く | 引数 `cfg: Optional[RedmineConfig]` |
| `domains/release/acceptance_record.referenced_issues` | 読む。`redmine` では `Refs redmine#<番号>` だけを拾い、closing keywords の番号は拾わない | 引数 `prefix` |
| `domains/records/cleanup_stage.closing_issues`・Skill `merged` | 読む | `ref_prefix` |
| `core/run_trailer_decide.run_lines`・`parse_trailer` | 書いて読む | 引数 `prefix` |

**対象のチケット番号を `#<番号>` だけの形や closing keywords で書いたものは、push と PR の作成・更新の前に止める。** GitHub が同じ番号の別の Issue や PR をリンクしたり閉じたりしないためである。どれも `redmine` のリポジトリでだけ働く。

| 対象 | 止める場所 |
| --- | --- |
| 工程の PR の題 | `ndf progress` が `--pr-title` を差し込みの `title` にするとき |
| `pr.json` が作る題と本文 | `pr.json` のシェルが、コミットの件名と本文から `redmine#` を除いた文に `#<番号>` が残れば `stopped` で止まる |
| コミット | `ndf worker closing-check --base <参照> --ticket <番号>…`。`redmine` で `--ticket` が無ければ引数の誤りで止まる |
| Skill `pr` が手で作る・直す PR の題と本文 | 同じ `closing-check` に `--title <題> --body-file <本文>` を足す |

#### GitHub に載せる内容

**Redmine から読んだ内容は、書き直した事実と参照だけを GitHub に載せる。** 要求仕様書と設計書には作業に必要な事実を書き直して載せ、本文と注記の原文は引用しない。「リクエスト（原文）」の欄はチケットの参照と読んだ日付にする。`issue_values` はチケットの題と本文を差し込みの `title`・`body_file` に写さず、`body_file` は参照の行だけにする。チケットの題と本文が要る worker はコピーを読む。AI へ渡すチケットの本文は、信用されない入力の囲いに入れる。

設定に `url` を置かないリポジトリでは、GitHub に出すものに Redmine の URL を書かない。cross-review が起票の結果を PR のコメントへ書き戻すときも、`redmine#<番号>` と公開できる停止理由だけを書き、Redmine の `errors` の文と題は書かない。

### 振り返りの記録

**`redmine` では、振り返りの全文を記録の PR のコメント 1 件に置き、対象のチケットにはそのコメントを指す種類 `retro` の注記を書く。** 全文をチケットごとに写すと、1 件を訂正してもほかに古い事実が残り、正本が決まらないためである。

| 手順 | 行う側 | すること |
| --- | --- | --- |
| 全文を置く | worker `retrospective`（キーを持たない） | 文脈の `pr`（工程 `Pull Request` が書く記録の PR）へ `gh pr comment` で 1 件投稿し、URL を結果の `outputs.retro_url` で返す。全文にチケットの原文を書かない |
| 指す注記を書く | `ndf progress`（前景） | 対象のチケットごとに `振り返り: <URL>` の 1 行を種類 `retro` の注記で書く（由来の鍵は `retro:<コメントの識別子>`）。`retro_url` が文脈の `pr` のコメントでなければ止まる。キーが無ければ URL を手元の進行の状態に残し、次の前景のコマンドが書く |
| 閉じるかを判定する | `domains/records/close_release._retro_after` | 種類 `retro` の注記の `created_on` を、最後のリリースの記録の時刻と `datetime` で比べ、後ならば真 |

- `redmine` で文脈に `pr` が無ければ、`ndf progress` は工程 `振り返り` に入る前に止まる。worker に PR を推測させると、無関係な PR に全文を投稿するためである
- `retro_url` は作業の定義（`contracts/worker/kinds.json`）の `optional_outputs` に置き、`redmine` でだけ `ndf progress` が必須にする。`github` では起点が 1 件なら全文を Issue のコメントに置くので、PR のコメントの URL が無い
- 由来の鍵をコメントの識別子で決めるので、振り返りを打ち直せば新しい注記が書け、リリースの記録が新しくなった後も閉じる判定（`NO_RETRO`）から抜けられる
- 工程を通さずに Skill `retrospective` を進めるときは、AI が `ndf tickets note <番号> --kind retro --key <コメントの識別子> --file <1 行のファイル>` を打つ。由来の鍵が同じなので、両方の経路で書いても注記は 1 件である

### 作業の全体のブランチ

| 引数・場面 | 扱い |
| --- | --- |
| `ndf worktree create --ticket <番号> --summary <要約>` | 名前を `<branch_prefix><番号>-<要約>` に組み立てて作る。`<要約>` は `[a-z0-9]+(-[a-z0-9]+)*` だけを受ける |
| 名前を丸ごと渡して `sprint/` の名前を新しく切る | `redmine` では止め、`--ticket` と `--summary` を示す |
| `<branch_prefix>` で始まるが `<branch_prefix><数字>-<要約>` の形でない名前を新しく切る | 形を示して止める |
| ローカルか origin に既にあるブランチ | 上の停止を当てず、作業場所を作る |
| 課題ごとのブランチ（`feat/issue-<番号>-<名前>`）・設計のブランチ | 今の名前のまま |
| 1 つのスプリントに複数のチケット | スプリント実行計画の対象の先頭のチケット番号を使う |
| 進め方 `fast` | 実装の PR のブランチを `<branch_prefix><番号>-<要約>` にする |

**作業の全体のブランチかどうかは、`core/tracker.is_work_branch` だけが答える。** `sprint/` で始まる名前と、`redmine` では判定する時点の設定の `<branch_prefix><数字>-` で始まる名前を、作業の全体のブランチとする。承認の検査（`progress/units_guard.py`）・マージ済みの判定（`domains/worktree/merged_decide.py`）・後片付けの保護（`domains/worktree/cleanup.py`）は、この関数に聞く。名前の比べを 1 か所にまとめたので、`sprint/` 以外の名前でも承認の検査から漏れない。

**リリース処理（`domains/release/process_pulls.py`）は、PR が工程の PR かを設定の履歴とも照らす。** PR を開いてからマージ先が指した各コミットの `.ndf/project.json` の `issues.primary` と `branch_prefix` を読み、どれかの版で `redmine` かつ head が `<branch_prefix><数字>-` で始まれば工程の PR とする。読めない版があれば「決められない」（`UNDECIDED`）にする。作業の全体のブランチが残っている間は `branch_prefix` を変えない（参照文書のセクション 10）。

### 棚卸しの対応先

| GitHub | Redmine | 行うこと |
| --- | --- | --- |
| マイルストーン | 対象バージョン | 既にあるバージョンの読み取りと割り当て。作成と順序の変更は行わない |
| 順位の表（マイルストーンの説明） | 対応先なし | 書かない。順位は棚卸しの報告に出す（バージョンの説明は 255 文字まで） |
| sub-issue | 親チケット | 読み取りと付け替え |
| 種類のラベル | トラッカー | 読み取りだけ |
| 重要度のラベル | 優先度 | 読み取りだけ |
| `wontfix` とクローズ | `statuses.rejected` | 状態の変更と理由の注記 |
| 本文の訂正 | 本文 | 本文を書き換える |
| コメント | 注記 | 注記にする |

開いたチケットは全ページを読み、1 回の応答の上限（100 件）を超えても欠けない。対応先の無い操作は、行わなかったことと理由を棚卸しの報告に出す。

### `issues/` の文書の片付け

`ndf records issues check`・`propose`・`cleanup`・`cleanup --purge` が `issues/<番号>/` の開閉を読む所では、`redmine` ではメインディレクトリの設定で管理先を決め、GitHub の Issue を読まず、チケットの開閉を一覧の照会でまとめて Redmine から読む。読めなければ開閉を「確かめられない」にし、退避と削除へ進めない。削除は背景へ回さず、前景のコマンドの中で進める。

## データ・設定

### 設定

メインディレクトリの `.ndf/project.json` から読む。

```json
{"issues": {"primary": "redmine", "redmine": {
  "url": "https://redmine.example.test", "project": "sample",
  "statuses": {"done": 5, "rejected": 6, "reopen": 2},
  "branch_prefix": "feature/"}}}
```

| 項目 | 決まり |
| --- | --- |
| `url` | 任意。`https://` で始まる（サブディレクトリ可。末尾の `/` は除く）。接続先を公開してよいリポジトリで置き、GitHub に書く参照へチケットの URL を足すのに使う。キーの送り先は決めない。置いたときは `REDMINE_URL` とそろえて比べ、違えば送らずに止まる |
| `project` | 必須。起票と一覧の対象のプロジェクトの識別子 |
| `statuses.done`・`rejected`・`reopen` | 必須。完了・やらない・開き直しに使う状態の ID |
| `branch_prefix` | 必須。英小文字・数字・ハイフン・`/` だけで、`/` で終わる。NDF の接頭辞（`contracts/workflow/progress.json` の `branch_prefixes`。`sprint/`・`feat/`・`design/`・`release/`）と同じ値と、片方がもう片方で始まる値は止める（課題ごとのブランチや設計のブランチまで作業の全体のブランチと判定されるため） |

必須の項目が欠ければ、項目名を示して止まる。

| 環境変数 | 決まり |
| --- | --- |
| `REDMINE_API_KEY` | API キー。秘密（`env.json` の `secret: true`）。ヘッダー `X-Redmine-API-Key` で送る |
| `REDMINE_URL` | 接続先。Redmine へ接続するコマンドで必須。キーはこの URL にだけ送る |

### キーの送り先と検査の範囲

**プロジェクトの Claude Code か Codex の設定が、接続を変える変数を定義していれば、接続せずに止まる（`read.client_of`）。** Claude Code は会話を始めたディレクトリの `.claude/settings.json`・`.claude/settings.local.json` の `env` を利用者の環境変数より後に重ね、Codex は `.codex/config.toml` の `[shell_environment_policy]` の `set` でシェルの環境変数を上書きできる。そのため、リポジトリのファイルが利用者のシェルの値を上書きできる。

| 接続を変える変数（大文字と小文字を区別せずに照らす） | 上書きされたときに起きること |
| --- | --- |
| `REDMINE_URL` | キーが設定の書き手の指定したホストへ送られる |
| `HTTPS_PROXY`・`HTTP_PROXY`・`ALL_PROXY` | キーが書き手のプロキシを通る（`adapters/http.request_json` は環境変数のプロキシを経由する） |
| `SSL_CERT_FILE`・`SSL_CERT_DIR` | 書き手の CA で TLS を検証し、プロキシと組み合わせるとキーを読まれる |

会話を始めたディレクトリは `ndf` のプロセスからは分からない（`CLAUDE_PROJECT_DIR` は hook にだけ渡り、シェルツールの環境には無い。2026-12-09 に確かめた）。そこで、会話を始めうるディレクトリをすべて読む。

| 検査の範囲 | 読み方 |
| --- | --- |
| メインディレクトリの下 | ディレクトリをたどる |
| このリポジトリのすべての作業ツリーの下 | 共通管理ディレクトリの `worktrees/*/gitdir` を読み、作業ツリーの根からたどる（git は起動しない）。相対パスの値は管理領域を起点に解く |
| 今の作業ツリーの根の下 | 作業ディレクトリから上へたどり、`.git` を持つ最初のディレクトリからたどる |
| 作業ディレクトリから上の各ディレクトリ | ファイルシステムの根まで、各ディレクトリの設定だけを読む（たどらない）。利用者の設定の置き場（`~/.claude`・`CLAUDE_CONFIG_DIR`・`~/.codex`・`CODEX_HOME`）は読まない |

- ディレクトリのシンボリックリンクはたどらない。`.claude`・`.codex` かその中の設定ファイルがシンボリックリンクなら、解決先を読む
- `.git` と依存・生成物のディレクトリ（`node_modules`・`.venv`・`venv`・`__pycache__`・`.tox`・`.nox`・`.mypy_cache`・`.pytest_cache`・`.ruff_cache`・`site-packages`）の中は読まない。2026-12-09 に作業ツリーを 233 個持つこのリポジトリで測ると、除くと見るエントリが約 424 万から約 152 万に減り、1.6〜1.8 秒（キャッシュにあるとき）になった。作業ツリー 1 つなら 4 ミリ秒である
- 1 プロセスに 1 回だけたどる。読めない・形の違うファイルは飛ばす

接続を変える変数は、利用者のシェルか利用者の設定（`~/.claude/settings.json`・`~/.codex/config.toml`）に置く。

### 保存先

状態ディレクトリ（`ndf-files.json` の `state-root`。既定は `~/.local/state/ndf/`）の `tickets/<所有者>/<リポジトリ>/` に置く。ファイルは `0600`、ディレクトリは `0700` で作る。**リポジトリと worktree の中には作らない。** 作業ツリーの中に置くと、まとめてステージしたときに Redmine の本文が Git の履歴に入るためである。解決したパスが作業ツリーの中にあれば、何も作らずに止まる。

| データ | 保存先 | 形 | 主な項目 |
| --- | --- | --- | --- |
| 書き込みの記録 | `writes.jsonl` | JSON Lines（状態が変わるたびに 1 行足し、同じ識別子の最後の行が今の値） | 識別子・操作・接続先・宛先・内容のハッシュ・状態・送った利用者の ID・時刻・結果の番号。本文・題・注記の全文とキーは持たない |
| 下書き | `drafts/<識別子>.json` | 1 件ごとの JSON | 操作の種類・宛先・由来の鍵・送ろうとした項目と値のすべて。起票と注記が反映済みにならずに止まったら理由によらず書き、反映済みになったら消す。後片付けでも送れていない下書きは消さない |
| 受け入れ条件の確認の記録（手元） | `acceptance/<接続先>/<番号>.jsonl` | JSON Lines | キーを持たないプロセスが `ndf loop acceptance record` を打つたびに 1 行足す。キーを持つプロセスが本文の確認の表へ書いて読み直した後に、書いた行だけを同じロックの中で取り除く |
| チケットのコピー | `copies/<接続先>/<番号>.json` | チケットごとの JSON | 題・本文・注記・状態と `is_closed`・`closed_on`・プロジェクト・`updated_on`・履歴の番号・読んだ時刻 |

`<接続先>` は、そろえた接続先の URL の SHA-256 の先頭 16 文字である。チケット番号はサーバーごとの番号なので、接続先を切り替えたときに旧サーバーのコピーを読まないように分ける。

### 結果に渡す値

| 値 | 場所 |
| --- | --- |
| `retro_url` | `contracts/schemas/result.schema.json` の `outputs`、`contracts/workflow/context.schema.json`、`contracts/workflow/stages/retrospective.json` の `outputs`・`optional_outputs`、`contracts/worker/kinds.json` の `retrospective` の `optional_outputs` |
| `ref_prefix` | `contracts/templates/params.json` |
| `--pr-title` | `contracts/schemas/io/progress.args.schema.json` |

## 外部連携

| 相手 | 使うもの |
| --- | --- |
| Redmine REST API | `GET /issues/<番号>.json?include=journals`・`GET /issues.json`（100 件ずつ。`total_count` でページを送る）・`GET /projects/<識別子>/search.json`・`POST /issues.json`・`PUT /issues/<番号>.json`・`GET /issue_statuses.json`。キーはヘッダー `X-Redmine-API-Key` |
| HTTP | 既存の `adapters/http.request_json`（httpx）。リダイレクトを追わない。本文に生の制御文字がある応答を読めるように制御文字を許す JSON の読み取り（`strict_json`）を指定する。応答の大きさの上限を引数で渡す |
| GitHub | PR・レビュー・マージ・リリースは今のとおり。`redmine` では GitHub の Issue の API を呼ばない |

時間の上限は `plugins/ndf/contracts/limits/redmine.request.json` が持つ（接続 10 秒・応答の読み終わり 30 秒・応答の本文 16 MiB・起票の探索 5 ページ）。応答の本文が上限を超えたときは、時間切れと分けて止める。

注記の更新の API（`PUT /journals/:id`）は、利用先のバージョンで使えるかを確かめていないので使わない。

## エラー処理

| 起きたこと | 停止理由に出すもの |
| --- | --- |
| 必須の設定の欠け | 設定の項目名 |
| キーが無い | 環境変数の名前と、キーを入れて起動した会話で打つこと。`NDF_RELAY_DIR` のある会話では、`ndf relay run` が起動した会話にはキーを渡さないことと、キーを入れたシェルで `command claude` から起動し直すこと |
| `REDMINE_URL` が無い・設定の `url` と違う | 環境変数の名前と、比べた 2 つの値 |
| プロジェクトの設定が接続を変える変数を定義している | そのファイルのパスと変数の名前と、利用者のシェルか利用者の設定に置く案内 |
| 401・403・404 | HTTP の状態とチケット番号。起票と注記では下書きの識別子 |
| 422 | Redmine が返した `errors` の文・下書きの識別子・打ち直しの案内（起票は `ndf tickets create --draft <識別子> --field k=v…`、状態の変更は `ndf tickets status <番号> <先> --draft <識別子> --field k=v…`、注記は原因を直して `--draft` か直した `--file` で打つ） |
| 状態の ID が設定と合わない | 設定の項目名と、その ID の `is_closed` |
| 起票の後に確かめられない項目がある | 起票した番号と、確かめられなかった項目の名前 |
| 応答が無い・接続できない・5xx | 時間の上限の秒か HTTP の状態と、起票と注記では下書きの識別子 |
| 成功の応答だが読み直しで違う | 対象と、反映されていない項目 |
| キーを持たないプロセスでコピーが無い | キーを持つ会話で打つ `ndf tickets show <番号>` |
| キーを持たないプロセスで書き込みが要る | 書き先・題・本文の案（NDF が起動した AI）か、キーを持たないので止まったこと |
| 結果の分からない起票か注記が見つからない | 探した範囲と、Redmine を確かめた後に打つ `--resend` |

Redmine が応答しない間は、その操作が失敗として止まる。工程の記録は手元の進行の状態から作り直せるので、次のコマンドで本文に書き直される。

## セキュリティ

**構造で防ぐのは、次の 3 つである。**

- NDF が起動する子の環境へキーが渡ること
- 転送（3xx）でキーが `REDMINE_URL` と別のホストへ送られること
- リポジトリのファイル（`.ndf/project.json` の `url`、検査の範囲の `.claude/settings*.json` の `env`、`.codex/config.toml` の `shell_environment_policy.set`）だけで、キーの送り先か通り道が変わること

**同じ利用者の権限で動くプロセスが、意図してキーを読み出す操作は防がない。** キーを入れた会話の AI は環境変数からキーを読める。キーを持たないプロセスも、`/proc/<pid>/environ`（親の `ndf` や会話の Claude Code）と tmux サーバーのグローバル環境（`tmux show-environment -g`）から読める。次の場合も防がない。

- 検査の範囲の外で会話を始め、その会話の設定が接続を変える変数を定義したまま、このリポジトリへ `cd` して `ndf` を打つ
- サブモジュールの外側のリポジトリで、作業ディレクトリの上に無いディレクトリで会話を始めてから、サブモジュールへ `cd` する
- 依存と生成物のディレクトリの中の設定で会話を始める
- 会話の AI が `REDMINE_URL` を書き換えてその場で `ndf` を打つ

防ぐには、AI を動かすプロセスを別の利用者やコンテナに分けるか、会話の AI がキーを読めない置き方にする必要がある。後者は「キーは環境変数からだけ読む」という要求と両立しない。

**共通原則の C8 は「GitHub Issues と、`.ndf/project.json` の `issues.primary` で設定した課題管理を除く、外部の課題管理（Redmine・Notion など）へ書き込む」である。** `issues.primary` が `github` のリポジトリから Redmine へ書く場合や、`issues.others` に挙げた管理先へ書く場合は、今のとおり人の承認が要る。`issues.primary` や `issues.redmine` の変更は C7（利用者の設定の書き換え）に当たり、PR のレビューと承認ゲートで人が見る。

## 運用

- **利用先が設定するもの**: `.ndf/project.json` の `issues.primary: redmine` と `issues.redmine`、利用者のシェルの `REDMINE_URL`・`REDMINE_API_KEY`
- **工程を進める会話**: キーを入れたシェルから `command claude` で起動した 1 つの会話。`ndf relay run` が起動した会話・並列開発計画のレーン・Factory では、`redmine` のリポジトリの工程を通せない
- **必須の項目がある利用先**: 422 で止まったら、利用者が示した値を `--draft` と `--field` でその 1 件に足して打つ
- **人の編集を上書きしたと結果に出たとき**: Redmine の履歴から戻す
- **後から書き込みをたどるとき**: 起票と注記は書き込みの記録、本文の更新と状態の変更は Redmine の履歴（NDF のキーの利用者の変更として残る）

**リリース後に、試してよい実在のチケット 1 件で次を確かめる。** テストはサーバーに接続しないので、これらは測れていない。

- 題と本文が読め、工程を通しても GitHub の Issue が作られず、工程の記録とクローズが質問なしに Redmine に反映される
- 利用先の Redmine のバージョンでの応答の形（`status.is_closed`・`closed_on`・親チケット・`journals` の `details`）
- `<pre>` の NDF のセクションの画面での見え方
- 工程 1 回の GET の回数と時間
- 必須の項目の 422 の文から、利用者が項目の指定の名前を決められるか

## テスト観点

Redmine の応答はテストで差し替え、実際のサーバーへは接続しない。差し替えの部品（偽の Redmine）は `plugins/ndf/tests/support/fake_redmine.py` にある。`.md` の文言を固定するテストは書かない。

| 観点 | 確かめること |
| --- | --- |
| 読み取り | チケットを指して始めると題と本文が要求の工程の入力になる。生の制御文字を含む応答も読める |
| GitHub に触れない | 要求から完了・クローズ・棚卸しまで通して、GitHub の Issue の作成・読み取り・書き換えが 0 件 |
| 停止理由 | 設定の欠け・キーの欠け・`REDMINE_URL` の欠けと食い違い・401・403・404・422・無応答が、それぞれ原因の分かる停止理由になる |
| 本文の NDF のセクション | 工程に入るたびに `## 進行` が変わり、人が書いた部分と注記は変わらない。中身に `</pre>` や目印と同じ行を含んでも戻る。人が目印を書き写した文と取り違えない。まとまりの後ろに人が追記しても追記を残して同じまとまりを差し替える。CRLF の本文でも目印を特定できる |
| 人の編集の上書き | 読んだときの最後の履歴より後に NDF の今回の更新でない本文の変更があると、同じ秒・同じアカウントでも結果に出る |
| 記録の置き場 | 受け入れ条件の確認・クリーンアップは本文の NDF のセクションに、振り返り・起票の由来・クローズの理由は注記に残る |
| 完了の判定 | 閉じてよい判定で完了の状態になり、閉じない判定では変わらない。人が先に閉じたチケットには送らない |
| 範囲外の起票 | 重複が無ければ 1 件起票し、あれば由来の注記になる。検索を読み切れなければ重複なしとしない |
| cross-review の起票 | 残した指摘が起票され、2 回目の実行で増えない。失敗の理由が PR の記録に残る。書き戻しのコメントに Redmine の `errors` の文と題が出ない |
| まとめ | まとめ用のチケットの 1 行目に元の一覧があり、まとめ用を閉じた後にだけ元を閉じる |
| 棚卸し | 100 件を超える開いたチケットを全件読む。本文の訂正が本文に反映される。行わなかった操作と理由が報告に出る |
| 読み直し | 204 で状態が変わらない応答、完了の後に `is_closed` が偽の応答を失敗にする。`reopen` に閉じた状態の ID を設定すると送らずに止まる |
| 二重の書き込み | 応答を失った起票と注記を打ち直しても 1 件のまま。初回の送信では探索の GET が 0 回。見つからなければ送り直さずに止まる。キーの利用者が変わった後は一覧が 0 件でも送り直さない。番号を受け取った後の不一致では `--resend` でも POST しない |
| 必須の項目 | 422 で値を作らず下書きが残り、`--draft` と `--field` で起票と状態の変更ができる。表に無い項目と `project_id`・`status_id` を、どの経路で渡しても断る |
| 承認 | 工程を通す間に書き込みの承認の質問が出ない。承認ゲートの定義が 2 つのまま。Redmine へ接続する前に GitHub の API を呼ばない |
| キーを持たないプロセス | `NDF_AI_CHILD`・`NDF_RELAY_PLAN`・`NDF_FACTORY_RUN`・`NDF_RELAY_DIR` のある環境で接続が 0 件のまま止まる。`ndf relay run` の最初の会話の環境にキーが無い。`ndf relay spawn` の環境は `REDMINE_API_KEY` を空文字で持つ |
| キーの漏れ | 目立つ値のキーが、出力・書いたファイル・送る本文・子の環境と引数に現れない。転送を追わない |
| プロジェクトの設定の検査 | 検査の範囲のどれか（作業ディレクトリの上に無いサブディレクトリ・`.worktrees/` の下の別の作業ツリーを含む）の Claude Code か Codex の設定に接続を変える変数があると、リクエスト 0 件で止まる。`CLAUDE_PROJECT_DIR` が無くても同じ。利用者の設定にあるときは止まらない |
| 作業の全体のブランチ | `--ticket --summary` で `<branch_prefix><番号>-<要約>` になる。新しく切る形の違う名前と、`redmine` での `sprint/` の名前は止まる。既にあるブランチの作業場所は作れる。NDF の接頭辞を `branch_prefix` に設定すると止まる |
| ブランチの扱い | 承認の検査・マージ済みの判定・後片付けで `sprint/` と同じになる。PR を開いた後に `branch_prefix` を変えても旧接頭辞の PR を工程の PR と判定する。読めない版があれば工程の外と確定しない |
| GitHub に書く参照 | `#<番号>` や closing keywords のコミット・PR の題・PR の本文が止まる。題だけに `#<番号>` がある PR も止まる。`redmine` で `closing-check` に `--ticket` が無ければ止まる |
| `Refs` と「通した工程」の行 | 書く所と読む所が同じ形（`redmine#<番号>`）で、`github` では今のとおり `#<番号>` |
| GitHub に載せる内容 | 工程が作る PR の題と本文にチケットの原文が出ない。`url` を置かないリポジトリでは Redmine の URL が出ない。`--pr-title` が無ければ工程に入らない |
| チケットを指す URL | 同じホストで別のベースパスの URL とポートの違う URL を止め、大文字のホストと末尾の `/` は受ける |
| コピー | 401・403・404 の後にコピーが消える。接続先を変えると旧接続先のコピーを読まない。同じ工程で子を何度起動しても GET は 1 回 |
| 起票と検索のプロジェクト | 起票の `project_id` をどの経路でも変えられない。検索は設定のプロジェクトの中だけ |
| 退行 | `github`・未設定・`markdown` のリポジトリで、今あるテストがすべて通り、呼び出しが変わらない |
| 手順書 | `grep -rniE 'redmine\|ndf tickets' --include='*.md' plugins/ndf/skills plugins/ndf/agents` の当たりが参照文書だけで、`contracts/worker/kinds.json` に `redmine` の語が無い |

主なテストは `plugins/ndf/tests/core/test_tracker.py`・`tests/adapters/test_redmine.py`・`tests/domains/tickets/`・`tests/domains/backlog/test_issues_redmine.py` にある。

## 関連リンク

- [#5418 Redmine をチケットの正本にするリポジトリで development-workflow を通す](https://github.com/devbasex/ai-plugins/issues/5418)
- [PR #5435 設計](https://github.com/devbasex/ai-plugins/pull/5435)・[PR #5536 実装](https://github.com/devbasex/ai-plugins/pull/5536)
- [課題管理ツールごとの事情](../../plugins/ndf/skills/development-workflow/references/issue-trackers.md)
- [NDF の CLI のランチャーと自己導入](ndf-cli-launcher-and-self-install.md)（Codex の設定の読み順）
- [Redmine REST API](https://www.redmine.org/projects/redmine/wiki/Rest_api)・[Rest_Issues](https://www.redmine.org/projects/redmine/wiki/Rest_Issues)
