# cross-review: 指摘の重さを 3 つの軸から決め、直す価値のある指摘だけでマージを止めるための実装計画（#5271）

受け入れ条件のハッシュ値: #5271=b6528cbfbe60

## 関連リンク

- 要求仕様: [requirements.md](requirements.md)
- 設計書: [design.md](design.md)。詳細設計書: [design-detail.md](design-detail.md)
- モード: `standard`。公開インタフェースが変わる機能追加で、触るファイルが 4 を超えるので、設計書も実装計画も省けない。変わる公開インタフェースは、相手役が返す指摘の JSON・`--max-rounds` を省いたときの上限・結果 JSON の停止理由である

## 修正対象

対象のファイルと関数は、詳細設計書の「モジュールマップ」と構成要素ごとの「関数の仕様」から引き写す。変える中身はそれぞれの表にあるので、ここではどのタスクが受け持つかだけを書く。パスの起点は `plugins/ndf/` で、`src/ndf/` の下は `domains/crossreview/` を `crossreview/` と略す。

| ファイル | 変える中身 | タスク |
| --- | --- | --- |
| `contracts/data/review-severity.json`（新設）・`crossreview/severity_decide.py`（新設） | 重さの表と、表を読んで 1 件の重さを決める関数 | Task 1 |
| `crossreview/criteria_decide.py`・`leftover_decide.py`・`raised_decide.py`・`journal.py`・`changes.py` | パスと文字列の正規化（`plain_path`・`nonblank_text`）を `criteria_decide` へ移し、呼び手の import を向け直す（`severity_decide` からの循環 import を避ける） | Task 1 |
| `crossreview/raised_decide.py`・`journal.py`・`report_decide.py`・`prior_decide.py` | 相手役の指摘を表で決めた重さで行にし、MVV の固定をやめる | Task 2 |
| `crossreview/criteria_decide.py`・`reviewing.py`・`contracts/data/review-criteria.json` | 相手役に 3 つの軸を書かせる指示（Task 2）、判定役への指示（Task 3）、2 ラウンド目以降の確かめと脅威の範囲（Task 4） | Task 2・3・4 |
| `crossreview/cli.py`・`settings.py` | 重さの表の読み込みと `precondition`（Task 2）、`procedure_paths` と `threat_scope` の読み取り（Task 4）、大きさから決める上限（Task 5） | Task 2・4・5 |
| `crossreview/verify_decide.py`・`verify.py`・`drive_heavy.py`・`journal.py` の `apply_checks` | 判定役の回答を 3 つの軸の値へ当て直し、表を引き直す | Task 3 |
| `crossreview/fixer.py` | 修正担当への指示に脅威の範囲を入れる（Task 4）、送った修正の範囲 `fix_range` を記録する（Task 6） | Task 4・6 |
| `contracts/schemas/ndf-settings/review.schema.json`・`.ndf/review.json`（リポジトリの根） | `procedure_paths`・`threat_scope` のキー（Task 4）、`limits` の説明（Task 5） | Task 4・5 |
| `adapters/git.py`・`crossreview/changes.py`・`contracts/limits.py`・`contracts/schemas/limits.schema.json`・上限の 2 つのファイル | `--numstat -z` の 1 回の起動から PR の大きさを数え、上限を決める（Task 5）。`changes.added_rows` は Task 6 | Task 5・6 |
| `crossreview/drive_ranges.py`・`reviewing.py` の `Prepared`・`write_merged`（新設。今の `write_diff` は戻り値を変えず、これを呼ぶ形にする） | 前の head からの差分に書いた本文の `MergedDiff` を、直しの行の取り出しへ渡す | Task 6 |
| `crossreview/drive.py` | `_enter_raised`（Task 2・3。判定役の確認の後の新規・再発の指摘を返す形は Task 3）、`_wants_tracks` の削除（Task 3）、`_start` の注意（Task 4）、上限を数える位置（Task 5）、直しが生んだ止める指摘と減らない停止（Task 6） | Task 2〜6 |
| `crossreview/rounds_decide.py`・`finish_decide.py` | 終わり方 `stalled` と、直しが生んだ止める指摘の数え方 | Task 6 |
| `crossreview/leftover_decide.py`・`leftover.py` の `candidates` | 起票の候補の種類と、論点の Issue の本文・目印・寄せ先の選び方 | Task 7 |
| `crossreview/leftover.py`・`cli_report.py`・`contracts/limits/cross-review.topic-index-grace.json`（新設） | 起票のポートの追記と注記の読み取り、論点ごとのロック、論点の Issue への寄せ方 | Task 8 |
| `skills/cross-review/docs/01〜03`・`docs/glossary/` | 新しい決まりの説明と用語 | Task 9 |

