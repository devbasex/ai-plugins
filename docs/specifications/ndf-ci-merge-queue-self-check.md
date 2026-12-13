# merge queue で承認に結び付けた ndf ci merge が NDF だけで照らす経路

`merge.method` が `merge-queue` のリポジトリで、承認済みの PR を `ndf ci merge` だけで本番のブランチへ出す仕組みの仕様である（ https://github.com/devbasex/ai-plugins/issues/5099 ）。キューの中に置く検査（`ndf ci queue-check`）と、それを組織のルールセットに置く `ndf ci queue-setup` は取り除いた（ https://github.com/devbasex/ai-plugins/issues/5664 。下の「取り除いた機能」）。

**手順は Skill の記述を正とする。ここに書き写さない。**

| 何の正か | 置き場 |
| --- | --- |
| merge queue でのマージの手順と結果の扱い | [`release` の references/release-workflow.md](../../plugins/ndf/skills/release/references/release-workflow.md) の「merge queue でのマージ」 |
| 承認に結び付けた `ndf ci merge` の照合・キューの待ち | [ndf-release-approval-from-settings.md](ndf-release-approval-from-settings.md) |
| 引数の一覧 | `ndf ci merge --help` |

## 概要

承認に結び付けた `ndf ci merge`（`--presentation`・`--approval`・`--approved-config` の 3 つを受けた呼び出し）は、merge queue へ入れる前・入れた後・キューを出るまでの読み直しと、マージ後の照合で、承認と設定のバージョンを NDF だけで照らす。結果の `outputs.queue_check` は `self` である。PR は手動マージなしで出る。

### 用語

語の定義は用語集（[docs/glossary/ndf-release.md](../glossary/ndf-release.md)）が正である。この仕様で使う語は「NDF だけで照らす経路」「自己外し」である。ほかに、この仕様では次の呼び方を使う。

| 呼び方 | 指すもの |
| --- | --- |
| 先行 PR | merge queue で自分の項目より前に並ぶ項目の PR |
| 設定を変えうる PR | 変更ファイルの新しいパス（`filename`）か旧パス（`previous_filename`）が `.ndf/project.json` の PR |

### 構成要素

`plugins/ndf/src/ndf/` からの相対パスで示す。

| 構成要素 | 責務 |
| --- | --- |
| `ci_plan.py` | `merge-queue` の送り方（`Plan.queue`）を決める。失効した投入済み PR を外す処理（`expire_entry`）を 1 か所に持つ |
| `ci_queue.py`・`ci_queue_earlier.py`・`ci_queue_expiry.py` | NDF だけで照らす経路の、入れる前の待ち・投入・入れた後の確認・自己外し・キューを出るまでの読み直し |
| `ci_queue_merged.py` | マージ後の設定と承認の照合（`outputs.config_drift`・`approval_revoked`・`entry_unbound`）。通常のマージの突き合わせと記録の書式も持つ |
| `core/merge_approval.py` | 追加の記録の種類（`kind`）と、外した記録（`ndf:merge-queue-removal`）の書式と数え方 |
| `adapters/github_queue.py` | キューの項目・先行 PR の変更ファイル・マージ前のコミットを読む |
| `adapters/github_rules.py` | コメントの編集情報の読み取り |

```mermaid
graph TD
    A[ci_cli<br/>ndf ci merge] --> B[ci_plan<br/>送り方を決める]
    B --> C[ci_queue<br/>確認と待ち]
    C --> E[github_queue・github_rules]
```

## 背景

以前の `ndf ci merge` は、キューの検査を照らせる 3 つの条件（グループの方式が `ALLGREEN`・必須のチェック `ndf-release-config` の発行元が GitHub Actions・ルールセットの `workflows` の規則が検査のテンプレートを SHA で固定する）のどれかが欠けると `refused` で止まり、次のコマンドを返さなかった。このため PR を出すには GitHub の画面での手動マージが要った。さらに、条件 3 の `workflows` の規則は組織か Enterprise のレベルでしか設定できず、組織のルールセットは Enterprise のプランの機能である。ai-plugins の組織は `free` プランで、リポジトリのルールセットへ `workflows` の規則を足すと GitHub が 422 で断った（2026-12-02 に実測）。構成そのものを作れないリポジトリがあるので、構成の欠けを止める理由にするのをやめ、NDF が自分で承認と設定を照らす経路を足した。

