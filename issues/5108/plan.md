# cross-review: 上限で止まった後、新しい材料の無い開き直しで相手役を起動せず前回の結果を返すの実装計画（#5108）

受け入れ条件のハッシュ値: #5108=a4817b8af335

## 関連リンク

- 要求仕様: [issue-5108-requirements.md](./issue-5108-requirements.md)（Issue の本文は報告で、受け入れ条件を持たない）
- 設計書: [issue-5108-design.md](./issue-5108-design.md)
- 詳細設計書: [issue-5108-design-detail.md](./issue-5108-design-detail.md)
- モード: standard（スプリントの 5 件の課題をまとめて設計承認ゲートを通す。conductor の判定）

## 修正対象

詳細設計書の「モジュールマップ」からコピーする。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/crossreview/rounds_decide.py` | `Unjudgeable`・`stopped_rows`・`spent`・`stopped_head`・`handed_known`・`exhausted_detail` と定数 `STOPPED_TEST_SETTINGS`・`HANDED_GIVEN`・`EXHAUSTED_REUSED` を足す |
| `plugins/ndf/src/ndf/domains/crossreview/scope_decide.py` | `same_conditions` を足し、`reusable_record` の比較をそれに任せる |
| `plugins/ndf/src/ndf/domains/crossreview/round_tests.py` | `Approved`・`approved_tests` を足し、`approved_suites`・`approved_env_allow` を消す |
| `plugins/ndf/src/ndf/domains/crossreview/drive_tests.py` | `test_settings` の Git の起動を 1 回にし、`stopped_settings` を足す |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | `_exhausted`・`_reserve_stop` を足し、`_drive_rounds`・`_plan`・`_round_record`・`_judged`・`_summary`・`_no_reserve`・`_keeping` を変える |
| `plugins/ndf/src/ndf/progress/folding.py` | `StepProgress` に欄 `rejections` を足し、`_answered` が変更要求で 1 つ上げる |
| `plugins/ndf/src/ndf/progress/plan_runs.py` | `StageRun` に欄 `rejections` と定数 `REJECTIONS_FLAG` を足し、`pool_args` が `--gate-rejections <回数>` を続ける |
| `plugins/ndf/src/ndf/progress/run.py` | `_prepare`・`_run_step` が `rejections=prog.rejections` を渡す |
| `plugins/ndf/src/ndf/progress/recover.py` | `is_default_review` が `--gate-rejections` の付いた起動も既定と見分ける |
| `plugins/ndf/tests/domains/crossreview/test_crossreview_exhausted_reuse.py` | 新設。設計書のテスト設計の cross-review の行 |
| `plugins/ndf/tests/progress/test_invoke.py` | 既定のレビューの起動に `--gate-rejections` が付くこと |
| `plugins/ndf/tests/progress/test_recover.py` | 再実行の検査が新しい起動の並びを既定と見分けること |
| `plugins/ndf/tests/domains/crossreview/test_crossreview_round_tests.py` | 呼ぶ先を `approved_tests` に変え、`approved_tests`・`stopped_settings` の単体テストを置く（詳細設計書の「設計の結果に無いファイル」） |

## タスク分解

分け方と順番の理由: 機能追加なので、次の順に進める。

1. 今の振る舞いを縛る退行テストを先に置く（T1）。判定を足す前に、次の 2 つを固定する。上限で止まった後でも head や条件が変われば回し直すことと、収束か責了の結果を返すことである
2. 判定が使う部品を作る。次の 3 つは互いを使わないので、どの順でも進められる。記録と数だけで決まる判定（T2）・ラウンドテストの設定の読み込み（T3）・変更要求の回数の受け渡し（T4）である
3. 最後に、部品を組んで前回の止まった結果を返す判定を足す（T5）。T5 は T2・T3 の関数を呼び、#4754 が組み替えた後の `drive._drive_rounds` の形を前提にする

### Task 1: 上限で止まった後の今の開き直しを縛る退行テストを書く

- **対象ファイル:** `plugins/ndf/tests/domains/crossreview/test_crossreview_exhausted_reuse.py`
- **変更内容:** 設計書のテスト設計のうち、今のコードでも通る次の行を書く。相手役の起動を差し替え、起動の数を数える。止まった記録は、(a)・(b)・(c) の実際の停止の経路で作る
  - 上限で止まった後に、次のどれかを変えた起動は回し直す（受け入れ条件 4・5）。head・比較の起点・相手役・MVV・延長枠・`--max-rounds`・ラウンドテストの設定
  - 収束か責了で終わった同じ head は、前回の結果を返す（受け入れ条件 7）
  - `pool` キーの無い記録は、これまでどおり始まる（I2）
- **満たす受け入れ条件:** #5108:7（退行しないことを縛る）
- **進め方:** 書いた行が今のコードで通ることを確かめる。受け入れ条件 1 の行は T5 で書く

### Task 2: 上限で止まった区分を記録から判定する部品を足す

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/crossreview/rounds_decide.py`
  - `plugins/ndf/src/ndf/domains/crossreview/scope_decide.py`
  - `plugins/ndf/tests/domains/crossreview/test_crossreview_exhausted_reuse.py`
