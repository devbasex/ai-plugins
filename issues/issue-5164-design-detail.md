# プランのステップ: 子が結果を書かずに消えたら、親が待ちを抜けてステップを失敗で返すの詳細設計（#5164）

元の設計書: [issue-5164-design.md](./issue-5164-design.md)

この文書は、#5004 と #4806 の詳細設計を実装した後のコードに足す分を書く（実装の順は #5004 → #4806 → #5164。設計書の「影響と危険」）。

## モジュールマップ

```text
plugins/ndf/
├── contracts/
│   ├── limits/
│   │   └── plan.step-finish.json *     … 結果の保存の上限（新設）
│   └── schemas/io/
│       └── plan.result.schema.json     … metrics.step_outcome を足す（変更）
├── src/ndf/core/
│   ├── durable.py                      … 動いている耐久ワークフローを取り消す（変更）
│   └── plan/
│       ├── steps.py                    … 終わりを受けた印・読み終えた結果のファイル・シグナルの停止理由・ログの失敗（変更）
│       └── runner.py                   … 主の流れの見回り・消えた子の結果・取り消せなかった印（変更）
└── tests/
    ├── core/plan/test_steps.py
    └── core/plan/test_runner.py
```

依存の向き: `core/plan/runner` → `core/plan/steps`・`core/durable`・`process_group`。`steps` は `runner` を読まない（印は `steps` が持ち、`runner` が読む）。どれも一方向で、輪は無い。

