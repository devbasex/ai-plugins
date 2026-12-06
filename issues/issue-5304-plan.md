# cross-review の修正担当: 承認済みの設計の範囲で直し、静的解析を通した HEAD で終えるための実装計画（#5304）

受け入れ条件のハッシュ値: #5304=ad800a155c00

## 関連リンク

- 要求仕様: [issue-5304-requirements.md](./issue-5304-requirements.md)
- 設計書: [issue-5304-design.md](./issue-5304-design.md)。詳細設計書: [issue-5304-design-detail.md](./issue-5304-design-detail.md)
- モード: `standard`（スプリントの判定のまま。公開インタフェースが互換ありで変わり、新設する関数が 2 つ以上ある）

## 修正対象

詳細設計書の「モジュールマップ」の表と「契約・設定・手順書」の表を、そのまま対象にする。ファイルと関数の名前は各タスクの「対象ファイル」に書き、変える中身は詳細設計書の構成要素ごとの「関数の仕様」を正とする。表に無いファイルは、テストのファイルだけを足した（理由は各タスクの「変更内容」）。

## タスク分解

分け方と順番の理由: 変更の種類は機能追加なので、最初に「これまでどおり」と決めた受け入れ条件 20〜22 を退行テストで縛り、その後で修正担当への指示を組み直す。指示の文の本文と脅威の範囲の設定（T2）を先に置くのは、修正の入力（T3）・設計の不足の取り込み（T6）の両方がそこから文を読むためである。依存の向きは、詳細設計書の「依存の向き」どおりである。部品（`fix_brief`・`round_lint`・文の本文）を作ってから、使う側（`drive`・`cli`・承認ゲート・工程の起動）を切り替え、最後に手順書をそろえる。静的解析の部品（T8）と、修正担当の上限と会話の記録（T5）は、ほかのタスクの作るものを使わないので、先頭から並列に進められる。

### Task 1: 今の振る舞いを退行テストで縛る

- **対象ファイル:** `plugins/ndf/tests/domains/crossreview/test_crossreview_round_tests.py`・`plugins/ndf/tests/domains/crossreview/test_crossreview_documents.py`
- **変更内容:** 次の 3 つを今のテストで縛れているかを確かめ、足りない分を足す。CI だけでテストを実行する設定（`test.ci.only: true`）でもラウンドの中で関連するテストを実行すること。文書を変える PR で、文書の書き方の基準が修正担当への指示に入ること（#4285 の受け入れ条件 7・11 も同じテストで守る）。設計の PR で、修正担当が設計書と要求仕様書を直せること。テストのファイルだけを触るのは、修正の入力の組み直し（T3）と静的解析の追加（T9）がこの 3 つを壊さないことを先に固めるためである
- **満たす受け入れ条件:** 5304:20・5304:21・5304:22
- **進め方:** 今のコードで通るテストを書く（退行テストなので最初から通る）。通らなければ今の振る舞いが要求と違うので、実装へ進まずに報告する

### Task 2: 指示の文の本文と脅威の範囲の設定を 1 か所に置く

- **対象ファイル:** `plugins/ndf/contracts/data/review-criteria.json`・`plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py`（`fixer_scope`・`reviewer_scope`・`design_gap_howto`・`threat_scope_of`）・`plugins/ndf/src/ndf/domains/crossreview/settings.py`（`read_settings`・`ReviewSettings`・`RunConfig`）・`plugins/ndf/contracts/schemas/ndf-settings/review.schema.json`・`.ndf/review.json`・`plugins/ndf/tests/domains/crossreview/test_crossreview_criteria.py`
- **変更内容:** 詳細設計書の「設定と引数」のうち、文の本文の表と `threat_scope` の読み込み・検証の部分（決定 4・5・6）。`.ndf/review.json` へこのリポジトリの脅威の範囲を足す変更も含む
- **満たす受け入れ条件:** 無し（指示へ入るのは T3。ここは T3・T6 が読む部品）
- **進め方:** 失敗するテスト（文の本文が返る・信頼できない置き方の設定を採らない）→ 通す最小の実装 → 整理

