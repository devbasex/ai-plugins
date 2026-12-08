# 中継のテスト: 上限の取り直しの順序をテストが決める詳細設計（#5241）

元の設計書は [issue-5241-design.md](./issue-5241-design.md) にある。この文書は、設計書の決定 1〜3 をファイルと関数の粒度へ下ろす。対象は、中継（`ndf relay`。使用率が上限に近づくと claude の会話を別のアカウントへ切り替える機能）のラッパーのテストである。ラッパーは、子の claude の画面に使用の上限に達したという行（上限の行）が出ると、使用率を取得し直して（取り直し）本当に上限かを確かめる。設計書の決定は次の 3 つである。

- 決定 1: 取得の順序をテストが決められるよう、`Fetcher` に仕事の走らせ方（`start`）の引数と、溜まった仕事を流す `run_pending` を足す
- 決定 2: ラッパーの引数を増やさないよう、テストは作ったラッパーの `fetcher` を差し替えてから走らせる
- 決定 3: 取得が終わらなくても見回りが進むことを、スレッドを待たずに確かめる

別ファイルにしたのは、既存の関数のシグネチャを変えるためである。変えるのは `Fetcher.__init__` と、テストの補助の `run_wrapper` である。

## モジュールマップ

```text
plugins/ndf/
├── src/ndf/domains/relay/
│   └── wrapper_fetch.py          取得の部品（Fetcher）
└── tests/
    ├── support/
    │   └── relay_children.py     ラッパーのテストの補助（偽の壁時計* と取得を流す偽の子* を足す）
    └── domains/relay/
        ├── test_relay_wrapper_guard.py   対象の 4 つのテスト
        └── test_wrapper_fetch.py         Fetcher の単体のテスト
plugins/ndf/pyproject.toml・plugins/ndf/uv.lock   NDF の開発用の依存に pytest-repeat を足す
```

依存の向き: テストのファイル → `tests/support/relay_children.py` → `ndf.domains.relay.wrapper_fetch` の一方向である。本番のコード（`wrapper_fetch.py`）はテストの補助を読まない。循環は無い。

