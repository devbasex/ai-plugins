# merge queue の検査を置けないリポジトリでの ndf ci merge と、検査の構成を整える ndf ci queue-setup

`merge.method` が `merge-queue` のリポジトリで、merge queue の検査（`ndf ci queue-check`）を置けない構成でも、承認済みの PR を `ndf ci merge` だけで本番のブランチへ出す仕組みと、検査の構成を利用者の許可の下で整える `ndf ci queue-setup` の仕様である（ https://github.com/devbasex/ai-plugins/issues/5099 ）。

**手順は Skill の記述を正とする。ここに書き写さない。**

| 何の正か | 置き場 |
| --- | --- |
| merge queue の検査を置く順番と、構成を整えないで出す場合の案内 | [`release` の references/release-workflow.md](../../plugins/ndf/skills/release/references/release-workflow.md) の「merge queue の検査を置く」 |
| 承認に結び付けた `ndf ci merge` の照合・キューの待ち・キューの検査 | [ndf-release-approval-from-settings.md](ndf-release-approval-from-settings.md) |
| 引数の一覧 | `ndf ci merge --help`・`ndf ci queue-setup --help` |

## 概要

承認に結び付けた `ndf ci merge`（`--presentation`・`--approval`・`--approved-config` の 3 つを受けた呼び出し）は、merge queue へ入れる経路を 2 つ持つ。どちらの経路でも、PR は手動マージなしで出る。

| 経路 | 選ぶ条件 | 承認と設定のバージョンを照らすもの | `outputs.queue_check` |
| --- | --- | --- | --- |
| キューの検査で照らす経路 | 下の 3 つの条件がそろう | キューの検査（マージの直前）と NDF の読み直し | 載らない |
| NDF だけで照らす経路 | 3 つの条件のどれかが欠ける | NDF。入れる前・入れた後・キューを出るまでの読み直しと、マージ後の照合 | `self` |

3 つの条件は、`core/merge_method.py` の `queue_checkable` が判定する。

| # | 条件 |
| --- | --- |
| (1) | merge queue のグループの方式が `ALLGREEN` |
| (2) | 必須のチェック `ndf-release-config` の発行元が GitHub Actions |
| (3) | ルールセットの `workflows` の規則が、検査のテンプレート `ndf-release-queue-check.yml` をコミットの SHA で固定し、固定先の定義が配ったテンプレートと起動イベント・ジョブ名・検査コマンドの形で一致する。定義を取得できないときは満たさないものとして扱う |

検査の構成を整える作業（条件 1〜3 を満たすルールセットの変更）は `ndf ci queue-setup` が行う。ルールセットを書き換えるのは、利用者の許可の記録があるときだけである。

### 用語

語の定義は用語集（[docs/glossary/ndf-release.md](../glossary/ndf-release.md)）が正である。この仕様で使う語は「NDF だけで照らす経路」「ルールセット変更の許可」「固定先」「自己外し」である。ほかに、この仕様では次の呼び方を使う。

| 呼び方 | 指すもの |
| --- | --- |
| 先行 PR | merge queue で自分の項目より前に並ぶ項目の PR |
| 設定を変えうる PR | 変更ファイルの新しいパス（`filename`）か旧パス（`previous_filename`）が `.ndf/project.json` の PR |

### 構成要素

`plugins/ndf/src/ndf/` からの相対パスで示す。

| 構成要素 | 責務 |
| --- | --- |
| `core/merge_method.py` の `queue_checkable`・`queue_route` | 3 つの条件のうち満たさないものを返し、経路（`CHECKED`・`SELF`）を選ぶ |
| `ci_plan.py` | 経路を `Plan.route` に持たせる。条件の欠けを `refused` にしない。失効した投入済み PR を外す処理（`expire_entry`）を 1 か所に持つ |
| `ci_queue.py`・`ci_queue_earlier.py`・`ci_queue_expiry.py` | NDF だけで照らす経路の、入れる前の待ち・投入・入れた後の確認・自己外し・キューを出るまでの読み直し |
| `ci_queue_merged.py` | マージ後の設定と承認の照合（`outputs.config_drift`・`approval_revoked`・`entry_unbound`）。通常のマージの突き合わせと記録の書式も持つ |
| `core/merge_approval.py` | 追加の記録の種類（`kind`）と、外した記録（`ndf:merge-queue-removal`）の書式と数え方 |
| `adapters/github_queue.py` | キューの項目・先行 PR の変更ファイル・マージ前のコミットを読む |
| `ci_setup.py`・`ci_setup_apply.py` | `ndf ci queue-setup` の読み取り・提示・回答と、適用 |
| `core/ruleset_permission.py` | ルールセット変更の提示・許可・意図・結果の記録の書式、変更の識別子、提示のハッシュ、信用の判定 |
| `core/canonical_digest.py` | 正規化した JSON の SHA-256（変更の識別子と期待値の計算に使う） |
| `adapters/github_rules.py` | ルールセットの読み書きと、コメントの編集情報・書き手の権限の読み取り |