- **変更内容:** 詳細設計書の「上限で止まった区分の判定（rounds_decide）」と「レビューの条件の比較（scope_decide）」のとおり。どちらも Git と状態の書き込みを持たない関数で、記録の組み合わせを起動の差し替え無しで縛る。`reusable_record` は比較を `same_conditions` に任せるだけで、収束の結果を返す振る舞いは変えない
- **満たす受け入れ条件:** 無し（T5 が使う部品を作る。両方の詳細設計書の「単体テストの観点」を縛る）
- **進め方:** 単体テストを先に書いて落ちることを確かめる → 実装 → T1 の行と今の `reusable_record` のテストが通ることを確かめる → 整理

### Task 3: ラウンドテストの設定を 1 回の Git の起動で読む

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/crossreview/round_tests.py`
  - `plugins/ndf/src/ndf/domains/crossreview/drive_tests.py`
  - `plugins/ndf/tests/domains/crossreview/test_crossreview_round_tests.py`
- **変更内容:** 詳細設計書の「ラウンドテストの設定の読み込み（round_tests・drive_tests）」のとおり。`approved_tests` と `stopped_settings` の単体テストは `test_crossreview_round_tests.py` に置く。`approved_suites`・`approved_env_allow` を呼んでいたテストは、呼ぶ先を `approved_tests` に変える。`test_settings` の振る舞いは変えない
- **満たす受け入れ条件:** 無し（T5 が使う部品を作る。設計書のテスト設計の決定 1 の (3) の 2 行を縛る）
- **進め方:** `g.blobs` の呼び出しを数えるテストを先に書いて落ちることを確かめる → 実装 → 整理

### Task 4: 工程が変更要求の回数を既定のレビューの起動へ渡す

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/folding.py`
  - `plugins/ndf/src/ndf/progress/plan_runs.py`
  - `plugins/ndf/src/ndf/progress/run.py`
  - `plugins/ndf/src/ndf/progress/recover.py`
  - `plugins/ndf/tests/progress/test_invoke.py`
  - `plugins/ndf/tests/progress/test_recover.py`
- **変更内容:** 詳細設計書の「変更要求の回数の受け渡し（工程の側）」のとおり。`--gate-rejections` は `ndf cross-review run` に既にある引数である。名前のある区分の起動では、今は延長枠に足さない。そのため、この単位だけを先にマージしても cross-review の振る舞いは変わらない
- **満たす受け入れ条件:** #5108:3（工程の側。変更要求で回数が上がり、開き直しで変わらず、起動に付くこと）
- **進め方:** 設計書のテスト設計の 3・I3 の行と決定 2 の行を先に書いて落ちることを確かめる → 実装 → `uv run pytest tests/progress -q` → 整理

