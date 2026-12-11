# 並列開発計画: レーンの順序を意味の依存だけで決め、字面の衝突をマージの直前に見つけて解く実装計画（#5629）

受け入れ条件のハッシュ値: #5629=31025ce2d62a

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)
- 設計書: [design.md](./design.md)、詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`（公開インタフェースが変わり、触るファイルが 4 を超えるため、設計書と実装計画を省けない）

## 修正対象

変えるファイルと関数は、詳細設計書の「[モジュールマップ](./design-detail.md#モジュールマップ)」の表と、設計書の「[設計の結果](./design.md#設計の結果)」の触るファイルのとおりである。ここには写さず、タスクごとの対象ファイルと単位のファイル（[plan.units.json](./plan.units.json)）の `files` に、関数の名前まで書く。

モジュールマップと設計の結果に無いファイルを、次のタスクで足す。

| 足すファイル | タスク | 理由 |
| --- | --- | --- |
| `plugins/ndf/tests/progress/conftest.py` | Task 14 | `merge_sync.py` を読む共通のテストの部品がここにある。モジュールを消すと読み込みで落ちる |
| `plugins/ndf/tests/progress/test_sprint_templates.py` | Task 20・23 | マージのプランのテンプレート（`merge.json`・`steps.json`）の既存のテストがここにある。`base-check` の分岐と `ci` の `--base`、流し直しのステップを同じファイルで縛る |
| `plugins/ndf/tests/progress/test_plan_release_ports.py` | Task 21 | `plan/release_ports.py` の既存のテストがここにある。確かめの口（`_Prober`）の引数と分岐を同じファイルで縛る |
| `plugins/ndf/tests/progress/gate/test_gate_release.py` | Task 23 | `gate/release.py` の `_reissue` の既存のテストがここにある。出し直しの受け口（設計書のテスト設計の「出し直しの受け口」の行）を同じファイルで縛る |
| `plugins/ndf/tests/adapters/test_ci_base_check.py` | Task 23 | #5231 が新設する `ci_base_check.py` のテストがここにある。`sync_base` の `--also`（同じリクエストの PR の取り込み）を同じファイルで縛る |
| `plugins/ndf/docs/contracts/exit-codes.md` | Task 22 | 原因 `base_moved` を足すと、`ndf check --write-spec` がこのページを作り直す |

## タスク分解

分け方と順番の理由: 種類は機能追加なので、最初のタスク群は今の振る舞いを縛るテストを先に置ける所から始める。設計書の決定 7 のとおり、変更を 2 つの流れに分ける。

- **触る場所を取り除く流れ（Task 1〜17）**: #5231 を待たずに進められる。詳細設計書の依存の向きに合わせ、次の順にする。欄を先に除くと、まだ残るモジュールが読み込みで落ちる。そのため、消す順はモジュールの読み込みの向き（読む側を先に消す）に従う
  1. 新しい形を足す（after の理由・移行のコマンド・上限の移し替え）
  2. 使う側を切り替える（耐久ワークフローの手・待ち・検査・コマンド）
  3. 使われなくなったモジュールとテストを消す
  4. 型と計画の形から触る場所の欄を除く
- **マージの直前の流れ（Task 18〜24）**: 決定 7 のとおり、#5231 の `merge_check`・`ndf ci base-check`・`ndf ci base-sync` が main に入った後に始める。#5231 は https://github.com/devbasex/ai-plugins/issues/5231 にある。作り直しの規則の形（Task 18）は、旧い形の `merge_files` を読むモジュールを消した後（Task 14・15）に変える

### Task 1: ほかの計画の DB を読む上限を parallel-run.peers へ移す

- **対象ファイル:** `plugins/ndf/contracts/limits/parallel-run.peers.json`（新設）、`plugins/ndf/src/ndf/progress/store.py`（`PEERS`・`_pg_engine`）、`plugins/ndf/src/ndf/progress/lane/machine.py`（`machine_seats`・`_indexed_source`）、`plugins/ndf/tests/progress/test_lane_machine_read_indexed.py`
- **変更内容:** 詳細設計書の「上限の値の移し替え」。`store.py` の `_pg_engine`（PostgreSQL の接続の締め切りを `limits.seconds(TOUCHES)` で読む）も、この Task で `PEERS` を読むように切り替える。切り替えないと、Task 12 で観測の上限のファイルを消した後に、PostgreSQL を使う計画が接続できなくなる。観測の上限のファイルは観測のモジュールが読むので、消すのは Task 12 にする
- **満たす受け入れ条件:** 無し（Task 12 で観測の上限を消すための準備）
- **進め方:** `machine.py` と `_pg_engine` が新しい上限の値を読むことを確かめるテストを先に書く → 移す

### Task 2: after の理由を記録から畳み込み、自動で足した after を待ちから除く

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/types.py`（`LaneSpec`）、`lane/fold.py`（`_default_after`・`_assigned_after`・`_moved_after`・`_inherited_after`・`replaced_rows`・`fold_plan`・`_changed_spec`）、`lane/__init__.py`（`read_view`）、`lane/waits.py`（`waited_after`・`implementation_wait`）、`plugins/ndf/tests/progress/test_lane_fold_dispatch.py`・`test_lane_order.py`
- **変更内容:** 詳細設計書の「計画の規則と待ち」のうち、記録の `after_reasons` の畳み込みと、旧い既定の順序・旧い割り当て・付け替えが足した `after` を待ちから除く部分（決定 8）
- **満たす受け入れ条件:** 6
- **進め方:** 設計書のテスト設計の「決定 8・旧い `after` の境界」「旧い割り当て」「付け替え」「付け替えと人の依存」「版の交代」の行を失敗するテストで書く → 畳み込みと `waited_after` → 整理

### Task 3: after を理由付きで書き、ndf lanes status に理由を出す

