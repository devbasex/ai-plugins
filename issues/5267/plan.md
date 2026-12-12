# 工程「実装」: スプリントの途中で承認した設計のユニットも実装するの実装計画（#5267）

受け入れ条件のハッシュ値: #5267=0e6259f26fe9

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)（Issue https://github.com/devbasex/ai-plugins/issues/5267 ）。受け入れ条件は `5267:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [design.md](./design.md)。詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`（機能追加で、`ndf progress add-design` を足して公開インタフェースが変わり、触るファイルが 20 あるため。同じスプリントの #5281 と合わせて課題が 2 つあり、実装計画は省けない）

## 修正対象

詳細設計書の「モジュールマップ」の表と、構成要素ごとの関数の仕様からコピーする。関数ごとの入力・返り・異常系は詳細設計書にあるので、ここにはコピーしない。パスは `plugins/ndf/` からの相対である。

| ファイル | 変える中身 |
| --- | --- |
| `src/ndf/progress/add_design.py`（新設） | `cmd_add_design`・`changed_files`・`added_dirs`・`refusal`・`added_target` と型 `AddedDirs`・`Change`・`PullFacts`、定数 `DESIGN_FILES` |
| `src/ndf/progress/add_import.py`（新設） | `import_pending`・`resume_prepared`・`blocker`・`merge_commit`・`push_merge`・`after_import`・`sync_worktree`・`report_pull`・`notify_sprint_pull` |
| `src/ndf/progress/command.py` | `add-design` を登録する |
| `src/ndf/progress/run.py` | `advance` が取り込みを呼び、`_start_once` が工程「デプロイ」の開始を `approval_lock` の中で書き、`_finish_stage` が工程「実装」の完了で照合する |
| `src/ndf/progress/design_record.py` | `added_records`・`pending_additions`・`prepared_imports`・`approval_generation`・`approved_records`・`deadline_reason` と型・定数を新設し、`mismatches` に引数 `added` を足す |
| `src/ndf/progress/plan_runs.py` | `SprintPlan` に `added`・`generation` を足す |
| `src/ndf/progress/units_guard.py` | `sprint_plan` が `added`・`generation` を埋め、`completion_gaps` を新設する |
| `src/ndf/progress/units_invoke.py` | `run_stage`・`_units_from_files`・`_held_lineup`・`_announced` を変え、`approved_texts`・`_task_texts` を `units_read.py` へ移す |
| `src/ndf/progress/units_read.py` | `unit_json`・`unit_from` が `source` を扱い、`reusable_without_generation`・`unlisted_units`・`approved_texts`・`task_texts_or_stop` を置く |
| `src/ndf/progress/gate/entry.py` | `present_question` を切り出し、`present` がそれを呼ぶ |
| `src/ndf/progress/gate/answering.py` | `_matching_question`・`_check_answer` が追加の設計の質問を扱う |
| `src/ndf/core/plan/review_units_decide.py` | `Unit` に `source` を足す |
| `src/ndf/domains/records/cleanup_stage.py` | `closing_issues`・`record_cleanup_stage` が、渡された取り込みの記録の Issue を足す |
| `src/ndf/domains/records/cli.py` | `cleanup-stage` が `--machine` を受け、取り込みの記録の Issue を渡す |
| `skills/merged/SKILL.md` | `ndf records cleanup-stage` に `--machine` を渡す |
| `docs/contracts/commands.md` | `ndf progress add-design` の引数と結果を載せる |
| `skills/development-workflow/references/approval-answer.md`・`skills/progress-tracking/SKILL.md` | 途中で足す設計 PR は `add-design` で問い、承認後は `next` を打つと定める |
| `tests/progress/test_add_design.py`（新設） | 質問の作成・回答・取り込み・失効・再開を縛る |
| `tests/progress/test_units_run.py`・`tests/progress/test_units_invoke.py` | 一覧の作り直しと完了の照合を縛る |

## タスク分解

