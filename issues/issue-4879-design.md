# cross-refactoring: 1 回の実行が理由の分かる終わり方に達し、止まっても続きから進めるようにする（#4879）

これまで cross-refactoring は 4 回に 3 回が途中で止まり、打ち直しても続かず、人か AI が工程を手で閉じていました。この設計では、終わり方を完了・責了・見送りの 3 つにし、人にしか直せない停止は打ち直すと続くようにします。あわせて、静的解析とベースブランチのマージを実行の中へ入れ、改善の項目を予算と効き目で選びます。採らなかった案は [issue-4879-design-decisions.md](issue-4879-design-decisions.md)、調べた標準・製品・ライブラリは末尾の「外部の調査」にあります。

## 今の姿

何が起きたか・目的・受け入れ条件は、要求の SSOT である要求仕様書（[issue-4879-requirements.md](./issue-4879-requirements.md) ）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

次の図はこれまでの流れに、この設計で変える所を重ねたものである。矢印の「変える」はこの設計で変える所を示す。「全体の静的解析」は、この設計で足す。

```mermaid
graph TD
    L[起動の組み立て<br/>PR と範囲をシェルで求める] -->|変える| R[ndf refactor run]
    R --> P[提案と計画<br/>予算だけで選ぶ] -->|変える| I[項目ごとの実装と検証<br/>変えたファイルの静的解析だけ]
    I -->|足す| LG[全体の静的解析]
    LG --> F[最終ゲート<br/>push して CI を待つ] -->|変える| E[終わり方<br/>完了か停止]
    E --> C[計画のコメント<br/>項目だけを載せる]
```

2026-12-01 の `origin/main`（NDF 11.0.63）で、要求仕様書の根本原因の表に加えて次を確かめた。パスは `plugins/ndf/src/ndf/` から。

| 事実 | 確かめ方 | 設計への影響 |
| --- | --- | --- |
| 既定の起動は最終ゲートに `--required` だけを渡し、`--ci-test` を渡さない。そのため CI のテストが落ちても「テスト以外の失敗」（`check_failed`）と読まれ、直しを一度も試さずに停止する | `progress/refactor_values.py` の `_default_launch`、`adapters/ci.py` の `Reading` | テストのチェックの名前を起動へ渡す |
| テストのチェックを指す設定キー `test.ci.check` はスキーマと用語集にあるが、11 系のコードは読まない | `plugins/ndf/src` を `test.ci.check` の読み方で検索して 0 件 | 新しいキーを足さず、このキーを読む |
| `check` のプランは `--sync-command` を足すが、`ndf refactor run` の引数の解析は受けない | 解析器へ渡して終了コード 2 を確かめた | この設計の範囲の外（作業の報告に載せる） |
| 残っている実行の記録の採った項目（Python 534 件）のうち、197 件は着手の時点の対象の関数が複雑度 5 未満かつ 20 行未満だった | `lizard` 1.26.1 で、各項目の起点のコミットの対象の関数を測った | 効き目の基準の材料にする |

これまでの停止と再開の失敗に共通する原因は、次の 2 つである。

- 打ち直しのたびに変わる値（差分から作る対象のファイルの一覧・手元のブランチ・既にある作業場所）を、前の実行と比べずに使うか、一致を求めた
- 実行の終わりが「完了」か「例外・停止」の 2 つで、最終ゲートが通らないときの扱いと記録の形が無かった

## 文脈と制約

- 実行のエントリポイントは `ndf refactor run` の 1 つで、cross-refactoring のプラン・`check` のプラン・単独起動が同じコマンドを打つ
- PR の履歴を書き換えず、強制 push をしない（要求の非機能の条件）
- CI テストの設定（`test.ci.only`）があるリポジトリでは、手元で全体テストを実行しない
- このリポジトリの検査の名前とコマンドを、NDF の既定に書かない
- cross-review と同じ役割の処理（終わり方の語・責了の記録の形・作業場所の同期・CI の読み方）は 1 か所に置く
- `domains/crossrefactor/drive.py` は 983 行で、ファイルの行数の上限（1,000 行）に近い。足す処理は新しいモジュールに置く

## 解き方の全体像

```mermaid
graph TD
    S[対象の PR を決める] --> M[作業場所を合わせ<br/>ベースをマージ]
    M --> P[提案と計画<br/>効き目の基準と予算で選ぶ]
    P --> I[項目の実装と検証]
    I --> L[全体の静的解析<br/>直すか取り消す]
    L --> G[push して CI を待つ]
    G -->|すべて成功| D[完了]
    G -->|残る失敗は前からのものだけ| SO[責了]
    G -->|直しの上限でも自分の失敗が残る| W[見送り]
    G -->|人にしか直せない| H[停止。打ち直すと続く]
```

