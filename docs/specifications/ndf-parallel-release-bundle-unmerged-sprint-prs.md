# まとめたリリース: main に入っていないスプリントの PR も、1 回の承認で出す

並列開発のまとめたリリースでは、耐久ワークフローがまとめたスプリントの PR を本番ブランチの先頭から切ったブランチへ順に入れ、その 1 本の PR を承認とマージの対象にする。バージョンを上げる変化があれば版上げのコミットを足して版上げの PR に、無ければ版上げのコミットを持たないまとめの PR にする。利用者がこの PR を 1 回承認してマージキューが入れると、中のスプリントの PR の HEAD が本番ブランチから辿れるようになり、GitHub がそれらをマージ済みにする。

由来は #5119（ https://github.com/devbasex/ai-plugins/issues/5119 ）と、その実装の PR 5319（ https://github.com/devbasex/ai-plugins/pull/5319 ）である。まとめたリリースの全体（リクエスト・提示のプラン・見守りプロセス）は [ndf-parallel-unattended-progress.md](ndf-parallel-unattended-progress.md) が正で、この文書はそのうち組み立て・承認の後のマージ・リクエストごとの結果を持つ。オーガナイザーとレーンの手順は `development-workflow` の `references/parallel.md` の「まとめたリリース」、CD の workflow の写しの移行は `release` の `references/release-workflow.md` が正である。

## 用語

用語の定義の正は用語集にある。索引は [docs/glossary.md](../glossary.md)（`docs/glossary/glossary.json` から作る）で、リリースの語は [docs/glossary/ndf-release.md](../glossary/ndf-release.md) にある。「版上げの PR」と「まとめの PR」の定義はこの文書を出典にする。この文書で使う主な語は次のとおりである。

| 用語 | この文書での意味 |
| --- | --- |
| レーン | 並列開発計画の中で、1 つの課題のスプリントを最後まで進める作業の列。レーンごとにスプリントの PR を 1 本持つ |
| 耐久ワークフロー | 並列開発計画の記録を見守り、次に打つ処理を自動で進める仕組み（`progress/plan/`）。止まっても記録から続きを打つ |
| 観測 | 耐久ワークフローが計画の記録と GitHub を読み、次に打つ処理を決める 1 回 |
| 世代 | 耐久ワークフローが 1 回の組み立てでまとめたリクエストの組。開始の記録（`release_assembly_started`）を 1 件書くごとに 1 つ増える |
| 承認の対象の PR | 版上げの PR かまとめの PR。利用者の承認と、マージキューでのマージの対象になる 1 本 |
| 反映のコミット | 承認の対象の PR が本番ブランチへ入ったコミット。マージ済みならマージのコミット、`strict` の squash で閉じて入れたならその正規のコミット |
| `heads` | レーンがリリースのリクエストを書く時点に保存した、スプリントの PR の HEAD（PR の番号の文字列 → 40 桁の SHA） |
| `returned` | 耐久ワークフローがレーンへ返す「出し直し」の回答。レーンは今の HEAD で新しいリクエストを出す |

## 構成要素

| 要素 | 場所 | 責務 |
| --- | --- | --- |
| CD の workflow | `.github/workflows/release-cd.yml`・`.github/workflows/ndf-release-reusable.yml`・テンプレート `plugins/ndf/skills/release/assets/workflows/ndf-release.yml` | 入力 `prs`（`<番号>@<40 桁の SHA>` を空白で並べた文字列）を `release-steps assemble --prs` へ渡す。入力 `dispatch` を受け、`step` が `merge` の実行の名前を `ndf merge pr=<番号> approval=<ID か空> dispatch=<ID>` にする |
| 組み立て | `domains/release/assemble.py`・`pull_pins.py`・`units.py`・`assembled_pulls.py`・`assemble_notice.py`、引数は `cli_args.py` | `--prs` の PR を照会して確かめ、本番ブランチの先頭へ GitHub のマージコミットと同じ件名で順に入れてから計画する。版上げの PR かまとめの PR を作り、作った PR の番号・ブランチ・HEAD を実行の注記（`ndf-assembled`）に残す |
| ブランチ名と含む PR の数え方 | `core/branch_strategy.py`（`bundle_branch`・`bundle_numbers`・`bundle_unsupported`）・`names_decide.py`・`included_decide.py`・`gather.py` | まとめの PR のブランチ名を組み、読み分ける。本番ブランチの first-parent で版上げの PR かまとめの PR のマージに当たったら、中のスプリントの PR を数える |
| マージと版数の確かめ | `cli.py` の `cmd_merge`・`land.py` の `Lander`・`route_decide.py`・`tagging.py`（`versions_changed`・`bundle_drift`）・`queue_guard.py`・`ci_queue_check.py` | まとめの PR として扱うかを設定で決め、版数を変えていないことを公開と同じ読み方で確かめる。まとめの PR ではリリース記録を書かない |
| まとめの PR のバージョンの読み | `domains/release/bundle_landed.py`（`release-steps records --landed`） | 入ったコミットの設定と保存先で、代表の単位のバージョンを読む |
| 耐久ワークフローの組み立て | `progress/plan/release_assemble.py` | まとめたリクエストの PR を照会して分け（`bundle_of`）、起動の条件を確かめて（`_blocker`）CD を起動する。PR を作らずに終わった実行の後は照会し直して組み直す |
| 耐久ワークフローの承認の後 | `progress/plan/release_settle.py` | 質問の間とマージの前の HEAD の照合、マージの起動と実行し直し、本番へ入ったかの判定、リクエストごとの結果の記録 |
| 外部呼び出し | `progress/plan/release_ports.py`・`release_shared.py` | PR の一括照会（`pulls`・`pull_heads`）、workflow の入力の読み（`workflow_inputs`）、マージキューの状態と除外のイベント、コミットの祖先の関係（`reaches`）、まとめの PR のバージョン（`bundle_landed`） |
| 書き足しの作業場所の片付け | `progress/release_local.py`（`check_after_guide`・`discard_lossless`）、`ndf release-steps guide-head` | 書き足しの後の HEAD が push 済みかを確かめ、NDF が作った作業場所とブランチだけを消す |
| レーンのリリースのリクエスト | `progress/gate/release.py` | リクエストに `heads` を保存し、`returned` を受けたら提示を今の対象で更新して出し直す |
| 後の工程 | `domains/loop/sprint_decide.py`・`progress/run_view.py` | まとめの PR で入ったリリース（文脈に `release_bundle` があり `release_pr` が無い）を、リリース記録の無いリリースとして閉じる |

## 背景