分け方と順番の理由: 機能追加なので、最初のタスクで、途中で Issue を足さないスプリントの一覧と流す順を退行テストで縛る。あわせて、関数の移設（`approved_texts`・`_task_texts` を `units_read.py` へ）を、振る舞いを変えない変更としてここで行う。この移設は、`units_invoke.py`（996 行）の行数を増やさないために詳細設計が決めたものである。後のタスクが同じファイルへ書き足す前に移しておくと、移設の差分と機能の差分が混ざらない。その後は、承認の記録を読む関数（Task 2）を基盤にして、2 つの流れに分かれる。1 つは問う・答える・取り込む・後処理（Task 3〜6）で、記録を書く側である。もう 1 つは一覧の作り直しと完了の照合（Task 7）で、記録を読む側である。読む側は書く側のコードを呼ばず、取り込みの事象をテストの中で直接書いて確かめられるので、並列に進められる。手順書とコマンドのコントラクト（Task 8）は、振る舞いがそろった最後に書く。

### Task 1: 追加の無いスプリントの一覧と流す順を退行テストで縛り、本文の読み元を移す

- **対象ファイル:** `tests/progress/test_units_run.py`、`tests/progress/test_units_invoke.py`、`src/ndf/core/plan/review_units_decide.py`、`src/ndf/progress/units_read.py`、`src/ndf/progress/units_invoke.py`
- **変更内容:** 追加の記録が無いスプリントで、一覧・流す順・マージ済みのユニットを飛ばす振る舞いが変わらないことを縛るテストを足す。`Unit` に `source` を足し、`unit_json`・`unit_from` が書いて読む（無ければ空）。`approved_texts` と `_task_texts` を `units_read.py` へ移す。`_task_texts` は `task_texts_or_stop` として、`known`（`Lineup.bodies`）に無いユニットだけを、`Unit.source` ごとにまとめて読む（`source` が空なら `fallback` に渡した `Lineup.source`）
- **満たす受け入れ条件:** 5267:3、5267:6
- **進め方:** 退行テストを先に書き、今のコードで通ることを確かめる → 移設とフィールドの追加 → 退行テストと今のテストが通ることを確かめる。続けて `task_texts_or_stop` の境界値（未読の読み元が 2 つで git の起動が 4 回、片方が `known` にあれば 2 回）のテストを足す → 整理

### Task 2: 承認の記録から、有効な追加・取り込み待ち・承認の世代を読む

- **対象ファイル:** `src/ndf/progress/design_record.py`、`tests/progress/test_add_design.py`（新設）
- **変更内容:** `added_records`・`pending_additions`・`prepared_imports`・`approval_generation`・`approved_records`・`deadline_reason` を新設する。型 `Added`・`Prepared`、定数 `ADDED_KIND`・`ADDED_PAYLOAD`・`ADDED_EVENTS`・`GENERATION_LEN`・関数 `added_gate_id` も新設する。`mismatches` に `added` を足し、Issue の並びを元の記録と有効な追加の和で比べる
- **満たす受け入れ条件:** 無し（不変条件 I1・I3・I5 の基盤。条件は Task 6・Task 7 で満たす）
- **進め方:** 詳細設計書の「承認の記録の読み手」の単体テストの観点を失敗するテストにする → 通す最小の実装 → 整理

### Task 3: 追加の設計を問うサブコマンド `ndf progress add-design` を置く

- **対象ファイル:** `src/ndf/progress/add_design.py`（新設）、`src/ndf/progress/command.py`、`src/ndf/progress/gate/entry.py`、`tests/progress/test_add_design.py`
- **変更内容:** `cmd_add_design`・`changed_files`・`added_dirs`・`refusal`・`added_target` と型 `AddedDirs`・`Change`・`PullFacts` を置き、質問に元の承認の番号（`base_seq`）を保存し、`command.py` に登録する。`gate/entry.py` の `present` から質問・承認資料・`routes` を作る部品を `present_question` に切り出す
- **満たす受け入れ条件:** 無し（決定 1・決定 3・不変条件 I2。条件は取り込みの後に満たす）
- **進め方:** 詳細設計書の `added_dirs`・`refusal`・`cmd_add_design` の単体テストの観点を失敗するテストにする → 通す最小の実装 → `present` の今のテストが通ることを確かめる → 整理

### Task 4: 追加の設計の質問への回答を照合して記録する