```mermaid
graph TD
    A[ci_cli<br/>ndf ci merge・queue-setup] --> B[ci_plan<br/>経路を選ぶ]
    B --> C[ci_queue<br/>確認と待ち]
    A --> D[ci_setup<br/>構成を整える]
    C --> E[github_queue・github_rules]
    D --> E
```

## 背景

以前の `ndf ci merge` は、3 つの条件のどれかが欠けると `refused` で止まり、次のコマンドを返さなかった。このため PR を出すには GitHub の画面での手動マージが要った。さらに、条件 3 の `workflows` の規則は組織か Enterprise のレベルでしか設定できず、組織のルールセットは Enterprise のプランの機能である。ai-plugins の組織は `free` プランで、リポジトリのルールセットへ `workflows` の規則を足すと GitHub が 422 で断った（2026-12-02 に実測）。構成そのものを作れないリポジトリがあるので、構成の欠けを止める理由にするのをやめ、NDF が自分で承認と設定を照らす経路を足した。

決定と理由は次のとおりである。

| 決定 | 理由 |
| --- | --- |
| 構成の欠けで止めず、NDF だけで照らす経路でキューへ入れる | 構成を作れないリポジトリでも手動マージを不要にするため。構成を整えるサブコマンドだけを足す案は、`workflows` の規則を足せないリポジトリで `refused` が残るので採らない |
| 「設定を変えうる」は先行 PR の変更ファイル（REST の `GET /repos/{repo}/pulls/{n}/files`）の新旧のパスで判定する | PR の HEAD の `.ndf/project.json` と承認したバージョンを比べる案は、古い起点から切った PR を誤って待たせた。GraphQL の変更ファイルは旧パスを持たない |
| 先行 PR の確認は入れる前と入れた後の 2 回行い、判定は保持せず毎回読む | 入れる前だけでは投入の直前に前へ入った項目を取りこぼし、入れた後だけでは入れて外す周回が増える。判定の保持は基点の確認で要求数が減らず、実測した根拠も無いので足さない |
| 3 つの条件がそろうときは、NDF だけで照らす確認を足さない | キューの検査がマージの直前に照らすので二重になり、そろう構成の振る舞いを変えないため |
| ルールセットの変更は別のサブコマンドに分け、読み取り・許可・適用の 3 つにする | ルールセットは認可の設定（必ず人の承認が要る操作）なので、マージの操作が許可なく変えないため。許可の記録と変更を 1 つにすると、許可が無いとき止まることが成り立たない |
| 許可の経路は会話の回答（`chat`）だけを信用する | 設計承認ゲート・リリース承認ゲートの記録は提示のハッシュ・識別子・対象を持たず、突き合わせを通らない。ゲートの経路は https://github.com/devbasex/ai-plugins/issues/5148 で作り直す |
| 自分の項目を外すときは、外す直前と外す要求の応答の 2 回、追加時刻を照合する | `dequeuePullRequest` は PR の ID しか取らないので、照合から外すまでの間に入れ替わった項目を外し得る。応答の照合で取り違えに気づき、再投入を止める |

## 対象範囲

- 対象: `merge.method` が `merge-queue` で、マージを `ndf ci merge` が担う PR（承認に結び付けた呼び出し）
- 対象外: `ndf release-steps merge` を CD が実行してマージする PR。`merge.actor: human` の設定
- `direct` と規則のある `strict` は対象外。承認に結び付けた呼び出しはキューを使わない通常のマージで送る（[ndf-release-approval-plain-merge.md](ndf-release-approval-plain-merge.md)）
- `queue-setup` が変えるのは対象のルールセットだけである。`--org` を使うと組織のルールセットが変わり、影響はそのルールセットが当たる組織内のほかのリポジトリにも及ぶ

