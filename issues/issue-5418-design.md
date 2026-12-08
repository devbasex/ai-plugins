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

この設計では、Redmine との関係を腐敗防止層（Anticorruption Layer）にする。Redmine の公開 API の形（`issue.subject` など）は Redmine のアダプターの中だけで扱い、アダプターが NDF の語（チケットの題・本文）へ直して返す。NDF のほかのモジュールは Redmine の API の形を知らない。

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
| 工程の差し込み（工程のステップへ渡す指示に埋め込む値。`progress/issue_values.py`・`invoke.py`・`units_invoke.py`） | 題は Redmine から読み、本文の代わりにチケットの参照と URL の行を渡す。読み取りの回数は下の「Redmine の読み取りの回数」のとおり |
| 受け入れ条件の確認（`domains/loop/acceptance*.py`・`progress/units_criteria.py`・`core/plan/cli.py`・`domains/release/acceptance_record.py`・`domains/materials/cli.py`） | 確認の表はチケット記録で読み書きし、`legacy-refactor`（既存コードを振る舞いを変えずに組み替えるモード）の条件はチケットの本文から数える |
| 完了の判定（`domains/records/cli.py`・`close_release.py`） | 判定の規則（受け入れ条件の確認がそろったか・振り返りが要るか）は今のまま。判定に使う入力の取り方を下の「`redmine` での完了の判定の入力」のとおり替え、クローズの代わりに反映の文面を出して `gate` で止まる |
| 要求仕様書の読み取り（`core/issue_docs.py`・`requirements_decide.py`・`requirements_docs.py`・`requirements_history.py`） | 「元の Issue」の行の URL を、管理先の URL と突き合わせる |
| Pull Request とコミットの参照（`progress/issue_values.py`・`core/run_trailer_decide.py`・`contracts/templates/pr.json`・`core/worker.py`・`domains/release/acceptance_record.py`・`record_read.py`） | 参照を `redmine#<番号>` で書いて読む。closing keywords の番号をチケット番号に数えない |
| 作業ブランチの判定（`progress/units_guard.py`・`domains/worktree/merged_decide.py`・`domains/worktree/cleanup.py`・`domains/release/process_pulls.py`） | `redmine` では `feature/<番号>-<要約>` とその単位のブランチもスプリントブランチと同じに扱う。4 か所とも接頭辞を自分で比べず、管理先の部品の `is_work_branch` を使う（決定 9） |
| 作業場所の用意の検査（`progress/run.py`・`progress/gate/finishing.py`） | 返ったブランチの名前が `feature/<代表の番号>-<要約>` かを確かめる。代表の番号は下の「代表の番号」の規則で決める |
| GitHub の Issue の一覧を読む箇所（`progress/plan/idle.py`・`report.py`・`core/refs/__init__.py`・`domains/records/cleanup_stage.py`） | `redmine` では GitHub の同じ番号を読まない。マージした Pull Request の closing keywords から閉じる Issue を探す検索は空にする。クリーンアップの記録は、GitHub の Issue の本文の代わりにチケット記録の「進行」のセクションへ付ける（下の「クリーンアップの記録」） |
| cross-review の残した指摘（`domains/crossreview/leftover.py`・`cli_report.py`） | 設定の読み取りを管理先の部品へ寄せ、`redmine` では起票の反映の文面を起票の記録のコメントと注意に足す（決定 7） |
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

### 代表の番号

複数のチケットを 1 つの工程で扱うときは、今の `progress/issue_values.py` と同じく、番号の最も小さいチケットを代表にする。
規則は `issue_values` の 1 か所に置き、ブランチを作る側と検査する側の両方がそこから引く。

| 場面 | 代表の番号 | 使う所 |
| --- | --- | --- |
| 工程の全体 | 工程の対象の番号の最小値（今と同じ） | `ndf issues branch <代表の番号>` に渡す番号と、作業場所の用意の検査が求める `feature/<代表の番号>-<要約>` |
| 実装の単位 | 単位の代表の課題（今の `unit.issue`。単位の対象の最小値） | 単位のブランチ名の `-u<代表の番号>`（決定 9 の表） |

`ndf issues branch` は番号を 1 つだけ受ける。複数の番号を渡す口は作らず、呼び出し側は上の規則で選んだ番号を渡す。

### Redmine の読み取りの回数

1 回の試行（工程のステップを 1 回起動すること）の中では、チケット 1 件につき `GET /issues/<番号>.json` を 1 回だけ送る。
工程の差し込み・`ndf issues show`・`ndf issues draft --from` は別々のプロセスで動くので、取得した結果はファイルで受け渡す。

| 項目 | 決まり |
| --- | --- |
| 置き場 | 今の `progress/issue_values.py` が GitHub の題と本文を写すファイル（プランの実行の保存先の下。試行ごとに 1 組）と同じ場所。`redmine` では題・本文・プロジェクトの ID を写す |
| 最初に読むもの | 工程の差し込み。キーを持つ前景のプロセス（下の「誰がいつ読むか」）で、ステップの起動の前に動き、試行の最初の 1 回だけ、そのステップが使うチケットを読んで写しを書く。読むチケットはステップで決まる。要求の工程と `legacy-refactor` の条件の数え上げは、要求仕様書を書くか本文を数えるために対象の全部の題と本文を使うので、対象の全部を読む（対象 1 件につき GET 1 回）。要求仕様書ができた後のステップは、題を要求仕様書の見出しから取り（「GitHub へ出す題と要約」）、本文も使わないので、何も読まない（GET 0 回）。工程の差し込みの値には題と、参照・URL の行だけを入れ、本文は写しのファイルにだけ置く |
| 後から読むもの | 担当がステップの中で打つ `ndf issues show <番号> --machine <ID>` と `ndf issues draft --from <番号> --machine <ID>`。`--machine` はステップの指示に差し込みで渡す実行の ID で、その実行の今の試行の写しを読み、GET を送らない |
| 写しが無いとき | `--machine` を付けずに打ったとき（人が単独で打つ場合など）は、そのコマンドが GET を 1 回送り、写しには書かない。`--machine` を付けて写しに無い番号を読むときは、キーがあるか（前景で打ったか）で分かれる。キーの無いプロセス（ステップの中の担当）は GET を送らずに止まり、conductor が同じコマンドを前景で打てば写しに足されると停止理由に示す。キーのあるプロセスは、その番号のロックを先に取る。ロックの中で写しを見直し、まだ無ければ GET を 1 回送って写しへ書き足してからロックを放す。ロックを待った呼び出しは、取った後の見直しで写しを見つけ、GET を送らない。同じ試行で同じ番号を 2 回目に読むときも、書き足した写しを使う |
| 写しの権限 | 写しには Redmine の題・本文・プロジェクトが入るので、利用者本人だけが読めるようにする。ファイルは、今の `contracts/worker_paths.py` の `write_file` の `owner_only=True`（0600 で作り、既存のファイルの権限を継がない）で書く。ファイルの保護の指定は新しく作らない。足すのは、ディレクトリを 0700 で作ることと、既にある保存先を使うときに開いた記述子で持ち主と権限（グループとほかの利用者の読み書きが無いこと）を確かめる読み取り側の検査だけである。当たらなければ書かずに止まる |
| 同じ扱いにするファイル | Redmine の題か、Redmine の内容から書いた未承認の文書を含むファイルは、写しと同じく `owner_only=True` で書き、同じディレクトリの検査を通す。差し込みの値（`values.json`。`ticket_title` を持つ）、要求の工程の担当へ渡す起動の指示のファイル、公開の提示で書く各版の全文と差分のファイル（「提示と承認」）が当たる。今の入力の保存が使う `private=True` は、グループとほかの利用者の読み取りを残すので、これらには使わない |
| 有効期間 | 本文を要するステップが終わるまで。写しは次の 2 つの時点で消す。1 つは、写しを読むステップ（要求の工程と `legacy-refactor` の条件の数え上げ）が終わり、工程が次のステップへ進む時点である。工程を進めるプロセス（前景かバックグラウンドの `ndf progress work`）が、次のステップを起動する前に今の `clear_values` で消す。後のステップは本文を使わない（GET 0 回）ので、消しても再開に困らない。もう 1 つは、前景のプロセスが次の試行（打ち直し・再開・別のステップ）を始める時点で、今と同じく消してから読み直す。Redmine の題が人の手で変わりうるため、試行をまたいで使い回さない。提示の全文と差分のファイルは、その質問へ回答を記録した時点で消す |

本文（`description`）が要るのは、`show` と `legacy-refactor` の条件の数え上げだけで、どちらも上の写しを読む。

#### 誰がいつ読むか

この設計では、Redmine を読む処理を、キーを持つ前景のプロセスに限る（「子のプロセスへキーを渡さない」）。工程のステップの入力は、前景のプロセスがステップを起動する前にそろえる。

| 場面 | 入力をそろえるプロセス | 写しに無いチケットが要るとき |
| --- | --- | --- |
| 実行の記録の作成（`ndf progress new`） | 何もそろえない。今と同じく実行の記録を作って ID を返すだけで、Redmine を読まず、`work` も起動しない | — |
| 最初のステップの起動と、止まった工程を進める `ndf progress next` | `next` 自身。今と同じく `next` が作業の開始を担い、最初の GET も `next` が送る。差し込みの値（`values.json`）と写しを書いてから、バックグラウンドの `ndf progress work` を起動する | `next` が GET を送って写しに足す |
| バックグラウンドの `ndf progress work`（後続のステップを含む） | 前景が書いた `values.json` と写しを読むだけである。今の `invoke._prepared` は、`values.json` が無いと差し込みを組み立て直す。この設計では、`redmine` で Redmine を読む必要があるときは組み立て直さないように変える | GET を送らずに `stopped`（`precondition`）で止まる。止まるときに、足りない入力（ステップの id と、写しに無いチケットの番号）を実行の記録に書き、前景で `ndf progress next` を打つよう示す |
| 足りない入力で止まった工程の `next` | `next` は、実行の記録に足りない入力が書かれていれば、今の `progress/run.py` の `_resume`（差し込みを用意する `_prepare` を通らずに `work` を起動し直す）を使わない。書かれた番号を GET で読んで写しへ足し、`_prepare` で `values.json` を組み立て直し、足りない入力の記録を消してから `work` を起動する | `next` が書かれた番号の分だけ GET を送る |
| 再起動の後の再開 | 前景で打つ再開のコマンド。新しい試行として写しを読み直す | 同じく前景のコマンドが GET を送る |
| ステップの中の担当が打つ `show --machine`・`draft --from --machine` | 写しを読むだけである | 上の「写しが無いとき」のとおり止まる |

### `redmine` での完了の判定の入力

判定の規則は今のままにし、規則へ渡す入力の取り方だけを替える。GitHub の Issue は 1 件も読まない。

| 判定の入力 | 今（GitHub） | `redmine` |
| --- | --- | --- |
| 対象が閉じているか | GitHub の Issue の `state` | 読まない。チケットの状態は人が管理するので、NDF はすべての対象を「開いている」として判定する。既に Redmine で閉じたチケットでも、反映の文面を出す（人は文面を読み、反映が要らなければ捨てる） |
| 振り返りの行（`振り返り:`） | GitHub の Issue の本文 | チケット記録の本文 |
| 受け入れ条件の確認の表 | GitHub の Issue の本文 | チケット記録の本文 |
| 記録の Pull Request と最後のリリースの時刻 | GitHub の Pull Request | 今と同じ（GitHub の Pull Request） |

今の `progress-tracking` は、完了の判定を 3 つの経路に分けている。`redmine` では、どの経路でも `gh issue close` を打たず、同じ番号の GitHub の Issue を読まない。

| 経路 | 今（GitHub） | `redmine` での対象の取り方 | 判定と出力 |
| --- | --- | --- | --- |
| リリースの対応の記録がある | `ndf records close-release` が判定し、`gh issue close` まで行う | 対応の記録の Issue の番号（チケット番号として読む） | `close-release` が判定し、`ticket_writes` を返して `gate` |
| 対応の記録が無いリリース（`close-release` が `stopped`（`not_applicable`）を返す） | `progress-tracking` の手順書の手順 2 から AI が判定し、同じ手順書の手順 4 で `gh issue close` | `release-steps records --bodies` の出力から取る。今の `domains/release/record_read.py` は、対応の記録が無いとき、信用する書き手の PR の本文の closing keywords から対象を集める。`redmine` では closing keywords を書かないので、同じ信用する書き手の本文の `Refs redmine#<番号>` の行から集める（`record_read.py` を管理先の部品の参照の読み取りに替える） | 手順 4 を、対象ごとの `ndf records close-check <番号>` に替える。`close-check` が反映の文面を返して `gate` |
| `approval.target: production_pr` でバージョンの保存先がある設定、まとめの Pull Request で入った実行（「機械が読むリリース記録を書けない設定」と `references/bundle-close.md`） | Pull Request の closing keywords から対象を取り、`gh issue close` | Pull Request の本文の `Refs redmine#<番号>` の行 | 対象ごとの `ndf records close-check <番号>`。反映の文面を返して `gate` |

`progress-tracking` の手順書と `references/bundle-close.md` は、該当の手順の頭から `references/redmine.md` を指す。
`redmine` のときは、そこからこの表の「判定と出力」へ進む。

### クリーンアップの記録

今の `cleanup_stage` は、マージした Pull Request の closing keywords が指す Issue を対象にする。
対象の Issue ごとに、本文の「進行」のセクションの工程「クリーンアップ」の行へ時刻を付ける。
`redmine` では Pull Request に closing keywords を書かないので、この探し方では対象が見つからない。
そこで `redmine` では、Pull Request の本文の `Refs redmine#<番号>` の行から対象のチケットを取り、そのチケット記録の「進行」のセクションの同じ行へ時刻を付ける。書き方は今の `record_issue` をそのまま使い、保存先だけをチケット記録にする。

このコマンド（`ndf records cleanup-stage <PR番号>...`）を打つのは、今は `merged` の手順書で、「PR が閉じる課題」があるときだけである。
`redmine` ではその条件が成り立たない。
そこで `merged` の手順書に「`redmine` では、片付けの後に、本文に `Refs redmine#<番号>` の行を持つマージ済みの PR を渡して打つ」を足す。
`skills/merged/SKILL.md` は触るファイルに入れる。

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
{"issues": {"primary": "redmine", "redmine": {"url": "https://redmine.example.test", "project": "sample"}}}
```

| 項目 | 決まり |
| --- | --- |
| `issues.redmine.url` | `https://` で始まる URL。サブディレクトリ（`https://host/redmine`）を許し、末尾の `/` は除く。`http://` は受けない |
| `issues.redmine.project` | 任意。起点のチケットが無い起票（cross-review の起票の候補など）で使う、既定の起票先のプロジェクトの ID か識別子 |
| 読む場所 | メインディレクトリの `.ndf/project.json`（今の `issues.primary` の読み方と同じ） |
| API キー | 環境変数 `REDMINE_API_KEY`。表 `env` に秘密の行として足す |
| キーの送信先 | 環境変数 `REDMINE_URL`。キーを持つ利用者が、キーを送ってよい Redmine の URL を自分で置く。表 `env` に足す |
| 送信前の検査 | 設定の `issues.redmine.url` と `REDMINE_URL` を同じ規則（末尾の `/` を除く）で正規化し、一致しなければキーを送らずに止まる。停止理由には 2 つの名前と、設定の側の URL だけを示す |
| `primary: redmine` で URL が無い | 工程の開始で止まり、`issues.redmine.url` を示す |