決定と理由は次のとおりである。

| 決定 | 理由 |
| --- | --- |
| 構成の欠けで止めず、NDF だけで照らす経路でキューへ入れる | 構成を作れないリポジトリでも手動マージを不要にするため。構成を整えるサブコマンドだけを足す案は、`workflows` の規則を足せないリポジトリで `refused` が残るので採らない |
| キューの検査で照らす経路と `ndf ci queue-setup` を取り除き、NDF だけで照らす経路だけにする（#5664） | 下の「取り除いた機能」 |
| 「設定を変えうる」は先行 PR の変更ファイル（REST の `GET /repos/{repo}/pulls/{n}/files`）の新旧のパスで判定する | PR の HEAD の `.ndf/project.json` と承認したバージョンを比べる案は、古い起点から切った PR を誤って待たせた。GraphQL の変更ファイルは旧パスを持たない |
| 先行 PR の確認は入れる前と入れた後の 2 回行い、判定は保持せず毎回読む | 入れる前だけでは投入の直前に前へ入った項目を取りこぼし、入れた後だけでは入れて外す周回が増える。判定の保持は基点の確認で要求数が減らず、実測した根拠も無いので足さない |
| 自分の項目を外すときは、外す直前と外す要求の応答の 2 回、追加時刻を照合する | `dequeuePullRequest` は PR の ID しか取らないので、照合から外すまでの間に入れ替わった項目を外し得る。応答の照合で取り違えに気づき、再投入を止める |

### 取り除いた機能

2026-12-11、`queue-setup` の変更 C（#5144）の設計承認ゲート（設計 PR #5642）で、利用者が「Enterprise の利用者（例えば nd-factory の運用先）が実際にはいない。さかのぼってこのための機能自体を除去する」と判断した（ https://github.com/devbasex/ai-plugins/issues/5664 ）。理由は次の 2 つである。

- **Enterprise プランが前提**: キューの検査を SHA で固定して起動する `workflows` の規則は、組織か Enterprise のルールセットにしか置けず、組織のルールセットは GitHub の Enterprise プランの機能である。devbasex は free プランで、リポジトリのルールセットへ足すと 422 で断られる（2026-12-02 に実測）
- **利用者がいない**: 組織のルールセットを持てる利用者がいないので、`ndf ci merge` は常に NDF だけで照らす経路を使っていた。キューの検査で照らす経路（`outputs.queue_check` が `checked`）は、実機で一度も選ばれていない

取り除いたものは次のとおりである。

| 取り除いたもの | 中身 |
| --- | --- |
| `ndf ci queue-setup` | ルールセットの読み取り・変更の提示・許可の記録・適用（変更 A・B・C）。`ci_setup.py`・`ci_setup_apply.py`・`core/ruleset_permission.py` と、`adapters/github_rules.py` のルールセットの読み書き |
| キューの検査で照らす経路 | `ndf ci queue-check`（`ci_queue_check.py`）、3 つの条件の判定（`core/merge_method.py` の `queue_checkable`・`queue_route`）、配る検査のテンプレート `ndf-release-queue-check.yml` と ai-plugins の写し、結果の `outputs.queue_check` の値 `checked` |
| まとめの PR（#5119）を merge queue へ入れる確かめ | `domains/release/queue_guard.py`。まとめの PR は merge queue で扱わないと固定した（`route_decide.BUNDLE_QUEUE_REFUSAL`）。devbasex には組織のルールセットが無く、確かめは常に「入れない」と判定していたので、実際の振る舞いは変わらない。`ndf run` のリリースはまとめの PR を使わない。まとめの PR の機能そのものは 11 系の仕組みとして後で消す |

## 対象範囲

- 対象: `merge.method` が `merge-queue` で、マージを `ndf ci merge` が担う PR（承認に結び付けた呼び出し）
- 対象外: `ndf release-steps merge` を CD が実行してマージする PR。`merge.actor: human` の設定
- `direct` と規則のある `strict` は対象外。承認に結び付けた呼び出しはキューを使わない通常のマージで送る（[ndf-release-approval-plain-merge.md](ndf-release-approval-plain-merge.md)）

