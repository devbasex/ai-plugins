# #5215 の詳細設計: 打った時点の使用率で一覧と最初のセグメントを選ぶ

設計文書 [issue-5215-design.md](./issue-5215-design.md) の構成要素と構造を、ファイルと関数の粒度へ下ろした文書である。セグメントは、1 回の `ndf relay run` の中でラッパーが順に起動する claude のセッションの 1 つ分を指す。最初のセグメントは、`ndf relay run` が最初に起動する claude のセッションを指す。

## 用語

この文書は設計書の語をそのまま使う。読み違えやすい語を次に挙げる。

| 用語 | 意味 |
| --- | --- |
| セグメント | 1 回の `ndf relay run` の中で、ラッパーが順に起動する claude のセッションの 1 つ分。アカウントの切り替えや次のセッションへの切り替えのたびに、次のセグメントが始まる |
| 最初のセグメント | `ndf relay run` が最初に起動する claude のセッション。この文書の「最初のセグメントの選択」は、そのセッションをどのアカウントで起動するかを選ぶことを指す |

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
plugins/ndf/
├── contracts/limits/relay.usage-fresh-wait.json   *
├── contracts/limits/relay.usage-busy-retry.json   *
├── contracts/domains/ndf-files.json               （relay-usage-fetch の keys に failed_at）
└── src/ndf/
    ├── adapters/http.py      （RequestOptions.on_start・on_send）
    ├── adapters/claude_usage.py （get_usage が on_start・on_send を渡す）
    └── domains/relay/
        ├── account_fresh.py     * （Fresh・FreshRunner・fetch_fresh・fetch_fresh_all・fresh_rows・fresh_deadline・busy などの符号）
        ├── accounts.py          （Busy・LOCK_BUSY・HELD_PENDING を足し、ゲートと取得の本体を変える）
        ├── account_registry.py  （list_rows・_oauth_rows が Fresh を受ける）
        ├── account_decide.py    （Pool.unknown・_start）
        ├── cli.py               （_run）
        ├── cli_account.py       （_acc_list）
        ├── launch_inputs.py     （Inputs.excluded が取得の結果の行を受ける）
        ├── launch_target.py     （Choice.rows）
        ├── wrapper_fetch.py     （Fetcher の保留の受け渡し・_drain_fetch の保留・_queue_fetch の入れ直し）
        └── wrapper_launch.py    （_initial・_launch_target・_fallback）
```

依存の向き: この設計では、`cli_account`（一覧の前に取るため）と `wrapper_launch` が `account_fresh` を呼ぶようにする。`account_fresh` は `accounts`（排他・ゲート・取得の本体）・`account_registry`・`account_decide`（`Usage` の型）を読む。`accounts` は `account_fresh` を import しない。`account_registry.list_rows` は `account_fresh` を import せず、呼び出し元が渡す関数から `Fresh` を受ける（今の `usages` の渡し方と同じ）。`account_decide` は今どおりファイルと時計を読まない。循環は無い。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/contracts/limits/relay.usage-fresh-wait.json` | 新設 | ほかのプロセスの取得の排他を待つ上限（5 秒） | — | — | — |
| `plugins/ndf/contracts/limits/relay.usage-busy-retry.json` | 新設 | 排他を取れずに保留した取り直しを、次に試すまでの間隔（5 秒） | — | — | — |
| `plugins/ndf/src/ndf/domains/relay/account_fresh.py` | 新設 | 打った時点の使用率を並行して取り、名前ごとの結果を返す | `accounts`・`limits`・`account_registry`・`account_decide` | `account_fresh` | `Fresh`・`FreshRunner`・`fetch_fresh`・`fetch_fresh_all`・`fresh_rows`・`fresh_deadline`・`FRESH_BUSY`・`FRESH_STALE`・`FRESH_TIMEOUT`（定義は「打った時点の使用率の取得」の関数の仕様と「内部のデータと定数」） |
| `plugins/ndf/src/ndf/domains/relay/accounts.py` | 変更 | 取得の排他・期限のあるゲート・取得の本体を、打った時点の取得から使えるようにする | `claude_usage`・`limits`・`account_registry` | `accounts` | `Busy`・`LockBusy`（定数 `LOCK_BUSY`）・`HeldPending`（定数 `HELD_PENDING`）（新設。定義は「内部のデータと定数」）、`FetchGate`・`_fetch_locked`・`_credentials`・`_refresh_check`・`_ready`・`_refresh`・`_refresh_begin`・`_send`・`_mark`・`write_fetch`・`fetch_usage`（変更） |
| `plugins/ndf/src/ndf/adapters/http.py` | 変更 | 送るかの判定と、ヘッダーを書き終えた後の記録を分ける | — | `RequestOptions` | `RequestOptions.on_start`・`RequestOptions.on_send`（新設）・`request_json`（変更） |
| `plugins/ndf/src/ndf/adapters/claude_usage.py` | 変更 | 使用率の GET に送る直前の判定と送った後の記録を、更新の POST に送る直前の判定を渡す | `http` | `claude_usage` | `get_usage`・`refresh_oauth`（変更） |
| `plugins/ndf/contracts/domains/ndf-files.json` | 変更 | 取得の記録の `keys` に `failed_at` を足す | — | — | — |
| `plugins/ndf/src/ndf/domains/relay/account_registry.py` | 変更 | 一覧の OAuth の行に取れた時刻と理由を出す | — | `account_registry` | `list_rows`・`_oauth_rows`（変更） |
| `plugins/ndf/src/ndf/domains/relay/account_decide.py` | 変更 | `start` の並びで取れなかった名前を最後に置く | — | `account_decide` | `Pool`・`_start`（変更） |
| `plugins/ndf/src/ndf/domains/relay/cli_account.py` | 変更 | 一覧の前に取る | `account_fresh` | `cli_account` | `_acc_list`（変更） |
| `plugins/ndf/src/ndf/domains/relay/launch_target.py` | 変更 | 起動の要求 `Choice` に、取得の結果の行を持たせる | `account_decide` | `Choice` | `Choice`（変更） |
| `plugins/ndf/src/ndf/domains/relay/wrapper_launch.py` | 変更 | 最初のセグメントの前に取り、起動の直前の確かめに取得の結果を渡す | `account_fresh` | `Launching`（今のクラス） | `_initial`・`_launch_target`・`_fallback`（変更） |
| `plugins/ndf/src/ndf/domains/relay/launch_inputs.py` | 変更 | 上限の判定に、渡された取得の結果の行を使う | — | `Inputs` | `excluded`（変更） |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | 変更 | 対話の端末で、最初のセグメントの使用率の取得が返るまで割り込みの信号を残す | `wrapper` | `relay.cli` | `_run`（変更） |
| `plugins/ndf/src/ndf/domains/relay/wrapper_fetch.py` | 変更 | 排他を取れなかった取り直しを保留し、間隔を置いて見回りで入れ直す | `accounts` | `Fetcher`（今のクラス） | `Fetcher`・`FetchSteps._drain_fetch`・`FetchSteps._queue_fetch`（変更） |

## 打った時点の使用率の取得

満たす決定: 決定 1・決定 2・決定 3・決定 6・決定 7・決定 8、受け入れ条件 1・2・3・7・8・9

