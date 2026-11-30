# #4304: 並列の計画の進行管理を耐久ワークフローと `ndf lanes` のコマンドへ移す

受け入れ条件のハッシュ値: #4304=26a5dc816583

## 関連リンク

- 要求仕様: [issue-4304-requirements.md](./issue-4304-requirements.md)（#4304 https://github.com/devbasex/ai-plugins/issues/4304 ）。受け入れ条件は `4304:<番号>` で指す
- 設計書: [issue-4304-design.md](./issue-4304-design.md)
  - 決定の記録: [issue-4304-design-decisions.md](./issue-4304-design-decisions.md)
  - 詳細設計書: [issue-4304-design-detail.md](./issue-4304-design-detail.md)
- モード: `standard`（公開のコマンド `ndf lanes`・`ndf relay` にサブコマンドを足し、外のオーガナイザーとのファイルに行を足すため）

受け入れ条件 9・10・11 は、設計書に採否と理由が書かれていることを求める条件である。設計承認ゲートで利用者が設計書を読んで判定するので、この計画ではタスクを持たない。

## 修正対象

詳細設計書の「地図」から引き写す。パスは `plugins/ndf/` からの相対で書き、リポジトリの根のファイルには `（根）` を付ける。

| ファイル | 変える中身 |
| --- | --- |
| `src/ndf/progress/plan/cli.py` | サブコマンド `answer`・`decided`・`keep` と、`request close --level`・`wait --keeper-down-known`。`status` の `metrics` に `formats`。`start` が見守りプロセスを起動し、ほかのサブコマンドが居なければ起動し直す |
| `src/ndf/progress/plan/__init__.py` | `RequestAnswer`・`answer_request`・`record_decided`、`close_request`（`level`・やめた `run_down` を断る）、`start_plan`（やめた `run_down` を閉じる）、`ask_request`（`source`・`reading` のコピー）、`_plan_metrics` |
| `src/ndf/progress/plan/wait.py`・`wait_decide.py` | 見守りプロセスの状態（`Seen.keeper`）と `keeper_step` |
| `src/ndf/progress/plan/run_decide.py` | 手 `Deliver`・`Release`・`Order`・`Assemble`・`Settle` と、スナップショットの 4 項目・返送の回数と猶予・手の優先順位 |
| `src/ndf/progress/plan/run.py` | 耐久ステップ `deliver`・`release_touches`・`order`・`assemble`・`settle`、`merged_rows`、`LANES_REVISION`。`detach` を削除する |
| `src/ndf/progress/plan/deliver.py`（新設） | 返送の対象・回答の 1 行・ラッパーへの受け渡し・渡した記録と閉じる記録 |
| `src/ndf/progress/plan/release_assemble.py`（新設） | まとめたリリースの進み（`phase`）・次の 1 つ（`next_assembly`・`next_settle`）・進める関数・片付け |
| `src/ndf/progress/plan/keep.py`・`keep_decide.py`（新設） | 見守りプロセスの本体・判断・起動し直しの環境 |
| `src/ndf/progress/plan/external.py` | 知らせ（`organizer-notice`）とレーンの今の値（`organizer-lane`）の書き込みと、重なりの判定 |
| `src/ndf/progress/lane/__init__.py` | `record_answer` が書き込み元を引数で受ける |
| `src/ndf/progress/lane/rules.py` | `default_order`、外した行を計画の検査の比較から除く |
| `src/ndf/progress/lane/fold.py`・`types.py` | 事象 8 つの畳み込みと、`Request`・`PlanView` の項目 |
| `src/ndf/progress/gate/release.py` | 結果の記録（`release_recorded`）を、リクエストが開いたままでも回答として返す |
| `src/ndf/core/durable.py` | `app_version`・`launch`・`session` が番号（`revision`）を受ける |
| `src/ndf/domains/hooks/guards/ask.py`・`reading_check.py` | レーンの質問の拒否（`_lane_denial`）と、検査の結果の語（`outcome_of`） |
| `src/ndf/domains/relay/signals.py` | 回答のシグナルファイル・拒否の記録・`denied.json`、質問シグナルファイルの `source`・`reading` |
| `src/ndf/domains/relay/switch_decide.py`・`wrapper.py`・`hub.py` | 手 `answer`・`ask_stalled`・`repost`、載せられない質問の打ち直しと保持、一覧の `stall`、外のオーガナイザーのレーンの停止の知らせ |
| `src/ndf/progress/lane/liveness.py` | 質問の止まりの判定 `ask_stalled` |
| `src/ndf/domains/release/record.py`・`cli.py` | `ndf release-steps records --landed` |
| `src/ndf/domains/relay/cli.py` | `ndf relay answer`・`ndf relay denials-reset` |
| `src/ndf/domains/relay/account_registry.py` | 定数 5 つを `env.json` の列から得る。組の定義 7 つを削除する |
| `contracts/workflow/progress.json` | 事象 8 つ、書き込み元 `keeper`、今の事象 3 つの書き込み元 |
| `contracts/limits/parallel-run.keep.json`・`parallel-run.deliver.json`（新設）、`relay.lanes-ask.json` | 起動し直し・返送・質問の打ち直しと拒否の上限 |
| `contracts/templates/lanes-release.json`（新設） | まとめたリリースの組み立てのプラン |
| `contracts/domains/env.json`・`ndf-files.json`・`entrypoints.json`、`contracts/hooks/guards.json` | 列 `keeper` と 36 行、足すファイルの行、guard の説明と区分の接頭辞 |
| `docs/contracts/env.md`・`files.md` | `ndf check --write-spec` で作り直す |
| `skills/development-workflow/references/parallel.md`・`asking.md`・`parallel-checks.md` | 詳細設計書の「手順書」の表のとおり |
| `docs/glossary/glossary.json`・`docs/glossary.md`（根） | 設計書の「用語」の 3 語（`glossary.md` は `ndf records glossary render` で作り直す） |
| `tests/progress/test_plan.py`・`test_plan_run.py`・`test_plan_wait.py`・`test_plan_external.py`・`test_lane.py`、`test_plan_keep.py`・`test_plan_deliver.py`・`test_plan_release_assemble.py`（新設） | 詳細設計書の節ごとの「単体テストの観点」 |
| `tests/domains/relay/test_relay_wrapper.py`・`test_relay_wrapper_question.py`・`test_relay_cli.py`、`tests/domains/hooks/test_reading_check.py`・`test_ask_forward_lane.py`（新設） | 同上 |
| `contracts/schemas/io/lanes.args.schema.json`・`relay.args.schema.json`、`docs/contracts/commands.md` | 地図に無いファイルを足す。サブコマンドと引数を足すと、`ndf check --write-spec` がこの 3 つを作り直すため |
| `src/ndf/progress/lane/launch.py` | 地図に無いファイルを足す。詳細設計書の「見守りプロセス」の「既存の部品の再利用」が、`_last_json` を `last_json` の名前で公開すると決めているため |

