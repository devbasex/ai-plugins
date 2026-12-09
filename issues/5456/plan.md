# worktree のテスト環境: DB とキャッシュを 1 組だけ動かし、worktree ごとの接頭辞で分けるの実装計画（#5456）

受け入れ条件のハッシュ値: #5456=85c152cb9c5d

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)（元の Issue: https://github.com/devbasex/ai-plugins/issues/5456 ）
- 設計書: [design.md](./design.md)、詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`（機能追加で、公開インタフェース（`.ndf/worktree.json` の `testenv` とテストへ渡す環境変数）が変わるため、設計書と実装計画を省かない）

## 修正対象

詳細設計書の「モジュールマップ」と、構成要素ごとの関数の仕様から引き写す。関数を持たない手順書 3 本と生成する契約の文書 2 本は、設計書の「設計の結果」の触るファイルから引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/worktree/testenv_store.py`（新設） | `Store`・`StoreError` と、`parse`・`_file_args`・`start_store`・`stopped_services`・`strays`・`ensure_running`・`drop_prefix`（詳細設計書の「testenv_store」） |
| `plugins/ndf/src/ndf/domains/worktree/testenv_decide.py` | `store_prefix` を新設し、`compose_values` のキーを定数 `SHARED_NETWORK_ENV` に置き換える |
| `plugins/ndf/src/ndf/domains/worktree/testenv.py` | `shared_store`・`_check_store`・`_discarding`・`_prefix_to_drop`・`_drop_data` を新設し、`assign`・`compose_values`・`up`・`test_values`・`run_test`・`_down_args`・`down`・`_reclaim_one`・`reclaim` を変える |
| `plugins/ndf/src/ndf/domains/worktree/cli_env.py` | `_te_store_up` を新設し、`_te_env`・`run_testenv`・`TESTENV`・`TESTENV_HANDLERS` を変える |
| `plugins/ndf/src/ndf/domains/worktree/merged.py` | `after_merge` で `testenv.reclaim` の `TestenvError` を受け、回収しなかったことを `kept` の 1 件にする |
| `plugins/ndf/src/ndf/domains/worktree/ndf_settings.py` | `_strip_local_testenv` と `LOCAL_TESTENV_EXCLUDED` を新設し、`_local_overrides` を変える |
| `plugins/ndf/contracts/schemas/ndf-settings/worktree.schema.json` | `testenv.shared_store` の形を足す |
| `plugins/ndf/skills/worktree/schemas/registry.schema.json` | 割り当て表の行の `store_prefix` の形を足す |
| `plugins/ndf/skills/worktree/references/test-execution.md` | 分離の範囲を決める図に共用のモードを足し、利用先が直すこと（接頭辞の受け取り・`--no-deps`・テンプレートの DB の名前・`drop_command` の見本）を書く |
| `plugins/ndf/skills/worktree/references/ndf-settings.md` | 個人設定から `shared_store` と `expose` を除くことを書く |
| `plugins/ndf/skills/merged/SKILL.md` | 回収の結果（`swept` が `true` の行）の説明に、設定の誤りで回収しなかった場合と、接頭辞のデータを消せなかった場合（どちらも `kept`）を足す |
| `plugins/ndf/docs/contracts/ndf-settings.md`・`plugins/ndf/docs/contracts/commands.md` | `ndf check --write-spec` で作り直す（手で直さない） |
| `plugins/ndf/tests/domains/worktree/test_worktree_store.py`（新設）・`test_worktree_envs.py`・`test_worktree_env_decide.py`・`test_worktree_cli.py`・`test_worktree_merged.py` | 詳細設計書の各節の「単体テストの観点」と、設計書の「テスト設計」の行 |

## タスク分解

