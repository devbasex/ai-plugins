# 振り返り・棚卸し: 成果が GitHub に残ったときだけ工程が終了になるの実装計画（#5281）

受け入れ条件のハッシュ値: #5281=e0865d1822d9

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)。元の Issue は https://github.com/devbasex/ai-plugins/issues/5281 である。受け入れ条件は `5281:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [design.md](./design.md)。詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`。不具合の直しだが、コマンド `ndf records retro-check` と `ndf issues apply --unattended` を足すので、公開インターフェースが変わる。触るファイルも 26 ある。同じスプリントの #5267 と合わせて課題が 2 つあるので、実装計画は省けない

## 修正対象

詳細設計書の「モジュールマップ」の表と、構成要素ごとの関数の仕様からコピーする。関数ごとの入力・返り・異常系は詳細設計書にあるので、ここにはコピーしない。パスは `plugins/ndf/` からの相対である。

| ファイル | 変える中身 |
| --- | --- |
| `contracts/templates/retrospective.json` | ステップを `context` → `work` → `check` にし、`check` の打ち直しを `work` から始める（`resume`） |
| `contracts/templates/backlog-refinement.json` | ステップを `work` → `apply` にし、`apply` が `invalid` で止まったときだけ `rework` → `reapply` へ進める |
| `contracts/worker/kinds.json` | `retrospective` の `summary`、`backlog-refinement` の `work` と `summary` を変える |
| `contracts/causes/needs_key.json`（新設） | 停止理由 `needs_key`（課題管理の API キーが無い）を足す |
| `contracts/domains/ndf-files.json`・`docs/contracts/files.md` | 決定に使う順位の記録 `backlog-rank-decided` の行を足す |
| `src/ndf/progress/run.py` | `_run_step` がプランの工程にも `NDF_MACHINE_ID` と `NDF_STEP_WORK_DIR` を渡す。定数 `WORK_DIR_ENV` を置く |
| `src/ndf/progress/tickets_stage.py` | `first_entered` を新設する |
| `src/ndf/domains/records/retro_check.py`（新設） | `retro_check`・`add_retro_check`・`load_settings`・`closing_mode`・`read_result`・`classify`・`row_findings`・`retro_finding`・`evidence_finding`・`issue_referenced`・`verdict_findings`・`read_states`・`write_context` と型・定数 |
| `src/ndf/domains/records/cli.py` | `_parser` に `retro-check` の登録を 1 行足す |
| `src/ndf/domains/backlog/actions_decide.py` | `target_changes`・`unattended_gate`・`unattended_move`・`milestone_action`・`reschedule_key`・`reparent_key`・`history_result`・`empty_plan_error`・`proposal_digest`・`undecided` と型 `Wrote`・`Held`・`MilestoneChange` を新設し、`journal_key`・`plan_errors`・`diff`・`after_write`・`Diff` を変える |
| `src/ndf/domains/backlog/actions.py` | `apply_actions`・`reschedule`・`_one`・`create` を変え、`recheck_recorded`・`confirm_milestones`・`refresh_conflicts`・`write_conflicts`・`write_undecided`・`held_items`・`planned_keys`・`Journal.put_verified`・`Journal.put_check`・`Journal.put_decided` を新設する |
| `src/ndf/domains/backlog/plan_decide.py` | `changed_candidates` を新設する |
| `src/ndf/domains/backlog/reparent.py` | `entries_of`・`apply` を変え、決めたときの親とリポジトリも含めて照らし、付け直しの開始と成功を記録する。`reparent_items` を新設する。`revert` は変えない |
| `src/ndf/domains/backlog/issues_gh.py` | `set_milestone` が応答を返す。`create_issue` と `set_parent` が 1 回だけ送る経路を持つ。`issues_by_numbers`・`milestone_events`・`find_created`・`parent_ref` を新設する |
| `src/ndf/domains/backlog/issues_redmine.py` | `issues_by_numbers`・`version_events`・`parent_ref` を新設する。`set_parent` が `before_send` を受ける |
| `src/ndf/domains/backlog/cli.py` | `cmd_apply` が `--unattended` を受け、`--plan` を省けば作業の保存先の計画を読む。`_unattended_outcome`・`_keyless_outcome`・`recorded_moves` を新設する。`cmd_rank`・`_save_rank` が `--decided` を受け、決めた候補が変わっていれば保存せずに止まる。`_checked_rank` が 2 つの順位の記録から計画と同じものを選ぶ |
| `docs/contracts/commands.md`・`docs/contracts/exit-codes.md` | `ndf records retro-check`・`ndf issues apply --unattended`・`ndf issues rank --decided` の引数と結果、停止理由 `needs_key` を載せる |
| `skills/progress-tracking/SKILL.md`・`skills/retrospective/SKILL.md`・`skills/backlog-refinement/SKILL.md` | 工程のプランでは、閉じるのは振り返りの worker、反映はプランのステップ、残った項目を決めるのは conductor と定める |
| `skills/development-workflow/references/approval-answer.md` | `ndf progress wait` の結果の表に、棚卸しの止まりを `backlog-refinement` の手順へ渡す行を足す |
| `tests/domains/records/test_retro_check.py`（新設） | `retro-check` の判定と、振り返りのプランのステップの並びを縛る |
| `tests/domains/backlog/test_apply_actions.py`・`tests/domains/backlog/test_issues_cli.py` | `--unattended`・マイルストーンの付与・棚卸しのプランのステップの並びを縛る |
| `tests/progress/test_backlog_handoff.py`（新設） | 決定待ちの止まりが `ndf progress wait` の結果に残り、打ち直しが `apply` から続くことを縛る |

