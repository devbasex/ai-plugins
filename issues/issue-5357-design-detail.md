# 設計の工程: 危険と失敗の形を設計で洗い出し、実装中の設計の抜けを設計へ戻す仕組みの詳細設計（#5357）

元の設計書は [issue-5357-design.md](./issue-5357-design.md)（以下「設計書」）である。この文書の「決定 N」「不変条件 IN」は設計書の決定と不変条件を、「受け入れ条件 N」は要求仕様の受け入れ条件を、「#5304」は先に実装される変更の詳細設計（[issue-5304-design-detail.md](./issue-5304-design-detail.md)）を指す。#5304 の関数は、その詳細設計の名前で書く。「時点 A〜D」は、設計書の「処理の流れ」の 2 つの表の時点を指す。

この文書で使う、NDF の中の呼び名は次のとおりである。

| 呼び名 | 意味 |
| --- | --- |
| ユニット・ユニットの PR | 実装計画で 1 つの課題を分けた実装の単位。ユニットごとに PR（ユニットの PR）を作り、スプリントのブランチへマージする |
| スプリントの PR | ユニットの PR を集めたスプリントのブランチを、main へ出す PR |
| conductor | 1 つのスプリントの工程（設計・実装・レビュー・承認の待ち）を進める AI のセッション |
| オーガナイザー | 複数のスプリントを並行に進めるときに、それぞれの conductor を束ねて調整する AI のセッション |
| 相手役・判定役・修正担当 | cross-review（複数の AI で PR をレビューする NDF の工程）の役。相手役は指摘を出すレビュー担当の AI（codex・kiro）、判定役は相手役の指摘が妥当かを確かめ、退けることもある AI、修正担当は指摘を直す AI である |
| 保護の種類（`protect`） | 指摘に付くマーカーで、秘密・認証認可・利用者のデータ・戻せない操作・人の安全のどれに関わるかを示す。相手役と判定役が付ける。種類の一覧と付け方の正本は、cross-review の指摘の基準（[review-criteria.json](../plugins/ndf/contracts/data/review-criteria.json) の `kinds.protect` と `protect`）にある |
| C・P の番号・レッドライン | 「必ず人の承認が要る操作」の表の番号。C は NDF の共通原則（[ndf-common-principles.md](../plugins/ndf/contracts/data/ndf-common-principles.md)）の表、P はプロジェクト MVV の表にある。これらの操作をレッドラインと呼ぶ。この設計で照合する番号は、NDF の共通原則と承認済みのプロジェクト MVV にある「必ず人の承認が要る操作」の表で確認する |
| プロジェクト MVV・Value <番号> | プロジェクトの Mission・Vision・Value を書いた方針の文書（このリポジトリでは `.ndf/mvv.md`）。Value <番号> はその中の Value の項目を指す |
| MVV 判定 | 承認ゲートの前に、AI が変更をプロジェクト MVV と照合する判定。利用者への承認依頼を省く条件は [pace.md](../plugins/ndf/skills/development-workflow/references/pace.md) の「MVV 判定」 にある。この設計が足すレビューの保留の扱いは設計書の決定 8 にある |
| 設計の不足（`design_gap`） | #5304 が足す、指摘の見送りの区分。修正担当が、承認済みの設計どおりでは直せない指摘を、コードを変えずに返すときに使う |
| 決定 6 の (1)〜(3) | 設計書の決定 6 が「設計に関わる指摘」として数える 3 つ。(1) 設計の不足（指摘の行の `defer` が `design_gap`）、(2) 人に問う区分へ移した設計の不足（指摘の行の `origin` が `design_gap`）、(3) 保護の種類か、実在する C・P の番号を持つ指摘 |
| 停止の台帳 | 止めた事実と、conductor が渡した受け取りを残す記録。`--state-dir` の指定によらず PR ごとに 1 つ置く（下の「駆動と結果」） |
| 巻き直し | PR を作り直して、新しい番号の PR でレビューを続けること。作り直す前の最初の PR の番号を「元の番号」と呼ぶ |
| 既定の配置（既定の保存先）・明示した保存先・選んだ保存先 | 既定の配置は `--state-dir` を省いたときの状態ファイルの保存先、明示した保存先は `--state-dir` で渡した保存先である。選んだ保存先は、その起動が実際に使う保存先（どちらか一方）を指す |
| 責了 | cross-review の終わり方の 1 つ（`signed_off`）。最後のラウンドで critical の無い修正が入り、修正担当の自己レビューを残してレビュー済みとして終える |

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
| `plugins/ndf/src/ndf/domains/records/design_boundary_rules.py` | 新設 | 欠けを指摘し、雛形を組む | `design_check_rules`・`adapters/markdown` | `design_boundary_rules` | `shape_of`・`has_section`・`kind_findings`・`covered_kinds`・`findings`・`skeleton`（新設） |
| `plugins/ndf/src/ndf/domains/records/design_check_rules.py` | 変更 | 見出しの範囲とセルの正規化を公開する | — | `design_check_rules` | `section_ranges`・`normal_cell`（改名） |
| `plugins/ndf/src/ndf/domains/records/boundary_match.py` | 新設 | パスが当たる種類を返す | `pathspec` | `boundary_match` | `layer_of`・`match`（新設） |
| `plugins/ndf/src/ndf/core/design_results.py` | 変更 | 「実装する」行の触るファイルを公開する | `inputs_decide` | `design_results` | `implementing_files`・`compared_path`（新設） |
| `plugins/ndf/src/ndf/domains/records/design_check.py` | 変更 | 設定と文書の組を読み、規則を当てる | `boundary_match`・`design_boundary_rules`・`design_results` | `design_check` | `read_base`・`layers_from`・`boundary_layers`・`touched_of`・`pairs_of`（新設）・`from_base`・`check`（変更） |
| `plugins/ndf/src/ndf/domains/records/cli.py` | 変更 | 検査に境界の入力を渡す | `design_check` | `cli` | 設計の検査のサブコマンド（呼び出しと引数 `--before-detail`） |
| `plugins/ndf/contracts/templates/design.json` | 変更 | 詳細設計を書く前の検査だけを緩める | — | プランの雛形 | 設計の検査の手順（`design-check`・`design-check-reviewed`）に `--before-detail` を付ける |
| `plugins/ndf/contracts/templates/document-review.json` | 変更 | 呼び出し元が設計の検査の引数を足せるようにする | — | プランの雛形 | 引数 `design_check_args`（既定は空）を足し、`design-check` の `run` の末尾に展開する |
| `plugins/ndf/contracts/workflow/stages/design.json` | 変更 | 設計の工程のレビューの検査だけを緩める | — | 工程の定義 | 手順 `design-review` が `document-review` プランに `with.set` で `--before-detail` を渡す |
| `plugins/ndf/contracts/templates/params.json` | 変更 | 差し込み `design_check_args` を登録する | — | 表 | — |
| `plugins/ndf/src/ndf/progress/invoke.py` | 変更 | 工程の手順の `with.set` を差し込みへ渡す | `route` | `invoke` | `_fill_from_sources`（変更） |
| `plugins/ndf/skills/design/SKILL.md` | 変更 | 単独で使うときの詳細設計を書く前の検査を緩める | — | 手順書 | 手順 5 の検査に `--before-detail` を付け、手順 6 の後の検査は既定のままにする |
| `plugins/ndf/contracts/schemas/ndf-settings/design-settings.schema.json` | 新設 | `.ndf/design.json` の形 | — | スキーマ | — |
| `plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/domains/entrypoints.json` | 変更 | 設定の行 `design-settings` を登録する | — | 表 | — |
| `plugins/ndf/contracts/data/review-criteria.json` | 変更 | 設計の PR だけの項目を持つ | — | データ | — |
| `plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py` | 変更 | 設計の PR の指示を足す | — | `criteria_decide` | `design_line`（新設）・`criteria_lines`・`reviewer_block`・`fixer_block`（変更） |
| `plugins/ndf/src/ndf/domains/crossreview/reviewing.py`、`plugins/ndf/src/ndf/domains/crossreview/fixer.py`、`plugins/ndf/src/ndf/domains/crossreview/verify.py` | 変更 | `every_section` を指示の組み立てへ渡す | `criteria_decide` | 各モジュール | 呼び出しだけ |
| `plugins/ndf/src/ndf/domains/crossreview/design_return_decide.py` | 新設 | 数える・止める・安全か・覆われているかを判定する | `criteria_decide` | `design_return_decide` | `StopFinding`・`PathHit`・`safety_of`・`reason_of`・`counted_record`・`judge`・`uncovered`・`boundary_key`（新設） |
| `plugins/ndf/src/ndf/domains/crossreview/drive_design_return.py` | 新設 | 状態を読み書きし、時点 A〜D と受け取りと停止の保留を行う | `design_return_decide`・`design_return_accept`・`design_check`・`fix_brief` | `drive_design_return` | `pending_stop`・`accept`・`check_boundary`・`at_a`・`at_b`・`catch_up`・`round_pool`・`withhold`・`outputs_of`・`hold_stop`（新設） |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 変更 | 時点ごとに `drive_design_return` を呼ぶ | `drive_design_return` | `drive` | `_start`（受け取りと停止の確かめを `_ingest_pending`・`_resend` の前へ）・`_drive_rounds`・`_round`・`_judged`・`_summary`・`_run_pool`（呼び出しを足す）・`Outcome`（欄） |
| `plugins/ndf/src/ndf/domains/crossreview/finish_decide.py` | 変更 | 終わり方 `design_return` を足し、公開を絞る指摘の本文を欠けの欄に入れない | `mvv_decide` | `finish_decide` | `FINALS`・`_finish`・`Finding`（欄）・`_gap_text`・`_open_gap`・`_held_gaps`・`_finding_gaps`・`_handed_decision` |
| `plugins/ndf/src/ndf/domains/crossreview/settings.py` | 変更 | 停止の例外が待ち秒を運ぶ | — | `DriveStopped` | `__init__`（`retry_after` を足す） |
| `plugins/ndf/src/ndf/domains/crossreview/store.py` | 変更 | 巻き直し（PR を作り直して新しい番号で続けること）の番号の対応を、既定の配置と台帳にも書き、中断した巻き直しの続きを既定の配置の対応から書き、台帳のロックを台帳の元の番号で取り、掃除が台帳の今の番号で閉じたかを見る | — | `store` | `record_current`・`resolve`・`_sweep_pr_dir`（変更）、`ledger_lock`・`register_state`・`peer_rows`・`read_restrictions`・`record_restrictions`（新設） |
| `plugins/ndf/src/ndf/domains/crossreview/cli_args.py`、`plugins/ndf/src/ndf/domains/crossreview/cli.py` | 変更 | 引数と結果の欄を足し、停止の待ち秒を結果へ載せる | `design_return_accept`・`drive_design_return` | `cli_args`・`cli` | `_run_parser`・`_hold_parser`・`_run_config`・`_emit_verdict`・`cmd_hold`・`cmd_state`・`_drive_or_stop`・`_run_locked`・`_report`・`_with_leftovers` |
| `plugins/ndf/src/ndf/adapters/git.py` | 変更 | 改名と複製の元と先の両方のパスを返す | — | `Git` | `touched_paths`（新設） |
| `plugins/ndf/contracts/causes/design_return.json`、`plugins/ndf/contracts/limits/cross-review.design-return-rounds.json`、`plugins/ndf/contracts/limits/cross-review.design-return-renewals.json`、`plugins/ndf/contracts/limits/cross-review.boundary-rename-limit.json` | 新設 | 停止理由、続いたラウンドの上限 2、受け取り後にラウンドのクォータを新しくする回数の上限 2、改名と複製を照合する候補の上限 5000 | — | 表 | — |
| `plugins/ndf/src/ndf/domains/crossreview/design_return_accept.py` | 新設 | 受け取りの値を読み、条件を確かめる | `design_return_decide`・`github_queue` | `design_return_accept` | `Action`・`AcceptPort`・`Refused`・`parse`・`verify`（新設） |
| `plugins/ndf/src/ndf/adapters/github_queue.py` | 変更 | PR 本体と、マージ済みの PR の変えたファイルを読む | `github` | `github_queue` | `pull_body`・`merged_files`（新設） |
| `plugins/ndf/src/ndf/adapters/github_pulls.py` | 変更 | 番号の Issue のラベルと本文を読む | `github` | `github_pulls` | `issue_marks`（新設） |
| `plugins/ndf/src/ndf/progress/gate/answering.py` | 変更 | PR と head への承認が含む保留を返す | — | `answering` | `answered_holds_on`（新設） |
| `plugins/ndf/src/ndf/domains/crossreview/journal.py`、`plugins/ndf/src/ndf/domains/crossreview/prior_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/carry.py`、`plugins/ndf/src/ndf/domains/crossreview/cli_report.py` | 変更 | `hold` が停止の指摘も受ける。`Finding` へ公開を絞る判定の欄を写す。公開の前に伏せる行へ公開用の識別子を発行し、使った状態ファイルを記録する。本文を伏せた指摘を、固定の文を本文にせずに引き継ぐ | `mvv_decide`・`store` | `FindingJournal`・`prior_decide`・`carry`・`cli_report` | `hold`・`findings`・`carry`・`merge_marks`・`enter`・`recorded`（変更）、`with_public_refs`・`sync_restrictions`・`refill_withheld`・`cli_report.prepare_public`（新設）、`Carried`（`withheld`・`withheld_ref` の欄）、`carry.carry`・`cli_report._publish`（呼び出し） |
| `plugins/ndf/src/ndf/domains/crossreview/report_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/threads.py`、`plugins/ndf/src/ndf/domains/crossreview/leftover.py` | 変更 | 公開を絞る行の本文を外へ出さない | — | 各モジュール | `public_row`（新設）・`_finding_rows`・`_open_item`・`open_block`・`opening`・`replying`・`closing`・`candidates` |
| `plugins/ndf/src/ndf/domains/records/mvv_decide.py`、`plugins/ndf/src/ndf/domains/records/mvv_gate.py`、`plugins/ndf/src/ndf/progress/gate/checks.py`、`plugins/ndf/contracts/schemas/internal/mvv-validation.schema.json` | 変更 | 出所の集合で保留を選び、公開を絞る行の条件を持つ | `mvv_decide` | 各モジュール | `GAP_ORIGINS`・`restricted`・`public_id`・`approved_redlines`（新設）・`release_gap_holds`・`design_gate_holds`・`check_design_gap_holds`・`_judge_pull` |
| `plugins/ndf/src/ndf/progress/units_design_return.py` | 新設 | ユニットの経路の値を作る | `design_return_accept` | `units_design_return` | `unit_env`・`stop_ref`・`accept_values`・`accept_args`（新設） |
| `plugins/ndf/src/ndf/progress/units_invoke.py`、`plugins/ndf/src/ndf/progress/units_flow.py` | 変更 | 環境変数・引数・停止の参照を運ぶ | `units_design_return` | `units_invoke`・`units_flow` | `_unit_file_and_env`・`_unit_stop_of`・`stopped_stage`・`UnitsStopped`（欄） |
| `plugins/ndf/src/ndf/progress/units_wait.py`、`plugins/ndf/src/ndf/progress/run.py` | 変更 | 工程が動いている間に、止まったユニットの停止の参照を見せ、受け取りの値つきで再開を頼めるようにする | `units_design_return` | `units_wait`・`run` | `UnitsReader.unit` の項目・`request_resume`・`Requests.take`・`Requests.open`・`resume` の引数・`_cmd_resume` |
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
| `kind_findings` | 同上 | 新設 | `kind_findings(text: str, path: str, kind: str, shape: Shape) -> list[BoundaryFinding]` | 1 つの種類の欠けの指摘。表か `該当なし` の欄と、`external_input` ではテスト設計の行も見る |
| `covered_kinds` | 同上 | 新設 | `covered_kinds(text: str, shape: Shape) -> frozenset[str]` | `kind_findings` が 0 件の種類 |
| `findings` | 同上 | 新設 | `findings(text: str, path: str, required: frozenset[str], shape: Shape) -> list[BoundaryFinding]` | 求める種類ごとの `kind_findings` の和 |
| `skeleton` | 同上 | 新設 | `skeleton(kinds: frozenset[str], shape: Shape) -> str` | 貼れる形の雛形 |
| `section_ranges`・`normal_cell` | `domains/records/design_check_rules.py` | 変更 | 今の `_ranges`・`_normal` のまま公開名にする | 2 つの規則のモジュールで同じ読み方を使う |

- `findings` の `required` は、パスで当たった種類である。本文にセクションがあれば、`required` に無い種類も含めて 2 つの種類すべてに表か `該当なし` を求める。この切り替えは呼び出し側でなくこの関数が行う（I6）。
- `BoundaryFinding` は `rule`・`path`・`line`・`text` を持つ。`boundary_missing` の `text` の後ろに `skeleton` を添える。
- 種類ごとの判定は `kind_findings` の 1 か所だけに書き、`findings` と `covered_kinds` はどちらもこれを呼ぶ。表「外部の入力」が埋まっていても、テスト設計の行が無いか値が規則に合わなければ、`external_input` は覆われていない。設計の検査と止める条件 `boundary` が、同じ文書で同じ欠けを見つけるためである。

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
| `shape_of` | 正本のキーが欠ける | プラグインの壊れ | `shape_of` | 例外を上げて止める（欠けを「当たらない」にしない） | `stopped`（`config_broken`）、終了コード 2 | 無し。直して再実行できる |
| `findings` | 表の列が足りない・列の名前が違う | 書き間違い | `findings` | 欠けた列を `boundary_blank` にする | 検査の `check_failed` | 直して再実行できる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `shape_of` | `contracts.load_json` | `grep -rn "load_json" src/ndf/domains` | 読み込みは使う。型への変換は無い |
| `has_section`・`kind_findings`・`covered_kinds`・`findings` | `adapters/markdown`（`atx_headings`・`gfm_tables`・`code_lines`）、`design_check_rules`（`_ranges`・`_normal`・`blank`） | `design_check_rules.py` を読んだ | 使う。`blank` は `—` も空とするので、`dash_allowed` の列だけ別に見る |
| `skeleton` | 雛形を組む部品 | `grep -rn "def skeleton\|def template_of" src/ndf` | 無いので作る |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `shape_of` | 配る正本が読める | — | キーが欠けると例外 |
| `has_section` | 見出しがある | コードブロックの中の見出しは数えない | — |
| `kind_findings`・`covered_kinds` | 埋まった表と `該当なし` の種類を返す | 欠けのある行が 1 つでもあれば含めない。表「外部の入力」が埋まり、テスト設計の行が無いか値が規則に合わない文書では、`external_input` を含めず、同じ文書の `findings` も同じ欠けを返す | セクションが無ければ空 |
| `findings` | 雛形を埋めた本文で 0 件 | 行が 0・`該当なし:` の理由が空・埋まった行と欠けた行の混在 | 列の欠け |
| `skeleton` | 組んだ雛形を埋めると `findings` が 0 件 | 種類が 1 つ | — |

## 触るファイル・照合・設定

満たす決定: 決定 1、受け入れ条件 3・15、不変条件 I3

分け方の理由: 照合は設計の検査と止める条件 `boundary` の両方が呼ぶので、git を読まない 1 つの関数にする。分岐点と HEAD の設定は、呼び出し側がコミットごとの層の並びで渡し、1 つのパターンの列に結合しない（決定 1）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `layer_of` | `domains/records/boundary_match.py` | 新設 | `layer_of(settings: Optional[Mapping[str, Any]]) -> Mapping[str, tuple[str, ...]]` | 1 時点の設定から種類ごとのパターンを取る |
| `match` | 同上 | 新設 | `match(layers: Sequence[Mapping[str, Sequence[str]]], paths: Iterable[str]) -> dict[str, frozenset[str]]` | 当たったパスと種類。層ごとに `GitIgnoreSpec` で照合し、和をとる |
| `implementing_files` | `core/design_results.py` | 新設 | `implementing_files(text: str) -> ImplementedFiles` | 「実装する」行の触るファイル（`files`）と、読めない理由（`unreadable`） |
| `compared_path` | 同上 | 新設 | `compared_path(value: str) -> str` | 今の `_compared_path` を公開名にする |