テストのファイルは設計書の「設計の結果」の触るファイルにあるものを使い、受け持つ振る舞いのタスクで書く。次の 3 つは設計の結果の表に無いが、変える関数の既存のテストがそこにあるので足す。`tests/domains/crossreview/test_crossreview_journal_checks.py`（Task 3）・`test_crossreview_leftover.py`（Task 7）・`test_crossreview_finish.py`（Task 6）である。

## タスク分解

分け方と順番の理由: 重さを決める部品（表と `severity_decide`）を先に単独で作り、次に相手役の指摘を表に通す取り込みへ切り替える。取り込みを切り替えた時点で、相手役は重さを書かなくなる。ほかのすべてのタスク（判定役・指示・停止・起票）は、「表で決まった重さ」と行の新しい欄（`rule`・`decided_severity`・`topic`・`tracks`）を前提にできる。その後は、同じ指示の文（`review-criteria.json`）を書き換える判定役（Task 3）と指示（Task 4）を順に置き、設定のファイルを共有する上限（Task 5）をその後に置く。起票（Task 7・8）は、取り込みの後なら判定役・指示・上限・減らない停止と触る関数が重ならないので並べて進められる。減らない停止（Task 6）は判定役（Task 3）の後に置く。直しが生んだ止める指摘を数えるには、判定役の確認の後に止める重さのまま残った新規・再発の指摘を `_round` が受け取る必要がある。その受け渡し（`journal.Checked` の `fresh`・`returned` と、それを返す `drive._enter_raised`）は Task 3 が作り、Task 6 は使うだけにする。両方で別々に作ると、統合したときに件数の取り方が変わるためである。手順書と用語集（Task 9）は、決まりがすべてそろってから書く。変更の種類は機能追加なので、各タスクの最初に今の振る舞いを縛る退行テストを置く。縛るのは、尺度を読むほかの Skill、`--max-rounds` を渡したとき、主な流れで防御の無い保護の種類の指摘が止まることである。

### Task 1: 重さの表と、1 件の重さを決める関数を作る

- **対象ファイル:** `plugins/ndf/contracts/data/review-severity.json`（新設）、`plugins/ndf/src/ndf/domains/crossreview/severity_decide.py`（新設）、`criteria_decide.py`（`plain_path`・`nonblank_text` を移して受け入れる）、`leftover_decide.py`・`raised_decide.py`（移す元）、`journal.py`・`changes.py`（import を `criteria_decide` へ向ける）、`plugins/ndf/tests/domains/crossreview/test_crossreview_severity.py`（新設）
- **変更内容:** 詳細設計書の「重さの表と決め方」の `Rule`・`Table`・`Context`・`Axes`・`Decided`・`TableInvalid`・`load_severity_table`・`finding_target_of`・`axes_of`・`decide`・`topic_of` と、表の 11 行・軸の値・対象の種類のパスの形・防御の必要数・論点の一覧。パスと文字列の正規化（`plain_path`・`nonblank_text`）は、循環 import を避けるため `criteria_decide` へ移す（中身は変えない）。新しい関数はどこからも呼ばず、正規化の移動は中身を変えないので、既存の振る舞いは変わらない
- **満たす受け入れ条件:** 2・3・4・5・9・10・11・14・15・16（表の行で決まる部分）
- **進め方:** 設計書の「処理の流れ」の条件が重なる例 8 行と、テスト設計の 2〜5・9〜11・14〜16 の行を落ちるテストで書く → 表と関数を書いて通す → 整理

