# スプリントブランチにだけあるコミットで止まった工程を続ける

**`ndf progress next`・`wait` の失敗の原因が `held_commits` で、`metrics.recovery` に `held` があるときに読む。**
設計 PR は公開のリポジトリにあるので、リモートのスプリントブランチにだけあるコミットは、承認なしにマージしない。
操作はすべて `ndf progress recover` が行う。Git のコマンドを手で打たない。

## 質問の仕方

次の順に進める。1 の記録は、ほかの判断の質問では任意だが、この復旧では必須である。記録が無いと、利用者が承認しても `recover` が
回答を受けない。会話・並列開発のレーン・人のいない実行のどれでも、質問を出す側が作る。

1. `metrics.recovery` の `questions` を変えずに使い、`development-workflow` の `references/approval-request.md` の
   [「判断の質問」](../../development-workflow/references/approval-request.md#判断の質問) の手順で読み手役に確認させ、
   `ndf records reading add --file <JSON>` で記録する
2. 同じ `questions` を、`development-workflow` の `references/asking.md` のレッドラインの手順で出す。`metadata.source` は `ask_source` にする

コミットの中身は、質問に載る `git show <SHA>` で利用者が手元で確かめる。

| 順 | 区分 | 選択肢 | `recover` がすること |
| --- | --- | --- | --- |
| 1. 公開の設計 PR に載せてよいか | `ndf-ask:redline:P4` | `include`（載せてよい） | 2 つの先頭をマージしたコミットを作り、2 つの git ref へ送って工程を再実行する |
| | | `keep_private`（載せない） | 記録だけ。結果が次の質問を返す |
| 2. リモートのスプリントブランチの履歴を書き換えてよいか | `ndf-ask:redline:C4` | `exclude`（書き換えてよい） | 対象のコミットを退避先（`backup_ref`）へ残し、スプリントブランチを戻して再実行する |
| | | `hold`（書き換えない） | 記録だけ。工程は止まったまま |

対象のコミットが手元だけにあり、`held.commits` が空の停止では、質問 2 は無い。リモートのスプリントブランチに外すものが無いためである。
`keep_private` の結果の `summary` が示すコミットを、利用者が手元の HEAD から外した後に、同じ `summary` の `ndf progress retry` を打つ。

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
- 人のいない実行: 上の 1 の記録を作り、セグメントの報告に `結果: 判断が要る` と、今の質問の区分（`ask_source`）・質問・
  判断の材料（`metrics.recovery` の `pr` と `held`）を書いて終える。人が「載せない」と回答したら、次のセグメントの conductor が
  `keep_private` を打つ。質問 2 が返れば、同じように記録を作り、その区分で報告して終える。回答の無いまま、どの選択肢も打たない

## 断られたとき・中断したとき

| 結果 | すること |
| --- | --- |
| `next` に `retry` がある（push 先・先頭・退避先が停止の時と違う） | 理由を利用者に伝え、`next` で工程を再実行する。再び止まれば、新しい停止の質問で再び質問する |
| 原因を除けば続く（手元の無視対象のファイル・別の clone・push の拒否・通信や認証の失敗） | 利用者に原因を伝え、除かれたら**同じ** `recover` を再実行する |
| マージが衝突した | 利用者が手元で更新前の SHA をマージして衝突を解き、コミットした後に `ndf progress retry` |
| URL が認証情報を含む | 利用者に credential helper への移し替えを頼み、同じ `recover` を再実行する |
| push 先との通信が時間の上限（`progress.recover-git`）までに終わらない | 通信できる状態か確かめ、同じ `recover` を再実行する。済んだ操作は記録から飛ばす |
| 途中で中断した | 同じ `recover` を再実行する。済んだ操作は記録から飛ばす |
