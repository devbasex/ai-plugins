# 設計 PR のレビュー: 設計の検査の直しの後の再レビューが、直したバージョンを読んで「レビューした対象」を返す（#4987）

これまで、設計 PR のレビューで設計の検査の指摘を直した後の再レビューが、レビューした対象を空で返し、工程「ドキュメントレビュー」が `approval_stale` で失敗していた（[要求仕様](./issue-4987-requirements.md)）。この設計では、テンプレート `design-pr-review` で、直したコミットを PR へ push してから再レビューする順に並べ替える。あわせて、再レビューがレビューした対象を返せないときは、前のステップの値で補わずに、返せなかった理由を載せて止める。採らなかった形は決定の記録に、外部の調査は末尾にある。

## 今の姿

要求仕様書（[issue-4987-requirements.md](./issue-4987-requirements.md)。要求の正本）が、2026-11-30 の事象と根本原因を示している。根本原因は、再レビューが push より前に動き、PR の head が直す前のままであることである。

```mermaid
graph TD
    A[review<br/>reviewed を返す] --> B{設計の検査}
    B -->|落ちる| C[検査の直し<br/>手元でコミット]
    C --> D[review-fixed<br/>PR の head は直す前]
    D -->|reviewed が null| B
    B -->|通る| E[push]
    E --> F[工程が reviewed を読む<br/>null なら approval_stale]
```

- テンプレート `design-pr-review`（[design-pr-review.json](../plugins/ndf/contracts/templates/design-pr-review.json)）のステップは、次の順に並ぶ
  - `review` → `design-check` →（落ちれば）`design-check-repeat` → `design-check-fix` → `review-fixed` → `design-check` → … → `push`
- cross-review の `--follow-base` の起動は、起動の時点で、対象の PR の head がレビューするブランチの先頭と同じかを確かめる。確かめられなければ `outputs.reviewed` を `null` にする（[cli_args.py](../plugins/ndf/src/ndf/domains/crossreview/cli_args.py) の `--follow-base` の説明）
- プランの結果の `outputs` は、ステップの `outputs` を後のステップの値が勝つ形で重ねる（[runner.py](../plugins/ndf/src/ndf/core/plan/runner.py)）。`review-fixed` の `null` が `review` の値を上書きする
- 工程の側は、結果に `outputs.reviewed` が無いか `null` なら `approval_stale` で止める。止める処理は [plan_runs.py](../plugins/ndf/src/ndf/progress/plan_runs.py) の `require_reviewed` である。止まり方は正しく、問題は `null` が返ることである

## 文脈と制約

- 工程「設計」のプラン（テンプレート `design`）の再レビューは変えない（`--follow-base` を使わず、同じ現象が起きない。要求仕様の「対象範囲」）
- cross-review の収束の判定とラウンドの数え方は変えない（要求仕様の「対象範囲」）
- 設計の検査が指摘を出さないときは、最初のレビューのレビューした対象がそのまま承認の対象になる（受け入れ条件 4）
- レビューした対象を返せないときに、前のステップの値で承認の対象を補わない（受け入れ条件 3）

## 解き方の全体像

この設計では、設計の検査の直しをコミットした後、まず設計の検査を通す。通ったら PR へ push し、push したバージョンを再レビューする。再レビューは PR の head と手元の先頭が同じ状態で起動する。そのため、直したコミットを head に持つレビューした対象を返す。再レビューの後は設計の検査へ戻り、通れば最後の push で終わる。最後の push は、これまでどおり、リモートの git ref がすでに手元の先頭と同じなら `git push` を打たない（共通の `push` のステップの既存の `probe`）。この設計では、最後の push が拒まれ、その解消でコミットが変わったときも、検査と push を通して新しい head を再レビューしてから終える。再レビューが `null` を返したときは、今と同じく `require_reviewed` が `approval_stale` で止める。この設計では、再レビューのステップが `null` の理由を自分の結果に必ず書き、工程はその理由を停止の理由に載せる。

```mermaid
graph TD
    A[review] --> B{設計の検査}
    B -->|落ちる| C[検査の直し<br/>手元でコミット]
    C --> D{設計の検査}
    D -->|通る| E[push-fixed<br/>直したコミットを PR へ]
    D -->|落ちる| C
    E --> F[review-fixed<br/>直した head を読む]
    F --> B
    B -->|通る| G[push で終える]
```

## 処理の流れ

テンプレート `design-pr-review` のステップを、次の並びにする。`{"use": ...}` は共通のステップの定義（[parts/steps.json](../plugins/ndf/contracts/templates/parts/steps.json)）を使うことを表す。

| 順 | ステップ | 何をするか | 次へ |
| --- | --- | --- | --- |
| 1 | `review`（今のまま） | 設計 PR を cross-review でレビューする | 2。`incomplete` でも 2 |
| 2 | `design-check`（今のまま） | 設計の検査 | 通れば 8、落ちれば 3 |
| 3 | `design-check-repeat`（今のまま） | 同じ原因で落ちた回数を数える | 4 |
| 4 | `design-check-fix`（今のまま。次を 5 に変える） | worker が検査の指摘を直し、手元でコミットする | 5 |
| 5 | `design-check-fixed`（新設。`{"use": "design-check"}` に別の id を付ける） | push の前の設計の検査 | 通れば 6、落ちれば 3 |
| 6 | `push-fixed`（新設。`{"use": "push"}` に別の id を付ける） | 直したコミットを PR へ送る | 成功なら 7、拒まれたら 6a |
| 6a | `fix-push-fixed`（新設。`{"use": "fix-push"}` に別の id を付ける。起動する作業は既存の `fix-push`） | worker が push の拒否の原因（リモートが先へ進んだなど）を解消し、手元でコミットする | 5 |
| 7 | `review-fixed`（`--follow-base`。次は今のまま） | push した head を再レビューする | 2 |
| 8 | `push`（今のまま） | 最後の push。リモートの git ref が手元の先頭と同じなら `git push` を打たずに済む | 成功なら終わり、拒まれたら 9 |
| 9 | `fix-push`（今のまま。次を 2 から 5 に変える） | worker が push の拒否の原因を解消し、手元でコミットする | 5 |

### 最後の push の拒否も再レビューを通す

`fix-push` の次を 5 に変えるのは、最後の push の拒否を解消してコミットが変わったとき、その head を再レビューしてから終えるためである。今のように 2 へ戻すと、2 の検査が通ればそのまま 8 で終わる。レビューした対象は前の head のままになる。

同じスプリントの #4912（[issue-4912-design.md](./issue-4912-design.md)）の設計では、push が設計 PR のブランチ（`pr_branch`）とスプリントブランチ（`branch`）の 2 つの git ref へ同時に送るようになる。すると、設計 PR の git ref が進んでいなくても、スプリントブランチ側の更新が拒まれただけでこの分岐に入る。そのため、この経路も再レビューを通す。

### 2 つの git ref への push の拒否を解消する

`fix-push` と `fix-push-fixed` は、#4912 の 2 つの git ref への push の拒否も解消する。今の作業 `fix-push` の入力は `branch` と `remote` だけで、設計 PR のブランチを知らない。そのため、次の 2 つを足す。

- 作業の定義（[kinds.json](../plugins/ndf/contracts/worker/kinds.json)）の `fix-push` の `optional_inputs` に `design_branch` を足す
  - 差し込み `design_branch` は、設計 PR のブランチ（`pr_branch`）がスプリントブランチ（`branch`）と違うときだけ値を持つ。名前と値を作る条件は、詳細設計の「作業 `fix-push` への設計 PR のブランチの受け渡し」が決める。差し込み `pr_branch` はどのモードでも値を持つので、作業の入力には使わない
- `fix-push` の作業の説明に、次の指示を足す（中身は 1 つで、読みやすいよう手順に分けて示す）。「入力 `design_branch` があれば、push は `branch` と `design_branch` の 2 つの git ref へ同時に送られる。次の順に進める。
  1. 両方のリモートの先頭を取得する
  2. `branch` のリモートに、`design_branch` のリモートにも手元の HEAD にも無いコミットがあれば、取り込まない（取り込むと、次の push でそのコミットが設計 PR へ送られるため）。何もコミットせず、結果の原因を `held_commits` にし、下の「停止の結果に載せる値」の値を結果の `outputs.held` に載せて、作業を失敗として終える
  3. 2 に当たらなければ、手元の HEAD に無いコミットを持つ側のリモートの先頭を、`git merge --no-overwrite-ignore` で手元へマージし、そのマージをコミットする。マージが、取り込む先頭の追跡するパスと同じ名前の無視対象のファイル（未追跡の設定ファイルなど）とぶつかって失敗したら、ファイルを上書きせず、何もコミットせずに、ぶつかったパスを結果の理由に書いて作業を失敗として終える（パスはリモートの先頭が追跡しているもので、すでに公開されている）。利用者がファイルを移してから、工程を打ち直す
  4. どの場合も履歴は書き換えない（rebase も強制の push もしない）」

