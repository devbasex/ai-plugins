---
name: session-transfer
description: "Transfer running ndf supervisor work to another session, PC or container, or receive it（別のセッションへ引き継いで・新しいセッションを作って続けて・別の PC で続けて）. Use when asked to hand work over to a new or different session, or to receive it. Not for restarting the same conversation."
allowed-tools:
  - Read
  - Bash
---

# 別のセッションへ引き継ぐ

手順の SSOT は [session-transfer.md](../development-workflow/references/session-transfer.md) である。**初めに全体を読み、書いてあるコマンドをその順で打つ。** コマンドの一覧やソースを探して、手順を組み立てない。

例: 「別のセッションへ引き継いで」と頼まれた。SSOT の「使い分け」で一部だけを渡す形に決め、`ndf supervisor --status` を打って、渡す Issue と元が終わらせる Issue を分ける。

| 頼まれたこと | 始める所 |
| --- | --- |
| 別のセッション・別の PC へ渡す | 「使い分け」で形を決めてから「渡す手順」。最初の操作は `ndf supervisor --status` |
| 渡された Issue を受け取る（最初の文に「ndf supervisor の引き渡し」がある） | 「受け取る手順」 |
| 渡したものを戻す・途中で失敗した | 「途中で失敗したとき」 |

- 「渡した後に確かめること」の 2 つを満たすまで、引き継ぎが済んだと報告しない
- 同じ作業場所で会話だけを新しくする・プラグインの更新を効かせるときは、この Skill でなく `restart` を使う
