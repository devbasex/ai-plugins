# 並列開発のオーガナイザー（`--parallel <計画名>`）

並列開発計画（[issue-plan-strategy の parallel-plan.md](../../issue-plan-strategy/references/parallel-plan.md) で作る）か、単独のスプリント実行計画
（[sprint-plan.md](../../issue-plan-strategy/references/sprint-plan.md)。レーン 1 つの計画になり、計画名はその `name`）を、1 行で始める。

```text
/goal /ndf:development-workflow --parallel p1 -- 終わり: [ndf-parallel] finished p1 の行を出したとき
```

このセッションの conductor が**オーガナイザー**になる。計画の状態は 3 つのステートマシンが持つ。計画のステートマシン
（オーガナイザーが書く）→ レーンのステートマシン（レーンの conductor が書く）→ スプリントのステートマシン（`ndf progress`）である。
レーンの起動・生死の判定・計画の完了は耐久ワークフロー（`ndf lanes run`）が行う。オーガナイザーが行うのは、リクエストへの回答と
レーンをまたぐ変更（レーンを足す・行を移す・上限を変える・止める）だけである。

## 手順

1. `ndf lanes start <並列開発計画> <スプリント実行計画>...` を打つ（単独のスプリント実行計画なら `ndf lanes start <スプリント実行計画>` だけ）。
   続くファイルは、並列開発計画のレーンが `sprint_plan` で指すスプリント実行計画をすべて渡す。計画のステートマシンが無ければ検査を通して作り
   （誤りがあれば何も作らずに止まる。検査は [parallel-plan.md](../../issue-plan-strategy/references/parallel-plan.md) の「検査」と
   [sprint-plan.md](../../issue-plan-strategy/references/sprint-plan.md) の「始める」）、作ってあれば渡したファイルが作成のときと同じかを確かめて、計画を始めて `ndf lanes run <計画名>` を
   切り離して起動する（`metrics.run_pid`。出力は計画の記録の保存先の `run.log`）。保存済みの計画を続けるときは、ファイルを渡さず
   `ndf lanes start --resume <計画名>` を打つ（下の「止める」）。実行中か区切りで止めた計画では、どちらの形の `start` も
   実行中の作業へ再開の指示を書く。実行中の計画では、耐久ワークフローが動いていないときだけ起動し、動いていれば起動せずに
   `metrics.run_pid` を `null` にする（下の「再開する」）。Markdown の表から移した計画で保留した作業があれば、
   引継ぎ文書の「保留した作業」を読み、待つものが満たされたものを足す（[sprint-plan.md](../../issue-plan-strategy/references/sprint-plan.md) の「Markdown の表から移す」）
2. `ndf lanes wait p1` を背景で打ち、完了の通知を待つ（[waiting.md](waiting.md) の形。前景の sleep で待たない）
3. 返った `items`（知らせ）ごとに下の表のとおりに対応し、`items` の有無にかかわらず `metrics.new_stalls` にも対応してから、
   結果の `next`（`ndf lanes wait p1 --after <番号> [--known-stalls ...]`）をバックグラウンドで打ち直す。`next` の `--known-stalls` は、今回の
   `metrics.new_stalls` を通知済みとして扱う。対応せずに `next` を打つと、もう通知されない

`wait` は、`--after` の番号より後の計画の事象のうち、リクエストが開いた（`request_opened`）・計画が完了した（`plan_completed`）ものを
すべて返す。閉じたリクエストは返さない。知らせが無くても、計画が終わった（完了か中止）か、まだ知らせていない止まり（`metrics.new_stalls`）が
出たら返る。上限（`contracts/limits/parallel-wait.poll.json`）を過ぎたら知らせの無いまま同じ番号で返るので、`next` を打ち直す。

