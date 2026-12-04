# #5215 の詳細設計: 打った時点の使用率で一覧と最初のセグメントを選ぶ

設計文書 [issue-5215-design.md](./issue-5215-design.md) の構成要素と構造を、ファイルと関数の粒度へ下ろした文書である。最初のセグメントは、`ndf relay run` が最初に起動する claude のセッションを指す。

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
plugins/ndf/
├── contracts/limits/relay.usage-fresh-wait.json   *
└── src/ndf/domains/relay/
    ├── accounts.py          （Fresh・fetch_fresh・fetch_fresh_all・fresh_rows。fetch_usage に wait）
    ├── account_registry.py  （list_rows・_oauth_rows が Fresh を受ける）
    ├── account_decide.py    （Pool.unknown・_start）
    ├── cli_account.py       （_acc_list）
    ├── wrapper_launch.py    （_initial）
    └── wrapper_fetch.py     （fetch_usage の呼び出しの形を合わせる）
```

依存の向き: `cli_account` と `wrapper_launch` が `accounts` を呼ぶ。`accounts` は `account_registry`・`account_decide`（`Usage` の型）を読む。`account_registry.list_rows` は `accounts` を import せず、呼び出し元が渡す関数から `Fresh` を受ける（今の `usages` の渡し方と同じ）。`account_decide` は今どおりファイルと時計を読まない。循環は無い。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/contracts/limits/relay.usage-fresh-wait.json` | 新設 | ほかのプロセスの取得の排他を待つ上限（10 秒） | — | — | — |
| `plugins/ndf/src/ndf/domains/relay/accounts.py` | 変更 | 打った時点の使用率を取る | `claude_usage`・`limits`・`account_registry` | `accounts` | `Fresh`・`fetch_fresh`・`fetch_fresh_all`・`fresh_rows`（新設）・`fetch_usage`（変更） |
| `plugins/ndf/src/ndf/domains/relay/account_registry.py` | 変更 | 一覧の OAuth の行に取れた時刻と理由を出す | — | `account_registry` | `list_rows`・`_oauth_rows`（変更） |
| `plugins/ndf/src/ndf/domains/relay/account_decide.py` | 変更 | `start` の並びで取れなかった名前を最後に置く | — | `account_decide` | `Pool`・`_start`（変更） |
| `plugins/ndf/src/ndf/domains/relay/cli_account.py` | 変更 | 一覧の前に取る | `accounts` | `cli_account` | `_acc_list`（変更） |
| `plugins/ndf/src/ndf/domains/relay/wrapper_launch.py` | 変更 | 最初のセグメントの前に取る | `accounts` | `Launching`（今のクラス） | `_initial`（変更） |
| `plugins/ndf/src/ndf/domains/relay/wrapper_fetch.py` | 変更 | `fetch_usage` の型の別名を合わせる | — | `wrapper_fetch` | 名前だけ |

## 打った時点の使用率の取得

