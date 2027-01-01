"""cross-review・cross-refactoring: 複数の AI に読ませ、Claude Code が直す、人が使うツール（#6129 で作り直した）。

- `work`: 作業場所（PR の head か、マージ先の HEAD から切った worktree）・検査・コミット・push・PR の作成と、`Stop`
- `seats`: 相手役（読むだけの AI）を並べて起動し、決まった形の一覧を受け取る。結果を返さない相手役は外して続ける
- `review`: `ndf cross-review run`。未解決の指摘が無くなるまでラウンドを回す
- `refactor`: `ndf refactor run`。相手役の提案から Claude Code が選んで適用し、検査を通して PR を出す

AI の起動（`ai.call_ai`）・手元の検査（`check_suites.check_commands`）・指標（`codemetrics`・`refactoring.table`）は `ndf run` のものを使う。
"""