`ImplementedFiles.unreadable` に入れるのは、「設計の結果」の表が無いことと、「実装する」行のセルが空か読めないことである。扱いが「実装する」以外の行は読まない。

`design-settings.schema.json` は、今ある `.ndf/design.json` の `version`・`representative_repos`（テンプレートが参照する）をそのまま許す。足すのは `boundary_paths`（`trust`・`external_input` の文字列の配列。どちらも省ける）と `boundary_rename_limit`（正の整数。省ける）である。ファイル名を `design.schema.json` にしない理由は次のとおりである。設定の行の id とスキーマの名前は一致させる必要がある（`checks/spec_model.ndf_settings`）。id `design` は保存先の表で設計書の行が使っていて、同じ id を 2 つ置けない。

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

## 設計の検査のエントリポイント

満たす決定: 決定 1・2、受け入れ条件 3・5・15・16、不変条件 I3

分け方の理由: ファイルと git を読むのはこのモジュールだけにする。`from_base`・`from_files` の返り値は変えず、設定の読み取りと文書の組は別の関数にする。設定の blob は、`from_base` が変更前の文書を読む既存の `g.blobs` に加えて読む（下の「git の起動の回数」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `read_base` | `domains/records/design_check.py` | 新設 | `read_base(root: Path, base: str, remote: str, settings: bool, git_of: Callable[[Path], git.Git] = git.Git) -> BaseRead` | 今の `from_base` の本体を移す。返り値の `BaseRead` は、検査する文書（`targets`）、分岐点から消えたか改名された設計文書の元のパス（`removed`）、分岐点と HEAD の設定の blob（`settings_blobs`。`settings` が偽なら空）を持つ。`from_base` は `read_base(..., settings=False).targets` を返す |
| `layers_from` | 同上 | 新設 | `layers_from(raws: Sequence[Optional[bytes]], where: Sequence[str]) -> BoundaryLayers` | 読んだ設定の blob を層にする。git もファイルも読まない |
| `boundary_layers` | 同上 | 新設 | `boundary_layers(g: git.Git, root: Path, commits: Sequence[str]) -> BoundaryLayers` | `commits` の `.ndf/design.json` を `g.blobs` の 1 回で読み、`layers_from` に渡す。`commits` が空なら作業場所のファイルを 1 層にする。止める条件 `boundary` の `check_boundary` とファイル指定の検査が使う。返り値の `BoundaryLayers` は、層ごとのパターン（`layers`。`tuple[Mapping[str, tuple[str, ...]], ...]`）と、改名と複製を照合する候補の上限（`rename_limit: int`）を持つ。上限は最初の層（分岐点）の `boundary_rename_limit` から読み、無ければ上限の表の値にする。パターンと上限を同じ blob の読み出しで返すのは、上限を別に読むと同じ設定を 2 回読み、片方だけが壊れた設定を見落とすためである |
| `pairs_of` | 同上 | 新設 | `pairs_of(targets: Sequence[Target], removed: Sequence[str], read: Callable[[str], Optional[str]]) -> list[DesignDoc]` | 検査する文書と消えた文書のうち、設計書か詳細設計書の名前のものから、同じ番号の並びの組を作る |
| `touched_of` | 同上 | 新設 | `touched_of(doc: DesignDoc) -> Touched` | 組の種類ごとの取り出し元から触るファイルを返す。返り値の `Touched` は、触るファイル（`files`）、確定できない理由（`unreadable`）、`legacy-refactor` の形で詳細設計書が無いか（`detail_missing: bool`）を持つ |
| `check` | 同上 | 変更 | `check(targets: Sequence[Target], boundary: Optional[BoundaryInput] = None) -> dict[str, Any]` | 今の規則に、設計文書の組ごとの境界の規則を足す |

- `BoundaryInput` は `layers`・`docs`・`shape`・`before_detail` を持つ。`records/cli` が組んで渡す。
- `records/cli` は、先に文書を集めて `pairs_of` で組を作り、組が 1 つも無ければ設定を読まずに `check(targets)` を返す。設定を読むのは組があるときだけにする。`documentation` のレビューも共有の検査を通るので、設計文書を変えていない検査や設計文書の名前でないファイルの検査には、`config_broken` などの新しい止め方を及ぼさない。
- 組の 2 つの文書は、同じスナップショットから読む。検査する文書の `Target.text` は、`--base` でもファイル指定でも作業場所（未コミットと未追跡を含む）から読まれる。そのため `read` も作業場所を読み、組の相方を HEAD から読まない。今の設計のプランも、worker が書いた作業場所で検査を打ち、通った後に push している（この設計では変えない）。そのため、検査の入力と push の前の作業場所は同じものになる。
- 自動で読むファイルにも、今の `_tree_text` と同じ制約を当てる。コマンドが自分で探して読むのは、組の相方とファイル指定のときの `.ndf/design.json` である。どこかの階層がシンボリックリンクのものや、作業場所の中の通常ファイルでないものは読まない。相方なら読めない理由を `unreadable` に入れ、設定なら `config_broken` で止める。作業場所の外の内容を `items[].text` と診断に出さないためである。
- 起点の層は分岐点（`merge_base`）と `HEAD` の 2 つである。層は設定の履歴を読むためのもので、文書の読み先とは別である。

#### 組の作り方

組の起点は、同じ番号の並びを持つ設計書（`issues/issue-<番号の並び>-design.md`）と詳細設計書（`issues/issue-<番号の並び>-design-detail.md`）の 2 つの名前だけで確定する。`DESIGN_FILE` は `issue-4879-design-decisions.md` や `issue-4879-design-detail-2.md` のような補足の文書にも一致するが、補足の文書は組の起点にも相方にもしない。補足の文書だけが変わった検査では組を作らず、新しい規則を当てない。補足の文書にも、今の `unnamed_redline` は今のとおり当てる。

- ファイル指定では、名前を判定する前に、リポジトリの中のパスをリポジトリのルートからの相対パスにそろえる。`issues/...`、`./issues/...`、同じファイルの絶対パスは、同じ組として扱う。そろえるのは名前の判定と組の照合だけで、`Target.path` と結果の `items[].name` は今のとおり指定された形のままにする
- `--base` では、`read_base` が `--name-status` の削除（`D`）と改名（`R`）の元のパスのうち、設計書か詳細設計書の名前のものを `removed` に入れる（今の `_name_status` は削除を除くので、検査する文書には足さない）。`pairs_of` は `removed` の番号の並びも組の候補にし、その番号の設計書と詳細設計書を作業場所から `read` で読む。その番号でどちらの文書も作業場所に残っていなければ、組を作らない。片方でも残っていれば、その番号の組として検査する。そのため、完了した設計書と詳細設計書をそろって確定仕様（`docs/`）へ移した差分は検査されず、設計書を変えずに詳細設計書だけを消した PR は、作業場所に残る設計書の組として検査される

#### 緩める検査（`before_detail`）

`before_detail` は、詳細設計書をまだ書いていない時点の検査と、承認に渡す版の検査を分ける。既定（偽）は厳しい側で、`legacy-refactor` の形で詳細設計書が無ければ `boundary_unknown` で止める。設計の検査の手順は共有の部品（`contracts/templates/parts/steps.json` の `design-check`）にあり、設計・詳細設計・設計の PR のレビュー（`design-pr-review`）・文書のレビュー（`document-review`）の各プランが使う。承認に渡す最後の検査は、レビューの直しの後に `design-pr-review` が打つこの共有の検査である。そのため既定を厳しくする。

`--before-detail` を付けるのは、詳細設計を書く前の検査だけである。詳細設計の工程とそれより後の呼び出し、詳細設計を書いた後の検査には付けない。呼び出しごとの扱いは次の表のとおりである。

| 呼び出し | 付け方 |
| --- | --- |
| 設計のプラン（`contracts/templates/design.json`）の `design-check` と `design-check-reviewed` | 手順の `run` を上書きして付ける |
| 設計の工程（`contracts/workflow/stages/design.json`）の手順 `design-review` が呼ぶ `document-review` プランの `design-check` | `document-review` の雛形に差し込み `design_check_args` を足し、`design-check` の `run` の末尾に展開する。工程の手順 `design-review` だけが値 `["--before-detail"]` を渡す（下の「工程の定義からプランへ値を渡す経路」） |
| 工程 `document-review`（詳細設計の後）が呼ぶ同じプラン、`design-pr-review` と詳細設計のプラン | 付けない |
| プランを使わずに `design` の Skill を単独で使うとき、手順 5（詳細設計を書く前）の `ndf records design check --base` | 詳細設計を書くモード（`standard`・`legacy-refactor`）では、手順 5 の検査に `--before-detail` を付ける。手順 6 で詳細設計を書いた後、push の前に打つ検査には付けず、厳しい既定で打つ |

Skill の単独の手順を分けるのは、プランから進める利用者と Skill を単独で使う利用者が、同じ段階で同じ判定を受けるようにするためである（Value 15「人も AI も同じ入口から使える」）。手順 5 に付けなければ、パターンを設定したプロジェクトの `legacy-refactor` で、単独の利用者だけが詳細設計を書く前に `boundary_unknown` で止まる。

工程の定義からプランへ値を渡す経路: これまで、`invoke.stage_run` は工程の手順の `with` の値を `StageRun.args` に入れていたが、プランの差し込みを決める `_fill_from_sources` は工程の入力（`run.inputs`）と上書き（`run.overrides`）だけを読み、`args` を読んでいなかった。また、差し込みは `contracts/templates/params.json` に定義が無ければ、テンプレートの読み込み時に断られる。そのため、雛形と工程の定義を変えるだけでは `--before-detail` が描画されたプランまで届かない。この設計では次の 3 つを変える。

| 変える所 | 変え方 |
| --- | --- |
| `contracts/templates/params.json` | 差し込み `design_check_args` を、文字列の並び（`list` が真）で既定を空の並びとして登録する。既定が空なので、ほかの工程と単発のプランの描画は変わらない |
| `contracts/workflow/stages/design.json` | 手順 `design-review` の `with` に、`plan` と並べて `set`（差し込みの名前から値への対応）を置き、`{"design_check_args": ["--before-detail"]}` を書く |
| `progress/invoke.py` の `_fill_from_sources` | 工程の入力の値の後、上書きの値の前に、`run.args` の `set` のうちテンプレートの差し込みにある名前の値を足す。テンプレートの差し込みに無い名前は、黙って捨てずに `model.Refused` で断る |


`--before-detail` のとき、`legacy-refactor` の形で詳細設計書が無いことは止めず、`warnings` に「詳細設計書がそろった時点で触るファイルを確かめる」と書く。詳細設計書が読めない・モジュールマップが読めないときは、どちらでも `boundary_unknown` にする。詳細設計の工程を通った後のレビューの直しで詳細設計書が消えても、承認に渡す前の検査が止める。

#### git の起動の回数

Value 2 の「費用が増える仕組みを足すときは、その理由と代わりの案が示される」に沿って、設計の検査で増える git の起動を比べる。今の `from_base` は、分岐点を解決し、追跡済みの対象があれば `g.blobs` で変更前の文書をまとめて読む。

| 検査 | 案 A: 設定を別の `g.blobs` で読む | 案 B（採る）: 既存の読み出しに設定を加える |
| --- | --- | --- |
| 設計書・詳細設計書の組が無い（`documentation` のレビューなど） | 1 回増える | 増えない（組が無ければ設定を読まない） |
| `--base` で、追跡済みの設計文書を変えた | 1 回増える | 増えない（変更前の文書と同じ `g.blobs` に、分岐点と HEAD の `.ndf/design.json` を足す） |
| `--base` で、追加・未追跡の設計文書だけを変えた | 1 回増える | 1 回増える（今は `g.blobs` を打たないので、設定の 2 つの blob だけを読む） |
| `--base` で、設計書と詳細設計書をそろって `docs/` へ移した（どちらも作業場所に残らない） | 1 回増える | 増えない（組ができないので設定を読まない） |
| `--base` で、詳細設計書を消しただけで、設計書は作業場所に残る | 1 回増える | 1 回増える（今の `_name_status` は削除を除くので変更前の文書を読む `g.blobs` は打たれない。`removed` から組の候補を拾うので、設定の 2 つの blob を読む `g.blobs` が 1 回要る） |
| ファイル指定 | 増えない（作業場所のファイルを読む） | 増えない |

案 B を採る。案 A は `--base` で組がある検査を 1 回打つたびに git を 1 回多く起動し、組が無い検査でも設定を読むためである。案 B では、`read_base` が `settings` が真のとき、設定の blob を読む前に、組ができるかを確定する。組ができるのは、設計書か詳細設計書の名前の検査する文書があるときか、`removed` の番号の設計書か詳細設計書が作業場所に残っているときである。`removed` だけが候補のときは、`read_base` がその番号の 2 つのパスが作業場所にあるかを先に確かめる（ファイルの有無を見るだけで、git は起動しない）。組ができるときだけ、設定の blob を既存の `g.blobs` に加える。設計書と詳細設計書をそろって確定仕様（`docs/`）へ移した差分では組ができないので、設定を読まない。分岐点は `read_base` が解決した値を使い、設定のために解決し直さない。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `touched_of` | 「設計の結果」があり、詳細設計書が無い | 表の触るファイル |
| `touched_of` | 両方ある | 表とモジュールマップの和 |
| `touched_of` | 「設計の結果」が無く「現状の構造」「変更後の構造」がある（`legacy-refactor` の形。モードは読まない）。詳細設計書がある | モジュールマップのパス。詳細設計書かモジュールマップが読めなければ、その理由を `unreadable` に入れる。モジュールマップにファイルの行が 1 つも無いとき（`map_paths` が空の並びを返すとき）も、「モジュールマップにファイルの行が無い」を `unreadable` に入れる。このモードではモジュールマップが触るファイルの唯一の取り出し元なので、空の並びを「触るファイルが無い」と読まない |
| `touched_of` | `legacy-refactor` の形で、詳細設計書が無い | `detail_missing` を真にし、`unreadable` には入れない |
| `touched_of` | 「設計の結果」が無く、「現状の構造」「変更後の構造」の 2 つもそろわない（どの書式にも当てはまらない） | 触るファイルの取り出し元を確定できない理由を `unreadable` に入れる。空のファイル一覧だけを返さない |
| `check` | 組が無い（設計文書の名前でないファイルと補足の文書だけ） | 今の `unnamed_redline` だけ。設定を読まない |
| `check` | どの層にもパターンが無い | 触るファイルを読まず、セクションを書いた設計書だけを見る。`warnings` に「パスでは当てていない」 |
| `check` | パターンがあり `unreadable` が空でない | `boundary_unknown` |
| `check` | パターンがあり、`detail_missing` が真で、`before_detail` が真 | 触るファイルを照合せず、`warnings` に「詳細設計書がそろった時点で触るファイルを確かめる」 |
| `check` | パターンがあり、`detail_missing` が真で、`before_detail` が偽 | `boundary_unknown` |

項目の `rule` は指摘ごとの規則名で、`summary` は規則ごとの件数にする。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `layers_from` | JSON でない・スキーマに合わない・パターンが読めない | 設定の壊れ | `contracts.broken_rules` と `match` | `DesignCheckError` の子（`kind` が `config_broken`）で止める | `stopped`（`config_broken`）。診断には、設定ファイルのパス（どの時点かを含む）と、破ったスキーマの場所と規則の名前（`contracts.broken_rules`）だけを載せる。JSON の読み取りの失敗とパターンの読み取りの失敗も、設定の値と例外の文を載せず、行の番号や配列の位置だけを書く | 設定を直して再実行 |
| `boundary_layers`・`layers_from` | ある時点に設定が無い | 未導入・この PR で追加 | blob が `None` | 空の層にする | — | — |
| ファイル指定の設定の読み取り | `.ndf/design.json` がシンボリックリンクか、作業場所の中の通常ファイルでない | 作業場所の構成 | `_tree_text` と同じ確かめ | 読まずに止める | `stopped`（`config_broken`）。リンク先の内容は載せない | 直して再実行 |
| `pairs_of` | 組の設計書が無い（詳細設計書だけがある） | 書きかけ | `read` が `None` | 欠けた組として `boundary_unknown`（パターンがあるときだけ） | 検査の `check_failed` | 直して再実行 |
| `pairs_of` | 相方がシンボリックリンクか、作業場所の中の通常ファイルでない | 作業場所の構成 | `_tree_text` と同じ確かめ | 読まず、理由を `unreadable` に入れる（パターンがあれば `boundary_unknown`） | 検査の `check_failed`。リンク先の内容は載せない | 直して再実行 |

`contracts.schema_errors` は使わない。誤りの文に入力の値を含むので、型を間違えた設定の値（貼り付けた秘密や利用者のデータを含み得る）が、`DesignCheckError` の文字列を通じて標準出力と結果 JSON に出るためである。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read_base` | `design_check.from_base`・`_name_status`・`_tree_text`、`git.Git.blobs` | `design_check.py` を読んだ | 本体を移して使う |
| `boundary_layers`・`layers_from` | `git.Git.blobs`、`contracts.broken_rules`、`core/places.file_relpath` | `design_check.from_base`・`contracts/__init__.py`・`places.py` を読んだ | 使う。`contracts.schema_errors` は値を含むので使わない |
| `pairs_of` | `core/issue_docs`（`DESIGN_FILE`・`design_issues`）、`_tree_text` | `grep -n "DESIGN_FILE" -r src/ndf` | `DESIGN_FILE` は補足の文書にも一致するので、組の名前の確定には使わず、番号の並びの取り出しに使う |
| `touched_of` | `implementing_files`・`map_paths` | — | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_base` | 追跡済みの設計文書を変えた `--base` で、設定の blob を変更前の文書と同じ `g.blobs` の 1 回で読む（git の起動を差し替えて回数を数える） | 組の候補が無ければ設定を読まない。追加の設計文書だけなら `g.blobs` が 1 回。詳細設計書だけを消すと `removed` に入り、設定を読む `g.blobs` が 1 回。設計書と詳細設計書をそろって `docs/` へ移すと、設定を読む `g.blobs` を打たない | 差分を読めない |
| `layers_from`・`boundary_layers` | 2 つの時点の層を返す | 片方の時点に無い | 壊れた JSON で `config_broken`。型を間違えた設定の値が、診断の文と結果 JSON に出ない |
| `pairs_of` | 設計書と詳細設計書が 1 組 | 詳細設計書だけが変わった。作業場所で直した未コミットの設計書を、相方としてその内容のまま読む。設計書を変えずに詳細設計書だけを消した `--base` で、残る設計書の組を検査し、`legacy-refactor` なら既定の検査で `boundary_unknown`。設計書と詳細設計書をそろって `docs/` へ移した `--base` では、組を作らず、`.ndf/design.json` も読まない。`./issues/...` と絶対パスの指定が同じ組になる。補足の文書（`-design-decisions.md`・`-design-detail-2.md`）だけが変わっても組を作らない | 設計書が無い。相方がシンボリックリンクなら読まず、リンク先の内容が `items[].text` に出ない |
| `touched_of` | 分岐の表の各行 | `legacy-refactor` の形で詳細設計書が無いと `detail_missing` が真、読めないと `unreadable`。モジュールマップが見出しと区切りの行だけの表なら `unreadable` で、パターンがあれば既定の検査でも `--before-detail` でも `boundary_unknown` | どの書式にも当てはまらない設計書で `unreadable` が空でない |
| `check` | 設定なしで今と同じ結果 | ファイル指定の別名のファイル。`detail_missing` で `before_detail` が真なら警告で通し、偽（既定）なら `boundary_unknown`。`design-pr-review` のレビューの直しで詳細設計書を消した版は、既定の検査で `boundary_unknown` になる | `boundary_unknown`。組の無い検査は、`.ndf/design.json` が壊れていても今と同じ結果で `config_broken` にならない |
| `records/cli`（ファイル指定） | — | — | `.ndf/design.json` がシンボリックリンクなら `config_broken` で、リンク先の内容が出ない |

