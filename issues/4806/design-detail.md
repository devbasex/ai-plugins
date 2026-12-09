# プランのステップのやり直し: 再起動でホスト名が変わっても、動いていない前の子の記録では止まらないの詳細設計（#4806）

元の設計書: [issue-4806-design.md](./issue-4806-design.md)

この文書は、#5004 の詳細設計を実装した後のコードに足す分を書く。前提にする #5004 の部品は、起動のマーカー（子の環境変数 `NDF_STEP_LAUNCH` と子の記録の欄 `launch`）・マーカーを持つプロセスを止める `process_group.stop_marked`（引数 `deadline`・`group`・`skip`・`known` と返りの `MarkedStop`）・出力を上限つきで回収する `collect_stderr`・同じホストの記録をマーカーで止める `ensure_previous_stopped` の 4 つである。実装の順は設計書の「影響と危険」にあり、#5004 → #4806 → #5164 である。

## モジュールマップ

```text
plugins/ndf/
├── contracts/
│   ├── limits/plan.child-lease.json *        … 期限・更新の間隔・止める上限・ロックの待ち（新設）
│   ├── schemas/io/plan.result.schema.json    … metrics.child_record を足す（変更）
│   └── workflow/progress.json                … イベント child_released の行を足す（変更）
├── src/ndf/
│   ├── child_command.py                      … 見張りの起動の argv を組む module_command（変更）
│   ├── process_group.py                      … stop_marked の期限 deadline を使う（引数は #5004 の詳細設計で足す）・still_alive を足す
│   ├── core/plan/
│   │   ├── lease.py *                        … 見張りのプロセスと、子の記録のロック・起動の識別値（新設）
│   │   ├── steps.py                          … やり直しの前の判定・予約・見張りの起動・知らせの読み取り（変更）
│   │   ├── records.py                        … 止まったステップの child_record を保存先へ残す（変更）
│   │   └── runner.py                         … 停止結果に metrics.child_record を載せる（変更）
│   └── progress/
│       ├── run.py                            … 失敗のイベントへ child_record を写し、結果の次の手を変える（変更）
│       ├── run_failed.py                     … child_record の確かめ・説明・次の手（変更）
│       ├── command.py                        … retry の引数 --release-child・--stop・--confirm（変更）
│       └── gate/
│           ├── finishing.py                  … retry を解除の手順へ振り分け、解除の途中の通常の retry を断る（変更）
│           └── release_child.py *            … 記録を外すやり直しの手順（新設）
└── tests/
    ├── core/plan/test_lease.py *
    ├── core/plan/test_steps.py
    ├── core/plan/test_runner.py
    └── progress/test_release_child.py *
```

依存の向き: `core/plan/steps` → `core/plan/lease`・`child_command`。`lease` は標準ライブラリと `core/plan/files` だけを読み、ほかの `ndf` を先頭で読み込まない。`lease` が子孫を止めるときだけ、関数の中で `process_group` を読み込む。`runner` → `records`・`steps`。`progress/gate/finishing` → `progress/gate/release_child` → `progress/run`・`progress/run_failed`・`core/plan/lease`。`progress` から `core/plan` への向きは今と同じ一方向で、`core/plan` は `progress` を読まない。輪は無い。

