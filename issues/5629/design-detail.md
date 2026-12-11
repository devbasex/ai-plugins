# 並列開発計画: レーンの順序を意味の依存だけで決め、字面の衝突をマージの直前に見つけて解く仕組みの詳細設計（#5629）

元の設計書: [design.md](./design.md)（要求仕様: [requirements.md](./requirements.md)）。この文書は、設計書の構成要素をファイルと関数の粒度へ下ろす。決定と不変条件の中身は設計書の番号（決定 1〜9・I1〜I7）で指し、ここでは書き直さない。

別ファイルにした理由: 新設する関数が 2 つ以上ある（`after_reason_errors`・`waited_after`・`resolve_conflicts` など）。シグネチャを変える既存の関数もある（`merge_check`・`fold._default_after`・`implementation_wait` の呼び元の `touched_changes` など）。

この文書では、次のことを前提に書く。

| 語 | この文書で前提にすること |
| --- | --- |
| #5231 の部品 | `adapters/git_merge.py` の `Scratch`・`scratch_repo`・`merge_check`・`AttrSourceUnsupported` と、`ci_base_check.py` の `sync_base`・`run_check` は、#5231 の詳細設計（[../5231/design-detail.md](../5231/design-detail.md)）の名前と形で実装済みとする。この文書は、その実装の後に足す変更だけを書く（決定 7） |
| 自動で足した組 | 旧い版の耐久ワークフローが、人の判断なしに `after` へ書き足した参照の集まり（2 本のレーンの対の意味ではない）。書き足したのは 2 つの処理である。触る場所の重なりから順序を付ける処理（既定の順序）と、空いたレーンへ作業を割り当てる処理（割り当て）である。今の `LaneSpec.default_after`（`DefaultAfter` の並び）をそのまま使う（決定 8） |
| I13 | 今の計画の検査のうち、触る場所が重なる行どうしの書き込みと開始を断るもの。この設計で除く（決定 1） |
| 世代 | まとめたリリースの 1 回の組み立てでまとめて CD へ渡す、リクエストとその PR の集まり。先送りした PR は次の世代（次のまとめたリリース）へ回る |
| 出し直し | 組み立てへ渡せないリクエストを、理由を付けてレーンへ戻すこと。理由によって、戻された後のレーンの動きが違う。PR の HEAD が動いたときなど、組み立ての前の照会で分かる従来の出し直しでは、レーンは承認資料とリクエストを今の HEAD で作り直す。マージのプランは流し直さない |
| `base_conflict` の出し直しと流し直し | この設計で新たに足す出し直しは、組み立ての前の確かめで衝突が見つかったもので、理由の種類 `base_conflict` を付ける。この出し直しを受けたレーンだけが、マージのプランを `base-sync` から走らせ直す。これを流し直しと呼ぶ |
| drift | 実装の待ちが解けた行へ渡す、待つ間に基のブランチで変わったファイルの一覧。行はこれで、先の変更が自分の設計の前提を変えたかを確かめる（決定 4） |
| 判定の使い回しのキー | 固定した本番の SHA・その上に積んだ PR の SHA の並び・対象の PR の SHA の 3 つ組（設計書の「組み立ての前の確かめ」） |

## モジュールマップ

触るファイルだけを示す（`*` は新設、`-` は削除）。テストのファイルは「設計の結果」の表のとおりで、ここには並べない。

```text
plugins/ndf/
├── contracts/
│   ├── workflow/parallel-plan.schema.json        touches を除き、after を {ref, reason} にする
│   ├── workflow/sprint-plan.schema.json          作業の touches を除く
│   ├── workflow/progress.json                    廃止した事象の種類を「読み飛ばす」に移す
│   ├── schemas/io/lanes.args.schema.json         set の --touches を除き、migrate を足す
│   ├── schemas/io/lanes.result.schema.json       status の after・touches・kept_after、migrate の結果
│   ├── schemas/limits.schema.json                触る場所の観測だけの値を除く
│   ├── limits/parallel-run.touches.json -        観測の上限
│   ├── limits/parallel-run.peers.json *          ほかの計画の DB を読む上限（touches から移す）
│   ├── schemas/ndf-settings/project.schema.json  merge_files の要素を {paths, run} にする
│   ├── schemas/project-workflow.schema.json      同上
│   ├── domains/ndf-files.json                    外のオーガナイザーのレーンの touches を除く
│   ├── causes/base_moved.json *                  CD が組まなかった原因
│   └── templates/merge.json・parts/steps.json    base-check を頭に置く・ci に --base・merge に reflow
└── src/ndf/
    ├── core/merge_files.py *                     作り直しの規則の読み取りと当てはめ（純粋）
    ├── ci_merge_files.py *                       一時の作業場所で作り直し、マージのコミットを作る
    ├── ci_regenerate.py *                        作り直し専用の入口（Landlock を張り、登録した生成処理を呼ぶ）
    ├── ci_base_check.py                          sync_base が衝突で作り直しを呼ぶ
    ├── contracts/limits.py                       触る場所の観測だけの欄を除く
    ├── domains/release/{assemble,cli,cli_args,pull_pins}.py   --base-sha と base_moved
    ├── domains/settings/{renames,cli}.py         文字列の merge_files を消す移行
    └── progress/
        ├── store.py                              上限の名前・流し直しの記録
        ├── gate/{release,lane_notice}.py         base_conflict の流し直し・外の知らせを除く
        ├── lane/{rules,waits,types,fold,__init__,machine}.py   触る場所を除く・after の理由・drift
        ├── lane/lift.py -・lane/merge_files.py -（core/merge_files.py へ移す）
        └── plan/
            ├── __init__.py・cli.py・cli_parser.py・status_view.py・external.py   after の理由・移行のコマンド
            ├── run.py・run_decide.py・run_acts.py・run_snapshot.py・run_state.py・run_merged.py   手を除く・旧い知らせを閉じる
            ├── release_assemble.py・release_ports.py・release_shared.py   組み立ての前の確かめ・本番の移動
            ├── files.py                         旧い形を断る文に移行のコマンドを出す
            └── run_order.py -・touches.py -・touches_decide.py -・touches_peers.py -・merge_sync.py -
```

依存の向き: `ci_base_check` → `ci_merge_files` → `core/merge_files`・`adapters/git_merge` の一方向である。`progress/plan/release_ports` は `adapters/git_merge` を読み、`release_assemble` は `release_ports` が渡す口（`Ports`）だけを読む。`progress/lane/*` は `core/merge_files` も Git も読まなくなる（読むのは触る場所の重なりの判定だけだったため）。`domains/release/*` は `progress` を読まない。循環は無い。

分け方の理由:

