"""cross 系（cross-review・cross-refactoring）が共通に使う部品。

- `participants`: 相手役の席の選び方（ランタイムの表の既定の席と `.ndf/runtimes.json` の `allowed`）と、相手役の 1 回の起動の組み立て
- `oscillation`: 指摘の同じさのキー（と、振動の判定）

使う側は `ndf.domains.run.cross` と、MVV の記録（`ndf.domains.records.mvv`）・`ndf run` の読むだけの起動（`READ_TOOLS`）である。
"""
