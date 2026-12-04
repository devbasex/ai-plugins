# #5215 の詳細設計: 打った時点の使用率で一覧と最初のセグメントを選ぶ

設計文書 [issue-5215-design.md](./issue-5215-design.md) の構成要素と構造を、ファイルと関数の粒度へ下ろした文書である。最初のセグメントは、`ndf relay run` が最初に起動する claude のセッションを指す。

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
plugins/ndf/
├── contracts/limits/relay.usage-fresh-wait.json   *
└── src/ndf/domains/relay/
    ├── accounts.py          （Fresh・fetch_fresh・fetch_fresh_all・fresh_rows を足す）
    ├── account_registry.py  （list_rows・_oauth_rows が Fresh を受ける）
    ├── account_decide.py    （Pool.unknown・_start）
    ├── cli_account.py       （_acc_list）
    ├── launch_inputs.py     （Inputs.excluded が取得の結果の行を受ける）
    ├── launch_target.py     （Choice.rows・Choice.later）
    ├── wrapper_fetch.py     （Fetcher の保留・_queue_fetch の入れ直し）
    └── wrapper_launch.py    （_initial・_launch_target）
```

依存の向き: `cli_account` と `wrapper_launch` が `accounts` を呼ぶ。`accounts` は `account_registry`・`account_decide`（`Usage` の型）を読む。`account_registry.list_rows` は `accounts` を import せず、呼び出し元が渡す関数から `Fresh` を受ける（今の `usages` の渡し方と同じ）。`account_decide` は今どおりファイルと時計を読まない。循環は無い。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/contracts/limits/relay.usage-fresh-wait.json` | 新設 | ほかのプロセスの取得の排他を待つ上限（5 秒） | — | — | — |
| `plugins/ndf/src/ndf/domains/relay/accounts.py` | 変更 | 打った時点の使用率を取る | `claude_usage`・`limits`・`account_registry` | `accounts` | `Fresh`・`FreshRunner`・`fetch_fresh`・`fetch_fresh_all`・`fresh_rows`・`fresh_deadline`（新設）、`FetchGate`・`_fetch_locked`・`fetch_usage`（変更） |
| `plugins/ndf/src/ndf/domains/relay/account_registry.py` | 変更 | 一覧の OAuth の行に取れた時刻と理由を出す | — | `account_registry` | `list_rows`・`_oauth_rows`（変更） |
| `plugins/ndf/src/ndf/domains/relay/account_decide.py` | 変更 | `start` の並びで取れなかった名前を最後に置く | — | `account_decide` | `Pool`・`_start`（変更） |
| `plugins/ndf/src/ndf/domains/relay/cli_account.py` | 変更 | 一覧の前に取る | `accounts` | `cli_account` | `_acc_list`（変更） |
| `plugins/ndf/src/ndf/domains/relay/launch_target.py` | 変更 | 起動の要求 `Choice` に、取得の結果の行と後で並びを作る関数を持たせる | `account_decide` | `Choice` | `Choice`（変更） |
| `plugins/ndf/src/ndf/domains/relay/wrapper_launch.py` | 変更 | 最初のセグメントの前に取り、起動の直前の確かめに取得の結果を渡す | `accounts` | `Launching`（今のクラス） | `_initial`・`_launch_target`（変更） |
| `plugins/ndf/src/ndf/domains/relay/launch_inputs.py` | 変更 | 上限の判定に、渡された取得の結果の行を使う | — | `Inputs` | `excluded`（変更） |
| `plugins/ndf/src/ndf/domains/relay/wrapper_fetch.py` | 変更 | 排他を取れなかった取り直しを保留し、次の見回りで入れ直す | `accounts` | `Fetcher`（今のクラス） | `Fetcher`・`FetchSteps._queue_fetch`（変更） |

## 打った時点の使用率の取得