作業が上の理由で失敗したとき、プランは止まる。止まった工程は、利用者がそのコミットを設計 PR に載せてよいかを決めるまで進められない。

#### 止まった工程を続ける入口

この設計では、止まった工程を利用者の回答で続ける既存のコマンド `ndf progress recover` に、この停止の扱いを足す。このコマンドは、延長ラウンドを使い切って止まった工程の続け方ですでに使われている。conductor は、このコマンドが返す値で利用者に問い、回答をこのコマンドに渡して操作させる。conductor が Git のコマンドを手で打つ手順は置かない。理由は次の 2 つである。

- 回答・承認した値・操作の進みが、工程の記録（既存のイベント `recovery_answered`・`recovery_applying`・`recovery_applied` と、この設計で足す `recovery_reasked`・`recovery_pushed`）に残る。セッションを入れ替えても、再開した conductor は同じ判断を問い直さず、残りの操作から続ける（Value 3）
- Factory や CLI から呼ぶ側も、対話中の conductor と同じコマンドとコントラクト（`contracts/schemas/io/progress.args.schema.json` の `recover`）で復旧できる（Value 15）

conductor が問う手順（下の問い方・回答ごとに打つコマンド・断られたときの扱い）は、`progress-tracking` の参照文書 `plugins/ndf/skills/progress-tracking/references/design-push-held-commits.md`（新設）に置く。`progress-tracking` の SKILL.md の「conductor の操作」の表に 1 行を足し、工程「ドキュメントレビュー」がこの理由で止まったときにその文書へ進ませる（決定 3）。

#### 停止の結果に載せる値

停止の値は、worker の結果からプランの結果・工程の失敗のイベント・`metrics.recovery` まで、構造化したまま渡す。今の共通の結果のスキーマ（`contracts/schemas/result.schema.json`）では、`cause` は追加のキーを受けず、`cause.detail` は文字列である。停止の理由の宣言（`contracts/causes/`）にも `held_commits` は無い。そのため、この設計では次の 3 つを足す。

- 停止の理由の宣言 `contracts/causes/held_commits.json` を新設する
- 共通の結果のスキーマの `outputs` に、型を決めたキー `held` を足す。中身は下の表の「worker が載せる」の行である
- プランの結果は、止まったステップの `outputs.held` を残す。工程の失敗のイベントは、プランの結果の `cause` と `outputs.held` をそのまま残す。`ndf progress next`・`wait` は、イベントの値から `metrics.recovery` を組む

値は工程の失敗のイベントに残るので、`next`・`wait` を何度打っても、セッションを入れ替えても、問う値は変わらない。

| 値 | 中身 | 誰が決めるか |
| --- | --- | --- |
| 停止 | 停止の番号。`recover` の `--stop` に渡す（延長ラウンドの停止と同じ数え方） | `next`・`wait` |
| 公開先 | 設計 PR の URL | `next`・`wait`（工程の文脈の `pr`） |
| リモート | push に使うリモートの名前 | worker が載せる |
| 宛先 | そのリモートの push の URL（`git remote get-url --push --all <remote>`。`pushurl` の設定も含む）から認証情報を除いたもの。URL が 1 つでなければ、worker は `held_commits` で止めず、宛先が 1 つに決まらないことを理由に失敗する | worker が載せる |
| 作業場所 | worker が作業した作業場所のパス・ブランチ・HEAD の SHA。`include` のマージの起点と、最後に利用者の作業場所を進めてよいかの判断に使う | worker が載せる |
| 対象の git ref | スプリントブランチの完全な git ref 名（`refs/heads/<branch>`） | worker が載せる |
| 設計 PR の git ref | 設計 PR のブランチの完全な git ref 名（`refs/heads/<design_branch>`） | worker が載せる |
| 対象のコミット | スプリントブランチのリモートにだけあるコミットの SHA の一覧。題は載せない | worker が載せる |
| 公開されるコミット | `include` で設計 PR のブランチへ新たに届くコミットの SHA の一覧。対象のコミットに加え、停止の作業場所の HEAD にだけあり、まだどのリモートにも無いコミット（手元だけのコミット）も含む。求め方は `git rev-list <停止の作業場所の HEAD> <更新前の SHA> ^<更新後の SHA>` である。題は載せない | worker が載せる |
| 更新前の SHA | 止まった時点の対象の git ref の先頭 | worker が載せる |
| 更新後の SHA | 止まった時点の設計 PR の git ref の先頭。スプリントブランチの戻し先として、この SHA に固定する | worker が載せる |
| 退避先 | 対象のコミットを残す git ref の完全な名前（`refs/heads/<branch>-held-<更新前の SHA の短縮>-<停止の番号>`。例: `refs/heads/sprint/p9-x-held-1a2b3c4-1`） | `next`・`wait` |
| 質問 | 今答えを待つ質問の `questions`（`AskUserQuestion` に渡す形）。下の「問い方」 | `next`・`wait` |

コミットの題とメッセージは、記録にも質問にも載せない。題には、秘密の形をしていない社内の事情や利用者のデータも入りうる。秘匿処理（`run_log.redact`）は秘密の形の値を伏せる処理で、そうした内容を見分けられない。工程の失敗のイベントと `metrics.recovery` は、ほかのセッションやレーンのオーガナイザーも読む。そのため、共有される場所には SHA だけを置く。承認する人は、質問に載せたコマンド（`git show <SHA>`）で、手元で中身を確かめる。

#### 問い方

利用者の答えによって、必要な承認が 2 種類ある。コミットを設計 PR に載せるのは、公開のリポジトリへ公開していない情報を置きうる操作で、MVV の P4 で人の承認が必要である。コミットを外すためにリモートのスプリントブランチを戻すのは強制の push で、共通原則の C4 で人の承認が必要である。「載せない」という答えは公開への同意を断っただけで、履歴の書き換えへの承認ではない。そのため、2 つを別の質問で問う。

| 質問 | 区分 | 質問に載せる値 | 選択肢 |
| --- | --- | --- | --- |
| 1. このコミットを公開の設計 PR に載せてよいか | `ndf-ask:redline:P4` | 公開先・宛先・公開されるコミットの SHA（スプリントブランチにだけあるものと、手元だけのものを分けて並べる）・中身を確かめるコマンド | 載せてよい（`include`）・載せない（`keep_private`） |
| 2. リモートのスプリントブランチの履歴を書き換え、対象のコミットを退避先へ移してよいか | `ndf-ask:redline:C4` | 宛先・対象の git ref・退避先・更新前の SHA・戻し先（更新後の SHA）・対象のコミットの SHA | 書き換えてよい（`exclude`）・書き換えない（`hold`） |

質問の本文と選択肢は、`metrics.recovery` の「質問」に、`AskUserQuestion` に渡す `questions` の形でそろえて返す。conductor は、この `questions` を変えずに、`development-workflow` の `references/asking.md` のレッドラインの手順で出す。質問を変えないのは、下の「承認の確かめ」で、`recover` が同じ質問を組み直して照合するためである。

選択肢を受け付ける順は、次の表のとおりにする。質問 1 から質問 2 へ進むことと、答えを変えることは別に扱う。

| 記録済みの回答 | 次に返す質問 | `recover` が受け付ける選択肢 |
| --- | --- | --- |
| 無し | 質問 1 | `include`・`keep_private` |
| `keep_private` | 質問 2 | `exclude`・`hold`（質問 1 の次の答え） |
| `hold` | 無し（自分からは問い直さない） | 無し。利用者が答えを変えると伝えたときは、下の「`hold` の後に答えを変える」の手順で質問を出し直す |
| `include`・`exclude` | 無し | 同じ選択肢だけ（操作を続けるとき） |

この表は、回ごとに当てはめる。回とは、最初の質問から `hold` までの一連の問答（第 0 回）と、`hold` の後に質問を出し直してから次の回答で閉じるまでの一連の問答（第 1 回、第 2 回、…）である。出し直した回の最初の質問は、利用者が選んだ操作に対応する質問（`include` なら質問 1、`exclude` なら質問 2）で、そこからは上の表のとおりに進む。たとえば、出し直した質問 1 に `keep_private` と答えれば、同じ回の質問 2 を問う。

##### `hold` の後に答えを変える

この設計では、`hold` の後に利用者が方針を変えたとき、選んだ操作に対応する質問を新しい回として出し直し、その回の回答だけで操作する。`hold` の後は今答えを待つ質問が無いので、そのまま `include`・`exclude` を受け付けると、下の「承認の確かめ」が照合する質問を組み直せない。並列開発のレーンでは、回答の記録（`--answer-id`）を新たに受け取る経路も無くなる。

