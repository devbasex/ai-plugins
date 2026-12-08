# プランの CI の待ち: 分割した pytest のジョブの落ちをテストの落ちとして読み、CI の修正へ進む実装計画（#4605）

受け入れ条件のハッシュ値: #4605=84040dda2d30

## 関連リンク

- 要求仕様: [issue-4605-requirements.md](./issue-4605-requirements.md)。課題は https://github.com/devbasex/ai-plugins/issues/4605 である。受け入れ条件は `4605:<番号>` で指す。番号は要求仕様書の受け入れ条件（取り消し線の無いもの）の番号である
- 設計書: [issue-4605-design.md](./issue-4605-design.md)、詳細設計書: [issue-4605-design-detail.md](./issue-4605-design-detail.md)
- モード: `standard`（CI の待ちの結果が変わり、スプリントの課題が 6 件あるため）

## 修正対象

詳細設計書の「モジュールマップ」と、構成要素ごとの関数の仕様からコピーする。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/testing/declared.py` | `JobRef`・`CiJobs`・`ci_jobs_of` を新設し、設定の本文から suite の `ci_jobs` をテストとテストでないものに分けて読む |
| `plugins/ndf/src/ndf/adapters/ci.py` | `workflow_checks`（ジョブ ID → チェックの名前）・`_job_pattern`（式を含む名前の照合の形）・`test_checks`（設計書の決定 1 の規則）を新設する。`read`・`split_failed`・`Classifier`・`is_test_check` に `named` を足し、設定から決めた名前を分割の番号を保って分類する |
| `plugins/ndf/src/ndf/ci_setup.py` | `_job_checks` を `workflow_checks` の値の集合にする（振る舞いは変えない） |
| `plugins/ndf/src/ndf/adapters/github.py` | `GitHub.files_in` を新設し、1 つのコミットの複数のファイルを 1 回の GraphQL の要求で読む |
| `plugins/ndf/src/ndf/ci_cli.py` | `HeadReader` に `always_tests`・`_tests_at` と `_tests_for` を足し、落ちた必須のチェックがあるときだけテストのチェックを決める。`_watch` は分類に `reader.tests` を使い、`_report` は引数 `tests` を受ける |
| `.ndf/project.json` | `pytest-ndf` の `ci_jobs` を `.github/workflows/pytest.yml#pytest-shard`、`pytest` を `.github/workflows/pytest.yml#pytest` にする |
| `plugins/ndf/tests/testing/test_declared_test_checks.py`（新設） | `ci_jobs_of`・`workflow_checks`・`_job_pattern`・`test_checks` のテスト |
| `plugins/ndf/tests/adapters/test_ci_cli_watch_tests.py`（新設） | `ndf ci watch --required-key` がテストのチェックを決めるテスト |

`GitHub.files_in` のテストは、既存の `plugins/ndf/tests/adapters/test_github_files_at.py` に足す。詳細設計の新設のテストのファイルには入っていない。対になる `files_at` のテストと同じ、差し替え用のヘルパーを使えるためである。

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない。数えるコマンドは次のとおりである。

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'
```

## タスク分解

分け方と順番の理由: 種類は不具合なので、最初に再現テストを置く。分割した pytest のジョブの落ちを、CI の待ちが `check_failed` と読む食い違いの再現である。次に、2 つのタスクを互いに依存せずに作る。GitHub を呼ばない判定（設定とワークフローからテストのチェックを決める）と、ファイルを読む adapter の関数である。最後に `HeadReader` が両方を使ってテストのチェックを決め、ai-plugins の設定を書き換える。

判定を GitHub から切り離して先に作るのは、確かめやすくするためである。設計書のテスト設計の決定 1 の行の多くを、ワークフローの本文を直接与えて確かめられる。ほかの課題との順序は、下の「レビューの単位」に書く。

### Task 1: 分割した pytest のジョブの落ちを CI の待ちが `check_failed` と読む不具合の再現テスト

- **対象ファイル:** `plugins/ndf/tests/adapters/test_ci_cli_watch_tests.py`
- **変更内容:** ai-plugins の設定（書き換え後）と `pytest.yml` の形を、読んでいるコミットの中身として与える。足すテストは、`ndf ci watch --required-key=ci.required_checks` を打つ。`pytest (1/6)` の落ちを `test_failed` と読み、結果の項目の `test` が真になることを縛る
- **満たす受け入れ条件:** 4605:1・4605:2
- **進め方:** 失敗するテストを書く。#5041 をマージした後のコードで落ちる（`check_failed` になる）ことを確かめて、コミットする

### Task 2: 設定の `ci_jobs` とワークフローのジョブから、必須のチェックのうちテストを走らせるものを決める

- **対象ファイル:** `plugins/ndf/src/ndf/testing/declared.py`・`plugins/ndf/src/ndf/adapters/ci.py`・`plugins/ndf/src/ndf/ci_setup.py`・`plugins/ndf/tests/testing/test_declared_test_checks.py`
- **変更内容:** 詳細設計の 2 つの節のとおりに足す。「設定から suite の `ci_jobs` を読む」と「ジョブのチェックの名前とテストのチェックの判定」である。テスト以外の suite が指すすべてのジョブ（テストの候補と別のファイル・別のワークフローのものを含む）を、照合の対象として別に集める。テストとテスト以外の suite が同じジョブを指せば、指定の形によらずそのジョブをテストの候補から除く。必須のチェックの名前がテストの候補とテスト以外のジョブの両方に当たれば、テストとして分類しない。`read`・`split_failed`・`Classifier`・`is_test_check` に `named` を足す。`ci_setup._job_checks` は `workflow_checks` へ寄せる
- **満たす受け入れ条件:** 4605:1・4605:4・4605:5
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは、設計書のテスト設計の行を `test_checks` の入力で書く（決定 1 の 8 行、5（lint だけが必須）、4、5）。詳細設計の `test_checks` の異常の列（テストと lint が同じ `<ファイル>#<ジョブ ID>` を指す）と、`named` が真のときに名指しの分割だけをテストと数えるテストも足す。`ci_setup._job_checks` は今のテストを変えずに通す