## 仕様

### 集約

| 集約 | 書き換えてよいもの | 根 | 値オブジェクト |
| --- | --- | --- | --- |
| ルールセット変更の許可 | `ci_setup`（`--permit`・`--apply`） | 提示（`ndf:ruleset-presentation`）・許可（`ndf:ruleset-permission`）・意図（`ndf:ruleset-intent`）・結果（`ndf:ruleset-applied`）のコメント | ルールセットの ID（組織なら組織名も）・変更の識別子・提示のハッシュ・許可した人・回答の抜粋と原文のハッシュ・適用の結果 |
| キューの項目 | GitHub。NDF は追加と外す要求だけを送る（`ci_queue`） | merge queue の項目（PR 1 件に 1 つ） | 追加時刻・位置 |

マージの承認の証跡と、承認とキューの項目の結び付け（`ndf:merge-queue-entry`）の形は [ndf-release-approval-from-settings.md](ndf-release-approval-from-settings.md) が正である。

### 常に成り立つ条件

| # | 条件 | 破れたときの扱い |
| --- | --- | --- |
| I1 | `--apply` がルールセットを変えるのは、許可の記録の変更の識別子が、今のルールセットから組み直した識別子と同じときだけである | 変えずに `precondition` |
| I2 | NDF だけで照らす経路の PR は、先行 PR に設定を変えうる PR がある間、キューに置かない。先行 PR が承認の前からいたか後から入ったかは区別しない | 入れる前なら入れずに待つ。入れた後なら自分を外して待つ。待ちの上限で `ci_pending` |
| I3 | NDF が GitHub を読み直せる間（投入の前から、マージを確かめるまで）、承認の後にマージ先の `.ndf/project.json` のバージョンが変われば、投入を止めるか自分の項目を外す。下の R1〜R4 はこの条件の例外で、マージ後の警告で知らせる | `approval_stale`。外せたと確認できなければ `transient` |

I2（先行 PR が設定を変えうるか）と I3（設定のバージョンが承認時と違うか）は別の判定で、混ぜない。

### `ndf ci merge` の経路の選択

```mermaid
graph TD
    A[ndf ci merge] --> B{3 つの条件<br/>がそろう?}
    B -->|そろう| C[キューへ入れる<br/>キューの検査も照らす]
    B -->|欠ける| D[先行 PR を<br/>確かめて入れる]
    C --> E[キューを出るまで<br/>NDF が読み続ける]
    D --> E
```

| 場合 | 結果 |
| --- | --- |
| 3 つの条件のどれかが欠ける | NDF だけで照らす経路でキューへ入れる。`outputs.queue_check` は `self` |
| 3 つの条件がそろう | キューの検査で照らす経路。`outputs.queue_check` は載らない |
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
| R2 | 承認の取り消しが、NDF の読み直しの周期より近い間にキューのマージと重なる。キューの検査も、検査の成功の後の取り消しは止められない | 取り消しがマージより前なら `outputs.approval_revoked` |
| R3 | 入れる前の確認の後に設定を変える PR が先に入り、入れた後の読み取りの前に両方がマージされる（`jump` が無くても起き得る） | `outputs.config_drift` |
| R4 | 投入の後に結び付けを書けず、その項目を外す前にマージされる | `outputs.entry_unbound`。照合できなければ `unknown` |

R1・R3 と、R2 のうち検査の実行より前の取り消しは、キューの検査があれば止められる。ai-plugins のようにリポジトリのルールセットしか持てないリポジトリでは検査を足せないので、これらを受け入れて NDF だけで照らす経路を使い続ける。

### `ndf ci queue-setup`

引数なしは読み取りだけを行う。`--permit` は許可の記録、`--apply` はルールセットの変更を行う。`--permit` には `--present` か `--answer` のどちらか一方だけを付け、`--apply` と同時に指定しない。1 回の実行で扱う変更は `--change` で指す 1 つだけである。

#### 変更の単位

