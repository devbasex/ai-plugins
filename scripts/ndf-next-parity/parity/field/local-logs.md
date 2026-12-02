# 手元の記録の集計（#3692 の実地の記録の根拠）

実地の記録（`records/p9-backfill.json`）のうち、根拠を `field/local-logs.md` とした記録の出所である。手元の記録は数日で消えるため、2026-12-01 07:00〜07:30 UTC に集計した結果だけをここに残す。作業場所のパス・アカウントの名前・コマンドの本文は書かない。

## 集計した記録

| 記録 | 期間（UTC） | 件数 | バージョンの決め方 |
| --- | --- | --- | --- |
| Claude Code の会話の記録（transcript） | 2026-11-21〜2026-12-01 に更新された 6,442 本 | Skill・エージェント・`ndf` のコマンドの使用 54,181 件、`SKILL.md` の読み込み 1,479 件、hook の出力 7,379 件 | 会話の中に現れた導入先のパス（`ndf/<バージョン>/`）のうち、その使用より前で最も新しいもの。読み込みはパスのバージョン |
| hook の判定の記録 | 2026-11-29 02:44〜2026-12-01 07:13 | 91,628 件（Claude Code 77,762・Codex 13,866。下の表） | 記録にバージョンの欄が無い。下の「hook の判定の記録」の時間帯の決め方による |
| 中継の記録（レーンごと） | 2026-11-29 02:44〜2026-12-01 07:07 | 20,911 件 | 行の `launched`（中継が起動した NDF のバージョン） |

数に入れた使用は、次の 4 つをすべて満たすものだけである。

- ツールの結果が誤り（`is_error`）でない
- バージョンが分かり、p9 の開始バージョン 11.0.13 以上である
- 作業場所が、このリポジトリのメインディレクトリかレーンの worktree である（ほかのリポジトリの作業は数えない）
- worktree のブランチ名の課題番号が、並列開発計画（`.ndf/parallel/`）のレーンに載っている（レーンの名前に読み替える）。メインディレクトリはオーガナイザー（`organizer`）とする

行の代表には、数に入れた使用のうち p9 のレーンで最も新しいものを選んだ（レーンの使用が無ければオーガナイザーの使用）。Skill の行は、Skill の起動か `SKILL.md` の読み込みのあとに結果が誤りでなかったものを、本文を使ったとして数えた。

**限界**: 会話の `ndf` の実体が、導入先ではなく作業場所のプラグイン（開発中の版）を指していた会話を見分けられない（2026-12-01 のこの集計を打った会話でも、PATH の `ndf` は別の作業場所のものだった）。バージョンは導入先の版として読む。

<a id="tx"></a>
## Skill・エージェント・コマンドの使用（tx）

対応表の行の機能は 10 系の名前で書かれているので、11.x で同じ仕事をするもの（後継）の使用を数えた。

