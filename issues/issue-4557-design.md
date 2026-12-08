# 設計承認ゲート: 結果と承認資料が設計 PR を持ち、MVV 判定をその PR と head で照合する（#4557）

NDF 11.0.39 では、設計承認ゲートの結果に設計 PR の番号が入らず、承認資料の MVV 判定の欄が「#None」になり、工程「設計」も自動で終われなかった（[要求仕様](./issue-4557-requirements.md)）。この設計では、原因が NDF 11.0.44 の [PR #4595](https://github.com/devbasex/ai-plugins/pull/4595) で取り除かれたことを今のコードとテストで確かめ、コードを変えずにスプリントの PR でこの課題を閉じる。受け入れ条件 2 を確かめる既存のテストのうち 2 件（`test_gate_mvv_lines.py` と `test_gate_present.py`）は、まだ実行していない。この設計では、2 件が通ったことを確かめるまで、受け入れ条件 2 を確認待ちとして扱う。テストを足す案と、直す仕組みを作り直す案を採らなかった理由は、決定 1 にある。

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
| 1. 結果に PR の番号と URL が入る | どのステップの出力にも `design_pr` が無ければ、作業のステップの結果の `items` から補う。作業のステップとは、種類が `work` のステップ（工程の成果物を作るステップ。レビュー・記録・マージのステップは含まない）で、工程「設計」では設計書を書いて PR を作るステップ `design` がこれに当たる。その `items` に PR が 1 つだけあれば、その PR の番号で補う（[stages.py](../plugins/ndf/src/ndf/progress/stages.py) の `step_outputs`）。承認ゲートの質問は文脈の `design_pr` を読む（[gate/asking.py](../plugins/ndf/src/ndf/progress/gate/asking.py) の `question`） | `test_the_design_gate_question_carries_the_pr_of_the_plan_items`・`test_the_design_pr_is_filled_only_from_the_work_step_items`・`test_an_explicit_design_pr_wins_over_the_filled_one` |
| 2. MVV 判定の欄がその PR と head で組まれる | 承認資料の MVV 判定の欄は、質問の PR と head を `mvv_lines` に渡して組む（[gate/asking.py](../plugins/ndf/src/ndf/progress/gate/asking.py) の `material`）。質問が PR を持てば「#None」にならない | 次の 3 つの振る舞いを、別々のテストが縛る（下の表） |
| 3. 回答の後の `ndf progress next` が「文脈のキー design_pr が無い」で失敗しない | 補った PR が工程の出力になり、承認の回答の記録にも入る（[gate/answering.py](../plugins/ndf/src/ndf/progress/gate/answering.py) の `_confirmed_pr`） | `test_the_design_stage_finishes_with_the_design_pr_of_the_plan_items`・`test_an_approval_bound_to_the_design_pr_is_not_undone` |

受け入れ条件 2 は、次の 3 つの振る舞いに分かれる。質問が PR を持つことだけでは、承認資料が別の head の判定を載せないことまでは確かめられない。

| 振る舞い | 確かめるテスト |
| --- | --- |
| 承認ゲートの質問が、設計 PR の番号と URL を持つ | `test_gate_design_pr.py` の `test_the_design_gate_question_carries_the_pr_of_the_plan_items` |
| `mvv_lines` が、判定の PR・head と質問の PR・head を突き合わせ、違えば判定を載せずに「判定はまだ無い」と書く（別の head・別の PR・PR か head が読めない場合） | `test_gate_mvv_lines.py` の `test_the_mvv_lines_match_the_verdict_to_the_question_and_carry_no_citation`（`older-head`・`other-pr`・`other-pr-other-head`・`no-pr`・`no-head-read` の場合） |
| `material` が質問の PR と head を `mvv_lines` へ渡し、判定の後に push されて head が変わると、新しい head の資料に前の head の判定を載せない | `test_gate_present.py` の `test_the_plan_material_carries_the_verdict_of_the_head_it_was_made_for` |

2026-12-07 に次のコマンドを打ち、`test_gate_design_pr.py` の 12 件が通った。結果は `12 passed, 1 warning in 38.94s` である。`test_gate_mvv_lines.py` と `test_gate_present.py` の上の 2 件は、この日に打っていない。

```bash
uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress/gate/test_gate_design_pr.py -q
```

### 確かめた結果