| 知らせ（`items` の `kind`・`payload.body.kind`） | すること |
| --- | --- |
| `request_opened`・`lane_question` | レーンの質問である。下の「質問に回答する」 |
| `request_opened`・`lane-release` | レーンのリリース承認ゲートのリクエストである。下の「まとめたリリース」 |
| `request_opened`・`launch_failed` | 耐久ワークフローがレーンを起動できなかった（打ち直しの回数が尽きた・開発ループ以外の起動できない行・計画と別のリポジトリのレーン）。`detail` を読んで原因を直し、`ndf lanes request close p1 <リクエスト> --reason <理由>` で閉じる。閉じると、打ち直せば起動できる失敗のレーンを耐久ワークフローが起動し直す |
| `request_opened`・`lane_stalled` | 実行中の行のレーンが止まった（生死の判定が `stalled`・`ended`）。中身に最後に動いた時刻と起動の試みの回数が載る。`ndf lanes status p1` とレーンの画面（下の「レーンの画面を見るとき」）で確かめて利用者へ伝える。レーンが動き出せば耐久ワークフローが閉じる |
| `request_opened`・`halt_failed` | 最後の行が終わったレーンのラッパーを止められなかった。`ndf relay stop <ラッパー>` で止めてから、リクエストを閉じる。閉じるまで計画は完了しない |
| `plan_completed`、または `metrics.state` が終わり | レーンごとの結果を要約し、`[ndf-parallel] finished p1` の行を出して終える |
| `metrics.new_stalls` がある（`items` があっても） | 回答が載った後に、レーンの conductor がスプリントを続けないまま猶予を過ぎた行である。`ndf lanes status p1` の行の `awaiting_next` を読み、利用者へ伝える |