満たす決定: 決定 1・決定 2・決定 3、受け入れ条件 1・2・3・7・8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Fresh` | `plugins/ndf/src/ndf/domains/relay/accounts.py` | 新設 | `class Fresh(NamedTuple): fetched_at: float \| None; error: str \| None` | 1 件の結果。どちらか片方だけが None でない |
| `fetch_usage` | 同上 | 変更 | `fetch_usage(target, now, force, gate, options=FetchOptions(), wait: float = 0.0) -> Optional[claude_usage.Usage]` | 取得の排他を `wait` 秒まで待つ。既定の 0 で今の振る舞いのまま |
| `fetch_fresh` | 同上 | 新設 | `fetch_fresh(target: FetchTarget, since: float, gate: FetchGate, options: FetchOptions = FetchOptions()) -> Fresh` | 排他を `relay.usage-fresh-wait` まで待ち、記録が `since` 以後ならそれを、古ければ `force` で取り直した結果を返す |
| `fetch_fresh_all` | 同上 | 新設 | `fetch_fresh_all(store: Path, generations: Mapping[str, str], since: float, options: FetchOptions = FetchOptions()) -> dict[str, Fresh]` | 名前ごとに `fetch_fresh` を別のスレッドで同時に実行し、すべての結果を返す |
| `fresh_rows` | 同上 | 新設 | `fresh_rows(store: Path, now: float, generations: Mapping[str, str], fresh: Mapping[str, Fresh]) -> tuple[list[account_decide.Usage], frozenset[str]]` | `usage_rows` の結果から、`fresh` で取れた名前だけを残す |

- `fetch_fresh`
  - 事前条件: `target` は登録済みの OAuth のアカウント
  - 事後条件: 取れたときは、返りの `fetched_at` が記録の `fetched_at` と同じで `since` 以上、`error` は None。取れなかったときは `fetched_at` が None で、`error` は `claude_usage.Usage.error` の符号、`busy`（待ち切れない）、`stale`（取得の本体が `None` を返した）のどれか
  - 副作用: 使用率の API の GET（多くても 2 回）・トークンの更新・記録の書き込み（今の `fetch_usage` と同じ）
- `fetch_fresh_all`
  - 事後条件: 返りのキーは `generations` のキーと同じ。1 件の例外はその名前の `Fresh(None, "error")` にし、ほかの名前の結果を捨てない
  - 副作用: `ThreadPoolExecutor(max_workers=len(generations))`。`FetchGate()` を 1 つ作ってすべての取得で共有し、終わったら `close()` する

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `fetch_fresh` | 排他を待ち切れない | 長い取得・登録のコマンドが排他を持つ | `fetch_lock` の返り | 呼び出し元へ返す（`busy`） | 一覧の行の `error`・起動の 1 行 | 再実行できる |
| `fetch_fresh` | 取得の本体が `None` | 登録の排他を取れない・記録を書けない | `fetch_usage` の返り | 呼び出し元へ返す（`stale`） | 同上 | 再実行できる |
| `fetch_fresh` | API の失敗 | 429・401・通信・形 | `Usage.error` | 呼び出し元へ返す（その符号） | 同上 | 再実行できる。記録の窓は前の値のまま（今と同じ） |
| `fetch_fresh_all` | 1 件の例外 | 想定外の誤り | `Future.result` | 既定値で続ける（`error`） | 同上 | 再実行できる |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `fetch_fresh` | 排他を取れない | `Fresh(None, "busy")` |
| `fetch_fresh` | 排他を取れ、記録の `fetched_at >= since` | `Fresh(記録の fetched_at, None)`（GET を打たない） |
| `fetch_fresh` | 排他を取れ、記録が古い、`fetch_usage(force=True)` が成功 | `Fresh(記録の fetched_at, None)` |
| `fetch_fresh` | 同上で失敗 | `Fresh(None, <符号>)` |
| `fetch_fresh` | 同上で `None` | `Fresh(None, "stale")` |

- 排他は `fetch_usage` の中の `fetch_lock` を 1 回だけ取り、2 回は取らない。`fetch_fresh` は排他の中で記録を読む。そのため、記録の判定は、`fetch_usage` の排他の中の処理（`_fetch_locked`）の前に差し込む
- 計算量の注意: スレッドの数はアカウントの数で、登録の上限の内に収まる

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `relay.usage-fresh-wait` | 設定値 | `plugins/ndf/contracts/limits/relay.usage-fresh-wait.json`（`seconds`・`read_by: ndf.domains.relay.accounts`） | 10 |
| `busy`・`stale` | 定数 | `accounts.py` の `FRESH_BUSY`・`FRESH_STALE` | — |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 一覧・最初のセグメント・ラッパーの見回り・上限の後の取り直し・登録のコマンド | 名前ごとの取得の記録とトークン | 今の `fetch_lock`（名前ごと、`flock`）。一覧と最初のセグメントだけが待つ | 記録の置き換えは 1 つの書き手。中断しても記録は前の形のまま |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `fetch_fresh` | 今と同じ記録（`at`・`fetched_at`・`error`・窓） | 使用率の記録 | トークン（C1・C2） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `fetch_fresh` | `fetch_usage`・`fetch_lock`・`fetched_at` | `git grep -n "def fetch_usage\|def fetch_lock\|def fetched_at"` | 使う（待ちの秒数を足す） |
| `fetch_fresh_all` | `wrapper_fetch.Fetcher`（1 本のスレッドで順に取る） | 読んだ | 使えない（順に取り、間隔の判定を通す） |
| `fresh_rows` | `usage_rows` | 読んだ | 使う（結果を絞るだけ） |
| `Fresh` | `claude_usage.Usage` | 読んだ | 使えない（窓を持たず、`busy`・`stale` を表せない） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `fetch_fresh` | 古い記録で GET を 1 回打ち、時刻を返す | 記録の時刻が `since` と等しい・ほかのスレッドが排他の中で書き終えた | 待ち切れないと `busy`・本体の `None` で `stale`・429 で `http-429` |
| `fetch_fresh_all` | 4 件を同時に取り、1 秒の遅れの転送で 6 秒以内（時計を差し替える） | 0 件 | 1 件の例外でほかが残る |
| `fresh_rows` | 取れた名前だけが残る | 取れた名前が 0 件 | — |
| `fetch_usage` | `wait=0` で今のテストが通る | — | — |

## 一覧の行

満たす決定: 決定 5、受け入れ条件 1・2・3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `list_rows` | `plugins/ndf/src/ndf/domains/relay/account_registry.py` | 変更 | `list_rows(store, environ, pinned, usages: UsagesOf) -> tuple[list[dict], list[str]]`（`UsagesOf` を `Callable[[Mapping[str, str]], tuple[list[Any], Mapping[str, Any]]]` へ変える） | 使用率の行と名前ごとの `Fresh` を受けて行を作る |
| `_oauth_rows` | 同上 | 変更 | 同上の `usages` を受ける | 行に `fetched_at`（ISO 8601、UTC）・`error` を足し、取れなかった行の数値を `null`、`state` を「使用率を取れなかった（<符号>）」にする |
| `_acc_list` | `plugins/ndf/src/ndf/domains/relay/cli_account.py` | 変更 | 変えない | `since` を決め、`fetch_fresh_all` → `fresh_rows` を `usages` として渡す |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_acc_list` | 取れなかった行がある | 上の表 | `Fresh.error` | 既定値で続ける | 行の `error`。終了コード 0 | 再実行できる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_oauth_rows` | 取れた行に `fetched_at` | 壊れた登録の行は今のまま | 取れなかった行の数値が `null` |
| `_acc_list` | 転送の呼ばれた回数がアカウントの数 | 2 回続けて打つ | 429 の行と取れた行が混ざっても 0 |

## 最初のセグメントの選択

満たす決定: 決定 4、受け入れ条件 4・5・6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Pool` | `plugins/ndf/src/ndf/domains/relay/account_decide.py` | 変更 | `class Pool(NamedTuple): candidates; fallbacks = (); explicit = (); unknown: frozenset[str] = frozenset()` | 取れなかった名前を持つ |
| `_start` | 同上 | 変更 | 変えない | `unknown` の名前を、取れて上限でない名前のすべての後へ置く。候補のすべてが `unknown` なら、明示の名前のうち候補にあるものを先頭にし、無ければ `keep`（既定のログイン） |
| `_initial` | `plugins/ndf/src/ndf/domains/relay/wrapper_launch.py` | 変更 | 変えない | `since` を決めて `fetch_fresh_all` を打ち、`fresh_rows` の行と `unknown` で `choose("start", …)` を呼ぶ。取れなかった名前があれば画面に 1 行出す |

