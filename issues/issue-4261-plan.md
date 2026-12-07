# 並列開発計画: 回答の後に起動し直したレーンの conductor にも、行を始めたときと同じ `/goal` コマンドを付ける実装計画（#4261）

受け入れ条件のハッシュ値: #4261=ba1524144963

## 関連リンク

- 要求仕様: [issue-4261-requirements.md](./issue-4261-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/4261 ）。受け入れ条件は `4261:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-4261-design.md](./issue-4261-design.md)。詳細設計は設計書の「どこを変えるか」に畳んである（新設する関数 1・シグネチャを変える関数 0）。回答の後に新しい会話を起動する経路は、起動の理由ごとの入力（`first_input`。経路 1）と、回答の返送からの起動し直し（`deliver` → `_relaunch`。まとめたリリースの結果もここを通る。経路 2）の 2 つで、両方を直す
- モード: `standard`（レーンの起動の入力を変え、スプリントの課題が 4 件あるため）

## 修正対象

設計書の「どこを変えるか」の表から引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/progress/lane/launch.py` | `with_goal(lane, row, body)` を新設する。先頭に `_goal_line(_workflow_args(lane, row))` と `GOAL_END` を置き、続けて `body` をつなぐ。`start_prompt` をこれで組み直す（返す文字列は変えない） |
| `plugins/ndf/src/ndf/progress/plan/run.py` | `first_input` の回答の後の分岐（`act.resume is not None`）を `launch.with_goal(…, launch.prompt(…resume_commands…))` に替える。`deliver` が `_relaunch` へ渡す 1 行を `launch.with_goal(lane_name, work, relaunch_line)` に替える。`ndf relay answer` へ渡す 1 行は変えない |
| `plugins/ndf/tests/progress/test_lane_launch.py` | スプリントの行と開発ループの行の `/goal` コマンドの行、`/goal` コマンドの行の後に本文がそのまま続くこと、`start_prompt` の文字列が変わらないことを縛るテストを足す |
| `plugins/ndf/tests/progress/test_plan_run_relaunch.py` | `first_input` が回答の後の起動で `/goal` コマンドの行を先頭に持ち、中止の後の起動では持たないことを縛るテストを足す |
| `plugins/ndf/tests/progress/test_plan_run_deliver.py` | 経路 2 の退行テスト。質問が開いていないレーンへの回答と、まとめたリリースの結果の起動し直しの入力が `/goal` コマンドの行を先頭に持ち、画面へ渡す 1 行は持たないことを縛る |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

分け方と順番の理由: 種類は不具合なので、最初に `first_input` と `deliver` の入口で症状を再現するテストを置き、直す前に落ちることを確かめる。次に、`/goal` コマンドの行を付ける関数を起動のモジュールに足して 2 つの経路を切り替える。直しは 2 ファイルで関数の新設と 2 か所の呼び出しなので、関数の新設と呼び出しの切り替えを 1 つのタスクにまとめる。分けると、切り替える前のタスクの終わりに再現テストが落ちたまま残る。

### Task 1: 回答の後の起動の入力に `/goal` コマンドの行が無い不具合の再現テスト

- **対象ファイル:** `plugins/ndf/tests/progress/test_plan_run_relaunch.py`・`plugins/ndf/tests/progress/test_plan_run_deliver.py`
- **変更内容:** 回答の後の起動（`act.resume` を持つ）で `first_input` が返す入力の先頭が、行を始める入力と同じ `/goal` コマンドの行（スプリントの行なら `#<Issue の番号>`。複数の Issue なら記録の順に空白で区切る）であることを縛るテストを足す。中止の後の起動の入力が `/goal` コマンドの行を持たないことも縛る。経路 2 では、既存の `test_4304_a_lane_without_the_question_open_is_relaunched_with_the_answer` に、`_relaunch` へ渡す入力の先頭が `/goal` コマンドの行であることの確かめを足す。既存の `test_4304_a_wrapper_with_the_question_open_gets_the_answer_on_the_screen_and_is_not_relaunched` に、画面へ渡す 1 行が `/goal` コマンドの行を持たないことの確かめを足す。まとめたリリースの結果を返して起動し直す入力が `/goal` コマンドの行を先頭に持つテストを 1 件足す
- **満たす受け入れ条件:** 4261:1・4261:3・4261:4
- **進め方:** 失敗するテストを書き、直す前のコードで回答の後の起動と返送からの起動し直しのテストが落ち、中止の後の起動と画面へ渡す 1 行のテストが通ることを確かめてコミットする

### Task 2: `/goal` コマンドの行を付ける関数を足し、回答の後の 2 つの経路を切り替える

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/launch.py`・`plugins/ndf/src/ndf/progress/plan/run.py`・`plugins/ndf/tests/progress/test_lane_launch.py`
- **変更内容:** `with_goal` を新設し（設計書の決定 1）、`start_prompt`・`first_input` の回答の後の分岐・`deliver` の起動し直しをその呼び出しに替える。認証の失敗の後の入力（`goal_prompt`）は変えない（決定 2）
- **満たす受け入れ条件:** 4261:1・4261:2・4261:3
- **進め方:** 失敗するテスト（スプリントの行と開発ループの行の `/goal` コマンドの行、`/goal` コマンドの行の後に本文がそのまま続くこと）→ 通す最小の実装（Task 1 のテストも通る）→ 整理

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

分け方の理由: 見込みの差分は 1,000 行を大きく下回るので、課題 1 つを 1 つの単位にする。同じ `launch.py` に終わりの条件（`GOAL_END`）を変える #5350 の単位が、この単位の後に続く（#5350 の実装計画の依存）。

単位の外: #4261:5（リリース後、リリース後テスト）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 回答の後の起動の /goal コマンド | Task 1・2 | 4261:1・4261:2・4261:3・4261:4 | 190 | 1 | 無し | 1 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 回答の後の起動の /goal コマンド | 回答の後の起動の /goal コマンド: 行に無い ID の断り（#4558）、行の引数の受け方（#5055） | 無し |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るコードは `launch.py`（448 行）と `run.py`（996 行）で、変える箇所は `launch.py` が関数の新設と `start_prompt` の組み直し、`run.py` が 2 か所の呼び出し（`first_input` と `deliver`）。2 タスクのうち、コードのファイルを触るのは Task 2 の 1 つ（50%）。覆うテストは `test_lane_launch.py`（43 件）・`test_plan_run_relaunch.py`（26 件）・`test_plan_run_deliver.py` にある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `launch.py` の起動の入力を組む関数（`start_prompt`・`goal_prompt`・`with_goal`） | #5350 の単位も同じファイルの `GOAL_END` を変える。`goal_prompt` も `with_goal` を通せるかを、単位をまたいで見る候補にする |

## 完了の定義

- [ ] 受け入れ条件 4261:1〜4 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] 4261:5 はリリース後テストで確かめ、結果を記録する
- [ ] `standard` の検証の段階（`quality-gates`）を通している
