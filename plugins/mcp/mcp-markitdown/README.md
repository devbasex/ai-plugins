# MarkItDown MCP

各種ドキュメント（PDF、Office、画像など）をMarkdownに変換するMCPサーバープラグインです。

## 概要

[Microsoft MarkItDown](https://github.com/microsoft/markitdown) のMCPサーバーラッパーです。HTTP/HTTPS URL、ローカルファイル、Data URIを指定してドキュメントをMarkdownに変換できます。

## 機能

- `convert_to_markdown(uri)` ツールを提供
- 対応フォーマット: PDF, Word (.docx), Excel (.xlsx), PowerPoint (.pptx), 画像, HTML, CSV, JSON, XML など
- HTTP/HTTPS URL、ローカルファイルパス（`file://`）、Data URI に対応

## 更新情報

バージョンごとの変更と移行の手順は [GitHub Releases の一覧](https://github.com/devbasex/ai-plugins/releases) の `mcp-markitdown v<バージョン>` にあります。一覧に無い過去のバージョンの分は、このリポジトリのタグ `ndf--v11.0.61` の時点のファイルにあります。2026-09-03 以降の分は [`CHANGELOG.md`](https://github.com/devbasex/ai-plugins/blob/ndf--v11.0.61/CHANGELOG.md)、2026-09-02 以前の分は [`docs/changelog/before-ndf-v10.md`](https://github.com/devbasex/ai-plugins/blob/ndf--v11.0.61/docs/changelog/before-ndf-v10.md) を見てください。

## インストール

### Claude Code

```bash
/plugin install mcp-markitdown@ai-plugins
```

### Codex

```bash
codex plugin add mcp-markitdown@ai-plugins
```

### 必要な環境変数

- 追加の環境変数は不要です。

## 使用例

```bash
# URLからドキュメントを変換
mcp__plugin_mcp-markitdown_markitdown__convert_to_markdown uri="https://example.com/document.pdf"

# ローカルファイルを変換
mcp__plugin_mcp-markitdown_markitdown__convert_to_markdown uri="file:///path/to/document.docx"
```

## ndf:scannerエージェントとの連携

MarkItDown MCPは、NDFプラグインの`ndf:scanner`エージェントと連携して使用することを推奨します。

```bash
Task(
  subagent_type="ndf:scanner",
  prompt="Convert /path/to/document.pdf to Markdown and summarize key points.",
  description="Convert and summarize PDF"
)
```

## 注意事項

- Python環境が必要です（`uvx` 経由で自動インストール）
- 大きなファイルの変換には時間がかかる場合があります

## 参考リンク

- [microsoft/markitdown](https://github.com/microsoft/markitdown) - 本家リポジトリ
- [markitdown-mcp (PyPI)](https://pypi.org/project/markitdown-mcp/) - PyPIパッケージ