| 行 | 数えた後継の使用 | 件数 | 期間（UTC） | バージョン | レーンの数 |
| --- | --- | --- | --- | --- | --- |
| `agent:code-reviewer` | エージェント code-reviewer | 5 | 2026-11-23 04:55〜2026-11-30 08:04 | 11.0.19〜11.0.59 | 3 |
| `agent:supervisor` | エージェント supervisor | 129 | 2026-11-21 01:45〜2026-11-30 03:54 | 11.0.13〜11.0.58 | 15 |
| `agent:supervisor-waits` | エージェント supervisor-waits | 47 | 2026-11-21 13:27〜2026-11-29 05:06 | 11.0.14〜11.0.52 | 6 |
| `agent:worker` | エージェント worker | 1893 | 2026-11-21 01:46〜2026-12-01 07:08 | 11.0.13〜11.1.1 | 33 |
| `contract:design-docs.json` | ndf records design | 70 | 2026-11-26 21:50〜2026-12-01 02:55 | 11.0.43〜11.0.63 | 17 |
| `contract:entrypoints` | ndf contracts check | 4 | 2026-11-21 22:10〜2026-11-23 23:36 | 11.0.13〜11.0.25 | 1 |
| `contract:files` | ndf contracts emit | 869 | 2026-11-21 01:52〜2026-12-01 07:11 | 11.0.13〜11.1.1 | 31 |
| `contract:forms` | ndf records handoff | 63 | 2026-11-22 02:29〜2026-11-30 23:49 | 11.0.13〜11.0.61 | 6 |
| `contract:settings` | ndf project check | 54 | 2026-11-21 01:43〜2026-12-01 00:52 | 11.0.13〜11.0.63 | 5 |
| `data:scripts/data/handoff-template.md` | ndf records handoff | 63 | 2026-11-22 02:29〜2026-11-30 23:49 | 11.0.13〜11.0.61 | 6 |
| `data:scripts/data/issue-stores.json` | ndf issues candidates | 29 | 2026-11-21 15:42〜2026-11-28 09:44 | 11.0.13〜11.0.52 | 1 |
| `data:scripts/data/ndf-common-principles.md` | ndf records mvv | 309 | 2026-11-21 02:00〜2026-12-01 02:37 | 11.0.13〜11.0.63 | 28 |
| `entrypoint:scripts/acceptance-check.py` | ndf loop acceptance | 389 | 2026-11-21 08:23〜2026-12-01 06:10 | 11.0.13〜11.1.1 | 25 |
| `entrypoint:scripts/ask.py` | ndf answer ask, ndf answer list | 18 | 2026-11-21 02:51〜2026-11-29 17:54 | 11.0.13〜11.0.56 | 4 |
| `entrypoint:scripts/ci-watch.py` | ndf ci watch | 361 | 2026-11-21 02:53〜2026-12-01 07:10 | 11.0.13〜11.1.1 | 21 |
| `entrypoint:scripts/context-policy.py` | ndf relay context | 110 | 2026-11-21 11:48〜2026-12-01 05:28 | 11.0.13〜11.1.0 | 12 |
| `entrypoint:scripts/design-survey.py` | ndf records design | 70 | 2026-11-26 21:50〜2026-12-01 02:55 | 11.0.43〜11.0.63 | 17 |
| `entrypoint:scripts/ensure-retention.sh` | ndf statusline ensure | 1 | 2026-11-21 11:42〜2026-11-21 11:42 | 11.0.13〜11.0.13 | 1 |
| `entrypoint:scripts/estimate.py` | ndf issues rank | 26 | 2026-11-21 15:48〜2026-11-24 10:01 | 11.0.13〜11.0.31 | 1 |
| `entrypoint:scripts/gate-rejections.py` | ndf lanes answer, ndf progress answer | 73 | 2026-11-24 12:45〜2026-12-01 04:30 | 11.0.33〜11.1.0 | 9 |
| `entrypoint:scripts/glossary.py` | ndf records glossary | 376 | 2026-11-21 01:46〜2026-12-01 01:53 | 11.0.13〜11.0.63 | 27 |
| `entrypoint:scripts/handoff.py` | ndf records handoff | 63 | 2026-11-22 02:29〜2026-11-30 23:49 | 11.0.13〜11.0.61 | 6 |
| `entrypoint:scripts/merged-steps.py` | ndf worktree merged | 44 | 2026-11-22 02:48〜2026-11-29 14:59 | 11.0.13〜11.0.54 | 3 |
| `entrypoint:scripts/mode-materials.py` | ndf materials | 6 | 2026-11-25 00:11〜2026-11-30 07:31 | 11.0.35〜11.0.60 | 3 |
| `entrypoint:scripts/mvv-gate.py` | ndf records mvv | 309 | 2026-11-21 02:00〜2026-12-01 02:37 | 11.0.13〜11.0.63 | 28 |
| `entrypoint:scripts/parallel.py` | ndf lanes release, ndf lanes start, ndf lanes wait | 1284 | 2026-11-21 01:42〜2026-12-01 07:05 | 11.0.13〜11.1.1 | 14 |
| `entrypoint:scripts/plan-to-spec-steps.py` | ndf records spec | 71 | 2026-11-21 01:46〜2026-12-01 00:34 | 11.0.13〜11.0.63 | 21 |
| `entrypoint:scripts/progress-record.sh` | ndf progress finish, ndf progress new | 561 | 2026-11-21 01:43〜2026-12-01 05:29 | 11.0.13〜11.1.0 | 23 |
| `entrypoint:scripts/project-decl.py` | ndf project check, ndf project measure, ndf project write | 131 | 2026-11-21 01:43〜2026-12-01 00:52 | 11.0.13〜11.0.63 | 6 |
| `entrypoint:scripts/project-mvv.py` | ndf records preflight | 2 | 2026-11-24 02:52〜2026-11-27 02:30 | 11.0.27〜11.0.44 | 2 |
| `entrypoint:scripts/refactor-scope.py` | ndf refactor scope-args | 13 | 2026-11-21 06:51〜2026-11-27 00:29 | 11.0.13〜11.0.43 | 1 |
| `entrypoint:scripts/relay.py` | ndf relay run, ndf relay spawn | 76 | 2026-11-21 12:20〜2026-12-01 01:49 | 11.0.13〜11.0.63 | 4 |
| `entrypoint:scripts/release-steps.py` | ndf release-steps answer, ndf release-steps materials | 74 | 2026-11-22 20:39〜2026-12-01 07:13 | 11.0.15〜11.1.1 | 8 |
| `entrypoint:scripts/release-verification-steps.py` | ndf release-steps verification-record | 27 | 2026-11-22 02:35〜2026-12-01 06:14 | 11.0.14〜11.1.1 | 3 |
| `entrypoint:scripts/spec-copy.py` | ndf records requirements | 79 | 2026-11-28 03:31〜2026-12-01 04:32 | 11.0.51〜11.1.0 | 11 |
| `entrypoint:scripts/sprint-close.py` | ndf records close-check, ndf records close-release | 22 | 2026-11-22 02:43〜2026-12-01 04:35 | 11.0.14〜11.1.0 | 4 |
| `entrypoint:scripts/sprint-state.py` | ndf progress next, ndf progress show | 1596 | 2026-11-21 01:43〜2026-12-01 07:09 | 11.0.13〜11.1.1 | 29 |
| `entrypoint:scripts/stage-skills.py` | ndf worker prepare | 199 | 2026-11-23 14:59〜2026-11-27 18:06 | 11.0.22〜11.0.49 | 8 |
| `entrypoint:scripts/state-home.py` | ndf places path | 10 | 2026-11-23 07:12〜2026-11-30 16:03 | 11.0.15〜11.0.61 | 1 |
| `entrypoint:scripts/statusline-switch.sh` | ndf statusline ensure | 1 | 2026-11-21 11:42〜2026-11-21 11:42 | 11.0.13〜11.0.13 | 1 |
| `entrypoint:scripts/statusline.sh` | ndf statusline ensure | 1 | 2026-11-21 11:42〜2026-11-21 11:42 | 11.0.13〜11.0.13 | 1 |
| `entrypoint:scripts/supervise.py` | ndf plan next, ndf plan queue | 150 | 2026-11-21 02:04〜2026-12-01 06:12 | 11.0.13〜11.1.1 | 13 |
| `entrypoint:scripts/training-optout.py` | ndf training check | 19 | 2026-11-21 05:06〜2026-11-27 07:28 | 11.0.13〜11.0.43 | 1 |
| `entrypoint:scripts/usage-report.py` | ndf records usage | 9 | 2026-11-21 01:46〜2026-11-27 17:20 | 11.0.13〜11.0.48 | 2 |
| `entrypoint:scripts/wait-notify.py` | ndf notify send | 1 | 2026-11-24 13:20〜2026-11-24 13:20 | 11.0.32〜11.0.32 | 1 |
| `entrypoint:scripts/worktree-deps.sh` | ndf worktree deps | 2 | 2026-11-22 01:01〜2026-11-28 03:18 | 11.0.13〜11.0.51 | 2 |
| `entrypoint:scripts/worktree-setup.sh` | ndf worktree init | 21 | 2026-11-21 01:52〜2026-11-30 00:09 | 11.0.13〜11.0.57 | 2 |
| `entrypoint:scripts/worktree-testenv.sh` | ndf worktree testenv | 2 | 2026-11-30 00:14〜2026-11-30 00:20 | 11.0.57〜11.0.57 | 1 |
| `entrypoint:skills/backlog-refinement/scripts/upkeep.py` | ndf issues apply, ndf issues candidates | 56 | 2026-11-21 15:42〜2026-11-28 09:44 | 11.0.13〜11.0.52 | 1 |
| `entrypoint:skills/cross-refactoring/scripts/drive.py` | ndf refactor run | 57 | 2026-11-21 06:51〜2026-12-01 06:22 | 11.0.13〜11.0.63 | 5 |
| `entrypoint:skills/cross-refactoring/scripts/launch-cli.sh` | ndf refactor run | 57 | 2026-11-21 06:51〜2026-12-01 06:22 | 11.0.13〜11.0.63 | 5 |
| `entrypoint:skills/cross-refactoring/scripts/prepare-worktrees.sh` | ndf refactor run | 57 | 2026-11-21 06:51〜2026-12-01 06:22 | 11.0.13〜11.0.63 | 5 |
| `entrypoint:skills/cross-refactoring/scripts/refactor.py` | ndf refactor state | 19 | 2026-11-21 12:41〜2026-11-27 21:16 | 11.0.13〜11.0.49 | 2 |
| `entrypoint:skills/cross-review/scripts/drive.py` | ndf cross-review run | 480 | 2026-11-21 02:04〜2026-12-01 07:11 | 11.0.13〜11.0.63 | 17 |
| `entrypoint:skills/cross-review/scripts/launch-codex.sh` | ndf cross-review run | 480 | 2026-11-21 02:04〜2026-12-01 07:11 | 11.0.13〜11.0.63 | 17 |
| `entrypoint:skills/cross-review/scripts/launch-reviewer.sh` | ndf cross-review run | 480 | 2026-11-21 02:04〜2026-12-01 07:11 | 11.0.13〜11.0.63 | 17 |
| `entrypoint:skills/cross-review/scripts/state.py` | ndf cross-review state-file | 30 | 2026-11-21 06:18〜2026-11-29 11:48 | 11.0.13〜11.0.54 | 3 |
| `entrypoint:skills/cross-review/scripts/wait-review.sh` | ndf cross-review run | 480 | 2026-11-21 02:04〜2026-12-01 07:11 | 11.0.13〜11.0.63 | 17 |
| `entrypoint:skills/development-workflow/scripts/stage-check.sh` | ndf progress check | 278 | 2026-11-21 01:46〜2026-12-01 01:47 | 11.0.13〜11.0.63 | 9 |
| `entrypoint:skills/external-ai/scripts/external-ai.py` | ndf delegate-run | 19 | 2026-11-27 07:28〜2026-11-28 02:48 | 11.0.43〜11.0.51 | 2 |
| `entrypoint:skills/google-workspace/scripts/gws-check.py` | ndf records gws-check | 2 | 2026-11-24 04:19〜2026-11-29 18:43 | 11.0.27〜11.0.52 | 2 |
| `entrypoint:skills/skill-stats/scripts/skill-stats.py` | SKILL.md の読み込み: skill-stats, Skill skill-stats | 4 | 2026-11-23 23:04〜2026-11-26 01:18 | 11.0.26〜11.0.39 | 2 |
| `from-issue:3365` | ndf answer list, ndf lanes question | 24 | 2026-11-21 02:51〜2026-12-01 05:18 | 11.0.13〜11.1.0 | 7 |
| `from-issue:3569-design-results` | ndf plan units | 102 | 2026-11-23 18:23〜2026-12-01 06:18 | 11.0.24〜11.1.0 | 11 |
| `from-issue:3569-handoff-note` | ndf records handoff | 63 | 2026-11-22 02:29〜2026-11-30 23:49 | 11.0.13〜11.0.61 | 6 |
| `from-issue:3569-queue-answer-hold` | ndf plan queue | 105 | 2026-11-21 02:04〜2026-12-01 06:12 | 11.0.13〜11.1.1 | 5 |
| `from-issue:3569-sprint-close-plan` | ndf records close-check | 15 | 2026-11-22 02:43〜2026-11-29 17:59 | 11.0.14〜11.0.54 | 4 |
| `manifest:claude-skills.txt` | Skill development-workflow | 218 | 2026-11-20 13:32〜2026-12-01 07:07 | 11.0.13〜11.1.1 | 4 |
| `skill:backlog-refinement` | SKILL.md の読み込み: backlog-refinement, Skill backlog-refinement | 7 | 2026-11-21 15:42〜2026-11-26 01:26 | 11.0.13〜11.0.41 | 1 |
| `skill:cross-refactoring` | SKILL.md の読み込み: cross-refactoring, Skill cross-refactoring | 11 | 2026-11-21 06:51〜2026-11-27 00:29 | 11.0.13〜11.0.43 | 1 |
| `skill:cross-review` | SKILL.md の読み込み: cross-review, Skill cross-review | 81 | 2026-11-21 02:04〜2026-11-30 04:05 | 11.0.13〜11.0.58 | 8 |
| `skill:decision-request` | SKILL.md の読み込み: decision-request, Skill decision-request | 3 | 2026-11-27 17:59〜2026-12-01 03:49 | 11.0.50〜11.0.63 | 1 |
| `skill:design` | SKILL.md の読み込み: design, Skill design | 77 | 2026-11-21 01:52〜2026-12-01 02:40 | 11.0.13〜11.0.63 | 27 |
| `skill:development-workflow` | SKILL.md の読み込み: development-workflow, Skill development-workflow | 218 | 2026-11-20 13:32〜2026-12-01 07:07 | 11.0.13〜11.1.1 | 4 |
| `skill:document-rebuild` | SKILL.md の読み込み: document-rebuild, Skill document-rebuild | 159 | 2026-11-21 01:59〜2026-12-01 07:10 | 11.0.13〜11.1.0 | 27 |
| `skill:document-style` | SKILL.md の読み込み: document-style, Skill document-style | 204 | 2026-11-21 01:49〜2026-12-01 03:11 | 11.0.13〜11.0.63 | 27 |
| `skill:external-ai` | SKILL.md の読み込み: external-ai, Skill external-ai | 1 | 2026-11-26 02:02〜2026-11-26 02:02 | 11.0.39〜11.0.39 | 1 |
| `skill:fix` | SKILL.md の読み込み: fix, Skill fix | 1 | 2026-11-29 13:35〜2026-11-29 13:35 | 11.0.52〜11.0.52 | 1 |
| `skill:implementation-plan` | SKILL.md の読み込み: implementation-plan, Skill implementation-plan | 28 | 2026-11-21 04:56〜2026-12-01 02:50 | 11.0.13〜11.0.63 | 19 |
| `skill:install-wrapper` | SKILL.md の読み込み: install-wrapper, Skill install-wrapper | 5 | 2026-11-22 12:50〜2026-11-25 21:35 | 11.0.15〜11.0.38 | 1 |
| `skill:investigation-rules` | SKILL.md の読み込み: investigation-rules, Skill investigation-rules | 1 | 2026-11-23 12:20〜2026-11-23 12:20 | 11.0.22〜11.0.22 | 1 |
| `skill:logging-guidelines` | SKILL.md の読み込み: logging-guidelines, Skill logging-guidelines | 86 | 2026-11-21 05:18〜2026-11-30 16:26 | 11.0.13〜11.0.61 | 20 |
| `skill:merged` | SKILL.md の読み込み: merged, Skill merged | 2 | 2026-11-24 01:56〜2026-11-25 14:14 | 11.0.26〜11.0.36 | 1 |
| `skill:out-of-scope` | SKILL.md の読み込み: out-of-scope, Skill out-of-scope | 51 | 2026-11-21 02:00〜2026-12-01 03:49 | 11.0.13〜11.0.63 | 10 |
| `skill:plan-to-spec` | SKILL.md の読み込み: plan-to-spec, Skill plan-to-spec | 5 | 2026-11-24 01:29〜2026-11-26 02:19 | 11.0.26〜11.0.39 | 2 |
| `skill:pr` | SKILL.md の読み込み: pr, Skill pr | 14 | 2026-11-21 11:23〜2026-11-24 09:07 | 11.0.13〜11.0.29 | 1 |
| `skill:progress-tracking` | SKILL.md の読み込み: progress-tracking, Skill progress-tracking | 3 | 2026-11-29 11:59〜2026-11-29 21:47 | 11.0.54〜11.0.57 | 1 |
| `skill:quality-gates` | SKILL.md の読み込み: quality-gates, Skill quality-gates | 1 | 2026-11-23 06:47〜2026-11-23 06:47 | 11.0.15〜11.0.15 | 1 |
| `skill:release` | SKILL.md の読み込み: release, Skill release | 38 | 2026-11-21 10:21〜2026-12-01 05:56 | 11.0.13〜11.1.1 | 3 |
| `skill:release-verification` | SKILL.md の読み込み: release-verification, Skill release-verification | 13 | 2026-11-22 02:27〜2026-12-01 04:25 | 11.0.14〜11.1.0 | 1 |
| `skill:requirements-design` | SKILL.md の読み込み: requirements-design, Skill requirements-design | 52 | 2026-11-21 01:45〜2026-12-01 01:42 | 11.0.13〜11.0.63 | 1 |
| `skill:restart` | SKILL.md の読み込み: restart, Skill restart | 11 | 2026-11-21 16:43〜2026-11-30 11:37 | 11.0.13〜11.0.61 | 1 |
| `skill:retrospective` | SKILL.md の読み込み: retrospective, Skill retrospective | 7 | 2026-11-21 15:39〜2026-12-01 04:35 | 11.0.13〜11.1.0 | 2 |
| `skill:skill-stats` | SKILL.md の読み込み: skill-stats, Skill skill-stats | 4 | 2026-11-23 23:04〜2026-11-26 01:18 | 11.0.26〜11.0.39 | 2 |
| `skill:worktree` | SKILL.md の読み込み: worktree, Skill worktree | 18 | 2026-11-21 01:52〜2026-12-01 00:50 | 11.0.13〜11.0.63 | 2 |

