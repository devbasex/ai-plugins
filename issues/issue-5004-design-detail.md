# プランのステップの打ち切り: 上限で打ち切ったら、ステップが起動した worker の claude -p まで止まる: 詳細設計（#5004）

元の設計書: [issue-5004-design.md](./issue-5004-design.md)

NDF のプラン（工程の手順）は、手順の 1 つ 1 つ（ステップ）を子のプロセスで実行し、ステップごとに決めた時間の上限を超えたら打ち切る。これまでは、ステップが起動した worker の `claude -p` が別のセッションで動くため、打ち切りの後も残ることがあった。この詳細設計では、それらも止めるために、どのモジュールにどの関数を足すか、変えるかを決める。

#4806 の設計が足す「見張り」（今の NDF には無い。#4806 の実装で入る）は、ステップのコマンドを自分の下で起動し、そのコマンドが動いている間は子の記録の最後に動いた時刻を 30 秒ごとに更新する NDF のプロセスである。見張りは止めるときにこの設計の `stop_marked` を呼ぶ。引数の `deadline`・`group`・`skip`・`known` は、主に見張りが使う（見張りは期限の内に止め終える必要があり、自分と同じプロセスグループに子孫を持ち、自分と祖先を止める対象から外す）。

## モジュールマップ

```text
plugins/ndf/
├── contracts/domains/
│   └── env.json                    … NDF_STEP_LAUNCH の行を足す（変更）
├── src/ndf/
│   ├── process_group.py            … マーカーで探して止める・上限つきで出力を回収する（変更）
│   └── core/
│       ├── worker.py               … ndf worker run の間だけ SIGTERM を中断として受ける（変更）
│       └── plan/
│           └── steps.py            … マーカーを作って子へ渡し、記録に書き、打ち切りとやり直しの前に止める（変更）
└── tests/
    ├── process_group/test_process_group.py   … マーカーでの停止と回収のテスト（変更）
    ├── core/test_worker_launch.py            … SIGTERM のテスト（変更）
    └── core/plan/test_steps.py               … 打ち切りとやり直しのテスト（変更）
```

依存の向き: `core/plan/steps` → `process_group` → `psutil`・`ndf.contracts.limits`。`core/plan/steps` は子の作成時刻を読むために `psutil` も直接使う（`_created_of`）。`core/worker` は `signal` だけを足し、`process_group` を読まない（停止は今の `adapters/claude._read_answer` の経路を使う）。どれも一方向で、輪は無い。

分け方の理由: マーカーで探して止める処理は `process_group` に置く。組の停止と同じ SIGTERM・猶予・SIGKILL の手順と猶予の値（`_grace`・`_wait_or_kill`）を、すでにこのモジュールが持つためである。#4806 の設計の見張りも、この設計のマーカーを読み、同じ関数を呼ぶ。そのため止め方を 1 か所にまとめる（設計書の決定 1。MVV の Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」）。`psutil` は `plugins/ndf/pyproject.toml` の必須の依存なので、モジュールの先頭で読み込む。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/process_group.py` | 変更 | プロセスの組と、マーカーを持つプロセスを止める | `psutil`・`ndf.contracts.limits` | モジュール、`MarkedStop` | `stop_marked`（新設）、`collect_stderr`（新設）、`grace_seconds`（新設）、`_marked`（新設）、`_marker_of`（新設）、`pick_targets`（新設）、`Marker`（新設）、`MarkedStop`（新設） |
| `plugins/ndf/src/ndf/core/plan/steps.py` | 変更 | ステップを打ち、結果を読む | `process_group`・`psutil`（`_created_of`） | モジュール | `run`（変更）、`ensure_previous_stopped`（変更）、`_launch`（変更: 引数 `launch`）、`_write_pid`（変更: 引数 `launch`・`created`）、`_created_of`（新設） |
| `plugins/ndf/src/ndf/core/worker.py` | 変更 | `ndf worker run` のエントリポイント | `signal` | モジュール | `_cmd_run`（変更）、`_sigterm_exits`（新設） |
| `plugins/ndf/contracts/domains/env.json` | 変更 | 環境変数の表 | — | JSON | `NDF_STEP_LAUNCH` の行（新設） |
| `plugins/ndf/tests/process_group/test_process_group.py` | 変更 | `stop_marked`・`collect_stderr` の単体テスト | `process_group` | テスト | — |
| `plugins/ndf/tests/core/plan/test_steps.py` | 変更 | 打ち切りとやり直しの前の停止のテスト | `steps` | テスト | — |
| `plugins/ndf/tests/core/test_worker_launch.py` | 変更 | SIGTERM のテスト | `core.worker` | テスト | — |