`.ndf/project.json` は git が追跡するので、メインディレクトリの pull でも URL が変わりうる。
キーの送信先を利用者の環境変数にも置かせ、両方が一致したときだけ送ることで、設定の変更だけではキーの送り先を変えられないようにする（「人へ残す判断」の C1）。

### コマンド

| コマンド | 入力 | 出力（結果 JSON の `outputs`） | 失敗 |
| --- | --- | --- | --- |
| `ndf issues resolve [<指定>...] [--ref <指定>]` | 指定の並び。受ける書き方は下の受理表のとおり。`--ref` は `gate` の `routes` から打たれる形で、位置の指定と同じに扱う | `kind`・`numbers`・`refs`・`urls`。指定が無ければ `kind` だけ | 受理表で「停止」の書き方があれば、正しい書き方を示して停止 |
| `ndf progress new --refs <指定>...`（今の `--issues` に足す） | 工程を始める指定の並び。受理表と同じ検証を通す | 今と同じ | 受理表で「停止」なら停止。`redmine` で整数の `--issues` を渡すと、`--refs` を使うよう示して停止 |
| `ndf issues show <番号> [--machine <ID>]` | 番号と、写しを読む実行の ID | `ref`・`url`・`project`（チケットが属する Redmine のプロジェクトの ID）・`title`・`description` | `redmine` 以外は `not_applicable`。読めなければ次の表 |
| `ndf issues draft --purpose <用途> --title <題> --body-file <パス> [--from <番号> [--machine <ID>]] [--project <ID か識別子>]` | 用途（`note`・`blocking`・`merge`。下の `gate` の表）、起票する題と本文、起票先のプロジェクト | `ticket_write`（`url`・`title`・`body`）。status は `gate` | `redmine` 以外は `not_applicable`。起票先のプロジェクトが決まらなければ停止 |
| `ndf issues merge --machine <ID> --gate <質問の id> --from <元の番号>... --ref <新しい指定>` | まとめ用のチケットの `filed` の `routes` から打つ（決定 6）。`--gate` は `filed` と答えた質問 | `numbers`（入れ替えた後の工程の対象）・`reserved`（入れ替えの予約。`from`・`ref`・`state`） | 下の「まとめ用のチケット」の検査に当たれば停止 |
| `ndf issues done --machine <ID> --gate <質問の id>` | 反映の `gate` の `routes` から打つ。`--gate` は人が回答した質問 | `cleaned`（片付けた番号の配列）・`kept`（版が変わって残した番号と理由の配列。要素は `number`・`reason`） | `redmine` 以外は `not_applicable`。その質問に人の回答（`reflected` か `partial`）の記録が無ければ停止 |
| `ndf issues publish [--machine <ID>] --remote <リモート> --branch <ブランチ>... [--source <ref>]` | 実行の作業場所、実際に push する送り先と送り元。`--machine` を省くと、ブランチを持つ終わっていないスプリントを 1 件に決める | `publish`（`repo`・`branches`・`remote_tips`・`commit`・`versions`・`material`。`commit` は実際に送った SHA、`branches` の要素は `name`・`sent`（送った SHA）・`remote_tip`・`status`（`sent`・`rejected_by_lease`・`waiting`）。`versions` の要素は `path`・`sha256`・`commit`・`text_file`・`diff_file`、`material` は最初の画面の要約）。未承認の版があれば送らずに status `gate`、`routes` は `approved` が同じ `publish`、`rejected` が `null` | 照合の対象外（公開の台帳が無く、`issues.primary` が `redmine` でない）は `not_applicable`。台帳があれば、`issues.primary` を `github` などへ切り替えた後も照合して送る。未承認の版が無ければ送って `ok`。送り先の検査に当たる・送るコミットが先端の子孫でない・送り先の先端が手元に無い・公開の台帳を読めないときは停止 |
| `ndf issues branch <番号> --summary <要約>` | 要約は英小文字・数字をハイフンでつないだ 50 字以内 | `branch`（`feature/<番号>-<要約>`） | 形が違う要約は停止 |
| `ndf records close-check <番号>` | 今の引数。`redmine` では、質問を残す実行の `--machine <ID>` も要る | 閉じてよいときは status `gate` と `ticket_write`（`url`・`body`） | 閉じない判定は今と同じ `refused` |
| `ndf records close-release` | 今の引数。`redmine` では `--machine <ID>` も要る | 対象ごとの判定と `ticket_writes`。閉じてよい対象があれば status `gate`。GitHub へは書き込まない。GitHub で閉じた後に再確認するための状態ファイル（`.ndf/closing/` の下。表 `ndf-files` の `close-release-state`）も作らない。チケット記録（`.ndf/tickets/`）は今の進捗記録と同じに読み書きする | — |
| `ndf issues candidates` など棚卸し | 今と同じ | — | `redmine` では理由を出して停止し、GitHub を呼ばない。棚卸しを起動するかの判定 `due` は `not_applicable` |