- 作り直しの規則を、純粋な部分（`core/merge_files.py`。設定の検査・保護するパス・衝突したパスへの当てはめ）と、Git とプロセスを起動する部分（`ci_merge_files.py`）に分ける。`progress/lane/merge_files.py` は重なりの判定だけが読んでいたので、`pathspec` を import する場所を `core` へ移し、`progress` の下には残さない（決定 1・6）
- `ci_base_check.py` は #5231 の実装で大きくなる。そのため作り直しの本体は持たせず、`sync_base` から `ci_merge_files.resolve_conflicts` を 1 回呼ぶだけにする（決定 6）
- 組み立ての前の確かめは、判定と Git の操作を分けて置く。判定（どのリクエストを積む・出し直す・先送りするか）は `release_assemble.py` に置く。Git の操作（取得・merge-tree・commit-tree・古い Git の作業ツリーでのマージ）は `release_ports.py` のインターフェースに置く。`release_assemble.py` はテストでインターフェースを差し替えて判定だけを確かめる今の形を保つ（決定 5）
- 行数の上限は 1 ファイル 1,000 行である。`domains/release/assemble.py`（997 行）に足すのは `Target` の欄 1 行だけにし、`--base-sha` の照合は `pull_pins.py` に置く。`plan/run.py`（997 行）と `plan/__init__.py`（972 行）は、触る場所の手を除いて空いた行の中で足す
- 上限のファイル `parallel-run.touches.json` は、観測のほかに次の 3 つを持つ。マシンの計画の索引を同時に読む件数（`count`）・ほかの計画の DB を開く待ち（`peer_wait`）・PostgreSQL の接続の締め切り（`seconds`）である。この 3 つは `lane/machine.py` と `store.py` が読んでいる。観測を除いてもこの 3 つは残るので、`parallel-run.peers.json` へ移す（詳細設計で決めた。名前は読む側の用途に合わせた）

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/progress/lane/rules.py` | 変更 | 計画の検査から I13 と重なりの組・既定の順序を除き、`after` の理由を検査する | `types` | モジュール | `after_reason_errors`（新設）・`after_met`（変えない）。削除: `_touch_errors`・`default_order`・`_order_graph`・`Touch`・`touches_meet`・`overlap_path`・`merge_solvable`・`touch_pairs`・`row_touches`・`row_scope`・`touches_unsettled`・`lift_pairs`・`lift_rows`・`overlap_pairs`・`ordered_since` と付随の非公開の関数。`touch_hit` は残す |
| `plugins/ndf/src/ndf/progress/lane/waits.py` | 変更 | 実装の待ちを、自動で足した組を除いた `after` だけで決める | `rules`・`types` | モジュール | `waited_after`（新設）・`implementation_wait`（変更）。削除: `touches_wait`・`_notice_waits`・`_has_released_end` |
| `plugins/ndf/src/ndf/progress/lane/types.py` | 変更 | `LaneSpec` から触る場所を除き、`after` の理由を持たせる | — | `LaneSpec`・`LaneRow`・`RowSeed`・`PlanView` | `LaneSpec.after_reasons`（欄を新設）。削除: `LaneSpec.touches`・`touches_from_design`、`RowTouches`、`PlanView.touches`・`merge_files`・`released` 系の欄、`LaneRow.touches`・`RowSeed.touches` |
| `plugins/ndf/src/ndf/progress/lane/fold.py` | 変更 | 廃止した事象を読み飛ばし、自動で足した組を割り当てと付け替えでも求める | `types` | モジュール | `_default_after`（変更）・`_assigned_after`（新設）・`_moved_after`（新設）・`_inherited_after`（新設）・`replaced_rows`（新設）・`fold_plan`（変更）・`_changed_spec`（変更）。削除: `_fold_touches`・`apply_merge_files`・`_fold_order_kept`・`_fold_order_checked` |
| `plugins/ndf/src/ndf/progress/lane/__init__.py` | 変更 | 待ちが解けた行の `drift` を設計の結果で絞る | `core/design_results` | モジュール | `drift_of`（新設）・`_begin_locked`・`read_view`（変更）。削除: `touched_changes` |
| `plugins/ndf/src/ndf/progress/lane/machine.py` | 変更 | 上限の名前を `parallel-run.peers` へ替える | `store` | モジュール | `machine_seats`・`_indexed_source`（読む上限の名前だけ） |
| `plugins/ndf/src/ndf/progress/lane/lift.py` | 削除 | — | — | — | — |
| `plugins/ndf/src/ndf/progress/lane/merge_files.py` | 削除（`core/merge_files.py` へ移す） | — | — | — | — |
| `plugins/ndf/src/ndf/core/merge_files.py` | 新設 | 作り直しの規則を読み、衝突したパスへ当てはめる | `pathspec` | `Rule`・`Rules`・モジュール | `parse_rules`・`rule_errors`・`protected`・`match_conflicts`・`conflict_marker_paths`・`index_changes` |
| `plugins/ndf/src/ndf/ci_merge_files.py` | 新設 | 一時の作業場所で作り直しの入口を起動し、マージのコミットを作る | `core/merge_files`・`git`・`git_merge` | `Resolved`・モジュール | `resolve_conflicts`・`rules_at`・`rerun_env`・`trusted_root`・`unsafe_targets`・`_regenerate`・`_changed_paths`・`_index` |
| `plugins/ndf/src/ndf/ci_regenerate.py` | 新設 | 作り直し専用の入口。Landlock で書き込みを限ってから、登録した生成処理を関数として呼ぶ | `landlock`・`checks/spec_docs`・`domains/records/glossary` | モジュール | `REGENERATORS`・`main`・`restrict` |
| `plugins/ndf/src/ndf/ci_base_check.py` | 変更（#5231 で新設） | `git merge` が衝突したら作り直しを呼び、解けなければ `base_conflict` を返す | `ci_merge_files` | モジュール | `sync_base`・`run_base_sync`（変更） |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | `after` を参照と理由に分けて記録へ書く | `lane` | モジュール | `split_after`（新設）・`lane_payload`・`_resolved_after`・`change_lanes`・`_lane_changed_drafts`・`_replace_afters`・`_add_drafts`（変更）。削除: 触る場所と `merge_files` の同期の引数 |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | 変更 | `ndf lanes migrate` を足し、`set` の `--touches` を除く | `__init__` | モジュール | `migrate_docs`（新設）・`_cmd_migrate`（新設）・`_write_outputs`（新設）・`_cmd_set`（変更）。削除: `_read_merge_files`・`_warn_merge_files` |
| `plugins/ndf/src/ndf/progress/plan/cli_parser.py` | 変更 | `--after <先>=<理由>` を読み、`migrate` を登録する | — | モジュール | `after_arg`（新設）・`_migrate_parser`（新設）・`_set_parser`（変更） |
| `plugins/ndf/src/ndf/progress/plan/status_view.py` | 変更 | `after` を `{ref, reason}` で出し、`touches`・`kept_after` を除く | `lane` | モジュール | `after_items`（新設）・`_lane_items`（変更）。削除: `_kept_after` |
| `plugins/ndf/src/ndf/progress/plan/external.py` | 変更 | 外のオーガナイザーのレーンから `touches` と重なりを除く | — | モジュール | `lane_values`（変更）。削除: `lane_overlaps` |
| `plugins/ndf/src/ndf/progress/gate/lane_notice.py` | 変更 | 外のレーンの欄だけを書き、重なりの知らせを書かない | `external` | モジュール | `_put_lane_and_notices`（変更） |
| `plugins/ndf/src/ndf/progress/plan/run.py`・`run_decide.py`・`run_acts.py`・`run_snapshot.py`・`run_state.py`・`run_merged.py` | 変更 | 観測・順序・外す・比較から外すの手を除き、割り当てで `after` を書かず、旧い重なりの知らせを閉じる | `lane`・`__init__` | `Retire`（新設）・モジュール | `retire_overlaps`（新設）・`_overlaps_to_retire`（新設）・`_after_retire`（新設）・`write_assign`（変更）。削除: `observe_touches`・`release_touches`・`order_overlap`・`lift_order`・`write_release`・`_touches_due`・`_after_touches`・`_touch_moves`・`_after_release`・`_orders`・`_after_order`・`_lifts`・`_after_lift`・`with_lifts`、`Touches`・`Order`・`Lift`・`Release`、`RunState.touches_every`・`touched` |
| `plugins/ndf/src/ndf/progress/plan/release_assemble.py` | 変更 | 起動の前に世代の PR を積める・出し直し・先送りに分け、本番が動いた世代を組み直す | `release_shared` | `Precheck`（新設）・`Judged`（新設）・`Verdict`（新設）・モジュール | `precheck`（新設）・`_judge_request`（新設）・`_reused`（新設）・`_restack`（新設）・`_start`・`_rebuild_ended`・`_assembling_seen`・`next_assembly`・`_blocker`・`_write_started`・`_dispatch`（変更） |
| `plugins/ndf/src/ndf/progress/plan/release_ports.py` | 変更 | 組み立ての前の確かめの Git の操作と、本番の先頭の読み取りをインターフェースにする | `adapters/git_merge`・`git` | `_Real`・`_Prober`（新設） | `_Real.prober`（新設）・`_Prober.fix_base`・`_Prober.moved`・`_Prober.try_merge`・`_Prober.close`（新設） |
| `plugins/ndf/src/ndf/progress/plan/release_shared.py` | 変更 | インターフェースの型 `Ports` に、組み立ての前の確かめのインターフェースを足す | — | `Ports` | `Ports.prober`（欄を新設） |
| `plugins/ndf/src/ndf/progress/plan/files.py` | 変更 | 旧い形の計画を断る文に移行のコマンドを出す | — | モジュール | `_checked`（変更）。`plan_kind`・`_json_of` は移行のコマンドが読むだけ |
| `plugins/ndf/src/ndf/progress/gate/release.py` | 変更 | `base_conflict` の出し直しで、流し直しを記録してから元のリクエストを閉じ、ID ごとに 1 本だけ動かす | `store`・`lane` | モジュール | `_reflow`（新設）・`_sync_also`（新設）・`_hand_over`（新設）・`launch_reflows`（新設）・`ReflowPorts`（新設）・`_reissue`（変更） |
| `plugins/ndf/src/ndf/progress/store.py` | 変更 | 流し直しの記録を書き読みし、上限の名前を替える | — | モジュール | `put_reflow`・`pending_reflows`・`mark_reflowed`・`accept_reflow`・`reflow_accepted`（新設）・`PEERS`（`TOUCHES` を改名）・`_pg_engine`（読む上限の名前を `PEERS` にする） |
| `plugins/ndf/src/ndf/domains/release/assemble.py` | 変更 | `Target` に `base_sha` を持たせる | — | `Target` | `Target.base_sha`（欄を新設） |
| `plugins/ndf/src/ndf/domains/release/cli_args.py` | 変更 | `--base-sha` を受ける | — | モジュール | `base_sha_arg`（新設） |
| `plugins/ndf/src/ndf/domains/release/cli.py` | 変更 | `cmd_assemble` に `--base-sha` を登録し、`Target.base_sha` へ渡す | `cli_args`・`assemble` | モジュール | `cmd_assemble`（変更）・コマンドと引数の登録の表（変更） |
| `plugins/ndf/src/ndf/domains/release/pull_pins.py` | 変更 | 渡された本番の SHA と本番の先頭を照らし、違えば組まない | `git` | `BaseMoved`（新設）・`Target` | `pin_pulls`（変更）・`_production_and_landed`（変更） |
| `plugins/ndf/src/ndf/domains/settings/renames.py`・`cli.py` | 変更 | 文字列の `workflow.merge_files` の要素を、承認の手順で消す | `contracts/settings_renames` | モジュール | `drop_string_merge_files`（新設）・`migrate`・`plan`・`apply`（変更） |
| `plugins/ndf/src/ndf/contracts/limits.py` | 変更 | 観測だけの欄を除く | — | `Limit` | 欄 `fetches`・`pages`・`skew` を除く |
| 契約と設定の JSON・手順書・`.ndf/project.json`・CD の workflow（モジュールマップの `contracts/` の行と、設計の結果の `.md`・`.yml`） | 変更・新設・削除 | 形と手順を宣言する | — | 設定 | 関数は無い（下の各小見出しの「宣言の変更」） |

## 計画の形

満たす決定: 決定 1・2・9、受け入れ条件 1・3・5、不変条件 I1・I3

分け方の理由: 形の約束の正本はスキーマなので、コードに同じ検査を写さない。理由の必須（I3）の「空白だけでない」はスキーマの `pattern` で書けるので、スキーマに置く（決定 2）。

### 宣言の変更

| ファイル | 変えること |
| --- | --- |
| `contracts/workflow/parallel-plan.schema.json` | レーンの `touches`・`touches_from_design` を除く。`after` の `items` を `{"ref": string, "reason": string(pattern "\\S")}`（`additionalProperties: false`・両方 `required`）にする |
| `contracts/workflow/sprint-plan.schema.json` | 作業の `touches` を除く。作業の `after`（文字列）は変えない |
| `contracts/workflow/progress.json` | 事象の種類 `touches_found`・`touches_retry`・`touches_compared`・`merge_files_set`・`default_order_kept`・`default_order_checked` の行は消さずに残す。旧い記録を読むときに、種類の表に無い事象として形の検査に当たらないようにするためである。書く手はこの変更で無くなり、畳み込みの表（`fold._PLAN_FOLDS`）からも外すので、表に無い種類として読み飛ばされる（今の `_fold_plan_event` の振る舞い）。行の `summary` に「#5629 で書かなくなった」と書く |

| `contracts/schemas/io/lanes.args.schema.json` | `set` の `touches` を除き、`after` を `{ref, reason}` の並びにする。`migrate` の引数（`files`・`out`）を足す |
| `contracts/schemas/io/lanes.result.schema.json` | `status` のレーンの `touches`・`kept_after` を除き、`after` を `{ref, reason: string \| null}` にする。`migrate` の結果（`outputs`・`empty_reasons`）を足す |
| `contracts/domains/ndf-files.json` | 外のオーガナイザーのレーンの欄から `touches` を除く |

旧い形を断る文は、計画のファイルをスキーマで確かめる `progress/plan/files.py` の `_checked` が出す。誤りの位置が `after` の文字列か `touches`・`touches_from_design` のときは、文の末尾に案内を足す。足すのは「`ndf lanes migrate` で新しい形へ移す」である（`_checked` は引数を変えない）。

### 単体テストの観点

| 対象 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `parallel-plan.schema.json` | `{ref, reason}` の `after` を持つ計画が通る | `reason` が 1 文字 | `reason` が空白だけ・`after` が文字列・`touches` を持つ計画は断られる |
| `sprint-plan.schema.json` | 作業の `after` の文字列が通る | `after` が空 | 作業の `touches` は断られる |

## 計画の規則と待ち

満たす決定: 決定 1・2・8、受け入れ条件 2・3・5・6・10、不変条件 I1・I2・I3

分け方の理由: `after` を参照の並び（`LaneSpec.after`）と理由の対応（`LaneSpec.after_reasons`）に分けて持つ。記録の形（決定 8 の `after` と `after_reasons`）と同じ分け方にすると、畳み込みが変換を持たずに済む。待ちから除く組は今の `default_after` を使い、待ちを求める関数を 1 つ（`waited_after`）にして、待ちの判定と `ndf lanes status` が同じ関数を通る。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `waited_after` | `progress/lane/waits.py` | 新設 | `(spec: LaneSpec) -> tuple[str, ...]` | レーンの `after` から、自動で足した組（`spec.default_after` の `ref`）を除いた参照を、設定の順に返す |
| `implementation_wait` | `progress/lane/waits.py` | 変更 | `(view: PlanView, lanes: Lanes, lane: str, key: str) -> list[str]`（変えない） | `waited_after` のうち満たしていない参照だけを返す。触る場所の待ちを足さない |
| `after_reason_errors` | `progress/lane/rules.py` | 新設 | `(after: Sequence[str], reasons: Mapping[str, str]) -> list[str]` | 人が計画のファイルかコマンドの引数で渡した `after` のうち、理由が無いか空白だけの参照ごとに「after の <参照> に理由が無い（I3）」を返す |
| `LaneSpec.after_reasons` | `progress/lane/types.py` | 新設（欄） | `Mapping[str, str]`、既定は空 | 参照 → 理由。理由を持たない旧い記録の参照は鍵を持たない |
| `_changed_spec` | `progress/lane/fold.py` | 変更 | `(spec: LaneSpec, body: Mapping[str, Any], actor: str) -> LaneSpec` | `after` を書いた `lane_changed` で、`after`・`after_reasons`・自動で足した組を求め直す。`touches` を読まない |
| `_default_after` | `progress/lane/fold.py` | 変更 | `(pairs: tuple[DefaultAfter, ...], body: Mapping[str, Any], before: tuple[str, ...], after: tuple[str, ...]) -> tuple[DefaultAfter, ...]` | 今の規則は 2 つある。`rule: "default_order"` を持つ `lane_changed` を読むと、足した参照を自動で足した組に足す。オーガナイザーが `rule` を持たない `lane_changed` で `after` を書き直すと、自動で足した組を空にする（その時点の `after` をすべて人が書いたものとして扱う）。これに、付け替え（`MOVED` あり）の引き継ぎ（`_moved_after`）を足す。`LIFT_RULE` の枝は除く |
| `_moved_after` | `progress/lane/fold.py` | 新設 | `(pairs: tuple[DefaultAfter, ...], before: tuple[str, ...], after: tuple[str, ...], moved_from: str) -> tuple[DefaultAfter, ...]` | 付け替え（`lane add --replace` で行を別のレーンへ移し、ほかのレーンの `after` を移した先の行へ書き直すこと）の記録で、書き直す前と後の `after` を比べ、移した先の行への参照が自動で足したものかを決める。決め方は下の「付け替えで 1 つになった参照の由来」にある |
| `_assigned_after` | `progress/lane/fold.py` | 新設 | `(body: Mapping[str, Any], actor: str) -> tuple[DefaultAfter, ...]` | 書き手が `model.WORKFLOW_ACTOR` で `idle` を持つ `lane_added` なら、`after` の参照をすべて自動で足した組にして返す。ほかは空 |
| `_inherited_after` | `progress/lane/fold.py` | 新設 | `(body: Mapping[str, Any], moved_from: Optional[str], source: Optional[LaneSpec]) -> tuple[DefaultAfter, ...]` | 付け替えで足したレーンの `lane_added` から、移した元のレーンの自動の参照を写したものを返す。見分け方は下の「付け替えで足したレーンの見分け方」にある |
| `replaced_rows` | `progress/lane/fold.py` | 新設 | `(events: Mapping[str, Sequence[model.Event]]) -> dict[str, str]` | レーンごとの事象のうち、付け替えで取り消した行の `row_cancelled` を探し、移した先のレーンの名前 → 移した元の行（`x/r2` の形）の対応を返す。旧い記録の見分けに使う |
| `fold_plan` | `progress/lane/fold.py` | 変更 | 引数に `moves: Mapping[str, str] = {}`（`replaced_rows` の結果）を足す | `lane_added` を畳み込むときに、`moved_from` を記録から、無ければ `moves` から読んで `_inherited_after` へ渡す |
| `read_view` | `progress/lane/__init__.py` | 変更 | 引数は変えない | 読み込んだレーンの事象から `replaced_rows` を求める。`moved_from` の無い旧い `lane_added` に当たる対応があるときだけ、読み込み済みの計画の事象を `moves` 付きで畳み込み直す。DB の読み取りは増やさない |

付け替えで 1 つになった参照の由来: `_replace_afters` は、移した元のレーン全体への参照 `x` と、移した行への参照 `x/r2` の両方から、移した先の行への参照 `y/r1` を作り、重複を除いて 1 つにする。2 つの参照の由来が違うときは、人が書いた依存を優先する。自動の側に合わせると、人が指定した依存が待ちから外れ、後続の行が移した先の行の完了前に実装を始めてしまうためである。

| 書き直す前の `after` にある参照 | `y/r1` の扱い | `y/r1` の理由（`after_reasons`） |
| --- | --- | --- |
| `x` か `x/r2` のどちらか 1 つでも人が書いたもの | 人が書いたもの（待つ） | 人が書いた参照の理由。両方を人が書いていれば、行を直に指す `x/r2` の理由を使い、それが無ければ `x` の理由を使う。`x` の理由は、残る参照 `x` にもそのまま付く。人が書いた参照のどれにも理由が無い（旧い記録の）ときは、`y/r1` も理由なしのまま引き継ぐ（下の「理由の無い旧い参照の付け替え」） |
| `x`・`x/r2` のうち、ある参照がすべて自動で足したもの | 自動で足した組に入れる（待たない） | 付けない |
| `x` も `x/r2` も無い（移した元のレーン `x` が、後ろの行のために移した先の行を待つ場合） | 人が書いたものと同じに扱う（待つ）。レーンの中の行の順序を保つための参照で、触る場所の予測から作ったものではないためである | 「行 x/r2 をレーン y へ移した（元の行の順序を保つ）」 |

この表は、書き込み（`_replace_afters` が `after_reasons` を作る）と読み取り（`_moved_after`）の両方で使う。`_moved_after` は、書き直す前の `after` と自動で足した組だけから決めるので、旧い版が書いた付け替えの `lane_changed` にも同じ規則が効く。

理由の無い旧い参照の付け替え: 旧い版の記録にある人の参照には、理由が無いものがある。付け替えでは、この参照の待ちを保ち、理由なしのまま引き継ぐ。書き方は、`after` に参照を書き、`after_reasons` にはその参照のキーを書かない（空の文字列も入れない）。`ndf lanes status` には `reason: null` で出る。足すレーンが元のレーンの `after` を写すときも同じである。

- 理由の必須の検査（`after_reason_errors`）は、人が計画のファイルかコマンドの引数で渡した `after` だけに当てる。`_replace_afters` が作った参照には当てない。付け替えは人が前に書いた依存の指し先を変えるだけで、新しい依存を足さないためである。一律に検査すると、旧い計画のレーンを付け替えられなくなる
- 仕組みが決まった文の理由を補うことはしない。人が意味の依存として理由を書いたのか、後から見分けられなくなるためである（設計書の決定 9 と同じ理由）
- 引き継いだ後に `ndf lanes set --after` で `after` を書き直すときは、人が渡す値なので、理由を求める

付け替えで足したレーンの見分け方: 付け替えで足したレーン `y` の `after` には、移した元のレーン `x` の満たされていない `after` の写しが入る。これまでの `_add_drafts` は、通常の追加と付け替えの追加を同じ書き手 `organizer` の `lane_added` で書き、移した元を残していなかった。ほかのレーンの `after` が変わらない付け替えでは、`moved_from` を持つ `lane_changed` も書かれない。そのため、書き手や後続の `lane_changed` では見分けず、次のように決める（詳細設計で決めた）。

| 記録 | 見分け方 | 自動で足した組に入れる参照 |
| --- | --- | --- |
| この設計の版が書く `lane_added` | `_add_drafts` が、付け替えのときだけ `moved_from`（移した元の行）と `auto_after`（写した自動の参照の並び。空でも書く）を `lane_added` に足す。旧い版のプロセスは、この 2 つのキーを読まずに済む | `auto_after` の参照。足すレーンの計画に人が同じ参照を書いていれば、`auto_after` に入れず、人の理由を使う |
| 旧い版が書いた `lane_added`（`moved_from` が無い） | 付け替えは必ず同じトランザクションで移した元の行を取り消し、レーン `x` の事象に `row_cancelled` と理由「行 x/r2 をレーン y へ移す」を残す。`replaced_rows` は、書き手が `organizer` で、理由がこの文と完全に一致し、文の中のレーンと行がその事象のものと同じときだけ対応に入れる | `lane_added` の時点で `x` の自動で足した組に入っていた参照のうち、`y` の `after` にあるもの |
| 旧い版が書き、上の `row_cancelled` も無い `lane_added` | 通常の追加として扱う | 無い（すべて人が書いたものとして待つ） |

旧い記録では、足すレーンの計画に人が書いた参照が、写した自動の参照と同じだったかどうかは残っていない。この場合は自動の参照として扱う。コマンドが同じ参照を必ず足すので、人が重ねて書く必要は無く、人が書いたとみなすと付け替えたレーンがすべて無関係な作業を待ち続けるためである。意味の依存だったときは、オーガナイザーが `ndf lanes set --after` で理由と一緒に書き直せば、待ちに戻る。

- `_default_after`
  - 事後条件: 返す組のどの `ref` も `after` にある（今の I38 を保つ）
- `waited_after`
  - 事後条件: 返す並びは `spec.after` の部分列である

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `after_reason_errors` | 理由の無い `after` | 計画の書き手が理由を書かなかった | `after_reason_errors` | 呼び出し元（`plan/__init__.py` の書き込み）が `Refused` で断る | 「after の <参照> に理由が無い（I3）」、終了コードは今の `Refused` と同じ | 何も書かない。理由を書いて打ち直せる |
| `_default_after`・`_assigned_after` | 旧い記録に `ref`・`row` が無い `default_order` | #5298 より前の記録 | `_default_after` | 今と同じく追わない（組に入れない） | 無し | 無し |
| 畳み込み全体 | 廃止した種類の事象 | 版上げの前の記録 | `progress.json` の `ignored` | 読み飛ばす（決定 8） | 無し | 無し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `waited_after` | 自動で足した組を除いた参照が設定の順で返る | 組が空なら `after` のまま。`after` が全部組なら空 | — |
| `implementation_wait` | 同じファイルを触る 2 本のレーンで `after` が無ければ空 | 満たした `after` は返さない | — |
| `after_reason_errors` | 全参照に理由があれば空 | 理由が 1 文字 | 理由の無い参照・空白だけの理由ごとに 1 件 |
| `_default_after`・`_moved_after`・`_assigned_after` | 設計書のテスト設計「決定 8・旧い `after` の境界」「旧い割り当て」「付け替え」のイベントの列を再生した結果 | 付け替えの後にオーガナイザーが書き直すと組を手放す | `ref`・`row` の無い旧い記録を読んでも止まらない |
| `_moved_after` の由来の優先 | `x` と `x/r2` がどちらも自動なら、`y/r1` も自動で足した組に入る | 人が書いた `x` と自動の `x/r2` から作った `y/r1` は、待ちに残る。人が書いた `x/r2` と自動の `x` でも同じ | どちらも無い `after` へ足した `y/r1`（移した元のレーンの後ろの行のため）は待ちに残る |
| `_inherited_after`・`replaced_rows` | 新しい記録では `auto_after` の参照だけ、旧い記録では `row_cancelled` の理由から求めた元のレーンの自動の参照だけが、自動で足した組に入る。ほかのレーンの `lane_changed` が無い付け替えでも同じ | `auto_after` が空なら組も空。移した元のレーンの前の行への参照 `x/r1` は待ちに残る | 理由の文が違う `row_cancelled` だけがある `lane_added` は通常の追加として扱い、参照をすべて待つ |
| 畳み込み | `touches_found` などを含む記録を畳み込める | — | — |

## 計画のコマンド

満たす決定: 決定 2・8、受け入れ条件 3・5、不変条件 I1・I3

分け方の理由: 計画のファイルと CLI は `{ref, reason}` を受け、記録へは参照の並びと理由の対応に分けて書く（決定 8）。分ける関数を 1 つ（`split_after`）にし、`lanes init`・`set`・`lane add`・`row add` のどれもこれを通す。作業の名前から行のキーへの置き換え（`_resolved_after`）は参照だけに当て、理由は置き換えた後の参照へ付け替える。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `split_after` | `progress/plan/__init__.py` | 新設 | `(items: Sequence[Mapping[str, Any]]) -> tuple[list[str], dict[str, str]]` | `{ref, reason}` の並びを、参照の並びと参照 → 理由の対応に分ける。同じ参照が 2 回あれば `Refused` |
| `lane_payload` | `progress/plan/__init__.py` | 変更 | 引数は変えない | `lane_added` の値に `after`（参照）と `after_reasons` を書き、`touches`・`touches_from_design` を書かない |
| `_resolved_after` | `progress/plan/__init__.py` | 変更 | 引数は変えない | 参照を行のキーへ置き換え、理由を置き換えた後の参照へ付け替える。`after_reason_errors` の誤りも同じ `Refused` に載せる |
| `_lane_changed_drafts` | `progress/plan/__init__.py` | 変更 | 引数は変えない | `lane_changed` に `after` と `after_reasons` を書く |
| `_replace_afters` | `progress/plan/__init__.py` | 変更 | 戻り値に理由の対応を足す: `-> tuple[list[str], dict[str, list[str]], dict[str, dict[str, str]]]` | 付け替えで書き直した参照に、元の参照の理由を引き継ぐ。由来の違う参照が 1 つになるときは、「付け替えで 1 つになった参照の由来」の表で、人が書いた側の理由を引き継ぐ。足すレーンが待つ参照のうち、元のレーンの前の行を指すものには「行 x/r2 をレーン y へ移した（元の行の順序を保つ）」を付け、元のレーンの `after` を写したものには元の理由を付ける。元の参照に理由が無ければ、理由なしのまま返し、断らない |
| `_add_drafts` | `progress/plan/__init__.py` | 変更 | 引数に `auto_after: Sequence[str]` を足す | 付け替えの `lane_added` に `moved_from` と `auto_after` を書く。付け替えの `lane_changed` には、これまでの `moved_from` に加えて `after_reasons` を書く |
| `change_lanes` | `progress/plan/__init__.py` | 変更 | 引数 `how.merge`（`merge_files` の同期）を除く | 書き込みの前に `merge_files` を同期しない。I13 を当てない |
| `after_arg` | `progress/plan/cli_parser.py` | 新設 | `(value: str) -> dict[str, str]` | `<先>=<理由>` を最初の `=` で分けて `{ref, reason}` にする。`=` が無いか理由が空白だけなら `argparse.ArgumentTypeError` |
| `_set_parser` | `progress/plan/cli_parser.py` | 変更 | 引数は変えない | `--touches` を除き、`--after` の型を `after_arg` にする |
| `_cmd_set` | `progress/plan/cli.py` | 変更 | 引数は変えない | `touches` を読まず、`after` を `{ref, reason}` の並びで渡す |
| `after_items` | `progress/plan/status_view.py` | 新設 | `(spec: LaneSpec) -> list[dict[str, Any]]` | `waited_after(spec)` の参照ごとに `{ref, reason}` を返す。理由の無い参照は `reason: None` |
| `_lane_items` | `progress/plan/status_view.py` | 変更 | 引数は変えない | `after` に `after_items` を載せ、`touches`・`kept_after` を載せない |

`split_after` の同じ参照の拒否は詳細設計で決めた。参照 → 理由の対応に 2 つの理由を持てないためで、計画を書く人に 1 つへまとめさせる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `after_arg` | `=` が無い・理由が空白だけ | 旧い形の値 | `after_arg` | 引数の読み取りで止める | 「--after は <先>=<理由> の形で書く」、引数の誤りの終了コード | 打ち直せる |
| `split_after` | 同じ参照が 2 回 | 書き手の誤り | `split_after` | `Refused` | 「after の <参照> が 2 回ある」 | 何も書かない。打ち直せる |
| `_resolved_after` | 理由の無い `after` | I3 | `after_reason_errors` | `Refused`（置き換えの誤りと一緒に全件を載せる） | 「after の <参照> に理由が無い（I3）」。`--from` のファイルでは今の `quote=False` と同じく位置で書く | 何も書かない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `split_after` | 並びの順を保って分かれる | 空の並び | 同じ参照が 2 回 |
| `after_arg` | `lb=API を使う` が `{ref: "lb", reason: "API を使う"}` | 理由に `=` を含む（最初の `=` で分ける） | `=` が無い・理由が空白だけ |
| `_resolved_after` | 作業の名前を置き換えた参照に理由が付く | — | 理由の無い参照が断られる |
| `_lane_changed_drafts` | 記録の `after` が文字列の並び、`after_reasons` が対応 | — | — |
| `_replace_afters`・`_add_drafts` | 付け替えた参照に元の理由が付き、`lane_added` に `moved_from` と `auto_after` がある | 人が理由付きで書いた `x` と自動の `x/r2` から作った `y/r1` に、`x` の理由が付く。足すレーンの計画に人が書いた参照は `auto_after` に入らない。旧い記録の理由の無い人の参照 `x/r2` を付け替えると断られず、`y/r1` が待ちに残り、`after_reasons` に `y/r1` のキーが無い | 通常の `lane add` の `lane_added` には `moved_from`・`auto_after` が無い。足すレーンの計画に人が書いた理由の無い `after` は、付け替えのときも断られる |
| `after_items` | 理由付きの参照が出る | 旧い記録の参照が `reason: None` | 自動で足した組は出ない |

## 耐久ワークフロー

満たす決定: 決定 1・3・8、受け入れ条件 1・4、不変条件 I4・I7

分け方の理由: 手（`Act`）と判定（`run_decide`）と耐久ステップ（`run.py`）の今の分け方に合わせ、旧い知らせを閉じる手 `Retire` を 1 つ足す。開いた `touches_overlap` のキーは、今のスナップショット（`run_snapshot.with_progress` の `overlaps`）が既に運んでいるので、読み取りを足さない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Retire` | `progress/plan/run_acts.py` | 新設 | `NamedTuple(keys: tuple[str, ...])` | 閉じる重なりの知らせのリクエストのキー |
| `_overlaps_to_retire` | `progress/plan/run_decide.py` | 新設 | `(snap: Snapshot) -> Optional[Retire]` | スナップショットの開いた `touches_overlap` があれば、そのキーをすべて持つ `Retire` を返す |
| `_after_retire` | `progress/plan/run_decide.py` | 新設 | `(state: RunState, act: Retire, value: dict[str, Any], policy: Policy) -> loop.Next[Act, RunState]` | 閉じた後に読み直しへ戻る |
| `retire_overlaps` | `progress/plan/run.py` | 新設（耐久ステップ） | `(spec: dict[str, Any], keys: Sequence[str]) -> dict[str, Any]` | 計画の排他の中で、まだ開いているキーだけを理由「重なりの知らせを廃止した（#5629）」で閉じる |
| `write_assign` | `progress/plan/run.py` | 変更 | `(conn: Any, plan_id: str, act: Assign) -> dict[str, Any]`（引数 `observed` を除く） | 足すレーンの `after` を空にし、`touches`・`touches_from_design` を書かない |
| `assign_idle` | `progress/plan/run.py` | 変更 | 引数は変えない | `write_assign` を `observed` 無しで呼ぶ |