分け方の理由: 見張りは、ステップごとに起動する別のプロセスである。そのため起動を速くするよう、標準ライブラリだけで動くモジュールに置く（設計書の「入出力のコントラクト」の見張りの起動）。子の記録のロック・起動の識別値・起動からの時計の読み方は、見張りとプランの親（`steps`）の両方が使う。そのため、これらも `lease` に置き、`steps` はそれを読む。同じ事実（ロックの取り方・識別値の読み方）を 2 か所に持たないためである。記録を外すやり直しは、新しいモジュール `release_child` に分ける。`retry` のエントリポイント（`finishing`）が 700 行あり、条件と手順の数が多いためである。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/contracts/limits/plan.child-lease.json` | 新設 | 子の記録の期限の方針 | — | JSON | `seconds`・`interval`・`stop`・`lock`・`read_by` |
| `plugins/ndf/contracts/schemas/io/plan.result.schema.json` | 変更 | プランの結果の形 | — | JSON | `metrics.child_record`（新設。任意の欄） |
| `plugins/ndf/contracts/workflow/progress.json` | 変更 | 進行のイベントの種類 | — | JSON | `child_released` の行（新設） |
| `plugins/ndf/src/ndf/child_command.py` | 変更 | このプラグインのモジュールを子のプロセスで打つ argv | 標準ライブラリ | モジュール | `module_command`（新設）、`_boot`（変更: 引数 `module`） |
| `plugins/ndf/src/ndf/process_group.py` | 変更 | プロセスの組と、マーカーを持つプロセスを止める | `psutil` | モジュール | `stop_marked`（引数 `deadline` を使う。引数は #5004 の詳細設計で定め、#5004 の実装で入る）、`still_alive`（新設。止め終えられないまま呼び直しの上限に達した後に、確かめたプロセスの生存だけを見る） |
| `plugins/ndf/src/ndf/core/plan/lease.py` | 新設 | 見張りのプロセスと、記録のロック・識別値・時計 | 標準ライブラリ・`core/plan/files`（`process_group` は関数の中で） | モジュール、`Lease`・`Marks` | `main`・`claim`・`renew`・`beat_decide`・`patrol_decide`・`exit_plan`・`die_like`・`notify`・`held`・`machine_marks`・`boottime`・`clock`・`Lease.from_arg`（いずれも新設） |
| `plugins/ndf/src/ndf/core/plan/steps.py` | 変更 | ステップを打ち、結果を読む | `lease`・`process_group`・`psutil` | モジュール、`StepRefused`・`Verdict`・`Notice`・`Waited` | `run`（変更）、`ensure_previous_stopped`（変更: 返りと引数）、`StepRefused`（変更）、`judge_record`（新設）、`_read_bytes`（新設）、`_store_is_local`（新設）、`_parent_alive`（新設）、`_reserve`（新設）、`_drop_if_ours`（新設）、`_note_created`（新設）、`_spawn_watcher`（新設）、`_wait_watcher`（新設）、`_read_notice`（新設）、`_after_lost`（新設）、`child_record_metrics`（新設）、`_write_pid`（削除。予約と見張りの受け取りが代わる） |
| `plugins/ndf/src/ndf/core/plan/records.py` | 変更 | 状態の保存先の記録 | `files` | モジュール | `_keep_step_child`（新設）、`recorded_step_child`（新設） |
| `plugins/ndf/src/ndf/core/plan/runner.py` | 変更 | プランの回を進める | `records` | モジュール | `run_step`（変更）、`_result_of`（変更）、`final_result`（変更） |
| `plugins/ndf/src/ndf/progress/run.py` | 変更 | 工程を流し、結果を返す | `run_failed` | モジュール | `_step_draft`（変更）、`_failed_with`（変更: 引数 `child_record`）、`_failed_report`（変更） |
| `plugins/ndf/src/ndf/progress/run_failed.py` | 変更 | 失敗した工程の次の手 | — | モジュール | `checked_child_record`（新設）、`child_record_detail`（新設）、`child_record_routes`（新設） |
| `plugins/ndf/src/ndf/progress/command.py` | 変更 | サブコマンドの引数 | — | モジュール | `_add_stage_writes`（変更） |
| `plugins/ndf/src/ndf/progress/gate/finishing.py` | 変更 | `retry`・`finish` のエントリポイント | `release_child` | モジュール | `_cmd_retry`（変更）、`_retry_stopped`（変更） |
| `plugins/ndf/src/ndf/progress/gate/release_child.py` | 新設 | 記録を外すやり直しの条件と手順 | `run`・`run_failed`・`store`・`reopening`・`carry`・`lease` | モジュール、`Releasing` | `release`・`replayed_release`・`releasing_of`・`_check`・`_move_aside`（いずれも新設） |
| `plugins/ndf/tests/core/plan/test_lease.py` | 新設 | 見張りの判定の単体テスト | `lease` | テスト | — |
| `plugins/ndf/tests/core/plan/test_steps.py` | 変更 | 判定・予約・知らせのテスト | `steps` | テスト | — |
| `plugins/ndf/tests/core/plan/test_runner.py` | 変更 | 停止結果の `child_record` のテスト | `runner` | テスト | — |
| `plugins/ndf/tests/progress/test_release_child.py` | 新設 | 工程の結果と記録を外すやり直しのテスト | `progress` | テスト | — |

## 見張り（`core/plan/lease.py`）

満たす決定: 決定 1・2・4、受け入れ条件 1・2

分け方の理由: 決定 1・4。見張りの判断は、時刻と観測を引数に取る純粋な関数（`beat_decide`・`patrol_decide`・`exit_plan`）に分ける。止める対象を選ぶ規則は、実際に止める `process_group.stop_marked` と同じ所に置き、`process_group.pick_targets` を使う（#5004 の詳細設計）。これらはプロセスを起動しないテストで縛る（設計書の「テスト設計」）。ファイルとロックを触る関数（`claim`・`renew`）と、プロセスとスレッドを持つエントリポイント（`main`）は分ける。ロックの取り方・識別値・時計は `steps` も使うので、公開の関数にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `main` | `plugins/ndf/src/ndf/core/plan/lease.py` | 新設 | `main(argv: list[str]) -> NoReturn` | 引数を読み、予約を受け取り、コマンドを起動し、更新と見回りを続け、コマンドと同じ終わり方で終わる。見張りは 2 本のスレッドで動く（設計書の決定 4）。主のスレッドは 1 秒ごとに経過を測って `patrol_decide` を呼び、止める手順を受け持つ。書き込みのスレッドは更新の間隔ごとに `renew` を呼び、最後に更新できた時刻と、引き継がれたかの知らせを主のスレッドへ渡す |
| `claim` | 同上 | 新設 | `claim(path: Path, launch: str, lease: Lease) -> bool` | ロックの中で記録を読み直し、`state` が `reserved` で `launch` が同じときだけ `running`・`pid`・`started`・`seen`・`seen_boot` を書く。`boottime()` が None なら `seen_boot` は null にする |
| `renew` | 同上 | 新設 | `renew(path: Path, launch: str, lease: Lease) -> tuple[str, Optional[float]]` | ロックの中で `launch` が同じなら `seen`・`seen_boot`（`boottime()` が None なら null）を書き、`("renewed", 書く前に読んだ clock() の値)` を返す。記録が無いか `launch` が違えば `("taken", None)`、書けなければ `("failed", None)` |
| `beat_decide` | 同上 | 新設 | `beat_decide(command_alive: bool, marked: Collection[int], own: Collection[int], parent_alive: bool) -> str` | 更新を続けるか（`renew`）、終わるか（`end`）を返す |
| `patrol_decide` | 同上 | 新設 | `patrol_decide(elapsed: float, taken: bool, lease: Lease) -> str` | 最後に更新できてからの経過と引き継ぎの知らせから、続けるか（`continue`）、止めるか（`expired`・`taken`）を返す |
| `exit_plan` | 同上 | 新設 | `exit_plan(returncode: int) -> tuple[str, int]` | コマンドの終わり方を、`("code", c)` か `("signal", N)` にする |
| `die_like` | 同上 | 新設 | `die_like(plan: tuple[str, int]) -> NoReturn` | `exit_plan` の結果のとおりに見張りを終わらせる。`("code", c)` は `os._exit(c)`。`("signal", N)` は、N が SIGKILL・SIGSTOP でなければ扱いを既定に戻してから、自分へ N を送る。SIGKILL・SIGSTOP は扱いを変えられないので、`signal.signal` を呼ばずに自分へ送る |
| `notify` | 同上 | 新設 | `notify(fd: int, launch: str, reason: str) -> None` | 知らせのパイプへ 1 行の JSON（`launch`・`reason`）を書く |
| `held` | 同上 | 新設 | `held(lock_path: Path, seconds: float) -> Iterator[bool]`（`@contextmanager`） | `LOCK_NB` の試みを繰り返し、上限の内に取れたかを返す。出るときに放す |
| `machine_marks` | 同上 | 新設 | `machine_marks() -> Optional[Marks]` | `boot_id` と PID の名前空間（`/proc/self/ns/pid` の inode の番号）を読む。読めなければ None |
| `boottime` | 同上 | 新設 | `boottime() -> Optional[float]` | `time` に `CLOCK_BOOTTIME` があれば（Linux）`time.clock_gettime(time.CLOCK_BOOTTIME)` を返す。無ければ（macOS など）None |
| `clock` | 同上 | 新設 | `clock() -> float` | 見張りが自分の経過を測る時計。`boottime()` を返し、None なら `time.monotonic()` を返す |
| `Lease.from_arg` | 同上 | 新設 | `Lease.from_arg(text: str) -> Lease` | 起動の引数の JSON から期限の値を読む |

型: `Lease`（`seconds`・`interval`・`stop`・`lock` の秒。`@dataclass(frozen=True)`）、`Marks`（`boot_id: str`・`pidns: int`）。

見張りは、`ndf` のサブコマンドを子で打つ既存の形（`child_command.ndf_command`）と同じ形で起動する。`python -I -m ndf.core.plan.lease` では起動できないためである。`plugins/ndf/pyproject.toml` は `src/ndf` をパッケージとして入れず（`package = false`）、`bin/ndf` は `src` を `PYTHONPATH` で見せている。`-I` はその `PYTHONPATH` を探索先から外すので、`-m` は `No module named 'ndf'` で落ちる（2026-12-07 にこのリポジトリの venv の Python 3.14 で確かめた）。

- argv は `[sys.executable, "-I", "-c", <起動の 1 行>, <src の絶対パス>, <記録のパス>, <launch>, <期限の値の JSON>, <知らせのパイプの fd>, "--", <ステップのコマンド>…]` である
- 起動の 1 行は、第 1 引数の `src` を `sys.path` の頭へ入れ、`runpy.run_module("ndf.core.plan.lease", run_name="__main__", alter_sys=True)` で走らせる。`src` には、プラグインの中の絶対パス `child_command.SRC` を渡す
- `-I` は、作業場所のファイルと呼び出し元の `PYTHONPATH` を読み込まないために付ける。`src` を環境変数でなく引数で渡すのは、ステップのコマンドへ `PYTHONPATH` を渡さないためである（#4029）
- 起動の 1 行は `child_command` が 1 か所で組む。今の `_boot` に引数 `module`（既定は `ndf`）を足し、argv を返す関数 `module_command(module: str, *args: str) -> list[str]` を足す。`ndf_command` と同じ部品を使い、起動の形を 2 か所に持たない

`ndf.core.plan.lease` を読み込むと、`ndf/__init__.py`（説明の文字列だけ）と `ndf/core/plan/__init__.py`（同じ）も読み込まれる。`ndf/core` には `__init__.py` が無い。この起動の形で、`lease` が読む標準ライブラリと `ndf.core.plan.files` を読み込むまでを 10 回測ると、27.2〜31.7 ミリ秒（中央値 28.9）だった。標準ライブラリだけを読み込む起動（21.4〜30.1 ミリ秒、中央値 22.7）より、中央値で約 6 ミリ秒長い。測ったのは 2026-12-07、このリポジトリの devbase のコンテナである。

- `main`
  - 事前条件: `module_command` の形で、新しいセッションで起動され、知らせのパイプの fd を `pass_fds` で受け取っている。環境に `NDF_STEP_LAUNCH` がある
  - 事後条件: コマンドが終わり、親が生きていたか、マーカーを持つプロセスがほかに残っていない。終了コードかシグナルはコマンドと同じ
  - 副作用: コマンドの起動（知らせのパイプは渡さない）・記録の書き込み・シグナル・知らせのパイプへの書き込み・標準エラーへの 1 行
  - SIGUSR1（親がステップの上限で打ち切るときの止める頼み）か SIGTERM（利用者など外からの停止）を受けたら、ハンドラーはマーカーと、最初に受けたきっかけ（`parent` か `signal`）を残すだけにする。後から別のシグナルが届いても、きっかけは変えない。主の見回りはマーカーを見て、決定 4 と同じ手順でコマンドを止める。止め終えたら、知らせのパイプへ `stopped`（`by` にきっかけ）を書いてから `die_like` でコマンドと同じ終わり方で終わる。止め終えたと確かめられなければ、下の「止め終えたと確かめられないとき」に進む
- `claim`・`renew`
  - 副作用: ロックのファイル（`steps/.lock`）と記録の書き込み（`files.write_json`。一時ファイルを書いてから置き換える）

止める手順（`expired`・`taken`・SIGUSR1・SIGTERM のどれでも同じ）は、`process_group.stop_marked` を 1 回呼ぶ。止める対象は、設計書の決定 4 のとおり、次のどちらかに当たるプロセスである。(1) 見張りと同じプロセスグループのプロセス。(2) 環境変数 `NDF_STEP_LAUNCH`（起動のマーカー。#5004 の設計が起動ごとに子の環境へ入れる値）が、この起動の `launch` と同じプロセス。

- 引数 `group` に見張り自身の組の番号を渡す。組に残ったまま環境を初期化した子（マーカーを持たない）も、止める対象と最後の確かめに入る
- 引数 `skip` に見張り自身と祖先を渡す
- 引数 `deadline` に、止め始めた時点の `time.monotonic() + stop` を渡す。`stop_marked` は、一覧の取得・環境の読み取り・猶予の待ち・探し直しのすべてをこの期限で打ち切る（#5004 の詳細設計）。そのため、一覧の取得が戻らなくても、止める手順は `stop`（10 秒）を超えない
- 引数 `known` に、前の呼び出しの `MarkedStop.known` を渡す（最初は空）。止める対象と確かめた子が、次の呼び出しで環境を読めなくなっても、残りに数え続けるためである

止める対象を選ぶ規則（組とマーカーの和から自分と祖先を除く）は、`process_group.pick_targets` の 1 か所に置く。`stop_marked` は探しのたびにこの関数で対象を選び、単体テストも同じ関数を縛る。見張りの側に同じ規則の関数を置かない。

止め終えたと確かめられないとき（`stop_marked` が `done` でない）は、プロセスの一覧全体を探す呼び直しを上限の回数までにし、上限の後は止める対象と確かめたプロセスだけを見る。止まらないプロセスのために、見張り 1 つにつき 30 秒ごとの全体の探索が無期限に続かないようにするためである（Value 2「費用・時間・繰り返しの上限に当たれば、手を広げずにやめるか縮める」）。

- 知らせのパイプへ `stop_unconfirmed` を書き、標準エラーへ残りの数を 1 行書く
- 終わらずに、記録の `launch` が自分と同じ間は `seen` の更新を続ける（設計書の決定 4）。記録の更新はファイル 1 つの書き込みなので、上限の後も続け、停止を確かめていない記録を引き継がせない
- 更新の間隔（30 秒）ごとに、新しい期限で `stop_marked` を呼び直す。呼び直しには、前の呼び出しの `MarkedStop.known` を渡す。呼び直しは、期限の方針の `retries`（10 回。約 5 分）までにする
- 呼び直しが `retries` 回に達しても止め終えたと確かめられなければ、全体の探索をやめる。標準エラーへ、復旧の判断に使う 1 行（残った pid と作成時刻・子の記録の絶対パス・「止め終えたと確かめられないので記録を残す」）を書く。この後は、更新の間隔ごとに `process_group.still_alive(known)` で、前の返りの `known` の各プロセスが同じ pid と作成時刻で残っているかだけを見る。一覧全体も環境も読まない
- 上限の後に `known` のプロセスがすべて終わったと分かったときだけ、`stop_marked` を 1 回呼んで最後の確かめをする。`done` なら下の手順で記録を消して終わる。`done` でなければ、返りの `known` で同じ見方に戻る。返りの `known` が空のまま `done` でない（一覧の取得が戻らないなど）ときは、探しも止める試みもせず、記録の更新だけを続ける。記録は残るので、次のやり直しは `active`・`lease` で止まり、利用者は標準エラーの 1 行と記録のパスから復旧を判断する
- 止め終えたと確かめられたら、ロックの中で記録の `launch` が自分と同じときだけ記録を消し、`die_like` で終わる。親はこの時点で戻っていることがある（下の「ステップの起動と知らせ」）ので、記録を消すのは見張りの役目にする
- 記録の `launch` が自分と違うと分かったら（外された・引き継がれた）、更新をやめ、止める試みだけを続ける。この試みにも同じ上限を当てる

`still_alive(known: Collection[Ident]) -> tuple[Ident, ...]` は `process_group` に足す。`known` の各 `Ident` について、その pid のプロセスが今あり、作成時刻が同じものだけを返す。pid ごとに 1 つのプロセスを読むだけで、プロセスの一覧は取らない。作成時刻を比べるのは、`pick_targets` と同じく、使い回された pid を残りに数えないためである。

時計と識別値を読めない OS（macOS など。`time.CLOCK_BOOTTIME` と `/proc` が無い）では、次のとおりにする。この扱いは設計書に無く、この詳細設計で決めた。

- 予約（`steps._reserve`）は `boot_id`・`pidns`・`seen_boot` を null にして書く。`seen` は Linux のときと同じく書く
- 見張りの受け取り（`claim`）と更新（`renew`）は `seen_boot` を null にして書き、受け取りも更新も止めない
- 見張りが自分の経過を測る時計は `clock()` で、`time.monotonic()` に代える。経過は見張りのプロセスの中だけで比べるので、別のプロセスと時計を共有しなくてよい
- やり直しの前の判定は、このホストの識別値が None なので、`judge_record` の「`here` が None」の行で決める（同じホストの記録は親の生死で決め、別のホストの記録は利用者に戻す）。`seen_boot` が null の記録を Linux のホストが読んだときは、欠けた記録として `no_seen` で止まる

親の生死は、`os.getppid()` が起動のときの値から変わったかで見る。親が落ちると、init などに引き取られて値が変わる。この見方は標準ライブラリだけで済み、pid の使い回しに惑わされない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `main` | 予約を受け取れない（`claim` が偽・ロックの上限） | 予約が外された・引き継がれた・保存先の遅れ | `claim` | コマンドを起動せず `lost` を知らせ、終了コード 0 で終わる。親はこの終了コードを読まない（`lost` の知らせが先に決める） | 親の `_after_lost` の結果（`refused` か、やり直せる `interrupted`） | 次のやり直しで判定し直す |
| `main` | 引数が足りない・JSON が壊れている | 呼ぶ側の誤り | 引数の読み取り | 標準エラーへ 1 行を書き、コマンドを起動せずに終了コード 2 | 親の `outcome_of` が終了コード 2 の結果にする | 予約は親が後始末で消す |
| `renew` | ロックの上限・`OSError` | 保存先の遅れ・障害 | `held`・`write_json` | 例外を外へ出さずに `("failed", None)` を返す。書き込みのスレッドは最後に更新できた時刻を変えない | 無し | 次の間隔で再び試す |
| `main` | 経過が「期限 − 更新の間隔」に達した | 保存先の障害・一時停止 | `patrol_decide` | 止める（`stop_marked` で SIGTERM・猶予・SIGKILL・探し直し）。止め終えたら `expired` を知らせる | 親が `interrupted`「ステップ <ステップ> は見張りが止めた（expired）」 | やり直しで流し直す |
| `main` | `renew` が `taken`（引き継がれた・外された） | 別のやり直しが予約した | `renew` の返り | 同上で、理由は `taken` | 同上（taken） | 同上 |
| `main` | SIGUSR1 か SIGTERM を受けた | 親のステップの上限（SIGUSR1）・利用者の停止（SIGTERM） | ハンドラーのマーカー | 決定 4 と同じ手順で止め、止め終えたら最初のきっかけを `by` に入れた `stopped` を知らせてから `die_like` で終わる | `by` が `parent` なら打ち切りの結果（`interrupted`「N 秒で打ち切った」）、`signal` なら `interrupted`「見張りが外から止められた」 | やり直しで流し直す |
| `main` | `stop` の内に止め終えたと確かめられない | 止まらないプロセス | `stop_marked` の返り | `stop_unconfirmed` を知らせ、標準エラーへ 1 行。終わらずに、更新と止める試みを 30 秒ごとに続ける。全体を探す呼び直しは `retries`（10 回）までで、その後は確かめたプロセスの生存だけを見る。止め終えたら自分の記録を消して終わる | 親が待ちの途中で `interrupted`（stop_unconfirmed）を返す | 記録は見張りが動く間残り、次のやり直しは `active`・`lease` で止まる |
| `notify` | `OSError`（`EPIPE`） | 親が先に落ちた | `os.write` | 無視して続ける | 無し | 無し |

更新できなかったときに最後に更新できた時刻を変えないのは、主の見回り（`patrol_decide`）が経過だけで止めると決めるためである（決定 4）。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `beat_decide` | コマンドが動いている | `renew` |
| `beat_decide` | コマンドが終わり、親が生きている | `end` |
| `beat_decide` | コマンドが終わり、親が落ちている、`marked` から `own` を除くと残る | `renew` |
| `beat_decide` | コマンドが終わり、親が落ちている、`marked` から `own` を除くと空 | `end` |
| `patrol_decide` | `taken` | `taken` |
| `patrol_decide` | `elapsed >= seconds - interval` | `expired` |
| `patrol_decide` | ほか | `continue` |
| `exit_plan` | `returncode >= 0` | `("code", returncode)` |
| `exit_plan` | `returncode < 0` | `("signal", -returncode)` |
| `die_like` | `("code", c)` | `os._exit(c)` |
| `die_like` | `("signal", N)`、N が SIGKILL・SIGSTOP でない | `signal.signal(N, SIG_DFL)` の後に `os.kill(os.getpid(), N)` |
| `die_like` | `("signal", N)`、N が SIGKILL・SIGSTOP | `signal.signal` を呼ばずに `os.kill(os.getpid(), N)`。この 2 つは扱いを設定できず、`signal.signal` が `OSError` を上げるため。SIGSTOP は `Popen.returncode` に現れない（止まっただけのプロセスは終了として返らない）が、同じ規則で扱う |

- 繰り返しの終わる条件: 見回りは 1 秒ごとに行う。`beat_decide` が `end` を返すか、`patrol_decide` か SIGUSR1・SIGTERM で止めると決めて止め終えたときに終わる。止め終えたと確かめられない間は終わらない（「止め終えたと確かめられないとき」）。マーカーのプロセスを探す（環境を読む）のは、次の 2 つの時点だけにする（決定 1）
  - 親が落ちた後にコマンドが終わった場合の、更新の間隔（30 秒）ごと
  - 止めるとき
- 計算量の注意: 見回りの 1 回は `poll()` と時計の読みだけで、ファイルも `/proc` も読まない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 期限の値 | 設定値 | `plugins/ndf/contracts/limits/plan.child-lease.json`（親が読み、見張りへ引数で渡す） | `seconds` 120・`interval` 30・`stop` 10・`lock` 10・`retries` 10 |
| 見回りの間隔 | 定数 | `lease.py` の `PATROL_SECONDS` | 1 |
| ロックのファイル | 定数 | `lease.py` の `LOCK_NAME` | `.lock`（`steps/` の下） |
| 知らせの理由 | 定数 | `lease.py` の `LOST`・`EXPIRED`・`TAKEN`・`STOP_UNCONFIRMED`・`STOPPED` | `lost`・`expired`・`taken`・`stop_unconfirmed`・`stopped` |

見回りの間隔を設定にしないのは、期限との余り（20 秒）の内訳として決定 2 が決めた値だからである。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 見張りの書き込みのスレッドと主の見回り | 最後に更新できた時刻・引き継ぎの知らせ | `threading.Lock` で守る 2 つの値。主の見回りは保存先の I/O もロックも使わない | 書き込みのスレッドが戻らなくても、主は経過で止める |
| 見張りの更新と、プランの親の判定・予約・削除と、`--release-child` | 子の記録 | `steps/.lock` の `fcntl.flock`（`held`）の中で読み直してから書く | 書くのは `launch` が自分と同じときだけ。違えば書かずに止める |
| 同じステップの 2 つの見張り | 子の記録 | 同上。2 つ目は予約を受け取れず `lost` | コマンドは 1 つしか起動しない |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `notify` | `launch`・理由 | 知らせのパイプ | 記録の中身 |
| `main` | 止めきれなかったことと残りの数 | 標準エラー（親がステップのログへ足す） | 環境の中身・ホスト名 |
| `claim`・`renew` | `state`・`pid`・`started`・`seen`・`seen_boot` | 子の記録 | 無し |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `held` | `core/durable_locks.py` の `try_flock`・`wait_lock` | `grep -rn 'LOCK_NB' plugins/ndf/src` | 使えない。`durable_locks` は上限の表と `durable` の例外を読み込み、見張りの起動を重くする。取り方は同じ形（`LOCK_NB` を繰り返す）にする |
| `machine_marks` | `core/route/lint.py` の `machine_identity` | `grep -rn 'boot_id' plugins/ndf/src` | 使えない。`psutil` を読み込み、名前空間を `readlink` の文字列で返す。設計書は inode の番号で比べる |
| `claim`・`renew` | `core/plan/files.py` の `write_json` | `files.py` を読んだ | 使う（標準ライブラリだけを読む） |
| 止める手順 | `process_group.stop_marked`（#5004 の詳細設計） | #5004 の詳細設計 | 使う。止めるときだけ関数の中で読み込み、引数 `group` に自分の組の番号を、`skip` に自分と祖先を、`deadline` に止め始めた時点の `time.monotonic() + stop` を、`known` に前の呼び出しの `MarkedStop.known` を渡す。#5004 の設計書の段階の `stop_marked` には期限の引数が無く、3 秒の猶予を伴う停止を探し直しのたびに繰り返せた。そのため、この設計の求めで #5004 の詳細設計に `deadline` を足した（実装は #5004 で入る） |
| `die_like` | `domains/relay/cli_account.py` の `signal.raise_signal` | `grep -rn 'raise_signal' plugins/ndf/src` | 同じ形を使う（既定の扱いに戻してから自分へ送る）。SIGKILL・SIGSTOP は扱いを戻さずに送る |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `beat_decide` | コマンドが動いている間は `renew`。親が生きていればコマンドの終わりで `end` | `marked` に自分と祖先しか無ければ、親が落ちていても `end` | 親の生存だけで決めるように壊すと落ちる |
| `patrol_decide` | 89 秒は `continue`、90 秒は `expired` | 経過がちょうど 90 秒 | `taken` が立てば経過によらず `taken` |
| `claim` | 予約の `launch` が同じなら `running` と `started` を書き、真 | 受け取った後の `renew` でも `started` は変わらない | `launch` が違う・`state` が `running`・記録が無い・ロックの上限なら偽で、記録を変えない |
| `renew` | `launch` が同じなら `seen`・`seen_boot` を書いて `renewed` | — | `launch` が違うか記録が無ければ `taken`。書き込みの差し替えが `OSError` なら例外を外へ出さずに `failed` |
| `exit_plan` | 0 は `("code", 0)`、3 は `("code", 3)` | -15 は `("signal", 15)`、-9 は `("signal", 9)` | — |
| `die_like` | `os.kill`・`signal.signal`・`os._exit` を差し替え、`("signal", 15)` で扱いを既定に戻してから自分へ 15 を送る | `("signal", 9)` では `signal.signal` を呼ばずに自分へ 9 を送る（監視が猶予の後に SIGKILL で子を止めた場合） | `("signal", 9)` で `signal.signal` を呼ぶように壊すと落ちる |
| `boottime`・`clock` | `CLOCK_BOOTTIME` があれば `boottime` はその値 | `time` から `CLOCK_BOOTTIME` を消すと `boottime` は None、`clock` は `time.monotonic` の値 | — |
| `claim`・`renew`（時計と識別値の無い OS） | `boottime` と `machine_marks` を両方 None に差し替えても、受け取りと更新が通り、`seen_boot` が null で `seen` が書かれる | — | どちらかが None で例外が出るように壊すと落ちる |
| `main`（止める手順） | SIGUSR1 か SIGTERM のマーカーを立てると、`stop_marked` の差し替えが期限・自分の組の番号つきで呼ばれ、`done` なら `stopped` を知らせてから `die_like` へ進む | `stop_marked` が `done` でなければ `stop_unconfirmed` を知らせ、更新を続ける。次の呼び直しには前の返りの `known` が渡り、`done` になると記録を消して終わる。`stop_marked` の差し替えが `retries` 回 `done` でないと、それ以降は呼ばれず `still_alive` の差し替えだけが呼ばれ、更新は続く。`still_alive` が空を返すと `stop_marked` が 1 回だけ呼ばれる | 記録の `launch` が違えば、止め終えても記録を消さない。上限の後も `stop_marked` を呼び続けるように壊すと落ちる |
| `held` | 上限の内に取れれば真 | — | 取る関数を「取れない」に差し替えると、上限で偽を返し待ち続けない |

## やり直しの前の判定と予約（`core/plan/steps.py`）

満たす決定: 決定 1・2・3・4、受け入れ条件 1・2・3・5

分け方の理由: 判定（`judge_record`）は純粋な関数にする。引数は、記録のバイト列・読み込みの誤り・このホストの識別値・起動からの時計・保存先がローカルか・親が動いているかである。設計書の判定の図の分岐をそのまま表にコピーし、分岐ごとにテストで縛るためである。ロックの中で読み直し、判定し、予約するまでを `ensure_previous_stopped` が行う。親の落ちた記録の子の回収（#5004 のマーカーでの停止）は、ロックを放して行う（設計書の「起動の手順」の 1）。`ensure_previous_stopped` の責務は、今の「止めた pid を返す」から「判定して予約を書く」に変わる。そのため引数に `launch` と `lease` を足す。止まりの結果に `child_record` を載せるため、`StepRefused` に欄を足す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ensure_previous_stopped` | `plugins/ndf/src/ndf/core/plan/steps.py` | 変更 | `ensure_previous_stopped(state_dir: Path, step_id: str, launch: str, lease: lease.Lease) -> None` | ロックの中で記録を読み直して判定し、進めるなら予約で置き換える。止まるなら `StepRefused`。親の落ちた記録は回収してから判定し直す |
| `StepRefused` | 同上 | 変更 | `StepRefused(message: str, record: Optional[dict[str, Any]] = None)` | 止まりの説明と、停止結果の `metrics.child_record` に載せる値を持つ |
| `judge_record` | 同上 | 新設 | `judge_record(raw: Optional[bytes], error: Optional[OSError], here: Optional[lease.Marks], now_boot: Optional[float], local: bool, parent_alive: Callable[[dict[str, Any]], bool], lease: lease.Lease) -> Verdict` | 設計書の判定の図のとおりに、記録の扱いを決める |
| `_read_bytes` | 同上 | 新設 | `_read_bytes(path: Path) -> tuple[Optional[bytes], Optional[OSError]]` | 記録のバイト列を読む。無ければ `(None, None)`、読めなければ `(None, 誤り)` |
| `_store_is_local` | 同上 | 新設 | `_store_is_local(state_dir: Path) -> bool` | 保存先のファイルシステムの種類が、決めた一覧（ローカル）にあるか |
| `_parent_alive` | 同上 | 新設 | `_parent_alive(record: dict[str, Any]) -> bool` | 記録の `parent` の作成時刻が `parent_started` と同じなら真 |
| `_reserve` | 同上 | 新設 | `_reserve(path: Path, launch: str, here: Optional[lease.Marks]) -> None` | 予約（`state` `reserved`・`pid` null・`launch`・`host`・`boot_id`・`pidns`・`parent`・`parent_started`・`seen`・`seen_boot`）を書く。`here` が None なら `boot_id`・`pidns` を、`lease.boottime()` が None なら `seen_boot` を null にする。呼ぶ側がロックを持つ |
| `_drop_if_ours` | 同上 | 新設 | `_drop_if_ours(path: Path, launch: str, lease: lease.Lease) -> None` | ロックの中で記録の `launch` が同じときだけ消す |
| `child_record_metrics` | 同上 | 新設 | `child_record_metrics(step_id: str, path: Path, raw: Optional[bytes], reason: str, expires: Optional[float] = None) -> dict[str, Any]` | 停止結果に載せる値を作る。記録から読んだ値は整数か数と確かめた `pid`・`started`・`seen` だけを写す |

