# 工程が incomplete で止まったとき、ndf progress wait が工程の失敗を返さず、形の誤り（終了コード 2）で終わる

元の Issue: https://github.com/devbasex/ai-plugins/issues/4857

## 何が起きたか

2026-11-29 22:41 JST、1 本の PR のレビュー回数に上限を設ける機能（[#4850 cross-review: 1 本の PR のレビューが決まった回数で終わるようにする](https://github.com/devbasex/ai-plugins/issues/4850)）の開発を、AI が自動で進めていた。その途中で、工程「設計」が止まった。AI によるレビューと修正（cross-review）の最後のステップ（`review-fixed`）が、「欠けが残った」という理由（`incomplete`）で終わったためである。

進行を担当する AI（conductor）が、工程の終わりを待つコマンド（`ndf progress wait sprint:2cea9b46d998:p9-lrounds-r4-bc023389529f`）を打った。すると、工程の失敗と次に打てる手は返らず、結果の形の誤りとして終了コード 2 で終わった。

```
結果の形の誤り: allOf/2/then/required（required）: 'gaps' is a required property
{"tool": "ndf", "status": "stopped", "summary": "結果 JSON の形が違う（1 件）・allOf/2/then/required（required）: 'gaps' is a required property", ...}
```

`ndf progress show` は、同じ工程「設計」を `failed`（`cause.kind: incomplete`、`gaps` なし）として正しく返した。conductor は show を読んで retry へ進めた。

11.0.61 でも再発した（2026-11-30、PR [#5013 CHANGELOG をファイルとして持つことをやめ、変更点を GitHub Release で届ける](https://github.com/devbasex/ai-plugins/pull/5013)）。工程「実装」のレビューに、直しも見送りも決めていない指摘（`held_finding`）が残り、その結果を `wait` が conductor へ返す所で、同じ誤りで終了コード 2 になった。[#5042 工程「ドキュメントレビュー」のレビューが設計承認ゲートへ着けない](https://github.com/devbasex/ai-plugins/issues/5042) でも、止まった結果の `wait` が同じ形の誤りで終わるため、`retry`（止まった工程をやり直す操作）を打っても承認ゲートへ着かなかった。

## 種類

不具合（結果の形は `result.schema.json` が定め、`incomplete` の結果は欠け（gaps）を持つという約束が今の SSOT にある。それを満たさない結果を返している）

## 今の姿

結果 JSON の形は `contracts/schemas/result.schema.json` が定める。その `allOf/2` は「`cause.kind` が `incomplete` なら `gaps` が必須」と定める。

`plugins/ndf/src/ndf/progress/run.py` の `wait()` は、作業が止まった後に `report(v, decide(v))` を返す。工程の失敗の事象（`_failed_with`）が持つ `cause` は `{kind, detail}` だけで、ステップの結果の `gaps` を写さない。

根本原因は、工程の失敗が `incomplete` の理由を持つのに、その欠けの一覧（ステップの結果にある `gaps`）が失敗の事象へ引き継がれないことである。そのため、`wait`・`next` の結果が形の検査で落ちる。ほかの理由（`mvv_unresolved`）は同じ経路で正しく返る。

## 事象

上の「何が起きたか」のとおり。`wait` は終了コード 2 で終わり、工程の失敗も routes（retry / finish / cancel）も返さない。`show` は同じ状態を正しく返す。

## 期待する結果

工程が `incomplete` で止まっても、`wait`・`next` が工程の失敗と次に打てる手（retry / finish / cancel）を、形の検査を通る結果で返すようにする。終了コードは 2 にならないようにする。

## 再現手順

1. 工程のステップを理由 `incomplete`（`gaps` なし）で失敗させる（例: cross-review の `review-fixed` が `incomplete`）
2. `ndf progress wait <ステートマシンの ID>` を打つ

## 環境

NDF 11.0.54（初回）・11.0.61（再発）・Claude Code・Linux

## なぜ困るか

conductor が `wait` の結果から工程の失敗と routes を受け取れない。人のいない実行では、誤り 2 で止まったと読まれ、`retry` へ進めない。

## 目的

`incomplete` で止まった工程を、`wait`・`next` の結果だけで conductor が扱えるようにする。

## 対象範囲

含む:
- 理由 `incomplete` の工程の失敗を返す `wait`・`next` の結果の形
- 結果へ載せる欠け（`gaps`）の出所

含まない:
- 工程が `incomplete` で止まる原因そのもの（cross-review のラウンドの枠は [#5042](https://github.com/devbasex/ai-plugins/issues/5042)、手で終える道は [#5039](https://github.com/devbasex/ai-plugins/issues/5039)）
- 結果の形（`result.schema.json`）の緩和。`incomplete` に `gaps` が必須という約束は変えない

## 前提

- 前提 1: 欠けの名前は、ステップの結果の要約や出力から取れる（今回の例は `r6-1`）。取れない失敗でも、形の検査を通る値を返す。どんな値かは設計で決める（受け入れ条件 3 のとおり、欠けを 1 件以上示す値にする）

## 受け入れ条件

- [ ] 1. 理由が `incomplete` の工程の失敗で、`ndf progress wait` と `ndf progress next` は、形の検査を通る結果を返し、終了コードは失敗の結果を示す値（形の誤りの 2 ではない。具体的な値は、`incomplete` 以外の失敗の返りに合わせる）になる
- [ ] 2. その結果は、工程の失敗の理由・欠けの一覧（`gaps`）・routes（retry / finish / cancel）を含む
- [ ] 3. ステップの結果に `gaps` があるときは、その内容が返る。`gaps` が無いときも、欠けを 1 件以上示す値で返る（空の `gaps` で形の検査を通すだけにしない）
- [ ] 4. `ndf progress show` の返す内容は変わらない
- [ ] 5. 理由が `incomplete` 以外の失敗（`mvv_unresolved` など）の返りは変わらない
- [ ] 6. 上の 1〜3 は、`gaps` なしの `incomplete` の失敗を入力とするテストで確かめられる

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | `wait`・`next` の結果に `gaps` が加わる（形の検査を通る側への変更で、互換は保たれる） |
| 重さ | conductor の自動の流れが止まる。回避は `show` を読んで `retry` へ進めること |
| データ | 失敗の事象の `cause` の持ち方が変わる場合は設計で決める |
| 既存の振る舞い | `incomplete` の失敗の返りだけ |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest <progress の範囲> -q` |
| 手動確認 | 次のスプリントで `incomplete` の失敗に `wait` を打ち、終了コードが 2 にならないことを確かめる |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| 1 | 直し方の候補: 失敗の `cause` へ `gaps` を写す、または `report` が失敗を返すときに `gaps` を添える | 本文の「直し方の候補」 | 手段は設計の担当。要求は受け入れ条件 1〜3 の結果だけを求める |

## 関連

- 再発の由来: https://github.com/devbasex/ai-plugins/issues/4882
- 同じ結果が影響を広げた不具合: https://github.com/devbasex/ai-plugins/issues/5042
- 見つけた場所: https://github.com/devbasex/ai-plugins/issues/4850 の設計 PR https://github.com/devbasex/ai-plugins/pull/4855

## リクエスト（原文）

書き手: 起票者（課題の本文、2026-11-29。コメントは 2026-11-30）。

> conductor は wait の結果から工程の失敗と routes（retry / finish / cancel）を受け取れない。人のいない実行では、誤り 2 で止まったと読まれる。

> - 工程の失敗の `cause` へ、ステップの結果の `gaps` を写す（欠けの名前は結果の要約にあり、今回は `r6-1`）
> - または、`report` が `incomplete` を工程の失敗として返すときに `gaps` を添える