## 仕様

### 集約

| 集約 | 書き換えてよいもの | 根 | 値オブジェクト |
| --- | --- | --- | --- |
| キューの項目 | GitHub。NDF は追加と外す要求だけを送る（`ci_queue`） | merge queue の項目（PR 1 件に 1 つ） | 追加時刻・位置 |

マージの承認の証跡と、承認とキューの項目の結び付け（`ndf:merge-queue-entry`）の形は [ndf-release-approval-from-settings.md](ndf-release-approval-from-settings.md) が正である。

### 常に成り立つ条件

| # | 条件 | 破れたときの扱い |
| --- | --- | --- |
| I2 | NDF だけで照らす経路の PR は、先行 PR に設定を変えうる PR がある間、キューに置かない。先行 PR が承認の前からいたか後から入ったかは区別しない | 入れる前なら入れずに待つ。入れた後なら自分を外して待つ。待ちの上限で `ci_pending` |
| I3 | NDF が GitHub を読み直せる間（投入の前から、マージを確かめるまで）、承認の後にマージ先の `.ndf/project.json` のバージョンが変われば、投入を止めるか自分の項目を外す。下の R1〜R4 はこの条件の例外で、マージ後の警告で知らせる | `approval_stale`。外せたと確認できなければ `transient` |

I2（先行 PR が設定を変えうるか）と I3（設定のバージョンが承認時と違うか）は別の判定で、混ぜない。

### `ndf ci merge` の送り方

| 場合 | 結果 |
| --- | --- |
| `merge-queue` で、規則を読め merge queue がある | NDF だけで照らす経路でキューへ入れる。`outputs.queue_check` は `self` |
| 規則を読めない・merge queue が無い | `refused` |
| `direct`・規則のある `strict` | キューを使わない通常のマージで送る（[ndf-release-approval-plain-merge.md](ndf-release-approval-plain-merge.md)） |
| `--approved-config` だけを受け、`--presentation` か `--approval` が無い | `refused`。停止理由に足りない引数を示す |

### NDF だけで照らす経路の処理の流れ

```mermaid
sequenceDiagram
    participant S as 会話のセッション
    participant N as ndf ci merge
    participant G as GitHub
    S->>N: 承認に結び付けて打つ
    N->>G: 設定のバージョンと承認を読む
    N->>G: キューの項目と先行 PR の変更ファイルを読む（入れる前）
    N->>G: PR をキューへ入れる
    N->>G: 先行 PR をもう一度読む（入れた後）
    loop キューを出るまで
        N->>G: 設定のバージョン・承認・PR の状態を読む
    end
    N->>G: マージ後の照合
    N-->>S: マージした／止まった（next 付き）
```

1. 設定と承認を読む。承認の後に設定が変わっているか承認が失効していれば、入れずに `approval_stale` で止まる。PR が既にキューにあれば、先に自分の項目を外し、外せたと確認できたときだけ `approval_stale` を返す。確認できなければ `transient` で、停止理由に「PR はキューに残っている」と失効の事実を書く。PR が既にマージ済みなら、手順 6 のマージ後の照合だけを行う
2. PR が既にキューにあれば（中断の後の打ち直しなど）、承認に結び付けた項目（PR 番号と HEAD が承認と一致する項目）を特定して手順 5 へ進む。結び付いていない項目は結び付けを書き、書けたときだけ手順 5 へ進む
3. 入れる前の確認: 先行 PR に設定を変えうる PR があれば、入れずに待つ。待つ間も設定のバージョンと承認を毎周期読み、変われば `approval_stale` で止まる。待ちに入った時点で、待ちの理由と上限の時刻を進行の出力に 1 行出す
4. 投入: 追加の記録（`ndf:merge-queue-enqueue`。承認の ID・`kind`・経路・GitHub のキューのマージの方式・承認時の設定）を書いてから、追加の要求を送る。応答の追加時刻で項目を特定し、結び付け（`ndf:merge-queue-entry`）を書く。結び付けを書けなければ監視へ進まず、その項目を外して `transient` で報告する
5. 入れた後の確認: 先行 PR をもう一度読む。設定を変えうる PR があれば、外した記録を書いてから自分の項目を外し、手順 3 へ戻る。読み取りが失敗したとき・一覧が不完全なときも自分の項目を外す
6. キューを出るまで、マージ先の設定のバージョン・PR の状態・承認（コメントを最後のページまで）を、間隔を伸ばしながら読む。承認が取り消されれば自分の項目を外す。マージされたら、マージ後の照合を行う