<a id="hook-output"></a>
## 会話に残った hook の出力（hook-output）

hook が Tool を止めた・案内した・停止を押し返したときに会話の記録へ残る文を、行の判定が働いた根拠にした。レーンとバージョンは、その文が残った会話から上の「tx」と同じ方法で決めた。

| 行 | 数えた出力 | 件数 | 期間（UTC） | バージョン | レーンの数 |
| --- | --- | --- | --- | --- | --- |
| `entrypoint:scripts/hook.py` | hook の出力: 「NDF のコマンドをシェルでつないだ」 | 1064 | 2026-11-21 01:43〜2026-12-01 07:09 | 11.0.13〜11.1.1 | 30 |
| `entrypoint:skills/development-workflow/scripts/workflow-guard.sh` | hook の出力: 「gh pr merge が本番チャネルへのマージかを確かめられない」 | 6 | 2026-11-23 22:57〜2026-11-28 02:31 | 11.0.26〜11.0.50 | 4 |
| `hook-judgment:scripts/hook_lib/ask_guard.py` | hook の出力: 「判断を求める質問を止めた（no_record）」 | 11 | 2026-11-24 23:09〜2026-11-30 08:10 | 11.0.33〜11.0.59 | 4 |
| `hook-judgment:scripts/hook_lib/ci_test_guard.py` | hook の出力: 「の中で全体テスト」 | 10 | 2026-11-24 23:40〜2026-12-01 04:34 | 11.0.33〜11.1.0 | 9 |
| `hook-judgment:scripts/hook_lib/shell_checks.py` | hook の出力: 「NDF のコマンドをシェルでつないだ」 | 1064 | 2026-11-21 01:43〜2026-12-01 07:09 | 11.0.13〜11.1.1 | 30 |
| `hook-judgment:scripts/hook_lib/token_guard.py` | hook の出力: 「ループの中で sleep して待つ」 | 51 | 2026-11-21 02:01〜2026-11-30 13:49 | 11.0.13〜11.0.61 | 11 |
| `hook-judgment:scripts/hook_lib/words.py` | hook の出力: 「ループの中で NDF のコマンドを打って待つ」 | 279 | 2026-11-21 01:45〜2026-12-01 06:19 | 11.0.13〜11.0.63 | 26 |
| `hook:claude:PostToolUse` | hook の出力: 「文脈の量が判断開始の値」 | 289 | 2026-11-23 11:32〜2026-12-01 07:06 | 11.0.13〜11.1.0 | 22 |
| `hook:claude:PreToolUse` | hook の出力: 「NDF のコマンドをシェルでつないだ」 | 1064 | 2026-11-21 01:43〜2026-12-01 07:09 | 11.0.13〜11.1.1 | 30 |
| `hook:claude:Stop` | hook の出力: 停止の押し返し（Stop hook feedback）のうち「本文で人の回答を待って終えた」応答を押し返したもの | 431 | 2026-11-21 03:39〜2026-12-01 06:19 | 11.0.13〜11.0.63 | 28 |

