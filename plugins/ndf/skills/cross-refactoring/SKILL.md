---
name: cross-refactoring
description: "Refactor across runtimes: several AIs propose improvements, claude picks and applies them with tests, then a PR is opened. Use when structural improvement should be found and applied by multiple AIs（クロスリファクタリング・多AIリファクタリング）."
argument-hint: "[--base BRANCH] [--scope PATH]... [--reviewer RUNTIME]..."
allowed-tools:
  - Bash
  - Read
---

# クロスリファクタリング

**複数の相手役が観点に沿って改善を提案し、Claude Code が選んで、テストで守りながら適用する。** 提案から PR までを 1 回で進めるのは
`ndf refactor run` で、メインは打って結果を読むだけである。人が呼ぶときだけ使い、`ndf run` は起動しない
（`ndf run` のリファクタリングの Issue も、下のテンプレートを読む）。

```bash
ndf refactor run
ndf refactor run --base <マージ先のブランチ> --scope src/billing --reviewer codex
```

## 進み方

1. マージ先（`--base`。省けばリモートの既定ブランチ）の HEAD から作業場所を作り、指標（複雑度・重複・行数。言語を問わない）を測る
2. 相手役が読むだけで提案する（テンプレートは [prompts/propose.md](prompts/propose.md)）。`path`・`symbol`・`smell` が同じ提案は 1 件にまとめ、挙げた相手役の多い順に並べる
3. Claude Code が提案から選び、項目ごとに現状固定テストを確かめて適用し、コミットする（テンプレートは [prompts/implement.md](prompts/implement.md)）
4. 手元の検査（`.ndf/project.json` の検査）を通す。落ちれば決まった回数まで直させ、直らなければ `test_failed` で止まる
5. 指標を測り直し、新しいブランチ `refactor/<日時>` で PR を出す。本文に提案と扱いの表と指標の前後の表が載る

CI を待ってマージするのは `ndf ci watch` と `ndf ci merge` である。PR 全体を収束までレビューするなら、続けて `/ndf:cross-review` を打つ。

マージ先の HEAD から始めて 1 回で PR を出すので、長く持つブランチがマージ先と衝突することが無い。状態は持たない。止まったら同じコマンドをもう一度実行すると、
その時点のマージ先から始め直す。相手役の選び方と、結果を返さない相手役の扱いは `/ndf:cross-review` と同じである。

観点・兆候・手法の名前と直し方の基準は Skill `refactoring` の `references/` にある（`vocabulary.md`・`code-smells.md`・`data-representation.md`・
`characterization-tests.md`・`test-changes.md`・`lang-*.md`）。

## 完了報告

結果 JSON の `summary`（PR の生の URL を含む）・`outputs.pr`・`items`（提案ごとの扱いと理由）・`warnings` を報告する。
提案が無い・適用したものが無いときは PR を出さずに `ok` で終わる。
