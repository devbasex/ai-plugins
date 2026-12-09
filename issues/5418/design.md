# development-workflow: Redmine のチケットを、GitHub の Issue と同じ運用で読み書きできる（#5418）

これまでの工程は、対象を GitHub の Issue としてしか読み書きできなかった。そのため Redmine でチケットを管理する利用先は、チケットごとに GitHub の Issue を作って 2 か所で管理していた。
この設計が対象にするのは、`.ndf/project.json` の `issues.primary` が `redmine` のリポジトリである。そこでは、読み取り・進捗記録・クローズ・起票・棚卸しを Redmine のチケットに対して行う。
Redmine への書き込みは、GitHub の Issue と同じく工程の各操作の中で直接行い、書き込みごとの承認は求めず、書いた後に読み直して反映を確かめる。
採らなかった案は「決定の記録」に、Redmine の API と使えるライブラリの調査は末尾の「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[requirements.md](requirements.md) 。要求はこちらを正とする）にある。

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
- 各操作は、GitHub の Issue へ書くのと同じ位置で、Redmine へ直接書く。書いた後に読み直し、反映を確かめてから成功にする（決定 3）
- この設計では、書き込みごとの承認は求めない。共通原則の C8 の「外部の課題管理」からは、GitHub Issues に加えて、`issues.primary` で設定した課題管理を除く文に改める（決定 4・6）
- この設計では、工程の記録は、GitHub と同じくチケットの本文のセクションに書く。GitHub でコメントにしている記録は注記にする（決定 9）
- この設計では、API キーを使うのは、利用者が `REDMINE_API_KEY` を入れて始めた会話で打つ `ndf` のコマンドだけにする。キーは、利用者が環境変数 `REDMINE_URL` に入れた接続先にだけ送る。リポジトリの設定ファイルだけでは送り先は変わらない（決定 5）。NDF が起動する AI はコピーを読み、書き込みの案を呼び出し元へ返す（決定 8）
- この設計では、GitHub の PR の題と本文を、チケットの題と本文の原文から作らない。題は AI が書き直して工程に渡し、本文は参照と要求仕様書へのリンクだけにする（決定 16）
- 手順（Skill の本文・references・エージェント定義・worker の作業の定義）は、課題管理ツールを抽象化した語で書く。例は「課題管理ツールにチケットを起票する」「チケットを閉じる」である。`github` と `redmine` の分岐は書かない。ツールごとの事情は、新設の参照文書 `skills/development-workflow/references/issue-trackers.md`（課題管理ツールごとの事情）の 1 か所にまとめる。手順は、そのセクションを指す。事情とは、チケットを指す書き方・コマンド・状態・本文と注記の使い分け・GitHub だけの概念の対応先などである（決定 17。「手順と課題管理ツールごとの事情」）

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| NDF の開発ワークフロー | Issue の管理先・本文の NDF のセクション・書き込みの記録・チケットのコピー |

Redmine との関係は腐敗防止層（Anticorruption Layer）にする。Redmine の API の形（`issue.subject`・`journals` など）は、Redmine のアダプターの中だけで扱う。ほかのモジュールは NDF の語（題・本文・注記・閉じているか）を受け取る。

この文書の「前景のコマンド」は、利用者が API キーを入れて起動した会話で、AI か利用者が直接打つ `ndf` のコマンドを指す。含むものと含まないものは、末尾の「用語」の表にある。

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
| I2 | 管理先の設定 | API キーは、利用者が環境変数 `REDMINE_URL` に入れた接続先にだけ送り、転送を追わない。設定に `url` があって `REDMINE_URL` と違えば送らない。検査の範囲（メインディレクトリ・このリポジトリのすべての作業ツリー・今の作業ツリーの下と、作業ディレクトリから上の各ディレクトリ。「設定」）の `.claude/settings.json`・`.claude/settings.local.json` の `env`、または `.codex/config.toml` の `[shell_environment_policy]` の `set` が、接続を変える変数（`REDMINE_URL`・プロキシ・TLS の CA の変数。「設定」）のどれかを定義していれば送らない | 送らずに止まる |
| I3 | チケット | 読み直して反映を確かめるまで、書き込みを成功にしない | 失敗として理由を出す |
| I4 | 書き込みの記録 | 同じ識別子の起票と注記は、Redmine に 2 件にならない | 応答を受け取れなかった 1 件は、打ち直しのときに識別子を探す。見つからないときは送り直さずに止まる |
| I5 | 管理先の設定 | `redmine` のリポジトリでは、NDF は GitHub の Issue を作らず・書き換えず・クローズしない | テストで落とす |
| I6 | チケット | NDF が本文を更新するときは、NDF のセクションだけを差し替え、人が書いた部分を NDF が直して送ることはない（棚卸しの本文の訂正と、`gh issue edit --body` に当たる `ndf tickets edit` を除く）。書いた後の読み直しで、読んでから書くまでの間の人の編集を上書きしたと分かれば、それを結果に出す | テストで落とす |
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

E5（NDF が書き込みの承認を得た）は、書き込みごとの承認を求めないので、この設計には無い。番号は要求仕様書のドメインイベントにそろえて残す。

## 機能一覧

| # | 機能 | 誰が使うか |
| --- | --- | --- |
| F1 | Redmine のチケットを指して工程を始め、完了まで通す | 開発者 |
| F3 | 接続先とプロジェクトを設定する | リポジトリの管理者 |
| F4 | 範囲外の起票・残した指摘の起票・まとめ・棚卸しを Redmine に行う | 開発者 |
| F5 | 課題管理ツールによらない手順を読み、ツールごとの具体的な書き方とコマンドを 1 つの参照文書のセクションで引く | 手順を読む AI・手順を書く開発者 |

F2（Redmine への書き込みの内容を見て、承認するか見送る）は、書き込みごとの承認を求めないので、この設計には無い。

## 構成要素

この設計で「作業の全体のブランチ」と呼ぶのは、1 回のスプリントの作業を集め、承認ゲートを通ってベースブランチへ入るブランチである。要求仕様書の受け入れ条件 19・20 の「1 回の開発の変更をまとめて取り込むブランチ」と同じものを指す。今は `sprint/<名前>` で、課題ごとのブランチ（`feat/issue-<番号>-<名前>`）はここから切る。この設計では、`redmine` のリポジトリで `<branch_prefix><番号>-<要約>` も作業の全体のブランチに含める。

| 要素 | 責務 |
| --- | --- |
| Issue の管理先（新設 `core/tracker.py`） | 設定から種類を決める。参照の書き方・URL・GitHub に書く形・作業の全体のブランチかの判定を持つ。HTTP を知らない |
| Redmine のアダプター（新設 `adapters/redmine.py`） | REST API の呼び出しと応答の変換。失敗を原因の分かる理由にする。設定は読まず、URL・キー・時間の上限を引数で受ける |
| チケットの読み書き（新設 `domains/tickets/`） | 読み取りとコピー（`read.py`）、書き込みと読み直し・識別子・書き込みの記録（`write.py`）、`ndf tickets` のサブコマンド（`cli.py`） |
| 本文の保存先（`core/issue_body.py`） | `BodyStore` の Redmine の実装を足す。本文の NDF のセクションを読み、差し替えて書く |
| API キーの保持（`cli.py`・`adapters/run_log.py`・`domains/relay/session_env.py`・`hub.py`） | 起動の直後に環境変数から取り出してメモリに持ち、伏せ字の対象に足す。子の環境から外す |
| 工程の記録と差し込み（`progress/command.py`・`run.py`・`records.py`・`issue_values.py`・`invoke.py`・`units_criteria.py`） | チケットを指す書き方を受け、管理先の部品を通して読み書きする。子を起動する前にコピーを置く |
| 受け入れ条件・完了・クローズ（`domains/loop/acceptance*.py`・`domains/records/cli.py`・`close_release.py`・`cleanup_stage.py`・`domains/release/acceptance_prune.py`・`domains/materials/cli.py`） | 判定の規則は変えず、入力の読み取りと書き込みを管理先の部品に替える |
| 起票（`domains/crossreview/leftover.py`・`cli.py`・`cli_report.py`） | 起票先のインターフェースの Redmine の実装を使う。結果を PR の起票の記録に書き戻す |
| 棚卸し（`domains/backlog/`） | 読み書きを GitHub の実装と Redmine の実装で差し替える（新設 `issues_redmine.py`）。対応先の無い操作は理由を報告に出す |
| GitHub に書く参照（`progress/issue_values.py`・`core/issue_docs.py`・`requirements_decide.py`・`run_trailer_decide.py`・`worker.py`・`domains/records/requirements_cmd.py`・`domains/release/acceptance_record.py`・`record_read.py`・`contracts/templates/pr.json`・`params.json`） | `redmine#<番号>` を書いて読む（`url` を設定に置いたリポジトリでは URL も）。PR の題と本文をチケットの原文から作らない。`#<番号>` だけの形を検査で止める |
| ブランチの判定（`progress/model.py`・`units_guard.py`・`domains/worktree/merged_decide.py`・`cleanup.py`・`domains/release/process_pulls.py`） | `sprint/` を自分で比べるのをやめ、作業の全体のブランチかを 1 つの関数に聞く |
| GitHub の Issue を番号で読む箇所（`progress/plan/idle.py`・`report.py`・`core/refs/__init__.py`・`core/plan/cli.py` の `_criteria_counts`） | `redmine` では読まない。`ndf plan units` が `legacy-refactor` で課題の本文から受け入れ条件を数える所は、チケットの本文から数える |
| `issues/` の文書の片付け（`domains/records/issues_cmd.py`・`issues_conditions.py`・`issues_entry.py`） | `ndf records issues check`・`propose`・`cleanup`・`cleanup --purge` が `issues/<番号>/` の課題の開閉を読む所。`redmine` では、メインディレクトリの設定で管理先を決め、GitHub の Issue を読まずに、チケットの開閉を一覧の照会でまとめて Redmine から読む。読めなければ開閉を「確かめられない」にし、退避と削除へ進めない。削除は背景へ回さず、キーを持つ前景のコマンドの中で進める |
| 設定と表（`contracts/` のスキーマ・環境変数・サブコマンド・状態のファイル・時間の上限） | 設定の項目・`REDMINE_API_KEY`・新しいサブコマンドと保存先を足す |
| 共通原則（`contracts/data/ndf-common-principles.md`） | C8 の行を改める（決定 6） |
| 課題管理ツールごとの事情（新設 `skills/development-workflow/references/issue-trackers.md`） | GitHub Issues と Redmine のチケットを指す書き方・コマンド・状態・本文と注記の使い分け・GitHub だけの概念の対応先などを、セクションごとに 2 つのツールで並べて持つ唯一の文書（決定 17） |
| 手順（各 Skill の本文と references・`contracts/worker/kinds.json` の `summary`） | 課題管理ツールを抽象化した語で書き、ツールごとの事情は参照文書のセクションを指す。`github` と `redmine` の分岐を書かない（決定 17） |

```mermaid
graph TB
    MAIN["__main__.py（実装の注入）"] --> TK
    MAIN --> PT
    DOM["domains の各コマンド"] --> TK["domains/tickets（読み取り・書き込み）"]
    DOM --> IB
    PROG["progress の各コマンド"] --> PT["progress/tickets_port（口）"]
    PROG --> IB["core/issue_body（口 TicketIO）"]
    PROG --> TR["core/tracker"]
    TK --> IB
    TK --> TR
    TK --> RM["adapters/redmine"]
    RM --> HTTP["adapters/http"]
```

依存は上から下だけにする。層の順は、構造の検査（`checks/rules.json` の `layers`）のとおり `adapters` < `core` < `progress` < `domains` である。下の層は上の層を import しない。そのため、`progress` と `core/issue_body` は `domains/tickets` を直接読まない。それぞれの層に置いた口で受ける。口は、`progress/tickets_port` の Protocol `Tickets` と、`core/issue_body` の Protocol `TicketIO` である。実装を注入するのは一番上のエントリポイントの `__main__.py` で、今の Issue の文書の片付け（`command.set_issue_docs`）と同じ形である。`domains/crossreview` と `domains/backlog` は `domains/tickets` の公開する関数だけを使い、Redmine のアダプターを直接読まない。

### 手順と課題管理ツールごとの事情

**手順の本文は、課題管理ツールを抽象化した語で書き、`github` と `redmine` の分岐を書かない（決定 17）。** ツールごとの事情は、新設の参照文書 `skills/development-workflow/references/issue-trackers.md`（課題管理ツールごとの事情）の 1 か所にまとめる。手順は、そのセクションを相対パスで指す。

たとえば Skill `estimate` の手順 1 は、次のように書き換える。

| | 文 |
| --- | --- |
| 今 | 課題番号なら `gh issue view <番号>` で本文を読む |
| 書き換えた後 | チケットを読む（コマンドは [課題管理ツールごとの事情](../development-workflow/references/issue-trackers.md) の「チケットを読む」） |

参照文書のセクションは、GitHub Issues なら `gh issue view <番号>`、Redmine なら `ndf tickets show <番号>` を並べて示す。

コードがツールの違いを吸収する所は、このセクションの前までの設計のままにする。コードとは、`ndf` のサブコマンドの出力・差し込みの値 `ref_prefix`・worker へ渡す規則文 `WORK_RULES`・`closing-check` の検査である。参照文書が持つのは、手順を読む AI が自分で打つコマンドと書く形だけである。

手順の本文で使う語と、指す参照文書のセクションは次のとおりである。

| 手順の本文の語 | 指すセクション |
| --- | --- |
| 課題管理ツール・チケット | 1「課題管理ツールの決め方と接続」 |
| チケットを指す書き方で書く（コミット・PR の本文・文書の参照の行） | 2「チケットを指す書き方」 |
| チケットを読む・開いたチケットを全件読む・チケットの進行を読む・実装の PR を引く | 3「チケットを読む」 |
| チケットを探す・課題管理ツールにチケットを起票する・チケットに由来を残す | 4「探す・起票する」 |
| チケットの本文の NDF のセクションに書く・チケットの本文を直す・チケットにコメントを残す | 5「本文とコメント」 |
| チケットを閉じる・やらないとして閉じる・重複として閉じる・開き直す | 6「状態と閉じる」 |
| マイルストーン・sub-issue・ラベル・順位の表（棚卸しの NDF の語）・親子を結ぶ・親の子と子の親を読む・マイルストーンの説明を読む | 7「GitHub だけの概念の対応先」 |
| 振り返りを置く・振り返りへ辿る経路を作る | 8「振り返りの置き場」 |
| 要求仕様書・設計書・PR にチケットの内容を載せる | 9「GitHub に載せる内容」 |
| 作業の全体のブランチを作る | 10「作業の全体のブランチ」 |

参照文書の目次（セクションの並び）と、各セクションに並べる事情は次のとおりである。どのセクションも、GitHub Issues と Redmine の 2 列の表で書く。

