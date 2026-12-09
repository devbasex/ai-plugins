# 並列開発計画のレーン: 自分では進められない待ちの間、conductor がターンを終えて静かに待てるようにする実装計画（#5350）

受け入れ条件のハッシュ値: #5350=1b72d9aa790f

## 関連リンク

- 要求仕様: [issue-5350-requirements.md](./issue-5350-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/5350 ）。受け入れ条件は `5350:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-5350-design.md](./issue-5350-design.md)。詳細設計は設計書の「どこを変えるか」に畳んである（新設する関数 0・シグネチャを変える関数 0。新設は定数 1 つ）
- モード: `standard`（レーンの `/goal` の終わりの条件・hook・手順書を変え、スプリントの課題が 4 件あるため）

## 修正対象

設計書の「どこを変えるか」の表から引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/contracts/lane_wait.py`（新設） | ターンを終える合図の定数 `TURN_END` だけを置く。ほかのモジュールを読み込まない |
| `plugins/ndf/src/ndf/progress/lane/launch.py` | `GOAL_END` を、行の終わりの節と `TURN_END` を埋め込んだ節の 2 つから組む。モジュールの説明も同じ 2 つの終わり方に直す |
| `plugins/ndf/src/ndf/progress/run_view.py` | `phase_report` のフェーズの待ちの要約の末尾の文字列リテラルを `TURN_END` に替える |
| `plugins/ndf/src/ndf/progress/gate/entry.py` | `present` で、リリースのリクエストを計画へ出したとき（`kind` が `plan`）だけ、結果の `summary` の末尾に `TURN_END` を足す |
| `plugins/ndf/src/ndf/domains/hooks/guards/stop_wait.py` | `check` の最初（`skip:empty` と `skip:asked` より前）で、レーンの conductor の最後の Tool の結果が `TURN_END` を返した NDF の結果で、応答の引用がその要約を含むときだけ、その結果の `tool_use_id` を待ちのキーにして `_lane_signal` で判定する。判断の依頼があれば `rule:lane_ask`、引用の外が報告と確かめられれば `_lane_pass` で通し、どちらでもなければ軽いモデルの判定にかける（モデルが報告と読めば `_lane_pass`、呼べなければ `rule:lane_unsure`）。`_lane_pass` は、印が同じ待ちのキーのときに `halt` を返し、そうでなければ notes に待ちのキーを添えて通す（印は書かない）。変更要求の上限に当たっていれば、モデルを呼ばずに今の上限の扱い（通して待ちの知らせ）にする。上限で通した判断の依頼を利用者へ届ける経路は #5367 で扱う。詳しくは設計書の「どこを変えるか」の `stop_wait.py` の行のとおり。合図の無い応答の判定は変えない |
| `plugins/ndf/src/ndf/domains/hooks/reply_wait.py` | `asks_user` を新設する。返りは真偽である。判定の条件は設計書の「どこを変えるか」の `reply_wait.py` の行のとおりで、本文の全体（Markdown の引用・かぎ括弧の引用の中を除く）に次のどちらかがあれば真を返す。(1) `_heading_kind` が `ASKS`・`REQUESTS`・`UNSURE` のどれかの見出し（質問・承認・選択を求める見出しと、そのどれかを語の形で決められない見出し。`UNSURE` も含める）(2) 別の場所の待ちの報告でない、回答・承認を待つ文。今の `read_prose`・`_waits` は変えない |
| `plugins/ndf/src/ndf/domains/hooks/verdict.py` | 判定の種類に会話を止める `halt` を足す。強さは `deny` > `pushback` > `halt` > `advise` > `pass` |
| `plugins/ndf/src/ndf/domains/hooks/dispatch.py` | 変更要求の上限の処理を `pushback` だけに当て、`halt` には当てない。上限で `PASS` に替えるとき、判定に `halt` があれば `halt` にする。最終の判定がターンを終える判定（`pass`・`advise`）で、notes に待ちのキーがあるときだけ印を置く |
| `plugins/ndf/src/ndf/domains/hooks/counter.py` | 待ちのキーを値に持つ印 `lane_waited` の読み書き（`mark_lane_wait`・`lane_waited`）を新設する。`reset` は、利用者の入力でも中継の入力でも印を消す |
| `plugins/ndf/src/ndf/domains/hooks/transcript_tail.py`・`plugins/ndf/src/ndf/domains/hooks/context.py` | 会話の記録の末尾から最後の Tool の結果（`tool_use_id` と本文）を読む `last_tool_result` を新設する |
| `plugins/ndf/contracts/hooks/runtimes.json` | claude の Stop の出力の形に `halt`（`{"continue": false, "stopReason": "{reason}"}`）を足す |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | レーンの conductor の手順に、3 つの待ちの終え方を足す |
| `plugins/ndf/tests/progress/test_lane_launch.py` | `/goal` の終わりの条件が `TURN_END` を含み、部品が行の終わりの節と `TURN_END` の 2 つだけであることを縛るテストを足す |
| `plugins/ndf/tests/progress/test_plan_held_status.py` | フェーズの待ちの要約が `TURN_END` を含むことを縛るテストを足す |
| `plugins/ndf/tests/progress/gate/test_gate_release.py` | 計画へ出したときだけ要約に `TURN_END` があり、`gate_summary` には無いことを縛るテストを足す |
| `plugins/ndf/tests/domains/hooks/test_stop_wait.py` | 設計書のテスト設計の 1・2・6、6 の 5 つの補足、決定 3 の合図の対応付け (a)・(b)、3、3 の補足の入力どおりに縛るテストを足す |
| `plugins/ndf/tests/domains/hooks/test_counter.py` | `reset` が利用者の入力と中継の入力の両方で印 `lane_waited` を消すことを縛るテストを足す |
| `plugins/ndf/tests/domains/hooks/test_dispatch.py` | 設計書のテスト設計の決定 7 の打ち切り（読み落とし）、決定 3 の合図の対応付け (c)・(d)（利用者か中継の入力の後に同じ要約を引用した答えは 1 回目として通る）、決定 7 の束ね方と出力（同じ Stop でほかの guard が変更を要求すれば変更要求が勝って印を置かず、出し直しを 2 回目と数えない。上限に当たっても `halt` は `PASS` に替わらない。claude の Stop で `continue: false` の JSON になる）を縛るテストを足す |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

分け方と順番の理由: 種類は不具合なので、最初に、フェーズの待ちの結果が求める終え方を `/goal` の終わりの条件が認めていない食い違いを再現するテストを置く。次に、合図の定数を置いて、`/goal` の終わりの条件とフェーズの待ちの要約を同じ定数から読ませる。リリース承認ゲートの要約・stop-wait の hook・手順書は、どれも合図の定数を読むだけで互いに依存しないので、定数を置いたタスクの後ろに並べる。どのタスクも 1 つの待ちか 1 つの読み手に閉じるように分け、タスクの終わりごとに単独で確かめられるようにする。

### Task 1: `/goal` の終わりの条件がフェーズの待ちの終え方を認めていない不具合の再現テスト

- **対象ファイル:** `plugins/ndf/tests/progress/test_lane_launch.py`
- **変更内容:** フェーズの待ちの要約（`phase_report`）の末尾の終え方の文が、`/goal` の終わりの条件（`GOAL_END`）にも含まれることを縛るテストを足す
- **満たす受け入れ条件:** 5350:1
- **進め方:** 失敗するテストを書き、直す前のコードで落ちることを確かめてコミットする

### Task 2: 合図の定数を置き、`/goal` の終わりの条件とフェーズの待ちの要約を同じ合図にする

- **対象ファイル:** `plugins/ndf/src/ndf/contracts/lane_wait.py`・`plugins/ndf/src/ndf/progress/lane/launch.py`・`plugins/ndf/src/ndf/progress/run_view.py`・`plugins/ndf/tests/progress/test_lane_launch.py`・`plugins/ndf/tests/progress/test_plan_held_status.py`・`plugins/ndf/tests/progress/test_plan_run_deliver.py`
- **変更内容:** `TURN_END` を新設し（設計書の決定 2）、`GOAL_END` を行の終わりの節と合図の節の 2 つから組む（決定 1）。`phase_report` の要約の末尾を定数に替える
- **満たす受け入れ条件:** 5350:1・5350:7・5350:9
- **進め方:** 失敗するテスト（フェーズの待ちの要約が `TURN_END` を含む、終わりの条件の部品が行の終わりの節と `TURN_END` の 2 つだけ、回答の後とフェーズの待ちが解けた後の起動し直しの入力が `/goal` コマンドの行と新しい終わりの条件を持つ。`first_input` の回答の後の入力と、`deliver` がまとめたリリースの結果を返して起動し直す入力の両方で確かめる）→ 通す最小の実装（Task 1 のテストも通る）→ 整理

### Task 3: リリース承認ゲートの結果の要約に合図を足す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/gate/entry.py`・`plugins/ndf/tests/progress/gate/test_gate_release.py`
- **変更内容:** `present` で、リリースのリクエストを計画へ出したときだけ要約の末尾に `TURN_END` を足す（決定 4）。質問の文（`gate_summary`）・`question`・`routes` は変えない
- **満たす受け入れ条件:** 5350:2
- **進め方:** 失敗するテスト（計画へ出したときは要約に合図があり `gate_summary` に無い。ファイルへ出したとき・出し先が無いときは要約に無い）→ 通す最小の実装 → 整理

### Task 4: stop-wait の hook がレーンの待ちの報告を通す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/hooks/guards/stop_wait.py`・`plugins/ndf/src/ndf/domains/hooks/reply_wait.py`・`plugins/ndf/src/ndf/domains/hooks/verdict.py`・`plugins/ndf/src/ndf/domains/hooks/dispatch.py`・`plugins/ndf/src/ndf/domains/hooks/counter.py`・`plugins/ndf/src/ndf/domains/hooks/transcript_tail.py`・`plugins/ndf/src/ndf/domains/hooks/context.py`・`plugins/ndf/contracts/hooks/runtimes.json`・`plugins/ndf/tests/domains/hooks/test_stop_wait.py`・`plugins/ndf/tests/domains/hooks/test_counter.py`・`plugins/ndf/tests/domains/hooks/test_dispatch.py`
- **変更内容:** `check` に、レーンの待ちの報告を通す確かめを足す（設計書の決定 3・7）。判定の順と条件は設計書の「どこを変えるか」の `stop_wait.py`・`reply_wait.py`・`verdict.py`・`dispatch.py`・`counter.py`・`transcript_tail.py`・`context.py`・`runtimes.json` の行のとおりで、要点は次の 5 つである。(0) 合図の分岐に入るのは、会話の記録の末尾の最後の Tool の結果が合図を返した NDF の結果で、応答の引用がその要約を含むときだけである。待ちのキーはその結果の `tool_use_id` とする（決定 3 の「合図の対応付け」）。(1) 合図の確かめは `check` の最初に置き、`skip:empty` と `skip:asked` より前に判定する（要約だけを引用した応答も、同じターンに質問の Tool を使った応答も、ここで判定する）。(2) 判断の依頼は合図より優先して `rule:lane_ask` で変更を要求する。判断の依頼が無く報告とも確かめられない本文は軽いモデルの判定にかけ、呼べなければ `rule:lane_unsure` で変更を要求する。(3) 規則で通すときもモデルが報告と読んで通すときも `_lane_pass` を通す。`_lane_pass` は、印が同じ待ちのキーなら `halt` を返し、そうでなければ notes に待ちのキーを添えて通す。印は、束ね役（`dispatch.run`）が全 guard の判定を束ねた最終の判定がターンを終える判定のときだけ置く。印は、利用者の入力でも中継の入力でも、入力を受けたとき（`Counter.reset`）に消す。`halt` は変更要求より弱く、同じ Stop でほかの検査（区間報告の不足を差し戻す `unattended` など）が変更を要求したら、変更要求が勝つ。`halt` は変更要求の上限に数えず、上限で `PASS` に替えるときも `halt` を残し、claude の Stop で `{"continue": false, "stopReason": …}` になる。(4) 数え手が使えて変更要求の上限に当たっていれば、バックグラウンドの作業の有無によらずモデルを呼ばず、今の上限の扱い（`skip:limit` で通して待ちの知らせ）にする。上限で通した判断の依頼を利用者へ届ける経路はこの設計に含めず、別の Issue（ https://github.com/devbasex/ai-plugins/issues/5367 ）で扱う。バックグラウンドの作業の完了待ちには例外を足さず、今の `skip:background` のままにする
- **満たす受け入れ条件:** 5350:3・5350:6・5350:10
- **進め方:** 失敗するテスト（設計書のテスト設計の 1・2・6、6 の 5 つの補足、7 の打ち切り、決定 3 の合図の対応付け (a)〜(d)（コマンドの結果を伴わない合図の引用・合図の後に別のコマンドを打った会話・別の待ちを挟んだ同じ会話・利用者か中継の入力の後に前の要約を引用した答え）。(d) のうち、`reset` が利用者の入力（`source="human"`）と中継の入力（`source="relay"`）の両方で印 `lane_waited` を消すことは `test_counter.py` で確かめる、7 の束ね方と出力（複数の guard を束ね役に並べ、別の guard の変更要求と出し直しを入れる）、3、3 の補足の入力どおり。6 の補足（合図と判断の依頼）は (a)〜(f) の 6 つの入力をすべて置き、どれもバックグラウンドの作業がある場合と無い場合の両方で、モデルを呼べない状態で `rule:lane_ask` の変更要求になることを確かめる。(c) は最後の 3 行より前の質問で、判断の依頼を今のルールの判定に戻す実装を落とす。(d) は見出しと本人への待ちの文が同じ応答にある場合の回帰の確かめ。(e) は承認ゲートの要約を引用せずに写した入力。(f) は引用の外に判断を求める見出しと待ちでない報告だけがある入力で、見出しの検査を外した実装を落とす）。6 の補足（報告と確かめられない本文・質問の Tool と判断の依頼・上限に当たったとき）、7 の打ち切り（読み落とし）、7 の束ね方と出力の入力も設計書のとおり置く → 通す最小の実装 → 整理。条件 10（種別の無い質問を質問の検査が断る）は今の振る舞いで、既存の `plugins/ndf/tests/domains/hooks/test_ask_forward_lane.py` を変えずに通すことで確かめる。条件 4（待つための質問が 1 件も出ない）はこの確かめでは満たさない。既存のテストは、種別の付いた質問がレーンで許されることも確かめており、待つための種別付きの質問は質問の検査を通るためである。条件 4 は Task 5 で扱う

### Task 5: レーンの conductor の手順に 3 つの待ちの終え方を書く

- **対象ファイル:** `plugins/ndf/skills/development-workflow/references/parallel.md`
- **変更内容:** 設計書の「構成要素」の表のレーンの conductor の手順の行のとおり、次の 3 つを書く（決定 1・3・5）
  - フェーズの待ちとリリース承認待ちでは、作業を始めずに、NDF の結果の要約（合図を含む）を Markdown の引用（`>`）でそのまま載せてターンを終える
  - バックグラウンドの作業の完了待ちでは、結果に依存しない作業を進めてから、「<担当>の結果（完了の通知）を待つ」の形で報告してターンを終える（「判断を待ちます」とは書かない）
  - 引用の外に、自分のレーンの待ちの文（「〜の回答を待つ」など）も、別件の判断の依頼も書かない。別件の承認待ちと文の形で区別できず、hook が変更を要求するためである。判断が必要なら種別の付いた質問で問う
  - 引用の外に書く文は「〜ました」「〜でした」で言い切る報告だけにする。ほかの形の文は hook が報告と確かめられず、軽いモデルの判定にかかる
  - 待ちの中で `/goal` の判定に続けさせられたら、コマンドを打たずに同じ引用で 1 回だけターンを終える。同じ待ちの 2 回目は hook が会話を止める（設計書の決定 7）
- **満たす受け入れ条件:** 5350:4・5350:5
- **条件 4 の確かめ:** 手順書に、3 つの待ちでは待つための質問を出さないと明記する。リリース後に、3 つの待ちのそれぞれで、待ちの間にそのレーンから計画のリクエストが作られないことを確かめる（完了の定義のリリース後の確認）
- **進め方:** 手順書の変更なのでテスト駆動にしない（`.md` の文言を照合するテストは書かない）。書いた後、Task 2〜4 の結果の文と手順書の引用する合図が同じであることを読んで確かめる

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

分け方の理由: 見込みの差分は 1,000 行を下回るので、課題 1 つを 1 つの単位にする。この単位は #4261 の単位の後に流す。待ちが解けた後の起動し直しは回答の後の起動の経路を通り、#4261 の直しが無いと起動し直した conductor に `/goal` コマンドが付いていないためである（設計書の「影響と危険」）。あわせて、2 つの単位は同じ `test_lane_launch.py` を触る。

単位の外: #5350:8（リリース後、リリース後テスト）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 待ちの間にターンを終える | Task 1・2・3・4・5 | 5350:1・5350:2・5350:3・5350:4・5350:5・5350:6・5350:7・5350:9・5350:10 | 345 | 2 | 回答の後の起動の /goal コマンド（#4261。待ちが解けた後の起動し直しは回答の後の起動の経路を通り、#4261 の直しが無いと起動し直した conductor に `/goal` コマンドが付いていない。同じ test_lane_launch.py も触る） | 4 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 2 | 待ちの間にターンを終える | 待ちの間にターンを終える: 行に無い ID の断り（#4558）、行の引数の受け方（#5055） | 回答の後の起動の /goal コマンド（#4261） → 待ちの間にターンを終える: 待ちが解けた後の起動し直しは回答の後の起動の経路を通り、#4261 の直しが無いと起動し直した conductor に `/goal` コマンドが付いていない。同じ test_lane_launch.py も触る |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るコードは `launch.py`（448 行）・`run_view.py`（642 行）・`entry.py`（891 行）・`stop_wait.py`（148 行）で、どれも変える箇所は 1 つ。5 タスクのうち同じコードのファイルを触るタスクは無く、`test_lane_launch.py` を触るのが Task 1・2 の 2 つ（40%）。覆うテストは `test_lane_launch.py`（43 件）・`test_plan_held_status.py`（2 件）・`test_gate_release.py`（32 件）・`test_stop_wait.py`（31 件）にある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `launch.py` の `/goal` コマンドの行と終わりの条件を組む部品（`GOAL_END`・`start_prompt`・`goal_prompt`・`with_goal`） | #4261 の単位が同じファイルに `with_goal` を足す。終わりの条件を組む部品と起動の入力を組む関数が 1 か所にそろっているかを、単位をまたいで見る候補にする |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `/goal` の判定役は小さいモデルで、合図の引用を読み落とすと今と同じく続けさせる（設計書の「影響と危険」「未確認のまま残ること」）。続けさせられたターンは、同じ待ちの 2 回目の合図つきの終わりで（ほかの検査が差し戻した出し直しは数えない） hook が会話を止め、1 回までにする（設計書の決定 7。hook の停止が `/goal` の判定の続きより優先することは、2026-12-07 のリリース前の試用で Claude Code 2.1.337 について確かめた） | リリース後の確認（要求仕様書の「リリース後の確認の計画」）で、待ちに入ったレーンの `/goal` の条件が満たされてクリアされることと、待ちでない間は続けさせられることを見る。読み落としがあった待ちでは、2 回目の終わりで会話が止まることを見る |
| 待ちの印は、`/goal` による続行では入力の hook（UserPromptSubmit）が動かず消えないことを前提にするが、まだ確かめていない（設計書の「未確認のまま残ること」。2026-12-07 の試用で確かめたのは停止の出力の優先だけ） | Task 4 の後、リリースの前に、設計書の決定 7 の「配布前の試用」で、続行の間の `UserPromptSubmit` のイベントが hook の入口に届いたか（guard `turn` が動いたかではない）と印の状態を、試用の会話だけが書く専用の状態の保存先（`NDF_STATE_HOME`）の計測の記録と状態のファイルで観測する。最初の入力のイベントが記録されることを先に確かめる。続行の間に `UserPromptSubmit` が届いたときはリリースを止め、決定 7 を直す |

## 完了の定義

- [ ] 受け入れ条件 5350:1〜7・9・10 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] 5350:8 と、実地の確かめが要る 5350:1〜5・9 はリリース後テストで確かめ、結果を記録する
- [ ] 設計書の決定 7 の「配布前の試用」を行い、`/goal` による続行の間に `UserPromptSubmit` のイベントが hook の入口に届かず、印が残ることを観測して、結果を設計書に記録している
- [ ] `standard` の検証の段階（`quality-gates`）を通している
