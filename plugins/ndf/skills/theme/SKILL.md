---
name: theme
description: "Discuss an open-ended theme or vision, keeping decisions with reasons and one next question in theme.md. Use when the user wants to think through a vision, direction or rethink that has no fixed end（テーマの相談・構想を考える・方向の見直し・theme.md の続き）."
allowed-tools:
  - Bash(sh *restraint.sh*)
  - Bash(ndf records theme *)
  - Read
  - Write
  - Edit
  - AskUserQuestion
---

# テーマの相談を進め、theme.md に残す

## 例

利用者が「問い合わせの対応を、人が考える仕事だけにしたい。続きを考えたい」と言い、`ops/inquiry/theme.md` がある。

1. `ndf records theme check ops/inquiry/theme.md` で読む。「次に考えること」は「どの種類の問い合わせから始めるかを、1 つに絞る」
!`sh "${CLAUDE_SKILL_DIR}/../restraint.sh" theme one-question-example # コマンドのまま見えるときは、同じ Skill の restraints.md の one-question-example を読む`
3. 利用者が「請求から。件数が一番多く、回答が決まっているものが多いから」と回答した。決めたことと理由がそろったので、theme.md に書く

```markdown
## 決めたことと理由

- 2026-12-16 [本人] 最初は請求の問い合わせから始める
  - 理由: [本人] 件数が一番多く、回答が決まっているものが多い
- 2026-12-15 [本人] 返事の下書きは AI、送るのは担当者にする
  - 理由: [本人] 誤った返事を出したときの影響が大きい
```

4. 「次に考えること」を「請求の問い合わせのうち、AI が下書きしない種類があるか」に書き換え、次の 1 つを問う

## なぜこの Skill があるか

!`sh "${CLAUDE_SKILL_DIR}/../restraint.sh" theme one-question-why # コマンドのまま見えるときは、同じ Skill の restraints.md の one-question-why を読む`

## 使う場面・使わない場面

| 場面 | 使う Skill |
| --- | --- |
| 構想・方向・業務のあり方を、続けて考える | この Skill |
| 作ることが決まり、何を満たせば完了かを決める | `requirements-design` |
| 呼ぶ側が渡した質問の並びを順に聞き、上限のある掘り下げで要件の材料をそろえる | この Skill。下の手順の前に [references/given-questions.md](references/given-questions.md) を読み、それに従う |
| 作業の途中で、人の判断や承認を求める | `decision-request` |

テーマから作業が生まれたら、Issue にして渡す（起票は利用者の指示か、その環境の手順で行う）。渡したら theme.md の「渡したもの」に書く。

## theme.md の形

**形の SSOT は `contracts/domains/theme.json` にあり、ここには写さない。** 頭書き（`id`・`status`）・最初の H1 の名前・H2 のセクション（ねらい・決めたことと理由・まだ決めていないこと・次に考えること・渡したもの）を、表の順に書く。読み手は `ndf records theme check <パス>` で、欠けた部品・表に無い見出し・重なった ID を返す（止めない）。

## 手順

### 1. theme.md を読む

1. 利用者が指したフォルダか theme.md を `ndf records theme check <パス>` で読む。返った `sections` と `missing_parts`・`unknown_sections` を見る。`theme_decisions` は、決めたことごとの決めた人（`decided_by`）と理由を言った人（`reasons` の `by`）を、`principal`（本人）・`ai`・`not_marked`（マーカーが無く分からない）で返す。マーカーの無い前からの行は、推してマーカーを足さない
2. 無ければ、利用者が指したフォルダに theme.md を作る。`id` は `thm_` に UUID を続ける（例 `python3 -c 'import uuid; print("thm_" + uuid.uuid4().hex)'`）。`status` は `active`。名前とねらいは利用者の最初の言葉から書き、まだ決めていない所は空のセクションで置く
3. **続きは theme.md だけから始める。** 前の会話の記録を探さない。「次に考えること」があればそれを最初の質問にし、無ければ「まだ決めていないこと」の 1 つ目から始める

!`sh "${CLAUDE_SKILL_DIR}/../restraint.sh" theme one-question # コマンドのまま見えるときは、同じ Skill の restraints.md の one-question を読む`
- 選択肢は theme.md と会話から立つ案にし、推奨があれば 1 番目に置く。決まった回答の無い質問でも、案を 2 つ以上置く（自由な回答は「その他」で受ける）
- 問う前に、判断の材料（分かっていること・案ごとに変わること）を本文に短く書く（`decision-request` の「示すもの」）
!`sh "${CLAUDE_SKILL_DIR}/../restraint.sh" theme ask-not-decide # コマンドのまま見えるときは、同じ Skill の restraints.md の ask-not-decide を読む`

### 3. 回答を書き分ける

回答を受けるたびに theme.md を書き直す（途中でやめても、次の会話が theme.md から続けられるように）。

「決めたことと理由」に足す行にはマーカーを付ける。決めたことは日付のすぐ後ろに、**決めた人**のマーカーを書く。理由は `理由:` のすぐ後ろに、**理由を言った人**のマーカーを書く。利用者なら `[本人]`、AI なら `[AI]` である。

| 回答 | 書く所 | 決めたことのマーカー | 理由のマーカー |
| --- | --- | --- | --- |
| 利用者が決め、理由も言った | 「決めたことと理由」の一番上に、日付と決めたこと、その下に `理由:` の箇条 | `[本人]` | `[本人]` |
!`sh "${CLAUDE_SKILL_DIR}/../restraint.sh" theme reason-row # コマンドのまま見えるときは、同じ Skill の restraints.md の reason-row を読む`
| 決めきれない・後で考える | 「まだ決めていないこと」に足す | — | — |
!`sh "${CLAUDE_SKILL_DIR}/../restraint.sh" theme proposal-row # コマンドのまま見えるときは、同じ Skill の restraints.md の proposal-row を読む`
| AI の案に、利用者が後から「それでよい」と回答した | 「決めたことと理由」の一番上に、利用者が決めた行として足す。理由は聞き直さず、案に添えた理由を書く。「まだ決めていないこと」の案は消し、AI が決めた前の行は消さない | `[本人]` | 案に添えた AI の理由は `[AI]`、利用者が言った理由は `[本人]` |
| 利用者が、前に決めたことを変えた | 「決めたことと理由」に新しい決定として一番上に足し、理由に何を変えたかを書く。前の行は消さない | `[本人]` | 利用者が言った理由は `[本人]`、AI が書いた理由は `[AI]` |

!`sh "${CLAUDE_SKILL_DIR}/../restraint.sh" theme no-guess # コマンドのまま見えるときは、同じ Skill の restraints.md の no-guess を読む`

### 4. 次に考えることを 1 つ残す

- 回答を書くたびに「次に考えること」を、次に問う 1 つへ書き換える。会話を終えるときも、必ず 1 つ残す
- 「まだ決めていないこと」で、決まると後の質問が減るものを選ぶ
- 終えるときは `ndf records theme check <パス>` を打ち、`missing_parts`・`unknown_sections`・`invalid_fields` が空でなければ直す
- テーマを終えると利用者が決めたら `status` を `done`、しばらく止めるなら `paused` にする
