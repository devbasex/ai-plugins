# #5181: 単位のレビューで人の判断を待つ指摘に人が回答したら、打ち直しで回答どおりに先へ進む（実装計画）

受け入れ条件のハッシュ値: #5181=2e6a1effccf4

## 関連リンク
- 要求仕様: [issue-5181-requirements.md](./issue-5181-requirements.md) 。受け入れ条件は番号で指す
- 元の課題: https://github.com/devbasex/ai-plugins/issues/5181
- 設計書: [issue-5181-design.md](./issue-5181-design.md)
- 詳細設計書: [issue-5181-design-detail.md](./issue-5181-design-detail.md)
- 同じスプリントの課題: [issue-5185-plan.md](./issue-5185-plan.md)（人の承認を待つ指摘を危険な操作の実行に当たるものに絞る）。この課題の変更は、その変更の上に足す
- モード: `standard`（不具合）。公開インタフェースに触れ（サブコマンド `answer` を足す）、触るファイルが 4 を超えるため、設計書・詳細設計書・実装計画のどれも省かない

## 修正対象

詳細設計書の「地図」と、設計書の「設計の結果」の触るファイル（テストと文書）から引き写した。関数の仕様は詳細設計書の該当する節にある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/crossreview/answers.py`（新設） | 回答・保留の停止・区分の切り替えを状態ファイルの中身へ追記し、効く回答・開いた停止・今の区分・保留の結果を返せるか・出し直しで回答を引き継ぐかを決める。git・GitHub・状態ファイルのパスを読まない |
| `plugins/ndf/src/ndf/domains/crossreview/cli.py` | `cmd_answer`・`_record_stop` を新設し、`_run_locked`・`_run_config`・`_round_pool`・`HANDLERS`・冒頭の使い方の表を変える |
| `plugins/ndf/src/ndf/domains/crossreview/cli_args.py` | `_state_parsers` に `answer` を足し、`--round-pool` の説明に予約した末尾 `.h<数字>` を書く |
| `plugins/ndf/src/ndf/domains/crossreview/settings.py` | `RunConfig` に `stop_on_hold` を足す |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | `_held_start`・`_input_changed`・`_digest`・`_apply_answers`・`_mark_checked`・`_plan_of`・`_conditions` を新設し、`Outcome`・`_Run`・`_run_pool`・`_reusable`・`_drive_rounds`・`_round`・`_round_record`・`_round_ranges`・`_summary` を変える |
| `plugins/ndf/src/ndf/domains/crossreview/changes.py` | `input_digest`（比較基点から head までに変わったファイルの一覧の指紋）と `tree_diff`（回答の対象の head から今の head までの差分を git 1 回で作る）を新設する |
| `plugins/ndf/src/ndf/domains/crossreview/journal.py` | `apply_answers`・`mark_checked`・`drop_unreadable`・`_drop_answer` を新設し、`_raised_again`・`enter`・`carry`・`findings`・`skipped_entries`・`apply_fix`・`_classify`・`_unclassify` を変える |
| `plugins/ndf/src/ndf/domains/crossreview/finish_decide.py` | `Finding` に `answered` を足し、`_held` を `held` に改名して回答した指摘を偽にする。`_finish`・`_held_gaps` がどの停止の理由でも保留の欠けを出す |
| `plugins/ndf/src/ndf/domains/crossreview/scope_decide.py` | `reuse_basis`・`held_reusable`・`review_conditions`・`same_conditions` を新設する |
| `plugins/ndf/src/ndf/domains/crossreview/verify_decide.py`・`leftover_decide.py` | `_never_lowered`・`proceeds` が、有効な `fix` の回答を持つ行を真にする |
| `plugins/ndf/src/ndf/domains/records/mvv_decide.py` | 行の欄の名前 `REVIEW_ANSWERED` を新設する |
| `plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py` | `fixer_answered`・`answer_shape` を新設する |
| `plugins/ndf/src/ndf/domains/crossreview/fixer.py` | `_fix_prompt` が `fix` の回答の添え書きを足す |
| `plugins/ndf/src/ndf/domains/crossreview/reviewing.py` | `_answered_diffs` を新設し、`answered_head` ごとの差分をラウンドの中で 1 回だけ作る（作れなかった head は回答を外す）。`_skipped_line` が `answered_head` と差分のファイルのパスを載せる。`review_prompt` が、`answered_head` の付いた指摘があれば承認済みの MVV の有無によらず `same_as_answered` の形と指示を載せる |
| `plugins/ndf/src/ndf/domains/crossreview/report_decide.py` | `_listed_findings`・`_open_item` が回答した行を終わり方によらず隠しの欄へ載せる。`_finding_rows` が回答した行の根拠に人の回答と日付を示す |
| `plugins/ndf/src/ndf/domains/crossreview/prior_decide.py` | `Carried`・`_recorded_one`・`_marks_of`・`carried` が終わり方と `answered` を戻す（スレッド付きの指摘を含む） |
| `plugins/ndf/contracts/data/review-criteria.json` | `answer.fixer`・`answer.reviewer`（`same_as_answered` の書き方の指示）・`answer.shape`（`same_as_answered` の形）を新設する。`mvv.shape`・`mvv.reviewer` には足さない（承認済みの MVV が無いと相手役へ渡らないため） |
| `plugins/ndf/src/ndf/domains/crossreview/rounds_decide.py` | `plan` の中の変更要求の回数の判定を `rejections_grew` に切り出す（詳細設計書の「地図」の注） |
| `plugins/ndf/skills/cross-review/SKILL.md`、`plugins/ndf/skills/cross-review/docs/02-fix-and-rotation.md`・`03-rounds-and-tests.md`、`docs/specifications/ndf-implement-stage-review-units.md`・`cross-review-round-pools.md` | サブコマンドの一覧・回答の記録・区分の切り替えを書く |
| `plugins/ndf/tests/domains/crossreview/test_crossreview_answer.py`（新設）、`plugins/ndf/tests/domains/crossreview/` の `test_crossreview_finish.py`・`test_crossreview_rounds.py`・`test_crossreview_report.py`・`test_crossreview_carry.py` | 設計書の「テスト設計」の表と、詳細設計書の各節の「単体テストの観点」のとおりに足す |

## タスク分解

テストの観点は、設計書の「テスト設計」の表と、詳細設計書の各節の「単体テストの観点」にある。パスは `plugins/ndf/` からの相対で書く。

### Task 1: 人の回答を `ndf cross-review answer` で記録する
- **対象ファイル:**
  - `src/ndf/domains/crossreview/answers.py`（新設。`Request`・`AnswerInvalid`・`parse_request`・`text_digest`・`basis_of`・`same_grounds`・`record`）
  - `src/ndf/domains/crossreview/finish_decide.py`（`_held` → `held` の改名だけ）
  - `src/ndf/domains/crossreview/cli.py`（`cmd_answer`・`HANDLERS`・冒頭の使い方の表）
  - `src/ndf/domains/crossreview/cli_args.py`
  - `src/ndf/domains/crossreview/journal.py`（読むだけ。`cmd_answer` が `FindingJournal.findings` で `Finding` を作る）
  - `tests/domains/crossreview/test_crossreview_answer.py`（新設）
- **変更内容:** 詳細設計書の「回答の記録」の関数を作る。`record` は同じ節の判定表のとおりにし、保留の停止が 0 件の状態ファイルでは `stop: legacy` を受ける。`actor` は結果 JSON に出さない
- **満たす受け入れ条件:** なし（不変条件 I1・I2 と設計書の「入出力のコントラクト」。受け入れ条件 2・3・5 は Task 4 で回答を当てて満たす）
- **進め方:** 不具合の再現は Task 2 以降のテストが持つ。このタスクは新しいサブコマンドなので、次の順に進める
  1. `answer` を打つと記録して `ok` を返すテスト（今は落ちる）
  2. 通す最小実装
  3. 異常系（設計書の「テスト設計」の I1・対象の照合・回答の識別子・秘密の扱い）
  4. 整理

### Task 2: 人の判断を待つ指摘で止まったことを記録し、どの停止の理由でも保留の欠けを出す
- **対象ファイル:**
  - `src/ndf/domains/crossreview/answers.py`（`stop_entry`・`add_stop`・`command_hint`）
  - `src/ndf/domains/crossreview/finish_decide.py`（`Finding`・`held`・`_held_gaps`・`_finish`）
  - `src/ndf/domains/crossreview/journal.py`（`findings`）
  - `src/ndf/domains/crossreview/changes.py`（`input_digest`）
  - `src/ndf/domains/crossreview/scope_decide.py`（`reuse_basis`・`review_conditions`）
  - `src/ndf/domains/crossreview/drive.py`（`Outcome`・`_summary`・`_conditions`）
  - `src/ndf/domains/crossreview/cli.py`（`_record_stop`・`_run_locked`）
  - `tests/domains/crossreview/test_crossreview_finish.py`・`test_crossreview_answer.py`
- **変更内容:** 詳細設計書の「保留の停止の記録と保留の欠け」の関数を作る。`_finish` は同じ節の「処理の手順」の表のとおり、`mvv_unresolved`・`no_extension_round` の結果にも `held_finding` の欠けを入れる
- **満たす受け入れ条件:** 4
- **進め方:** 不具合なので、最初に再現のテスト（人の判断を待つ指摘と MVV に反する未解決が同時に残ると `held_finding` の欠けが落ちる。今は落ちる）→ 通す最小実装 → 整理

### Task 3: 保留の後に変化があれば区分を切り替え、変化が無ければ前の保留の結果を返す
- **対象ファイル:**
  - `src/ndf/domains/crossreview/answers.py`（`effective`・`unapplied`・`open_stop`・`current_pool`・`switch`・`returnable`）
  - `src/ndf/domains/crossreview/settings.py`（`RunConfig`）
  - `src/ndf/domains/crossreview/cli.py`（`_run_config`・`_run_locked`・`_round_pool`）
  - `src/ndf/domains/crossreview/cli_args.py`（`--round-pool` の説明）
  - `src/ndf/domains/crossreview/scope_decide.py`（`held_reusable`・`same_conditions`）
  - `src/ndf/domains/crossreview/rounds_decide.py`（`rejections_grew`）
  - `src/ndf/domains/crossreview/drive.py`（`_plan_of`・`_held_start`・`_input_changed`・`_digest`・`_run_pool`・`_reusable`・`_drive_rounds`・`_round_ranges`・`_round_record` の `full_reread`）
  - `tests/domains/crossreview/test_crossreview_rounds.py`・`test_crossreview_answer.py`
- **変更内容:** 詳細設計書の「区分の切り替えと保留の結果の再利用」の関数を作る。`_held_start` は同じ節の判定表のとおりにし、`rounds_decide.py` は `rejections_grew` を切り出すだけにする
- **満たす受け入れ条件:** 1、6、7
- **進め方:** 不具合なので、次の順に進める
  1. 再現のテストを置く。PR https://github.com/devbasex/ai-plugins/pull/5158 の単位の履歴を写した状態ファイルで、打ち直しが `no_extension_round` で止まる（今は落ちる）
  2. 条件 6・7 の今の振る舞いを縛るテストが通ることを確かめる
  3. 通す最小実装
  4. 整理

### Task 4: ラウンドの始めに回答を指摘へ当て、出し直しで回答を引き継ぐか外す
- **対象ファイル:**
  - `contracts/data/review-criteria.json`（`answer.fixer`・`answer.reviewer`・`answer.shape`）
  - `src/ndf/domains/crossreview/answers.py`（`carries_over`）
  - `src/ndf/domains/crossreview/journal.py`（`apply_answers`・`mark_checked`・`drop_unreadable`・`_drop_answer`・`_classify`・`_unclassify`・`_raised_again`・`enter`・`skipped_entries`・`apply_fix`）
  - `src/ndf/domains/crossreview/changes.py`（`tree_diff`）
  - `src/ndf/domains/crossreview/verify_decide.py`（`_never_lowered`）・`leftover_decide.py`（`proceeds`）
  - `src/ndf/domains/records/mvv_decide.py`（`REVIEW_ANSWERED`）
  - `src/ndf/domains/crossreview/drive.py`（`_Run`・`_apply_answers`・`_mark_checked`・`_prepare_round`・`_round`・`_round_record`）
  - `src/ndf/domains/crossreview/criteria_decide.py`（`fixer_answered`・`answer_shape`）
  - `src/ndf/domains/crossreview/fixer.py`（`_fix_prompt`）
  - `src/ndf/domains/crossreview/reviewing.py`（`_skipped_line`・`review_prompt`・`_answered_diffs`・`Prepared`・`_full_request`）
  - `tests/domains/crossreview/test_crossreview_answer.py`
- **変更内容:** 詳細設計書の「回答の適用と出し直し」の関数を作る。`apply_answers` と `carries_over` は同じ節の「処理の手順」の 2 つの表のとおりにする。`fix` を当てた行は #5185 の `code` の行と同じ形にする
- **満たす受け入れ条件:** 2、3、5
- **進め方:** 失敗するテスト（`fix` の回答を記録した `redline` の指摘が次のレビューで修正担当へ渡らない。今は落ちる）→ 通す最小実装 → 出し直しの表（`keep`・`fix`、I4）のテスト → 整理

### Task 5: 回答した指摘を記録のコメントに残し、別の保存先の実行へ引き継ぐ
- **対象ファイル:**
  - `src/ndf/domains/crossreview/answers.py`（`valid_answered`）
  - `src/ndf/domains/crossreview/report_decide.py`（`_listed_findings`・`_open_item`・`_finding_rows`）
  - `src/ndf/domains/crossreview/prior_decide.py`（`Carried`・`_recorded_one`・`_marks_of`・`carried`）
  - `src/ndf/domains/crossreview/journal.py`（`carry`）
  - `tests/domains/crossreview/test_crossreview_report.py`・`test_crossreview_carry.py`
- **変更内容:** 詳細設計書の「引き継ぎ（記録のコメント）」の関数を変える。`basis` の無い `answered` は引き継がず、人の判断を待つ側に戻す
- **満たす受け入れ条件:** 3（記録のコメントに回答を根拠に見送ったことと回答の日付が載る）
- **進め方:** 失敗するテスト（`keep` で見送った行が記録のコメントの一覧に載らず、別の `--state-dir` の実行で人の判断を待つ側に戻る）→ 通す最小実装 → 整理

### Task 6: cross-review の手順書と確定仕様に回答の記録と区分の切り替えを書く
- **対象ファイル:**
  - `skills/cross-review/SKILL.md`（MVV の表とサブコマンドの一覧）
  - `skills/cross-review/docs/02-fix-and-rotation.md`
  - `skills/cross-review/docs/03-rounds-and-tests.md`（区分の説明）
  - `docs/specifications/ndf-implement-stage-review-units.md`（「人の判断を待つ指摘で止める（決定 14）」と「打ち直し」。リポジトリの根の下）
  - `docs/specifications/cross-review-round-pools.md`（「区分の名前の作り方」。リポジトリの根の下）
- **変更内容:** `answer` の打ち方、回答の当て方、保留の停止の後の区分の切り替え（`.h<番号>`）、変化の無い打ち直しで前の保留の結果を返すことを、実装した振る舞いに合わせて書く。レビューの起動を差し替えた設定（`workflow.launch.review`）での扱いを確定仕様に書く
- **満たす受け入れ条件:** なし（設計書の「影響と危険」で直すと決めた箇所）
- **進め方:** 文書の変更なのでテスト駆動を適用しない。書いた後に、`answer` の打ち方を手順書のとおりに打って結果を確かめ、記述が実装の振る舞いと合うかを読み比べる

## レビューの単位

<!-- ndf plan units render が単位のファイルから作る。手で書かない -->

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 回答の記録 | Task 1 | 無し | 480 | 2 | 書き分けによる指摘の分け方（#5185。answers.basis_of が保留の根拠に行の redline_case を写し、mvv_decide の欄の名前を読む） | 2 |  |
| 保留の停止の記録 | Task 2 | 5181:4 | 450 | 3 | 回答の記録（answers.py に停止の記録を足し、名前を変えた finish_decide.held に回答した指摘の扱いを足す） | 5 |  |
| 区分の切り替え | Task 3 | 5181:1・5181:6・5181:7 | 500 | 4 | 保留の停止の記録（_held_start が held_stops と Outcome の hold_basis を読み、cli.py の _run_locked を同じく触る） | 7 |  |
| 回答の適用と出し直し | Task 4 | 5181:2・5181:3・5181:5 | 520 | 5 | 区分の切り替え（_apply_answers が answers.unapplied を使い、切り替えた区分のラウンドで回答を当てる）、見送りの解き方と見送り済みの一覧（#5185。enter と _raised_again の head の引数、skipped_entries と reviewing._skipped_line の上に answered_head を足す） | 8 |  |
| 回答の引き継ぎと文書 | Task 5・6 | 5181:3 | 370 | 6 | 回答の適用と出し直し（記録のコメントに載せる行の answered の欄を回答の適用が作る）、記録のコメントと引き継ぎ（#5185。report_decide と prior_decide の隠しの欄の変更の上に欄を足す）、指摘の分け方の手順書と確定仕様（#5185。cross-review の SKILL.md と docs/02-fix-and-rotation.md を同じく直す） | 9 |  |

## 並列と直列

<!-- ndf plan units render が単位のファイルから作る。手で書かない -->

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 2 | 回答の記録 | 回答の記録: 見送りの解き方と見送り済みの一覧（#5185）、記録のコメントと引き継ぎ（#5185）、指摘の分け方の手順書と確定仕様（#5185） | 書き分けによる指摘の分け方（#5185） → 回答の記録: answers.basis_of が保留の根拠に行の redline_case を写し、mvv_decide の欄の名前を読む |
| 3 | 保留の停止の記録 | 保留の停止の記録: 見送りの解き方と見送り済みの一覧（#5185）、記録のコメントと引き継ぎ（#5185）、指摘の分け方の手順書と確定仕様（#5185） | 回答の記録 → 保留の停止の記録: answers.py に停止の記録を足し、名前を変えた finish_decide.held に回答した指摘の扱いを足す |
| 4 | 区分の切り替え | 区分の切り替え: 見送りの解き方と見送り済みの一覧（#5185）、記録のコメントと引き継ぎ（#5185）、指摘の分け方の手順書と確定仕様（#5185） | 保留の停止の記録 → 区分の切り替え: _held_start が held_stops と Outcome の hold_basis を読み、cli.py の _run_locked を同じく触る |
| 5 | 回答の適用と出し直し | 回答の適用と出し直し: 記録のコメントと引き継ぎ（#5185）、指摘の分け方の手順書と確定仕様（#5185） | 区分の切り替え → 回答の適用と出し直し: _apply_answers が answers.unapplied を使い、切り替えた区分のラウンドで回答を当てる<br>見送りの解き方と見送り済みの一覧（#5185） → 回答の適用と出し直し: enter と _raised_again の head の引数、skipped_entries と reviewing._skipped_line の上に answered_head を足す |
| 6 | 回答の引き継ぎと文書 | 回答の引き継ぎと文書: 無し | 回答の適用と出し直し → 回答の引き継ぎと文書: 記録のコメントに載せる行の answered の欄を回答の適用が作る<br>記録のコメントと引き継ぎ（#5185） → 回答の引き継ぎと文書: report_decide と prior_decide の隠しの欄の変更の上に欄を足す<br>指摘の分け方の手順書と確定仕様（#5185） → 回答の引き継ぎと文書: cross-review の SKILL.md と docs/02-fix-and-rotation.md を同じく直す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触る既存のファイルは 135〜984 行（最大は `drive.py` の 984 行、次が `cli.py` の 939 行・`changes.py` の 937 行・`journal.py` の 844 行）。6 タスクのうち `answers.py`（新設）を 5 タスク、`drive.py`・`cli.py`・`journal.py` をそれぞれ 3 タスクが触るが、どのタスクも直列に流れ、触る関数は詳細設計書の節ごとに分かれる。新しい判断は外部へ接続しない `answers.py` に集め、`drive.py`・`cli.py` には呼び出しだけを足す。触る既存のファイルを覆うテストは 15〜44 件（`test_crossreview_carry.py` 15 件・`test_crossreview_report.py` 44 件） |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `journal.py` の `apply_answers`・`_drop_answer` と #5185 の `_classify` が書く同じ欄（`redline`・`redline_items`・`noted_redlines`・重さの固定）。`report_decide.py`・`prior_decide.py` の隠しの欄の読み書き（#5185 の `redline_case`・`noted_redlines` とこの課題の `outcome`・`answered`）。`drive.py` の始めの区分の決定と前の結果の再利用（`_held_start`・`_reusable`・`rounds_decide.plan`） | 2 つの課題の単位が、同じ行の欄と同じ起動の判断を別々の関数で扱うため、単位をまたいで同じ形の分岐が残りやすい |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `drive.py`（984 行）の起動の流れの途中に区分の決定と回答の適用を足すので、既存の再開・再利用の振る舞いを壊しうる | Task 3 の最初に受け入れ条件 6・7 の今の振る舞いを縛るテストが通ることを確かめ、`test_crossreview_run.py`・`test_crossreview_rounds.py` を各タスクの後に通す |
| 状態ファイルに足す 4 つの並びが無い既存の状態ファイルで、読み方が崩れる | どの並びも無ければ 0 件として読むことを Task 1〜3 のテストで縛る。発端の PR https://github.com/devbasex/ai-plugins/pull/5158 の履歴を写した状態ファイルで `stop: legacy` の回答が通ることを Task 3 で確かめる |
| #5185 の変更（`redline_case`・`noted_redlines`・`skipped_head`・`skipped_entries`）の上に足すので、#5185 の単位より先に流すと前提の欄が無い | 単位のファイルで、この課題の単位を #5185 の単位の後に置く |
| 修正担当が「工程の外で直した」指摘を直したと返すか、相手役が `same_as_answered` を書き分けるかは、実際のレビューでしか分からない | 設計書の「未確認のまま残ること」のとおり、リリースの後に要求仕様の「リリース後の確認の計画」の条件 2・3 で確かめる |

## 完了の定義
- [ ] 受け入れ条件 1〜7 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] 受け入れ条件 2・3 は、リリースの後に要求仕様書の「リリース後の確認の計画」で実際の単位のレビューでも確かめる
- [ ] `standard` の検証の段階（詳細は `quality-gates`）を通す
