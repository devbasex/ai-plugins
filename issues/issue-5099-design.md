# ndf ci merge: 検査の構成が無い merge queue のリポジトリでも、承認済みの PR を手動マージなしで出す（#5099）

これまで `ndf ci merge` は、merge queue の検査で承認と設定のバージョンを照らせる構成（3 つの条件）でなければ PR をキューへ入れず、ai-plugins ではその構成が作れないまま、利用者の手動マージに頼っていた。この設計では、構成が欠けていても NDF が自分で、キューの前に並ぶ項目が設定を変えないことを入れる前と入れた後に確かめ、待つ間も読み直してからキューへ入れる。構成がそろったリポジトリのキューの検査は今のまま残し、構成を整える作業は新しいサブコマンド `ndf ci queue-setup` が利用者の許可の下で行う。比べた案は「決定の記録」に、調べた GitHub の仕様は「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5099-requirements.md](./issue-5099-requirements.md)）にある。この文書は、どう解くかとその理由だけを書く。

これまでの `ndf ci merge` は、`merge.method` が `merge-queue` で承認に結び付けて打つとき、次の流れで PR を扱っていた。

```mermaid
graph TD
    A[ndf ci merge] --> B{3 つの条件<br/>がそろう?}
    B -->|そろう| C[キューへ入れる<br/>キューの検査が照らす]
    B -->|欠ける| D[refused で止まる]
    D --> E[人が GitHub の画面で<br/>マージする]
```

3 つの条件は、(1) merge queue のグループの方式が `ALLGREEN`、(2) 必須のチェック `ndf-release-config` の発行元が GitHub Actions、(3) ルールセットの `workflows` の規則が検査のテンプレート `ndf-release-queue-check.yml` をコミットの SHA で固定している、である（`core/merge_method.py` の `queue_checkable`）。キューの検査は、キューの中でマージの直前に承認と設定のバージョンを照らす。NDF の読み直しが届かない、最後の読み取りからキューの完了までの間を埋めるためである（#4795）。

**根本原因**は、これまでの設計が「照らせる構成」を、構成を整える作業より先に求めていたことにある。要求仕様書は、構成を整える PR 自体も同じ `ndf ci merge` で出すため詰まる、と整理している。さらに調べると、構成そのものが作れないリポジトリがあった。

