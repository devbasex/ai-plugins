# レーンの行: その行のスプリントを指す ID だけで始め、どのスプリントも指さない ID で残った行を CLI で直せるようにする実装計画（#4685）

受け入れ条件のハッシュ値: #4685=dce8572827b7

## 関連リンク

- 要求仕様: [issue-4685-requirements.md](./issue-4685-requirements.md)（受け入れ条件 1〜10）
- 設計書: [issue-4685-design.md](./issue-4685-design.md)。詳細設計書: [issue-4685-design-detail.md](./issue-4685-design-detail.md)
- 単位: [issue-4685-plan.units.json](./issue-4685-plan.units.json)
- モード: `standard`（公開インタフェース（`ndf lanes row` のサブコマンドの返り）が変わり、新設する関数が 2 つ以上あるため、設計書・詳細設計書・実装計画のどれも省けない）

## 修正対象

詳細設計書の「モジュールマップ」から引き写す。関数ごとの仕様は詳細設計書の各セクションにある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/progress/store.py` | `MachineRow`・`machines_by_id`・`machines_by_name` を足す。`store.transaction` の終わりで計画の排他の記録（`conn.info`）を消す |
| `plugins/ndf/src/ndf/progress/lane/types.py` | `sprint_name`・`digest_of` を `launch.py` から移す。`OwnSprint` と `LaneRow.recovered` を足す |
| `plugins/ndf/src/ndf/progress/lane/fold.py` | `_row_from` で復旧の印を行に覚える |
| `plugins/ndf/src/ndf/progress/lane/__init__.py` | 行のスプリントの判定（`own_sprints`・`names_own_sprint`）、`lock_plan` の 1 回化、`lock_sprint_plan`・`guard_new_sprint`、`start_row`・`sprint_row`・`end_found`・`end_row`・`record_answer_at`・`record_answer`・`record_resumed`・`_mark`・`_locked_row`、`RowChange`・`cancel_row`・`reattach_row` と補助の関数 |
| `plugins/ndf/src/ndf/progress/lane/launch.py` | `sprint_name`・`_digest` を `types` から読む。`RecoveryTarget`・`recovery_commands`・`loop_state`・`RECOVERY_REASON` を足す |
| `plugins/ndf/src/ndf/progress/command.py` | `LaneHooks` を足し、`_cmd_new`・`_cmd_cancel`・`_append` でレーンの口を打つ |
| `plugins/ndf/src/ndf/progress/run.py` | `Env.ending` を足し、`append`・`_complete` が終端の前に口を打つ |
| `plugins/ndf/src/ndf/progress/gate/answering.py` | `lane_hooks` を足し、`lane_env` に `ending` を足す |
| `plugins/ndf/src/ndf/progress/gate/entry.py` | `progress_main` が `new`・`cancel` にレーンの口を渡す |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | `answered_row`・`answer_request` |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | `_row_end`・`_row_resumed`・`_no_row`、`_row_change`・`_row_cancel`・`_row_reattach`・`_arg_by`、`_record_request_answer`、`_cmd_status`・`_recovery_view` |
| `plugins/ndf/src/ndf/progress/plan/status_view.py` | `RecoveryRead`・`recovery_reads`・`recovery_items` |
| `plugins/ndf/src/ndf/progress/plan/touches.py` | `_recovered_finals`・`_observed_rows`・`_sprint` |
| `plugins/ndf/contracts/workflow/progress.json` | 事象 `row_reattached` |
| `plugins/ndf/docs/contracts/commands.md`・`plugins/ndf/contracts/schemas/io/lanes.args.schema.json` | 生成物（`ndf check --write-spec`） |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 誤った ID で残った行の直し方の手順 |
| `plugins/ndf/tests/progress/test_lane.py`・`test_lane_launch.py`・`test_plan.py`・`test_plan_answer.py`・`test_plan_touches_retry.py`・`test_plan_run_recovery.py` | 設計書の「テスト設計」の各行 |

## タスク分解

分け方と順番の理由:

- 変更の種類が不具合なので、最初のタスクで再現のテスト（今は落ちる `row start` の受け入れ）を置き、根本原因の入口（`row start`）を直す
- 以後は詳細設計書の依存の向き（`store` ← `lane.types` ← `lane` ← `plan` ← `plan.cli`）に沿って、共有の部品を作るタスクを先に、使う側を後に置く
- 行のスプリントの判定と計画の排他は、検索・回答・終端・復旧のすべてが使うので Task 1 で作る
- 復旧の 2 つのコマンド（Task 6・Task 7）は、行の検索が誤った ID の行を返さなくなった後（Task 2）に置く。先に置くと、通常の終わりと復旧が同じ行を取り合う
- `--recovery` の確かめ（Task 9）は、残りのコマンドとして `row cancel`・`row reattach` を組み立てるので、2 つのコマンドの後に置く
- 生成物（Task 10）は CLI の引数がそろった後でないと作り直せないので最後に置く

### Task 1: 再現のテストを置き、`row start` がその行のスプリントを指し終わっていない ID だけを受ける

- **対象ファイル:** `plugins/ndf/src/ndf/progress/store.py`、`plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/lane/launch.py`、`plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_lane_launch.py`
- **変更内容:** 詳細設計書の「行のスプリントの判定」「計画の排他（`lock_plan`）」「`start_row`」。`machines_by_id`・`machines_by_name`・`OwnSprint`・`own_sprints`・`_own_refusal` を足し、`sprint_name`・`digest_of` を `types` へ移す。`lock_plan` を同じトランザクションで 1 回だけ SQL を送る形にし、`store.transaction` の終わりで記録を消す
- **満たす受け入れ条件:** 1、2、5
- **進め方:** 設計書の「テスト設計」の 1・I1（終わったスプリント）・2 のテストを先に置き、今のコードで落ちることを見る → `start_row` に確かめを足して通す → 整理。`lock_plan` は PostgreSQL の方言を模した接続で SQL の回数を数えるテストから始める

### Task 2: 行の検索を行のスプリントとの対応で絞り、`row end`・`row resumed` が行を探せなければ断る

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** 詳細設計書の「行の検索と行を終える処理」と、CLI の `_row_end`・`_row_resumed`・`_no_row`。`names_own_sprint`・`end_found` を足し、`sprint_row` に `lock` を足す。`end_row`・`record_resumed` の返り値の約束は変えない
- **満たす受け入れ条件:** 3、4、5、6
- **進め方:** 3・4 のテスト（誤った ID で `stopped`、事象が増えない）と I2 の並び（前の行が次の行の ID を記録した並び）を先に置いて落とす → 実装 → 既存の 5・6 のテストが通ることを見る

### Task 3: 回答の宛先を行のスプリントとの対応で選び、宛先が決まらなければ計画へ書かずに断る

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/tests/progress/test_plan_answer.py`
- **変更内容:** 詳細設計書の「回答の宛先」。`answered_row` の 2 つの分岐を I2 の条件で選び、`answer_request` に `expected` を足し、`record_answer_at` へ選んだ行を渡す。`_record_request_answer` は排他の外で決めた宛先を渡す
- **満たす受け入れ条件:** 無し（設計書の不変条件 I2 の回答の行。受け入れ条件の番号は持たない）
- **進め方:** 設計書の「テスト設計」の I2（回答）の行を先に置いて落とす → 実装 → 整理

