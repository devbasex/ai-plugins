# 設計 PR のレビュー: 設計の検査の直しの後の再レビューが、直したバージョンを読んで「レビューした対象」を返す（#4987）

元の Issue: https://github.com/devbasex/ai-plugins/issues/4987

## 何が起きたか

2026-11-30、NDF 11.0.60 で PR #4955（ https://github.com/devbasex/ai-plugins/pull/4955 ）のスプリントの設計 PR をレビューしていた。cross-review が収束した後に、設計の検査（設計書の「人へ残す判断」の行に番号があるかなどを確かめる `ndf records design check`）が 1 件の指摘を出した。worker がそれを直してコミットした。続いて、手順のステップ `review-fixed` が、直したバージョンを cross-review でレビューし直した。ところが再レビューは「レビューした対象」（`outputs.reviewed`）を空（`null`）で返し、工程「ドキュメントレビュー」は承認の対象が決まらないとして失敗した（`approval_stale`）。

困ったのは conductor と承認する人である。レビューは収束していたのに、`ndf progress retry` でレビューを最初からやり直す必要があり、1 回の流れに約 50 分かかった。

## 種類

不具合。設計 PR のレビューは、直したバージョンをレビューし直してから検査へ戻り、レビューした対象を返すことを約束している。テンプレート `design-pr-review` の説明が「直したバージョンをレビューし直してから検査へ戻る」と述べている。この要求では、手順をその説明のとおりに動くようにする。

## 今の姿

`standard`・`legacy-refactor` のモードの設計 PR のレビュー（工程「ドキュメントレビュー」のステップ `design-pr-review`）は、テンプレート `design-pr-review`（`plugins/ndf/contracts/templates/design-pr-review.json`）のプランで動く。ステップの順は次のとおりである。

| 順 | ステップ | すること |
| --- | --- | --- |
| 1 | `review` | cross-review を `--follow-base` で起動し、レビューした対象（リポジトリ・PR・head・比較元）を `outputs.reviewed` に返す |
| 2 | `design-check` | 設計の検査。落ちれば 3 へ、通れば 6 へ |
| 3〜4 | `design-check-repeat` → `design-check-fix` | 同じ原因を数え、worker が直してコミットする（push はしない） |
| 5 | `review-fixed` | 直したバージョンを cross-review で `--follow-base` でレビューし直し、2 へ戻る |
| 6 | `push` | 作業場所のコミットを PR へ push する |

cross-review の `--follow-base` の起動は、起動時に対象の PR の head がレビューするブランチの先頭と同じと確かめられなければ、`outputs.reviewed` を `null` にする（`plugins/ndf/src/ndf/domains/crossreview/cli_args.py` の説明）。工程の側は、このステップの結果に `outputs.reviewed` が無いか `null` なら、`approval_stale` で止める（`plugins/ndf/src/ndf/progress/plan_runs.py` の `require_reviewed`）。

**根本原因は、5 の再レビューが 6 の push より前に動くことだとみられる。** 4 の worker が直したコミットは手元にしか無く、PR の head は直す前のままなので、再レビューは PR の head と手元の先頭が同じと確かめられず、`null` を返す。プランの結果の `outputs.reviewed` は後のステップの値で上書きされるので、1 で返した値も失われる。この順は 2026-12-07 の main（NDF 11.3.5）でも変わっていない。再レビューの起動の中で何が `null` を選んだかは、記録からは確かめていない。

## 事象

NDF 11.0.60、2026-11-30、工程の進行の記録（記録の場所は末尾の原文にある）では、次の順に進んだ。

1. ステップ `review`（`ndf cross-review run --follow-base`）は収束し、`outputs.reviewed` の head は `bb38436b9` だった
2. `design-check` が `check_failed` になり、`design-check-repeat` → `design-check-fix` の worker が 1 件を直してコミットした（未 push）
3. 直しの後の `review-fixed` が `outputs.reviewed: null` を返した。残した作業を載せる欄（`gaps`）も空だった
4. プランの `outputs.reviewed` が `null` で上書きされ、工程が `approval_stale`「設計の PR のレビューの結果に、レビューした対象（outputs.reviewed）が無い」で失敗した