回の番号（出し直しの番号）と記録の形は、次のとおりにする。

| 項目 | 決め方 |
| --- | --- |
| 回の番号 | 最初の質問の回は 0。出し直すたびに、直前の回の番号に 1 を足す。番号は停止ごとに数える |
| 出し直しの記録（`recovery_reasked`） | 回の番号と、その回の最初の質問の番号（1 か 2）の組を、工程の記録に残す |
| 回答の記録（`recovery_answered`） | 選択肢・回答・`question_key` に、回の番号と質問の番号を添える |
| 質問の本文 | 第 1 回以降の質問は、最初の質問か、その後に問う質問 2 かによらず、回の番号を含める。そのため、同じ質問 2 でも、回が違えば `question_key` が違う |
| 今答えを待つ質問 | 最新の回だけを見て、その回の最初の質問と、その回に記録した回答から上の表で決める。その回に `hold`・`include`・`exclude` を記録すれば、答えを待つ質問は無い |
| 有効な回答の記録 | 最新の回の、今答えを待つ質問の `question_key` を持つ記録だけ。前の回の記録は `question_key` が違うので通らない |

手順は次のとおりである。

1. conductor が `ndf progress recover --stop <停止> --reask include` か `--reask exclude` を打つ。`recover` は次の表のとおりに扱う。どの場合も、操作も回答の記録もしない

   | 最新の回の状態 | `recover --reask` がすること |
   | --- | --- |
   | `hold` で閉じている | 新しい回を始める。`recovery_reasked` に新しい回の番号と、選んだ操作の質問の番号を残し、その質問を返す |
   | 第 1 回以降で、指定した操作に対応する質問が今答えを待っている | 新しい回を始めず、答えを待っている質問をそのまま返す。`include` に対応するのは質問 1、`exclude` に対応するのは質問 2 である。基準は、回の最初の質問ではなく、今答えを待っている質問である。たとえば、`--reask include` で始めた回で質問 1 に `keep_private` と答え、質問 2 を待っているときは、`--reask exclude` がこの行に当たり、待っている質問 2 を返す。通信の中断などで打ち直しても、利用者に見せた質問と `question_key` は変わらない |
   | 第 1 回以降で、指定した操作に対応しない質問が今答えを待っている | 新しい回を始め、指定した操作の質問を返す。たとえば、質問 2 を待っているときの `--reask include` は、新しい回の質問 1 を返す。前の回の質問への回答は、`question_key` が違うので以後は通らない |
   | 第 0 回で答えを待っている・`include` か `exclude` を記録した | 断る。答えを変える必要が無いか、操作がすでに承認されている |

2. conductor は、返った質問を最初の質問と同じ手順（`asking.md` のレッドラインの手順。レーンでは `ask-forward` を通る質問のリクエスト）で出す
3. 回答を受けたら、最初の質問と同じく `recover` を打つ。`recover` は、最新の回の記録から今答えを待つ質問を組み直し、「承認の確かめ」で照合する。回答を回の番号と質問の番号を添えて記録すると、その質問は閉じる。`hold` と答えれば、その回は閉じ、次の `next`・`wait` は質問を返さない

出し直した質問の値（SHA・宛先・退避先）は、停止の値から組むので、最初の質問と同じである。違うのは回の番号だけである。回の番号を質問の本文に含めるので、前の回の同じ質問への記録（`hold` の前に答えた質問 2 など）が、新しい回の質問への回答として通ることは無い。

#### 承認の確かめ

`include` と `exclude` は、P4 と C4 で人の承認が必要な操作である。`recover` は、回答を記録する前に次を確かめる。

- 質問が出された: 既存の手順では、承認の質問は出す前に `ndf records reading add` で記録される。記録の行は、`questions` から計算したハッシュ（`question_key`）を持つ。`recover` は、停止の記録から今の質問の `questions` を組み直し、同じ計算でハッシュを求める。同じ `question_key` の行が無ければ断る。質問の値（SHA・宛先・退避先）が変わると `questions` も変わるので、値が変わる前の質問への回答は通らない。鍵を別の欄や `metadata` に足すことはしない
- 回答の経路: 経路は、呼び手が渡す `--via` ではなく、実行の状況から決める。並列開発のレーン（`NDF_RELAY_NAME` が計画のレーンにある）では、`--answer-id` の質問のリクエストの回答の記録だけを受け付け、その回答の選択肢と質問のハッシュが引数と一致するかを確かめる。`--via chat` は断る。レーンの外では、会話の回答（`--via chat`）を受け付ける
- 会話の回答の文と回答者は、これまでの `recover` と同じく申告の値として記録する。このプロジェクトの承認の仕組みは、承認権限を持つ利用者の会話を AI が偽る場合を防ぐ対象に入れていない。防ぐのは、質問の出し忘れと、承認権限の無い人による偽装である。会話で受けた承認は、ほかの承認の質問と同じく、回答で足りる

#### 回答ごとの操作

| 回答 | `recover` が行うこと | 工程 |
| --- | --- | --- |
| `include`（公開を承認） | 下の「操作の前の確かめ」の後、一時的な作業場所で 2 つの先頭をマージしたコミットを作り、承認した 2 つの SHA を期待値にして 2 つの git ref へ fast-forward で送る（下の「公開する push」） | 打ち直す |
| `keep_private`（公開を断る） | 回答を記録するだけで、何も操作しない | 止まったまま。次は質問 2 を問う |
| `exclude`（書き換えを承認） | 下の「スプリントブランチを戻す操作」 | 打ち直す |
| `hold`（どちらの同意も無い） | 回答を記録するだけで、マージも push もしない | 止まったまま |

公開への同意も履歴の書き換えの承認も得られなかったとき（`hold`）は、設計 PR を進められない。conductor は、止まった工程・対象のコミットの SHA・利用者が取れる手段を報告に書いて待つ。手段は次の 2 つである。

- 利用者が自分で対象のコミットをスプリントブランチから外し、`ndf progress retry` で工程を打ち直す
- 後で答えを変える。conductor は上の「`hold` の後に答えを変える」の手順で、選んだ操作の質問を出し直し、その回答で `include` か `exclude` を打つ

`hold` を記録した停止について、conductor は利用者が答えを変えると伝えるまで、自分から質問を出し直さない。回答が届くまでの間は、`progress-tracking` の延長ラウンドの続け方と同じく、この工程の復旧だけを保留し、この工程に依らない作業を進める。

並列開発のレーンと人のいない実行では、`asking.md` の該当する扱いに従う。

- 並列開発のレーン: 2 つの質問は区分つきなので、hook `ask-forward` がオーガナイザーへの質問のリクエストに写す。回答が届いてから、`--answer-id` を付けて `recover` を打つ
- 人のいない実行（Factory の実行ジョブ）: 今答えを待つ質問（`metrics.recovery` の「質問」）の区分で、セグメントを `判断が要る` で終える。人が質問 1 に「載せない」と答えたら、次のセグメントの conductor がその回答を `keep_private` で記録する。すると `metrics.recovery` が質問 2 を返すので、その区分でセグメントを終える。人の回答が無いまま、どの選択肢も打たない

#### 宛先の固定

`recover` は、承認した宛先へだけ照会・取得・push する。そのため、通信する git は、利用者の設定を読まない隔離した git リポジトリで動かす。利用者のリポジトリでリモートの名前や URL を git に渡すと、git は打つたびに共有の設定（リポジトリ・利用者・システムの設定）を読む。確かめた後に `remote.<名前>.pushurl` が足されるか、`url.<base>.insteadOf`・`url.<base>.pushInsteadOf` の書き換え規則があると、確かめた URL とは別の宛先へ送りうる。書き換え規則が連鎖していれば、設定を変えなくても起きる。この設計では次のようにする。

