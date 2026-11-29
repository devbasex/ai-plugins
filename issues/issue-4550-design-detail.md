# #4550 の詳細設計: スプリント実行計画と並列開発計画を同じ JSON の形で書き、耐久ワークフローが両方から組む

この文書は、設計文書 [issue-4550-design.md](./issue-4550-design.md) の構成要素と構造を、ファイルと関数の粒度に下ろしたものである。書き方と、別ファイルにする条件は `design` の `references/detailed-design.md` にある。

新設する関数は 2 つ以上あり（`read_plan_file`・`work_order` など）、シグネチャを変える既存の関数もある（`create_lane`・`_touch_hits` など）。そのため、詳細設計を別ファイルにした。

根拠にする決定は、設計書の決定 1〜4・6・7・10 だけである。決定 5・8・9 は範囲の確認（2026-11-29）で外した欠番で、この文書でも扱わない。設計書に無い仕組みと条件は足していない。

## 地図

パッケージとモジュールの構成を次に示す（触るファイルだけ。`*` は新設）。

```text
plugins/ndf/
├── contracts/workflow/
│   ├── sprint-plan.schema.json *        スプリント実行計画の形
│   └── parallel-plan.schema.json        並列開発計画の形と、共通の $defs
├── contracts/schemas/io/
│   ├── lanes.args.schema.json           ndf lanes の引数（ndf check --write-spec が作り直す）
│   └── lanes.result.schema.json         ndf lanes の結果（レーンの項目に goal を足す）
├── docs/contracts/commands.md           サブコマンドの引数の表（ndf check --write-spec が作り直す）
├── src/ndf/progress/
│   ├── plan/
│   │   ├── __init__.py                  計画のファイルを読む・検査・展開・作成・再開・レーンの追加と移動・状態の出力
│   │   └── cli.py                       ndf lanes の引数
│   └── lane/
│       ├── types.py                     LaneSpec・LaneRow・PlanView・RowSeed
│       ├── fold.py                      事象の新しい欄の畳み込み
│       ├── __init__.py                  create_lane（行の種）
│       └── rules.py                     I13 を行の触る場所で判定する
├── src/ndf/checks/
│   ├── words.py                         廃止した語の検査（項目の名前と deprecated_except を外す）
│   └── rules.json                       words.examples に sprint-plan.md を足す
├── src/ndf/domains/records/glossary_decide.py   意味の説明の検査でも deprecated_except を外す
└── tests/
    ├── progress/{test_plan.py,test_lane.py}
    ├── checks/test_words.py
    ├── domains/records/test_glossary.py
    └── support/plan_decls.py
docs/glossary/glossary.json              廃止した語と deprecated_except を載せる
```

**依存の向き。** `plan/cli.py` → `plan/__init__.py` → `lane/__init__.py` → `lane/rules.py`・`lane/fold.py` → `lane/types.py` の一方向で、輪は無い。新しい型の `RowSeed` は `lane/types.py` に置く。`plan/__init__.py` はこれを `lane` の再公開（`lane/__init__.py` の import）から使う。`lane` の側から `plan` を読まない。2 つのスキーマのうち、`sprint-plan.schema.json` が `parallel-plan.schema.json` の `$defs` を `$ref` で指し、逆向きの参照は無い。`checks/words.py` と `glossary_decide.py` は、どちらも用語集の JSON を読むだけで、互いに依存しない。型の関係は設計書の「ドメインモデル」の集約の表にあるので、ここでは図を描き直さない。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/contracts/workflow/sprint-plan.schema.json` | 新設 | スプリント実行計画の形を決める | `parallel-plan.schema.json` の `$defs` | — | — |
| `plugins/ndf/contracts/workflow/parallel-plan.schema.json` | 変更 | レーンに `sprint_plan` を足し、共通の定義を `$defs` に置く | — | — | — |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | 2 つの計画を読み、検査し、行へ展開して計画を作る。再開・追加・移動・状態の出力も行う | `ndf.contracts`・`ndf.progress.lane`・`graphlib`・`hashlib` | モジュール `ndf.progress.plan`、`PlanFile`・`PlanInputs`（新設） | 新設: `_json_of`・`plan_kind`・`read_plan_file`・`plan_digest`・`read_inputs`・`sprint_plan_errors`・`link_errors`・`single_plan_doc`・`work_order`・`lane_seeds`・`source_of`・`resolve_after`・`_works_by_lane`・`start_from`・`source_mismatch`・`resume_plan`・`_replace_target`・`_replace_afters`。変更: `read_doc`・`_lane_kind`・`lane_payload`・`plan_payload`・`create_plan`・`add_lane`・`change_lane`・`move_row`・`_row_item`・`_lane_items` |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | 変更 | `init`・`start`・`lane add` がスプリント実行計画のファイルを受け取り、`start` が `--resume` を受け取る | `ndf.progress.plan` | モジュール `ndf.progress.plan.cli` | 新設: `_replace_ref`。変更: `parser`・`_cmd_create`・`_cmd_lane_add`（モジュールの説明の使い方の行も直す） |
| `plugins/ndf/src/ndf/progress/lane/types.py` | 変更 | 行に作業の名前と作業の触る場所を、レーンに目標と指したスプリント実行計画を、計画にファイルの要約を持たせる | — | `LaneSpec`・`LaneRow`・`PlanView`（変更）、`RowSeed`（新設） | — |
| `plugins/ndf/src/ndf/progress/lane/fold.py` | 変更 | 事象の新しい欄を畳み込む。欄の無い古い事象は空として読む | `lane/types.py` | モジュール `ndf.progress.lane.fold` | 変更: `_spec`・`_plan_base`・`_row_from` |
| `plugins/ndf/src/ndf/progress/lane/__init__.py` | 変更 | レーンを作るときに、行ごとの作業の名前と触る場所を書く | `lane/types.py`・`store` | モジュール `ndf.progress.lane` | 変更: `create_lane`。`RowSeed` を再公開する |
| `plugins/ndf/src/ndf/progress/lane/rules.py` | 変更 | I13 を、同じリポジトリ内で比較対象になる `touches` の組ごとに計画全体で 1 回だけ比べて判定する | `lane/types.py` | モジュール `ndf.progress.lane.rules` | 新設: `_row_touches`・`_origins`。変更: `_touch_hits`・`_concurrent_pairs`・`_touch_errors` |
| `plugins/ndf/src/ndf/checks/words.py` | 変更 | 廃止した語の検査で、項目の名前と `deprecated_except` の語に当たる出現を外す | `ndf.checks.model` | `BannedWords`（変更） | 新設: `_exempt_from`・`_exempted`。変更: `banned_words`・`_check_source`（`check` は渡す値が増えるだけ） |
| `plugins/ndf/src/ndf/checks/rules.json` | 変更 | `words.examples` に `skills/issue-plan-strategy/references/sprint-plan.md` と語を足す | — | — | — |
| `plugins/ndf/src/ndf/domains/records/glossary_decide.py` | 変更 | 意味の説明の検査（`deprecated_in_meanings`）でも、`deprecated_except` の語を隠してから探す | — | モジュール `glossary_decide` | 変更: `_live` |
| `plugins/ndf/tests/progress/test_plan.py` | 変更 | 計画の作成・再開・追加・移動・状態の出力と、2 つのスキーマを縛る | `ndf.progress.plan` | — | — |
| `plugins/ndf/tests/progress/test_lane.py` | 変更 | 畳み込みと I13 の判定と比較の回数を縛る | `ndf.progress.lane` | — | — |
| `plugins/ndf/tests/checks/test_words.py` | 変更 | 廃止した語の検査の代表例（項目の名前・`deprecated_except`・`words.examples`）を縛る | `ndf.checks.words` | — | — |
| `plugins/ndf/tests/domains/records/test_glossary.py` | 変更 | 意味の説明の検査で `deprecated_except` の語を数えないことを縛る | `glossary_decide` | — | — |
| `plugins/ndf/tests/support/plan_decls.py` | 変更 | スプリント実行計画と `sprint_plan` のレーンの設定を組み立てる手を足す | — | — | 新設: `sprint_doc`・`work`・`sprint_decl`（テストの共通部品） |
| `plugins/ndf/contracts/schemas/io/lanes.result.schema.json` | 変更 | `ndf lanes` の結果の `items` の要素に `goal`（文字列。値が無いレーンではキーを省く）を足す。行の要素は閉じていないので `work` は足さなくても通る | — | — | — |
| `plugins/ndf/contracts/schemas/io/lanes.args.schema.json` | 変更（生成） | `init`・`start`・`lane add` の新しい引数を載せる。`parser` を直した後に `ndf check --write-spec` で作り直し、手で直さない | `plan/cli.py` の `parser` | — | — |
| `plugins/ndf/docs/contracts/commands.md` | 変更（生成） | `ndf lanes` の引数の表。同上 | 同上 | — | — |
| `docs/glossary/glossary.json` | 変更 | 2 つの計画の項目に、`deprecated`・`deprecated_except` と、実装した後の `source` を書く | — | — | — |

**手順書と名前だけを直すファイルは、関数を持たないので地図の表に並べない。** 直す中身は下の「手順書」と「名前だけを直すファイル」の節に書く。ファイルの一覧は、設計書の「設計の結果」の表と「構成要素」の「名前だけを直すファイル」の表にある。

## スプリント実行計画のスキーマと並列開発計画のスキーマ

満たす決定: 決定 2・4、受け入れ条件 2

この 2 つのスキーマは関数を持たない。それぞれの欄の定義を次に示す。

**`parallel-plan.schema.json` の `$defs`（共通の定義）**

| 定義 | 形 | 使う所 |
| --- | --- | --- |
| `name` | 今と同じ（`^[a-z0-9][a-z0-9-]*$`） | 計画・レーン・スプリント実行計画・作業の名前 |
| `touches`（新設） | `{"type": "array", "items": {"type": "string", "minLength": 1}}` | レーンの `touches`・作業の `touches` |
| `issues`（新設） | `{"type": "array", "minItems": 1, "items": {"type": "integer", "minimum": 1}}` | `input` の `issues`・作業の `issues` |
| `after_names`（新設） | `{"type": "array", "items": {"$ref": "#/$defs/name"}}` | 作業の `after`（同じ計画の兄弟の名前） |
| `lane` | 今の欄に `sprint_plan`（`$ref: #/$defs/name`）を足す。`oneOf` は `rows`・`input`・`sprint_plan` の 3 つにする。`required` は `name` だけにし、`touches` は `rows`・`input` の枝で必須、`sprint_plan` の枝で禁止（`not: {required: ["touches"]}`）とする。`after` の要素は今どおり `minLength: 1` の文字列（`<レーン>` か `<レーン>/<行か作業の名前>`） | 並列開発計画のレーンと、`lane add` のレーンの設定 |