<a id="hooks"></a>
## hook の判定の記録（hooks）

hook の判定の記録は、事象・guard ごとの判定（通す・止める・案内する・押し返す）を 1 行ずつ持つ。バージョン・セッション・レーンの欄は無いので、レーンは `organizer` と書き、バージョンは次のとおりに決めた。

- Claude Code: 2026-11-29 02:44〜04:03 UTC の行だけを使った。この時間帯の中継の記録の起動はすべて 11.0.52 で、11.0.53 の公開（同日 07:30 UTC）より前である
- Codex: Codex の導入先にある NDF は 11.0.14 だけである（導入先のプラグインの `plugin.json` の `version`）。hook の記録を書く処理は 11.0.14 にもある

| ランタイム | 事象 | 件数（3 日間） | 判定 |
| --- | --- | --- | --- |
| claude | SessionStart | 547 | 通す 547 |
| claude | SessionEnd | 490 | 通す 490 |
| claude | UserPromptSubmit | 1,950 | 通す 1,950 |
| claude | PreToolUse | 36,399 | 通す 35,609・止める 787・案内 3 |
| claude | PostToolUse | 34,670 | 通す 34,622・案内 48 |
| claude | PermissionRequest | 158 | 通す 158 |
| claude | Notification | 792 | 通す 792 |
| claude | Stop | 1,906 | 通す 1,725・押し返す 171・上限 10 |
| claude | StopFailure | 22 | 通す 22 |
| claude | SubagentStop | 828 | 通す 828 |
| codex | SessionStart | 802 | 通す 802 |
| codex | UserPromptSubmit | 806 | 通す 806 |
| codex | PreToolUse | 5,604 | 通す 5,604 |
| codex | PostToolUse | 5,602 | 通す 5,602 |
| codex | Stop | 246 | 通す 244・押し返す 2 |
| codex | SessionEnd | 806 | 通す 806 |
| codex | PermissionRequest | 0 | 記録なし |