#### 場面ごとの結果

| 場面 | 結果 | `next` |
| --- | --- | --- |
| 入れる前に、設定を変えうる先行 PR がある | 待つ。`ci_budget`（キューの待ちの通算の秒。既定は工程のパラメータ表の値で 3,600 秒）を使い切れば `ci_pending` | 同じ `ndf ci merge`（`--requeue` なし） |
| 入れる前の読み取りが HTTP エラー・応答の不正・時間切れで失敗した | 入れずに `transient` | 同じ `ndf ci merge` |
| 一覧が不完全（キューが 10 ページ＝1,000 項目を超える、変更ファイルが 3,000 件の上限を超える、全件数を確認できない）。入れる前 | 設定を変えうるものとして待つ。待ち切れなければ `ci_pending` | 同じ `ndf ci merge`（`--requeue` なし） |
| 同上。入れた後 | 自分の項目を外してから、入れる前の待ちへ戻る | — |
| 入れた後に設定を変えうる先行 PR が現れ、自分を外せた（自己外しの通算が 3 回未満） | 自動で入れる前の待ちへ戻る。再投入の上限に数えない | — |
| 同上で、3 回目の自己外しを確認した | キューの外で `ci_pending`。確認した先行 PR の番号・状態と、再開の条件（先行 PR がキューを出たら同じコマンドを打ち直す）を結果に載せる。承認は有効のまま残す | 無し |
| NDF 以外の理由で外れた PR の入れ直しが、同じ承認の上限（1 回）に当たった | `ci_pending` | 承認の取り直しを案内する |
| 入れた後の読み取りが失敗した・自分を外す要求が失敗した | 自分の項目を外しに行き、外せても外せなくても `transient`（外せなければ「PR はキューに残っている」と書く）。既にマージされていれば成功を返してマージ後の照合を行う | 同じ `ndf ci merge` |
| 外す要求の応答の項目の追加時刻が結び付けと違う、または項目を識別できない | `transient`。自動で再投入しない。停止理由に「別の項目を外した可能性」を書く | 同じ `ndf ci merge` |
| 待つ間に設定のバージョンが変わった | `approval_stale` | 承認を取り直す |
| 待つ間に承認が取り消された | 自分の項目を外して `approval_stale`。外せなければ `transient` | 取り直し／同じ `ndf ci merge` |

#### 先行 PR の読み取り

- キューの項目は 100 件ずつ最大 10 ページ（1,000 項目）読む
- 先行 PR の変更ファイルは最後のページまで読む。改名・複製（`status` が `renamed`・`copied`）で `previous_filename` を確認できないものは、設定を変えうるものとして扱う
- 一覧を読む前に PR を 1 件読んで根拠（HEAD・マージ先の先端・`changed_files`）を控え、件数が `changed_files` と合う一覧は、読み終わりにもう 1 件読んで根拠を比べる。読む間に HEAD やマージ先が変わると、別の差分を古い HEAD に結び付けるためである。根拠が変わったら `files_retries` 回まで読み直す。一覧の HEAD がキューの項目の HEAD と違えば不完全とする
- `changed_files` が 3,000 を超えるか読めなければ不完全とする（3,000 ちょうどは完全）
- 待つと決まった周期は、その時点で残りの PR を読まない。前の周期で待つ原因になった PR を先に読む。投入できると判断する周期だけ全件を確かめる

#### 追加の記録の種類と再投入の数え方

追加の記録は `kind` を持つ。

| `kind` | 意味 | 再投入の上限（`requeue`。1 回）に数えるか |
| --- | --- | --- |
| `first` | 最初の投入 | 数えない |
| `after-earlier-entry` | 先行 PR の確認で NDF 自身が外した後の入れ直し | 数えない |
| `requeue` | NDF 以外の理由か期限で外れた後の入れ直し | 数える |

