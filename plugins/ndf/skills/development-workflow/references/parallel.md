# 並列開発のオーガナイザー（`--parallel <計画名>`）

並列開発計画（[issue-plan-strategy の parallel-plan.md](../../issue-plan-strategy/references/parallel-plan.md) で作る）か、単独のスプリント実行計画
（[sprint-plan.md](../../issue-plan-strategy/references/sprint-plan.md)。レーン 1 つの計画になり、計画名はその `name`）を、1 行で始める。

```text
/goal /ndf:development-workflow --parallel p1 -- 終わり: [ndf-parallel] finished p1 の行を出したとき
```

このセッションの conductor が**オーガナイザー**になる。計画の状態は 3 つのステートマシンが持つ。計画のステートマシン
（オーガナイザーが書く）→ レーンのステートマシン（レーンの conductor が書く）→ スプリントのステートマシン（`ndf progress`）である。
レーンの起動・生死の判定・一覧からの割り当て・計画の完了は耐久ワークフロー（`ndf lanes run`）が行う。オーガナイザーが行うのは、
リクエストへの回答・空いた時間にやることの一覧の作り直しと調整・レーンをまたぐ変更（レーンを足す・行を移す・上限を変える・止める）だけである。

## 手順

1. `ndf lanes start <並列開発計画> <スプリント実行計画>...` を打つ（単独のスプリント実行計画なら `ndf lanes start <スプリント実行計画>` だけ）。
   続くファイルは、並列開発計画のレーンが `sprint_plan` で指すスプリント実行計画をすべて渡す。計画のステートマシンが無ければ検査を通して作り
   （誤りがあれば何も作らずに止まる。検査は [parallel-plan.md](../../issue-plan-strategy/references/parallel-plan.md) の「検査」と
   [sprint-plan.md](../../issue-plan-strategy/references/sprint-plan.md) の「始める」）、作ってあれば渡したファイルが作成のときと同じかを確かめて、計画を始めて `ndf lanes run <計画名>` を
   切り離して起動する（`metrics.run_pid`。出力は計画の記録の保存先の `run.log`）。保存済みの計画を続けるときは、ファイルを渡さず
   `ndf lanes start --resume <計画名>` を打つ（下の「止める」）。Markdown の表から移した計画で保留した作業があれば、
   引継ぎ文書の「保留した作業」を読み、待つものが満たされたものを足す（[sprint-plan.md](../../issue-plan-strategy/references/sprint-plan.md) の「Markdown の表から移す」）。
   続けて `ndf lanes idle refresh p1` で空いた時間にやることの一覧を作る（下の「空いた時間にやること」）
2. `ndf lanes wait p1` を背景で打ち、完了の通知を待つ（[waiting.md](waiting.md) の形。前景の sleep で待たない）
3. 返った `items`（知らせ）ごとに下の表のとおりに対応し、`items` の有無にかかわらず `metrics.new_stalls` にも対応してから、
   結果の `next`（`ndf lanes wait p1 --after <番号> [--known-stalls ...]`）をバックグラウンドで打ち直す。`next` の `--known-stalls` は、今回の
   `metrics.new_stalls` を通知済みとして扱う。対応せずに `next` を打つと、もう通知されない

`wait` は、`--after` の番号より後の計画の事象のうち、リクエストが開いた（`request_opened`）・計画が完了した（`plan_completed`）・
行がフェーズの待ちに入った（`lane_held`）・行が終わった（`lane_row_ended`）ものをすべて返す。閉じたリクエストは返さない。知らせが無くても、
計画が終わった（完了か中止）か、まだ知らせていない止まり（`metrics.new_stalls`）が出たら返る。上限（`contracts/limits/parallel-wait.poll.json`）を
過ぎたら知らせの無いまま同じ番号で返るので、`ndf lanes idle refresh p1` を打ってから `next` を打ち直す。