## タスク分解

分け方と順番の理由: 振り返りと棚卸しは互いのコードを呼ばないので、2 つの流れに分ける。どちらの流れも、確かめや反映をするコマンドを先に作り、最後に工程のテンプレートへつなぐ。テンプレートを先に変えると、まだ無いコマンドをプランが呼び、進行中のスプリントの工程が止まるためである。不具合の直しなので、振り返りの流れの最初のタスクは再現のテストから始める。このテストは、worker が投稿しなかった結果で止まることを示す（今は止まらずに終了になる）。棚卸しの流れでは Task 4 を先に置く。反映の対象を絞る規則（Task 4）が、マイルストーンの付与（Task 5）と Redmine の照合（Task 7）のキーの作り方を決めるためである。conductor の決定を照らす処理（Task 6）は、付与の競合（Task 5）も決める項目に含むので、その後に置く。

### Task 1: 振り返りの結果が無ければ止まる確かめのコマンドを置く

- **対象ファイル:** `src/ndf/domains/records/retro_check.py`（新設）、`src/ndf/domains/records/cli.py`、`src/ndf/progress/run.py`、`src/ndf/progress/tickets_stage.py`、`tests/domains/records/test_retro_check.py`（新設）
- **変更内容:** `retro_check`・`add_retro_check`・`load_settings`・`closing_mode`・`read_result` を置く。`closing_mode` は引数 `deploy_skipped`（`load_settings` がステートマシンの工程「デプロイ」の行が飛ばした状態かを読んで渡す）を受け、真なら設定によらず閉じ方の値 `skipped_deploy` を返す。閉じ方の値は `command`・`manual_record`・`bundle`・`skipped_deploy` の 4 つである。型 `Settings`・`Retro` と定数 `RESULT_FILE`・`CONTEXT_FILE` も置く。`records/cli.py` の `_parser` に `retro-check` を登録する。`run._run_step` がプランの工程にも `NDF_MACHINE_ID` と `NDF_STEP_WORK_DIR`（定数 `WORK_DIR_ENV`）を渡す。`tickets_stage.first_entered` を新設する。管理先が Redmine の実行は GitHub を読まずに `ok` を返し、`outputs.retro_url` に結果のファイルの値をコピーする
- **満たす受け入れ条件:** 5281:5
- **進め方:** 再現のテスト → 通す最小の実装 → `first_entered`・`closing_mode`（工程「デプロイ」を飛ばした実行は設定が `production_pr` でも `skipped_deploy` になることを含む）・`load_settings` の境界値と異常のテストを足す → 整理。再現のテストでは、結果のファイルが無い実行と `retro_url` が無い実行が `stopped`（`incomplete`）になる。今はコマンドが無く、工程は worker の `ok` で終了になる