`version` は `1` のままにする（決定 4）。

**`sprint-plan.schema.json`（新設）**

| 欄 | 形 |
| --- | --- |
| 最上位 | `additionalProperties: false`。`required: ["version", "name", "goal", "works"]` |
| `version` | `{"const": 1}` |
| `name` | `{"$ref": "parallel-plan.schema.json#/$defs/name"}` |
| `goal` | `{"type": "string", "minLength": 1}` |
| `works` | `{"type": "array", "minItems": 1, "items": {"$ref": "#/$defs/work"}}` |
| `$defs/work` | `additionalProperties: false`。`required: ["name", "issues", "touches"]`。`name`・`issues`・`touches` は並列開発計画の `$defs` を参照し、`after` は `after_names` を、`args` は `{"type": "array", "items": {"type": "string"}}` を使う |

**`$ref` を別のファイルへ向けても読める。** 今の検証器（`contracts._SHIPPED_REGISTRY`）は、`referencing` の `retrieve` で同梱のスキーマを引く。そのため、ファイルをまたぐ `$ref` は今の仕組みのまま解決する。

### 単体テストの観点

| 対象 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 2 つのスキーマ | 設計書の「データ構造」の 2 つの例が通る | `touches: []` は 2 つのスキーマとも通す | `touches: [""]` と、形の違う名前（`A_1`）は、2 つのスキーマが同じに断る。`sprint_plan` のレーンに `touches` を書くと断る。`input`・`rows`・`sprint_plan` を 2 つ書くか、どれも書かないと断る |

## 計画のファイルを読む

満たす決定: 決定 2・4・6・7、受け入れ条件 2・3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_json_of` | `plan/__init__.py` | 新設 | `(path: Path, label: str) -> Any` | ファイルを JSON として読む。`read_doc` と `read_plan_file` が共有する |
| `plan_kind` | `plan/__init__.py` | 新設 | `(doc: Any, path: Path) -> str` | 最上位の欄で、ファイルの種類（`parallel_plan` か `sprint_plan`）を決める |
| `read_plan_file` | `plan/__init__.py` | 新設 | `(path: Path) -> PlanFile` | 計画のファイル 1 つを読み、設計書の「ファイルの種類と誤りの返し方」の 4 つの手順の順に確かめる |
| `plan_digest` | `plan/__init__.py` | 新設 | `(doc: Mapping[str, Any]) -> str` | 正規化した JSON の SHA-256 を 16 進で返す |
| `read_inputs` | `plan/__init__.py` | 新設 | `(paths: Sequence[Path]) -> PlanInputs` | 先頭のファイルと、続くスプリント実行計画をまとめて読む。並びの形と I34 の (4) を確かめる |
| `read_doc` | `plan/__init__.py` | 変更 | 今と同じ | 版の比べ先を、`schema` の `#` より前のファイルの `version` にする。レーンの設定の読み込みで、振る舞いは変えない |

- `read_plan_file`
  - 事後条件: 返す `PlanFile.doc` は、種類に合うスキーマを通っている。`digest` は `plan_digest(doc)` の値である
- `plan_digest`
  - 事後条件: `json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":"))` を UTF-8 にした値の SHA-256 である。そのため、キーの順と空白だけが違う 2 つのファイルは、同じ要約になる