| セクション | GitHub Issues | Redmine |
| --- | --- | --- |
| 1 課題管理ツールの決め方と接続 | `issues.primary` が `github` か未設定。認証は `gh` | `issues.primary` が `redmine`。設定 `issues.redmine`、環境変数 `REDMINE_URL`・`REDMINE_API_KEY`（プロジェクトの Claude Code と Codex の設定に置かない）。キーを入れたシェルから `command claude` で起動した会話で工程を進め、`ndf relay run` が起動した会話・並列開発計画のレーン・Factory では工程を通せない（決定 5・8） |
| 2 チケットを指す書き方 | `#<番号>`。コミットは `（#<番号>）`、PR の本文は既定ブランチ宛てで `Refs #<番号>`、ほかは closing keywords を本文だけに書く | `redmine#<番号>`。設定に `url` があれば URL も書く。コミットは `（redmine#<番号>）`、PR の本文は `Refs redmine#<番号>`。closing keywords と `#<番号>` だけの形を書かない。`closing-check` に `--ticket` と PR の `--title`・`--body-file` を渡す。マージした PR の本文からは `Refs redmine#<番号>` を拾う（決定 1・「GitHub に書く形」） |
| 3 チケットを読む | `gh issue view <番号>`（本文の `## 進行`・`createdAt`・`closedAt`）。開いた課題の全件は `gh issue list --state open --limit 1000 --json number,title,labels,milestone,body`。実装の PR は `closedByPullRequestsReferences` | `ndf tickets show <番号>`（`sections` の `## 進行`・`created_on`・`closed_on`・親チケット・注記の種類と作成時刻）。開いたチケットの全件は `ndf tickets list`（本文・トラッカー・対象バージョン・親チケットつき。全ページを読むので件数の上限は無い）。実装の PR は `gh pr list --state all --search "redmine#<番号> in:body"`。同じ番号の GitHub の Issue を読まない |
| 4 探す・起票する | `gh issue list --state all --search`・本文とコメントから探す `gh search issues --match body --match comments`・`gh issue create`・由来は `gh issue comment` | `ndf tickets search`（開いた・閉じたチケットの題・本文・注記から探す）・`ndf tickets create --key`・由来は `ndf tickets note <重複先> --kind origin --key <元のチケット番号>-<範囲外の項目の短い名前>`（起票の `--key` と同じ値）。必須の項目は `--draft`・`--field` で足す（決定 11・12） |
| 5 本文とコメント | 進行と確認の表は本文のセクション（`## 進行` など）。本文を直すのは `gh issue edit --body-file`。コメントは `gh issue comment` | 進行と確認の表は本文の NDF のセクション（工程のコマンドが書く）。本文を直すのは `ndf tickets show` で読んで `ndf tickets edit --since` で書く。コメントに当たる記録は注記（決定 9） |
| 6 状態と閉じる | `gh issue close`（`--reason "not planned"`・`--duplicate-of`。理由は `--comment`）・`gh issue reopen`・`gh issue view --json state` | `ndf tickets status <番号> done\|rejected\|reopen --key <鍵> --note-file <理由>`。`--note-file` は `gh issue close --comment` に当たり、理由の注記を同じ更新で付ける。省けるが、理由を添えて閉じる手順では必ず渡す。重複で閉じる側は残す側への由来の注記と `rejected`。設定の状態の ID を使う（決定 13） |
| 7 GitHub だけの概念の対応先 | マイルストーン・ラベル・sub-issue・順位の表。親子を結ぶのは `gh api --method POST repos/<所有者>/<リポジトリ>/issues/<親>/sub_issues`、親の子は `gh api .../issues/<親>/sub_issues`、子の親は GraphQL の `parent`。マイルストーンの説明は `gh api repos/<所有者>/<リポジトリ>/milestones` | 決定 14 の表（対象バージョン・トラッカー・優先度・親チケット）と、写せないもの（順位の表・マイルストーンの作成と順序の変更）。親子を結ぶのは `ndf tickets parent <子> <親>`、親の子は `ndf tickets list --parent <親>`、子の親は `ndf tickets show <子>` の `parent`。マイルストーンの説明に書く、並列に進める課題の組の表（「### 並列の組（見込み）」）に当たるものは持たないので、Skill `issue-plan-strategy` の `references/sprint-plan.md` の、表が無いときの手順（課題の本文を読んで作業を決める）で進める |
| 8 振り返りの置き場（下の「手で閉じる条件 3」は、Skill `progress-tracking` の、AI が課題を手で閉じる前に確かめる条件の 3 番目で、最終工程が振り返りのときに振り返りの記録があることを求める。詳しくは「GitHub に書く形」の末尾） | 全文を Issue か PR のコメントに置き、Issue の本文に `振り返り: <URL>` の行を足す。手で閉じる条件 3 はこの行 | 全文を振り返りの PR（スプリントの PR）のコメント 1 件に置き、チケットへは種類 `retro` の注記で指す（工程を通さないときは `ndf tickets note --kind retro`）。手で閉じる条件 3 は最後のリリースの記録より後の種類 `retro` の注記（「振り返りの記録」） |
| 9 GitHub に載せる内容 | Issue の原文を要求仕様書の「リクエスト（原文）」に引用してよい | 原文を引用しない。「リクエスト（原文）」の欄はチケットの参照と読んだ日付。要求・受け入れ条件・「起票者の推定」・設計・PR・コミット・振り返りには書き直した事実を載せ、題を載せるときも書き直す。設定に `url` が無ければ Redmine の URL を書かない（決定 16） |
| 10 作業の全体のブランチ | `ndf worktree create sprint/<名前>` | `ndf worktree create --ticket <番号> --summary <要約>`。作業の全体のブランチが残っている間は `branch_prefix` を変えない（決定 15） |

**手順の本文を書き換える対象は、そのリポジトリの課題管理ツールのチケットを読み書きする手順である。** 書き換えの前後と指すセクションは、詳細設計書の「設定と表・手順書」の表にある。次のものは書き換えない。

- 相手が GitHub のリポジトリそのものである手順
  - 上流のリポジトリへの起票の `out-of-scope/references/issue-target.md`
  - 別のリポジトリへ渡る並列開発計画の `development-workflow/references/parallel-cross-repo.md`
  - マージした PR を読む `gh pr` のコマンド
- 棚卸しの手順のマイルストーン・sub-issue・ラベルの語。`ndf issues` のコマンドが受ける NDF の語として残し、Redmine での対応先はセクション 7 が持つ。残すのは語だけである。手順の中で GitHub の Issue の親子やマイルストーンを直に読み書きする `gh api`・`gh search issues` のコマンドは、書き換える対象である
- 例として GitHub のコマンドを挙げているだけの文（`development-workflow/references/work-vessels.md` の読む量の例など）

## データ構造

### 保存先と 4 種類のデータ

次の表の 4 種類を、状態ディレクトリの `tickets/<所有者>/<リポジトリ>/` に保存する。状態ディレクトリは、表 `contracts/domains/ndf-files.json` の場所 `state-root` である。既定は `~/.local/state/ndf/` で、`NDF_STATE_HOME` か `XDG_STATE_HOME` があればその下になる。ファイルは `0600`、ディレクトリは `0700` で作る。どれも Redmine の本文か書き込み先を含みうるためである。

**この保存先は、リポジトリと worktree の中に作らない。** 作業ツリーの中に置くと、まとめてステージしたときに Redmine の本文が Git の履歴に入り、push 先の閲覧者に届くためである。保存先を作る前に、解決したパスが Git の作業ツリーの中にあれば、何も作らずに止まり、環境変数を直すよう停止理由に出す。

表の `<接続先>` は、接続先の URL をそろえた文字列の SHA-256 の先頭 16 文字である。Redmine のチケット番号はサーバーごとの番号なので、接続先を切り替えたときに旧サーバーのコピーを新サーバーの同じ番号のチケットとして読まないように、接続先ごとに分ける。

| データ | 保存先（`tickets/<所有者>/<リポジトリ>/` の下） | 形 | 主な項目 | 書き方 |
| --- | --- | --- | --- | --- |
| 書き込みの記録 | `writes.jsonl` | JSON Lines | 起票と注記（理由の注記を含む）の識別子・操作・接続先・宛先・内容のハッシュ・状態（送信中・反映済み・結果不明・作成済み・未確認・失敗）・送った Redmine の利用者の ID・時刻・結果の番号（起票では番号を受け取った時点で持つ）。本文・題・注記の全文は持たない | 状態が変わるたびに 1 行足す。今の値は同じ識別子の最後の行 |
| 下書き | `drafts/<識別子>.json` | 1 件ごとの JSON | 操作の種類・宛先・由来の鍵と、送ろうとした起票・注記・状態の変更の項目と値のすべて | 起票と注記（理由の注記を含む）が反映済みにならずに止まったときは、理由によらず 1 回書く。接続できない・401・403・404・422・5xx・無応答・結果不明・読み直しの不一致のどれも含む。反映済みになったら消す |
| 受け入れ条件の確認の記録（手元） | `acceptance/<接続先>/<番号>.jsonl` | JSON Lines | `ndf loop acceptance record` に渡した実行・要求仕様書のパス・条件の区分と確かめた手段。本文の全文は持たない | キーを持たないプロセス（worker など）が `record` を打つたびに 1 行足す。キーを持つプロセスが本文の確認の表へ書いて読み直した後に、書いた行だけを取り除く。足すのと取り除くのは同じロックの中で行い、書いている間に足された行は残す（詳細設計の「受け入れ条件・完了・クローズ」） |
| チケットのコピー | `copies/<接続先>/<番号>.json` | チケットごとの JSON | 題・本文・注記・状態と `is_closed`・`closed_on`・プロジェクト・`updated_on`・履歴の番号・読んだ時刻 | 前景のコマンドが読んだら置き換える |

### 書き込みの識別子

**起票と注記の識別子は、同じ書き込みなら何度打っても同じ値になるように決める。** 識別子は、リポジトリ・接続先・宛先・操作・由来の鍵を並べた値のハッシュ（SHA-256 の先頭 16 文字）である。内容（AI が書く本文や題）は、打ち直しのたびに言い回しが変わりうるので含めない。由来の鍵は、書くコマンドが次の表のとおりに作る。

| 操作 | 由来の鍵 |
| --- | --- |
| 注記 | 注記の種類（振り返りの `retro`・起票の由来の `origin`）と、その注記の元になった対象を `<種類>:<対象>` の形で並べたもの。対象は、振り返りでは全文を置いた PR のコメントの識別子、起票の由来では由来のチケット番号と範囲外の項目の短い名前（起票の鍵と同じ形）である。由来のチケット番号だけにすると、同じ重複先へ足す 2 件目の項目が 1 件目と同じ識別子になり、反映済みとして送られない。`ndf tickets note` では `--kind` と `--key` から作る（「コマンド」）。工程 `振り返り` では `ndf progress` が作る（「振り返りの記録」） |
| 状態の変更に付ける理由の注記 | `close` の種類と、宛先のチケット番号と、変える先（`done`・`rejected`・`reopen`）と、その状態の変更の元になった工程の対象（閉じる判定をした PR の番号・リリースの識別子・棚卸しの実行の識別子）。開き直した後にもう一度閉じるときは元の工程の対象が違うので、別の識別子になる。このうち工程の対象は、`ndf tickets status` の `--key` で呼び出し側の AI が渡す。種類・宛先・変える先は、コマンドが引数から足す |
| 確認の表を残す注記 | `acceptance-table` の種類と、残す表の実行の識別子・要求仕様書のパス・表の内容のハッシュ（`acceptance_prune.table_digest`）を `acceptance-table:<実行>:<パス>:<ハッシュ>` の形で並べたもの。確認の表を本文から整理するとき、対応の記録に写した確認の表のコピーと行が違う表を、消す前に注記へ残す（詳細設計の「受け入れ条件・完了・クローズ」）。同じ表をもう一度残そうとしても同じ識別子になり、2 件書かない。内容が違えば別の注記になる。`acceptance_prune` がこの鍵を作る |
| 起票 | cross-review の残した指摘では PR の番号と指摘の識別子。まとめでは元のチケット番号の並び。範囲外の起票では、`ndf tickets create --key <鍵>` で呼び出し側の AI が渡す鍵（元のチケット番号と、範囲外の項目の短い名前） |

起票と注記（状態の変更に付ける理由の注記を含む）の末尾には `ndf-id: <識別子>` の行を入れる。理由の注記も書き込みの記録に行を足す。本文の更新と、状態・属性の値の変更は識別子を持たない。読んで同じ値なら送らないので、打ち直しても 2 回変わることが無いためである。

cross-review の残した指摘の起票では、`ndf-id` の行を、今の指摘の目印（`issue_mark`）の行の前に置く。目印が本文の最後の行であることを、今の `leftover_decide.matches_finding` が求めるためである（詳細設計の「起票」）。

### 書き込みの記録の状態

| 状態 | 意味 | 同じ識別子でもう一度打ったとき |
| --- | --- | --- |
| 無い | まだ送っていない | 探さずに送る |
| 送信中 | リクエストを書き始めた後に、結果を記録する前に止まった | 「結果の分からない送信」の手順で探す |
| 結果不明 | リクエストを書き始めた後に応答を受け取れなかった | 同じ |
| 作成済み・未確認（起票だけ） | 起票の応答で番号を受け取ったが、読み直しで送った項目と違う、または読み直しで確かめられない項目がある。行に番号を持つ | 送らない（`--resend` でも POST しない）。その番号のチケットを読み直し、違う項目は更新で直してからもう一度確かめる。確かめられない項目が残れば、番号とその項目を出して止まる |
| 失敗 | 送っていないか、Redmine が受け付けなかったことが確か（401・403・404・422 の応答・書き始める前の接続の失敗） | 送り直す |
| 反映済み | 読み直しで反映を確かめた | 送らずに結果の番号を返す |

注記を送って成功の応答を受けたのに、読み直しで同じ `ndf-id` の注記が見えないときは「失敗」にしない。Redmine が受け付けなかったとは確かでないので（見えない理由は、読み直しの失敗や権限の違いもありうる）、「結果不明」にする。次に打ったときは「結果の分からない送信」の手順で探す。

記録の行は、後から対象のチケット・操作・結果を手元でたどるために残す（要求仕様書の非機能の条件の運用・保守性）。キーは書かない。

### 本文の NDF のセクション

**NDF のセクションは、本文に 1 つのまとまりとして置く。** 初めて書くときは本文の末尾に足す。中身は GitHub の Issue の本文に書くのと同じ Markdown（`## 進行`・受け入れ条件の確認の表・クリーンアップの記録など）である。全体を `<pre>` と `</pre>` で囲み、利用先の書式が Textile でも Markdown でも同じ見た目で読めるようにする（前提 4）。まとまりの前と後ろの部分は、どちらも人が書いた本文である。利用者が Redmine の画面で説明の末尾に追記すると、まとまりは末尾でなくなる。そのため、まとまりは位置を問わず目印で探し、書くときは前と後ろの人の文を両方ともそのまま残して、まとまりだけを元の位置で差し替える。目印のそろったまとまりが 2 つ以上あれば、最後のものを NDF のセクションとし、ほかは人の文として残す。

