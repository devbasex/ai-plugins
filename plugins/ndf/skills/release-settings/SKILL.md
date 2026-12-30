---
name: release-settings
description: "Decide how a repository branches and releases: trunk or develop, version tags, where releases go, and write the branch strategy. Use when choosing or changing that form, not when releasing now（リリースの形を決めたい・ブランチの運用を決める・developを使うか・タグの付け方）."
allowed-tools:
  - Bash
  - Read
---

# ブランチの運用とリリースの形を決める

**初めに [設定を見直す手順](../development-workflow/references/settings-choice.md) の全体を読み、そのとおりに進める。** ここは、見る項目と始めるコマンドだけを持つ。

例: 「開発用のブランチは必要か」と聞かれた。`ndf project branch-strategy measure` で今の使い方を測り、`release_strategy` の値の意味を示して、人が選ぶ。

| 頼まれたこと | 見る項目・始めるコマンド |
| --- | --- |
| 新しいリポジトリの形を決める | `ndf project branch-strategy init --kind <種類> --dry-run` |
| 使っているリポジトリの形を設定に書く | `ndf project branch-strategy measure`（履歴と文書を測る。書かない） |
| 開発のブランチを本番のブランチと分けるか | `ndf settings schema project.branch_strategy.release_strategy` |
| タグの付け方・バージョン番号の持ち方・届け先 | `branch_strategy` の `release` |

- 質問への回答・差分・書き込みの順は、[解析の手順の「ブランチ戦略の設定」](../development-workflow/references/project-analysis.md#ブランチ戦略の設定) に従う
- 設定した形で新しいバージョンを出すときは、この Skill でなく `release` を使う
