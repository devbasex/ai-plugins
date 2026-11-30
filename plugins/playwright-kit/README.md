# playwright-kit Plugin

Playwright による E2E テストの計画・実装・証跡管理を提供するプラグインです。Claude Code と Codex の
リリース対象を `plugins/playwright-kit/` の 1 ディレクトリにまとめており、Skill の実体は `skills/` の
1 箇所だけです。Claude Code は `.claude-plugin/` を、Codex はルートの `plugin.json`（Agent Plugins 形式）を読みます。

NDF プラグイン v6.1.0 までは NDF に同梱していました。**Skill 名は変えていない**ため、
`/playwright-` まで打てば従来どおり 4 個が候補に出ます。

## Skill

| Skill | 役割 |
| --- | --- |
| `playwright-planning` | ページ役割を判定し、チェックリストとテスト技法を選ぶ |
| `playwright-authoring` | E2E スクリプトを書き、動画 / trace 付きで実行する |
| `playwright-evidence` | テスト報告書を生成し、証跡を `reports/<run-id>/` にまとめる |
| `playwright-kit-ops` | `playwright_kit` のスクリプト（init、ページ役割分類、a11y / CWV スキャン）を実行する |

`playwright-kit-ops` は Python パッケージ本体（`pyproject.toml` / `uv.lock` / `tests/`）を
同梱しており、この 4 個のうち最も大きいリリース対象です。

## インストール

### Claude Code

```bash
/plugin marketplace add devbasex/ai-plugins
/plugin install playwright-kit@ai-plugins
```

### Codex

```bash
codex plugin marketplace add devbasex/ai-plugins
codex plugin add playwright-kit@ai-plugins
```

### 更新

```bash
# Claude Code
/plugin marketplace update ai-plugins
/plugin install playwright-kit@ai-plugins

# Codex
codex plugin marketplace upgrade ai-plugins
codex plugin add playwright-kit@ai-plugins
```

## 更新情報

バージョンごとの変更と移行の手順は [GitHub Releases の一覧](https://github.com/devbasex/ai-plugins/releases) の `playwright-kit v<バージョン>` にあります。一覧に無い過去のバージョンの分は、このリポジトリのタグ `ndf--v11.0.61` の時点のファイルにあります。2026-09-03 以降の分は [`CHANGELOG.md`](https://github.com/devbasex/ai-plugins/blob/ndf--v11.0.61/CHANGELOG.md)、2026-09-02 以前の分は [`docs/changelog/before-ndf-v10.md`](https://github.com/devbasex/ai-plugins/blob/ndf--v11.0.61/docs/changelog/before-ndf-v10.md) を見てください。

## NDF との関係

| 用途 | プラグイン |
| --- | --- |
| E2E テストの計画・実装・証跡 | **playwright-kit**（このプラグイン） |
| PR 運用・レビュー・実装計画・開発方法論 | ndf |

NDF の `issue-plan-strategy` は release ブランチでの E2E 結合テストでこのプラグインの
`playwright-planning` を参照します。導入していない場合は、対象プロジェクトの既存手順に従って
ください。

## 分離した理由

Skill の `name` と `description` は起動時の一覧としてコンテキストへ常時注入され、予算は
プラグイン横断で共有されます。ブラウザ自動テストは使う場面が限られる一方で、MCP ツールを
多用するため frontmatter が大きく（4 個で約 2,400 文字、うち `playwright-authoring` の
`allowed-tools` が 1,916 文字）、常時注入する取り分に見合いませんでした。
必要な人だけが入れられるよう分離しています。
