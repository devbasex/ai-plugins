# プランのステップ: 子が結果を書かずに消えたら、親が待ちを抜けてステップを失敗で返すの詳細設計（#5164）

元の設計書: [issue-5164-design.md](./issue-5164-design.md)

この文書は、#5004 と #4806 の詳細設計を実装した後のコードに足す分を書く（実装の順は #5004 → #4806 → #5164。設計書の「影響と危険」）。前提のコードには、#5004 が足す起動のマーカー（環境変数 `NDF_STEP_LAUNCH` と子の記録の `launch`）と止める猶予 `grace_seconds()`、#4806 が足す見張りのプロセス（子の記録の `seen` を 30 秒ごとに更新する）と記録のロック `steps/.lock` がある。

この文書の言葉（主の流れ・耐久ワークフローの流れ・耐久ステップ・終わりを受けたマーカー・回）は、設計書の「この文書の言葉」の表にある。「保存の止まり」は、子は終わったのに DBOS がステップの結果を保存し終えない状態を、「読み終えた結果」は、子の結果 JSON を読んで解釈したものを指す。

## モジュールマップ

```text
plugins/ndf/
├── contracts/
│   ├── limits/
│   │   └── plan.step-finish.json *     … 結果の保存の上限（新設）
│   └── schemas/io/
│       └── plan.result.schema.json     … metrics.step_outcome・metrics.step_call を足す（変更）
├── src/ndf/core/
│   ├── durable.py                      … 動いている耐久ワークフローを取り消す（変更）
│   └── plan/
│       ├── steps.py                    … 終わりを受けたマーカー・読み終えた結果のファイル・シグナルの停止理由・ログの失敗（変更）
│       └── runner.py                   … 主の流れの見回り・消えた子の結果・取り消せなかったマーカー（変更）
└── tests/
    ├── core/plan/test_steps.py
    └── core/plan/test_runner.py
```

依存の向き: `core/plan/runner` → `core/plan/steps`・`core/durable`・`process_group`。`steps` は `runner` を読まない（マーカーは `steps` が持ち、`runner` が読む）。どれも一方向で、輪は無い。

分け方の理由: 終わりを受けたマーカーは、それを書く耐久ワークフローの流れ（`steps.run`）と同じモジュールに置き、主の流れ（`runner._watch`）は読むだけにする。マーカーの形と寿命を、書く側の 1 か所で決めるためである。消えたかの判定は、見回りごとの観測を引数に取る純粋な関数（`judge_children`）に分ける。テストが時計と観測を差し替え、見回りを回数で進められるようにするためである（設計書の「テスト設計」）。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/contracts/limits/plan.step-finish.json` | 新設 | 子の終わりを受けてから耐久ステップの結果の保存が終わるまでを待つ上限と、取り消しの応答を待つ上限 | — | JSON | `seconds`（30）・`cancel`（10）・`read_by`（`ndf.core.plan.runner`） |
| `plugins/ndf/contracts/schemas/io/plan.result.schema.json` | 変更 | プランの結果の形 | — | JSON | `metrics.step_outcome`・`metrics.step_call`（新設。どちらも任意の欄） |
| `plugins/ndf/src/ndf/core/durable.py` | 変更 | 耐久ワークフローの殻 | `dbos` | モジュール | `cancel`（新設。応答の期限つき）、`within`（新設） |
| `plugins/ndf/src/ndf/core/plan/steps.py` | 変更 | ステップを打ち、結果を読む | `process_group`・`files` | モジュール、`StepContext`・`FinishMark`・`KeptOutcome`・`StalledCall` | `run`（変更）、`_keep_stderr`（変更）、`finish_mark`（新設）、`_mark_finished`（新設）、`clear_mark`（新設）、`own_children`（新設）、`_read_record`（新設。`_live_start` と共有）、`keep_outcome`（新設）、`_kept_outcome`（新設）、`input_digest`（新設）、`drop_kept_outcomes`（新設）、`_signal_outcome`（新設）、`StepContext`（変更: `run_id`・`stalled`・`nth` を足す）、`FinishMark`・`KeptOutcome`・`StalledCall`（新設） |
| `plugins/ndf/src/ndf/core/plan/runner.py` | 変更 | プランの回を進める | `steps`・`durable`・`process_group` | モジュール、`ChildSight`・`Vanish`・`Streak`・`RecordCache` | `_watch`（変更）、`assemble`（変更）、`_has_result`（新設）、`_resume_same`（新設）、`_stalled_call`（新設）、`_spec`（変更: `stalled` を入れる）、`run_step`（変更: `StepContext` に `run_id`・`stalled`・`nth` を渡す）、`advance`（変更: 引数名 `on_gate` → `exit_with`）、`_finish`（変更）、`_perform`（変更: 耐久ステップの後にマーカーを消す）、`judge_children`（新設）、`_observe`（新設）、`_settle_vanished`（新設）、`_vanished_result`（新設）、`_cancel_leftover`（新設）、`ChildSight`・`Vanish`・`Streak`（新設） |
| `plugins/ndf/tests/core/plan/test_steps.py` | 変更 | マーカー・読み終えた結果・シグナル・ログの失敗のテスト | `steps` | テスト | — |
| `plugins/ndf/tests/core/plan/test_runner.py` | 変更 | 見回り・取り消し・取り消せなかったマーカーのテスト | `runner` | テスト | — |

受け入れ条件 3（続く `ndf progress wait` が工程の失敗を返す）は、プランの親が停止結果を回の結果のファイルへ書いてから抜けることで満たす。工程の側は、そのファイルと親の終わりを読む今の経路を使い、コードを変えない。受け入れ条件 3 のテストは `test_runner.py` に置き、親が停止結果をファイルへ書いてから `exit_with` で抜けることを縛る。

## 主の流れの見回り（`runner.py`）

満たす決定: 決定 1・2、受け入れ条件 1・2・3・5・6

分け方の理由: 決定 1。観測（`_observe`。ファイルとプロセスを読む）・判定（`judge_children`。純粋）・後始末（`_settle_vanished`。取り消しと結果の書き込み）の 3 つに分ける。判定だけを回数と時計で縛るテストを書くためである。

`advance` の引数 `on_gate` は、名前を `exit_with` に改める。承認待ちと子の消失の 2 つの抜け方で、同じ「結果を出して DBOS を閉じずに抜ける」関数を呼ぶためである。名前は呼ぶ側の `cli._exit_with` と同じにする。位置で渡しているので、呼ぶ側は変わらない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_watch` | `plugins/ndf/src/ndf/core/plan/runner.py` | 変更 | `_watch(inv: Invocation, baseline: Optional[dict[str, Any]]) -> tuple[str, Any]` | 耐久ワークフローの終わり・待ちのマーカーに加え、見回りごとに `_observe` と `judge_children` を呼び、消えた子を見つけたら `("vanished", Vanish)` を返す |
| `judge_children` | 同上 | 新設 | `judge_children(seen: Sequence[ChildSight], memo: Mapping[str, Streak], now: float, grace: float, finish_limit: float) -> tuple[Optional[Vanish], dict[str, Streak]]` | 観測と前の見回りまでの続き具合から、消えた子か保存の止まりを決め、次の見回りへ渡す続き具合を返す |
| `_observe` | 同上 | 新設 | `_observe(inv: Invocation, cache: RecordCache) -> list[ChildSight]` | 自分が書いたこのホストの子の記録と、このプロセスの終わりを受けたマーカーから観測を作る。記録は `steps/` の列挙と stat で変化を見て、変わった記録だけを読み直す。記録の無いマーカーも観測に入れる |
| `_settle_vanished` | 同上 | 新設 | `_settle_vanished(inv: Invocation, found: Vanish) -> dict[str, Any]` | 終わりを受けたマーカー（`FinishMark`）にある読み終えた結果を子の pid と一緒に残し、取り消せなかったマーカー（`steps/cancel-pending.json`）を先に書き、応答の期限つきで耐久ワークフローを取り消し、結果に応じて取り消せなかったマーカーを消すか残し、停止結果を返す。回の結果として書くのは、取り消せなかったマーカーか取り消しのどちらかで次の回を守れるときだけ |
| `_vanished_result` | 同上 | 新設 | `_vanished_result(inv: Invocation, found: Vanish, cancelled: bool, marked: bool, kept: Optional[bool]) -> dict[str, Any]` | 消えた子・保存の止まりの `interrupted` の停止結果を組む（状態の保存先を読まない）。`cancelled` は取り消しを確かめられたか、`marked` は取り消せなかったマーカーを書けたか、`kept` は読み終えた結果を残せたか（終わりを受けたマーカーが無く、残す結果が無いときは `None`）。説明の文はこの 3 つから選ぶ |
| `_cancel_leftover` | 同上 | 新設 | `_cancel_leftover(root: Path, state_dir: Path, url: Optional[str]) -> None` | 取り消せなかったマーカーがあれば取り消しを試み、取り消せたらマーカーを消す。取り消せなければ `LeftoverRunning` を上げる |
| `advance` | 同上 | 変更 | `advance(root: Path, inv: Invocation, reply: Optional[Reply], exit_with: Callable[[dict[str, Any]], None], url: Optional[str] = None) -> dict[str, Any]` | `durable.session` の `before` に `_cancel_leftover` を渡し、`LeftoverRunning` を `refused` の結果にする。`_watch` が `vanished` を返したら `_settle_vanished` の結果で `exit_with` を呼ぶ |
| `_finish` | 同上 | 変更 | 変えない（`(inv: Invocation) -> dict[str, Any]`） | 回の結果を書いた後に、回の記録の `prev` とこの回の `run_id` を渡して `steps.drop_kept_outcomes` を呼ぶ |
| `_stalled_call` | 同上 | 新設 | `_stalled_call(state_dir: Path, prev: Optional[str]) -> Optional[steps.StalledCall]` | 1 つ前の回が結果の保存の止まりで打ち切られたなら、保存が止まった呼び出し（回・ステップ・`nth`）を返し、そうでなければ None を返す。前の回の結果のファイル（`results/<prev>.json`）の `metrics.step_call` から読む。`metrics.step_call` は、`_settle_vanished` が保存の止まりで回の結果を書くときだけ載せる欄である。欄が無いか形が合わなければ None |
| `_spec` | 同上 | 変更 | 変えない | 耐久ワークフローへ渡す引数に、`_stalled_call(state_dir, 回の記録の prev)` の値を辞書にして `stalled` として入れる |
| `run_step` | 同上 | 変更 | 変えない | `StepContext` を作るときに、`spec` の `run_id`・`stalled` と、この回でそのステップを打つ何回目か（`nth`）を渡す |
| `assemble` | 同上 | 変更 | 変えない | `--after` が前の回を指しても、その回の結果のファイル（`results/<run_id>.json`）が無ければ同じキーを選ぶ（`restart` の条件に `_has_result` を足す）。前の回の記録と違うキーを選んだら、前の回の識別子を `prev` として回の記録へ書く |
| `_has_result` | 同上 | 新設 | `_has_result(state_dir: Path, run_id: str) -> bool` | 回の結果のファイル（`result_path(state_dir, run_id)`）があるか。データベースの種類によらない終わりの記録として `assemble` が読む |
| `_resume_same` | 同上 | 新設 | `_resume_same(inv: Invocation) -> dict[str, Any]` | 今回と同じ開始点で `--after` を付けない `next` のコマンドを返す（取り消しもマーカーも確かめられず、回を終えなかったときの再試行） |
| `_perform` | 同上 | 変更 | 変えない | `run_step`（耐久ステップ）から戻った後、`finally` で `steps.clear_mark` を呼ぶ。DBOS は耐久ステップの関数が戻ってから結果を保存し、保存を終えてから `_perform` へ戻るので、マーカーは結果の保存が終わるまで残る |