- **対象ファイル:** `src/ndf/progress/gate/answering.py`、`tests/progress/test_add_design.py`
- **変更内容:** `_matching_question` が `added_gate_id` の形の質問を読む。`_check_answer` は追加の質問を `_check_added` へ進め、元の設計承認ゲートの判定を通さない。`_check_added` は、承認でも却下でも、回答した者が `human` であること・MVV 判定の省略と `organizer` の中継でないこと・許す引数・提示した対象と資料（提示の記録と、回答の HEAD・資料の SHA-256・提示の識別子がそろい、`Target.differs` と `_check_presented` の両方が通ること）を確かめる。承認ではさらに、`add_design.refusal` を同じ PR の今の状態に当て直し（受け付けの期限を含む）、元の承認の番号が質問の `base_seq` と同じことを確かめる。却下には、回答と提示した質問の結び付き（提示の識別子と資料の SHA-256）だけを照らし、今の PR との照合・期限・元の承認の番号・`refusal` を当てない。`_drafts` は追加の質問では、`payload.kind` を `ADDED_KIND` にした回答の事象 1 つだけを返す（承認でも却下でも開き直さない）。`_needs_stopped_work` は追加の質問では偽を返し、作業中の却下も回答だけを記録する
- **満たす受け入れ条件:** 無し（決定 1・決定 5・不変条件 I2）
- **進め方:** 詳細設計書の `_check_answer` の単体テストの観点を失敗するテストにする → 通す最小の実装 → 整理

### Task 5: `ndf progress next` が承認した追加を取り込む

- **対象ファイル:** `src/ndf/progress/add_import.py`（新設）、`src/ndf/progress/run.py`、`tests/progress/test_add_design.py`
- **変更内容:** `import_pending`・`resume_prepared`・`blocker`・`merge_changes`・`merge_commit`・`push_merge` を置く。`blocker` と `resume_prepared` は元の承認を `base_seq` で比べる。`run.advance` が `run_lock` の後、`_drive` の前に `import_pending` を呼び、`run._start_once` が工程「デプロイ」の開始を `approval_lock` の中で書く
- **満たす受け入れ条件:** 無し（決定 1・決定 5・不変条件 I1・I2。条件 5267:1 は Task 7 で満たす）
- **進め方:** 設計書の「テスト設計」の決定 1・再開・デプロイとの境・マージの照合・元の承認の固定・同じ Issue・失効の行を失敗するテストにする → 通す最小の実装 → 整理。テストでは `Git` の接続口を偽物に差し替え、渡すコマンドの引数・返す出力・失敗（衝突・fast-forward でない push の拒否）を検査する。GitHub は偽の `GitHub` にする。`git merge-tree --write-tree`・`git commit-tree`・強制なしの push の実際の振る舞いはテストに入れず、実装の時に手元の一時リポジトリで 1 回確かめ、確かめたコマンドと結果を PR の本文に残す

### Task 6: 取り込みの後処理と、足した Issue のスプリントの PR への知らせ

- **対象ファイル:** `src/ndf/progress/add_import.py`、`src/ndf/progress/run.py`、`src/ndf/domains/records/cleanup_stage.py`、`src/ndf/domains/records/cli.py`、`skills/merged/SKILL.md`、`tests/progress/test_add_design.py`
- **変更内容:** `after_import`・`sync_worktree`・`report_pull`・`notify_sprint_pull` を置き、`import_pending` から呼ぶ。`notice_body` は `issue_values.requirements_refs` で管理先に合った `Refs` の行を作る。`cleanup_stage.closing_issues` は取り込みの記録の Issue を足し、`ndf records cleanup-stage` は `--machine` でそれを読む。`merged` の手順書は `--machine` を渡す。`notify_sprint_pull` は、読み取りと書き込みを `hub.within` の残り時間で区切り、投稿を `hub.sending_once` で送る。失敗は `GitHubError.recoverable` で分け、続けて 3 回の失敗か打ち直しても書けない失敗で打ち切り（`notice_failed`）、結果に「知らせ未送信」として示す。知らせが済んだかは `notice_done` 1 つで決める。`report_pull` は PR を読めた時点で `reported` を記録する。`run._complete` は知らせを試し直さず、済んでいない取り込みに `notice_failed`・`finished`（済んでいない後処理を `left` に載せる）・完了の順で 1 回の書き込みにする。`after_import` は 3 つの後処理がすべて済んだときだけ後処理の完了を書く
- **満たす受け入れ条件:** 5267:4
- **進め方:** 設計書の「テスト設計」の 4・取り込んだ後も開いている PR・作業場所のブランチ・再開の後処理の行を失敗するテストにする → 通す最小の実装 → 整理

