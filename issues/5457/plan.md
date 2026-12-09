# テスト環境: 開発コンテナがホストの Docker を使う形でも、作業場所のファイルをテスト環境へ渡せるようにする、の実装計画（#5457）

受け入れ条件のハッシュ値: #5457=902665874d00

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/5457 ）。受け入れ条件は `5457:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [design.md](./design.md)。詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`（設定のキー `testenv.host_paths` と環境変数 `NDF_HOST_PATH_MAP` を足して公開インタフェースが変わり、触るファイルが 13 あるため）

## 修正対象

詳細設計書の「モジュールマップ」の表と、構成要素ごとの関数の仕様から写す。関数ごとの入力・返り・異常系は詳細設計書にあるので、ここには写さない。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/worktree/hostpath_decide.py`（新設） | ホストのパスの判断（純粋な関数）。`parse_setting`・`parse_env`・`by_map`・`parse_mounts`・`by_mounts`・`decide`・`unseen_text`・`map_errors_text` と、型 `Table`・`Mount`・`Decision`、定数 `MAP`・`MOUNT`・`UNSEEN`・`MAP_ENV`・`SETTING` |
| `plugins/ndf/src/ndf/domains/worktree/container.py` | `Shell.own_mounts` を新設する |
| `plugins/ndf/src/ndf/domains/worktree/testenv.py` | `host_decision`・`start` と型 `Started` を新設し、`compose_values`・`compose`・`compose_env`・`up` を変える |
| `plugins/ndf/src/ndf/domains/worktree/cli_env.py` | `_te_up`・`_host_fields`・`_host_notes` を新設し、`_te_env`・`_te_compose_env`・`TESTENV_HANDLERS` の `up` の行を変える |
| `plugins/ndf/contracts/schemas/ndf-settings/worktree.schema.json`・`plugins/ndf/skills/worktree/schemas/worktree.schema.json` | `testenv.host_paths` を足す。2 つは 1 バイトも違わない写しにする |
| `plugins/ndf/skills/worktree/references/test-execution.md`・`ndf-settings.md`、`plugins/ndf/skills/docker-container-access/02-dood-access.md` | 詳細設計書の「手順書」の表のとおり |
| `plugins/ndf/tests/domains/worktree/test_worktree_hostpath_decide.py`（新設）・`test_worktree_envs.py`・`test_worktree_cli.py`、`plugins/ndf/tests/support/worktree_fakes.py` | 詳細設計書の「単体テストの観点」と設計書の「テスト設計」の行。`worktree_fakes.py` に `mounts_output` を新設する |

見込みの行数は追加と削除の和である。工程が書く `issues/5457/` は数えない。数えるコマンドは次のとおりである。

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude,glob)issues/[0-9]*/**'
```

## タスク分解

分け方と順番の理由: 種類は機能追加なので、最初に今の振る舞いを縛る退行テスト（自分のコンテナを引けない環境で、`up`・`env`・`compose-env` の出力が今と同じ）を置く。続きは詳細設計書の依存の向き（`cli_env` → `testenv` → `hostpath_decide`・`container`）を下から積む。判断の関数（Task 2）とマウントの読み取り（Task 3）は互いに依らないので、どちらを先にしてもよい。値の組み立てと `up` の止め方（Task 4）は両方を使い、出力（Task 5）は Task 4 の `start` と `host_decision` を使う。設定のスキーマは、`host_decision` が設定 `testenv.host_paths` を読むので Task 4 に入れる。手順書は最後に置き、書いた打ち方と出力の項目が実装と合うことを確かめる（受け入れ条件 6）。

### Task 1: 自分のコンテナを引けない環境の出力が今と同じことを縛る退行テスト

- **対象ファイル:** `plugins/ndf/tests/domains/worktree/test_worktree_cli.py`
- **変更内容:** 退行テストを足す。環境は、差し替えた実行系が `container inspect` に答えない環境（ホストで直接動く環境と同じ）である。縛るのは次の 2 つである
  - `testenv up` の `metrics` と `env`・`compose-env` の出力に、`host_worktree`・`host_basis` が載らない
  - `NDF_WORKTREE` が作業場所のパスのままである

  compose へ渡す値は、既存の `test_without_shared_store_up_test_down_keep_todays_calls`（`test_worktree_envs.py`）がすでに縛っている