この仕組みを入れる前は、組み立て（CD の `assemble`）が範囲の終点を本番ブランチの先頭にし、本番ブランチに入った変化だけで版上げの PR を作っていた。スプリントの PR は、組み立てた版上げの PR への承認がレーンへ届いた後にレーンのデプロイの工程がマージしていた。組み立てはスプリントの PR のマージを待ち、そのマージは組み立てた版上げの PR の承認を待つ。そのため、main に入っていないスプリントの PR をまとめると「バージョンを上げる変化が無い」で止まり、`release_stuck` を閉じても同じ理由で開き直った。記録だけの PR（ https://github.com/devbasex/ai-plugins/pull/5085 ）でも、コードを変える PR（ https://github.com/devbasex/ai-plugins/pull/5146 ）でも止まり、回避にはスプリントの PR と版上げの PR を別々に承認する必要があった。

決めたことと理由は次のとおりである。

- **承認の対象の PR にスプリントの PR を入れて組む。** 承認の後にスプリントの PR を入れてから版上げの PR を組むと、利用者が見ていない HEAD を入れることになる。スプリントの PR を組み立ての前に本番ブランチへ個別にマージする案では、そのマージと版上げの PR で別々の承認が必要になる。代償として、承認の対象の PR の差分がスプリントの PR の変更を含んで大きくなり、スプリントの PR どうしの衝突は承認の前に組み立ての失敗として現れる。複数の PR を 1 本にまとめて検証と承認の対象にする形は、Rust の rollup（ https://forge.rust-lang.org/release/rollups.html ）に倣った
- **中のマージの件名を GitHub のマージコミットの件名（`Merge pull request #<番号> from <所有者>/<ブランチ>`）にする。** 範囲の PR の数え方・変更点の振り分けを、スプリントの PR を 1 本ずつ入れたときと同じにし、数え方を 2 つにしないためである
- **組み立てに入れる HEAD は、レーンがリクエストを書いた時点の HEAD（`heads`）で固定する。** 組み立ての時点の HEAD を使うと、レーンの確かめを通らないコミットが承認の対象に入る。HEAD が動いたときは `release_stuck`（人の対応を待つ止まり）を開かず、`returned` でレーンに出し直させる。動いたコミットはレーンの側の作業で、人に判断を求める理由が無いからである
- **バージョンを上げる変化が無いまとめには、まとめの PR を作る。** 出さないバージョンの名前を題とブランチ名に出さず、承認資料の提示と証跡を 1 本の PR に結び付けたまま使うためである。代償として、承認の対象の PR のブランチ名の書式が 2 つになる
- **まとめの PR の結果には、入ったコミットの代表の単位のバージョンを返し、リリース記録の PR は返さない。** レーンの承認ゲートの回答の語とデプロイの工程の契約を増やさないためである。レーンの文脈の `product_version` は、入った時点の本番ブランチのバージョンを指す
- **承認の後のマージの一時的な失敗は、耐久ワークフローが上限まで実行し直す。** 本番へ入れる判断を済ませた利用者を、一時的な失敗の復旧に呼び戻さないためである。人へ戻すのは、変更を直すか承認し直すかを決める必要があるときだけで、理由に実行のログの文は載せない
- **この仕組みは、承認の対象の PR が入った後もスプリントの PR の HEAD が本番ブランチの祖先に残ることに頼る。** squash と rebase は PR のコミットを作り直すので、対象をマージコミットで入れる設定に限る（ https://docs.github.com/en/pull-requests/reference/pull-request-merges#indirect-merges ）

## 対象範囲

未マージのスプリントの PR を入れて組むのは、まとめたリリースの組み立ての対象になる設定（`release_assemble.assemblable` が理由を返さない設定）のうち、次の 3 つを満たす設定だけである（`branch_strategy.bundle_unsupported`）。

- 範囲の種類が `trunk`（スプリントの PR の宛先が本番ブランチ）
- `branch_strategy.merge.commit` が `merge`
- バージョン番号を持つ

まとめの PR を作って入れるのは、さらに `merge.method` が `merge-queue` で、本番ブランチのマージキューのグループの方式が `ALLGREEN`、キューのマージ方式が `merge.commit` と同じ設定だけである（`route_decide.bundle_pull_unsupported`・`assembled_pulls.require_queue_takes_bundle`）。まとめの PR が版数を変えないことを、本番へそのまま進むコミットとその第 1 親で確かめられるのは、キューの検査だけだからである。

含まない:

- 上の条件に当たらない設定。まとめる PR に未マージのものがあれば、組み立てを起動せずに `release_stuck` を開く（「エラー処理」）
- 並列開発計画の外で 1 つだけ進めるスプリント（ https://github.com/devbasex/ai-plugins/issues/3913 ）
- 承認の後の組み直しで範囲が壊れた版上げの PR を閉じて組み直すこと（ https://github.com/devbasex/ai-plugins/issues/4157 ）

## 仕様

### 常に成り立つ条件

| # | 条件 | 破れたときの扱い |
| --- | --- | --- |
| I1 | 承認の対象の PR の HEAD は、今回の組み立てで取り込むスプリントの PR の固定した HEAD をすべて祖先に持つ。照らすのは、起動の入力の `prs` 全件ではない。CD の `pull_pins.pin_pulls` が PR を照会し直し、起動の前の照会から CD の照会までに本番ブランチへ入った PR を並びから外した後に固定した HEAD だけである。外した PR と、組み立ての前に本番ブランチへ入っていた PR（squash・rebase で入ったものを含む）は I1 で照らさず、マージのコミットが本番ブランチの先頭から辿れることで別に確かめる（`bundle_of`・`pull_pins`） | 組み立てが PR を作らずに止まる（`pull_pins.require_contains`） |
| I2 | 組み立てに入れる HEAD は `heads` と同じである。耐久ワークフローが起動の前に、CD の `assemble` が入れる前に、それぞれ照らす | 動いた PR のリクエストへ `returned` を書き、残りで組む。CD の中で気づいたら PR を作らずに終わり、耐久ワークフローが照会し直して同じ扱いにする。`release_stuck` は開かない |
| I3 | 今回の組み立てのマージを起動するのに必要な承認（その世代の承認の対象の PR への回答）が記録されるまで、この仕組みは承認の対象の PR も、取り込んだスプリントの PR も本番ブランチへ入れない | マージを起動しない |
| I4 | 版上げのコミットを足すのは、まとめの中にバージョンを上げる変化があるときだけである | 上げる単位が無ければまとめの PR にする |
| I5 | まとめるスプリントの PR の宛先は本番ブランチである | 組み立てが PR を作らずに止まる |
| I6 | 承認の質問を出している間と、マージの起動の前と、安全に実行し直せる候補のときに、まとめたスプリントの PR の今の HEAD がどれも `heads` と同じである | 質問を取り下げ、承認の対象の PR を閉じ、動いた PR のリクエストへ `returned` を書く |
| I7 | `released` を書くリクエストは、そのスプリントの PR の変更が反映のコミットから辿れるものだけである。記録の時点の本番ブランチの先頭は基準にしない | 辿れないリクエストには `returned` を書いて次の世代へ回す |