1. 宛先を解く: 利用者のリポジトリで、`git remote get-url --push --all <リモート>` を一度だけ打つ。URL が 1 つだけで、認証情報を除くと停止の宛先と同じであることを確かめる。違うか、複数あれば断る（停止の後にリモートの設定が変わったか、通常の push が複数の宛先へ送る設定である）
2. 認証情報の無い URL だけを使う: 解いた URL にパスワードかトークン（`https://<user>:<token>@...` の `<token>`）が含まれていれば、通信の前に断る。理由として、認証情報を git の credential helper へ移すよう利用者に伝える。git は HTTPS の通信を子のプロセス（`git-remote-https`）に任せ、URL をその引数に渡す。`GIT_TRACE` の出力にも URL が出る。URL に認証情報があると、それらを読める人に漏れるためである。ユーザー名だけの URL（`git@github.com:...` など）は受け付ける
3. 隔離したリポジトリを作る: 停止ごとに、`.ndf/` の下の追跡しないディレクトリに空の bare リポジトリを作る。`objects/info/alternates` で利用者のリポジトリのオブジェクトを読めるようにし、設定ファイルには一時的なリモート `ndf-held`（URL は 2 の URL）と、`include` のマージのコミットの作者に使う `user.name`・`user.email` だけを書く。認証と通信の設定は、設定ファイルへ書かない（下の 4）
4. 共有の設定を読ませない: 通信する git は、`GIT_DIR` を隔離したリポジトリにし、`GIT_CONFIG_GLOBAL` を空のファイル、`GIT_CONFIG_NOSYSTEM=1` にして打つ。環境変数で設定を差し込む `GIT_CONFIG_COUNT`・`GIT_CONFIG_KEY_<n>`・`GIT_CONFIG_VALUE_<n>`・`GIT_CONFIG_PARAMETERS` は、呼び手の環境から取り除く。差し込まれた設定にも書き換え規則が入りうるためである
5. 認証と通信の設定は、打つたびに環境変数で渡す: `recover` は、通信する git を打つたびに、利用者の実効の設定から次の表のキーだけを読み、その git の子のプロセスの環境変数（`GIT_CONFIG_COUNT`・`GIT_CONFIG_KEY_<n>`・`GIT_CONFIG_VALUE_<n>`）で渡す。表に無いキーは渡さない。`url.*`・`remote.*`・`http.followRedirects` も渡さない。環境変数はその git の実行の間だけあり、停止ごとの設定ファイルにも工程の記録にも残らない。そのため、`http.extraHeader` などで渡された Authorization ヘッダーやトークンが、復旧用のディレクトリを読める人に漏れることは無い

   | 渡すキー | 理由 |
   | --- | --- |
   | `credential.helper`・`credential.<URL>.helper`・`credential.username`・`credential.<URL>.username`・`credential.useHttpPath` | HTTPS の認証を、利用者と同じ credential helper に任せる |
   | `core.sshCommand` | SSH の鍵の指定を、利用者と同じにする |
   | `http.extraHeader`・`http.<URL>.extraHeader` | CI などで認証をヘッダーで渡す環境でも通信できるようにする。値は環境変数でだけ渡す |
   | `http.proxy`・`http.<URL>.proxy`・`http.sslCAInfo`・`http.sslCAPath` | 社内のプロキシと証明書の経路を、利用者と同じにする |

   `<URL>` の付くキーは、2 の URL に当たるものだけを渡す。最後に、NDF が `http.followRedirects=false` を渡す（下の 6）
6. HTTP のリダイレクトを拒む: 通信する git には、5 の最後に `http.followRedirects=false` を渡す。git はリダイレクトの応答を受けると、転送先へ進まずに失敗する。宛先を照合する `git ls-remote --get-url` と `git remote get-url` は設定の上の URL を返すだけで、実際の通信の転送先を見ない。そのため、転送を許すと、承認した URL への照会が一致していても、利用者のコミットを別のリポジトリへ送りうる。リダイレクトで失敗したときは、`recover` は何も送らずに止め、リモートの URL を転送先の URL へ直してから `ndf progress retry` で工程を打ち直すよう利用者に伝える。打ち直した工程が止まれば、新しい宛先で改めて問う。SSH の通信にはリダイレクトが無い
7. 宛先を確かめ直す: 通信の前に、隔離したリポジトリで `git ls-remote --get-url ndf-held` と `git remote get-url --push --all ndf-held` を打ち、どちらも 2 の URL と同じであることを確かめる。違えば断る

`recover` の中の `git ls-remote`・`git fetch`・`git push` は、すべて隔離したリポジトリで `ndf-held` に対して打つ。照会と取得も push と同じ URL に対して打つので、取得元の URL（`url`）が push の URL（`pushurl`）と違う設定でも、push する場所の git ref を照会し、その場所からコミットを取得する。取得したオブジェクト、退避用のコミット、マージのコミットは、隔離したリポジトリに置く。隔離したリポジトリは、操作が済む（`recovery_applied`）まで残し、済んだ後に消す。`include` では、リモートへの push が済んだこと（`recovery_pushed`）と、操作が済んだこと（`recovery_applied`）を別のイベントにする。`recovery_applied` は、手元の更新（下の「公開する push」の 5）が済んだか、不要と決まったときにだけ記録する。そのため、5 が無視対象のファイルとぶつかって止まった間は隔離したリポジトリが残り、再開で M を読み出せる。中断の後の再開も、同じ隔離したリポジトリで続ける。

#### 操作の前の確かめ

`recover` は、`include` と `exclude` の操作の前に、毎回次の順で確かめる。回答を初めて受けるときも、記録済みの回答の操作を中断の後に続けるときも同じ順である。済んだかを先に確かめるのは、push が済んだ直後に中断すると、git ref がもう操作の後の SHA になっており、後の先頭の確かめが外れるためである。どれかで断ったときは操作しない。回答がまだ記録されていなければ記録もしない。ただし、`include` で `recovery_applied` か `recovery_pushed` を記録済みの再開は、この確かめを通らず、下の「公開する push」の再開の規則に従う。

1. 宛先: 上の「宛先の固定」の 1・2・7
2. 済んだか: `recovery_applying` が記録済みで、宛先の git ref が操作の後の状態になっていれば、宛先の操作は済んでいる。`exclude` では `recovery_applied` を記録し、工程を打ち直す。`include` では、`recovery_pushed` がまだ無ければ記録し、下の「公開する push」の 5 を行う。5 が済んだか不要と決まれば `recovery_applied` を記録して工程を打ち直し、5 がぶつかって止まれば `recovery_applied` を記録せずに止まる。`exclude` の後の状態は、対象の git ref が戻し先の SHA で、退避先が退避用のコミットを指すことである。`include` の後の状態は、2 つの git ref がどちらも記録したマージのコミットを指すことである
3. 退避先（`exclude` だけ）: 退避先の名前の git ref が宛先にあれば、何を指していても push しない。前の push が作った退避先が残ったまま、誰かがスプリントブランチを戻した場合も、前の承認では push し直さない。理由は「スプリントブランチを戻す操作」にある
4. 先頭: 宛先の対象の git ref の先頭が、更新前の SHA のままである。`include` では、設計 PR の git ref の先頭も更新後の SHA のままである。変わっていれば、承認は前の値に対するもので、今の状態には使えない。`exclude` は設計 PR の git ref の先頭を確かめない。戻し先は承認した更新後の SHA に固定してあり、設計 PR が後で進んでも、打ち直した工程の push が fast-forward で追いつくためである
5. コミット: 宛先から 2 つの git ref を取得し（`git fetch ndf-held <対象の参照> <設計 PR の参照>`）、更新前の SHA と更新後の SHA のコミットが手元にあることを確かめる。`include` では、停止の作業場所の HEAD のコミットも手元にあることを確かめる。別の clone で再開した場合でも、操作に使うコミットをそろえるためである。無ければ断る

1・3・4 で断ったとき、conductor は理由を利用者に伝え、`ndf progress retry` で工程を打ち直す。worker が再び止まれば、新しい停止の番号・新しい値・新しい退避先で、改めて問う。5 は、利用者が原因を除いた後、同じ `recover` を打ち直す。

#### 公開する push（`include`）

`include` では、`recover` が、利用者の作業場所を変えずに、承認したコミットと既存の 2 つの先頭をすべて含むコミットを作り、承認した 2 つの SHA を期待値にして、fast-forward だけで 2 つの git ref へ送る。手順は次のとおりである。

1. マージのコミットを作る: 隔離したリポジトリの一時的な作業場所（`git worktree add --detach <一時ディレクトリ> <停止の作業場所の HEAD>`）で、更新前の SHA と更新後の SHA を 1 回の `git merge <更新前の SHA> <更新後の SHA>` でマージし、マージのコミット（以下 M）を作る。2 つを順にマージせず 1 回にまとめるのは、手元・スプリントブランチ・設計 PR の 3 つの履歴が分かれているときも、この操作が作るマージのコミットを M の 1 つだけにするためである。どちらの SHA もすでに停止の HEAD の祖先ならマージのコミットは作られず、M は停止の HEAD そのものになる。利用者の作業場所のブランチと未コミットの変更には触れない。マージが衝突したら、一時的な作業場所を消して止まり、衝突したファイルを示す
2. M を確かめる: 次の 2 つを確かめる。どちらかが外れれば、何も送らずに断る
   - 更新前の SHA と更新後の SHA が、どちらも M の祖先である（`git merge-base --is-ancestor`）
   - M で設計 PR のブランチへ新たに届くコミット（`git rev-list <M> ^<更新後の SHA>`）から、この操作が作ったマージのコミット（1 で作った M。作らなかったときは無し）を除いたものが、質問 1 で承認した「公開されるコミット」と一致する。停止の後に手元へ足されたコミットや、承認の資料に無いコミットが M に入っていれば、承認の外のコミットを公開することになるためである