- **対象ファイル:** `plan/__init__.py`（`split_after`・`lane_payload`・`_resolved_after`・`change_lanes`・`_lane_changed_drafts`・`_replace_afters`・`_add_drafts`）、`plan/cli_parser.py`（`after_arg`・`_set_parser`）、`plan/cli.py`（`_cmd_set`）、`plan/status_view.py`（`after_items`・`_lane_items`）、`parallel-plan.schema.json`・`lanes.args.schema.json`・`lanes.result.schema.json`・`commands.md`、`tests/progress/test_plan_after_reason.py`（新設）・`test_plan_set.py`・`test_plan_lane_add.py`・`test_plan.py`・`tests/support/plan_decls.py`・`sprint_fixture.py`
- **変更内容:** 詳細設計書の「計画の形」の `after` の部分と「計画のコマンド」のうち、理由付きの `after` を受けて記録し、`ndf lanes status` に出す部分。付け替えの理由の引き継ぎと、付け替えの `lane_added` に書く `moved_from`・`auto_after` を含む。この Task では旧い形を断らない。スキーマの `after` の要素は、文字列と `{ref, reason}` のどちらも受ける。`--after` も `<先>` と `<先>=<理由>` のどちらも受ける。文字列の `after` と `=` の無い `--after` は、旧い記録と同じく理由の無い参照（`reason: null`）として記録する。旧い形を断る変更（I3 の強制）は、移行のコマンド（Task 4）と同じ版で使えるよう、Task 16 で行う。テストの部品の計画を、理由付きの `after` へ書き直す
- **満たす受け入れ条件:** 5
- **進め方:** 設計書のテスト設計の「受け入れ条件 5」の行を失敗するテストで書く → スキーマ・`split_after`・`after_arg`・`after_items` → 整理

### Task 4: 旧い形の計画を新しい形へ移す ndf lanes migrate を足し、旧い形を断る文に出す

- **対象ファイル:** `plan/cli.py`（`migrate_docs`・`_cmd_migrate`・`_write_outputs`）、`plan/cli_parser.py`（`_migrate_parser`）、`plan/files.py`（`_checked`）、`lanes.args.schema.json`・`lanes.result.schema.json`・`commands.md`、`tests/progress/test_plan_migrate.py`（新設）
- **変更内容:** 詳細設計書の「移行のコマンド」のうち計画の移行（決定 9）。設定の移行は Task 18 で行う
- **満たす受け入れ条件:** 無し（決定 9）
- **進め方:** 設計書のテスト設計の「決定 9・計画」の行を失敗するテストで書く → `migrate_docs`（純粋な変換）→ `_write_outputs` → 整理

### Task 5: 耐久ワークフローから触る場所の観測の手を外し、旧い重なりの知らせを閉じる

- **対象ファイル:** `plan/run.py`（`observe_touches`・`_touches_due`・`_after_touches`・`_touch_moves`・`retire_overlaps`）、`plan/run_decide.py`（`Touches`・`Retire`・`_overlaps_to_retire`・`_after_retire`・`decide`）、`plan/run_state.py`（`RunState`）、`plan/run_snapshot.py`（`with_progress`）、`plan/run_acts.py`、`tests/progress/test_plan_touches.py`・`test_plan_progress_events.py`・`test_run_hold.py`
- **変更内容:** 詳細設計書の「耐久ワークフロー」のうち観測の手と旧い知らせを閉じる手（決定 1・8、I7）。`test_plan_touches.py` は、外した手を通して確かめるテストだけを消す。残りは Task 11 で消す
- **満たす受け入れ条件:** 1・11
- **進め方:** 設計書のテスト設計の「受け入れ条件 1」「受け入れ条件 11」「I7」の行を失敗するテストで書く → 手を外し `Retire` を足す → 整理

### Task 6: 耐久ワークフローから順序・外す・比較から外すの手を外し、割り当てで after を書かない

- **対象ファイル:** `plan/run.py`（`order_overlap`・`lift_order`・`write_release`・`write_assign`・`_after_release`）、`plan/run_decide.py`（`Order`・`Lift`・`Release`・`_orders`・`_after_order`・`_lifts`・`_after_lift`・`with_lifts`・`decide`）、`plan/run_merged.py`、`tests/progress/test_plan_run_order.py`・`test_plan_assign.py`・`test_plan_run_release.py`
- **変更内容:** 詳細設計書の「耐久ワークフロー」のうち順序の手と割り当て（決定 1・3、I4）。`test_plan_run_order.py` は、外した手を通して確かめるテストだけを消す。残りは Task 13 で消す
- **満たす受け入れ条件:** 4
- **進め方:** 設計書のテスト設計の「受け入れ条件 4・I4」の行を失敗するテストで書く → 手を外す → 整理

### Task 7: 外のオーガナイザーのレーンから touches と重なりの知らせを除く

- **対象ファイル:** `plan/external.py`（`lane_values`・`lane_overlaps`）、`gate/lane_notice.py`（`_put_lane_and_notices`）、`contracts/domains/ndf-files.json`、`skills/development-workflow/references/parallel-cross-repo.md`、`tests/progress/test_plan_external.py`
- **変更内容:** 詳細設計書の「外のオーガナイザーのレーン」
- **満たす受け入れ条件:** 1
- **進め方:** 外のレーンが重なっても知らせを書かないテストを先に書く → 外す

### Task 8: 実装の待ちを after だけで決め、待ちが解けた行の drift を設計の結果で絞る

- **対象ファイル:** `lane/waits.py`（`touches_wait`・`_notice_waits`・`_has_released_end`・`implementation_wait`）、`lane/__init__.py`（`drift_of`・`_begin_locked`・`touched_changes`）、`tests/progress/test_lane_scope.py`・`test_lane.py`・`gate/test_gate_design_record.py`
- **変更内容:** 詳細設計書の「計画の規則と待ち」の待ちの部分と「実装の待ちが解けた行の drift」（決定 4、I2）
- **満たす受け入れ条件:** 2・6
- **進め方:** 設計書のテスト設計の「受け入れ条件 2・I2」「受け入れ条件 6・I2」の行を失敗するテストで書く → 待ちと `drift_of` → 整理

### Task 9: 計画の検査から触る場所の重なり（I13）を外し、I19・I21 を残す

- **対象ファイル:** `lane/rules.py`（`_touch_errors`・`plan_errors`）、`tests/progress/test_lane_order.py`・`test_lane.py`
- **変更内容:** 詳細設計書の「計画の規則と待ち」の検査の部分（I1）
- **満たす受け入れ条件:** 3・10
- **進め方:** 設計書のテスト設計の「受け入れ条件 3・I1」「受け入れ条件 10」の行を失敗するテストで書く → `_touch_errors` を外す

### Task 10: 計画の書き込みのコマンドから --touches と merge_files の同期を外す

- **対象ファイル:** `plan/__init__.py`、`plan/cli.py`（`_cmd_set`・`_read_merge_files`・`_warn_merge_files`）、`plan/cli_parser.py`（`_set_parser`）、`tests/progress/test_plan_change_prelude.py`・`test_plan_set.py`
- **変更内容:** 詳細設計書の「計画のコマンド」の削除の部分。`plan/__init__.py` は、触る場所と `merge_files` の同期の引数が複数の関数にまたがるため、ファイル全体を対象にする
- **満たす受け入れ条件:** 3
- **進め方:** `lanes set` が `--touches` を受けないテストを先に書く → 外す