- この設計では、PR・対象範囲・ベースブランチを `ndf refactor run` が自分で決め、起動の側はブランチとマージ先だけを渡すようにする
- この設計では、打ち直しで、利用者が指定した引数だけを前の実行と比べる。作業場所は消さず、進んだ先頭をマージして続ける
- この設計では、工程を完了・責了・見送りのどれかで終える。どの終わり方でも、実行の前に成功していた必須のチェックを失敗のまま残さない
- この設計では、採った理由・見送った理由・効き目の前後の値を、PR の計画のコメントと実行の記録に残す

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| NDF の cross-refactoring（`ndf-cross-refactoring`） | 実行の終わり方・責了・見送り・改善項目・開始時の先頭・効き目の基準 |
| NDF の cross-review（`ndf-cross-review`） | 責了。終わり方の語と記録の形だけを共有し、条件はそれぞれが持つ（共有カーネル） |

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 実行 | `ndf refactor` | 状態ファイル | 改善項目・見送った提案・自分のコミットの記録 | 開始時の先頭・最終ゲートの記録・終わり方・効き目の値 |
| 実行の履歴 | `ndf refactor` | 履歴のファイル（追記だけ） | 実行の行・取り消しの行・終わり方の行 | NDF のバージョン |

「自分のコミットの記録」は、この実行の担当か NDF が作ったコミットを、`(起点, 終点)` の組の並びで持つ。取り消しと保護の検査は、この記録のコミットだけを対象にする。

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | 実行 | PR へ送るコミットは、手元の静的解析で自分の違反が無い | push せず、直すか取り消す。取り消し切っても残れば見送り |
| I2 | 実行 | 作業場所の HEAD は、担当を起動する前に PR の今の先頭を含む | マージして含める。衝突したら停止 |
| I3 | 実行 | PR に届いていないコミットは、作業場所を合わせ直しても参照から辿れる | 参照へ保存してから合わせる。保存できなければ停止 |
| I4 | 実行 | 完了と責了の対象のコミットは、テストのチェックの失敗を持たない | 見送り |
| I5 | 実行 | どの終わり方でも、開始時の先頭で成功していた必須のチェックを、自分の変更が原因で失敗のまま残さない | 責了にせず、自分のコミットを打ち消して見送り |
| I6 | 実行 | 終わり方に達した実行の最終ゲートの記録は、`status` の値を持つ | `status` の無い記録は未実施と読み、最終ゲートからやり直す |
| I7 | 実行 | 計画ができた実行は、対象の PR に計画のコメントが 1 件ある | 書けなければ警告し、次の出口で書き直す |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | 対象の PR を決め、ベースブランチをマージした | `run` の開始 | 提案 |
| E2 | 提案を集め、効き目の基準と予算で項目を選んだ | 計画 | 実装・計画のコメント |
| E3 | 改善項目を適用し、テストと静的解析で確かめた | 項目の検証・全体の静的解析 | 最終ゲート・履歴（取り消しの行） |
| E4 | ベースブランチが進んだ | ほかの PR のマージ | 最終ゲートの衝突の確かめ |
| E5 | 最終ゲートの合否が出た | CI か手元のテスト | 終わり方の判定 |
| E6 | 実行が停止か打ち切りになった | 人にしか直せない理由・時間の上限 | 打ち直し |
| E7 | 実行が完了・責了・見送りで終わった | 終わり方の判定 | 工程・承認資料・履歴 |
| E8 | 作業場所とログを片付けた | `release`・保存の期限 | — |

## 機能一覧

| # | 機能 | 誰が使うか |
| --- | --- | --- |
| F1 | PR と範囲を指定せずに実行できる | プラン・単独起動の利用者 |
| F2 | 止まった実行を打ち直すと続く | conductor・利用者 |
| F3 | 完了・責了・見送りを区別して読める | 工程の手順・承認する人 |
| F4 | 効き目の基準と、前に取り消された理由で項目を選ぶ | 利用者 |
| F5 | 採った理由・見送った理由・落ちた確かめを PR で読める | レビューする人 |
| F6 | バージョンごとの終わり方の回数と効き目を読める | NDF の開発者 |
| F7 | AI の担当のログと空の作業フォルダが片付く | 利用者 |

## 構成要素

パスは `plugins/ndf/src/ndf/` から。