分け方の理由: 終わりを受けた印は、それを書く耐久ワークフローの流れ（`steps.run`）と同じモジュールに置き、主の流れ（`runner._watch`）は読むだけにする。印の形と寿命を、書く側の 1 か所で決めるためである。消えたかの判定は、見回りごとの観測を引数に取る純粋な関数（`judge_children`）に分ける。テストが時計と観測を差し替え、見回りを回数で進められるようにするためである（設計書の「テスト設計」）。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/contracts/limits/plan.step-finish.json` | 新設 | 子の終わりを受けてから `steps.run` が戻るまでを待つ上限 | — | JSON | `seconds`（30）・`read_by`（`ndf.core.plan.runner`） |
| `plugins/ndf/contracts/schemas/io/plan.result.schema.json` | 変更 | プランの結果の形 | — | JSON | `metrics.step_outcome`（新設。任意の欄） |
| `plugins/ndf/src/ndf/core/durable.py` | 変更 | 耐久ワークフローの殻 | `dbos` | モジュール | `cancel`（新設） |
| `plugins/ndf/src/ndf/core/plan/steps.py` | 変更 | ステップを打ち、結果を読む | `process_group`・`files` | モジュール、`FinishMark` | `run`（変更）、`_keep_stderr`（変更）、`finish_mark`（新設）、`_mark_finished`（新設）、`_clear_mark`（新設）、`own_children`（新設）、`_read_record`（新設。`_live_start` と共有）、`keep_outcome`（新設）、`_kept_outcome`（新設）、`drop_used_outcomes`（新設）、`_signal_outcome`（新設）、`FinishMark`（新設） |
| `plugins/ndf/src/ndf/core/plan/runner.py` | 変更 | プランの回を進める | `steps`・`durable`・`process_group` | モジュール、`ChildSight`・`Vanish`・`Streak` | `_watch`（変更）、`advance`（変更: 引数名 `on_gate` → `exit_with`）、`_finish`（変更）、`judge_children`（新設）、`_observe`（新設）、`_settle_vanished`（新設）、`_vanished_result`（新設）、`_cancel_leftover`（新設）、`ChildSight`・`Vanish`・`Streak`（新設） |
| `plugins/ndf/tests/core/plan/test_steps.py` | 変更 | 印・読み終えた結果・シグナル・ログの失敗のテスト | `steps` | テスト | — |
| `plugins/ndf/tests/core/plan/test_runner.py` | 変更 | 見回り・取り消し・取り消せなかった印のテスト | `runner` | テスト | — |

受け入れ条件 3（続く `ndf progress wait` が工程の失敗を返す）は、プランの親が停止結果を回の結果のファイルへ書いてから抜けることで満たす。工程の側は、そのファイルと親の終わりを読む今の経路を使い、コードを変えない。受け入れ条件 3 のテストは `test_runner.py` に置き、親が停止結果をファイルへ書いてから `exit_with` で抜けることを縛る。

## 主の流れの見回り（`runner.py`）

満たす決定: 決定 1・2、受け入れ条件 1・2・3・5・6

分け方の理由: 決定 1。観測（`_observe`。ファイルとプロセスを読む）・判定（`judge_children`。純粋）・後始末（`_settle_vanished`。取り消しと結果の書き込み）の 3 つに分ける。判定だけを回数と時計で縛るテストを書くためである。

`advance` の引数 `on_gate` は、名前を `exit_with` に改める。承認待ちと子の消失の 2 つの抜け方で、同じ「結果を出して DBOS を閉じずに抜ける」関数を呼ぶためである。名前は呼ぶ側の `cli._exit_with` と同じにする。位置で渡しているので、呼ぶ側は変わらない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_watch` | `plugins/ndf/src/ndf/core/plan/runner.py` | 変更 | `_watch(inv: Invocation, baseline: Optional[dict[str, Any]]) -> tuple[str, Any]` | 耐久ワークフローの終わり・待ちの目印に加え、見回りごとに `_observe` と `judge_children` を呼び、消えた子を見つけたら `("vanished", Vanish)` を返す |
| `judge_children` | 同上 | 新設 | `judge_children(seen: Sequence[ChildSight], memo: Mapping[str, Streak], now: float, grace: float, finish_limit: float) -> tuple[Optional[Vanish], dict[str, Streak]]` | 観測と前の見回りまでの続き具合から、消えた子か保存の止まりを決め、次の見回りへ渡す続き具合を返す |
| `_observe` | 同上 | 新設 | `_observe(inv: Invocation) -> list[ChildSight]` | 自分が書いたこのホストの子の記録を読み、組の生死と終わりを受けた印を添える |
| `_settle_vanished` | 同上 | 新設 | `_settle_vanished(inv: Invocation, found: Vanish) -> dict[str, Any]` | 読み終えた結果を残し、耐久ワークフローを取り消し、取り消せなければ印を書き、停止結果を回の結果として書いて返す |
| `_vanished_result` | 同上 | 新設 | `_vanished_result(inv: Invocation, found: Vanish, cancelled: bool, kept: Optional[bool]) -> dict[str, Any]` | 消えた子・保存の止まりの `interrupted` の停止結果を組む（状態の保存先を読まない） |
| `_cancel_leftover` | 同上 | 新設 | `_cancel_leftover(root: Path, state_dir: Path, url: Optional[str]) -> None` | 取り消せなかった印があれば取り消しを試み、取り消せたら印を消す。取り消せなければ `LeftoverRunning` を上げる |
| `advance` | 同上 | 変更 | `advance(root: Path, inv: Invocation, reply: Optional[Reply], exit_with: Callable[[dict[str, Any]], None], url: Optional[str] = None) -> dict[str, Any]` | `durable.session` の `before` に `_cancel_leftover` を渡し、`LeftoverRunning` を `refused` の結果にする。`_watch` が `vanished` を返したら `_settle_vanished` の結果で `exit_with` を呼ぶ |
| `_finish` | 同上 | 変更 | 変えない（`(inv: Invocation) -> dict[str, Any]`） | 回の結果を書いた後に `steps.drop_used_outcomes` を呼ぶ |

型（どれも `@dataclass(frozen=True)`）:

- `ChildSight`: `step: str`・`pid: int`・`alive: bool`（組に成員が残る）・`finished_at: Optional[float]`（終わりを受けた印の時刻。`time.monotonic()`）・`outcome: Optional[dict[str, Any]]`（印の読み終えた結果）
- `Streak`: `first: float`（最初に「記録が残り組が終わり印が無い」を見た時刻）・`count: int`（続いた見回りの回数）
- `Vanish`: `step: str`・`pid: int`・`kind: str`（`vanished` は子が消えた、`stuck` は結果の保存の止まり）・`outcome: Optional[dict[str, Any]]`
- 例外 `LeftoverRunning(Exception)`: 取り消せていない耐久ワークフローの識別子を持つ