型（どれも `@dataclass(frozen=True)`）:

- `ChildSight`: `step: str`・`pid: int`・`recorded: bool`（子の記録が残る）・`alive: bool`（組に成員が残る。記録が無ければ偽）・`finished_at: Optional[float]`（終わりを受けたマーカーの時刻。`time.monotonic()`）・`outcome: Optional[dict[str, Any]]`（マーカーの読み終えた結果）
- `RecordCache`: 記録のパスごとの `(st_ino, st_mtime_ns, st_size)` と、前に読んだ中身。主の流れの `_watch` が 1 つ持つ
- `Streak`: `first: float`（最初に「記録が残り組が終わりマーカーが無い」を見た時刻）・`count: int`（続いた見回りの回数）
- `Vanish`: `step: str`・`pid: int`・`kind: str`（`vanished` は子が消えた、`stuck` は結果の保存の止まり）・`outcome: Optional[dict[str, Any]]`
- 例外 `LeftoverRunning(Exception)`: 取り消せていない耐久ワークフローの識別子を持つ

- `_settle_vanished`
  - 事前条件: `durable.session` の中（DBOS を起動した後）から呼ぶ
  - 事後条件: 取り消しを確かめられたか、取り消せなかったマーカー（`steps/cancel-pending.json`）を書けたときは、回の結果のファイル（`results/<run_id>.json`）に停止結果があり、回の記録が更新されている。マーカーを書けず、取り消しも確かめられなかったときは、回の結果を書かない（下の順序）
  - 副作用: DBOS の取り消し・ファイルの書き込み（読み終えた結果・取り消せなかったマーカー・回の結果・回の記録）

`_settle_vanished` は、次の順に進める。ここで「マーカー」は 2 つある。1 つは耐久ワークフローの流れが子の終わりを受けたときに残す「終わりを受けたマーカー」（`FinishMark`。プロセスの中だけにある）で、もう 1 つは取り消しを確かめていない耐久ワークフローを指す「取り消せなかったマーカー」（`steps/cancel-pending.json`）である。手順 2・4・5・6 で書く・消す・残すのは、取り消せなかったマーカーだけである。取り消しを試す前に取り消せなかったマーカーを書くのは、取り消しの途中でプロセスが止まっても、次の `ndf plan next` が残った耐久ワークフローを照合できるようにするためである。