## マーカーでの停止（`process_group.py`）

満たす決定: 決定 1・4、受け入れ条件 1・3・4

分け方の理由: 探す（`_marked`）・1 つのプロセスの環境から値を取り出す（`_marker_of`）・止めて確かめる（`stop_marked`）を分ける。環境を読む場所を `_marker_of` の 1 つに限り、読んだ環境がその関数の外へ出ないことを、1 か所を読めば確かめられるようにするためである。環境にはトークンやキーが入りうるので、設計書の決定 1 が、共通原則の C1「秘密（トークン・キー・認証情報）に触れる」として読む対象と値の扱いを限っている。止めた結果は 3 つの状態（止め終えた・止めきれなかった・確かめられなかった）を持つ型 `MarkedStop` で返す。真偽値だけでは、呼ぶ側が説明に残りの数を載せられないためである（決定 4）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `stop_marked` | `plugins/ndf/src/ndf/process_group.py` | 新設 | `stop_marked(name: str, value: str, since: float, *, grace_key: str = STOP_TREE, skip: Collection[int] = (), deadline: Optional[float] = None, group: Optional[int] = None, known: Collection[Ident] = ()) -> MarkedStop` | 環境変数 `name` が `value` のプロセスと、`group` を渡されたときはそのプロセスの組（pgid）の成員を探し、SIGTERM・猶予・SIGKILL・探し直しで止め、結果を返す。探し直しは最初の探しの後に最大 3 回で、探しは合わせて 4 回までである。`deadline`（`time.monotonic()` の絶対の値）を渡されたら、探し（一覧の取得と環境の読み取りを含む）と猶予の待ちをその時刻で打ち切る。`known` は前の呼び出しで止める対象と確かめたプロセスで、この呼び出しでも初めから対象に数える |
| `_marked` | 同上 | 新設 | `_marked(name: str, value: str, since: float, skip: Collection[int], known: Collection[Ident], group: Optional[int]) -> tuple[list[psutil.Process], int]` | 同じ uid で `create_time() >= since` のプロセスのうち、マーカーが `value` のもの・組が `group` の成員（環境は読まない）・`known` に一致して残るものと、環境を読めなかったものの数を返す |
| `_marker_of` | 同上 | 新設 | `_marker_of(proc: psutil.Process, name: str) -> Marker` | プロセスの環境を読み、`name` の値だけを返して環境を捨てる。読めなかった理由も返す |
| `collect_stderr` | 同上 | 新設 | `collect_stderr(proc: subprocess.Popen, *, grace_key: str = STOP_TREE) -> str` | 止めた後の子の出力を猶予の秒を上限に回収し、標準エラーを返す。上限を超えたらパイプを閉じ、それまでの分を返す |
| `pick_targets` | 同上 | 新設 | `pick_targets(group_members: Iterable[int], marked: Iterable[int], known_alive: Iterable[int], skip: Collection[int]) -> list[int]` | 組の成員・マーカーのプロセス・`known_alive` の和から `skip` を除き、重なりを 1 回にした止める pid を返す純粋な関数。`stop_marked` は探しのたびにこの関数で対象を選ぶ。`stop_marked` は、`_marked` が照らし合わせた結果を使い、いま存在するプロセスのうち pid と作成時刻が `known` の `Ident` と一致したものの pid だけを `known_alive` に渡す。前の呼び出しの `known` の pid をそのまま渡さない。同じ pid が別のプロセスに使い回されていると、無関係なプロセスにシグナルを送るためである |
| `grace_seconds` | 同上 | 新設 | `grace_seconds(grace_key: str = STOP_TREE) -> float` | 猶予の秒を返す（`_grace` の 1 つ目の値。ほかのモジュールが上限の表を直に読まずに済むようにする） |

`Marker` は `@dataclass(frozen=True)` で、`kind: str` と `value: Optional[str]` を持つ。`kind` は次の 4 つのどれかで、`value` は `found` のときだけ持つ。