プランのテストでは、`legacy-refactor` で設定にパターンがある設計工程が、手順 `design` から `design-review` の `document-review` プランを通って詳細設計へ進めることを確かめる。`design-review` が組んだ `document-review` プランの `design-check` に `--before-detail` が付き、工程 `document-review` が組んだ同じプランには付かないことも確かめる。工程の定義（`stages/design.json` の `with.set`）から、`_fill_from_sources` の差し込みを経て、描画されたプランの `design-check` の argv の末尾に `--before-detail` が載るまでを、描画した結果で確かめる。`params.json` に無い名前を `with.set` に書いた工程は、`model.Refused` で断られることも確かめる。

## 指摘の基準

満たす決定: 決定 5、受け入れ条件 7・8・9

分け方の理由: 文は表に置き、組み立ての関数は真偽の引数 1 つで切り替える。引数は #5304 が `fixer_block` に足す `design_pr` と同じ名前にし、呼び出し側は `cfg.every_section` を渡す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `design_line` | `domains/crossreview/criteria_decide.py` | 新設 | `design_line(key: str) -> str` | 表の `design_pr` の 1 項目を返す |
| `criteria_lines` | 同上 | 変更 | `criteria_lines(focus, mvv=None, design_pr: bool = False) -> list[str]` | `design_pr` なら基準 7 を番号の順に入れる |
| `reviewer_block` | 同上 | 変更 | `reviewer_block(focus, mvv=None, design_pr: bool = False) -> list[str]` | 基準の一覧の前に確かめる順（`reviewer_order`）を入れる。指示の中の「指摘に書かないもの」（まず起きない条件での異常処理など）を並べた行の後に、境界の時点の注記（`not_written_note`）を入れる |
| `fixer_block` | 同上 | 変更 | `fixer_block(focus, mvv=None, design_pr: bool = False) -> list[str]` | 直す順の 1 文と注記 |

表のキー `design_pr` は `number`（`7`）・`criterion`・`not_written_note`・`reviewer_order`・`fixer_order`・`verify_result` を持つ。相手役への指示には「指摘に書かないもの」を並べた行があるが、今の判定役の指示にはこの行が無い。そのため、この設計では `verify._prepare` が基準の行の末尾へ `verify_result` と `not_written_note` を 1 回ずつ足す。`verify_decide.instruction` は変えない。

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
| `safety_of` | `domains/crossreview/design_return_decide.py` | 新設 | `safety_of(protect: Collection[str], mvv: Optional[str], redlines: AbstractSet[str]) -> bool` | 保護の種類があるか、`mvv` の値全体が `redlines` にあるか |
| `reason_of` | 同上 | 新設 | `reason_of(row: Mapping[str, Any], redlines: AbstractSet[str]) -> Optional[str]` | `design_gap`・`design_gap_exception`・`redline`・`protect`・数えない（`None`） |
| `counted_record` | 同上 | 新設 | `counted_record(round_no: int, rows: Sequence[Mapping[str, Any]], redlines: AbstractSet[str]) -> dict[str, Any]` | そのラウンドで新しく出た数える指摘の id と理由 |
| `judge` | 同上 | 新設 | `judge(counted: Sequence[Mapping[str, Any]], limit: int, accepted_through: int) -> Optional[Judgement]` | 数えた記録の並びから、止める条件と数えたラウンド |
| `uncovered` | 同上 | 新設 | `uncovered(hits: Mapping[str, AbstractSet[str]], listed: Optional[AbstractSet[str]], covered: AbstractSet[str]) -> tuple[PathHit, ...]` | 覆われていないパス・種類・理由・`safety` |
| `boundary_key` | 同上 | 新設 | `boundary_key(repo: str, pr: int, head: str, hits: Sequence[PathHit]) -> str` | 停止の `key`（並べ替えた組と HEAD のハッシュの先頭 12 文字） |

- `counted_record`・`judge`
  - 事前条件: `rows` は判定役の確認を終えたジャーナルの行。「新しく出た」は行の `round` が `round_no` と一致すること（持ち越しは前の番号を持つ）。
  - 事後条件: 同じ入力には同じ結果。`judge` は状態を持たず、保護だけで達した回数は並びを頭から読み直して数える。
- 設計書の決定 6 の (2)（人に問う区分へ移した設計の不足）は、指摘ジャーナルの行の `origin` だけで見分ける。#5304 の取り込みは、修正担当の結果を読んだときに行へ `origin` を書き、MVV の記録の行はその同じ取り込みから作られる。正本はジャーナルの行で、MVV の記録は読まない。2 つの記録を突き合わせると、食い違ったときにどちらで数えるかが実装によって変わるためである。`origin` を持たない行（#5304 より前に書かれた行）は、出所が無いものとして読み、(2) に数えない。#5304 が先にマージされるので、この変更が数えるラウンドの行はすべて `origin` を持つ。
- `mvv` は指摘の行の値そのもので、`C7` のような 1 つの文字列か `None` である。`safety_of` は値全体が `redlines` にあるかを見る。文字列を集合として走査すると `C`・`7` の文字に分かれ、実在する番号を見落とすためである。`findings[]` の `mvv` の配列は、真のときだけこの値 1 つを入れて作る。
- `StopFinding` は設計書の `findings[]` の欄を持つ型である。`resolved` は、次の 3 つがすべて成り立つときに真にする。指摘の終わり方が「直した」であること、判定役が指摘を退けていないこと、理由が `protect` であること。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `reason_of` | 判定役が退けた（`criteria_decide.is_lowered`） | `None` |
| `reason_of` | 区分 `defer` が `design_gap` | `design_gap`（重要度を問わない） |
| `reason_of` | 行の `origin` が `design_gap` | `design_gap_exception`（同上） |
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
| 改名と複製を照合する候補の上限 | 設定値 | 既定は `contracts/limits/cross-review.boundary-rename-limit.json`（`count`）。プロジェクトは `.ndf/design.json` の `boundary_rename_limit` で上書きする | 5000 |
| 上限のラウンドの数 | 設定値 | `contracts/limits/cross-review.design-return-rounds.json`（`count`） | 2 |
| 受け取り後にラウンドのクォータを新しくする回数 | 設定値 | `contracts/limits/cross-review.design-return-renewals.json`（`count`） | 2 |
| 状態ファイルの `design_return` | 型 | PR の状態ファイル（読み書きは `drive_design_return` だけ） | `counted_rounds`（番号 → 記録）だけを持つ。停止と受け取りは停止の台帳を正本にし、状態ファイルには写さない。2 か所に持つと、別の `--state-dir` の起動で片方だけが変わり、食い違うためである |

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
| `safety_of` | 5 つの種類と実在の番号で真。保護の種類が無く `mvv` が文字列 `C7` の、ジャーナルの実際の形の行で真 | `Value 5`・表に無い番号で偽 | 欄が空 |
| `reason_of` | 分岐の表の行ごと | 退けた指摘・保護だけの minor | 欄の無い行・`origin` の無い行 |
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
| `at_a` | 同上 | 新設 | `at_a(run: _Run, round_no: int) -> Optional[Mapping[str, Any]]` | 仮に判定し、`design_gap`・`redline` に当たれば数えた記録と停止を書く |
| `at_b` | 同上 | 新設 | `at_b(run: _Run, round_no: int) -> Optional[Mapping[str, Any]]` | 数えた記録を番号ごとに 1 回だけ書いて判定する |
| `catch_up` | 同上 | 新設 | `catch_up(run: _Run) -> Optional[Mapping[str, Any]]` | 修正の記録を持つのに `counted_rounds` に無いラウンドを `at_b` で確定する |
| `round_pool` | 同上 | 新設 | `round_pool(run: _Run, given: str) -> str` | 受け取り済みの停止の数から、再開後のラウンドを数える区分を返す |
| `withhold` | 同上 | 新設 | `withhold(run: _Run) -> None` | 保護の種類か実在の番号を持つ行に `withheld` を書く |
| `outputs_of` | 同上 | 新設 | `outputs_of(run: _Run, stop: Mapping[str, Any]) -> tuple[dict[str, Any], Path]` | 結果 JSON へ載せる参照（`key`・`stop`）と、停止の全体を書いた結果ファイル |
| `hold_stop` | 同上 | 新設 | `hold_stop(data: dict, key: str, reason: str, by: str) -> Mapping[str, Any]` | `boundary` の停止を保留の対象にする |
| `_finish` | `domains/crossreview/finish_decide.py` | 変更 | シグネチャは同じ | `final` が `design_return` なら `stopped`（`design_return`）を、予備延長枠・保留の判定より前に返す |

- ユニットの経路は `NDF_REVIEW_UNIT` があり、課題の番号が決まるときである。`cli._run_config` が `RunConfig` の欄 `review_unit`（課題の番号の組。空ならユニットでない）にする。環境変数が決めるのは、新しい停止を判定するかだけである。ユニットでなければ `check_boundary`・`at_a`・`at_b`・`catch_up` は何もせず、停止の台帳も作らない。`withhold` は、ユニットかどうか・台帳があるかによらず、すべての `run` で行う。公開するかの判定は、止めるかの判定と目的が違うためである。設計の PR やスプリントの PR のように台帳の無い PR でも、相手役が保護の種類を付けただけの指摘は `restricted` のほかの条件に当たらず、`withhold` を省くと最初の公開で本文が出る。公開のリポジトリへ公開していない情報を置くことは、人の承認が必要な操作（P4）で、Value 17「他社の実データをリポジトリ・Issue・PR・CI の記録に置かない」にも反する。環境変数を渡さずにユニットの PR を手で再開した場合も同じに書く。下の「累積の上限」（台帳でのクォータの確保と累計の上限の判定）は、ユニットの経路か、PR の台帳が既にあるときだけ効く。そのため、設計の PR やスプリントの PR のように台帳の無い PR の `run` は、ラウンドを台帳で数えず、累計の上限でも止まらない。一方、`pending_stop` と `accept` は環境変数によらず、下の停止の台帳に記録された停止を読む。そのため、環境変数の無い `cross-review run`（手で打った再開など）でも、受け取っていない停止があればラウンドを始めずに同じ停止を返す。停止の記録には課題の番号（`issue`）も書き、`accept` は環境変数が無くてもこの番号で設計書を選ぶ。
- 停止と受け取りの記録の置き場（停止の台帳）: 状態ファイルは `--state-dir` で選んだ保存先にあり、`store.layout_for` と `state_pr` はその保存先のファイルだけを読む。別の `--state-dir` で同じ PR を起動すると、前の保存先の停止は読まれない。この設計では、停止に関わる記録を、`--state-dir` によらずリポジトリと PR で決まる 1 つの台帳に書く。
  - 置き場: 既定の配置（`store.layout_for(None, <repo>, <main>)`）の、PR のディレクトリ `pr-<元の番号>/` の中の `design-return-ledger.json`。0600 で書く。「元の番号」は、PR を作り直す前の最初の PR の番号である。どのエントリポイントも、既定の配置の番号の対応のファイル（`aliases/pr-<渡された番号>.json`）を直接読んで元の番号を決め、ファイルが無ければ渡された番号を元の番号にする。`store.resolve` は使わない。`resolve` は、対応の先の状態ファイルが同じ配置に無いと対応を捨てるので、明示した保存先でだけ巻き直した PR では、新しい番号を元の番号と取り違えるためである。選んだ保存先の `StateRef.origin_pr` も使わない。
  - 番号の対応の書き方: 番号の対応は `store.record_current` が書き、既定の配置の対応と選んだ保存先の対応は別の値になることがある。別の `--state-dir` で新しい番号から開くと、選んだ保存先の状態は新しい番号を元の番号として始まるためである。`record_current` は次の 2 つを書く。
    - 既定の配置の対応（`aliases/pr-<新しい番号>.json`）: 元の番号には、巻き直す前の番号（`ref.current_pr`）の既定の配置の対応を直接読んで得た番号を書く。対応が無ければ、巻き直す前の番号そのものを書く。選んだ保存先の `ref.origin_pr` は書かない。書くと、保存先を替えて 2 回巻き直したときに台帳の元の番号が途中の PR の番号になり、新しい番号から停止や保留を引き継げないためである。書いた回数は台帳の `current_seq` に 1 を足した値にする。この対応には、選んだ保存先へ書く予定の値（選んだ保存先の状態ファイルのパス・その保存先の元の番号・書いた回数）を欄 `via` に添える。
    - 選んだ保存先の対応: 今のとおり `ref.origin_pr` で書く。
  - 書く順は、既定の配置の対応 → 選んだ保存先の対応 → 状態ファイルの `current_pr` → 台帳の `current_pr` と `current_seq` である。どれも下の「ロック」の 2 つのロックの下で書く。
  - 中断からの続き: 既定の配置の対応を書いた後、選んだ保存先の対応を書く前に中断すると、選んだ保存先には新しい番号の対応が無い。今の `resolve` はこのとき新しい番号を元の番号と見なすので、`open_state` は空の状態を開き、前のラウンドや判定待ちを引き継げない。そこでこの設計では、`store.resolve` は、選んだ保存先に新しい番号の状態ファイルも対応も無いときに、既定の配置の対応の `via` を読む。`via` の状態ファイルのパスが選んだ保存先のものなら、`via` の元の番号の状態ファイルを返す（ロックもこの番号で取る）。`open_state` はロックの下で、選んだ保存先の対応を `via` の値で書き、状態ファイルの `current_pr` を今のとおり書く。台帳の `current_pr` は、その後に台帳のロックの下で台帳を開くときに直す。台帳の `current_seq` が既定の配置の対応の書いた回数より小さければ、台帳の `current_pr` と `current_seq` を対応の値に書き直す。巻き直しの経路はどれも `record_current` を通るので、どの保存先で巻き直しても、既定の配置の対応が欠けることは無い。
  - ロック: 台帳は、既定の配置の、台帳の元の番号のロック（`locks/pr-<元の番号>.lock`。以下、台帳のロック）の下で読み書きする。台帳のロックを起動の間ずっと持つエントリポイントは、`run`（ユニットの経路かによらず、すべての `run`）・`hold`・`state-file --current` の 3 つである。ラウンドのクォータの確保・停止の確定・巻き直しの記録を、保存先の違う起動の間でも直列にするためである。台帳を書くときだけロックを取ると、別の保存先の起動が停止の確定の前にラウンドを始めたり、巻き直しが停止の記録や新しい PR の番号を上書きしたりする。すべての `run` が持つのは、どの `run` も受け取っていない停止を台帳から読む（`pending_stop`）ためである。台帳の無い PR（設計の PR・スプリントの PR）の `run` で増えるのは、このロックを 1 つ取ることだけである。
    - 取り方: 台帳の元の番号は、上の「置き場」のとおり既定の配置の対応のファイルを直接読んで決める。台帳のロックは `store.state_lock` では取らない。`state_lock` は `resolve` で番号を決めるので、明示した保存先でだけ巻き直した PR では、既定の配置に元の番号の状態ファイルが無く、新しい番号のロックを取ってしまうためである。新設の `store.ledger_lock(layout, pr, command)` は、対応を直接読んで元の番号を決めてそのロックを取り、取った後に対応を読み直して、元の番号が変わっていれば取り直す（`state_lock` と同じく 3 回まで）。
    - 取る順はいつも「選んだ保存先のロック（`_open_session` の `state_lock`）→ 台帳のロック」で、逆の順で取る経路は作らない。2 つのロックのパスが同じときは取り直さず、持っているロック（`Held`）を台帳の関数に渡す。`store.state_lock` は、同じプロセスが同じロックを取り直すと `LockMisuse` を返すためである。パスが同じになるのは、既定の保存先で、`state_lock` が台帳の元の番号のロックを取ったときだけである。既定の保存先でも、明示した保存先で巻き直した PR を新しい番号で開いたときは、`state_lock` が新しい番号のロックを取るのでパスが違う。パスが違えば、`ledger_lock` で台帳のロックを別に取る。`_open_session` のロックが持つ番号と台帳の元の番号を比べずに、そのロックを台帳の関数へ渡すことはしない。
    - `state-file --current`: これまで、`cmd_state` は選んだ保存先のロックだけを取って巻き直しを記録していた。この設計では、`_open_session` の後に同じ順で台帳のロックを取り、その下で `record_current` が番号の対応・状態ファイル・台帳の `current_pr` を書く。
    - 同じ PR を別の保存先でレビューする起動は、互いを待つことになる。同じ PR のレビューを並べて得るものは無いので、この待ちは受け入れる。
  - キーの割り当て: 決定 6 の条件の停止の `key` の通し番号は、台帳が割り当てる。台帳は番号を（停止を書いた保存先のパス、止めたラウンド）の組に結んで `serials` に残し、同じ組で打ち直すと同じ番号を返す。別の保存先の停止には新しい番号を割り当てるので、受け取り済みの `key` と混ざらない。止める条件 `boundary` の `key` は、今のとおり検査した HEAD と当たったパスの組のハッシュで作る。
  - 指摘の識別: 指摘の id（`r2-1` など）は保存先ごとのラウンドの番号と連番なので、別の保存先の同じ id や、別の停止の同じ id と区別できない。停止の指摘は、停止の `key` と指摘の id の組で識別する。停止の `findings[].finding_key` は `<停止の key>/<指摘の id>` にし、設計書と Issue のマーカーもこの値で書く。#5304 の `design_gap_key`（`<repo>#<pr>:<指摘の id>`）は停止の指摘の識別には使わない。`hold` は `--stop <key> --finding <id>` で停止の指摘を、`--stop <key>` だけで止める条件 `boundary` の停止を保留にする。`--finding` だけのときは今のとおり今の保存先のジャーナルの指摘で、停止の指摘には使わない。
  - 持つもの: 停止（`stops`。`key` → 停止の全体）、受け取り（`accepted`。`key` → 処置）、停止の指摘の保留（`holds`。`key` → 指摘の id → 保留の記録）、クォータを新しくした回数（`renewals`）、PR の最初のラウンドからの累計（`rounds_total`）、クォータを確保したラウンド（`reserved`。状態ファイルのパスとラウンドの番号の組）、累計の上限（`round_budget`）、キーの通し番号（`serials`）、今の PR の番号（`current_pr`）と巻き直しを書いた回数（`current_seq`）。停止の全体には、止めたときの状態ファイルのパス（`state_path`）を含める。`current_pr` は台帳を作るときに書き、その後は `store.record_current` が巻き直しを記録するときと、上の「中断からの続き」で直すときにだけ書き直す。読み書きのたびに渡された番号で書き直すと、古い番号で打ち直した起動が、閉じた古い PR の番号へ戻してしまうためである。
  - 読む側: `pending_stop`・`accept`・`hold`・`round_pool` は台帳だけを正本として読む。数えた記録（`counted_rounds`）は今の状態ファイルに残す。台帳を読めないときは、停止が無いとは見なさず `DriveStopped`（`precondition`）で止める。
  - 保留の正本: 停止の指摘の保留は、台帳の `holds` を正本にする。保留の記録は、`hold_uid`・保留を打った人（`by`）・対象（停止の `key`・指摘の id・停止のときの PR と HEAD）・進み具合（`state`。`pending` か `recorded`）を持つ。保留の理由（`reason`）は `pending` の間だけ持つ。中断した後に #5304 の保留の行と理由のファイルを書き直すには、`hold_uid` だけでなく理由も必要なためである。
    - `hold` は、保留の記録を `pending` で台帳へ先に書いて確定する。その後、次の 2 つを済ませる。(1) #5304 の保留の行と理由のファイルを `hold_uid` で書く。(2) #5304 の `cmd_hold` の手順で版上げの PR の状態を確かめ、必要なら承認を取り消す。(2) は `hold_stop` だけでなく、`--finding` で指摘を指定した保留にも行う。取り込み済みの PR の認証・認可の変更を指摘単位で保留したときも、承認済みの版上げの PR が、この保留への人の回答なしにマージされないようにするためである。
    - 2 つが済んだら、同じ書き込みで `state` を `recorded` にし、台帳から `reason` を消す。最後に指摘ジャーナルの行へ写す。指摘ジャーナルの行の `hold_uid` は、台帳から写した値として扱う。
    - `recorded` の後の理由は、#5304 の理由のファイルだけを正本にする。台帳には、復旧と照合に必要な項目（`hold_uid`・`by`・対象・`state`）だけを残す。#5304 の `hold-close --restate` が理由のファイルを書き直したときに、同じ `hold_uid` に古い理由が残らないようにするためである。#5304 が回答の後に理由のファイルを消したときに、秘密や利用者のデータを含みうる理由が PR の保持期限まで台帳に残らないようにするためでもある。
    - 途中で中断しても、次の `run` の始めと次の `hold` が続きを進める（`sync_holds`）。`sync_holds` は、`pending` の記録について、保留の行と理由のファイルを台帳の値から書き直し、版上げの PR の確かめ（(2)）からやり直す。どちらも済んでから `recorded` にして理由を消す。台帳にあってジャーナルの行に無い `recorded` の保留は、ジャーナルへ写す。#5304 の保留の行と理由のファイルは `hold_uid` で 1 つに決まり、承認の取り消しも済んでいれば何もしないので、何度やり直しても結果は変わらない。ジャーナルへ写すのは、停止の `state_path` が今の状態ファイルのパスと同じときだけである。指摘の id は保存先ごとの連番なので、別の保存先の同じ id は別の指摘のことがあるためである。
  - 停止の時点の保留の取り込み: `at_a`・`at_b`・`check_boundary` が停止を台帳へ書くとき、停止の指摘のうち、ジャーナルの行が既に `hold_uid` を持つもの（設計書の決定 6 の (2) と、#5304 が保留にした例外）は、その `hold_uid` を同じ書き込みで台帳の `holds` へ取り込む。設計書の決定 8 では、これらの指摘に `hold` を打ち直さず、既存の値を設計書のマーカーへ載せるためである。
  - 片付け: 台帳とロックは既定の配置の PR のディレクトリとロックなので、今の `store.sweep` が、閉じた PR の保持期限を過ぎたときに PR のディレクトリごと消す。ただし今の `sweep` は、PR のディレクトリの状態ファイルから今の PR の番号を読み、無ければ元の番号の PR が閉じたかを照会する。明示した保存先でだけ巻き直した PR では、既定の配置の状態ファイルは巻き直す前の番号のまま残ることがあり、閉じた古い PR を見て台帳を消してしまう。そこで `store._sweep_pr_dir` は、台帳があるディレクトリでは、状態ファイルの有無によらず台帳の `current_pr` の PR が閉じたかを照会する。台帳の `current_pr` は、どの保存先の巻き直しでも `record_current` が書くので、状態ファイルより新しい。開いている PR の台帳は残る。
  - 停止の結果ファイルとは名前も置き場も分ける（下の `outputs_of`）。同じ名前にすると、既定の起動では結果ファイルの書き込みが台帳を置き換え、`stops` と `accepted` が消えるためである。