- **満たす受け入れ条件:** 5457:5
- **進め方:** 今の実装で通るテストを書いてコミットする。Task 4・5 の後も通り続けることで退行を縛る

### Task 2: 対応表とマウントの一覧から、作業場所のホストのパスと根拠を決める

- **対象ファイル:** `plugins/ndf/src/ndf/domains/worktree/hostpath_decide.py`（新設）・`plugins/ndf/tests/domains/worktree/test_worktree_hostpath_decide.py`（新設）
- **変更内容:** 詳細設計書の「ホストのパスの判断」の関数・型・定数を書く。包含の判定は `ndf.testing.testenv.within` を使う
- **満たす受け入れ条件:** 5457:1・5457:3・5457:4
- **進め方:** 詳細設計書の「単体テストの観点」の行ごとに、失敗するテスト → 通す最小の実装 → 整理。`by_map`・`by_mounts` の境界（`/work` は `/work2/a` に当たらない・入れ子のマウントで深いほう・最も深いのが `tmpfs` なら `None`）から始める

### Task 3: 開発コンテナ自身のマウントを Docker に問い合わせる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/worktree/container.py`（`Shell.own_mounts`）・`plugins/ndf/tests/support/worktree_fakes.py`（`mounts_output`）・`plugins/ndf/tests/domains/worktree/test_worktree_envs.py`
- **変更内容:** 詳細設計書の「自分のコンテナのマウントの読み取り」と「テストの補助」のとおりに書く。`own_mounts` のテストは、`Shell` を差し替えた実行系で確かめる既存のテストと同じファイル（`test_worktree_envs.py`）に置く。モジュールマップに `container.py` 専用のテストのファイルが無いためである
- **満たす受け入れ条件:** 5457:1
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは次の 2 つである
  - 差し替えた実行系へ `container inspect --format {{json .Mounts}} <ホスト名>` が届き、出力を返す
  - 終了コード 1 で `None` を返す
  - 同じ `Shell` で 2 回呼んでも、`container inspect` は 1 回だけ届く

### Task 4: 判断を `NDF_WORKTREE` へ入れ、`up` で見えない場所と対応表の誤りを止める

- **対象ファイル:** `plugins/ndf/src/ndf/domains/worktree/testenv.py`・`plugins/ndf/contracts/schemas/ndf-settings/worktree.schema.json`・`plugins/ndf/skills/worktree/schemas/worktree.schema.json`・`plugins/ndf/tests/domains/worktree/test_worktree_envs.py`
- **変更内容:** 詳細設計書の「テスト環境の値の組み立て」「テスト環境の起動」「設定のスキーマ」のとおりに書く。`compose_values` の戻り値と `up` の戻り値の型は変えない
- **満たす受け入れ条件:** 5457:1・5457:3・5457:4・5457:5
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは次の 6 つである
  - 差し替えたマウントで、`docker compose up` の環境の `NDF_WORKTREE` がホストのパスになる
  - 対応表に当たると `container inspect` を打たない
  - 環境変数が設定を丸ごと置き換える
  - 見えない場所と対応表の誤りで `TestenvError` が出て、compose の呼び出しと割り当て表の行が 0 件になる
  - 同じ状態で、`down` と `reclaim` は止まらずスロットを解放する
  - 作業場所の違う 2 つの行を `reclaim` と見回り（`testenv_sweep.reap`）で回すと、`container inspect` は 1 回だけ打たれ、それぞれの行の `NDF_WORKTREE` がその行のホストのパスになる

  Task 1 と既存の `test_without_shared_store_up_test_down_keep_todays_calls` が通り続けることも確かめる