| `kind` | 意味 | `_marked` での数え方 |
| --- | --- | --- |
| `found` | 環境を読め、マーカーがある | 値が一致すれば止める対象 |
| `absent` | 環境を読め、マーカーが無い | 数えない |
| `denied` | 環境を読めない（`AccessDenied`） | 前の探しでマーカーを確かめたプロセス（`known`）なら残りに数える。初めて見るプロセスなら `unreadable` に数え、止めない |
| `gone` | プロセスが終わった（`NoSuchProcess`・`ZombieProcess`） | 数えない。`known` のプロセスなら止まったとみなす |

`None` 1 つで返さず種類を分けるのは、`denied` と `gone` で呼ぶ側の数え方が逆になるためである。止める対象と分かっている子孫が読めなくなったとき（`known` かつ `denied`）を止まったと数えると、子孫が残っていても止め終えたと判断し、記録を消して次の実行を始めてしまう。

`Ident` は `tuple[int, float]` で、プロセスの pid と作成時刻（`create_time()`）の組である。pid が使い回されても、作成時刻が違えば別のプロセスと分かる。

`MarkedStop` は `@dataclass(frozen=True)` で、次の欄を持つ。

| 欄 | 意味 |
| --- | --- |
| `done: bool` | 止め終えた |
| `left: int` | 最後の探しで残ったプロセスの数 |
| `unreadable: int` | 環境を読めず（`AccessDenied`）、止めなかった同じ利用者のプロセスの数。前の探しでマーカーを確かめたプロセス（`known`）は含めず、初めて見たときに読めなかったプロセスだけを数える |
| `stopped: tuple[int, ...]` | シグナルを送った pid |
| `unconfirmed: bool` | 一覧を取れずに確かめられなかった。または、`deadline` までに止め終えたと確かめられなかった |
| `known: tuple[Ident, ...]` | 止める対象と確かめ、まだ終わったと確かめていないプロセス。呼ぶ側は次の呼び出しの `known` に渡す |

- `stop_marked`
  - 事前条件: `since` は子の記録の `created`（子のプロセスを OS が作った時刻）。`skip` は止めない pid（#4806 の見張りが自分と祖先を渡す。#5004 の呼び出しでは空）
  - 事後条件: `done` が真なら、最後の探しで、マーカーを持つプロセス・`group` の成員（`skip` を除く）・`known` のプロセスがどれも 0 で、一覧の取得も失敗していない。`done` が偽なら `left` か `unconfirmed` のどちらかが立つ
  - 副作用: 同じ uid で `since` 以後に作られたプロセスの環境を読む（値は判定の後に捨てる）。シグナルを送る。ログへ `stopped` の pid と数を出す
- `collect_stderr`
  - 事前条件: `proc` は止める手順を済ませた子
  - 事後条件: `proc` の標準出力と標準エラーのパイプは閉じている
  - 副作用: パイプを閉じる

止めた結果を 3 つに分ける規則は設計書の決定 4 にある。`AccessDenied` を返したプロセスは、止める対象と確かめたもの（`known`）なら残りに数え、初めて見るものなら `unreadable` に数えて止めない（上の `Marker` の表）。

`known` は、1 つの呼び出しの中の探し直しと、呼び出しをまたいだ呼び直しの両方で引き継ぐ。

- 呼び出しの中では、マーカーを確かめたプロセスと組の成員を `Ident` で `known` に足していく
- 返すときは、終わったと確かめていない `known` を `MarkedStop.known` に入れる。#4806 の見張りは、30 秒後の呼び直しにこの値を渡す
- `known` のプロセスは、`NoSuchProcess` を返すか、同じ pid の作成時刻が違う（別のプロセスに使い回された）と分かるまで、残りに数える。環境を読めなくても、組を移っても数える

組の成員は、環境を読まずに組の番号（`os.getpgid(pid)`）で選ぶ。子が環境を初期化してマーカーを失っても、同じ組にいる間は止める対象に入る。`group` を渡すのは #4806 の見張りで、見張り自身の組の番号を渡す。見張り自身と祖先は `skip` で外す。#5004 の呼び出し（組を先に `stop_group` で止める）では `group` を None にし、マーカーだけを探す。

