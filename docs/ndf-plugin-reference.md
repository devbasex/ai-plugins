# NDF Plugin リファレンス

## 概要

NDF は Claude Code / Codex 向けの開発支援プラグイン群です。marketplace 上の plugin 名はどちらでも `ndf` を維持し、リリース対象は `plugins/ndf/` の 1 ディレクトリにまとまっています。導入先のランタイムは Claude Code と Codex の 2 つで、Kiro CLI と agy へは配りません。この 2 つは cross-review / cross-refactoring の相手役として、ホスト（Claude Code・Codex）から CLI プロセスで起動されるだけです（「相手役のランタイム」）。

| ランタイム | 導入方法 | 公開 Skill |
|---|---|---|
| Claude Code | `.claude-plugin/marketplace.json` の `ndf` | 50 個 |
| Codex | `.claude-plugin/marketplace.json` の `ndf` | 46 個 |

Skill の実体は `plugins/ndf/skills/` の 1 箇所だけです。ランタイム別の複製はありません。Skill や
共通スクリプトを変更する場合は `plugins/ndf/` を直接編集します。

## ディレクトリ構造

```text
plugins/ndf/
├── .claude-plugin/plugin.json   # Claude Code（agents / hooks / skills 配列）
├── .codex-plugin/plugin.json    # Codex（hooks / skills 配列）
├── skills/                      # 配る Skill の唯一の実体（50 個）
├── manifests/skills.json        # Skill ごとの配るランタイムの表
├── agents/                      # Claude Code のサブエージェント（専門 8 個と、3 層の定義 3 個（supervisor 2・worker 1））
├── hooks/claude.json            # Claude Code の SessionStart / Stop hook
├── hooks/codex.json             # Codex の Stop hook
├── bin/ndf                      # hook と Skill から呼ぶ副命令の入口
└── src/ndf/                     # 副命令と hook の実装
```

生成物は
`skills/<名前>/agents/openai.yaml`（Codex の暗黙起動ポリシー）だけで、commit 対象です。利用者が
plugin install 時に build を実行する必要はありません。

## Runtime 別の同梱内容

| Runtime | 読むもの |
|---|---|
| Claude Code | `.claude-plugin/plugin.json`（`agents/` 11 個（専門 8 個と、3 層の定義 3 個（supervisor 2・worker 1））、`hooks/claude.json`、`skills/` の 50 個）、`bin/`・`src/` |
| Codex | `.codex-plugin/plugin.json`（`hooks/codex.json`、`skills` 配列 46 個）、`bin/`・`src/` |

同じディレクトリを 2 ランタイムが共有しますが、読む対象はマニフェストが決めるため、
公開される Skill と hook はランタイムごとに異なります。Claude Code 専用の agents / statusline /
transcript retention hook は Codex の `skills` 配列と `hooks/codex.json` には入りません。

## Skills

NDF の Skill 実装は `plugins/ndf/skills/` にあります。公開セットは manifest で管理します。

| Manifest | 読む側 |
|---|---|
| `plugins/ndf/manifests/skills.json` の `runtimes` に `claude` | Claude Code（`skills/` をすべて読む） |
| `plugins/ndf/manifests/skills.json` の `runtimes` に `codex` | `.codex-plugin/plugin.json` の `skills` 配列（`ndf manifests render` が作る） |

**`skills/` に置く Skill は、`manifests/skills.json` の行に載せます。** 配らない Skill の置き場所
（`optional-skills/`）は v10.5.0 で無くしました（#116）。

主な Skill 領域:

- PR / review workflow: `pr`, `pr-tests`, `fix`, `pr-review`, `cross-review`, `cross-refactoring`
- branch / release workflow: `worktree`, `deploy`, `cherry-pick-pr`, `merged`, `release`,
  `release-verification`
- planning / documentation: `implementation-plan`, `issue-plan-strategy`, `plan-to-spec`,
  `document-style`, `investigation-rules`
- development methodology: `development-workflow`, `requirements-design`, `tdd-cycle`,
  `refactoring`, `quality-gates`, `retrospective`, `out-of-scope`
- quality / execution: `docker-container-access`, `qa-security-scan`
  （Playwright による E2E テストは v7.0.0 で `playwright-kit` プラグインへ分離）
- external services: `external-ai`, `official-skills-autoloader`（Claude Code のみ）
- runtime 設定: `statusline`（Claude Code のみ）、`install-wrapper` / `restart`（カットポイントで claude を起動し直すラッパー。Claude Code のみ）
- policy: `ndf-policies`, `problem-solving`, `logging-guidelines`

- 外部サービスと測定: `google-workspace`, `skill-stats`, `ml-model-structure`,
  `notion-writing`（v10.5.0 でデプロイへ回しました。#116 / #144）

## MCP Plugins