- `_initial`
  - 事前条件: `self._inputs(now, True)` の候補（`inputs.candidates()`）から取る名前を決める（起動できない名前は取らない）
  - 副作用: 使用率の API（`fetch_fresh_all`）・画面の 1 行（`self._say`）・ラッパーのログの `account_choice` の行に `unknown` を足す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_initial` | 一部が取れない | 上の表 | `Fresh.error` | 既定値で続ける（最後に回す） | `ndf-relay: 使用率を取れなかった: <名前>（<符号>）、…。取れたアカウントを先に選ぶ` | — |
| `_initial` | すべて取れない | 同上 | 同上 | 既定値で続ける（明示か既定のログイン） | `ndf-relay: どのアカウントの使用率も取れなかった。<名前か既定のログイン> で起動する` | — |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_start` | 取れた候補があり、上限でない | 今の並び（内側 → 外側、明示、余裕）の後ろに `unknown` を名前の順で続ける |
| `_start` | 取れた候補がすべて上限で、`unknown` がある | `unknown` だけの並び（明示を先、残りは名前の順） |
| `_start` | 候補のすべてが `unknown` | 明示の名前のうち候補にあるもの → 無ければ `keep`（既定のログイン） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_start` | `unknown` が取れた名前の後に並ぶ | 明示の名前が `unknown` | すべて `unknown` で明示あり・明示なし |
| `_initial` | 記録では使えるが API で上限の名前を選ばない | 取れなかった名前が 1 件 | すべて取れない |