| 変更 | 対象のルールセット | 足す・外す内容 | 出す場合 |
| --- | --- | --- | --- |
| A | リポジトリのルールセット | `merge_queue` の規則のグループの方式を `ALLGREEN` にする（条件 1）。merge queue の規則はリポジトリのルールセットでしか設定できない | グループの方式が `ALLGREEN` でないとき |
| B | 組織のルールセット（`--org`） | `workflows` の規則（固定先のコピーを SHA で固定）と、必須のチェック `ndf-release-config`（発行元は GitHub Actions）（条件 2・3） | 下の B1〜B6 を全部満たすとき |

- 記録の形（`core/ruleset_permission.py`）と変更の識別子は、外す必須のチェックを持つ変更 C（種類 `C`）も受ける。ただし今の読み取り（`ci_setup.survey`）は C を `outputs.changes` に出さない
- 変更ごとに別の識別子を持ち、別々に許可を取り、別々に適用する。A の許可で B を適用することはできない
- 適用の順は A、B である。B の提示の前と適用の直前に B1 を確かめる
- 必須のチェックを足すのは、SHA で固定する `workflows` の規則を同じ変更（B）で足すときだけである。固定しない workflow のチェックを必須にすると、先行 PR が workflow を書き換えたときに従来通れた PR が止まり、キューが塞がる
- リポジトリのルールセットしか持てないときは B を出さず、足せない理由を `outputs.missing` に `blocked` で示す

#### B の適用条件

B1・B4・B5・B6 は、組織のルールセットが当たるすべてのリポジトリとブランチで確かめる。提示の前と適用の直前の 2 回確かめ、1 つでも欠ければ `precondition` で止まり、停止理由に欠けた条件と直し方を書く。

| # | 条件 | 欠けたときの直し方 |
| --- | --- | --- |
| B1 | 有効なグループの方式が、対象のすべてで `ALLGREEN`（`HEADGREEN` では末尾の項目のチェックだけで複数の項目がまとめてマージされる） | A を先に適用する |
| B2 | 固定先のコピーのファイル名が `ndf-release-queue-check.yml` | `--workflow-path` をこのファイル名にする |
| B3 | 固定先の SHA の中身が、`NDF_TAG` の置換（テンプレートのリリースタグ名の置き場を配布した版のタグ名へ書き換えること）を除いて配ったテンプレートと同一で、`NDF_TAG` が残っておらず、置換後のタグが解決でき、そのタグの版が `ndf ci queue-check` とその引数を持つ | 置換した版を固定先に置く PR を出す |
| B4 | 適用対象のすべてのリポジトリが固定先を実行できる（可視性と、固定先の Actions のアクセス設定） | 固定先のアクセス設定か可視性を直す |
| B5 | 対象のリポジトリの `.github/workflows/` に、同名のジョブ `ndf-release-config` を発行するコピーが残っていない | 下の「既存のコピーの廃止」 |
| B6 | 各マージ先ブランチで、現在の HEAD への有効な承認を持つ未マージの PR が 0 件 | 先に `ndf ci merge` で出す |

固定先のコピーは、対象リポジトリの `.github/workflows/` ではなく、組織の別のリポジトリ（`--workflow-repo` の `--workflow-path`）に置く。対象リポジトリにも置くと、通常の起動と規則による起動が重なり、イベントごとに検査が 1 回余計に走るためである。

**既存のコピーの廃止**は次の順で行う。(1) 固定先にコピーを置く PR を出してマージする。(2) 対象リポジトリの既存のコピーを削除する PR を `ndf ci merge` で出す。(3) 読み取りを打ち直し、B を提示して適用する。(2) の後は、検査を発行するものが無い間、NDF だけで照らす経路で出せる。既存のルールセットが対象リポジトリのコピーのチェックを必須にしていると、コピーを削除した後に PR がマージできなくなる。その必須設定を外す変更 C は、今の読み取りが出さないので、`queue-setup` では扱えない（「未確認のまま残ること」）。

**開いている PR の扱い**: ルールセットの workflow は、規則を足した時点で開いている PR を自動では起動しない。B の提示には開いている PR を承認済みとそうでないものに分けて載せ、承認済みの PR があるうちは B を適用しない（B6）。適用の後にチェックが出ていない PR は、承認を求める前に HEAD を更新してチェックを出す。