- `_settle_vanished`
  - 事前条件: `durable.session` の中（DBOS を起動した後）から呼ぶ
  - 事後条件: 回の結果のファイル（`results/<run_id>.json`）に停止結果があり、回の記録が更新されている。取り消せなかったときは `steps/cancel-pending.json` がある
  - 副作用: DBOS の取り消し・ファイルの書き込み（読み終えた結果・取り消せなかった印・回の結果・回の記録）
- `_cancel_leftover`
  - 事前条件: `durable.session` の `before`（キーのロックを取った後、DBOS の起動の前）から呼ぶ
  - 事後条件: 戻ったときは、印が無いか、印の耐久ワークフローを取り消して印を消した
  - 副作用: 印の回の DBOS の記録を書き換える（`durable.cancel_before_launch`）。印を消す

印のファイル（`steps/cancel-pending.json`）は、設計書の識別子（`workflow_id`）に加えて回のキー（`key`）を持つ。SQLite の保存先はキーごとにファイルが分かれ（`durable.run_url`）、取り消す先のデータベースを決めるのにキーが必要なためである。`NDF_PROGRESS_DB` の URL は秘密を含みうるので書かず、取り消すときに `_url()` から読み直す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_observe` | 記録を読めない（消えかけ・書きかけ） | 流れが消す途中 | `steps.own_children` | その記録を観測に入れない | 無し | 次の見回りで読み直す |
| `_settle_vanished` | 取り消しが偽 | DBOS の記録の書き込みの失敗など | `durable.cancel` | 取り消せなかった印を書き、停止結果に取り消せなかったことを足す | 説明に「耐久ワークフローを取り消せなかった。次の `next` は取り消しを確かめてから進む」 | 次の `next` が `_cancel_leftover` で取り消しを試みる |
| `_settle_vanished` | 読み終えた結果を書けない | 保存先の `OSError` | `steps.keep_outcome` | 結果を残さずに続ける | 説明に「結果を保存できなかったので、やり直しでは `probe` で済んだかを確かめてから打ち直す」 | やり直しはコマンドを打ち直す（`probe` があれば済んだ操作を繰り返さない） |
| `_settle_vanished` | 取り消せなかった印を書けない | 保存先の `OSError` | `files.write_json` | 停止結果の説明に、取り消せなかった耐久ワークフローの識別子と、印を残せなかったことを足して続ける | 同上の説明 | 次の `next` は取り消しを確かめずに進むので、古い流れが回復で動きうる。conductor は説明を利用者へ伝える（「並行と排他」） |
| `_cancel_leftover` | 取り消しが例外で終わる | DBOS のデータベースが壊れているなど | `durable.cancel_before_launch` | `LeftoverRunning` を上げる | `advance` が `refused`「前の回の耐久ワークフロー <識別子> を取り消せていないので、新しい回を始めない」 | 印を残す。次の `next` で再び試す |
| `_cancel_leftover` | 印が壊れている | 書きかけ | `files.read_json` が None | 印を消さずに `LeftoverRunning`（識別子は「読めない印」） | `refused` の説明に印のパスを載せる | 利用者が印を確かめて消す |

`_cancel_leftover` は、印が壊れていても消さない。壊れた印を消すと、取り消せていない古い流れが残ったまま新しい回を始め、設計書の決定 2 が防ぎたい 2 つの流れになりうるためである。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `judge_children` | 印あり・`now - finished_at >= finish_limit` | `Vanish(kind="stuck", outcome=印の結果)` |
| `judge_children` | 印あり・上限の前 | 判定なし。その子の続き具合を消す |
| `judge_children` | 印なし・組が生きている | 判定なし。続き具合を消す |
| `judge_children` | 印なし・組が終わっている・続き具合なし | 判定なし。`Streak(first=now, count=1)` |
| `judge_children` | 印なし・組が終わっている・`count + 1 >= 2` かつ `now - first >= grace` | `Vanish(kind="vanished", outcome=None)` |
| `judge_children` | 印なし・組が終わっている・上の条件に足りない | 判定なし。`count` を 1 増やす |
| `_watch` | 耐久ワークフローが待ちでない | `("done", None)`（今と同じ。見回りより先に見る） |
| `_watch` | 待ちの目印が新しい | `(GATE, 目印)`（今と同じ） |

- 繰り返しの終わる条件: `_watch` は耐久ワークフローの終わり・目印・判定のどれかで返る。子が動き続ける間は、ステップの上限で `steps.run` が打ち切るまで返らない（受け入れ条件 5）
- 計算量の注意: 見回りは 0.2 秒ごとに `steps/` の `*.pid.json` を読む。記録は流れているステップの数（プランは順に打つので多くは 1）だけで、読むファイルは少ない。観測に現れなくなったステップの続き具合は、返す `memo` から外す

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 結果の保存の上限 | 設定値 | `plugins/ndf/contracts/limits/plan.step-finish.json` の `seconds` | 30 |
| 猶予の秒 | 設定値 | `procs.stop-tree` の `seconds`（`process_group.grace_seconds()` で読む。#5004 の詳細設計） | 3 |
| 続けて見る回数 | 定数 | `runner.py` の `VANISH_SIGHTS` | 2 |
| 取り消せなかった印 | ファイル | `<状態の保存先>/steps/cancel-pending.json`（`workflow_id`・`key`） | 無い |

続けて見る回数は設定にしない。設計書の決定 1 が 2 回と決めた値で、変えたい利用例が無いためである。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 主の流れの見回りと、耐久ワークフローの流れの `steps.run` | 終わりを受けた印（同じプロセスの中の辞書） | `steps` のモジュールの `threading.Lock` の中で読み書きする | 印はプロセスの中だけにあり、プロセスが落ちれば消える。回復で流れ直した `steps.run` が書き直す |
| 主の流れの見回りと `steps.run` | 子の記録のファイル | 読むだけ（#4806 の `steps/.lock` は取らない） | 消えかけ・書きかけは観測に入れず、次の見回りで読み直す |
| `ndf plan next` の 2 つの起動 | `steps/cancel-pending.json` | 今のプランのロック（`runner.plan_lock`）とキーのロック（`durable.session`）の中で読み書きする | 取り消しは同じ識別子へ何度打っても同じ結果。印は取り消せた後にだけ消す |
| 取り消した後に戻った止まっていた流れ | DBOS の記録 | DBOS が次の耐久ステップで取り消し済みの流れを止める（設計書の決定 2 の代償） | その間にステップの子は無く、作業場所は書かれない |

見回りが子の記録のロックを取らないのは、0.2 秒ごとの読みで、ステップの起動と見張りの更新（#4806）を待たせないためである。記録の読み違いは、2 回の見回りと猶予の秒で吸収する。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_settle_vanished` | ステップ・子の pid・判定の種類・取り消せたか | ログ（warning）と停止結果の説明 | 子の記録から読んだ文字列（#4806 の C1 の扱いと同じ） |
| `_settle_vanished` | 読み終えた結果 | 停止結果の `metrics.step_outcome` | 結果に残る秘密（`steps.run` が伏せた後の値だけを載せる） |
| `_cancel_leftover` | 取り消しを試みた識別子と結果 | ログ（info・warning） | データベースの URL |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `judge_children` | `core/plan/wait_decide.py` の待ちの判定 | `grep -rn 'def ' plugins/ndf/src/ndf/core/plan/wait_decide.py` | 使えない。工程の待ちの判定で、子の記録を見ない |
| `_observe` | `steps.running_steps` | `steps.py` を読んだ | 記録の読み方（`_read_record`）を共有する。`running_steps` は親で絞らず、別のホストの記録も数えるので、そのままは使えない |
| `_settle_vanished` | `cli._exit_with`・`runner._finish` | `cli.py`・`runner.py` を読んだ | 抜け方は `exit_with` を使う。`_finish` は耐久ワークフローの結果を待つので使えない |
| `_vanished_result` | `runner._restart_of`・`_run_item`・`_pr_items` | `runner.py` を読んだ | 使う（やり直しの `next` と items の先頭を今の停止結果と同じにする） |
| `_cancel_leftover` | `durable.cancel_before_launch`・`durable.session` の `before` | `durable.py` を読んだ | 使う。DBOS を起動せずに取り消す関数と、起動の前に打つ口がすでにある（#4575） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `judge_children` | 組が終わり印が無い観測を、時計を猶予の秒まで進めて 2 回渡すと `vanished` | 1 回目は判定なし。2 回目でも猶予の秒に届かなければ判定なし。組が生きていれば何回渡しても判定なし（受け入れ条件 5） | 印があり上限の前なら判定なし（受け入れ条件 6）。上限を過ぎると `stuck` で印の結果を持つ |
| `_observe` | `parent` が自分の pid の記録だけを返す | `parent` の無い記録・予約（`state` が `reserved`）は返さない | `parent` が別の pid の記録（前の回の親が残した記録）は返さない |
| `_settle_vanished` | 取り消しの差し替えに渡る識別子が `<run_id>-plan` で、結果のファイルの名前は `<run_id>`。結果は `interrupted` で、説明にステップと pid が載る | `stuck` なら `steps/<ステップ>.outcome.json` が書かれ、`metrics.step_outcome` が載る | 取り消しを失敗に差し替えると、印が書かれ、説明に取り消せなかったことが載る |
| `_cancel_leftover` | 印が無ければ何もしない。取り消しの差し替えが成功すれば印を消す | — | 取り消しが失敗し続ける間は `LeftoverRunning`。`advance` は `refused` を返し、耐久ワークフローを起動しない |
| `advance` | 子が消えると、回の結果のファイルに停止結果が書かれてから `exit_with` が同じ停止結果で呼ばれる（受け入れ条件 3） | — | — |