分け方の理由: 仕事の走らせ方を差し替えるインターフェースは `Fetcher` に置く（決定 1）。差し替えの組み立てはテストの補助に閉じる（決定 2）。偽の壁時計と取得を流す偽の子は 4 つのテストが共有するので、テストのファイルでなく補助に置く。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/relay/wrapper_fetch.py` | 変更 | 取り直しの仕事を受け、走らせ方に従って流し、返りをキューへ入れる | `ndf.domains.relay.accounts`・標準ライブラリの `threading`・`queue` | `Fetcher`・モジュール | `start_thread`（新設）、`Fetcher.__init__`（変更）、`Fetcher.put`（変更）、`Fetcher._work`（変更）、`Fetcher._run_one`（新設）、`Fetcher.run_pending`（新設）、`Fetcher.close`（変更） |
| `plugins/ndf/tests/support/relay_children.py` | 変更 | ラッパーのテストが共有する偽の子・偽の時計・1 回の実行を持つ | `ndf.domains.relay.wrapper`・`wrapper_fetch` | `FakeWall`（新設）・`FetchingChild`（新設）・モジュール | `no_start`（新設）、`run_wrapper`（変更） |
| `plugins/ndf/tests/domains/relay/test_relay_wrapper_guard.py` | 変更 | 上限の行と取り直しの 4 つのテストを、スレッドを使わない形にする | `tests/support/relay_children.py` | モジュール | `_refetched`（変更）、対象の 4 つのテスト（変更）、読む順のテスト（新設） |
| `plugins/ndf/tests/domains/relay/test_wrapper_fetch.py` | 変更 | `Fetcher` の単体のテストを、`start` の差し替えで書く | `ndf.domains.relay.wrapper_fetch` | `_Host`（変更） | `_Host.__init__`・`_Host.run_jobs`（変更）、`put` のテスト（新設） |
| `plugins/ndf/pyproject.toml` | 変更 | `[dependency-groups]` の `dev` に pytest-repeat を足す（要求の検証手段の繰り返し）。NDF のテストはこの環境で流れる。根の `pyproject.toml` は根のテストと `scripts/` 専用で、NDF のテストの環境に入らないので変えない | — | — | — |
| `plugins/ndf/uv.lock` | 変更 | `plugins/ndf/pyproject.toml` に足した pytest-repeat を固定する | — | — | — |

## 取得の部品（`wrapper_fetch.Fetcher`）

満たす決定: 決定 1・決定 3、受け入れ条件 1〜6

分け方の理由: 仕事 1 つを流す処理を `_run_one` に切り出す。それを、スレッドの本体（`_work`）とテストから流す関数（`run_pending`）の両方から呼ぶ（決定 1）。こうすれば、テストが流す処理と本番のスレッドが流す処理は同じになる。既定の走らせ方は、モジュールの関数 `start_thread` に置く。`Fetcher` の中のラムダにすると、テストが既定の振る舞いを名前で指せないためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `start_thread` | `wrapper_fetch.py` | 新設 | `(body: Callable[[], None]) -> threading.Thread` | `body` を名前 `ndf-relay-usage-fetch` のデーモンのスレッドで起動し、そのスレッドを返す |
| `Fetcher.__init__` | `wrapper_fetch.py` | 変更 | `(self, fetch: Fetch, start: Start = start_thread) -> None` | 今の属性に加えて、走らせ方 `start` と、起動を済ませたかの真偽 `started` を持つ |
| `Fetcher.put` | `wrapper_fetch.py` | 変更 | 変えない（`(self, target, now, force=False, since=None) -> None`） | 初めて呼ばれたときに `start(self._work)` を 1 回だけ呼び、返った値を `thread` に置いてから仕事をキューへ入れる |
| `Fetcher._run_one` | `wrapper_fetch.py` | 新設 | `(self, job: Job) -> None` | 仕事 1 つ（対象・時刻・`force`・`since`）で取得を呼び、結果か例外を返りのキューへ入れる |
| `Fetcher._work` | `wrapper_fetch.py` | 変更 | 変えない（`(self) -> None`） | キューから仕事を待って取り出し、`None` が来るまで `_run_one` で流す |
| `Fetcher.run_pending` | `wrapper_fetch.py` | 新設 | `(self) -> int` | キューに溜まった仕事を待たずに取り出して `_run_one` で流し、流した数を返す |
| `Fetcher.close` | `wrapper_fetch.py` | 変更 | 変えない（`(self) -> None`） | 今の手順のまま、`thread` が `threading.Thread` のときだけ上限の秒まで待つ |

- 型の別名を 2 つ置き、どちらも `wrapper_fetch.py` に置く
  - `Start` は `Callable[[Callable[[], None]], Optional[threading.Thread]]` の型の別名とする
  - `Job` はキューに入る組 `tuple[accounts.FetchTarget, float, bool, Optional[float]]` の型の別名とする
- `Fetcher.put`
  - 事後条件: `started` が真で、`start` は `Fetcher` 1 つにつき 1 回だけ呼ばれている。`busy`・`tried`・`jobs` は今と同じく更新されている
  - 副作用: 既定の `start` ならスレッドを 1 つ起動する
- `Fetcher.run_pending`
  - 事前条件: 呼ぶのは、スレッドを起動しない `start` を渡した `Fetcher` だけである。既定の `start` で起動したスレッドと同時に呼ぶと、どちらが仕事を流すかが決まらない
  - 事後条件: 呼んだ時点でキューにあった仕事はすべて流れ、結果は返りのキュー（`done`）にある
  - 副作用: 渡された取得の関数（テストでは偽物）を呼ぶ
- `Fetcher._run_one` の例外の包み方は、今の `_work` の中身をそのまま移す。包み方とは、`accounts.LOCK_BUSY` を `accounts.Busy` へ変えることと、例外を返りのキューへ渡すことである

起動を済ませたかを `thread` の有無でなく `started` で持つのは、テストの `start` が `None` を返すためである。`thread` で判定すると、`put` のたびに `start` が呼ばれる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `Fetcher._run_one` | 取得の関数が例外を投げる | ネットワーク・使用率の API の失敗 | `_run_one` の `try` | 例外を返りのキューへ入れ、呼び出し元（`_work`・`run_pending`）へは投げない | 無し（見回りの `_drain_fetch` が `usage_fetch_failed` を記録する） | 次の仕事へ進む。今の `_work` と同じ |
| `Fetcher._run_one` | 取得の排他を取れない | ほかのプロセスが取得の排他を持つ（`accounts.LOCK_BUSY`） | `_run_one` | `accounts.Busy` に包んで返りのキューへ入れる | 無し（見回りが保留する） | 見回りが間隔を置いて入れ直す |
| `Fetcher.run_pending` | キューに `None` がある | `close` が呼ばれた後 | `run_pending` | そこで流すのをやめて、それまでに流した数を返す | 無し | `close` の後の呼び出しは何も流さない |
| `Fetcher.close` | `thread` がスレッドでない | テストの `start` が `None` を返した | `close` | 待たずに返る | 無し | 何度呼んでも同じ |

`run_pending` が `None` で止まる扱いは設計書の決定に無い。`close` の後に流すと、閉じた取得の門（`FetchGate`）に対して取得を呼ぶことになる。そのため、スレッドの本体と同じく `None` を終わりの合図として扱う。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `start_thread` | 標準ライブラリの `threading.Thread` | 今の `put` の中の起動の 1 行を読んだ | 使う。中身は今の 1 行を関数へ移したものである |
| `Fetcher._run_one` | 今の `Fetcher._work` | `wrapper_fetch.py` を読んだ | 使う。ループの中の 1 回分を切り出す |
| `Fetcher.run_pending` | `Fetcher.results` の `get_nowait` のループ、`concurrent.futures` の executor | `wrapper_fetch.py` を読んだ。executor は設計書の決定 1 で比べた | `get_nowait` のループの形を使う。executor は `close` の振る舞いが変わるので使わない（決定 1） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Fetcher.put` | `start` を数える偽物を渡すと、2 回 `put` しても `start` は 1 回だけ呼ばれ、渡された本体は `_work` である。取得の関数は呼ばれない | 最初の `put` の前は `start` が呼ばれていない | — |
| `Fetcher.run_pending` | 2 つの仕事を入れて呼ぶと、取得が 2 回呼ばれ、返りのキューに 2 つの結果があり、2 を返す | 仕事が無いときは 0 を返し、待たない | `close` の後に呼ぶと何も流さない |
| `Fetcher._run_one` | 取得が使用率を返すと、その値が返りのキューに入る | — | 1 つ目の仕事で取得が例外を投げると、その例外がアカウント名と組で返りのキューに入り、2 つ目の仕事も流れて結果が入る（取得の関数が実際に例外を投げるテストを、`_work` の切り出しの前に置く）。`LOCK_BUSY` を返すと `accounts.Busy` が入る（今の `test_wrapper_fetch.py` の保留のテストがすべて通る）。2 つは別々のテストを根拠にする |
| `Fetcher.close` | 起動済みのスレッド（`join` を差し替えた、起動しない `threading.Thread` の子クラス）を持つと、取得の門を閉じてから `accounts.fetch_wait()` の秒を上限に `join` する（変更の前に置く）。偽の `join` は門の状態を変えない `gate.may_get()` で閉鎖を見る。`begin_refresh()` は予約を残し、順序を誤ったときに `FetchGate.close()` が返らなくなるので使わない | — | `start` が `None` を返した `Fetcher` で呼んでも待たずに返る |

