# 並列開発計画: 2 本以上のレーンの順序を 1 回の操作で入れ替えられるようにする実装計画（#5299）

受け入れ条件のハッシュ値: #5299=fd44b17dc3a9

## 関連リンク

- 要求仕様: [issue-5299-requirements.md](./issue-5299-requirements.md)
- 設計書: [issue-5299-design.md](./issue-5299-design.md)（詳細設計は「どこを変えるか」に畳んだ）
- 同じスプリントの課題: [issue-5298-plan.md](./issue-5298-plan.md)（同じファイルを後から触る）
- モード: `standard`（公開インタフェースの `ndf lanes set` に入力の形を足し、同じスプリントに課題が 2 つある）

## 修正対象

設計書の「どこを変えるか」から引き写した。準備のリファクタリングで新設する `plan/cli_parser.py` だけは表に無く、Task 1 に足す理由を書く。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/progress/plan/cli_parser.py`（新設） | `cli.py` の引数の定義（`parser()` と、それだけが使う `_arg_*`・`_row_parser`・`_idle_parser`・`_start_args`・`_answer_parsers`・`_lane_add_parser`・`_lanes_run_args`・`_PLAN_FILE_HELP`・`_SPRINT_PLAN_FILES_HELP`）を移す。振る舞いは変えない |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | `change_lanes` を新設し、`change_lane` は 1 件の並びで `change_lanes` を呼ぶだけにする |
| `plugins/ndf/src/ndf/progress/plan/files.py` | 定数 `LANE_CHANGES_SCHEMA` を足す |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | `_cmd_set` が `lane` と `--from` の排他を確かめ、`--from` なら変更のファイルを読んで `change_lanes` を呼ぶ |
| `plugins/ndf/src/ndf/progress/plan/cli_parser.py` | `parser()` の `set` の `lane` を `nargs="?"` にし、`--from` と `help=` を足す |
| `plugins/ndf/src/ndf/progress/lane/rules.py` | `ordered_since` が同じ `batch` の連続した変更をまとめて当てる |
| `plugins/ndf/src/ndf/progress/lane/fold.py` | `_scope_change` が `batch` を `ScopeChange` へ写す |
| `plugins/ndf/src/ndf/progress/lane/types.py` | `ScopeChange` に欄 `batch` を足す |
| `plugins/ndf/contracts/workflow/parallel-plan.schema.json` | `$defs` に `lane_changes` を足す |
| `plugins/ndf/tests/progress/test_plan.py`、`plugins/ndf/tests/progress/test_plan_touches.py` | 受け入れ条件ごとのテスト |

生成物（`ndf check --write-spec` で作り直す。行数に数えない）: `plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/contracts/schemas/io/lanes.args.schema.json`

## タスク分解

分け方と順番の理由: `cli.py` は 990 行あり、この課題の `_cmd_set` と `parser()` の変更と、後から #5298 が足す設定の前処理で、構造の検査の上限（1 ファイル 1,000 行。`plugins/ndf/src/ndf/checks/rules.json` の `structure.max_lines`）を超える。積む前に引数の定義を別のモジュールへ移す（Task 1）。機能追加なので、次に 1 本の `set` の今の振る舞いを既存のテストで縛ったまま、共通の本体 `change_lanes` へ切り替え、`--from` を足す（Task 2）。一括の変更の境目（Task 3）は、`change_lanes` が `batch` を書くことを前提にするので最後に置く。

### Task 1: 引数の定義を `cli.py` から `cli_parser.py` へ移す（準備のリファクタリング）

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/plan/cli_parser.py`（新設）
- **変更内容:** `parser()` と、それだけが使う引数の定義の関数と定数を `cli_parser.py` へ移し、`cli.py` は `from ndf.progress.plan.cli_parser import parser` で同じ名前を公開し続ける（`ndf check --write-spec` と既存のテストは `cli.parser` を読む）。設計書の表に無いファイルを足すのは、`cli.py` が上限の 1,000 行に近く、Task 2 と #5298 の変更を積むと上限を超えるためである
- **満たす受け入れ条件:** 無し（振る舞いを変えない）
- **進め方:** 既存のテストと `ndf check`（生成物の差分が 0 件）を通したまま移す。テストは足さない