#### 実行ごとの引数と出力

| 実行 | 必須の引数 | 出力 |
| --- | --- | --- |
| 読み取り | 無し（任意: `--repo`・`--base`・`--ruleset`・`--org`・`--workflow-repo`・`--workflow-path`） | `outputs.changes`（変更の識別子 `change`・種類・足す内容・組織のものかリポジトリのものか・影響が及ぶリポジトリ数）、`outputs.missing`（各項目の `code`・`reason`・`fix`・`state`。`state` は利用者が直せない `blocked` か、手順を踏めば足せる `pending`）、`outputs.template`（固定先のリポジトリ・パス・SHA と、配ったテンプレートと同じか） |
| 提示（`--permit --present`） | `--on <PR か Issue>`・`--change` | `outputs.presentation`（提示のハッシュと、リポジトリ付きの提示のコメントの URL） |
| 回答（`--permit --answer`） | `--on`・`--change`・`--presentation`・`--by`・`--quote`・`--answered-at` | `outputs.permission`（回答のコメントの URL。証跡になる） |
| 適用（`--apply`） | `--on`・`--change` | `outputs.applied`（`change`・`source`（`applied` か `observed`）・結果のコメントの URL・変更前の JSON の保存先） |

読み取りの `next` は次のとおりである。

| 場合 | `next` |
| --- | --- |
| 足せる変更がある | 最初の変更の `--permit --present` |
| 足せる変更が 0 件で、`pending` がある | 同じ読み取り（停止理由に準備の手順） |
| 足せる変更が 0 件で、`blocked` だけか空 | 無し（許可を求めない） |

- **対象の引き継ぎ**: 提示のコメントに対象（`--repo`・`--base`・`--ruleset`・`--org`・`--workflow-repo`・`--workflow-path`・固定先の SHA）を機械で読める形で載せる。回答と適用は `--on` と `--change` から提示を探して対象を解決する。`--on` はリポジトリ付きの提示のコメントの URL か、`--repo` を付けた番号で受ける。渡された対象が提示と違えば `precondition`。各段階の `next` は同じ対象の引数を付けて返す
- **本番のブランチ**: `--base` が無ければ、対象リポジトリの既定ブランチの `.ndf/project.json` の `branch_strategy.branches.production` を GitHub から読む。読めず `--base` も無ければ `precondition`
- 足せる変更が無いのに `--permit`・`--apply` を打ったときは、提示・許可・更新のどれも作らず `precondition`（`nothing_to_change`）で止まる。`--apply` の打ち直しで適用済みと分かる場合を除く

#### 許可の記録

| 項目 | 決め方 |
| --- | --- |
| 変更の識別子 | 対象のルールセット（種類・ID・組織名）の現在の規則、足す規則、実際の適用範囲（リポジトリ・ブランチを昇順の集合にしたもの）、外すチェック（C のみ）を、それぞれキーを並べ替えた JSON の SHA-256 にし、連結してもう一度ハッシュを取った先頭 16 桁。適用範囲が広がれば別の識別子になる。NDF は渡された値を信用せず、毎回今のルールセットから計算し直す |
| 提示 | 変更の内容・対象・影響が及ぶ範囲・固定先（B）・識別子を載せたコメント。本文のハッシュが提示のハッシュである。外部から得た値はコードスパンの JSON で書き、適用範囲の一覧はハッシュだけを書く（非公開のリポジトリ名を載せない）。一覧は AI が回答を求めるときに会話で示す |
| 回答 | 提示のハッシュ・識別子・対象のルールセット・経路（`route`。常に `chat`）・回答した人・承認の文と日時の抜粋（`--quote`・`--answered-at`）・回答の全文のハッシュを載せる。全文は手元の追跡しない保存先に置く |
| 信頼するアカウント | 書いた人と回答の承認者がともに、リポジトリのルールセットならリポジトリの admin、組織のルールセットなら組織のオーナー。コメントの投稿者の権限を GitHub から読む |
| 編集されていない | GraphQL の `IssueComment` の `lastEditedAt` が null で、`includesCreatedEdit` が偽。`updatedAt` は使わない。欄を取得できなければ証跡として受け付けない |
| 結果 | ルールセット・識別子・許可のコメントの URL・`route`・変更前の JSON のハッシュ・適用の時刻・`source` を載せる。原文と保存先のパスは載せない |

