作業場所に、次のリファクタリングの提案から価値の高いものを選んで適用してください。振る舞いを変えずに構造だけを直します。

- 作業場所: {worktree}（ここの外は変えない）
- 進め方とコミットの形: {templates}/implement.md の「やること」「コミットの規約」「守ること」に従う
- テストを変えてよい範囲: {references}/test-changes.md。現状固定テストは {references}/characterization-tests.md
- 言語ごとの注意:
{language_notes}
- 選び方: 複数の相手役が挙げた提案（seats が多いもの）を先に採る。指標（複雑度・重複・行数）が良くならない提案と、メソッドの抽出だけで読みやすさが変わらない提案は見送る
- 手元の検査（{checks}）は、終わった後にスクリプトがもう一度流す。push・PR の作成はしない

## 提案（id ごと）

```json
{proposals}
```

返すもの: items は提案の 1 件ごとに、id・適用したか見送ったか（status: done か skipped）・理由（reason）。title は PR の題（1 行。何を直したかが分かる形）、summary は PR の本文にする、直したことと理由の要約。