### Task 2: 結果の行と GitHub の状態を突き合わせる

- **対象ファイル:** `src/ndf/domains/records/retro_check.py`、`tests/domains/records/test_retro_check.py`
- **変更内容:** `read_states`・`classify`・`row_findings`・`issue_referenced`・`retro_finding`・`evidence_finding`・`verdict_findings`・`skipped_findings` を足す。`skipped_findings` は、閉じ方が `skipped_deploy` の実行で、`closed`・`not_closed` の Issue を `close-check` と同じ `close_decide.verdict` にかけ直す。入力は、記録の PR から読んだ、`state_machine` がこの実行の ID のリリース後テストの記録（無ければ記録なしで判定する）で、`close_verdict` は使わない。振り返りのコメントは書き手が `hub.viewer()` と同じかで、根拠の記録は `hub.trusts_strict` で確かめる。`verdict_findings` は、`read_with_map` を 1 回呼んだ結果と、読み済みの振り返りのコメントの投稿時刻から `retro_after` を決める。これらは `retro_check` から呼ぶ。型 `IssueState`・`Comment`・`Finding` と定数 `RESULTS`・`RETRO_MARK` も足す。閉じてよいかは `close_decide.close_verdict` と `record_read.read_with_map` を呼び、同じ規則を持たない
- **満たす受け入れ条件:** 5281:1、5281:2、5281:3、5281:4、5281:6
- **進め方:** 設計書の「テスト設計」の 1〜4・6 と「閉じた時期と根拠」「閉じ方の判定」の行を失敗するテストにする → 通す最小の実装 → 整理。GitHub の読み取りは偽の `GitHub` で、呼び出しの回数も確かめる

### Task 3: 振り返りのプランに確かめのステップをつなぐ

- **対象ファイル:** `contracts/templates/retrospective.json`、`contracts/worker/kinds.json`、`src/ndf/domains/records/retro_check.py`、`docs/contracts/commands.md`、`skills/retrospective/SKILL.md`、`skills/progress-tracking/SKILL.md`、`tests/domains/records/test_retro_check.py`
- **変更内容:** `write_context`（`--context`）を足す。テンプレートのステップを `context` → `work` → `check` にし、`check` に `"resume": "work"` を書く（打ち直しで worker を起動し、欠けを埋めさせるため）。`kinds.json` の `retrospective` の `summary` を詳細設計書のとおり変える。コマンドのコントラクトと 2 つの手順書に、工程のプランでは振り返りの worker が閉じ、`retro-check` が確かめると書く
- **満たす受け入れ条件:** 5281:1、5281:10
- **進め方:** 2 つのテストを先に書く → テンプレートと定義を変える → 今のテストが通ることを確かめる → 整理。今のテストは `test_a_retrospective_without_a_comment_of_the_pr_is_a_bad_report` である。先に書く 1 つ目は、`ndf route render` で組んだプランが 3 つのステップを順に持つテストである。2 つ目は、Redmine の実行で `retro_gap` が `outputs` にコピーされた `retro_url` を読むテストである

### Task 4: 無人の反映の対象と記録のキーを決める

