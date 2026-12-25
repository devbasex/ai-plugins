---
name: official-skills-autoloader
description: "Install an official Anthropic Skill (docx / pptx / xlsx / pdf) on demand, showing the source first. Use when Office or PDF output is needed（Word作成・Excel出力・PDF作成）."
when_to_use: "Claude Code 専用。~/.claude/skills/ へ公式 Skill を取得して読み込む。インストールは同意を得てから実行する（.docx・.pptx・.xlsx・.pdf・MCPサーバーを作りたい・フロントエンド設計）."
allowed-tools:
  - Bash
  - Read
---

# 公式Skill自動ローダー

!`sh "${CLAUDE_SKILL_DIR}/../restraint.sh" official-skills-autoloader intro # コマンドのまま見えるときは、同じ Skill の restraints.md の intro を読む`

## 対応マッピング

| ユーザー要求の例 | 使用するSkill |
|---|---|
| Word / .docx / 文書 / レポート | `docx` |
| 既存の PowerPoint / .pptx を読む・直す | `pptx` |
| Excel / .xlsx / スプレッドシート / 表計算 | `xlsx` |
| PDF 生成 / フォーム / .pdf 作成 | `pdf` |
| フロントエンド設計 / UI設計 | `frontend-design` |
| Playwright / E2Eテスト / Webアプリテスト | `webapp-testing` |
| HTML/Reactアプリ生成 / Artifacts | `web-artifacts-builder` |
| 新規Skill作成 | `skill-creator` |
| Claude API / SDK開発 | `claude-api` |
| MCPサーバー作成 | `mcp-builder` |

**スライド（プレゼン・発表資料）を新しく作るリクエストは、公式 Skill を使わない。** `release` の `references/form-slide.md`（生成スクリプトの経路）へ回す。公式の `pptx` は既存の .pptx を読む・直すリクエストだけに使う。

## 対応ランタイム

**Claude Code 専用**。インストール先の `~/.claude/skills/` を読むのは Claude Code だけで、Codex は `.agents/skills/`、Kiro CLI は `.kiro/skills/` を読む。両ランタイムでは公式 Skill の自動読込は行われないため、デプロイするとしても Claude Code の manifest に限る。

導入先のランタイムは `plugins/ndf/manifests/claude-skills.txt` のみとする。Codex / Kiro の manifest には載せない。

!`sh "${CLAUDE_SKILL_DIR}/../restraint.sh" official-skills-autoloader consent # コマンドのまま見えるときは、同じ Skill の restraints.md の consent を読む`

公式 Skill は、Anthropic のマーケットプレイス `anthropic-agent-skills`（GitHub の `anthropics/skills`）が
プラグインとして配る。`docx`・`pptx`・`xlsx`・`pdf` はプラグイン `document-skills`、`claude-api` はプラグイン `claude-api`、ほかはプラグイン `example-skills` にある（取得元の `.claude-plugin/marketplace.json`、2026-11-15 に確認）。

| 提示する項目 | 値 |
|---|---|
| 対象 Skill 名 | ステップ1 で特定した名前（複数なら全件） |
| 取得元 | マーケットプレイス `anthropics/skills`（https://github.com/anthropics/skills ） |
| 入れるプラグイン | `document-skills@anthropic-agent-skills`・`claude-api@anthropic-agent-skills`・`example-skills@anthropic-agent-skills` のどれか |
| 導入の範囲 | `user`（既定。`~/.claude/` の下）。プロジェクトに限るなら `project` |

!`sh "${CLAUDE_SKILL_DIR}/../restraint.sh" official-skills-autoloader consent-rules # コマンドのまま見えるときは、同じ Skill の restraints.md の consent-rules を読む`

## 動作手順

### ステップ1: 対象Skillを特定

ユーザーの発話から上記マッピングで対象Skill名を1つ決定し、入れるプラグイン（`document-skills`・`claude-api`・`example-skills` のどれか）を決める。
曖昧な場合はリクエストに最も合う 1 つを AI が選び、選んだ理由を `ask.py decide --question` で記録する。

### ステップ2: インストール状態を確認

以下のBashコマンドで確認:

```bash
PLUGIN="<document-skills・claude-api・example-skills のどれか>@anthropic-agent-skills"
if claude plugin list 2>/dev/null | grep -Fq "$PLUGIN"; then
  echo "INSTALLED"
else
  echo "MISSING"
fi
```

### ステップ3: 未インストールならインストール

!`sh "${CLAUDE_SKILL_DIR}/../restraint.sh" official-skills-autoloader consent-step # コマンドのまま見えるときは、同じ Skill の restraints.md の consent-step を読む`

```bash
PLUGIN="<document-skills・claude-api・example-skills のどれか>@anthropic-agent-skills"
claude plugin marketplace add anthropics/skills
claude plugin install "$PLUGIN"   # プロジェクトに限るなら --scope project を足す
```

!`sh "${CLAUDE_SKILL_DIR}/../restraint.sh" official-skills-autoloader consent-tell # コマンドのまま見えるときは、同じ Skill の restraints.md の consent-tell を読む`

### ステップ4: SKILL.mdを読み込んで実行

導入したプラグインの Skill は、次のセッションから Claude Code が読み込む。今のセッションでは、導入したプラグインの保存先の
`skills/<対象名>/SKILL.md` を Read で読む。保存先は `claude plugin list` の出力か `~/.claude/plugins/installed_plugins.json` の
`installPath` にある。

読み込んだSKILL.mdの内容を**現在のコンテキストで実行**する。そのSkillが指定する `scripts/` ディレクトリや `reference/` ファイルも必要に応じて読込。

## 注意事項

### ライセンス

- Apache-2.0（mcp-builder, frontend-design, webapp-testing, claude-api 等）: 再頒布可
- プロプライエタリ（docx, pptx, xlsx, pdf）: **個人環境での利用のみ**。リポジトリに含めない、社内共有しない

このautoloaderが行うのは**利用者のローカル環境へのインストールのみ**で、再頒布には該当しません。

### 再読込

同一セッション内では Read したSKILL.mdの内容で作業を完結させます。次回セッション以降はClaude Codeが自動でそのSkillを認識するため、このautoloaderは介入しません。

### 手動管理したい場合

公式 Skill の一覧・更新・削除は Claude Code のプラグインの操作で行う。

- 一覧表示: `claude plugin list`
- 更新: `claude plugin marketplace update anthropic-agent-skills` の後に `claude plugin update <プラグイン>`
- 削除: `claude plugin uninstall <プラグイン>`

## エラーハンドリング

| 症状 | 対応 |
|---|---|
| マーケットプレイスの登録・導入の失敗 | ネットワーク・認証を確認。プロキシ環境では HTTP_PROXY 設定を確認 |
| 対象Skillが公式にない | 導入したプラグインの `skills/` の一覧で最新の公式一覧を確認し、マッピングを更新 |
| 権限エラー | `~/.claude/plugins/` の書込権限を確認 |

## 対象外

- 自作Skillの生成（これは `skill-creator` に委譲）
- プロプライエタリSkillのCIへの組込（ライセンス違反）
- NDFプラグイン自体のスキル管理
