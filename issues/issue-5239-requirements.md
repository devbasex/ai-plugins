# cross-review: test.ci.only が真でも、ラウンドの終わりに関連するテストを手元で打つ（#5239）

元の Issue: https://github.com/devbasex/ai-plugins/issues/5239

## このスプリントでの扱い

**このスプリントでは実装しない。設計承認ゲートでスプリントから外す（`--drop 5239`）。**

計画 p9 のレーン lrevfix の行 r1 に入っていたが、2026-12-06 21:28（JST）の棚卸しで、採らないと決めて閉じられた（NOT_PLANNED）。
スプリントの Issue の並びから課題を外せるのは設計承認ゲートの回答だけなので、それまでの工程を通すためにこの文書を置く。

## 閉じた理由（棚卸しのコメントから）

- **既にある決定と逆向きになる。** #4850 https://github.com/devbasex/ai-plugins/issues/4850 の決定 5 は「`test.ci.only` のリポジトリでも、差分に関連するテストだけは手元で実行する」と決めている。PR #4782 https://github.com/devbasex/ai-plugins/pull/4782 で、CI の結果が出る前に収束が 2 回出て、どちらも後で CI が落ちたためである
- **この Issue の実害の原因は、すでに直っている。** PR #5227 https://github.com/devbasex/ai-plugins/pull/5227 が `test_failed` で止まった原因は、pytest が集めない `.sh` を関連するテストとして選んでいたことだった。PR #5275 https://github.com/devbasex/ai-plugins/pull/5275 で直り、ndf 11.3.0 に入っている

## 受け入れ条件

無し（実装しない）。設計承認ゲートで外したことが、スプリントの記録に残っていること。