この節の「保留」は 2 つを指す。1 つは保留した資格情報で、トークンの更新で得た新しい資格情報を認証ファイルへ書けずに残したものである（`apply_pending` が書き戻す）。もう 1 つは保留した取り直しで、ラッパーが排他を取れずに後で入れ直す取り直しである（`Fetcher` と `_drain_fetch` の保留の一覧）。見回りは、ラッパーが一定の間隔で使用率を取り直す処理を指す。従量の接続は、利用上限の無い、使った分だけ費用が掛かる claude の接続で、Bedrock などの提供元へ保存した設定か環境変数でつなぐもの（一覧の種類 `metered`）を指す。登録した API キー（種類 `api_key`）とは別に扱う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Fresh` | `plugins/ndf/src/ndf/domains/relay/account_fresh.py` | 新設 | `class Fresh(NamedTuple): fetched_at: float \| None; error: str \| None; row: account_decide.Usage \| None = None; relogin: bool = False` | 1 件の結果。`fetched_at` と `error` はどちらか片方だけが None でない。`row` は `fetched_at` と同じ記録の読み取りから、`usage_rows` の 1 件分と同じ規則で作った使用率の行。窓があれば窓の行、窓の値が `null` でも `spend_limit_reached` が真なら上限の行（`limited=True`・使用率は None）、どちらも無ければ None（取れたが使用率の行が無い）。窓のキーそのものが無い応答は、今の `parse_usage` のとおり `shape` の失敗になる（解析は変えない）。`relogin` は取れなかった結果だけが持つ印で、`fetch_fresh_all` が返る直前に読み直した登録が、取得に渡した世代のまま `needs_relogin` を立てているか |
| `fetch_fresh` | `plugins/ndf/src/ndf/domains/relay/account_fresh.py` | 新設 | `fetch_fresh(target: FetchTarget, since: float, deadline: float, gate: FetchGate, options: FetchOptions = FetchOptions()) -> Fresh` | `fetch_lock(store, name, min(limits.seconds("relay.usage-fresh-wait"), deadline - monotonic()))` を自分で取り、排他の中で取得の記録を 1 回読む。`fetched_at` が `since` 以後なら、その読み取りの時刻と行を返す。`failed_at` が `since` 以後で `error` があれば、その符号を返す。どちらでもなければ `_fetch_locked(_Fetch(target, gate, options), force=True)` を呼び、成功なら排他の中で記録を 1 回読み直して時刻と行を返す。`relogin` は付けない（取れなかったすべての経路の分を `fetch_fresh_all` が 1 か所で付ける）。`since` と `deadline` は引数で受け、`fetch_usage` には渡さない（`fetch_usage` を呼ばない） |
| `fetch_fresh_all` | `plugins/ndf/src/ndf/domains/relay/account_fresh.py` | 新設 | `fetch_fresh_all(store: Path, generations: Mapping[str, str], since: float, deadline: float, options: FetchOptions = FetchOptions(), runner: FreshRunner = FreshRunner()) -> dict[str, Fresh]` | `generations` が空なら、スレッドを作らずに空の辞書を返す。そうでなければ、`FetchGate(get_until=deadline, refresh_until=deadline - limits.seconds("relay.oauth-refresh"), monotonic=runner.monotonic)` を作り、名前ごとの `fetch_fresh` をすべて `runner.start` で起動してから、`runner.take` で `deadline`（単調時計）まで結果を受ける。締切までに返らなかった名前は `Fresh(None, "timeout")` にする。返る直前に、取れなかった名前（`timeout`・`busy`・`stale`・ほかのプロセスの失敗の共有を含む）ごとに登録を 1 回読み（`account_registry.load`。排他は取らない）、`generations` と同じ世代で `needs_relogin` が立っていれば `relogin=True` にする。読み直しが `AccountError` か `OSError` で失敗した名前は、`relogin` を偽のまま、その名前の結果（`error`）を変えずに返す。失敗はその名前に閉じ、ほかの名前の結果と、一覧の終了コード 0 は変わらない。締切の後に読むのは `wait_started` の後なので、締切までに POST を送った更新を認可サーバーが拒んで立てた印も読める |
| `FreshRunner` | `plugins/ndf/src/ndf/domains/relay/account_fresh.py` | 新設 | `class FreshRunner(NamedTuple): start: Callable[[Callable[[], None]], None] = _daemon; take: Callable[[queue.SimpleQueue, float], Optional[tuple[str, Fresh, float]]] = _next_result; monotonic: Callable[[], float] = time.monotonic` | スレッドの起動（既定は `threading.Thread(daemon=True).start`）・結果の受け取り・時計。`take` は 2 つ目の引数に締切までの残り秒数を受け、`(名前, Fresh, 結果を公開した時点の単調時計の値)` を 1 つ返す。残り秒数が正なら、その秒数を上限に `SimpleQueue.get` で待つ。0 以下なら待たずに `get_nowait` でキューに残っている結果を読む。どちらもキューが空なら None を返す。締切で判定する時点は、結果を公開した時点の 1 つだけである。取得が返った時点でも、受け手がキューを読んだ時点でもない。取得のスレッドは、`fetch_fresh` が返った後に結果を渡す口（`_Outbox.publish`）の排他を取り、その中で単調時計を読んでからキューへ入れる。この時計の値が 3 つ目の値（公開した時点）で、`fetch_fresh_all` はこの値が締切より前の結果だけを採る。受け手は締切で同じ排他の中で受け付けを閉じ（`_Outbox.close`）、閉じる前に公開された結果を待たずに読み切る。そのため、締切より前に公開した結果は、スレッドの実行順によらず必ず読める。閉じた後の結果は公開せずに捨てる。排他の中で行うのは時計の読み取りと `SimpleQueue.put` だけで、どちらも待つ処理を含まないので、受け手が閉じるときの排他の待ちは公開 1 回分で終わる。テストはこの 3 つを差し替え、本物の時間を待たない |
| `FetchGate`（期限）・`start_get`・`may_get`・`begin_refresh`・`begin_write`・`end_write`・`halt`・`lock_wait`・`bounded`・`wait_started` | `plugins/ndf/src/ndf/domains/relay/accounts.py` | 変更（引数とメソッドを足す） | `FetchGate(get_until: float \| None = None, refresh_until: float \| None = None, monotonic: Callable[[], float] = time.monotonic)`・`start_get() -> bool`・`begin_refresh() -> bool`・`begin_write() -> bool`・`end_write() -> None`・`halt() -> None`・`lock_wait(refresh: bool) -> float \| None`・`bounded: bool`（プロパティ）・`wait_started() -> None` | 期限の判定は、GET と更新を始めるその場で単調時計を見て行う。取得ごとの「許可した数」は持たない。`start_get` は、閉じておらず、`get_until` が None か `monotonic() < get_until` のときだけ GET を許す。1 回の取得の最初の GET でも、401 の後の打ち直しでも、更新を保存した直後の GET でも、呼ぶたびに同じ判定をする。数えるのは今の `close` が待つ送信中の GET の数だけで、`end_get` で必ず戻す。`begin_refresh` は、閉じておらず `monotonic() < refresh_until`（None なら期限なし）のときだけ更新を予約する。`lock_wait` は、期限が無ければ None（今どおり `claude-accounts.lock` の秒数を待つ）、期限があれば `refresh` が偽なら `get_until`、真なら `refresh_until` までの残りの秒数（0 未満は 0）を返す。`may_get() -> bool` は `start_get` と同じ判定（閉じていない・`get_until` の前）を、送信中の GET の数を変えずに返す。`begin_write` は、POST のヘッダーを書き始める直前と、保留した資格情報の書き戻しを始める直前と、予約の後に期限切れのリフレッシュトークンを見つけて `needs_relogin` を書く直前に呼ぶ。ゲートの `threading.Condition` の中で、閉じておらず `monotonic() < refresh_until`（None なら期限なし）かを判定し、真なら同じ排他の中で「保存まで待つ書き込み」の数を 1 つ増やして真を返す。判定と登録の間に `halt` が割り込むことは無い。偽なら何も数えない（拒まれた更新は呼び手が `end_refresh` で予約を放す）。`end_write` は保存か書き戻しが終わったとき（成功でも失敗でも）に数を 1 つ減らす。`halt` は、`get_until` と `refresh_until` を今の時刻に縮め（期限の無いゲートでは 2 つとも今の時刻を入れる）、送信中の GET も予約も書き込みも待たずに返る。`bounded` は期限を 1 つでも持つか。`wait_started` は、「保存まで待つ書き込み」の数が 0 になるまで待つ。予約（`begin_refresh`）だけで POST をまだ始めていない更新、送信中の GET、まだ更新を予約していない取得（登録の排他を待っているものを含む）は待たない。今の `close` と、期限を渡さない使い方（ラッパー）は変えない |
| `_fetch_locked` | `plugins/ndf/src/ndf/domains/relay/accounts.py` | 変更 | 変えない | `f.gate.bounded` が真なら、`_credentials` の後の最初の `_mark`（`at` を書く）を行わない。`_credentials` が理由の符号（`reregistered` を除く）を返したときだけ、`_mark(f.path, error=<符号>)` を書く（`at` は書かず、`failed_at` は `_mark` が書く）。`reregistered` のときは、今どおり記録を書かない。このとき `at` を書くのは、`_send` が `get_usage` へ渡す `on_send` の `_mark` だけになる。`bounded` が偽（ラッパー）なら今のまま |
| `_send` | `plugins/ndf/src/ndf/domains/relay/accounts.py` | 変更 | 変えない | `f.gate.bounded` が偽（ラッパー）なら今のまま（送信前処理の中で `start_get`・`_live`・`_mark(at)`）。真なら、送信前処理を 3 つに分ける（設計の決定 7 の表）。`before_send` は接続の前に呼ばれ、`gate.may_get()` と `_live` の判定だけを持ち、副作用を持たない。`on_start` は時点 3（GET のヘッダーを書き始める直前）で呼ばれ、`start_get` が許せば `started` に残して（`end_get` で戻す）None、許さなければ `stopped` を返す。`on_send` は時点 4（GET のヘッダーを書き終えた後）で呼ばれ、`_mark` で `at` と `error=None`（`failed_at` も None になる）を書く。`_mark` は記録を 1 回だけ読み、その読み取りから新しい中身を作って置き換える（書き戻しのための読み取りはしない）。`_mark` が書けなくても、もう送ったので止めない |
| `_mark` | `plugins/ndf/src/ndf/domains/relay/accounts.py` | 変更 | 引数 `now: float` を足す（呼び手が `f.clock()` で得た今の時刻を渡す） | `changes` に `error` があれば、`failed_at` を一緒に書く（`error` が符号なら渡された `now`、None なら None） |
| `write_fetch` | `plugins/ndf/src/ndf/domains/relay/accounts.py` | 変更 | 変えない | 成功の記録で、`error` に加えて `failed_at` も None にする |
| `_ready` | `plugins/ndf/src/ndf/domains/relay/accounts.py` | 変更 | `_ready(f: _Fetch) -> Union[account_dir.Local, str, HeldPending]` | `f.gate.bounded` が真で、`local.ids` に保留した資格情報のファイルがあるときは、`apply_pending` の前に `f.gate.begin_write()` を呼ぶ。偽を返したら、書き戻さずに定数 `HELD_PENDING`（型 `HeldPending`。理由の符号の文字列とも `Local` とも区別できる値）を返す。真を返したら、書き戻しの後に（成功でも失敗でも）`end_write` を呼ぶ。保留が無い・`bounded` が偽なら今のまま |
| `_credentials`・`_refresh_check`（`HELD_PENDING` の扱い） | `plugins/ndf/src/ndf/domains/relay/accounts.py` | 変更 | 変えない | どちらも `_ready` の返りを、文字列の分岐より前に `HELD_PENDING` かで分ける。`_credentials` は `None` を返す（`_fetch_locked` は記録を書かずに `None`、`fetch_fresh` は `stale`）。`_refresh_check` は `(REFRESH_HALTED, None)` を返し、`_refresh` は POST を送らず、認証ファイルも保留も書かずに予約と更新の排他を放す。どちらも GET・POST・認証状態の書き込みを行わない。さらに `_refresh_check` は、`f.gate.bounded` が真のとき、予約の後に `refreshTokenExpiresAt` の期限切れを見つけて `_revoked`（`needs_relogin` の書き込み）へ進む前に `f.gate.begin_write()` を呼ぶ。`begin_write()` が偽なら書かずに `(REFRESH_HALTED, None)` を返し、`begin_write()` が真なら書いた後に（成功でも失敗でも）`end_write` を呼ぶ。また、`f.gate.begin_refresh()` が偽のとき（今は `skipped`）も、`bounded` が真なら `(REFRESH_HALTED, None)` を返す。`bounded` が偽（ラッパー）なら今のまま |
| `request_json` | `plugins/ndf/src/ndf/adapters/http.py` | 変更 | 変えない（`RequestOptions` に `on_start: Callable[[], str \| None] \| None = None` と `on_send: Callable[[], None] \| None = None` を足す） | どちらかがあれば、要求の `extensions["trace"]` に関数を渡す。その関数は、イベントが `http11.send_request_headers.started` か `http2.send_request_headers.started` で、`info["request"].method` が `b"CONNECT"` でない（httpcore 1.0.9 の `method` は `bytes` なので `bytes` で比べる）ときに `on_start` を呼び、文字列が返れば例外 `_NotSent` で送信を止めて `(-1, None)` を返す。通したときは、その要求を通したことを覚える。続く同じ名前の `.complete` のイベント（`info` に要求は無い）で、覚えていれば `on_send` を呼ぶ。`.failed` では呼ばない。httpcore はプロキシのトンネルの `CONNECT` の要求にも同じ `extensions` を渡すので（2026-12-04 に手元の httpcore の `_sync/http_proxy.py` で確かめた）、メソッドで除く。httpx の要求のフックでは今どおり `before_send` だけを呼ぶ。プロキシの設定が使えない経路は接続せずに失敗で終わる（GET を送らない）ので、今どおり `before_send` だけを呼ぶ。2 つを渡さない呼び手（GitHub の呼び出しなど）は今のまま |
| `get_usage` | `plugins/ndf/src/ndf/adapters/claude_usage.py` | 変更 | `get_usage(access_token, now, timeout, before_send=None, transport=None, on_start=None, on_send=None)` | `on_start` も `before_send` と同じく包み、返った理由を同じ `held` の配列に入れてから `request_json` へ返す。`on_send` はそのまま `RequestOptions` へ渡す。`request_json` が `-1` を返したら `held[0]` を理由にして `(-1, Usage(error=<理由>))` にする。接続の前に `before_send` が拒んだ経路でも、接続の後に `on_start` が拒んだ経路でも `held` に理由があるので、`IndexError` にならない。`_send` の `on_start` が返す `stopped` は、`before_send` の `stopped` と同じく `_fetch_locked` が `None` に変え、`fetch_fresh` が `stale` にする |
| `_credentials`・`_refresh_begin` | `plugins/ndf/src/ndf/domains/relay/accounts.py` | 変更 | 変えない | 登録の排他（`account_registry.locked`）を `wait=f.gate.lock_wait(False)`（`_credentials`）・`wait=f.gate.lock_wait(True)`（`_refresh_begin`）で取る。期限の無いゲートでは None なので今のまま。待ち切れないときの扱いも今のまま（`_credentials` は `None`、`_refresh_begin` は `skipped`）。更新の後の保存（`_refresh_end`）と結果の書き込み（`_settle`）の登録の排他は、今どおり上限まで待つ |
| `_refresh` | `plugins/ndf/src/ndf/domains/relay/accounts.py` | 変更 | 変えない | `claude_usage.refresh_oauth` に、`begin_write` の真偽値を `request_json` の `on_start` の約束（止めるなら理由の文字列、通すなら None）に変える関数 `on_start=lambda: None if f.gate.begin_write() else "skipped"` を渡す。`refresh_oauth` が `skipped` を返したら（POST を始めなかった）、`_refresh_end` を通らずに予約と更新の排他を放し、`REFRESH_HALTED` を返す（取得は `_get_with_refresh` を通って `stale` で終わる。認証ファイルも保留も書かない）。POST を始めた後は、`_refresh_end` の保存の後に（成功でも失敗でも）`end_write` を呼ぶ。期限の無いゲートでは `begin_write` は閉じるまで真なので今のまま |
| `_get_with_refresh` | `plugins/ndf/src/ndf/domains/relay/accounts.py` | 変更 | 変えない | 期限か中断による更新の拒否（`REFRESH_HALTED`）を、今の `skipped`（使用中・登録の排他を待ち切れない・残った更新の排他など。元のトークンで続ける）と分ける。期限間近の経路（GET の前の更新）でも、401 の後の経路（打ち直しの前の更新）でも、`_refresh` が `REFRESH_HALTED` を返したら、GET を送らず、記録も書かずに None を返す（`_fetch_locked` が None を返し、`fetch_fresh` が `stale` にする）。期限間近の経路で元のアクセストークンの GET へ進まず、401 の後の経路で元の `http-401` を返さない。`skipped` は今のまま（期限間近なら元のトークンで GET、401 の後なら `http-401`）。期限の無いゲート（ラッパー）では `REFRESH_HALTED` は `halt` の後にだけ出る |
| `refresh_oauth` | `plugins/ndf/src/ndf/adapters/claude_usage.py` | 変更 | `refresh_oauth(o, now, timeout, transport=None, on_start: Callable[[], str \| None] \| None = None)` | `on_start` を `RequestOptions` へ渡す。`on_start` が POST のヘッダーを書き始める直前に文字列を返したら、`request_json` は `_NotSent` でヘッダーも本文も書かずに止め、`refresh_oauth` は `("skipped", None)` を返す（リフレッシュトークンを送っていない）。真偽値を `on_start` に直に渡さない（`False` は文字列でないので送信が止まらない） |
| `fetch_usage` | `plugins/ndf/src/ndf/domains/relay/accounts.py` | 変更 | `fetch_usage(target, now, force, gate, options=FetchOptions(), since: float \| None = None) -> Union[claude_usage.Usage, LockBusy, None]` | 排他は今どおり待たない（0 秒）。`force` が真で排他を取れなければ、`None` ではなく定数 `LOCK_BUSY` を返す。`force` が真で `since` があり、排他の中で読んだ記録の `fetched_at` が `since` 以後なら、GET を打たずに `None` を返す。`force` が偽なら今のまま |
| `Fetcher` | `plugins/ndf/src/ndf/domains/relay/wrapper_fetch.py` | 変更 | `put(target, now, force=False, since: float \| None = None)` | 取得のスレッドは `held` に触らない。`force` の仕事の結果が `LOCK_BUSY` なら、今の結果のキュー（`done`）へ `(名前, Busy(target, since))` を渡して次の仕事へ進む。`force` の仕事には `since`（省けば `now`）を頼んだ時刻として渡す。`held`（名前 → 対象・頼んだ時刻・次に試す時刻）は見回りのスレッドだけが読み書きする |
| `FetchSteps._drain_fetch` | `plugins/ndf/src/ndf/domains/relay/wrapper_fetch.py` | 変更 | 変えない | 結果のキューから `Busy` を読んだら、`held` に「次に試す時刻 = 今 + `relay.usage-busy-retry`」で置く。見回りのスレッドの中で行うので、取得のスレッドと `held` を取り合わない |
| `FetchSteps._queue_fetch` | `plugins/ndf/src/ndf/domains/relay/wrapper_fetch.py` | 変更 | 変えない | 見回りの周回の初めに、`held` のうち次に試す時刻を過ぎたものだけを、`held` から外してから、頼んだ時刻のまま `put(force=True, since=<頼んだ時刻>)` で入れ直す。時刻の来ていないものは `held` に残し、その周回では試さない。`held` にある名前は、ふつうの取り直しの判定でも入れない。入れ直した取り直しが再び `LOCK_BUSY` なら、`_drain_fetch` が `held` へ戻すので、排他が空くまで失われない |
| `fresh_rows` | `plugins/ndf/src/ndf/domains/relay/account_fresh.py` | 新設 | `fresh_rows(fresh: Mapping[str, Fresh]) -> tuple[list[account_decide.Usage], frozenset[str]]` | 取れた名前の `Fresh.row` を名前の順に集めた行と、取れなかった名前の集まり（`Pool.unknown` に渡すもの）の組を返す。記録を読み直さない |
| `fresh_deadline` | `plugins/ndf/src/ndf/domains/relay/account_fresh.py` | 新設 | `fresh_deadline(start: float) -> float` | 単調時計の値 `start` に `relay.usage-http` と `relay.usage-fresh-wait` の和を足した締切 |

- `fetch_fresh`
  - 事前条件: `target` は登録済みの OAuth のアカウント
  - 事後条件: 取れたときは、返りの `fetched_at` と `row` が排他の中の同じ記録の読み取りから作られ、`fetched_at` は `since` 以上、`error` は None。取れなかったときは `fetched_at` と `row` が None で、`error` は `claude_usage.Usage.error` の符号、`busy`（待ち切れない）、`stale`（排他の中の処理が `None` を返した）、`since` 以後のほかのプロセスの失敗の符号のどれか。`busy` と `stale` は `None` から見分けるのではなく、`fetch_lock` の返り（偽なら `busy`）と `_fetch_locked` の返り（`None` なら `stale`）で別の場所で決まる
  - 副作用: 使用率の API の GET（多くても 2 回。トークンの期限が近ければ更新を保存した直後に 1 回だけ打ち、そうでなければ 1 回打って、それが 401 を返したときだけ更新を保存してからもう 1 回打つ。どちらの場合も `start_get` を GET ごとに呼ぶ。締切の後は 1 回も新しく送らない）・トークンの更新・保留した資格情報の書き戻し（`_ready` が呼ぶ `begin_write` が `refresh_until` の前に通したときだけ。トークンの更新の予約 `begin_refresh` とは別の判定）・記録の書き込み（今の `fetch_usage` と同じ。ただし `at` は GET のヘッダーをソケットへ書き終えた後にだけ書き、同時に前の `error`・`failed_at` を消す。失敗で終わったときは `error` と `failed_at` を書く）
- `fetch_fresh_all`
  - 事後条件: 返りのキーは `generations` のキーと同じ。1 件の例外はその名前の `Fresh(None, "error")` にし、ほかの名前の結果を捨てない。送信中の GET の終わりは待たない。すべての名前の結果が締切より前にそろえば、締切を待たずにその時点で返る（各取得は、始めた更新と書き戻しの保存を終えてから結果を渡すので、そのとき待つ書き込みは残っていない）。結果のそろわない名前があるときだけ、締切まで結果を待つ。締切を超えて待つのは、`refresh_until`（開始から 12 秒）までに `begin_write` を通した、次の 3 つの書き込みだけである。開始済みのトークンの更新（POST・保存）、保留した資格情報の書き戻し、POST を送らずに書く `needs_relogin` の記録（要求仕様書の非機能の条件の (1)〜(3)）。(3) の記録は、更新を予約した後にリフレッシュトークンの期限切れを見つけた場合と、更新を予約せずに、取得の初め（`_credentials`）にトークンが空で更新もできないと分かった場合（決定 12）の 2 つで、どちらも締切と中断をまたいで終わりを待つ。そのため、結果のそろわない名前があるときの返る時刻は、締切と、それらの保存の終わりの遅いほうで、締切を超えることがある（設計の決定 6 の表）。取れなかった名前の `relogin` は、締切の前に POST を送り、締切の後に認可サーバーが拒んだ更新も含めて、返る時点の登録を表す
  - 手順: 期限を持つ `FetchGate` を 1 つ作ってすべての取得で共有する。ゲートを作った直後から返るまでの全体を 1 つの `try` で囲む。利用者の中断（`KeyboardInterrupt`）か、後続のスレッドの起動の失敗（`RuntimeError`）など、どの例外で処理を抜けるときも（`except BaseException`）、後始末 `_interrupted(gate)` で新しい取得を止め、開始済みの認証の書き込みを待ってから、同じ例外を投げ直す。先に起動した取得が認証を書いている間に後続の起動が失敗しても、更新済みのトークンを保存する前に終わらないためである。囲む範囲は、`runner.start` による取得の起動、`runner.take` による結果の受け取り、締切の後の `gate.wait_started()`、取れなかった名前の登録の読み直しのすべてである。どこで中断しても、どこで例外が起きても同じ後始末を通る。後始末は、`gate.halt()` を呼んで新しい GET・予約・POST・書き戻しを止め、`gate.wait_started()` で `begin_write` を通した書き込み（POST を始めた更新、始めた書き戻し、始めた `needs_relogin` の記録）の保存までを待つ。予約だけの更新は待たない。この待ちの間に重ねて `KeyboardInterrupt` を受けたら、標準エラーへ `ndf-relay: 認証の保存を待っている` を 1 回だけ出して待ち直す（POST を始めた更新は、POST の応答の上限と、保存のために登録の排他を取り直す待ちの上限で切れる。排他を持ったまま始めた書き戻しと `needs_relogin` の記録は、ローカルの書き込みが終わるまで待つ）。締切の後の `wait_started` の最中に中断を受けたときも、後始末の `wait_started` で同じ保存を待ち直す。期限の判定はゲートの `start_get`・`begin_refresh`・`begin_write`・`lock_wait` がその場で時計を見て行うので、結果を待つループが途中の時刻で何かを呼ぶ必要は無い。結果を待つループは、すべての名前の結果を受け取った時点で抜け、締切まで待たない。各取得のスレッドは、結果と一緒に公開した時点の単調時計の値をキューへ入れる（上の `FreshRunner` の行）。採るかどうかはこの公開した時点で決め、呼び出し側がキューを読んだ時点では決めない。締切に達したら、キューに残っている結果を待たずに（`get_nowait` で）読む。それでもそろわなければ、結果を渡す口の受け付けを閉じてからもう一度読み切る（排他の中で時刻を読んだ後、キューへ入れる前に受け手がキューを読み終えた結果も、ここで読める）。読んだうち、締切より前に公開した結果を採る。締切と同時かその後に公開した結果は、受け取れても採らない。それでも結果のそろわない名前が残るときだけ、`gate.wait_started()` で開始済みの認証の書き込みが終わるのを待つ。最後に、取れなかった名前の登録を読んで `relogin` を付けてから返る。`gate.close()` は呼ばない。`close` は送信中の GET の終わりを待ち、更新の後の保存で登録の排他を取り直すのも待つので、呼ぶと締切を過ぎても止まり続けるためである。今の宣言値では、`get_until` は開始から 15 秒、`refresh_until` は開始から 12 秒である
  - 副作用: 名前ごとに `daemon` のスレッドを 1 本立て、結果を `queue.SimpleQueue` で受ける。締切の後に残ったスレッドは、新しい GET と更新を始められず、コマンドの終わりで打ち切られる。打ち切られうるのは送信中の GET と、更新を予約する前の登録の排他の待ちだけである。登録の排他の待ちは締切までの残り（更新の前の待ちは `refresh_until` までの残り）で切れる。打ち切られるスレッドの中に、`at` を書いたのに GET を送っていない取得は無い（`at` は GET のヘッダーを書き終えた後にだけ書くため）。POST を始めたのに保存していないトークンの更新も無い（`wait_started` が保存まで待ってから返るため）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `fetch_fresh` | 排他を待ち切れない | 長い取得・登録のコマンドが排他を持つ | `fetch_lock` の返り | 呼び出し元へ返す（`busy`） | 一覧の行の `error`・起動の 1 行 | 再実行できる |
| `fetch_fresh` | 排他の中の処理が `None` | 登録の排他を取れない・記録を書けない・トークンを更新して保存した後の GET を、締切を過ぎたために送らない・保留した資格情報の書き戻しを始められない（`_ready` が `HELD_PENDING` を返す） | `_fetch_locked` の返り | 呼び出し元へ返す（`stale`） | 同上 | 再実行できる |
| `fetch_fresh` | API の失敗 | 429・401・通信・形 | `Usage.error` | 呼び出し元へ返す（その符号） | 同上 | 再実行できる。記録の窓は前の値のまま（今と同じ） |
| `fetch_fresh` | 認証ファイルのアクセストークンが空で、リフレッシュトークンも更新に使えない（下の「ログインが切れたアカウントの一覧の出方」の共通の条件） | Claude Code がリフレッシュトークンの期限切れでログインを終えた（トークンが空・`loginEnded` が `"time_limit"`） | `accounts._credentials` の `account_dir.login_ended`（判定は `account_dir.refresh_dead` の 1 か所）と `account_dir.in_use` | 使用中なら書かずに `token`。使用中でなく `begin_write` を通せれば `needs_relogin` を書いて `token`。通せなければ書かずに `None`（決定 12）。書き込みに失敗したときと、取得の記録を書けなかったときの結果は、下の「ログインが切れたアカウントの一覧の出方」の表で決まる | 下の「ログインが切れたアカウントの一覧の出方」の表で決まる | 同じ表 |
| `fetch_fresh_all` | 1 件の例外 | 想定外の誤り | スレッドの中の `except` | 既定値で続ける（`error`） | 同上 | 再実行できる |
| `fetch_fresh_all` | 返る直前の登録の読み直しが失敗する | 取得の途中で登録が壊れた・消えた | `account_registry.load` の `AccountError`・`OSError` | 既定値で続ける（その名前の `relogin` を偽にし、`error` は取得の結果のまま） | その行だけが取得の結果どおりに出る。ほかの行と終了コード 0 は変わらない | 再実行できる |
| `fetch_fresh_all` | 締切までに返らない | 登録の排他の待ち・トークンの更新・遅い応答 | `deadline` と単調時計 | 呼び出し元へ返す（`timeout`。登録が再ログインを要すれば `relogin` も付ける） | 同上 | 再実行できる。締切の後にゲートが GET を止めた取得は、GET を送らず `at` を書かないので、見回りの次の取得の時刻は変わらない |
| `fetch_fresh_all` | 取得の起動・結果待ち・締切の後の保存待ち・登録の読み直しの間の利用者の中断 | Ctrl+C（`KeyboardInterrupt`）と、一覧では `SIGTERM`（`cli_account._stop_after_saving` が `KeyboardInterrupt` の下位の例外にする） | ゲートを作った後の全体を囲む `try` | `halt` で新しい GET・予約・POST・書き戻しの開始を止め、`wait_started` で始めた書き込みの保存まで待ってから投げ直す | 呼び出し元の今の中断の扱い（一覧は今どおり中断で終わる。`SIGTERM` は保存の後に送り直して元の扱いで終わる） | 再実行できる。POST を始めた更新は保存されている |
| `fetch_fresh_all` | 締切の時点でトークンの更新か保留した資格情報の書き戻しか `needs_relogin` の記録が進んでいる | 12 秒までに `begin_write` を通した更新の POST・保存、書き戻し、`needs_relogin` の記録が遅い（保存がほかのプロセスと登録の排他を取り合った） | `gate.wait_started` | 保存まで待つ（新しいトークンを失わないため） | 一覧の終わりがその分だけ遅れる。更新は、POST の応答の 3 秒と、保存のために登録の排他を取り直す `claude-accounts.lock` までに加えて、保存の書き込みの分。排他を取り直したら、登録の世代と認証ファイルのトークンの組が POST の前と一致するかを確かめ（`accounts._refresh_apply`）、一致するときだけ更新の応答を認証ファイルへ保存する。一致しなければ（POST の応答を待つ間に利用者がログインし直したなど）、更新の応答で上書きしない。保存に失敗して元のトークンの組が残っていれば、続けて保留ファイルへの書き込みも試すので、両方の試行が終わるまで待つ。排他を取れなかったときは、保留ファイルへの書き込みの試行が終わるまで待つ。どちらにも書けなければ、新しいトークンは保存されない。書き戻しと `needs_relogin` の記録は、ローカルの書き込みが終わるまで | 再実行できる |

### ログインが切れたアカウントの一覧の出方

一覧の行の状態を、ログインが切れたアカウントについて決める規則は、この表だけに置く（設計の決定 12、受け入れ条件 3、利用手順はこの表に合わせる）。

表のすべての行に共通する条件は、認証ファイルの `claudeAiOauth` のアクセストークンが空で、リフレッシュトークンも更新に使えない（空か、`refreshTokenExpiresAt` を過ぎた）ことである。取得の初め（`accounts._credentials`）がこの形を見つける。

この表を使うのは、取得がこの形を見つける判定まで進んだときだけである。ただし、順 1（利用者の中断）と順 2（登録に `needs_relogin` がある）は、判定まで進んだかによらず先に当たる。判定まで進めなかったとき、たとえば別の一覧やラッパーが同じアカウントを取得していて取得の排他を待ち切れなかったとき（`busy`）や、登録の排他を取れなかったとき（`stale`）は、この表を使わない。その行は、上の異常系の表のとおり取得の結果の符号で「使用率を取れなかった（<符号>）」と出る。

上の行から順に見て、最初に当たった行で決まる。条件の列は前の行の条件を引き継がず、その行だけで読める。ただし、どの行も、それより上の行に当たらなかったことを前提にする。

| 順 | 条件 | 取得がすること | 一覧の行の `state` | `warnings` の直し方の行 | 終了コード |
| --- | --- | --- | --- | --- | --- |
| 1 | 利用者が中断した（Ctrl+C か、一覧の `SIGTERM`） | 中断の後に判定した取得は `begin_write` を通せず、書かずに `None` を返す。`fetch_fresh_all` は開始済みの書き込みを待ってから中断を投げ直す | 一覧は行を出さない | 出ない | 0 では終わらない（中断で終わる。異常系の表の「利用者の中断」の行） |
| 2 | 登録に `needs_relogin` がある。前回までに書かれたものと、今回の取得が書き終えたもの（締切の後に書き終えたものも含む）の両方を数える | 前からあれば、取得は判定も書き込みもせずに `token` を返す | 「再登録が要る」（`account_registry._state` は登録の印を取得の結果より先に見る。今回の取得の結果が `timeout` でも同じ） | 出る（`RELOGIN_LINE`） | 0 |
| 3 | 取得の結果が締切（開始から 15 秒）に間に合わなかった | — | 「使用率を取れなかった（timeout）」 | 出ない | 0 |
| 4 | 締切に間に合い、再ログインの記録を見送るか書き込めず、取得の初めが `token` を返し、使用率の取得の記録へ `error=token` を書けた。見送るのはアカウントが使用中（生きている使用の届けがある）のときで、開始から 12 秒の後に分かった場合も含む（使用中の判定は `begin_write` より前に行う）。書き込めないのは、使用中でなく `begin_write` を通せたが、`account.json` への `needs_relogin` の書き込みに失敗したとき（失敗は `accounts._revoked` が抑える） | `_fetch_locked` は取得の記録に `error=token` を書いて `token` を返す | 「使用率を取れなかった（token）」 | 出ない | 0 |
| 5 | 締切に間に合い、順 4 と同じ理由で取得の初めが `token` を返したが、使用率の取得の記録への書き込みにも失敗した（空き容量の不足など）。使用中のアカウントでも同じ | `_fetch_locked` は記録を書けずに `None` を返し、`fetch_fresh` が `stale` にする | 「使用率を取れなかった（stale）」 | 出ない | 0 |
| 6 | 締切に間に合い、使用中でなく、開始から 12 秒の後に分かった（`begin_write` を通せない） | 取得の初めは書かずに `None` を返し、`fetch_fresh` が `stale` にする | 「使用率を取れなかった（stale）」 | 出ない | 0 |

数値（`percent`・`five_hour`・`seven_day`）は、どの行でも `null` である。順 1・4・5・6 で記録しなかったアカウントは、次の一覧か最初のセグメントの取得か、ラッパーの見回りがそのアカウントの使用率を次に定期取得するときに、同じ判定で記録する。順 2 のアカウントが使えるようになるのは、`ndf relay account add <名前>` で登録し直した後である。順 4・5 のうち使用中のアカウントは、動いている Claude Code で `/login` が通れば、登録し直さずに使える。

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `fetch_fresh` | 排他を取れない | `Fresh(None, "busy")` |
| `fetch_fresh` | 排他を取れ、記録の `fetched_at >= since` | `Fresh(記録の fetched_at, None, 同じ読み取りの行)`（GET を打たない） |
| `fetch_fresh` | 排他を取れ、記録の `fetched_at` が古く、`failed_at >= since` で `error` がある | `Fresh(None, 記録の error)`（GET を打たない。ほかのプロセスの失敗を共有する。`at` は見ない） |
| `fetch_fresh` | 排他を取れ、記録が古い（`fetched_at` が無いか `since` より前で、`failed_at` が無いか `since` より前か `error` が無い）、`_fetch_locked(force=True)` が成功 | 排他の中で読み直した記録で `Fresh(fetched_at, None, 行)` |
| `fetch_fresh` | 同上で失敗 | `Fresh(None, <符号>)` |
| `fetch_fresh` | 同上で `None` | `Fresh(None, "stale")` |

- 排他は `fetch_fresh` が `fetch_lock` を 1 回だけ取り、その中で記録の判定と `_fetch_locked` の呼び出しを行う（`fetch_usage` を通ると排他を 2 回取ることになるため通らない）
- 計算量の注意: スレッドの数はアカウントの数で、登録の上限の内に収まる。0 件ならスレッドを作らない
- 記録の 1 回の読み取りから時刻と行を作るので、排他を解いた後にほかのプロセスが記録を置き換えても、同じアカウントの時刻と数値が別の取得を指すことは無い

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `relay.usage-fresh-wait` | 設定値 | `plugins/ndf/contracts/limits/relay.usage-fresh-wait.json`（`seconds`・`read_by: ndf.domains.relay.accounts`） | 5 |
| `relay.usage-busy-retry` | 設定値 | `plugins/ndf/contracts/limits/relay.usage-busy-retry.json`（`seconds`・`read_by: ndf.domains.relay.wrapper_fetch`） | 5 |
| `Busy` | 型 | `accounts.py`（`class Busy(NamedTuple): target: FetchTarget; since: float`）。ラッパーの取得のスレッドが、排他を取れずに保留する取り直しの対象と頼んだ時刻を見回りのスレッドへ渡す | — |
| `LOCK_BUSY` | 定数 | `accounts.py`（`class LockBusy(enum.Enum)` の唯一の値。`LOCK_BUSY = LockBusy.LOCK_BUSY`）。`fetch_usage` が `force` で取得の排他を取れなかったことを表し、`None`（ほかの理由で取らなかった）と区別する | — |
| `HELD_PENDING` | 定数 | `accounts.py`（`class HeldPending(enum.Enum)` の唯一の値。`HELD_PENDING = HeldPending.HELD_PENDING`）。`_ready` が、保留した資格情報の書き戻しを `begin_write` で通せず、書き戻さなかったことを表す。理由の符号の文字列とも `Local` とも区別できる | — |
| `REFRESH_HALTED` | 定数 | `accounts.py`（`_refresh` の結果の文字列 `halted`）。期限のあるゲートの開始の判定（`begin_refresh`・`begin_write`）か `halt` が更新を拒み、POST も `needs_relogin` の記録も行わなかったことを表す。`skipped` と違い、呼び手は元のトークンで GET へ進まない | — |
| `busy`・`stale`・`timeout` | 定数 | `account_fresh.py` の `FRESH_BUSY`・`FRESH_STALE`・`FRESH_TIMEOUT` | — |
| 締切 | 計算値 | `fresh_deadline`（`relay.usage-http` + `relay.usage-fresh-wait`） | 15 秒 |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 一覧・最初のセグメント・ラッパーの見回り・上限の後の取り直し・登録のコマンド | 名前ごとの取得の記録とトークン | 今の `fetch_lock`（名前ごと、`flock`）。この設計では、排他を待つのは一覧と最初のセグメントの取得だけにする。上限の後の取り直しは、待たずに `LOCK_BUSY` を返すように変え、見回りのスレッドが結果のキューから受けて保留し、`relay.usage-busy-retry` の間隔を置いて入れ直す。見回りの取得は今どおり待たない | 今どおり、記録を置き換えるのは名前ごとの排他を持つ 1 つの処理だけで、中断しても記録は前の形のまま残る。この設計で変えるのは `at` を書く時点で、一覧と最初のセグメントの取得は、GET のヘッダーをソケットへ書き終えた後にだけ `at` を書くようにする。そのため、実際に送った GET だけが見回りの間隔の試みとして数えられる（設計の決定 7） |
| ラッパーの取得のスレッドと見回りのスレッド | 保留の `held` | この設計では、取得のスレッドは `held` を書かず、今の結果のキュー（`done`）で `Busy` を見回りのスレッドへ渡す。`held` を読み書きするのは見回りのスレッドだけにする | 外すのは入れ直す直前の同じスレッドなので、保留が別の書き込みで消えない |
| 同じ一覧・起動の取得のスレッドどうし | `FetchGate` の送信中の GET・予約した更新・`begin_write` を通した書き込みの数 | 今の `threading.Condition` | 取得ごとの許可の数を持たないので、401 の後の打ち直しが 2 回目の `start_get` を呼んでも数がずれない |
| 同じアカウントの取得を待った複数の一覧・起動 | 名前ごとの取得の記録 | 今の `fetch_lock`（名前ごと、`flock`） | この設計で足す扱いである。先に排他を持った取得が `since` 以後に終わっていれば、後の呼び出しはその結果を共有し、GET を打たない。成功は `fetched_at`（設計の決定 1）、失敗は `failed_at`（設計の決定 8）が `since` 以後かで判定する。`since` より前に終わった成功も失敗も共有しない |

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
| `fetch_fresh` | 古い記録で GET を 1 回打ち、時刻と行を返す。窓の値が `null` で `spend_limit_reached` が真の応答で上限の行を返す | 記録の時刻が `since` と等しい・ほかのスレッドが排他の中で書き終えた・ほかのスレッドが `since` 以後に 429 を書き終えた（GET を打たずに `http-429`） | 待ち切れないと `busy`・本体の `None` で `stale`・429 で `http-429`・待ちの上限が締切までの残りに縮む |
| `fetch_fresh_all` | 差し替えた `runner.start` が、どの取得も走らせる前に 4 件の起動をすべて受け取る（実時間の待ちは使わない） | 0 件でスレッドを作らずに空・4 件の結果が締切より前にそろうと、差し替えた時計を締切まで進めずに返り、`wait_started` を呼ばない・1 件が登録の排他を待ったまま締切を過ぎても、`wait_started` で止まらずに残りの結果を返す | 1 件の例外でほかが残る・差し替えた時計と `runner.take` で締切を過ぎると残りが `timeout`・始まった偽の更新の保存を待ってから返る・`refresh_until` の後は更新を始めない・12 秒より前に POST を始めた更新が通信の期限の内に認可サーバーに拒まれ、その拒否を記録する保存の途中で締切を越えると、保存を待ってから、その名前が `timeout` と `relogin=True` で返る・ほかのプロセスの失敗を共有した名前も、登録が再ログインを要すれば `relogin=True`・返る直前の読み直しで 1 件の登録が `AccountError` を出しても、その名前だけ `relogin` が偽で、ほかの名前の結果はそろう |
| `FetchGate` | 期限を渡さないと今どおり（`start_get`・`begin_refresh`・`begin_write` は閉じるまで真、`lock_wait` は None）。`halt` の後は 3 つとも偽で、`halt` は待たずに返る。`begin_refresh` だけを通した予約があっても、`halt` の後の `wait_started` は待たずに返る。`begin_write` を通した書き込みがあると、`end_write` まで待つ | 今の宣言値で、開始の直後の `begin_refresh` が真・開始から 12 秒の直前は真・12 秒を過ぎると偽（差し替えた時計で、予約の時点の時刻だけで決まる）・`start_get` は 15 秒の直前は真、過ぎると偽・`lock_wait` が残りの秒数を返し、期限の後は 0 | `wait_started` は送信中の GET・予約前の取得・POST を始めていない予約を待たず、`begin_write` を通した書き込みだけを待つ・1 つの取得が 401 の後に 2 回目の `start_get` を呼び、同時に別の取得が登録の排他を待っていても、`wait_started` は書き込みが終われば返る（数が負にならない） |
| `_fetch_locked` | 期限の無いゲートでは今どおり（最初の `_mark` も書く）。期限のあるゲートで、`_credentials` が GET の前に失敗の理由の符号 `token`（トークンの期限が切れ、更新もできなかった）を返すと、`at` を書かずに `error` と `failed_at` を書く。前回の `error` が残る記録で GET を送ると、送った直後に `error` と `failed_at` が消える | 期限のあるゲートで、締切の前に GET を送った取得だけが `at` を書く・締切の後に 401 の打ち直しと更新を保存した直後の GET を送らない（`stale`）・`refresh_until` を過ぎた期限切れのトークンでは更新も GET も送らず、`at` を書かない（ラッパーの見回りの次の取得の時刻が変わらない） | — |
| `_credentials`・`_refresh_begin` | 期限の無いゲートでは今どおり上限まで待つ | 期限のあるゲートで、登録の排他の待ちが残りの秒数に縮む | 残りが 0 で、待たずに今の「取れなかった」の扱いになる |
| `Fetcher`・`_drain_fetch`・`_queue_fetch` | `force` の取得が `LOCK_BUSY` を返すと、結果のキューを通って見回りのスレッドが保留し、同じ周回のほかのアカウントの取得を先に行う | 次に試す時刻の前の周回では入れ直さない（排他の錠を開かない）・時刻を過ぎた周回で入れ直し、頼んだ時刻以後の成功が記録にあると GET を打たない | 排他が空くまで保留が残り、失われない・入れ直した直後に再び `LOCK_BUSY` になっても保留が残る（取得のスレッドが `held` を書かない） |
| `fetch_usage` | `force` で排他を取れると今どおり取り直す | `force` で排他を取れないと待たずに `LOCK_BUSY`・`since` 以後の成功が記録にあると GET を打たずに `None` | `force` でなければ今どおり `None` |
| `fresh_rows` | 取れた名前の `row` だけが残る | 取れた名前が 0 件 | — |
| `_mark`・`write_fetch` | `error` を書くと `failed_at` が同じ時刻で入る・成功で両方が None | `error=None` で `failed_at` も None | — |
| `_refresh`・`refresh_oauth` | 12 秒の前に POST を始めた更新は保存まで進む | 予約の後に時計を 12 秒の後へ進めると、偽の転送は要求の本文（リフレッシュトークン）を受け取らず、予約が放され、認証ファイルも保留も変わらず、`_refresh` は `REFRESH_HALTED` を返す。`refresh_oauth` が受け取る `on_start` は拒むときに文字列 `skipped` を返す | `halt` の後に予約済みの更新が POST を始めようとすると同じく拒まれ、偽の転送は本文を受け取らない |
| `fetch_fresh_all`（中断） | 差し替えた `runner.take` が `KeyboardInterrupt` を出すと、POST を始めた偽の更新の保存を待ってから投げ直す | 次の (a) と (b) のどちらで `KeyboardInterrupt` を出しても、同じく `halt` して保存を待ってから投げ直す。(a) 差し替えた `runner.start` が 2 件目の起動で出す。(b) 差し替えた時計で締切を過ぎた後の `wait_started` の最中に出す。予約だけの偽の更新が準備で止まっていても、待たずに投げ直す。待つ間に 2 回目の `KeyboardInterrupt` が来ても保存を待ち、標準エラーの 1 行（認証の保存を待っていること）は 1 回だけ出る | 中断の後に始まろうとした GET・予約・POST・書き戻しが拒まれる・リフレッシュトークンの期限が切れたアカウントの更新を予約した後に `KeyboardInterrupt` を出すと、`needs_relogin` を書かずに投げ直し、登録が変わらない |
| `_get_with_refresh` | `_refresh` が `skipped` なら今どおり（期限間近の経路は元のトークンで GET、401 の後の経路は `http-401`） | 期限間近の経路で `_refresh` が `REFRESH_HALTED` を返すと、偽の転送は GET を受け取らず、記録が変わらず、`fetch_fresh` が `stale` を返す | 401 の後の経路で `_refresh` が `REFRESH_HALTED` を返すと、打ち直さず、`http-401` を記録に書かず、`fetch_fresh` が `stale` を返す |
| `_ready`・`_credentials`・`_refresh_check` | 期限のあるゲートで保留があると、`begin_write` を通してから書き戻し、`end_write` を呼ぶ | 保留が無いと `begin_write` を呼ばない・期限の無いゲートでは今どおり | `refresh_until` の後は書き戻さず `HELD_PENDING`。`_credentials` は `None`（`stale`。記録を書かない）、`_refresh_check` は `REFRESH_HALTED`（POST も認証ファイルの書き込みもしない）で、どちらも一般の誤りにならない・期限のあるゲートで、リフレッシュトークンの期限切れを予約の後に見つけ、その時点で `begin_write` が偽（12 秒の後か `halt` の後）なら `needs_relogin` を書かずに `REFRESH_HALTED`、真なら書いて `end_write` を呼ぶ |
| `get_usage` | `before_send` の拒否で、理由を返す | 接続の後に `on_start` が `stopped` を返すと `(-1, Usage(error="stopped"))` で、`IndexError` にならない | — |
| `relay.cli._run` | 対話の端末で、`ISIG` を残した raw にし、差し替えた `Wrapper` が取得の後に渡された関数を呼ぶと `ISIG` を外す | 端末でないときは今どおり | — |
| `request_json` | 偽の転送が trace に `httpcore.Request(b"GET", …)` の `http11.send_request_headers.started` と `.complete` を渡すと、`before_send` → `on_start` → `on_send` の順に 1 回ずつ呼ばれる（偽の転送は実際の httpcore と同じく `method` を `bytes` で持つ要求を渡す） | 2 つを渡さないと今どおり・`b"CONNECT"` の要求のイベントでは `on_start` も `on_send` も呼ばない | プロキシの設定が使えない経路（`_env_proxy` が `ValueError`）、trace を呼ばずに `httpx.ConnectError` を出す経路、`.started` の後に `.failed` を呼んで `httpx.WriteError` を出す経路で `on_send` を呼ばない・`on_start` が理由を返すと送らずに `(-1, None)` |
| `_send` | 期限のあるゲートで、`.complete` の後にだけ `at` を書く。記録の読み取りは 1 回 | `.started` で締切の後なら `stopped` で `at` を書かない・`.complete` の時点で締切の後でも `at` を書く・期限の無いゲートでは今どおり | 接続の前に締切を過ぎていると `before_send` が止め、`at` を書かない |

## 一覧の行

満たす決定: 決定 5、受け入れ条件 1・2・3・9

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `list_rows` | `plugins/ndf/src/ndf/domains/relay/account_registry.py` | 変更 | `list_rows(store, environ, pinned, usages: UsagesOf) -> tuple[list[dict], list[str]]`（`UsagesOf` を `Callable[[Mapping[str, str]], tuple[list[Any], Mapping[str, Fresh]]]` へ変える。2 つ目は名前ごとの `Fresh`） | 使用率の行と名前ごとの `Fresh` を受けて行を作る |
| `_oauth_rows` | `plugins/ndf/src/ndf/domains/relay/account_registry.py` | 変更 | 同上の `usages` を受ける | 行に `fetched_at`（ISO 8601、UTC）・`error` を足し、取れなかった行の数値を `null` にする。`state` は今の `_state` の順を保つ。取得の前に読んだ登録の `needs_relogin` か、取得の後の `Fresh.relogin`（`timeout` の行も含む）が真なら、取れたかによらず「再登録が要る」。それ以外で取れなかった行は「使用率を取れなかった（<符号>）」。取れて `Fresh.row` があれば今どおり「上限」か「使える」、取れて `Fresh.row` が None なら今どおり「残量不明」（`fetched_at` は出す） |
| `_acc_list` | `plugins/ndf/src/ndf/domains/relay/cli_account.py` | 変更 | 変えない | 関数に入った時点の時計の値を `since`、単調時計の値から `fresh_deadline` で締切にし、`fetch_fresh_all` を打つ。`usages` には「`fresh_rows` の 1 つ目（取れた行）と `fetch_fresh_all` の結果（名前ごとの `Fresh`）の組」を返す関数を渡す。OAuth のアカウントが 0 件でも、この関数は今どおり呼ばれ、空の行と空の `Fresh` を返す |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_acc_list` | 取れなかった行がある | 上の表 | `Fresh.error` | 既定値で続ける | 行の `error`。終了コード 0 | 再実行できる |
| `_acc_list` | 再登録が要る行がある | 登録の `needs_relogin`（取得の途中の記録を含む） | 行の `state` が `account_registry.RELOGIN_STATE` | 既定値で続ける | `warnings` に `launch_target.RELOGIN_LINE` の 1 行を行ごとに足す。終了コード 0 | 登録し直すまで同じ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_oauth_rows` | 取れた行に `fetched_at`・窓の値が `null` の上限の行が「上限」 | 壊れた登録の行は今のまま・再ログインが要る登録で取れなかった行の `state` が「再登録が要る」で `error` に符号・取得の途中で `Fresh.relogin` が真になった行も「再登録が要る」・取れて使用率の行が無い行は `fetched_at` があり `state` が「残量不明」 | 取れなかった行の数値が `null` |
| `_acc_list` | 転送の呼ばれた回数がアカウントの数 | 2 回続けて打つ・OAuth が 0 件で従量の接続と API キーの行が出る・開始から 12 秒より前（POST を始めてよい期限の前）に POST を始めた偽の更新が、通信の期限（`relay.oauth-refresh` の 3 秒）の内に偽の認可サーバーから拒否を受け、拒否を記録する保存（登録の排他を取り直して `needs_relogin` を書く処理）の途中で、差し替えた時計が締切（15 秒）を越えると、一覧はその保存を待ってから返り、その行が `error` に `timeout`、`state` に「再登録が要る」で出る（差し替えた時計と転送。保存の途中で時計を進めるのは、差し替えた登録の排他の取得の中で行う。受け入れ条件 9） | 429 の行と取れた行が混ざっても 0 |

## 最初のセグメントの選択

満たす決定: 決定 4・決定 9、受け入れ条件 4・5・6・10

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Pool` | `plugins/ndf/src/ndf/domains/relay/account_decide.py` | 変更 | `class Pool(NamedTuple): candidates; fallbacks = (); explicit = (); unknown: frozenset[str] = frozenset()` | 取れなかった名前を持つ |
| `_start` | `plugins/ndf/src/ndf/domains/relay/account_decide.py` | 変更 | 変えない | `unknown` の名前を、取れて上限でない名前のすべての後へ置く。候補のすべてが `unknown` なら、並びを明示の名前（`NDF_CLAUDE_ACCOUNT`、`ndf relay account use` で保存した指定の順）のうち候補にあるものだけにし、ほかの `unknown` の名前は並べない。明示の名前が候補に無ければ `keep` を返す（並びは空になる）。その後、起動の側の `_fallback` が、明示した従量の接続、無ければ Claude Code の既定のログインの順に試す |
| `Choice` | `plugins/ndf/src/ndf/domains/relay/launch_target.py` | 変更 | `class Choice(NamedTuple): names; fallback = None; fixed = False; last = False; rows: Optional[tuple[account_decide.Usage, ...]] = None; hold: bool = False` | `rows` は、`names` の上限を判定するための今回の取得の結果の行（None は今どおり記録で判定する）。`hold` は、使用率を取る最初のセグメントで、取得を始める前に登録済みの OAuth の起動の候補が 1 件以上あったか、利用者が登録済みの OAuth のアカウントを明示したことを表す（`_fallback` が起動時のプロンプトと先行入力を渡すかの判定に使う。取得の結果と、明示した名前が候補から外れた理由によらない） |
| `_initial` | `plugins/ndf/src/ndf/domains/relay/wrapper_launch.py` | 変更 | 変えない | 明示によらず、その時点の時計の値を `since`、単調時計から締切を決めて `fetch_fresh_all` を打ち、`fresh_rows` の行と `unknown` で `choose("start", …)` を呼び、`Choice(names=<並び>, rows=<取得の結果の行>, fallback=<従量の接続か None>, hold=<下の条件>)` を返す。`hold` は、取得を始める前に読んだ候補と登録で決める。使用率を取る手（`Settings.fresh`）があり、登録済みの OAuth の起動の候補（`inputs.candidates()`）が 1 件以上あるか、明示の名前（`NDF_CLAUDE_ACCOUNT`・`ndf relay account use`）が登録済みの OAuth のアカウント（`Inputs.registered`。再登録が要るものも含む）にあれば真にする。取得の結果（どれも取れない・どれも上限・取得の間に登録が消えて対象が空）にはよらない。取得の対象は、同じ読み取りの `Inputs.fetch`（再登録が要らない登録済みアカウントの名前と世代）で、登録簿を読み直さない。`NDF_CLAUDE_ACCOUNT` が使える従量の接続（`account_decide.metered`）なら、その名前を `names` に入れず `fallback` に入れる（今の「並びの前に試す」`first` の組み立てを消す）。取れなかった名前があれば画面に 1 行出す。OAuth のアカウントが 0 件なら取得も 1 行も出さない（`names` は空で、`_fallback` が従量の接続か既定のログインを試す） |
| `_launch_target` | `plugins/ndf/src/ndf/domains/relay/wrapper_launch.py` | 変更 | 変えない | `req.choice.fixed` が偽の起動だけ、名前ごとに `inputs.excluded(name, rows=req.choice.rows)` で外すかを決める。`fixed` が真の起動（同じ会話を同じ認証で続ける起動し直し・引継ぎ）は、今の `code = None if req.choice.fixed else inputs.excluded(name)` の分岐を残し、除外を当てない。上限の記録があっても、同じアカウントで会話を再開する操作を止めないためである。`req.choice.names` を試し終えて起動できなければ、今どおり `_fallback` が `req.choice.fallback`（明示した従量の接続）→ 既定のログインの順に試す |
| `_fallback` | `plugins/ndf/src/ndf/domains/relay/wrapper_launch.py` | 変更 | 変えない | 既定のログインで起動するとき、親の環境（`self.s.environ`）に、`facts.ids("env", child="account-drop")` の変数（認証・提供元・設定の選択。`session_env._without_auth` が外すのと同じ表）と `ANTHROPIC_BASE_URL` のうちあるものがあれば、画面の 1 行に引き継ぐ変数の名前をすべて出す（値は出さない）。名前を文字列リテラルで書き写さない。子の環境の作り方（`session_env.child_env`。これらの変数を外さない）は今のまま。`req.choice.hold` が真なら、親の環境の変数の有無によらず、まず利用者の端末の入力キューを捨てる（`termios.tcflush` の `TCIFLUSH`）。捨てられなければ、案内も子の起動もせずに `Halt`（`precondition`）で止める。捨てた後に、起動引数に `req.prompt` を足さずに起動し（今の `full = [*argv, req.prompt]` を通さない）、1 行に送り先を確かめていないので起動時のプロンプトと先行入力を送らなかったことを出す（変数があれば引き継ぐ変数の名前の 1 行に足す。設計の決定 4 の「起動時のプロンプトの送り先」。C3）。`hold` が偽のとき・`req.choice.fallback` の従量の接続で起動するときは今どおり渡す |
| `relay.cli._run` | `plugins/ndf/src/ndf/domains/relay/cli.py` | 変更 | 変えない | 対話の端末では、`tty.setraw` の後に `ISIG` だけを戻し、`VQUIT`・`VSUSP` の文字を無効（`_POSIX_VDISABLE`）にした属性を入れ、`Wrapper` に、`ISIG` を外す関数（`raw_done`）を渡す。使用率の取得の間は、`SIGHUP`・`SIGTERM` も `KeyboardInterrupt` にする（`wrapper_launch._fresh_usage`。返った後は元の扱いへ戻す）。`wrapper_launch._initial` は `fetch_fresh_all` が返った後（中断で抜けるときは呼ばない）に 1 回だけ呼ぶ。終わりに元の属性へ戻す `finally` は今のまま |
| `Inputs.excluded` | `plugins/ndf/src/ndf/domains/relay/launch_inputs.py` | 変更 | `excluded(name: str, rows: Sequence[account_decide.Usage] \| None = None) -> Optional[str]` | `rows` が渡されたら、上限（`limited`）の判定を記録ではなくその行で行う。`rows` に無い名前（取れなかった名前）は上限として外さない。登録と起動の可否の判定は今のまま |