分け方と順番の理由: 機能追加なので、最初に今の振る舞い（共用のモードを設定しないリポジトリ）を縛る退行テストを置く（Task 1）。以降は詳細設計書の依存の向き（`cli_env` → `testenv` → `testenv_store` → `testenv_decide`）の下から順に作る。部品（接頭辞・設定の検査・起動と生死の確認と消すコマンド）を先に置き、`testenv` がそれを使う側へ切り替わる。`testenv` の変更は、行に接頭辞を書く（Task 5）→ 確かめる（Task 6）→ 消す（Task 7）の順にする。消す処理は Task 5 が割り当て表の行に書いた `store_prefix` を読むためである。個人設定の除外（Task 8）はほかのタスクに依存しないが、手順書（Task 9）と同じ決定 8 を扱うので最後の単位にまとめる。

### Task 1: 共用のモードを設定しないときの振る舞いを縛る退行テスト

- **対象ファイル:** `plugins/ndf/tests/domains/worktree/test_worktree_envs.py`、`plugins/ndf/tests/domains/worktree/test_worktree_cli.py`
- **変更内容:** `shared_store` を書かない設定で、`env`・`up`・`test`・`down`・回収の出力と docker への呼び出しが今と同じであることを縛る。今のテスト（`tests/domains/worktree` の `testenv or env` で 205 件）で縛れていない分だけを足す。少なくとも次の 3 つを確かめる: `down` と回収で `sh -c` が打たれない・`env` の出力に `store_prefix` が現れない・`test` の環境変数に接頭辞が入らない
- **満たす受け入れ条件:** 8
- **進め方:** 今のコードで通るテストを書く（退行の基準なので失敗から始めない）。以降のタスクの後も通り続けることで、条件 8 を確かめる

### Task 2: 環境名からデータの接頭辞を作り、割り当て表の行の形に足す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/worktree/testenv_decide.py`、`plugins/ndf/skills/worktree/schemas/registry.schema.json`、`plugins/ndf/tests/domains/worktree/test_worktree_env_decide.py`
- **変更内容:** `store_prefix(environment)` と定数 `STORE_PREFIX_HEAD`・`STORE_PREFIX_DIGEST`・`SHARED_NETWORK_ENV` を足す。`compose_values` のキーは `SHARED_NETWORK_ENV` に置き換える。`registry.schema.json` の行に `store_prefix`（`^wt[0-9a-f]{12}$`）を足す
- **満たす受け入れ条件:** 無し（条件 2・3 の土台。I2 を縛る）
- **進め方:** 同じ環境名から同じ値・違う環境名から違う値・空文字と 40 文字でも 14 文字、のテストを先に書いて落とし、実装で通す

### Task 3: 共用のストアの設定を読んで検査する

- **対象ファイル:** `plugins/ndf/src/ndf/domains/worktree/testenv_store.py`（新設）、`plugins/ndf/contracts/schemas/ndf-settings/worktree.schema.json`、`plugins/ndf/tests/domains/worktree/test_worktree_store.py`（新設）
- **変更内容:** `Store`・`StoreError`・定数（`KEY`・`PREFIX_ENV`・`PROJECT_ENV`・`STORE_UP`・`_ENV_NAME`）と、`parse`・`_file_args` を置く。誤りが 2 つ以上あれば 1 つの `StoreError` に並べる。`worktree.schema.json` に `testenv.shared_store` を足す
- **満たす受け入れ条件:** 無し（I6 を縛る）
- **進め方:** 詳細設計書の `parse`・`_file_args` の単体テストの観点を先に書いて落とし、実装で通す。観点は `<リポジトリ>-wt-` で始まる `project`・`1X` の `prefix_env`・symlink・`../x.yml` などである

### Task 4: 共用のストアを起動し、生死を確かめ、接頭辞のデータを消すコマンドを打つ

