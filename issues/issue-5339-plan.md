# 中継の起動し直し: 新しい会話へ切り替えるのは文脈の量が上限以上のときだけにするの実装計画（#5339）

受け入れ条件のハッシュ値: #5339=66c304da5396

## 関連リンク

- 要求仕様: [issue-5339-requirements.md](./issue-5339-requirements.md)（受け入れ条件 1〜14）
- 設計書: [issue-5339-design.md](./issue-5339-design.md)、詳細設計書: [issue-5339-design-detail.md](./issue-5339-design-detail.md)
- モード: `standard`（中継のラッパー・hook・レーンの起動という既定で動く仕組みを変える機能追加で、公開の振る舞いが変わるため）

## 修正対象

ファイルと関数ごとの中身は、詳細設計書の「モジュールマップ」の表と、構成要素ごとの「関数の仕様」にある。ここでは、どのタスクがどのファイルを触るかだけを書く。設計の結果に挙がる `claude_args.py` と `progress/plan/keep.py` は、詳細設計書のとおり関数を変えないので載せない（`keep.py` のテスト `test_plan_keep.py` だけは、本数の判定に確認の予約が加わるので T15 で足す）。

| ファイル | 変える中身 | タスク |
| --- | --- | --- |
| `plugins/ndf/contracts/limits/relay.plugin-update.json`・`relay.resume-confirm.json`（新設）・`relay.handoff-index.json`（新設）・`plugins/ndf/contracts/schemas/limits.schema.json` | 更新の期限、確認の画面のマーカーと保存の期限、登録の片付けの件数 | T2・T13 |
| `plugins/ndf/src/ndf/domains/relay/context_thresholds.py`・`cli_context.py` | `over`・`session_transcript` の新設、`context resolve` が `tokens`・`over` を返す | T3 |
| `plugins/ndf/contracts/hooks/guards.json`・`plugins/ndf/src/ndf/domains/hooks/guards/relay_mark.py` | `ndf-resume` のブロックを `resume.json` へ書く | T4 |
| `plugins/ndf/src/ndf/domains/relay/signals.py` | `resume.json`（T4）、受理の環境変数（T9）、起動の記録の `reopen`（T10）、`launch_env`（T11）、`reopen.json`（T14） | T4・T9・T10・T11・T14 |
| `plugins/ndf/src/ndf/domains/relay/switch_decide.py` | 手 `reopen`・`fallback`・`confirm_pick`・`confirm_wait` と `Step.why` | T5 |
| `plugins/ndf/src/ndf/domains/relay/pending_input.py`（新設）・`cli.py` | 渡していない入力の保存と `pending show / drop` | T6 |
| `plugins/ndf/src/ndf/domains/relay/handoff_index.py`（新設）・`plugins/ndf/src/ndf/domains/records/cli.py`・`plugins/ndf/src/ndf/domains/records/handoff.py` | 引継ぎ文書の登録 | T7 |
| `plugins/ndf/src/ndf/domains/relay/plugin_update.py`・`wrapper_update.py` | 共有の結果と期限 | T8 |
| `plugins/ndf/src/ndf/domains/hooks/guards/turn.py`・`plugins/ndf/src/ndf/domains/relay/notice.py` | 受理の記録とバージョンの知らせ（T9）、`notice` の `reopen`（T10） | T9・T10 |
| `plugins/ndf/src/ndf/domains/relay/wrapper.py`・`wrapper_resume.py`（新設） | 開き直し（T10）、受け渡し（T11）、戻りと現在地の 1 行（T12）、確認の画面（T13）、最初の起動の経路（T14） | T10〜T14 |
| `plugins/ndf/src/ndf/domains/relay/wrapper_launch.py`・`wrapper_answer.py` | API キーの子の最初の入力、渡し済みを受理で決める | T11 |
| `plugins/ndf/src/ndf/domains/relay/hub.py`・`cli.py` | `restart`・`spawn` が直前の会話を開く | T14 |
| `plugins/ndf/src/ndf/progress/lane/launch.py`・`liveness.py`・`plugins/ndf/src/ndf/progress/plan/run.py`・`cli.py`・`cli_parser.py` | 続きの起動、`resume_confirm` の区分、確認の予約 | T15 |
| `plugins/ndf/skills/` と `docs/glossary` の文書 | 起動し直しの基準を 1 か所に置き、ほかはリンクにする | T16 |

## タスク分解