`Verdict` は `@dataclass(frozen=True)` で、`action`・`reason`・`expires` を持つ。`action` は `go`・`release`・`recover`・`legacy`・`refuse` のどれかである。`reason` は、`refuse` のとき `lease`・`active`・`no_seen`・`corrupt`・`inaccessible`・`remote_store`、`release` のとき `expired`・`rebooted` である。`expires` は `lease` のときに持つ。

- `ensure_previous_stopped`
  - 事後条件: 戻ったとき、記録は今の `launch` の予約である。`StepRefused` のとき、記録は変わっていない（回収で止めたプロセスはある）
  - 副作用: ロック・記録の書き込み・シグナル（`legacy` と `recover` のとき）・ログ（外したときのパス・SHA-256・判定の結果・経過の秒）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `ensure_previous_stopped` | ロックを上限の内に取れない | 見張りの書き込みが保存先の I/O で止まった | `lease.held` | `StepRefused`（`locked`）。記録を変えない | `refused`「ステップ <ステップ> の子の記録のロックを取れない」 | 少し後に `retry` |
| `ensure_previous_stopped` | 回収で止めきれない | #5004 の `stop_marked` が `done` でない | 回収の返り | `StepRefused`、記録を残す | #5004 の詳細設計の説明 | 同上 |
| `_read_bytes` | `OSError`（`FileNotFoundError` 以外） | 権限が無いなど | `Path.read_bytes` | `(None, 誤り)` を返し、判定が `inaccessible` にする | `refused`、説明に記録の絶対パスと OS の誤り | 読めるようにしてから `retry` |
| `_store_is_local` | ファイルシステムの一覧を読めない | `psutil.disk_partitions` の例外 | `_store_is_local` | 偽（ローカルと確かめられない）を返す | 期限を過ぎた別のホストの記録が `remote_store` で止まる | 利用者の確認の後の `retry --release-child` |
| `_parent_alive` | 親のプロセスを読めない（`AccessDenied`） | 別の利用者 | `psutil.Process` | 真（動いているとみなす）を返す | `active` で止まる | 親が終わった後の `retry` |
| `_drop_if_ours` | ロックを上限の内に取れない | 同上 | `lease.held` | 消さずに戻る | 無し | 次のやり直しが判定で外す |

