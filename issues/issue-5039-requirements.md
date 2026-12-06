# 工程「ドキュメントレビュー」を ndf progress finish で手で終えると、承認資料が出ず、next を打っても回答待ちから抜けない

元の Issue: https://github.com/devbasex/ai-plugins/issues/5039

## 何が起きたか

2026-12-01、ある機能（[#4879 cross-refactoring: 開いている課題をまとめて解き、1 回の実行が止まらずに終わるようにする](https://github.com/devbasex/ai-plugins/issues/4879)）の開発を、標準の流れ（`standard`）で AI が自動で進めていた。工程「ドキュメントレビュー」で、AI によるレビューと修正（cross-review）が回数の上限に達して止まった。上限とは、通常のラウンド、延長ラウンド、予備の延長枠（追加で回せるラウンド）を合わせた回数である。理由は `no_extension_round` で、工程は「ステップが残した欠け 1 件」で失敗した。

進行を担当する AI（conductor）は、残った指摘を直し、CI と単位の確かめ（`ndf plan units check --design-gate`）を通した。そのうえで、工程を手で終える操作（`ndf progress finish`。自動の流れを待たずに工程を終える操作）をした。このとき、レビュー済みの文書の一覧（`reviewed`）、設計の単位の一覧（`design_units`）、判断基準の確認結果（`mvv_gate`）を出力として渡した。`finish` は「承認の記録が無いので回答を待つ」を返した。

続けて、次へ進める操作（`ndf progress next`）を打ったが、承認資料は出なかった。代わりに次が返った。

```
承認の記録を組む値が無い: reviewed, design_units。承認資料は出さず、工程を初めから流し直すので、ndf progress next を打つ
```

打ち直しても同じ結果が返り、回答待ちから抜けなかった。抜けるには、工程を開き直す操作（`ndf progress retry ... --later keep`）しかなかった。

エンジニア向けの補足: 打ち直すたびに、ステップを未了へ戻す事象（`step_recorded` の `reset`）が増えた（事象 seq 57〜74）。手で終えた回答待ちは `held_finish` が保持していた。

## 種類

不具合（手で終えた工程は、出力どおりに承認資料へ進むという約束が `finish` の回答待ちにあり、`next` がそれを満たさない）

## 今の姿

`ndf progress finish` は、失敗した工程を人が手で終える操作である。standard・legacy-refactor の工程「ドキュメントレビュー」のあとは設計承認ゲートで、承認資料を人へ出す。

承認の記録とは、承認資料に載せる「レビュー済みの文書の一覧」と「設計の単位の一覧」をまとめた値である。これを組む処理（`plugins/ndf/src/ndf/progress/design_record.py` の `from_steps`）は、工程が自動で流したステップの出力（`stages.carried_values` の `done`）からしか値を組まない。`finish` に渡した出力の `reviewed`・`design_units` は読まれない。

`plugins/ndf/src/ndf/progress/gate/entry.py` の `_restart` は、値が組めないとき、ステップを未了へ戻す事象を書いて工程を先頭へ戻す。しかし、手で終えた回答待ち（`folding.py` の `held_finish`）は消えない。次の `next` は同じ回答待ちを読み、再び「承認の記録を組む値が無い」の分岐へ入る。

根本原因は 2 つある。(a) 手で終えた工程の出力が、承認の記録の入力に使われない。(b) 工程を先頭へ戻すとき、手で終えた回答待ちを外さない。

## 事象

「何が起きたか」のとおり。`next` を 2 回以上打っても結果が変わらず、`step_recorded` の `reset` の事象だけが増える。

## 期待する結果

standard・legacy-refactor で、工程「ドキュメントレビュー」を `finish` で手で終えると、出力から承認の記録を組み、承認資料が出るようにする。組めないときは、`finish` の時点で断って理由を返すようにする。`next` が工程を先頭へ戻すときは、手で終えた回答待ちも外し、同じ結果を繰り返さないようにする。

## 再現手順

1. standard のスプリントで、工程「ドキュメントレビュー」を失敗させる（例: cross-review の `no_extension_round`）
2. 出力（`steps`・`summary`・`outputs.reviewed`・`outputs.design_units`・`outputs.mvv_gate`）を書き、`ndf progress finish <ID> ドキュメントレビュー --output <出力> --reason <理由>` を打つ
3. `ndf progress next <ID>` を 2 回打つ

## 環境

NDF 11.0.63。ステートマシン `sprint:2cea9b46d998:p9-lcrefac-r1-306a555f569d`。Claude Code・Linux

## なぜ困るか

人が `finish` で工程を手で終えても、設計承認ゲートへ進めない。`next` を打つほど事象が増え、`retry --later keep` で工程を開き直すまで抜け道が無い。

## 目的

手で終えた工程の出力を承認資料に生かし、手で終えても設計承認ゲートへ進めるようにする。進めない場合は、操作の時点で理由が分かるようにする。

## 対象範囲

含む:
- standard・legacy-refactor の工程「ドキュメントレビュー」を手で終えたときの承認の記録の組み方
- `next` が工程を先頭へ戻すときの、手で終えた回答待ちの扱い
- `finish` が承認の記録を組めないときの断り方

含まない:
- 工程「ドキュメントレビュー」が `no_extension_round` で止まる原因（[#5042](https://github.com/devbasex/ai-plugins/issues/5042)）
- `wait` の結果の形の誤り（[#4857](https://github.com/devbasex/ai-plugins/issues/4857)）
- 工程「ドキュメントレビュー」以外の工程を手で終える流れの変更

## 前提

- 前提 1: `finish` に渡す出力の `reviewed`・`design_units` は、人が確かめて渡した値として扱う。値の正しさは `finish` が今行っている検査（出力の形の検査）に従う。値が欠けているときの断りは、新しく足す

## 受け入れ条件

- [ ] 1. standard で、工程「ドキュメントレビュー」を `reviewed`・`design_units` を含む出力で `finish` した後、`ndf progress next` は承認資料を出す
- [ ] 2. legacy-refactor でも、1 と同じ入力で承認資料が出る
- [ ] 3. 承認の記録を組むのに必要な値が出力に無いとき、`finish` は回答待ちへ入らずに断り、足りない値の名前を返す
- [ ] 4. 工程を先頭へ戻す `next` は、手で終えた回答待ちを外す。2 回目の `next` は、1 回目と違う結果を返す（同じ分岐を繰り返さない）
- [ ] 5. 受け入れ条件 4 の後、`step_recorded` の `reset` の事象が `next` の呼び出しごとに増え続けない
- [ ] 6. 上の 1〜5 は、事象の列（`finish_held` を含む）を入力とする範囲テストで確かめられる

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | `finish` の出力が承認の記録に使われる。`finish` が断る場合が増える |
| 重さ | 設計承認ゲートへ進めず、スプリントが止まる。回避は `retry --later keep` |
| データ | 事象の種類は増えない見込み。手で終えた回答待ちを外すために事象を追記するか、読み取りの側で外すかは設計で決める |
| 既存の振る舞い | 手で終えた工程の、`finish` と `next` の返り |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest <progress/gate の範囲> -q` |
| 手動確認 | 失敗した工程「ドキュメントレビュー」を `finish` で手で終えて `next` を打ち、承認資料が出ることを確かめる |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| 1 | 組めないときは `finish` の時点で断る | 本文の「期待する結果」 | 受け入れ条件 3 |

## 関連

- 止まる原因: https://github.com/devbasex/ai-plugins/issues/5042
- 同じ手で終える道で止まる結果の形: https://github.com/devbasex/ai-plugins/issues/4857
- 見つけた場所: https://github.com/devbasex/ai-plugins/issues/4879（cross-refactoring の開発）

## リクエスト（原文）

書き手: 起票者（課題の本文、2026-12-01）。

> - standard・legacy-refactor の工程「ドキュメントレビュー」を `finish` で手で終えたときに、出力の `reviewed`・`design_units` から承認の記録を組み、承認資料を出す。組めないときは、`finish` の時点で断って理由を返す
> - `next` が工程を先頭へ戻すときは、手で終えた回答待ちも外し、同じ結果を繰り返さない