### Task 7: 承認の世代が変われば一覧を作り直し、完了の前に照合する

- **対象ファイル:** `src/ndf/progress/plan_runs.py`、`src/ndf/progress/units_guard.py`、`src/ndf/progress/units_invoke.py`、`src/ndf/progress/units_read.py`、`src/ndf/progress/run.py`、`tests/progress/test_units_run.py`、`tests/progress/test_units_invoke.py`
- **変更内容:** `SprintPlan` に `added`・`generation` を足し、`sprint_plan` が埋める。`units_invoke` では、`_units_from_files` が有効な追加の記録ごとにも並びを組む。`run_stage` が世代で作り直すかを決め、`_announced`・`_held_lineup` が `generation` を書いて読む。`units_read` に `reusable_without_generation`・`unlisted_units` を足す。`units_guard.completion_gaps` を新設し、`run._finish_stage` が工程「実装」で呼ぶ
- **満たす受け入れ条件:** 5267:1、5267:2、5267:5
- **進め方:** 設計書の「テスト設計」の 1・2・5・I4・I5・6（世代の無い一覧）・決定 2 の行を失敗するテストにする → 通す最小の実装 → Task 1 の退行テストが通ることを確かめる → 整理。取り込みの事象はテストの中で直接書く

### Task 8: 手順書とコマンドのコントラクトに、途中で足す設計 PR の扱いを書く

- **対象ファイル:** `skills/development-workflow/references/approval-answer.md`、`skills/progress-tracking/SKILL.md`、`docs/contracts/commands.md`
- **変更内容:** 詳細設計書の「手順書」の表のとおり書く。`gh` で直接マージしないことと、取り込み・失効・`unrecorded_merge` の読み方を載せる
- **満たす受け入れ条件:** 無し（決定 1）
- **進め方:** 文書の変更なのでテスト駆動にしない（`.md` の文言を照合するテストは書かない決まり）。`ndf check` の参照の検査と、書いたコマンドを手元で打って結果を確かめる

## レビューの単位

