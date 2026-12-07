# ndf lanes row end・row resumed: レーンの行に無い ID を渡したら、何も書かずに断る実装計画（#4558）

受け入れ条件のハッシュ値: #4558=0a300d0f192b

## 関連リンク

- 要求仕様: [issue-4558-requirements.md](./issue-4558-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/4558 ）。受け入れ条件は `4558:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-4558-design.md](./issue-4558-design.md)。詳細設計は設計書の「どこを変えるか」に畳んである（新設する関数 2・シグネチャを変える関数 0）
- モード: `standard`（コマンドの返り（公開インタフェース）が変わり、スプリントの課題が 4 件あるため）

## 修正対象

設計書の「どこを変えるか」の表から引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/progress/lane/__init__.py` | `end_row` の「引いた行を終える」部分を `end_found_row` に切り出す。`end_row` の返りと振る舞いは変えない |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | `_no_lane_row` を新設し、断りの例外 `model.Refused` を作る |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | `_row_end` は `sprint_row` で行を 1 度だけ引き、無ければ断り、あれば `end_found_row` に渡す。`_row_resumed` は `record_resumed` の返りが `None` なら断る。行があるときの返りは変えない |
| `plugins/ndf/tests/progress/test_plan.py` | 既存の `test_cli_row_by_sprint_does_not_read_the_plan`（不明な ID に `ok` を期待する）を、見つからない ID・行の名前・レーンの子でないスプリントの ID で `row end` と `row resumed` が `refused` を返し、事象の数が変わらないことを縛るテストに置き換える。既存の `test_cli_row_start_resumed_end_by_sprint` の後ろに、終わった行への `row end` の打ち直しと、最後の行 `r2` を始めて終えたときの `ok` と `next_row: null` の確かめを足す |
| `plugins/ndf/tests/progress/gate/test_gate_answer.py` | `gate.lane_env` を付けた工程が、レーンの外のスプリントを完了まで進めても例外にならず、レーンの事象を書かないことを縛るテストを足す |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

分け方と順番の理由: 種類は不具合だが、直すと今の `ok` の返りが変わる。そのため、最初に変えてはいけない振る舞いのうち、既存のテストが確かめていないものだけを縛る退行テストを置く。直す前のコードで、そのテストが通ることを確かめる。次に、見つからない ID を断るテストと受け口の直しを足す。`row end` と `row resumed` は断りの例外を同じ関数で作るので 1 つのタスクにまとめる。

### Task 1: 既存のテストが確かめていない、変えてはいけない振る舞いを縛る退行テスト

- **対象ファイル:** `plugins/ndf/tests/progress/test_plan.py`・`plugins/ndf/tests/progress/gate/test_gate_answer.py`
- **既存のテストを使う所:** 後続の行がある行を正しい ID で終えたときに `row end` が `ok` と次の行を返すこと（条件 5 の一部）は、`test_plan.py::test_cli_row_start_resumed_end_by_sprint` が CLI の成功と次の行まで確かめている。行の終わりと内部での打ち直し（条件 5・6 の内部の側）は、`test_lane.py::test_sprint_end_completes_the_row_and_returns_the_next_row_of_the_same_lane` が確かめている。この 2 つと同じことを確かめるテストは足さない。どちらも後続の行 `r2` がある `r1` を終えるだけで、最後の行を終えたときの `next_row: null` は確かめていない
- **変更内容:** 次の 3 つを縛る
  - 最後の行を正しい ID で `row end` すると、`ok` と `next_row: null` を返す（条件 5）。`test_cli_row_start_resumed_end_by_sprint` を、`r1` を終えた後に最後の行 `r2` を新しいスプリントで始め、`row end` で終えるところまで進める。直した後に、`_row_end` が「次に始める行が無い」を「行が無い」と取り違えて断ると、このテストが落ちる
  - 既に終わった行の ID で `row end` を CLI から打ち直すと、何も書かずに `ok` を返す（条件 6）。`test_cli_row_start_resumed_end_by_sprint` の最後の `row end` の後ろに、打ち直しと事象の数の確かめを足す
  - 承認の回答の処理（`gate.lane_env` を付けた工程）が、レーンの外のスプリントを完了まで進めても、例外にならず、レーンの事象を書かない（条件 7）。`test_gate_answer.py` に `test_the_sprint_completion_outside_a_lane_ends_no_lane_row` を足す（要求仕様書の検証手段がこの名前で選ぶ）
- **満たす受け入れ条件:** 4558:5・4558:6・4558:7
- **進め方:** テストを書き、直す前のコードで通ることを確かめてコミットする。`end_row` の中で断る形に一時的に壊すと条件 7 のテストが落ちることも確かめる

### Task 2: レーンの行に無い ID を受け口で断る

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/__init__.py`・`plugins/ndf/src/ndf/progress/plan/cli.py`・`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** `end_row` から `end_found_row` を切り出し、`_no_lane_row` を新設する。`_row_end` は `sprint_row` で行を 1 度だけ引いて、無ければ断り、あれば `end_found_row` に渡す。`_row_resumed` は `record_resumed` の返りが `None` なら断る（設計書の決定 1・2）。断りの文は渡した ID と「スプリントのステートマシンの ID（`sprint:<…>`）を渡す」案内を含める
- **既存のテストの置き換え:** `test_plan.py::test_cli_row_by_sprint_does_not_read_the_plan` は、不明な ID `nothing` の `row end` と `row resumed` に `ok` を期待する、今の振る舞いを固定したテストである。新しい契約と同じ入力で食い違うので、このテストを消し、同じ入力 `nothing` に `stopped` を期待するテストに置き換える。置き換えたテストに、行の名前（例 `r1`）とレーンの子でないスプリントの ID の入力例を加える。テストの名前は、新しい契約（行の無い ID を断る）を表す `test_cli_row_end_and_resumed_refuse_an_id_without_a_lane_row` にする（要求仕様書の検証手段がこの名前で選ぶ）
- **満たす受け入れ条件:** 4558:1・4558:2・4558:3・4558:4
- **進め方:** 失敗するテスト（置き換えたテストで、どのレーンの行にも無い ID・行の名前・レーンの子でないスプリントの ID について、`row end` と `row resumed` が `status: stopped`・終了コード 1・ID と案内を含む `cause.detail` を返し、レーンと計画のステートマシンの事象の数が変わらない）→ 通す最小の実装 → 整理。Task 1 のテストと、条件 5 を確かめる既存のテストがそのまま通ることを確かめる

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

分け方の理由: 見込みの差分は 1,000 行を大きく下回るので、課題 1 つを 1 つの単位にする。同じ `cli.py` を #5055 の単位も触るが、変える関数（`_row_end`・`_row_resumed`・`_no_lane_row` と `_arg_args`）が重ならないので、依存を書かず並列に流す。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 行に無い ID の断り | Task 1・2 | 4558:1・4558:2・4558:3・4558:4・4558:5・4558:6・4558:7 | 170 | 1 | 無し | 2 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 行に無い ID の断り | 行に無い ID の断り: 回答の後の起動の /goal コマンド（#4261）、行の引数の受け方（#5055）、待ちの間にターンを終える（#5350） | 無し |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るコードは `cli.py`（990 行）と `lane/__init__.py` で、変えるのは 2 つの受け口と、`end_row` からの関数 1 つの切り出しと、新設の関数 1 つ。2 タスクのうちコードを触るのは Task 2 の 1 つ（50%）。覆うテストは `test_plan.py`（61 件）と `test_lane.py`（63 件）にある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `cli.py` の行の操作の受け口（`_row_end`・`_row_resumed`・`_cmd_answered`） | 回答を記録する `ndf lanes answered` が行の見つからない ID を断る形と、この単位が足す `_no_lane_row` が同じ形の断りになる。#5055 の単位も同じファイルを触るので、単位をまたいでまとめられるかを見る候補にする |

## 完了の定義

- [ ] 受け入れ条件 4558:1〜7 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] `standard` の検証の段階（`quality-gates`）を通している