### 組み立て

```mermaid
graph TD
    A[まとめたリクエスト<br/>PR の番号と heads] --> B[耐久ワークフローが PR を一括照会<br/>bundle_of で分ける]
    B -->|HEAD が動いた・heads が無い・本番の外へマージ| R[returned]
    B -->|残り| C[CD の assemble<br/>prs = 番号@HEAD]
    C --> D[本番ブランチの先頭へ<br/>スプリントの PR を順に入れる]
    D --> E{バージョンを<br/>上げる変化}
    E -->|ある| F[版上げのコミットを足し<br/>版上げの PR]
    E -->|無い| G[まとめの PR<br/>release/bundle-番号-番号]
    F --> H[1 回の承認]
    G --> H
```

耐久ワークフローは、起動の前にまとめたスプリントの PR を、照会の口（`Ports.pulls`）を 1 回呼んで読む。口の中では、PR を `github.graphql-batch` 件ずつ GraphQL の一括照会（`GitHub.pulls`）で読み、マージ済みの PR ごとに、マージのコミットが本番ブランチの先頭から辿れるかを比較の照会で 1 回ずつ確かめる（`landed`）。GraphQL の一次の上限に当たったときだけ、`github.rest-fallback` 件まで REST の個別照会で読み替える。読んだ結果を `bundle_of` で次のように分ける。

| PR の状態 | 扱い |
| --- | --- |
| マージ済みで、マージのコミットが本番ブランチの先頭から辿れる | `prs` に載せない。すべてこれなら `prs` を付けずに起動し、これまでどおり本番ブランチの先頭で組む |
| マージ済みだが、本番ブランチの先頭から辿れない（本番以外へマージされた） | そのリクエストへ `returned` |
| 開いていて、HEAD が `heads` と同じ | `<番号>@<HEAD>` を `prs` に載せる |
| 開いていない・HEAD が `heads` と違う・`heads` を持たないリクエスト | そのリクエストへ `returned` |

残ったリクエストを起動する前に `_blocker` が次を確かめ、当たれば残りを起動せずに `release_stuck` を開く。`returned` はその場合も書く。

- 起動の前から版上げの PR かまとめの PR が開いている
- `prs` を付けるのに、設定が対象外（`bundle_unsupported`）
- 本番ブランチの CD の workflow が入力 `dispatch` を持たない。`prs` を付けるときは入力 `prs` も要る。workflow のファイル（`release.cd.workflow`）を本番ブランチから 1 回読んで確かめ、HTTP 422 で断られる起動は作らない

CD の `release-steps assemble --prs` は、PR を照会して I2・I5 と、開いていること・フォークでないことを確かめ、`refs/pull/<番号>/head` を取得して照会と同じ SHA かを確かめる。照会から CD が動くまでの間に先にマージされた PR は、マージのコミットが本番ブランチの先頭から辿れれば並びから外して続ける。固定した PR を本番ブランチの先頭から作った一時の作業場所で順に入れ、I1 を確かめてから計画する。上げる単位があれば版上げのコミットを足し、無ければ版上げのコミットを作らずにまとめの PR のブランチを push する。まとめの PR を作る前に、取り込む前の本番ブランチの先頭と取り込んだ後の HEAD で版数が変わっていないこと（`assembled_pulls.require_kept`）と、キューの設定（`require_queue_takes_bundle`）を確かめる。

PR を入れて組むときは、承認前の PR の中身をデータとしてだけ扱い、承認の前に実行しない（`trusted_steps`）。PR を入れた作業場所で手順を流すと、スプリントの PR の作成者が承認の前に書き換えたスクリプトが、組み立てを実行する人の権限で動くためである。版上げの設定と、版数の保存先（版数を書き込むファイルを決める設定）は、スプリントの PR を取り込む前に固定した本番ブランチの先頭のコミットから読む。ここでは一時の作業場所を 2 つ使い、次のように呼び分ける。

- PR の作業場所: 本番ブランチの先頭からスプリントの PR を順に入れた作業場所。版上げの PR かまとめの PR のブランチになる
- 手順の作業場所: 固定したコミットを取り出した、もう 1 つの作業場所。版上げの設定の手順はここでだけ流す（`trusted_steps._pulled_steps`）

手順の作業場所では、次の順に進める。

1. 固定したコミットからリリースブランチを作る
2. 本番側にある上げる単位へ次のバージョンを書く。PR で増えた単位は本番側に無いので、バージョンを書かない。こうして書いておくのは、版上げの設定の手順がバージョンの値を読んで配布用のファイルを作る利用先でも、次のバージョンで正しく作れるようにするためである
3. 手順を流す。差分の起点は、バージョンを書いた直後のツリーである
4. 手順の作業場所で変わったパスを確かめる。変わってよい（変更を許す）パスは、版数の保存先（保存先の処理が書き込んだファイルを含む）と、手順が宣言した出力（`writes`）のパスの和である。それ以外が変わったときは組み立てを止める

PR の作業場所へ移す差分は、手順が加えた変更のうち、`writes` に宣言されたパスの分だけである（移すパス）。差分は版数を書き込んだ直後のツリーから取るので、版数を書き込んだ時点までの変更は差分に含めない。PR の作業場所では版数を改めて書くためである。`writes` に宣言されたファイルは、版数の保存先であっても、手順が加えた差分を移す。PR の作業場所では、次の順に進める（`trusted_steps.write_pulled`）。

1. 先に計画したすべての単位の版数を保存先へ書く
2. 移す差分があるときは、版数の変更をインデックスへ載せてから（`git add --all`）、差分を 3-way で当てる。`apply --3way` はインデックスと作業ツリーがそろったパスにしか当てられないので、版数の書き込みが作業ツリーにだけあると、同じファイルへの差分を Git が断る
3. 差分を PR の変更と合わせられないときは、組み立てを止める

承認前の PR を入れる一時の作業場所では、作業場所の中のファイルを起動しうる Git の仕組みをすべて止める（`workspace._guard_settings`）。止めるのは次の 3 つである。

- Git フック: `core.hooksPath` を空のディレクトリにする
- 外部のファイル監視: `core.fsmonitor` を偽にする（`status`・`add`・`apply` などが起動するため）
- 外部のフィルターとマージの駆動: 共有の設定にある `filter.<名前>.clean`・`smudge`・`process` と `merge.<名前>.driver` を空の値で上書きする。駆動のキーは、作業場所を作る前・ファイルを取り出す前・リリースブランチを作った直後に読み直す。名前に `=` を含むキーは上書きできないので、組み立てを止める

