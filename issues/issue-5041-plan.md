# CI の待ち: プランを組んだ後に必須のチェックの設定が変わっても、待っているコミットの設定の並びを待つ実装計画（#5041）

受け入れ条件のハッシュ値: #5041=c11342e19e9e

## 関連リンク

- 要求仕様: [issue-5041-requirements.md](./issue-5041-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/5041 ）。受け入れ条件は `5041:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-5041-design.md](./issue-5041-design.md)、詳細設計書: [issue-5041-design-detail.md](./issue-5041-design-detail.md)
- モード: `standard`（`ndf ci watch` に引数 `--required-key` が増え、スプリントの課題が 6 件あるため）

## 修正対象

詳細設計書の「モジュールマップ」と構成要素ごとの関数の仕様から引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/ci_cli.py` | `_watch_parser` に `--required-key` を足し、`--required` を必須でなくする。`_watch_invalid`（引数の組み合わせの確かめ）・`required_of`（設定の本文からキーの並び）・`RequiredUnset` を新設する。`HeadReader` に `required_key`・`_required_at`・`_project_at` と `_required_for` を足し、読む SHA の設定から並びを決める。`_watch` は `RequiredUnset` を `precondition` にする。定数 `PROJECT_FILE` を置く |
| `plugins/ndf/src/ndf/adapters/github.py` | `GitHub.file_at`（1 つのコミットのファイルを読み、照会の失敗では元の `GitHubError` を上げる）を新設する |
| `plugins/ndf/contracts/schemas/io/ci.args.schema.json` | `plugins/ndf/bin/ndf check --write-spec` で作り直す（手で直さない） |
| `plugins/ndf/src/ndf/progress/invoke.py` | `FILL_SOURCES`・`PROJECT_KEYS` の `required` を `required_key` に替え、`_project_value` がキーに空でない並びがあるときだけキーの文字列を返す |
| `plugins/ndf/src/ndf/progress/units_invoke.py` | `unit_run` が上書き `required_key` に `unit_ci` のキーを入れる |
| `plugins/ndf/src/ndf/domains/docrebuild/cli.py` | `_ci_watch` が `--required-key=<キー>` を渡す |
| `plugins/ndf/contracts/templates/params.json` | 差し込み `required`・`tests` を消し、`required_key` を足す |
| `plugins/ndf/contracts/templates/parts/steps.json`・`plugins/ndf/contracts/templates/docs-ci.json` | CI の待ちの引数を `--required-key={{required_key}}` にし、`--test={{tests}}` を消す。`docs-ci.json` は `params` の `required`・`tests` も `required_key` に替える |
| `plugins/ndf/contracts/templates/release.json` | `release-merge` の `--test={{tests}}` を消し、`params` から `tests` を消す |
| `plugins/ndf/contracts/templates/` の `design.json`・`impl.json`・`check.json`・`close.json`・`fix.json`・`merge.json`・`plan-to-spec.json` | 共有のステップ（`parts/steps.json` の `ci`）を使うテンプレートの `params` の `required`・`tests` を `required_key` に替える |
| `plugins/ndf/tests/adapters/test_ci_cli_watch_required_key.py`（新設） | `ndf ci watch --required-key` のテスト |
| `plugins/ndf/tests/progress/test_invoke_required_key.py`（新設） | 差し込み `required_key` とテンプレートのテスト |

あわせて、差し込み `required`・`tests` を読む次の既存のテスト 4 つを `required_key` に直す。

- `plugins/ndf/tests/progress/test_invoke.py`
- `plugins/ndf/tests/progress/test_invoke_template_values.py`
- `plugins/ndf/tests/progress/test_units_invoke.py`
- `plugins/ndf/tests/route/test_templates.py`

この 4 つは、設計書の「壊れうる箇所」が挙げた「差し込みの名前 `required` を読むテスト」を `git grep` で特定したものである。引き写し元の表には無い。

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

分け方と順番の理由: 種類は不具合なので、最初に、プランを組んだ後に設定から外れたチェックを CI の待ちが待ち続ける食い違いの再現テストを置く。次に `ndf ci watch` が設定のキーを受けて待つコミットから並びを読むようにし、最後にプランの側がキーを渡すように切り替える。依存の向き（受ける側 → 渡す側）に並べる理由は、次のとおりである。プランが `--required-key` を渡しても `ndf ci watch` が受けなければ、CI の待ちが引数の誤りで止まる。

### Task 1: 設定から外れたチェックを CI の待ちが待ち続ける不具合の再現テスト

- **対象ファイル:** `plugins/ndf/tests/adapters/test_ci_cli_watch_required_key.py`
- **変更内容:** 縛るテストを足す。読むコミットの設定に X が無いとき、`ndf ci watch --required-key=ci.required_checks` が X を待たずに、ほかの必須のチェックが通れば通ったと返すこと
- **満たす受け入れ条件:** 5041:1
- **進め方:** 失敗するテストを書き、今の `ndf ci watch` で落ちる（`--required-key` を受けない）ことを確かめてコミットする

### Task 2: `ndf ci watch --required-key` が待つコミットの設定から必須のチェックの並びを読む

- **対象ファイル:** `plugins/ndf/src/ndf/ci_cli.py`・`plugins/ndf/src/ndf/adapters/github.py`・`plugins/ndf/contracts/schemas/io/ci.args.schema.json`・`plugins/ndf/tests/adapters/test_ci_cli_watch_required_key.py`
- **変更内容:** 詳細設計の「`ndf ci watch` の引数」と「待つコミットの設定から並びを読む」のとおりに変える（設計書の決定 1）。同じ SHA の設定は 1 度だけ読み、HEAD が動けば新しいコミットの設定を読む。照会の失敗は元の `GitHubError`（`GitHub.file_at` が `retry_after` を保って上げる）、並びの無さは `RequiredUnset` に分ける。回復時刻付きの上限が `infra_wait` で返ることをテストで確かめる
- **満たす受け入れ条件:** 5041:1・5041:2・5041:3・5041:4
- **進め方:** 失敗するテスト → 通す最小の実装（Task 1 のテストも通る）→ 整理。失敗するテストは次の 2 つから作る
  - 設計書のテスト設計の 1〜4 と、決定 1（HEAD が動いたとき・キーに並びが無い・`--test` との組み合わせ）の行
  - 詳細設計の `required_of`・`_watch_invalid` の単体テストの観点

### Task 3: プランの CI の待ちに必須のチェックの並びの代わりに設定のキーを渡す

- **対象ファイル:** `plugins/ndf/contracts/templates/params.json`・`plugins/ndf/contracts/templates/parts/steps.json`・`plugins/ndf/contracts/templates/docs-ci.json`・`plugins/ndf/contracts/templates/release.json`・共有のステップを使うテンプレート 7 つ（`design.json`・`impl.json`・`check.json`・`close.json`・`fix.json`・`merge.json`・`plan-to-spec.json`）・`plugins/ndf/src/ndf/progress/invoke.py`・`plugins/ndf/src/ndf/progress/units_invoke.py`・`plugins/ndf/src/ndf/domains/docrebuild/cli.py`・`plugins/ndf/tests/progress/test_invoke_required_key.py`・既存のテスト 4 つ（「修正対象」の表の後の段落）
- **変更内容:** 詳細設計の「プランの差し込み `required_key`」のとおり、差し込みを `required_key` に替え、テンプレートの `--test={{tests}}` を消す（設計書の決定 1・2）。テンプレートの `params` の宣言も実際の差し込みに合わせる。`core/route._one_template_errors` は、定義の無い名前と、使わない名前を持つ `params` をエラーにするためである。`ndf check` のテンプレートの検査が通ることを確かめる
- **満たす受け入れ条件:** 5041:1・5041:2
- **進め方:** 失敗するテスト（設計書のテスト設計の決定 2・決定 1（テンプレート）・ユニットのキーの行）→ 通す最小の実装 → 既存のテストの差し込みの名前を直す → 整理

## レビューの単位

分け方の理由: 見込みの差分は 460 行で上限の 1,000 行を下回るので、課題 1 つを 1 つの単位にする。目安の 400 行をわずかに超えるが、1 つにまとめる。受ける側と渡す側を別の単位に分けると、渡す側だけを先にマージしたときにプランの CI の待ちが止まるためである。この単位は、#4605 と #4594 の `ndf ci merge` の単位より先に流す。#4605 は、この単位が足す `--required-key` の経路の上に処理を足す。#4594 の単位とは、生成物 `ci.args.schema.json` が重なる。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 必須のチェックの並びを待つコミットの設定から読む | Task 1・2・3 | 5041:1・5041:2・5041:3・5041:4 | 460 | 1 | 無し | 5 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 必須のチェックの並びを待つコミットの設定から読む | 必須のチェックの並びを待つコミットの設定から読む: 後の skipped が先の落ちを隠さない（#3594）、Draft の読み取りと解除の部品（#4594）、必須のチェックが現れないときに衝突を読む（#4604）、1 つのコミットの複数のファイルを 1 回の GraphQL の要求で読む（#4605）、関連テストの suite の選び方を縛る（#5114） | 無し |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るコードの行数は `ci_cli.py` 984 行・`invoke.py` 940 行・`units_invoke.py` 990 行・`docrebuild/cli.py` 172 行。どれも変える関数は 1〜3 つで、追加は数十行である。同じコードのファイルを最も多く触るのは `ci_cli.py` で、3 タスク中 1 つ（33%。テストのファイルを含めると Task 1・2 の 2 つ）。覆うテストは `test_ci_cli*.py` 371 件・`test_invoke.py` 67 件・`test_units*.py` と `test_wait_units.py` 229 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `ci_cli.py::required_of` と `progress/invoke.py::_strings` の同じ判定、`ci_cli.py` の大きさ | 2 つの関数は「空でない文字列の並びか」の同じ判定を、層の向きのために別々に持つ（詳細設計の分け方の理由）。共有の置き場があるかを見る。`ci_cli.py` は #4594・#4605 も触り、1,000 行を超える |

## 完了の定義

- [ ] 受け入れ条件 5041:1〜4 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `ci.args.schema.json` を `plugins/ndf/bin/ndf check --write-spec` で作り直し、`ndf check` が通る