### Task 11: 使われなくなった観測のテストを消す

- **対象ファイル:** `tests/progress/test_plan_touches.py`・`test_plan_touches_retry.py`・`test_plan_touches_scan.py`（削除）
- **変更内容:** Task 5 の後に残る、観測のモジュールだけを確かめるテストを消す。次の Task 12 と合わせると上限の 1,000 行を超えるので分ける
- **満たす受け入れ条件:** 無し
- **進め方:** テスト駆動にしない（消すだけ）。消した後に残りのテストが通ることを確かめる

### Task 12: 観測のモジュールと観測の上限を消す

- **対象ファイル:** `plan/touches.py`（削除）、`contracts/limits/parallel-run.touches.json`（削除）、`store.py`（`TOUCHES`）
- **変更内容:** 詳細設計書のモジュールマップの削除の行
- **満たす受け入れ条件:** 無し
- **進め方:** テスト駆動にしない（消すだけ）

### Task 13: 順序と外す判断のモジュールとテストを消す

- **対象ファイル:** `plan/run_order.py`・`lane/lift.py`（削除）、`tests/progress/test_plan_run_order.py`・`test_lane_lift_same_repo.py`（削除）
- **変更内容:** 詳細設計書のモジュールマップの削除の行
- **満たす受け入れ条件:** 無し
- **進め方:** テスト駆動にしない（消すだけ）

### Task 14: 重なりの判定・ほかの計画の読み取り・merge_files の同期のモジュールを消す

- **対象ファイル:** `plan/touches_decide.py`・`touches_peers.py`・`merge_sync.py`（削除）、`tests/progress/test_merge_files.py`・`conftest.py`、`src/ndf/contracts/limits.py`、`contracts/schemas/limits.schema.json`
- **変更内容:** 詳細設計書のモジュールマップの削除の行と、「上限の値の移し替え」の観測だけの欄（`fetches`・`pages`・`skew`）の削除
- **満たす受け入れ条件:** 無し
- **進め方:** テスト駆動にしない（消すだけ）

### Task 15: 計画の規則・型・畳み込みから触る場所の関数と欄を除く

- **対象ファイル:** `lane/rules.py`・`lane/types.py`・`lane/fold.py`、`lane/merge_files.py`（削除）、`contracts/workflow/progress.json`、`plan/status_view.py`（`_kept_after`・`_lane_items`）、`tests/progress/test_lane_order.py`・`test_lane_fold_dispatch.py`・`test_plan_held_status.py`
- **変更内容:** 詳細設計書の「計画の規則と待ち」の削除の関数と欄。廃止した種類の事象は畳み込みで読み飛ばす（決定 8）
- **満たす受け入れ条件:** 無し（受け入れ条件 1〜4 を満たした後の後片付け）
- **進め方:** 設計書のテスト設計の「決定 8」（廃止した種類の事象を含む旧い記録を畳み込んでも失敗しない）の行を失敗するテストで書く → 除く

### Task 16: 計画の形から touches を除き、旧い形を断る

- **対象ファイル:** `parallel-plan.schema.json`・`sprint-plan.schema.json`・`lanes.args.schema.json`・`lanes.result.schema.json`・`commands.md`、`lane/rules.py`（`after_reason_errors`）、`plan/__init__.py`（`_resolved_after`）、`plan/cli_parser.py`（`after_arg`）、`skills/issue-plan-strategy/references/parallel-plan.md`・`sprint-plan.md`（計画の例の JSON と `lanes set --after` の例だけ）、`tests/support/plan_decls.py`・`sprint_fixture.py`、`tests/progress/test_plan.py`・`test_plan_after_reason.py`
- **変更内容:** 詳細設計書の「計画の形」の `touches` の部分と、旧い形を断る変更をまとめて行う。旧い形とは、文字列の `after`・`=` の無い `--after`・理由の無い `after`（I3）・`touches` である。断る文は `ndf lanes migrate` を案内する。移行のコマンド（Task 4）はこの Task より先に入っている。手順書の計画の例も、この Task で新しい形に直す。こうして、新しい形の強制・移行の入口・使用例が同じ版で切り替わる。`after` の書き方の案内の文章は Task 17 で直す
- **満たす受け入れ条件:** 3・5（I3 の強制）
- **進め方:** 設計書のテスト設計の「I1・入力の形」と「受け入れ条件 5・I3」の行を失敗するテストで書く → スキーマ・`after_reason_errors`・`after_arg` → テストの部品と手順書の例を直す

### Task 17: 手順書を、after を意味の依存の組だけに理由とともに書く案内へ直す

- **対象ファイル:** `skills/development-workflow/references/parallel.md`・`parallel-checks.md`、`skills/issue-plan-strategy/references/parallel-plan.md`・`sprint-plan.md`、`skills/progress-tracking/SKILL.md`
- **変更内容:** 触る場所の重なりの知らせ・自動の順序付け・I13 の記述を消し、`after` を意味の依存の組だけに理由とともに書く案内にする。計画の例の JSON は Task 16 で新しい形に直してあるので、残りの例（`parallel.md`・`parallel-checks.md`・`SKILL.md`）を新しい形にする
- **満たす受け入れ条件:** 7
- **進め方:** テスト駆動にしない（手順書。受け入れ条件 7 はマージの前にレビューする人が読んで確かめる）

### Task 18: workflow.merge_files を作り直しの規則の形にし、文字列の要素を消す移行を足す

- **対象ファイル:** `src/ndf/core/merge_files.py`（新設）、`contracts/schemas/ndf-settings/project.schema.json`・`contracts/schemas/project-workflow.schema.json`・`skills/development-workflow/schemas/project.schema.json`、`.ndf/project.json`、`domains/settings/renames.py`・`cli.py`、`docs/contracts/ndf-settings.md`、`tests/progress/test_merge_files.py`・`merge_files_this_repo.json`、`tests/domains/settings/test_settings_migrate_merge_files.py`（新設）
- **変更内容:** 詳細設計書の「作り直しの規則と base-sync」の規則の読み取りの部分と、「移行のコマンド」の設定の移行（決定 6・9）
- **満たす受け入れ条件:** 無し（受け入れ条件 9 の準備）
- **進め方:** 設計書のテスト設計の「I6・範囲と信頼元」の設定の検査の部分と「決定 9・設定」の行を失敗するテストで書く → `parse_rules`・`rule_errors`・`protected`・`match_conflicts` → 移行 → 整理