- `read_inputs`
  - 事前条件: `paths` は 1 つ以上
  - 事後条件: `head` は先頭のファイルである。`sprint_plans` は、続くファイルの `name` から `PlanFile` への対応で、名前は重ならない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_plan_file` | JSON として読めない | ファイルが無い・壊れている | `json.loads` の `OSError`・`ValueError` | 呼び出し元へ返す（`PlanInputError`） | 停止の結果 `invalid`（`_STOPPED` の表に無い型。今の `read_doc` と同じ）と、その停止理由の終了コード | 何も書かない。直して打ち直せる |
| `plan_kind` | 種類を決められない | `lanes` と `works` がどちらも無いか、両方ある | 最上位の欄を見る所 | 呼び出し元へ返す（`PlanInputError`） | 同上。文は「`lanes` か `works` のどちらか 1 つを持つ」 | 同上 |
| `read_plan_file` | 新しい版 | `version` が、決めた種類のスキーマの `const` より大きい | 種類を決めた直後 | 呼び出し元へ返す（`InternalError("precondition")`） | 今の `read_doc` と同じく、停止理由 `precondition`（プラグインを更新する） | 同上 |
| `read_plan_file` | 形が違う | スキーマに通らない | `contracts.schema_errors` | 呼び出し元へ返す（`PlanInputError`） | 停止の結果 `invalid` と、誤りの場所と理由の並び | 同上 |
| `read_inputs` | 単独のスプリント実行計画に、続けてファイルを渡した | 先頭が `sprint_plan` で、`paths` が 2 つ以上 | 先頭を読んだ直後（続くファイルを読む前） | 呼び出し元へ返す（`PlanInputError`） | 停止の結果 `invalid`。文は「単独のスプリント実行計画は 1 つだけを受け付ける」 | 同上 |
| `read_inputs` | 続くファイルが並列開発計画 | 2 つ目以降の種類が `parallel_plan` | 続くファイルを読んだ所 | 呼び出し元へ返す（`PlanInputError`） | 停止の結果 `invalid` | 同上 |
| `read_inputs` | 同じ名前のファイルが 2 つある（I34 の (4)） | 外から渡したファイルどうしの `name` が重なる。先頭も比べる対象に入る | すべて読んだ後 | 呼び出し元へ返す（`model.Refused`） | 停止の結果 `refused`。重なる名前と 2 つのパスを返す | 同上 |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `SPRINT_PLAN_SCHEMA` | 定数 | `plan/__init__.py` | `"workflow/sprint-plan.schema.json"` |
| `PLAN_KINDS` | 定数 | `plan/__init__.py` | `{"parallel_plan": ("lanes", PLAN_SCHEMA), "sprint_plan": ("works", SPRINT_PLAN_SCHEMA)}`。種類 → 種類を決める欄とスキーマ。種類の語は `created` の `source.kind` に書く値と同じにする |
| `PlanFile` | 型（`frozen` の dataclass） | `plan/__init__.py` | `kind: str`・`doc: dict[str, Any]`・`path: Path`・`digest: str` |
| `PlanInputs` | 型（`frozen` の dataclass） | `plan/__init__.py` | `head: PlanFile`・`sprint_plans: dict[str, PlanFile]` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_json_of` | `read_doc` の JSON の読み込み | `plan/__init__.py` を読んだ | 今の `read_doc` の頭の処理を取り出す |
| `read_plan_file` | `read_doc` | `plan/__init__.py` を読んだ | 一部を使う。JSON の読み込みと形の検査は同じ処理なので、2 つの関数が内部の手（`_json_of`）を共有する。種類を決める手順が間に入るので、`read_doc` をそのままは呼べない |
| `plan_digest` | `hashlib.sha256` | 標準ライブラリ | 使う |
| `read_inputs` | 無し | `git grep -n "def read_.*plan" plugins/ndf/src` | 当たる関数は無い |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_plan_file` | 2 つの種類のファイルをそれぞれ読む | `version` が `1` ちょうどなら通る | 壊れた JSON・種類が無い・両方ある・`version: 2` は `precondition`（スキーマの検査より前に返る）・形が違う |
| `read_inputs` | 並列開発計画と 2 つのスプリント実行計画を読む | 並列開発計画だけ（続くファイルが 0）を読む | 単独のスプリント実行計画に続けてファイルを渡す・続くファイルが並列開発計画・同じ名前のファイルが 2 つ |
| `plan_digest` | キーの順だけが違う 2 つの文書が同じ値になる | — | 値を 1 つ変えると違う値になる |

## 計画の作成（検査と展開）

満たす決定: 決定 3・4・6・7、受け入れ条件 3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `sprint_plan_errors` | `plan/__init__.py` | 新設 | `(doc: Mapping[str, Any]) -> list[str]` | 1 つのスプリント実行計画の I31・I32・I33 に当たる箇所を並べる |
| `link_errors` | `plan/__init__.py` | 新設 | `(decls: Sequence[Mapping[str, Any]], given: Mapping[str, Mapping[str, Any]], existing: Collection[str] = ()) -> list[str]` | I34 の (1)・(2)・(3) に当たる箇所を並べる。`existing` は計画に既にあるレーンの `sprint_plan` の名前 |
| `single_plan_doc` | `plan/__init__.py` | 新設 | `(sprint_plan: Mapping[str, Any]) -> dict[str, Any]` | 単独のスプリント実行計画から、レーン 1 つの並列開発計画を組む（決定 6） |
| `work_order` | `plan/__init__.py` | 新設 | `(works: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]` | 作業を、依存の先が並んだ作業のうちファイルの並びで最も前のものから 1 つずつ選んで並べる（I35） |
| `lane_seeds` | `plan/__init__.py` | 新設 | `(decl: Mapping[str, Any], sprint_plans: Mapping[str, Mapping[str, Any]]) -> list[lane.RowSeed]` | レーンの最初の行の種を作る。`sprint_plan` のレーンは作業から作り、それ以外は今の `lane_inputs` と同じ |
| `lane_payload` | `plan/__init__.py` | 変更 | `(decl: Mapping[str, Any], machine_id: str, sprint_plan: Optional[Mapping[str, Any]] = None) -> dict[str, Any]` | `sprint_plan` のレーンでは `kind` を `sprint` にし、`touches` を作業の触る場所の和に、`sprint_plan` と `goal` を足す |
| `plan_payload` | `plan/__init__.py` | 変更 | `(doc: Mapping[str, Any], source: Optional[Mapping[str, Any]] = None) -> dict[str, Any]` | `source` があれば `created` の値に足す |
| `source_of` | `plan/__init__.py` | 新設 | `(inputs: PlanInputs) -> dict[str, Any]` | `created` の `source`（先頭の種類と要約、続くスプリント実行計画の名前 → 要約）を作る |
| `resolve_after` | `plan/__init__.py` | 新設 | `(refs: Sequence[str], works: Mapping[str, Mapping[str, str]]) -> tuple[list[str], list[str]]` | `after` の値のうち、`sprint_plan` のレーンを指す `<レーン>/<作業の名前>` を行のキーへ置き換え、置き換えた並びと誤りを返す |
| `_works_by_lane` | `plan/__init__.py` | 新設 | `(view: lane.PlanView, rows: lane.Lanes) -> dict[str, dict[str, str]]` | 保存済みの `sprint_plan` のレーンごとに、作業の名前 → 行のキーを求める |
| `create_plan` | `plan/__init__.py` | 変更 | `(conn, repo, doc, start, sprint_plans: Optional[Mapping[str, Mapping[str, Any]]] = None, source: Optional[Mapping[str, Any]] = None) -> str` | 書く前に I31〜I34 と `after` の置き換えを確かめる。作業から作った行を書き、今どおり同じトランザクションで計画の決まりを確かめる |

- `sprint_plan_errors`
  - 事後条件: 空なら、作業の名前は重ならず（I31）、`works[].after` は同じ計画の作業だけを指して輪にならず（I32）、課題は 2 つの作業に入らない（I33）
- `work_order`
  - 事前条件: `sprint_plan_errors(doc)` が空である（指す先の無い依存と輪が無い）
  - 事後条件: どの作業も、`after` の先の作業より後ろにある。依存の無い 2 つの作業の順は、選ぶ時点でファイルの並びが前のものが先になる
- `lane_seeds`
  - 事後条件: `sprint_plan` のレーンでは、種は `work_order` の順で、`input` は `{"kind": "sprint", "issues": works[].issues}` である。`args` があれば `input["args"]` に写す（今の行の入力と同じ形）。`work` と `touches` には作業の名前と触る場所を入れる。それ以外のレーンでは `work` と `touches` は `None` である
- `resolve_after`
  - 事後条件: `works` にあるレーンを指す `<レーン>/<名前>` は、`<レーン>/<行のキー>` に置き換わる。`works` に無いレーンを指す値と、レーン全体を指す値（`/` が無い）は、そのまま残る
- `create_plan`
  - 事前条件: `doc` は並列開発計画のスキーマを通っている。`sprint_plans` は、`doc` のレーンが指すスプリント実行計画の名前 → 中身である（省けば空）
  - 事後条件: 計画の `created` に `source` が載る（渡したときだけ）。`sprint_plan` のレーンの `lane_added` に `sprint_plan`・`goal`・作業の触る場所の和が載る。作業から作った行の `row_added` に `work`・`touches` が載る。`after` は行のキーで保存される
  - 副作用: ステートマシンの DB へ書く（今と同じトランザクション）

`lane_inputs` は、`input`・`rows` のレーンの種を作る手として `lane_seeds` の中に残す。`_lane_kind` は、`sprint_plan` のレーンでは `sprint` を返すように直す。どちらもシグネチャは変えない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `create_plan` | I31・I32・I33 | スプリント実行計画の中の名前・依存・課題の重なり | `sprint_plan_errors` を、書く前に計画ごとに呼ぶ | 呼び出し元へ返す（`model.Refused`。当たった決まりをすべて `; ` でつなぐ） | 停止の結果 `refused`。`summary` に当たった決まりと、名前・依存・課題を並べる | 何も書かない。直して打ち直せる |
| `create_plan` | I34 の (1)・(2)・(3) | 指したスプリント実行計画が無い・2 つのレーンが同じ計画を指す・渡した計画をどのレーンも指さない | `link_errors` を、書く前に呼ぶ | 同上 | 同上。足りない計画の名前・2 つのレーンの名前・指されない計画の名前を返す | 同上 |
| `create_plan` | 作業の名前が見つからない | `after` が `<sprint_plan のレーン>/<名前>` を書き、その名前の作業が無い（`r1` の形でも行のキーとして読まない） | `resolve_after` | 同上。文は「after の先 `<レーン>/<名前>` がレーンの作業に無い（I21）」 | 同上 | 同上 |
| `create_plan` | 計画の決まり（I13・I19・I21） | レーンどうしの重なりと輪 | 今どおり、書いた後に同じトランザクションで `_new_errors` | 同上（トランザクションを戻す） | 同上 | 戻すので何も残らない。打ち直せる |

### 処理の手順

`create_plan` は次の順に進む。番号は、設計書の「処理の流れ」の図の矢印に対応する。

| 順 | 行うこと | 当たったとき |
| ---: | --- | --- |
| 1 | レーン名の重なりを確かめる（今と同じ） | 断る |
| 2 | 渡したスプリント実行計画ごとに `sprint_plan_errors`、続けて `link_errors(doc["lanes"], sprint_plans)` | 1 つでもあれば、まとめて断る |
| 3 | レーンごとに `lane_seeds` で種を作る。`sprint_plan` のレーンは、種の並びから作業の名前 → `r<番号>` を求める | — |
| 4 | レーンごとに `resolve_after(decl["after"], 3 の対応)` で `after` を置き換える | 誤りがあれば断る |
| 5 | `created`（`plan_payload(doc, source)`）・`lane_added`（`lane_payload`）・`plan_started` を書き、`create_lane` で種から行を書く | — |
| 6 | 今どおり `_new_errors(conn, pid, set())` で計画の決まりを確かめる | 断る（トランザクションを戻す） |

- `work_order` の繰り返しは、作業が 1 つ並ぶたびに 1 回で、作業の数だけで終わる。毎回ファイルの並びを先頭から見るので、計算量は作業の数の 2 乗になる。1 つの計画の作業は人が書く数（数十まで）なので、これで足りる
- 輪の検出（I32）には、今の I21 と同じく `graphlib.TopologicalSorter(graph).prepare()` の `CycleError` を使う。並べ方には `static_order()` を使わない（設計書の「処理の流れ」）

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `sprint_plan_errors` | `rules._after_errors` の輪の検出 | `lane/rules.py` を読んだ | 書き方を倣う（`TopologicalSorter.prepare()`）。`_after_errors` はレーンの `PlanView` を受けるので、作業の並びには使えない |
| `work_order` | `graphlib.TopologicalSorter.static_order` | 設計書の LIB1 | 使えない。並べられる作業どうしの順を約束しない |
| `link_errors` | 無し | `git grep -n "sprint_plan" plugins/ndf/src` | 当たる関数は無い |
| `single_plan_doc` | 無し | 同上 | 同上 |
| `lane_seeds` | `lane_inputs` | `plan/__init__.py` を読んだ | `input`・`rows` のレーンでは使う |
| `source_of` | `plan_digest` | この設計で新設 | 使う |
| `resolve_after` | `rules._target` | `lane/rules.py` を読んだ | 書き方を倣う（`partition("/")`）。`_target` は非公開の手なので、`plan` の側からは呼ばない |
| `_works_by_lane` | 無し | `git grep -n "\.work\b" plugins/ndf/src/ndf/progress` | 当たる関数は無い |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `create_plan` | 並列開発計画と 2 つのスプリント実行計画で作ると、`status` にレーン・作業の名前・目標が出る。耐久ワークフローの `wakeable_lanes` が最初の作業の行を返す | 作業 1 つのスプリント実行計画でも作る | I31〜I34 のそれぞれで断り、ステートマシンが 1 つも残らない。`lfac/r1` を書き、`r1` という作業が無ければ断る |
| `work_order` | ファイルの並びが B・A・C で、B が C の後のとき、A・C・B に並ぶ | 依存の無い作業だけなら、ファイルの並びのまま | — |
| `single_plan_doc` | `s1` から、計画名とレーン名が `s1` で `rules` が空の計画を組む | — | — |
| `resolve_after` | `lfac/review-scope` を `lfac/r1` に置き換える | レーン全体（`lfac`）と `input` のレーンの `ldoc/r2` は、そのまま残る | 無い作業の名前は誤りを返す |

## start の再開と保存済みの計画を選ぶ入口

満たす決定: 決定 4・6・7、受け入れ条件 3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `start_from` | `plan/__init__.py` | 新設 | `(conn: sa.Connection, repo: str, inputs: PlanInputs) -> str` | 設計書の「`start` の動き」の手順 3・4 を行う。計画が無ければ作って始め、あれば要約を比べてから `start_plan` で始めるか再開する |
| `source_mismatch` | `plan/__init__.py` | 新設 | `(saved: Optional[Mapping[str, Any]], inputs: PlanInputs) -> Optional[str]` | 保存済みの `source` と渡したファイルの要約を比べる。違えば理由の文を、同じなら `None` を返す。`saved` が無ければ、渡したファイルの形式によらず理由の文を返す（下の事後条件） |
| `resume_plan` | `plan/__init__.py` | 新設 | `(conn: sa.Connection, repo: str, name: str) -> str` | ファイルを読まずに、保存済みの計画を名前で選び、`start_plan` で始めるか再開する |

- `start_from`
  - 事前条件: `inputs` は `read_inputs` が返した値である（設計書の手順 1・2 は済んでいる）。保存済みの計画を探す前に、全ファイルを 1 回ずつ読んで検証し、要約を求めてある
  - 副作用: ステートマシンの DB へ書く（作成か `plan_started`）
- `source_mismatch`
  - 事後条件: `None` を返すのは、`saved` があり、先頭の種類と要約が同じで、続くスプリント実行計画の名前の集まりと名前ごとの要約が同じときだけである。続くファイルを渡した順は比べない
  - `saved` が無い（前の版で作った計画）場合は、渡したファイルが作成に使ったものと同じかを確かめられないので、従来の形式のファイル（スプリント実行計画を指すレーンの無い並列開発計画 1 つだけ）を渡したときも含め、保存済みの計画が前のバージョンの NDF で作られたことと `ndf lanes start --resume <計画名>` の案内を含む理由の文を返す。ファイルの指定だけで、保存済みの別の課題を起動しないためである
- `resume_plan`
  - 計画の有無と状態は `lane.read_plan` の 1 回の読み取りで確かめ、読んだ `view` を `start_plan` に渡す（計画のメタデータを読み直さない）。計画が無ければ、`lane.read_plan` の断りを「計画 `<名前>` は無い。作るときはファイルを渡す」に置き換えて返す

`PlanView` に `source` を持たせるので、`start_from` は `lane.read_plan` の値から `source` を読む。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `start_from` | 同じ名前の別の計画がある | 先頭の種類か要約、続くファイルの名前の集まりか要約のどれかが違う。または、`source` の無い前の版の計画にファイルを渡した（形式によらない） | `source_mismatch` | 呼び出し元へ返す（`PlanInputError`） | 停止の結果 `invalid`。「同じ名前の別の計画がある」と、保存済みの計画の種類と、`ndf lanes start --resume <計画名>` を返す | 何も書かない。保存済みの計画が要約（`source`）を持ち、要約が異なる場合は、作成に使ったファイルで打ち直せる。保存済みの計画が要約を持たない（前の版の NDF で作った）場合は、ファイルを渡すと何度でも断るので、保存済みの計画を続けるときは `--resume` で計画名を指定する |
| `start_from` | 始められない状態 | 計画が実行中・完了・中止 | `start_plan`（今と同じ） | 呼び出し元へ返す（`model.Refused`） | 停止の結果 `refused`（今と同じ文） | 同上 |
| `resume_plan` | 計画が無い | その名前の計画のステートマシンが無い | `lane.read_plan` | 呼び出し元へ返す（`model.Refused`）。作らない | 停止の結果 `refused`。「計画 `<名前>` は無い。作るときはファイルを渡す」 | 何も書かない |
| `resume_plan` | 始められない状態 | 同上 | `start_plan` | 同上 | 同上 | 同上 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `start_from` | 同じファイルを渡すと再開する。続く 2 つのファイルの順だけを入れ替えても再開する | `source` の無い前の版の計画に、同じ名前の従来の形式の並列開発計画・スプリント実行計画・スプリント実行計画を指すレーンを持つ並列開発計画のどれを渡しても、`source_mismatch` が `--resume` を案内する文を返す（`source_mismatch` を直接呼んで確かめ、DB を開かない）。従来の形式のファイルを `start_from` に渡すと何も書かずに断り、`resume_plan` なら名前で再開する | 単独の `s1` を作った後、名前が `s1` で中身の違うスプリント実行計画か並列開発計画を渡すと、何も書かずに断る。計画がある `start` に、単独のスプリント実行計画と続くファイルを渡すと断る（`read_inputs` が先に断る） |
| `resume_plan` | 区切りで止めた `s1` の元のファイルを手直しした後も、`--resume s1` で保存済みの行のまま再開する | — | その名前の計画が無ければ、何も作らずに断る |

## レーンの追加と作業の行の移動

満たす決定: 決定 4・7、受け入れ条件 3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `add_lane` | `plan/__init__.py` | 変更 | `(conn, pid, decl, request=None, sprint_plan: Optional[PlanFile] = None, replace: Optional[tuple[str, str]] = None) -> str` | 今の追加に、I34 の確かめ・作業から作る行・`after` の置き換え・`--replace` を足す |
| `_replace_target` | `plan/__init__.py` | 新設 | `(view: lane.PlanView, rows: lane.Lanes, src: tuple[str, str], decl: Mapping[str, Any], sprint_plan: Mapping[str, Any]) -> lane.LaneRow` | `--replace` の手順 1・2（指した行が未着手か・作業がちょうど 1 つか・課題の集まりが等しいか・実効のリポジトリが同じか）を確かめ、元の行を返す |
| `_replace_afters` | `plan/__init__.py` | 新設 | `(view: lane.PlanView, rows: lane.Lanes, src: tuple[str, str], dest: str) -> tuple[list[str], dict[str, list[str]]]` | `--replace` の手順 3 を組み立てる。足すレーンへ加える `after` と、レーン → 書き直した後の `after` 全体（別のレーンの付け替えと、元のレーンへ加える待ち）を返す |
| `change_lane` | `plan/__init__.py` | 変更 | 今と同じ | `changes["after"]` を `resolve_after` で行のキーへ置き換えてから書く |
| `move_row` | `plan/__init__.py` | 変更 | 今と同じ | 作業から作った行（`row.work` がある行）を断る（I37） |

- `add_lane`
  - 事前条件: `decl` はレーンの設定のスキーマを通っている。`decl` が `sprint_plan` を持てば、`sprint_plan` はそのファイルである
  - 事後条件: 足したレーンの `lane_added` に `sprint_plan`・`goal` と、行のキーへ置き換えた `after` が載る。`replace` があれば、元の行が中止になり、元の行を指していた別のレーンの `after` が `<足すレーン>/r1` を指す。元のレーン全体を指す `after` には `<足すレーン>/r1` が加わる。元の行より後ろに未着手の行があれば、元のレーンの `after` にも `<足すレーン>/r1` が加わる。断ったときは、どれも書かれない
  - 副作用: ステートマシンの DB へ書く（今と同じく、`lock_plan` の中の 1 つのトランザクション）
- `_replace_afters`
  - 事後条件: 足すレーンへ加える `after` は、元のレーンで元の行より前にある終わっていない行（`<元のレーン>/<行のキー>`）と、元のレーンの満たされていない `after` である。既に満たされた依存は入れない。値は行のキーで書く（コマンドが組み立てる値なので、作業の名前を経ない）

### 処理の手順

`add_lane` は次の順に進む。手順 1〜3 は、設計書の「作業から作った行を移す手順」の番号である。

| 順 | 行うこと | 当たったとき |
| ---: | --- | --- |
| a | `lock_plan` を取り、計画を読む。レーン名の重なりとリクエストを確かめる（今と同じ）。`before = _errors_now(...)` | 断る |
| b | `sprint_plan` を渡したら、`sprint_plan_errors` と `link_errors([decl], {name: doc}, existing)` を呼ぶ。`existing` は計画に既にあるレーンの `LaneSpec.sprint_plan` の集まり | 断る |
| c | `replace` があれば `_replace_target`（手順 1・2） | 断る |
| d | `resolve_after(decl["after"], _works_by_lane(...))`。`replace` があれば、`_replace_afters` の 1 つ目の値を足す（手順 3） | 誤りがあれば断る |
| e | 計画のステートマシンへ、`lane_added` と、`_replace_afters` の 2 つ目の値ごとの `lane_changed`（`set` と同じ形の `{"after": [...]}`）と、`request_closed` を書く。続けて `create_lane` で種から行を書く | — |
| f | `replace` があれば、`lane.cancel_row` で元の行を中止にする（`checked_write` を通る） | `checked_write` が断る |
| g | `_new_errors(conn, pid, before)` で計画の決まりを確かめる（手順 4）。`replace` があれば、`rules._referenced` が元の行を含まないことも確かめる（I18） | 断る（トランザクションを戻す） |

- f を e の後に置くのは、行の状態を書く唯一の関数（`checked_write`）を通すためである。e で別のレーンの `after` を付け替えてあるので、f の I18 の確かめ（`change_errors`）は、付け替えた後の参照で判定する
- f の `checked_write` の判定は、f の直前の状態と比べて新しく生まれた違反だけを断る。足したレーンと元の行の課題の重なり（I19）は f の直前にあり、f で消える。最終の判定は g が、a の時点と比べて行う
- 手順 4 の輪（元の行の前と後ろの両方に終わっていない行があるとき、2 つのレーンの `after` が互いを指す）は、g の I21 が断る

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `add_lane` | I34 の (1)・(2)・(3) | 指したファイルを渡していない・既にあるレーンと同じ計画を指す・渡したファイルを足すレーンが指さない | b の `link_errors` | 呼び出し元へ返す（`model.Refused`） | 停止の結果 `refused`。`--request` のリクエストは開いたまま残る | トランザクションを戻す。直して打ち直せる |
| `_replace_target` | 指した行が無いか、未着手でない | レーンか行のキーの誤り、実行中か終わった行 | c | 同上 | 同上。文は「実行中か終わった行は移さない」など | 同上。元の行も `after` も残る |
| `_replace_target` | 移す先の形が違う | `sprint_plan` のレーンでない・作業が 1 つでない・課題の集まりが違う・実効のリポジトリが違う | c | 同上 | 同上。当たった条件を並べる | 同上 |
| `add_lane` | 計画の決まり（I13・I19・I21・I18） | 足したレーンの触る場所が重なる・待ちが輪になる | g | 同上（トランザクションを戻す） | 同上。I13 なら、重なった行の書き方（設計書の表）で `after` を書いて打ち直す | 同上 |
| `change_lane` | 作業の名前が見つからない | `--after` の値が無い作業を指す | `resolve_after` | 呼び出し元へ返す（`model.Refused`） | 停止の結果 `refused` | 何も書かない |
| `move_row` | 作業から作った行を移そうとした（I37） | 元の行が `work` を持つ | `row.work` を見る所（`cancel_row` の前） | 呼び出し元へ返す（`model.Refused`） | 停止の結果 `refused`。「作業から作った行は移せない。新しいスプリント実行計画にして `lane add --replace` で足す」 | 何も書かない |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `lane add --replace` と、別のオーガナイザーの `set`・`row` のコマンド、耐久ワークフローの行の起動 | 計画とレーンのステートマシン | 今の `lock_plan`（PostgreSQL では計画のキーの advisory lock、SQLite では書き込みのトランザクションが 1 つ）と、1 つのトランザクション | 冪等ではない（同じ `lane add` を 2 回打つと、2 回目はレーン名の重なりで断る）。途中で落ちればトランザクションが戻り、何も残らないので、打ち直せる |

耐久ワークフローは、確定したステートマシンだけを読む。そのため、e〜g の途中の状態（付け替えたが元の行をまだ中止していない状態など）を見て行を起動することはない。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `add_lane` | 設計書の「テスト設計」の `lane add --replace` の行の正常の場合（付け替え・レーン全体への待ち・元のレーンの後ろの待ち・前の待ちの引き継ぎ）。別のスプリント実行計画を指すレーンを、既にあるレーンの計画のファイルを渡さずに足せる | 元の行がレーンの最後の未着手の行 | 同じ行の異常の場合（I13・実行中の行・課題の違うファイル・作業 2 つ・リポジトリの違い・前と後ろの両方に終わっていない行の I21）は、どれも何も書かずに断り、元の行は未着手のまま残る。`--request` と組んで断ると、リクエストが開いたまま残る |
| `move_row` | `row add` で足した行は、レーン間で移せる | — | 作業から作った行は断る |
| `change_lane` | `--after lfac/review-scope` を行のキーで保存する | — | 無い作業の名前は断る |

## レーンの型と畳み込み

満たす決定: 決定 4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `create_lane` | `lane/__init__.py` | 変更 | `(conn: sa.Connection, key: tuple[str, str, str], plan_id: str, seeds: Sequence[RowSeed]) -> str` | 種ごとに `row_added` を書く。`work` を持つ種は、`payload` に `work` と `touches` も書く |
| `_spec` | `lane/fold.py` | 変更 | 今と同じ | `sprint_plan`・`goal` を `body.get` で読む |
| `_plan_base` | `lane/fold.py` | 変更 | 今と同じ | `created` の `source` を `body.get` で読む |
| `_row_from` | `lane/fold.py` | 変更 | 今と同じ | `row_added` の `work`・`touches` を `payload.get` で読む |

型の欄は次のとおりである。どれも既定値を持つので、欄の無い古い事象は空として読む。

| 型 | 足す欄 | 既定値 |
| --- | --- | --- |
| `LaneSpec` | `sprint_plan: Optional[str]`・`goal: Optional[str]` | `None` |
| `LaneRow` | `work: Optional[str]`・`touches: Optional[tuple[str, ...]]` | `None` |
| `PlanView` | `source: Optional[dict[str, Any]]` | `None` |
| `RowSeed`（新設、`frozen` の dataclass） | `input: dict[str, Any]`・`work: Optional[str] = None`・`touches: Optional[tuple[str, ...]] = None` | — |

`_row_from` が、`row_added` の後の事象（`row_started` など）で `replace` を使うのは今と同じである。そのため、`work` と `touches` は、行の状態が変わっても残る。`store.SCHEMA_VERSION` と表の列は変えない。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `fold_lane`・`fold_plan` | 新しい欄を持つ事象から、`work`・`touches`・`sprint_plan`・`goal`・`source` が読める | 欄の無い古い事象は `None` として読み、今の計画が今どおり起動する | — |

## 計画の決まり（I13）

満たす決定: 決定 4、受け入れ条件 3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_row_touches` | `lane/rules.py` | 新設 | `(spec: LaneSpec, row: LaneRow) -> tuple[str, ...]` | 行の触る場所を返す。作業から作った行は行の `touches`、それ以外はレーンの `touches` |
| `_origins` | `lane/rules.py` | 新設 | `(name: str, spec: LaneSpec, rows: list[LaneRow]) -> dict[tuple[str, ...], tuple[tuple[str, ...], list[LaneRow]]]` | レーンの終わっていない行を、触る場所の出どころのキーでまとめる。キー → 触る場所と行の並び |
| `_touch_hits` | `lane/rules.py` | 変更 | `(xs: tuple[str, ...], ys: tuple[str, ...]) -> list[str]` | 2 つの触る場所の並びの重なる組を返す（引数をレーンから触る場所の並びに変える） |
| `_concurrent_pairs` | `lane/rules.py` | 変更 | `(edges, a: str, xs: list[LaneRow], b: str, ys: list[LaneRow]) -> list[str]` | 渡した 2 つの行の並びのうち、同時に動き得る組を返す（引数をレーン全体から行の並びに変える） |
| `_touch_errors` | `lane/rules.py` | 変更 | 今と同じ | 設計書の「触る場所の比較は、触る場所の並びの組ごとに 1 回にし、重なる組だけ同時に動き得るかを調べる」の 4 つの手順で判定する |