## 終わりを受けた印と読み終えた結果（`steps.py`）

満たす決定: 決定 1・4、受け入れ条件 1・4・6

分け方の理由: 印の書き込み（`_mark_finished`・`_clear_mark`）は `run` だけが呼ぶ内部の関数にし、読む口（`finish_mark`）だけを公開する。読み終えた結果のファイルの書き込み（`keep_outcome`）は主の流れが呼び、読み込み（`_kept_outcome`）は `run` が呼ぶ。どちらも同じ `steps/<ステップ>.outcome.json` の形を扱うので、同じモジュールに置く。シグナルで終わった子の停止理由は `outcome_of` を変えずに `_signal_outcome` で作る。`outcome_of` は `probe` の結果の読み取りにも使うので、子の pid を持たない呼び出しを変えないためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `run` | `plugins/ndf/src/ndf/core/plan/steps.py` | 変更 | 変えない（`(ctx: StepContext, step: Step) -> dict[str, Any]`） | 子の記録の確かめの後に読み終えた結果を探し、あれば打たずに返す。子の回収の直後に印を付け、結果を読み終えたら印に足し、戻るときに印を消す |
| `finish_mark` | 同上 | 新設 | `finish_mark(state_dir: Path, step_id: str) -> Optional[FinishMark]` | 同じプロセスの中の印を返す |
| `_mark_finished` | 同上 | 新設 | `_mark_finished(state_dir: Path, step_id: str, outcome: Optional[dict[str, Any]] = None) -> None` | 印を付ける（初回は時刻を、2 回目は時刻を保ったまま結果を足す） |
| `_clear_mark` | 同上 | 新設 | `_clear_mark(state_dir: Path, step_id: str) -> None` | 印を消す |
| `own_children` | 同上 | 新設 | `own_children(state_dir: Path, parent: int) -> dict[str, int]` | `parent` が `parent`・`host` がこのホスト・`pid` が整数・`state` が `reserved` でない記録の、ステップと pid を返す |
| `_read_record` | 同上 | 新設 | `_read_record(path: Path) -> Optional[dict[str, Any]]` | 子の記録を読み、読めないか辞書でなければ None（`_live_start` と共有） |
| `keep_outcome` | 同上 | 新設 | `keep_outcome(state_dir: Path, step_id: str, outcome: dict[str, Any]) -> bool` | 読み終えた結果を `steps/<ステップ>.outcome.json` へ書き、書けたかを返す |
| `_kept_outcome` | 同上 | 新設 | `_kept_outcome(state_dir: Path, step_id: str) -> Optional[dict[str, Any]]` | 読み終えた結果のファイルを読み、形が合えば返して「使った」に数える |
| `drop_used_outcomes` | 同上 | 新設 | `drop_used_outcomes(state_dir: Path) -> None` | このプロセスで使った読み終えた結果のファイルを消す |
| `_signal_outcome` | 同上 | 新設 | `_signal_outcome(step: Step, pid: int, code: int) -> dict[str, Any]` | 結果 JSON を出さずにシグナルで終わった子の結果（`exit_cause` に無ければ `interrupted`、説明にステップ・pid・シグナルの番号） |
| `_keep_stderr` | 同上 | 変更 | 変えない（`(ctx, step, stderr) -> None`） | ログを書けない（`OSError`）ときは警告を出して戻る（変える前は例外が上がった） |