| 要素 | 責務 | 変更 |
| --- | --- | --- |
| 起動の組み立て（`progress/refactor_values.py`・`core/route/launch_scripts.py`） | ブランチ・マージ先・必須のチェック・テストのチェックを `run` の引数にする | シェルの本文をやめる |
| 駆動（`domains/crossrefactor/drive.py`） | 工程の順序を進める。判断は持たない | 変える |
| 対象の準備（`domains/crossrefactor/target.py`） | 開いた PR を決め、作業場所を合わせ、ベースブランチをマージし、対象範囲を決める | 新設 |
| 再開の判定（`domains/crossrefactor/resume_decide.py`） | 打ち直しで比べる引数と、作業場所の合わせ方を決める純粋な関数 | 新設 |
| 作業場所の同期（`core/converge/worktree.py`） | 指定のコミットをマージして含める。届いていないコミットを参照へ保存する | 足す |
| 静的解析の確かめ（`domains/crossrefactor/lint_gate.py`・`lint_decide.py`） | `kind: lint` の suite を全体に実行し、前からの違反を除き、原因のコミットの組を特定する | 新設 |
| 最終ゲート（`domains/crossrefactor/final_gate.py`・`local_gate.py`） | push と合否の確かめ。待っている PR とコミットを記録する | 変える |
| 終わり方の判定（`domains/crossrefactor/ending_decide.py`） | 落ちた確かめから、直す・責了・見送り・停止を決める純粋な関数 | 新設 |
| 終わり方の共通の部品（`core/converge/ending.py`） | 終わり方の語と、責了の記録の形 | 新設。cross-review も参照する |
| 打ち消し（`domains/crossrefactor/withdraw.py`） | 自分のコミットを新しいコミットで打ち消す | 新設 |
| 効き目の測定（`domains/crossrefactor/effect.py`・`effect_decide.py`） | 関数の複雑度と行数を測り、基準で項目を分ける | 新設 |
| 履歴（`domains/crossrefactor/allocation.py`） | 取り消しの行と終わり方の行を足し、集計を読む | 変える |
| 計画のコメント（`domains/crossrefactor/report_decide.py`・`adapters/publish.py`） | 1 件のコメントを書き、出口のたびに編集する | 変える |
| 作業場所の片付け（`domains/crossrefactor/workspace.py`） | AI の担当のログを所有の記録に載せ、片付ける | 変える |
| 承認資料（`progress/gate/asking.py`） | 工程「リファクタリング」の終わり方を載せる | 変える |

```mermaid
graph TD
    LA[起動の組み立て] --> DR[駆動]
    DR --> TG[対象の準備]
    DR --> LG[静的解析の確かめ]
    DR --> FG[最終ゲート]
    DR --> EF[効き目の測定]
    DR --> OUT[コメント・履歴]
    TG --> RS[再開の判定]
    TG --> WT[作業場所の同期]
    FG --> EN[終わり方の判定]
    EN --> CE[終わり方の共通の部品]
    DR --> WD[打ち消し]
    LG --> WD
    DR --> WS[作業場所の片付け]
```

## データ構造

状態ファイル（`rf<PR>/state.json`）に足すキーと、変えるキーは次のとおりである。

| キー | 中身 |
| --- | --- |
| `identity` | 打ち直しで比べる値（下の「入出力のコントラクト」） |
| `start_head` | 開始時の先頭（担当を起動する前の、ベースブランチをマージした後の PR の先頭） |
| `head` | 最後に記録した作業場所の HEAD。作業場所が消えていれば、ここから作り直す |
| `base_merges` | マージしたベースブランチのコミットと、マージのコミット |
| `segments` | 自分のコミットの記録 `{kind, item, start, end}` |
| `baseline` | 開始時の先頭の必須のチェックの結果（最初の push の前に 1 回読む）と、静的解析の前からの失敗 |
| `lint` | 静的解析の確かめの記録（suite・コマンド・合否・原因の組） |
| `final` | 最終ゲートの記録。`status`（`waiting`・`passed`・`failed`・`stopped`）は必ず持つ。`pr`・`head`・`checks`・`failed_checks`・停止の `kind` と理由 |
| `ending` | 終わり方（`completed`・`signed_off`・`withdrawn`）・コミット・理由・実行した確かめ |
| `plan_comment` | コメントの番号・URL・本文のハッシュ値 |
| `items[].effect` | 申告した効き目の種類、対象の測定値の前後 |
| `items[].answers_rejection` | 前の取り消しの理由への対処 |

履歴のファイル（今の `cross-refactoring-allocation.jsonl`）に、行の種類を 2 つ足す。配分の表は今も `kind: run` の行だけを読むので、変わらない。

| `kind` | 書く時点 | 持つ値 |
| --- | --- | --- |
| `rejected` | 改善項目を戻したとき（`reverted`） | `path`・`symbol`・`technique`・理由・PR |
| `outcome` | 実行の出口（完了・責了・見送り・停止） | NDF のバージョン・終わり方か停止の種類・ベースブランチのマージの有無・項目の数・効き目の前後の合計 |

設定は次の 3 か所で、新しいキーは足さない。

| 設定 | 使い方 |
| --- | --- |
| `test.ci.check` | テストのチェックの名前。無ければ、用語集の定義どおり `ci.required_checks` のすべてをテストのチェックとして扱う |
| `test.suites[]` の `kind: lint` | 手元で実行する静的解析 |
| 上限の方針 `cross-refactoring.effect-floor` | 効き目の基準の値（複雑度 5・関数の行数 20） |

## 入出力のコントラクト

### `ndf refactor run` の引数

| 引数 | これまで | この設計では |
| --- | --- | --- |
| `--pr` | 必須 | 省ける。省けば、`--branch` を head、`--base` のブランチをマージ先に持つ開いた PR を 1 件選ぶ |
| `--scope` | 必須 | 省ける。省けば、ベースブランチのリモートの最新との分岐点から PR の先頭までの差分にする |
| `--ci-test` | 既定の起動は渡さない | 既定の起動が `test.ci.check` を渡す。省けば `--required` のすべてをテストとして扱う |

`--pr` を指定した場合も、開いていて、head が `--branch`、マージ先が `--base` のブランチであることを確かめる（`--base` がコミットなら PR のマージ先を使う）。満たさなければ担当を起動せず `precondition` で停止する。