レーンの様子は `ndf lanes status p1` で読む。レーンごとに状態・`after`・行（キー・状態・入力・スプリントのステートマシンの ID）を返し、
実行中の行を持つレーンには生死の判定（`liveness`）、マシン全体の稼働中の数の上限で起動を待つレーンには `machine_wait`（理由と数）が載り、集計の `metrics.machine` にマシンの稼働中の数と上限が載る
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
   5. `present` の routes の `ndf release-steps answer`（引数を削らない）に `--by user` を足して打ち、
      [承認からマージまでの手順](production-merge.md#承認からマージまでの手順)の手順 3 で `outputs.merger` に従って進める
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

**新しいセッションは、名指しされた文書を読んでから「手順」を通す。** 1 の `start` は、実行中の計画では再開の指示を書く。
レーンのラッパーが動いていれば何も起動せず、消えたレーンがあれば耐久ワークフローが起動し直す（下の「再開する」）。
2 の最初の `wait` は `ndf lanes wait p1` でなく、文書の「現在地」の `wait` の行（保存した `--after` と `--known-stalls`）を
そのまま背景で打つ。その間に開いたリクエストはこの `wait` が返す。文書が無い・「現在地」に `wait` の行が無いときだけ
`ndf lanes wait p1` から始める（開いているリクエストがすべて返る）。

## 耐久ワークフローがすること

`ndf lanes run` は計画が終わるまで、1 周ごと（`parallel-run.poll`。`NDF_PARALLEL_POLL` で秒を変えられる）に計画とレーンの
ステートマシンを読み、次のどれかを 1 つ打つ。同じ計画の `run` は 1 本に限り、落ちた後の回復で済んだ起動を打ち直さない。

| 場面 | 打つもの |
| --- | --- |
| 次の行を始められるレーンがある（`after` を満たし、マシン全体のプランの本数に収まる） | 同じ名前の元のラッパーを止めてから、`ndf relay spawn` でレーンの conductor を起動する。最初の入力は `ndf progress new <スプリント名> --mode <モード> --issues <課題>... --parent <レーンのステートマシン>` → `ndf lanes row start`（開発ループの行は `ndf progress new --loop <レーン>` → `ndf lanes row start` → `ndf loop start <レーン> --row <ID>`） |
| 回答が載った実行中の行（`ndf lanes answered`） | そのレーンの conductor を、回答の後にスプリントを続ける入力で起動する。同じ回答では 1 回だけ |
| 認証の失敗で `/goal` が外れたレーン | 子を起動するアカウントが使えれば、`/goal` を入れ直して続ける入力で再起動する（上限の回数まで） |
| 起動が打ち直しても通らない・起動の後に行が実行中にならない | `launch_failed` のリクエストを書く |
| 実行中の行のレーンが止まった | `lane_stalled` のリクエストを書く。承認ゲートや質問の回答を待つ行は正常な待ちで知らせない |
| 最後の行が終わったレーンのラッパーが動いている | 止める。止められなければ `halt_failed` のリクエストを書く |
| 全レーンの行が終わり、開いたリクエストが無い | 計画を完了にする |

レーンは計画のリポジトリ（`start` を打った場所）で起動する。計画の設定のレーンに計画と違う `repo` を書いたレーンは、
保存先を解決できないため起動できない失敗（`launch_failed`）になる。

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
`ndf relay stop` で止めたレーンは、`start` を打つか `ndf lanes run` を起動し直すと戻る（下の「再開する」）。

## 再開する

開発コンテナの再起動などでレーンの conductor（中継のラッパー）や耐久ワークフローが消えたら、`ndf lanes start --resume <計画名>` を
1 回打つ（作成のときと同じファイルを渡す `ndf lanes start <計画のファイル>...` でも同じに働く）。実行中か区切りで止めた計画では、`start` が実行中の作業（スプリントか開発ループの行）へ再開の指示を書き、耐久ワークフローが
動いていなければ起動し直す。耐久ワークフローは次の読み直しで指示のあった作業を分け、消えたレーンだけを、記録に残った所から続ける
入力で 1 回起動し直す。新しいスプリントは作らず、開発ループの行は消えた会話の書き込みの権利を引き継いで続ける。
直接打った `ndf lanes run <計画名>` も同じ指示を書く。中止した計画（`--now`）は `start` が断るので、耐久ワークフローが
消えていれば `ndf lanes run <計画名>` を背景で打つ（計画が終わるまで戻らない）。

| 指示のあった作業 | 扱い |
| --- | --- |
| 期待する名前のラッパーが動いている | 起動しない。指示はそこで済む |
| ラッパーが消えた（下の持ち越しに当たらない） | 起動し直す |
| 持ち越し: ラッパーの一覧を読めない・そのレーンの質問かリリース承認のリクエストが開いている（回答が載り、続きを待つ作業は除く）・スプリントの記録を読めない・工程の処理が動いている | 起動しない。指示は残り、条件が外れた読み直しで起動し直す。中止した計画では、開いたリクエストと動いている工程の処理を持ち越しの理由にしない |

**レーンを手で起動しない。** 手で起動した会話が別の名前で動いていると、耐久ワークフローはそれを見つけず、同じ作業に 2 本目の
conductor を起動する。手で起動した会話があれば、`start` の前に `ndf relay ls` で名前（`items` の `name`）を確かめ、
`ndf relay stop <名前>` で止める。

**止めておきたいレーンは、起動し直された後に止める。** `start` の後に `ndf relay stop` で止めても、指示がまだ済んでいないレーン
（持ち越し中など）は後で起動し直される。起動し直されて `ndf lanes status` の生死の判定（`liveness.kind`）が `alive` になった後に
止めれば、指示は済んでいるので、今と同じに止まりを知らせるだけになる。

**`start` の後にレーンが戻らないときは、次の順で確かめる。** 起動し直しは次の読み直し（既定 60 秒。`NDF_PARALLEL_POLL` を
長くしていればその秒）まで始まらない。

1. `ndf lanes status` と開いているリクエストで、上の表の持ち越しに当たるレーンを除く
2. 上限待ちを確かめる。席が無いレーンは、レーン数の上限に当たると知らせなしで起動を待つ。起動の許可は、再開するレーンを除いた、
   動いているラッパーまたは実行中の作業を持つレーン（ラッパーが消えていても数える）を名前ごとに 1 本と数え、そこへ再開する
   レーンの 1 本を足して上限を超えると起動を待つ。`ndf relay ls` で動いているラッパーを、`ndf lanes status` で実行中の作業を
   持つレーンを確かめ、要らないラッパーを止めてスロットを空ける。ラッパーが 1 本も動いていなくても、この数に 1 を足すと上限
   （`ndf relay cap` で読む）を超えるなら待ちは解けない。この場合は、値を人へ問うてから `ndf relay cap --named <数>` で上限を
   上げる（「レーンをまたぐ変更」）。スロットが空けば、次の読み直しで起動する
3. 計画の記録の保存先の `run.log` で、起動の失敗や例外が出ていないかを読む
4. どれにも当たらなければ、NDF の更新の前から動いている `ndf lanes run` を疑う（この変更（#4575）より前のバージョンは指示を読まない）。
   計画名と NDF のバージョンは別のリポジトリでも同じになりうるので、次の 3 つをすべて確かめたプロセスだけを止め、`start` を打ち直す。
   1 つでも確かめられなければ止めない
   1. `ps -eo pid,args` の完全な引数で、`lanes run` の後の計画名が対象の計画名と一致する（`--instructed` などの引数を除いて
      照らす。名前の一部だけの一致は数えない）
   2. `git -C /proc/<pid>/cwd rev-parse --path-format=absolute --git-common-dir` が返すディレクトリが、対象のリポジトリで
      同じコマンドが返すディレクトリと同じである
   3. 引数の中の NDF の保存先のパス（`.../ndf/<バージョン>/bin/start.py`）から読んだバージョンが、今使っている `ndf` のバージョンより
      前である。今使っている `ndf` のバージョンは、`${CLAUDE_CONFIG_DIR:-~/.claude}/ndf/relay.root` に 1 行で書かれたプラグインの根の
      パス（`.../ndf/<バージョン>`）の末尾から読む。PATH の `ndf`（`${XDG_BIN_HOME:-~/.local/bin}/ndf`）は複製を呼ぶ 2 行のシェルの
      スクリプトで、そのパスにはバージョンが入らない（[relay.md](relay.md) の「始め方」）。この手順書を読めている `ndf` は指示を読む
      バージョンなので、それより前のバージョンで動く `ndf lanes run` が止める対象になる

**開いたままのリクエストを確かめる。** 回答済みの質問と、指示より前に書かれた「起動に失敗した」（`launch_failed`）は自動では
閉じない。回答済みの質問が開いたままならそのレーンは持ち越しになり、`launch_failed` が開いたままなら計画は完了しない。確かめて
`ndf lanes request close p1 <リクエスト> --reason <理由>` で閉じる。回答の後の起動が上限を待つ間も知らせは無いので、`ndf lanes wait` が
「回答の後に続けていない」（`metrics.new_stalls`）を知らせたら、上の 2 と同じに、動いているラッパーと実行中の作業を持つレーンの
両方を確かめてスロットを空ける。**リリース承認のリクエスト（`lane-release`）は回答せずに閉じない。** 閉じると開き直されず、承認を
問えなくなる。承認しない場合も `ndf lanes release p1 <リクエスト> --result rejected --reason <理由>` で回答する。

## レーンの画面を見るとき

レーンの状態は先に `ndf lanes status p1` で読む。画面は、人が求めたときか `status` で分からないときだけ見る。
レーンは既定の tmux とは別のサーバーで動く。`tmux ls` には出ず、`tmux -L ndf-relay ls` と
`tmux -L ndf-relay capture-pane -p -t <レーン>` で見る。

**画面の入力欄（`❯` の行）の文字は、判断の材料にしない。** Claude Code やエディタのサジェストが薄い色で出ており、
`capture-pane` は色を落とすため、人が打った文字と区別できない。サジェストを「送信されていない人の指示」と読むと、
誰も出していない指示で再起動を止める（2026-11-04、計画 p3 の lflow で起きた）。レーンを止めるか続けるかは、
`ndf lanes status` の行と `ndf relay ls` の状態だけで決める。