満たす決定: 決定 1・決定 2・決定 3・決定 6・決定 7・決定 8、受け入れ条件 1・2・3・7・8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Fresh` | `plugins/ndf/src/ndf/domains/relay/accounts.py` | 新設 | `class Fresh(NamedTuple): fetched_at: float \| None; error: str \| None; row: account_decide.Usage \| None = None; relogin: bool = False` | 1 件の結果。`fetched_at` と `error` はどちらか片方だけが None でない。`row` は `fetched_at` と同じ記録の読み取りから、`usage_rows` の 1 件分と同じ規則で作った使用率の行。窓があれば窓の行、窓の値が `null` でも `spend_limit_reached` が真なら上限の行（`limited=True`・使用率は None）、どちらも無ければ None（取れたが使用率の行が無い）。窓のキーそのものが無い応答は、今の `parse_usage` のとおり `shape` の失敗になる（解析は変えない）。`relogin` は、取得の後に排他の中で読み直した同じ世代の登録が `needs_relogin` か |
| `fetch_fresh` | 同上 | 新設 | `fetch_fresh(target: FetchTarget, since: float, deadline: float, gate: FetchGate, options: FetchOptions = FetchOptions()) -> Fresh` | `fetch_lock(store, name, min(limits.seconds("relay.usage-fresh-wait"), deadline - monotonic()))` を自分で取り、排他の中で取得の記録を 1 回読む。`fetched_at` が `since` 以後なら、その読み取りの時刻と行を返す。`at` が `since` 以後で `error` があれば、その符号を返す。どちらでもなければ `_fetch_locked(_Fetch(target, gate, options), force=True)` を呼び、成功なら排他の中で記録を 1 回読み直して時刻と行を返す。失敗のときは、排他の中で登録を 1 回読み直し、同じ世代で `needs_relogin` が立っていれば `relogin=True` にする（取得の途中で更新が拒まれ、再ログインが要るようになった場合を同じ一覧に出すため）。`since` と `deadline` は引数で受け、`fetch_usage` には渡さない（`fetch_usage` を呼ばない） |
| `fetch_fresh_all` | 同上 | 新設 | `fetch_fresh_all(store: Path, generations: Mapping[str, str], since: float, deadline: float, options: FetchOptions = FetchOptions(), runner: FreshRunner = FreshRunner()) -> dict[str, Fresh]` | `generations` が空なら、スレッドを作らずに空の辞書を返す。そうでなければ、`FetchGate(admit_until=deadline, refresh_until=deadline - limits.seconds("relay.oauth-refresh"), monotonic=runner.monotonic)` を作り、名前ごとの `fetch_fresh` をすべて `runner.start` で起動してから、`runner.take` で `deadline`（単調時計）まで結果を受ける。締切までに返らなかった名前は `Fresh(None, "timeout")` にする |
| `FreshRunner` | 同上 | 新設 | `class FreshRunner(NamedTuple): start: Callable[[Callable[[], None]], None] = _daemon; take: Callable[[queue.SimpleQueue, float], Optional[tuple[str, Fresh]]] = _take; monotonic: Callable[[], float] = time.monotonic` | スレッドの起動（既定は `threading.Thread(daemon=True).start`）・結果の受け取り（既定は残り秒数を上限にした `SimpleQueue.get`。時間切れで None）・時計。テストはこの 3 つを差し替え、本物の時間を待たない |
| `FetchGate`（期限）・`admit`・`wait_started` | 同上 | 変更（引数とメソッドを足す） | `FetchGate(admit_until: float \| None = None, refresh_until: float \| None = None, monotonic: Callable[[], float] = time.monotonic)`・`admit() -> bool`・`wait_started() -> None` | `admit` は、閉じておらず `monotonic() < admit_until`（None なら期限なし）なら許可して「許可したが GET をまだ始めていない」数を 1 増やし、真を返す。`start_get` はこの数を 1 減らし、期限によらず（閉じていなければ）GET を許す。取得が GET を始めずに終わったときも 1 減らす。`begin_refresh` は、予約するその場で `monotonic() < refresh_until` を確かめ、過ぎていれば偽。`wait_started` は、許可して GET をまだ始めていない数と予約した更新の数がどちらも 0 になるまで待つ（送信中の GET は待たない）。今の `close` と、期限を渡さない使い方（ラッパー）は変えない |
| `_fetch_locked` | 同上 | 変更 | 変えない | `_credentials` の後、最初に `at` を書く（`_mark`）直前に `f.gate.admit()` を呼び、偽なら `at` を書かずに `None` を返す。許可された取得は、GET を送るか、送らずに終わるまで進む。それ以外は今のまま |
| `fetch_usage` | 同上 | 変更 | `fetch_usage(target, now, force, gate, options=FetchOptions(), since: float \| None = None) -> Union[claude_usage.Usage, LockBusy, None]` | 排他は今どおり待たない（0 秒）。`force` が真で排他を取れなければ、`None` ではなく定数 `LOCK_BUSY` を返す。`force` が真で `since` があり、排他の中で読んだ記録の `fetched_at` が `since` 以後なら、GET を打たずに `None` を返す。`force` が偽なら今のまま |
| `Fetcher` | `plugins/ndf/src/ndf/domains/relay/wrapper_fetch.py` | 変更 | `put(target, now, force=False)` は変えない | `force` の仕事の結果が `LOCK_BUSY` なら、結果のキューへ渡さず `held`（名前 → 対象と頼んだ時刻）に保留し、次の仕事へ進む。`force` の仕事には頼んだ時刻を `since` として渡す |
| `FetchSteps._queue_fetch` | 同上 | 変更 | 変えない | 見回りの周回の初めに、`held` の取り直しを頼んだ時刻のまま `force` で入れ直す（`held` から外す）。排他が空くまで、周回ごとに繰り返す |
| `fresh_rows` | 同上 | 新設 | `fresh_rows(fresh: Mapping[str, Fresh]) -> tuple[list[account_decide.Usage], frozenset[str]]` | 取れた名前の `Fresh.row` を名前の順に集めた行と、取れなかった名前の集まり（`Pool.unknown` に渡すもの）の組を返す。記録を読み直さない |
| `fresh_deadline` | 同上 | 新設 | `fresh_deadline(start: float) -> float` | 単調時計の値 `start` に `relay.usage-http` と `relay.usage-fresh-wait` の和を足した締切 |

- `fetch_fresh`
  - 事前条件: `target` は登録済みの OAuth のアカウント
  - 事後条件: 取れたときは、返りの `fetched_at` と `row` が排他の中の同じ記録の読み取りから作られ、`fetched_at` は `since` 以上、`error` は None。取れなかったときは `fetched_at` と `row` が None で、`error` は `claude_usage.Usage.error` の符号、`busy`（待ち切れない）、`stale`（排他の中の処理が `None` を返した）、`since` 以後のほかのプロセスの失敗の符号のどれか。`busy` と `stale` は `None` から見分けるのではなく、`fetch_lock` の返り（偽なら `busy`）と `_fetch_locked` の返り（`None` なら `stale`）で別の場所で決まる
  - 副作用: 使用率の API の GET（多くても 2 回）・トークンの更新・記録の書き込み（今の `fetch_usage` と同じ）
- `fetch_fresh_all`
  - 事後条件: 返りのキーは `generations` のキーと同じ。1 件の例外はその名前の `Fresh(None, "error")` にし、ほかの名前の結果を捨てない。送信中の GET の終わりは待たない。締切の後に待つのは、許可した取得が GET を始めるか終わるまでと、`refresh_until` までに予約したトークンの更新の POST と保存だけである
  - 手順: 期限を持つ `FetchGate` を 1 つ作ってすべての取得で共有する。すべての名前の取得を `runner.start` で起動してから、`runner.take` で `deadline` まで結果を受ける。期限の判定はゲートの `admit`・`begin_refresh` がその場で時計を見て行うので、結果を待つループが途中の時刻で何かを呼ぶ必要は無い。`deadline` に達したら `gate.wait_started()` を呼んでから返る。`gate.close()` は呼ばない（送信中の GET と、更新の後の保存のための登録の排他の取り直しまで待つため）。今の宣言値では、`admit_until` は開始から 15 秒、`refresh_until` は開始から 12 秒である
  - 副作用: 名前ごとに `daemon` のスレッドを 1 本立て、結果を `queue.SimpleQueue` で受ける。締切の後に残ったスレッドは、新しい取得の許可と更新を得られず、コマンドの終わりで打ち切られる。打ち切られうるのは送信中の GET だけで、`at` を書いて GET を送らない取得と、保存の前のトークンの更新は残らない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `fetch_fresh` | 排他を待ち切れない | 長い取得・登録のコマンドが排他を持つ | `fetch_lock` の返り | 呼び出し元へ返す（`busy`） | 一覧の行の `error`・起動の 1 行 | 再実行できる |
| `fetch_fresh` | 排他の中の処理が `None` | 登録の排他を取れない・記録を書けない・トークンの更新の後に送らない | `_fetch_locked` の返り | 呼び出し元へ返す（`stale`） | 同上 | 再実行できる |
| `fetch_fresh` | API の失敗 | 429・401・通信・形 | `Usage.error` | 呼び出し元へ返す（その符号） | 同上 | 再実行できる。記録の窓は前の値のまま（今と同じ） |
| `fetch_fresh_all` | 1 件の例外 | 想定外の誤り | スレッドの中の `except` | 既定値で続ける（`error`） | 同上 | 再実行できる |
| `fetch_fresh_all` | 締切までに返らない | 登録の排他の待ち・トークンの更新・遅い応答 | `deadline` と単調時計 | 呼び出し元へ返す（`timeout`） | 同上 | 再実行できる。拒まれた取得は `at` を書かないので、見回りの次の取得の時刻は変わらない |
| `fetch_fresh_all` | 締切の時点でトークンの更新が進んでいる | `refresh_until` までに始まった更新の POST か保存が遅い（保存がほかのプロセスと登録の排他を取り合った） | `gate.wait_started` | 保存まで待つ（新しいトークンを失わないため） | 一覧の終わりがその分だけ遅れる。上限は `claude-accounts.lock` | 再実行できる |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `fetch_fresh` | 排他を取れない | `Fresh(None, "busy")` |
| `fetch_fresh` | 排他を取れ、記録の `fetched_at >= since` | `Fresh(記録の fetched_at, None, 同じ読み取りの行)`（GET を打たない） |
| `fetch_fresh` | 排他を取れ、記録の `fetched_at` が古く、`at >= since` で `error` がある | `Fresh(None, 記録の error)`（GET を打たない。ほかのプロセスの失敗を共有する） |
| `fetch_fresh` | 排他を取れ、記録が古い（`fetched_at` が無いか `since` より前で、`at` が `since` より前か `error` が無い）、`_fetch_locked(force=True)` が成功 | 排他の中で読み直した記録で `Fresh(fetched_at, None, 行)` |
| `fetch_fresh` | 同上で失敗 | `Fresh(None, <符号>)` |
| `fetch_fresh` | 同上で `None` | `Fresh(None, "stale")` |

- 排他は `fetch_fresh` が `fetch_lock` を 1 回だけ取り、その中で記録の判定と `_fetch_locked` の呼び出しを行う（`fetch_usage` を通ると排他を 2 回取ることになるため通らない）
- 計算量の注意: スレッドの数はアカウントの数で、登録の上限の内に収まる。0 件ならスレッドを作らない
- 記録の 1 回の読み取りから時刻と行を作るので、排他を解いた後にほかのプロセスが記録を置き換えても、同じアカウントの時刻と数値が別の取得を指すことは無い

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `relay.usage-fresh-wait` | 設定値 | `plugins/ndf/contracts/limits/relay.usage-fresh-wait.json`（`seconds`・`read_by: ndf.domains.relay.accounts`） | 5 |
| `busy`・`stale`・`timeout` | 定数 | `accounts.py` の `FRESH_BUSY`・`FRESH_STALE`・`FRESH_TIMEOUT` | — |
| 締切 | 計算値 | `fresh_deadline`（`relay.usage-http` + `relay.usage-fresh-wait`） | 15 秒 |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 一覧・最初のセグメント・ラッパーの見回り・上限の後の取り直し・登録のコマンド | 名前ごとの取得の記録とトークン | 今の `fetch_lock`（名前ごと、`flock`）。待つのは一覧と最初のセグメントだけである。上限の後の取り直しは待たずに `LOCK_BUSY` を返し、ラッパーの取得のスレッドが保留して次の周回で入れ直す。見回りは今どおり待たない | 記録の置き換えは 1 つの書き手。中断しても記録は前の形のまま。一覧と最初のセグメントの取得は、送信を許可されたときだけ `at` を書くので、許可された取得だけが見回りの間隔の試みとして数えられる（設計の決定 7） |
| 同じアカウントの取得を待った複数の一覧・起動 | 名前ごとの取得の記録 | 同上 | 先に排他を持った取得が `since` 以後に成功・失敗していれば、後の呼び出しはその結果を共有し、GET を打たない（設計の決定 1・決定 8） |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `fetch_fresh` | 今と同じ記録（`at`・`fetched_at`・`error`・窓） | 使用率の記録 | トークン（C1・C2） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `fetch_fresh` | `fetch_usage`・`fetch_lock`・`fetched_at`・`_fetch_locked`・`usage_rows` の 1 件分の読み方 | `git grep -n "def fetch_usage\|def fetch_lock\|def fetched_at\|def _fetch_locked\|def usage_rows"` | `fetch_lock`・`_fetch_locked` を使う。記録の読み取りは、`usage_rows` の 1 件分の処理を切り出した関数で 1 回読み、時刻と行を同じ読み取りから作る（`fetched_at` と `usage_rows` を別々に呼ばない）。`fetch_usage` は排他を待たずに取るので使わない |
| `fetch_fresh_all` | `wrapper_fetch.Fetcher`（1 本のスレッドで順に取る） | 読んだ | 使えない（順に取り、間隔の判定を通す） |
| `fresh_rows` | `usage_rows` | 読んだ | 使わない（記録を読み直すと、`Fresh` の時刻と別の取得の値を読みうる）。`Fresh.row` を集めるだけにする |
| `Fresh` | `claude_usage.Usage` | 読んだ | 使えない（窓を持たず、`busy`・`stale` を表せない） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `fetch_fresh` | 古い記録で GET を 1 回打ち、時刻と行を返す。窓の値が `null` で `spend_limit_reached` が真の応答で上限の行を返す。更新が拒まれた失敗で `relogin=True` を返す | 記録の時刻が `since` と等しい・ほかのスレッドが排他の中で書き終えた・ほかのスレッドが `since` 以後に 429 を書き終えた（GET を打たずに `http-429`） | 待ち切れないと `busy`・本体の `None` で `stale`・429 で `http-429`・待ちの上限が締切までの残りに縮む |
| `fetch_fresh_all` | 差し替えた `runner.start` が、どの取得も走らせる前に 4 件の起動をすべて受け取る（実時間の待ちは使わない） | 0 件でスレッドを作らずに空 | 1 件の例外でほかが残る・差し替えた時計と `runner.take` で締切を過ぎると残りが `timeout`・始まった偽の更新の保存を待ってから返る・`refresh_until` の後は更新を始めない |
| `FetchGate` | 期限を渡さないと今どおり（`admit` は閉じるまで真） | 今の宣言値で、開始の直後の `begin_refresh` が真・開始から 12 秒の直前は真・12 秒を過ぎると偽（差し替えた時計で、予約の時点の時刻だけで決まる）・`admit_until` の直前に `admit` した取得の `start_get` は期限の後でも真 | `wait_started` は送信中の GET を待たず、許可して GET 前の取得と予約した更新だけを待つ |
| `_fetch_locked` | 許可されれば今どおり | `admit` を拒まれると `at` を書かずに `None`・`admit` の直後に期限を過ぎても GET を送り、`at` を書いて GET を拒まれる順にならない | — |
| `Fetcher`・`_queue_fetch` | `force` の取得が `LOCK_BUSY` を返すと保留し、同じ周回のほかのアカウントの取得を先に行う | 排他が空いた周回で入れ直し、頼んだ時刻以後の成功が記録にあると GET を打たない | 排他が空くまで保留が残り、失われない |
| `fetch_usage` | `force` で排他を取れると今どおり取り直す | `force` で排他を取れないと待たずに `LOCK_BUSY`・`since` 以後の成功が記録にあると GET を打たずに `None` | `force` でなければ今どおり `None` |
| `fresh_rows` | 取れた名前の `row` だけが残る | 取れた名前が 0 件 | — |

## 一覧の行

満たす決定: 決定 5、受け入れ条件 1・2・3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `list_rows` | `plugins/ndf/src/ndf/domains/relay/account_registry.py` | 変更 | `list_rows(store, environ, pinned, usages: UsagesOf) -> tuple[list[dict], list[str]]`（`UsagesOf` を `Callable[[Mapping[str, str]], tuple[list[Any], Mapping[str, Fresh]]]` へ変える。2 つ目は名前ごとの `Fresh`） | 使用率の行と名前ごとの `Fresh` を受けて行を作る |
| `_oauth_rows` | 同上 | 変更 | 同上の `usages` を受ける | 行に `fetched_at`（ISO 8601、UTC）・`error` を足し、取れなかった行の数値を `null` にする。`state` は今の `_state` の順を保つ。取得の前に読んだ登録の `needs_relogin` か、取得の後の `Fresh.relogin` が真なら、取れたかによらず「再登録が要る」。それ以外で取れなかった行は「使用率を取れなかった（<符号>）」。取れて `Fresh.row` があれば今どおり「上限」か「使える」、取れて `Fresh.row` が None なら今どおり「残量不明」（`fetched_at` は出す） |
| `_acc_list` | `plugins/ndf/src/ndf/domains/relay/cli_account.py` | 変更 | 変えない | 関数に入った時点の時計の値を `since`、単調時計の値から `fresh_deadline` で締切にし、`fetch_fresh_all` を打つ。`usages` には「`fresh_rows` の 1 つ目（取れた行）と `fetch_fresh_all` の結果（名前ごとの `Fresh`）の組」を返す関数を渡す。OAuth のアカウントが 0 件でも、この関数は今どおり呼ばれ、空の行と空の `Fresh` を返す |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_acc_list` | 取れなかった行がある | 上の表 | `Fresh.error` | 既定値で続ける | 行の `error`。終了コード 0 | 再実行できる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_oauth_rows` | 取れた行に `fetched_at`・窓の値が `null` の上限の行が「上限」 | 壊れた登録の行は今のまま・再ログインが要る登録で取れなかった行の `state` が「再登録が要る」で `error` に符号・取得の途中で `Fresh.relogin` が真になった行も「再登録が要る」・取れて使用率の行が無い行は `fetched_at` があり `state` が「残量不明」 | 取れなかった行の数値が `null` |
| `_acc_list` | 転送の呼ばれた回数がアカウントの数 | 2 回続けて打つ・OAuth が 0 件で従量の接続と API キーの行が出る | 429 の行と取れた行が混ざっても 0 |

## 最初のセグメントの選択

満たす決定: 決定 4・決定 9、受け入れ条件 4・5・6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Pool` | `plugins/ndf/src/ndf/domains/relay/account_decide.py` | 変更 | `class Pool(NamedTuple): candidates; fallbacks = (); explicit = (); unknown: frozenset[str] = frozenset()` | 取れなかった名前を持つ |
| `_start` | 同上 | 変更 | 変えない | `unknown` の名前を、取れて上限でない名前のすべての後へ置く。候補のすべてが `unknown` なら、明示の名前（`NDF_CLAUDE_ACCOUNT`、`ndf relay account use` で保存した指定の順）のうち候補にあるものを先頭にし、無ければ `keep`（Claude Code の既定のログイン） |
| `Choice` | `plugins/ndf/src/ndf/domains/relay/launch_target.py` | 変更 | `class Choice(NamedTuple): names; fallback = None; fixed = False; last = False; rows: Optional[tuple[account_decide.Usage, ...]] = None; later: Optional[Callable[[], "Choice"]] = None` | `rows` は、`names` の上限を判定するための今回の取得の結果の行（None は今どおり記録で判定する）。`later` は、`names` が尽きたときに次の並びを作る関数で、呼ぶと `names` と `rows` を持つ `Choice` を返す（None は無し）。即時の選択では `rows` を、遅延の選択では `later` を持つ |
| `_initial` | `plugins/ndf/src/ndf/domains/relay/wrapper_launch.py` | 変更 | 変えない | `NDF_CLAUDE_ACCOUNT` が使える従量の接続なら、取得をせずにそれだけを先に試す `Choice(names=(<従量の接続>,), later=<OAuth の並びを作る関数>)` を返す。そうでなければすぐに OAuth の並びを作り、`Choice(names=<並び>, rows=<取得の結果の行>)` を返す。OAuth の並びを作るときは、その時点の時計の値を `since`、単調時計から締切を決めて `fetch_fresh_all` を打ち、`fresh_rows` の行と `unknown` で `choose("start", …)` を呼ぶ。取れなかった名前があれば画面に 1 行出す。OAuth のアカウントが 0 件なら取得も 1 行も出さない |
| `_launch_target` | 同上 | 変更 | 変えない | 名前ごとに `inputs.excluded(name, rows=req.choice.rows)` で外すかを決める。`req.choice.names` を試し終えて起動できず、`req.choice.later` があれば、それを呼んで得た `Choice` の `names` を、その `rows` で続けて試す |
| `Inputs.excluded` | `plugins/ndf/src/ndf/domains/relay/launch_inputs.py` | 変更 | `excluded(name: str, rows: Sequence[account_decide.Usage] \| None = None) -> Optional[str]` | `rows` が渡されたら、上限（`limited`）の判定を記録ではなくその行で行う。`rows` に無い名前（取れなかった名前）は上限として外さない。登録と起動の可否の判定は今のまま |

