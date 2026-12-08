# NDF のコマンド: 依存の環境を uv.lock の中身ごとに分け、走っているプロセスの環境を入れ替えない実装計画（#4006）

受け入れ条件のハッシュ値: #4006=5836c496e419

## 関連リンク

- 要求仕様: [issue-4006-requirements.md](./issue-4006-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/4006 ）。受け入れ条件は `4006:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-4006-design.md](./issue-4006-design.md)、詳細設計書: [issue-4006-design-detail.md](./issue-4006-design-detail.md)
- モード: `standard`（スプリントの課題が 4 件あり、`bin/ndf` の起動の手順と依存の環境の保存先を変え、モジュールを新設するため）

## 修正対象

詳細設計書の「モジュールマップ」と、構成要素ごとの関数の仕様から引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/core/cli_venv.py`（新設） | 環境の名前と、来歴・使用の記録とロックの規則を 1 か所に持つ。`lock_hash`・`paths`・`env_id`・`open_record`・`read_marker`・`write_marker`・`hold`・`mark_used`・`state_of`・`retire_to_trash`・`remove_trash`・`hold_running`・`remember_id`・`current_id`・`mark_used_current` と、`Paths`・`State`・`CliVenvError`。標準ライブラリだけを読む |
| `plugins/ndf/bin/launch_info.py`（新設） | `LaunchError`・`describe`・`create`・`run_uv`・`main`。環境のパスと状態を起動の 5 行で返し、`--create` で環境を作る |
| `plugins/ndf/bin/ndf` | 39 行の `python3 -c` を `launch_info.py` の呼び出しに置き換え、`UV_PROJECT_ENVIRONMENT` を 3 行目の環境のパスにする。4 行目が `-` なら `--create` を打つ。`uv sync`・`uv run` に `--python <4 行目のパス>` を付け、`exec` の前に `NDF_CLI_VENV_ID` を渡す |
| `plugins/ndf/bin/start.py` | `hold_venv`・`prune_due` を新設し、`main` を `hold_venv` → `verify_deps` → `restore_caller_env` → 予定時刻を過ぎていれば片付けの起動 → `runpy` の順にする |
| `plugins/ndf/src/ndf/child_command.py` | `_boot` が環境の番号の照合とロックの 1 行を足し、`ndf_command` が `cli_venv.current_id()` を渡す |
| `plugins/ndf/src/ndf/progress/run.py` | `launch_worker` が子を起動する前に `cli_venv.mark_used_current()` を呼ぶ |
| `plugins/ndf/src/ndf/progress/gate/entry.py` | `_cmd_work` が置き換える前に `cli_venv.mark_used_current()` を呼ぶ |
| `plugins/ndf/src/ndf/domains/hooks/env.py` | `lock_hash` が `cli_venv.lock_hash` を呼ぶ。`kick_cli_prune`・`prune_cli`・`_retire_cli_env` を新設し、`main` にサブコマンド `prune-cli` を足す |
| `plugins/ndf/contracts/limits/hook.venv-keep.json` | `summary` に、NDF のコマンドの環境の片付けもこの秒を使うことを書き足す |
| `plugins/ndf/contracts/limits/cli.venv-prune-interval.json`（新設） | 片付けの間隔（`seconds: 86400`） |
| `docs/specifications/ndf-rebuild.md` | 決定 89 の表の NDF のコマンドの行を `venv/cli-<uv.lock の hash>` に直す |
| `plugins/ndf/tests/bin/test_launch_info.py`（新設） | `launch_info` の関数のテスト |
| `plugins/ndf/tests/bin/test_start.py` | `hold_venv` と片付けの起動のテスト |
| `plugins/ndf/tests/domains/hooks/test_env.py` | 片付けのテスト |
| `plugins/ndf/tests/test_child_command.py`（新設） | 子の起動の 1 行と、子を起動する前の時刻の更新のテスト |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

分け方と順番の理由: 種類は機能追加である。そのため最初に、変えた後も残る今の振る舞いを、今のテストがすでに縛っていることを確かめる。残る振る舞いは、条件 4 と、依存を用意できないときに結果 JSON で止まる条件 5 である。次に、詳細設計の依存の向きに合わせる。向きは、`bin/ndf` → `launch_info.py` → `cli_venv.py` と、起動の補助・NDF の子・片付けの 3 者 → `cli_venv.py` である。名前と記録の規則を先に作り、その上に起動の経路を作る。ここまでで、`uv.lock` ごとに環境が分かれ、ほかの根の起動が自分の環境を同期し直さなくなる（条件 1・2・5・7）。走っているプロセスのロックはその後に置く。片付けはまだ無いので、ロックが無くても環境は消されない。片付けは、ロックを持つ側がそろった後に最後に置く。先に片付けを入れると、ロックを持たないプロセスの環境が消されうるためである。

### Task 1: 変えた後も残る今の起動の振る舞いを確かめる

- **対象ファイル:** `plugins/ndf/tests/bin/test_start.py`
- **変更内容:** 次の 2 つの今のテストを打ち、通ることを記録する。子のプロセスへ NDF の環境の値を戻すテスト（`restore_caller_env` のテスト）と、依存を用意できないときに `deps_missing` で止まるテストである。足りない振る舞いがあれば、縛るテストを足す
- **満たす受け入れ条件:** 4006:4
- **進め方:** 今のコードで通ることを確かめてコミットする（今の振る舞いを縛る退行テスト）。既存のテストで足りれば、ファイルを変えずに打った結果だけを記録する

### Task 2: 環境の名前と記録の規則を 1 か所に置く

- **対象ファイル:** `plugins/ndf/src/ndf/core/cli_venv.py`・`plugins/ndf/src/ndf/domains/hooks/env.py::lock_hash`・`plugins/ndf/tests/bin/test_launch_info.py`
- **変更内容:** 詳細設計の「環境の名前と記録の規則」の関数の仕様のうち、起動の経路が使うものを作る（設計書の決定 2・決定 3・決定 5）。作る関数は、`lock_hash`・`paths`・`env_id`・`open_record`・`read_marker`・`write_marker`・`hold`・`mark_used`・`state_of`・`retire_to_trash`・`remove_trash` である。`remove_trash` をここで作るのは、Task 3 の `create` が uv の失敗と壊れた環境の作り直しの後始末に使うためである。Task 6 の片付けは同じ関数を呼ぶ。作るクラスは、`Paths`・`State`・`CliVenvError` である。`env.lock_hash` は `cli_venv.lock_hash` を呼ぶ形にする
- **満たす受け入れ条件:** 4006:1・4006:2
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは次のとおりである
  - `uv.lock` の中身が違えば hash が違い、同じなら同じ
  - `env.lock_hash` と同じ hash を返す
  - `open_record` がリンクと利用者のファイルを開かない
  - `write_marker` が利用者の内容のファイルを置き換えない
  - `mark_used` が共有のロックの下で NDF の形の `.last-used` の時刻だけを更新する
  - `state_of` が 4 つの状態を分ける
  - `remove_trash` が記録と番号の一致する容器だけを消し、差し替えた `env` と容器へ追加したファイルがあれば何も消さない

  `cli_venv.py` の単体のテストは、使う側の `test_launch_info.py` に置く（モジュールマップのテストのファイルに `cli_venv.py` だけのものが無いため）

### Task 3: 起動が uv.lock ごとの環境を名前で選び、無ければ作る

- **対象ファイル:** `plugins/ndf/bin/launch_info.py`・`plugins/ndf/bin/ndf`・`plugins/ndf/tests/bin/test_launch_info.py`
- **変更内容:** 詳細設計の「起動の情報のスクリプト」の関数の仕様と、「起動スクリプト」の変える手順のとおり（決定 5）
- **満たす受け入れ条件:** 4006:1・4006:2・4006:5
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは、設計書のテスト設計の次の行である
  - 1・I1、2・I1、2、2・決定 5
  - 決定 5（排他の下で読み直す）
  - 5・決定 5（uv の失敗・壊れた環境の退避・途中で止まった形）
  - 決定 3・決定 5（`.in-use` がリンク）
  - 5（`uv.lock` が無い・読めない、`plugin.json` が読めない）
  - 6・I3 と 6・I4 の `test_launch_info.py` の行

  `bin/ndf` はシェルなので、終了コード 3 を `stop_deps_missing` に渡すことはレビューする人が読んで確かめる。設計書の手動確認をここで行い、結果を PR に書く。手動確認は、キャッシュに環境の無い状態からの起動・同じ `uv.lock` の 2 つの根の同時の起動・`--create` の途中で止めた後の起動・Python の指定を変えた交互の起動・所要の比べである

### Task 4: 確定仕様の環境の置き場所を uv.lock ごとの名前にする

- **対象ファイル:** `docs/specifications/ndf-rebuild.md`
- **変更内容:** 決定 89 の表の NDF のコマンドの行を `venv/cli-<uv.lock の hash>` に直す
- **満たす受け入れ条件:** 4006:7
- **進め方:** 文書の変更なのでテスト駆動にしない。レビューする人が読んで確かめる（テスト設計の 7）

### Task 5: 走っているプロセスが自分の環境に共有のロックを持つ

- **対象ファイル:** `plugins/ndf/src/ndf/core/cli_venv.py::hold_running`・`plugins/ndf/src/ndf/core/cli_venv.py::remember_id`・`plugins/ndf/src/ndf/core/cli_venv.py::current_id`・`plugins/ndf/src/ndf/core/cli_venv.py::mark_used_current`・`plugins/ndf/bin/start.py::hold_venv`・`plugins/ndf/bin/start.py::main`・`plugins/ndf/src/ndf/child_command.py`・`plugins/ndf/src/ndf/progress/run.py::launch_worker`・`plugins/ndf/src/ndf/progress/gate/entry.py::_cmd_work`・`plugins/ndf/tests/bin/test_start.py`・`plugins/ndf/tests/test_child_command.py`
- **変更内容:** 詳細設計の次の部分のとおり（決定 3）
  - 「起動の補助」の `hold_venv` と `main` のロックの部分
  - 「NDF の子の起動」の関数の仕様
  - `cli_venv.py` の `hold_running`・`remember_id`・`current_id`・`mark_used_current`
- **満たす受け入れ条件:** 4006:3・4006:4・4006:6
- **進め方:** 失敗するテスト（設計書のテスト設計の 6 の `test_start.py` の番号の照合の行、6・I3 の `test_child_command.py` の行）→ 通す最小の実装 → 整理。条件 3 は、設計書のテスト設計の 3・I2 の手動確認で確かめ、結果を PR に書く。手動確認では、`uv.lock` の違う 2 つの worktree で、片方の `ndf` を走らせている間にもう片方から起動する

### Task 6: 使われなくなった NDF の環境を片付ける

- **対象ファイル:** `plugins/ndf/src/ndf/domains/hooks/env.py::kick_cli_prune`・`plugins/ndf/src/ndf/domains/hooks/env.py::prune_cli`・`plugins/ndf/src/ndf/domains/hooks/env.py::_retire_cli_env`・`plugins/ndf/src/ndf/domains/hooks/env.py::main`・`plugins/ndf/bin/start.py::prune_due`・`plugins/ndf/bin/start.py::main`・`plugins/ndf/contracts/limits/hook.venv-keep.json`・`plugins/ndf/contracts/limits/cli.venv-prune-interval.json`・`plugins/ndf/tests/domains/hooks/test_env.py`・`plugins/ndf/tests/bin/test_start.py`
- **変更内容:** 詳細設計の「環境の片付け」の関数の仕様と分岐の条件、「起動の補助」の `prune_due` と `main` の片付けの部分のとおり（決定 4）。容器と記録を消す処理は、Task 2 で作った `cli_venv.remove_trash` を呼ぶ。間隔の設定を新設し、`hook.venv-keep` の `summary` を書き足す
- **満たす受け入れ条件:** 4006:6
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは、設計書のテスト設計の次の行である
  - 6・I3、6・I4 の `test_env.py` の行（共有のロックを持たれた環境・排他の後の読み直し・消さない名前と記録・退避の記録の照合・作成中の容器）
  - 6 と 6・I4 の `test_start.py` の行（予定時刻・`.cli-prune-next` がリンクか利用者のファイル・起動する権利の排他）

## レビューの単位

分け方の理由: 見込みの差分は 1,750 行で、上限の 1,000 行を超える。そのため、詳細設計の依存の向きで 3 つに分ける。

- 1 つ目は、名前と記録の規則と、それを使う起動の経路である。ここまでで環境が `uv.lock` ごとに分かれる
- 2 つ目は、走っているプロセスのロックである。1 つ目の規則を使う
- 3 つ目は、片付けである。1 つ目の規則を使う。2 つ目のロックが無いと走っているプロセスの環境を消しうるので、最後に置く

どの単位も、マージした時点で単独でテストが通り、起動が動く（片付けが入るまでは環境が消されないだけである）。1 つ目は 680 行で、目安の 400 行を超える。起動の経路は規則と同時に入れないと使う側が無く確かめられないので、これ以上分けない。2 つ目（430 行）と 3 つ目（640 行）も目安を超える。どちらも 1 つのタスクで、ロックを持つ側と、片付けとその起動は途中で切ると単独で確かめられないので分けない。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| uv.lock ごとの環境で起動する | Task 1・2・3・4 | 4006:1・4006:2・4006:4・4006:5・4006:7 | 680 | 1 | 無し | 2 |  |
| 走っているプロセスのロック | Task 5 | 4006:3・4006:4・4006:6 | 430 | 2 | uv.lock ごとの環境で起動する（hold_running・mark_used_current が名前と記録の規則（cli_venv.py の paths・hold・mark_used）を使う。同じ cli_venv.py と test_start.py も触る） | 5 |  |
| 使われなくなった環境の片付け | Task 6 | 4006:6 | 640 | 3 | uv.lock ごとの環境で起動する（片付けが来歴のマーカーと記録の規則（cli_venv.py の state_of・open_record・hold・retire_to_trash・remove_trash）を使う）、走っているプロセスのロック（ロックを持つ側が無いまま片付けを入れると、走っているプロセスの環境を消しうる。同じ start.py::main と test_start.py も触る） | 7 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | uv.lock ごとの環境で起動する | uv.lock ごとの環境で起動する: 切り替えの閾値を 80% にする（#2588）、来歴の記録とロックのファイル（#5160）、保存先の見分けと用意（#5160）、取り直しの順序をテストが決める（#5241） | 無し |
| 2 | 走っているプロセスのロック | 走っているプロセスのロック: 切り替えの閾値を 80% にする（#2588）、来歴の記録とロックのファイル（#5160）、保存先の見分けと用意（#5160）、取り直しの順序をテストが決める（#5241） | uv.lock ごとの環境で起動する → 走っているプロセスのロック: hold_running・mark_used_current が名前と記録の規則（cli_venv.py の paths・hold・mark_used）を使う。同じ cli_venv.py と test_start.py も触る |
| 3 | 使われなくなった環境の片付け | 使われなくなった環境の片付け: 切り替えの閾値を 80% にする（#2588）、来歴の記録とロックのファイル（#5160）、保存先の見分けと用意（#5160）、取り直しの順序をテストが決める（#5241） | uv.lock ごとの環境で起動する → 使われなくなった環境の片付け: 片付けが来歴のマーカーと記録の規則（cli_venv.py の state_of・open_record・hold・retire_to_trash・remove_trash）を使う<br>走っているプロセスのロック → 使われなくなった環境の片付け: ロックを持つ側が無いまま片付けを入れると、走っているプロセスの環境を消しうる。同じ start.py::main と test_start.py も触る |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触る既存のファイルの最大は `progress/run.py` の 1,000 行と `progress/gate/entry.py` の 912 行だが、どちらも 1 つの関数に 1 行の呼び出しを足すだけである。構造の上に積む変更は `env.py`（264 行・テスト 9 件）、`start.py`（137 行・テスト 9 件）、`child_command.py`（85 行）で、どれも小さい。同じファイルを触るタスクは最大で 6 つのうち 3 つ（`test_start.py`） |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | 既存のパスを開かずに一時ファイルを作って置き換える処理と、リンクをたどらずに開いて通常のファイルかを確かめる処理 | #4006 の `cli_venv.write_marker`・`cli_venv.open_record` と、#5160 の `identity.write_origin`・`durable._write_format`・`durable_locks.open_lock_file` が同じ形の処理を持つ。`cli_venv.py` は標準ライブラリだけを読む決まり（設計書の決定 2）があるので、まとめる先は `cli_venv.py` の側に限られる |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `bin/ndf` の変更は、すべての NDF のコマンドの起動を通るので、誤るとスプリントの作業そのものが止まる | Task 3 の手動確認を、マージの前に作業場所の `bin/ndf` で行う。手動確認は指定版の uv（`bin/ndf` の `UV_VERSION` の 0.13.7）で行う |
| 1 つ目の単位だけをマージした時点では、走っているプロセスがロックを持たない | 片付けがまだ無いので環境は消されない。片付けを入れる 3 つ目の単位を、ロックを入れる 2 つ目の単位の後に置く |

## 切り戻し手順

- 単位ごとに revert で戻せる。戻した後も、作られた `venv/cli-<hash>` と隣の記録のファイルはキャッシュに残る。戻した `bin/ndf` はそれらを読まないので、動作に影響しない。不要なら手で消す

## 完了の定義

- [ ] 受け入れ条件（4006:1〜4006:7）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 設計書のテスト設計の手動確認の結果と、変更の前と後の `bin/ndf` の 1 回の所要の差（10 ms 以内）を PR に書いた
- [ ] `plugins/ndf/tests/bin`・`plugins/ndf/tests/domains/hooks`・`plugins/ndf/tests/test_child_command.py` のテストが通る
