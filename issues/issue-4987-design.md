# 設計 PR のレビュー: 設計の検査の直しの後の再レビューが、直したバージョンを読んで「レビューした対象」を返す（#4987）

これまで、設計 PR のレビューで設計の検査の指摘を直した後の再レビューが、レビューした対象を空で返し、工程「ドキュメントレビュー」が `approval_stale` で失敗していた（[要求仕様](./issue-4987-requirements.md)）。この設計では、テンプレート `design-pr-review` で、直したコミットを PR へ push してから再レビューする順に並べ替える。あわせて、再レビューがレビューした対象を返せないときは、前のステップの値で補わずに、返せなかった理由を載せて止める。採らなかった形は決定の記録に、外部の調査は末尾にある。

## 今の姿

要求仕様書（[issue-4987-requirements.md](./issue-4987-requirements.md)。要求の正本）が、2026-11-30 の事象と根本原因を示している。根本原因は、再レビューが push より前に動き、PR の head が直す前のままであることである。

```mermaid
graph TD
    A[review<br/>reviewed を返す] --> B{設計の検査}
    B -->|落ちる| C[検査の直し<br/>手元でコミット]
    C --> D[review-fixed<br/>PR の head は直す前]
    D -->|reviewed が null| B
    B -->|通る| E[push]
    E --> F[工程が reviewed を読む<br/>null なら approval_stale]
```

- テンプレート `design-pr-review`（[design-pr-review.json](../plugins/ndf/contracts/templates/design-pr-review.json)）のステップは、次の順に並ぶ
  - `review` → `design-check` →（落ちれば）`design-check-repeat` → `design-check-fix` → `review-fixed` → `design-check` → … → `push`
- cross-review の `--follow-base` の起動は、起動の時点で、対象の PR の head がレビューするブランチの先頭と同じかを確かめる。確かめられなければ `outputs.reviewed` を `null` にする（[cli_args.py](../plugins/ndf/src/ndf/domains/crossreview/cli_args.py) の `--follow-base` の説明）
- プランの結果の `outputs` は、ステップの `outputs` を後のステップの値が勝つ形で重ねる（[runner.py](../plugins/ndf/src/ndf/core/plan/runner.py)）。`review-fixed` の `null` が `review` の値を上書きする
- 工程の側は、結果に `outputs.reviewed` が無いか `null` なら `approval_stale` で止める。止める処理は [plan_runs.py](../plugins/ndf/src/ndf/progress/plan_runs.py) の `require_reviewed` である。止まり方は正しく、問題は `null` が返ることである

## 文脈と制約

- 工程「設計」のプラン（テンプレート `design`）の再レビューは変えない（`--follow-base` を使わず、同じ事象が起きない。要求仕様の「対象範囲」）
- cross-review の収束の判定とラウンドの数え方は変えない（要求仕様の「対象範囲」）
- 設計の検査が指摘を出さないときは、最初のレビューのレビューした対象がそのまま承認の対象になる（受け入れ条件 4）
- レビューした対象を返せないときに、前のステップの値で承認の対象を補わない（受け入れ条件 3）

## 解き方の全体像

この設計では、設計の検査の直しをコミットした後、まず設計の検査を通す。通ったら PR へ push し、push したバージョンを再レビューする。再レビューは PR の head と手元の先頭が同じ状態で起動する。そのため、直したコミットを head に持つレビューした対象を返す。再レビューの後は設計の検査へ戻り、通れば最後の push（送るものが無ければ何もしない）で終わる。再レビューが `null` を返したときは、今と同じく `require_reviewed` が `approval_stale` で止める。この設計では、その停止の理由に、再レビューの起動が返した理由を載せる。

```mermaid
graph TD
    A[review] --> B{設計の検査}
    B -->|落ちる| C[検査の直し<br/>手元でコミット]
    C --> D{設計の検査}
    D -->|通る| E[push-fixed<br/>直したコミットを PR へ]
    D -->|落ちる| C
    E --> F[review-fixed<br/>直した head を読む]
    F --> B
    B -->|通る| G[push で終える]
```

## 処理の流れ

テンプレート `design-pr-review` のステップを、次の並びにする。`{"use": ...}` は共通のステップの定義（[parts/steps.json](../plugins/ndf/contracts/templates/parts/steps.json)）を使うことを表す。

| 順 | ステップ | 次へ |
| --- | --- | --- |
| 1 | `review`（今のまま） | 2。`incomplete` でも 2 |
| 2 | `design-check` | 通れば 8、落ちれば 3 |
| 3 | `design-check-repeat` | 4 |
| 4 | `design-check-fix` | 5 |
| 5 | `design-check-fixed`（設計の検査。`design-check` と同じ起動） | 通れば 6、落ちれば 3 |
| 6 | `push-fixed`（共通の `push`） | 成功なら 7、拒まれたら `fix-push-fixed` → 5 |
| 7 | `review-fixed`（`--follow-base`） | 2 |
| 8 | `push`（今のまま） | 終わり。拒まれたら `fix-push` → 2 |

## 決定の記録

### 決定 1: 再レビューが直した head を読めるよう、push の後に再レビューする順へ並べ替える