分け方と順番の理由: 変更の種類が機能追加なので、最初に今の振る舞いを退行テストで縛る（T1）。次に、ほかのタスクが読む部品を先に作る。設定の値（T2）、超過の判定（T3）、`ndf-resume` のブロック（T4）、判定の手（T5）、入力の保存（T6）、文書の登録（T7）、更新の共有（T8）、受理の記録（T9）である。これらはどれも単独でテストでき、ラッパーにつなぐ前に振る舞いを確かめられる。その後で、ラッパーの起動を経路ごとに積む。同じ会話の開き直し（T10）を最初にするのは、受け入れ条件 2 の中心の経路で、後の受け渡し（T11）・戻り（T12）・確認の画面（T13）がその上に乗るためである。戻りは受け渡しの移しを使うので T11 の後にする。ハブ（T14）とレーン（T15）は、ラッパーが `reopen.json` を読めるようになってから外側をつなぐ。基準の文書（T16）は、`metrics.over`・`metrics.reopen`・`ndf lanes confirm` などのコマンドの形が決まってから書く。文書を先に書くと、コマンドの形が実装で変わったときに直し直しになるためである。

### Task 1: 今の振る舞いを縛る退行テスト

- **対象ファイル:** `plugins/ndf/tests/domains/relay/test_relay_decide.py`、`plugins/ndf/tests/domains/relay/test_relay_wrapper_guard.py`
- **変更内容:** 回答待ちの質問があると起動し直さない、運用上限の引継ぎのリクエストが 1 回だけ出て `ndf-next` で切り替わる、停止シグナルファイルがあると次の claude を起動しない、の 3 つを今の判定とラッパーで縛る。要求仕様の「前提の確認」に挙がるテストで既に縛れている振る舞いは足さず、停止シグナルファイルのラッパー側の確かめなど足りない分だけを足す
- **満たす受け入れ条件:** 12・13・14（今の振る舞いの固定。新しい経路での確かめは T5・T10）
- **進め方:** 今のコードで通るテストを書く。後のタスクがこのテストを落とさないことで退行を見る

### Task 2: 中継の設定の値を置く

- **対象ファイル:** `plugins/ndf/contracts/limits/relay.plugin-update.json`、`plugins/ndf/contracts/limits/relay.resume-confirm.json`、`plugins/ndf/contracts/limits/relay.handoff-index.json`、`plugins/ndf/contracts/schemas/limits.schema.json`
- **変更内容:** `fresh_seconds`・`recover_seconds`・`appear_seconds`・`pending_days`・`sweep_count` と、確認の画面のマーカー（空）を置き、スキーマに形を足す。値は詳細設計書の「内部のデータと定数」のとおり
- **満たす受け入れ条件:** 無し（T6・T7・T8・T13 が読む値）
- **進め方:** 設定を読む既存のテストが新しい設定ファイルの形を確かめる。新しいテストは、値を読む各タスクで書く

### Task 3: 文脈の量の超過を 1 つの関数で判定し、`context resolve` が返す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/context_thresholds.py`、`plugins/ndf/src/ndf/domains/relay/cli_context.py`、`plugins/ndf/tests/domains/relay/test_context_thresholds.py`
- **変更内容:** 詳細設計書の「`ndf relay context resolve`」のとおり
- **満たす受け入れ条件:** 3・4（判定の側。claude が読んで `ndf-next` を出すかは T16 の手順書）
- **進め方:** 判断開始の値ちょうど・1 少ない・読めないの 3 つで失敗するテスト → 実装 → 整理

### Task 4: `ndf-resume` のブロックを `resume.json` へ書く

- **対象ファイル:** `plugins/ndf/contracts/hooks/guards.json`、`plugins/ndf/src/ndf/domains/hooks/guards/relay_mark.py`、`plugins/ndf/src/ndf/domains/relay/signals.py`、`plugins/ndf/tests/domains/hooks/test_guards.py`
- **変更内容:** 詳細設計書の「relay-marker の hook」のとおり。`write_next` の書き方を内部の関数へ移して共有する
- **満たす受け入れ条件:** 2（ブロックの記録まで。開き直しは T10）
- **進め方:** `ndf-resume` だけ・両方・空のブロックで失敗するテスト → 実装 → 整理

### Task 5: ラッパーの判定に開き直し・戻り・確認の画面の手と `why` を足す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/switch_decide.py`、`plugins/ndf/tests/domains/relay/test_relay_decide.py`
- **変更内容:** 詳細設計書の「ラッパーの判定（`switch_decide`）」の分岐の表のとおり。質問・停止の守りを先頭のまま保つ
- **満たす受け入れ条件:** 12・13・14
- **進め方:** 分岐の表の太字の行ごとに失敗するテスト → 実装 → 整理。T1 の退行テストが通り続けることを確かめる