- `_origins`
  - 事後条件: 作業から作った行のキーは `(レーン, 作業の名前)`、それ以外の行のキーは `(レーン,)` である。終わっていない行を 1 つも持たないキーは返さない
- `_touch_errors`
  - 事後条件: 旧い形の行だけの 2 つのレーンでは、`_touch_hits` を 1 回だけ呼ぶ。重ならなければ `_concurrent` を呼ばない。誤りの文の形（`同時に動き得る行 … の触る場所が重なる（I13）: …`）は今と同じで、レーンの組と触る場所の並びの組ごとに 1 件である。1 件の中では、同時に動き得る行の組をキーの組ごとに ` / ` で区切って並べ、重なるパスの一覧は 1 回だけ載せる（設計書の同じ節の手順 4）。`_origins` はレーンごとに 1 回だけ呼ぶ。同じレーンの中で触る場所の並びが同じキーは、`_touch_hits` の 1 回の比較にまとめる。触る場所の並びの組（先のレーンの並び, 後のレーンの並び）ごとに `_touch_hits` を 1 回だけ呼び、重なった組についてだけ、その組を持つすべてのレーンの組を列挙して結果を当てる。レーンの組の一覧は、比べる前に展開して保持しない。結果は保持せず、キャッシュも使わない（理由は設計書の同じ節の実測）。返す誤りの順は、レーンの組・並びの組の順で、レーンの組ごとに比べた場合と同じである

