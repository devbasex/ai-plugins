# 設計承認ゲートの変更要求: 指摘が直す担当へ届き、直さないまま同じ設計で承認ゲートへ戻らないようにする実装計画（#4431）

受け入れ条件のハッシュ値: #4431=40d06dc9b8cf

## 関連リンク

- 要求仕様: [issue-4431-requirements.md](./issue-4431-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/4431 ）。受け入れ条件は `4431:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-4431-design.md](./issue-4431-design.md)・詳細設計書: [issue-4431-design-detail.md](./issue-4431-design-detail.md)
- モード: `standard`（スプリントの課題が 5 件あり、工程の起動指示・承認ゲートの待ち・cross-review の結果の形を変えるため）

## 修正対象

詳細設計書の「モジュールマップ」と、構成要素ごとの関数の仕様から引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/progress/plan_runs.py` | `change_request_inputs`・`write_change_request` を新設する。`StageRun.env` から指摘の環境変数を外し、定数 `NOTES_ENV` を消す（設計書の決定 1・2） |
| `plugins/ndf/src/ndf/progress/invoke.py` | `prepare_plan` が入力に `change_request` を足す。`_written_plan` が `write_findings` の隣で `write_change_request` を呼ぶ |
| `plugins/ndf/src/ndf/contracts/worker_kinds.py` | `input_notes` と型 `InputNote` を新設し、作業の定義の `when_input` を読んで確かめる |
| `plugins/ndf/contracts/worker/kinds.json` | 作業 `design`・`design-check-fix` の `optional_inputs` に `change_request`、`when_input` に読む指示と記録の契約を足す |
| `plugins/ndf/src/ndf/progress/gate/entry.py` | `_inputs_of`・`_outputs_of`・`work_prompt`・`work_argv`・`WorkHandoff`・`_work_handoff`・`_cmd_work` が `when_input` の指示と足す出力を運ぶ |
| `plugins/ndf/src/ndf/core/change_request.py`（新設） | 処理の記録の形の確かめ（`check_items`）・秘匿（`guard_items`・`publisher_guard`）・cross-review の行からの組み立て（`from_fixer`）、型 `Guard`・定数 `OUTPUT_KEY` |
| `plugins/ndf/src/ndf/core/worker_outcome.py` | `guard_change_request` を新設し、結果ファイルの `outputs.change_request` を形の確かめと秘匿に通す |
| `plugins/ndf/src/ndf/core/worker.py` | `_cmd_run` が `require_outputs` の直後に、作業場所のリモートの GitHub クライアントで組んだ `publisher_guard` を渡して `guard_change_request` を呼ぶ |
| `plugins/ndf/src/ndf/domains/crossreview/fixer.py` | `_fix_prompt` が結果の見本に `fixed_part`・`deferred_part` を足す。`_fix_record` が形を確かめて伏せてから取り込む。`FixRun.guard` を新設する |
| `plugins/ndf/src/ndf/domains/crossreview/journal.py` | `FindingJournal.apply_fix` が `fixed_part`・`deferred_part` を行に残す |
| `plugins/ndf/src/ndf/domains/crossreview/cli.py` | `cmd_run` が `--findings` に今回の変更要求の指摘（id は詳細設計の `request_id` の形）があるときだけ、その id の行から `outputs.change_request` を出す |
| `plugins/ndf/src/ndf/progress/run_approval.py` | `change_request_verdict`・型 `Verdict`・`Hands.hold_change_request` を新設し、`prior_approval` が変更要求の世代で判定して止める |
| `plugins/ndf/src/ndf/progress/run.py` | `Driver.hold_change_request` を新設し、`_failed_with` が流し直しの起点 `reopen_from` をイベントに載せる |
| `plugins/ndf/src/ndf/progress/folding.py` | `StepProgress._answered` が変更要求の `seen.head` を残し、`_failed`・`_started` が起点から承認ゲートまでを未了に戻す。`_handler_steps` を新設する |
| `plugins/ndf/src/ndf/progress/gate/asking.py` | `change_request_lines` を新設し、`question`・`material` に直した指摘と見送りの理由を載せる |
| `plugins/ndf/tests/progress/test_change_request_notes.py`（新設） | 変更要求を記録したステートマシンから工程の作業を組むテスト（設計書のテスト設計の 1〜5） |
| `plugins/ndf/tests/core/test_change_request.py`（新設） | `core/change_request.py` の単体テスト。設計書の表に無いファイルで、足す理由は Task 3 にある |
| `plugins/ndf/tests/core/test_worker_outcome.py`・`plugins/ndf/tests/domains/crossreview/test_crossreview_journal.py`・`plugins/ndf/tests/domains/crossreview/test_crossreview_fixer_sessions.py` | 既存のテストのファイルに、秘匿と cross-review の処理の記録のテストを足す。足す理由は Task 3・Task 4 にある |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

分け方と順番の理由: 種類は不具合なので、最初に、変更要求の後の設計の worker の起動指示に指摘が入らないことを再現するテストを置く。続くタスクは詳細設計の 4 つの構成要素に合わせ、依存の向きの順に並べる。順は、指摘を渡す入口 → 処理の記録の形と秘匿の共有部品 → それを使う cross-review → 記録を読む承認ゲートの待ちである。承認ゲートの待ちは、渡す入口（`when_input` が指摘を受ける担当を決める）と共有部品（`check_items`）の両方を使うので最後に置く。cross-review の経路と承認ゲートの待ちは互いに依存しないが、どちらも共有部品の後に来る。

### Task 1: 変更要求の後の設計の worker の起動指示に指摘が入らない不具合の再現テスト

- **対象ファイル:** `plugins/ndf/tests/progress/test_change_request_notes.py`
- **変更内容:** `documentation` の工程「設計」の承認ゲートで変更要求を記録したステートマシンから、設計の worker の起動指示を組む。入力の欄に `change_request` と指摘ファイルのパスがあることを縛るテストを書く（設計書のテスト設計の 1）
- **満たす受け入れ条件:** 4431:1・4431:5
- **進め方:** 失敗するテストを書き、直す前のコードで落ちることを確かめてコミットする

### Task 2: 指摘ファイルを書き、文書を直す worker の起動指示と結果の契約に載せる

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan_runs.py`・`plugins/ndf/src/ndf/progress/invoke.py`・`plugins/ndf/src/ndf/contracts/worker_kinds.py`・`plugins/ndf/contracts/worker/kinds.json`・`plugins/ndf/src/ndf/progress/gate/entry.py`・`plugins/ndf/tests/progress/test_change_request_notes.py`
- **変更内容:** 詳細設計の「指摘ファイルと入力 `change_request`」と「作業の定義の `when_input`」のとおりにする。指摘ファイル `change-request.md` を `values.json` と同じ保存先に書き、作業 `design`・`design-check-fix` の入力に載せる。値があるときだけ `when_input` の指示を入力の行の直後に置き、`change_request` を結果の契約（outputs の行と `--require-output`）に足す。環境変数 `NDF_STAGE_NOTES` をやめる（決定 2）
- **満たす受け入れ条件:** 4431:1・4431:2・4431:4・4431:5
- **進め方:** 失敗するテスト（設計書のテスト設計の 1・2・4。工程「ドキュメントレビュー」の変更要求の後の設計の検査の直しの起動指示、指摘の無い初回と `retry` の起動指示と引数が変更の前と同じ文字列）→ 通す最小の実装（Task 1 のテストも通る）→ 整理

### Task 3: 処理の記録の形の確かめと秘匿を共有の部品にし、`ndf worker run` で通す

- **対象ファイル:** `plugins/ndf/src/ndf/core/change_request.py`・`plugins/ndf/src/ndf/core/worker_outcome.py`・`plugins/ndf/src/ndf/core/worker.py`・`plugins/ndf/tests/core/test_change_request.py`・`plugins/ndf/tests/core/test_worker_outcome.py`
- **変更内容:** 詳細設計の「処理の記録の形の確かめと秘匿」のとおりにする。形の確かめ → `run_log.redact` → `Publisher.guarded` の順で通し、照会に失敗したら本文を保存せず `withheld` の項目にする。形の誤りは欠け（`gaps`）にする。単体テストは設計書の表に無い 2 つのファイルへ置く。理由は 2 つある。`core/change_request.py` の単体テストは同じ層の `tests/core/` に置くのが既存の並びである。`test_change_request_notes.py` に置くと、Task 2 の単位と同じファイルを触って並列に流れなくなる。`guard_change_request` のテストは、`worker_outcome` の既存のテストのファイルに足す
- **満たす受け入れ条件:** 4431:3
- **進め方:** 失敗するテスト（詳細設計の単体テストの観点。`finding`・`reason` に秘密の形の値と非公開のリポジトリへの参照を入れたときに生の値が残らない、照会の失敗で `withheld`、理由の無い `deferred` は形の確かめで止まる）→ 通す最小の実装 → 整理

### Task 4: cross-review の直す担当の処理の記録を結果に出す

- **対象ファイル:** `plugins/ndf/src/ndf/core/change_request.py`・`plugins/ndf/src/ndf/progress/plan_runs.py`（`write_findings` だけ）・`plugins/ndf/src/ndf/domains/crossreview/fixer.py`・`plugins/ndf/src/ndf/domains/crossreview/journal.py`・`plugins/ndf/src/ndf/domains/crossreview/cli.py`・`plugins/ndf/tests/domains/crossreview/test_crossreview_journal.py`・`plugins/ndf/tests/domains/crossreview/test_crossreview_fixer_sessions.py`
- **変更内容:** 詳細設計の「cross-review の処理の記録」のとおりにする。変更要求の指摘の id をイベントごとの `request_id`（工程の id と世代）にし、`from_fixer` を足し、直す担当の結果の形に `fixed_part`・`deferred_part` を足して、初めて保存する `_fix_record` で伏せる。`cmd_run` が `outputs.change_request` を出す。テストは、ジャーナルと直す担当の既存のテストのファイルに足す（`test_change_request_notes.py` を触らず、Task 2 の単位と並列に流すため）
- **満たす受け入れ条件:** 4431:2・4431:3
- **進め方:** 失敗するテスト（設計書のテスト設計の「決定 3 の cross-review の一部の直し」と秘匿処理の cross-review の欄。`fixed_part` だけの結果を取り込まない）→ 通す最小の実装 → 整理

### Task 5: 変更要求の後の承認ゲートの待ちで、記録と head を確かめて止める

- **対象ファイル:** `plugins/ndf/src/ndf/progress/run_approval.py`・`plugins/ndf/src/ndf/progress/run.py`・`plugins/ndf/src/ndf/progress/folding.py`・`plugins/ndf/src/ndf/progress/gate/asking.py`・`plugins/ndf/tests/progress/test_change_request_notes.py`
- **変更内容:** 詳細設計の「承認ゲートの待ちの判定と停止」のとおりにする。`change_request_verdict` が決定 3 の表の 5 行で質問するか止めるかを決め、止めるときは工程を `incomplete` で失敗にして流し直しの起点を載せる。打ち直しで起点から承認ゲートまでを未了に戻す。質問の文と承認資料に直した指摘と見送りの理由を載せる
- **満たす受け入れ条件:** 4431:3
- **進め方:** 失敗するテスト（設計書のテスト設計の 3。実際の worker の結果ファイルに書いた記録が `ndf worker run` と工程を通って承認ゲートの待ちまで届くこと、前の世代の結果にだけ記録があるときに止まること、`documentation` の工程「設計」で `deferred` から質問へ進むこと）→ 通す最小の実装 → 整理

## レビューの単位

分け方の理由: 見込みの差分は合わせて約 1,300 行で 1,000 行を超えるので、タスクの依存の向きで 4 つの単位に分ける。指摘を渡す入口（Task 1・2）と、処理の記録の形と秘匿の共有部品（Task 3）は互いに依存しないので、最初に並列に流す。Task 1 の再現テストは、それを通す Task 2 と同じ単位にする（単位は単独でテストが通る必要がある）。cross-review の経路（Task 4）は共有部品の型と確かめを使うので、その後に流す。#4987 の単位「再レビューが返せなかった理由」も `crossreview/cli.py` の `cmd_run` を変えるので、その後にも置く。承認ゲートの待ち（Task 5）は、入口が決める指摘を受ける担当（`when_input`）と、共有部品の `check_items` の両方を使うので、2 つの単位の後に流す。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 指摘を担当へ渡す | Task 1・2 | 4431:1・4431:2・4431:4・4431:5 | 350 | 1 | 無し | 1 |  |
| 処理の記録の形と秘匿 | Task 3 | 4431:3 | 280 | 1 | 無し | 2 |  |
| cross-review の処理の記録 | Task 4 | 4431:2・4431:3 | 220 | 3 | 処理の記録の形と秘匿（cross-review の直す担当の結果を、共有の部品の形の確かめと秘匿のインターフェース（Guard・check_items）で取り込む。同じ core/change_request.py に from_fixer を足す）、再レビューが返せなかった理由（#4987。同じ crossreview/cli.py の cmd_run に、結果の outputs の項目を足す） | 9 |  |
| 承認ゲートの前で止める | Task 5 | 4431:3 | 360 | 2 | 指摘を担当へ渡す（流し直しの起点（_handler_steps）を作業の定義の when_input から選ぶ。同じ test_change_request_notes.py に工程の入口からのテストを足す）、処理の記録の形と秘匿（承認ゲートの待ちの判定が、記録の形を共有の部品の check_items で確かめ、worker の結果を秘匿した値で読む） | 5 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 指摘を担当へ渡す、処理の記録の形と秘匿 | 指摘を担当へ渡す: 処理の記録の形と秘匿、cross-review の処理の記録、設計 PR を別のブランチから出す（#4912）、反映と承認の前の確認が設計 PR のブランチを読む（#4912）、再レビューが返せなかった理由（#4987）、直した head を再レビューする（#4987）、確認の記録と詳細のファイル（#5392）、公開前の検査の部品（#5392）、欠けの前に直しを残す（#5392）、やり直しで直しを補う（#5392）、やり直しで宛先へ送る（#5392）、再レビューの解消と消す時点（#5392）<br>処理の記録の形と秘匿: 指摘を担当へ渡す、設計 PR を別のブランチから出す（#4912）、反映と承認の前の確認が設計 PR のブランチを読む（#4912）、再レビューが返せなかった理由（#4987）、直した head を再レビューする（#4987）、確認の記録と詳細のファイル（#5392）、公開前の検査の部品（#5392）、欠けの前に直しを残す（#5392）、やり直しで直しを補う（#5392）、やり直しで宛先へ送る（#5392）、再レビューの解消と消す時点（#5392） | 無し |
| 2 | 承認ゲートの前で止める | 承認ゲートの前で止める: cross-review の処理の記録、設計 PR を別のブランチから出す（#4912）、反映と承認の前の確認が設計 PR のブランチを読む（#4912）、再レビューが返せなかった理由（#4987）、直した head を再レビューする（#4987）、確認の記録と詳細のファイル（#5392）、公開前の検査の部品（#5392）、欠けの前に直しを残す（#5392）、やり直しで直しを補う（#5392）、やり直しで宛先へ送る（#5392）、再レビューの解消と消す時点（#5392） | 指摘を担当へ渡す → 承認ゲートの前で止める: 流し直しの起点（_handler_steps）を作業の定義の when_input から選ぶ。同じ test_change_request_notes.py に工程の入口からのテストを足す<br>処理の記録の形と秘匿 → 承認ゲートの前で止める: 承認ゲートの待ちの判定が、記録の形を共有の部品の check_items で確かめ、worker の結果を秘匿した値で読む |
| 3 | cross-review の処理の記録 | cross-review の処理の記録: 指摘を担当へ渡す、承認ゲートの前で止める、反映と承認の前の確認が設計 PR のブランチを読む（#4912）、直した head を再レビューする（#4987）、確認の記録と詳細のファイル（#5392）、公開前の検査の部品（#5392）、欠けの前に直しを残す（#5392）、やり直しで直しを補う（#5392）、やり直しで宛先へ送る（#5392）、再レビューの解消と消す時点（#5392） | 処理の記録の形と秘匿 → cross-review の処理の記録: cross-review の直す担当の結果を、共有の部品の形の確かめと秘匿のインターフェース（Guard・check_items）で取り込む。同じ core/change_request.py に from_fixer を足す<br>再レビューが返せなかった理由（#4987） → cross-review の処理の記録: 同じ crossreview/cli.py の cmd_run に、結果の outputs の項目を足す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るコードで大きいのは `run.py`（1000 行）・`entry.py`（912 行）・`invoke.py`（940 行）・`asking.py`（819 行）・`crossreview/cli.py`（949 行）で、変える箇所はどれも関数 1〜7 個。5 タスクのうち同じコードのファイルを触るタスクは無く（`core/change_request.py` を Task 3・4 が触るのは新設のファイル）、同じテストのファイルを触るのは Task 1・2・5 の 3 つ（60%）。覆うテストは、`run` を読み込むテストのファイルが 39 本（779 件）、`gate.asking` が 25 本（626 件）、`invoke` が 60 本（1221 件）ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `progress/folding.py` の未了に戻す処理（この課題の `_handler_steps` と既存の `_reopened_steps`）、`progress/invoke.py` の差し込みと入力を組む処理 | `folding.py` は #4912・#5392 の単位も、`invoke.py` は #4912・#4987 の単位も触る。戻すステップの選び方と、プランへ値を渡す処理が、単位ごとに別の形で足されていないかを、単位をまたいで見る候補にする |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `progress/run.py` は今 1000 行で、`Driver.hold_change_request` を足すと NDF のモジュールの 1,000 行の目安を超える（`domains/release/land_*.py` の冒頭の注記が同じ目安で分けた前例） | Task 5 のリファクタリングのステップで、`run.py` の中の `Driver` に依存しない部分を同じパッケージの別モジュールへ移して目安に収める。移したファイルは Task 5 の「変更内容」に理由を添えて足す |

## 完了の定義

- [ ] 受け入れ条件 4431:1〜5 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 単位ごとに `cross-review` が収束し、スプリントの完了判定がすべての受け入れ条件を照合して通る（詳しくは `quality-gates`）
