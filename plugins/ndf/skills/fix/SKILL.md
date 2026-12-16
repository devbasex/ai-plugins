---
name: fix
description: "Resolve the review comments on a PR: classify, fix, reply and resolve each thread, as pr-review --fix does. Use when the user explicitly types /ndf:fix（PRの指摘を直す・/ndf:fix）."
argument-hint: "[PR番号] [--classify-only] [--severity-min critical|major]"
disable-model-invocation: true
allowed-tools:
  - Bash
  - Read
  - Edit
  - Write
  - Glob
  - Grep
---

# PR のレビューの指摘を直す

人が `/ndf:fix` と打ったときのエントリポイント。`/ndf:pr-review --fix` と同じで、基準と手順は
[pr-review の references/review-comments.md](../pr-review/references/review-comments.md) に従い、ここには持たない。

引数（PR 番号・`--classify-only`・`--severity-min`）はその文書の「引数」に従う。PR 番号を省けば今のブランチの PR。