### Task 2: 相手役の指摘を表に通して行にし、MVV の固定をやめる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/raised_decide.py`、`journal.py`、`report_decide.py`、`prior_decide.py`、`criteria_decide.py`、`reviewing.py`、`cli.py`、`settings.py`、`drive.py`（`_enter_raised`）、`plugins/ndf/contracts/data/review-criteria.json`、`plugins/ndf/tests/domains/crossreview/test_crossreview_journal.py`・`test_crossreview_mvv.py`・`test_crossreview_criteria.py`・`test_crossreview_review.py`
- **変更内容:** 詳細設計書の「指摘の取り込み」の関数（`raised_of`・`FindingJournal.enter`・`_classify`・`_axis_warnings` など）と、`criteria_decide.axes_text`・旧い重さの関数の削除、`reviewing.FINDINGS_SHAPE`、`cli._run_config`・`_or_stop` の表の読み込み、`settings.RunConfig` の `severity`。`drive._enter_raised` は `ctx` を渡すだけにする（判定役の呼び方は Task 3）
- **満たす受け入れ条件:** 1・6・8・25・26
- **進め方:** 先に pr-review・fix・cross-refactoring のテストが通ることを確かめる（受け入れ条件 26 の退行の基準）→ 相手役が `severity` だけを返した指摘が minor・注意になるテスト、MVV の区分だけが違う 2 件が同じ重さになるテストを落ちる形で書く → 切り替える → 整理

### Task 3: 判定役の回答を 3 つの軸の値へ当て直し、表を引き直す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/verify_decide.py`、`verify.py`、`drive_heavy.py`、`journal.py`（`apply_checks`）、`journal.py`（`Checked`）、`drive.py`（`_enter_raised`・`_wants_tracks`）、`plugins/ndf/contracts/data/review-criteria.json`（判定役への指示）、`plugins/ndf/tests/domains/crossreview/test_crossreview_verify.py`・`test_crossreview_journal_checks.py`
- **変更内容:** 詳細設計書の「判定役の確認」の `Verdict`・`read`・`select`・`_verdict`・`reaxed`・`unlowering`・`confirm_heavy`・`apply_checks`・`Checked`・`_enter_raised` と、`lowers`・`_never_lowered`・`_wants_tracks` の削除。`Checked` の `fresh`・`returned` は Task 6 が使う受け渡しなので、ここで形を決める
- **満たす受け入れ条件:** 7
- **進め方:** 設計書の「判定役の回答」の期待値の表 9 行を落ちるテストで書く → 当て直しと引き直しを書いて通す → 整理

### Task 4: 2 ラウンド目以降の確かめと、脅威の範囲・手順書のパスを指示へ入れる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py`、`reviewing.py`、`fixer.py`（`_fix_prompt`）、`settings.py`（`ReviewSettings`・`read_settings`）、`drive.py`（`_start`）、`plugins/ndf/contracts/data/review-criteria.json`、`plugins/ndf/contracts/schemas/ndf-settings/review.schema.json`、`.ndf/review.json`、`plugins/ndf/tests/domains/crossreview/test_crossreview_review.py`・`test_crossreview_criteria.py`
- **変更内容:** 詳細設計書の「相手役と修正担当への指示」の `recheck_text`・`procedure_paths_of`・`threat_scope_of`・`threat_lines`（#5304 が先に `main` に入っていなければ）・`review_prompt`・`_fix_prompt` と、「設定・表の読み込み・上限」の `ReviewSettings`・`read_settings`。`drive._start` は、読まなかった設定の注意を `warnings` に載せる。`.ndf/review.json` の `threat_scope` は利用者の設定を書き換える操作（共通原則の C7）なので、実装の PR の本文の「利用者向けの変化」に値を書き、リリース承認ゲートで人が見る
- **満たす受け入れ条件:** 11・12・13・17・18
- **進め方:** 1 ラウンド目に確かめの文が無く 2 ラウンド目にあるテスト、脅威の範囲が両方の指示に入るテスト、信頼できない置き方の設定を読まないテストを落ちる形で書く → 通す → 整理

