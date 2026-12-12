"""`ndf run`: Issue の番号を受け、工程の定義（`contracts/workflow/run/`）のとおりにマージまで進める。

スクリプトが工程を進め、AI（`claude -p`）は「コードを書く」「失敗を直す」の工程だけで呼ばれて JSON を返す。

- `flow`: 工程の定義を読んで進める。記録・やり直し・続きから
- `steps`: 工程ごとの実装
- `outside`: AI・GitHub・検査のコマンドの呼び出し
"""