### Task 3: 1 つのコミットの複数のファイルを 1 回の GraphQL の要求で読む

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/github.py`・`plugins/ndf/tests/adapters/test_github_files_at.py`
- **変更内容:** 詳細設計の「1 つのコミットの複数のファイルを読む」のとおり `GitHub.files_in` を足す。照会の失敗は最初の `Unread.error` を上げる
- **満たす受け入れ条件:** 無し（設計書の決定 2 の「読み方と回数」。条件は Task 4 で確かめる）
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは、4 つのパスを 1 回の要求で読む・無いファイルは None・照会の失敗で `GitHubError` の 3 つである

### Task 4: CI の待ちが、落ちた必須のチェックを見つけたときだけ読んでいるコミットからテストのチェックを決める

- **対象ファイル:** `plugins/ndf/src/ndf/ci_cli.py`・`.ndf/project.json`・`plugins/ndf/tests/adapters/test_ci_cli_watch_tests.py`
- **変更内容:** `HeadReader`・`_watch`・`_report` を変える。詳細設計の「CI の待ちがテストのチェックを決める」のとおりである（設計書の決定 2）。ai-plugins の設定の `ci_jobs` をジョブ ID で指す（設計書の「このリポジトリだけの事情」）
- **人の承認が必要な操作（共通原則 C7）:** このタスクは、既存の利用者の設定 `.ndf/project.json` の `test.suites` を書き換える。書き換えるのは `pytest-ndf` の `ci_jobs` を `.github/workflows/pytest.yml#pytest-shard` に、`pytest` の `ci_jobs` を `.github/workflows/pytest.yml#pytest` にする 2 か所である。新しい承認の工程は足さない。変更は実装の中でコミットし、この変更を含む既存の承認ゲート（リリース承認ゲート）では、MVV 判定による自動の承認を使わず、人が承認する。承認資料には、C7 に当たることと、書き換える前と後の値を載せる
- **満たす受け入れ条件:** 4605:1・4605:2・4605:3・4605:4・4605:5
- **進め方:** 失敗するテスト → 通す最小の実装（Task 1 のテストも通る）→ 整理。失敗するテストは、設計書のテスト設計の 1・2・4、1（ai-plugins の設定の書き換え）、決定 2 の 5 行である。受け入れ条件 3（テンプレートの行き先）は、既存のテストを変えずに通すことで確かめる。そのテストは `plugins/ndf/tests/support/impl_plan_shape.py` の形を確かめる

## レビューの単位

分け方の理由: Task 3 だけを先の単位に分け、ほかの課題を待たずに着手できるようにする。Task 3 が変えるのは `adapters/github.py` の `GitHub.files_in` とそのテストだけで、#5041 と #4604 の変更箇所と重ならないためである。Task 3 の単位は受け入れ条件を満たさないが、Task 4 がこの関数を使うので、後の単位が待つ。

残りの Task 1・2・4 は 1 つの単位にする。見込みの差分は 510 行で、目安の 400 行は超えるが、上限の 1,000 行を下回る。判定の部品（Task 2）だけを先にマージしても呼び手が無く、受け入れ条件を 1 つも満たせないためである。この単位は、次の 2 つの単位がマージされた後に始める。

