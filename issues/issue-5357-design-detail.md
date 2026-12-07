# 設計の工程: 危険と失敗の形を設計で洗い出し、実装中の設計の抜けを設計へ戻す仕組みの詳細設計（#5357）

元の設計書は [issue-5357-design.md](./issue-5357-design.md)（以下「設計書」）である。この文書の「決定 N」「不変条件 IN」は設計書の決定と不変条件を、「受け入れ条件 N」は要求仕様の受け入れ条件を、「#5304」は先に実装される変更の詳細設計（[issue-5304-design-detail.md](./issue-5304-design-detail.md)）を指す。#5304 の関数は、その詳細設計の名前で書く。「時点 A〜D」は、設計書の「処理の流れ」の 2 つの表の時点を指す。

## モジュールマップ

```text
plugins/ndf/src/ndf/
  core/design_results.py                      触るファイルの読み方
  adapters/github_pulls.py・github_queue.py   Issue と、マージ済みの PR の読み出し
  domains/records/
    boundary_match.py *                       パスと種類の照合（純粋）
    design_boundary_rules.py *                セクションと欄の判定
    design_check.py                           設定と文書を集めて規則へ渡す
  domains/crossreview/
    design_return_decide.py *                 数える・止める・覆われているかの判定（純粋）
    design_return_accept.py *                 再開の受け取りの条件
    drive_design_return.py *                  状態・時点 A〜D・保留・結果ファイル
  progress/
    units_design_return.py *                  ユニットの環境変数・停止の参照・再開の引数
```

（`*` は新設）

依存の向き: `drive_design_return` が `design_return_decide`・`design_return_accept`・`design_check`・`fix_brief`（#5304）を呼ぶ。`design_check` は `design_boundary_rules`・`boundary_match`・`core/design_results` を呼ぶ。`progress` は `domains/crossreview` の受け取りの値の読み方（`design_return_accept`）を呼ぶ。`domains` から `progress` への依存は足さず、承認の回答を読む関数は `drive_design_return` が引数で受ける。循環は無い。

