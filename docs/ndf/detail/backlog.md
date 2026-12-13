---
covers:
  - "plugins/ndf/src/ndf/domains/backlog/**"
  - "plugins/ndf/src/ndf/domains/records/**"
  - "plugins/ndf/skills/backlog-refinement/**"
  - "plugins/ndf/skills/estimate/**"
  - "plugins/ndf/skills/out-of-scope/**"
  - "plugins/ndf/skills/retrospective/**"
  - "plugins/ndf/tests/domains/records/**"
  - "plugins/ndf/tests/domains/backlog/conftest.py"
---

# Issue の棚卸しと作業の記録

溜まった Issue を今の状態に合わせ、着手の順位を付け直し、やらないものと解消したものを閉じる。あわせて、作業を振り返るための記録（使用量・引き継ぎ・MVV の判断）を残す。何のために作るかは [要求定義書](../requirements.md) の「12. Issue の棚卸しと作業の記録」にある。

## 構成と責務

### Skill

| Skill | 持つもの |
| --- | --- |
| `backlog-refinement` | 棚卸しの手順。対象を選ぶ → Issue ごとに調べる → 全体で区分を決める → 順位を出す → 反映する。深さは 3 つ（差分・見直し・大整理） |
| `estimate` | AI が作業したときの費用を、似た過去の実行から見積もる手順 |
| `out-of-scope` | 今の変更の外で見つけた不具合や改善を、その場で Issue にする手順と本文の形 |
| `retrospective` | リリースの後に進め方を見直し、起票し損ねたものを拾う手順 |

### `ndf issues`（`domains/backlog/`）

| モジュール | 責務 |
| --- | --- |
| `collect` | 候補の Issue を、入った経路（手で渡した・持ち越し・コミットの件名・差分のパスや識別子・親が閉じた・マイルストーンが無い・見積が無いなど）ごとに集める |
| `model` | 見積の型と採点（WSJF）。遅延のコストを大きさで割って順位の値にする |
| `rank_decide`・`selection_decide`・`estimates_decide` | マイルストーンごとの並び、上限で切る境界と持ち越し、見積の採り方 |
| `actions_decide`・`actions` | 判定（直す・やらない・要判断など）を Issue へ書く決まりと、書く処理 |
| `settle_decide`・`settle` | 解消した Issue を、証拠を確かめてから閉じる |
| `table_decide`・`tables` | 順位の表をマイルストーンの説明へ書く |
| `due_decide`・`depth` | 見直しと大整理を起動するかの判定と、1 回の秒の上限 |
| `reparent` | Issue の親の付け替えと戻し |
| `issues_gh`・`issues_redmine` | GitHub の Issue と Redmine のチケットを同じ形で読み書きする |
| `state` | 状態のファイル（記録・前の状態）の保存先 |

名前が `_decide` で終わるモジュールは判断だけを持ち、ファイルも通信も使わない。

### `ndf records`・`ndf models`（`domains/records/`）

| まとまり | モジュール | 持つもの |
| --- | --- | --- |
| 使用量 | `usage_decide`・`usage`・`models_cli`・`experiments`・`allocation_decide` | AI の応答ごとの使用量のログ、期間ごとの集計、起動するモデルの選び方と効果の集計 |
| 引き継ぎ | `handoff_decide`・`handoff` | 会話を切り替えるときの引き継ぎ文書の大きさと、書いたパスの実在の確かめ |
| MVV | `mvv_decide`・`mvv_material_decide`・`mvv`・`mvv_gate` | 承認済みの MVV の読み出し、改訂の兆候、承認ゲートの直前の判定 |
| 用語集 | `glossary_decide`・`glossary` | 用語集の文書の生成と、廃止した語の確かめ |
| 11 系の工程の記録 | `reading*`・`design_check*`・`screen_mock*`・`spec*`・`close_*`・`cleanup_stage`・`preflight*`・`requirements_cmd`・`issues_*` | 読み手役の記録、設計の検査、画面モック、確定仕様化、リリースの Issue を閉じる処理、`issues/` の文書の移行と削除 |

