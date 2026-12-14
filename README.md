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

この 1 行で、Issue #123 の要求の整理・設計・実装・レビュー・リリースまでが進みます。止まって人に尋ねるのは、
設計を決めるときと、本番へ出すときの 2 回だけです。

複数の Issue を並べて進めることもできます。下の図は、設計が必要な Issue #120（モード standard）と、文言だけを直す Issue #130（モード light）を 2 つのレーンで同時に進める例です。Issue #120 は設計の承認の後、実装を 2 つのユニットに分けて並列で進め、最後にスプリント全体をリファクタリングします。リリースの承認はレーンごとに受け、同じ時期に承認へ着いたリリースは 1 本にまとめます。

![NDF の工程・スプリント・レーン: 2 つのレーンが並列で進み、レーンごとにリリースの承認を受ける](./docs/images/ndf-hero.svg)

## なぜ NDF か

AI のコーディング支援は実装には強い一方で、「何を作るか」「どこまで確かめたか」「いつ出してよいか」は人が見張り続けることになりがちです。
雰囲気で書かせて動いたら終わり（Vibe coding）では、試作は作れても、レビューと保守に耐えるコードは残りません。
NDF は、要求・設計・テスト・レビュー・リリースという開発のプロが踏む工程を AI に踏ませ、人の見張りを工程と仕組みに置き換えます。

- **承認は 2 回だけ。** 設計 PR のマージと、本番へ届く操作です。それ以外の取り消せる操作は止めずに進め、何をしたかを報告します
- **変更の内容によって、通す工程が決まる。** 文言の直しに設計とレビューを課すことはしません。`development-workflow` が変更を 5 つのモードに振り分け、必要な工程だけを起動します
- **複数の AI が互いにレビューする。** Pull Request を Codex と Kiro がレビューし、Claude が直す往復を、未解決の指摘が無くなるまで回します（`/ndf:cross-review`）
- **決まりは手順書でなく、スクリプトと hook で守る。** 本番への直接のマージのような止めるべき操作は hook が止め、進み具合は記録に残ります
- **複数のスプリントを並べて進める。** 1 つのリポジトリで複数の作業を tmux の中で同時に流し、同じ時期に承認へ着いたリリースは 1 本にまとめます（下の「並行開発」）
- **Claude Code と Codex の両方で使える。** 同じプラグイン `ndf` を、どちらにも Install できます

このリポジトリが持つのは、プラグイン（`plugins/`）とマーケットプレイスの定義（`.claude-plugin/marketplace.json`）だけです。

## 対応している開発

**作るものの種類を問いません。** リリースの手順だけが種類ごとに変わり、要求から振り返りまでの工程は同じです。

| 作るもの | リリースで行うこと |
| --- | --- |
| サービス（Web アプリ・Web API・Web フロントエンド） | 検証環境へ反映してから、承認を得て本番環境へ反映する |
| パッケージ・プラグイン | 開発版として公開してから、承認を得て正式版を公開する |
| デスクトップアプリ・モバイルアプリ | 開発版のチャネルや内部テストへ配ってから、承認を得て正式版を出す |
| 手順・設定の変更 | 一部の利用者へ先に配ってから、全員へ配る |
| ビジネス文書（スライド・文書・表計算・Notion や Confluence のページ） | 下書きとして生成してから、承認を得て提出先へ出す |

**変更の種類に合わせて、通す工程を変えます。** `development-workflow` が変更を 5 つのモードに振り分けます。

| モード | 当たる変更 | 主な工程 |
| --- | --- | --- |
| `standard` | 機能の追加・振る舞いの変更・バグ修正・公開インタフェースやスキーマの変更 | 要求 → 設計 → 実装計画 → テスト駆動の実装 → リファクタリング → レビュー → リリース |
| `legacy-refactor` | テストの少ない既存コードの構造の改善 | 現状を固定するテストを先に書いてから、振る舞いを変えずに組み替える |
| `light` | 文言・コメント・ドキュメント・設定値・テストの追加 | 直接直して、レビューとテストを通す |
| `operation` | 権限の設定・データの投入など、コードを変えない外部の系の操作 | 計画を立て、承認を得てから実行し、記録を残す |
| `documentation` | 提案資料・稟議書・報告書・運用マニュアルなどのビジネス文書 | 素材と出典を確定してから執筆し、体裁を確かめて提出する |