MCP plugin も `plugins/mcp/<plugin-name>/` の 1 ディレクトリにまとまっています。サーバ定義は `.mcp.json` の 1 箇所だけで、Claude Code と Codex が同じファイルを読みます（Codex だけ `.codex.mcp.json` を読ませる例外があります）。

Claude Code と Codex は marketplace から同じ plugin 名で install します。

## Build / Validation

```bash
bash scripts/build-runtime-plugins.sh
bash scripts/build-runtime-plugins.sh --check
bash scripts/validate-runtime-plugins.sh
claude plugin validate plugins/ndf
python3 -m json.tool plugins/ndf/.codex-plugin/plugin.json >/dev/null
bash scripts/runtime-smoke-test.sh --runtime claude
bash scripts/runtime-smoke-test.sh --runtime codex
```

`--check` は生成物（`plugins/<プラグイン名>/skills/<Skill 名>/agents/openai.yaml`）が最新であることを検証します。`validate-runtime-plugins.sh` は生成物同期、JSON / manifest、marketplace source、Markdown ローカルリンクをまとめて確認します。agy・Kiro CLI の導入物（`agy-skills.txt`・`kiro-skills.txt`・`dev.agy/`・`dev.kiro/`）が戻っていないことは `scripts/tests/test_distribution_runtimes.py` が確かめます。

`runtime-smoke-test.sh` は Docker コンテナ内に repo copy、`/tmp/runtime-home`、`/tmp/runtime-project`、`/tmp/runtime-secrets` を分離して作成し、Claude / Codex それぞれで `ndf` と `mcp-bigquery` 相当の実 install、Skill / MCP / hook の assertion、JUnit / log artifact 出力を確認します。PR CI は `--with-secrets=off` の非認証 smoke のみを実行し、認証付き smoke は `runtime-plugin-authenticated-smoke.yml` の protected workflow で実行します。

ローカル hook を使う場合は `bash scripts/install-dev-hooks.sh` で `.githooks/` を有効化します。

## 外部 AI 委譲

Codex MCP サーバは廃止済みです。外部 AI 委譲は `/ndf:external-ai` Skill と Claude Code 版の `corder` エージェントから Codex / agy を直接呼び出す方式を標準とします。

### 相手役のランタイム

Kiro CLI と agy は cross-review のレビュー担当と cross-refactoring の提案・実装の担当（相手役）で、プラグインは配りません。ホストは `plugins/ndf/src/ndf/adapters/agents.py` で CLI を起動し、`--agent` もプラグインの導入先も渡しません。cross-refactoring の担当が読む手順書（`refactoring`・`tdd-cycle`・`quality-gates`）は、ホストの導入先から担当の worktree（Kiro CLI は `.kiro/skills`、agy は `.agents/skills`）へ写します（`plugins/ndf/src/ndf/domains/crossrefactor/workspace.py`）。起動の形の正本は `plugins/ndf/skills/external-ai/references/cli-kiro.md`・`cli-agy.md` です。

## 承認ゲートの外の問い合わせ

`AskUserQuestion` は、問いの区分（入力の `metadata.source`）が人へ回してよい区分のときだけ利用者へ出ます。区分の無い・
許されていない問いは 10 系の [`plugins/ndf/scripts/hook.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/hook.py) の問い合わせの guard（`hook_lib/ask_guard.py`）が PreToolUse で止め、AI は
止めた理由を受け取って自分で決め、10 系の `scripts/ask.py decide` で記録して続けます（11.0.0 の `ask-forward` の guard は止めない。`plugins/ndf/contracts/hooks/guards.json`）。区分の表・宣言 `.ndf/ask.json` の形・記録の数え方の
正本は [`skills/development-workflow/references/asking.md`](../plugins/ndf/skills/development-workflow/references/asking.md) です。

| 区分 | 宣言で外せるか |
|---|---|
| `ndf-gate:1`・`ndf-gate:2`（承認ゲート） | 外せない |
| `ndf-ask:redline:<番号>`（共通原則の C1〜C8・プロジェクトの P・スプリントの R） | 外せない |
| `ndf-ask:cost`・`ndf-ask:irreversible`・`ndf-ask:human-action`・`ndf-ask:legal` | `allow` で外せる |
| `ndf-ask:<名前>`（`extra` に書いた区分） | — |

宣言が無いリポジトリでも既定（`enforce`・組み込みの 4 区分・費用のしきい値 0 USD）で働きます。止めたくないリポジトリは
`.ndf/ask.json` に `{"version": 1, "mode": "off"}` を書きます。判定と代わりの判断は `${NDF_MVV_STATE_DIR:-~/.local/state/ndf}/ask.jsonl`
へ追記され、10 系の [`scripts/ask.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/ask.py) の `summary` で数えます。

