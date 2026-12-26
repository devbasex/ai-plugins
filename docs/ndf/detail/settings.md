---
covers:
  - "plugins/ndf/contracts/version.json"
  - "plugins/ndf/contracts/causes/**"
  - "plugins/ndf/contracts/data/**"
  - "plugins/ndf/contracts/domains/**"
  - "plugins/ndf/contracts/facts/**"
  - "plugins/ndf/contracts/limits/**"
  - "plugins/ndf/contracts/live-samples/**"
  - "plugins/ndf/contracts/replaceable/**"
  - "plugins/ndf/contracts/schemas/**"
  - "plugins/ndf/contracts/upgrades/**"
  - "plugins/ndf/src/ndf/contracts/**"
  - "plugins/ndf/src/ndf/checks/**"
  - "plugins/ndf/src/ndf/domains/places/**"
  - "plugins/ndf/src/ndf/domains/project/**"
  - "plugins/ndf/src/ndf/domains/samples/**"
  - "plugins/ndf/src/ndf/domains/settings/**"
  - "plugins/ndf/src/ndf/core/branch_strategy*.py"
  - "plugins/ndf/src/ndf/core/canonical_digest.py"
  - "plugins/ndf/src/ndf/core/json_pointer.py"
  - "plugins/ndf/src/ndf/core/store_relocate.py"
  - "plugins/ndf/src/ndf/core/mdtable.py"
  - "plugins/ndf/src/ndf/core/places.py"
  - "plugins/ndf/src/ndf/core/pull_setting.py"
  - "plugins/ndf/src/ndf/core/settings.py"
  - "plugins/ndf/src/ndf/core/upgrades.py"
  - "plugins/ndf/src/ndf/place_paths.py"
  - "plugins/ndf/src/ndf/safe_read.py"
  - "plugins/ndf/src/ndf/safe_write.py"
  - "plugins/ndf/src/ndf/values.py"
  - "plugins/ndf/skills/ndf-policies/**"
  - ".ndf/project.json"
  - ".ndf/pace.json"
  - ".ndf/instructions.json"
  - ".ndf/settings.json"
  - ".ndf/upgrades.json"
  - ".github/workflows/script-structure.yml"
  - "scripts/check-script-structure.py"
  - "scripts/ndf-vulture-keep.txt"
---

# 設定と規約 詳細設計書