見込みの行数は、追加と削除の和である。再生成で作る次のファイルは数えない。

- `plugins/ndf/docs/contracts/commands.md`・`env.md`・`files.md`
- `plugins/ndf/contracts/schemas/io/lanes.args.schema.json`・`relay.args.schema.json`
- `docs/glossary.md`

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude)plugins/ndf/docs/contracts/commands.md' ':(exclude)plugins/ndf/docs/contracts/env.md' ':(exclude)plugins/ndf/docs/contracts/files.md' ':(exclude)plugins/ndf/contracts/schemas/io/lanes.args.schema.json' ':(exclude)plugins/ndf/contracts/schemas/io/relay.args.schema.json' ':(exclude)docs/glossary.md' ':(exclude)issues/issue-*'
```

## タスク分解

どのタスクも、関数の仕様・異常系・テストの観点は詳細設計書の節にある。ここには、節の名前と、タスクに入れる範囲だけを書く。

### Task 1: 今の振る舞いを縛る退行テスト

- **対象ファイル:**
  - `tests/progress/test_plan_run.py`
  - `tests/progress/test_lane.py`
  - `tests/domains/hooks/test_ask_forward_lane.py`（新設）
  - `tests/domains/relay/test_relay_wrapper_question.py`
- **変更内容:** 機能追加の最初のタスクとして、変えてはいけない今の振る舞いを先にテストで縛る。縛るのは次の 5 つで、どれも今のコードで通る
  1. レーンでない会話の区分の無い質問は、今のとおり通る
  2. `ndf lanes answered` だけで回答した行には、今のとおり回答の後の起動の手が出る
  3. `durable.app_version(run_key)` の名前と `durable.FORMAT` は今の値である
  4. `request_closed` の `release` だけを持つ事象の並びを、今のとおり読める
  5. 計画のリクエストへ載せられた質問は、今のとおり待ちになる
- **満たす受け入れ条件:** 無し（以後のタスクの退行を見つけるためのテスト）
- **進め方:** 今の振る舞いで通るテストを書いてコミットする。以後のタスクで落ちたら、そのタスクの変更が振る舞いを壊している

### Task 2: 計画の事象 8 つと書き込み元を足し、リクエストと計画の型に畳み込む

- **対象ファイル:**
  - `contracts/workflow/progress.json`
  - `src/ndf/progress/lane/types.py`・`fold.py`
  - `src/ndf/progress/plan/__init__.py`
  - `tests/progress/test_lane.py`・`test_plan.py`
- **変更内容:** 詳細設計書の「事象と上限のコントラクト」のうち、事象と型の部分。事象 `request_answered`・`answer_delivered`・`release_recorded`・`touches_released`・`touches_restored`・`lane_decided`・`release_assembly_started`・`release_dispatched` と書き込み元 `keeper` を足す。`lane_changed`・`request_opened`・`row_answered` の書き込み元を変える。`Request`・`PlanView` に項目を足して畳み込む。`ndf lanes status` の `metrics` に `decided` と、開いたリクエストごとの `answer`・`delivered` を載せる。上限のファイルは、使うタスクで足す
- **満たす受け入れ条件:** 無し（以後のタスクが使う事象と型）
- **進め方:** 失敗するテスト（新しい事象の畳み込み・定義に無い書き込み元を断る）→ 通す最小実装 → 整理

### Task 3: `ndf lanes answer` で回答を 1 回で記録する

- **対象ファイル:**
  - `src/ndf/progress/plan/__init__.py`・`cli.py`・`run_decide.py`
  - `src/ndf/progress/lane/__init__.py`
  - `src/ndf/domains/hooks/guards/reading_check.py`
  - `contracts/hooks/guards.json`
  - `tests/progress/test_plan.py`
  - 再生成: `lanes.args.schema.json`・`commands.md`
- **変更内容:** 詳細設計書の「計画のコマンド」のうち、`RequestAnswer`・`answer_request`（回答を載せるレーンの作業の引き方を含む）・`_cmd_answer` と、`record_answer` の書き込み元の引数。区分の接頭辞（`ndf-gate:`・`ndf-ask:`）を `guards.json` の `reading-check` の `params` に置く。`reading_check.py` と `plan/__init__.py` の両方がそこから読む。リクエストの種類の名前 `RELEASE_READY` を `run_decide.py` に足す（`_cmd_answer` が `release_ready` を見分けるため）
- **満たす受け入れ条件:** 4304:12（`release_ready` に書く証跡が `ndf release-steps answer --by user` と同じ形になる。今の `test_release_approval.py` も通す）
- **進め方:** 失敗するテスト（設計書の「テスト設計」の I2・I11 の 3 行）→ 通す最小実装 → 整理

### Task 4: `ndf relay answer` で、開いている質問へ回答の 1 行を渡す

- **対象ファイル:**
  - `src/ndf/domains/relay/signals.py`・`cli.py`・`switch_decide.py`・`wrapper.py`
  - `tests/domains/relay/test_relay_wrapper.py`・`test_relay_wrapper_question.py`・`test_relay_cli.py`
  - 再生成: `relay.args.schema.json`・`commands.md`
- **変更内容:** 詳細設計書の「中継のラッパー」のうち、`write_answer`・`read_answer`・`write_answer_result`・`read_answer_result`・`_answer`（入力の結果を待つ）・`decide` の手 `answer`・`Wrapper._on_answer`・`_stop_for_answer`・`_note_answer`、レーンの環境からの `ndf relay answer` の拒否。**最初に実機で、子を止めて同じ会話を続けたときに、開いていた質問がどう扱われるかを確かめる。** 続けられなければ `_on_answer` を足さず、返送を起動し直しだけにする（設計書の決定 5 の代わりの手段）
- **満たす受け入れ条件:** 無し（Task 6 が使う部品）
- **進め方:** 実機の確認 → 失敗するテスト → 通す最小実装 → 整理

### Task 5: 返送の対象を選び、回答の 1 行を組み立ててラッパーへ渡す

- **対象ファイル:**
  - `src/ndf/progress/plan/deliver.py`（新設）
  - `tests/progress/test_plan_deliver.py`（新設）
- **変更内容:** 詳細設計書の「返送」の全部（`Delivery`・`pending`・`answer_line`・`to_wrapper`・`record_delivered`・`close_delivered`）
- **満たす受け入れ条件:** 無し（Task 6 が使う部品）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 6: 耐久ワークフローが回答を返送し、受け取りを見てリクエストを閉じる

- **対象ファイル:**
  - `src/ndf/progress/plan/run_decide.py`・`run.py`
  - `contracts/limits/parallel-run.deliver.json`（新設）
  - `tests/progress/test_plan_run.py`
- **変更内容:** 詳細設計書の「耐久ワークフローの判断」「耐久ワークフローの手」のうち、返送の部分
  - 手 `Deliver`
  - `with_progress`・`_deliveries`・`_after_deliver`
  - スナップショットの `deliveries`
  - `RunState.delivered`
  - `Policy` の 2 項目
  - 耐久ステップ `deliver`
  - `snapshot_of` が回答を記録した行を `answered` から外すこと
  - 知らせの種類 `delivery_failed`
- **満たす受け入れ条件:** 4304:2
- **進め方:** 失敗するテスト（設計書の「テスト設計」の受け入れ条件 2・I1 の行）→ 通す最小実装 → 整理

### Task 7: PR をマージしたスプリントの触る場所を外す

- **対象ファイル:**
  - `src/ndf/progress/plan/run_decide.py`・`run.py`
  - `src/ndf/progress/lane/rules.py`
  - `skills/development-workflow/references/parallel-checks.md`
  - `tests/progress/test_plan_run.py`・`test_lane.py`
- **変更内容:** 手 `Release`、`merged_rows`、耐久ステップ `release_touches`、`_concurrent_pairs`・`_touch_errors` が外した行を比較から除くこと。工程を開き直したスプリントは、開き直しより前のマージの記録を数えず、`touches_restored` で比較へ戻す。計画の検査の I13 の説明を手順書に足す。**最初に、マージを先送りしたスプリントの記録で、工程の結果の `metrics.merge` と `release-merge` の成功を、スプリントのステートマシンのどの事象から読むかを確かめる**（詳細設計書の「耐久ワークフローの手」の未確認の点）
- **満たす受け入れ条件:** 4304:5
- **進め方:** 記録の確認 → 失敗するテスト（設計書の「テスト設計」の受け入れ条件 5・I6 の行）→ 通す最小実装 → 整理

### Task 8: 重なりの知らせに既定の順序を付ける

- **対象ファイル:**
  - `src/ndf/progress/lane/rules.py`
  - `src/ndf/progress/plan/run_decide.py`・`run.py`
  - `tests/progress/test_lane.py`・`test_plan_run.py`
- **変更内容:** 詳細設計書の「既定の順序」の `default_order` と、手 `Order`・耐久ステップ `order`・スナップショットの `overlaps`。重なりの知らせ（`touches_overlap`）を開く実装は #4295 が持つので、このタスクのテストは知らせの中身（`lanes`・`rows`・`reorderable`）を直接与える
- **満たす受け入れ条件:** 無し（設計書の決定 10。受け入れ条件 5 の「待っていたレーンが起動できる」は Task 7 が満たす）
- **進め方:** 失敗するテスト（設計書の「テスト設計」の決定 10 の行）→ 通す最小実装 → 整理

### Task 9: まとめたリリースの進みと次の 1 つを決める関数と、組み直しの桁

- **対象ファイル:**
  - `src/ndf/progress/plan/release_assemble.py`（新設）
  - `src/ndf/progress/plan/__init__.py`・`cli.py`
  - `tests/progress/test_plan_release_assemble.py`（新設）・`test_plan.py`
  - 再生成: `lanes.args.schema.json`・`commands.md`
- **変更内容:** 詳細設計書の「まとめたリリースの組み立て」のうち、次の部分
  - 外を呼ばない関数（`assemblable`・`targets`・`phase`・`level_of`・`recorded_head`・`next_assembly`・`next_settle`）と定数
  - `close_request` の `level` と `ndf lanes request close --level`
- **満たす受け入れ条件:** 無し（Task 10・11 が使う部品）
- **進め方:** 失敗するテスト（処理の手順の表の行ごと）→ 通す最小実装 → 整理

### Task 10: 耐久ワークフローがまとめたリリースを承認の質問の用意まで組み立てる

- **対象ファイル:**
  - `src/ndf/progress/plan/release_assemble.py`
  - `contracts/templates/lanes-release.json`（新設）
  - `src/ndf/progress/plan/run_decide.py`・`run.py`
  - `tests/progress/test_plan_release_assemble.py`・`test_plan_run.py`
- **変更内容:**
  - `Ports`・`advance_assembly`・`cleanup`
  - 組み立てのプランのテンプレート
  - 手 `Assemble`・`_release_act`・耐久ステップ `assemble`
  - 観測が `release_assemble.phase` を読むこと
  - リクエストの種類 `release_ready`・`release_stuck` を開く
- **満たす受け入れ条件:** 無し（受け入れ条件 8 の「まとめたリリースの組み立てが進む」は、Task 11 までで満たす）
- **進め方:** 失敗するテスト（設計書の「テスト設計」のまとめたリリースの起動と組み直し・記録の HEAD・手引き・設定の 4 行のうち、組み立ての部分）→ 通す最小実装 → 整理

### Task 11: 承認の後のマージの起動・結果の記録・片付けを進める

- **対象ファイル:**
  - `src/ndf/progress/plan/release_assemble.py`・`run_decide.py`・`run.py`
  - `src/ndf/progress/gate/release.py`
  - `src/ndf/domains/release/record.py`・`cli.py`
  - `tests/progress/test_plan_release_assemble.py`・`test_plan_run.py`
  - `tests/domains/release/test_release_record.py`
  - 再生成: `release-steps.args.schema.json`・`commands.md`
- **変更内容:**
  - `advance_settle`
  - `ndf release-steps records --landed`
  - 手 `Settle`・耐久ステップ `settle`
  - リクエストの種類 `release_leftover`
  - `_organizer_reply` が開いたままのリクエストの結果の記録を回答として返すこと
- **満たす受け入れ条件:** 4304:8（回答の記録のほかにオーガナイザーのコマンドを足さずに、返送・触る場所を外す・リリースの組み立ての手が出る）
- **進め方:** 失敗するテスト（設計書の「テスト設計」の I1・まとめたリリースの結果の行と、受け入れ条件 8・I9・I10 の行）→ 通す最小実装 → 整理

### Task 12: 認証の変数の一覧を環境変数のコントラクトの 1 か所に持つ

- **対象ファイル:**
  - `contracts/domains/env.json`
  - `src/ndf/domains/relay/account_registry.py`
  - 再生成: `docs/contracts/env.md`
- **変更内容:** 詳細設計書の「見守りプロセス」の「内部のデータと定数」。列 `keeper` と 36 行を足し、`METERED_CHECKED`・`SECRET_ENV`・`AWS_KEY_ENV`・`AUTH_ENV`・`API_KEY_WITH` を `env.json` から得る。含む変数の集合は変えない
- **満たす受け入れ条件:** 無し（Task 13 が使う一覧）
- **進め方:** テスト駆動を適用しない。振る舞いを変えない置き換えである。今のテスト（`tests/domains/relay/test_account_registry.py`・`test_relay_parts.py`）が変えずに通ることと、コントラクトの検査（`python3 scripts/check-ndf-contracts.py`）で確かめる

### Task 13: 見守りプロセスの判断と、起動し直しの環境

- **対象ファイル:**
  - `src/ndf/progress/plan/keep_decide.py`（新設）・`keep.py`（新設）
  - `contracts/limits/parallel-run.keep.json`（新設）
  - `tests/progress/test_plan_keep.py`（新設）
- **変更内容:**
  - `keep_decide.py` の全部（`Seen`・`State`・`Step`・`Policy`・`decide`・`restartable`）
  - `keep.py` のうち環境を扱う関数（`save_start`・`read_start`・`counted_secrets`・`restart_env`）
- **満たす受け入れ条件:** 無し（Task 15 が使う部品）
- **進め方:** 失敗するテスト（設計書の「テスト設計」の「見守りプロセスが残す環境変数」「起動し直しの環境変数」の行と、判断の表の行ごと）→ 通す最小実装 → 整理

### Task 14: 並列の進行の番号を持ち、`ndf lanes status` が形の番号を返す

- **対象ファイル:**
  - `src/ndf/core/durable.py`
  - `src/ndf/progress/plan/run.py`・`cli.py`
  - `tests/progress/test_plan_run.py`・`test_plan.py`
- **変更内容:** `LANES_REVISION`（値は 2）を `workflow_id` と `durable.session` へ渡す。`app_version`・`launch`・`session` が `revision` を受ける。`_cmd_status` の `metrics` に `formats` を足す。`durable.FORMAT` は上げない
- **満たす受け入れ条件:** 無し（Task 15 の移行が読む値）
- **進め方:** 失敗するテスト（番号が ID とアプリのバージョンに入る・`revision=0` は今と同じ名前）→ 通す最小実装 → 整理

### Task 15: 見守りプロセスが耐久ワークフローを起動し直し、新しいバージョンへ移る

- **対象ファイル:**
  - `src/ndf/progress/plan/keep.py`・`cli.py`・`run.py`・`__init__.py`
  - `src/ndf/progress/lane/launch.py`
  - `contracts/domains/ndf-files.json`
  - `tests/progress/test_plan_keep.py`・`test_plan.py`
  - 再生成: `docs/contracts/files.md`・`lanes.args.schema.json`・`commands.md`
- **変更内容:**
  - `keep.py` の残り（`run`・`hold`・`alive`・`detach`・`ensure`・`probe`）。移行では排他のディスクリプタを `--lock-fd` で引き継ぐ
  - `_cmd_keep`・`_detach_keep`・`_dispatch`
  - `run.detach` の削除
  - `start_plan` がやめた `run_down` を閉じること
  - `close_request` がやめた `run_down` を断ること
  - `ndf-files.json` の `start.json`・`keep.lock`
  - `launch._last_json` を `last_json` にして公開する
- **満たす受け入れ条件:** 4304:6
- **進め方:** 失敗するテスト（設計書の「テスト設計」の受け入れ条件 6・I7・I8 の行。子のプロセスは起動せず、時間を待たない）→ 通す最小実装 → 整理

### Task 16: 見守りプロセスが居ないことを `ndf lanes wait` が警告で返す

- **対象ファイル:**
  - `src/ndf/progress/plan/wait.py`・`wait_decide.py`・`cli.py`
  - `tests/progress/test_plan_wait.py`
  - 再生成: `lanes.args.schema.json`・`commands.md`
- **変更内容:** `keeper_step`・`Seen.keeper`・`done`・`next_wait`・`wait`・`report`・`_cmd_wait` と、引数 `--keeper-down-known`
- **満たす受け入れ条件:** 無し（受け入れ条件 6 のうち、起動し直せない計画の知らせ）
- **進め方:** 失敗するテスト（設計書の「テスト設計」の「起動し直せる計画の `wait`」「起動し直せない計画の `wait`」の 2 行）→ 通す最小実装 → 整理

### Task 17: レーンの区分の無い質問と、読み手役の記録の無い質問を拒否する

- **対象ファイル:**
  - `src/ndf/domains/hooks/guards/ask.py`・`reading_check.py`
  - `src/ndf/domains/relay/signals.py`・`cli.py`
  - `contracts/limits/relay.lanes-ask.json`
  - `contracts/hooks/guards.json`
  - `tests/domains/hooks/test_ask_forward_lane.py`・`test_reading_check.py`
  - `tests/domains/relay/test_relay_cli.py`
  - 再生成: `relay.args.schema.json`・`commands.md`
- **変更内容:** 詳細設計書の「質問の guard」の全部と、「中継のラッパー」の `_denials_reset`（`ndf relay denials-reset`）。拒否の理由の文は、`ndf lanes decided` を案内する。`ndf lanes decided` は Task 18 で足す
- **満たす受け入れ条件:** 4304:1
- **進め方:** 失敗するテスト（設計書の「テスト設計」の受け入れ条件 1・I5 の行と、受け入れ条件 3・I3 の行の拒否の部分）→ 通す最小実装 → 整理

### Task 18: `ndf lanes decided` で、レーンが自分で決めた質問を記録する

- **対象ファイル:**
  - `src/ndf/progress/plan/__init__.py`・`cli.py`
  - `skills/development-workflow/references/asking.md`
  - `tests/progress/test_plan.py`
  - 再生成: `lanes.args.schema.json`・`commands.md`
- **変更内容:** `record_decided`・`_cmd_decided`・`_reset_denials`、`ask_request` が `source`・`reading` をリクエストの中身へコピーすること。レーンの側の手順（拒否されたら、区分に当たるなら付けて出し直し、当たらなければ推奨で決めて記録する。レーンの作業が無くて記録できなければ、報告に書いて `ndf relay denials-reset` を打つ）を `asking.md` に足す。`ndf lanes decided` の断りの理由にも同じ手順を示す
- **満たす受け入れ条件:** 4304:3
- **進め方:** 失敗するテスト（`lane_decided` に質問・選んだ選択肢・理由が載る。レーンの作業が無ければ断る）→ 通す最小実装 → 整理

### Task 19: 載せられない質問を打ち直し、上限と拒否の上限で止まりにする

- **対象ファイル:**
  - `src/ndf/domains/relay/switch_decide.py`・`wrapper.py`・`signals.py`・`hub.py`
  - `src/ndf/progress/lane/liveness.py`
  - `tests/domains/relay/test_relay_wrapper_question.py`・`test_relay_wrapper.py`
  - `tests/progress/test_lane_liveness.py`
- **変更内容:** 詳細設計書の「中継のラッパー」のうち、次の部分
  - `read_denied`
  - `SectionState` の `ask_failures`・`ask_limit`・`ask_retry_due`・`ask_held`・`denied`
  - 手 `ask_stalled`・`repost`
  - `Wrapper._on_ask_stalled`・`_on_ask_repost`・`_keep_question`・`_on_wait_like`・`_state`・`_loop`
  - `hub.listing` の `stall` と、`liveness.judge` の `ask_stalled`
- **満たす受け入れ条件:** 4304:4
- **進め方:** 失敗するテスト（設計書の「テスト設計」の受け入れ条件 4・I4 の行。判断の関数に回数を与え、時間を待たない）→ 通す最小実装 → 整理

### Task 20: 外のオーガナイザーへ、レーンの今の値と重なり・停止の知らせを書く

- **対象ファイル:**
  - `src/ndf/progress/plan/external.py`
  - `src/ndf/progress/gate/release.py`
  - `src/ndf/domains/relay/wrapper.py`
  - `contracts/domains/ndf-files.json`・`entrypoints.json`
  - `tests/progress/test_plan_external.py`
  - `tests/domains/relay/test_relay_wrapper.py`
  - 再生成: `docs/contracts/files.md`
- **変更内容:** 詳細設計書の「外のオーガナイザーとのファイル」の全部と、`Wrapper._write_state` が外のオーガナイザーのレーンで停止の知らせを書くこと。**最初に、スプリントの PR を作った・更新した時点を `ndf progress` のどの関数が持つかを確かめる**（詳細設計書の未確認の点）。`gate/release.py` のほかのファイルに呼ぶ場所があれば、そのファイルを足し、足した理由を Pull Request の本文に書く
- **満たす受け入れ条件:** 4304:7
- **進め方:** 呼ぶ場所の確認 → 失敗するテスト（設計書の「テスト設計」の受け入れ条件 7 の行）→ 通す最小実装 → 整理

### Task 21: オーガナイザーの手順書を新しいコマンドの手順へ書き換え、用語を足す

- **対象ファイル:**
  - `skills/development-workflow/references/parallel.md`
  - `docs/glossary/glossary.json`（根）
  - `docs/glossary.md`（根。再生成）
- **変更内容:** 詳細設計書の「手順書」の表の `parallel.md` の行と、用語集の 3 語。`asking.md` と `parallel-checks.md` は、振る舞いを足すタスク（Task 18・Task 7）で書く
- **満たす受け入れ条件:** 無し（受け入れ条件 9〜11 は設計書が満たす）
- **進め方:** テスト駆動を適用しない（手順書と用語集だけを変える）。手順書に書くコマンドは、書く前に実行して結果を確かめる

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 退行テスト | Task 1 | 無し | 160 | 1 | 無し | 1 |  |
| 事象の型 | Task 2 | 無し | 320 | 2 | 退行テスト（同じテストのファイル（test_lane.py）に、先に置いた退行テストがある。今の事象の並びを読めることを先に縛る） | 3 |  |
| 回答の記録 | Task 3 | 4304:12 | 480 | 3 | 事象の型（回答の記録が、足した事象 request_answered とリクエストの型の項目 answer を使う） | 5 |  |
| ラッパーへの回答の受け渡し | Task 4 | 無し | 420 | 4 | 退行テスト（同じテストのファイル（test_relay_wrapper_question.py）に、先に置いた退行テストがある）、回答の記録（どちらもサブコマンドを足し、再生成するコマンドの説明（docs/contracts/commands.md）を書き換える） | 6 |  |
| 返送の部品 | Task 5 | 無し | 330 | 5 | 回答の記録（返送の対象を、回答の記録（Request.answer と row_answered の番号）から選ぶ）、ラッパーへの回答の受け渡し（ラッパーへ渡す関数が ndf relay answer を打つ） | 7 |  |
| 返送の手 | Task 6 | 4304:2 | 450 | 6 | 返送の部品（耐久ステップが deliver.py の関数を呼ぶ） | 9 |  |
| 触る場所を外す | Task 7 | 4304:5 | 380 | 7 | 返送の手（同じファイル（run_decide.py・run.py）に手を足す。手の優先順位は返送の次である） | 12 |  |
| 既定の順序 | Task 8 | 無し | 330 | 8 | 触る場所を外す（同じファイル（rules.py・run_decide.py・run.py）に手を足す。手の優先順位は触る場所を外す手の次である） | 13 |  |
| リリースの組み立ての判断 | Task 9 | 無し | 520 | 6 | 回答の記録（リリースの進みを、release_ready の回答の記録から決める。同じファイル（plan/__init__.py・cli.py）も触る）、レーンの質問の拒否（どちらもサブコマンドか引数を足し、再生成するコマンドの説明（docs/contracts/commands.md）を書き換える） | 10 |  |
| リリースの組み立て | Task 10 | 無し | 700 | 9 | リリースの組み立ての判断（組み立てを進める関数が、進みと次の 1 つを決める関数を呼ぶ）、既定の順序（同じファイル（run_decide.py・run.py）に手を足す。手の優先順位は既定の順序の次である） | 14 |  |
| リリースの結果の記録 | Task 11 | 4304:8 | 520 | 10 | リリースの組み立て（承認の後の手が、組み立てが開いた release_ready と Ports を使う） | 15 |  |
| 認証の変数の一覧 | Task 12 | 無し | 180 | 1 | 無し | 2 |  |
| 見守りプロセスの判断と環境 | Task 13 | 無し | 620 | 2 | 認証の変数の一覧（起動し直しの環境を、環境変数のコントラクトの列 keeper から作る） | 4 |  |
| 並列の進行の番号 | Task 14 | 無し | 160 | 11 | リリースの結果の記録（5 つの手を足し終えた並びに番号を付ける。同じファイル（run.py）も触る） | 16 |  |
| 見守りプロセスの本体 | Task 15 | 4304:6 | 680 | 12 | 見守りプロセスの判断と環境（本体が判断の関数と起動し直しの環境を使う）、並列の進行の番号（移る前に ndf lanes status の formats を読む） | 17 |  |
| 待ちの警告 | Task 16 | 無し | 220 | 13 | 見守りプロセスの本体（見守りプロセスの生死（keep.alive・keep.ensure）を読む） | 18 |  |
| レーンの質問の拒否 | Task 17 | 4304:1 | 650 | 5 | 回答の記録（区分の接頭辞を、回答の記録が guards.json に置いた値から読む。同じファイル（reading_check.py）も触る）、ラッパーへの回答の受け渡し（同じファイル（signals.py・relay/cli.py）に関数とサブコマンドを足す） | 8 |  |
| 自分で決めた質問の記録 | Task 18 | 4304:3 | 280 | 14 | レーンの質問の拒否（記録の後に ndf relay denials-reset を打つ。リクエストへコピーする source・reading は guard が書く）、待ちの警告（同じファイル（plan/cli.py・lanes.args.schema.json）にサブコマンドを足す） | 20 |  |
| 載せられない質問の止まり | Task 19 | 4304:4 | 520 | 6 | レーンの質問の拒否（ラッパーが、guard の書く denied.json を読んで止める） | 11 |  |
| 外のオーガナイザーとのファイル | Task 20 | 4304:7 | 560 | 13 | 載せられない質問の止まり（停止の知らせを、ラッパーの状態が止まりになった時点で書く）、見守りプロセスの本体（同じファイル（ndf-files.json・files.md）に行を足す）、リリースの結果の記録（同じファイル（gate/release.py）を触る） | 19 |  |
| 手順書と用語集 | Task 21 | 無し | 260 | 15 | 自分で決めた質問の記録（手順書に書くコマンドを、実装した後に実行して確かめる）、外のオーガナイザーとのファイル（手順書に書くコマンドと知らせの種類を、実装した後に確かめる） | 21 |  |

単位の外: #4304:9（マージ前、設計承認ゲート）
単位の外: #4304:10（マージ前、設計承認ゲート）
単位の外: #4304:11（マージ前、設計承認ゲート）

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 退行テスト、認証の変数の一覧 | 退行テスト: 認証の変数の一覧、見守りプロセスの判断と環境<br>認証の変数の一覧: 退行テスト、事象の型、回答の記録、ラッパーへの回答の受け渡し、返送の部品、返送の手、触る場所を外す、既定の順序、リリースの組み立ての判断、リリースの組み立て、リリースの結果の記録、並列の進行の番号、レーンの質問の拒否、載せられない質問の止まり | 無し |
| 2 | 事象の型、見守りプロセスの判断と環境 | 事象の型: 認証の変数の一覧、見守りプロセスの判断と環境<br>見守りプロセスの判断と環境: 退行テスト、事象の型、回答の記録、ラッパーへの回答の受け渡し、返送の部品、返送の手、触る場所を外す、既定の順序、リリースの組み立ての判断、リリースの組み立て、リリースの結果の記録、並列の進行の番号、レーンの質問の拒否、載せられない質問の止まり | 退行テスト → 事象の型: 同じテストのファイル（test_lane.py）に、先に置いた退行テストがある。今の事象の並びを読めることを先に縛る<br>認証の変数の一覧 → 見守りプロセスの判断と環境: 起動し直しの環境を、環境変数のコントラクトの列 keeper から作る |
| 3 | 回答の記録 | 回答の記録: 認証の変数の一覧、見守りプロセスの判断と環境 | 事象の型 → 回答の記録: 回答の記録が、足した事象 request_answered とリクエストの型の項目 answer を使う |
| 4 | ラッパーへの回答の受け渡し | ラッパーへの回答の受け渡し: 認証の変数の一覧、見守りプロセスの判断と環境 | 退行テスト → ラッパーへの回答の受け渡し: 同じテストのファイル（test_relay_wrapper_question.py）に、先に置いた退行テストがある<br>回答の記録 → ラッパーへの回答の受け渡し: どちらもサブコマンドを足し、再生成するコマンドの説明（docs/contracts/commands.md）を書き換える |
| 5 | 返送の部品、レーンの質問の拒否 | 返送の部品: リリースの組み立ての判断、認証の変数の一覧、見守りプロセスの判断と環境、レーンの質問の拒否、載せられない質問の止まり<br>レーンの質問の拒否: 返送の部品、返送の手、触る場所を外す、既定の順序、認証の変数の一覧、見守りプロセスの判断と環境 | 回答の記録 → 返送の部品: 返送の対象を、回答の記録（Request.answer と row_answered の番号）から選ぶ<br>ラッパーへの回答の受け渡し → 返送の部品: ラッパーへ渡す関数が ndf relay answer を打つ<br>回答の記録 → レーンの質問の拒否: 区分の接頭辞を、回答の記録が guards.json に置いた値から読む。同じファイル（reading_check.py）も触る<br>ラッパーへの回答の受け渡し → レーンの質問の拒否: 同じファイル（signals.py・relay/cli.py）に関数とサブコマンドを足す |
| 6 | 返送の手、リリースの組み立ての判断、載せられない質問の止まり | 返送の手: リリースの組み立ての判断、認証の変数の一覧、見守りプロセスの判断と環境、レーンの質問の拒否、載せられない質問の止まり<br>リリースの組み立ての判断: 返送の部品、返送の手、触る場所を外す、既定の順序、認証の変数の一覧、見守りプロセスの判断と環境、載せられない質問の止まり<br>載せられない質問の止まり: 返送の部品、返送の手、触る場所を外す、既定の順序、リリースの組み立ての判断、リリースの組み立て、リリースの結果の記録、認証の変数の一覧、見守りプロセスの判断と環境、並列の進行の番号、見守りプロセスの本体、待ちの警告、自分で決めた質問の記録 | 返送の部品 → 返送の手: 耐久ステップが deliver.py の関数を呼ぶ<br>回答の記録 → リリースの組み立ての判断: リリースの進みを、release_ready の回答の記録から決める。同じファイル（plan/__init__.py・cli.py）も触る<br>レーンの質問の拒否 → リリースの組み立ての判断: どちらもサブコマンドか引数を足し、再生成するコマンドの説明（docs/contracts/commands.md）を書き換える<br>レーンの質問の拒否 → 載せられない質問の止まり: ラッパーが、guard の書く denied.json を読んで止める |
| 7 | 触る場所を外す | 触る場所を外す: リリースの組み立ての判断、認証の変数の一覧、見守りプロセスの判断と環境、レーンの質問の拒否、載せられない質問の止まり | 返送の手 → 触る場所を外す: 同じファイル（run_decide.py・run.py）に手を足す。手の優先順位は返送の次である |
| 8 | 既定の順序 | 既定の順序: リリースの組み立ての判断、認証の変数の一覧、見守りプロセスの判断と環境、レーンの質問の拒否、載せられない質問の止まり | 触る場所を外す → 既定の順序: 同じファイル（rules.py・run_decide.py・run.py）に手を足す。手の優先順位は触る場所を外す手の次である |
| 9 | リリースの組み立て | リリースの組み立て: 認証の変数の一覧、見守りプロセスの判断と環境、載せられない質問の止まり | リリースの組み立ての判断 → リリースの組み立て: 組み立てを進める関数が、進みと次の 1 つを決める関数を呼ぶ<br>既定の順序 → リリースの組み立て: 同じファイル（run_decide.py・run.py）に手を足す。手の優先順位は既定の順序の次である |
| 10 | リリースの結果の記録 | リリースの結果の記録: 認証の変数の一覧、見守りプロセスの判断と環境、載せられない質問の止まり | リリースの組み立て → リリースの結果の記録: 承認の後の手が、組み立てが開いた release_ready と Ports を使う |
| 11 | 並列の進行の番号 | 並列の進行の番号: 認証の変数の一覧、見守りプロセスの判断と環境、載せられない質問の止まり | リリースの結果の記録 → 並列の進行の番号: 5 つの手を足し終えた並びに番号を付ける。同じファイル（run.py）も触る |
| 12 | 見守りプロセスの本体 | 見守りプロセスの本体: 載せられない質問の止まり | 見守りプロセスの判断と環境 → 見守りプロセスの本体: 本体が判断の関数と起動し直しの環境を使う<br>並列の進行の番号 → 見守りプロセスの本体: 移る前に ndf lanes status の formats を読む |
| 13 | 待ちの警告、外のオーガナイザーとのファイル | 待ちの警告: 載せられない質問の止まり、外のオーガナイザーとのファイル<br>外のオーガナイザーとのファイル: 待ちの警告、自分で決めた質問の記録 | 見守りプロセスの本体 → 待ちの警告: 見守りプロセスの生死（keep.alive・keep.ensure）を読む<br>載せられない質問の止まり → 外のオーガナイザーとのファイル: 停止の知らせを、ラッパーの状態が止まりになった時点で書く<br>見守りプロセスの本体 → 外のオーガナイザーとのファイル: 同じファイル（ndf-files.json・files.md）に行を足す<br>リリースの結果の記録 → 外のオーガナイザーとのファイル: 同じファイル（gate/release.py）を触る |
| 14 | 自分で決めた質問の記録 | 自分で決めた質問の記録: 載せられない質問の止まり、外のオーガナイザーとのファイル | レーンの質問の拒否 → 自分で決めた質問の記録: 記録の後に ndf relay denials-reset を打つ。リクエストへコピーする source・reading は guard が書く<br>待ちの警告 → 自分で決めた質問の記録: 同じファイル（plan/cli.py・lanes.args.schema.json）にサブコマンドを足す |
| 15 | 手順書と用語集 | 手順書と用語集: 無し | 自分で決めた質問の記録 → 手順書と用語集: 手順書に書くコマンドを、実装した後に実行して確かめる<br>外のオーガナイザーとのファイル → 手順書と用語集: 手順書に書くコマンドと知らせの種類を、実装した後に確かめる |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るファイルで最も大きいのは `account_registry.py` の 962 行と `wrapper.py` の 953 行で、触るのはそれぞれ 21 タスクのうち 1 タスクと 3 タスクである。同じファイルを触る割合が最も高いのは `plan/run.py`（462 行）の 7 タスク（33%）で、次が `plan/run_decide.py`（602 行）と `plan/cli.py`（479 行）の 6 タスク（29%）である。覆うテストは `test_relay_wrapper.py` 53・`test_relay_cli.py` 49・`test_plan_run.py` 47・`test_account_registry.py` 40・`test_plan.py` 30・`test_lane.py` 22 件ある。新しい判断は新設のファイル（`deliver.py`・`release_assemble.py`・`keep.py`・`keep_decide.py`）に入り、`run.py` と `run_decide.py` に足すのは手の値と耐久ステップの呼び出しである |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `run_decide.py` の、観測の回数で期限と失敗を数える処理（今の `_tick_waits`・`_fail` と、足す `_deliveries`・`_after_deliver`）。`run.py` の、状態を読み直してから書く耐久ステップ（今の `write_report`・`withdraw_report` と、足す `release_touches`・`order`、`deliver.py` の `record_delivered`・`close_delivered`）。`plan/cli.py` の、サブコマンドの終わりの結果 JSON の組み立て（`_cmd_run` と `_cmd_keep`） | 5 つの単位（返送の部品・返送の手・触る場所を外す・既定の順序・見守りプロセスの本体）が、今ある処理と同じ形の処理を別々に足すため |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 子を止めて同じ会話を続けたとき、開いていた質問の扱いが実機で確かめられていない | Task 4 の最初に確かめる。続けられなければ、返送を起動し直しだけにする。Task 6 の耐久ステップは、ラッパーへ渡せなければ起動し直しへ進む経路を持つので、分け方は変わらない |
| マージの記録を読む事象（Task 7）と、レーンの今の値を書く場所（Task 20）が決まっていない | それぞれのタスクの最初に確かめる。確かめた結果、設計書の触るファイルに無いファイルを変えるなら、その単位の Pull Request の本文に理由を書く |
| ほかの課題（#4295・#4050）の実装が `plan/run.py`・`run_decide.py`・`lane/rules.py`・`progress.json`・`parallel.md` を変える | 先にマージされた側に合わせて直す。Task 8 は #4295 の知らせの形（`reorderable`）を読むので、その形が実装で変わっていれば合わせる |
| 21 個の単位のうち 11 個が `run.py`・`run_decide.py`・`plan/cli.py` のどれかを触り、直列に並ぶ | 単位の `after` で順を固定する。並列に流れる組は「並列と直列」の表にある。認証の変数の一覧（Task 12）と見守りプロセスの判断（Task 13）は、回答の記録から返送までの並びと依存を持たない |
| 並列の進行の番号（Task 14）が入ると、前のバージョンの耐久ワークフローの実行は回復しない | 入れ替えの手順（`ndf lanes stop` → 入れ替え → `ndf lanes start`）を Task 21 で `parallel.md` に書く。番号は、5 つの手を足し終えた後の単位で 1 回だけ上げる |
| レーンで質問の拒否を緩めないので、読み手役の記録を作れない質問を出し続けるレーンは進めなくなる | Task 17 が拒否の回数を数え、Task 19 が上限で止まりにして知らせる。Task 17 だけが入った状態では、今の静かな時間による止まりの判定に任せる |

## 切り戻し手順

- 単位ごとの Pull Request を revert すれば戻せる。計画のステートマシンは事象の追記だけで、スキーマの移行は無い
- 切り戻すときは、動いている計画を `ndf lanes stop` で区切りまで止めてから入れ替える。足した事象（`request_answered` など）を書いた計画を、この変更の前のバージョンが読めるかは確かめていない

## 完了の定義

- [ ] 受け入れ条件 4304:1〜8・12 をすべて満たし、条件ごとに検証手段と結果が対応している（9〜11 は設計承認ゲートで判定する）
- [ ] `standard` の検証の段階（`quality-gates`）を通している
