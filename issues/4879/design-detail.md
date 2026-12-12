# #4879 の詳細設計: cross-refactoring の終わり方と再開

この詳細設計は、設計文書 [issue-4879-design.md](design.md) の構成要素を、ファイルと関数の単位へ下ろすものである。決定の中身は [issue-4879-design-decisions.md](design-decisions.md) にある。受け入れ条件の番号は [issue-4879-requirements.md](requirements.md) の番号である。「不変条件 I<N>」は設計文書の「不変条件」の表を指す。終わり方（完了・責了・見送り）と開始時の先頭の意味は、設計文書の「用語」の表にある。「マージした側のコミット」の意味は、設計文書の「データ構造」の表の `merges` の行にある。「手元の経路」は `--local-test` を指定した場合の最終ゲートである。この文書の関数の仕様・異常系・手順は、すべてこの設計で作る形を書く。これまでの形に触れる文には「これまで」を付ける。設計承認の後の変更（全部の打ち消しをやめて原因の項目だけを戻す・PR の落ちを `ci-fix`・`fix` へ渡す）は、決定の記録の「設計承認の後の変更」にあり、この文書は変更後の形だけを書く。直す担当 `ci-fix`・`fix` の入力と手順を広げる部分（決定 21）は、行数の上限のため [issue-4879-design-detail-2.md](design-detail-2.md) に分けた。`ci-fix`・`fix` は既存の worker の種類で、CI で落ちたチェックか手元のテストの落ちを直してコミットする担当である。

この文書では、次の語を次の意味で使う。

| 語 | 意味 |
| --- | --- |
| 記録の組 | この実行の担当か NDF が作ったコミットの範囲 1 つ分（起点 `start` から終点 `end` まで）と、その種類と項目。状態の `segments` に並べる |
| 「自分の」（コミット・違反・失敗） | この実行が作ったもの、またはこの実行が直すか打ち消しで引き受けるもの。失敗の範囲は設計文書の「終わり方の判定」にある |
| 基準側 | 手元の経路で比べる相手のコミット。PR の先頭がこの実行の送ったコミットを含まない間は、その周（push と合否の確かめの 1 回分）で取得した PR の先頭を使う。PR の先頭がこの実行の送ったコミットを含むとき（1 度でも push した後は、ふつうこちら）は、テストの確かめの基準を使う。テストの確かめの基準は、`merges` のうち `source: pr_head` で自分のコミットを含まない一番新しい行の `commit`、無ければ `start_head` である（`closing.start_failed` と同じ選び方） |
| 配分の履歴 | 実行の記録を追記し、時間の配分の見積りに使うファイル（`cross-refactoring-allocation.jsonl`） |

## 地図

触るファイルは次のとおりである。`*` は新設で、`s/` は `plugins/ndf/src/ndf/`、`c/` は `plugins/ndf/contracts/` を表す。

```text
s/core/converge/            ending.py*  worktree.py
s/domains/crossrefactor/    target.py*  resume_decide.py*  lint_gate.py*  lint_decide.py*
                            ending_decide.py*  closing.py*  withdraw.py*  effect.py*  effect_decide.py*
                            culprit_decide.py*  culprit_gate.py*
                            drive.py  cli.py  final_gate.py  final_gate_decide.py  local_gate.py
                            report_decide.py  items_decide.py  prompt_decide.py  allocation.py
                            allocation_history_decide.py  workspace.py  launch.py  store.py
s/domains/crossreview/      finish_decide.py  report_decide.py
s/adapters/                 publish.py  github_actions.py
s/core/                     route/launch_scripts.py  worker.py  worker_fix.py*
s/progress/                 refactor_values.py  gate/asking.py
c/                          schemas/result.schema.json  schemas/limits.schema.json
                            schemas/ndf-settings/project.schema.json
                            schemas/io/refactor.{args,result}.schema.json
                            workflow/context.schema.json  workflow/stages/refactor.json
                            templates/cross-refactoring.json  templates/check.json  worker/kinds.json  worker/test-weakening.json*
                            limits/cross-refactoring.effect-floor.json*
                            limits/cross-refactoring.saved-ref.keep.json*
                            limits/cross-refactoring.blame-rounds.json*
plugins/ndf/                pyproject.toml  uv.lock  docs/contracts/commands.md
plugins/ndf/skills/         cross-refactoring/{SKILL.md,docs/,prompts/}
                            development-workflow/references/approval-request.md
.ndf/project.json
```

依存の向きは次のとおりである。

- `drive` が `target`・`closing`・`effect`・`allocation` を呼ぶ
- `closing` は `final_gate`・`local_gate`・`lint_gate`・`culprit_gate`・`withdraw`・`ending_decide`・`report_decide`・`allocation` を呼ぶ
- `lint_gate`・`local_gate` は原因の項目を戻すのに `culprit_gate` を使う。`culprit_gate` は `withdraw` と `lint_decide.culprit` を使う
- `target` と `withdraw` は `final_gate.GateStopped` を、`lint_gate` は直しの範囲の検査に `final_gate.changed_by_commit` と `final_gate_decide.verify_final_fix` を使う
- `final_gate`・`local_gate` は `target` を、下のモジュールは `drive` を import しない。マージ（`sync`）と担当の起動は呼び手が渡す関数で行う
- `*_decide` は純粋な関数で、同じディレクトリの入出力を行うモジュールを import しない。`core/converge` は `domains` を、`domains/crossreview` と `domains/crossrefactor` は互いを import しない

| パス | 種類 | 役割 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `s/core/converge/ending.py` | 新設 | 終わり方の語と確かめの行の形 | なし | `ending` | `check_run`（新設） |
| `s/core/converge/worktree.py` | 変更 | マージ・途中の操作の判定・退避の参照 | `adapters/git` | `Merged` | `merge_in`・`in_progress`・`save_ref`・`refs_under`・`delete_ref`（新設） |
| `s/domains/crossrefactor/target.py` | 新設 | PR・作業場所・ベース・対象範囲を決め、届いていないコミットを保存する | `worktree`・`workspace`・`resume_decide`・`withdraw`・`final_gate` | `Target` | `select_pull`・`locate`・`scope_of`・`merge_recorded`・`sync_base`・`prepare`・`save_unsent` |
| `s/domains/crossrefactor/resume_decide.py` | 新設 | 打ち直しの比較・合わせ方・記録の組と参照の分類 | なし | `Facts`・`Move`・`Resume` | `rerun_identity`・`rerun_mismatches`・`done_args`・`decide_workspace`・`add_segment`・`kept_segments`・`segment_own_commits`・`ref_name`・`ref_action` |
| `s/domains/crossrefactor/lint_decide.py` | 新設 | 静的解析の失敗の分類と原因の特定 | `testing/scoped` | `LintSuite` | `read_lint_suites`・`classify`・`culprit`・`undo_candidates` |
| `s/domains/crossrefactor/lint_gate.py` | 新設 | 静的解析を実行し、直すか原因の項目を戻す | `lint_decide`・`culprit_gate`・`allocation`・`testing/slots`・`final_gate`・`final_gate_decide` | `LintDeps`・`Failure` | `check`・`find_culprit`・`enforce`・`settle_undo` |
| `s/domains/crossrefactor/culprit_decide.py` | 新設 | 手元で再現する確かめの組み立て・残る組・新しい順の次の組 | `testing/scoped`・`lint_decide` | `Probe`・`Blame` | `probe_for`・`live_segments`・`next_newest`・`settle_blame` |
| `s/domains/crossrefactor/culprit_gate.py` | 新設 | 原因の組を二分探索か新しい順で探し、その項目を戻す | `culprit_decide`・`lint_decide`・`withdraw`・`allocation`・`testing/slots`・`contracts/limits` | `UndoDeps` | `bisect`・`revert_culprit`・`step_newest`・`finish_blame` |
| `s/domains/crossrefactor/ending_decide.py` | 新設 | 落ちた確かめから次の手と終わり方を決める | `core/converge/ending` | `GateFacts`・`LocalFacts`・`Decision`・`Prior` | `prior_failures`・`own_failures`・`decide`・`decide_local` |
| `s/domains/crossrefactor/closing.py` | 新設 | 静的解析の確かめから終わり方まで・記録の出力 | 上の依存の向き | `Closing` | `start_failed`・`conclude`・`hand_off`・`ending_output`・`post_plan_comment`・`publish` |
| `s/domains/crossrefactor/withdraw.py` | 新設 | 自分のコミットの組を打ち消す | `worktree`・`final_gate` | `withdraw` | `squash_revert`・`try_undo`・`undo`・`resume_undo` |
| `s/domains/crossrefactor/effect_decide.py` | 新設 | 効き目の基準と集計 | `contracts/limits` | `effect_decide` | `screen`・`after_of`・`totals` |
| `s/domains/crossrefactor/effect.py` | 新設 | `lizard` で関数を測る | `effect_decide`・`symbols_decide`・`lizard` | `effect` | `functions`・`measure`・`exists`・`screen_items`・`record_after` |
| `s/domains/crossrefactor/drive.py` | 変更 | 工程の順序 | 上の依存の向き | `RunConfig`・`Ports`・`Finish`・`_Run` | `drive`・`_open`・`_init`・`_plan`・`_record_phase`・`_launch_status`・`_reset`・`_verify`・`_undo_item`・`_steps`・`_resume_protection`（変更）。`_summary`・`_done`（変更）。`_fetch_both`・`_base_of_pr`・`_final*`・`_record_final`・`_plan_comment`・`_publish`・`_gate_text`（削除か移動） |
| `s/domains/crossrefactor/cli.py` | 変更 | 引数と結果 | `drive`・`allocation`・`target` | `cli` | `_history`（新設）・`run_config`・`_run`・`_drive_parsers`・`_release_held`（変更） |
| `s/domains/crossrefactor/final_gate.py` | 変更 | push と必須のチェックの読み取り | `ci`・`worktree`・`workspace` | `CiPort`・`GatePorts`・`Observed` | `send`・`conflicting`・`wait_ci`・`conclusions`・`gate_once`・`check_fix`（新設 / 変更）。`run_gate`・`ensure_mergeable`（削除） |
| `s/domains/crossrefactor/final_gate_decide.py` | 変更 | 直しの範囲の判定 | `scoped` | `FinalFixVerdict` | `cause`（削除） |
| `s/domains/crossrefactor/local_gate.py` | 変更 | 手元の最終ゲート | `ending_decide`・`final_gate`・`workspace` | `LocalGateConfig` | `run_local_gate`・`_take_in`・`_resend_sent`・`_compare`・`own_changed`（新設 / 変更） |
| `s/domains/crossrefactor/report_decide.py` | 変更 | コメントと報告の本文 | `items_decide`・`ending` | `report_decide` | `plan_comment`・`report`（変更） |
| `s/domains/crossrefactor/items_decide.py` | 変更 | 項目の欄 | `symbols_decide` | `items_decide` | `merge_proposals`・`plan_items`（変更） |
| `s/domains/crossrefactor/prompt_decide.py` | 変更 | 指示文 | `budget_decide` | `prompt_decide` | `lint_fix`（新設）・`propose`・`plan`・`final_fix`（変更） |
| `s/domains/crossrefactor/allocation.py` | 変更 | 履歴の読み書き | `allocation_history_decide` | `allocation` | `append`・`rows`（新設）・`record_run`（変更） |
| `s/domains/crossrefactor/allocation_history_decide.py` | 変更 | 行の形と集計 | なし | 同左 | `rejected_row`・`outcome_row`・`summarize`（新設） |
| `s/domains/crossrefactor/workspace.py` | 変更 | 所有の記録・ログと参照の片付け | `resume_decide`・`worktree` | `Workspace` | `record_owned`・`release_logs`・`sweep_refs`（新設）・`sweep`・`_drop_empty`（変更） |
| `s/domains/crossrefactor/launch.py` | 変更 | 担当の起動が作るファイルを返す | `agents`・`workspace` | `launch` | `owned_files`（新設） |
| `s/domains/crossrefactor/store.py` | 変更 | 状態のキーの説明（モジュールの説明だけ） | なし | `store` | — |
| `s/domains/crossreview/finish_decide.py`・`report_decide.py` | 変更 | 共通の語と行の形を使う | `core/converge/ending` | 同左 | `SIGNED_OFF`・`_test_runs` |
| `s/adapters/publish.py` | 変更 | コメントの編集 | `github` | `Publisher` | `edit_comment`（新設） |
| `s/adapters/github_actions.py` | 変更 | 開始時の失敗したジョブの実行し直し | `github` | `github_actions` | `rerun_failed_jobs`（新設） |
| `s/core/route/launch_scripts.py` | 変更 | 既定の起動の並び | `identity` | `launch_scripts` | `refactor_launch`（変更）。`REFACTOR_WITH_PR`（削除） |
| `s/progress/refactor_values.py` | 変更 | 既定の起動の値 | `launch_scripts`・`means` | `refactor_values` | `_test_check`（新設）・`_default_launch`（変更） |
| `s/progress/gate/asking.py` | 変更 | 承認資料の欄 | `ending` | `asking` | `refactor_lines`（新設）・`material`（変更） |
| `c/` の JSON（地図のツリーのうち、下の行のテンプレートを除くもの） | 変更 / 新設 | 出力の語彙・工程の定義・上限の方針 | — | — | — |
| `c/templates/cross-refactoring.json`・`check.json` | 変更 | PR の落ちを直す枝のステップ | `parts/steps.json` の `ci`・`push`・`follow` | — | — |
| `s/core/worker_fix.py` | 新設 | `ci-fix`・`fix` の手順の文・読む結果のファイル・弱めた直しの検出 | `contracts/worker_kinds`・`adapters/git` | `Weakening` | `fix_rules`・`state_reads`・`weakened`・`origin_missing`（新設） |
| `s/core/worker.py`・`c/worker/kinds.json`・`c/worker/test-weakening.json`* | 変更 / 新設 | 規則文へ手順と読むファイルを足し、済んだ結果を確かめる。`ci-fix`・`fix` の `reads` | `worker_fix` | — | `system_prompt`・`run`（変更）。`KIND_RULES` の `ci-fix` の行を `worker_fix` へ移す |
| `pyproject.toml`・`uv.lock` | 変更 | 依存 `lizard==1.26.1` | — | — | — |
| `docs/contracts/commands.md`・`schemas/io/refactor.args.schema.json` | 変更 | `ndf check --write-spec` の生成物 | — | — | — |
| Skill の文書とテンプレート・`.ndf/project.json` | 変更 | 手順書と設定 | — | — | — |

## 起動の組み立て（`refactor_values.py`・`launch_scripts.py`）

