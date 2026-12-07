# CI の待ち: マージ先と衝突した PR では、ほかのチェックが一覧にあっても「衝突」と返す実装計画（#4604）

受け入れ条件のハッシュ値: #4604=725b4e72edea

## 関連リンク

- 要求仕様: [issue-4604-requirements.md](./issue-4604-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/4604 ）。受け入れ条件は `4604:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-4604-design.md](./issue-4604-design.md)、詳細設計書: [issue-4604-design-detail.md](./issue-4604-design-detail.md)
- モード: `standard`（3 つの待ちが共有する監視の振る舞いが変わり、スプリントの課題が 6 件あるため）

## 修正対象

詳細設計書の「モジュールマップ」と構成要素ごとの関数の仕様から引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/adapters/ci.py` | `Watch._round` が判定 `missing` のときも監視に聞く。`NoChecks` に `until`・`unlisted` を足し、`__call__` は判定で振り分け、`missing` の処理を新設の `_unlisted` に置く。`detail` が衝突の説明に現れない必須のチェックの名前を添え、`infra_wait` の説明を足す。`stop_when_unlisted` が `stall.until` に `watch.until` を入れる |
| `plugins/ndf/tests/adapters/test_ci_cli_watch_stall.py` | 設計書のテスト設計の行を足す |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

分け方と順番の理由: 種類は不具合なので、最初に、衝突した PR を一覧にほかのチェックがあるときに `missing` と読む食い違いの再現テストを置く。次に、`mergeable` が決まっている場合（false なら衝突、true なら今の `missing`）を直し、最後に計算中（null）の読み直しを足す。計算中の扱いを分けるのは、待ちの予算を使う読み直し（`until` の差し込み）と、待った後のチェックの読み直しが加わり、確かめる入力の組み合わせが別に増えるためである。

### Task 1: 衝突した PR をほかのチェックがあるときに `missing` と読む不具合の再現テスト

- **対象ファイル:** `plugins/ndf/tests/adapters/test_ci_cli_watch_stall.py`
- **変更内容:** 衝突した PR（`mergeable` が false）で、必須でない終わったチェックだけが一覧にあるとき、`ndf ci watch` が停止理由 `base_conflict` を返し、説明に衝突していることが書かれることを縛るテストを足す
- **満たす受け入れ条件:** 4604:1・4604:3
- **進め方:** 失敗するテストを書き、今のコードで落ちる（`precondition` になる）ことを確かめてコミットする

### Task 2: 判定が `missing` のときも監視に聞き、監視が PR の衝突を読む

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/ci.py`・`plugins/ndf/tests/adapters/test_ci_cli_watch_stall.py`
- **変更内容:** 詳細設計の `_unlisted` の順序の 1・2 と、`Watch._round`・`NoChecks.__call__`・`NoChecks.detail` の変更（設計書の決定 1）。クラスの docstring の 1 行目に、役割が「必須のチェックが現れない間の監視」に広がったことを書く
- **満たす受け入れ条件:** 4604:1・4604:2・4604:3・4604:5・4604:6
- **進め方:** 失敗するテスト（設計書のテスト設計の 5・6・同じ監視の呼び手（`ndf ci merge --required`）の行）→ 通す最小の実装（Task 1 のテストも通る）→ 整理。受け入れ条件 2（テンプレートの `on_cause`）は、`plugins/ndf/tests/support/impl_plan_shape.py` の形を確かめる既存のテストを変えずに通すことで確かめる

### Task 3: GitHub が衝突の有無を計算中の間は、待ちの予算の残りで PR を読み直す

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/ci.py`・`plugins/ndf/tests/adapters/test_ci_cli_watch_stall.py`
- **変更内容:** 詳細設計の `_unlisted` の順序の 3〜5 と `stop_when_unlisted` の変更（設計書の決定 2）。計算を待った後は、`Watch` の次の周で同じ HEAD のチェックを読み直す
- **満たす受け入れ条件:** 4604:4
- **進め方:** 失敗するテスト（設計書のテスト設計の 4 と 4（待つ間に現れたチェック）の行）→ 通す最小の実装 → 整理

## レビューの単位

分け方の理由: 見込みの差分は 310 行で目安の 400 行を下回るので、課題 1 つを 1 つの単位にする。#3594（`ci.py::latest`）と #4605（`ci.py` の新設の関数）も同じ `ci.py` を触るが、変える関数が重ならないので並列に流す。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 必須のチェックが現れないときに衝突を読む | Task 1・2・3 | 4604:1・4604:2・4604:3・4604:4・4604:5・4604:6 | 310 | 1 | 無し | 3 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 必須のチェックが現れないときに衝突を読む | 必須のチェックが現れないときに衝突を読む: 後の skipped が先の落ちを隠さない（#3594）、Draft の読み取りと解除の部品（#4594）、ndf ci merge の Draft の解除と待ち（#4594）、工程のチェックの待ちと手順書（#4594）、テストのチェックを待つコミットから決める（#4605）、必須のチェックの並びを待つコミットの設定から読む（#5041）、関連テストの suite の選び方を縛る（#5114） | 無し |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るコードは `adapters/ci.py`（889 行）の `Watch`・`NoChecks`・`stop_when_unlisted` だけで、追加は 100 行ほどである。同じコードのファイルを触るのは Task 2・3 の 2 つ（3 タスク中 67%）だが、どちらも `NoChecks` の中に閉じる。覆うテストは `test_ci_cli_watch_stall.py` 16 件・`test_ci_cli_watch_confirm.py` 9 件・`test_ci.py` 54 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `adapters/ci.py` の待ちと読み取りの関数 | `ci.py` を、この課題（`NoChecks`・`Watch`）と #3594（`latest`）・#4605（`workflow_checks`・`test_checks`）が触る。単位をまたいで重複と大きさを見る候補にする |

## 完了の定義

- [ ] 受け入れ条件 4604:1〜6 をすべて満たし、条件ごとに確かめ方と結果が対応している
