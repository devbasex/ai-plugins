---
name: repository-split
description: "Move an implemented feature of a running project into another repository, new or existing, in 8 stages. Use when asked to split a feature out of a project（この機能を別のリポジトリへ切り出したい・実装済みの機能を新しいリポジトリへ移す・リポジトリを分割する）. Not for creating a brand-new library, only adding a repository, or handing over a session."
allowed-tools:
  - Bash
  - Read
---

# 実装済みの機能を別のリポジトリへ移す

段の順番・次へ進む条件・どちらのリポジトリで直すかは `ndf repo-split` が返す。**自分で順番を組み立てず、返った段の作業をして `done` で残す。** 段ごとの手順は [stages.md](references/stages.md) にある。

例: 「通知の機能を新しいリポジトリへ切り出したい」と頼まれた。移す元に親の Issue #12 を「設計から」で作り、`ndf repo-split start 12 --path src/notify tests/notify` を打つ。`status` が段 1 を返すので、stages.md の段 1 を読み、範囲と戻し方の設計書の承認を受ける。

## 当たらない頼み

- 今は無い機能を、新しいリポジトリにライブラリとして作る
- 機能を移さず、リポジトリを足すだけ
- 計画の Issue を別のセッションへ渡すだけ（Skill `session-transfer`）

## 進め方

| 今の状態 | 打つもの |
| --- | --- |
| これから始める | 移す元に親の Issue を作り、`ndf repo-split start <番号> --path <移すパス>...`（移す先が決まっていれば `--target <owner/name>`） |
| 親の Issue に「リポジトリの分離の進み」の章がある | `ndf repo-split status <番号>` |
| もう移し始めていて、章が無い | `ndf repo-split status --target <owner/name> --path <移すパス>...` で今の段と抜けている段を見てから、`start` で章を作る |

1. `status` の `next`（次にすること）と `gaps`（抜けている段）を読む。抜けている段があれば、先へ進まずにそこから埋める
2. [stages.md](references/stages.md) の「全部の段に当てる決まり」と、その段の章を読んで作業する
3. 条件を満たすたびに `ndf repo-split done <番号> --condition <条件> --evidence <URL か 1 行>` を打つ。断られたら、返った理由を直す
4. `stage` が null になるまで繰り返す。終わったら親の Issue を閉じる

移す機能の直しは、いつも `fix_in` のリポジトリ（`source` は移す元、`target` は移す先）だけに入れる。

## 人へ聞く場面

| 段 | 聞くこと |
| --- | --- |
| 1 | 範囲と戻し方の承認（`ndf run` の設計の承認で受ける） |
| 6 | 一般公開した本番に効く切り替えの直前の承認 |
| 8 | 写しの無いデータか、一般公開した本番のものを消す直前の承認 |
| 5 | 本人しかできないログイン |

ほかに残る人の操作（設定の選択・サービスの登録の確定・読めないシークレットの入れ直し）は、stages.md の「残る人の操作」にある。これ以外は聞かずに進める。

**シークレットの値を、会話・Issue・コマンドの引数に出さない。** 扱うのは名前だけである。