1. 終わりを受けたマーカーに読み終えた結果があれば、マーカー（子の pid・呼び出しの `nth`・ステップの入力の要約値を持つ）と一緒に `steps.keep_outcome` で残す。ファイルの `run` はこの回である。手順 6 で回を終えずに抜けても、同じ回の回復がこのファイルを使う（下の「読み終えた結果を使う呼び出し」）
2. 取り消せなかったマーカー（`workflow_id`・`key`）を書く。この時点では「取り消しを確かめていない」の意味である
3. `durable.cancel` を、応答の期限（`plan.step-finish` の `cancel`。10 秒）つきで呼ぶ
4. 取り消しを確かめられたら、取り消せなかったマーカーを消す。消せなくても続ける（次の `next` の `_cancel_leftover` が、取り消し済みの流れに取り消しを打ち直してマーカーを消す）
5. 取り消しを確かめられなければ（偽・期限切れ）、取り消せなかったマーカーを残す
6. 手順 2 で取り消せなかったマーカーを書けず、手順 3 でも取り消しを確かめられなかったときは、回を終えず（回の結果を書かず、回の記録も終わりにしない）、`exit_with` で抜ける。停止結果の説明に「耐久ワークフロー <識別子> の取り消しを確かめられず、記録も残せなかった。次の `next` はこの回を DBOS の回復で続ける」を足す。停止結果の `routes` の再試行のコマンドは、`_restart_of` でなく `_resume_same` で組む。今回と同じ開始点で、`--after` を付けない `next` である。下の「終わっていない回の続け方」のとおり、このコマンドは同じキーを選び、DBOS の起動の回復がこの回の流れを 1 つだけ続ける
7. それ以外は、停止結果を回の結果として書く。続けて、回の記録の `prev` だけを渡して `steps.drop_kept_outcomes` を呼び、`exit_with` で抜ける。手順 1 で書いたファイルは `run` がこの回なので消えない
- `_cancel_leftover`
  - 事前条件: `durable.session` の `before`（キーのロックを取った後、DBOS の起動の前）から呼ぶ
  - 事後条件: 戻ったときは、マーカーが無いか、マーカーの耐久ワークフローを取り消してマーカーを消した
  - 副作用: マーカーの回の DBOS の記録を書き換える（`durable.cancel_before_launch` を `durable.within` で応答の期限つきに呼ぶ。期限は `_settle_vanished` と同じ `plan.step-finish` の `cancel`、10 秒）。マーカーを消す

終わっていない回の続け方は、DBOS を起動する前の回の選び方（`runner.assemble`）で次のとおり決める。

- 同じプランで同じ開始点の `next` は、前の回の記録（`run.json`）のキーの回が終わっていなければ、今と同じく同じキーを選ぶ（`choose_run`）。`_resume_same` の返すコマンドはこれに当たる
- `--after <run_id>` が前の回を指していても、その回の結果のファイル（`results/<run_id>.json`）が無ければ、新しい回を始めず同じキーを選ぶ。この設計で `assemble` の `restart` の条件に「前の回の結果のファイルがある」（`_has_result`）を足す。終わりの判定に今の `_finished` を使わないのは、`_finished` が SQLite の `retired/` だけを見るためである。そのため今の `_finished` は、PostgreSQL（`NDF_PROGRESS_DB`）では終わった回も終わっていないと読む。この判定を使うと、`--after` で新しい回を始められなくなる。回の結果のファイルは状態の保存先にあり、データベースの種類によらない。書くのは 2 か所である。通常の終了（停止を含む）では、今と同じく `_finish` が回の結果を書く。子の消失を見つけた場合は、取り消しを確かめられたか、取り消せなかったマーカーを保存できたときに、`_settle_vanished` が回の結果を書く。`_has_result` は、保存済みの回の結果のファイルがあるかだけを読む。取り消しもマーカーの保存も確かめられなかった回（手順 6）だけが結果のファイルを持たず、同じキーで続く。`--after` は止まって終わった回を打ち直すための引数（`_restart_of`）で、終わっていない回に新しい回を重ねる用途は無いためである
- 開始点を変えた `next` は、今と同じく次の番号のキーを選ぶ。DBOS の起動の回復はキーごとで（`durable.launch` は自分のキーの途中の耐久ワークフローだけを回復し、`application_version` もキーごとに分かれる）、新しいキーを起動しても古い回の流れは動かない。その後の回の記録は新しいキーを指すので、古いキーが選ばれて回復することも無い。古いキーの記録は `durable.sweep` が片付ける

テストでは、PostgreSQL の URL を設定して停止結果を書いた回を `--after` で再試行すると新しいキーを選ぶこと、手順 6 の停止結果の再試行のコマンドに `--after` が無く開始点が今回と同じこと、そのコマンドと `--after <この回>` の両方で `assemble` が同じキーを選ぶこと、開始点を変えた `next` の起動で回復の対象に古いキーの流れが入らないこと（起動の差し替えに渡るキー）を確かめる。