満たす決定: 決定 2・7、受け入れ条件 17・18

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `refactor_launch` | `s/core/route/launch_scripts.py` | 変更 | `(branch: str, base: str, gate: Sequence[str]) -> list[str]` | `ndf refactor run --branch <branch> --base <base> <gate>` の並びを返す。シェルで包まない |
| `_test_check` | `s/progress/refactor_values.py` | 新設 | `(project: Mapping[str, Any]) -> tuple[str, ...]` | `test.ci.check` が空でない文字列なら 1 件、それ以外は空 |
| `_default_launch` | `s/progress/refactor_values.py` | 変更 | シグネチャは変えない | `base` はブランチ戦略のスプリントの PR のマージ先の名前をそのまま渡す。必須のチェックの経路で `_test_check` が値を返せば `--ci-test <名前>` を足す |

`base` に手元の参照（`command.base_ref`）を使わないのは、`run` がリモートの最新を取得して分岐点を決めるためである。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `refactor_launch` | 先頭が `ndf refactor run` で、`--pr`・`--scope` を持たない | 手元の経路は `--local-test` だけ | — |
| `_test_check`・`_default_launch` | `test.ci.check` が `--ci-test` に載る | 設定が無い・空文字列なら `--ci-test` を足さない | ブランチ戦略の設定の誤りは今と同じ `RouteError` |

`plugins/ndf/tests/route/test_templates.py` にある、シェルの本文（`REFACTOR_WITH_PR`）のテストは削る。

### PR の落ちを直す枝（`c/templates/cross-refactoring.json`・`check.json`）

満たす決定: 決定 18〜20、受け入れ条件 29・30

| ステップ | 中身 | 受ける原因と次 |
| --- | --- | --- |
| `refactor`（変更） | `{{refactor}}` の後ろに `--result {state_dir}/refactor.json --pushed-out {state_dir}/pushed-sha`。`check` は今の `--sync-command` も残す | `pr_ci_failed` → `refactor-repeat`、`pr_local_failed` → `refactor-repeat-local`。今の `incomplete` の行き先は変えない |
| `refactor-repeat`・`refactor-repeat-local` | `ndf route repeat --result {state_dir}/refactor.json --log {state_dir}/refactor-causes.jsonl` | 次は `refactor-follow`・`refactor-follow-local`。上限で `fix_limit` |
| `refactor-follow`・`refactor-follow-local` | 既存の `follow`（`use`）を id を変えて置く | 次は `refactor-ci`・`refactor-fix` |
| `refactor-ci` | 既存の `ci`（`use`）を id を変えて置く。CI の経路だけ。プランの `params` に `ci_budget`・`required`・`tests` を足す | `test_failed`・`check_failed` → `refactor-ci-fix`。成功 → `refactor` |
| `refactor-ci-fix`・`refactor-fix` | `["{{worker}}", "ci-fix"]`・`["{{worker}}", "fix"]` | 次は `refactor-push` |
| `refactor-push` | 既存の `push`（`use`）。断られたら `fix-push` | 次は `refactor` |

`ndf refactor run`（`cli.py`）は `--result <ファイル>` を足し、結果 JSON と同じ中身を書く。停止 `pr_ci_failed`・`pr_local_failed` の結果 JSON は、`metrics.failed_tests` に落ちたものの名前を、`metrics.handoff` に直す担当が読む起点を持つ（`closing.hand_off`。形は設計文書の「結果 JSON」）。`ndf route repeat` の `cause_key` が、停止の種類とこの並びで同じ原因を見分けるためである。`--pushed-out` は CI の経路でも受ける。どちらも打ち直しで比べる値に入れない。単体テストは `tests/route/test_templates.py`（2 つのプランが原因ごとに枝へ進み、`refactor` へ戻る）に置く。

## 駆動と引数（`drive.py`・`cli.py`）

満たす決定: 決定 1・2・10・18、受け入れ条件 1〜3・6・18・27

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `drive` | `drive.py` | 変更 | シグネチャは変えない | `locate` で PR を決めてから排他ロックを取る。`cfg.pr` を決まった番号に置き換える |
| `_open` | 同上 | 変更 | `(cfg, ports, repo, root, target) -> tuple` | 完了の記録の再利用・引数の比較・`target.prepare` の順に開く |
| `_init` | 同上 | 変更 | シグネチャは変えない | `identity`・`start_head`・対象範囲（省かれたら `scope_of`）を記録する |
| `_plan` | 同上 | 変更 | シグネチャは変えない | `screen_items` を予算の選び方の前に当て、計画のコメントを書く |
| `_record_phase` | 同上 | 変更 | シグネチャは変えない | コードを書く工程では `running = {phase, start, at}` も書く。`at` は書いた時刻（エポック秒） |
| `_launch_status` | 同上 | 変更 | シグネチャは変えない | 結果を回収したら `running` を消し、`owned_files` を所有の記録に載せる |
| `_reset` | 同上 | 変更 | シグネチャは変えない | 戻した後、`segments` を `kept_segments` で絞る |
| `_verify` | 同上 | 変更 | シグネチャは変えない | 採った項目に `record_after`、戻した項目に `rejected` の行と `reverted_as: "culprit"` |
| `_undo_item` | 同上 | 変更 | シグネチャは変えない | 状態を「戻した」にするときは、項目に `reverted_as: "culprit"` を書く。呼び手（`_verify` と、足したテストが収集されない・直す前のコードで通らないときの戻し）は、どれも項目自身の確かめで落ちた場合で、決定 13 の「原因と特定できた」に当たるためである。`undo_items` を通る戻し（`culprit_gate.settle`）は、この関数を使わず自分で `reverted_as` を書く |
| `_steps` | 同上 | 変更 | シグネチャは変えない | 提案の前と最初の実装の前に `start_failed(wait=False)`、名前が返れば `hand_off("pr_ci_failed", push=False)`。項目の後に `conclude`。状態に `blame` か `undo_items` があれば、担当を起動せずに `conclude` へ進む |
| `_resume_protection` | 同上 | 変更 | シグネチャは変えない | 手元の経路の再開で、`local_gate.own_changed` が返すファイルだけを保護の指定と比べる。当たれば `precondition` で停止し、コミットを残す。載せ直しの記録 `rebasing` の扱いは削る |
| `_summary` | 同上 | 変更 | シグネチャは変えない | 要約の先頭に終わり方を書き、`outputs.refactor_ending` と `metrics.ending` を持たせる。`_gate_text` の文はここに統合する |
| `_done` | 同上 | 変更 | シグネチャは変えない | 完了の記録に `identity` と、実行が最後に確かめた PR の先頭を書く |
| `run_config` | `cli.py` | 変更 | シグネチャは変えない | `--pr`・`--scope` の省略を受ける |
| `_drive_parsers` | 同上 | 変更 | シグネチャは変えない | `--pr`・`--scope` を任意にし、`history [--work]` を足す |
| `_run` | 同上 | 変更 | シグネチャは変えない | 終わった 3 つは `ok` で、`outputs.refactor_ending` を載せる |
| `_history` | 同上 | 新設 | `(a: argparse.Namespace) -> dict` | `summarize` の結果を `items` の `kind: history` で返す |
| `_release_held` | 同上 | 変更 | シグネチャは変えない | 作業場所を外す前に `save_unsent` で保存し、外した後に `release_logs` を呼び、残した参照を返す |

- `_history` — 副作用: 履歴の読み取り

`RunConfig.pr` は `Optional[int]`、`scope` は空を許す。これまでの `RunConfig.args()` は `rerun_identity` に置き換える。`Finish` は `outputs` を持つ。記録の組は、項目の工程と最終ゲート修正・フレーキーの直しの起動の後に `add_segment` で足す。`_items`・`_flaky_fix` は、これまでと同じく起点の HEAD を取る前に `workspace.reset_results(coding=True)` を呼ぶ（#4244）。この設計でもこの順序を残すので、追跡された `.cross_refactoring/` を外すコミットは起点より前に来る（理由は最終ゲートの節の「直しの起点の前に作り直す理由」）。完了の記録の `head` は、実行が最後に確かめた PR の先頭にする。`--pushed-out` には、どちらの経路でも、終わり方に達した場合と PR の落ちで止まった場合に PR の先頭を書く。呼び出し元の作業場所をその SHA へ早送りする処理 `local_gate.follow_pushed` が読み、同じ先頭へそろえるためである。

`drive.py` はこれまで 987 行で、行数の上限は 1,000 行である。最終ゲートの周・コメント・報告を `closing.py` へ、取得と PR の決定を `target.py` へ移してから足す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_open` | 比べる引数が前と違う | 打ち直しの指定 | `rerun_mismatches` | 止める | `invalid`。違うキーの名前と状態ファイルのパス | 何も変えない |
| `_launch_status` | 起動の途中の打ち切り | 時間の上限・外からの停止 | `running` が残る | 呼び出し元へ返す | 停止理由 | 打ち直しで起点へ戻してやり直す |
| `_resume_protection` | この実行のコミットが保護するファイルに当たる | 利用者が保護の指定を広げた | `own_changed` | 止める | `precondition`。理由にファイルと、指定を戻すか `release` する案内 | コミットを残す |
| `_steps` | 開始時のテストが失敗 | 実行の前からの失敗 | `start_failed` | 止める（`hand_off`） | `pr_ci_failed` | `ci-fix` が直して push した後の打ち直しは、状態を続けてチェックを読み直す |
| `_history` | 履歴が無い | 初回 | `rows` が空 | 既定値で続ける | `ok` で 0 件 | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `drive`・`_open`・`_init` | `--pr`・`--scope` 無しで走る | ファイルを足した後・ベースが進んだ後の打ち直しが通る | 予算の違いは `invalid` |
| `_plan`・`_verify` | 基準で見送った理由が残る | 計画の担当が結果を返さない | 戻した項目が `rejected` に載る |
| `_record_phase`・`_launch_status`・`_reset` | 回収後に `running` が無い | 打ち切りの後は `running` が残る | 終えた項目の担当を起動し直さない |
| `_resume_protection` | 当たらなければ続く | マージしたベースがテストの定義のファイルを変えていても停止しない | 記録の組が当たれば `precondition` |
| `_steps`・`_summary`・`_done` | 完了で終わる | 開始時のチェックが終わっていなければ進む。開始時のテストの失敗で `pr_ci_failed` に止まった後の打ち直しは、記録済みの結果を返さずにチェックを読み直す | 失敗なら担当を起動しない |
| `run_config`・`_drive_parsers`・`_run`・`_history`・`_release_held` | 3 つの終わり方が `ok` | `--local-test` と `--ci-test` の併用は今と同じく `invalid` | 停止は `stopped` |

次のテストのファイルにあるテストのうち、`refused`・`test_failed` の停止、載せ直し、`RunConfig.args` を確かめるものは、新しい振る舞いに合わせて書き換える。

- `test_drive.py`・`test_drive_local.py`・`test_local_gate.py`
- `test_refactor_cli.py`・`test_workspace_gate.py`

## 再開の判定（`resume_decide.py`）

満たす決定: 決定 1・4・9、受け入れ条件 1〜5、不変条件 I2・I3・I6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `rerun_identity` | `resume_decide.py` | 新設 | `(values: Mapping[str, Any]) -> dict[str, Any]` | 引数の値から、打ち直しで比べる値の辞書を作る。`--candidates` で渡すファイルはパスでなく中身の SHA-256、`scope` は利用者が指定した並びだけ |
| `rerun_mismatches` | 同上 | 新設 | `(saved: Mapping, current: Mapping, *, finished: bool) -> tuple[str, ...]` | 違うキーの名前を返す。`finished` が偽なら `required`・`ci_test`・`local_test` を比べない |
| `done_args` | 同上 | 新設 | `(identity: Mapping) -> list[str]` | 完了の記録の再利用（`finished_decide.finished`）へ渡す並び（キー順の `キー=JSON`） |
| `decide_workspace` | 同上 | 新設 | `(facts: Facts) -> Resume` | 作業場所の合わせ方を、下の表で決める |
| `add_segment` | 同上 | 新設 | `(segments: Sequence, kind: str, item: Optional[str], start: str, end: str) -> list` | 記録の組を足した並びを返す。`start == end` なら足さない |
| `kept_segments` | 同上 | 新設 | `(segments: Sequence, reachable: Collection[str]) -> list` | 終点が `reachable` にある組だけを残す |
| `segment_own_commits` | 同上 | 新設 | `(segment_commits: Collection[str], merges: Sequence[Mapping], human: Collection[str]) -> frozenset[str]` | 記録の組のコミットと NDF が作ったマージのコミットから、人のコミットを除く |
| `ref_name` | 同上 | 新設 | `(pr: int, unreached: Sequence[str], own: Collection[str], stamp: str) -> str` | 参照の名前。PR に届いていないコミット（`unreached`）がすべて `own` なら `own/`、1 つでも違えば `other/` |
| `ref_action` | 同上 | 新設 | `(name: str, contained: bool, now: float, keep: float) -> str` | `delete` か `keep`。参照のコミットがすべて PR の先頭かリモートの追跡参照に含まれていれば消す。`own/` は名前の時刻から `keep` 秒を過ぎれば消す。`other/` は残す |

### 処理の手順

`decide_workspace` は上から順に当て、最初に当たった行で決める。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `decide_workspace` | `in_progress`（`MERGE_HEAD`・`REVERT_HEAD`・`CHERRY_PICK_HEAD`）がある | `STOP`（解き終えていない操作） |
| 同上 | 追跡ファイルが未コミットで、`running` が無い | `STOP`（人の作業の途中） |
| 同上 | `reverting` がある | `REVERT`（`restore` は `running.start`） |
| 同上 | `merging` がある | `MERGE` |
| 同上 | `start_head` があり、PR の先頭の祖先である | `CONTINUE` |
| 同上 | `start_head` が無く、`merges` に行がある（開始のマージを送る前に止まった） | `CONTINUE` |
| 同上 | それ以外（状態が無い・履歴が書き換えられた） | `DISCARD` |

`Resume.restore` は `running` があれば `running.start`、無ければ None で、`STOP` 以外の行で呼び手が先にこのコミットへ戻す。戻す前に、`running.start` より後のコミットは `save_unsent` で参照に残す（不変条件 I3）。

### 内部のデータと定数

状態ファイルのキーは設計文書の「データ構造」の表が SSOT である。関数の間で渡す形だけを示す。

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Facts(in_progress, dirty, running_start, reverting, merging, start_is_ancestor, merged_before_start)` | 型 | `resume_decide.py` | — |
| `Move`（`stop`・`revert`・`merge`・`continue`・`discard`） | 型 | 同上 | — |
| 記録の組 `{kind, item, start, end, reverted}`。`kind` は `item`・`final-fix`・`lint-fix`・`flaky-fix`・`revert` | 型 | 状態の `segments` | `reverted` は偽 |
| 時刻の書き方 `%Y%m%dT%H%M%S%fZ` | 定数 | `resume_decide.py` | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `rerun_identity`・`rerun_mismatches`・`done_args` | 同じ引数は違い 0 件 | 差分から作った範囲は比べない。`--required` は未完了で比べず、完了で比べる | 予算・参加者・候補の中身が違えばキー名が返る |
| `decide_workspace` | `CONTINUE`。開始のマージの push が断られた後も `CONTINUE` | 表の各行を 1 件ずつ。`running` ありの未コミットは `STOP` にならない | `running` の無い未コミットと `MERGE_HEAD` は `STOP` |
| `add_segment`・`kept_segments`・`segment_own_commits` | 組が増える | 空の組は足さない | 人のコミットは `own` に入らない |
| `ref_name`・`ref_action` | `own/` と `other/` | 期限ちょうどは残す | `other/` は期限を過ぎても残す |