最後のまとまりは、[会話で進める開発の工程](legacy-workflow.md) だけが使う。その工程と一緒に消す。ただし `spec` の用語の出所の付け替え（`relink_glossary`）は、[自動開発](run.md#文書を書き直す工程) の工程「文書」が Issue の下書きを消すときにも使うので、工程を消すときは付け替えだけを残す。消す下書きを出所にしている語を、本文にその語を含む文書へ移す処理で、行き先を 1 つに決められなければ何も書かずに失敗する。

## 主な流れ

### 棚卸し

```mermaid
flowchart LR
    C["ndf issues candidates<br/>候補を集める"] --> I["AI が Issue ごとに調べ<br/>見積と判定を書く"]
    I --> R["ndf issues rank<br/>順位を出す"]
    R --> A["ndf issues apply<br/>反映する"]
    S["ndf issues settle<br/>証拠を確かめて閉じる"]
```

1. `candidates` が、前の棚卸しの後の差分と持ち越しから候補を集める。上限を超えた分は次へ持ち越す
2. AI が Issue ごとに本文と今のコードを比べ、見積（4 つの段階と根拠の 1 行）と判定を JSON に書く
3. `rank` が見積から順位を出し、マイルストーンに収まる境界と、前倒しと後ろ倒しの候補を返す
4. `apply` が判定・起票・マイルストーンの移動・親の付け替えを書き、順位の表をマイルストーンの説明へ置く

見直しは持ち越しが溜まったときに、大整理は見直しを決めた回数走らせた後に起動する（`due`）。どちらも秒の上限で打ち切り、残りを次へ持ち越す。

### 解消した Issue を閉じる

`settle` は 1 行に 1 つの証拠を受け、GitHub で確かめてから閉じる。証拠は 3 種類で、直してテストを足した PR（`improved`）、該当するコードが消えたコミット（`removed`）、直った後に再現しなかった記録（`not_reproduced`）である。確かめた証拠を Issue のコメントに書いてから閉じる。

### 使用量の記録

サブエージェントが止まるたびに、SubagentStop の hook が使用量を 1 行書く（端末からは `ndf records usage stop` で同じ処理を呼べる）。`claude -p` の起動も同じログに書く。`ndf records usage report` と `ndf models report` が、JST の日付の期間で合計を出す。

## 異常系

| 起きたこと | 扱い |
| --- | --- |
| 判定を作った後に、Issue が人の手で書き換わった | 書かずに飛ばし、結果に載せる |
| 「やらない」を承認なしで渡された | 書かずに承認待ちとして返す |
| 反映の途中で 1 件が失敗した | 残りを続ける。済んだものは記録に残し、実行し直しても 2 度書かない |
| 閉じる証拠を確かめられない | 閉じずに理由を返し、`stopped`（`refused`）にする |
| 親を付け替える前の状態を書けない | 1 件も付け替えない |
| 順位の表がマイルストーンの説明の長さを超える | 表の行を半分ずつ減らして書き直す |
| 使用量のログを書けない | hook を落とさず、標準エラーに 1 行出して続ける |

## 決めたことと理由

- **判定は AI、書き込みはプログラムにする。** 本文とコードを読んで判断するのは AI にしかできない。書き込みをプログラムに寄せると、実行し直しても 2 度書かず、書いた内容を記録で追える
- **閉じるには証拠を求める。** PR の本文の `Closes` だけで閉じると、直っていない Issue も閉じる。テスト・消えたコード・再現しない記録のどれかを GitHub で確かめられたときだけ閉じる
- **順位は式で出す。** AI に並べさせると、呼ぶたびに順位が変わる。AI は Issue ごとの見積だけを返し、並びは同じ入力から同じに出る
- **状態の保存先はメインディレクトリに置く。** どの作業場所から打っても同じ記録を読み、マシンを起動し直しても消えない
- **MVV の改訂と棚卸しの設定の変更は、別の質問で問わない。** 振り返りや棚卸しで改訂の兆候やずれを見つけたら、案を Pull Request で届け、承認ゲートで人が見る。どちらも戻せる変更で、人へ聞く操作（戻せないもの）に当たらないためである。ブランチ戦略の設定とのずれは、棚卸しと振り返りの範囲の外なので案として報告し、自分では書き換えない
- **Redmine も同じ流れで扱う。** 読み書きの関数を同じ形にそろえ、対応先の無い操作は理由を付けて報告に出す
- **11 系の工程の記録は、工程と一緒に消す。** 12.0.0 の `ndf run` は承認・読み手役・Issue ごとの文書を持たず、記録は `.ndf/run/dbos.sqlite`（DBOS の耐久ワークフローの記録）だけである（[自動開発](run.md)）。用語の出所の付け替えだけは、`ndf run` も同じ処理を使う。2 つ作ると、用語集の形を変えたときに片方だけが古くなるためである