- #5041 の単位: `--required-key` の経路と `HeadReader._project_at` を使い、同じ `ci_cli.py` の `HeadReader`・`_watch` を触るため
- #4604 の単位: 同じ `adapters/ci.py` の `Classifier.cause` を変えるため

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 つのコミットの複数のファイルを 1 回の GraphQL の要求で読む | Task 3 | 無し | 60 | 1 | 無し | 4 |  |
| テストのチェックを待つコミットから決める | Task 1・2・4 | 4605:1・4605:2・4605:3・4605:4・4605:5 | 510 | 2 | 必須のチェックの並びを待つコミットの設定から読む（#5041。テストのチェックを決める処理は、#5041 が足す --required-key の経路と、HeadReader が SHA ごとに覚えた設定（_project_at）の上に載る。同じ ci_cli.py の HeadReader・_watch も触る）、必須のチェックが現れないときに衝突を読む（#4604。どちらも adapters/ci.py の Classifier.cause を変える。#4604 が missing の読み分けを足した後に、#4605 がテストのチェックの分類を足す）、1 つのコミットの複数のファイルを 1 回の GraphQL の要求で読む（Task 4 の HeadReader._tests_for は、同じ SHA で読み取り済みの設定の ci_jobs を参照し、ci_jobs が指すワークフローだけを GitHub.files_in でまとめて読む） | 8 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 1 つのコミットの複数のファイルを 1 回の GraphQL の要求で読む | 1 つのコミットの複数のファイルを 1 回の GraphQL の要求で読む: 後の skipped が先の落ちを隠さない（#3594）、Draft の読み取りと解除の部品（#4594）、ndf ci merge の Draft の解除と待ち（#4594）、工程のチェックの待ちと手順書（#4594）、必須のチェックが現れないときに衝突を読む（#4604）、必須のチェックの並びを待つコミットの設定から読む（#5041）、関連テストの suite の選び方を縛る（#5114） | 無し |
| 2 | テストのチェックを待つコミットから決める | テストのチェックを待つコミットから決める: 後の skipped が先の落ちを隠さない（#3594）、Draft の読み取りと解除の部品（#4594）、ndf ci merge の Draft の解除と待ち（#4594）、工程のチェックの待ちと手順書（#4594）、関連テストの suite の選び方を縛る（#5114） | 必須のチェックの並びを待つコミットの設定から読む（#5041） → テストのチェックを待つコミットから決める: テストのチェックを決める処理は、#5041 が足す --required-key の経路と、HeadReader が SHA ごとに覚えた設定（_project_at）の上に載る。同じ ci_cli.py の HeadReader・_watch も触る<br>必須のチェックが現れないときに衝突を読む（#4604） → テストのチェックを待つコミットから決める: どちらも adapters/ci.py の Classifier.cause を変える。#4604 が missing の読み分けを足した後に、#4605 がテストのチェックの分類を足す<br>1 つのコミットの複数のファイルを 1 回の GraphQL の要求で読む → テストのチェックを待つコミットから決める: Task 4 の HeadReader._tests_for は、同じ SHA で読み取り済みの設定の ci_jobs を参照し、ci_jobs が指すワークフローだけを GitHub.files_in でまとめて読む |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るコードの行数は `ci_cli.py` 984 行・`ci_setup.py` 984 行・`adapters/ci.py` 889 行・`github.py` 989 行・`declared.py` 72 行。どのファイルも変えるのは新設の関数か 1〜3 つの関数で、追加は数十行である。同じコードのファイルを複数のタスクが触ることは無い（テストのファイルは Task 1・4 の 2 つ、4 タスク中 50%）。覆うテストは `test_ci_cli*.py` 371 件・`test_ci.py` 54 件・`test_github*.py` 248 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `github.py` の GraphQL の読み取りの関数の形と、`ci_cli.py` の大きさ | この課題の `files_in` と #4594 の `required_rollup`・`ready_event_at` が、同じ形（1 回の GraphQL の要求で読み、失敗を `GitHubError` で上げる）で足される。`ci_cli.py` は #4594・#5041 も触り、1,000 行を超える |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| これまで `--test` が渡らなかったので、`ci-before-review` の後の `repeat-check-before-review` の経路は実際には通っていない（設計書の「壊れうる箇所」） | テストではテンプレートの行き先だけを縛る。リリースの後、テストの落ちたユニットで経路が最後まで進むかを見る |

## 完了の定義

- [ ] 受け入れ条件 4605:1〜5 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] #5041 の単位の後にマージされている