子の記録の `parent`（プランの親の pid）は、#4806 の詳細設計の予約（`steps._reserve`）が `parent_started` と組で書くので、この設計では書き込みを足さない。

`FinishMark` は `@dataclass(frozen=True)` で、`at: float`（`time.monotonic()`）と `outcome: Optional[dict[str, Any]]` を持つ。印は `(str(state_dir), step_id)` をキーにした辞書に置く。

- `run`
  - 事後条件: 戻ったとき、そのステップの印は無い（例外で抜けたときも `finally` で消す）
  - 副作用: 印の読み書き。読み終えた結果のファイルを読む
- `keep_outcome`
  - 副作用: ファイルを書く（`files.write_json`。一時ファイルを書いてから置き換える）
- `drop_used_outcomes`
  - 副作用: ファイルを消す。消せなくても例外にしない

読み終えた結果を使ったら、すぐには消さず、回の終わり（`runner._finish`）で消す。返した直後に消すと、耐久ステップの結果を保存する前にプロセスが落ちたとき、回復でコマンドを打ち直すためである（設計書の「解き方の全体像」）。「使った」は同じプロセスの中の集合に残し、別のプロセスの回のファイルは消さない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_keep_stderr` | `OSError` | ログの保存先が無い・書けない | `open`・`write` | 警告をログに出して戻る。ステップの結果はそのまま返す | 無し（ステップの結果は変わらない） | その回の標準エラーは残らない |
| `_kept_outcome` | 読めない・JSON でない・`status` が知らない値 | 書きかけ・壊れた | `files.read_json`・形の確かめ | 無いものとして扱い、コマンドを打つ。警告をログに出す | 無し | `probe` を持つステップは済んだ操作を繰り返さない |
| `keep_outcome` | `OSError` | 保存先を書けない | `files.write_json` | 偽を返す | 呼ぶ側が説明に足す | 無し |
| `drop_used_outcomes` | `OSError` | 消せない | `Path.unlink` | 警告をログに出して続ける | 無し | 次の回が同じ結果を使いうる。結果は同じステップの読み終えた結果なので、作業を繰り返さない |
| `own_children` | 記録を読めない | 消えかけ・書きかけ | `_read_record` | その記録を返さない | 無し | 次の見回りで読み直す |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `run` | 読み終えた結果のファイルがある | 子の記録の確かめ（`ensure_previous_stopped`）の後、`probe` とコマンドを打たずにその結果を返す |
| `run` | 結果 JSON が無く、終了コードが負 | `_signal_outcome` の結果 |
| `run` | 結果 JSON が無く、終了コードが 0 以上 | 今と同じ（`outcome_of`） |
| `run` | 結果 JSON がある | 今と同じ（`outcome_of`）。シグナルで終わっていても結果 JSON を優先する |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 終わりを受けた印 | 型・プロセスの中の辞書 | `steps.py` の `_MARKS`（`threading.Lock` の `_MARKS_LOCK` で守る） | 空 |
| 使った読み終えた結果 | プロセスの中の集合 | `steps.py` の `_USED_OUTCOMES` | 空 |
| 読み終えた結果のファイル名の末尾 | 定数 | `steps.py` の `OUTCOME_SUFFIX` | `.outcome.json` |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_keep_stderr` | ログを書けなかったことと保存先のパス | ログ（warning） | 標準エラーの中身 |
| `_signal_outcome` | ステップ・pid・シグナルの番号 | ステップの結果の説明 | 無し |
| `keep_outcome` | 読み終えた結果 | `steps/<ステップ>.outcome.json` | 秘密（`run` が `run_log.redact` を通した後の結果だけを印に残す） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `keep_outcome`・`_kept_outcome` | `core/plan/files.py` の `write_json`・`read_json` | `files.py` を読んだ | 使う |
| `_read_record` | `steps._live_start` の読み方 | `steps.py` を読んだ | `_live_start` の読み込みの部分を切り出して共有する |
| `finish_mark` ほか印の関数 | `core/plan/records.py` の記録 | `grep -n '^def ' plugins/ndf/src/ndf/core/plan/records.py` | 使えない。どれもファイルに書く記録で、プロセスが落ちた後に残るとほかの回の判定を誤らせる |
| `_signal_outcome` | `steps._plain` | `steps.py` を読んだ | 使う（結果の形を `_plain` で作る） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `run` | 子の終わりの後、結果を読む前に印が付き、読み終えると結果が足され、戻ると消える | 読み終えた結果のファイルがあると、子の起動の差し替えも `probe` も呼ばれずにその結果が返る | 例外で抜けても印が消える |
| `_signal_outcome` | 終了コード -15 で `interrupted`、説明にステップと pid と 15 | `exit_cause` に -15 があればその種類 | — |
| `_keep_stderr` | 書ける保存先なら今と同じ | 標準エラーが空なら何もしない | 保存先が無いとき、`run` の結果はそのまま返る（決定 4） |
| `own_children` | 自分の pid の記録だけ | 予約・`parent` の無い記録は返さない | 壊れた記録は返さない |
| `keep_outcome` | 書けば真 | — | 書けなければ偽 |
| `drop_used_outcomes` | 使ったファイルだけを消す | 使っていないファイルは残す | 消せなくても例外にならない |