`next_row`・`change_errors`・`_order_graph` は変えない（設計書の「構成要素」）。

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_touch_errors` | 2 つのレーンの実効のリポジトリが違う | 飛ばす（触る場所を比べない） |
| `_touch_errors` | 同じリポジトリで、キーの組の触る場所が重ならない | そのキーの組の `_concurrent` を呼ばない |
| `_touch_errors` | 同じリポジトリで、キーの組の触る場所が重なり、同時に動き得る行の組がある | そのレーンの組と触る場所の並びの組の誤り 1 件に、行の組を足す（パスの一覧は 1 件に 1 回） |
| `_touch_errors` | 同じリポジトリで、キーの組の触る場所が重なり、どの行の組にも前後の鎖がある | 誤りにしない |

- 計算量の注意: 触る場所の比較の回数は、同じリポジトリ内で比較対象になる `touches` の組の数で、計画全体で同じ組を 1 回だけ比べる。レーンの組ごとに見ても、2 つのレーンの異なる触る場所の並びの数の積を超えない。作業の組の数も超えない。同じ触る場所の並びの組は、レーンの組をまたいで 1 回しか比べない。`_concurrent` を呼ぶのは、重なった組に属する行の組だけである
- メモリの注意: レーンの組の一覧は、比べる前に展開して保持しない。レーン数の二乗に比例してメモリが増えるためである（設計書の同じ節の実測）。パスの比較結果は保持せず、その並びの組の結果を当て終えたら破棄する。検査を通して持つのは、レーンごとのまとめ（行の数に比例する）と、触る場所の並びの番号ごとにその並びを持つレーンの一覧（各レーンが持つ並びの数の合計に比例する）である。ある並び x の比較の間だけ、x を持つ最初のレーンより後ろのレーンに現れる並びの番号の一覧（同じリポジトリの並びの数に比例する）を持つ。レーンの組は、触る場所が重なった並びの組についてだけ、並びを持つレーンの一覧から列挙する。返却するエラーは検査終了まで保持し、その件数は衝突する（レーンの組, 触る場所の並びの組）の数に比例する。1 件に並ぶ行の組は作業の組の数に比例するが、パスの一覧は 1 件に 1 回だけ載せる。1 件に載る行の組の数え方と、前後関係がある組を除く規則は、設計書の「並列開発計画（変える箇所）」の節の例による

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_touch_errors` | 設計書の A1・A2・B の例で断らない | 作業から作った行と、同じレーンに `row add` で足した行が混ざると、足した行はレーンの `touches` で比べる | B の触る場所を `src/` にすると、A2 との組で断る |
| `_touch_errors`（比較の回数） | 旧い形の行を 3 件ずつ持つ同じリポジトリの 2 つのレーンで、`_touch_hits` が 1 回だけ呼ばれる。触る場所が同じ作業を 3 件ずつ持つ 2 つのレーンと、別の触る場所の 3 つ目のレーンでは、`_origins` が 3 回、`_touch_hits` が 2 回呼ばれる（1 つ目と 3 つ目、2 つ目と 3 つ目のレーンの組は同じ並びの組なので、1 回の比較の結果を両方に当てる） | 触る場所が重ならなければ、`_concurrent` が 1 回も呼ばれない | — |