ブランチの運用は、`main` だけで進める形（trunk・GitHub flow）と、`develop` から `main` へリリースする形のどちらにも、設定（`.ndf/project.json`）で合わせられます。

## Install

まず **ndf** を Install します。使っている AI ツールの手順を 1 つ選んでください。

**先に、次のツールをマシンに用意します。** git・gh・claude（Claude Code）・uv・jq・sed・curl が無いと、NDF はほとんど動きません。並列開発計画には tmux、cross-review には codex か kiro-cli が必要です。Web アプリケーションならクラウドの CLI（aws か gcloud）、Issue の管理が Redmine なら redmine-cli も必要です。ツールごとに、何に使うか・最低のバージョン・入れ方を [NDF を運用するのに必要なツール](./plugins/ndf/docs/prerequisites.md) にまとめました。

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

- **必要な場面:** 会話の文脈が長くなったときに新しい会話へ切り替える（下の「最後まで任せる」）、並行開発で作業ごとに tmux の中で claude を起動する（下の「並行開発」）。どちらも使わなければ Install しなくてかまいません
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
| 課題（GitHub の Issue や、Redmine などの課題管理ツールのチケット）を、要求の整理からリリースまで進める | `/ndf:development-workflow #<課題番号>` |
| 変更をコミットして Pull Request を出す | `/ndf:pr` |
| Pull Request を 2 つの AI にレビューさせ、指摘が出なくなるまで直す | `/ndf:cross-review <PR番号>` |
| Pull Request に付いたレビューコメントに対応する | `/ndf:fix <PR番号>` |
| 作業用の git worktree を用意する | `/ndf:worktree` |

呼ばなくても、依頼に合う Skill を AI が選んで使うことがあります（例: 「PR を作って」）。

### 最後まで任せる（`/goal`）

先頭に `/goal` を付けると、その依頼が Claude Code の目標になり、終わるまで AI が止まらずに進めます。

```text
/goal /ndf:development-workflow #123
```

Issue #123 の要求の整理・設計・実装・レビュー・リリースまでを進め、止まるのは 2 つの承認のときだけです。
会話の文脈が長くなったら、引継ぎ文書を書いて新しい会話へ切り替えます。

### 並行開発

複数の Issue やスプリントを同時に進めるときは、**並列開発計画**を 1 度作り、それを `--parallel` に渡して起動します。

```text
/goal /ndf:development-workflow --parallel p1 -- 終わり: [ndf-parallel] finished p1 の行を出したとき
```

`p1` は、下の手順 2 で作る計画の名前です。2 か所とも自分の計画の名前に置き換えます。`--` から後ろは `/goal` の終わりの条件で、計画がすべて終わると `[ndf-parallel] finished <計画の名前>` の行が出て止まります。