## ラッパーのテストの補助（`tests/support/relay_children.py`）

満たす決定: 決定 2、受け入れ条件 1〜5

分け方の理由: 差し替えは `run_wrapper` の 1 つの引数で選ぶ。本番の `Wrapper` の引数は増やさない（決定 2）。取り直しを流す時点は、偽の子の `isalive()` の何回目の呼び出しで流すかの番号の集合（`run_at`）で決める。`run_at` の番号は `isalive()` の呼び出しの回であり、見回りの回数とは一致しない。ラッパーは見回り（`Wrapper._state`）のほかに、ループの中の停止の処理と `_on_spin` でも `isalive()` を呼ぶためである。各テストは、強制取得がキューへ投入された後の呼び出しの回の番号を `run_at` に渡す。呼び出しの順は同じ入力なら毎回同じなので、その回の `isalive()` の中で流せば、見回りとの前後が毎回同じになる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `FakeWall` | `relay_children.py` | 新設 | `FakeWall(start: float = WALL_BASE)`。メソッド `now() -> float`、`advance(seconds: float) -> None` | テストが進めるまで止まる壁時計。ラッパーの `wall` と偽の取得の記録の時刻の両方に渡す |
| `no_start` | `relay_children.py` | 新設 | `(body: Callable[[], None]) -> None` | 何も起動しない走らせ方（`Fetcher` の `start` に渡す） |
| `FetchingChild` | `relay_children.py` | 新設 | `FetchingChild(outputs: list[bytes], exit_code: int \| None, run_at: Collection[int])`。属性 `polls: int`、`pump: Callable[[], int] \| None` | `FakeChild` を継ぎ、`isalive()` が呼ばれた回数が `run_at` に入る回で `pump` を呼んでから、`FakeChild` と同じく画面の行を出す |
| `run_wrapper` | `relay_children.py` | 変更 | `(tmp_path, children, prepare=None, markers=None, wall=None, manual_fetch: bool = False, **changes)` | `manual_fetch` が真なら、ラッパーを作った後、走らせる前に `w.fetcher` を `Fetcher(s.fetch, start=no_start)` に置き換え、`FetchingChild` の子の `pump` に「壁時計を 1 秒進めてから `run_pending` を呼ぶ」関数を置く |