分け方の理由: `drive.py`（988 行）・`units_invoke.py`（990 行）・`cli.py`（949 行）は 1,000 行に近いので、本体は新しいモジュールに置き、既存のファイルには呼び出しだけを足す。判定（`*_decide`）と読み出しを分けるのは、今の規則 `decide-pure` に合わせ、止める条件を作り物の値だけで確かめるためである。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/contracts/data/trust-boundary.json` | 新設 | セクションと表の形の正本 | — | データ | — |
| `plugins/ndf/src/ndf/domains/records/design_boundary_rules.py` | 新設 | 欠けを指摘し、雛形を組む | `design_check_rules`・`adapters/markdown` | `design_boundary_rules` | `shape_of`・`has_section`・`covered_kinds`・`findings`・`skeleton`（新設） |
| `plugins/ndf/src/ndf/domains/records/design_check_rules.py` | 変更 | 見出しの範囲とセルの正規化を公開する | — | `design_check_rules` | `section_ranges`・`normal_cell`（改名） |
| `plugins/ndf/src/ndf/domains/records/boundary_match.py` | 新設 | パスが当たる種類を返す | `pathspec` | `boundary_match` | `layer_of`・`match`（新設） |
| `plugins/ndf/src/ndf/core/design_results.py` | 変更 | 「実装する」行の触るファイルを公開する | `inputs_decide` | `design_results` | `implementing_files`・`compared_path`（新設） |
| `plugins/ndf/src/ndf/domains/records/design_check.py` | 変更 | 設定と文書の組を読み、規則を当てる | `boundary_match`・`design_boundary_rules`・`design_results` | `design_check` | `boundary_layers`・`touched_of`・`pairs_of`（新設）・`check`（変更） |
| `plugins/ndf/src/ndf/domains/records/cli.py` | 変更 | 検査に境界の入力を渡す | `design_check` | `cli` | 設計の検査のサブコマンド（呼び出しだけ） |
| `plugins/ndf/contracts/schemas/ndf-settings/design-settings.schema.json` | 新設 | `.ndf/design.json` の形 | — | スキーマ | — |
| `plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/domains/entrypoints.json` | 変更 | 設定の行 `design-settings` を登録する | — | 表 | — |
| `plugins/ndf/contracts/data/review-criteria.json` | 変更 | 設計の PR だけの項目を持つ | — | データ | — |
| `plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py` | 変更 | 設計の PR の指示を足す | — | `criteria_decide` | `design_line`（新設）・`criteria_lines`・`reviewer_block`・`fixer_block`（変更） |
| `plugins/ndf/src/ndf/domains/crossreview/reviewing.py`、`plugins/ndf/src/ndf/domains/crossreview/fixer.py`、`plugins/ndf/src/ndf/domains/crossreview/verify.py` | 変更 | `every_section` を指示の組み立てへ渡す | `criteria_decide` | 各モジュール | 呼び出しだけ |
| `plugins/ndf/src/ndf/domains/crossreview/design_return_decide.py` | 新設 | 数える・止める・安全か・覆われているかを判定する | `criteria_decide` | `design_return_decide` | `StopFinding`・`PathHit`・`safety_of`・`reason_of`・`counted_record`・`judge`・`uncovered`・`boundary_key`（新設） |
| `plugins/ndf/src/ndf/domains/crossreview/drive_design_return.py` | 新設 | 状態を読み書きし、時点 A〜D と受け取りと停止の保留を行う | `design_return_decide`・`design_return_accept`・`design_check`・`fix_brief` | `drive_design_return` | `pending_stop`・`accept`・`check_boundary`・`at_a`・`at_b`・`withhold`・`outputs_of`・`hold_stop`（新設） |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 変更 | 時点ごとに `drive_design_return` を呼ぶ | `drive_design_return` | `drive` | `_start`・`_drive_rounds`・`_round`・`_judged`・`_summary`（呼び出しを足す）・`Outcome`（欄） |
| `plugins/ndf/src/ndf/domains/crossreview/finish_decide.py` | 変更 | 終わり方 `design_return` を足す | — | `finish_decide` | `FINALS`・`_finish` |
| `plugins/ndf/src/ndf/domains/crossreview/cli_args.py`、`plugins/ndf/src/ndf/domains/crossreview/cli.py` | 変更 | 引数と結果の欄を足す | `design_return_accept`・`drive_design_return` | `cli_args`・`cli` | `_run_parser`・`_hold_parser`・`_run_config`・`_emit_verdict`・`cmd_hold` |
| `plugins/ndf/contracts/causes/design_return.json`、`plugins/ndf/contracts/limits/cross-review.design-return-rounds.json` | 新設 | 停止理由と上限 2 | — | 表 | — |
| `plugins/ndf/src/ndf/domains/crossreview/design_return_accept.py` | 新設 | 受け取りの値を読み、条件を確かめる | `design_return_decide`・`github_queue` | `design_return_accept` | `Action`・`AcceptPort`・`Refused`・`parse`・`verify`（新設） |
| `plugins/ndf/src/ndf/adapters/github_queue.py` | 変更 | PR 本体と、マージ済みの PR の変えたファイルを読む | `github` | `github_queue` | `pull_body`・`merged_files`（新設） |
| `plugins/ndf/src/ndf/adapters/github_pulls.py` | 変更 | 番号の Issue のラベルと本文を読む | `github` | `github_pulls` | `issue_marks`（新設） |
| `plugins/ndf/src/ndf/progress/gate/answering.py` | 変更 | PR と head への承認が含む保留を返す | — | `answering` | `answered_holds_on`（新設） |
| `plugins/ndf/src/ndf/domains/crossreview/journal.py` | 変更 | `hold` が停止の指摘も受ける | `mvv_decide` | `FindingJournal` | `hold`（変更） |
| `plugins/ndf/src/ndf/domains/crossreview/report_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/threads.py`、`plugins/ndf/src/ndf/domains/crossreview/leftover.py` | 変更 | 公開を絞る行の本文を外へ出さない | — | 各モジュール | `_finding_rows`・`opening`・`replying`・`closing`・`candidates` |
| `plugins/ndf/src/ndf/domains/records/mvv_decide.py`、`plugins/ndf/src/ndf/domains/records/mvv_gate.py`、`plugins/ndf/src/ndf/progress/gate/checks.py`、`plugins/ndf/contracts/schemas/internal/mvv-validation.schema.json` | 変更 | 出所の集合で保留を選ぶ | `mvv_decide` | 各モジュール | `GAP_ORIGINS`（新設）・`release_gap_holds`・`design_gate_holds`・`check_design_gap_holds`・`_judge_pull` |
| `plugins/ndf/src/ndf/progress/units_design_return.py` | 新設 | ユニットの経路の値を作る | `design_return_accept` | `units_design_return` | `unit_env`・`stop_ref`・`accept_args`（新設） |
| `plugins/ndf/src/ndf/progress/units_invoke.py`、`plugins/ndf/src/ndf/progress/units_flow.py` | 変更 | 環境変数・引数・停止の参照を運ぶ | `units_design_return` | `units_invoke`・`units_flow` | `_unit_file_and_env`・`_unit_stop_of`・`stopped_stage`・`UnitsStopped`（欄） |
| `plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/src/ndf/progress/carry.py` | 変更 | `retry` で受け取りの値を文脈へ書く | `design_return_accept` | `command`・`carry` | `_add_stage_writes`・`retry_failed` |
| `plugins/ndf/contracts/workflow/context.schema.json`、`plugins/ndf/contracts/workflow/stages/implement.json`、`plugins/ndf/contracts/domains/env.json` | 変更 | 文脈のキー・工程の入力・環境変数を登録する | — | 表 | — |

関数の仕様の「保存先」は `plugins/ndf/src/ndf/` からの相対パスで書く。

## セクションと欄の判定

満たす決定: 決定 2・3・4、受け入れ条件 1〜6、不変条件 I1・I2・I6

分け方の理由: 形（正本の JSON）と判定を分け、判定は本文と形だけを受ける。止める条件 `boundary` の「覆われている」も同じ判定（`covered_kinds`）を使うので、指摘の列と別に「通る種類」を返す関数を置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `shape_of` | `domains/records/design_boundary_rules.py` | 新設 | `shape_of(data: Mapping[str, Any]) -> Shape` | 正本の JSON を型にする |
| `has_section` | 同上 | 新設 | `has_section(text: str, shape: Shape) -> bool` | セクションの見出しがあるか |
| `covered_kinds` | 同上 | 新設 | `covered_kinds(text: str, shape: Shape) -> frozenset[str]` | 欠けの指摘が 1 件も無い表か、理由のある `該当なし` を持つ種類 |
| `findings` | 同上 | 新設 | `findings(text: str, path: str, required: frozenset[str], shape: Shape) -> list[BoundaryFinding]` | `boundary_missing`・`boundary_blank` の指摘 |
| `skeleton` | 同上 | 新設 | `skeleton(kinds: frozenset[str], shape: Shape) -> str` | 貼れる形の雛形 |
| `section_ranges`・`normal_cell` | `domains/records/design_check_rules.py` | 変更 | 今の `_ranges`・`_normal` のまま公開名にする | 2 つの規則のモジュールで同じ読み方を使う |

- `findings` の `required` は、パスで当たった種類である。本文にセクションがあれば、`required` に無い種類も含めて 2 つの種類すべてに表か `該当なし` を求める。この切り替えは呼び出し側でなくこの関数が行う（I6）。
- `BoundaryFinding` は `rule`・`path`・`line`・`text` を持つ。`boundary_missing` の `text` の後ろに `skeleton` を添える。

### 内部のデータと定数

正本 `trust-boundary.json` のキーは次のとおりで、列の名前の値は設計書の「入出力のコントラクト」の 2 つの表を写す。種類の名前の集合もここだけに置き、`boundary_match` は定数を持たない。

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `section` | 文字列 | 正本 | `信頼の境界と失敗の形` |
| `kinds.<種類>.heading` | 文字列 | 正本 | `trust` は `信頼の境界`、`external_input` は `外部の入力`（セクションの下の小見出し） |
| `kinds.<種類>.columns[]` | `name`・`required`・`dash_allowed` | 正本 | `dash_allowed` が真なのは `数え上げで塞ぐ理由` だけ |
| `not_applicable` | 文字列 | 正本 | `該当なし:`（小見出しの下の 1 行） |
| `test_row` | `label`・`include`・`exclude` | 正本 | `境界の時点の応答をテストの入力に含めるか`・`含める`・`含めない` |

### 分岐の条件と結果

テスト設計の行は、`external_input` が必須か、表「外部の入力」を書いたときに求める。行は「第 1 列が `test_row.label` の表の行」で、第 2 列が値である。本文のどの表にあっても拾う（`standard` はテスト設計の表、`legacy-refactor` はセクションの中。決定 3）。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `findings` | `含める（形の出所: <日時>・<キー>）`。最初の `・` の前が日時、後ろがキーで、どちらも空でない | 通す |
| `findings` | `含めない（理由: <理由>）` で理由が空でない | 通す |
| `findings` | 行が無い | `boundary_missing` |
| `findings` | ほかの値、または空の部分がある | `boundary_blank` |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `shape_of` | 正本のキーが欠ける | プラグインの壊れ | `shape_of` | 例外を上げて止める（欠けを「当たらない」にしない） | `stopped`（`config_broken`）、終了コード 1 | 無し。直して再実行できる |
| `findings` | 表の列が足りない・列の名前が違う | 書き間違い | `findings` | 欠けた列を `boundary_blank` にする | 検査の `check_failed` | 直して再実行できる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `shape_of` | `contracts.load_json` | `grep -rn "load_json" src/ndf/domains` | 読み込みは使う。型への変換は無い |
| `has_section`・`covered_kinds`・`findings` | `adapters/markdown`（`atx_headings`・`gfm_tables`・`code_lines`）、`design_check_rules`（`_ranges`・`_normal`・`blank`） | `design_check_rules.py` を読んだ | 使う。`blank` は `—` も空とするので、`dash_allowed` の列だけ別に見る |
| `skeleton` | 雛形を組む部品 | `grep -rn "def skeleton\|def template_of" src/ndf` | 無いので作る |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `shape_of` | 配る正本が読める | — | キーが欠けると例外 |
| `has_section` | 見出しがある | コードブロックの中の見出しは数えない | — |
| `covered_kinds` | 埋まった表と `該当なし` の種類を返す | 欠けのある行が 1 つでもあれば含めない | セクションが無ければ空 |
| `findings` | 雛形を埋めた本文で 0 件 | 行が 0・`該当なし:` の理由が空・埋まった行と欠けた行の混在 | 列の欠け |
| `skeleton` | 組んだ雛形を埋めると `findings` が 0 件 | 種類が 1 つ | — |

## 触るファイル・照合・設定

満たす決定: 決定 1、受け入れ条件 3・15、不変条件 I3

分け方の理由: 照合は設計の検査と止める条件 `boundary` の両方が呼ぶので、git を読まない 1 つの関数にする。分岐点と HEAD の設定は、呼び出し側がコミットごとの層の並びで渡し、1 つのパターンの列に結合しない（決定 1）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `layer_of` | `domains/records/boundary_match.py` | 新設 | `layer_of(settings: Optional[Mapping[str, Any]]) -> Mapping[str, tuple[str, ...]]` | 1 時点の設定から種類ごとのパターンを取る |
| `match` | 同上 | 新設 | `match(layers: Sequence[Mapping[str, Sequence[str]]], paths: Iterable[str]) -> dict[str, frozenset[str]]` | 当たったパスと種類。層ごとに `GitIgnoreSpec` で照らし和をとる |
| `implementing_files` | `core/design_results.py` | 新設 | `implementing_files(text: str) -> ImplementedFiles` | 「実装する」行の触るファイル（`files`）と、読めない理由（`unreadable`） |
| `compared_path` | 同上 | 新設 | `compared_path(value: str) -> str` | 今の `_compared_path` を公開名にする |

`ImplementedFiles.unreadable` に入れるのは、「設計の結果」の表が無いことと、「実装する」行のセルが空か読めないことである。扱いが「実装する」以外の行は読まない。

`design-settings.schema.json` は、今ある `.ndf/design.json` の `version`・`representative_repos`（テンプレートが参照する）をそのまま許す。足すのは `boundary_paths`（`trust`・`external_input` の文字列の配列。どちらも省ける）である。ファイル名を `design.schema.json` にしない理由は次のとおりである。設定の行の id とスキーマの名前は一致させる必要がある（`checks/spec_model.ndf_settings`）。id `design` は保存先の表で設計書の行が使っていて、同じ id を 2 つ置けない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `implementing_files` | 表・セルを読めない | 書き方 | 関数の中 | `unreadable` へ入れて返す | 呼び出し側が `boundary_unknown` にする | — |
| `match` | パターンが読めない | 設定の書き方 | `GitIgnoreSpec.from_lines` | 例外を呼び出し側へ返す | `stopped`（`config_broken`） | 設定を直して再実行 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `layer_of`・`match` | `pathspec.GitIgnoreSpec`（`domains/release/changes_decide.py`）、`progress/gate/checks._hits` と `.ndf/pace.json` の `boundary_paths` | `grep -rn "boundary_paths\|GitIgnoreSpec" src/ndf` | `GitIgnoreSpec` を使う。`_hits` はレッドラインの glob の照合で、否定を含む gitignore の形を扱わないので使わない |
| `implementing_files` | `inputs_decide.design_handlings`・`design_cells`、`design_results._cell_files`・`map_paths` | `design_results.py` を読んだ | 使う |
| `compared_path` | `design_results._compared_path` | 同上 | 改名して公開する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `layer_of` | 種類ごとの配列 | 設定が無い・キーが無いと空 | — |
| `match` | 当たった種類を返す | 後ろの層の `!` が前の層を打ち消さない | 読めないパターンは例外 |
| `implementing_files` | `パス::関数名` と注記を除いて返す | 「閉じる」だけの表は `files` が空で `unreadable` も空 | 表が無い・セルが空 |
| `compared_path` | 先頭の `./` などを今の読み方でそろえる | — | — |

## 設計の検査の入口

満たす決定: 決定 1・2、受け入れ条件 3・5・15・16、不変条件 I3

分け方の理由: ファイルと git を読むのはこのモジュールだけにする。`from_base`・`from_files` の返り値は変えず、設定の読み取りと文書の組は別の関数にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `boundary_layers` | `domains/records/design_check.py` | 新設 | `boundary_layers(g: git.Git, root: Path, commits: Sequence[str]) -> list[Mapping[str, tuple[str, ...]]]` | `commits` の `.ndf/design.json` を層にする。空なら作業場所のファイルを 1 層にする |
| `pairs_of` | 同上 | 新設 | `pairs_of(targets: Sequence[Target], read: Callable[[str], Optional[str]]) -> list[DesignDoc]` | 対象のうち設計文書の名前のものを、設計書と詳細設計書の組にする |
| `touched_of` | 同上 | 新設 | `touched_of(doc: DesignDoc) -> ImplementedFiles` | 組の種類ごとの取り出し元から触るファイルを返す |
| `check` | 同上 | 変更 | `check(targets: Sequence[Target], boundary: Optional[BoundaryInput] = None) -> dict[str, Any]` | 今の規則に、設計文書の組ごとの境界の規則を足す |

- `BoundaryInput` は `layers`・`docs`・`shape` を持つ。`records/cli` が組んで渡す。
- `read` は、`--base` では HEAD の blob を、ファイル指定では作業場所を読む。
- 起点の層は分岐点（`merge_base`）と `HEAD` の 2 つで、blob は `g.blobs` の 1 回でまとめて読む。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `touched_of` | 「設計の結果」があり、詳細設計書が無い | 表の触るファイル |
| `touched_of` | 両方ある | 表とモジュールマップの和 |
| `touched_of` | 「設計の結果」が無く「現状の構造」「変更後の構造」がある（`legacy-refactor` の形。モードは読まない） | モジュールマップのパス。詳細設計書が無いか読めなければ `unreadable` |
| `check` | どの層にもパターンが無い | 触るファイルを読まず、セクションを書いた設計書だけを見る。`warnings` に「パスでは当てていない」 |
| `check` | パターンがあり `unreadable` が空でない | `boundary_unknown` |
| `check` | 設計文書の名前でないファイル | 今の `unnamed_redline` だけ |

項目の `rule` は指摘ごとの規則名で、`summary` は規則ごとの件数にする。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `boundary_layers` | JSON でない・スキーマに合わない・パターンが読めない | 設定の壊れ | `contracts.schema_errors` と `match` | `DesignCheckError` の子（`kind` が `config_broken`）で止める | `stopped`（`config_broken`） | 設定を直して再実行 |
| `boundary_layers` | ある時点に設定が無い | 未導入・この PR で追加 | blob が `None` | 空の層にする | — | — |
| `pairs_of` | 組の設計書が無い（詳細設計書だけがある） | 書きかけ | `read` が `None` | 欠けた組として `boundary_unknown`（パターンがあるときだけ） | 検査の `check_failed` | 直して再実行 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `boundary_layers` | `git.Git.blobs`、`contracts.schema_errors`、`core/places.file_relpath` | `design_check.from_base` と `places.py` を読んだ | 使う |
| `pairs_of` | `core/issue_docs`（`DESIGN_FILE`・`design_issues`） | `grep -n "DESIGN_FILE" -r src/ndf` | 使う |
| `touched_of` | `implementing_files`・`map_paths` | — | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `boundary_layers` | 2 つの時点の層を返す | 片方の時点に無い | 壊れた JSON で `config_broken` |
| `pairs_of` | 設計書と詳細設計書が 1 組 | 詳細設計書だけが変わった | 設計書が無い |
| `touched_of` | 分岐の表の 3 行 | `legacy-refactor` の形 | モジュールマップが読めない |
| `check` | 設定なしで今と同じ結果 | ファイル指定の別名のファイル | `boundary_unknown` |

## 指摘の基準

満たす決定: 決定 5、受け入れ条件 7・8・9

分け方の理由: 文は表に置き、組み立ての関数は真偽の引数 1 つで切り替える。引数は #5304 が `fixer_block` に足す `design_pr` と同じ名前にし、呼び出し側は `cfg.every_section` を渡す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `design_line` | `domains/crossreview/criteria_decide.py` | 新設 | `design_line(key: str) -> str` | 表の `design_pr` の 1 項目を返す |
| `criteria_lines` | 同上 | 変更 | `criteria_lines(focus, mvv=None, design_pr: bool = False) -> list[str]` | `design_pr` なら基準 7 を番号の順に入れる |
| `reviewer_block` | 同上 | 変更 | `reviewer_block(focus, mvv=None, design_pr: bool = False) -> list[str]` | 基準の一覧の前に確かめる順（`reviewer_order`）を、書かないものの行の後に境界の時点の注記（`not_written_note`）を入れる |
| `fixer_block` | 同上 | 変更 | `fixer_block(focus, mvv=None, design_pr: bool = False) -> list[str]` | 直す順の 1 文と注記 |

表のキー `design_pr` は `number`（`7`）・`criterion`・`not_written_note`・`reviewer_order`・`fixer_order`・`verify_result` を持つ。今の判定役の指示は、書かないものの行を持たない。そのため、この設計では `verify._prepare` が基準の行の末尾へ `verify_result` と `not_written_note` を 1 回ずつ足す。`verify_decide.instruction` は変えない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `design_line` | キーが無い | 表の壊れ | `design_line` | 今の `_table` の失敗と同じに例外 | `run` が止まる | 表を直して再実行 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `design_line` | `criteria_decide._table`・`document_block` | `criteria_decide.py` を読んだ | `_table` を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `design_line` | 表の値を返す | — | 無いキー |
| `criteria_lines`・`reviewer_block`・`fixer_block` | `design_pr` が真で表の文を含む。順と位置は設計書のテスト設計の 7・8 のとおり | MVV も重点も無い | 偽では今の出力と同じ |

## 数える・止める判定

満たす決定: 決定 6・7・8、受け入れ条件 10・12、不変条件 I4・I5

分け方の理由: 状態ファイルの形と時点の呼び分けは `drive_design_return` に置き、このモジュールは行の値だけで決まる判定にする。`safety` もここの 1 つの関数だけで計算する（I5）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `safety_of` | `domains/crossreview/design_return_decide.py` | 新設 | `safety_of(protect: Collection[str], mvv: Collection[str], redlines: AbstractSet[str]) -> bool` | 保護の種類か実在する C・P の番号があるか |
| `reason_of` | 同上 | 新設 | `reason_of(row: Mapping[str, Any], origin: Optional[str], redlines: AbstractSet[str]) -> Optional[str]` | `design_gap`・`design_gap_exception`・`redline`・`protect`・数えない（`None`） |
| `counted_record` | 同上 | 新設 | `counted_record(round_no: int, rows: Sequence[Mapping[str, Any]], origins: Mapping[str, str], redlines: AbstractSet[str]) -> dict[str, Any]` | そのラウンドで新しく出た数える指摘の id と理由 |
| `judge` | 同上 | 新設 | `judge(counted: Sequence[Mapping[str, Any]], limit: int, accepted_through: int) -> Optional[Judgement]` | 数えた記録の並びから、止める条件と数えたラウンド |
| `uncovered` | 同上 | 新設 | `uncovered(hits: Mapping[str, AbstractSet[str]], listed: Optional[AbstractSet[str]], covered: AbstractSet[str]) -> tuple[PathHit, ...]` | 覆われていないパス・種類・理由・`safety` |
| `boundary_key` | 同上 | 新設 | `boundary_key(repo: str, pr: int, head: str, hits: Sequence[PathHit]) -> str` | 停止の `key`（並べ替えた組と HEAD のハッシュの先頭 12 文字） |

- `counted_record`・`judge`
  - 事前条件: `rows` は判定役の確認を終えたジャーナルの行。「新しく出た」は行の `round` が `round_no` と一致すること（持ち越しは前の番号を持つ）。
  - 事後条件: 同じ入力には同じ結果。`judge` は状態を持たず、保護だけで達した回数は並びを頭から読み直して数える。
- `origins` は、MVV の記録の行の出所と、#5304 の取り込みが指摘の行へ書く `origin` を合わせて呼び出し側が作る。同じ事実の 2 つの書き先で、時点 B で記録の行がまだ書かれていなくても、設計書の決定 6 の (2) を数え落とさないためである。
- `StopFinding` は設計書の `findings[]` の欄を持つ型である。`resolved` は、終わり方が直した・判定役が下げていない・理由が `protect` の 3 つがすべて成り立つときに真にする。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `reason_of` | 判定役が退けた（`criteria_decide.is_lowered`） | `None` |
| `reason_of` | 区分 `defer` が `design_gap` | `design_gap`（重要度を問わない） |
| `reason_of` | 出所が `design_gap` | `design_gap_exception`（同上） |
| `reason_of` | 実在する C・P の番号がある | `redline`（同上） |
| `reason_of` | 保護の種類だけで critical・major | `protect` |
| `judge` | `accepted_through` 以下の番号 | 読まない |
| `judge` | 空でない記録が `limit` 個続き、設計書の決定 6 の (1)・(2) を含む | `design_gap` |
| `judge` | 空でない記録が `limit` 個続き、`redline` を含む | `redline` |
| `judge` | 空でない記録が `limit` 個続き、保護だけで達したのが 2 回目 | `second` |
| `judge` | 保護だけで 1 回目 | 続いた数を 0 に戻して読み進める |
| `judge` | 空の記録 | 続いた数を 0 に戻す |
| `uncovered` | `listed` が `None` | `design_unavailable` |
| `uncovered` | 種類が `covered` に無い／あるがパスが `listed` に無い | `no_entry`／`not_listed` |

- 繰り返しの終わる条件: `judge` は記録の並びを 1 回読む。
- 数えた記録の無い番号（相手役が読めずに止まったラウンドなど）は、続きを切らない。判定していないラウンドを「該当が無い」と数えないためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `reason_of` | 行に欄が無い | 旧版の行 | 関数の中 | その条件に当たらないとする | — | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 上限のラウンドの数 | 設定値 | `contracts/limits/cross-review.design-return-rounds.json`（`count`） | 2 |
| 状態ファイルの `design_return` | 型 | PR の状態ファイル（読み書きは `drive_design_return` だけ） | `counted_rounds`（番号 → 記録）・`stops`（`key` → 停止）・`accepted`（`key` → 処置） |

保護の種類の 5 つは `criteria_decide.protect_kinds()`、重い重要度は `severities.json`、C・P の番号は `mvv_material_decide.redlines` を使い、これらの値の定数は足さない。保護だけで止める「2 回目」は決定 6 の条件の一部なので、このモジュールの定数にする。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `safety_of`・`reason_of` | `criteria_decide.protect_kinds`・`is_lowered`・`severity_of`、`mvv_material_decide.redlines` | `grep -n "def " criteria_decide.py` | 使う |
| `counted_record`・`judge`・`uncovered` | `rounds_decide` | `grep -n "def " rounds_decide.py` | ラウンドの上限の判定で、指摘を数えない。使えない |
| `boundary_key` | `report_decide.design_gap_key`（#5304） | #5304 の関数の仕様 | 指摘 1 件のキーで形が違う。`finding_key` にはこれを使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `safety_of` | 5 つの種類と実在の番号で真 | `Value 5`・表に無い番号で偽 | 欄が空 |
| `reason_of` | 分岐の表の行ごと | 退けた指摘・保護だけの minor | 欄の無い行 |
| `counted_record` | 新しい指摘だけを持つ | 持ち越しだけなら空 | — |
| `judge` | 3 つの止める条件 | 保護だけの 1 回目・間の空の記録・受け取り済みの番号 | — |
| `uncovered` | 3 つの理由 | `trust` だけ `safety` が真 | `listed` が `None` |
| `boundary_key` | 同じ入力で同じ値 | HEAD かパスが違えば別の値 | — |

## 駆動と結果

満たす決定: 決定 6・7、受け入れ条件 10・11、不変条件 I4

分け方の理由: `drive.py` は時点の呼び出しだけを持つ。終わり方は今の `FINALS` に 1 つ足し、結果の優先順は `finish_decide` の 1 か所で決める。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `accept` | `domains/crossreview/drive_design_return.py` | 新設 | `accept(run: _Run, given: Mapping[str, Action], port: AcceptPort) -> None` | 受け取りの値を確かめ、すべて通れば状態へ 1 回で書く |
| `pending_stop` | 同上 | 新設 | `pending_stop(run: _Run) -> Optional[Mapping[str, Any]]` | 受け取っていない停止 |
| `check_boundary` | 同上 | 新設 | `check_boundary(run: _Run, head: str) -> Optional[Mapping[str, Any]]` | 時点 C・D の検査。当たれば停止を記録して返す |
| `at_a` | 同上 | 新設 | `at_a(run: _Run, round_no: int) -> Optional[Mapping[str, Any]]` | 仮に判定し、`redline`・`second` なら数えた記録と停止を書く |
| `at_b` | 同上 | 新設 | `at_b(run: _Run, round_no: int) -> Optional[Mapping[str, Any]]` | 数えた記録を番号ごとに 1 回だけ書いて判定する |
| `withhold` | 同上 | 新設 | `withhold(run: _Run) -> None` | 保護の種類か実在の番号を持つ行に `withheld` を書く |
| `outputs_of` | 同上 | 新設 | `outputs_of(run: _Run, stop: Mapping[str, Any]) -> tuple[dict[str, Any], Path]` | `outputs.design_return` と結果ファイル |
| `hold_stop` | 同上 | 新設 | `hold_stop(data: dict, key: str, reason: str, by: str) -> Mapping[str, Any]` | `boundary` の停止を保留の対象にする |
| `_finish` | `domains/crossreview/finish_decide.py` | 変更 | シグネチャは同じ | `final` が `design_return` なら `stopped`（`design_return`）を、予備延長枠・保留の判定より前に返す |

- ユニットの経路は `NDF_REVIEW_UNIT` があり、課題の番号が決まるときである。`cli._run_config` が `RunConfig` の欄 `review_unit`（課題の番号の組。空ならユニットでない）にする。ユニットでなければ、`accept` 以外の関数は何もしない。
- `accept`
  - 事後条件: 失敗したら `accepted` を変えない。同じ `key` と処置が記録にあれば `port` を呼ばない。
  - 副作用: GitHub の読み出し、`git fetch`、状態ファイル。
- `check_boundary`
  - 副作用: git の読み出し、状態ファイル。
  - 読むもの: 差分のファイルは比較元との `changed_files`、層は `design_check.boundary_layers(分岐点, head)` である。承認済みの設計書は #5304 の `find_docs` が返す blob だけを読む。
- `outputs_of`
  - 事後条件: 指摘の本文は `run_log.redact` を通す。結果ファイルは状態の保存先の `design-return-pr<番号>.json` で、`core/worker_paths.write_file(private=True)`（0600）で書く。`outputs.py`（`--reviewed-out` の出力先の持ち主の確かめ）は使わない。
- `withhold`
  - 事後条件: 一度書いた `withheld` は消さない。公開する側は状態の行だけを読むので、環境変数の無い `cross-review report` の打ち直しでも絞られる。

`drive.py` の呼ぶ場所は次のとおりである。

| 場所 | 呼ぶもの |
| --- | --- |
| `_start` の状態を読んだ後 | `accept` |
| `_drive_rounds` の計画を作る前 | `pending_stop`。あれば何も起動せず `_summary` |
| `_round` の `_prepare_round` の後 | `check_boundary`（時点 C） |
| `_round` の `_enter_raised` の後 | `withhold` |
| `_round` の相手役が読めたことを確かめた後、`_judged` の前 | `at_a` |
| `_judged` の `_fix_required` が `None` を返した後（修正が要らないときも通る）、`after_tests` の前 | `withhold`、`at_b` |
| `_summary` | 終わり方が収束・責了・上限・振動なら `check_boundary`（時点 D。最後に push した HEAD）。誤り・読めなかった相手役・テストの失敗は変えない |

`Outcome` に欄 `design_return` を足し、`cli._emit_verdict` はどの終わり方でも `outputs.design_return` と `outputs.design_return_ref` を載せる。`mvv_record_failed` への置き換えは今のとおり先に効く。

引数は次の 2 つを足す。`run` の `--accept-design-return <key>=<処置>`（繰り返し可）と、`hold` の `--finding` か `--stop <key>` のどちらか一方（必須の排他の組）である。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `accept` | `key` の停止が無い・同じ `key` に別の処置・条件を満たさない | 渡し間違い・手順の抜け | `accept` と `verify` | `DriveStopped`（`invalid`） | 終了コード 2 | 状態を変えない。条件を満たして打ち直す |
| `accept` | 読めない | GitHub・git | `verify` | `DriveStopped`（`transient` か `precondition`。`retry_after` を持たせる） | 終了コード 1 | 同上 |
| `check_boundary` | 設定が壊れている | JSON・スキーマ | `boundary_layers` | `DriveStopped`（`config_broken`） | 終了コード 1 | 設定を直して再実行 |
| `check_boundary` | 承認済みの設計書が無い・2 つ以上・PR が変えた・読めない | — | `find_docs` の `skipped` と件数 | `listed=None`（`design_unavailable`）。差分がパスに当たらなければ止めない | 停止の `paths[].why` | — |
| `check_boundary` | 差分を読めない | git | `changed_files` | `DriveStopped`（`precondition`）。当たらないとは見なさない | 終了コード 1 | 再実行できる |
| `outputs_of` | 結果ファイルを書けない | 権限・容量 | `write_file` | `DriveStopped`（`precondition`）。停止の記録は状態に残る | 終了コード 1 | 打ち直すと同じ停止を返し、書き直す |
| `at_a`・`at_b` | MVV の記録を読めない | 記録の壊れ | 記録の読み出し | 指摘の行の `origin` だけで数え、`warnings` に出す | 結果の `warnings` | — |
| `hold_stop` | `key` が無いか `boundary` でない | 渡し間違い | 関数の中 | `invalid` | 終了コード 2 | 何も書かない |

`hold_stop` から後（保留の行の書き込み・途中で止まったときの続き・版上げの PR の承認の取り消し）は、#5304 の `cmd_hold` の手順をそのまま使う。指摘の行の代わりに、停止の記録の欄 `stop_hold_uid` へ保留の `hold_uid` を結ぶ。打ち直しは同じ `hold_uid` を返す。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ PR の `run` と `hold` | 状態ファイル | 今の状態のロック（`run` は起動の間持つ） | 数えた記録は番号ごとに 1 回。停止は `key` ごとに 1 回で、打ち直しは同じ結果 |
| ユニットごとの `run` | 無し（状態は PR ごと） | — | — |
| 中断の後の打ち直し | `counted_rounds`・`stops` | 同上 | 時点 A の仮の判定は、止める条件に当たらなければ何も書かないので、やり直すと同じ結果 |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `at_a`・`at_b`・`check_boundary` | 止めた条件と `key`、数えたラウンド | 過程（`run.note`） | 指摘の本文 |
| `outputs_of` | `outputs.design_return` | 手元の結果 JSON と 0600 の結果ファイル | PR のコメントには書かない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `pending_stop`・`accept`・`at_a`・`at_b`・`withhold` | `store.write_object`・`store.list_of`、`drive._save` | `drive.py` を読んだ | 保存に使う |
| `check_boundary` | `fix_brief.find_docs`（#5304）、`drive._merge_base`、`git.Git.changed_files`・`blobs` | 同上 | 使う |
| `outputs_of` | `core/worker_paths.write_file`、`run_log.redact`、`report_decide.design_gap_key`（#5304） | `units_invoke._write_unit_file` を読んだ | 使う |
| `hold_stop` | `cmd_hold`（#5304） | #5304 の関数の仕様 | 手順を共有し、対象の組み立てだけを足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `accept` | 条件を満たすと記録する | 受け取り済みは `port` を呼ばない | 異常系の `accept` の 2 行で状態が変わらない |
| `pending_stop` | 同じ停止を返す | 受け取り後は `None` | — |
| `check_boundary` | 時点 C・D で止まる | 設定なしでは何もしない | 壊れた設定・差分が読めない |
| `at_a`・`at_b` | 設計書のテスト設計「10・I4」「10・I4（確定）」 | 同じ番号の処理し直し | 記録が読めない |
| `withhold` | 該当の行に書く | 下げられた指摘にも書く | ユニットでなければ書かない |
| `outputs_of` | 欄がそろい 0600 | `boundary` で `rounds` が空 | 書けない |
| `hold_stop` | 停止に `hold_uid` を結ぶ | 打ち直しで同じ値 | `boundary` でない `key` |
| `_finish` | `stopped`（`design_return`） | `stop_on_hold` と同時でも `design_return` | 今の止まりが先 |

## 再開の受け取り

満たす決定: 決定 7、受け入れ条件 10

分け方の理由: 条件の確かめは `AcceptPort`（読み出しの口）だけを通して外を読み、テストは通信せずに差し替える。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `parse` | `domains/crossreview/design_return_accept.py` | 新設 | `parse(values: Sequence[str]) -> dict[str, Action]` | `<key>=pr:<番号>`・`<key>=filed:<番号>,...` を読む |
| `verify` | 同上 | 新設 | `verify(stop: Mapping[str, Any], action: Action, port: AcceptPort) -> None` | 決定 7 の表の条件。満たさなければ `Refused(kind, detail, retry_after)` |
| `pull_body` | `adapters/github_queue.py` | 新設 | `pull_body(hub, number: int) -> Mapping[str, Any]` | PR 本体の REST の応答 |
| `merged_files` | 同上 | 新設 | `merged_files(hub, number: int, pull: Mapping[str, Any]) -> Optional[frozenset[str]]` | 変えたファイル。件数が `changed_files` と合わなければ 1 回だけ読み直し、なお違えば `None` |
| `issue_marks` | `adapters/github_pulls.py` | 新設 | `issue_marks(hub, numbers: Sequence[int]) -> dict[int, Optional[tuple[frozenset[str], str]]]` | 番号ごとのラベルと本文。無い番号は `None`、本文が null なら空文字 |
| `answered_holds_on` | `progress/gate/answering.py` | 新設 | `answered_holds_on(st: store.Store, repo: str, pr: int, head: str) -> frozenset[str]` | その PR のその head への `approved` の回答が持つ `holds` |

- `answered_holds_on` は、回答の事象の payload の `seen` の `repo`・`pr`・`head`（`asking.Target.as_dict` が書く）で選ぶ。`seen` に `pr` か `head` の無い事象は選ばない。
- `AcceptPort` は `pull_body`・`merged_files`・`is_merged_into(sha, head)`（手元に無ければ `fetch` を 1 回）・`design_marks(sha, paths)`・`issue_marks`・`answered_holds`・`uncovered_now(paths)` を持つ。`answered_holds` は `cli` が `answered_holds_on` を渡す。`uncovered_now` は `check_boundary` と同じ判定を今の承認済みの設計書で行う。
- 設計書の保留の印は #5304 の `<!-- ndf-design-gap-hold: <hold_uid> -->` を、#5304 が読む関数で読む。

### 分岐の条件と結果

`verify` は上から順に確かめ、最初に外れた条件で止める。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `verify` | `pr`: 未マージ | `invalid`（ファイルは読まない） |
| `verify` | `pr`: `base.ref` がユニットのマージ先でない、または `merge_commit_sha` が HEAD の祖先でない | `invalid` |
| `verify` | `pr`: 課題の設計書を変えていない | `invalid` |
| `verify` | `pr`: 対象の `hold_uid` が無い・印に無い・回答に無い。対象は、`safety` が真で `resolved` が偽の指摘と、`boundary` で `safety` が真のパスがあるときの停止である | `invalid` |
| `verify` | `pr`・`boundary`: `uncovered_now` が空でない | `invalid` |
| `verify` | `filed`: 停止が `design_gap` でない、`safety` の指摘がある、渡した番号の Issue が無い、ラベル `design-gap` が無い、印の無い `finding_key` がある | `invalid` |

`finding_key` は #5304 の印の形の全体で一致させる。素の部分一致では `r1-1` が `r1-10` に当たるためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `parse` | 形が違う・同じ `key` が 2 回で違う処置 | 渡し間違い | `parse` | `ValueError` | `invalid`、終了コード 2 | 直して再実行 |
| `verify` | GitHub の失敗 | 不達・5xx・上限／権限／404 | `github_queue.failure_kind` | 一時的なら `transient`、権限なら `precondition`、ほかは `invalid` | 設計書の表「外部の入力」のとおり | 状態を変えない |
| `verify` | `fetch` の失敗／取得後の `is_ancestor` の `GitError` | 通信／作業場所 | `GitError` | `transient`／`precondition` | 同上 | 同上 |
| `merged_files` | 件数が合わない | 応答の欠け | 関数の中 | `None` を返し、`verify` が `transient` | 同上 | 打ち直す |
| `pull_body`・`issue_marks` | 応答の形が違う | API の変化 | 関数の中 | `GitHubError` | `verify` の扱い | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `parse` | `argparse` の型 | — | 形の確かめは使えるものが無い |
| `verify` | `design_results.design_commit`、`github_queue.failure_kind` | `design_results.py`・`github_queue.py` を読んだ | `failure_kind` を使う。`design_commit` は失敗の種類を 1 つの例外にまとめ、PR 本体も返さないので使えない |
| `pull_body`・`merged_files` | `github_queue.pull_files`・`_read_file_rows`・`_old_and_new_paths`、`GitHub.pull` | 同上 | 行の読み取りは使う。`pull_files` は本体を 2 回読み、`Pull` は `changed_files` を持たない |
| `issue_marks` | `GitHub.nodes` | `github.py` を読んだ | 使う |
| `answered_holds_on` | `answered_holds`（#5304） | #5304 の関数の仕様 | 事象を巡る部分を共有し、選ぶ条件を足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `parse` | 2 つの形 | 番号が複数 | 形の違い・処置の食い違い |
| `verify` | 条件を満たす | 分岐の表の行ごと | 異常系の行ごと（設計書の「10・I4（受け取りの読み出し）」） |
| `pull_body`・`merged_files` | REST 2 回 | 101 件で 2 ページ・件数の不一致で 3 回 | 形の違う応答 |
| `issue_marks` | 1 回で読む | 本文が null・無い番号 | 形の違う応答 |
| `answered_holds_on` | その PR と head の回答の保留 | 別の PR・別の head・`seen` に欄が無い | — |

## 保留と公開の範囲

満たす決定: 決定 8、受け入れ条件 12・13

分け方の理由: 公開を絞るかは状態の行の `withheld` の 1 つで決め、書く場所は `withhold` だけにする。保留の出所の集合は `mvv_decide.GAP_ORIGINS` の 1 か所に置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `hold` | `domains/crossreview/journal.py` | 変更 | `FindingJournal.hold(fid, reason, by, returned: AbstractSet[str] = frozenset())` | `design_gap` でなくても `returned`（停止の指摘の id）なら保留へ移し、出所を `design_return` にする |
| `_finding_rows` | `domains/crossreview/report_decide.py` | 変更 | シグネチャは #5304 のまま | `withheld` の行と出所が `GAP_ORIGINS` の行を、#5304 の公開用の内容にする |
| `opening`・`replying`・`closing` | `domains/crossreview/threads.py` | 変更 | シグネチャは同じ | 同じ条件の行は公開用の内容にする |
| `candidates` | `domains/crossreview/leftover.py` | 変更 | シグネチャは同じ | `withheld` の行を自動の起票の候補にしない |
| `release_gap_holds`・`design_gate_holds`・`_judge_pull` | `domains/records/mvv_gate.py` | 変更 | シグネチャは #5304 のまま | 出所を `GAP_ORIGINS` で選び、公開の値と閲覧を限る理由を分ける |
| `check_design_gap_holds` | `progress/gate/checks.py` | 変更 | 同上 | 同上 |

- `leftover.candidates` を足すのは、自動の起票が指摘の本文（`text`）を Issue に写すためである。設計書の表「信頼の境界」は、公開されうる場所へ本文を流す経路を作らないとする。固定の文の Issue は読む人が中身を知れないので作らず、起票しなかった指摘の id を `cross-review` の結果の `warnings` に出す。
- MVV の記録のスキーマの `origin` に `design_return` を足す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `hold` | `design_gap` でも `returned` でもない | id の違い | `hold` | `None`（`cmd_hold` が `invalid`） | 終了コード 2 | 何も書かない |
| `release_gap_holds`・`design_gate_holds` | 記録を読めない | 壊れ | #5304 の扱い | 省かない | #5304 のとおり | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `hold` | 保護の指摘を移し出所が `design_return` | `design_gap` の行は今の出所のまま | `returned` に無い id |
| `_finding_rows`・`opening`・`replying`・`closing` | `withheld` の行に本文と理由が出ない | 最初のラウンドの公開 | `withheld` の無い行は今のまま |
| `candidates` | `withheld` の行を除く | 手の公開（`manual`）でも除く | — |
| `release_gap_holds`・`design_gate_holds`・`check_design_gap_holds` | 出所 `design_return` を選ぶ | 印から漏れた保留をリリースで拾う | 出所の無い行は選ばない |

## ユニットの起動と再開

満たす決定: 決定 7、受け入れ条件 10

分け方の理由: `units_invoke.py` は 990 行なので、値の組み立てを新しいモジュールに置く。実装のプラン（`impl.json`）は変えない。理由は 2 つある。引数は、今のプランのままレビューの起動の値（`review`）の末尾に足せる。プランには停止理由 `design_return` の行き先を置かないので、この停止でプランが止まる。

受け取りの値は `ndf progress retry <ステートマシンの ID> <工程> --reason <理由> --accept-design-return <key>=<処置>`（繰り返し可）で渡す。止まった工程を再開する操作は今も `retry` で、文脈へ値を書く別のコマンドを持たないためである。値は `retry` の事象と同じトランザクションで文脈のキー `accept_design_return`（文字列の配列。毎回置き換える）に書く。受け取り済みの値が残っても、`cross-review` は同じ値を何度受けても状態を変えない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `unit_env` | `progress/units_design_return.py` | 新設 | `unit_env(unit: Unit) -> dict[str, str]` | `NDF_REVIEW_UNIT` の値 |
| `stop_ref` | 同上 | 新設 | `stop_ref(report: Mapping[str, Any]) -> Optional[dict[str, str]]` | `design_return` の停止の `key` と `ref` |
| `accept_args` | 同上 | 新設 | `accept_args(values: Sequence[str], repo: str, pr: Optional[int]) -> list[str]` | その PR の `key` だけを引数にする |
| `_unit_file_and_env` | `progress/units_invoke.py` | 変更 | シグネチャは同じ | 補ったユニットを含め、環境変数へ `unit_env` を足す |
| `_unit_stop_of` | 同上 | 変更 | シグネチャは同じ | `UnitsStopped.design_return` に `stop_ref` を持たせる |
| `stopped_stage` | `progress/units_flow.py` | 変更 | シグネチャは同じ | 止まったユニットの項目に `design_return` を載せる |
| `retry_failed` | `progress/carry.py` | 変更 | シグネチャは同じ | 受け取りの値を文脈へ書く |

ユニットの PR の番号は、`stopped_stage` の `pr_of` と同じ読み方で起動の時に求める。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `stop_ref` | 停止に `outputs` の値が無い | 結果の欠け | 関数の中 | `None`（今の停止のまま） | 停止の理由は残る | 打ち直すと同じ停止と値を返す |
| `accept_args` | PR の番号が分からない | PR の前 | 呼び出し側 | 引数を足さない（`cross-review` は同じ停止を返す） | 同じ `design_return` | `retry` し直せる |
| `retry_failed` | 値の形が違う・工程の定義が入力を持たない | 渡し間違い | `design_return_accept.parse` と工程の定義 | 断る | `invalid` | 何も書かない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `unit_env` | `identity.env_name`、`_unit_file_and_env` | `units_invoke.py` を読んだ | `env_name` を使う |
| `stop_ref` | `_unit_stop_of` | 同上 | 停止の変換は使い、参照の取り出しだけを足す |
| `accept_args` | `design_return_accept.parse`、`launch_scripts.unit_review_launch` | `launch_scripts.py` を読んだ | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `unit_env`・`_unit_file_and_env` | `<課題>:<名前>` を渡す | 補ったユニット | — |
| `stop_ref`・`_unit_stop_of`・`stopped_stage` | `key` と `ref` が項目に載る | ほかの停止理由では載らない | `outputs` が無い |
| `accept_args` | 同じ PR の `key` だけ | `pr:1` と `pr:10` の `key` を取り違えない | 番号が無いと空 |
| `retry_failed` | 文脈へ書かれ、再開した子の引数に渡る | 値なしの `retry` は文脈を変えない | 形の違う値・対象でない工程 |

## 手順書・契約・用語集

満たす決定: 決定 2・3・4・7・8・9、受け入れ条件 1・2・11・13・14

分け方の理由: 関数を持たない変更である。形の正本・停止理由・上限は 1 か所に置き、手順書はそこを指す。ファイルの一覧は設計書の「設計の結果」にある。

| 対象 | 書くこと |
| --- | --- |
| `design` の SKILL.md・テンプレート・`trust-boundary.md`・`deliverables.md`・`design-writing.md` | 決定 3・4 のとおり。列の名前は写さない |
| `contracts/worker/kinds.json` の `design-check-fix` | 境界の規則の指摘を受けて、雛形からセクションを書く |
| `causes/design_return.json` | `exit` は `failed`、`route` は `conductor`、`retry` は無し |
| `records.result.schema.json`・`cross-review.result.schema.json`・`docs/contracts/` | 規則の名前と `outputs.design_return`・`design_return_ref`。生成する文書は生成し直す |
| `parallel.md`・`agent-layers.md`・`cross-review` の手順書 | 振り分け（決定 8）、`hold`、再開の順と `retry --accept-design-return`、起票の前の一覧の読み方 |
| `pre-refactoring.md`・`implementation-plan` の SKILL.md | 決定 9 |
| 用語集 | 設計書の「用語」の 4 語 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| （関数なし） | 契約の表は今の `ndf check` とスキーマの検査で確かめる | — | — |