## 耐久ワークフローの取り消し（`durable.py`）

満たす決定: 決定 2、受け入れ条件 4

分け方の理由: 起動した後の取り消しは、起動の前の取り消し（今の `cancel_before_launch`）と別の関数にする。起動した後は DBOS のクライアントを開かずに、起動中の `DBOS` から取り消すためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `cancel` | `plugins/ndf/src/ndf/core/durable.py` | 新設 | `cancel(workflow_id: str) -> bool` | `DBOS.cancel_workflow(workflow_id)` を呼び、状態が `CANCELLED` になったかを返す |

- `cancel`
  - 事前条件: `session` の中（DBOS を起動した後）
  - 事後条件: 真なら、その耐久ワークフローは回復で流れ直さない
  - 副作用: DBOS の記録を書き換える

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `cancel` | DBOS の例外 | データベースの書き込みの失敗 | `DBOS.cancel_workflow` | 偽を返し、例外の種類をログ（warning）に出す | 呼ぶ側が説明に足す | 呼ぶ側が取り消せなかった印を残す |
| `cancel` | 呼んだ後の状態が `CANCELLED` でない | 先に終わった（`SUCCESS`・`ERROR`） | `status` | 偽を返す | 同上 | 同上。次の `next` の取り消しは終わった流れに対して成功し、印を消す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `cancel` | 待ちの耐久ワークフローを取り消すと真で、状態が `CANCELLED` | 既に終わった流れは偽 | `cancel_workflow` の差し替えが例外を上げると偽 |