1. **Agent Wrapper を Install しておく。** 手順は上の「[Agent Wrapper](#agent-wrapperエージェントラッパー-中継)」にあります
2. **並列開発計画を作る。** 「Issue #120 と #130 を並列で進める計画を作って」「マイルストーン #20 をまとめて開発する計画を作って」のように頼むと、AI が計画 `p1` を作ります（形は [parallel-plan.md](./plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md)）。計画は、同時に進める作業（**レーン**）の一覧と、レーンが触る場所・始める順序を持ちます
3. **上の 1 行で起動する。** このセッションが**オーガナイザー**になり、レーンごとに tmux の中で claude を起動して見回ります。レーンが出した質問と承認はオーガナイザーに集まるので、人はこの 1 つの画面で答えます。同じ時期に承認へ着いたリリースは、レーンどうしでぶつからないよう 1 本にまとめます

レーンの様子は `tmux -L ndf-lanes attach -t <レーン名>` で見られます。claude に「各レーンの状況は？」と聞くだけでも構いません。役割と用語は [docs/ndf-parallel-model.md](./docs/ndf-parallel-model.md)、手順は [parallel.md](./plugins/ndf/skills/development-workflow/references/parallel.md) にあります。

## 何が入っているか

| プラグイン名 | バージョン | できること | 詳細 |
| --- | --- | --- | --- |
| **ndf** | 12.2.10 | 開発の工程の Skill、専門のサブエージェントと実行主体（supervisor・worker）、hook、コマンド `ndf` | [README](./plugins/ndf/README.md) |
| **playwright-kit** | 4.1.0 | Playwright による E2E テストの計画・スクリプトの作成・証跡のレポート | [README](./plugins/playwright-kit/README.md) |

ndf に入るもの:

| 部品 | 中身 |
| --- | --- |
| Skill | 下の「NDF の Skill の一覧」 |
| サブエージェント（Claude Code） | 調査・データ分析・デバッグ・コードレビュー・CI/CD などの専門のエージェントと、工程を進める supervisor・worker（[agents/](./plugins/ndf/agents/)） |
| hook | 本番への直接のマージを止める、文脈の上限で引継ぎへ切り替える、本文で承認を待つ応答を質問へ戻す、待ちを Slack へ知らせる、など（[plugins/ndf/README.md の「Hooks」](./plugins/ndf/README.md#hooks)） |
| コマンド `ndf` | Skill と hook が呼ぶ処理のエントリポイント（`bin/ndf`）。プランの実行・待ち・マージ・リリースなどのサブコマンドを持つ |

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

**NDFプラグイン v12.2.10** に入る Skill の数は、AI ツールごとに違います。
Claude Code向け core 50個、Codex向け core 46個です（配る先は [manifests/skills.json](./plugins/ndf/manifests/skills.json) が決めます）。
元Skills（50個）の内訳は次のとおりです。
  - Pull Request とレビュー (7): pr, pr-tests, fix, pr-review, cherry-pick-pr, deploy, merged
  - 開発の進め方 (17): development-workflow, requirements-design, design, document-rebuild, document-sources, document-drafting, tdd-cycle, refactoring, quality-gates, release, release-verification, retrospective, out-of-scope, progress-tracking, backlog-refinement, layout-review, estimate
  - 原則と書き方 (11): ndf-policies, implementation-plan, plan-to-spec, investigation-rules, decision-request, problem-solving, logging-guidelines, document-style, notion-writing, issue-plan-strategy, ml-model-structure
  - 品質と実行環境 (4): qa-security-scan, docker-container-access, chrome-cdp, official-skills-autoloader
  - 外部サービス (2): google-workspace, document-systems
  - 複数の AI によるレビューとリファクタリング (3): cross-review, cross-refactoring, external-ai
  - 作業場所 (1): worktree
  - 運用 (5): skill-stats, statusline, install-wrapper, restart, launch-config

## もっと知る

| 知りたいこと | 文書 |
| --- | --- |
| NDF の使い方の詳細 | [plugins/ndf/README.md](./plugins/ndf/README.md)、[docs/ndf-plugin-reference.md](./docs/ndf-plugin-reference.md) |
| 並行開発の役割と用語 | [docs/ndf-parallel-model.md](./docs/ndf-parallel-model.md) |
| バージョンごとの変更点 | [GitHub Releases の一覧](https://github.com/devbasex/ai-plugins/releases) |
| 過去の版へ戻す | [docs/versioning-and-distribution.md の「利用者が過去の版へ戻る」](./docs/versioning-and-distribution.md#利用者が過去の版へ戻る) |
| 質問・不具合の報告・要望 | [SUPPORT.md](./SUPPORT.md) |
| 脆弱性の報告 | [SECURITY.md](./SECURITY.md)。**公開の issue には書かないでください** |
| 開発に参加する | [CONTRIBUTING.md](./CONTRIBUTING.md)、[CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md)、[GOVERNANCE.md](./GOVERNANCE.md) |

## ライセンス

MIT License。詳細は [LICENSE](./LICENSE) にあります。

---

**作成者:** takemi-ohama - https://github.com/takemi-ohama