## ndf lanes の引数

満たす決定: 決定 4・6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `parser` | `plan/cli.py` | 変更 | 今と同じ | `init` は `plan_file` と `sprint_plan_files`（`nargs="*"`）を受ける。`start` は同じ 2 つ（`plan_file` は `nargs="?"`）と `--resume <計画名>` を受ける。`lane add` は `sprint_plan_file`（`nargs="?"`）と `--replace <レーン>/<行>` を受ける |
| `_cmd_create` | `plan/cli.py` | 変更 | 今と同じ | `--resume` なら `resume_plan`。それ以外は `read_inputs` で読み、`init` なら `create_plan`（既にあれば今どおり断る）、`start` なら `start_from` を呼ぶ |
| `_cmd_lane_add` | `plan/cli.py` | 変更 | 今と同じ | スプリント実行計画のファイルを `read_plan_file` で読み、`add_lane` へ渡す |
| `_replace_ref` | `plan/cli.py` | 新設 | `(value: str) -> tuple[str, str]` | `--replace` の値を（レーン, 行）に分ける。argparse の `type` に使う |

先頭がスプリント実行計画のとき、`_cmd_create`（`init`）と `start_from`（作成するとき）は、`single_plan_doc(head.doc)` で組んだ並列開発計画と `{head.doc["name"]: head.doc}` を `create_plan` に渡す。I34 の (4) は、組む前に、外から受け取ったファイルどうしだけで照らす（`read_inputs` の中）。組んだ並列開発計画は照らさない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_check_start` | `--resume` とファイルを両方渡した・`start` にどちらも無い | 引数の組み合わせの誤り | `_dispatch` が保存先を準備する（旧い形を退避しうる）前の `_check_start` | 呼び出し元へ返す（`PlanInputError`） | 停止の結果 `invalid` | 何も書かない |
| `_check_start` | `--resume` の計画が無い | 保存先が無いか空・その名前の計画のステートマシンが無い | 保存先を変えずに読む `store.open_existing` と、計画のステートマシンの 1 行だけを読む `store.read_machine`（計画の状態は再開するトランザクションで 1 回だけ読む） | 呼び出し元へ返す（`model.Refused`）。保存先を準備しない。求めたリポジトリの識別は `_where` へ渡し、git を打ち直さない | 停止の結果 `refused`。「計画 `<名前>` は無い。作るときはファイルを渡す」 | 何も書かない |
| `_check_start` | `--resume` の再開に保存先の移行が要る | 保存先が旧い形・DB の表が今のバージョンでない | `store.open_existing`（`StoreNotReady`） | 呼び出し元へ返す（`StoreNotReady`）。退避しない | 停止の結果 `precondition`。保存先の用意か移行が要ることと、保存先を用意するコマンドが旧い形を退避することを返す | 何も書かない |
| `_replace_ref` | `/` の無い値 | `--replace lfac` など | argparse の `type` | argparse が使い方の誤りとして止める | 今の使い方の誤りと同じ（`causes.exit_code("invalid")`） | 同上 |
| `_cmd_lane_add` | `--replace` を、`sprint_plan` を持たないレーンの設定で打った | 移す先が作業から作る行でない | `_replace_target` | 呼び出し元へ返す（`model.Refused`） | 停止の結果 `refused` | 同上 |

`parser` を直した後に `ndf check --write-spec` を打ち、引数のスキーマ（`lanes.args.schema.json`）と引数の表（`docs/contracts/commands.md`）を作り直す。どちらも手で直さない。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_replace_ref` | `rules._target` | `lane/rules.py` を読んだ | 使えない。`/` の無い値をレーン全体として受けるので、`--replace` の検査にならない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_cmd_create`（CLI を通す） | `ndf lanes init p1.json s2400.json` と `ndf lanes init s1.json` が計画を作る | `ndf lanes start --resume s1` | 単独のスプリント実行計画に続けてファイルを渡すと `invalid` で止まる |

## 状態の出力

満たす決定: 決定 2・4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_row_item` | `plan/__init__.py` | 変更 | 今と同じ | スプリント実行計画の作業から作った行だけ、行の項目に `work`（作業の名前）を足す。ほかの行にはキーを置かない |
| `_lane_items` | `plan/__init__.py` | 変更 | 今と同じ | スプリント実行計画を指すレーンだけ、レーンの項目に `goal`（目標）を足す。ほかのレーンにはキーを置かない |