- 内側の 1 行目を開始の目印 `ndf-block-begin record <乱数>`、最後の行を終了の目印 `ndf-block-end record <乱数>` にする。乱数は 16 文字の英数字で、中身に同じ文字列があれば作り直す
- 中身の `&` を `&amp;`、`<` を `&lt;` に置き換えて書き、読むときに戻す。中身の `</pre>` は `&lt;/pre>` になるので、Redmine の画面でも `<pre>` がそこで閉じない
- 同じ乱数の開始と終了の目印がそろわないまとまりは、NDF のセクションとして読まない（人が目印を書き写した文を取り違えない）
- 注記（振り返り・起票の由来・クローズの理由・確認の表を残す注記）も同じ形で書き、種類の語（`retro`・`origin`・`close`・`acceptance-table`）だけを変える。注記の末尾には `ndf-id` の行を入れる

`BodyStore` の呼び出し側（`progress/records.py` など）には、Redmine の本文を GitHub の本文と同じ形で見せる。読むときは、人が書いた部分（まとまりの前と後ろ）の後ろに、NDF のセクションの中身を戻して並べた文を返す。書くときは、受け取った文を人が書いた部分と NDF のセクションに分け、NDF のセクションだけを `<pre>` のまとまりに包み直して、読んだときのまとまりの位置へ戻す。分け方は詳細設計の「本文の保存先」にある。

### チケットのコピー

**コピーは、キーを持たないプロセスが Redmine を読むための唯一の経路として置く。** キーを子に渡さない（受け入れ条件 22）ので、子が Redmine を直接読む経路は作れない。前景のコマンドは、子を起動する前に対象のチケットを読み、コピーを置く。比べる相手は、同じ情報を子の起動の引数や入力で渡す経路である。

| 経路 | GET の回数 | 手元に残るもの |
| --- | --- | --- |
| コピー（この設計） | 対象のチケット 1 件につき、前景のコマンドが子を起動する前に 1 回。同じ工程の中で子を何度起動しても増えない | 作業の後片付けまで、所有者だけが読めるファイル |
| 子の起動ごとに引数や入力で渡す | 子を起動するたびに 1 回。worker・判定・相手役と、工程の中で何度も起動する | 残らないが、渡した内容は子の会話の記録に残る |

**同じ工程の中では、読んだコピーを使い回す。** 前景のコマンドは、子を起動する前に、対象のチケットのコピーがその工程の開始より後に読んだものなら、読み直さずに使う（`read.ensure_copies`）。次のときは `ensure_copies` が GET で読み直す。

- コピーが無い、またはその工程の開始より前に読んだもの
- そのチケットの読み取りが 401・403・404 になった後（コピーを消すので、次の呼び出しではコピーが無い）

そのプロセスがチケットへ書いたときは、書く関数が反映を確かめる読み直しの GET を 1 回行い、その内容と時刻でコピーを置き換える。そのため、書いた後の `ensure_copies` は GET をしない。

工程の開始は、工程のコマンドが工程に入った時刻で、手元の進行の状態に記録する（詳細設計の「工程の記録と差し込み」）。コピーは、その作業の後片付けの時点で消す。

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
| `url` | 任意。`https://` で始まる URL（サブディレクトリ可。末尾の `/` は除く）。接続先を公開してよいリポジトリで置き、GitHub に書く参照へチケットの URL を足すのに使う。キーの送り先は決めない。置いたときは、`REDMINE_URL` とそろえて比べ、違えば送らずに止まる |
| `project` | 必須。起票と一覧の対象のプロジェクトの識別子 |
| `statuses.done`・`rejected`・`reopen` | 必須。完了・やらない・開き直しに使う状態の ID |
| `branch_prefix` | 必須。作業の全体のブランチの名前の接頭辞（例: `feature/`）。英小文字・数字・ハイフン・`/` だけで、`/` で終わる。NDF が自分のブランチに使う接頭辞（進行の表 `contracts/workflow/progress.json` の `branch_prefixes` の値。今は `sprint/`・`feat/`・`design/`・`release/`）と同じ値、およびそれらと片方がもう片方で始まる値（`feat/x/` など）は、設定の検査で止める。これらの値を許すと、課題ごとのブランチや設計のブランチまで作業の全体のブランチと判定されるので、それを防ぐためである。ブランチの名前は `<branch_prefix><番号>-<要約>` になる |
| 読む場所 | メインディレクトリの `.ndf/project.json`（今の `issues.primary` と同じ） |
| API キー | 環境変数 `REDMINE_API_KEY`。表 `env` に秘密の行として足す |
| 接続先 | 環境変数 `REDMINE_URL`。Redmine へ接続するコマンドでは必須で、無ければ名前を示して止める。キーはこの URL にだけ送る。表 `env` に行として足す |

必須の項目が欠ければ、項目名を示して止まる。書き込みの承認の取り方の項目（`approval`）は持たない。

**キーの送り先は、利用者の側の環境変数 `REDMINE_URL` で決める（決定 5）。** キーと送り先を、どちらも利用者の側に置くためである。リポジトリの `.ndf/project.json` の `url` だけで送り先が決まると、危険がある。利用者がキーを入れたまま、別の clone や書き換えられた設定を持つ作業ツリーで `ndf` を打つと、キーが設定の書き手の指定したホストへ送られる。`gh` も、認証情報をホストごとに利用者の側に持ち、リポジトリのファイルでは送り先が変わらない。設定に `url` があれば、接続の前に `REDMINE_URL` とそろえて比べ、違えば 2 つの値を示して送らずに止まる。

**プロジェクトの Claude Code の設定が、キーの送り先か通り道を変える環境変数を定義していれば、接続せずに止まる。** Claude Code は、会話を始めたディレクトリの `.claude/settings.json` と `.claude/settings.local.json` の `env` を重ねる。重ねる順は、利用者の環境変数より後である。このリポジトリの `domains/relay/account_effective.effective_env` も同じ順で重ねる（読むのは `cwd / ".claude"`）。プロジェクトの設定で無視するのは、`CLAUDE_*` の 3 つだけである。そのため、別の clone や書き換えられた作業ツリーで会話を始めると、リポジトリのファイルが利用者のシェルの値を上書きできる。上書きされると困る環境変数は、次の 3 種類である（以下「接続を変える変数」）。

| 環境変数 | 上書きされたときに起きること |
| --- | --- |
| `REDMINE_URL` | キーが設定の書き手の指定したホストへ送られる。設定の `url` を省けば、不一致の検査にも当たらない |
| `HTTPS_PROXY`・`HTTP_PROXY`・`ALL_PROXY` | 接続先の URL は変わらないまま、キーが書き手のプロキシを通る。`adapters/http.request_json` は、環境変数のプロキシを `_env_proxy` で選んで経由する |
| `SSL_CERT_FILE`・`SSL_CERT_DIR` | httpx が TLS の検証にこの CA を使う。上のプロキシと組み合わせると、書き手の CA の証明書で通信を復号でき、キーを読まれる |

変数の名前は、大文字と小文字を区別せずに照らす（httpx は `https_proxy` などの小文字の名前も読む）。

**会話を始めたディレクトリは、`ndf` のプロセスからは分からない。** サブディレクトリで会話を始めれば、そのディレクトリの `.claude/settings*.json` が効く。しかし、Claude Code が会話を始めたディレクトリを渡す環境変数 `CLAUDE_PROJECT_DIR` は、hook に渡すものである。2026-12-09 に Claude Code のシェルツールで `env` を打って確かめた。`CLAUDE_CODE_SESSION_ID` などはあったが、`CLAUDE_PROJECT_DIR` は無かった。そこで、`client_of` は会話を始めたディレクトリを特定せず、会話を始めうるディレクトリをすべて読む。読む範囲（以下「検査の範囲」）は次の 4 つで、そのすべての `.claude/settings.json` と `.claude/settings.local.json` を読む。どれかの `env` が接続を変える変数を定義していれば、そのファイルの場所と変数の名前を示して止まる。

| 検査の範囲 | 読み方 | 防ぐ場合 |
| --- | --- | --- |
| メインディレクトリの下 | ディレクトリをたどる | メインディレクトリのサブディレクトリや、その下の `.worktrees/` の作業ツリーで会話を始めてから、別の場所へ `cd` した場合 |
| このリポジトリのすべての作業ツリーの下 | 共通管理ディレクトリ（`adapters/git_layout.layout_of(main).common`。`main/.git` がファイルになる `--separate-git-dir` のリポジトリとサブモジュールでも求まる）の `worktrees/*/gitdir` を読み、書かれたパスの親を作業ツリーの根としてたどる（git は起動しない）。相対パスの値（`worktree.useRelativePaths`）は、Git と同じく、その `gitdir` ファイルを置いた管理領域 `worktrees/<名前>/` を起点に解く。メインディレクトリの下にある作業ツリーは重ねてたどらない | メインディレクトリの外の作業ツリーで会話を始めてから、メインディレクトリか別の作業ツリーへ `cd` した場合 |
| 今の作業ツリーの根の下 | `ndf` を打ったプロセスの作業ディレクトリから上へたどり、`.git` を持つ最初のディレクトリからたどる | 上の 2 つに無い作業ツリー（`gitdir` が消えたものなど）で打った場合 |
| 作業ディレクトリから上の各ディレクトリ | ファイルシステムの根まで、各ディレクトリの `.claude`・`.codex` の設定だけを読む（たどらない）。利用者の設定の置き場（`~/.claude`・`CLAUDE_CONFIG_DIR`・`~/.codex`・`CODEX_HOME`）は読まない | 作業ツリーの中のサブモジュールや入れ子のリポジトリで打ち、`.git` を持つ最初のディレクトリが外側の作業ツリーでない場合。読むのは作業ディレクトリから上の各ディレクトリの設定だけで、外側のリポジトリのほかのサブディレクトリと作業ツリーはたどらない |

この範囲の外で会話を始め、この範囲の中へ `cd` して `ndf` を打つ場合（別のリポジトリや、このリポジトリと関係の無いディレクトリで会話を始めた場合）は防がない（「キーで防げる範囲」）。

- たどり方: ディレクトリをたどる。ディレクトリのシンボリックリンクはたどらない。`.git` の中と、依存と生成物のディレクトリの中も読まない。依存と生成物のディレクトリは、`node_modules`・`.venv`・`venv`・`__pycache__`・`.tox`・`.nox`・`.mypy_cache`・`.pytest_cache`・`.ruff_cache`・`site-packages` である
- シンボリックリンクの設定: `.claude`・`.codex` のディレクトリか、その中の設定ファイルがシンボリックリンクなら、解決先を読む。リポジトリはシンボリックリンクをコミットでき、Claude Code と Codex はリンク先の設定を読むためである。解決先がリポジトリの外でも読む
- 1 プロセスに 1 回だけたどる。git も API も呼ばない
- 読めない・JSON でないファイルは、Claude Code も使わないので飛ばす
- 検査の範囲は、詳細設計書の `context_of` が `TicketsContext` に入れる

**依存と生成物のディレクトリを除くのは、たどる時間を抑えるためである。** 2026-12-09 に、作業ツリーを 233 個持つこのリポジトリのメインディレクトリで測った結果は次のとおりである。

| たどり方 | 見るエントリの数 | かかった時間 |
| --- | --- | --- |
| `.git` だけを除く | 約 424 万 | 3.8〜12.8 秒（ファイルの情報がキャッシュにあるとき）、116 秒（初回） |
| `.git` と依存と生成物のディレクトリを除く | 約 152 万 | 1.6〜1.8 秒（キャッシュにあるとき）、6.2 秒（初回） |
| 作業ツリー 1 つ（このリポジトリの作業ツリーの根から、除いてたどる） | 約 4,600 | 4 ミリ秒 |

除いても、作業ツリーが多いリポジトリでは Redmine へ接続するコマンドのたびに 2 秒近くかかる。作業ツリーの少ないリポジトリでは数十ミリ秒以内である。候補を git で求める方式は採らない。作業ツリーごとに git を 1 回起動すると 1 回 15 ミリ秒前後で、233 個では約 3.5 秒かかり、たどるより遅い。さらに、無視されたファイルの `.claude/settings.local.json` や、キーを持たない AI が作業ツリーに書いた未追跡のファイルを、追跡中のファイルの一覧からは拾えない。メインディレクトリの外の作業ツリーは、上の測定に入っていない。外の作業ツリー 1 つにつき、上の表の「作業ツリー 1 つ」と同じ程度の時間が足される。

接続を変える変数は、利用者のシェルか利用者の設定（`~/.claude/settings.json`）に置く。

**Codex のプロジェクトの設定が接続を変える変数を定義していても、接続せずに止まる。** NDF は Codex でも動く。Codex は、プロジェクトのルートから作業ディレクトリまでの各 `.codex/config.toml` を読む。読むのは、信頼したディレクトリのものである（[docs/specifications/ndf-cli-launcher-and-self-install.md](../../docs/specifications/ndf-cli-launcher-and-self-install.md) の設定の読み順）。その `[shell_environment_policy]` の `set` は、シェルのコマンドの環境変数を上書きできる。Codex の作業ディレクトリも `ndf` を打つディレクトリと同じとは限らない。そこで `client_of` は、Claude Code の設定と同じ検査の範囲のすべての `.codex/config.toml` を `tomllib` で読む。`shell_environment_policy.set` が接続を変える変数を定義していれば、そのファイルの場所と変数の名前を示して止まる。信頼したかどうかは読まずに、あれば止める。読めない・TOML でないファイルは飛ばす。接続を変える変数は、利用者のシェルか利用者の Codex の設定（`~/.codex/config.toml`）に置く。

この 2 つの検査は、どちらも手元の値とファイルを読むだけで、API の呼び出しと承認は増えない。接続のたびに GitHub の設定や承認の証跡と照らすことはしない。`.ndf/project.json` の Redmine の設定の変更は C7 に当たり、ほかの `.ndf/` の変更と同じく PR のレビューで見る。

### チケットを指す書き方

| 書き方 | `redmine` での扱い |
| --- | --- |
| `redmine#123`・`<url>/issues/123`・`#123`・`123` | チケット 123 |
| GitHub の Issue の URL・接続先（`REDMINE_URL`）と違う URL | 正しい書き方を示して止まる |

URL は、スキーム・ホスト・ポート・ベースパス（接続先のパスの部分）の 4 つをそろえてから、接続先（`REDMINE_URL`。設定に `url` があれば同じ値）と比べる。4 つがすべて一致し、その後ろが `/issues/<数字>`（末尾の `.json` などの形式の指定を除く）だけのときに受ける。そろえ方は、スキームとホストを小文字にし、既定のポート（`https` の 443）を省き、パスの末尾の `/` を除く。同じホストの別のベースパス（`https://host/a` と `https://host/b`）の URL は、ホストが同じでも止める。

### コマンド

新しいサブコマンドの組 `ndf tickets` を足す。GitHub の Issue で AI が打つ `gh issue view`・`list`・`create`・`comment`・`edit`・`close` に当たる。結果は今の結果 JSON の形である。Redmine へ接続するサブコマンドは、どれもキーが要る。