### Task 5: 上限の指定が無いとき、PR の大きさからラウンドの上限を決める

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/git.py`、`plugins/ndf/src/ndf/domains/crossreview/changes.py`（`Changed`・`changed`）、`settings.py`（`_with_defaults`・`default_max_rounds`・`sized_max_rounds`）、`cli.py`（`_normal_rounds`・`_run_config`）、`drive.py`（`_Run`・`_drive_rounds`・`_rounds_from`・`_prepare_round`・`_size_rounds`）、`plugins/ndf/src/ndf/contracts/limits.py`、`plugins/ndf/contracts/schemas/limits.schema.json`、`plugins/ndf/contracts/limits/cross-review.max-rounds.json`・`cross-review.max-rounds.design.json`、`plugins/ndf/contracts/schemas/ndf-settings/review.schema.json`（`limits` の説明）、`plugins/ndf/tests/domains/crossreview/test_crossreview_max_rounds.py`
- **変更内容:** 詳細設計書の「設定・表の読み込み・上限」の上限の関数と、`Git.numstat`・`parse_numstat_z`・`Numstat`
- **満たす受け入れ条件:** 21・22・24
- **進め方:** 先に `--max-rounds` を渡したときにその値が上限になるテストを置く（受け入れ条件 24 の退行）→ 決定 10 の偽の Git の出力で一覧と行数を読むテスト、上限の境界のテストを落ちる形で書く → 通す → 整理

### Task 6: 直しが生んだ止める指摘が減らないとき、終わり方 `stalled` で止める

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/fixer.py`（`send_fix`・`_record_fixes`）、`rounds_decide.py`、`finish_decide.py`、`drive.py`（`_prepare_round`・`_round`・`_judged`・`_fix_lines`）、`drive_ranges.py`（`round_diffs`）、`reviewing.py`（`Prepared`・`write_merged`・`write_diff`。`write_diff` の戻り値は変えない）、`changes.py`（`added_rows`）、`plugins/ndf/tests/domains/crossreview/test_crossreview_rounds.py`・`test_crossreview_finish.py`
- **変更内容:** 詳細設計書の「直しが生んだ止める指摘と減らない停止」の関数
- **満たす受け入れ条件:** 23
- **進め方:** テスト設計の 23 の行の並び（3→3→4 で止まる、3→2→2・0→0→1・0→1→1・1→1→1 で止まらない、保護の種類があれば止めない、行で数えない条件）を落ちるテストで書く → 通す → 整理

### Task 7: 起票の候補の種類を広げずに、論点の Issue の本文と寄せ先の選び方を作る

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/leftover_decide.py`、`leftover.py`（`candidates`）、`plugins/ndf/tests/domains/crossreview/test_crossreview_leftover.py`
- **変更内容:** 詳細設計書の「起票の候補と論点の Issue」のうち、純粋な関数（`Listed`・`finding_kinds`・`files_issue`・`topic_mark`・`topic_target`・`matches_topic_creation`・`topic_issue_parts`・`append_body`・`_entry`・`record_body`）と `candidates`
- **満たす受け入れ条件:** 20
- **進め方:** 相手役が `tracks` に `delivered` を書いた minor の行が候補になり、`kinds.filed` に当たらない行が候補にならないテストを落ちる形で書く → 通す → 整理

### Task 8: 後へ回した指摘を論点ごとの Issue に寄せる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/leftover.py`、`cli_report.py`、`plugins/ndf/contracts/limits/cross-review.topic-index-grace.json`（新設）、`plugins/ndf/tests/domains/crossreview/test_crossreview_leftover_issues.py`
- **変更内容:** 詳細設計書の「起票の候補と論点の Issue」のうち、ポートとロック（`Port.search`・`Port.append`・`Port.notes`・`ISSUE_FIELDS`・`_listed_of`・`_listed_node`・`_ticket_of`・`topic_locks`・`_Filing.place`・`_Filing.sort`・`_Filing.known`・`file_issues`）と `cli_report._file_leftovers`
- **満たす受け入れ条件:** 19
- **進め方:** テスト設計の 19 の行の場面を、偽のポートで落ちるテストとして書く → 通す → 整理

### Task 9: 手順書と用語集を新しい決まりに合わせる

- **対象ファイル:** `plugins/ndf/skills/cross-review/docs/01-state-and-review.md`・`02-fix-and-rotation.md`・`03-rounds-and-tests.md`、`docs/glossary/glossary.json`・`docs/glossary/ndf-cross-review.md`
- **変更内容:** 詳細設計書の「契約・設定・手順書」の手順書と用語集の行。用語集は `glossary.json` を直して `ndf records glossary render` で作り直す
- **満たす受け入れ条件:** 無し（受け入れ条件は Task 1〜8 が満たす。この Task は説明を実装に合わせる）
- **進め方:** テスト駆動にしない（文書の変更で、`.md` の文言を照合するテストは書かない方針のため）。`ndf records glossary render` と `ndf check` が通ることで確かめる