3. M を残す: 隔離したリポジトリの git ref `refs/ndf/held/<ステートマシンの ID>/<停止の番号>` に M を置き、M の SHA を `recovery_applying` に記録してから、一時的な作業場所を消す。中断の後も、記録した M を送るところから続けるためである
4. 送る: 次のコマンドで、承認した 2 つの SHA を期待値にして 1 回の atomic push で送る

   ```text
   git push --atomic \
     --force-with-lease=refs/heads/<branch>:<更新前の SHA> \
     --force-with-lease=refs/heads/<design_branch>:<更新後の SHA> \
     -- ndf-held <M>:refs/heads/<branch> <M>:refs/heads/<design_branch>
   ```

   - 期待値を付けるのは、照会と push の間に誰かが一方の先頭を古い祖先へ戻した場合に、push を断るためである。強制の指定を付けない push は、fast-forward なら先頭が照会した SHA と違っていても通る。そのため、利用者が照会の後にブランチから外したコミットを、前の承認で戻しうる。git は期待値を更新の命令に含めて送り、サーバーは今の先頭が期待値と違えばその更新を拒む。`--atomic` なので、片方が拒まれればどちらの git ref も変わらない
   - `--force-with-lease` は先頭が期待値と一致するときだけ更新する条件で、この push では履歴を書き換えない。2 の確かめで M は両方の期待値を祖先に持つので、どちらの git ref への更新も fast-forward である。公開の承認だけで履歴を書き換えることは無い
5. 利用者の作業場所を進める: 利用者の作業場所が停止の作業場所と同じブランチ・HEAD で変更が無ければ、隔離したリポジトリのパスから M を取得し（ネットワークを使わない）、`git merge --ff-only --no-overwrite-ignore <M>` で進める。それ以外は触れない。`--no-overwrite-ignore` を付けるのは、「変更が無い」の確かめ（`git status`）が無視対象のファイルを列挙しないためである。付けないと、M が追跡するパスと同じ名前の無視対象のファイル（未追跡の設定ファイルなど）を上書きする。5 の結果ごとの記録は次のとおりである。4 の push が済んだ時点で、`recovery_pushed` を記録する

   | 5 の結果 | 記録 | 隔離したリポジトリ | 次 |
   | --- | --- | --- | --- |
   | fast-forward した | `recovery_applied` | 消す | 工程を打ち直す |
   | 作業場所が停止のときのままでないので触れない（不要と決まる） | `recovery_applied` | 消す | 工程を打ち直す |
   | 無視対象のファイルとぶつかって失敗した | 記録しない（`recovery_pushed` だけが残る） | 残す | ファイルを残し、作業場所を動かさずに、ぶつかったパスを示して止まる。利用者がファイルを移した後、同じ `recover` を打つと、下の再開の規則で、残した隔離したリポジトリから M を取得して 5 からやり直す |

   5 で作業場所に触れなかった場合は、打ち直した工程の worker が、設計 PR の git ref（M）を手元へマージする。このマージも、上の「2 つの git ref への push の拒否を解消する」の手順 3 のとおり `--no-overwrite-ignore` を付け、無視対象のファイルとぶつかればファイルを上書きせずに作業を失敗として終える。M は対象のコミットを含むので、`held_commits` で再び止まることは無い

再開のときは、隔離したリポジトリやリモートを見る前に、工程の記録を読んで次の順に分ける。記録を先に読むのは、`recovery_applied` の後には隔離したリポジトリが消えていること、`recovery_pushed` の後にはリモートが通常の push で進みうることのためである。

| 順 | 工程の記録 | `recover` がすること |
| --- | --- | --- |
| 1 | `recovery_applied` がある | 隔離したリポジトリもリモートも見ずに、工程を打ち直す（工程を打ち直す前に中断した場合） |
| 2 | `recovery_pushed` がある | 送信は済んだものとして扱い、リモートの 2 つの git ref を照合しない。待つ間に片方のブランチが通常の push で進んでいても、断らない。残した隔離したリポジトリの M で 5 からやり直し、上の表のとおりに記録する |
| 3 | どちらも無い | 記録した M が隔離したリポジトリの git ref にあることを確かめ、リモートの 2 つの git ref を照合する。どちらも M なら、push の直後に中断したので `recovery_pushed` を記録して 5 から続ける。更新前と更新後の SHA のままなら、4 から続ける。どちらでもなければ、承認した状態から変わったので断り、工程を打ち直す |

1 と 2 の再開は、上の「操作の前の確かめ」を通らない。確かめは送る前の宛先と先頭を見るためのもので、送信が済んだ後には当てはまらない。

公開の前には、マージを利用者の作業場所に入れない。そのため、確かめで断って `ndf progress retry` で打ち直しても、手元の HEAD は対象のコミットを含まない。worker は同じ理由で止まり、変わった値で改めて問う。承認していない条件で、通常の push が対象のコミットを送ることは無い。

マージが衝突したときは、`recover` は何も送らず、記録した `include` の回答はそのまま残る。利用者が手元の作業場所で更新前の SHA を自分でマージし、衝突を解いてコミットした後、`ndf progress retry` で工程を打ち直す。手元の HEAD が対象のコミットを含むので、worker は止まらず、通常の push が送る。取り込むコミットを決めて手元に入れるのは、公開を承認した利用者自身の操作である。

push が拒まれたら、確かめの 1・2・4 をやり直して扱いを決め、どれにも当たらなければ git の標準エラー（認証情報は伏せる）を示して止める。

#### スプリントブランチを戻す操作

`exclude` では、`recover` が、上の確かめの後に次の 2 つを順に行う。

1. 退避用のコミットを隔離したリポジトリに作る。`git commit-tree` で、木を更新前の SHA と同じにし、親を更新前の SHA にする。作者・コミッター・日時・メッセージは停止の値（ステートマシンの ID・工程・停止の番号・止まった時刻）だけで決める。そのため、中断の後に打ち直しても同じ SHA になる
2. 退避先の新設とスプリントブランチの戻しを、それぞれの期待値を条件にした 1 回の atomic push で行う

```text
git push --atomic \
  --force-with-lease=<退避先>: \
  --force-with-lease=refs/heads/<branch>:<更新前の SHA> \
  -- ndf-held <退避用のコミット>:<退避先> <更新後の SHA>:refs/heads/<branch>
```

- 退避先の lease は値を空にする。退避先の名前の git ref が宛先に無いときだけ作る、という条件になる
- 退避先の新設が、スプリントブランチの更新と同じ atomic な更新に必ず入るのは、push の直前に退避先の名前の git ref が宛先に無いときである（確かめの 3）。git ref が無ければ、作る更新は「変更なし」にならないので、git は更新の対象から外さない。git ref がすでに送る SHA を指していると、git はその git ref を「変更なし」として外し、空の lease も効かない。すると、退避先が push の途中で消されても、スプリントブランチだけが書き換わる。そのため、退避先がある再開の経路では push しない
- 退避先へ送るのは、更新前の SHA そのものではなく、それを親に持つ退避用のコミットである。そのため、対象のコミットは退避先からたどれる。確かめの 3 と push の間に、ほかの人が同じ名前の git ref を作っても、退避用のコミットはこの操作でしか送らないので、その git ref は別の SHA を指し、空の lease が外れる
- スプリントブランチの lease は、リモートの先頭が承認した更新前の SHA と一致するときだけ更新する、という条件になる
- 戻し先は、承認した更新後の SHA に固定する。設計 PR の git ref は、この push の条件に入れない
- `--atomic` なので、2 つの条件の片方でも外れれば、どちらの git ref も変わらない

2 つを別々の push にしないのは、退避先を確かめた後に別の操作が退避先を消すと、コミットを外した時点で復旧用のリモートの git ref が無くなるためである。1 回の atomic push なら、スプリントブランチが戻るのは、同じ更新で退避先が退避用のコミットを指したときだけになる。

push が拒まれたら、`recover` は強制の push を打ち直さず、上の「操作の前の確かめ」の 1〜4 をやり直して扱いを決める。拒否の原因には、先頭の変化のほかに、ブランチの保護や権限の不足もある。そのため、拒まれたことだけから先頭が変わったと決めない。どれにも当たらなければ、push の失敗の理由（git の標準エラー。認証情報は伏せる）を示して止める。ブランチの保護や権限など、利用者が原因を除いた後、同じ `recover` を打ち直す。

`recover` は、操作の前に `recovery_applying`、済んだ後に `recovery_applied` を記録する。中断の後に同じ `recover` を打つか、`ndf progress next` が返す `pending` のコマンドを打つと、上の確かめの順で、済んだ操作を飛ばして残りを続ける。

