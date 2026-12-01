# #3692: 11.x の実地の検証の記録と、一覧と判定のコマンド

受け入れ条件のハッシュ値: #3692=6bb358fcfe08

## 関連リンク

- 要求仕様: [issue-3692-requirements.md](./issue-3692-requirements.md)。受け入れ条件は番号で指す
- 設計書: [issue-3692-design.md](./issue-3692-design.md)、詳細設計書: [issue-3692-design-detail.md](./issue-3692-design-detail.md)
- 退行させないものの 5 行を確かめる手順: [issue-3692-design-non-regression.md](./issue-3692-design-non-regression.md)
- モード: `standard`（対応表のテストを CI に戻し、触るファイルは 14 個）

## 修正対象

関数ごとの仕様は詳細設計書の「地図」と各構成要素のセクションが持つ。

| ファイル | 変える中身 |
| --- | --- |
| `scripts/ndf-next-parity/parity/schema.json`・`parity/table.py` | 記録と対象のファイルの形と、参照の確認を足す |
| `scripts/ndf-next-parity/parity/field/__init__.py`・`field/report.py` | 新設。一覧と欠けの判定のコマンド |
| `scripts/ndf-next-parity/parity/field/targets.json` | 新設。確認する対象 |
| `scripts/ndf-next-parity/parity/field/records/p9-backfill.json`・`field/local-logs.md` | 新設。過去の記録から書き起こした記録と、手元の記録の集計 |
| `scripts/ndf-next-parity/parity/field/records/p9-run.json`・`field/runs.md` | 新設。手順で実行した記録と、その根拠 |
| `scripts/ndf-next-parity/tests/test_field.py` | 新設 |
| `scripts/ndf-next-parity/tests/conftest.py`・`conftest.py` | 対応表と記録のテストを CI の収集に戻す |
| `scripts/ndf-next-parity/README.md`・`docs/specifications/ndf-rebuild-review-scope.md` | 記録の形・コマンド・テストの収集の説明 |

表の `parity/`・`field/` で始まるパスは `scripts/ndf-next-parity/` の下を指す。

## タスク分解

テストの範囲は次のコマンドである（`test_field.py` は Task 1 で作る）。

```bash
uv run --frozen --project . --all-extras pytest scripts/ndf-next-parity/tests/test_table.py scripts/ndf-next-parity/tests/test_field.py scripts/tests/test_root_conftest.py -q
```

記録のファイル（`records/*.json`）は、記録 1 件を 1 行で書く。記録は 200 件を超える見込みのため、差分を記録の単位で読めるようにする。

### Task 1: 記録と対象の形を確かめる

- **対象ファイル:** `scripts/ndf-next-parity/parity/schema.json`、`parity/table.py`、`parity/field/__init__.py`、`tests/test_field.py`
- **変更内容:** 詳細設計書の「記録と対象の形」と「`parity/table.py`」のとおりに、形の定義と `field_errors` を足す。変える前に `test_table.py` が通ることを確かめ、対応表の形の確認が変わらないことの基準にする
- **満たす受け入れ条件:** 4（落ちた記録は、起票した Issue か直した Pull Request の番号が無いと形の誤りになる）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 2: 記録から行ごとの一覧を出す

- **対象ファイル:** `scripts/ndf-next-parity/parity/field/report.py`、`field/targets.json`、`tests/test_field.py`
- **変更内容:** 詳細設計書の「`parity/field/report.py`」のうち、`load`・`version_errors`・`entries`・`latest`・`render` と、指定無しの `main` を作る。`targets.json` は設計書の「データ構造」のとおりに書く
- **満たす受け入れ条件:** 1（全行の今の結果を一覧で読める）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 3: 欠けを判定し、記録の形とコマンドを説明する

- **対象ファイル:** `scripts/ndf-next-parity/parity/field/report.py`、`tests/test_field.py`、`README.md`
- **変更内容:** `gaps` と `main` の `--final-version` を足す。判定は詳細設計書の「処理の手順」のとおりにする。`scripts/ndf-next-parity/README.md` に `field/` のファイル、記録の形、根拠にできるもの、一覧と判定のコマンドを足す
- **満たす受け入れ条件:** 1（欠けた行をコマンドが数える）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 4: 対応表と記録のテストを CI に戻す

- **対象ファイル:** `conftest.py`、`scripts/ndf-next-parity/tests/conftest.py`、`docs/specifications/ndf-rebuild-review-scope.md`
- **変更内容:** 詳細設計書の「テストの収集と説明の文書」のとおりに、除外を 2 ファイルに絞り、説明を合わせる
- **満たす受け入れ条件:** なし（設計書の決定 8。後から足す記録の形を CI で確認するための変更）
- **進め方:** テスト駆動は適用しない（収集の設定と説明だけで、新しい振る舞いが無い）。範囲のテストが通り、ルートからの収集に `test_table.py` と `test_field.py` が入ることを確かめる