`work` と `goal` は、値が無いときに `null` を返さず、キーごと省く。従来形式の計画では、どのレーンと行にも値が無いので、空の欄を毎回返さないためである。読む側は、キーが無い場合を値が無い場合として扱う。

`after` は今どおり保存した行のキーで出す。行の `work` も出るので、同じ作業を指す `after` を、次の `set` に作業の名前で書き直せる。

`ndf lanes` の結果のスキーマ（`lanes.result.schema.json`）は、`items` の要素に載せてよい欄を限っている。そのため、レーンの項目の `goal` を `{"type": "string"}` として足す。`goal` は値が無いときにキーごと省くので、`null` を許さない。行の要素（`rows` の要素）は閉じていない（`{"type": "object"}`）ので、`work` のためにスキーマを変えない。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_row_item`・`_lane_items` | 作業の名前・目標 | `ndf lanes status` の結果 JSON の `items` | 秘密は扱わない |
| `create_plan`・`add_lane`・`start_from`・`resume_plan` | 断った決まりと、その名前・課題・パス | 結果 JSON の `summary`（停止の結果） | ファイルの中身の全文 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `status_of` | `sprint_plan` のレーンで、行に `work`、レーンに `goal` が出る | `input` のレーンには `goal` キーが無く、そのレーンの各行には `work` キーが無い | 作成で `row_added` に `work` を書かないと、`work` が空になって落ちる（受け入れ条件 3） |

## 廃止した語の検査

満たす決定: 決定 1・10、受け入れ条件 1

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_exempt_from` | `checks/words.py` | 新設 | `(glossary: Mapping[str, Any]) -> dict[str, frozenset[str]]` | 廃止した語ごとに、当てない語の集まりを作る。集まりは、その語を含む項目の名前と、その語を廃止した項目の `deprecated_except` の語である |
| `_exempted` | `checks/words.py` | 新設 | `(line: str, start: int, end: int, phrases: Collection[str]) -> bool` | 行の `start`〜`end` の出現が、`phrases` のどれかの出現の中に収まるか |
| `banned_words` | `checks/words.py` | 変更 | 今と同じ | `BannedWords` に `exempt`（`_exempt_from` の値）も入れて返す |
| `_check_source` | `checks/words.py` | 変更 | `(src, found_pattern, words, allowed, exempt: Mapping[str, Collection[str]]) -> list[Finding]` | 例として許した語に加え、`_exempted` に当たる出現も外す |
| `_live` | `glossary_decide.py` | 変更 | 今と同じ | 意味の説明から隠す語に、全項目の `deprecated_except` の語を足す |