- **対象ファイル:** `plugins/ndf/src/ndf/domains/worktree/testenv_store.py`、`plugins/ndf/src/ndf/domains/worktree/container.py`（`Shell.services`）、`plugins/ndf/src/ndf/domains/worktree/cli_env.py`（`_te_store_up`・`run_testenv`・`TESTENV`・`TESTENV_HANDLERS`）、`plugins/ndf/tests/domains/worktree/test_worktree_store.py`、`plugins/ndf/tests/domains/worktree/test_worktree_cli.py`
- **変更内容:** `start_store`・`stopped_services`・`strays`・`ensure_running`・`drop_prefix` を足す。`container.Shell` に、プロジェクトの動いているサービスの名前を 1 回の `docker ps` で返す `services` を足し、`stopped_services`・`strays` はこれをプロジェクトごとに 1 回呼ぶ。`cli_env` にアクション `store-up` を足し、`run_testenv` が `StoreError` も `precondition` にする。`drop_prefix` の失敗の文には `drop_command` の文字列と標準エラーを載せない
- **満たす受け入れ条件:** 無し（条件 7 の案内の文と、I1・I4 の部品）
- **進め方:** `container.Shell` を差し替えたテストで、docker へ渡る引数・作業ディレクトリ・環境変数を先に縛ってから実装する。`stopped_services`・`strays` は `docker ps` の失敗を空として扱う（決定 11）

### Task 5: 割り当てでデータの接頭辞を決め、テストと compose へ渡す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/worktree/testenv.py`（`shared_store`・`assign`・`compose_values`・`test_values`）、`plugins/ndf/src/ndf/domains/worktree/cli_env.py`（`_te_env`）、`plugins/ndf/tests/domains/worktree/test_worktree_envs.py`、`plugins/ndf/tests/domains/worktree/test_worktree_cli.py`
- **変更内容:** `shared_store` を新設し、`assign` が共用のモードで行に `store_prefix` を書く（設定の前に取った未解放の行にも書き足す。決定 10）。`compose_values` が `NDF_STORE_PREFIX` を、`test_values` が設定の `prefix_env` で接頭辞を渡す。`_te_env` の `items` と `metrics` に `store_prefix` を載せる
- **満たす受け入れ条件:** 2、3
- **進め方:** 2 つの worktree で違う値・同じ worktree の 2 回で同じ値・設定の誤りで行を作らない、のテストを先に書いて落とし、実装で通す

### Task 6: テストと起動の前に、共用のストアが動いているかを確かめる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/worktree/testenv.py`（`_check_store`・`up`・`run_test`）、`plugins/ndf/tests/domains/worktree/test_worktree_envs.py`
- **変更内容:** `_check_store` を新設し、`up` は compose の前に、`run_test` はテストのコマンドの前に呼ぶ。止まっていれば起動せずに `TestenvError` を返す
- **満たす受け入れ条件:** 1、7
- **進め方:** 次のテストを先に書いて落とす。
  - 3 つの worktree の `test` で、共用のストアのプロジェクトへ渡る docker の引数が `ps` だけである（条件 1・I4）
  - 止まっていれば、テストのコマンドを起動せずに案内の文が出る（条件 7）
  - worktree のプロジェクトで `mysql` が動いていれば止まる（I1）

  条件 1 のコンテナの数そのものは、マージ前の手動確認（要求仕様の「検証手段」）で見る

### Task 7: 破棄・worktree を外すとき・回収で、その接頭辞の DB とキーだけを消す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/worktree/testenv.py`（`_discarding`・`_prefix_to_drop`・`_drop_data`・`_down_args`・`down`・`_reclaim_one`・`reclaim`）、`plugins/ndf/src/ndf/domains/worktree/merged.py`（`after_merge`）、`plugins/ndf/tests/domains/worktree/test_worktree_envs.py`、`plugins/ndf/tests/domains/worktree/test_worktree_merged.py`
- **変更内容:** 消す条件・消す接頭辞の判定（I3）・消す処理を 1 つずつの関数にし、`down` と `_reclaim_one` の両方から呼ぶ（決定 7）。消せなければ `down` は解放せず、回収は `kept` を返す（I5）。`_drop_data` は判定の直前に割り当て表を読み直し、同じ回収で解放した行を未解放と数えない。`reclaim` は先頭で設定を確かめ、誤りがあれば `TestenvError` を投げる。マージの後の片付け（`merged.after_merge`）はそれを受け、回収しなかったことを `kept` の 1 件にする
- **満たす受け入れ条件:** 4、5、6
- **進め方:** 次のテストを先に書いて落とす。
  - その worktree の接頭辞でだけ `drop_command` が 1 回打たれる
  - NONE の行でも打たれる
  - `down --volumes` で、共用のプロジェクト名が docker の引数に現れない
  - `drop_command` の失敗で行が残る
  - worktree の消えた同じ接頭辞の 2 行を、1 回の回収で両方解放し、`drop_command` を 1 回打つ
  - `after_merge` で回収が設定の誤りを投げても、片付けの記録が返り、`kept` の 1 件が載る

