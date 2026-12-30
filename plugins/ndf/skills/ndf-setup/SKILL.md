---
name: ndf-setup
description: "Set up NDF in a repository for the first time: choose the phase and the branch strategy with the user. Use when a repository starts using NDF or has no phase setting（NDFを使い始めたい・このリポジトリにNDFを入れる・初期設定・段階を決める）."
allowed-tools:
  - Bash
  - Read
---

# リポジトリで NDF を使い始める

**初めに [設定を見直す手順](../development-workflow/references/settings-choice.md) の全体を読み、そのとおりに進める。** ここは、見る項目と順だけを持つ。

例: 作る人だけが使うリポジトリで「NDF を使い始めたい」と頼まれた。`ndf project approval` で、`phase` が無いので承認で止まることと、段階の 3 つの値の意味を示し、人が `initial` を選んだら書く。

| 順 | 決めること | 見る項目・始めるコマンド |
| --- | --- | --- |
| 1 | リポジトリの段階 | `ndf settings schema project.phase` |
| 2 | ブランチの運用とリリースの形 | Skill `release-settings` |
| 3 | テストと CI のコマンドなど、測って決まる設定 | [project-analysis.md](../development-workflow/references/project-analysis.md) |
| 4 | テストと画面を確かめる環境 | Skill `local-env`（設定 `verify.environments`） |

- `.ndf/` が無ければ、作らずに人へ確かめる。頼まれていないリポジトリに NDF の設定を足さない
- 1 と 2 を決めれば使い始められる。3 と 4 は、必要になってから足してよい