止めた・案内した・押し返した guard（Claude Code）:

| guard | 判定 | 件数 | 期間（UTC） |
| --- | --- | --- | --- |
| `script-chain` | 止める | 640 | 11-29 02:47〜12-01 07:12 |
| `rm-variable` | 止める | 49 | 11-29 07:26〜12-01 06:07 |
| `read-repeat` | 止める 32・案内 3 | 35 | 11-29 05:46〜12-01 02:28 |
| `sleep` | 止める | 28 | 11-29 02:47〜12-01 00:30 |
| `heredoc` | 止める | 13 | 11-29 09:59〜12-01 05:40 |
| `reading-check` | 止める | 13 | 11-29 03:42〜12-01 05:34 |
| `full-test` | 止める | 11 | 11-29 15:37〜12-01 04:34 |
| `merge-production` | 止める | 6 | 11-29 14:59〜12-01 04:29 |
| `process-wait` | 止める | 5 | 11-29 08:46〜11-30 04:46 |
| `context-limit` | 止める 4・案内 48 | 52 | 11-29 03:55〜12-01 07:06 |
| `stop-wait` | 押し返す | 180 | 11-29 02:48〜12-01 06:19 |
| `relay-marker` | 押し返す | 1 | 11-29 03:09 |

締め切り（`deadline`）で判定を打ち切った行は 73 件（Claude Code 71・Codex 2）で、どれも Tool の呼び出しを止めずに通した。