スプリントブランチにだけあるコミットを取り込まないのは、そのコミットが公開してよい内容かを NDF が確かめられないためである。設計 PR は公開のリポジトリにあり、閲覧者がいる。公開していない情報（インフラの実際の値・社内の事情など）を置くことは、MVV の P4 で人の承認が必要である。設計 PR のブランチの側だけにあるコミットは、すでに設計 PR で公開されている中身である。そのため、取り込んでも判断は不要である。この規則は、#5392 の承認の前の確認が push の拒否から再開するときの規則と同じである（[issue-5392-design.md](./issue-5392-design.md) の決定 3）。

拒まれた git ref の名前は、worker が 2 つのリモートの先頭と手元の HEAD を比べて見つける。プランは push のステップの標準エラーを値として残さない。そのため、比べた結果が拒まれた git ref を示す唯一の手掛かりになる。直す担当が設計 PR のブランチだけへ push した後（#4912 の決定 2 の代償）は、設計 PR 側だけが進んだ状態で拒まれる。この場合も、設計 PR 側をマージすれば 2 つの git ref へ fast-forward で送れる。

### 設計の検査は同じ入力の結果を使い回す

この設計では、設計の検査（`design-check`）が、同じ入力で通った結果を使い回すようにする。手順 5 で通った後、再レビュー（手順 7）がコミットを変えなければ、手順 2 は同じ head と同じ比較元を検査し直すことになるためである。共通の `design-check` のステップに `probe` を足す。`probe` は、プランの保存先の前回の検査の結果（`design-check.json`）が「通った」で、その head と比較元が今の手元の HEAD と比較元の先頭と同じときだけ成功する。`probe` が成功すれば、検査の CLI を起動せずに通ったものとして次へ進む。再レビューで直す担当がコミットを足したか、比較元が進んだときは、`probe` が失敗して検査し直す。`probe` は `git rev-parse` と結果のファイルを読むシェルのコマンドで組み、NDF の CLI を起動しない。

## 決定の記録

### 決定 1: 再レビューが直した head を読めるよう、push の後に再レビューする順へ並べ替える

- 質問: 再レビューが PR の head と手元の先頭の一致を確かめられるようにするには、ステップの順を変えるか、読む対象を変えるか
- 選んだ案: 設計の検査の直しの後に、設計の検査を通してから push し、その後に再レビューする（上の「処理の流れ」）
- 理由: `--follow-base` が PR の head と手元の先頭の一致を求めるのは、相手役が読んだ head を承認の対象として返すためである。push の後に起動すれば、この確かめを緩めずに一致が成り立つ。push の前に設計の検査を通すのは、テンプレートの決まりを保つためである。決まりは「push へ向かう分岐はすべて手前の検査を通る」である
- 採らなかった案: 再レビューの起動から `--follow-base` を外し、手元の先頭を読ませる（レビューした対象を返さなくなり、承認の対象が決まらない）
- 採らなかった案: 再レビューの起動の中で、手元の先頭を PR へ push してからレビューさせる（cross-review の起動の責務に push が増える。設計の検査を通さない push の経路もできる）
- 代償: 直しが n 回あると、`git push` と CI の実行が n 回になる。今は直しの回数によらず 1 回である（n が 1 なら増えない）。回数は次のとおりである。
  - 送る回数: 直しの回ごとに `push-fixed` が `git push` を 1 回打ち、送ったコミットで CI が 1 回動く。今は最後の `push` だけが 1 回送る
  - 最後の `push`: 再レビューの後に手元の先頭が変わらない通常の成功経路では、`probe`（`git ls-remote`）がリモートの git ref と手元の先頭の一致を確かめ、`git push` を打たない。git ref に何も送らないので、CI も動かない
  - CLI の起動: 上の `git push` に加え、直しの回ごとに `push-fixed` の `probe` の `git ls-remote` が 1 回増える。最後の `push` の `probe` は今も打っているので、増えない
  - 設計の検査: 直しの回ごとに手順 5 の検査が 1 回増える。再レビューがコミットを変えないときの手順 2 は、上の `probe` で検査の CLI を起動しないので増えない
- 根拠: Value 7「不具合は、現象が出た場所ではなく根本原因の場所で直され、形を変えて戻ってこない」（MVV バージョン 11）

### 決定 2: 承認の対象を取り違えないよう、再レビューが返せなかった理由を停止の理由に載せ、前の値で補わない

- 質問: 再レビューがレビューした対象を返せなかったとき（push の後に別の push が入ったなど）、どう止めるか
- 選んだ案: 今と同じく `require_reviewed` が `approval_stale` で止める。そのうえで、次の 2 つを足す。
  - cross-review を `--follow-base` で起動したときは、結果の `outputs` に `reviewed` と並べて `reviewed_reason` を必ず書く。`reviewed_reason` の値は、`reviewed` を決められたときは `null`、決められなかったときは理由の文（例: PR の head が手元の先頭と違う）である。書く場所は [crossreview/cli.py](../plugins/ndf/src/ndf/domains/crossreview/cli.py) の `_ALWAYS_OUTPUTS` である。ここは `reviewed` を全結果の `outputs` に載せている
  - 理由の文は、決める箇所ごとの固定の文に、PR の番号と SHA だけを差し込んで組む。外部コマンドの出力や例外の文はそのまま入れない。そのうえで、結果の `outputs` に載せる前に、`crossreview/cli.py` が結果の値に通している既存の秘匿処理（`run_log.redact`）を通す。`require_reviewed` は、伏せた後の文をそのまま停止の詳細へ写す
  - `require_reviewed` は、プランの結果の `outputs.reviewed_reason` を、`approval_stale` の停止の詳細に載せる。`reviewed_reason` が無いか `null` のまま `reviewed` が `null` のときは、「再レビューが理由を返さなかった」と載せる
  - `reviewed` を `null` に決める箇所は 5 つである。cross-review が駆動の結果を得ずに止まる 1 つと、駆動の結果を得た後に、読んだラウンド・読んだ PR・比較元のどれかが決まらない 4 つ（読んだ PR は、PR を読めない場合と、読んだ head が PR の head でも送ったコミットでもない場合の 2 つに分かれる）である。5 つのそれぞれに固定の文を 1 つ当て、どれにも当たらないのに `null` になる実装の誤りには予備の文を 1 つ当てる。箇所・条件・文は、詳細設計の「再レビューが返せなかった理由」の分岐の表 1 つにまとめる。表を 1 つにするのは、箇所ごとに表を分けると、箇所と文の数が表の間で食い違っても気づけないためである
- 理由: 最初の `review` の値は直す前の head を指す。補うと、承認する人が直す前の設計を承認することになる（目的の 2 つ目に反する）。理由を再レビューのステップ自身に必ず書かせるのは、別の場所から拾うと別のステップの理由を取り違えるためである。プランの結果の `outputs` は後のステップの値が勝つ形で重なる。`reviewed_reason` を書くのは 2 つのレビューのステップだけで、どちらも毎回書く。そのため、重なった結果には最後に動いたレビューのステップの値が残る。最初の `review` の理由や、後に続く設計の検査の `warnings` が代わりに載ることは無い
- 採らなかった案: 再レビューが `null` を返したら、最初の `review` の値を使って進める（直す前の head を承認の対象にしてしまう）
- 採らなかった案: プランの結果の `warnings` か `cause` から理由を拾う（cross-review がそこへ理由を出しているかを確かめていない。出していても、後に続くステップの警告と見分けられない）
- 代償: cross-review の結果の `outputs` に、キーが 1 つ増える。理由の文から外部コマンドの出力を外すので、細かな原因は cross-review の診断の記録で読む。理由の無い `null` は受け入れ条件 3 を満たさない実装の誤りとして扱い、テスト設計の受け入れ条件 3 の行で縛る
- 根拠: Value 13「確かめたことだけが済んだとされる」（MVV バージョン 11）

### 決定 3: 回答と操作を記録して続けられるよう、操作は `ndf progress recover` に持たせ、利用者に問う手順は `progress-tracking` の参照文書に置く

