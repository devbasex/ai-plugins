# NDF の文書

NDF が何をし、どう作られているかを読むための一式である。機能の分け方を、すべての文書の共通の軸にする。

| 知りたいこと | 文書 |
| --- | --- |
| なぜ作り、何ができるか | [要求定義書](requirements.md) |
| 全体の組み立てと、その理由 | [設計書](design.md) |
| これから作るもの | [実装計画](plan.md) |

## 機能の一覧

> 書きかけ: 詳細設計書（`detail/<機能>.md`）とコマンドの見本（`mock/`）はまだ無い。できたら、下の「受け持つコード」を各詳細設計書の先頭の `covers:` へ移す。

| # | 機能 | 詳細設計書 |
| --- | --- | --- |
| 1 | Issue からマージ・リリースまでの自動開発 | `detail/run.md`（未作成） |
| 2 | 版のリリース | `detail/release.md`（未作成） |
| 3 | テスト・CI・マージ | `detail/ci.md`（未作成） |
| 4 | 作業場所の用意と片付け | `detail/worktree.md`（未作成） |
| 5 | AI の起動 | `detail/ai-launch.md`（未作成） |
| 6 | 外部サービスとの接続 | `detail/external-services.md`（未作成） |
| 7 | 操作の見張り | `detail/hooks.md`（未作成） |
| 8 | 導入と起動 | `detail/install.md`（未作成） |
| 9 | 設定と規約 | `detail/settings.md`（未作成） |
| 10 | 開発の手順と知識 | `detail/skills-development.md`（未作成） |
| 11 | 文書の作成 | `detail/documents.md`（未作成） |
| 12 | Issue の棚卸しと作業の記録 | `detail/backlog.md`（未作成） |
| 13 | 会話で進める開発の工程（置き換えて消す） | `detail/legacy-workflow.md`（未作成） |
| 14 | 複数の AI によるレビューとリファクタリング（置き換えて消す） | `detail/legacy-review.md`（未作成） |

## 受け持つコード

パスは `plugins/ndf/` からの相対である。`**` は下のすべて、`*` は 1 つの階層の中だけに当たる。対象は、テスト（`tests/`）、説明（`README.md`・`docs/`）、`uv.lock` を除くすべてのファイルで、どのファイルもちょうど 1 つの機能に当たる。

### Issue からマージ・リリースまでの自動開発

```yaml
covers:
  - "plugins/ndf/src/ndf/domains/run/**"
  - "plugins/ndf/contracts/workflow/run/**"
```

### 版のリリース

```yaml
covers:
  - "plugins/ndf/src/ndf/domains/release/**"
  - "plugins/ndf/src/ndf/core/release_*.py"
  - "plugins/ndf/src/ndf/core/production_*.py"
  - "plugins/ndf/skills/release/**"
  - "plugins/ndf/skills/release-verification/**"
  - "plugins/ndf/skills/deploy/**"
  - "plugins/ndf/skills/cherry-pick-pr/**"
```

### テスト・CI・マージ

```yaml
covers:
  - "plugins/ndf/src/ndf/ci_*.py"
  - "plugins/ndf/src/ndf/slot_pool.py"
  - "plugins/ndf/src/ndf/testing/**"
  - "plugins/ndf/src/ndf/adapters/ci.py"
  - "plugins/ndf/src/ndf/core/merge_*.py"
  - "plugins/ndf/src/ndf/core/ruleset_permission.py"
  - "plugins/ndf/skills/pr/**"
  - "plugins/ndf/skills/pr-tests/**"
  - "plugins/ndf/skills/quality-gates/**"
```

### 作業場所の用意と片付け

```yaml
covers:
  - "plugins/ndf/src/ndf/domains/worktree/**"
  - "plugins/ndf/src/ndf/core/start_point.py"
  - "plugins/ndf/skills/worktree/**"
  - "plugins/ndf/skills/merged/**"
```

### AI の起動

```yaml
covers:
  - "plugins/ndf/agents/**"
  - "plugins/ndf/contracts/worker/**"
  - "plugins/ndf/src/ndf/core/worker*.py"
  - "plugins/ndf/src/ndf/adapters/agents.py"
  - "plugins/ndf/src/ndf/adapters/claude*.py"
  - "plugins/ndf/src/ndf/adapters/cli.py"
  - "plugins/ndf/src/ndf/adapters/cli_floor.py"
  - "plugins/ndf/src/ndf/adapters/experiment_rows.py"
  - "plugins/ndf/src/ndf/adapters/launch_*.py"
  - "plugins/ndf/src/ndf/adapters/llm.py"
  - "plugins/ndf/src/ndf/adapters/model_*.py"
  - "plugins/ndf/src/ndf/adapters/run_log.py"
  - "plugins/ndf/src/ndf/adapters/training*.py"
  - "plugins/ndf/src/ndf/adapters/transcript.py"
  - "plugins/ndf/skills/external-ai/**"
  - "plugins/ndf/skills/launch-config/**"
```