- `accept`
  - 事後条件: 失敗したら `accepted` を変えない。同じ `key` と処置が記録にあれば `port` を呼ばない。
  - 副作用: GitHub の読み出し、`git fetch`、状態ファイル。
- `check_boundary`
  - 副作用: git の読み出し、状態ファイル。
  - 読むもの: 差分のファイルは比較元と `head` の `git.Git.touched_paths` で、改名と複製では元と先の両方のパスを返す。`git diff --name-only` は改名の先だけを返し、利用先の `diff.renames` の設定で結果も変わる。そのため `--name-status -z --find-renames --find-copies-harder` を明示して打つ（コミット `05e29cdfe` の改名で、`--name-only` が先だけを、`--name-status --find-renames` が両方を返すことを確かめた）。`--find-renames` は複製を見つけない。`--find-copies`（`-C`）も、元のファイルがその差分で変わったときしか複製の元に選ばない。認証や秘密を扱うファイルを変えずにパターンの外へ複製した場合も元のパスを照合するため、変わっていないファイルも元の候補にする `--find-copies-harder` を使う。この差分は、どの層にもパターンがあるときだけ、HEAD が変わったときに 1 回読むので、設定の無いリポジトリでは増えない。
  - 総当たりの上限: git は、類似度を比べる元と先の候補の数が `diff.renameLimit` を超えると、総当たりを省いて警告を出す。省かれると複製の元が照合されず、もっと大きいと改名の検出まで省かれる。終了コードはどちらも 0 である。そこで、上限は利用先の git の設定に任せず、毎回 `-c diff.renameLimit=<値>` で渡す。値の既定は上限の表 `cross-review.boundary-rename-limit`（`count` は 5000）で、プロジェクトは `.ndf/design.json` のキー `boundary_rename_limit`（正の整数。省ける）で上書きできる。上書きの値は分岐点の層の設定だけから読み、PR が変えた値は使わない。仮に PR の側の値を使ったとしても、下げれば警告が出て止まり、上げれば照合する範囲が広がるだけなので、照合を逃れる向きには働かない。
  - 省いたことの見分け方: 警告の文は gettext で翻訳され、既定の git アダプターは利用者のロケールを引き継ぐ。英語の文で照合すると、英語以外のロケールでは見落とす。そこで `touched_paths` の git は環境変数 `LC_ALL=C` を付けて起動し、警告を英語に固定する。そのうえで、標準エラーに `diff.renameLimit` を含む行があるか（設定名は翻訳されない）で判定する。当たれば、終了コードが 0 でも照合を終えていないとして、当たらないとは見なさず `DriveStopped`（`precondition`。終了コード 3）で止める。メッセージには、差分を小さくするか `boundary_rename_limit` を見直すことを書く。
  - 費用の実測（2026-12-07、このリポジトリ。追跡するファイル 3,994 件）: 総当たりの比較は、照合していない元の候補と先の候補の積に比例する。差分の大きさごとに、`--find-renames` だけの場合と、`--find-copies-harder` と上限 5000 を足した場合の時間を測った。

    | 差分（HEAD から） | 変わったファイル | `--find-renames` だけ | `--find-copies-harder`（上限 5000） | 既定の上限（1000）のとき |
    | --- | --- | --- | --- | --- |
    | 5 コミット | 4 件 | 0.00 秒 | 0.40 秒 | 同じ |
    | 30 コミット | 514 件 | 0.05 秒 | 1.04 秒 | 同じ |
    | 150 コミット | 1,905 件 | 0.23 秒 | 2.28 秒 | 1.21 秒で警告。複製の元を変わったファイルに限った |
    | 600 コミット | 4,185 件 | 1.16 秒 | 1.68 秒 | 0.02 秒で警告。改名の検出まで省いた |

    ユニットの PR の差分は実装計画で 400 行前後に分けるので、ふつうは上の 5〜30 コミットの行に当たり、1 回の検査で 0.4〜1 秒ほど増える。この検査は HEAD が変わったときだけ打つので、1 ラウンドで多くても 2 回（時点 C と D）である。上限を超える大きな差分は、時間を延ばして照合し続けず、止めて知らせる。層は `design_check.boundary_layers(分岐点, head)` である。承認済みの設計書は、#5304 の `find_docs` が返す blob から、下の「承認済みの設計書の選び方」で 1 組を選んで読む。
  - 読み直しを減らす: 下の「時点 C・D の費用」のとおり、設定・差分・承認済みの設計書の選び方・本文を使い回す。
  - 承認済みの設計書の選び方: `find_docs` は同じ課題の設計書（`-design.md`）と詳細設計書（`-design-detail.md`）を別々の blob で返す。blob の件数では判定しない。停止の記録と同じ課題の番号で設計書を 1 つ選び、同じ番号の詳細設計書があれば組にする。組を `design_check.touched_of` と `covered_kinds` に渡す。`design_unavailable` になるのは、その番号の設計書が無い・`DOC_CHANGED_BY_PR` で除かれた・読めないとき、`legacy-refactor` の形で詳細設計書が無い・読めないとき、課題の番号が決まらず候補の組が 2 つ以上あるときである。
- `outputs_of`
  - 事後条件: 指摘の本文は `run_log.redact` を通す。結果ファイルは状態の保存先の `design-return-result-pr<今の PR の番号>.json` で、`contracts/worker_paths.write_file(owner_only=True)` で書く。`private=True` はほかの利用者の書き込み権限を外すだけで、置き換える既存のファイルから読み取り権限を引き継ぐので使わない。`owner_only=True` は、置き換えるときも既存の権限をコピーせず 0600 にする。`outputs.py`（`--reviewed-out` の出力先の持ち主の確かめ）は使わない。
- `at_a`
  - 時点 A では、修正担当の結果がまだ無いので、このラウンドで出た決定 6 の (3)（保護の種類か C・P の番号を持つ指摘）と、前のラウンドまでに確定した記録を入力にする。止めるのは `design_gap` と `redline` に当たったときである。前のラウンドに確定した (1)・(2) があり、このラウンドに新しい (3) があれば、上限の 2 ラウンドに達して `design_gap` に当たるので止める。
  - `second`（保護の種類だけで 2 回目に達した）は時点 A では止めない。修正担当を起動し、承認済みの設計の範囲で直す機会を残すためである。`second` は時点 B で判定する。
- `at_b`・`catch_up`
  - `at_b` は、修正担当の結果を取り込んだ後に呼ぶ。修正担当を起動せずにラウンドを終える分岐（振動で終わる・`PreFix.STOP` で上限として終わる）でも、`_judged` が終わり方を返す前に呼ぶ。この分岐では修正担当の結果が無いので、(3) と前のラウンドまでの記録だけで確定する。止める条件のうち `design_gap` と `redline` に当たれば、その終わり方より `design_return` を先に返す（設計書の決定 7 の表の順）。
  - 修正担当を起動しない分岐では、`second` で止めない。`second` は、承認済みの設計の範囲で直せるかを修正担当に試させた後に、設計の判断が必要かを確かめる契機である。修正のクォータが尽きた（`PreFix.STOP`）か振動したために直せなかった指摘で `second` に達しても、それは設計の判断が必要だと確かめたことにならない。止めれば `resolved` が偽の指摘が残り、`no-change` も選べず、設計を変える必要の無い直しにまで設計承認を求めることになる。この分岐では今の終わり方（上限・振動）をそのまま返し、保護の種類だけの続きは数えた記録に残す。続きの数は次の起動に引き継がれ、修正担当を起動したラウンドで上限に達したときに `second` を判定する。
  - `catch_up` は、`_drive_rounds` が計画を作る前に呼ぶ。`_fix_required` は修正の記録を保存してから push するので、push の直後に中断したラウンドは、状態ファイルに修正の記録があっても `counted_rounds` に無い。`_ingest_pending` や `_resend` が回復したラウンドも同じである。`catch_up` はこれらのラウンドを番号の順に `at_b` で確定し、止める条件に当たれば次のラウンドを計画しない。中断を挟んでも挟まなくても、同じ修正結果からは同じ判定になる。
  - `second` で止めた停止では、指摘ごとの `resolved` を時点 B の値で書く。すべての指摘の `resolved` が真なら、受け取りの処置 `no-change` を選べる（「再開の受け取り」）。
- `round_pool`
  - これまで、`rounds_decide.plan` は PR の全履歴から通常ラウンドの上限と予備延長枠の使った数を数えていた。クォータの最後のラウンドで止まると、受け取った後のラウンドにクォータが残らない。この設計では、受け取り済みの停止が 1 つ以上あるとき、再開後のラウンドをラウンドの区分（`rounds_decide.POOL`）`design-return-<受け取り済みの数>` で数える。`--round-pool` が渡されていれば `<渡した区分>+design-return-<数>` にする。`drive._run_pool` はこの関数の値を使う。区分を分けるだけなので、前のラウンドの記録は消さずに残り、再開後のラウンドは既定の通常ラウンドの上限と予備延長枠で回る。
  - 累積の上限: 区分を新しくするたびに通常ラウンドの上限と予備延長枠が戻ると、同じ PR で停止と受け取りを繰り返す限り、レビューの起動に上限が無くなる。区分の名前と保存先ごとのラウンドの履歴だけで数えると、`--state-dir` や `--round-pool` を変えて開き直すたびにクォータが戻る。そこで、PR 全体の数を停止の台帳で数える。新しい区分を作るたびに台帳の `renewals` を 1 増やし、上限の表 `cross-review.design-return-renewals`（`count` は 2）に達したら新しい区分を作らず、最後の区分で数え続ける。あわせて、PR の最初のラウンドからのラウンドを台帳で数え、累計の上限で止める。停止の後のラウンドだけを数えると、最初の停止までに使ったラウンドが PR 全体の上限に入らず、上限を超えて回るためである。今の工程ごとのクォータの判定はそのまま先に効き、台帳の判定は加えて効く。
    - 当てる経路: 台帳の作成はユニットの経路だけで行う。クォータの確保と累計の上限の判定は、ユニットの経路か、PR の台帳が既にあるときに行う。台帳のある PR では、環境変数 `NDF_REVIEW_UNIT` の無い `run` も同じ上限で止まる。環境変数を外して打つだけで上限を逃れられないようにするためである。台帳の無い PR（設計の PR・スプリントの PR）の `run` は、ラウンドを台帳で数えず、累計の上限でも止まらない。
    - 台帳を作る時点: ユニットの経路で、台帳へ最初に書く必要が出た時点に作る。最初のラウンドのクォータの確保か、時点 C の最初の停止のうち、早いほうである。時点 C の検査は最初のラウンドの相手役より前に止まることがあり、このときも停止を台帳へ書かないと、別の保存先から停止を読み直せず、保留や処置をその停止に結び付けられないためである。
    - クォータの確保: ラウンドのクォータは、台帳の `reserved`（状態ファイルのパスとラウンドの番号の組）で 1 ラウンドに 1 回だけ確保する。`_round` を始めるとき、その組が `reserved` にあれば、`rounds_total` を増やさず、累計の上限に達していても続ける。判定待ち（`PENDING_REVIEW`）の同じラウンドを再開するとき（`_rounds_from` が `rd.resumed_slot` で同じラウンドを `_round` へ渡す）と、中断の後に同じラウンドを打ち直すときが、これに当たる。保存済みの相手役の結果を使う判定を、クォータの最後のラウンドで判定待ちになった場合でも続けられるようにするためである。組が無ければ、`rounds_total` が `round_budget` より小さいときだけ組を足して `rounds_total` を 1 増やす。達していれば、区分や保存先によらずラウンドを始めず、今の「クォータを使い切った」停止で止める。
    - `round_budget` は、台帳を作る時点ではなく、最初のラウンドのクォータを確保するときに 1 回だけ、(1 + `renewals` の上限) ×（その起動の `--max-rounds` + 予備延長枠）で決めて台帳に書く。時点 C の停止で作った台帳には、この時点ではまだ `round_budget` が無い。後の起動は引数によらず、書いた値を使う。
    - 上限で止まった後に `--max-rounds` を大きくして打ち直しても、同じ PR の累計のクォータは広がらない。その区分のクォータを使い切れば、今の「クォータを使い切った」停止（`rounds_decide.no_reserve_detail`）で止まる。1 つの PR のレビューのラウンドは、多くても (1 + 2) ×（`--max-rounds` + 予備延長枠）になる。
- `withhold`
  - 事後条件: 一度書いた `withheld` は消さない。公開する側は状態の行だけを読むので、環境変数の無い `cross-review report` の打ち直しでも絞られる。

`drive.py` の呼ぶ場所は次のとおりである。

`_start` は、読み取りと、状態の更新・push を分ける。今の `_start` は同期と状態の読み出しの後に `_ingest_pending`（保留中の修正を状態へ取り込む）と `_resend`（送れなかった修正を push する）を打つ。この設計では、その 2 つの前に `accept` と `pending_stop` を置く。受け取っていない停止があれば、`_ingest_pending` と `_resend` を打たずに、同じ停止を返す。設計を直すまで直しを積み増さないためで、保存済みの修正も受け取りの前には PR へ送らない。受け取りの確かめに必要なのは、同期した作業場所と状態ファイルの読み取りだけなので、この順で足りる。

| 場所 | 呼ぶもの |
| --- | --- |
| `_start` の状態を読んだ後、`_ingest_pending`・`_resend` の前 | `accept`、`pending_stop`。停止があれば `_ingest_pending`・`_resend` を打たず、何も起動せずに `_summary` |
| `_drive_rounds` の計画を作る前 | `catch_up`。止まれば何も起動せず `_summary` |
| `_round` の `_prepare_round` の後 | `check_boundary`（時点 C） |
| `_round` の `_enter_raised` の後 | `withhold` |
| `_round` の相手役が読めたことを確かめた後、`_judged` の前 | `at_a` |
| `_judged` の振動の分岐と `PreFix.STOP` の分岐で、終わり方を返す前 | `withhold`、`at_b`（`second` を判定しない）。`design_gap`・`redline` で止まれば `design_return` を返す |
| `_judged` の `_fix_required` が `None` を返した後（修正が不要なときも通る）、`after_tests` の前 | `withhold`、`at_b` |
| `_summary` | 終わり方が収束・責了・上限・振動なら `check_boundary`（時点 D。最後に push した HEAD）。誤り・読めなかった相手役・テストの失敗は変えない |

時点 C・D の費用: 時点 C・D の検査は、設定・差分・承認済みの設計書の 3 つを読む。承認済みの設計書の選び方には #5304 の `find_docs` を使う。`find_docs` は候補があると分岐点の計算と木の照合で git を 3 回起動し、返すのは本文ではなく blob の ID である。本文を読むにはさらに `git cat-file --batch` を 1 回起動する。そこで、次のものを使い回す。

- 承認済みの設計書の選び方: #5304 の `drive._start` は、同期した HEAD で `find_docs` を 1 回打ち、結果を `run.brief.docs`（パスと blob の ID と、PR が変えたので除いたパス）に置く。`check_boundary` は、`run.brief.docs` を作ったときの比較元と、そのときの差分が含んでいた同じ課題の設計文書のパスの集合を覚えておく。新しい HEAD の検査では、次の両方が成り立つときだけ使い回す。(1) 比較元が同じである。(2) 新しい差分（`touched_paths`）が含む同じ課題の設計文書のパスの集合が、覚えた集合と同じである。設計文書が差分に入った場合も、差分から外れた場合も (2) が崩れるので、`find_docs` を打ち直して選び直す。たとえば、起動時に実装の PR が設計書を変えていて `DOC_CHANGED_BY_PR` で除かれ、その変更を修正担当が取り消したときは、パスが差分から外れるので選び直し、承認済みの設計書として読む。
- 設計書の本文: blob の ID をキーにして実行の中に持ち、同じ ID は読み直さない。差分のどのファイルもパターンに当たらなければ、本文を読まない。
- 設定と差分: 比較元と `head` の組をキーにして持つ。層を先に読み、どの層にもパターンが無ければ差分を読まない。