- 質問: 作業 `fix-push` がスプリントブランチにだけあるコミットで失敗し、工程が止まったときに conductor が利用者に問う手順（「処理の流れ」の「2 つの git ref への push の拒否を解消する」の表・結び付ける値・強制の push・拒まれたときの扱い）を、どのファイルに置き、強制の push などの操作を誰が打つか
- 選んだ案: 操作は既存のコマンド `ndf progress recover` に選択肢 `include`・`keep_private`・`exclude`・`hold` と、`hold` の後に質問を出し直す `--reask` として足し、回答・承認した値・操作の進みを工程の記録に残す（「処理の流れ」の「止まった工程を続ける入口」）。問う手順は、新しい参照文書 `plugins/ndf/skills/progress-tracking/references/design-push-held-commits.md` に手順の全体を置く。`plugins/ndf/skills/progress-tracking/SKILL.md` の「conductor の操作」の表には、「工程「ドキュメントレビュー」が作業 `fix-push` の失敗（スプリントブランチにだけあるコミット）で止まった工程を続ける」の 1 行だけを足し、参照文書へリンクする。公開の承認と強制の push の承認の求め方は、参照文書から `development-workflow` の `references/asking.md` のレッドラインの手順（区分 `ndf-ask:redline:P4` と `ndf-ask:redline:C4`）と、並列開発のレーン・人のいない実行の扱いを指し、写さない
- 理由: 止まった工程を conductor がどう続けるかは、`progress-tracking` の「conductor の操作」が持つ。延長ラウンドを使い切って止まった工程の続け方（利用者に問う手順）も同じ節にあり、conductor は止まった工程の扱いをここで引く。worker と supervisor は人に問えないので、作業の定義（`kinds.json`）の説明には置けない。手順は 40 行ほどになり、SKILL.md（2026-12-07 の時点で 499 行）へ本文を足すと、`document-style` の分割の目安の 500 行を超える。そのため、まとめの PR で入った実行の読み替え（`references/bundle-close.md`）と同じく、参照文書へ分ける
- 採らなかった案: `development-workflow` の `references/approval-answer.md` に置く（承認ゲートの回答の手順を持つ文書で、この停止は承認ゲートではない）
- 採らなかった案: `progress-tracking` の SKILL.md の本文に置く（上の行数の理由）
- 採らなかった案: 参照文書に Git のコマンドを書き、conductor が手で打つ（回答と操作の進みが記録に残らず、セッションを入れ替えると同じ判断を問い直すことになる。Factory や CLI から呼ぶ側に同じ入口が無い）
- 採らなかった案: 退避先へ更新前の SHA をそのまま送り、名前を問うたびに変えて既存の git ref との重なりを避ける（同じ SHA を指す退避先が先にあると、git がその git ref を更新の対象から外し、スプリントブランチだけが書き換わりうる）
- 代償: conductor は SKILL.md の表から参照文書を 1 回開く。参照文書は利用者に問う場面でだけ読まれる。`recover` の選択肢・引数のスキーマ・停止の判定が増え、停止の理由の宣言 `held_commits` と結果の `outputs.held` が増える。`recover` は操作の前に `git remote get-url` と `git ls-remote` を 1 回ずつ打つ。退避先には、更新前の SHA ではなく、それを親に持つ退避用のコミットが残る
- 根拠: Value 3「版上げ・再起動・セッションの入れ替えをまたいでも、進行中の作業と人の回答は失われず、止まった所から続く」・Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」・Value 15「NDF の操作は、Skill の本文の手順だけでなく、`ndf` のコマンドと規約から同じように呼べる」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く（NDF の工程の動き）
- **プロジェクトごとに違うもの**: 無し
- **当たるモード**: `standard`・`legacy-refactor`（工程「ドキュメントレビュー」の `design-pr-review` を通るモード）

壊れうる箇所と扱い:

- 承認ゲートの前の CI（ステップ `docs-ci`）は、PR の head とマージ先がレビューの結果と同じかを確かめ、違えば `approval_stale` で止まる。この確かめは一致を作らない
  - 再レビューの後にコミットが変わらない成功経路では、最後の push は設計 PR の git ref を更新しない。そのため、`docs-ci` はその head がレビューの結果と一致することを確認できる
  - 最後の push の拒否を解消して head が変わった場合は、上の「処理の流れ」の 9 → 5 の経路で、新しい head の再レビューが済むまで終わらない
- 同じスプリントの #4912（[issue-4912-design.md](./issue-4912-design.md)）は、共通の `push` のステップが送る git ref を 2 つにする
  - 増やす `push-fixed` も共通の `push` を使うので、そのまま当たる
  - 承認の前の確認（設計承認ゲートの前に、読み手役の AI が文書を読み、worker がその指摘で直すステップ）が直して push するときも、#4912 の決定 7 で 2 つの git ref をそろえる。そのため、再レビューの後に手元の先頭が変わらなければ、最後の `push` は `probe` で済む（決定 1 の代償）
  - 2 つの課題は同じテンプレートのファイルを触るので、実装は 1 本ずつ流れる