- `run_wrapper`
  - 事前条件: `manual_fetch` が真のときは、`changes` で `fetch` を渡し、`wall` に `FakeWall` を渡す
  - 事後条件: 返す `w.fetcher` は、スレッドを起動していない `Fetcher` である
- `WALL_BASE` は偽の壁時計の基準の時刻（`relay_children.py` の定数）である。使用率のリセットの時刻と取得済みの記録の時刻は、この値からの差で作る

`FakeWall` の `now` を属性でなくメソッドにするのは、本番の `WallClock` と同じく `wall.now()` で呼ばれるためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `run_wrapper` | `manual_fetch` が真なのに `fetch` が無い | テストの書き誤り | `run_wrapper` の最初 | `assert` で落とす | テストの失敗 | テストを直して打ち直す |
| `FetchingChild.isalive` | `pump` が無いまま `run_at` の回が来た | `manual_fetch` を付けずに `FetchingChild` を渡した | `isalive` | `assert` で落とす | テストの失敗 | テストを直して打ち直す |

取り直しを流す回を誤ったときは、取り直しが流れないまま偽の子が終わる。テストは毎回同じ形で落ちる（設計書の「影響と危険」）。補助の側では検出しない。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `FakeWall` | `relay_children.py` の `clock_ticks`、`test_wrapper_fetch.py` の `SimpleNamespace(now=…)` | 2 つのファイルを読んだ | 使えない。`clock_ticks` は呼ぶたびに 1 秒進むので、記録の時刻と要求の時刻を同じ値に保てない。`SimpleNamespace` は 1 つのテストの中の書き方で、4 つのテストで共有するには進める操作が必要である |
| `no_start` | 無し | `grep -rn "def no_start\|start=" plugins/ndf/tests/support` | 該当が無いので新設する |
| `FetchingChild` | `FakeChild`、`AskingChild`、`_refetched` の `UntilFetched` | 3 つのクラスを読んだ | `FakeChild` を継ぐ。`AskingChild` は質問を書く子で、回の数え方だけを同じ形にする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `FakeWall` | `advance(1)` の後の `now()` は 1 大きい | `advance` を呼ばなければ何度読んでも同じ値 | — |
| `run_wrapper` | `manual_fetch` が真なら、返った `w.fetcher.thread` が `None` で、取り直しは `FetchingChild` の回で流れる（設計書のテスト設計の条件 1・2） | `manual_fetch` が偽なら今と同じ `Fetcher` で動く（ほかの中継のテストが通る） | `fetch` を渡さずに `manual_fetch` を真にすると落ちる |

## 対象のテスト（`test_relay_wrapper_guard.py`・`test_wrapper_fetch.py`）

満たす決定: 決定 1〜3、受け入れ条件 1〜6