### Task 19: base-sync が衝突したファイルを作り直しの規則で解く

- **対象ファイル:** `src/ndf/ci_merge_files.py`（新設）、`src/ndf/ci_regenerate.py`（新設）、`src/ndf/core/merge_files.py`（`conflict_marker_paths`・`index_changes`）、`src/ndf/ci_base_check.py`（`sync_base`）、`plugins/ndf/pyproject.toml`・`plugins/ndf/uv.lock`（`landlock` を版を固定して足す）、`tests/adapters/test_ci_merge_files.py`（新設）・`tests/adapters/test_ci_regenerate.py`（新設）
- **変更内容:** 詳細設計書の「作り直しの規則と base-sync」（決定 6、I6）。#5231 の実装と、`sync_base` に `--also` を足す Task 23 の後に始める
- **満たす受け入れ条件:** 9
- **進め方:** 設計書のテスト設計の「受け入れ条件 9・I6」「I6・失敗のときの状態」「I6・範囲と信頼元」「I6・保護するパス」「I6・実行経路」の行と、詳細設計書の「レーンの作業場所への反映」「書き込みの遮断」の観点を失敗するテストで書く → `ci_regenerate`（`restrict`・`main`・`REGENERATORS`）→ `resolve_conflicts` → `sync_base` → 整理。Landlock の呼び出しと入口の子の起動は差し替え、テストで子のプロセスを起動しない。実装の PR で 1 回、標準ランチャーの環境で `write-spec` の規則を手で流し、`/dev/null` へ書く `ruff` が失敗しないことと、作業場所に置いた `ndf/`・`ruff/` が読み込まれないことを確かめる

### Task 20: マージのプランの頭に base-check を置き、ci にマージ先を渡す

- **対象ファイル:** `contracts/templates/merge.json`・`parts/steps.json`、`tests/progress/test_sprint_templates.py`
- **変更内容:** 詳細設計書の「マージのプラン」（決定 5）。#5231 の実装の後に始める
- **満たす受け入れ条件:** 8
- **進め方:** 設計書のテスト設計の「受け入れ条件 8」「受け入れ条件 8・`base_merged`」の行を失敗するテストで書く → テンプレート

### Task 21: 組み立ての前の確かめの Git の口を足す

- **対象ファイル:** `plan/release_ports.py`（`_Real`・`_Prober`）、`plan/release_shared.py`（`Ports`）、`tests/progress/test_plan_release_ports.py`
- **変更内容:** 詳細設計書の「組み立ての前の確かめ」の Git の口。#5231 の `merge_check` は変えずに使う。merge-tree を使うのは Git 2.43.0 以上のときだけで、それより古いか版を読めないときと、`AttrSourceUnsupported` を受けたときは、merge-tree を打たず、作業ツリーの `git merge` だけで判定する（設計書の「古い Git での確かめ方」）。あわせて、詳細設計書の「一時の置き場での Git の起動」の 3 点を守る。試算のオブジェクトは alternates を持つ一時のディレクトリにだけ書く。`commit-tree` には固定した作成者とコミッターを渡す。古い Git の作業ツリーでは `GIT_DIR` を外して起動する。口は照会で固定した PR の番号と SHA を受け、`git ls-remote` で読んだ SHA とのずれを `moved` で返し、ずれが無ければ SHA を指定して取得する。SHA を読めない・取得できないときは `moved` にせず `PortError` を上げる。一時の置き場は最初の `try_merge` まで作らない。#5231 の `merge_check` が入った後に始める
- **満たす受け入れ条件:** 無し（受け入れ条件 8 の準備）
- **進め方:** 口の 3 つの操作を、Git の起動の手（`Scratch.run` など）を差し替えたテストで先に書く。確かめるのは、渡した引数（`merge_check` の第 1 引数が土台であること、2.43.0 より古い版と `AttrSourceUnsupported` では作業ツリーの `git merge` を打ち merge-tree を打ち直さないこと）、戻り値、`ls-remote` の読み取り（名前の完全一致・行の欠け・PR が 0 本の世代・リモート名と `.git` 付き URL の取得先）、エラーの分岐（`AttrSourceUnsupported`・ほかの `GitError`）である。一時のリポジトリは作らず、Git の子プロセスを起動しない（設計書の「確かめ方」と詳細設計書の起動の手を差し替える方針） → 実装

### Task 22: CD の組み立てが渡された本番の SHA の上だけで組む

- **対象ファイル:** `domains/release/assemble.py`（`Target`）・`cli.py`（`cmd_assemble` と引数の登録の表）・`cli_args.py`（`base_sha_arg`）・`pull_pins.py`（`pin_pulls`・`_production_and_landed`・`BaseMoved`）、`contracts/causes/base_moved.json`（新設）、`docs/contracts/exit-codes.md`、`skills/release/assets/workflows/ndf-release.yml`、`.github/workflows/ndf-release-reusable.yml`、`skills/release/references/release-workflow.md`、`tests/domains/release/test_release_assemble_pulls.py`
- **変更内容:** 詳細設計書の「CD の組み立てと workflow」
- **満たす受け入れ条件:** 無し（受け入れ条件 8 の準備）
- **進め方:** 設計書のテスト設計の「I5・本番の固定」の CD の側（本番の先頭が動いていれば `base_moved` で組まない）と、`release-steps assemble --base-sha` の値が `Target.base_sha` に届くことを、失敗するテストで書く → 実装。`domains/release/cli.py` は 1,000 行ちょうどなので、今ある 2 行を書き換えるだけにする

### Task 23: 出し直し base_conflict を受けたレーンが、マージのプランを base-sync から 1 回だけ流し直す