この上書きは、作業場所の作成（`worktree add`）、ファイルの取り出し、サブモジュールの展開、取り込んだ後の Git の操作（`apply --3way` を含む）のすべてに当てる。承認前の PR がこれらの指すスクリプトを置き換えていると、組み立てを実行する人の権限で動くためである。

耐久ワークフローは、版上げの PR とまとめの PR を、成功した組み立ての実行の注記と番号・ブランチ・HEAD がすべて一致するときだけ自分の成果として使い、片付けの対象にする。まとめの PR は、ブランチ名の番号がその世代の `prs` に収まることも確かめる。ブランチ名の書式と作成時刻だけでは、利用者が同じ書式で作った PR と見分けられないためである。

組み立ての実行が PR を作らずに終わったときは、PR を照会し直す。動いた PR・`heads` の無い未マージのリクエスト・本番の外へマージされた PR があれば、`release_stuck` を開かずにそのリクエストへ `returned` を書き、残りを次の世代として組み直す（`_reassemble`）。`returned` と次の世代の開始の記録は、同じトランザクションで書く（`_append_generation`）。照会し直しても該当が無ければ `release_stuck` を開く。

### 組み立ての起動を GitHub が受けたか分からないとき

組み立ての起動の要求は 1 回だけ送り、共通の 5xx の再試行で送り直さない（`GitHub.sending_once`）。送り直すと、GitHub が受けて実行を作った後に 5xx を返したときに、同じ世代の組み立てが 2 回起動しうるためである。起動の記録（`release_dispatched`）は要求を送る前に書き、結果を書き足す。

| 記録の結果 | 観測の扱い |
| --- | --- |
| `refused`（4xx か、送り出す前の失敗） | 起動していないものとして、すぐ起動し直す |
| `accepted` | 実行を待つ |
| どちらも無い（`unsure`・送る前の記録の後にプロセスが落ちた） | 一覧の待ちの上限（`parallel-run.release-listing`）を過ぎても実行も版上げの PR も無いと確かめてから起動し直す |

### まとめの PR

| 項目 | 値 |
| --- | --- |
| ブランチ名 | `release/bundle-<番号>-<番号>`。入れた PR の番号を小さい順に `-` でつなぐ（`branch_strategy.BUNDLE_BRANCH`）。版上げの PR の書式（`release/v{version}`）と重ねない |
| 題 | `Bundle: #<番号>, #<番号>`（`included_decide.BUNDLE_TITLE`）。squash で入った場合も、この題の番号は範囲の PR に数えない |
| 中身 | スプリントの PR を入れたマージコミットだけ。版上げのコミットを持たない |
| 承認資料（`release-steps materials --pr`） | 上げる単位の無い資料。範囲の起点のすべてから含む PR を集め、まとめた PR の番号を載せる。照会で読んだ本番ブランチの先頭と設定で範囲と保存先を選び、本番ブランチの先頭とまとめの PR の HEAD をメモリの上でマージしたツリー（`adapters/git_merge.merged_tree`）で版数が変わらないことを確かめる |
| 公開 | 新しいバージョンを持たないので、タグと GitHub Release は作られない |

### マージと版数の確かめ

まとめの PR として扱うかは、ブランチ名だけでなく、本番ブランチの設定で決める（`route_decide.is_bundle_pull`）。ブランチ名だけで決めると、対象外の設定でもリリース記録を省く例外が効くためである。

- `Lander.land` は、まとめの PR ではブランチ名からバージョンを読む検査を飛ばす。ブランチ名がまとめの PR の書式で設定が対象外なら、マージの前に拒む
- `cmd_merge` の `outputs.records` と `Lander._record_release` は、まとめの書式のブランチ名ではリリース記録を書かない。入れた後の実行し直しで設定が変わっていても同じである
- 承認の検証は版上げの PR と同じに通す

公開（`tagging.publish`）は、版数をファイルに持つ保存先では PR の名前を見ずに、マージのコミットとその第 1 親で版数を比べてタグを作る。そのため、まとめの PR が版数のファイルを変えると、リリース記録の無いリリースが公開される。これを防ぐため、まとめの PR が版数を変えないことを `tagging.bundle_drift` で確かめる。確かめる時点は次の 3 つで、比べる両側を「それぞれの設定と登録で読んだ版数」と「変更後の設定で公開がタグを作るか」の 2 つの見方で読み、どちらかで変化があれば拒む。保存先が `tag`・`none` なら確かめない（`version_store.reads_files`）。

| 時点 | 比べる 2 つ |
| --- | --- |
| 組み立て | 取り込む前の本番ブランチの先頭と、取り込んだ後の HEAD |
| 承認資料 | 本番ブランチの先頭と、それとまとめの PR の HEAD をメモリの上でマージしたツリー |
| キューの検査（`ndf ci queue-check`） | GitHub が作ったグループのコミット（`merge_group.head_sha`）とその第 1 親 |

キューの検査は、確かめを実際に本番へ入るコミットへ結び付けられる唯一の時点である。グループの方式が `ALLGREEN` でないのに自分か先に並ぶ項目がまとめの PR なら失敗にする（`grouping_refusal`）。組み立てと `Lander._gate` は、まとめの PR について、キューの検査が必須チェックとして実行され、固定したワークフローが配ったテンプレートと同一で、そのタグのソースがまとめの PR の版数を確かめることも確かめる（`queue_guard.bundle_check_problem`）。

### 承認の後

`run_acts.SETTLE_PHASES` に `ready` を含め、承認の質問を出している間も承認の後の手を観測のたびに打つ。I6 の照合は、まとめたスプリントの PR だけを GraphQL の別名を並べた照会（`Ports.pull_heads`）で読む。要求の回数は `ceil(まとめた PR の数 / github.pull-heads-per-query)` で、リポジトリの開いた PR の数によらない。開始の記録が `prs` を持たない世代では照らさない。

マージの起動（`_dispatch_merge`）は次のとおりである。