マーカーのファイル（`steps/cancel-pending.json`）は、設計書の識別子（`workflow_id`）に加えて回のキー（`key`）を持つ。SQLite の保存先はキーごとにファイルが分かれ（`durable.run_url`）、取り消す先のデータベースを決めるのにキーが必要なためである。`NDF_PROGRESS_DB` の URL は秘密を含みうるので書かず、取り消すときに `_url()` から読み直す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_observe` | 記録を読めない（消えかけ・書きかけ） | 流れが消す途中 | `steps.own_children` | その記録を観測に入れない | 無し | 次の見回りで読み直す |
| `_settle_vanished` | 取り消しが偽か、応答の期限（10 秒）を過ぎた | DBOS の記録の書き込みの失敗・データベースが応答しない | `durable.cancel` | 先に書いたマーカーを残し、停止結果に取り消せなかったことを足す。期限を過ぎた呼び出しは待たない | 説明に「耐久ワークフローを取り消せなかった。次の `next` は取り消しを確かめてから進む」 | 次の `next` が `_cancel_leftover` で取り消しを試みる |
| `_settle_vanished` | 読み終えた結果を書けない | 保存先の `OSError` | `steps.keep_outcome` | 結果を残さずに続ける | 説明に「結果を保存できなかったので、やり直しでは `probe` で済んだかを確かめてから打ち直す」 | やり直しはコマンドを打ち直す（`probe` があれば済んだ操作を繰り返さない） |
| `_settle_vanished` | 取り消せなかったマーカーを書けない | 保存先の `OSError` | `files.write_json` | 取り消しを試す。確かめられれば手順 7 と同じく回の結果を書く。確かめられなければ、回の結果を書かずに抜ける（上の順序の 6） | 説明に、取り消しを確かめられず記録も残せなかったことと、次の `next` がこの回を続けること | 次の `next` は新しい回を始めず、DBOS の回復でこの回を続ける。2 つの流れにならない |
| `_cancel_leftover` | 取り消しが例外で終わるか、応答の期限（10 秒）を過ぎる | DBOS のデータベースが壊れている・応答しない | `durable.within` の返り | マーカーを残し、`LeftoverRunning` を上げる。期限を過ぎた呼び出しは待たない | `advance` が `refused`「前の回の耐久ワークフロー <識別子> を取り消せていないので、新しい回を始めない」 | マーカーを残す。次の `next` で再び試す |
| `_cancel_leftover` | マーカーが壊れている | 書きかけ | `files.read_json` が None | マーカーを消さずに `LeftoverRunning`（識別子は「読めないマーカー」） | `refused` の説明にマーカーのパスを載せる | 利用者がマーカーを確かめて消す |

`_cancel_leftover` は、マーカーが壊れていても消さない。壊れたマーカーを消すと、取り消せていない古い流れが残ったまま新しい回を始め、設計書の決定 2 が防ぎたい 2 つの流れになりうるためである。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `judge_children` | マーカーあり・`now - finished_at >= finish_limit`（記録の有無によらない） | `Vanish(kind="stuck", outcome=マーカーの結果)` |
| `judge_children` | マーカーあり・上限の前 | 判定なし。その子の続き具合を消す |
| `judge_children` | マーカーなし・記録なし | 観測に現れない（流れが戻った） |
| `judge_children` | マーカーなし・組が生きている | 判定なし。続き具合を消す |
| `judge_children` | マーカーなし・組が終わっている・続き具合なし | 判定なし。`Streak(first=now, count=1)` |
| `judge_children` | マーカーなし・組が終わっている・`count + 1 >= 2` かつ `now - first >= grace` | `Vanish(kind="vanished", outcome=None)` |
| `judge_children` | マーカーなし・組が終わっている・上の条件に足りない | 判定なし。`count` を 1 増やす |
| `_watch` | 耐久ワークフローが実行中（PENDING）でない（終わった） | `("done", None)`（今と同じ。見回りより先に見る） |
| `_watch` | 承認待ちのマーカーが新しく書かれた | `(GATE, マーカー)`（今と同じ） |

- 繰り返しの終わる条件: `_watch` は耐久ワークフローの終わり・マーカー・判定のどれかで返る。子が動き続ける間は、ステップの上限で `steps.run` が打ち切るまで返らない（受け入れ条件 5）
- 計算量の注意: 子の見回り（`_observe` と `judge_children`）は 1 秒ごとにし、耐久ワークフローの状態を見る 0.2 秒ごとの見回り（今の `durable.poll`）とは分ける。観測に現れなくなったステップの続き具合は、返す `memo` から外す

観測で増える I/O は、長時間のステップを基準に次のとおり見積もった。0.2 秒ごとに記録を読む案は Value 2（費用が増える仕組みは理由と代わりの案を示す）と照合し、採らない。

| 案 | 1 時間に増える操作（稼働中の記録が 1 件） | 1 回あたりの実測 | 1 時間あたりの CPU 時間 | 採否 |
| --- | --- | --- | --- | --- |
| 0.2 秒ごとに `steps/` を列挙し、記録を毎回読む | 列挙 18,000 回・読み取り 18,000 回 | 15.8 マイクロ秒 | 約 0.28 秒 | 採らない。回数が見回りの間隔だけで決まり、子が動いている間ずっと読み続ける |
| 1 秒ごとに `os.scandir` で列挙して stat を取り、`(st_ino, st_mtime_ns, st_size)` が変わった記録だけを読み直す | 列挙と stat 3,600 回・読み取りは記録が変わったときだけ（#4806 の見張りの更新が 30 秒ごとなので約 120 回） | 5.0 マイクロ秒（読み直しを除く） | 約 0.02 秒 | 採る |
| ファイルを見ず、`steps.run` が同じプロセスの中に置く登録だけを見る | 無し | — | — | 採らない。判定したいのは、次の実行を止める記録がファイルとして残っているかである。登録だけでは、流れが記録を消せずに止まった場合（受け入れ条件 1 の後半）と見分けられない |

実測は 2026-12-07、このリポジトリの devbase のコンテナの ext4（`/work`）で、記録 1 件と `.lock` を置いた `steps/` に対して 20,000 回の平均を取った。見回りの間隔を 1 秒にしても、消えたと決めるのは「2 回の見回りと猶予の 3 秒」なので、気づくまでの時間は猶予の 3 秒で決まり、変わらない。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 結果の保存の上限 | 設定値 | `plugins/ndf/contracts/limits/plan.step-finish.json` の `seconds` | 30 |
| 猶予の秒 | 設定値 | `procs.stop-tree` の `seconds`（`process_group.grace_seconds()` で読む。#5004 の詳細設計） | 3 |
| 続けて見る回数 | 定数 | `runner.py` の `VANISH_SIGHTS` | 2 |
| 子の見回りの間隔 | 定数 | `runner.py` の `OBSERVE_SECONDS` | 1 |
| 取り消しの応答を待つ上限 | 設定値 | `plugins/ndf/contracts/limits/plan.step-finish.json` の `cancel` | 10 |
| 取り消せなかったマーカー | ファイル | `<状態の保存先>/steps/cancel-pending.json`（`workflow_id`・`key`） | 無い |

続けて見る回数は設定にしない。設計書の決定 1 が 2 回と決めた値で、変えたい利用例が無いためである。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 主の流れの見回りと、耐久ワークフローの流れの `steps.run`・`_perform` | 終わりを受けたマーカー（同じプロセスの中の辞書） | `steps` のモジュールの `threading.Lock` の中で読み書きする | マーカーは `steps.run` が付け（子の終わりを受けたときと、読み終えた結果を返すとき）、耐久ステップの結果を保存した後に `_perform` が消す。プロセスの中だけにあり、プロセスが落ちれば消える。回復で流れ直した `steps.run` が書き直す |
| 主の流れの見回りと `steps.run` | 子の記録のファイル | 読むだけ（#4806 の `steps/.lock` は取らない） | 消えかけ・書きかけは観測に入れず、次の見回りで読み直す |
| `ndf plan next` の 2 つの起動 | `steps/cancel-pending.json` | 今のプランのロック（`runner.plan_lock`）とキーのロック（`durable.session`）の中で読み書きする | 取り消しは同じ識別子へ何度打っても同じ結果。マーカーは取り消せた後にだけ消す |
| 取り消した後に戻った止まっていた流れ | DBOS の記録 | DBOS が次の耐久ステップで取り消し済みの流れを止める（設計書の決定 2 の代償） | その間にステップの子は無く、作業場所は書かれない |

見回りが子の記録のロックを取らないのは、1 秒ごとの観測で、ステップの起動と見張りの更新（#4806）を待たせないためである。記録の読み違いは、2 回の見回りと猶予の秒で吸収する。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_settle_vanished` | ステップ・子の pid・判定の種類・取り消せたか | ログ（warning）と停止結果の説明 | 子の記録から読んだ文字列（#4806 の C1 の扱いと同じ） |
| `_settle_vanished` | 読み終えた結果と、保存が止まった呼び出しのステップと `nth` | 停止結果の `metrics.step_outcome` と `metrics.step_call` | 結果に残る秘密（`steps.run` が伏せた後の値だけを載せる） |
| `_cancel_leftover` | 取り消しを試みた識別子と結果 | ログ（info・warning） | データベースの URL |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `judge_children` | `core/plan/wait_decide.py` の待ちの判定 | `grep -rn 'def ' plugins/ndf/src/ndf/core/plan/wait_decide.py` | 使えない。工程の待ちの判定で、子の記録を見ない |
| `_observe` | `steps.running_steps` | `steps.py` を読んだ | 記録の読み方（`_read_record`）を共有する。`running_steps` は親で絞らず、別のホストの記録も数えるので、そのままは使えない |
| `_settle_vanished` | `cli._exit_with`・`runner._finish` | `cli.py`・`runner.py` を読んだ | 抜け方は `exit_with` を使う。`_finish` は耐久ワークフローの結果を待つので使えない |
| `_vanished_result` | `runner._restart_of`・`_run_item`・`_pr_items` | `runner.py` を読んだ | 使う（やり直しの `next` と items の先頭を今の停止結果と同じにする）。ただし、`_settle_vanished` の手順 6（回の結果を書かずに抜ける回）だけは、やり直しの `next` を `_restart_of` でなく `_resume_same` で組む |
| `_cancel_leftover` | `durable.cancel_before_launch`・`durable.session` の `before` | `durable.py` を読んだ | 使う。DBOS を起動せずに取り消す関数と、起動の前に打つエントリポイントがすでにある（#4575） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `judge_children` | 組が終わりマーカーが無い観測を、時計を猶予の秒まで進めて 2 回渡すと `vanished`。記録が無くマーカーだけがある観測（`steps.run` が戻り、耐久ステップの結果の保存が止まった）でも、上限を過ぎると `stuck` | 1 回目は判定なし。2 回目でも猶予の秒に届かなければ判定なし。組が生きていれば何回渡しても判定なし（受け入れ条件 5） | マーカーがあり上限の前なら判定なし（受け入れ条件 6）。上限を過ぎると `stuck` でマーカーの結果を持つ |
| `_observe` | `parent` が自分の pid の記録だけを返す。記録の無いマーカーも返す | 記録の stat が変わらなければ、読み込みの差し替えは 2 回目の見回りで呼ばれない。`parent` の無い記録・予約（`state` が `reserved`）は返さない | `parent` が別の pid の記録（前の回の親が残した記録）は返さない |
| `_perform` | `run_step` の差し替えが戻るとマーカーが消える | `run_step` が例外でもマーカーが消える | `steps.run` が戻った後、`run_step` の保存の差し替えを止めたまま時計を上限まで進めると、見回りが `stuck` を返す。`steps.run` が読み終えた結果を返した（子を起動していない）場合も同じく `stuck` を返す |
| `_settle_vanished` | 取り消しの差し替えに渡る識別子が `<run_id>-plan` で、結果のファイルの名前は `<run_id>`。マーカーは取り消しの差し替えが呼ばれる前に書かれ、取り消せたら消える。結果は `interrupted` で、説明にステップと pid が載る | `stuck` なら `steps/<ステップ>.outcome.json` が `run`（この回）と子の pid を持って書かれ、`metrics.step_outcome` が載る。読み終えた結果を使った回がまた `stuck` になると、ファイルの `run` がこの回に書き換わり、次の回がその結果を使う | 取り消しを失敗に差し替えると、マーカーが残り、説明に取り消せなかったことが載る。マーカーの書き込みと取り消しを両方失敗に差し替えると、回の結果のファイルが無く、続く `next` は新しい回を始めない。取り消しの差し替えが応答しない（待ちの関数の差し替えが期限切れを返す）と、待たずにマーカーを残して結果を返す |
| `_cancel_leftover` | マーカーが無ければ何もしない。取り消しの差し替えが成功すればマーカーを消す | `cancel_before_launch` の差し替えを止めたまま、待ちの関数の差し替えが期限切れを返すと、マーカーを残して `LeftoverRunning`（本物の時間は待たない） | 取り消しが失敗し続ける間は `LeftoverRunning`。`advance` は `refused` を返し、耐久ワークフローを起動しない |
| `advance` | 子が消えると、回の結果のファイルに停止結果が書かれてから `exit_with` が同じ停止結果で呼ばれる（受け入れ条件 3） | — | — |
| `_finish` | 回の記録に `prev` があると、`run` が `prev` の読み終えた結果のファイルが消える。`run` がこの回のファイル（同じ回の回復で使った）も消える。`steps.run` を呼ばずに `_finish` だけを呼んでも（結果を保存した後に親が落ち、回復で `_finish` だけが動く場合）同じく消える | `prev` が無い回は、`run` がこの回のファイルだけを消す | — |
| `run_step` | `spec` の `run_id`・`stalled` と引数の `nth` が `StepContext` に渡る | — | — |
| `_stalled_call` | 前の回の結果のファイルに `metrics.step_call` があれば、`prev` とそのステップと `nth` を返す | 前の回の結果のファイルが無ければ None | 前の回が正常に終わった（結果のファイルに `metrics.step_call` が無い）なら None |

