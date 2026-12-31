---
name: ndf-setup
description: "Set up NDF in a repository for the first time: choose the phase and the branch strategy with the user. Use when a repository starts using NDF or has no phase setting（NDFを使い始めたい・このリポジトリにNDFを入れる・初期設定・段階を決める）."
allowed-tools:
  - Bash
  - Read
---

# リポジトリで NDF を使い始める

**初めに [設定を見直す手順](../development-workflow/references/settings-choice.md) の全体を読み、そのとおりに進める。** ここは、見る項目と順だけを持つ。

例: 作る人だけが使うリポジトリで「NDF を使い始めたい」と頼まれた。`ndf project phase` で、コミットの数・リリースの有無などの事実と推す値 `initial` を得て、質問で示す。人が `initial` を選んだら書く。

| 順 | 決めること | 見る項目・始めるコマンド |
| --- | --- | --- |
| 1 | リポジトリの段階 | `ndf project phase`（下の「段階を選んでもらう」） |
| 2 | ブランチの運用とリリースの形 | Skill `release-settings` |
| 3 | テストと CI のコマンドなど、測って決まる設定 | [project-analysis.md](../development-workflow/references/project-analysis.md) |
| 4 | テストと画面を確かめる環境 | Skill `local-env`（設定 `verify.environments`） |

- 新しいかほとんど空のリポジトリの段階は、NDF が会話か計画の始まりに自動で `initial` にして 1 回知らせる。もう `phase` があれば、1 は人が変えたいときだけ行う
- `.ndf/` が無ければ、作らずに人へ確かめる。頼まれていないリポジトリに NDF の設定を足さない
- 1 と 2 を決めれば使い始められる。3 と 4 は、必要になってから足してよい

## 段階を選んでもらう

`ndf project phase` は、変更の履歴・リリース・デプロイ・CI の設定・使う人の跡などを調べ、判定（`verdict`）・事実（`facts`）・推す値（`recommended`）・
質問の下書き（`question`）を返す。リポジトリも設定も変えない。

1. 結果の `items[0].question` を JSON のファイルに書く。README などに使う人の記述があれば、`findings` に出どころを添えて足してよい。推す値は替えず、
   合わないと見たら、理由を `findings` に書く

   ```bash
   TMP="$(mktemp -d)"
   ndf project phase | tail -n 1 | python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["items"][0]["question"], ensure_ascii=False))' > "$TMP/phase.json"
   ndf ask list          # 段階を選ぶ質問がもう待っていれば、新しく出さない
   ndf ask open --language ja --file "$TMP/phase.json"
   ```

   下書きは日本語である。利用者の言語が違えば、`setting` の値のほかの文を訳し、`setting.writes` の `option` を選択肢の名前に合わせる
2. 推す値が `initial` でも、人が選んだ値だけを書く。「今のままにする」なら何も書かない
3. 自動で書いた `initial` の見直しを案内されたら、同じ手順で聞く。取り消したいときは、自動で書いたコミットを revert する。もう一度自動で書くことはない
4. **回答を待つ間も、`phase` を使わない作業は止めない。** 段階が無い間は運用中と同じ扱いで、止まるのは本番へのマージの承認だけである