`--apply` は、提示のハッシュが一致し、信頼するアカウントが書いた、編集されていない会話の経路の回答があるときだけ書き込む。ゲートの経路の許可の記録があっても書き込まず、`precondition` で止まって会話の経路で取り直す案内を返す。

#### 適用の手順

ルールセットの更新は規則の配列全体を置き換え、条件付きの更新を持たない前提で、次の順に行う。どこで失敗しても同じ `--apply` を打ち直せる。

0. 打ち直しの照合: 信用する意図のコメントがあり、今のルールセットのハッシュがその期待値と一致すれば、書き込まずに結果のコメントだけを書く（`source` は `observed`）。結果のコメントが既にあれば何もせず既存の結果を返す。一致しなければ手順 1 から行う
1. ルールセットを読み直し、識別子を計算し直して許可と照合する
2. 変更前の JSON を、主 worktree の `.ndf/var/queue-setup/<リポジトリまたは組織>/<ルールセット ID>/` の下に、識別子と原文の SHA-256 を名前に含む追跡しないファイルとして保存する。同じ名前のファイルがあれば書き換えず、中身のハッシュが名前と合うことを確かめる。合わなければ `precondition`、保存できなければ `transient`
3. 意図のコメントを書く。期待値は、変更後のルールセットの名前・対象・`enforcement`・`bypass_actors`・`conditions`・`rules` の全体のハッシュである（規則だけにすると、別の管理者が無効にした状態を適用済みと誤るため）。書けなければ `transient`
4. PUT を送る直前にもう一度読み、手順 1 の値と比べる。違えば `precondition`。適用範囲を解決し直して提示のハッシュと突き合わせ、違えば `precondition`。同じなら手順 1 の値に足す規則だけを加えて PUT を 1 回だけ送る。結果の分からない失敗は送り直さず `transient` にする
5. 書き込みの後に読み直し、足した規則以外が手順 1 の値と同じかを確かめる。違えば `precondition` で止まり、変更前の JSON の保存先と意図のコメントを示す。自動で復元しない
6. 結果のコメント（`source` は `applied`）を書く

信用する意図・結果のコメントは、NDF の実行アカウントが書き、編集されておらず、対象・識別子・許可のコメントの URL を含み、その許可のコメントが上の条件を満たすものだけである。

#### 失敗の形

| 場合 | 停止の種類 |
| --- | --- |
| 許可が無い・識別子が違う・提示のハッシュが違う・書き込みの競合・ゲートの経路の許可 | `precondition` |
| 足せる変更が無いのに `--permit`・`--apply` を打った | `precondition`（`nothing_to_change`） |
| B の適用条件が欠けた | `precondition`（直し方を添える） |
| 固定先にコピーが無い・形が違う | `precondition`（置く PR を固定先へ `ndf ci merge` で出す手順を `next` に返す） |
| 変更前の JSON を保存できない・意図のコメントを書けない | `transient` |
| トークンに権限が無い（403） | `github`。停止理由に要る権限（リポジトリのルールセットはリポジトリの管理者、組織のルールセットは組織の管理者）を書く |
| GitHub が規則を断った（422） | `refused`。GitHub の応答を添える |

## データ・設定

| 値 | 置き場 | 意味 |
| --- | --- | --- |
| `requeue` | `plugins/ndf/contracts/limits/release.dispatch-retry.json` | NDF 以外の理由か期限で外れた後の再投入の上限（1） |
| `binding_seconds` | 同上 | 同時投入に負けたコマンドが結び付けを待つ上限（120 秒） |
| `earlier_removals` | 同上 | 同じ承認で自己外しできる通算の回数（3） |
| `files_retries` | 同上 | 先行 PR の変更ファイルを読む間に根拠が変わったときの読み直しの回数（3） |
| `ci_budget` | 工程のパラメータ表（`--budget` で上書き） | キューの待ちの通算の秒 |
| 変更前の JSON と会話の回答の原文 | `.ndf/var/queue-setup/` の下（追跡しない） | 手で戻すときの元と、回答の全文 |