`ndf refactor history [--work DIR]` を足し、`outcome` の行を NDF のバージョンごとに集計して返す。

### 打ち直しで比べる値

| 値 | 未完了の状態を続けるとき | 完了の記録の再利用 |
| --- | --- | --- |
| `--branch`・`--base`・指定した `--scope`・`--symbols`・`--participants`・`--max-fix`・予算・候補の中身 | 比べる。違えば `invalid` | 比べる |
| `--required`・`--ci-test`・`--local-test` | 比べない（最終ゲートは今の引数で回す） | 比べる |
| 差分から作った対象範囲 | 比べない（状態の値を使う） | 比べない（PR の先頭を比べる） |
| `--safety-net-minutes` | 比べない | 比べない |

### 結果 JSON

完了・責了・見送りは、どれも `status: ok` で返し、工程は次へ進む。区別は次の値で読む。

| 場所 | 値 |
| --- | --- |
| `metrics.ending` | `completed`・`signed_off`・`withdrawn` |
| `outputs.refactor_ending` | `{ending, commit, reason, failed_checks, checks: [{suite, command, passed}], base_merged}` |
| `items[]` の `kind: final` | 最終ゲートの記録（落ちたチェックの名前を含む） |
| `summary` | 先頭に「完了」「責了」「見送り」を書く |

`outputs.refactor_ending` は、結果の出力の語彙・スプリントの文脈・工程の定義に足し、承認資料が「リファクタリングの終わり方」の欄に載せる。

停止（`status: stopped`）は、打ち直すと続くものだけになる。

| 停止の種類 | 打ち直す前にすること |
| --- | --- |
| `precondition` | 理由に示す前提（開いた PR・認証・担当の起動）を満たす |
| `base_conflict` | 理由に示す作業場所か PR のブランチで衝突を解き、コミットする |
| `push_rejected` | push を断られた原因を直す |
| `fix_limit` | `--safety-net-minutes` を大きくする |
| `wait_timeout`・`ci_pending`・`infra_wait` | CI が終わるのを待つ |
| `work_stopped`・`usage_limit`・`transient` | 担当を起動できる状態にする |
| `invalid`・`store_broken` | 引数か状態ファイルを直す |

`test_failed`・`check_failed`・`refused`（最終ゲート修正が範囲の外を変えた）は、最終ゲートの停止の種類ではなくなる。

### 計画のコメント

PR に 1 件だけ置き、計画ができた時点で書いて、出口のたびに編集する。載せるものは次のとおりである。

- 終わり方（実行中・完了・責了・見送り・停止と理由）、ベースブランチのマージの有無、予算
- 採った項目の表: 対象・要約・状態・採った理由（グレード・提案した担当の数・効き目の種類と測定値）・効き目の前後
- 見送った提案の表: 対象・要約・理由（すべて）
- 最終ゲート: 待った PR とコミット、落ちたチェックの名前。責了なら実行した確かめのコマンドと成否

AI の出力ログの中身と、静的解析の出力は載せない。

## 処理の流れ

### 開始と打ち直し

```mermaid
graph TD
    A[PR を決める] --> B{作業場所があるか}
    B -->|無い| C[作る]
    B -->|ある| D{状態があり<br/>start_head が<br/>PR の先頭の祖先か}
    D -->|いいえ| E[届いていないコミットを<br/>参照へ保存し、今の先頭へ]
    D -->|はい| F[途中の工程を起点へ戻し<br/>PR の先頭をマージ]
    C --> G{自分のコミットが<br/>あるか}
    E --> G
    F --> G
    G -->|無い| H[ベースが進んでいれば<br/>マージして push]
    G -->|ある| I[続き。衝突は<br/>最終ゲートで確かめる]
```

- 作業場所の `work` に追跡ファイルの未コミットの変更があれば、打ち切られた担当の途中の変更とみなして戻す。マージが途中（`MERGE_HEAD` がある）なら、人が解いている衝突として `precondition` で停止し、何も変えない
- 打ち切られた最終ゲート修正・静的解析の修正・フレーキーの直しは、起動の前に記録した起点へ戻してからやり直す。範囲の検査を通っていないコミットを送らないためである
- 参照の名前は `refs/ndf/refactor/pr<PR>/<時刻>` とし、結果の `items` と標準エラーに出す

### 静的解析の確かめと最終ゲート

```mermaid
graph TD
    S[全体の静的解析] --> Q{自分の違反}
    Q -->|ある| FX[修正担当が直す<br/>--max-fix まで]
    FX --> S
    FX -->|直らない| RV[原因の項目を取り消す]
    RV --> S
    Q -->|無い| P[push]
    RV -->|取り消し切っても残る| W[見送り]
    P --> CI[必須のチェックを待つ]
    CI --> J{終わり方の判定}
    J -->|直す| FF[最終ゲート修正] --> S
    J -->|完了・責了| OK[記録して終える]
    J -->|見送り| W
    J -->|停止| ST[記録して停止]
```

静的解析の失敗は、同じ suite を開始時の先頭でも実行し、前からの失敗と自分の違反に分ける。開始時の先頭でも落ちる suite の扱いは、次のとおりである。