| コマンド | すること | 当たる `gh` の操作 |
| --- | --- | --- |
| `show <番号>` | 題・本文・状態・注記・最後の履歴の番号を返し、コピーを置き換える。本文は人が書いた部分で、NDF のまとまりの位置には目印の行 `<!-- ndf-block -->` を置く。注記はそれぞれ作成時刻（`created_on`）を持ち、NDF のまとまりで包んだ注記は種類（`retro`・`origin`・`close`）も持つ。NDF のまとまりの中身（`## 進行` などのセクション）は、本文と別の項目 `sections` で返す（引継ぎの後に進行を戻す手順が読む）。親チケットの番号（`parent`）も返す（棚卸しが子の親を読む）。チケットの作成と完了の時刻（`created_on`・`closed_on`）も返す（見積もりが実績の経過を読む） | `gh issue view` |
| `search <語>` | 開いたチケットと閉じたチケットを検索する | `gh issue list --search` |
| `list [--state open\|closed\|all] [--parent <番号>]` | 設定のプロジェクトのチケット（サブプロジェクトのチケットは含めない）を全ページ読み、番号・題・人が書いた本文・親チケットと、状態・トラッカー・対象バージョン・優先度の ID と名前を返す。既定は開いたチケットだけ。`--parent` を渡すと、その親チケットの子だけを返す。コピーは置き換えない | `gh issue list --json`・`gh api .../sub_issues` |
| `parent <子の番号> (<親の番号>\|--none)` | 子チケットの親を変え（`--none` で外し）、読み直す。今の親と同じなら送らない | `gh api --method POST .../sub_issues` |
| `create --file <内容> --key <鍵> [--field k=v…] [--draft <識別子>] [--resend]` | 設定のプロジェクトに起票し、読み直して番号を返す。`<内容>` は題・本文・親チケットを持つ JSON のファイル（形は `tickets.args.schema.json`）。`--draft` は、前に止まった起票の下書きを使う。`--resend` は「結果の分からない送信」で止まった 1 件を送り直す | `gh issue create` |
| `note <番号> (--kind <種類> --file <内容> --key <鍵> \| --draft <識別子>) [--resend]` | 注記を種類 `<種類>` の NDF のまとまりで包んで書き、読み直す。`<種類>` は `retro`（振り返りを指す注記）と `origin`（起票の由来の注記）だけを受ける。ほかの値は、理由の注記の `close`（`status` が書く）を含めて引数の誤りとして送らずに止まる。由来の鍵は `<種類>:<鍵>` にする。`--draft` では種類と鍵を下書きから読み、`--kind` か `--key` を渡して下書きと違えば止まる。`--field` は受けない | `gh issue comment` |
| `edit <番号> --file <本文> --since <履歴の番号>` | 人が書いた部分を `<本文>` で置き換え、NDF のまとまりはそのまま残して、読み直す。`<本文>` は `show` が返した本文を直したもので、目印の行 `<!-- ndf-block -->` の位置に今のまとまりを戻す（目印の行が無ければ末尾に置き、2 つ以上なら止まる）。`--since` は `show` が返した最後の履歴の番号で、それより後に本文を変えた履歴があれば、書かずに止まる | `gh issue edit --body-file` |
| `status <番号> done\|rejected\|reopen --key <鍵> [--note-file <内容>] [--field k=v…] [--draft <識別子>] [--resend]` | 状態を変え、理由の注記を同じ更新で付けて、読み直す。`--key` は理由の注記の由来の鍵（「書き込みの識別子」） | `gh issue close`・`reopen` |

この設計では、工程の記録（NDF のセクション）の更新は、Redmine でも工程のコマンドが `BodyStore` を通して行う。`edit` は、今の手順で AI が `gh issue edit --body` で本文を直す所に当たる。例は、まとめ用の課題の 1 行目の一覧から直っていない番号を外す手順（Skill `progress-tracking`）と、見積もりで本文を書き直す手順（Skill `estimate`）である。手順の本文は「チケットの本文を直す」と書く。参照文書のセクション 5「本文とコメント」が、2 つの形を並べる。1 つは GitHub Issues の `gh issue edit --body-file` である。もう 1 つは、Redmine の `ndf tickets show` で読んで `ndf tickets edit` で書く形である（「手順と課題管理ツールごとの事情」）。振り返りの「振り返り:」の行を足すかも、参照文書のセクション 8「振り返りの置き場」が持つ（「GitHub に書く形」の後の「振り返りの記録」）。`--since` で止めるのは、`show` で読んでから `edit` で書くまでの間が AI の作業を挟んで長く、その間の人の編集を AI が古い本文で消しうるためである。この設計では、棚卸しの中での対象バージョンと親チケットの変更は、棚卸しのコマンド（`ndf issues`）が行う。棚卸しの外で親子を結ぶときは `ndf tickets parent` を使う（参照文書のセクション 7）。

**下書きは、止まった書き込みを同じ形で打ち直すための記録である。** 下書きは、操作の種類（起票・注記・状態の変更）・宛先（注記と状態の変更ではチケット番号。起票では設定のプロジェクト）・由来の鍵・送ろうとした項目と値のすべてを持つ。`--draft <識別子>` で打つと、下書きの操作の種類と宛先が、打ったサブコマンドと引数の番号に合うときだけ使う。合わなければ、下書きの種類と宛先を示して止まる。由来の鍵は下書きから読むので、`--draft` では `--key` を渡さない（渡して下書きと違えば止まる）。

422 のときに停止理由に出す打ち直しの案内は、操作ごとに次のとおりにする。

| 操作 | 422 の後に打つもの |
| --- | --- |
| 起票 | `ndf tickets create --draft <識別子> --field k=v…` |
| 状態の変更 | `ndf tickets status <番号> <先> --draft <識別子> --field k=v…`（ワークフローが状態ごとに必須にする項目を足す） |
| 注記 | 注記は `--field` で足す項目を持たない。`errors` の文の原因（権限・注記の長さなど）を Redmine か内容のファイルで直し、`ndf tickets note <番号> --draft <識別子>` か、直した `--file` で打ち直す |

#### `--field` で足せる項目

