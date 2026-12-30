---
name: merge-settings
description: "Decide who merges pull requests, NDF or a person, and find why an approved PR is not merged. Use when an approved PR stays open, or merging should become automatic or manual（承認したのにマージされない・自動でマージしてほしい・マージは人がしたい）."
allowed-tools:
  - Bash
  - Read
---

# PR をマージする主体を変える

**初めに [設定を見直す手順](../development-workflow/references/settings-choice.md) の全体を読み、そのとおりに進める。** ここは、見る項目だけを持つ。

例: 「承認したのにマージされない」と頼まれた。`ndf project approval` の `merged_by` が `human` なら、人が GitHub でマージするまで進まないことを伝え、`ndf` に替えたときの違いを示す。

| 起きていること・頼まれたこと | 見る項目 |
| --- | --- |
| だれがマージするかを変えたい | `project.branch_strategy.merge.actor` |
| 検証のブランチだけ、マージする主体を変えたい | `branches.verify` の `merge_actor` |
| 必須のチェックが通らない・終わらない | `ndf settings schema project.ci` の `required_checks` と、PR のチェックの結果 |
| GitHub がレビューの不足でマージを断る（`cause.kind` が `github`） | GitHub の ruleset。`ndf project protect` が、設定との差分を示す（`--digest` を付けなければ変えない） |

- GitHub の ruleset を変えるのは、人が差分を読んで頼んだときだけにする
- 承認を待って止まっているなら、Skill `approval-settings` を使う