- `scope_command` がある: 変えたファイルごとに比べる
- `scope_command` が無い: 前からの失敗として記録する

原因は、自分のコミットの記録の `(起点, 終点)` の組から特定する。組の終点を二分探索し、最初に落ちる組を原因にする。原因の項目の打ち消しが衝突する場合は、後の組から順に打ち消す。

### 終わり方の判定

「自分の失敗」は、落ちた必須のチェックのうち次の 2 つである。

- テストのチェック
- テスト以外のチェックで、開始時の先頭で失敗（`failure`・`timed_out`）していなかったもの。開始時の結果が分からない場合も自分の失敗にする

上から順に当て、最初に当たった行で決める。

| 最終ゲートの結果 | 決め方 |
| --- | --- |
| 必須のチェックがすべて成功 | 完了 |
| CI が終わらない・必須のチェックが現れない・push を断られた | 停止 |
| PR がベースブランチと衝突している | ベースブランチをマージして次の周。マージに衝突があれば `base_conflict` で停止 |
| 自分の失敗が無い（残る失敗は前からのテスト以外のチェックだけ） | 責了。直しは試さない |
| 自分の失敗があり、直しの回数が残る | 最終ゲート修正。範囲の外を変えた修正は戻して 1 回に数える |
| 自分の失敗があり、直しの回数の上限 | 見送り |

手元の経路（`--local-test`）は、次の表で決める。この経路に責了は無い。落ちるものがテストだけだからである。

| 手元のテストの結果 | 終わり方 |
| --- | --- |
| テストに合格するか、送る変更が無い | 完了 |
| 直しの上限でも落ちる suite がある | 見送り |
| 基準側でも落ちる suite がある | 見送り |

### 見送りの打ち消し

1. 自分のコミットを PR へ送っていなければ、参照へ保存して push しない
2. 送っていれば、記録のコミットを新しい順に打ち消し、打ち消しを 1 つのコミットにして push する。ベースブランチのマージと、PR の先頭のマージは打ち消さない
3. 記録のコミットが触ったファイルが `start_head` と同じ内容に戻ったこと（後のマージが変えたファイルを除く）を確かめ、結果に載せる
4. 打ち消しが衝突したら `base_conflict` で停止する

見送りで終わった実行の項目は、状態を「戻した」にする。履歴の取り消しの行は、静的解析か項目の検証で原因と特定できた項目だけに書く。

### 効き目で選ぶ

計画の担当は、項目ごとに効き目の種類（`complexity`・`length`・`duplication`）を返す。選ぶ順は次のとおりで、残った項目に今と同じ予算の選び方を当てる。

| 条件 | 扱い |
| --- | --- |
| 効き目の種類がどれも無い | 見送る（効き目の基準に当たらない） |
| `complexity`・`length` で、対象の関数の複雑度が 5 未満かつ行数が 20 未満 | 見送る |
| `duplication` で、重なる相手の場所（`duplicate_of`）が無いか実在しない | 見送る |
| 同じ対象と手法が前に取り消され、`answers_rejection` が空 | 見送る（前の理由を添える） |
| 測れない（`lizard` が対応しない言語・関数でない対象） | 基準を当てず、「未測定」と記録して残す |

計画の担当が結果を返さず提案をそのまま項目にする場合は、効き目の種類を求めず、測定値の基準だけを当てる。前の取り消しは提案の指示文にも載せる。

効き目の前後の値は、採った項目の対象の関数の複雑度と行数（後は、対象とこの項目が足した関数の最大）と、変えたファイルの行数の合計である。

## 非機能の実現方式

| 大項目 | 条件 | 実現方式 |
| --- | --- | --- |
| 性能・拡張性 | 手元で足すのは静的解析だけ | 全体テストは足さない。静的解析は push の前にだけ全体を実行する。このリポジトリの実測は `ndf check` が 47 秒、ほかは各数秒 |
| 運用・保守性 | 終わり方・停止の理由・マージの有無が記録から区別できる | 状態ファイル・結果 JSON・`outcome` の行の 3 か所に同じ値を持つ |
| セキュリティ | 履歴を書き換えない。ログの中身を公開しない | マージと打ち消しのコミットだけを使う。コメントはチェックと suite の名前と成否だけを載せる |
| システム環境 | どのリポジトリでも設定で働く | suite とテストのチェックは設定から読む。静的解析の設定が無ければ確かめを飛ばす |

## 決定の記録

決定は [issue-4879-design-decisions.md](issue-4879-design-decisions.md) にある。

## 影響と危険