## レビューの単位

分け方の理由: 課題は 1 つだが、見込みの差分が約 4,000 行で上限の 1,000 行を超えるので、タスクの依存の向きで 9 つの単位に分ける。まず共有の部品（重さの表）を作り、次に使う側（取り込み）を切り替え、旧い重さの関数はその単位の中で消す。取り込みの単位は 400 行の目安を超えるが、相手役への指示の形と行を作る処理を別の単位に分けると、間の状態で相手役の返す形と読む側が食い違うので分けない。起票は、本文と選び方の純粋な関数（単位「起票の候補」）と、ネットワークとロックを持つ寄せ方（単位「論点の Issue」）に分ける。後者が 400 行を超える分は、論点の Issue の場面のテストが厚いためである。「判定役」（420 行）・「上限」（460 行）・「減らない停止」（420 行）も目安を少し超える。どれも 1 つの受け入れ条件の群を満たす最小のまとまりで、これ以上分けると単位が単独で受け入れ条件を満たさなくなる。行数は、`ndf records glossary render` が作り直す `docs/glossary/ndf-cross-review.md` を数えない。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 重さの表 | Task 1 | 5271:2・5271:3・5271:4・5271:5・5271:9・5271:10・5271:11・5271:14・5271:15・5271:16 | 380 | 1 | 無し | 1 |  |
| 取り込み | Task 2 | 5271:1・5271:6・5271:8・5271:25・5271:26 | 720 | 2 | 重さの表（相手役の指摘の重さを severity_decide の表で決める） | 2 |  |
| 判定役 | Task 3 | 5271:7 | 420 | 3 | 取り込み（行に保存した対象の種類と軸の値で表を引き直し、journal.py と review-criteria.json を同じく書き換える） | 3 |  |
| 指示 | Task 4 | 5271:11・5271:12・5271:13・5271:17・5271:18 | 380 | 4 | 判定役（review-criteria.json の指示の文を判定役の単位の後に書き換える） | 5 |  |
| 上限 | Task 5 | 5271:21・5271:22・5271:24 | 460 | 5 | 指示（review.schema.json と settings.py の読み取りを指示の単位が先に変える）、減らない停止（減らない停止の単位が drive.py の _prepare_round を round_diffs の since_merged を Prepared へ渡す形に変え、その後に first_changed を使う処理を足す） | 8 |  |
| 減らない停止 | Task 6 | 5271:23 | 420 | 4 | 判定役（判定役の確認の後に残った新規・再発の指摘を、判定役の単位が作る Checked の fresh・returned から受け取って数える） | 6 |  |
| 起票の候補 | Task 7 | 5271:20 | 300 | 3 | 取り込み（行の rule・tracks・topic を起票の候補と論点の判定に使う） | 4 |  |
| 論点の Issue | Task 8 | 5271:19 | 620 | 4 | 起票の候補（topic_target・topic_issue_parts・append_body を使い、leftover.py の candidates を同じく触る） | 7 |  |
| 手順書と用語集 | Task 9 | 無し | 300 | 6 | 上限（上限の決め方を手順書に書く）、減らない停止（終わり方 stalled を手順書に書く）、論点の Issue（論点の Issue への寄せ方を手順書に書く） | 9 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 重さの表 | 重さの表: 無し | 無し |
| 2 | 取り込み | 取り込み: 無し | 重さの表 → 取り込み: 相手役の指摘の重さを severity_decide の表で決める |
| 3 | 判定役、起票の候補 | 判定役: 起票の候補、論点の Issue<br>起票の候補: 判定役、指示、上限、減らない停止 | 取り込み → 判定役: 行に保存した対象の種類と軸の値で表を引き直し、journal.py と review-criteria.json を同じく書き換える<br>取り込み → 起票の候補: 行の rule・tracks・topic を起票の候補と論点の判定に使う |
| 4 | 指示、減らない停止、論点の Issue | 指示: 減らない停止、起票の候補、論点の Issue<br>減らない停止: 指示、起票の候補、論点の Issue<br>論点の Issue: 判定役、指示、上限、減らない停止 | 判定役 → 指示: review-criteria.json の指示の文を判定役の単位の後に書き換える<br>判定役 → 減らない停止: 判定役の確認の後に残った新規・再発の指摘を、判定役の単位が作る Checked の fresh・returned から受け取って数える<br>起票の候補 → 論点の Issue: topic_target・topic_issue_parts・append_body を使い、leftover.py の candidates を同じく触る |
| 5 | 上限 | 上限: 起票の候補、論点の Issue | 指示 → 上限: review.schema.json と settings.py の読み取りを指示の単位が先に変える<br>減らない停止 → 上限: 減らない停止の単位が drive.py の _prepare_round を round_diffs の since_merged を Prepared へ渡す形に変え、その後に first_changed を使う処理を足す |
| 6 | 手順書と用語集 | 手順書と用語集: 無し | 上限 → 手順書と用語集: 上限の決め方を手順書に書く<br>減らない停止 → 手順書と用語集: 終わり方 stalled を手順書に書く<br>論点の Issue → 手順書と用語集: 論点の Issue への寄せ方を手順書に書く |