増える git の起動の回数は次のとおりである。比べた案は、検査のたびに `find_docs` と本文を読み直す案である。

| 場面 | 毎回読み直す案 | この設計 |
| --- | --- | --- |
| 設定の無いリポジトリで、HEAD が変わった検査 | 設定の blob 1 回 | 設定の blob 1 回。差分も設計書も読まない |
| 設定のあるリポジトリで、差分がどのパターンにも当たらない検査 | 設定 1 回・差分 1 回 | 同じ（2 回） |
| 実行の最初の検査で、差分がパターンに当たる | 設定 1 回・差分 1 回・`find_docs` 3 回・本文 1 回の計 6 回 | 設定 1 回・差分 1 回・本文 1 回の計 3 回（`run.brief.docs` を使う） |
| 修正担当の push の後の新しい HEAD で、差分がパターンに当たり、設計文書は変えていない | 6 回 | 2 回（設定と差分。設計書は使い回す） |
| 同上で、差分が含む同じ課題の設計文書のパスが前の検査から変わった（入った・外れた）か、比較元が変わった | 6 回 | 5〜6 回（`find_docs` を打ち直す。PR が変えた設計書は承認済みとして返らないので本文を読まず、外れて承認済みに戻った設計書は blob の ID が読んだものと同じなら読み直さない） |
| 前の検査と同じ HEAD（修正担当が push しなかったラウンドの時点 C、最後の C と同じ HEAD の時点 D） | 検査ごとに上の回数 | 0 回 |

`Prepared.files`（`_prepare_round` が読んだ差分のファイル）は改名の元のパスを持たないので、照合には使えない。改名と複製を含む差分は `touched_paths` で、HEAD が変わったときだけ 1 回読む。

`Outcome` に欄 `design_return` を足し、`cli._emit_verdict` はどの終わり方でも `outputs.design_return` と `outputs.design_return_ref` を載せる。結果 JSON の `outputs.design_return` は `key` と `stop` だけを持ち、指摘の本文・`design_decision`・`design_missing`・`hold` の理由を持たない。停止の全体（設計書の「入出力のコントラクト」の表）は、`outputs.design_return_ref` が指す 0600 の結果ファイルだけに置く。実装のプランの実行（`core/plan/runner.py`）は、止まったときも子の `outputs` を `outputs.json` に保存し、その書き込み（`core/plan/files.py`）は通常の umask に従うので、ほかの利用者が読めることがある。そのため、プランへ渡る値には本文を入れない。conductor は本文が必要なとき、`ref` のファイルを読む。

結果 JSON のほかの欄も同じに扱う。プランは子の `outputs` の全体を保存するので、`outputs.design_return` だけを絞っても、ほかの欄の本文が `outputs.json` に残るためである。

- #5304 の `outputs.design_gaps`: これまでは、`design_gaps_of` が指摘の本文・`design_decision`・`design_missing` を載せていた。この設計では、`cli._emit_verdict` が結果 JSON に載せる前に、各項目を `key`・`id`・`pr`・`head` と参照（`ref`）だけにする。外した値は、同じ 0600 の結果ファイル（`design-return-result-pr<今の PR の番号>.json`）の欄 `design_gaps` に置く。ユニットの経路で止まったかによらず、この形にする。conductor は振り分けに本文が必要なとき、`ref` のファイルを読む。
- `outputs.gaps`: これまで、`finish_decide` は欠けの本文を `_gap_text(f)` で作り、未解決の重い指摘（`_finding_gaps`）と、`--stop-on-hold` の経路で人の判断を待つ指摘（`_held_gaps`）の両方で `reason` に入れていた。これまでは `cli._emit_verdict` がその理由を `outputs.gaps` に渡していた。保護対象の指摘が上限で残った場合や `--stop-on-hold` で止まった場合にも、結果 JSON に本文が載っていた。この設計では、伏せる処理を、両方の経路が通る `_gap_text` の 1 か所に置く。終わり方の判定に渡す `finish_decide.Finding` に、公開を絞る判定（下の「保留と公開の範囲」の `mvv_decide.restricted` の 5 つの条件）に必要な欄（`withheld`・`withheld_ref`・`defer`・`origin`・`by`・保護の種類・MVV 判定が付けた C・P の番号）を足し、指摘の行から `Finding` を作る所（`FindingJournal.findings`。`drive._summary` が呼ぶ）で行の値を写す。`_gap_text` は `mvv_decide.restricted` が真なら、固定の文と指摘の id を返す。本文は状態ファイルと結果ファイルにだけ残る。条件を `mvv_decide.restricted` に置くのは、`public_row` と `_gap_text` が同じ判定を使うためで、`report_decide` は既に `finish_decide` を読むので、`finish_decide` から `report_decide` を読むと循環するためでもある。
- 結果 JSON の `decisions`: これまで、`--findings` で受け渡された指摘を直したか見送ったかを、`_handed_decision` が `decisions[]` に載せていた。見送りでは修正担当の理由（`Finding.reason`）を `decision` に、受け渡し元の本文（`Handed.text`）を `basis` に入れ、`cli._emit_verdict` がそのまま結果 JSON に出していた。この設計では、`_handed_decision` も、対応する指摘（`found`）に `mvv_decide.restricted` が真なら、`decision` を「足すべき内容 <id> を直した／見送った」の固定の文に、`basis` を指摘の id にする。修正担当の理由と受け渡し元の本文は状態ファイルにだけ残す。`_gap_text` と同じ判定を使い、受け渡しの指摘を見送ったときに、`decisions` から本文と理由が出ないようにするためである。修正担当が記録した受け渡しの行（`FindingJournal.apply_fix` が作る `by` が `BY_HANDED` の行）は保護の種類を持たないが、`restricted` の 4 つ目の条件で真になるので、利用者の変更要求も伏せる。PR の記録のコメントとスレッドも、同じ行を `public_row` に通すので本文と理由が出ない。受け渡しの指摘のうち、扱わなかった件の欠け（`GAP_UNHANDLED`）は、対応する指摘の行が無く公開を絞る判定ができない。この設計では、判定できない行は公開を絞る側に倒し、`reason` を「レビューで直したとも見送ったとも決めていない: <id>」の固定の文と指摘の id だけにする。受け渡し元の本文（`Handed.text`）は結果 JSON に載せない。この欠けは `_gap_text` を通らず `_handed` が作り、`cli._emit_verdict` が `outputs.gaps` に載せるので、`_handed` の側で伏せる。受け渡し元の本文は、呼び出し元が `--findings` に渡したファイルに残る。
- 結果 JSON の指摘の id: これまで、結果 JSON の次の欄は、指摘の内部の id をそのまま出していた。`_gap_text` が作る文、`_open_gap`・`_held_gaps`・見送った理由の無い指摘の `_finding_gaps` が作る欠けの `name` と `reason`、`_handed_decision` の `decision`、`cli._report` の `items[].id`、`cli._with_leftovers` が呼ぶ `leftover_decide.decisions` である。公開を絞る行の id は、旧版のスレッドから引き継いだ行なら `t<コメントの id>` なので、PR のどのスレッドとどの位置に当たるかが分かる。この設計では、公開用の識別子を返す関数 `mvv_decide.public_id(row, redlines) -> str` を新設し、上の欄はすべてこの関数を通す。公開を絞らない行には内部の id を返し、公開を絞る行には `withheld_ref` を返す。`withheld_ref` がまだ無い行には固定の値 `withheld` を返し、内部の id で代えない。欄そのものを省かないのは、共通の `result.schema.json` で欠けの `name` が必須だからである。`run` は結果を作る前に参照を発行する（下の「公開の制限の準備」）ので、固定の値になるのは参照を状態ファイルに書けなかったときだけである。`hold --finding` は、`withheld_ref` と `withheld_aliases` のどちらにある値も受け、状態ファイルでその値を持つ行を保留にする。本文を戻して行をまとめた後も、前の結果に出た参照で同じ指摘を保留できるようにするためである。

引数は次の 2 つを足す。`run` の `--accept-design-return <key>=<処置>`（繰り返し可）と、`hold` の `--stop <key>`（省ける。`--finding <id>` と組で渡すと停止の指摘、`--stop` だけなら止める条件 `boundary` の停止）である。`--finding` も `--stop` も無い `hold` は断る。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `accept` | `key` の停止が無い・同じ `key` に別の処置・条件を満たさない | 渡し間違い・手順の抜け | `accept` と `verify` | `DriveStopped`（`invalid`） | 終了コード 2 | 状態を変えない。条件を満たして打ち直す |
| `accept` | 読めない | GitHub・git | `verify` | `DriveStopped`（`transient` か `precondition`）。`Refused.retry_after` を `DriveStopped.retry_after` へ写す | `transient` は終了コード 75、`precondition` は 3（`contracts/facts/exit-codes.json`）。結果 JSON の `cause.retry_after` に待ち秒 | 同上 |
| `check_boundary` | 設定が壊れている | JSON・スキーマ | `boundary_layers` | `DriveStopped`（`config_broken`） | 終了コード 2 | 設定を直して再実行 |
| `check_boundary` | 承認済みの設計書を 1 組に選べない（上の「承認済みの設計書の選び方」） | — | `find_docs` の `skipped` と、課題の番号で選んだ組 | `listed=None`（`design_unavailable`）。差分がパスに当たらなければ止めない | 停止の `paths[].why` | — |
| `check_boundary` | 差分を読めない | git | `changed_files` | `DriveStopped`（`precondition`）。当たらないとは見なさない | 終了コード 3 | 再実行できる |
| `outputs_of` | 結果ファイルを書けない | 権限・容量 | `write_file` | `DriveStopped`（`precondition`）。停止の記録は状態に残る | 終了コード 3 | 打ち直すと同じ停止を返し、書き直す |
| `hold_stop` | `key` が無いか `boundary` でない | 渡し間違い | 関数の中 | `invalid` | 終了コード 2 | 何も書かない |

待ち秒を結果まで運ぶため、今は `kind` と本文しか持たない `DriveStopped` に省ける欄 `retry_after`（秒。`None` なら載せない）を足す。`cli._drive_or_stop` の `DriveStopped` の分岐は、値があれば `_stop(exc.kind, str(exc), retry_after=exc.retry_after)` で結果 JSON の `cause.retry_after` に載せる。ユニットの経路では、`units_invoke._unit_stop_of` が今のとおりこの値を `UnitsStopped.retry_after` へ写す。

`hold_stop` から後（保留の行の書き込み・途中で止まったときの続き・版上げの PR の承認の取り消し）は、#5304 の `cmd_hold` の手順をそのまま使う。指摘の行の代わりに、停止の台帳のその停止の欄 `stop_hold_uid` へ保留の `hold_uid` を結ぶ。進み具合（`pending`・`recorded`）と、`recorded` にするときに理由を台帳から消すことは、「停止の台帳」の「保留の正本」と同じにする。打ち直しは同じ `hold_uid` を返す。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ PR の `run`・`hold`・`state-file --current`（保存先が違う起動を含む） | 状態ファイル、停止と受け取りの台帳、番号の対応 | 選んだ保存先のロックと、台帳のロック（既定の配置の、台帳の元の番号のロック）。3 つのエントリポイントはどれも起動の間両方を持ち、取る順は選んだ保存先 → 台帳。パスが違えば台帳のロックは `ledger_lock` で別に取る。台帳と番号の対応は台帳のロックの下で読み書きする | 数えた記録は番号ごとに 1 回。停止は `key` ごとに 1 回で、打ち直しは同じ結果 |
| ユニットごとの `run` | 無し（状態は PR ごと） | — | — |
| 中断の後の打ち直し | `counted_rounds`・`stops` | 同上 | 時点 A の仮の判定は、止める条件に当たらなければ何も書かないので、やり直すと同じ結果。修正を記録した後に中断したラウンドは、次の起動の `catch_up` が B で確定する |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `at_a`・`at_b`・`check_boundary` | 止めた条件と `key`、数えたラウンド | 過程（`run.note`） | 指摘の本文 |
| `outputs_of` | 結果 JSON には `key` と `stop` と `ref`。停止の全体は 0600 の結果ファイル | 手元の結果 JSON（プランの `outputs.json` にも写る）と 0600 の結果ファイル | 結果 JSON とプランの `outputs.json` には指摘の本文を書かない。PR のコメントにも書かない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `pending_stop`・`accept`・`at_a`・`at_b`・`catch_up`・`withhold` | `store.write_object`・`store.list_of`、`drive._save` | `drive.py` を読んだ | 保存に使う |
| `round_pool` | `rounds_decide.POOL`・`in_pool`、`drive._run_pool` | `rounds_decide.py` を読んだ | 区分の仕組みを使い、クォータの数え方は変えない |
| `check_boundary` | `fix_brief.find_docs`（#5304）、`drive._merge_base`、`git.Git.changed_files`・`blobs`、`Prepared.files` | 同上 | `blobs` は使う。`changed_files` と `Prepared.files` は `--name-only` で改名と複製の元を返さないので使わず、`touched_paths` を足す |
| `outputs_of` | `contracts/worker_paths.write_file`、`run_log.redact`、`report_decide.design_gap_key`（#5304） | `worker_paths.py` と `units_invoke._write_unit_file` を読んだ | `owner_only=True` で使う |
| `hold_stop` | `cmd_hold`（#5304） | #5304 の関数の仕様 | 手順を共有し、対象の組み立てだけを足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `accept` | 条件を満たすと記録する。停止の時点で既に `hold_uid` を持っていた指摘（`hold` を打ち直していない）を含む停止を、その保留をマーカーに載せた設計の PR の承認で受け取れる | 受け取り済みは `port` を呼ばない | 異常系の `accept` の 2 行で状態が変わらない。待ち秒つきの読めない失敗で、`cross-review run` のエントリポイントの結果 JSON に `cause.retry_after` が載る |
| `pending_stop` | 同じ停止を返す | 受け取り後は `None`。`NDF_REVIEW_UNIT` の無い起動でも、記録された停止を返す。止めたときと別の `--state-dir` で起動しても、台帳の停止を返す | 台帳が読めないと `precondition` |
| 停止の台帳 | 止めたときと別の `--state-dir` の起動でも、停止・受け取り・保留を読む。既定の起動で結果ファイルを書いても台帳が残る | 同じ保存先と同じラウンドの打ち直しは同じ `key`。別の保存先で新しく止まると別の `key` になり、受け取り済みの `key` と混ざらない。`--state-dir` や `--round-pool` を変えて開き直しても、`renewals` と `rounds_total` の上限で止まる。閉じた PR の保持期限を過ぎると `store.sweep` が台帳ごと消す。明示した保存先でだけ巻き直し、元の PR が閉じても、台帳の `current_pr` が開いていれば消さない。既定の保存先の `run` と `hold` は持っているロックを渡し、`LockMisuse` にならない。明示した保存先で巻き直した PR を、別の `--state-dir` から新しい番号で起動しても、同じ台帳を開く。別の保存先の同じ指摘の id（`r2-1`）は、停止の `key` との組で区別される。`hold` が台帳へ書いた後、ジャーナルへ写す前に中断しても、次の `run` の始めに写し直す。上限で止まった後に `--max-rounds` を大きくして打ち直しても、`round_budget` は変わらない。巻き直しで既定の配置の対応を書いた直後に中断しても、選んだ保存先を新しい番号で開くと、前のラウンドと判定待ちの結果を引き継ぐ。保存先を替えて 2 回巻き直しても、2 回目の新しい番号から同じ台帳の停止と保留を読み、受け取っていない停止があればラウンドを始めない。`state-file --current` は台帳のロックを持って巻き直しを記録し、別の保存先の `run` が台帳のロックを持つ間は待つ。明示した保存先でだけ元の番号の状態ファイルがある PR を既定の保存先から新しい番号で開くと、台帳の元の番号のロックを別に取る。別の保存先から、最初のラウンドの前に時点 C で止まった停止を読み直し、保留にでき、受け取れる。累計の上限のクォータの最後のラウンドで判定待ちになったラウンドは、保存済みの相手役の結果で判定を続け、`rounds_total` が増えない。その後の新しいラウンドは上限で止まる。台帳の無い PR の `run` は台帳を作らず、累計の上限で止まらない。台帳のある PR では、`NDF_REVIEW_UNIT` の無い `run` も累計の上限で止まる | 台帳が読めないと `precondition` |
| `_start` の順 | 受け取っていない停止があると、保留中の修正の結果ファイルを取り込まず、送れなかった修正を push しない | 受け取った後の起動では今のとおり取り込んで送る | — |
| `check_boundary` | 時点 C・D で止まる | 設定なしでは何もしない。改名でパターンの外へ移したファイルの元のパスが当たる（`diff.renames` を偽にした設定でも同じ）。元のファイルを変えずにパターンの外へ複製したときも、元のパスが当たる。git が総当たりを省いた警告を出すと、終了コードが 0 でも、当たらないとは見なさず `precondition` で止まる。git の起動に `LC_ALL=C` が付き、利用者の環境に英語以外の `LANG` があっても警告を見分ける（git の起動を差し替え、環境変数と標準エラーを確かめる。子のプロセスは起動しない）。`.ndf/design.json` の `boundary_rename_limit` が `-c diff.renameLimit` に渡る同じ比較元と HEAD では git を読み直さない。起動時に PR が変えて除かれた設計書の変更を修正担当が取り消すと、選び直して承認済みの設計書として読み、`design_unavailable` にしない。git の起動の回数を数え、上の費用の表の場面ごとの回数（実行の最初の当たる検査で 3 回、設計文書を変えない push の後で 2 回など）になる。設計書と詳細設計書の 2 つの blob がある課題で 1 組に選び、`design_unavailable` にしない | 壊れた設定・差分が読めない |
| `at_a`・`at_b` | 設計書のテスト設計「10・I4」「10・I4（確定）」 | 同じ番号の処理し直し。前のラウンドの `design_gap` と今のラウンドの新しい (3) で時点 A が止まる。保護の種類だけの 2 回目は時点 A で止まらず、修正担当を起動した後の時点 B で `second` になる。振動と `PreFix.STOP` の分岐でも B を確定し、`design_gap`・`redline` なら `design_return` を先に返す。同じ分岐で保護の種類だけの続きが 2 回目に達しても `second` で止めず、今の上限・振動の終わり方を返す | — |
| `catch_up` | 修正を記録して push した直後に中断したラウンドを、次の起動で B として確定する | `_ingest_pending`・`_resend` で回復したラウンドも確定する。中断を挟まない起動と同じ判定になる | — |
| `round_pool` | 受け取りの後のラウンドが新しい区分で数えられ、クォータの最後のラウンドで止まった PR でも既定のクォータでレビューできる | 受け取り前は今の区分のまま。前のラウンドの記録は残る。3 つ目の受け取りの後は新しい区分を作らず、クォータを使い切ると今の「クォータを使い切った」停止で止まる | — |
| `withhold` | 該当の行に書く | 下げられた指摘にも書く。環境変数 `NDF_REVIEW_UNIT` を渡さずに、停止の台帳があるユニットの PR を再開すると、受け取った後の最初のラウンドの保護の種類を持つ新しい指摘にも書き、PR のコメントとスレッドに本文が出ない。台帳の無い設計の PR で、保護の種類だけを持つ指摘にも最初のラウンドで書き、記録のコメントの表・スレッド・コメント末尾の埋め込み一覧のどれにも本文が載らない | 保護の種類も実在の番号も持たない行には書かない |
| `outputs_of`・`_emit_verdict`・`_finding_gaps`・`_held_gaps`・`_gap_text` | 結果ファイルの欄がそろい 0600。結果 JSON の全体（`outputs.design_return`・`outputs.design_gaps`・`outputs.gaps` を含む）とプランの `outputs.json` に、公開を絞る指摘の本文・`design_decision`・`design_missing` が含まれない。停止の指摘に重なる `defer=design_gap` の指摘、停止の前に上限で未解決のまま残った保護の種類の指摘、`--stop-on-hold` で止まった保留の指摘で確かめる。`--findings` で受け渡された保護の種類の指摘を見送ったときも、結果 JSON の `decisions` に受け渡し元の本文と修正担当の理由が含まれない。受け渡した指摘を修正担当が扱わなかったとき（`GAP_UNHANDLED`）も、`outputs.gaps` の `reason` に受け渡し元の本文が含まれず、固定の文と指摘の id だけになる | `boundary` で `rounds` が空。0644 の既存のファイルを置き換えても 0600 になる | 書けない |
| `hold_stop` | 停止に `hold_uid` を結ぶ | 打ち直しで同じ値 | `boundary` でない `key` |
| `_finish` | `stopped`（`design_return`） | `stop_on_hold` と同時でも `design_return` | 今の止まりが先 |

