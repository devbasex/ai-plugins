# 設計承認ゲート: 結果と承認資料が設計 PR を持ち、MVV 判定をその PR と head で照らす（#4557）

NDF 11.0.39 では、設計承認ゲートの結果に設計 PR の番号が入らず、承認資料の MVV 判定の欄が「#None」になり、工程「設計」も自動で終われなかった（[要求仕様](./issue-4557-requirements.md)）。この設計では、原因が NDF 11.0.44 の PR #4595（ https://github.com/devbasex/ai-plugins/pull/4595 ）で取り除かれたことを今のコードとテストで確かめ、コードを変えずにスプリントの PR でこの課題を閉じる。直す仕組みを作り直す案を採らなかった理由は決定の記録にある。

## 今の姿

要求仕様書（[issue-4557-requirements.md](./issue-4557-requirements.md)。要求の正本）が、事象と、報告の時点の根本原因を示している。根本原因は、工程「設計」のどのステップも出力 `design_pr` を書かなかったことである。2026-12-07 の main（NDF 11.3.5、7c143e01e）では、次の 3 か所がその原因を取り除いている。

```mermaid
graph TD
    A[PR を作るステップ<br/>結果の items に PR] --> B[step_outputs が<br/>design_pr を補う]
    B --> C[承認ゲートの質問<br/>PR と head を持つ]
    C --> D[承認資料の MVV 判定<br/>その PR と head で突き合わせる]
    C --> E[回答の記録にも PR が入る]
```

| 受け入れ条件 | 今のコード | 確かめるテスト |
| --- | --- | --- |
| 1. 結果に PR の番号と URL が入る | どのステップの出力にも `design_pr` が無ければ、作業のステップの結果の `items` の PR（番号が 1 つに決まるときだけ）で補う（[stages.py](../plugins/ndf/src/ndf/progress/stages.py) の `step_outputs`）。承認ゲートの質問は文脈の `design_pr` を読む（[gate/asking.py](../plugins/ndf/src/ndf/progress/gate/asking.py) の `question`） | `test_the_design_gate_question_carries_the_pr_of_the_plan_items`・`test_the_design_pr_is_filled_only_from_the_work_step_items`・`test_an_explicit_design_pr_wins_over_the_filled_one` |
| 2. MVV 判定の欄がその PR と head で組まれる | 承認資料の MVV 判定の欄は、質問の PR と head を `mvv_lines` に渡して組む（[gate/asking.py](../plugins/ndf/src/ndf/progress/gate/asking.py) の `material`）。質問が PR を持てば「#None」にならない | `test_the_design_gate_question_carries_the_pr_of_the_plan_items` |
| 3. 回答の後の `ndf progress next` が「文脈のキー design_pr が無い」で失敗しない | 補った PR が工程の出力になり、承認の回答の記録にも入る（[gate/answering.py](../plugins/ndf/src/ndf/progress/gate/answering.py) の `_confirmed_pr`） | `test_the_design_stage_finishes_with_the_design_pr_of_the_plan_items`・`test_an_approval_bound_to_the_design_pr_is_not_undone` |

2026-12-07 に次のコマンドを打ち、12 件が通った（`12 passed, 1 warning in 38.94s`）。

```bash
uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress/gate/test_gate_design_pr.py -q
```

## 文脈と制約

- リリース承認ゲートの PR の扱いは含まない（要求仕様の「対象範囲」）
- 受け入れ条件が今のバージョンで満たされていれば、直す仕組みを作り直さない（要求仕様の「対象範囲」の「含まない」）
- 課題は実装の PR を持たずに、スプリントの PR で閉じる。設計の結果の扱いは `閉じる` である（[設計の結果の書き方](../plugins/ndf/skills/design/references/design-writing.md)）

## 解き方の全体像

この設計では、コードもテストも変えない。受け入れ条件の 3 つは、上の表のとおり今のコードが満たし、既存のテスト 12 件が縛っている。設計の結果の扱いを「閉じる」にし、スプリントの PR がこの課題を閉じる。リリースの後は、次に設計承認ゲートを通るスプリントで conductor が手動で確かめる（要求仕様の「検証手段」）。見るのは、承認ゲートの結果の `pr`・`pr_url` と承認資料の MVV 判定の欄に、設計 PR の番号が入ることである。

```mermaid
graph TD
    A[今のコードとテストで<br/>受け入れ条件を確かめた] --> B[設計の結果を<br/>閉じる にする]
    B --> C[スプリントの PR で閉じる]
    C --> D[次の設計承認ゲートで<br/>手動確認する]
```

## 決定の記録

### 決定 1: 直っている不具合に作業を足さないよう、コードを変えずに確かめた結果で閉じる

- 質問: 受け入れ条件を今のコードが満たしているとき、実装の作業を残すか
- 選んだ案: 実装の作業を残さず、設計の結果の扱いを `閉じる` にする。確かめた根拠は、上の「今の姿」の表と、テストを打った結果である
- 理由: 3 つの受け入れ条件は、それぞれ既存のテストが縛っており、壊せば落ちる。同じことを確かめるテストを足すと、同じ契約を 2 か所で確かめることになる
- 採らなかった案: 承認資料の MVV 判定の欄が「#None」を書かないことだけを確かめるテストを足す（質問が PR を持つことは既存のテストが縛っている。欄は質問の PR をそのまま使うので、同じ契約を重ねて確かめることになる）
- 代償: 承認資料の文面そのものを確かめるテストは置かない。文面の誤りは手動確認で見る
- 根拠: Value 11「同じことを確かめるテストが重ならず、テストは振る舞いの契約を 1 か所で確かめる」・Value 13「確かめたことだけが済んだとされる」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 変更が無いので、利用先のリポジトリにも新しい影響は無い
- **プロジェクトごとに違うもの**: 無し
- **当たるモード**: 設計承認ゲートを持つモード（`standard`・`legacy-refactor`・`documentation`）。確かめの対象である

壊れうる箇所と扱い:

- 同じスプリントの #4912（[issue-4912-design.md](./issue-4912-design.md)）は設計 PR の head のブランチを変える。`design_pr` は PR の番号で持ち、ブランチ名に依らない。そのため、この課題の受け入れ条件には影響しない。#4912 の実装で `test_gate_design_pr.py` が落ちれば、その実装の側で直す

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | 作業のステップの結果の `items` に PR が 1 つあれば、承認ゲートの質問がその PR を持つ（既存のテスト。上の表） | `step_outputs` の補いを外すと落ちる |
| 2 | 質問の PR が承認資料の MVV 判定の欄に渡る（既存のテスト。上の表） | 質問が PR を持たないように壊すと落ちる |
| 3 | 工程「設計」が補った `design_pr` を出力に持って終わる（既存のテスト。上の表） | 補った PR を工程の出力に入れないと落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4557 | 閉じる | — | — |

## 外部の調査

省く: 既存のコードとテストで受け入れ条件を満たすことを確かめるだけで、形を決める外部の判断が必要ない