`deadline` は、#4806 の設計の見張りが、止め始めてから `stop`（10 秒）の内に止め終えるために渡す。プロセスの一覧の取得にかかる時間も、この期限に含める。

- 探しのスレッドは、プロセスの中で同時に 1 本までにする。前の呼び出しの探しのスレッドが期限を過ぎて残っている間は、新しいスレッドを起動せず、探さずに `done=False`・`unconfirmed=True` で返す。#4806 の見張りが 30 秒ごとに呼び直しても、戻らない一覧の取得の数だけスレッドが増えることは無い。残ったスレッドが戻れば、次の呼び出しから再び探す
- 探し（`_marked`。一覧の取得と環境の読み取り）は、デーモンのスレッドで行い、呼ぶ側は期限の残りだけ待つ（`threading.Event.wait`）。期限までに戻らなければ、その探しの結果を待たずに `done=False`・`unconfirmed=True` で返す。同期の一覧の取得や環境の読み取りが戻らなくても、期限を越えて待たないためである。残ったスレッドは結果を捨てる
- 探しの前に期限を過ぎていれば、探さずに同じく返す
- 猶予の待ち（`_wait_or_kill`）は、猶予と期限の残りの短い方で打ち切る。残りが猶予より短くても SIGKILL は送る
- 探し直しの回数の上限（3 回）は、`deadline` を渡したときも変えない。期限は回数より先に効く
- `deadline` が None（#5004 の打ち切りとやり直しの前の停止）なら、スレッドを使わずに探し、回数の上限（3 回）だけで終わる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_marker_of` | `psutil.AccessDenied` | ほかの利用者のプロセス・読めない環境 | `proc.environ()` | `denied` を返す。呼ぶ側が、`known` なら残りに、初めてなら読めなかった数に入れる | 無し | 無し |
| `_marker_of` | `psutil.NoSuchProcess`・`ZombieProcess` | 探す間に終わった | `proc.environ()` | `gone` を返し、数えない | 無し | 無し |
| `stop_marked` | `deadline` までに止め終えたと確かめられない | 一覧の取得が遅い・止まらないプロセス | 探しと猶予の前の期限の確かめ | `done=False`・`unconfirmed=True` で返す。残りが分かっていれば `left` も持つ | 呼ぶ側（見張り）が `stop_unconfirmed` を知らせる | 見張りが新しい期限で呼び直す |
| `_marked` | 一覧の取得の例外（`psutil.Error`・`OSError`） | `/proc` を読めない | `psutil.process_iter` | 呼び出し元へ返す（例外をそのまま上げる） | 無し | `stop_marked` が `unconfirmed` にする |
| `stop_marked` | 3 回の探し直しの後も残る | 権限の無いプロセスへ変わった・止まらないプロセス | 最後の `_marked` | `done=False`・`left=<数>` で返す | 呼ぶ側（`steps`）が説明に数を載せる | 記録を残し、次のやり直しで再び止めにいける |
| `stop_marked` | 一覧を取れない | `_marked` の例外 | `stop_marked` | `done=False`・`unconfirmed=True` で返す | 同上 | 同上 |
| `stop_marked` | シグナルの送信で `NoSuchProcess` | 送る前に終わった | `proc.send_signal` | 止めたと数えて続ける | 無し | 無し |
| `collect_stderr` | `subprocess.TimeoutExpired` | 別のセッションの子孫が出力のパイプを開いたまま | `proc.communicate(timeout=…)` | パイプを閉じ、例外が持つ途中までの標準エラー（バイト列）を `errors="replace"` で文字にして返す | 無し | 無し |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `stop_marked` | 止めた pid の並びと数・残った数・読めなかった数 | ログ（止めた: info、残った・確かめられなかった: warning） | 環境の中身・マーカーの値・プロセスのコマンドライン |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `stop_marked` | `process_group._wait_or_kill`・`stop_detached_group` | `process_group.py` を読んだ | 猶予の待ちは `_wait_or_kill` を使う。`stop_detached_group` は組へ送るので、組の外の子孫には使えない |
| `_marked` | `psutil.process_iter(["uids", "create_time"])` | 設計書の LIB1 | 使う。途中で消えたプロセスを飛ばす |
| `_marker_of` | `core/route/lint.py` の `psutil` の使い方 | `grep -rn 'environ()' plugins/ndf/src` | 環境を読む既存の関数は無い。新設する |
| `collect_stderr` | `subprocess.Popen.communicate(timeout=…)` | 標準ライブラリの文書 | 使う。途中の出力は `TimeoutExpired.stderr` から取る |
| `grace_seconds` | `process_group._grace` | `process_group.py` を読んだ | `_grace` の 1 つ目の値を返すだけにする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `stop_marked` | 一覧の差し替えに同じマーカーのプロセスが 2 つあると、両方に SIGTERM が届き、`done` が真 | 1 回目の停止の後に新しいマーカーのプロセスが現れると、それにも送る。4 回目の探しでも残れば `done` が偽で `left` が数を持つ。時計と一覧を差し替え、一覧の取得ごとに 4 秒進めて `deadline` を 10 秒後にすると、3 回目の探しの前に `unconfirmed` で返り、猶予の待ちは期限の残りで打ち切られる。一覧の取得の差し替えが戻らないまま（止めた `Event` を待つ）、待ちの関数の差し替えが期限切れを返すと、`unconfirmed` で返る（本物の時間は待たない）。そのスレッドが残ったまま 2 回目を呼ぶと、一覧の取得の差し替えは呼ばれず（スレッドは増えず）`unconfirmed` で返る。`group` を渡すと、マーカーの無い同じ組の成員にも SIGTERM が届き、成員が残れば `done` が偽 | 2 回目の探しで `known` のプロセスが `AccessDenied` なら残りに数え、`done` が偽。`known` のプロセスが `NoSuchProcess` なら止まったと数える。前の呼び出しの `MarkedStop.known` を渡した新しい呼び出しの最初の探しで、そのプロセスが `AccessDenied` なら `unreadable` でなく残りに数え、`done` が偽。同じ pid で作成時刻が違えば数えない。一覧の取得が例外なら `unconfirmed` |
| `_marked` | 同じマーカーだけを返す | `create_time == since` のプロセスは対象に入り、`since` より前のものは環境も読まれない（`environ` の差し替えが呼ばれない） | 別の uid は読まない。マーカーの無いプロセス・別の値は返さない |
| `_marker_of` | 値を `found` で返す | 名前が無ければ `absent` | `AccessDenied` で `denied`、`NoSuchProcess` で `gone`。秘密に見える値を環境に入れても、ログ・例外の文に出ない |
| `collect_stderr` | 上限の内に終われば標準エラーを返す | — | `communicate` の差し替えが `TimeoutExpired` を上げると、パイプを閉じて途中の分を返す |
| `grace_seconds` | 上限の表の `seconds` を返す | — | — |
| `pick_targets` | 組の成員とマーカーのプロセスの和から `skip` を除く | 重なる pid は 1 回。`known_alive` だけに残る pid も入る | `skip` の pid は和に入っていても返さない |
| `stop_marked`（pid の使い回し） | — | 前の呼び出しの `known` にある pid を、作成時刻の違う別のプロセス（マーカーも無く組も違う）に差し替えて呼び直すと、そのプロセスにはシグナルが送られず（`send_signal` の差し替えが呼ばれない）、残りにも数えない | `known` の pid をそのまま対象に入れるように壊すと落ちる |