`ndf ci merge` の結果に足したキーは `outputs.queue_check`（`self`）、`outputs.config_drift`（`drift`・`unknown`）、`outputs.approval_revoked`、`outputs.entry_unbound` である。`outputs.queue_check` は NDF だけで照らす経路の結果にだけ載り、キューの検査で照らす経路の結果には載らない。結果のスキーマ（`plugins/ndf/contracts/schemas/result.schema.json`）の列挙には `checked` もあるが、今の実装は返さない。結果を読む側は `checked` を必須にしない。既存の引数と返りのキーは消していない。`queue-setup` の引数の仕様記述は `plugins/ndf/contracts/schemas/io/ci.args.schema.json` にある。

PR のコメントの記録は次のとおりである。

| マーカー | 書くもの |
| --- | --- |
| `ndf:merge-queue-enqueue` | 追加の記録（`kind`・経路・キューのマージの方式・承認時の設定を含む） |
| `ndf:merge-queue-removal` | 自己外しの直前に書く外した記録 |
| `ndf:ruleset-presentation`・`ndf:ruleset-permission`・`ndf:ruleset-intent`・`ndf:ruleset-applied` | ルールセット変更の提示・許可・意図・結果 |

## 外部連携

| GitHub の API | 使い方 |
| --- | --- |
| GraphQL の `MergeQueue.entries` | キューの項目と順番を読む |
| REST の `GET /repos/{repo}/pulls/{n}/files` | 先行 PR の変更ファイル（`filename`・`previous_filename`・`status`）を読む。1 ページ最大 100 件、全体で 3,000 件まで |
| REST の `GET /repos/{repo}/pulls/{n}` | 根拠（HEAD・`changed_files`）とマージ後の `merge_commit_sha` を読む |
| GraphQL の `enqueuePullRequest`・`dequeuePullRequest` | 追加と、自分の項目を外す要求。外す要求の応答の `mergeQueueEntry.enqueuedAt` を結び付けと照合する |
| GraphQL の `IssueComment` の `lastEditedAt`・`includesCreatedEdit` | 許可などの記録が編集されていないことの判定 |
| ルールセットの REST（リポジトリ・組織） | 読み取りと PUT |

## セキュリティ

- 承認の後に設定が変わった PR をマージしない保証を、NDF が読み直せる範囲で保つ（I3）。読み直せない範囲（R1〜R4）はマージ後に知らせる
- ルールセットは認可の設定なので、変更は利用者の許可の記録があるときだけ打つ。`--by user` で AI 自身が許可を書けること自体は止めない（承認の偽装は脅威に入れない）。代わりに、提示のハッシュで「利用者が会話で見た変更」と「適用する変更」を結び付ける
- 許可の対象には組織のルールセットなら組織名を含め、別の組織への流用を防ぐ
- 変更前の JSON の原文と保存先のパスはコメントに載せない。`bypass_actors` は書き込み権限のある人にしか返らず、組織のルールセットには非公開の適用条件も含まれ得るためである

## 運用

- **ai-plugins の場合**: 組織のルールセットを持てないので、`queue-setup` の読み取りは足せる変更 0 件（B は `blocked`、A は `protect main` が既に `ALLGREEN`）で完了し、許可を求めない。`ndf ci merge` は NDF だけで照らす経路を使い続ける
- **戻し方**: NDF はルールセットを自動で復元しない。戻すときは `.ndf/var/queue-setup/` に保存した変更前の JSON を、現在の規則と比べてから手で適用する
- **待ち**: 入れる前の待ちとキューを出るまでの待ちは長くなり得るので、`ndf ci merge` を呼ぶ進行役は背景で起動して完了の通知を待ち、その間に別の作業を進める
- **API の費用**: 先行 PR の全件の確認 1 回の要求数は、キュー一覧のページ数を Q、先行 PR の数を N、変更ファイルのページ数を F として Q + N×(F+2) である。N=5・Q=1・F=1 で、待ちなしは約 34 要求、入れる前の待ちが続く代表例で最大 273 要求（認証済みの枠の約 5%）である。先行 PR が多く後ろの PR が次々に原因になるキューでは枠を超え得るので、待つ間に見積もり直す
- **未確認のまま残ること**:
  - 組織のルールセットへ `workflows` の規則を足す実機の確認（組織のルールセットを持てる実機が無い。偽の GitHub の応答で形を縛っている）。B4 の固定先のアクセス設定の読み取りも同じ
  - キューが 1,000 項目を超える場合と、変更ファイルが 3,000 件を超える PR の実機の応答。読み切れないときは待つ側に倒す
  - ルールセットの更新 API が条件付きの更新を持つか。持たない前提で前後に読み直しており、検出できない競合の窓が残る
  - `dequeuePullRequest` が追加時刻で対象を固定できるか。照合から外すまでの入れ替えは防げない
  - `previous_filename` が改名・複製で常に返るか。確認できない改名は設定を変えうるものとして扱う
  - 自己外しの通算の上限 3 回の妥当性。初期値で、実運用で測り直す
  - 既存のコピーを必須のチェックの発行元にしているルールセットから、その必須設定を外す変更 C。記録の形と識別子は受けるが、読み取りが C を出さないため、提示から適用までを通したことが無い