## 作業場所の同期（`core/converge/worktree.py`）

満たす決定: 決定 4・5、受け入れ条件 4・15・16、不変条件 I2・I3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `merge_in` | `worktree.py` | 新設 | `(g: git.Git, commit: str, subject: str) -> Merged` | 作業場所の HEAD に `commit` を含める。含み済みなら何もしない |
| `in_progress` | 同上 | 新設 | `(g: git.Git) -> Optional[str]` | `MERGE_HEAD`・`REVERT_HEAD`・`CHERRY_PICK_HEAD` のうち、あるものの名前 |
| `save_ref` | 同上 | 新設 | `(g: git.Git, name: str, commit: str) -> None` | 無い名前の参照を `commit` に作る |
| `refs_under` | 同上 | 新設 | `(g: git.Git, prefix: str) -> list[tuple[str, str]]` | `prefix` の下の参照の (名前, SHA) |
| `delete_ref` | 同上 | 新設 | `(g: git.Git, name: str, sha: str) -> bool` | 指す先が `sha` のままなら消す |

- `merge_in` — 事前条件: 追跡ファイルに未コミットの変更が無く、途中の操作が無い。事後条件: `Merged.conflicts` が空なら `commit` は HEAD の祖先。空でなければ衝突と `MERGE_HEAD` が作業場所に残る。副作用: `git merge --no-edit -m <subject>`（早送りできる場合は早送り）
- `save_ref`・`delete_ref` — 副作用: `git update-ref`（作るときは古い値に空文字を渡し、上書きしない）

`Merged` は `before`・`after`・`source`（マージした側の SHA）・`conflicts` を持つ。これまでの `sync_worktree`・`sync_fetched`（cherry-pick の載せ直し）は cross-review が使うので残す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `merge_in` | 衝突 | 判断の要る変更 | 終了コードと `conflicted_files` | 呼び出し元へ返す | 呼び手が `base_conflict` | 衝突を残す。解いてコミットすれば続く |
| `merge_in` | 上書きされる未追跡のファイル・衝突の無い失敗 | 作業場所の状態 | `untracked_in_the_way`・終了コード | 呼び出し元へ返す | `SyncRefused` → `precondition` | 何も変えない。ファイルを移して打ち直す |
| `save_ref` | 参照を作れない | 名前の重なり・書き込みの失敗 | `git update-ref` の終了コード | 止める | `SyncRefused` → `precondition` | 作業場所を合わせ直さない（不変条件 I3） |
| `delete_ref` | 指す先が変わった | 別の実行が書いた | 終了コード | 既定値で続ける（偽） | 無し | 次の掃除で見直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `merge_in` | 分かれた履歴にマージのコミットができる | 含み済みは HEAD が動かない。早送りはマージのコミットを作らない | 衝突で `MERGE_HEAD` が残る。未追跡のファイルを上書きしない |
| `in_progress` | 何も無ければ None | `REVERT_HEAD` | — |
| `save_ref`・`refs_under`・`delete_ref` | 作って一覧に出て消える | — | 同じ名前は作れない。指す先が違えば消さない |

## 対象の準備（`target.py`）

満たす決定: 決定 2・4・5、受け入れ条件 3・4・15〜18、不変条件 I2・I3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `select_pull` | `target.py` | 新設 | `(hub: GitHub, branch: str, base_branch: Optional[str], pr: Optional[int]) -> Pull` | 開いていて head が `branch`、マージ先が `base_branch` の PR を 1 件決める。`base_branch` が None ならマージ先を問わない |
| `locate` | 同上 | 新設 | `(hub: GitHub, repo: git.Git, branch: str, base: str, pr: Optional[int]) -> Target` | `--base` をブランチかコミットに分けて取得し、PR・先頭・ベースの先頭・差分の起点を返す |
| `scope_of` | 同上 | 新設 | `(g: git.Git, diff_base: str, head: str) -> tuple[str, ...]` | 分岐点から `head` までに足すか変えたファイル（消したファイルを除く） |
| `merge_recorded` | 同上 | 新設 | `(g: git.Git, source: str, commit: str, state: dict, save: Save) -> bool` | `merging` を書いてからマージし、`merges` に記録する。HEAD が動けば真 |
| `sync_base` | 同上 | 新設 | `(g: git.Git, branch: str, target: Target, state: dict, save: Save) -> str` | 自分のコミットがまだ無い開始のときに、ベースより遅れていればマージし、HEAD が PR の先頭より先なら push して、PR の先頭を返す |
| `prepare` | 同上 | 新設 | `(repo: git.Git, target: Target, state: dict, save: Save, runtimes: Sequence[str]) -> Workspace` | 作業場所を用意し、`decide_workspace` の結果どおりに合わせる |
| `save_unsent` | 同上 | 新設 | `(g: git.Git, head: str, state: Mapping, pr: int, now: float, exclude: Sequence[str] = ()) -> Optional[str]` | `head` までのコミットのうち、リモートの追跡参照にも `exclude` にも含まれないものがあれば、`ref_name` の名前で参照に保存して名前を返す。無ければ None |

- `merge_recorded` — 事後条件: 成功すれば `merging` が無く、HEAD が動いた場合だけ `merges` に `{source, commit, merge, by: "ndf"}` が 1 行増える。副作用: 状態の保存、`merge_in`
- `sync_base` — 事後条件: 返す SHA が PR の先頭で、作業場所の HEAD はそれを含む。副作用: `merge_recorded`、`git push`（強制しない）
- `prepare` — 事前条件: PR の排他ロックを持つ。事後条件: 作業場所の HEAD が PR の今の先頭を含む（不変条件 I2）。`DISCARD` では状態が `plan_comment` と片付けの記録（`gate_logs`・`repo`・`verify_trees`）だけになる。副作用: worktree の作成、`reset --hard`、参照の作成、状態の保存
- `save_unsent`
  - 事後条件: 戻り値の参照から、渡した `head` を辿れる。保存できなければ `SyncRefused`
  - 副作用: `git rev-list`、`save_ref`
  - 呼び手: `prepare`（`running.start` へ戻す前と `DISCARD`）と `cli._release_held`。`running.start` へ戻す前は `exclude` に `running.start` を渡し、保存した参照の名前を標準エラーと結果に出す
  - 打ち切られた担当のコミット: 記録の組に無いので `segment_own_commits` の戻り値に入らず、それを含む参照は `other/` になる。`ref_name` の `own` に渡すのは `segment_own_commits` の戻り値だけである。作られた時刻が担当の動いていた間でも、同じ作業場所で利用者が作ったコミットと見分けられず、担当のものとして扱うと、利用者のコミットを持つ唯一の参照を期限で消しうるためである（MVV の Value 6「自動で片付けるのは NDF が自分で作ったものだけである」）。代わりに、担当のコミットだけの参照も残る。`release` が名前と残した理由を知らせ、利用者が確かめて消す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `select_pull` | PR が無い・2 件以上・閉じている・head かマージ先が違う | 指定か PR の状態 | GitHub の応答 | 止める | `precondition`。理由に候補の番号と満たさない条件 | 担当を起動しない。PR を直して打ち直す |
| `locate` | ブランチを取得できない | 名前の誤り・認証 | `git fetch` | 呼び出し元へ返す | `precondition` | 打ち直せる |
| `scope_of` | 差分が空 | 変更が無い | 結果が 0 件 | 止める | `precondition`（差分が空） | 打ち直せる |
| `merge_recorded` | 衝突 | 判断の要る変更 | `Merged.conflicts` | 止める | `base_conflict`。理由に作業場所のパス・衝突したファイル・PR のブランチで解く場合の `git merge --abort` | `merging` と衝突を残す。解いてコミットすれば続く |
| `sync_base` | push が断られる | 保護・先頭の移動 | 終了コード | 止める | `push_rejected` | マージのコミットは作業場所に残り、打ち直すと送る |
| `prepare` | 解き終えていない操作・人の未コミットの変更 | 人の作業の途中 | `decide_workspace` が `STOP` | 止める | `precondition`。理由に、作業場所のパスと、する操作 | 何も変えない |
| `prepare` | 状態の `head` が手元に無い | 掃除で消えた | `commit_or_none` | 既定値で続ける（PR の先頭から作り、`DISCARD`） | 標準エラーに 1 行 | 打ち直し不要 |

### 処理の手順

`prepare` は作業場所の有無で作る元を決め、次に `decide_workspace` の結果ごとに処理する。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `prepare` | 作業場所が無く、状態の `head` がある | `head` から作る |
| 同上 | 作業場所が無く、状態が無い | PR の先頭から作る |
| 同上 | `REVERT` | `withdraw.resume_undo` の後、`CONTINUE` と同じ |
| 同上 | `MERGE`・HEAD が `merging.before` と `merging.commit` の両方を含む | 人が作業場所で解いたマージ。`merges` に `by: "human"` で記録して `merging` を消し、`CONTINUE` と同じ |
| 同上 | `MERGE`・それ以外（人がマージを取りやめた） | 先に PR の先頭を `merge_recorded(source="pr_head")` で含める。含めた先頭が `merging.commit` を含めば、人が PR のブランチで解いたマージとして、元の `merging` の `source` と `commit` を `merges` に `by: "human"` で記録し、`merging` を消す。含まなければ元のマージをやり直す。どちらの場合も、その後 `CONTINUE` と同じ |
| 同上 | `CONTINUE` | PR の先頭を `merge_recorded(source="pr_head")` で含める。自分のコミットが無ければ `sync_base` |
| 同上 | `DISCARD`・PR の先頭に含まれないコミットがある | `save_ref` で保存し、参照の名前を標準エラーと結果に出してから PR の先頭へ戻し、`sync_base` |

`MERGE` の後の push は、自分のコミットが無ければ `sync_base` が行う。`merge_recorded` は `merging` を書き換えるので、`MERGE` の行は元の `merging` の値を手元に控えてから呼ぶ。PR の先頭を先に含めるのは、人が PR のブランチで衝突を解いた場合に、その解いたコミットを含まないまま同じマージをやり直すと、同じ衝突で停止し続けるためである。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `select_pull` | `--pr` 無しで 1 件を選ぶ | `--base` がコミットならマージ先を問わない | マージ済み・マージ先違い・2 件で `precondition` |
| `locate`・`scope_of` | リモートの最新を基準にする | 手元のベースが古い・ベースをマージした後も、PR が変えたファイルだけ | 差分が空で `precondition` |
| `merge_recorded`・`sync_base` | 遅れていればマージして push | 遅れていなければ何も作らない | 衝突で担当を起動しない |
| `prepare` | 打ち直しで項目が残る。衝突を PR のブランチで解いて打ち直すと続く | 状態が無く未送信のコミットがあれば参照に残る。`running.start` より後のコミットも参照に残る | 人の未コミットの変更を戻さない |

テストは `plugins/ndf/tests/domains/crossrefactor/test_resume.py` に置く。

## 打ち消し（`withdraw.py`）

満たす決定: 決定 6・9、受け入れ条件 9・11、不変条件 I5・I8

変更前の設計にあった、この実行の組をすべて打ち消す関数 `withdraw` は作らない（決定 9。設計承認の後の変更）。原因の項目だけを戻す呼び手は `culprit_gate` である。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `squash_revert` | `withdraw.py` | 新設 | `(g: git.Git, start: str, end: str, subject: str) -> bool` | 組の差分を 1 コミットで打ち消す。衝突なら偽 |
| `try_undo` | 同上 | 新設 | `(g: git.Git, pairs: Sequence) -> Optional[list[str]]` | 組を順に打ち消し、打ち消しのコミットを返す。衝突したら呼ぶ前の HEAD へ戻して None |
| `undo` | 同上 | 新設 | `(g: git.Git, state: dict, save: Save, purpose: str, pairs: Sequence) -> None` | `reverting` に進み具合を残して打ち消す |
| `resume_undo` | 同上 | 新設 | `(g: git.Git, state: dict, save: Save) -> None` | `reverting` の残りの組から続ける |

- `squash_revert` — 事後条件: 真なら組の変更が無いコミットが HEAD。偽なら `REVERT_HEAD` と衝突が残る。副作用: `git commit-tree <end>^{tree} -p <start>` で組を 1 つのコミットにまとめ、`git revert --no-edit` でそれを打ち消す
- `try_undo`・`undo`・`resume_undo` — 事後条件: 打ち消した組に `reverted` が付き、打ち消しのコミットが `kind: revert` の組として `segments` に載る。`undo` は終えたら `reverting` を消す。副作用: `squash_revert`、状態の保存
- 打ち消す組: 呼び手が渡す組だけを打ち消す。呼び手は `culprit_decide.live_segments` で、`reverted` が偽で `kind` が `revert` でない組から選ぶ。`kind: revert` の組を打ち消すと、戻した項目が PR に戻るためである
- push はしない。打ち消しのコミットは、呼び手の次の周の push（最終ゲート）か、直す担当へ渡す前の push で送る

`git revert <start>..<end>` を使わないのは、途中のコミットで衝突すると、人がコミットした後も残りのコミットが打ち消されないためである。組を 1 コミットにまとめた打ち消しは、衝突しても 1 回のコミットで終わる（手元の git 2.53.0 で確かめた）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `squash_revert` | 衝突 | 後のマージや組が同じ行を変えた | 終了コードと `REVERT_HEAD` | 呼び出し元へ返す | 無し | 呼び手が扱う |
| `squash_revert` | 打ち消す差分が残っていない | 打ち消し済み | 終了コード 1 で `REVERT_HEAD` が無く、作業場所に変更が無い | 既定値で続ける（真） | 無し | 再実行できる |
| `try_undo` | 衝突 | 同上 | `squash_revert` が偽 | 呼び出し元へ返す（None） | 無し | `revert --abort` と呼ぶ前の HEAD へ戻す |
| `undo`・`resume_undo` | 衝突 | 同上 | `squash_revert` が偽 | 止める | `base_conflict`。理由に作業場所と衝突したファイル | `reverting` と衝突を残す。解いてコミットすれば残りから続く |
| `resume_undo` | HEAD が `reverting.head` のまま | 人が打ち消しを取りやめた | HEAD の比較 | 再試行 | 無し | その組からやり直す |