## 期待する結果

設計の検査の直しをコミットした後の再レビューは、直したバージョンを読んで `outputs.reviewed` を返す。返せないときは、その理由を示して止まる。

## 再現手順

設計 PR のレビューで、cross-review が収束した後に設計の検査が指摘を出す状態を作る（例: 設計書の「人へ残す判断」の表に番号の無い行を残す）。1 回観測しただけで、再現の確認はしていない。

## 環境

NDF 11.0.60、Claude Code、Linux（2026-11-30）。今の姿の確かめは 2026-12-07 の main（NDF 11.3.5、7c143e01e）で行った。

## なぜ困るか

レビューが収束し、設計の検査の指摘も直したのに、工程が失敗する。conductor か人が `ndf progress retry` でレビューを最初からやり直す必要があり、#4955 では 1 回の流れに約 50 分かかった。設計の検査が指摘を出すたびに同じことが起きうるので、設計承認ゲートへ着くまでの時間とレビューの費用がその分増える。

## 目的

- 設計の検査の指摘を直した後も、工程が人の手を借りずに設計承認ゲートへ進むようにすることです（収束したレビューを最初からやり直さずに済むため）
- 承認の対象（レビューした head）が、直した後のバージョンを指すようにすることです（承認する人が、直した後の設計を承認できるため）

## 対象範囲

含む:
- テンプレート `design-pr-review` の、設計の検査の直しの後の再レビューが返すレビューした対象
- 再レビューがレビューした対象を返せないときの止まり方

含まない:
- 工程「設計」のプラン（テンプレート `design`）の再レビュー。こちらは `--follow-base` を使わず、レビューした対象を返さないため、同じ現象が起きない
- cross-review の収束の判定とラウンドの数え方

## 受け入れ条件

- [ ] 1. 設計 PR のレビューで、設計の検査の直しをコミットした後の再レビューの結果の `outputs.reviewed` が `null` でなく、その `head` が直したコミットを指す
- [ ] 2. 受け入れ条件 1 の後、工程「ドキュメントレビュー」が `approval_stale` で失敗せずに次のステップへ進む
- [ ] 3. 再レビューがレビューした対象を返せないときは、工程が止まり、停止の理由に返せなかった理由（例: PR の head が手元の先頭と違う）が載る。前のステップの値で承認の対象を補わない
- [ ] 4. 設計の検査が指摘を出さないときは、今と同じく最初のレビューの `outputs.reviewed` がそのまま承認の対象になる（退行しない）
      前提の確認: `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress/test_sprint_templates.py -q -k "design_pr_review"` → 8 件が通る。レビューした対象が無いときに `approval_stale` で止まるテスト（`test_a_design_pr_review_without_the_reviewed_target_stops_as_approval_stale`）を含む（2026-12-07、NDF 11.3.5）

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わらない |
| 重さ | 報告された実行では、設計の検査で指摘された箇所を直した後に工程が失敗した。レビューを最初からやり直す必要があり、1 回の流れに約 50 分かかった。回避として `ndf progress retry` を打った |
| データ | 変わらない |
| 既存の振る舞い | 設計の検査の直しの後の、再レビューと push の順か、再レビューが読む対象のどちらかが変わる。どちらにするかは設計で決める（設計書は決定 1 で順を変える案を選んだ） |