リポジトリごとの設定（`.ndf/`）と、NDF の中の定義（`contracts/`）、それを読む部品と確かめる検査（`ndf check`）を書く。要求は [要求定義書の 9](../requirements.md#9-設定と規約中)、外との約束の一覧は [設計書](../design.md#外との約束) にある。

## 何をするか

- **リポジトリごとの違いを `.ndf/*.json` で受ける。** ブランチ戦略、検査とテスト、Issue の管理先、フェーズなど。NDF のコードにリポジトリ固有の名前を書かない
- **時間・回数・停止理由・終了コード・保存先などの値を `contracts/` に 1 か所で持つ。** コードは名前で引き、値を写さない
- **すべてのサブコマンドが同じ形の結果 JSON を返す。** 呼ぶ側は `status` と `cause.kind` で次の手を決める
- **規約の文書（`plugins/ndf/docs/contracts/`）を定義から作り、実物との食い違いを検査で落とす**

## モジュールの構成

| まとまり | 場所 | 責務 |
| --- | --- | --- |
| 上限の値 | `contracts/limits/` | 1 つの方針を 1 ファイルで持つ。秒・回数・間隔・量 |
| 停止理由 | `contracts/causes/` | 1 つの種類を 1 ファイルで持つ。既定の次の手と、終了コードの区分を指す |
| 事実の表 | `contracts/facts/`・`contracts/domains/` | 終了コードの区分、保存先、ランタイム、公開する面など、2 か所以上が読む表 |
| 文書の定義 | `contracts/data/` | 共通原則、消した項目の表、ブランチ戦略の既定、ツールの版など |
| 形 | `contracts/schemas/` | 結果 JSON、`.ndf/` の設定ごとのスキーマ、サブコマンドごとの引数と結果。2 つ以上のサブコマンドが同じ形で出す部分（[承認の材料の項目](approval.md#承認の材料の項目) など）は 1 ファイルに置き、それぞれの結果から参照する |
| 見本 | `contracts/live-samples/`・`contracts/replaceable/` | 相手の API の実際の応答の見本と、ライブラリで置き換えられる自作の形 |
| 版 | `contracts/version.json` | 保存されるデータが写す定義の版。表ごとには持たない |
| 読み手 | `src/ndf/contracts/` | 表を 1 プロセスに 1 回だけ読み、結果 JSON を組んで形を確かめて出す |
| 保存先 | `core/places.py`・`place_paths.py`・`domains/places/` | 保存先の表の名前からパスを求めて用意する |
| ブランチ戦略とフェーズ | `core/branch_strategy*.py` | `.ndf/project.json` の `branch_strategy` と `phase` を読む |
| 設定の値を解く | `core/settings.py` | 設定のキーの定義をスキーマから集め、スコープごとのファイルと環境変数から、キーごとに 1 つの値を決める |
| PR の設定 | `core/pull_setting.py` | `workflow.pull_request` を読み、NDF が作る PR の担当者を決める（[PR の担当者とラベル](#pr-の担当者とラベル)） |
| 新しいバージョンへの対応 | `core/upgrades.py`・`contracts/upgrades/`・`domains/settings/upgrades.py` | 対応の項目の定義を読み、リポジトリの設定と記録から残る項目を決める。`ndf settings upgrades` が手順を返し、済んだ対応を記録する（[新しいバージョンへの対応](#新しいバージョンへの対応)） |
| 設定を作る・直す | `domains/project/`・`domains/settings/` | `ndf project` がリポジトリを測って設定を書き、設定から GitHub の保護を作る。`ndf settings migrate` が旧いキーを書き換え、`ndf settings schema`・`list`・`get` がキーの定義と今効いている値を返し、`set`・`unset`・`receive` が 1 つのスコープのファイルへ値を書く。`move-sub-repository` がサブリポジトリの個人設定を主リポジトリへ移す |
| 検査 | `src/ndf/checks/` | `ndf check`。兆候、層の向き、値の重複、禁止語、規約の生成物 |
| 見本の照合 | `domains/samples/` | テストの見本が、相手の公開した記述と合うかを確かめる |
| 小さな部品 | `safe_read.py`・`safe_write.py`・`values.py`・`canonical_digest.py`・`json_pointer.py`・`store_relocate.py` | リンクをたどらない読み取り、書き終えてから名前を付ける書き込み、値の形、正規化した JSON のハッシュ、`<git の共通ディレクトリ>/<名前>/` に置いた記録の `.ndf/var/` への移し替え |
| 表の組み立て | `core/mdtable.py` | 製品が書く Markdown の表。tabulate を呼ぶのはここだけで、列の幅をそろえない |
| 方針の知識 | `skills/ndf-policies/` | ブランチの運用の原則。AI が判断に迷ったときに読む。利用者が明示して頼んだときの環境ブランチへの cherry-pick とデプロイの PR の手順（`references/`）も持つ |

## 主な処理の流れ

### 結果 JSON

```mermaid
flowchart LR
    S["サブコマンド"] -->|"cause('種類')"| C["contracts/causes"]
    C -->|"区分の id"| E["facts/exit-codes.json"]
    S --> R["result<br/>形を確かめる"]
    R -->|"端末"| T["人が読む表"]
    R -->|"それ以外"| J["1 行の JSON"]
    E --> X["終了コード"]
```

停止理由の種類は表だけが持ち、コードは文字列で引く。終了コードの値は終了コードの表だけが持ち、`0` は成功、`1`〜`6` は止まった区分、`10`〜`29` は人の承認か判断の待ち、`69` は依存の欠け、`75` は一時的な失敗・基盤待ち、`76` はバージョンを探し直して起動し直す合図（`ndf run`・`ndf supervisor` の `--detach` の繰り返しが読む。[会話と分離して動かす](run.md#会話と分離して動かす)）である。

### 設定を読む

1. 保存先の表（`contracts/domains/ndf-files.json`）が、設定ファイルの名前とスキーマを結ぶ
2. 読む部品はスキーマで確かめ、合わなければ既定値へ倒さずに止まる
3. 消した項目の表（`contracts/data/ndf-settings-renames.json`）にある項目が残れば、場所と `ndf settings migrate` を示して止まる。ブランチ戦略は `.ndf/project.json` の `branch_strategy` だけから読み、ほかのファイルに残ったキーは探さない
4. `ndf settings migrate` は、差分とハッシュを示す実行と、そのハッシュを渡して書く実行に分ける

ブランチ戦略の `branches` は、本番（`production`）・開発（`base`）に加えて、本番の前に確かめる検証ブランチの一覧（`verify`。ブランチと、あればデプロイの結果の読み方・ベースブランチをマージするか・マージする主体）を持てる。使い方は [自動開発](run.md#工程) にある。承認を取る PR（`approval.target`）・承認の取り方（`approval.via`）・承認を数える bot（`approval.bots`）・マージする主体（`merge.actor`）は、`ndf run`・`ndf supervisor` が従う（[GitHub の上の承認とマージに従う](approval.md#github-の上の承認とマージに従う)）。テストのコマンドは `.ndf/project.json` の `test` だけが持つ。

`.ndf/project.json` の `workflow.commit_tools` は、リポジトリの commit の hook（`core.hooksPath`）が使うコマンドの名前を挙げる。hook の中身はリポジトリごとに違い NDF からは読み取れないので、必要なコマンドはリポジトリ側が宣言する。使い方は [自動開発](run.md#異常系) にある。

`.ndf/project.json` の `workflow.regenerate` は、マージで作り直すファイルを、パスのパターン（`paths`）と生成のコマンド（`command`）の組で挙げる。どのファイルが生成物で何で作り直せるかはリポジトリごとに違うので、リポジトリ側が宣言する。無ければ、衝突はすべて AI が解く。コードと同じファイルに生成した値を書くと、ファイルごと作り直せないので、値は別のファイルに分ける。使い方は [自動開発](run.md#生成物の衝突) にある。

`.ndf/project.json` の `workflow.assembled_docs` は、まとめの文書（断片から組み立てる文書と用語集の文書）の置き方を選ぶ。`untracked`（既定）は追跡せず、`release` は追跡して版上げの PR だけが組み立てて入れる。利用者に GitHub の上で文書を読ませたいかはリポジトリごとに違うので、リポジトリ側が選ぶ。守りのキー（[守り](#守り)）にするのは、メインディレクトリで書き換えると、ふだんの PR の確かめを PR を通らずに外せるためである。各値の動きは [文書の断片](backlog.md#まとめの文書の置き方) にある。

`.ndf/project.json` の `workflow.split_docs` は、衝突しやすい文書を断片で管理する形へ `ndf supervisor` が自動で切り替えるかを選ぶ。書かなければ切り替え、`{"enabled": false}` ならリポジトリの全体で、`exclude` のパターンに当たる文書はその文書だけ、切り替えない。守りのキー（[守り](#守り)）で、ベースブランチの先頭から読むので、Pull Request で入れて初めて効く。選ぶ基準と動きは [衝突しやすい文書の切り替え](queue.md#衝突しやすい文書の切り替え) にある。

このリポジトリでは、マニュアル `docs/ndf/manual/plan-and-run.md` を `exclude` で外し、1 本のまま置く。切り替えの対象に選ばれるほど衝突したが、利用者がそのまま開いて読めることを優先するためである（[テスト手順書とマニュアル](run.md#テスト手順書とマニュアル)）。ほかのマニュアルは、対象に選ばれたときに足す。

`.ndf/project.json` の `workflow.health` は、`ndf supervisor` の健全さの見張りを変える。`items` は見るものの ID をキーにし、`enabled`（見るか）・`target`（目標）・`threshold`（しきい値）・`file`（リポジトリが数えた数字を読むファイルの場所）・`ratio`（数える境の割合）・`least`（数える境の値）を書く。知らない ID は、見張りの結果の文で知らせる。`max_open` は見張りの Issue を同時に開く件数の上限である。書かなければ既定の値で見張る。`target` だけを既定のしきい値より大きくすると、しきい値も同じ値になる。守りのキー（[守り](#守り)）で、ベースブランチの先頭から読むので、Pull Request で入れて初めて効く。見るものと動きは [健全さの見張り](queue.md#健全さの見張り) にある。

健全さの見張りの `items` には、`every_hours`（測る間隔の時間）も書ける。書かなければ 1 日 1 回測る。`token-use` は、`threshold` が割合（%）のしきい値、`ratio` が前の期間からの増え方のしきい値、`least` が増え方を比べる割合の下限である。

見るものごとの値の単位は、`read-per-issue` と `read-per-1000-lines` が千トークン、`idle-steps` と `unused-features` が件数である。`file` は `unused-features` だけが使い、メインディレクトリからの相対パスで書く。`idle-steps` の `ratio` は、動いた件数の割合の境（0〜1）である。使われない機能と、ほとんど動かない工程を見張る例:

```json
{"workflow": {"health": {"items": {"unused-features": {"file": "var/unused-features.json", "threshold": 3}, "idle-steps": {"enabled": true}}}}}
```

`least` は、ファイルを数える見るものの境の値で、この値以上のファイルを数える。`code-conflicts` は衝突した Issue の件数、`code-changes` は変えた PR の本数、`large-files` は MB、`stale-files` は変わっていない日数で書く。しきい値は、当たったファイルの数で書く。`repo-size` は境を持たず、値もしきい値も MB である。3 件以上の Issue で衝突したファイルが 1 つでもあれば起票し、0.5 MB から大きいファイルとみなす例:

```json
{"workflow": {"health": {"items": {"code-conflicts": {"least": 3}, "large-files": {"least": 0.5, "threshold": 0}}}}}
```

PR の CI の全体の時間は、`pr-ci-time` の `target` に分で書いたリポジトリだけで起票する。`threshold` だけを書いても起票しない。`test-growth` の `threshold` は、約 30 日前から増えた割合を % で書く。PR の CI を 7 分以内に保ち、テストの件数が 30% を超えて増えたら知らせる例:

```json
{"workflow": {"health": {"items": {"pr-ci-time": {"target": 7}, "test-growth": {"threshold": 30}}}}}
```

`.ndf/project.json` の `workflow.doc_patrol` は、`ndf supervisor` の文書の巡回を始める。`catalog` に目次のファイルの場所を書く。書かなければ巡回しない。目次がほかのリポジトリにあれば、`repository` に `owner/repo` を書く。`changed_lines` は巡回を始めるコードの変更の行数（既定 3,000。0 ならこの契機で始めない）、`on_release` は本番のリリースで始めるか（既定は真）、`min_days` は最短の間隔の日数（既定 3）である。ベースブランチの先頭から読むので、Pull Request で入れて初めて効く。目次の形は `contracts/schemas/doc-catalog.schema.json` が決める。動きは [文書の巡回](queue.md#文書の巡回) にある。

健全さの見張りの `infra-cost` は、測り方を書いたリポジトリだけで測る。`command` は読むだけのコマンドと引数、`expected` は見込みの値（測りの結果の `label` → 期間あたりの費用か使用量）、`threshold` は使われていない日数のしきい値、`ratio` は増え方のしきい値である。`expected` に書いた `label` は、前の期間でなく見込みからの増え方を見る。期限の無い保存（`expires` が偽）は、増え続けていること自体を見るので、見込みを書いても使わない。公開のリポジトリでは値が見えるので、額でなく使用量で書く。使われていない日数のしきい値を 30 日にし、テーブルの読み取りを見込みと比べる例:

```json
{"workflow": {"health": {"items": {"infra-cost": {"command": ["python3", "scripts/infra-usage.py"], "expected": {"テーブルの読み取り": 300}, "threshold": 30}}}}}
```

### PR の担当者とラベル

`.ndf/project.json` の `workflow.pull_request` には、NDF のコマンドが作る PR の担当者と、`ndf run` が Issue の実装・即時修正・版上げのために出す PR のラベルを書く。担当者やラベルの無い PR をチェックが落とすリポジトリで、PR が出た後に人が付け直さずに済むようにするためである。担当者を書かなければ本人（使っている GitHub の token の利用者）を付け、ラベルを書かなければ何も付けない。レビュアーは人が指名するので、このキーでは扱わない。

```json
{"workflow": {"pull_request": {
  "assignees": ["@me"],
  "labels": ["automated"],
  "labels_by_kind": {"fix": ["bug"], "feature": ["enhancement"], "docs": ["documentation"]},
  "verify_branches": false}}}
```

- `assignees` を書けば、担当者はそのとおりにする。`@me` は PR を出した人、つまり NDF が使う GitHub の token の利用者である。空の一覧を書けば、だれも付けない
- `labels` は変更の種類によらず付け、`labels_by_kind` は [PR の変更の種類](../../glossary.md)に合うものを足す。種類は実装の AI が選ぶ。AI が選ばない PR は、即時修正なら `fix`、版上げなら `other` とする
- 検証ブランチ宛ての PR には、`verify_branches` が `true` のときだけ、この設定を当てる。当てないときの担当者は本人で、ラベルは付かない。担当者やラベルを求めるのは、本番へ入る PR だけのリポジトリが多いためである
- ラベルを付けられなければ、理由を出して先へ進む。担当者の設定を読めなければ、理由を標準エラーへ出して本人を付ける。担当者を付けられないときと、既に開いている PR を使うときの扱いは、[作る Issue と PR の担当者](external-services.md#作る-issue-と-pr-の担当者)にある
- 設定は PR の宛て先のブランチから読むので、Pull Request で入れて初めて効く。検証ブランチ宛ての PR でも、作業ブランチの本来の宛て先の設定を使う

### 今効いている値を答える

`ndf settings list` と `get` は、キーごとに、効いている値・決めた[設定のスコープ](#スコープと優先順位)・使わなかった値と理由を返す。`schema` は、値の形・既定・置けるスコープを返す。フロントや人が、複数のファイルを開いて比べずに済むようにするためである。どれも読むだけで、何も書かない。

- **キーの一覧は別に持たず、設定のスキーマから集める。** 置けるスコープや重ね方は、スキーマのそのキーの注釈 `x-ndf` に書く（[キーの定義](#キーの定義)）
- **コマンドになるキーと守りのキーには、`x-ndf` の `class` を必ず書く。** 書かないキーは普通の区分になり、書き換えてよいキーとして `schema` に出る。区分の意味は [守り](#守り) にある
- **複数のスコープに置けるキーは、読み手がこの部品から値を引く。** `ndf relay`・`ndf supervisor`・`ndf run`・通知・作業場所のディスクの確かめが、ファイルを自分で開かずにここで解いた値を使う。読み手ごとに重ね方を持つと、`list` に出る値と動きに効く値がずれるためである。作業場所から読むときも、リポジトリと個人設定はメインディレクトリのものを使う。`ndf worktree` が `.ndf/worktree.json` に個人設定（`follow_branch`・`localenv`・`testenv`）を重ねる所も、この部品で解く。個人設定が読めないか形が違えば、ほかの設定のファイルと同じく既定へ倒さずに止まり、ファイルとキーを示す。黙って共有設定だけで動くと、手元の値が効いていないことに気づけないまま進むためである。リポジトリだけに置くキー（`.ndf/project.json` など）の読み手は、今もそれぞれがファイルを読む

### 値を書く

`ndf settings set`・`unset` は 1 つのキーを 1 つのスコープのファイルへ書き、`receive` はユーザーか所有PC の設定のコピーの全体を置き換える。どれも、書く前に全部を確かめ、1 つでも外れれば 1 バイトも書かない。フロント・ほかのツール・人が同じ決まりで書けるようにし、置けない所に置いた値が黙って使われない状態を作らないためである。断る条件と、同時に書いたときの扱いは [設定のスコープ](#読み書きの入出力) と [守り](#守り)、誰が変えたかを残す記録は [書いた記録](#書いた記録) にある。

`ndf supervisor --concurrency`・`--priority`・`--scope` と `ndf relay cap` が覚える値も、同じ確かめと記録を通して設定へ書く。値を覚える所を設定の 1 か所にし、`ndf settings get` で今効いている値と決めたスコープが分かるようにするためである。前の版が状態の保存先に覚えた値の扱いは [今の値を移す](#今の値を移す) にある。

### 新しいバージョンへの対応

NDF のバージョンが上がると、設定（`.ndf/`）に新しいキーや使い方が増える。リポジトリの AI が、何が良くなり何を設定すればよいかを自分で知り、済んだ対応を繰り返さないよう、NDF が[対応の項目](../../glossary.md)を持ち、リポジトリが済んだ項目の記録を持つ。

**例:** フェーズと、lock のファイルをマージで作り直すコマンドだけを決めていないリポジトリで、NDF を新しくしたとする。会話の始めに「新しいバージョンに合わせていない設定が 2 件ある」と出る。AI が `ndf settings upgrades` を打つと、`phase`（人の承認が必要）と `regenerate` の手順が返る。`regenerate` を手順のとおり設定して `--done regenerate` で記録し、フェーズは案を人に示して、決まってから書く。どちらも済むと、案内は出なくなる。

#### 対応の項目と記録

- **項目は NDF が 1 件 1 ファイルで持つ（`contracts/upgrades/items/<ID>.json`）。** 入ったバージョン（`since`）・良くなること（`gain`）・当てはまるリポジトリ（`files`）・済んだかを見るキー（`set_any`）か、記録でだけ済みになる印（`record_only`）・手順（`steps`）・人の承認が必要か（`approval`）・受け持つ設定のキー（`keys`）を書く。対応の Issue をほかの仕組みが作る項目には、その説明（`elsewhere`）も書き、残る数に入れない。ファイルの名前が ID で、記録が ID で指すので、配った後に変えない。1 ファイルにまとめると、設定を足す Pull Request がどれも同じ所へ書き足して衝突するため、分けて置く
- **記録はリポジトリの `.ndf/upgrades.json` に置く。** ID ごとに、済み（`done`）・行わない（`declined`。理由を必ず持つ）・当てはまらない（`not_applicable`）と、記録したときの NDF のバージョンを残す。形は `contracts/schemas/settings-upgrades.schema.json` にある。バージョンの番号を 1 つだけ持つと、途中で止まったときにどこまで済んだかが分からないので、項目ごとに持つ
- **記録は JSON にし、人が読む一覧はコマンドで出す。** Markdown（`versions.md`）の案は採らない。書き手がコマンドなので形を確かめられる JSON が合い、名前も、番号の一覧でなく対応の記録なので `upgrades` にする。同じ事実を 2 つのファイルに持たない
- **記録の無い項目は、今の設定から判定する。** 当てはまるファイルが無ければ「当てはまらない」、見るキーのどれかが書いてあれば「済み」とする。見るキーを持たない旧いキーの書き換えの項目は、旧いキーが残っていなければ「済み」とする。だから、既に設定してあるリポジトリには、記録が無くても案内は出ない。設定の外でする対応の項目（`record_only`。例: 開いている Issue へ担当者を付ける `queue-assignee`）は、済んだかを設定から決められないので、`--done` か `--decline` で記録するまで残る。記録があれば今の設定より記録を優先するので、「当てはまらない」と記録した後に当てはまるファイルが増えても案内しない
- **知らない ID の記録は残す。** 前のバージョンの NDF へ戻しても、新しいバージョンが書いた記録を失わず、また上げたときに続きから進む
- **PC・利用者ごとの設定を書くだけの対応は、項目にしない。** リポジトリに置けないキーの対応をリポジトリの記録に書くと、ほかの PC でも済んだことになるためである。項目が見るキーは、リポジトリに置けるものだけを検査が通す。PC ごとの記録は、必要な項目が出た時に足す。`queue-assignee` は個人設定のキー（`queue.assignee`）を受け持つが、主な対応は、どの PC からも同じに見える Issue の担当者を付けることなので、項目にする。担当者で絞らない設定は、計画を回す clone ごとに書く

#### 初めの組

この仕組みより前からある機能と設定は、バージョンごとに順にたどらず、今のバージョンに必要なものだけを「初めの組」（`initial` が真の項目）にまとめる。旧いキーの書き換え・テスト・ブランチ戦略と必須のチェック・フェーズ・MVV・影響の大きい所のパス・作業場所の依存・マージで作り直すファイル・確かめの環境・用語集・文書の断片への切り替えの 11 件である。残りのキーは、既定のままで動くか、リポジトリに置けないので、理由とともに `contracts/upgrades/none/` に挙げる。

#### `ndf settings upgrades` の動き

| 打ち方 | すること |
| --- | --- |
| 引数なし | 項目ごとの判定と、残る項目の手順・承認の要否を返す。まとめて書けるものがあれば、旧いキーの書き換えの差分とハッシュも返す。何も書かない |
| `--apply <ハッシュ>` | 示した内容と今の内容が同じときだけ、旧いキーを書き換え、済みと当てはまらない項目をまとめて記録する。書くものが無ければ、ファイルを変えない |
| `--done <ID>` | 済んだかを確かめてから記録する。まだなら断る。設定の外でする対応の項目（`record_only`）は、確かめずに記録する |
| `--decline <ID> --reason <理由>` | 行わないと、理由とともに記録する |

コマンドが書く設定は、旧いキーの書き換えだけである。差分とハッシュを示してから書くのは `ndf settings migrate` と同じで、同じ関数を使う。ほかの項目の値は、手順を読んだ AI か人が決めて書くので、利用者が既定から変えた値をコマンドが変えることは無い。承認・権限・秘密・費用に関わる項目は `approval` を真にし、AI は案と根拠を示して人が決めるのを待つ。

#### 案内を出す所

- **会話の始めの hook が 1 行だけ出す。** 残る項目の数と、打つコマンドだけを書く（guard `upgrades`。[hook](hooks.md)）。残りが無いとき、NDF の設定を持たないリポジトリ、会話の再開では何も出さない。手順まで出すと、毎回の会話の文脈が増える。hook は改名表を読む部品（jsonschema）を使えないので、旧いキーだけが残るときは出さない。旧いキーは、設定を読むコマンドが止まって知らせる
- **手順はコマンドが返し、Skill `development-workflow` が進め方を持つ。** 利用先の `AGENTS.md` は書き換えない。利用者のファイルで、NDF を使うのをやめても残るためである
- **`ndf supervisor` は、対応の Issue を 1 件だけ作って流す**（[新しいバージョンへの対応の Issue](queue.md#新しいバージョンへの対応の-issue)）

#### 項目の付け忘れを検査で落とす

`ndf check` の規則 `settings-upgrades` は、設定のキーごとに定義のダイジェスト（型・既定・置けるスコープなど。説明の文は除く）を求め、項目の `keys` か、「対応は不要」のマーカー（`contracts/upgrades/none/<名前>.json`。理由を持つ）のどれにも同じダイジェストが無ければ落とす。足したキーも変えたキーもダイジェストが新しくなるので、Git の履歴を見ずに分かる。落ちた文に、書くキーとダイジェストが出る。既定を別の表から引くキー（`default_from`）では、その表の値だけを変えてもダイジェストは変わらない。

採らなかった案は 2 つある。

- **キーの定義の注釈（`x-ndf`）に項目の ID を書く。** 足したときは落とせるが、定義を変えたときに前の ID が残り、付け忘れを見分けられない
- **マージ先との差分から、変えたキーを求める。** 手元と CI で比べる相手が違うと結果が変わり、履歴の浅い clone では動かない

### 環境と配る対象

ブランチ戦略は、開発・検証・本番の環境の一覧（`branch_strategy.deploy_environments`）を持てる。1 件は名前・役割（`development`・`verify`・`production`）・マージ先（`branch` か、`branches` の値を指す `channel` のどちらか 1 つ）・承認の要否（`approval`）・反映の後に確かめる URL である。

```json
"deploy_environments": [
  {"name": "production", "role": "production", "channel": "production", "url": "https://example.com"},
  {"name": "qa", "role": "verify", "branch": "qa/epsilon"}
],
"release": {"deliveries": [{"target": "web", "type": "web", "app": "shop", "environment": "production"}]}
```

- 配る対象の行（`release.deliveries`）は、種類（`type`。web・worker・daemon・batch・migration・iac）・属するアプリ（`app`）・配る環境（`environment`）・定義が別のリポジトリにあるときの参照（`repo`）を持てる。`ndf run` は、本番へ自動で届き、結果の読み方（`result`）を持つ行の結果を待つ（[本番へのデプロイの見届け](release.md#本番へのデプロイの見届け)）。1 つのアプリでも Web・ワーカー・定期バッチ・DB の移行は配り方と順序が違うので、対象ごとに行を分け、`app` で束ねる
- `ndf run` と `ndf supervisor` が本番の前に承認を待つかは、上の役割からは決めず、明示の設定（`Strategy.production_approval`）と、無ければフェーズで決める。役割は環境の種類を表すだけで、承認を求める意思を表さないためである。同じブランチに複数の環境が当たることがあるので、本番ブランチに当たる環境の `approval` をすべて見る。決め方は [本番へのマージの承認](approval.md#本番へのマージの承認) にある
- 環境の名前が重複しないこと、`deliveries[].environment` が定義した環境を指すことは、JSON Schema で書けないので `validate` が確かめる

### リポジトリを測る

`ndf project measure` は設定を書かず、候補と根拠だけを返す。名前や中身からの推測は外れうるので、採るかは解析の回答で決める。回答の仕方は [解析の手順](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/development-workflow/references/project-analysis.md) にある。

- **環境と配る対象（`release_candidates`）。** 環境はブランチ戦略（無ければリモートのブランチの構成）から推す。配る対象は `.github/workflows` のワークフローと、compose のサービスのうち自分のコードを動かすもの（Web・ワーカー・定期バッチなど）から推す。ワークフローだけでは、1 回のデプロイでまとめて配るワーカーや定期バッチが見えないためである。compose からは配り方が分からないので、その行は配り方（`trigger`）を持たない
- **テストを走らせる compose のファイル（`compose_files`）。** 開発用らしさをファイルごとに点数にし、最も高い 1 組を選ぶ。本番のビルド用のファイルを選ぶと、テストの使う DB がそこに無いためである。テストのコマンドが実際に使うファイルを、ファイル名やサービスの構成からの推測より重く見る。一緒に重ねて使うファイル（`compose.override.yml` など）は 1 組として扱う。同点か負の点数なら選ばずに空で返す。点数と理由は `compose` に出し、回答する側が選び方を確かめられるようにする
- **サービスの種類（`kind`）。** イメージを名前より先に見る。`queue` という名前の Valkey は、ワーカーでなくキャッシュだからである
- **マージの方式（`merge.method`）。** 本番ブランチの ruleset から推す。リリース方式が `trunk` で、ruleset が merge queue も最新の HEAD を含むことも求めていなければ、値を決めずに `direct`・`merge-queue`・`strict` を候補に返す。`direct` を意図して選んだのか、保護をまだ足していないのかを、ruleset だけでは見分けられないためである。各方式の違いは [マージ](ci.md#マージ) にある

### GitHub の保護を作る

`ndf project protect` は、ブランチ戦略の設定（`branch_strategy`）と必須のチェック（`ci.required_checks`。無ければ Pull Request で動く workflow のジョブの名前）から、NDF が前提にする GitHub の保護を組み、今の ruleset との差を計画にする。作る ruleset と中身の一覧、打つ時期は [解析の手順の「GitHub の保護を作る」](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/development-workflow/references/project-analysis.md#github-の保護を作る) にある。計画を組む部分（`protect`）は GitHub へつながず、読み書きは `protect_cli` が行う。

- **2 回に分けて変える。** `--digest` が無ければ差分とハッシュを示すだけにし、利用者が差分を承認した後に、そのハッシュを渡した実行が、差分が同じときだけ GitHub を変える。ハッシュは GitHub を変える手だけから作る。`ndf settings migrate` と同じ形である
- **今の ruleset は名前で見分け、足りない所と食い違う値だけを直す。** 値の比べ方は 3 つで、同じ値へ直す（マージの方式・最新の要求）、足りない要素を足す（必須のチェック・許すマージの方式）、下回れば直す（承認の数）である。人が足した規則・迂回・ruleset は消さず、merge queue の調整の値のように設定で決めない値は、既にあれば人の値を残す。二度目に打つと「設定との差が無い」と出て、何も変えない
- **必須のチェックは名前だけで足す。** 結果を付ける元のアプリは限らない。限る必要があるチェックは、`ci.required_checks` に入れても元を確かめられない
- **`docs` ブランチは保護しない。** 組み立てた文書は main から作り直す生成物で、変更が利用者へ届く経路（本番ブランチ）とリリースのタグだけを守れば足りる。`docs` を守ると、GitHub Actions の `GITHUB_TOKEN` は ruleset の迂回の対象に指定できないため、CI の push に書き込み権限のデプロイキーと Actions の secret が必要になり、そのキーは保護の無いすべてのブランチへ push できる。守る得より、強い鍵が 1 本増える害が大きい

### フェーズ

`.ndf/project.json` の `phase` は `initial`（初期開発）・`early`（立ち上げ）・`production`（運用中）のどれかで、`branch_strategy.project_phase`（読み込み済みの中身を受け取る）が読む。無いか知らない値なら未設定とし、`ndf run` と `ndf supervisor` は運用中と同じに扱う。本番へのマージの承認では、フェーズより明示の設定を先に見る（[本番へのマージの承認](approval.md#本番へのマージの承認)）。どちらも中身を宛て先のブランチから読んで渡す（[宛て先のブランチの設定](run.md#宛て先のブランチの設定)）。フェーズごとの態度は [開発指針](../../development-guideline.md) にある。人へ聞く操作を、検証用の環境の外に残る戻せない操作だけに絞る原則は、`contracts/data/ndf-common-principles.md` にある。

`ndf supervisor` が負債を測る契機と、全体の測りの間隔の既定もフェーズごとに変わる。値は `contracts/limits/queue.debt-patrol.json` の `phases` が持ち、`ndf settings` で書いた値を先に使う（[測る契機](run-refactoring.md#測る契機)）。

説明責任のある所（`accountability`）は、外の監査人・認証機関・顧客へ統制を示す責任のあるファイルの glob・統制の名前・オーナーの部門の組の一覧で、人が設定する。解析は書かない。どこに責任があるかはコードから推測できず、外れると統制の外で変更が流れるためである。運用中のフェーズでは、課題発見が起票した Issue の変える見込みの所がここに当たると、その部門が決めるまで流さない（[課題発見](queue-discover.md#候補の形と落とす理由)）。

### 検査

`ndf check` は `plugins/ndf/` と、`.ndf/` の設定のファイルを見る。規則のしきい値は `checks/rules.json` にある。0 件にできない規則（コピーで生まれた重複）だけはラチェットで基準と比べ、増えたら落とす。`docs/` は見ない。

`.ndf/` の設定は、スキーマに合うかを規則 `spec-decl` が見る。ブランチ戦略の `release_strategy` に選べない値を書くと、その項目の場所と選べる値を示して落とす。

コピーで生まれた重複は、同じ名前の関数（`copy-dup`）に加えて、名前を変えて残したコピーも本体で数える（`copy-dup-body`）。関数の名前・docstring・型注釈を除き、引数と局所の名前の違いを同じとみなして比べる。名前を変えるだけで `copy-dup` の指摘を通せないようにするためである。指摘の直し方（共通の関数にまとめてコピーを消し、名前を変えて通さない）は `checks/README.md` の 1 か所にあり、修正担当と worker はそれを読む。同じ名前の関数と同じ文字列の数え方は、`ndf run` の [負債の測定](run-refactoring.md#負債を測る) も使う。ラチェットの基準はこのリポジトリのものなので、測定では当てない。

量の上限（`.ndf/project.json` の `budget`）は、使っていない依存と、ライブラリで置き換えられる自作の箇所をどちらも 0 に保つ。置き換えの規則は `contracts/replaceable/` にあり、排他は filelock、表は tabulate、再試行は tenacity へ寄せる。置き換えられないファイルは、規則の `exempt` にパスと理由の組で書く。

禁止語の規則は、用語集の設定の禁止語と、用語集の項目が持つ廃止した語（単独でマッチする廃止した語を含む）を当てる。廃止した語の指摘には替える語を添える。同じ廃止した語を複数の項目が持つときは、その項目の語を全部挙げる。

ツールのバージョンの固定は 2 つの規則が落とす。`tool-pins` は、`npx`・`uvx`・`uv tool` でバージョンを書いてツールを一時実行する行を落とす。`toolchain` は、Python の指定が配る構成の設定（`contracts/data/toolchain.json`）の下限と合うかを見るほか、リポジトリの設定が挙げるワークフローの `setup-uv` の `version`（`latest` は通す）とランチャーの `UV_VERSION=`・`UV_INSTALLER_SHA256=` の行を落とす。NDF が使うツールは常に最新を使う（[開発指針](../../development-guideline.md) の指針 14）ので、固定を新しく足したときに気づけるようにするためである。固定の書き方を例として持つのが役目のファイル（規則の実装とそのテスト）は、規則のデータの `tool-pins.exempt` で外す。

このリポジトリでは、`ndf check` と、CI の軽い検査（用語集の文書と元データの一致、文書の断片の組み立て、プラグインの参照、文書の行数など）を、`.ndf/project.json` の `test.suites` に静的解析（`kind: lint`）として載せる。`ndf run` の検査と手元の確かめが、CI と同じ規則で push の前に変更を落とすためである（流し方は [自動開発](run.md#工程)）。CI のワークフローへ検査を足したときの載せ忘れは、`scripts/tests/test_light_checks_declared.py` が両方のコマンドを照らして落とす。PR の差分の範囲・宛て先・GitHub の読み取りが必要な検査は、push の前に流せないので CI だけに置く。`ndf check` のエントリポイントは自分の隣の `src` を起動するので、worktree で打てば導入済みの版でなくその worktree のコードを検査する（[導入と起動](install.md#決めたことと理由)）。

文書だけを見る静的解析には、対象（`paths`）と、CI のジョブの名前まで書いた `ci_jobs`（`<ワークフロー>#<ジョブ>`）を書く。`ndf run` が、文書を書いた後に流す検査を選び、CI の失敗を文書の直しへ渡すかを決めるためである。どちらかが無いか、ジョブの名前を省くと、CI で落ちたときにコードの直しへ渡る（[レビューの後に文書を書く](run.md#レビューの後に文書を書く)）。

このリポジトリは初期開発のフェーズだが、`.ndf/project.json` の本番の環境（`deploy_environments`）に `approval: true` を書き、版上げの PR のマージの前だけ人の承認を求める。フェーズを変えずに環境へ書くのは、フェーズを変えると工程の重さ（モード）まで変わるためである。承認を取る PR は `approval.target` で版上げの PR に決めているので、Issue の PR のマージは止まらない（[本番へのマージの承認](approval.md#本番へのマージの承認)）。

このリポジトリは NDF の工程の定義を持つので、`.ndf/project.json` の `workflow.health.items` で `idle-steps` を有効にし、しきい値（`threshold`）を既定の 0 でなく 1 にする。実装の後の分割の見直し（`split_built`）は、変更が見積もりより大きく膨らんだときだけ動くのが正しく、割合が境（`ratio`）を超えることはまず無い。しきい値が 0 だと、直す所が無いのにこの工程だけで起票が続く。ほとんど動かない工程が 2 つ以上になれば起票する。数えるのは工程の名前でなく個数なので、`split_built` が境を超えて動いている間は、別の工程が 1 つ動かなくなっても起票しない。工程ごとの割合は、起票しないときも測った値の内訳に残る（[健全さの見張り](queue.md#健全さの見張り)）。

### 設定のスコープ

ユーザー・所有PC・リポジトリごとに NDF の設定を変えられるようにし、今効いている値と決めた所を 1 つのコマンドで答える。同じキーを複数の所に書けるので、どれが効くか（優先順位と重ね方）と、どこに置けるかをキーごとに決めておく。書いていなければ、どのキーも `.ndf/` だけを読んでいたときと同じに動く。

#### スコープの具体例

文脈の運用上限（`relay.context_limit`）の既定は 450,000 token である。ある人が、次の 3 か所に値を書いたとする。

| スコープ | 書いた値 |
| --- | --- |
| ユーザー（nd-factory のフロントで決めた） | 300000 |
| 所有PC（メモリの小さいノート PC） | 250000 |
| リポジトリ（長い会話が必要なリポジトリ） | 400000 |

そのリポジトリでも、そのノート PC とそこで動くコンテナでは 250000、ほかの PC では 300000 が効く。このキーは、書いた値のうち小さい方を使うためである（[重ね方](#重ね方)）。リポジトリの 400000 は、ほかのスコープに値が無い PC でだけ効く。どこで決まったかは次のように読める。

```console
$ ndf settings get relay.context_limit
{"tool": "settings", "status": "ok", "items": [{
  "key": "relay.context_limit", "value": 250000, "scope": "pc",
  "path": "~/.config/ndf/settings/pc.json", "applies": "now",
  "unused": [
    {"scope": "repo", "value": 400000, "reason": "larger"},
    {"scope": "user", "value": 300000, "reason": "larger"},
    {"scope": "default", "value": 450000, "reason": "overridden"}]}]}
```

一方、同時に流す数（`queue.concurrency`）は、リポジトリに書いても効かない。動かせる数はマシンで決まるので、所有PC にしか置けないと決めてあるためである。`ndf settings set queue.concurrency 8 --scope repo` は、ファイルを変えずに断る。

#### スコープと優先順位

下の行ほど優先する。ただし、小さい方・大きい方を使うキーは、優先の順ではなく値を比べて決め、所有PC を優先するキーは、所有PC の値がリポジトリの値に勝つ（[重ね方](#重ね方)）。

| 順 | 名前 | 引数の値 | 効く範囲 | 置き場 | 書く人 |
| --- | --- | --- | --- | --- | --- |
| 1 | 既定 | `default` | 全部 | NDF の `contracts/` | NDF の開発 |
| 2 | ユーザー | `user` | その人のすべての PC とコンテナ | `<設定の置き場>/user.json`（コピーだけ） | 外の管理の場（nd-factory など） |
| 3 | 所有PC | `pc` | その PC と、そこで動くコンテナ | PC の `<設定の置き場>/pc.json`。コンテナの中の同じ場所にはコピー | その PC の利用者、または PC で動く nd-factory |
| 4 | リポジトリ | `repo` | そのリポジトリの作業の全部 | `.ndf/*.json`（git で追跡する） | 開発する人（Pull Request で入れる） |
| 5 | 個人設定 | `local` | そのリポジトリの、その clone（worktree を含む） | メインディレクトリの `.ndf/*.local.json`（git で追跡しない） | その clone の利用者 |
| 6 | 起動ごと | `launch` | その起動だけ | 環境変数と引数 | 起動する人 |

`<設定の置き場>` は `${XDG_CONFIG_HOME:-~/.config}/ndf/settings/` である。

- **コンテナごとのスコープは置かない。** コンテナはセッションに紐づいて短命で、作り直すと値が黙って消え、計画の上限などが既定に戻るためである。コンテナの中では `pc` と `user` の書き込みを断る（例外は [コンテナのスコープの廃止](#コンテナのスコープの廃止) の NDF のコマンドが覚える値）
- **外の管理の場が無ければ、2 が無いだけで、ほかは同じように働く**

コンテナの中かは、`/.dockerenv` か `/run/.containerenv` があるかで決める。どちらも作らない実行環境のために、起動する側が環境変数 `NDF_IN_CONTAINER=1` を渡せるようにする。

#### スコープごとの置き場

どのスコープのファイルも、キーを入れ子にした同じ形で書く。キー `relay.context_limit` は、PC では次のように置く。

```json
{"version": 1, "relay": {"context_limit": 250000}, "worktree": {"disk": {"free_floor_gib": 10}}}
```

- **リポジトリと個人設定では、キーの最初の語がファイルを決める。** 最初の語と同じ名前の `.ndf/<名前>.json` が今あれば、そのファイルである。`worktree.disk.free_floor_gib` は `.ndf/worktree.json` の `disk.free_floor_gib` になる。無い語（`relay`・`run`・`queue`・`notify`・`features` など）は、新しい `.ndf/settings.json` に置く
- **個人設定は、どのファイルにも `.local.json` を付けた組で広げる。** `.ndf/worktree.local.json` はそのまま読むので、移す作業が無い。`.ndf/settings.local.json` は、初めて書くときに `.ndf/.gitignore` へ足す

#### ユーザーと所有PC のコピー

正本はコンテナの外にあり、コンテナはコピーを読む。bind mount は使わない。

```mermaid
flowchart LR
    F["外の管理の場<br/>ユーザーの設定の正本"] -->|ndf settings receive| C["コンテナのコピー<br/>user.json・pc.json"]
    F -->|ndf settings receive| P["PC のコピー<br/>user.json"]
    H["PC の pc.json<br/>所有PC の設定の正本"] -->|ndf settings receive| C
    C --> R["解く部品<br/>1 つの値にする"]
```

- **渡す側は、コンテナを作った直後と、正本が変わったときに `ndf settings receive` を打つ。** ファイルの全体を標準入力で渡し、NDF が形を確かめてから置き換える。途中まで書いたファイルを読ませず、置き場のパスを渡す側に知らせなくてよい
- nd-factory を使わない人は、PC で次の 1 行を打てば同じことができる

```bash
docker exec -i <コンテナ> ndf settings receive --scope pc < ~/.config/ndf/settings/pc.json
```

- **コンテナから正本へ戻す道を作らない。** コンテナの中でコピーを直に書き換えても、効くのはそのコンテナだけで、次の `receive` で戻る。コンテナの中の AI は利用者と同じ権限で動くので、コピーの書き換えそのものは防げない。防ぐのは、ほかのコンテナと PC へ広がることである
- コピーは、渡した所・正本の版・受け取った時刻を `copied` に持つ。`ndf settings list` がこれを返すので、渡す側は古いコピーを見つけられる
- PC の側に NDF が無いとき（NDF をコンテナの中だけに入れている devbase など）は、`pc.json` を手で書く。形の確かめは、コンテナの `receive` が受け持つ

#### コンテナのスコープの廃止

コンテナのスコープ（`container`）は廃止し、コンテナごとに設定を持たない。このスコープへの書き込みと、前の版がコンテナの `<設定の置き場>/container.json` に残した値は、次のように扱う。

- **`ndf settings set|unset --scope container` は、書かずに断り、移す先を案内する。** マシンで決める値は所有PC（コンテナの外は `--scope pc`、中は PC の `pc.json` に書いて `ndf settings receive --scope pc` で渡す）、リポジトリで決める値は `--scope repo`、その clone だけの値は `--scope local` に書く
- **`ndf supervisor --concurrency` と `ndf relay cap` は、所有PC に書く。** コンテナの中では所有PC のコピーに書き、そのコンテナですぐ効く。次の `receive` で PC の正本の値に戻るので、残したい値は PC の `pc.json` に書く
- **前の版がコンテナのスコープに書いた値のうち、NDF のコマンドが覚えた `queue.concurrency`・`relay.max_named` は、`ndf supervisor` と `ndf relay` が初めて読むときに所有PC へ移し、`container.json` から消す。** 所有PC に値があれば所有PC の値を残す。NDF が自分で書いた値なので、利用者に確かめない（MVV の Value 1）
- **ほかの値は移さず、使わない。** `ndf settings list` が `reason: scope_retired` としてキーの名前と移す先の案内を返す。利用者が書いた値で、所有PC へ移すと PC の正本と食い違うためである

#### キーの定義

1 つのキーの決まりは、設定のスキーマ（`contracts/schemas/ndf-settings/*.schema.json`）の、そのキーの所に置く。型・範囲・既定・日本語の説明はスキーマの標準の項目で持ち、スコープ・重ね方など NDF だけの決まりを注釈 `x-ndf` に書く。

```json
"context_limit": {
  "type": "integer", "minimum": 1,
  "description": "文脈の運用上限。これ以上になると引継ぎへ切り替える",
  "x-ndf": {
    "scopes": ["user", "pc", "repo", "local", "launch"],
    "merge": "min", "applies": "now", "class": "normal",
    "unit": "token", "since": "12.4.0",
    "env": "NDF_CONTEXT_LIMIT", "default_from": "limits/context.limit#count",
    "description_en": "Context size at which the session is handed over"
  }
}
```

| 項目 | 意味 | 書かないとき |
| --- | --- | --- |
| `scopes` | 置けるスコープ。ここに無いスコープの値は使わず、理由を返す | リポジトリだけ |
| `merge` | 重ね方（下の表） | `override` |
| `applies` | 効く時点。`now` は次に読むとき、`step` は次の工程から、`launch` は次の起動から | `step` |
| `class` | 区分。`normal`・`guard`（守り）・`command`（コマンド） | `normal` |
| `writer` | そのキーを書く専用のコマンド（`branch_strategy` の `ndf project branch-strategy` など） | 無し |
| `pending` | 値を使う側が、まだこの設定を読まないキー（移していないか、まだ作っていない）。`schema`・`list`・`get` がそのまま返し、`schema` の `settable` は偽になる。読み手を移すか足す Pull Request で消す | 偽 |
| `on_since`・`issue` | フィーチャートグルだけが持つ、既定を On にした版と、入れた Issue の番号。外す時機を数えるのに使う（[フラグの定義](feature-toggles.md#フラグの定義)） | 無し |

**`x-ndf` を書かないキーは、リポジトリだけに置ける上書きのキーになる。** スコープを広げるには書き足しが必要なので、書き忘れて広がることが無い。

既定の値は `contracts/limits/` と工程の定義に残し、スキーマからは場所を指す。固定のままの値と同じ置き場で、値を 1 か所に保つ。マシンの大きさで決まる既定だけは、値でなく求め方をコードに置く（[設定にするキー](#設定にするキー)）。

#### 重ね方

| 値 | 働き | 使う所 |
| --- | --- | --- |
| `override` | 優先するスコープの値を使う。配列も丸ごと置き換える | ほとんどのキー |
| `deep` | オブジェクトを下のキーごとに重ねる。下のキーの値は置き換える | `worktree.localenv`・`testenv`（今の個人設定と同じ）・`verify.environments` |
| `pc_first` | 所有PC に値があればそれを使い、無ければリポジトリの値を使う。大きくも小さくもできる | テストのスロットの設定（`resources.test_slots.*`） |
| `min`・`max` | 書かれた値のうち、小さい方・大きい方を使う。優先するスコープでも緩められない | 回数の上限と文脈の上限は `min`、ディスクの空きの下限と工程の時間の上限は `max`。フィーチャートグル（`features.<名前>`）は `min` で、1 つでも Off があれば Off になる。選べる値（`enum`）を持つキーは、並びの前ほど小さいとして比べる（`beginner.stage`） |

`min` と `max` は、人が書いた値だけを比べる。既定の値は比べず、どこにも書いていないときだけ使う。比べると、既定より緩い値を誰も選べなくなるためである。

#### 設定にするキー

キーごとの既定・置けるスコープ・重ね方・効く時点・説明の表は、[設定のコントラクトのページ](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/docs/contracts/ndf-settings.md) の `.ndf/settings.json`・`.ndf/worktree.json`・`.ndf/resources.json` のセクションにある（「スコープを持つキー」）。表は `ndf check --write-spec` が設定のスキーマの注釈 `x-ndf` から作り、スキーマと食い違えば `ndf check` が落とす。**キーを足す・変えるときはスキーマだけを直し、この設計書へキーの行を書かない。** 手で写した表は、スキーマの値を変えて直し忘れても検査が落とさず、同じ事実が 2 か所に分かれるためである（MVV の Value 11・Value 14）。ここには、表に出ない決めたことと理由だけを書く。

- `worktree.disk.free_floor_gib` の既定はディスクの大きさから計算するので、どこにも書いていなければ、`schema`・`list`・`get` は値を `null` で返す
- `resources.test_slots.max_runs`・`memory_floor_mib` の既定は、マシンの CPU とメモリから計算する。`schema`・`list`・`get` は、コマンドを打ったマシンで計算した値を返す。測るライブラリ（psutil）は hook も読む部品（`core/settings.py`）から読めないので、計算は `testing/capacity.py` が持ち、読み込まれたときにこの部品へ登録する
- 通知の宛て先とメンションは、読み手へ環境変数（`SLACK_CHANNEL_ID`・`SLACK_USER_MENTION`）の名前で渡す。環境変数と `.env` にあればその値、無ければほかのスコープの値を使う。hook は設定のファイルが読めなくても止めず、環境変数の値だけで知らせる
- `run.steps.<工程>` の工程の名前は、工程の定義にある AI と検査の工程（`build`・`review`・`fix` など）だけを受ける。知らない名前は断る
- 判断開始の値（`context_decide_from`）が運用上限を上回れば、運用上限まで下げる。それぞれを重ね方で 1 つの値にした後に比べる
- **所有PC の `queue.concurrency` は、PC 全体の合計ではない。** `ndf supervisor` は環境ごとに自分の流す数を数え、ほかのコンテナの数を知らない。コンテナが 2 つあれば、それぞれがこの数まで流す
- **モデルの名前は、先頭が英数字で、英数字と `.`・`_`・`:`・`/`・`[`・`]`・`-` だけを受ける。** 子の `claude` の引数になるので、`-` で始まる値が別の引数として読まれないようにする
- Slack の宛て先は、公開リポジトリに置くと社内の事情が残るので、リポジトリには置けない。token は環境変数のままである。`.env` に書く今の形は、起動ごとの値として読む
- 工程ごとにモデルを替えたときの費用と手戻りの差は、測っていない。既定は替えず、替える人が測る
- 新しい機能の On/Off は、区分 `features` の真偽のキー（フィーチャートグル）に置く。フラグの決まり・読み方・外す時機は [フィーチャートグル](feature-toggles.md) にある

#### 値を解く

すべての読み手が 1 つの部品（`core/settings.py`）から値を引く。部品は、キー・作業場所・環境変数を受け取り、値・決めたスコープ・使わなかった値を返す。

1. キーの定義を読む。知らないキーなら誤りにする
2. 置けるスコープのファイルを、優先の順に読む
3. 置けないスコープに書いてある値は、使わずに理由を残す
4. 型と範囲を確かめる
5. 重ね方で 1 つの値にする。無ければ既定を使う

- **標準ライブラリだけで書く。** 文脈の上限は hook も読む。hook は `jsonschema` を読まずに短い時間で終わる決まりなので（[操作の見張り](hooks.md)）、型・範囲・選べる値だけをこの部品で確かめる。書くときは、スキーマの全体で確かめる
- **リポジトリの設定をどこから読むかは、今の決まりのままにする。** `main_keys` のキーはメインディレクトリ、ほかは作業場所、`ndf run` は宛て先のブランチから読む（[宛て先のブランチの設定](run.md#宛て先のブランチの設定)）。Pull Request の中身で承認の決まりを動かせないようにするためである
- **起動ごとの値の環境変数が空文字なら、書いていないとして扱う。** リレーハブは名前つきのラッパーを起動するとき、頼んだ側に無い起動ごとの値を空文字で渡し、tmux のサーバーに残る別の起動の値を上書きする（[理由](relay.md#中継)）。空文字を値として読むと、この上書きが効かない

置き場のファイルや値に誤りがあったときの扱いは [異常系の扱い](#異常系の扱い) にある。

#### 読み書きの入出力

フロント・ほかのツール・人が、同じコマンドを使う。出力は、今の結果 JSON（`tool`・`status`・`items`・`metrics`）に載せる。終了コードも今の区分を使う。

| コマンド | 働き |
| --- | --- |
| `ndf settings schema` | キーの定義の一覧を返す。この NDF が知る全部のキーで、書けるかどうか（`settable`）を付ける |
| `ndf settings list [--scope <スコープ>]` | 効いている値・決めたスコープ・使わなかった値を返す。`--scope` を付けると、そのファイルに書いてある値だけを返す |
| `ndf settings get <キー>` | 1 つのキーについて `list` と同じものを返す |
| `ndf settings set <キー> <値> --scope <スコープ> [--if-revision <版>]` | 確かめてから書き、前の値と次に効く値を返す |
| `ndf settings unset <キー> --scope <スコープ> [--if-revision <版>]` | そのスコープの値を消し、次に効く値を返す |
| `ndf settings receive --scope user\|pc` | コピーの全体を標準入力から受け取って置き換える。所有PC のコピーはコンテナの中だけで受け取る（コンテナの外では `pc.json` そのものが所有PC の設定で、`set --scope pc` で書く） |
| `ndf settings move-sub-repository --main <主リポジトリ>` | サブリポジトリの clone に残った、前のバージョンの個人設定 `queue.sub_repository` を、主リポジトリの共有の設定 `queue.sub_patrols` へ移す（[サブリポジトリの設定を主リポジトリへ移す](#サブリポジトリの設定を主リポジトリへ移す)） |
| `ndf settings migrate` | 人が書いた `.ndf/` の旧いキーを、差分を示してから書き換える |

`schema` のほかは `--root <リポジトリ>` を受け、省けば今の場所のリポジトリを使う。リポジトリの外では、リポジトリと個人設定の無い結果を返す（`move-sub-repository` は断る）。`<値>` は、文字列のキーならそのまま、ほかは JSON として読む。

#### 版の違いを扱う

- **`metrics` に、入出力の形の版（`format`）と NDF の版を入れる。値を返すコマンドは、スコープごとのファイルの版（`revisions`）も入れる。** 項目を足すだけなら `format` を上げず、消すか意味を変えるときに上げる。`ndf run --status` と同じ決まりである
- **フロントは、そのマシンの `schema` が返したキーだけを編集させる。** フロントがキーの一覧を自分で持つと、NDF の版ごとに食い違う
- **`set` は知らないキーを断り、`receive` は受け取って `unknown_key` に並べる。** `set` は書き間違いを見つけ、`receive` は新しい版のために書いた設定を古い版のコンテナへ渡せるようにする。フィーチャートグルは、この版に 1 つも無くても、区分の名前でなくフラグの名前ごとに並べる。渡した側が、どのフラグが効かないかを読み取れるようにするためである。知っているキーの形が違うときは、`receive` も全体を断り、前のコピーを残す
- この仕組みの無い古い NDF は、`ndf settings schema` を引数の誤りとして終了コード 2 で断る。フロントはこれを見て「この版では編集できない」と出せる

#### 同時に書く

- **書くときは、ファイルごとの排他の中で読み直し、渡したキーだけを替えて、一時ファイルから置き換える。** 違うキーを同時に書いても、互いを消さない
- **`--if-revision` には、`list` が返したファイルの版（中身の SHA-256）を渡す。** 読んだ後にファイルが変わっていれば `refused` で断り、今の版を返す。フロントは必ず渡す。渡さなければ後の値が残るが、出力の `previous` に前の値が出るので、消えたことに気づける
- 排他は、ほかの設定の書き込みと同じ filelock を使う。リポジトリのファイルを手で直したエディタとの競合は、`--if-revision` だけが見つける

#### 書いた記録

`set`・`unset`・`receive` がファイルを書いたら、状態の保存先の `settings-changes.jsonl` へ 1 行を足す。持つのは、時刻・書いた人（`--by`。省けば OS の利用者の名前）・コマンド・スコープ・ファイル・NDF の版と、`set`・`unset` ならキーと前後の値、`receive` ならコピーの前後のハッシュである。同じ値を書く・無い値を消すなど、ファイルが変わらなかったときは足さない。ユーザー・所有PC のファイルは git の履歴に残らないので、誰が変えたかをここで追う。リポジトリの値は git の履歴にも残る。コンテナの中の記録はコンテナと一緒に消えるので、外の管理の場は自分の側にも残す。

`ndf supervisor` と `ndf relay cap` が設定へ書いたときと、前のバージョンの値を移したときも、同じ 1 行を足す。`move-sub-repository` は、主リポジトリへの書き込みと個人設定の削除を 1 行ずつ足す。前のバージョンの値を移したときの書いた人は、利用者でなく NDF が移したことを示す固定の名前にする。利用者が書いていない値がどこから来たかを追えるようにするためである。

#### 守り

離れた所から設定を書けるようになると、設定の中の 1 行が、その PC で動くコマンドになりうる。守るのは次の 5 つである。

- **広げていないキーは、リポジトリにしか置けない。** ユーザー・所有PC に置けるのは、注釈 `x-ndf` の `scopes` にユーザーか所有PC を書いたキー（[設定にするキー](#設定にするキー) の表）だけである。どれも数・真偽・選べる値・形を絞った名前で、コマンドとパスを含まない。`receive` は、守りかコマンドのキーを 1 つでも含む中身を全体で断る
- **コマンドのキーは、`set`・`unset` がどのスコープでも断る。** `test.suites[].command`・`release.json` の `steps`・`worktree.json` の `deps` などが当たる。案内には、直すファイルの場所を出す。人がファイルを直し、Pull Request の差分で見てから入れる。引数やほかのファイルを通して実行の中身が変わる `deps.uv_sync_args`・`compose_files` も、同じ区分にする
- **個人設定のコマンドは、重ねられるもの（`localenv` と、`expose`・`shared_store` を除く `testenv`）だけを読む。** その clone で人がファイルを直したときだけ効く。`ndf settings` からは書けない
- **守りのキーは、メインディレクトリでは `set` を断る。** `phase`・`runtimes.allowed`・`release.queue.authors` などが当たる。NDF はこれらをメインディレクトリから読むので、そこへ書くと Pull Request を通らずに効く。worktree では書け、マージされてから効く。承認・漏れの検査・許可の一覧を緩める道は、リポジトリの Pull Request の 1 つだけになる。`writer` のあるキーは `set` で書かず、そのコマンドを案内する
- **秘密の値は対象にしない。** token と API キーのキーは作らない。文字列の値が、NDF が出力から伏せる秘密の形に当たれば、`set` と `receive` は値を出力に出さずに断る

`NDF_HOOK_OFF`（見張りを止める）は、起動ごとの環境変数のままにし、残る設定にしない。

#### 今の値を移す

- **`.ndf/` は移さない。** そのファイル・キー・読む場所が、そのままリポジトリと個人設定のスコープになる
- **状態の保存先に前の版が覚えた 4 つの値は、`ndf supervisor` と `ndf relay` が初めて読むときに自動で移す。** `queue/concurrency.json`・`relay/hub/cap.json` は所有PC（コンテナの中では所有PC のコピー）へ、`queue/priority.json`・`scope.json` はそれぞれの clone の個人設定へ移し、元のファイルを消す。NDF が自分で書いたファイルなので、利用者に確かめず、止めない（MVV の Value 1）。`ndf settings migrate` が差分を示すのは、人が書いた `.ndf/` だけである
- 移す先に既に値があれば、移す先の値を残す。元と先の両方を読み続ける形にはしない。どちらが効くかを説明する所が増えるためである

#### サブリポジトリの設定を主リポジトリへ移す

`ndf settings move-sub-repository` は、`queue.sub_repository` が `true` の clone で実行し、同じ扱いを主リポジトリの `.ndf/settings.json` に書いて、個人設定の値を消す。個人設定は PC や clone を替えると引き継がれないが、共有の設定なら Git で全員に届くためである。`queue.sub_repository` は今の設定の定義に無く、このコマンドだけがファイルから直接読む。残っていてもほかの設定の読み書きは止まらず、`true` でもサブリポジトリとして扱わない。書く値と巡回の関係は[サブリポジトリごとの巡回の設定](queue.md#サブリポジトリごとの巡回の設定)にある。

**例:** `example/tool` の clone で `ndf settings move-sub-repository --main ../main` を実行すると、主リポジトリの `queue.sub_patrols` に `"example/tool": {"stocktake": {}, "docs": {}}` が加わり、clone の `.ndf/settings.local.json` から `queue.sub_repository` が消える。ほかのサブリポジトリの値と、ほかの個人設定は変わらない。

- **主リポジトリに同じサブリポジトリの設定が既にあれば、その値を残し、個人設定だけを消す。** 名前の大文字と小文字は区別しない。主リポジトリで決めた種類と頻度を、個人設定で上書きしないためである。同じサブリポジトリの clone が複数あるときも、clone ごとに実行すればよい
- **主リポジトリへ書いてから、個人設定を消す。** 主リポジトリへ書けなければ、個人設定も変えない。書いた後に個人設定を消せなければ、理由を返して止まる。もう一度実行すると、残った個人設定だけを消す。逆の順にすると、途中で止まったときに、どちらにも設定が無い状態になる
- **`--main` に worktree を渡しても、主リポジトリのメインディレクトリのファイルへ書く。** `ndf supervisor` が読むのがそのファイルだからである。コミットはしないので、全員に届けるには人がコミットする
- **主リポジトリに `queue.sub_patrols` がまだ無いときは、同じ計画のほかのリポジトリの扱いも変わる。** このコマンドがキーを新しく作ると、名前を書いていないリポジトリも、[サブリポジトリ](queue.md#サブリポジトリごとの巡回の設定)として扱われるためである。独立したリポジトリでも、課題発見・負債の測定・健全さの見張りが止まり、必要な理由の行の無い Issue は流れなくなる。独立したリポジトリがあれば、移す前に、そのリポジトリの `.ndf/settings.json` で `queue.sub_patrols` を `{}` にして外す。外してから移すまでの間は、キーの無い主リポジトリの方がサブリポジトリとして扱われるので、続けて行う
- **このコマンドは、[新しいバージョンへの対応](#新しいバージョンへの対応)の項目 `sub-patrols` で案内する。** 済んだかは記録（`record_only`）で決める。移す元は clone ごとの個人設定なので、リポジトリの共有のファイルからは、すべての clone で移し終えたかを判定できないためである
- **書く先の主リポジトリのファイルに今の定義に無いキーがあれば、書かずに `stopped` で止まる。** 定義から外れたフィーチャートグル `features.sub_patrols` も当たる。手で消してから、もう一度実行する

#### PC の都合で決めた値を効かせる

リポジトリの設定は、ユーザー・所有PC の設定より優先する。すべてのキーを上書きにすると、メモリの小さい PC で下げた `relay.context_limit` がリポジトリの大きい値に負けるなど、PC の都合で決めた値が効かない。そこで、値を決める理由でキーを分け、重ね方と置けるスコープをキーごとに決める。

##### 値を決める理由でキーを分ける

値を決める理由を、次の 3 つに分ける。1 つのキーは 1 つだけに当てる。

| 理由 | 正しい値を知っている人 | 当たるキー |
| --- | --- | --- |
| マシンの能力（速さ・容量・動かせる数） | その PC とコンテナを使う人 | `relay.context_limit`・`relay.context_decide_from`・`relay.max_named`・`queue.concurrency`・`queue.merge_full`・`queue.judge_interval_seconds`・`run.steps.<工程>.seconds`・`worktree.disk.free_floor_gib`・`resources.test_slots.*` |
| 個人の好み（流す順・知らせ先・モデル・費用の掛け方） | その人 | `queue.priority`・`queue.scope`・`queue.assignee`・`queue.max_operations`・`notify.slack_channel`・`notify.slack_mention`・`run.steps.<工程>.model`・`run.steps.<工程>.effort` |
| チームの決まり（手戻りに掛ける回数・キューの前の方に混ぜるテーマの割合・サブリポジトリごとの巡回） | リポジトリで開発する人 | `run.repairs`・`run.conflicts`・`queue.theme_mix_*`・`queue.sub_patrols` |

- `relay.context_limit` と `relay.context_decide_from` をマシンの能力に入れるのは、上限を下げる理由が PC のメモリと、そこで同時に動く会話の数だからである。長い会話が必要なリポジトリは上げたいが、上げてよいかはマシンが決める
- `run.steps.<工程>.seconds` は、工程の時間の上限である。遅いマシンでは長く必要なので、マシンの能力に入れる。リポジトリのテストが重くて長く必要なこともある
- `verify.environments` は、どの環境があるかをリポジトリが決め、届く手段をマシンが決めるので、リポジトリと所有PC に置いて環境の名前ごとに重ねる。`verify.enabled` は確かめを流すかをマシンで決める（前の `verify.slots` はやめた。残っていても使わない）。中身は [環境の設定](queue-verify.md#環境の設定) にある
- `verify.settled_at` は、確認を検証環境で済ませるか（`staging`）リリースしたバージョンで確かめるか（`release`）である。検証環境と本番がどれだけ同じかはリポジトリの性質で決まるので、リポジトリにだけ置く。中身は [確認を済みとする時点](queue-verify.md#確認を済みとする時点) にある
- `verify.arrival` は、変更が確かめる環境に届いたかの調べ方である。何を見れば分かるかはリポジトリの届け方で決まるので、リポジトリにだけ置く。URL は環境変数の名前で書く。書き方と、書かないときの決まりは [届くまで待つ](queue-verify.md#届くまで待つ) にある
- `run.talk`・`queue.judge_talk` は AI の呼び出しの形（[`ndf run` の AI の呼び出しの形](run.md#ai-の呼び出しの形)）である。使える形はその PC に tmux と会話の中継があるかで決まり、試すかはリポジトリが決めるので、所有PC とリポジトリに置く。選べる値は今作ってある形（`fresh`・`resume`・`secretary`）と、その 3 つを A/B テストの群として割り当てる `ab` だけで、ほかの値は書くときに断る。`secretary` を選んでも、その PC やリポジトリで使えなければ呼び出しごとに `fresh` で呼ぶので、選べる値は PC ごとに変えない
- `beginner.stage` は、読む人が分かる漢字と言葉の段階である。マシンにもリポジトリにも依らない人の性質なので、リポジトリには置かない。優先するスコープでも緩められないよう小さい方を使う。中身は [段階](beginner-mode.md#段階) にある

##### 重ね方を決めた理由

キーごとの重ね方と置けるスコープは [設定にするキー](#設定にするキー) から指す表にある。そう決めた理由は次のとおりである。

- **文脈の上限の 2 つは、小さい方を使う。** PC で下げた値は、リポジトリに大きい値があっても必ず効く。リポジトリから既定より上げられるのは、ほかのスコープに値が無いときだけである。起動ごとの `NDF_CONTEXT_LIMIT` も一緒に比べるので、下げることはできるが、ほかのスコープに書いた値より上げることはできない
- **テストのスロットの設定（`resources.test_slots.*`）は、所有PC の値を優先する。** 同時に流せる本数・残すメモリ・待つ時間は PC の性能で決まり、速い PC では増やし、遅い PC では減らしたい。小さい方・大きい方で比べると、どちらか一方しかできない。上書き（`override`）では、リポジトリに書いた値がすべての PC で勝つ。スコープの並びは変えず、この重ね方（`pc_first`）を選んだキーだけで所有PC を優先する
- **工程の時間の上限は、大きい方を使う。** 遅い PC で延ばした値は、リポジトリに短い値があっても効く。重いテストのためにリポジトリで延ばした値も、速い PC で縮められない。上限を超えた工程は失敗として止まる。長すぎれば止まった工程に気づくのが遅れるだけで済むが、短すぎると動いている工程を失敗にする
- **モデルと考える深さは、上書きにする。** マシンの能力に関わらず、決めるのは使う人の好みと費用である。PC よりリポジトリを優先しても、その人は個人設定でリポジトリに勝てるので、PC の都合で決めた値が効かない問題は起きない

##### 個人設定と所有PC の値が違うとき

個人設定も所有PC より優先する。文脈の上限の 2 つは小さい方を使うので、個人設定に大きい値があっても所有PC の小さい値が効く。モデル・考える深さ・知らせ先は個人の好みで、個人設定を書くのはその clone を使う本人なので、本人の値が勝つ。個人設定のための別の決まりは持たない。

##### 効かない値の知らせ方

- **小さい方・大きい方で比べて負けた値は、`unused` に専用の理由で返す。** 小さい方で負けたら `larger`、大きい方で負けたら `smaller` を返し、優先の順で負けた `overridden` と分ける。同じ理由で返すと、優先するスコープの値がなぜ効かないのかが読み取れないためである。効いた値と同じ値は、優先の順で負けたものとして `overridden` で返す。既定の値は比べないので、いつも `overridden` である。`list`・`get` のほか、`set`・`unset` が返す次に効く値にも同じものが付く
- **所有PC を優先するキーで負けたリポジトリの値は、`overridden` で返す。** 値の大小で負けたのではないためである
- **リポジトリに書いてある値は、効かない PC があっても移さず、書き換えもしない。** その値は「このリポジトリでの上限」として意味を持ち、ほかのスコープに値が無い PC では効く。効かない理由は `ndf settings get` で分かるので、知らせるための別の警告も持たない（MVV の Value 10）

##### nd-factory のフロントへの影響

フロントは `ndf settings list` が返した値と理由を出せばよく、重ね方を自分で計算しなくてよい。nd-factory のフロントが効く値を自分で計算していないかと、知らない `reason` をどう出すかは、未確認である。

## 異常系の扱い

| 起きたこと | 扱い |
| --- | --- |
| 設定が無い・スキーマに合わない | 既定値へ倒さず `stopped` で止まり、ファイルと位置を示す |
| 消した項目が残る | 止まり、外すコマンドを示す。消した項目を読み飛ばさない |
| 表の値がスキーマに合わない | 読み手が初めて読む時点で止まる |
| 定義を変えたのに版を上げていない | `ndf contracts check` が落とす。指紋の行を足すまで通らない |
| 保存先を求められない | 推測のパスを返さず止まる |
| 生成物が定義と違う | `ndf check` が落とす。`ndf check --write-spec` で作り直す |
| GitHub の保護の差分を示した後に、GitHub か設定が変わった | `--digest` が合わないので変えずに止まり、今のハッシュを示す |
| GitHub の保護を変える途中で API が失敗した | 止まる。もう一度打つと残りの差分を示す |
| 同じ名前の ruleset の対象（ブランチかタグか）が違う | その ruleset に触れず `refused` を返す |
| 設定のスコープのファイルが無い | そのスコープには値が無いとして進む |
| 設定のスコープのファイルが JSON として読めない・`version` を知らない | 既定へ倒さず止まり、ファイルを示す。hook は止めずに既定で動き、読めなかった理由を計測の記録に残す（[hooks の異常系](hooks.md#異常系の扱い)） |
| 知っているキーの値の形が違う | 止まり、キーとファイルを示す。既定へ倒すと、絞ったつもりの上限が外れる |
| ユーザー・所有PC のファイルに知らないキーがある | 使わずに進み、`unknown_key` としてキーの名前だけを返す（中身を知らないので、値は出さない）。NDF の版が違うコンテナへ同じ設定を渡すため |
| 置けないスコープに値がある | 使わずに進み、`scope_not_allowed` として返す |
| 環境変数の値の形が違う | 使わずに進み、`invalid` として返す。`NDF_CONTEXT_LIMIT` の今の読み手が、正の整数でない値を無視するのに合わせる |
| 消した環境変数 `NDF_RELAY_MAX_NAMED` が残っている | 使わず、キーの名前を添えて `removed` として返す |

## 決めたことと理由

- **値を 1 か所に置き、一致をテストで縛らない。** 写しがあると、片方だけ直したときに食い違う。テストで縛ると、直す所が 2 つに増える
- **停止理由は文でなく種類で返す。** 呼ぶ側が文を読んで判断すると、文の言い換えで動きが変わる
- **表を 1 項目 1 ファイルに分ける。** 並行の変更が同じファイルで衝突しない
- **設定の移行は、示す実行と書く実行に分ける。** 利用者が見ていない差分を書かない
- **読み手の無い設定・キー・定義は持たない。** 書いても効かない設定は、利用者に効くと思わせ、保つ手間だけが残る。読む工程が無くなったら、スキーマと保存先の表からも消す。読み手はコードとは限らず、`.ndf/design.json` の `layers`（詳細設計の層の名前）のように、設計する AI だけが読む項目もある。これもスキーマに載せ、書き間違いを形の検査で見つけられるようにする（使い方は [開発の手順と知識](skills-development.md#設計の抜けと責務の混在を見つける)）
- **古い設定の形を読み続けず、前のメジャーバージョンの設定を移すコマンドも持たない。** 理由は [要求定義書のやらないこと](../requirements.md#やらないこと) にある
- **規約の文書は定義から作る。** 手で書いた一覧は、引数を足すたびにずれる
- **排他・再試行・表は自作せずライブラリで書く。** 自作は待ちの秒や上限の扱いが箇所ごとにずれる。排他は記述子のロック（filelock の `lock_descriptor`）に移しても同じ `flock` を取るので、古い版の NDF と同じファイルで締め出し合える
- **置き換えの例外には理由を添える。** 理由の無い例外は、縛りが解けた後も残り続ける
- **複数の項目が持つ廃止した語は、替える語を 1 つに決めない。** 同じ語が文脈で別の意味を持つことがあり、先に出る項目の語だけを示すと、意味の違う語へ書き換えさせてしまう
- **GitHub の保護は設定から作り、手で組ませない。** 人やエージェントが `gh api` で ruleset を組むと、設定と保護が食い違い、承認の数やマージの方式が NDF の前提とずれる。設定を 1 か所の元にし、ずれは打ち直すだけで直るようにする
- **CLI の下限（`contracts/domains/cli-floors.json`）は、NDF のコードと Skill の手順の両方が使う引数から決める。** Skill の手順も gh などを直接打つので、コードの引数だけで下限を決めると、起動の前の確かめは通るのに、Skill の途中で古い CLI が引数を断って止まる。たとえば gh の下限 2.50.0 は、Skill が CI の結果を読む `gh pr checks --json`（`--json` は 2.50.0 から）によって決まる。Skill が頼る引数も `--help` の照らし合わせの見本に置き、最新の CLI がその引数を外したら毎日の照らし合わせで気づけるようにする。`src/ndf` の起動が使う引数がすべて見本にあることは、`scripts/tests/test_plugin_deps.py` が確かめる。比べ方は [AI の起動](ai-launch.md) にある
- **既存の規則で見られる兆候は ruff で数え、無いものだけを自作する（`smells.py` の `NDF` で始まる規則）。** 握りつぶし・分岐・引数の数は ruff の `S110`・`S112`・`BLE001`・`E722`・`PLR1702`・`PLR0912`・`PLR0913` で数える。ruff は同じものを速く数え、版は lock が固定する。`SIM105` と `FURB110` は採らない。握りつぶしを `contextlib.suppress` へ移して `S110` から見えなくするためである。preview の規則は版で数え方が変わりうるので、版を上げる Pull Request で検査が落ちたらその PR で直す
- **事実の表は 1 事実 1 ファイルにし、実行時の読み手を `ndf.contracts.facts` の 1 つにする。** 読み手は読むときに JSON Schema の draft 2020-12 で形を確かめ、合わなければ `FactsError` で止まる。部分集合は列の条件で引き、定数へ写さない。表ごとの読み手を作ると、読み方が表の数だけ増える。hook の経路だけは `jsonschema` を読まず、自分の表を標準ライブラリの `json` で読む
- **プラグインの中では自分の名前を文字列リテラルで持たない（I1）。** ディレクトリは `CLAUDE_PLUGIN_ROOT` か `__file__` から、プラグイン名と Skill の前置きは `plugin.json` の `name` から求める。名前を変えるときに書き換えるのを `plugin.json` と生成物だけにするためである。I1 はプラグイン名とディレクトリ名の両方を照らすので、検査のテストは、どちらも `ndf` と違う名前の合成のプラグインで確かめる。固定の語は `identity.FIXED_WORDS` の定義の行だけが通る
- **作り直しの子の表（`children.json`）の先に要る子は、「import する部品の持ち主」から引き、表に無い import の向きを規則 `child-deps` で落とす（IG1・IG2）。** 子が依存を迷わないためで、推移の閉包に無い向きだけを落とす。直の依存だけを許すと、当たり前の向きまで表に並べることになる。閉じた子への作業は、記号の後ろに印を付けた追補の子にする。閉じた子を開き直すと、閉じた PR と済みの記録が混ざり、何が残りかが読めなくなる
- **リポジトリの設定を、ユーザー・所有PC の設定より優先する。** 並びは git と VS Code の設定に合わせた。git は system → global → local → worktree → コマンドの引数、VS Code は利用者 → 作業場所の順に勝つので、覚えることが少ない。個人を優先すると、チームで決めた値が人ごとに変わり、同じ工程が同じ結果にならない
- **スコープの 3 の名前は「所有PC」にする。** 「マシン」は、NDF の文書では `ndf supervisor` が動く環境（多くはコンテナ）を指している。同じ語を使うと、PC かコンテナかが読み取れない
- **スコープの 5 は用語集の「個人設定」をそのまま使う。** 今の `.ndf/worktree.local.json` と同じもので、呼び名を増やさない
- **コンテナのスコープを廃止する。** コンテナはセッションに紐づいて短命で、作り直すと値が黙って消える。ボリュームに残すと、どのコンテナの値かを見分ける名前が必要になる。残したい値は所有PC に書けば次のコンテナへ渡る
- **コマンドを書くキーは、`ndf settings` からどのスコープにも書けない。** 人がファイルを直し、Pull Request で入れる。マシンの側の許可を付けて書けるようにすると、許可の仕組みとフロントの操作が増え、許した後は任意のコマンドが動く
- **`.ndf/` のファイルの分け方は変えない。** 作業の状態と記録は、既に `.ndf/var/`・`.ndf/run/` など追跡しない場所に分かれている。設定のファイルを 1 つにまとめても読みやすくならず、開発中の全部のリポジトリに移す作業が出る
- **設定にする値は、次の 3 つに全部当たるものだけにする。** 環境（マシンの速さ・容量・動かす数）か好み（モデル・費用の掛け方）で正しい値が変わる。実際に変えたくなったことがある（既定の値を変えた履歴・環境変数や引数の上書き・Issue の依頼のどれかで示せる）。変えても、承認・検査・排他・認証の守りが外れない。1 つでも欠ければ固定のままにし、後から当たったら、その値だけをキーにする。選ぶ手間と試す組み合わせは、設定の数だけ増えるためである。今の一覧は `ndf settings schema` が返す
- **上限の設定（`contracts/limits/`）を全部は開けない。** 排他の待ちと hook の予算は組で動き、1 つだけ替えると止まりの判定がずれる。外のサービスの決まりを写した値は、相手が正しい値を決める
- **`relay.max_named` は環境変数で上書きさせない。** 環境変数で読むと、動いているプロセスが引き継いだ古い値が、後から書いた設定に勝つ
- **設定の読み込みのライブラリ（dynaconf・pydantic-settings・OmegaConf など）は使わない。** 層を重ねて読む所は足りるが、キーごとの置けるスコープ・緩められない重ね方・使わなかった値の理由・安全な書き込みは自分で書くことになる。hook では標準ライブラリしか読めないので、読み手も 2 つに分かれる。形の確かめ（`jsonschema`）と排他（filelock）は、今あるライブラリを使う。
- **キーの定義を、設定のスキーマと別の表に置かない。** 型・既定・説明が 2 か所になり、片方だけが直る
- **所有PC の設定を、コンテナへ環境変数で渡さない。** 動いているコンテナへ後から渡せない。子のプロセスへ引き継がれた古い値も残る
- **所有PC の設定を bind mount で見せない。** 使わないことが nd-factory の決定である。コンテナから正本を書き換えられる道にもなる
- **スコープのファイルを SQLite に置かない。** 書き込みの競合は減るが、人がエディタで直せず、リポジトリの設定と形が分かれる
- **PC の都合で決めた値を効かせるために、スコープの並びは変えず、キーの重ね方で決める。** キーやカテゴリごとに並びを変えると、どれが効くかを知るために覚える並びが増える。マシンの能力で決まるキーをすべてリポジトリに置けなくすることもしない。長い会話が必要なリポジトリや重いテストのあるリポジトリが、文脈の上限や工程の時間の上限を決められなくなるためである
