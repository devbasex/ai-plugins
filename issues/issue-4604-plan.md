# CI の待ち: マージ先と衝突した PR では、ほかのチェックが一覧にあっても「衝突」と返す実装計画（#4604）

受け入れ条件のハッシュ値: #4604=725b4e72edea

## 関連リンク

- 要求仕様: [issue-4604-requirements.md](./issue-4604-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/4604 ）
- 受け入れ条件は `4604:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-4604-design.md](./issue-4604-design.md)、詳細設計書: [issue-4604-design-detail.md](./issue-4604-design-detail.md)
- モード: `standard`。3 つの待ちが共有する監視の振る舞いが変わり、スプリントの課題が 6 件あるため

## 修正対象

詳細設計書の「モジュールマップ」と構成要素ごとの関数の仕様から転記する。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/adapters/ci.py` | `Watch._round` が判定 `missing` のときも監視に聞く。`NoChecks` に `until`・`unlisted`・`fresh_for` を足し、`__call__` は判定で振り分け、`missing` の処理を新設の `_unlisted` に置く。`detail` が衝突の説明に現れない必須のチェックの名前を添え、`infra_wait` の説明を足す。`stop_when_unlisted` が `stall.until` に `watch.until` を入れる。`Watch` に `exhausted` を足し、監視が読み直しを求めたまま予算が尽きたら `NoChecks.expire` を呼ぶ。`expire` が返す種類と説明は、読み直しを求めた理由で分かれる（詳細設計の「詳細設計で決めたこと」の表）。`NoChecks` は `remaining` で PR を読む直前に予算を確かめる。`Classifier.cause` は、引き継いだ落ちを判定 `missing` でも返す |
| `plugins/ndf/src/ndf/ci_plan.py` | `known_cause` が、引き継いだ落ちがあり判定が `missing` なら真を返す |
| `plugins/ndf/src/ndf/domains/release/land_outcome.py`・`land.py` | `stalled` が `infra_wait` に監視の説明を付けた `Landed` を返す。`Lander._watch` が待ちの `elapsed` を渡す |
| `plugins/ndf/tests/adapters/test_ci_cli_watch_stall.py` | 設計書のテスト設計の行を足す |
| `plugins/ndf/tests/domains/release/test_release_strategy.py` | リリースのマージの待ちの `infra_wait` の説明を確かめる |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない。数え方は `git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'` である。

## タスク分解

分け方と順番の理由: 種類は不具合なので、最初に再現テストを置く。再現するのは、一覧にほかのチェックがあるときに、衝突した PR を `missing` と読む食い違いである。次に、`mergeable` が決まっている場合を直す。一覧より前に読んだマージ可否は、PR を 1 回読み直して確かめる。読み直して衝突していれば `base_conflict`、衝突していなければ今の `missing` を返す。ただし、衝突が解けていた（false から true に変わった）場合は `missing` で終えず、同じ HEAD のチェックを読み直す。衝突が解けた後に、必須のチェックが新しく登録されうるためである。最後に、計算中（null）の読み直しを足す。

計算中の扱いを別のタスクに分けるのは、確かめる入力の組み合わせが別に増えるためである。計算中の扱いでは、次の 2 つの読み直しが加わる。

- 待ちの予算を使う PR の読み直し（`until` の差し込み）
- 待った後のチェックの読み直し

### Task 1: 衝突した PR をほかのチェックがあるときに `missing` と読む不具合の再現テスト

- **対象ファイル:** `plugins/ndf/tests/adapters/test_ci_cli_watch_stall.py`
- **変更内容:** 衝突した PR（`mergeable` が false）で、必須でない終わったチェックだけが一覧にある場面のテストを足す。このとき `ndf ci watch` が停止理由 `base_conflict` を返し、説明に衝突していることが書かれることを縛る
- **満たす受け入れ条件:** 4604:1・4604:3
- **進め方:** 失敗するテストを書く。今のコードで落ちる（`precondition` になる）ことを確かめて、コミットする

### Task 2: 判定が `missing` のときも監視に聞き、監視が PR の衝突を読む

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/ci.py`・`plugins/ndf/tests/adapters/test_ci_cli_watch_stall.py`
- **変更内容:** 詳細設計の `_unlisted` の順序の 1・2・3・5 と、6 のうち「1 で false から true に変わったときは偽を返し、`Watch` の次の周で同じ HEAD のチェックを読み直す」を実装する。`NoChecks` に `fresh_for` を足す。あわせて `Watch._round`・`NoChecks.__call__`・`NoChecks.detail` を変える（設計書の決定 1）。クラスの docstring の 1 行目に、役割が「必須のチェックが現れない間の監視」に広がったことを書く
- **満たす受け入れ条件:** 4604:1・4604:2・4604:3・4604:5・4604:6
- **進め方:** 失敗するテスト → 通す最小の実装（Task 1 のテストも通る）→ 整理。テストは、設計書のテスト設計の 5・5（待つ間のマージ先の変化）・1（待つ間に解けた衝突）・6・同じ監視の呼び手（`ndf ci merge --required`）の行である。1（待つ間に解けた衝突）では、待ち始めに false だった PR を読み直して true のとき、`base_conflict` を返さず次の周でチェックを読み直すことを縛る。受け入れ条件 2（テンプレートの `on_cause`）は、既存のテストを変えずに通すことで確かめる。そのテストは、`plugins/ndf/tests/support/impl_plan_shape.py` の形を確かめる

### Task 3: GitHub が衝突の有無を計算中の間は、待ちの予算の残りで PR を読み直す

- **対象ファイル:** 「修正対象」の表のすべてのファイルである。`ci.py` と `test_ci_cli_watch_stall.py` は Task 2 と共有する。`plugins/ndf/src/ndf/adapters/ci.py`・`plugins/ndf/src/ndf/ci_plan.py`・`plugins/ndf/src/ndf/domains/release/land_outcome.py`・`plugins/ndf/src/ndf/domains/release/land.py`・`plugins/ndf/tests/adapters/test_ci_cli_watch_stall.py`・`plugins/ndf/tests/domains/release/test_release_strategy.py`
- **変更内容:** 詳細設計の `_unlisted` の順序の 0・4、5 の `reread` と `before`、6 のうち計算を待った後の扱いを実装する。あわせて `Watch.run`・`NoChecks.expire`・`NoChecks.detail`・`stop_when_unlisted`・`Classifier.cause`・`ci_plan.known_cause`・`land_outcome.stalled` を変える（設計書の決定 2）。予算が尽きたときの種類と説明の正本は、詳細設計の「詳細設計で決めたこと」の 2 つの表である。ここでは種類を写さない
- **満たす受け入れ条件:** 4604:4
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。テストの正本は、設計書のテスト設計の行のうち 4 で始まる行と「引き継いだ落ち」の行、詳細設計の「単体テストの観点」である。この Task の完了には、次の検証がすべて含まれる
  - 計算中の読み直しと、待つ間に現れたチェック（4・4（待つ間に現れたチェック））
  - 予算の末尾の照会と説明（4（予算の末尾の照会）・4（予算の末尾の説明）・4（予算の末尾））
  - 期限の後に PR を読まないこと（4（期限の後の照会））。時計と眠りを差し替えて確かめる
  - 対象の差し替えの後の予算切れ（4（待つ間の push））。HEAD が動いた場合と、マージ先だけが変わった場合（4（待つ間のマージ先の付け替え））の両方
  - マージから引き継いだ落ち（引き継いだ落ち）
  - リリースのマージの待ちの説明（4（リリースのマージの待ち））。`test_release_strategy.py` で確かめる

## レビューの単位

分け方の理由: 見込みの差分は 310 行で、目安の 400 行を下回る。そのため、課題 1 つを 1 つの単位にする。#3594（`ci.py::latest`）と #4605 も、同じ `ci.py` を触る。#3594 が変更する `latest` は、この課題の変更箇所と重ならないため、並列に進める。#4605 は、`Classifier.cause` を変更する作業と、その変更に依存する作業だけを、この課題の実装がマージされた後に始める。この課題と同じ `Classifier.cause` を変更するためである。#4605 の計画では、Task 2（`ci.py` の `Classifier` を変える）と、Task 2 を使う Task 4 がこれに当たる。Task 3（`adapters/github.py` に `GitHub.files_in` を足し、単体テストを書く）は、この課題の変更ファイルと重ならないため、この課題のマージを待たずに進める。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 必須のチェックが現れないときに衝突を読む | Task 1・2・3 | 4604:1・4604:2・4604:3・4604:4・4604:5・4604:6 | 390 | 1 | 無し | 3 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 必須のチェックが現れないときに衝突を読む | 必須のチェックが現れないときに衝突を読む: 後の skipped が先の落ちを隠さない（#3594）、Draft の読み取りと解除の部品（#4594）、ndf ci merge の Draft の解除と待ち（#4594）、工程のチェックの待ちと手順書（#4594）、必須のチェックの並びを待つコミットの設定から読む（#5041）、関連テストの suite の選び方を縛る（#5114） | 無し |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るコードは `adapters/ci.py`（889 行）の `Watch`・`NoChecks`・`stop_when_unlisted` だけで、追加は 100 行ほどである。同じコードのファイルを触るのは Task 2・3 の 2 つ（3 タスク中 67%）だが、どちらも `NoChecks` の中に閉じる。覆うテストは `test_ci_cli_watch_stall.py` 16 件・`test_ci_cli_watch_confirm.py` 9 件・`test_ci.py` 54 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `adapters/ci.py` の待ちと読み取りの関数 | `ci.py` を、この課題（`NoChecks`・`Watch`）と #3594（`latest`）・#4605（`workflow_checks`・`test_checks`）が触る。単位をまたいで重複と大きさを見る候補にする |

## 完了の定義

- [ ] 受け入れ条件 4604:1〜6 をすべて満たし、条件ごとに確かめ方と結果が対応している