- 質問: 再レビューが PR の head と手元の先頭の一致を確かめられるようにするには、ステップの順を変えるか、読む対象を変えるか
- 選んだ案: 設計の検査の直しの後に、設計の検査を通してから push し、その後に再レビューする（上の「処理の流れ」）
- 理由: `--follow-base` が PR の head と手元の先頭の一致を求めるのは、相手役が読んだ head を承認の対象として返すためである。push の後に起動すれば、この確かめを緩めずに一致が成り立つ。push の前に設計の検査を通すのは、テンプレートの決まりを保つためである。決まりは「push へ向かう分岐はすべて手前の検査を通る」である
- 採らなかった案: 再レビューの起動から `--follow-base` を外し、手元の先頭を読ませる（レビューした対象を返さなくなり、承認の対象が決まらない）
- 採らなかった案: 再レビューの起動の中で、手元の先頭を PR へ push してからレビューさせる（cross-review の起動の責務に push が増える。設計の検査を通さない push の経路もできる）
- 代償: 設計の検査の直しのたびに push と CI の起動が 1 回増える
- 根拠: Value 7「不具合は、現象が出た場所ではなく根本原因の場所で直され、形を変えて戻ってこない」（MVV バージョン 11）

### 決定 2: 承認の対象を取り違えないよう、再レビューが返せなかった理由を停止の理由に載せ、前の値で補わない

- 質問: 再レビューがレビューした対象を返せなかったとき（push の後に別の push が入ったなど）、どう止めるか
- 選んだ案: 今と同じく `require_reviewed` が `approval_stale` で止める。停止の理由には、再レビューの起動の理由を添える（例: PR の head が手元の先頭と違う）。理由はプランの結果の `warnings` か `cause` にある。最初の `review` の値で補わない
- 理由: 最初の `review` の値は直す前の head を指す。補うと、承認する人が直す前の設計を承認することになる（目的の 2 つ目に反する）。止め方は今の仕組みのままで、足すのは理由の文だけである
- 採らなかった案: 再レビューが `null` を返したら、最初の `review` の値を使って進める（直す前の head を承認の対象にしてしまう）
- 代償: 再レビューの起動が理由を出さない形で `null` を返したときは、今と同じ文だけが載る
- 根拠: Value 13「確かめたことだけが済んだとされる」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く（NDF の工程の動き）
- **プロジェクトごとに違うもの**: 無し
- **当たるモード**: `standard`・`legacy-refactor`（工程「ドキュメントレビュー」の `design-pr-review` を通るモード）

壊れうる箇所と扱い:

- push が増えるので、承認ゲートの前の CI（ステップ `docs-ci`）が待つ head は、最後に push した head になる。`docs-ci` はレビューした head とマージ先を突き合わせる。そのため、`docs-ci` が待つ head は再レビューした head と一致する
- 同じスプリントの #4912（[issue-4912-design.md](./issue-4912-design.md)）は、共通の `push` のステップが送る参照を 2 つにする。増やす `push-fixed` も共通の `push` を使うので、そのまま当たる。2 つの課題は同じテンプレートのファイルを触るので、実装は 1 本ずつ流れる
- 同じスプリントの #4431（[issue-4431-design.md](./issue-4431-design.md)）は、`findings.json` で変更要求の指摘を cross-review へ渡す。再レビューのステップも今と同じく `{{findings}}` を受ける。そのため、並べ替えで指摘が渡らなくなることは無い

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | 設計の検査が落ちて直した後、再レビューのステップより前に push のステップが流れ、再レビューの結果の `outputs.reviewed.head` が直したコミットを指す | push を再レビューの後ろへ戻すと落ちる |
| 2 | 受け入れ条件 1 の流れのプランの結果で、工程「ドキュメントレビュー」が `approval_stale` にならずに次のステップへ進む | 再レビューが `null` を返す形に戻すと落ちる |
| 3 | 再レビューが `null` と理由を返したとき、工程が `approval_stale` で止まり、停止の理由に再レビューの理由が載る。最初の `review` の値は承認の対象にならない | 最初の値で補う・理由を載せないと落ちる |
| 4 | 設計の検査が指摘を出さないとき、最初の `review` の `outputs.reviewed` が承認の対象になる（既存のテスト 8 件。`test_a_design_pr_review_without_the_reviewed_target_stops_as_approval_stale` を含む） | 検査が通る経路にも再レビューを足すと落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4987 | 実装する | — | `plugins/ndf/contracts/templates/design-pr-review.json`、`plugins/ndf/src/ndf/progress/plan_runs.py`、`plugins/ndf/src/ndf/domains/crossreview/cli.py`、`plugins/ndf/tests/progress/test_sprint_templates.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 2026-11-30 の `null` を選んだ箇所 | 再レビューの起動の中で、何が `null` を選んだか（PR の head の不一致か、ラウンドを回さずに終えたか）を記録から確かめていない（要求仕様の「今の姿」）。決定 1 は不一致の経路を無くし、決定 2 はほかの経路でも理由を載せて止めるので、受け入れ条件 1〜3 は原因によらず確かめられる |
| `null` の理由の出所 | cross-review が `reviewed` を `null` にするとき、理由を結果のどの欄（`warnings`・`cause`）に出すかを確かめていない。詳細設計で cross-review の結果を読み、出していなければ出す箇所を決める |

## この文書で使う語

この文書では、次の語をこの意味で使う。

| 語 | 意味 |
| --- | --- |
| レビューした対象 | cross-review を `--follow-base` で起動したときの結果の `outputs.reviewed`。相手役の全員が読んだ PR・head・比較元（`{repo, pr, head, base}`）。決まらなければ `null` |
| 設計の検査 | `ndf records design check`。設計書の「人へ残す判断」の行に番号があるかなどを確かめる |
| 再レビュー | テンプレート `design-pr-review` のステップ `review-fixed`。設計の検査の直しの後に、直したバージョンを cross-review でレビューし直す |
| 承認の対象 | 工程「ドキュメントレビュー」が、ステップ `design-pr-review` の結果の `outputs.reviewed` から決める、承認ゲートで承認する PR と head |

## 外部の調査

省く: テンプレートのステップの並びを変える、プロジェクトの中の取り決めだけで形が決まる変更である