| 知らせ（`items` の `kind`・`payload.body.kind`） | すること |
| --- | --- |
| `request_opened`・`lane_question` | レーンの質問である。下の「質問に回答する」 |
| `request_opened`・`lane-release` | レーンのリリース承認ゲートのリクエストである。下の「まとめたリリース」 |
| `request_opened`・`launch_failed` | 耐久ワークフローがレーンを起動できなかった（打ち直しの回数が尽きた・開発ループ以外の起動できない行・計画と別のリポジトリのレーン）。`detail` を読んで原因を直し、`ndf lanes request close p1 <リクエスト> --reason <理由>` で閉じる。閉じると、打ち直せば起動できる失敗のレーンを耐久ワークフローが起動し直す |
| `request_opened`・`lane_stalled` | 実行中の行のレーンが止まった（生死の判定が `stalled`・`ended`）。中身に最後に動いた時刻と起動の試みの回数が載る。`ndf lanes status p1` とレーンの画面（下の「レーンの画面を見るとき」）で確かめて利用者へ伝える。レーンが動き出せば耐久ワークフローが閉じる |
| `request_opened`・`halt_failed` | 最後の行が終わったレーンのラッパーを止められなかった。`ndf relay stop <ラッパー>` で止めてから、リクエストを閉じる。閉じるまで計画は完了しない |
| `request_opened`・`relist_pending` | 最後の行が終わった後の一覧の作り直しが、決まった秒（`contracts/limits/parallel-run.relist.json`）を過ぎても済んでいない。`ndf lanes idle refresh p1` を打ち、済めば知らせを閉じる。GitHub を読めないまま作り直しを待たないと決めたら、作り直さずに閉じる。作り直しが済むか知らせを閉じるまで計画は完了しない |
| `lane_held` | 行がフェーズの手前で待ちに入った（中身にレーン・行・フェーズ・フェーズごとの待つ先 `waiting`）。一覧を作り直し（`ndf lanes idle refresh p1`）、待つ先を読む（下の「7 つのフェーズ」）。待つ先が無くなれば耐久ワークフローが起動し直すので、オーガナイザーは起動しない。同じ待ちは 2 回返らない |
| `lane_row_ended` | 行が終わった（中身にレーン・行・終わり方 `outcome`）。一覧を作り直す（`ndf lanes idle refresh p1`） |
| `plan_completed`、または `metrics.state` が終わり | レーンごとの結果を要約し、`[ndf-parallel] finished p1` の行を出して終える |
| `metrics.new_stalls` がある（`items` があっても） | 回答が載った後に、レーンの conductor がスプリントを続けないまま猶予を過ぎた行である。`ndf lanes status p1` の行の `awaiting_next` を読み、利用者へ伝える |

レーンの様子は `ndf lanes status p1` で読む。レーンごとに状態・`after`・`touches`・行（キー・状態・入力・スプリントのステートマシンの ID・
今いるフェーズ `phase`）を返す。フェーズの待ちの行は `held`（待ったフェーズ `phase`・フェーズごとの待つ先 `waiting`・工程 `stage`・
待ち始めた時刻 `since`）を持ち、待つ先は読むときの最新の計画で求め直す。実行中の行を持つレーンには生死の判定（`liveness`）、マシン全体の稼働中の数の上限で起動を待つレーンには `machine_wait`（理由と数）が載り、集計の `metrics.machine` にマシンの稼働中の数と上限が載る
（[parallel-checks.md](parallel-checks.md) の「マシン全体のプランの本数」）。`metrics` に開いているリクエスト・閉じたリクエストと回答・
まとめたリリースの数が、`warnings` に止まりが載る。レーンの画面を見に行く前にこれを読む。

## 質問に回答する

並列開発計画の下で利用者へ問うのはオーガナイザーだけである。レーンの conductor が出した `AskUserQuestion` は、hook の guard
`ask-forward` が中継のシグナルファイルへ写し、中継のラッパーが `ndf lanes question` で計画のリクエスト（`lane_question`）にする
（[asking.md](asking.md) の「並列開発計画のレーン」）。同じ質問は 1 つのリクエストにまとまる。

