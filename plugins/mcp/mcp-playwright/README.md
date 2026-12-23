# playwright Plugin

Playwright MCPを自動的にセットアップし、ブラウザ自動化機能を提供するプラグインです。

## 概要

このプラグインは、Playwright MCPサーバーとChromiumブラウザを自動的にインストール・設定します。Claude Codeでブラウザ自動化タスク（Webスクレイピング、E2Eテスト、スクリーンショット取得など）を簡単に実行できるようになります。

## 機能

- **自動セットアップ**: 初回起動時にPlaywright Chromiumブラウザを自動インストール
- **バージョン互換性**: @playwright/mcpと互換性のあるPlaywrightバージョンを自動検出
- **冪等性**: 既にインストール済みの場合はスキップ（高速起動）
- **環境変数対応**: PLAYWRIGHT_BROWSERS_PATHで共有キャッシュを利用

## 更新情報

バージョンごとの変更と移行の手順は [GitHub Releases の一覧](https://github.com/devbasex/ai-plugins/releases) の `mcp-playwright v<バージョン>` にあります。一覧に無い過去のバージョンの分は、このリポジトリのタグ `ndf--v11.0.61` の時点のファイルにあります。2026-09-03 以降の分はそのタグの `CHANGELOG.md`、2026-09-02 以前の分は同じタグの `docs/changelog/before-ndf-v10.md` を見てください（`git show ndf--v11.0.61:CHANGELOG.md` でも読めます）。

## インストール

### Claude Code

```bash
/plugin install mcp-playwright@ai-plugins
```

### Codex

```bash
codex plugin add mcp-playwright@ai-plugins
```

### 必要な環境変数

- `HOME`

## 使用方法

### 基本的な使い方

プラグインをインストールして、Claude Codeを起動するだけで自動的にセットアップが実行されます。

```bash
# Claude Codeを起動
claude
```

初回起動時（と、新しい Playwright のバージョンへ入れ直すとき）だけ、以下のようなメッセージが表示されます：

```
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🎭 Playwright MCP Plugin: セットアップ
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

📦 Playwright 1.49.1 でChromiumをインストール中...
ネットワーク環境により1-2分かかる場合があります。

[インストールログ...]

✅ セットアップ完了！Playwright Chromiumの準備ができました。
   Playwrightバージョン: 1.49.1
   ブラウザパス: ~/.cache/ms-playwright
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```

インストール済みのときは何も表示しません。最後に確かめてから 24 時間は npm registry に問い合わせず、24 時間を過ぎたら @playwright/mcp が使う Playwright のバージョンを確かめ、変わっていたときだけ入れ直します。キャッシュの掃除などで Chromium のディレクトリが消えていたら、24 時間以内でも入れ直します。オフラインなどで確かめられなかったときは、失敗にせず、インストール済みのブラウザで続けることを 1 行で伝えます。新しいバージョンを入れたときは、このプラグインが前に入れたブラウザのうち新しいものに置き換わったものだけを消します。ほかのツールが同じパスに入れたブラウザは消しません。

### Playwright MCPツールの使用例

セットアップ完了後、以下のようなタスクが実行できます：

```
// Webページにアクセスしてスクリーンショットを取得
mcp__plugin_playwright__browser_navigate(url: "https://example.com")
mcp__plugin_playwright__browser_take_screenshot()

// フォームに入力してボタンをクリック
mcp__plugin_playwright__browser_fill(selector: "#email", value: "test@example.com")
mcp__plugin_playwright__browser_click(selector: "button[type='submit']")

// ページのスナップショットを取得（アクセシビリティツリー）
mcp__plugin_playwright__browser_snapshot()
```

## 設定

### MCP設定（`.mcp.json`）

プラグインは以下のMCP設定を提供します：

```json
{
  "mcpServers": {
    "playwright": {
      "type": "stdio",
      "command": "node",
      "args": [
        "-e",
        "const{spawn}=require('child_process'),path=require('path'),os=require('os');process.env.PLAYWRIGHT_BROWSERS_PATH=process.env.PLAYWRIGHT_BROWSERS_PATH||path.join(os.homedir(),'.cache','ms-playwright');const c=spawn('npx',['-y','@playwright/mcp@latest','--browser','chromium','--isolated','--no-sandbox'],{stdio:'inherit',shell:process.platform==='win32'});for(const s of['SIGINT','SIGTERM'])process.on(s,()=>c.kill(s));c.on('exit',(code)=>process.exit(code===null?1:code));"
      ],
      "env_vars": [
        "PLAYWRIGHT_BROWSERS_PATH"
      ],
      "envFile": "${workspaceFolder}/.env"
    }
  }
}
```

MCPサーバーは `node -e` の小さな起動処理から `npx @playwright/mcp` を起動します。起動処理は、環境変数 `PLAYWRIGHT_BROWSERS_PATH` があればそれを、無ければ `~/.cache/ms-playwright` をブラウザの置き場としてMCPサーバーへ渡します。SessionStart フックがChromiumを入れる場所と同じです。

### ブラウザキャッシュパス

デフォルトでは、Chromiumブラウザは `~/.cache/ms-playwright` にインストールされます。

別の場所を使用したい場合は、Claude Code・Codex を起動する前に環境変数を設定してください。フックがChromiumを入れる場所と、MCPサーバーがブラウザを探す場所の両方がこの値になります：

```bash
export PLAYWRIGHT_BROWSERS_PATH=/path/to/custom/location
claude   # Codex なら codex
```

`.mcp.json` の値の中の `${...}` は、Codex では展開されず、Claude Code では既定値の中の `${HOME}` が展開されません。そのため置き場は `env` に書かず、起動処理が決めます。Codex はMCPサーバーへ環境変数を引き継がないので、`env_vars` で `PLAYWRIGHT_BROWSERS_PATH` だけを渡しています。

## トラブルシューティング

### インストールが失敗する場合

1. **手動インストール**:
   ```bash
   # 互換性のあるバージョンを確認
   npm view @playwright/mcp@latest dependencies

   # Chromiumをインストール
   PLAYWRIGHT_BROWSERS_PATH=~/.cache/ms-playwright npx playwright@<version> install chromium
   ```

2. **キャッシュをクリア**:
   ```bash
   rm ~/.claude-playwright-installed
   ```

3. **ログを確認**:
   プラグインは詳細なログを出力するので、エラーメッセージを確認してください。

### ブラウザが見つからない場合

環境変数 `PLAYWRIGHT_BROWSERS_PATH` が正しく設定されているか確認してください：

```bash
echo $PLAYWRIGHT_BROWSERS_PATH
ls -la ~/.cache/ms-playwright
```

### タイムアウトエラー

ネットワーク環境が遅い場合、インストールに時間がかかることがあります。
デフォルトのタイムアウトは5分です。

## 参考資料

- [Playwright公式ドキュメント](https://playwright.dev/)
- [@playwright/mcp README](https://www.npmjs.com/package/@playwright/mcp)
- [Playwright Browser Management](https://playwright.dev/docs/browsers)

## ライセンス

MIT License

## サポート

問題が発生した場合は、GitHubリポジトリでissueを作成してください：
https://github.com/devbasex/ai-plugins/issues