`_parent_alive` を読めないときに真へ倒すのは、動いている実行を止めない側に倒すためである（確定仕様 [docs/specifications/ndf-rebuild-libraries.md](../docs/specifications/ndf-rebuild-libraries.md) の決定 35 の約束）。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `judge_record` | 記録が無い | `go` |
| `judge_record` | 読めない（`error` がある） | `refuse`・`inaccessible` |
| `judge_record` | JSON でない・辞書でない | `refuse`・`corrupt` |
| `judge_record` | `state` が無い・ホストが同じ | `legacy`（今の組の生死の扱い。組の頭の作成時刻が `started` より後ならシグナルを送らずに外す） |
| `judge_record` | `state` が無い・ホストが違う | `refuse`・`no_seen` |
| `judge_record` | `state` がある・`seen_boot`・`boot_id`・`pidns` のどれかが欠けるか型が違う | `refuse`・`no_seen` |
| `judge_record` | 記録の識別値（`boot_id` と `pidns` の組。ホスト名は含めない）が判定するプロセスの値と同じ・親が動いている | `refuse`・`active` |
| `judge_record` | 記録の識別値が判定するプロセスの値と同じ・親が落ちている | `recover`（#5004 の `stop_marked` で回収してから判定し直す） |
| `judge_record` | 識別値が違う・保存先がローカルでない | `refuse`・`remote_store` |
| `judge_record` | 識別値が違う・ローカル・`boot_id` が違う | `release`・`rebooted` |
| `judge_record` | 識別値が違う・ローカル・`boot_id` が同じ・`now_boot - seen_boot >= seconds` | `release`・`expired` |
| `judge_record` | 識別値が違う・ローカル・`boot_id` が同じ・期限の内 | `refuse`・`lease`（`expires` は `seen + (seconds - (now_boot - seen_boot))`） |
| `judge_record` | このホストの識別値を読めない（`here` が None。`/proc` の無い OS）・`state` がある・ホストが同じ・親が動いている | `refuse`・`active` |
| `judge_record` | `here` が None・`state` がある・ホストが同じ・親が落ちている | `recover`（`stop_marked` で回収してから判定し直す） |
| `judge_record` | `here` が None・`state` がある・ホストが違う | `refuse`・`no_seen` |
| `ensure_previous_stopped` | `recover` で止め終え、読み直した記録のバイト列が止める前と同じ | 判定し直さずに予約で置き換える |
| `ensure_previous_stopped` | `recover` の後、記録が変わっている | 読み直した記録で判定をやり直す |