### Task 6: 渡していない入力の保存・移し・受理の記録と `pending show / drop`

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/pending_input.py`（新設）、`plugins/ndf/src/ndf/domains/relay/cli.py`、`plugins/ndf/tests/domains/relay/test_pending_input.py`（新設）、`plugins/ndf/tests/domains/relay/test_relay_cli.py`
- **変更内容:** 詳細設計書の「渡していない入力の保存」のうち `pending_input.py` の関数と `_pending`。ラッパーの側の関数（`_delivered` など）は T11
- **満たす受け入れ条件:** 無し（T9・T11・T12・T14 が使う部品。7・9 を支える）
- **進め方:** `merge` の表、移しの続きの表の 6 行、ロックの順、会話の ID の検証の順に失敗するテスト → 実装 → 整理

### Task 7: `handoff check` を通した引継ぎ文書を会話ごとに登録する

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/handoff_index.py`（新設）、`plugins/ndf/src/ndf/domains/records/cli.py`、`plugins/ndf/src/ndf/domains/records/handoff.py`、`plugins/ndf/tests/domains/relay/test_handoff_index.py`（新設）、`plugins/ndf/tests/domains/records/test_cli.py`
- **変更内容:** 詳細設計書の「引継ぎ文書の登録」のとおり
- **満たす受け入れ条件:** 無し（T12 が使う部品。8・9・10 を支える）
- **進め方:** 登録・照合・ラッパーの 1 行・片付けの順に失敗するテスト → 実装 → 整理

### Task 8: プラグインの更新の結果を共有し、復旧の起動に期限を置く

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/plugin_update.py`、`plugins/ndf/src/ndf/domains/relay/wrapper_update.py`、`plugins/ndf/tests/domains/relay/test_relay_plugin_update.py`、`plugins/ndf/tests/domains/relay/test_relay_wrapper_version.py`
- **変更内容:** 詳細設計書の「ラッパーの起動（プラグインの更新）」のとおり。どの手で更新を呼ぶか（`_relaunch`）は T10
- **満たす受け入れ条件:** 5（更新の側）
- **進め方:** 共有の結果・ロックの後の確かめ・期限の順に失敗するテスト → 実装 → 整理。時計・一覧・更新の手は差し替える

### Task 9: UserPromptSubmit の hook が入力の受理を記録し、バージョンの知らせを添える

- **対象ファイル:** `plugins/ndf/src/ndf/domains/hooks/guards/turn.py`、`plugins/ndf/src/ndf/domains/relay/notice.py`、`plugins/ndf/src/ndf/domains/relay/signals.py`、`plugins/ndf/tests/domains/hooks/test_guards.py`、`plugins/ndf/tests/domains/relay/test_notice.py`
- **変更内容:** 詳細設計書の「UserPromptSubmit の hook」と、`notice.save_version`・`take_version`。受理の環境変数の名前を `signals.py` に置く
- **満たす受け入れ条件:** 無し（T11 が受理で渡し済みを決める。9 を支える）
- **進め方:** 最初の入力・2 回目・書けないの順に失敗するテスト → 実装 → 整理

### Task 10: ラッパーが同じ会話を `--resume` で開き直す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/wrapper.py`、`plugins/ndf/src/ndf/domains/relay/wrapper_resume.py`（新設）、`plugins/ndf/src/ndf/domains/relay/signals.py`、`plugins/ndf/src/ndf/domains/relay/notice.py`、`plugins/ndf/src/ndf/domains/relay/cli.py`、`plugins/ndf/tests/domains/relay/test_relay_wrapper_resume.py`（新設）、`plugins/ndf/tests/domains/relay/test_relay_wrapper.py`、`plugins/ndf/tests/domains/relay/test_relay_wrapper_guard.py`、`plugins/ndf/tests/domains/relay/test_notice.py`、`plugins/ndf/tests/domains/relay/test_relay_cli.py`
- **変更内容:** 詳細設計書の「ラッパーの起動（開き直し・失敗からの戻り・ログ）」のうち、`_on_reopen`、`_state`・`_act` の振り分け、`_launch_choice`（`_cut_choice` の改名）、`_relaunch`・`_before_start` の更新と期限、`_start` の起動の行の 8 項目と `set_launch(…, reopen=True)`、`notice` の `metrics.reopen`
- **満たす受け入れ条件:** 2・5・6・11・12・14
- **進め方:** `resume.json` で同じ会話の ID を開く、各手で更新が呼ばれる、アカウントの判定だけで新しい会話を起動しない、起動の行の項目の順に失敗するテスト → 実装 → 整理