## ステップの起動と停止（`core/plan/steps.py`）

満たす決定: 決定 1・2・4、受け入れ条件 1・3・4・5

分け方の理由: マーカーの値は `run` が作り、`_launch`（子の環境へ渡す）と `_write_pid`（記録に書く）へ引数で渡す。1 回の起動の値を 1 か所で作り、2 か所が同じ値を使うためである。`_launch` と `_write_pid` は内部の関数で、呼ぶのは `run` だけなので、引数を足しても外の約束は変わらない。子の作成時刻を読む処理は `_created_of` に分ける。読めないときの既定（子の記録の `started` で代えない）を 1 か所で決めるためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `run` | `plugins/ndf/src/ndf/core/plan/steps.py` | 変更 | 変えない（`(ctx: StepContext, step: Step) -> dict[str, Any]`） | マーカーを作って起動し、打ち切りでは組の停止 → マーカーでの停止 → 上限つきの回収の順に進める |
| `ensure_previous_stopped` | 同上 | 変更 | 変えない（`(state_dir: Path, step_id: str) -> Optional[int]`） | 同じホストの記録に `launch` があれば、組の生死によらずマーカーで止める。止めきれなければ `StepRefused` |
| `_launch` | 同上 | 変更 | `_launch(ctx: StepContext, step: Step, launch: str) -> subprocess.Popen` | 子の環境に `NDF_STEP_LAUNCH=<launch>` を足して起動する。`ctx.env` が空でも環境を組んで渡す |
| `_write_pid` | 同上 | 変更 | `_write_pid(state_dir: Path, step_id: str, pid: int, launch: str, created: Optional[float]) -> Path` | 子の記録に `launch` と `created` を足して書く |
| `_created_of` | 同上 | 新設 | `_created_of(pid: int) -> Optional[float]` | `psutil.Process(pid).create_time()` を返す。読めなければ None |