分け方の理由: 見込みの差分が合わせて約 2,330 行で上限の 1,000 行を超えるので、タスクの依存の向きで分ける。既定の向き（共有の部品 → 使う側 → 手順書）に合わせ、承認の記録を読む関数（Task 2）を最初の共有の部品にする。問う（Task 3）と答える（Task 4）は、同じ質問の ID と承認資料を書く側と読む側で、片方だけでは振る舞いを確かめられないので 1 つの単位にまとめる。一覧の作り直し（Task 7）は取り込みのコードを呼ばないので、問う・答える・取り込むの単位と並列に流す。手順書（Task 8）は、#5281 の単位の後に置く。#5281 の単位と同じ `docs/contracts/commands.md`・`skills/progress-tracking/SKILL.md` を書き足すためである。「追加の設計の質問と回答」「追加の取り込み」「一覧の作り直しと完了の照合」の 3 つは見込みが目安の 400 行を超える（480・460・440 行）が、上限の 1,000 行には収まる。どれもこれ以上分けると、片方の単位だけでは不変条件（I2・I5）を確かめられないので、目安の超過を受け入れる。行数は追加と削除の和で、数えないパスは無い。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 一覧の退行テストと本文の読み元 | Task 1 | 5267:3・5267:6 | 260 | 1 | 無し | 1 |  |
| 承認の記録の読み手 | Task 2 | 無し | 340 | 1 | 無し | 2 |  |
| 追加の設計の質問と回答 | Task 3・4 | 無し | 480 | 2 | 承認の記録の読み手（質問の ID added_gate_id と回答の種類 ADDED_KIND、受け付けの期限 deadline_reason を design_record から使う） | 5 |  |
| 追加の取り込み | Task 5 | 無し | 460 | 3 | 追加の設計の質問と回答（取り込み待ちは ADDED_KIND の回答の記録から読み、型 PullFacts を add_design から使う） | 9 |  |
| 取り込みの後処理と知らせ | Task 6 | 5267:4 | 350 | 4 | 追加の取り込み（後処理は取り込みの記録の後に import_pending から呼ばれ、同じ add_import.py に書き足す） | 12 |  |
| 一覧の作り直しと完了の照合 | Task 7 | 5267:1・5267:2・5267:5 | 440 | 2 | 一覧の退行テストと本文の読み元（移した task_texts_or_stop と Unit.source を使い、同じ units_invoke.py・units_read.py・テストに書き足す）、承認の記録の読み手（有効な追加と承認の世代を added_records・approval_generation から読む） | 6 |  |
| 途中で足す設計 PR の手順書 | Task 8 | 無し | 90 | 5 | 取り込みの後処理と知らせ（手順書に、取り込み・失効・unrecorded_merge と人へ戻す理由の読み方を書く）、一覧の作り直しと完了の照合（手順書に、完了の照合で止まったときの読み方を書く）、振り返りのプランへの接続（#5281。同じ docs/contracts/commands.md と skills/progress-tracking/SKILL.md を書き足す）、Redmine の照合と棚卸しのプランへの接続（#5281。同じ docs/contracts/commands.md を書き足す） | 14 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 一覧の退行テストと本文の読み元、承認の記録の読み手 | 一覧の退行テストと本文の読み元: 承認の記録の読み手、追加の設計の質問と回答、追加の取り込み、取り込みの後処理と知らせ、振り返りの確かめのコマンド（#5281）、振り返りの突き合わせ（#5281）、振り返りのプランへの接続（#5281）、無人の反映の対象（#5281）、マイルストーンの付与（#5281）、conductor の決定の照合（#5281）、Redmine の照合と棚卸しのプランへの接続（#5281）<br>承認の記録の読み手: 一覧の退行テストと本文の読み元、振り返りの確かめのコマンド（#5281）、振り返りの突き合わせ（#5281）、振り返りのプランへの接続（#5281）、無人の反映の対象（#5281）、マイルストーンの付与（#5281）、conductor の決定の照合（#5281）、Redmine の照合と棚卸しのプランへの接続（#5281） | 無し |
| 2 | 追加の設計の質問と回答、一覧の作り直しと完了の照合 | 追加の設計の質問と回答: 一覧の退行テストと本文の読み元、一覧の作り直しと完了の照合、振り返りの確かめのコマンド（#5281）、振り返りの突き合わせ（#5281）、振り返りのプランへの接続（#5281）、無人の反映の対象（#5281）、マイルストーンの付与（#5281）、conductor の決定の照合（#5281）、Redmine の照合と棚卸しのプランへの接続（#5281）<br>一覧の作り直しと完了の照合: 追加の設計の質問と回答、追加の取り込み、取り込みの後処理と知らせ、振り返りの確かめのコマンド（#5281）、振り返りの突き合わせ（#5281）、振り返りのプランへの接続（#5281）、無人の反映の対象（#5281）、マイルストーンの付与（#5281）、conductor の決定の照合（#5281）、Redmine の照合と棚卸しのプランへの接続（#5281） | 承認の記録の読み手 → 追加の設計の質問と回答: 質問の ID added_gate_id と回答の種類 ADDED_KIND、受け付けの期限 deadline_reason を design_record から使う<br>一覧の退行テストと本文の読み元 → 一覧の作り直しと完了の照合: 移した task_texts_or_stop と Unit.source を使い、同じ units_invoke.py・units_read.py・テストに書き足す<br>承認の記録の読み手 → 一覧の作り直しと完了の照合: 有効な追加と承認の世代を added_records・approval_generation から読む |
| 3 | 追加の取り込み | 追加の取り込み: 一覧の退行テストと本文の読み元、一覧の作り直しと完了の照合、振り返りの確かめのコマンド（#5281）、振り返りの突き合わせ（#5281）、振り返りのプランへの接続（#5281）、無人の反映の対象（#5281）、マイルストーンの付与（#5281）、conductor の決定の照合（#5281）、Redmine の照合と棚卸しのプランへの接続（#5281） | 追加の設計の質問と回答 → 追加の取り込み: 取り込み待ちは ADDED_KIND の回答の記録から読み、型 PullFacts を add_design から使う |
| 4 | 取り込みの後処理と知らせ | 取り込みの後処理と知らせ: 一覧の退行テストと本文の読み元、一覧の作り直しと完了の照合、振り返りの確かめのコマンド（#5281）、振り返りの突き合わせ（#5281）、振り返りのプランへの接続（#5281）、無人の反映の対象（#5281）、マイルストーンの付与（#5281）、conductor の決定の照合（#5281）、Redmine の照合と棚卸しのプランへの接続（#5281） | 追加の取り込み → 取り込みの後処理と知らせ: 後処理は取り込みの記録の後に import_pending から呼ばれ、同じ add_import.py に書き足す |
| 5 | 途中で足す設計 PR の手順書 | 途中で足す設計 PR の手順書: 無し | 取り込みの後処理と知らせ → 途中で足す設計 PR の手順書: 手順書に、取り込み・失効・unrecorded_merge と人へ戻す理由の読み方を書く<br>一覧の作り直しと完了の照合 → 途中で足す設計 PR の手順書: 手順書に、完了の照合で止まったときの読み方を書く<br>振り返りのプランへの接続（#5281） → 途中で足す設計 PR の手順書: 同じ docs/contracts/commands.md と skills/progress-tracking/SKILL.md を書き足す<br>Redmine の照合と棚卸しのプランへの接続（#5281） → 途中で足す設計 PR の手順書: 同じ docs/contracts/commands.md を書き足す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 測った値: 触る既存のファイルで大きいのは `src/ndf/progress/units_invoke.py` の 996 行、`run.py` の 983 行、`gate/entry.py` の 926 行。詳細設計が新しい処理を新設の `add_design.py`・`add_import.py` に置き、`units_invoke.py` は関数の移設で行数を空けると決めているので、別の PR で先に整える必要は無い。移設は Task 1 で振る舞いを変えずに行う。同じファイルを触るタスクの割合は、最も多い `tests/progress/test_add_design.py` で 8 タスク中 5 つ、本体のファイルでは `run.py`・`add_import.py`・`units_read.py`・`units_invoke.py` の 8 タスク中 2 つ。`test_units_run.py` に 33 件、`test_units_invoke.py` に 41 件のテストがある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | (1) `src/ndf/progress/run.py`・`docs/contracts/commands.md`・`skills/progress-tracking/SKILL.md` は #5281 の単位も触る。(2) `add_import.notify_sprint_pull` と #5281 の `retro_check` の、印付きのコメントを探してから書く処理 | (1) は 2 つの課題の単位が別々に書き足すので、まとめて読み直す。(2) はどちらも「同じ印のコメントがあれば書かずにその URL か ID を使う」形で、`acceptance_record.trusted_comments` を共有できるかを `cross-refactoring` の候補にする |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `src/ndf/progress/run.py`（983 行）と `units_invoke.py`（996 行）が、書き足すと 1,000 行の上限を超える | `run.py` には呼び出しと排他だけを書き、処理は `add_import.py`・`units_guard.py` に置く。`units_invoke.py` は Task 1 で関数を移して行数を空けてから、Task 7 で書き足す。それでも超えるときは、同じ単位の中で判定を `units_read.py` へ移す |
| 取り込みのテストが git と GitHub の操作に依存して遅くなる | `Git` の接続口と `GitHub` を偽物に差し替え、待ちと子のプロセスを使わない（`tdd-cycle` の決まり）。実際の git の振る舞いは、実装の時に手元で 1 回確かめて PR の本文に残す |

## 完了の定義

- [ ] 受け入れ条件（5267:1〜6）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 単位ごとの PR で、範囲のテストと `bash scripts/check-lint.sh` が通っている
- [ ] スプリントの終わりに、全体のテストと `ndf check` が通っている