- **働く範囲**: このリポジトリと、NDF を使うすべてのリポジトリの `ndf refactor run`
- **プロジェクトごとに違うもの**: テストのチェック（`test.ci.check`）、静的解析（`test.suites[]`）、必須のチェック（`ci.required_checks`）は設定で受ける
- **当たるモード**: `standard`・`legacy-refactor` の工程「リファクタリング」と、単独起動
- **壊れうる箇所**: 手元の最終ゲート（`local_gate.py`）は、載せ直し（cherry-pick）からマージへ変わる。保護するファイルの検査は記録のコミットだけを見るように変える。現状固定のテストを先に置く
- **書きかけの文書**: https://github.com/devbasex/ai-plugins/issues/3483 の設計（古い作業場所を退避する）は実装されていない。この設計が置き換える
- **同じファイルを触る別の変更**: cross-review の責了の記録（`domains/crossreview`）が、共通の部品を参照するようになる
- **所要**: 静的解析の確かめと原因の特定の分、1 回の実行の時間が延びる。cross-refactoring のプランのステップの上限で打ち切られても、打ち直すと続く
- **前からの違反**: `scope_command` の無い suite が開始時の先頭で落ちていると、その suite の新しい違反は手元で分からない。結果と計画のコメントに suite の名前を載せ、CI の結果は終わり方の判定が読む
- **効き目の基準**: 測定値が小さい対象への改名や説明変数の導入は、採られなくなる

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 必須のチェックとテストの suite を持つ | 静的解析の確かめと終わり方の判定が働く。`test.ci.check` が無ければ、必須のチェックの失敗があるときは責了にならず見送りになる | 無し |
| モバイルアプリ | Swift・Kotlin・Dart。手元の経路のことがある | 効き目は `lizard` が対応する言語で測る。手元の経路は完了か見送りで終わる | 無し |
| 業務文書だけ | コードの差分が無い | 工程の条件で飛ばすので、変わらない | 無し |

### このリポジトリだけの事情

| 値 | 置く所 | 持つ Issue |
| --- | --- | --- |
| テストのチェック `pytest` | `.ndf/project.json` の `test.ci.check` | #4879 |
| `ndf check` と用語の検査の suite 2 件（`ci_exempt` の用語のワークフローの行は外す） | `.ndf/project.json` の `test.suites` | https://github.com/devbasex/ai-plugins/issues/4877 |

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| 実行の終わり方 | `ndf refactor run` が工程を終える形。完了・責了・見送りの 3 つで、停止は含めない | 追加 |
| 責了 | cross-refactoring では、自分の失敗が無く、残る必須のチェックの失敗が実行の前からのものだけのとき、改善項目を残して終える終わり方 | 追加（`ndf-cross-refactoring` の意味） |
| 実行の見送り | 自分の失敗が直らないとき、この実行の変更を打ち消して理由を残して終える終わり方 | 追加 |
| 開始時の先頭 | 担当を起動する前の、ベースブランチをマージした後の PR の先頭のコミット。前からの失敗をここで比べる | 追加 |
| 効き目の基準 | 改善項目を採る前に当てる条件。減らすもの（複雑度・行数・重複）の申告と、対象の測定値 | 追加 |

この設計では作業場所を退避せず、マージして続ける。そのため「古い起点」「退避した作業場所」「退避の途中のマーカー」を用語集から外す。この 3 語は https://github.com/devbasex/ai-plugins/issues/3483 の設計が足した。

## テスト設計

テストは `plugins/ndf/tests/domains/crossrefactor/` と `plugins/ndf/tests/progress/` に置く。

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1・I6 | どの停止の後の打ち直しも、提案・計画・実装を起動せず最終ゲートから続く。停止の記録に種類がある | 停止の記録を空にする |
| 2 | 実装がファイルを足した後・ベースが進んだ後・マージの後の打ち直しが断られない | 差分から作る範囲を比べる値に入れる |
| 3 | 打ち切りの後の打ち直しで、終えた項目の担当を起動しない | 打ち直しで状態を空にする |
| 4・I2・I3 | 先頭が進んでいれば今の先頭を含んでから担当を起動する。状態が無い場合は届いていないコミットが参照に残る | 既にある作業場所を比べずに使う。参照を作らずに合わせる |
| 5 | 1〜4 の各場面が、ファイルと作業場所を人が触らずに通る | 途中の変更が残る作業場所で停止する |
| 6 | 直しの上限でも通らない実行が `ok` で責了か見送りになる | 上限で `stopped` を返す |
| 7 | 責了の結果とコメントに、終わり方・コミット・確かめのコマンドと結果がある。承認資料の欄が責了と完了を分ける | 責了を完了と同じ値で返す |
| 8・I4 | テストのチェックが失敗していれば完了にも責了にもならない。`test.ci.check` が無ければ必須の失敗はテストとして扱う | テストの失敗を前からのものとして責了にする |
| 9・I5 | 見送りの後、記録のコミットが触ったファイルが開始時の内容へ戻る。理由が結果とコメントにある | 打ち消しを省く。ほかの人のコミットを打ち消す |
| 10・12 | push の前に、`scope_command` の無い suite を含むすべての静的解析が実行される | `scope_command` を持つ suite だけを実行する |
| 11・I1 | 違反が残るコミットは push されない。直らなければ原因の項目だけが戻る | 違反を残して push する。全項目を戻す |
| 13 | テスト以外の失敗の名前が記録とコメントに載り、直しを試す | テスト以外の失敗で直ちに停止する |
| 14 | 静的解析の設定が無くても停止しない | suite が無いと停止する |
| 15 | 担当の起動の前にベースをマージする。衝突があれば担当を起動しない | マージを最終ゲートまで遅らせる |
| 16 | 途中でベースが進んでも項目が残る。衝突を解いて打ち直すと続く | 項目を戻してマージする |
| 17 | 手元のベースが古くても、マージで入ったファイルが範囲に入らない | 手元のブランチ名との差分を使う |
| 18 | マージ済みの PR や、マージ先の違う PR では担当を起動しない | ブランチ名だけで PR を引く |
| 19 | CI を待つ前に、待つ PR とコミットが出力と状態ファイルにある | 待ちの後に記録する |
| 20 | 前に取り消された対象と手法は、対処の理由が無ければ見送る | 履歴を読まない |
| 21 | 予算に入っても基準に満たない提案が、理由つきで見送られる | 予算だけで選ぶ |
| 22 | 採った項目の前後の値が記録され、`history` がバージョンごとに返す | 後の値を書かない |
| 23・24・I7 | 見送った提案の理由がすべて載る。打ち切りでもコメントがある | 出口でだけコメントを書く |
| 25 | 指示のテンプレートとコードに、項目の番号の検査の食い違いが無い（手動の確認） | — |
| 26 | `release` の後に担当のログと空のフォルダが残らず、利用者が置いたファイルは残る | ディレクトリごと消す |
| 27 | 衝突も失敗も無い実行は完了で終わる | 静的解析の前からの失敗で見送る |
| 28 | リリースの後に実測する（要求の「リリース後の確認の計画」） | — |