### Task 11: 入力を渡し終えたかを受理で決め、切り替え先へ保存を移す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/wrapper_resume.py`、`plugins/ndf/src/ndf/domains/relay/wrapper.py`、`plugins/ndf/src/ndf/domains/relay/wrapper_launch.py`、`plugins/ndf/src/ndf/domains/relay/wrapper_answer.py`、`plugins/ndf/src/ndf/domains/relay/signals.py`、`plugins/ndf/tests/domains/relay/test_relay_wrapper_resume.py`、`plugins/ndf/tests/domains/relay/test_relay_wrapper_question.py`、`plugins/ndf/tests/domains/relay/test_relay_wrapper_version.py`
- **変更内容:** `_delivered`・`_settle_delivered`・`_carry_to`・`_version_notice`、`_on_switch` の移し、`_start` の受理の環境変数、`_try` の API キーの子、`_on_answer`・`_note_answer` の渡し済みの決め方
- **入力欄の判定との関係:** 保留した入力を端末へ送る経路（`_try` の `held`、`_first_payout`）は、見回りごとに入力欄の判定（`_prompt_ready`）を呼び、真を返した時点で `mark_typed` を書いてから送る。判定の本体（画面の復元と入力欄のマーカーの照合）は T13 で作る。T11 では `_prompt_ready` の呼び出しのエントリポイントだけを置き、本体はこれまでの描画が止まるまでの待ち（`TYPE_QUIET`）だけで真を返す形にし、テストでは差し替える。T13 の本体に替わるまで、スプリントブランチからリリースしない（スプリントは全単位をマージしてからリリースする）
- **満たす受け入れ条件:** 無し（T12 の戻りが使う。9 を支える）
- **進め方:** 設計書の「入力の受理」「切り替え先への移し」「打ち直しで 2 回送らない」の行ごとに失敗するテスト → 実装 → 整理

### Task 12: `--resume` の失敗から引継ぎ文書の再開コマンドで戻り、起動し直す前に現在地の 1 行を書く

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/wrapper_resume.py`、`plugins/ndf/src/ndf/domains/relay/wrapper.py`、`plugins/ndf/tests/domains/relay/test_relay_wrapper_resume.py`、`plugins/ndf/tests/domains/relay/test_relay_wrapper.py`
- **変更内容:** `_resume_failed`・`_on_fallback`・`_write_handoff_line`、`_on_resume`・`_on_handover` から 1 行を書く呼び出し
- **満たす受け入れ条件:** 8・9・10
- **進め方:** 4 つの条件の真偽、戻りの入力の順、登録が無いときの 1 行、現在地の行が 1 つになるの順に失敗するテスト → 実装 → 整理

### Task 13: 再開の確認の画面を見分け、起動の目的で自動で選ぶか確認待ちにする

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/wrapper_resume.py`、`plugins/ndf/src/ndf/domains/relay/wrapper.py`、`plugins/ndf/src/ndf/domains/relay/screen_view.py`（新設）、`plugins/ndf/src/ndf/domains/relay/account_share.py`（新設）、`plugins/ndf/src/ndf/domains/relay/cli_account.py`、`plugins/ndf/src/ndf/domains/hooks/guards/approval_record.py`（新設）、`plugins/ndf/contracts/hooks/guards.json`、`plugins/ndf/contracts/limits/relay.resume-confirm.json`、`plugins/ndf/contracts/schemas/limits.schema.json`、`plugins/ndf/pyproject.toml`・`plugins/ndf/uv.lock`・`uv.lock`（端末のエミュレーターにライブラリを採るときだけ）、`plugins/ndf/tests/domains/relay/test_relay_wrapper_resume.py`、`plugins/ndf/tests/domains/relay/test_screen_view.py`（新設）、`plugins/ndf/tests/domains/relay/test_account_share.py`（新設）、`plugins/ndf/tests/domains/hooks/test_approval_record.py`（新設）
- **変更内容:** `_launch_purpose`・`_confirm_seen`・`_on_confirm_pick`・`_on_confirm_wait`・`_confirm_stuck`、`relay.resume-confirm` の画面ごとの設定（画面の見出しのマーカー・選択中の行のマーカー・選択肢ごとの画面のキー列と確かめる文字・自動で選ぶ目的と選択肢・`step_seconds`・`prompt_marks`）と、その形の schema。PTY の出力から今の画面を復元する `ScreenView`（`screen_view.py`）と、入力欄の判定 `_prompt_ready` の本体（詳細設計書「入力欄の判定」）。T11 が置いた呼び出しのエントリポイントをこの本体に替え、保留した入力はすべて通常の入力欄と判定してから送る。端末のエミュレーターは、着手の前に `pyte` と自作の最小の解釈を比べて決め、ライブラリを採れば `plugins/ndf/pyproject.toml` の `dependencies` に版を固定して足し、`plugins/ndf/uv.lock` と `uv.lock` を更新する。利用者のキーを受けたら自動の選択をやめる `_pump` の変更。履歴の共有の同意の記録（`account_share.py`。本人識別子での照合・対話式と非対話式の承認・承認の要求と組ごとの版の照合・打ち直しで同じ結果を返すこと・履歴を正本にした版と有効な同意の導出・要求の片付け・ロックの順と中の処理の分け方・確定の Enter との直列化）、会話の持ち主と移しの途中の記録、人の回答を承認の記録に残す hook（`approval_record.py`。既存の `launch-answer` と同じ形で `ndf.adapters.launch_records` を使い、コマンドが作った質問のハッシュと会話の ID で照合する。`ndf lanes confirm` の 1 回目と 2 回目も使う）と `ndf relay account share`（`cli_account.py`）。新しい会話の持ち主を記録する `_start` の変更。別アカウントの確認の設定は実測済み（設計書の PRD7）の値を入れる。長い会話の確認は、着手の前に擬似端末で実測し、マーカーが決まれば設定に入れ、決まらなければ空のまま出す（設計書「未確認のまま残ること」）。着手の前に、同じ擬似端末で「Copy to … and continue」の後に会話の ID が替わるかと、記録した出力を `ScreenView` に流して見出し・選択肢・選択中の行（`❯`）を読めるかを確かめ、替わるか読めなければ実装の前に設計へ戻す。直前のセグメントのアカウントをハブから受け取る部分（`_last_segment`）は T14
- **満たす受け入れ条件:** 無し（6・7 を支える。確認待ちの後の起動は T14・T15）
- **進め方:** `ScreenView` の復元、`_prompt_ready` の判定（詳細設計書の単体テストの観点の「入力欄の判定」と「`_prompt_ready`」）、`account_share` の同意、設計書のテスト設計の「別アカウントの確認」の (1)〜(7)、「確認の画面」の (1)〜(5)、「確認の選択と予約」のうちラッパーの側の順に失敗するテスト → 実装 → 整理。子・画面・時計・登録簿は差し替える