- `retire_overlaps`
  - 事後条件: 渡したキーのリクエストはすべて閉じている（先に閉じていたものは書き直さない）
  - 副作用: 計画の DB へ `request_closed` を書く

削除する手と判定は、モジュールマップの `run*.py` の行に挙げたものである。`RunState.touches_every`・`touched` と `limits` の `parallel-run.touches` を読む箇所も除く。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `retire_overlaps` | 書き込みの失敗 | DB の接続 | 耐久ステップ | 今の耐久ステップと同じく再試行する | 無し | 再実行できる（開いているキーだけを閉じる） |
| `retire_overlaps` | 旧い版の耐久ワークフローが同じ知らせを開き直す | 版上げの途中 | 次の観測の `_overlaps_to_retire` | 次の読み直しで閉じる（I7） | 無し | 無し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_overlaps_to_retire` | 開いた知らせのキーをすべて持つ | 開いた知らせが無ければ None | — |
| `retire_overlaps` | 旧い記録の知らせが閉じ、計画が完了できる | 先に閉じたキーを渡しても書かない | — |
| `write_assign` | 足したレーンの `after` が空 | 終わっていないレーンがあっても空 | — |
| 手の並び | `after` を書く手（順序・外す）と観測の手が判定の結果に現れない | — | — |

## 実装の待ちが解けた行の drift

満たす決定: 決定 4、受け入れ条件 6

分け方の理由: 設計の結果の触るファイルは `core/design_results.scope_of` が読む。`drift` を求める関数を 1 つにして、Git の取得の後（排他の外）で読む。排他の中で Git を読まない今の約束を保つためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `drift_of` | `progress/lane/__init__.py` | 新設 | `(paths: Optional[Sequence[str]], scope: Optional[Sequence[str]]) -> Optional[list[str]]` | 変わったパスのうち、設計の結果の触るファイルに当たるものを昇順で返す。`scope` が None（読めない）なら `paths` をすべて返す。`paths` が None なら None |
| `_read_base` | `progress/lane/__init__.py` | 変更 | 戻り値の `_Fetched` に `scope: Optional[tuple[str, ...]]` を足す | 待ちが解けた行だけ、設計の結果の触るファイルを `scope_of(row.issues(), tree)` で読む。`DocsUnreadable` と `files=None` は `scope=None` にする |
| `_begin_locked` | `progress/lane/__init__.py` | 変更 | 引数は変えない | `drift` を `drift_of(got.paths, got.scope)` で求める |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_read_base` | 設計の結果を読めない | 設計の結果を持たないモード・文書が無い・Git の時間切れ | `scope_of` の `DocsUnreadable` か `files=None` | 既定値で続ける（`scope=None` で変わったファイルをすべて載せる。決定 4） | `drift` が全ファイルになる | 無し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `drift_of` | 触るファイルに当たるパスだけが昇順で返る | `scope` が空なら空 | `scope` が None なら全パス、`paths` が None なら None |

## 外のオーガナイザーのレーン

満たす決定: 決定 1、受け入れ条件 1

分け方の理由: 外のオーガナイザーはファイルで状態を交換するので、ファイルの欄から `touches` を除き、重なりの判定（`lane_overlaps`）を消すだけにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `lane_values` | `progress/plan/external.py` | 変更 | `(lane_name: str, machine_id: str, after_proposed: list[str], at: str) -> dict[str, Any]` | 引数 `touches` を除き、レーンの欄に `touches` を書かない |
| `_put_lane_and_notices` | `progress/gate/lane_notice.py` | 変更 | `(root: Path, name: str, machine_id: str, version: str) -> None` | レーンの欄だけを書き、重なりの知らせを書かない |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_put_lane_and_notices` | 書き込みの失敗 | 権限・容量 | 今と同じ | 今と同じ | 今と同じ | 今と同じ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `lane_values` | 欄に `touches` が無い | — | — |
| `_put_lane_and_notices` | 重なるレーンがあっても知らせのファイルを書かない | — | — |

## マージのプラン

満たす決定: 決定 5、受け入れ条件 8

分け方の理由: 分岐の正本はテンプレートの `on_cause` なので、コードに分岐を書かない。`base_merged` の後の `push` を別の `id` で置き、`next` を CI にする（設計書の「push の後に確かめ直さない理由」）。

### 宣言の変更

| ファイル | 変えること |
| --- | --- |
| `contracts/templates/merge.json` | 先頭を `{"use": "base-check", "args": ["--require-pushed"], "on_cause": {"base_merged": "push-merged", "base_conflict": "base-sync"}, "on_unknown": "conflict-check"}` にする。`--require-pushed` は、#5231 がレビューと CI の待ちの直前の 3 か所に付ける指定と同じである。直後の `ci` は push 済みの HEAD を前提にするので、この先頭も「直後に push が保証されない箇所」に当たる。`ok` は次の `ci` へ進む。`ci` のステップに `"args": ["--base", "{{base}}"]` を足す。`{"use": "push", "id": "push-merged", "on_fail": "fix-push", "next": "ci"}` を足す。`conflict-check` は「確かめられない」の行き先として残す |
| `contracts/templates/parts/steps.json` | 部品 `merge` に任意の引数 `--reflow {{reflow}}`（流し直しの元のリクエストの ID。空なら付けない）を、部品 `base-sync` に任意の引数 `--also {{also}}`（取り込む相手の SHA。空なら付けない）を足す。部品 `ci` は変えない（`--base` は `merge.json` だけが渡す） |

`base-check` の「確かめられない」は、#5231 の結果 JSON で `ok` に理由（`unknown`）を添えた形である。テンプレートで分けられない場合は、`on_unknown` の代わりに `conflict-check` を `ok` の次に置く形にする。`base-check` の結果に原因 `base_unknown` を足す形は採らない。どちらにするかは、#5231 の実装で `base-check` の結果の形が決まった後に、プランの展開のテストで決める（「未確認のまま残ること」）。

### 単体テストの観点

| 対象 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `merge.json` の展開 | `base-check` が先頭で、引数に `--require-pushed` を持つ。`base_merged` → `push-merged` → `ci`、`base_conflict` → `base-sync` | マージ先が `main` 以外の設定で、`ci` の引数に `--base <マージ先>` が入る | `ci` の結果を差し替えて `base_conflict` を返すと `base-sync` へ進む |
| 中断からの再開 | 先頭の `base-check` がマージのコミットを作った後、結果を書く前に止まったプランを再開すると、`base-check` の結果を `base_merged`（取り込み済み・未 push）に差し替えた展開で `push-merged` → `ci` へ進む | push の後に再開すると `ok` で `ci` へ進む | — |

`--require-pushed` で増える処理: 先頭の `base-check` 1 回あたり、`git merge-base --is-ancestor` が 1 回増える。追跡参照で push 済みと分からないときだけ、`git ls-remote` が 1 回増える（#5231 の `run_check` の「副作用」の値）。

## 作り直しの規則と base-sync

満たす決定: 決定 6、受け入れ条件 9、不変条件 I6

分け方の理由: 規則の読み取りと当てはめは Git を読まずに決まるので `core/merge_files.py` に置き、テストで表のように確かめる。一時の作業場所・プロセスの起動・コミットは `ci_merge_files.py` に置く。`sync_base` は衝突のときに `resolve_conflicts` を 1 回呼ぶだけにして、#5231 の取り込みの手順（設定の読み方・サブモジュール）に手を入れない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Rule` | `core/merge_files.py` | 新設 | `NamedTuple(paths: tuple[str, ...], run: tuple[str, ...], spec: pathspec.GitIgnoreSpec)` | 規則 1 つ。`run` は生成処理の名前の並び |
| `parse_rules` | `core/merge_files.py` | 新設 | `(raw: Sequence[Any], known: Collection[str]) -> tuple[Rule, ...]` | `workflow.merge_files` の値から規則を作る。`rule_errors` が誤りを返せば `ValueError` |
| `rule_errors` | `core/merge_files.py` | 新設 | `(raw: Sequence[Any], known: Collection[str]) -> list[str]` | 文字列の要素（`ndf settings migrate` を案内）・`known`（登録した生成処理の名前）に無い名前を持つ `run`・保護するパスを直に指す `paths`・作れないパターンを、要素の位置ごとに返す |
| `protected` | `core/merge_files.py` | 新設 | `(path: str) -> bool` | パスが `.ndf/` の下か、どの階層かの `AGENTS.md`・`CLAUDE.md` か |
| `match_conflicts` | `core/merge_files.py` | 新設 | `(rules: Sequence[Rule], conflicts: Sequence[Conflict]) -> Optional[tuple[Rule, ...]]` | 衝突したパスに保護するパスが無く、どれも両側に中身がある内容の衝突で、どれかの規則に当たるときだけ、当たった規則を設定の順に重複なく返す。ほかは None |
| `conflict_marker_paths` | `core/merge_files.py` | 新設 | `(blobs: Mapping[str, bytes], sizes: Mapping[str, int]) -> tuple[str, ...]` | パスごとのマーカーの長さ n（`sizes` に無ければ 7）で、中身のどれかの行が `<` を n 個・`>` を n 個・`\|` を n 個並べた後に空白か行末が続く形で始まるパスを返す。`=` を n 個並べた行は Markdown の見出しの下線と区別できないので見ない |
| `index_changes` | `core/merge_files.py` | 新設 | `(before: Mapping[str, IndexEntry], after: Mapping[str, IndexEntry], conflicts: Collection[str]) -> tuple[tuple[str, ...], tuple[str, ...]]` | 衝突したパスの外で、生成処理の前と後の index の項目が違うパスと、衝突したパスのうち後の index に通常のファイルの blob（ステージ 0、モード `100644` か `100755`）が無いパスを返す |
| `resolve_conflicts` | `ci_merge_files.py` | 新設 | `(g: Git, base_sha: str, conflicts: Sequence[Conflict]) -> Resolved` | マージ先の SHA の設定から規則を読み、当たれば一時の作業場所で作り直してマージのコミットを作り、レーンの作業場所をそこへ進める。当たらないか失敗すれば、理由を返す（レーンの作業場所は衝突の状態のまま） |
| `rules_at` | `ci_merge_files.py` | 新設 | `(g: Git, sha: str) -> tuple[Rule, ...]` | `git show <sha>:.ndf/project.json` の `workflow.merge_files` を `parse_rules(…, ci_regenerate.REGENERATORS)` で読む。ファイルかキーが無ければ空 |
| `trusted_root` | `ci_merge_files.py` | 新設 | `() -> Path` | `ndf.__file__` の 2 つ上のディレクトリの絶対パス（信頼する読み込み元） |
| `rerun_env` | `ci_merge_files.py` | 新設 | `(parent: Mapping[str, str], root: Path, unsafe: Sequence[Path], tmp: Path) -> dict[str, str]` | `PYTHON` で始まる変数を除き、`PYTHONSAFEPATH=1`・`PYTHONPATH=<root>`・`PYTHONNOUSERSITE=1`・`TMPDIR=<tmp>` を置き、`PATH` から相対パスと `unsafe` の中を指す要素を除いた環境を返す |
| `_regenerate` | `ci_merge_files.py` | 新設 | `(where: Path, allowed: Sequence[Path], names: Sequence[str], env: Mapping[str, str], launch: Launch) -> Optional[str]` | 入口の子を 1 回だけ起動する。引数は `[sys.executable, "-m", "ndf.ci_regenerate", "--root", <where>, "--allow", <実体パス>, ..., "--", <名前>, ...]`。`close_fds=True`・標準入力は `/dev/null`・標準出力と標準エラーはパイプで起動する。0 以外で終われば、終了コードと標準エラーの末尾を理由として返す |
| `REGENERATORS` | `ci_regenerate.py` | 新設（定数） | `Mapping[str, Callable[[Path], None]]` | 登録した生成処理。`write-spec`（`checks/spec_docs.py` の生成を `write_spec=True` で呼ぶ）と `glossary-render`（`domains/records/glossary.render(root, check=False)`）の 2 つ |
| `main` | `ci_regenerate.py` | 新設 | `(argv: Sequence[str]) -> int`（`python -m ndf.ci_regenerate` の入口） | 最初に `restrict` を呼ぶ。失敗すれば生成処理を呼ばず 3 を返す。成功すれば、名前の順に `REGENERATORS[名前](root)` を呼び、例外が出ればその名前と例外を標準エラーに書いて 1 を返す |
| `restrict` | `ci_regenerate.py` | 新設 | `(allowed: Sequence[Path], ll: LandlockApi) -> Optional[str]` | Landlock の ABI が 3 以上かを確かめ、下の「Landlock の権限」の規則で自分に張る。張れなければ理由を返す。`ll` は `landlock`（LIB3）を包む口で、テストで差し替える |
| `unsafe_targets` | `ci_merge_files.py` | 新設 | `(where: Path, paths: Sequence[str]) -> tuple[str, ...]` | 衝突したパスのうち、それ自身か途中のディレクトリがシンボリックリンクのもの、または実体パスが一時の作業場所の外になるものを返す |
| `_changed_paths` | `ci_merge_files.py` | 新設 | `(g: Git) -> tuple[str, ...]` | 一時の作業場所で、作業ツリーが index と違うファイル（`git diff --name-only -z`）と追跡していない新しいファイル（`git ls-files --others --exclude-standard -z`）を返す |
| `_index` | `ci_merge_files.py` | 新設 | `(g: Git) -> dict[str, IndexEntry]` | `git ls-files -s -z` を 1 回打ち、パスとステージごとのモードと blob を返す |
| `Resolved` | `ci_merge_files.py` | 新設 | `NamedTuple(commit: Optional[str], reason: Optional[str])` | 作ったマージのコミット（解けなければ None）と、解けなかった理由 |
| `sync_base`・`run_base_sync` | `ci_base_check.py` | 変更 | `sync_base` に `also: Sequence[str] = ()` を足し、`ndf ci base-sync` が `--also <SHA>` を受けて渡す | `also` があれば、マージ先より先に取り込む（「レーンの出し直しの受け口」の「同じリクエストの PR どうしの衝突の解き方」）。マージ先の `git merge` が衝突したら、未解決のパスを `Conflict` にして `resolve_conflicts` を呼ぶ。コミットができれば `ok`、できなければ原因 `base_conflict` と `reason` を返す |