### Task 3: 修正の入力を組み、修正担当と相手役の指示へ入れる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/fix_brief.py`（新設）・`plugins/ndf/src/ndf/domains/crossreview/fixer.py`（`_fix_prompt`）・`plugins/ndf/src/ndf/domains/crossreview/reviewing.py`（`review_prompt`）・`plugins/ndf/src/ndf/domains/crossreview/drive.py`（`_Run` の欄 `brief`）・`plugins/ndf/tests/domains/crossreview/test_crossreview_fix_brief.py`（新設）・`plugins/ndf/tests/domains/crossreview/test_crossreview_review.py`
- **変更内容:** 詳細設計書の「修正の入力」と「相手役への指示」（決定 1・2・3・5）。`find_docs` の範囲の確かめと承認済みの確かめ、`BriefInput` から指示の行を組むところまでを確かめる。`_fix_prompt` と `review_prompt` が読む `run.brief` は、このタスクで `_Run` の欄として足し、空の `BriefInput()` で初期化する。Task 3 だけをマージした時点でも、既定のレビューの起動が指示を組めるようにするためである（空の入力では、設計文書・範囲・脅威の見出しが出ず、直してよい範囲の文だけが入る）。`run` の引数から `BriefInput` を作って `run.brief` に入れる経路は Task 4
- **満たす受け入れ条件:** 5304:5・5304:6（条件 1〜4 は、`run` の引数が指示へ届くことを Task 4 で確かめて満たす）
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 4: run に修正の入力の引数を足し、brief で同じ入力を出す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/cli_args.py`（`_run_parser`・`_brief_parser`）・`plugins/ndf/src/ndf/domains/crossreview/cli.py`（`_brief_input`・`cmd_brief`・`_run_config`）・`plugins/ndf/src/ndf/domains/crossreview/settings.py`（`outside_checkout`）・`plugins/ndf/src/ndf/domains/crossreview/drive.py`（`_start` の同期の後の `find_docs`）・`plugins/ndf/contracts/schemas/io/cross-review.args.schema.json`・`plugins/ndf/tests/domains/crossreview/test_crossreview_fix_brief.py`・`plugins/ndf/tests/domains/crossreview/test_crossreview_run.py`
- **変更内容:** 詳細設計書の「設定と引数」のうち、`run` の 4 つの引数と `brief` の部分（決定 2・3・11、不変条件 I1）。`run` が同期の後に設計文書を探して `run.brief` を作る経路、`brief` のマージ先（`--base` か PR のマージ先）、`--lint-log-dir` の境界の確かめを含む
- **満たす受け入れ条件:** 5304:1・5304:2・5304:3・5304:4（`run` に `--issue`・`--design-doc`・`--scope-file` を渡し、相手役と修正担当の指示まで届くことを `run` の入口から確かめる）
- **進め方:** 失敗するテスト（`run` の引数が両方の指示に入る、`brief` の出力と修正担当への指示の修正の入力の部分が一致する）→ 通す最小の実装 → 整理

### Task 5: 修正担当の上限を修正の工程の値にし、会話を状態ファイルに残して続ける

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/fixer.py`（`_fixer_launch`・`_launch_fixer`・`_remember`・`run_fixer`）・`plugins/ndf/src/ndf/domains/crossreview/store.py`（`FIXER_SESSION`）・`plugins/ndf/src/ndf/domains/crossreview/resume_decide.py`（`choose`・`previous_of`・`record_of`）・`plugins/ndf/src/ndf/domains/crossreview/drive.py`（`_start`・`_tests_resume` を移す）・`plugins/ndf/src/ndf/domains/crossreview/drive_resume.py`（新設。`tests_resume`）・`plugins/ndf/contracts/limits/monitor.phase.fix.json`・`plugins/ndf/tests/domains/crossreview/test_crossreview_fixer_sessions.py`・`plugins/ndf/tests/domains/crossreview/test_crossreview_limits.py`
- **変更内容:** 詳細設計書の「修正担当の起動と会話の記録」（決定 8・10、不変条件 I4）。最初に、プレリファクタリングとして `drive._tests_resume` を振る舞いを変えずに `drive_resume.py` へ移し、今のテストが通ることを確かめてから `_start` を変える。`drive.py`（988 行）は構造検査の行数の上限（1000 行）まで 12 行しかなく、この課題で `drive.py` に処理を足す最初のタスクがここだからである
- **満たす受け入れ条件:** 5304:12・5304:16・5304:17・5304:18
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 6: 設計の不足の見送りを取り込み、例外を人に問う区分へ置き換え、結果 JSON に載せる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/mvv_decide.py`（`DEFER_DESIGN_GAP`・`DEFER_HUMAN`・`DEFERS`・`_SETTLED_DEFERS`・`review_entry`）・`plugins/ndf/contracts/schemas/internal/mvv-validation.schema.json`（記録の行の欄 `origin`・`hold_uid`・`protect`）・`plugins/ndf/src/ndf/domains/crossreview/journal.py`（`FindingJournal.apply_fix`・`FindingJournal._design_exception`）・`plugins/ndf/src/ndf/domains/crossreview/report_decide.py`（`design_gap_key`・`design_gaps_of`・`exception_holds_of`・`result_outputs`・`_finding_rows`・`_gap_cells`・`public_decision`）・`plugins/ndf/src/ndf/domains/crossreview/fixer.py`（`_defer_shape`・`_fix_prompt` の結果の形）・`plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py`（`fixer_block`）・`plugins/ndf/src/ndf/domains/crossreview/cli.py`（`_emit_verdict` が `result_outputs` へ `design_gaps`・`exception_holds` を渡す）・`plugins/ndf/src/ndf/domains/crossreview/threads.py`（`opening`・`closing` で設計の不足の行に公開用の内容を使う）・`plugins/ndf/contracts/schemas/io/cross-review.result.schema.json`・`plugins/ndf/tests/domains/crossreview/test_crossreview_design_gap.py`（新設）・`plugins/ndf/tests/domains/records/test_mvv_review_holds.py`
- **変更内容:** 詳細設計書の「設計の不足の取り込みと報告」（決定 6・7、不変条件 I2）。`hold` は T7 に分けた。保留を作るときに `hold_uid` を振り、結果 JSON の `outputs.exception_holds` に `apply_fix` が作った保留の `hold_uid` を載せる（設計をやり直す PR の印に書く値を、承認ゲートの前に得るため）。指摘の行から `exception_holds_of`・`result_outputs`・`cli._emit_verdict` を通って `run` の結果 JSON まで渡し、ユニットの `--stop-on-hold` で `incomplete` を返す場合も含めて、`run` の結果から `hold_uid` を取れることを `run` の入口から確かめる。差分のスレッド（`threads.opening`・`closing`）にも、記録の表と同じ公開用の内容を使う。修正担当の分類をまだ持たない指摘は、スレッドを開かず、記録の表にも本文を出さない。修正担当の起動前の中断と、修正担当が結果を返さなかった場合の両方で、中断から再開・分類・再公開までを同じ公開の経路から確かめる。`review_entry` が `origin`・`hold_uid`・`protect` を記録の行へ写す。記録の行のスキーマ `mvv-validation.schema.json` は `additionalProperties: false` で、`mvv.record_review` の書き込みはこのスキーマで検証されるので、同じタスクで欄を足す。公開コメントの参照の照合は Task 3 が足す `run.brief` の文書の一覧を読み、`_fix_prompt` は Task 3 が修正の入力の行を入れた後の形へ結果の形の欄を足す。そのため Task 3 の後に置く（`_fix_prompt` の変える箇所は、Task 3 が指示の本文の行、Task 6 が結果の形の欄で分かれる）
- **満たす受け入れ条件:** 5304:7・5304:8・5304:9
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 7: hold で設計の不足を承認ゲートへ渡し、リリース承認ゲートの承認資料に開いた Issue を並べる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/journal.py`（`FindingJournal.hold`）・`plugins/ndf/src/ndf/domains/crossreview/cli_args.py`（`_hold_parser`）・`plugins/ndf/src/ndf/domains/crossreview/cli.py`（`cmd_hold`）・`plugins/ndf/contracts/schemas/io/cross-review.args.schema.json`・`plugins/ndf/src/ndf/progress/gate/checks.py`（`check_design_gap_holds`・`MvvFacts`）・`plugins/ndf/src/ndf/progress/gate/asking.py`（`design_gap_lines`）・`plugins/ndf/src/ndf/adapters/github.py`（`GitHub.titled_issues`）・`plugins/ndf/src/ndf/domains/records/mvv_gate.py`（`release_gap_holds`・`_judge_pull`）・`plugins/ndf/src/ndf/domains/records/mvv_gate.py`（`design_gate_holds`）・`plugins/ndf/src/ndf/domains/records/mvv_decide.py`（`review_recorded`・`one_per_key` のキー）・`plugins/ndf/src/ndf/domains/records/mvv.py`（`_review_rows_of`）・`plugins/ndf/src/ndf/domains/release/record.py`（`gate_included`）・`plugins/ndf/src/ndf/progress/gate/answering.py`（`answer`・`answered_holds`）・`plugins/ndf/src/ndf/core/merge_approval.py`（`merge_judgment` の `holds_digest` の照合）・`plugins/ndf/src/ndf/progress/gate/release.py`（`take_reply` が今の提示のリクエストの ID に一致する回答にだけ人の回答を中継した印を立てる）・`plugins/ndf/src/ndf/progress/gate/asking.py`（`_write_pair` の再利用の条件に保留の集合を足す）・`plugins/ndf/src/ndf/domains/release/trail.py`（`present`・`answer` で保留を照らし直し、提示の記録と回答の事象に `holds` を書く）・`plugins/ndf/src/ndf/progress/gate/hold_confirm.py`（新設。保留の選択・照らし直し・事象への保存の共通の部品）・`plugins/ndf/src/ndf/domains/docrebuild/`（`gate --gate release` が資料に保留の欄を入れる）・`plugins/ndf/src/ndf/progress/plan/release_assemble.py` と `plugins/ndf/src/ndf/progress/gate/release.py`（`_organizer_reply` が引くのに使ったリクエストの ID を返す）・`plugins/ndf/src/ndf/progress/gate/asking.py`（提示の記録の欄 `holds`）・`plugins/ndf/src/ndf/domains/crossreview/drive_mvv.py`（`_record_mvv` で `pending` の指摘を `hold_target` の対象で終える）・`plugins/ndf/src/ndf/domains/crossreview/report_decide.py`（`pending_holds_of`）・`plugins/ndf/tests/domains/crossreview/test_crossreview_design_gap.py`・`plugins/ndf/tests/progress/gate/test_gate_checks.py`・`plugins/ndf/tests/progress/gate/test_gate_answer.py`・`plugins/ndf/tests/domains/records/test_mvv_gate.py`
- **変更内容:** 詳細設計書の「設計の不足の取り込みと報告」の `hold` と、「承認ゲート」（決定 6・7）。`MvvFacts` の新しい欄を埋める呼び出し元（`mvv_gate._judge_pull`）で、今回の版に収録する PR（`release.record.gate_included`。確定した空の範囲と確定できない場合を分ける）の、人の承認の無い保留を選び、一覧の読み取りの失敗を判定の前に渡す。設計承認ゲートでは、設計の PR の印から引き継いだ実装の PR の保留も選ぶ（`design_gate_holds`）。PR コメントへは件数と公開してよい参照だけを、承認資料へは保留ごとの参照と例外の根拠（記録の行の `protect` か C・P の番号）を渡す。保留の本文の扱いは、詳細設計書の「承認ゲート」の「理由の資料」と「保留の理由の保存先」に従う（状態ファイルからは読まず、承認資料には載せない）。cross-review の既定の保存先が掃除された後も理由の資料を作れ、版上げの PR の提示のコメントに本文が出ないことを、同じテストで確かめる。回答の照合は、回答の共通処理 `answering.answer` の中で、提示の記録に保存した `hold_uid` と人の承認を照らし、照合済みの `hold_uid` を承認の事象に保存して行う（`ndf answer give`・リリース依頼の回答・会話の回答の引き継ぎで同じ）。リリース依頼の回答は、中継元の検証を通ったものを `Answer.by` が `organizer` でも人の回答として数える。`ndf records mvv answer`・印の無い `organizer` の回答・自動判定の回答では回答済みにしない。証跡と事象に保留の指紋 `holds_digest` を書き、証跡を有効と認める側で照らす。指紋は今回の承認を適用した後に残ると期待する集合から作り、保留 1 件を承認して追加が無ければマージへ進め、承認の後に保留が増えれば止まることを両方テストで確かめる。確定の前の照らし直しではラベル付きの Issue の一覧を取り直さない。保留の集合が変わったら資料を作り直し、提示の識別子と保留の集合を一緒に差し替える。保留の理由は承認資料に入れず、保留専用の保存先から作る理由の資料にだけ書く。理由を示せない資料では質問を出さず、保存先を直して作り直すと前の資料を再利用しないこと、`hold-close` が人の回答の事象に結び付いたときだけ理由を書き直すか Issue へ取り下げて閉じられ、`protect` か C・P の番号を持つ保留は取り下げられないことを確かめる。正式版の提示と回答（`release-steps present`・`answer`）でも、版上げの PR を作る前からある保留が参照だけ資料に載り、欄「開いている設計の不足」も載り、人の承認で回答済みになり、提示の後に保留が増えるか読み手役が保留の欄を変えれば止まることを確かめる。収録範囲は変更点の照合で読んだ PR とコミットから求め、読み直さない。手元に記録のファイルが無いか、リクエストの `mvv_store` が手元と違えば止まる。`hold` は保留の行を書いた後に PR の状態を読み（`run` は PR ごとに 1 回）、取り込み済み（マージ済みか `strict` の squash）で承認済みの版上げの PR があれば却下で承認を取り消し、打ち直しでは却下を重ねずにキューから外す操作だけを続ける。回答は証跡を書いた後に保留を読み直し、間に足された保留があれば承認を取り消す。MVV 判定の回答も証跡を書く前に保留が無いことを確かめる。耐久ワークフローのまとめたリリースで、理由の資料が提示から回答まで渡ることを入口から確かめる。承認済みの MVV も保留も無いプロジェクトの初回の正式版を確かめる。手作業のリリースは `--mvv-store` で記録の保存先を照らす。保留の指紋を持たない前の版の証跡は、保留が無ければ有効のまま再開できる。まとめたリリースの通常の経路で、計画の記録から読んだ回答に人の回答を中継した印が立つことを確かめる。`hold` は元のレビューと同じ `--state-dir` を受け取り、状態ファイルの対象リポジトリが今回の対象と違えば書く前に止まる。既定以外の保存先でレビューした保留も、既定の保存先が掃除された後の保留も、理由を読めることを確かめる。承認済みの MVV が無いプロジェクトでも出所付きの保留を記録し、承認資料に載せるテストを置く。リリースで MVV の記録が読めないか壊れた行があれば、確かめられなかったとして省かない。同じ文面でも `hold_uid` の違う保留の行は別々に残す。設計承認ゲートでは引き継いだ保留を `review_holds` に足す。`hold` の途中の指摘は `outputs.pending_holds` に載せ、次の `run` が `hold_target` の元の対象で終える。実際に `mvv.record_review` で保存した行をリリース承認ゲートが読み直すテストを置く。確かめはリリース承認ゲートの入口（`_judge_pull`）から行う
- **満たす受け入れ条件:** 5304:11（条件 8 のうち `hold` の分はここのテストで縛る。条件の番号は T6 に載せた）
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 8: ラウンドの静的解析を実行し、判定して記録する部品を作る

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/round_lint.py`（新設）・`plugins/ndf/src/ndf/domains/crossreview/round_tests.py`（`approved_test`・`Executed` の欄 `lint`）・`plugins/ndf/src/ndf/core/route/lint.py`（`run_tracked`・`_lint`・`stop_leftover`・`write_stamp`・`promote_stamp`・`drop_stamp`・`passed_before`）・`plugins/ndf/tests/domains/crossreview/test_crossreview_round_lint.py`（新設）
- **変更内容:** 詳細設計書の「ラウンドの静的解析」のうち `round_lint.py` の部分（入口の `check`・実行・判定・記録・合格の記録。決定 9、不変条件 I3）。`round_lint` が使う `round_tests.approved_test` と `Executed.lint` もここで足す（Task 9 より先にマージされ、単独で検証できるようにする）。`core/route/lint.py` の `_lint` から回収と実行の部分を `run_tracked` へ移し、`_lint` の今のテストが通ることを確かめる。追跡の記録に持ち主（作業場所と親のプロセス）を書き、`stop_leftover` は親が終わった回だけを止める。合格の記録は鍵ごとのファイルにし、別の PR の記録で消えないようにする
- **満たす受け入れ条件:** 5304:13
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 9: ラウンドの修正の後に静的解析を実行し、違反を同じラウンドで直させる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/round_tests.py`（`run_round_tests`・`LintResume`・`execute` の共有の期限）・`plugins/ndf/src/ndf/domains/crossreview/drive_tests.py`（`lint_settings`・`lint_step`・`ensure_lint`・`lint_recorded`・`_round_tests`・`_fix_tests`・`after_tests`）・`plugins/ndf/contracts/limits/cross-review.test-fix-attempts.json`・`plugins/ndf/tests/domains/crossreview/test_crossreview_round_tests.py`
- **変更内容:** 詳細設計書の「ラウンドの静的解析」のうち、テストの共有ループへ静的解析を足す部分（決定 9）
- **満たす受け入れ条件:** 5304:14
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 10: 終わり方・再開・前回の結果に静的解析の結果と修正の入力を入れる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/rounds_decide.py`（`ending`・`lint_resume`・`ResumeKeys`）・`plugins/ndf/src/ndf/domains/crossreview/scope_decide.py`（`reusable_record`・`same_inputs`）・`plugins/ndf/src/ndf/domains/crossreview/finish_decide.py`（`FINALS`・`_finish`）・`plugins/ndf/src/ndf/domains/crossreview/drive.py`（`_reusable`・`_round_ranges`・`_prepare_round`・`_drive_rounds` の残り時間の確かめ）・`plugins/ndf/src/ndf/domains/crossreview/reviewing.py`（`kept`・`review_round` の各起動の前の残り時間の確かめ）・`plugins/ndf/src/ndf/core/plan/steps.py`（`NDF_STEP_DEADLINE`）・`plugins/ndf/contracts/causes/step_time.json`・`plugins/ndf/contracts/limits/cross-review.finish.json`・`plugins/ndf/src/ndf/domains/crossreview/drive_resume.py`（`tests_resume` の入力の照合・`lint_resume`・`reuse`）・`plugins/ndf/src/ndf/domains/crossreview/report_decide.py`（`result_outputs`）・`plugins/ndf/contracts/schemas/io/cross-review.result.schema.json`・`plugins/ndf/tests/domains/crossreview/test_crossreview_rounds.py`・`plugins/ndf/tests/domains/crossreview/test_crossreview_finish.py`・`plugins/ndf/tests/domains/crossreview/test_crossreview_scope.py`
- **変更内容:** 詳細設計書の「終わり方・再開・前回の結果」（決定 9・12）。結果の `outputs.lint` もここで足す。判定待ちの打ち直し（`reviewing.kept`）も `same_inputs` で修正の入力を照らす。ステップの打ち切りの時刻を子へ渡し、`run` がラウンドと各工程（相手役の初回・再試行・補充を含む）の前に残り時間を確かめて `step_time` で続きから止まれるようにする。進行中のラウンドに次に行う工程と、その工程までの結果を保存し、打ち直しはラウンド数を増やさずその工程から続ける。1 つの工程も起動できない上限なら `precondition` で 1 度だけ止める
- **満たす受け入れ条件:** 5304:15
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 11: worker の作業 review-fix を足し、工程のプランのレビューの起動へ --issue と --lint-log-dir を渡す

- **対象ファイル:** `plugins/ndf/src/ndf/core/worker.py`（`KIND_RULES`）・`plugins/ndf/contracts/worker/kinds.json`・`plugins/ndf/src/ndf/progress/gate/entry.py`（`_work_handoff`・`_brief_gap`・`_inputs_of`）・`plugins/ndf/tests/progress/gate/test_gate_work.py`・`plugins/ndf/src/ndf/core/route/launch_scripts.py`（`review_launch`・`review_command`・`lint_log_dir`・`review_step_seconds`）・`plugins/ndf/src/ndf/core/route/__init__.py`（`_review_value`）・`plugins/ndf/src/ndf/progress/units_invoke.py`（`_review_command`）・`plugins/ndf/src/ndf/progress/invoke.py`（`_fill_review`）・`plugins/ndf/src/ndf/progress/issue_values.py`（値 `issues`）・`plugins/ndf/contracts/templates/impl.json`・`plugins/ndf/contracts/templates/design.json`・`plugins/ndf/contracts/templates/design-pr-review.json`・`plugins/ndf/tests/worker/test_rules.py`・`plugins/ndf/tests/progress/test_invoke.py`・`plugins/ndf/tests/route/test_templates.py`
- **変更内容:** 詳細設計書の「worker の作業 `review-fix` と工程のプランの起動」（決定 3・9・10・11）。既定の起動を作る共通の入口 `review_launch` まで新しい引数を伝え、工程の組み立て（設計と実装のプラン）から `--issue` と、後段の `lint` と同じ `--lint-log-dir` が入ることを確かめる。`--lint-log-dir` の `{state_dir}` はプランの組み立てまで残し、後段の `lint` と同じ絶対パスに埋まることを確かめる。レビューのステップの外側の上限（`review_step_seconds`。1 ラウンドの和と終わりの処理の時間）と、既定の `cross-review run` を呼ぶ 5 つのレビューのステップ（`impl.json` の `review`、`design.json` と `design-pr-review.json` の `review`・`review-fixed`）に、それぞれ自分へ戻る `step_time` の `on_cause` を、今のキーを残して足すこともここで入れる（停止理由と上限の値は Task 10 が足す）。初回の組み立てと `_fill_review` の組み直しは、同じ値 `issues`（スプリントのすべての課題）を読む。`review-fix` の `brief` の存在と信頼（所有者と書き込み権限）の確かめは、`ndf answer work` の起動口（`_work_handoff`）で報告を初期化する前に行い、本文は記述子の起動指示にだけ入れて保存先の起動指示と入力の一覧には出さない
- **満たす受け入れ条件:** 5304:19
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 12: 手順書・コマンドの説明・確定仕様・用語集を変えた振る舞いに合わせる

- **対象ファイル:** `plugins/ndf/skills/cross-review/SKILL.md`・`plugins/ndf/skills/cross-review/docs/02-fix-and-rotation.md`・`plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md`・`plugins/ndf/skills/development-workflow/references/parallel.md`・`plugins/ndf/skills/development-workflow/references/agent-layers.md`・`plugins/ndf/docs/contracts/commands.md`・`plugins/ndf/docs/contracts/ndf-settings.md`・`docs/specifications/cross-review-fixer-sessions.md`・`docs/glossary/glossary.json`・`docs/glossary.md`・`docs/glossary/ndf-cross-review.md`
- **変更内容:** 詳細設計書の「契約・設定・手順書」の表の文書の行。用語集は `ndf records glossary render` で作り直す
- **満たす受け入れ条件:** 5304:10
- **進め方:** 文書の変更なのでテスト駆動にしない。書いた手順のコマンドを実行して結果を確かめ、手順書と worker の作業の定義を読んで条件 10・19 を確かめる（設計書のテスト設計の「手動確認・マージ前」）

## レビューの単位

分け方の理由: 見込みの差分は合わせて約 4,000 行で、Issue 1 つを 1 単位にすると上限の 1,000 行を超える。そこで詳細設計書の構成要素の境目と依存の向きで 11 の単位に分けた。T1 と T2 だけを束ねたのは、どちらも後の単位が読む土台で、合わせて 300 行と小さいためである。静的解析は、部品（T8）と流れへの組み込み（T9）を 1 単位にすると 740 行になるので、部品を単独で読める単位に分けた。`hold` と承認ゲート（T7）を取り込み（T6）から分けたのも同じ理由である。「修正の入力」（460 行）と「静的解析の部品」（520 行）は、目安の 400 行を超える。どちらも新設のファイルとそのテストを中心とする 1 タスクである。分けると、部品と、それを確かめるテストか使う側が別の単位になり、単独で読めなくなるので分けない。「静的解析の部品」には、回収の持ち主と鍵ごとの合格の記録の変更（`core/route/lint.py`）も入る。どちらも `run_tracked` へ移す部分と同じ関数を変えるので、別の単位にすると同じ関数を 2 回続けて変えることになる。「hold と承認ゲート」（440 行）と「終わり方と再開」（480 行）も目安を超える。前者は、保留の選び方・回答の照合・保存した行の読み直しを 1 つのテストの流れで確かめるので分けない。後者は、ステップの残り時間の確かめが、同じ `_drive_rounds` と終わり方の表（`FINALS`）を変える再開の変更と同じ箇所に入るので分けない。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 退行テストと文の本文 | Task 1・2 | 5304:20・5304:21・5304:22 | 300 | 1 | 無し | 1 |  |
| 修正の入力 | Task 3 | 5304:5・5304:6 | 460 | 2 | 退行テストと文の本文（修正の入力が criteria_decide の文の本文と threat_scope の設定を読み、文書の基準の退行テストを先に通しておくため） | 4 |  |
| run の引数と brief | Task 4 | 5304:1・5304:2・5304:3・5304:4 | 300 | 3 | 修正の入力（brief と run の設定が fix_brief の BriefInput と行の組み立てを使い、同じテストファイル test_crossreview_fix_brief.py を触る）、修正担当の上限と会話の記録（同じ drive._start を変え、移した drive_resume.py の後の drive.py に足す） | 6 |  |
| 修正担当の上限と会話の記録 | Task 5 | 5304:12・5304:16・5304:17・5304:18 | 340 | 1 | 無し | 2 |  |
| 設計の不足の取り込み | Task 6 | 5304:7・5304:8・5304:9 | 400 | 3 | 退行テストと文の本文（見送りの区分 design_gap の説明と design_gap_howto を review-criteria.json と criteria_decide から読む）、修正の入力（公開コメントの参照の照合が修正の入力の run.brief の文書の一覧を読み、同じ fixer._fix_prompt の結果の形を修正の入力の行の後で変える） | 7 |  |
| hold と承認ゲート | Task 7 | 5304:11 | 440 | 4 | 設計の不足の取り込み（hold が design_gap の指摘の行と出所 design_gap の保留を使い、同じテストファイル test_crossreview_design_gap.py を触る）、run の引数と brief（同じ引数のスキーマ cross-review.args.schema.json を触る） | 8 |  |
| 静的解析の部品 | Task 8 | 5304:13 | 520 | 1 | 無し | 3 |  |
| ラウンドの静的解析 | Task 9 | 5304:14 | 260 | 2 | 静的解析の部品（ラウンドの流れが round_lint の実行・判定・記録を呼ぶ）、退行テストと文の本文（CI だけの設定でテストを実行する退行テストを先に置き、同じテストファイル test_crossreview_round_tests.py を触る） | 5 |  |
| 終わり方と再開 | Task 10 | 5304:15 | 480 | 5 | hold と承認ゲート（同じ report_decide.py の結果の組み立てに outputs.pending_holds を足し、終わり方と再開が result_outputs を変える）、ラウンドの静的解析（終わり方 lint_failed と再開がラウンドの記録の lint を読む）、run の引数と brief（前回の結果を返す条件が run の設定に詰めた修正の入力の inputs_hash を照らす）、設計の不足の取り込み（同じ result_outputs と結果のスキーマ cross-review.result.schema.json を触る） | 9 |  |
| worker の review-fix と工程の起動 | Task 11 | 5304:19 | 180 | 6 | run の引数と brief（review-fix の入力が brief の出力で、起動へ足す --issue と --lint-log-dir が run の引数である）、終わり方と再開（review のステップの on_cause が終わり方と再開で足す停止理由 step_time を指し、外側の上限が同じ単位で足す上限 cross-review.finish を読む） | 10 |  |
| 手順書と用語集 | Task 12 | 5304:10 | 320 | 7 | 修正担当の上限と会話の記録（確定仕様が会話の記録を状態ファイルへ残す振る舞いを書く）、hold と承認ゲート（手順書が設計の不足の流れと hold の打ち方を書く）、終わり方と再開（手順書が静的解析の終わり方 lint_failed を書く）、worker の review-fix と工程の起動（手順書が worker へ頼む前に brief を打つことを書く） | 11 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 退行テストと文の本文、修正担当の上限と会話の記録、静的解析の部品 | 退行テストと文の本文: 修正担当の上限と会話の記録、静的解析の部品<br>修正担当の上限と会話の記録: 退行テストと文の本文、修正の入力、設計の不足の取り込み、静的解析の部品、ラウンドの静的解析<br>静的解析の部品: 退行テストと文の本文、修正の入力、run の引数と brief、修正担当の上限と会話の記録、設計の不足の取り込み、hold と承認ゲート | 無し |
| 2 | 修正の入力、ラウンドの静的解析 | 修正の入力: 修正担当の上限と会話の記録、静的解析の部品、ラウンドの静的解析<br>ラウンドの静的解析: 修正の入力、run の引数と brief、修正担当の上限と会話の記録、設計の不足の取り込み、hold と承認ゲート | 退行テストと文の本文 → 修正の入力: 修正の入力が criteria_decide の文の本文と threat_scope の設定を読み、文書の基準の退行テストを先に通しておくため<br>静的解析の部品 → ラウンドの静的解析: ラウンドの流れが round_lint の実行・判定・記録を呼ぶ<br>退行テストと文の本文 → ラウンドの静的解析: CI だけの設定でテストを実行する退行テストを先に置き、同じテストファイル test_crossreview_round_tests.py を触る |
| 3 | run の引数と brief、設計の不足の取り込み | run の引数と brief: 設計の不足の取り込み、静的解析の部品、ラウンドの静的解析<br>設計の不足の取り込み: run の引数と brief、修正担当の上限と会話の記録、静的解析の部品、ラウンドの静的解析 | 修正の入力 → run の引数と brief: brief と run の設定が fix_brief の BriefInput と行の組み立てを使い、同じテストファイル test_crossreview_fix_brief.py を触る<br>修正担当の上限と会話の記録 → run の引数と brief: 同じ drive._start を変え、移した drive_resume.py の後の drive.py に足す<br>退行テストと文の本文 → 設計の不足の取り込み: 見送りの区分 design_gap の説明と design_gap_howto を review-criteria.json と criteria_decide から読む<br>修正の入力 → 設計の不足の取り込み: 公開コメントの参照の照合が修正の入力の run.brief の文書の一覧を読み、同じ fixer._fix_prompt の結果の形を修正の入力の行の後で変える |
| 4 | hold と承認ゲート | hold と承認ゲート: 静的解析の部品、ラウンドの静的解析 | 設計の不足の取り込み → hold と承認ゲート: hold が design_gap の指摘の行と出所 design_gap の保留を使い、同じテストファイル test_crossreview_design_gap.py を触る<br>run の引数と brief → hold と承認ゲート: 同じ引数のスキーマ cross-review.args.schema.json を触る |
| 5 | 終わり方と再開 | 終わり方と再開: 無し | hold と承認ゲート → 終わり方と再開: 同じ report_decide.py の結果の組み立てに outputs.pending_holds を足し、終わり方と再開が result_outputs を変える<br>ラウンドの静的解析 → 終わり方と再開: 終わり方 lint_failed と再開がラウンドの記録の lint を読む<br>run の引数と brief → 終わり方と再開: 前回の結果を返す条件が run の設定に詰めた修正の入力の inputs_hash を照らす<br>設計の不足の取り込み → 終わり方と再開: 同じ result_outputs と結果のスキーマ cross-review.result.schema.json を触る |
| 6 | worker の review-fix と工程の起動 | worker の review-fix と工程の起動: 無し | run の引数と brief → worker の review-fix と工程の起動: review-fix の入力が brief の出力で、起動へ足す --issue と --lint-log-dir が run の引数である<br>終わり方と再開 → worker の review-fix と工程の起動: review のステップの on_cause が終わり方と再開で足す停止理由 step_time を指し、外側の上限が同じ単位で足す上限 cross-review.finish を読む |
| 7 | 手順書と用語集 | 手順書と用語集: 無し | 修正担当の上限と会話の記録 → 手順書と用語集: 確定仕様が会話の記録を状態ファイルへ残す振る舞いを書く<br>hold と承認ゲート → 手順書と用語集: 手順書が設計の不足の流れと hold の打ち方を書く<br>終わり方と再開 → 手順書と用語集: 手順書が静的解析の終わり方 lint_failed を書く<br>worker の review-fix と工程の起動 → 手順書と用語集: 手順書が worker へ頼む前に brief を打つことを書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | `domains/crossreview/drive.py` の再開の経路（`_tests_resume`）を、新設の `drive_resume.py` へ振る舞いを変えずに移す。`drive.py` に処理を足す最初のタスク（Task 5）の先頭で行う | `drive.py` は 988 行で、構造検査の行数の上限（`checks/structure.py` の `max_lines`、1000 行）まで 12 行しかない。この課題は `drive.py` に、同期の後の設計文書の探索（Task 4）・会話の記録の読み込み（Task 5）・入力の照合と差分の起点（Task 10）を足し、静的解析の再開と再利用の後の静的解析（Task 10）も同じ責務に属する。スプリントの終わりの整理を待つと、最初に `drive.py` を触るユニットの構造検査が止まる。ほかに上限に近いファイル（`progress/units_invoke.py` 990 行・`core/worker.py` 989 行）は、この課題で足すのが関数の引数か数行の検査で、`core/worker.py` の `_brief_gap` も 10 行程度に収まる。足して上限を越える見込みになったら、同じ規則で、越える最初のタスクで責務のまとまりを移す |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `domains/crossreview/fixer.py`（T3・T5・T6 が触る）と `domains/crossreview/drive.py`（T5・T10 が触る）。修正担当と相手役の指示の組み立て（`fixer._fix_prompt`・`reviewing.review_prompt`・`cli.cmd_brief` が `fix_brief` の行を使う形）。テストと静的解析の共有ループ（`round_tests`・`drive_tests`・`round_lint`） | 3 つの単位が同じファイルの別の関数を並列に変えるので、単位をまたいだ重複と名前の揺れが出やすい |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 修正の入力の組み直し（T3）で、文書の書き方の基準が修正担当へ渡らなくなる（#4285 の受け入れ条件 7・11） | T1 の退行テストを最初の単位に置き、T3 の単位はその後に流す |
| 並列に流れる単位が同じファイルの別の関数を変えて、マージで衝突する（`fixer.py`・`drive.py`・`cli.py`） | 関数の名前が交わらない単位だけを並列にした。名前のない契約のファイル（引数と結果のスキーマ）を触る単位には依存を付けた |

## 完了の定義

- [ ] 受け入れ条件（5304:1〜22）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 範囲のテスト（`plugins/ndf/tests/domains/crossreview`・`plugins/ndf/tests/domains/records`・`plugins/ndf/tests/progress/gate`・`plugins/ndf/tests/worker`・`plugins/ndf/tests/progress/test_invoke.py`・`plugins/ndf/tests/route/test_templates.py`）と静的解析（`bash scripts/check-lint.sh`）が通る。詳しくは `quality-gates`
