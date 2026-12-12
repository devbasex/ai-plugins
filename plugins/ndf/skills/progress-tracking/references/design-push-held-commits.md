# スプリントブランチにだけあるコミットで止まった工程を続ける

**`ndf progress next`・`wait` の失敗の原因が `held_commits` で、`metrics.recovery` に `held` があるときに読む。**
設計 PR は公開のリポジトリにあるので、リモートのスプリントブランチにだけあるコミットは、承認なしにマージしない。
操作はすべて `ndf progress recover` が行う。Git のコマンドを手で打たない。

## 質問の仕方

`metrics.recovery` の `questions` を**変えずに**、`development-workflow` の `references/asking.md` のレッドラインの手順で出す
（`metadata.source` は `ask_source`）。出す前の記録（`ndf records reading add`）が無い回答は `recover` が受けない。
コミットの中身は、質問に載る `git show <SHA>` で利用者が手元で確かめる。

| 順 | 区分 | 選択肢 | `recover` がすること |
| --- | --- | --- | --- |
| 1. 公開の設計 PR に載せてよいか | `ndf-ask:redline:P4` | `include`（載せてよい） | 2 つの先頭をマージしたコミットを作り、2 つの git ref へ送って工程を再実行する |
| | | `keep_private`（載せない） | 記録だけ。結果が次の質問を返す |
| 2. リモートのスプリントブランチの履歴を書き換えてよいか | `ndf-ask:redline:C4` | `exclude`（書き換えてよい） | 対象のコミットを退避先（`backup_ref`）へ残し、スプリントブランチを戻して再実行する |
| | | `hold`（書き換えない） | 記録だけ。工程は止まったまま |

## 回答を打つ

`metrics.recovery` の `choices` の `command` に回答の値を入れて打つ。`--answer` は回答の文、`--by` は回答者、`--via` は
会話なら `chat`、レーンでは `lane` にして `--answer-id` に質問のリクエストの ID を渡す（レーンは `chat` を受けない）。
`command` が `pending` だけなら、そのコマンドをそのまま打つ。

## `hold` の後

利用者が回答を変えると伝えるまで、自分から質問し直さない。工程に依らない作業を進め、止まった工程・対象のコミットの SHA・
利用者の手段（自分でコミットを外して `ndf progress retry`、または回答を変える）を報告に書く。回答を変えると伝えられたら、
`ndf progress recover <ID> <工程> --stop <停止> --reask include`（か `exclude`）を打ち、返った質問を同じ手順で出して回答する。

## 並列開発のレーンと人のいない実行

- レーン: 2 つの質問は hook `ask-forward` がオーガナイザーへ写す。回答が届いてから打つ
- 人のいない実行: 今の質問の区分でセグメントを `判断が必要` で終える。人が「載せない」と回答したら、次のセグメントの
  conductor が `keep_private` を打ち、返った質問 2 の区分でセグメントを終える。回答の無いまま、どの選択肢も打たない

## 断られたとき・中断したとき

| 結果 | すること |
| --- | --- |
| `next` に `retry` がある（push 先・先頭・退避先が停止の時と違う） | 理由を利用者に伝え、`next` で工程を再実行する。再び止まれば、新しい停止の質問で再び質問する |
| 原因を除けば続く（手元の無視対象のファイル・別の clone・push の拒否・通信や認証の失敗） | 利用者に原因を伝え、除かれたら**同じ** `recover` を再実行する |
| マージが衝突した | 利用者が手元で更新前の SHA をマージして衝突を解き、コミットした後に `ndf progress retry` |
| URL が認証情報を含む | 利用者に credential helper への移し替えを頼み、同じ `recover` を再実行する |
| 途中で中断した | 同じ `recover` を再実行する。済んだ操作は記録から飛ばす |