- 条件 (3) の `workflows` の規則は、GitHub の文書では組織または Enterprise のレベルで設定する規則である（STD1）。組織のルールセットは、Enterprise のプランで設定する機能である（STD2）
- ai-plugins のルールセット `protect main` へ `workflows` の規則を足すと、GitHub が 422 で断った（2026-12-02。[Issue #5099](https://github.com/devbasex/ai-plugins/issues/5099) の「実測」）。組織 devbasex のプランは `free` である

したがって、手順書を直して構成を整える順番を示しても、ai-plugins の詰まりは消えなかった。直す場所は、構成の欠けを止める理由にしていた `ndf ci merge` の側である。

## 文脈と制約

- 承認の後にマージ先の設定が変わった PR を、マージしない保証（受け入れ条件 6・7）を弱めない（#4795）
- GitHub の画面からの手動マージを、手順にも、NDF が出せないときの逃げ道にも置かない（受け入れ条件 9）
- 構成がそろったリポジトリの振る舞いは変えない（受け入れ条件 7）。`direct` と規則のある `strict` は今のまま `refused` で止まる（受け入れ条件 8）
- ルールセットを変える操作は「必ず人の承認が要る操作」（C2）なので、利用者の許可の記録が要る（要求仕様書の前提 1）
- 普及のフェーズに入るまで後方互換は求めない（Value 4）。`queue_refusal` のような、使わなくなる関数は残さない
- merge queue は先入れ先出しでマージする。先頭へ入れる指定（`jump`）が使われなければ、後から入れた項目が先にマージされることは無い（STD3）

## 解き方の全体像

この設計では、構成が欠けていても `ndf ci merge` が PR をキューへ入れて出す。3 つの条件がそろうかは、経路を選ぶ材料にだけ使い、止める理由にしない。

```mermaid
graph TD
    A[ndf ci merge] --> B{3 つの条件<br/>がそろう?}
    B -->|そろう| C[キューへ入れる<br/>キューの検査も照らす]
    B -->|欠ける| D[前に並ぶ項目を<br/>確かめて入れる]
    C --> E[キューを出るまで<br/>NDF が読み続ける]
    D --> E
```

- 欠けるときは「NDF だけで照らす経路」を通る。キューへ入れる前と入れた後に、前に並ぶ項目の PR が `.ndf/project.json` を変えていないかを確かめる。変えていれば待ち、設定が実際に変われば `approval_stale` で承認を取り直す
- 入れた後は、構成によらず今と同じく、PR がキューを出るまでマージ先の設定のバージョンと承認を読み続ける
- 3 つの条件がそろうときは、今と同じキューの検査が加わる。NDF だけで照らす確認は足さない
- 構成を整える作業は `ndf ci queue-setup` が行う。ルールセットを変えるのは、利用者の許可の記録があるときだけである。テンプレートを置く PR は、通常の PR と同じく `ndf ci merge` で出す
- この経路は、前に並ぶ項目が設定を変えうる場合を取りこぼさないが、キューの検査が止める 2 つの場合は止められない（「この設計が保証しないこと」）

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| NDF のリリース（`ndf-release`） | 承認・merge queue への追加・本番のマージ・ルールセット変更の許可 |

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| ルールセット変更の許可（新設） | `ci_setup`（`ndf ci queue-setup --permit`） | 許可のコメント（`ndf:ruleset-permission`） | — | ルールセットの ID・変更の識別子・許可した対象の PR か Issue の番号 |
| キューの項目（GitHub が持つ。形は変えない） | GitHub。NDF は追加と外す要求だけを送る（`ci_queue`） | merge queue の項目（PR 1 件に 1 つ） | — | 追加時刻・位置 |

マージの承認の証跡と、承認とキューの項目の結び付け（`ndf:merge-queue-entry`）は、これまでの形のまま変えない。

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | ルールセット変更の許可 | 許可の記録の変更の識別子が、今のルールセットから組んだ変更の識別子と同じときだけ、`--apply` がルールセットを変える | 変えずに `precondition` で止まる |
| I2 | キューの項目 | NDF だけで照らす経路の PR は、前に並ぶ項目のうち、承認したバージョンの後に `.ndf/project.json` を変えうる PR があるあいだ、キューに置かない | 入れる前なら入れずに、入れた後なら自分を外して、`ci_pending` で止まる |
| I3 | キューの項目 | どの経路でも、承認の後にマージ先の `.ndf/project.json` のバージョンが変わっていれば、PR はキューにも `main` にも残らない | 外して `approval_stale` で止まる（今と同じ） |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E2 | マージ先の規則と設定を読み、経路（キューの検査で照らす・NDF だけで照らす）を選んだ | `ci_plan` | `ci_queue`（前に並ぶ項目の確認を足すかを決める） |
| E3 | 検査のファイルを置く PR がマージ先へ入った | `ndf ci merge` | `ci_setup`（テンプレートがあるかを読む） |
| E4 | 利用者がルールセットの変更を許可した | `ci_setup`（`--permit`） | `ci_setup`（`--apply`） |
| E5 | ルールセットに必須のチェックと規則が足された | `ci_setup`（`--apply`） | `ci_plan`（次の `ndf ci merge` が経路を選ぶ） |
| E6 | PR が merge queue へ入った | `ci_queue` | `ci_queue`（入れた後の確認と待ち） |
| E7 | 承認と設定のバージョンが照らされた | `ci_queue`・キューの検査 | `ci_queue`（マージか取り直しを決める） |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| `core/merge_method.py` の `queue_checkable` | 3 つの条件のうち満たさないものを返す（これまでと同じ）。`queue_refusal` は消す |
| `ci_plan.py` の `Plan`・`_queue_plan` | キューの検査で照らす経路か、NDF だけで照らす経路かを `Plan` に持たせる。条件が欠けることを `refused` にしない。規則を読めないときと merge queue が無いときは、これまでどおり `refused` にする |
| `ci_queue.py` の前に並ぶ項目の確認（新設） | NDF だけで照らす経路で、キューへ入れる前と入れた後に、前に並ぶ項目が設定を変えうるかを確かめ、変えうるなら待つ・外す |
| `adapters/github_queue.py` | キューの項目と、前に並ぶ項目の PR の変更ファイルを読む（読み取りを足す） |
| `ci_setup.py`（新設）`ndf ci queue-setup` | 3 つの条件の欠けと変更の内容を示し、許可を記録し、許可があるときだけルールセットを変える |
| `adapters/github_rules.py` | ルールセットの書き込みを足す（読み取りはこれまでの形） |
| `contracts/schemas/io/ci.args.schema.json` | `queue-setup` の引数 |
| `skills/release/references/release-workflow.md` | 「merge queue の検査を置く」を新しい順番に直し、手動マージの案内を外す |

```mermaid
graph TD
    subgraph エントリポイント
        A[ci_cli<br/>ndf ci merge・queue-setup]
    end
    subgraph 判断と進め方
        B[ci_plan<br/>経路を選ぶ]
        C[ci_queue<br/>確認と待ち]
        D[ci_setup<br/>構成を整える]
    end
    subgraph GitHub との接続
        E[github_queue・github_rules]
    end
    A --> B --> C --> E
    A --> D --> E
```

## 入出力のコントラクト

仕様記述は JSON Schema の `contracts/schemas/io/ci.args.schema.json` が持つ（コマンドの引数の仕様記述は、このリポジトリではこの形である）。検査は `python3 scripts/check-ndf-contracts.py` が行う。

### `ndf ci merge` の返りの変更

| 場合 | これまで | この設計では |
| --- | --- | --- |
| 3 つの条件のどれかが欠ける | `refused`。停止理由に直し方を添え、次のコマンドは無い | キューへ入れて出す。結果の `outputs.queue_check` は `self` |
| 欠けて、前に並ぶ項目が設定を変えうる | （`refused` のため、この場合は無い） | `ci_pending`。`next` に同じ `ndf ci merge`（入れた後なら `--requeue` 付き） |
| 欠けて、待つ間に設定のバージョンが変わった | （同上） | `approval_stale`。承認を取り直す |
| 3 つの条件がそろう | キューの検査が照らす | 変わらない。結果の `outputs.queue_check` は `checked` |
| 規則を読めない・merge queue が無い | `refused` | 変わらない |
| `direct`・規則のある `strict` | `refused` | 変わらない |

既存の引数と、返りのキーは消さない。足すのは `outputs.queue_check` だけである。

### `ndf ci queue-setup`（新設）

| 項目 | 内容 |
| --- | --- |
| 名前 | `ndf ci queue-setup`。引数なしは読み取りだけ、`--permit` は許可の記録、`--apply` はルールセットの変更 |
| 入力 | `--repo`・`--base`（既定は設定の本番のブランチ）・`--ruleset <ID>`（対象が 1 つに決まらないとき）・`--org <組織名>`（組織のルールセットを対象にするとき）・`--on <番号>`（許可を書く PR か Issue）・`--change <変更の識別子>`・`--by user`（`--permit` のとき） |
| 出力（読み取り） | `outputs.missing`（満たさない条件と、その条件を足すルールセットの変更）・`outputs.change`（変更の識別子）・`outputs.template`（テンプレートが `--base` にあるか・形が配ったバージョンと同じか）。`next` に `--permit` を返す |
| 出力（`--apply` の成功） | 変更前のルールセットの JSON の保存先と、変更後に満たす条件 |
| 失敗の形 | 許可の記録が無い・変更の識別子が違う・テンプレートが無い: `precondition`（テンプレートが無いときは、置く PR を `ndf ci merge` で出す手順を `next` に返す）。トークンに権限が無い: `github`。停止理由に要る権限（リポジトリのルールセットはリポジトリの管理者、組織のルールセットは組織の管理者）を書く。GitHub が規則を断った（422）: `refused`。停止理由に GitHub の応答を添える |
| 互換性 | 新しいサブコマンドなので、既存の呼び出し側は壊れない |

- 必須のチェックを足すのは、テンプレートが `--base` にあるときだけである。まだ無いチェックを、すべての PR が待って止まらないようにするためである
- `workflows` の規則を足せるのは、組織のルールセットを対象にしたときだけである（STD1）。リポジトリのルールセットを対象にしたときは、足せない条件を `outputs.missing` に理由つきで示し、足せる条件（必須のチェックとグループの方式）だけを変更の内容にする

## 処理の流れ

NDF だけで照らす経路で、PR をキューへ入れて出すまでの流れである。キューの検査を使える構成では、この流れの確認（手順 2・4）を飛ばす。

```mermaid
sequenceDiagram
    participant S as 会話のセッション
    participant N as ndf ci merge
    participant G as GitHub
    S->>N: --approved-config 付きで打つ
    N->>G: 設定のバージョンと承認を読む
    N->>G: キューの項目と変更ファイルを読む（入れる前）
    N->>G: PR をキューへ入れる
    N->>G: 前に並ぶ項目をもう一度読む（入れた後）
    loop キューを出るまで
        N->>G: 設定のバージョンと PR の状態を読む
    end
    N-->>S: マージした／止まった（next 付き）
```

1. 承認の後に設定が変わっていれば、入れずに `approval_stale` で止まる（これまでと同じ）
2. 入れる前の確認: キューにある項目のうち、承認したバージョンの後に `.ndf/project.json` を変えうる PR があれば、入れずに待つ。待つ上限は `ci_budget` で、上限に当たれば `ci_pending` で止まり、`next` に同じコマンドを返す
3. 待つ間または待った後で設定のバージョンが変わっていれば、`approval_stale` で止まる。変わらないまま項目が消えれば、手順 4 へ進む
4. 入れた後の確認: PR をキューへ入れた後に、自分より前に並ぶ項目をもう一度読む。入れる直前に前へ入った項目を取りこぼさないためである。設定を変えうる項目があれば、自分を外して手順 2 へ戻る。再投入の回数の上限（これまでと同じ値）に当たれば、`ci_pending` で止まる
5. 以降は、これまでと同じく PR がキューを出るまで、マージ先の設定のバージョンと承認を読み続ける

「設定を変えうる」の判定は、前に並ぶ項目の PR の変更ファイルに `.ndf/project.json` があるか、である（決定 2）。項目が 100 件を超えるときと、変更ファイルを最後まで読めないときは、変えうるものとして扱う。

## 非機能の実現方式

| 大項目 | 要求の条件 | 実現方式 | 確かめ方 |
| --- | --- | --- | --- |
| セキュリティ | 承認の後に設定が変わった PR をマージしない保証（受け入れ条件 6・7）を弱めない。照らせる構成の無いリポジトリで、NDF の最後の読み直しからキューのマージの完了までの間に設定が変わる場合を止められないなら、そのことを確定仕様の「この設計が保証しないこと」に書き、設計承認ゲートで利用者が受け入れる | 前に並ぶ項目の確認を、入れる前と入れた後の 2 回行い、入れた後は読み直しを続ける。止められない 2 つの場合は下の表に書き、確定仕様化の工程で確定仕様へ載せる | 受け入れ条件 6・7 のテスト。前に並ぶ項目が設定を変える場合を偽の GitHub で再現する |
| セキュリティ | ルールセットを変える操作は、利用者の許可の記録が無いと打たない（受け入れ条件 4） | `--apply` は、変更の識別子が一致する許可の記録（`ndf:ruleset-permission`）を、信頼するアカウントが書いた、編集されていないコメントから読めたときだけ書き込む | 許可の無い・識別子の違う・編集された記録で、書き込みの要求が送られない |

**この設計が保証しないこと**（NDF だけで照らす経路で、キューの検査があれば止まる場合）:

| # | 場合 | 起きる条件 | 受け入れる理由 |
| --- | --- | --- | --- |
| R1 | PR を入れた後に、設定を変える PR が先頭へ入れる指定（`jump`）で入り、同じグループでマージされる | 書き込み権限を持つ人が、意図して `jump` を使う。NDF が使う `jump` はバージョンを上げる PR だけで、その設定の変更はリリース承認の資料に載る | 通常の PR の流れでは起きない。起きたときは、マージされた後なので NDF は止められない |
| R2 | 却下の投稿とキューのマージの完了が、読み直しの間隔（最初は 10 秒）より近い間に重なる | 却下の `answer` はキューから外す要求を送るが、その要求が届く前にキューがマージを終える | 間隔の内の重なりだけで、キューの検査を足すと止められる（`ndf ci queue-setup` が足す） |

## 決定の記録

### 決定 1: 手動マージを不要にするため、構成の欠けを止める理由にせず、NDF だけで照らす経路を足す

- **質問**: 3 つの条件が欠けるとき、`ndf ci merge` は何をすべきか
- **選んだ案**: この設計では、欠けても PR をキューへ入れる。前に並ぶ項目を確かめ、読み直しを続けて、承認と設定のバージョンを NDF が照らす。条件がそろうときのキューの検査は残す
- 採らなかった案: 構成を整えるサブコマンドだけを足す（`workflows` の規則を足せないリポジトリでは、欠けが解けず `refused` が残る。実測: ai-plugins で 422）
- 採らなかった案: 構成を整える PR だけ承認なしでマージできるようにする（承認と設定のバージョンを結び付ける保証が、その PR で外れる）
- 採らなかった案: `approval.via: review` か `merge.actor: human` へ切り替える（人のマージが残り、要求の方針に反する）
- **代償**: キューの検査が止める 2 つの場合（R1・R2）は、NDF だけで照らす経路では止められない。ただし、前に並ぶ項目が設定を変える場合は止める
- 作り方: 自前で作る・標準に倣う
- 比べた候補: LIB1 / LIB2 / STD1 / STD3 / PRD1
- 根拠: Value 1 / Value 7（MVV バージョン 11）。STD1・LIB1

### 決定 2: 設定を変えうる項目を取りこぼさず、不要に待たないため、前に並ぶ項目の PR の変更ファイルで判定する

- **質問**: 前に並ぶ項目が、承認した設定のバージョンを変えうるかを、何で読むか
- **選んだ案**: この設計では、前に並ぶ項目の PR の変更ファイルの一覧に `.ndf/project.json` があるかを読む。一覧は最後のページまで読む
- 採らなかった案: PR の HEAD の `.ndf/project.json` の blob と、承認したバージョンを比べる（実測で誤判定した。#5100 は設定を触らないのに HEAD の blob が `main` の blob と違う。古い起点から切った PR はいつも待たされる）
- 採らなかった案: キューが組む一時コミットの `.ndf/project.json` を読む（一時コミットは非同期に組まれ、入れた直後は読めない。順番が遅い項目は組まれない）
- **代償**: 項目ごとに変更ファイルの照会が 1 回以上増える。項目が 100 件を超えるときは、読み切れないので待つ側に倒す
- 作り方: 標準に倣う
- 比べた候補: LIB2 / STD3 / STD4
- 根拠: Value 3 / Value 13（MVV バージョン 11）。STD4

### 決定 3: 取りこぼしと無駄な追加を両方避けるため、確認を入れる前と入れた後の 2 回行う

- **質問**: 前に並ぶ項目の確認を、いつ行うか
- **選んだ案**: この設計では、入れる前に 1 回、入れた後に 1 回行う。入れた後は、自分の前に並ぶ項目の集合が確定する（STD3）ので、そこで取りこぼしが無くなる。入れる前の確認は、設定を変える項目がある度に入れて外す無駄を避ける
- 採らなかった案: 入れる前だけ確認する（確認と追加の間に前へ入った項目を取りこぼす）
- 採らなかった案: 入れた後だけ確認する（設定を変える項目があるたびに追加と取り消しが起き、同じ承認の再投入の回数（上限 1）を使い切る）
- **代償**: 読み取りの照会が 1 回増える
- 根拠: Value 3 / Value 5（MVV バージョン 11）。STD3

### 決定 4: ルールセットの変更を許可の記録つきの別のサブコマンドに分け、構成を整える作業を AI が進められるようにする

- **質問**: 構成を整える作業（必須のチェックの追加・グループの方式・`workflows` の規則）を、どう NDF のコマンドにするか
- **選んだ案**: この設計では、`ndf ci queue-setup` を足し、読み取り・許可の記録（`--permit`）・変更（`--apply`）の 3 つに分ける。許可は利用者の会話での回答の後に記録し、変更の識別子で変更の内容に結び付ける
- 採らなかった案: 許可の記録と変更を 1 つにする（記録が自分で書くだけになり、受け入れ条件 4 の「許可の記録が無いとき止まる」が成り立たない）
- 採らなかった案: 手順書にだけ書き、AI が `gh api` で直接ルールセットを書く（許可の記録が残らず、権限が足りないときの停止理由も統一されない）
- 採らなかった案: `ndf ci merge` が必要なときに自動でルールセットを変える（マージの操作が、利用者の許可なく認可の設定を変える。C2）
- **代償**: AI が打つコマンドが 3 つに分かれる
- 作り方: 自前で作る
- 比べた候補: LIB1 / STD1 / STD2
- 根拠: Value 1 / Value 15（MVV バージョン 11）。C2

### 決定 5: キューの検査との二重にならないため、NDF だけで照らす確認を、検査を使える構成では足さない

- **質問**: 3 つの条件がそろうリポジトリでも、前に並ぶ項目の確認を行うか
- **選んだ案**: この設計では、そろうときは行わない。キューの検査が、マージの直前に承認と設定のバージョンを照らすためである
- 採らなかった案: どの構成でも常に行う（そろうリポジトリの待ちが増え、受け入れ条件 7 の「今と同じ」が成り立たない）
- **代償**: 経路が 2 つになり、テストの組み合わせが増える
- 根拠: Value 11（MVV バージョン 11）。STD3

## 影響と危険

- **働く範囲**: `merge.method` が `merge-queue` で、承認に結び付けた `ndf ci merge` を打つ、NDF を使うすべてのリポジトリに働く。`queue-setup` は、同じリポジトリのルールセットの変更に限って働く
- **プロジェクトごとに違うもの**: マージの方式は設定 `branch_strategy.merge.method` が決める。ルールセットは GitHub 側の設定で、NDF は読むだけにして、変えるのは `queue-setup` に限る
- **当たるモード**: リリース承認ゲートを持つモードの、本番へのマージ
- 同じファイルを触る別の変更: PR #5100 が `release-workflow.md` の同じセクションへ置く順番を足した（マージ済み）。この設計はそのセクションを書き直す
- 壊れうる箇所: キューの検査を使える構成の PR が、新しい経路へ意図せず入ること（決定 5。テストで縛る）。前に並ぶ項目の読み取りが失敗したときに、待たずに入れてしまうこと（読めないときは入れず、`transient` で止める）

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | `merge.method: merge-queue` を選べる。CD の workflow が反映する | 構成が欠けていても `ndf ci merge` が PR を入れる。CD が担う設定では、この経路を通らない | 無し |
| モバイルアプリ | `merge.method: merge-queue` を選べる。マージの後は手動でストアへ出す | 同じ | 無し |
| 業務文書だけ | `merge.method` を選ぶほか、`merge.actor: human` も選べる | `merge-queue` のときだけ同じ。人がマージする設定は変わらない | 無し |

### このリポジトリだけの事情

| 値 | 置く所 | 持つ Issue |
| --- | --- | --- |
| ai-plugins のルールセット `protect main` の構成（`workflows` の規則が足せない） | GitHub 側のルールセット。NDF の既定には入れない | [#5099](https://github.com/devbasex/ai-plugins/issues/5099) |
| `branch_strategy.merge.method: merge-queue`・`actor: ndf` | `.ndf/project.json` | [#5099](https://github.com/devbasex/ai-plugins/issues/5099) |

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| NDF だけで照らす経路 | `ndf ci merge` が、merge queue の検査を使えない構成のリポジトリで、NDF 自身が承認と設定のバージョンを照らして PR をキューへ入れる進め方 | 追加（`ndf-release`） |
| ルールセット変更の許可 | `ndf ci queue-setup --apply` を打ってよいという利用者の許可を、変更の識別子とともに書いた記録 | 追加（`ndf-release`） |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 受け入れ条件 1 | 3 つの条件を 1 つずつ欠いた 3 通りと、すべて欠いた場合で、偽の GitHub に `ndf ci merge` を打つと、`refused` ではなくキューへの追加の要求が送られ、結果の `outputs.queue_check` が `self` になる | 欠けを `refused` にする、または `outputs.queue_check` を返さないと落ちる |
| 受け入れ条件 1・I2（入れる前） | 前に並ぶ項目の PR が `.ndf/project.json` を変えるとき、キューへの追加の要求を送らず、`ci_pending` と同じコマンドの `next` を返す | 入れる前の確認を外すと落ちる |
| I2（入れた後） | 入れる前は空で、入れた直後に前へ設定を変える項目が現れる偽の GitHub で、自分を外し、`ci_pending` で止まる | 入れた後の確認を外すと落ちる |
| 受け入れ条件 2 | 受け入れ条件 1 の `next` を順に打つと、前に並ぶ項目が消えた後に PR がマージされる | `next` を返さずに止める、または同じコマンドで進まないと落ちる |
| 受け入れ条件 3 | 偽の GitHub で `queue-setup` の `--apply` が、必須のチェックとグループの方式をリポジトリのルールセットへ、`workflows` の規則を組織のルールセットへ足す要求を送る。テンプレートが無いときは足さず、置く PR を出す手順を `next` に返す | 順番を逆にする（チェックを先に足す）と落ちる |
| 受け入れ条件 4・I1 | 許可の記録が無い・変更の識別子が違う・編集された記録のとき、書き込みの要求が送られない | 識別子を照らさない、または編集の有無を見ないと落ちる |
| 受け入れ条件 5 | 権限の無いトークン（403）のとき、ルールセットを変えず、停止理由に要る権限が出る | 権限の不足を `refused` や別の理由に倒すと落ちる |
| 受け入れ条件 6・I3 | NDF だけで照らす経路で、承認の後に設定が変わった PR は、入れる前でも待つ間でも `approval_stale` で止まる | 待つ間の読み直しを外すと落ちる |
| 受け入れ条件 7・決定 5 | 3 つの条件がそろうとき、前に並ぶ項目の確認を行わず、既存の `test_4795_the_queue_check_fails_when_an_earlier_entry_changed_the_config` が通る | そろう構成でも確認を行うと落ちる |
| 受け入れ条件 8 | `direct` と規則のある `strict` で、`--approved-config` を受けた `ndf ci merge` が `refused` のまま（既存の `4795_a_bound_command_refuses` を使う） | 経路の選択を `direct` へ広げると落ちる |
| 受け入れ条件 9 | 手順書の文言は、書き換えを `.md` の文言の検査にせず、レビューで読んで確かめる（要求仕様書の検証手段）。停止理由は、経路ごとのテストが `next` を持つことで確かめる | — |
| 読み取りの失敗 | 前に並ぶ項目の読み取りが失敗したとき、キューへ入れず `transient` で止まる | 失敗を「設定を変える項目が無い」として進めると落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5099 | 実装する | — | `plugins/ndf/src/ndf/core/merge_method.py`、`plugins/ndf/src/ndf/ci_plan.py`、`plugins/ndf/src/ndf/ci_queue.py`、`plugins/ndf/src/ndf/ci_cli.py`、`plugins/ndf/src/ndf/ci_setup.py`（新設）、`plugins/ndf/src/ndf/adapters/github_queue.py`、`plugins/ndf/src/ndf/adapters/github_rules.py`、`plugins/ndf/contracts/schemas/io/ci.args.schema.json`、`plugins/ndf/skills/release/references/release-workflow.md`、`plugins/ndf/tests/adapters/test_ci_cli_target.py`、`plugins/ndf/tests/adapters/test_github_rules.py`、`plugins/ndf/tests/adapters/test_github_merge.py`、`plugins/ndf/tests/adapters/test_merge_queue.py`、`plugins/ndf/tests/adapters/test_ci_cli_queue_setup.py`（新設）、`docs/glossary/glossary.json`、`docs/glossary.md`、`docs/glossary/ndf-release.md` |

## 人へ残す判断

| 判断 | 当たるレッドライン | なぜ当たるか |
| --- | --- | --- |
| ルールセットを変えるサブコマンド（`ndf ci queue-setup --apply`）を足し、許可の記録を条件に打てるようにすること | C2 | ルールセットは、どの条件を満たせば `main` へ入れられるかを決める認可の設定で、変えると誰がどの条件で入れられるかが変わる |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 組織のルールセットへ `workflows` の規則を足す実機の確認 | ai-plugins の組織は `free` プランで、組織のルールセットを持てない（STD2）。偽の GitHub の応答で形を縛り、実機は `queue-setup` を使うリポジトリが現れたときに分かる |
| 前に並ぶ項目の変更ファイルの照会が、100 件を超える項目や変更ファイルが 3,000 件を超える PR で返す形 | 実機のキューで再現できない。読み切れないときは待つ側に倒すので、承認の保証は弱まらない |
| リリース後の確認 | 配ったバージョンで、ai-plugins の承認済みの PR が `ndf ci merge` だけで `main` へ入ること（受け入れ条件 2）と、そろう構成でキューの検査が今と同じく照らすこと（受け入れ条件 7）を、リリースの後に確かめる |

## 外部の調査

付録である。調べた日は 2026-12-02。

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | `workflows` の規則とルールセットの提供範囲、merge queue の仕様がこの設計の前提になる |
| 主要な製品 | 調べる | GitHub 自身の merge queue の挙動を比べる。ほかの製品は取得できず「確かめられなかったこと」に残す |
| ライブラリとサービス | 調べる | 使える GitHub の機能と API を、自前の実装と比べる |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | GitHub Docs「Available rules for rulesets」（Enterprise Cloud 向けの文書）の「Require workflows to pass before merging」 | `workflows` の規則は、組織または Enterprise のレベルで設定する | リポジトリのルールセットには足せない前提で、`queue-setup` が組織のルールセットを対象にする | https://docs.github.com/en/enterprise-cloud@latest/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets （2026-12-02） |
| STD2 | GitHub Docs「About rulesets」 | 組織のルールセットは、GitHub Enterprise のプランで設定する | ai-plugins の組織は `free` なので組織のルールセットが無く、`workflows` の規則が足せない。これを決定 1 の根拠にする | https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets （2026-12-02） |
| STD3 | GitHub Docs「Managing a merge queue」 | キューは、最新のマージ先と、キューにある PR を適用した状態でチェックを通し、先入れ先出しでマージする。先頭へ入れる指定（`jump`）は、進行中の PR を作り直させる | 後から入れた項目は前の項目の後にマージされる。前に並ぶ項目だけを確かめ、`jump` は保証しないことに書く（R1） | https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue （2026-12-02） |
| STD4 | GitHub GraphQL の `MergeQueue.entries`・`MergeQueueEntry.position`・`PullRequest.files` | キューの項目の順番と、PR の変更ファイルを返す | 前に並ぶ項目とその変更ファイルの読み取りに使う。実機で返る形を確かめた | `gh api graphql`（`devbasex/ai-plugins` の `mergeQueue(branch:"main")` と PR #5100 の `files`。2026-12-02） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | GitHub の merge queue（`enqueuePullRequest` の `expectedHeadOid`） | PR の HEAD が違えば、キューへの追加を GitHub が断る | これまでの承認した HEAD の固定をそのまま使い、設定のバージョンだけを NDF が照らす | `plugins/ndf/src/ndf/adapters/github_merge.py`（`ENQUEUE_MUTATION`。2026-12-02） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | ルールセットの `workflows` の規則（GitHub の機能） | — | — | — | 無し | 組織のルールセットでだけ足せる。ai-plugins では満たさない（422） | Issue #5099 の「実測」、STD1（2026-12-02） |
| LIB2 | GitHub GraphQL API（`github_queue.py` が既に使う） | — | — | — | 無し | キューの項目と変更ファイルを読める。満たす | STD4（2026-12-02） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| bors-ng・Mergify が承認を HEAD や設定にどう結び付けるか | `https://raw.githubusercontent.com/bors-ng/bors-ng/master/README.md` と `https://docs.mergify.com/merge-queue/` を取得し、sha・stale・条件の再評価の語を検索 | bors-ng の README に該当の記述は無かった。Mergify の文書は静的な HTML に本文が少なく、読み取れなかった。この設計は両方を根拠にしない |
| Enterprise の組織での `workflows` の規則の追加 | 試していない | ai-plugins の組織は `free` プランで、組織のルールセットを持てない |

調べた量: 候補 7 件・取得の試み 14 回。