`here` が None のときの扱いは設計書に無く、この詳細設計で決めた。macOS などでは `boot_id` と PID の名前空間を読めない。そのため、`state` のある同じホストの記録は、識別値が判定するプロセスの値と同じ記録と同じく、記録を書いたプランの親の生死で決める。予約（`pid` が null で組が無い）も同じ規則で扱えるので、組の生死では決めない。`state` の無い記録は、変える前の実装と同じく `legacy` の行（組の生死）で扱い、受け入れ条件 5（前の版の同じホストの記録の扱いを変えない）を保つ。別のホストの記録は確かめる材料が無いので、利用者に戻す（E4）。予約・受け取り・更新を null の欄で続ける経路は「見張り」の節の「時計と識別値を読めない OS」にある。

- 繰り返しの終わる条件: `ensure_previous_stopped` の判定し直しは、回収のたびに記録が別の予約に変わった場合にだけ続く。別の予約は親が動いているので次の判定が `active` で止まり、2 回目で終わる

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| ローカルのファイルシステムの一覧 | 定数 | `steps.py` の `LOCAL_FS` | `ext2`・`ext3`・`ext4`・`xfs`・`btrfs`・`tmpfs`・`overlay`・`zfs`・`apfs`・`hfs` |
| 期限の方針の名前 | 定数 | `steps.py` の `CHILD_LEASE` | `plan.child-lease` |