- **対象ファイル:** `gate/release.py`（`_reflow`・`_sync_also`・`_hand_over`・`launch_reflows`・`_reissue`）、`src/ndf/ci_base_check.py`（`sync_base`・`run_base_sync` の `--also`）、`store.py`（`put_reflow`・`pending_reflows`・`mark_reflowed`・`accept_reflow`・`reflow_accepted`）、`contracts/templates/merge.json`・`parts/steps.json`、`tests/progress/gate/test_gate_release.py`・`test_sprint_templates.py`、`tests/adapters/test_ci_base_check.py`（#5231 で新設したもの）、`skills/development-workflow/references/parallel.md`（`pull_conflict` の行）
- **変更内容:** 詳細設計書の「レーンの出し直しの受け口」。次の 3 つの約束を守る。(1) 流し直しの記録を書いてから元のリクエストを閉じ、`launch_reflows` は元のリクエストが閉じたことを確かめてから起動する。(2) 起動されたプランは、最初のステップの前に `accept_reflow` で ID を主キーにした受理の記録（実行の ID を持つ）を 1 回の挿入で書き、挿入できなければ何もせずに終わる。(3) 記録は受理した実行が終わるまで「未完了」のまま残し、次の観測は終わっていない実行をその実行の ID で再開する。再開はプランの実行の排他を取る。これで、観測が重なっても、受理の直後に止まっても、ステップを打つプランは ID ごとに 1 本で、止まった所から続く。同じリクエストの PR どうしの衝突では、衝突の相手の PR の SHA だけを `base-sync --also` で取り込む。レーンの PR が衝突に関わらないときは、`_hand_over` がオーガナイザーへ知らせ `pull_conflict` を開き、閉じた後に `_reissue` がリクエストを作り直す。オーガナイザーの対応は `parallel.md` の知らせの表に書く。同じ関数 `sync_base` に作り直しの規則を足す Task 19 は、この後に始める
- **満たす受け入れ条件:** 無し（受け入れ条件 8 の準備）
- **進め方:** 設計書のテスト設計の「出し直しの受け口」と「I5・同じリクエストの衝突」の受け口の部分を失敗するテストで書く → `accept_reflow`・`_reflow`・`launch_reflows`（`ReflowPorts` の起動・再開・終わりの確かめ）→ 整理

### Task 24: 組み立ての前に世代の PR を積める・出し直し・先送りに分け、本番が動いた世代を組み直す

- **対象ファイル:** `plan/release_assemble.py`（`Precheck`・`Judged`・`Verdict`・`precheck`・`_judge_request`・`_reused`・`_restack`・`_start`・`_rebuild_ended`・`_assembling_seen`・`next_assembly`・`_blocker`・`_write_started`・`_dispatch`）、`tests/progress/test_plan_release_precheck.py`（新設）・`test_plan_release_assemble.py`・`test_plan_run_release.py`
- **変更内容:** 詳細設計書の「組み立ての前の確かめ」（決定 5、I5）。取得した PR の先端が照会で固定した SHA とずれた世代は、何も記録せず次の観測で照会し直す。照会ですべてのリクエストが出し直しになる観測では `precheck` を呼ばず、出し直しだけを記録する。同じリクエストの PR どうしの衝突は、先送りにせず出し直す。同じ入力の判定は打ち直さない
- **満たす受け入れ条件:** 8
- **進め方:** 設計書のテスト設計の「受け入れ条件 8・I5」と「I5・」で始まる行を、口を差し替えた失敗するテストで書く → `precheck` → 起動と組み直し → 整理

## レビューの単位

