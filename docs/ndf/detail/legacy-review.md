---
covers:
  - "plugins/ndf/src/ndf/domains/crossreview/**"
  - "plugins/ndf/src/ndf/domains/crossrefactor/**"
  - "plugins/ndf/src/ndf/core/converge/**"
  - "plugins/ndf/skills/cross-review/**"
  - "plugins/ndf/skills/cross-refactoring/**"
  - "plugins/ndf/skills/pr-review/**"
  - "plugins/ndf/skills/fix/**"
  - "plugins/ndf/tests/domains/crossreview/**"
  - "plugins/ndf/tests/domains/crossrefactor/**"
---

# 複数の AI によるレビューとリファクタリング（置き換えて消す）

11 系のレビューの仕組みである。PR を別の AI に読ませて指摘を直し、指摘が無くなるまで繰り返す。決めた時間の中で構造の改善を提案させ、テストで確かめて入れる。[会話で進める開発の工程](legacy-workflow.md) のコードレビューとリファクタリングの工程から呼ばれる。要求は [要求定義書](../requirements.md) の「14.」にある。12.0.0 では新しい機能を足さない。

## 今の姿

| 部品 | 場所 | 役割 |
| --- | --- | --- |
| `ndf cross-review` | `domains/crossreview/` | 収束ループ。相手役にレビューさせ、指摘を記録し、修正担当（Claude Code）に直させて push する。指摘が無くなるか回数の上限で終える |
| `ndf refactor` | `domains/crossrefactor/` | 相手役に 1 回提案させ、予算に収まる項目を選び、項目ごとにテストを足して実装し、検証して直す。最後に CI を待つ |
| 共通の部品 | `core/converge/` | 相手役の割り当て、指摘の同じさと振動の判定、レビュー用の作業場所の lock・同期・片付け |
| 単発のレビューと直し | `pr-review`・`fix` の Skill | PR の差分を 1 回読んで approve か変更要求を出す。付いたコメントを直して返信し、スレッドを閉じる |

相手役の候補は `contracts/domains/runtimes.json` の行で、リポジトリの `.ndf/runtimes.json` の `allowed` で絞る。今の `allowed` は `claude` だけなので、相手役の席も読むだけの Claude Code で埋まる。

## 主な流れ

### cross-review の 1 ラウンド

1. 読ませる範囲を決める。2 ラウンド目からは、前に全員が読んだ head からの差分だけにする
2. 相手役を並べて読むだけで起動し、最後の 1 行の JSON で指摘を受け取る
3. 指摘を重ねずに記録する。新しく出た重い指摘は、判定役に起きるかを確かめさせる
4. 未解決の指摘を修正担当に直させ、push する。前々ラウンドの指摘が戻れば振動として見分ける

### cross-refactoring

提案 → 計画と予算 → 項目ごとのテストの追加・実装・検証と修正 → 成立の判定 → 最終の確かめ（push・衝突・CI）→ 計画のコメントと完了の報告、の順に進む。直しが進まない項目は外して残りを続ける。

## 異常系

| 起きたこと | 扱い |
| --- | --- |
| 修正担当か名指しの相手役を起動できない | 始める前に `precondition` で止まる |
| 相手役の一部が読めなかった | そのラウンドを収束に数えず終える |
| 回数か時間の上限に当たった | 残った指摘を結果に載せて止まる |

## 決めたことと理由

- **新しい機能を足さない。** 費用の約 77% がレビューとその直しに使われ、設計レビューの 2 回目以降の指摘の 73% は前の直しが原因だった。仕組みを良くするより、レビューの回数を減らす方が効く
- **置き換える先。** 12.0.0 の `ndf run` は別の AI のレビューを持たず、検査と CI の失敗を AI に直させる（[自動開発](run.md)）。危険な設計だけを 1 回レビューする工程は、12.1 の標準・厳格の工程にデータとして足す。代わりが動いた後の 12.x で、この文書の `covers:` のコードと Skill を消す（[実装計画](../plan.md)）。`cross-refactoring` の `prompts/` の `propose.md`・`implement.md` は `ndf run` も [リファクタリングの Issue](run-refactoring.md#リファクタリングの-issue-を流す) で読ませ、`fix` の `references/ci-failures.md`（失敗の種別ごとの直し方）は [失敗を直す指示](run-skills.md) が指すので、消す前に移す
- **相手役を設定で絞り、呼ぶ側のコードは残す。** AI はいったん Claude Code だけを使う。`.ndf/runtimes.json` を消せば、ほかの AI を相手役に戻せる