- 起動ごとに新しい識別子（`uuid4` の 16 進数）を作り、`release_dispatched` に `dispatch`・`attempt`・`after`・`at` を書いてから、識別子を CD の入力 `dispatch` に渡す。識別子を回数から作らないのは、人が `release_stuck` を閉じると回数が 1 に戻り、前の起動の識別子と重なるためである
- 回答の記録・質問の取り下げ・マージの起動は、まとめたリリースの質問ごとの同じ排他（`_request_lock`）を使う。起動側は排他を取ってから、起動の記録が観測のときと同じことを確かめて記録を書き、起動の要求を送り終えるまで排他を持つ。書けた処理だけが起動を送るので、同じ試行の CD は 1 回だけ起動する
- 取り下げ側は排他を取ってから回答と起動の記録を読み直し、観測のときから変わっていれば何もしない。排他を取れない側は次の観測まで待つ。こうして、利用者の承認の証跡を書いている途中や CD のマージを起動している途中に、同じ PR を閉じてブランチを消す処理が割り込まない
- 回答の記録に利用者の承認の回答の正本（`ndf:release-approval` のコメント）の ID（`merge_on: dispatch` の設定だけ）があれば、入力 `approval` へ渡す
- 実行は、表示名（`display_title`。workflow の `run-name` の値）の `pr=` と `dispatch=` が合うものだけを結び付ける（`merge_run_matches`）。`name` は workflow の名前なので使わない
- 起動の要求を GitHub が断っても止めない。合う実行が現れないまま一覧の待ちの上限を過ぎれば、起動未成立として実行し直す

起動の状態（`dispatch_state`）は次の 4 つである。

| 状態 | 条件 |
| --- | --- |
| `running` | 結び付けた実行が終わっていないか、合う実行がまだ無く上限の前 |
| `done` | 結び付けた実行がすべて終わった。後処理が済んだ（`post_done`）のは、すべて `success` で終わったときだけ |
| `unsent` | 合う実行が無いまま一覧の待ちの上限を過ぎた |
| `unlinked` | 識別子を持たない、前の版の NDF の起動の記録。実行を名前や時刻から推測しない。閉じる前・閉じた後の扱いは表の下の「`unlinked` の扱い」にある |

`unlinked` の扱いは次のとおりである。

- **再開を指示されるまで**: 実行の一覧を読まず、`unlinked` を返す。起動し直さない。PR とマージキューの観測は続け、キューが処理している間は待ち、人にしか決められない状態になったら止める。実行の終わりを確かめた担当者が、`ndf lanes request close <計画> <release_stuck のリクエスト> --reason <確かめた結果> --resume-run 0` で止まりの知らせ（`release_stuck`）を閉じ、再開を指示する。`--resume-run 0` を付けずに閉じただけでは再開しない

ここから下の待つ条件・候補の選び方・一覧の読み方・起動し直す条件は、すべて `--resume-run 0` で再開を指示された後にだけ当てる。

- **再開の後も**: どの実行もその起動と断定しない
- **待つ条件**: 元の起動の記録の `at` から、一覧への反映を待つ上限を過ぎるまでは、実行の一覧を読まずに `running` とする。上限を過ぎてから一覧を読み、その起動であり得る実行（候補）がすべて終わるまで `running` として待つ
- **候補の選び方**: 設定の CD の workflow を本番ブランチに対して `workflow_dispatch` で起動した実行のうち、実行の ID が起動の記録の `after`（起動の前の最新の実行の ID）より大きいもの（`_observe_run`・`cd_runs`）。そこから、表示名で別の PR のマージか識別子のある起動と分かる実行を除く
- **一覧の読み方**: 新しい順にページを送って読む。`after` 以下の ID があるか、ページの件数が取得の上限より少なければ、そのページで読み終える（起動の前に実行が 1 つも無かった workflow でも読み終えられる）。`github.list-pages` のページ数の中で読み切れなければ、その観測は失敗として扱い、その観測では起動し直さない
- **起動し直す条件**: 上限を過ぎた後に候補がすべて終わったら、`unsent` として新しい識別子で起動し直す

本番へ入ったか（`landing`）は次の 3 つに分ける。実行の失敗だけで「入っていない」と決めないのは、マージキューに入れた PR は CD の実行が失敗した後でも入ることがあるためである。

| 結果 | 条件 |
| --- | --- |
| `landed` | 反映のコミットがある（マージ済み、または `strict` の squash で閉じて正規のコミットで入った） |
| `not_landed` | 反映の証跡無しに閉じた。または、開いたままでマージキューに無く、起動の状態が `done`・`unsent`・`unlinked` |
| `unknown` | 照会できない・キューにある・実行中 |

`not_landed` の候補になった観測でだけ、PR のタイムラインの除外のイベント（`RemovedFromMergeQueueEvent`）を 1 回読み、起動の時刻より後にキューが PR を外していれば `dequeued` にする。

`next_settle` は次の表を上の行から順に見て、最初に当たった行で次の手を決める。`stuck` の条件は 1 つずつ行に分けてあり、どれに当たっても `stuck` になる。記録へ進むのは、承認の対象の PR が本番へ入り（`landed`）、記録の材料がそろったときである。マージの起動の記録があるときは、結び付けた実行がすべて成功で終わったこと（後処理の成功。`post_done`）も求める。CD はベースブランチへ戻す処理の前にリリース記録を書くので、記録がそろっても後処理が済んだ証拠にならないためである。起動の記録が無いまま PR が本番へ入ったとき（ほかの経路で入れたとき）は、結び付ける実行が無いので、反映と記録の材料だけで記録へ進む。

| 条件 | 次の手 |
| --- | --- |
| `release_ready` が開いていない | `done` |
| HEAD が動いた PR があり（I6）、回答が無いか承認で、本番へ入っておらず、起動の前か安全に実行し直せる候補（`retryable`） | `withdraw`（質問を取り下げ、PR を閉じてブランチを消し、`returned` を書く） |
| 回答が無い | `wait` |
| 結果の無いリクエストがあり、却下か、上の記録へ進む条件を満たした | `record` |
| 結果の無いリクエストが無い | 承認なら `close`、却下なら `cleanup`（PR を閉じてブランチを消す） |
| 承認の対象の PR が本番へ入らないまま開いていない（`unreachable`） | `stuck` |
| 起動の記録が無い | `merge`（PR がもう開いていなければ `wait`） |
| 起動の状態が `unlinked` | キューが処理している間は `wait`、ほかは `stuck` |
| `running` か `unknown` | `wait` |
| 本番へ入り、後処理も済んだ | `wait`（記録の材料を待つ） |
| 実行が、人か確かめられない主体に取り消された | `stuck` |
| `not_landed` で、証跡が古い | `stuck` |
| `not_landed` で、承認が今は有効でない | `stuck` |
| `not_landed` で、マージキューから除外された（`dequeued`） | `stuck` |
| `not_landed` で、反映の証跡無しに閉じた | `stuck` |
| 回数が上限（`keep_decide.Policy.attempts`）に達した | `stuck` |
| 起動の状態が `done` か `unsent` | `merge`（実行し直し） |