- `_initial`
  - 事前条件: `self._inputs(now, True)` の候補（`inputs.candidates()`）から取る名前を決める（起動できない名前は取らない）
  - 副作用: 使用率の API（`fetch_fresh_all`。従量の接続で起動できたときは呼ばない）・画面の 1 行（`self._say`）・ラッパーのログの `account_choice` の行に `unknown` を足す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_initial` | 一部が取れない | 上の表 | `Fresh.error` | 既定値で続ける（最後に回す） | `ndf-relay: 使用率を取れなかった: <名前>（<符号>）、…。取れたアカウントを先に選ぶ` | — |
| `_initial` | すべて取れない | 同上 | 同上 | 既定値で続ける（明示か既定のログイン） | `ndf-relay: どのアカウントの使用率も取れなかった。<名前か既定のログイン> で起動する` | — |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_start` | 取れた候補があり、上限でない | 今の並び（閾値の内側 → 外側。同じ側では明示 → 余裕の大きい順）の後ろに `unknown` を続ける（`unknown` の中は明示 → 名前の順）。上限の行は今どおり並びに入れない |
| `_start` | 取れた候補がすべて上限で、`unknown` がある | `unknown` だけの並び（明示を先、残りは名前の順） |
| `_start` | 候補のすべてが `unknown` | 明示の名前のうち候補にあるもの → 無ければ `keep`（既定のログイン） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_start` | `unknown` が取れた名前の後に並ぶ | 明示の名前が `unknown` | すべて `unknown` で明示あり・明示なし |
| `_initial` | 記録では使えるが API で上限の名前を選ばない | 取れなかった名前が 1 件・`NDF_CLAUDE_ACCOUNT` と保存した指定が違う名前（`NDF_CLAUDE_ACCOUNT` が先）・OAuth が 0 件で 1 行を出さない・`NDF_CLAUDE_ACCOUNT` が従量の接続なら転送を呼ばない | すべて取れない |
| `_launch_target` | 取れなかった明示の名前を、前回の記録が上限でも外さずに試す | 従量の接続で起動できず `later` が返した名前へ進み、その `rows` で上限を判定する | 登録に無い名前は今どおり外す |
| `Choice` | `rows`・`later` を省くと今の形と同じに振る舞う | — | — |
| `Inputs.excluded` | `rows` の上限の行を外す | `rows` に無い名前は外さない | `rows` が None なら今どおり記録で判定する |
