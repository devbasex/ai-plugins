---
name: pr-tests
description: "Run the test plan written in a PR body and post the results to the PR. Use when the user explicitly types /ndf:pr-tests（PRのテストを流す・/ndf:pr-tests）."
argument-hint: "[PR番号]"
disable-model-invocation: true
allowed-tools:
  - Bash
  - Read
---

# PR の本文のテストを流す

人が `/ndf:pr-tests` と打ったときのエントリポイント。手順は
[quality-gates の references/pr-test-plan.md](../quality-gates/references/pr-test-plan.md) に従い、ここには持たない。

引数は PR の番号。省けば今のブランチの PR。
