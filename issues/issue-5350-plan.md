# 並列開発計画のレーン: 自分では進められない待ちの間、conductor がターンを終えて静かに待てるようにする実装計画（#5350）

受け入れ条件のハッシュ値: #5350=cea25f5f9540

## 関連リンク

- 要求仕様: [issue-5350-requirements.md](./issue-5350-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/5350 ）。受け入れ条件は `5350:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-5350-design.md](./issue-5350-design.md)。詳細設計は設計書の「どこを変えるか」に畳んである（新設する関数 0・シグネチャを変える関数 0。新設は定数 1 つ）
- モード: `standard`（レーンの目標の終わりの条件・hook・手順書を変え、スプリントの課題が 4 件あるため）

## 修正対象

設計書の「どこを変えるか」の表から引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/contracts/lane_wait.py`（新設） | ターンを終える合図の定数 `TURN_END` だけを置く。ほかのモジュールを読み込まない |
| `plugins/ndf/src/ndf/progress/lane/launch.py` | `GOAL_END` を、行の終わりの節と `TURN_END` を埋め込んだ節の 2 つから組む。モジュールの説明も同じ 2 つの終わり方に直す |
| `plugins/ndf/src/ndf/progress/run_view.py` | `phase_report` のフェーズの待ちの要約の末尾の文字列リテラルを `TURN_END` に替える |
| `plugins/ndf/src/ndf/progress/gate/entry.py` | `present` で、リリースのリクエストを計画へ出したとき（`kind` が `plan`）だけ、結果の `summary` の末尾に `TURN_END` を足す |
| `plugins/ndf/src/ndf/domains/hooks/guards/stop_wait.py` | `check` で、`skip:asked` の後・ルールの判定の前に、レーンの conductor の応答が `TURN_END` を含めば `skip:lane_wait` で通す。バックグラウンドの作業があり、本文の待ちの文がどれも担当の完了待ちの報告なら `skip:background` で通す |
| `plugins/ndf/src/ndf/domains/hooks/reply_wait.py` | 当たった待ちの文がどれも担当の完了待ちの報告（疑問の形でなく「待ちます」「待っています」で終わる）かを返す `only_background_waits` を新設する |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | レーンの conductor の手順に、3 つの待ちの終え方を足す |
| `plugins/ndf/tests/progress/test_lane_launch.py` | 目標の終わりの条件が `TURN_END` を含み、部品が行の終わりの節と `TURN_END` の 2 つだけであることを縛るテストを足す |
| `plugins/ndf/tests/progress/test_plan_held_status.py` | フェーズの待ちの要約が `TURN_END` を含むことを縛るテストを足す |
| `plugins/ndf/tests/progress/gate/test_gate_release.py` | 計画へ出したときだけ要約に `TURN_END` があり、`gate_summary` には無いことを縛るテストを足す |
| `plugins/ndf/tests/domains/hooks/test_stop_wait.py` | レーンの環境で `TURN_END` を含む応答が `skip:lane_wait` で通り、レーンの外では今の判定のままであることを縛るテストを足す。レーンの環境でバックグラウンドの作業があれば、`prose_wait` に当たる本文（「レビュー担当の判断を待ちます。」）でも `skip:background` で通り、レーンの外では変更を要求されることも縛る。同じレーンの環境でバックグラウンドの作業があっても、利用者へ判断を求める本文（「どちらの案で進めますか？」「ご判断ください。」、担当待ちと問いを並べた文、`heading_wait`）は変更を要求されることも縛る |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

分け方と順番の理由: 種類は不具合なので、最初に、フェーズの待ちの結果が求める終え方を目標の終わりの条件が認めていない食い違いを再現するテストを置く。次に、合図の定数を置いて、目標の終わりの条件とフェーズの待ちの要約を同じ定数から読ませる。リリース承認ゲートの要約・stop-wait の hook・手順書は、どれも合図の定数を読むだけで互いに依存しないので、定数を置いたタスクの後ろに並べる。どのタスクも 1 つの待ちか 1 つの読み手に閉じるように分け、タスクの終わりごとに単独で確かめられるようにする。

### Task 1: 目標の終わりの条件がフェーズの待ちの終え方を認めていない不具合の再現テスト

- **対象ファイル:** `plugins/ndf/tests/progress/test_lane_launch.py`
- **変更内容:** フェーズの待ちの要約（`phase_report`）の末尾の終え方の文が、目標の終わりの条件（`GOAL_END`）にも含まれることを縛るテストを足す
- **満たす受け入れ条件:** 5350:1
- **進め方:** 失敗するテストを書き、直す前のコードで落ちることを確かめてコミットする

### Task 2: 合図の定数を置き、目標の終わりの条件とフェーズの待ちの要約を同じ合図にする

- **対象ファイル:** `plugins/ndf/src/ndf/contracts/lane_wait.py`・`plugins/ndf/src/ndf/progress/lane/launch.py`・`plugins/ndf/src/ndf/progress/run_view.py`・`plugins/ndf/tests/progress/test_lane_launch.py`・`plugins/ndf/tests/progress/test_plan_held_status.py`・`plugins/ndf/tests/progress/test_plan_run_deliver.py`
- **変更内容:** `TURN_END` を新設し（設計書の決定 2）、`GOAL_END` を行の終わりの節と合図の節の 2 つから組む（決定 1）。`phase_report` の要約の末尾を定数に替える
- **満たす受け入れ条件:** 5350:1・5350:7・5350:9
- **進め方:** 失敗するテスト（フェーズの待ちの要約が `TURN_END` を含む、終わりの条件の部品が行の終わりの節と `TURN_END` の 2 つだけ、回答の後とフェーズの待ちが解けた後の起動し直しの入力が目標の行と新しい終わりの条件を持つ。`first_input` の回答の後の入力と、`deliver` がまとめたリリースの結果を返して起動し直す入力の両方で確かめる）→ 通す最小の実装（Task 1 のテストも通る）→ 整理

### Task 3: リリース承認ゲートの結果の要約に合図を足す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/gate/entry.py`・`plugins/ndf/tests/progress/gate/test_gate_release.py`
- **変更内容:** `present` で、リリースのリクエストを計画へ出したときだけ要約の末尾に `TURN_END` を足す（決定 4）。質問の文（`gate_summary`）・`question`・`routes` は変えない
- **満たす受け入れ条件:** 5350:2
- **進め方:** 失敗するテスト（計画へ出したときは要約に合図があり `gate_summary` に無い。ファイルへ出したとき・出し先が無いときは要約に無い）→ 通す最小の実装 → 整理

### Task 4: stop-wait の hook がレーンの待ちの報告を通す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/hooks/guards/stop_wait.py`・`plugins/ndf/src/ndf/domains/hooks/reply_wait.py`・`plugins/ndf/tests/domains/hooks/test_stop_wait.py`
- **変更内容:** `check` に、レーンの待ちの報告を通す確かめを足す（決定 3）。レーンの conductor の環境（`actors.relay_plan(os.environ)` が真）で、ルールの判定の前に、応答が `TURN_END` を含めば `skip:lane_wait` で通す。バックグラウンドの作業があり、本文が `prose_wait` で、当たった待ちの文がどれも担当の完了待ちの報告（`reply_wait.only_background_waits`）なら `skip:background` で通す。利用者へ判断を求める文が 1 つでもあれば通さない
- **満たす受け入れ条件:** 5350:3・5350:6・5350:10
- **進め方:** 失敗するテスト（レーンの環境で合図を含む応答が `skip:lane_wait` で通る、レーンの外では合図を含んでも今の判定のまま。レーンの環境でバックグラウンドの作業があり、手順書が促す終え方で担当の完了待ちを報告した応答が `skip:background` で通る。入力は、今のルールで `prose_wait` に当たる「レビュー担当の判断を待ちます。」と、`report` に当たる「読み手役 5 件の結果を待つ。届いたら読んで次の工程へ進む。」の 2 つ。レーンの外では前者が今と同じく変更を要求される。同じレーンの環境でバックグラウンドの作業があっても、「どちらの案で進めますか？」「ご判断ください。」「レビュー担当の判断を待ちます。どちらの案で進めますか？」と、見出しで承認・選択を求める本文（`heading_wait`）は変更を要求される）→ 通す最小の実装 → 整理。条件 10（種別の無い質問を質問の検査が断る）は今の振る舞いで、既存の `plugins/ndf/tests/domains/hooks/test_ask_forward_lane.py` を変えずに通すことで確かめる。条件 4（待つための質問が 1 件も出ない）はこの確かめでは満たさない。既存のテストは、種別の付いた質問がレーンで許されることも確かめており、待つための種別付きの質問は質問の検査を通るためである。条件 4 は Task 5 で扱う

### Task 5: レーンの conductor の手順に 3 つの待ちの終え方を書く

- **対象ファイル:** `plugins/ndf/skills/development-workflow/references/parallel.md`
- **変更内容:** 設計書の「構成要素」の表のレーンの conductor の手順の行のとおり、次の 2 つを書く（決定 1・5）
  - フェーズの待ちとリリース承認待ちでは、作業を始めずに合図を引用してターンを終える
  - バックグラウンドの作業の完了待ちでは、結果に依存しない作業を進めてからターンを終える
- **満たす受け入れ条件:** 5350:4・5350:5
- **条件 4 の確かめ:** 手順書に、3 つの待ちでは待つための質問を出さないと明記する。リリース後に、3 つの待ちのそれぞれで、待ちの間にそのレーンから計画のリクエストが作られないことを確かめる（完了の定義のリリース後の確認）
- **進め方:** 手順書の変更なのでテスト駆動にしない（`.md` の文言を照合するテストは書かない）。書いた後、Task 2〜4 の結果の文と手順書の引用する合図が同じであることを読んで確かめる

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

分け方の理由: 見込みの差分は 1,000 行を下回るので、課題 1 つを 1 つの単位にする。この単位は #4261 の単位の後に流す。待ちが解けた後の起動し直しは回答の後の起動の経路を通り、#4261 の直しが無いと起動し直した conductor が目標を持たないためである（設計書の「影響と危険」）。あわせて、2 つの単位は同じ `test_lane_launch.py` を触る。

単位の外: #5350:8（リリース後、リリース後テスト）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 待ちの間にターンを終える | Task 1・2・3・4・5 | 5350:1・5350:2・5350:3・5350:4・5350:5・5350:6・5350:7・5350:9・5350:10 | 300 | 2 | 回答の後の起動の目標（#4261。待ちが解けた後の起動し直しは回答の後の起動の経路を通り、#4261 の直しが無いと起動し直した conductor が目標を持たない。同じ test_lane_launch.py も触る） | 4 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 2 | 待ちの間にターンを終える | 待ちの間にターンを終える: 行に無い ID の断り（#4558）、行の引数の受け方（#5055） | 回答の後の起動の目標（#4261） → 待ちの間にターンを終える: 待ちが解けた後の起動し直しは回答の後の起動の経路を通り、#4261 の直しが無いと起動し直した conductor が目標を持たない。同じ test_lane_launch.py も触る |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るコードは `launch.py`（448 行）・`run_view.py`（642 行）・`entry.py`（891 行）・`stop_wait.py`（148 行）で、どれも変える箇所は 1 つ。5 タスクのうち同じコードのファイルを触るタスクは無く、`test_lane_launch.py` を触るのが Task 1・2 の 2 つ（40%）。覆うテストは `test_lane_launch.py`（43 件）・`test_plan_held_status.py`（2 件）・`test_gate_release.py`（32 件）・`test_stop_wait.py`（31 件）にある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `launch.py` の目標の行と終わりの条件を組む部品（`GOAL_END`・`start_prompt`・`goal_prompt`・`with_goal`） | #4261 の単位が同じファイルに `with_goal` を足す。終わりの条件を組む部品と起動の入力を組む関数が 1 か所にそろっているかを、単位をまたいで見る候補にする |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 目標の判定役は小さいモデルで、合図の引用を読み落とすと今と同じく続けさせる（設計書の「影響と危険」「未確認のまま残ること」） | リリース後の確認（要求仕様書の「リリース後の確認の計画」）で、待ちに入ったレーンの目標が満たされてクリアされることと、待ちでない間は続けさせられることを見る |

## 完了の定義

- [ ] 受け入れ条件 5350:1〜7・9・10 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] 5350:8 と、実地の確かめが要る 5350:1〜5・9 はリリース後テストで確かめ、結果を記録する
- [ ] `standard` の検証の段階（`quality-gates`）を通している
