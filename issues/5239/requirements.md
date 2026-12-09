# cross-review: test.ci.only が真のリポジトリで、ラウンドの終わりに手元でテストを打つ今の振る舞いをやめてほしいという求め（#5239。採らずに閉じた）

元の Issue: https://github.com/devbasex/ai-plugins/issues/5239

## このスプリントでの扱い

**このスプリントでは実装しない。設計承認ゲート（実装へ進む前に人が設計を承認する関門）でスプリントから外す。** 承認する人が #5239 を外すと答え、conductor（工程を進める AI）がその回答を記録するときに、回答のコマンド（`ndf lanes answer` か `ndf progress answer`）に `--drop 5239` を付ける。

この Issue は、テストを CI だけで実行すると設定したリポジトリ（`.ndf/project.json` の `test.ci.only` が真）で、cross-review がレビューの各回（ラウンド）の終わりにテストを手元で打たないよう求めていた。きっかけは、PR #5227 の cross-review が、手元のテストの失敗（`test_failed`）で止まったことである。

この Issue はこのスプリントの作業に入っていたが、2026-12-06 21:28（JST）の棚卸しで、採らないと決めて閉じられた（NOT_PLANNED）。
スプリントの Issue の並びは、スプリントのステートマシン（工程の進みを記録する仕組み）の文脈の `issues` にある。ここから Issue を外せるのは設計承認ゲートの回答だけである。それまでの工程は Issue ごとに要求仕様書と設計書があることを前提に進むので、この文書を置く。

## 閉じた理由（棚卸しのコメントから）

- **既にある決定と逆向きになる。** #4850 https://github.com/devbasex/ai-plugins/issues/4850 の決定 5 は「`test.ci.only` のリポジトリでも、差分に関連するテストだけは手元で実行する」と決めている。PR #4782 https://github.com/devbasex/ai-plugins/pull/4782 で、cross-review が CI の結果を待たずに「直すべき指摘が残っていない」（収束）と 2 回判定し、どちらも後で CI が落ちたためである
- **この Issue の実害の原因は、すでに直っている。** PR #5227 https://github.com/devbasex/ai-plugins/pull/5227 が `test_failed` で止まった原因は、pytest が集めない `.sh` を関連するテストとして選んでいたことだった。PR #5275 https://github.com/devbasex/ai-plugins/pull/5275 で直り、ndf 11.3.0 に入っている

## 受け入れ条件

無し（実装しない）。設計承認ゲートで外したことが、スプリントの記録に残っていること。確かめ方: `ndf progress show <ステートマシンの ID>` の履歴に、`--drop 5239` を付けた回答の事象（answered）と、文脈の `issues` から 5239 を外す事象が並び、外した後の `issues` に 5239 が無い。
