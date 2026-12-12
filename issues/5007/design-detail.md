# #5007 の詳細設計: 単位の PR を push する前に設定の静的解析を手元で通す

設計書 [issue-5007-design.md](./issue-5007-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるため、設計書に畳まずに別ファイルにした。言葉の意味は設計書の「今の姿」の表にある。そのうち題にも使う「単位の PR」は、スプリントの作業をレビューの単位に分けたうちの 1 つを載せ、スプリントブランチへ出す PR で、実装のプランが作る。

## 地図

触るファイルの構成（`*` は新設）:

```text
plugins/ndf/
├── agents/worker.md
├── docs/contracts/commands.md
├── docs/contracts/exit-codes.md
├── docs/contracts/index.md
├── contracts/
│   ├── causes/check_timeout.json *
│   ├── domains/launch-experiments.json
│   ├── limits/route.lint.json *
│   ├── limits/procs.stop-test.json
│   ├── limits/supervise.run-step.json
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
│   ├── testing/slots.py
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
| `src/ndf/core/route/lint.py` | 新設 | `ndf route lint` の本体で、設定の静的解析の suite を打ち、合否を結果 JSON にする | `ndf.testing.scoped`・`means`・`slots`・`declared`、`ndf.contracts.result`・`limits`、`ndf.adapters.git` | モジュール `ndf.core.route.lint`、型 `Ran`・`Key`・`Reused` | 新設: `cmd_lint`・`suite_timeout`・`step_budget`・`run_suites`・`run_one`・`next_run_dir`・`log_path`・`tree_state`・`stamp_of`・`passed_before`・`write_stamp`・`prune_runs`・`verdict`・`reused_result`・`clear_causes`・`stop_on_sigterm`・`stop_leftover` |
| `src/ndf/core/route/__init__.py` | 変更 | プランを組み、`ndf route` のサブコマンドを受ける | `lint`・`ndf.testing.scoped`・`declared` | モジュール `ndf.core.route` | 新設: 定数 `LINT_STEPS`・`RESTART_STEPS`、`_declared_test`（`_declared_ci_only` を置き換える）・`restart_step`。変更: `expanded`・`rendered`・`render`・`kinds_of`・`work_values`・`_write_plan`・`_parser` |
| `src/ndf/core/route/repeat.py` | 変更 | 同じ原因のキーを作り、続いた回数を数える | `local_tests` | モジュール `ndf.core.route.repeat` | 新設: `_failed_suites`。変更: `cause_key` |
| `src/ndf/testing/scoped.py` | 変更 | 設定の suite からコマンドを選ぶ | `weight` | モジュール `ndf.testing.scoped`、型 `LintSuite` | 新設: `lint_suites`（`test.lint_ci_only_suites` に名前のある suite を除く。決定 9） |
| `src/ndf/testing/means.py` | 変更 | 設定の値を読む純粋な関数を置く | `scoped`・`weight` | モジュール `ndf.testing.means` | 新設: `lint_suite_seconds`・`lint_advisory_suites` |
| `src/ndf/testing/slots.py` | 変更 | 重いコマンドをスロットの下で打つ | — | モジュール `ndf.testing.slots` | 変更: `run_command` に省略可の引数 `on_start`（起動した直後の `Popen` を渡して呼ぶ。既定は None） |
| `src/ndf/contracts/worker_kinds.py` | 変更 | プランを組む値（`values.json`）を読み書きする | `worker_paths` | モジュール `ndf.contracts.worker_kinds` | 新設: 定数 `OPTIONAL_FLAGS`。変更: `write_values`・`values_of`・`plan_values`・`plan_values_error`・`hand_plan_values` |
| `src/ndf/core/plan/model.py` | 変更 | プランの形と修正の作業の一覧を持つ | — | モジュール `ndf.core.plan.model` | 変更: 定数 `CHECK_FIXES` |
| `src/ndf/progress/invoke.py` | 変更 | 工程からプランを組んで流す | `ndf.core.route`・`ndf.testing.scoped` | モジュール `ndf.progress.invoke`、型 `PreparedPlan` | 新設: `has_lint_suites`。変更: `PreparedPlan`・`prepare_plan`・`_prepared`・`plan_path`・`plan_argv` |
| `src/ndf/progress/units_invoke.py` | 変更 | 単位ごとに実装のプランを流す | `ndf.core.route`・`units_flow`・`ndf.testing.scoped` | モジュール `ndf.progress.units_invoke`、型 `Context` | 変更: 定数 `CI_STEPS`、`Context`・`_unit_context`・`_start_unit` |
| `src/ndf/progress/units_flow.py` | 変更 | 単位の打ち直しの始まりを決める | `ndf.core.route` | モジュール `ndf.progress.units_flow` | 変更: `resume_of` |
| `contracts/templates/impl.json` | 変更 | 実装のプランのステップとルート | `parts/steps.json` | — | — |
| `contracts/templates/parts/steps.json` | 変更 | 共有のステップの定義 | — | — | — |
| `contracts/worker/kinds.json` | 変更 | worker の作業の種類 | — | — | — |
| `contracts/limits/route.lint.json` | 新設 | suite 1 本ごとの上限の既定値 | — | — | — |
| `contracts/limits/supervise.run-step.json` | 変更 | ステップ全体の上限の既定値。`ndf route lint` が全体の秒数として読むので、`read_by` に `ndf.core.route.lint` を足す | — | — | — |
| `contracts/limits/procs.stop-test.json` | 変更 | 打ち切ったテストのプロセスの組の回収の猶予。`ndf route lint` が取り置きの秒数として読むので、`read_by` に `ndf.core.route.lint` を足す | — | — | — |
| `docs/contracts/exit-codes.md`・`docs/contracts/index.md` | 変更（生成物） | 停止理由の表と、ページごとの件数。停止理由の種類 `check_timeout` を足すと変わるので、`ndf check --write-spec` で作り直す | `contracts/causes/` | — | — |
| `contracts/causes/check_timeout.json` | 新設 | 停止理由の種類 `check_timeout` | — | — | — |
| `contracts/schemas/io/route.result.schema.json` | 変更 | `ndf route` の結果 JSON の形に、`lint_run` の項目と静的解析の計測値を足す（下の「結果 JSON のスキーマに足すもの」） | — | — | — |
| `contracts/schemas/io/route.args.schema.json`・`docs/contracts/commands.md` | 変更（生成物） | `ndf route` の引数の形とサブコマンドの一覧。手で書かず、`_parser` と結果のスキーマを直した後に `ndf check --write-spec` で作り直す | `_parser`・`route.result.schema.json` | — | — |
| `contracts/schemas/ndf-settings/project.schema.json` | 変更 | 設定の形に `test.lint_suite_seconds`・`test.lint_advisory_suites`・`test.lint_ci_only_suites` を足す | — | — | — |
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

満たす決定: 決定 2・3・4・5・7・8、受け入れ条件 1・2・3・6・8

### 関数の仕様

このセクションの「止める suite」は、落ちたら push を止める suite（設定の `test.lint_advisory_suites` に名前の無い suite）を指す。「止めない suite」は、そこに名前のある suite を指す。どちらも時間切れで止めるという意味ではない。

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `cmd_lint` | `src/ndf/core/route/lint.py` | 新設 | `cmd_lint(a: argparse.Namespace, *, runner: Runner = slots.run_command, clock: Callable[[], float] = time.monotonic, probe: Probe = tree_state) -> int` | 設定を読み、同じ内容の合格があれば使い、無ければ suite を打つ。結果 JSON を `--result` と打った回のディレクトリへ書いて標準出力へ出し、通れば原因の記録を消して印を残す |
| `suite_timeout` | `src/ndf/core/route/lint.py` | 新設 | `suite_timeout(project: Mapping[str, Any]) -> float` | suite 1 本の上限の秒数を、設定の上書きか `route.lint` の値から返す |
| `step_budget` | `src/ndf/core/route/lint.py` | 新設 | `step_budget() -> float` | ステップ全体の上限の秒数（プランと同じ上限の設定 `supervise.run-step`）から、取り置きの秒数を引いて返す。取り置きは、打ち切った suite の回収の猶予（`procs.stop-test` の `seconds`）と、CLI の起動と結果の書き出しの分（`route.lint.json` の `margin`。`limits.value(LINT_POLICY, "margin")` で読む）の和である。0 より小さければ 0 |
| `run_suites` | `src/ndf/core/route/lint.py` | 新設 | `run_suites(suites: Sequence[scoped.LintSuite], cwd: Path, run_dir: Path, timeout: float, *, deadline: float, clock: Callable[[], float], advisory: frozenset[str], declared: Sequence[Mapping[str, object]], runner: Runner) -> list[Ran]` | 打つ順は 3 段である。(1) 止める suite を設定の順に 1 回ずつ。(2) 上限を超えた止める suite だけを設定の順にもう 1 回。(3) 止めない suite を設定の順に 1 回ずつ（打ち直さない）。suite ごとの最後の結果を設定の順に並べて返す。`deadline`（`clock` の時刻）を過ぎる suite は打たない |
| `run_one` | `src/ndf/core/route/lint.py` | 新設 | `run_one(suite: scoped.LintSuite, index: int, cwd: Path, run_dir: Path, timeout: float, *, advisory: bool, declared: Sequence[Mapping[str, object]], runner: Runner) -> Ran` | suite 1 本を上限つきで打ち、出力をファイルへ書き、通った・落ちた・超えた・飛ばしたのどれかを返す |
| `next_run_dir` | `src/ndf/core/route/lint.py` | 新設 | `next_run_dir(log_dir: Path) -> Path` | `--log-dir` の下に、既にある番号の最大に 1 を足した 3 桁の番号のディレクトリを作って返す |
| `log_path` | `src/ndf/core/route/lint.py` | 新設 | `log_path(run_dir: Path, index: int, name: str) -> Path` | 設定の順の番号と suite の名前から出力のファイルのパスを作る |
| `tree_state` | `src/ndf/core/route/lint.py` | 新設 | `tree_state(cwd: Path, *, git_of: Callable[[Path], Git] = Git) -> Optional[str]` | 作業場所に未コミットの変更が無ければ HEAD の木の id を返す。変更があるか git を打てなければ None。木の id は `Git.run("rev-parse", "--verify", "HEAD^{tree}")` で得る。`Git.rev_parse` は参照の後ろに `^{commit}` を足してコミットへ解決するので、木には使えない（`HEAD^{tree}^{commit}` は終了コード 1 で失敗する） |
| `stamp_of` | `src/ndf/core/route/lint.py` | 新設 | `stamp_of(tree: Optional[str], suites: Sequence[scoped.LintSuite], timeout: float) -> Optional[Key]` | 印と比べる鍵（木の id・上限の秒数・suite の名前とコマンドの並び）を返す。`tree` が None なら None |
| `passed_before` | `src/ndf/core/route/lint.py` | 新設 | `passed_before(log_dir: Path, key: Key, advisory: frozenset[str]) -> Optional[Reused]` | 印のファイル（`<log-dir>/passed.json`）が同じ鍵を持つとき、印が指す回のディレクトリの `lint.json` を読む。今の設定で止める suite（`advisory` に無い名前）が、その `items` ですべて `passed` が真か `skipped_by: not_found` なら、回のディレクトリと止めない suite の落ち・上限超えの名前（`Reused`）を返す。印か `lint.json` が無い・鍵が違う・止める suite に落ちた・上限を超えた・`skipped_by: budget`・`items` に無い（期限で打たなかった）ものがある・読めないなら None |
| `write_stamp` | `src/ndf/core/route/lint.py` | 新設 | `write_stamp(log_dir: Path, key: Optional[Key], run_dir: Path, *, ok: bool) -> None` | 結果が `ok` の回は、鍵と回のディレクトリだけを印のファイルへ書く。suite ごとの結果は写さない（正本は回のディレクトリの `lint.json`）。`key` が None か `ok` でない回では印のファイルを消す |
| `prune_runs` | `src/ndf/core/route/lint.py` | 新設 | `prune_runs(log_dir: Path, keep: Sequence[Path], *, limit: Optional[int]) -> None` | `--log-dir` の下の回のディレクトリを消す。`limit` が None なら `keep` 以外をすべて消す。数なら、新しい順に `limit` 個と `keep` を残し、それ以外を消す。新しい回のディレクトリを作るたびに `limit=KEEP_RUNS` で、結果が `ok` の回に `limit=None` で呼ぶ。消せなかったものは残し、例外を上げない（次の回に消し直す） |
| `verdict` | `src/ndf/core/route/lint.py` | 新設 | `verdict(ran: Sequence[Ran], run_dir: Path, timeout: float, seconds: float, *, unrun: Sequence[str]) -> dict[str, Any]` | suite ごとの結果から、結果 JSON（`ok`・`check_failed`・`check_timeout`）を組む。`summary` の先頭に `run_dir` を書く。時間切れの止める suite のうち `Ran.capped` が真のもの（残りに合わせて縮めた上限で時間切れになったもの）と `unrun` は、全体の上限に当たったとして案内する |
| `reused_result` | `src/ndf/core/route/lint.py` | 新設 | `reused_result(got: Reused, key: Key) -> dict[str, Any]` | 合格を使う回の結果 JSON を組む。止めない suite の落ちと上限超えの名前を `metrics.advisory_failed_suites` と `summary` に、走った回の `verdict` と同じ形で載せる |
| `clear_causes` | `src/ndf/core/route/lint.py` | 新設 | `clear_causes(path: Path) -> None` | 原因の記録のファイルを消す。無ければ何もしない |
| `stop_on_sigterm` | `src/ndf/core/route/lint.py` | 新設 | `stop_on_sigterm(log_dir: Path, *, kill: Callable[[int, int], None] = os.killpg) -> ContextManager[Callable[[subprocess.Popen], None]]` | 囲んだ間だけ、SIGTERM を受けたら、`running.json` に書いた動いている suite のプロセスグループ（`pgid`）へ猶予なしで SIGKILL を送ってから `SystemExit` を上げる。プランを実行する側は、SIGTERM を送ってから `procs.stop-tree` の 3 秒後に `ndf route lint` を SIGKILL するので、`slots.run_command` が時間切れに使う 10 秒の猶予を待たない。返す関数は、`slots.run_command` の `on_start` に渡し、起動した suite のプロセスグループの番号を `running.json` へ書く。suite が終わると `running.json` を消す |
| `stop_leftover` | `src/ndf/core/route/lint.py` | 新設 | `stop_leftover(log_dir: Path, *, stop: Callable[[int], None] = process_group.stop_detached_group) -> None` | 前の回が残した `running.json` のプロセスグループが生きていれば止めてからファイルを消す。`cmd_lint` の最初に呼ぶ |

この設計で足す `Runner` は `Callable[..., subprocess.CompletedProcess[str]]` の別名である。`slots.run_command` と同じ引数（`command`・`cwd`・`timeout`・キーワードの `suites`・`on_start`）を受ける。`slots.run_command` には、起動した直後の `Popen` を渡して呼ぶ省略可の引数 `on_start` を足す（既定は None で、ほかの呼び出し元の振る舞いは変えない）。テストはこれを差し替え、子のプロセスを起動しない。`clock` も差し替え、実際の時間を待たない。`Probe` は `Callable[[Path], Optional[str]]` の別名で、既定は `tree_state` である。テストは決めた木の id か None を返す関数に差し替え、git を起動しない。`Key` は印と比べる鍵の frozen な dataclass で、形は下の「内部のデータと定数」にある。`passed_before` は印のファイルを辞書として読み、鍵が一致して合格を使えるときだけ `Reused` を返す。

- `cmd_lint`
  - 事前条件: `a.result`・`a.log_dir`・`a.causes_log` がそろっている（`_parser` が 3 つとも必須にする）
  - 事後条件: 結果 JSON が `--result` のファイルと標準出力の両方にある。suite を打った回は、回のディレクトリにも写しがある。`status` が `ok` なら `--causes-log` のファイルは無い
  - 副作用: 設定（`.ndf/project.json`）を読む。git で木の id と未コミットの変更を照会する。suite のコマンドを子のプロセスで起動する。`--log-dir` の下と `--result` へ書く。`--causes-log` を消す
  - 手順: 設定を読む → `stop_leftover` → `probe` → `stamp_of` → `passed_before` が `Reused` を返せば、suite を打たずに `reused_result` を書き、`prune_runs`（印の回を残し、`limit=None`）をして終わる → `next_run_dir` → `prune_runs`（印の回を残し、`limit=KEEP_RUNS`） → `stop_on_sigterm` の中で `run_suites`（`deadline` は起動の時刻に `step_budget()` を足した時刻） → `verdict` → 書く → `write_stamp` → 結果が `ok` なら `prune_runs`（この回を残し、`limit=None`）
- `run_suites`
  - 事後条件: 返す並びは設定の suite の順で、suite 1 本に 1 件。上限を超えた止める suite の件は打ち直しの結果で、`retried` が真。`deadline` までの残りが無くて打たなかった止める suite は件に含めず、`cmd_lint` が名前を `unrun` として `verdict` へ渡す。打たなかった止めない suite は `skipped`（`skipped_by: budget`）の件にする
  - 止める suite を先に打つので、止めない suite が時間を使い切って止める suite を打てなくなることは無い
  - 打つ前に、渡す上限を `min(timeout, deadline − clock())` にする。後者が小さかった回は `Ran.capped` を真にし、`Ran.limit` に渡した秒数を残す。縮めた上限を超えた suite は、打ち直しの残りも無いので打ち直さない
  - 副作用: `run_one` を通じて子のプロセスを起動し、出力のファイルを書く
- `run_one`
  - 事後条件: `Ran.log` のファイルに、標準出力と標準エラーをこの順で書いてある（上限を超えたときは、捕まえられた分と、上限を超えたことを書いた最後の 1 行）。打ち直しは同じファイルの後ろへ足す
  - 副作用: 子のプロセスを 1 つ起動し、`log_path` のファイルへ書く

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `cmd_lint` | 設定を読めない | `.ndf/project.json` が壊れている | `declared.read_ndf_settings` の `NdfSettingsError` | 止める | `stopped`・`invalid`（「設定 <パス> を読めない」）。終了コードは `invalid` | 何も書かない。設定を直して打ち直せる |
| `cmd_lint` | 静的解析の suite が無い | 設定が無いか、`kind` が `lint` で `command` を持つ suite が 0 本 | `scoped.lint_suites` の空の並び | 既定値で続ける | `ok`（「静的解析の suite が無い」）。終了コード 0 | 原因の記録を消す。プランを組む側が外すので、通常は打たれない |
| `cmd_lint` | 待ちを諦めた・メモリで止めた | テストのスロットの `slots.Stopped`。静的解析の suite は重さの判定でスロットを取らないので、suite の `command` が設定のテストの suite のコマンドと同じときだけ起きる | `run_one` から上がる例外 | 止める | `stopped`・停止理由は `Stopped.cause`、`items` は `Stopped.retired`（cross-refactoring の CLI と同じ形）。落ちた suite として数えない | 原因の記録に触れない。プランの停止理由の表の扱いで打ち直す |
| `cmd_lint` | 外から止められた | プランが外側の上限でステップのプロセスの組へ SIGTERM を送った（3 秒後に SIGKILL） | `stop_on_sigterm` のシグナルの処理 | 止める | 結果 JSON は書かない。プランの実行がステップを `interrupted` にする | 動いている suite のプロセスグループへ猶予なしで SIGKILL を送ってから抜ける。それより前に SIGKILL で止められて suite が残れば、次の回の `stop_leftover` が止める。回のディレクトリと出力は残る。印は書かない |
| `cmd_lint` | 同じ内容の合格を調べられない | git を打てない・印のファイルが壊れている | `tree_state`・`passed_before` の None | 既定値で続ける（suite を打つ） | 出さない | 打った回が通れば印を書き直す |
| `cmd_lint` | コマンドを起動できない | 作業場所が消えた・プロセスを作れない（`OSError`） | `run_one` から上がる例外 | 止める | `stopped`・`precondition`（suite の名前と `strerror`） | 原因の記録に触れない。環境を直して打ち直せる |
| `cmd_lint` | 結果・出力のファイルを書けない、原因の記録を消せない | 保存先の権限・空き（`OSError`） | 書き込みと `unlink` | 止める | `stopped`・`precondition`（書けなかったパス） | 消せないまま `ok` にすると、次の落ちを続きとして数えるため止める。打ち直せる |
| `run_one` | 上限を超えた | 検査が止まった・遅い | `runner` が送る `subprocess.TimeoutExpired` | 呼び出し元へ返す（`timed_out` が真の `Ran`） | 出力のファイルの最後に「上限 <秒> 秒を超えた」 | プロセスグループごと止めるのは `slots.run_command` の責務。`run_suites` が 1 回だけ打ち直す |
| `run_one` | コマンドが見つからない | 手元に CLI が無い（終了コード 127） | `CompletedProcess.returncode` | 既定値で続ける（`skipped`） | `items` に `skipped: true`・`skipped_by: not_found` と理由 | 判定は CI に任せる（決定 3） |
| `run_one` | 検査が落ちた | 0 と 127 以外の終了コード（シグナルで止まった子の負の値と 128 以上を含む） | `CompletedProcess.returncode` | 呼び出し元へ返す（`passed` が偽） | `items` に終了コードと出力のファイル | 直す worker（`lint-fix`）へ回る。同じ原因が続いた回数の上限（`ndf route repeat`）で止まる |
| `verdict` | 打ち直しでも上限を超えた | 検査が常に上限より遅い・止まっている | `Ran.timed_out` | 止める | `stopped`・`check_timeout`。`summary` に suite の名前・上限の秒数・上げ方（`test.lint_suite_seconds`） | 直す worker へ回さない。上限を上げるか検査を直して打ち直す（決定 4） |
| `verdict` | ステップ全体の上限に当たった | suite の上限を上げた設定で、全体の秒数を使い切った | `unrun` が空でない、または `capped` が真で時間切れの止める suite がある（`unrun` が空でも当たる） | 止める | `stopped`・`check_timeout`。`summary` に全体の上限（`supervise.run-step`）に当たったことと、打たなかった suite・縮めた上限で時間切れになった suite の名前。`test.lint_suite_seconds` を上げる案内は書かない | 直す worker へ回さない。suite の数か検査の速さを見直して打ち直す（決定 4） |
| `verdict` | 落ちた suite がある | 検査の落ち | `Ran.passed` | 止める | `stopped`・`check_failed`。`summary` に落ちた suite の名前 | 原因の記録に触れない（数えるのは `lint-repeat` と、その `-reviewed`・`-fixed` の組） |

### 処理の手順

`verdict` の判定表（上の行から当てる）。「止める suite」は、設定の `test.lint_advisory_suites` に名前の無い suite である。名前のある suite は、落ちても上限を超えても `metrics.advisory_failed_suites` と `summary` に並べるだけで、この表の判定に数えない（決定 7）:

| 止める suite のうち、上限を超えた・打たなかったもの | 止める suite のうち、落ちたもの | 結果 |
| --- | --- | --- |
| 1 本以上 | 問わない | `stopped`・`check_timeout`。落ちた suite も `summary` と `metrics.failed_suites` に並べる。案内は、全体の上限に当たったもの（`unrun` か `capped`）があれば全体の上限、無ければ `test.lint_suite_seconds` |
| 0 本 | 1 本以上 | `stopped`・`check_failed` |
| 0 本 | 0 本 | `ok`（飛ばした suite、止めない suite の落ちがあっても `ok`） |

`run_suites` の打ち直しの判定表:

| 1 回目 | 2 回目 | suite の結果 |
| --- | --- | --- |
| 通った・落ちた・飛ばした | 打たない | 1 回目の結果 |
| 上限を超えた（全体の残りがある） | 通った・落ちた・飛ばした | 2 回目の結果。`retried: true` と 1 回目の `first_seconds` を残す |
| 上限を超えた（全体の残りがある） | 上限を超えた | 上限を超えた（`timed_out`）。`retried: true` |
| 上限を超えた（全体の残りが無い） | 打たない | 上限を超えた（`timed_out`） |

- 繰り返しの終わる条件: 1 回目の打ちは suite の数だけ、打ち直しは上限を超えた suite の数だけで、打ち直しの結果は見直さない。1 本の suite は最大 2 回しか打たない
- 計算量の注意: 待ちの最大は「上限 × suite の数 × 2」とステップ全体の上限（既定 3600 秒）の小さいほうである。既定（120 秒・このリポジトリの 10 本）では 2400 秒になる。これは検査が止まった異常のときだけ起きる（設計書の「非機能の実現方式」）
- 同じ内容の合格を使う回は、git の照会 2 回（`rev-parse HEAD^{tree}` と `status --porcelain`）と、印のファイルと印の回の `lint.json` の読みだけで、suite を起動しない（決定 8）。印を書くのは、結果が `ok` になった回だけである。印には鍵と回のディレクトリだけを書き、suite ごとの結果は `lint.json` から読む。使うかどうかは、使う時の `test.lint_advisory_suites` で止める suite を決め直して判定する。止める suite に、落ちた・上限を超えた・期限で打たれなかった（`skipped_by: budget` か `items` に無い）ものがあれば使わない。コマンドが見つからずに飛ばした suite（`skipped_by: not_found`）は、走った回の判定と同じく使うことを妨げない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Ran` | 型（frozen な dataclass）。`suite`・`command`・`exit_code`（上限を超えたときは None）・`passed`・`timed_out`・`skipped`・`skipped_by`（`not_found`・`budget`・None）・`advisory`・`reason`・`log`・`seconds`・`limit`（渡した上限の秒数）・`capped`（全体の残りに合わせて縮めたか）・`retried`・`first_seconds` | `src/ndf/core/route/lint.py` | — |
| `Reused` | 型（frozen な dataclass）。`run_dir`・`advisory_failed`（止めない suite の落ちと上限超えの名前の並び） | `src/ndf/core/route/lint.py` | — |
| `KEEP_RUNS` | 定数（落ちている間に残す回のディレクトリの数。同じ原因の上限 `same_cause` = 2 で止まるまでに同じ原因で落ちる回の数） | `src/ndf/core/route/lint.py` | `3` |
| `running.json` | ファイル（設定値でなく `stop_on_sigterm` が書く。中身は動いている suite のプロセスグループの番号（`pgid`）と suite の名前で、suite が終わると消す） | `--log-dir` の下 | — |
| `LINT_POLICY` | 定数（上限の設定の名前） | `src/ndf/core/route/lint.py` | `"route.lint"` |
| `STEP_POLICY` | 定数（ステップ全体の上限の設定の名前。`ndf.core.plan.steps.RUN_STEP_LIMIT` と同じ値） | `src/ndf/core/route/lint.py` | `"supervise.run-step"` |
| `NOT_FOUND_EXIT` | 定数（コマンドが見つからない終了コード） | `src/ndf/core/route/lint.py` | `127` |
| 上限の秒数 | 設定値 | `contracts/limits/route.lint.json` の `seconds`。設定の `test.lint_suite_seconds` が上書きする | `120` |
| 回のディレクトリ | 設定値でなく `next_run_dir` が組む | `--log-dir` の下の 3 桁の番号（`001`・`002`…）。中に suite ごとの出力と結果 JSON の写し `lint.json` を置く。落ちている間は新しいものから `KEEP_RUNS` 個を残す。結果が `ok` の回に `prune_runs` がその回（合格を使った回では印の回）のほかを消す。プランを取り下げた後に残る分は、プランの保存先の中に残る。この設計では消さず、プランの保存先を片付ける仕組みは別の Issue（ https://github.com/devbasex/ai-plugins/issues/5130 ）で決める | — |
| 出力のファイルの名前 | 設定値でなく `log_path` が組む | 回のディレクトリの下の `<設定の順の 2 桁の番号>-<suite の名前>.log`（例: `01-lint.log`）。名前の `/`・`\`・NUL と先頭の `.` は `_` に置き換える。置き換えると同じになる名前（`web/lint` と `web_lint`）も、頭の番号で別のファイルになる | — |
| 印のファイル | 設定値でなく `write_stamp` が書く | `--log-dir` の下の `passed.json`。`tree`・`timeout`・`suites`（名前とコマンドの組の並び）・`run_dir` だけ。suite ごとの結果は持たない | — |
| `Key` | 型（frozen な dataclass）。`tree`・`timeout`・`suites`（名前とコマンドの組の並び） | `src/ndf/core/route/lint.py` | — |
| 取り置きの秒数 | 設定値 | `contracts/limits/route.lint.json` の `margin`（CLI の起動と結果の書き出しの分）と、`contracts/limits/procs.stop-test.json` の `seconds`（打ち切った suite の回収の猶予）の和。`margin` は上限の設定の形（`contracts/schemas/limits.schema.json`・`limits.Policy`）に既にある項目で、形は変えない | `20` と `10` の和の 30 秒 |

結果 JSON の `items` と `metrics`:

| 対象 | 形 |
| --- | --- |
| `items` の 1 件 | `{"kind": "lint_run", "suite", "command", "exit_code", "passed", "log", "seconds"}` |
| 打ち直した suite の件 | 上の形に `retried`・`first_seconds` を足す |
| 上限を超えた suite の件 | 上の形から `exit_code` を除き、`timed_out` を足す |
| 飛ばした suite の件 | `{"kind": "lint_run", "suite", "command", "skipped": true, "skipped_by", "reason", "log", "seconds"}`。`skipped_by` は、コマンドが見つからない（127）なら `not_found`、全体の期限で打たなかった止めない suite なら `budget`。期限で打たなかった止める suite は件にせず `metrics.unrun_suites` に入れる |
| 時間切れの suite の件 | 上の時間切れの形に `limit` を足す。全体の残りに合わせて縮めたときは `capped: true` も足す |
| 止めない suite の件 | 上のどれかの形に `advisory: true` を足す |
| `metrics` | `runs`（起動した回数。打ち直しを含む）・`failed_suites`・`timed_out_suites`・`skipped_suites`・`advisory_failed_suites`・`unrun_suites`（全体の上限で打たなかった suite）・`seconds`（`run_suites` の始まりから終わりまでの経過）・`reused`（同じ内容の合格を使ったか） |
| 同じ内容の合格を使ったとき | `items` は空、`metrics` は `runs: 0`・`reused: true`・`seconds: 0`・`failed_suites: []`・`advisory_failed_suites`（印の回の `lint.json` の `items` のうち、止めない suite で落ちたか上限を超えたものの名前）。`summary` は「<使った回のディレクトリ>: 同じ内容（木 <id>）で通った結果を使った」に、止めない suite の落ちがあれば、走った回と同じ形でその名前を続ける |
| `summary` の形 | 先頭にその回のディレクトリのパスを書き、続けて結果の要約を書く。プランの実行は `summary` を進行の記録へ残すので、記録からそのディレクトリをたどれる |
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
| `items` の要素 | `advisory` | boolean |
| `items` の要素 | `reason` | string（飛ばした理由） |
| `items` の要素 | `skipped_by` | string（enum: `not_found`・`budget`） |
| `items` の要素 | `limit` | number（渡した上限の秒数） |
| `items` の要素 | `capped` | boolean |
| `items` の要素 | `retired_from`・`retired_to` | string（`Stopped.retired` の項目） |
| `items` の要素の必須 | `required: ["kind"]` を `anyOf: [{"required": ["kind"]}, {"required": ["retired_from", "retired_to"]}]` に置き換える | — |
| `metrics` | `failed_suites`・`timed_out_suites`・`skipped_suites`・`advisory_failed_suites`・`unrun_suites` | array of string（suite の名前） |
| `metrics` | `seconds` | number |
| `metrics` | `reused` | boolean |

`items` の既にある欄（`suite`・`command`・`exit_code`・`passed`）と `metrics` の `runs`・`failed_tests` は、型を変えずにそのまま使う。

今のスキーマは、`items` の要素に `kind` を必須としている。この設計の決定として、テストのスロットで止まったときの退避の項目に `kind` を足さず、スキーマの必須の条件を上の表のとおりに緩める。退避の項目は `slots.Stopped` が作り、cross-refactoring の CLI と `ndf test-slot` も同じ項目を `kind` なしで `items` に載せているためである（`test-slot.result.schema.json`・`delegate-run.result.schema.json` は `kind` を必須にしていない）。`ndf route` だけで `kind` を足すと、同じ項目の形が CLI ごとに分かれる。必須を外すだけにしないのは、`kind` を書き忘れた通常の項目を形の誤りとして見つけ続けるためである。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 別の単位のプランの `ndf route lint`、cross-refactoring の検証、手元のテスト | マシンの CPU とメモリ | 取らない。`slots.run_command` の中の `gate` はテストのスロットを重いコマンドにだけ取らせ、重さの判定（`weight.classify`）は `kind` が `lint` の suite を除いて見る。`declared` に設定の `test.suites` を渡しても、静的解析の suite はスロット不要と判定され、スロットの同時の数とメモリの見張りの対象にならない。cross-refactoring の検証の静的解析も今は同じである。1 つのプランは suite を 1 本ずつ打つので、同時に動く静的解析は、並行する単位のプランの数までにとどまる（このリポジトリの 10 本は合計 18.1 秒） | 保存先（`{state_dir}`）はプランの実行ごとに別なので、結果・出力・原因の記録・印のファイルは共有しない |
| 同じプランの中の 2 つのステップ | — | プランはステップを 1 つずつ打つ | 中断した `ndf route lint` は、打ち直すと新しい回のディレクトリを作り、すべての suite を 1 回目から打つ。前の回のディレクトリは残し、その結果は読まない。中断した回は印を書かないので、その合格を使うことも無い |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `cmd_lint` | 結果 JSON（1 行） | 標準出力、`--result` のファイル、回のディレクトリの `lint.json`。プランの実行は、このうち `summary` と停止理由の種類だけを進行の記録へ残す（`ndf.core.plan.steps.outcome_of` は `items` と `metrics` を引き継がない） | suite の出力の本文（ファイルのパスだけを載せる） |
| `run_one` | suite の標準出力と標準エラー | 回のディレクトリの下の suite ごとのファイル | 環境変数の値（子へは `slots.run_command` の既定の環境を渡すだけで、書き出さない） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `cmd_lint` | `local_tests.cmd_test`（`ndf route test`） | `src/ndf/core/route/local_tests.py` を読んだ | 使えない。渡されたコマンドを `ndf test-slot run` の子として 1 本打つ形で、suite ごとの合否・上限・打ち直しを持たない。結果ファイルの読み方（`local_tests.read_result`）は `ndf route repeat` の側が使う |
| `suite_timeout` | `limits.seconds`・`means.total_minutes` | `grep -rn "def seconds\|def total_minutes" src/ndf` | 使う。既定値は `limits.seconds(LINT_POLICY)`、上書きは新設の `means.lint_suite_seconds` |
| `run_suites`・`run_one` | `slots.run_command`、cross-refactoring の検証の `_passes`、cross-review の `round_tests` | `grep -rn "run_command\|TimeoutExpired" src/ndf` | `slots.run_command` を使う（スロット・プロセスグループ・上限での停止を持つ）。`_passes` は合否の真偽だけを返し、出力・終了コード・上限超過を区別しないので使えない |
| `log_path`・`next_run_dir` | `ndf.testing.records` などの名前の組み立て | `grep -rn "def .*path\b\|replace(\"/\"" src/ndf/testing` | 使えない。suite の名前からファイル名を作る関数と、番号つきのディレクトリを作る関数は無い |
| `tree_state` | `ndf.adapters.git.Git` の `rev_parse`・`run`・`status_paths` | `src/ndf/adapters/git.py` を読み、この作業場所で `git rev-parse --verify 'HEAD^{tree}^{commit}'`（終了コード 1）と `git rev-parse --verify 'HEAD^{tree}'`（成功）を打った | `rev_parse` は使えない（参照の後ろに `^{commit}` を足すため、木を解決できない）。木の id は `run("rev-parse", "--verify", "HEAD^{tree}")`、未コミットの変更は `status_paths()` が空か |
| `step_budget` | `limits.seconds`、`ndf.core.plan.steps.RUN_STEP_LIMIT` | `grep -rn "RUN_STEP_LIMIT" src/ndf` | `limits.seconds` を使う。`ndf.core.route` から `ndf.core.plan.steps` を読むと依存の向きが増えるので、上限の設定の名前は定数 `STEP_POLICY` に書き、上限の設定 `supervise.run-step.json` の `read_by` に `ndf.core.route.lint` を足す |
| `stop_on_sigterm`・`stop_leftover` | `slots.run_command` の `except BaseException` での組の停止、`process_group.stop_detached_group`、`steps.run` の打ち切り（`process_group.stop_group` の既定の猶予 `procs.stop-tree` 3 秒） | `src/ndf/testing/slots.py`・`src/ndf/process_group.py`・`src/ndf/core/plan/steps.py` を読んだ | `run_command` の停止は 10 秒の猶予を待つので、外側の 3 秒の内に終わらない。SIGTERM の処理は自前で書き、組の番号は `run_command` に足す `on_start` で受ける。残った組の停止は `stop_detached_group` を使う |
| `verdict` | `result.result`・`result.stopped` | `src/ndf/contracts/result.py` を読んだ | 使う。結果 JSON の形の確かめは `result.emit` に任せる |
| `clear_causes` | `repeat.read_keys`・`append_key` | `src/ndf/core/route/repeat.py` を読んだ | 使えない。記録を消す関数は無い。`Path.unlink(missing_ok=True)` で書く |

### 単体テストの観点

すべて `tests/route/test_lint.py` に置き、`runner`・`clock`・`probe` を差し替えて、子のプロセス（suite と git）を起動せず、実際の時間を待たない。`tree_state` は `Git` の 2 つの照会を呼ぶだけなので、単体テストを足さない。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `cmd_lint` | 2 本の静的解析の suite が通ると `ok` で、`items` が設定の順に 2 件。`kind: test` の suite は打たない（受け入れ条件 2・8）。原因の記録が消える。`summary` の先頭が回のディレクトリ | suite が 0 本で `ok`。suite を 1 本足すと `items` が 1 件増える。通った後に同じ内容で打つと `runner` を呼ばずに `metrics.reused` が真 | 壊れた設定で `invalid`。`slots.Stopped` で停止理由が `Stopped.cause`。`OSError` で `precondition`。原因の記録を消せないと `precondition` |
| `suite_timeout` | `test.lint_suite_seconds` を書いた設定でその値を、差し替えた `runner` が受ける | 書かない設定で `route.lint.json` の値 | — |
| `step_budget`・`run_suites` の全体の上限 | 全体の秒数から取り置きを引いた残りが suite の上限より短いと、`runner` が受ける上限がその残りの秒数になる | 残りが無くなった後の止める suite は打たれず `unrun` に入る。縮めた上限を超えた suite は打ち直されない。設定の順で先にある止めない suite は、止める suite と打ち直しの後に打たれ、残りが無ければ `skipped` になる | 全体の秒数が取り置きより短い設定で 0 を返す |
| `run_suites` | 止める suite をすべて 1 回ずつ打ち、時間切れの止める suite だけを 1 回打ち直し、その後で止めない suite を打つ（設定の順で止めない suite が先にあっても） | 2 回目に通れば `retried: true` で通ったことになる。3 回目は打たれない。超えていない suite と止めない suite は打ち直されない | 2 回とも超えれば `timed_out` |
| `run_one` | 終了コード 0 で `passed` | 127 で `skipped`、ほかの suite は続けて打つ | 0 と 127 以外で `passed` が偽。`TimeoutExpired` で `timed_out` |
| `next_run_dir`・`log_path` | 1 回目が `001`、2 回目が `002` で、1 回目の出力が残る。名前どおりのファイル | `/` や先頭の `.` を含む名前が回のディレクトリの外へ出ない。`web/lint` と `web_lint` が別のファイルになる | — |
| `stamp_of`・`passed_before`・`write_stamp` | 通った回の後、同じ木・suite・上限で `Reused` を返す。印のファイルに suite ごとの結果が無い | 木・suite のコマンド・上限のどれかが違うと None。`probe` が None（未コミットの変更がある）だと `stamp_of` が None。落ちた回の後は印が無い。止めない suite が落ちた `ok` の回の後、その suite を止める扱いへ戻すと None。止めない suite が `skipped_by: budget` だった回の後、その suite を止める扱いへ戻すと None。`skipped_by: not_found` だけがある回では返す | 壊れた印のファイル、印の回の `lint.json` が無いときに None |
| `reused_result` | 止めない suite が落ちて `ok` になった回の後に合格を使うと、`metrics.advisory_failed_suites` と `summary` に、走った回と同じ名前が載る | 止めない suite が上限を超えた回も同じ | — |
| `tree_state` | 差し替えた `git_of` が返す偽の `Git` が `run("rev-parse", "--verify", "HEAD^{tree}")` を受け、変更が無ければその値を返す（git を起動しない） | 変更があると None | `GitError` で None |
| `prune_runs` | `001`・`002`・`003` があり `003` を残して `limit=None` で呼ぶと、`001`・`002` が消える | `001`〜`004` があり `limit=3` で呼ぶと `001` だけが消える。印の回は `limit` を超えても残る | 消せないディレクトリがあっても例外を上げない |
| `verdict` | 落ちた suite の名前が `summary` と `metrics.failed_suites` に載る | 落ちた suite と上限を超えた suite が両方あると `check_timeout` を選ぶ。止めない suite だけが落ちると `ok` で `advisory_failed_suites` に載る。`unrun` があると `check_timeout` | — 。最後の止める suite が `capped` で時間切れになると、`unrun` が空でも `summary` が全体の上限を案内し、`test.lint_suite_seconds` の案内を書かない |
| `clear_causes` | 記録があれば消える | 記録が無くても例外を上げない | — |
| `stop_on_sigterm`・`stop_leftover` | 囲んだ間に `on_start` へ偽の `Popen` を渡してから SIGTERM の処理を呼ぶと、差し替えた `kill` がその組と SIGKILL を受け、`SystemExit` が上がる（子のプロセスを起動しない） | 抜けた後は元のハンドラに戻る。`running.json` が残っていると、`stop_leftover` が差し替えた `stop` にその組を渡してからファイルを消す | 組が既に無ければ何もしない |

## 静的解析の suite の選び方（`ndf.testing.scoped`）

満たす決定: 決定 2・5、受け入れ条件 2・7・8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `lint_suites` | `src/ndf/testing/scoped.py` | 新設 | `lint_suites(test: Mapping[str, Any]) -> list[LintSuite]` | 設定の `test` のセクションから、`kind` が `lint` で `name` と `command` が空でない文字列の suite を設定の順に返す。同じセクションの `lint_ci_only_suites`（空でない文字列の名前の並び。無いか並びでなければ空）に名前のある suite は返さない（決定 9）。`test.lint_advisory_suites` にも名前があっても返さない |

- `lint_suites`
  - 事後条件: `scope_command` は読まない（決定 2）。`kind` を省いた suite と `kind: test` の suite は含まない（`weight.is_test_suite` の逆）。形の違う要素は読まない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `lint_suites` | 形の違う値 | `suites` か `lint_ci_only_suites` が並びでない・要素が辞書でない・`name` か `command` が文字列でない・`lint_ci_only_suites` の要素が文字列でない | 関数の中の型の確かめ | 既定値で続ける（その要素を読まない） | 出さない。設定の形の確かめは `project.schema.json` が持つ | 副作用が無いので、何度呼んでも同じ |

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
| `lint_suites` | `kind: lint` の suite だけを設定の順に返す。`lint_ci_only_suites` に挙げた suite を返さない | `kind` を省いた suite を含めない。`suites` が無い・空で空の並び。挙げた suite だけが `kind: lint` なら空の並び。`lint_ci_only_suites` が無い・並びでないとき、すべての `kind: lint` の suite を返す | `command` が無い要素、辞書でない要素を読まない |

## suite 1 本ごとの上限と止めない suite の読み方（`ndf.testing.means`）と設定の形

満たす決定: 決定 4・7、受け入れ条件 2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `lint_suite_seconds` | `src/ndf/testing/means.py` | 新設 | `lint_suite_seconds(project: Mapping[str, Any]) -> float \| None` | 設定の `test.lint_suite_seconds` が正の数なら返し、無いか 0・負・数でない（`bool` を含む）なら None を返す |
| `lint_advisory_suites` | `src/ndf/testing/means.py` | 新設 | `lint_advisory_suites(project: Mapping[str, Any]) -> frozenset[str]` | 設定の `test.lint_advisory_suites` のうち、空でない文字列の名前の集まりを返す。無いか並びでなければ空 |

`means.py` には、これまでどおりファイルを読まない純粋な関数だけを置く。この設計では、上限の設定（`route.lint.json`）の既定値へ切り替える処理を `lint.suite_timeout` に置く。前例の `total_minutes` と同じ分け方である。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `lint_suite_seconds` | 形の違う値 | 文字列・0・負の数・真偽値 | 関数の中の型と値の確かめ | 既定値で続ける（None） | 出さない。設定の形の確かめが `minimum` で落とす | 副作用が無い |
| `lint_advisory_suites` | 形の違う値 | 並びでない・要素が文字列でない | 関数の中の型の確かめ | 既定値で続ける（その要素を読まない。並びでなければ空） | 出さない。設定の形の確かめが落とす | 副作用が無い |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `test.lint_suite_seconds` | 設定値（整数、1 以上、省略可）。説明は「静的解析の suite 1 本ごとの手元の上限（秒。#5007）。書かなければ NDF の既定（route.lint）」 | `contracts/schemas/ndf-settings/project.schema.json` の `$defs.Test.properties` と、そのコピーの `skills/development-workflow/schemas/project.schema.json` | 省略（NDF の既定 120 秒） |
| `test.lint_advisory_suites` | 設定値（文字列の並び、要素は 1 文字以上、重複なし、省略可）。説明は「落ちても push を止めない静的解析の suite の名前（#5007）。CI で必須のチェックにしていない静的解析を挙げる」 | `project.schema.json` の `$defs.Test.properties` と、そのコピー | 省略（すべての静的解析が push を止める） |
| `test.lint_ci_only_suites` | 設定値（文字列の並び、要素は 1 文字以上、重複なし、省略可）。説明は「push の前に手元で打たず、CI だけで確かめる静的解析の suite の名前（#5007）。手元で打つと CI の結果より遅い suite を挙げる。挙げる前に、同じコマンドを打つ CI のジョブとステップが、ブランチやパスの絞り込みによらずどの PR でも動くことを確かめる。動かない PR があると、その PR ではこの検査が手元でも CI でも走らない。認証情報や公開してはいけない情報を見つける検査（このリポジトリの `repo-secrets-check`）は、push の後では間に合わないので挙げない。`kind` は `lint` のままで、cross-refactoring の検証は変わらない」。挙げる条件は設計書の決定 9 の「手元のほうが遅い検査を CI に任せる」にある | `project.schema.json` の `$defs.Test.properties` と、そのコピー | 省略（すべての静的解析を push の前に打つ） |
| `route.lint` | 上限の設定（`summary`・`seconds`・`margin`・`read_by: ["ndf.core.route.lint"]`）。どちらの項目も上限の設定の形に既にあり、`contracts/schemas/limits.schema.json` と `limits.Policy` は変えない | `contracts/limits/route.lint.json` | `seconds: 120`・`margin: 20` |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `lint_suite_seconds` | `300` で 300.0 | キーが無い・`test` が無いで None | `0`・`-1`・`"60"`・`true` で None |
| `lint_advisory_suites` | `["a", "b"]` で 2 件の集まり | キーが無い・空の並びで空 | 文字列でない要素と空の文字列を読まない。並びでない値で空 |

## プランを組む処理（`ndf route render`・工程からの起動・単位の再開）

満たす決定: 決定 1・5、受け入れ条件 1・5・6・7・8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `expanded` | `src/ndf/core/route/__init__.py` | 変更 | `expanded(t: Template, *, local_tests: bool = True, lint: bool = True) -> dict[str, Any]` | `lint` が偽なら `LINT_STEPS`（`lint`・`lint-reviewed`・`lint-fixed` と、3 組の `lint-repeat*`・`lint-fix*` の 9 つ）も外す。手元のテストのステップと一緒に 1 回の `without_steps` で外す |
| `rendered` | `src/ndf/core/route/__init__.py` | 変更 | `rendered(t: Template, given: Mapping[str, Value], *, local_tests: bool = True, lint: bool = True) -> tuple[dict[str, Any], list[str]]` | `lint` を `expanded` へ渡す |
| `render` | `src/ndf/core/route/__init__.py` | 変更 | `render(t: Template, given: Mapping[str, Value], *, local_tests: bool = True, lint: bool = True) -> dict[str, Any]` | `lint` を `rendered` へ渡す |
| `kinds_of` | `src/ndf/core/route/__init__.py` | 変更 | `kinds_of(t: Template, local_tests: bool, *, lint: bool = True) -> list[str]` | `lint` を `expanded` へ渡し、`rendered` が返す作業の並びと同じ展開から取る |
| `_declared_test` | `src/ndf/core/route/__init__.py` | 新設（`_declared_ci_only` を置き換える） | `_declared_test(values: Mapping[str, Value]) -> dict[str, object]` | 埋める先のリポジトリ（`repo`、無ければ打った場所）の設定の `test` のセクションを返す |
| `restart_step` | `src/ndf/core/route/__init__.py` | 新設 | `restart_step(plan: Mapping[str, Any], start: str) -> str` | `start` がプランにあればそのまま返す。無く、`start` が `RESTART_STEPS`（`test`・`lint`・`push` の並び）にあれば、それより後ろでプランにある最初のステップを返す。どちらでもなければ `start` を返す |
| `_write_plan` | `src/ndf/core/route/__init__.py` | 変更（シグネチャは変えない） | `_write_plan(a: argparse.Namespace) -> tuple[Template, Path]` | `_declared_test` の 1 回の読みから `local`（`not scoped.ci_only(test)`）と `lint`（`bool(scoped.lint_suites(test))`）を求め、`render` と `work_values` へ渡す |
| `work_values` | `src/ndf/core/route/__init__.py` | 変更 | `work_values(t: Template, given: Collection[str], values: Mapping[str, Value], local_tests: bool, lint: bool) -> Optional[dict[str, Any]]` | `lint` を `worker_kinds.plan_values` へ渡す |
| `has_lint_suites` | `src/ndf/progress/invoke.py` | 新設 | `has_lint_suites(project: Mapping[str, Any]) -> bool` | 設定の中身に静的解析の suite が 1 本以上あるかを返す（同じファイルの `ci_only(project)` と同じく `test` のセクションを取り出して `scoped.lint_suites(test)` へ渡す） |
| `PreparedPlan` | `src/ndf/progress/invoke.py` | 変更 | `PreparedPlan(template, values, local_tests, lint: bool, released=None, uses_released=None)` | 組んだ値に静的解析のステップを含めるかを持つ |
| `prepare_plan` | `src/ndf/progress/invoke.py` | 変更（シグネチャは変えない） | `prepare_plan(run: StageRun, work_dir: Path, cwd: Path) -> Optional[PreparedPlan]` | `has_lint_suites(project)` を求め、`kinds_of`・`write_values`・`PreparedPlan` へ渡す |
| `_prepared` | `src/ndf/progress/invoke.py` | 変更（シグネチャは変えない） | `_prepared(run: StageRun, work_dir: Path, cwd: Path) -> PreparedPlan` | 保存した `values.json` の `lint` で `PreparedPlan` を組む（再開で設定を読み直さない） |
| `plan_path` | `src/ndf/progress/invoke.py` | 変更（シグネチャは変えない） | `plan_path(run: StageRun, work_dir: Path, cwd: Path) -> Path` | `render`・`rendered` へ `lint=ready.lint` を渡す |
| `plan_argv` | `src/ndf/progress/invoke.py` | 変更（シグネチャは変えない） | `plan_argv(run: StageRun, work_dir: Path, answer: Optional[str], cwd: Path) -> list[str]` | `--from` に渡す始まりを、書いたプランに照らして `route.restart_step` で決める |
| `write_values` | `src/ndf/contracts/worker_kinds.py` | 変更 | `write_values(state_dir: Path, plan: str, values: Mapping[str, Any], inputs: Mapping[str, Any], local_tests: bool, lint: bool, released: Optional[Recorded] = None) -> None` | `values.json` に `lint`（真偽値）を足して書く |
| `OPTIONAL_FLAGS`・`values_of`・`plan_values_error` | `src/ndf/contracts/worker_kinds.py` | 新設（定数）・変更（シグネチャは変えない） | `OPTIONAL_FLAGS = {"lint": False}` | `lint` は、必須のキーを並べた `VALUES_SHAPE`・`PLAN_SHAPE` に入れない。代わりに、キーが無いときの既定値（偽）と組にして `OPTIONAL_FLAGS` に置く。`values_of` は無いキーを既定値で埋めて返し、`plan_values_error` は、あれば真偽値かだけを確かめる。真偽値でなければ形の誤りにする |
| `plan_values` | `src/ndf/contracts/worker_kinds.py` | 変更 | `plan_values(plan: str, values: Mapping[str, Any], local_tests: bool, lint: bool) -> dict[str, Any]` | 単発のプランに持たせる値に `lint` を足す |
| `hand_plan_values` | `src/ndf/contracts/worker_kinds.py` | 変更（シグネチャは変えない） | `hand_plan_values(state_dir: Path, raw: Mapping[str, Any]) -> bool` | プランが持つ `lint` を `write_values` へ渡す |
| `resume_of` | `src/ndf/progress/units_flow.py` | 変更 | `resume_of(state: RoundState, head: str) -> Resume` | HEAD が動いた単位を流し直す始まりを、設定を見ずに `test` にする。プランに `test` が無ければ、`plan_argv` が `restart_step` で `lint` か `push` へ合わせる |
| `Context`・`_unit_context` | `src/ndf/progress/units_invoke.py` | 変更 | `Context` から `local_tests` を消す（読む所が `resume_of` だけだった） | `_unit_context` はスプリントの作業場所の設定から手元のテストの有無を求めない |
| `_start_unit` | `src/ndf/progress/units_invoke.py` | 変更（シグネチャは変えない） | 既存のまま | `resume_of` へ手元のテストの有無を渡さない（2 か所） |

- `expanded`
  - 事後条件: `lint` が偽のとき、組んだプランは静的解析のステップの無い今の `impl.json` から組んだプランと一致する。ステップの並びも、各ステップの辞書（ルートを含む）も一致する（受け入れ条件 7）
  - 事後条件: `LINT_STEPS` へ向かうルートは、`without_steps` がそのステップの通常の行き先へ付け替える。行き先は `lint` → `push`、`lint-reviewed` → `push-reviewed`、`lint-fixed` → `push-fixed` である
- `_prepared`
  - 事前条件: `values.json` が `VALUES_SHAPE` の形を持つ。`lint` の無い前のバージョンの `values.json` は、`values_of` が `lint` を偽として返し、組み直さずに静的解析のステップの無いプランで続ける。前のバージョンが組んだプランは静的解析のステップを持たないので、止まった所から同じプランで続く
- `plan_values_error`
  - 事後条件: `lint` の無い単発のプラン（前のバージョンが描画したもの）は形の誤りにしない。`ndf plan next` は、そのプランを止まった所から流せる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_declared_test` | 設定を読めない | 壊れた `.ndf/project.json` | `declared.test_section` | 既定値で続ける（空のセクション。今の `_declared_ci_only` と同じ） | 出さない。静的解析のステップを外して組む | 設定を直して組み直せる |
| `has_lint_suites` | 形の違う設定 | `test` が辞書でない | 関数の中の型の確かめ | 既定値で続ける（偽） | 出さない | 副作用が無い |
| `_prepared`・`plan_values_error` | 前のバージョンの値 | `lint` のキーが無い | `values_of`・`plan_values_error` の形の確かめ | 既定値で続ける（`lint` を偽として読む） | 出さない | 組み直さない。版を上げる前に始めたプランを、版を上げた後も止まった所から続けるため（MVV の Value 3「版上げ・再起動・セッションの入れ替えをまたいでも、進行中の作業と人の回答は失われず、止まった所から続く」） |
| `restart_step` | 始まりのステップがプランに無い | 単位の作業場所の設定に手元のテストか静的解析の suite が無く、組んだプランにそのステップが無い | `plan_argv` が書いたプランのステップの id を見る所 | 既定値で続ける（`test`・`lint`・`push` の順に、プランにある次のステップ） | 出さない | これまでは、スプリントの作業場所と単位の作業場所で手元のテストの有無が食い違うと、プランに無い `test` から始めようとして `PlanError` で止まりえた。この設計では、始まりを組んだプランに合わせるので、この止まり方は無くなる |

### 処理の手順

流し直しの始まり（HEAD が動いたとき）。`resume_of` は `test` を返し、`plan_argv` が組んだプランに照らして決める:

| 組んだプランの `test` | 組んだプランの `lint` | 始まり |
| --- | --- | --- |
| ある | 問わない | `test`（`test` → `base-merge` → `lint` の順に通るので、静的解析も走る） |
| 無い | ある | `lint` |
| 無い | 無い | `push`（これまでの、手元のテストが無いときと同じ） |

HEAD が動いていないときの始まり（`push`）と、ほかの行の判定は変えない。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `kinds_of`・`rendered` | `local_tests` と `lint` の 4 通りの組で、`rendered` が返す作業の並びが `kinds_of` と一致する。`lint` が偽なら `lint-fix` を含まない | — | — |
| `expanded`・`render` | CI テストの設定と静的解析の suite で組むと、3 つの push の直前が `lint`・`lint-reviewed`・`lint-fixed`（受け入れ条件 1）。`test`・`test-all`・`ci-local` が無い（受け入れ条件 8） | 静的解析の suite が無い設定で組んだプランが、静的解析のステップの無いテンプレートから組んだプランと一致する（受け入れ条件 7）。CI テストの設定が無く静的解析がある設定で、静的解析と手元のテストの両方のステップがある（受け入れ条件 6） | — |
| `_write_plan` | 単発の入口で、設定から `lint` を求めて組む | 単発と工程の入口で、同じ設定から同じプランになる | 壊れた設定で静的解析のステップを外す |
| `prepare_plan`・`_prepared`・`plan_path` | 工程から組んだプランに静的解析のステップがある | 保存した `values.json` の `lint` が偽なら、再開の前に設定へ suite を足しても静的解析のステップを足さない | `lint` の無い `values.json` から、組み直さずに静的解析のステップの無いプランを組む |
| `write_values`・`plan_values`・`hand_plan_values`・`plan_values_error` | `values.json` に `lint` が書かれ、`values_of` が読める | 単発のプランの `PLAN_KEY` に `lint` がある | `lint` の無い `values.json` と単発のプランを、`lint` が偽の値として読む。`lint` が真偽値でなければ形の誤り |
| `restart_step`・`plan_argv` | 上の表の 3 行 | プランにある始まり（`push`・`review` など）はそのまま | — |
| `resume_of` | HEAD が動いていれば `test` | HEAD が動いていなければ `push` のまま | — |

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
| `lint-reviewed` | ステップ（`{"use": "lint", "id": "lint-reviewed", "on_cause": {"check_failed": "lint-repeat-reviewed"}}`） | `review` と `push-reviewed` の間 | `on_cause` を上書きする。`review` の通常の行き先は並びの次なので、`review` の上書きは要らない |
| `lint-fixed` | ステップ（`{"use": "lint", "id": "lint-fixed", "on_cause": {"check_failed": "lint-repeat-fixed"}}`） | `ci-local` と `push-fixed` の間 | `on_cause` を上書きする |
| `lint-repeat`・`lint-fix` | ステップ（`{"use": "lint-repeat"}`・`{"use": "lint-fix"}`） | `fix-push` の前。並びの順に進んで入る場所ではなく、ルートからだけ入る。どちらも `next` を持つので、並びの次へは進まない | 共有の定義のまま |
| `lint-repeat-reviewed`・`lint-fix-reviewed` | ステップ（`{"use": "lint-repeat", "id": "lint-repeat-reviewed", "next": "lint-fix-reviewed"}`・`{"use": "lint-fix", "id": "lint-fix-reviewed", "next": "lint-reviewed"}`） | `lint-repeat`・`lint-fix` の後。ルートからだけ入る | `next` を上書きする |
| `lint-repeat-fixed`・`lint-fix-fixed` | ステップ（`{"use": "lint-repeat", "id": "lint-repeat-fixed", "next": "lint-fix-fixed"}`・`{"use": "lint-fix", "id": "lint-fix-fixed", "next": "lint-fixed"}`） | `lint-repeat-reviewed`・`lint-fix-reviewed` の後。ルートからだけ入る | `next` を上書きする |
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
| `impl.json` | 落ちる suite の結果を与えると `lint` → `lint-repeat` → `lint-fix` → `lint` と進み、通るまで `push` を打たない（受け入れ条件 3）。`lint-reviewed` で落ちると `lint-repeat-reviewed` → `lint-fix-reviewed` → `lint-reviewed` → `push-reviewed` → `review-head` と進み、`pr`・`ci-before-review` を通らない。`lint-fixed` で落ちると `lint-repeat-fixed` → `lint-fix-fixed` → `lint-fixed` → `push-fixed` と進む | `review`・`mark-unresolved`・`ci-local`（プランから外れたときは `ci-fix`）・`ci-local-before-review`（プランから外れたときは `ci-fix-before-review`）・`fix-push`・`fix-base`・`base-sync`・`ci-fix-lint-before-review` から push へ向かうルートが、CI テストの設定がある・無いの両方で静的解析のステップを通る（受け入れ条件 5） | 静的解析のステップが `check_timeout` へのルートを持たない |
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
| `CI_STEPS` | 定数 | `src/ndf/progress/units_invoke.py` | 今の並びの `push-fixed` の前に `lint-fixed`・`lint-repeat-fixed`・`lint-fix-fixed` を足す。`lint-fixed` は `ci-local`（プランから外れたときは `ci-fix`）からしか行かず、後の 2 つは `lint-fixed` からしか行かない。待つチェックが無い単位では、どれもどこからも行かないステップになるため |

### 単体テストの観点

| 対象 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `CI_STEPS` | 待つチェックが無い単位のプランに `lint-fixed`・`lint-repeat-fixed`・`lint-fix-fixed` が無く、`lint`・`lint-reviewed` とその組は残る（`test_invoke_per_unit.py`） | 待つチェックがある単位では 3 つとも残る | — |

## 手順書

満たす決定: 決定 1、受け入れ条件 9

この構成要素は文書だけで、関数を持たない。文言のテストは書かない（リポジトリの決まり）。差分はレビューで見る。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 「テストを CI に寄せる」の 2 項目め | 手順書の本文 | `skills/development-workflow/SKILL.md` | 静的解析の suite のコマンドを `ndf route test "<静的解析のコマンド>"` の形で自分で渡す手順を消す。代わりに、実装のプランが単位の PR の 3 つの push の前に設定の `kind: lint` の suite を手元で走らせること、上限は `test.lint_suite_seconds` で上げられることを書く |
| CI テストの設定があるときの段落の「静的解析は手元で走らせてよい」 | 手順書の本文 | `agents/worker.md` | 静的解析は push の前にプランが走らせると書き直す。落ちたときに起動される `lint-fix` は、静的解析のコマンドを自分で選ばずに、プランの結果（`lint.json`）と suite ごとの出力を読む。直すのはコードと文書で、`.ndf/` 以下の設定（`test.suites` など）は書き換えないと、`lint-fix` の説明に書く |