打ち消しを再開するとき、人が衝突を解いて作ったコミット（`reverting.head` から HEAD まで）がある場合がある。このコミットは、その組の打ち消しとして `reverting` に記録し、`human_commits` にも足す。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `squash_revert`・`try_undo` | 組の変更だけが消える | 打ち消し済みの組は真 | 衝突で `try_undo` が HEAD を変えない |
| `undo`・`resume_undo` | 新しい組から順に打ち消す | 1 組目の後で止まった記録から続く | 衝突を解いてコミットすると残りだけを打ち消し、`human_commits` に載る |

## 静的解析の確かめ（`lint_decide.py`・`lint_gate.py`）

満たす決定: 決定 6・20、受け入れ条件 10〜12・14・30、不変条件 I1・I8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `read_lint_suites` | `lint_decide.py` | 新設 | `(raws: Any) -> tuple[LintSuite, ...]` | `kind: lint` で `command` を持つ suite を設定の順に読む |
| `classify` | 同上 | 新設 | `(side_failed: bool, has_scope: bool) -> str` | HEAD で落ちた suite を `own`・`by_file`・`prior` に分ける |
| `culprit` | 同上 | 新設 | `(points: Sequence[str], fails: Callable[[str], bool], clears: Callable[[str], bool]) -> Optional[str]` | 古い順の点を二分探索して原因の候補を選び、`clears` で今の違反の原因と確かめられた点だけを返す。選んだ点が偽なら、それより後の点を古い順に確かめる。確かめる点は、点の数を 2 進数で書いた桁数までにする。候補が無いか、どれも確かめられなければ None |
| `undo_candidates` | 同上 | 新設 | `(segments: Sequence, end: str) -> tuple[list, list]` | `end` で終わる組を原因の組とし、2 つの並びを新しい順で返す。1 つ目は原因の項目の組だけ、2 つ目は一番新しい組から原因の組まで。原因の組が項目を持たなければ、1 つ目はその組だけ |
| `check` | `lint_gate.py` | 新設 | `(deps: LintDeps) -> tuple[Failure, ...]` | すべての suite を全体に実行し、自分の違反を返す |
| `find_culprit` | 同上 | 新設 | `(deps: LintDeps, failure: Failure) -> Optional[str]` | 今の違反の原因と確かめた組の終点。確かめられた組が無ければ None |
| `enforce` | 同上 | 新設 | `(deps: LintDeps) -> Optional[tuple[str, ...]]` | 自分の違反が無くなるまで直すか原因の項目を戻す。自分の組をすべて戻しても残る違反の suite の名前を返す（呼び手が push して `pr_local_failed` で渡す）。無ければ None |
| `settle_undo` | 同上 | 新設 | `(deps: LintDeps) -> None` | `culprit_gate.settle` を呼ぶ。状態の `undo_items` があれば、その項目を「戻した」にし、原因の項目の `rejected` の行を書いて、`undo_items` を消す |

- `check` — 事後条件: 状態の `lint` に suite・コマンド・合否・原因の組が、`baseline.lint` に前からの失敗がある。副作用: 作業場所と読み取り用ディレクトリでの suite の実行（テストのスロットの下）、読み取り用ディレクトリの切り替え、状態の `running` の読み書き。作業場所の `work` で suite を実行する前に、状態へ `running = {phase: "lint-check", start: HEAD, at: 今の時刻}` を書いて保存し、実行の後に HEAD へ戻してから消す。整形を行う suite の実行中に外から打ち切られても、打ち直しの `decide_workspace` が未コミットの変更を NDF のものと分かり、`STOP` にせず `running.start` へ戻すためである（受け入れ条件 5）。`phase` が `lint-check` の `running` で戻した打ち直しは、担当を起動し直さず、`check` からやり直す
- `find_culprit` — 副作用: 読み取り用ディレクトリを切り替えて検査を実行する。`culprit` に渡す `fails` と `clears` は、次のとおりにする
  - 実行する検査: `fails` と `clears` で同じものを使う。`Failure` に対象のファイルがあれば（`by_file`）、`check` と同じ `scope_command` をそのファイルだけに実行する。無ければ（`own`）、suite の `command` を全体に実行する。`by_file` で suite 全体を実行すると、ほかのファイルに前からある違反のために、原因の組を戻しても通らないためである
  - `fails`: 読み取り用ディレクトリを点へ切り替え、検査が落ちれば真を返す
  - `clears`: 読み取り用ディレクトリを、作業場所の `work` の現在の HEAD に切り替える。そこで、候補の点で終わる組の項目の組（`undo_candidates` の 1 つ目の並び）を `squash_revert` で新しい順に打ち消し、検査を 1 回実行して、通れば真を返す。点がマージのコミットか、打ち消しが衝突すれば、実行せずに偽を返す。同じ項目の組を既に確かめていれば、実行せずに前の結果を返す
  - どの場合も、終えたら読み取り用ディレクトリを元へ戻し、状態の `segments` と作業場所の `work` を変えない
- `enforce` — 事後条件: None なら HEAD に自分の違反が無い（不変条件 I1）。名前を返すときは、残る自分の組が無い。残った修正担当のコミットは、対象範囲の中だけを変え、保護するファイル（テストの定義のファイル）を変えていない。戻したのは原因の組と巻き込んだ組だけである（不変条件 I8）。副作用: `check`、修正担当の起動（`deps.fix`）、範囲の外を変えた直しの `reset --hard`、`culprit_gate.revert_culprit`・`step_newest`、`rejected` の行の追記

「比べる側」は、開始時の先頭とマージした側のコミットを指す。`LintDeps` は作業場所・読み取り用ディレクトリ・状態・`save`・`fix`（落ちた内容と回数を受けて起動する関数）・`max_fix`・suite の並び・対象範囲・保護の指定を持つ。`Failure` は suite の名前と、`by_file` の場合の対象のファイルを持つ。`enforce` は修正担当を起動するたびに、起点の HEAD を取る前に `workspace.reset_results(coding=True)` を呼ぶ（理由は最終ゲートの節の「直しの起点の前に作り直す理由」）。起動の後には、`check_fix` と同じ範囲の検査（`final_gate.changed_by_commit` と `final_gate_decide.verify_final_fix`）を当てる。対象範囲の外か保護するファイルを変えていれば、起動の前のコミットへ戻し、直しの 1 回に数え、戻したファイルを状態の `lint` に記録する。範囲の中の直しは、`kind: lint-fix` の組として `segments` に足す。違反を消すために、対象範囲の外や静的解析の設定を書き換えたコミットを PR へ送らないためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `check` | suite が上限を超える・起動できない | 環境 | `slots.run_command` | 落ちたとして数える（比べる側でも同じなら前からの失敗） | 状態の `lint` に載る | 打ち直せる |
| `check` | suite が追跡ファイルを書き換える | 整形を行うコマンド | 実行の後の `dirty_tracked` | 既定値で続ける（HEAD へ戻す） | 標準エラーに suite の名前 | 変更は送らない |
| `check` | suite の実行中に外から打ち切られる | プランのステップの時間の上限・外からの停止 | 打ち直しの `decide_workspace`（`running` の `phase` が `lint-check`） | 呼び出し元へ返す（戻すのは打ち直し） | 停止理由 | 打ち直すと `running.start` へ戻し、`check` からやり直す |
| `check` | メモリ不足・スロットの待ちの上限 | 環境 | `slots.Stopped` | 呼び出し元へ返す | 停止理由 | 打ち直せる |
| `find_culprit` | 比べる点で実行できない | コミットの欠け | git の失敗 | 呼び出し元へ返す | `precondition` | 打ち直せる |
| `enforce` | 修正担当が対象範囲の外か保護するファイルを変えた | 担当 | `verify_final_fix` | 既定値で続ける（起点へ戻して 1 回に数える） | 状態の `lint` に戻したファイル | 上限で取り消しへ進む |
| `enforce` | 修正担当が結果を出さない | 担当の失敗 | `fix` の戻り値 | 既定値で続ける（起点へ戻して 1 回に数える） | 無し | 上限で取り消しへ進む |
| `enforce` | 原因の組が無い違反が直らない | 実行ごとに結果が変わる・マージとの組み合わせ・候補の項目を戻しても違反が残る・候補の打ち消しが衝突する | `find_culprit` が None | 再試行（新しい順に 1 組ずつ戻して `check` し直す） | 戻した項目の理由に suite の名前 | 違反が消えた時点の最後の組は `suspected`（原因と確かめていない）にし、`rejected` の行は書かない |
| `enforce` | 自分の組をすべて戻しても残る | この実行の変更によらない（マージとの組み合わせ・記録の外の原因） | `live_segments` が空 | 呼び出し元へ返す（suite の名前） | 呼び手が push して停止 `pr_local_failed` | 呼び手の `hand_off` が `blame` を終える（戻した項目はすべて巻き込み）。worker の種類 `fix` が直して push した後の打ち直しで続く |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `check` | HEAD で全 suite が通る | 違反なし。比べる側は実行しない |
| 同上 | 落ちた suite が、開始時の先頭とマージした側のコミットのすべてで通る | `own` |
| 同上 | どれかで落ち、`scope_command` がある | 記録の組が触ったファイルごとに実行し、HEAD だけで落ちるファイルを自分の違反にする |
| 同上 | どれかで落ち、`scope_command` が無い | `prior`（`baseline.lint` に記録） |
| `enforce` | 違反があり、直しの回数が残る | 修正担当を起動して `check` し直す |
| 同上 | 修正担当が範囲の外か保護するファイルを変えた | 起動の前へ戻して 1 回に数え、`check` し直す |
| 同上 | 回数の上限で、原因の組がある | `culprit_gate.revert_culprit` で原因の項目の組を戻して `check` し直す。`find_culprit` が衝突しないことを確かめているので、ほかの項目は巻き込まない |
| 同上 | 回数の上限で、原因の組が無い | `culprit_gate.step_newest` で一番新しい残る組を戻して `check` し直す。違反が消えるまで繰り返し、直しは試さない |
| 同上 | 違反があり、残る自分の組が無い | 違反の suite の名前を返す |