**`--field` で足せる項目は、操作ごとに次の業務の項目に限る。** Redmine の更新は、DELETE のメソッドを使わずに別の操作に当たる属性も受け付けるためである。例は、添付の削除（`deleted_attachment_ids`）と公開範囲の変更（`is_private`）である。根拠は [Redmine の `Issue` の更新できる属性](https://github.com/redmine/redmine/blob/master/app/models/issue.rb) である。2026-12-08 に現行のソースで確かめた。表に無い名前は、理由を示して断る。

| 操作 | `--field` で足せる項目 |
| --- | --- |
| 起票 | `tracker_id`・`priority_id`・`assigned_to_id`・`category_id`・`fixed_version_id`・`start_date`・`due_date`・`estimated_hours`・`done_ratio`・`custom_fields` |
| 状態の変更 | 起票と同じ一覧から `tracker_id` を除いたもの（Redmine のワークフローが状態ごとに必須にする項目を補うため） |
| 注記 | 無し（422 になったら失敗として理由を出す） |

どの操作でも、次の項目は断る。題・本文・状態・親チケットは、それぞれの操作の内容として渡す。

`deleted_attachment_ids`・`uploads`・`project_id`・`is_private`・`private_notes`・`watcher_user_ids`・`notes`・`subject`・`description`・`status_id`・`parent_issue_id`・`lock_version`

**許可の表は、送る項目を組み立てる `write.create` と `write.set_status` で当てる。** コマンドの引数を読む所（`cli.py`）では当てない。項目を渡す経路は `--field` のほかに、内容のファイル（`--file`・`--note-file`）と下書きがある。そのため、どの経路から来た項目も、組み立ての 1 か所で同じ表と照らす。内容のファイルが持てるのは、起票では題・本文・親チケット、注記と理由の注記では本文だけで、それ以外の名前は表と照らして断る。操作が自分で決める値（起票の `project_id`、状態の変更の `status_id`・`notes` など）は、どの経路からも上書きさせない。

### 失敗の形

| 起きたこと | 停止理由に出すもの |
| --- | --- |
| 必須の設定の欠け | 設定の項目名 |
| キーが無い | 環境変数の名前と、キーを入れて起動した会話で打つこと。`NDF_RELAY_DIR` のある会話では、`ndf relay run` が起動した会話にはキーを渡さないことと、キーを入れたシェルで `command claude` から起動し直すこと |
| `REDMINE_URL` が無い・設定の `url` と違う | 環境変数の名前と、比べた 2 つの値（キーは送らない） |
| プロジェクトの Claude Code の設定か Codex の設定が、接続を変える変数（`REDMINE_URL`・プロキシ・TLS の CA の変数）を定義している | そのファイルのパスと変数の名前と、その変数を利用者のシェルか利用者の設定に置く案内（キーは送らない） |
| 401・403・404 | HTTP の状態とチケット番号。起票と注記では下書きの識別子（送ろうとした項目は下書きに残る） |
| 422 | Redmine が返した `errors` の文と、下書きの識別子と、操作ごとの打ち直しの案内（「コマンド」の表の後）。送ろうとした項目は下書きに残る |
| 状態の ID が設定と合わない | 設定の項目名と、その ID の `is_closed` |
| 起票の後に確かめられない項目がある | 起票した番号と、確かめられなかった項目の名前。打ち直しても POST しない |
| 応答が無い・接続できない・5xx | 時間の上限の秒か HTTP の状態と、起票と注記では下書きの識別子（送ろうとした項目は下書きに残る） |
| 成功の応答だが読み直しで違う | 対象と、反映されていない項目 |
| キーを持たないプロセスでコピーが無い | キーを持つ会話で打つ `ndf tickets show <番号>` |
| キーを持たないプロセスで書き込みが要る | 書き先・題・本文の案（NDF が起動した AI）か、キーを持たないので止まったこと（「キーの有無と読み書き」の表） |
| 結果の分からない起票か注記が見つからない | 探した範囲と、Redmine を確かめた後に打つ `--resend` |

### GitHub に書く形

| 場所 | `redmine` での形 |
| --- | --- |
| PR の題 | AI がチケットの題を書き直した題（工程の引数 `--pr-title`）。チケットの題をそのまま使わない |
| PR の本文 | `Refs redmine#123` の行と、要求仕様書を持つモードでは要求仕様書へのリンク。チケットの本文を入れない。要求仕様書へのリンクで本文を作る場合（`requirements_refs`）は、設定に `url` を置いたリポジトリでチケットの URL も足す |
| PR の本文の参照の行を読む所 | `pr.json` の既存の PR の確かめ・`acceptance_record.referenced_issues`・クリーンアップの記録の対象を集める `cleanup_stage.closing_issues`・Skill `merged` は `Refs redmine#123` を読む |
| コミットの件名と本文 | `件名 （redmine#123）` |
| 要求仕様書の「元の Issue」の行 | `元の Issue: redmine#123`。設定に `url` を置いたリポジトリでは `<url>/issues/123` も足す |
| 作業の全体のブランチ | `<branch_prefix>123-<要約>`（設定の例では `feature/123-<要約>`。要約は英小文字・数字・ハイフン） |

**この設計では、`Refs` の行を、書く所と読む所の両方で同じ形に切り替える。** 片方だけを切り替えると、書いた参照を読む所が見つけられない。

| 側 | 場所 |
| --- | --- |
| 書く所 | 通常の PR 作成のテンプレート `contracts/templates/pr.json`、要求仕様書へのリンクで本文を作る `progress/issue_values.requirements_refs` |
| 読む所 | `pr.json` の既存の PR の確かめ（`probe`）、対応の記録（リリースの対応の記録 `acceptance`。記録の PR（リリースに含めた PR のうち番号が最も小さい PR）のリリース記録に入り、本番へ入れたコミットの要求仕様書と、Issue ごとの確認の表のコピーを指す。ふだんは `ndf release-steps record` が作り、後から足すときは `ndf release-steps record-acceptance` を打つ。[release-steps.md](../../plugins/ndf/skills/release/references/release-steps.md)）の `domains/release/acceptance_record.referenced_issues`、クリーンアップの記録の対象を集める `domains/records/cleanup_stage.closing_issues`、Skill `merged` |

管理先は次のとおり渡す。

| 場所 | 管理先の渡し方 |
| --- | --- |
| `pr.json` | 差し込みの値 `ref_prefix` を足す（`contracts/templates/params.json`。既定は空）。`ndf progress` は `redmine` のリポジトリで `redmine` を入れる。`Refs ${ref_prefix}#<番号>` を書き、同じ形で確かめる |
| `requirements_refs` | 引数 `cfg: Optional[RedmineConfig] = None` を足す。呼ぶ `ndf records requirements pr-body` が `kind_of` を見て渡す |
| `referenced_issues` | 引数 `prefix: str = ""` を足す。`redmine` では `Refs redmine#<番号>` だけを拾い、GitHub の closing keywords の番号は拾わない |

**PR の本文の「通した工程」の番号の行も、書く所と読む所を同じ形に切り替える。** この行は `Refs` の行ではない。工程が PR の本文に書く「対象の Issue: #7 #9」と「確認の表: #7 <パス>」の行である。書くのは `core/run_trailer_decide.run_lines`、読むのはリリースの対応の記録が呼ぶ `parse_trailer` である。`redmine` では、どちらも番号を `redmine#<番号>` の形にする（`対象の Issue: redmine#7 redmine#9`）。書く側だけを変えるとリリースの対応の記録が実行の行を読めず、変えなければ PR の本文に `#<番号>` が残る（受け入れ条件 21）。どちらも引数 `prefix` で管理先を受ける（詳細設計の「GitHub に書く参照」）。

対象のチケット番号を `#123` だけの形や closing keywords の形で書いたコミット、PR の題、PR の本文は、push と PR の作成・更新の前に止める。PR の題は、本文やコミットが正しくても、それだけで止める。今ある検査は、コミットだけを見る `ndf worker closing-check --base` である。PR は、テンプレートと Skill が `gh pr create`・`gh pr edit` を直接打つ。この設計では、止める場所を次のとおり決める。どれも `redmine` のリポジトリでだけ働き、ほかのリポジトリでは起動の回数を変えない。

| 対象 | 止める場所 | 対象の番号の出所 |
| --- | --- | --- |
| 工程の PR の題 | `ndf progress` が `--pr-title` を受けて差し込みの `title` にするとき（`issue_values`）。`ticket_ref_hits` を当てる | 工程の入力 `issues` |
| 工程の PR の本文 | 検査は要らない。NDF が参照の行と要求仕様書へのリンクだけで作る | — |
| `pr.json` が作る題と本文 | `pr.json` のシェルが、`ref_prefix` が空でないとき、題と本文にするコミットの件名と本文から `redmine#` を除いた文に `#<番号>` が残れば、PR を作らずに `stopped` で止まる（起動を足さない） | 差し込みの `refs` |
| コミット | `ndf worker closing-check --base <参照> --ticket <番号>…`（Skill `pr` が push の前に打つ）。`redmine` で `--ticket` が無ければ引数の誤りで止まる | `--ticket` |
| Skill `pr` が手で作る・直す PR の題と本文 | `gh pr create`・`gh pr edit` の前に、同じ `closing-check` に `--title <題> --body-file <本文>` を足して打つ | `--ticket` |

止めたときの案内（`_closing_detail`）は、`redmine` では `（redmine#番号）` の形へ直すよう勧める。

#### GitHub に載せる内容

**Redmine から読んだ内容は、書き直した事実と参照だけを GitHub に載せる（決定 16）。** 要求仕様書と設計書には作業に必要な事実を書き直して載せ、本文と注記の原文は引用しない。「リクエスト（原文）」の欄はチケットの参照にする。

PR の題と本文も、チケットの題と本文の原文から作らない。これまで工程は、課題の題と本文を差し込みの `title`・`body_file` に写していた。設計と実装のプランは、それで `gh pr create --title {{title}} --body-file {{body_file}}` を打っていた。本文が要求仕様書へのリンクに置き換わるのは、`refs` があってモードが `legacy-refactor` でないときだけだった。この設計では、`redmine` のリポジトリで次のようにする。

- `issue_values` は、チケットの題と本文を `title`・`body_file` に入れない
- `title` は、AI がチケットの題を書き直して渡す工程の引数 `--pr-title` から入れる。`redmine` では必須で、無ければ工程に入らずに止まる。`#<番号>` だけの参照を含めば止まる（「GitHub に書く形」）
- `body_file` は、参照の行（`Refs redmine#<番号>`）だけを書いたファイルにする。要求仕様書を持つモードでは、今のとおり PR を作る直前に要求仕様書へのリンクと参照の行へ置き換わる
- チケットの題と本文が要る worker は、チケットのコピーを読む

設定に `url` を置かないリポジトリ（接続先を `REDMINE_URL` だけに置くリポジトリ）では、GitHub に出すものに Redmine の URL を書かない。cross-review が起票の結果を PR のコメントへ書き戻すときも、`redmine#<番号>` と公開できる停止理由（「起票に失敗した」など）だけを書く。Redmine の `errors` の文と題は書かない（詳しい理由は cross-review の手元の結果に出す）。GitHub へ出す前の追加の質問と照合は設けない。

#### 振り返りの記録

**`redmine` では、振り返りの全文を GitHub の PR のコメント 1 件に置き、対象のチケットにはそのコメントを指す短い注記を書く。** これまで Skill `retrospective` は、振り返りを GitHub の Issue か PR のコメントに投稿していた。対象の Issue の本文の末尾には、`振り返り: https://github.com/<所有者>/<リポジトリ>/issues/<番号>#issuecomment-<識別子>` の行を足していた。スプリントでは、コメントを 1 件だけ投稿し、対象のすべての Issue からその URL を指していた。課題を閉じる判定は、`domains/records/close_release.py` の `_retro_after` である。この判定は、この行（`RETRO_LINE`）が指すコメントの投稿時刻を、最後のリリースの記録の時刻と比べていた。最終工程が `振り返り` の課題は、この比べが真でないと閉じなかった（`NO_RETRO`）。Redmine のチケットの本文には GitHub のコメントへの行を足さないので、この設計では次の 3 つの手順で記録を残し、判定する。

| 手順 | 行う側 | すること |
| --- | --- | --- |
| 全文を置く | 工程 `振り返り` の worker `retrospective`（NDF が起動した AI。API キーを持たない） | 振り返りの全文を、振り返りの PR へ `gh pr comment` で 1 件投稿する。振り返りの PR は文脈の `pr`（スプリントの PR。工程 `Pull Request` が書く）で、作業と工程の空でよい入力として worker に渡す。起点が 1 件のチケットの変更でも PR に置く（チケットは GitHub に無いため）。全文にはチケットの題・本文・注記の原文を書かない。題が要るときは書き直して書く。チケットは `redmine#<番号>` で指し、設定に `url` が無ければ Redmine の URL を書かない（決定 16。PR の題をチケットの題から作らないのと同じ扱い。worker には作業の定義の `summary` で伝える）。投稿したコメントの URL を結果の `outputs` の `retro_url` で返す。Redmine には書かない |
| チケットに指す注記を書く | 工程のコマンド `ndf progress`（前景の会話で打たれ、キーを持つ） | worker の結果の `retro_url` を受け、対象のチケットごとに、`振り返り: <URL>` の 1 行を種類 `retro` の注記で書く（`write.note`。由来の鍵は `retro:<コメントの識別子>`）。`retro_url` が文脈の `pr` の PR のコメントでなければ、書かずに止まる。バックグラウンドで続く工程でキーが無ければ書かずに、URL を手元の進行の状態に残す。次の前景のコマンドが、工程の記録と同じく残った URL から書く |
| 閉じるかを判定する | `close_release._retro_after` | チケットの注記（`journals`。`read.ticket` は `include=journals` で読む）のうち、`decode_block` で種類 `retro` のまとまりと読めるものを探す。その注記の `created_on` を、最後のリリースの記録の時刻と日時として比べ（文字列でなく `datetime` にそろえる）、後ならば真にする。本文の「振り返り:」の行は読まない |

**振り返りの PR（文脈の `pr`）が決まらなければ、worker を起動せずに止める。** `redmine` のリポジトリで文脈に `pr` が無いとき（PR を作る工程を通っていない実行など）は、`ndf progress` が工程 `振り返り` に入る前に止まる。停止理由には、振り返りの PR が決まらないことと、PR を作る工程を通してから振り返りを進めることを出す。worker に PR を推測させると、無関係な PR に全文を投稿し、チケットの注記もそこを指すためである。`github` では今のとおり `pr` を求めない。

**`retro_url` は、`redmine` のリポジトリでだけ必須にする。** 作業の定義（`contracts/worker/kinds.json`）の `outputs` は、管理先によらず結果ファイルに必ず入れるキーである。`ndf answer work` が、このキーを `--require-output` で渡す。`github` では、起点が 1 件なら全文を Issue のコメントに置くので、PR のコメントの URL が無い。

そこで、作業の定義に `optional_outputs` を足す。結果ファイルにあれば形を確かめて渡し、無くても欠けにしないキーである。作業の定義の `retrospective` は、`outputs` を空のまま、`optional_outputs` に `retro_url` を持つ。工程の定義の `outputs` とは別の欄である。`redmine` で `retro_url` が無ければ、`ndf progress` が注記を書かずに工程を止める（詳細設計の「工程の記録と差し込み」）。

値を工程の後ろへ渡すため、作業の定義のほかにも `retro_url` を足す。足す所は、作業の定義を含めて次の 5 か所である。作業の定義のほかの 4 か所のどれかが欠けると、worker の結果が欠けのあるものとして止まるか、工程の終わりで値が捨てられる。

| ファイル | 足す欄 |
| --- | --- |
| 作業の定義（`contracts/worker/kinds.json`）の `retrospective` | `optional_outputs`（`outputs` は空のまま） |
| 結果 JSON の形（`contracts/schemas/result.schema.json`） | `outputs` の形 |
| 文脈の語彙（`contracts/workflow/context.schema.json`） | 語彙 |
| 工程の定義（`contracts/workflow/stages/retrospective.json`） | `outputs` |
| 同じ工程の定義 | `optional_outputs` |

5 か所はどれも値の通り道である。`retro_url` が無いことで止まるのは、`redmine` で `ndf progress` が欠けを見つけたときだけである（上の段落）。

**この設計で全文を 1 か所に置くのは、チケットごとに写すと正本が決まらないためである。** 対象のチケットの数だけ全文の注記を書くと、1 件を Redmine の画面で訂正しても、ほかのチケットには古い事実が残る。全文は PR のコメント 1 件だけに置き、チケットの注記は URL だけを持つ。今の GitHub のスプリントの運用（コメント 1 件を、各 Issue の本文の行から指す）と同じ形である。起点が 1 件の変更では、GitHub では Issue のコメントに全文を置いていたが、`redmine` では PR のコメントに置き、チケットの注記から辿る。全文には、チケットを `redmine#<番号>` の形で書き、設定に `url` を置かないリポジトリでは Redmine の URL を書かない（「GitHub に載せる内容」）。

**この設計では、指す注記の由来の鍵を、全文を置いたコメントの識別子で決める。** 振り返りを打ち直すと worker が新しいコメントを投稿するので、識別子が変わり、新しい注記が書ける。振り返りの後にそのチケットのリリースの記録が新しくなっても、打ち直せば新しい注記がリリースの記録より後にでき、`NO_RETRO` から抜け出せる。由来の鍵を PR の番号だけで作ると、同じ PR の振り返りがいつも同じ識別子になり、反映済みの前の注記の番号が返るだけで新しい注記が書けない（「書き込みの記録の状態」）。同じ実行の中の打ち直し（注記を書く途中で止まった場合など）では、手元に残した同じ URL を使うので、同じ注記を 2 回書かない。

**キーを持つ前景の会話で、工程を通さずに Skill `retrospective` を進めるときは、AI が同じ注記を CLI で書く。** 全文を `gh pr comment` で投稿した後、対象のチケットごとに次を打つ。

```text
ndf tickets note <番号> --kind retro --key <コメントの識別子> --file <「振り返り: <URL>」の 1 行のファイル>
```

由来の鍵は工程の経路と同じ `retro:<コメントの識別子>` になるので、両方の経路で書いても注記は 1 件である。Skill `retrospective` の「辿る経路を作る」は、「振り返りへ辿る経路をチケットに作る」と抽象化した語で書く。本文に「振り返り:」の行を足すか、種類 `retro` の注記を書くかは、参照文書のセクション 8「振り返りの置き場」が持つ。Skill の本文に `redmine` の分岐は書かない（決定 17）。

**AI が手で閉じる条件を確かめる経路でも、`redmine` では種類 `retro` の注記を見る。** Skill `progress-tracking` には、`close-release` が `not_applicable` を返したときと、デプロイを飛ばした実行で、AI が閉じる条件を確かめる手順がある。その条件 3 は、最終工程が `振り返り` のとき、課題の本文の `振り返り: https://github.com/…` の行を求めている。Skill の本文の条件 3 は「最後のリリースの記録より後に、振り返りへ辿る記録がチケットにある」と抽象化した語で書く。確かめ方は参照文書のセクション 8 が持つ。`redmine` では「最後のリリースの記録より後に書いた、種類 `retro` の注記がある」ことを確かめる。手段は、`ndf tickets show <番号>` が返す注記の種類と作成時刻である。


### 作業の全体のブランチを作るコマンド

この設計では、`redmine` のリポジトリで、作業の全体のブランチの名前を NDF が組み立てて確かめるようにする。そのために、今の `ndf worktree create` に引数を足す。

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

**この設計では、PR が工程の PR かを判定するときに、`branch_prefix` を設定の履歴とも照らすようにする。** 今の `domains/release/process_pulls.py` は、PR の head を今の設定で見分ける。工程の PR と決まらなければ、PR を開いてからマージ先が指した各コミットの `.ndf/project.json` でも見分け直す（`judge`）。この設計では、各版の設定から、`branch_strategy` に加えて `issues.primary` と `issues.redmine.branch_prefix` も読む。どれかの版で `redmine` かつ head が `<branch_prefix><数字>-` で始まれば、工程の PR とする。ある版の設定を読めないときは、今のとおり「決められない」（`UNDECIDED`）にする。リリース処理は今も版ごとの設定を読んでいるので、読む項目を足すだけである。

**この設計では、承認の検査・マージ済みの判定・後片付けを、判定する時点の設定の接頭辞で行う。** 管理先の部品の 1 つの関数（「構成要素」のブランチの判定）が答える。`sprint/` で始まる名前と、`redmine` では判定する時点の `<branch_prefix><数字>-` で始まる名前を、作業の全体のブランチとする。接頭辞の変更の履歴は読まない。参照文書（`references/issue-trackers.md`）のセクション 10「作業の全体のブランチ」に、作業の全体のブランチが残っている間は `branch_prefix` を変えないと書く。これまでは、ブランチの判定を使う各モジュールが、名前が `sprint/` で始まるかをそれぞれ比べていた。この設計でそれを 1 つの関数にまとめるのは、作業の全体のブランチの名前が `sprint/` 以外で始まっても、承認の検査から漏れないようにするためである。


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
| 本文の更新（進捗記録・確認の表・クリーンアップの記録・棚卸しの訂正） | チケットの本文・`updated_on`・履歴（`include=journals`。番号ごとの手元のロックの中） | `PUT /issues/<番号>.json` の `description` だけ | 本文が送った値と同じ。読んだときの最後の履歴より後に、NDF の今回の更新でない本文の変更の履歴が無い（あれば上書きを結果に出す。下の「人の編集との重なり」） |
| 注記 | 無し。「結果の分からない送信」のときは注記の並び | `PUT /issues/<番号>.json` の `notes` だけ | 注記の並びに、同じ `ndf-id` の注記がある |
| 状態の変更（完了・やらない・開き直し） | 今の状態と `is_closed`・`closed_on`・履歴 | `status_id` と、理由の注記があれば `notes`。理由の注記は、同じ `ndf-id` の注記が既にあれば送らない | 状態の ID と理由の注記を別々に確かめる。状態が送った ID と同じで（Redmine は許されない状態を黙って無視するので、204 でも確かめる）、`is_closed` が完了とやらないの後は真、開き直しの後は偽。理由の注記は、同じ `ndf-id` の注記がある |
| 起票 | 無し（重複の判断は前に AI が行う。決定 12） | `POST /issues.json` の設定のプロジェクト・題・本文・親チケット・`--field` の項目 | 返った番号のチケットで、送ったすべての項目（`--field` の項目を含む）が送った値と同じ。応答で読めない項目（権限で見えないカスタムフィールドなど）は、確かめられない項目として結果に出し、反映済みにしない |
| 属性の変更（対象バージョン・親チケット） | 今の値 | 変える項目だけ | 変えた項目が送った値と同じ |

**起票と検索は、設定のプロジェクトで行う。** 起票は、送る `project_id` を設定の `project` にし、`--field` や内容のファイルでは変えさせない。検索は、設定のプロジェクトの中だけを探す。手段は `/projects/<識別子>/search.json` と `project_id` の絞り込みである。検索に当たるのは、`ndf tickets search`・起票の前の重複の検索・結果の分からない起票の探索である。本文の更新・注記・状態の変更・属性の変更は、GitHub の Issue と同じく、工程が指したチケットへそのまま送る。チケットのプロジェクトを照らす読み取りはしない。

**状態の ID は、最初の状態の変更の前に設定と照らす。** `GET /issue_statuses.json` を 1 プロセスに 1 回読む。`statuses.done` と `rejected` が `is_closed` の真の状態で、`reopen` が偽の状態であることを確かめる。違う・無い ID があれば、状態を送らずに設定の誤りとして項目名を示して止まる。

状態の変更の前提は、GitHub の今の扱いにそろえる。完了とやらないは、開いているチケットにだけ送る。既に閉じていれば状態を送らず、閉じていたことを結果に出す。開き直しは、閉じているチケットにだけ送る。打ち直しで、状態が既に送る先の ID になっていて、理由の注記だけが無いときは、理由の注記だけを送る（前の送信で状態だけが反映された場合）。

### 人の編集との重なり

**本文の更新は、今の GitHub の本文の更新と同じく、読んでから書くまでの間の画面での編集を防げない。** Redmine の取得の応答は `lock_version` を返さないので（STD3）、「読んだ後に変わっていなければ書く」という更新を API だけでは作れない。NDF の工程どうしの重なりは、番号ごとの手元のロック（今の `BodyLocks`）で防ぐ。

その間に人が編集した場合は、上書きを見つけて結果に出す。比べる境目は時刻でなく履歴の番号にする。`updated_on` は秒の単位で、同じ秒の編集を分けられないためである。書く前の読み取り（`include=journals`）で、読んだ本文と、そのときの最後の履歴の番号（境目）を持つ。書いた後の読み直しも `include=journals` で 1 回だけ読み、次を確かめる。

- 本文が、送った値と同じか（反映の確かめ）
- 境目より後の履歴のうち、本文（`details` の `attr` の `description`）を変えたものを並べる。その中で、変えた後の値（`new_value`）が送った本文と同じ最後の 1 件を、NDF の今回の更新とする。NDF の今回の更新でない本文の変更が 1 件でもあれば、上書きがある。利用者が同じアカウントでも、同じ秒でも、この比べ方は変わらない
- NDF の今回の更新が見つからないのに本文が送った値と同じときは、上書きの有無を決められないので、結果に「確かめられない」と出す

上書きがあれば、上書きしたことと、その履歴の番号・利用者・時刻を工程の結果に出し、Redmine の履歴から戻すよう案内する。結果は `RedmineBodies.write` から今の本文の更新（`rewrite`）の結果を通って、工程のコマンドの結果まで運ぶ（詳細設計の「本文の保存先」）。NDF は自動で戻さない。戻す書き込みが、さらに別の編集と重なりうるためである。この扱いでよいかは「人へ残す判断」で利用者に問う。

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

見つかれば反映済みにして結果の番号を返す。見つからないとき、探索を上限まで読んでも終えられないとき、読み取りが失敗したとき、今のキーの利用者が記録の行の利用者と違うときは、送り直さずに止まる。理由には、探した範囲と、Redmine で確かめた後に `--resend` を付けて打ち直すことを出す。Redmine 側の処理が応答の後も続いていた可能性と、今のキーの利用者に見えないだけの可能性を消せないためである。Redmine の一覧は、今のキーの利用者が見えないチケットを、エラーにせず結果から除く。根拠は [一覧の権限の絞り込み](https://github.com/redmine/redmine/blob/master/app/models/issue_query.rb) である。

同じ識別子の書き込みを 2 つのプロセスが同時に始めないように、識別子ごとのロック（`writes-<識別子>.lock`。`filelock`）を、記録の行を読んでから結果の行を足すまで持つ。取れなければ、ほかの処理が書いていると出して止まる。

### キーの有無と読み書き

API キーを使うのは、利用者が `REDMINE_API_KEY` を入れて始めた会話で打つ `ndf` のコマンドだけである。この設計では、`ndf` が起動の直後にキーを環境から取り出すようにするので、`ndf` が起動する子には渡らない。プロセスごとの起動元・見分け方・読み書きは次のとおりである。

次の表の呼び名は NDF の並列開発の仕組みのものである。並列開発計画は、1 つのスプリントの作業を複数の会話へ分けて同時に進める計画である。レーンは、その計画で 1 つの作業を受け持つ会話である。リレーハブは、利用者の端末でレーンの会話を起動する `ndf relay` のプロセスである。外のオーガナイザーは、別のマシンからレーンを動かすものを指す。

| プロセス | 起動元と見分け方 | キー | 読み取り | 書き込み |
| --- | --- | --- | --- | --- |
| 前景のコマンド | 利用者がキーを入れて起動した会話で、AI がシェルツールで打つか、利用者が端末で打つ `ndf`。会話の中のサブエージェントが打つ `ndf` も含む。下の 4 つの環境変数と `NDF_RELAY_DIR` のどれも無い | 持つ（起動の直後に取り出してメモリに持つ） | Redmine を読み、子を起動する前にコピーを置く | 直接書いて読み直す |
| 前景のコマンドが起動する子（git・gh・テスト・バックグラウンドで続く工程） | `ndf` の子。環境は `domains/relay/session_env.py` が作る | 持たない | コピーを読む | 書かない。工程の記録は手元の進行の状態から作るので、次の前景のコマンドが書く |
| NDF が起動した AI（worker・判定・相手役・修正担当・委譲の `claude -p`、Codex などの外部の AI） | `ndf` の子。`NDF_AI_CHILD` がある | 持たない | コピーを読む | 書き先・題・本文の案を結果で呼び出し元へ返す。呼び出し元の前景の会話の AI が、範囲外の起票の手順（`out-of-scope` の Skill。検索して、重複があれば由来の注記、無ければ起票）で書く。案をそのまま起票しない。振り返りだけは、worker が全文を PR のコメントに投稿して URL を返し、工程のコマンドがチケットへ指す注記を書く（「振り返りの記録」） |
| `ndf relay run` が起動した会話（最初の会話を含む） | `ndf relay run`（利用者の端末で Claude Code を動かし、文脈が一杯になる前に会話を起動し直すラッパー）の子。`NDF_RELAY_DIR` がある。`ndf self install` が置くシェル関数（`domains/entry/place.py` の `FUNCTION_LINES`）は `claude` の起動を `ndf relay run -- "$@"` にするので、ラッパーを入れた利用者がシェルで `claude` と打って始めた会話もここに入る | 持たない | 止まる | 止まる |
| 並列開発計画のレーン（`ndf relay spawn` が起動する会話と、外のオーガナイザーのレーン） | `NDF_RELAY_PLAN` か `NDF_ORGANIZER_DIR` がある | 持たない | 止まる | 止まる |
| 人のいない実行（Factory の実行ジョブ） | `NDF_FACTORY_RUN` がある | 持たない | 止まる | 止まる |
| CD の workflow（GitHub Actions で打つ `ndf release-steps`） | 利用者のリポジトリの workflow。会話を持たない | 持たない（この設計では secrets から渡さない） | チケットを読まない。リリース記録は、チケットの本文を読まずに作る | チケットへは書かない。GitHub の PR へのリリース記録は今のとおり書く |

見分けに使う 4 つの環境変数は、`NDF_AI_CHILD`・`NDF_FACTORY_RUN`・`NDF_RELAY_PLAN`・`NDF_ORGANIZER_DIR` である。今の `adapters/launch_records.py` の `unattended` が使うものと同じである。

**上の表のうち、`ndf relay run` が起動した会話・並列開発計画のレーン・人のいない実行の 3 つでは、`redmine` のリポジトリの工程を通せない。** 止まるときは、キーを持たないこと・キーを渡さない理由（受け入れ条件 22）・キーを入れて起動した会話で工程を進めることを停止理由に出す。この設計では、`domains/relay/hub.py` の `spawn_env` が `REDMINE_API_KEY` を空文字で明示的に入れるようにする。tmux の `new-session` は、渡した名前だけを上書きする。渡さないと、利用者がキーを入れたシェルで立てた tmux サーバーのグローバル環境のキーが、spawn した会話に残るためである。

**`ndf relay run` が起動した会話は、最初の会話からキーを持たない。** `ndf relay run` は `ndf` のプロセスなので、起動の直後にキーを環境から取り出し、起動する Claude Code へ渡さない。最初の会話へだけキーを引き継ぐこともしない。`ndf` が起動する Claude Code の環境へキーを渡すことになり、受け入れ条件 22（NDF が起動する子のプロセスの環境変数にキーを渡さない）に反するためである。そのため、`redmine` のリポジトリで工程を進める会話は、ラッパーを通さずに起動する。ラッパーのシェル関数は `command claude` で飛ばせるので、利用者はキーを入れたシェルで `command claude` と打つ。`NDF_RELAY_DIR` のある会話で、Redmine への接続が要る `ndf` が止まることがある。そのときの停止理由には、`ndf relay run` が起動した会話にはキーを渡さないことと、キーを入れたシェルで `command claude` から起動し直すことを出す。キーを入れて同じラッパーで起動し直しても直らないためである。

これらのプロセスへキーを渡すかは、受け入れ条件 22 の例外になる。この設計では実装を予定せず、「人へ残す判断」で利用者に問う。

前景の会話の中のサブエージェントは、会話の環境を受け継ぐのでキーを持つ。そのため、1 つの会話の中で並列に作業を進める使い方は、`redmine` のリポジトリでもそのまま使える。

**CD の workflow は、`redmine` のリポジトリでもリリース記録を書けるようにする。対応の記録は、後からキーを持つ会話のコマンドが自動で足す。** 対応の記録は、記録の PR のリリース記録に入り、本番へ入れたコミットの要求仕様書と、課題ごとの確認の表のコピーを指す（「GitHub に書く形」の表の「読む所」の行）。 これまでの手順は `plugins/ndf/skills/release/references/release-steps.md` にある。本番ブランチへのマージの後に、workflow が `ndf release-steps record` を打つ。`record` は、記録の PR へ書くリリース記録に対応の記録（`acceptance_record.build_map`）を入れる。対応の記録を作るには、PR の本文の「確認の表」の行が指す課題の本文を読む。`redmine` ではその本文がチケットにあり、workflow はキーもチケットのコピーも持たない。`record.write` はどの PR へ書く前にもすべての単位の対応の記録を作るので、1 件読めないだけでリリース記録が 1 つも書かれない。そこで、この設計では次のようにする。

- `redmine` のリポジトリで、キーを持たないプロセス（CD の workflow）がリリース記録を書くと、対応の記録を作らずにリリース記録だけを書く。バージョン番号を持つリポジトリの `record`、持たないリポジトリの `record --version`、`--approval` を受けたマージの 3 つとも同じである。結果には、対応の記録を後回しにした単位ごとに、足すときのコマンドを項目として残す
- 対応の記録は、次にそれを読むキーを持つコマンドが、同じプロセスで足してから続きへ進む。読むコマンドは次の 3 つである。1 つ目は、値と単位を選ぶ `ndf release-steps records`（`--version`・`--bodies` など）である。2 つ目はリリース後テスト（`ndf loop acceptance show --release`）、3 つ目は課題を閉じる処理（`ndf records close-release`）である。足すのに要る引数はリリース記録と本番ブランチから機械的に決まるので、利用者や AI に `record-acceptance` を打たせない。会話の側は、対応の記録が無いことに気づく必要が無い
- キーが無いか、本番へ入れたコミットを決められないときだけ、何も書かずに止まり、結果の `next` に足すときのコマンドを載せる。課題を閉じる処理は、これまで対応の記録が無いと `close-check --records` と `gh issue close` で閉じる手順を案内していた。この設計では、`redmine` ではこの案内を出さない。`gh issue close` へ進むと、チケットと同じ番号の無関係な GitHub の Issue を閉じるためである
- CD の workflow へ `REDMINE_URL`・`REDMINE_API_KEY` を secrets から渡すことは、この設計では選ばない。キーを GitHub に預けることになり、秘密に触れる判断（NDF の共通原則の C1）だからである。利用者が secrets でキーを渡した workflow では、キーを持つプロセスとして `record` が今のとおり対応の記録まで作る。渡すかどうかは「人へ残す判断」で利用者に問う

### キーで防げる範囲

この設計が構造で防ぐのは、次の 3 つである。

- NDF が起動する子の環境へ、キーが渡ること
- 転送で、キーが `REDMINE_URL` と別のホストへ送られること
- リポジトリのファイルだけで、キーの送り先か通り道（プロキシと TLS の CA）が変わること。ファイルの 1 つは、`.ndf/project.json` の `url` である。残りは、プロジェクトの Claude Code の設定の `env` と、プロジェクトの Codex の設定の `shell_environment_policy.set` である

同じ利用者の権限で動くプロセスが、意図してキーを読み出す操作は防がない。キーを入れた会話の AI のシェルツールとサブエージェントは、環境変数からキーを読める。キーを持たないプロセスも、利用者と同じ権限で動くので、次の場所からキーを読める。

- キーを持つ会話の Claude Code や親の `ndf` の環境（`/proc/<pid>/environ`。`ndf` が起動の後に環境から取り出しても、この内容は残る）
- tmux サーバーのグローバル環境（`tmux show-environment -g`）

| AI が取りうる手段 | 防ぐか | 理由 |
| --- | --- | --- |
| NDF が起動した AI が、NDF のコマンドで Redmine へ接続する | 防ぐ | キーを持たないので、`ndf` が接続を断る |
| 転送（3xx）でキーを別のホストへ送らせる | 防ぐ | 転送を追わない |
| リポジトリの `.ndf/project.json` の `url` だけを書き換える（別の clone・書き換えられた作業ツリー） | 防ぐ | キーの送り先は `REDMINE_URL` で決まり、設定の `url` と違えば送らずに止まる（決定 5） |
| リポジトリの `.claude/settings.json` と `.claude/settings.local.json` の `env` で、接続を変える変数（`REDMINE_URL`・プロキシ・TLS の CA の変数）を定義する（サブディレクトリ・別の作業ツリーに置くもの、シンボリックリンクにしたものを含む） | 防ぐ | `client_of` が、検査の範囲（「設定」）のすべてのこれらのファイルを読み、定義があれば接続せずに止まる（決定 5）。メインディレクトリの外の作業ツリーも範囲に入る。サブモジュールの中で打つときは、外側のリポジトリのうち作業ディレクトリから上の各ディレクトリの設定だけを読む |
| リポジトリの `.codex/config.toml` の `[shell_environment_policy]` の `set` で、接続を変える変数を定義する | 防ぐ | `client_of` が、同じ範囲のすべての `.codex/config.toml` を読み、定義があれば接続せずに止まる（決定 5・「設定」） |
| 検査の範囲の外（別のリポジトリ、このリポジトリと関係の無いディレクトリ）で会話を始め、その会話の設定が接続を変える変数を定義したまま、このリポジトリへ `cd` して `ndf` を打つ | 防がない | `ndf` のプロセスからは会話を始めたディレクトリが分からず、範囲の外は読まない（「設定」） |
| サブモジュールや入れ子のリポジトリの外側のリポジトリで、作業ディレクトリの上に無いサブディレクトリか別の作業ツリーで会話を始め、サブモジュールへ `cd` して `ndf` を打つ | 防がない | 外側のリポジトリはたどらない。ホームディレクトリ全体を Git で管理している利用者もいるので、上のディレクトリの `.git` を見つけるたびにそのリポジトリ全体をたどると、検査の時間に上限が無くなる（「設定」） |
| 依存と生成物のディレクトリ（`node_modules` など）の中に `.claude/settings.json` を置き、利用者がそこで会話を始める | 防がない | 検査の時間を抑えるため、これらのディレクトリはたどらない（「設定」）。利用者がそこで会話を始めることは想定しない |
| 信頼した作業ツリーの hook など、利用者の権限でコマンドを動かす仕組みがキーを読み出す | 防がない | 利用者と同じ権限で動くので、環境変数からキーを読める（下の行と同じ） |
| 会話の AI が `REDMINE_URL` を書き換え、その場で `ndf` のコマンドを打つ | 防がない | 利用者の側の値どおりに送る。キーを入れた会話の AI は、もともと環境変数からキーを読める（下の行） |
| キーを読み出して、`curl` などで Redmine へ直接書く・キーを出力に出す | 防がない | キーを入れた会話の AI は環境変数から、キーを持たないプロセスは上の場所から、キーを読める |

防ぐには、AI を動かすプロセスを別の利用者やコンテナに分けるか、会話の AI がキーを読めない置き方にする必要がある。後者は要求仕様書の「API キーは環境変数からだけ読む」（受け入れ条件 22）と両立しない。この危険をどう扱うかは「人へ残す判断」に置く。

## 非機能の実現方式

| 大項目 | 実現の仕方 |
| --- | --- |
| セキュリティ | キーはヘッダー（`X-Redmine-API-Key`）で渡し、転送を追わない。利用者が環境変数 `REDMINE_URL` に入れた接続先にだけ送り、設定の `url` と違えば送らない。起動の直後に環境変数から取り出すので、git・gh・AI などの子に渡らない |
| 運用・保守性 | 起票と注記は書き込みの記録が、対象・操作・結果を持つ。本文の更新と状態の変更は、Redmine の履歴に NDF のキーの利用者の変更として残る。キーは書かない |
| 可用性 | 1 回の読み書きに時間の上限（`contracts/limits/`）を掛ける。書けなかった起票と注記は下書きに残る。工程の記録は手元の進行の状態から作るので、次のコマンドが書き直す |

## 決定の記録

決定 1〜17 は [design-decisions.md](design-decisions.md) にある。決定 7 は欠番である。

利用者は、Redmine への書き込みに GitHub の Issue の運用を超える制約を掛けないよう求めている（2026-12-08 の設計承認ゲート。原文は決定の記録の冒頭にある）。そのため、この設計は書き込みごとの承認を求めず、接続先を承認の証跡と照らす仕組みと、GitHub へ出す前の公開の承認も持たない。

手順は課題管理ツールを抽象化した語で書き、ツールごとの事情は 1 つの参照文書にまとめる。手順書ごとに `github` と `redmine` の分岐を書き足さない（決定 17。2026-12-09 の利用者の求め）。

承認する人が先に確かめるのは、次の 6 つである。

- 書き込みごとの承認を求めず、各操作が直接書くこと（決定 3・4）
- 共通原則の C8 の改め方（決定 6）
- 工程の記録をチケットの本文に書くこと（決定 9）
- API キーを渡す範囲（決定 8）
- GitHub に載せる内容（決定 16）
- 手順を課題管理ツールを抽象化した語で書き、ツールごとの事情を 1 つの参照文書にまとめること（決定 17）

## 影響と危険

- **働く範囲**: NDF を使うリポジトリのうち、`issues.primary` が `redmine` のもの。ほかのリポジトリに及ぶ変更は次の 3 つである
  - 共通原則の C8 の行の改訂
  - ブランチの判定を 1 か所へ寄せる内部の変更
  - 手順書を課題管理ツールを抽象化した語へ書き換えて、参照文書を指させる変更（決定 17）。`github` のリポジトリの手順書の文面も変えるが、手順が行う操作は変えない
- **プロジェクトごとに違うもの**: 接続先・プロジェクト・状態の ID・ブランチの接頭辞は設定で、API キーは環境変数で、必須の項目の値は書き込みごとの引数で受ける
- **当たるモード**: 工程を通すすべてのモード

| 壊れうる箇所 | 扱い |
| --- | --- |
| 番号を GitHub の Issue として読む呼び出しが残り、同じ番号の無関係な Issue か PR を書き換える | `redmine` の工程を通すテストで、GitHub の Issue の API への呼び出しが 0 件かを確かめる |
| 本文の更新で人の編集を上書きする | NDF のセクションだけを差し替える。画面での同時の編集は防げないので、読み直しで見つけて結果に出す（「人の編集との重なり」） |
| 共通原則の C8 の改訂で、設定していない課題管理への書き込みまで承認なしになる。または、`markdown` などのリポジトリで GitHub Issues への通常の書き込みが承認の対象になる | 改訂の文は、GitHub Issues と、`issues.primary` で設定した課題管理だけを「外部の課題管理」から外す（決定 6）。設計とリリースの承認ゲートで人が文を確かめる |
| 起動の直後の取り出しで、伏せ字の対象からキーが落ちる | 保持した値を伏せ字の対象に足し、テストで目立つ値を検索する |
| Redmine が本文と注記の改行を CRLF に変えて保存し、読み直しと目印の特定が外れる | 比べる前と目印を探す前に、改行を LF にそろえる（決定 10） |
| [Pull Request #5421](https://github.com/devbasex/ai-plugins/pull/5421) の設計（Redmine へ書き込まない前提）が、この設計書と同じパスに設計書を置いている | この設計は #5421 を前提にしない。両方をマージすると衝突するので、#5421 はマージしない |

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | Redmine で管理するなら `issues.primary: redmine` | 工程の記録と起票が Redmine になる。GitHub で管理するなら変わらない | `redmine` では、並列開発計画のレーン・`ndf relay run` が起動した会話（最初の会話を含む）・Factory で工程を通せない。ラッパーを入れた利用者は `command claude` で起動した会話で工程を進める（決定 8） |
| モバイルアプリ | 同上 | 同上 | 同上 |
| 業務文書だけ | 同上 | `documentation` モードの記録もチケットになる | 同上 |

### このリポジトリだけの事情

- 無し（このリポジトリの `issues.primary` は GitHub のままで、設定を足さない）

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| Issue の管理先 | Issue かチケットを読み書きする先。`.ndf/project.json` の `issues.primary` が決める | 追加 |
| 本文の NDF のセクション | チケットの本文のうち、NDF が進捗記録と確認の表を書く部分。GitHub の Issue では本文の `## 進行` などのセクション、Redmine では本文の中に目印で囲んで置く `<pre>` のまとまり（初めて書くときは末尾に足す） | 追加 |
| 書き込みの記録 | 起票と注記ごとに、送ったかと結果を手元に残す記録。応答を受け取れなかった書き込みを打ち直すときに使う | 追加 |
| チケットのコピー | 前景のコマンドが Redmine から読んで手元に置いた題・本文・状態。キーを持たないプロセスが読む | 追加 |
| 前景のコマンド | 利用者がキーを入れて起動した会話で AI がシェルツールで打つか、利用者が端末で打つ `ndf` のコマンド。会話の中のサブエージェントが打つものも含む。`ndf relay run` が起動した会話（最初の会話と、ラッパーのシェル関数を通して `claude` と打って始めた会話を含む）、NDF が起動した AI、レーン、人のいない実行で打つものは含まない | 追加 |
| チケット | 課題管理ツールの 1 件。GitHub Issues では Issue、Redmine ではチケットを指す。手順の本文はツールによらずこの語で書く | 追加 |
| 課題管理ツールごとの事情 | GitHub Issues と Redmine で違う、チケットを指す書き方・コマンド・状態・本文と注記の使い分け・GitHub だけの概念の対応先などを、セクションごとに並べて持つ参照文書（`skills/development-workflow/references/issue-trackers.md`）。手順はこの文書のセクションを指す | 追加 |
| 作業の全体のブランチ | 1 回のスプリントの作業を集め、承認ゲートを通ってベースブランチへ入るブランチ。今は `sprint/<名前>` で、課題ごとのブランチ（`feat/issue-<番号>-<名前>`）はここから切る。この設計で、`redmine` のリポジトリでは `<branch_prefix><番号>-<要約>` も含める | 追加 |

## テスト設計

Redmine の応答は差し替える。

### 受け入れ条件 1〜13

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| AC1 | チケットを指して始めると、題と本文が要求の工程の入力になる。生の制御文字を含む応答も読める | 制御文字を許さない JSON の読み取りに戻す |
| AC2・I5 | 要求から完了・クローズ・棚卸しまで通して、GitHub の Issue の作成・読み取り・書き換えが 0 件 | どれか 1 つの呼び出しを GitHub の実装に固定する |
| AC3 | 設定の欠け・キーの欠け・401・403・404・422・無応答が、それぞれ原因の分かる停止理由になる | 状態を 1 つの文にまとめる |
| AC4・I6 | 工程に入るたびに本文の NDF のセクションの `## 進行` が変わり、人が書いた部分と注記は変わらない。中身に `</pre>`・目印と同じ行を含んでも元の中身に戻る。人が目印を書き写した文を NDF のセクションと取り違えない。人がまとまりの後ろに追記した本文でも、追記を残したまま同じまとまりを差し替え、2 つ目のまとまりを足さない。読んだときの最後の履歴より後に NDF の今回の更新でない本文の変更があると、同じ秒・同じアカウントでも上書きが工程の結果に出る。改行が CRLF で返る本文でも目印を特定できる | 人が書いた部分を送り直す前に書き換える。目印を固定の文字列にする。まとまりを末尾だけで探す。履歴の確かめを外す。境目を `updated_on` にする。上書きを `rewrite` の結果で捨てる。改行をそろえずに比べる |
| AC5 | 受け入れ条件の確認・クリーンアップは本文の NDF のセクションに、振り返り・起票の由来は注記に残る | 記録 1 種類を GitHub のままにする |
| AC6 | 閉じてよい判定で完了の状態になり、閉じない判定では状態が変わらない。人が先に閉じたチケットには送らない | 判定を見ずに状態を送る |
| AC7 | 重複が無ければ 1 件起票し、あれば起票せず由来の注記になる。検索を読み切れなければ重複なしとしない | 検索を閉じたチケット抜きにする |
| AC8 | 残した指摘が起票され、2 回目の実行で増えない。失敗の理由が PR の記録に残る | 指摘の識別子の検索を外す。書き戻しを外す |
| AC9 | まとめ用のチケットの 1 行目に元の一覧があり、まとめ用を閉じた後にだけ元を閉じる | 順序を入れ替える |
| AC10 | 1 回の応答の上限を超える件数の開いたチケットを全件読み、本文の訂正は本文に反映され、行わなかった操作と理由が報告に出る | 1 ページだけ読む。対応先の無い操作を黙って捨てる |
| AC11・I3 | 204 で状態が変わらない応答と、完了の後に `is_closed` が偽の応答を失敗にする。`reopen` に閉じた状態の ID を設定すると送らずに止まる。起票で `--field` の項目が読めなければ反映済みにしない。CRLF で返る本文は、反映されていれば一致にする | 読み直しを外す。`is_closed` を見ない。送った項目の一部だけを比べる。改行をそろえずに比べる |
| AC12・I4 | 応答を失った起票と注記を打ち直しても 1 件のまま。初回の送信では探索の GET が 0 回。見つからなければ送り直さずに止まり、`--resend` で送る。起票の探索は状態を問わず作成者と作成日で絞り、5 ページで終えられなければ止まる。キーの利用者が変わった後は、一覧が 0 件でも送り直さない。番号を受け取った後の読み直しの不一致では、打ち直しても `--resend` でも POST しない。状態だけが反映された後の打ち直しで、理由の注記は 1 件のまま | 送る前の識別子の検索を外す。識別子を呼び出しごとの乱数にする。初回でも探す。0 件を「無い」とする。読み直しの不一致を「失敗」にする。理由の注記に識別子を付けない |
| AC13 | 422 で値を作らず下書きが残り、`--draft` と `--field` で値を足すと起票と状態の変更ができる。表に無い項目と操作が決める項目（`project_id`・`status_id`）を、`--field`・内容のファイル・下書きのどれで渡しても断る。注記の下書きを `create --draft` で使うと止まる | 既定値を入れる。下書きを消す。許可の表を `cli.py` の `--field` だけに当てる |

### 受け入れ条件 14〜26

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| AC14 | `redmine` の工程を通す間に、`AskUserQuestion` の質問が出ず、書き込みが止まらない。Redmine へ接続する前に GitHub の API を呼ばない | 書き込みの前に質問を返す。接続の前に GitHub の設定や承認の証跡を読む |
| AC15 | 共通原則の C8 の行の「外部の課題管理」が、GitHub Issues と、`issues.primary` で設定した課題管理を除く文になっている（文書の確かめ。`.md` の文言を固定するテストは書かない） | — |
| AC16・I1 | `NDF_AI_CHILD`・`NDF_RELAY_PLAN`・`NDF_FACTORY_RUN` のある環境と、`ndf relay run` が起動した会話（最初の会話を含む）の `ndf` は、Redmine への接続が 0 件で、キーが無いことを理由に止まる。利用者のシェルにキーがあっても、`ndf relay run` が起動する最初の会話の環境にキーが無い。`NDF_RELAY_DIR` のある環境の停止理由が `command claude` からの起動を案内する。NDF が起動した AI が返した書き込みの案は、前景の会話の AI へ返り、検索の後に注記か起票になる | キーの無いプロセスでコピーの代わりに接続する。最初の会話にだけキーを引き継ぐ。書き込みの案を捨てる。案を検索なしで起票する |
| AC17 | Redmine が無応答のとき、工程の記録は手元の進行の状態に残り、次のコマンドで本文に書き直される。起票と注記は、接続の失敗・401・403・404・422・5xx・無応答・結果不明・読み直しの不一致のどれで止まっても下書きに残る。後片付けの後も、送れていない下書きは残る | 書けなかった記録を捨てる。下書きを 422 のときだけ残す。後片付けで送れていない下書きを消す |
| AC18 | 承認ゲートの定義が 2 つのまま | 承認ゲートを足す |
| AC19 | 作業の全体のブランチが、設定の `branch_prefix` を使った `<branch_prefix><番号>-<要約>` になる（`ndf worktree create --ticket --summary`。`fast` の実装の PR のブランチも同じ）。新しく切る、要約の形が違う名前と、`redmine` での `sprint/` の名前は止まる。既にあるブランチの作業場所は作れる。`branch_prefix` に `feat/` など NDF の接頭辞を設定すると、設定の検査で止まる | `sprint/` を作る。接頭辞を `feature/` に固定する。要約の形を確かめない |
| AC20 | そのブランチが承認の検査・マージ済みの判定・後片付けで `sprint/` と同じ扱いになる。PR を開いた後に `branch_prefix` を変えても、リリース処理は旧接頭辞の PR を工程の PR と判定する。接頭辞を読めない版がある PR は工程の外と確定しない | どれか 1 か所を接頭辞の直接の比較に戻す。リリース処理を今の設定の接頭辞だけで見分ける |
| AC21 | 対象の番号を `#<番号>` や closing keywords で書いたコミット・PR の題・PR の本文が止まる。本文とコミットが正しく、題だけに `#<番号>` がある PR の作成と更新も止まる（`--pr-title`・`closing-check --title`）。`pr.json` は件名に `#<番号>` を持つコミットから PR を作らない。`redmine` で `closing-check` に `--ticket` が無ければ止まる | 参照の形を `#<番号>` にする。題の検査を外す。`closing_commits` に対象の番号を渡さない |
| AC22・I1・I2（プロジェクトの設定） | 検査の範囲（「設定」）のどれかの `.claude/settings.json` と `.claude/settings.local.json` の `env` に、接続を変える変数（`REDMINE_URL`・`HTTPS_PROXY`・`HTTP_PROXY`・`ALL_PROXY`・`SSL_CERT_FILE`・`SSL_CERT_DIR`。小文字の名前を含む）があると、値によらずリクエストが 0 件のまま止まる。今の作業ディレクトリの上に無いサブディレクトリ（会話を始めうる別のディレクトリ）と、`.worktrees/` の下の別の作業ツリーだけに置いたファイルでも止まる。`CLAUDE_PROJECT_DIR` が無い環境でも同じく止まる。`~/.claude/settings.json` の `env` にあるときは止まらない。同じ範囲の `.codex/config.toml` の `shell_environment_policy.set` に接続を変える変数があっても、同じくリクエストが 0 件のまま止まり、`~/.codex/config.toml` にあるときは止まらない | 検査を外す。メインディレクトリだけを読む。今の作業ディレクトリの上のディレクトリだけを読む。`CLAUDE_PROJECT_DIR` に頼る。`REDMINE_URL` だけを見て、プロキシと CA の変数を見ない。Codex の設定を読まない |
| AC22・I1・I2 | 目立つ値のキーが、出力・書いたファイル・送る本文・子の環境と引数に現れない。`ndf relay spawn` の環境は `REDMINE_API_KEY` を空文字で持ち、`ndf relay run` は最初の会話にも起動し直す会話にもキーを渡さない。NDF が起動した AI とレーンの `ndf` は Redmine へ接続せずに止まる。設定の接続先と違うホストへの転送を追わない。キーは `REDMINE_URL` へだけ送り、`REDMINE_URL` が無いか、設定の `url` と違えば、リクエストを 0 件のまま止まる | 取り出しを外す。伏せ字の対象に足さない。spawn の環境でキーを上書きしない。キーの無いプロセスで接続する。転送を追う。設定の `url` を送り先にする |
| AC23・AC24・I7 | 今あるテストがすべて通り、`markdown` の値でも今と同じ呼び出しになる | `redmine` 以外を管理先の分岐で変える |
| AC25 | テストが実際のサーバーへ接続しない | 差し替えを外すと接続の拒否で落ちる |
| AC26 | 手順の本文に `github` と `redmine` の分岐が無く、ツールごとの事情は参照文書 1 か所にある（文書の確かめ。`grep -rniE 'redmine\|ndf tickets' --include='*.md' plugins/ndf/skills plugins/ndf/agents` の当たりが参照文書だけで、`contracts/worker/kinds.json` の `summary` に `redmine` が無い。`.md` の文言を固定するテストは書かない） | — |
| GitHub に載せる内容 | cross-review の起票の結果を書き戻す PR のコメントに、Redmine の `errors` の文と題が出ない。設定に `url` を置かないリポジトリでは、PR の本文・コメント・要求仕様書の参照の行に Redmine の URL が出ない。工程が作る PR の題と本文に、チケットの題と本文の原文が出ない（`legacy-refactor` と、`refs` の無いプランを含む）。`--pr-title` が無ければ工程に入らない | 書き戻しに URL か `errors` の文を入れる。`issue_values` がチケットの題と本文を `title`・`body_file` に写す |
| `Refs` の行 | `redmine` のリポジトリで、`pr.json` と `requirements_refs` が `Refs redmine#<番号>` を書き、`pr.json` の既存の PR の確かめと `referenced_issues` がその行から番号を読む。`github` のリポジトリでは今のとおり `Refs #<番号>` | 書く所か読む所の片方だけを切り替える |
| 「通した工程」の番号の行 | `redmine` のリポジトリで、`run_lines` が「対象の Issue」と「確認の表」を `redmine#<番号>` で書き、`parse_trailer` がその行から番号とパスを読む。`github` では今のとおり `#<番号>` | `run_lines` か `parse_trailer` の片方だけを切り替える |
| チケットを指す URL | 同じホストで別のベースパスの URL、ポートの違う URL を止め、大文字のホストと末尾の `/` は受ける | ホストだけで比べる |
| コピーの使い回し | 401・403・404 の後にそのチケットのコピーが消える。接続先を変えると、旧接続先のコピーを読まない。同じ工程で子を何度起動しても GET は 1 回 | コピーを番号だけで置く。子の起動ごとに読む |
| 起票と検索のプロジェクト | 起票の `project_id` を `--field`・内容のファイル・下書きのどれでも変えられない。検索は設定のプロジェクトの中だけを探す | `project_id` を許可の表に入れる。検索をサーバー全体にする |


詳細設計は [design-detail.md](design-detail.md) にある。新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるので、別ファイルにした。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5418 | 実装する | — | `plugins/ndf/src/ndf/core/tracker.py`、`plugins/ndf/src/ndf/adapters/redmine.py`、`plugins/ndf/src/ndf/adapters/http.py`、`plugins/ndf/src/ndf/domains/tickets/__init__.py`、`plugins/ndf/src/ndf/domains/tickets/read.py`、`plugins/ndf/src/ndf/domains/tickets/write.py`、`plugins/ndf/src/ndf/domains/tickets/cli.py`、`plugins/ndf/src/ndf/core/issue_body.py`、`plugins/ndf/src/ndf/cli.py`、`plugins/ndf/src/ndf/adapters/run_log.py`、`plugins/ndf/src/ndf/domains/relay/session_env.py`、`plugins/ndf/src/ndf/domains/relay/hub.py`、`plugins/ndf/src/ndf/domains/worktree/create.py`、`plugins/ndf/src/ndf/domains/worktree/cli.py`、`plugins/ndf/contracts/schemas/io/worktree.args.schema.json`、`plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/src/ndf/progress/records.py`、`plugins/ndf/src/ndf/progress/issue_values.py`、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/units_criteria.py`、`plugins/ndf/src/ndf/progress/tickets_port.py`、`plugins/ndf/src/ndf/domains/tickets/progress_port.py`、`plugins/ndf/src/ndf/__main__.py`、`plugins/ndf/src/ndf/progress/units_guard.py`、`plugins/ndf/src/ndf/progress/model.py`、`plugins/ndf/src/ndf/progress/plan/idle.py`、`plugins/ndf/src/ndf/progress/plan/report.py`、`plugins/ndf/src/ndf/core/refs/__init__.py`、`plugins/ndf/src/ndf/core/plan/cli.py`、`plugins/ndf/src/ndf/core/issue_docs.py`、`plugins/ndf/src/ndf/core/requirements_decide.py`、`plugins/ndf/src/ndf/core/run_trailer_decide.py`、`plugins/ndf/src/ndf/core/worker.py`、`plugins/ndf/contracts/schemas/io/worker.args.schema.json`、`plugins/ndf/contracts/worker/kinds.json`、`plugins/ndf/contracts/schemas/result.schema.json`、`plugins/ndf/contracts/workflow/context.schema.json`、`plugins/ndf/contracts/workflow/stages/retrospective.json`、`plugins/ndf/src/ndf/core/worker_outcome.py`、`plugins/ndf/src/ndf/contracts/worker_kinds.py`、`plugins/ndf/src/ndf/domains/records/requirements_cmd.py`、`plugins/ndf/contracts/templates/pr.json`、`plugins/ndf/contracts/templates/params.json`、`plugins/ndf/src/ndf/domains/loop/acceptance.py`、`plugins/ndf/src/ndf/domains/loop/acceptance_release.py`、`plugins/ndf/src/ndf/domains/records/cli.py`、`plugins/ndf/src/ndf/domains/records/close_release.py`、`plugins/ndf/src/ndf/domains/records/cleanup_stage.py`、`plugins/ndf/src/ndf/domains/records/issues_cmd.py`、`plugins/ndf/src/ndf/domains/records/issues_conditions.py`、`plugins/ndf/src/ndf/domains/records/issues_cleanup.py`、`plugins/ndf/src/ndf/domains/records/issues_purge.py`、`plugins/ndf/src/ndf/domains/records/issues_quarantine.py`、`plugins/ndf/src/ndf/domains/records/issues_entry.py`、`plugins/ndf/src/ndf/domains/release/acceptance_record.py`、`plugins/ndf/src/ndf/domains/release/acceptance_prune.py`、`plugins/ndf/src/ndf/domains/release/record_read.py`、`plugins/ndf/src/ndf/domains/release/record.py`、`plugins/ndf/src/ndf/domains/release/record_unversioned.py`、`plugins/ndf/src/ndf/domains/release/cli.py`、`plugins/ndf/src/ndf/domains/release/land.py`、`plugins/ndf/src/ndf/domains/release/acceptance_record_decide.py`、`plugins/ndf/src/ndf/domains/release/acceptance_ensure.py`、`plugins/ndf/skills/release/references/release-steps.md`、`plugins/ndf/src/ndf/domains/release/process_pulls.py`、`plugins/ndf/src/ndf/domains/materials/cli.py`、`plugins/ndf/src/ndf/domains/crossreview/leftover.py`、`plugins/ndf/src/ndf/domains/crossreview/cli.py`、`plugins/ndf/src/ndf/domains/crossreview/cli_report.py`、`plugins/ndf/src/ndf/domains/backlog/issues_redmine.py`、`plugins/ndf/src/ndf/domains/backlog/cli.py`、`plugins/ndf/src/ndf/domains/backlog/actions.py`、`plugins/ndf/src/ndf/domains/backlog/reparent.py`、`plugins/ndf/src/ndf/domains/backlog/settle.py`、`plugins/ndf/src/ndf/domains/backlog/tables.py`、`plugins/ndf/src/ndf/domains/worktree/merged_decide.py`、`plugins/ndf/src/ndf/domains/worktree/cleanup.py`、`plugins/ndf/contracts/schemas/ndf-settings/project.schema.json`、`plugins/ndf/skills/development-workflow/schemas/project.schema.json`、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/contracts/domains/entrypoints.json`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/schemas/io/tickets.args.schema.json`、`plugins/ndf/contracts/schemas/io/tickets.result.schema.json`、`plugins/ndf/contracts/schemas/io/progress.args.schema.json`、`plugins/ndf/contracts/limits/redmine.request.json`、`plugins/ndf/contracts/data/ndf-common-principles.md`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/skills/development-workflow/references/issue-trackers.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/skills/out-of-scope/SKILL.md`、`plugins/ndf/skills/requirements-design/SKILL.md`、`plugins/ndf/skills/requirements-design/references/spec-template.md`、`plugins/ndf/skills/design/SKILL.md`、`plugins/ndf/skills/backlog-refinement/SKILL.md`、`plugins/ndf/skills/backlog-refinement/references/no-work.md`、`plugins/ndf/skills/backlog-refinement/references/overhaul.md`、`plugins/ndf/skills/progress-tracking/SKILL.md`、`plugins/ndf/skills/retrospective/SKILL.md`、`plugins/ndf/skills/worktree/SKILL.md`、`plugins/ndf/skills/pr/SKILL.md`、`plugins/ndf/skills/merged/SKILL.md`、`plugins/ndf/skills/estimate/references/rules.md`、`plugins/ndf/skills/estimate/SKILL.md`、`plugins/ndf/skills/development-workflow/references/context-window.md`、`plugins/ndf/skills/issue-plan-strategy/SKILL.md`、`plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md`、`plugins/ndf/skills/plan-to-spec/SKILL.md`、`plugins/ndf/tests/core/test_tracker.py`、`plugins/ndf/tests/adapters/test_redmine.py`、`plugins/ndf/tests/domains/tickets/test_write.py`、`plugins/ndf/tests/domains/tickets/test_cli.py`、`plugins/ndf/tests/domains/tickets/test_workflow.py`、`plugins/ndf/tests/domains/backlog/test_issues_redmine.py`、`docs/glossary/glossary.json`、`docs/glossary.md`、`docs/glossary/ndf-workflow.md` |

## 人へ残す判断

次の判断は、NDF の共通原則で必ず人の承認が要る操作（レッドライン）に当たるか、利用者の要求の範囲を決めるので、この設計では決めず、設計の承認で決める。区分はどれも `needs_user` である。表の C の番号はレッドラインの番号である。

- C1: 秘密（トークン・キー・認証情報）に触れる
- C5: 他のリポジトリへ公開する
- C7: 利用者の設定（`.ndf/`）を書き換える
- C8: 外部の課題管理（Redmine など）へ書き込む

| 判断 | 当たるレッドライン | なぜ当たるか |
| --- | --- | --- |
| 共通原則の C8 の行の操作の列を「GitHub Issues と、`.ndf/project.json` の `issues.primary` で設定した課題管理を除く、外部の課題管理（Redmine・Notion など）へ書き込む」と改める（決定 6）。この設計 PR の設計承認ゲートで文を確かめ、その版のリリース承認ゲートでもう一度確かめる | C8 | 必ず人の承認が要る操作の表を改める |
| 本文の更新で、読んでから書くまでの間の画面での人の編集を上書きしうる。今の GitHub の本文の更新と同じ扱いで、上書きは読み直しで見つけて結果に出し、自動では戻さない。この扱いでよいか、同時の編集を保護できない更新は書かずに止めるかを決める（決定 9・「人の編集との重なり」） | C8 | 正本の本文で、人の編集が NDF の書き込みに置き換わりうる |
| `ndf relay run` が起動した会話（最初の会話を含む）・並列開発計画のレーン・外部のオーガナイザーのレーン・Factory の実行には API キーを渡さず、`redmine` のリポジトリではこれらで工程を通せない（決定 8）。`ndf self install` が置くラッパーを入れた利用者は、`claude` と打って始めた会話でも工程を通せず、`command claude` で起動する必要がある。渡すなら受け入れ条件 22 の例外になり、どのプロセスにどう渡すかの設計が別に要る。前のレビューで保留にした 2 件（Factory と、外部のオーガナイザーのレーンからの送信）も、書き込みの承認と、書き込みを溜めて後で送る仕組みを外した後に確かめ直した。どちらもキーを持たないので Redmine へ接続できず、読み取りも書き込みも理由を出して止まることは変わらない。これらの実行から、キーを持つ会話へ書き込みを溜めて渡す経路も無くなったので、同じこの判断にまとまる。キーの扱い（環境変数から読み、出力・ログ・子のプロセスに出さない）は変えない | C1 | 秘密を渡すプロセスの範囲を決める |
| Redmine から読んだ内容を書き直して GitHub の文書と PR へ載せる（原文は引用しない。PR の題と本文もチケットの原文から作らない。設定に `url` を置かないリポジトリでは URL を書かない。GitHub へ出す前の追加の質問は設けない。決定 16）。公開のリポジトリで非公開の Redmine を使う場合も、この扱いでよいか | C5 | Redmine の読み手に限られた内容が、別の読み手を持つ場所へ出る |
| CD の workflow へ `REDMINE_URL`・`REDMINE_API_KEY` を GitHub の secrets から渡すか。渡さなければ、`redmine` のリポジトリではリリース記録の対応の記録を、次にそれを読むキーを入れた会話のコマンドが足す（「キーの有無と読み書き」）。渡せば workflow が対応の記録まで作るが、キーを GitHub に預ける | C1 | 秘密を GitHub に置き、渡すプロセスの範囲を広げる |
| 同じ利用者の権限で動く AI や、信頼した作業ツリーの hook が、意図してキーを読み出し、NDF を通さずに Redmine へ書く・キーを出力に出す危険を残す（「キーで防げる範囲」）。手当ての候補は、AI を動かすプロセスを別の利用者やコンテナに分けること、hook でシェルツールの `REDMINE_API_KEY` の参照を止めること（言い換えた呼び出しは止められない）、会話にキーを入れない置き方へ要求を変えること（受け入れ条件 22 の「環境変数からだけ読む」を変える）である | C1 | 秘密が会話の AI に見える |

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
| PRD2 | Claude Code の許可 | 操作の前に利用者へ問い、「以後は聞かない」の許可は利用者の手元の設定に保存する | この設計は書き込みごとの許可を持たないので使わない（決定 4） | https://code.claude.com/docs/en/permissions.md （2026-12-08） |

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