### Task 4: スプリントの作成・完了・中止を計画の排他に入れ、中止でも同じトランザクションで行を終える

- **対象ファイル:** `plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/gate/answering.py`、`plugins/ndf/src/ndf/progress/gate/entry.py`、`plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/tests/progress/test_lane.py`
- **変更内容:** 詳細設計書の「`ndf progress new` とスプリントの終端の書き込み」。`LaneHooks`・`lane_hooks`・`Env.ending`・`lock_sprint_plan`・`guard_new_sprint` を足す
- **満たす受け入れ条件:** 6
- **進め方:** 設計書の「テスト設計」の決定 7 の行（中止だけで行が中止になる、作成で断る、排他の SQL が 1 回）を先に置いて落とす → 実装 → 6 の既存のテストが通ることを見る

### Task 5: 事象 `row_reattached` と復旧の印を行の畳み込みに足す

- **対象ファイル:** `plugins/ndf/contracts/workflow/progress.json`、`plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/lane/fold.py`、`plugins/ndf/tests/progress/test_lane.py`
- **変更内容:** 詳細設計書の「事象の決まりと行の畳み込み」。`row_reattached` は状態を持つ事象にし、畳み込みの分岐を足さない
- **満たす受け入れ条件:** 無し（Task 6・Task 7 が使う部品）
- **進め方:** `_row_from` の観点（`sprint_id` が変わり開始の番号は変わらない、印つきの `row_ended` で `recovered` が真）のテストを先に置いて落とす → 実装