取り下げ（`withdraw`）と却下の片付け（`cleanup`）は、同じ片付け（`cleanup_bump`）で承認の対象の PR を閉じ、リモートのリリースブランチを消す。ブランチを消すのは次をすべて満たすときだけである。

- 承認の対象の PR がマージ済みでない
- リモートのブランチの今の先頭が、計画が記録した HEAD（`recorded_head`）と同じである
- 送り先が、照会したリポジトリの 1 件だけで、Git が読み替えない URL だと確かめられる（`git_remote.push_url`）。リモート名へは送らず、確かめた URL へ直接送る
- 削除の push は、確かめた URL へ、`--no-follow-tags` と記録した HEAD（`--force-with-lease=<ref>:<記録した HEAD>`）を指定し、対象のブランチだけを削除する。`--force-with-lease` は削除するブランチしか守らず、`push.followTags` の設定による注釈付きタグの送信は止めないので、`--no-follow-tags` で手元の未公開のタグを一緒に公開しない。確かめの後に push されていれば GitHub が断り、ブランチは残る

この条件は、利用者が承認の提示の後に push したコミットを持つブランチと、`pushurl` や URL の読み替えで届く別のリポジトリの同名ブランチを消さないためである。

ブランチを残す場合は 2 つに分かれる。

| 場合 | 片付けの結果 | 知らせ |
| --- | --- | --- |
| 承認の対象の PR がマージ済み | 片付けは成功として扱い、リモートのブランチは消さない | 出さない |
| 先頭が記録した HEAD と違う・送り先を確かめられない・削除を GitHub が断った | 片付けは失敗として扱い、ブランチを残す | 取り下げでも却下でも `release_leftover` を開き、残ったブランチと理由を知らせる（`_withdraw_question`・`_cleanup_rejected`） |

止まり（`release_stuck`、`step` が `merge`）の中身には、まとめたスプリントの PR（`prs`）・`landed`・`dequeued`・結び付けた実行の URL（`run_url`）・打った回数（`attempts`）・取り消された実行の ID（`cancelled_run`）と理由だけを載せる。実行のログの文とジョブ・ステップの名前は載せない。どちらも利用先が書ける文字列で、計画の知らせを読む人が利用先の Actions の実行を読める人と同じとは限らないためである。本番へ入った後の止まりでは、マージの実行し直しを案内しない。

### 記録の前の判定

承認の後、結果の無いリクエストごとに `released` か `returned` を決める（`_recorded_results`）。却下ならすべて `rejected` にする。判定の基準は反映のコミットと、承認した HEAD（`release_ready` の `recorded_head`）である。リクエストの PR が 1 本でも `released` でなければ、そのリクエストは `returned` になる。

| PR の経路 | 当たる PR | 結果 |
| --- | --- | --- |
| `bundled` | 開始の記録の `prs` に載せた PR | 保存した HEAD と今の HEAD がどちらも反映のコミットから辿れれば `released`（PR が開いたままでも）。保存した HEAD だけが辿れれば `returned`（理由に出したバージョンと `<保存した HEAD>..<今の HEAD>`）。保存した HEAD が辿れなければ `returned` |
| `merged_before` | `prs` に無く、マージのコミットが承認した HEAD から辿れる PR（組み立ての前に入っていた。squash・rebase を含む） | `released` |
| `neither` | どちらでもない（承認待ちの間に別途マージされた PR、`prs` の無い古い世代で未マージだった PR） | `returned` |

`bundled` の判定で GitHub の PR の状態（open・merged）を使わないのは、間接マージが効かずに PR が開いたまま残る場合と、本当にコミットが残った場合を見分けるためである。辿れるかは GitHub の比較（`Ports.reaches`）で読み、GitHub に無いコミットは辿れないとする。

記録の材料は、版上げの PR ではリリース記録、まとめの PR では入ったコミットのバージョンである。まとめの PR の `released` には次を書く。

- `version`: 入ったコミットの設定の保存先で読んだ、代表の単位のバージョン。代表の単位は版上げの PR のブランチ名と同じ規則（`assemble.branch_unit_name`。`branch_strategy.release.plugin` があればその単位、無ければ保存先の単位の並びの先頭）で選ぶ。保存先がタグなら、設定したリモートの公開済みのタグだけから読む。手元だけにある未公開のタグをデプロイ済みとして記録しないためである
- `bundle`: まとめの PR の番号。レーンの文脈の `release_bundle` になる
- `release`（リリース記録の PR）は書かない。後の工程（スプリントを閉じる処理とリリース後テスト）は、文脈に `release_bundle` があり `release_pr` が無いリリースを、リリース記録の無いリリースとして扱い、リリース後テストの結果をまとめの PR へ置く

### レーンのリクエストと出し直し

- リリース承認ゲートは、リクエストを書くときに提示した対象の HEAD を `heads` に保存する。提示の後に PR の HEAD が動けば、ゲートは資料を出し直して新しいリクエストの ID を作るので、`heads` は常に提示した HEAD と一致する
- 回答が `returned` なら、承認ゲートへ回答を書かずに出し直す（`_reissue`）。提示を今の対象で書き直し、計画の排他の中で今の試行を読み直してから、古いリクエストを閉じる記録と新しいリクエストを開く記録を同じトランザクションで書く。計画へ書く前に落ちても、次の観測が同じ `returned` を読んで実行し直す
- 提示を書き換えた後・計画へ書く前に止まって古い提示の ID のリクエストに開いたまま残った `returned` は、次の発行が閉じる（`_close_earlier`）
- 外のオーガナイザーのファイルで進むレーンでは `returned` を扱わない

### 書き足しの作業場所の片付け

設定のリリースの手順（`.ndf/release.json` の本番のステップ）が手引き（`guide`）を持つとき、組み立てのプラン（テンプレート `plugins/ndf/contracts/templates/lanes-release.json`）の先頭の 3 つの手順（`guide-worktree`・`guide`・`guide-head`）で、worker が承認の対象の PR へコミットを足す。手引きが無ければ、耐久ワークフローはこの 3 つを外してプランを起動する（`release_ports.assembly_plan`）。外すかは手引きの有無だけで決め、承認の対象が版上げの PR かまとめの PR かでは変えない。

手順 `guide-head`（`ndf release-steps guide-head`。`release_local.check_after_guide`）は、版上げのブランチを `git fetch --porcelain` で 1 回取得し、作業場所の HEAD が取得したコミットに含まれる（push 済み）かを確かめて記録の HEAD として返す。続けて、成功の後の片付けと失敗・組み直しの後の片付け（`release_ports._Real.discard_local`）が共有する `release_local.discard_lossless` で消す。消す条件は次のとおりで、Value 6「自動で片付けるのは NDF が自分で作ったものだけ」に沿う。