| 日付 | コミット | テストのファイル | 結果 |
| --- | --- | --- | --- |
| 2026-12-07 | 7c143e01e | `test_gate_design_pr.py` | `12 passed, 1 warning in 38.94s` |

`test_gate_mvv_lines.py` と `test_gate_present.py` の行は、下の「解き方の全体像」の手順 2 で追記する。

## 文脈と制約

- リリース承認ゲートの PR の扱いは含まない（要求仕様の「対象範囲」）
- 受け入れ条件が今のバージョンで満たされていれば、直す仕組みを作り直さない（要求仕様の「対象範囲」の「含まない」）
- 課題は実装の PR を持たずに、スプリントの PR で閉じる。設計の結果の扱いは `閉じる` である（[設計の結果の書き方](../plugins/ndf/skills/design/references/design-writing.md)）

## 解き方の全体像

この設計では、コードもテストも変えない。受け入れ条件 1 と 3 は、上の表のとおり今のコードが満たし、2026-12-07 に打った既存のテストが縛っている。受け入れ条件 2 は、`test_gate_design_pr.py` に加え、今ある `test_gate_mvv_lines.py` と `test_gate_present.py` のテストが縛っている。この 2 件は 2026-12-07 には打っていないので、受け入れ条件 2 は今は確認待ちである。

この設計では、この課題が済んだと扱うのを、2 件を実行して通ったことを証跡で確かめた後にする。スプリントの PR の CI には頼らない。これまでの CI（`.github/workflows/pytest.yml`）は、文書のファイルだけの PR と merge group で全体のテストを省ける。また、文書の差分に対応するテストの設定（`.ndf/project.json` の `docs_tests`）に、この課題の文書は無い。そのため、スプリントの PR の変更の種類によっては、2 件が実行されないまま必須のチェックが通る。

この設計では、確かめを次の手順で行う。

1. スプリントの PR をマージする前に、conductor が次のコマンドで、対象の 2 つのテストをテスト名で指定して実行する。スプリントの PR の変更の種類によらず実行する。`-v` を付けるのは、パラメーターのケースごとの合否を出力に出すためである

   ```bash
   uv run --frozen --project . --all-extras pytest -v \
     "plugins/ndf/tests/progress/gate/test_gate_mvv_lines.py::test_the_mvv_lines_match_the_verdict_to_the_question_and_carry_no_citation" \
     "plugins/ndf/tests/progress/gate/test_gate_present.py::test_the_plan_material_carries_the_verdict_of_the_head_it_was_made_for"
   echo "exit=$?"
   ```

2. 次の 4 つを、この設計書の「確かめた結果」に追記してコミットする。この追記が証跡である
   - 実行した日付とコミットの SHA
   - pytest の終了コード
   - `PASSED` と出たテストの名前とパラメーターのケースの一覧。`test_gate_mvv_lines.py` のテストは `CASES` の全ケース（受け入れ条件 2 が見る `older-head`・`other-pr`・`other-pr-other-head`・`no-pr`・`no-head-read` を含む）、`test_gate_present.py` のテストは `private` の `True`・`False` の 2 ケースである
   - 結果の行（`N passed`）
3. スプリントの完了判定は、次の 2 つがそろうときだけ、この課題を閉じる課題として通す。そろわなければ、スプリントの PR の本文の「閉じる課題」からこの課題を外し、確認待ちのまま残す
   - pytest の終了コードが 0 である。収集のエラーや、指定したテストが見つからない場合は 0 にならない
   - 手順 2 の一覧に、2 つのテストとそのパラメーターのケースがすべて `PASSED` で載っている。失敗の件数が 0 件というだけでは通さない。テストが収集されずに 0 件のまま終わることがあるためである

この設計では、この課題をスプリントの PR のマージで閉じる。上の手順 3 により、2 つのテストが未実行・未収集か、落ちたままで課題が閉じることは無い。

この設計では、2 件のどちらかが落ちたときは、設計の結果の扱いを「閉じる」から「実装する」へ改め、落ちた振る舞いを直す設計を足す。末尾の「設計の結果」の表の「扱い」の列は、課題の閉じ方を表す。`閉じる` は、実装の PR を持たずにスプリントの PR で閉じることである。

この設計では、リリースの後に、次に設計承認ゲートを通るスプリントで conductor が手動で確かめる（要求仕様の「検証手段」）。見るのは、次の 2 つが成り立つかである。