詳細設計（ファイル・関数の粒度）は、後のステップが `issue-4879-design-detail.md` に書く。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4879 | 実装する | — | `plugins/ndf/src/ndf/domains/crossrefactor/drive.py`、`plugins/ndf/src/ndf/domains/crossrefactor/target.py`（新設）、`plugins/ndf/src/ndf/domains/crossrefactor/resume_decide.py`（新設）、`plugins/ndf/src/ndf/domains/crossrefactor/lint_gate.py`（新設）、`plugins/ndf/src/ndf/domains/crossrefactor/lint_decide.py`（新設）、`plugins/ndf/src/ndf/domains/crossrefactor/ending_decide.py`（新設）、`plugins/ndf/src/ndf/domains/crossrefactor/withdraw.py`（新設）、`plugins/ndf/src/ndf/domains/crossrefactor/effect.py`（新設）、`plugins/ndf/src/ndf/domains/crossrefactor/effect_decide.py`（新設）、`plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py`、`plugins/ndf/src/ndf/domains/crossrefactor/final_gate_decide.py`、`plugins/ndf/src/ndf/domains/crossrefactor/local_gate.py`、`plugins/ndf/src/ndf/domains/crossrefactor/report_decide.py`、`plugins/ndf/src/ndf/domains/crossrefactor/items_decide.py`、`plugins/ndf/src/ndf/domains/crossrefactor/prompt_decide.py`、`plugins/ndf/src/ndf/domains/crossrefactor/allocation.py`、`plugins/ndf/src/ndf/domains/crossrefactor/allocation_history_decide.py`、`plugins/ndf/src/ndf/domains/crossrefactor/workspace.py`、`plugins/ndf/src/ndf/domains/crossrefactor/launch.py`、`plugins/ndf/src/ndf/domains/crossrefactor/store.py`、`plugins/ndf/src/ndf/domains/crossrefactor/cli.py`、`plugins/ndf/src/ndf/core/converge/worktree.py`、`plugins/ndf/src/ndf/core/converge/ending.py`（新設）、`plugins/ndf/src/ndf/domains/crossreview/finish_decide.py`、`plugins/ndf/src/ndf/adapters/publish.py`、`plugins/ndf/src/ndf/core/route/launch_scripts.py`、`plugins/ndf/src/ndf/progress/refactor_values.py`、`plugins/ndf/src/ndf/progress/gate/asking.py`、`plugins/ndf/contracts/schemas/result.schema.json`、`plugins/ndf/contracts/workflow/context.schema.json`、`plugins/ndf/contracts/workflow/stages/refactor.json`、`plugins/ndf/contracts/limits/cross-refactoring.effect-floor.json`（新設）、`plugins/ndf/pyproject.toml`、`plugins/ndf/uv.lock`、`plugins/ndf/skills/cross-refactoring/SKILL.md`、`plugins/ndf/skills/cross-refactoring/docs/01-state-and-propose.md`、`plugins/ndf/skills/cross-refactoring/docs/02-plan-and-implement.md`、`plugins/ndf/skills/cross-refactoring/docs/04-verify-and-report.md`、`plugins/ndf/skills/cross-refactoring/prompts/add-tests.md`、`plugins/ndf/skills/cross-refactoring/prompts/implement.md`、`plugins/ndf/skills/cross-refactoring/prompts/fix.md`、`plugins/ndf/skills/cross-refactoring/prompts/final-fix.md`、`plugins/ndf/skills/development-workflow/references/approval-request.md`、`.ndf/project.json`、`plugins/ndf/tests/domains/crossrefactor/test_drive.py`、`plugins/ndf/tests/domains/crossrefactor/test_resume.py`（新設）、`plugins/ndf/tests/domains/crossrefactor/test_lint_gate.py`（新設）、`plugins/ndf/tests/domains/crossrefactor/test_ending.py`（新設）、`plugins/ndf/tests/domains/crossrefactor/test_effect.py`（新設）、`plugins/ndf/tests/route/test_templates.py` |

