# cross-refactoring: 最終ゲートで止まった実行を、同じコマンドで最終ゲートからやり直せるようにするの実装計画（#5335）

受け入れ条件のハッシュ値: #5335=5f3f9e8ac40c

## 関連リンク

- 要求仕様: [issue-5335-requirements.md](./issue-5335-requirements.md)
- 設計書: [issue-5335-design.md](./issue-5335-design.md)（詳細設計は設計書の「どこを変えるか」に畳んである）
- モード: `standard`（スプリントの課題が 3 つ（#4634・#4716・#5335）あり、実装計画を省く条件「課題 1」に当たらない）

## 修正対象

設計書の「どこを変えるか」の表から引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py` | `GateStopped.__init__` が、記録を渡されたかにかかわらず、`status` に停止理由を入れた辞書を `record` に持つ（決定 1）。`run_gate` に、修正が必要だと判定した直後に修正の担当を確かめる引数 `ready` を足す（決定 2） |
| `plugins/ndf/src/ndf/domains/crossrefactor/local_gate.py` | `run_local_gate` に、`run_gate` と同じ引数 `ready` を足す（決定 2） |
| `plugins/ndf/src/ndf/domains/crossrefactor/drive.py` | `_final` の先頭が、`status` が `passed` の記録のときだけ最終ゲートを飛ばし、それ以外（記録が無い・`status` が無い・停止理由）は回し直す。`_steps` は、最終ゲートの記録があれば、担当の起動の確かめと MVV の読み込みを飛ばして最終ゲートへ進む。回し直すときの修正の担当の確かめは、修正が必要になった時点で行う（決定 2） |
| `plugins/ndf/tests/domains/crossrefactor/test_drive.py` | CI の経路の受け入れ条件 1・2・4・5・6・7 のテスト |
| `plugins/ndf/tests/domains/crossrefactor/test_local_gate.py` | 手元のテストの経路の受け入れ条件 3・4 のテスト |

## タスク分解

分け方と順番の理由: 不具合なので、最初のタスクは今は落ちる再現のテストにする。書き手（停止の例外）と読み手（`_final` の先頭）は、設計書のテスト設計のとおり別の受け入れ条件が縛る（書き手は 4、読み手は 5）。そこで、受け入れ条件 1〜4 の再現テストと書き手の直しを先に置き、古い記録 `{}` を読む読み手の直しを後に置く。書き手を先にするのは、これから書かれる記録の形が決まってから、その形と古い形の両方を読み手が受けるかを確かめるためである。

### Task 1: 停止の例外が、どの停止理由でも `status` を持つ記録を作る

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py`、`plugins/ndf/tests/domains/crossrefactor/test_drive.py`、`plugins/ndf/tests/domains/crossrefactor/test_local_gate.py`
- **変更内容:** `GateStopped.__init__` を決定 1 のとおり変える。渡された辞書そのものは書き換えない。次の 2 つのテストを足す
  - 記録の `status` が、結果 JSON の `cause.kind` と同じ値になる。確かめる停止は、CI の経路の `base_conflict`・`push_rejected`・`ci_failed` と、手元の経路の `base_conflict`・`precondition`・`fix_limit`・`test_failed` である
  - 止まった後の実行し直しで、提案と実装の担当を起動せずに最終ゲートを回し直す
- **満たす受け入れ条件:** 1・2・3・4
- **進め方:** 受け入れ条件 1・2・3 の実行し直しのテストを先に書き、今は `KeyError: 'status'` で落ちることを確かめる → `GateStopped` を直して通す → 整理