## ドメインイベント

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | 設計 PR のレビューが収束した | ステップ `review` | 終わり切らなくても設計の検査へ進む（今の動き。この要求では変えない） | — |
| E2 | 設計の検査が指摘を出した | ステップ `design-check` | 指摘が無ければ push へ進む（受け入れ条件 4） | E1 |
| E3 | 指摘を直してコミットした | ステップ `design-check-fix` の worker | 直せなければ工程が止まる | E2 |
| E4 | 直したバージョンをレビューし直した | ステップ `review-fixed` | レビューした対象を返せなければ、理由を示して止まる（受け入れ条件 3） | E3 |
| E5 | 承認の対象が決まった | 工程がレビューの結果を読んだ | 対象が無ければ `approval_stale` で止まる | E4 |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress/test_sprint_templates.py -q` |
| 静的解析・型検査 | `bash scripts/check-lint.sh` |
| 手動確認 | 変更の後に設計の検査が指摘を出したスプリントで、conductor が、工程が `approval_stale` で失敗せずに設計承認ゲートへ進んだことを見る |

## 起票者の推定

| # | 条件 | 推定の根拠 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | `review-fixed` が読めない原因は、直しのコミットを push する前に PR の head を読むステップの順である | Issue の本文「起票者の推定」（プランのステップの並び `design-check-fix` → `review-fixed` → `design-check` → `push`。コードでは未確認） | 採る。2026-12-07 に、テンプレートの順と cross-review の `--follow-base` が head の一致を確かめられないときに `null` を返すことを確かめた。直し方（順を変えるか、読む対象を変えるか）は設計で決める |

## この文書で使う語

| 語 | 意味 |
| --- | --- |
| conductor | スプリントの工程を進める進行役の AI。工程が止まったときに理由を読んで次の手を決める |
| worker | 設計書を書く・直すなど、1 つの作業を任される AI |
| プラン | 工程の中で順に流す手順の並び。手順ごとにコマンドか worker の作業を起動する |
| cross-review | 複数の AI に設計書をレビューさせ、その指摘を別の AI に直させる仕組み（`ndf cross-review run`） |
| モード | スプリントの進め方の種類（`standard`・`legacy-refactor`・`light`・`operation`・`documentation`）。どの工程と承認ゲートを通るかがモードで決まる |

## リクエスト（原文）

Issue の本文を、要約せずに引用する（コメントは無い）。AI が起票の記録として書いた文で、利用者の指示の原文ではない。

<details><summary>#4987 の本文</summary>

> ## 事象
>
> NDF 11.0.60 の設計 PR のドキュメントレビューで、次の順に進んで工程が `approval_stale`（「設計の PR のレビューの結果に、レビューした対象（outputs.reviewed）が無い」）で失敗した。
>
> 1. ステップ `review`（`ndf cross-review run --follow-base`）は収束し、`outputs.reviewed` の head は `bb38436b9`
> 2. `design-check`（`ndf records design check`）が `check_failed` になり、`design-check-repeat` → `design-check-fix` の worker が 1 件を直してコミットした（その時点では未 push）
> 3. 直しの後の `review-fixed` が `outputs.reviewed: null` を返した（`gaps` は空）
> 4. プランの `outputs.reviewed` が null で上書きされ、承認の対象が決まらずに失敗した
>
> ## 期待する結果
>
> 設計の検査の直しをコミットした後の再レビューは、直した head を読んで `outputs.reviewed` を返す（返せないときは、その理由を示して止まる）。
>
> ## 再現手順
>
> 設計 PR のドキュメントレビューで、レビューが収束した後に `design-check` が指摘を出す状態を作る。1 回観測しただけで、再現の確認はしていない。
>
> ## 環境
>
> NDF 11.0.60、Claude Code、Linux。
>
> ## 影響
>
> レビューが収束しても工程が失敗し、人かセッションが `retry` してレビューを最初から流し直す（今回は 1 回の流れに約 50 分）。
>
> ## 起票者の推定
>
> - `review-fixed` が読めない原因は、直しのコミットを push する前に PR の head を読むステップの順である（推した出所: プランのステップの並び `design-check-fix` → `review-fixed` → `design-check` → `push`。コードでは未確認）
>
> ## 由来
>
> issue #4982。PR #4955 のドキュメントレビュー（2026-11-30、ステートマシン `sprint:2cea9b46d998:p9-lphase-r5-4982a1c07f33` の記録 52）で観測した。#4982 の受け入れ条件は同時実行数の数え方で、NDF のドキュメントレビューの不具合は範囲外。根拠: Value 7（MVV バージョン 11）。

（書き手: 起票者、日付: 2026-11-30）

</details>
