# #5185: cross-review で人の承認を待つ指摘を危険な操作の実行に当たるものに絞り、品質の指摘は修正担当が直す（実装計画）

受け入れ条件のハッシュ値: #5185=745501c11b53

## 関連リンク
- 要求仕様: [issue-5185-requirements.md](./issue-5185-requirements.md) 。受け入れ条件は番号で指す
- 元の課題: https://github.com/devbasex/ai-plugins/issues/5185
- 設計書: [issue-5185-design.md](./issue-5185-design.md)
- 詳細設計書: [issue-5185-design-detail.md](./issue-5185-design-detail.md)
- 同じスプリントの課題: [issue-5181-plan.md](./issue-5181-plan.md)（単位のレビューで人が回答したら先へ進む。この課題の変更の上に足す）
- モード: `standard`（不具合）。触るファイルが 4 を超え、新設する関数があるため、設計書・詳細設計書・実装計画のどれも省かない

## 修正対象

詳細設計書の「地図」と、設計書の「設計の結果」の触るファイル（テストと文書）から引き写した。関数の仕様は詳細設計書の該当する節にある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/contracts/data/review-criteria.json` | 基準 5 の文（`mvv_criterion`・`mvv.reviewer`）に書き分けの線引きと 4 つの例、見送り済みの再掲の文を足す。指摘の形（`mvv.shape`）に `redline_case` を足す。`code` の理由の文（`mvv.code_reason`）を置く |
| `plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py` | `redline_case_of`・`code_reason` と定数 `REDLINE_CASES`・`CASE_CODE` を新設する。`fixer_impact` が品質の番号を持つ行の修正担当への指示に、起票では閉じないことを添える |
| `plugins/ndf/src/ndf/domains/crossreview/finish_decide.py` | `Finding` に `noted` を足し、`_held` が品質の番号を持つ行の `filed` の見送りも人の判断を待つ指摘に数える |
| `plugins/ndf/src/ndf/domains/crossreview/journal.py` | `_classify` が報告を行へ統合して待つ番号と品質の番号に分ける。`_noted` を新設。`_unclassify`・`_merged_parking`・`_skip_is_void`・`_restore`・`enter`・`_raised_again`・`merge_marks`・`apply_fix`・`_revive` を変える。`skipped_texts` を `skipped_entries` に変え、番号と見送った時の head を返す |
| `plugins/ndf/src/ndf/domains/crossreview/reviewing.py` | 見送り済みの一覧を `_skipped_line`（新設）で番号と head つきの 1 行にし、`_skipped_file`（新設）で資料のディレクトリのファイルへ書く。`review_prompt` は本文を載せず、ファイルのパスだけを載せる |
| `plugins/ndf/src/ndf/domains/crossreview/fixer.py` | `_fix_record`・`take_fix`・`merge_fix` が、修正担当が読んだラウンドの head を `apply_fix` へ渡す |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | `_enter_raised` がラウンドの head を `enter` へ渡す |
| `plugins/ndf/src/ndf/domains/crossreview/verify_decide.py` | `_never_lowered` が品質の番号を持つ行も下げない |
| `plugins/ndf/src/ndf/domains/crossreview/leftover_decide.py` | `proceeds` が品質の番号を持つ行を範囲外の後回しにしない |
| `plugins/ndf/src/ndf/domains/crossreview/prior_decide.py` | `Carried` と `_marks_of` が隠しの欄の `redline_case`・`noted_redlines` を戻す |
| `plugins/ndf/src/ndf/domains/crossreview/report_decide.py` | `MARKS` に 2 つの欄を足し、`_finding_rows` が `code` の行に付いていた番号と理由の文を添える |
| `plugins/ndf/src/ndf/domains/records/mvv_decide.py` | 定数 `REVIEW_CASE`・`REVIEW_NOTED`・`REVIEW_CASES` を新設し、`plain_row` が品質の番号を持つ行を普通の行に数える。`defer_holds` が品質の番号を持つ行の `filed` も保留に数える。`review_entry` が記録に `noted_redlines` を写し、`_key_hold`・`_user_deferral`・`_plain_hold` がそれを読む。`_REVIEW_STATE` に `noted_redlines` を足す |
| `plugins/ndf/contracts/schemas/internal/mvv-validation.schema.json` | MVV 判定の記録の行に、省略できる欄 `noted_redlines` を足す |
| `plugins/ndf/src/ndf/domains/crossreview/raised_decide.py` | 変えない（詳細設計書の「地図」の注） |
| `plugins/ndf/skills/cross-review/SKILL.md`、`plugins/ndf/skills/cross-review/docs/01-state-and-review.md`・`02-fix-and-rotation.md`、`docs/specifications/cross-review-project-mvv.md` | MVV の表・指摘の記録・修正の説明を新しい分け方に合わせる |
| `plugins/ndf/tests/domains/crossreview/` の `test_crossreview_mvv.py`・`test_crossreview_report.py`・`test_crossreview_carry.py`・`test_crossreview_verify.py`・`test_crossreview_leftover.py`・`test_crossreview_run.py`、`plugins/ndf/tests/domains/records/test_mvv_review_holds.py` | 設計書の「テスト設計」の表と、詳細設計書の各節の「単体テストの観点」のとおりに足す |

## タスク分解

テストの観点は、設計書の「テスト設計」の表と、詳細設計書の各節の「単体テストの観点」にある。パスは `plugins/ndf/` からの相対で書く。

### Task 1: 番号の付いた指摘を書き分けで分け、品質の指摘を修正担当へ渡す
- **対象ファイル:**
  - `contracts/data/review-criteria.json`（`mvv.shape`・`mvv_criterion`・`mvv.reviewer` の線引きと例、`mvv.code_reason`）
  - `src/ndf/domains/crossreview/criteria_decide.py`
  - `src/ndf/domains/records/mvv_decide.py`
  - `contracts/schemas/internal/mvv-validation.schema.json`
  - `src/ndf/domains/crossreview/journal.py`（`_classify`・`_noted`・`_unclassify`・`_merged_parking`・`FindingJournal.findings`）
  - `src/ndf/domains/crossreview/finish_decide.py`（`Finding`・`_held`）
  - `src/ndf/domains/crossreview/verify_decide.py`
  - `src/ndf/domains/crossreview/leftover_decide.py`
  - `tests/domains/crossreview/test_crossreview_mvv.py`・`test_crossreview_verify.py`・`test_crossreview_leftover.py`、`tests/domains/records/test_mvv_review_holds.py`
- **変更内容:** 詳細設計書の「書き分けの読み取りと基準の文」と「行の分け方」の関数を作る。`_classify` は詳細設計書の「処理の手順」の表のとおり、行の今の値と今回の報告を到着の順によらず統合する。`plain_row` は、修正担当が人の判断を求めて見送った `code` の行を承認ゲートの保留として返す。`code` の行を `filed` で見送ったときも、`defer_holds` で保留に数え、`held_finding` の欠けと承認ゲートの保留に残す
- **満たす受け入れ条件:** 1、2、3、4、5、6、8、9
- **進め方:** 不具合なので、次の順に進める
  1. 再現のテストを置く。`C1`・`code` の指摘が `redline` の行になり、修正担当へ渡らない（今は落ちる）
  2. 条件 3・4・8・9 の今の振る舞いを縛るテストが通ることを確かめる
  3. 通す最小実装
  4. 整理

### Task 2: 見送った指摘の出し直しを書き分けと見送った時の head で判定し直す
- **対象ファイル:**
  - `contracts/data/review-criteria.json`（`mvv.reviewer` の再掲の文）
  - `src/ndf/domains/crossreview/journal.py`（`_skip_is_void`・`enter`・`_raised_again`・`apply_fix`・`_revive`・`skipped_texts` → `skipped_entries`、定数 `SKIPPED_HEAD`）
  - `src/ndf/domains/crossreview/fixer.py`（`_fix_record`・`take_fix`・`merge_fix`）
  - `src/ndf/domains/crossreview/drive.py`（`_enter_raised`）
  - `src/ndf/domains/crossreview/reviewing.py`（`review_prompt`・`_skipped_line`・`_skipped_file`）
  - `tests/domains/crossreview/test_crossreview_mvv.py`・`test_crossreview_run.py`
- **変更内容:** 詳細設計書の「見送りの解き方と見送り済みの一覧」の関数を変える。`_skip_is_void` は同じ節の判定表のとおりにする。人の `keep` の回答で見送った行（`answered` を持つ行）は偽を返す枝を置く（欄を作るのは #5181）。`skipped_texts` の呼び手を `skipped_entries` へ移す
- **満たす受け入れ条件:** 1、2
- **進め方:** 失敗するテスト（同じ head・同じ番号の `code` の出し直しで見送りが解けない、違う head で解ける）→ 通す最小実装 → 整理

### Task 3: 記録のコメントに付いていた番号と理由を載せ、次の実行へ引き継ぐ
- **対象ファイル:**
  - `src/ndf/domains/crossreview/report_decide.py`（`MARKS`・`_finding_rows`、定数 `REDLINE_CASE`・`NOTED`）
  - `src/ndf/domains/crossreview/prior_decide.py`（`Carried`・`_marks_of`）
  - `src/ndf/domains/crossreview/journal.py`（`_restore`・`merge_marks`）
  - `tests/domains/crossreview/test_crossreview_report.py`・`test_crossreview_carry.py`
- **変更内容:** 詳細設計書の「引き継ぎと記録のコメント」の関数を変える。待つ番号を持っていた行は戻した後も待つ側に、`code` の行は戻した後も `code` の行にする
- **満たす受け入れ条件:** 7
- **進め方:** 失敗するテスト（記録のコメントの `code` の行に番号と理由の文が無い、記録のコメントから引き継ぐと待つ側に戻る）→ 通す最小実装 → 整理

### Task 4: cross-review の手順書と確定仕様を新しい分け方に合わせる
- **対象ファイル:**
  - `skills/cross-review/SKILL.md`（MVV の表）
  - `skills/cross-review/docs/01-state-and-review.md`
  - `skills/cross-review/docs/02-fix-and-rotation.md`（「修正」）
  - `docs/specifications/cross-review-project-mvv.md`（リポジトリの根の下）
- **変更内容:** 書き分けの 3 つの値、品質の指摘を修正担当へ渡すこと、見送り済みの再掲の条件、記録のコメントの番号と理由を、実装した振る舞いに合わせて書く
- **満たす受け入れ条件:** なし（設計書の「影響と危険」で直すと決めた箇所）
- **進め方:** 文書の変更なのでテスト駆動を適用しない。直した後に、記述が実装の振る舞いと合うかを読み比べる

## レビューの単位

<!-- ndf plan units render が単位のファイルから作る。手で書かない -->

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 書き分けによる指摘の分け方 | Task 1 | 5185:1・5185:2・5185:3・5185:4・5185:5・5185:6・5185:8・5185:9 | 460 | 1 | 無し | 1 |  |
| 見送りの解き方と見送り済みの一覧 | Task 2 | 5185:1・5185:2 | 340 | 2 | 書き分けによる指摘の分け方（_skip_is_void と skipped_entries が redline_case_of と行の noted_redlines を読み、review-criteria.json と test_crossreview_mvv.py を同じく触る） | 3 |  |
| 記録のコメントと引き継ぎ | Task 3 | 5185:7 | 250 | 2 | 書き分けによる指摘の分け方（report_decide と prior_decide が mvv_decide の REVIEW_CASE・REVIEW_NOTED と criteria_decide の code_reason を使い、_restore が _classify の code の枝を通す） | 4 |  |
| 指摘の分け方の手順書と確定仕様 | Task 4 | 無し | 120 | 3 | 見送りの解き方と見送り済みの一覧（見送り済みの一覧と再掲の記述を実装に合わせる）、記録のコメントと引き継ぎ（記録のコメントの番号と理由の記述を実装に合わせる） | 6 |  |

## 並列と直列

<!-- ndf plan units render が単位のファイルから作る。手で書かない -->

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 書き分けによる指摘の分け方 | 書き分けによる指摘の分け方: 無し | 無し |
| 2 | 見送りの解き方と見送り済みの一覧、記録のコメントと引き継ぎ | 見送りの解き方と見送り済みの一覧: 回答の記録（#5181）、保留の停止の記録（#5181）、区分の切り替え（#5181）、記録のコメントと引き継ぎ<br>記録のコメントと引き継ぎ: 回答の記録（#5181）、保留の停止の記録（#5181）、区分の切り替え（#5181）、回答の適用と出し直し（#5181）、見送りの解き方と見送り済みの一覧 | 書き分けによる指摘の分け方 → 見送りの解き方と見送り済みの一覧: _skip_is_void と skipped_entries が redline_case_of と行の noted_redlines を読み、review-criteria.json と test_crossreview_mvv.py を同じく触る<br>書き分けによる指摘の分け方 → 記録のコメントと引き継ぎ: report_decide と prior_decide が mvv_decide の REVIEW_CASE・REVIEW_NOTED と criteria_decide の code_reason を使い、_restore が _classify の code の枝を通す |
| 3 | 指摘の分け方の手順書と確定仕様 | 指摘の分け方の手順書と確定仕様: 回答の記録（#5181）、保留の停止の記録（#5181）、区分の切り替え（#5181）、回答の適用と出し直し（#5181） | 見送りの解き方と見送り済みの一覧 → 指摘の分け方の手順書と確定仕様: 見送り済みの一覧と再掲の記述を実装に合わせる<br>記録のコメントと引き継ぎ → 指摘の分け方の手順書と確定仕様: 記録のコメントの番号と理由の記述を実装に合わせる |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触る既存のファイルは 183〜984 行（最大は `drive.py` の 984 行、次が `journal.py` の 844 行）。`journal.py` は 4 タスクのうち 3 タスクが触るが、触る関数は Task 1（`_classify` ほか）・Task 2（`_skip_is_void` ほか）・Task 3（`_restore`・`merge_marks`）で分かれ、Task 2・3 は Task 1 の後に流れる。`review-criteria.json` と `test_crossreview_mvv.py` は Task 1・2 が触り、直列に流れる。触るファイルを覆うテストは 5〜55 件（`test_mvv_review_holds.py` 5 件・`test_crossreview_leftover.py` 55 件） |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `journal.py` の行の分け方（`_classify`）と、#5181 が足す回答の当て方（`apply_answers`・`_drop_answer`）が書く同じ欄（`redline`・`redline_items`・`noted_redlines`・重さの固定）。`report_decide.py`・`prior_decide.py` の隠しの欄の読み書き | この課題と #5181 の単位が、同じ行の欄を別々の関数で書き換えるため、単位をまたいで同じ形の処理が残りやすい |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `skipped_texts` の名前と戻り値の型を変えるので、呼び手を移し漏らすと相手役への指示が壊れる | Task 2 で `grep -rn "skipped_texts" plugins/ndf` が 0 件になることを確かめ、`test_crossreview_run.py` で相手役への指示の文に番号と head が載ることを縛る |
| 同じスプリントの #5181 が `journal.py`・`report_decide.py`・`prior_decide.py`・`review-criteria.json`・`reviewing.py` を触る | 単位のファイルで #5181 の単位を、この課題の単位の後に置く（[issue-5181-plan.md](./issue-5181-plan.md) の「レビューの単位」） |
| 相手役が書き分けを例どおりに書くかは、実際のレビューでしか分からない | 設計書の「未確認のまま残ること」のとおり、リリースの後に要求仕様の「リリース後の確認の計画」で確かめる |

## 完了の定義
- [ ] 受け入れ条件 1〜9 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] 受け入れ条件 6 は、リリースの後に要求仕様書の「リリース後の確認の計画」で実際の単位のレビューでも確かめる
- [ ] `standard` の検証の段階（詳細は `quality-gates`）を通す