`kind` を持たない古い記録は、上限に数える（安全側）。

自分を外す要求を送る直前に、外した記録（`ndf:merge-queue-removal`）を書く。内容は承認の ID・外す項目の追加時刻・理由（`earlier-entry` か、入れた後の読み取りの失敗の `read-failed`）である。後の入れ直しを上限に数えないのは理由が `earlier-entry` のときだけで、どちらの理由も自己外しの通算に数える。

打ち直しの `kind` は次の順で決める。

1. 同じ承認の外した記録があり、その追加時刻が最新の結び付けと同じで、同じ追加時刻の除外の意図と `removed` の結果の記録がそろい、その項目が今のキューに無ければ `after-earlier-entry`
2. それ以外で、同じ承認の追加の記録が既にあれば `requeue`
3. 追加の記録が無ければ `first`

- 自己外しの通算は、外す要求の前に記録を書いて全記録を読み直し、自分の記録が先頭 3 件（`earlier_removals`）に入らなければ、外した後に入れ直さず `ci_pending` で止まる。外すこと自体は通算にかかわらず行う
- 1 つの承認で投入できるのは最大 4 回（最初の 1 回と入れ直し 3 回）である。追加の要求を送る前に、`first` と `after-earlier-entry` の追加の記録の合計が 4 に達していれば、送らずに `ci_pending` を返す
- 同時投入の排他は既存の順番（`turn`）による。先に書いた追加の記録だけが追加の要求を送れる。負けたコマンドは、勝った側の結び付けが見えるまで `binding_seconds`（120 秒）まで承認コメントを読み直す
- 通算の数え直しは、承認の対象が変わったとき（承認の取り直し）に限る

#### マージ後の照合

キューを出てマージされた後と、手順 1 で既にマージ済みだった場合（`ndf ci merge --pr` がマージ済みの PR に `ok` を返す前に、同じ書き手の経路 `self` の追加の記録があるとき）の両方で、同じ照合を行う。照合は現在の設定ではなく、追加の記録に書いたマージの方式と承認時の設定を使う。

- 設定の照合: PR を適用する前のマージ先のコミットの `.ndf/project.json` のバージョンを、承認時のバージョンと比べ、違えば `outputs.config_drift` を `drift` にする。後から設定が承認時の値に戻っても、マージの時点の値で判定する。対象 PR 自身が設定を変えるマージは警告にしない

  | 方式 | 適用前のコミット |
  | --- | --- |
  | merge commit・squash | `merge_commit_sha` の第 1 親 |
  | rebase | 先端から PR のコミット数だけ第 1 親をたどったコミット |

  コミットの形が方式と矛盾する、方式の記録が無く squash と rebase を区別できない、コミット数や親を読めないときは `unknown` にする
- 承認の照合: マージより前に承認の取り消しの記録があれば `outputs.approval_revoked` を返す。提示の更新・書き手の違い・記録の欠落など、取り消しと区別できない証跡の不足と、取り消しとマージの前後を決められないときは `unknown` にする
- 結び付けを書けないままマージされた項目は、投入の応答の追加時刻か結び付けの項目の識別子と照合できた追加の記録に限って承認を確定し、`outputs.entry_unbound` で知らせる。照合できなければ `config_drift` と `approval_revoked` を `unknown` にする

**通常のマージとの共有**: `outputs.config_drift` と `approval_revoked` は、承認に結び付いた通常のマージ（`direct` と規則のある `strict`）でも同じ意味で使う。適用前のコミットの設定を承認したバージョンと照らす部分（`config_drift_at`）と、承認の取り消しの判定（`revoked_before`）を両方の経路が呼ぶ。キューの経路は適用前のコミットを求めてから `config_drift_at` を呼ぶ。通常のマージは、`pending` などの値と記録を持ち、`entry_unbound`・`queue_check` は載せない（[ndf-release-approval-plain-merge.md](ndf-release-approval-plain-merge.md)）。

#### この経路が保証しないこと

次の 4 つは I3 の例外で、NDF は止められず、マージ後の照合で知らせるにとどまる。マージ直前の設定を特定できないときは、警告が無い状態にせず `unknown` にする。