- 同じスプリントの #4431（[issue-4431-design.md](./issue-4431-design.md)）は、`findings.json` で変更要求の指摘を cross-review へ渡す
  - 再レビューのステップも今と同じく `{{findings}}` を受ける。そのため、並べ替えで指摘が渡らなくなることは無い

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | 設計の検査が落ちて直した後、再レビューのステップより前に push のステップが流れ、再レビューの結果の `outputs.reviewed.head` が直したコミットを指す | push を再レビューの後ろへ戻すと落ちる |
| 2 | 受け入れ条件 1 の流れのプランの結果で、工程「ドキュメントレビュー」が `approval_stale` にならずに次のステップへ進む | 再レビューが `null` を返す形に戻すと落ちる |
| 3 | 再レビューが `reviewed` を `null`、`reviewed_reason` を理由の文で返したとき、工程が `approval_stale` で止まり、停止の理由にその文が載る。最初の `review` が別の `reviewed_reason` を返し、後の設計の検査が `warnings` を返していても、載るのは再レビューの理由だけである。最初の `review` の値は承認の対象にならない。cross-review を `--follow-base` で起動し、`reviewed` を決められない場合に `reviewed_reason` が空でない | 最初の値で補う・理由を載せない・最初の `review` の理由か後のステップの警告を載せる・cross-review が理由を書かないと落ちる |
| 決定 2 の秘匿処理 | `reviewed` を決められない原因の元の文に、秘密の形の値（トークンの形の文字列）と認証情報の付いた URL を含めたとき、cross-review の結果の `outputs.reviewed_reason` と `approval_stale` の停止の詳細のどちらにも生の値が載らない | 理由の文に外部の文をそのまま入れる・秘匿処理を通さないと落ちる |
| 2 つの git ref への push の拒否 | `{{pr_branch}}` が `{{branch}}` と違うプランで、リモートの設計 PR のブランチだけが手元より進んで push が拒まれたとき、`fix-push` と `fix-push-fixed` の起動指示が `pr_branch` を持つ。worker の作業の後の push が 2 つの git ref へ通り、リモートの履歴が書き換わっていない（強制の push が無い） | `pr_branch` を渡さない・スプリントブランチ側だけを見る指示に戻すと落ちる |
| スプリントブランチにだけあるコミットでの停止（値の受け渡し） | `fix-push` の worker の結果の JSON（原因 `held_commits`・`outputs.held`）を共通の結果のスキーマで検証し、プランの結果・工程の失敗のイベントを通した `metrics.recovery` に、停止の値と今の質問が載る。セッションを入れ替えて取り直しても同じ値である。コミットの題とメッセージはどこにも無い。push の URL が 2 つある設定では `held_commits` で止まらない | `outputs.held` をスキーマに足さない・プランの結果かイベントが値を落とす・題を載せると落ちる |
| スプリントブランチにだけあるコミットでの停止（承認） | 組み直した質問のハッシュと同じ `question_key` の記録が無いと、`include` も `exclude` も操作せず回答も記録しない。レーンの中では `--via chat` を断り、回答の記録の選択肢とハッシュが合うときだけ通す。`keep_private` の後に `exclude`・`hold` を受け付ける。`hold` の後は、`--reask` で始めた最新の回の、今答えを待つ質問の記録があるときだけ、その質問の選択肢を受け付ける。出し直した質問 1 に `keep_private` と答えた後の質問 2 も回の番号を含み、`hold` の前に答えた質問 2 の記録では `exclude` が通らない。出し直した質問に `hold` と答えると、次の `next` は質問を返さない。同じ `--reask` を打ち直しても回の番号と質問は変わらず、最初に見せた質問への回答が通る。`--reask include` の回で質問 1 に `keep_private` と答えて質問 2 を待っているとき、`--reask exclude` は同じ回の質問 2 を返し、その質問 2 への回答が通る。`--reask include` は新しい回の質問 1 を返し、前の質問 2 への回答は通らない。第 0 回の質問 1 が答えを待っている間の `--reask exclude` は断られ、質問 1 は無効にならない | 質問の記録を確かめない・経路を引数で決める・`keep_private` の後に記録と同じ選択肢を求める・`hold` の後に出し直しの無い `include`・`exclude` を通す・回の番号を出し直した最初の質問にだけ含める・回答で質問を閉じない・同じ `--reask` で新しい回を始める・回の最初の質問を基準に同じ操作かを決めると落ちる |
| スプリントブランチにだけあるコミットでの停止（操作） | `include` は、一時的な作業場所で 2 つの先頭をマージした M を作り、承認した 2 つの SHA を期待値にした atomic push で 2 つの git ref へ送る。照会の後に一方の先頭が古い祖先へ戻されていれば、push は拒まれ、どちらの git ref も変わらない。停止の後に手元へ足したコミットが M に入れば、何も送らずに断る。手元・スプリントブランチ・設計 PR の 3 つの履歴が分かれていても、作るマージのコミットは 1 つで、承認した一覧と一致して送る。利用者の作業場所に M が追跡するパスと同じ名前の無視対象のファイルがあれば、上書きせずに止まり、`recovery_pushed` だけを記録して隔離したリポジトリを残す。ファイルを移した後の同じ `recover` は、リモートを照合せずに、残した隔離したリポジトリから M を取得して作業場所を進め、`recovery_applied` を記録してから工程を打ち直す。ファイルを移す間に片方のブランチが通常の push で進んでいても、同じように続く。`recovery_applied` を記録した後、工程を打ち直す前に中断したときは、隔離したリポジトリが消えていても、同じ `recover` が工程を打ち直す。作業場所に変更があって `recover` が手元の更新を見送ったときは、打ち直した工程の worker のマージも無視対象のファイルを上書きせず、ぶつかれば作業を失敗として終え、ファイルを移した後の打ち直しで続く。設計 PR 側だけが手元より進んでいても、設計 PR の git ref のコミットは外れない。利用者の作業場所のブランチと未コミットの変更は変わらない。衝突すると何も送らない。M を送る前に中断して打ち直すと、記録した M を送る。確かめで断った後に工程を打ち直すと、worker が再び止まる。`exclude` は、2 つの SHA を取得してから、退避先が退避用のコミットを指す形で atomic push を打ち、設計 PR の git ref は条件に入れない。退避先の名前の git ref が先にあれば（更新前の SHA・退避用のコミットを指していても）push しない。push の URL が宛先と違うか複数あれば断る。取得元と push 先が違う設定でも、照会・取得・push が push の URL に向く。利用者のリポジトリか環境に `url.*.pushInsteadOf`・`remote.ndf-held.pushurl`・`GIT_CONFIG_COUNT` の設定があっても、git が送る先は承認した宛先のままである。URL にトークンがあれば通信の前に断る。隔離したリポジトリの設定ファイルに `credential.*`・`http.*` が無く、利用者の設定の `http.extraHeader` は通信する git の環境変数でだけ渡る。リモートがリダイレクトを返すと、転送先へ送らずに止まる。push の後に中断して打ち直すと、push を打たずに済んだと記録する | 利用者の作業場所でマージする・期待値を付けずに送る・2 つの先頭を順にマージする・M の祖先を確かめない・M が承認の外のコミットを含んでも送る・手元の fast-forward か worker のマージに `--no-overwrite-ignore` を付けない・手元の更新がぶつかったのに `recovery_applied` を記録するか隔離したリポジトリを消す・`recovery_pushed` の後の再開でリモートを照合する・再開で `recovery_applied` より先に隔離したリポジトリを確かめる・認証の設定を設定ファイルへ書く・リダイレクトを許す・コミットを取得しない・退避先の有無を push の前に確かめない・中断の後に先頭の確かめを先にする・利用者のリポジトリで通信する・`url.*` の書き換え規則か差し込まれた設定が効く・認証情報を含む URL で通信すると落ちる |
| 設計の検査の使い回し | 手順 5 で通った後、再レビューがコミットを変えないとき、手順 2 は検査の CLI を起動せずに通る。再レビューがコミットを足したときと、比較元が進んだときは検査し直す | `probe` を外す・`probe` が head か比較元を比べないと落ちる |
| 処理の流れの 9 | 最後の `push` が拒まれ、`fix-push` がコミットを変えたとき、push の前の検査・`push-fixed`・`review-fixed` を通ってから終わり、`outputs.reviewed.head` が新しいコミットを指す | `fix-push` の次を 2 に戻すと落ちる |
| 決定 1 の代償 | 再レビューの後に手元の先頭が変わらないとき、最後の `push` が `git push` を打たない（`probe` で済む） | 最後の `push` から `probe` を外すと落ちる |
| 4 | 設計の検査が指摘を出さないとき、最初の `review` の `outputs.reviewed` が承認の対象になる（既存のテスト 8 件。`test_a_design_pr_review_without_the_reviewed_target_stops_as_approval_stale` を含む） | 検査が通る経路にも再レビューを足すと落ちる |

詳細設計: [issue-4987-design-detail.md](./issue-4987-design-detail.md)（新設する関数が 2 つあるので別ファイルにした）

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4987 | 実装する | — | `plugins/ndf/contracts/templates/design-pr-review.json`、`plugins/ndf/contracts/templates/parts/steps.json`、`plugins/ndf/contracts/templates/params.json`、`plugins/ndf/contracts/worker/kinds.json`、`plugins/ndf/skills/progress-tracking/SKILL.md`、`plugins/ndf/skills/progress-tracking/references/design-push-held-commits.md`（新設）、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/plan_runs.py`、`plugins/ndf/src/ndf/progress/recover.py`、`plugins/ndf/src/ndf/progress/run_failed.py`、`plugins/ndf/contracts/schemas/io/progress.args.schema.json`、`plugins/ndf/contracts/schemas/io/progress.result.schema.json`、`plugins/ndf/contracts/schemas/result.schema.json`、`plugins/ndf/contracts/causes/held_commits.json`（新設）、`plugins/ndf/src/ndf/domains/crossreview/cli.py`、`plugins/ndf/src/ndf/domains/crossreview/drive.py`、`plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py`、`plugins/ndf/src/ndf/domains/records/cli.py`、`plugins/ndf/src/ndf/domains/records/design_check.py`、`plugins/ndf/tests/progress/test_sprint_templates.py`、`plugins/ndf/tests/progress/` の `recover` のテスト、`plugins/ndf/tests/domains/crossreview/` の `--follow-base` の結果のテスト |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 2026-11-30 の `null` を選んだ箇所 | 再レビューの起動の中で、何が `null` を選んだか（PR の head の不一致か、ラウンドを回さずに終えたか）を記録から確かめていない（要求仕様の「今の姿」）。決定 1 は不一致の経路を無くし、決定 2 はほかの経路でも理由を載せて止めるので、受け入れ条件 1〜3 は原因によらず確かめられる |
| 設計の検査の結果の中身 | `design-check.json` が検査した head と比較元を持つかを確かめていない。持たなければ、詳細設計で検査の結果に 2 つを足す |

## この文書で使う語

この文書では、次の語をこの意味で使う。

| 語 | 意味 |
| --- | --- |
| レビューした対象 | cross-review を `--follow-base` で起動したときの結果の `outputs.reviewed`。相手役の全員が読んだ PR・head・比較元（`{repo, pr, head, base}`）。決まらなければ `null` |
| 設計の検査 | `ndf records design check`。設計書の「人へ残す判断」の行に番号があるかなどを確かめる |
| 再レビュー | テンプレート `design-pr-review` のステップ `review-fixed`。設計の検査の直しの後に、直したバージョンを cross-review でレビューし直す |
| 承認の対象 | 工程「ドキュメントレビュー」が、ステップ `design-pr-review` の結果の `outputs.reviewed` から決める、承認ゲートで承認する PR と head |
| cross-review・相手役 | 複数の AI にレビューさせ、指摘を修正担当の AI に直させる仕組み（`ndf cross-review run`）。レビューする AI を相手役と呼ぶ |
| プラン | 工程のステップが流す手順の並び。[contracts/templates](../plugins/ndf/contracts/templates) のテンプレートに値を差し込んで組む |
| worker | 1 つの作業（設計の検査の直し・push の拒否の解消など）を任される AI。プランのステップが `ndf answer work` で起動する |
| `probe` | 外部への操作のステップが、操作の前に相手の状態を読んで済んでいるかを確かめるコマンド。済んでいれば操作を打たない（[core/plan/steps.py](../plugins/ndf/src/ndf/core/plan/steps.py)） |
| モード | スプリントの進め方の種類（`standard`・`legacy-refactor`・`light`・`operation`・`documentation`）。どの工程とステップを通るかがモードで決まる |
| MVV・Value <番号> | このリポジトリのプロジェクト MVV（[.ndf/mvv.md](../.ndf/mvv.md)。Mission・Vision・Value をまとめた判断の基準）の「Value」の節の <番号> 番目の項目。1 つの項目は複数の箇条を持ち、根拠にはその中の該当する箇条を引く |

## 外部の調査

省く: テンプレートのステップの並びを変える、プロジェクトの中の取り決めだけで形が決まる変更である