`Conflict` は `(path: str, both: bool)` の組で、`both` は両側（スプリントブランチとマージ先）に中身がある内容の衝突かを表す。`git ls-files -u` のステージ番号（2 と 3 の両方があるか）から `ci_merge_files.py` が作る。`IndexEntry` は `(mode: str, blob: str, stage: int)` の組である。`Launch` は `subprocess.run` と同じ引数を取る起動の手で、テストで差し替える（詳細設計で決めた。設計書の「確かめ方」のとおり、テストで子のプロセスを起動しないため）。

- `resolve_conflicts`
  - 事前条件: レーンの作業場所は `base-sync` の `git merge` が衝突で止まった状態（`MERGE_HEAD` がある）
  - 事後条件: `commit` があれば、レーンの作業場所の HEAD は `commit` で、`MERGE_HEAD` も未解決の index も無い。`commit` が無ければ、レーンの作業場所は未解決の index と衝突のマーカーを持つ作業ツリーのままで、修正担当が衝突を解ける（I6）。反映に失敗したときの戻し方は下の「レーンの作業場所への反映」にある
  - 副作用: `git worktree add --detach` で一時の作業場所を作って消す。入口の子を 1 回起動する。コミットを作れたときだけ、レーンの作業場所で `git merge --abort` と `git merge --ff-only --no-overwrite-ignore <commit>` を打つ
- `_regenerate`
  - 事前条件: `trusted_root()` がレーンの作業場所と一時の作業場所の中に無い（呼ぶ前に `resolve_conflicts` が確かめる）。`unsafe_targets` が空（同じく呼ぶ前に確かめる）
  - 副作用: 入口の子を、作業ディレクトリを一時の作業場所にして起動する
- `main`
  - 事前条件: `restrict` より前に、書き込みのできるファイルを開かない。子に渡るファイル記述子は、起動の `close_fds=True` で標準入出力の 3 つだけである。標準入力は読み取りだけの `/dev/null`、標準出力と標準エラーは親へのパイプなので、Landlock の前に開いた書き込みのできる利用者のファイルは子に無い

一時の作業場所での手順は、次の順に打つ。生成処理の前に index を記録し、生成処理の後に作業ツリーと index の両方で変わったものを確かめる。index を解消した後に、コミットする中身（index の blob）で衝突のマーカーを確かめる。この順にすると、マージ先から取り込んだ変更を「生成処理が変えたファイル」に数えず、生成処理が index に直に登録した変更も見逃さない。

1. `git merge --no-commit --no-ff --no-overwrite-ignore <マージ先の SHA>` で、レーンの作業場所と同じ衝突を作る
2. 衝突したパスごとに `git checkout --theirs -- <パス>` でマージ先の側の中身を作業ツリーに置く。index は未解決（`U`）のまま残る
3. `unsafe_targets` が空でなければ、作り直さずに理由を返す
4. `_index` で生成処理の前の index を記録する
5. `_regenerate` で、当たった規則の生成処理を入口の子 1 回で呼ぶ
6. `_changed_paths` の結果が衝突したパスに収まり、`protected` に当たるものが無いかを確かめる（作業ツリーの側の確かめ）
7. `git add -- <衝突したパス>` で index を解消し、`_index` をもう一度打つ。`index_changes` で次の 3 つを確かめ、1 つでも当たれば `base_conflict` を返す。(1) ステージ 0 でない項目が残っている（規則に当たらない衝突が残った）。(2) 衝突したパスに通常のファイルの blob が無い（生成処理が消した・リンクやサブモジュールに替えた）。(3) 衝突したパスの外の項目が 4 の記録と違う（生成処理が `.ndf/project.json` などの変更を index に登録した）
8. `git check-attr -z conflict-marker-size -- <衝突したパス>` を 1 回打ってパスごとのマーカーの長さを読み、衝突したパスの index の中身を `git cat-file --batch` 1 回で読む。`conflict_marker_paths` が空であることを確かめる
9. `git write-tree` と `git commit-tree <ツリー> -p HEAD -p <マージ先の SHA>` でマージのコミットを作る。`git commit` を使わないのは、レーンのリポジトリのフックを起動しないためである

書き込みの遮断: 生成処理が書く先は、作業場所の設定や中身（スプリントブランチから取り込んだシンボリックリンク・`.ndf/project.json` の出力先など）で変わりうる。たとえば `ndf records glossary render` は `(root / p).write_text(...)` で書き、出力先のシンボリックリンクをたどる。生成処理の後に作業場所の中を見るだけでは、作業場所の外への書き込みを見つけられない。そこで、入口の子は、生成処理を呼ぶ前に、書き込みを許す実体パスの外への書き込みを Landlock で自分と子孫に禁じる。

| 許す実体パス | Landlock の規則 | 理由 |
| --- | --- | --- |
| 一時の作業場所（`os.path.realpath` で解いたパス） | 下の書き込みの権限をすべて許す（ディレクトリの規則） | 生成処理が作り直すファイルを書く |
| 一時の作業場所の Git のディレクトリ（`git rev-parse --absolute-git-dir` の実体パス） | 同上 | 生成処理の中の `git status` などが index を書き直す |
| この実行だけのために作った一時のディレクトリ（`TMPDIR` に渡す） | 同上 | `ruff` などが一時のファイルを書く |
| `/dev/null` | `WRITE_FILE` と `TRUNCATE` だけを許す（ファイルの規則） | `subprocess.DEVNULL` や `> /dev/null` で書く子（`ruff`・`git` など）が失敗しないため。`/dev/null` は書き込みを扱う文字デバイスで、許さなければ開けない |