- 作業場所は、`guide-worktree` が書いた目印の 1 行目がブランチ名と一致し、HEAD がリモートにあったコミットに含まれ、未コミットの変更も追跡していないファイル（無視対象を含む）も無いものだけ
- ブランチは、目印の 2 行目が `created`（`guide-worktree` が作った）で、reflog の最初の記録（作成の記録）が目印の 3 行目と同じで、シンボリック参照でなく、HEAD がリモートにあったコミットに含まれ、どの作業場所もチェックアウトしていないものだけを、参照先を辿らずに消す。削除は、公開済みと確かめた HEAD を比較の条件にする（`update-ref --no-deref -d <ref> <確かめた HEAD>`）。確かめの後にブランチの HEAD が変われば `update-ref` が断り、ブランチは残る。reflog が無いリポジトリでは残す
- 「リモートにあったコミット」は取得の出力の SHA で、`FETCH_HEAD` は読まない。ほかの取得が `FETCH_HEAD` を書き換えると、push していない HEAD を公開済みと取り違えるためである。`--porcelain` を知らない Git（2.41 未満）では、`ls-remote` で読んだ SHA を取得する（`git_remote.fetch_ref`）
- 止まるのは push 済みと確かめられないときだけで、片付けだけの失敗では止めずに残した理由を返す

## データ・設定

| 名前 | 置き場所 | 中身 |
| --- | --- | --- |
| `heads` | リリースのリクエスト（`lane-release`）の中身 | PR の番号の文字列 → 40 桁の SHA。I2・I6・I7 の照合の正本 |
| `prs` | 開始の記録（`release_assembly_started`）の中身 | `<番号>@<SHA>` の並び。空でも必ずキーを書く。キーの無い記録は前の版が書いた世代 |
| `release_dispatched`（`step` が `merge`） | 計画の記録 | `dispatch`（起動の識別子）・`attempt`（何回目の起動か）・`after`・`at`。組み立ての起動では `refused`・`accepted`・`unsure` の結果を書き足す |
| `release_ready` | 計画の記録 | 承認の対象の PR の `pr`・`branch`・承認した HEAD（`recorded_head`）と `generation`。まとめた PR と HEAD は、その世代の開始の記録の `prs` から読む |
| `release_stuck` | 計画の記録 | マージの止まりでは `prs`・`landed`・`dequeued`・`run_url`・`attempts`・`cancelled_run`（取り消された実行の ID） |
| `release_recorded` | 計画の記録 | リクエストごとの結果。`returned` は `reason` を持つ。まとめの PR の `released` は `version` と `bundle` を持ち、`release` を持たない |
| `release_bundle` | レーンの文脈（`progress/run_view.py` の `RELEASE_BUNDLE`） | まとめの PR の番号 |
| `release-steps assemble` の結果 | `contracts/schemas/result.schema.json` | `outputs` に `bumped`・`bundled`（入れた PR）・`moved`（HEAD の違う PR の `{pr, expected, actual}`）。`product_version` は上げたときだけ |
| `github.pull-heads-per-query` | `plugins/ndf/contracts/limits/github.pull-heads-per-query.json` | `pull_heads` の 1 回の照会に並べる PR の数の上限（`count`。既定 50） |
| `parallel-run.release-local` | 上限の設定 | 書き足しの後の片付けで git の 1 回の起動を待つ秒の上限 |
| 打ち直しの上限 | `keep_decide.Policy.attempts`（既存） | マージの実行し直しの回数の上限 |

## 外部連携

| 相手 | 使い方 |
| --- | --- |
| GitHub の REST | マージ済みの PR のマージのコミットが本番ブランチから辿れるかの比較、GraphQL の一次の上限に当たったときの PR の個別照会（`github.rest-fallback` 件まで）、CD の workflow の起動（`workflow_dispatch`）と実行の一覧（`display_title`・`html_url`・`conclusion`）、workflow のファイルの取得（Contents API）、コミットの比較（`reaches`）、規則の一覧 |
| GitHub の GraphQL | 起動の前のスプリントの PR の一括照会（`Ports.pulls`。`github.graphql-batch` 件ずつ）、まとめた PR の HEAD の一括照会（`pull_heads`）、マージキューにあるか、PR のタイムラインの `RemovedFromMergeQueueEvent`（ https://docs.github.com/en/graphql/reference/objects#removedfrommergequeueevent ）、キューの検査のグループと並び |
| GitHub の間接マージ | 承認の対象の PR が入ると、中のスプリントの PR の HEAD が本番ブランチから辿れるようになり、GitHub がそれらをマージ済みにする（ https://docs.github.com/en/pull-requests/reference/pull-request-merges ） |
| GitHub の merge queue | 承認の対象の PR を入れる。グループの方式 `ALLGREEN` を前提にする（ https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue ） |
| Git | `merge-tree --write-tree`（2.38 以降）、`fetch --porcelain`（2.41 以降。無ければ `ls-remote` の後に取得） |

## エラー処理

| 場面 | 扱い |
| --- | --- |
| 起動の前・組み立ての中で HEAD が動いた | 動いた PR のリクエストへ `returned`。残りで組む。`release_stuck` は開かない |
| 対象外の設定で未マージの PR がある | 起動しない。`release_stuck` の理由に「スプリントの PR をプロジェクトで定めた承認とマージの手順で先にマージしてから閉じる」と書く |
| CD の workflow が入力 `prs` か `dispatch` を持たない | 起動しない。`release_stuck` の理由に `release-workflow.md` の移行の手順を書く |
| 組み立ての前から版上げの PR かまとめの PR が開いている | 起動しない。`release_stuck` |
| スプリントの PR どうしが衝突する | 組み立てが PR を作らずに止まる（衝突の出力の末尾を要約に載せる）。レーンが解いて出し直す |
| まとめの PR が版数を変える | 組み立て・承認資料・キューの検査のどれかで拒む。理由は「まとめの PR が版数を変えている（<単位>: <版数>）。版数の変更はスプリントの PR から外し、組み立て直す」 |
| `--prs` の値の形が違う | argparse の誤りで終わる（正規表現 `^[1-9][0-9]*@[0-9a-f]{40}$`） |
| 照会の一時的な失敗 | 何も書かずに呼び出し元へ返し、次の観測で打ち直す |
| 承認の後のマージの止まり | 「承認の後」の表の `stuck` の条件だけで `release_stuck` を開く。人が閉じると起動の回数が 0 に戻り、マージを起動し直す。取り消し・`unlinked` の止まりは `--resume-run` を付けて閉じたときだけ起動し直す |
| 質問の取り下げでブランチを消せない | `release_leftover` を開いて `release_ready` を閉じる（却下の片付けと同じ） |