## 人へ残す判断

| 判断 | 当たるレッドライン | なぜ当たるか |
| --- | --- | --- |
| このリポジトリの `.ndf/project.json` に、`test.ci.check`・静的解析の suite 2 件を足し、`ci_exempt` の用語の行を外すか | C7 | 利用者の設定を書き換える。設計の承認で見て、変更は実装の中に置く |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 効き目の基準の値 | 複雑度 5・20 行で、採る項目がどれだけ減り、残る項目の効き目がどう変わるかは、リリースの後の `outcome` の行で分かる |
| 責了と見送りの割合 | 開始時の先頭の必須のチェックの結果が分からない場面の頻度は、リリースの後の実行の記録で分かる |
| 静的解析の確かめの所要 | 原因の特定を含む所要は、違反が出る実行で分かる |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | 複雑度の定義と、マージと打ち消しの振る舞いは標準と git の仕様で決まる |
| 主要な製品 | 調べる | 前からの失敗と新しい失敗の分け方、ベースの追従、効き目の測り方を比べる |
| ライブラリとサービス | 調べる | 効き目の測定と、静的解析の実行を自作するかを決める |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | NIST SP 500-235（McCabe の循環的複雑度） | 関数の分岐の数の測り方。原典の上限 10 には裏付けがあり、条件次第でより高い上限も使われる | 複雑度を効き目の値にする。基準は「直す価値がある下限」なので 10 より低くする | https://nvlpubs.nist.gov/nistpubs/Legacy/SP/nistspecialpublication500-235.pdf （2026-12-01） |
| STD2 | `git revert` | 既存のコミットを打ち消す新しいコミットを作る。履歴は残る | 見送りは revert で打ち消す | https://git-scm.com/docs/git-revert （2026-12-01） |
| STD3 | `git merge` / `git merge-base --is-ancestor` | 祖先の判定は 0・1・その他。マージは両方の履歴を残す | 作業場所の同期はマージにする | 手元の git 2.53.0 と https://git-scm.com/docs/git-merge-base （#3483 の設計の調査。2026-11-14） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | SonarQube（Clean as You Code） | 合否は新しいコードの指摘で決め、前からのコードは条件にしない | 自分の失敗と前からの失敗を分ける | https://docs.sonarsource.com/sonarqube-server/10.6/user-guide/clean-as-you-code （2026-12-01） |
| PRD2 | GitHub の merge queue | 最新のベースと組み、必須のチェックが落ちるか衝突すれば PR をキューから外し、理由を残す | 直らない変更は外して理由を残し、先へ進む（見送り） | https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/merging-a-pull-request-with-a-merge-queue （2026-12-01） |
| PRD3 | GitHub の「Update a pull request branch」 | ベースの先頭を PR のブランチへマージする。履歴を書き換えない | ベースの追従はマージにする | https://docs.github.com/en/rest/pulls/pulls （2026-12-01） |
| PRD4 | CodeScene ACE | AI のリファクタリングの前後で品質の指標を比べ、改善を客観的に確かめる | 前後の値を記録する | https://arxiv.org/html/2507.03536v1 （2026-12-01） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | lizard | 1.26.1 | MIT | 2026-11-16 | 無し | 満たす。多言語の関数の複雑度・行数・行の範囲を返す。対応しない拡張子も別の言語の解析部で読むため、`get_reader_for` が `None` の場合は測らない（実行して確かめた） | https://pypi.org/pypi/lizard/json （2026-12-01） |
| LIB2 | radon | 6.0.1 | MIT | 2023-03-26 | 無し | Python だけ | https://pypi.org/pypi/radon/json （2026-12-01） |
| LIB3 | complexipy | 9.0.0 | MIT | 2026-11-13 | 無し | Python の認知的複雑度だけ | https://pypi.org/pypi/complexipy/json （2026-12-01） |
| LIB4 | jscpd | 5.4.3 | MIT | 2026-11-08 | 無し | 重複の検出。Node の実行環境が要る | https://registry.npmjs.org/jscpd （2026-12-01） |
| LIB5 | pre-commit | 4.7.0 | MIT | 2026-10-12 | 無し | 検査の実行の枠組み。利用先に別の設定ファイルを求め、今の `test.suites` と二重になる | https://pypi.org/pypi/pre-commit/json （2026-12-01） |
| LIB6 | reviewdog | 0.21.3 | MIT | 2026-11-07 | 無し | 指摘を差分の行に絞る手段。行に出ない検査（行数の上限・生成物の一致）を扱えない | https://api.github.com/repos/reviewdog/reviewdog/releases/latest （2026-12-01） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| 責任校了の公的な定義 | 「責任校了 責了 印刷 校正 意味」を検索 | 定義を示すページに当たらなかった。意味は要求仕様書の前提 1 に依る |

調べた量: 候補 13 件・取得の試み 18 回。