行の代表に使った時刻（UTC）:

| 行 | 使った行の事象 | 時刻 |
| --- | --- | --- |
| `hook:claude:SessionStart` | SessionStart | 2026-11-29 02:44:09 |
| `hook:claude:SessionEnd` | SessionEnd | 2026-11-29 02:44:22 |
| `hook:claude:UserPromptSubmit` | UserPromptSubmit | 2026-11-29 02:44:52 |
| `hook:claude:Notification` | Notification | 2026-11-29 02:49:12 |
| `hook:claude:SubagentStop` | SubagentStop | 2026-11-29 02:49:37 |
| `hook:claude:PermissionRequest` | PermissionRequest | 2026-11-29 02:59:49 |
| `hook:claude:StopFailure` | StopFailure | 2026-11-29 03:09:39 |
| `entrypoint:scripts/hook-env.py` | SessionStart | 2026-11-29 02:44:09 |
| `entrypoint:scripts/usage-subagent.py` | SubagentStop | 2026-11-29 02:49:37 |
| `hook-judgment:scripts/hook_lib/context_markers.py` | guard:relay-marker:pushback | 2026-11-29 03:09:46 |
| `hook-judgment:scripts/hook_lib/deadline.py` | deadline | 2026-11-29 02:51:51 |
| `hook-judgment:scripts/hook_lib/payload.py` | Codex の PreToolUse | 2026-11-29 02:45:25 |
| `hook:codex:PreToolUse` | Codex の PreToolUse | 2026-11-29 02:45:25 |
| `hook:codex:SessionStart` | Codex の SessionStart | 2026-11-29 02:45:20 |
| `hook:codex:Stop` | Codex の Stop | 2026-11-29 02:45:27 |