| # | 場合 | 知らせ方 |
| --- | --- | --- |
| R1 | 入れた後に、設定を変える PR が先頭へ入れる指定（`jump`）で入り、同じグループでマージされる。NDF が `jump` を使うのは版上げの PR だけで、配布に関わる設定の変更はリリース承認の資料に載る | `outputs.config_drift` |
| R2 | 承認の取り消しが、NDF の読み直しの周期より近い間にキューのマージと重なる。キューの中の検査を置いても、検査の成功の後の取り消しは止められない | 取り消しがマージより前なら `outputs.approval_revoked` |
| R3 | 入れる前の確認の後に設定を変える PR が先に入り、入れた後の読み取りの前に両方がマージされる（`jump` が無くても起き得る） | `outputs.config_drift` |
| R4 | 投入の後に結び付けを書けず、その項目を外す前にマージされる | `outputs.entry_unbound`。照合できなければ `unknown` |

R1・R3 と、R2 のうち検査の実行より前の取り消しは、キューの中の検査があれば止められた。その検査は組織のルールセットを前提にし、利用者がいないので取り除いた（「取り除いた機能」）。これらを受け入れて NDF だけで照らす経路を使う。

## データ・設定

| 値 | 置き場 | 意味 |
| --- | --- | --- |
| `requeue` | `plugins/ndf/contracts/limits/release.dispatch-retry.json` | NDF 以外の理由か期限で外れた後の再投入の上限（1） |
| `binding_seconds` | 同上 | 同時投入に負けたコマンドが結び付けを待つ上限（120 秒） |
| `earlier_removals` | 同上 | 同じ承認で自己外しできる通算の回数（3） |
| `files_retries` | 同上 | 先行 PR の変更ファイルを読む間に根拠が変わったときの読み直しの回数（3） |
| `ci_budget` | 工程のパラメータ表（`--budget` で上書き） | キューの待ちの通算の秒 |

`ndf ci merge` の結果に足したキーは `outputs.queue_check`（`self`）、`outputs.config_drift`（`drift`・`unknown`）、`outputs.approval_revoked`、`outputs.entry_unbound` である。`outputs.queue_check` は merge queue でマージした結果に載る。結果のスキーマ（`plugins/ndf/contracts/schemas/result.schema.json`）の列挙は `self` だけで、`checked` は #5664 で外した。

PR のコメントの記録は次のとおりである。

| マーカー | 書くもの |
| --- | --- |
| `ndf:merge-queue-enqueue` | 追加の記録（`kind`・経路・キューのマージの方式・承認時の設定を含む） |
| `ndf:merge-queue-removal` | 自己外しの直前に書く外した記録 |

## 外部連携

| GitHub の API | 使い方 |
| --- | --- |
| GraphQL の `MergeQueue.entries` | キューの項目と順番を読む |
| REST の `GET /repos/{repo}/pulls/{n}/files` | 先行 PR の変更ファイル（`filename`・`previous_filename`・`status`）を読む。1 ページ最大 100 件、全体で 3,000 件まで |
| REST の `GET /repos/{repo}/pulls/{n}` | 根拠（HEAD・`changed_files`）とマージ後の `merge_commit_sha` を読む |
| GraphQL の `enqueuePullRequest`・`dequeuePullRequest` | 追加と、自分の項目を外す要求。外す要求の応答の `mergeQueueEntry.enqueuedAt` を結び付けと照合する |
| GraphQL の `IssueComment` の `lastEditedAt`・`includesCreatedEdit` | 記録が編集されていないことの判定 |

## セキュリティ

- 承認の後に設定が変わった PR をマージしない保証を、NDF が読み直せる範囲で保つ（I3）。読み直せない範囲（R1〜R4）はマージ後に知らせる

## 運用