## 再開の受け取り

満たす決定: 決定 7、受け入れ条件 10

分け方の理由: 条件の確かめは `AcceptPort`（読み出しのインターフェース）だけを通して外を読み、テストは通信せずに差し替える。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `parse` | `domains/crossreview/design_return_accept.py` | 新設 | `parse(values: Sequence[str]) -> dict[str, Action]` | `<key>=pr:<番号>`・`<key>=filed:<番号>,...`・`<key>=no-change` を読む |
| `verify` | 同上 | 新設 | `verify(stop: Mapping[str, Any], action: Action, holds_of: Mapping[str, str], port: AcceptPort) -> None` | 決定 7 の表の条件。満たさなければ `Refused(kind, detail, retry_after)` |
| `pull_body` | `adapters/github_queue.py` | 新設 | `pull_body(hub, number: int) -> Mapping[str, Any]` | PR 本体の REST の応答。`merged`・`merge_commit_sha`・`head.sha`・`base.ref`・`base.sha`・`changed_files` を必ず持つことを確かめ、欠ければ `GitHubError` |
| `merged_files` | 同上 | 新設 | `merged_files(hub, number: int, pull: Mapping[str, Any]) -> Optional[frozenset[str]]` | 変えたファイル。取得した累計が PR 本体の `changed_files` に達したら読み終える。短いページで終わって件数が合わなければ 1 回だけ読み直し、なお違えば `None` |
| `issue_marks` | `adapters/github_pulls.py` | 新設 | `issue_marks(hub, numbers: Sequence[int]) -> dict[int, Optional[tuple[frozenset[str], str]]]` | 番号ごとのラベルと本文。無い番号は `None`、本文が null なら空文字 |
| `answered_holds_on` | `progress/gate/answering.py` | 新設 | `answered_holds_on(st: store.Store, repo: str, pr: int, head: str) -> frozenset[str]` | その PR のその head への設計承認ゲートで、今も有効な `approved` の回答が持つ `holds` |
| `effective_answer` | 同上 | 新設 | `effective_answer(rows: Sequence[model.Event], held: model.Event) -> bool` | 回答が今も有効か。`_ensure_trail` の除外の条件をここへ移し、`_ensure_trail` もこれを呼ぶ |

- `answered_holds_on` は、回答のイベントの payload の `seen` の `repo`・`pr`・`head`（`asking.Target.as_dict` が書く）で選ぶ。`seen` に `pr` か `head` の無いイベントは選ばない。
- 選んだ回答のうち、`effective_answer` が真のものだけから `holds` を取る。これまで、`answering._ensure_trail` は、承認の境界（`approval_decide.approval_boundary`。承認の取り消し）より前の回答、同じ承認ゲートへの後の回答がある回答、後に却下か変更要求が投稿された承認を、有効な承認として扱わなかった。この設計では、この 3 つの条件を `effective_answer` の 1 か所に置き、`_ensure_trail` と `answered_holds_on` の両方が呼ぶ。同じ PR・head への過去の承認でも、取り消された後は再開の根拠にしないためである。
- `AcceptPort` は `pull_body`・`merged_files`・`is_merged_into(sha, head)`（手元に無ければ `fetch` を 1 回）・`pr_origin(number, base_sha, head_sha)`・`design_marks(shas, paths)`・`issue_marks`・`answered_holds`・`uncovered_now(paths)` を持つ。`answered_holds` は `cli` が `answered_holds_on` を渡す。`uncovered_now` は `check_boundary` と同じ判定を今の承認済みの設計書で行う。
- `pr_origin(number, base_sha, head_sha)` は、PR 自身の差分の起点（`base.sha` と `head.sha` の分岐点）を返す。`number` は設計の PR の番号（処置の `pr:` の値）である。手元の git で求め、`AcceptPort` の実装（`cli` が組む git の読み出し）に置く。`head.sha` が手元に無ければ `git fetch <remote> pull/<number>/head` を 1 回打つ。番号を引数で渡すのは、fetch の git ref を組むのに必要で、レビューしている PR の番号と取り違えないためである。fetch が通信で失敗すれば `Refused(transient)`、取得した後も分岐点を求められなければ `Refused(precondition)` を上げ、`None` を返して判定を進めない。
- 設計書の保留のマーカーは #5304 の `<!-- ndf-design-gap-hold: <hold_uid> -->` を、#5304 が読む関数で読む。`finding_key` のマーカーも #5304 の形で読む。
- `design_marks(shas, paths)` は、コミットの並び `shas` の設計書の blob から、コミットごとに保留のマーカーと `finding_key` のマーカーの集合を返す。blob はまとめて `git cat-file --batch` の 1 回で読む。`pr:` では、マージのコミット（`merge_commit_sha`）でマーカーが今も残っているかを見る。止める条件が `boundary` でない停止では、加えて PR の起点（`pr_origin` の値）と PR の head（`head.sha`）で、その PR がマーカーを足したかを見る。止める条件 `boundary` の停止は指摘を持たず、新しいマーカーを確かめないので、マージのコミットだけを読み、`pr_origin` も呼ばない。
- `pr:` で比べる相手を、PR を適用する前のコミットにしない。適用前のコミットはマージの方式で変わり、リベースマージでは PR のコミット数だけさかのぼる必要がある（`github_queue.pre_merge_commit`）。方式が分からず複数コミットなら特定できない。PR 自身の起点と head で比べれば、方式によらず同じ結果になる。
- `holds_of` は、停止の指摘の id から今の保留の `hold_uid` を引く対応表である。`accept` は、受け取りの時点で停止の台帳の `holds` からこの対応表を作り、`verify` へ渡す。台帳の `holds` には、停止の時点で既にあった保留（上の「停止の時点の保留の取り込み」）と、停止の後の `hold --stop <key> --finding <id>` で書いた保留の両方が入る。`verify` は指摘の `hold_uid` を停止の辞書から読まない。止める条件 `boundary` の停止は、今のとおり停止の記録の `stop_hold_uid` を読む。

### 分岐の条件と結果

`verify` は上から順に確かめ、最初に外れた条件で止める。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `verify` | `pr`: 未マージ | `invalid`（ファイルは読まない） |
| `verify` | `pr`: `base.ref` がユニットのマージ先でない、または `merge_commit_sha` が HEAD の祖先でない | `invalid` |
| `verify` | `pr`: 課題の設計書を変えていない | `invalid` |
| `verify` | `pr`（`boundary` 以外の停止）: 停止のどれかの指摘の `finding_key` のマーカーが、マージのコミットの設計書に無い | `invalid` |
| `verify` | `pr`（`boundary` 以外の停止）: 停止のどれかの指摘の `finding_key` のマーカーが、PR の起点の設計書に既にあるか、PR の head の設計書に無い（その PR 自身の差分で足していない） | `invalid` |
| `verify` | `pr`: 対象の `hold_uid`（`holds_of` か `stop_hold_uid`）が無い・マーカーに無い・回答に無い。対象は、`safety` が真で `resolved` が偽の指摘と、`boundary` で `safety` が真のパスがあるときの停止である | `invalid` |
| `verify` | `pr`・`boundary`: `uncovered_now` が空でない | `invalid` |
| `verify` | `filed`: 停止が `design_gap` でない、`safety` の指摘がある、渡した番号の Issue が無い、ラベル `design-gap` が無い、マーカーの無い `finding_key` がある | `invalid` |
| `verify` | `no-change`: 停止が `second` でない、または `resolved` が偽の指摘がある | `invalid`（外部は読まない） |

- `pr:` のマーカーの確かめは、その PR が今回の停止のために設計書へ追記した設計の PR であることを確かめるためである。停止の `finding_key` は停止の `key` を含むので、停止ごとに新しい値になり、停止より前の設計書には無い。そのため、すべての指摘のマーカーを渡した PR 自身の差分（PR の起点から head まで）で足したことを求める。設計書の決定 8 で conductor が既存の記録（同じ不足を書いた設計書の記録やラベル `design-gap` の Issue）を引き継ぐときも、設計の PR の追記に、その記録への参照と今回の停止のマーカーを書く。マージ先の履歴で比べると、停止の後に別の PR がマーカーを足し、その後に同じ設計書に触れただけの PR を渡しても通ってしまうためである。
- 1 つの `key` には 1 つの処置だけを渡す（`parse` が 2 つ目を断る）。処置を混ぜない。`pr:` の停止で、振り分けにより別の Issue へ起票した指摘や後のスプリントへ回す指摘があっても、conductor は設計の PR の追記に、その指摘の参照と `finding_key` のマーカーを書く。そのため、`pr:` ではすべての指摘をその PR のマーカーで照合できる。
- `no-change` は、保護の種類だけの続きで止めた停止（`second`）で、すべての指摘を修正担当が承認済みの設計の範囲で直したときの処置である。conductor は設計書と指摘を読み、設計の変更も人の承認も不要と判断したときだけ渡す。必要だと判断したときは、設計の PR を作って `pr:` で再開する。`resolved` が偽の指摘があれば、`safety` が真の指摘を人に問わずに通すことになるので受けない（設計書の決定 8 の「承認を省かない」）。

`finding_key` は #5304 のマーカーの形の全体で一致させる。素の部分一致では `r1-1` が `r1-10` に当たるためである。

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
| `pull_body`・`merged_files` | `github_queue.pull_files`・`_read_file_rows`・`_old_and_new_paths`、`GitHub.pull` | 同上 | 行の形の確かめと `_old_and_new_paths` は使う。`_read_file_rows` は短いページに出会うまで読むので、100 件ちょうどで空の第 2 ページを読む。総件数で読み終える引数（`total`）を足して使う。`pull_files` は本体を 2 回読み、`Pull` は `changed_files` を持たない |
| `issue_marks` | `GitHub.nodes` | `github.py` を読んだ | 使う |
| `answered_holds_on` | `answered_holds`（#5304） | #5304 の関数の仕様 | イベントを巡る部分を共有し、選ぶ条件を足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `parse` | 3 つの形 | 番号が複数 | 形の違い・処置の食い違い |
| `verify` | 条件を満たす | 分岐の表の行ごと。課題の設計書に触れた過去のマージ済みの PR を渡すと断る。停止の後に別の PR がマーカーを足し、その後に同じ設計書に触れただけの PR を渡すと断る。既存の記録を引き継いだ指摘（追記に参照と今回のマーカーを書いた指摘）と新しく追記した指摘が混ざる停止を、新しい設計の PR で通す。止める条件 `boundary` の停止ではマージのコミットだけを読み、`pr_origin` を呼ばない。`head.sha` が手元に無いときだけ fetch を 1 回打つ。fetch が失敗すると `transient`、分岐点を求められないと `precondition` になる。最初のコミットでマーカーを足し、後のコミットで別の修正をした設計の PR を、マージ・スカッシュ・リベースのどの方式でマージしても通す。停止の後に `hold --finding` で保留にし、その保留を人が承認した指摘は、停止の辞書の `hold_uid` が空でも通る | 異常系の行ごと（設計書の「10・I4（受け取りの読み出し）」） |
| `pull_body`・`merged_files` | REST 2 回 | 変えたファイルが 100 件ちょうどで REST 2 回（空の第 2 ページを読まない）・101 件で 3 回（ファイルは 2 ページ）・件数の不一致で 1 回多い | 形の違う応答 |
| `issue_marks` | 1 回で読む | 本文が null・無い番号 | 形の違う応答 |
| `answered_holds_on`・`effective_answer` | その PR と head の回答の保留 | 別の PR・別の head・`seen` に欄が無い。同じ head の承認を取り消した後は、その回答の保留を返さない。同じゲートへ後の回答があれば、前の回答の保留を返さない | — |

## 保留と公開の範囲

満たす決定: 決定 8、受け入れ条件 12・13

分け方の理由: 公開を絞るかは、共有の判定 `mvv_decide.restricted(row, redlines)` の 1 か所で決め、ほかの文書と関数はこの判定を参照する。真になるのは、次の 5 つの条件のどれか 1 つを満たす行である。(1) 状態の行に `withheld` がある。(2) `defer` が `design_gap`。(3) 出所が `GAP_ORIGINS`。(4) 受け渡しの行（`by` が `BY_HANDED`）。(5) 保護の種類か、`redlines` にある C・P の番号を持つ（`withhold` が `withheld` を書く条件と同じ）。(4) を含めるのは、`--findings` で受け渡す指摘に、設計承認ゲートで利用者が出した変更要求（`plan_runs.write_findings` が id `change-request` で書く）が含まれ、本文を公開してよいかを機械で判定できないためである。読み手役の AI の指摘も同じ経路で受け渡されるので、区別せずに伏せる。(5) を公開の直前にも判定するのは、`withheld` が書かれる前の版で記録した行が状態ファイルに残るためである。`cross-review report` はラウンドを回さずに状態ファイルを読んで公開するので、`withheld` だけで判定すると、旧版の行を `report` で公開し直したときに本文が出る。公開用の値を作る処理は `report_decide.public_row` の 1 つにし、記録のコメントの表と末尾の埋め込み一覧はどちらもこれを通す。起票の候補（`leftover.candidates`）とスレッドの計画（`threads.plan`）も同じ判定で伏せる行を外す。保留の出所の集合は `mvv_decide.GAP_ORIGINS` の 1 か所に置く。