- **対象ファイル:** `src/ndf/domains/backlog/actions_decide.py`、`src/ndf/domains/backlog/actions.py`、`src/ndf/domains/backlog/cli.py`、`tests/domains/backlog/test_apply_actions.py`、`tests/domains/backlog/test_issues_cli.py`
- **変更内容:** `target_changes`・`unattended_gate`・`unattended_move`・`reschedule_key`・`planned_keys`・`empty_plan_error` と定数 `UNATTENDED_DROPS` を新設する。`reschedule` は `unattended` を受け、関数の中で `unattended_move` で絞り込む。`journal_key` は、反映の対象の `changes` を受けるように変える。`_one`・`apply_actions`・`reschedule` が `unattended` と記録を受ける。`cmd_apply` は `--unattended` を受け、`_unattended_outcome` で結果を組む。`--plan` を省けば作業の保存先の `backlog-plan.json`（定数 `PLAN_FILE`）を読む
- **満たす受け入れ条件:** 5281:7、5281:8、5281:9
- **進め方:** 設計書の「テスト設計」の 8・9・決定 3・「反映の対象の絞り込み」・「記録の契約」の行を失敗するテストにする → 通す最小の実装 → 整理

### Task 5: マイルストーンを付け、付けた後に確かめる

- **対象ファイル:** `src/ndf/domains/backlog/actions_decide.py`、`src/ndf/domains/backlog/actions.py`、`src/ndf/domains/backlog/issues_gh.py`、`tests/domains/backlog/test_apply_actions.py`
- **変更内容:** `Diff.milestone`・`milestone_action`・`history_result` と型 `MilestoneEvent`・`Wrote` を足す。`history_result` は書き手と値と履歴の順序で NDF 自身の付与を 1 つに特定し、特定できなければ `unknown` を返す。`changes.milestone` の `null`（解除）は、型 `MilestoneChange` で「変えない」と区別する。`refresh_conflicts` は、決定の無い競合の履歴を読み直して判断材料を最新にする。`diff`・`after_write` と定数 `CHANGE_KEYS`・`CHANGE_SHAPES` に `milestone` を加える。`set_milestone` が応答を返す。`issues_by_numbers`・`milestone_events` を新設する。`confirm_milestones`・`recheck_recorded`・`write_conflicts`・`Journal.put_verified`・`Journal.put_check` を新設する。`recheck_recorded` は食い違いを見つけた操作キーの行に `changed_since_apply` を残す。型 `Conflict` と定数 `CONFLICTS_FILE` も新設する
- **満たす受け入れ条件:** 5281:7、5281:8
- **進め方:** 設計書の「テスト設計」の行を失敗するテストにする → 通す最小の実装 → 整理。テストにする行は 7・決定 4・「書いた後の確かめ」・「計画の作り直し」（`apply-conflicts.json` の上書きと削除）である。読み直さないことは呼び出しの回数で確かめる

### Task 6: conductor の決定がそろうまで棚卸しを終わらせない

