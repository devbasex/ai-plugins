# 設定を見直して、人が選んだ値を書く

設定の Skill（`ndf-setup`・`approval-settings`・`merge-settings`・`release-settings`）に共通の手順である。どの項目を見るかは各 Skill が持つ。
項目と値の意味は `ndf settings schema` が返すので、ここにも Skill にも写さない。

## 手順

1. **今の動きを読む。** `ndf project approval` が、Issue の PR と版上げの PR ごとに、承認が必要か（`waits_for`）・マージする主体（`merged_by`）・
   理由になった設定（`cause`）・値を替えると変わること（`changes`）を返す。設定は変わらない
2. **止まっている実行があれば、その結果の `route` を正とする。** 読み方は `ndf project approval` と同じである。`ndf project approval` は手元の
   メインディレクトリの設定を読み、`route` は PR の宛て先のブランチの設定を読むので、手元が古いと回答が違う
   - `route.skill` が null なら、理由は設定でなく Issue の指定か人の求めである。設定を変えずに、理由の文（`cause.text`）を人へ伝える
3. **値の意味を読む。** `ndf settings schema <キー>` が、項目の困りごと（`trouble`）と値ごとの意味（`choices`）を返す
4. **人に値を選んでもらい、書く。** 人が決めるキー（`ndf settings decisions <キー>` の `decider` が `human`。PC と個人の設定のキーなら `--scope pc` も付ける）は、AI が決めて書けない。質問の出し方と書くコマンドは、
   `phase` と `branch_strategy` なら [解析の手順の「守りに関わる設定は人が選ぶ」](project-analysis.md#守りに関わる設定は人が選ぶ)、
   ほかのキーなら [「会話で人が値を指定したとき」](project-analysis.md#会話で人が値を指定したとき) に従う
   - 示す値は、決めることで違う

     | 決めること | 示す値 |
     | --- | --- |
     | Issue の PR と版上げの PR の、承認かマージの待ちを変える | `changes` にあるもの。`changes` は、替えると今の待ちが変わる値だけを載せる |
     | リポジトリの段階（`phase`） | `ndf settings schema project.phase` の `choices` のすべて。推す値と調べた事実は `ndf project phase` が返す。使う人の広さで選んでもらい、`changes` に無い値には、今の待ちは変わらないと添える |
     | ブランチの運用とリリースの形 | `ndf settings schema` の値の意味と、`ndf project branch-strategy` が出す差分 |
     | そのほか | `ndf settings schema <キー>` の `choices` のすべて |

   - `changes` で `loosens` が真の値は、承認が減ると書き添える
   - 食い違いを見たうえで今の値のままと決めたら、`ndf settings decisions <キー>` がその食い違い（`state_mismatch`）に付けた `facts` を、
     `ndf settings decide <キー> --facts '<facts の JSON>'` で前提に残す。同じ食い違いは、その事実が変わるまで出ない
5. **変更を Pull Request で入れる。** worktree で書いてコミットし、ふだんの Pull Request と同じに出す
   - 設定を変える PR 自身は、変える前の設定で扱われる。今の設定で承認が必要なら、この PR にも必要になる

## 変えた後

止まっていた実行は、手元にある宛て先のブランチの写しから設定を読む。設定の PR がマージされたら、`git fetch` で写しを新しくしてから、同じ
コマンド（`ndf run <番号>` か `ndf run --release <幅>`）をもう一度実行する。

```bash
ndf project approval                                          # 今の動きと、替えられる値
ndf settings schema project.branch_strategy.approval.via      # 項目と値の意味
```

## してはいけないこと

- 「会話で承認と送れば進む」と案内する。承認できる所は、今の設定が決める
- 人が選ぶ前に値を書く・`.ndf/project.json` を直に書き換える