マーカーの名前は定数 `LAUNCH_ENV = "NDF_STEP_LAUNCH"`、値は `uuid.uuid4().hex`（32 文字の 16 進数）で作る。

- `run`
  - 事後条件: 打ち切りで `stop_marked` が `done` を返したときだけ子の記録を消す。`done` でなければ記録を残し、説明に「（子孫 N 個を止められなかった）」を足す
  - 副作用: 子の起動・シグナル・子の記録の書き込みと削除・ステップのログの追記
- `ensure_previous_stopped`
  - 事後条件: `None` か止めた pid を返したときは、記録は消えている。`StepRefused` のときは記録が残る
  - 副作用: シグナルを送る。記録を消す

`created` が None の記録（作成時刻を読めなかった起動）は、マーカーでの停止を `since=0` で行う。`started` で代えないのは、`started` が `Popen` から戻った後の時刻で、子がそれより前に子孫を起動しうるためである（設計書の「入出力のコントラクト」）。`since=0` は読む環境の数を増やすが、止める対象を広げない（値の一致で選ぶため）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `run` | 打ち切りのマーカーでの停止が `done` でない | 止めきれない子孫 | `stop_marked` の返り | 記録を残し `interrupted` で返す | 説明「N 秒で打ち切った（子孫 M 個を止められなかった）」 | 次のやり直しの前に `ensure_previous_stopped` が再び止めにいく |
| `ensure_previous_stopped` | マーカーでの停止が `done` でない | 同上 | `stop_marked` の返り | `StepRefused` を上げ、記録を残す | `refused`「ステップ <ステップ> の前の子の子孫（N 個）を止められない」 | 利用者か conductor がプロセスを止めてから `retry` |
| `_created_of` | `psutil.NoSuchProcess`・`AccessDenied` | 子がすぐ終わった・読めない | `psutil.Process` | None を返す | 無し | 記録の `created` が null になる |
| `_launch` | `OSError` | 起動できない | `subprocess.Popen` | 今と同じく `precondition` で返す | 今と同じ | 今と同じ |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `ensure_previous_stopped` | 記録が無い・壊れている | 今と同じく None |
| `ensure_previous_stopped` | 別のホスト | この設計の実装では、今と同じく `StepRefused` を上げる（変えない）。後から実装する #4806 の設計が、この分岐を記録の判定に置き換える |
| `ensure_previous_stopped` | 同じホスト・`launch` が無い | 今と同じく組の生死で決める |
| `ensure_previous_stopped` | 同じホスト・`launch` が有る | 組が生きていれば組を止め、続けて組の生死によらず `stop_marked`。`done` なら記録を消して止めた pid（組が終わっていれば None）、でなければ `StepRefused` |
| `run` | 上限の前に終わった | 今と同じ。`stop_marked` を呼ばない |
| `run` | 上限を超えた | `stop_group` → `stop_marked` → `collect_stderr` の順 |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_write_pid` | `launch`・`created` | 子の記録 | 環境の中身 |
| `run` | 止められなかった子孫の数 | 結果 JSON の説明 | pid の一覧（数だけにする。ログには `stop_marked` が pid を出す） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_created_of` | `core/route/lint.py` の `leader_start` | `grep -rn 'create_time' plugins/ndf/src` | 使えない。`leader_start` は Linux で clock tick の文字列を返し、`psutil.Process.create_time()`（epoch 秒）と比べられない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `run` | 上限を超えると、子の環境の差し替えにマーカーが渡り、`stop_group` → `stop_marked` → `collect_stderr` の順に呼ばれて `interrupted` | `collect_stderr` が途中の分を返しても `interrupted` | `stop_marked` が `done=False` なら記録が残り、説明に数が載る |
| `run` | 上限の前に終わると、今と同じ結果を返し、`stop_marked` を呼ばない | — | — |
| `ensure_previous_stopped` | 記録に `launch` があり組が終わっていても、`stop_marked` が呼ばれてから次の子が起動する | `launch` の無い記録は今と同じ | `stop_marked` が `done=False`・`unconfirmed=True` のどちらでも `refused` |
| `_write_pid` | 記録に `launch` と `created` が載る | `created` が None でも書ける | — |