### Task 5: 過去の記録から実地の記録を書き起こす

- **対象ファイル:** `scripts/ndf-next-parity/parity/field/records/p9-backfill.json`、`field/local-logs.md`
- **変更内容:** 設計書の「処理の流れ」の順に過去の記録を読み、決定 4 のとおりに書く。手元の hook の判定の記録は数日で消えるため、この Task の最初に `local-logs.md` へまとめる。落ちた記録で番号の無いものは、既存の Issue を本文とクローズ済みまで探し、無ければ起票する
- **満たす受け入れ条件:** 1、4
- **進め方:** テスト駆動は適用しない（データと文書だけ）。一覧のコマンドが終了コード 0 で終わることを確かめる

### Task 6: 根拠の無い行を手順で実行して記録する

- **対象ファイル:** `scripts/ndf-next-parity/parity/field/records/p9-run.json`、`field/runs.md`
- **変更内容:** 一覧で「記録なし」の行と機能を、設計書の決定 5 の戻せる手順で 1 回ずつ実行する。実行できないものは `not_run` と理由を書く。落ちた機能は直すか起票して番号を書く（直しが `plugins/ndf/` に及ぶ場合は、別の Pull Request にする）。退行させないものの 5 行は最後のリリースの後に確認するため、ここでは実行しない。過去の記録も無い行には、`not_run` と、最後のリリースの後に確認することを書く
- **満たす受け入れ条件:** 1、4
- **進め方:** テスト駆動は適用しない（データと文書だけ）。`--final-version` の出力に条件 1 の欠けが無いことを確かめる

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 記録の形と CI での確認 | Task 1・4 | 3692:4 | 270 | 1 | 無し | 1 |  |
| 一覧と判定のコマンド | Task 2・3 | 3692:1 | 560 | 2 | 記録の形と CI での確認（コマンドが記録と対象の形の確認を呼ぶ） | 2 |  |
| 実地の記録 | Task 5・6 | 3692:1・3692:4 | 500 | 3 | 一覧と判定のコマンド（記録の無い行をコマンドの一覧で探し、書いた記録をコマンドで確かめる） | 3 |  |

単位の外: #3692:2（リリース後、リリース後テスト）
単位の外: #3692:3（リリース後、リリース後テスト）
単位の外: #3692:5（リリース後、リリース後テスト）

目安の 400 行を超える単位が 2 つある。どちらも分けない。一覧の出力と欠けの判定は同じ `report.py` に作る。2 種類の記録は、そろって初めて「記録なし」の行が無くなる。どちらの単位も上限の 1,000 行より小さい。

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 記録の形と CI での確認 | 記録の形と CI での確認: 無し | 無し |
| 2 | 一覧と判定のコマンド | 一覧と判定のコマンド: 無し | 記録の形と CI での確認 → 一覧と判定のコマンド: コマンドが記録と対象の形の確認を呼ぶ |
| 3 | 実地の記録 | 実地の記録: 無し | 一覧と判定のコマンド → 実地の記録: 記録の無い行をコマンドの一覧で探し、書いた記録をコマンドで確かめる |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 手を入れる既存のコードは `table.py`（140 行）と `schema.json`（407 行）で、これに触るタスクは 6 つのうち 1 つ。対応表のテスト（`test_table.py`）が 23 件ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `tests/test_field.py` の、記録を作る補助の重複 | 形の確認の単位と、一覧と判定の単位の両方が同じテストのファイルに足す |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 検証用の Issue の起票など、外向きの操作が増える | 設計書の決定 5 の上限（`documentation` と `operation` の工程のために各 1 件まで。使える Issue があれば起票しない）を守り、結果を記録した直後にクローズする |
| 公開リポジトリの記録に、作業場所のパス・アカウント名・認証情報が混ざる | 根拠の場所の形はスキーマが絞る。`local-logs.md` と `runs.md` には設計書が決めた項目だけを書き、コミットの前に秘密の検査（`python3 scripts/check-repo-secrets.py`）を打つ |
| 最後のリリースより前は、判定のコマンド（`--final-version`）が欠けを出し続ける | 想定どおりの結果である。最後のリリースの後に `p9-final.json` を別の Pull Request で足して確認する |

## 完了の定義

- [ ] 受け入れ条件 1・4 を満たし、条件ごとに検証手段と結果が対応している
- [ ] 受け入れ条件 2・3・5 は、最後のリリースの後のリリース後テストで確認する
- [ ] 範囲のテストと、`standard` モードの検証の段階（`quality-gates`）を通る