### Task 5: 上限で止まった後、新しい材料の無い開き直しで前回の止まった結果を返す

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/crossreview/drive.py`
  - `plugins/ndf/tests/domains/crossreview/test_crossreview_exhausted_reuse.py`
- **変更内容:** 詳細設計書の「判定の順序と記録への書き込み（drive）」のとおり。設計書のテスト設計の cross-review の行のうち、T1 で書かなかった行（受け入れ条件 1・2・3 の cross-review の側・4 の欠け・I2 の注意）を足す。記録へ書く `handed_given` と `stopped_test_settings` は、ラウンドの記録と同じ保存で確定させる
- **満たす受け入れ条件:** #5108:1・#5108:2・#5108:3・#5108:4・#5108:5・#5108:6・#5108:7
- **進め方:** 足す行が今のコードで落ちることを確かめる → 実装 → テストを流す → 整理。テストは、#5042 の受け入れ条件 5 のテストを含めて `uv run pytest tests/domains/crossreview tests/progress -q` で流す

## レビューの単位

分け方の理由: 見込みの差分が合わせて 1,290 行で、上限の 1,000 行を超える。そのため、タスクの依存の向きで 4 つに分けた。判定の部品（T2）・設定の読み込み（T3）・工程の側の受け渡し（T4）を先に作り、それらを組む判定（T5）を最後にする。退行テスト（T1）は、判定の部品と同じ新設のテストのファイルに書くので、同じ単位にした。どの単位も、終えた時点で今のテストが通り、cross-review と工程の振る舞いは T5 まで変わらない。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 退行テストと判定の部品 | Task 1・2 | 5108:7 | 490 | 1 | 無し | 2 |  |
| ラウンドテストの設定を 1 回の Git で読む | Task 3 | 無し | 190 | 2 | 引き継いだ補助のファイルを外す（#5121。同じテストのファイル test_crossreview_round_tests.py を変える。小さい #5121 の直しを先に入れる） | 6 |  |
| 変更要求の回数を渡す | Task 4 | 5108:3 | 110 | 1 | 無し | 3 |  |
| 上限で止まった結果を返す | Task 5 | 5108:1・5108:2・5108:3・5108:4・5108:5・5108:6・5108:7 | 500 | 3 | 退行テストと判定の部品（rounds_decide・scope_decide に足す判定の関数を呼び、同じテストのファイルに行を足す）、ラウンドテストの設定を 1 回の Git で読む（drive_tests.stopped_settings と 1 回で読む test_settings を呼ぶ）、PR の head の反映を待つ（#4754。同じ drive._drive_rounds を変え、#4754 が組み替えた後の形を前提にする） | 7 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 退行テストと判定の部品、変更要求の回数を渡す | 退行テストと判定の部品: main のマージだけの差分を判定から外す（#4721）、PR の head の反映を待つ（#4754）、ラウンドテストの設定を 1 回の Git で読む、変更要求の回数を渡す、引き継いだ補助のファイルを外す（#5121）<br>変更要求の回数を渡す: main のマージだけの差分を判定から外す（#4721）、PR の head の反映を待つ（#4754）、退行テストと判定の部品、ラウンドテストの設定を 1 回の Git で読む、上限で止まった結果を返す、引き継いだ補助のファイルを外す（#5121） | 無し |
| 2 | ラウンドテストの設定を 1 回の Git で読む | ラウンドテストの設定を 1 回の Git で読む: main のマージだけの差分を判定から外す（#4721）、PR の head の反映を待つ（#4754）、退行テストと判定の部品、変更要求の回数を渡す | 引き継いだ補助のファイルを外す（#5121） → ラウンドテストの設定を 1 回の Git で読む: 同じテストのファイル test_crossreview_round_tests.py を変える。小さい #5121 の直しを先に入れる |
| 3 | 上限で止まった結果を返す | 上限で止まった結果を返す: main のマージだけの差分を判定から外す（#4721）、変更要求の回数を渡す | 退行テストと判定の部品 → 上限で止まった結果を返す: rounds_decide・scope_decide に足す判定の関数を呼び、同じテストのファイルに行を足す<br>ラウンドテストの設定を 1 回の Git で読む → 上限で止まった結果を返す: drive_tests.stopped_settings と 1 回で読む test_settings を呼ぶ<br>PR の head の反映を待つ（#4754） → 上限で止まった結果を返す: 同じ drive._drive_rounds を変え、#4754 が組み替えた後の形を前提にする |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触る実装のファイルは 9 つで、最大は `run.py`（1,000 行）と `drive.py`（988 行）。5 つのタスクのうち同じ実装のファイルを触るタスクは無い。読むテストは `drive.py` が 20 本、`rounds_decide.py` が 8 本、`round_tests.py` が 4 本ある。判定の部品を `rounds_decide.py`・`scope_decide.py` へ純粋な関数で置く設計なので、`drive.py` へ足すのは順序を組む関数 1 つで済む |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `drive.py` の `_drive_rounds` の起動の始めと、前回の結果を返す 2 つの経路、`round_tests.py` の設定の読み込みと引き継ぎ | `_drive_rounds` は #4754 の単位も変え、`round_tests.py` は #5121 の単位も変える。単位をまたいで同じ関数とファイルに判定が並ぶので、合わせた後の重複を見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| T5 が #4754 と同じ `drive._drive_rounds` を変える | T5 の単位を #4754 の単位の後に流す（単位のファイルの `after`）。詳細設計書は #4754 の後の `_drive_rounds(run, launch, reader_for, sleep)` の形を前提にしている |
| T3 が #5121 と同じ `test_crossreview_round_tests.py` を変える | T3 の単位を #5121 の単位の後に流す。`round_tests.py` の中では触る関数が交わらない（#5121 は `select`、T3 は設定の読み込み） |

## 完了の定義

- [ ] 受け入れ条件（#5108:1〜7）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 受け入れ条件 6 は、#5042 の受け入れ条件 5 のテストが通ることで確かめ、その結果を実装の PR に残す
- [ ] 設計書のテスト設計の各行に、対応するテストがある
- [ ] `uv run pytest tests/domains/crossreview tests/progress -q` が通る