この表は `ndf plan units render` が単位のファイルから書き出すもので、手で書き換えない。3 列目の見出しは「触るファイルが重ならない」だが、並列にしてよいかの判定は関数の単位の重なりで行う。指示と減らない停止は同じ `reviewing.py` の別の関数を変えるので、並列に流れる。見出しの文言と判定の食い違いは #5575 で直す。

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触るファイルのうち大きいものは `adapters/git.py` 1,000 行・`crossreview/cli.py` 994 行・`drive.py` 945 行・`changes.py` 921 行・`leftover.py` 897 行・`journal.py` 868 行。同じファイルを触るタスクが最も多いのは `drive.py` の 9 タスク中 5（Task 2〜6）である。同じ関数を 2 つのタスクが変えるのは 2 か所で、どちらも依存で順序を付けて積み重ねる。`_enter_raised` は Task 2 が `ctx` を渡す形にし、その後に Task 3 が判定役の呼び方を変える。`_prepare_round` は Task 6 が戻り値の受け取りと `Prepared` の組み立てを変え、その後に Task 5 が `first_changed` を使う処理を足す。`tests/domains/crossreview/` に 57 ファイル・1,131 のテストがあり、振る舞いの変化を拾える |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `crossreview/drive.py`（単位「取り込み」「判定役」「指示」「上限」「減らない停止」が触る）、`settings.py`・`cli.py`（「取り込み」「指示」「上限」）、`review-criteria.json` の指示の文（「取り込み」「判定役」「指示」）、`criteria_decide.threat_scope_of`・`threat_lines` と #5304 の同名の関数 | 複数の単位が同じファイルの別の関数を足すので、単位をまたいで重複や置き場の偏りが出やすい。脅威の範囲の関数は、#5304 と後に入る側が 1 か所へ寄せる（設計書の「影響と危険」） |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| #5304（修正担当に設計文書と PR の範囲を渡す変更）が同じファイル（`criteria_decide.py`・`settings.py`・`fixer.py`・`review-criteria.json`）を触る | 単位「指示」を始めるときに `main` を取り込み、#5304 の `threat_scope_of`・`threat_lines` があれば使い、無ければ同じ名前とシグネチャで足す |
| 単位「取り込み」の後、単位「判定役」が入るまでの間は、判定役の回答で一律に minor へ下げる今の処理が新しい重さの行に当たる | 単位「判定役」を単位「取り込み」の直後に置く。スプリントブランチへのマージなので、利用者に届くのはすべての単位がそろった後である |
| 進行中の PR の状態ファイルの行に `decided_severity` が無い | 記録された `severity` のまま扱う（設計書の互換）。単位「取り込み」と「減らない停止」のテストで、前のバージョンの行を含む状態から再開する場面を置く |

## 完了の定義

- [ ] 受け入れ条件 1〜26 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/domains/crossreview plugins/ndf/src/ndf/domains/crossreview -q -n 4` と `bash scripts/check-lint.sh` が通る
- [ ] pr-review・fix・cross-refactoring のテストを含む全体テストが通る（受け入れ条件 26）
- [ ] 実装の PR の本文の「利用者向けの変化」に、このリポジトリの `.ndf/review.json` の `threat_scope` の値が書かれている