### 外部サービスとの接続

```yaml
covers:
  - "plugins/ndf/src/ndf/domains/gws/**"
  - "plugins/ndf/src/ndf/domains/tickets/**"
  - "plugins/ndf/src/ndf/core/tracker.py"
  - "plugins/ndf/src/ndf/core/issue_body.py"
  - "plugins/ndf/src/ndf/adapters/__init__.py"
  - "plugins/ndf/src/ndf/adapters/git.py"
  - "plugins/ndf/src/ndf/adapters/git_*.py"
  - "plugins/ndf/src/ndf/adapters/github*.py"
  - "plugins/ndf/src/ndf/adapters/http.py"
  - "plugins/ndf/src/ndf/adapters/keychain.py"
  - "plugins/ndf/src/ndf/adapters/markdown.py"
  - "plugins/ndf/src/ndf/adapters/merge_queue.py"
  - "plugins/ndf/src/ndf/adapters/notify.py"
  - "plugins/ndf/src/ndf/adapters/paths.py"
  - "plugins/ndf/src/ndf/adapters/publish.py"
  - "plugins/ndf/src/ndf/adapters/redmine.py"
  - "plugins/ndf/src/ndf/adapters/secret_lines.py"
  - "plugins/ndf/src/ndf/adapters/write_gate.py"
  - "plugins/ndf/skills/google-workspace/**"
  - "plugins/ndf/skills/docker-container-access/**"
  - "plugins/ndf/skills/chrome-cdp/**"
```

### 操作の見張り

```yaml
covers:
  - "plugins/ndf/hooks/**"
  - "plugins/ndf/contracts/hooks/**"
  - "plugins/ndf/src/ndf/domains/hooks/**"
```

### 導入と起動

```yaml
covers:
  - "plugins/ndf/.claude-plugin/**"
  - "plugins/ndf/.codex-plugin/**"
  - "plugins/ndf/bin/**"
  - "plugins/ndf/cli/**"
  - "plugins/ndf/manifests/**"
  - "plugins/ndf/pyproject.toml"
  - "plugins/ndf/src/ndf/domains/entry/**"
  - "plugins/ndf/src/ndf/domains/manifests/**"
  - "plugins/ndf/src/ndf/domains/statusline/**"
  - "plugins/ndf/src/ndf/__init__.py"
  - "plugins/ndf/src/ndf/__main__.py"
  - "plugins/ndf/src/ndf/cli.py"
  - "plugins/ndf/src/ndf/identity.py"
  - "plugins/ndf/src/ndf/child_command.py"
  - "plugins/ndf/src/ndf/process_group.py"
  - "plugins/ndf/src/ndf/domains/__init__.py"
  - "plugins/ndf/skills/statusline/**"
  - "plugins/ndf/skills/skill-stats/**"
  - "plugins/ndf/skills/official-skills-autoloader/**"
```

### 設定と規約

```yaml
covers:
  - "plugins/ndf/contracts/version.json"
  - "plugins/ndf/contracts/causes/**"
  - "plugins/ndf/contracts/data/**"
  - "plugins/ndf/contracts/domains/**"
  - "plugins/ndf/contracts/facts/**"
  - "plugins/ndf/contracts/limits/**"
  - "plugins/ndf/contracts/live-samples/**"
  - "plugins/ndf/contracts/replaceable/**"
  - "plugins/ndf/contracts/schemas/**"
  - "plugins/ndf/src/ndf/contracts/**"
  - "plugins/ndf/src/ndf/checks/**"
  - "plugins/ndf/src/ndf/domains/places/**"
  - "plugins/ndf/src/ndf/domains/project/**"
  - "plugins/ndf/src/ndf/domains/samples/**"
  - "plugins/ndf/src/ndf/domains/settings/**"
  - "plugins/ndf/src/ndf/core/branch_strategy*.py"
  - "plugins/ndf/src/ndf/core/canonical_digest.py"
  - "plugins/ndf/src/ndf/core/json_pointer.py"
  - "plugins/ndf/src/ndf/core/legacy_store.py"
  - "plugins/ndf/src/ndf/core/places.py"
  - "plugins/ndf/src/ndf/place_paths.py"
  - "plugins/ndf/src/ndf/safe_read.py"
  - "plugins/ndf/src/ndf/values.py"
  - "plugins/ndf/skills/ndf-policies/**"
```