- `_initial`
  - 事前条件: `self._inputs(now, True)` の 1 回の読み取りから、起動の候補（`inputs.candidates()`）と取得の対象（`inputs.fetch`）を作る。取得の対象は再登録が要らない登録済みアカウントで、外した間の名前と起動の前の確かめに外れた名前も含む（受け入れ条件 7）
  - 副作用: 使用率の API（`fetch_fresh_all`。従量の接続を明示していても呼ぶ）・画面の 1 行（`self._say`）・ラッパーのログの `account_choice` の行に `unknown` と替え先（`fallback`）を足す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_initial` | 一部が取れない | 上の表 | `Fresh.error` | 既定値で続ける（最後に回す） | `ndf-relay: 使用率を取れなかった: <名前>（<符号>）、…。取れたアカウントを先に選ぶ` | — |
| `_initial` | すべて取れない | 同上 | 同上 | 既定値で続ける（明示の名前 → 明示した従量の接続 → 既定のログイン） | `ndf-relay: どのアカウントの使用率も取れなかった。<名前・従量の接続か既定のログイン> で起動する` | — |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_start` | 取れた候補があり、上限でない | 今の並び（閾値の内側 → 外側。同じ側では明示 → 余裕の大きい順）の後ろに `unknown` を続ける（`unknown` の中は明示 → 名前の順）。上限の行は今どおり並びに入れない |
| `_start` | 取れた候補がすべて上限で、`unknown` がある | `unknown` だけの並び（明示を先、残りは名前の順） |
| `_start` | 候補のすべてが `unknown` | 並びは明示の名前のうち候補にあるものだけ（ほかの `unknown` の名前は並べない）→ 無ければ `keep`（`_fallback` が明示した従量の接続、無ければ既定のログイン） |
| `_initial`・`_start` | 候補のすべてが `unknown`、`NDF_CLAUDE_ACCOUNT` が従量の接続、`ndf relay account use` で保存した OAuth のアカウントがある | `_initial` が従量の接続を `Pool.explicit` から外して `fallback` に入れるので、明示は保存した OAuth のアカウントだけになる。並びはそのアカウント 1 つで、起動できなければ `_fallback` が従量の接続 → 既定のログインの順に試す |
| `_initial` | `NDF_CLAUDE_ACCOUNT` が従量の接続で、上限でない登録済みアカウントがある | 並びはその登録済みアカウント。従量の接続は `fallback` で、並びが尽きたときだけ試す |
| `_initial` | `NDF_CLAUDE_ACCOUNT` が従量の接続で、登録済みアカウントがどれも上限か 0 件 | 並びは空（上限は並びに入れない）。`_fallback` が従量の接続で起動する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_start` | `unknown` が取れた名前の後に並ぶ | 明示の名前が `unknown` | すべて `unknown` で明示あり・明示なし |
| `_initial` | 記録では使えるが API で上限の名前を選ばない・取得の間に登録が消えて取得の対象が空になっても `hold` が真・唯一の登録済みアカウントを明示し、そのリフレッシュトークンが期限切れで候補から外れても `hold` が真 | 取れなかった名前が 1 件・`NDF_CLAUDE_ACCOUNT` と保存した指定が違う名前（`NDF_CLAUDE_ACCOUNT` が先）・OAuth が 0 件で 1 行を出さない・`NDF_CLAUDE_ACCOUNT` が従量の接続でも転送を OAuth のアカウントの数だけ呼び、上限でない登録済みアカウントを `names` に、従量の接続を `fallback` に置く・登録済みアカウントがどれも上限なら `names` が空で `fallback` が従量の接続 | すべて取れない |
| `_launch_target` | 取れなかった明示の名前を、前回の記録が上限でも外さずに試す | 並びの名前がどれも起動できないと、`fallback` の従量の接続で起動する | 登録に無い名前は今どおり外す・`fixed` の要求は、記録か `rows` が上限でも除外を当てずに同じ名前で試す |
| `_fallback` | 親の環境に `ANTHROPIC_API_KEY`・`CLAUDE_CODE_USE_BEDROCK`・`ANTHROPIC_PROFILE`・`ANTHROPIC_BASE_URL` があると、既定のログインの起動の 1 行にその 4 つの名前が出て、値は出ない | 引き継ぐ変数が無く `hold` が真なら、既定のログインで起動したことと、プロンプトと先行入力を送らなかったことを 1 行で出す（`DEFAULT_LINE` と `PROMPT_HELD`）。引き継ぐ変数が無く `hold` も偽なら、この 1 行を出さない・表に行を足すと、コードを変えずにその名前も出る・`hold` が真なら、表の変数の有無と取得の結果（どれも取れない・どれも上限）によらず、差し替えた起動が受け取る引数にプロンプトが無く、先行入力を捨て、1 行に送らなかったことが出る・`hold` が偽なら、引数にプロンプトがある | `hold` が真で端末が入力を捨てさせない（`tcflush` を差し替えて失敗させる）と、1 行を出さず子も起動せずに止まる |
| `_initial`（全件取得の失敗と 2 つの明示） | `NDF_CLAUDE_ACCOUNT` が従量の接続で、保存した指定が OAuth のアカウント、どれも取れないと、保存した OAuth のアカウントで起動する | そのアカウントが起動できないと従量の接続で起動する | 従量の接続でも起動できないと既定のログイン |
| `Choice` | `rows` を省くと今の形と同じに振る舞う | — | — |
| `Inputs.excluded` | `rows` の上限の行を外す | `rows` に無い名前は外さない | `rows` が None なら今どおり記録で判定する |