### Task 8: 個人設定の testenv から shared_store と expose を除く

- **対象ファイル:** `plugins/ndf/src/ndf/domains/worktree/ndf_settings.py`（`_strip_local_testenv`・`_local_overrides`・`LOCAL_TESTENV_EXCLUDED`）、`plugins/ndf/tests/domains/worktree/test_worktree_envs.py`
- **変更内容:** 個人設定の `testenv` から 2 つの項目を除いて重ね、除いた項目を `local_ignored` に載せる。除いて空になれば重ねない（決定 8）
- **満たす受け入れ条件:** 無し（決定 8 を縛る）
- **進め方:** 個人設定の 2 つの項目が重ねた後の設定に現れないテストを先に書いて落とす

### Task 9: 手順書に共用のモードを書き、生成する契約の文書を作り直す

- **対象ファイル:** `plugins/ndf/skills/worktree/references/test-execution.md`、`plugins/ndf/skills/worktree/references/ndf-settings.md`、`plugins/ndf/skills/merged/SKILL.md`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/docs/contracts/commands.md`
- **変更内容:** 設計書の構成要素の表の「手順書」の行のとおり書く。回収の結果の表と `merged/SKILL.md` の結果の説明には、回収しなかった 2 つの場合（設定の誤り・接頭辞のデータを消せなかった）を足す。`drop_command` の見本は、消す対象が無くても 0 で終わり（`DROP DATABASE IF EXISTS`・`UNLINK`）、`LIKE` で `_` をエスケープする形にする。生成する契約の文書は `ndf check --write-spec` で作り直す
- **満たす受け入れ条件:** 無し
- **進め方:** テスト駆動にしない（文書の変更で、`.md` の文言を照合するテストは書かない決まりのため）。書いたコマンドは実行して確かめ、`ndf check` が通ることを見る

## レビューの単位

分け方の理由: 見込みの差分は合わせて約 1,560 行で、1,000 行を超える。そこで、詳細設計書の依存の向き（部品を作る → 使う側を切り替える）で 5 つの単位に分ける。退行テスト（Task 1）は、最初の単位に入れて以降のすべての単位の前に置く。`testenv_store.py` の設定の検査（Task 3）と起動・生死の確認・消すコマンド（Task 4）は、合わせると約 600 行になるので分ける。`testenv.py` の変更は、接頭辞を渡して確かめる単位（Task 5・6）と消す単位（Task 7）に分ける。消す処理は前の単位が割り当て表の行に書く `store_prefix` を読むので、この順にする。どの単位も `test_worktree_envs.py` を触るので、全体は直列に流れる。生成する契約の文書（`plugins/ndf/docs/contracts/ndf-settings.md`・`commands.md`）は、行数に数えない。`ndf check --write-spec` で作り直すためである。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 接頭辞と設定の検査 | Task 1・2・3 | 5456:8 | 350 | 1 | 無し | 1 |  |
| 共用のストアの起動と生死の確認 | Task 4 | 無し | 380 | 2 | 接頭辞と設定の検査（起動・生死の確認・消すコマンドが、前の単位の parse が返す Store を受け、同じ新設の testenv_store.py と test_worktree_store.py に足す） | 2 |  |
| 接頭辞を渡して生死を確かめる | Task 5・6 | 5456:1・5456:2・5456:3・5456:7 | 360 | 3 | 接頭辞と設定の検査（assign が store_prefix と testenv_store.parse を使い、退行テストと同じ test_worktree_envs.py に足す）、共用のストアの起動と生死の確認（_check_store が testenv_store.ensure_running を呼ぶ） | 3 |  |
| 破棄と回収で接頭辞を消す | Task 7 | 5456:4・5456:5・5456:6 | 300 | 4 | 接頭辞を渡して生死を確かめる（消す処理が、assign が割り当て表の行に書いた store_prefix と shared_store を読み、同じ test_worktree_envs.py に足す） | 4 |  |
| 個人設定の除外と手順書 | Task 8・9 | 無し | 170 | 5 | 破棄と回収で接頭辞を消す（手順書が store-up・接頭辞の受け取り・drop_command の振る舞いを書き、同じ test_worktree_envs.py に足す） | 5 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 接頭辞と設定の検査 | 接頭辞と設定の検査: 無し | 無し |
| 2 | 共用のストアの起動と生死の確認 | 共用のストアの起動と生死の確認: 無し | 接頭辞と設定の検査 → 共用のストアの起動と生死の確認: 起動・生死の確認・消すコマンドが、前の単位の parse が返す Store を受け、同じ新設の testenv_store.py と test_worktree_store.py に足す |
| 3 | 接頭辞を渡して生死を確かめる | 接頭辞を渡して生死を確かめる: 無し | 接頭辞と設定の検査 → 接頭辞を渡して生死を確かめる: assign が store_prefix と testenv_store.parse を使い、退行テストと同じ test_worktree_envs.py に足す<br>共用のストアの起動と生死の確認 → 接頭辞を渡して生死を確かめる: _check_store が testenv_store.ensure_running を呼ぶ |
| 4 | 破棄と回収で接頭辞を消す | 破棄と回収で接頭辞を消す: 無し | 接頭辞を渡して生死を確かめる → 破棄と回収で接頭辞を消す: 消す処理が、assign が割り当て表の行に書いた store_prefix と shared_store を読み、同じ test_worktree_envs.py に足す |
| 5 | 個人設定の除外と手順書 | 個人設定の除外と手順書: 無し | 破棄と回収で接頭辞を消す → 個人設定の除外と手順書: 手順書が store-up・接頭辞の受け取り・drop_command の振る舞いを書き、同じ test_worktree_envs.py に足す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | `testenv.py` は 454 行で、9 タスクのうち 3 つ（Task 5・6・7）が触る。覆うテストは `test_worktree_envs.py` の 56 件。共用のストアの責務は設計で新設の `testenv_store.py` へ分けたので、`testenv.py` に足すのは呼び出しと判定の関数だけになる |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `testenv_store._file_args` と `testenv.compose_file_args`・`testenv._row_files` の定義ファイルのパスの検査、`test_worktree_envs.py` に 4 つの単位が足すテストの準備（共用のモードの設定と差し替えた `container.Shell`） | 前者は詳細設計書の再利用の表で「使えない」とした同じ形の処理で、単位をまたいで並んだ後に共通化できるかを見る。後者は 4 つの単位が同じファイルへ同じ形の準備を足すので重複しやすい |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 消す処理の誤りで、ほかの worktree のデータを消す | テストはすべて `container.Shell` を差し替え、打たれた `drop_command` の回数と接頭辞を縛る（Task 7）。実際の DB を消す確認は、マージ前の手動確認だけで行う |
| 共用のモードの分岐が、設定しないリポジトリの振る舞いを変える | Task 1 の退行テストを最初の単位に置き、以降のどの単位でも通り続けることを確かめる |

## 完了の定義

- [ ] 受け入れ条件（1〜8）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `uv run --frozen --project . --all-extras pytest tests/domains/worktree -q -n 4`（`plugins/ndf` で実行）が通る
- [ ] `ndf check` が通り、生成する契約の文書が `ndf check --write-spec` の出力と一致する
- [ ] 条件 1・4 のマージ前の手動確認（要求仕様の「検証手段」）の結果が記録されている