これまで、記録のコメント（`report_decide.comment`）は、表のほかに、末尾の HTML コメント（`open_block`）へ未解決の指摘の一覧を埋めていた。一覧の項目（`_open_item`）は指摘の `text` をそのまま写す。HTML コメントは画面に出ないが、PR のコメントを API で取得できる読者には本文が見える。表とスレッドだけを絞ると、この経路から本文が出る。#5304 の詳細設計もこの経路を変えていない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `hold` | `domains/crossreview/journal.py` | 変更 | `FindingJournal.hold(fid, reason, by, returned: AbstractSet[str] = frozenset())` | `design_gap` でなくても `returned`（停止の指摘の id）なら保留へ移し、出所を `design_return` にする。`cmd_hold` は `--stop <key> --finding <id>` を受け（`--finding` には `withheld_ref` と `withheld_aliases` の値も渡せる。上の「結果 JSON の指摘の id」）、台帳のその停止の指摘で `returned` を作る（結果 JSON の `outputs.design_return` からは作らない）。保留は台帳の `holds` へ先に書いて確定し、その後に今の保存先のジャーナルへ写す。写すのは、停止の `state_path` が今の状態ファイルのパスと同じときだけである。違う（別の `--state-dir` で止まった）ときは、同じ id の行が今の保存先にあってもジャーナルを変えず、台帳の停止の指摘から保留の行と `holds` を書く。id は保存先ごとの連番なので、同じ id でも別の指摘のことがあるためである |
| `public_row` | `domains/crossreview/report_decide.py` | 新設 | `public_row(f: Mapping[str, Any], redlines: AbstractSet[str]) -> Mapping[str, Any]` | `mvv_decide.restricted` が真の行なら、公開してよい項目の許可リスト（`PUBLIC_KEYS`）にある項目だけを残し、#5304 の公開用の内容（固定の文と `public_decision` の値）を足した行を返す。許可リストは `withheld_ref`・`by`・`severity`・`round`・`outcome`・`MARKS`・許可した値の保護の種類・対象のリポジトリの Issue の URL である。指摘の id は入れず、公開用の識別子として `withheld_ref` を出す。`--findings` で受け渡した行の id は呼び出し元が付けた任意の文字列で、非公開の値を含みうるためである。`withheld_ref` がまだ無い行は、識別子を出さずに固定の文だけを出し、id で代えない。`text`・`design_missing`・修正担当の `reason`・`hold` の理由と、相手役が書いた `section`・`path`・`line` も入れない。表の「場所」は固定の文（「非公開」）にする。ほかの行はそのまま返す。許可リストにするのは、相手役が自由に書ける欄が後から増えても、公開の側へ漏れないようにするためである。#5304 の `_finding_rows` が持つ条件と置き換えはこの関数へ移す |
| `_finding_rows` | 同上 | 変更 | シグネチャは #5304 のまま | 行を `public_row` に通してから表にする |
| `_open_item` | 同上 | 変更 | シグネチャは同じ | 行を `public_row` に通してから項目にする。公開を絞った行の項目には、本文を伏せたフラグ（`withheld: true`）と `withheld_ref` を載せる。`public_row` が `id` と本文を外すので、この項目には `id` も `text` も無い。旧版で開いたスレッドの最初のコメントの id（`thread`）も載せない。スレッドの本文と位置は既に公開されているが、どのスレッドが伏せた指摘や保護の種類に当たるかは、載せると新しく公開される情報になるためである。スレッドとの対応は、次の実行が手元の状態ファイルから戻す（下の `carry`（`carry.py`）の行）。次の実行では、`prior_decide.recorded` がこの項目を `withheld_ref` で読み戻す（下の `_recorded_one`・`recorded` の行） |
| `open_block` | 同上 | 変更 | シグネチャは同じ | これまで、伏せ字にかける欄（`_OPEN_TEXTS`）を `item[k]` で直接読んでいた。この設計では、項目にある欄だけを伏せ字にかける（`k in item` で確かめる）。伏せた項目には `id` と `text` が無いので、直接読むと `KeyError` になり、記録のコメントを公開できないためである |
| `_recorded_one`・`recorded` | `domains/crossreview/prior_decide.py` | 変更 | `_recorded_one` は同じ。`recorded(remarks, own=None, held=(), held_refs: Collection[str] = ())` とし、引数 `held_refs` を足す。`Carried` に `withheld: bool = False`・`withheld_ref: Optional[str] = None` の欄を足す | これまで、`_recorded_one` は `id` か `text` の無い項目を捨て（起票の URL だけの項目を除く）、`recorded` は同じ保存先が書いたコメントなら、状態ファイルにある `id` の項目を戻さなかった。この設計では、`withheld: true` と `withheld_ref` を持つ項目を、`id` と `text` が無くても受け付ける。`Carried` の id は `p-<withheld_ref>`、本文は空の文字列にし、`withheld` と `withheld_ref` を写す。一覧の固定の文は本文にしない。`recorded` は、同じ保存先が書いたコメントでは、`held_refs`（状態ファイルの行が持つ `withheld_ref` の集合。`carry.carry` が作って渡す）にある項目を戻さない（`held` の `id` の照合と同じ扱い）。`held` は今のまま指摘の id の集合で、伏せた項目は `id` を持たないので `held` では照合できない。一致しない項目と、別の保存先が書いたコメントの項目は戻し、`carry.carry` を通して `FindingJournal.carry` に渡す。伏せた項目は `thread` を持たないので、スレッドの無い項目と同じく `out` に入れる。`withheld` があって `withheld_ref` の無い項目は捨てる。`with_public_refs` が公開の前に参照を発行するので、この設計の版が書く一覧には現れない。`id` を必須のまま残すと、別の `--state-dir` で再開したときに、伏せた未解決の指摘（利用者の変更要求を含む）が引き継ぎから消えるためである |
| `carried` | `domains/crossreview/prior_decide.py` | 変えない | シグネチャは同じ | 伏せた指摘の旧版のスレッドから行を作らないように、`carry.carry` が、手元の状態ファイルで対応を戻したスレッドを `tracked` に足して渡す（下の `carry`（`carry.py`）の行）。`carried` 自身は変えない |
| `carry`・`merge_marks` | `domains/crossreview/journal.py` | 変更 | `FindingJournal.carry(carried, items=(), mvv=None, recover: Callable[[str], Optional[Mapping[str, Any]]] = ...)`。`merge_marks` のシグネチャは同じ | 一覧から引き継ぐ指摘のうち、本文を伏せたフラグのあるものは、固定の文を本文として登録しない。`recover`（`carry.carry` が渡す、起動ごとに 1 回だけ読んだ別の保存先の行を引く関数）で `withheld_ref` の行を引き、見つかれば本文・場所・自由記述を戻し、`key` も戻した本文から `oscillation.finding_key` で作り直す。相手役が次のラウンドで同じ指摘を出したときに、`FindingJournal.enter` が本文から作った `key` で同じ行を見つけるためである。見つからなければ本文の無い行（`text_withheld` が真）として入れる。既にある行と 1 行にまとめるのは、次のどちらかのときだけである。(a) `withheld_ref` が同じか、既にある行の `withheld_aliases`（下の (b) で残す、まとめた行の参照）にある。(b) 戻した行のスレッドが、既にある行のスレッドと同じ。`withheld_ref` の違う 2 件は、`finding_key` が同じでもまとめない。`finding_key` は正規化した本文の先頭だけから作るので、同じ前置きの別々の変更要求を 1 行にしてしまうためである。(b) でまとめるときは、スレッドを持つ既にある行を残し、引き継ぐ側の参照が残す行と違えば `withheld_aliases` に足す。`withheld_ref` を持たない既にある行は、引き継ぐ側の参照を `withheld_ref` にする。`merge_marks` は、これまで MVV の判定と保護の種類だけを重ねていた。この設計では、引き継ぐ側が `withheld` を持てば、既にある行に `withheld: true` も写す。写すのは公開を絞る向きだけで、外すことはない |
| `enter` | `domains/crossreview/journal.py` | 変更 | シグネチャは同じ | これまで、`enter` は `finding_key` から行を 1 つ選ぶ辞書（`by_key`）を作り、同じキーの行が複数あれば最後の行に出し直しを重ねていた。この設計では、引き継ぎで参照の違う 2 行が同じ `finding_key` を持ちうるので、同じキーの行が 2 つ以上あるときは、正規化した本文の全文が同じ行を選ぶ。全文が同じ行が無ければ、どの行にも重ねずに新しい行として入れ、`warnings` に出す。同じ前置きの別々の変更要求のうち、出し直された方の行だけに重要度と再発の記録を付けるためである。同じキーの行が 1 つなら、今のとおりその行に重ねる |
| `carry` | `domains/crossreview/carry.py` | 変更 | シグネチャは同じ | 次の順に進める。(1) `prior_decide.recorded` に、`run.journal.rows` の行が持つ `withheld_ref` と `withheld_aliases` の集合を `held_refs` として渡す（`text_withheld` の行も含める）。(2) 一覧から戻した伏せた指摘の参照と、状態ファイルの `text_withheld` の行の参照をまとめ、`store.peer_rows`（下の行）を 1 回だけ呼ぶ。その結果を引く関数を、`FindingJournal.carry` と `refill_withheld` に `recover` として渡す。参照が 1 つも無ければ `peer_rows` を呼ばない。(3) 戻した行が旧版のスレッドを持ち（共有の記録の `thread`）、そのスレッドを今の発生のものと確かめられたら（下の「スレッドの確かめ」）、そのスレッドを `prior_decide.carried` に渡す `tracked` に足し、スレッドの本文から別の行を作らせない。そのスレッドが取得済みのスレッドの一覧で resolve されていれば、`_settle_resolved` と同じく、その指摘を直したものとして修正の対象から外す（NDF が機械で確かめて作った指摘は外さない）。resolve されていなければ、`threads` の記録にそのスレッドを結ぶ（`done[<行の id>] = {"comment": <thread>}`）。確かめられないスレッドは、結ばず、resolve されていても直したとはしない。(4) 別の保存先が書いた一覧に、本文を戻せなかった伏せた指摘が 1 件でもあれば、どの伏せた指摘に当たるかを確かめられないスレッドを伏せる側に倒す。対象は、`carried` がスレッドから作る行と、状態ファイルが追うスレッドの行のうち、そのスレッドが一覧の公開した項目の `thread` に無いものである。これらの行に `withheld: true` を書き、参照は公開の前に `with_public_refs` が発行する。(5) `FindingJournal.carry` の後に `FindingJournal.refill_withheld` を呼ぶ。`refill_withheld` が本文を戻した行のスレッドが、(4) で伏せた行のスレッドと同じなら、`FindingJournal.carry` の (b) と同じく 1 行にまとめ、本文の無い行を消す。修正担当と相手役へ渡す前にまとめるので、最初から元の状態ファイルを読めた場合と同じく、指摘は 1 件になる。(6) 状態が変わったかを返す。`refill_withheld` が本文を戻した場合と、(3)〜(5) で行を変えた場合も真にする。呼び手（`drive.py`）は真のときだけ、ラウンドの計画と担当の起動の前に保存するので、戻した本文が中断で失われないためである。
| `refill_withheld` | `domains/crossreview/journal.py` | 新設 | `FindingJournal.refill_withheld(recover: Callable[[str], Optional[Mapping[str, Any]]]) -> list[str]` | 未解決で `text_withheld` が真の行のそれぞれで、`recover(withheld_ref)` を引く。見つかれば本文・場所・自由記述を戻し、`key` を戻した本文から作り直し、`text_withheld` を外し、戻した id を返す。`withheld` と `withheld_ref` は残す。`carry.carry` が `cross-review run` の開始のたびに呼ぶので、同じ保存先で同じコマンドを打ち直しても、元の状態ファイルが読めるようになった時点で本文が戻る。`recorded` の照合と `FindingJournal.carry` の重複の回避は、行を増やさないための仕組みで、本文を戻し直すかどうかには関わらない。スレッドの同じ行と 1 行にまとめるのは、呼び手の `carry.carry` の (5) である |
| `register_state`・`peer_rows`・`read_restrictions`・`record_restrictions` | `domains/crossreview/store.py` | 新設 | `register_state(layout: Layout, origin_pr: int, state_path: Path) -> None`・`peer_rows(layout: Layout, origin_pr: int, current: Path, refs: Collection[str]) -> dict[str, Mapping[str, Any]]`・`read_restrictions(layout: Layout, origin_pr: int) -> Optional[list[Mapping[str, Any]]]`・`record_restrictions(layout: Layout, origin_pr: int, current: Path, entries: Sequence[Mapping[str, Any]]) -> None` | 引数は呼び手（`carry.carry` と `cli_report.prepare_public`）が決めて渡す。`layout` は既定の配置（`store.layout_for(None, <repo>, <main>)`。`<main>` は選んだ保存先を開くときと同じメインのディレクトリ）、`origin_pr` は上の「停止と受け取りの記録の置き場」の「置き場」と同じ手順で、既定の配置の番号の対応（`aliases/pr-<渡された番号>.json`）を直接読んで決めた元の番号、`current` は今の状態ファイルのパスである。選んだ保存先の `StateRef.origin_pr` は使わない。明示した保存先で巻き直した PR を新しい番号と別の保存先で再開すると、`StateRef.origin_pr` が保存先ごとに違い、登録を引けなくなるためである。`register_state` は、公開の前に、使った状態ファイルのパスを PR のディレクトリ（`pr-<元の番号>/state-paths.json`。0600）へ足す。台帳の無い PR の明示した `--state-dir` も記録するので、同じリポジトリと PR の保存先を手元で引ける。`peer_rows` は本文を戻すためだけに使う。記録したパスと既定の配置の状態ファイルのうち `current` を除くものを順に読み、`refs` のそれぞれについて、`withheld_ref` か `withheld_aliases` が一致し `text_withheld` が偽の行を探す。一致しても `text_withheld` が真の行は飛ばし、本文を持つ行が見つかるまで次のファイルを探す。再開先が公開の前に登録した本文の無い行しか無いファイルがあっても、本文を持つ元の保存先の行まで届くようにするためである。すべての参照が見つかれば残りのファイルは読まない。`refs` が空ならファイルを読まない。読めないファイルは飛ばす。`read_restrictions`・`record_restrictions` は、公開の制限を保存先の間で共有する記録（`pr-<元の番号>/restrictions.json`。0600。以下、共有の記録）を読み書きする。共有の記録は、公開を絞る行ごとに、`withheld_ref`・`withheld_aliases`・スレッドの最初のコメントの id・発生の値・正規化した本文の全文の SHA-256・書いた状態ファイルのパスの SHA-256 を持ち、本文・場所・理由は持たない。`record_restrictions` は、台帳のロック（`ledger_lock`）の下で、`current` が書いた項目を `entries` で置き換える。`read_restrictions` は、ファイルが無ければ空の一覧を、あっても読めない・形が違えば `None` を返す |
| `with_public_refs`・`sync_restrictions`・`approved_redlines` | `domains/crossreview/journal.py`・`domains/records/mvv_decide.py` | 新設 | `with_public_refs(data: dict[str, Any], redlines: AbstractSet[str]) -> bool`・`sync_restrictions(data: dict[str, Any], entries: Optional[Sequence[Mapping[str, Any]]]) -> Synced`・`approved_redlines(data: Mapping[str, Any]) -> Optional[frozenset[str]]` | `Synced` は、行を変えたか（`changed`）と共有の記録を読めたか（`known`）の組である。公開の制限の準備: `run` は `_run_locked` が `fin.finish` で結果を作る前に、`report` は `cli_report._publish` の中で公開の前に、同じ準備 `cli_report.prepare_public(held, ref, data)` を通す。`drive` ではなく `cli_report` に置くのは、`cli_report` が `drive` を読まずに済み、1,000 行に近い `drive.py` を増やさないためである。準備は次の順に進める。(1) `approved_redlines` で C・P の番号を決める。(2) `read_restrictions` で共有の記録を読み、`sync_restrictions` で今の行に合わせる。(3) `with_public_refs` で参照を発行する。(4) `record_restrictions` で今の保存先の公開を絞る行を共有の記録へ書く。(5) 行が変わっていれば状態を保存する。結果 JSON は準備の後の行から作るので、別の保存先で決まった制限が結果 JSON にも効く。`report_decide.published_state` は行の `withheld` と `withheld_ref` も要約に含めるので、準備で行が変われば、同じ head の打ち直しでも公開済みとは判定されず、`_publish` で公開し直す。`approved_redlines` は、状態ファイルが記録した承認済みの MVV の識別子から、`run` が使ったのと同じ MVV の本文と共通原則の写しを読み、`mvv_material_decide.redlines` の番号の集合を返す。`report` も同じ関数で決めるので、旧版の行で C・P の番号だけを持つ指摘を `run` と `report` で同じに伏せる。写しを読めなければ `None` を返し、呼び手は C・P の番号の形の値を持つ行をすべて伏せる。`sync_restrictions` は、今の状態ファイルの行のうち、共有の記録のどれかの項目と同じ指摘の行に `withheld: true` を書く。同じ指摘とするのは、`withheld_ref` か `withheld_aliases` が同じか、同じスレッドか、正規化した本文の全文の SHA-256 が同じときである。`finding_key`（本文の先頭だけ）では比べない。行がまだ `withheld_ref` を持たなければ項目の参照を写し、持っていればそのまま残す。写すのは公開を絞る向きだけで、外すことはなく、行もまとめない。共有の記録は見送った行も持つので、別の保存先で `design_gap` として見送って伏せた指摘や、保護の種類を足した指摘を、古い保存先が公開し直すことはない。共有の記録を読めない（`entries` が `None`）ときは、確かめられないので、その回の公開と結果 JSON ではすべての行を公開を絞る行として扱い（状態ファイルには書かない）、`warnings` に読めなかったことを出す。今の行のまま公開すると、別の保存先で決まった制限を確かめないまま本文を出すためである。共有の記録を本文ごとの状態ファイルの全件の読み取りに代えて置くのは、公開の制限を合わせるのに本文は必要なく、1 回の起動で読むファイルを保存先の数によらず 1 つにするためである。本文を戻すときだけ `peer_rows` で状態ファイルを読み、戻す参照が無ければ読まない。`with_public_refs` は、`mvv_decide.restricted` が真で `withheld_ref` の無い行に、推測できない参照（無作為の 12 桁の値）を発行して書く。書いたら真を返す。参照を本文や `finding_key` から作らないのは、公開の一覧に載る値から本文を推測させないためである |
| `plan`・`opening`・`replying`・`closing` | `domains/crossreview/threads.py` | 変更 | シグネチャは同じ | `plan` は、`mvv_decide.restricted` が真の行を新しいスレッドにしない（位置の分からない指摘と同じに、記録のコメントの表だけに載せる）。インラインコメントの位置からも、伏せた指摘がどのファイル・行に付いたかが分かるためである。新しいスレッドを作らないので、投稿の直後に中断した打ち直しでスレッドが重なることも、スレッドだけから伏せた指摘を引き継ぐこともない。伏せる前に開いたスレッドへの返信と閉じる本文は、`public_row` に通してから書く |
| `candidates` | `domains/crossreview/leftover.py` | 変更 | シグネチャは同じ | `mvv_decide.restricted` が真の行を自動の起票の候補にしない |
| `release_gap_holds`・`design_gate_holds`・`_judge_pull` | `domains/records/mvv_gate.py` | 変更 | シグネチャは #5304 のまま | 出所を `GAP_ORIGINS` で選び、公開の値と閲覧を限る理由を分ける |
| `check_design_gap_holds` | `progress/gate/checks.py` | 変更 | 同上 | 同上 |

- スレッドの確かめ: 旧版で開いたスレッドの最初のコメントには、そのときの発生の値（`threads.OCCURRENCE_LINE`）が埋めてある。`_revive` は指摘が出し直されると発生の値を新しくするので、再発の前に開いて resolve したスレッドの発生の値は、今の行の値と一致しない。そこで `carry.carry` の (3) の解決の判定と (5) のまとめは、同じ確かめを使う。スレッドを今の発生のものとするのは、次の 3 つの発生の値がすべて一致するときだけである。(a) 共有の記録で同じ参照か別名を持つ項目の値（保存先ごとに 1 つずつある）。(b) 今の状態ファイルで同じ参照か別名を持つ行の値。(c) スレッドの最初のコメントに埋めた値。(b) を比べるのは、再開先で `_revive` が付けた新しい値を、今の状態ファイルを除いて読む `peer_rows` や共有の記録の別の保存先の項目だけでは見つけられないためである。一致しなければ、どれが新しいかを決められないので、スレッドを使わない
- 本文を伏せた指摘を別の保存先で再開したとき: これまで、`prior_decide` と `FindingJournal.carry` は、一覧から読んだ文を指摘の本文としてジャーナルに入れていた。伏せた指摘では固定の文が本文になり、修正担当に固定の文だけが渡る。この設計では、まず `peer_rows` で同じ PR の手元の状態ファイルから本文を戻す。戻せない行（`text_withheld` が真）は、修正担当にも相手役にも渡さず、未解決のまま残す。相手役に公開の識別子だけを渡して見直させる案は採らない。本文も場所も無いので何を確かめるかが分からず、各相手役の指示が 1 件ずつ増えるだけで解消を確かめられないためである（Value 2・Value 13）。この行は `apply_resolved` の対象にもならず、`fixed`・`skipped` にならない。結果の `outputs.gaps` に固定の文と `withheld_ref` で載り、未解決が 0 にならないので、承認を省かずに人へ問う（Value 3・Value 13）。人へ問うのは、その実行の開始時に `refill_withheld` で元の状態ファイルを読み直しても本文を戻せなかった行だけである。同じ保存先で一度公開したことは、読み直しを省く理由にしない。元の状態ファイルが一時的に読めなかっただけなら、保存先を変えずに同じコマンドで再開すれば本文が戻り、利用者に保存先を変えたやり直しや伏せた指摘の手作業の確かめを求めないためである（Value 1・Value 3）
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
| `hold` | 保護の指摘を移し出所が `design_return` で、台帳の `holds` に `hold_uid` が入る | `design_gap` の行は今の出所のまま。止めたときと別の `--state-dir` の `hold` でも、台帳の停止の指摘を受ける。別の保存先に同じ id の別の指摘があっても、その行は変わらない。台帳の保留を `pending` で書いた後に中断しても、次の `hold` か `run` が保留の行と理由のファイルを書き、`recorded` にする。`--stop --finding` で指摘を指定した保留でも、版上げの PR の承認の取り消しが済むまで `pending` のままで、取り消しの前に中断すると、次の `hold` か `run` が版上げの PR の確かめからやり直す。`recorded` にした後の台帳に理由が残らず、#5304 の `hold-close --restate` で理由のファイルを書き直しても、台帳に古い理由が無い | `returned` に無い id。受け取り済みの停止の指摘 |
| `public_row`・`_finding_rows`・`_open_item`・`plan`・`replying`・`closing` | `withheld` の行の本文と理由が、`report_decide.comment` が返す公開コメントの全文（末尾の埋め込み一覧を含む）とスレッドの本文のどこにも含まれない。公開を絞った行の `section` と `path` に入れた文字列も含まれない。公開を絞った行は新しいスレッドにならず、スレッドを作るインターフェースに位置（パスと行）が渡らない。非公開の値を含む id で受け渡した変更要求を修正担当が直したとき、PR の記録には `withheld_ref` だけが出て、渡した id は出ない | 最初のラウンドの公開。未解決のまま一覧に載る行 | `restricted` の 5 つの条件のそれぞれを、ほかの条件を満たさずに単独で満たす行を 1 つずつ用意し、どれも伏せる（`withheld` の無い、実在の C・P の番号だけを持つ旧版の行を含む）。どの条件にも当たらない行だけが今のまま公開される。旧版の行は、ラウンドを回さずに `cross-review report` だけで公開し直しても伏せる |
| `open_block` | 伏せた行と公開する行が両方ある状態で `report_decide.comment` を呼ぶと、末尾の埋め込み一覧が出力され、`open_items` で読める。伏せた項目には `id` と `text` が無い | 伏せた行だけの状態 | — |
| `_recorded_one`・`recorded` | `id` と `text` と `thread` の無い、`withheld: true` と `withheld_ref` を持つ一覧の項目を、`withheld_ref` を持つ `Carried` として戻す。本文は空で、一覧の固定の文を本文にしない。`report_decide.comment` が返す公開コメントの埋め込み一覧で、伏せた項目に `thread` が無い | 同じ保存先のコメントでは、`held_refs` にある `withheld_ref` の項目を戻さず、無い項目は戻す。別の保存先のコメントでは、`held_refs` に関係なく戻す | `withheld_ref` の無い伏せた項目は戻さない |
| `carry`・`register_state`・`peer_rows`・`with_public_refs` | `cross-review run` のエントリポイントから、明示した `--state-dir` で公開した台帳の無い PR を別の保存先で再開すると、記録した状態ファイルから本文を戻し、修正担当に本文が渡る | 元の状態ファイルが無いと `text_withheld` の行になり、修正担当にも相手役にも渡らず、未解決のまま結果の `outputs.gaps` に載る。その後に元の状態ファイルが読めるようになれば、同じ保存先で同じ `cross-review run` を打ち直すと、`refill_withheld` が本文を戻し、本文を戻した同じ行を修正担当に渡す（行は増えない）。戻した直後は、重い指摘が未解決なので `outputs.gaps` に残り、解決を確かめた後に外れる。本文を戻した直後に中断しても、再開すると戻した本文が状態ファイルに残っている。本文を戻した行を相手役が次のラウンドで同じ本文で出し直しても、新しい行にならない。明示した保存先で巻き直して公開した PR を、新しい番号と別の保存先で再開しても、同じ元の番号の登録から本文が戻る。戻す参照が無い打ち直しでは、ほかの保存先の状態ファイルを 1 つも読まない。参照の違う伏せた指摘を 2 件引き継いで公開し直し、さらに別の保存先で再開しても、2 件とも別の行で `withheld` と `withheld_ref` を持ったまま残る。旧版の行・受け渡しの行・`design_gap` だけの行も、最初の公開の前に参照が状態に保存される | 一致しない参照では何も戻さない |
| `carry`（`carry.py`）・`merge_marks`・`peer_rows` | 旧版で開いたスレッドを持つ伏せた指摘を別の保存先で再開すると、手元の状態ファイルからスレッドとの対応が戻り、指摘は 1 件だけ引き継がれ、スレッドの本文から別の行ができない。元の状態ファイルを最初に読めなかったときは (4) でスレッドの行を伏せ、後から読めるようになって同じ `cross-review run` を打ち直すと、本文の無い行とスレッドの行が 1 行にまとまり、その起動で修正担当と相手役へ渡る入力に同じ指摘が 1 件だけ入る（最初から読めた場合と同じ件数） | 別の保存先の最新の記録のコメントに項目が残ったまま人がスレッドを resolve していれば、その指摘は修正の対象にならない。再発の前に resolve したスレッドの発生の値が今の行と違えば、そのスレッドで直したとはせず、修正の対象に残る。再開先だけで再発させた（別の保存先の項目とスレッドの値は一致し、今の状態ファイルの行だけが新しい値を持つ）場合も、スレッドで直したとはせず、行もまとめない。再開先が登録した本文の無い行が先に見つかっても、元の保存先の行から本文が戻る。新しく引き継いだ本文の無い指摘が複数あっても、各状態ファイルは 1 回の起動で 1 回だけ読まれる。本文の先頭が同じで要求の違う 2 件の伏せた指摘（参照が違う）を引き継ぐと、2 行のまま、どちらの参照と本文も残る。次のラウンドで相手役が片方だけを出し直すと、その行だけの重要度と再発の記録が変わる。本文を戻せなかった伏せた指摘があるとき、一覧の公開した項目に無いスレッドの行は伏せる | 一致しない参照では何も戻さない。読めない状態ファイルは飛ばして次を探す |
| `sync_restrictions`・`cli_report.prepare_public`・`cli_report._publish` | 新しい保存先で、修正担当が `design_gap` として見送った指摘（`FindingJournal.apply_fix` が `SKIPPED` と `defer: design_gap` を書いた行）から公開コメントを作り、古い保存先で `cross-review run` を打つと、古い保存先の同じ指摘の行が `withheld` を持ち、公開コメント・スレッド・結果 JSON に本文と位置が出ない | 別の保存先で保護の種類を足した後、古い保存先で `cross-review report` だけを打っても、同じ指摘の本文と位置が出ない。古い保存先で同じ head の `run` を打ち直すと、公開済みとは判定されずに公開し直し、前の公開コメントの本文が消える。行が既に別の `withheld_ref` を持つときは参照を変えない。旧版の行で C・P の番号だけを持つ指摘を、`run` と `report` のどちらでも伏せる | 共有の記録が壊れて読めないと、その回の公開コメントと結果 JSON はすべての行を伏せ、`warnings` に出る。共有の記録が無ければ、今の行のまま公開する |
| `public_id`・`_gap_text`・`_open_gap`・`_held_gaps`・`_finding_gaps`・`_handed_decision`・`_report`・`leftover_decide.decisions` | 結果 JSON（`outputs.gaps` の `name` と `reason`、`decisions`、`items[].id`）に、公開を絞る行の内部の id（`t<コメントの id>` を含む）が出ず、`withheld_ref` だけが出る。人の判断を待つ保留の指摘、見送った理由の無い指摘、旧版で直さずに残した MVV の指摘から出る結果も同じ | 参照を書けなかった行は `name` が固定の値 `withheld` になり、結果 JSON が `result.schema.json` を通る。`hold --finding` に `withheld_ref` を渡すと同じ行を保留にする。本文を戻して行をまとめた後に、まとめる前の結果に出た参照（`withheld_aliases` に移った値）を渡しても、まとめた行を保留にする | — |
| `candidates` | `restricted` が真の行を除く。`withheld` が無く `protect: ["secret"]` を持つ旧版の起票の対象の行を `cross-review report` で公開し直しても、起票されず、PR のコメントにも Issue にも本文が出ない | 手の公開（`manual`）でも除く | — |
| `release_gap_holds`・`design_gate_holds`・`check_design_gap_holds` | 出所 `design_return` を選ぶ | マーカーから漏れた保留をリリースで拾う | 出所の無い行は選ばない |

