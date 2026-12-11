# #5037 の詳細設計: 未公開環境の中で閉じる操作を C1〜C4 の承認の対象から外す

設計書 [issue-5037-design.md](./issue-5037-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書です。この詳細設計では、新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるため、設計書とは別のファイルにしています。

この文書の語は次の意味です。

| 語 | 意味 |
| --- | --- |
| C1〜C4 | 共通原則の「必ず人の承認が要る操作」のうち、秘密・認可・利用者のデータ・戻せない操作の 4 項目 |
| 未公開環境 | 一般公開していなくて検証データだけを持ち、`.ndf/environments.json` に定めた環境 |
| 定義 | 未公開環境の定義（`.ndf/environments.json`） |
| 開発の起点・起点 | ブランチ戦略のベースブランチ（設定が無ければリモートの既定ブランチ） |
| MVV | Mission・Vision・Value で書いた判断基準。プロジェクトの MVV は `.ndf/mvv.md`。「ベースの MVV」はベースブランチにある MVV、「承認済みの MVV」は利用者が承認した MVV |
| MVV 判定 | 承認ゲートを省けるかの AI の判定 |
| 判定役・相手役・修正担当 | 判定役は MVV 判定の AI（cross-review では、重い指摘が実際に起きるかを確かめる AI）。相手役は cross-review（複数の AI で行うコードレビュー）で PR を読んで指摘する AI。修正担当はその指摘を直すか見送る AI。cross-refactoring は複数の AI で行うリファクタリング |
| `boundary`・`follow` | MVV 判定の回答の欄。`boundary` は変更が当たるレッドライン（承認を省かない操作）の番号と中身で、空でなければ承認ゲートを省かない。`follow` は判定の値の 1 つで「MVV に従う」 |
| 当たらない判定 | C1〜C4 の当たる範囲の外だと AI が決めること。結果の欄は `exempted` |
| 省く・省かない | 承認ゲート（人の承認）を MVV 判定で省くかどうか |

読み手は、実装する人とコードレビューの担当です。必要な構成要素のセクションだけを読めるように、地図の後に構成要素ごとのセクションを置きます。決定の番号は設計書の「決定の記録」、条件の番号は要求仕様書（[issue-5037-requirements.md](./issue-5037-requirements.md)）の受け入れ条件、I の番号は設計書の「不変条件」を指します。

## 地図

### パッケージ・モジュール構成と依存の向き

触るファイルだけを載せます。`*` は新設です。

```text
plugins/ndf/
├── contracts/
│   ├── causes/definition_unapproved.json *
│   ├── data/ndf-common-principles.md
│   ├── data/review-criteria.json
│   ├── domains/entrypoints.json
│   ├── domains/ndf-files.json
│   ├── hooks/guards.json
│   ├── limits/hook.git-rev-parse.json
│   └── schemas/
│       ├── ndf-settings/environments.schema.json *
│       ├── mvv-verdict.schema.json
│       ├── internal/mvv-validation.schema.json
│       ├── result.schema.json
│       └── io/records.result.schema.json
└── src/ndf/
    ├── core/production_merge.py
    ├── core/release_config.py
    ├── core/merge_approval.py
    ├── core/release_approval.py
    ├── ci_cli.py
    ├── adapters/git.py
    ├── core/route/__init__.py
    ├── core/converge/participants.py
    ├── domains/hooks/strict.py
    ├── progress/model.py
    ├── progress/store.py
    ├── progress/approval_decide.py
    ├── progress/gate/{checks,asking,answering,targets}.py
    └── domains/
        ├── records/{environments_decide *,environments *,cli,mvv_material_decide,mvv_gate,mvv_decide}.py
        ├── release/{cli,trail}.py
        ├── crossreview/{criteria_decide,reviewing,seats,fixer,verify,journal,report_decide,drive}.py
        └── crossrefactor/{prompt_decide,drive}.py
```

依存の向き: `core` は標準ライブラリと `adapters` だけに依り、`progress` は `core` に依り、`domains` は `progress` と `core` に依ります。逆向きの import は足しません。このため、MVV 判定と cross-review が共有する「当たらない判定の突き合わせ」は `progress/gate/checks.py` に置きます。`domains` の MVV 判定と cross-review の両方がそこを呼びます。当たる範囲と定義の文を組む関数は `domains/records/environments_decide.py` に置きます。`progress` からは呼びません。`core/production_merge.py` は hook がシステムの python3 で読むため、これまでどおり標準ライブラリと `ndf.identity` だけに依ります。

### ファイルごとの役割

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `contracts/data/ndf-common-principles.md` | 変更 | C1〜C4 の当たる範囲の SSOT | — | — | — |
| `contracts/schemas/ndf-settings/environments.schema.json` | 新設 | 未公開環境の定義の形 | — | — | — |
| `contracts/domains/ndf-files.json` | 変更 | 定義のファイルの保存先の行 | — | — | — |
| `contracts/domains/entrypoints.json` | 変更 | 参照コマンドのエントリポイントの行 | — | — | — |
| `contracts/schemas/io/records.result.schema.json` | 変更 | 参照コマンドの `outputs.environments` の形 | — | — | — |
| `contracts/schemas/mvv-verdict.schema.json` | 変更 | 判定役の回答に `exempted` を必須で足す | — | — | — |
| `contracts/schemas/internal/mvv-validation.schema.json` | 変更 | 判定の記録の行に `exempted` を足す | — | — | — |
| `contracts/schemas/result.schema.json` | 変更 | 停止の種類 `definition_unapproved` と cross-review の `outputs.exempted` | — | — | — |
| `contracts/causes/definition_unapproved.json` | 新設 | 停止の種類の表の行 | — | — | — |
| `contracts/data/review-criteria.json` | 変更 | 相手役と修正担当に `exempted` を書かせる文 | — | — | — |
| `src/ndf/domains/records/environments_decide.py` | 新設 | 定義の状態と有効な環境を決め、当たる範囲と定義の文を組む | `contracts`・`progress.model` | モジュール | `definition_of`・`problems_of`・`active_names`・`scope_section`・`block`（新設） |
| `src/ndf/domains/records/environments.py` | 新設 | 開発の起点を決め、起点のブランチから定義を読む | `adapters.git`・`core.production_merge`・`environments_decide` | モジュール | `current`・`check_file`（新設） |
| `src/ndf/domains/records/cli.py` | 変更 | `ndf records environments current / check` | `environments` | モジュール | `_environments_current`・`_environments_check`（新設） |
| `src/ndf/domains/records/mvv_material_decide.py` | 変更 | 判定役の指示と材料に当たる範囲を足す | — | モジュール | `SYSTEM`・`prompt`（変更） |
| `src/ndf/domains/records/mvv_gate.py` | 変更 | 定義を読んで材料と検査に渡し、定義を変えるマージの PR では承認ゲートを省かない | `environments`・`core.release_config`・`progress.gate.checks` | モジュール | `_judge_pull`・`_judge_inputs`・`_bound`・`_target`（変更） |
| `src/ndf/domains/records/mvv_decide.py` | 変更 | 記録の行へ `exempted` をコピーする | — | モジュール | `VERDICT_DETAILS`（変更） |
| `src/ndf/progress/gate/checks.py` | 変更 | 当たらない判定の突き合わせと、定義を変えるマージの検査 | `progress.model` | モジュール | `unmatched_exemptions`・`check_exempted`・`definition_refusal`（新設）、`MvvFacts`・`well_formed`・`may_skip`・`note`（変更） |
| `src/ndf/progress/model.py` | 変更 | 当たらない判定の自由記述を伏せる | — | モジュール | `EXEMPT_ITEM`・`exempted_stored_view`（新設）、`mvv_stored_view`（変更） |
| `src/ndf/progress/store.py` | 変更 | cross-review の出力の当たらない判定も伏せる | `progress.model` | モジュール | `_withheld`（変更） |
| `src/ndf/progress/gate/asking.py` | 変更 | 承認資料に定義の行と当たらない判定を載せ、提示に「定義が変わる」を固定する | `progress.model` | `Target`・モジュール | `Target`・`material`・`_verdict_lines`・`_presented_target_moved`（変更）、`DEFINITION_LINE`（新設） |
| `src/ndf/progress/gate/targets.py` | 変更 | 承認ゲートの対象の値として「定義が変わる」を読み取る | `core.release_config` | `TargetReader` | `read`（変更） |
| `src/ndf/progress/gate/answering.py` | 変更 | 回答の突き合わせと証跡に「定義が変わる」を足す | `core.merge_approval` | モジュール | `_check_presented`・`_trail_by`・`_post_trail`・`_note_posting`（変更） |
| `src/ndf/progress/approval_decide.py` | 変更 | 取り消しの対象を定義の承認へ広げる | `core.merge_approval` | モジュール | `_answer_target_of`（変更） |
| `src/ndf/adapters/git.py` | 変更 | 既定ブランチの名前をリモートへ問い合わせる | — | `Git` | `remote_default_branch_live`（新設） |
| `src/ndf/core/route/__init__.py` | 変更 | 差し込みの既定の値に含まれる `{{名前}}` を置き換える | — | モジュール | `resolve`（変更） |
| `src/ndf/core/converge/participants.py` | 変更 | 担当の回答の object を、値の形を変えずに取り出す | — | モジュール | `object_of`（新設） |
| `skills/development-workflow/references/approval-request.md` | 変更 | supervisor が組む承認資料の当たらない判定の載せ方 | — | — | — |
| `src/ndf/core/production_merge.py` | 変更 | 起点と本番ブランチの名前と「PR が変えるか」の純粋な判定 | `ndf.identity` | モジュール | `ENVIRONMENTS_FILE`・`start_of`・`production_of`・`pr_touches`（新設） |
| `src/ndf/domains/hooks/strict.py` | 変更 | 手元に定義があるリポジトリの直接の `gh pr merge` を止める | `core.production_merge`・`tables` | モジュール | `_has_definition`（新設）、`_judge`（変更） |
| `contracts/hooks/guards.json`・`contracts/limits/hook.git-rev-parse.json` | 変更 | guard の説明と、読む上限の行 | — | — | — |
| `src/ndf/core/release_config.py` | 変更 | 設定の照会に定義の読み取りを載せ、定義を変えるマージかを決める | `adapters.github`・`production_merge` | モジュール | `DefinitionFacts`・`DefinitionMerge`・`definition_selections`・`definition_facts_of`・`definition_merge`・`read_definition_merge`（新設）、`ConfigPair`・`_selections`・`read_pair`（変更） |
| `src/ndf/core/merge_approval.py` | 変更 | 証跡の行に「定義が変わる」を持たせ、数える条件を分ける | — | モジュール | `Need`・`DEFINITION_LINE`（新設）、`MergeRow`・`render_merge_row`・`_parse_merge_row`・`_live_approvals`・`merge_judgment`・`write_answer_row`・`_not_voided`・`_queued_on_another`（変更） |
| `src/ndf/core/release_approval.py` | 変更 | 提示に固定する値に「定義が変わる」を足す | — | モジュール | `Fixed`・`render_request`・`_fixed_of`・`fixed_mismatch`（変更） |
| `src/ndf/ci_cli.py` | 変更 | 定義を変えるマージは利用者の承認の証跡が無ければマージしない | `core.release_config`・`core.merge_approval` | `_Rejudge`・モジュール | `_merge`・`_approval_of`・`_approved_by`・`_approval`・`_unapproved`・`_asking`・`_presented`・`_approval_material`・`_unchanged_target`・`_answer`・`_ask_approval`・`_Rejudge`（変更） |
| `src/ndf/domains/release/trail.py` | 変更 | リリースの提示とコピーに「定義が変わる」を通す | `core.release_config` | モジュール | `now_of`・`_copy_missing`・`_write_copy`・`_Copying`（変更） |
| `src/ndf/domains/release/cli.py` | 変更 | `release-steps answer` の提示の値に「定義が変わる」を足す | `trail` | モジュール | 判定の時点の `Fixed` を組む箇所（変更） |
| `src/ndf/domains/crossreview/*.py` | 変更 | 指示にブロックを足し、`exempted` を受けて突き合わせ、要約に載せる | `environments`・`progress.gate.checks` | `FindingJournal`・モジュール | 下の「cross-review」のセクション |
| `src/ndf/domains/crossrefactor/{prompt_decide,drive}.py` | 変更 | 提案と計画の指示にブロックを足す | `environments` | モジュール | `propose`・`plan`（変更） |
| 手順書・エージェント定義・用語集（`skills/`・`agents/`・`docs/`） | 変更 | 当たる範囲を共通原則へ指し、語を足す | — | — | — |
| テスト（`tests/` の 11 ファイル。2 つは新設） | 新設 / 変更 | 各セクションの「単体テストの観点」を確かめる | — | — | — |

## 共通原則・スキーマ・保存先の表

満たす決定: 決定 1・2・3・10・11、受け入れ条件 1・2・3・11

関数を持たない構成要素です。ファイルごとの変える内容を次の表に置きます。

| ファイル | 変える内容 |
| --- | --- |
| `ndf-common-principles.md` | 設計書の「共通原則に足す文」をそのまま入れる。見出しは `### C1〜C4 の当たる範囲` で、`scope_section` はこの見出しの文字で探す |
| `environments.schema.json` | 設計書の「データ構造」の表のとおり。`additionalProperties: false`、`unreleased` は `minItems: 0`、`targets` は `minItems: 1`。`targets` の `description` に「秘密の値は書かない」を入れる |
| `ndf-files.json` | `{"id": "environments", "location": "ndf", "path": "environments.json", "kind": "ndf_settings", "tracked": true, "writer": "人", "ends": "kept", "keys": ["version", "unreleased"]}` を足す。解析（リポジトリを調べて `.ndf/` の設定の値を書く機能）は書かない。あわせて、`definition_unapproved` の `next` が書くプランの行 `{"id": "definition-merge", "location": "ndf-tmp", "path": "definition-merge-<pr>/", "kind": "record", "tracked": false, "writer": "ndf route run", "ends": "cleanup"}` を足す |
| `entrypoints.json` | `records environments current` と `records environments check` の行を足す |
| `records.result.schema.json` | `outputs.environments`（`state`・`base`・`commit`・`names`・`block`）を足す |
| `mvv-verdict.schema.json` | `exempted` を `required` に足す。要素は `item`・`environment`・`reason` の空でない文字列 |
| `mvv-validation.schema.json` | 行に任意の `exempted`（同じ形の配列）を足す |
| `result.schema.json` | cross-review の `outputs.exempted`（要素は同じ形。`matched` の真偽を足す）を足す |
| `causes/definition_unapproved.json` | 停止の種類の表の行。打ち直しでは直らず、承認が要ると書く |
| `hooks/guards.json` | `merge-production` の `summary` に定義があるときの拒否を足し、`limits` に `hook.git-rev-parse` を足す |
| `limits/hook.git-rev-parse.json` | `read_by` に `ndf.domains.hooks.strict` を足し、`summary` を参照と tree の読み取りに合わせる |
| `review-criteria.json` | 相手役と修正担当の結果の JSON の形の説明に `exempted` を足す（置く場所は設計書の「`exempted` の場所」の表） |

## 定義の読み取りの判断（`environments_decide.py`）

満たす決定: 決定 3・4・5・9、受け入れ条件 3・4・5・6・9・10、I1・I2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `problems_of` | `environments_decide.py` | 新設 | `(raw: bytes) -> list[str]` | バイト列が定義の形に合わない理由（JSON として読めない・スキーマに合わない・名前が重なる）を並べる |
| `definition_of` | `environments_decide.py` | 新設 | `(raw: Optional[bytes], *, base: str = "", commit: str = "") -> Definition` | 読んだバイト列から状態と環境の一覧を決める |
| `active_names` | `environments_decide.py` | 新設 | `(d: Definition) -> frozenset[str]` | 有効な環境の名前（状態が `defined` で `ended` を持たないもの） |
| `scope_section` | `environments_decide.py` | 新設 | `(principles: str) -> str` | 共通原則の本文から `### C1〜C4 の当たる範囲` のセクションを切り出す |
| `block` | `environments_decide.py` | 新設 | `(principles: str, d: Definition) -> str` | 当たる範囲と定義の状態を 1 つの Markdown の文に組む |

- `definition_of`
  - 事前条件: `raw` が None なのは、起点のブランチにファイルが無いと確かめたときだけ。読めなかったときは呼び出し元が `unreadable` の `Definition` を作る
  - 事後条件: 既定の中身を作らない（I1）。状態は次のとおり
    - `raw` が None なら、`state` が `absent` で環境は空
    - `problems_of` が 1 件以上なら、`state` が `unreadable` で環境は空、`problems` に理由
    - どちらでもなければ `defined` で、`environments` はファイルの並びのまま
- `block`
  - 事後条件: 文は次の順に並ぶ。`absent` と `unreadable` では 3 を置かず、「C1〜C4 はすべて当たる」の 1 行を置く
    1. `scope_section` の本文
    2. 定義の状態の行（「定義: 開発の起点 `<base>` の `.ndf/environments.json`」か「定義が無い」「定義を読めない」）
    3. 有効な環境ごとに名前・`stage`・`targets` の箇条
    4. `ended` を持つ環境は「未公開環境でなくなった（日付・理由）」の箇条
  - 事後条件: 読んだコミット（`Definition.commit`）と読めない理由（`problems`）は文に載せない。ブロックは MVV 判定の材料に載り、判定の再利用のキーは入力の全体の sha256 である。コミットを載せると、定義に関係の無いマージが起点に 1 件入るだけでキーが変わり、LLM を呼び直す。同じ定義からは、起点のコミットが違っても同じ文になる。読んだコミットは、参照コマンドと MVV 判定の出力、判定のコメントと記録にだけ置く

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `scope_section` | 見出しが無い | 共通原則の改訂で見出しを変えた | 本文の走査 | `ValueError` を呼び出し元へ返す | 呼び出し元の工程が `stopped`。テストが先に落ちる | 共通原則か見出しの文字を直して打ち直す |
| `problems_of` | 読めない・形に合わない | 人の書き誤り | `json.loads`・`contracts.schema_errors`・名前の数え上げ | 理由の一覧を返す（例外にしない） | — | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Definition` | 型（`NamedTuple`: `state`・`environments`・`base`・`commit`・`problems`） | `environments_decide.py` | — |
| `Environment` | 型（`name`・`stage`・`targets`・`ended`） | `environments_decide.py` | — |
| `DEFINED`・`ABSENT`・`UNREADABLE` | 定数 | `environments_decide.py` | `"defined"`・`"absent"`・`"unreadable"` |
| `SCHEMA` | 定数 | `environments_decide.py` | `"ndf-settings/environments.schema.json"` |
| `SCOPE_HEADING` | 定数 | `environments_decide.py` | `"C1〜C4 の当たる範囲"` |
| 定義のファイルのパス | 定数 | `core/production_merge.py` の `ENVIRONMENTS_FILE` | `.ndf/environments.json`（`ndf_settings_dir` から組む） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `problems_of` | `contracts.schema_errors` | `grep -rn "def schema_errors" src/ndf` | 使う（スキーマの検証） |
| `definition_of` | `domains/records/glossary.py` の `_read_json` | 読んだ | 使えない（作業場所のファイルを読む。ここは起点のブランチのバイト列を受ける） |
| `scope_section` | `progress/gate/checks.py` の `sections` | 読んだ | 使えない（`##`〜`######` を同じ階層として切るため、`###` の下の `####` で切れる）。見出しの階層を見て切る小さな走査を書く |
| `block` | `crossrefactor/prompt_decide.mvv_text` | 読んだ | 使えない（MVV のパスを渡す文で、定義の中身を持たない） |
| `active_names` | — | `grep -rn "ended" src/ndf` | 該当なし |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `definition_of` | 開発環境と公開前の本番の 2 件で `defined` | `unreleased` が空の配列で `defined`・有効 0 件 | None で `absent`、壊れた JSON・欄の欠け・知らない欄・名前の重なりで `unreadable` |
| `active_names` | `ended` の無い名前だけ | すべて `ended` で空 | `absent`・`unreadable` で空 |
| `block` | 有効な環境の `targets` が載り、`ended` の環境は外れた記録として載る | 有効 0 件。定義が同じでコミットだけが違えば同じ文 | `absent`・`unreadable` で「すべて当たる」の行が載り、環境の箇条が無い |
| `scope_section` | 実物の共通原則から次の `###` の前まで切れる | 下に `####` があっても切れない | 見出しが無ければ `ValueError` |

## 定義の取得（`environments.py`）と参照コマンド（`records/cli.py`）

満たす決定: 決定 6、受け入れ条件 4・6・7、I3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `current` | `environments.py` | 新設 | `(root: Path, remote: str) -> Definition` | リモートの既定ブランチの設定から開発の起点を決め、起点のブランチを取得してその定義を読む |
| `Git.remote_default_branch_live` | `adapters/git.py` | 新設 | `(self, remote: str) -> Optional[str]` | `git ls-remote --symref <remote> HEAD` の `ref: refs/heads/<名前>` の行から既定ブランチの名前を返す。行が無ければ None、照会できなければ `GitError` |
| `check_file` | `environments.py` | 新設 | `(path: Path) -> Optional[list[str]]` | 手元のファイルの形を確かめる。無ければ None |
| `_environments_current` | `records/cli.py` | 新設 | `(args: argparse.Namespace, root: Path) -> dict[str, Any]` | `current` を打ち、結果 JSON を組む |
| `_environments_check` | `records/cli.py` | 新設 | `(args: argparse.Namespace, root: Path) -> dict[str, Any]` | `check_file` を打ち、結果 JSON を組む |

- `current`
  - 事前条件: `remote` は判定するリポジトリのリモート名（呼び出し元が解いたもの）。作業場所の設定は渡さない
  - 事後条件: 例外を投げない。手順は次のとおり
    1. `Git.remote_default_branch_live(remote)` で既定ブランチの名前をリモートへ問い合わせる。手元の `refs/remotes/<remote>/HEAD` は読まない。この参照はブランチの取得では更新されず、`git remote set-head` で任意のブランチへ向けられるためである。マージの確かめが読む GitHub の `defaultBranchRef` と同じ、リモートの今の既定ブランチになる
    2. 既定ブランチを取得し、`<remote>/<既定>` の `.ndf/project.json` を `Git.blobs` で読む
    3. `production_merge.start_of` で起点の名前を決める
    4. 起点が既定と違えば起点を取得する
    5. `<remote>/<起点>` の `.ndf/environments.json` を読み、`rev_parse` でコミットを得て `definition_of` に渡す
  - 副作用: `git ls-remote` 1 回と `git fetch`（既定ブランチと起点の 2 回まで）
- `_environments_current`
  - 事後条件: いつも `ok`。`outputs.environments` に `state`・`base`・`commit`・`names`（`active_names` を並べたもの）・`block` を置く。`unreadable` なら `warnings` に理由を置く

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `current` | 既定ブランチが分からない | 照会できない、またはリモートが HEAD のブランチを返さない | `remote_default_branch_live` が `GitError` か None | 定義を読めなかったものとして続ける（`unreadable` を返し、有効な環境は 0 件）。手元の `refs/remotes/<remote>/HEAD` で代えない | `ok`・`state: unreadable`・警告。終了コード 0 | 取得し直して打ち直せる |
| `current` | 取得・読み取りの失敗 | ネットワーク・認証・ブランチが無い | `GitError`・`OSError` | 定義を読めなかったものとして続ける（`unreadable`、有効な環境は 0 件。理由は `problems`） | 同上 | 打ち直せる |
| `current` | 設定が壊れている | 既定ブランチの `project.json` が JSON でない | `start_of` が None | 定義を読めなかったものとして続ける（`unreadable`、有効な環境は 0 件） | 同上 | 設定を直す PR の後に打ち直す |
| `check_file` | 形に合わない | 書き誤り | `problems_of` | 呼び出し元へ返す | `stopped`（種類 `invalid`）、欄と理由。終了コード 1 | ファイルを直して打ち直す |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `production_merge.start_of`（`current` が使う） | 設定のファイルが無い | 既定ブランチの名前 |
| 同上 | 設定があり `branch_strategy.branches.base` が空でない文字列 | その名前 |
| 同上 | 設定があり欄が無い | 既定ブランチの名前 |
| 同上 | 設定が JSON でない・`branch_strategy` か `branches` が object でない | None（読めない） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `current` | `Git.fetch_branch_or_raise`・`Git.blobs`・`Git.rev_parse` | `grep -n "    def " src/ndf/adapters/git.py` | 使う |
| `remote_default_branch_live` | `Git.remote_default_branch`・`Git.remote_head` | 読んだ | 使えない（前者は取得済みの手元の参照を読み、後者はブランチの名前を渡して SHA を返す）。`remote_head` と同じ打ち方で並べる |
| `current` | `mvv.current`（ベースの MVV の読み取り） | 読んだ | 使えない（MVV の承認の記録を突き合わせる読み取り）。同じ取得の仕方に合わせる |
| `check_file` | `environments_decide.problems_of` | 同じ設計 | 使う |
| `_environments_current`・`_environments_check` | `records/cli.py` の `_glossary_render` などの登録の形 | 読んだ | 同じ形で登録する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `current` | 既定ブランチの `branches.base` が指すブランチの定義が効く | 起点が既定と同じ。起点にファイルが無く `absent` | 作業場所の定義と `branches.base` を書き換えても結果が変わらない（条件 7）。手元の `refs/remotes/<remote>/HEAD` を別のブランチへ向けても、消しても、結果が変わらない。リモートの既定ブランチを変えて古いブランチを残すと、新しい既定ブランチの設定が効く。既定ブランチが分からない・取得できないと `unreadable` |
| `current` | 定義を消したコミットを読むと有効 0 件で、`block` の文が変わる（条件 6） | 定義に触れないコミットが起点に増えると、`commit` は変わり `block` は変わらない | — |
| `_environments_check` | 形に合えば `ok` | ファイルが無ければ `ok` | 欄の欠け・知らない欄・名前の重なりで `stopped` |

## MVV 判定（`mvv_material_decide.py`・`mvv_gate.py`・`mvv_decide.py`）

満たす決定: 決定 6・7・8・9、受け入れ条件 8・9・13・14、I4・I5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `SYSTEM` | `mvv_material_decide.py` | 変更 | 定数 | 判定役の指示に「C1〜C4 は当たる範囲を当ててから `boundary` へ書く」「当たらないと決めたものは `exempted` へ書く」を足し、出力の JSON の形に `exempted` を足す |
| `prompt` | `mvv_material_decide.py` | 変更 | `(redlines: Mapping[str, str], scope: str, materials: Mapping[str, str]) -> str` | レッドラインの一覧の直後に当たる範囲と定義のブロック `scope` を置く |
| `_judge_inputs` | `mvv_gate.py` | 変更 | `(gate_name: str, number: int, project: str, body: Optional[str], rows: list[dict[str, Any]], scope: str) -> dict[str, str]` | 材料に `scope` を渡す |
| `_judge_pull` | `mvv_gate.py` | 変更 | 変えない | ベースの MVV を読んだ後に `environments.current(root, remote)` を打ち、ブロックを材料へ、有効な名前を `MvvFacts.exempt_names` へ、定義を読んだコミットを出力へ渡す |
| `_target` | `mvv_gate.py` | 変更 | `(hub: GitHub, pull: Pull, paths: Sequence[str]) -> tuple[dict[str, Any], dict[str, Optional[tuple[str, ...]]], list[Unread], DefinitionMerge]` | 今の照会に `release_config.definition_selections` を載せ、`definition_merge` の値を返す |
| `_bound` | `mvv_gate.py` | 変更 | 変えない | `_target` の 4 つ目の戻り値の `touches` が真なら `checks.definition_refusal` の理由で省かない |
| `VERDICT_DETAILS` | `mvv_decide.py` | 変更 | 定数 | `exempted` を足し、記録の行と再利用の行へコピーする |

- `_judge_pull`
  - 事後条件: 出力（文脈のキー `mvv_gate`）に `environments: {"state": ..., "commit": ...}` を置く。名前・`targets`・理由は置かない
  - 副作用: `environments.current` の `git fetch`。ベースの MVV の取得と同じリモートを使う
- `_target`
  - 副作用: これまでの 1 回の照会に定義の読み取りの選択を載せる。マージ先と head の定義の値が違うときだけ分岐点の読み取り 2 回、起点の名前を変える PR ではさらに 1 回（設計書の「非機能の実現方式」の費用の行）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_judge_pull` | 定義を読めない | `environments.current` が `unreadable` | 返り値の `state` | 定義を読めなかったものとして続ける。ブロックは「読めない」を書き、`exempt_names` は空集合にする | 判定は打つ。当たらない判定はどれも定義に合わず、承認ゲートを省かない | 次の判定で読み直す |
| `_target` | PR が定義を変えるかを決める値を読めない | 分岐点・起点のブランチを読めない | `definition_merge` | `changes` と `touches` を真として扱う | 省かない理由に「定義を変えるかを確かめられない」 | 打ち直せる |
| `_target` | 照会の失敗 | GitHub | `GitHubError` | これまでどおり省かない | これまでどおり | これまでどおり |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `prompt` | 一覧の後ろにブロックが載る（条件 9） | 定義が無いとき「定義が無い」が載る | 読めないとき「定義を読めない」が載る |
| `_bound` | 定義を変えない PR は今までどおり省ける | head が古いだけの PR と、起点で承認済みの定義を本番へ運ぶ PR は省ける | 定義のファイルを足す・変える・消す・名前を変える PR と、定義の内容が変わる起点の指定の変更は、判定が follow でも承認ゲートを省かない（条件 8） |
| `VERDICT_DETAILS` | `exempted` が記録の行と再利用の行にコピーされる（条件 14） | 空の配列もコピーされる | — |

## 承認ゲートの機械の検査と表示（`checks.py`・`model.py`・`asking.py`）

満たす決定: 決定 7・8、受け入れ条件 8・13・14・15、I4・I5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `unmatched_exemptions` | `checks.py` | 新設 | `(exempted: object, names: frozenset[str]) -> list[dict[str, str]]` | 当たらない判定のうち、番号が C1〜C4 でないか名前が `names` に無いもの（形の違う要素を含む）を並べる。MVV 判定と cross-review が使う唯一の突き合わせ |
| `check_exempted` | `checks.py` | 新設 | `(f: MvvFacts, verdict: Any) -> Optional[str]` | 突き合わせに外れた件があれば省かない理由を返す。理由には件数と、形に合う番号だけを書く |
| `definition_refusal` | `checks.py` | 新設 | `(merge: DefinitionMerge) -> Optional[str]` | `touches` が真なら省かない理由を返す |
| `MvvFacts` | `checks.py` | 変更 | 欄 `exempt_names: frozenset[str] = frozenset()` を足す | 有効な環境の名前を検査へ渡す |
| `well_formed` | `checks.py` | 変更 | 変えない | `exempted` が配列で、要素が 3 つの空でない文字列の object であることも求める |
| `may_skip` | `checks.py` | 変更 | 変えない | `boundary` の検査の後に `check_exempted` を通す |
| `note` | `checks.py` | 変更 | `(gate: str, verdict: Any, why: Sequence[str], holds: Optional[Sequence[str]] = None, head: Optional[str] = None, environments: Optional[Mapping[str, Any]] = None) -> str` | 「当たらない判定」の見出しで番号・環境の名前・理由を全文で載せ、定義を読んだコミットを載せる |
| `EXEMPT_ITEM` | `model.py` | 新設 | 定数（`re.compile(r"C[1-4]")`） | 当たらない判定の番号の形。伏せるとき残す番号と、突き合わせの番号の唯一の定義 |
| `exempted_stored_view` | `model.py` | 新設 | `(raw: Any) -> Any` | 配列の各要素の `environment` と `reason` を `MVV_WITHHELD` に置き換え、`item` は `EXEMPT_ITEM` に合うときだけ残す。配列でない値と object でない要素は、丸ごと `MVV_WITHHELD` にする |
| `mvv_stored_view` | `model.py` | 変更 | 変えない | `verdict.exempted` を `exempted_stored_view` に通す |
| `_verdict_lines` | `asking.py` | 変更 | 変えない | 進捗の保存先を、その保存先を開いた OS の利用者だけが読めるように限れるときは、当たらない判定を全文で載せる。限れないときは件数と、`C1`〜`C4` の形に合う番号だけを載せる |

閲覧範囲を限れるかの条件は、設計書の「当たらない判定の開示」にあります。

- `unmatched_exemptions`
  - 事前条件: `names` は開発の起点の定義から読んだ有効な名前。定義が無い・読めないなら空集合
  - 事後条件: 返す要素は必ず `item`・`environment`・`reason` を持つ object で、元を書き換えない。object の要素はそのコピーで、欠けた欄と文字列でない欄は空の文字列にする。object でない要素と、配列でない `exempted` は、1 件につき `{"item": "", "environment": "", "reason": <元の値の JSON の文字列>}` の外れとして返す。空の配列だけが 0 件になる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `well_formed` | `exempted` が無い・形が違う | 判定役の回答の誤り・古い記録の再利用 | 形の確かめ | 承認ゲートを省かない | 省かない理由「MVV 判定の応答がコントラクトの形でない」 | 次の判定で打ち直す |
| `check_exempted` | 定義に合わない | 判定役の思い込み・定義が無い | `unmatched_exemptions` | 承認ゲートを省かない（I5） | 省かない理由に件数と番号 | 定義を直すか、人が承認する |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `unmatched_exemptions`・`check_exempted` | `checks.check_boundary`・`checks.well_formed` | 読んだ | 使えない（パスと配列の形だけを見る）。同じモジュールに並べる |
| `definition_refusal` | `checks.check_mvv_decl` | 読んだ | 使えない（変えたファイルのパスで決める。I4 はマージの確かめと同じ関数で決める） |
| `EXEMPT_ITEM` | `model._SHARED_BASIS` | 読んだ | 使えない（C の番号の範囲が 1〜999 で、C5〜C8 も通す） |
| `exempted_stored_view` | `model.mvv_stored_view` の `hidden` | 読んだ | 使えない（配列の要素をまるごと置き換える。ここは要素の欄ごとに伏せる） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `unmatched_exemptions` | 番号が C1〜C4 で名前が有効なら空 | 空の配列で空 | `C5`・`P1`・有効でない名前・`ended` の名前・定義の無いプロジェクトの名前・形の違う要素で外れる（I5） |
| `may_skip` | `exempted` が空で follow・`boundary` 空なら省ける（条件 15） | — | `boundary` に C 番号があれば `exempted` によらず省かない（条件 13）。外れた `exempted` で省かない |
| `exempted_stored_view` | `environment`・`reason` が伏せられ、件数と `C4` は残る（条件 14） | 空の配列 | 番号でない `item` は伏せる |
| `_verdict_lines` | 限れる保存先で全文 | 限れない保存先で件数と番号だけ | — |

## 進捗の保存（`store.py`）

満たす決定: 決定 8、受け入れ条件 14

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_withheld` | `store.py` | 変更 | 変えない | MVV 判定の出力に加え、cross-review を流す工程の出力の `exempted` を `model.exempted_stored_view` に通す |

伏せる対象のキーは、今の `_MVV_HOLDERS` と同じ表に `exempted` の位置を足して持ちます。キーの位置を関数の中に書きません。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_withheld` | 閲覧範囲を限れないとき、cross-review の出力の `environment`・`reason` が伏せられる | 限れるときは伏せない | `exempted` の無い出力は変えない |

## 定義を変えるマージかの判定（`production_merge.py`・`release_config.py`）

満たす決定: 決定 12・14・16、受け入れ条件 7・8、I4・I6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `start_of` | `production_merge.py` | 新設 | `(text: Optional[str], default: str) -> Optional[str]` | 既定ブランチの設定の本文から開発の起点の名前を決める（表は「定義の取得」のセクション） |
| `production_of` | `production_merge.py` | 新設 | `(text: Optional[str]) -> Optional[str]` | 同じ本文の `branch_strategy.branches.production`。ファイルか欄が無ければ None（壊れた本文は `start_of` が先に None を返す） |
| `pr_touches` | `production_merge.py` | 新設 | `(tip: object, head: object, fork: Callable[[], object]) -> bool` | 設計書の「PR が変える」の 3 ステップの判定。`tip` は比べる相手のブランチ（マージ先か起点）の先頭の値。`fork` はそのブランチと head の分岐点の値を返し、値が違うときだけ呼ぶ |
| `DefinitionFacts` | `release_config.py` | 新設 | 型（`default_branch`・`default_config: FileAt`・`base_env: Optional[str]`・`head_env: Optional[str]`） | 1 回の照会で取った、定義と起点の判定に要る値。`*_env` は blob の oid |
| `DefinitionMerge` | `release_config.py` | 新設 | 型（`changes: bool`・`touches: bool`・`reasons: tuple[str, ...]`） | `changes` は定義を変えるマージか（マージの確かめと承認の値が使う）。`touches` は承認ゲートの検査が使う値。`reasons` は当たった対象（定義の変更・起点の指定の変更・起点に無い定義の持ち込み・読めない） |
| `definition_selections` | `release_config.py` | 新設 | `(base_ref: str, head_sha: str) -> dict[str, str]` | 照会に載せる選択（マージ先と head の定義の oid、既定ブランチの設定の本文と oid） |
| `definition_facts_of` | `release_config.py` | 新設 | `(got: Mapping[str, Any], repo: str) -> DefinitionFacts` | 照会の応答から `DefinitionFacts` を作る |
| `definition_merge` | `release_config.py` | 新設 | `(hub: GitHub, pair: ConfigPair) -> DefinitionMerge` | `changes` と `touches` を決める。値が違うときだけ分岐点と起点のブランチを読む |
| `read_definition_merge` | `release_config.py` | 新設 | `(hub: GitHub, number: int, base_ref: str, head_sha: str) -> DefinitionMerge` | `read_pair` を打って `definition_merge` を返す（承認ゲートの対象の読み手が使う） |
| `ConfigPair` | `release_config.py` | 変更 | 欄 `definition: Optional[DefinitionFacts] = None` を足す | 応答の定義の値を持つ |
| `_selections`・`read_pair` | `release_config.py` | 変更 | 変えない | `definition_selections` を載せ、`definition_facts_of` を `ConfigPair` に入れる |

- `definition_merge`
  - 下の `pr_touches` の 3 番目の引数に値を書いた所は、その値を返す関数 `fork` を渡すことを表す
  - 事後条件: `changes` は、次の 3 つのどれかに当たれば真。起点と本番の名前は、既定ブランチの設定から `start_of`・`production_of` で決める
    1. マージ先が開発の起点のとき、`pr_touches(base_env, head_env, 分岐点の定義の oid)`
    2. マージ先が既定ブランチのとき、次の順で決める
       - `pr_touches(マージ先の起点の名前, head の起点の名前, 分岐点の起点の名前)` で、PR が起点の名前を変えるかを決める
       - 変えると決まったら、変更の前後の起点のブランチにある定義の oid を比べ、違えば `changes` を真にする。両方のブランチに定義が無ければ同じとみなす
    3. マージ先が本番ブランチで起点と違うとき、次のどちらかが成り立てば `changes` を真にする
       - 定義の内容: 次の 2 つがどちらも真。`pr_touches(base_env, head_env, 分岐点の oid)` と、`pr_touches(起点の先頭の oid, head_env, 起点と head の分岐点の oid)`
       - 起点の名前: 次の 3 つがすべて成り立つ
         - PR がマージ先の起点の名前を変える（2 と同じ判定）
         - head の起点の名前が今の起点と違う
         - 2 つのブランチの定義の oid が違う
  - 事後条件: `changes` は利用者の承認の証跡を必須にする条件で、`touches` は承認ゲートを省かせない条件である。`touches` の方が広い。マージ先ごとの値は次のとおりで、`changes` が真なら `touches` も真

    | マージ先 | `touches` |
    | --- | --- |
    | 本番ブランチ（起点と違うとき） | `changes` と同じ |
    | ほかのすべてのブランチ | PR がマージ先の定義を変える（`pr_touches`）か、起点の指定を書き換えた結果、読まれる定義の内容が変わるなら真 |

  - 判定に要る値が 1 つでも読めなければ `changes` と `touches` が真で、`reasons` に「読めない」を置く
  - 副作用: アダプターに関数を足さない。読み取りは次のとおり
    - 分岐点: `hub.rest` の compare（`per_page=1`、`merge_base_commit.sha`）1 回と、`hub.aliased` の `object(expression)` 1 回
    - 起点のブランチ: `hub.aliased` 1 回（2 つのブランチの `ref` と定義の oid を同じ要求に載せる）
    - 3 の起点との分岐点: 起点の先頭の定義が head と違うときだけ、起点と head の compare と定義の読み取りの 2 回

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `definition_merge` | 分岐点を読めない | GitHub の失敗・応答の形 | `GitHubError`・`merge_base_commit` が無い | 定義を変えるマージとして扱う | 呼び出し元が承認を求める | 打ち直せる |
| `definition_merge` | 本番ブランチ宛てで起点のブランチが無い | 起点をまだ作っていない | `ref` が null | PR がマージ先の定義を変えるときは、定義を変えるマージとして扱う | 同上 | ブランチを作った後に打ち直せる |
| `definition_merge` | 変更の後の起点のブランチが無い | 起点を新しいブランチへ向けた | `ref` が null | 同上（設計書の「定義の内容を読めないとき」） | 同上 | ブランチを作った後に打ち直せる |
| `definition_merge` | 既定ブランチの設定が読めない | 壊れた JSON | `start_of` が None | 同上 | 同上 | 設定を直す |
| `read_pair` | 照会の失敗 | — | これまでどおり | これまでどおり | これまでどおり | これまでどおり |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `pr_touches` | `tip == head` | 偽（`fork` を呼ばない） |
| 同上 | `tip != head` かつ `fork() == head` | 偽（head が古いだけ） |
| 同上 | `tip != head` かつ `fork() != head` | 真 |
| `definition_merge` | マージ先が起点・既定ブランチ・本番ブランチのどれでもない（スプリントブランチなど） | `changes` は偽（設計書の「スプリントブランチへのマージは止めません」）。`touches` は PR が定義を変えれば真 |
| 同上 | 本番ブランチ宛てで、head の定義が起点の先頭と同じ | `changes` も `touches` も偽 |
| 同上 | 本番ブランチ宛てで、head の定義が起点との分岐点と同じ（切った後に起点だけが変わった） | `changes` も `touches` も偽 |
| 同上 | 本番ブランチ宛てで、head の定義が起点の先頭とも分岐点とも違い、マージ先の定義も変える | `changes` も `touches` も真 |
| 同上 | 起点と既定が同じブランチ（trunk） | 1 と 2 の両方を見る |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `definition_selections`・`definition_facts_of` | `release_config._selections`・`github_merge.file_in` | 読んだ | 使う（同じ要求に載せ、応答を `FileAt` にする） |
| `definition_merge` | `GitHub.compare_tip`・`domains/release/land.py` の compare の読み方 | `grep -rn "merge_base_commit" src/ndf` | `compare_tip` は分岐点を返さないので使えない。`land.py` と同じく `hub.rest` で compare を読む |
| `start_of` | `production_merge.judge` | 読んだ | 使えない（本番チャネルの判定で、`branches.base` を読まない）。同じモジュールに並べる |
| `pr_touches` | — | `grep -rn "merge_base" src/ndf/core` | 該当なし |
| `read_definition_merge` | `release_config.read_pair` | 読んだ | 使う（中で打つ） |
| `DefinitionFacts`・`DefinitionMerge` | `ConfigPair`・`production_merge.Verdict` | 読んだ | 使えない（本番チャネルの値で、定義の値を持たない）。決定 13 のとおり別の値にする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `pr_touches` | 3 行の判定表のとおり | 両方 None（ファイルが無い）で偽 | — |
| `start_of` | `branches.base` を返す | ファイルが無い・欄が無いと既定 | 壊れた JSON で None |
| `definition_merge` | 定義を足す・変える・消す PR で真。本番ブランチ宛てで起点に無い追加・書き換え・削除は真 | head が古いだけで偽。どちらの起点にも定義が無い起点の変更で偽。本番ブランチ宛ての PR で、定義が起点の先頭か、起点との分岐点と同じ内容のものは偽。スプリントブランチ宛ては `touches` だけが真 | 分岐点・起点のブランチを読めないと真。照会の要求が、値が同じときに増えない |
| `production_of` | `branches.production` を返す | ファイルが無い・欄が無いと None | — |

## マージの前の承認の確かめ（`ci_cli.py`）

満たす決定: 決定 12・13、受け入れ条件 8、I6

このセクションの `defer` は、本番へのマージをリリース承認ゲートへ先送りする指定です。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_merge` | `ci_cli.py` | 変更 | 変えない | `read_pair_of` の後に `release_config.definition_merge` を打ち、`changes` を承認の確かめへ渡す |
| `_approval_of` | `ci_cli.py` | 変更 | `(args, hub, pull, target, pair, verdict, definition: bool) -> tuple[Optional[str], Optional[merge_approval.BoundNow], Optional[dict]]` | `definition` を `_approved_by` へ渡す |
| `_approved_by` | `ci_cli.py` | 変更 | `(args, hub, pull, target, verdict, definition: bool, seen=None) -> tuple[Optional[str], Optional[dict]]` | 本番へ反映されるか定義が変わるなら、`Need` に合う証跡を求める |
| `_approval` | `ci_cli.py` | 変更 | `(hub, target, need: merge_approval.Need, seen=None) -> Optional[merge_approval.MergeRow]` | `need` を `merge_judgment` へ渡す |
| `_unapproved` | `ci_cli.py` | 変更 | `(args, pull: Pull, target, verdict, definition: bool) -> dict` | 本番へのマージを先送りする指定 `defer` で組まれ、PR が本番へは反映されず定義だけを変える場合は、先送りせず `stopped`（停止の種類 `definition_unapproved`）で止まる。結果の `next` には、同じブランチの単発の `design-merge` のプランを置く（argv は下の表） |
| `resolve` | `core/route/__init__.py` | 変更 | 変えない | 渡されず既定で決まる値の中の `{{名前}}` を、ほかの決まった差し込みの値で置き換える。`{state_dir}` と渡した値は変えない |
| `_asking`・`_presented`・`_approval_material` | `ci_cli.py` | 変更 | それぞれ `definition: bool` を足す | 提示のファイルに `"definition"` を書き、承認資料に定義の行を足す |
| `_unchanged_target` | `ci_cli.py` | 変更 | 変えない | 提示の `definition`（無ければ偽）と今の判定が違えば回答を受けない |
| `_answer` | `ci_cli.py` | 変更 | 変えない | 提示の `definition` を `MergeRow` に入れ、本番へ反映されるか定義が変わるなら証跡を書く |
| `_ask_approval` | `ci_cli.py` | 変更 | 変えない | 承認の対象に `read_definition_merge` の値を足す |
| `_Rejudge` | `ci_cli.py` | 変更 | `__init__` に `definition: bool = False` を足す | 判定し直して本番へ反映されなくなっても、`definition` が真なら定義の承認の証跡を確かめ直す |

### `definition_unapproved` の `next`

`next` の argv は `ndf route run design_merge` に次の引数を足したものです。`design_merge` はテンプレート `design-merge` の用途の名前で、設計の PR に限らず使えます。

| 引数 | 値 | 出所 |
| --- | --- | --- |
| `--out` | `<worktree>/.ndf/tmp/definition-merge-<PR の番号>/plan.json` | 下の `worktree` と `pull.number` |
| `--set worktree=` | 作業場所の根の絶対パス | `ndf ci merge` を打った場所の `Git().toplevel()` |
| `--set repo=` | `worktree` と同じ | 打つ場所によって結果が変わらないように渡す |
| `--set branch=` | PR の head のブランチ | `pull.head_ref` |
| `--set base=` | PR の今のマージ先 | `pull.base_ref`。省くとブランチ戦略のマージ先になり、PR のマージ先と違うブランチを取り込み得る |

- `remote`・`worker`・`gate`・`merge_method`・`production_gate` は渡さず、`ndf route` の補いと既定（`stop`）を使う
- `required` と `tests` は渡さない。`design-merge` はこの 2 つを使わないので、必須のチェックが無いリポジトリでも同じ argv で組める
- テンプレート `merge` を使わないのは、`required` に既定が無く、必須のチェックが無いリポジトリでは `ndf route run` に空の並びを渡せないためである
- `design-merge` は CI を待たない。今の `merge`・`plan-to-spec` の工程は、マージのステップより前に CI の完了を待つため、そのステップで止まった時点では CI は終わっている。衝突の解消で head がその後に変わった場合、新しい head の CI は待たない。ブランチ保護で必須のチェックを定めたリポジトリでは GitHub がマージを断り、定めていないリポジトリでは承認ゲートで人が確かめる
- `design-merge` の `gate` の既定は `{{branch}}` を含む。今の `ndf route` は既定の値の中を置き換えないため、単発で組むと承認ゲートのステップに `{{branch}}` の文字が残る（コミット `7b94cbb7d` で `ndf route render design_merge` を打って確かめた）。`resolve` の変更で直す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_approved_by` | 証跡が無い（`stop`） | 利用者がまだ承認していない | `_approval` が None | これまでどおり承認待ち | `gate`。承認資料に定義の行 | 回答の後に打ち直す |
| `_unapproved` | 証跡が無い（`defer`・定義だけ） | 承認ゲートの無い工程の PR | `definition` が真で本番へ反映されない | 止める | `stopped`（`definition_unapproved`）、`next` に単発の `design-merge`。終了コード 1 | `next` を打ち、承認の後に工程を打ち直す |
| `_unapproved` | 証跡が無い（`stale`） | 承認の後に PR が動いた | これまでどおり | これまでどおり `approval_stale` | これまでどおり | これまでどおり |
| `_Rejudge` | 直前の確かめで証跡が無い | MVV 判定の承認（`service:mvv`）しか無い | `Need.definition` で数えない | マージしない | `stopped` | 利用者の承認の後に打ち直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_merge` | 開発の起点が本番チャネルでない設定でも、利用者の承認があれば定義を変える PR をマージする（I6） | どちらの起点にも定義が無い起点の変更は証跡なしでマージする。head が古いだけの PR もマージする | 証跡が無い・`service:mvv` の承認だけでは止まる |
| `_unapproved` | `defer` で定義だけが理由なら `definition_unapproved`。`next` の argv の引数を `ndf route render` に渡すとプランが組め、`base` が PR のマージ先で、どのステップにも `{{` が残らない（マージの方式の照会は差し替える） | 本番へも反映されるなら今までどおり先送り。必須のチェックの無い設定でも同じ argv で組める | — |
| `_unchanged_target` | 提示と今の `definition` が同じなら受ける | `definition` の無い古い提示は偽と読む | 違えば受けない |

## 直接のマージを止める hook（`strict.py`）

満たす決定: 決定 15、受け入れ条件 7・8、I7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_judge` | `strict.py` | 変更 | 変えない | 今の判定（作業ディレクトリ・マージ先のリポジトリ・届け先。設計書の「直接打つマージ」）で止まらない呼び出しを、`_has_definition` が真なら止める |
| `_has_definition` | `strict.py` | 新設 | `(repo_root: Path, seconds: float) -> bool` | 手元のローカルブランチ・リモート追跡ブランチ・`HEAD` の先頭の tree に定義のファイルがあるか |

- `_has_definition`
  - 手順は次の 2 回の git で、どちらも `cwd=repo_root`、時間の上限は `hook.git-rev-parse`
    1. `git for-each-ref --format=%(objectname) refs/heads refs/remotes` で出るコミットに `HEAD` を足し、重なりを除いたものを「対象」にする
    2. 対象ごとに `<対象>^{tree}` と `<対象>:.ndf` の 2 行を `git cat-file --batch` の標準入力へ渡す。`HEAD` には `HEAD` だけの行も足し、これが missing（コミットが無い）なら `HEAD` は対象から外す
  - 判定は対象ごとに次の順にする
    - `^{tree}` が missing なら、確かめられない（止める）
    - 根の tree に `.ndf` の項目が無ければ、その対象に定義は無い
    - `.ndf` の項目があるのに `<対象>:.ndf` が missing なら、確かめられない（止める）
    - `.ndf` の tree の中身に定義のファイル名の項目があれば真
  - `<対象>:.ndf` の missing だけでは、`.ndf` が無い場合と tree が手元に無い場合を区別できない。このため根の tree も読む。部分 clone を作って確かめた（git 2.53.0）。`--filter=tree:0` では根の tree から手元に無く、`--filter=tree:1` では根の tree はあって `.ndf` の tree が手元に無い
  - blob を持たない部分 clone では tree は手元にある。`GIT_NO_LAZY_FETCH=1` を渡し、取得（通信）を起こさない（hook は通信しない決まり IH7）
  - 事後条件: 定義がある対象が 1 つでもあれば真。無く、確かめられない対象があれば `subprocess.SubprocessError` を上げる（`_judge` が止める）。コミットも ref も無いリポジトリは偽。パスと名前は `production_merge.ENVIRONMENTS_FILE` から組む
- 止める理由の文は、手元に定義があること、定義を変えるかを hook の中で確かめられないこと、NDF のマージの手順で打つことを書く
- 1 回の git で定義の blob を直接問わないのは、blob を持たない部分 clone で「無い」と返るためである（このリポジトリの手元の git 2.53.0 で確かめた）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_has_definition` | git を打てない・失敗・時間切れ・tree が手元に無い | git が無い・壊れた参照・ref が多すぎる・部分 clone の filter が tree を省いた | `OSError`・`subprocess.SubprocessError` | `_judge` が止める（`strict` は、自身の確かめに失敗したら止める） | hook の拒否。定義があるかを確かめられないと書く | NDF のマージの手順で打つ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_judge` | 作業場所に無く別のブランチだけに定義があると止まる。リモート追跡ブランチだけでも止まる | 定義がどこにも無ければ今と同じ（手動の届け先は通る）。コミットの無いリポジトリは通る | git の失敗と時間切れは止まる |
| `_has_definition` | 定義を持つ ref があると真 | blob を持たない部分 clone でも真。コミットの無いリポジトリは偽 | 根の tree か `.ndf` の tree が手元に無いと、確かめられないとして止まる（根の tree を省く場合と `.ndf` の tree を省く場合） |

## 承認の証跡

対象のファイル:

- `merge_approval.py`・`release_approval.py`・`approval_decide.py`
- `answering.py`・`targets.py`・`asking.py`
- `release/cli.py`・`release/trail.py`

満たす決定: 決定 13、受け入れ条件 8、I6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Need` | `merge_approval.py` | 新設 | 型（`production: bool`・`definition: bool`） | 数える承認の条件 |
| `DEFINITION_LINE` | `merge_approval.py` | 新設 | 定数（`"定義が変わる:"`） | 証跡の行の見出し |
| `MergeRow` | `merge_approval.py` | 変更 | 欄 `definition: bool = False` を足す | 承認資料に示した「定義が変わるか」 |
| `render_merge_row`・`_parse_merge_row` | `merge_approval.py` | 変更 | 変えない | 行を書き、読む。行の無い証跡は偽と読む |
| `_live_approvals` | `merge_approval.py` | 変更 | `(rows: Sequence[MergeRow], now: MergeTarget, need: Need = Need(True, False)) -> list[MergeRow]` | 「本番へ反映される」か「定義が変わる」の値を持つ承認を集め、`need` に合うものだけを残す。`need.definition` なら担い手が `user` の行だけ |
| `merge_judgment` | `merge_approval.py` | 変更 | `(rows, now, origins=None, need: Need = Need(True, False)) -> Optional[MergeRow]` | `need` を `_live_approvals` へ渡す |
| `write_answer_row` | `merge_approval.py` | 変更 | 変えない | 承認は、`row.production` か `row.definition` が真のときだけ書く |
| `_not_voided`・`_queued_on_another` | `merge_approval.py` | 変更 | 変えない | `Need(False, False)` で数え、本番へ反映される承認と定義の承認の両方を取り消しの対象にする |
| `Fixed`・`render_request`・`_fixed_of`・`fixed_mismatch` | `release_approval.py` | 変更 | `Fixed` に欄 `definition: bool = False` を足す | 提示に「定義が変わる: はい / いいえ」を固定する。行の無い提示は偽と読む |
| `_answer_target_of` | `approval_decide.py` | 変更 | 変えない | `production` か `definition` が真の承認を対象にする |
| `TargetReader.read` | `targets.py` | 変更 | 変えない | 承認ゲートの対象に `read_definition_merge` の `changes` を `Target.definition` として足す |
| `Target` | `asking.py` | 変更 | 欄 `definition: Optional[bool] = None` を足す | 承認の対象の中身として比べ、`as_dict`・`from_dict` に入れる |
| `_presented_target_moved` | `asking.py` | 変更 | 変えない | `definition` の違いでも書き直す |
| `material` | `asking.py` | 変更 | 変えない | `q.target.definition` が真なら `DEFINITION_LINE` の行を、本番へ反映される行とは別に足す |
| `_check_presented` | `answering.py` | 変更 | 変えない | 提示と今の `definition` が違えば回答を受けない |
| `_trail_by`・`_post_trail`・`_note_posting` | `answering.py` | 変更 | 変えない | 本番へ反映されるか定義が変わるなら証跡と取り消しの記録を書く。定義を変えるマージでは、利用者でない回答者の承認を断る |
| `now_of` | `trail.py` | 変更 | 変えない | `Fixed.definition` に `release_config.definition_merge` の `changes` を入れる。定義か起点の指定の値が違うときだけ照会が増える |
| `_copy_missing`・`_write_copy`・`_Copying` | `trail.py` | 変更 | `_copy_missing` の `reaches` は「本番へ反映されるか定義が変わるか」の意味にする。`_Copying` に `definition` を足す | 承認の証跡のコピーにも「定義が変わる」を移す |
| 判定の時点の `Fixed` を組む箇所 | `release/cli.py` | 変更 | 変えない | `judged` の `Fixed` に `definition` を渡す |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_check_presented`・`_unchanged_target`・`release-steps answer` | 質問の後に「定義が変わる」が変わった | 待つ間にマージ先か PR が動いた | 提示に固定した値と今の比較 | 回答を受けない | 「資料を出し直すので、今の資料で回答し直す」 | 出し直した資料で回答し直す |
| `_trail_by` | 利用者でない回答者の承認 | conductor・ほかの主体の回答 | 担い手の判定 | `model.Refused` | 本番へのマージと同じ断りの文に「定義が変わる」を足す | 利用者が回答する |
| `_parse_merge_row` | 「定義が変わる」の値が はい / いいえ でない | 手で書き換えたコメント | 行の読み取り | 数えない | — | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Need` | `MergeRow.production` の真偽で数える今の条件 | 読んだ | 使えない（1 つの真偽では、両方を求める場合と担い手の条件を表せない） |
| `DEFINITION_LINE` | `PRODUCTION_LINE` と行の読み書き（`_line`） | 読んだ | 行の読み書きは使う。見出しの文は新しく置く |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_live_approvals` | `Need(False, True)` で利用者の定義の承認を数える | 両方が真なら両方の値を持つ行だけ数える | `service:mvv` の行・「本番へ反映される」だけの行は数えない |
| `render_merge_row`・`_parse_merge_row` | 書いた値を読み戻せる | 行の無い古い証跡は偽 | 不正な値は数えない |
| `_not_voided` | 工程を開き直すと定義の承認も失効する（同じ HEAD でマージできない） | — | — |
| `Fixed` の読み書き | 承認ゲートの回答・`ndf ci answer`・`release-steps answer` のそれぞれで、承認の後にマージできる | `release-steps answer` のコピーが「定義が変わる: はい」を持つ | 質問の後に判定が変わった回答は受けない |

## cross-review（`domains/crossreview/`）

満たす決定: 決定 8・9、受け入れ条件 10・14、I5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `reviewer_block` | `criteria_decide.py` | 変更 | `(focus: Sequence[str], scope: str, mvv: Optional[Snapshot] = None) -> list[str]` | 相手役の指示に、承認済みの MVV の有無によらずブロック `scope` を足す |
| `fixer_block` | `criteria_decide.py` | 変更 | `(focus: Sequence[str], scope: str, mvv: Optional[Snapshot] = None) -> list[str]` | 修正担当の指示に同じブロックを足す |
| `review_prompt` | `reviewing.py` | 変更 | 変えない | `run.scope` を `reviewer_block` へ渡し、結果の形に最上位の `exempted` を足す |
| `_fix_prompt` | `fixer.py` | 変更 | 変えない | `run.scope` を渡し、`findings` の各行と最上位に `exempted` を書けると示す |
| `ask` | `verify.py` | 変更 | 変えない | 判定役の指示にブロックを足す |
| `object_of` | `core/converge/participants.py` | 新設 | `(text: str, key: str) -> Optional[dict[str, Any]]` | 担当の出力の中で、`key` の値が配列の最後の object を、中身を落とさずに返す |
| `_SeatResult`・`_parsed_answer` | `seats.py` | 変更 | `_SeatResult` に `exempted: object = ()` を足す | 相手役の回答の `object_of(text, "findings")` から、最上位の `exempted` の生の値を取り出す。キーが無いときだけ空にする。`listed_of` は object でない要素を捨て、配列でない値に None を返すので使わない |
| `_fix_record` | `fixer.py` | 変更 | 変えない | 修正の結果の最上位の `exempted` の生の値をジャーナルへ渡し、行ごとの `exempted` の生の値は `apply_fix` へ渡す。キーが無いときだけ空にする |
| `FindingJournal.apply_fix` | `journal.py` | 変更 | `(items, handed, round_no, *, mvv=None, names: frozenset[str] = frozenset()) -> list[dict[str, Any]]` | 行の `exempted` が `checks.unmatched_exemptions` で定義に合わないと出たら、担当がその指摘に返した対応の結果（`outcome` の欄）と見送りの値（`defer` の欄。マージの指定の `defer` とは別）がどうであっても、その指摘を `needs_user`（利用者の判断を待つ見送り）にする |
| `FindingJournal.ingest_exemptions` | `journal.py` | 新設 | `(self, exempted: object, names: frozenset[str], round_no: int) -> list[dict[str, Any]]` | 指摘に紐づかない `exempted` の生の値を `unmatched_exemptions` で突き合わせ、外れた組ごとに、`by` が NDF の `needs_user` の見送りの指摘を 1 件作る。同じ組では増やさない。全件を `unmatched_exemptions` の返す要素と同じ形にし、`matched` を付けて返す |
| `_made_by_ndf` | `journal.py` | 変更 | 変えない | 根拠を確かめ直して閉じてよい指摘を選ぶ。NDF が作った指摘のうち、根拠の書き方の誤りを指すものだけを真にする。当たらない判定の指摘（`EXEMPTION_KEY` を持つ行）は外し、根拠の確かめ直しで閉じない |
| `comment`・`result_outputs` | `report_decide.py` | 変更 | `result_outputs` に `exempted: Sequence[Mapping[str, Any]] = ()` を足す | 記録のコメントと要約に「当たらない判定」の一覧を全文で載せる（定義に合わないものは、それと分かるように示す）。結果 JSON の `outputs.exempted` に置く |
| `_Run` と準備 | `drive.py` | 変更 | `_Run` に `scope: str`・`exempt_names: frozenset[str]`・`exempted: list[dict]` を足す | 1 回の実行の始めに `environments.current` を 1 回打ち、ブロックと名前を持つ。ラウンドごとの `exempted` をラウンドの記録に積む |

- `ingest_exemptions`
  - 事後条件: 新しい行は `by` が NDF、`outcome` が見送り、`defer` が `needs_user`。本文は「当たらない判定が定義に合わない」と、`EXEMPT_ITEM` に合うときだけ番号を書き、環境の名前と理由を書かない。`EXEMPTION_KEY` に番号と環境の名前の組の SHA-256 の先頭 16 桁を置き、同じ組の行があれば作らない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| 実行の準備 | 定義を読めない | `environments.current` が `unreadable` | `state` | 定義を読めなかったものとして続ける（有効な名前は空集合、ブロックに「読めない」） | 当たらない判定はすべて定義に合わない扱い | 次の実行で読み直す |
| `ingest_exemptions`・`apply_fix` | 定義に合わない | 担当の思い込み・定義が無い | `unmatched_exemptions` | `needs_user` の見送りにする | 要約と記録のコメントに「定義に合わない」、承認ゲートの保留 | 人が判断する |
| `_parsed_answer`・`_fix_record` | `exempted` の形が違う（文字列の配列、object 1 つなど） | 担当の書き誤り | `unmatched_exemptions` | 生の値のまま渡し、外れにする。読み取りの段で捨てない | 同上 | 同上 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `ingest_exemptions` | `FindingJournal.ingest_citations`・`_cite`・`_next_id` | 読んだ | `_next_id` と `_journal_row` は使う。`ingest_citations` は使えない（見つからなかった指摘を「直した」の状態へ戻すため。当たらない判定の指摘は閉じない） |
| `ingest_exemptions` の突き合わせ | `checks.unmatched_exemptions` | 同じ設計 | 使う（MVV 判定と同じ関数） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `reviewer_block`・`fixer_block` | 承認済みの MVV が無くてもブロックが載る（条件 10） | — | — |
| `apply_fix` | 定義に合う行の `exempted` は結果どおり | — | 外れた行は `outcome` が `fixed` でも `needs_user` の見送り |
| `ingest_exemptions` | 外れた組で指摘を 1 件作る | 同じ組が再び来ても増えない | 指摘に紐づかない `exempted` を読み捨てない（I5） |
| `_parsed_answer`・`_fix_record` | 配列の `exempted` を読む | キーが無ければ空 | `["C4: 開発環境"]`（文字列の配列）と、object 1 つなどの配列でない値が、`needs_user` の指摘と要約の一覧に残る |
| `_made_by_ndf` | 根拠の確かめで当たらない判定の指摘が閉じない | — | — |
| `comment` | 「当たらない判定」の一覧が全文で載る（条件 14） | 空なら見出しを出さない | — |

## cross-refactoring（`prompt_decide.py`・`drive.py`）

満たす決定: 決定 9、受け入れ条件 10

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `propose` | `prompt_decide.py` | 変更 | `(pr: int, touched: Touched, candidates: str = "", mvv: str = "", scope: str = "") -> str` | 提案の指示にブロックを足し、当たらないとした環境の名前と理由を項目の `reason` に書かせる |
| `plan` | `prompt_decide.py` | 変更 | `(pr: int, proposals: Sequence[Mapping[str, Any]], mvv: str = "", scope: str = "") -> str` | 計画の指示に同じブロックを足す |
| 実行の処理 | `crossrefactor/drive.py` | 変更 | 変えない | 実行の始めに `environments.current` を 1 回打ち、`propose` と `plan` へ渡す。結果の形は変えない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `propose`・`plan` | 承認済みの MVV の有無によらずブロックが載る（条件 10） | `scope` が空なら載せない（呼び出し元は空を渡さない） | — |

## 手順書とエージェント定義・用語集

満たす決定: 決定 1・11、受け入れ条件 2・11・12

関数を持たない構成要素です。当たる範囲を書き写さず、共通原則のセクションを指します。

| ファイル | 変える内容 |
| --- | --- |
| `agents/data-analyst.md` | 破壊的な操作の確認に「未公開環境の中で閉じる操作は C1〜C4 の当たる範囲の外（共通原則を指す）」を足す |
| `development-workflow/references/asking.md` | `redline:C<番号>` の行と例に、当たる範囲を当ててから使うことと、当たらない判定の 1 行の形を足す |
| `development-workflow/SKILL.md`・`references/pace.md`・`references/project-mvv.md` | C1〜C8 を説明する所に、C1〜C4 の当たる範囲が共通原則にあることを足す。`SKILL.md` の guard `merge-production` の行に、定義があるときの拒否を足す。`project-mvv.md` に、C1〜C8 を自分の文で言い直した MVV も当たる範囲で読むことを足す |
| `development-workflow/references/approval-request.md` | 「判定を載せる」の、supervisor の経路の資料に本文を載せない文に、当たらない判定の環境の名前と理由を足す。表に、当たらない判定は件数・`item`（`C1`〜`C4` の形に合うものだけ）・全文の参照先（`noted` の表と同じもの）だけを載せる行を足す |
| `development-workflow/references/production-merge.md` | 「定義を変えるマージ」の確かめ（本番ブランチ宛てを含む）と、`definition_unapproved` の終え方、直接の `gh pr merge` を手元に定義があれば hook が止めることを足す |
| `development-workflow/references/stage-completeness.md` | guard `merge-production` の行に、手元に定義があるリポジトリの直接の `gh pr merge` を止めることを足す |
| `decision-request/SKILL.md`・`design/SKILL.md`・`design/references/decisions.md`・`requirements-design/SKILL.md` | 人へ残す判断の例に、未公開環境の中で閉じる操作は当たらないことを足す |
| `fix/SKILL.md`・`cross-review/SKILL.md`・`cross-review/docs/01-state-and-review.md`・`cross-refactoring/SKILL.md` | MVV と突き合わせるレビューの基準 5 の説明に当たる範囲と `exempted`、定義に合わないときの `needs_user` を足す |
| `backlog-refinement/references/research.md` | C1・C3 の注意に、当たる範囲を指す一文を足す |
| `docs/contracts/commands.md`・`ndf-settings.md`・`files.md` | 参照コマンド、定義のファイルの形と書き手、保存先の行を足す |
| `docs/glossary/glossary.json`・`docs/glossary.md`・`docs/glossary/ndf-loop.md` | 設計書の「用語」の 4 語を足し、`ndf records glossary render` で作り直す |

`merged` と `release` の手順書は、手元のブランチと退避先の削除に C4 の承認を求めたままにします（設計書の「設計の結果」の表の下の段落）。