- 原因を探す点は、組の終点とマージの結果のコミット（`merges[].merge`）である。点は `git rev-list --topo-order --reverse start_head..HEAD` の順に並べる。マージのコミットは原因の組にならない
- 戻す前に `undo_items`（`source: lint`）へ戻す項目を保存し、終えたら `settle_undo` を呼ぶ。新しい順の戻しの途中は `blame`（`source: lint`）を持ち、打ち直しは直しを試さずに次の組から続ける。`enforce` は最初にも `settle_undo` を呼ぶ。衝突で停止して打ち直した場合は、`prepare` が打ち消しを終えているので、ここで項目の状態と `rejected` の行が確定する
- `undo_candidates` の 2 つ目の並びを使うのは、保護するファイルを変えた組を戻す場合（`source: protected`）の打ち消しが衝突したときだけである。2 つ目の並びで戻した原因でない項目は、状態を「戻した」、理由を「原因の項目の打ち消しに巻き込まれた」にし、`rejected` の行を書かない
- 繰り返しの終わる条件: 直しは `max_fix` 回まで。取り消しは 1 回ごとに組が 1 つ以上減り、組が尽きれば名前を返して終わる
- 計算量の注意: 二分探索の suite の実行は、点の数 N に対して約 `log2(N)` 回である。候補の確かめは、最初の候補で決まれば 1 回で、棄却が続いても N を 2 進数で書いた桁数（N が 8 なら 4）を超えない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `LintSuite(name, command, scope_command, paths)` | 型 | `lint_decide.py` | `scope_command` は None |
| suite 1 回の上限 | 設定値 | 上限の方針 `test-run.test`（既存） | — |
| 静的解析の修正の担当の工程 | 定数 | 表 `loop-phases` の `final-fix` を使う（`stem` は `lint-r<回>`）。新しい工程を表に足さないのは、監視の上限と安全網の数え方が最終ゲート修正と同じためである | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_lint_suites`・`classify` | lint の suite だけを読む | suite が無ければ空（停止しない） | `command` の無い suite は読まない |
| `culprit`・`undo_candidates` | 戻すと今の違反が消える組を返す | 点が 1 つ。`clears` がどの候補でも偽なら、上限の数で止まって None | どの点でも現れなければ None。途中で直った別の違反の点が候補になれば、後の点を確かめて原因を返す。上限までに確かめられなければ None |
| `check`・`find_culprit` | `scope_command` の無い suite も全体で実行する | マージで入った違反は `prior`。実行の後に `running` が消える | 前から落ちる suite の新しいファイルの違反は `own`。ほかのファイルに前からの違反が残っていても、対象のファイルの原因の組が決まる。`phase` が `lint-check` の `running` と未コミットの変更が残る打ち直しは `STOP` にならない |
| `enforce`・`settle_undo` | 直れば None | 衝突しない取り消しは原因の項目だけ。原因の組が無ければ新しい順に戻り、違反が消えた所で止まり、それより古い項目は残る | 原因の候補の取り消しが衝突すれば新しい順に戻り、`rejected` の行は書かれない。衝突の停止から打ち直すと項目が「戻した」になる。範囲の外を変えた直しは戻る。すべて戻しても残れば suite の名前を返す |

テストは `test_lint_gate.py` に置く。

## 原因の探索（`culprit_decide.py`・`culprit_gate.py`）

満たす決定: 決定 6・9・13・20、受け入れ条件 6・9・11・30、不変条件 I5・I8

変更前の設計は、直らない実行でこの実行の組をすべて打ち消していた。この 2 つのモジュールは、その代わりに原因の項目だけを戻す。静的解析（`lint_gate`）・CI の経路（`closing`）・手元の経路（`local_gate`）が同じ部品を使う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `live_segments` | `culprit_decide.py` | 新設 | `(segments: Sequence) -> list` | `reverted` が偽で `kind` が `revert` でない組を古い順に返す（残る自分の組） |
| `probe_for` | 同上 | 新設 | `(failed_tests: Mapping[str, Sequence[str]], failed_other: Sequence[str], suites: Sequence, workflows: Mapping[str, str]) -> Optional[Probe]` | 手元で再現する確かめを組む。落ちたテストのファイルが当たる suite の `scope_command` に `{paths}` を入れたコマンドと、テスト以外のチェックのワークフローに `ci_jobs` が当たる `kind: lint` の suite のコマンド。どれかが組めなければ None |
| `next_newest` | 同上 | 新設 | `(segments: Sequence) -> Optional[Mapping]` | 残る自分の組のうち一番新しいもの。無ければ None |
| `settle_blame` | 同上 | 新設 | `(blame: Mapping, last: Optional[Mapping]) -> dict` | 新しい順の戻しを終えたときの `undo_items`。`culprit` は常に空にする（新しい順の戻しでは原因と確かめていないため）。`last` があれば、その組の項目を `suspected`（落ちが消えた直前に戻した項目）、`blame.tried` のそれより前の組の項目を巻き込みにする。`last` が None（自分の組が尽きても落ちが残った）なら、`blame.tried` のすべての組の項目を巻き込みにする |
| `bisect` | `culprit_gate.py` | 新設 | `(deps: UndoDeps, probe: Probe) -> Optional[str]` | 先に、作業場所の現在の HEAD で `probe` が落ちることを確かめる。落ちれば、残る自分の組の終点とマージの点を古い順に並べ、読み取り用ディレクトリで `probe` を実行して `lint_decide.culprit` で原因の組を探す。`clears` は `find_culprit` と同じ手順で、suite の代わりに `probe` を実行する。原因と確かめた組の終点を返し、決まらなければ（現在の HEAD で再現しない・どの点でも落ちない・確かめたどの候補も原因と認められない）None |
| `revert_culprit` | 同上 | 新設 | `(deps: UndoDeps, end: str, source: str, reason: str) -> None` | `undo_candidates` の 1 つ目の並びを `try_undo`、衝突すれば 2 つ目の並びを `undo`（衝突しうるのは、確かめを通らない `source: protected` だけ）。前に `undo_items` を保存し、後に `settle` |
| `step_newest` | 同上 | 新設 | `(deps: UndoDeps, source: str, failures: Sequence[str]) -> bool` | `blame` が無ければ書き、`next_newest` の組を `undo` して `blame.tried` に足す。戻す組が無いか、CI の経路（`source: ci`）で `blame.tried` が上限の方針 `cross-refactoring.blame-rounds` の `rounds` に達していれば、戻さずに偽 |
| `finish_blame` | 同上 | 新設 | `(deps: UndoDeps, cleared: bool) -> None` | `blame` を終える。`cleared` が真（落ちが消えた周）なら `settle_blame(blame, 最後に戻した組)`、偽（直す担当へ渡す）なら `settle_blame(blame, None)` の結果を `undo_items` に書いて `settle` し、`blame` を消す。`blame` が無ければ何もしない |
| `settle` | 同上 | 新設 | `(deps: UndoDeps) -> None` | `undo_items` の項目を「戻した」にし、項目の `reverted_as` に、載っていたキーの名前（`culprit`・`suspected`・`involved`）を書く。`culprit` の項目にだけ `rejected` の行を書き、`undo_items` を消す。`suspected` と巻き込みの項目には書かない |

- `bisect` — 事前の確かめ: 点を調べる前に、読み取り用ディレクトリを作業場所の `work` の現在の HEAD に切り替え、`probe` のコマンドをすべて実行する。1 つでも通れば、今の落ちを手元で再現できていないので、探索せずに None を返す。呼び手は新しい順の戻しへ進み、`rejected` の行は書かれない。CI の環境だけで落ちるチェックでは、手元のコマンドが現在の HEAD で通る。この場合に過去の点の別の落ちを追うと、関係の無い項目を原因として記録してしまうためである
- `bisect` — 副作用: 読み取り用ディレクトリの切り替えと確かめの実行（テストのスロットの下）。作業場所の `work` は変えない。CI のテストを手元で打つのは落ちたテストのファイルだけで、組み方は `core/route/local_tests.py` の `--failed-from` と同じ部品を使う
- `step_newest` — 事後条件: 真なら、戻した組に `reverted` が付き、打ち消しのコミットが `kind: revert` の組として載り、`blame.tried` に足されている。副作用: `withdraw.undo`、状態の保存

`UndoDeps` は作業場所・読み取り用ディレクトリ・状態と `save`・PR・suite の並び・履歴への追記の関数を持つ。`Probe` は実行するコマンドの並びと、どの落ちを再現するかの名前を持つ。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `bisect` | 点で確かめを実行できない | コミットの欠け・環境 | git の失敗・`slots.Stopped` | 既定値で続ける（None。新しい順に戻す） | 標準エラーに 1 行 | 打ち直せる |
| `revert_culprit`・`step_newest` | 打ち消しの衝突 | 後のマージや組が同じ行を変えた | `withdraw.undo` | 止める | `base_conflict` | `reverting`・`undo_items`・`blame` が残り、解いてコミットすれば続く |
| `probe_for` | 落ちたテストのファイルが読めない | CI の結果に id が無い | 空の並び | 既定値で続ける（None） | 無し | 新しい順に戻す |

### 処理の手順

呼び手は、直しの上限でも自分の失敗が残ったときに、上から順に当てる。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| 呼び手 | 状態に `blame` がある | 直しも二分探索もせず `step_newest` で次の組を戻す |
| 同上 | `live_segments` が空 | 戻さない。呼び手が PR の落ちとして直す担当へ渡す |
| 同上 | `probe_for` が確かめを返し、`bisect` が終点を返す | `revert_culprit` |
| 同上 | それ以外（確かめを組めない・現在の HEAD で再現しない・原因の組が無い） | `step_newest` |
| 同上 | `step_newest` が偽を返した（戻す組が無い・CI の経路で周の上限） | PR の落ちとして直す担当へ渡す（`closing.hand_off`） |
| `finish_blame` | `blame` があり、その周で自分の失敗が消えた | `cleared` を真にして呼ぶ。最後に戻した組を `suspected`、前の組を巻き込みとして `settle` |
| 同上 | `blame` があり、直す担当へ渡す | `hand_off` が `cleared` を偽にして呼ぶ。戻した組をすべて巻き込みとして `settle` し、`blame` を消す |

- CI の経路では、`revert_culprit` と `step_newest` の後の push は最終ゲートの次の周が行う。静的解析と手元の経路では push せずに手元で確かめ直す
- `hand_off` で `blame` を消すのは、直す担当が落ちを直した後の打ち直しで、「`blame` があり、その周で自分の失敗が消えた」に当たらないようにするためである。消さずに残すと、直したのは `ci-fix` なのに、最後に戻した組の項目を落ちが消えたきっかけ（`suspected`）として記録してしまう
- 新しい順の戻しで落ちが消えても、最後に戻した組が原因だとは確かめていない。CI の一時的な失敗なら、戻した周にたまたま通っただけのこともある。そのため `rejected` の行（決定 13 の自動の見送りに使う）は書かず、項目の理由に「新しい順に戻したときに落ちが消えた（原因と確かめていない）」と書く
- 繰り返しの終わる条件: 戻すたびに残る組が 1 つ以上減る。直しの回数は増やさない
- CI の経路の新しい順の戻しの上限: 1 周ごとに push と CI の全体の実行が 1 回増えるので、上限の方針 `cross-refactoring.blame-rounds` の `rounds`（3）周までにする。上限に達したら、残る組を戻さずに PR の落ちとして `ci-fix` へ渡す。静的解析と手元の経路は push しないので、この上限を当てない（手元の経路のテストの累計は既存の `test.local_total_minutes` が抑える）

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Probe(commands, names)` | 型 | `culprit_decide.py` | — |
| `blame` の `{source, failures, tried}` | 型 | 状態の `blame` | — |
| `undo_items` の `{source, culprit, suspected, involved, reason}`。`suspected` は新しい順の戻しで落ちが消えた直前に戻した項目 | 型 | 状態の `undo_items` | `culprit`・`suspected` は空 |
| CI の経路の新しい順の戻しの周の上限 | 設定値 | 上限の方針 `c/limits/cross-refactoring.blame-rounds.json`（`rounds` 3、`read_by` は `culprit_gate`） | 3 |
| 戻した理由の文 | 定数 | `culprit_decide.py` | 「原因の項目」「原因の項目の打ち消しに巻き込まれた」「新しい順に戻したときに落ちが消えた（原因と確かめていない）」「新しい順に戻したときに巻き込まれた」 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `live_segments`・`next_newest` | 残る組だけを返す | 打ち消し済みと `kind: revert` を除く | 組が無ければ None |
| `probe_for` | テストのファイルと lint の suite のコマンドを組む | `scope_command` の無い suite に当たれば None | ワークフローに当たる suite が無ければ None |
| `bisect`・`revert_culprit` | 原因の組だけが戻り、ほかの組は残る | 点が 1 つ。マージの点は実行せずに棄却し、後の組を確かめる。マージの点しか無ければ None | 確かめたどの候補も、戻しても落ちるか打ち消しが衝突すれば `bisect` は None で、状態も作業場所も変わらない。過去の点で落ちても現在の HEAD で `probe` のコマンドが 1 つでも通れば、探索せずに None で、`rejected` の行は書かれない。`source: protected` の衝突では、原因より新しい組も戻り、`rejected` は原因だけ |
| `step_newest`・`finish_blame`・`settle_blame` | 新しい順に 1 組ずつ戻り、落ちが消えた所で止まる。最後に戻した項目は `suspected` で、`rejected` の行は書かれない | 1 組目で消える。CI の経路で `rounds` 周に達すると戻さずに偽 | 打ち切りの後は次の組から続く。戻す組が無ければ偽。自分の組が尽きて `hand_off` へ進むと、戻した項目はすべて巻き込みになって `blame` が消え、`ci-fix` が直した後の打ち直しで落ちが消えても `rejected` の行も `suspected` も書かれない |

テストは `test_culprit.py` に置く。

## 終わり方の判定（`ending_decide.py`・`core/converge/ending.py`）

満たす決定: 決定 7〜10・20、受け入れ条件 6〜8・13・30、不変条件 I4・I5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `check_run` | `core/converge/ending.py` | 新設 | `(suite: str, command: str, passed: bool) -> dict[str, Any]` | 実行した確かめの行 `{suite, command, passed}` |
| `prior_failures` | `ending_decide.py` | 新設 | `(names: Sequence[str], prior: Prior) -> frozenset[str]` | テストでないチェックのうち、落ちていて、前からの失敗と確かめられるものの名前 |
| `own_failures` | 同上 | 新設 | `(facts: GateFacts) -> tuple[str, ...]` | 次の 2 つの名前を返す。テストのチェックの失敗すべてと、テストでないチェックの失敗のうち前からの失敗と確かめられないもの |
| `decide` | 同上 | 新設 | `(facts: GateFacts) -> Decision` | 必須のチェックの経路の次の手を、設計文書の「終わり方の判定」の表の順に決める |
| `decide_local` | 同上 | 新設 | `(facts: LocalFacts) -> Decision` | 手元の経路の次の手を、同じセクションの 2 つ目の表の順に決める |

`ending.py` は、終わり方の語と表示の名前（完了・責了・見送り）を持つ。語は `COMPLETED = "completed"`・`SIGNED_OFF = "signed_off"`・`WITHDRAWN = "withdrawn"` である。

- これまで `crossreview/finish_decide.py` が文字列リテラルで持っていた `SIGNED_OFF` は、ここを参照する
- `crossreview/report_decide.py` の `_test_runs` は、`check_run` で行を作る

`prior_failures` の規則は次のとおりである。失敗は結論が `failure` か `timed_out` のものを指す。

