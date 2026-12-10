# コードレビュー: main をマージしただけの変更でコードレビューを必要と判定しないの実装計画（#4721）

受け入れ条件のハッシュ値: #4721=0719cbde7403

## 関連リンク

- 要求仕様: [issue-4721-requirements.md](./issue-4721-requirements.md)（Issue の本文は報告で、受け入れ条件を持たない）
- 設計書: [issue-4721-design.md](./issue-4721-design.md)
- 詳細設計書: [issue-4721-design-detail.md](./issue-4721-design-detail.md)
- モード: standard（スプリントの 5 件の課題をまとめて設計承認ゲートを通す。conductor の判定）

## 修正対象

詳細設計書の「モジュールマップ」をそのまま載せる。設計の結果に載る `plugins/ndf/src/ndf/adapters/github.py` は、詳細設計書のとおり変えない。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/adapters/git.py` | `MergedStart`・`merged_tree`・`merged_start` を足す（`merged_tree` は `changes._merged_tree` を中身を変えずに移したもの） |
| `plugins/ndf/src/ndf/domains/crossreview/changes.py` | `_merged_tree` を消し、`merged_since` が `git.merged_start` を呼ぶ（引数 `opened` を足す） |
| `plugins/ndf/src/ndf/domains/crossreview/reviewing.py` | `merged_diff` が、読んだ PR が開いているかを `merged_since` へ渡す |
| `plugins/ndf/src/ndf/domains/crossreview/threads.py` | スレッドの照会に PR の状態（`state`）を足し、`ReadPr` に `opened` を持たせる |
| `plugins/ndf/src/ndf/progress/command.py` | `code_in_unreviewed_diff`・`_remote_tip`・`range_diff_kinds` を変え、`_merge_tip`・`_pr_target`・`_code_touched`・`range_names`・`_code_since` を足す |
| `plugins/ndf/tests/adapters/test_git_merged_tree.py` | 新設。移した処理の 3 つの返り方 |
| `plugins/ndf/tests/progress/test_command.py` | 判定の受け入れ条件 3〜6 と決定 3 |
| `plugins/ndf/tests/domains/crossreview/test_crossreview_follow_base.py` | 呼ぶ先を `changes._merged_tree` から `git.merged_tree` に変える（詳細設計書の「設計の結果に無いファイル」） |

## タスク分解

分け方と順番の理由: 不具合なので、再現のテストを先に置く。main をマージしただけの履歴で判定が「必要」になることを、直す前に落ちるテストで確かめる。比較の起点を決める処理は、工程の判定（`command.py`）と cross-review（`changes.py`）の両方が使う共有の部品である。そのため、判定を直す前に Git を扱う層へ移す。移す作業は振る舞いを変えず、cross-review の今のテストが通ることで確かめられる。

### Task 1: main をマージしただけで判定が「必要」になる再現のテストを書く

- **対象ファイル:** `plugins/ndf/tests/progress/test_command.py`
- **変更内容:** 設計書のテスト設計のうち、判定（`code_in_unreviewed_diff`）を縛る行と決定 3 の行を書く。一時の Git のリポジトリで、集めた後に main をマージした履歴を作る。PR のマージ先の読み込みは `_pr_target` の差し替えで済ませる。受け入れ条件 3 と決定 3 の行は今のコードで落ち、5・6 の行（退行しない）は今のコードで通る
- **満たす受け入れ条件:** #4721:5・#4721:6（退行しないことを縛る）
- **進め方:** 3 と決定 3 の行が今のコードで落ちることを確かめ、結果を実装の PR に残す

### Task 2: 比較の起点を決める処理を Git を扱う層へ移す

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/git.py`、`plugins/ndf/src/ndf/domains/crossreview/changes.py`、`plugins/ndf/src/ndf/domains/crossreview/reviewing.py`、`plugins/ndf/src/ndf/domains/crossreview/threads.py`、`plugins/ndf/tests/adapters/test_git_merged_tree.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_follow_base.py`
- **変更内容:** 詳細設計書の「比較の起点を決める処理（Git を扱う層）」のとおり。`merged_start` の返り方（祖先・同じ・HEAD と同じで PR が開いている・それ以外）のテストを新設のファイルに書く。fast-forward の直後に PR が開いていれば差分が空になる振る舞いだけは、今の `merged_since` から変わる（設計書の決定 2）。`test_crossreview_follow_base.py` の呼ぶ先を変える
- **満たす受け入れ条件:** #4721:1・#4721:2・#4721:4（#4850 の修正で既に満たしている。移した後も cross-review の今のテストが通ることで、退行しないことを確かめる）
- **進め方:** `merged_start` のテストを先に書いて落ちることを確かめる → 移す → `uv run pytest tests/domains/crossreview tests/adapters -q` → 整理

### Task 3: 工程の判定が、移した処理で求めた起点から差分を見る

- **対象ファイル:** `plugins/ndf/src/ndf/progress/command.py`
- **変更内容:** 詳細設計書の「工程の判定（集めた後のコードレビューが必要か）」のとおり
- **満たす受け入れ条件:** #4721:3・#4721:4・#4721:5・#4721:6
- **進め方:** T1 のテストを通す最小の実装 → `uv run pytest tests/progress -q` → 整理

## レビューの単位

分け方の理由: 1 つの課題を 1 つの単位にした。見込みの差分は 680 行で、目安の 400 行を超えるが上限の 1,000 行には収まる。6 割はテストで、共有の部品を移す T2 と使う側の T3 は、片方だけでは判定の直しを読めない。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| main のマージだけの差分を判定から外す | Task 1・2・3 | 4721:1・4721:2・4721:3・4721:4・4721:5・4721:6 | 680 | 2 | PR の head の反映を待つ（#4754。どちらも threads.py を変える。PR の状態を読む項目を足すだけの #4721 を、組み替えの大きい #4754 の後に入れる） | 5 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 2 | main のマージだけの差分を判定から外す | main のマージだけの差分を判定から外す: 退行テストと判定の部品（#5108）、ラウンドテストの設定を 1 回の Git で読む（#5108）、変更要求の回数を渡す（#5108）、上限で止まった結果を返す（#5108）、引き継いだ補助のファイルを外す（#5121） | PR の head の反映を待つ（#4754） → main のマージだけの差分を判定から外す: どちらも threads.py を変える。PR の状態を読む項目を足すだけの #4721 を、組み替えの大きい #4754 の後に入れる |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触る実装のファイルは `command.py`（970 行）・`changes.py`（937 行）・`git.py`（989 行）。3 つのタスクのうち同じ実装のファイルを触るタスクは無い。読むテストは `command.py` が 45 本、`adapters.git` が 161 本ある。共有の部品を移す T2 が、判定を直す前の整理を兼ねる |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | しない | ほかの単位と同じファイルを触らず、同じ形の処理も見えない。判定と cross-review の起点の重複は T2 で 1 つにする |

## 完了の定義

- [ ] 受け入れ条件（#4721:1〜6）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] T1 の 3 と決定 3 の行が直す前に落ちたことと、直した後に通ったことを、コマンドと出力の末尾で実装の PR に残す
- [ ] `uv run pytest tests/progress tests/adapters tests/domains/crossreview -q` が通る