### Task 14: `ndf relay restart`・`spawn` が直前の会話を開く

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/hub.py`、`plugins/ndf/src/ndf/domains/relay/cli.py`、`plugins/ndf/src/ndf/domains/relay/signals.py`、`plugins/ndf/src/ndf/domains/relay/wrapper.py`、`plugins/ndf/src/ndf/domains/relay/wrapper_resume.py`、`plugins/ndf/tests/domains/relay/test_relay_hub.py`、`plugins/ndf/tests/domains/relay/test_relay_cli.py`、`plugins/ndf/tests/domains/relay/test_relay_wrapper_resume.py`
- **変更内容:** 詳細設計書の「リレーハブ（`restart`・`spawn`）」と、ラッパーの `_first_start`・`_first_route`。`_last_segment` は直前のセグメントのアカウントも読み、ラッパーの最初のセグメントの起動の目的（`_launch_purpose`）に渡す
- **満たす受け入れ条件:** 7（中継の側）
- **進め方:** `_first_route` の判定表の各行、`--confirm-choice` の照合の順に失敗するテスト → 実装 → 整理

### Task 15: レーンの続きの起動で直前の会話を開き、確認の予約を空いたスロットで起動する

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/launch.py`、`plugins/ndf/src/ndf/progress/lane/liveness.py`、`plugins/ndf/src/ndf/progress/plan/run.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/plan/cli_parser.py`、`plugins/ndf/tests/progress/test_lane_launch.py`、`plugins/ndf/tests/progress/test_lane_liveness.py`、`plugins/ndf/tests/progress/test_plan_run.py`、`plugins/ndf/tests/progress/test_plan_run_relaunch.py`、`plugins/ndf/tests/progress/test_plan_keep.py`、`plugins/ndf/tests/progress/test_plan_confirm.py`（新設）
- **変更内容:** 詳細設計書の「レーンの起動（`progress/`）」のとおり。`test_plan_keep.py` は、確認の予約が本数の上限の判定に加わっても今の本数の判定が変わらないことを確かめるために足す（`keep.py` は変えない）
- **満たす受け入れ条件:** 7
- **進め方:** 続きの起動の引数、`resume_confirm` の区分、予約の起動と取り消しの順に失敗するテスト → 実装 → 整理

### Task 16: 起動し直しの基準を `context-window.md` の 1 か所に書き、手順書と用語集をそろえる

- **対象ファイル:** `plugins/ndf/skills/development-workflow/references/context-window.md`、`plugins/ndf/skills/restart/SKILL.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/skills/development-workflow/references/handoff.md`・`relay.md`・`relay-accounts.md`・`relay-background.md`・`parallel.md`・`waiting.md`・`asking.md`・`glossary.md`、`docs/glossary.md`、`docs/glossary/glossary.json`、`docs/glossary/ndf-relay.md`、`docs/glossary/ndf-context.md`
- **変更内容:** 詳細設計書の「基準の文書と restart の Skill」の表のとおり
- **満たす受け入れ条件:** 1・2・3・4（claude が手順書どおりに `ndf-resume` か `ndf-next` を出す側）
- **進め方:** `.md` の文言を照合するテストは書かない。受け入れ条件 1 は 6 つの文書がリンクし本文をコピーしていないことを読んで確かめる。`python3 scripts/check-skill-frontmatter.py` と用語集の検査を通す

