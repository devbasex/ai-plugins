---
name: approval-settings
description: "Change when NDF asks for approval and where it is given: find the setting that makes a run stop and what each value changes. Use when work keeps stopping for approval, or approval should happen on GitHub（承認で止まる・毎回承認を求められる・承認を減らしたい・GitHubで承認したい）."
allowed-tools:
  - Bash
  - Read
---

# 承認の回数と、承認する所を変える

**初めに [設定を見直す手順](../development-workflow/references/settings-choice.md) の全体を読み、そのとおりに進める。** ここは、見る項目だけを持つ。

例: 「PR のたびに承認で止まる」と頼まれた。`ndf project approval` の `cause` で理由の設定を確かめ、`changes` から、承認が減る値を人に示す。

| 頼まれたこと | 見る項目 |
| --- | --- |
| 承認の回数を減らしたい・増やしたい | `project.phase`、本番の環境の `approval`（`deploy_environments`） |
| 承認をリリースのときだけにしたい | `project.branch_strategy.approval.target` |
| 承認する所を変えたい（GitHub で承認したい） | `project.branch_strategy.approval.via` |
| 1 件の Issue だけ、マージの前に確かめたい | `project.branch_strategy.approval.target`（下の「1 件だけ確かめる」） |
| 決まったファイルを変えるときだけ、マージの前に確かめたい | `project.branch_strategy.approval.required_paths`（`approval.target` が `release_pr` でも効く） |
| 作る前の要求の承認・設計の承認で毎回止まる | `ndf settings schema features.design_first` |

- `approval.via` は承認する所を変えるだけで、承認の回数は減らない
- 1 件だけ確かめる: `approval.target` が `production_pr` か、`branch_strategy` が無いときは、設定を変えずに、その Issue へラベル
  `ndf: approve-before-merge` を付ける。`release_pr` では、ラベルを付けても Issue の PR は承認を待たずにベースブランチへ入る。
  ラベルでは確かめられないことを人へ伝え、`approval.target` を見直す
- 承認は済んだのにマージされないなら、Skill `merge-settings` を使う