分け方の理由: 見込みの合計は約 12,000 行で、上限の 1,000 行を大きく超える。消すモジュールとテストだけで約 4,000 行ある。そこで、詳細設計書の依存の向き（新しい形を足す → 使う側を切り替える → 使われなくなったものを消す → 欄を除く）で分けた。どの単位も、単独でテストが通り、マージした後も動くようにした。利用者が書く計画の形は、旧い形を断る変更（計画の形の単位）を、移行のコマンドの単位より後に置き、手順書の計画の例も同じ単位で直す。そのため、どの単位まで入った版でも、既存の計画を `lanes init` で開けるか、断る文が案内する `ndf lanes migrate` で移せる。消す単位は、消すモジュールを読む側が先に無くなる順に並べた。観測のテスト（Task 11）と観測のモジュール（Task 12）は、合わせると約 1,800 行になるので分けた。マージの直前の流れは、決定 7 のとおり #5231 の実装が main に入った後に始める。この流れの単位は、作り直しの規則の形・base-sync の作り直し・マージのプランの頭・確かめの口・CD の組み立て・出し直しの受け口・組み立ての前の確かめである。#5231 は別のスプリントの課題なので、この依存は単位のファイルの `after` に書けず、ここと「リスクと対処」に書く。行数は追加と削除の和で、作り直しで作るファイル（`docs/contracts/commands.md`・`exit-codes.md`・`ndf-settings.md`）も含めて見込んだ。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 上限の移し替え | Task 1 | 無し | 100 | 1 | 無し | 1 |  |
| after の理由の記録と待ち | Task 2 | 5629:6 | 480 | 1 | 無し | 2 |  |
| after の理由の書き込みと表示 | Task 3 | 5629:5 | 610 | 2 | after の理由の記録と待ち（書き込みが LaneSpec.after_reasons を使い、ndf lanes status が waited_after で自動で足した after を除く） | 8 |  |
| 移行のコマンド | Task 4 | 無し | 430 | 3 | after の理由の書き込みと表示（旧い after を新しい {ref, reason} の形へ移し、同じスキーマ lanes.args・lanes.result と規約のページ commands.md を触る。旧い形を断る計画の形の単位より先に入れる） | 13 |  |
| 観測の手を外す | Task 5 | 5629:1・5629:11 | 650 | 1 | 無し | 3 |  |
| 順序の手を外す | Task 6 | 5629:4 | 600 | 2 | 観測の手を外す（同じ関数 run_decide.py::decide の手の並びを触る） | 9 |  |
| 外のレーン | Task 7 | 5629:1 | 170 | 1 | 無し | 4 |  |
| 待ちと drift | Task 8 | 5629:2・5629:6 | 420 | 2 | after の理由の記録と待ち（同じ関数 waits.py::implementation_wait を触り、waited_after の上で触る場所の待ちを外す） | 10 |  |
| I13 を外す | Task 9 | 5629:3・5629:10 | 260 | 3 | after の理由の記録と待ち（同じテストのファイル test_lane_order.py を触る）、待ちと drift（同じテストのファイル test_lane.py を触る） | 14 |  |
| 書き込みの同期を外す | Task 10 | 5629:3 | 300 | 3 | after の理由の書き込みと表示（同じファイル plan/__init__.py と同じ関数 cli.py::_cmd_set・cli_parser.py::_set_parser、テストのファイル test_plan_set.py を触る） | 15 |  |
| 観測のテストを消す | Task 11 | 無し | 880 | 2 | 観測の手を外す（耐久ワークフローが観測を呼ばなくなり、残ったテストが使われないモジュールだけを確かめている） | 11 |  |
| 観測のモジュールを消す | Task 12 | 無し | 900 | 3 | 観測のテストを消す（消すモジュールを読むテストを先に消す）、観測の手を外す（run.py が touches.py を呼ばなくなってから消す）、上限の移し替え（machine.py と store.py が parallel-run.peers を読むようになってから、観測の上限のファイルを消す） | 16 |  |
| 順序のモジュールを消す | Task 13 | 無し | 830 | 3 | 順序の手を外す（run.py が run_order.py を呼ばなくなってから消す） | 17 |  |
| 判定と同期のモジュールを消す | Task 14 | 無し | 820 | 4 | 観測のモジュールを消す（touches.py が touches_decide.py・touches_peers.py・merge_sync.py を読む）、順序のモジュールを消す（test_plan_run_order.py が touches_peers.py・merge_sync.py を読む）、書き込みの同期を外す（plan/__init__.py と cli.py が merge_sync.py を読まなくなってから消す） | 19 |  |
| 重なりの関数と欄を除く | Task 15 | 無し | 700 | 5 | 判定と同期のモジュールを消す（merge_sync.py が fold.apply_merge_files と型の merge_files の欄を読む）、順序のモジュールを消す（lift.py と run_order.py が rules.py の重なりの関数と型の欄を読む）、待ちと drift（waits.py と lane/__init__.py が row_scope と触る場所の欄を読まなくなってから除く）、I13 を外す（rules.py の _touch_errors が触る場所の欄を読まなくなってから除く）、after の理由の書き込みと表示（同じ関数 status_view.py::_lane_items を触る）、after の理由の記録と待ち（同じクラス types.py::LaneSpec と同じテストのファイルを触る） | 20 |  |
| 計画の形 | Task 16 | 5629:3・5629:5 | 520 | 6 | 重なりの関数と欄を除く（コードが touches を読まなくなってから、スキーマで touches を断る）、移行のコマンド（旧い形を断る文が ndf lanes migrate を案内し、同じスキーマと commands.md を触る） | 21 |  |
| 手順書 | Task 17 | 5629:7 | 350 | 7 | 計画の形（同じ手順書 parallel-plan.md・sprint-plan.md を触る。計画の例を新しい形に直した後に、案内の文を直す）、出し直しの受け口（同じ手順書 parallel.md の知らせの表を触る） | 23 |  |
| 作り直しの規則の形 | Task 18 | 無し | 550 | 6 | 判定と同期のモジュールを消す（旧い文字列の merge_files を読む merge_sync.py を消し、同じテストのファイル test_merge_files.py を触る）、重なりの関数と欄を除く（旧い形を読む lane/merge_files.py を消してから、設定の形を変える） | 22 |  |
| base-sync の作り直し | Task 19 | 5629:9 | 650 | 7 | 作り直しの規則の形（ci_merge_files.py が core/merge_files.py の規則の読み取りと当てはめを使う）、出し直しの受け口（同じ関数 ci_base_check.py::sync_base を触る。--also の取り込みを足した後に、マージ先との衝突へ作り直しの規則を当てる） | 24 |  |
| マージのプランの頭 | Task 20 | 5629:8 | 200 | 1 | 無し | 5 |  |
| 確かめの口 | Task 21 | 無し | 380 | 1 | 無し | 6 |  |
| CD の組み立て | Task 22 | 無し | 320 | 1 | 無し | 7 |  |
| 出し直しの受け口 | Task 23 | 無し | 640 | 2 | マージのプランの頭（流し直すマージのプランが base-sync から始まり、同じテンプレート merge.json・steps.json とテスト test_sprint_templates.py を触る） | 12 |  |
| 組み立ての前の確かめ | Task 24 | 5629:8 | 780 | 3 | 確かめの口（precheck が Ports.prober の口（merge_check と、古い Git での作業ツリーの git merge）を使う）、CD の組み立て（固定した本番の SHA を CD へ --base-sha で渡す）、出し直しの受け口（出し直し base_conflict を受け取る側が先に要る）、順序の手を外す（同じテストのファイル test_plan_run_release.py を触る） | 18 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 上限の移し替え、after の理由の記録と待ち、観測の手を外す、外のレーン、マージのプランの頭、確かめの口、CD の組み立て | 上限の移し替え: after の理由の記録と待ち、after の理由の書き込みと表示、移行のコマンド、観測の手を外す、順序の手を外す、外のレーン、待ちと drift、I13 を外す、書き込みの同期を外す、観測のテストを消す、順序のモジュールを消す、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口、組み立ての前の確かめ<br>after の理由の記録と待ち: 上限の移し替え、観測の手を外す、順序の手を外す、外のレーン、観測のテストを消す、観測のモジュールを消す、順序のモジュールを消す、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口、組み立ての前の確かめ<br>観測の手を外す: 上限の移し替え、after の理由の記録と待ち、after の理由の書き込みと表示、移行のコマンド、外のレーン、待ちと drift、I13 を外す、書き込みの同期を外す、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口<br>外のレーン: 上限の移し替え、after の理由の記録と待ち、after の理由の書き込みと表示、移行のコマンド、観測の手を外す、順序の手を外す、待ちと drift、I13 を外す、書き込みの同期を外す、観測のテストを消す、観測のモジュールを消す、順序のモジュールを消す、判定と同期のモジュールを消す、重なりの関数と欄を除く、計画の形、手順書、作り直しの規則の形、base-sync の作り直し、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口、組み立ての前の確かめ<br>マージのプランの頭: 上限の移し替え、after の理由の記録と待ち、after の理由の書き込みと表示、移行のコマンド、観測の手を外す、順序の手を外す、外のレーン、待ちと drift、I13 を外す、書き込みの同期を外す、観測のテストを消す、観測のモジュールを消す、順序のモジュールを消す、判定と同期のモジュールを消す、重なりの関数と欄を除く、計画の形、作り直しの規則の形、確かめの口、CD の組み立て<br>確かめの口: 上限の移し替え、after の理由の記録と待ち、after の理由の書き込みと表示、移行のコマンド、観測の手を外す、順序の手を外す、外のレーン、待ちと drift、I13 を外す、書き込みの同期を外す、観測のテストを消す、観測のモジュールを消す、順序のモジュールを消す、判定と同期のモジュールを消す、重なりの関数と欄を除く、計画の形、手順書、作り直しの規則の形、base-sync の作り直し、マージのプランの頭、CD の組み立て、出し直しの受け口<br>CD の組み立て: 上限の移し替え、after の理由の記録と待ち、after の理由の書き込みと表示、移行のコマンド、観測の手を外す、順序の手を外す、外のレーン、待ちと drift、I13 を外す、書き込みの同期を外す、観測のテストを消す、観測のモジュールを消す、順序のモジュールを消す、判定と同期のモジュールを消す、重なりの関数と欄を除く、計画の形、手順書、作り直しの規則の形、base-sync の作り直し、マージのプランの頭、確かめの口、出し直しの受け口 | 無し |
| 2 | after の理由の書き込みと表示、順序の手を外す、待ちと drift、観測のテストを消す、出し直しの受け口 | after の理由の書き込みと表示: 上限の移し替え、観測の手を外す、順序の手を外す、外のレーン、待ちと drift、I13 を外す、観測のテストを消す、観測のモジュールを消す、順序のモジュールを消す、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口、組み立ての前の確かめ<br>順序の手を外す: 上限の移し替え、after の理由の記録と待ち、after の理由の書き込みと表示、移行のコマンド、外のレーン、待ちと drift、I13 を外す、書き込みの同期を外す、観測のテストを消す、観測のモジュールを消す、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口<br>待ちと drift: 上限の移し替え、after の理由の書き込みと表示、移行のコマンド、観測の手を外す、順序の手を外す、外のレーン、書き込みの同期を外す、観測のテストを消す、観測のモジュールを消す、順序のモジュールを消す、判定と同期のモジュールを消す、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口、組み立ての前の確かめ<br>観測のテストを消す: 上限の移し替え、after の理由の記録と待ち、after の理由の書き込みと表示、移行のコマンド、順序の手を外す、外のレーン、待ちと drift、I13 を外す、書き込みの同期を外す、順序のモジュールを消す、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口、組み立ての前の確かめ<br>出し直しの受け口: 上限の移し替え、after の理由の記録と待ち、after の理由の書き込みと表示、移行のコマンド、観測の手を外す、順序の手を外す、外のレーン、待ちと drift、I13 を外す、書き込みの同期を外す、観測のテストを消す、観測のモジュールを消す、順序のモジュールを消す、判定と同期のモジュールを消す、重なりの関数と欄を除く、計画の形、作り直しの規則の形、確かめの口、CD の組み立て | after の理由の記録と待ち → after の理由の書き込みと表示: 書き込みが LaneSpec.after_reasons を使い、ndf lanes status が waited_after で自動で足した after を除く<br>観測の手を外す → 順序の手を外す: 同じ関数 run_decide.py::decide の手の並びを触る<br>after の理由の記録と待ち → 待ちと drift: 同じ関数 waits.py::implementation_wait を触り、waited_after の上で触る場所の待ちを外す<br>観測の手を外す → 観測のテストを消す: 耐久ワークフローが観測を呼ばなくなり、残ったテストが使われないモジュールだけを確かめている<br>マージのプランの頭 → 出し直しの受け口: 流し直すマージのプランが base-sync から始まり、同じテンプレート merge.json・steps.json とテスト test_sprint_templates.py を触る |
| 3 | 移行のコマンド、I13 を外す、書き込みの同期を外す、観測のモジュールを消す、順序のモジュールを消す、組み立ての前の確かめ | 移行のコマンド: 上限の移し替え、観測の手を外す、順序の手を外す、外のレーン、待ちと drift、I13 を外す、書き込みの同期を外す、観測のテストを消す、観測のモジュールを消す、順序のモジュールを消す、判定と同期のモジュールを消す、重なりの関数と欄を除く、作り直しの規則の形、base-sync の作り直し、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口、組み立ての前の確かめ<br>I13 を外す: 上限の移し替え、after の理由の書き込みと表示、移行のコマンド、観測の手を外す、順序の手を外す、外のレーン、書き込みの同期を外す、観測のテストを消す、観測のモジュールを消す、順序のモジュールを消す、判定と同期のモジュールを消す、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口、組み立ての前の確かめ<br>書き込みの同期を外す: 上限の移し替え、移行のコマンド、観測の手を外す、順序の手を外す、外のレーン、待ちと drift、I13 を外す、観測のテストを消す、観測のモジュールを消す、順序のモジュールを消す、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口、組み立ての前の確かめ<br>観測のモジュールを消す: after の理由の記録と待ち、after の理由の書き込みと表示、移行のコマンド、順序の手を外す、外のレーン、待ちと drift、I13 を外す、書き込みの同期を外す、順序のモジュールを消す、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口、組み立ての前の確かめ<br>順序のモジュールを消す: 上限の移し替え、after の理由の記録と待ち、after の理由の書き込みと表示、移行のコマンド、外のレーン、待ちと drift、I13 を外す、書き込みの同期を外す、観測のテストを消す、観測のモジュールを消す、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口、組み立ての前の確かめ<br>組み立ての前の確かめ: 上限の移し替え、after の理由の記録と待ち、after の理由の書き込みと表示、移行のコマンド、外のレーン、待ちと drift、I13 を外す、書き込みの同期を外す、観測のテストを消す、観測のモジュールを消す、順序のモジュールを消す、判定と同期のモジュールを消す、重なりの関数と欄を除く、計画の形、手順書、作り直しの規則の形、base-sync の作り直し | after の理由の書き込みと表示 → 移行のコマンド: 旧い after を新しい {ref, reason} の形へ移し、同じスキーマ lanes.args・lanes.result と規約のページ commands.md を触る。旧い形を断る計画の形の単位より先に入れる<br>after の理由の記録と待ち → I13 を外す: 同じテストのファイル test_lane_order.py を触る<br>待ちと drift → I13 を外す: 同じテストのファイル test_lane.py を触る<br>after の理由の書き込みと表示 → 書き込みの同期を外す: 同じファイル plan/__init__.py と同じ関数 cli.py::_cmd_set・cli_parser.py::_set_parser、テストのファイル test_plan_set.py を触る<br>観測のテストを消す → 観測のモジュールを消す: 消すモジュールを読むテストを先に消す<br>観測の手を外す → 観測のモジュールを消す: run.py が touches.py を呼ばなくなってから消す<br>上限の移し替え → 観測のモジュールを消す: machine.py と store.py が parallel-run.peers を読むようになってから、観測の上限のファイルを消す<br>順序の手を外す → 順序のモジュールを消す: run.py が run_order.py を呼ばなくなってから消す<br>確かめの口 → 組み立ての前の確かめ: precheck が Ports.prober の口（merge_check と、古い Git での作業ツリーの git merge）を使う<br>CD の組み立て → 組み立ての前の確かめ: 固定した本番の SHA を CD へ --base-sha で渡す<br>出し直しの受け口 → 組み立ての前の確かめ: 出し直し base_conflict を受け取る側が先に要る<br>順序の手を外す → 組み立ての前の確かめ: 同じテストのファイル test_plan_run_release.py を触る |
| 4 | 判定と同期のモジュールを消す | 判定と同期のモジュールを消す: 移行のコマンド、外のレーン、待ちと drift、I13 を外す、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口、組み立ての前の確かめ | 観測のモジュールを消す → 判定と同期のモジュールを消す: touches.py が touches_decide.py・touches_peers.py・merge_sync.py を読む<br>順序のモジュールを消す → 判定と同期のモジュールを消す: test_plan_run_order.py が touches_peers.py・merge_sync.py を読む<br>書き込みの同期を外す → 判定と同期のモジュールを消す: plan/__init__.py と cli.py が merge_sync.py を読まなくなってから消す |
| 5 | 重なりの関数と欄を除く | 重なりの関数と欄を除く: 移行のコマンド、外のレーン、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口、組み立ての前の確かめ | 判定と同期のモジュールを消す → 重なりの関数と欄を除く: merge_sync.py が fold.apply_merge_files と型の merge_files の欄を読む<br>順序のモジュールを消す → 重なりの関数と欄を除く: lift.py と run_order.py が rules.py の重なりの関数と型の欄を読む<br>待ちと drift → 重なりの関数と欄を除く: waits.py と lane/__init__.py が row_scope と触る場所の欄を読まなくなってから除く<br>I13 を外す → 重なりの関数と欄を除く: rules.py の _touch_errors が触る場所の欄を読まなくなってから除く<br>after の理由の書き込みと表示 → 重なりの関数と欄を除く: 同じ関数 status_view.py::_lane_items を触る<br>after の理由の記録と待ち → 重なりの関数と欄を除く: 同じクラス types.py::LaneSpec と同じテストのファイルを触る |
| 6 | 計画の形、作り直しの規則の形 | 計画の形: 外のレーン、作り直しの規則の形、base-sync の作り直し、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口、組み立ての前の確かめ<br>作り直しの規則の形: 移行のコマンド、外のレーン、計画の形、手順書、マージのプランの頭、確かめの口、CD の組み立て、出し直しの受け口、組み立ての前の確かめ | 重なりの関数と欄を除く → 計画の形: コードが touches を読まなくなってから、スキーマで touches を断る<br>移行のコマンド → 計画の形: 旧い形を断る文が ndf lanes migrate を案内し、同じスキーマと commands.md を触る<br>判定と同期のモジュールを消す → 作り直しの規則の形: 旧い文字列の merge_files を読む merge_sync.py を消し、同じテストのファイル test_merge_files.py を触る<br>重なりの関数と欄を除く → 作り直しの規則の形: 旧い形を読む lane/merge_files.py を消してから、設定の形を変える |
| 7 | 手順書、base-sync の作り直し | 手順書: 外のレーン、作り直しの規則の形、base-sync の作り直し、確かめの口、CD の組み立て、組み立ての前の確かめ<br>base-sync の作り直し: 移行のコマンド、外のレーン、計画の形、手順書、確かめの口、CD の組み立て、組み立ての前の確かめ | 計画の形 → 手順書: 同じ手順書 parallel-plan.md・sprint-plan.md を触る。計画の例を新しい形に直した後に、案内の文を直す<br>出し直しの受け口 → 手順書: 同じ手順書 parallel.md の知らせの表を触る<br>作り直しの規則の形 → base-sync の作り直し: ci_merge_files.py が core/merge_files.py の規則の読み取りと当てはめを使う<br>出し直しの受け口 → base-sync の作り直し: 同じ関数 ci_base_check.py::sync_base を触る。--also の取り込みを足した後に、マージ先との衝突へ作り直しの規則を当てる |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 行数の上限（1,000 行）に近いファイルは `plan/run.py`（997 行）・`domains/release/assemble.py`（997 行）・`plan/__init__.py`（972 行）の 3 つである。`run.py` と `__init__.py` は触る場所の手を除いて行が減り、`assemble.py` には 1 行を足すだけである（詳細設計書の「分け方の理由」）。同じファイルを触るタスクは最も多い `lane/rules.py` で 24 タスクのうち 3 つ。計画のテスト（`tests/progress/test_lane*.py`・`test_plan*.py`・`test_run_hold.py`・`gate/test_gate_release.py`）は 1,358 件ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `lane/rules.py`・`lane/types.py`・`lane/fold.py`（3 つの単位が触る）と、`plan/run.py`・`plan/run_decide.py`（2 つの単位が触る） | 触る場所の関数と手を除いた後に、残った規則と手に、触る場所のためだけにあった分岐や引数が残っていないかを、単位をまたいで見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| #5231 の実装が遅れ、マージの直前の流れ（Task 18〜24）を始められない | 触る場所を取り除く流れ（Task 1〜17）は #5231 を待たずに進める。マージの直前の流れは #5231 が main に入るまで始めない（決定 7）。受け入れ条件 8・9 のリリースは #5231 に合わせて遅れる（決定 7 の代償） |
| #5231 の実装で `ci_base_check.py`・`adapters/git_merge.py`・`merge.json`・`steps.json` の名前や形が詳細設計書の前提と変わる | Task 19〜21・23 を始める前に、#5231 の実装の名前と形を詳細設計書の前提の表と突き合わせる。違えば実装の前に詳細設計書を直す |
| 消す順を誤ると、残ったモジュールが読み込みで落ちる | 単位の依存に、どのモジュールがどのモジュールを読むかを理由として書いた。消す単位ごとに、テストの全体の読み込み（`pytest --collect-only`）が通ることを確かめる |
| 見込みの行数が外れ、消す単位が 1,000 行を超える | 消す単位は消すファイルの今の行数から見込んだ。Task 5・6 でテストの一部を消す量が見込みと違えば、Task 11・13 の行数も変わる。超えたら、消すテストのファイルを別の単位に分ける |

## 完了の定義

- [ ] 受け入れ条件（5629:1〜11）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 受け入れ条件 7 は、マージの前にレビューする人が `parallel-plan.md` を読んで確かめた
- [ ] すべての単位の PR で CI（`pytest-ndf`）・`bash scripts/check-lint.sh`・`python3 scripts/check-skill-frontmatter.py` が通った（`quality-gates`）
