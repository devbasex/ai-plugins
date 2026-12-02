# まとめたリリース: main に入っていないスプリントの PR も、1 回の承認で出せる（#5119）

まとめたリリースの組み立ては main に入った変化だけで版上げの PR を作っていたため、main に入っていないスプリントの PR をまとめると「バージョンを上げる変化が無い」で止まり、承認の質問まで進まなかった。この設計では、組み立てがまとめたスプリントの PR を main の先頭へ順に入れてから版上げのコミットを足し、その 1 本の PR を承認とマージの対象にする。バージョンを上げる変化が無いまとめには、版上げのコミットを持たない PR（まとめの PR）を作り、同じ 1 回の承認で入れる。参考にした製品は「外部の調査」に、採らなかった案は「決定の記録」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5119-requirements.md](./issue-5119-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

これまでの流れは次の図のとおりである。「待ち 1」と「待ち 2」の 2 か所が互いを待っていた。

- 組み立て（CD の workflow `release-cd.yml` の `assemble`）は、範囲の終点を `origin/main` にしていた。スプリントの PR が main に入っていることを前提にしていた
- スプリントの PR をマージするのは、レーンのデプロイの工程の `release`（`ndf ci merge`）である。マージは、組み立てた版上げの PR への承認の回答がレーンへ届いた後に行う

```mermaid
graph TD
    A[レーンがリリース承認ゲートで待つ<br/>スプリントの PR は未マージ] --> B[計画に lane-release のリクエスト]
    B --> C[耐久ワークフローが<br/>CD の assemble を起動]
    C --> D[待ち 1: origin/main だけを読む<br/>変化が無ければ release_stuck]
    D -->|版上げの PR ができたとき| E[承認の質問]
    E --> F[版上げの PR をマージ<br/>タグと GitHub Release]
    F --> G[待ち 2: レーンへ回答が届き<br/>スプリントの PR をマージ]
```

設計に要る今の構造は次のとおりである。

| 部品 | 今の振る舞い | 場所 |
| --- | --- | --- |
| 組み立ての範囲 | `trunk` は本番ブランチの先頭が終点。上げる単位が無ければ `NothingToRelease`（終了コード 3） | `plugins/ndf/src/ndf/domains/release/assemble.py` の `_span`・`_plan` |
| スプリントブランチを集める部品 | `release_branch` 方式だけが使う。本番ブランチの先頭へ、選んだブランチを `--no-ff` で順にマージする（件名 `Merge <ブランチ> into <リリースブランチ>`） | `plugins/ndf/src/ndf/domains/release/units.py` |
| 耐久ワークフローの組み立て | CD の workflow を `step`・`level` だけで起動する。まとめたリクエストの PR を渡す手を持たない | `plugins/ndf/src/ndf/progress/plan/release_assemble.py` の `_dispatch` |
| レーンのリリースのリクエスト | 中身はスプリントの PR の番号（`prs`）と課題で、HEAD を持たない | `plugins/ndf/src/ndf/progress/gate/release.py` の `_request_fields` |
| 承認の後の記録 | 版上げの PR のリリース記録がそろうのを待ち、バージョンとリリース記録の PR をレーンへ返す | `release_assemble.py` の `_settle_seen`・`_recorded_result` |
| 公開 | main の first-parent のコミットのうち、新しいバージョンを持つものだけにタグと GitHub Release を作る | `plugins/ndf/src/ndf/domains/release/tagging.py` の `publish` |

根本原因は、組み立てがスプリントの PR のマージを前提にし、そのマージが組み立てた版上げの PR の承認を前提にしていることである（要求仕様の「今の姿」）。記録だけの PR（#5085）でも、コードを変える PR（#5146）でも同じに止まったのはこのためである。

## 文脈と制約

- 承認は本番ブランチへ入る 1 本の PR の HEAD に結び付く。承認資料の提示と証跡（`ndf/release-approval`）は PR の HEAD を固定する。承認の後に HEAD が動けば入れない（`approval_stale`）。この結び付きは崩さない
- `main` のマージはマージキューで行い、管理者の迂回を使わない（`.ndf/project.json` の `branch_strategy.merge`）
- 「バージョンを上げる変化」の判定の規則は変えない（要求仕様の前提 1）
- 対象は、組み立ての対象になる設定（`release_assemble.assemblable` が、組み立てない理由を返さない設定）だけである。それ以外の設定は今の手順のまま
- CD の workflow は利用先ごとにある。テンプレートは `plugins/ndf/skills/release/assets/workflows/ndf-release.yml` である。入力を足すと、テンプレートから作った利用先の workflow も直す必要がある
- 普及の前の段階なので、入力と記録の形を変えても互換の層は置かない（既にある記録の移行もしない）

## 解き方の全体像

```mermaid
graph TD
    A[まとめたリクエスト<br/>PR の番号と HEAD] --> B[CD の assemble<br/>main の先頭へ PR を順に入れる]
    B --> C{バージョンを<br/>上げる変化}
    C -->|ある| D[版上げのコミットを足し<br/>版上げの PR を作る]
    C -->|無い| E[版上げのコミットを足さず<br/>まとめの PR を作る]
    D --> F[1 回の承認]
    E --> F
    F --> G[その 1 本をマージキューで入れる<br/>中のスプリントの PR は<br/>GitHub がマージ済みにする]
    G --> H[レーンへ回答<br/>デプロイの工程が終わる]
```

この設計では、次のようにする。

- 耐久ワークフローが、まとめたリクエストのスプリントの PR の番号と、レーンがリクエストを出した時点の HEAD を CD の `assemble` へ渡す
- `assemble` は main の先頭へ、まだ main に入っていないスプリントの PR を、GitHub のマージコミットと同じ件名で順に入れる。その後でバージョンを計画し、上げる単位があれば版上げのコミットを足して版上げの PR に、無ければまとめの PR にする
- 利用者はこの 1 本の PR を 1 回だけ承認する。マージキューがこの PR を入れると、中のスプリントの PR の HEAD が main から辿れるようになる。GitHub はそれらをマージ済みにする（STD1）
- 承認の後、耐久ワークフローはリクエストごとに結果を記録し、レーンは追加の承認なしにデプロイの工程を終える。バージョンを上げたときだけ、CD の publish がタグと GitHub Release を作る

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| 並列開発（`ndf-parallel`） | まとめたリリース・リリースのリクエスト・世代 |
| リリース（`ndf-release`） | 版上げの PR・まとめの PR・範囲の PR・バージョンを上げる変化 |

並列開発が顧客、リリースが供給者の関係（顧客 / 供給者）。並列開発は CD の workflow の入力（`step`・`level`・`prs`）で組み立てを頼み、リリースは PR の番号とブランチを返す。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| まとめたリリースの世代 | 耐久ワークフローの組み立て（`release_assemble.py`） | 開始の記録（`release_assembly_started`） | リリースのリクエスト・`release_ready`・`release_stuck` | まとめる PR と HEAD の組（新設） |
| 承認の対象の PR（版上げの PR かまとめの PR） | CD の組み立て（`release-steps assemble`） | PR | 中のマージコミット・版上げのコミット | 単位ごとの次のバージョン |

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | 承認の対象の PR | HEAD は、まとめたスプリントの PR の固定した HEAD をすべて祖先に持つ | PR を作らずに組み立てを失敗させ、`release_stuck` を開く |
| I2 | まとめたリリースの世代 | 固定する HEAD は、レーンがリクエストを出した時点にスプリントの PR が持っていた HEAD と同じである | 組み立てを起動せずに `release_stuck` を開く（動いた PR と、両方の HEAD を載せる） |
| I3 | まとめたリリースの世代 | 承認の回答が記録されるまで、承認の対象の PR も中のスプリントの PR も本番ブランチへ入らない | マージを起動しない（これまでの `next_settle` のまま） |
| I4 | 承認の対象の PR | 版上げのコミットを足すのは、まとめの中にバージョンを上げる変化があるときだけである | 上げる単位が無ければ版上げのコミットを作らず、まとめの PR にする |
| I5 | まとめたリリースの世代 | まとめるスプリントの PR の宛先は、組み立ての範囲の終点のブランチ（`trunk` は本番ブランチ）である | PR を作らずに組み立てを失敗させ、`release_stuck` を開く |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E3 | 耐久ワークフローが、届いたリクエストをまとめて組み立てを始めた | 耐久ワークフローの組み立て | CD の `assemble`（PR の番号と HEAD を受ける） |
| E4 | まとめたスプリントの PR を入れて、版上げの PR かまとめの PR を組み立てた | CD の `assemble` | 耐久ワークフローの組み立て（`open_bump` で見つける） |
| E5 | 承認資料と質問を用意し、オーガナイザーが利用者へ承認を求めた | 組み立てのプラン（`lanes-release`） | オーガナイザー |
| E7 | 承認の対象の PR が main に入り、中のスプリントの PR がマージ済みになった | CD の `merge`（マージキュー）と GitHub | 耐久ワークフローの承認の後の手 |
| E8 | 新しいバージョンのタグと GitHub Release が作られた（版上げの PR のときだけ） | CD の `publish` | 耐久ワークフローの承認の後の手（リリース記録を読む） |
| E9 | リクエストごとに結果が記録され、各レーンのデプロイの工程が終わった | 耐久ワークフローの承認の後の手 | レーン（`take_reply`） |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| CD の workflow の組み立て（`.github/workflows/release-cd.yml` とテンプレート `ndf-release.yml` の `assemble`） | 入力 `prs`（`<番号>@<HEAD>` を空白で並べた文字列）を受け、`release-steps assemble --prs` へ渡す。マージの失敗では要約を `::error::` で残す |
| 組み立て（`release-steps assemble`。`assemble.py`・`cli.py`） | `--prs` の PR を照会して I2・I5 を確かめ、範囲の終点の先頭へ入れてから計画する。上げる単位が無ければまとめの PR を作る。既にある PR の資料（`materials --pr`）は、まとめの PR なら上げる単位の無い資料を返す |
| スプリントを入れる部品（`units.py`） | 件名を単位ごとに受ける形に広げ、PR を GitHub のマージコミットの件名（`Merge pull request #<番号> from <所有者>/<ブランチ>`）で入れる |
| ブランチ名の書式と含む PR の数え方（`names_decide.py`・`included_decide.py`・`gather.py`） | まとめの PR のブランチ名（`release/bundle-<番号>-<番号>`）を組み、読み分ける。main の first-parent でまとめの PR のマージに当たったら、中の PR を数える |
| マージの出力（`cli.py` の `cmd_merge`） | まとめの PR ではリリース記録を書かない（`records` を偽にする） |
| 耐久ワークフローの組み立てと承認の後（`release_assemble.py`） | まとめたリクエストから PR の番号と HEAD を集めて起動する。まとめの PR では、手引きの書き足しを外してプランを起動し、承認の後はリリース記録を待たずに PR が入ったことで記録する。止まりの中身にスプリントの PR と原因を載せる |
| 組み立ての外部呼び出し（`release_ports.py`） | 起動の入力に `prs` を足す。まとめの PR のブランチも見つける。本番ブランチの今のバージョンと、失敗した実行の URL と `::error::` の文を読む |
| レーンのリリースのリクエスト（`gate/release.py`） | リクエストの中身に、提示した HEAD（`heads`）を足す |
| 並列開発の手順書（`plugins/ndf/skills/development-workflow/references/parallel.md`） | 「まとめたリリース」に、スプリントの PR を入れて組むことと、まとめの PR を書き足す |

```mermaid
graph TD
    subgraph 耐久ワークフロー
        RA[release_assemble.py]
        RP[release_ports.py]
    end
    subgraph CD の workflow
        CLI[release-steps assemble]
        AS[assemble.py]
        UN[units.py]
    end
    GR[gate/release.py<br/>リクエストに heads] --> RA
    RA --> RP
    RP -->|workflow_dispatch<br/>step・level・prs| CLI
    CLI --> AS
    AS --> UN
    AS --> NM[names_decide.py<br/>included_decide.py]
```

## 入出力のコントラクト

| 名前 | 入力 | 出力 | 失敗の形 | 互換性 |
| --- | --- | --- | --- | --- |
| CD の workflow の `workflow_dispatch`（`step=assemble`） | 足す: `prs`（任意の文字列。`<番号>@<40 桁の SHA>` を空白で並べる） | これまでどおり版上げの PR を作る。上げる単位が無くて `prs` があればまとめの PR を作る | 入力の形が違えば実行が失敗する | 古いテンプレートの workflow は `prs` を知らず、GitHub が起動を断る（HTTP 422）。耐久ワークフローは、まとめる PR がすべて main に入っているときは `prs` を付けないので、その場合はこれまでどおり動く |
| `ndf release-steps assemble` | 足す: `--prs <番号>@<SHA> …` | 結果の `outputs` に、上げたかどうか（`bumped`）と、入れた PR（`bundled`）を足す | PR が開いていない・宛先が範囲の終点でない・HEAD が渡した SHA でない・別のリポジトリの head・衝突は `stopped`（`cause.kind` は `precondition`）。`--prs` の PR がすべて既に入っていて上げる単位も無ければ、これまでどおり `not_applicable` | `--prs` を省けばこれまでと同じ |
| リリースのリクエスト（`lane-release` の中身） | 足す: `heads`（PR の番号の文字列 → 提示した HEAD） | — | `heads` が無いリクエストは HEAD を確かめられないので、組み立てを起動せずに `release_stuck` | 移行しない（既にある記録は開き直して出し直す） |
| `release_stuck`・`release_ready` の中身 | 足す: `prs`（まとめたスプリントの PR の番号）・`bumped`（`release_ready` だけ）・`run_url`（止まりの原因の実行。読めたときだけ） | — | — | 足すだけで、読む側の既存のキーは変えない |

## 処理の流れ

```mermaid
sequenceDiagram
    participant W as 耐久ワークフロー
    participant CD as CD の workflow
    participant GH as GitHub
    participant L as レーン
    W->>CD: assemble（prs = 番号@HEAD）
    CD->>GH: main + スプリントの PR + 版上げ<br/>の PR を作る
    W->>W: プランで承認資料と質問を用意
    Note over W: 利用者が 1 回承認
    W->>CD: merge（承認の対象の PR）
    CD->>GH: マージキューで main へ
    GH-->>GH: 中のスプリントの PR を<br/>マージ済みにする
    W->>L: リクエストごとに結果を記録
    L->>GH: ndf ci merge（マージ済みなので何もしない）
```

承認の後の手（`next_settle`）の分岐は、状態を増やさない。まとめの PR のときに、「リリース記録がそろった」を「PR が本番ブランチへ入った」に読み替えるだけである。

## 決定の記録

### 決定 1: 組み立てとマージの互いの待ちを解くため、承認の対象の PR にまとめたスプリントの PR を入れて組む

- **質問**: 未マージのスプリントの PR をまとめたとき、何を組んで何を承認の対象にするか
- **選んだ案**: 組み立てが main の先頭へスプリントの PR を順に入れ、その上に版上げのコミットを足した 1 本の PR を承認の対象にする。マージキューがその PR を入れると、スプリントの PR は GitHub の間接マージでマージ済みになる
- 採らなかった案: 承認の後にスプリントの PR を先に入れ、続けて版上げの PR を組んで同じ承認で入れる（承認の時点で版上げの PR が無く、利用者が見ていない HEAD を入れることになる。承認と HEAD の結び付きが切れる）
- 採らなかった案: 組み立ての前にスプリントの PR を main へ入れる（入れるためにスプリントの PR ごとの承認が要り、承認が 2 回になる。要求仕様の受け入れ条件 5 を満たさない）
- 採らなかった案: 「変化が無い」を止まりにせず承認の質問へ進める（起票者の推定 S1。バージョンを上げる変化を持つ PR でも止まる原因を解かない）
- **代償**: 承認の対象の PR の差分が、バージョンの変更だけでなくスプリントの PR の変更を含むので、版上げの PR の差分が大きくなる。衝突は承認の前に組み立ての失敗として現れる
- 作り方: 自前で作る・標準に倣う
- 比べた候補: STD1 / PRD1 / PRD2 / PRD3
- 根拠: Value 1「利用者が手を止めるのは、作るかを決めるときと、出してよいかを決めるときだけである」・Value 7（MVV バージョン 11）。STD1・PRD2

### 決定 2: 含む PR の数え方を変えずに済ませるため、中のマージの件名を GitHub のマージコミットの件名にする

- **質問**: スプリントの PR を入れるマージコミットの件名を、どの形にするか
- **選んだ案**: `Merge pull request #<番号> from <所有者>/<ブランチ>` にする（所有者とブランチは PR の head から読む）。範囲の PR の数え方・変更点の振り分け・リリース記録は、スプリントの PR を 1 本ずつ main へ入れたときと同じに数える
- 採らなかった案: `release_branch` の件名 `Merge <ブランチ> into <リリースブランチ>` を使う（スプリントの PR 自身の番号を数えず、承認資料にスプリントの PR が載らない。受け入れ条件 2）
- 採らなかった案: 新しい件名の形を足す（範囲の PR を数える側をすべて直すことになる）
- **代償**: GitHub が作っていないコミットが GitHub と同じ件名を持つ。件名だけを見て GitHub がマージしたと読む外部のツールは、作った主体を取り違える
- 根拠: Value 11（MVV バージョン 11）

### 決定 3: 承認と HEAD の結び付きを保つため、レーンがリクエストを出した時点の HEAD でスプリントの PR を固定する

- **質問**: 組み立てに入れるスプリントの PR の HEAD を、何で決めるか
- **選んだ案**: レーンがリクエストを出すときに提示した HEAD をリクエストの中身（`heads`）に残し、耐久ワークフローがその HEAD を CD へ渡す。`assemble` は照会した PR の HEAD が渡した HEAD と違えば組まない
- 採らなかった案: 組み立ての時点の PR の HEAD を使う（レーンが提示した後に積まれたコミットが、レーンの確かめを通らないまま承認の対象に入る）
- **代償**: リクエストの後に PR の HEAD が動くと組み立てが止まり、レーンが出し直すまで進まない
- 根拠: Value 1・Value 13（MVV バージョン 11）

### 決定 4: バージョンを上げる変化が無いまとめも 1 回の承認で入れるため、版上げのコミットを持たないまとめの PR を作る

- **質問**: まとめた PR のどれもバージョンを上げないとき、何を承認の対象にするか
- **選んだ案**: スプリントの PR を入れただけの PR（まとめの PR）を作る。ブランチ名は `release/bundle-<番号>-<番号>` にする。番号は入れた PR の番号で、小さい順に `-` でつなぐ。版上げの PR のブランチの書式（`release/v{version}`）とは重ねない。公開は新しいバージョンの無いコミットを飛ばすので、タグと GitHub Release は作られない
- 採らなかった案: PR を作らず、まとめたスプリントの PR の一覧に承認を求め、承認の後にレーンが自分の PR を入れる（承認資料の提示と証跡は 1 本の PR に結び付くため、提示の仕組みを PR の無い形へ作り直すことになる）
- 採らなかった案: 次のパッチのバージョンの名前のブランチで、版上げのコミットを持たない PR を作る（承認する人に、出さないバージョンが題とブランチ名で示される）
- **代償**: 承認の対象の PR のブランチ名の書式が 2 つになり、版上げの PR を見つける側（`open_bump`）と範囲の PR の数え方は両方を読む
- 根拠: Value 1・Value 3（MVV バージョン 11）

### 決定 5: レーンのデプロイの工程を変えずに終えるため、まとめの PR の結果には本番ブランチの今のバージョンを返す

- **質問**: バージョンを上げなかったまとめで、レーンへ返す回答のバージョン（文脈の `product_version`）を何にするか
- **選んだ案**: 結果は `released` とする。バージョンは、まとめの PR が入った後の本番ブランチの代表の単位のバージョンにする（上げていないので前と同じ）。リリース記録の PR は、まとめの PR の番号にする
- 採らなかった案: `released` と `rejected` のほかに「入れたがバージョンは上げていない」の結果を足す（レーンの承認ゲートの回答の語と、デプロイの工程の出力の契約を足すことになり、この課題の範囲を超える）
- **代償**: レーンの文脈の `product_version` が、そのスプリントの変更を初めて含むバージョンではなく、入った時点の本番ブランチのバージョンを指す
- 根拠: Value 3（MVV バージョン 11）

### 決定 6: 承認の後に入れられなかった原因を人が読めるよう、止まりの中身にスプリントの PR と失敗した実行の文を載せる

- **質問**: 承認の後に承認の対象の PR を入れられないとき、`release_stuck` に何を載せるか
- **選んだ案**: 理由に、まとめたスプリントの PR の番号（`prs`）・失敗した CD の実行の URL（`run_url`）・その実行の `::error::` の文を載せる。CD の `merge` は失敗の要約を `::error::` で残す。承認の対象の PR は、中身ごと全部入るか、何も入らないかのどちらかである。そのため、入れられなかったときは、どのスプリントの PR も main に入っておらず、タグも作られない
- 採らなかった案: 入れられなかったスプリントの PR だけを外して残りを入れ直す（1 本の PR として承認したものと違うものを入れることになり、承認をやり直す必要がある）
- **代償**: CD の workflow の失敗の文の形に、耐久ワークフローの読み取りが依存する。読めなければ URL だけを載せる
- 根拠: Value 1「AI が決められないことは、理由と根拠を添えて人へ戻ってくる」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。変わるのは、まとめたリリースの組み立ての対象になる設定だけである。対象は CD の workflow・バージョン番号・承認ゲートの承認・NDF のマージがそろう設定で、ほかの設定は今の手順のまま
- **プロジェクトごとに違うもの**: 範囲の終点のブランチとリリースブランチの書式は、設定（`.ndf/project.json` の `branch_strategy`）から読む。CD の workflow の入力 `prs` は、利用先の workflow に足す必要がある（テンプレート `ndf-release.yml` を直す）
- **当たるモード**: 並列開発計画のレーンが出すリリースだけ（モードを問わない）。単独のスプリントは対象外（#3913）
- **壊れうる箇所**: 古いテンプレートの CD の workflow は `prs` を受けない。そのため、未マージのスプリントの PR を含むまとめは、起動の失敗で `release_stuck` になる。理由にテンプレートを直すよう書く
- **壊れうる箇所**: スプリントの PR どうしが衝突すると、承認の前に組み立てが失敗する。衝突はレーンの側で解き、リクエストを出し直す
- **壊れうる箇所**: 承認の後にスプリントの PR へコミットが積まれると、そのスプリントの PR は間接マージにならない。レーンの `ndf ci merge` は、承認した HEAD との違いで止まる（`approval_stale`）。レーンが待っている間はコミットを積まない前提で、積まれたら承認をやり直す
- **同じファイルを触る別の変更**: 課題 https://github.com/devbasex/ai-plugins/issues/4157 が `release_assemble.py` を触る。#4157 は、承認の後の組み直しで範囲が壊れた版上げの PR を閉じて組み直す課題である

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス（`trunk` か `merge_base_branch` で、CD の workflow を持つ） | まとめたリリースの組み立ての対象になる設定なら、スプリントの PR を入れて組む | 設計の検査・cross-review・MVV 判定は承認の対象の PR の 1 本を見る。CD の workflow に `prs` を足すまでは、未マージの PR を含むまとめが止まる | 無し |
| モバイルアプリ（ストアへの提出を CD の workflow で行う） | Web サービスと同じ | Web サービスと同じ | 無し |
| 業務文書だけ（バージョン番号を持たない） | 組み立ての対象でない（`assemblable` が「バージョン番号を持たない」を返す） | 今の手順のまま。何も変わらない | 無し |

### このリポジトリだけの事情

| 値 | 置く所 | 持つ Issue |
| --- | --- | --- |
| ブランチ戦略 `trunk`・承認の対象 `release_pr`・マージキュー | `.ndf/project.json` の `branch_strategy` | https://github.com/devbasex/ai-plugins/issues/5119 |
| CD の workflow の `prs` の入力 | `.github/workflows/release-cd.yml` | https://github.com/devbasex/ai-plugins/issues/5119 |

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| 版上げの PR | head が release/v<バージョン> で、版数を書き、本文に承認資料と単位ごとの変更点を持ち、リリース承認ゲートの承認を受ける本番ブランチ宛ての PR。並列開発のまとめたリリースでは、まだ本番ブランチに入っていないまとめたスプリントの PR も持つ | 意味の変更（`ndf-release`） |
| まとめの PR | 並列開発のまとめたリリースで、まとめたスプリントの PR がどれもバージョンを上げないときに、版上げの PR の代わりに作る本番ブランチ宛ての PR。head は release/bundle-<番号>-<番号> で、スプリントの PR を入れたコミットだけを持ち、バージョンを変えない | 追加（`ndf-release`） |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 受け入れ条件 1 | main に入っていないスプリントの PR（バージョンを上げる変化を持つものを含む）を `--prs` で渡すと、`assemble` が版上げの PR を作り、耐久ワークフローが `release_ready` まで進む | 範囲の終点を本番ブランチの先頭に戻すと `not_applicable` になって落ちる |
| 受け入れ条件 2 | 承認資料の含む PR に、まとめたスプリントの PR の番号がすべて載り、次のバージョンがその変化から決まる | 中のマージの件名を `Merge <ブランチ> into …` にすると番号が載らずに落ちる |
| 受け入れ条件 3 | どの PR もバージョンを上げないとき、`assemble` がまとめの PR を作り、承認の後のマージで publish がタグを作らない | 上げる単位が無いときに `NothingToRelease` を投げ続けると落ちる |
| 受け入れ条件 4 | 上げる PR と上げない PR が混ざると、両方が承認の対象の PR に入り、上げる PR の単位だけバージョンが上がる | 上げない PR を入れずに組むと落ちる |
| 受け入れ条件 5 | まとめたリリースの承認の質問は `release_ready` の 1 つだけで、レーンの承認ゲートは回答の記録で閉じ、レーンから質問が出ない | 承認の後にレーンへ `approved` 以外の待ちを残すと落ちる |
| 受け入れ条件 6 | 承認の対象の PR の HEAD が、固定したスプリントの PR の HEAD をすべて祖先に持つ | 1 つの PR を入れずに組むと落ちる |
| 受け入れ条件 7 | 承認の後、まとめたリクエストのすべてに `release_recorded` が書かれ、まとめの PR では PR が入ったことだけで記録が進む | まとめの PR でリリース記録を待つと `wait` のまま進まずに落ちる |
| 受け入れ条件 8 | 承認の後のマージの実行が失敗すると、`release_stuck` の中身に `prs` と失敗の文（読めなければ URL）が載る | 中身から `prs` を外すと落ちる |
| 受け入れ条件 9 | まとめたスプリントの PR がすべて main に入っていれば、起動の入力に `prs` を付けず、これまでどおり版上げの PR を組む | 入っている PR も `prs` に渡すと、古いテンプレートで起動が断られて落ちる |
| 受け入れ条件 10 | 承認しなかった回答（rejected）では承認の対象の PR を閉じてブランチを消し、マージを起動しない | 承認しなかったのにマージを起動すると落ちる |
| I1 | `assemble` が組んだ HEAD に、渡した HEAD のどれかが含まれなければ PR を作らない | 含まれるかの確かめを外すと落ちる |
| I2 | リクエストの `heads` と照会した PR の HEAD が違えば、組み立てを起動せずに `release_stuck` を開く | HEAD を照らさずに起動すると落ちる |
| I3 | 回答の記録が無い間は、承認の対象の PR のマージを起動しない（これまでのテストを残す） | 回答の前にマージへ進めると落ちる |
| I4 | 上げる単位があれば版上げのコミットとリリースブランチの書式の名前、無ければまとめの PR のブランチ名になる | 上げる単位が無いのに版上げのコミットを作ると落ちる |
| I5 | 宛先が範囲の終点のブランチでないスプリントの PR を渡すと、`assemble` が組まずに止まる | 宛先の確かめを外すと落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5119 | 実装する | — | `.github/workflows/release-cd.yml`、`plugins/ndf/skills/release/assets/workflows/ndf-release.yml`、`plugins/ndf/src/ndf/domains/release/cli.py`、`plugins/ndf/src/ndf/domains/release/assemble.py`、`plugins/ndf/src/ndf/domains/release/units.py`、`plugins/ndf/src/ndf/domains/release/names_decide.py`、`plugins/ndf/src/ndf/domains/release/included_decide.py`、`plugins/ndf/src/ndf/domains/release/gather.py`、`plugins/ndf/src/ndf/progress/plan/release_assemble.py`、`plugins/ndf/src/ndf/progress/plan/release_ports.py`、`plugins/ndf/src/ndf/progress/gate/release.py`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/tests/domains/release/test_release_assemble.py`、`plugins/ndf/tests/domains/release/test_release_materials.py`、`plugins/ndf/tests/domains/release/test_release_names.py`、`plugins/ndf/tests/progress/test_plan_release_assemble.py`、`plugins/ndf/tests/progress/test_plan_release_settle.py`、`plugins/ndf/tests/progress/test_plan_release_ports.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| マージキュー経由の間接マージ | GitHub の文書は、PR の head のコミットが別の PR のマージで本番ブランチに入ると、その PR をマージ済みにすると書く（STD1）。マージキューが入れた場合も同じかは文書に明記が無い。リリースの後の確認（要求仕様の「リリース後の確認の計画」）で、まとめたスプリントの PR がマージ済みになったかで分かる。ならなかった場合も、レーンの `ndf ci merge` が変更の無いマージコミットで入れるだけで、承認は増えない |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | 別の PR の中に入った PR を GitHub がどう扱うかが、スプリントの PR の後始末を決める |
| 主要な製品 | 調べる | 複数の PR を 1 回の検証と承認でまとめて入れる仕組みが、マージキューと大きなプロジェクトの運用にある |
| ライブラリとサービス | 調べない | 組み立てはこのリポジトリの CD の workflow とリリースの部品の中の変更で、置き換えられる外部の部品の判断を含まない。比べる候補は主要な製品の行で足りる |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | GitHub の PR のマージ（間接マージ） | PR の head のコミットが、直接の push か別の PR のマージで本番ブランチから辿れるようになると、その PR をマージ済みにする。ブランチの保護の条件を満たしていなくてもマージ済みになる | スプリントの PR を承認の対象の PR の中に入れれば、別にマージせずにマージ済みになる（決定 1） | https://docs.github.com/en/pull-requests/reference/pull-request-merges （2026-12-02） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | GitHub のマージキュー | キューの PR を、本番ブランチの先頭と前の PR に重ねた一時のブランチで検証し、通ったものをまとめて本番ブランチへ入れる。失敗した PR は外して組み直す | 本番ブランチの先頭にまとめる PR を重ねて 1 本で検証する形に倣う。承認の後のマージはこれまでどおりマージキューに任せる（決定 1） | https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue （2026-12-02） |
| PRD2 | Rust の rollup（bors） | 承認済みの複数の PR を 1 本の rollup の PR にまとめ、1 回の検証で入れる。失敗したら原因の PR を外す | 複数の PR を 1 本の PR にまとめて承認とマージの対象にする形を採る（決定 1）。失敗した PR を自動で外す仕組みは採らない（決定 6） | https://forge.rust-lang.org/release/rollups.html （2026-12-02） |
| PRD3 | release-please | 本番ブランチに入った変更から版上げの PR を組み、その PR のマージでタグを打つ | 変更が先に本番ブランチへ入ることを前提にするので、承認の前に変更を入れない運用には合わない。これまでの組み立てがこの形だった（決定 1） | https://github.com/googleapis/release-please （2026-12-02） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| マージキューが入れた PR の中の PR が間接マージになるか | 検索の語「GitHub pull request automatically marked as merged when commits pushed to base branch manually」 | 文書は別の PR のマージで入った場合を書くが、マージキューの場合を名指ししていない。「未確認のまま残ること」へ書いた |

調べた量: 候補 4 件・取得の試み 4 回。