ファイルシステムの種類は `psutil.disk_partitions(all=True)` から決める。保存先の実パスに最も長く一致するマウントポイントの `fstype` を使う。標準ライブラリの `os.statvfs` は種類を返さず、`/proc/self/mountinfo` は Linux にしか無いためである。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じステップの 2 つのやり直し（同じコンテナ・別のコンテナ） | 子の記録 | `steps/.lock` の中で読み直し、判定から予約までを行う | 2 つ目は 1 つ目の予約か `running` を読み、`active` か `lease` で止まる |
| やり直しと、回収のシグナル | 前の起動の子孫 | ロックを放してから止め、取り直して読み直す | 回収の後に記録が変わっていれば判定し直す |
| やり直しと `--release-child` | 子の記録 | どちらも `steps/.lock` の中で書く | `--release-child` はバイト列の一致を確かめてから移す |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `ensure_previous_stopped` | 外した記録のパス・SHA-256・判定の結果（`release` の `expired`・`rebooted`、または記録を書いた親が落ちていて `recover` で回収してから外した `orphaned`）・判定に使った経過の秒 | プランのログ（info） | 記録から読んだ文字列（`host`・`launch` など。C1） |
| `child_record_metrics` | `step`・`path`・`pid`・`started`・`seen`（整数か数と確かめたものだけ）・`fingerprint`・`reason`・`expires` | 停止結果の `metrics.child_record` | 同上 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_parent_alive` | `core/route/lint.py` の `process_identity` | `grep -rn 'create_time' plugins/ndf/src` | 使えない。Linux では clock tick の文字列で、`parent_started`（`psutil` の `create_time`）と比べられない。`steps._created_of`（#5004）と同じ読み方にする |
| `_store_is_local` | 無し | `grep -rn 'disk_partitions\|mountinfo' plugins/ndf/src` | 無いので新設する |
| `_reserve`・`_drop_if_ours` | `lease.held`・`files.write_json` | この詳細設計 | 使う |
| `judge_record` | `steps._live_start` | `steps.py` を読んだ | 使えない。動いているステップを数える判定で、外してよいかは決めない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `judge_record` | 判定の表の各行（設計書のテスト設計の受け入れ条件 1・2・E4・5、「pid の使い回し」の行） | `seen_boot` からちょうど 120 秒で `release`。`boot_id` が同じなら実時間の時計を 45 秒進めても `lease` | 読めない記録は `fingerprint` を持たない `inaccessible`。保存先を NFS に差し替えると期限を過ぎても `remote_store` |
| `ensure_previous_stopped` | 記録が無ければ予約を書く。期限を過ぎた記録は外して予約を書く | ロックの中の読み直しで `seen_boot` が新しくなっていれば `lease`。消えていれば予約 | ロックを取る関数を上限で取れないに差し替えると `locked` で、記録は変わらない |
| `ensure_previous_stopped`（回収） | 親の生存を「落ちた」に差し替えた `running` の記録は、組が終わっていても `stop_marked` が呼ばれ、止め終えたら予約 | 回収の後に記録が同じなら `stop_marked` は 1 回だけ | 回収の後に別の予約へ変わっていれば `active`。`stop_marked` が止めきれなければ `refused` で記録が残る |
| `child_record_metrics` | 決めた欄だけを持つ | `pid` が文字列なら写さない | `host` にマーカーの文字列を入れても結果に出ない |
| `_parent_alive` | 作成時刻が同じなら真 | — | 別のプロセスに使い回された pid（作成時刻が違う）は偽。読めなければ真 |
| `judge_record`・`_reserve`（時計と識別値の無い OS） | `here` と `now_boot` を両方 None にすると、同じホストの予約は親が動いていれば `active`、落ちていれば `recover`。`_reserve` は `boot_id`・`pidns`・`seen_boot` を null で書く | `state` の無い同じホストの記録は `legacy` | 別のホストの記録は `no_seen`。`now_boot` が None でも例外にならない |

## ステップの起動と知らせ（`core/plan/steps.py` の `run`）

満たす決定: 決定 1・4、受け入れ条件 1・2

分け方の理由: 起動（`_spawn_watcher`）・作成時刻の書き足し（`_note_created`）・待ち（`_wait_watcher`）・知らせの読み取り（`_read_notice`）・予約を受け取れなかったときの判定（`_after_lost`）を分ける。`run` は設計書の「起動の手順」の 1〜6 を順に呼ぶだけにし、手順の番号と関数が 1 対 1 に読めるようにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `run` | `plugins/ndf/src/ndf/core/plan/steps.py` | 変更 | 変えない（`(ctx: StepContext, step: Step) -> dict[str, Any]`） | 判定と予約 → `probe` → 見張りの起動 → 待ち（知らせの読み取りを含む）→ 自分の記録の削除の順に進める |
| `_spawn_watcher` | 同上 | 新設 | `_spawn_watcher(ctx: StepContext, step: Step, launch: str, path: Path, lease: lease.Lease) -> tuple[subprocess.Popen, int]` | 知らせのパイプを作り、見張りを `child_command.module_command("ndf.core.plan.lease", …)` の argv で新しいセッションに起動し、読み取り側の fd を返す。読み取り側は待たずに読める（`O_NONBLOCK`）ようにする |
| `_wait_watcher` | 同上 | 新設 | `_wait_watcher(proc: subprocess.Popen, fd: int, launch: str, timeout: float, lease: lease.Lease) -> Waited` | 見張りの終わりと知らせを、見回りの間隔（1 秒）ごとに交互に見て待つ。ステップの上限を過ぎたときの止め方は、下の「親の待ち方と記録の寿命」の箇条に従う（見張りの pid にだけ SIGUSR1 を送る） |
| `_after_lost` | 同上 | 新設 | `_after_lost(state_dir: Path, step_id: str, launch: str, lease: lease.Lease) -> dict[str, Any]` | 見張りが予約を受け取れなかった（`lost`）ときに、ロックの中で記録を読み直して判定し、ステップの結果を返す |
| `_note_created` | 同上 | 新設 | `_note_created(path: Path, launch: str, created: Optional[float], lease: lease.Lease) -> None` | ロックの中で記録の `launch` が同じなら `created`（見張りの作成時刻。#5004 の `_created_of`）を書き足す |
| `_read_notice` | 同上 | 新設 | `_read_notice(fd: int, launch: str) -> Optional[Notice]` | 知らせのパイプを待たずに読み、`launch` が同じ行を `Notice` にして返す。無ければ None。待ちの途中でも見張りが終わった後でも呼ぶ |

`Notice` は `@dataclass(frozen=True)` で、`reason: str`（`lost`・`expired`・`taken`・`stop_unconfirmed`・`stopped`）と `by: Optional[str]`（`stopped` のときのきっかけ。`parent` か `signal`。ほかの理由と古い形の行では None）を持つ。

`Waited` は `@dataclass(frozen=True)` で、`stdout: str`・`stderr: str`・`notice: Optional[Notice]`・`timed_out: bool`・`stopped: Optional[bool]` を持つ。`stopped` は、ステップの上限で止めたときに止め終えたと確かめられたか（上限で止めていなければ None）である。

親の待ち方と記録の寿命は、次のとおりにする。停止を確かめられるまで、見張りか記録のどちらかが残り、次のやり直しを止める。

- 親は `proc.communicate(timeout=1)` を繰り返し、その合間に `_read_notice` を呼ぶ。`communicate` は時間切れの後に呼び直しても、それまでの出力を保つ
- 待ちの途中で読んだ `Notice` は、`reason` と `by` をそのまま `_wait_watcher` の中に保ち、返す `Waited.notice` に入れる。パイプから一度読んだ行は二度読めないので、見張りが終わった後に読み直して捨てない
- 見張りが終わったら、まだ `Notice` を読んでいなければもう一度 `_read_notice` を呼ぶ。結果は `Waited.notice` の `reason` と `by` で決める。知らせが無ければ今の読み方（`outcome_of`）で決める。どちらでも `_drop_if_ours` で記録を消す
- 待ちの途中で `stop_unconfirmed` を読んだら、見張りの終わりを待たずに `interrupted`「ステップ <ステップ> は見張りが止めた（stop_unconfirmed）」を返す。見張りには触らず、記録も消さない。見張りは止める試みと更新を続け、止め終えたら自分で記録を消す（「見張り」の節）。親は自分の側のパイプを閉じてから返る
- ステップの上限（`timeout`）を過ぎたら、見張りの組へまとめて送らず、見張りの pid にだけ SIGUSR1 を送る。見張りは SIGUSR1 を親からの「止めて」の頼みとして受け、子孫を止め終えてから終わる（「見張り」の節）。組へ送ると見張りとコマンドが同時に止まり、見張りが止め終えたかを確かめられないためである
- SIGUSR1 の後は、`stop` と見回りの間隔 2 回分（12 秒）を上限に、見張りの終わりか知らせを待つ。見張りが `stopped` を知らせてから終わったときだけ記録を消し、説明は `stopped` の `by` で決める（`parent` なら「N 秒で打ち切った」、`signal` なら「見張りが外から止められた」、無ければ「見張りが止めた（stopped）」）。`stop_unconfirmed` を読んだら、上と同じく記録を残して返す
- 見張りが `stopped` を知らせずに終わったとき（外から強制的に止められたなど）は、子孫を止めたと確かめられないので、記録を消さずに次の代わりの手順へ進む
- 上限の内に見張りが終わらず知らせも無ければ（見張りが応答しない）、#5004 の詳細設計の打ち切り（`stop_group` → `stop_marked` → `collect_stderr`）に進む。`stop_marked` には `time.monotonic() + stop` を `deadline` に渡す。`done` のときだけ記録を消し、でなければ記録を残して「（子孫 N 個を止められなかった）」を説明に足す。残った記録は、次のやり直しの判定（親が動いていれば `active`、落ちていれば回収）が扱う

#5004 の詳細設計の `run` の「上限を超えた」の行（`stop_group` → `stop_marked` → `collect_stderr`）は、この設計で、見張りへの SIGUSR1 の後の代わりの手順になる。

#5004 の詳細設計では、子の記録の `created` を起動の直後に `_write_pid` が書いた。この設計では、記録を書くのが予約（親）と受け取り（見張り）に分かれる。そのため、見張りを起動した後に `_note_created` が書き足す。記録の書き込みはステップごとに 1 回増える。設計書の決定 1 の見積もり（予約と受け取りの 2 回）に、1 回（約 0.9 ミリ秒）が加わる。作成時刻を親が起動の前に書く案は採らない。`psutil` の作成時刻は、OS の起動の時刻（秒の単位）から計算する。そのため、起動の前に読んだ実時間の時刻が、子孫の作成時刻より後になることがある。この値は絞り込みの下限に使えない。#5004 の決定 1 で「以上」で比べる理由と同じである。

- `run`
  - 事後条件: 戻ったとき、記録の `launch` が自分の予約なら記録は消えている（`_drop_if_ours`）。ただし、`stop_unconfirmed` を読んだときと、上限の打ち切りで止め終えたと確かめられなかったときは、記録を残す
  - 副作用: 見張りの起動・パイプ・記録の書き込みと削除

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `run` | `probe` が済んでいた・確かめられない | — | `_probe` | `_drop_if_ours` で予約を消してから返す | 今と同じ | 今と同じ |
| `_spawn_watcher` | `OSError` | 起動できない | `subprocess.Popen` | パイプを閉じて上げる。`run` が予約を消して `precondition` | 今と同じ | 今と同じ |
| `_read_notice` | 読めない（`BlockingIOError` を含む）・JSON でない・`launch` が違う | まだ書かれていない・見張りが知らせずに終わった・別の起動の行 | `os.read`・`json.loads` | None を返す。見張りが終わった後なら、今の結果の読み方（`outcome_of`）で決める | 無し | 無し |
| `run` | 知らせが `expired`・`taken` | 見張りが止めた | `_read_notice` | 子の終了コードや結果 JSON より先に `interrupted`「ステップ <ステップ> は見張りが止めた（<理由>）」。記録を消す | 停止結果の説明 | やり直しで流し直す |
| `run` | `Waited.notice` が `stopped` で `by` が `signal`（親が SIGUSR1 を送ったかによらない） | 利用者などが外から見張りに SIGTERM を送った | `_read_notice` | `interrupted`「ステップ <ステップ> の見張りが外から止められた（stopped）」を返し、記録を消す。上限の打ち切りとは報告しない | 停止結果の説明 | やり直しで流し直す |
| `run` | `Waited.notice` が `stopped` で `by` が `parent` | 親が上限で SIGUSR1 を送った | `_read_notice` | 打ち切りの結果（`interrupted`「N 秒で打ち切った」）を返し、記録を消す | 停止結果の説明 | やり直しで流し直す |
| `run` | `Waited.notice` が `stopped` で `by` が無いか知らない値 | 古い形の知らせ・壊れた行 | `_read_notice` | `interrupted`「ステップ <ステップ> は見張りが止めた（stopped）」を返し、記録を消す | 停止結果の説明 | やり直しで流し直す |
| `run` | 知らせが `stop_unconfirmed` | 見張りが止め終えたと確かめられない | 待ちの途中の `_read_notice` | 見張りの終わりを待たずに `interrupted`（stop_unconfirmed）を返す。記録は消さない | 停止結果の説明 | 見張りが止め終えて記録を消した後のやり直しで流し直す。それまでは `active`・`lease` で止まる |
| `run` | 知らせが `lost` | 予約を受け取れなかった | `_read_notice` | `_after_lost` の結果を返す。見張りの終了コード 0 は成功として読まない | 下の `_after_lost` の行 | 下の行 |
| `_after_lost` | 読み直した判定が `refuse` | 別のやり直しが予約した・期限の内の記録 | `judge_record` | その判定の `refused`（`child_record` 付き）を返す | `refused` の説明 | 判定に従う |
| `_after_lost` | 読み直した判定が `go`・`release`・`recover`・`legacy`、または記録が自分の予約のまま | 予約が外された・ロックの上限で受け取れなかった | `judge_record` | このステップの呼び出しでは予約し直さず、コマンドも起動しない。記録が自分の予約なら `_drop_if_ours` で消す。`interrupted`「ステップ <ステップ> は予約を受け取れず、コマンドを起動しなかった（lost）」を返す | 停止結果の説明 | やり直しで流し直す。次の呼び出しが判定から始め直す |
| `_after_lost` | ロックを上限の内に取れない | 保存先の遅れ | `lease.held` | `refused`（`locked`） | 今の `locked` と同じ | 少し後に `retry` |
| `_wait_watcher` | ステップの上限の後、12 秒の内に見張りが終わらず知らせも無い | 見張りが応答しない | 待ちの上限 | #5004 の打ち切りに進む（上の箇条） | `interrupted`「N 秒で打ち切った」。止めきれなければ数を足す | 止めきれなければ記録が残り、次のやり直しが判定で扱う |
| `_note_created` | ロックの上限・`launch` が違う | 保存先の遅れ・引き継がれた | `lease.held` | 書かずに戻る | 無し | 回収は `created` が無いので `since=0` で探す（#5004 の詳細設計） |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 親の `_note_created` と見張りの `claim`・`renew` | 子の記録 | どちらも `steps/.lock` の中で読み直し、自分の欄だけを書き換えて残りを保つ | 順序によらず、記録は両方の欄を持つ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `run` | 見張りの起動の差し替えが 1 回だけ呼ばれ、終わると自分の記録を消す | `probe` が済んでいれば予約が消え、見張りは起動しない | 見張りの起動が失敗すれば予約が消える。親の後始末は `launch` が違えば消さない |
| `_read_notice` | `expired` の知らせで、子の終了コード 0・結果 `ok` でも `interrupted`。`stopped` の行は `by` を持つ `Notice` になる | 知らせが無ければ今の読み方。`by` の無い `stopped` の行は `by` が None | `launch` が違う知らせは無視する |
| `_wait_watcher`（通知の保持） | 待ちの途中で `stopped`（`by` が `signal`）を読んだ後に見張りが終わると、`Waited.notice` が同じ `reason` と `by` を持ち、結果は「見張りが外から止められた」 | 終わった後のパイプが空でも、途中で読んだ `Notice` は失われない | 途中で読んだ通知を捨てて読み直すように壊すと落ちる |
| `_wait_watcher` | 見張りが終わる前に `stop_unconfirmed` を読むと、見張りの終わりを待たずに返し、記録を消さない | 上限を過ぎると見張りの pid にだけ SIGUSR1 が届き（組への送信の差し替えは呼ばれない）、見張りが `stopped` を知らせて終われば記録を消す。`stopped` を知らせずに終わると、組の停止と `stop_marked` の差し替えが呼ばれ、`done` でなければ記録が残る | 12 秒の内に見張りが終わらないと、`stop_marked` の差し替えが `deadline` 付きで呼ばれ、`done` でなければ記録が残る |
| `_wait_watcher`（`stopped` のきっかけ） | `by` が `parent` の `stopped` は「N 秒で打ち切った」 | 見張りのハンドラーへ SIGTERM、続けて SIGUSR1 の順に差し替えて渡すと、`by` は `signal` のままで、親が上限で SIGUSR1 を送った後に読んでも「見張りが外から止められた」になる。逆の順なら `parent` | `by` の無い `stopped` は「見張りが止めた（stopped）」 |
| `_after_lost` | 読み直した記録が別の予約なら `active` の `refused` | 記録が消えていれば（判定が `go`）、見張りの起動の差し替えを呼ばずに `interrupted`（lost）。見張りの終了コード 0 でも `ok` にならない | ロックの上限なら `locked`。記録が自分の予約のままなら消してから `interrupted` |
| `_note_created` | `launch` が同じなら `created` を足し、ほかの欄を保つ | — | `launch` が違えば書かない |

## プランの停止結果への受け渡し（`records.py`・`runner.py`・`plan.result.schema.json`）

満たす決定: 決定 3、受け入れ条件 3

分け方の理由: `metrics.child_record` は、ステップの欠け（`gaps`）を回の結果へ運ぶ今の経路（`records._keep_step_gaps`・`recorded_step_gaps`）と同じ形で運ぶ。耐久ワークフローの最後の値（`final`）はステップの細かい欄を持たない。そのため、状態の保存先の記録を介す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_keep_step_child` | `plugins/ndf/src/ndf/core/plan/records.py` | 新設 | `_keep_step_child(state_dir: Path, step_id: str, record: Optional[dict[str, Any]]) -> None` | ステップの `child_record` を保存先へ残す（None なら消す） |
| `recorded_step_child` | 同上 | 新設 | `recorded_step_child(state_dir: Path) -> dict[str, dict[str, Any]]` | ステップごとの `child_record` を返す |
| `run_step` | `plugins/ndf/src/ndf/core/plan/runner.py` | 変更 | 変えない | `steps.run` の結果の `child_record` を `_keep_step_child` で残す |
| `final_result`・`_result_of` | 同上 | 変更 | 変えない | `refused` で止まった回の停止結果の `metrics` に、止まったステップの `child_record` を載せる |
| `metrics.child_record` | `plugins/ndf/contracts/schemas/io/plan.result.schema.json` | 新設 | `object`（`step`・`path`・`reason` は必須、`pid`・`started`・`seen`・`fingerprint`・`expires` は任意） | 前の子の記録に止まった停止結果の欄 |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_keep_step_child` | `OSError` | 保存先を書けない | `files.write_json` | 今の `_keep_step_gaps` と同じ扱い（例外を上げる） | 耐久ワークフローの例外として `unknown` | やり直しで流し直す |
| `recorded_step_child` | 記録が壊れている | 書きかけ | `files.read_json` | 空として扱い、`metrics.child_record` を載せない | 工程の結果の次の手が今の `retry` になる | 今の `retry` で判定し直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_result_of` | `refused` で止まった回の停止結果に `metrics.child_record` が載り、結果の形の検査を通る | `child_record` の無い `refused` は今と同じ | `host` にマーカーの文字列を入れた記録でも、停止結果にその文字列が無い |

