<div align="center">

# AI Plugins — NDF

### Issue を指定したら、あなたが見るのは「承認 2 回」だけ。

**開発の工程を AI エージェントが進める、Claude Code / Codex 向けプラグイン。**

要求の整理から設計・実装・レビュー・リリース・振り返りまでを受け持ちます。

Vibe coding ではなく、プロの開発チームのための AI 開発ワークフロー。

[![Release](https://img.shields.io/github/v/release/devbasex/ai-plugins?filter=ndf--v*&label=ndf)](https://github.com/devbasex/ai-plugins/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)
[![Claude Code](https://img.shields.io/badge/Claude%20Code-plugin-d97757)](#claude-code)
[![Codex](https://img.shields.io/badge/Codex-plugin-000000)](#codex)

[対応している開発](#対応している開発) · [Install](#install) · [使ってみる](#使ってみる) · [並行開発](#並行開発) · [何が入っているか](#何が入っているか) · [リリースノート](https://github.com/devbasex/ai-plugins/releases)

</div>

```text
/goal /ndf:development-workflow #123
```

この 1 行で、Issue #123 の実装・検査・レビュー・Pull Request・マージまでが、コマンド `ndf run` で進みます。
止まって人に尋ねるのは、運用中のリポジトリなら本番へ出す前の 1 回だけです。複数の Issue を並べて進めることもできます（下の「並行開発」）。

## なぜ NDF か

AI のコーディング支援は実装には強い一方で、「何を作るか」「どこまで確かめたか」「いつ出してよいか」は人が見張り続けることになりがちです。
雰囲気で書かせて動いたら終わり（Vibe coding）では、試作は作れても、レビューと保守に耐えるコードは残りません。
NDF は、要求・設計・テスト・レビュー・リリースという開発のプロが踏む工程を AI に踏ませ、人の見張りを工程と仕組みに置き換えます。

- **承認は本番へ出す前だけ。** 何が変わるか・何を確かめたか・戻し方を並べた材料を見て、人が決めます。要否と受け方（会話・GitHub のレビュー・人のマージ）はリポジトリの設定に従います
- **変更の内容によって、通す工程が決まる。** 文言の直しに設計の文書を課すことはしません。`ndf run` が Issue ごとにモードを選び、必要な工程だけを通します
- **複数の AI が互いにレビューする。** Pull Request を Codex と Kiro がレビューし、Claude が直す往復を、未解決の指摘が無くなるまで回します（`/ndf:cross-review`）
- **決まりは手順書でなく、スクリプトと hook で守る。** 本番への直接のマージのような止めるべき操作は hook が止め、進み具合は記録に残ります
- **複数の Issue を並べて進める。** 1 つのマシンで複数の Issue を同時に流し、衝突はマージの直前に解きます（下の「並行開発」）
- **Claude Code と Codex の両方で使える。** 同じプラグイン `ndf` を、どちらにも Install できます

このリポジトリが持つのは、プラグイン（`plugins/`）とマーケットプレイスの定義（`.claude-plugin/marketplace.json`）だけです。

## 対応している開発

**作るものの種類を問いません。** リリースの手順だけが種類ごとに変わり、要求から振り返りまでの工程は同じです。

| 作るもの | リリースで行うこと |
| --- | --- |
| サービス（Web アプリ・Web API・Web フロントエンド） | クラウド検証環境へ反映してから、承認を得て本番環境へ反映する |
| パッケージ・プラグイン | 開発版として公開してから、承認を得て正式版を公開する |
| デスクトップアプリ・モバイルアプリ | 開発版のチャネルや内部テストへ配ってから、承認を得て正式版を出す |
| 手順・設定の変更 | 一部の利用者へ先に配ってから、全員へ配る |
| ビジネス文書（スライド・文書・表計算・Notion や Confluence のページ） | 下書きとして生成してから、承認を得て提出先へ出す |

**変更の種類に合わせて、通す工程を変えます。** `ndf run` が Issue ごとにモードを 1 つ選びます。

| モード | 当たる変更 | 主な工程 |
| --- | --- | --- |
| `prototype` | 初期開発のリポジトリのすべての変更 | 実装 → 検査 → レビュー（危ない変更だけ） → 文書 → 文書の検査と簡易レビュー → マージ |
| `hotfix` | 原因が分かっていて、すぐ戻せる不具合の直し | 実装 → 検査 → 文書 → 文書の検査と簡易レビュー → マージ |
| `light` | 文言・文書・テストの追加など、振る舞いも構造も変えない変更 | 実装 → 検査 → レビュー → 文書 → 文書の検査と簡易レビュー → マージ |
| `standard` | 機能の追加・振る舞いの変更・構造の整理 | テスト → 実装 → 検査 → レビュー → 設計の文書 → 文書の検査と簡易レビュー → マージ |
| `strict` | 権限・秘密・データの移行・公開したコントラクトの変更など | `standard` と同じ並びで、設計をより厳しく見る |

ブランチの運用は、`main` だけで進める形（trunk・GitHub flow）と、`develop` から `main` へリリースする形のどちらにも、設定（`.ndf/project.json`）で合わせられます。

## Install

まず **ndf** を Install します。使っている AI ツールの手順を 1 つ選んでください。

**先に、次のツールをマシンに用意します。** git・gh・claude（Claude Code）・uv・jq・sed・curl が無いと、NDF はほとんど動きません。`ndf supervisor` には tmux、cross-review には codex か kiro-cli が必要です。Web アプリケーションならクラウドの CLI（aws か gcloud）、Issue の管理が Redmine なら redmine-cli も必要です。ツールごとに、何に使うか・最低のバージョン・入れ方を [NDF を運用するのに必要なツール](./plugins/ndf/docs/prerequisites.md) にまとめました。

### Claude Code

```bash
/plugin marketplace add https://github.com/devbasex/ai-plugins
/plugin install ndf@ai-plugins
```

### Codex

```bash
codex plugin marketplace add https://github.com/devbasex/ai-plugins
codex plugin add ndf@ai-plugins
```

更新の方法と Slack 通知の設定は [plugins/ndf/README.md](./plugins/ndf/README.md) にあります。

### Agent Wrapper（エージェントラッパー: 中継）

Agent Wrapper（エージェントラッパー: 中継）は、claude を外から起動し直す小さなプログラムです。Claude Code だけで使い、Codex では必要ありません。

- **必要な場面:** 会話の文脈が長くなったときに新しい会話へ切り替える（下の「最後まで任せる」）。使わなければ Install しなくてかまいません
- **前提:** uv と tmux が必要です（[NDF を運用するのに必要なツール](./plugins/ndf/docs/prerequisites.md)）

**初回の Install**

1. claude の中でスラッシュコマンド `/ndf:install-wrapper` を実行する
   - bash・zsh の設定に `claude` 関数が足され、`claude` と打つと中継（`ndf relay run`）を通って起動するようになる
2. 新しいシェルを開き、`claude` で起動する
3. 次のどれかに当たるときは `claude` が中継を通らないので、代わりに `ndf relay run` で起動する
   - `--no-claude-function` を付けて Install した
   - bash と zsh 以外のシェルを使っている
   - 自分で書いた `claude` 関数を使っている

PATH が通っていなければ、Install の結果に出た `ndf` の絶対パスを使います。

**Version Up のとき（11.2 以前に Agent Wrapper を Install していた場合）**

11.3.0 から、Agent Wrapper のコマンドは `ndf` 1 つになりました。11.2 以前に Install した `ndf`・`ndf-relay` は、ndf を更新しただけでは置き換わりません。下の手順 2 でスラッシュコマンド `/ndf:install-wrapper` を実行します。11.2 以前に Agent Wrapper を Install していなかった場合は、上の「初回の Install」の手順を使います。

1. ndf を更新する（方法は [plugins/ndf/README.md](./plugins/ndf/README.md) ）
2. claude の中でスラッシュコマンド `/ndf:install-wrapper` を実行する
   - 11.2 以前の `ndf` と `ndf-relay` が、11.3.0 の `ndf` 1 つに置き換わる
   - `ndf-relay` は無くなるので、これまで `ndf-relay` で起動していた場合は `ndf relay run` を使う
3. 新しいシェルを開いて起動する
   - これまで `claude` で起動していた場合は、何も変わらず `claude` で起動する
   - `claude` が中継を通らない場合は、上の「初回の Install」の 3 と同じく `ndf relay run` で起動する

## 使ってみる

### 1 つの作業を頼む

Claude Code では `/ndf:<Skill 名>` と打って呼びます。**Skill** は、AI が読んで従う作業の手順です。

| やりたいこと | 打つもの |
| --- | --- |
| 課題（GitHub の Issue や、Redmine などの課題管理ツールのチケット）を、実装からマージまで進める | `/ndf:development-workflow #<課題番号>` |
| 変更をコミットして Pull Request を出す | `/ndf:pr` |
| Pull Request を 2 つの AI にレビューさせ、指摘が出なくなるまで直す | `/ndf:cross-review <PR番号>` |
| Pull Request に付いたレビューコメントに対応する | `/ndf:fix <PR番号>`（`/ndf:pr-review --fix <PR番号>` と同じ） |
| Pull Request の本文に書いたテストの計画を流し、結果を Pull Request に書く | `/ndf:pr-tests <PR番号>` |
| 作業用の git worktree を用意する | `/ndf:worktree` |
| マージの後に、メインディレクトリを最新にして worktree とブランチを片付ける | `/ndf:merged [PR番号]` |

呼ばなくても、依頼に合う Skill を AI が選んで使うことがあります（例: 「PR を作って」）。

### 最後まで任せる（`/goal`）

先頭に `/goal` を付けると、その依頼が Claude Code の目標になり、終わるまで AI が止まらずに進めます。

```text
/goal /ndf:development-workflow #123
```

Issue #123 の実装からマージまでを進め、止まるのは本番へ出す承認が必要なときだけです。
会話の文脈が長くなったら、引継ぎ文書を書いて新しい会話へ切り替えます。

### 並行開発

進める Issue が決まっていれば、番号を並べて頼みます。AI が `ndf run 120 130` を打ち、同時に進めます。

```text
/ndf:development-workflow #120 #130
```

開いている Issue を任せて流し続けるときは、「`ndf supervisor` で流し続けて」と頼みます。スーパーバイザー（`ndf supervisor`）が、開いている Issue のうち自分が担当のものを優先の順にキューへ並べ、スロットが空くたびに次を流します。旧い名前の `ndf queue` も移行の間は同じように動き、新しい名前を標準エラーで案内します。端末で直接打つこともできます（tmux が必要です）。

```bash
ndf supervisor --detach          # キューを流し始める
ndf supervisor --status          # 今の状態と、回答を待っている質問を見る
ndf supervisor --ask "#120 を承認する"   # 要望と承認を伝える
```

既定では、自分が担当者に入っている Issue だけを流します。担当者のいない Issue とほかの人の担当の Issue は流れません。担当者のいない Issue を流すには、自分を担当者に付けるか、`ndf run 120` のように番号を挙げて頼みます。
担当者で絞らないなら、次を打ちます。設定が効くのは、打った clone だけです。

```bash
ndf settings set queue.assignee all --scope local
```

仕組みの詳細は [docs/ndf/detail/queue.md](https://github.com/devbasex/ai-plugins/blob/docs/docs/ndf/detail/queue.md) にあります。

## 何が入っているか

| プラグイン名 | バージョン | できること | 詳細 |
| --- | --- | --- | --- |
| **ndf** | 13.0.8 | 開発の工程の Skill、専門のサブエージェント、hook、コマンド `ndf` | [README](./plugins/ndf/README.md) |
| **playwright-kit** | 4.1.0 | Playwright による E2E テストの計画・スクリプトの作成・証跡のレポート | [README](./plugins/playwright-kit/README.md) |

ndf に入るもの:

| 部品 | 中身 |
| --- | --- |
| Skill | 下の「NDF の Skill の一覧」 |
| サブエージェント（Claude Code） | 調査・データ分析・デバッグ・コードレビュー・CI/CD などの専門のエージェント（[agents/](./plugins/ndf/agents/)） |
| hook | 本番への直接のマージを止める、文脈の上限で引継ぎへ切り替える、本文で承認を待つ応答を質問へ戻す、待ちを Slack へ知らせる、など（[plugins/ndf/README.md の「Hooks」](./plugins/ndf/README.md#hooks)） |
| コマンド `ndf` | Skill と hook が呼ぶ処理のエントリポイント（`bin/ndf`）。Issue を通す実行・待ち・マージ・リリースなどのサブコマンドを持つ |

外部サービスへつなぐ MCP サーバーの設定のプラグインもあります（Claude Code / Codex 向け）。
使うものだけを Install します（Claude Code なら `/plugin install <プラグイン名>@ai-plugins`）。

| プラグイン名 | つなぐ先 |
| --- | --- |
| [mcp-serena](./plugins/mcp/mcp-serena/) | シンボル単位のコードの読み書き |
| [mcp-notion](./plugins/mcp/mcp-notion/) | Notion |
| [mcp-bigquery](./plugins/mcp/mcp-bigquery/) | BigQuery |
| [mcp-dbhub](./plugins/mcp/mcp-dbhub/) | データベース（SQL） |
| [mcp-redash](./plugins/mcp/mcp-redash/) | Redash |
| [mcp-aws-docs](./plugins/mcp/mcp-aws-docs/) | AWS の公式ドキュメント |
| [mcp-chrome-devtools](./plugins/mcp/mcp-chrome-devtools/) | Chrome DevTools によるブラウザ操作 |
| [mcp-playwright](./plugins/mcp/mcp-playwright/) | Playwright によるブラウザ操作 |
| [mcp-devin](./plugins/mcp/mcp-devin/) | DeepWiki のリポジトリ解説 |
| [mcp-markitdown](./plugins/mcp/mcp-markitdown/) | PDF・Office 文書の Markdown への変換 |

バージョンごとの変更点は [GitHub Releases の一覧](https://github.com/devbasex/ai-plugins/releases) にあります。

### NDF の Skill の一覧

**NDFプラグイン v13.0.8** に入る Skill の内訳です。

Skill の数は、AI ツールごとに違います。
Claude Code向け core 52個、Codex向け core 46個です（配る先は [manifests/skills.json](./plugins/ndf/manifests/skills.json) が決めます）。
元Skills（52個）の内訳は次のとおりです。
  - Pull Request とレビュー (4): pr, pr-review, fix, pr-tests
  - 開発の進め方 (16): development-workflow, theme, requirements-design, design, document-rebuild, document-sources, document-drafting, tdd-cycle, refactoring, quality-gates, release, release-verification, out-of-scope, backlog-refinement, issue-discovery, layout-review
  - 原則と書き方 (6): ndf-policies, decision-request, problem-solving, logging-guidelines, document-style, ml-model-structure
  - 品質と実行環境 (6): qa-security-scan, docker-container-access, local-env, chrome-cdp, slack-post, official-skills-autoloader
  - 外部サービス (2): document-systems, url-login
  - 複数の AI によるレビューとリファクタリング (3): cross-review, cross-refactoring, external-ai
  - 作業場所 (2): worktree, merged
  - 運用 (9): skill-stats, statusline, install-wrapper, restart, butler, satellite, account-relogin, session-transfer, repository-split
  - 設定 (4): ndf-setup, approval-settings, merge-settings, release-settings

## もっと知る

| 知りたいこと | 文書 |
| --- | --- |
| NDF の使い方の詳細 | [plugins/ndf/README.md](./plugins/ndf/README.md) |
| NDF の設計の文書と用語集 | [NDF の文書](https://github.com/devbasex/ai-plugins/blob/docs/docs/ndf/README.md)・[用語集](https://github.com/devbasex/ai-plugins/blob/docs/docs/glossary.md)（CI が `docs/ndf/fragments/` の断片と用語集の元データから組み立て、`docs` のブランチに置く） |
| バージョンごとの変更点 | [GitHub Releases の一覧](https://github.com/devbasex/ai-plugins/releases) |
| 過去の版へ戻す | [docs/versioning-and-distribution.md の「利用者が過去の版へ戻る」](./docs/versioning-and-distribution.md#利用者が過去の版へ戻る) |
| 質問・不具合の報告・要望 | [SUPPORT.md](./SUPPORT.md) |
| 脆弱性の報告 | [SECURITY.md](./SECURITY.md)。**公開の issue には書かないでください** |
| 開発に参加する | [CONTRIBUTING.md](./CONTRIBUTING.md)、[CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md)、[GOVERNANCE.md](./GOVERNANCE.md) |

## ライセンス

MIT License。詳細は [LICENSE](./LICENSE) にあります。

---

**作成者:** takemi-ohama - https://github.com/takemi-ohama