- **対象ファイル:** `src/ndf/domains/backlog/actions_decide.py`、`src/ndf/domains/backlog/actions.py`、`src/ndf/domains/backlog/plan_decide.py`、`src/ndf/domains/backlog/reparent.py`、`src/ndf/domains/backlog/issues_gh.py`、`src/ndf/domains/backlog/issues_redmine.py`、`src/ndf/domains/backlog/cli.py`、`contracts/domains/ndf-files.json`、`docs/contracts/files.md`、`tests/domains/backlog/test_apply_actions.py`、`tests/domains/backlog/test_issues_cli.py`
- **変更内容:** 型 `Held` と `undecided`・`held_items`・`write_undecided`・`Journal.put_decided`、定数 `DECIDED_FILE`・`UNDECIDED_FILE` を新設する。`plan_errors` が `decided` の形（`section`・`number` か `title`・`proposal`・`result`・`reason`）を確かめる。決定は `proposal_digest` の値で元の案に結び付け、案が変わった項目だけを未決定に戻す。`_unattended_outcome` は、決定の無い項目が残れば `backlog-undecided.json` を書いて `incomplete` で止まる。`cmd_apply` は、`decided` を持つ計画の全件が反映されたら記録に要約値を残す。止まりの `gaps` には `needs_decision` と `plan_conflict` の行を載せる。`recheck_recorded` は、conductor が変えた項目をその値と比べ、決定の計画で反映した操作も確かめる。`milestone_action` が `milestone_from` を受け、競合の行がある Issue だけを戻せるようにする。戻し先が解除なら外す。`_one` は書き戻しの直前に `refresh_conflicts` で履歴を読み、選び直しがあれば書かない。`rank --decided` は、`changed_candidates` で、決めた番号自身の候補と、依存先を共有する決めた候補のすべての移動元・移動先・依存先を元の順位と照合し、同じなら順位を `rank-decided.json` に書き、違えば書かずに `candidate_changed` で止まる。`_checked_rank` は計画と同じ順位の記録を使う。`_holds` は `needs_decision` の付いた移動も保留の起点にし、`check` はその形を確かめる。`unattended_move`・`planned_keys`・`held_items` は、`check` が返す `holds` を受けて、保留した移動を conductor が決める項目に回す。`recorded_moves` で、決定の移動・マイルストーンの付与と書き戻しと解除・クローズを順位の表に反映する。`backlog-undecided.json` と結果には、既存の Issue の題と本文を載せない。`plan_errors` は、決定の計画の `answer`・`read_at`・`before` の形も確かめる。`reschedule` と `reparent.apply` は、反映済みの操作を書き直さず、人が変えた所属と親を上書きしない。`create` は、`creating` の行と本文の識別子で、途中で止まった起票を `find_created` で探し、作られていないと確かめた（`resend`）ときだけ送り直す。`recheck_recorded` は付け直した親も確かめる。親は `parent_ref` でリポジトリも含めて比べる。決定の計画の付け直しは、取り消し用の記録を書かず、NDF が書いたと確かめられた行だけに元の親を載せる。`reparent.apply` は送る直前に `writing` を記録し、成否が未確定の付け直しを自動で書き直さない。`reparent_items` は記録から付け直しの結果の行を組み立て、`cmd_apply` と `_unattended_outcome` が結果に載せる。決定の計画に `--run-id` があれば `invalid` で止める。`revert` は変えない（不具合は [別の Issue](https://github.com/devbasex/ai-plugins/issues/5725) で扱う）
- **満たす受け入れ条件:** 5281:7、5281:11、5281:12
- **進め方:** 設計書の「テスト設計」の 11・12・決定 3（同じ項目の書き換え）・「決定と案の結び付け」・「決定に使う順位」・「決定した候補の照合」・「秘密が書かれた Issue」・「決定の計画の競合」・「競合した移動の保留」・「移動の作り直しと却下」・「利用者への質問の後」・「承認とキーの区別・承認の記録」・「回答を待つ移動」・「回答を待つ移動（拒否と一部の回答）」・「付け直しの照合」・「付け直しの終了前の確かめ」・「付け直しを元に戻す手がかり」・「親のリポジトリ」・「起票の打ち直し」・決定 4 の `milestone_from`（選び直しと解除を含む）を失敗するテストにする → 通す最小の実装 → 整理

### Task 7: Redmine の棚卸しを照合する

- **対象ファイル:** `src/ndf/domains/backlog/issues_redmine.py`、`src/ndf/domains/backlog/cli.py`、`contracts/causes/needs_key.json`（新設）、`docs/contracts/exit-codes.md`、`tests/domains/backlog/test_issues_cli.py`
- **変更内容:** `issues_redmine.issues_by_numbers`・`version_events` と `cli._keyless_outcome` を新設し、キーが無い実行は記録だけから結果を組む。今の計画の操作キー（`planned_keys`）ごとに最新の照合の結果を読み、次の順で当てはめる。(1) `changed_since_apply` があれば `incomplete`、(2) 記録の無い自動反映の項目か `awaiting_history` があれば `needs_key`、(3) 決定の無い項目が残れば `incomplete`、(4) どれでもなければ `ok`。(2) と (3) の両方に当たれば `needs_key` を返し、決定の無い項目の件数も要約に載せる。停止理由 `needs_key` を足す。`ok` の結果には、Task 6 の `reparent_items` で付け直しの行も載せる。`metrics.verified` に `current` と `at_key_run` を書き分ける
- **満たす受け入れ条件:** 5281:7、5281:9
- **進め方:** 設計書の「テスト設計」の「Redmine の棚卸し」「Redmine の確かめた範囲」の行を失敗するテストにする。未決定の後ろ倒しと、キーがあれば反映できる未記録の付与が同居する計画で、`needs_key` とキーを持つ会話への案内が先に返ることと、キーの無い打ち直しの `ok` の結果に付け直しの行が載ることを含める → 通す最小の実装 → 整理

### Task 8: 棚卸しのプランに反映のステップをつなぐ

- **対象ファイル:** `contracts/templates/backlog-refinement.json`、`contracts/worker/kinds.json`、`docs/contracts/commands.md`、`skills/backlog-refinement/SKILL.md`、`skills/development-workflow/references/approval-answer.md`、`tests/domains/backlog/test_issues_cli.py`、`tests/progress/test_backlog_handoff.py`（新設）
- **変更内容:** テンプレートのステップを `work`・`apply`・`rework`・`reapply` の 4 つにする。`apply` に `"on_cause": {"invalid": "rework"}` と `"next": "end"` を書く。`kinds.json` の `backlog-refinement` の `work` を `修正` に、`summary` を詳細設計書のとおり変える。コマンドのコントラクトに `ndf issues apply [--plan <ファイル>] --unattended` を載せ、手順書に無人の経路の反映と、conductor が計画を作り直す規則、利用者に問う項目の回答の反映（API キーの設定を承認と数えないこと、回答を受けたらすぐ `answer` 付きの行を書くこと、会話が替わったら手順 1 から始めること、回答を待つ移動だけを保留することと、Issue が書き換わって止まった項目は前の承認を使わずに決め直すことを含む）、秘密が書かれた Issue の扱い、Redmine の API キーを会話で求めないこと、残った項目を conductor がまとめて決めて反映し、工程を打ち直す手順を書く。「人の判断待ち」「返す」と書いた今の箇所も、その形に改める。`approval-answer.md` の `ndf progress wait` の結果の表に、棚卸しの止まり（`gaps` の `needs_decision`・`plan_conflict`）を受け取った conductor が、同じ会話で `backlog-refinement` の「conductor が決める手順」へ進む行を足す
- **満たす受け入れ条件:** 5281:7、5281:9、5281:11、5281:12
- **進め方:** 3 つのテストを先に書く。1 つ目は、組んだプランで `work`・`apply` が通ると終わるテスト。2 つ目は「打ち直しの開始位置」の行で、決定待ちの打ち直しが `apply` から始まり、`work` と `apply` のどちらから始めても `invalid` の後の `rework` が 1 回しか流れないテスト。3 つ目は「止まりの引き取り」の行で、`apply` の `needs_decision` が工程の失敗の結果まで残り、決定をそろえた打ち直しが `apply` で `ok` になるテスト。どれも子のプロセスを起動しない → テンプレートと定義を変える → 整理

## レビューの単位

分け方の理由: 見込みの差分が合わせて約 2,830 行で上限の 1,000 行を超えるので、タスクの依存の向きで分ける。振り返りと棚卸しは互いを呼ばないので別の単位にし、並列に流せるようにする。どちらの流れも、「コマンドを作る単位」を先に、「テンプレートへつなぐ単位」を最後に置く。どの単位をマージした後も、スプリントの工程が動くようにするためである。Task 7 と Task 8 は 1 つの単位にまとめる。Redmine のキーが無い実行の扱いがそろってから、無人の反映をテンプレートへつなぐ必要があるためである。テンプレートへつなぐ 2 つの単位は、どちらも `contracts/worker/kinds.json` と `docs/contracts/commands.md` を触る。そのため振り返りの側を先にする。「振り返りの突き合わせ」は、見込みが目安の 400 行を 20 行超えるが、1 つのままにする。6 つの判定の関数が同じ結果の行と GitHub の状態を読み合うので、分けると片方だけでは受け入れ条件を確かめられないためである。「マイルストーンの付与」「conductor の決定の照合」「Redmine の照合と棚卸しのプランへの接続」も目安を超えるが、1 つのままにする。「マイルストーンの付与」は付与と履歴の照合を分けると、確かめていない付与を済んだと記録する状態がマージされるためである。「conductor の決定の照合」は、決定を反映する経路と、打ち直しで人の変更を上書きしない照合を分けると、上書きの起きる状態がマージされるためである。「Redmine の照合と棚卸しのプランへの接続」の超えた分は、止まりを conductor へ渡す手順とそのテストで、テンプレートへの接続と同時に入らないと、止まった棚卸しを拾う担当がいなくなるためである。行数は追加と削除の和で、数えないパスは無い。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 振り返りの確かめのコマンド | Task 1 | 5281:5 | 320 | 1 | 無し | 3 |  |
| 振り返りの突き合わせ | Task 2 | 5281:1・5281:2・5281:3・5281:4・5281:6 | 420 | 2 | 振り返りの確かめのコマンド（突き合わせの関数を、確かめのコマンドの retro_check と型 Settings・Retro に足す） | 7 |  |
| 振り返りのプランへの接続 | Task 3 | 5281:1・5281:10 | 180 | 3 | 振り返りの突き合わせ（テンプレートが呼ぶ retro-check が、GitHub の状態を突き合わせてから工程を終了にする必要がある） | 10 |  |
| 無人の反映の対象 | Task 4 | 5281:7・5281:8・5281:9 | 380 | 1 | 無し | 4 |  |
| マイルストーンの付与 | Task 5 | 5281:7・5281:8 | 440 | 2 | 無人の反映の対象（付与の記録のキーを、無人の反映の対象の changes から作る journal_key で作る） | 8 |  |
| conductor の決定の照合 | Task 6 | 5281:7・5281:11・5281:12 | 610 | 3 | マイルストーンの付与（付与の競合の記録 milestone_conflict を、conductor が決める項目に含める） | 11 |  |
| Redmine の照合と棚卸しのプランへの接続 | Task 7・8 | 5281:7・5281:9・5281:11・5281:12 | 480 | 4 | conductor の決定の照合（Redmine のキーが無い実行も、決定の無い項目を同じ関数 held_items・undecided で照らす）、振り返りのプランへの接続（同じ contracts/worker/kinds.json と docs/contracts/commands.md を書き足す） | 13 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 振り返りの確かめのコマンド、無人の反映の対象 | 振り返りの確かめのコマンド: 一覧の退行テストと本文の読み元（#5267）、承認の記録の読み手（#5267）、追加の設計の質問と回答（#5267）、追加の取り込み（#5267）、取り込みの後処理と知らせ（#5267）、一覧の作り直しと完了の照合（#5267）、無人の反映の対象、マイルストーンの付与、conductor の決定の照合<br>無人の反映の対象: 一覧の退行テストと本文の読み元（#5267）、承認の記録の読み手（#5267）、追加の設計の質問と回答（#5267）、追加の取り込み（#5267）、取り込みの後処理と知らせ（#5267）、一覧の作り直しと完了の照合（#5267）、振り返りの確かめのコマンド、振り返りの突き合わせ、振り返りのプランへの接続 | 無し |
| 2 | 振り返りの突き合わせ、マイルストーンの付与 | 振り返りの突き合わせ: 一覧の退行テストと本文の読み元（#5267）、承認の記録の読み手（#5267）、追加の設計の質問と回答（#5267）、追加の取り込み（#5267）、取り込みの後処理と知らせ（#5267）、一覧の作り直しと完了の照合（#5267）、無人の反映の対象、マイルストーンの付与、conductor の決定の照合<br>マイルストーンの付与: 一覧の退行テストと本文の読み元（#5267）、承認の記録の読み手（#5267）、追加の設計の質問と回答（#5267）、追加の取り込み（#5267）、取り込みの後処理と知らせ（#5267）、一覧の作り直しと完了の照合（#5267）、振り返りの確かめのコマンド、振り返りの突き合わせ、振り返りのプランへの接続 | 振り返りの確かめのコマンド → 振り返りの突き合わせ: 突き合わせの関数を、確かめのコマンドの retro_check と型 Settings・Retro に足す<br>無人の反映の対象 → マイルストーンの付与: 付与の記録のキーを、無人の反映の対象の changes から作る journal_key で作る |
| 3 | 振り返りのプランへの接続、conductor の決定の照合 | 振り返りのプランへの接続: 一覧の退行テストと本文の読み元（#5267）、承認の記録の読み手（#5267）、追加の設計の質問と回答（#5267）、追加の取り込み（#5267）、取り込みの後処理と知らせ（#5267）、一覧の作り直しと完了の照合（#5267）、無人の反映の対象、マイルストーンの付与、conductor の決定の照合<br>conductor の決定の照合: 一覧の退行テストと本文の読み元（#5267）、承認の記録の読み手（#5267）、追加の設計の質問と回答（#5267）、追加の取り込み（#5267）、取り込みの後処理と知らせ（#5267）、一覧の作り直しと完了の照合（#5267）、振り返りの確かめのコマンド、振り返りの突き合わせ、振り返りのプランへの接続 | 振り返りの突き合わせ → 振り返りのプランへの接続: テンプレートが呼ぶ retro-check が、GitHub の状態を突き合わせてから工程を終了にする必要がある<br>マイルストーンの付与 → conductor の決定の照合: 付与の競合の記録 milestone_conflict を、conductor が決める項目に含める |
| 4 | Redmine の照合と棚卸しのプランへの接続 | Redmine の照合と棚卸しのプランへの接続: 一覧の退行テストと本文の読み元（#5267）、承認の記録の読み手（#5267）、追加の設計の質問と回答（#5267）、追加の取り込み（#5267）、取り込みの後処理と知らせ（#5267）、一覧の作り直しと完了の照合（#5267） | conductor の決定の照合 → Redmine の照合と棚卸しのプランへの接続: Redmine のキーが無い実行も、決定の無い項目を同じ関数 held_items・undecided で照らす<br>振り返りのプランへの接続 → Redmine の照合と棚卸しのプランへの接続: 同じ contracts/worker/kinds.json と docs/contracts/commands.md を書き足す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 測った値: 触る既存のファイルで最も大きいのは `src/ndf/progress/run.py` の 983 行と `src/ndf/domains/records/cli.py` の 866 行で、どちらも登録や環境変数を足すだけである。判定の本体は新設の `retro_check.py` に置く。同じファイルを触るタスクの割合は、最も多い `actions_decide.py`・`actions.py` で 8 タスク中 3 つ。棚卸しのテストは `test_apply_actions.py` に 15 件、`test_issues_cli.py` に 33 件ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | (1) `retro_check.read_states` と `issues_gh.issues_by_numbers` の、番号を指定して Issue を `gh api graphql` でまとめて読む問い合わせの組み立て。(2) `src/ndf/progress/run.py`・`docs/contracts/commands.md`・`skills/progress-tracking/SKILL.md` は #5267 の単位も触る | (1) は詳細設計で `records` から `backlog` の非公開の関数を呼ぶ依存を増やさないために分けた。同じ形の処理が 2 つになるので、共有の置き場を `cross-refactoring` の候補にする。(2) は 2 つの課題の単位が別々に書き足すので、まとめて読み直す |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `src/ndf/progress/run.py` は 983 行で、#5267 の単位も呼び出しを足す。両方を合わせると 1,000 行を超えるおそれがある | この課題の変更は `_run_step` の環境変数の数行にとどめる。超えるときは、環境変数を組む部分を同じ単位の中で関数に分けて別のモジュールへ移す |
| テンプレートの変更は、スプリントを作った時点のコピーで進む進行中のスプリントには効かない | 設計書の決定 5 のとおり、ステップはプランのテンプレートに置き、工程の定義は変えない。テンプレートの単位は最後にマージする |

## 完了の定義

- [ ] 受け入れ条件（5281:1〜12）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 単位ごとの PR で、範囲のテストと `bash scripts/check-lint.sh`・`python3 scripts/check-skill-frontmatter.py` が通っている
- [ ] スプリントの終わりに、全体のテストと `ndf check` が通っている