## 工程の失敗の結果（`progress/run.py`・`progress/run_failed.py`）

満たす決定: 決定 3、受け入れ条件 3・4

分け方の理由: `child_record` の欄の確かめ・説明・次の手を `run_failed` に置く。失敗の結果の次の手（`failed_routes`・`stale_routes`）をすでにここが持つためである。`_failed_with` は、失敗のイベントの payload に `child_record` を写すために引数を 1 つ足す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_step_draft` | `plugins/ndf/src/ndf/progress/run.py` | 変更 | 変えない | 停止したステップの結果の `metrics.child_record` を `checked_child_record` で確かめ、失敗のイベントへ渡す |
| `_failed_with` | 同上 | 変更 | `_failed_with(s, step, rev, cause, gaps=(), child_record: Optional[Mapping[str, Any]] = None) -> model.EventDraft` | `child_record` があれば payload に残す |
| `_failed_report` | 同上 | 変更 | 変えない | イベントが `child_record` を持てば、説明と `routes.retry` と `metrics.needs_user` を `reason` ごとに組む。工程が解除の途中なら、同じ解除のコマンドを打ち直す手を載せる |
| `checked_child_record` | `plugins/ndf/src/ndf/progress/run_failed.py` | 新設 | `checked_child_record(raw: Any) -> Optional[dict[str, Any]]` | 決めた欄だけを、型を確かめて写す。`reason` が知らない値なら None |
| `child_record_detail` | 同上 | 新設 | `child_record_detail(rec: Mapping[str, Any]) -> str` | 説明に足す文（記録の絶対パス・確かめた数の欄・`reason` ごとの文。決定 3 の「利用者に確かめてもらうこと」の表） |
| `child_record_routes` | 同上 | 新設 | `child_record_routes(machine_id: str, stage: str, stop: int, rec: Mapping[str, Any]) -> tuple[dict[str, Any], Optional[str]]` | 次の手と、利用者に頼むこと（`metrics.needs_user` の値）を返す |

`needs_user` は結果の最上位の欄にせず、`metrics.needs_user`（利用者に頼むことの文）にする。理由は、結果のスキーマ（`contracts/schemas/result.schema.json`）が最上位に知らない欄を許さず、`metrics` は欄を決めていないためである。設計書の「停止理由の種類と結果 JSON のコントラクトの形は保つ」を、スキーマを変えずに満たす。

`routes.retry` の `<利用者の回答>` は、今の `ask`（`run_failed.cmd` の `ask=("reason",)`）で空けておく。`--release-child`・`--stop`・`--confirm` の値はイベントから埋める。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `checked_child_record` | 欄の型が違う・`reason` が知らない値 | 新しい版の結果・壊れた結果 | `checked_child_record` | None を返し、今の失敗の結果（`failed_routes`）にする | 今と同じ | 今の `retry` で判定し直す |
| `_failed_report` | `reason` が `no_seen`・`corrupt`・`remote_store` のどれかなのに `fingerprint` が無い | 本来は起きない（バイト列を読めない記録は `inaccessible` になる）。壊れた結果を受けたときの守りとして扱う | `child_record_routes` | `routes.retry` に解除のコマンドを載せず、今の `retry` と `needs_user` だけを載せる | 説明に「記録を読めない」 | 読めるようにしてから `retry` |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_failed_report` | `no_seen` の失敗で `routes.retry` が `--release-child <パス> --stop <番号> --confirm <fingerprint>` を持ち、`reason` が空いていて、`metrics.needs_user` がある | `lease` は今の `retry` で `needs_user` なし。`inaccessible` は今の `retry` で `needs_user` あり | 結果がコントラクトの検査を通る |
| `checked_child_record` | 決めた欄を写す | 任意の欄が無くても写す | `host` などほかの欄は写さない。型の違う欄は捨てる |
| `_step_draft` | `child_record` が失敗のイベントの payload に載る | — | 記録の文字列がイベントに入らない |

## 記録を外すやり直し（`command.py`・`gate/finishing.py`・`gate/release_child.py`・`progress.json`）

満たす決定: 決定 3、受け入れ条件 4

