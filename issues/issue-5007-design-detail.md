# #5007 の詳細設計: 単位の PR を push する前に設定の静的解析を手元で通す

設計書 [issue-5007-design.md](./issue-5007-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるため、設計書に畳まずに別ファイルにした。言葉の意味は設計書の「今の姿」の表にある。そのうち題にも使う「単位の PR」は、スプリントの作業をレビューの単位に分けたうちの 1 つを載せ、スプリントブランチへ出す PR で、実装のプランが作る。

## 地図

触るファイルの構成（`*` は新設）:

```text
plugins/ndf/
├── agents/worker.md
├── docs/contracts/commands.md
├── contracts/
│   ├── causes/check_timeout.json *
│   ├── domains/launch-experiments.json
│   ├── limits/route.lint.json *
│   ├── schemas/io/route.args.schema.json
│   ├── schemas/io/route.result.schema.json
│   ├── schemas/ndf-settings/project.schema.json
│   ├── templates/impl.json
│   ├── templates/parts/steps.json
│   ├── version.json
│   └── worker/kinds.json
├── skills/development-workflow/
│   ├── SKILL.md
│   └── schemas/project.schema.json
├── src/ndf/
│   ├── contracts/worker_kinds.py
│   ├── core/plan/model.py
│   ├── core/route/__init__.py
│   ├── core/route/lint.py *
│   ├── core/route/repeat.py
│   ├── progress/invoke.py
│   ├── progress/units_flow.py
│   ├── progress/units_invoke.py
│   ├── testing/means.py
│   └── testing/scoped.py
└── tests/
    ├── contracts/test_worker_kinds_shape.py
    ├── progress/test_invoke.py
    ├── progress/test_invoke_per_unit.py
    ├── progress/test_units_invoke.py
    ├── route/test_flows.py
    ├── route/test_lint.py *
    ├── testing/test_means.py
    └── testing/test_scoped.py
```

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `src/ndf/core/route/lint.py` | 新設 | `ndf route lint` の本体で、設定の静的解析の suite を打ち、合否を結果 JSON にする | `ndf.testing.scoped`・`means`・`slots`・`declared`、`ndf.contracts.result`・`limits` | モジュール `ndf.core.route.lint`、型 `Ran` | 新設: `cmd_lint`・`suite_timeout`・`run_suites`・`run_one`・`log_path`・`verdict`・`clear_causes` |
| `src/ndf/core/route/__init__.py` | 変更 | プランを組み、`ndf route` のサブコマンドを受ける | `lint`・`ndf.testing.scoped`・`declared` | モジュール `ndf.core.route` | 新設: 定数 `LINT_STEPS`、`_declared_test`（`_declared_ci_only` を置き換える）。変更: `expanded`・`rendered`・`render`・`kinds_of`・`work_values`・`_write_plan`・`_parser` |
| `src/ndf/core/route/repeat.py` | 変更 | 同じ原因のキーを作り、続いた回数を数える | `local_tests` | モジュール `ndf.core.route.repeat` | 新設: `_failed_suites`。変更: `cause_key` |
| `src/ndf/testing/scoped.py` | 変更 | 設定の suite からコマンドを選ぶ | `weight` | モジュール `ndf.testing.scoped`、型 `LintSuite` | 新設: `lint_suites` |
| `src/ndf/testing/means.py` | 変更 | 設定の値を読む純粋な関数を置く | `scoped`・`weight` | モジュール `ndf.testing.means` | 新設: `lint_suite_seconds` |
| `src/ndf/contracts/worker_kinds.py` | 変更 | プランを組む値（`values.json`）を読み書きする | `worker_paths` | モジュール `ndf.contracts.worker_kinds` | 変更: 定数 `VALUES_SHAPE`、`write_values`・`plan_values`・`hand_plan_values` |
| `src/ndf/core/plan/model.py` | 変更 | プランの形と修正の作業の一覧を持つ | — | モジュール `ndf.core.plan.model` | 変更: 定数 `CHECK_FIXES` |
| `src/ndf/progress/invoke.py` | 変更 | 工程からプランを組んで流す | `ndf.core.route`・`ndf.testing.scoped` | モジュール `ndf.progress.invoke`、型 `PreparedPlan` | 新設: `has_lint_suites`。変更: `PreparedPlan`・`prepare_plan`・`_prepared`・`plan_path` |
| `src/ndf/progress/units_invoke.py` | 変更 | 単位ごとに実装のプランを流す | `ndf.core.route`・`units_flow`・`ndf.testing.scoped` | モジュール `ndf.progress.units_invoke`、型 `Context` | 変更: 定数 `CI_STEPS`、`Context`・`_unit_context`・`_start_unit` |
| `src/ndf/progress/units_flow.py` | 変更 | 単位の打ち直しの始まりを決める | `ndf.core.route` | モジュール `ndf.progress.units_flow` | 変更: `resume_of` |
| `contracts/templates/impl.json` | 変更 | 実装のプランのステップとルート | `parts/steps.json` | — | — |
| `contracts/templates/parts/steps.json` | 変更 | 共有のステップの定義 | — | — | — |
| `contracts/worker/kinds.json` | 変更 | worker の作業の種類 | — | — | — |
| `contracts/limits/route.lint.json` | 新設 | suite 1 本ごとの上限の既定値 | — | — | — |
| `contracts/causes/check_timeout.json` | 新設 | 停止理由の種類 `check_timeout` | — | — | — |
| `contracts/schemas/io/route.result.schema.json` | 変更 | `ndf route` の結果 JSON の形に、`lint_run` の項目と静的解析の計測値を足す（下の「結果 JSON のスキーマに足すもの」） | — | — | — |
| `contracts/schemas/io/route.args.schema.json`・`docs/contracts/commands.md` | 変更（生成物） | `ndf route` の引数の形とサブコマンドの一覧。手で書かず、`_parser` と結果のスキーマを直した後に `ndf check --write-spec` で作り直す | `_parser`・`route.result.schema.json` | — | — |
| `contracts/schemas/ndf-settings/project.schema.json` | 変更 | 設定の形に `test.lint_suite_seconds` を足す | — | — | — |
| `skills/development-workflow/schemas/project.schema.json` | 変更 | 上の行のコピー（`scripts/check-ndf-contracts.py` の `SCHEMA_COPIES` が 1 バイトの違いも落とす） | — | — | — |
| `contracts/version.json` | 変更 | コントラクトのバージョンを 1 つ上げ、指紋の行を足す（停止理由の種類を足すため） | — | — | — |
| `contracts/domains/launch-experiments.json` | 変更 | 工程 `fix` の作業の並びに `lint-fix` を足す | — | — | — |
| `skills/development-workflow/SKILL.md`・`agents/worker.md` | 変更 | 手順書 | — | — | — |
| `tests/route/test_lint.py` | 新設 | `ndf route lint` と原因のキーの範囲テスト | — | — | — |
| `tests/route/test_flows.py`・`tests/progress/test_invoke.py`・`test_invoke_per_unit.py`・`test_units_invoke.py`・`tests/testing/test_scoped.py`・`test_means.py`・`tests/contracts/test_worker_kinds_shape.py` | 変更 | 組んだプラン・再開・値の保存の範囲テスト | — | — | — |

この設計での依存の向き（どの向きも一方向で、循環は無い）:

- 新設する `ndf.core.route.lint` は、`ndf.testing`（`scoped`・`means`・`slots`・`declared`）と `ndf.contracts`（`result`・`limits`）だけを読む
- `ndf.core.route`（`__init__.py`）は、サブコマンドを登録するために `lint` を読む。`lint` は `ndf.core.route` の `__init__.py` を読まない（既にある `local_tests.py` と同じ形）
- `ndf.progress.invoke`・`units_invoke`・`units_flow` は、`ndf.core.route` と `ndf.testing.scoped` を読む。`ndf.testing` は `core` と `progress` を読まない

設計書に「構造」のセクション（クラス図）は無く、型の関係は各小見出しの関数の表で示す。

この設計で呼ぶ引数も責務も変えない次の関数は、上の表に名前を載せない。

- `needed`・`resolve`・`_used_by`・`worker_only_names`（どれも `ndf.core.route`）
- `template_values`・`_fill_from_sources`（`ndf.progress.invoke`）

これらの関数は、静的解析のステップを含めたテンプレートから、2 つの値の名前を求める。テンプレートの差し込み（`{state_dir}` のような埋め込み）の値と、worker だけが読む値である。静的解析のステップは新しい差し込みを使わず、`lint-fix` の入力は既にある `fix` と同じである。そのため、静的解析のステップをプランから外しても外さなくても、これらの関数が求める値は変わらない。

この設計では、上の 6 つの関数は静的解析の有無を引数で受けない。静的解析の有無を引数で受けるのは、上の表にある、プランを組む関数（`expanded`・`rendered`・`render`・`work_values`・`write_values`・`plan_values`）と、作業の名前の並びを返す `kinds_of` である。この中で `kinds_of` を含めるのは、組んだプランと同じ展開から取る約束があるためである。この約束は、記録済みの値を使うプランかを判定するためにある（ https://github.com/devbasex/ai-plugins/issues/4513 ）。

## 静的解析の実行（`ndf route lint`）

満たす決定: 決定 2・3・4・5、受け入れ条件 1・2・3・6・8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `cmd_lint` | `src/ndf/core/route/lint.py` | 新設 | `cmd_lint(a: argparse.Namespace, *, runner: Runner = slots.run_command) -> int` | 設定を読み、suite を打ち、結果 JSON を `--result` へ書いて標準出力へ出し、通れば原因の記録を消す |
| `suite_timeout` | `src/ndf/core/route/lint.py` | 新設 | `suite_timeout(project: Mapping[str, Any]) -> float` | suite 1 本の上限の秒数を、設定の上書きか `route.lint` の値から返す |
| `run_suites` | `src/ndf/core/route/lint.py` | 新設 | `run_suites(suites: Sequence[scoped.LintSuite], cwd: Path, log_dir: Path, timeout: float, *, declared: Sequence[Mapping[str, object]], runner: Runner) -> list[Ran]` | suite を設定の順に 1 回ずつ打ち、上限を超えた suite だけを設定の順にもう 1 回打って、suite ごとの最後の結果を返す |
| `run_one` | `src/ndf/core/route/lint.py` | 新設 | `run_one(suite: scoped.LintSuite, cwd: Path, log_dir: Path, timeout: float, *, declared: Sequence[Mapping[str, object]], runner: Runner) -> Ran` | suite 1 本を上限つきで打ち、出力をファイルへ書き、通った・落ちた・超えた・飛ばしたのどれかを返す |
| `log_path` | `src/ndf/core/route/lint.py` | 新設 | `log_path(log_dir: Path, name: str) -> Path` | suite の名前から出力のファイルのパスを作る |
| `verdict` | `src/ndf/core/route/lint.py` | 新設 | `verdict(ran: Sequence[Ran], timeout: float, seconds: float) -> dict[str, Any]` | suite ごとの結果から、結果 JSON（`ok`・`check_failed`・`check_timeout`）を組む |
| `clear_causes` | `src/ndf/core/route/lint.py` | 新設 | `clear_causes(path: Path) -> None` | 原因の記録のファイルを消す。無ければ何もしない |

この設計で足す `Runner` は `Callable[..., subprocess.CompletedProcess[str]]` の別名である。`slots.run_command` と同じ引数（`command`・`cwd`・`timeout`・キーワードの `suites`）を受ける。テストはこれを差し替え、子のプロセスを起動しない。

- `cmd_lint`
  - 事前条件: `a.result`・`a.log_dir`・`a.causes_log` がそろっている（`_parser` が 3 つとも必須にする）
  - 事後条件: 結果 JSON が `--result` のファイルと標準出力の両方にある。`status` が `ok` なら `--causes-log` のファイルは無い
  - 副作用: 設定（`.ndf/project.json`）を読む。suite のコマンドを子のプロセスで起動する。`--log-dir` の下と `--result` へ書く。`--causes-log` を消す
- `run_suites`
  - 事後条件: 返す並びは設定の suite の順で、suite 1 本に 1 件。上限を超えた suite の件は打ち直しの結果で、`retried` が真
  - 副作用: `run_one` を通じて子のプロセスを起動し、出力のファイルを書く
- `run_one`
  - 事後条件: `Ran.log` のファイルに、標準出力と標準エラーをこの順で書いてある（上限を超えたときは、捕まえられた分と、上限を超えたことを書いた最後の 1 行）
  - 副作用: 子のプロセスを 1 つ起動し、`log_path` のファイルを上書きする

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `cmd_lint` | 設定を読めない | `.ndf/project.json` が壊れている | `declared.read_ndf_settings` の `NdfSettingsError` | 止める | `stopped`・`invalid`（「設定 <パス> を読めない」）。終了コードは `invalid` | 何も書かない。設定を直して打ち直せる |
| `cmd_lint` | 静的解析の suite が無い | 設定が無いか、`kind` が `lint` で `command` を持つ suite が 0 本 | `scoped.lint_suites` の空の並び | 既定値で続ける | `ok`（「静的解析の suite が無い」）。終了コード 0 | 原因の記録を消す。プランを組む側が外すので、通常は打たれない |
| `cmd_lint` | 待ちを諦めた・メモリで止めた | テストのスロットの `slots.Stopped` | `run_one` から上がる例外 | 止める | `stopped`・停止理由は `Stopped.cause`、`items` は `Stopped.retired`（cross-refactoring の CLI と同じ形）。落ちた suite として数えない | 原因の記録に触れない。プランの停止理由の表の扱いで打ち直す |
| `cmd_lint` | コマンドを起動できない | 作業場所が消えた・プロセスを作れない（`OSError`） | `run_one` から上がる例外 | 止める | `stopped`・`precondition`（suite の名前と `strerror`） | 原因の記録に触れない。環境を直して打ち直せる |
| `cmd_lint` | 結果・出力のファイルを書けない、原因の記録を消せない | 保存先の権限・空き（`OSError`） | 書き込みと `unlink` | 止める | `stopped`・`precondition`（書けなかったパス） | 消せないまま `ok` にすると、次の落ちを続きとして数えるため止める。打ち直せる |
| `run_one` | 上限を超えた | 検査が止まった・遅い | `runner` が送る `subprocess.TimeoutExpired` | 呼び出し元へ返す（`timed_out` が真の `Ran`） | 出力のファイルの最後に「上限 <秒> 秒を超えた」 | プロセスグループごと止めるのは `slots.run_command` の責務。`run_suites` が 1 回だけ打ち直す |
| `run_one` | コマンドが見つからない | 手元に CLI が無い（終了コード 127） | `CompletedProcess.returncode` | 既定値で続ける（`skipped`） | `items` に `skipped: true` と理由 | 判定は CI に任せる（決定 3） |
| `run_one` | 検査が落ちた | 0 と 127 以外の終了コード（シグナルで止まった子の負の値と 128 以上を含む） | `CompletedProcess.returncode` | 呼び出し元へ返す（`passed` が偽） | `items` に終了コードと出力のファイル | 直す worker（`lint-fix`）へ回る。同じ原因が続いた回数の上限（`ndf route repeat`）で止まる |
| `verdict` | 打ち直しでも上限を超えた | 検査が常に上限より遅い・止まっている | `Ran.timed_out` | 止める | `stopped`・`check_timeout`。`summary` に suite の名前・上限の秒数・上げ方（`test.lint_suite_seconds`） | 直す worker へ回さない。上限を上げるか検査を直して打ち直す（決定 4） |
| `verdict` | 落ちた suite がある | 検査の落ち | `Ran.passed` | 止める | `stopped`・`check_failed`。`summary` に落ちた suite の名前 | 原因の記録に触れない（数えるのは `lint-repeat`） |

### 処理の手順

`verdict` の判定表（上の行から当てる）:

| 打ち直しでも上限を超えた suite | 落ちた suite | 結果 |
| --- | --- | --- |
| 1 本以上 | 問わない | `stopped`・`check_timeout`。落ちた suite も `summary` と `metrics.failed_suites` に並べる |
| 0 本 | 1 本以上 | `stopped`・`check_failed` |
| 0 本 | 0 本 | `ok`（飛ばした suite があっても `ok`） |

`run_suites` の打ち直しの判定表:

| 1 回目 | 2 回目 | suite の結果 |
| --- | --- | --- |
| 通った・落ちた・飛ばした | 打たない | 1 回目の結果 |
| 上限を超えた | 通った・落ちた・飛ばした | 2 回目の結果。`retried: true` と 1 回目の `first_seconds` を残す |
| 上限を超えた | 上限を超えた | 上限を超えた（`timed_out`）。`retried: true` |

- 繰り返しの終わる条件: 1 回目の打ちは suite の数だけ、打ち直しは上限を超えた suite の数だけで、打ち直しの結果は見直さない。1 本の suite は最大 2 回しか打たない
- 計算量の注意: 待ちの最大は「上限 × suite の数 × 2」で、既定（120 秒・このリポジトリの 10 本）では 2400 秒になる。これは検査が止まった異常のときだけ起きる（設計書の「非機能の実現方式」）

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Ran` | 型（frozen な dataclass）。`suite`・`command`・`exit_code`（上限を超えたときは None）・`passed`・`timed_out`・`skipped`・`reason`・`log`・`seconds`・`retried`・`first_seconds` | `src/ndf/core/route/lint.py` | — |
| `LINT_POLICY` | 定数（上限の設定の名前） | `src/ndf/core/route/lint.py` | `"route.lint"` |
| `NOT_FOUND_EXIT` | 定数（コマンドが見つからない終了コード） | `src/ndf/core/route/lint.py` | `127` |
| 上限の秒数 | 設定値 | `contracts/limits/route.lint.json` の `seconds`。設定の `test.lint_suite_seconds` が上書きする | `120` |
| 出力のファイルの名前 | 設定値でなく `log_path` が組む | `--log-dir` の下の `<suite の名前>.log`。名前の `/`・`\`・NUL と先頭の `.` は `_` に置き換える | — |

結果 JSON の `items` と `metrics`:

| 対象 | 形 |
| --- | --- |
| `items` の 1 件 | `{"kind": "lint_run", "suite", "command", "exit_code", "passed", "log", "seconds"}` |
| 打ち直した suite の件 | 上の形に `retried`・`first_seconds` を足す |
| 上限を超えた suite の件 | 上の形から `exit_code` を除き、`timed_out` を足す |
| 飛ばした suite の件 | `{"kind": "lint_run", "suite", "command", "skipped": true, "reason", "log", "seconds"}` |
| `metrics` | `runs`（起動した回数。打ち直しを含む）・`failed_suites`・`timed_out_suites`・`skipped_suites`・`seconds`（`run_suites` の始まりから終わりまでの経過） |
| `check_failed`・`check_timeout` で止まったときの `metrics` | 上に `failed_tests: []` を足す。`ndf route repeat` の `cause_key` は `metrics.failed_tests` を読んで原因のキーを作る（無ければ空と読む）。静的解析の落ちは落ちたテストの id を持たないので、同じ欄を空の並びで置き、`ndf route test` の落ちの結果と読む側から見た形をそろえる |
| テストのスロットで止まったときの `items` | `Stopped.retired` の項目（`retired_from`・`retired_to`）をそのまま並べる。`kind` を持たない（スキーマの必須の条件は下の「結果 JSON のスキーマに足すもの」で緩める） |

上限を超えた suite の件は `exit_code` の欄を持たない。`Ran.exit_code` は None だが、結果 JSON には null を書かず、欄ごと省く。結果のスキーマの `exit_code` は integer のままにし、終了コードが無いことを欄の有無で表すためである（飛ばした suite の件と同じ扱い）。

#### 結果 JSON のスキーマに足すもの

今の仕組みでは、`ndf route` の結果 JSON のスキーマ（`contracts/schemas/io/route.result.schema.json`）は、`items` の要素と `metrics` を閉じている（`additionalProperties: false`）。テストの間に出る結果 JSON は、すべてこのスキーマで確かめる（`tests/conftest.py` の `_checked_emit`）。そのため、この設計では、上の形の結果 JSON を出す前に、次の欄をスキーマへ足し、`items` の要素の必須の条件を変える。足さないと、`tests/route/test_lint.py` が形の誤りで落ちる。

| 場所 | 足す欄 | 型 |
| --- | --- | --- |
| `items[].kind` の enum | `lint_run` | — |
| `items` の要素 | `log` | string（出力のファイルのパス） |
| `items` の要素 | `seconds` | number（その回の経過秒） |
| `items` の要素 | `retried` | boolean |
| `items` の要素 | `first_seconds` | number（1 回目の経過秒） |
| `items` の要素 | `timed_out` | boolean |
| `items` の要素 | `skipped` | boolean |
| `items` の要素 | `reason` | string（飛ばした理由） |
| `items` の要素 | `retired_from`・`retired_to` | string（`Stopped.retired` の項目） |
| `items` の要素の必須 | `required: ["kind"]` を `anyOf: [{"required": ["kind"]}, {"required": ["retired_from", "retired_to"]}]` に置き換える | — |
| `metrics` | `failed_suites`・`timed_out_suites`・`skipped_suites` | array of string（suite の名前） |
| `metrics` | `seconds` | number |

`items` の既にある欄（`suite`・`command`・`exit_code`・`passed`）と `metrics` の `runs`・`failed_tests` は、型を変えずにそのまま使う。

今のスキーマは、`items` の要素に `kind` を必須としている。この設計の決定として、テストのスロットで止まったときの退避の項目に `kind` を足さず、スキーマの必須の条件を上の表のとおりに緩める。退避の項目は `slots.Stopped` が作り、cross-refactoring の CLI と `ndf test-slot` も同じ項目を `kind` なしで `items` に載せているためである（`test-slot.result.schema.json`・`delegate-run.result.schema.json` は `kind` を必須にしていない）。`ndf route` だけで `kind` を足すと、同じ項目の形が CLI ごとに分かれる。必須を外すだけにしないのは、`kind` を書き忘れた通常の項目を形の誤りとして見つけ続けるためである。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 別の単位のプランの `ndf route lint`、cross-refactoring の検証、手元のテスト | マシンの CPU とメモリ | テストのスロット（`slots.run_command` の中の `gate`）が重いコマンドの同時の数を抑える。`declared` に設定の `test.suites` を渡して重さを判定させる | 保存先（`{state_dir}`）はプランの実行ごとに別なので、結果・出力・原因の記録のファイルは共有しない |
| 同じプランの中の 2 つのステップ | — | プランはステップを 1 つずつ打つ | 中断した `ndf route lint` は、打ち直すとすべての suite を 1 回目から打つ。出力のファイルは上書きで、前の回の結果を読まない |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `cmd_lint` | 結果 JSON（1 行） | 標準出力と `--result` のファイル。プランの実行がステップの結果として進行の記録へ残す | suite の出力の本文（ファイルのパスだけを載せる） |
| `run_one` | suite の標準出力と標準エラー | `--log-dir` の下の suite ごとのファイル | 環境変数の値（子へは `slots.run_command` の既定の環境を渡すだけで、書き出さない） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `cmd_lint` | `local_tests.cmd_test`（`ndf route test`） | `src/ndf/core/route/local_tests.py` を読んだ | 使えない。渡されたコマンドを `ndf test-slot run` の子として 1 本打つ形で、suite ごとの合否・上限・打ち直しを持たない。結果ファイルの読み方（`local_tests.read_result`）は `ndf route repeat` の側が使う |
| `suite_timeout` | `limits.seconds`・`means.total_minutes` | `grep -rn "def seconds\|def total_minutes" src/ndf` | 使う。既定値は `limits.seconds(LINT_POLICY)`、上書きは新設の `means.lint_suite_seconds` |
| `run_suites`・`run_one` | `slots.run_command`、cross-refactoring の検証の `_passes`、cross-review の `round_tests` | `grep -rn "run_command\|TimeoutExpired" src/ndf` | `slots.run_command` を使う（スロット・プロセスグループ・上限での停止を持つ）。`_passes` は合否の真偽だけを返し、出力・終了コード・上限超過を区別しないので使えない |
| `log_path` | `ndf.testing.records` などの名前の組み立て | `grep -rn "def .*path\b\|replace(\"/\"" src/ndf/testing` | 使えない。suite の名前からファイル名を作る関数は無い |
| `verdict` | `result.result`・`result.stopped` | `src/ndf/contracts/result.py` を読んだ | 使う。結果 JSON の形の確かめは `result.emit` に任せる |
| `clear_causes` | `repeat.read_keys`・`append_key` | `src/ndf/core/route/repeat.py` を読んだ | 使えない。記録を消す関数は無い。`Path.unlink(missing_ok=True)` で書く |

### 単体テストの観点

すべて `tests/route/test_lint.py` に置き、`runner` を差し替えて子のプロセスを起動せず、実際の時間を待たない。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `cmd_lint` | 2 本の静的解析の suite が通ると `ok` で、`items` が設定の順に 2 件。`kind: test` の suite は打たない（受け入れ条件 2・8）。原因の記録が消える | suite が 0 本で `ok`。suite を 1 本足すと `items` が 1 件増える | 壊れた設定で `invalid`。`slots.Stopped` で停止理由が `Stopped.cause`。`OSError` で `precondition`。原因の記録を消せないと `precondition` |
| `suite_timeout` | `test.lint_suite_seconds` を書いた設定でその値を、差し替えた `runner` が受ける | 書かない設定で `route.lint.json` の値 | — |
| `run_suites` | 上限を超えた suite だけが、すべての suite の後にもう 1 回打たれる | 2 回目に通れば `retried: true` で通ったことになる。3 回目は打たれない。超えていない suite は打ち直されない | 2 回とも超えれば `timed_out` |
| `run_one` | 終了コード 0 で `passed` | 127 で `skipped`、ほかの suite は続けて打つ | 0 と 127 以外で `passed` が偽。`TimeoutExpired` で `timed_out` |
| `log_path` | 名前どおりのファイル | `/` や先頭の `.` を含む名前が `--log-dir` の外へ出ない | — |
| `verdict` | 落ちた suite の名前が `summary` と `metrics.failed_suites` に載る | 落ちた suite と上限を超えた suite が両方あると `check_timeout` を選ぶ | — |
| `clear_causes` | 記録があれば消える | 記録が無くても例外を上げない | — |

## 静的解析の suite の選び方（`ndf.testing.scoped`）

満たす決定: 決定 2・5、受け入れ条件 2・7・8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `lint_suites` | `src/ndf/testing/scoped.py` | 新設 | `lint_suites(test: Mapping[str, Any]) -> list[LintSuite]` | 設定の `test` のセクションから、`kind` が `lint` で `name` と `command` が空でない文字列の suite を設定の順に返す |

- `lint_suites`
  - 事後条件: `scope_command` は読まない（決定 2）。`kind` を省いた suite と `kind: test` の suite は含まない（`weight.is_test_suite` の逆）。形の違う要素は読まない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `lint_suites` | 形の違う値 | `suites` が並びでない・要素が辞書でない・`name` か `command` が文字列でない | 関数の中の型の確かめ | 既定値で続ける（その要素を読まない） | 出さない。設定の形の確かめは `project.schema.json` が持つ | 副作用が無いので、何度呼んでも同じ |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `LintSuite` | 型（frozen な dataclass）。`name`・`command` | `src/ndf/testing/scoped.py` | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `lint_suites` | `scoped.suite_of`、`means._test_suites`、cross-refactoring の検証の `suites` | `grep -rn "is_test_suite\|kind.*lint" src/ndf` | 使えない。`suite_of` は `scope_command` に `{paths}` を持つ suite だけを返し、`_test_suites` はテストの suite だけを返す。`kind` の判定は `weight.is_test_suite` を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `lint_suites` | `kind: lint` の suite だけを設定の順に返す | `kind` を省いた suite を含めない。`suites` が無い・空で空の並び | `command` が無い要素、辞書でない要素を読まない |

## suite 1 本ごとの上限の読み方（`ndf.testing.means`）と設定の形

満たす決定: 決定 4、受け入れ条件 2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `lint_suite_seconds` | `src/ndf/testing/means.py` | 新設 | `lint_suite_seconds(project: Mapping[str, Any]) -> float \| None` | 設定の `test.lint_suite_seconds` が正の数なら返し、無いか 0・負・数でない（`bool` を含む）なら None を返す |

`means.py` には、これまでどおりファイルを読まない純粋な関数だけを置く。この設計では、上限の設定（`route.lint.json`）の既定値へ切り替える処理を `lint.suite_timeout` に置く。前例の `total_minutes` と同じ分け方である。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `lint_suite_seconds` | 形の違う値 | 文字列・0・負の数・真偽値 | 関数の中の型と値の確かめ | 既定値で続ける（None） | 出さない。設定の形の確かめが `minimum` で落とす | 副作用が無い |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `test.lint_suite_seconds` | 設定値（整数、1 以上、省略可）。説明は「静的解析の suite 1 本ごとの手元の上限（秒。#5007）。書かなければ NDF の既定（route.lint）」 | `contracts/schemas/ndf-settings/project.schema.json` の `$defs.Test.properties` と、そのコピーの `skills/development-workflow/schemas/project.schema.json` | 省略（NDF の既定 120 秒） |
| `route.lint` | 上限の設定（`summary`・`seconds`・`read_by: ["ndf.core.route.lint"]`） | `contracts/limits/route.lint.json` | `seconds: 120` |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `lint_suite_seconds` | `300` で 300.0 | キーが無い・`test` が無いで None | `0`・`-1`・`"60"`・`true` で None |

## プランを組む処理（`ndf route render`・工程からの起動・単位の再開）

満たす決定: 決定 1・5、受け入れ条件 1・5・6・7・8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `expanded` | `src/ndf/core/route/__init__.py` | 変更 | `expanded(t: Template, *, local_tests: bool = True, lint: bool = True) -> dict[str, Any]` | `lint` が偽なら `LINT_STEPS` も外す。手元のテストのステップと一緒に 1 回の `without_steps` で外す |
| `rendered` | `src/ndf/core/route/__init__.py` | 変更 | `rendered(t: Template, given: Mapping[str, Value], *, local_tests: bool = True, lint: bool = True) -> tuple[dict[str, Any], list[str]]` | `lint` を `expanded` へ渡す |
| `render` | `src/ndf/core/route/__init__.py` | 変更 | `render(t: Template, given: Mapping[str, Value], *, local_tests: bool = True, lint: bool = True) -> dict[str, Any]` | `lint` を `rendered` へ渡す |
| `kinds_of` | `src/ndf/core/route/__init__.py` | 変更 | `kinds_of(t: Template, local_tests: bool, *, lint: bool = True) -> list[str]` | `lint` を `expanded` へ渡し、`rendered` が返す作業の並びと同じ展開から取る |
| `_declared_test` | `src/ndf/core/route/__init__.py` | 新設（`_declared_ci_only` を置き換える） | `_declared_test(values: Mapping[str, Value]) -> dict[str, object]` | 埋める先のリポジトリ（`repo`、無ければ打った場所）の設定の `test` のセクションを返す |
| `_write_plan` | `src/ndf/core/route/__init__.py` | 変更（シグネチャは変えない） | `_write_plan(a: argparse.Namespace) -> tuple[Template, Path]` | `_declared_test` の 1 回の読みから `local`（`not scoped.ci_only(test)`）と `lint`（`bool(scoped.lint_suites(test))`）を求め、`render` と `work_values` へ渡す |
| `work_values` | `src/ndf/core/route/__init__.py` | 変更 | `work_values(t: Template, given: Collection[str], values: Mapping[str, Value], local_tests: bool, lint: bool) -> Optional[dict[str, Any]]` | `lint` を `worker_kinds.plan_values` へ渡す |
| `has_lint_suites` | `src/ndf/progress/invoke.py` | 新設 | `has_lint_suites(project: Mapping[str, Any]) -> bool` | 設定の中身に静的解析の suite が 1 本以上あるかを返す（同じファイルの `ci_only(project)` と同じく `test` のセクションを取り出して `scoped.lint_suites(test)` へ渡す） |
| `PreparedPlan` | `src/ndf/progress/invoke.py` | 変更 | `PreparedPlan(template, values, local_tests, lint: bool, released=None, uses_released=None)` | 組んだ値に静的解析のステップを含めるかを持つ |
| `prepare_plan` | `src/ndf/progress/invoke.py` | 変更（シグネチャは変えない） | `prepare_plan(run: StageRun, work_dir: Path, cwd: Path) -> Optional[PreparedPlan]` | `has_lint_suites(project)` を求め、`kinds_of`・`write_values`・`PreparedPlan` へ渡す |
| `_prepared` | `src/ndf/progress/invoke.py` | 変更（シグネチャは変えない） | `_prepared(run: StageRun, work_dir: Path, cwd: Path) -> PreparedPlan` | 保存した `values.json` の `lint` で `PreparedPlan` を組む（再開で設定を読み直さない） |
| `plan_path` | `src/ndf/progress/invoke.py` | 変更（シグネチャは変えない） | `plan_path(run: StageRun, work_dir: Path, cwd: Path) -> Path` | `render`・`rendered` へ `lint=ready.lint` を渡す |
| `VALUES_SHAPE`・`write_values` | `src/ndf/contracts/worker_kinds.py` | 変更 | `write_values(state_dir: Path, plan: str, values: Mapping[str, Any], inputs: Mapping[str, Any], local_tests: bool, lint: bool, released: Optional[Recorded] = None) -> None` | `values.json` に `lint`（真偽値）を足して書く。`VALUES_SHAPE` と、そこから作る `PLAN_SHAPE` に `"lint": bool` を足す |
| `plan_values` | `src/ndf/contracts/worker_kinds.py` | 変更 | `plan_values(plan: str, values: Mapping[str, Any], local_tests: bool, lint: bool) -> dict[str, Any]` | 単発のプランに持たせる値に `lint` を足す |
| `hand_plan_values` | `src/ndf/contracts/worker_kinds.py` | 変更（シグネチャは変えない） | `hand_plan_values(state_dir: Path, raw: Mapping[str, Any]) -> bool` | プランが持つ `lint` を `write_values` へ渡す |
| `resume_of` | `src/ndf/progress/units_flow.py` | 変更 | `resume_of(state: RoundState, head: str, local_tests: bool, *, lint: bool) -> Resume` | HEAD が動いた単位を流し直す始まりを、手元のテストがあれば `test`、無く静的解析があれば `lint`、どちらも無ければ `push` にする |
| `Context`・`_unit_context` | `src/ndf/progress/units_invoke.py` | 変更 | `Context` に `lint: bool` を `local_tests` の後ろに足す | `_unit_context` が `local_tests` と同じ `test` のセクションから `lint` を求める |
| `_start_unit` | `src/ndf/progress/units_invoke.py` | 変更（シグネチャは変えない） | 既存のまま | `resume_of` へ `lint=ctx.lint` を渡す（2 か所） |

- `expanded`
  - 事後条件: `lint` が偽のとき、組んだプランは静的解析のステップの無い今の `impl.json` から組んだプランと一致する。ステップの並びも、各ステップの辞書（ルートを含む）も一致する（受け入れ条件 7）
  - 事後条件: `LINT_STEPS` へ向かうルートは、`without_steps` がそのステップの通常の行き先へ付け替える。行き先は `lint` → `push`、`lint-reviewed` → `push-reviewed`、`lint-fixed` → `push-fixed` である
- `_prepared`
  - 事前条件: `values.json` が `VALUES_SHAPE` の形を持つ。`lint` の無い前のバージョンの `values.json` は、`values_of` が None を返し、`prepare_plan` が組み直す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_declared_test` | 設定を読めない | 壊れた `.ndf/project.json` | `declared.test_section` | 既定値で続ける（空のセクション。今の `_declared_ci_only` と同じ） | 出さない。静的解析のステップを外して組む | 設定を直して組み直せる |
| `has_lint_suites` | 形の違う設定 | `test` が辞書でない | 関数の中の型の確かめ | 既定値で続ける（偽） | 出さない | 副作用が無い |
| `_prepared` | 前のバージョンの `values.json` | `lint` のキーが無い | `values_of` の形の確かめ | 既定値で続ける（`prepare_plan` で組み直す） | 出さない | 組み直した値で上書きする。NDF は利用者に広く使われる前の段階で、前のバージョンとの互換を持たない方針なので、前の形は読まない |
| `resume_of` | 始まりのステップがプランに無い | 単位の作業場所とスプリントの作業場所で設定の静的解析の suite が違う | プランの実行が始まりのステップを探す所 | 呼び出し元へ返す。今は、手元のテストの有無が 2 つの作業場所で食い違い、始まりの `test` がプランに無いとき、プランの実行は「<プラン名> に test は無い」という誤り（`PlanError`）で止まる。この設計では、始まりの `lint` がプランに無いときも同じ扱いにする | プランの実行が、渡された始まりのステップ `lint` をプランの中に見つけられずに止まる。止まり方は、始まりの `test` が無いときのこれまでの止まり方と同じで、この設計では変えない | 設定をそろえて打ち直す |

### 処理の手順

`resume_of` の流し直しの始まり（HEAD が動いたとき）:

| 手元のテスト（`local_tests`） | 静的解析の suite（`lint`） | 始まり |
| --- | --- | --- |
| ある | 問わない | `test`（`test` → `base-merge` → `lint` の順に通るので、静的解析も走る） |
| 無い | ある | `lint` |
| 無い | 無い | `push`（今と同じ） |

HEAD が動いていないときの始まり（`push`）と、ほかの行の判定は変えない。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `kinds_of`・`rendered` | `local_tests` と `lint` の 4 通りの組で、`rendered` が返す作業の並びが `kinds_of` と一致する。`lint` が偽なら `lint-fix` を含まない | — | — |
| `expanded`・`render` | CI テストの設定と静的解析の suite で組むと、3 つの push の直前が `lint`・`lint-reviewed`・`lint-fixed`（受け入れ条件 1）。`test`・`test-all`・`ci-local` が無い（受け入れ条件 8） | 静的解析の suite が無い設定で組んだプランが、静的解析のステップの無いテンプレートから組んだプランと一致する（受け入れ条件 7）。CI テストの設定が無く静的解析がある設定で、静的解析と手元のテストの両方のステップがある（受け入れ条件 6） | — |
| `_write_plan` | 単発の入口で、設定から `lint` を求めて組む | 単発と工程の入口で、同じ設定から同じプランになる | 壊れた設定で静的解析のステップを外す |
| `prepare_plan`・`_prepared`・`plan_path` | 工程から組んだプランに静的解析のステップがある | 保存した `values.json` の `lint` が偽なら、再開の前に設定へ suite を足しても静的解析のステップを足さない | `lint` の無い `values.json` を組み直す |
| `write_values`・`plan_values`・`hand_plan_values` | `values.json` に `lint` が書かれ、`values_of` が読める | 単発のプランの `PLAN_KEY` に `lint` がある | `lint` の無い `values.json` を `values_of` が None にする |
| `resume_of` | 上の表の 3 行 | HEAD が動いていなければ `push` のまま | — |

## 実装のプランのテンプレートと共有のステップ

満たす決定: 決定 1、受け入れ条件 1・3・5

この構成要素は JSON の定義だけで、関数を持たない。

### 内部のデータと定数

`contracts/templates/parts/steps.json` に足す共有のステップ:

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `lint` | 共有のステップ | `parts/steps.json` | `run`: `["ndf", "route", "lint", "--result", "{state_dir}/lint.json", "--log-dir", "{state_dir}/lint-logs", "--causes-log", "{state_dir}/lint-causes.jsonl"]`、`on_cause`: `{"check_failed": "lint-repeat"}`、`verifies`: `["lint-fix"]`。`next` は持たない（並びの次の push へ進む） |
| `lint-repeat` | 共有のステップ | `parts/steps.json` | `run`: `["ndf", "route", "repeat", "--result", "{state_dir}/lint.json", "--log", "{state_dir}/lint-causes.jsonl"]`、`next`: `lint-fix` |
| `lint-fix` | 共有のステップ | `parts/steps.json` | `run`: `["{{worker}}", "lint-fix"]`、`next`: `lint` |

`contracts/templates/impl.json` の並びと上書き（設計書の「実装のプランのステップ」の表を、ステップの定義へ下ろしたもの）:

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `lint` | ステップ（`{"use": "lint"}`） | `impl.json` の `base-merge` と `push` の間 | 共有の定義のまま |
| `lint-reviewed` | ステップ（`{"use": "lint", "id": "lint-reviewed"}`） | `review` と `push-reviewed` の間 | 共有の定義のまま。`review` の通常の行き先は並びの次なので、上書きは要らない |
| `lint-fixed` | ステップ（`{"use": "lint", "id": "lint-fixed"}`） | `ci-local` と `push-fixed` の間 | 共有の定義のまま |
| `lint-repeat`・`lint-fix` | ステップ（`{"use": "lint-repeat"}`・`{"use": "lint-fix"}`） | `fix-push` の前。並びの順に進んで入る場所ではなく、ルートからだけ入る。どちらも `next` を持つので、並びの次へは進まない | 共有の定義のまま |
| `base-merge` | 上書き | `{"use": "base-sync", "id": "base-merge", "next": "lint"}` | `next`: `lint` |
| `fix-push`・`fix-base`・`base-sync` | 上書き | `{"use": "<名前>", "next": "lint"}` | `next`: `lint` |
| `ci-fix-lint-before-review` | 上書き | 既にある `next` を変える | `next`: `lint` |
| `ci-local-before-review` | 上書き | `next` を足す | `next`: `lint` |
| `ci-local` | 上書き | 既にある `next` を変える | `next`: `lint-fixed` |
| `mark-unresolved` | 上書き | 既にある `next` を変える | `next`: `lint-reviewed` |

この設計では、共有のステップの `base-sync`・`fix-base`・`fix-push`・`ci-local` の `next: push` は変えない。設計・マージ・確定仕様化のテンプレートも同じ定義を使っており、それらのプランに `lint` は無いからである（決定 1）。`check_timeout` へのルートはどのステップにも書かない。停止理由の表の `route: human` で人へ戻る。

### 単体テストの観点

`tests/route/test_flows.py` で、組んだプランをたどって確かめる。

| 対象 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `impl.json` | 落ちる suite の結果を与えると `lint` → `lint-repeat` → `lint-fix` → `lint` と進み、通るまで `push` を打たない（受け入れ条件 3） | `review`・`mark-unresolved`・`ci-local`（プランから外れたときは `ci-fix`）・`ci-local-before-review`（プランから外れたときは `ci-fix-before-review`）・`fix-push`・`fix-base`・`base-sync`・`ci-fix-lint-before-review` から push へ向かうルートが、CI テストの設定がある・無いの両方で静的解析のステップを通る（受け入れ条件 5） | 静的解析のステップが `check_timeout` へのルートを持たない |
| `parts/steps.json` | 設計・マージのテンプレートで組んだプランの `base-sync`・`fix-base`・`fix-push` の行き先が `push` のまま | — | — |

## 同じ原因の続きの数え方（`ndf route repeat`）

満たす決定: 決定 6、受け入れ条件 4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `cause_key` | `src/ndf/core/route/repeat.py` | 変更（シグネチャは変えない） | `cause_key(found: Mapping[str, Any]) -> Optional[str]` | 落ちた suite の集まりが空でなければ、キーを `[種類, 落ちたテストの集まり, 落ちた suite の集まり]` にする。空なら今と同じ 2 要素 |
| `_failed_suites` | `src/ndf/core/route/repeat.py` | 新設 | `_failed_suites(found: Mapping[str, Any]) -> list[str]` | 結果 JSON の `metrics.failed_suites` を文字列の並びで返す。無いか形が違えば空 |

変える前と後の `cause_key`:

| 入力 | 変える前 | 変えた後 |
| --- | --- | --- |
| `metrics.failed_suites` が無い・空（手元のテストと CI の落ち） | `["test_failed", [...]]` | 同じ |
| `metrics.failed_suites` が `["lint", "ndf-contracts"]` | `["check_failed", []]` | `["check_failed", [], ["lint", "ndf-contracts"]]`（並びは整列する） |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_failed_suites` | 形の違う値 | `metrics` か `failed_suites` が辞書・並びでない | 関数の中の型の確かめ | 既定値で続ける（空。今と同じキー） | 出さない | 副作用が無い |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_failed_suites` | `local_tests.failed_tests_in`・`local_tests._metrics_of` | `src/ndf/core/route/local_tests.py` を読んだ | 形は同じだが読むキーが違う。`failed_tests_in` に suite の名前を入れると、その値をテストの id として読む処理が、suite の名前をファイルとして扱う（決定 6）。`_metrics_of` は private なので、同じ 2 行を `repeat.py` に書く |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `cause_key` と `ndf route repeat` | 同じ suite が続けて落ちた結果を渡すと、同じ原因が続いた回数の上限を超えた回で `fix_limit` になり、`summary` に suite の名前が入る | 落ちた suite の集まりが変わると 1 回目として数え直す。`ndf route lint` が通った後に同じ suite が 1 回落ちても 1 回目 | `failed_suites` の無い結果のキーが今と同じ |

## 停止理由の種類 `check_timeout`

満たす決定: 決定 4

この構成要素は JSON の定義だけで、関数を持たない。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `check_timeout` | 停止理由の種類 | `contracts/causes/check_timeout.json` | `meaning`: 「静的解析の suite が、自動の打ち直しでも時間の上限を超えた。直す作業では通らないので人へ戻る」、`std_type`: `timeout`、`exit`: `failed`、`route`: `human`、`retry`: null |
| コントラクトのバージョン | 設定値 | `contracts/version.json` の `history` | 1 つ上げ、`scripts/check-ndf-contracts.py` が示す今の指紋の行を末尾へ足す |

### 単体テストの観点

| 対象 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `check_timeout.json` | `ndf route lint` の `check_timeout` の結果が `result.emit` の確かめを通る | — | 組んだプランで `check_timeout` を受けたステップが次へ進まずに止まる（`test_flows.py`） |

## 直す worker の作業（`lint-fix`）

満たす決定: 決定 1、受け入れ条件 3

この構成要素は JSON の定義と定数の追加だけで、関数のシグネチャと責務を変えない。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `lint-fix` | 作業の種類 | `contracts/worker/kinds.json` | `work`: `修正`、`summary`: 「プランの保存先（起動指示の state_dir）の lint.json の items と、log が指す suite ごとの出力を読んで静的解析の落ちを直し、作業場所でコミットする。検査は打ち直さない。`.ndf/` 以下の設定（`.ndf/project.json` の `test.suites` など）は書き換えない。suite を外す・緩めると、落ちた検査を直さずに通せてしまうためである。入力 unit_file があれば、そのファイルを読んで単位の範囲に従う」、`skills`: `[]`、`excerpt`: null、`inputs`: `["branch"]`、`optional_inputs`: `["unit_file"]`、`cwd`: `worktree`、`outputs`: `[]` |
| `CHECK_FIXES` | 定数 | `src/ndf/core/plan/model.py` | `frozenset({"fix", "ci-fix", "lint-fix"})`。この一覧の作業は、2 回目以降に起動するとき、その直前に止まった停止理由（`lint-fix` では `check_failed`）を worker へ渡す打ち直しの理由（`transition_decide.retry_reason` が返す値）にする。かかった費用は、実装の工程に割り当てた予算の手戻りとして数える（#2944）。`lint-fix` を足すのは、`fix`・`ci-fix` と同じ扱いにするためである |
| 工程 `fix` の作業の並び | 設定値 | `contracts/domains/launch-experiments.json` の `id: fix` の行の `launches.worker` | `["fix", "ci-fix", "lint-fix", "fix-push", "fix-base"]`。`retries` は既に `check_failed` を持つ |

この構成要素のための単体テストは足さない。この設計では定数と表へ値を足すだけで、引き上げの理由を決める関数（`transition_decide.retry_reason`）と割り付けを渡す関数は変えないためである。

次の 2 つは、既にあるコントラクトの検査（`scripts/check-ndf-contracts.py`）とテンプレートの検査（`template_errors`）が見る。

- `kinds.json` の形
- テンプレートが使う作業の名前が `kinds.json` にあること

## 単位の経路の外すステップ（`CI_STEPS`）

満たす決定: 決定 1、受け入れ条件 5・7

この構成要素は定数の追加だけである。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `CI_STEPS` | 定数 | `src/ndf/progress/units_invoke.py` | 今の並びの `push-fixed` の前に `lint-fixed` を足す。`lint-fixed` は `ci-local`（プランから外れたときは `ci-fix`）からしか行かず、待つチェックが無い単位ではどこからも行かないステップになるため |

### 単体テストの観点

| 対象 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `CI_STEPS` | 待つチェックが無い単位のプランに `lint-fixed` が無く、`lint` と `lint-reviewed` は残る（`test_invoke_per_unit.py`） | 待つチェックがある単位では `lint-fixed` が残る | — |

## 手順書

満たす決定: 決定 1、受け入れ条件 9

この構成要素は文書だけで、関数を持たない。文言のテストは書かない（リポジトリの決まり）。差分はレビューで見る。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 「テストを CI に寄せる」の 2 項目め | 手順書の本文 | `skills/development-workflow/SKILL.md` | 静的解析の suite のコマンドを `ndf route test "<静的解析のコマンド>"` の形で自分で渡す手順を消す。代わりに、実装のプランが単位の PR の 3 つの push の前に設定の `kind: lint` の suite を手元で走らせること、上限は `test.lint_suite_seconds` で上げられることを書く |
| CI テストの設定があるときの段落の「静的解析は手元で走らせてよい」 | 手順書の本文 | `agents/worker.md` | 静的解析は push の前にプランが走らせると書き直す。落ちたときに起動される `lint-fix` は、静的解析のコマンドを自分で選ばずに、プランの結果（`lint.json`）と suite ごとの出力を読む。直すのはコードと文書で、`.ndf/` 以下の設定（`test.suites` など）は書き換えないと、`lint-fix` の説明に書く |