## 結果の保存の上限とプランの結果の形（契約）

満たす決定: 決定 1、受け入れ条件 1

分け方の理由: 上限は `contracts/limits/` の方針に置き、`runner` だけが読む（設計書の「入出力のコントラクト」）。

プランの結果のスキーマの `metrics` は、知らない欄を許さない（`additionalProperties` が偽）。そのため `metrics.step_outcome` は任意の欄として足す。設計書の「プランの結果 JSON の形は変えない」は、今ある欄と停止理由の一覧を変えないことを指す。任意の欄を足しても、今の結果はそのまま検査を通る。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| 上限の方針 | `plugins/ndf/contracts/limits/plan.step-finish.json` | 新設 | `{"summary", "seconds": 30, "read_by": ["ndf.core.plan.runner"]}` | 子の終わりを受けてから `steps.run` が戻るまでを待つ上限を持つ |
| `metrics.step_outcome` | `plugins/ndf/contracts/schemas/io/plan.result.schema.json` | 新設 | `object`（ステップの結果の欄。任意） | 保存の止まりで打ち切ったときの読み終えた結果を載せる |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| 上限の方針 | 形の検査に落ちる | 欄の書き誤り | `limits.table()` | 実装の中で直す | 無し | 無し |
| `metrics.step_outcome` | 結果の検査に落ちる | 欄の型の誤り | 結果の形の検査のテスト | 実装の中で直す | 無し | 無し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 上限の方針 | `limits.seconds("plan.step-finish")` が 30 | — | — |
| `metrics.step_outcome` | 保存の止まりの停止結果が結果の形の検査を通る | 欄の無い今の結果も通る | — |