### Task 6: どのスプリントも指さない ID で残り、行のスプリントが無い実行中の行を `row cancel` で中止にする

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** 詳細設計書の「`cancel_row`」と CLI の `_row_change`・`_row_cancel`・`_arg_by`。`RowChange` に `caller`・`by` を足し、`_recovery_guard`・`_last_recovery`・`_recovery_answer` を足す
- **満たす受け入れ条件:** 7、9
- **進め方:** 設計書の「テスト設計」の 7・7（行のスプリントがある・決められない）・I3・I4・決定 9・決定 9（印の不備）・決定 10 の `row cancel` の分を先に置いて落とす → 実装

### Task 7: どのスプリントも指さない ID で残った行を `row reattach` で行のスプリントへ付け直す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan_run_recovery.py`
- **変更内容:** 詳細設計書の「`reattach_row`」と CLI の `_row_reattach`。`_close_if_ended`・`_redeliver_answer` を足し、`_ROW_BY_PLAN` に `reattach` を足す
- **満たす受け入れ条件:** 8、9
- **進め方:** 設計書の「テスト設計」の 8・8（計画にだけ残った回答）・8（再開の判定）・I3・I4・決定 9・決定 10 の `row reattach` の分を先に置いて落とす → 実装。旧版の読み手（11.3.1 のタグの `fold.py`）で同じ並びを畳めることを手元で確かめ、単位の PR の本文に書く

### Task 8: 復旧で中止した行の最後の観測を早く書き、見守りの周で終わりを取りこぼした行を閉じる

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/touches.py`、`plugins/ndf/tests/progress/test_plan_touches_retry.py`
- **変更内容:** 詳細設計書の「触る場所の観測」。`_recovered_finals` を足し、`_observed_rows`・`_sprint` を変える
- **満たす受け入れ条件:** 8
- **進め方:** 設計書の「テスト設計」の決定 8・決定 7（見守りの照合）の行を先に置いて落とす → 実装

### Task 9: `ndf lanes status --recovery` で行のスプリントの候補と残りのコマンドを読み取り専用で返す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/launch.py`、`plugins/ndf/src/ndf/progress/plan/status_view.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/tests/progress/test_lane_launch.py`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** 詳細設計書の「`ndf lanes status --recovery`」「`launch.recovery_commands`」
- **満たす受け入れ条件:** 8
- **進め方:** 設計書の「テスト設計」の状態の読み取りの 3 行（値・読み取り専用・残りのコマンド）を先に置いて落とす → 実装。`recovery_commands` は状態の組み合わせを並べたテストで縛る

### Task 10: 生成物を作り直し、オーガナイザーの手順を書く

- **対象ファイル:** `plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/contracts/schemas/io/lanes.args.schema.json`、`plugins/ndf/skills/development-workflow/references/parallel.md`
- **変更内容:** `ndf check --write-spec` で生成物を作り直す。`parallel.md` に次を書く。設計書の「誤った ID で残った行の直し方」の 7 つの手順、`recovery_commands` の並びの表、候補が無い行を続けるときの `row add`、誤って閉じたときの扱い
- **満たす受け入れ条件:** 10
- **進め方:** テスト駆動にしない（生成物と手順書で、振る舞いを持たない）。`ndf check` の生成物の検査が通ることで確かめる