分け方の理由: 4 つのテストの書き換えは、どれも同じ形にする。その形は「スレッドと `threading.Event` を外し、流す時点を偽の子の回で決め、時刻を `FakeWall` から取る」である。読む順のテストは、設計書のテスト設計の「1（読む順）」の行を 1 つのテストにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_refetched` | `test_relay_wrapper_guard.py` | 変更 | 変えない（`(tmp_path, five)`） | `FakeWall` を作り、偽の取得の記録の時刻とリセットの時刻をその壁時計から取り、`FetchingChild` と `manual_fetch=True` で走らせる。`threading.Event` と `time.time()` を使わない |
| `test_4404_a_limit_line_refuted_by_the_refetch_keeps_the_account` | 同上 | 変更 | 変えない | `_refetched` の形の変更に合わせる |
| `test_4404_a_limit_line_confirmed_by_the_refetch_switches` | 同上 | 変更 | 変えない | 同上 |
| `test_4404_the_limit_check_reads_the_refetch_in_either_order` | 同上 | 新設 | `(tmp_path, monkeypatch)` | `accounts.fetched_at` と `Wrapper._inputs` を、本物を呼んで返す関数へ差し替え、取り直しを頼んだ後に上限の判断（`_limit_by_api`）が 2 つの読み取りを呼ぶ見回りで、実際に先に呼ばれた読み取りの直後に `run_pending` を呼ぶ。現行の読み取り順（取り直したかを先に、上限かを後に読む）では、切り替え先のアカウント `work2` へ替わり、取り直しで上限が否定されたという記録（`limit_refuted`）は残らない。これを確かめる。読み取り順を逆にした実装では、古い記録で上限でないと読むので `limit_refuted` が残り、このテストは失敗する。失敗は検出すべき退行で、期待結果を変えて通さない |
| `test_d8_d11_a_fetch_that_returns_100_keeps_the_patrol_on_metered` | 同上 | 変更 | 変えない | 次の子を起動する前に `run_pending` で取り直しを流し、`threading.Event.wait` と `time.time()` を外す |
| `test_d4_a_fetch_that_waits_does_not_stop_the_patrol_or_the_relay` | 同上 | 変更 | 変えない | `run_pending` を呼ばずに走らせ、次の子の起動の時点で (a) 仕事が投入済み、(b) 返りが空、(c) 偽の取得が未呼び出し、の 3 つを記録して最後に確かめる（決定 3） |
| `_Host.__init__`・`_Host.run_jobs` | `test_wrapper_fetch.py` | 変更 | 変えない | `Fetcher(fetch, start=…)` で起動を止め、`run_jobs` は `run_pending` を呼ぶ。`thread` の属性へ偽の値を入れない |
| `test_put_hands_the_body_to_start_without_fetching` | `test_wrapper_fetch.py` | 新設 | `()` | `put` が `start` へ `_work` を渡し、取得を呼ばずに返ることを確かめる |

読む順のテストで差し替える 2 つの読み取りは、設計書のテスト設計の「1（読む順）」の行のとおりである。差し替えは `monkeypatch.setattr` で行う。差し替えた関数は本物の関数を呼んで同じ値を返すので、判断のコードの振る舞いは変えない。

### 異常系の処理

テストの関数なので、失敗はテストの失敗としてそのまま報告する。後始末は今の `run_wrapper` と同じく、偽の子のパイプを閉じる。

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| 対象の 4 つのテスト | 取り直しが流れずに子が終わる | `run_at` の回の誤り | 最後の `assert` | 落とす | pytest の失敗 | 何度打っても同じ結果で落ちる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 対象の 4 つのテストと読む順のテスト | 設計書のテスト設計の条件 1・2・5 | 条件 4（条件 1・2 の 2 つのテストを 100 回ずつ繰り返して、すべて通る。対象の 2 つをノード ID で指定した、要求仕様書の検証手段の「テスト（繰り返し）」のコマンドを 1 回の pytest の起動で打つ。対象を指定しないと、`plugins/ndf/pyproject.toml` の `testpaths`（`tests`）の全テストが 100 回ずつ繰り返される） | 設計書のテスト設計の「どう壊したら落ちるべきか」の列 |