<a id="relay"></a>
## 中継の記録（relay）

中継（claude を包んで常駐するプロセス）がレーンごとに書く記録である。行の `launched` がその区間で起動した NDF のバージョンを持つ。

| 種類 | 件数 | 中身 |
| --- | --- | --- |
| 次のセグメントへの切り替え（`switch`） | 23 | 最後の応答が次のセグメントのブロック（引継ぎ）を持ち、新しい会話へ切り替えた |
| アカウントの選び直し（`account`） | 123 | うち、利用上限に当たったアカウントから登録済みの別のアカウントへ替えて再開したもの 7 件（2026-11-29 17:47〜2026-11-30 16:53）、使用率が閾値の外側になって替えたもの 8 件、利用上限に当たり替える先が無く従量の接続で再開したもの 16 件。残りの 92 件は区間の始めの選択 |
| 上限の待ち（`wait_reset`） | 18 | 替える先が無く、リセットの後に同じアカウントで再開する |
| プラグインの更新（`plugin_update`） | 92 | 上げた 1・最新だった 59・同じ会話を続けるので飛ばした 32 |

行の代表:

| 行・機能 | レーン | 時刻（UTC） | 起動したバージョン | 中身 |
| --- | --- | --- | --- | --- |
| `entrypoint:scripts/relay.py`・`from-issue:3368` | lorg | 2026-11-30 19:30:12 | 11.0.61 | 次のセグメントへの切り替え。直後に新しい区間を同じ版で起動した |
| `account-switch` | lplace | 2026-11-29 23:10:20 | 11.0.57 | 利用上限に当たったアカウントから、登録済みの別のアカウント（使用率 29%）へ替えて再開した |