- **待ち**: 入れる前の待ちとキューを出るまでの待ちは長くなり得るので、`ndf ci merge` を呼ぶ進行役は背景で起動して完了の通知を待ち、その間に別の作業を進める
- **API の費用**: 先行 PR の全件の確認 1 回の要求数は、キュー一覧のページ数を Q、先行 PR の数を N、変更ファイルのページ数を F として Q + N×(F+2) である。N=5・Q=1・F=1 で、待ちなしは約 34 要求、入れる前の待ちが続く代表例で最大 273 要求（認証済みの枠の約 5%）である。先行 PR が多く後ろの PR が次々に原因になるキューでは枠を超え得るので、待つ間に見積もり直す
- **未確認のまま残ること**:
  - キューが 1,000 項目を超える場合と、変更ファイルが 3,000 件を超える PR の実機の応答。読み切れないときは待つ側に倒す
  - `dequeuePullRequest` が追加時刻で対象を固定できるか。照合から外すまでの入れ替えは防げない
  - `previous_filename` が改名・複製で常に返るか。確認できない改名は設定を変えうるものとして扱う
  - 自己外しの通算の上限 3 回の妥当性。初期値で、実運用で測り直す

## テスト観点

テストは `plugins/ndf/tests/` の `adapters/test_ci_cli_queue_self.py`・`test_ci_cli_queue_merged.py`・`test_ci_queue_after_check.py`・`test_ci_cli_target.py`・`test_ci_cli_target_queue_wait.py`・`test_ci_queue_entry_approved.py`・`test_merge_queue.py`・`test_github_rules.py`・`test_github_merge.py`、`core/test_merge_queue_records.py` にある。待ちは偽の時計で確かめ、実際の時間を待たない。

- merge queue の構成によらず、キューへの追加が送られ、`outputs.queue_check` が `self` になること
- `merge-queue` で `--approved-config` だけの呼び出しが `refused` で止まること
- 設定を変えうる先行 PR があると入れずに待ち、上限で `ci_pending` と `--requeue` の無い `next` を返すこと。改名（`previous_filename`）と確認できない改名も変えうるものとして扱うこと
- 入れた直後に先行 PR が現れると自分を外して待ちへ戻り、再投入の上限に当たらないこと。自己外しが 3 回目で `ci_pending` になり `next` を返さないこと。外した直後に中断した打ち直しが `after-earlier-entry` になり、外した記録が無いときや項目が残るときはならないこと。`kind` の無い記録を上限に数えること
- キューが 10 ページを超える・変更ファイルが 3,000 件を超える・`changed_files` を読めないときに待ち、3,000 ちょうどは完全として扱うこと。読む間に HEAD が変わると読み直すこと
- 入れる前の読み取りの失敗で `transient`、入れた後の失敗で自分の項目だけを外して `transient` になること
- 外す要求の応答の追加時刻が合わない・項目が無いとき、`transient` で再投入しないこと
- 結び付けを書けないとき、監視へ進まず項目を外して報告すること
- 失効した投入済み PR は、外せたときだけ `approval_stale` で、外す要求が失敗すれば `transient` になること
- 承認の後に設定が変わると、入れる前でも待つ間でも `approval_stale` になること。待つ間の承認の取り消しで外して `approval_stale` になること
- マージ後の照合で、対象 PR 自身の設定の変更を警告しないこと、設定が承認時の値に戻っても `drift` になること、方式ごとに適用前のコミットを正しく選ぶこと、特定できないとき `unknown` になること、中断の後にマージ済みの入口でも同じ結果になること、取り消しがマージより前のときだけ `approval_revoked` になること
- 要求数が見積もりどおりで、待つと決まった周期は残りの先行 PR を読まないこと。待ちに入った時点で理由と上限の時刻を 1 行出すこと
- 停止理由と `next`、手順書の「merge queue でのマージ」に、GitHub の画面からマージする手順が無いこと（手順書はレビューで読んで確かめる）

## 関連リンク

- [ndf-release-approval-from-settings.md](ndf-release-approval-from-settings.md): 承認に結び付けた `ndf ci merge` の照合・キューの待ち（#4795）
- [ndf-production-merge-approval.md](ndf-production-merge-approval.md): 本番へのマージの承認の証跡
- 要求の元: https://github.com/devbasex/ai-plugins/issues/5099 、実装の PR: https://github.com/devbasex/ai-plugins/pull/5152
- 取り除いた経緯: https://github.com/devbasex/ai-plugins/issues/5664 （設計 PR #5642 への利用者の判断）