## レビューの単位

分け方の理由: 見込みの差分が合わせて約 6,500 行で上限の 1,000 行を超えるので、詳細設計書の構成要素ごとに分け、依存の向き（設定と部品 → ラッパーへのつなぎ込み → ハブとレーン → 手順書）に並べた。部品の単位（判定の手・入力の保存・文書の登録・プラグインの更新・受理の記録）はラッパーに触れずに単独でテストできる。触るファイルが重ならないものは並列に流し、ほかの部品の関数を使うもの（文書の登録・受理の記録）だけをその後に置いた。ラッパーの単位（開き直し・受け渡し・戻り・確認の画面・ハブ）は同じ `wrapper_resume.py` と `wrapper.py` を触るので直列にした。

次の 8 つの単位は、見込みが目安の 400 行を超える（`render` の警告 W1）。どれも上限の 1,000 行の内にあり、分けると単独で読めなくなるので 1 つの単位のままにした。

| 単位 | 見込み | 分けない理由 |
| --- | --- | --- |
| 渡していない入力の保存 | 750 行 | 移し・重なり・ロックの順・片付けの規則が 1 つのモジュールの中で互いを前提にし、一部だけでは移しの続きの表を確かめられない |
| レーンの起動 | 650 行 | 続きの起動と確認の予約が同じ `run.py` の 1 回の判定の中で順を持つ |
| 入力の受け渡し | 600 行 | 受理の記録・渡し済みの判定・移しがそろって初めて「2 回送らない」を確かめられる |
| 同じ会話の開き直し | 550 行 | 更新とアカウントの判定を、開き直しの経路と一緒に確かめる |
| 再開の確認の画面 | 950 行 | 起動の目的・履歴の共有の同意と承認の記録・2 画面の確認の画面の進め方・復元した画面での確かめ・入力欄の判定・抜けられないときの終わり方が同じ見回りの中で順を持ち、どれか 1 つだけでは選んでよいか・送ってよいかを確かめられない |
| 失敗からの戻り | 500 行 | 戻りの入力の順（再開コマンド → 現在地の 1 文 → 渡すはずだった入力）に、現在地の 1 行の書き込みが含まれる |
| 引継ぎ文書の登録 | 450 行 | 登録・照合・ラッパーの 1 行が同じ文書ごとのロックを使う |
| 直前の会話を開くハブ | 450 行 | ハブが書く `reopen.json` と、ラッパーがそれを読む `_first_route` を一緒に確かめる |

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に必要な単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 退行テストと設定 | Task 1・2 | 5339:12・5339:13・5339:14 | 140 | 1 | 無し | 1 |  |
| 超過の判定と再開のブロック | Task 3・4 | 5339:2・5339:3・5339:4 | 300 | 1 | 無し | 2 |  |
| 判定の手 | Task 5 | 5339:12・5339:13・5339:14 | 220 | 2 | 退行テストと設定（同じ test_relay_decide.py を触り、判定を変える前に今の振る舞いを退行テストで縛る） | 3 |  |
| 渡していない入力の保存 | Task 6 | 無し | 750 | 2 | 退行テストと設定（保存の期限 pending_days を relay.resume-confirm.json から読む） | 4 |  |
| 引継ぎ文書の登録 | Task 7 | 無し | 450 | 3 | 退行テストと設定（片付けの件数 sweep_count を relay.handoff-index.json から読む）、渡していない入力の保存（会話の ID の形の確かめに pending_input.valid_session_id を使う） | 6 |  |
| プラグインの更新 | Task 8 | 5339:5 | 350 | 2 | 退行テストと設定（fresh_seconds・recover_seconds を relay.plugin-update.json から読む） | 5 |  |
| 受理の記録とバージョンの知らせ | Task 9 | 無し | 220 | 3 | 渡していない入力の保存（hook が pending_input.write_accepted で受理を書く）、超過の判定と再開のブロック（同じ signals.py と test_guards.py を触る） | 7 |  |
| 同じ会話の開き直し | Task 10 | 5339:2・5339:5・5339:6・5339:11・5339:12・5339:14 | 550 | 4 | 超過の判定と再開のブロック（ラッパーが resume.json と超過の判定 over を読む）、判定の手（ラッパーが手 reopen と Step.why を使う）、プラグインの更新（起動し直す前の更新に期限を渡す）、受理の記録とバージョンの知らせ（同じ signals.py と notice.py を触る）、退行テストと設定（同じ test_relay_wrapper_guard.py を触り、退行テストを先に置く） | 8 |  |
| 入力の受け渡し | Task 11 | 無し | 600 | 5 | 同じ会話の開き直し（wrapper_resume.py の ResumeSteps と起動の行の上に受理の確かめを足す） | 9 |  |
| 失敗からの戻り | Task 12 | 5339:8・5339:9・5339:10 | 500 | 6 | 入力の受け渡し（戻りで _carry_to と受理の確かめを使い、同じ wrapper_resume.py を触る）、引継ぎ文書の登録（戻りと現在地の 1 行で handoff_index の lookup・verify・write_wrapper_line を使う） | 10 |  |
| 再開の確認の画面 | Task 13 | 無し | 950 | 7 | 失敗からの戻り（同じ wrapper_resume.py と wrapper.py を触る） | 11 |  |
| 直前の会話を開くハブ | Task 14 | 5339:7 | 450 | 8 | 再開の確認の画面（_first_route が確認待ちの記録を開き、同じ wrapper_resume.py を触る） | 12 |  |
| レーンの起動 | Task 15 | 5339:7 | 650 | 9 | 直前の会話を開くハブ（レーンが ndf relay spawn --continue-conversation と restart --confirm-choice を打つ） | 13 |  |
| 基準の文書 | Task 16 | 5339:1・5339:2・5339:3・5339:4 | 350 | 10 | レーンの起動（手順書が ndf lanes confirm と pending show / drop を含む出来上がった振る舞いを書く） | 14 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 退行テストと設定、超過の判定と再開のブロック | 退行テストと設定: 超過の判定と再開のブロック<br>超過の判定と再開のブロック: 退行テストと設定、判定の手、渡していない入力の保存、引継ぎ文書の登録、プラグインの更新 | 無し |
| 2 | 判定の手、渡していない入力の保存、プラグインの更新 | 判定の手: 超過の判定と再開のブロック、渡していない入力の保存、引継ぎ文書の登録、プラグインの更新、受理の記録とバージョンの知らせ<br>渡していない入力の保存: 超過の判定と再開のブロック、判定の手、プラグインの更新<br>プラグインの更新: 超過の判定と再開のブロック、判定の手、渡していない入力の保存、引継ぎ文書の登録、受理の記録とバージョンの知らせ | 退行テストと設定 → 判定の手: 同じ test_relay_decide.py を触り、判定を変える前に今の振る舞いを退行テストで縛る<br>退行テストと設定 → 渡していない入力の保存: 保存の期限 pending_days を relay.resume-confirm.json から読む<br>退行テストと設定 → プラグインの更新: fresh_seconds・recover_seconds を relay.plugin-update.json から読む |
| 3 | 引継ぎ文書の登録、受理の記録とバージョンの知らせ | 引継ぎ文書の登録: 超過の判定と再開のブロック、判定の手、プラグインの更新、受理の記録とバージョンの知らせ、同じ会話の開き直し、入力の受け渡し<br>受理の記録とバージョンの知らせ: 判定の手、引継ぎ文書の登録、プラグインの更新 | 退行テストと設定 → 引継ぎ文書の登録: 片付けの件数 sweep_count を relay.handoff-index.json から読む<br>渡していない入力の保存 → 引継ぎ文書の登録: 会話の ID の形の確かめに pending_input.valid_session_id を使う<br>渡していない入力の保存 → 受理の記録とバージョンの知らせ: hook が pending_input.write_accepted で受理を書く<br>超過の判定と再開のブロック → 受理の記録とバージョンの知らせ: 同じ signals.py と test_guards.py を触る |
| 4 | 同じ会話の開き直し | 同じ会話の開き直し: 引継ぎ文書の登録 | 超過の判定と再開のブロック → 同じ会話の開き直し: ラッパーが resume.json と超過の判定 over を読む<br>判定の手 → 同じ会話の開き直し: ラッパーが手 reopen と Step.why を使う<br>プラグインの更新 → 同じ会話の開き直し: 起動し直す前の更新に期限を渡す<br>受理の記録とバージョンの知らせ → 同じ会話の開き直し: 同じ signals.py と notice.py を触る<br>退行テストと設定 → 同じ会話の開き直し: 同じ test_relay_wrapper_guard.py を触り、退行テストを先に置く |
| 5 | 入力の受け渡し | 入力の受け渡し: 引継ぎ文書の登録 | 同じ会話の開き直し → 入力の受け渡し: wrapper_resume.py の ResumeSteps と起動の行の上に受理の確かめを足す |
| 6 | 失敗からの戻り | 失敗からの戻り: 無し | 入力の受け渡し → 失敗からの戻り: 戻りで _carry_to と受理の確かめを使い、同じ wrapper_resume.py を触る<br>引継ぎ文書の登録 → 失敗からの戻り: 戻りと現在地の 1 行で handoff_index の lookup・verify・write_wrapper_line を使う |
| 7 | 再開の確認の画面 | 再開の確認の画面: 無し | 失敗からの戻り → 再開の確認の画面: 同じ wrapper_resume.py と wrapper.py を触る |
| 8 | 直前の会話を開くハブ | 直前の会話を開くハブ: 無し | 再開の確認の画面 → 直前の会話を開くハブ: _first_route が確認待ちの記録を開き、同じ wrapper_resume.py を触る |
| 9 | レーンの起動 | レーンの起動: 無し | 直前の会話を開くハブ → レーンの起動: レーンが ndf relay spawn --continue-conversation と restart --confirm-choice を打つ |
| 10 | 基準の文書 | 基準の文書: 無し | レーンの起動 → 基準の文書: 手順書が ndf lanes confirm と pending show / drop を含む出来上がった振る舞いを書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | `wrapper.py` は 926 行で 16 タスク中 5 タスクが触るが、新しい処理は詳細設計どおり新設の `wrapper_resume.py` に置き、`wrapper.py` には振り分けと起動の行だけを足す。`wrapper.py` を覆うテストは `test_relay_wrapper*.py` の 14 ファイルに 281 件ある。`progress/plan/run.py`（941 行）は 1 タスクだけが触り、`test_plan_run*.py` に 222 件ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `wrapper_resume.py` と `wrapper.py` の境界、`signals.py`（885 行。5 タスクが触る）の置き場の分け方、`pending_input.locked` と `handoff_index.doc_lock` のロックの取り方の重なり | 複数の単位が同じファイルに少しずつ足すので、全単位をマージした後でまとめて見る。ロックの 2 つは別の単位で作るので、同じ形の処理が重なっていないかを単位をまたいで比べる |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 通常の入力欄のマーカー（`prompt_marks`）が実測で決まらない | T13 の着手の前に、確認の画面のマーカーと同じ擬似端末で確かめる。通常の入力欄のときだけ出て、確認の画面では出ない文字が決まらなければ、保存した入力を安全に送れないので、実装の前に設計へ戻す（詳細設計書「入力欄の判定」）。起動の引数で渡す代わりの経路は作らない |
| 長い会話の確認のマーカーが実測で決まらない | T13 の着手の前に擬似端末で確かめる。決まらなければマーカーを空のまま出し、長い会話の確認の扱いを入れない（詳細設計書「再開の確認の画面」）。別アカウントの確認のマーカーは実測済み（設計書の PRD7）なので、このリスクに当たらない。空で出すと、確認の画面が出る環境（実測で画面が出た条件。時間を置いた長い会話の `--resume` など）では、止まったレーンの再開は次のように止まる（作業は失われない）。保存した入力を渡す起動は、入力欄のマーカーが出ないまま期限を過ぎ、`screen_unrecognized` で止まって起動し直さない。保存した入力の無い起動は、これまでの無応答として起動し直しを繰り返し、再起動ループの検出で止まる。この環境では受け入れ条件 7 を満たしたとはしない。下の「完了の定義」の扱いに従う |
| 別アカウントの確認で「Copy to … and continue」を選ぶと会話の ID が替わる | T13 の着手の前に擬似端末で確かめる。替わるなら、引継ぎ文書の登録・渡していない入力の保存・ラッパーの状態が元の ID を指したままになるので、実装の前に設計へ戻す（設計書「未確認のまま残ること」） |
| 子の UserPromptSubmit の hook が、引数で渡した最初の入力か端末へ送った入力のどちらかで動かない | T9 の着手の前に同じ擬似端末で確かめる。動かない経路があれば受理を確かめられないので、実装の前に設計へ戻す（設計書「未確認のまま残ること」） |
| ラッパーの単位が直列に 5 つ並び、後ろの単位ほど待つ | 部品の単位（判定・保存・登録・更新・受理）を先に並列で流し、ラッパーの単位の待ちの間に終える |

## 完了の定義

- [ ] 受け入れ条件 1〜14 をすべて満たし、条件ごとに確かめ方と結果が対応している。ただし、長い会話の確認のマーカーを空で出した場合、受け入れ条件 7 は「確認の画面が出ない環境で満たした」と書き、満たしたとは扱わない。あわせて、画面が出る環境の条件と、その環境で残る動作（保存した入力を渡す起動は `screen_unrecognized` で止まり、それ以外の起動は再起動ループの検出で止まる）を実装の PR に書く。この条件を残したままマージしてよいかは、本番へ出す承認（承認ゲート 2）で人が判断する
- [ ] 単位ごとに範囲のテストが通り、`standard` の確かめの段階（`quality-gates`）を通している
- [ ] 実装の後、単位のファイルの `units[].actual_lines` に実際の行数を書き足している