## テスト観点

テストは `plugins/ndf/tests/` の `adapters/test_ci_cli_queue_self.py`・`test_ci_cli_queue_merged.py`・`test_ci_queue_after_check.py`・`test_ci_cli_queue_setup.py`・`test_ci_cli_queue_setup_apply.py`・`test_ci_cli_target.py`・`test_ci_cli_target_queue_wait.py`・`test_ci_cli_queue_check.py`・`test_merge_queue.py`・`test_github_rules.py`・`test_github_merge.py`、`core/test_ruleset_permission.py`・`test_merge_queue_records.py` にある。待ちは偽の時計で確かめ、実際の時間を待たない。

- 3 つの条件を 1 つずつ欠いた場合とすべて欠いた場合で、`refused` にならずキューへの追加が送られ、`outputs.queue_check` が `self` になること。条件 3 は SHA 固定だけで形が違う場合と定義の取得の失敗も `self` を選ぶこと
- 3 つの条件がそろうとき、先行 PR の確認を行わず、キューの検査が先に並んだ PR の設定の変更を失敗にすること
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
- `queue-setup` で、A と B が別の識別子・別の許可になり、片方の許可でもう片方を書き込まないこと。`--org` の書き込みに `merge_queue` の規則を含まないこと
- B1〜B6 を 1 つずつ欠くと提示も適用も送られず `precondition` になり、適用の直前の固定先の読み直しで提示と違えば書き込まないこと
- 足せる変更が 0 件のとき、`blocked` だけなら `next` を返さず、`pending` があれば準備の `next` を返すこと。`--permit`・`--apply` を直接打つと `nothing_to_change` になること
- 提示の URL を `--on` に渡せば対象の引数なしで回答と適用ができ、違う対象を渡すと `precondition` になること。`--base` が無いとき対象リポジトリの `branch_strategy.branches.production` を読むこと
- 許可が無い・識別子が違う・提示のハッシュが違う・書いた人が admin でない・編集された・編集の欄を読めない・組織名が違う・ゲートの経路の記録のとき、書き込みが送られないこと。`updatedAt` だけが違うコメントは編集と見なさないこと
- 書き込みの競合で `precondition` になり保存先を示し、自動で復元しないこと。書き込みの成功の後の失敗を打ち直すと、書き込まず結果のコメントだけを書くこと（`observed`）。信用できない意図のコメントは使わないこと
- 変更前の JSON を書き込みの前に保存し、保存できなければ `transient` で送らないこと。コメントに原文と保存先のパスを載せないこと
- 権限の無いトークン（403）で、ルールセットを変えず要る権限を示すこと
- 停止理由と `next`、手順書の「merge queue の検査を置く」に、GitHub の画面からマージする手順が無いこと（手順書はレビューで読んで確かめる）

## 関連リンク

- [ndf-release-approval-from-settings.md](ndf-release-approval-from-settings.md): 承認に結び付けた `ndf ci merge` の照合・キューの待ち・キューの検査（#4795）
- [ndf-production-merge-approval.md](ndf-production-merge-approval.md): 本番へのマージの承認の証跡
- 要求の元: https://github.com/devbasex/ai-plugins/issues/5099 、実装の PR: https://github.com/devbasex/ai-plugins/pull/5152
- ゲートの経路の許可の作り直し: https://github.com/devbasex/ai-plugins/issues/5148