## ユニットの起動と再開

満たす決定: 決定 7、受け入れ条件 10

分け方の理由: `units_invoke.py` は 990 行なので、値の組み立てを新しいモジュールに置く。この設計では、実装のプラン（`impl.json`）を変えない。理由は 2 つある。1 つ目は、受け取りの引数を、今のプランのままレビューの起動の値（`review`）の末尾に足せることである。2 つ目は、今のプランに停止理由 `design_return` の行き先が無いことである。そのため、この停止でプランが止まり、conductor へ判断が渡る。これがこの設計で望む動きである。

止まったユニットを conductor へ渡す経路は 2 つある。設計書の決定 7 は「設計の PR も同じスロットで動かす」とし、独立したユニットを流し続けながら設計をやり直す。これまで、`units_flow.flow` は独立ユニットも流し終えてから `stopped_stage` の結果を返していた。工程の結果だけに停止の参照を載せると、conductor は独立ユニットのレビューや CI が終わるまで停止を知れない。そのため、この設計では工程が動いている間の経路を主にし、工程の結果は工程が止まった後の経路にする。

| 経路 | 停止を知る | 再開を頼む |
| --- | --- | --- |
| 工程が動いている間（主） | `ndf progress wait` が返す止まったユニットの項目（`units_wait.UnitsReader.unit`）。ユニットが止まった時点で、`units_invoke` がユニットのディレクトリに停止の参照（`key` と `ref`）を 0600 で書き、項目はそれを `design_return` として載せる | `ndf progress resume <ステートマシンの ID> --unit <ブランチ> --stopped-at <時刻> --accept-design-return <key>=<処置>`（繰り返し可）。値は再開のリクエストには載せず、ユニットのディレクトリの処置のファイルに停止の `key` ごとに書いてから、今のとおりの再開のリクエストを書く |
| 工程が止まった後 | `stopped_stage` の止まったユニットの項目の `design_return` | `ndf progress retry <ステートマシンの ID> <工程> --reason <理由> --accept-design-return <key>=<処置>`（繰り返し可） |

工程が動いている間の経路で処置を再開のリクエストに載せないのは、受け取る側の今の契約を広げずに済み、中断にも耐えるためである。これまで、再開のリクエストを読む側（`Requests._read_requests`）は名前と止まった時刻だけを取り出し、`Requests.take` と `Ops.resumed` はユニットのキーだけを渡していた。また、`Requests.open` は前の起動のリクエストを消し、工程を起動し直したときは止まったステップを流し直すことで、リクエストを処理済みとしていた。リクエストに処置を載せると、受け取る側のすべてを変える必要があり、`resume` が成功した直後に工程が中断すると処置も消える。

この設計では、処置をユニットのディレクトリのファイル（`accept-design-return.json`。0600）に書き、使う処置は、工程が受領したリクエストの ID（`call`）に結び付けて決める。工程がリクエストを受領してからユニットを始めるまでの間に、後の `resume` が処置を書くことがある。そのとき最新の処置を使うと、同じ 2 件の再開でも、工程がファイルを読む順番によって先のリクエストに後の処置が使われるためである。ファイルは次の 2 つの欄を持つ。

| 欄 | 中身 | 書く人 |
| --- | --- | --- |
| `calls` | まだ受領されていないリクエストの ID ごとの、処置の並び（`<key>=<処置>`）と、処置を確かめた時刻（`at`） | `request_resume` が足し、断るときに自分の ID の分だけを消す |
| `bound` | 工程が受領したリクエストの ID と、その ID の処置の並びと時刻。ユニットを始めるときに使うのはこの欄だけである | 工程の `Requests.take` と `Requests.open` |

- 受領で結び付ける: 工程の `Requests.take` は、リクエストを受領の記録へ移すとき、同じユニットの再開のロック（下の (2)）の下で、そのリクエストの ID の処置を `calls` から `bound` へ移し、`calls` の残りを消す。ID の処置が無いリクエスト（処置なしの `resume`）では `bound` を変えない。`Requests.open` が前の起動のリクエストを、止まったステップを流し直すことで処理済みとして消すときも、同じ手順でその ID の処置を `bound` へ移す。
- ユニットを始める: 始め方（再開のリクエスト・工程の起動し直しで止まったステップを流し直す・`retry`）によらず、`units_invoke` は `bound` と文脈のキー `accept_design_return` を読み、`accept_values` で `key` ごとに 1 つの処置を選び、`accept_args` でそのユニットの PR の `key` だけを cross-review の引数にする。`calls` の処置は使わない。受領からユニットの起動までの間に後の `resume` が `calls` へ書いても、`bound` は変わらないので、ユニットは受領したリクエストの処置で始まる。後の `resume` の処置は、そのリクエストを工程が受領したときに初めて `bound` へ移る。
- ファイルはユニットのディレクトリにあるので、工程が中断しても消えない。受領の後、ユニットを始める前に工程が中断しても、起動し直した工程が止まったステップを流し直すときに同じ `bound` を読む。

`key` ごとの処置は、`bound` と文脈の値のうち時刻が新しい方を選ぶ。`retry --accept-design-return` は文脈の値と一緒に時刻（`retry` のイベントの時刻）を書く。先に `resume` で渡した処置が `invalid` で断られて工程が止まっても、正しい処置を `retry` で渡せば、その値が使われる。受け取り済みの値と違えば cross-review が `invalid` で断る。

処置は、再開のリクエストを公開する前に確定させる。工程は、リクエストが公開された直後に `Requests.take` で受け取り、`units_flow.resume` でユニットを始めることがある。処置をリクエストの後に書くと、受領のときに移す処置が無く、ユニットが処置なしで始まって同じ停止に戻るためである。`request_resume` は次の順で進める。(1) 今の確かめ（工程が動いているか・止まりが合うか・受付が開いているか）をすべて済ませ、処置の形を `design_return_accept.parse` で確かめる。(2) ユニットのディレクトリの再開のロック（`accept-design-return.lock`。新設）を取り、工程がまだ受け取っていない同じユニットの再開のリクエストがあれば、処置を書かずに `precondition` を返す。(3) 処置を `calls` へ、リクエストの ID（`call`）と時刻を付けて足す。ほかの ID の処置と `bound` は変えない。(4) 今のとおり再開のリクエストを公開し、工程が受付を閉じていないかを確かめる。(5) (3) の後に `precondition` を返す分岐はすべて、返す前に `calls` から自分の ID の処置だけを消す。リクエストを書けなかった分岐（`FileNotFoundError` と、保存先に書けない分岐）と、受付が閉じていてリクエストを取り消した分岐である。(3) から (5) までは再開のロックを持ったまま進める。

(3) と (5) で `bound` に触れないのは、後の `resume` が公開に失敗したときに、前に受領された処置を残すためである。同じ `key` の値を上書きしてから失敗時に消す手順では、前に成功した処置まで消え、工程を起動し直すと処置なしで同じ停止に戻る。(2) で断るのは、同じ停止へ違う処置の `resume` が並ぶと、どの処置が使われるかを `resume` の呼び出し元が確かめられないためである。受け取られていないリクエストは 1 つしか無いので、受領のときに `bound` へ移る処置は、公開中のリクエストの ID の処置に決まる。工程が受け取った後の `resume` は今のとおり通る。

中断したときの扱いは次のとおりである。(3) と (4) の間で中断したときは、処置が `calls` に残るが、リクエストが無いので受領されず、使われない。このとき `resume` は呼び出し元に何も返していないので、conductor は同じ `resume` を打ち直す。残った処置は、次の受領のときに `calls` の残りとして消える。(5) で処置を消す前に中断したときも同じである。取り消そうとしたリクエストの記録を後始末が消していて、受け取られたかを確かめられない分岐（今の `_retract` が `None` を返す分岐）でも、`calls` から自分の ID の処置を消すだけで、`bound` は変えない。工程が既に受領していれば、処置は受領のときに `bound` へ移っているので、ユニットはその処置で始まる。この分岐は「受け取られたかを確かめられない」と返し、断ったとは返さないので、呼び出し元の理解と食い違わない。

工程が止まった後の経路で `retry` を使うのは、止まった工程を再開する操作が今も `retry` で、文脈へ値を書く別のコマンドを持たないためである。値は `retry` のイベントと同じトランザクションで文脈のキー `accept_design_return`（`value`（`<key>=<処置>`）と `at`（`retry` のイベントの時刻）を持つ項目の配列。毎回置き換える）に書く。どちらの経路でも、受け取り済みの値が残っても、`cross-review` は同じ値を何度受けても状態を変えない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `unit_env` | `progress/units_design_return.py` | 新設 | `unit_env(unit: Unit) -> dict[str, str]` | `NDF_REVIEW_UNIT` の値 |
| `stop_ref` | 同上 | 新設 | `stop_ref(report: Mapping[str, Any]) -> Optional[dict[str, str]]` | `design_return` の停止の `key` と `ref` |
| `accept_args` | 同上 | 新設 | `accept_args(values: Sequence[str], repo: str, pr: Optional[int]) -> list[str]` | その PR の `key` だけを引数にする |
| `_unit_file_and_env` | `progress/units_invoke.py` | 変更 | シグネチャは同じ | 補ったユニットを含め、環境変数へ `unit_env` を足す |
| ユニットのレビューの起動の値 | `progress/units_invoke.py`（`launch_scripts.unit_review_launch` の呼び出し） | 変更 | シグネチャは同じ | ユニットを始めるたびに `accept_values` と `accept_args` で引数を作り、レビューの起動の値（`review`）の末尾に足す |
| `_unit_stop_of` | 同上 | 変更 | シグネチャは同じ | `UnitsStopped.design_return` に `stop_ref` を持たせる |
| `stopped_stage` | `progress/units_flow.py` | 変更 | シグネチャは同じ | 止まったユニットの項目に `design_return` を載せる |
| `retry_failed` | `progress/carry.py` | 変更 | シグネチャは同じ | 受け取りの値を文脈へ書く |
| `UnitsReader.unit` | `progress/units_wait.py` | 変更 | シグネチャは同じ | 止まったユニットの項目に、ユニットのディレクトリの停止の参照を `design_return` として載せる |
| `request_resume` | 同上 | 変更 | `request_resume(target, branch, stopped_at, after, accept: Sequence[str] = ())` | 受け取りの値の形を確かめ、再開のロックの下で、受け取られていない同じユニットのリクエストが無いことを確かめてから、処置のファイルの `calls` に `call` 付きで足し、リクエストを公開する。処置を書いた後に `precondition` を返す分岐（書けない・受付が閉じた）では、`calls` から同じ `call` の処置だけを消して断る。`bound` は変えない。リクエストの形は変えない |
| `Requests.take`・`Requests.open` | `progress/units_wait.py` | 変更 | シグネチャは同じ | リクエストを受領する（`take` が受領の記録へ移す・`open` が前の起動の分を処理済みとして消す）とき、ユニットの再開のロックの下で、そのリクエストの `call` の処置を `calls` から `bound` へ移し、`calls` の残りを消す |
| `accept_values` | `progress/units_design_return.py` | 新設 | `accept_values(unit_dir: Path, context: Sequence[Mapping[str, Any]]) -> list[str]` | 処置のファイルの `bound`（`calls` は読まない）と文脈の値を合わせ、`key` ごとに時刻の新しい処置を選ぶ |
| `_cmd_resume` | `progress/run.py` | 変更 | シグネチャは同じ | `resume` の引数 `--accept-design-return` を `request_resume` へ渡す |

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
| `UnitsReader.unit`・`request_resume`・`accept_values` | 独立ユニットが流れている間に、止まったユニットの項目に `key` と `ref` が載り、`resume --accept-design-return` の値が始め直したユニットの cross-review の引数に渡る | 値なしの `resume` は今のまま。`resume` が成功した直後に工程が中断し、起動し直した工程が止まったステップを流し直すときも、同じ値が cross-review の引数に渡る。`resume` で渡した誤った処置で止まった後、`retry` で渡した正しい処置が使われる | 形の違う値は処置のファイルも再開のリクエストも書かずに断る。受付が閉じていて `precondition` を返した処置と、リクエストを書けずに（`FileNotFoundError` を差し込む）`precondition` を返した処置は、次の起動で使われない。受け取られていないリクエストがある間の 2 回目の `resume` は、処置を書かずに `precondition` で断る。リクエストを公開した直後に工程が受け取ってユニットを始めても（受け取りの関数を差し替え、公開の直後に処理を切り替える）、ユニットは処置つきで始まる。工程がリクエストを受領した後、ユニットを始める前に、同じ停止へ別の処置の 2 件目の `resume` を差し込んでも、ユニットは受領した 1 件目の `call` の処置で始まる。受領の後に中断して止まったステップを流し直すときも同じである。受領済みの処置がある状態で、後の `resume` がリクエストの公開に失敗して `precondition` を返しても、`bound` の前の処置が残り、工程を起動し直したユニットはその処置で始まる |

## 手順書・契約・用語集

満たす決定: 決定 2・3・4・7・8・9、受け入れ条件 1・2・11・13・14

分け方の理由: 関数を持たない変更である。形の正本・停止理由・上限は 1 か所に置き、手順書はそこを指す。ファイルの一覧は設計書の「設計の結果」にある。

| 対象 | 書くこと |
| --- | --- |
| `design` の SKILL.md・テンプレート・`trust-boundary.md`・`deliverables.md`・`design-writing.md` | 決定 3・4 のとおり。列の名前は写さない |
| `contracts/worker/kinds.json` の `design-check-fix` | 境界の規則の指摘を受けて、雛形からセクションを書く |
| `causes/design_return.json` | `exit` は `failed`、`route` は `conductor`、`retry` は無し |
| `records.result.schema.json`・`cross-review.result.schema.json`・`docs/contracts/` | 規則の名前と `outputs.design_return`（`key`・`stop` だけ）・`design_return_ref`。生成する文書は生成し直す |
| `parallel.md`・`agent-layers.md`・`cross-review` の手順書 | 振り分け（決定 8）、`hold`、再開の順と `resume --accept-design-return`（工程が動いている間）・`retry --accept-design-return`（工程が止まった後）、`second` の停止で `no-change` を選べるときの読み方、起票の前の一覧の読み方 |
| `pre-refactoring.md`・`implementation-plan` の SKILL.md | 決定 9 |
| 用語集 | 設計書の「用語」の 4 語 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| （関数なし） | 契約の表は今の `ndf check` とスキーマの検査で確かめる | — | — |