## セキュリティ

- 承認は承認の対象の PR の HEAD に結び付く。承認の後に HEAD が動けば入れない（`approval_stale`）。まとめたスプリントの PR の HEAD も I6 で照らし、承認した HEAD と違うものは出さない
- 承認前の PR を入れる一時の作業場所では、Git フック（`core.hooksPath`）・外部のファイル監視（`core.fsmonitor`）・外部のフィルターとマージの駆動を起動させない。作業場所の作成・ファイルの取り出し・サブモジュールの展開・取り込んだ後の操作のすべてに当てる（「組み立て」）。設定の手順は PR を入れた作業場所では流さず、固定した本番ブランチのコミットを取り出した別の作業場所で流す。作業場所の Git の操作は、呼び手の `GIT_DIR`・`GIT_WORK_TREE`・`GIT_INDEX_FILE`・`GIT_COMMON_DIR`・`GIT_OBJECT_DIRECTORY` を引き継がない
- キューの検査がグループのコミットを取得するときは、`GH_TOKEN` を Basic 認証のヘッダーへ変換して取得の 1 回だけに環境変数で渡す。トレースはヘッダーを伏せ（`GIT_TRACE_REDACT`）、伏せ字の効かない Trace2 は止め、失敗の文からも変換の前後の値を除く
- 止まりの中身に実行のログの文とジョブ・ステップの名前を載せない（「承認の後」）

## 運用

- **CD の workflow の移行**: 利用先の CD の workflow は、テンプレートから写したものである。入力 `prs`・`dispatch` の無い写しは、不足している入力に応じて、`release` の `references/release-workflow.md` の「入力 prs が無い写し」「入力 dispatch が無い写し」の手順を当てる。`dispatch` だけが無い写しには、入力 `dispatch` と `run-name` の 2 か所だけを足し、起動の条件（`on:`）とジョブは変えない。まとめる PR がすべて本番ブランチに入っていれば `prs` は付かないが、入力 `dispatch` はマージの起動に必ず要る
- **進行中のまとめたリリース**: 前の版の NDF が書いた記録は書き換えずに続ける。`heads` の無いリクエストで未マージの PR を持つものは `returned` で出し直させる。開始の記録が `prs` のキーを持たない未起動の世代は、照会と確かめを通して `returned` と `prs` を持つ次の世代を書いてから起動する。`prs` の無い世代では I6 を照らさず、結果は I7 の判定で決める。識別子の無いマージの起動の記録は `unlinked` として扱う
- **間接マージが効かなかったとき**: スプリントの PR が開いたまま残っても、`bundled` の判定は HEAD の祖先の関係で決めるので `released` になる。PR を閉じるのはレーンのデプロイの工程の `ndf ci merge` である

## テスト観点

- main に入っていないスプリントの PR（バージョンを上げる変化を持つものを含む）を `--prs` で渡すと、版上げの PR ができ、耐久ワークフローが `release_ready` まで進む
- 承認資料の含む PR に、まとめたスプリントの PR の番号がすべて載る。中のマージの件名を `Merge <ブランチ> into …` にすると載らない
- どの PR もバージョンを上げないとき、まとめの PR ができ、承認の後の公開がタグを作らない。上げる PR と上げない PR が混ざると、両方が入り、上げる PR の単位だけバージョンが上がる
- 承認の質問は `release_ready` の 1 つだけで、レーンの承認ゲートは回答の記録で閉じる
- 公開がタグを打つコミットは承認の対象の PR のマージコミットで、固定したスプリントの PR の HEAD をすべて祖先に持つ
- まとめの PR では、PR が入ったことと代表の単位のバージョンで記録が進み、`release` は書かれない。後の工程はリリース記録を探さない
- マージの実行が失敗し、`landed` か `not_landed` なら、上限まで実行し直して `release_stuck` を開かない。`unknown` では待つ。上限は実行が終わってから判定する。本番へ入って記録がそろっても、後処理の失敗で終わった実行は記録へ進まずに実行し直す
- 起動の後の除外のイベントがあれば実行し直さずに止まる。起動の前の除外だけなら実行し直す。除外のイベントは `not_landed` の候補の観測でだけ読む
- マージの起動は表示名の `pr=` と `dispatch=` が合う実行だけを読み、`name` で照らさない。同じ起動の記録を見た 2 つの観測からは、記録と起動が 1 つずつだけ出る
- まとめたスプリントの PR がすべて main に入っていれば `prs` を付けずに組む。却下では承認の対象の PR を閉じてブランチを消し、マージを起動しない
- HEAD が動けば、起動の前・組み立ての中・質問の間・マージの前のどこでも `returned` で出し直させ、`release_stuck` を開かない。起動の前の照会の口（`Ports.pulls`）の呼び出しは 1 回である。API のリクエストの数はこれと別で、GraphQL の一括照会が `ceil(PR の数 / github.graphql-batch)` 回、マージ済みの PR ごとの比較が 1 回ずつである
- 質問の間の観測 1 回で、まとめた PR だけを読む照会を `ceil(N / 上限)` 回だけ呼ぶ
- 記録の前の判定: `prs` の PR を PR の状態だけで判定しない。squash でマージ済みの PR を組み立ての前の入りとして `released` にする。反映のコミットの後に入った HEAD と、承認待ちの間に別途マージされた PR を `released` にしない
- 対象外の設定・`prs` か `dispatch` の入力の無い workflow では、起動せずに `release_stuck` を開く
- まとめの PR が版数のファイルを変えると、組み立て・承認資料・キューの検査で拒む（`pubspec`、代表以外のプラグインの版数を変えた場合を含む）
- 書き足しの後の片付けは、目印・作成の記録・push 済みの確かめのどれかが合わなければ作業場所とブランチを残す

## 関連リンク

- Issue: https://github.com/devbasex/ai-plugins/issues/5119
- 実装の PR: https://github.com/devbasex/ai-plugins/pull/5319
- まとめたリリースの全体: [ndf-parallel-unattended-progress.md](ndf-parallel-unattended-progress.md)
- 範囲の PR と承認資料の含む PR: [ndf-release-approval-included-prs.md](ndf-release-approval-included-prs.md)
- リリース承認と CD: [ndf-release-approval-from-settings.md](ndf-release-approval-from-settings.md)・[ndf-release-via-cd.md](ndf-release-via-cd.md)
- マージキューの検査: [ndf-ci-merge-queue-self-check.md](ndf-ci-merge-queue-self-check.md)
- 手順: `plugins/ndf/skills/development-workflow/references/parallel.md`・`plugins/ndf/skills/release/references/release-workflow.md`