## レビューの単位

分け方の理由: 1 つの課題だが、見込みの差分は合わせて約 3,000 行で上限の 1,000 行を超えるので、タスクの依存の向きで 7 つに分ける。どの単位も、それより前の単位がマージされていれば単独でテストが通り、終えた後も動く。

- 「行の開始」は根本原因の入口の直しと、後のすべての単位が使う共有の部品（行のスプリントの判定・計画の排他）を持つ
- 「行の検索と回答」は、同じ判定で通常の書き込みから誤った行を外す 2 つのタスクである。どちらも `sprint_row` の新しい約束を読むので束ねる
- 「中止の印と行の中止」は、事象の決まりと畳み込み（Task 5）を、それを最初に使う `row cancel` と束ねる。単独では使われない部品だけの単位を作らないためである
- 「触る場所の観測」と「復旧の確かめ」は触るファイルが重ならないので並列に流せる
- 生成物は、CLI の引数が最後にそろう「復旧の確かめ」に含める

「行の検索と回答」「中止の印と行の中止」「行の付け直し」「復旧の確かめ」の 4 つは目安の 400 行を超える（`render` の警告）。どれも上限の 1,000 行の内にある。タスクごとに分ける案は採らない。分けると Task 3・Task 5・Task 10 が受け入れ条件を持たないか、単独では使われない部品だけの単位になり、レビューで振る舞いを確かめられないためである。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 行の開始 | Task 1 | 4685:1・4685:2・4685:5 | 380 | 1 | 無し | 1 |  |
| 行の検索と回答 | Task 2・3 | 4685:3・4685:4・4685:5・4685:6 | 560 | 2 | 行の開始（行の検索が行のスプリントの判定（own_sprints の名前の組み立て）と計画の排他の 1 回化を使い、lane/__init__.py と test_lane.py を両方が書き換える） | 2 |  |
| スプリントの終端と排他 | Task 4 | 4685:6 | 350 | 3 | 行の開始（guard_new_sprint が machines_by_name と sprint_name を使い、lock_sprint_plan が lock_plan の 1 回化を前提にする）、行の検索と回答（lane/__init__.py と test_lane.py を両方が書き換える。中止の口が呼ぶ end_row は検索を絞った後の約束で動く） | 3 |  |
| 中止の印と行の中止 | Task 5・6 | 4685:7・4685:9 | 500 | 4 | スプリントの終端と排他（row cancel の「行のスプリントが無い」の判定は、スプリントの作成が計画の排他に入った後でないと判定の後に候補が現れうる。lane/__init__.py と test_lane.py を両方が書き換える）、行の検索と回答（cancel_row が end_found で行を終え、plan/cli.py と test_plan.py を両方が書き換える） | 4 |  |
| 行の付け直し | Task 7 | 4685:8・4685:9 | 460 | 5 | 中止の印と行の中止（reattach_row が事象 row_reattached と RowChange の caller・by・_recovery_guard・_last_recovery を使い、lane/__init__.py・plan/cli.py・test_lane.py を両方が書き換える） | 5 |  |
| 触る場所の観測 | Task 8 | 4685:8 | 200 | 5 | 中止の印と行の中止（_recovered_finals が LaneRow.recovered を読み、見守りの照合が end_found で行を閉じる） | 6 |  |
| 復旧の確かめ | Task 9・10 | 4685:8・4685:10 | 650 | 6 | 行の付け直し（recovery_commands が row reattach のコマンドを組み立て、生成物が row reattach の引数を載せる。plan/cli.py と test_plan.py を両方が書き換える） | 7 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 行の開始 | 行の開始: 無し | 無し |
| 2 | 行の検索と回答 | 行の検索と回答: 無し | 行の開始 → 行の検索と回答: 行の検索が行のスプリントの判定（own_sprints の名前の組み立て）と計画の排他の 1 回化を使い、lane/__init__.py と test_lane.py を両方が書き換える |
| 3 | スプリントの終端と排他 | スプリントの終端と排他: 無し | 行の開始 → スプリントの終端と排他: guard_new_sprint が machines_by_name と sprint_name を使い、lock_sprint_plan が lock_plan の 1 回化を前提にする<br>行の検索と回答 → スプリントの終端と排他: lane/__init__.py と test_lane.py を両方が書き換える。中止の口が呼ぶ end_row は検索を絞った後の約束で動く |
| 4 | 中止の印と行の中止 | 中止の印と行の中止: 無し | スプリントの終端と排他 → 中止の印と行の中止: row cancel の「行のスプリントが無い」の判定は、スプリントの作成が計画の排他に入った後でないと判定の後に候補が現れうる。lane/__init__.py と test_lane.py を両方が書き換える<br>行の検索と回答 → 中止の印と行の中止: cancel_row が end_found で行を終え、plan/cli.py と test_plan.py を両方が書き換える |
| 5 | 行の付け直し、触る場所の観測 | 行の付け直し: 触る場所の観測<br>触る場所の観測: 行の付け直し、復旧の確かめ | 中止の印と行の中止 → 行の付け直し: reattach_row が事象 row_reattached と RowChange の caller・by・_recovery_guard・_last_recovery を使い、lane/__init__.py・plan/cli.py・test_lane.py を両方が書き換える<br>中止の印と行の中止 → 触る場所の観測: _recovered_finals が LaneRow.recovered を読み、見守りの照合が end_found で行を閉じる |
| 6 | 復旧の確かめ | 復旧の確かめ: 触る場所の観測 | 行の付け直し → 復旧の確かめ: recovery_commands が row reattach のコマンドを組み立て、生成物が row reattach の引数を載せる。plan/cli.py と test_plan.py を両方が書き換える |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るファイルはどれも 1,000 行以下（最大は `run.py` の 1,000 行、最も多くのタスクが触る `lane/__init__.py` は 720 行、`plan/cli.py` は 990 行）。同じファイルを触るタスクの割合は `lane/__init__.py` が 10 のうち 6、`plan/cli.py` が 10 のうち 5。覆うテストは `test_lane.py` 63 件・`test_plan.py` 61 件・`test_lane_launch.py` 43 件・`test_plan_answer.py` 17 件・`test_plan_run_recovery.py` 19 件・`test_plan_touches_retry.py` 7 件で厚い。`sprint_name` の `types` への移動は循環を避けるための移動で、Task 1 の中で行う |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `lane/__init__.py` の行を選んで書く関数の並び（`end_found`・`record_answer_at`・`cancel_row`・`reattach_row` の排他・行の読み直し・打ち直しの見分け）と、`plan/cli.py` の `row` のサブコマンドの組み立て | 7 つの単位のうち 5 つが `lane/__init__.py` を、4 つが `plan/cli.py` を触り、同じ形（排他を取り、行を読み、判定して `checked_write`）の処理が単位をまたいで増えるため |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `lane/__init__.py`・`plan/cli.py`・`plan/__init__.py` は並列開発計画のほかの変更も触る | 単位ごとに、実装の前にスプリントブランチへ `main` を取り込み直す（設計書の「壊れうる箇所と扱い」） |
| 単位を直列に流すので、前の単位の遅れが後ろへ伝わる | 「触る場所の観測」と「復旧の確かめ」だけは触るファイルが重ならないので並列に流す |
| 旧版の見守りプロセスが付け直しを読めるか | Task 7 で 11.3.1 のタグの `fold.py` に同じ並びを畳ませ、結果を単位の PR の本文に書く |

## 完了の定義

- [ ] 受け入れ条件 1〜10 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress -q -n 4` と `bash scripts/check-lint.sh` が通る
- [ ] `ndf check` の生成物の検査が通る
- [ ] Task 7 の旧版の読み手の確かめを単位の PR の本文に書いた