- `_exempt_from`
  - 事後条件: 「スプリント実行計画」（項目の名前）と「テスト実行計画」「SQL の実行計画」「クエリの実行計画」（`deprecated_except`）は、廃止した語「実行計画」の当てない語に入る
- `BannedWords` に `exempt: Mapping[str, frozenset[str]]` を足す（既定値は空）

コードの区間（インラインコード）を除く規則は足さない（設計書の「影響と危険」）。`glossary_decide._masked` は今もインラインコードを隠すが、これは意味の説明の検査（`ndf records glossary meanings`）だけのもので、`checks/words.py` は変えない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_exempt_from` | `deprecated_except` が並びでない | 用語集の書き誤り | `_listed` の読み込み | 止める（`TypeError` がそのまま上がる。今の `deprecated` の書き誤りと同じ扱い） | `ndf check` が例外で落ちる | 用語集を直して打ち直す |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_check_source` | 語が `allowed`（`words.examples`）にある | 当てない |
| `_check_source` | 出現が、その語の当てない語（項目の名前か `deprecated_except`）の出現の中にある | 当てない |
| `_check_source` | どちらにも当たらない | 当てる |

- 計算量の注意: 当てない語の出現は、廃止した語が当たった行だけで探す。当たらない行では探さない

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_exempt_from` | `glossary_decide._live`（今の語を隠す） | `glossary_decide.py` を読んだ | 使えない。`checks` から `domains` を読むと依存の向きが逆になる。考え方（今の語の中の出現を数えない）だけを倣う |
| `_exempted` | `glossary_decide._masked` | 同上 | 使えない。`_masked` はインラインコードも隠すので、コードの区間を除かない設計に合わない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `check`（`words`） | 「スプリント実行計画を書く」「テスト実行計画を見直す」「SQL の実行計画を読む」は当たらない | `words.examples` に書いたファイルの「`実行計画`」は当たらない | 「実行計画を書く」は当たる。`words.examples` に書いていないファイルの「`実行計画`」は当たる |
| `deprecated_in_meanings` | 意味の説明の「テスト実行計画」は当たらない | — | 意味の説明の「実行計画」は当たる |

`check`（`words`）のテストは `tests/checks/test_words.py`、`deprecated_in_meanings` のテストは `tests/domains/records/test_glossary.py` に置く（今の置き場）。

## 手順書

満たす決定: 決定 1・2・3・6・10

手順書は関数を持たない。ファイルごとに直す中身を次に示す。名前の置き換えだけのファイルは、下の「名前だけを直すファイル」の節にある。

| ファイル | 直す中身 |
| --- | --- |
| `plugins/ndf/skills/issue-plan-strategy/references/sprint-plan.md`（新設。`execution-plan.md` を消して置き換える） | スプリント実行計画の書き方（例・欄の表・置き場 `.ndf/parallel/<計画名>/`）。作業を別のレーンに分ける既定と、同時に流せない組だけを `after` で順序づける手順（作業ごとにリポジトリを決める・組を 1 つずつ扱い依存をたどり直す・待たされる作業が少ない向き）。始め方（単独で `ndf lanes start`・並列開発計画から指す・作業 1 つなら `ndf progress new`。課題 1 件を複数の Pull Request に分けるときも `ndf progress new`）。閉じるときの投稿（JSON の全文と `ndf lanes status` の出力。見直しの理由は事象に残すだけで載せない。#4865）。「Markdown の表から移す」（設計書の「Markdown の表から移す手順」） |
| `plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md` | 題と本文の名前。`sprint_plan` のレーンの書き方と例。`after` に作業の名前で書く規則。I37 と `lane add --replace` の手順と、I13 で断られたときの書き方の表 |
| `plugins/ndf/skills/issue-plan-strategy/SKILL.md` | 「実行計画」「並列の計画」の節の名前と、書く時機・始め方を新しい形にする。参照先を `sprint-plan.md` にする |
| `plugins/ndf/skills/implementation-plan/SKILL.md` | 「欄の行が渡る先」のレビューの単位の行（渡る先は、スプリントの中の実装計画の単位。参照先を `sprint-plan.md` に）と、「設計書を省いたとき」の省いた文書の名前 |
| `plugins/ndf/skills/requirements-design/references/document-roles.md` | 文書の役割の表の 2 つの計画の名前と形（JSON） |
| `plugins/ndf/skills/development-workflow/references/parallel.md`・`relay.md` | オーガナイザーの始め方（2 つのファイルを渡す・単独のスプリント実行計画もオーガナイザーとして始める・`--resume`）と、引き継ぎ文書の「控えた作業」 |
| そのほかの `development-workflow`・`backlog-refinement`・`out-of-scope`・`progress-tracking`・`pr`・`release`・`worktree` の手順書（設計書の「設計の結果」の表） | 名前の置き換えと、参照先を `sprint-plan.md` にする |

## 名前だけを直すファイル

満たす決定: 決定 1・10、受け入れ条件 1

振る舞いを変えない。直す箇所は、設計書の「構成要素」の「名前だけを直すファイル」の表のとおりである。`plugins/ndf/docs/contracts/env.md`・`ndf-settings.md` は、契約を直した後に `ndf check --write-spec` で作り直す。確定仕様（`docs/specifications/`）と用語集の文書（`docs/glossary/*.md`・`docs/glossary.md`）、`README.md`・`docs/ndf-parallel-model.md` は、設計書の「設計の結果」の表のファイルで名前を置き換える。10 系の時代の確定仕様は、各ファイルで最初に出る箇所を「スプリント実行計画（当時は Markdown の表）」と書く（決定 10）。用語集の Markdown は `ndf records glossary render` で `glossary.json` から作り直す。

### 単体テストの観点

テストにしない（AGENTS.md の、文言を照合するテストを書かない決まり）。名前が揃ったことは、完了判定で設計書の「名前の確かめ方」の 2 つのコマンドで確かめる。