- 開始時の先頭で失敗していた名前は前からの失敗
- マージした側のコミットで失敗していた名前は前からの失敗
- ただし、そのコミットがこの実行の記録のコミットを含む場合は、そこでの失敗が自分の変更によるかもしれない。この場合は、そこで失敗していた名前のうち、最後に push したコミット（`final.head`）で成功していたものだけを前からの失敗にする
- どちらの結果も無い名前は前からの失敗にしない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Prior(start, merged, pushed)`。`start`・`pushed` は `{チェック名: 結論}`、`merged` は `(結論の辞書, 自分のコミットを含むか)` の並び | 型 | `ending_decide.py` | 空 |
| `GateFacts(failed_tests, failed_other, unfinished, conflict, prior, fix_left, live, kept, adopted, blaming)`。`live` は残る自分の組の数（項目を持たない修正の組も数える）、`kept` は採った項目のうち状態が「戻した」でないものの数、`adopted` はこの実行が採った項目の数、`blaming` は状態に `blame` があるか | 型 | 同上 | — |
| `LocalFacts(protected, passed, env_both, failed, base_failed, fix_left, live, kept, adopted, blaming)` | 型 | 同上 | — |
| `Decision(kind, cause, failures, reason)`。`kind` は `completed`・`signed_off`・`withdrawn`・`fix`・`revert`・`merge_base`・`handoff`・`stop`。`revert` は原因の項目を戻す、`handoff` は PR の落ちとして直す担当へ渡す（`cause` が `pr_ci_failed` か `pr_local_failed`） | 型 | 同上 | — |

`completed`・`signed_off` に当たる周で、`adopted` が 1 以上で `kept` が 0 なら、`kind` を `withdrawn` にする（採った項目が 1 つも PR に残らなかった）。`live` では決めない。記録の組には、最終ゲート修正・静的解析の修正・フレーキーの直しのように項目を持たない組があり、改善項目がすべて戻っても修正の組が残れば `live` は 0 にならないためである。`live` は、残る自分の組が無いのに落ちるときに直す担当へ渡す（`handoff`）判定にだけ使う。手元の経路の `protected` は、`revert`（`cause` が `protected`）で、そのファイルを変えた組だけを戻す。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `check_run` | 3 つのキー | — | — |
| `prior_failures`・`own_failures` | 開始時の失敗は前から | 自分のコミットを含む先頭の失敗は、最後の push で成功したものだけ | 結果の分からない名前は自分の失敗 |
| `decide` | すべて成功で完了。項目がすべて戻っていれば見送り。項目がすべて戻り、最終ゲート修正の組だけが残っても見送り（`live` が 1 でも `kept` が 0） | 前からの失敗だけで責了。衝突していれば、チェックが成功でも現れていなくても `merge_base`。`blaming` なら直さず `revert` | テストの失敗は責了にならない。上限で `revert`。`live` が 0 で自分の失敗があれば `handoff`（`pr_ci_failed`） |
| `decide_local` | 合格で完了 | 基準側でも落ちる suite だけなら直さず `handoff`（`pr_local_failed`） | 保護するファイルは `revert`（`protected`）。上限で `revert`。両側で起動できなければ `precondition` |

テストは `test_ending.py` に置く。cross-review の責了のテストは変えずに通る。

## 最終ゲート（`final_gate.py`・`final_gate_decide.py`・`local_gate.py`）

満たす決定: 決定 3・4・9、受け入れ条件 1・13・19、不変条件 I4・I6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `send` | `final_gate.py` | 変更 | `(g: git.Git, branch: str, sync: Callable[[str], None]) -> str` | PR の先頭を取得して `sync` で含め、push する。載せ直さない。`sync` で含める前に `workspace.drop_untracked_results` で `.cross_refactoring/` の追跡していないファイルを消す。これはこれまでの `send` の処理で、この設計でも残す（#4244）。残さないと、リモートの先頭が前の実行の作業ファイルを追跡しているときに、`merge_in` が上書きされる未追跡のファイルを見つけて `SyncRefused`（`precondition`）で止まる |
| `conflicting` | 同上 | 新設 | `(hub: GitHub, pr: int, sleep: Callable) -> Optional[str]` | PR がベースと衝突していれば理由。これまでの `ensure_mergeable` を、止めずに返す形にする |
| `wait_ci` | 同上 | 変更 | シグネチャは変えない | 1 つ落ちても、残りの必須のチェックが終わるまで同じ待ちの予算で読む |
| `conclusions` | 同上 | 新設 | `(hub: GitHub, sha: str) -> dict[str, str]` | コミットのチェックの名前と結論（終わっていなければ空文字列） |
| `gate_once` | 同上 | 新設 | `(g: git.Git, hub: GitHub, cfg: GateConfig, ports: GatePorts) -> Observed` | push・衝突の確かめ・待ちの 1 周。判定はしない |
| `check_fix` | 同上 | 変更 | `(g, before, failed, scope, excluded=None, before_undo=None) -> Optional[dict]` | 範囲の外を変えた直しを戻し、その記録を返す。止めない |
| `run_local_gate` | `local_gate.py` | 変更 | シグネチャは変えない | 周を `decide_local` で進め、`revert` は `culprit_gate` で戻して次の周へ進み、完了・見送り・PR の落ちの記録を返す。送るコミットがあれば、直しの起点の HEAD を取る前に `workspace.reset_results(coding=True)` を呼び、追跡された `.cross_refactoring/` を外すコミットを起点より前に足す。これはこれまでの `run_local_gate` の処理で、この設計でも残す（#4244）。理由は下の「直しの起点の前に作り直す理由」にある |
| `_take_in` | 同上 | 変更 | シグネチャは変えない | `HEAD` が先頭を含まなければ `sync` でマージする。合わせる前に `workspace.drop_untracked_results` を呼ぶ。これはこれまでの `_take_in` の処理で、この設計でも残す（#4244。残さない場合に止まる理由は `send` と同じ） |
| `_resend_sent` | 同上 | 変更 | シグネチャは変えない | 送った後に落ちる suite は、テストの確かめの基準を基準側にして比べる（設計文書の手元の経路の表） |
| `_compare` | 同上 | 変更 | `(…, round_no: int) -> Decision` | 基準側の結果を `LocalFacts` にして `decide_local` を返す |
| `own_changed` | 同上 | 新設 | `(g: git.Git, segments: Sequence) -> list[str]` | 記録の組のうち、`reverted` が偽で `kind` が `revert` でない組が変えたファイル。打ち消した組と打ち消しのコミットの組は、変更が相殺されているので数えない |

- `gate_once` — 事後条件: 待つ前に `status: waiting`・PR・コミット・チェックを `ports.on_wait` で保存し、同じ内容を標準エラーに 1 行出す（受け入れ条件 19）。`Observed` は `head`・`failed_tests`・`failed_other`・`unfinished`・`conflict`・`conclusions` を持つ。`conflicting` が衝突を返した場合は、CI を待たず、`conflict` に理由を入れた `Observed` をすぐに返す。副作用: `send`、GitHub の読み取り、状態の保存
- `send` — 副作用: `git fetch`、`.cross_refactoring/` の追跡していないファイルの削除（これまでの処理を残す）、`sync`、`git push`
- `run_local_gate` — 事後条件: 記録の `status` は `passed` か `failed`。`failed` は `cause`（`pr_local_failed`）と `failed_checks`（suite の呼び名）を持つ。`passed` の終わり方は `decide_local` が `kept` と `adopted` で決め、採った項目が 1 つも残らなければ見送りにする。副作用: 検証用の作業場所、テストの実行、push、修正担当の起動

`GatePorts` は `ci`（`CiPort`）・`sleep`・`sync`・`on_wait` を持つ。`CiPort` には `conclusions` を足す。`LocalGateConfig` には `sync` を足し、保護するファイルの確かめ（`_refuse_protected_change`）は `own_changed` を使う。マージで入ったほかの人の変更を、この実行の変更に数えないためである。再開の時の判定（`drive._resume_protection`）も、同じ `own_changed` を使う。`onto` から `HEAD` までの差分で判定すると、開始と再開でマージしたベースがテストの定義のファイルを変えているだけで、打ち直しが毎回停止する。

**直しの起点の前に作り直す理由**: 修正担当を起動して直しの起点の HEAD を取る処理は、どれも起点を取る前に `workspace.reset_results(coding=True)` を呼ぶ。この設計で起点を取るのは、`conclude` の最終ゲート修正の周、`run_local_gate`、`lint_gate.enforce`、駆動の `_items`・`_flaky_fix` である。`launch.py` は担当を起動する直前に `reset_results` を呼び、追跡された `.cross_refactoring/` があれば、それを外すコミットを足す。起点を取った後にこのコミットが入ると、`verify_final_fix` は、このコミットを対象範囲の外の変更と見て、直しを起点へ戻す。戻した後の起動でも同じコミットが入るため、直しが毎回戻される。起点より前に作り直しておけば、起動の直前の `reset_results` は何も足さない（#4244）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `send` | PR の先頭のマージが衝突 | 他人の変更 | `sync` | 止める | `base_conflict` | 衝突を残す |
| `send` | push が断られる | 保護・認証 | 終了コード | 止める | `push_rejected` | 記録は `stopped`。打ち直すと最終ゲートから |
| `gate_once` | CI が終わらない・現れない・取り消された | CI の状態 | `Reading.verdict` | 呼び出し元へ返す（`unfinished` に種類） | `ci_pending`・`infra_wait`・`wait_timeout` | 同上 |
| `gate_once` | GitHub の応答の失敗 | 通信 | `GitHubError` | 呼び出し元へ返す | `transient` | `waiting` の記録が残る |
| `check_fix` | 範囲の外の直し | 担当 | `verify_final_fix` | 既定値で続ける（戻して 1 回に数える） | 記録の `outside_failures` | これまでの `refused` の停止はしない |
| `run_local_gate` | 起動できない・設定の手段が違う | 環境・設定 | これまでと同じ | 止める | `precondition` | 打ち直せる |

停止のときの記録はすべて `status: stopped`・`kind`・`detail`・`head` を持つ。`GateStopped` の `record` を省いた場合は、呼び手（`closing`）が埋める。最終ゲートがベースブランチとの衝突や push の拒否で止まると、停止理由によっては最終ゲートの記録が `status` の無い空の形で保存された。打ち直しはそれを読んで `KeyError: 'status'` で落ちた（ https://github.com/devbasex/ai-plugins/issues/3890 ・ https://github.com/devbasex/ai-plugins/issues/4163 ）。それを防ぐためである。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `send`・`conflicting` | マージして push | GitHub が計算中なら読み直す | push の拒否・衝突の停止に記録が残る |
| `wait_ci`・`conclusions`・`gate_once` | すべての結果がそろう | 先にテスト以外が落ちても、テストの終わりを待つ | 待つ前の記録が打ち切りの後も残る |
| `check_fix` | 範囲の中は残る | 範囲の外は戻して記録 | — |
| `run_local_gate`・`_take_in`・`_resend_sent`・`_compare` | 完了 | 基準側でも落ちる suite は `pr_local_failed`。保護するファイルを変えた組だけが戻る | 送った後の失敗は、テストの確かめの基準と比べて直すか原因の項目を戻す |
| `own_changed` | 組の変更だけ | 打ち消した組と `kind: revert` の組は含めない | マージで入ったファイルは含めない |

## 終了処理（`closing.py`）

満たす決定: 決定 3・8〜10・14・15・18〜20、受け入れ条件 1・6〜9・19・23・24・29・30、不変条件 I4〜I8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `start_failed` | `closing.py` | 新設 | `(c: Closing, *, wait: bool) -> Optional[tuple[str, ...]]` | テストの確かめの基準（`merges` の `source: pr_head` で自分のコミットを含まない一番新しい行の `commit`、無ければ `start_head`）の必須のチェックを読み、失敗で終わったテストのチェックの名前を返す。失敗で終わったテストのチェックがあり、そのコミットが `baseline.reruns` に無ければ、名前を返さずに `github_actions.rerun_failed_jobs` で失敗したジョブを実行し直し、コミットを `baseline.reruns` に足して保存し、そのチェックを終わっていないものとして扱う。`wait` が真なら終わりを待ち、`baseline.checks` に記録する。待ちの上限で実行中か割り当て待ちのチェックが残れば止める |
| `rerun_failed_jobs` | `adapters/github_actions.py` | 新設 | `(hub: GitHub, run_id: int) -> None` | 実行 `run_id` の失敗したジョブを実行し直す（`POST /actions/runs/<id>/rerun-failed-jobs`）。`run_id` は落ちたチェックのジョブから `GitHub.job` で読む |
| `conclude` | 同上 | 新設 | `(c: Closing) -> str` | 静的解析・push・判定・直し・原因の項目の戻しを回し、終わり方を返す |
| `hand_off` | 同上 | 新設 | `(c: Closing, cause: str, failed: Sequence[str], *, push: bool) -> NoReturn` | PR の落ちとして直す担当へ渡す。`blame` があれば `finish_blame(cleared=False)` で終える。`push` なら今の HEAD を送り、`--pushed-out` に PR の先頭を書き、`final` を `stopped`（`kind` は `cause`）にして、結果 JSON の `metrics.failed_tests` に落ちたものの名前を載せて `GateStopped` を出す |
| `ending_output` | 同上 | 新設 | `(state: Mapping) -> dict[str, Any]` | 結果の `outputs.refactor_ending` を作る。`reverted` は「戻した」の項目ごとに `{item, reason, culprit}` を作り、`culprit` には項目の `reverted_as` をそのまま写す。値は `"culprit"`・`"suspected"`・`"involved"` の列挙で、`undo_items` のキー `culprit`・`suspected`・`involved` と同じ名前である。`reverted_as` の無い「戻した」項目は `"culprit"` にする。この設計では項目を戻すすべての経路（`settle`・`_undo_item`）が書くので、無いのはこの変更より前の版が書いた状態ファイルだけである。前の版で項目を戻したのは項目自身の確かめで落ちた場合だけだったので、原因に当たる |
| `post_plan_comment` | 同上 | 新設 | `(port: CommentPort, work: git.Git, pr: int, state: dict, save: Save, outcome: str) -> str` | PR の計画のコメントを 1 件に保って書く |
| `publish` | 同上 | 新設 | `(c: Closing, kind: str, detail: str) -> dict[str, str]` | 出口の処理。コメント・完了報告・`outcome` の行 |

- `start_failed` — 事後条件: 手元の経路と、チェックの結果が無い（現れないか取り消された）場合は None。テストのチェックの失敗があれば、ほかのチェックが実行中でも名前を返す。ただし、そのコミットで初めての失敗なら実行し直して名前を返さない（決定 18）。副作用: GitHub の読み取り（待つ場合は同じ予算で）、失敗したジョブの実行し直し（コミットごとに 1 回まで）、状態の保存
- `conclude` — 事後条件: `state["ending"]` が `{ending, commit, reason, failed_checks, checks, reverted}` を持つ。`final.status` は `passed` か `failed`。停止は `GateStopped` で出て、`final` は `stopped`。副作用: `start_failed`、`enforce`、`gate_once` か `run_local_gate`、修正担当の起動、`culprit_gate`、push。順序: 最初の push の前は、`enforce` の前に `start_failed(wait=False)` を読む。開始時のテストが失敗で終わっていれば、静的解析の修正担当を起動せずに `ci-fix` へ渡す。落ちたテストの上で静的解析を直しても、直した後の先頭でやり直すことになるためである（決定 18）
- `hand_off` — 事後条件: 状態と作業場所の自分のコミットは残る。状態に `blame` は残らず、新しい順に戻した項目はすべて巻き込み（`rejected` の行も `suspected` も無し）になる。理由の文に、落ちたチェックか suite の名前と、直す担当（`ci-fix`・`fix`）で直して PR へ push してから打ち直すことを書く。結果 JSON の `metrics.failed_tests` に、落ちたテストの id（CI の結果に id があるテストのチェック）と、テスト以外のチェックの名前か suite の呼び名を、重ねずに並べる。`metrics.handoff` に、開始時の先頭・`merges`・残る自分の組と戻した組の `(start, end)`・落ちた suite の名前とコマンドを書き、`--result` の写しにも同じものが載る。副作用: `finish_blame`（`blame` があるとき）、push（`push` のとき）、`--pushed-out` の書き込み、計画のコメントの編集、状態の保存
  - `metrics.failed_tests` に載せるのは、プランの枝の `ndf route repeat` が同じ原因を `cause_key`（`core/route/__init__.py`）で数えるためである。このキーは停止の種類と `metrics.failed_tests` だけを比べる。載せないと、どの `pr_ci_failed` も同じキーになり、原因の違う渡しが続くだけで `same_cause`（2）を超えて `fix_limit` で人へ戻る
- `post_plan_comment` — 事後条件: 戻り値は `written`・`unchanged`・`failed`・`skipped`。`state["plan_comment"]` は `{id, url, digest}`。副作用: PR のコメントの作成か編集
- `publish` — 副作用: `post_plan_comment`、`logs/report.md` の書き込みと所有の記録、履歴の追記

`Closing` は、作業場所・読み取り用ディレクトリ・GitHub・状態と `save`、PR・ブランチ・対象範囲、必須とテストのチェック・`max_fix`・手元の経路の設定、担当を起動する関数・`Ports` を持つ。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `start_failed` | チェックを読めない | 通信・認証 | `GitHubError` | 呼び出し元へ返す | `transient` | 打ち直せる |
| `start_failed` | 実行し直せない | GitHub Actions でないチェック・`run_id` が無い・要求の拒否 | `GitHubError`・応答の欠け | `baseline.reruns` に足し、実行し直さずに名前を返す | `pr_ci_failed` | `ci-fix` へ渡す。同じコミットで実行し直しを試し直さない |
| `start_failed` | 待ちの上限で実行中か割り当て待ちのチェックが残る | CI の遅れ | `Reading` の `running`・`queued` | 止める（`final` は `stopped`） | `ci_pending`・`infra_wait`・`wait_timeout` | push しない。打ち直すと待ち直す |
| `conclude` | 停止の理由に当たる | 衝突・push・CI の待ち・安全網 | 各部品の `GateStopped`・`DriveStopped` | 止める（`final` に `stopped`・`kind`・`detail`） | 停止理由 | 打ち直すと最終ゲートから |
| `hand_off` | push の拒否 | 保護・先頭の移動 | 終了コード | 止める | `push_rejected` | 打ち直すと送ってから渡す |
| `post_plan_comment` | 書けない | 通信・権限 | `GitHubError` | 既定値で続ける（`failed`。結果は変えない） | 標準エラーに 1 行 | 次の出口で書き直す |
| `publish` | 履歴かログを書けない | ファイル | `OSError` | 既定値で続ける | 標準エラーに 1 行 | 結果は変えない |

### 処理の手順

`conclude` の 1 周は次の順である。表の 1〜5 行目は上から順に確かめ、当たった行で周を終える。6 行目から下は、`decide` が返した `kind` ごとの処理である。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `conclude` | `final.status` が `passed`、または `ending` がある | 何もせず、記録済みの終わり方を返す。`status` の無い記録は未実施として最初から（不変条件 I6） |
| 同上 | 最初の push の前に、静的解析より先に `start_failed(wait=False)` が名前を返す | 静的解析も修正担当の起動もせず `hand_off("pr_ci_failed", push=False)`（決定 18） |
| 同上 | 静的解析の `enforce` が名前を返す（自分の組をすべて戻しても違反が残る） | `hand_off("pr_local_failed", push=True)`（決定 20） |
| 同上 | 手元の経路 | `run_local_gate`。`passed` は完了（採った項目が 1 つも残らなければ見送り）、`failed` は `hand_off("pr_local_failed", push=False)` |
| 同上 | 最初の push の前に `start_failed(wait=True)` が名前を返す | push も直しもせず `hand_off("pr_ci_failed", push=False)`（決定 18） |
| 同上 | `decide` が `completed`・`signed_off`・`withdrawn` | `ending` を記録して終える。`blame` があり、その周で自分の失敗が消えたときは、先に `finish_blame(cleared=True)` を呼ぶ |
| 同上 | `merge_base` | ベースを `merge_recorded` で含めて次の周 |
| 同上 | `fix` | 最終ゲート修正。範囲の中の直しは記録の組を足し、範囲の外を変えた直しは `check_fix` で戻す。どちらも次の周（静的解析から） |
| 同上 | `revert` | `culprit_gate` の処理の手順で原因の項目を戻し、次の周（静的解析から）。直しの回数は増やさない。CI の経路の新しい順の戻しで `step_newest` が偽を返した（周の上限に達した）ときは、残る組を戻さずに `hand_off("pr_ci_failed", push=True)`（決定 9） |
| 同上 | `handoff` | `hand_off("pr_ci_failed", push=True)`（決定 20） |
| 同上 | `stop` | `final` を `stopped` にして `GateStopped` |

- 繰り返しの終わる条件: 直しは `max_fix` 回まで。ベースのマージの周は 3 回まで（定数 `BASE_ROUNDS`）で、超えたら `base_conflict` で停止する
- 保護するファイルの検査は手元の経路だけが持つ。この実行のコミットが当たれば、`run_local_gate` がそのファイルを変えた組だけを `culprit_gate.revert_culprit`（`source: protected`）で戻し、次の周へ進む
- テスト以外の失敗の直しは、落ちたチェックの名前を指示文に載せる。テストの失敗は、これまでと同じく落ちたテストの id を載せる

`post_plan_comment` は次の順で書き先を決める。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `post_plan_comment` | `items` も `ending` も無く、停止の種類が `pr_ci_failed` でない（計画の前の停止） | `skipped` |
| 同上 | 本文のハッシュ値が前と同じ | `unchanged` |
| 同上 | 状態にコメントの ID がある | 編集する。失敗したら次の行へ |
| 同上 | PR のコメントのうち、認証している利用者が書き、目印（`report_decide.MARKER`）で始まるものがある | 最後の 1 件を編集する |
| 同上 | それ以外（認証している利用者を読めない場合を含む） | 新しく作る |

目印で探すのは、状態を捨てた実行や `ndf refactor release` の後の実行でも、コメントを 1 件に保つためである（不変条件 I7）。探す対象は、書き手のアカウント ID（`Authored.author_id`）が `GitHub.viewer()` の `account_id` と同じコメントに限る。GitHub では書き込み権限を持つ利用者が他人のコメントを編集できるので、目印だけで探すと、目印ごと本文を貼った人や別の利用者のコメントを計画の本文で上書きしてしまうためである。`viewer` の `account_id` が 0（読めない）なら、目印で探さずに新しく作る。`viewer` は 1 回だけ読むので、この確かめで GitHub の呼び出しは状態にコメントの ID が無い場合の 1 回だけ増える。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `conclude` | 待つ PR・コミット・チェック | 標準エラーと状態の `final` | — |
| `ending_output` | `{ending, commit, reason, failed_checks, checks, base_merged, reverted}` | 結果 JSON の `outputs.refactor_ending`。`metrics.ending` と `summary` の先頭（完了・責了・見送り） | 静的解析の出力 |
| `post_plan_comment` | 設計文書の「計画のコメント」の項目 | PR のコメント | AI の出力ログの中身・静的解析の出力 |
| `publish` | `{kind: outcome, …}` の 1 行 | 配分の履歴 | 対象のコードの中身 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `start_failed` | 成功は None | 終わっていないチェックは、待たない読み取りで None。待ちの上限で現れないだけなら None。直した PR の先頭をマージした後は、そのコミットのチェックを読む。初めての失敗は実行し直して None、`baseline.reruns` にあるコミットの失敗は名前を返す | 実行し直した後も失敗なら担当を起動しない。実行し直しを拒まれたら名前を返す。待ちの上限で実行中なら停止 |
| `conclude`・`hand_off` | 衝突も失敗も無ければ完了 | 前からの失敗だけで責了。`ok` で返る。項目がすべて戻れば見送り。新しい順の戻しが `rounds` 周に達すると、残る組を戻さずに `pr_ci_failed` | 上限で原因の項目だけが戻る。組をすべて戻しても落ちれば push して `pr_ci_failed`。渡した後は `blame` が無く、`metrics.failed_tests` に落ちたものの名前がある。停止の後の打ち直しは提案・実装を起動しない |
| `ending_output` | 責了と完了が違う値。戻した項目の `culprit` が `culprit`・`suspected`・`involved` のどれかになる。項目の検証で戻した項目は `culprit` | マージが無ければ `base_merged` が偽。`reverted_as` の無い戻した項目は `culprit` | — |
| `post_plan_comment`・`publish` | 計画の時点で 1 件 | 状態が無くても目印で同じコメントを編集 | 書けなくても結果が変わらない。他人のコメントは目印があっても編集せず、新しく作る |

## 効き目の測定（`effect.py`・`effect_decide.py`・`items_decide.py`・`prompt_decide.py`）

満たす決定: 決定 11〜13・16、受け入れ条件 20〜22・25

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `effect_floor` | `effect_decide.py` | 新設 | `(project: Mapping) -> dict` | 上限の方針（`c/limits/cross-refactoring.effect-floor.json`）の既定値を、`.ndf/project.json` の `refactor.effect_floor` に書いたキーで上書きした基準 `{complexity, length}` |
| `screen` | 同上 | 新設 | `(item: Mapping, before: Optional[Mapping], duplicate_ok: bool, rejected: Sequence, require_kind: bool, floor: Mapping) -> Optional[str]` | 見送る理由。残すなら None |
| `after_of` | 同上 | 新設 | `(target: Optional[Mapping], added: Sequence[Mapping]) -> Optional[dict]` | 対象と足した関数の、複雑度と行数それぞれの最大 |
| `totals` | 同上 | 新設 | `(items: Sequence) -> dict` | 採った項目の前後の合計と、測れた項目の数 |
| `functions` | `effect.py` | 新設 | `(work: Path, path: str) -> Optional[dict[str, dict]]` | ファイルの関数ごとの `{complexity, length}`。対応しない言語は None |
| `measure` | 同上 | 新設 | `(work: Path, path: str, symbol: str) -> Optional[dict]` | 対象の関数の値。関数でない・見つからなければ None |
| `exists` | 同上 | 新設 | `(work: Path, ref: Mapping) -> bool` | `duplicate_of` の場所（ファイルと、指定があれば名前）が実在するか |
| `screen_items` | 同上 | 新設 | `(work: Path, items: Sequence, rejected: Sequence, require_kind: bool, floor: Mapping) -> tuple[list, list]` | 項目に `effect.before` を付け、残すものと理由つきの見送りに分ける。`floor` は `drive` が `effect_floor` で読んで渡す |
| `record_after` | 同上 | 新設 | `(work: Path, item: dict) -> None` | 採った項目に `effect.after` と、変えたファイルの行数の合計を書く |
| `lint_fix` | `prompt_decide.py` | 新設 | `(pr: int, failures: Sequence[str]) -> str` | 静的解析の違反を直す指示文 |
| `propose` | 同上 | 変更 | `(pr, touched, candidates="", mvv="", rejected=()) -> str` | 前の取り消しの対象・手法・理由を載せ、出し直すなら `answers_rejection` を求める |
| `plan` | 同上 | 変更 | `(pr, proposals, mvv="", rejected=()) -> str` | `effect_kinds`・`duplicate_of`・`answers_rejection` を結果の形に足す |
| `final_fix` | 同上 | 変更 | シグネチャは変えない | 文面を「テスト」から「テストと検査」にする |
| `merge_proposals` | `items_decide.py` | 変更 | シグネチャは変えない | `answers_rejection` を落とさずにまとめる |
| `plan_items` | 同上 | 変更 | シグネチャは変えない | `PLANNED` に `effect_kinds`・`duplicate_of`・`answers_rejection` を足す |

`measure` は、Python では `symbols_decide.python_symbols` の行の範囲にある関数を、ほかの言語では名前の最後の要素（`.` と `::` で区切る）が一致する関数を選ぶ。`lizard` の関数名はクラス名を持たないためである（1.26.1 で確かめた）。行数は `FunctionInfo.length`、複雑度は `cyclomatic_complexity` を使う。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `functions`・`measure` | 読めない・解析の例外・対応しない言語 | ファイル | `get_reader_for` が None・`OSError`・`UnicodeDecodeError` | 既定値で続ける（None＝未測定） | 項目に「未測定」 | 基準を当てない |
| `exists` | ファイルが無い・対象の外のパス | 申告の誤り | パスの解決 | 既定値で続ける（偽） | 見送りの理由 | — |
| `screen_items` | 申告の形が違う | 担当の結果 | 型の確かめ | 既定値で続ける（申告なしとして扱う） | 見送りの理由 | — |
| `record_after` | 対象の関数が消えた | 抽出や改名 | `measure` が None | 既定値で続ける（足した関数の最大だけ） | 計画のコメントに「未測定」 | — |

`lizard` が対応しない拡張子も別の言語の解析部で読むため、`get_reader_for` が None のファイルは解析に渡さない。

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `screen` | 同じ `path`・`symbol`・`technique` の取り消しがあり、`answers_rejection` が空 | 見送る（前の理由を添える） |
| 同上 | `require_kind` で、`effect_kinds` に 3 つの値がどれも無い | 見送る |
| 同上 | `duplication` で `duplicate_ok` が偽。ほかの種類が無い | 見送る |
| 同上 | 残る種類が `complexity`・`length` だけで、複雑度が `floor.complexity` 未満かつ行数が `floor.length` 未満 | 見送る |
| 同上 | 測れない | 残す（「未測定」） |

計画の担当が結果を返さず提案を項目にする場合は `require_kind` を偽にする。その場合も、上の表の取り消し済みの条件（1 行目）と測定値の条件（4 行目）は当てる（受け入れ条件 20・21）。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 効き目の基準の既定値 | 設定値 | `c/limits/cross-refactoring.effect-floor.json`（`read_by` は `effect_decide`） | `complexity` 5・`length` 20 |
| プロジェクトごとの効き目の基準 | 設定値 | `.ndf/project.json` の `refactor.effect_floor`（省略可）。`c/schemas/ndf-settings/project.schema.json` の最上位に `refactor` を足し、`effect_floor` は正の整数の `complexity`・`length` を持つ（どちらも省略可、ほかのキーは不可） | 無し（既定値を使う） |
| 上限の方針のキー `complexity`・`length` | 型 | `c/schemas/limits.schema.json` の `properties` に足す | — |
| 効き目の種類 | 定数 | `effect_decide.py` | `complexity`・`length`・`duplication` |
| 項目の `effect` | 型 | 状態の `items[].effect` | `{kinds, before, after, files_lines}` |

指示のテンプレート 4 つ（`prompts/add-tests.md`・`implement.md`・`fix.md`・`final-fix.md`）からは `Item-Id` の記述を削る（決定 16）。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `screen` | 基準に当たる項目は残る | 複雑度 5・行数 20 は残る | 小さい対象・申告なし・取り消し済みは見送る |
| `effect_floor` | 設定が無ければ既定値 | `length` だけを書けば `complexity` は既定値 | — |
| `after_of`・`totals`・`record_after` | 抽出した関数を含めた最大 | 対象が消えても値が残る | 未測定は合計に入れない |
| `functions`・`measure`・`exists`・`screen_items` | クラスのメソッドを測る | 入れ子の関数がある | シェルは None。実在しない `duplicate_of` は偽 |
| `lint_fix`・`propose`・`plan`・`final_fix` | 取り消しの理由が載る | 取り消しが無ければ載せない | — |
| `merge_proposals`・`plan_items` | 新しい欄が残る | 欄が無くても項目になる | — |

テストは `test_effect.py` に置く。

## 履歴（`allocation.py`・`allocation_history_decide.py`）

満たす決定: 決定 13・15、受け入れ条件 20・22

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `append` | `allocation.py` | 新設 | `(work: git.Git, row: Mapping) -> Optional[Path]` | 履歴へ 1 行を足す |
| `rows` | 同上 | 新設 | `(work: git.Git, kind: str) -> list[dict]` | 指定の `kind` の行を古い順に返す |
| `record_run` | 同上 | 変更 | シグネチャは変えない | `append` を使う（行の中身は同じ） |
| `rejected_row` | `allocation_history_decide.py` | 新設 | `(item: Mapping, reason: str, pr: int, at: str) -> dict` | `kind: rejected` の行 |
| `outcome_row` | 同上 | 新設 | `(state: Mapping, version: Optional[str], result: str, at: str) -> dict` | `kind: outcome` の行。`result` は終わり方か停止の種類 |
| `summarize` | 同上 | 新設 | `(rows: Sequence) -> list[dict]` | `outcome` の行をバージョンごとに集計する |

- `append` — 副作用: 履歴のファイルへの追記。リモートが GitHub でなければ書かずに None
- `rows` — 副作用: 履歴のファイルの読み取り

`version` は `identity.version_of(identity.ROOT)` で読む。`kind: run` の行は、これまでと同じく完了の実行だけが足す。`rejected` の行は、二分探索（静的解析・CI の経路・手元の経路）で原因と特定した項目と、項目の検証（`_verify`）で戻した項目に書く。新しい順の戻しで落ちが消えた直前の項目（`suspected`）と、巻き込みの項目には書かない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `append` | 書けない | ファイル | `OSError` | 呼び出し元へ返す | `publish` が標準エラーに出して続ける | 行が欠けるだけ |
| `rows` | 壊れた行 | 手の編集 | JSON の読み取り | 既定値で続ける（飛ばす） | 無し | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `append`・`rows`・`record_run` | 足して読める | 配分の表は `kind: run` だけを読む | 壊れた行を飛ばす |
| `rejected_row`・`outcome_row`・`summarize` | バージョンごとの回数と効き目 | 行が無ければ空。バージョンが読めなければ「不明」 | — |

## 作業場所の片付けと担当のファイル（`workspace.py`・`launch.py`）

満たす決定: 決定 4・17、受け入れ条件 26、不変条件 I3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `owned_files` | `launch.py` | 新設 | `(req: Request, dirs: Dirs) -> tuple[Path, ...]` | 起動が `logs/` に作るファイル（`AgentPaths` の 4 つと回収した結果） |
| `record_owned` | `workspace.py` | 新設 | `(state: dict, paths: Sequence[Path]) -> None` | あるファイルを `gate_logs` に `{name, st_dev, st_ino, kind: "agent"}` で足す |
| `release_logs` | 同上 | 新設 | `(root: Path, state: dict) -> list[str]` | `kind: agent` のファイルを消し、空の `read/`・`logs/` を消す。残した理由を返す |
| `sweep_refs` | 同上 | 新設 | `(repo: git.Git, now: float) -> list[str]` | `refs/ndf/refactor/` を `ref_action` で片付け、残した参照の名前と理由を返す |
| `sweep` | 同上 | 変更 | シグネチャは変えない | ログの期限の掃除に `sweep_refs` を足す。これまでの掃除は、`NDF_WORKTREE_BASE` が無ければ前のバージョンの位置（`<メインディレクトリ>/.worktrees/.ndf`）の `rf<PR>/` のログも見る。この設計でも、この掃除は変えずに残す |
| `_drop_empty` | 同上 | 変更 | シグネチャは変えない | `read/` も空なら消す |

- `release_logs` — 副作用: 記録したファイルと同じ識別子のファイルの削除、空のディレクトリの削除
- `sweep_refs` — 副作用: `delete_ref`。含まれるかは `git rev-list <参照> --not --remotes` が空かで見る
- `sweep` — 副作用: これまでの掃除と `sweep_refs`

`logs/report.md` も `record_owned` に載せる。手元の最終ゲートのログ（`kind` を持たない記録）は、これまでの期限（30 日）のままにする。

`cli._release_held` は、次の順で処理する。停止の後は PR に届いていないコミットが作業場所に残り、これまでのとおり `git worktree remove --force` で外すだけでは、どの参照からも辿れなくなるためである（不変条件 I3）。

1. 作業場所を外す前に、`work` の HEAD（`work` が無ければ状態の `head`）を `target.save_unsent` に渡し、PR に届いていないコミットを参照へ保存する
2. 保存できなければ、作業場所を外さず、状態も削らず、理由を `items` の `kind: kept` に載せる
3. 作業場所を外した後に `release_logs` を呼び、保存した参照と残した参照を `items` の `kind: kept` に載せる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_release_held` | 届いていないコミットを保存できない | 参照の書き込みの失敗 | `save_unsent` の `SyncRefused` | 既定値で続ける（作業場所を外さずに残す） | `items` の `kind: kept` に理由 | 原因を直して `release` を打ち直す |
| `release_logs` | 消せない・記録と違うファイル | 権限・利用者が置き換えた | `_same`・`OSError` | 既定値で続ける（残す） | `items` の `kind: kept` | 次の掃除が見直す |
| `sweep_refs`・`sweep` | git の失敗 | リポジトリの状態 | `GitError`・`OSError` | 既定値で続ける | 標準エラーに 1 行（結果は変えない） | 次の実行で見直す |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ PR の `run` と `release` | 作業場所・状態・コメント | これまでの PR の排他ロック（`hold_pr`）。`locate` で PR を決めてから取る | 取れなければ何も変えない |
| 別の PR の実行 | 退避の参照 | ロックなし。参照の削除は古い値を指定する | 消すのは含まれる参照と期限切れだけ |
| 別の PR の実行 | 配分の履歴 | これまでと同じ 1 行の追記 | 壊れた行は飛ばす |
| 打ち切りと打ち直し | 作業場所と状態 | `running`・`reverting`・`merging` を操作の前に書く | 打ち直しが `decide_workspace` で続きを決める |
| 人の push と実行 | PR のブランチ | 強制 push をしない。`send` がマージして含める | 断られたら `push_rejected` |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_release_held`・`save_unsent` | 停止の後の `release` で、送っていないコミットが参照に残る | すべて届いていれば参照を作らない。保存できなければ作業場所を外さない |
| `owned_files`・`record_owned`・`release_logs`・`_drop_empty` | 片付けの後にログと空のディレクトリが残らない | 作られなかったファイルは記録しない | 利用者が置いたファイルは残る |
| `sweep_refs`・`sweep` | 含まれる参照は消える | `own/` は期限で消える | `other/` は残り、理由を知らせる |

退避の参照の期限は `c/limits/cross-refactoring.saved-ref.keep.json`（`seconds` 2592000、`read_by` は `workspace`）に置く。

## 計画のコメント（`report_decide.py`・`adapters/publish.py`）

満たす決定: 決定 14、受け入れ条件 7・13・23・24、不変条件 I7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `plan_comment` | `report_decide.py` | 変更 | `(pr: int, state: Mapping, outcome: str, limit: int = COMMENT_CHARS) -> str` | 終わり方（PR の落ちで渡した場合はその旨）・マージの有無・予算・採った項目（戻した項目は理由と原因か巻き込みか）・見送った提案・最終ゲートの本文を `limit` 以下で作る |
| `report` | 同上 | 変更 | シグネチャは変えない | 完了報告に終わり方と効き目を足す |
| `edit_comment` | `adapters/publish.py` | 新設 | `(self, number: int, comment_id: int, body: str) -> Published` | これまでの `comment` と同じ検査をしてから、コメントを書き換える |

- `edit_comment` — 副作用: GitHub の `PATCH /repos/<repo>/issues/comments/<id>`

`drive.Ports.comment` の差し替えの形は `(work, pr, body, comment_id) -> (url, comment_id)` にし、`comment_id` が 0 なら作る。目印を探す読み取りは `GitHub.comments` を使い、書き手を `GitHub.viewer()` の `account_id` で絞る（`CommentPort` に両方を持たせる）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `edit_comment` | コメントが消えた・書き手が違う | 人の操作 | `GitHubError` | 呼び出し元へ返す | `post_plan_comment` が次の書き先へ進む | 結果は変えない |

### 処理の手順

`plan_comment` は上から順に試し、`limit` 以下になった本文を返す。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `plan_comment` | 全部を載せて `limit` 以下 | そのまま |
| 同上 | 超える | 見送った提案の要約の列を省く |
| 同上 | まだ超える | 各行の理由を先頭から同じ文字数に切り詰め、切り詰めたことを本文に書く。行は落とさない |

`COMMENT_CHARS` は 60000 で、GitHub のコメントの上限（65,536 文字）から、書く前の検査が足す分の余裕を引いた値である。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `plan_comment`・`report` | 見送った提案がすべて理由つきで載る。責了は確かめの行を持つ | 上限を超えても 1 件で、すべての行が残る | 静的解析の出力が載らない |
| `edit_comment` | 同じ番号を書き換える | — | 失敗が例外で返る |

## 承認資料と出力の語彙（`asking.py`・コントラクトの JSON）

満たす決定: 決定 10、受け入れ条件 7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `refactor_lines` | `s/progress/gate/asking.py` | 新設 | `(held: Mapping[str, Any]) -> list[str]` | 終わり方・コミット・理由・落ちたチェック・確かめのコマンドと成否の箇条 |
| `material` | 同上 | 変更 | シグネチャは変えない | 設計承認ゲート以外で、文脈に `refactor_ending` があれば「リファクタリングの終わり方」のセクションを足す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `outputs.refactor_ending` | 型 | `c/schemas/result.schema.json` の `$defs/outputs`（`ending` は 3 値、`checks` は `{suite, command, passed}` の並び、`base_merged` は真偽、`reverted` は `{item, reason, culprit}` の並びで `culprit` は `culprit`・`suspected`・`involved` の列挙） | — |
| `refactor_ending` | 型 | `c/workflow/context.schema.json`（`x-source` は工程「リファクタリング」の結果の outputs） | — |
| 工程の出力 | 設定値 | `c/workflow/stages/refactor.json` の `metadata.ndf.outputs` と `optional_outputs` | `refactor_ending` |
| 結果の計測値と項目 | 型 | `c/schemas/io/refactor.result.schema.json` | `metrics.ending`、`kind: final` の欄（`means`・`checks`・`failed_checks`・`pr`・`kind`・`detail`）、`kind: history` |

`optional_outputs` にも載せるのは、工程を飛ばした場合と手で終えた場合（`ndf progress finish`）に、値が無くても、出力の不足とみなさないためである。承認資料の書き方は `development-workflow` の `references/approval-request.md` にも足す。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `refactor_lines`・`material` | 責了の資料が確かめの行を持つ | 値が無ければセクションを足さない | 完了と責了の語が違う |

## 設定と手順書（`.ndf/project.json`・Skill の文書）

満たす決定: 決定 6・7・16・19、受け入れ条件 12・14・25・29

`.ndf/project.json` は次のように変える（設計文書の「人へ残す判断」。設計の承認で見る）。

| 場所 | 足す・外す値 |
| --- | --- |
| `test.ci.check` | `"pytest"` |
| `test.suites` | `ndf-check`（`kind: lint`、`command` は `plugins/ndf/bin/ndf check`、`ci_jobs` は `.github/workflows/script-structure.yml`） |
| `test.suites` | `glossary`（`kind: lint`、`command` は `plugins/ndf/bin/ndf records glossary render --check && plugins/ndf/bin/ndf records glossary meanings`、`ci_jobs` は `.github/workflows/glossary.yml`） |
| `test.ci_exempt` | `.github/workflows/glossary.yml` の行を外す |

どちらの suite も `scope_command` を持たない。Skill の文書（`SKILL.md` と `docs/` の 3 つ）には、省ける引数、3 つの終わり方、原因の項目だけを戻すこと、打ち直し、静的解析、効き目の基準を書く。停止 `pr_ci_failed`・`pr_local_failed` の後に `ci-fix`・`fix` で直して push してから打ち直す手順（単独起動の場合）も書く。「停止したら取り消さずに人へ渡す」の記述を直す。手順書の文言を照合するテストは書かない。

## 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段（`plugins/ndf/src/ndf/` を検索した） | 結果 |
| --- | --- | --- | --- |
| `merge_in`・`in_progress`・`save_ref`・`refs_under`・`delete_ref` | `sync_fetched`・`release/units.py` のマージ | `git grep` で `merge`・`update-ref`・`REVERT_HEAD` | `sync_fetched` は載せ直しで使えない。`units.py` は別の `domains` で import できない。`Git.attempt`・`conflicted_files`・`untracked_in_the_way`（`adapters/git_untracked.py`）を使う |
| `select_pull`・`locate`・`scope_of` | `GitHub.open_pulls_of_head`・`pull`・`fetch_base`・`Git.changed_files`・`drive._fetch_both` | `adapters/github.py`・`worktree.py` の定義 | 使う（`_fetch_both` は移す） |
| `merge_recorded`・`sync_base`・`prepare` | `workspace.prepare`・`sweep_orphans` | `workspace.py` | `workspace.prepare` を呼ぶ。合わせる処理は無い |
| `rerun_identity`・`rerun_mismatches`・`done_args`・`decide_workspace` | `drive.RunConfig.args`・`_resume_mismatch`・`finished_decide` | `drive.py` | `finished_decide` は使う。ほかは置き換える |
| `add_segment`・`kept_segments`・`segment_own_commits`・`ref_name`・`ref_action` | `phase_decide`・`worktree.own_commits` | 定義の確認 | `phase_decide` は工程の起点だけ。`worktree.own_commits` はリモートとの差で、記録の組ではない |
| `save_unsent` | `worktree.release`・`worktree.own_commits` | 定義の確認 | どちらもコミットを参照へ保存しない。`save_ref` と `ref_name` を使う |
| `squash_revert`・`try_undo`・`undo`・`resume_undo` | `git grep` で `revert`・`commit-tree` | 同左 | 打ち消しの部品は無い |
| `read_lint_suites`・`classify`・`culprit`・`undo_candidates`・`check`・`find_culprit`・`enforce`・`settle_undo` | `scoped.suite_of`・`verify.failing`・`at_commit`・`bisect` | `testing/scoped.py`・`verify.py` | `suite_of` は `{paths}` の無い suite を返さず使えない。`slots.run_command`・`fill_paths`・`detach_clean` は使う。`bisect` は並びの検索で、関数の判定には使わない |
| `check_run` | `crossreview/report_decide._test_runs` | `git grep signed_off` | 行の形を `core` へ移して両方が使う |
| `prior_failures`・`own_failures`・`decide`・`decide_local` | `ci.Classifier`・`ci.split_failed`・`local_gate._compare` | `adapters/ci.py` | `Classifier` は停止の種類だけを返し、前からの失敗を扱わない。`is_test_check` は使う |
| `conflicting`・`conclusions`・`gate_once`・`own_changed` | `ensure_mergeable`・`ci.latest`・`GitHub.check_runs`・`protected_changes` | `final_gate.py`・`local_gate.py` | 使う（形を変える） |
| `start_failed`・`conclude`・`hand_off`・`ending_output`・`post_plan_comment`・`publish` | `final_gate.run_gate`・`drive._plan_comment`・`_publish`・`ci.Watch.until` | `drive.py` | 移して広げる。待ちは `Watch.until` を使う。これまでの `run_gate` は、直しの起点の HEAD を取る前に `workspace.reset_results(coding=True)` を呼ぶ（#4244）。`run_gate` を消した後も、この呼び出しは `conclude` の最終ゲート修正の周（手順の `fix` の行）へ移して残す |
| `edit_comment` | `crossreview/cli.py`・`leftover.py` の `PATCH issues/comments` | `git grep PATCH` | `Publisher` に無いので足す。cross-review の呼び出しはこの変更では置き換えない |
| `screen`・`after_of`・`totals`・`functions`・`measure`・`exists`・`screen_items`・`record_after` | `symbols_decide.python_symbols`・`lizard` | `git grep complexity` は 0 件 | `python_symbols` と `lizard` を使う |
| `lint_fix` | `prompt_decide.fix`・`final_fix` | `prompt_decide.py` | 項目の失敗のキーや CI のテストを前提にした文で、使えない。`COMMIT_RESULT` は使う |
| `append`・`rows`・`rejected_row`・`outcome_row`・`summarize` | `allocation._rows`・`record_run`・`run_row` | `allocation.py` | 読み書きを共通にする |
| `owned_files`・`record_owned`・`release_logs`・`sweep_refs` | `gate_logs`・`_sweep_entry`・`_same` | `workspace.py` | 記録の形と同一性の確かめを使う |
| `_test_check`・`_history`・`refactor_lines` | `means.decide`・`cli._state`・`asking.bullets` | 定義の確認 | `means` は `test.ci.check` を読まない。`bullets` は使う |