Landlock の権限: Landlock は、規則で扱うと宣言した権限だけを制限し、宣言しない権限は制限しない。そこで、次の書き込みの権限をすべて扱うと宣言し、上の表の場所でだけ許す。読み取りと実行の権限は扱わない（生成処理は NDF の外のファイルも読むため）。根拠は [Linux カーネルの Landlock の文書](https://docs.kernel.org/userspace-api/landlock.html#filesystem-flags) である。

| 権限 | 入った ABI | 必須か |
| --- | --- | --- |
| `WRITE_FILE`・`REMOVE_DIR`・`REMOVE_FILE`・`MAKE_CHAR`・`MAKE_DIR`・`MAKE_REG`・`MAKE_SOCK`・`MAKE_FIFO`・`MAKE_BLOCK`・`MAKE_SYM` | 1 | 必須 |
| `REFER`（別のディレクトリへの改名とリンク） | 2 | 必須 |
| `TRUNCATE`（既存のファイルの切り詰め） | 3 | 必須。無ければ、許す場所の外の利用者のファイルを `truncate` で空にできる |
| `IOCTL_DEV`（デバイスへの ioctl） | 5 | ABI が 5 以上なら扱う。無くてもファイルの中身は変えられないので、必須にしない |

- 最低の ABI は 3 である。ABI が 3 より古いか、Landlock が無い（Linux 以外・無効にしたカーネル）・ライブラリを読み込めないときは、`restrict` が理由を返し、`main` は生成処理を呼ばずに終了コード 3 で終える。`_regenerate` はこれを理由「書き込みを遮断できない環境なので作り直さない」にし、修正担当へ渡す。遮断の無いまま生成処理を呼ぶ経路は持たない
- Landlock は張ったプロセスとその子孫に効き、シンボリックリンクをたどった先の実体で判定する。そのため、孫の `ruff` にも、リンクを通した書き込みにも効く
- Landlock は、張る前に開いたファイル記述子を制限しない。そのため、`main` は `restrict` を最初に呼び、子に渡るファイル記述子を標準入出力の 3 つに限る（上の `main` の事前条件）
- 外部のサービスへの書き込みは Landlock では止めない（LIB3 はネットワークの制限を扱わない）。止めるのは登録の表で、外部のサービスへ書く処理を `REGENERATORS` に入れない（設計書の「作り直し専用の入口」）
- 一時の作業場所の中に置いた `ndf/` を読まないよう、入口の子も `rerun_env` の環境で起動する

レーンの作業場所への反映: 一時の作業場所で作ったコミットを、次の順でレーンの作業場所へ反映する。反映が失敗しても、修正担当が元の衝突の状態から始められるようにする。

1. レーンの作業場所の HEAD が、作ったコミットの 1 つ目の親と同じかを確かめる。違えば反映せず、作業場所を変えずに理由を返す
2. `git merge --abort` を打つ
3. `git merge --ff-only --no-overwrite-ignore <commit>` を打つ。`--no-overwrite-ignore` は #5231 の `_merge_clean` と同じ指定で、マージ先が同じパスに足したファイルで、利用者の無視対象のファイルを上書きしない。一時の作業場所には利用者の無視対象のファイルが無いので、そこでの成功はこの上書きが起きないことを示さない
4. 3 が失敗したら、1 の HEAD のまま `git merge --no-commit --no-ff --no-overwrite-ignore <マージ先の SHA>` を打ち直す。同じ HEAD と同じマージ先の SHA なので、元と同じ未解決の index と衝突のマーカーができる。理由「作り直したコミットをレーンへ反映できない（<Git の理由>）」で `base_conflict` を返し、修正担当へ渡す
5. 4 の打ち直しも始まらなければ（無視対象のファイルの上書きなど）、#5231 の `sync_base` の同じ場合と同じく、原因 `precondition` と、移すべきパスを示す理由を返す

処理の回数: 作り直し 1 回あたり、Python の起動は入口の子の 1 回である（規則の数によらない）。Git の起動は、手順 4・7 の `git ls-files -s` が 2 回、手順 8 の `git check-attr` が 1 回、これまでの手順に加わる。比べた案は設計書の決定 6 の「起動の回数」の表にある。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `rules_at` | 設定を読めない | マージ先の設定が壊れている・規則の形が違う・登録に無い生成処理の名前 | `parse_rules` の `ValueError` | 呼び出し元へ返す。`resolve_conflicts` は作り直さず理由「マージ先の merge_files を読めない」 | `base-sync` が原因 `base_conflict`（終了コード 4）、`fix-base` へ | 一時の作業場所を作る前なので後始末は無い。再実行できる |
| `match_conflicts` | 当たらない | 保護するパス・片側の削除・規則の外のファイル | `match_conflicts` が None | 作り直さない | 同上。理由に当たらなかったパスを書く | 同上 |
| `resolve_conflicts` | 信頼する読み込み元が作業場所の中 | 作業場所から NDF を起動した | `trusted_root` と作業場所のパスの照合 | 作り直さない | 同上。理由「NDF の読み込み元が作業場所の中にある」 | 同上 |
| `resolve_conflicts` | 衝突したパスがシンボリックリンクを通る・実体が作業場所の外 | スプリントブランチがリンクを足した | `unsafe_targets` | 作り直さない | 同上。理由にそのパス | 同上 |
| `_regenerate` | 書き込みを遮断できない | Landlock の ABI が 3 より古い・Linux 以外・ライブラリを読めない | 入口の子の終了コード 3 | 作り直さない | 同上。理由「書き込みを遮断できない環境なので作り直さない」 | 一時の作業場所を消す。レーンの作業場所は変わらない |
| `_regenerate` | 生成処理が失敗した・入口を起動できない | 件数の基準を上げられない・生成処理の誤り・作業場所の外へ書こうとして Landlock に断られた | 終了コード 1・`OSError` | 残りの生成処理を呼ばずに止める（入口の中で止まる） | 同上。理由に生成処理の名前と標準エラーの末尾 | 外のファイルは変わらない。一時の作業場所を消す |
| `resolve_conflicts` | 生成処理が範囲の外か保護するパスを変えた | 生成処理が別のファイルも書く・index に登録する | 手順 6 の `_changed_paths`、手順 7 の `index_changes` の (3)、`protected` | コミットしない | 同上。理由に範囲の外のパス | 同上 |
| `resolve_conflicts` | 衝突したパスの中身が無い | 生成処理が対象を消した・リンクに替えた | 手順 7 の `index_changes` の (2) | コミットしない | 同上。理由にそのパス | 同上 |
| `resolve_conflicts` | 作り直した後も衝突が残る | 規則に当たらない衝突が残った・生成処理がマーカーを残した | 手順 7 の `index_changes` の (1)、手順 8 の `conflict_marker_paths` | コミットしない | 同上。理由にマーカーの残ったパス | 同上 |
| `resolve_conflicts` | レーンの作業場所へ反映できない | 無視対象のファイルの上書き（`--no-overwrite-ignore`）・HEAD が動いた | `git merge --ff-only` の終了コード、HEAD の照合 | 元の衝突の状態を打ち直して戻す（「レーンの作業場所への反映」の 4） | 同上。理由に Git の理由 | 修正担当が元の衝突から解ける。打ち直しも始まらなければ原因 `precondition` |
| `resolve_conflicts` | 一時の作業場所を作れない・Git の失敗 | 容量・権限 | `GitError` | 作り直さずに理由を返す | 同上 | 一時の作業場所は `finally` で消す |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じレーンの `base-sync` の 2 回の起動 | レーンの作業場所 | 取らない。プランのステップは 1 つのレーンで 1 つずつ動く | 中断したら一時の作業場所が残りうる。次の `resolve_conflicts` は、名前に `ndf-merge-files-` の接頭辞を持つ残った一時の作業場所を `git worktree prune` で片付けてから作る |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `parse_rules`・`rule_errors` | `progress/lane/merge_files.build_merge_files` | 読んだ | パターンの作り方（`pathspec.GitIgnoreSpec.from_lines` と `re.error` の扱い）を移して使う。重なりの判定の部分は消す |
| `rules_at` | `domains/release/assemble._project_section` | `grep -rn "project.json" src/ndf/domains/release` | 使えない（`ci_*` から `domains` を import しない層の向き）。`git show` の 1 回を自分で打つ |
| `resolve_conflicts` | `progress/redo.py`・`units_invoke.py` の `git merge`/`merge --abort` | `grep -rn '"merge", "--abort"' src/ndf` | 手順だけ合わせる。どちらも一時の作業場所を作らないので関数は使えない |
| `rerun_env` | `adapters/git_merge.scratch_env` | 読んだ（#5231 の詳細設計） | 使えない（Git の設定を外す環境で、Python の探索先を扱わない） |
| `REGENERATORS` | `checks/spec_docs.check`・`domains/records/glossary.render` | 読んだ | 呼ぶ。`ndf check --write-spec` と `ndf records glossary render` と同じ生成を、サブコマンドの引数の読み取りを通さずに呼ぶ。`ci_regenerate.py` は `domains` を読むので、`ci_merge_files.py` からは名前の一覧だけを読む |
| `restrict` | NDF の中の書き込みの遮断 | `grep -rn "landlock\|sandbox" src/ndf` | 無い。`landlock`（設計書の LIB3）を `pyproject.toml` に版を固定して足し、その上に薄い口（`LandlockApi`）を置く |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `rule_errors` | `{paths, run}` の要素は誤り無し | 空の並び | 文字列の要素・登録に無い名前の `run`・`.ndf/` か `AGENTS.md` を直に指す `paths` |
| `protected` | `.ndf/project.json`・`a/b/AGENTS.md` が真 | `docs/AGENTS.md.bak` は偽 | — |
| `match_conflicts` | 全パスが規則に当たれば規則を返す | `*` の規則でも `.ndf/project.json` が衝突にあれば None | 片側の削除・規則の外のパスで None |
| `conflict_marker_paths` | `<<<<<<< ` で始まる行を持つパスを返す | `conflict-marker-size` が 10 のパスで、`<` を 10 個並べた行を返し、7 個の行は返さない。`=======` だけの行（見出しの下線）は返さない | — |
| `index_changes` | 衝突したパスだけが変わり、どれも通常のファイルなら空 | 衝突したパスのモードが `100755` でも通常のファイルとして数える | 衝突したパスの外の `.ndf/project.json` の blob が変わると返す。衝突したパスの項目が無い・`120000`（リンク）なら返す |
| `rerun_env` | 4 つの変数と絞った `PATH` | 親が `PYTHONPATH`・`PYTHONHOME` を持っても入らない | `PATH` の相対パスと作業場所の中の要素が除かれる |
| `resolve_conflicts` | 衝突したファイルがすべて規則に当たり、マージのコミットができる（起動の手を差し替える）。Git の打つ順が「一時の作業場所での手順」の 1〜9 と同じ | 生成処理が衝突したファイルだけを変える。マージ先から取り込んだ衝突の無い変更は範囲の外に数えない | 生成処理の失敗・範囲の外の変更・index に登録した範囲の外の変更・対象の削除・保護するパスの変更・index の中身に残ったマーカーでコミットせず、レーンの作業場所に衝突のマーカーが残る。スプリントブランチだけが足した規則は使われない。衝突したパスがシンボリックリンクを通れば作り直さない |
| `resolve_conflicts` の反映 | `merge --ff-only` に `--no-overwrite-ignore` が付く | HEAD が 1 つ目の親と違えば `merge --abort` を打たない | `merge --abort` の後に `merge --ff-only` が失敗すると、同じマージ先の SHA で `merge --no-commit --no-ff --no-overwrite-ignore` を打ち直し、`base_conflict` を返す。打ち直しも失敗すれば `precondition` |
| `unsafe_targets` | 通常のファイルは返さない | — | パス自身か途中のディレクトリがリンクなら返す |
| `_regenerate` | 規則が 2 つ当たっても入口の子の起動は 1 回で、引数の `--allow` に 3 つの実体パスと `/dev/null` を持つ。`close_fds=True` と標準入力の `/dev/null` で起動する | — | 終了コード 3 なら理由「書き込みを遮断できない環境なので作り直さない」 |
| `restrict` | Landlock の口を差し替え、ABI 3 で上の書き込みの権限をすべて扱い、3 つのディレクトリと `/dev/null` の規則を足して張る | ABI 5 なら `IOCTL_DEV` も扱う。`/dev/null` へ書く子（`subprocess.DEVNULL` で起動する `ruff` など）が使う規則が `/dev/null` にある | ABI 2 以下・作成の失敗・ライブラリの読み込みの失敗で理由を返し、張らない |
| `main` | `restrict` が成功すると名前の順に生成処理を呼ぶ | — | `restrict` が失敗すると生成処理を 1 つも呼ばず 3 を返す。生成処理の例外で残りを呼ばず 1 を返す |
| `sync_base` | 規則で解けると `ok` | 衝突が無ければ `resolve_conflicts` を呼ばない | 解けなければ原因 `base_conflict` |
| `sync_base` の `also` | 渡した SHA を取得し、マージ先より先にマージする（起動の手を差し替えて順を確かめる） | `also` が空なら今と同じ起動だけになる | `also` の取り込みが衝突すると、`resolve_conflicts` を呼ばずに原因 `base_conflict` を返す |

## 組み立ての前の確かめ

満たす決定: 決定 5、受け入れ条件 8、不変条件 I5

分け方の理由: 判定の順は `release_assemble.precheck` が持つ。判定の順とは、リクエストの順・リクエストの中の PR の順・出し直しと先送りの見分け・判定の使い回しである。Git に触れるのは、インターフェース `Prober` が開く確かめの口と、その口の操作（`fix_base`・`moved`・`try_merge`）だけにする。このうち Git を起動するのは、口を開くとき（`ls-remote` と取得）と `try_merge` だけである。インターフェースを差し替えれば、設計書のテスト設計の「I5」の行をすべて Git 無しで確かめられる。判定の記録は開始の記録（`release_assembly_started`）の欄 `precheck` に置き、次の世代の判定は前の開始の記録から使い回す。新しい事象の種類を足さないためである（詳細設計で決めた）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Judged` | `progress/plan/release_assemble.py` | 新設 | `NamedTuple(kind: str, top: Optional[str], stacked: tuple[str, ...], files: tuple[str, ...], pulls: tuple[str, ...], verdicts: tuple[Verdict, ...])` | 1 件のリクエストの判定。`kind` は `kept`・`returned`・`deferred`。`top` と `stacked` は `kept` のときの新しい仮の土台と、そこに積んだ PR の並び。`pulls` は、同じリクエストの PR どうしの衝突で出し直すときだけ、衝突の相手の PR と衝突した PR を `<番号>@<SHA>` で積んだ順に並べたもの（末尾が衝突した PR）。衝突に関わらない PR は入れない。ほかは空 |
| `Verdict` | `progress/plan/release_assemble.py` | 新設 | `NamedTuple(base: str, stacked: tuple[str, ...], pr: str, clean: bool, files: tuple[str, ...], old_git: bool)` | 1 つの PR の判定と使い回しのキー |
| `Precheck` | `progress/plan/release_assemble.py` | 新設 | `NamedTuple(base_sha: str, bundle: Bundle, deferred: tuple[str, ...], verdicts: tuple[Verdict, ...], old_git: bool, moved: tuple[int, ...])` | 確かめの結果。`bundle.prs`・`kept` には積めるリクエストだけを残す。`bundle.returned` には `base_conflict` の出し直しを、衝突したファイルと `Judged.pulls` を添えて足す。`moved` は、`ls-remote` で読んだ先端が照会で固定した SHA と違った PR の番号で、空でなければほかの欄は空のまま返す。SHA を読めないときは `moved` にせず、`_Real.prober` が `PortError` を上げる。PR が 0 本の世代では `moved` が常に空なので、読み取りの失敗を `moved` で表すと見分けられないためである |
| `precheck` | `progress/plan/release_assemble.py` | 新設 | `(bundle: Bundle, requests: Mapping[str, lane.Request], prober: Prober, memo: Sequence[Verdict]) -> Precheck` | `bundle.prs` の固定（`<番号>@<SHA>`。`release_shared.pin_of` の書式）から PR の番号と SHA の対応を作って口を開き、先端のずれた PR があれば何も判定せずに `moved` を返す。無ければ本番の先頭を固定し、`bundle.kept` のリクエストを順に `_judge_request` で判定して、積める・出し直し・先送りに分ける |
| `_judge_request` | `progress/plan/release_assemble.py` | 新設 | `(base: str, stacked: tuple[str, ...], top: str, pins: Sequence[str], prober: Prober, memo: Sequence[Verdict]) -> Judged` | 1 件のリクエストの PR を仮の土台へ順に積む。どれかが衝突したら、下の「衝突したリクエストの分け方」で出し直しか先送りかを決める。判定の前に、`memo` とこの観測で出した判定を `_reused` で引き、同じ入力の判定を 2 回打たない |
| `_reused` | `progress/plan/release_assemble.py` | 新設 | `(memo: Sequence[Verdict], base: str, stacked: tuple[str, ...], pr: str) -> Optional[Verdict]` | 3 つ組が同じ判定があれば返す |
| `_restack` | `progress/plan/release_assemble.py` | 新設 | `(base: str, stacked: tuple[str, ...], prober: Prober) -> Optional[str]` | 使い回しで済ませた PR を、固定した本番の SHA から積んだ順に `try_merge` で積み直し、一時のマージコミットを返す。積み直しで衝突すれば None |
| `_start` | `progress/plan/release_assemble.py` | 変更 | 引数は変えない | `_bundle` の結果の `bundle.kept` が空なら、`precheck` を呼ばない（本番ブランチの取得も打たない）。今と同じく出し直しだけを書き、外を読まずに観測を終える。空でなければ、`_blocker` の前に `precheck` を挟み、`Precheck.bundle` で続ける。開始の記録に `base_sha`・`precheck`・`deferred` を書く。`Precheck.moved` が空でなければ、開始の記録も出し直しも書かず、CD を起動せずに観測を終える（次の観測が照会し直す。`release_stuck` は開かない） |
| `_rebuild_ended` | `progress/plan/release_assemble.py` | 変更 | 引数は変えない | 組み直しでも、`bundle.kept` が空でなければ `precheck` を通し、前の開始の記録の `precheck` を `memo` に渡す。`bundle.kept` が空のときと `Precheck.moved` の扱いは `_start` と同じ |
| `_assembling_seen` | `progress/plan/release_assemble.py` | 変更 | 引数は変えない | 照会し直しで `moved` が偽で、開始の記録に `base_sha` があるときだけ、`ports.branch_head(<本番ブランチ>)` を 1 回読み、違えば `base_moved: True` を返す |
| `next_assembly` | `progress/plan/release_assemble.py` | 変更 | 引数は変えない | 実行が終わり版上げの PR が無いとき、`moved` か `base_moved` なら `restart`、ほかは `stuck` |
| `_blocker` | `progress/plan/release_assemble.py` | 変更 | 引数は変えない | 足りない入力の確かめに `base_sha` を足す |
| `_dispatch` | `progress/plan/release_assemble.py` | 変更 | 引数は変えない | 起動の入力に `base_sha`（開始の記録の値）を足す |
| `Prober` | `progress/plan/release_shared.py` の `Ports` の欄 `prober` | 新設（欄） | `Callable[[Mapping[int, str]], ContextManager[ProbeOps]]` | 照会で固定した PR の番号と SHA を受け、本番ブランチと PR の HEAD の SHA を読んで取得した確かめの口を開く |
| `_Prober.fix_base` | `progress/plan/release_ports.py` | 新設 | `(self) -> str` | `ls-remote` で読んだ本番ブランチの先頭の SHA を返す。Git を起動しない |
| `_Prober.moved` | `progress/plan/release_ports.py` | 新設 | `(self) -> tuple[int, ...]` | `ls-remote` で読んだ `refs/pull/<番号>/head` の SHA が、渡された固定の SHA と違う PR の番号を返す。Git を起動しない（下の「取得した SHA の読み方」） |
| `_Prober.try_merge` | `progress/plan/release_ports.py` | 新設 | `(self, onto: str, pr: str) -> MergeTry` | `onto` に `pr` をマージしてみる。merge-tree を使うのは、Git が 2.43.0 以上のときだけである（下の「merge-tree を使う Git の版」）。そのときは `merge_check(scratch, onto, pr)` を呼ぶ。第 1 引数を `onto` にするので、`--attr-source` は `onto`（積み上げ済みの土台）になる。CD は積み上げ済みの土台を取り出した作業ツリーでマージするので、同じ土台の `.gitattributes` を使う。2.43.0 より古いか版を読めないときは、最初の PR から、merge-tree を打たずに作業ツリーの `git merge --no-commit --no-ff` だけで判定する（衝突の有無によらない）。`AttrSourceUnsupported` を受けたときも、その PR から後ろを同じく作業ツリーで判定する。衝突が無ければ `git commit-tree <ツリー> -p <onto> -p <pr>` の一時のコミットを `MergeTry.commit` に入れる。一時の置き場は、最初の `try_merge` で初めて作る |
| `_Real.prober` | `progress/plan/release_ports.py` | 新設 | `(self, pins: Mapping[int, str]) -> Iterator[_Prober]`（`contextmanager`） | 計画のリポジトリのクローンで、本番ブランチと `refs/pull/<番号>/head` の SHA を `git ls-remote` 1 回で読み、`pins` と照らす。ずれが無ければ、読んだ本番の SHA と固定した PR の SHA を `git fetch` 1 回で取ってから `_Prober` を渡す。SHA を読めない・取得できなければ `PortError` を上げる。#5231 の `scratch_repo` は最初の `try_merge` で開き、抜けたら一時の置き場ごと消す |

衝突したリクエストの分け方: 先送りは、別のリクエストが先に本番へ入れば結果が変わる衝突にだけ使う。同じリクエストの PR どうしの衝突を先送りにすると、どの PR も先に本番へ入らないので、世代を進めても同じ衝突を繰り返す。そこで、仮の土台の上で衝突したら、ほかのリクエストの PR を除き、固定した本番の SHA の上へこのリクエストの PR だけを順に積み直して、次の順で分ける。

| 順 | このリクエストの PR だけを積んだ結果 | 分け方 |
| --- | --- | --- |
| 1 | すべて衝突しない（衝突の相手は別のリクエスト） | `deferred` |
| 2 | ある PR が衝突し、その PR は固定した本番の SHA の上だけでも衝突する | `returned`（`base_conflict`）。`pulls` は空 |
| 3 | ある PR が衝突し、その PR は固定した本番の SHA の上だけなら衝突しない（衝突の相手は同じリクエストの PR） | `returned`（`base_conflict`）。`pulls` に、衝突の相手の PR と衝突した PR を入れる |

3 のときの衝突の相手は、次のように絞る。関わらない PR まで相手に入れると、その PR の変更が、衝突を直すブランチへ混ざってしまうためである。

- 先に積んだ同じリクエストの PR が 1 本なら、その PR が相手である。判定は増えない
- 2 本以上なら、先に積んだ PR を 1 本ずつ、固定した本番の SHA の上へ単独で積み、その上で衝突した PR を判定する。衝突したものだけを相手にする。たとえば `a`・`b`・`c` の順で `b` と `c` だけが衝突するなら、`pulls` は `b`・`c` で、`a` は入らない
- どの 1 本とも衝突せず、合わせて初めて衝突するときは、先に積んだ PR のすべてを相手にする。どれか 1 本だけを取り込んでも衝突が解けないためである

同じ入力の判定は打ち直さない。判定は、固定した本番の SHA・その上に積んだ PR の並び・対象の PR の 3 つ組で決まる。仮の土台が固定した本番の SHA のまま（世代の先頭など、先に積んだ PR が無い）なら、衝突した判定は本番の SHA の上での判定と同じ 3 つ組なので、その結果をそのまま使い、Git を起動しない。仮の土台に同じリクエストの PR しか積んでいないときも、積み直しの 3 つ組がすべて同じになり、打つのは 2 と 3 を分ける本番の SHA の上だけの判定 1 回である。

取得した SHA の読み方: `_Real.prober` は、本番ブランチと PR ごとの完全な SHA を、`git ls-remote` の 1 回で読んでから、その SHA を指定して取得する。SHA の読み取りと取得を、この呼び出しの子プロセスの標準出力だけで完結させるためである。

取得の後にクローンの `FETCH_HEAD` を読む案は、次の 2 点で成り立たないので採らない。

- 同じクローンの別の取得が、いつでも `FETCH_HEAD` を書き直す。既存のリリース用の口（`release_ports.pushed_head`）も、同じ理由で `FETCH_HEAD` を読まない（PR 5319 の r4-3）
- `FETCH_HEAD` の行の取得先は、Git がリモート名（`origin`）を URL へ解決し、表示用に加工した値（認証情報を伏せ、末尾の `/` と `.git` を落とす）である（[Git 2.40 の実装](https://github.com/git/git/blob/v2.40.0/builtin/fetch.c#L1048-L1168)）。`git fetch` に渡したリモート名とは一致しない

`git fetch --porcelain` は、Git 2.38〜2.40 に無い（Git 2.41 で入った。[Git 2.41 のリリースノート](https://raw.githubusercontent.com/git/git/v2.41.0/Documentation/RelNotes/2.41.0.txt)）。通常の出力は短い SHA しか出さず、新しく取った参照では SHA を出さない（[Git 2.40 の fetch の仕様](https://git-scm.com/docs/git-fetch/2.40.0.html) の「OUTPUT」）。どちらも SHA の読み取りには使えない。

| 手順 | 打つもの | 決めること |
| --- | --- | --- |
| 1. SHA を読む | `git ls-remote <リモート名> refs/heads/<本番> refs/pull/<番号>/head …`（1 回） | リモート名は、既存の口と同じ `self.remote`（`origin` など）をそのまま渡す。出力の行は、名前が引数の参照と完全に同じものだけを読む（`ls-remote` は末尾の一致でも当たるため。`git_remote._fetch_by_sha` と同じ）。PR が 1 本も無いとき（全 PR が本番に入っている世代）は、本番ブランチだけを渡す |
| 2. ずれを見る | 打たない | 読んだ PR の SHA が、照会で固定した SHA と違う PR を `moved` にする。`moved` があれば、手順 3 を打たずに口を渡す |
| 3. 取得する | `git fetch <リモート名> <本番の SHA> <固定した PR の SHA> …`（`Git.fetch_commits`。1 回） | 参照の名前でなく SHA を指定するので、手順 1 と 3 の間に先端が動いても、判定に使う SHA のオブジェクトが確実に手元に来る |

手順 1 か 3 で失敗したときは、ずれとは分けて、`PortError` にして上げる。失敗とは、`ls-remote` の失敗、本番ブランチか PR の参照が出力に無い、SHA を指定した取得の失敗である。`_start`・`_rebuild_ended` は、取得の失敗と同じく `release_stuck` に理由を出し、CD を起動しない。`release_stuck` が開いている間は、世代の進みが `STUCK` になり、観測しても確かめを打ち直さない（今の `release_assemble.phase` の扱い）。照会し直しても直らない失敗（リモートが SHA の指定を受けないなど）を、理由を出さずに毎回の観測で繰り返さないためである。照会し直せば解けるずれ（`moved`）だけを、記録せずに次の観測へ回す。SHA を指定した取得をリモートが受けないときの理由は、既存の `git_remote.FetchUnsupported` の文面（Git の要件と直し方）に合わせる。

merge-tree を使う Git の版: `--attr-source` を付けた merge-tree を正しく打てるのは、Git 2.43.0 以上である。2.38〜2.40 は `--attr-source` を知らず、終了コード 129 で終わる。2.41・2.42 は `--attr-source` を受け付けるが、merge-tree が異常終了（segfault）することがある。この不具合は 2.43.0 で直った（[Git 2.43 のリリースノート](https://raw.githubusercontent.com/git/git/v2.43.0/Documentation/RelNotes/2.43.0.txt) の「"git merge-tree" used to segfault when the "--attr-source" option is used」）。2.41.1〜2.41.3 と 2.42.1〜2.42.4 のリリースノートにも、この修正は載っていない。そのため、`_Prober.try_merge` は次のように決める。

| Git の版 | 判定の方法 |
| --- | --- |
| 2.43.0 以上 | merge-tree（`merge_check`） |
| 2.43.0 より古い（2.41・2.42 を含む）、または版を読めない | 最初の PR から作業ツリーの `git merge`。`MergeTry.old_git` を真にする |

版は、最初の `try_merge` で `git --version` を 1 回打って読む。プロセスの中では、実行ファイルの実パス・更新時刻・大きさの組ごとに記録して使い回す。すべての判定を使い回す世代では `try_merge` を呼ばないので、版も読まない。

`MergeTry` は `NamedTuple(clean: bool, files: tuple[str, ...], commit: Optional[str], old_git: bool)` である。`Prober` を `Ports` の欄に足すのは、今の口の差し替えの形（`Ports` を丸ごとテストの値にする）に合わせるためである（詳細設計で決めた）。

一時の置き場での Git の起動: 確かめの口が打つ Git は、#5231 の `scratch_repo` と `Scratch` を土台にする。ただし、次の 3 点は #5231 の既定のままでは足りないので、口の側で決める。

| 決めること | 決め方 | 理由 |
| --- | --- | --- |
| 試算のオブジェクトの書き先 | `_Real.prober` が一時のディレクトリ D を作り、`D/objects/info/alternates` にクローンのオブジェクトの置き場の絶対パスを書いてから、`scratch_repo(objects=D/objects)` を開く。抜けたら D ごと消す | `scratch_repo` は `GIT_OBJECT_DIRECTORY` を渡された置き場に向ける。クローンの置き場を渡すと、merge-tree・commit-tree・`git merge` が書くツリーとコミットがクローンに残り、ガベージコレクションまで消えない（Value 6）。alternates にすれば、クローンのオブジェクトは読むだけで、書くのは D だけになる |
| 一時のコミットの作成者 | `commit-tree` を打つときだけ、環境に `GIT_AUTHOR_NAME`・`GIT_AUTHOR_EMAIL`・`GIT_AUTHOR_DATE`・`GIT_COMMITTER_NAME`・`GIT_COMMITTER_EMAIL`・`GIT_COMMITTER_DATE` を足す。値は名前 `ndf-precheck`、メール `ndf-precheck@invalid`、日時 `1970-01-01T00:00:00Z` に固定する | 一時の置き場は利用者と system の Git の設定を読まず、親の環境も引き継がない。そのため、Git が作成者を自動で検出できない環境では、`commit-tree` が失敗する（設定を隔離した `git var GIT_AUTHOR_IDENT` の失敗で確かめた）。日時も固定すると、同じツリーと親から同じ SHA のコミットができる |
| 古い Git の作業ツリーでの起動 | 作業ツリーは `Scratch.run` で `git worktree add --detach <W> <土台>` を打って足す。その後の `git merge --no-commit --no-ff`・`git diff --name-only --diff-filter=U -z`（衝突したファイル）・`git write-tree` は、`Scratch.env` から `GIT_DIR` だけを除いた環境で、作業ディレクトリを W にして `Scratch.launch` で起動する。設定を読まない変数（`HOME`・`GIT_CONFIG_GLOBAL`・`GIT_CONFIG_NOSYSTEM`）と `GIT_OBJECT_DIRECTORY` は残す。抜けるときは `git worktree remove --force <W>` を打つ（失敗しても D ごと消える） | `Scratch.run` は `GIT_DIR` を bare の置き場に固定し、作業ディレクトリも置き場にする。そのままでは、足した作業ツリーとその index を対象にできない。`GIT_DIR` を外せば、W の `.git` ファイルが指す作業ツリー専用の index を、3 つの操作が同じく使う |

`git merge` はコミットを作らない（`--no-commit`）が、作業ツリーの操作にも同じ作成者の変数を足す。Git の版によって作成者を確かめることがあるためである。

判定の使い回しと土台の復元: `Verdict` が持つのは判定と 3 つ組だけで、一時のマージコミットは持たない。一時のコミットは前の観測の一時の置き場ごと捨てているので、次の観測には残っていない。そこで、使い回しで済ませた PR の後ろに判定し直す PR が来たときだけ、土台を積み直す。

| 世代の並び | Git の操作 |
| --- | --- |
| すべての PR が `_reused` に当たる | `ls-remote` 1 回と取得 1 回と `fix_base` だけ。一時の置き場を作らないので `git init` も打たない。merge-tree・commit-tree・作業ツリーのマージも打たない |
| k 本目で初めて当たらない | `_restack` が、1〜k-1 本目のうち積めると判定済みの PR を、固定した本番の SHA から `try_merge` で積み直して土台を作る。その後、k 本目以降を通常どおり判定する。積み直しの回数は、使い回しが無いときに打つ回数を超えない |
| 積み直しで衝突した（記録と食い違う） | 使い回しをやめ、その PR から後ろを判定し直す |

- `precheck`
  - 事後条件: 返す `bundle.prs` の PR は、固定した `base_sha` と、それより前に積めると判定した PR の上で衝突しない。1 件のリクエストの PR は、全部が `prs` にあるか、1 本も無い。出し直しと先送りが同じリクエストに当たれば出し直し
  - 副作用: `prober` を通じて Git を起動する（すべての判定が `_reused` で当たれば、`ls-remote` と取得のほかは起動しない）
  - 事前条件: 呼び手は `bundle.kept` が空でないときだけ呼ぶ。`bundle.prs` のどの PR も、`ls-remote` で読んだ先端が固定した SHA と同じである。違えば判定せずに `moved` を返す。`bundle.prs` が空（全 PR が本番に入っている）でも呼んでよく、そのときは本番の SHA だけを読む
- `_Real.prober`
  - 副作用: `git ls-remote` 1 回と、ずれが無いときだけクローンへの SHA を指定した `git fetch` 1 回。最初の `try_merge` のときだけ、一時の置き場の作成（`git init` 1 回）と、抜けるときの削除。プロセスで初めての `try_merge` のときだけ `git --version` 1 回。2.43.0 より古い Git のときだけ作業ツリーの作成と削除
  - 事後条件: 抜けた後、試算で書いたオブジェクトは残らず、クローンのオブジェクトの置き場は変わらない（取得のオブジェクトを除く）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_Real.prober` | `ls-remote` で読んだ PR の先端が固定した SHA と違う | 照会と `ls-remote` の間に PR が更新された | `_Prober.moved` | 失敗にしない。`precheck` が何も判定せず `moved` を返し、`_start`・`_rebuild_ended` は何も書かずに観測を終える | 無し（次の観測で照会し直す） | 一時の置き場は作っていない。再実行できる |
| `_Prober.try_merge` | `commit-tree` の失敗 | 作成者の変数の欠け（固定値を渡すので起きない想定）・容量 | 終了コード | `PortError` | `release_stuck` に理由 | 一時の置き場を消す |
| `_Real.prober` | SHA の読み取りか取得の失敗 | 通信・本番ブランチか PR の参照が `ls-remote` の出力に無い・リモートが SHA を指定した取得を受けない | `GitError`・`FetchUnsupported` | ずれ（`moved`）とは分け、`PortError` にして上げる。`_start`・`_rebuild_ended` が `release_stuck` を開き、起動しない（I5） | `ndf lanes status` の `release_stuck` に理由 | 一時の置き場を消す。次の観測で再実行できる |
| `_Prober.try_merge` | Git が 2.43.0 より古い・版を読めない | 2.38〜2.40 は `--attr-source` が無い。2.41・2.42 は `--attr-source` 付きの merge-tree が異常終了することがある | `git --version` の読み取り | 失敗にせず、最初の PR から作業ツリーの `git merge` だけで判定する。`MergeTry.old_git` を真にする | `ndf lanes status` のリクエストに古い Git の警告 | 無し |
| `_Prober.try_merge` | `AttrSourceUnsupported` | 版を読み違えた（2.43.0 以上と読めたのに `--attr-source` を知らない） | `merge_check` | 失敗にせず、その PR から後ろは作業ツリーの `git merge` だけで判定する。`MergeTry.old_git` を真にする | 同上 | 無し |
| `_Prober.try_merge` | ほかの `GitError` | 衝突でない merge-tree の失敗 | `merge_check` | `PortError` で上げる。世代を `release_stuck` にする | 同上 | 一時の置き場を消す。再実行できる |
| `_Prober.try_merge` | 作業ツリーの `git merge` の失敗（衝突でない） | 容量・権限 | 終了コード | `PortError` | 同上 | 作業ツリーは `finally` で消す |
| `_assembling_seen` | 本番の先頭を読めない | GitHub の失敗 | `ports.branch_head` の `PortError` | 今の観測の失敗と同じく、その観測を失敗にして次の観測で読み直す | 無し | 再実行できる |
| `_blocker` | CD の workflow に入力 `base_sha` が無い | 写しが古い | `ports.workflow_inputs()` | 起動を止める | `release_stuck` に「入力 base_sha が無い写し」の手順 | 写しを更新した後に再実行できる |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_judge_request` | リクエストの全 PR が仮の土台の上で衝突しない | `kept`。仮の土台を新しい土台にする |
| `_judge_request` | どれかの PR が衝突し、このリクエストの PR だけを本番の SHA の上へ積み直すとすべて衝突しない | `deferred`（結果を書かない） |
| `_judge_request` | どれかの PR が衝突し、積み直しでも衝突した PR が、固定した本番の SHA の上だけでも衝突する | `returned`（理由の種類 `base_conflict`、衝突したファイル） |
| `_judge_request` | どれかの PR が衝突し、積み直しでも衝突した PR が、固定した本番の SHA の上だけなら衝突しない | `returned`（理由の種類 `base_conflict`、衝突したファイル、衝突した同じリクエストの PR の並び `pulls`） |
| `_judge_request` | 同じリクエストで、別のリクエストとの衝突と、本番の SHA か同じリクエストの PR との衝突の両方がある | `returned`（積み直しで後者が見つかるため） |
| `next_assembly` | 実行が終わり版上げの PR が無い・`moved` | `restart`（本番の先頭を読まない） |
| `next_assembly` | 同上・`moved` が偽・`base_sha` があり本番の先頭が違う | `restart` |
| `next_assembly` | 同上・本番の先頭が同じか、`base_sha` が無い | `stuck` |

- 繰り返しの終わる条件: 世代のリクエストを並びの順に 1 回ずつ、リクエストの中の PR を 1 回ずつ判定して終わる
- 計算量の注意: Git の起動は、残すリクエストのある世代あたり `ls-remote` 1 回と取得 1 回（ずれた世代は `ls-remote` だけ）と、判定し直す PR があるときだけ `git init` 1 回である。残すリクエストが無い観測では取得も打たない。Git の版を読む `git --version` は、プロセスの中で最初の `try_merge` のときだけ 1 回打つ。PR 1 本あたりの回数は、Git の版で違う。衝突しない PR は、2.43.0 以上では merge-tree 1 回と commit-tree 1 回、2.43.0 より古い Git（2.41・2.42 を含む）では、作業ツリーの作成・`git merge`・`git write-tree`・作業ツリーの削除の 4 回と commit-tree 1 回である。衝突した PR の最初の判定は、2.43.0 以上では merge-tree 1 回、古い Git では作業ツリーの作成・`git merge`・`git diff`・作業ツリーの削除の 4 回である。衝突したときに増える分は次のとおりである。仮の土台が固定した本番の SHA のままなら 0 回である。ほかのリクエストの PR を積んでいて、リクエストの PR が 1 本なら、本番の SHA の上での判定 1 回分（merge-tree 1 回か、作業ツリーの 4 回）が増える。リクエストの PR が n 本なら、積み直しで最大 n 本分の判定（衝突しない PR は commit-tree も）と、衝突した PR の本番の SHA の上での判定 1 回分が増える。同じリクエストの PR どうしの衝突で、先に積んだ同じリクエストの PR が m 本（2 本以上）あるときは、相手を絞るために最大 2m 回分の判定が加わる（先に積んだ PR の単独の判定と、その上での衝突した PR の判定。同じ入力の判定は使い回す）（設計書の決定 5 の「処理の回数」）

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `BASE_SHA_INPUT` | 定数（CD の workflow の入力の名前 `base_sha`） | `progress/plan/release_assemble.py`（`DISPATCH_INPUT`・`PRS_INPUT` と並べる） | `"base_sha"` |
| `BASE_CONFLICT` | 定数（出し直しの理由の種類） | `contracts/causes/base_conflict.json`（既にある原因）の名前を読む | — |
| 開始の記録の `base_sha`・`precheck`・`deferred` | 記録の欄 | `release_assembly_started` の中身 | 旧い記録は欄を持たない（`base_sha` の無い世代は `stuck` の扱い。設計書の表の 3 の行） |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_start`・`_rebuild_ended` | 固定した本番の SHA・判定（積めた PR・出し直し・先送り）・古い Git で打ったこと | 開始の記録 `release_assembly_started` | 衝突したファイルの中身 |
| `precheck` | 古い Git の警告 | `ndf lanes status` のリクエストの `warnings` | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_Prober.try_merge` | `adapters/git_merge.merge_check`・`merged_tree` | 読んだ | `merge_check` を #5231 の形のまま使う（決定 7。引数は足さない）。`AttrSourceUnsupported` を受けたら merge-tree を打ち直さず、作業ツリーの `git merge` に切り替える。`merged_tree` は `--attr-source` の口が無いので使わない |
| `_Real.prober` | `domains/release/pull_pins.fetch_pull`・`gather.fetch` | `grep -rn "def fetch" src/ndf` | 使えない（`progress` から `domains` を読まない層の向き）。`refs/pull/<番号>/head` の取得の形だけ合わせる |
| `_Real.prober` の SHA の読み取り | `adapters/git_remote.fetch_ref`・`_fetch_by_sha`・`Git.fetch_commits` | 読んだ | `fetch_ref` は参照 1 つずつで、2.41 以上では `--porcelain` を使うので、そのままは使えない。2.41 より前の経路（`ls-remote` の名前の完全一致と、SHA を指定した `fetch_commits`）の形を、複数の参照へ広げて使う。`ls-remote` の読み取りは `release_ports.py` の中に置く。`git_remote` の関数は、1 つの参照を `--porcelain` の経路と一体で扱うので、分けて広げると `fetch_ref` の契約まで変わるためである。`FETCH_HEAD` は読まない（`pushed_head` と同じ方針） |
| Git の版の読み取り | `adapters/cli_floor.version` | 読んだ | 使えない（下限の表 `cli-floors.json` に行の無い名前は読まない。git の行を足すと、`--help` の見本の照らし合わせの対象になる）。記録のキー（実パス・更新時刻・大きさ）の考え方だけ合わせる |
| `precheck` | `bundle_of` | 読んだ | 前に呼び、その `kept` と `pins` を入力にする。照会を増やさない |
| `_assembling_seen` の本番の先頭 | `Ports.branch_head` | 読んだ | 使う（設計書の案 A の 1 回） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `precheck` | 衝突の無い世代はすべて積める。2 本目以降は一時のマージコミットを土台にする | 本番の先頭とだけ衝突するリクエストは出し直し、先に積んだ別のリクエストの PR とだけ衝突するリクエストは先送り | 2 本の PR のリクエストで 1 本だけ衝突すると、もう 1 本も渡らない。外したリクエストの PR は後ろの土台に積まれない |
| `_judge_request` の同じリクエストの衝突 | 同じリクエストの `a`・`b` がそれぞれ本番の SHA の上では積め、`a` の上で `b` が衝突すると、先送りでなく `returned`（`base_conflict`）になり、`pulls` が `a`・`b` の順に並ぶ | 先に別のリクエストの `x` を積んだ世代でも同じ結果になる。`b` が `x` とだけ衝突し、`a`・`b` だけなら積めるときは `deferred`。`a`・`b`・`c` の順で `b` と `c` だけが衝突すると、`pulls` は `b`・`c` で `a` を含まない。どの 1 本とも衝突せず合わせて初めて衝突すると、`pulls` は `a`・`b`・`c` になる | 次の世代で同じ SHA のまま判定しても `deferred` にならない |
| `_judge_request` の同じ入力 | — | 仮の土台が固定した本番の SHA のまま衝突すると、`try_merge` の呼び出しは 1 回だけで、`returned` になる（2.43.0 以上と古い Git の両方） | 別のリクエストの PR を積んだ土台で衝突したときだけ、本番の SHA の上の `try_merge` を呼ぶ |
| `_reused` | 世代のすべての PR で 3 つ組が同じなら、`try_merge` を呼ばない | `b` が出し直しになると、`c` は `a` だけの上で判定し直す。`a`・`b` が当たり `c` が当たらなければ、`a`・`b` を積み直してから `c` を判定する | 本番の SHA と PR の SHA だけが同じ判定は使わない。積み直しで衝突すれば、その PR から判定し直す |
| `_Prober.try_merge` | 衝突なしでツリーとコミットを返す。merge-tree の引数の `--attr-source` が `onto` | 版が 2.43.0 なら merge-tree を打つ。2.42.4・2.41.0・2.40.1 と、読めない版では、最初の PR から merge-tree を打たず作業ツリーのマージになる。`git --version` は 2 回目の `try_merge` と、同じプロセスの次の世代では打たない。2.43.0 と読めても 129 を返す起動の手で、その PR から後ろが作業ツリーのマージに切り替わる | 古い Git で、作業ツリーの `git merge` が `merge=union` で衝突なしなら積める。`-merge`・`binary` で衝突すれば積まない（merge-tree が衝突なしでも）。ほかの `GitError` は `PortError` |
| `precheck` の属性 | PR が `.gitattributes` に `merge=union` を足しても、土台の属性で衝突と判定する | 土台の `.gitattributes` の `merge=union` は、PR の変更が消していても効く（CD と同じ） | — |
| `precheck` のずれ | 固定した SHA と取得した先端が同じなら判定する | — | 1 本でも違えば `try_merge` を呼ばず、`moved` にその PR を入れ、判定・出し直し・先送りを返さない |
| `_start`・`_rebuild_ended` の残りなし | — | 照会ですべてのリクエストが出し直しになる（`bundle.kept` が空）と、出し直しだけを書き、`prober` を開かない（確かめの口を差し替えて、呼ばれないことを確かめる） | — |
| `_Real.prober` の SHA と取得 | 起動の手を差し替え、リモート名 `origin` を渡すと、`ls-remote` と `fetch` の引数の取得先が `origin` のまま。取得先が `https://github.com/o/r.git` の URL でも、引数にそのまま渡り、照合に使わない。`ls-remote` の出力から本番ブランチと各 PR の完全な SHA を読み、`fetch` の引数が読んだ本番の SHA と固定した PR の SHA になる | PR が 0 本（全 PR が本番に入っている世代）では、`ls-remote` の引数が本番ブランチだけで、`moved` は空、`fix_base` が読んだ SHA を返す。`refs/pull/1/head` を求めて `refs/pull/11/head` の行だけが返っても当てない | 固定した SHA と違う PR は `moved` に入り、`fetch` を打たない。`ls-remote` の失敗・本番ブランチの行が無い（PR が 0 本の世代を含む）・PR の行が無い・SHA を指定した取得の失敗は、`moved` にせず `PortError`。`moved` と `fix_base` を呼んでも Git を起動しない |
| `_Real.prober` | 試算のオブジェクトが一時のディレクトリにだけ書かれる（`scratch_repo` に渡す置き場と alternates の中身を、起動の手を差し替えて確かめる） | すべて使い回す世代では `git init` を打たない | `commit-tree` の環境に固定した作成者とコミッターの 6 つの変数がある。古い Git の作業ツリーでの `git merge`・`git diff`・`git write-tree` の環境に `GIT_DIR` が無く、作業ディレクトリが足した作業ツリー |
| `next_assembly` | 設計書のテスト設計「I5・本番の固定」の (1)〜(4) | `base_sha` の無い旧い開始の記録 | 1 で決まるときは `branch_head` を呼ばない |
| `_blocker` | 入力に `base_sha` があれば起動する | — | 無ければ起動せず、手順を示す |

## CD の組み立てと workflow

満たす決定: 決定 5、不変条件 I5

分け方の理由: 本番の先頭の取得は今 `pull_pins._production_and_landed` が行うので、`--base-sha` の照合もそこに置く。`assemble.py` は行数の上限に近いので、`Target` に欄を足すだけにする。`domains/release/cli.py` は 1,000 行ちょうどなので、引数の登録と `Target` への受け渡しは、今ある 2 行（登録の表の行と `dataclasses.replace` の行）を書き換えるだけにし、行を足さない。原因 `base_moved` は CD のログに出すだけで、耐久ワークフローへ運ばない（設計書の「入出力のコントラクト」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Target.base_sha` | `domains/release/assemble.py` | 新設（欄） | `Optional[str] = None` | 渡された本番の SHA |
| `base_sha_arg` | `domains/release/cli_args.py` | 新設 | `(p: argparse.ArgumentParser) -> None` | `--base-sha`（40 か 64 桁の 16 進。任意）を足す |
| 引数の登録 | `domains/release/cli.py` の `cmd_assemble` の登録（`cmd_assemble: (cli_args.target_args, cli_args.prs_arg)` の行） | 変更 | `(cli_args.target_args, cli_args.prs_arg, cli_args.base_sha_arg)` | `release-steps assemble` が `--base-sha` を受ける |
| `cmd_assemble` | `domains/release/cli.py` | 変更 | 引数は変えない | `dataclasses.replace(_target(args, remote), push_repo=..., prs=..., base_sha=args.base_sha)` で、受けた値を `Target.base_sha` へ渡す |
| `BaseMoved` | `domains/release/pull_pins.py` | 新設 | `class BaseMoved(AssembleError)`、`__init__(self, expected: str, actual: str)` | 原因 `base_moved` で組まないことを表す |
| `_production_and_landed` | `domains/release/pull_pins.py` | 変更 | 引数は変えない | `target.base_sha` があれば、取得した本番の先頭と比べ、違えば取り直さずに `BaseMoved` を上げる。取り直し（マージ済みの PR が辿れないとき）の後も同じ SHA で照らす |
| `pin_pulls` | `domains/release/pull_pins.py` | 変更 | 引数は変えない | `BaseMoved` を呼び元へそのまま上げる |

### 宣言の変更

| ファイル | 変えること |
| --- | --- |
| `contracts/causes/base_moved.json` | 原因 `base_moved`（CD が組まなかった。終了コードは `AssembleError` と同じ） |
| `skills/release/assets/workflows/ndf-release.yml`・`.github/workflows/ndf-release-reusable.yml` | 設計書の決定 5 の表の 4 か所に入力 `base_sha` を足す。組み立てのステップは `env` の `BASE_SHA` で受け、空でなければ `--base-sha "$BASE_SHA"` を足す |
| `skills/release/references/release-workflow.md` | 「入力 base_sha が無い写し」の手順を足す |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_production_and_landed` | 本番の先頭が `base_sha` と違う | 確かめと起動の間に本番へマージが入った | SHA の比較 | `BaseMoved` で止める | CD のログに原因 `base_moved`、終了コードは `AssembleError` と同じ | 何も作らない。耐久ワークフローが本番の先頭を読んで組み直す |
| `base_sha_arg` | 形の違う値 | 呼び手の誤り | `argparse` | 止める | 引数の誤り | 打ち直せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `cmd_assemble` | `--base-sha` を付けた `release-steps assemble` の引数で、`assemble.assemble` が受ける `Target.base_sha` がその値（組み立ての関数を差し替える） | `--base-sha` が無ければ `None` | — |
| `pin_pulls` | `base_sha` が本番の先頭と同じなら今と同じ結果 | `base_sha` が無ければ今と同じ | 本番の先頭が違えば `BaseMoved` で、PR を取得しない |
| `base_sha_arg` | 40 桁を受ける | 64 桁を受ける | 短い値を断る |

## レーンの出し直しの受け口

満たす決定: 決定 5、不変条件 I5

分け方の理由: 「記録を書いて閉じる」と「記録から起動・再開する」を 2 つの関数に分ける。記録を書いた後のどこで止まっても、次の読み直しが `launch_reflows` を打てば続くためである（設計書の「組み立ての前の確かめ」の手順 1〜3）。流し直しの記録はスプリントの記録（`store.py`）に置き、計画の DB には置かない。起動するのはレーンの側で、計画の DB の排他を取らずに済むためである（詳細設計で決めた）。

この節で守る約束は 3 つある。

| 約束 | 決め方 |
| --- | --- |
| 元のリクエストを閉じてから流す | 置き場が 2 つ（計画の DB の元のリクエストと、スプリントの記録の流し直しの記録）に分かれるので、1 回のコミットでは両方を確定できない。そこで、書く順を「流し直しの記録が先、元のリクエストを閉じるのが後」に固定する。途中で止まって残りうる状態は「記録があり、元のリクエストが開いている」だけになり、次の読み直しが閉じ直す。`launch_reflows` は、元のリクエストが閉じたと確かめてからでないと起動しない。そのため、別の観測が閉じる前の記録を読んでも、元のリクエストが開いたままのレーンで `base-sync` は始まらない |
| 同じ ID で動くプランは 1 本 | 起動の受理を、起動された子の側で 1 回の挿入にする（ID を主キーにし、実行の ID を持つ）。2 つの観測がどちらも起動しても、受理の記録を挿入できた子だけが進み、ほかの子は何もせずに終わる |
| 受理した実行は止まった所から続く（Value 3） | 記録は、受理した実行が終わるまで「未完了」のまま残す。次の観測は、受理した実行が終わっていなければ、その実行の ID で再開を頼む。再開はプランの実行の排他を取るので、動いている実行があれば何もしない。受理の直後、最初のステップの前に止まった実行も、再開で `base-sync` から始まる |

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_reissue` | `progress/gate/release.py` | 変更 | 引数は変えない | 出し直しの理由の種類が `base_conflict` なら `_reflow` へ渡し、提示を作り直さない。ほかは今のまま。元のリクエストが `_hand_over` で閉じられていれば、知らせ `pull_conflict` が開いている間は何もせず、閉じた後に、今の HEAD で提示とリクエストを作り直す |
| `_sync_also` | `progress/gate/release.py` | 新設 | `(pulls: Sequence[str], own: int) -> Optional[tuple[str, ...]]` | 同じリクエストの PR どうしの衝突で、レーンの PR（番号 `own`）のブランチへ取り込む相手の SHA を返す（下の「同じリクエストの PR どうしの衝突の解き方」）。`pulls` が空なら空、レーンの PR が `pulls` に無ければ None |
| `_hand_over` | `progress/gate/release.py` | 新設 | `(st: store.Store, q: Question, pulls: Sequence[str], files: Sequence[str]) -> dict[str, Any]` | レーンの PR が衝突に関わらないとき、計画の排他の中の 1 つのトランザクションで、オーガナイザーへの知らせ `pull_conflict` を開き、元のリクエストを理由を添えて閉じる（下の「レーンの PR が衝突に関わらないとき」） |
| `_reflow` | `progress/gate/release.py` | 新設 | `(st: store.Store, q: Question, ports: ReflowPorts) -> Optional[dict[str, Any]]` | `_sync_also` が None なら、流し直さずに `_hand_over` を呼ぶ。ほかは、先に、元のリクエストの ID をキーにした流し直しの記録を、取り込む相手の SHA を添えて「未完了」でスプリントの記録へ書く（同じ ID があれば書かない）。その後、計画の排他の中で、元のリクエストがまだ開いていれば理由を添えて閉じる。続けて `launch_reflows` を呼ぶ |
| `launch_reflows` | `progress/gate/release.py` | 新設 | `(st: store.Store, ports: ReflowPorts) -> list[str]` | 「未完了」の記録ごとに、下の「起動と再開の判定」の表で起動・再開・完了を決める。完了にした ID を返す |
| `ReflowPorts` | `progress/gate/release.py` | 新設 | `NamedTuple(closed: Callable[[str], bool], launch: Callable[[str, Sequence[str]], Optional[str]], resume: Callable[[str], bool], finished: Callable[[str], bool])` | 元のリクエストが閉じたか（計画の DB を読む）・起動・実行の ID での再開・実行が終わったかの口。テストで差し替える |
| `put_reflow` | `progress/store.py` | 新設 | `(conn: sa.Connection, request_id: str, sprint_id: str, also: Sequence[str]) -> bool` | 「未完了」の記録を、取り込む相手の SHA（`also`）と一緒に書く。同じ ID があれば書かず偽 |
| `pending_reflows` | `progress/store.py` | 新設 | `(conn: sa.Connection) -> list[tuple[str, tuple[str, ...]]]` | 「未完了」の ID と、取り込む相手の SHA の並び |
| `mark_reflowed` | `progress/store.py` | 新設 | `(conn: sa.Connection, request_id: str) -> None` | 記録を「完了」にする |
| `accept_reflow` | `progress/store.py` | 新設 | `(conn: sa.Connection, request_id: str, run_id: str) -> bool` | 起動された子が、最初のステップの前に、ID を主キーにした受理の記録を 1 回の挿入で書く。同じ ID が既にあれば挿入せず偽 |
| `reflow_accepted` | `progress/store.py` | 新設 | `(conn: sa.Connection, request_id: str) -> Optional[str]` | 受理した実行の ID。無ければ None |

`launch` は、マージのプランを `--from base-sync` と、部品 `merge` の引数 `reflow=<ID>`、部品 `base-sync` の引数 `also=<取り込む相手の SHA>` を付けて切り離して起動する。起動されたプランは、最初のステップを打つ前に `accept_reflow(ID, <実行の ID>)` を呼び、偽なら何もせずに終わる。`resume` は、受理した実行の ID でプランを切り離して再開する。再開されたプランは、その実行の排他を取れなければ（動いている実行がある）何もせずに終わり、取れれば止まったステップから続ける。`finished` は、その実行が終端（最後のステップを終えたか、失敗で終えた）に達したかを返す。

同じリクエストの PR どうしの衝突の解き方: レーンのブランチはマージ先とは衝突しないので、マージ先を取り込むだけの `base-sync` では衝突が現れず、流し直しても同じ出し直しを受ける。そこで、衝突の相手の PR の SHA だけを、レーンの PR のブランチへ取り込んで解く。取り込んだ後のブランチは相手の PR を含むので、次の世代ではどちらを先に積んでも、その 2 本は衝突しない。衝突に関わらない PR は `pulls` に入らないので、取り込まない。取り込んだ相手の PR を後で取り下げるときは、その変更がレーンのブランチに残るので、レーンのブランチでも打ち消しのコミットで戻す。両方を出すには、相手の変更に合わせた中身がどちらかのブランチに必要なので、この代償は避けられない。

| レーンの PR | `base-sync` で取り込む相手（`_sync_also`） |
| --- | --- |
| `pulls` の末尾（衝突した PR） | `pulls` の残りの PR（衝突の相手） |
| `pulls` の末尾でない（衝突の相手） | 衝突した PR |
| `pulls` に無い（衝突に関わらない） | 無い。レーンのブランチでは解けないので流し直さず、`_hand_over` で修正を引き継ぐ |

レーンの PR が衝突に関わらないとき: 修正できるのは、衝突した PR のブランチを持つ側である。レーンの承認ゲートの受け口は、オーガナイザーへ知らせを開いて修正を引き継ぎ、修正が済んだらリクエストを自動で作り直す。利用者の操作は求めない。

1. 受け口の `_hand_over` が、計画に種類 `pull_conflict` のリクエストを開く。中身は、衝突した PR とその相手の番号と SHA（`pulls`）・衝突したファイル（`files`）・待っているレーン（`lane`）・元のリクエストの ID（`id`）である。同じトランザクションで元のリクエストを閉じるので、途中で止まっても知らせだけが欠けることは無い。リクエストが開いたことは、ほかの知らせと同じくオーガナイザーの待ち（`ndf lanes wait`）へすぐに届く
2. オーガナイザー（AI）は、衝突した PR（`pulls` の末尾）のブランチを担当するレーンに、相手の PR の取り込みと衝突の修正を渡す。担当のレーンが動いていれば、そのレーンの conductor へ伝え、conductor が行を足して直す（`ndf lanes row add`）。終わっていれば、オーガナイザーが修正のレーンを足す（`ndf lanes lane add`）。渡された側は、そのブランチの作業場所で `ndf ci base-sync --also <相手の SHA>` を打ち、衝突を直して push する。push の後、オーガナイザーが `pull_conflict` を閉じる。手順は `parallel.md` の知らせの表に書く
3. 待っているレーンの次の観測は、`pull_conflict` が閉じたのを見て `_reissue` を進め、元の `prs` のすべての PR の今の HEAD を読んで、提示とリクエストを作り直す。新しいリクエストは次の世代の対象になる

`pull_conflict` は、`release_stuck` と違って組み立てを止めない。ほかのリクエストは、その間も組み立てへ進む。元のリクエストは閉じているので、直るまで世代の対象にならず、同じ衝突の判定も繰り返さない。直らないまま閉じられたときは、次の世代の確かめが同じ衝突を見つけ、知らせを開き直す。

取り込みは `ndf ci base-sync --also <SHA>`（1 つ以上）が行う。`sync_base` は、`--also` の SHA を `Git.fetch_commits` で取得し、マージ先より先に 1 つずつ `git merge --no-overwrite-ignore` する。衝突したら原因 `base_conflict` を返し、`fix-base` へ進む。このとき作り直しの規則は使わない。規則は承認を経たマージ先の中身を正として作り直すもので、相手の PR はまだ承認を経ていないためである。マージ先を後にするのは、`fix-base` の後に進む `push` → `base-check` がマージ先との衝突を確かめるので、途中で衝突しても取り込みが抜けないためである。取り込み済みの SHA は、もう一度渡されても何も変えない。先に積んだ PR が 2 本以上あり、途中の 1 本で衝突して残りを取り込めなかったときは、次の世代が残りの衝突を見つけて出し直す。1 回ごとに取り込んだ PR が増えるので、同じ衝突は繰り返さない。

起動と再開の判定（`launch_reflows`、「未完了」の記録 1 件ごと）:

| 元のリクエスト | 受理の記録 | 実行 | すること |
| --- | --- | --- | --- |
| 開いている | — | — | 何もしない（閉じるのは `_reflow` の側） |
| 閉じている | 無い | — | `launch(ID)` |
| 閉じている | ある | 終わった | `mark_reflowed(ID)` |
| 閉じている | ある | 終わっていない | `resume(<実行の ID>)`。動いていれば再開側が何もせずに終わる |

- `launch_reflows`
  - 事後条件: どの ID についても、ステップを打つプランは 1 本以下である（受理の挿入が 1 回しか成功せず、再開は実行の排他を取るため）。元のリクエストが開いている ID では起動も再開もしない
  - 副作用: プランを起動か再開する。記録を書く
- `accept_reflow`
  - 事後条件: 同じ ID で真を返すのは 1 回だけである。挿入と同じトランザクションで確定する

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `launch_reflows` | プランを起動できない | プロセスの起動の失敗 | `launch` が None | 記録を「未完了」のまま残す | 次の読み直しで起動し直す。結果の `warnings` に理由 | 再実行できる |
| `launch_reflows` | 起動した子が受理を書く前に止まる | 再起動 | 次の読み直しで受理の記録が無い | もう一度 `launch(ID)` を呼ぶ。前の子が後から受理を書こうとしても、挿入は 1 回しか成功しないので、ステップを打つのは 1 本だけ | 無し | 再実行できる |
| `launch_reflows` | 子が受理を書いた後、最初のステップの前に止まる | 再起動 | 次の読み直しで受理の記録があり、実行が終わっていない | `resume(<実行の ID>)` で `base-sync` から始める | 無し | 再実行できる |
| `launch_reflows` | 実行の途中で止まる | 再起動 | 同上 | `resume(<実行の ID>)` で止まったステップから続ける | 無し | 再実行できる |
| `launch_reflows` | 2 つの観測が同じ「未完了」を読んだ | 観測の重なり | 子の `accept_reflow` が偽・再開の排他を取れない | 遅れた子は何もせずに終わる | 無し | 冪等 |
| `launch_reflows` | 元のリクエストを閉じる前に、別の観測が記録を読んだ | 観測の重なり | `closed(ID)` が偽 | 起動しない。閉じた後の読み直しで起動する | 無し | 冪等 |
| `_reflow` | 記録を書いた後、元のリクエストを閉じる前に止まる | 再起動 | 次の読み直しで、元のリクエストが開いている | 記録は書かず（同じ ID がある）、元のリクエストを閉じて `launch_reflows` を呼ぶ | 無し | 冪等 |
| `_hand_over` | 書き込みの失敗 | DB の接続 | 計画のトランザクション | 知らせも元のリクエストの閉じも書かない | 無し | 次の観測で同じ出し直しを読み、やり直す |
| `_reflow` | 元のリクエストが既に閉じている | 2 回目の観測 | 計画の排他の中の読み直し | 閉じずに `launch_reflows` だけを呼ぶ | 無し | 冪等 |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じレーンの 2 つの観測 | 元のリクエスト・流し直しの記録 | 記録はスプリントの記録の 1 トランザクションで、同じ ID を 1 件にする。閉じるのは記録の後に、計画の排他（`lane.lock_plan`）の中で行う。起動は閉じたことを確かめてから行う | 「未完了」は次の読み直しで起動か再開し、「完了」は何もしない |
| 同じ ID で起動された 2 本のプラン | レーンの作業場所 | 子の側の受理の記録（ID を主キーにした挿入）。挿入できた 1 本だけがステップを打つ | 受理できなかった子は何も変えずに終わる |
| 同じ実行の 2 回の再開 | レーンの作業場所 | プランの実行の排他 | 排他を取れなかった再開は何もせずに終わる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_reflow` | `returned(base_conflict)` で記録が「未完了」になり、その後に元のリクエストが閉じる | 同じ ID を 2 回読んでも記録は 1 件。記録の後、閉じる前に止めて読み直すと、元のリクエストが閉じて起動される | 理由の種類の無い出し直しは今どおり提示を作り直す |
| `launch_reflows` | 閉じた元のリクエストの記録で、受理の記録が無ければ起動する。受理した実行が終わっていれば「完了」にする | 受理の後、最初のステップの前に止めて読み直すと、同じ実行の ID で再開され、`base-sync` から始まる。受理した実行が動いている間に読み直しても、2 本目は起動しない | 元のリクエストを閉じる前に別の観測が読むと、起動しない（閉じた後の読み直しで起動する）。`launch` の失敗で「未完了」が残る |
| `_sync_also` | レーンの PR が衝突した側なら先に積んだ PR の SHA、先に積んだ側なら衝突した PR の SHA を返す | `pulls` が空なら空 | レーンの PR が `pulls` に無ければ None |
| `_hand_over` と、その後の `_reissue` | `b`・`c`・`a` の順で `b` と `c` が衝突し、レーンの PR が `a` なら、流し直しを記録も起動もせず、`pulls` と `files` を持つ `pull_conflict` が開き、元のリクエストが閉じる | `pull_conflict` が開いている間の観測では何も書かない（知らせは 1 件のまま）。閉じた後の観測で、`b`・`c`・`a` の今の HEAD を持つ新しいリクエストが 1 件だけ開く | `pull_conflict` が開いていても、ほかのリクエストの世代は組み立てへ進む。書き込みの途中で失敗すると、知らせも元のリクエストの閉じも残らない |
| `accept_reflow` | 1 回目は真 | 同じ ID の 2 回目は偽で、記録は 1 件 | — |
| マージのプランの受理と再開 | 受理できたプランだけが `base-sync` を打つ（起動の手を差し替える） | 再開されたプランは止まったステップから続ける | 受理できないプラン・排他を取れない再開はステップを打たずに終わる |

## 移行のコマンド

満たす決定: 決定 9

分け方の理由: 変換（`migrate_docs`）は純粋な関数にし、ファイルの書き込み（`_write_outputs`）と分ける。書き込みの確かめ（重なり・既存の名前・`os.link` での名付け）は書き込みの側だけが持つ。設定の移行は、今の `ndf settings migrate` の差分とハッシュの手順へ、削除の操作を足すだけにする（決定 9 の「設定の承認」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `migrate_docs` | `progress/plan/cli.py` | 新設 | `(docs: Sequence[tuple[Path, Mapping[str, Any]]]) -> tuple[list[tuple[Path, dict[str, Any]]], list[dict[str, str]]]` | 中身の形で種類を見分け、並列開発計画のレーンの `touches`・`touches_from_design` を消して文字列の `after` を `{ref, reason: ""}` にし、スプリント実行計画の作業の `touches` だけを消す。変換した中身と、理由の空の `after` の一覧（ファイル・レーン・参照）を返す |
| `_write_outputs` | `progress/plan/cli.py` | 新設 | `(out: Path, converted: Sequence[tuple[Path, dict[str, Any]]]) -> list[Path]` | 確かめ（`--out` が元のディレクトリ・同名の入力・既存の名前）の後、一時のファイルへ書いてから `os.link` で名前を付ける。1 つでも付けられなければ、付けた名前と一時のファイルを消して断る |
| `_cmd_migrate` | `progress/plan/cli.py` | 新設 | `(a: argparse.Namespace) -> dict[str, Any]` | 入力の並びを確かめ（先頭がスプリント実行計画なら続けて渡せない）、変換して書き、`outputs`（`lanes init` へ渡す順）と `empty_reasons` を返す |
| `_migrate_parser` | `progress/plan/cli_parser.py` | 新設 | `(sub: Any) -> None` | `ndf lanes migrate <ファイル> [<ファイル> ...] --out <ディレクトリ>` を登録する |
| `drop_string_merge_files` | `domains/settings/renames.py` | 新設 | `(out: dict[str, Any], patch: list[dict[str, Any]]) -> list[str]` | `workflow.merge_files` の文字列の要素を消し、`test` と `remove` の操作を `patch` へ足し、消したパターンを返す |
| `migrate` | `domains/settings/renames.py` | 変更 | 戻り値に消したパターンを足す: `-> tuple[dict[str, Any], list[dict[str, Any]], list[str]]` | 改名の後に `drop_string_merge_files` を当てる |
| `plan`・`apply` | `domains/settings/cli.py` | 変更 | 引数は変えない | 結果に `dropped_merge_files`（消したパターン）を載せる。差分とハッシュは削除の操作を含めて作る |

- `_write_outputs`
  - 事後条件: 成功したら、`--out` に元と同じ名前のファイルがそろい、一時のファイルは残らない。断ったら、この実行が付けた名前は残らず、先に作られたファイルは変わらない
  - 副作用: `--out` へファイルを作る

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_cmd_migrate` | 先頭がスプリント実行計画で、続けてファイルを渡した | 入力の誤り | `_cmd_migrate` | 何も書かずに `Refused` | 理由の文、`Refused` の終了コード | 打ち直せる |
| `migrate_docs` | 種類を見分けられない | `lanes` も `works` も無い | `migrate_docs` | `Refused` | 「<パス> は並列開発計画でもスプリント実行計画でもない」 | 何も書かない |
| `_write_outputs` | `--out` が元のディレクトリ・同名の入力・既存の名前 | 入力の誤り | 書く前の確かめ | `Refused` | 重なったファイル名と元のパス | 何も書かない |
| `_write_outputs` | 名前を付けられない | 確かめの後に別の実行が同じ名前を作った | `os.link` の `FileExistsError` | 付けた名前と一時のファイルを消して `Refused` | 同上 | 先に作られたファイルは残る。打ち直せる |
| `apply` | ハッシュが合わない | 示した後に設定が変わった | 今と同じ | 今と同じく断る | 今と同じ | 打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `migrate_docs`・`_cmd_migrate` | `progress/plan/files.py` の `plan_kind`・`read_inputs`・`_json_of` | `grep -n "^def " src/ndf/progress/plan/files.py` | `plan_kind`（中身の形で種類を見分ける）と `_json_of`（スキーマを当てずに読む）を使う。`read_inputs` はスキーマで確かめて旧い形を断るので使わず、入力の並びの規則（先頭がスプリント実行計画なら続けて渡せない）だけを同じ文で書く |
| `_write_outputs` | `os.replace` の書き込み（`domains/backlog/state.py`） | `grep -rn "os.replace" src/ndf` | 使えない（既存の名前を置き換える）。`os.link` で名前を付ける |
| `drop_string_merge_files` | `renames._apply_row` の削除の枝 | 読んだ | `test` と `remove` の操作の作り方を合わせる。改名表の行の形（キーの位置）では配列の要素の型で選べないので、関数を足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `migrate_docs` | 並列開発計画とスプリント実行計画を変換し、理由の空の一覧が出る | スプリント実行計画 1 ファイルだけ。作業の `after` は変わらない | 種類を見分けられない入力 |
| `_write_outputs` | 元と同じ名前で書き、元は変わらない | 出力のパスは入力の順 | 同名の入力・既存の名前・確かめの後の割り込み（書き込みの手を差し替える）で、何も残さずに断る |
| `drop_string_merge_files` | 文字列の要素が消え、`test`・`remove` が並ぶ | `{paths, run}` の要素は残る | — |
| `plan`・`apply` | 示すだけの実行で書かず、同じハッシュで消える | — | 示した後に設定を変えると断られる |

## 上限の値の移し替え

満たす決定: 決定 1

分け方の理由: 観測を除いても、マシンの計画の索引を同時に読む件数・ほかの計画の DB を開く待ち・PostgreSQL の接続の締め切りは使い続ける。読む側の用途の名前（`parallel-run.peers`）のファイルへ移し、観測だけの値（`interval`・`fetches`・`pages`・`attempts`・`skew`）は消す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `PEERS` | `progress/store.py` | 変更（`TOUCHES` を改名） | `"parallel-run.peers"` | 上限のファイルの名前 |
| `machine_seats`・`_indexed_source`・`_pg_engine` | `progress/lane/machine.py`・`progress/store.py` | 変更 | 引数は変えない | 読む上限の名前を `PEERS` にする |
| `Limit` の欄 | `contracts/limits.py` | 変更 | 欄 `fetches`・`pages`・`skew` を除く | 観測だけの値の欄を消す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `seconds` | 設定値 | `contracts/limits/parallel-run.peers.json` | 60（今の値） |
| `peer_wait` | 設定値 | 同上 | 2（今の値） |
| `count` | 設定値 | 同上 | 4（今の値） |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| 上限の読み取り | ファイルが無い | 移し忘れ | `limits.value` | 今と同じく止める | 今と同じ | 無し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `machine_seats` | `parallel-run.peers` の `count` 件まで同時に読む | — | — |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| `base-check` の「確かめられない」の分け方 | #5231 の実装で `base-check` の結果の形が決まった後に、テンプレートの `on_cause` で分けるか `ok` の次に `conflict-check` を置くかを、プランの展開のテストで決める（「マージのプラン」） |
| `landlock`（LIB3）の口 | `restrict` が ABI の版を読む関数と、ファイル（`/dev/null`）への規則を足す関数の名前は、Task 19 で `landlock` の版を固定するときに確かめる。ライブラリに無ければ、その部分だけ `landlock_create_ruleset` の版の問い合わせと `landlock_add_rule` を `ctypes` で呼ぶ（LIB6）。最低の ABI 3・扱う権限・許す実体パス・張れないときに作り直さない約束は変えない |
| 流し直しの起動と再開のインターフェース | `ReflowPorts` の `launch`・`resume`・`finished` を、マージのプランのどの起動の経路（`core/plan/runner` の `--from` と、実行の ID での再開）で実装するか、子が `accept_reflow` を呼ぶ場所と実行の排他をその経路のどこに置くかは、Task 23 で今の起動の経路を読んで決める。約束（元のリクエストを閉じてから流す・受理の挿入に成功した 1 本だけがステップを打つ・受理した実行は終わるまで再開する）は変えない |