## 終わりを受けたマーカーと読み終えた結果（`steps.py`）

満たす決定: 決定 1・4、受け入れ条件 1・4・6

分け方の理由: マーカーを付ける関数（`_mark_finished`）は `run` だけが呼ぶ内部の関数にし、読み取りのインターフェース（`finish_mark`）と消去のインターフェース（`clear_mark`）を公開する。消すのは、耐久ステップの結果の保存を見届ける `runner._perform` だからである。読み終えた結果のファイルの書き込み（`keep_outcome`）は主の流れが呼び、読み込み（`_kept_outcome`）は `run` が呼ぶ。どちらも同じ `steps/<ステップ>.outcome.json` の形を扱うので、同じモジュールに置く。シグナルで終わった子の停止理由は `outcome_of` を変えずに `_signal_outcome` で作る。`outcome_of` は `probe` の結果の読み取りにも使うので、子の pid を持たない呼び出しを変えないためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `run` | `plugins/ndf/src/ndf/core/plan/steps.py` | 変更 | 変えない（`(ctx: StepContext, step: Step) -> dict[str, Any]`） | 子の記録の確かめの後に、この回に向けて残された読み終えた結果を探し、使える呼び出しなら打たずに返す。返すときも、元の子の pid と結果でマーカーを付ける。子の回収の直後にマーカーを付け、結果を読み終えたらマーカーに足す。マーカーは消さない（耐久ステップの結果の保存の後に `runner._perform` が消す）。結果をファイルへは書かない |
| `finish_mark` | 同上 | 新設 | `finish_mark(state_dir: Path, step_id: str) -> Optional[FinishMark]` | 同じプロセスの中のマーカーを返す |
| `_mark_finished` | 同上 | 新設 | `_mark_finished(ctx: StepContext, step: Step, pid: int, outcome: Optional[dict[str, Any]] = None) -> None` | マーカーを付ける。初回は時刻・終わった子の pid・`ctx.nth`・`input_digest(ctx, step)` を持たせる。2 回目は時刻・pid・`nth`・要約値を保ったまま結果を足す。読み終えた結果を返すときは、ファイルの pid と結果で 1 回だけ呼ぶ |
| `clear_mark` | 同上 | 新設 | `clear_mark(state_dir: Path, step_id: str) -> None` | マーカーを消す（`runner._perform` が呼ぶので公開する） |
| `own_children` | 同上 | 新設 | `own_children(state_dir: Path, parent: int) -> dict[str, int]` | `parent` が `parent`・`host` がこのホスト・`pid` が整数・`state` が `reserved` でない記録の、ステップと pid を返す |
| `_read_record` | 同上 | 新設 | `_read_record(path: Path) -> Optional[dict[str, Any]]` | 子の記録を読み、読めないか辞書でなければ None（`_live_start` と共有） |
| `keep_outcome` | 同上 | 新設 | `keep_outcome(state_dir: Path, step_id: str, run_id: str, mark: FinishMark) -> bool` | 保存の止まりで打ち切った回（`run_id`）の読み終えた結果を、`{"run": run_id, "step": step_id, "nth": mark.nth, "input": mark.digest, "pid": mark.pid, "outcome": mark.outcome}` の形で `steps/<ステップ>.outcome.json` へ書き、書けたかを返す。呼ぶのは `runner._settle_vanished` だけ |
| `_kept_outcome` | 同上 | 新設 | `_kept_outcome(ctx: StepContext, step: Step) -> Optional[KeptOutcome]` | 読み終えた結果のファイルを読み、下の表の「使う呼び出し」に当たるときだけ pid と結果を返す。`run` と `step` は合うが `nth` か入力が合わないときは、ファイルを消さずに None を返す。`run` が `ctx.stalled` の回でも `ctx.run_id` でもないか、`step` が合わなければ使わず、消すことを試みる |
| `input_digest` | 同上 | 新設 | `input_digest(ctx: StepContext, step: Step) -> str` | ステップの入力の要約値で、子へ実際に渡る入力だけから作る。`assemble_decide.fill(step.run, ctx.values)` で埋めた引数の列、作業場所（`workdir`）、差し込みの値の `mode`（無ければ空）を JSON にし、SHA-256 の 16 進を返す。差し込みの値が子へ渡る経路は、引数への埋め込みと、`mode` を工程のモードの環境変数にする `runner._step_env` の 2 つだけである。そのため、ほかのステップだけが使う差し込みの値を変えても要約値は変わらず、済んだステップの保存結果をそのまま使う。子の環境（`ctx.env`）のほかの値は、回の識別子・何回目か・割り付け ID など回ごとに変わるので入れない |
| `drop_kept_outcomes` | 同上 | 新設 | `drop_kept_outcomes(state_dir: Path, runs: Collection[str]) -> None` | `steps/*.outcome.json` のうち、`run` が `runs` のどれかのファイルを消す。`runs` が空なら何もしない |
| `_signal_outcome` | 同上 | 新設 | `_signal_outcome(step: Step, pid: int, code: int) -> dict[str, Any]` | 結果 JSON を出さずにシグナルで終わった子の結果（`exit_cause` に無ければ `interrupted`、説明にステップ・pid・シグナルの番号） |
| `_keep_stderr` | 同上 | 変更 | 変えない（`(ctx, step, stderr) -> None`） | ログを書けない（`OSError`）ときは警告を出して戻る（変える前は例外が上がった） |