## ndf worker run の SIGTERM（`core/worker.py`）

満たす決定: 決定 3、受け入れ条件 2

分け方の理由: ハンドラーを置く・外すを `_sigterm_exits` の文脈マネージャーに分け、`_cmd_run` の `_deliver` の呼び出しだけを囲む。`ndf worker` のほかのサブコマンドと、テストで `_cmd_run` を呼ぶ側のハンドラーを変えないためである。ハンドラーは `SystemExit(143)` を上げるだけにする。止める処理は、今の `adapters/claude._read_answer` の `except BaseException` の枝に任せる（決定 3）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_sigterm_exits` | `plugins/ndf/src/ndf/core/worker.py` | 新設 | `_sigterm_exits() -> Iterator[None]`（`@contextmanager`） | 入るときに SIGTERM のハンドラーを「`SystemExit(128 + SIGTERM)` を上げる」に替え、出るときに元へ戻す |
| `_cmd_run` | 同上 | 変更 | 変えない（`(a: argparse.Namespace) -> int`） | `_deliver` の呼び出しを `_sigterm_exits` で囲む |

- `_sigterm_exits`
  - 事前条件: 主のスレッドから呼ぶ（`signal.signal` は主のスレッドでだけ置ける）
  - 事後条件: 出た後は元のハンドラーに戻っている（例外で出たときも戻す）
  - 副作用: プロセスのシグナルのハンドラーを変える

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_sigterm_exits` | SIGTERM を受けた | プランの打ち切り・手での停止 | ハンドラー | `SystemExit(143)` を上げ、`_read_answer` が `claude -p` の組を止めて回収してから伝わる | 結果 JSON を出さず終了コード 143 | 親（プラン）が `interrupted` にする |
| `_sigterm_exits` | `ValueError` | 主のスレッドの外から呼ばれた | `signal.signal` | ハンドラーを置かずに続ける（今と同じ振る舞い） | 無し | 無し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_sigterm_exits` | 中でハンドラーを直に呼ぶと `SystemExit(143)` が上がり、出た後は元のハンドラー | 例外で出ても元に戻る | 主のスレッドの外では置かない |
| `_cmd_run` | `claude` の起動を偽物にし、待ちの中でハンドラーを呼ぶと、`_read_answer` の停止の差し替えが呼ばれてから 143 で終わる | — | ハンドラーを置かないと、`_read_answer` の停止の差し替えが呼ばれずにプロセスが終わる |

## 環境変数の表（`contracts/domains/env.json`）

満たす決定: 決定 1、受け入れ条件 4

分け方の理由: 設計書の「入出力のコントラクト」のとおり、`NDF_STEP_ID` と同じ形の行を足す。関数は持たない。行の欄は次のとおりである。

| 欄 | 値 |
| --- | --- |
| `area` | `records` |
| `set_by` | `ndf` |
| `type` | `string` |
| `secret` | 偽 |
| `child` | `drop` |
| `key` | `step-launch` |

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `NDF_STEP_LAUNCH` の行 | `plugins/ndf/contracts/domains/env.json` | 新設 | — | 中継（`ndf relay`）が起動する対話のセッションへ渡さないこと（`child` が `drop`）と、値の意味を表に残す。渡さないのは、中継が起動するセッションがステップの起動とは別の作業だからである |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `NDF_STEP_LAUNCH` の行 | 表の形の検査に落ちる | 欄の書き誤り | 表の読み込みのテスト | 実装の中で直す | 無し | 無し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `NDF_STEP_LAUNCH` の行 | 表の全行を読む今のテストが新しい行も読み、中継の子の環境から外す（テストのファイルは変えない） | — | — |
