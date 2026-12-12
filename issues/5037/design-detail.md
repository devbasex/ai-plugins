# #5037 の詳細設計: 未公開環境の中で閉じる操作を C1〜C4 の承認の対象から外す

設計書 [design.md](design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書です。新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるため、設計書とは別のファイルにしています。

この詳細設計は、2026-12-11 の `main`（コミット `af0618e9cc`、NDF 11.4.4）のコードに合わせて書きました。関数の名前・引数・置き場は、このコミットで確かめたものです。

この文書の語は次の意味です。

| 語 | 意味 |
| --- | --- |
| C1〜C4 | 共通原則の「必ず人の承認が要る操作」のうち、秘密・認可・利用者のデータ・戻せない操作の 4 項目 |
| 定義 | 未公開環境の定義（`.ndf/environments.json`） |
| 起点 | 開発の起点のブランチ（ブランチ戦略のベースブランチ。設定が無ければリモートの既定ブランチ） |
| MVV 判定・判定役 | 承認ゲートを省けるかの AI の判定と、それをする AI |
| 相手役・修正担当 | cross-review で PR を読んで指摘する AI と、指摘を直すか見送る AI |
| 当たらない判定 | C1〜C4 の当たる範囲の外だと AI が決めること。欄の名前は `exempted` |
| 残す形 | 当たらない判定を記録・コメント・承認資料に載せるときの形。環境の名前を定義の中の番号に置き換えた 6 つの値と、定義を読んだコミット（設計書の「当たらない判定の開示」） |
| 定義を変えるマージ | 設計書の「定義を変えるマージ」の表の 3 種類に当たるマージ |
| 戻す PR | 本番の内容を開発の起点へ戻す PR（`ndf release-steps merge` がリリースの後に作ってマージする PR。設計書の「定義を変えるマージ」） |
| 工程の外の PR | head のブランチ名が工程の名前の決まりに合わず、NDF の今の見分けで工程の PR とされない PR（設計書の「今の姿」） |
| 定義の識別子 | マージの後に効く定義を表す、ブランチの名前と `.ndf/environments.json` の blob の oid の組（設計書の「承認の証跡」） |
| 試しのマージのコミット | GitHub が PR ごとに作るマージの試しのコミット（GraphQL の `potentialMergeCommit`） |

読み手は、実装する人とコードレビューの担当です。必要な構成要素のセクションだけを読めるように、モジュールマップの後に構成要素ごとのセクションを置きます。決定の番号は設計書の「決定の記録」、条件の番号は要求仕様書（[requirements.md](requirements.md)）の受け入れ条件、I の番号は設計書の「不変条件」を指します。

## モジュールマップ

触るファイルだけを載せます。`*` は新設です。パスは `plugins/ndf/` からの相対です。

```text
plugins/ndf/
├── contracts/
│   ├── causes/definition_unapproved.json *
│   ├── data/{ndf-common-principles.md, review-criteria.json}
│   ├── domains/{entrypoints.json, ndf-files.json}
│   ├── hooks/guards.json
│   ├── limits/hook.git-rev-parse.json *
│   ├── templates/{design-merge.json, params.json, parts/steps.json}
│   └── schemas/
│       ├── ndf-settings/environments.schema.json *
│       ├── mvv-verdict.schema.json
│       ├── internal/mvv-validation.schema.json
│       ├── result.schema.json
│       └── io/{records.args, records.result, ci.args, ci.result}.schema.json
└── src/ndf/
    ├── core/{production_merge, release_config, merge_approval, release_approval, merge_method}.py
    ├── core/route/__init__.py
    ├── core/converge/participants.py
    ├── adapters/github_merge.py
    ├── ci_cli.py・ci_plan.py・ci_presented.py・ci_queue_check.py
    ├── progress/{model, approval_decide}.py
    ├── progress/gate/{checks, asking, answering, targets}.py
    └── domains/
        ├── hooks/strict.py
        ├── records/{environments_decide *, environments *, cli, mvv_material_decide, mvv_gate, mvv_decide}.py
        ├── release/{merge_rejudge, land, trail, cli}.py
        ├── crossreview/{criteria_decide, reviewing, seats, fixer, verify, journal, report_decide, drive, cli, threads}.py
        └── crossrefactor/{prompt_decide, items_decide, symbols_decide, report_decide, launch, drive, cli}.py
```

依存の向き: `core` は標準ライブラリと `adapters` だけに依ります。`progress` は `core` に、`domains` と `ci_*` は `progress` と `core` に依ります。逆向きの import は足しません。

分け方の理由:

- 当たらない判定の突き合わせ（`judge_exemptions`）は、MVV 判定と cross-review・cross-refactoring が同じものを使う（決定 8）。置き場は `domains/records` と `domains/cross*` の両方から呼べる最も下の層の `progress/gate/checks.py` にする
- 残す形の値の集合と、文に組む関数は `progress/model.py` に置く。どの出力先も同じ形で載せるためである（設計書の「当たらない判定の開示」）。出力先は PR の判定のコメント（`checks.note`）・承認資料（`asking`）・cross-review と cross-refactoring のコメントである
- 当たる範囲と定義の文を組む関数と、定義の `private` の値を伏せる関数は `domains/records/environments_decide.py` に置く（決定 9）。`progress` からは呼ばない
- 起点と本番の名前の決め方と「PR が変えるか」の判定は `core/production_merge.py` に置く。hook がシステムの `python3` で読むため、これまでどおり標準ライブラリと `ndf.identity` だけに依る
- GitHub への照会の選択式は `core/release_config.py` の 1 か所で組む。参照コマンド・MVV 判定・`ndf ci merge`・キューの検査が同じ読み方で起点と定義を読むため（設計書の「開発の起点の決め方」）

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `contracts/data/ndf-common-principles.md` | 変更 | C1〜C4 の当たる範囲の SSOT | — | — | — |
| `contracts/schemas/ndf-settings/environments.schema.json` | 新設 | 定義の形 | — | — | — |
| `contracts/domains/{ndf-files,entrypoints}.json` | 変更 | 定義のファイルの保存先の行、参照コマンドの行 | — | — | — |
| `contracts/schemas/mvv-verdict.schema.json`・`contracts/schemas/internal/mvv-validation.schema.json`・`contracts/schemas/result.schema.json` | 変更 | 判定役の回答・判定の記録・cross-review の出力の `exempted` | — | — | — |
| `contracts/schemas/io/{records,ci}.{args,result}.schema.json` | 変更 | 足すサブコマンドと引数、結果の欄 | — | — | — |
| `contracts/causes/definition_unapproved.json` | 新設 | 停止の種類の行 | — | — | — |
| `contracts/data/review-criteria.json` | 変更 | 相手役と修正担当に `exempted` を書かせる文 | — | — | — |
| `contracts/hooks/guards.json`・`contracts/limits/hook.git-rev-parse.json` | 変更・新設 | guard の説明と、git を起動する時間の上限 | — | — | — |
| `contracts/templates/{design-merge,params,parts/steps}.json` | 変更 | 単発の `design-merge` の CI の確かめ、`merge` のステップの CI の記録 | — | — | — |
| `src/ndf/domains/records/environments_decide.py` | 新設 | 定義の状態と有効な環境を決め、文を組み、値を伏せる | `progress.gate.checks`・`contracts` | モジュール | `problems_of`・`definition_of`・`active_names`・`basis_of`・`scope_section`・`block`・`private_values`・`masker`・`mask_private`・`unchanged`（新設） |
| `src/ndf/domains/records/environments.py` | 新設 | GitHub への照会で起点を決めて定義を読む | `core.release_config`・`environments_decide` | モジュール | `current`・`recheck_definitions`・`check_file`・`pending`（新設） |
| `src/ndf/domains/records/cli.py` | 変更 | `ndf records environments current / check / recheck / pending` | `environments` | モジュール | `_environments_current`・`_environments_check`・`_environments_recheck`・`_environments_pending`（新設） |
| `src/ndf/domains/records/mvv_material_decide.py` | 変更 | 判定役の指示と材料に当たる範囲を足す | — | モジュール | `SYSTEM`・`prompt`（変更） |
| `src/ndf/domains/records/mvv_gate.py` | 変更 | 判定の前に定義を読み、回答を残す形へ置き換え、定義を変える PR では省かない | `environments`・`core.release_config`・`progress.gate.checks` | モジュール | `judge_with`・`_judge_pull`・`_judge_inputs`・`_target`・`_bound`・`_recorded`（変更） |
| `src/ndf/domains/records/mvv_decide.py` | 変更 | 記録の行と再利用の行へ `exempted` を写す | — | モジュール | `VERDICT_DETAILS`（変更） |
| `src/ndf/progress/model.py` | 変更 | 残す形の値の集合と、文に組む関数 | — | モジュール | `EXEMPT_ITEM`・`EXEMPT_OPERATIONS`・`EXEMPT_MATCHED_BY`・`EXEMPT_RESTORE`・`ExemptView`・`exempt_text`・`exempt_lines`（新設） |
| `src/ndf/progress/gate/checks.py` | 変更 | 当たらない判定の突き合わせと、定義を変える PR の検査 | `progress.model`・`core.release_config` | モジュール | `ExemptEnv`・`ExemptBasis`・`judge_exemptions`・`check_exempted`・`definition_refusal`（新設）、`MvvFacts`・`well_formed`・`may_skip`・`note`（変更） |
| `src/ndf/progress/gate/{asking,targets,answering}.py`・`src/ndf/progress/approval_decide.py` | 変更 | 承認資料・提示・回答・取り消しに「定義が変わる」と定義の識別子を通す | `core.merge_approval`・`core.release_config` | `Target`・`TargetReader`・モジュール | 下の「承認の証跡」 |
| `src/ndf/core/production_merge.py` | 変更 | 起点と本番の名前、「PR が変えるか」の純粋な判定 | `ndf.identity` | モジュール | `ENVIRONMENTS_FILE`・`start_branch_of`・`production_of`・`pr_touches`（新設） |
| `src/ndf/core/release_config.py` | 変更 | 照会に定義の読み取りを載せ、定義を変えるマージかと識別子を決める | `adapters.github`・`production_merge` | モジュール | `StartFacts`・`DefinitionFacts`・`DefinitionId`・`DefinitionMerge`・`start_selections`・`start_facts_of`・`definition_selections`・`definition_merge`・`read_definition_merge`・`group_definition_merge`（新設）、`ConfigPair`・`read_pair`（変更） |
| `src/ndf/core/merge_approval.py` | 変更 | 証跡の行に「定義が変わる」と識別子を持たせ、数える条件を分ける | — | モジュール | `Need`・`DEFINITION_LINE`・`DEFINITION_ID_LINE`（新設）、`MergeRow`・`render_merge_row`・`_parse_merge_row`・`_live_approvals`・`merge_judgment`・`write_answer_row`・`_not_voided`・`_queued_on_another`（変更） |
| `src/ndf/core/release_approval.py` | 変更 | 提示に固定する値に「定義が変わる」と識別子を足す | — | モジュール | `Fixed`・`render_request`・`_fixed_of`・`fixed_mismatch`（変更） |
| `src/ndf/ci_cli.py` | 変更 | 定義を変えるマージは利用者の承認の証跡が無ければマージしない。CI の確かめのサブコマンド | `core.release_config`・`merge_rejudge` | モジュール | `_merge`・`_approval_of`・`_approved_by`・`_unapproved`・`_asking`・`_presented`・`_report`・`_ask_approval`・`_unchanged_target`・`_answer`・`_merged`（変更）、`_definition_next`・`_recheck`・`_after_merge`（新設） |
| `src/ndf/ci_plan.py`・`src/ndf/ci_presented.py`・`src/ndf/core/merge_method.py` | 変更 | キューへ入れる前の確かめ、承認資料の定義の行 | `core.merge_method` | モジュール | `definition_queue_refusal`・`definition_queue_problem`（新設）、`approval_material`・`write_presented`・`shown_target`（変更） |
| `src/ndf/domains/release/merge_rejudge.py`・`src/ndf/adapters/github_merge.py` | 変更 | マージの直前の判定し直しで定義を判定し直し、承認を確かめ直す | `core.release_config`・`core.merge_approval` | `Held`・`Rejudge` | `approval`（変更）、`Held`・`Rejudge.__call__`（変更）、`Rejudge._definition_stop`（新設） |
| `src/ndf/ci_queue_check.py` | 変更 | 定義を変える項目を承認の識別子と照らす | `core.release_config` | モジュール | `queue_check`（変更）、`_definition_refusal`・`_trail_entry`（新設） |
| `src/ndf/domains/release/{land,trail,cli}.py` | 変更 | 戻す PR の確かめと結び付け、リリースの提示とコピー | `core.release_config` | `Lander`・モジュール | `Lander._sync`・`Lander._sync_again`・`Lander._land_production`（変更）、`Lander._send_sync`・`Lander._sync_definition_refusal`・`Lander._production_definition_refusal`・`Lander._bind_entry`（新設）、`now_of`・`_copy_missing`・`_write_copy`・`_Copying`（変更） |
| `src/ndf/domains/hooks/strict.py` | 変更 | 手元に定義があるリポジトリの直接の `gh pr merge` を止める | `adapters.git`・`core.production_merge` | モジュール | `_has_definition`（新設）、`_judge`（変更） |
| `src/ndf/core/route/__init__.py` | 変更 | 既定の値の中の `{{名前}}` を置き換える | — | モジュール | `resolve`（変更） |
| `src/ndf/core/converge/participants.py` | 変更 | 担当の回答の object を、値の形を変えずに取り出す | — | モジュール | `object_of`（新設） |
| `src/ndf/domains/crossreview/*.py` | 変更 | 指示にブロックを足し、`exempted` を突き合わせ、終わりに確かめ直し、PR へ書く文を伏せる | `environments`・`progress.gate.checks` | `FindingJournal`・`_Run`・モジュール | 下の「cross-review」 |
| `src/ndf/domains/crossrefactor/{prompt_decide,items_decide,symbols_decide,report_decide,launch,drive,cli}.py` | 変更 | 指示にブロックを足し、項目の `exempted` を突き合わせ、計画のコメントを残す形と伏せた文で組む | `environments`・`progress.gate.checks` | モジュール | 下の「cross-refactoring」 |
| 手順書・エージェント定義（`skills/`・`agents/`・`docs/contracts/`） | 変更 | 当たる範囲を共通原則へ指す | — | — | — |
| テスト（設計書の「設計の結果」の `tests/`） | 新設・変更 | 各セクションの「単体テストの観点」を確かめる | — | — | — |

型の関係は設計書の「ドメインモデル」の集約の表にあります。この詳細設計では描き直しません。

## 共通原則・スキーマ・保存先の表

満たす決定: 決定 1・2・3・8・10・11、受け入れ条件 1・2・3・11・14

関数を持たない構成要素です。ファイルごとの変える内容を次の表に置きます。

| ファイル | 変える内容 |
| --- | --- |
| `ndf-common-principles.md` | 設計書の「共通原則に足す文」をそのまま入れる。`scope_section` は見出し `### C1〜C4 の当たる範囲` の文字で探す |
| `environments.schema.json` | 設計書の「データ構造」の表のとおり。`additionalProperties: false`。`targets` は `minItems: 1`、`private` は `minItems: 0`。`targets` の `description` に「秘密の値は書かない」、`private` の `description` に「接続先・アカウント・資源の実際の値を並べる」を入れる |
| `ndf-files.json` | 定義の行 `{"id": "environments", "location": "ndf", "path": "environments.json", "kind": "ndf_settings", "tracked": true, "writer": "人", "ends": "kept", "keys": ["version", "unreleased"]}` を足す。NDF の解析（リポジトリを調べて `.ndf/` の設定の値を書く機能）は、このファイルを書かない（`writer` は人だけ）。`definition_unapproved` の `next` が書くプランの行 `{"id": "definition-merge", "location": "ndf-tmp", "path": "definition-merge-<pr>/", "kind": "record", "tracked": false, "writer": "ndf route run", "ends": "cleanup"}` も足す |
| `entrypoints.json`・`records.args.schema.json` | `records environments current`、`records environments check --file`、`records environments recheck --commit --environment --target`、`records environments pending --environment [--wait]` を足す |
| `records.result.schema.json` | `outputs.environments`（`state`・`base`・`commit`・`names`・`block`、`recheck` だけが置く `unchanged`）と、`pending` が置く `outputs.pending`（`ci`・`local`・`unverifiable`・`timed_out`）を足す |
| `mvv-verdict.schema.json` | `exempted` を `required` に足す。要素は 6 つの欄だけを持つ object（`additionalProperties: false`）。`item`・`environment`・`operation`・`matched_by`・`restore` は空でない文字列、`target` は 0 以上の整数 |
| `mvv-validation.schema.json` | 行に任意の `exempted`（残す形の要素の配列）と `exempted_commit`（文字列）を足す |
| `result.schema.json` | cross-review の `outputs.exempted` を足す。値は、定義を読んだコミットごとのまとまり `{"commit": <コミット>, "rows": [<残す形の要素>…]}` の配列。再開した実行では、受理したときのコミットが行ごとに違うことがあるので、行は受理したときのコミットのまとまりに入れる。同じコミットのまとまりは 1 つにする |
| `ci.args.schema.json` | `ci recheck`、`ci ask --checked`、`ci merge --ci-record` を足す（下の「マージの前の承認の確かめ」） |
| `ci.result.schema.json` | `ci watch` の `metrics.head`・`metrics.required` と、`definition_unapproved` の結果の `next` を足す |
| `causes/definition_unapproved.json` | 停止の種類の行。打ち直しでは直らず、利用者の承認が必要と書く。`route` は `conductor` |
| `review-criteria.json` | 相手役と修正担当の結果の JSON の形の説明に `exempted` を足す（置く場所は設計書の「`exempted` の場所」の表） |
| `guards.json` | `merge-production` の `summary` に、手元に定義があるときの拒否を足し、`limits` に `hook.git-rev-parse` を足す |
| `environments.pending.poll.json`・`environments.pending.timeout.json`・`environments.pending.retries.json`・`environments.pending.max-pages.json` | 新設（`contracts/limits/`）。`read_by` は `ndf.domains.records.environments`。読み直す間隔は 30 秒（CI の実行の多くは分の単位で終わり、30 秒ごとなら 1 時間で 1 件あたり 120 回の照会に収まる）。待つ上限は 6 時間（GitHub が用意するランナーの 1 つのジョブの上限）。読み直しが続けて失敗してよい回数は 3 回。一覧のページの上限は 10 ページ（1,000 件） |
| `hook.git-rev-parse.json` | 新設。`{"summary": …, "seconds": 0.4, "read_by": ["ndf.domains.hooks.strict"]}`。0.4 秒の根拠は設計書の「直接打つマージ」 |

残す形の値の集合（`operation`・`matched_by`・`restore` の値と、`item` との組）は、スキーマの `enum` に書かず、`progress/model.py` の定数の 1 か所に置きます。組の規則は JSON Schema では `if`/`then` の並びになり読みにくく、スキーマとコードの 2 か所に同じ値を持つことになるためです。判定役への指示の文も、この定数から組みます。

## 定義の読み取りの判断（`environments_decide.py`）

満たす決定: 決定 3・4・5・9、受け入れ条件 3・4・5・6・9・10・14、I1・I2・I5

分け方の理由: 判定役・レビューの担当・参照コマンドへ渡す文を 1 つの関数で組む（決定 9）。読み取りの通信は `environments.py` に分け、このモジュールはバイト列と値だけを扱う純粋な関数にする。通信を含まないので、状態と文の組み合わせをテストで網羅できる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `problems_of` | `environments_decide.py` | 新設 | `(raw: bytes) -> list[str]` | 定義の形に合わない理由（JSON として読めない・スキーマに合わない・名前が重なる）を並べる |
| `definition_of` | `environments_decide.py` | 新設 | `(raw: Optional[bytes], *, base: str = "", commit: str = "") -> Definition` | 読んだバイト列から状態と環境の一覧を決める |
| `active_names` | `environments_decide.py` | 新設 | `(d: Definition) -> frozenset[str]` | 有効な環境（状態が `defined` で `ended` を持たない）の名前 |
| `basis_of` | `environments_decide.py` | 新設 | `(d: Definition) -> checks.ExemptBasis` | 突き合わせに使う値（コミットと、環境ごとの名前・対象の数・有効か）を組む |
| `scope_section` | `environments_decide.py` | 新設 | `(principles: str) -> str` | 共通原則の本文から `### C1〜C4 の当たる範囲` のセクションを切り出す |
| `block` | `environments_decide.py` | 新設 | `(principles: str, d: Definition) -> str` | 当たる範囲・定義の状態・環境と対象の番号・回答の形を 1 つの Markdown の文に組む |
| `private_values` | `environments_decide.py` | 新設 | `(d: Definition) -> tuple[str, ...]` | すべての環境（`ended` を含む）の `private` の値を、長い順に重なりを除いて並べる |
| `mask_values` | `environments_decide.py` | 新設 | `(d: Definition) -> Optional[tuple[str, ...]]` | その定義が効いていた間に書かれた文で、伏せる値を返す。伏せる範囲を確かめられなければ None |
| `masker` | `environments_decide.py` | 新設 | `(values: Sequence[str]) -> Callable[[Sequence[str]], list[str]]` | `values` の値を伏せる関数を作る。値を探す正規表現は、作るときに 1 回だけ組み立てる |
| `mask_private` | `environments_decide.py` | 新設 | `(texts: Sequence[str], values: Sequence[str]) -> list[str]` | 文の中の `values` の値を、区切りの位置で一致したときだけ「［定義の値］」に置き換える（`masker(values)` を 1 回だけ使う） |
| `unchanged` | `environments_decide.py` | 新設 | `(before: Definition, after: Definition, environment: int, target: int) -> bool` | 同じ番号の環境が `after` で有効で、名前と対象の記述が `before` と同じか |

- `definition_of`
  - 事前条件: `raw` が None なのは、起点にファイルが無いと確かめたときだけ。読めなかったときは、呼び出し元が `Definition(UNREADABLE, …)` を作る
  - 事後条件: 既定の中身を作らない（I1）。`raw` が None なら `absent` で環境は空。`problems_of` が 1 件以上なら `unreadable` で環境は空、`problems` に理由。どちらでもなければ `defined` で、`environments` はファイルの並びのまま（番号は `unreleased` の何番目か）
  - 事後条件: `problems_of` が 1 件以上のときは、`private` の値を漏れなく取り出せたかを `salvaged` に置く。取り出せれば値の並び（値が 1 つも無ければ空の並び）、取り出せなければ None である。保留したレビューの文を後から投稿するときに、伏せる値を知るために使う（下の「cross-review」の「保留した投稿の公開」）
    - 取り出せたとするのは、`unreleased` が配列で、どの要素も `private` に空でない文字列の配列を持つときだけである。同じ名前の欄が重なっていれば、どちらの値も集める
    - JSON として読めないときと、知らない欄があるときは None にする。知らない欄は `private` や `unreleased` の書き誤りかもしれず、値を見落とすためである
- `mask_values`
  - 事後条件: `defined` なら `private_values`、`absent` なら空の並び、`definition_invalid` なら `salvaged` を返す。`unreadable` のほかの原因では None を返す。空の並びは「伏せる値が無いことを確かめた」、None は「伏せる範囲が分からない」を表す
- `block`
  - 事後条件: 文は次の順に並ぶ。`absent` と `unreadable` では 3 と 4 を置かず、「C1〜C4 はすべて当たる」の 1 行を置く
    1. `scope_section` の本文
    2. 定義の状態の行（「定義: 起点 `<base>` の `.ndf/environments.json`」か「定義が無い」「定義を読めない」）
    3. 有効な環境ごとに「環境 <番号>: <名前>（<stage>）」と、その下に「対象 <番号>: <記述>」の箇条。`ended` を持つ環境は「未公開環境でなくなった（日付・理由）」とだけ書き、対象を載せない
    4. 当たらない判定を返す形（6 つの欄と、`model` の定数から組んだ値の一覧と組の規則）
  - 事後条件: 読んだコミットと読めない理由は文に載せない。ブロックは MVV 判定の材料に載り、判定の再利用のキーは入力の全体の sha256 である。コミットを載せると、定義に関係の無いマージが起点に入るだけでキーが変わり、LLM を呼び直す（設計書の「MVV 判定の回答と指示」）
- `masker`・`mask_private`
  - 事後条件: 値が、PR の閲覧者に表示されるか、リンク先として読める形で書かれていれば、どこに書かれていても伏せる。一致は、値の前後が区切りの位置だけである（下の「前後の区切り」）。長い値から先に置き換え、短い値が長い値の一部を置き換えない。値が空の並びなら `texts` をそのまま返す
  - 呼び出し元は、読んだ定義 1 つにつき `masker(private_values(定義))` を 1 回だけ作り、定義を読み直して値が変わったときだけ作り直す。作った関数は cross-review の `report_decide.Cleaner`（`Callable[[Sequence[str]], Sequence[str]]`）と同じ形なので、そのまま渡せる。誰が作り、どこで共有するかは、cross-review では `_Run.mask`、cross-refactoring では `Snapshot.mask` の行に書く。`mask_private` は、1 回だけ伏せる場面とテストのためにある
    - 理由: 値を探す正規表現の組み立ては、値 5 件で約 12 ミリ秒かかる。PR の本文・インラインの指摘・返信ごとに組み立て直すと、伏せるたびにこの時間がかかる。作った関数で伏せる 1 回は、値 5 件・3 段落の文で約 0.01 ミリ秒だった（2026-12-11 に手元で `timeit` で測った）
  - 値の探し方: 文を Markdown としても HTML としても解析せず、元の文字列の上を 1 つの正規表現で探す
    - 理由: Markdown を表示した文字列を作って比べる方法では、リンク先・画像の代替テキスト・参照リンクの定義・表のセル・HTML の本文と属性・強調ごとに、表示の規則と元の位置の対応を作る必要がある。1 つでも抜けると値が PR に残る。元の文字列の上で探せば、書かれた場所によらず同じ規則で伏せられる
    - 値の 1 文字ずつに、表示や URL で同じ文字になる書き方を許す。許すのは、文字そのもの（英字の大小は区別しない）・記号の前に `\` を置いたエスケープ・数値の文字参照（10 進と 16 進。先頭の 0 の数は問わない）・名前の文字参照（標準ライブラリの `html.entities.html5` から引く）・UTF-8 のバイト列のパーセントエンコード（日本語などは 1 文字が複数の `%XX` になる）である
    - 値の文字の間には、表示では前後の文字がつながる書式と、表示されない HTML のコメントが挟まってもよい。書式は、強調・取り消し線・コードの記号（`*`・`~`・`` ` ``）と、文字を飾る HTML のタグ（`<b>`・`<em>`・`<span>`・`<a>` など）である。`<br>`・`<p>` のように改行や段落になるタグは含めない。タグとコメントの形は、markdown-it-py の `markdown_it.common.html_re` の `open_tag`・`close_tag`・`comment` の式で読む（空のコメント `<!---->`・`<!-->` と、引用符の中に `>` を含む属性も読める）
    - 値の文字の間は、式のグループで取る。値そのものに `~` などが含まれる（`https://dev.example.test/~team`）とき、その文字を値の一部として読むか、挟まった書式として読むかを式が決めるためである。書式の記号は 1 文字ずつ数え、同じ記号の並びを何通りにも分けて試さない。分け方を何通りも試すと、`*` が長く続いた後に値と合わない文字が来たときに値を探す時間が指数的に増えるためである
    - 値の文字の間の書式の並びは、後戻りせずに読み切る（Python の `re` の `*+`）。後戻りを許すと、値に `~` があり、同じ `~` が長く続く文で、値の `~` と書式の `~` の境目を何通りも試し直す。時間は並びの長さの 2 乗に比例する。チルダを含む URL を伏せる設定での実測（PR 5677 のレビュー）では、記号を 800 個から 1,600 個に増やすと、1 回の伏せ字が約 27 ミリ秒から約 102 ミリ秒に増えた。読み切っても値の文字を取り込まないように、次の値の文字と同じ記号（`*`・`~`・`` ` ``）と、次の値の文字が `<` ならタグとコメントを、その並びから外す。値の `~` は記号の並びの最初の `~` で読み、残りの `~` は次の文字の前の並びが書式として取る
    - これで、値を探す時間は文の長さに比例する。伏せる値が無い文でも、値の途中まで一致した箇所で記号の並びを 1 回しか読まない。`dev.example.test/~team` を伏せる設定で、`dev.example.test/` の後に `~` が 2 万個続く文（値と合う文と合わない文の両方）でも、1 回の伏せ字は約 1 ミリ秒だった（2026-12-11 に手元で測った）
    - 閉じられないコメントの開きとタグの `<` は、値を探す前に同じ長さの別の文字に替えた写しで読む（位置は元と同じなので、伏せる範囲は元の文字列に戻せる）。markdown-it-py の `html_inline` と同じく、閉じ記号（`-->`・`>`）の最後の位置を文ごとに 1 回だけ求め、それより後ろの開きを除く。除かないと、開きのたびに式が末尾まで読み、時間が開きの数の 2 乗に比例する。`dev<!-- ` を 2 万回並べた文でも約 24 ミリ秒だった
      - 替えた文字は、書式を探す分岐だけから外す。値の文字としては元の `<`・`!` と同じに読む（替えた後の文字も、値の `<`・`!` の書き方の 1 つとして許す）。替えた文字を値の文字として読まないと、`qa<blue` のように値そのものに `<` や `!` を含む値が、閉じる `>` の無い文で伏せられなくなる。替えた後の文字は制御文字（NUL など）で、元の文にその文字があるときだけ多く伏せる
    - 挟まった書式は伏せた後も残す。開く書式は「［定義の値］」の前、閉じる書式とコメントは後ろに置く（`**dev**.example.test` は `**［定義の値］**`）。どちらの側かは次のように決める
      - タグは `</` で始まらなければ開く側
      - バッククォートは、markdown-it-py の `backtick` の規則で文の前から実際の対を求め、インラインコードを開く並びだけを開く側とする（`item`part`42` は `` `［定義の値］` ``）
    - 動かした書式が、隣り合う元の文やほかの書式と同じ記号で接するときは、間に空白を 1 つ置く。同じ記号が並ぶと 1 つの区切りにつながり、伏せる範囲の外の表示が変わるためである。たとえば `` item`part`42`x` `` を空白なしでつなぐと `` `［定義の値］``x` `` になり、markdown-it-py は `x` を独立したインラインコードとして表示しない。空白を置くと `` `［定義の値］` `x` `` になり、`x` は元どおりインラインコードとして表示される
      - `*`・`~` は、markdown-it-py の `StateInline.scanDelims`（CommonMark の左右の条件。Unicode の句読点と空白も見る）で、開けて閉じられないときだけ開く側とする
    - 残すタグは、タグの名前と属性の名前を変えず、属性の値（`href` など）だけを同じ式で伏せる。属性の名前を書き換えるとタグが壊れるためである。ただし、伏せる値を含む属性の名前（`dev.example.test` を伏せる設定での `<b dev.example.test>` など）は、そのまま残すと投稿の原文から値が読めるので、属性ごと除く。タグの名前が伏せる値に当たるときは、タグごと除く。コメントは中を同じ式で伏せる
  - 前後の区切り: 文字どおり・Markdown・URL のどれか 1 つの読み方で区切りになれば、区切りとみなす。漏らすより多く伏せる側に倒すためである
    - 前は、直前の文字が英数字・`-`・`_` でないとき、英数字・`-`・`_` でない文字のパーセントエンコード（クエリに埋め込んだ URL の `%2F` など）の直後、強調を開ける `_` の並び（前が英数字・`-` でない 3 つまでの `_`）の直後
    - 後ろは、直後の文字が英数字・`-`・`_` でないとき（`\`・`&`・`%` で始まる書き換えもこれに当たる。コードの中の `\_logs` の `\` は区切りとして表示されるため）と、強調を閉じる `_` の並びの直後が英数字・`-` でないとき
    - 文字参照で書いた英数字（`sample_role&#120;`）が直後に続く場合も区切りとみなして伏せる。コードの中では `&` が区切りとして表示されるためである
  - 伏せすぎ: コードブロックとインラインコードの中の `sample&#95;role`、HTML の本文の `sample\_role` のように、表示では値にならない書き方も伏せる。値がホスト名かアカウント名かは定義から分からないため、漏らすより多く伏せる側に倒す
  - 速さ: 一致の始まりになれる文字（値の先頭の文字と `\`・`&`・`%`）を先読みで先に確かめ、その位置でだけ区切りの後読みと値の一致を確かめる。値 5 件・クエリ付きのリンク 35 件を含む 3,409 文字の報告で、作った関数で伏せる 1 回の中央値は約 0.16 ミリ秒だった（2026-12-11 に手元で `timeit` で 200 回 × 15 組を測った）
  - 式の保持: 組み立てた式は、`masker` が返した関数が持つ。呼び出し元がその関数を手放せば式も捨てられる。式を作るときに Python の `re` の標準のキャッシュにも入り、CPython 3.13 では最大 512 個を保持して上限を超えると古い式から捨てる。NDF は独自のキャッシュを持たない
    - 式には値が含まれる。ただし、同じプロセスは読んだ定義（`Definition`）として同じ値をすでに持っているので、保持する範囲は広がらない
    - 1 文字ごとの書き方の式は `functools.cache` で使い回す。この式は文字の種類だけで決まり、値そのものは含まない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `scope_section` | 見出しが無い | 共通原則の改訂で見出しを変えた | 本文の走査 | `ValueError` を呼び出し元へ返す | 呼び出し元の工程が `stopped`。テストが先に落ちる | 共通原則か見出しの文字を直して打ち直す |
| `problems_of` | 読めない・形に合わない | 人の書き誤り | `json.loads`・`contracts.schema_errors`・名前の数え上げ | 理由の一覧を返す（例外にしない） | — | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Definition` | 型（`NamedTuple`: `state`・`environments`・`base`・`commit`・`problems`・`cause`・`salvaged`） | `environments_decide.py` | — |
| `UnreadableCause` | 列挙（`query_failed`・`settings_broken`・`base_missing`・`definition_invalid`）。`Definition.cause` の値で、`unreadable` のときだけ置き、ほかの状態では None | `environments_decide.py` | — |
| `Environment` | 型（`name`・`stage`・`targets`・`private`・`ended`） | `environments_decide.py` | — |
| `DEFINED`・`ABSENT`・`UNREADABLE` | 定数 | `environments_decide.py` | `"defined"`・`"absent"`・`"unreadable"` |
| `SCOPE_HEADING` | 定数 | `environments_decide.py` | `"C1〜C4 の当たる範囲"` |
| `MASKED` | 定数 | `environments_decide.py` | `"［定義の値］"` |
| 定義のファイルのパス | 定数 | `core/production_merge.py` の `ENVIRONMENTS_FILE` | `.ndf/environments.json`（`ndf_settings_dir` から組む） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `problems_of` | `contracts.schema_errors` | `grep -rn "def schema_errors" src/ndf` | 使う（スキーマの検証） |
| `scope_section` | `progress/gate/checks.py` の `sections` | 読んだ | 使えない（`##`〜`######` を同じ階層として切るため、`###` の下の `####` で切れる）。見出しの階層を見て切る走査を書く |
| `block` | `crossrefactor/prompt_decide.mvv_text` | 読んだ | 使えない（MVV のパスを渡す文で、定義の中身を持たない） |
| `mask_private` | `adapters/run_log.redact`・`adapters/secret_lines.redact` | `grep -rn "def redact" src/ndf` | 使えない（環境変数の秘密と既知のトークンの形を探す。定義の値を探さない）。呼び出し元で `run_log.redact` の後に重ねる |
| `active_names`・`basis_of`・`private_values`・`mask_values`・`unchanged`・`definition_of` | — | `grep -rn "ended\|unreleased" src/ndf` | 該当なし |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `definition_of` | 開発環境と公開前の本番の 2 件で `defined` | `unreleased` が空の配列で `defined`・有効 0 件 | None で `absent`。壊れた JSON・欄の欠け・知らない欄・`private` の欠け・名前の重なりで `unreadable` |
| `mask_values` | `defined` では `private` の値、`absent` では空の並び | 形に合わない定義でも、値を漏れなく取り出せれば値の並び。値が 1 つも無ければ空の並び。欄が重なっていれば両方の値 | JSON として読めない・`unreleased` か `private` が配列でない・知らない欄がある・照会の失敗で None |
| `active_names`・`basis_of` | `ended` の無い名前だけが有効 | すべて `ended` で有効 0 件 | `absent`・`unreadable` で空 |
| `block` | 有効な環境と対象が番号つきで載り、`ended` の環境は外れた記録だけが載る | 定義が同じでコミットだけが違えば同じ文 | `absent`・`unreadable` で「すべて当たる」の行が載り、環境の箇条が無い |
| `scope_section` | 実物の共通原則から次の `###` の前まで切れる | 下に `####` があっても切れない | 見出しが無ければ `ValueError` |
| `masker`・`mask_private` | `dev.example.test` が `api.dev.example.test` の中でも置き換わり、ほかの文は残る | 値が `dev` でも `devDependencies` は残る。長い値と短い値が重なっても長い値で置き換わる | 値が空の並びで文が変わらない |
| `unchanged` | 名前と記述が同じで有効なら真 | 並べ替えで同じ番号が別の環境になれば偽 | `ended` が付いた・対象が減った・`after` が `unreadable` で偽 |

## 定義の取得（`environments.py`）と参照コマンド（`records/cli.py`）

満たす決定: 決定 6、受け入れ条件 4・6・7、I3

分け方の理由: 起点の決め方と照会の選択式は、`release_config` の `start_selections`・`start_facts_of` を使う。`ndf ci merge` と同じ読み方にするためである（設計書の「開発の起点の決め方」）。このモジュールは照会を打つことと、結果を `Definition` へ渡すことだけを持つ。

公開する関数の名前: 起点の名前を決める関数は `production_merge.start_branch_of`、定義を読み直す関数は `environments.recheck_definitions` とする。設計の承認の時点の実装計画は、この 2 つを `start_of`・`environments.recheck` と書いていた。ほかのモジュールに同じ名前の関数があり、重複の検査（`copy-dup`）に掛かるため、実装で改めた。後のタスクの担当に渡る作業内容は、承認の時点の実装計画から写すので、前の名前のままのことがある（Task 22 の `environments.recheck` など）。そのときも、この文書の名前で呼ぶ。`plan.units.json` と、そこから作る実装計画の表の `start_of` は、変えると承認した分け方との比較で実装が止まるため、前の名前のまま残す。コマンドの `ndf records environments recheck` は改めていない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `current` | `environments.py` | 新設 | `(hub: GitHub) -> Definition` | 既定ブランチの設定から起点を決め、起点の定義を読む |
| `recheck_definitions` | `environments.py` | 新設 | `(hub: GitHub, before: Definition, commits: Sequence[str] = ()) -> tuple[Optional[Definition], dict[str, Definition]]` | cross-review の終わりの確かめと、保留した投稿を公開する前の確かめ（下の「保留した投稿の公開」）。今の起点の定義と、`commits` のコミットの定義を読む。読めなければ 1 つ目が None |
| `check_file` | `environments.py` | 新設 | `(path: Path) -> Optional[list[str]]` | 手元のファイルの形を確かめる。無ければ None |
| `pending` | `environments.py` | 新設 | `(hub: GitHub, root: Path, environment: str, wait: bool) -> Pending` | 環境を公開する前に、受理した判定のまま動いている処理を集め、`wait` なら終わるまで待つ（下の箇条）。`Pending` は `ci`（GitHub Actions の実行の URL と状態）・`local`（手元の NDF の実行の種類と PR の番号）・`unverifiable`（NDF が確かめられない処理と、その理由）の 3 つの並び |
| `_environments_current`・`_environments_check` | `records/cli.py` | 新設 | `(args: argparse.Namespace, root: Path) -> dict[str, Any]` | 上の 2 つを打ち、結果 JSON を組む |
| `_environments_pending` | `records/cli.py` | 新設 | `(args: argparse.Namespace, root: Path) -> dict[str, Any]` | `pending` を打ち、`outputs.pending` に 3 つの並びを置く。いつも `ok` |
| `_environments_recheck` | `records/cli.py` | 新設 | `(args: argparse.Namespace, root: Path) -> dict[str, Any]` | cross-refactoring の項目の担当が、承認が必要な操作の直前に打つ。`--commit` のコミットの定義と今の起点の定義を `recheck_definitions` の 1 回の照会で読み、`unchanged(受理したときの定義, 今の定義, --environment, --target)` を返す |

- `current`
  - 事後条件: 例外を投げない。手順は次のとおり
    1. `hub.aliased(release_config.start_selections())` を 1 回打つ。既定ブランチの名前・先頭のコミット・その `.ndf/project.json` の本文・`.ndf/environments.json` の本文を読む
    2. `production_merge.start_branch_of` で起点の名前を決める
    3. 起点が既定ブランチと同じなら、1 の定義を `definition_of` に渡す。違えば `release_config.branch_env_selection(起点)` で起点の先頭と定義をもう 1 回読む
  - 副作用: GraphQL の照会 1 回（起点が既定と違えば 2 回）。git は起動しない
- `recheck_definitions`
  - 事後条件: 照会は 1 回で、既定ブランチの名前と `project.json`、`before.base` の先頭と定義、`commits` の各コミットの定義を同じ照会で読む。決め直した起点が `before.base` と同じなら、その定義を使う。違うときだけ、新しい起点の定義を読む照会が 1 回増える（設計書の「cross-review と cross-refactoring」の案 A）
  - `commits` は、前の実行で受け入れた判定の記録が持つコミットで、`before.commit` と違うものだけを渡す。再開した実行でも、受け入れたときの定義と比べるため
- `_environments_current`
  - 事後条件: いつも `ok`。`outputs.environments` に `state`・`base`・`commit`・`names`（`active_names` を並べたもの）・`block` を置く。`unreadable` なら `warnings` に理由を置く
  - GitHub への読み口は、作業場所の `origin` のリポジトリで作る（`ndf ci` の `--repo` を省いたときと同じ）
- `pending`
  - 目的: 環境を公開する前に、受理した当たらない判定のまま始まった処理が残っていないかを、利用者に調べさせずに NDF が集め、終わるまで待つ。利用者は、NDF が確かめられないものだけを読めばよい（Value 1「ワークフロー上の課題（再起動・告知・確認）で、利用者に操作を求めない」、Value 3「判断の要らない手順は仕組みが進める」）
  - 入力: `--environment <名前>`（公開する環境の名前。出力には載せない）と `--wait`（付ければ、下の待ちまで行う）
  - 集めるもの（初めの 1 回）
    - `ci`: 作業場所の `origin` のリポジトリの GitHub Actions の実行のうち、終わっていないもの。状態ごとに分けて読むと、読む間に状態が移った実行を取りこぼす。そのため、状態で絞らずに作成日時の新しい順で一覧を読み（`created` に、GitHub Actions の 1 回の実行の上限である 35 日前からの範囲を付ける）、終わっていない（`status` が `completed` でない）ものを手元で絞る。ページは総件数（`total_count`）まで読む。読むページの数の上限は設定 `environments.pending.max-pages` で決め、上限に達したときと途中のページを読めなかったときは、一覧が欠けているとして `unverifiable` に「GitHub Actions の実行を全件読めなかった」と載せる。どの実行がその環境に届くかは、ワークフローの中身を読まないと分からず、NDF は読めない。そのため、終わっていない実行はすべて待つ（Value 5 の並べて進めることより、承認を省かないことを先にする）
    - `local`: この手元で動いている（実行のロックを持つ）cross-refactoring と cross-review の実行のうち、受け入れた当たらない判定が公開する環境を指すもの。判定は環境を番号と受理したときのコミット（`exempted_commit`）で持つので、そのコミットの定義の番号の名前と `--environment` を比べる。コミットの定義は、違うコミットをまとめて 1 回の GraphQL の照会で読む（`recheck_definitions` と同じ読み方）。別の環境だけを指す実行は待たない
    - `unverifiable`: NDF が仕組みで確かめられない処理だけを、理由と一緒に載せる。使っていない経路は載せない
      - GitHub Actions 以外の CI: 起点のブランチに、ほかの CI の設定のファイル（`.circleci/config.yml`・`.gitlab-ci.yml`・`Jenkinsfile`・`azure-pipelines.yml`・`bitbucket-pipelines.yml`・`.buildkite/`）があるときだけ載せる。ファイルの有無は、`local` の定義と同じ照会で読む
      - ほかのマシンで動く NDF の実行: 開いている PR のうち、NDF の記録のコメント（cross-refactoring の計画のコメントと cross-review の記録のコメント）が受け入れた当たらない判定を載せていて、この手元の実行に無いものだけを、PR の URL と一緒に載せる。開いている PR が照会の 1 ページに収まらないときは、「ほかのマシンの実行を全件読めなかった」と載せる
  - 待ち（`--wait`）: 初めに見つけた実行だけを追う。初めの一覧より後に作られた実行は、1 の `ended` を起点へ入れた後に push されたもので、NDF は push の前に判定を確かめ直すので追わない
    - GitHub Actions の実行は、まだ終わっていないものを 1 件ずつ読み直す（`GET /repos/{owner}/{repo}/actions/runs/{id}`）。手元の実行は、ロックが外れたかを読む
    - 読み直す間隔と、待つ時間の上限は、設定 `environments.pending.poll` と `environments.pending.timeout` で決める
    - 終わり方は 3 つ。すべて終わったら `ok` で `ci` と `local` が空。上限の時間に達したら `ok` で、残った実行を並べ、`timed_out` を真にする。読み直しが続けて失敗したら（回数は設定 `environments.pending.retries`）、`ok` で、読めなかった実行を `unverifiable` に「GitHub から読めなかった」と載せる
    - 公開の準備をする AI は、`--wait` を付けた起動を背景で打ち、終わりの通知で戻る。結果の読み方は終わり方で決まっており、AI が再照会の時期や失敗の扱いを決めることは無い
  - 副作用（照会の回数）: 初めの 1 回は、GitHub Actions の一覧のページの数（100 件ごとに 1 回）と、定義とほかの CI の設定のファイルと開いている PR をまとめて読む GraphQL の 1 回。待ちの間は、読み直す間隔ごとに、終わっていない実行の数だけ REST を 1 回ずつ。git は起動しない
  - 照会の組み方の比較（Value 2「費用が増える仕組みを足すときは、その理由と代わりの案が示される」）

| 案 | 初めの照会 | 待ちの間の照会 | 取りこぼし |
| --- | --- | --- | --- |
| A: 状態ごとに一覧を読む（5 つの状態）。待ちの間も毎回読み直す | 5 回（1 ページに収まるとき） | 間隔ごとに 5 回 | 読む間に状態が移った実行を取りこぼす。ページを読まなければ欠ける |
| B: 状態で絞らずに一覧を読み、待ちの間は見つけた実行だけを読み直す（この設計） | ページの数（ふつう 1〜数回）＋ GraphQL 1 回 | 間隔ごとに、終わっていない実行の数 | 状態の移りで取りこぼさない。欠けたら `unverifiable` に載る |
| C: 最初に見つけた 1 件の終わりだけを待つ | B と同じ | 間隔ごとに 1 回 | ほかの実行の終わりを確かめられない |

    - B を採った。A は取りこぼしがあり、待ちの間の照会も多い。C は照会が最も少ないが、残りの実行を見ないので、公開の後に古い判定の CI が動き得る
- `_environments_recheck`
  - 事後条件: いつも `ok`。`outputs.environments` に `unchanged`（真か偽）と、今の定義の `state`・`base`・`commit` を置く。環境の名前と対象の記述は比べるだけで出さない。照会できない・`--commit` の定義が戻らない・どちらかが `unreadable` なら `unchanged` は偽で、`warnings` に理由を置く。呼び出し側は偽を「操作しない」として扱う
  - 副作用: GraphQL の照会 1 回（起点が替わっていれば 2 回）。git は起動しない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `current` | 照会の失敗 | ネットワーク・認証・上限 | `GitHubError` | `unreadable`（`cause: query_failed`）を返す（有効 0 件、理由は `problems`）。手元の参照で代えない | `ok`・`state: unreadable`・警告。終了コード 0 | 打ち直せる |
| `current` | 既定ブランチの `project.json` が読めない | 壊れた JSON・`branch_strategy` か `branches` が object でない（明示された `null` を含む）・`branches.base` が空か文字列でない | `start_branch_of` が None | `unreadable`（`cause: settings_broken`）を返す | 同上 | 設定を直す PR の後に打ち直す |
| `current` | 起点のブランチが無い | 起点をまだ作っていない | 応答の `ref` が null | `unreadable`（`cause: base_missing`）を返す | 同上 | ブランチを作った後に打ち直す |
| `recheck_definitions` | 照会の失敗 | 同上 | `GitHubError` | 1 つ目を None で返す。呼び出し元が受け入れた判定をすべて人へ戻す | — | — |
| `check_file` | 形に合わない | 書き誤り | `problems_of` | 理由を返す | `stopped`（種類 `invalid`）、欄と理由。終了コード 1 | ファイルを直して打ち直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `current`・`recheck_definitions` | `GitHub.aliased`、`domains/records/issues_destination.py` の `defaultBranchRef { target { ... on Commit { file(path:) } } }` | `grep -rn "defaultBranchRef" src/ndf` | 使う（同じ形の選択式を `release_config` に置く） |
| `current` | `mvv.current`（ベースの MVV の読み取り） | 読んだ | 使えない（git の取得で MVV の承認の記録と突き合わせる読み取り。決定 6 は GitHub の照会で読む） |
| `check_file` | `environments_decide.problems_of` | 同じ設計 | 使う |
| `_environments_current`・`_environments_check` | `records/cli.py` の `_glossary_render` などの登録の形 | 読んだ | 同じ形で登録する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `current` | 既定ブランチの `branches.base` が指すブランチの定義が効く | 起点が既定と同じなら照会は 1 回。起点にファイルが無く `absent` | 作業場所の定義・`branches.base`・手元の `refs/remotes/<remote>/HEAD` を書き換えても結果が変わらない（条件 7）。照会の失敗・壊れた設定・起点のブランチが無い・形に合わない定義で `unreadable` になり、`cause` がそれぞれ `query_failed`・`settings_broken`・`base_missing`・`definition_invalid` になる |
| `current` | 定義を消したコミットを読むと有効 0 件で、`block` が変わる（条件 6） | 定義に触れないコミットが起点に増えると、`commit` は変わり `block` は変わらない | — |
| `recheck_definitions` | 起点が同じなら照会 1 回で今の定義を返す | 起点が替わったら照会 2 回 | 照会の失敗で None |
| `_environments_check` | 形に合えば `ok` | ファイルが無ければ `ok` | 欄の欠け・知らない欄・名前の重なりで `stopped` |
| `pending` | 終わっていない GitHub Actions の実行と、公開する環境を指す判定を持つ手元の実行が並ぶ。`--wait` では、追った実行がすべて終わると空で返る | 一覧を読む間に `queued` から `in_progress` へ移った実行も載る。総件数が 100 件を超えると次のページも読む | 別の環境だけを指す手元の実行、判定を持たない手元の実行、終わった実行は載らない。ほかの CI の設定のファイルが無く、判定を載せた開いている PR も無ければ `unverifiable` は空。ページの上限に達した・途中のページを読めない・読み直しが続けて失敗すると `unverifiable` に載る。上限の時間に達すると `timed_out` が真 |
| `_environments_recheck` | 受理したコミットと今で同じ番号の環境と対象が同じなら `unchanged` が真 | `--commit` が今の定義のコミットと同じでも照会は 1 回 | 同じ番号の対象が差し替わった・`ended` が付いた・照会の失敗で偽。名前と記述が出力に無い |

## MVV 判定（`mvv_material_decide.py`・`mvv_gate.py`・`mvv_decide.py`）

満たす決定: 決定 6・7・8・9、受け入れ条件 8・9・13・14、I4・I5

分け方の理由: 判定役の回答は、`ask` がスキーマで確かめた後、記録へ書く前に残す形へ置き換える。置き換えを `judge_with` の中に置けば、記録の行を書く `mvv.mvv_validate_sprint` に手を入れずに、環境の名前が記録へ出ない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `SYSTEM` | `mvv_material_decide.py` | 変更 | 定数 | 「C1〜C4 は当たる範囲を当ててから `boundary` へ書く」「当たらないと決めたものは `exempted` へ書く」を足し、出力の JSON の形に `exempted` を足す |
| `prompt` | `mvv_material_decide.py` | 変更 | `(redlines: Mapping[str, str], scope: str, materials: Mapping[str, str]) -> str` | レッドラインの一覧の直後にブロック `scope` を置く |
| `judge_with` | `mvv_gate.py` | 変更 | `(ask: Ask, basis: ExemptBasis, before_retry: Optional[Callable[[], None]] = None) -> mvv.Judge` | 回答の `exempted` を `checks.judge_exemptions(raw, basis)` で残す形へ置き換え、`exempted_commit` に `basis.commit` を添えて返す |
| `_judge_inputs` | `mvv_gate.py` | 変更 | `(gate_name: str, number: int, project: str, body: Optional[str], rows: list[dict[str, Any]], scope: str) -> dict[str, str]` | 材料に `scope` を渡す |
| `_target` | `mvv_gate.py` | 変更 | `(hub: GitHub, pull: Pull, paths: Sequence[str]) -> _Targeted` | 今の照会に `release_config.start_selections` と `definition_selections` を載せ、承認の対象・表の番号・読めなかった要求・定義・`DefinitionMerge` を返す |
| `_judge_pull` | `mvv_gate.py` | 変更 | 変えない | `_target` を判定の前に打つ。定義からブロックと `basis_of` を作り、材料・`judge_with`・`MvvFacts.exempt_basis` へ渡す |
| `_bound` | `mvv_gate.py` | 変更 | `(j, rows, outcome, reviewed=None, targeted: Optional[_Targeted] = None) -> dict[str, Any]` | 判定の前に読んだ `targeted` を使い、照会を打ち直さない。`definition.touches` が真なら `checks.definition_refusal` の理由で省かない |
| `_recorded` | `mvv_gate.py` | 変更 | 変えない | `checks.note` へ残す形の当たらない判定と、リポジトリの名前を渡す |
| `VERDICT_DETAILS` | `mvv_decide.py` | 変更 | 定数 | `exempted`・`exempted_commit` を足し、記録の行と再利用の行へ写す |

- `_target` を判定の前へ移すのは、定義を読む照会を増やさないためである。これまで `_target` は省く判定でだけ打っていた。判定の前へ移すと、省く判定では照会が増えず、省かない判定では 1 回増える。起点が既定と違えば、どちらも 1 回増える（設計書の「非機能の実現方式」の経路の表）
- `_Targeted` は `_target` の戻り値の型である（`NamedTuple`: `target`・`numbers`・`unread`・`definition: Definition`・`merge: DefinitionMerge`）。4 つ以上の値をタプルで返すと呼び出し元が位置で取り違えるため、名前で取る
- `_judge_pull`
  - 事後条件: 出力（文脈のキー `mvv_gate`）に `environments: {"state": …, "commit": …}` を置く。名前・`targets`・理由は置かない
- `_target`
  - 副作用: これまでの 1 回の照会に選択を載せる。マージ先と head の定義の値が違うときだけ、分岐点の読み取りで 2 回増える（`definition_merge`）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_judge_pull` | `_target` の照会の失敗 | GitHub | `GitHubError` | 定義を `unreadable` として判定を続け、承認の対象が無いので省かない。これまでは省く判定のときだけ照会し、失敗は `GitHubError` で止まった | 省かない理由「承認の対象を読めない」 | 次の判定で読み直す |
| `_judge_pull` | 定義を読めない | 起点の設定が壊れている・起点が無い | `definition.state` | ブロックは「読めない」を書き、`basis` は環境 0 件にする | 判定は打つ。当たらない判定はどれも定義に合わず、省かない | 次の判定で読み直す |
| `_bound` | PR が定義を変えるかを決める値を読めない | 分岐点・起点のブランチを読めない | `merge.reasons` | `touches` を真として扱う | 省かない理由「定義を変えるかを確かめられない」 | 打ち直せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `prompt` | 一覧の後ろにブロックが載る（条件 9） | 定義が無いとき「定義が無い」が載る | 読めないとき「定義を読めない」が載る |
| `judge_with` | 定義に合う回答が残す形（環境は番号）で返る | 空の配列はそのまま | 環境の名前に未公開のホスト名を入れた定義でも、返る値に名前が無い（条件 14） |
| `_bound` | 定義を変えない PR は今までどおり省ける | head が古いだけの PR と、起点で承認済みの定義を本番へ運ぶ PR は省ける | 定義のファイルを足す・変える・消す・名前を変える PR と、定義の内容が変わる起点の指定の変更は、判定が `follow` でも省かない（条件 8） |
| `VERDICT_DETAILS` | `exempted` と `exempted_commit` が記録の行と再利用の行に写る | 空の配列も写る | — |

## 承認ゲートの機械の検査と表示（`checks.py`・`model.py`・`asking.py`）

満たす決定: 決定 7・8、受け入れ条件 8・13・14・15、I4・I5

分け方の理由: 突き合わせと残す形への置き換えを 1 つの関数 `judge_exemptions` にする。突き合わせた結果と残す形を別の関数で作ると、合うと判定した値と残した値が食い違い得るためである。文に組む関数 `exempt_lines` も 1 つにし、どの出力先にも同じ形で載せる（設計書の「当たらない判定の開示」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `EXEMPT_ITEM` | `model.py` | 新設 | 定数（`re.compile(r"C[1-4]")`） | 番号の形 |
| `EXEMPT_OPERATIONS` | `model.py` | 新設 | 定数（`{"C1": ("secret_use",), "C2": ("authz_change",), "C3": ("data_change", "data_move"), "C4": ("delete",)}`） | `item` と `operation` の組の唯一の定義 |
| `EXEMPT_MATCHED_BY`・`EXEMPT_RESTORE` | `model.py` | 新設 | 定数（`("config_file", "host", "resource_name")`・`("rerun", "regenerate", "refetch", "reissue")`） | 確かめ方と戻し方の値 |
| `ExemptView` | `model.py` | 新設 | 型（`groups: tuple[ExemptGroup, ...]`）と `of(rows: Iterable[tuple[str, Mapping[str, Any]]]) -> ExemptView`（コミットと行の組を、最初に出た順にコミットごとへまとめる） | 当たらない判定の一覧。行はそれぞれ、受理したときの定義を読んだコミットのまとまりに入る |
| `ExemptGroup` | `model.py` | 新設 | 型（`commit: str`・`rows: tuple[dict[str, Any], ...]`） | 1 つのコミットの定義で受理した、残す形の行 |
| `exempt_text` | `model.py` | 新設 | `(row: Mapping[str, Any]) -> str` | 1 件を「当たらない判定: C4・環境 0・対象 1・`delete`・`host`・`regenerate`」の文にする。合わないものは「当たらない判定（C4）: 定義に合わない」 |
| `exempt_lines` | `model.py` | 新設 | `(view: ExemptView, repo: str) -> list[str]` | 見出し「当たらない判定」の下に、まとまりごとに定義へのリンク（`https://github.com/<repo>/blob/<commit>/.ndf/environments.json`）と、そのまとまりの `exempt_text` の箇条を組む。環境と対象の番号は、そのリンクの定義の中の番号として読める。一覧が空なら空のリスト |
| `ExemptEnv`・`ExemptBasis` | `checks.py` | 新設 | 型（`ExemptEnv`: `name`・`targets: int`・`active: bool`。`ExemptBasis`: `commit: str`・`environments: tuple[ExemptEnv, ...]`） | 突き合わせに使う定義の値 |
| `judge_exemptions` | `checks.py` | 新設 | `(raw: object, basis: Optional[ExemptBasis]) -> list[dict[str, Any]]` | 受け付ける条件で突き合わせ、残す形の要素を並べる。MVV 判定・cross-review・cross-refactoring が使う唯一の突き合わせ |
| `check_exempted` | `checks.py` | 新設 | `(f: MvvFacts, verdict: Any) -> Optional[str]` | 合わない要素があれば省かない理由を返す。理由には件数と、形に合う番号だけを書く |
| `definition_refusal` | `checks.py` | 新設 | `(merge: release_config.DefinitionMerge) -> Optional[str]` | `touches` が真なら省かない理由を返す |
| `MvvFacts` | `checks.py` | 変更 | 欄 `exempt_basis: Optional[ExemptBasis] = None` を足す | 突き合わせの値を検査へ渡す。None は定義が無いか読めない |
| `well_formed` | `checks.py` | 変更 | 変えない | `exempted` が配列であることを求める。要素の形は `judge_exemptions` が見る |
| `may_skip` | `checks.py` | 変更 | 変えない | `boundary` の検査の後に `check_exempted` を通す |
| `note` | `checks.py` | 変更 | `(gate, verdict, why, holds=None, head=None, exempted: Optional[ExemptView] = None, repo: str = "") -> str` | PR の判定のコメントに `exempt_lines` を載せる |
| `_verdict_lines` | `asking.py` | 変更 | 変えない | 承認資料に `exempt_lines` を載せる |

- `judge_exemptions`
  - 事後条件: 元の値を書き換えない。`raw` の要素ごとに、次の 2 つの形のどちらかを 1 件ずつ返す。配列でない `raw` は、合わない要素 1 件として返す。空の配列だけが 0 件になる
    - 合う要素: `{"item", "environment": <番号>, "target", "operation", "matched_by", "restore", "matched": true}`。`environment` は `basis.environments` の中で名前が一致し有効な環境の番号
    - 合わない要素: `{"item": <C1〜C4 の形なら番号、ほかは "">, "matched": false}`。ほかの値は捨てる
  - 受け付ける条件は設計書の「当たらない判定の開示」の表のとおり。知らない欄を持つ要素は合わない
  - `basis` が None なら、すべて合わない（定義の無いプロジェクト）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `well_formed` | `exempted` が無い・配列でない | 判定役の回答の誤り・古い記録の再利用 | 形の確かめ | 承認ゲートを省かない | 省かない理由「MVV 判定の応答がコントラクトの形でない」 | 次の判定で打ち直す |
| `check_exempted` | 定義に合わない | 判定役の思い込み・定義が無い | `judge_exemptions` の `matched` | 承認ゲートを省かない（I5） | 省かない理由に件数と番号 | 定義を直すか、人が承認する |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `judge_exemptions`・`check_exempted` | `checks.check_boundary`・`checks.well_formed` | 読んだ | 使えない（パスと配列の形だけを見る）。同じモジュールに並べる |
| `definition_refusal` | `checks.check_mvv_decl` | 読んだ | 使えない（変えたファイルのパスで決める。I4 はマージの確かめと同じ関数で決める） |
| `EXEMPT_ITEM` | `model._SHARED_BASIS` | 読んだ | 使えない（番号の範囲が 1〜999 で、C5〜C8 も通す） |
| `exempt_lines` | `model.mvv_stored_view` の伏せ方 | 読んだ | 使わない。残す形は決まった値と番号だけなので、伏せる処理が要らない（設計書の「当たらない判定の開示」） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `judge_exemptions` | 6 つの欄が条件を満たせば、環境が番号の要素になる | 空の配列で 0 件。`target` が対象の数 − 1 で合う | `C5`・`P1`・有効でない名前・`ended` の名前・範囲外の `target`・組の合わない `operation`・決まった値でない `matched_by` と `restore`・知らない欄・`basis` が None・配列でない値で、合わない要素になる（I5）。どの場合も、入れた値（秘密に見える値・未公開のホスト名）が返り値に無い |
| `may_skip` | `exempted` が空で `follow`・`boundary` 空なら省ける（条件 15） | — | `boundary` に C 番号があれば省かない（条件 13）。合わない要素で省かない |
| `exempt_lines` | 合う要素が 6 つの値とリンクで載る（条件 14） | 空なら見出しを出さない。2 つのコミットで受理した行は、コミットごとのリンクの下に分かれて載る | 合わない要素は番号と「定義に合わない」だけ |
| `ExemptView.of` | 同じコミットの行は 1 つのまとまりになる | 行が 0 件なら `groups` が空 | — |

## 定義を変えるマージかの判定（`production_merge.py`・`release_config.py`）

満たす決定: 決定 12・13・14・16、受け入れ条件 7・8、I4・I6

分け方の理由: 判定の規則（`pr_touches`・`start_branch_of`・`production_of`）は通信の無い純粋な関数にして `production_merge` に置く。hook が同じ定数を読むため、このモジュールは標準ライブラリだけに依る。照会と応答の読み取りは `release_config` に置き、`read_pair` の 1 回の照会に載せる（決定 14）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `start_branch_of` | `production_merge.py` | 新設 | `(text: Optional[str], default: str) -> Optional[str]` | 既定ブランチの設定の本文から起点の名前を決める |
| `production_of` | `production_merge.py` | 新設 | `(text: Optional[str]) -> Optional[str]` | 同じ本文の `branch_strategy.branches.production`。ファイルか欄が無ければ None |
| `pr_touches` | `production_merge.py` | 新設 | `(tip: object, head: object, fork: Callable[[], object]) -> bool` | 設計書の「PR が変える」の 3 つの順の判定。`fork` は値が違うときだけ呼ぶ |
| `StartFacts` | `release_config.py` | 新設 | 型（`default: str`・`tip: str`・`project: Optional[str]`・`env_oid: Optional[str]`・`env_text: Optional[str]`） | 既定ブランチの名前・先頭・設定の本文・定義 |
| `start_selections` | `release_config.py` | 新設 | `() -> dict[str, str]` | `defaultBranchRef` の名前・先頭・`project.json` の本文・`environments.json` の oid と本文の選択式 |
| `start_facts_of` | `release_config.py` | 新設 | `(got: Mapping[str, Any]) -> Optional[StartFacts]` | 応答から `StartFacts` を作る。形が違えば None |
| `branch_env_selection` | `release_config.py` | 新設 | `(branch: str) -> str` | ブランチの先頭のコミットと定義の oid・本文の選択式 |
| `DefinitionFacts` | `release_config.py` | 新設 | 型（`start: Optional[StartFacts]`・`base_env`・`head_env`・`trial_commit`・`trial_env`・`trial_project`） | 1 回の照会で取った、判定と識別子に要る値。`*_env` は blob の oid |
| `DefinitionId` | `release_config.py` | 新設 | 型（`base: str`・`base_blob: Optional[str]`・`start: str = ""`・`start_blob: Optional[str] = None`）と `render() -> str` | 定義の識別子。起点がマージ先と同じなら `start` は空 |
| `DefinitionMerge` | `release_config.py` | 新設 | 型（`changes: bool`・`touches: bool`・`reasons: tuple[str, ...]`・`ident: Optional[DefinitionId]`・`start_moves: bool`） | `changes` は承認の証跡を必須にする条件、`touches` は承認ゲートを省かせない条件。`ident` は試しのマージのコミットが無ければ None。`start_moves` は PR が起点を別のブランチへ切り替えるか |
| `definition_selections` | `release_config.py` | 新設 | `(number: int, base_ref: str, head_sha: str) -> dict[str, str]` | マージ先と head の定義の oid、試しのマージのコミットの oid・定義の oid・設定の本文の選択式に、`start_selections` を合わせる |
| `definition_merge` | `release_config.py` | 新設 | `(hub: GitHub, pair: ConfigPair) -> DefinitionMerge` | `changes`・`touches`・`ident` を決める。値が違うときだけ分岐点と起点のブランチを読む |
| `read_definition_merge` | `release_config.py` | 新設 | `(hub: GitHub, number: int, base_ref: str, head_sha: str) -> DefinitionMerge` | `read_pair` を打って `definition_merge` を返す（承認ゲートの対象の読み手・回答の確かめが使う） |
| `group_definition_merge` | `release_config.py` | 新設 | `(hub: GitHub, base_ref: str, group_head: str) -> DefinitionMerge` | マージグループの中で、対象の PR を入れる直前（`group_head` の 1 つ目の親）と直後（`group_head`）のコミットを比べ、項目が定義を変えるかと識別子を決める（キューの検査が使う。下の「マージキューと戻す PR」） |
| `ConfigPair` | `release_config.py` | 変更 | 欄 `definition: Optional[DefinitionFacts] = None` を足す | 応答の定義の値を持つ |
| `read_pair` | `release_config.py` | 変更 | 変えない | `definition_selections` を同じ照会に載せ、`ConfigPair.definition` に入れる |

- `definition_merge`
  - 事後条件: `changes` は次の 3 つのどれかに当たれば真。起点と本番の名前は、`start` の設定の本文から `start_branch_of`・`production_of` で決める
    1. マージ先が起点のとき、`pr_touches(base_env, head_env, 分岐点の定義の oid)`
    2. マージ先が既定ブランチのとき、`pr_touches` で PR が起点の名前を変えるかを決め、変えるなら変更の前後の起点の定義の oid を比べる。変更の後の起点がこの PR のマージ先（既定ブランチ）なら、その起点の定義の oid には、ブランチの今の先頭でなく試しのマージのコミットの定義の oid を使う。マージの後にはこの PR の変更も起点に入るためである。両方に定義が無ければ同じとみなす
    3. マージ先が本番ブランチで起点と違うとき、次のどちらか
       - 定義の内容: `pr_touches(base_env, head_env, 分岐点の oid)` と、`pr_touches(起点の先頭の oid, head_env, 起点と head の分岐点の oid)` がどちらも真
       - 起点の名前: PR がマージ先の起点の名前を変え、head の起点が今の起点と違い、その 2 つのブランチ（今の起点と head の起点）の定義の oid が違う
  - 事後条件: `touches` は、本番ブランチ宛てでは `changes` と同じ。ほかのマージ先では、PR がマージ先の定義を変えるか、起点の指定の書き換えで読まれる定義の内容が変わるなら真。`changes` が真なら `touches` も真
  - 事後条件: `ident` は設計書の「承認の証跡」の 3 つの順で求める。マージ先が既定ブランチなら試しのマージのコミットの設定の本文から、ほかは `start` から起点を決める。起点がマージ先と違えば、起点の先頭の定義の oid を組に入れる
  - 判定に要る値が 1 つでも読めなければ `changes` と `touches` が真で、`reasons` に「読めない」を置く
  - 副作用: アダプターに関数を足さない。GitHub への照会は次のとおり
    - 分岐点: `hub.rest` の compare（`per_page=1`、`merge_base_commit.sha`）1 回と、`hub.aliased` の `object(expression:)` 1 回
    - 起点のブランチの先頭と定義: 起点が既定ブランチと違うときだけ、`branch_env_selection` を `hub.aliased` で 1 回読む。上の規則 2・規則 3 と識別子（`ident`）の決定は、この 1 回の応答を共有する
    - 本番ブランチ宛ての PR の、起点と head の分岐点: 起点の先頭の定義が head と違うときだけ読む。照会は 2 回（compare 1 回と `object(expression:)` 1 回）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `definition_merge` | 分岐点・起点のブランチを読めない | GitHub の失敗・応答の形 | `GitHubError`・`merge_base_commit` が無い | 定義を変えるマージとして扱う | 呼び出し元が承認を求める | 打ち直せる |
| `definition_merge` | 起点のブランチが無い・変更の後の起点が無い | 起点をまだ作っていない | `ref` が null | 同上（設計書の「定義の内容を読めないとき」） | 同上 | ブランチを作った後に打ち直す |
| `definition_merge` | 既定ブランチの設定が読めない | 壊れた JSON | `start_branch_of` が None | 同上。起点を決められないので、どのマージ先も起点とみなす | 同上 | 設定を直す |
| `definition_merge` | 試しのマージのコミットが無い | 衝突している・GitHub がまだ作っていない | `trial_commit` が None | `ident` を None にする。呼び出し元は回答を受けず、マージもしない | 呼び出し元の停止の理由に「定義の識別子を決められない」 | 衝突を直すか、少し待って打ち直す |
| `read_pair` | 照会の失敗 | — | これまでどおり | これまでどおり | これまでどおり | これまでどおり |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `pr_touches` | `tip == head` | 偽（`fork` を呼ばない） |
| 同上 | `tip != head` かつ `fork() == head` | 偽（head が古いだけ） |
| 同上 | `tip != head` かつ `fork() != head` | 真 |
| `start_branch_of` | 設定のファイルが無い、または `branch_strategy`・`branches`・`base` のどれかの欄が無い | 既定ブランチの名前 |
| 同上 | `branch_strategy.branches.base` が空でない文字列 | その名前 |
| 同上 | 設定が JSON でない・`branch_strategy` か `branches` が object でない・`base` が空か文字列でない（どの欄も、明示された `null` を含む） | None（読めない） |
| `definition_merge` | マージ先が起点・既定・本番のどれでもない（スプリントブランチなど） | `changes` は偽。`touches` は PR が定義を変えれば真 |
| 同上 | 本番宛てで、head の定義が起点の先頭か、起点との分岐点と同じ | `changes` も `touches` も偽 |
| 同上 | 本番宛てで、head の定義が起点の先頭とも分岐点とも違い、マージ先の定義も変える | `changes` も `touches` も真 |
| 同上 | 起点と既定が同じブランチ（trunk） | 1 と 2 の両方を見る |
| 同上 | 既定ブランチ宛てで、起点を既定ブランチへ切り替え、同じ PR で既定ブランチの定義も変える | 変更の後の起点の定義は試しのマージのコミットの値になり、変更の前の起点（今の起点の先頭）と違えば `changes` も `touches` も真。今の 2 つのブランチの定義が同じでも真 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `definition_selections`・`start_selections` | `release_config._selections`・`_blob_selection`・`github_merge.file_in` | 読んだ | 使う（同じ要求に載せ、応答を `FileAt` にする） |
| `definition_selections` の試しのマージ | `adapters/github_guard.py` の `potentialMergeCommit { oid }` | `grep -rn "potentialMergeCommit" src/ndf` | 選択式の形を使う。ファイルの読み取りは足す |
| `definition_merge` | `GitHub.compare_tip`・`domains/release/land.py` の compare の読み方 | `grep -rn "merge_base_commit" src/ndf` | `compare_tip` は分岐点を返さないので使えない。`hub.rest` で compare を読む |
| `start_branch_of`・`production_of` | `production_merge.judge`・`ci_plan._strategy_of` | 読んだ | 使えない（本番チャネルの判定で `branches.base` を読まない。`_strategy_of` は `branch_strategy` の検査を通し、hook から読めない）。同じモジュールに並べる |
| `pr_touches` | — | `grep -rn "merge_base" src/ndf/core` | 該当なし |
| `DefinitionMerge`・`DefinitionId` | `ConfigPair`・`production_merge.Verdict` | 読んだ | 使えない（本番チャネルの値）。決定 13 のとおり別の値にする |
| `group_definition_merge` | `release_config.read_queue_group` | 読んだ | 使う（同じ照会に、グループのコミットの親と定義・起点の選択式を足す） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `pr_touches` | 判定表のとおり | 両方 None（ファイルが無い）で偽 | — |
| `start_branch_of`・`production_of` | 欄の名前を返す | ファイルが無い・欄が無いと既定・None | 壊れた JSON で None |
| `definition_merge` | 定義を足す・変える・消す PR で真。本番宛てで起点に無い追加・書き換え・削除は真 | head が古いだけで偽。どちらの起点にも定義が無い起点の変更で偽。起点の定義を運ぶ本番宛ての PR は偽。スプリントブランチ宛ては `touches` だけが真 | 分岐点・起点のブランチを読めないと真。値が同じとき照会の要求が増えない |
| `definition_merge` の `ident` | マージ先と head が定義の別々の箇所を変えると、試しのマージのコミットの oid になる | 起点の指定と定義のファイルを同じ PR で変えると、切り替え先の起点の定義が入る。切り替え先がマージ先そのものなら、試しのマージのコミットの定義が入る。本番宛てでは本番と起点の両方が入る | 試しのマージのコミットが無ければ None |
| `definition_merge` の起点の切り替え | — | — | 今の起点と既定ブランチが同じ定義を持ち、既定ブランチ宛ての PR が起点を既定ブランチへ切り替えながら定義を広げると、`changes` が真で承認を求める |

## マージの前の承認の確かめ（`ci_cli.py`・`ci_plan.py`・`merge_rejudge.py`）

満たす決定: 決定 12・13・17、受け入れ条件 7・8、I6

分け方の理由: 定義を変えるマージかの確かめは、工程の外の見分け（`merge_rejudge.judge_outside`）より前に置き、見分けの結果で省かない（決定 17）。承認が要るかは `Need`（本番へ反映されるか・定義が変わるか）の 2 つの値で表し、`needs_approval` の真偽 1 つに畳まない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_merge` | `ci_cli.py` | 変更 | 変えない | `read_pair_of` の後に `definition_merge` を打つ。`Need` を作って承認の確かめへ渡し、`Held` に `definition` を入れる |
| `_approval_of` | `ci_cli.py` | 変更 | `(args, hub, got, verdict, outside=False, definition: Optional[DefinitionMerge] = None) -> tuple[…]` | 承認が要るのは `needs_approval(verdict, outside)` か `definition.changes` のとき。`definition.changes` は `outside` で外さない |
| `_approved_by` | `ci_cli.py` | 変更 | `(args, hub, pull, target, verdict, read=_ReadNow(), need: Need = Need(True, False), ident: Optional[DefinitionId] = None) -> tuple[Optional[str], Optional[dict]]` | `need` と `ident` を `merge_rejudge.approval` へ渡す。`need.definition` で `ident` が None なら、証跡を探さずに止まる |
| `approval` | `merge_rejudge.py` | 変更 | `(hub, target, seen=None, need: Need = Need(True, False), ident: Optional[str] = None) -> Optional[MergeRow]` | `need` と `ident` を `merge_judgment` へ渡す |
| `_unapproved` | `ci_cli.py` | 変更 | `(args, target, verdict, definition: Optional[DefinitionMerge] = None) -> dict` | プランが `production_gate` を `defer` で組まれ、本番へ反映されず定義だけが理由なら、先送りせず `stopped`（`definition_unapproved`）で止まり、`next` に `_definition_next` を置く |
| `_definition_next` | `ci_cli.py` | 新設 | `(args: argparse.Namespace, pull: Pull) -> list[str]` | 単発の `design-merge` を組む argv（下の表） |
| `definition_queue_refusal` | `ci_plan.py` | 新設 | `(hub: GitHub, pull: Pull, plan: Plan, definition: DefinitionMerge) -> Optional[dict]` | 定義を変える PR がキューへ入るのに、`merge_method.definition_queue_problem` が理由を返せば、`definition_unapproved` で止める結果を返す |
| `definition_queue_problem` | `core/merge_method.py` | 新設 | `(route: str, grouping: Optional[str]) -> Optional[str]` | 定義を変える項目をキューへ入れてよいかを決める。経路が `CHECKED` でない（キューの検査が必須でない）か、グループの方式が `ALLGREEN` でなければ理由を返す。`ndf ci merge` と `Lander` が使う唯一の判定 |
| `_after_merge` | `ci_cli.py` | 新設 | `(hub: GitHub, pull: Pull, definition: DefinitionMerge, approved: Optional[str]) -> Optional[dict]` | 起点を切り替える PR のマージの後に、新しい起点の識別子を求め直し、承認した値と違えば止まる結果を返す |
| `_merged` | `ci_cli.py` | 変更 | 変えない | マージした結果に `_after_merge` を通す |
| `Held` | `merge_rejudge.py` | 変更 | 欄 `definition: Optional[DefinitionMerge] = None`・`definition_facts: Optional[DefinitionFacts] = None` を足す | 初めに確かめた定義の判定と識別子、判定に使った値 |
| `Rejudge.__call__` | `merge_rejudge.py` | 変更 | 引数 `definition: Optional[Mapping[str, Any]] = None`（送信の直前の照会の応答のうち定義の選択の部分）を足す | 応答を `DefinitionFacts` へ読み、`held.definition_facts` と比べる。違えば `definition_merge` で判定し直す。判定し直した `changes`（同じなら `held.definition.changes`）が真なら、本番へ反映されない判定に変わっても、工程の外の PR と見分け直しても `_definition_stop` を通す |
| `Rejudge._definition_stop` | `merge_rejudge.py` | 新設 | `(self, merge: DefinitionMerge) -> Optional[MergeOutcome]` | 渡された判定の識別子で、`Need(False, True)` の証跡を数える。無ければ `REJUDGED` で送らない |
| `Held.always_rejudge` | `merge_rejudge.py` | 変更 | 変えない | `definition` があれば真にする（設定の oid が同じでも、定義の値が動いていないかを直前に照らす） |
| 送信の直前の照会 | `adapters/github_merge.py` | 変更 | `Expect` に欄 `selections: Mapping[str, str] = {}` を足す | `Rejudge` を呼ぶ前に打つ今の照会（`fresh`）に、呼び出し元が渡した選択式をそのまま載せ、応答のその部分を生の値で `Rejudge` へ渡す。アダプターは `core` を import しないので、選択式は `Rejudge` が `release_config.definition_selections` で組んで渡し、応答も `Rejudge` が `release_config` で `DefinitionFacts` へ読む |

- `_merge` の順は次のとおり。`definition_merge` を `judge_outside` より前に打つ
  1. `read_pair_of` → 2. `definition_merge` → 3. `verdict_of`・`judge_outside` → 4. `_approval_of` → 5. `method_check` → 6. `definition_queue_refusal` → 7. `_send_merge` → 8. `_after_merge`
- `Rejudge.__call__` の定義の照らし直し
  - 理由: マージ先の設定のファイルの oid が同じでも、起点の定義・マージ先の定義・切り替え先の起点は動く。初めの判定で `changes` が偽でも、送る時点では真になることがある。偽のまま送ると、今は承認が必要な定義を承認なしで取り込む
  - 比べる値は、初めの判定に使った `DefinitionFacts` の全部（マージ先と head の定義の oid、試しのマージのコミットとその定義・設定、既定ブランチの設定、起点の先頭の定義の oid）である。どれかが違えば判定し直す。違わなければ初めの判定をそのまま使う
  - 副作用: 照会の回数は増えない（今の送信の直前の照会に選択を載せる）。判定し直すときだけ、分岐点の読み取りが `definition_merge` と同じ数だけ増える
- `definition_queue_refusal`
  - 事後条件: `definition.changes` が偽なら None。真のときは、マージ先の規則を `hub.branch_rules` で 1 回読み（`plan.queue` なら `_queue_plan` が読んだ一覧を使い、読み直さない）、`merge_method.queue_route` の経路と、同じ一覧から `rule_facts` で得たグループの方式を `definition_queue_problem` へ渡す。キューが無いマージ先では None
  - グループの方式を見る理由: `HEADGREEN` のキューは、グループの末尾の項目のチェックだけでグループ全体を取り込む。定義を変える先行の項目がキューの検査に落ちても、後続の項目が通れば一緒に取り込まれる。今の `Lander._gate` がまとめの PR に `ALLGREEN` を求めるのと同じ理由である（PR 5197 の r3-3）。`HEADGREEN` でも末尾の検査が先行の項目を照らす方式は、先行の項目ごとに証跡を読む照会が増え、キューの検査の作りも大きく変わるので採らない
  - 理由: 今は、キューへ入るかを規則で決めるのは本番宛ての `_queue_plan` だけである。ほかのマージ先では、`GitHub.merge` の中で REST のマージがキューへの追加へ切り替わる。定義を変える PR に限って規則を読むので、ふだんの PR の照会は増えない
- `_after_merge`
  - 事後条件: `definition.start_moves` が偽なら None。真なら新しい起点の先頭の定義の oid を読み、承認の証跡の識別子と違えば `stopped`（`definition_unapproved`）。マージは済んでいるので、結果の項目にマージのコミットを残す

### `definition_unapproved` の `next`

`next` の argv は `ndf route run design_merge` に次の引数を足したものです。`design_merge` はテンプレート `design-merge` の用途の名前で、設計の PR に限らず使えます。

| 引数 | 値 | 出所 |
| --- | --- | --- |
| `--out` | `<worktree>/.ndf/tmp/definition-merge-<PR の番号>/plan.json` | 下の `worktree` と `pull.number` |
| `--set worktree=` | 作業場所の根の絶対パス | `ndf ci merge` を打った場所の `Git().toplevel()` |
| `--set repo=` | `worktree` と同じ | 打つ場所によって結果が変わらないように渡す |
| `--set branch=` | PR の head のブランチ | `pull.head_ref` |
| `--set base=` | PR の今のマージ先 | `pull.base_ref`。省くとブランチ戦略のマージ先になり、PR のマージ先と違うブランチを取り込み得る |
| `--set waited_head=` | 元の工程が CI を待ち終えた head | `--ci-record` のファイルの `metrics.head`。無ければ空の文字列 |
| `--add waited_checks=` | 元の工程が待ったチェックの名前（1 つにつき 1 回） | 同じファイルの `metrics.required`。無ければ渡さない |

- `ndf ci merge` に `--ci-record <ファイル>` を足す。`steps.json` の `merge` のステップは `--ci-record {state_dir}/ci.json` を渡す。`ci.json` は、同じプランの `ci` のステップが書く `ndf ci watch` の結果である。`_report` は、通ったときの `metrics` に `head`（待った PR の head）と `required`（待ったチェックの名前）を足す
- `ci` のステップを持たないテンプレート（`check`・`close`・`fix`・`design-merge`）ではファイルが無く、`waited_head` は空、`waited_checks` は渡さない。これらのテンプレートは `production_gate` を `defer` で組まないので、`next` を作らない
- `remote`・`worker`・`gate`・`merge_method`・`production_gate`・`required`・`tests` は渡さず、`ndf route` の補いと既定を使う
- `design-merge` の `gate` の既定は `{{branch}}` を含む。今の `ndf route` は既定の値の中を置き換えないため、単発で組むと承認ゲートのステップに `{{branch}}` の文字が残る。`resolve` の変更で、渡されず既定で決まった値の中の `{{名前}}` を、ほかの決まった差し込みの値で置き換える（`{state_dir}` と渡した値は変えない）

### 単発の `design-merge` の CI の確かめ

設計書の「承認を取る所と終え方」の CI の待ち直しを、テンプレートとサブコマンドで次のように作ります。

| 置き場 | 変える内容 |
| --- | --- |
| `params.json` | `waited_head`（既定 `""`）と `waited_checks`（並び、既定 `[]`）を足す。`gate` の既定に `--checked {state_dir}/ci-checked.json` を足す |
| `design-merge.json` | `params` に `waited_head`・`waited_checks`・`tests`・`ci_budget` を足す。`conflict-check` の後、`merge-gate` の前に、ステップ `ci-recheck` を置く。`run` は `ndf ci recheck --branch {{branch}} --waited-head {{waited_head}} --waited-check={{waited_checks}} --test={{tests}} --budget {{ci_budget}} --checked-out {state_dir}/ci-checked.json`、`on_cause` は `base_conflict` を `base-sync` へ、`approval_stale` を `ci-recheck` 自身へ。`merge-gate` の `on_cause` に `approval_stale` を `ci-recheck` へ、`approve-gate` の `on_cause` に `approval_stale` を `ci-recheck` へ足す。`approve-gate` の `refused` はつながず、止まる |

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_recheck` | `ci_cli.py` | 新設 | `(args: argparse.Namespace) -> dict` | PR の今の head を確かめ、引き継いだ head とも前に自分で確かめた head とも違えば同じチェックを待ち、確かめた head とチェックの名前を `--checked-out` へ書く |
| `_answer` | `ci_cli.py` | 変更 | 変えない | 提示の後に承認の対象（head・マージ先・定義の値）が変わった断りは `approval_stale` で返す。回答者に権限が無い断りは `refused` で返し、理由と、回答できる者（利用者本人）を結果の文に書く |
| `_ask_approval` | `ci_cli.py` | 変更 | 変えない | `--checked` のファイルがあり、その head が PR の今の head と違えば、提示せずに `approval_stale` を返す。承認の対象に `read_definition_merge` の値を足す |
| `_report` | `ci_cli.py` | 変更 | 変えない | 通ったときの `metrics` に `head` と `required` を足す |

- `_recheck`
  - 事後条件: 次の順に決める
    1. `waited_checks` が空なら、待たずに今の head を書いて `ok`（CI の無いリポジトリ）
    2. 今の head が `waited_head` と同じなら、待たずに書いて `ok`
    3. `--checked-out` のファイルが既にあり、その head が今の head と同じで、書いたチェックの名前が `waited_checks` と同じなら、待たずに `ok`（ファイルは書き直さない）。前の回の `ci-recheck` が確かめた head へ提示し直すだけのときに、同じ head の CI を待ち直さないためである
    4. どれでもなければ、`_watch` を `--head <今の head>`・`--base <今のマージ先>`・`--required <waited_checks>` の値で呼ぶ。通れば書いて `ok`、落ちればその結果（`test_failed` など）を返し、書かない
  - 副作用: `--checked-out` のファイルを置き換えで書く（`ci_presented._swap_in` と同じ書き方）。ファイルには head とチェックの名前の組を書く
  - `_watch` が `approval_stale` を返したら（待ち始める前か、成功を確かめた直後に head が動いた）、書かずにそのまま返す。`ci-recheck` の `on_cause` が自身へつなぐので、新しい head の CI を確かめ直す。この時点の `approval_stale` は `merge-gate` の分岐へ届かないため、`ci-recheck` 自身でつなぐ
- `--checked` のファイルが無いときは確かめない。`ci-recheck` のステップを持つのは `design-merge` だけで、そこでは必ず承認ゲートの前に書かれる。ほかのテンプレートの承認ゲートは、これまでどおり提示する
- 提示した後に承認の対象が変わった場合は、`_unchanged_target` の断りを `approval_stale` で返す（これまでは `refused`）。`design-merge` ではこの `approval_stale` を `ci-recheck` へつなぎ、新しい head の CI を確かめてから提示し直す
- 回答した者に権限が無い断り（利用者でない回答者の承認など）は `refused` のまま返し、`ci-recheck` へつながない。同じ回答者へ資料を出し直しても権限は得られず、提示と CI の確かめを繰り返すだけになるためである。結果の文に、断った理由と、回答できる者（利用者本人）を書き、プランは止まる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_approved_by` | 証跡が無い（`stop`） | 利用者がまだ承認していない | `approval` が None | これまでどおり承認待ち | `gate`。承認資料に定義の行 | 回答の後に打ち直す |
| `_approved_by` | 定義の識別子を決められない | 試しのマージのコミットが無い | `ident` が None | 証跡を探さずに止める | `stopped`（`precondition`）「定義の識別子を決められない」 | 衝突を直すか待って打ち直す |
| `_unapproved` | 証跡が無い（`defer`・定義だけ） | 承認ゲートの無い工程の PR | `definition.changes` が真で本番へ反映されない | 止める | `stopped`（`definition_unapproved`）、`next` に単発の `design-merge`。終了コード 1 | `next` を打ち、承認の後に工程を打ち直す |
| `definition_queue_refusal` | キューの検査が必須でない・グループの方式が `ALLGREEN` でない | マージ先の規則の設定 | `definition_queue_problem` | キューへ入れずに止める | `stopped`（`definition_unapproved`）。`next` は置かず、規則に検査を足すか方式を `ALLGREEN` にするか、画面からマージする案内 | 規則を直して打ち直すか、人がマージする |
| `_after_merge` | 新しい起点の定義が承認の後に変わった | 検査の後に切り替え先の先頭が動いた | 識別子の比較 | 止める（マージは済み） | `stopped`（`definition_unapproved`）。定義を直すか承認し直す案内 | 利用者が定義を直すか承認し直す |
| `_recheck` | CI が落ちた | 新しい head の検査の失敗 | `_watch` の結果 | 承認を求めずに止める | `_watch` と同じ結果 | 直して push し、プランを流し直す |
| `Rejudge._definition_stop` | 直前の確かめで証跡が無い | MVV 判定の承認（`service:mvv`）しか無い、識別子が変わった | `Need(False, True)` で数えない | 送らない | `REJUDGED` から `_unapproved` | 利用者の承認の後に打ち直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_recheck` | `_watch`（`--head`・`--base` の固定の読み取り） | 読んだ | 使う（値を組んで呼ぶ） |
| `definition_queue_refusal` | `ci_plan._queue_plan` の `merge_method.queue_route` の求め方 | 読んだ | 使う（規則・アプリの ID・workflow の本文の読み方を同じにする） |
| `_definition_next` | `ci_plan._retry_of`（打ち直しの argv） | 読んだ | 使えない（同じコマンドの打ち直しで、別のプランを組まない） |
| `_after_merge`・`Rejudge._definition_stop` | `release_config.read_definition_merge` | 同じ設計 | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_merge` | 起点が本番チャネルでない設定でも、利用者の承認があれば定義を変える PR をマージする（I6） | どちらの起点にも定義が無い起点の変更は証跡なしでマージする。head が古いだけの PR もマージする | 証跡が無い・`service:mvv` の承認だけでは止まる。head が工程の名前に合わない PR と、承認の要否を判定できない PR でも止まる（決定 17）。定義に触れない工程の外の PR は承認なしでマージする |
| `_unapproved`・`_definition_next` | `defer` で定義だけが理由なら `definition_unapproved`。argv を `ndf route render` に渡すとプランが組め、`base` が PR のマージ先で、どのステップにも `{{` が残らない | 本番へも反映されるなら今までどおり先送り。`--ci-record` が無くても組める | — |
| `definition_queue_refusal` | 経路が `CHECKED` で方式が `ALLGREEN` なら None | 定義に触れない PR は規則を読まない。`plan.queue` では規則を読み直さない | 経路が `SELF` なら止まる。経路が `CHECKED` でも方式が `HEADGREEN` なら止まる |
| `Rejudge` | 判定し直して工程の外と見分け直しても、定義の承認があれば送る | 定義の値が初めの判定と同じなら判定し直さず、分岐点を読まない | 定義の承認が無ければ送らない。識別子が変わっていれば送らない。初めは定義を変えないと判定した PR でも、送る前に起点かマージ先の定義が動いて定義を変えるマージになれば、承認が無いので送らない |
| `_recheck` | head が同じなら待たない | チェックの名前が無ければ待たない。前の回の `ci-recheck` が同じ head と同じチェックを書いていれば、引き継いだ head と違っても待たない | head が違えば同じチェックを新しい head で待ち、落ちれば書かずに止まる。`_watch` が `approval_stale` を返せば書かずに返し、プランは `ci-recheck` をやり直す |
| `_answer` | — | — | 提示の後に head が変わった回答は `approval_stale`。利用者でない回答者の承認は `refused` で、結果の文に回答できる者が載る |
| `_ask_approval` | 確かめた head と今の head が同じなら提示する | `--checked` のファイルが無ければ確かめない | 違えば `approval_stale` |
| `_after_merge` | 識別子が同じなら None | 起点を切り替えない PR は読まない | 違えば `definition_unapproved` |

## 直接のマージを止める hook（`strict.py`）

満たす決定: 決定 15、受け入れ条件 7・8、I7

分け方の理由: hook は通信しない（IH7）ため、手元の clone だけで決める。git の起動は既存の `adapters.git.Git.offline` と締め切り（`deadline`）を使い、新しいアダプターを足さない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_judge` | `strict.py` | 変更 | 変えない | 今の判定（設計書の「直接打つマージ」）で止まらない呼び出しを、リポジトリの中なら `_has_definition` で確かめ、真か確かめられなければ止める |
| `_has_definition` | `strict.py` | 新設 | `(repo_root: Path, seconds: float) -> bool` | ローカルブランチ・リモート追跡ブランチ・`HEAD` の先頭の tree に定義のファイルがあるか |

- `_has_definition`
  - 手順は 2 回の git である。どちらも `Git.offline(repo_root)` に `deadline = time.monotonic() + seconds`（`hook.git-rev-parse` の値）を置いて打つ
    1. `ref_rows("%(objectname)", "refs/heads", "refs/remotes")` で出るコミットに `HEAD` を足し、重なりを除いたものを「対象」にする
    2. `objects(...)` に、対象ごとの `<対象>^{tree}` と `<対象>:.ndf` を渡す。`HEAD` には `HEAD` だけの名前も足し、これが無い（コミットが無い）なら `HEAD` を対象から外す
  - 判定は対象ごとに次の順にする
    - `^{tree}` が無ければ、確かめられない
    - 根の tree に `.ndf` の項目が無ければ、その対象に定義は無い
    - `.ndf` の項目があるのに `<対象>:.ndf` が無ければ、確かめられない
    - `.ndf` の tree に定義のファイル名の項目があれば真
  - 事後条件: 定義がある対象が 1 つでもあれば真。無く、確かめられない対象があれば `git_mod.GitError` を上げる（`_judge` が止める）。コミットも ref も無いリポジトリは偽。パスと名前は `production_merge.ENVIRONMENTS_FILE` から組む
  - `<対象>:.ndf` が無いことだけでは、`.ndf` が無い場合と tree が手元に無い場合を区別できない。このため根の tree も読む（git 2.53.0 で部分 clone を作って確かめた。`--filter=tree:0` では根の tree から手元に無く、`--filter=tree:1` では根の tree はあって `.ndf` の tree が手元に無い）
  - 定義の blob を直接問わないのは、blob を持たない部分 clone で「無い」と返るためである
- 止める理由の文は、手元に定義があること、定義を変えるかを hook の中で確かめられないこと、`ndf ci merge` で打つことを書く

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_has_definition` | git を打てない・失敗・時間切れ・tree が手元に無い | git が無い・壊れた参照・ref が多すぎる・部分 clone の filter | `GitError` | `_judge` が止める | hook の拒否。定義があるかを確かめられないと書く | `ndf ci merge` で打つ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_judge` | 作業場所に無く別のブランチだけに定義があると止まる。リモート追跡ブランチだけでも止まる | 定義がどこにも無ければ今と同じ。コミットの無いリポジトリは通る。リポジトリでない作業ディレクトリでマージ先を明示しない呼び出しは通る | git の失敗と時間切れは止まる |
| `_has_definition` | 定義を持つ ref があると真 | blob を持たない部分 clone でも真 | 根の tree か `.ndf` の tree が手元に無いと、確かめられないとして止まる |

## 承認の証跡

対象のファイル: `merge_approval.py`・`release_approval.py`・`approval_decide.py`・`answering.py`・`targets.py`・`asking.py`・`ci_presented.py`・`ci_cli.py`・`release/cli.py`・`release/trail.py`

満たす決定: 決定 13、受け入れ条件 8、I6

分け方の理由: 「定義が変わる」は「本番へ反映される」と別の値にする（決定 13）。証跡の行・提示に固定する値・数える条件のそれぞれに、同じ 2 つの値（`definition`・`ident`）を通す。識別子は文字列（`DefinitionId.render()`）で持ち、照らすときは文字列の一致で比べる。証跡の行はコメントの本文に書かれ、型を戻す必要が無いためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Need` | `merge_approval.py` | 新設 | 型（`production: bool`・`definition: bool`） | 数える承認の条件 |
| `DEFINITION_LINE`・`DEFINITION_ID_LINE` | `merge_approval.py` | 新設 | 定数（`"定義が変わる:"`・`"定義の識別子:"`） | 証跡の行の見出し |
| `MergeRow` | `merge_approval.py` | 変更 | 欄 `definition: bool = False`・`ident: Optional[str] = None` を足す | 承認資料に示した「定義が変わるか」と識別子 |
| `render_merge_row`・`_parse_merge_row` | `merge_approval.py` | 変更 | 変えない | 行を書き、読む。行の無い証跡は偽・識別子なしと読む |
| `_live_approvals` | `merge_approval.py` | 変更 | `(rows, now, need: Need = Need(True, False), ident: Optional[str] = None) -> list[MergeRow]` | `need` に合う承認だけを残す。`need.definition` なら担い手が `user` で、`ident` が同じ行だけ |
| `merge_judgment` | `merge_approval.py` | 変更 | `(rows, now, origins=None, need=Need(True, False), ident=None) -> Optional[MergeRow]` | `need` と `ident` を `_live_approvals` へ渡す |
| `write_answer_row` | `merge_approval.py` | 変更 | 変えない | 承認は、`row.production` か `row.definition` が真のときだけ書く |
| `_not_voided`・`_queued_on_another` | `merge_approval.py` | 変更 | 変えない | 取り消しの対象を「本番へ反映される、または定義が変わる」承認にする |
| `Fixed`・`render_request`・`_fixed_of`・`fixed_mismatch` | `release_approval.py` | 変更 | `Fixed` に `definition: bool = False`・`ident: Optional[str] = None` を足す | 提示に固定する。行の無い提示は偽と読む |
| `_answer_target_of` | `approval_decide.py` | 変更 | 変えない | `production` か `definition` が真の承認を対象にする |
| `TargetReader.read` | `targets.py` | 変更 | 変えない | `read_definition_merge` の `changes` と `ident` を `Target` へ入れる |
| `Target` | `asking.py` | 変更 | 欄 `definition: Optional[bool] = None`・`ident: Optional[str] = None` を足す | 承認の対象の中身として比べ、`as_dict`・`from_dict` に入れる |
| `_presented_target_moved`・`material` | `asking.py` | 変更 | 変えない | 2 つの値の違いでも書き直す。`definition` が真なら承認資料に定義の行と識別子・起点の名前を、本番へ反映される行とは別に足す。`approval.via: review` の設定では、GitHub のレビューとは別に定義の承認が必要と書く |
| `_check_presented` | `answering.py` | 変更 | 変えない | 提示と今の 2 つの値が違えば回答を受けない |
| `_trail_by`・`_post_trail`・`_note_posting` | `answering.py` | 変更 | 変えない | 本番へ反映されるか定義が変わるなら証跡と取り消しの記録を書く。定義を変えるマージでは、利用者でない回答者の承認を断る |
| `approval_material`・`write_presented`・`shown_target` | `ci_presented.py` | 変更 | `definition: Optional[DefinitionMerge] = None` を足す | `ndf ci ask` の提示のファイルに `definition` と `ident` を書き、承認資料に定義の行を足す |
| `_asking`・`_presented`・`_unchanged_target`・`_answer` | `ci_cli.py` | 変更 | `_asking`・`_presented` に `definition` を足す | 提示に 2 つの値を書き、回答の時点に今の値と照らし、証跡の行に入れる |
| `now_of` | `trail.py` | 変更 | 変えない | `Fixed` に `definition_merge` の `changes` と `ident` を入れる |
| `_copy_missing`・`_write_copy`・`_Copying` | `trail.py` | 変更 | `_copy_missing` の `reaches` は「本番へ反映されるか定義が変わるか」の意味にする。`_Copying` に `definition`・`ident` を足す | 証跡のコピーにも 2 つの値を移す |
| 判定の時点の `Fixed` を組む箇所 | `release/cli.py` | 変更 | 変えない | `release-steps answer` の `judged` の `Fixed` に 2 つの値を渡す |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_check_presented`・`_unchanged_target`・`release-steps answer` | 質問の後に「定義が変わる」か識別子が変わった | 待つ間にマージ先・起点・PR が動いた | 提示に固定した値と今の比較 | 回答を受けない | 「資料を出し直すので、今の資料で回答し直す」 | 出し直した資料で回答し直す |
| `_check_presented`・`_unchanged_target` | 識別子を決められない | 試しのマージのコミットが無い | `ident` が None | 回答を受けない | 「定義の識別子を決められない」 | 衝突を直すか待って回答し直す |
| `_trail_by` | 利用者でない回答者の承認 | conductor・ほかの主体の回答 | 担い手の判定 | `model.Refused` | 本番へのマージと同じ断りの文に「定義が変わる」を足す | 利用者が回答する |
| `_parse_merge_row` | 値が はい / いいえ でない、識別子の形が違う | 手で書き換えたコメント | 行の読み取り | 数えない | — | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Need` | `MergeRow.production` の真偽で数える今の条件 | 読んだ | 使えない（1 つの真偽では、両方を求める場合と担い手・識別子の条件を表せない） |
| `DEFINITION_LINE`・`DEFINITION_ID_LINE` | `PRODUCTION_LINE` と行の読み書き（`_line`） | 読んだ | 行の読み書きは使う。見出しの文は新しく置く |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_live_approvals` | `Need(False, True)` で、利用者の定義の承認で識別子が同じ行を数える | 両方が真なら両方の値を持つ行だけ数える | `service:mvv` の行・「本番へ反映される」だけの行・識別子が違う行は数えない |
| `render_merge_row`・`_parse_merge_row` | 書いた値を読み戻せる | 行の無い古い証跡は偽 | 不正な値は数えない |
| `_not_voided` | 工程を開き直すと定義の承認も失効する | — | — |
| `Fixed` の読み書き | 承認ゲートの回答・`ndf ci answer`・`release-steps answer` のそれぞれで、承認の後にマージできる | `release-steps answer` のコピーが「定義が変わる: はい」と識別子を持つ | 質問の後に判定か識別子が変わった回答は受けない。head が同じまま起点の切り替え先の定義が変わると受けない |

## マージキューと戻す PR（`ci_queue_check.py`・`land.py`）

満たす決定: 決定 16、受け入れ条件 7・8、I6

分け方の理由: キューの検査は、結び付きの無い項目を承認の要らない項目として通してきた（`_unbound`）。定義を変える項目はこの扱いより前に分け、ほかの照合に進まずに決める（設計書の「承認の証跡」の表の「マージキューに入れた後」）。戻す PR の確かめは、設計書の「定義を変えるマージ」の表の 1 行目と同じ `definition_merge` で行う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `queue_check` | `ci_queue_check.py` | 変更 | 変えない | まとめの確かめの後、`group_definition_merge` で項目が定義を変えるかを決める。変えるなら、結び付きの無い項目を `_unbound` で通さず、今の照合に `_definition_refusal` を足して決める（下の箇条） |
| `_definition_refusal` | `ci_queue_check.py` | 新設 | `(ident: Optional[DefinitionId], row: Optional[MergeRow]) -> Optional[str]` | 承認の行（結び付いた承認か、`_trail_entry` が見つけた行）の識別子を、`group_definition_merge` が求めた識別子と照らす。行が無い・識別子が無い・違えば失敗の理由 |
| `_trail_entry` | `ci_queue_check.py` | 新設 | `(hub: GitHub, seen: Sequence[Authored], head: str, ident: str) -> Optional[MergeRow]` | PR の証跡から、利用者本人の取り消されていない承認で、対象の head が同じで、「定義が変わる: はい」で識別子が同じ行を探す |
| `Lander._sync`・`Lander._sync_again` | `land.py` | 変更 | 変えない | 戻す PR の `_merge` の呼び出しを、どちらも `_send_sync` に置き換える |
| `Lander._send_sync` | `land.py` | 新設 | `(self, pull: Pull, deadline: float, method: str, queued: bool, rules: Optional[RuleFacts]) -> Landed` | 戻す PR を 1 回送る唯一の経路。`_sync_definition_refusal` を通し、キューへ入れるなら `_bind_entry` を書いてから、確かめた head（`pull.head_sha`）で `_merge` を打つ |
| `Lander._sync_definition_refusal` | `land.py` | 新設 | `(self, pull: Pull, queued: bool, rules: Optional[RuleFacts]) -> tuple[Optional[Landed], Optional[MergeRow]]` | 戻す PR が `pull.head_sha` で定義を変えるマージなら、利用者の承認の証跡（`Need(False, True)`・識別子）を数え、無ければ `definition_unapproved` の `Landed` を返す。キューへ入れるなら `definition_queue_problem` も通す |
| `Lander._production_definition_refusal` | `land.py` | 新設 | `(self, pull: Pull) -> Optional[Landed]` | 本番の PR が定義を変えるマージなら、`approval.via` によらず、利用者の定義の承認の証跡（`Need(False, True)`・今の識別子）を数え、無ければ送らずに `definition_unapproved` の `Landed` を返す |
| `Lander._land_production` | `land.py` | 変更 | 変えない | `_gate` の後、`_enter` の前に `_production_definition_refusal` を通す |
| `Lander._bind_entry` | `land.py` | 新設 | `(self, pull: Pull, approval: MergeRow, entry_at: str) -> None` | キューの項目へ承認を結び付ける記録を書く（`merge_approval.render_entry`） |

- `_send_sync`
  - 理由: 今の `_sync_again` は、本番ブランチが進んで初回の送信が断られると、新しい head で `_merge` を直接呼ぶ。確かめを `_sync` の初回の送信の前だけに置くと、新しい head の定義を確かめずに開発の起点へ取り込む
  - 事後条件: 確かめ・結び付け・送信を同じ `pull`（同じ head）で行う。`_sync_again` が新しい head を読んだときは、新しい `pull` で `_send_sync` を打ち直すので、証跡の照合と結び付けも新しい head でやり直す。`_merge` は `pull.head_sha` を `expect_head` として送るので、確かめた後に head が動けば GitHub が断る
- `_sync_definition_refusal`
  - 事後条件: `definition_merge` の `changes` が偽なら `(None, None)`。真なら証跡を数え、無ければ止まる。キューへ入れる（`queued` が真）なら、`_sync` が読んだ規則（`rules`）の経路と方式を `definition_queue_problem` へ渡し、理由があれば止まる。規則を読めなければ止まる
  - 規則は `_sync` が `rule_facts` で今も読んでいる値を使い、照会を足さない。経路を決める規則の一覧は、定義を変える戻す PR のときだけ `hub.branch_rules` で 1 回読む
- `_production_definition_refusal`
  - 理由: 戻す PR を確かめる `Lander._sync`（実装計画の Task 19 で確かめを足す）は、本番のマージの後に働く。それより前の、本番の PR を送る経路では、今の `Lander` は `approval.via: review` の設定のとき GitHub のレビューで承認を確かめる。レビューは定義の識別子と結び付かず、通常のコードの承認と定義の承認を区別できない（設計書の「承認の証跡」のレビューを数えない理由）
  - 事後条件: `read_definition_merge` で本番の PR の `changes` と今の識別子を読む。`changes` が偽なら None で、今の確かめ（レビューか証跡）だけで送る。真なら、利用者の定義の承認の証跡で識別子が同じ行が無ければ、レビューがあっても送らない
  - 副作用: 本番の PR 1 件につき `read_pair` の照会が 1 回増える。定義の値が違うときだけ分岐点の読み取りが増える（`definition_merge`）
- `queue_check` は、定義を変える項目を次の順に照らす。どこかで失敗すれば、後の照合に進まない
  1. 結び付いた承認がある項目は、今の照合をそのまま打つ。`bound_void` で結び付いた承認が今も有効か（取り消し・失効が無いか）を確かめ、続けて承認の時点の設定の版とキューの設定の版を照らす
  2. 結び付いた承認が無い項目は、`_unbound` で通さず、`_trail_entry` で PR の証跡から承認の行を探す
  3. 1 か 2 で得た承認の行を `_definition_refusal` に渡し、定義の識別子を照らす
- 1 の照合を残す理由: 定義の識別子が同じままでも、キューへ入れた後に利用者が承認を取り消すことがある。識別子の照合だけに替えると、取り消した承認で PR が取り込まれる
- `group_definition_merge`
  - 理由: `read_definition_merge` は今のマージ先と PR の試しのマージのコミットを読む。キューのグループは、先に並ぶ項目を含めた状態で作られるので、今のマージ先と一致しない。今のマージ先に同じ定義が見えても、グループの中ではこの項目が定義を変えていることがある
  - 事後条件: 直前のコミットを「マージ先」、直後のコミットを「マージした結果のコミット」として、`definition_merge` と同じ 3 つの規則で `changes` と `ident` を決める。直前と直後の値が同じなら変えない。グループのコミットは PR の変更だけを足したものなので、分岐点は読まない
  - 副作用: `read_queue_group` の 1 回の照会に、`group_head` の 1 つ目の親（`parents(first: 1)`）と、両方のコミットの `.ndf/environments.json`・`.ndf/project.json` の選択を載せる。起点がマージ先と違うときだけ、起点の先頭を `branch_env_selection` で 1 回読む（設計書の「承認の証跡」の「グループの外にあるブランチ」）
- `_sync_definition_refusal` の止まりは、本番の PR がマージ済みの状態で返す。結果の `production_sha` を残し、`release-steps merge` を打ち直すと戻す PR から続ける（`_resume_merged` の今の経路）
- 失敗の理由の文は、NDF で承認する手順（`ndf ci ask` で提示し、`ndf ci answer` で証跡を書いてからキューへ入れる）を案内する

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `queue_check` | 定義を変える項目に承認が無い | 画面から入れた・GitHub のレビューだけ | `_trail_entry` が None | 失敗にする | `stopped`。結果の文で NDF の承認の手順を案内する | 承認の後にキューへ入れ直す |
| `queue_check` | 識別子が違う | 承認の後にマージ先か起点の定義が変わった | `_definition_refusal` | 失敗にする | 同上 | 次の `ndf ci merge` が承認を求め直す |
| `queue_check` | 結び付いた承認が今は有効でない・設定の版が違う | キューへ入れた後に利用者が承認を取り消した・設定が変わった | `bound_void`・設定の版の比較（今の照合） | 失敗にする（今と同じ） | 同上 | 承認し直してキューへ入れ直す |
| `Lander._sync_definition_refusal` | 戻す PR が起点で消した定義を復活させる | squash の後に起点で定義を消した | `definition_merge` の `changes` | 戻す PR をマージしない | `stopped`（`definition_unapproved`）。本番まで届いた状態 | `ndf ci ask`・`ndf ci answer` の後に `release-steps merge` を打ち直す |
| `Lander._sync_definition_refusal` | 戻し先のキューの検査が必須でない・方式が `ALLGREEN` でない | 戻し先の規則の設定 | `definition_queue_problem` | 戻す PR をキューへ入れない | `stopped`（`definition_unapproved`）。規則を直すか人がマージする案内 | 規則を直して `release-steps merge` を打ち直すか、人がマージする |
| `Lander._production_definition_refusal` | 本番の PR に定義の承認の証跡が無い | `approval.via: review` でレビューだけがある・識別子が変わった | 証跡の数え上げ | 本番の PR を送らない | `stopped`（`definition_unapproved`）。`ndf ci ask`・`ndf ci answer` で承認する案内 | 承認の後に `release-steps merge` を打ち直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `queue_check` | 結び付いた承認の識別子がグループのコミットの値と同じなら通る | 定義に触れない項目は今と同じ。今のマージ先にはまだ無い定義を、先に並ぶ項目が足したグループでも、この項目が定義に触れなければ定義の承認を求めない | 識別子が違えば失敗。結び付きが無く証跡も無ければ、head に GitHub の承認のレビューがあっても失敗。識別子が同じでも、キューへ入れた後に結び付いた承認を取り消せば失敗。識別子が同じでも、承認の時点とキューの設定の版が違えば失敗。今のマージ先と PR の試しのマージでは定義が変わらなくても、グループの直前と直後で定義が変われば承認を求める |
| `group_definition_merge` | 直前と直後で定義の oid が違えば `changes` が真で、識別子は直後のコミットの値 | 直前と直後が同じなら偽 | 親か定義を読めなければ `changes` が真 |
| `_trail_entry` | `merge.actor: human` の設定で画面から入れた項目に、条件に合う行があれば見つける | — | 取り消された行・別の head の行・識別子が違う行は見つけない |
| `Lander._sync_definition_refusal` | 起点から運んだ定義を戻すだけなら止まらない | 定義に触れない戻す PR は規則の一覧を読まない | 起点で消した定義を復活させると止まる。キューの検査が必須でない戻し先では、証跡があってもキューへ入れない |
| `Lander._send_sync` | 戻す PR をキューへ入れると結び付けが書かれる | — | 初回の送信が本番ブランチの進みで断られ、新しい head が定義を復活させると、`_sync_again` の送り直しでも止まる。新しい head への結び付けは新しい head の承認で書く |
| `Lander._production_definition_refusal` | 定義の承認の証跡があれば送る | 定義を変えない本番の PR は今と同じ | `approval.via: review` でレビューだけがあり、定義の承認の証跡が無いと送らない |

## cross-review（`domains/crossreview/`）

満たす決定: 決定 8・9、受け入れ条件 10・14、I5

分け方の理由: 回答の `exempted` は、読み取りの段で形を確かめずに生の値のまま `judge_exemptions` へ渡す。読み取りで捨てると、形の違う値が人の目に届かない（設計書の「cross-review と cross-refactoring」）。PR へ書く文の伏せ方は、PR へ書く口（`cli._github_hub` の `Hub`）の 1 か所に、実行の始めに作った伏せ字の関数（`_Run.mask`）を置く。今の記録のコメントは `cli_report._publish` が `hub.clean` で組み、インラインの指摘は `threads.sync` が `threads.GitHubPort` で先に投稿する。どちらも `_Run.clean` を通らないので、`_Run.clean` だけに重ねると、指摘に引用された値がインラインの指摘と記録のコメントに残る。単独の `cross-review report` による再投稿も同じ口を使う。

定義を読めないときの公開: 定義が `unreadable` のときは、伏せる値（定義の `private`）が分からない。この状態で指摘を投稿すると、指摘に引用された未公開の接続先やアカウント名が PR の閲覧者に見える。そのため、通常の実行でも単独の `cross-review report` でも、自由記述（インラインの指摘・返信・記録のコメント・残った指摘の起票）を投稿しない。PR の既存のコメントとスレッドは書き換えず、そのまま残す。定義が `absent`（ファイルが無い）なら伏せる値が無いことが確かなので、これまでどおり投稿する。

保留した投稿の公開: 保留した投稿のうち、書いた時点の定義で伏せる値を確かめられるものは、利用者が操作しなくても、定義を読めるようになった後の起動が自動で投稿する（Value 1「ワークフロー上の課題で、利用者に操作を求めない」、Value 3「判断の要らない手順は仕組みが進める」）。

- 実行の始めに定義を読めず、`cause` が `query_failed` だったときは、レビューの担当を起動する前に `environments.current` をもう 1 回だけ打つ。読めれば、その定義で通常の実行として続ける。照会が増えるのは、初めの照会が失敗したときだけである
  - 理由: 指摘や返信などの自由記述には、書いた時点の定義の値が引用される。書き始める前に起点のコミットが分かっていれば、後から `private` の値が定義から消されても、そのコミットの定義で伏せられる。公開の直前に読み直しても、書いた時点の起点は分からない
- それでも読めなければ、この起動では自由記述を投稿しない。状態ファイルに保留の記録（`report_held`）を置き、公開済みの記録（`report_published`）を置かない。これまでも、`report_published` が今の状態と合わない状態ファイルは、同じ PR への次の `ndf cross-review run`（新しいラウンドでも、前回の収束を返す起動でも）が公開し直す（`cli._reusable_record`）。保留した投稿も、この既存の判定で次の起動が未投稿として拾い、下の表に従って扱う。自由記述はジャーナルと各ラウンドの記録に残るので、手元では失われない
- `report_held` には、`cause` と、保留した起動ごとの起点（実行の始めに GitHub から読めたブランチの名前とコミットの組）を置く。保留が続く間は、起動のたびに組を足す。起点のブランチの名前かコミットのどちらかを読めなかった起動では組を置かず、その起動で自由記述を書き足した指摘の行に、起点が分からない印（`start_unknown`）を付ける
  - 起点のコミットは、実行の始めの照会の応答だけから決める。後から時刻で推定しない。理由は 2 つある。`branches.base` が後から切り替わっていると、別のブランチの定義を読んでしまう。また、コミットの日時は、ブランチの先頭がそのコミットになった時刻を表さない。後でマージされたコミットの定義を、その時点の定義と取り違える
- 次の起動は、保留した投稿を公開する前に `environments.recheck_definitions` を 1 回打つ。`before` に最後に記録した起点の組を、`commits` に記録したすべてのコミットを渡し、今の起点の定義と、書いた時点の定義を読む。組が 1 つも無ければ、`environments.current` で今の定義だけを読む。投稿できるかは、次の表で決める

| 定義 | 読んだ結果 | 扱い |
| --- | --- | --- |
| 今の起点の定義 | `defined` か `absent` | 下の行へ進む |
| 今の起点の定義 | `unreadable` か照会の失敗 | 何も投稿せず、保留を続ける |
| 書いた時点の定義 | `mask_values` が値の並びを返す（`defined`・`absent`・値を取り出せた `definition_invalid`） | その起動の自由記述を投稿する。伏せる値は、今の定義と、書いた時点の定義すべての `mask_values` の和である |
| 書いた時点の定義 | `cause` が `query_failed` で `mask_values` が None | 何も投稿せず、保留を続ける |
| 書いた時点の定義 | `cause` が `definition_invalid` で `mask_values` が None（値を漏れなく取り出せない） | その起動で自由記述を書き足した指摘の行に `start_unknown` を付け、次の行と同じに扱う |
| 書いた時点の起点が分からない | 指摘の行に `start_unknown` がある | その行の自由記述は投稿せず、保留を続ける。起票もしない |

- `start_unknown` の付いた行は、後の起動でも自由記述を投稿しない。記録のコメントには、指摘の番号・重さ・直したか見送ったかと、「本文を書いた時点の未公開環境の定義を確かめられないため、本文を載せていない」という決まった文だけを載せる。ほかの行は、ふだんどおり投稿する。こうすると、1 回の照会の失敗で、その PR のレビューの記録がずっと投稿されなくなることを防げる
- 利用者に知らせるのは、本人の対応が必要な場合だけである。一時的な照会の失敗では、結果 JSON の `warnings` に「投稿を保留した。本文を載せられない指摘は、次の cross-review の起動が番号と重さだけを投稿する」と書き、操作を求めない。`start_unknown` の付いた指摘の番号と、本文が残っている状態ファイルのパスも添える。設定や定義の誤り（`settings_broken`・`base_missing`・`definition_invalid`）では、cross-refactoring の節の表の「利用者が直すもの」と同じ文で、何を直せばよいかを書く。直した後の起動は、上の表に従って投稿する。`cross-review report` を打てばその場で投稿を試せるが、打つことは投稿の条件ではない

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `reviewer_block`・`fixer_block` | `criteria_decide.py` | 変更 | `(focus: Sequence[str], scope: str, mvv: Optional[Snapshot] = None) -> list[str]` | 承認済みの MVV の有無によらずブロック `scope` を足す |
| `review_prompt` | `reviewing.py` | 変更 | 変えない | `run.scope` を `reviewer_block` へ渡し、結果の形に最上位の `exempted` を足す |
| `_fix_prompt` | `fixer.py` | 変更 | 変えない | `run.scope` を渡し、`findings` の各行と最上位に `exempted` を書けると示す |
| `ask` | `verify.py` | 変更 | 変えない | 判定役の指示にブロックを足す |
| `object_of` | `core/converge/participants.py` | 新設 | `(text: str, key: str) -> Optional[dict[str, Any]]` | 担当の出力の中で、`key` の値が配列の最後の object を、中身を落とさずに返す |
| `_SeatResult`・`_parsed_answer` | `seats.py` | 変更 | `_SeatResult` に `exempted: object = ()` を足す | 相手役の回答の最上位の `exempted` の生の値を取り出す。キーが無いときだけ空にする |
| `_fix_record` | `fixer.py` | 変更 | 変えない | 最上位の `exempted` の生の値をジャーナルへ、行ごとの生の値を `apply_fix` へ渡す |
| `FindingJournal.apply_fix` | `journal.py` | 変更 | `(items, handed, round_no, *, mvv=None, basis: Optional[ExemptBasis] = None) -> list[dict[str, Any]]` | 行の `exempted` に合わない要素があれば、`outcome`・`defer` によらずその指摘を `needs_user` の見送りにする。行には残す形だけを置く |
| `FindingJournal.ingest_exemptions` | `journal.py` | 新設 | `(self, exempted: object, basis: Optional[ExemptBasis], round_no: int) -> list[dict[str, Any]]` | 指摘に紐づかない `exempted` を突き合わせ、合わない組ごとに NDF の `needs_user` の見送りの指摘を 1 件作る。残す形の一覧を返す |
| `FindingJournal.revoke_exemptions` | `journal.py` | 新設 | `(self, revoked: Sequence[tuple[Optional[str], Mapping[str, Any]]], round_no: int) -> None` | 終わりの確かめで合わなくなった判定を、指摘の行なら `needs_user` の見送りに戻し、指摘に紐づかないものは NDF の指摘を作る |
| `_made_by_ndf` | `journal.py` | 変更 | 変えない | 当たらない判定の指摘（`EXEMPTION_KEY` を持つ行）を外し、根拠の確かめ直しで閉じない |
| `comment`・`result_outputs` | `report_decide.py` | 変更 | `result_outputs` に `exempted: Optional[ExemptView] = None` を足す | ジャーナルの行と各ラウンドの記録から、受理した行とそのコミットの組を集めて `ExemptView.of` でまとめる。記録のコメントと要約に `exempt_lines` を載せ、結果 JSON の `outputs.exempted` にまとまりの配列で置く |
| `_Run` と準備 | `drive.py` | 変更 | `_Run` に `definition: Definition`・`scope: str`・`basis: Optional[ExemptBasis]`・`mask: Optional[Cleaner]` を足す | 実行の始めに `environments.current` を 1 回打ち、読んだ定義から `masker(private_values(definition))` を 1 回だけ作って `mask` に置く。定義が `absent` なら伏せる値が無いので、何も変えない関数を置く。`unreadable` なら伏せる値が分からないので None を置く（上の「定義を読めないときの公開」）。実行の途中では作り直さない。`clean` を `run_log.redact` と `mask` の重ねにする。PR へ書く口を作るときは、この `mask` をそのまま渡す。`mask` が None なら、代わりに `withheld` を真にして渡す（`_github_hub` の `mask` の None は「自分で定義を読む」の意味なので、読めなかったことを別の引数で伝える） |
| `_github_hub` | `cli.py` | 変更 | 引数 `mask: Optional[Cleaner] = None` と `withheld: bool = False` を足す | PR へ書くすべての本文に `mask` を通す。`clean` は `publisher.guarded` の後に重ね、`threads.GitHubPort` と、残った指摘を起票する `Hub.leftovers` へも同じ関数を渡す。`mask` が None（単独の `cross-review report`）なら、最初に本文を書く前に `environments.current` を 1 回打ち、`masker` で 1 回だけ作った関数をその公開の間ずっと使う。`withheld` が真か、読んだ定義が `unreadable` なら、上の「定義を読めないときの公開」のとおり自由記述を投稿せず、保留の記録を状態ファイルに置く。状態ファイルに保留の記録があれば、`mask` の有無によらず、`current` の代わりに `recheck_definitions` を 1 回打ち、上の「保留した投稿の公開」の表に従って投稿する。伏せる関数は、表で決めた `mask_values` の和から 1 回だけ作る。`start_unknown` の付いた行は、本文を決まった文に替え、起票の対象から外す。保留した投稿を書き終えたら `report_held` を消す |
| `Hub.leftovers` | `cli.py` | 変更 | 変えない | 残った指摘を GitHub Issues か Redmine へ起票する前に、件名と本文の材料にする指摘の文を `mask` へ通す。伏せるのは、件名を切り出す前と、本文を組む前である（切り出した後に伏せると、値の途中で切れた部分が残る）。`GitHubIssues.redact` は既知の形の秘密を伏せる処理として、`mask` の後に重ねる |
| `threads.GitHubPort` | `threads.py` | 変更 | 引数 `mask: Cleaner = _same` を足す | 指摘のスレッド・返信・まとめたレビューの本文を、投稿の前に `mask` へ通す |
| `_final_recheck` | `drive.py` | 新設 | `(run: _Run) -> None` | 受け入れた当たらない判定が 1 件でもあれば `environments.recheck_definitions` を打ち、`unchanged` が偽のものを `revoke_exemptions` へ渡す |

- `ingest_exemptions`
  - 事後条件: 新しい行は `by` が NDF、`outcome` が見送り、`defer` が `needs_user`。本文は「当たらない判定が定義に合わない」と、`EXEMPT_ITEM` に合うときだけ番号を書く。`EXEMPTION_KEY` に番号と要素の内容の sha256 の先頭 16 桁を置き、同じ組の行があれば作らない
- `_final_recheck`
  - 事後条件: 結果を返す前に打つ。照会できなければ、受け入れた判定をすべて人へ戻す。名前と記述は `unchanged` の中で比べるだけで、どこにも書き出さない
  - 受け入れた判定は、ジャーナルの行と各ラウンドの記録が持つ残す形（番号と `commit`）から集める。`commit` が `run.definition.commit` と違うものは、そのコミットの定義を `recheck_definitions` の同じ照会で読んで比べる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| 実行の準備 | 定義を読めない | `current` が `unreadable` | `state` | レビューと修正は続ける（`basis` は None、ブロックに「読めない」、`mask` は None）。`query_failed` なら、担当を起動する前に 1 回だけ読み直す。それでも読めなければ PR・Issue・Redmine へ自由記述を書かず、保留の記録を置く（上の「定義を読めないときの公開」と「保留した投稿の公開」） | 当たらない判定はすべて合わない扱い。`query_failed` では結果 JSON の `warnings` に、投稿を保留したことと、本文を載せられない指摘の番号を書く。ほかの原因では、何を直せばよいかを書く | 同じ PR への次の `ndf cross-review run` が、既存の公開済みの判定で保留した投稿を拾い、「保留した投稿の公開」の表に従って投稿する。利用者の操作は、設定や定義を直すときだけ |
| 保留した投稿の公開 | 今の定義か、書いた時点の定義を今は読めない | 照会の失敗・今の設定か定義の誤り | `recheck_definitions` の None・`unreadable` | 何も投稿せず、保留を続ける | 実行の準備の行と同じ | 照会の失敗は次の起動が自動で続ける。設定や定義の誤りは、利用者が直した後の起動が続ける |
| 保留した投稿の公開 | 書いた時点の定義で伏せる値を、後からも確かめられない | 書いた時点の起点を読めなかった・その定義から値を漏れなく取り出せない | 行の `start_unknown`・`mask_values` の None | その行の自由記述だけを投稿しない。番号・重さ・結果と決まった文を載せる | 結果 JSON の `warnings` に、指摘の番号と、本文が残っている状態ファイルのパス | 打ち直しても自由記述は投稿されない。利用者の操作は必要ない |
| `ingest_exemptions`・`apply_fix` | 定義に合わない | 担当の思い込み・定義が無い | `judge_exemptions` | `needs_user` の見送りにする | 要約と記録のコメントに「定義に合わない」、承認ゲートの保留 | 人が判断する |
| `_parsed_answer`・`_fix_record` | `exempted` の形が違う | 担当の書き誤り | `judge_exemptions` | 生の値のまま渡し、合わない要素にする | 同上 | 同上 |
| `_final_recheck` | 照会できない・定義が変わった | GitHub・利用者が `ended` を入れた | `recheck_definitions` の None・`unchanged` の偽 | `needs_user` の見送りにする | 同上 | 同上 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `ingest_exemptions`・`revoke_exemptions` | `FindingJournal.ingest_citations`・`_next_id`・`_journal_row` | 読んだ | `_next_id` と `_journal_row` は使う。`ingest_citations` は使えない（見つからなかった指摘を「直した」へ戻すため） |
| `object_of` | `participants.listed_of` | 読んだ | 使えない（object でない要素を捨て、配列でない値に None を返す） |
| `_final_recheck` | `environments.recheck_definitions`・`environments_decide.unchanged` | 同じ設計 | 使う |
| PR へ書く文の伏せ方 | `_Run.clean`（`report_decide.Cleaner`、既定 `run_log.redact`）、`cli._github_hub` の `clean` と `publisher.guarded` | `grep -n "Cleaner\|guarded" src/ndf/domains/crossreview/*.py` | 使う（どれも `_Run.mask` を後ろに重ねる） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `reviewer_block`・`fixer_block` | 承認済みの MVV が無くてもブロックが載る（条件 10） | — | — |
| `apply_fix` | 合う行の `exempted` は結果どおりで、行に残す形が載る | — | 合わない行は `outcome` が `fixed` でも `needs_user` |
| `ingest_exemptions` | 合わない組で指摘を 1 件作る | 同じ組が再び来ても増えない | 指摘に紐づかない `exempted` を読み捨てない（I5） |
| `_parsed_answer`・`_fix_record` | 配列の `exempted` を読む | キーが無ければ空 | 文字列の配列と、配列でない値が `needs_user` の指摘と一覧に残る |
| `_final_recheck` | 起点が替わらなければ照会 1 回 | 起点が替わっても、新しい起点で有効で名前と記述が同じなら受け入れたまま | 環境に `ended` が付いた・同じ番号の対象が差し替わった・照会できないと `needs_user` |
| `comment` | 当たらない判定が残す形とリンクで載る（条件 14） | 空なら見出しを出さない | `private` の値を引用した指摘はその値だけが置き換わり、ほかの文は残る |
| `_github_hub`・`threads.GitHubPort`・`Hub.leftovers` | `private` の値を引用した指摘が、インラインの指摘・返信・記録のコメント・残った指摘の Issue と Redmine のチケットの件名と本文のどれにも載らない | 単独の `cross-review report` で再投稿しても載らない。定義の照会は 1 回の公開で 1 回だけ。定義が `absent` なら伏せずに投稿する | 定義を読めない（`unreadable`）ときは、通常の実行でも単独の `cross-review report` でも、インラインの指摘・返信・記録のコメント・起票のどれも投稿せず、PR の既存のコメントとスレッドを変えない。`query_failed` でも、担当を起動する前の読み直しが通れば、その回で投稿する。保留した後の次の `run` は、書いた時点の起点のコミットが記録にあれば、操作なしで保留した投稿を書く。保留した後に環境を定義から消しても、書いた時点の定義の `private` の値は投稿に載らない。書いた時点の定義が形に合わなくても、値を漏れなく取り出せれば、その値を伏せて投稿する。値を取り出せない定義のときと、起点のコミットを読めなかった起動の指摘（`branches.base` が後で切り替わった場合を含む）は、次の `run` でも自由記述が載らず、番号・重さ・結果と決まった文だけが載る。偽物の口で確かめ、子のプロセスを起動しない |

## cross-refactoring（`prompt_decide.py`・`items_decide.py`・`symbols_decide.py`・`report_decide.py`・`launch.py`・`drive.py`・`cli.py`）

満たす決定: 決定 8・9、受け入れ条件 10・14、I5

分け方の理由: 当たらない判定は項目の `reason` から分け、項目の欄 `exempted` に書かせる（設計書の「cross-review と cross-refactoring」）。担当の回答は、受け取った時点で 1 つの関数（`_ingest`）が当たらない判定を検証し、自由記述を伏せてから保存する。保存した状態には検証済みの値と伏せた文だけが残るので、状態から組むすべての出力（PR のコメント・完了の報告・結果 JSON・`ndf refactor state`）は、今の定義で重ねて伏せる 1 つの関数（`masked_view`）を通すだけでよい。判定は、計画を受けた直後と、項目の担当を起動するたびにその直前で定義と突き合わせる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `propose` | `prompt_decide.py` | 変更 | `(pr: int, touched: Touched, candidates: str = "", mvv: str = "", scope: str = "") -> str` | 提案の指示にブロックを足し、当たらないとした項目は `exempted` に書き、`reason` に環境の名前・接続先・アカウントを書かないよう示す |
| `plan` | `prompt_decide.py` | 変更 | `(pr: int, proposals: Sequence[Mapping[str, Any]], mvv: str = "", scope: str = "") -> str` | 計画の指示に同じブロックと同じ指示を足す。提案ごとに提案の番号（`P-<3 桁>`）を添え、計画の項目に採った提案の番号を必須の欄 `from` で返させる。提案の当たらない判定は、`_ingest` が検証した値を `exempt_text` で添える（合う要素は環境を番号にした文、合わない要素は値を引用せずに「定義に合わない」）。生の値はどこにも残っていないので、指示にも載らない |
| `add_tests`・`implement`・`fix` | `prompt_decide.py` | 変更 | 引数 `scope: str = ""` を足す | 項目の担当の指示に、ブロック・その項目で受理した当たらない判定・照合の手順を足す（下の「操作の直前の照合」）。ソースの変更（コミット）はこの照合の対象でなく、PR の既存の承認ゲートで扱う |
| `run` | `launch.py` | 変更 | 引数 `sanitize: Optional[Sanitizer] = None` を足す | 起動から回収までの出力を一時の置き場（`Dirs.raw`）に閉じ込め、`sanitize` を通した内容だけを永続のログと回収のファイルへ書く（下の「`_ingest` と `launch.run` の約束」） |
| `Dirs` | `launch.py` | 変更 | 欄 `raw: Path` を足す | 担当の生の出力の一時の置き場。実行の作業領域の下の `raw/` で、所有者だけが読める（0700） |
| `Sanitizer` | `launch.py` | 新設 | 型（`answer: Callable[[dict[str, Any]], dict[str, Any]]`・`text: Cleaner`） | 回答の検証と伏せ方、ログの文の伏せ方 |
| `_ingest` | `drive.py` | 新設 | `(run: _Run) -> Sanitizer` | 呼ばれた時点の `run.snapshot` を取り、回収までその値だけを使う。回答の項目と提案ごとに、まず元の `path`・`symbol` で範囲を照合し、その後に保存する値を作る（下の「回答の保存の形」）。`exempted` を `judge_exemptions(raw, snapshot.basis)` で検証済みの形に置き換え、`exempted_commit` に `snapshot.definition.commit` を置く。自由記述（`title`・`reason`・成立の判定の `reason`・`evidence`）を `run_log.redact` と `snapshot.mask` で伏せる。担当が自分で書いた `exempt_state`・`shown_path`・`shown_symbol` は捨て、NDF が作った値だけを置く。定義が `unreadable` の組で呼ばれることは無い（実行の始めに止めるため） |
| `resolve_symbol` | `symbols_decide.py` | 新設 | `(path: str, symbol: str, touched: Touched) -> Optional[str]` | 項目や提案の `symbol` を、構文解析で得た触る関数の名前の中の 1 つに解決する。解決できないか候補が 2 つ以上なら None（下の箇条） |
| `merge_proposals` | `items_decide.py` | 変更 | 変えない | まとめた提案に、並べた順の番号 `id`（`P-001` から）を振る。提案の検証済みの `exempted`・`exempted_commit` と、`_ingest` が作った表示用の値 `shown_path`・`shown_symbol` を引き継ぐ（既存のコピーは明示した欄だけなので、この 4 つを明示して足す）。同じ項目に複数の担当が提案したら、`exempted` はそれぞれの値を 1 つの配列に並べる |
| `plan_items` | `items_decide.py` | 変更 | `(planned, touched, proposals: Sequence[Mapping[str, Any]] = ()) -> tuple[list, list]` | 項目を組む欄の許可リスト（`PLANNED`）に `exempted`・`exempted_commit`・`from`・`shown_path`・`shown_symbol` を足す。`shown_path`・`shown_symbol` は、計画の担当の回答を採る経路では `_ingest` がその回答に作った値を、提案をそのまま項目にする経路では `merge_proposals` が引き継いだ提案の値を、最終の項目へ置く（担当が書いた値は `_ingest` が捨てているので、残るのは NDF が作った値だけである）。`exempt_state` は許可リストに入れず、計画の担当の出力から取り込まない。この関数だけが決めて置く。項目と同じ関数を指す提案の `exempted` を機械で足す。結び付けを確かめられない項目は `deferred` にする（下の箇条） |
| `masked_view` | `report_decide.py` | 新設 | `(state: Mapping[str, Any], outcome: str, clean: Cleaner) -> tuple[dict[str, Any], str]` | 状態の写しと停止理由（`outcome`）を作り、自由記述（項目と見送りの `path`・`title`・`symbol`・`reason`、入れ子の成立の判定の `reason`・`evidence`）と `outcome` を `clean` に通す。`path`・`symbol` は、表示用の値（`shown_path`・`shown_symbol`）があればその値を、無ければ保存した値（受け取った時点で伏せた値）を元にして `clean` に通す。保存時の伏せ字を引き継ぎ、その後に定義へ足された値も伏せるためである。元の状態は書き換えない |
| `_item_rows` | `report_decide.py` | 変更 | 変えない | 項目の `exempt_state` で理由の欄を決める（下の箇条） |
| `plan_comment`・`report` | `report_decide.py` | 変更 | `(pr, state, outcome, clean: Cleaner = _same, repo: str = "") -> str` | 初めに `masked_view(state, outcome, clean)` を通し、その写しと伏せた `outcome` から、項目の表・見送りの理由（`_skipped_lines`）・成立の判定（`_judge_lines`）を組む。`exempt_state` が `accepted` の項目だけを、受理したときのコミットごとに `ExemptView.of` でまとめて `exempt_lines` を足す |
| `_summary`・`_publish` | `drive.py` | 変更 | 変えない | 結果 JSON の項目と、停止理由を含む `outcome` を、`masked_view` を通した写しから取る。push の失敗の標準エラーなど、`finish.detail` に入る文も伏せる |
| `_state` | `crossrefactor/cli.py` | 変更 | 変えない | `ndf refactor state` が出す項目を、`masked_view(data, "", clean)` を通した写しから組む。`clean` は `run_log.redact` と、今の定義から作った伏せ字の関数の重ねである。今の定義は `environments.current` を 1 回打って読む（照会は `state` の 1 回の起動につき 1 回）。定義を読めなければ、保存時の伏せ字だけで出し、`warnings` に「定義を読めないため、保存した後に定義へ足された値は伏せていない」と書く |
| `Snapshot` | `drive.py` | 新設 | 型（`NamedTuple`: `definition: Definition`・`basis: Optional[ExemptBasis]`・`values: tuple[str, ...]`・`mask: Cleaner`）と `of(d: Definition, before: Optional[Snapshot] = None) -> Snapshot` | 定義・照合の基準・伏せる値と伏せ字の関数を、同じ 1 つの定義から組んだ組。4 つを別々に更新しない。`values` は `private_values(d)`。`mask` は `masker(values)` で作る。ただし `before` の `values` と同じなら `before.mask` をそのまま使い、作り直さない。組を作るのは、実行の始めに定義を読んだときと、`_recheck_item` の `ok`・`_recheck_adopted` の成功で組を置き換えるときだけである |
| `_Run` | `drive.py` | 変更 | 欄 `snapshot: Snapshot` を足す | 今の定義の組。置き換えるときは `Snapshot.of` で組んだ組を丸ごと入れ替える |
| 実行の処理 | `drive.py` | 変更 | 変えない | 実行の始めに `environments.current` を 1 回打ち、`run.snapshot` を置く。定義が `unreadable` なら、どの担当も起動せずに止める（下の「`_ingest` と `launch.run` の約束」）。`propose`・`plan`・項目の担当の指示へブロックを渡し、どの起動にも `launch.run(..., sanitize=_ingest(run))` を渡す（`_ingest` は起動の前に評価されるので、起動の時点の組が回収まで固定される）。計画を受けた後に結び付けを検査し、`exempted` に合わない要素がある項目は `exempt_state: unmatched` で `deferred` にしてから、`open` の項目だけを予算の選定へ渡す |
| `_recheck_item` | `drive.py` | 新設 | `(run: _Run, item: dict[str, Any]) -> Recheck` | 項目の担当（テストを足す・実装する・検証で直す）を起動する直前と、NDF がその項目のテストを打つ直前に、項目の当たらない判定を今の定義で確かめ直す。`Recheck` は `ok`・`revoked`・`unreachable` の 3 つの値の列挙（下の箇条） |
| `_items`・`_add_tests`・`_implement`・`_verify` | `drive.py` | 変更 | 変えない | 項目の実行点（担当の起動・足したテストの収集・足したテストの実行・検証）の入口で `_checkpoint` を通す。`revoked` なら起動もテストもせず、その項目の変更を `start` まで戻して `deferred` にする。`unreachable` なら起動もテストもせず、続きの位置を残して実行を止める。再開では `_items` は確かめを打たず、保存した実行点の入口から続ける（下の「`_recheck_item`」） |
| `_checkpoint` | `drive.py` | 新設 | `(run: _Run, item: dict[str, Any], point: str, carry: Mapping[str, Any]) -> Recheck` | 実行点の入口で `_recheck_item` を 1 回だけ打ち、`unreachable` なら `resume`（`point`・HEAD・`carry`）を項目に保存する |
| `_recheck_adopted` | `drive.py` | 新設 | `(run: _Run) -> None` | 実行全体でテストを打つ処理（フレーキーなテストの直しのテストの実行・最終ゲートの各周）の直前に、そのたびに、採った項目のうち `exempt_state` が `accepted` のものを 1 回の `recheck_definitions` でまとめて確かめる。すべて合えば、確かめで取得した今の定義で `run.snapshot` を `Snapshot.of(今の定義, run.snapshot)` に置き換える（照会は増えない）。最終ゲートの前に `private` の値が足されていれば、その後の担当の回収と出力はその値も伏せる。1 件でも合わなくなればテストを打たず、停止の種類 `needs_human`（既存の `contracts/causes/needs_human.json`）で止める。照会できなければテストを打たず、`github` で止める（打ち直すとこの確かめから続く）。該当する項目が 0 件なら照会しない |
| `_masker` | `drive.py` | 新設 | `(run: _Run) -> Cleaner` | 出力を組むときの伏せ方。`run_log.redact` と `run.snapshot.mask` の重ね。照会も、伏せ字の関数の作り直しもしない |

- `_ingest` と `launch.run` の約束
  - 理由: これまでの `agents._start` は、起動した時点から担当の標準出力と標準エラーを永続のログのファイル（`out`・`err`）へ直接書いていた。コードを書く担当は、生の回答を結果ファイル（`submit`）へ書く。`_collect_stdout` は取り出した回答もそのまま回収のファイルへ書く。担当が回答に写した認証情報は、回収した後にログを書き直しても、中断した実行のログ・標準エラー・回答を取り出せなかった出力に残る。Value 12「秘密をログ・結果・記録・コミットに書き出さない」に反する
  - この設計では、起動から回収までの出力を 1 つの保存境界の中に置く。境界の中は一時の置き場で、境界の外へ出すのは `sanitize` を通した内容だけにする
    - 境界の中: `Dirs.raw` の下の標準出力と標準エラー（`launch.run` は `agents.Launch` のログの置き場を `Dirs.raw` に向ける）、作業ディレクトリの `.cross_refactoring/` の結果ファイルと進捗ファイル。どれも追跡せず、コミットにも PR にも入らない（`.cross_refactoring/` は既存の `.gitignore` で無視される）。無進捗の監視は、これまでどおり境界の中のファイルを読む
    - 回収: 担当が終わったら、`launch.run` は境界の中の出力から回答を取り出し、`sanitize.answer` を通した回答だけを回収のファイル（`collect`）へ書く
    - 永続のログ（`dirs.logs` の `out`・`err`）には、担当が書いた本文（標準出力・標準エラー・進捗）を残さず、決まった形の記録（イベント）だけを JSON Lines で書く。どのイベントの値も、NDF が数えた値か、決まった値の集合から選んだ値である
      - `answer`: 回答を取り出せたか（真偽）と、取り出せた回答の要素の数
      - `cost`: 起動の費用（USD）。回収のときに境界の中の標準出力から `cost_decide.reported` で読む。読めなければ置かない。`launch.cost` はこのイベントを読む
      - `exit`: 監視の結果（`AgentState` の値）と終了コード
      - `warning`: 監視が見つけた警告の種類（`early_warnings` の `stderr`・`denials`、`sandbox_failed`、利用の上限）だけで、見つけた行は含めない
      - `stream`: 標準出力・標準エラー・進捗ファイルごとのバイト数と行数
    - `launch.run` が返す監視の結果（`AgentStatus`）の `detail` も、標準エラーの行を含めず、上の `warning` と同じ種類の名前に置き換える。`detail` は停止理由として状態と結果 JSON に入るためである
    - 理由: `sanitize.text` で伏せられるのは、既知の形の秘密と定義の `private` の値だけである。担当が標準エラーや進捗に写した、どちらにも当たらない認証情報は伏せられずに残る。本文を残さなければ、秘密の形によらず残らない
    - 後始末: 回収の後に、成否によらず境界の中のファイルを消す（`try`/`finally`）。プロセスごと止まって消せなかった残りは、次の `ndf refactor` の開始と再開の最初の処理で `Dirs.raw` を消し、`.cross_refactoring/` を `reset_results` で作り直して消す。残りが手元に残るのは次の実行までの間だけで、どの出力にも載らない
  - 事後条件: 永続のログ・回収のファイル・状態ファイルに残るのは、検証済みの `exempted`（`judge_exemptions` の形。合わない要素は番号と `matched: false` だけ）と、伏せた自由記述と、下の「回答の保存の形」の `path`・`symbol` と、決まった形のイベントだけである
  - 受け取った時点で伏せるので、再開の前に利用者が環境を定義から消しても、前の回の値は状態に残っていない。出力のときに過去の定義を読み直す必要が無く、照会は増えない
  - 実行の始めに定義を読めない（`unreadable`）ときは、伏せる値（定義の `private`）が分からない。担当の回答を伏せないまま状態ファイルへ保存すると、担当が題や理由に写した認証情報が、実行の後も状態ファイルを読める人に見える。そのため、どの担当も起動せずに実行を止める。止める種類と、利用者が何を直せば打ち直せるかは、`Definition.cause` で決める（下の表）。提案の前に止めるので、担当の費用はかからない。実行の途中で `run.snapshot` を置き換えるのは `_recheck_item` の `ok` と `_recheck_adopted` の成功だけで、どちらも読めた定義なので、途中で `unreadable` の組に替わることも無い

| `cause` | 原因 | 停止の種類 | 利用者が直すもの |
| --- | --- | --- | --- |
| `query_failed` | GitHub への照会の失敗（ネットワーク・認証・上限） | `github` | ネットワークの障害や利用の上限なら、解消した後に打ち直す。認証に失敗したなら、GitHub CLI の認証（`gh auth status`）を確かめて直してから打ち直す |
| `settings_broken` | 既定ブランチの `.ndf/project.json` が JSON として読めない | `invalid` | 既定ブランチの `.ndf/project.json` を直す PR をマージしてから打ち直す |
| `base_missing` | `.ndf/project.json` の `branches.base` が指す開発の起点のブランチが無い | `invalid` | 起点のブランチを作るか、`branches.base` を直してから打ち直す |
| `definition_invalid` | 起点の `.ndf/environments.json` が形に合わない（`problems_of` の理由） | `invalid` | `ndf records environments check` で理由を確かめ、定義を直す PR を起点へマージしてから打ち直す |

  - 停止理由には、上の表の「利用者が直すもの」の文を載せる。`invalid` の 3 つは打ち直しだけでは直らないので、`github` と同じ案内にしない
- 回答の保存の形（`path` と `symbol`）
  - 理由: `path` と `symbol` は、範囲の照合と担当への指示に元の値が必要である。一方で、これまでは範囲外の項目が見送りの行に元の値のまま残り、結果 JSON から読めた。照合の前に伏せると、伏せる値を名前に含む関数が解決できない。照合の後に伏せないと、担当が `path` に写した未公開の接続先が PR に載り、Value 17「インフラの実際の値をリポジトリ・Issue・PR・CI の記録に置かない」に反する
  - `_ingest` は、伏せる前の元の値で `symbols_decide.in_touched(entry, run.touched)` を打ち、その後に保存する値を次のように決める。`run.touched` は提案の前に PR の差分から作るので、起動の時点で決まっている
    - 範囲に入る `path`（`touched.symbols` か `touched.whole_files` にある）は、実行に元の値が必要なので元の値のまま保存する。PR の差分に載っているファイルの名前でも、`private` の値を含み得る
    - 範囲に入る `path` で、構文解析できたファイルの `symbol` が範囲に入るなら元の値のまま保存する。範囲に入る `symbol` は、差分から得た触る関数の名前と同じか、その一部である
    - 元の値のまま保存した `path` と `symbol` には、`run_log.redact` と `snapshot.mask` で伏せた表示用の値を `shown_path`・`shown_symbol` として並べて保存する。この 2 つは NDF だけが作る欄で、提案から計画の項目へは `merge_proposals` と `plan_items` が引き継ぐ（上の表）
    - それ以外（範囲外の `path`、範囲外の `symbol`、構文解析できないファイルの `symbol`）は、`run_log.redact` と `snapshot.mask` で伏せた値を保存する。伏せた値は範囲の照合に二度と当たらないので、範囲外の項目はそのまま範囲外として見送られる
  - 再開: 状態ファイルには上の値が残る。実行に必要な範囲内の `path` と `symbol` は元の値なので、再開した実行は状態ファイルからそのまま実行の対象を組める。`resolve_symbol` の照合も保存した値で同じ結果になる
  - 表示: すべての出力（PR のコメント・完了の報告・結果 JSON・`ndf refactor state`）は、同じ規則で `path`・`symbol` を出す。表示用の値（`shown_path`・`shown_symbol`）があればその値を、無ければ保存した値を元にし、`masked_view` で今の定義の伏せ字を重ねる。保存した時点で伏せた値は、その後に環境が定義から消えても伏せたまま残り、保存した後に定義へ足された値も伏せる。照合と実行は元の値を使い、表示だけが伏せた値を使う
    - 理由: 元の値を今の定義だけで伏せると、保存した後に定義から外れた値が再び表示される。表示用の値だけを出すと、保存した後に足された値が表示される。どちらの出力でも Value 17 が保護する値が見える
- 関数の解決（`resolve_symbol`）と提案との結び付け
  - 理由: これまで計画の指示に並ぶ提案には `exempted` が無く、`_planned` は計画の担当が返した項目を使う。計画の担当が `exempted` を省くと判定が消える。番号（`from`）だけで結ぶと、別の関数の提案の有効な番号を返したときに本来の判定が落ちる
  - 結び付けの目的は、提案の `exempted` を項目へ移し、移らなかった判定を落とさないことである。移す判定が無い項目では、結び付けを確かめず、これまでの範囲の検査（`split_by_touched`）だけで決める。ファイル単位で受け付ける構文解析できない言語のファイルと、クラス単位の提案も、これまでどおり実行される
  - 対象の検査（`_name_matches`）をそのまま使わない理由: `_name_matches` は範囲の検査のための緩い一致で、クラス名 `Worker` とメソッド `Worker.run` も一致とし、短い `run` は同じファイルの `Worker.run` と `Other.run` の両方に一致する。判定の付け先を決めるには、どの関数か 1 つに決まる必要がある
  - `resolve_symbol` の規則: `path` が `touched.symbols` にある（構文解析できた）ときだけ解決する。触る関数の名前の中で、`symbol` と同じ名前か、`symbol` が修飾の無い名前で最後の部分が同じ名前を候補にする。候補がちょうど 1 つならその名前、0 か 2 つ以上なら None。クラス名だけの `symbol` は、クラスの中のメソッドへは解決しない。`path` が `touched.whole_files` にある（構文解析できない）ときも None
  - 同じ関数とは: 項目と提案の `path` が同じで、`resolve_symbol` がどちらも同じ名前を返すこと
  - 関係する提案とは: 項目と同じ関数を指す提案と、項目の `from` が指す提案
  - 事後条件: 項目と同じ関数を指す提案を今回の提案からすべて集め、その `exempted` を項目の値に足す。計画の担当が `from` から一部を省いても、`exempted` を省いても、関数名を修飾しても、提案の判定は項目に残る
  - 項目は次の 2 つの場合だけ、`deferred`（理由「提案との結び付けを確かめられない」、`exempt_state: unbound`）にして実行しない。どちらにも当たらない項目は、これまでの範囲の検査だけで決める
    - 関係する提案のどれかが `exempted` を持ち、次のどれかに当たる
      - `from` が無い・空・今回の提案に無い番号を含む
      - `from` が指す提案に、項目と同じ関数を指さないものがある
      - 項目と同じ関数を指す提案が 1 件も無い
    - 判定の付け先を確定できない。同じ `path` に `exempted` を持つ提案があり、項目か、その提案の `symbol` を `resolve_symbol` で解決できない（構文解析できないファイル・候補が 2 つ以上）。解決できないと、その提案が関係する提案かどうかも決められないためである
  - 計画の担当が結果を出さず提案をそのまま項目にした経路では、提案自身の番号を `from` に置く
- 予算との順序: これまでの `_plan` は `plan_items` の戻り値をそのまま予算の選定（`budget_decide.select`）へ渡し、選定は項目の状態を見ずに見積りを差し引いていた。この設計では、結び付けの検査と当たらない判定の突き合わせを済ませ、`open` の項目だけを予算の選定へ渡す。`deferred` にした項目は見積りを持たせず、理由を付けたまま `items` に残すので、完了の報告の見送りの理由に載る
- 判定の状態（`exempt_state`）と表示
  - 項目の `exempted` は、受理したときの判定の記録として残し、書き換えない。判定と結び付けの状態は別の欄 `exempt_state` で持つ。この欄は `plan_items` と `_recheck_item` だけが置き、計画の担当の出力からは取り込まない。値は次の 4 つ
    - `accepted`: `exempted` のすべての要素が定義に合った
    - `unmatched`: `exempted` に定義と合わない要素がある
    - `unbound`: 提案との結び付けを確かめられない（上の箇条）。`exempted` の有無によらず置き、`unmatched` より先に判定する
    - `revoked`: 受理した後に、判定が今の定義に合わなくなった
  - `exempted` を持たず、結び付けの失敗にも当たらない項目は欄を持たない
  - `_item_rows` の理由の欄は次のとおり。`accepted` は `exempt_text` の文だけで、`reason` を載せない。`unmatched` は固定の文「当たらない判定が定義に合わないため見送った」と、形に合う番号（C1〜C4）だけ。`unbound` は固定の文「提案との結び付けを確かめられない」。`revoked` は固定の文「当たらない判定が今の定義に合わなくなったため見送った」。`unmatched`・`unbound`・`revoked` の判定は、受理した判定の一覧（`exempt_lines`）に載せない
  - 理由（`unbound` を分ける）: 結び付けの失敗を定義との不一致の文で出すと、PR の読み手は、計画と提案の対応を直すべき項目を、環境の定義を見直すべき項目と取り違える
  - 理由: 実行の直前に失効した項目の判定を受理済みとして載せると、PR の読み手は、公開済みになった環境への判定が今も有効だと取り違え、見送った理由も読めない
- `_recheck_item`
  - 理由: 項目の実行は、テストを足す担当・実装する担当・検証で直す担当が順に動き、時間がかかる。1 回目の起動の前に 1 度だけ確かめると、テストを足している間に利用者が環境を公開済みにしても、後の担当は古い判定のまま動く
  - 事後条件: `exempted` を持たない項目と、`exempt_state` が `accepted` でない項目は照会せずに `ok`。持つ項目は `environments.recheck_definitions` を打つ。`commits` には、項目の `exempted_commit` が `run.snapshot.definition.commit` と違うときにそれを渡す。結果は次の 3 つ
    - `ok`: 照会でき、`unchanged` がすべて真。`run.snapshot` を `Snapshot.of(今の定義, run.snapshot)` で丸ごと置き換える。定義・照合の基準・伏せる値が別々の時点の値にならない。すでに起動した担当の `_ingest` は、起動の時点の組を持ったまま回収する
    - `revoked`: 照会でき、`unchanged` に偽がある。`exempt_state` を `revoked` にし、項目を `start` まで戻して `deferred` にする
    - `unreachable`: 照会できない（`recheck_definitions` の 1 つ目が None・受理したときの定義が戻らない・戻った定義が `unreadable`）。失効はまだ確定していないので、項目の変更は戻さない。項目の状態は `open` のまま、続きの位置 `resume` を項目に保存し、実行を停止の種類 `github`（既存の `contracts/causes/github.json`。打ち直しで直る GitHub の失敗）で止める
  - 確かめる位置（実行点）: 項目の中で担当を起動する所と、NDF がテストのコードを動かす所を、それぞれ 1 つの実行点とする。テストのコードを動かす関数（`collect.collected`・`verify.tests_failing`・`verify.failing`・`verify.at_commit`）の呼び出しは、1 回ごとに 1 つの実行点である。テストの収集もテストのモジュールを読み込んでコードを動かすので、実行とは別の実行点にする。失敗の帰属を決める `_attribute` は、起点のコードでの実行（`verify.at_commit`）と、落ちたテストの打ち直し（`verify.failing`）の 2 回テストを動かすので、それぞれを実行点にする。`_recheck_item` を打つのは、実行点の入口に置く 1 つの関数 `_checkpoint(run, item, point, carry)` だけで、1 つの実行点で 1 回だけ打つ。`revoked` と `unreachable` では、その実行点の処理（起動・収集・実行）をしない

| 実行点（`point`） | 入口の場所 | `resume` に残す値（`carry`） |
| --- | --- | --- |
| `add-tests` | `_add_tests` がテストを足す担当を起動する前 | 無し |
| `collect` | `_add_tests` が足したテストを収集する（`collect.collected`）前 | 足したテストの番号の一覧（下の箇条） |
| `run-added` | `_add_tests` が足したテストを直す前のコードで打つ（`verify.tests_failing`）前 | 足したテストの番号の一覧 |
| `run-added-start` | 上の実行で落ちたテストを、`_attribute` が項目の起点のコードで打つ（`verify.at_commit`）前 | 足したテストの番号の一覧、終わった実行で落ちたキー |
| `run-added-again` | `_attribute` が落ちたテストを打ち直す（`verify.failing`）前 | 足したテストの番号の一覧、終わった 2 回の実行で落ちたキー |
| `implement` | `_implement` が実装する担当を起動する前 | 無し |
| `verify` | `_verify` が検証を打つ（`_own_failures` の `verify.failing`）たびに、その前 | 検証の履歴（`history`）と直しの回数 |
| `verify-start` | 検証で落ちたテストを、`_attribute` が項目の起点のコードで打つ前 | 検証の履歴、直しの回数、この周の検証で落ちたキー |
| `verify-again` | `_attribute` が落ちたテストを打ち直す前 | 検証の履歴、直しの回数、この周の終わった 2 回の実行で落ちたキー |
| `fix` | `_verify` が検証で直す担当を起動するたびに、その前 | 検証の履歴、直しの回数、落ちたキー |

  - 終わった実行の結果を引き継ぐ: `carry` の落ちたキーは、同じ周の中で終わった実行の結果である。再開すると、保存した実行点から続け、終わった実行は打ち直さない
  - 落ちたキーの保存の形: 落ちたキーはテストのファイル単位で、項目の差分に入るファイル（担当が足したり変えたりしたファイル）の名前を含み得る。そのため、`carry` と、項目に保存する検証の履歴（`history`・`inherited`）には、差分に入るファイルを下の「足したテストの一覧」と同じ差分の一覧の中の番号で置く。差分に入らないファイルは、項目の起点より前からリポジトリにあるファイルで、担当が付けた名前ではないので、パスのまま置く。実行に使うときは、照合した HEAD が今と同じことを確かめて番号からパスへ戻す。完了の報告や結果 JSON に出すときは、パスへ戻した後に `masked_view` で伏せる
  - 足したテストの一覧: 担当が返した `tests` の値は、パスのままでは保存しない。ファイル名に定義の `private` の値や認証情報が入っていると、差分との照合を通ってもそのまま残るためである
    - 照合: `_ingest` が回収のときに 1 回だけ、項目の起点（`start`）から HEAD までに追加か変更されたファイルの相対パス（`git diff --name-only`。並びは git の出力のまま）を取る。担当が返した値のうち、`::` より前の部分がそのどれかに一致するものだけを採る。一致しない値は捨て、件数だけを数える
    - 保存: 回収のファイル・状態・`carry` には、採ったファイルの差分の一覧の中の番号（0 から）と、照合した HEAD だけを置く。パスは置かない
    - 実行: `_ingest` は、番号から組んだパスの一覧を実行の中の値（`run.added_tests` の項目の番号のキー）として持ち、`_add_tests` はそれを使う。同じ項目の差分を取り直さない。再開で実行の中の値が無いときだけ、保存した HEAD が今の HEAD と同じことを確かめてから差分を 1 回取り直し、番号からパスを引き直す。HEAD が違えば、これまでどおり項目を起点まで戻す
    - 表示: 停止理由（「足したテストが全体の実行に収集されない: …」など）にパスを書くときは、`masked_view` が伏せた写しから出す

  - 再開の扱い: `resume` は、実行点の名前・そのときの HEAD・上の表の値を持つ。再開では、計画を飛ばした後に `_items` が途中の項目を次のように扱う。`_items` 自身は確かめを打たない
    - `resume` を持ち、保存した HEAD が今の HEAD と同じ項目は、`start` まで戻さず、保存した実行点の入口から続ける。入口の `_checkpoint` が確かめを打つので、同じ実行点のための照会は 1 回だけである。終わった工程（足したテストなど）はやり直さず、`carry` の値を引き継ぐ。`collect` と `run-added` からは、保存したテストの一覧で収集か実行から続け、担当を起動し直さない。`revoked` なら `start` まで戻して `deferred` にし、`unreachable` ならもう一度同じ位置で止める（Value 3「版上げ・再起動・セッションの入れ替えをまたいでも、進行中の作業と人の回答は失われず、止まった所から続く」）
    - `resume` を持たない途中の項目と、HEAD が保存したものと違う項目は、これまでどおり `start` まで戻し、最初の実行点から続ける。HEAD が違うと、保存した位置の後に何が足されたか分からないためである
    - 積まれたフレーキーなテストの直しとの順序: これまでの `_items` は、途中の項目を起点まで戻した後、新しい項目を始める前に `_flaky_fix` を打ち、項目の起点（`start`）を直しの後の HEAD へ置き直していた。`resume` から続ける項目は起点まで戻さないので、先に直しを打つと、直しのコミットが項目の起点より後に入る。その後で項目が `revoked` や検証の失敗で起点まで戻ると、直しのコミットも作業ブランチから外れる。そのため、`resume` から続ける項目があるときは、`_flaky_fix` を打たずに、保存した `start` のままその項目を閉じる（採る・戻す・見送る）。積まれた直しは、項目を閉じた後のこれまでの位置（ループの各項目の後の `_flaky_fix`）で打つ。`resume` から続ける項目の `start` は置き直さない
    - 戻す前に状態を `deferred` に変えない。変えると `next_open` がその項目を見つけず、途中のコミットが残って最終ゲートから PR へ送られる
  - NDF が打つテストの前の確かめ: 担当が終わった後に環境が公開済みになると、外部の資源を変えるテストを NDF 自身が承認なしに打つことになる。項目のテストは上の表の `collect`・`run-added`・`verify` の実行点で確かめる。実行全体でテストを打つ処理は、テストを打つたびに、その直前で `_recheck_adopted` が採った項目をまとめて確かめる。対象は次のとおり
    - フレーキーなテストの直しが打つテストの実行のそれぞれ
    - 最終ゲートの各周。CI を待つ経路（`final_gate.run_gate`）では、各周の push（`send`）の前に確かめる。push が CI のテストを動かすためである。手元の経路（`local_gate.run_local_gate`）では、テストを動かす実行ごとにその前で確かめる。1 つの周の中で、変更後の HEAD のテスト（`gate.test`）と、落ちたときに取得した先頭で打つ比べのテスト（`_compare` の中の `gate.baseline`）の 2 回テストを動かすので、それぞれの前で確かめる。どちらの経路も、最終ゲートの直し（`_final_fixer`）の後の周を含む。2 つの関数に引数 `before_tests: Callable[[], None]` を足し、`_final` と `_final_local` が `_recheck_adopted` を渡す
    - 最終ゲートの中で照会できずに止まったときは、止まった周から続ける。これまで、止まった最終ゲートは打ち直すと最初の周から回し直していた（ https://github.com/devbasex/ai-plugins/issues/5335 ）。照会の失敗でも同じにすると、直しの後の周で止まった場合に周の番号と直しの回数の上限が初めに戻る。そこで、`before_tests` が照会できずに止まったときは、最終ゲートの記録（`run.state["final"]`）を状態 `recheck_unreachable` にし、止まった周の番号・そのときの HEAD・使った直しの回数・止まった実行（`head` か `baseline`）を置く。`baseline` で止まったときは、同じ周で終わった変更後の HEAD のテストで落ちた suite と、比べる先のコミット（取得した先頭 `tip`）と、テストの定義の識別子（`found.digest`）も置く。手元の経路は打ち直すと先頭を取得し直し、その先頭からテストの定義を読み直すので、`baseline` から続けるのは、取得し直した先頭と読み直した定義の識別子がどちらも保存した値と同じときだけにする。どちらかが違えば、保存した suite の番号は別の定義の結果なので使わず、その周の変更後の HEAD のテストからやり直す。打ち直したとき、記録がこの状態で HEAD が同じなら、`run_gate` と `run_local_gate` に引数 `resume_at`（周の番号と止まった実行と、終わった実行の結果）を渡し、止まった実行の確かめから続ける。同じ周で終わった実行は打ち直さない。直しの回数の上限は、残りの回数（`max_fix` − 使った回数）になる。HEAD が違えば、これまでどおり最初の周から回し直す。ほかの停止の記録の扱いは変えない
  - 操作の直前の照合: ソースの変更は PR の承認ゲートで人が見るので、起動の直前の確かめで足りる。担当が作業の中で承認が必要な操作（C1〜C4 に当たる操作。未公開環境の資源の削除など）を行う場合は、起動の直前から操作までの間にも定義が変わり得る。項目の担当への指示（`add_tests`・`implement`・`fix` の行）には、次の入力と約束を載せる。最終ゲートの直しとフレーキーなテストの直しの担当への指示にも、採った項目すべての判定を入力にして同じ約束を載せる。これらの担当が新しく加えようとする操作も、受理した判定に当たらなければ行わない
    - 入力: その項目の `exempt_state` が `accepted` の `exempted` の要素ごとの `exempt_text`（C の番号・環境の番号・対象の番号・`operation`）と、受理したときの定義のコミット（`exempted_commit`）
    - 約束: 承認が必要な操作は、操作の直前に `ndf records environments recheck --commit <exempted_commit> --environment <番号> --target <番号>` を打ち、`outputs.environments.unchanged` が真のときだけ行う。操作が入力のどの要素にも当たらない（C の番号・環境・対象・`operation` のどれかが違う）とき、受理した判定が無いとき、照会できないとき、`unchanged` が偽のときは、操作せずに止まり、結果に `needs_user` を返す
    - `environments current` の今の値だけでは、起動の後に同じ番号の対象が別のものに差し替わったかを比べられない。受理したときの定義と比べる参照コマンドを使うのはこのためである
    - 項目の担当が `needs_user` を返した項目は `revoked` と同じく戻して見送る。最終ゲートの直しとフレーキーなテストの直しの担当が `needs_user` を返したら、`needs_human` で止める
    - 判定を持たない項目で、担当が承認の必要な操作を含むテストを書き、NDF がそれを打つ場合は、この PR の前からある問題で、この設計の範囲の外である（ https://github.com/devbasex/ai-plugins/issues/5658 ）
  - 副作用: `exempted` を持つ `accepted` の項目で、実行点 1 つにつき GraphQL 1 回。確かめの間に起点が替わっていれば 2 回（`recheck_definitions` の契約）。項目 1 件の実行点の数は、`add-tests`・`collect`・`run-added`・`implement` の各 1 回、`run-added-start`・`run-added-again` の各 1 回まで（落ちたテストがあるときだけ）、`verify`（`max_fix` + 1 回まで）、`verify-start`・`verify-again`（落ちたテストがある周だけ、各周 1 回まで）、`fix`（`max_fix` 回まで）の合計である。照会できずに止まった実行を再開しても、同じ実行点の照会は入口の 1 回だけである。`_recheck_adopted` は該当する項目があるときに、フレーキーなテストの直しのテストの実行ごとと、最終ゲートの周ごとに 1 回。担当が操作の前に打つ参照コマンドは、承認が必要な操作 1 回につき 1 回。持たない項目と、該当する項目が 0 件の実行では増えない
- 照会の組み方は次の 3 案を比べ、案 C を採った。案 A と B は、時間のかかる担当の作業の途中で環境が公開されても拾えない

| 案 | 照会の回数 | 拾える変化 |
| --- | --- | --- |
| A: 再開の始めに、実行の始めの `current` の値を使い、受理したコミットの定義だけを 1 回で読む | 再開 1 回につき、受理したコミットが今と違えば 1 回 | 中断の間の変化だけ |
| B: 項目の 1 回目の起動の直前に `recheck_definitions` を打つ | 該当する項目 1 件につき 1 回（起点が替われば 2 回） | 計画の後・中断の間の変化。同じ項目の後の担当が動く間の変化は拾えない |
| C: 項目の担当を起動するたびに、その直前に `recheck_definitions` を打つ（この設計） | 該当する項目の起動 1 回につき 1 回（起点が替われば 2 回） | B に加えて、同じ項目のテストを足す・実装する・直す担当の間の変化 |

- 読んだ定義を持ち越さない理由（Value 8「正本の外に写した値は、読む速さや費用を実測した根拠を設計文書に書いてから足される」）
  - 2026-12-11 に、ai-plugins の既定ブランチの設定を読む GraphQL の照会を、過去のコミット 3 件の同じファイルを足した場合と足さない場合で 5 回ずつ測った。足さない場合は 378〜442 ミリ秒（中央値 387）、足した場合は 441〜836 ミリ秒（中央値 483、最も遅い 836 は 1 回目）だった。rate limit の費用はどちらも 1 だった
  - `_recheck_item` は過去のコミットを今の定義を確かめる同じ照会に載せるので、照会の回数は持ち越しの有無で変わらない。持ち越して省けるのは 1 回あたり数十ミリ秒で、数分から数十分かかる担当の作業に比べて小さい。そのため、読んだ定義をコミットごとに実行の中で持ち越す仕組みは足さない
  - 伏せ方は回答を受け取った時点で決めるので、出力のために過去の定義を読む照会はもともと無い。初回の実行の途中で起点の先頭が進んでも、伏せるための照会は増えない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| 実行の処理 | 定義を読めない | 照会の失敗・設定の誤り・起点のブランチが無い・定義の形の誤り | `current` の `state` が `unreadable`、原因は `cause` | どの担当も起動せずに実行を止める | `stopped`（`query_failed` は `github`、ほかは `invalid`）。停止理由に直すもの | 「`_ingest` と `launch.run` の約束」の表のとおり |
| `launch.run` | 実行が途中で止まった | 中断・プロセスの終了 | 次の `ndf refactor` の開始と再開 | 最初に `Dirs.raw` を消し、`.cross_refactoring/` を作り直す | — | 残りは次の実行までの間だけ手元にあり、どの出力にも載らない |
| 実行の処理 | 定義に合わない | 担当の思い込み | `judge_exemptions` | その項目を実行せずに `deferred`（`exempt_state: unmatched`） | 計画のコメントに「当たらない判定が定義に合わないため見送った」と番号 | 人が判断する |
| `plan_items` | 提案との結び付けを確かめられない | 関係する提案が `exempted` を持つのに `from` が欠けている・食い違う。`exempted` を持つ提案と同じファイルで、構文解析できない・同じ名前の候補が複数 | `from` の検査・`resolve_symbol` が None | その項目を実行せずに `deferred`（`exempt_state: unbound`） | 見送りの理由「提案との結び付けを確かめられない」 | 人が判断する |
| `_recheck_item` | 定義が変わった | 利用者が `ended` を入れた・環境を消した | `unchanged` の偽 | 項目を `start` まで戻して `deferred`（`exempt_state: revoked`） | 計画のコメントと完了の報告に「当たらない判定が今の定義に合わなくなったため見送った」 | 人が判断する |
| `_recheck_item` | 照会できない | GitHub の一時的な失敗 | `recheck_definitions` の結果 | 項目の変更を戻さず `open` のまま残し、`resume`（止まった工程と HEAD）を保存して実行を止める | `stopped`（`github`） | 打ち直すと確かめを打ち直し、成功すれば止まった工程から続く |
| `_recheck_adopted` | 定義が変わった・照会できない | 項目の後に利用者が環境を公開済みにした・GitHub の一時的な失敗 | `unchanged` の偽・`recheck_definitions` の結果 | テストを打たずに止める。最終ゲートの中なら、照会できないときに周の番号・HEAD・使った直しの回数を記録に置く | `stopped`（`needs_human`・`github`） | 定義が変わったなら人が判断する。照会できないなら打ち直すと、止まった周から続く |
| 項目の担当 | 操作の直前に定義が変わった・判定が無い・照会できない | 起動の後に利用者が環境を公開済みにした・同じ番号の対象を差し替えた | `ndf records environments recheck` の `unchanged` の偽・入力の判定に当たらない | 操作しない。`needs_user` を返す | 項目は `revoked` と同じく見送り | 人が判断する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `launch.run`・`_ingest` | 回収のファイルと状態には、検証済みの `exempted` と伏せた自由記述だけが残る | 費用の行は書き直した後のログからも読める | 担当が `exempted` の知らない欄に独自の形の認証情報を書いても、標準出力と標準エラーのログ・回収のファイル・状態のどれにもその値が残らない。標準エラーと進捗に書いた値も、ログと停止理由に残らない。ログはイベントだけで、費用は `cost` のイベントから読める。監視の途中で止めた起動の生の出力は、次の実行の開始で消える。実行の始めに定義が `unreadable` なら、提案の担当を起動せずに止まる |
| `_ingest` | 範囲に入る `path` と `symbol` は元の値で保存され、再開した実行がその値で項目を実行できる | `private` の値を名前に含む関数でも、元の値で照合して解決する | 範囲外の `path`・構文解析できないファイルの `symbol` に `private` の値を写すと、状態にも見送りの行にもその値が残らない。起動の後に `run.snapshot` が置き換わっても、回収は起動の時点の定義で検証し、そのコミットを `exempted_commit` に置く |
| `resolve_symbol` | 構文解析できたファイルで、`run` が `Worker.run` だけに解決する | 名前を修飾した `Worker.run` と修飾しない `run` が同じ名前に解決する | 同じファイルに `Worker.run` と `Other.run` があれば `run` は None。クラス名 `Worker` はメソッドへ解決しない。構文解析できないファイルは None |
| `merge_proposals`・`plan_items` | 提案の `exempted` が、同じ関数を指す提案の照合で項目まで残る | 同じ項目を 2 つの担当が提案すると、両方の値が並ぶ。計画の担当が関数名を `run` から `Worker.run` へ修飾しても提案の値が残る。2 つの提案を 1 つの項目に統合し、`from` から片方を省いても、省いた提案の値も残る | 計画の担当が `exempted` を省いた項目でも、定義に合わない提案の判定で `deferred` になる。`from` が無い・空・知らない番号を含む項目、別の関数の提案の有効な番号を返した項目、`exempted` を持つ提案と同じファイルで判定の付け先を確定できない項目は `deferred`（`exempt_state: unbound`）で実行しない。計画の担当が `exempt_state` を返しても取り込まない |
| `plan_items`（判定を持たない実行） | どの提案も `exempted` を持たなければ、`from` が無い項目・2 つの関数の提案をまとめた項目も、これまでの範囲の検査だけで実行される | 定義の無いプロジェクトで同じ | 構文解析できない言語（Go など）のファイルへの項目と、クラス `Worker` への提案（触ったのは `Worker.run`）を、`exempted` が無ければ見送らない |
| 予算の選定 | `deferred` の項目を除いた `open` の項目だけで予算を使う | 予算が正常な項目の見積りの合計ちょうどのとき、正常な項目がすべて予算に入る | `deferred` の項目は見積りを持たず、完了の報告の見送りの理由に残る |
| `_recheck_item` | 受理したときと今の定義で、環境が有効で名前と記述が同じなら起動する | `exempted` を持たない項目は照会しない | テストを足した後、実装の担当を起動する前に環境が公開済みになると、実装の担当を起動せず、テストのコミットを `start` まで戻して `revoked` で見送る。担当が終わった後、収集の前・収集の後で実行の前・検証の前のどれで公開済みになっても、NDF はその収集や実行をせずに見送る。実装の担当の起動の前に照会できないと、足したテストのコミットを残したまま止まり、打ち直すと確かめが成功した後に実装の担当から続く |
| `_add_tests` の足したテストの一覧 | 担当が返した `tests` のうち、差分のファイルに当たる値だけが収集と実行に使われる。差分の取得は回収のときの 1 回だけ | `tests/test_a.py::test_x` はファイル `tests/test_a.py` の番号として残る。再開で実行の中の値が無いときだけ差分を取り直す | 差分に無いパスや認証情報を `tests` に書いても、回収のファイル・状態・`carry`・停止理由のどれにも残らない。`private` の値を名前に含むファイルを足しても、回収のファイル・状態・`carry` にはパスが残らず、停止理由ではその値が伏せられる |
| 落ちたキーの保存 | 足したテストのファイルが落ちると、`carry` と `history` には差分の一覧の番号が置かれ、再開でパスへ戻して打ち直せる | 項目の起点より前からあるファイルはパスのまま置かれる | 認証情報を名前に含むテストのファイルが落ちて止まっても、状態ファイルにその名前が残らない |
| `_attribute` の実行点 | 起点のコードでの実行と打ち直しの前にも確かめる | 落ちたテストが無ければ、この 2 つの実行点を通らず照会も増えない | 最初の検証の実行の後に環境が公開済みになると、起点のコードでの実行も打ち直しもせずに見送る。照会できずに止まった実行を再開すると、終わった実行の落ちたキーを引き継ぎ、打ち直さない |
| 最終ゲートの再開 | — | — | 直しの後の周の push の前に照会できずに止まった実行を打ち直すと、HEAD が同じなら同じ周から続き、直しの回数の上限は残りの回数になる。HEAD が違えば最初の周から回し直す。手元の経路で、変更後の HEAD のテストの後に環境が公開済みになると、比べのテストを打たずに止まる。比べのテストの前に照会できずに止まった実行を打ち直すと、変更後の HEAD のテストを打ち直さず、比べのテストの確かめから続く。打ち直す前にリモートの先頭が進んだか、テストの定義が変わったときは、その周の変更後の HEAD のテストからやり直す |
| `_items` と積まれた直し | — | — | `resume` から続ける項目がある再開では、項目を閉じるまで `_flaky_fix` を打たない。項目が起点まで戻っても、直しのコミットは作業ブランチに残る |
| `_items` の再開 | 中断の前に項目がコミットを残し、再開の前に環境が公開された場合、項目は `start` まで戻されてから `deferred` になり、そのコミットは作業ブランチに残らない | `resume` を持つ項目で HEAD が保存したものと違えば、`start` まで戻してからやり直す | 収集の前に照会できずに止まった実行を打ち直すと、テストを足す担当を起動し直さず、保存したテストの一覧で収集から続く。実行の前に止まった場合は、収集を飛ばして実行から続く。どちらも、再開で打つ照会は実行点の入口の 1 回だけである |
| `_recheck_adopted` | 該当する項目が 0 件なら照会しない | — | 採った項目の環境が最終ゲートの前に公開済みになると、最終ゲートのテストを打たずに `needs_human` で止まる。最終ゲートの直しの間に公開済みになると、直しの後の周の push とテストの前に止まる |
| `propose`・`plan`・`add_tests`・`implement`・`fix` | 承認済みの MVV の有無によらずブロックが載る（条件 10）。`plan` の提案の一覧に、提案の番号と、環境を番号にした当たらない判定の文が載る。項目の担当の指示に、受理した判定の文・`exempted_commit`・操作の直前に `ndf records environments recheck` で照合する約束が載る。判定が無い項目の指示には、承認が必要な操作をせずに `needs_user` を返す約束が載る | `scope` が空なら載せない（呼び出し元は空を渡さない） | 提案の `exempted` に未公開の環境名や知らない欄の値を入れても、指示にその値が載らず「定義に合わない」と載る |
| `_item_rows`・`plan_comment`・`report` | `accepted` の項目は残す形の文だけが載り、`reason` が載らない（条件 14） | `exempted` が無ければ今の行と同じ | `revoked`・`unmatched`・`unbound` の項目はそれぞれの固定の見送りの文が載り、受理した判定の一覧に載らない。`exempted` を持たずに結び付けに失敗した項目は「提案との結び付けを確かめられない」と載り、定義に合わない文は載らない。`private` の値（`000000000000`・`app.example.test`）を `reason`・見送りの理由・成立の判定の理由に写した項目でも、計画のコメントと完了の報告にその値が載らない。push の失敗の標準エラーに `private` の値が入った停止理由でも、その値が載らない |
| `_summary`・`_state` | — | — | `private` の値を題・理由・`symbol`・成立の判定に写した項目でも、結果 JSON と `ndf refactor state` の出力にその値が載らない。構文解析できない言語のファイルでファイル単位に受け付けた項目の `symbol` と、範囲外で見送った行の `path` でも同じ。保存した後に環境を定義から消しても、結果 JSON・PR のコメント・`ndf refactor state` のどれにも保存時に伏せた値が戻らず、保存した後に定義へ足した値はどれでも伏せる。計画の担当の回答を採る経路と、提案をそのまま項目にする経路の両方で、最終の項目に `shown_path`・`shown_symbol` が残る。`_state` の照会は 1 回の起動につき 1 回 |
| 実行の処理 | 合う `exempted` の項目は実行する | — | 合わない要素を持つ項目は `deferred` |

## 手順書とエージェント定義

満たす決定: 決定 1・5・11、受け入れ条件 2・11・12

関数を持たない構成要素です。当たる範囲を書き写さず、共通原則のセクションを指します。

| ファイル | 変える内容 |
| --- | --- |
| `agents/data-analyst.md` | 破壊的な操作の確認に「未公開環境の中で閉じる操作は C1〜C4 の当たる範囲の外（共通原則を指す）」を足す |
| `development-workflow/references/asking.md` | `redline:C<番号>` の行と例に、当たる範囲を当ててから使うことと、当たらない判定の 1 行の形を足す |
| `development-workflow/SKILL.md`・`references/pace.md` | C1〜C8 を説明する所に、C1〜C4 の当たる範囲が共通原則にあることを足す。`SKILL.md` の guard `merge-production` の行に、定義があるときの拒否を足す |
| `development-workflow/references/project-mvv.md` | 定義の説明（`private` に実際の値を並べること）と、公開の前に `ended` を書く手順（設計書のドメインイベント E6 の 5 つの手順）を足す。C1〜C8 を言い直した MVV も当たる範囲で読むことを足す |
| `development-workflow/references/approval-request.md` | 「判定を載せる」に、当たらない判定を残す形（`exempt_lines` と同じ文）で載せることを足す |
| `development-workflow/references/production-merge.md` | 定義を変えるマージの確かめ（工程の外の PR を含む）、`definition_unapproved` の終え方と `next`、キューの検査、直接の `gh pr merge` を手元に定義があれば hook が止めることを足す |
| `development-workflow/references/stage-completeness.md` | guard `merge-production` の行に、手元に定義があるリポジトリの直接の `gh pr merge` を止めることを足す |
| `decision-request/SKILL.md`・`design/SKILL.md`・`design/references/decisions.md`・`requirements-design/SKILL.md` | 人へ残す判断の例に、未公開環境の中で閉じる操作は当たらないことを足す |
| `fix/SKILL.md`・`cross-review/SKILL.md`・`cross-review/docs/01-state-and-review.md`・`cross-refactoring/SKILL.md` | MVV と突き合わせるレビューの基準 5 の説明に当たる範囲と `exempted`、定義に合わないときの `needs_user`（cross-refactoring は見送り）を足す |
| `backlog-refinement/references/research.md` | C1・C3 の注意に、当たる範囲を指す一文を足す |
| `docs/contracts/commands.md`・`ndf-settings.md`・`files.md` | 参照コマンド、`ndf ci recheck`、定義のファイルの形と書き手、保存先の行を足す |

用語集の 4 語（設計書の「用語」）は、2026-12-06 の設計 PR で反映済みです。

`merged` と `release` の手順書は、手元のブランチと退避先の削除に C4 の承認を求めたままにします（設計書の「設計の結果」の表の下の段落）。