### Task 5: `up`・`env`・`compose-env` の出力に、直した前と後のパスと根拠を載せる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/worktree/cli_env.py`・`plugins/ndf/tests/domains/worktree/test_worktree_cli.py`
- **変更内容:** 詳細設計書の「結果の出力」の関数を書く
- **満たす受け入れ条件:** 5457:1・5457:3・5457:4
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは次の 4 つである
  - 直したとき、`up` の `metrics` に 3 つの値が載る
  - 見えない場所で、`up` が `stopped` と 0 以外の終了コードで終わり、`summary` に直し方 2 つが出る
  - 見えない場所で、`env` と `compose-env` は `host_basis` が `unseen` になり、`summary` に「`up` ならここで止まる」が出る
  - 対応表の誤りで、`summary` に読めなかった項目が出る

  設計書の非機能の条件（運用・保守性）の行も、このテストで縛る

### Task 6: 2 つの手順書と設定の手順書に、DooD のときの振る舞いと対応表の渡し方を書く

- **対象ファイル:** `plugins/ndf/skills/worktree/references/test-execution.md`・`plugins/ndf/skills/worktree/references/ndf-settings.md`・`plugins/ndf/skills/docker-container-access/02-dood-access.md`
- **変更内容:** 詳細設計書の「手順書」の表のとおりに書く。`test-execution.md` から、バインド元をデーモンから見たパスにするのはプロジェクトの compose の定義の役目とする段落を消す
- **満たす受け入れ条件:** 5457:6
- **進め方:** 手順書は文言のテストを書かない（`AGENTS.md` の「DON'T」）。書いた対応表の例は、設定と環境変数 `NDF_HOST_PATH_MAP` の 2 つである。それぞれを差し替えた実行系で `ndf worktree testenv env` に渡し、出力の `host_basis` が `map` になることを確かめる。`python3 scripts/check-skill-frontmatter.py` と `ndf check` を通す

## レビューの単位

分け方の理由: 課題が 1 つなので 1 つの単位にした。見込みは合わせて約 900 行で、目安の 400 行を超えるが上限の 1,000 行より少ないので、分けない。依存の向き（判断の部品 → 値の組み立てと起動 → 出力 → 手順書）で分けると、前の単位はどのコマンドからも呼ばれない関数だけになる。そのため、受け入れ条件 1・3・4 をどの単位も単独で満たせない。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DooD のホストのパス | Task 1・2・3・4・5・6 | 5457:1・5457:3・5457:4・5457:5・5457:6 | 900 | 1 | 無し | 1 |  |

単位の外: #5457:2（リリース後、リリース後テスト）

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | DooD のホストのパス | DooD のホストのパス: 無し | 無し |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 既存のファイルへの変更は、どれも関数を足すか、引数を省ける形で足すだけである。触る既存のコードは `testenv.py` 543 行・`cli_env.py` 216 行・`container.py` 94 行で、同じ既存のファイルを触るタスクは 6 つのうち最大 2 つ（`test_worktree_envs.py` は Task 3・4、`test_worktree_cli.py` は Task 1・5）。テストは `test_worktree_envs.py` に 61 個、`test_worktree_cli.py` に 19 個ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `hostpath_decide.parse_mounts` と `testenv._workdirs`（どちらも `container inspect` の出力を読む）、`cli_env._te_up` と既存の `_rc`（結果 JSON の `stopped` の組み立て） | 同じ形の処理が 2 か所に分かれる。単位は 1 つなので単位をまたぐ候補は無く、同じスプリントの中で積んだ重複として渡す |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `testenv.py` を変える別の Pull Request と、`compose_values` でマージの衝突が起きうる（設計書の「影響と危険」） | 触る範囲を `compose_values`・`compose`・`compose_env`・`up` と新設の関数に限る。先にマージされた側に合わせて取り込む |
| 2 つのスキーマの写しが食い違う | Task 4 で両方を同じコミットで変え、`scripts/check-ndf-contracts.py` で確かめる |

## 完了の定義

- [ ] 受け入れ条件（5457:1・5457:3・5457:4・5457:5・5457:6）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 次の 4 つが通る
  - `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/domains/worktree -q`
  - `python3 scripts/check-skill-frontmatter.py`
  - `ndf check`
  - `claude plugin validate .`
- [ ] 受け入れ条件 2 は、リリースの後に DooD の開発コンテナを持つ利用先で、テスト環境のコンテナから作業場所のファイルが見えることを確かめる（要求仕様の「リリース後の確認の計画」）
