# 並列開発計画: レーンの順序を意味の依存だけで決め、字面の衝突をマージの直前に見つけて解く（#5629）

これまで並列開発計画は触る場所（`touches`）の重なりで知らせ・順序・書き込みの拒否を出していたため、p9 では知らせが約 250 件開き、22 本のレーンが順番待ちになった（[要求仕様](./requirements.md)）。この設計では、触る場所を計画から取り除き、レーンの順序を理由付きの `after` だけで決める。あわせて、字面の衝突をマージの直前の 2 か所で `git merge-tree` で見つけ、件数や生成物のファイルは設定のコマンドで作り直して解くようにする。採らなかった案は「決定の記録」に、比べた標準・製品・ライブラリは末尾の「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[requirements.md](./requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

図の赤い枠が、この設計で取り除く部分である。太い枠は、この設計で確かめを足す位置である。

```mermaid
graph TD
  subgraph plan["計画の記録"]
    T["レーンの触る場所<br/>touches・touches_from_design"]
    A["レーンの after"]
  end
  OBS["触る場所の観測<br/>設計の記録・変えたファイル"] --> N["重なりの知らせ<br/>touches_overlap"]
  T --> I13["計画の検査 I13"]
  T --> OBS
  N --> ORD["既定の順序・外す判断<br/>Order・Lift"]
  ORD --> A
  AS["割り当て<br/>after = 終わっていない全レーン"] --> A
  A --> W["実装の手前の待ち"]
  N --> W
  subgraph merge["レーンの PR が main に入るまで"]
    MP["マージのプラン<br/>conflict-check → CI → merge"] --> RQ["リリースのリクエスト"]
    RQ --> CD["まとめたリリースの組み立て<br/>CD が PR を順に git merge"]
    CD -->|衝突| ST["release_stuck<br/>オーガナイザーが直す"]
  end
  style T stroke:#d00,stroke-width:2px
  style OBS stroke:#d00,stroke-width:2px
  style N stroke:#d00,stroke-width:2px
  style I13 stroke:#d00,stroke-width:2px
  style ORD stroke:#d00,stroke-width:2px
  style AS stroke:#d00,stroke-width:2px
  style MP stroke-width:4px
  style CD stroke-width:4px
```

設計に要る今の構造は次のとおりである。

レーンはスプリントや開発ループを順に進め、その 1 つを「行」と呼ぶ。**触る場所は、次の 4 つの所で使われてきた。** 外のオーガナイザーのレーン（[`gate/lane_notice.py`](../../plugins/ndf/src/ndf/progress/gate/lane_notice.py)）も、ファイルで重なりの知らせを書いていた。

| 使う所 | コード |
| --- | --- |
| 計画の検査 I13 | [`lane/rules.py`](../../plugins/ndf/src/ndf/progress/lane/rules.py) の `_touch_errors` |
| 重なりの知らせと既定の順序 | [`plan/touches.py`](../../plugins/ndf/src/ndf/progress/plan/touches.py)・[`plan/run_order.py`](../../plugins/ndf/src/ndf/progress/plan/run_order.py) |
| 実装の手前の待ち | [`lane/waits.py`](../../plugins/ndf/src/ndf/progress/lane/waits.py) の `touches_wait` |
| 待ちが解けた行の `drift` | [`lane/__init__.py`](../../plugins/ndf/src/ndf/progress/lane/__init__.py) が `row_scope` で絞る |

**`after` を書く手と形は、次のとおりである。**

- 割り当ては、空いた時間にやることの一覧からレーンを足す処理である（[`plan/run.py`](../../plugins/ndf/src/ndf/progress/plan/run.py) の `write_assign`）。割り当ては、同じリポジトリの終わっていないレーンをすべて `after` に書いていた。p9 で 31 本の完了を待ったレーン lwatch は、この形で足したレーンである
- `after` は文字列の配列で、理由を書く欄が無かった（[parallel-plan.schema.json](../../plugins/ndf/contracts/workflow/parallel-plan.schema.json)）
- `workflow.merge_files`（[#5298 の設計](../5298/design.md)）は gitignore の書式のパターンの並びである。読むのは I13・既定の順序・外す判断の 3 つだけだった。ファイルを作り直すコマンドは持っていなかった

**レーンの PR が main に入るまでの流れは、次のとおりである。** ユニットの PR はスプリントブランチへ入り、スプリントブランチから main へ出す PR がレーンの PR である。#5231 が見るのは、ユニットの PR とスプリントブランチの間である。

- レーンのスプリントは、工程「Pull Request」のマージのプラン（[`templates/merge.json`](../../plugins/ndf/contracts/templates/merge.json)）で進む。順は `conflict-check`（GitHub の衝突の状態が `DIRTY` か）→ CI → `merge` である。`merge` は、本番の承認を取るリポジトリでリリースのリクエストを書いて待つ
- まとめたリリースの組み立てでは、CD の workflow が `release-steps assemble --prs` で PR を 1 本ずつ `git merge --no-ff` する（[`domains/release/units.py`](../../plugins/ndf/src/ndf/domains/release/units.py)）。衝突すれば組み立てが失敗し、`release_stuck` がオーガナイザーへ開く。p9 の `ratchet.json` の衝突は、まだマージされていない 2 本の PR どうしの衝突で、ここで見つかった
- 手元の Git の設定に左右されない `git merge-tree` の呼び出しと、`ndf ci base-check`・`ndf ci base-sync` は、#5231 が設計した。#5231 は、ユニットの PR の衝突を merge-tree で見つける設計である（ https://github.com/devbasex/ai-plugins/issues/5231 ）。設計は main に入り、実装はまだ無い

## 文脈と制約

- 衝突の検出は、#5231 が設計した merge-tree の呼び出し（`adapters/git_merge.py` の `merge_check`）を使う。あわせて `ndf ci base-check`・`ndf ci base-sync` を使い、別の検出の仕組みを作らない（要求の前提 1）
- 作り直しで解けない衝突は、今の解き方（`base-sync` → 修正担当の `fix-base`）で解く（要求の前提 3）
- 次のものは変えない（要求の「含まない」）。Issue の重なりの検査（I19）・`after` の輪の検査（I21）・ベースブランチの遅れの知らせ・確定仕様化のフェーズの登録したパスの排他・ユニットの触る場所である
- まとめたリリースの組み立ては、入れた PR のファイルをデータとしてだけ扱う。承認の前には実行しない（[`trusted_steps.py`](../../plugins/ndf/src/ndf/domains/release/trusted_steps.py)）
- 承認ゲートの数と置く場所は変えない
- 普及のフェーズの前なので、計画のファイルとコマンドの引数では旧い形を読む互換を持たず、断る。計画の DB に書かれた記録（ジャーナル）は書き換えず、旧い形のまま読む

## 解き方の全体像

この設計では、レーンの順序を理由付きの `after` だけで決め、字面の衝突をマージの直前の 2 か所で見つけて解く。

```mermaid
graph TD
  PL["計画を組む工程<br/>意味の依存の組だけ after と理由を書く"] --> W["実装の手前の待ち<br/>満たしていない after だけ"]
  W --> IM[実装]
  IM --> BC["マージのプランの頭: base-check<br/>スプリントブランチ × main"]
  BC -->|衝突あり| BS["base-sync<br/>作り直しの規則 → 残りは fix-base"]
  BS --> BC
  BC -->|衝突なし| RQ[リリースのリクエスト]
  RQ --> PC["組み立ての前の確かめ<br/>本番の先頭に PR を順に merge-tree"]
  PC -->|重なった PR| CD[CD の組み立て]
  PC -->|本番の先頭と衝突| RT["出し直し（base_conflict）"]
  RT --> BS
  PC -->|先に並べた PR とだけ衝突| NX[次の世代へ先送り]
```

この設計では、次のようにする。

- 計画は触る場所を持たない。計画の検査・耐久ワークフロー・実装の手前の待ちは、ファイル名の重なりを見ない。`after` が無いレーンどうしは、同時に実装へ進む
- `after` の 1 件は、待つ相手（`ref`）と理由（`reason`）の組になる。理由は新しく書くときに必須で、`ndf lanes status` に出る。耐久ワークフローは `after` を足さず、外さない
- レーンのマージのプランは、最初に `ndf ci base-check` でスプリントブランチと main の字面の衝突を確かめる。衝突したファイルがすべて「マージで作り直すファイル」なら、`base-sync` が設定のコマンドで作り直して解き、人にもオーガナイザーにも問わない。ほかの衝突は今の修正担当が解く
- まとめたリリースの組み立ての前に、耐久ワークフローが本番ブランチの先頭へ PR を順に merge-tree で重ねる。重なった PR だけを CD へ渡すので、組み立てが衝突で止まらない。本番の先頭と衝突した PR はレーンへ出し直し、レーンが `base-sync` で解く。先に並べた PR とだけ衝突した PR は、次の世代（次のまとめたリリース）へ先送りする

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| NDF の並列開発計画（`ndf-parallel`） | レーン・`after`・意味の依存・`after` の理由・実装の待ち・まとめたリリースの世代 |
| NDF の CI とテスト（`ndf-ci-test`） | 字面の衝突・衝突の確かめ（`base-check`）・マージで作り直すファイル |

`ndf-ci-test` が供給者、`ndf-parallel` が顧客の関係（顧客 / 供給者）。並列開発計画は、`ndf-ci-test` が提供する merge-tree の確かめと `base-sync` を呼ぶだけで、衝突の判定と解き方を自分で持たない。

### 集約

この設計では、次の 3 つの集約を変える。

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 計画 | オーガナイザーのコマンド（`lanes init`・`set`・`lane add`）、レーンの conductor（`row add`）、耐久ワークフロー（リクエストの開閉・割り当て） | 計画 | レーン・リクエスト | `after`（待つ相手と理由） |
| まとめたリリースの世代 | 耐久ワークフローの組み立ての手（`Assemble`） | 世代 | リリースのリクエスト | 固定した PR の HEAD・確かめの結果（重なった・出し直し・先送り） |
| スプリントのブランチ | マージのプランのステップ（`base-check`・`base-sync`・`fix-base`・`push`） | ブランチ名 | 作業場所 | HEAD・マージ先の HEAD |

### 不変条件

この設計では、次の条件を常に成り立たせる。

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | 計画 | 計画の書き込み（`lanes init`・`set`・`lane add`・`row add`）と行の開始は、触る場所の重なりを理由に断らない。断るのは I19・I21・`after` の先が無いときだけである | 触る場所を読む検査を持たない。計画の形に触る場所の欄を置かない |
| I2 | 計画 | スプリントの行が実装のフェーズの手前で待つ先は、満たしていない `after`（レーンの `after` と後ろの行の `after`）だけである | 待ちの判定（`implementation_wait`）は `after` だけを返す |
| I3 | 計画 | 新しく書く `after` の 1 件ごとに、空白だけでない理由がある | 理由の無い `after` を含む書き込みを断る。断る理由に、どの `after` に理由が無いかを出す |
| I4 | 計画 | 耐久ワークフローは `after` を足さず、外さない。割り当てで足すレーンも `after` を持たない | 耐久ワークフローの手に `after` を書く手を置かない |
| I5 | まとめたリリースの世代 | CD の組み立てへ渡す PR は、本番ブランチの先頭と、同じ世代で先に並べた PR の上へ、字面の衝突なく重なると組み立ての前に確かめたものだけである | 確かめられない PR は、今の照会の失敗と同じく `release_stuck` で知らせ、組み立てを起動しない |
| I6 | スプリントのブランチ | 作り直しの規則でマージを終えてコミットするのは、衝突したファイルがすべて規則に当たり、規則のコマンドがすべて終了コード 0 で終わり、衝突が 1 つも残らないときだけである | 当たらなければ、作業場所の衝突をそのまま修正担当（`fix-base`）へ渡す |
| I7 | 計画 | 旧い記録で開いたままの重なりの知らせは、計画の完了を待たせない | 耐久ワークフローが理由を書いて閉じる |

### ドメインイベント

要求仕様の番号を引き継ぐ。

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | 計画を組み、意味の依存のある組に理由付きの `after` を書いた | オーガナイザーのコマンド | 計画（I3 の検査）・`ndf lanes status` |
| E2 | レーンの行が設計を終えた | レーンの conductor（設計 PR のマージ） | 実装の手前の待ち |
| E3 | 行が実装のフェーズへ入った | 実装の手前の待ち（`after` を満たした） | レーンの conductor |
| E4 | レーンの PR をマージする直前に、マージ先との字面の衝突を調べた | マージのプランの `base-check`・耐久ワークフローの組み立ての前の確かめ | `base-sync`・組み立ての手 |
| E5 | 一覧のファイルを作り直して衝突を解いた | `base-sync` | `push` のステップ |
| E6 | main をマージした後の CI のテストが流れた | CI（変えない） | マージのプラン |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| 計画の形（`parallel-plan.schema.json`・`sprint-plan.schema.json`） | `touches`・`touches_from_design` を除き、`after` の要素を `{"ref", "reason"}` にする（決定 1・2） |
| 計画の規則（`lane/rules.py`・`lane/waits.py`・`lane/types.py`・`lane/fold.py`） | I13・重なりの組・既定の順序・触る場所の待ちを除く。畳み込みは廃止した種類の事象を読み飛ばす（決定 1・8） |
| 計画のコマンド（`plan/__init__.py`・`plan/cli.py`・`plan/cli_parser.py`・`plan/status_view.py`） | `--touches` を除き、`--after <先>=<理由>` を受ける。`ndf lanes status` の `after` に理由を載せる（決定 2） |
| 耐久ワークフロー（`plan/run*.py`） | 観測（`Touches`）・順序（`Order`）・外す（`Lift`）・比較から外す（`Release`）の手を除き、割り当てで `after` を書かない。旧い重なりの知らせを閉じる（決定 1・3・8） |
| 組み立ての前の確かめ（`plan/release_assemble.py`・`plan/release_ports.py`） | 世代の PR を本番の先頭へ順に merge-tree で重ね、重なった・出し直し・先送りに分ける（決定 5） |
| レーンの出し直しの受け口（`gate/release.py`・`templates/parts/steps.json`） | 出し直しの理由が `base_conflict` なら、マージのプランを `base-sync` から流し直す（決定 5） |
| マージのプラン（`templates/merge.json`） | 最初に `base-check` を置く（決定 5） |
| 作り直しの規則（`core/merge_files.py`・`ci_merge_files.py`。どちらも新設） | 設定の規則を読み、衝突したファイルがすべて当たれば、マージ先の側の中身を置いてからコマンドを打ち、マージのコミットを作る（決定 6） |
| `ndf ci base-sync`（#5231 の `ci_base_check.py`） | `git merge` が衝突したら、作り直しの規則を呼ぶ。解けなければ原因 `base_conflict` で `fix-base` へ進む（決定 6） |
| 実装の待ちが解けた行の `drift`（`lane/__init__.py`） | 行の設計の結果の触るファイルで絞る。読めなければ、待つ間に変わったファイルをすべて載せる（決定 4） |
| 外のオーガナイザーのレーン（`gate/lane_notice.py`・`plan/external.py`・`contracts/domains/ndf-files.json`） | ファイルの重なりの知らせと、レーンの欄の `touches` を除く（決定 1） |

## 入出力のコントラクト

仕様記述の別ファイルは置かない。NDF のコマンドの約束は、サブコマンドの `--help`・結果 JSON の共通の形・計画のスキーマに書かれているためである。

| 約束 | 変わること | 互換性 |
| --- | --- | --- |
| 並列開発計画の JSON | `touches`・`touches_from_design` を除く。`after` の要素を `{"ref": "<レーン>[/<行>]", "reason": "<理由>"}` にする。`reason` は空白だけでない文字列で必須 | 旧い形（`touches` を持つ・`after` が文字列）は、スキーマの検査で断る。断る文に、`touches` を消し `after` に理由を添える直し方を出す |
| スプリント実行計画の JSON | 作業の `touches` を除く。作業の `after`（同じスプリント実行計画の作業の名前）は変えない | 同上 |
| `ndf lanes set` | `--touches` を除く。`--after` の値を `<先>=<理由>` にする（`=` の後ろを理由として読む。名前は `=` を含まない）。`--from` のファイルの `after` は計画と同じ形 | 旧い形の値は断る |
| `ndf lanes lane add`・`row add` | 渡すレーンの JSON の `after` は計画と同じ形 | 同上 |
| `ndf lanes status` | レーンの `touches`・`kept_after` を除く。`after` の要素を `{"ref", "reason"}` にする。旧い記録の理由の無い `after` は `reason: null` で出す | 読む側（オーガナイザー）が `after` を文字列として読んでいれば直す |
| リクエストの種類 `touches_overlap` | 新しく開かない | 旧い記録の開いたものは耐久ワークフローが閉じる |
| `.ndf/project.json` の `workflow.merge_files` | 要素を `{"paths": ["<gitignore の書式>", ...], "run": ["<コマンドの語>", ...]}` にする。`run` は作業場所の根で打つ | 文字列の要素は断る。このリポジトリの設定は同じ変更で書き換える |
| 結果 JSON の原因 `base_conflict`（出し直し） | まとめたリリースの出し直し（`returned`）に理由の種類 `base_conflict` と衝突したファイルを足す | 理由の種類の無い出し直しは、今と同じく提示を出し直す |

## 処理の流れ

この設計で要素をまたいで動くのは、マージの直前の 2 か所だけなので、図はその 2 つを描く。構成要素の表のうち、計画の形・計画の規則・計画のコマンド・`drift`・外のオーガナイザーのレーンは、仕組みを取り除くか値の形を変えるだけで要素をまたぐ流れを持たないので、図に描かない。

### マージのプランの頭の確かめと作り直し

```mermaid
graph TD
  S([マージのプランを始める]) --> BC{"base-check<br/>スプリントブランチ × main"}
  BC -->|衝突なし| CC[conflict-check] --> CI[CI] --> MG["merge<br/>リリースのリクエスト"]
  BC -->|衝突あり| BS["base-sync<br/>git merge main"]
  BS -->|衝突なし| PU[push]
  BS -->|衝突あり| RG{"衝突したファイルが<br/>すべて規則に当たるか"}
  RG -->|当たる| RUN["マージ先の側の中身を置き<br/>規則のコマンドを打つ"]
  RUN -->|すべて 0・衝突なし| CM[マージのコミット] --> PU
  RUN -->|失敗・衝突が残る| FB["fix-base<br/>修正担当"]
  RG -->|当たらない| FB
  FB --> PU
  PU --> BC
  BC -->|確かめられない| CC
```

確かめられないとき（Git が 2.41 より古い・取得の失敗など）は、#5231 の決定 6 のとおり記録して進み、GitHub の衝突の状態（`conflict-check`）に任せる。

### 組み立ての前の確かめ

```mermaid
sequenceDiagram
  participant W as 耐久ワークフロー（Assemble）
  participant G as 計画のリポジトリのクローン
  participant L as レーンの承認ゲートの受け口
  participant C as CD の組み立て
  W->>G: 本番ブランチと固定した PR の HEAD を取得
  loop 世代の PR を並びの順に
    W->>G: merge-tree（重ねた結果 × PR の HEAD）
    G-->>W: ツリー / 衝突したファイル / 失敗
  end
  alt 本番の先頭だけでも衝突する PR
    W->>L: returned（base_conflict・衝突したファイル）
    L->>L: マージのプランを base-sync から流し直す
  else 先に並べた PR とだけ衝突する PR
    W->>W: 結果を書かずに次の世代へ残す
  else 確かめられない
    W->>W: release_stuck（組み立てを起動しない）
  end
  W->>C: 重なった PR だけを prs で起動
```

## 決定の記録

### 決定 1: 予測で待たせないため、触る場所を計画の形と耐久ワークフローから取り除く

- 質問: 触る場所（`touches`・`touches_from_design`）を計画から消すか、衝突を解くときの参考情報として残すか（要求の未決 1）
- 選んだ案: 触る場所に関わる次のものを、すべて取り除く。計画・スプリント実行計画の形、`ndf lanes set --touches`、触る場所の観測、I13、重なりの知らせ、既定の順序と外す判断、比較から外す手、計画の記録への `merge_files` の書き込み、外のオーガナイザーの重なりの知らせである。確定仕様化のフェーズの登録したパスの排他が使うパスの照合（`touch_hit`）は残す
- 理由: p9 では知らせ約 250 件がすべて「読んで閉じる」だけで、防げた衝突は 0 件だった。参考情報として残しても読む処理が無い。衝突を解く修正担当は、予測ではなく実際に衝突したファイルを読む
- 採らなかった案: 触る場所を参考情報として計画に残す（読む処理も人も無く、書く手間と記録だけが残る）
- 採らなかった案: I13 だけを残し、知らせと既定の順序を除く（ディレクトリ単位の触る場所では、ほとんどの組が重なると判定され、計画の書き込みが断られ続ける）
- 代償: 同じファイルを大きく変える 2 本のレーンが同時に流れ、マージの直前に衝突を解く手間が増えうる。意味の依存は、計画を組む人が `after` で書く必要がある
- 根拠: Value 2・Value 5「決められた範囲の資源はできるだけ使われる」・Value 13（MVV バージョン 12）

### 決定 2: 順序の理由を計画から読めるよう、`after` を待つ相手と理由の組にし、理由を必須にする

- 質問: `after` に理由をどう持たせるか。理由の無い `after` を断るか（要求の未決 3）
- 選んだ案: `after` の要素を `{"ref", "reason"}` にし、新しく書く `after` は理由を必須にする。CLI は `--after <先>=<理由>` で受ける。旧い記録の理由の無い `after` は読めるが、`ndf lanes status` で `reason: null` と出る
- 理由: 理由を必須にすると、書く人が意味の依存かを毎回言葉にする。重なりを避けるための `after` を理由なしで書き続ける形を止められる。参照と理由が同じ要素にあれば、片方だけを直して食い違うことも無い
- 採らなかった案: 理由を任意にする（理由の無い `after` が書かれ続け、意味の依存か重なりの回避かを後から見分けられない）
- 採らなかった案: 計画に別のキーで参照から理由への表を置く（参照を直して理由を直し忘れる食い違いが起きる）
- 代償: 計画を書く人と `lanes set` を打つ人は、`after` ごとに理由を書く。旧い形の計画のファイルは書き直しが要る
- 根拠: Value 14「判断の理由が残り、語がそろっている」・Value 4（MVV バージョン 12）

### 決定 3: 空いた時間のレーンを並列に流すため、割り当てで `after` を書かない

- 質問: 割り当てで足すレーンに、同じリポジトリの終わっていないレーンをすべて `after` として書き続けるか
- 選んだ案: 割り当てのレーンは `after` を持たない。割り当ては、計画の行で始められるものが無く空きがあるときだけ起きるので、計画のレーンより先には始まらない
- 理由: 一覧の課題とほかのレーンの間に意味の依存があるかは、割り当ての時点で分からない。すべてを `after` にすると、p9 の lwatch のように 31 本の完了を待つ
- 採らなかった案: 終わっていないレーンをすべて `after` に書き続ける（意味の依存でない順序になり、決定 2 の「理由のある `after` だけ」と合わない）
- 代償: 一覧の課題に意味の依存があれば、オーガナイザーが `lanes set --after` で書く
- 根拠: Value 5（MVV バージョン 12）

### 決定 4: 意味の依存で待った行が前提を確かめられるよう、`drift` を設計の結果で絞る

- 質問: 触る場所が無くなった後、実装の待ちが解けた行の `drift`（待つ間に基のブランチで変わったファイル）を何で絞るか
- 選んだ案: 行のスプリントの設計の結果の触るファイル（`core/design_results.py` で読む）で絞る。読めなければ、待つ間に変わったファイルをすべて載せる
- 理由: 待つのは意味の依存がある組だけになるので、待ちが解けた行は、先の変更が自分の設計の前提を変えたかを確かめる必要がある。設計の結果は行が自分で持つ値で、計画に写さずに読める
- 採らなかった案: `drift` をやめる（先の変更が前提を変えても気づかずに実装へ進む）
- 採らなかった案: 常に変わったファイルをすべて載せる（設計の結果を読める行でも、関係の無いファイルの確認に時間を使う）
- 代償: 設計の結果を持たないモードの行では、変わったファイルがすべて出て確認の量が増える
- 根拠: Value 13・Value 2（MVV バージョン 12）

### 決定 5: レーンの PR を止めずにマージできるよう、衝突をマージのプランの頭と組み立ての前の 2 か所で確かめる

- 質問: マージの直前の検出を、レーンの PR と main の間にどう当てるか（要求の未決 2）
- 選んだ案: 2 か所で確かめる。1 つ目は、レーンのマージのプランの最初のステップに `ndf ci base-check`（スプリントブランチ × main）を置き、衝突なら `base-sync` へ進める。2 つ目は、耐久ワークフローがまとめたリリースの組み立てを起動する前に、本番の先頭へ世代の PR を並びの順に merge-tree で重ねる。本番の先頭と衝突する PR は `returned`（理由の種類 `base_conflict`）でレーンへ出し直し、レーンはマージのプランを `base-sync` から流し直す。先に並べた PR とだけ衝突する PR は、結果を書かずに次の世代へ残す
- 理由: レーンの PR は CD の組み立てで main に入るので、組み立ての直前が本当の「マージの直前」である。まだ main に入っていない PR どうしの衝突（p9 の `ratchet.json`）は、レーンの側の確かめでは見えない。先送りした PR は、先の PR が main に入った後の世代で本番の先頭との衝突として見つかり、レーンが解く
- 採らなかった案: #5231 のマージの直後の一巡を main へ広げる（レーンの PR は `ndf ci merge` でなく CD で main に入るので、一巡が起きない）
- 採らなかった案: CD の組み立ての中で衝突を直す（入れた PR のファイルを承認の前に実行しない約束に反する。CD には修正担当がいない）
- 採らなかった案: GitHub の衝突の状態（`conflict-check`）だけで確かめる（まだマージされていない PR どうしの衝突が見えない）
- 代償: 先送りした PR は 1 世代遅れてリリースされ、その世代のリリース承認をもう 1 回通る。組み立ての前に、計画のリポジトリのクローンで PR の HEAD を取得する時間が増える
- 作り方: ライブラリやサービスを使う
- 比べた候補: STD1 / PRD1 / PRD2 / LIB1 / LIB2
- 根拠: Value 1「ワークフロー上の課題（再起動・告知・確認）で、利用者に操作を求めない」・Value 3・Value 5（MVV バージョン 12）

### 決定 6: 件数と生成物の衝突を問わずに解くため、作り直しの規則を `workflow.merge_files` に置き、`base-sync` が解く

- 質問: どのファイルをどのコマンドで作り直すかを、どこに持ち、だれが打つか（要求の前提 2）
- 選んだ案: `workflow.merge_files` の要素を `{"paths", "run"}` の規則にする。`ndf ci base-sync` の `git merge` が衝突したら、衝突したファイルがすべてどれかの規則の `paths` に当たるかを見る。当たれば、そのファイルにマージ先（main）の側の中身を置き、当たった規則の `run` を設定の順に 1 回ずつ打つ。コマンドがすべて 0 で終わり衝突が残らなければ、追跡済みのファイルの変更を含めてマージのコミットを作る。1 つでも当たらなければ、規則を打たずに修正担当へ渡す
- 理由: 作り直すファイルとコマンドはプロジェクトごとに違う。このリポジトリでは、`ratchet.json` と `commands.md` を `ndf check --write-spec` で、用語集の文書を `ndf records glossary render` で作る。マージ先の側の中身を置いてから打てば、衝突のマーカーを読めないコマンドでも動く。`base-sync` はユニットとスプリントの両方が使う部品なので、1 か所で両方に効く
- 採らなかった案: Git のマージドライバ（`.gitattributes`）で解く（クローンごとに `git config` の登録が要り、登録の無いクローンでは黙って働かない。用語集の取り込みの決定 2 と同じ理由。 [ndf-glossary-merge.md](../../docs/specifications/ndf-glossary-merge.md) ）
- 採らなかった案: 作り直しのコマンドを NDF に組み込む（ファイルとコマンドがプロジェクトごとに違い、ほかのリポジトリで使えない）
- 採らなかった案: パターンだけの一覧を残し、作り直しを修正担当に任せる（読む処理が無くなった値を持ち続け、作り直しのたびに修正担当を起動する）
- 代償: 手で書くファイル（このリポジトリの `parallel.md`・`children.json` など）は規則に載せられず、衝突すれば修正担当が解く
- 作り方: 自前で作る
- 比べた候補: STD2 / LIB1
- 根拠: Value 3「判断の要らない手順は仕組みが進める」・Value 4（MVV バージョン 12）。STD2

### 決定 7: 同じ部品を 2 つ作らないため、マージの直前の部分は #5231 の実装の後に実装する

- 質問: #5231 の実装が無い間に、この課題のマージの直前の部分をどう実装するか（要求の未決 2）
- 選んだ案: 触る場所を取り除く部分と `after` の理由の部分を先に実装する。マージの直前の確かめと作り直しの部分は、#5231 の `merge_check`・`ndf ci base-check`・`ndf ci base-sync` が main に入った後に実装する。この順序は実装計画の単位の依存に書く
- 理由: #5231 の部品を待たずに merge-tree の呼び出しを作ると、同じ責務の部品が 2 つになる（要求の前提 1）
- 採らなかった案: この課題で merge-tree の呼び出しを先に作り、#5231 が後で寄せる（寄せるまで 2 つの部品が並び、片方だけが直る）
- 代償: #5231 の実装が遅れると、受け入れ条件 8・9 の部分のリリースも遅れる
- 根拠: Value 11「重複と冗長が無い」（MVV バージョン 12）

### 決定 8: 動いている計画を壊さないため、旧い記録は書き換えずに読み飛ばし、開いた重なりの知らせだけ閉じる

- 質問: 計画の DB に既に書かれた触る場所の事象（`touches_found` など）と、開いたままの重なりの知らせをどう扱うか
- 選んだ案: 記録は書き換えない。畳み込みは、廃止した種類の事象（`touches_found`・`touches_retry`・`touches_compared`・`merge_files_set` と、既定の順序の組の記録）を読み飛ばす。レーンの行の `touches` の値も読まない。開いたままの重なりの知らせは、耐久ワークフローが「重なりの知らせを廃止した（#5629）」の理由で閉じる
- 理由: 記録はジャーナルで、書き換えると再開と調べ直しの元が変わる。開いた知らせを残すと、計画は回答の無いリクエストを待ち続け、完了しない
- 採らなかった案: 移行のコマンドで記録から廃止した事象を消す（ジャーナルを書き換え、動いている計画の再開に影響する）
- 代償: 畳み込みに、廃止した種類の名前の並びが残る
- 根拠: Value 3「版上げ・再起動・セッションの入れ替えをまたいでも、進行中の作業と人の回答は失われず、止まった所から続く」（MVV バージョン 12）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。並列開発計画・スプリント実行計画の形と、マージのプランを使うすべてのリポジトリが当たる
- **プロジェクトごとに違うもの**: 作り直すファイルとコマンドは設定（`.ndf/project.json` の `workflow.merge_files`）で受ける。`after` と理由は計画のファイルとコマンドの引数で受ける
- **当たるモード**: 並列開発計画で流すすべてのモードのスプリントと開発ループ。マージのプランの `base-check` と `base-sync` の作り直しは、計画の外のスプリントとユニットにも効く

壊れうる箇所と扱い:

| 箇所 | 起きうること | 扱い |
| --- | --- | --- |
| 動いている計画（p9 など） | NDF のバージョンを上げた後、旧い計画の `after` が文字列のまま残る | 決定 2 のとおり `reason: null` で読む。書き直すときだけ理由を求める |
| 旧い形の計画のファイル | `lanes init` が断る | 断る文に直し方を出す。手順書（`parallel-plan.md`・`sprint-plan.md`）の例を同じ変更で直す |
| 同じファイルを大きく変える 2 本のレーン | 同時に流れ、後のレーンが衝突を解く | マージの直前の確かめが見つけ、作り直しか修正担当が解く（決定 1 の代償） |
| 先送りした PR | 1 世代遅れてリリースされる | 決定 5 の代償。`ndf lanes status` のリクエストに残るので、オーガナイザーが見える |
| 作り直しのコマンドが別のファイルも書き換える | マージのコミットに意図しない変更が入る | 追跡済みのファイルの変更だけを含める。続く CI がその結果を確かめる |
| #5231 の実装 | 同じ `ci_base_check.py`・`merge.json`・`steps.json` を触る | 決定 7 のとおり #5231 の後に実装する |
| 確定仕様（[ndf-parallel-touches-observation.md](../../docs/specifications/ndf-parallel-touches-observation.md) など） | 取り除いた仕組みを書いたまま残る | 工程「確定仕様化」で直す |

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 並列開発計画でレーンを流し、main へまとめたリリースで入れる | レーンは `after` が無ければ同時に実装へ進む。件数や生成物のファイルの衝突は設定のコマンドで作り直す | 無し |
| モバイルアプリ | ストアへの提出など手で届ける経路で、組み立ての対象でない設定 | マージのプランの頭の確かめと作り直しは働く。組み立ての前の確かめは働かず、今の手順のままオーガナイザーが進める | 無し |
| 業務文書だけ | バージョン番号を持たず、生成物のファイルを持たないことが多い | `workflow.merge_files` を書かなければ作り直しは起きず、衝突は修正担当が解く | 無し |

### このリポジトリだけの事情

| 値 | 置く所 | 持つ Issue |
| --- | --- | --- |
| `ratchet.json`・`commands.md`・`ndf-settings.md` を `ndf check --write-spec` で、用語集の文書を `ndf records glossary render` で作り直す規則 | `.ndf/project.json` の `workflow.merge_files` | #5629 |

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| 意味の依存 | 片方のレーンの変更が、もう片方の作るインターフェースや決定を前提にすること。大きな改名・移動の後でないと作業が無駄になることも含む。`after` はこの依存がある組だけに書く | 追加（`ndf-parallel`） |
| after の理由 | `after` の 1 件に添える、意味の依存の中身の文。新しく書く `after` には必須で、`ndf lanes status` に出る | 追加（`ndf-parallel`） |
| 実装の待ち | スプリントの行が実装のフェーズの最初の工程の手前で、レーンの `after` と、その行に当たる後ろの行の `after` を満たすまで止まっている状態 | 意味の変更（`ndf-parallel`） |
| 字面の衝突 | `git merge` で、両側がファイルの同じ箇所を変えて自動で合わせられないこと。字面は合わさるがテストが落ちる振る舞いの衝突と区別する | 追加（`ndf-ci-test`） |
| マージで作り直すファイル | 字面の衝突をしたら、設定のコマンドで作り直して解くファイル。`.ndf/project.json` の `workflow.merge_files` に、パスのパターンとコマンドの組で書く | 追加（`ndf-ci-test`） |
| 重なりの知らせ | 同じ時間帯に動く 2 本のレーンの触る場所か変えたファイルが重なったことを、オーガナイザーへ伝えたリクエスト。#5629 で開かなくなり、旧い記録で開いたものは耐久ワークフローが閉じる | 意味の変更（`ndf-parallel`。廃止することを書く。語は工程「確定仕様化」で用語集から消す） |
| 変えたファイル | ユニットの PR の差分に現れたファイル。重なりの知らせのために耐久ワークフローが拾っていた。#5629 で拾わなくなる | 意味の変更（`ndf-parallel`。廃止することを書く。語は工程「確定仕様化」で用語集から消す） |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 受け入れ条件 1 | 同じファイルを触る 2 本のレーンの計画を流し、設計の後も PR を作った後も、計画のリクエストに `touches_overlap` が無い | 観測の手か知らせを書く処理を残す |
| 受け入れ条件 2・I2 | 同じファイルを触る 2 本のレーンで `after` が無ければ、どちらの行も実装の待ちに入らず同時に実装を始める | 待ちの判定に触る場所の待ちを残す |
| 受け入れ条件 3・I1 | 同じパスを持つ 2 本の計画を `lanes init`・`set`・`lane add`・`row add` で書き、行を始めても断られない | I13 の検査を残す |
| 受け入れ条件 4・I4 | 耐久ワークフローの手の並びに `after` を書く手が無く、割り当てで足したレーンの `after` が空である | 既定の順序の手か、割り当ての `after` を残す |
| 受け入れ条件 5・I3 | 理由付きの `after` を書くと `ndf lanes status` に理由が出る。理由の無い `after` の書き込みは断られ、どの `after` かが出る | 理由を検査しない・`status` に理由を出さない |
| 受け入れ条件 6・I2 | 理由付きの `after` を書いた組は、後の行が先の行の終わりまで実装の待ちに入る | `after` の判定を外す |
| 受け入れ条件 7 | レビューする人が `parallel-plan.md` を読んで確かめる（手動。要求の検証手段のとおり） | — |
| 受け入れ条件 8 | スプリントブランチと main が字面の衝突をする作業場所で、マージのプランが `base-check` の後に `base-sync` へ進み、止まらない | `base-check` を置かない・衝突を `ok` と読む |
| 受け入れ条件 8・I5 | 本番の先頭とだけ衝突する PR は出し直し（`base_conflict`）になり、先に並べた PR とだけ衝突する PR は次の世代へ残り、残りの PR だけで組み立てを起動する | 確かめをせずに全 PR を渡す・先送りを出し直しと取り違える |
| 受け入れ条件 9・I6 | 衝突したファイルがすべて規則に当たるとき、規則のコマンドが打たれ、修正担当を起動せずにマージのコミットができる | 規則に当たらないファイルが混じっても規則で解く・コマンドの失敗でもコミットする |
| 受け入れ条件 10 | I19 と I21 に当たる計画が、今と同じ理由で断られる | I13 と一緒に I19・I21 の検査を外す |
| 受け入れ条件 11 | ベースブランチの遅れの知らせの判定が、今と同じ入力で同じ結果になる | 観測の手と一緒に遅れの判定を外す |
| I7 | 旧い記録で開いた `touches_overlap` が、次の読み直しで理由付きで閉じ、計画が完了できる | 閉じる処理を置かない |
| 決定 8 | 廃止した種類の事象を含む旧い計画の記録を畳み込んでも失敗しない | 畳み込みが知らない種類で止まる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5629 | 実装する | — | `plugins/ndf/src/ndf/progress/lane/rules.py`、`plugins/ndf/src/ndf/progress/lane/waits.py`、`plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/lane/fold.py`、`plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/src/ndf/progress/lane/machine.py`、`plugins/ndf/src/ndf/progress/lane/lift.py`（削除）、`plugins/ndf/src/ndf/progress/lane/merge_files.py`（移す）、`plugins/ndf/src/ndf/core/merge_files.py`（新設）、`plugins/ndf/src/ndf/ci_merge_files.py`（新設）、`plugins/ndf/src/ndf/ci_base_check.py`、`plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/plan/cli_parser.py`、`plugins/ndf/src/ndf/progress/plan/run.py`、`plugins/ndf/src/ndf/progress/plan/run_decide.py`、`plugins/ndf/src/ndf/progress/plan/run_acts.py`、`plugins/ndf/src/ndf/progress/plan/run_snapshot.py`、`plugins/ndf/src/ndf/progress/plan/run_state.py`、`plugins/ndf/src/ndf/progress/plan/run_order.py`（削除）、`plugins/ndf/src/ndf/progress/plan/run_merged.py`、`plugins/ndf/src/ndf/progress/plan/status_view.py`、`plugins/ndf/src/ndf/progress/plan/external.py`、`plugins/ndf/src/ndf/progress/plan/touches.py`（削除）、`plugins/ndf/src/ndf/progress/plan/touches_decide.py`（削除）、`plugins/ndf/src/ndf/progress/plan/touches_peers.py`（削除）、`plugins/ndf/src/ndf/progress/plan/merge_sync.py`（削除）、`plugins/ndf/src/ndf/progress/plan/release_assemble.py`、`plugins/ndf/src/ndf/progress/plan/release_ports.py`、`plugins/ndf/src/ndf/progress/gate/lane_notice.py`、`plugins/ndf/src/ndf/progress/gate/release.py`、`plugins/ndf/src/ndf/progress/store.py`、`plugins/ndf/src/ndf/contracts/limits.py`、`plugins/ndf/contracts/workflow/parallel-plan.schema.json`、`plugins/ndf/contracts/workflow/sprint-plan.schema.json`、`plugins/ndf/contracts/workflow/progress.json`、`plugins/ndf/contracts/schemas/io/lanes.result.schema.json`、`plugins/ndf/contracts/schemas/io/lanes.args.schema.json`、`plugins/ndf/contracts/schemas/limits.schema.json`、`plugins/ndf/contracts/limits/parallel-run.touches.json`（削除）、`plugins/ndf/contracts/schemas/ndf-settings/project.schema.json`、`plugins/ndf/contracts/schemas/project-workflow.schema.json`、`plugins/ndf/skills/development-workflow/schemas/project.schema.json`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/templates/merge.json`、`plugins/ndf/contracts/templates/parts/steps.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/skills/development-workflow/references/parallel-checks.md`、`plugins/ndf/skills/development-workflow/references/parallel-cross-repo.md`、`plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md`、`plugins/ndf/skills/issue-plan-strategy/references/sprint-plan.md`、`plugins/ndf/skills/progress-tracking/SKILL.md`、`.ndf/project.json`、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_lane_order.py`、`plugins/ndf/tests/progress/test_lane_scope.py`、`plugins/ndf/tests/progress/test_lane_lift_same_repo.py`（削除）、`plugins/ndf/tests/progress/test_lane_fold_dispatch.py`、`plugins/ndf/tests/progress/test_lane_machine_read_indexed.py`、`plugins/ndf/tests/progress/test_merge_files.py`、`plugins/ndf/tests/progress/merge_files_this_repo.json`、`plugins/ndf/tests/progress/test_plan_touches.py`（削除）、`plugins/ndf/tests/progress/test_plan_touches_retry.py`（削除）、`plugins/ndf/tests/progress/test_plan_touches_scan.py`（削除）、`plugins/ndf/tests/progress/test_plan_run_order.py`（削除）、`plugins/ndf/tests/progress/test_plan.py`、`plugins/ndf/tests/progress/test_plan_assign.py`、`plugins/ndf/tests/progress/test_plan_set.py`、`plugins/ndf/tests/progress/test_plan_lane_add.py`、`plugins/ndf/tests/progress/test_plan_change_prelude.py`、`plugins/ndf/tests/progress/test_plan_external.py`、`plugins/ndf/tests/progress/test_plan_held_status.py`、`plugins/ndf/tests/progress/test_plan_progress_events.py`、`plugins/ndf/tests/progress/test_plan_release_assemble.py`、`plugins/ndf/tests/progress/test_plan_run_release.py`、`plugins/ndf/tests/progress/test_run_hold.py`、`plugins/ndf/tests/progress/gate/test_gate_design_record.py`、`plugins/ndf/tests/support/plan_decls.py`、`plugins/ndf/tests/support/sprint_fixture.py`、`plugins/ndf/tests/adapters/test_ci_merge_files.py`（新設）、`plugins/ndf/tests/progress/test_plan_release_precheck.py`（新設）、`plugins/ndf/tests/progress/test_plan_after_reason.py`（新設） |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| `ndf check --write-spec` の作り直しの結果 | マージ先の側の `ratchet.json` を置いてから打ったとき、両側の変更を合わせた件数が両側の基準より多いと、基準を上げられずに失敗する。どれだけの頻度で起きるかは、実装の後に最初に流す並列開発計画で分かる。失敗したときは決定 6 のとおり修正担当が解く |
| 先送りの回数 | 同じ PR が何世代続けて先送りになりうるかは未測定。リリース後に最初に流す並列開発計画の `ndf lanes status` のリクエストで分かる |
| 組み立ての前の取得の時間 | 世代の PR の HEAD をクローンへ取得する時間は未測定。実装の後のテストと、リリース後の計画の実行で分かる |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | 字面の衝突の検出と、生成物のファイルのマージの解き方に Git の仕様がある |
| 主要な製品 | 調べる | まとめてマージする製品が、衝突した変更をどう外して残りを進めるかを比べる |
| ライブラリとサービス | 調べる | merge-tree を Git のコマンドで打つか、ライブラリで行うかを決める |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | `git merge-tree --write-tree` | 索引と作業ツリーを触らずにマージを行う。衝突なしは終了コード 0、衝突は 1、それ以外の失敗は 0 と 1 以外 | 組み立ての前の確かめを、作業ツリーを持たないクローンで行う。終了コードで衝突と失敗を分ける（決定 5） | https://git-scm.com/docs/git-merge-tree （2026-12-11） |
| STD2 | gitattributes のマージドライバ | マージドライバは `.gitattributes` で指し、定義は `$GIT_DIR/config` か `$HOME/.gitconfig` に書く | 定義がクローンごとの設定に置かれるため、作り直しの規則をドライバにしない（決定 6） | https://git-scm.com/docs/gitattributes （2026-12-11） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | GitHub merge queue | マージ要件を満たさなくなった PR や、キューのチェックが落ちた PR をキューから外す | 衝突した PR だけを外して残りを進める形を採る（決定 5） | https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/incorporating-changes-from-a-pull-request/merging-a-pull-request-with-a-merge-queue （2026-12-11） |
| PRD2 | GitLab merge trains | 先の変更と合わせられない変更や衝突のある変更を列から外し、残りの変更で続ける | 先に並べた PR と衝突する PR を外して、残りで組み立てる形を採る（決定 5） | https://docs.gitlab.com/ci/pipelines/merge_trains/ （2026-12-11） |
| PRD3 | Zuul の Cross-Project Dependencies | 変更の間の依存を、コミットか PR の本文の `Depends-On:` で人が明示する。一方向の依存の DAG として扱う | 順序はファイルから推さず、人が明示した依存だけで決める形に倣う（決定 2） | https://zuul-ci.org/docs/zuul/latest/gating.html （2026-12-11） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | Git（`merge-tree`） | 2.53.0（手元） | GPLv2 | 未確認 | 無し | 満たす。#5231 の部品がこれを使う | `git --version`（2026-12-11） |
| LIB2 | pygit2（libgit2 の Python バインディング） | 1.21.0 | GPLv2 with linking exception | 2026-11-04 | 無し | 満たすが、依存が 1 つ増え、Git の CLI と振る舞いが揃う保証が無い | https://pypi.org/pypi/pygit2/json （2026-12-11） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| GitHub merge queue の管理の文書 | https://docs.github.com/en/repositories/configuring-branches-and-merge-queues/configuring-pull-request-merges/managing-a-merge-queue | HTTP 404。PR を merge queue へ入れる側の文書（PRD1 の出典）で代えた |
| Git 2.53.0 のリリースの日付 | 試していない | LIB1 は手元のバージョンの確かめだけに使った |

調べた量: 候補 7 件・取得の試み 10 回。