### 開発の手順と知識

```yaml
covers:
  - "plugins/ndf/skills/AUTHORING.md"
  - "plugins/ndf/skills/EXCERPTS.md"
  - "plugins/ndf/skills/design/**"
  - "plugins/ndf/skills/requirements-design/**"
  - "plugins/ndf/skills/tdd-cycle/**"
  - "plugins/ndf/skills/refactoring/**"
  - "plugins/ndf/skills/problem-solving/**"
  - "plugins/ndf/skills/investigation-rules/**"
  - "plugins/ndf/skills/logging-guidelines/**"
  - "plugins/ndf/skills/qa-security-scan/**"
  - "plugins/ndf/skills/ml-model-structure/**"
```

### 文書の作成

```yaml
covers:
  - "plugins/ndf/src/ndf/domains/docrebuild/**"
  - "plugins/ndf/skills/document-drafting/**"
  - "plugins/ndf/skills/document-rebuild/**"
  - "plugins/ndf/skills/document-sources/**"
  - "plugins/ndf/skills/document-style/**"
  - "plugins/ndf/skills/document-systems/**"
  - "plugins/ndf/skills/layout-review/**"
  - "plugins/ndf/skills/notion-writing/**"
```

### Issue の棚卸しと作業の記録

```yaml
covers:
  - "plugins/ndf/src/ndf/domains/backlog/**"
  - "plugins/ndf/src/ndf/domains/records/**"
  - "plugins/ndf/skills/backlog-refinement/**"
  - "plugins/ndf/skills/estimate/**"
  - "plugins/ndf/skills/out-of-scope/**"
  - "plugins/ndf/skills/retrospective/**"
```

### 会話で進める開発の工程（置き換えて消す）

```yaml
covers:
  - "plugins/ndf/contracts/templates/**"
  - "plugins/ndf/contracts/workflow/*.json"
  - "plugins/ndf/contracts/workflow/dsl/**"
  - "plugins/ndf/contracts/workflow/modes/**"
  - "plugins/ndf/contracts/workflow/stages/**"
  - "plugins/ndf/src/ndf/progress/**"
  - "plugins/ndf/src/ndf/domains/relay/**"
  - "plugins/ndf/src/ndf/domains/loop/**"
  - "plugins/ndf/src/ndf/domains/materials/**"
  - "plugins/ndf/src/ndf/core/plan/**"
  - "plugins/ndf/src/ndf/core/route/**"
  - "plugins/ndf/src/ndf/core/refs/**"
  - "plugins/ndf/src/ndf/core/acceptance_port.py"
  - "plugins/ndf/src/ndf/core/actors.py"
  - "plugins/ndf/src/ndf/core/approval_words.py"
  - "plugins/ndf/src/ndf/core/design_results.py"
  - "plugins/ndf/src/ndf/core/durable*.py"
  - "plugins/ndf/src/ndf/core/issue_docs.py"
  - "plugins/ndf/src/ndf/core/loop.py"
  - "plugins/ndf/src/ndf/core/requirements_*.py"
  - "plugins/ndf/src/ndf/core/run_trailer_decide.py"
  - "plugins/ndf/skills/development-workflow/**"
  - "plugins/ndf/skills/decision-request/**"
  - "plugins/ndf/skills/implementation-plan/**"
  - "plugins/ndf/skills/install-wrapper/**"
  - "plugins/ndf/skills/issue-plan-strategy/**"
  - "plugins/ndf/skills/plan-to-spec/**"
  - "plugins/ndf/skills/progress-tracking/**"
  - "plugins/ndf/skills/restart/**"
```

### 複数の AI によるレビューとリファクタリング（置き換えて消す）

```yaml
covers:
  - "plugins/ndf/src/ndf/domains/crossreview/**"
  - "plugins/ndf/src/ndf/domains/crossrefactor/**"
  - "plugins/ndf/src/ndf/core/converge/**"
  - "plugins/ndf/skills/cross-review/**"
  - "plugins/ndf/skills/cross-refactoring/**"
  - "plugins/ndf/skills/pr-review/**"
  - "plugins/ndf/skills/fix/**"
```