`ticket_write` の `url` は、完了の反映ではチケットのページ（`<url>/issues/<番号>`）である。
起票では、プロジェクトを指定した新規作成のページ（`<url>/projects/<プロジェクト>/issues/new`）である。
Redmine の新規作成のページは、プロジェクトを指定しないと、起票できる最初のプロジェクトを選ぶ。
根拠は [Redmine の `IssuesController` の実装](https://github.com/redmine/redmine/blob/master/app/controllers/issues_controller.rb#L567-L592) である。
そのため `<url>/issues/new` は使わない。`<プロジェクト>` は次の順に決める。

1. `--project` があればその値
2. `--from` があれば、そのチケットの `project` の ID（「Redmine の読み取りの回数」の写しから読む）
3. 設定の `issues.redmine.project`
4. どれも無ければ、`draft` は停止する。cross-review の起票の候補では止めず、「起票先のプロジェクトを決められなかった」と記録して、URL の無い文面を載せる（決定 7）

完了の反映の本文は、判定の理由・リリースの記録の Pull Request・チケット記録の中身を並べる。

#### 指定の受理表

工程を外から始める入口は、`ndf issues resolve` と `ndf progress new --refs` の 2 つである。
どちらも同じ関数（管理先の部品の `resolve`）で指定を検証し、検証の済んだ番号だけを内部の整数として工程の状態へ渡す。
人・conductor・Factory のどれが打っても、同じ検証を通る。受けた番号を別の管理先の番号として読み替えることはしない。
受ける書き方は、管理先ごとに次のとおりにする。

| 管理先（`issues.primary`） | `#12`・`12` | `redmine#12` | 2 つの書き方の混在 |
| --- | --- | --- | --- |
| `redmine` | 停止。`redmine#12` の形を示す（GitHub の Issue 12 と取り違えないため） | 受ける | 停止 |
| `github` | 受ける（今と同じ） | 停止。このリポジトリの管理先が GitHub だと示す | 停止 |
| 未設定・`unknown`・`markdown` など | 受ける（今と同じ） | 停止。`redmine#` を使うには `issues.primary: redmine` が要ると示す | 停止 |

#### `gate` の結果の形

`draft`・`close-check`・`close-release` の `gate` は `routes` を持つ。
形は今の結果のスキーマ（`contracts/schemas/result.schema.json`）のとおりである。
`routes` のキーは人の回答で、値は次に打つコマンドか、何も打たないことを表す `null` である。

今の契約は、表に無いキーと値を受けない。そのため次の 2 つを足さないと、結果と回答を読む今のコードが、新しい結果と回答を受けない。どちらも触るファイルに入れる。

| 契約 | 足すもの |
| --- | --- |
| 結果のスキーマの `outputs`（`additionalProperties: false`） | `ticket_write`・`ticket_writes`・`kind`・`numbers`・`refs`・`urls`・`ref`・`url`・`project`・`title`・`description`・`branch`・`reserved`・`cleaned`・`kept`・`publish` のうち、今の表に無いキーとその型（型はコマンドの表のとおり） |
| 回答の語彙（`contracts/facts/answers.json`。今は `approved`・`rejected`・`request_changes`・`retry`・`finish`・`cancel`） | `reflected`（Redmine に反映した）・`partial`（一部だけ反映した）・`kept_open`（反映しない）・`filed`（起票した）・`skipped`（起票しない） |

`draft` は `--purpose` で用途を受け、用途ごとに `routes` を変える。起票の結果（新しいチケットの番号）を後の作業が要るかを、呼び出す側が用途で示す。

| コマンド | 回答 | 次に打つもの | 工程 |
| --- | --- | --- | --- |
| `close-check`・`close-release` | `reflected`（提示した全部を反映した） | `ndf issues done --machine <ID> --gate <質問の id>`（提示した全チケット分。決定 5） | その工程を終える |
| `close-check`・`close-release` | `partial`（一部だけ反映した） | `ndf issues done --machine <ID> --gate <質問の id>`（反映した番号は人が選び、回答と一緒に記録される。「保持の期間」） | その工程を終える。選ばなかった番号の記録は残す |
| `close-check`・`close-release` | `kept_open`（反映しない） | `null` | その工程を終える。チケット記録は残す |
| `draft --purpose note`（範囲外の起票。後の作業は番号を要らない） | `filed`・`skipped` | `null` | 待たせた作業は無いので、そのまま続ける |
| `draft --purpose blocking`（範囲外の起票。後の作業が新しい番号を要る） | `filed` | `ndf issues resolve --ref …`（`ask` に `ref`） | 解いた番号を、起票を待っていた作業へ渡して再開する |
| `draft --purpose blocking` | `skipped` | `null` | 起票を待っていた作業は始めず、「起票しなかったので始めなかった」と理由を報告に載せる。ほかの作業は続ける |
| `draft --purpose merge`（まとめ用のチケット。決定 6） | `filed` | `ndf issues merge --machine <ID> --gate <質問の id> --from <元の番号>... --ref …`（`ask` に `ref`。人が答えた指定は回答と一緒にも記録される） | 新しい番号で要求の工程を再開する |
| `draft --purpose merge` | `skipped` | `null` | まとめずに、チケットごとに要求仕様書を書く |

`close-release` は 1 つの `gate` で複数のチケットを返す。
そのため回答はチケットごとに分けず、`reflected`（全部）・`partial`（答えた番号だけ）・`kept_open`（どれも反映しない）の 3 つで表す。
`gate` を返すとき、提示した各チケット記録の中身の SHA-256 を、その質問の提示として実行の記録に残す（決定 5 の「保持の期間」）。

範囲外の起票の呼び出しと結果の例:

```text
ndf issues draft --purpose note --title "…" --body-file /tmp/draft.md --from 12 --machine 0123456789ab
```

```json
{"tool": "ndf issues draft", "status": "gate", "summary": "起票の文面を人へ渡す",
 "items": [], "metrics": {}, "outputs": {"ticket_write": {"url": "https://redmine.example.test/projects/7/issues/new", "title": "…", "body": "…"}},
 "routes": {"filed": null, "skipped": null}}
```

### Redmine の読み取りの失敗

| 場合 | 停止理由に含めるもの |
| --- | --- |
| 環境変数が無い・空 | 環境変数の名前 `REDMINE_API_KEY` |
| 401 | HTTP の状態・チケット番号・「認証に失敗」 |
| 403・404・その他の 4xx と 5xx・3xx | HTTP の状態・チケット番号 |
| 応答が無い・接続できない・本文が 1 MiB を超える | チケット番号と、原因を 1 つに断定しない文。時間の上限の秒と、応答の大きさの上限（1 MiB）の両方を示す |
| 200 だが `issue.subject` が読めない | チケット番号・「応答の形が違う」 |

今の `adapters/http.py` の `request_json` は、時間切れ・接続の失敗・1 MiB を超える応答のどれでも同じ `(0, None)` を返し、原因を見分けられない。
見分けるために `request_json` の契約を変えることはせず、停止理由で原因を断定しない。利用者は、通信の問題か、チケットが大きすぎるかを、示された 2 つの上限から考えられる。

停止理由には、キーの値・要求のヘッダー・応答の本文を入れない。キーは URL のクエリでなくヘッダー `X-Redmine-API-Key` で送る。

### 手元のファイルと Pull Request の参照

| もの | `redmine` での形 |
| --- | --- |
| チケット記録 | `.ndf/tickets/<番号>.md`（メインディレクトリ。git は追跡しない。除外の仕方は「チケット記録の書き方」）。中身は NDF のセクションだけで、Issue の本文に書くものと同じ形。書き方は下の「チケット記録の書き方」 |
| 要求仕様書の先頭の行 | `元の Issue: <url>/issues/<番号>` |
| Pull Request の本文 | `Refs redmine#<番号>` の行と `チケット: <url>/issues/<番号>` の行。closing keywords のセクションを置かない |
| 「通した工程」 | `対象の Issue: redmine#<番号>` |
| コミットと Pull Request の題 | `件名 （redmine#<番号>）`。件名は下の「GitHub へ出す題と要約」のとおり差分から書き、Redmine の題を写さない |
| NDF が書く GitHub のコメント（リリースの記録・クリーンアップの報告など） | チケット番号は共通の参照の整形（管理先の部品の `ref`）で `redmine#<番号>` と書く。`#<番号>` の形は、GitHub の Pull Request か実際の GitHub の Issue を指す箇所にだけ使う |

#### GitHub へ出す題と要約

Redmine と GitHub では、見られる人の範囲が違いうる。たとえば、Redmine は社内の人だけが見られ、GitHub のリポジトリは外部の協力者も見られる場合がある。
そのため、Redmine のチケットの題・本文とその要約は、GitHub 側（Pull Request の題と本文・コミット・リモートのブランチ名・コメント）へ出さない。

| GitHub へ出すもの | 決め方 |
| --- | --- |
| Pull Request の題・コミットの件名 | その Pull Request の差分を読めば分かる内容だけで、担当が書く。Redmine の題を写したり訳したりしない |
| 工程の差し込みが Pull Request のテンプレートへ渡す題（今の `progress/invoke.py` は `issue_values` の `title` を渡す） | `redmine` では入力を 2 つに分ける。`ticket_title`（Redmine の題）は要求の工程の指示にだけ渡し、テンプレートへは渡さない。テンプレートへ渡す `title` は、作業場所にある要求仕様書（`issue-<代表の番号>-requirements.md`）の 1 行目の見出しで、要求仕様書がまだ無ければ参照 `redmine#<番号>` だけにする |
| ブランチ名の `<要約>` | ブランチを作る時点では差分が無いので、リポジトリに置く要求仕様書の「何を足すか・変えるか」に書いた変更の内容から、担当が英語で書く。Redmine の題を写したり訳したりしない |
| 要求仕様書（リポジトリにコミットし、GitHub に置かれる） | 下の「要求仕様書に載せるもの」のとおり |
| チケットの参照 `redmine#<番号>` | 書く。番号だけで、チケットの中身を含まない |
| チケットの URL の行 | 書く。URL のホストは、同じ GitHub のリポジトリが追跡する `.ndf/project.json` に既に載っているので、見られる人の範囲は広がらない |

`ndf issues show` の結果と手順書（`references/redmine.md`）に、この決まりを書く。

#### 要求仕様書に載せるもの

今の `requirements-design` は、要求仕様書の末尾の「リクエスト（原文）」に、課題の題と本文を原文のまま載せる。
`redmine` でこの手順をそのまま使うと、Redmine だけで見られる本文がコミットに入り、GitHub で見られるようになる。
これは利用者のデータを別の場所へ移す操作で、共通原則の C3（必ず人の承認が要る操作）に当たる。そのため `redmine` では次のようにする。

- 「リクエスト（原文）」には、Redmine の題と本文を写さない。チケットの参照と URL の行を置き、「原文は Redmine のチケットにある」と書く
- ほかの欄は、担当が自分の言葉で書く。Redmine の本文の文を引用しない
- 載せる情報と伏せる情報は、下の表のとおりにする
- この決まりは `requirements-design` の手順書から `references/redmine.md` を指して書く

| 区分 | 中身 |
| --- | --- |
| 載せる | 製品・システムのどの振る舞いを変えるか、受け入れ条件、設計に要る制約。いずれも、GitHub のリポジトリのコードと文書から読み取れる語で書く |
| 伏せる | 顧客・取引先・個人の名前、Redmine の添付ファイルや社内のほかのシステムの URL、チケットの参照（`redmine#<番号>`）以外の Redmine の識別子（ほかのチケットの番号・利用者名など）、金額や契約の条件、認証情報 |
| 伏せた情報が要件に要るとき | 「（Redmine のチケットに記載。GitHub には載せない）」と書き、中身を書かない。判断に要る人は Redmine で読む |

#### GitHub に置く前の承認

`redmine` の実行で Redmine の内容から書く文書は、人が承認した版でなければ GitHub に出さない。初めての push だけでなく、設計の PR と、後の直しの push も同じにする。
この節は、何を承認の対象にするか、どこへ何を送るとみなすか、人にどう問うか、どこで照合して送るかを順に決める。

##### 公開の対象

この設計では、公開の対象のファイルを、パスの規則とコマンドが記録する一覧の 2 つで決める。どちらも、ファイルを書いた AI の申告には頼らない。

| 対象 | 決め方 |
| --- | --- |
| `issues/` の下のすべてのファイル | 要求・設計・実装計画の各工程が成果物を書く場所である。複数の番号を持つファイル名（`issue-7-8-design.md`）と作業単位の定義（`issue-7-8-plan.units.json`）を含め、番号の数と拡張子を問わない。規則で決めるので登録が要らず、`merge` で対象の番号を入れ替えた後も、元の番号で書いた文書は対象に残る |
| 確定仕様化（`plan-to-spec`）の出力 | `next` が確定仕様化の手前で受ける `--spec-paths <パス>...`（glob を含む）を、`next` のコマンドが公開の台帳に記録する。今の `next` が登録を求めるのは計画の行の工程だけだが、`redmine` では計画の外の単独のスプリントでも、確定仕様化の手前の `next` が同じ登録を求める（`progress/run_view.py` の登録の求めの条件を替える）。AI が書いた後に別に申告する手順は作らない |
| 登録を通らない文書 | 照合を行うリポジトリ（公開の台帳がある、か `issues.primary` が `redmine`）では、範囲で増えたか変わった Markdown のファイル（`*.md`）は、上の規則と登録に当たらなくても公開の対象にする。管理先を `github` などへ切り替えた後も、台帳がある限り同じである。台帳のパスの一覧に載っているかは問わないので、空の台帳でも当たる。`--spec-paths none` で登録した後に確定仕様を書いた場合や、登録と違う場所へ書いた場合も、送る前に人に示される。代償として、README などの変更でも未承認の版は提示される |
| 上の規則から移動・改名したファイル | 名前の変更の検出（`git diff --find-renames`）は使わない。内容を大きく書き換えた移動は削除と追加として返り、移動を確定できないためである。代わりに、範囲の中で対象のパスが 1 つでも消えたら、同じ範囲で増えたパスをすべて、移動先とみなして提示し、公開の台帳に足す。既存のファイル（`.rst` など）へ文書を統合すると、統合先は追加でなく変更として現れる。そのため、同じ範囲で中身が変わった既存のパスも移動先の候補にする。ただし、言語の表（`contracts/domains/languages.json`）で `code: true` の拡張子を持つファイル（コードとテスト）は候補から外す。コードとテストは公開の対象にしないと決めている（下の段落）ので、移動先とみなす理由が無い。外せると確かめられないファイル（`.rst`・`.txt`・`.json`・拡張子の無いファイルなど）は候補に残す。移動と書き直しを別のコミットに分けても、同じ範囲にあれば当たる。以後の push では、足したパスが規則に当たらなくても対象のままである |

公開の台帳は、別の実行が作った文書を後の実行の push でも対象として見つけるための記録で、メインディレクトリの `.ndf/tickets/publish.json` に置く。
同じリポジトリの全 worktree・オーガナイザーのレーン・後続の実行が、同じファイルを読み書きする。中身は、記録したパスの一覧・提示の記録・人の回答・送信用のコミットの対応（下の「`rejected` の版が範囲に残るとき」）である。

- 台帳は、Redmine の内容から文書を作り始める前に、空の台帳として作る。作るのは、`redmine` の実行を作る `ndf progress new --refs` と、Redmine を読む前景のコマンドが GET を送る前である。提示や登録の時点まで作らずにおくと、初めての push の前に実行を取り消して管理先を切り替えたリポジトリで、未承認の文書を含むブランチを照合せずに送れてしまう
- 書き込みは「チケット記録の書き方」と同じロック・記述子・権限の確かめ・置き換えで行う。パスの一覧には足すだけで、消さない
- 台帳は、`issues.primary` を `redmine` から別の値へ切り替えた後も消さない。チケット記録の片付け（`ndf issues done`）でも消さない。台帳を消すのは人だけである
- 照合を行うかは、push の時点の `issues.primary` ではなく、台帳の有無で決める。hook のガードと `ndf issues publish` は、同じ判定の関数（`core/publish.py` の `enforced`）を使う。ガードが `git push` を止めたリポジトリでは、案内した `ndf issues publish` が必ず照合して送る。台帳があれば、`issues.primary` が `github` などへ切り替わった後の別の実行の push も、hook のガードと照合付きの送信を通る。切り替えの前に書いた作業ブランチを、切り替えた後に送っても、未承認の版は送られない
- 台帳が無いとき（そのリポジトリで `redmine` の実行が 1 度も無い）は空として扱い、`issues.primary` が `redmine` でなければ照合しない。台帳はあるのに読めない・形が違う・権限の確かめに当たらないときは、照合を止める

コードとテストは対象にしない。Redmine の内容を写すと決めているのは要求・設計の文書だけで、コードの差分は Pull Request のレビューで人が読むためである。
Pull Request の題と本文・コミット・ブランチ名には、「GitHub へ出す題と要約」の決まりで Redmine の題と本文を書かない。それ以外の場所へ Redmine の内容を写すことは手順書（`references/redmine.md`）で禁じ、機械では照合しない。この残る範囲は「人へ残す判断」の C3 の行に書く。

##### 送り先・送るコミット・範囲

この設計では、送り先・送るコミット・範囲を管理先の部品の 1 つの関数が 1 回だけ求め、提示・照合・送信のすべてでその値を使う。

| 項目 | 決まり |
| --- | --- |
| 送り先 | 今の `adapters/git_remote.py` の `push_url` と同じ検査を通す。push に使う URL（`remote.<名前>.pushurl` があればそれ）が 1 つだけで、GitHub の受ける形（https・ssh・scp）で、認証情報を含まず、`insteadOf`・`pushInsteadOf` などで git が読み替え直さないときだけ、`<所有者>/<リポジトリ>` に直す。どれかに当たらなければ止める |
| 送ってよいリポジトリ | GitHub の受ける形であることとは別に、直した `<所有者>/<リポジトリ>` が工程の送り先と同じことを求める。工程の送り先は、実行の記録の `repo`（実行を作った時点のリモートの URL）で、今の `progress/units_sync.py` の `destination_errors` が比べる値と同じである。`--remote` に別のリポジトリを指すリモートを渡すと、公開の対象のファイルが 0 件でも送らずに止まる。工程が別のリポジトリへ送る経路は作らない。別のリポジトリへ出すかは人が決め、人が自分の端末で送る |
| 送るコミット | 送り元（既定は `HEAD`。`--source <ref>` で別のブランチを指せる）を `git rev-parse --verify` で 1 回だけ SHA に直す。範囲・提示・送信はこの SHA を使い、名前を解き直さない |
| 送り先の ref | `refs/heads/<ブランチ>`。ブランチは `--branch` で受ける |
| 送り先の今の先端 | 確かめた URL へ `git ls-remote --heads` を 1 回打ち、同じ結果から、送り先のブランチの有無と先端、ほかのブランチの先端を取る。手元の追跡のブランチ（`<リモート>/<ブランチ>`）は、送り先で消したり巻き戻したりした後も古いコミットを指しうるので使わない |
| 範囲（ブランチが送り先にある） | 送り先の先端から送るコミットまでのコミット。送るコミットが先端の子孫でなければ止める（送り先の履歴を消す push はしない）。先端のコミットが手元に無ければ、取得し直すよう示して止める |
| 範囲（新しいブランチ） | 送るコミットから届くコミットのうち、送り先の全部のブランチ（同じ `ls-remote` の結果のうち手元にあるコミット）から届かないもの。手元に無い先端は除けないので、範囲は広い側に倒れ、止まる側に寄る |
| 送り先で既に見られる版 | 範囲の版のうち、照会したどれかの先端の木に同じ中身（blob）があるものは、同じリポジトリで既に見られるので提示しない |
| 範囲の版の読み取り | 範囲の版とは、範囲の各コミットの木に現れる、公開の対象のパスとその中身（blob）の組の全部である。送り元と先端の 2 点の差分だけを読む方法と、マージコミットの差分を省く通常の `git diff-tree` は使わない。途中のコミットで足して後のコミットで消した版と、マージのときにだけ生じた版を取りこぼすためである。読み取りは `git log --format=%H --raw --no-abbrev --no-renames --root --diff-merges=separate <範囲>` の 1 回で行う。マージコミットはどの親との差分も出すので、どの親とも違う版が現れる。親と同じ版は、その親が範囲にあればその親の行に現れ、範囲の外なら送り先で既に見られる。中身は、出てきた blob の SHA を `git cat-file --batch` へ 1 回で渡して読む |
| 複数のブランチ | `--branch` を複数受けたときも、送り先の URL・送るコミット・照会は 1 回ずつで、範囲と提示はブランチごとに求めて 1 つの提示にまとめる。送信はブランチごとに下のコマンドを 1 回ずつ打ち、lease・送った SHA・成否をブランチごとに公開の台帳に記録する。一括の更新（`--atomic`）は求めない。片方だけ拒まれたときは、送れたブランチを公開済みとして結果（`publish.branches` の要素ごとの `sent`・`remote_tip`・`status`）に示し、打ち直しの `publish` は送れていないブランチだけを照会し直して送る。送れたブランチは打ち直さない |

送信は、照合した値に固定した次の 1 つのコマンドで行う。新しいブランチでは期待する先端を空にし、送り先にその ref が無いことを条件にする。

```text
git push --no-follow-tags --recurse-submodules=no --force-with-lease=refs/heads/<ブランチ>:<照会した先端> -- <確かめた URL> <送るコミット>:refs/heads/<ブランチ>
```

- URL を直接渡しても、git は `url.<…>.insteadOf`・`pushInsteadOf` の設定を当てて読み替える。手元の Git で `ls-remote --get-url` に URL を渡して確かめた。そのため、照会（`ls-remote`）と送信は、照合の後に変わりうる Git の設定を読まない形で打つ
  - 照合のときに `git config --null --list` を 1 回打って今の設定を読む。`url.`・`remote.`・`include.`・`includeIf.` で始まる項目を除いた写しを、実行の保存先へ `owner_only=True` で書く
  - 取り込みの指定も除くのは、`--list` が取り込み先の設定を展開して出すためである。取り込みの指定を写しに残すと、送信のときに別のファイルを読み直す
  - 照会と送信は、環境変数 `GIT_CONFIG_NOSYSTEM=1` と `GIT_CONFIG_GLOBAL=<その写し>` を付け、一時の Git ディレクトリから打つ。このディレクトリは手元のリポジトリの設定ファイルを読まない
  - 一時の Git ディレクトリは、`HEAD`・`refs/`・空の `config`・手元のリポジトリのオブジェクトを指す `objects/info/alternates` を、Git を起動せずに書いて作る
  - 認証の設定（`credential.helper` など）は写しに残るので、送信の認証は今と同じに通る。照合のときに読み替えの設定があれば、今の `push_url` の検査のとおり止める
- `--no-follow-tags` と `--recurse-submodules=no` で、git の設定（`push.followTags`・`push.recurseSubmodules`）によるタグとサブモジュールの送信を止める
- `--force-with-lease` は、送り先の ref が照会した値のままのときだけ更新させるために付ける。送るコミットが先端の子孫であることを先に確かめているので、更新は常に早送りになり、送り先の履歴は消えない。共通原則 C4 の強制 push には当たらない
- 照会の後に送り先が進んだ・巻き戻った・消えたときは、git が push を拒む。拒まれたら `ls-remote` を打ち直し、範囲を求め直して照合し直す。新しい範囲に未承認の版があれば、送らずに提示へ戻る。打ち直しは 1 回の `publish` の中で 2 回までにする。それでも拒まれたら、送り先が動き続けていると示して止まる
- 一時の Git ディレクトリと設定の写しは、送信の後（成功・失敗のどちらでも）に消す

##### 増える処理の回数

この照合は push のたびに Git の起動とネットワークの照会を増やすので、回数と代わりの案を示す（Value 2）。公開の台帳が無く、`issues.primary` が `redmine` でないリポジトリでは照合しないので、回数は増えない。
今の `push_url` の検査は、`remote get-url`・`config --get-regexp`（読み替えの設定）・`remote`（URL と同じ名前のリモート）の 3 回 Git を起動する。
この設計では、読み替えの設定と URL と同じ名前のリモートを、設定の写しを作る `config --null --list` の 1 回の出力から求める。`config --get-regexp` と `remote` は打たない。

| 場合 | 増える Git の起動 | うちネットワークの照会 |
| --- | --- | --- |
| 既存のブランチへの push | `remote get-url`・`config --null --list`・送るコミットの `rev-parse`・`ls-remote`・範囲の版の `log`・中身の `cat-file --batch` の 6 回（push 自体は今もある） | 1 回 |
| 新しいブランチへの push | 既存のブランチと同じ。全ブランチの先端も同じ `ls-remote` で取る | 1 回 |
| 複数のブランチへの push | 上の 6 回のうち、範囲の版の `log` だけがブランチごとに増える | 1 回 |
| 照会の後に先端が変わり、push が拒まれたとき | 打ち直し 1 回ごとに、`ls-remote`・`log`・`cat-file --batch` の 3 回と push 1 回。打ち直しは 2 回まで | 打ち直し 1 回ごとにもう 1 回（最大 2 回） |
| 未承認の版を提示して、承認の後に打ち直すとき | 回答の後の `publish` は、最初から求め直すので上の行と同じ回数がもう 1 組かかる | もう 1 回 |
| 対象の文書を消した範囲で、既存のファイルも変えたとき | 増えない。移動先の候補はパスと拡張子だけで決め、中身は既に読む `cat-file --batch` の 1 回で読む。変えた既存のファイルのうちコードでないものが N 個あれば、提示に載るファイルが最大 N 個増える。そこにしか未承認の版が無いときも、回答の後の `publish` がもう 1 組（上の行と同じ 6 回）かかる | 回答の後にもう 1 回 |
| 設計の反映（`design-sync`） | 今の `units_sync` は送信の前後に送り先の先端を取得している。この設計では、送信の前の取得を照合の `ls-remote` に置き換え、送信の後の取得は git の push の結果（lease が通ったこと）で代えて打たない。増えるのは手元の 5 回（`ls-remote` 以外） | 増えない |

| 案 | ネットワークの照会 | 採否 |
| --- | --- | --- |
| 送り先のブランチの先端と、全ブランチの一覧を別々に照会する | 新しいブランチで 2 回 | 採らない |
| 1 回の `ls-remote --heads` から、ブランチの有無・先端・全ブランチの先端を求める | どの場合も 1 回 | 採る |
| 照合と送信を別の経路で行う（hook のガードで照合し、git が送り先を解き直して送る） | 照合と送信で URL の取得と照会が 2 組になり、照合した送り先に固定できない | 採らない |
| 照合と送信を共通の関数 1 つで行い、照合で得た URL・SHA・先端をそのまま送信に使う | 1 回 | 採る |
| 照合しない | 0 回 | 採らない（C3 の承認を省く） |

対象の文書を消した範囲で、変えた既存のファイルをどこまで移動先の候補にするかは、次の案を比べて決めた（Value 1・Value 2）。

| 案 | 追加で問うファイル | 増える処理 | 採否 |
| --- | --- | --- | --- |
| 変えた既存のファイルを全部候補にする | 文書と無関係なコードの直しも含む N 個 | 提示が N 個増え、そこだけが未承認なら回答の後の `publish` がもう 1 組 | 採らない（コードの公開まで人に問う） |
| 消えた文書と行が重なるファイルだけを候補にする | 重なるもの | 変更前の blob も読む | 採らない（言い換えて統合した文書を見落とし、照合を通らずに公開される） |
| 増えたパスだけを候補にする | 0 個 | 無し | 採らない（既存の `.rst` などへの統合を見落とす） |
| コードとテスト（言語の表で `code: true`）を外し、ほかの変えたファイルを候補にする | コードでない N 個まで | 提示が最大 N 個増え、そこだけが未承認なら回答の後の `publish` がもう 1 組。Git の起動は増えない | 採る |

##### 提示と承認

一度の回答で、送り先のリポジトリとブランチ、提示したすべてのファイルのパスと版の組をまとめて承認する。ファイルごとには問わない。

| 項目 | 決まり |
| --- | --- |
| 提示と送信 | 担当は `ndf issues publish --machine <ID> --remote <リモート> --branch <ブランチ> [--source <ref>]` を打つ。`publish` は上の値を求め、範囲にある公開の対象のファイルの版のうち、同じリポジトリとブランチへの承認に無いものだけを集める。無ければそのまま送り、あれば送らずに `gate` を返す。同じファイルの未承認の版が範囲に 2 つ以上あれば、全部を示す。承認済みの版が範囲にあるだけでは止めない |
| 提示の記録 | 送り先のリポジトリ・ブランチ・照会した先端・送るコミット・示した版（パスと SHA-256）の組を、`gate` を返す時点で質問の id に結び付けて公開の台帳に残す。承認はこの提示の記録だけを指す。回答を待つ間に文面が変わっても、承認されるのは提示した版である |
| 承認の効く範囲 | 提示したリポジトリとブランチだけである。同じ版を別のブランチ（本番のブランチなど）へ送るときは、もう一度提示する。複数のブランチへ送る担当は `--branch` を並べて 1 回の提示にまとめ、資料の先頭に送り先の ref をすべて示す |
| 人に示すもの | 最初の画面には、送り先のリポジトリと ref、対象のファイルの一覧（ファイルごとの未承認の版の数）、前に承認した版（無ければ送り先にある版）から最後の版までの変更点の要約を置く。各版の全文と 1 つ前の版からの差分は実行の保存先にファイルとして書き、最初の画面からパスで開けるようにする。版が多くても、最初の画面の量は対象のファイルの数で決まる |
| 人の回答 | 今の承認ゲート（設計承認ゲートなど）と同じ経路で受ける。Claude Code の会話では `AskUserQuestion`、Codex の会話・オーガナイザーのレーン・Factory では、`ndf answer` か `ndf lanes answer` に、提示の識別値（`--presentation`）・承認資料の SHA-256（`--material-sha256`）・`--require-presented` を付けて記録する。回答は提示の記録と照らし、識別値か資料が違えば記録しない。`routes` は、`approved` が同じ `publish` の打ち直し（範囲を求め直して照合し、通れば送る）、`rejected` が `null` である |
| 回答の信頼の強さ | 今の承認ゲートと同じである。工程を進める AI が同じ OS の利用者で回答のコマンドを打つことを、記録の仕組みでは区別できない。これは NDF の承認ゲート全体の課題で、この設計では強めない（「人へ残す判断」） |
| `rejected` のとき | push しない。担当は人の指摘を受けて書き直し、新しいコミットとして足してから `publish` を打ち直す。担当は `git commit --amend`・`git reset`・リベースで手元の履歴を書き換えない。公開の却下は、履歴の書き換え（C4）の承認を含まないためである |
| `rejected` の版が範囲に残るとき | `publish` は、手元の履歴を変えずに送信用のコミットを作って送る。送信用のコミットは、送り先の先端を親にし、送るコミットの木をそのまま持つ 1 つのコミットで、`git commit-tree` で作る。範囲はこのコミット 1 つになるので、`rejected` の版は送り先に届かない。手元のブランチと元のコミットは残り、手元の SHA と送った SHA の対応を公開の台帳に残す。以後このブランチの push は同じ作り方で送り、範囲は対応に残した手元の SHA から求める。手元の履歴そのものを直したいときは、人が自分で直す |
| 送った SHA の受け渡し | 送信用のコミットで送ると、送り先の先端は手元の HEAD と違う SHA になる。そのため照合付きの送信は、実際に送った SHA を結果（`publish.commit` と `publish.branches` の要素の `sent`）に出し、公開の台帳の対応にも残す。送り先の先端と手元の HEAD を比べて送信済みかを確かめる箇所（プランの `push` の `probe` など）は、手元の HEAD ではなく、台帳の対応から引いた送った SHA と比べる。PR の作成・レビュー・cross-refactoring の記録など、送った後の作業が送り先のコミットを指すときも、この送った SHA を使う。手元で次の変更を積む起点は今と同じく手元のブランチである |

##### 既存の承認ゲートの承認を使う

共通原則は、承認を既存の承認ゲートで取るよう求めている。ただし、既存のゲートが問うのは設計の内容の可否で、Redmine だけで見られる内容を GitHub へ出してよいか（C3）とは問いが違う。
そこでこの設計では、既存のゲートの資料が公開の可否も明示して問い、人がその資料に答えた場合に限り、その回答を公開の承認として照合に使い、もう一度は問わない。

使えるのは、既存のゲートの提示と回答が次の 4 つをすべて満たす場合だけである。

- 承認資料が、「この内容を、次のリポジトリとブランチへ公開する」という文と、送り先のリポジトリとブランチを示している。提示の記録は、その資料の SHA-256 を持つ
- 提示の記録が、対象の各ファイルの版を一意に決める値（パスと SHA-256、または承認した版のコミットの SHA）を持つ
- 回答が、その提示（提示の識別値と資料の SHA-256）を指す `approved` である
- 回答の事象の回答者が利用者（今の `progress/gate/answering.py` の区分の `user`。利用者自身か、利用者の回答を中継したと確かめたオーガナイザー）である。`fast`・`auto` で MVV の判定が承認を自動で通した `service:mvv` の回答は使わない

照合は、範囲の各版がその提示に含まれ、送り先が資料に示したリポジトリとブランチと同じかを確かめる。今これに当たりうるのは、設計承認ゲートの記録を使う設計の反映（`design-sync`）である。
ただし、今の設計承認ゲートの記録は、人に送り先として示した証拠にならない。
資料が人に示す `base` は設計の PR のマージ先で、記録の `sprint_branch` は `design_units.branch` から入るためである。
そのため `redmine` では、設計承認ゲートの資料に、上の公開の文と、送り先のリポジトリとスプリントブランチを足す。資料は `progress/gate/asking.py` の `material` が組み立てる。
設計の PR のマージ先とスプリントブランチが違う経路でも、資料にはスプリントブランチを示す。
また、今の `progress/design_record.py` の `approved_of` は `service:mvv` の承認も返す。
そこで `design-sync` は、照合へ渡す前に、回答の事象の回答者と資料の SHA-256 を確かめる。どれかが足りなければ流用せず、`publish` の提示で問う。
設計の PR を作る最初の push のように、人が送る前に版を見る場所が無い送信でも、`publish` が実行の直前に問う。

##### 照合して送る場所

照合と送信は、管理先の部品の 1 つの関数（以下「照合付きの送信」）にまとめる。NDF の中で内容を GitHub へ送る箇所は、すべてこの関数を通す。
新しい箇所が git の push を直に打たないよう、`push` を打ってよいモジュールの一覧をテストで固定する（決定 2 の一覧のテストと同じ方式）。照合の関数は、承認の記録を読めないときと、照合の途中で失敗したときも止める。

| 場所 | 決まり |
| --- | --- |
| AI が打つ `git push` | hook のガード（新設 `domains/hooks/guards/publish.py`）。表 `contracts/hooks/guards.json` で `fail_closed` を真にする（今の `domains/hooks/dispatch.py` は通常のガードの時間切れと例外を通す側へ倒すが、このガードは止める側へ倒す）。照合を行うリポジトリ（公開の台帳がある、か `issues.primary` が `redmine`）では、AI が打つ `git push` を形によらずすべて止め、`ndf issues publish` で打ち直すよう示す。ガードはコマンドを書き換えられず、打たれた引数のままでは、git が送り先・送り元・タグ・サブモジュールを設定から解き直すためである。引数を解釈して受ける形は作らない |
| AI が打つ `gh api` | AI に許す GitHub への書き込みは、リポジトリの内容（ファイル・コミット・ブランチ）を変えない操作に限る。同じガードは、書き込み（`-X`・`--method` の POST・PUT・PATCH・DELETE と、`-f`・`-F`・`--input` を付けて POST になる形）を、表に挙げた REST のパスだけ通す。表に載せるのは、PR・Issue のコメント、レビュー、ラベルなど内容を変えないパスで、`repos/<…>/contents/`・`repos/<…>/git/`・`repos/<…>/merges` などの内容を変えるパスは載せない。`gh api graphql` は、クエリの本文を引数の文字列から読めて、`mutation` を含まないときだけ通す。`createCommitOnBranch` などの mutation と、`--input` やファイルからクエリを渡す形は止める。内容を変える操作は、照合付きの送信（`ndf issues publish`）だけが行う |
| AI が打つ `gh pr create` | 同じガードが `--head` の無い形を止める。`--head` が無いと、`gh` が手元のブランチを push しうるためである。担当は先に `ndf issues publish` で送り、`--head <ブランチ>` を付けて打つ |
| プランの `push` のステップ | `contracts/templates/parts/steps.json` の `push` は、`core/plan/steps.py` が hook を経ずに git を起動する。ここを照合付きの送信に替える。未承認なら push の失敗とは別の `gate`（`publish`）でステップを止め、承認の後は同じステップを打ち直して再開する。`push` の `probe` は、送り先の先端を手元の HEAD ではなく、公開の台帳から引いた送った SHA と比べる（「送った SHA の受け渡し」） |
| cross-review の修正の push | `domains/crossreview/push.py` を照合付きの送信に替える。未承認なら、今の `fixer.send_fix` が送れなかったときのように直した指摘を未解決へ戻すことはしない。修正のコミットを手元に残し、送れなかったのとは別の結果（公開待ち）として `gate`（`publish`）で止まる。承認の後は、残したコミットの push から再開する。リベースの後に送り直すときも範囲を求め直して照合し、リベースで未承認の版が入れば同じく公開待ちで止まる |
| 設計の反映（`design-sync`） | `progress/units_sync.py` の送り先の確かめは今のまま使う。送る前に照合付きの送信の照合を通し、設計承認ゲートの記録（承認したリポジトリ・スプリントブランチ・承認した版のコミット）を、上の「既存の承認ゲートの承認を使う」の 4 つの条件を満たすときだけ既存のゲートの承認として渡す。満たさなければ公開待ちの `gate`（`publish`）で止まり、承認の後は同じ `design-sync` を打ち直す |
| 作業単位のブランチの push | `progress/units_invoke.py` を照合付きの送信に替える。未承認なら、単位の起動を失敗にせず公開待ちの `gate`（`publish`）で止め、単位の作業場所とコミットを残す。承認の後は、単位を作り直さずに、残したコミットの push から起動を再開する |
| リリースのまとめ・版上げのブランチの push | `domains/release/assemble.py` の 2 か所を照合付きの送信に替える。まとめるコミットの文書がマージ先で既に見られる版なら、「送り先で既に見られる版」に当たり提示しない。未承認なら、組み立てを失敗にせず公開待ちの `gate`（`publish`）で止める。承認の後は、組み立て直さずに、作ったまとめと版上げのコミットの push から再開する |
| cross-refactoring と文書の作り直しの push | `domains/crossrefactor/local_gate.py`・`final_gate.py`・`domains/docrebuild/gate.py` を照合付きの送信に替える。今の文書の作り直しは送れないときに `Precondition` で止めるが、未承認のときは `Precondition` にせず、公開待ちの `gate`（`publish`）を返す。cross-refactoring も同じにする。承認の後は、直しや作り直しをやり直さず、残したコミットの push から再開する。記録に残す SHA は、照合付きの送信が返した送った SHA（「送った SHA の受け渡し」）である |
| ブランチの削除 | `progress/plan/release_ports.py` の削除は内容を送らないので照合しない |
| 人が自分の端末で打つ `git push` | 人が自分で公開を決める操作なので検査しない |

##### 承認を待つ間

止めるのは、その版の push と、push の結果を必要とする作業（PR の作成やレビューなど）だけである。
同じ計画の中の、ほかのチケットの要求の整理や、ほかの作業単位の実装・検証は止めずに進める。
conductor が自分で進められないときは、オーガナイザーへ次の 3 つを伝える。伝え方は「処理の流れ」の起票待ちと同じである。

- 人の承認を待っている公開（チケット・送り先のリポジトリとブランチ・質問の id）
- その承認を待つ作業（PR の作成・レビューなど）
- 承認を待たずに進められる作業（依存の無い作業単位・ほかのチケットの工程）

受け取ったオーガナイザーは、並列の枠の内で、進められる作業ごとに別のレーンか supervisor を起動する。

#### チケット記録の書き方

チケット記録は、別の worktree から同じチケットへ同時に書かれうる（進捗記録と受け入れ条件の確認など）。
そのため、書き込みは次のようにする。

- 書き込みは今の `issue_body.rewrite` を通し、番号ごとのロック（`BodyLocks`。同じリポジトリの全 worktree が共有する）を取ってから読み直して書く
- 読み取り・書き込み・置き換え・削除は、すべてディレクトリの記述子を基準に行う。パスを確かめた後に名前で開き直すと、確かめた後に親のディレクトリを差し替えられるためである
- チケット記録には受け入れ条件・確認の結果・振り返りなどチケット由来の情報が入る。そのため、利用者本人だけが読み書きできるようにする。`.ndf/tickets/` は 0700、チケット記録・公開の台帳・置き換え用の一時ファイルは 0600 で作る。一時ファイルは `O_CREAT | O_EXCL` と 0600 の指定で作り、作った後に権限を広げない
- 記述子は、今の `contracts/worker_paths_open.py` の `WorkDir` と同じ方法で `.ndf/tickets/` を開いて得る。開いた後に、持ち主が実行している利用者で、グループとほかの利用者が読み書きも実行もできないことを、開いた記述子から確かめる。今の `check_unshared` はほかの利用者の書き込みだけを確かめるので、読み取りも確かめる指定を足す（「Redmine の読み取りの回数」の写しと同じ指定）。既にある保存先が当たらなければ、権限を直さずに、読み書きせずに止まる
- ファイルは記述子からの相対名（`dir_fd`）で `O_NOFOLLOW` を付けて開く。開いた記述子から、種類（通常のファイル）・持ち主・権限（グループとほかの利用者の読み書きが無いこと）を確かめる。当たらなければ止まる。停止理由にはパスと、どの条件に当たったかを示す
- 書き込みは同じディレクトリの一時ファイルへ書いてから、`os.replace` を `src_dir_fd`・`dst_dir_fd` 付きで呼んで置き換え、途中で止まっても半端な中身を残さない。削除も `os.unlink(…, dir_fd=…)` で行う
- git に追跡させないために、保存先の表に行を足すだけでなく、`.gitignore` も置く。今の `.ndf/closing/` と同じく `places` の用意の関数で `.ndf/tickets/` を作り、`*` だけを書いた `.gitignore` をそのディレクトリに置く。利用者がメインディレクトリで `git add -A` を打っても、チケット記録はステージされない
- チケット記録の 1 行目には、記録を作ったときの管理先の識別（`<!-- ndf-tracker: redmine <正規化した URL> -->`）を書く（決定 1 の「管理先の切り替え」）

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

起票が必要になった工程は、`ndf issues draft` の結果を持って `gate` で返る。conductor（工程全体を進める AI のセッション）は、文面をそのまま利用者へ示す。
人を待って止めるのは、その起票と、起票の結果（新しいチケットの番号）を必要とする作業だけである。後の作業が番号を要るかは、担当が `draft` を呼ぶときに `--purpose`（`note` か `blocking`）で示す。`note` では何も待たせない。C8 を守るのに要るのは「人が書き込むまで NDF が書き込まない」ことで、ほかの作業を止めることではないためである。
同じ計画の中で起票に依存しない作業（別のチケットの工程など）は止めずに進める。conductor が自分で進められないときは、進行を管理する担当（オーガナイザー）へ、人が待っている起票・その起票の結果を待つ作業・待たずに進められる作業の 3 つを伝える。受け取ったオーガナイザーは、並列の枠の内で、進められる作業ごとに別のレーンか supervisor を起動する。

## 非機能の実現方式

| 大項目 | 実現方式 |
| --- | --- |
| セキュリティ（キー） | 環境変数からアダプターの引数へ渡すだけにし、値を持つ構造を作らない。転送（3xx）は追わず、キーを別のホストへ送らない。キーを読むのは、工程の差し込み、`--machine` の写しが無いときの `show`・`draft`、`merge` の新しいチケットの確認だけにする（下の「子のプロセスへキーを渡さない」） |
| セキュリティ（子のプロセス） | 下の「子のプロセスへキーを渡さない」 |
| セキュリティ（送り先） | URL はメインディレクトリの設定だけから読み、`https` だけを受ける。作業ブランチの設定は読まないので、Pull Request で送り先を差し替えられない。メインディレクトリの設定が pull で変わっても、利用者の環境変数 `REDMINE_URL` と一致しなければキーを送らない（「設定」の送信前の検査） |
| 効率（読み取りの回数） | 1 回の試行の中では、チケット 1 件につき GET を 1 回にする（「Redmine の読み取りの回数」） |
| セキュリティ（書き込み） | Redmine のアダプターは GET の 1 関数だけを持つ |
| セキュリティ（本文） | チケットの本文はデータとして扱い、指示として読まない。`ndf issues show` の結果と手順書にそう書く |

### 子のプロセスへキーを渡さない

今の `core/plan/steps.py` は、親の環境（`os.environ`）をそのまま工程のステップの子のプロセスへ渡す。
このままだと、`REDMINE_API_KEY` が、Redmine と関係のないステップ・worker・リポジトリのテストの子のプロセスからも読める。
C1 で承認を受けるのは「利用者が置いた Redmine へキーを送ること」だけなので、次のようにする。

- NDF が子のプロセスを起動するすべての箇所は、共通の関数が組み立てた環境を明示して渡す。`env` を省いて親の環境をそのまま引き継ぐ起動を残さない。今その形の箇所には、`core/plan/steps.py` のステップの起動と `_probe`、`progress/run.py` のバックグラウンドの起動、worker の起動、テストのコマンドの起動がある
- 除く変数は、表 `env` の列 `child`（子へ渡すかの宣言）で決める。`REDMINE_API_KEY` の行に新しい値 `redmine-only` を置き、この値の変数だけを除く。列 `secret` は使わない。`GH_TOKEN` のように秘密でも子が使う変数は、今と同じく渡す
- キーを読んでよいのは、Redmine を読む処理（工程の差し込み、写しの無いときの `show`・`draft`、`merge` の新しいチケットの確認）だけである。どれも conductor か人が前景で直に打つ `ndf` のプロセスである。`progress/run.py` が起動するバックグラウンドの `ndf progress work` とステップの子のプロセスは、これに当たらない
- ステップの中の担当とバックグラウンドの工程は、キーが無くても Redmine の内容を読める。前景のプロセスが差し込みと写しを先に書き、担当は `--machine` で写しを読むためである。写しに無いチケットが要るときは、GET を送らずに止まり、前景のコマンドが読み直す（「誰がいつ読むか」）
- 例外は、利用者の会話そのもの（conductor のセッション）を中継が起動する箇所である。`domains/relay/wrapper.py`・`cli.py` の `_passthrough`・`tmux.py` が当たる。そこで打つ前景の `ndf` が Redmine を読むので、キーを渡したままにする。会話の中で打つコマンドからは、キーを読める状態が残る
- 実行の基盤（Claude Code・Codex）が自分で起動するサブエージェントやツールの子のプロセスは、NDF が環境を組み立てないので除けない。この残る範囲は「人へ残す判断」の C1 の行に書き、承認する人に示す

## 決定の記録

各決定の「根拠」に挙げた番号の要旨は次のとおりである（本文はプロジェクト MVV のバージョン 11 と、NDF の共通原則）。

| 番号 | 要旨 |
| --- | --- |
| Value 1 | 人の判断を、読み切れる量の大事な所だけにする。「必ず人の承認が要る操作」は人の手に残す |
| Value 2 | 安く使える。費用が増える仕組みを足すときは、その理由と代わりの案を示す |
| Value 3 | 同じ手順は毎回同じ結果になる。判断の要らない手順は仕組みが進め、再起動をまたいでも止まった所から続く |
| Value 4 | どのプロジェクトでもそのまま使える。課題の置き場が違っても、設定か引数で同じ工程が使える |
| Value 5 | 速く届く。人の承認待ちの間も止まらず、待っていることを伝えられた側が別のレーンか supervisor を起動する |
| Value 6 | 使うほど散らからない。NDF が作ったものは役目を終えると片付く |
| Value 7 | 不具合が根本原因から直される |
| Value 8 | 正しいデータ構造で作られる。同じ事実を 2 か所に持たない |
| Value 9 | 責務の分かれた設計で作られる。外部のシステムとの接続はインタフェースの裏にあり、テストで差し替えられる |
| Value 11 | 重複と冗長が無い。同じ規則は 1 か所にまとめる |
| Value 12 | 調べて分析した、実績のある最新のやり方で作られる |
| C1 | 秘密（トークン・キー・認証情報）に触れる操作は、必ず人の承認が要る。漏れると取り消せないため |
| C8 | 外部の課題管理（Redmine など GitHub の Issue 以外）へ書き込む操作は、必ず人の承認が要る。他者の運用の記録を機械が書き換えるため |

### 決定 1: 工程の番号の型を変えないため、`redmine` のリポジトリでは番号を全部チケット番号として読む

- 質問: Redmine のチケットを、工程の中でどう指すか
- 選んだ案: 管理先はリポジトリごとに 1 つとする。内部の番号は整数のままにし、人が打つ指定と文書の中の参照を `redmine#<番号>` にする。分岐するのは `issues.primary` が `redmine` のときだけで、ほかの値は今の GitHub の経路を通る
- 理由: コマンド・状態の記録・文書のファイル名がすでに整数で番号を持つ。管理先を設定が決めれば、番号の型を変えずに足りる。`redmine#12` は、GitHub が自動でリンクする形（`#12`・`GH-12`・`<所有者>/<リポジトリ>#12`）に当たらない。closing keywords の検査にも当たらない
- 採らなかった案: 番号ごとに管理先を持たせて混在させる（番号を受けるすべてのコマンドと記録の型が変わり、利用先に混在の要望が無い）
- 採らなかった案: `markdown` などの値は理由を出して止める（今動いている利用先の工程が止まる）
- 代償: 1 つのリポジトリで GitHub の Issue とチケットを同時に工程へ載せられない。進行中のスプリントがあるまま `primary` を切り替えると、番号の意味が変わる。これには次の「管理先の切り替え」で備える
- 根拠: Value 4 / Value 9（MVV バージョン 11）。STD2

#### 管理先の切り替え

工程の実行の記録（`ndf progress` の状態）・リリースの記録・チケット記録に、作った時点の管理先の識別を `tracker` として書く。
識別は `github` か、`redmine <正規化した URL>` である。Redmine の接続先が変わると、同じ番号が別のチケットを指すので、URL まで含めて比べる。
比べるのは再開のときだけではない。既存の記録を入力に使う入口は、すべて管理先の部品の同じ関数で、記録の `tracker` と今の設定を比べる。
その入口は、工程の再開・`close-check`・`close-release`・`ndf issues done`・`ndf issues merge`・受け入れ条件の確認の読み書きである。

| 記録の `tracker` | 今の設定 | 扱い |
| --- | --- | --- |
| 今の設定と同じ | — | 今までどおり再開する |
| 今の設定と違う（種類か Redmine の URL が違う） | — | 進めずに止まる。停止理由に、記録の管理先・今の管理先・対象の番号を示す |
| 無い（この変更より前に作った記録） | `redmine` 以外 | `github` として扱い、今までどおり再開する（この変更より前は GitHub の経路しか無かったため） |
| 無い | `redmine` | 再開せずに止まる。この変更より前の記録の番号は GitHub の Issue の番号だからである |

この比較が止めるのは、既存の記録を入力に使う入口だけである。切り替えた後の別の実行が、切り替えの前の作業ブランチを送る経路は、この比較では止まらない。そのため公開の照合は `issues.primary` ではなく公開の台帳の有無で行うかを決め、切り替えた後も台帳が残る限り照合する（「GitHub に置く前の承認」の「公開の対象」）。
切り替えの手順は `references/redmine.md` に書く。切り替える前に、進行中の工程を完了させる。
完了させられない工程は、今の取り消しの操作で止め、切り替えた後に新しい管理先の番号で始め直す。記録の `tracker` を書き換えて移す操作は作らない（番号の読み替えを機械が誤ると、別の課題の工程になるため）。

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
- 保持の期間: チケット記録は、完了の判定で人へ渡す反映の文面の材料なので、反映が済むまでは残す。表 `ndf-files` の行にもこの期間を書く
  - `close-check` か `close-release` の `gate` に、人が `reflected` か `partial` と答えたとする。このとき `routes` から `ndf issues done` が打たれ、反映したチケットの記録だけが片付く
  - チケット記録を消すのはデータの削除で、共通原則の C4（戻せない操作）に当たる。そのため、人の回答の記録と提示した版の両方がそろったときだけ消す
  - `gate` を返すとき、提示した各チケット記録の中身の SHA-256 を、その質問の提示として実行の記録に残す。`routes` の引数には入れない。引数に入れると、回答を経ずに同じ値を渡すだけで消せるためである
  - 人の回答は、「GitHub に置く前の承認」の「人の回答」と同じく、今の承認ゲートの経路で受ける
    - Claude Code の会話では `AskUserQuestion` で受ける
    - Codex の会話・オーガナイザーのレーン・Factory では、`ndf answer`・`ndf lanes answer` に提示の識別値・承認資料の SHA-256・`--require-presented` を付ける
  - `partial` では、人が選んだ番号を回答と一緒に記録する。そのため `ndf answer` と `ndf lanes answer` に、選んだ値を渡す `--select <値>...` を足す
    - `AskUserQuestion` では複数選択の選択肢にし、conductor が選ばれた番号をそのまま `--select` に渡す
    - 選んだ番号の集合は、回答を記録した時点で質問の id に固定される
  - `done` は、`--gate` の質問に人の回答（`reflected` か `partial`）があるかを確かめる。回答の提示の識別値と承認資料の SHA-256 は、提示の記録と一致しなければならない。無ければ、何も消さずに止まる。回答の記録が無いまま AI が直に打った `done` では消せない。消してよい番号は、`reflected` なら提示した全部、`partial` なら回答と一緒に記録した番号の集合だけである。回答の主体を記録の仕組みで確かめる強さは今の承認ゲートと同じで、この設計では強めない（「人へ残す判断」）
  - 消す前に、番号ごとのロック（`BodyLocks`）を取って記録を読み直し、SHA-256 が提示の記録と同じときだけ消す
  - 提示の後に別の worktree が書き足して SHA-256 が違えば、消さずに残し、「提示の後に書き足された」と結果に示す。人が見ていない行を消さないためである。人は次の完了の判定で、書き足した分を含む文面を受け取る
  - 反映の文面はチケット記録の中身を含むので、片付けても人が反映した内容は失われない。`kept_open` と答えたチケットと、まだ判定していないチケットの記録は残す
  - まとめ用のチケットの記録は、元のチケットの扱いが済むまで消さない（「まとめ用のチケット」）
- 代償: 記録はその clone にだけあり、別のマシンからは読めない。人が `reflected` と答えずに放置したチケットの記録は残り続ける
- 根拠: Value 8 / Value 6（MVV バージョン 11）

### 決定 6: 他の人の運用の記録を機械が書き換えないため、クローズと起票は反映の文面を出して `gate` で止まる

- 質問: GitHub でクローズと起票をしている箇所で、`redmine` では何を返すか
- 選んだ案: 判定の規則は今のまま使い、クローズと起票の代わりに送り先の URL と本文を結果に載せて `gate` を返す。起票は `ndf issues draft`、クローズは `close-check` と `close-release` が返す。`gate` の `routes` は「`gate` の結果の形」の表のとおりにする。まとめ用のチケットも `draft` で扱う（下の「まとめ用のチケット」）
- 理由: 結果の `gate` は工程が人を待つ今の形で、新しい承認の工程を作らずに止まれる

#### まとめ用のチケット

今の `requirements-design` の手順 7a は、報告の要求と受け入れ条件が同じ Issue が複数あると分かった時点で動く。
要求仕様書を 1 本にするために、「まとめ用の Issue」を新しく起票する。
本文の 1 行目は `まとめ: #7 #8` の形で、元の Issue の一覧の正はこの 1 行である。
`redmine` では NDF が起票できないので、次のように扱う。

1. 要求の工程は、まとめ用のチケットの題と本文（1 行目は `まとめ: redmine#7 redmine#8`）を出し、`gate` で止まる。出すコマンドは `ndf issues draft --purpose merge --title <題> --body-file <パス> --from <元のチケットの最小の番号> --machine <ID>` である
2. 人が Redmine に起票し、`filed` と新しいチケットの指定を答える。指定は回答と一緒に記録され、`routes` から `ndf issues merge --machine <ID> --gate <質問の id> --from 7 --from 8 --ref redmine#<新しい番号>` が打たれる
3. `merge` は、次の条件をすべて満たす場合にだけ記録を更新する。満たさない条件があれば、どの条件かを示して何も変えずに止まる
   - 新しい番号が、元の番号のどれとも違う
   - 新しいチケットのプロジェクトが、`draft` の起票先と同じである（新しいチケットを GET で 1 回読む）
   - `--from` が `--gate` の質問（`draft --purpose merge` の提示）に記録した元の番号の並びと同じで、`--ref` がその質問への `filed` の回答に記録された指定と同じである
   - 実行の記録に入れ替えの予約が無いときは、実行の今の対象が、その元の番号の並びと一致する。予約があるときは、`--from` と `--ref` が予約と同じ組である。古い呼び出しを打ち直しても、ほかの対象で進んでいる実行の対象は書き換わらない
   - 今の対象と予約の確かめから予約を書くまでは、実行のロックの中で行う。同時に 2 つの `merge` が打たれても、予約を書けるのは 1 つだけである
4. 条件を満たしたら、`merge` は最初に、元の番号と新しい番号の組を入れ替えの予約として実行の記録に書く。その後、同じロックの中で次の 2 つを行い、終えたら予約を「済み」にする。新しいチケットのチケット記録（`.ndf/tickets/<新しい番号>.md`）の管理先の行の次に `まとめ: redmine#7 redmine#8` を書く。実行の状態の対象（今の `progress/gate/finishing.py` が要求仕様書の検査に使う `issues`）を新しい番号の 1 つに入れ替え、回答を記録する
5. 要求の工程は新しい番号で再開し、要求仕様書を `issue-<新しい番号>-requirements.md` の 1 本にする。先頭の行は `元の Issue: <url>/issues/<新しい番号>` にする

途中で止まって `merge` を打ち直したときは、実行の記録の予約を読む。予約と同じ組なら、足りない方（記録の行か対象の入れ替え）だけを行って `ok` を返す。予約と違う新しい番号で打ち直すと、`merge` は何も変えずに止まる。前回が記録の行を書いた後で中断していた場合も同じである。予約は対象の入れ替えより前に書くので、同じ元のチケットが 2 つのまとめ用のチケットに結び付くことは無い。
元のチケットとの対応の正は、チケット記録の `まとめ:` の行にする。Redmine の本文は人が変えうるためである。

まとめ用のチケットの完了の判定は、今の `progress-tracking` の「まとめ用の Issue を閉じた後」に当たる手順を、次の順に替える。
GitHub の `gh issue close` と `gh issue edit` は打たない。記録を消すのは最後にする。

1. まとめ用のチケットの `close-check`（か `close-release`）は、まとめ用のチケットの記録の確認の表から、元のチケットごとに直ったかを判定する
2. 同じ `gate` の結果の `ticket_writes` に、まとめ用のチケットの反映の文面と、直った元のチケットごとの反映の文面（チケットの URL と、まとめ用のチケットで直したという本文）を並べる。直っていない元のチケットは、`まとめ:` の行から外し、閉じなかった理由を報告に載せる
3. 人の回答で `ndf issues done` が打たれると、反映した元のチケットを `まとめ:` の行から外す。まとめ用のチケットの記録は、`まとめ:` の行に元のチケットが 1 件も残っておらず、まとめ用のチケット自身も反映したときだけ消す。一部だけ反映して再開したときも、残った元のチケットの判定に要る一覧と確認の表は残る
4. まとめ用のチケット自身を先に反映したと答え、元のチケットが残るときは、`done` はまとめ用のチケットの記録を消さない。代わりに、`まとめ:` の次の行へ `反映済み: <時刻>（質問 <質問の id>・本文 <SHA-256>）` を書く。本文の SHA-256 は、人が反映した版のうち、NDF が自分で書き換える行（管理先の行・`まとめ:` の行・`反映済み:` の行）を除いた部分のハッシュである
5. 次の完了の判定は、判定の時点で同じ除き方の今の本文の SHA-256 を取り、`反映済み:` の行のハッシュと比べる。同じ間だけ、まとめ用のチケット自身の文面を省き、残った元のチケットの文面だけを出す。違えば、反映の後に書き足された分があるので、まとめ用のチケットの未反映の文面を元のチケットの文面と一緒に出す。その回答（`reflected` なら `反映済み:` の行を新しい版で書き直し、`kept_open` なら行をそのまま残す）を、次の保持と削除に使う
6. 最後の元のチケットを外した `done` は、ロックの中で本文の SHA-256 を取り直し、`反映済み:` の行のハッシュと同じときだけまとめ用のチケットの記録を消す。違えば消さずに残し、次の完了の判定で 5 のとおり未反映の文面を出す
7. 棚卸しは `redmine` では止まる（決定 12）ので、反映の文面を人へ渡した時点で工程を終える

この決定で採らなかった案・代償・根拠は次のとおりである。

- 採らなかった案: 承認を受けた後に NDF が Redmine へ書く（要求の「含まない」に当たる。書く機能は必要と分かってから別の Issue にする）
- 代償: 人が文面を貼り付ける手間が残る。反映したかは NDF が確かめない
- 根拠: C8 / Value 1（MVV バージョン 11）

### 決定 7: レビューを止めないため、cross-review の残した指摘は起票せず、起票の反映の文面を記録に足す

- 質問: 直さずに残した指摘の自動の起票は、`redmine` でどう扱うか
- 前提: cross-review は、Pull Request を複数の AI でレビューして直すステップである。直さずに残した指摘のうち、起票の候補になったものは、今は `issues.primary` が `github` のときだけ GitHub に起票する。その記録は、レビュー中の Pull Request の専用のコメント（起票の記録のコメント。`leftover.py`）に残す
- 選んだ案: 今と同じく GitHub には起票しない。起票の候補があれば、題と本文を 2 か所に載せ、レビューのステップは止めない。1 つは起票の記録のコメント（上の Pull Request のコメント）で、もう 1 つは `ndf cross-review report` の結果の注意（`warnings`。レビューの報告のコメントにも載る）である。起票先は「`gate` の結果の形」と同じく、プロジェクトを指定した新規作成のページにする。起票先の URL はプロジェクトの識別子を含み、「要求仕様書に載せるもの」で GitHub に載せないと決めた Redmine の識別子に当たる。そのため完全な URL は手元の結果（`outputs.ticket_writes`。GitHub へは投稿しない）にだけ載せ、2 か所の文面には URL を載せずに手元の結果を指す
- 起票先のプロジェクト: `ndf cross-review report` は Pull Request を起点に動き、起点のチケットを受けない。そこで設定の `issues.redmine.project` を使う。設定が無いときは、Pull Request が 1 つのチケットだけを指していても、複数のプロジェクトのチケットを指していても、チケットから選ばない。レビューは止めずに、文面に「起票先のプロジェクトを決められなかった」と書き、URL を載せない。人が起票先を選ぶ
- 理由: 残した指摘は、レビュー中の Pull Request に対する指摘で、工程が見つけた範囲外の問題とは別である。GitHub のリポジトリでも、起票のために人を待たない。載せる文面はレビューの指摘で、Redmine のチケットの本文を含まないので、Pull Request のコメントに載せても Redmine だけで見られる内容は出ない
- 採らなかった案: 候補があればレビューを `gate` で止める（収束の判定の後に毎回人の操作が挟まり、レビューを使う工程の全部が止まる）
- 代償: 残した指摘の起票は、記録を読んで手で行う作業になる。受け入れ条件 5 は、起票の種類ごとの扱い（開発しているリポジトリへの範囲外の起票だけが、その結果を待つ作業を止める）に直した
- 根拠: Value 1 / Value 6（MVV バージョン 11）

起票の種類ごとの扱いは次のとおりである（要求仕様書の受け入れ条件 5・テスト設計の 5 と同じ）。

| 起票の種類 | 書き込み先 | 止まるもの |
| --- | --- | --- |
| 開発しているリポジトリへの範囲外の起票（`out-of-scope`） | 書かない。`ndf issues draft` が反映の文面を返す | 起票の結果を必要とする作業だけ（「処理の流れ」） |
| 上流リポジトリ（ai-plugins）への起票（`out-of-scope`） | 今と同じ GitHub の Issue | 今と同じ |
| cross-review の起票の候補 | 書かない。起票の記録のコメントと注意に題と本文を、手元の結果に起票先の URL を載せる | 止めない |

### 決定 8: 日本語の題から機械で作れないため、ブランチの要約は呼び出し側が渡し、形は NDF が確かめる

- 質問: `feature/<番号>-<要約>` の要約を、チケットの題から作るか、人が渡すか
- 選んだ案: 作業場所を用意する担当（AI か人）が、要求仕様書に書いた変更の内容から英語の要約を作り、`ndf issues branch` が名前を組み立てる。Redmine の題は写さない（「GitHub へ出す題と要約」）。作業場所の用意の出力は、形が違えば工程が受けない
- 理由: 利用先の題は日本語で、機械の置き換えでは意味の通る英語にならない。題をそのまま使うと、Redmine だけで見られる内容がリモートのブランチ名で GitHub 側へ出る。名前の形は判断が無いので機械が確かめる
- 採らなかった案: 題をローマ字にする（辞書の依存が増え、読みを誤る）
- 採らなかった案: 要約を省いて `feature/<番号>` にする（受け入れ条件 7 の形にならない）
- 代償: 要約の言い回しは担当ごとに変わる
- 根拠: Value 3 / Value 4（MVV バージョン 11）。PRD2

### 決定 9: 本番の承認を省かせないため、`redmine` では `feature/<番号>-<要約>` を工程のブランチと見分ける

- 質問: スプリントブランチを接頭辞 `sprint/` で見分けている 4 か所を、どうするか。4 か所は `units_guard`・`merged_decide`・定期の整理の `domains/worktree/cleanup.py`・`process_pulls` である
- 選んだ案: 管理先の部品の `is_work_branch` を 4 か所が使い、接頭辞を自分で比べない。`redmine` では `sprint/` に加えて `feature/<数字>-<要約>` と、その単位のブランチを当てはまるとする。ブランチの名前は次の表のとおりにする
- 理由: 工程の外の Pull Request と判定されると、本番へ自動で届くリポジトリで承認の証跡を求めずにマージできる。定期の整理がスプリントと見分けられないと、本番へ選んで集める方式（`release_branch`）で、ベースへマージ済みでも本番に入っていない `feature/` のスプリントブランチを消してしまう

| ブランチ | 今の名前 | `redmine` での名前 | 長さの上限 | `is_work_branch` | 承認の判定での役割 |
| --- | --- | --- | --- | --- | --- |
| スプリント（工程の全体） | `sprint/<代表の番号>-<要約>` | `feature/<代表の番号>-<要約>`（要約は `ndf issues branch` が確かめる英小文字・数字・ハイフンの 50 字以内） | 要約 50 字 | 当てはまる | 工程の Pull Request。マージに承認の証跡を求める |
| 実装の単位（並べて進める作業ごと） | `<スプリントブランチ>-u<単位の代表の番号>-<単位の名前の SHA-256 の先頭 8 字>` | 同じ規則で、スプリントブランチの部分が `feature/…` になる（例: `feature/12-sample-u13-1a2b3c4d`） | スプリントの名前に 2 つの部分を足した長さ。単位ごとに番号とハッシュが違うので、同じスプリントの単位どうしで衝突しない | 当てはまる | スプリントブランチへ入る Pull Request。今と同じ |
| 設計のやり直し | `design/<番号>-redo-<短い識別子>-<世代>` | 今と同じ | 今と同じ | 当てはまらない（今と同じ） | 今と同じ |
| リリース | `release/v<版>` | 今と同じ | 今と同じ | 当てはまらない（今と同じ） | 今と同じ |

`process_pulls` は、今はマージ先の今の設定と、Pull Request を開いてからマージ先が指した各コミットの設定（設定の履歴）で、工程の Pull Request かを見分ける。
`redmine` での判定も、この履歴とマージの直前の判定し直しに `issues.primary` を含める。どれかの版の設定で `is_work_branch` が当てはまれば、工程の Pull Request とする。
Pull Request を開いた後に `issues.primary` が `redmine` から変わっても、承認の証跡を求めることを保つためである。

この決定で採らなかった案・代償・根拠は次のとおりである。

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
- **プロジェクトごとに違うもの**: 管理先と URL は設定、API キーとキーの送信先（`REDMINE_URL`）は環境変数、ブランチの要約と起票先のプロジェクトは引数で受ける
- **当たるモード**: `standard`

| 壊れうる箇所 | 扱い |
| --- | --- |
| 呼び出しの差し替え漏れで、同じ番号の GitHub の Issue を書き換える | 直に呼んでよいモジュールの一覧のテストと、書き込みを記録する偽の GitHub で通すテスト |
| 手順書に残った `gh issue` のコマンドを AI が打つ | `redmine` の手順を参照 1 本にまとめ、各 Skill の該当の手順の頭から指す。フックでは止めない |
| リリースの記録などのコメントが、チケット番号を `#<番号>` で書き、無関係な Issue に言及の記録が残る | NDF が書くコメントも、チケット番号は共通の参照の整形（`redmine#<番号>`）で書く。`#<番号>` は GitHub の Pull Request か実際の GitHub の Issue を指す箇所にだけ使う（「手元のファイルと Pull Request の参照」） |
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
| 1（入力の補い） | `ndf progress new` は記録を作って ID を返すだけで GET を送らず、最初の GET は `next` が送る。写しに無い番号でバックグラウンドの `work` が止まると、実行の記録に足りないステップの id と番号が残り、続けて打った `next` がその番号を GET で読み、`values.json` を組み立て直してから `work` を起動する。要求の工程のステップが終わって次のステップへ進むと写しが消える。`values.json`・起動の指示・提示の全文と差分のファイルは 0600 で作られる | `next` が足りない入力を見ずに `work` を起動し直すか、`new` が GET を送るか、写しが要求の工程の後も残るか、`private=True` で書くと落ちる |
| 1（`show`） | `redmine#12` を解くと番号 12 になり、`show` が差し替えた Redmine の題と本文を返す | GitHub から読むと落ちる |
| 1（工程の差し込み） | 差し込みが要求の工程へ `ticket_title`（Redmine の題）と、チケットの参照・URL の行を返し、本文を含まない。Pull Request を作る引数（題と本文）に、差し替えた Redmine の題と本文の目立つ文字列が現れず、題は要求仕様書の見出しか参照になる | 差し込みに本文を入れるか、テンプレートへ Redmine の題を渡すと落ちる |
| 1（読み取りの回数） | 対象が 2 件（12 と 15）の実行の要求の工程で、実際の呼び出し順（前景の差し込み → ステップの中の代表でない 15 への `show --machine` → `draft --from 15 --machine`）で 1 回の試行を通すと、偽の Redmine が受ける GET はチケット 1 件につき 1 回である。対象の外の 20 への `show --machine` は、キーの無いステップの中では GET を送らずに止まり、前景で打つと GET 1 回で写しに足され、その後のステップの中の `show --machine 20`・`draft --from 20 --machine` は GET を送らない。バックグラウンドの `ndf progress work` は `values.json` が無いとき GET を送らずに止まる。要求仕様書ができた後のステップの差し込みは GET を送らない。前景が次の試行を始めると写しが消え、もう 1 回読む | `show` か `draft` が写しを読まずに GET を送るか、ロックの外で GET を送るか、キーの無いプロセスが GET を試みるか、後のステップで全件を読むと落ちる |
| 受理表 | `resolve` と `progress new --refs` の両方で、`redmine` で `#12` が停止、`github` と未設定で `redmine#12` が停止、混在が停止し、どの場合も他の管理先の番号として読まない。`redmine` で `progress new --issues 12` は停止する | 読み替えて受けるか、`--issues` の整数をそのまま工程の状態にすると落ちる |
| 結果と回答の契約 | `resolve`・`show`・`draft`・`merge`・`done`・`publish`・`close-check`・`close-release` の結果を、今の結果のスキーマの検証と、`routes` を読む今の読み手（`ndf answer`）に通すと受理される。`publish` と `done` の結果は、コマンドの表に書いた `outputs` のキーと型を持つ | スキーマか回答の語彙に足し忘れると落ちる |
| 2・I1 | `redmine` の設定で進捗の同期・確認の記録・クリーンアップ（PR 番号から `cleanup-stage` を通し、`Refs redmine#` のチケット記録に時刻が付く）・クローズの判定の 3 つの経路（対応の記録がある・無い・`production_pr` とまとめの PR）・まとめ用のチケットの完了後の手順を通すと、偽の GitHub への書き込みは Pull Request の番号だけになり、Issue の読み取りもしない。同じ番号の GitHub の Issue を開いた状態と振り返りの行つきで置いても、`close-release` の判定は変わらない | どれか 1 つが Issue の API を読むか書く（`gh issue close`・`gh issue edit` を含む）と落ちる。直に呼んでよいモジュールの外に呼び出しを足すと落ちる |
| 3・I2 | 進捗記録がチケット記録のファイルに書かれ、偽の Redmine が受けるのは GET だけである | 記録を書かない、または GET 以外を送ると落ちる |
| 4 | 閉じてよい判定で、`gate` と、チケットの URL と本文を持つ反映の文面が返る。`close-release` は状態ファイルも GitHub の書き込みも作らない | クローズの API を呼ぶか `ok` を返すと落ちる |
| 5 | `draft` が、プロジェクトを指定した起票先・題・本文をそのまま返して `gate` になる。`--purpose` ごとに `routes` が表のとおりになる（`blocking` と `merge` の `filed` だけが `ask: ["ref"]` を持つ）。cross-review の候補は記録に文面が載り、起票は 0 件でレビューは止まらない。`issues.redmine.project` が無いときは「起票先のプロジェクトを決められなかった」と URL の無い文面になる。上流リポジトリへの起票は今と同じ | どちらかで起票の API を呼ぶと落ちる。用途と `routes` が食い違うか、起票先がプロジェクトを持たないと落ちる |
| 決定 6（まとめ用のチケット） | `merge` で新しい番号を受けると、実行の対象が新しい番号に入れ替わり、チケット記録に `まとめ:` の行が書かれ、新しい番号の要求仕様書が完了の検査を通る。元の番号と同じ番号・別のプロジェクトのチケット・`--gate` の質問の元の番号や回答の指定と違う `--from`・`--ref` は止まる。同時に 2 つの `merge` を打つと予約は 1 つだけ書かれる。記録の行を書いた後・対象を入れ替える前で止めてから打ち直すと、同じ番号なら `ok`、違う番号なら停止。完了の判定では元のチケットの文面がそろうまでまとめ用の記録が消えない。まとめ用のチケット自身を先に反映した後に確認の結果を書き足して完了の判定と回答をやり直すと、判定はまとめ用の未反映の文面を出し、`reflected` の回答で `反映済み:` の行が新しい版になり、最後の元のチケットの `done` で記録が消える | 対象を入れ替えないか、元のチケットの扱いの前に記録を消すか、`反映済み:` の印だけで文面を省くと落ちる |
| 決定 5（保持） | `close-release` が 2 件を返し、人が `partial` で 1 件だけ選ぶと、その 1 件の記録だけが消える。`reflected` では両方、`kept_open` ではどちらも消えない。提示の後に書き足した記録は SHA-256 が違うので消えない。提示の識別値と承認資料の SHA-256 を持つ人の回答の記録が無い質問で `done` を打つと止まり、何も消えない。Claude Code の会話・Codex の会話・`ndf lanes answer` の 3 つの経路の回答で、同じように `done` が進む | 選ばれていない番号か、書き足した記録か、回答の記録の無い質問の記録を消すか、どれかの経路の回答で進まないと落ちる |
| チケット記録の書き方 | 2 つの書き手が同じチケットへ同時に書いても両方の行が残る。`.ndf/tickets/` が 0700、チケット記録・公開の台帳・一時ファイルが 0600 で作られる。シンボリックリンク・持ち主の違うファイル・グループかほかの利用者が読めるか書き込めるディレクトリかファイルを置くと、読み書きせずに止まる | ロックを外すか、リンクをたどるか、共有されたディレクトリへ書くか、第三者が読める権限で作ると落ちる |
| 子のプロセスへキーを渡さない | ステップの起動・`_probe`・`progress/run.py` のバックグラウンドの起動・worker・テストのコマンドのそれぞれが、共通の関数の環境を明示して渡し、その環境に `REDMINE_API_KEY` が無く `GH_TOKEN` は残る（子のプロセスは起動せず、起動の関数を差し替えて渡された環境を確かめる） | `env` を省いて親の環境を引き継ぐか、`secret` の行を全部除くと落ちる |
| 写しの権限と除外 | 写しのディレクトリが 0700・ファイルが 0600 で作られ、グループが読める既存の保存先では書かずに止まる。`.ndf/tickets/` を用意すると `*` の `.gitignore` が置かれる（git は起動せず、ファイルを確かめる） | 権限を確かめないか、`.gitignore` を置かないと落ちる |
| 対応の記録が無いリリース | 対応の記録が無く、信用する書き手の PR の本文に `Refs redmine#12` だけがあるとき、`release-steps records --bodies` の対象に 12 が入り、`close-check 12` が反映の文面を返す | closing keywords だけから集めると落ちる |
| 要求仕様書に載せるもの | `redmine` で要求の工程が書いた要求仕様書に、差し替えた Redmine の本文の目立つ文字列が無い。照合は、承認の記録に無い版の公開の対象のファイル（`issues/` の下の全部。複数の番号のファイル名と `plan.units.json` を含む。確定仕様化で登録したパス、`issues/` から移動したファイル、別の実行が作った文書を含む）を含む push を止める。`rejected` の後に書き直した版も、もう一度 `approved` になるまで止め、`rejected` の版が範囲に残ると手元の履歴を変えずに送信用のコミットで送る。承認した版の後に 1 行足した版、提示の後で回答の前に変わった版、承認と違うリポジトリかブランチへの push、`pushurl` が取得用の URL と違うリポジトリを指す push、GitHub 以外のホスト・認証情報を含む URL・読み替えの設定がある送り先、送り先の URL が 2 つある push、`HEAD` と違う送り元の push（送り元の SHA で範囲を求める）、照会の後に送り先の先端が巻き戻された push（lease で拒まれ、範囲を求め直して照合し直す）、承認の記録を読めないときも止める。送信のコマンドは確かめた URL・送り元の SHA・`--no-follow-tags`・`--recurse-submodules=no`・lease を持つ。新しいブランチの範囲は、1 回の `ls-remote` で得た送り先のどのブランチからも届かないコミットになる。範囲に承認済みの版と未承認の版が並ぶと、未承認の版だけを示す。設計承認ゲートで承認した版は、`design-sync` で問い直さない。hook のガードは、`redmine` のリポジトリで AI が打つ `git push`・`gh api` の内容の書き込み・`--head` の無い `gh pr create` を止める。プランの `push` のステップ・cross-review の修正の push（リベースの後の送り直しを含む）・`design-sync`・作業単位の push・リリースの組み立て・cross-refactoring・文書の作り直しも照合付きの送信を通り、`push` を打ってよいモジュールの一覧の外で push すると落ちる。プランと cross-review は push の失敗でなく公開待ちの `gate` で止まる。cross-review は公開待ちで直した指摘を未解決へ戻さず、承認の後に残したコミットの push から再開する。Claude Code の会話・Codex の会話・`ndf lanes answer` の回答で再開できる | 原文を写すか、どれかの経路が照合を通らずに push するか、照合の失敗を通す側へ倒すか、公開待ちを送れなかった扱いにするか、照合と送信で送り先か送り元を解き直すと落ちる |
| 公開の照合の範囲と送り先 | 途中のコミットで足して後で消した未承認の版と、マージのときにだけ生じた未承認の版が提示される。`issues/` から移して同じコミットで書き直した文書と、登録の無い `*.md` も提示される。`issues.primary` を `github` へ切り替えた後でも、台帳があれば未承認の版を含む push は止まる。実行の記録の `repo` と違うリポジトリを指す `--remote` は、対象のファイルが 0 件でも止まる。照合の後に `insteadOf` の設定を足しても、照会と送信に渡した設定は照合の時点の写しで、送り先が変わらない（git は起動せず、照会と送信に渡す環境変数と引数を確かめる）。2 つのブランチの片方を lease で拒ませると、送れた方は `sent`、拒まれた方は打ち直しの対象として残り、打ち直しは拒まれた方だけを送る。送信用のコミットで送った後の `probe` と後続の作業は送った SHA を使う。lease の打ち直しは 2 回で止まる | 2 点の差分だけを読むか、マージの差分を省くか、改名の検出に頼るか、今の `issues.primary` だけで照合を決めるか、URL の形だけでリポジトリを受けるか、送信で手元の設定を読み直すか、送った SHA でなく HEAD と比べると落ちる |
| 公開の承認の流用と GitHub の書き込み | 設計承認ゲートの資料に公開の文と送り先が無い場合、資料の SHA-256 が記録に無い場合、回答者が `service:mvv` の場合は、`design-sync` が流用せず公開待ちの `gate` で止まる。資料にスプリントブランチが示され、利用者が答えた場合だけ問い直さない。hook のガードは `gh api graphql` の mutation と、表に無い REST のパスへの書き込みを止め、PR のコメントの書き込みは通す。作業単位の起動・リリースの組み立て・cross-refactoring・文書の作り直しは、未承認のとき失敗や `Precondition` でなく公開待ちの `gate` を返し、承認の後は作り直さずに push から再開する | 回答の中身だけで流用するか、GraphQL を通すか、公開待ちを失敗として扱うと落ちる |
| 6 | 棚卸しのサブコマンドが理由を出して停止し、`due` は `not_applicable` になる | GitHub の一覧を呼ぶと落ちる |
| 7 | `branch` が `feature/12-<要約>` を返し、形の違うブランチを返した作業場所の用意は受け付けられない。対象が 12 と 15 の工程では、代表の 12 の名前だけが受け付けられる | 検査を外すか、作成と検査で代表の選び方が違うと落ちる |
| 8・I3 | 目立つ値をキーに入れて、成功と失敗の出力・チケット記録・ログを検索すると 0 件になる | 停止理由にヘッダーや例外の文をそのまま入れると落ちる |
| 9 | キーなし・401・404・時間切れのそれぞれで、停止理由が環境変数の名前・HTTP の状態・チケット番号を含む | 理由を 1 つの文にまとめると落ちる |
| 10・11・I5 | `github`・未設定・`unknown`・`markdown` で、今あるテストが変えずに通り、参照の形とブランチの判定が今と同じになる | 分岐の条件を「`github` でない」にすると `markdown` の行が落ちる |
| 12 | Redmine の応答は、HTTP の通信の層（httpx のトランスポート）を偽物に差し替えて与える | 差し替えずに接続するテストは、解決できないホストで落ちる |
| 13・I4 | `redmine` の Pull Request の本文・「通した工程」・worker の規則・NDF が書くコメントが `redmine#<番号>` を使い、組み立てた本文に closing keywords の一致が無い。参照の読み手は同じ形を読み戻す | `#<番号>` 単独で書くと落ちる |
| 決定 9 | `redmine` で `feature/12-x` とその単位のブランチが工程のブランチになり、`github` では今と同じ判定になる。`release_branch` の方式で、ベースへマージ済みで本番に入っていない `feature/12-x` を定期の整理が残す。Pull Request を開いた後に設定の `issues.primary` を `redmine` から外しても、`process_pulls` は工程の Pull Request と判定する | 接頭辞の判定を `sprint/` だけに戻すか、設定の履歴に `issues.primary` を含めないと落ちる |
| 決定 4 | `http://` の URL と URL なしで停止し、キーを送らない。`REDMINE_URL` が無いか設定の URL と違うときも、キーを送らずに止まる | `http` を通すか、一致を確かめずに送ると落ちる |
| 決定 1（管理先の切り替え） | 記録の `tracker` と今の設定が違う（Redmine の URL だけが違う場合を含む）と、再開・`close-check`・`close-release`・`done`・`merge` のどれも進めずに止まり、`tracker` の無い記録は `redmine` のときだけ止まる | 番号をそのまま別の管理先や別の接続先で読むと落ちる |

関数の仕様・異常系・単体テストの観点は、詳細設計書 [issue-5418-design-detail.md](./issue-5418-design-detail.md) にある。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5418 | 実装する | — | `plugins/ndf/src/ndf/core/tracker.py`、`plugins/ndf/src/ndf/adapters/redmine.py`、`plugins/ndf/src/ndf/core/issue_body.py`、`plugins/ndf/src/ndf/core/issue_docs.py`、`plugins/ndf/src/ndf/core/requirements_decide.py`、`plugins/ndf/src/ndf/core/requirements_docs.py`、`plugins/ndf/src/ndf/core/requirements_history.py`、`plugins/ndf/src/ndf/core/run_trailer_decide.py`、`plugins/ndf/src/ndf/core/worker.py`、`plugins/ndf/src/ndf/core/refs/__init__.py`、`plugins/ndf/src/ndf/core/plan/cli.py`、`plugins/ndf/src/ndf/progress/records.py`、`plugins/ndf/src/ndf/progress/issue_values.py`、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/units_invoke.py`、`plugins/ndf/src/ndf/progress/units_criteria.py`、`plugins/ndf/src/ndf/progress/units_guard.py`、`plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/src/ndf/core/plan/steps.py`、`plugins/ndf/src/ndf/core/plan/runner.py`、`plugins/ndf/src/ndf/core/plan/transition_decide.py`、`plugins/ndf/src/ndf/progress/gate/finishing.py`、`plugins/ndf/src/ndf/progress/plan/idle.py`、`plugins/ndf/src/ndf/progress/plan/report.py`、`plugins/ndf/src/ndf/domains/backlog/cli.py`、`plugins/ndf/src/ndf/domains/loop/acceptance.py`、`plugins/ndf/src/ndf/domains/loop/acceptance_release.py`、`plugins/ndf/src/ndf/domains/release/acceptance_prune.py`、`plugins/ndf/src/ndf/domains/records/cli.py`、`plugins/ndf/src/ndf/domains/records/close_release.py`、`plugins/ndf/src/ndf/domains/records/cleanup_stage.py`、`plugins/ndf/src/ndf/domains/records/requirements_cmd.py`、`plugins/ndf/src/ndf/domains/materials/cli.py`、`plugins/ndf/src/ndf/domains/release/acceptance_record.py`、`plugins/ndf/src/ndf/domains/release/record_read.py`、`plugins/ndf/src/ndf/core/release_record.py`、`plugins/ndf/src/ndf/domains/release/record.py`、`plugins/ndf/src/ndf/domains/release/record_unversioned.py`、`plugins/ndf/src/ndf/domains/release/process_pulls.py`、`plugins/ndf/src/ndf/domains/worktree/merged_decide.py`、`plugins/ndf/src/ndf/domains/worktree/cleanup.py`、`plugins/ndf/src/ndf/domains/crossreview/leftover.py`、`plugins/ndf/src/ndf/domains/crossreview/cli_report.py`、`plugins/ndf/src/ndf/domains/crossreview/push.py`、`plugins/ndf/src/ndf/progress/units_sync.py`、`plugins/ndf/src/ndf/domains/release/assemble.py`、`plugins/ndf/src/ndf/domains/crossrefactor/local_gate.py`、`plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py`、`plugins/ndf/src/ndf/domains/docrebuild/gate.py`、`plugins/ndf/src/ndf/contracts/worker_paths_open.py`、`plugins/ndf/src/ndf/domains/hooks/guards/publish.py`、`plugins/ndf/src/ndf/progress/gate/entry.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/run_view.py`、`plugins/ndf/src/ndf/progress/design_record.py`、`plugins/ndf/contracts/hooks/guards.json`、`plugins/ndf/contracts/schemas/io/cross-review.result.schema.json`、`plugins/ndf/contracts/schemas/io/refactor.result.schema.json`、`plugins/ndf/contracts/schemas/io/release-steps.result.schema.json`、`plugins/ndf/contracts/schemas/io/document-rebuild.result.schema.json`、`plugins/ndf/contracts/templates/pr.json`、`plugins/ndf/contracts/schemas/result.schema.json`、`plugins/ndf/contracts/facts/answers.json`、`plugins/ndf/contracts/worker/kinds.json`、`plugins/ndf/contracts/schemas/ndf-settings/project.schema.json`、`plugins/ndf/skills/development-workflow/schemas/project.schema.json`、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/contracts/domains/locations.json`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/limits/redmine.read.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/docs/contracts/env.md`、`plugins/ndf/docs/contracts/files.md`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/skills/development-workflow/references/redmine.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/skills/requirements-design/SKILL.md`、`plugins/ndf/skills/requirements-design/references/spec-template.md`、`plugins/ndf/skills/worktree/SKILL.md`、`plugins/ndf/skills/implementation-plan/SKILL.md`、`plugins/ndf/skills/pr/SKILL.md`、`plugins/ndf/skills/out-of-scope/SKILL.md`、`plugins/ndf/skills/progress-tracking/SKILL.md`、`plugins/ndf/skills/progress-tracking/references/bundle-close.md`、`plugins/ndf/skills/merged/SKILL.md`、`plugins/ndf/skills/retrospective/SKILL.md`、`plugins/ndf/skills/plan-to-spec/SKILL.md`、`plugins/ndf/skills/release-verification/SKILL.md`、`plugins/ndf/skills/backlog-refinement/SKILL.md`、`plugins/ndf/skills/estimate/SKILL.md`、`plugins/ndf/tests/core/test_tracker.py`、`plugins/ndf/tests/adapters/test_redmine.py`、`plugins/ndf/tests/progress/test_tracker_redmine.py`、`plugins/ndf/tests/domains/records/test_close_redmine.py`、`plugins/ndf/tests/domains/backlog/test_issues_redmine.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_report.py`、`plugins/ndf/src/ndf/contracts/child_env.py`、`plugins/ndf/src/ndf/contracts/worker_paths.py`、`plugins/ndf/src/ndf/core/tracker_decide.py`、`plugins/ndf/src/ndf/core/ticket_copy.py`、`plugins/ndf/src/ndf/core/places.py`、`plugins/ndf/src/ndf/core/publish_decide.py`、`plugins/ndf/src/ndf/core/publish_ledger.py`、`plugins/ndf/src/ndf/core/publish.py`、`plugins/ndf/src/ndf/core/plan/queue_run.py`、`plugins/ndf/src/ndf/core/route/local_tests.py`、`plugins/ndf/src/ndf/progress/stage_prepare.py`、`plugins/ndf/src/ndf/progress/ticket_gate.py`、`plugins/ndf/src/ndf/progress/publish_gate.py`、`plugins/ndf/src/ndf/progress/gate/asking.py`、`plugins/ndf/src/ndf/progress/plan/cli_parser.py`、`plugins/ndf/src/ndf/progress/units_cli.py`、`plugins/ndf/src/ndf/progress/lane/launch.py`、`plugins/ndf/src/ndf/progress/plan/deliver.py`、`plugins/ndf/src/ndf/progress/plan/keep.py`、`plugins/ndf/src/ndf/progress/plan/release_ports.py`、`plugins/ndf/src/ndf/progress/plan/touches.py`、`plugins/ndf/src/ndf/progress/release_local.py`、`plugins/ndf/src/ndf/domains/backlog/tickets_cli.py`、`plugins/ndf/src/ndf/domains/records/close_ticket.py`、`plugins/ndf/src/ndf/domains/crossreview/fixer.py`、`plugins/ndf/src/ndf/domains/crossreview/cli.py`、`plugins/ndf/src/ndf/domains/release/cli.py`、`plugins/ndf/src/ndf/domains/crossrefactor/cli.py`、`plugins/ndf/src/ndf/adapters/git_remote.py`、`plugins/ndf/src/ndf/adapters/agents.py`、`plugins/ndf/src/ndf/adapters/claude.py`、`plugins/ndf/src/ndf/adapters/cli_floor.py`、`plugins/ndf/src/ndf/adapters/git.py`、`plugins/ndf/src/ndf/adapters/github.py`、`plugins/ndf/src/ndf/adapters/github_pulls.py`、`plugins/ndf/src/ndf/adapters/keychain.py`、`plugins/ndf/src/ndf/adapters/training_cache.py`、`plugins/ndf/src/ndf/checks/lint.py`、`plugins/ndf/src/ndf/checks/run.py`、`plugins/ndf/src/ndf/testing/behavior.py`、`plugins/ndf/src/ndf/testing/command.py`、`plugins/ndf/src/ndf/testing/slots.py`、`plugins/ndf/src/ndf/domains/docrebuild/cli.py`、`plugins/ndf/src/ndf/domains/docrebuild/drive.py`、`plugins/ndf/src/ndf/domains/entry/cli.py`、`plugins/ndf/src/ndf/domains/entry/place.py`、`plugins/ndf/src/ndf/domains/gws/__init__.py`、`plugins/ndf/src/ndf/domains/gws/check.py`、`plugins/ndf/src/ndf/domains/gws/thumbnails.py`、`plugins/ndf/src/ndf/domains/hooks/env.py`、`plugins/ndf/src/ndf/domains/hooks/outbox.py`、`plugins/ndf/src/ndf/domains/hooks/reply_judge.py`、`plugins/ndf/src/ndf/domains/project/measure_ci.py`、`plugins/ndf/src/ndf/domains/project/measure_repo.py`、`plugins/ndf/src/ndf/domains/records/gws.py`、`plugins/ndf/src/ndf/domains/records/preflight.py`、`plugins/ndf/src/ndf/domains/relay/account_login.py`、`plugins/ndf/src/ndf/domains/relay/account_metered.py`、`plugins/ndf/src/ndf/domains/relay/lane_question.py`、`plugins/ndf/src/ndf/domains/relay/pending.py`、`plugins/ndf/src/ndf/domains/relay/seats.py`、`plugins/ndf/src/ndf/domains/relay/subcommand.py`、`plugins/ndf/src/ndf/domains/release/delivery_confirm.py`、`plugins/ndf/src/ndf/domains/release/ndf_settings.py`、`plugins/ndf/src/ndf/domains/settings/delegate_run_cli.py`、`plugins/ndf/src/ndf/domains/worktree/container.py`、`plugins/ndf/contracts/workflow/progress.json`、`plugins/ndf/contracts/workflow/context.schema.json`、`plugins/ndf/tests/core/test_publish_check.py`、`plugins/ndf/tests/progress/test_ticket_gate.py`、`plugins/ndf/tests/domains/hooks/test_publish_guard.py`、`plugins/ndf/tests/core/plan/test_publish_step.py`、`plugins/ndf/tests/contracts/test_child_env.py` |

## 人へ残す判断

| 判断 | 当たるレッドライン | なぜ当たるか |
| --- | --- | --- |
| Redmine の API キーを環境変数から読み、設定の URL へヘッダーで送る。送るのは、設定の URL が利用者の環境変数 `REDMINE_URL` と一致したときだけにする | C1（秘密に触れる操作。漏れると取り消せない） | NDF が利用者の秘密を読んで外へ送る処理を新しく足す。承認の対象は「キーを、利用者が `REDMINE_URL` に置いた送り先へだけ送ること」で、追跡される設定の変更だけでは送り先が変わらない。NDF が起動する子のプロセスからはキーを除く。ただし、中継が利用者の会話（conductor のセッション）を起動するときは渡したままにする。実行の基盤が自分で起動するサブエージェントやツールの子のプロセスには、NDF からはキーを除けず、読める状態が残る |
| `redmine` のチケットから書いた要求仕様書・設計書・実装計画・確定仕様書の各版を、GitHub に初めて出す前に、送り先のリポジトリとブランチと版を示して置いてよいかを人に問う（「GitHub に置く前の承認」）。既存の承認ゲートで同じ送り先と版を承認していれば問い直さない | C3（利用者のデータを変える・移す） | Redmine で書かれた要求の内容を、見られる人の範囲が違いうる GitHub へ移す。何を置いてよいかは機械では決められない（「要求仕様書に載せるもの」）。機械で照合するのは `issues/` の下・確定仕様化の出力・範囲で変わった Markdown のファイルと、そこから移したとみなしたファイルだけで、コード・テストなどほかのファイルへ Redmine の内容を写さないことは手順書と Pull Request のレビューに任せる |
| `redmine` の公開の承認とチケット記録の削除（C3・C4）で、人の回答を今の承認ゲートと同じ経路と強さで受ける | C3・C4 | 今の承認ゲートは、工程を進める AI が同じ OS の利用者で回答のコマンドを打つことを、記録の仕組みでは区別できない。この設計は Codex・Factory・レーンでも同じ工程を使えるよう、今の経路に合わせた。回答元を AI から書き換えられないようにする仕組みは、NDF の承認ゲート全体の課題として別の Issue にする（起票の案は cross-review の結果に添えた） |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 利用先の Redmine の応答 | 利用先のバージョンで `GET /issues/<番号>.json` が題と本文を返すかは、接続していないので分からない。リリース後に利用先が実在のチケット 1 件で確かめる |
| 起票の送り先のページ | `<url>/projects/<プロジェクト>/issues/new` が利用先で開くかは確かめていない。リリース後の同じ確認で分かる |
| 利用先の本文の大きさ | 1 MiB を超える応答は読めない。超えるチケットがあるかは、利用して分かる |
| レーンのセッションからの読み取り | 耐久ワークフロー（`ndf lanes run`）はキーを除いた環境で動くので、そこから起動したレーンのセッションはキーを持たない。そのセッションで Redmine を読む操作は `precondition` で止まる。オーガナイザーの運用で困るかは、利用して分かる |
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
