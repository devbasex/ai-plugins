---
name: cross-review
description: "Review a PR with several AIs as read-only reviewers while claude fixes, looping rounds until no unresolved finding remains. Use when a converging multi-AI review is wanted（クロスレビュー・両AIレビュー・収束レビュー）."
argument-hint: "--pr N [--reviewer RUNTIME]... [--max-rounds N]"
allowed-tools:
  - Bash
  - Read
---

# クロスレビュー

PR を**読むだけの相手役**に読ませ、**Claude Code** が指摘を直すか理由を添えて見送る。未解決の指摘が無くなるまでラウンドを回す。
ラウンドを回すのは `ndf cross-review run` で、メインは打って結果を読むだけである。人が呼ぶときだけ使い、`ndf run` は起動しない。

```bash
ndf cross-review run --pr 123
ndf cross-review run --pr 123 --reviewer codex --reviewer kiro --max-rounds 2
```

## 1 ラウンド

1. 作業場所（PR の head から作った worktree）で、マージ先から分かれた所からの差分をファイルに書く
2. 相手役を並べて読むだけで起動し、指摘（重要度・場所・中身）を受け取る。場所と本文の先頭が同じ指摘は 1 件にまとめる
3. Claude Code が指摘ごとに直すか、根拠を添えて見送る。2 回目からの相手役は、前の回の扱いを読んで、見送りの理由が誤っているときだけ出し直す
4. 手元の検査（`.ndf/project.json` の検査。`ndf run` の検査の工程と同じ）を通す。落ちれば決まった回数まで直させ、直らなければ `test_failed` で止まる
5. コミットして PR の head へ push する（強制しない）

## 相手役

既定はランタイムの表（`contracts/domains/runtimes.json`）の既定の席で、リポジトリの `.ndf/runtimes.json` の `allowed` があればその中から選ぶ。
席が 2 に足りなければ、Claude Code の読むだけの起動で埋める。学習に使わない設定と確かめられない相手役は、起動せずに Claude Code の席へ替える。
結果を返さなかった席（止まった・時間切れ・形が違う）は外して、返した席だけで続け、`warnings` に残す。どの席も返さなければ `precondition` で止まる。

## 終わり方

| 終わり方 | 結果 |
| --- | --- |
| 指摘が無くなった | `ok` |
| Claude Code が何も変えなかった（残りはすべて理由を添えて見送った） | `ok`。同じ指摘の出し直しに費用を使わない |
| ラウンドの上限（`--max-rounds`。省けば `contracts/limits/cross-review.max-rounds.json`）に当たった | `stopped`・`fix_limit` |

どの終わり方でも、PR へ記録のコメント（ラウンドごとの相手役・指摘の数・扱いと、見送った指摘の理由）を 1 件書く。
結果 JSON の `items` に指摘と扱いが載る。状態は持たない。止まったら同じコマンドをもう一度実行すると、PR の今の head から 1 回目として始め直す。

## 完了報告

結果 JSON の `summary`・`metrics.rounds`・`items`（指摘と扱い。見送った指摘は理由も）・`warnings` と、PR のコメントの URL を報告する。