**hook は、読み手役が確認した記録の有無で質問を止めません。** 区分が `ndf-gate:` か `ndf-ask:` で始まる質問は、`reading-checks.jsonl` の記録を調べずに通します
（以前の guard `reading-check` は外しました。理由は [`ndf-reading-check-before-approval-gate.md`](specifications/ndf-reading-check-before-approval-gate.md) にあります）。
計画のレーンとオーガナイザーのレーンでは、区分の無い質問だけを拒否します。読み手役の確認は、承認資料と質問の文を読み手に通じる文にする手順として残り、記録を作る手順は
[`approval-request.md` の「読み手役の確認」](../plugins/ndf/skills/development-workflow/references/approval-request.md#読み手役の確認) にあります。
環境変数 `NDF_HOOK_OFF` に `reading-check` と書いても何も起きません。

手元の版（2026-10-31）で確かめたランタイムごとの扱い:

| ランタイム | 問い合わせの Tool | hook で止められるか | 扱い |
|---|---|---|---|
| Claude Code 2.1.314 | `AskUserQuestion`（`metadata.source` を持つ） | 止められる（PreToolUse の `deny`） | レーンの区分の無い質問を止める（`ask-forward`）。会話を起動した画面があるときは、区分 `ndf-ask:` の質問を `ndf ask` へ誘導する（`ask-redirect`） |
| Codex CLI 0.164.0 | `request_user_input`（`codex features list` で `default_mode_request_user_input` が `under development`・`false`。exec では使えない） | 確かめていない（PreToolUse が発火するか、区分の欄があるか） | 対象外。Skill の手順の規則（`asking.md`）だけで守る |

hook の無いランタイムでは、区分に当たる問いを本文か各ランタイムの問い合わせの Tool で出し、区分の名前を問いの先頭に書きます。
止めた問いでは Slack の待ち通知を送りません。

人のいない実行（Factory の実行ジョブ。環境変数 `NDF_FACTORY_RUN` がある `claude -p`）では、次の hook が働きます。
`NDF_FACTORY_RUN` が空なら、登録の行の sh が Python を起動せずに終えます。区間の終え方の正本は `asking.md` の「人のいない実行」です。

| 事象 | 起動 | 働き |
|---|---|---|
| UserPromptSubmit | `hooks/entry.py` の guard `unattended` | プロンプトの 1 行目が `/ndf:development-workflow` のセッションに人のいない実行の印を付け、決まりの案内に契約から作った形の説明（結果の値とその意味・値ごとに要る項目・材料の書き方・値ごとの例）を添えて渡す |
| Stop | `hooks/entry.py` の guard `unattended` | 印のあるセッションで、最後の応答が区間の報告（`contracts/forms/unattended-report.json`）の形に合わないか、`次のコマンド:` にコマンドが載ったまま結果が `判断が要る` でも `完了` でもなければ差し戻す（区分が `ndf-ask:human-action` のときを除く。続けて 2 回まで）。差し戻しの文には誤りの一覧と同じ形の説明を載せる。上限の後の形に合わない Stop は通し、誤りの一覧を標準エラーへ 1 行残す |
| SessionEnd | `hooks/entry.py` の guard `unattended` | 印を消す |

## Slack 通知

利用者の回答か承認を待つときだけ Slack へ知らせます。下の表は 10 系の [`plugins/ndf/scripts/wait-notify.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/wait-notify.py) の時点で、11.0.0 の範囲と残りを移す時期（#3791「入れ替えで未作成だった 8 機能を 11 の入口へ移す」）は README にあります。送る時点・本文・
環境変数は [plugins/ndf/README.md の「Slack 通知」](../plugins/ndf/README.md#slack-通知) にあります。

| Runtime | 通知方法 |
|---|---|
| Claude Code | Stop・Notification（`permission_prompt` ほか）・PermissionRequest（`ExitPlanMode`）・PreToolUse（`AskUserQuestion`。問い合わせの guard が止めた問いを除く）hook で `wait-notify.py --runtime claude` を実行 |
| Codex | `NDF_CODEX_SLACK_NOTIFY=true` の場合のみ Stop・PermissionRequest hook で `wait-notify.py --runtime codex` を実行 |

機密情報は環境変数で管理し、リポジトリにはコミットしません。

## 関連ドキュメント

- [Claude Code版 README](../plugins/ndf/README.md)
- [Codex版 README](../plugins/ndf/README.md)
- [NDF プラグイン README](../plugins/ndf/README.md)
- [開発ワークフローの用語集](../plugins/ndf/skills/development-workflow/references/glossary.md) — ステップ・パイプライン・セッション・承認ゲートなど、`development-workflow` とその周りで使う語
- [runtime plugin container smoke 仕様](specifications/runtime-plugin-container-smoke.md)
