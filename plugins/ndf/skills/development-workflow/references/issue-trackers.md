# 課題管理ツールごとの事情

手順の本文は「チケットを読む」「課題管理ツールにチケットを起票する」のように、どの課題管理ツールでも通じる語で書く。
チケットを指す書き方・コマンド・状態の変え方は、この文書だけが課題管理ツールごとに持つ。

たとえば手順に「チケットを読む」とあれば、対応するセクション 3 を開き、自分のリポジトリの課題管理ツールの列を使う。
チケット 123 を読むコマンドは、GitHub Issues なら `gh issue view 123`、Redmine なら `ndf tickets show 123` である。

**使う列は `.ndf/project.json` の `issues.primary` で決まる。** `redmine` なら Redmine の列、`github` か未設定なら GitHub Issues の列を使う。

| 手順の本文の語 | 読むセクション |
| --- | --- |
| 課題管理ツール・チケット | [1 課題管理ツールの決め方と接続](#1-課題管理ツールの決め方と接続) |
| チケットを指す書き方で書く（コミット・Pull Request の本文・文書の参照の行） | [2 チケットを指す書き方](#2-チケットを指す書き方) |
| チケットを読む・開いたチケットを全件読む・チケットの進行を読む・実装の Pull Request を引く | [3 チケットを読む](#3-チケットを読む) |
| チケットを探す・課題管理ツールにチケットを起票する・チケットに由来を残す | [4 探す・起票する](#4-探す起票する) |
| チケットの本文の NDF のセクションに書く・チケットの本文を直す・チケットにコメントを残す | [5 本文とコメント](#5-本文とコメント) |
| チケットを閉じる・やらないとして閉じる・重複として閉じる・開き直す | [6 状態と閉じる](#6-状態と閉じる) |
| マイルストーン・sub-issue・ラベル・順位の表・親子を結ぶ・親の子と子の親を読む・マイルストーンの説明を読む | [7 GitHub だけの概念の対応先](#7-github-だけの概念の対応先) |
| 振り返りを置く・振り返りへ辿る経路を作る | [8 振り返りの保存先](#8-振り返りの保存先) |
| 要求仕様書・設計書・Pull Request にチケットの内容を載せる | [9 GitHub に載せる内容](#9-github-に載せる内容) |
| 作業の全体のブランチを作る | [10 作業の全体のブランチ](#10-作業の全体のブランチ) |

Pull Request・レビュー・マージ・リリースは、どちらの課題管理ツールでも GitHub で行う。

## 1 課題管理ツールの決め方と接続

| 項目 | GitHub Issues | Redmine |
| --- | --- | --- |
| 設定 | `issues.primary` が `github` か未設定 | `issues.primary` が `redmine`。`issues.redmine` に下の例の項目を書く |
| 認証 | `gh` のログイン | 環境変数 `REDMINE_API_KEY`（API キー）と `REDMINE_URL`（接続先の URL） |
| チケットを読み書きするコマンド | `gh issue` | `ndf tickets`。書き込みは送った後に読み直して確かめる。書き込みごとの承認は求めない |
| 工程を進められる会話 | 制限なし | API キーを入れたシェルから `command claude` で起動した会話と、その中のサブエージェント |

Redmine の設定の例（メインディレクトリの `.ndf/project.json`）:

```json
{"issues": {"primary": "redmine", "redmine": {
  "url": "https://redmine.example.test", "project": "sample",
  "statuses": {"done": 5, "rejected": 6, "reopen": 2},
  "branch_prefix": "feature/"}}}
```

- `url` は、接続先を公開してよいリポジトリでだけ書く。GitHub に書く参照へチケットの URL を足すのに使い、API キーの送り先には使わない
- `project` は起票と一覧の対象のプロジェクトの識別子、`statuses` は完了・やらない・開き直しに使う状態の ID である
- `branch_prefix` はセクション 10 のブランチの名前に使う
- `include_subprojects`（任意・既定 `false`）を `true` にすると、`ndf tickets search`・`ndf tickets list`・棚卸し・起票の探索が
  子プロジェクトのチケットも含める。チケットを子プロジェクトに分けて管理するなら `true` にする。`false` のままだと、子プロジェクトのチケットは
  検索しても 0 件になり、重複を見落とす

**Redmine では、API キーと接続先を自分のシェルに入れ、ラッパーを通さずに会話を始める。**

```bash
export REDMINE_URL=https://redmine.example.test
read -rs REDMINE_API_KEY && export REDMINE_API_KEY   # 画面と履歴に値を残さない
command claude
```

- `REDMINE_URL` は、設定に `url` を書いたリポジトリでも必要である。API キーはこの URL にだけ送る。設定の `url` と違えば送らずに止まる
- **`REDMINE_URL` を、プロジェクトの Claude Code の設定（`.claude/settings.json`・`.claude/settings.local.json` の `env`）と Codex の設定
  （`.codex/config.toml` の `[shell_environment_policy]` の `set`）に置かない。** 置くと `ndf` は接続せずに止まる。リポジトリのファイルで
  API キーの送り先が変わるのを防ぐためである。プロキシ（`HTTPS_PROXY` など）と TLS の CA（`SSL_CERT_FILE` など）の環境変数も同じである。
  どれも自分のシェルか、利用者の設定（`~/.claude/settings.json`・`~/.codex/config.toml`）に置く

**次のプロセスは API キーを持たない。** NDF は、起動する子のプロセスに API キーを渡さないためである。

| プロセス | Redmine での扱い |
| --- | --- |
| `ndf relay run` が起動した会話。`ndf self install` が置くラッパーで `claude` と打って始めた会話を含む | 工程を通せない。API キーを入れたシェルで `command claude` から起動し直す |
| 並列開発計画のレーン・Factory の人のいない実行 | 工程を通せない |
| NDF が起動した AI（worker など） | `ndf tickets show <番号>` で、呼び出し元が置いたチケットのコピーを読む。書き込みが必要なら、書き先・題・本文の案を結果で呼び出し元へ返す。呼び出し元がセクション 4 の手順で書く |

## 2 チケットを指す書き方

| 書く所・読む所 | GitHub Issues | Redmine |
| --- | --- | --- |
| チケット 123 を指す形 | `#123` | `redmine#123`。設定に `url` があれば `<url>/issues/123` も書いてよい |
| コミットのメッセージ | `件名 （#123）` | `件名 （redmine#123）` |
| Pull Request の本文 | マージ先が既定ブランチなら `Refs #123`。ほかのブランチなら closing keywords を本文だけに書く | マージ先によらず `Refs redmine#123` |
| 要求仕様書の「元の Issue」の行 | Issue の URL | `元の Issue: redmine#123`。設定に `url` があれば URL も足す |
| push の前の検査 | `ndf worker closing-check --base origin/<宛て先>` | 同じコマンドに `--ticket <番号>` を付ける（必須。複数なら繰り返す） |
| Pull Request を作る・直す前の検査 | 無し | 下のコマンド |
| マージした Pull Request の本文から拾う参照 | closing keywords と `Refs #123` | `Refs redmine#123` だけ |

**Redmine では、チケット番号を `#123` だけの形と closing keywords の形で書かない。** GitHub は、同じ番号の無関係な Issue か
Pull Request にリンクし、closing keywords ならその Issue を閉じてしまう。`gh pr create`・`gh pr edit` の前に、題と本文も検査する。

```bash
ndf worker closing-check --base origin/<宛て先> --ticket <番号> --title "<題>" --body-file <本文のファイル>
```

## 3 チケットを読む

| すること | GitHub Issues | Redmine |
| --- | --- | --- |
| 題と本文を読む | `gh issue view <番号> --json title,body,labels` | `ndf tickets show <番号>`（`metrics` の `subject`・`description`） |
| 進行を読む | `gh issue view <番号> --json body` の `## 進行` | `ndf tickets show <番号>` の `metrics.sections` にある `## 進行` |
| 作成と完了の時刻を読む | `gh issue view <番号> --json createdAt,closedAt` | `ndf tickets show <番号>` の `metrics` の `created_on`・`closed_on` |
| コメントを読む | `gh issue view <番号> --json comments` | `ndf tickets show <番号>` の `items`。注記ごとに種類（`kind`）・作成時刻（`created_on`）・本文（`text`）を持つ |
| 開いたチケットを全件読む | `gh issue list --state open --limit 1000 --json number,title,labels,milestone,body` | `ndf tickets list`。`items` の各行が本文・トラッカー・対象バージョン・親チケットを持つ。全ページを読むので件数を指定しない |
| 実装の Pull Request を引く | `gh issue view <番号> --json closedByPullRequestsReferences` | `gh pr list --state all --search "redmine#<番号> in:body" --json number,title,state,body`。本文に `redmine#<番号>` がある行だけを使う |

Redmine のリポジトリでは、工程の対象の番号をすべてチケット番号として読む。同じ番号の GitHub の Issue は別のものなので読まない。

## 4 探す・起票する

| すること | GitHub Issues | Redmine |
| --- | --- | --- |
| 開いたチケットと閉じたチケットを探す | `gh issue list --state all --search "<語>" --json number,title,state,url` | `ndf tickets search "<語>"`（題・本文・注記から探す） |
| 本文とコメントから探す | `gh search issues "<語>" --repo <所有者>/<リポジトリ> --match body --match comments` | 同じ `ndf tickets search "<語>"` |
| 起票する | `gh issue create --title "<題>" --body-file <本文のファイル> --label <種類のラベル>` | `ndf tickets create --file <内容のファイル> --key <由来のキー>` |
| 重複するチケットに由来を残す | `gh issue comment <重複先> --body "由来: <由来>"` | `ndf tickets note <重複先> --kind origin --key <由来のキー> --file <由来を書いたファイル>` |

Redmine では次のとおりにする。

- **内容のファイルは JSON で書く。** 例: `{"subject": "<題>", "description": "<本文>", "parent_issue_id": 100}`。親チケットが無ければ `parent_issue_id` を省く
- **由来のキーは `<元のチケット番号>-<範囲外の項目の短い名前>` にする。** 例: `123-csv-encoding`。起票にも由来の注記にも同じ値を使う。
  同じキーで実行し直しても 2 件にならない。元のチケット番号だけにすると、同じ重複先へ残す 2 件目の由来が書かれない
- **`ndf tickets search` の対象は、`include_subprojects` が `false`（既定）なら設定の `project` だけである。** 子プロジェクトのチケットは出ないので、
  子プロジェクトに分けて管理するリポジトリでは `true` にしてから重複を確かめる
- **検索が `incomplete` で止まったら、重複が無いと判断しない。** 結果を読み切れていないので、語を絞って検索し直す
- **必須の項目が足りずに止まったら、値を作らずに人へ聞く。** 停止理由に出た下書きの識別子で続ける。

  ```bash
  ndf tickets create --draft <識別子> --field due_date=2026-12-31
  ```

- **送った結果が分からずに止まったら、Redmine の画面で確かめる。** 書かれていなければ、同じコマンドに `--resend` を付けて実行し直す

## 5 本文とコメント

| すること | GitHub Issues | Redmine |
| --- | --- | --- |
| 進行と受け入れ条件の確認の表を書く | 工程のコマンドが、Issue の本文のセクション（`## 進行` など）に書く | 工程のコマンドが、チケットの本文の NDF のセクション（`<pre>` で囲んだまとまり）に書く |
| 本文を直す | `gh issue view` で今の本文を読み、直した全文を `gh issue edit <番号> --body-file <本文のファイル>` で書く | `ndf tickets show <番号>` で読み、直した全文を `ndf tickets edit <番号> --file <本文のファイル> --since <履歴の番号>` で書く |
| コメントを残す | `gh issue comment <番号> --body-file <ファイル>` | 注記で残す。由来はセクション 4、閉じる理由はセクション 6、振り返りはセクション 8 のコマンドで書く |

Redmine の本文を直すときは次のとおりにする。

- `show` の `metrics.description` を直す。人が書いた部分だけが入っている。目印の行 `<!-- ndf-block -->` は NDF のセクションの位置を示すので消さない
- `--since` には、同じ `show` の `metrics.last_journal_id` を渡す。その後に人が本文を編集していれば、書かずに止まるので、もう一度読んでから直す
- 書き込みの結果の `warnings` に「人の編集を上書きした」と出たら、履歴の番号を報告に書く。NDF は自動で戻さないので、人が Redmine の履歴から戻す

## 6 状態と閉じる

| すること | GitHub Issues | Redmine |
| --- | --- | --- |
| 閉じる | `gh issue close <番号> --comment "<理由>"` | `ndf tickets status <番号> done --key <由来のキー> --note-file <理由のファイル>` |
| やらないとして閉じる | `gh issue close <番号> --reason "not planned" --comment "<理由>"` | `ndf tickets status <番号> rejected --key <由来のキー> --note-file <理由のファイル>` |
| 重複として閉じる | `gh issue close <閉じる側> --duplicate-of <残す側>` | 下の 2 つのコマンド |
| 開き直す | `gh issue reopen <番号>` | `ndf tickets status <番号> reopen --key <由来のキー> --note-file <理由のファイル>` |
| 閉じたことを確かめる | `gh issue view <番号> --json state` が `CLOSED` | `status` の結果の `metrics.closed` か、`ndf tickets show <番号>` の `metrics.is_closed` が `true` |

Redmine では次のとおりにする。

- **理由を添えて閉じる手順では、`--note-file` を必ず渡す。** `gh issue close --comment` に当たり、状態の変更と同じ更新で理由の注記を付ける。
  省いても止まらず、理由の無いまま状態だけが変わる
- 由来のキーには、閉じる・開き直すと決めた工程の対象（Pull Request の番号・リリースのバージョン・棚卸しの日付など）を渡す。例: `pr-456`
- 変える先の状態は、設定の `issues.redmine.statuses` の `done`・`rejected`・`reopen` の ID である
- 既に閉じているチケットには送らない。結果の `metrics.skipped` が `already_closed` になる

重複では、残す側に由来の注記を書いてから、閉じる側を `rejected` にする。理由のファイルには残す側を `redmine#<番号>` で書く。

```bash
ndf tickets note <残す側> --kind origin --key <閉じる側の番号>-duplicate --file <由来を書いたファイル>
ndf tickets status <閉じる側> rejected --key duplicate-<残す側の番号> --note-file <理由のファイル>
```

## 7 GitHub だけの概念の対応先

棚卸しの手順と `ndf issues` は、マイルストーン・sub-issue・ラベルという語をどちらの課題管理ツールでも使う。Redmine での対応先は次のとおりである。

| GitHub Issues | Redmine | Redmine で行うこと |
| --- | --- | --- |
| マイルストーン | 対象バージョン | 既にあるバージョンを読み、割り当てる。作成と順序の変更は行わない |
| 順位の表（マイルストーンの説明） | 無し | 書かない。順位は棚卸しの報告に出す |
| sub-issue | 親チケット | 読み取りと付け替え |
| 種類のラベル | トラッカー | 読み取りだけ |
| 重要度のラベル | 優先度 | 読み取りだけ |
| `wontfix` のラベルとクローズ | 状態 `rejected` | 状態を変え、理由の注記を付ける（セクション 6） |
| 本文の訂正 | 本文 | 本文を書き換える（セクション 5） |
| コメント | 注記 | 注記を書く |

行わなかった操作は、理由とともに棚卸しの報告に出す。

親子とマイルストーンの説明を直に読み書きするコマンドは次のとおりである。

| すること | GitHub Issues | Redmine |
| --- | --- | --- |
| 親子を結ぶ | 下のコマンド | `ndf tickets parent <子> <親>`（外すときは `<親>` の代わりに `--none`） |
| 親の子を読む | `gh api "repos/<所有者>/<リポジトリ>/issues/<親>/sub_issues" --jq '.[].number'` | `ndf tickets list --parent <親>`（開いた子だけ。閉じた子も読むなら `--state all` を付ける） |
| 子の親を読む | 下のコマンド | `ndf tickets show <子>` の `metrics.parent` |
| マイルストーンの説明を読む | `gh api "repos/<所有者>/<リポジトリ>/milestones" --jq '.[] \| {title,description}'` | 当たるものが無い。「並列の組」の表が無いときの手順（[sprint-plan.md](../../issue-plan-strategy/references/sprint-plan.md)）で進める |

GitHub Issues で親子を結ぶときに渡すのは、子の番号ではなくデータベースの ID である。

```bash
# 親子を結ぶ
child_id=$(gh api "repos/<所有者>/<リポジトリ>/issues/<子>" --jq '.id')
gh api --method POST "repos/<所有者>/<リポジトリ>/issues/<親>/sub_issues" -F sub_issue_id="$child_id"
# 子の親を読む
gh api graphql -f query='{repository(owner:"<所有者>",name:"<リポジトリ>")
  {issue(number:<子>){parent{number}}}}'
```

## 8 振り返りの保存先

| すること | GitHub Issues | Redmine |
| --- | --- | --- |
| 全文を置く | 起点が 1 件なら Issue のコメント。スプリントと、起点の Issue が無い変更では記録の Pull Request のコメント 1 件 | いつも記録の Pull Request のコメント 1 件（`gh pr comment <番号> --body-file <ファイル>`） |
| 振り返りへ辿る経路を作る | 対象の Issue ごとに、本文の末尾へ `振り返り: <コメントの URL>` の行を足す（セクション 5） | 対象のチケットごとに、種類 `retro` の注記でコメントの URL を指す。本文には行を足さない |
| 手で閉じるときに、振り返りへ辿る記録を確かめる | 本文に `振り返り: https://github.com/…` の行があり、指すコメントが最後のリリース記録より後である | `ndf tickets show <番号>` の `items` に、`kind` が `retro` で、`created_on` が最後のリリース記録より後の注記がある |

Redmine の注記を書く者は、振り返りの進め方で変わる。

- **工程 `振り返り` で進めるとき**: worker は、入力の `pr` の Pull Request へ全文を 1 件投稿し、そのコメントの URL を結果の `outputs` の
  `retro_url` で返す。worker は Redmine へ書かない。注記は工程のコマンドが書く
- **工程を通さずに進めるとき**: 全文を投稿した後、AI がチケットごとに次のコマンドで書く。ファイルの中身は `振り返り: <コメントの URL>` の 1 行、
  `<コメントの識別子>` は URL の `#issuecomment-` の後の数字である

  ```bash
  ndf tickets note <番号> --kind retro --key <コメントの識別子> --file <URL のファイル>
  ```

全文に書いてよい内容は、次のセクション 9 に従う。

## 9 GitHub に載せる内容

| 載せる所 | GitHub Issues | Redmine |
| --- | --- | --- |
| 要求仕様書の「リクエスト（原文）」の欄 | Issue の原文を引用してよい | 原文を書かず、チケットの参照と読んだ日付を書く。例: `redmine#123（2026-12-09 に読んだ）` |
| 要求・受け入れ条件・「起票者の推定」・設計書・詳細設計書・実装計画 | Issue の原文を引用してよい | 作業に必要な事実を書き直して載せる |
| Pull Request の題と本文・コミットのメッセージ・振り返りのコメント | Issue の題と原文を使ってよい | 書き直した事実と参照だけを載せる。題を載せるときも書き直す。工程が作る Pull Request の題は、書き直した題を `ndf progress new` の `--pr-title` で渡す（無ければ止まる） |
| チケットの URL | 書いてよい | 設定に `url` があるときだけ書く。無ければ `redmine#123` だけを書く |

**Redmine の題・本文・注記の原文は、GitHub に置くどの文書にも載せない。** Redmine と GitHub のリポジトリでは読める人の範囲が違いうるためである。
原文を確かめる人は Redmine を開く。書き直した内容は、設計承認ゲートと Pull Request のレビューで人が読む。追加の承認は求めない。

## 10 作業の全体のブランチ

作業の全体のブランチとは、1 回のスプリントの作業を集め、承認ゲートを通ってベースブランチへ入るブランチである。

| 項目 | GitHub Issues | Redmine |
| --- | --- | --- |
| 作る | `ndf worktree create sprint/<名前>` | `ndf worktree create --ticket <番号> --summary <要約>` |
| 名前 | `sprint/<名前>` | `<branch_prefix><番号>-<要約>`。例: `feature/123-csv-encoding` |
| 複数のチケットを扱うスプリント | 名前で決める | スプリント実行計画の先頭のチケット番号を使う |
| 進め方 `fast`（実装の Pull Request がベースブランチへ直接入る） | 実装のブランチの名前のまま | 実装の Pull Request のブランチをこの形にする |

- 要約は AI がチケットの題から作る。英小文字と数字を `-` でつないだ形だけを受ける
- 設計のブランチ（`design/…`）とチケットごとの実装のブランチ（`feat/issue-<番号>-<名前>`）の名前は、どちらの課題管理ツールでも同じである
- **作業の全体のブランチが残っている間は、設定の `branch_prefix` を変えない。** 承認の検査とクリーンアップは、判定する時点の `branch_prefix` で
  作業の全体のブランチを見分ける。途中で変えると、残っているブランチがその対象から外れる
