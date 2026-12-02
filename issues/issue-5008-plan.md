# #5008: worktree の依存物の共有とディスクの空きの下限

受け入れ条件のハッシュ値: #5008=4f126d4e410e

## 関連リンク

- 要求仕様: [issue-5008-requirements.md](./issue-5008-requirements.md)
  - 元の Issue: https://github.com/devbasex/ai-plugins/issues/5008
  - 受け入れ条件は `5008:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-5008-design.md](./issue-5008-design.md)
- 詳細設計書: [issue-5008-design-detail.md](./issue-5008-design-detail.md)。関数の仕様・異常系・単体テストの観点はここにある
- モード: `standard`（worktree の作成とレーンの起動の結果に止まり方が増え、設定のキーも増えるので公開インタフェースが変わり、触るファイルも多いため）

## 修正対象

詳細設計書の「地図」と、設計書の「設計の結果」の触るファイルから引き写す。パスは `plugins/ndf/` からの相対で書き、リポジトリの根のファイルには `（根）` を付ける。`*` は新設である。

| ファイル | 変える中身 |
| --- | --- |
| `src/ndf/core/disk_space.py`* | ファイルシステムごとの空きと下限を求める。下限の設定を読んで確かめる |
| `src/ndf/core/uv_share.py`* | worktree と同じファイルシステムの uv のキャッシュで `uv sync --frozen` を打つ |
| `src/ndf/checks/children.json` | PL1 の `packages` に上の 2 つのモジュールを足す |
| `src/ndf/contracts/limits.py`・`contracts/schemas/limits.schema.json` | 上限の設定のキー `min_gib`・`max_gib` |
| `contracts/limits/worktree.disk-floor.json`*・`contracts/limits/worktree.uv-share.json`* | 空きの下限の既定（割合・最小・最大）と `uv sync` の時間の上限 |
| `contracts/schemas/ndf-settings/worktree.schema.json`・`contracts/domains/ndf-files.json`・`contracts/domains/locations.json` | 設定 `disk.free_floor_gib`・`deps.uv_sync_args`、メインディレクトリから読むキー、保存先 `uv-cache` |
| `src/ndf/domains/worktree/create.py`・`cli.py` | 作る前に空きを確かめ、作った後に依存物を共有する。結果の `items`・`warnings` |
| `contracts/schemas/io/worktree.result.schema.json`・`contracts/causes/infra_wait.json` | 結果の `kind: disk`・`kind: uv_share`、停止理由 `infra_wait` の意味 |
| `src/ndf/domains/crossrefactor/workspace.py` | 作業場所を新しく作るときの空き、`work` への共有、マージ済みの作業場所の片付け |
| `src/ndf/domains/crossrefactor/local_gate.py` | 検証用の作業場所への共有 |
| `src/ndf/domains/crossrefactor/cli.py` | `ndf refactor release --merged`、空きの止まりの停止理由 |
| `contracts/schemas/io/refactor.args.schema.json`・`refactor.result.schema.json`・`contracts/templates/merged.json` | `--merged` の引数と結果、工程「クリーンアップ」のステップ |
| `src/ndf/progress/lane/machine.py` | 待ちの理由 `disk` と待ちの結果の形 |
| `src/ndf/progress/plan/run.py`・`run_acts.py`・`run_decide.py` | 行を始める起動の前の空き、`disk_low` を開く・閉じる |
| `docs/contracts/commands.md`・`files.md`・`ndf-settings.md` | コマンド・保存先・設定の仕様 |
| `skills/worktree/SKILL.md`・`skills/worktree/references/ndf-settings.md`・`skills/merged/SKILL.md`・`skills/cross-refactoring/SKILL.md`・`skills/cross-refactoring/docs/01-state-and-propose.md`・`skills/development-workflow/references/parallel.md` | 手順書 |
| `.ndf/worktree.json`（根）・`docs/glossary/glossary.json`（根）・`docs/glossary.md`（根） | このリポジトリの `deps.uv_sync_args`、用語 |
| `tests/core/test_disk_space.py`*・`tests/core/test_uv_share.py`* と既存のテスト 6 つ | 詳細設計書の「単体テストの観点」 |

## タスク分解

変更の種類は機能追加なので、最初のタスクで今の振る舞いを縛る退行テストを置く。各タスクの「進め方」は、断りが無ければ失敗するテスト → 通す最小実装 → 整理である。

### Task 1: 今の worktree の作成とレーンの起動を退行テストで縛る

- **対象ファイル:** `tests/domains/worktree/test_worktree_git.py`、`tests/progress/test_plan_run.py`、`tests/domains/crossrefactor/test_refactor_cli.py`
- **変更内容:** 次の 3 つを、足りない分だけテストに足す。worktree の作成の結果（`status`・`items`・`warnings` の今のキー）、行を始める起動が `machine.admitted` を通ること、`ndf refactor release --pr` の今の結果である。既にテストがあれば足さない
- **満たす受け入れ条件:** 5008:14
- **進め方:** 今の振る舞いを縛るテストなので、書いた時点で通る。後のタスクで空きの確認を足しても通り続けることを確かめる

### Task 2: 空きの確認の部品と下限の設定を置く

- **対象ファイル:** `src/ndf/core/disk_space.py`、`tests/core/test_disk_space.py`、`src/ndf/contracts/limits.py`、`contracts/schemas/limits.schema.json`、`contracts/limits/worktree.disk-floor.json`、`contracts/schemas/ndf-settings/worktree.schema.json`、`contracts/domains/ndf-files.json`、`src/ndf/checks/children.json`、`docs/contracts/ndf-settings.md`、`docs/glossary/glossary.json`（根）、`docs/glossary.md`（根）
- **変更内容:** 詳細設計書の「空きの確認」の `Reading`・`Checked`・`FloorInvalid`・`worktree_setting`・`configured_floor`・`floor_gib`・`check`・`store_dir`・`summary`・`items` を作る。設定の `disk` と上限の設定 `worktree.disk-floor` を置き、PL1 に `ndf.core.disk_space` を足す。用語集に「空きの下限」を足す
- **満たす受け入れ条件:** 5008:16、5008:17
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。性能の観点（3 つのディレクトリの確認が 1 回 0.1 秒以内）もこのテストで縛る

### Task 3: 依存物の共有の部品を置く

- **対象ファイル:** `src/ndf/core/uv_share.py`、`tests/core/test_uv_share.py`、`contracts/limits/worktree.uv-share.json`、`contracts/domains/locations.json`、`contracts/schemas/ndf-settings/worktree.schema.json`、`src/ndf/checks/children.json`、`.ndf/worktree.json`（根）、`docs/contracts/ndf-settings.md`、`docs/contracts/files.md`
- **変更内容:** 詳細設計書の「依存物の共有」の `Shared`・`share`・`sync_args`・`choose_cache` を作る。設定 `deps.uv_sync_args`、保存先 `uv-cache`、上限の設定 `worktree.uv-share` を置き、PL1 に `ndf.core.uv_share` を足す。このリポジトリの `.ndf/worktree.json` に `deps.uv_sync_args: ["--all-extras"]` を書く
- **満たす受け入れ条件:** 5008:1、5008:2、5008:3、5008:4
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。`uv` の子のプロセスは `run` を差し替えて、打つコマンドと環境変数を確かめる

### Task 4: worktree の作成で空きを確かめ、依存物を共有する

- **対象ファイル:** `src/ndf/domains/worktree/create.py`、`src/ndf/domains/worktree/cli.py`、`contracts/schemas/io/worktree.result.schema.json`、`contracts/causes/infra_wait.json`、`tests/domains/worktree/test_worktree_git.py`、`skills/worktree/SKILL.md`、`skills/worktree/references/ndf-settings.md`、`docs/contracts/commands.md`
- **変更内容:** 詳細設計書の「worktree の作成」の `CreateError.__init__`・`Created`・`_check_disk`・`create`・`_create` を変える。下回れば `git worktree add` を打たずに `infra_wait` で止め、設定の誤りは `invalid` で止め、共有の失敗は警告にして成功で返す。手順書に依存物の共有と空きの下限を書く
- **満たす受け入れ条件:** 5008:1、5008:10、5008:12、5008:13、5008:14、5008:17
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。`disk_space.check` と `uv_share.share` を差し替えて確かめる

### Task 5: cross-refactoring の作業場所を新しく作るときに空きを確かめ、依存物を共有する

- **対象ファイル:** `src/ndf/domains/crossrefactor/workspace.py`、`src/ndf/domains/crossrefactor/local_gate.py`、`src/ndf/domains/crossrefactor/cli.py`、`tests/domains/crossrefactor/test_refactor_cli.py`、`tests/domains/crossrefactor/test_local_gate.py`
- **変更内容:** 詳細設計書の `DiskLow`・`_add`・`prepare`・`verify_tree` と、`cli.py` の `STOP_KINDS` の 2 行を変える。作業場所が無いときだけ空きを確かめ、`work` と検証用の作業場所にだけ共有を打つ。再開では確かめも共有もしない
- **満たす受け入れ条件:** 5008:1、5008:10、5008:12
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 6: マージ済みの作業場所を `--force` を使わずに外す部品を作る

- **対象ファイル:** `src/ndf/domains/crossrefactor/workspace.py`、`tests/domains/crossrefactor/test_refactor_cli.py`
- **変更内容:** 詳細設計書の `Kept`・`merged_roots`・`removable_lock`・`release_merged` を作る。今の保存先と前のバージョンの保存先（`.worktrees/.ndf/`）の両方から作業場所を集め、その PR の NDF の lock だけを外し、変更のある worktree と、push していないコミットを持つ worktree は残す
- **満たす受け入れ条件:** 5008:6、5008:7、5008:9
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。一時のリポジトリに作業場所を作って確かめる

### Task 7: `ndf refactor release --merged` を足し、工程「クリーンアップ」から打つ

- **対象ファイル:** `src/ndf/domains/crossrefactor/cli.py`、`contracts/schemas/io/refactor.args.schema.json`、`contracts/schemas/io/refactor.result.schema.json`、`contracts/templates/merged.json`、`tests/domains/crossrefactor/test_refactor_cli.py`、`skills/merged/SKILL.md`、`skills/cross-refactoring/SKILL.md`、`skills/cross-refactoring/docs/01-state-and-propose.md`、`docs/contracts/commands.md`
- **変更内容:** 詳細設計書の `_parser`・`_release`・`_release_merged`・`_log_only`・`_release_held` を変える。PR の状態を 1 回で読み、マージ済みの PR の作業場所だけを外す。工程「クリーンアップ」のプランで `ndf worktree merged` の後に打つ
- **満たす受け入れ条件:** 5008:5、5008:6、5008:7、5008:8、5008:9
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。GitHub は `hub` を渡して差し替える

### Task 8: 行を始めるレーンの起動を、空きが下限を下回れば待たせる

- **対象ファイル:** `src/ndf/progress/lane/machine.py`、`src/ndf/progress/plan/run.py`、`tests/progress/test_lane_machine.py`、`tests/progress/test_plan_run.py`
- **変更内容:** 詳細設計書の「レーンの起動」の `DISK`・`disk_waiting`・`_disk_wait`・`_append_run_log`・`_log_recovery`・`launch_lane` を変える。続きの起動と止める手は確かめずに今と同じに打つ
- **満たす受け入れ条件:** 5008:11、5008:12、5008:14、5008:15、5008:17
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 9: 空きの待ちを `disk_low` で知らせ、空きが戻れば閉じる

- **対象ファイル:** `src/ndf/progress/plan/run_acts.py`、`src/ndf/progress/plan/run_decide.py`、`src/ndf/progress/plan/run.py`、`tests/progress/test_plan_run.py`、`tests/progress/test_plan_run_stall.py`、`skills/development-workflow/references/parallel.md`、`docs/glossary/glossary.json`（根）、`docs/glossary.md`（根）
- **変更内容:** 詳細設計書の「計画の判断」の `DISK_LOW`・`CloseDisk`・`RunState`・`_disk_notice`・`_disk_clear`・`_after_close_disk`・`_after_launch`・`_after_observe`・`_before_end`・`decide`・`NOTICE_FIELDS`・`NOTICE_REASONS`・`write_close_disk`・`close_disk_low` を変える。`parallel.md` に `disk_low` への対処を書き、用語集に `disk_low` を足す
- **満たす受け入れ条件:** 5008:11、5008:13
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 退行テスト | Task 1 | 5008:14 | 120 | 1 | 無し | 1 |  |
| 空きの確認 | Task 2 | 5008:16・5008:17 | 380 | 1 | 無し | 2 |  |
| 依存物の共有 | Task 3 | 5008:1・5008:2・5008:3・5008:4 | 330 | 2 | 空きの確認（共有の部品が設定の読み取り worktree_setting を使い、設定のスキーマ・子の表・設定の仕様書も同じファイルを触る） | 3 |  |
| worktree の作成 | Task 4 | 5008:1・5008:10・5008:12・5008:13・5008:14・5008:17 | 300 | 3 | 空きの確認（作る前に disk_space.check を打つ）、依存物の共有（作った後に uv_share.share を打つ）、退行テスト（同じ test_worktree_git.py に足し、退行テストを先に通しておく） | 5 |  |
| 作業場所の作成 | Task 5 | 5008:1・5008:10・5008:12 | 220 | 3 | 空きの確認（新しい作業場所を作る前に disk_space.check を打つ）、依存物の共有（work と検証用の作業場所に uv_share.share を打つ）、退行テスト（同じ test_refactor_cli.py に足し、退行テストを先に通しておく） | 6 |  |
| 作業場所の片付けの部品 | Task 6 | 5008:6・5008:7・5008:9 | 320 | 4 | 作業場所の作成（同じ workspace.py と test_refactor_cli.py を触る） | 8 |  |
| release --merged | Task 7 | 5008:5・5008:6・5008:7・5008:8・5008:9 | 330 | 5 | 作業場所の片付けの部品（release_merged・merged_roots を呼ぶ）、worktree の作成（同じ docs/contracts/commands.md を触る） | 9 |  |
| レーンの起動 | Task 8 | 5008:11・5008:12・5008:14・5008:15・5008:17 | 220 | 2 | 空きの確認（行を始める起動の前に disk_space.check を打つ）、退行テスト（同じ test_plan_run.py に足し、退行テストを先に通しておく） | 4 |  |
| disk_low | Task 9 | 5008:11・5008:13 | 380 | 3 | レーンの起動（disk_waiting の待ちの結果を読み、同じ run.py と test_plan_run.py を触る）、空きの確認（同じ用語集のファイルを触る） | 7 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 退行テスト、空きの確認 | 退行テスト: 空きの確認、依存物の共有<br>空きの確認: 退行テスト | 無し |
| 2 | 依存物の共有、レーンの起動 | 依存物の共有: 退行テスト、レーンの起動、disk_low<br>レーンの起動: 依存物の共有、worktree の作成、作業場所の作成、作業場所の片付けの部品、release --merged | 空きの確認 → 依存物の共有: 共有の部品が設定の読み取り worktree_setting を使い、設定のスキーマ・子の表・設定の仕様書も同じファイルを触る<br>空きの確認 → レーンの起動: 行を始める起動の前に disk_space.check を打つ<br>退行テスト → レーンの起動: 同じ test_plan_run.py に足し、退行テストを先に通しておく |
| 3 | worktree の作成、作業場所の作成、disk_low | worktree の作成: 作業場所の作成、作業場所の片付けの部品、レーンの起動、disk_low<br>作業場所の作成: worktree の作成、レーンの起動、disk_low<br>disk_low: 依存物の共有、worktree の作成、作業場所の作成、作業場所の片付けの部品、release --merged | 空きの確認 → worktree の作成: 作る前に disk_space.check を打つ<br>依存物の共有 → worktree の作成: 作った後に uv_share.share を打つ<br>退行テスト → worktree の作成: 同じ test_worktree_git.py に足し、退行テストを先に通しておく<br>空きの確認 → 作業場所の作成: 新しい作業場所を作る前に disk_space.check を打つ<br>依存物の共有 → 作業場所の作成: work と検証用の作業場所に uv_share.share を打つ<br>退行テスト → 作業場所の作成: 同じ test_refactor_cli.py に足し、退行テストを先に通しておく<br>レーンの起動 → disk_low: disk_waiting の待ちの結果を読み、同じ run.py と test_plan_run.py を触る<br>空きの確認 → disk_low: 同じ用語集のファイルを触る |
| 4 | 作業場所の片付けの部品 | 作業場所の片付けの部品: worktree の作成、レーンの起動、disk_low | 作業場所の作成 → 作業場所の片付けの部品: 同じ workspace.py と test_refactor_cli.py を触る |
| 5 | release --merged | release --merged: レーンの起動、disk_low | 作業場所の片付けの部品 → release --merged: release_merged・merged_roots を呼ぶ<br>worktree の作成 → release --merged: 同じ docs/contracts/commands.md を触る |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触る既存のファイルで最も大きいのは `progress/plan/run.py` の 991 行と `run_decide.py` の 972 行で、どちらも 3,000 行に届かない。9 タスクのうち同じファイルを触るのは最大 3 つ（`run.py` を Task 8・9、`test_plan_run.py` を Task 1・8・9）で、割合は 33% である。テストは `test_plan_run.py` が 60 件、`test_lane_machine.py` が 31 件、`test_worktree_git.py` が 26 件、`test_local_gate.py` が 31 件ある。`test_refactor_cli.py` は 8 件と薄いが、Task 1 で今の振る舞いを先に縛る |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `workspace.py` と `crossrefactor/cli.py`（Task 5・6・7 が触る）、`run.py`（Task 8・9 が触る） | 単位をまたいで同じファイルに関数が増える。`_append_run_log` と `_log_recovery`、`_log_only` と `_release_held` のような切り出しの重複が単位をまたいで残っていないかを見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `uv sync` がネットワークを使い、worktree の作成が遅くなる | 時間の上限（`worktree.uv-share` の 600 秒）で打ち切り、警告にして成功で返す（設計書の決定 3） |
| `--merged` が利用者の作業の残る worktree を消す | `--force` を使わず、その PR の NDF の lock だけを外す。変更のある worktree は残して理由を返す（設計書の決定 5） |
| 空きの待ちが続き、計画が完了しない | `_before_end` で `disk_low` を閉じてから完了する。閉じる条件を消すと落ちるテストを置く（Task 9） |

## 切り戻し手順

- 各単位は単独で revert できる。ステートマシンの DB の移行は無い
- `--merged` で外した作業場所は戻せない。外すのはマージ済みの PR の作業場所だけで、変更のある worktree は残す

## 完了の定義

- [ ] 受け入れ条件 5008:1〜5008:17 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] 変えたテストのパスで `uv run --frozen --project . --all-extras pytest <パス> -q -n 4` が通る
- [ ] `bash scripts/check-lint.sh` と `python3 scripts/check-ndf-contracts.py` が通る
- [ ] リリース後の確認の計画（受け入れ条件 1・7）を、リリースの後にこの環境で確かめる