子の記録の `parent`（プランの親の pid）は、#4806 の詳細設計の予約（`steps._reserve`）が `parent_started` と組で書くので、この設計では書き込みを足さない。

`FinishMark` は `@dataclass(frozen=True)` で、`at: float`（`time.monotonic()`）・`pid: int`（終わった子の pid）・`nth: int`（呼び出しの何回目か）・`digest: str`（`input_digest` の値）・`outcome: Optional[dict[str, Any]]` を持つ。マーカーは `(str(state_dir), step_id)` をキーにした辞書に置く。`pid` は初回の `_mark_finished` が受け取り、2 回目の呼び出しでも変えない。子の記録が消えた後に保存が止まっても、停止結果の pid はマーカーから取る。

`KeptOutcome` は `@dataclass(frozen=True)` で、`pid: int`（読み終えた結果を出した元の子の pid）・`outcome: dict[str, Any]` を持つ。

`StepContext` には `run_id: Optional[str] = None`（この回の識別子）・`stalled: Optional[StalledCall] = None`（1 つ前の回が結果の保存の止まりで打ち切られたときだけ、保存が止まった呼び出し。下の段落）・`nth: int = 1`（この回でそのステップを打つ何回目か。`runner.run_step` の `nth` と同じ値）を足す。

`prev` は、この回の 1 つ前の回の識別子である。`assemble` が前の回の記録（`run.json`）と違うキーを選んだときに、前の回の記録のキーから `durable.run_name` で求める。`--after` の有無にはよらない。今の `_restart_of` は、止まったステップが今回の開始点と違うと `--after` を付けずに途中のステップから始める（この振る舞いは、この設計では変えない）。`--after` だけで前の回を決めると、その経路で保存した結果を使えないので、`--after` の有無によらずに決める。`runner` は回の始めに回の記録へ `prev` を書く。耐久ステップへ渡す引数（`spec`）には、1 つ前の回が結果の保存の止まりで打ち切られたときだけ、保存が止まった呼び出しを `stalled` として入れ、`StepContext.stalled` として `steps.run` へ渡す。保存が止まった呼び出しは、その回の結果のファイルの `metrics.step_call` から読む（`_stalled_call`）。回復で流れ直しても、回の記録と前の回の結果のファイルから同じ値を読む。

`StalledCall` は `@dataclass(frozen=True)` で、`run: str`（打ち切られた回の識別子）・`step: str`・`nth: int` を持つ。`_settle_vanished` は、保存の止まりで回の結果を書くときに、終わりを受けたマーカーのステップと `nth` を `metrics.step_call`（`{"step": …, "nth": …}`）として停止結果に載せる。

前の回から引き継ぐのは、保存が止まった呼び出しのものと確かめられた保存ファイルだけである。確かめ方は 2 つある。保存ファイルの `run` を回の記録の `prev` と照合する。保存ファイルの `step` と `nth` を、前の回の停止結果の `metrics.step_call` と照合する。`metrics.step_call` は回の識別子を持たないので、回は `prev` で照合する（`_stalled_call` が `prev` と `metrics.step_call` を組にして `StalledCall` を作る）。照合の規則の正本は、下の「読み終えた結果を使う呼び出し」の表である。照合が必要なのは、保存ファイルが今回の打ち切りで書いたものとは限らないためである。次の 3 つの場合に、別の呼び出しのファイルが残る。

- 正常に終わった回で、同じ回の回復に使ったファイルを `_finish` が消せなかった。`run` はその回なので、次の回の `prev` と一致する。前の回は正常に終わったので、`metrics.step_call` が無く、`stalled` は None になる
- ステップ A の結果を同じ回の回復で使った後、同じ回でステップ B の保存が止まった。手順 7 は `run` がこの回のファイルを残すので、A のファイルも残る。`metrics.step_call` のステップは B なので、A から始めた再試行は A のファイルを使わない
- 同じステップの次の試行で保存が止まり、`keep_outcome` が書けなかった。前の試行のファイルが残るが、`metrics.step_call` の `nth` が次の試行の値なので一致しない

前の回の終わり方を見ずに回の識別子だけで照合すると、これらのファイルを次の回が使い、打つべきステップを省く。

読み終えた結果を使う呼び出しは、次の 2 つだけである（この表を「読み終えた結果を使う呼び出し」の表と呼び、設計書と実装計画はこの表を参照する）。どちらも、ファイルの `step` が同じで、ファイルの `input` が今の呼び出しの `input_digest` と一致することを条件にする。

| 場合 | ファイルの `run` | 呼び出しの条件 | 理由 |
| --- | --- | --- | --- |
| 打ち切った回の再試行 | 結果の保存の止まりで打ち切られた 1 つ前の回（`ctx.stalled.run`。回の記録の `prev` から取る）。ファイルの `step` と `nth` も `ctx.stalled.step`・`ctx.stalled.nth`（前の回の `metrics.step_call` から取る）と一致する | そのステップの最初の呼び出し（`ctx.nth` が 1） | 1 つ前の回の結果のファイルが、保存の止まった呼び出しとしてこのファイルの呼び出しを記録していれば、この回はその打ち切りの直後に始めた再試行である |
| 同じ回の回復（`_settle_vanished` の手順 6 の後に `_resume_same` のコマンドで続けた回） | この回（`ctx.run_id`） | ファイルの `nth` と `ctx.nth` が一致する | DBOS の回復は、結果を保存していない耐久ステップを同じ `nth` で流し直す。ファイルの `run` はこの回に書き換わっており、`prev` は前の回のままなので、`prev` だけで照合すると書き換えた結果を使えない |

入力を照合するのは、利用者が同じ状態の保存先で `--set` などの差し込みの値を変えて `next` を打つと、`assemble` は新しいキーを選び、`prev` は前の回を指すためである。そのステップへ渡る入力（引数・作業場所・`mode`）が違えば、前の入力で得た結果を使わず、コマンドを打つ。ほかのステップだけが使う値を変えたときは、済んだステップを打ち直さずに保存した結果を使う。

同じ回の中の通常の再試行と、同じ回の回復は、`nth` で区別する。

- 通常の再試行（`transition_decide` が同じステップをもう一度打つ）は、次の `nth` へ進む。ファイルの `nth` とも、打ち切った回の再試行の条件（`nth` が 1）とも合わないので、保存した結果を使わずにコマンドを打つ。保存した結果が一時的な失敗でも、再試行のたびに同じ失敗を返して再試行の回数を使い切ることはない
- 同じ回の回復では、DBOS が、結果を保存する前に止まった呼び出しを同じ `nth` で流し直す。その `nth` がファイルの `nth` と一致すれば、2 回目以降の呼び出しでも保存した結果を使う
- その後の回のやり直しは、`ctx.stalled` の回も `run_id` もファイルの `run` と合わないので使わず、コマンドを打つ。ファイルを消せなかった場合も、同じ結果を返し続けない

読み終えた結果を返す呼び出しも、子の終わりを受けたときと同じくマーカーを付ける。時刻は返す時点、pid と結果はファイルの値である。子を起動しないので子の記録は無いが、主の流れの見回りは記録の無いマーカーも観測するので、耐久ステップの結果の保存がまた止まれば、上限の 30 秒で `stuck` と決める。そのときは `_settle_vanished` が同じ結果と pid を、`run` をこの回にし、この回の `nth` と入力の要約値を付けて書き直す。次の回（`stalled` がこの回のこの呼び出し）の最初の呼び出しか、手順 6 で回を終えなかったときの同じ回の回復が、その結果を使う。