- 承認ゲートの結果の `pr`・`pr_url` と、承認資料の MVV 判定の欄に、設計 PR の番号が入る
- 承認資料の MVV 判定の欄の「判定した PR・head」が、質問の PR と head と同じである。判定の後に push されたときは、前の head の判定を載せず「判定はまだ無い」と書く

```mermaid
graph TD
    A[今のコードとテストで<br/>受け入れ条件を確かめた] --> B[設計の結果を<br/>閉じる にする]
    B --> C[スプリントの PR で閉じる]
    C --> D[次の設計承認ゲートで<br/>手動確認する]
```

## 決定の記録

### 決定 1: 直っている不具合に作業を足さないよう、コードを変えずに確かめた結果で閉じる

- 質問: 受け入れ条件を今のコードが満たしているとき、実装の作業を残すか
- 選んだ案: 実装の作業を残さず、設計の結果の扱いを `閉じる` にする。確かめた根拠は、上の「今の姿」の表と、テストを打った結果である。受け入れ条件 2 の未実行の 2 件は、上の「解き方の全体像」の手順で名指しで実行し、結果を証跡に残してから済んだと扱う
- 理由: 3 つの受け入れ条件は、それぞれ既存のテストが縛っており、壊せば落ちる。同じことを確かめるテストを足すと、同じ契約を 2 か所で確かめることになる。一方で、打っていないテストを根拠に済んだとは記録しない。そのため受け入れ条件 2 は確認待ちとし、閉じるのを 2 件の実行と成功の証跡がそろった後に限る。スプリントの PR の CI は、文書だけの差分では全体のテストを省けるので、証跡にしない
- 採らなかった案: 承認資料の MVV 判定の欄が「#None」を書かないことだけを確かめるテストを足す（質問が PR を持つことは既存のテストが縛っている。欄は質問の PR をそのまま使うので、同じ契約を重ねて確かめることになる）
- 採らなかった案: 設計 PR を工程の出力へ渡す仕組みを作り直す（例: PR を作るステップに出力 `design_pr` を必ず書かせる）。報告の原因は PR #4595 の補い（`step_outputs`）で取り除かれ、受け入れ条件は今のコードで満たされている。作り直すと、直っている振る舞いを変えるだけで、要求仕様の「対象範囲」の「含まない」にも当たる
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
| 2 | 質問の PR と head が承認資料の MVV 判定の欄に渡り、判定の PR・head と突き合わされる（既存の 3 つのテスト。上の「今の姿」の 2 つ目の表） | 質問が PR を持たないように壊すと `test_gate_design_pr.py` が落ちる。`mvv_lines` の照合を外すと `test_gate_mvv_lines.py` が、`material` が別の head を渡すと `test_gate_present.py` が落ちる |
| 3 | 工程「設計」が補った `design_pr` を出力に持って終わる（既存のテスト。上の表） | 補った PR を工程の出力に入れないと落ちる |

## どこを変えるか

詳細設計は別ファイルにせず、このセクションに畳んだ（新設する関数 0、シグネチャを変える関数 0）。この設計はコードもテストも変えないので、変えるファイルは無い。下の「設計の結果」の触るファイルも「—」で、両者は一致する。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4557 | 閉じる | — | — |

## この文書で使う語

この文書では、次の語をこの意味で使う。

| 語 | 意味 |
| --- | --- |
| conductor | スプリントの工程を `ndf progress next` などで進める、進行役の AI |
| MVV 判定 | 設計がプロジェクト MVV に合うかを AI が判定した結果。承認資料の「MVV 判定」の欄に、判定した PR と head とともに載る |
| MVV・Value <番号> | このリポジトリのプロジェクト MVV（[.ndf/mvv.md](../.ndf/mvv.md)。Mission・Vision・Value をまとめた判断の基準）の「Value」の節の <番号> 番目の項目。1 つの項目は複数の箇条を持ち、根拠にはその中の該当する箇条を引く |
| スプリントの PR | スプリントの作業をまとめてマージ先へ出す PR。このリポジトリでは `main` から切って `main` へ出し、マージキューでマージする。設計の結果の表に挙げた課題は、この PR の本文の「閉じる課題」のセクションに載り、マージで閉じる |
| モード | スプリントの進め方の種類（`standard`・`legacy-refactor`・`light`・`operation`・`documentation`）。どの工程と承認ゲートを通るかがモードで決まる |

## 外部の調査

省く: 既存のコードとテストで受け入れ条件を満たすことを確かめるだけで、形を決める外部の判断が必要ない