分け方の理由: 設計書の「記録を外すやり直しの条件と手順」の 1〜7 を、`release` に順に並べる。条件の確かめ（手順 4）は `_check` に、退避（手順 6 の後半）は `_move_aside` に分ける。確定済みの送り直し（手順 2）は、作業の排他を取らずに読む。そのため、今の `_replayed_reopen` と同じく別の関数（`replayed_release`）にする。解除の途中かを決める関数（`releasing_of`）は 1 つにする。使うのは `release`、通常の `retry` を断る `finishing._retry_stopped`、結果の次の手を組む `run._failed_report` の 3 か所である。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_add_stage_writes` | `plugins/ndf/src/ndf/progress/command.py` | 変更 | 変えない | `retry` に `--release-child <パス>`・`--stop <番号>`・`--confirm <fingerprint>` を足す。3 つはそろって指定する |
| `_cmd_retry` | `plugins/ndf/src/ndf/progress/gate/finishing.py` | 変更 | 変えない | `--release-child` があれば `release_child.release` へ渡す。`--reason` の検証は今のまま最初に行う |
| `_retry_stopped` | 同上 | 変更 | 変えない | 工程が解除の途中（`releasing_of` が値を返す）なら、`--release-child` の無い `retry` を `invalid` で断り、同じ解除のコマンドを案内する |
| `release` | `plugins/ndf/src/ndf/progress/gate/release_child.py` | 新設 | `release(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]` | 手順 2〜7 を行い、成功なら今の `retry` と同じ形の結果を返す |
| `replayed_release` | 同上 | 新設 | `replayed_release(a: argparse.Namespace, v: run.View) -> Optional[dict[str, Any]]` | 同じ失敗・パス・`fingerprint` の解除のイベントと、それを指す retry のイベント（payload の `released` がその解除のイベントの番号）があれば、確定したときと同じ結果を返す。手順 2（排他の外）と手順 4 の最初（排他の中で読み直したイベント）の 2 回呼ぶ |
| `releasing_of` | 同上 | 新設 | `releasing_of(v: run.View, stage: str) -> Optional[Releasing]` | 工程の最後のイベントが解除のイベントなら、そのイベントの値を返す |
| `_check` | 同上 | 新設 | `_check(a: argparse.Namespace, v: run.View, st: store.Store) -> dict[str, Any]` | 手順 4 の条件をすべて確かめ、指す失敗のイベントの `child_record` を返す。`child_record.reason` は許す値の一覧（`no_seen`・`corrupt`・`remote_store`）にあるときだけ通し、ほかの値（`lease`・`active`・`locked`・`inaccessible`・知らない値）はすべて断る。外れれば `model.Refused` |
| `_move_aside` | 同上 | 新設 | `_move_aside(path: Path, dest: Path) -> None` | `steps/released/` を 0700 で作り、記録を 0600 にして移す |
| `child_released` の行 | `plugins/ndf/contracts/workflow/progress.json` | 新設 | `{"level": "sprint", "kind": "child_released", "actors": ["conductor"], "scope": "row", "from": ["failed"]}` | 工程の状態を変えないイベント（`state` を持たない）として、失敗の工程にだけ書ける |

`Releasing` は `@dataclass(frozen=True)` で、`stop: int`・`path: str`・`fingerprint: str` を持つ。

解除を確定する retry のイベントは、payload に `{"released": <解除のイベント child_released の番号>}` を持つ。`replayed_release` は、この番号で解除のイベントと retry のイベントを結び、確定済みかを決める。`--carry` の retry の payload（`carry`）と欄が重ならないので、同じイベントの種類のまま読み分けられる。`child_released` の行を `reason_required` に入れ、`--reason` の文をイベントの理由に残す。

- `release`
  - 事前条件: `--reason` は空白だけでない（`_cmd_retry` が確かめた）
  - 事後条件: 成功なら、解除のイベントと、それを指す retry のイベントがあり、記録は退避先にある
  - 副作用: 作業の排他（`reopening.work_stopped`）と `steps/.lock` を取る。イベントを追記する。ファイルを移す
- `_move_aside`
  - 副作用: ディレクトリとファイルの権限を変え、`os.replace` で移す（同じファイルシステムの中なので不可分）

退避先の名前は `<ステップ>-<--stop の番号>-<fingerprint>.pid.json` にする（設計書の「入出力のコントラクト」）。工程の状態の保存先は `run.step_dir`（工程・ステップ・世代から決まる）で求め、`--release-child` のパスと突き合わせる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_add_stage_writes` | 3 つの引数の一部だけ | 打ち間違い | 引数の読み取りの後 | `invalid` | 3 つをそろえるよう伝える | 打ち直せる |
| `release` | 作業の排他を取れない | 工程を流す作業が動いている | `reopening.work_stopped` | 今の `retry` と同じく断る（手順 2 の送り直しは先に見る） | 今と同じ文 | 作業の終わりの後に打ち直す |
| `_check` | 工程が `child_record` を持つ失敗でない・`--stop` が直近の失敗でない・`reason` が `no_seen`・`corrupt`・`remote_store` のどれでもない（`lease`・`active`・`locked`・`inaccessible`・知らない値）・パスが違う・`--confirm` が違う | 古い確認・打ち間違い | `_check` | `model.Refused`（`invalid`）。何も消さない | どの条件に外れたか | 正しい値で打ち直す |
| `release` | 記録のバイト列の SHA-256 が `--confirm` と違う | 記録が書き換わった（子が動いている見込み） | 手順 5 | `invalid`。何も消さない | 「記録が確認の後に書き換わった」 | 結果を読み直して確かめ直す |
| `release` | `steps/.lock` を上限の内に取れない | 見張りの書き込みが止まっている | `lease.held` | 何も変えずに止まる | 後で打ち直すよう伝える | 打ち直せる |
| `release` | 記録が既に無く、解除のイベントも無い | 別の処理が消した | 手順 5 | `invalid`。イベントを書かない | 「外す記録が無い」 | `ndf progress next` の判定に任せる |
| `_move_aside` | `OSError` | 権限・保存先の障害 | `os.replace` | 例外を上げる。解除のイベントは書いた後なので、工程は解除の途中のまま | 誤りの文 | 同じコマンドの打ち直しで手順 5 から続く |
| `_retry_stopped` | 解除の途中の工程への通常の `retry`（`--carry` を含む） | 解除のイベントを書いた直後に落ちた | `releasing_of` | `invalid` | 同じ解除のコマンド（パス・`--stop`・`fingerprint`）を案内する | 案内のコマンドで続く |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `release` | 確定済みの送り直し（排他の外の `replayed_release` が値を返す） | 記録にもイベントにも触らず、同じ結果 |
| `release` | 排他を取った後、読み直したイベントで `replayed_release` が値を返す | 同上。手順 4 の「直近の失敗」の確かめに進まない |
| `release` | 記録あり・解除のイベントなし | 解除のイベントを追記 → 移す → retry のイベントを追記 |
| `release` | 記録あり・解除のイベントあり | 移す → retry のイベントを追記 |
| `release` | 記録なし・解除のイベントあり | retry のイベントを追記 |
| `release` | 記録なし・解除のイベントなし | `invalid` |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `release` と工程を流す作業・ほかの `retry` | 工程のイベント | `reopening.work_stopped`（今の `retry` と同じ） | 手順のどこで止まっても、同じコマンドの打ち直しで続きから進む |
| `release` と、同じ保存先のやり直し・見張り | 子の記録 | `steps/.lock` | バイト列の一致を確かめてから移す |
| 同じ `release` の 2 つの打ち込み | イベントと記録 | 作業の排他で 1 つずつ。2 つ目は、排他の中で読み直したイベントの `replayed_release` で成功を返す（手順 2 の確かめの後に 1 つ目が確定しても同じ） | イベントを重ねない |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `release` | 解除のイベントの payload（`stop`・`path`・`fingerprint`・バイト数・退避先・`--reason` の文・経路 `ndf progress retry --release-child`） | 工程のイベント | 記録の中身 |
| `release` | 外したことの要約 | 結果 JSON の説明 | 記録の中身 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `release` | `finishing._cmd_retry`・`carry.retry_failed`・`command.write_stage_event` | `finishing.py`・`carry.py`・`command.py` を読んだ | retry のイベントは `write_stage_event(a, st, "retry", {"released": <解除のイベントの番号>})` で書く。`carry.retry_failed` は payload を None で書くので、そのままは使わない。解除のイベントも同じ `write_stage_event` で書く |
| `replayed_release` | `finishing._replayed_reopen` | `finishing.py` を読んだ | 形を倣う（開き直しの送り直しの判定で、解除には使えない） |
| `releasing_of` | `run_view` のイベントの種類 | `run_view.py` を読んだ | イベントの種類の読み方（`_event_kind`）を使う |
| `_check` | `run.step_dir` | `run.py` を読んだ | 使う（工程の状態の保存先を求める） |
| `_move_aside` | 無し | `grep -rn 'chmod\|0o700' plugins/ndf/src/ndf/progress` | 新設する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `release` | `routes.retry` のコマンドに回答を入れて打つと、記録が退避先（0600）へ移り、解除のイベントに `fingerprint` と回答が残り、中身はイベントに無く、続く `ndf progress next` でステップが打たれる | 解除のイベントの後に止まった状態から打ち直すと、イベントを重ねずに retry まで進む。確定後に同じコマンドを打つと、工程が進んでいても成功を返し何も変えない。同じ記録で失敗が再発した後に前の解除と同じコマンドを打ち直すと、前の成功を返し、新しい失敗の記録は元の場所に残り、イベントも増えない（この 2 つは別のテストで確かめる）。retry のイベントの payload が解除のイベントの番号を持つ。手順 2 の確かめを「未確定」に差し替え、排他を取るまでの間に別の打ち込みを確定させても、2 つ目は成功を返す | 設計書のテスト設計の決定 3 の行（パス・別の工程・`--confirm`・`reason`・バイト列・作業の排他・前の失敗の `--stop`）。`reason` が `active` の失敗を渡すと `invalid` で、イベントも記録も変わらない |
| `_retry_stopped` | 解除の途中でなければ今と同じ | `finish`・`cancel` は解除の途中でも受ける | 解除の途中の通常の `retry` と `--carry` は `invalid` |
| `_add_stage_writes` | 3 つをそろえれば受ける | — | `--reason` が空白だけなら何も消さずに止まる |
| `_move_aside` | 退避先が 0700、ファイルが 0600 | 同じ内容で失敗が再発しても、`--stop` の番号で名前が分かれる | — |

## 期限の方針（`contracts/limits/plan.child-lease.json`）

満たす決定: 決定 2

分け方の理由: 値を 1 か所に置き、プランの親（`steps`）だけが読む。見張りへは起動の引数で渡し、見張りが上限の表を読まないようにする。見張りを標準ライブラリだけで起動するためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| 期限の方針 | `plugins/ndf/contracts/limits/plan.child-lease.json` | 新設 | `{"summary", "seconds": 120, "interval": 30, "stop": 10, "lock": 10, "retries": 10, "read_by": ["ndf.core.plan.steps"]}` | 期限・更新の間隔・止める上限・ロックの待ち・止め終えられないときに全体を探し直す回数の上限を持つ |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| 期限の方針 | 形の検査に落ちる | 欄の書き誤り | `limits.table()` | 実装の中で直す | 無し | 無し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 期限の方針 | `limits.seconds("plan.child-lease")` が 120、`interval` が 30 | 余り（`seconds - interval - stop`）が 20 秒 | — |