- `run`
  - 事後条件: 子の終わりを受けた後に戻ったときと、読み終えた結果を返したときは、そのステップのマーカーが残る（消すのは `runner._perform`）。それ以外で子を起動する前に戻ったとき・例外で抜けたときは、マーカーを付けていない
  - 副作用: マーカーの読み書き。読み終えた結果のファイルを読む
- `keep_outcome`
  - 副作用: ファイルを書く（`files.write_json`。一時ファイルを書いてから置き換える）
- `drop_kept_outcomes`
  - 副作用: ファイルを消す。消せなくても例外にしない

読み終えた結果のファイルは、使った直後には消さず、回を終えるとき（`runner._finish` と、回の結果を書いた `runner._settle_vanished`）に消す。`_finish` は `run` が `prev` かこの回のファイルを消し、`_settle_vanished` は手順 1 で書いたファイルを残すため `prev` のファイルだけを消す。返した直後に消すと、耐久ステップの結果を保存する前にプロセスが落ちたとき、回復でコマンドを打ち直すためである（設計書の「解き方の全体像」）。消す対象は、回の記録に残した `prev`・この回の識別子と、ファイルの `run` から決める。どちらもファイルに残る値なので、結果を保存した後、回を終える前に親が落ちても、回復した回の `_finish` が同じ対象を消せる。使わなかった `prev` 向けのファイルも消す。この回を終えた後は、どの回の `prev` とも合わず、使われないためである。消せなかったファイルは次の回に残るが、使われない。次の回が前の回から引き継ぐのは、前の回の停止結果の `metrics.step_call` と回・ステップ・`nth` が一致するファイルだけだからである（上の「前の回から引き継ぐのは」の段落）。

読み終えた結果のファイルを書くのは、保存の止まりで打ち切ったときの `_settle_vanished` だけである。子が普通に終わったときと、普通に失敗したときは、結果を耐久ステップの結果として DBOS が保存するので、ファイルは書かない。そのため、普通の失敗の後のやり直しはコマンドを打ち直す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_keep_stderr` | `OSError` | ログの保存先が無い・書けない | `open`・`write` | 警告をログに出して戻る。ステップの結果はそのまま返す | 無し（ステップの結果は変わらない） | その回の標準エラーは残らない |
| `_kept_outcome` | 読めない・JSON でない・`status` が知らない値 | 書きかけ・壊れた | `files.read_json`・形の確かめ | 無いものとして扱い、コマンドを打つ。警告をログに出す | 無し | `probe` を持つステップは済んだ操作を繰り返さない |
| `keep_outcome` | `OSError` | 保存先を書けない | `files.write_json` | 偽を返す | 呼ぶ側が説明に足す | 無し |
| `drop_kept_outcomes` | `OSError` | 消せない | `Path.unlink` | 警告をログに出して続ける | 無し | 次の回は `prev` が合わないので使わず、コマンドを打つ。次の回の `_kept_outcome` が消すことを再び試みる |
| `own_children` | 記録を読めない | 消えかけ・書きかけ | `_read_record` | その記録を返さない | 無し | 次の見回りで読み直す |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `run` | 読み終えた結果のファイルがあり、`step` と入力が同じで、ファイルの `run`・`step`・`nth` が `ctx.stalled` と一致し、`ctx.nth` が 1 | 子の記録の確かめ（`ensure_previous_stopped`）の後、ファイルの pid と結果でマーカーを付け、`probe` とコマンドを打たずにその結果を返す |
| `run` | 読み終えた結果のファイルがあり、`step` と入力が同じで、`run` が `ctx.run_id` かつファイルの `nth` が `ctx.nth` | 同じ回の回復。上と同じく結果を返す |
| `run` | 読み終えた結果のファイルがあり、`run` と `step` は合うが、`nth` か入力が合わない | ファイルを消さず、今と同じくコマンドを打つ |
| `run` | 読み終えた結果のファイルがあるが、`run` が `ctx.stalled` の回でも `ctx.run_id` でもないか、`step` が合わない | 使わずに消すことを試み、今と同じくコマンドを打つ |
| `run` | 結果 JSON が無く、終了コードが負 | `_signal_outcome` の結果 |
| `run` | 結果 JSON が無く、終了コードが 0 以上 | 今と同じ（`outcome_of`） |
| `run` | 結果 JSON がある | 今と同じ（`outcome_of`）。シグナルで終わっていても結果 JSON を優先する |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 終わりを受けたマーカー | 型・プロセスの中の辞書 | `steps.py` の `_MARKS`（`threading.Lock` の `_MARKS_LOCK` で守る） | 空 |
| 読み終えた結果のファイル名の末尾 | 定数 | `steps.py` の `OUTCOME_SUFFIX` | `.outcome.json` |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_keep_stderr` | ログを書けなかったことと保存先のパス | ログ（warning） | 標準エラーの中身 |
| `_signal_outcome` | ステップ・pid・シグナルの番号 | ステップの結果の説明 | 無し |
| `keep_outcome` | 読み終えた結果 | `steps/<ステップ>.outcome.json` | 秘密（`run` が `run_log.redact` を通した後の結果だけをマーカーに残す） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `keep_outcome`・`_kept_outcome` | `core/plan/files.py` の `write_json`・`read_json` | `files.py` を読んだ | 使う |
| `_read_record` | `steps._live_start` の読み方 | `steps.py` を読んだ | `_live_start` の読み込みの部分を切り出して共有する |
| `finish_mark` ほかマーカーの関数 | `core/plan/records.py` の記録 | `grep -n '^def ' plugins/ndf/src/ndf/core/plan/records.py` | 使えない。どれもファイルに書く記録で、プロセスが落ちた後に残るとほかの回の判定を誤らせる |
| `_signal_outcome` | `steps._plain` | `steps.py` を読んだ | 使う（結果の形を `_plain` で作る） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `run`（前の回の識別子） | プランの途中のステップで保存の止まりが起き、`_restart_of` の返す `--after` の無い `next`（開始点はそのステップ）で再試行すると、新しい回の `ctx.stalled` が打ち切った回・そのステップ・保存の止まった `nth` になり、そのステップは子の起動の差し替えを呼ばずに保存した結果を返す。再利用の前提は、前の回の結果のファイルに `metrics.step_call` があり、`ctx.stalled` に渡ることである | `--after` 付きの再試行でも同じ。同じ回の中で同じステップの 2 回目（`nth` が 2）は、子の起動の差し替えが呼ばれる。`_settle_vanished` の手順 6 の後に同じ回を回復すると（`run` がこの回で `nth` が同じ）、子の起動の差し替えを呼ばずに保存した結果を返す。保存が止まったのが 2 回目の呼び出し（ファイルの `nth` が 2）でも、回復の 2 回目の呼び出しが保存した結果を返す。読み終えた結果を使った回でまた保存が止まり、手順 6 で抜けた後の回復でも同じ | 打ち切った回の次の次の回では `ctx.stalled` の回が合わず、コマンドを打つ。差し込みの値（`--set`）を変えてそのステップの引数か `mode` が変わった回は、`ctx.stalled` がファイルの回・ステップ・`nth` と一致していても入力の要約値が合わず、コマンドを打つ。ほかのステップだけが使う値を変えた回は、保存した結果を返す。同じ回の回復で使ったファイルが、その回の正常な終わりの後に消せずに残っても、次の回（`prev` がその回、`ctx.stalled` は None）は同じ入力でも使わず、子の起動の差し替えを呼ぶ。ステップ A のファイル（同じ回の回復で使った）が残り、ステップ B で保存が止まった回の再試行では、`ctx.stalled.step` が B なので A は子の起動の差し替えを呼ぶ。ファイルの `nth` が `ctx.stalled.nth` と違う（次の試行の `keep_outcome` が書けず、前の試行のファイルが残った）ときも子の起動の差し替えを呼ぶ |
| `run` | 子の終わりの後、結果を読む前にマーカーが付き、読み終えると結果が足され、戻ってもマーカーは残る | この回の `prev` に向けた読み終えた結果のファイルがあると、子の起動の差し替えも `probe` も呼ばれずにその結果が返り、ファイルの pid と結果を持つマーカーが残る | 子が普通に終わったとき・普通に失敗したときは、結果のファイルを書かない。普通の失敗の後に同じステップをやり直すと、子の起動の差し替えが呼ばれる。`run` が別の回の結果のファイル（消せずに残った）は使わず、子の起動の差し替えが呼ばれる |
| `_signal_outcome` | 終了コード -15 で `interrupted`、説明にステップと pid と 15 | `exit_cause` に -15 があればその種類 | — |
| `_keep_stderr` | 書ける保存先なら今と同じ | 標準エラーが空なら何もしない | 保存先が無いとき、`run` の結果はそのまま返る（決定 4） |
| `own_children` | 自分の pid の記録だけ | 予約・`parent` の無い記録は返さない | 壊れた記録は返さない |
| `keep_outcome` | 書けば真で、ファイルが `run`・`step`・`nth`・`input`・`pid` を持つ | — | 書けなければ偽 |
| `input_digest` | 同じ引数の列・作業場所・`mode` なら同じ値 | 子の環境（回の識別子・何回目か）だけが違っても同じ値。そのステップの引数に現れない差し込みの値（ほかのステップだけが使う値）だけを変えても同じ値 | 差し込みの値を変えて引数の列が変わると違う値。引数に現れなくても、`mode` を変えると違う値 |
| `drop_kept_outcomes` | `run` が `runs` のどれかのファイルを、使ったかどうかによらず消す | `run` が別の回のファイルは残す。`runs` が空なら何も消さない | 消せなくても例外にならない。消せずに残ったファイルは、その後のやり直し（`prev` が違う）で使われず、失敗の結果を返し続けない |

