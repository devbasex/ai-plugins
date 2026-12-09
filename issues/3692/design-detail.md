# #3692 の詳細設計: 実地の結果の記録と、一覧と判定のコマンド

設計文書 [issue-3692-design.md](./issue-3692-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。目的と背景、記録の項目、不変条件（I1〜I6）、欠けの数え方は設計文書にあり、ここでは繰り返さない。この文書の「対応表」は機能の対応表（`scripts/ndf-next-parity/parity/features.json`）を指す。「p9」は、設計文書の冒頭で説明する並列開発計画の呼び名である。

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
conftest.py
docs/specifications/ndf-rebuild-review-scope.md
scripts/ndf-next-parity/
├── README.md
├── parity/
│   ├── schema.json
│   ├── table.py
│   └── field/ *
│       ├── __init__.py *
│       ├── report.py *
│       ├── targets.json *
│       ├── local-logs.md *
│       ├── runs.md *
│       └── records/ *
│           ├── p9-backfill.json *
│           └── p9-run.json *
└── tests/
    ├── conftest.py
    └── test_field.py *
```

依存の向きは `report.py` → `table.py` → `schema.json` の一方向で、`table.py` は `report.py` を読まない。`report.py` はほかに、ルートの `scripts/lib/` のバージョンの比較（`versions.py`）と、外部パッケージを用意する `ndf_wrappers.py` を読む。`versions.py` を使うバージョンの比較は `report.py` に置くので、`table.py` を読む既存のコード（`parity/trial/probe.py` とテスト）の依存は増えない。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `scripts/ndf-next-parity/parity/schema.json` | 変更 | 記録と対象のファイルの形を持つ | — | — | `$defs` の `observation`・`observations_file`・`targets_file`（新設） |
| `scripts/ndf-next-parity/parity/table.py` | 変更 | 記録と対象の形と参照の誤りを並べる | `schema.json`、`jsonschema` | `parity.table` | `field_errors`・`_field_reference_errors`（新設）、`_schema_errors`（変更） |
| `scripts/ndf-next-parity/parity/field/__init__.py` | 新設 | `parity.field` を読めるようにする | — | `parity.field` | — |
| `scripts/ndf-next-parity/parity/field/report.py` | 新設 | 記録を読み、一覧を出し、欠けを判定する | `table.py`、`scripts/lib/versions.py`、`scripts/lib/ndf_wrappers.py` | `parity.field.report`、`Entry` | `load`・`version_errors`・`entries`・`latest`・`render`・`gaps`・`main`（新設） |
| `scripts/ndf-next-parity/parity/field/targets.json` | 新設 | 確かめる対象を持つ | — | — | — |
| `scripts/ndf-next-parity/parity/field/records/p9-backfill.json` | 新設 | 過去の記録から書き起こした記録 | — | — | — |
| `scripts/ndf-next-parity/parity/field/records/p9-run.json` | 新設 | 検証の手順で実行した記録 | — | — | — |
| `scripts/ndf-next-parity/parity/field/local-logs.md` | 新設 | 手元の記録の集計 | — | — | — |
| `scripts/ndf-next-parity/parity/field/runs.md` | 新設 | 手順で実行した結果 | — | — | — |
| `scripts/ndf-next-parity/tests/test_field.py` | 新設 | 不変条件と判定の振る舞いをテストする | `report.py`、`table.py` | `test_field` | — |
| `scripts/ndf-next-parity/tests/conftest.py` | 変更 | 収集の範囲を説明する docstring を、実際の収集の範囲に合わせて直す | — | — | — |
| `scripts/ndf-next-parity/README.md` | 変更 | 記録の形・根拠・コマンドを説明する | — | — | — |
| `conftest.py` | 変更 | 収集から外す対象を 2 ファイルに絞る | — | ルートの `conftest` | — |
| `docs/specifications/ndf-rebuild-review-scope.md` | 変更 | 対応表のテストが CI で走ることを書く | — | — | — |

最後のリリースの後に足す `records/p9-final.json` は、設計文書の「設計の結果」のとおり別の Pull Request で扱う。

## 記録と対象の形

満たす決定: 決定 2・決定 3、受け入れ条件 4

`schema.json` の `$defs` に次を足す。どのオブジェクトも `additionalProperties: false` にする。

| `$defs` | 形 |
| --- | --- |
| `observation` | 設計文書の「データ構造」の項目。`row`・`defect`・`feature` は `oneOf` でちょうど 1 つ。`result` と `at` は常に必須。`passed`・`failed` は `ndf`・`runtime`・`lane`・`pr`・`evidence` も必須（`lane` は機能を使ったレーンの名前の文字列で、並列開発計画がレーンに付けた名前を書く。例: `lorg`。レーンの外で使ったときは `organizer`）。`failed` は `reason` と、`issue` か `fix_pr`（`anyOf`）も必須。`not_run` は `reason` が必須で、ほかの項目は任意 |
| `observations_file` | `version`（`const: 1`）と `observations`（`observation` の配列） |
| `targets_file` | `version`（`const: 1`）、`from_version`、`defects`（`issue` と `viewpoint` を持つオブジェクトの配列）、`features`（空でない文字列の配列）。2 つの配列は `uniqueItems: true` |

値の形は次の `pattern` で決める。

| 値 | `pattern` |
| --- | --- |
| `at` | `^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$` |
| `ndf`・`from_version` | `^[0-9]+\.[0-9]+\.[0-9]+$` |
| `evidence` | `^(https://github\.com/devbasex/ai-plugins/\S+\|field/local-logs\.md(#\S+)?\|field/runs\.md#run-[1-9][0-9]*)$` |

この設計では `at` に `format: "date-time"` を使わない。2026-12-01 に `FormatChecker().checkers` の一覧を確かめた。ルートの環境の `jsonschema` には `date-time` の検査が入っていなかった。指定しても、形の違う文字列がそのまま通る。`at` は固定の幅なので、文字列の大小がそのまま日時の前後になる。

`runtime` は `claude`・`codex` の列挙、`pr` は 1 以上の整数か `null`、`issue`・`fix_pr`・`defect` は 1 以上の整数にする。

## `parity/table.py`

満たす決定: 決定 1・決定 3、受け入れ条件 4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `field_errors` | `parity/table.py` | 新設 | `(records: Mapping[str, Any], targets: Any, features: Mapping[str, Any]) -> list[str]` | 記録のファイル（ファイル名 → 中身）と対象の、形と参照の誤りを並べる |
| `_field_reference_errors` | `parity/table.py` | 新設 | `(records: Mapping[str, Any], targets: Mapping[str, Any], features: Mapping[str, Any]) -> list[str]` | 対応表に無い行の id と、`targets.json` に無い不具合と機能を指す記録を並べる |
| `_schema_errors` | `parity/table.py` | 変更 | `(name: str, doc: Any) -> list[str]`（変えない） | 対応表の 2 つに加えて、記録と対象の形も確かめる |

- `field_errors`
  - 事後条件: 空の一覧なら、設計文書の I1〜I4 を満たす。誤りの行は、どのファイルの誤りかが分かるファイル名で始まる
  - 形の誤りがあるときは、参照の確かめをせずに返す（`shape_errors` と同じ順）
- `_schema_errors`
  - 形の名前は、既存の `SHAPES` と、新設する `FIELD_SHAPES`（`observations`・`targets`）の両方から引く。`SHAPES` に足さないのは、`load` が `SHAPES` の名前を「同じディレクトリに `<名前>.json` がある表」として読むためである

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `field_errors` | 形の誤り | 項目の不足、知らないキー、`pattern` の違い | `_schema_errors` | 呼び出し元へ返す | `report.py` が標準エラーへ出して 2 | 書き込みが無いので、直して打ち直す |
| `field_errors` | 参照の誤り | 無い行の id、対象に無い不具合と機能 | `_field_reference_errors` | 呼び出し元へ返す | 同上 | 同上 |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `FIELD_SHAPES` | 定数 | `parity/table.py` | `{"observations": "observations_file", "targets": "targets_file"}` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `field_errors` | `table._schema_errors`、`table.shape_errors` | `parity/table.py` を読む | `_schema_errors` は使う。`shape_errors` は、対応表を成す 2 つの表（`parity/features.json` と `parity/fixes.json`）の専用なので呼ばない |
| `_field_reference_errors` | `table._missing_rows` | 同上 | 受け付けた不具合（`intake`）の形を前提にするので使えない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `field_errors` | リポジトリに入れる記録と対象を渡すと、返る一覧が空になる | `pr: null`、`evidence` が 3 種類のそれぞれ | `row`・`defect`・`feature` が 2 つある記録と 1 つも無い記録、無い行の id、`targets.json` に無い不具合と機能、`passed` で `lane`・`ndf`・`evidence` の欠け、`issue` も `fix_pr` も無い `failed`、手元のパスとほかのリポジトリの URL の `evidence`、`at` の形の違い |

## `parity/field/report.py`

満たす決定: 決定 1・決定 6・決定 7・決定 9、受け入れ条件 1〜5

起動の形と終了コードは、設計文書の「入出力のコントラクト」のとおりである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `load` | `parity/field/report.py` | 新設 | `(field: Path = FIELD) -> tuple[Any, dict[str, Any]]` | `targets.json` と、`records/*.json` をファイル名の順に読む |
| `version_errors` | `parity/field/report.py` | 新設 | `(targets: Mapping[str, Any], records: Mapping[str, Any]) -> list[str]` | 開始バージョンより古い、通った・落ちたの記録を並べる（I5） |
| `entries` | `parity/field/report.py` | 新設 | `(targets: Mapping[str, Any], records: Mapping[str, Any], features: Mapping[str, Any]) -> list[Entry]` | 対応表の全行・表に無い機能・不具合を 1 件ずつにし、それぞれの記録を集める |
| `latest` | `parity/field/report.py` | 新設 | `(observations: Sequence[Mapping[str, Any]], since: str \| None = None) -> Mapping[str, Any] \| None` | 今の結果にする記録を 1 つ選ぶ（I6） |
| `render` | `parity/field/report.py` | 新設 | `(entries: Sequence[Entry]) -> str` | 件数と 3 つの表の Markdown を組む |
| `gaps` | `parity/field/report.py` | 新設 | `(entries: Sequence[Entry], final_version: str) -> list[str]` | 受け入れ条件 1〜3 に欠けている対象を 1 行ずつ並べる |
| `main` | `parity/field/report.py` | 新設 | `(argv: Sequence[str] \| None = None, field: Path = FIELD) -> int` | 引数を読み、検証・一覧・判定の順に呼んで終了コードを返す |

- `load`
  - 副作用: `field` の下のファイルを読むだけ。書かない
  - `records/` に JSON が無いときは空の辞書を返し、全行が「記録なし」になる
- `version_errors`・`entries`
  - 事前条件: `table.field_errors` が空の一覧を返した記録と対象
- `latest`
  - 事前条件: 記録の `ndf` と `since` が `X.Y.Z` の形
- `render`
  - 列は 対象・今の結果・バージョン・ランタイム・レーン・Pull Request・根拠・落ちた記録（Issue と直し）・理由。無い値は `—`
  - 対象の列は、行は id と `feature` の文、不具合は Issue の番号と `viewpoint`、表に無い機能は `targets.json` の `features` に書いた文字列にする
  - 今の結果の表示は、`passed`・`failed`・`not_run`・記録なしの順に、行と機能が「通った・落ちた・未実行・記録なし」、不具合が「再び起きない・まだ起きる・未実行・記録なし」。「未実行」は失敗ではなく、実行して確かめていないことを指す
  - 理由の列は、今の結果にした記録の `reason`（記録の無い `not_built` の行は `not_built` の内容）
  - 落ちた記録の列は、今の結果に関わらず、`failed` の記録の `issue` と `fix_pr` をすべて並べる
  - セルの `|` は `\|` に、改行は空白に直す（対応表の `feature` に `|` を含む行がある）
  - 件数は、対応表の行・表に無い機能・不具合で分けて数える
- `gaps`
  - 行の先頭に `条件1`・`条件2`・`条件3` を付ける。1 つの対象が 2 つの条件に欠けるときは 2 行出す
  - 条件 4 は数えない（形の検証を通った記録は、設計文書の I3 で満たす）
- `main`
  - 事後条件: 形の誤りがあるときは、一覧を出さない
  - 副作用: 標準出力と標準エラー
  - `field` は、テストが作り物の記録のディレクトリを渡すための引数で、コマンドの引数にはしない
- モジュールの先頭
  - `scripts/lib` と `scripts/ndf-next-parity` を `sys.path` へ足す。続けて `require("jsonschema", "versions")` を呼び、その後で外部パッケージに届く import をする。ルートの `scripts/check-script-structure.py` が、`scripts/` の下のエントリポイントに `require` を求めるためである

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `load` | ファイルを読めない | `targets.json` が無い、JSON の構文の誤り、UTF-8 でない | `load`（`OSError`・`ValueError` を受け、ファイル名を付けた `ValueError` にする） | 呼び出し元へ返す | ファイル名と理由を標準エラーへ出して 2 | 直して打ち直す |
| `version_errors` | 開始バージョンより古い記録 | I5 の違反 | `version_errors` | 呼び出し元へ返す | 標準エラーへ出して 2 | 同上 |
| `version_errors` | バージョンとして読めない | `11.00.1` のように、`pattern` は通るが SemVer でない | `versions.parse_version` が `None` | 呼び出し元へ返す | 同上 | 同上 |
| `main` | `--final-version` の形の違い | `v11.1.0`、`11.1`、`-rc.1` の付いた値 | `main`（`[0-9]+\.[0-9]+\.[0-9]+` の全体一致と `parse_version`） | 止める | `argparse` の誤りとして 2 | 直して打ち直す |
| `main` | 形の誤り | `field_errors` か `version_errors` が空でない | `main` | 止める | 誤りを 1 行ずつ標準エラーへ出して 2 | 直して打ち直す |
| `main` | 欠けがある | `gaps` が空でない | `main` | 呼び出し元へ返す | 一覧を標準出力へ、欠けを標準エラーへ出して 1 | 記録を足して打ち直す |

`field_errors` に誤りがあるときは `version_errors` を呼ばない。形の崩れた記録の項目を読まないためである。

### 処理の手順

`latest` が選ぶ記録は次のとおりである。

| `since` | 対象の記録 | 結果 |
| --- | --- | --- |
| 無し | `passed` か `failed` がある | その中で `at` が最も新しいもの |
| 無し | `not_run` だけがある | `not_run` の中で `at` が最も新しいもの |
| 無し | 何も無い | `None` |
| あり | `ndf` が `since` 以上の `passed` か `failed` がある | その中で `at` が最も新しいもの |
| あり | 上が無い | `None` |

`at` が同じ `passed` と `failed` があるときは `failed` を選ぶ。確かめていない成功を数えないためである。

`gaps` の判定は次のとおりである。

| 対象 | 条件の組み合わせ | 欠け |
| --- | --- | --- |
| 対応表の行 | 記録が無く、`not_built` も無い | 条件 1 |
| 表に無い機能 | 記録が無い | 条件 1 |
| `kind` が `non-regression` の行 | `latest(記録, final_version)` が `None` か、`passed` でない | 条件 2 |
| 不具合 | `latest(記録, final_version)` が `None` | 条件 3 |

対応表に「11.x ではその機能を作らない」理由（`not_built`）が書かれた行は、記録が無ければ今の結果を「未実行」とし、理由には `not_built` の内容を出す。記録があれば記録を使う。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Entry` | 型（`NamedTuple`） | `parity/field/report.py` | `target`（`row`・`feature`・`defect`）、`key`、`label`、`non_regression`、`not_built`、`observations` |
| `FIELD` | 定数 | `parity/field/report.py` | `report.py` のあるディレクトリ |
| 結果の日本語の表示 | 定数 | `parity/field/report.py` | `render` の箇条のとおり |

`Entry` は今の結果を持たない。`latest` で毎回導くので、記録と食い違う値ができない。開始バージョン・不具合・機能の一覧は `targets.json` だけが持ち、コードにコピーしない。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `load` | `table.load`・`table._read` | `parity/table.py` を読む | 対応表は `table.load("features")` で読む。`_read` は `parity/` の直下の固定の名前だけを読むので、記録には使えない |
| `version_errors`・`latest` | `scripts/lib/versions.py` の `parse_version` | `grep -rn "semver" scripts/lib/*.py` | 使う。`scripts/` の下で `semver` を呼ぶのは `versions.py` だけと決まっているので、`report.py` は `semver` を直接呼ばない |
| `entries`・`gaps` | `table.entrypoints`・`table.user_commands` | `parity/table.py` を読む | 移行先を引く関数で、記録を扱わないので使えない |
| `render` | `scripts/lib/mdtable.py` の `table_markdown`・`cell_text` | `scripts/lib/` の一覧と `mdtable.py` を読む | 使わない。このモジュールを読むと `tabulate` のグループが要り、設計文書の外部の調査で使わないと決めている。セルの直し方（`\|` と改行）は同じにする |
| `main` | `scripts/lib/ndf_wrappers.py` の `require` | `check-script-structure.py` の説明を読む | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `load` | 複数のファイルをファイル名の順に読む | `records/` が空 | `targets.json` が無い、構文の誤り |
| `version_errors` | 開始バージョン以上の記録は空の一覧 | 開始バージョンと同じ値、`11.0.9` は `11.0.13` より古い、古い `not_run` は誤りにしない | 古い `passed`、SemVer でない値 |
| `entries` | 対応表の全行と、対象の機能・不具合が 1 件ずつ出る | 記録の無い行、`not_built` の行 | — |
| `latest` | 古い `failed` と新しい `passed` は `passed` | 新しい `not_run` は過去の `passed` を打ち消さない、`at` が同じなら `failed`、`ndf` が `since` と同じ | `since` より古い記録だけなら `None` |
| `render` | 落ちた後に通った行に、落ちた記録の番号が残る | `pr: null`、`\|` と改行を含む値 | — |
| `gaps` | 欠けの無い組は空の一覧 | 指定のバージョンと同じ記録は欠けにならない | 記録なしの行と機能、退行させない行の `not_run` だけ・`failed`（`issue` があっても）・古い `passed` だけ、不具合の古い記録だけ |
| `main` | 指定無しは 0、欠けの無い組の `--final-version` は 0 | — | 欠けは 1、形の誤り・読めないファイル・`--final-version` の形の違いは 2 |

`main` の欠けの無い記録の組は、`test_field.py` が実際の対応表の id から `tmp_path` に記録を作って渡す。リポジトリに入れる記録と対象は、`main([])` が 0 を返すことで確かめる。

## テストの収集と説明の文書

満たす決定: 決定 8、受け入れ条件 5

これまで、ルートの `conftest.py` は `scripts/ndf-next-parity` をディレクトリごと収集から外していた。この設計では、`collect_ignore_glob` を次の値にする。

```python
collect_ignore_glob = [
    "plugins/*/dev.agy",
    "plugins/ndf",
    "scripts/ndf-next-parity/tests/test_skill_table.py",
    "scripts/ndf-next-parity/tests/test_trial_probe.py",
]
```

2026-12-01 に、除外を一時的にこの 2 ファイルに変えて確かめた。`scripts/ndf-next-parity` と `scripts/tests/test_root_conftest.py` を流すと、42 件が通った。リポジトリ全体の収集でほかのテストと名前が重ならないかは、全体テストで確かめる。

| ファイル | 直すこと |
| --- | --- |
| `conftest.py` | 除外の直前のコメントに、2 ファイルを外す理由を足す（`test_skill_table.py` は `ndf` を読めず、`test_trial_probe.py` は削除済みの `plugins/ndf-next` を指す） |
| `scripts/ndf-next-parity/tests/conftest.py` | docstring の「ndf-next の依存の環境で流す」「このディレクトリを収集から外す」を、ルートの環境で `test_table.py`・`test_field.py` を流し、2 ファイルを外すことへ直す |
| `scripts/ndf-next-parity/README.md` | ファイルの表に `field/` を足し、記録の形・根拠にできるもの・一覧のコマンドのセクションを足す |
| `docs/specifications/ndf-rebuild-review-scope.md` | 「根の pytest は収集から外す」と書いた段落を、除外する 2 ファイルの説明へ直す |