### Task 2: 最終ゲートを飛ばすのを `status` が `passed` の記録だけにする

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossrefactor/drive.py`、`plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py`、`plugins/ndf/src/ndf/domains/crossrefactor/local_gate.py`、`plugins/ndf/tests/domains/crossrefactor/test_drive.py`、`plugins/ndf/tests/domains/crossrefactor/test_local_gate.py`
- **変更内容:** `_final` の先頭を決定 2 のとおり変える。`_steps` は、`final` の記録があれば、`_ready` と `_read_mvv` を飛ばす。最終ゲートを回し直すときは、`run_gate`・`run_local_gate` に足す引数 `ready` で、修正が必要だと判定した直後に修正の担当だけを 1 回確かめる。CI の経路では、失敗したテストの情報の取得・修正用の出力の初期化・`fix_or_undo` のどれよりも前に確かめる。手元の経路では、基準側との比較（`_compare`）が直させる suite を返した直後、`fixing` の保存と `fix_or_undo` より前に確かめる。起動できなければ `GateStopped("precondition", ...)` を上げ、最終ゲートの停止として記録する（設計書の「どこを変えるか」の `final_gate.py`・`local_gate.py`・`drive.py` の行）。済んだ工程の担当や MVV の準備に阻まれず、最終ゲートから続けるためである。次の 8 つのテストを足す
  - 条件 5: 状態ファイルに `"final": {}` を置いて実行し直す
  - 条件 1: 最終ゲートが `base_conflict` で止まった後、提案の担当を起動できなくして実行し直しても、最終ゲートを回し直す
  - 条件 6: `status: passed` の記録では回し直さない
  - 条件 6: `status: passed` の記録を保存した後に止まった状態から、修正の担当を起動できなくして実行し直しても、完了へ進む
  - 条件 7: `ci_failed` の後、修正の担当を起動できなくして実行し直すと、修正が必要だと判定した直後に止まり、最終ゲートの記録で `status` が `precondition` になり、`rounds` と `head` も保存される（辞書全体の一致でなく、この 3 つのキーの値を確かめる）。失敗したテストの取得と修正担当の起動は呼ばれず、作業場所の未コミットの編集が残る（`test_drive.py`）
  - 手元の経路で、基準側との比較が直させる suite を返した後に修正の担当を起動できないと、記録の `status` が `precondition` になり、`rounds`・`head`・`means` も保存される（この 4 つのキーの値を確かめる）。`fixing` を保存せず、修正担当を起動しない（`test_local_gate.py`）
  - 手元の経路で、修正の担当を起動できなくても、基準側でも落ちる場合と修正回数の上限の場合は、`ready()` を呼ばずに今と同じ `test_failed` で止まる（`test_local_gate.py`）
  - 条件 7: `ci_failed` の後に回し直す
- **満たす受け入れ条件:** 1・5・6・7
- **進め方:** 条件 5 のテストを先に書き、Task 1 の後でも `KeyError` で落ちることを確かめる → `_final` の先頭を直して通す → 提案の担当を起動できなくした条件 1 のテストと、修正の担当を起動できなくした条件 6 のテストを書き、`_ready` で止まって落ちることを確かめる → `_steps` と、`run_gate`・`run_local_gate` の引数 `ready` を直して通す → 整理

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 最終ゲートの記録 | Task 1・2 | 5335:1・5335:2・5335:3・5335:4・5335:5・5335:6・5335:7 | 250 | 1 | 無し | 5 |  |

分け方の理由: 課題 1 つを 1 つの単位にする。見込みの差分は約 250 行で、目安の 400 行に収まる。2 つのタスクは、同じ不具合（記録の形の決まり）の書き手と読み手である。片方だけでは受け入れ条件 1〜3 の再開の振る舞いを確かめ切れないため、分けない。同じスプリントの #4634 の単位が `drive.py` と `test_drive.py` をこの単位の後に触る（#4634 の実装計画が依存を持つ）。

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 最終ゲートの記録 | 最終ゲートの記録: 起点の規則（#4634）、route と invoke の準備（#4716）、PR を選ぶ部品とリファクタリングのコマンド（#4716）、レビューのコマンドの PR の選択（#4716）、既定の起動の切り替え（#4716）、前のバージョンの起動の組み直し（#4716）、最終ゲートの出力（#4716） | 無し |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触るファイルの行数は `final_gate.py` 188 行・`drive.py` 987 行・`test_drive.py` 281 行・`test_local_gate.py` 533 行。この課題の差分は `drive.py` で数行なので、行数の上限（`ndf check` の規則 `lines`、1,000 行）を超えない。同じファイルを触るタスクの割合は 2 つのうち 1 つ（`test_drive.py` は 2 つとも）。既存のテストは `test_drive.py` 14 件・`test_local_gate.py` 31 件。`drive.py` を分けるのは #4634 の実装計画の準備のリファクタリングで、この単位の後に行う |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `drive.py`（#4634 の再開の判定と、この課題の `_final`）と `final_gate.py`（#4716 の `run_gate` と、この課題の `GateStopped`） | 同じスプリントの別の単位が同じファイルの別の関数を変える。単位をまたいだ重複と、最終ゲートの記録の扱いの散らばりを見る |

## 完了の定義

- [ ] 受け入れ条件（1〜7）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `test_drive.py` と `test_local_gate.py` が通り、`ndf check` が通る（`quality-gates` の確かめの段階）