### Task 2: 複数のレーンの変更を 1 回の検査と 1 つのトランザクションで記録する

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/src/ndf/progress/plan/files.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/plan/cli_parser.py`、`plugins/ndf/contracts/workflow/parallel-plan.schema.json`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** 設計書の「どこを変えるか」の `change_lanes`・`change_lane`・`LANE_CHANGES_SCHEMA`・`_cmd_set`・`parser()`・`lane_changes` の行のとおり。`change_lanes` は、手順の段（ロックの直後と、件ごとの追記の前後）を分けて書き、#5298 が差し込む位置を残す。生成物を作り直す
- **満たす受け入れ条件:** 5299:1、5299:2、5299:3、5299:4、5299:5、5299:6、5299:7、5299:8
- **進め方:** 既存の `set` のテスト（受け入れ条件 6）を変えずに通したまま `change_lane` を `change_lanes` へ切り替える → 入れ替え（1・8）・断る（3・5）・記録（2・4）・引数の排他・リクエスト・変更のファイルの形・結果の値の失敗するテスト → 実装 → 整理

### Task 3: 一括の変更を再生するとき、途中の状態で前後の鎖を調べない

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/lane/fold.py`、`plugins/ndf/src/ndf/progress/lane/rules.py`、`plugins/ndf/tests/progress/test_plan_touches.py`
- **変更内容:** 設計書の「どこを変えるか」の `ScopeChange`・`_scope_change`・`ordered_since` の行のとおり
- **満たす受け入れ条件:** 5299:2
- **進め方:** JSON の中の順番だけを逆にした一括の変更で `ordered_since` の結果が変わる失敗するテスト → 実装 → 整理

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 引数の定義の分割 | Task 1 | 無し | 430 | 1 | 無し | 3 |  |
| 複数のレーンの一括変更 | Task 2・3 | 5299:1・5299:2・5299:3・5299:4・5299:5・5299:6・5299:7・5299:8 | 520 | 2 | 引数の定義の分割（_cmd_set と parser() の変更が、移した後の cli.py と cli_parser.py を書き換える） | 4 |  |

分け方の理由: Task 1 は振る舞いを変えない移動で、差分の大半が移した行である。機能の変更と同じ単位にすると、レビューで移動と変更を見分けにくくなるので、単位を分けて先にマージする。Task 2 と Task 3 は、同じ一括の変更（`batch`）を書く側と読む側で、受け入れ条件 2 を両方で満たすので 1 つの単位にする。見込みは 2 つで約 520 行になり、目安の 400 行を超えるが、分けると書く側の単位だけでは受け入れ条件 2 の再生の確かめが残る。生成物の 2 ファイルは行数に数えない。

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 引数の定義の分割 | 引数の定義の分割: 判定の分割（#5298）、耐久ワークフローの分割（#5298） | 無し |
| 2 | 複数のレーンの一括変更 | 複数のレーンの一括変更: 判定の分割（#5298）、耐久ワークフローの分割（#5298） | 引数の定義の分割 → 複数のレーンの一括変更: _cmd_set と parser() の変更が、移した後の cli.py と cli_parser.py を書き換える |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | `plan/cli.py` の引数の定義を `plan/cli_parser.py` へ移す（Task 1） | `cli.py` は 990 行で、構造の検査の上限 1,000 行まで 10 行しかない。この課題の `_cmd_set`・`parser()` の変更と #5298 の設定の前処理（`_read_merge_files`・`_warn_merge_files`）で上限を超える。触る `src` のファイル 7 つのうち `cli.py` を触るタスクは Task 2 の 1 つだが、#5298 の Task 3 も同じファイルを触る。`cli.py` を覆うテストは `test_plan.py` のテスト関数 61 個ほか |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `plan/__init__.py` の `change_lanes` と、#5298 が同じ関数に差し込む同期と記録の解除 | 2 つの課題の単位が同じ関数を順に書き換えるので、手順の段の分け方が両方の変更の後にも読める形かを、単位をまたいで見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `plan/__init__.py`（906 行）が、`change_lanes` の新設と #5298 の同期の追加で上限の 1,000 行に近づく | 各タスクの終わりに `ndf check` を打つ。上限を超えたら、そのタスクの中で、計画の作成と再開（`create_plan`・`start_plan` の群）を別のモジュールへ移す |
| 位置引数 `lane` を任意にすると、結果の `args` の検査（`lanes.result.schema.json`）が変わる（設計書の「未確認のまま残ること」） | Task 2 の中で `ndf check` と結果の検査のテストを打って確かめる |

## 完了の定義

- [ ] 受け入れ条件（5299:1〜5299:8）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 範囲のテスト（`plugins/ndf/tests/progress/`）と `ndf check` が通り、生成物の差分が作り直した結果と一致する
- [ ] 既存の `set` のテストを変えずに通している（受け入れ条件 6）