## 耐久ワークフローの取り消し（`durable.py`）

満たす決定: 決定 2、受け入れ条件 4

分け方の理由: 起動した後の取り消しは、起動の前の取り消し（今の `cancel_before_launch`）と別の関数にする。起動した後は DBOS のクライアントを開かずに、起動中の `DBOS` から取り消すためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `within` | `plugins/ndf/src/ndf/core/durable.py` | 新設 | `within(seconds: float, fn: Callable[..., R], *args: Any) -> tuple[bool, Optional[R]]` | `fn` をデーモンのスレッドで呼び、`seconds` まで待つ。戻れば `(True, 返り値)`、期限を過ぎれば `(False, None)`。`fn` の例外は呼ぶ側へ上げる。`cancel` と `_cancel_leftover`（`cancel_before_launch`）が使い、応答の期限の取り方を 1 か所にまとめる |
| `cancel` | `plugins/ndf/src/ndf/core/durable.py` | 新設 | `cancel(workflow_id: str, timeout: float) -> Optional[bool]` | 別のスレッド（デーモン）で `DBOS.cancel_workflow(workflow_id)` と状態の読み取りを行い、`timeout` 秒まで待つ。`CANCELLED` になれば真、なっていなければ偽、期限までに応答が無ければ None を返す |

- `cancel`
  - 事前条件: `session` の中（DBOS を起動した後）
  - 事後条件: 真なら、その耐久ワークフローは回復で流れ直さない。None のときは、取り消しの呼び出しがスレッドに残ったまま戻る。呼ぶ側はすぐ `exit_with`（`os._exit`）で抜けるので、残ったスレッドを待たない
  - 副作用: DBOS の記録を書き換える。スレッドを 1 つ起動する

期限を設けるのは、`DBOS.cancel_workflow` が同期の呼び出しで、データベースが応答しない間は戻らないためである。戻らないと、停止結果の書き込みにも `exit_with` にも進めず、`ndf progress wait` は今と同じく待ちの上限まで止まる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `cancel` | DBOS の例外 | データベースの書き込みの失敗 | `DBOS.cancel_workflow` | 偽を返し、例外の種類をログ（warning）に出す | 呼ぶ側が説明に足す | 呼ぶ側が取り消せなかったマーカーを残す |
| `cancel` | `timeout` までに応答が無い | データベースが応答しない | スレッドの待ち（`threading.Event.wait`） | None を返し、ログ（warning）に出す | 呼ぶ側が「取り消せなかった」として説明に足す | 呼ぶ側のマーカーが残り、次の `next` が取り消しを試みる |
| `cancel` | 呼んだ後の状態が `CANCELLED` でない | 先に終わった（`SUCCESS`・`ERROR`） | `status` | 偽を返す | 同上 | 同上。次の `next` の取り消しは終わった流れに対して成功し、マーカーを消す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `cancel` | 待ちの耐久ワークフローを取り消すと真で、状態が `CANCELLED` | 既に終わった流れは偽 | `cancel_workflow` の差し替えが例外を上げると偽。`cancel_workflow` の差し替えを止めたまま、待ちの関数の差し替えが期限切れを返すと None（本物の時間は待たない） |

## 結果の保存の上限とプランの結果の形（契約）

満たす決定: 決定 1、受け入れ条件 1

分け方の理由: 上限は `contracts/limits/` の方針に置き、`runner` だけが読む（設計書の「入出力のコントラクト」）。

プランの結果のスキーマの `metrics` は、知らない欄を許さない（`additionalProperties` が偽）。そのため `metrics.step_outcome` と `metrics.step_call` は任意の欄として足す。設計書の「プランの結果 JSON の形は変えない」は、今ある欄と停止理由の一覧を変えないことを指す。任意の欄を足しても、今の結果はそのまま検査を通る。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| 上限の方針 | `plugins/ndf/contracts/limits/plan.step-finish.json` | 新設 | `{"summary", "seconds": 30, "cancel": 10, "read_by": ["ndf.core.plan.runner"]}` | 子の終わりを受けてから耐久ステップの結果の保存が終わるまでを待つ上限と、取り消しの応答を待つ上限を持つ |
| `metrics.step_outcome` | `plugins/ndf/contracts/schemas/io/plan.result.schema.json` | 新設 | `object`（ステップの結果の欄。任意） | 保存の止まりで打ち切ったときの読み終えた結果を載せる |
| `metrics.step_call` | 同上 | 新設 | `object`（`step`: 文字列・`nth`: 1 以上の整数。どちらも必須。欄そのものは任意） | 保存の止まりで打ち切ったときに、保存が止まった呼び出しを載せる。次の回の `_stalled_call` が読む |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| 上限の方針 | 形の検査に落ちる | 欄の書き誤り | `limits.table()` | 実装の中で直す | 無し | 無し |
| `metrics.step_outcome` | 結果の検査に落ちる | 欄の型の誤り | 結果の形の検査のテスト | 実装の中で直す | 無し | 無し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 上限の方針 | `limits.seconds("plan.step-finish")` が 30、`cancel` が 10 | — | — |
| `metrics.step_outcome`・`metrics.step_call` | 保存の止まりの停止結果が結果の形の検査を通る | 欄の無い今の結果も通る | `metrics.step_call` の `nth` が 0 なら検査に落ちる |