1. リクエストの中身（レーン・`questions`）を読み、区分ごとに `AskUserQuestion` で利用者へ問う（`metadata.source` は中身の質問の区分）。
   各問いにはレーン名・課題・設計 PR の URL か作業の場所を添える
   - **レーンから中継された承認ゲートの質問は、オーガナイザーが書かない。** まとめたリリースの版上げの PR の質問は中継では届かないので、下の
     「まとめたリリース」の手順で作る。中継された質問では、[approval-request.md の「承認ゲートの質問」](approval-request.md#承認ゲートの質問) の
     `check --gate` で質問を作り直して記録と突き合わせ、記録した `questions` を変えずに、ゲートごとに 1 回ずつ出す。添えるのは、PR と承認資料から
     コピーした一覧（順・PR の URL・題・承認資料の場所）だけである。合わなければ `ndf progress reread <sprint_id>` を打つ（読み手役のステップは
     スプリントの作業場所で打たれる）。読み手役は起動しない
2. 回答をレーンのスプリントへ届ける。スプリントのステートマシンの ID は `ndf lanes status p1` の行の `sprint_id` にある
   - **設計承認ゲートの回答なら、届ける前に**そのレーンの `touches` を設計の結果の触るファイルに置き換え、`after` を `touches` が
     重なるレーンだけに絞る: `ndf lanes set p1 <レーン> --touches <設計の結果の触るファイル>... --after <重なるレーン>... --reason <理由>`。
     重なるレーンが無ければ `--after` を値無しで渡して空にする。一覧から割り当てたレーンは `touches` が空で、`after` に同じリポジトリの
     終わっていないレーンがすべて入っているので、合わせないと実装のフェーズで先のレーンをすべて待つ。合わせずに回答を届けても壊れないが、
     起動し直した行が `touches` の待ちで止まり、合わせた後にもう 1 回起動し直す
   - 承認ゲートの質問なら、質問に添えられた承認ゲートの結果（質問の id `metrics.gate.id` と回答ごとのルート）から、
     ルートの `ndf answer <スプリントの ID> --gate <質問の id> --result <回答の語> --reason <理由> --by organizer --key <冪等のキー>` を打つ
   - どの質問でも、続けて `ndf lanes answered <スプリントの ID> --answer <回答>` で回答をレーンの行へ載せる。耐久ワークフローが
     そのレーンの conductor を、`ndf lanes row resumed` を打ってスプリントを続ける（開発ループの行は `ndf loop get <レーン>` を読む）入力で起動する
3. `ndf lanes request close p1 <リクエスト> --reason <理由>` でリクエストを閉じる。開いたリクエストが残る間は計画を完了しない

## まとめたリリース

計画のレーンのスプリントがリリース承認ゲートに着くと、`ndf progress` がリリースのリクエスト（`lane-release`。中身にレーン・PR・課題・
スプリントのステートマシンの ID `sprint_state`）を計画のステートマシンへ書く。同じ質問には 1 回だけ書く。

1. 届いているリリースのリクエストを 1 本のリリースにまとめる。版上げの PR は workflow の `assemble` で作る（手順は `release` の Skill）
2. 版上げの PR のリリース承認ゲートは、会話のセッションのリリースと同じ経路で通す。まとめるリリースが 1 本だけでも同じである。
   オーガナイザーは承認資料を用意して下の順に打つ。判断の材料と質問の文は自分で書かず、読み手役も自分で起動しない
   （詳しくは [approval-request.md の「承認ゲートの質問」](approval-request.md#承認ゲートの質問)）
   1. 承認資料を用意する（[release-steps.md の「承認資料の対象のコミットを合わせる」](../../release/references/release-steps.md#承認資料の対象のコミットを合わせる)）
   2. 承認を問う直前に `ndf document-rebuild gate --gate release --pr <番号> --material <承認資料> --state-dir <保存先> --out <結果>` を打つ。
      この中で読み手役が起動され、質問と資料が記録される。`<保存先>` と `<結果>` はリポジトリの外に置く
   3. `ndf records reading check --gate release --pr <番号> --material <outputs.material.path> --questions-out <ファイル>` で突き合わせる（`<ファイル>` は新しく作った一時ディレクトリの中の、まだ無いファイル）
   4. `ndf release-steps present --pr <番号> --material <outputs.material.path>` で提示し、3 が書き出した質問を 1 字も変えずに
      `AskUserQuestion`（`ndf-gate:2`）で問う
   5. `present` の routes の `ndf release-steps answer ... --presented <HEAD> --material-sha256 <資料の SHA-256>` に `--by user` を足して打つ
3. 結果を `ndf lanes release p1 <リクエスト>... --result released --version <バージョン> --release <リリース記録の PR> --reason <理由>` で記録する。
   承認されなければ `--result rejected`。まとめたリクエストは同じトランザクションで閉じる
4. リクエストごとに `ndf lanes answered <sprint_state> --answer <released か rejected>` を打つ。起きたレーンの conductor がスプリントを続けると、`ndf progress` が
   記録した回答を承認ゲートの回答（`by: organizer`）として書き、出したバージョンとリリース記録の PR をスプリントの文脈へ写す

リクエストを出した後に PR の head が変わっていれば、回答は承認ゲートに断られ、待ちへ戻る。

**バージョン番号を持たないリポジトリ（`release.version_store.kind` が `none`）では、`--version` に出したものを指す 1 行の値
（例: `main abc1234`）を渡す。** 改行を含む値と空白だけの値は断られる。承認の回答を書くとき、本番に届く届け先が設定から 1 つに
決まれば一緒に記録し、レーンのデプロイの工程は worker を起動せずにその値で終わる（オーガナイザーが出したものを出し直さない）。

**バージョン番号を持たないリポジトリでは、オーガナイザーが反映を確かめた届け先ごとに `ndf release-steps record --version` を打つ**
（打つ時点は `release` の [release-steps.md の「バージョン番号を持たないリポジトリで届け先ごとに記録する」](../../release/references/release-steps.md#バージョン番号を持たないリポジトリで届け先ごとに記録する)）。
記録した届け先から、ほかの届け先を待たずにリリース後テストを始める（組の引き方は `release-verification` の「テストする組の引き方」）。

| 担い手 | 受け持つこと |
| --- | --- |
| オーガナイザー | `record` を打つところから、レーンへリリース結果を知らせるところまで。`record` の `complete` が真になり、デプロイ中に始めたテストがすべて記録を書いた後に、手順 3 の `ndf lanes release` を本番の PR ごとに打つ（`--release` にはその本番の PR の記録の PR を渡す）。`complete` が偽のうちは打たない。レーンの工程は進めない |
| レーンの conductor | 知らせを受けた後のレーンの工程（リリース後テストの残りの組・振り返り・課題を閉じる）。課題を閉じるときは、受け取った値を `records --version` に渡し、リリースが単位を 2 つ以上持つときは自分のスプリントブランチの名前を `--unit` に渡す（`progress-tracking` の「スプリントを閉じる」） |

## セッションの切り替え

**オーガナイザーの会話も、文脈の量の 2 つの値で切る**（[context-window.md](context-window.md) の「運用上限で hook が止める」）。

| 文脈の量 | 切る時点 |
| --- | --- |
| 判断開始の値（既定 450,000）以上 | hook の知らせを受けた後の、知らせを処理し終えて次の `wait` を張る前か、利用者への報告を終えた時点 |
| 運用上限（既定 600,000）以上 | hook に止められた時点。止められた後も下の 1〜3 に要る呼び出し（TaskStop・引継ぎ文書の Read・Write・Edit・`ndf records handoff check`）は通る |

切るときは、質問を出していなければ次の順で切る。引継ぎ文書は `.ndf/handoff/parallel-p1.md` で、「現在地」には新しい会話が
最初に打つ `wait` の 1 行（`--after <番号>` と `--known-stalls`。どの行かは下の 1 で決まる）を、「次に実行するコマンド」には
計画名と文書のパスの両方を含む 1 行を書く。

```text
/goal /ndf:development-workflow --parallel p1 .ndf/handoff/parallel-p1.md の続きから -- 終わり: [ndf-parallel] finished p1 の行を出したとき
```

起動と同じ 1 行（パスが無い）では、新しい会話が文書を名指しできず、保存した `--after` を戻せない。
`--parallel p1` を落とすと、新しい会話はオーガナイザーの手順に入らない。

1. 「現在地」に書く `wait` の行を決める。保存する行は、まだ処理していない知らせを次に返す行でなければならない。
   処理し終えた範囲の行を保存すると、閉じていないリクエスト（`lane_stalled` など）が再び返り、利用者への報告が重なる。
   - **背景の `wait` が無いとき**（判断開始の値で、通知を処理し終えて次の `wait` を張る前に切る通常の経路）: 止めるものは無い。
     直前に処理した結果の `next` を打たずに、その行をそのまま保存する。直前に打った `wait` の引数は保存しない
   - **背景の `wait` があるとき**: `TaskStop <task id>` で止め、完了通知で確かめる。`killed` で届けば、その `wait` を打った元の行を
     保存する（同じ `--after` で打ち直すと、まだ処理していない同じ知らせが返る）。`killed` 以外で届いたら止める前に `wait` が
     戻っていた。判断開始の値で切るときは、その結果を上の表のとおりに扱ってから 1 からやり直す（上の「背景の `wait` が無いとき」に
     当たり、結果の `next` を保存する）。運用上限で止められたときは結果を処理せず、その `wait` を打った元の行を保存する
2. 引継ぎ文書を書く。**文書が無ければ（その計画で最初の切り替え）、[handoff.md](handoff.md) の「セクションの形」の必須のセクションを
   すべて備えた本体を作る。** 「進め方（利用者の指示）」に起動のときの利用者の指示（並列の上限など）、「課題の順」に計画のレーンと
   行の状態、「現在地」に 1 で決めた `wait` の行と開いているリクエスト（Markdown の表から移した計画で保留した作業があれば、「現在地」の下の `### 保留した作業`。
   書く中身は [sprint-plan.md](../../issue-plan-strategy/references/sprint-plan.md) の「保留した作業の記録」）、「次にやること」の 1 つ目に「現在地」の `wait` を背景で
   打つこと、「次に実行するコマンド」に上の 1 行の `ndf-next` のブロックを書く。「課題の順」は、判断開始の値で切るときは
   `ndf lanes status p1` から書く。**運用上限で止められた後は `ndf lanes status p1` も hook に断られる**ので、会話の中にある
   計画のファイルの中身と最後に読んだ `ndf lanes status p1` の結果から書き、どの時点の状態かを添える。このときは
   「次にやること」の 2 つ目に「再開したら `ndf lanes status p1` を読み、「課題の順」を最新の状態に直す」を書く。
   **文書があれば**「現在地」「次にやること」「次に実行するコマンド」を書き直し、「課題の順」は変わった行だけを直す
   （運用上限の後で最新の状態を読めないときは、同じく再開後に直すことを「次にやること」へ書く）。書いたら
   `ndf records handoff check` で確かめる
3. 確かめが通れば `ndf-next` を出して切る。通らなければブロックを出さずに理由を伝える

**1 を飛ばすと、「現在地」に保存する `wait` の行（`--after` の値）が、実際に処理し終えた知らせと食い違うことがある。** `wait` だけが残っているなら、
ラッパーは次のセグメントへ切り替え、`wait` は子と一緒に終わる（[relay-background.md](relay-background.md) の「どの場面で何を待つか」）。`wait` を止めても耐久ワークフローとレーンは止まらない。

**新しいセッションは、名指しされた文書を読んでから「手順」を通す。** 1 の `start` は動いている計画をそのまま読む。
2 の最初の `wait` は `ndf lanes wait p1` でなく、文書の「現在地」の `wait` の行（保存した `--after` と `--known-stalls`）を
そのまま背景で打つ。その間に開いたリクエストはこの `wait` が返す。文書が無い・「現在地」に `wait` の行が無いときだけ
`ndf lanes wait p1` から始める（開いているリクエストがすべて返る）。

## 耐久ワークフローがすること

`ndf lanes run` は計画が終わるまで、1 周ごと（`parallel-run.poll`。`NDF_PARALLEL_POLL` で秒を変えられる）に計画とレーンの
ステートマシンを読み、次のどれかを 1 つ打つ。同じ計画の `run` は 1 本に限り、落ちた後の回復で済んだ起動を打ち直さない。

| 場面 | 打つもの |
| --- | --- |
| 次の行を始められるレーンがある（マシン全体のプランの本数に収まる。開発ループの行は `after` を満たす。スプリントの行は `after` を見ないが、`after` の起点のレーンにまだ始まっていない行が残るなら、空きが 2 以上のときだけ始める） | 同じ名前の元のラッパーを止めてから、`ndf relay spawn` でレーンの conductor を起動する。最初の入力は `ndf progress new <スプリント名> --mode <モード> --issues <課題>... --parent <レーンのステートマシン>` → `ndf lanes row start`（開発ループの行は `ndf progress new --loop <レーン>` → `ndf lanes row start` → `ndf loop start <レーン> --row <ID>`） |
| フェーズの待ちの行の待つ先が無くなった | そのレーンの conductor を、スプリントを続ける入力で既存の席のまま 1 回だけ起動し直す（マシン全体の上限の判定は通さない）。待つ行のラッパーは止めず、待つ間もスロットを使ったまま待つ。起動し直しが決まった回数続けて失敗したら、打ち直さずに `launch_failed` のリクエストを書く |
| 回答が載った実行中の行（`ndf lanes answered`） | そのレーンの conductor を、回答の後にスプリントを続ける入力で起動する。同じ回答では 1 回だけ |
| 計画の行で始められるもの（始める行・起動し直し）が無く、マシン全体の空きが 1 以上で、一覧が空でない | 割り当て: 一覧の先頭の課題を新しいレーン（その課題のスプリントの行 1 つ・`touches` は空・`after` は同じリポジトリの終わっていないレーンのすべて）として足し、同じトランザクションで一覧から外す。1 回に足すのは 1 本で、足したレーンが始まるまでは次を足さない。計画が `paused`・中止なら足さない |
| 認証の失敗で `/goal` が外れたレーン | 子を起動するアカウントが使えれば、`/goal` を入れ直して続ける入力で再起動する（上限の回数まで） |
| 起動が打ち直しても通らない・起動の後に行が実行中にならない | `launch_failed` のリクエストを書く |
| 実行中の行のレーンが止まった | `lane_stalled` のリクエストを書く。承認ゲートや質問の回答を待つ行は正常な待ちで知らせない |
| 最後の行が終わったレーンのラッパーが動いている | 止める。止められなければ `halt_failed` のリクエストを書く。全レーンの行が終わった後も、割り当てより先に止める |
| 全レーンの行が終わった後、最後の行の終わりの後の一覧の作り直しが決まった秒を過ぎても済んでいない | `relist_pending` のリクエストを 1 回だけ書く |
| 全レーンの行が終わり、開いたリクエストが無く、一覧が空で（足せずに飛ばした課題だけが残る場合を含む）、最後の行の終わりの後の一覧の作り直しが済んだ | 計画を完了にする。一覧が残る間と、作り直しが済むまでは完了にしない |

レーンは計画のリポジトリ（`start` を打った場所）で起動する。計画の設定のレーンに計画と違う `repo` を書いたレーンは、
保存先を解決できないため起動できない失敗（`launch_failed`）になる。

## 7 つのフェーズ

**計画の行のスプリントは、工程を 7 つのフェーズに分けて流す。** フェーズは工程の定義の `metadata.ndf.phase` が指し、排他の規則・順序・
文脈の依存と担い手をフェーズの表（`contracts/workflow/phases.json`）が持つ。スプリントの工程を進める `next` は、行がまだ入っていないフェーズの
工程を始める手前で、そのフェーズの排他を確かめ、入るか待つかを 1 回で決める。待つ行はどのフェーズも占めない。

| フェーズ（`phase`） | 触る共有のもの | 排他の規則（`exclusion`） | 待ちが解ける時点 |
| --- | --- | --- | --- |
| 設計（`design`） | その課題の文書と設計 Pull Request | `none`（待たない） | — |
| 実装（`implement`） | コード（`touches`）・テストのスロット | `after_touches`（レーンの `after` を満たし、`touches` が確定している。一覧から割り当てたレーンは `touches` が空でなくなったとき確定する） | `after` をすべて満たし `touches` が確定した後の読み直し |
| リリース（`release`） | リポジトリのバージョン | `organizer_batch`（行は待たず、オーガナイザーがまとめたリリースで 1 本にする） | — |
| 確定仕様化（`spec`） | 確定仕様の該当ファイル | `registered_paths`（登録したパスが、同じリポジトリで確定仕様化にいるほかの行の登録と重なれば待つ） | 重なる行が確定仕様化を出た後の読み直し |
| 検証（`verify`） | 利用者の環境に入ったバージョン・本物のアカウント | `none` | — |
| 振り返り（`retrospective`） | Issue・Pull Request のコメントと新しい起票 | `none` | — |
| 棚卸し（`backlog`） | Issue の本文・マイルストーン・着手の順位 | `none` | — |

同じ行の中の順序は、排他と別にフェーズの表の `requires`（先に終わっている必要があるフェーズ）が決める。モードが持たないフェーズは
終わったとみなす。行の中で同時に動く工程は 1 つで、確定仕様化が登録の重なりで待つ間は、順序の許す検証を先に流す。承認ゲートの回答を
待つ間は別の工程を始めない。クリーンアップはフェーズを持たず、マージの直後（本番の承認を取るリポジトリではデプロイの直後）にある。

```mermaid
flowchart LR
  D["設計"] --> I["実装"]
  I --> R["リリース"]
  I --> S["確定仕様化"]
  R --> V["検証"]
  V --> T["振り返り"]
  T --> B["棚卸し"]
  S --> B
```

- **`after` が効くのは、スプリントの行では実装のフェーズの手前だけである。** 設計は `after` を待たずに流れる。開発ループの行は、今のとおり
  `after` を満たすまで行が始まらない。計画の外のスプリント（`--parent` 無し）はどのフェーズでも待たない
- **フェーズの待ちは `lane_held` の知らせと `ndf lanes status p1` の行の `held` で読む。** `held.waiting` がフェーズごとの待つ先で、
  実装では満たしていない `after` の値か未確定の `touches`、確定仕様化では登録が重なる行である。待つ先を無くす手は、先の行の終わりを
  待つか、`ndf lanes set` で `touches`・`after` を直すことだけである
- **確定仕様化に着いた行の最初の `next` は、記録を書かずに登録を求める**（結果の `metrics.register`）。レーンの conductor は設計文書と
  実装計画から書く確定仕様のパスを決め、`next` に `--spec-paths <パス>...` を付けて打ち直す（パスには glob も使える。決め方は
  `plan-to-spec`）。確定仕様を書かないなら `--spec-paths none` で登録し、重なりを見ずに入る

## 設計を直す

**実装の待ちが解けて実装の工程を始めるとき、`next` は待つ間に基のブランチで変わったファイルのうちレーンの `touches` に当たるものを
結果の `metrics.drift` に載せる。** 1 件以上あるか読めなかった（`null`）ときは工程を始めない。レーンの conductor は変わったファイルを
読み、設計の前提を確かめる。

| 判断 | 打つもの |
| --- | --- |
| 設計のまま続ける | 結果の `next`（確認の理由を求める）に `--drift-reviewed <理由>` を付けて打つ |
| 前提が変わった | 行を中止し（`ndf progress cancel` → `ndf lanes row end --outcome cancelled`）、同じ課題の行を足して（`ndf lanes row add`）設計からやり直し、設計承認ゲートを通し直す |

## 空いた時間にやること

**計画のステートマシンは、マシンのスロットが空いたときに流す課題の一覧を持つ。** 項目は計画の行の課題のマイルストーン（`--milestone`
で足せる）にある開いた Issue のうち、計画のどの行（終わった行と中止した行を含む）にも無く、設計の無い（設計文書が基のブランチに無く、
設計 Pull Request も開いていない）ものである。並びは先頭へ出した項目（出した順）→ マイルストーンの連番の昇順（連番の無いものは後ろ）→
課題の番号の昇順で、GitHub へは書かない。

| すること | 打つもの |
| --- | --- |
| 作り直す | `ndf lanes idle refresh p1 [--milestone <番号>...]` |
| 先頭へ出す・外す・調整を消す | `ndf lanes idle set p1 --pin <課題>` / `--exclude <課題>` / `--clear <課題>` と `--reason <理由>` |
| 読む | `ndf lanes idle show p1`（項目・作った時刻・マシン全体の空き。GitHub を読まない） |

- **作り直すのは 4 つの時点である。** 計画を始めたとき・行が終わったとき（`lane_row_ended`）・待ちの知らせ（`lane_held`）を受けたとき・
  `wait` が知らせ無しで上限で返ったとき
- **最後の一覧の後に計画の事象が無く、その取得の始まりから決まった秒（`contracts/limits/parallel-run.idle-reuse.json`）を越えていなければ、
  `refresh` は GitHub と基のブランチを読まずに前の一覧を返す**（結果の `metrics.reused` が真）。ただし、`wait` が知らせ無しで上限で
  返った時点では、使い回しは効かない。`wait` の上限（`contracts/limits/parallel-wait.poll.json`）が使い回せる秒より長く、前の作り直しから
  いつもその秒を越えているためである。そのため、計画に変化が無くても時間切れのたびに 1 回作り直し、GitHub の呼び出しと基のブランチの取得が
  1 回分ずつ増える。この時点で作り直すのは、マイルストーンへの課題の追加や設計 Pull Request の作成など、計画の事象に載らない GitHub の側の
  変化を拾うためである
- **計画の目的に沿わない課題は外し（`--exclude`）、ほかの課題の依存の先になる課題は先頭へ出す（`--pin`）。** 外した課題は作り直しでも外したままになる
- **割り当ては耐久ワークフローが行う**（「耐久ワークフローがすること」）。オーガナイザーは一覧を読んで `lane add` を打たない。足したレーンの
  `touches`・`after` は、設計承認の回答を届ける前に合わせる（「質問に回答する」の 2）
- **`refresh` が `work_stopped`（GitHub か基のブランチを読めない）で止まったら、前の一覧は残る。** 次の作り直しの時点で打ち直す
- **一覧を書けるのは、人が始めたオーガナイザーの会話だけである。** 耐久ワークフローの起動経路（`NDF_LANES_RUN`）・レーンの中継の子
  （`NDF_RELAY_PLAN`）・NDF が起動した AI の子と人のいない実行（`NDF_AI_CHILD`・`NDF_FACTORY_RUN`・`NDF_ORGANIZER_DIR`）から打った
  `refresh`・`set` は断られる

## レーンをまたぐ変更

上限を変えるのは人の指示を受けたときだけである。オーガナイザーは値を人へ問うてから打つ。

| すること | 打つもの |
| --- | --- |
| レーンを足す | 足すレーン 1 本の設定を JSON のファイルに書き（形は [parallel-plan.md](../../issue-plan-strategy/references/parallel-plan.md) の「レーンごとに決めること」）、`ndf lanes lane add p1 <JSON のファイル>`。`sprint_plan` のレーンは、指したスプリント実行計画のファイルを続けて渡す |
| レーンの `touches`・`after` を変える | `ndf lanes set p1 <レーン> [--touches <場所>...] [--after <先>...] --reason <理由>`。`name` と `repo` は変えられない |
| マシン全体の稼働中の数の上限を変える | `ndf relay cap --named <数>`（消すのは `--clear`）。計画ごとの上限は無い（[parallel-checks.md](parallel-checks.md) の「マシン全体の稼働中の数」） |
| 課題の行を別のレーンへ移す | `ndf lanes move p1 <元のレーン> <行> <先のレーン> --reason <理由>`。作業から作った行は断られる（I37）ので、作業 1 つのスプリント実行計画にして `ndf lanes lane add p1 <JSON のファイル> <スプリント実行計画> --replace <元のレーン>/<行>` で移す（[parallel-plan.md](../../issue-plan-strategy/references/parallel-plan.md) の「作業を別のレーンへ移す」） |

どの変更も、計画の決まり（触る場所の重なり `I13`・課題の重なり `I19`・`after` の輪 `I21`。[parallel-checks.md](parallel-checks.md)）に
新しく当たれば何も書かずに断る。リクエストに応えた変更なら `--request <リクエスト>` を付けると同じトランザクションで閉じる（`lane add`・`set`）。
レーンの中の行（足す・並べ替える・中止にする・外した課題を次の行へ入れる）は、そのレーンの conductor が `ndf lanes row` で書く。

## 外のオーガナイザーのレーン（`NDF_ORGANIZER_DIR`）

環境変数 `NDF_ORGANIZER_DIR` があるセッションは、外のオーガナイザー（サービスのランナーなど）の下のレーンである。
名前は `NDF_ORGANIZER_LANE` で、計画のステートマシンの代わりに保存先のファイルでやり取りする（パスと項目は
`contracts/domains/ndf-files.json` の `organizer-request`・`organizer-answer`）。

| 点 | 決まり |
| --- | --- |
| リリース | リリース承認ゲートに着くと、`ndf progress` が `requests/<id>.json` へリクエストを書く（同じ ID は上書きしない）。外のオーガナイザーが `answers/<id>.json`（`result` は `released` か `rejected`）を書いた後にスプリントを続けると、`ndf progress` がそれを承認ゲートの回答（`by: organizer`）として書く |
| リクエストを示す前 | 外のオーガナイザーは、利用者へ示す直前に 1 回 `ndf progress request-status <リクエストの sprint_state> <リクエストの id> --cwd <レーンのリポジトリ>` を打つ。`ok` で `metrics.valid` が真のときだけ示し、偽ならリクエストを捨てて承認を求めない。コマンドが失敗したら示さずに打ち直す。回答を書く前には打たない。計画のステートマシンのリクエストでは打たない |
| 工程の開き直し | 開き直す工程が出したリクエストのうち、NDF が作ったと確かめられて中身が変わっていないファイルは消す（消せなければ開き直さずに断る）。作成を確かめられない・中身が違う・ファイルが無いものは消さず、開き直しの結果の `warnings` に載る。取り下げたリクエストへの回答は、承認として読まない |
| 質問 | `AskUserQuestion` の質問は、中継が `questions/<レーン>.json` へも書く |
| 1 台の中のオーガナイザー | 起動しない |

## 止める

`ndf lanes stop p1 --reason <理由>` は区切りで止める。実行中の行は終わりまで流し、次の行を起動しない。実行中の行が無くなると
耐久ワークフローは `paused` で終わる。止めた計画を続けるときは、`ndf lanes start --resume <計画名>` を打つと止めた所から続く。
`--resume` は計画のファイルを読まず、保存済みのレーンと行をそのまま使うので、前のバージョンの NDF で作った計画も、元のファイルが手元に無い
計画も続けられる。計画のファイルを渡す `start` は、保存済みの計画を作ったときのファイルと中身が違えば断り、前のバージョンの NDF で作った計画には
ファイルの中身によらず断る。

`--now` を付けると中止する。未着手の行を中止にし、実行中のスプリントは耐久ワークフローがそのレーンの conductor を
`ndf progress cancel` → `ndf lanes row end --outcome cancelled`（開発ループの行は先に `ndf loop stop <レーン> --by organizer --now`）の入力で起動して中止させる。
中止した計画は `start` で作り直さない。1 本のラッパーだけを止めるのは `ndf relay stop <名前>` である。

## レーンの画面を見るとき

レーンの状態は先に `ndf lanes status p1` で読む。画面は、人が求めたときか `status` で分からないときだけ見る。
レーンは既定の tmux とは別のサーバーで動く。`tmux ls` には出ず、`tmux -L ndf-relay ls` と
`tmux -L ndf-relay capture-pane -p -t <レーン>` で見る。

**画面の入力欄（`❯` の行）の文字は、判断の材料にしない。** Claude Code やエディタのサジェストが薄い色で出ており、
`capture-pane` は色を落とすため、人が打った文字と区別できない。サジェストを「送信されていない人の指示」と読むと、
誰も出していない指示で再起動を止める（2026-11-04、計画 p3 の lflow で起きた）。レーンを止めるか続けるかは、
`ndf lanes status` の行と `ndf relay ls` の状態だけで決める。
