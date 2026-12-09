# #4044 の詳細設計: 通常の起動と再起動も、実行中の行を持つレーンを数える

設計文書 [issue-4044-design.md](./issue-4044-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。言葉の意味は設計文書の「用語」にある。新設する関数が 13 個、シグネチャを変える関数が 4 つあるので、別ファイルにした。シグネチャを変えるのは `subcommand.call`・`hub.restart`・`store.open_existing`・`cli._outcome` である。パスは `plugins/ndf/` からの相対で書く（`docs/specifications/` で始まるパスはリポジトリの根から）。

## 地図

触るファイルだけを載せる（`*` は新設）。

```text
plugins/ndf/
├── src/ndf/domains/relay/
│   ├── hub.py
│   ├── cli.py
│   ├── seats.py *
│   └── subcommand.py
├── src/ndf/progress/
│   ├── plan/cli.py
│   ├── plan/run.py
│   ├── lane/launch.py
│   ├── lane/machine.py
│   └── store.py
├── contracts/limits/relay.seats.json *
├── contracts/schemas/io/lanes.args.schema.json
├── contracts/schemas/io/lanes.result.schema.json
├── docs/contracts/commands.md
├── skills/development-workflow/references/relay.md
└── tests/domains/relay/（test_relay_hub.py・test_relay_cli.py）
    tests/progress/（test_lane_machine.py・test_plan.py・test_store_sqlite.py）
docs/specifications/ndf-parallel-machine-plan-limit.md
```

依存の向きは一方向で、循環は無い。

- この設計では、リレーの側の import の向きを `domains/relay/cli.py` → `seats.py` → `subcommand.py` にする。計画の側とはプロセス（`ndf lanes seats`）でだけつなぐ
- 計画の側の向き（`plan/cli.py`・`plan/run.py` → `lane/machine.py` → `store.py`）は、これまでと変えない

`domains/relay` は `ndf.progress` を読み込まず、逆も読み込まない。パッケージごとに依存してよい先を定めた表（`src/ndf/checks/children.json`）の検査が、この読み込みを禁じる。そのためこの設計では、登録簿を頼む側（`ndf relay`）が自分のプロセスで読み、`ndf lanes seats` の標準入力へ渡す。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | 関数（新設 / 変更） |
| --- | --- | --- | --- | --- | --- |
| `src/ndf/domains/relay/hub.py` | 変更 | リレーハブの判定 | `hub_decide`・`registry` | `hub` | 変更: `restart`・`_spawn_admitted`・`handle` |
| `src/ndf/domains/relay/cli.py` | 変更 | `ndf relay` の頼む側 | `hub`・`seats` | `cli` | 新設: `_lane_seats` / 変更: `_hub`・`_outcome` |
| `src/ndf/domains/relay/seats.py` | 新設 | レーンの名前を読んで型にする | `subcommand` | `Seats` | 新設: `read` |
| `src/ndf/domains/relay/subcommand.py` | 変更 | NDF のサブコマンドを打つ | `identity` | `subcommand` | 変更: `call` |
| `src/ndf/progress/plan/cli.py` | 変更 | `ndf lanes` のサブコマンド | `machine`・`launch` | `cli` | 新設: `_cmd_seats` / 変更: `parser`・`_dispatch` |
| `src/ndf/progress/lane/launch.py` | 変更 | ラッパーの一覧を読む | — | `launch` | 新設: `by_name` / 変更: `wrappers` |
| `src/ndf/progress/lane/machine.py` | 変更 | マシンの数え方と計画の索引 | `launch`・`store` | `PlanPlace`・`Seated` | 新設: `read_indexed`・`machine_seats`・`_read_within` / 変更: `index_plan`・`indexed`・`read_peer`（中身だけ） |
| `src/ndf/progress/plan/run.py` | 変更 | レーンの起動 | `machine`・`store` | `run` | 新設: `_place` / 変更: `launch_lane`・`_relaunch` |
| `src/ndf/progress/store.py` | 変更 | ステートマシンの DB の保存 | `durable`・`durable_locks` | `store` | 新設: `index_url`・`indexed_url`・`_pg_pinned`・`_pg_index`・`_readonly_engine`・`_try_shared` / 変更: `open_existing` |
| `contracts/limits/relay.seats.json` | 新設 | レーンの名前を読む秒の上限 | — | — | — |
| `contracts/limits/parallel-run.touches.json` | 変更 | 索引の計画を同時に読む件数（`count`）を足す | — | — | — |
| `contracts/schemas/io/lanes.args.schema.json` | 変更 | 引数の規約（生成） | — | — | — |
| `contracts/schemas/io/lanes.result.schema.json` | 変更 | 結果の規約 | — | — | — |
| `docs/contracts/commands.md` | 変更 | サブコマンドの一覧（生成） | — | — | — |
| `skills/development-workflow/references/relay.md` | 変更 | リレーの手順書 | — | — | — |
| `docs/specifications/ndf-parallel-machine-plan-limit.md` | 変更 | 確定仕様 | — | — | — |

`hub.py`・`cli.py`・`machine.py` の先頭の説明文（モジュールの docstring）も、この設計の振る舞いに合わせる。

## リレーハブ

満たす決定: 決定 1、決定 5、受け入れ条件 1、2、3、5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_spawn_admitted` | `domains/relay/hub.py` | 変更 | 変えない | `held` にある名前の通常の起動を断る。本数の上限を確かめるときは、起動の種類によらず要求の `held` を渡す |
| `restart` | 同上 | 変更 | `restart(ctx: Context, req: Mapping[str, Any]) -> Outcome`（今は `name: str`） | 要求の `held` を数えて上限を判定してから、止めて起動する |
| `handle` | 同上 | 変更 | 変えない | `restart` へ要求をそのまま渡す |

- `_spawn_admitted`
  - 通常の起動は、要求の種類が `spawn` のもの（`replacing` が偽）である
  - `not replacing and name in _held(req)` なら断る。順序は `target and not replacing` の判定の次で、`seated` と本数の判定より前にする
  - 本数の判定は `_over_cap(ctx, running, name if replacing else None, _held(req))` にする。通常の起動は対象が無いので、`held` から名前を除かない
  - 事後条件: 断るときは tmux を起動せず、登録簿を書き換えない
- `restart`
  - `name` は `str(req["name"])` で取り、本数の判定を `_over_cap(ctx, running, name, _held(req))` にする
  - 判定の順（登録簿の有無、バージョンの混在、本数）と、止める条件の `target` は変えない

`_over_cap` と `hub_decide` は変えない。対象（置き換えか再起動で、止めてから起動し直すラッパー）は、次の仕組みで本数から 1 回だけ引かれる。`_over_cap` は `held` の側からだけ対象を除き、動いているラッパーとの和集合を数える。対象が動いていれば和集合に残るので、`hub_decide.others_running` が 1 本引く。対象が止まっていれば和集合に入らないので、何も引かない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_spawn_admitted` | 通常の起動の名前がレーンの名前 | 実行中の行を持つレーンを通常の起動で起動しようとした | `name in _held(req)` | 呼び出し元へ返す | `cause: refused`、「<名前> は実行中の行を持つレーンのラッパー。`ndf relay restart <名前>` で起動し直す」。結果に `items` は無い | 何も変えていない。登録簿に項目がある名前は `restart` で起動する。登録簿に項目が無い名前は `restart` も `invalid` になる。この場合は手で操作せず、そのレーンで次に続きを起動するときに、起動の許可を通して起動される（`run._retry_without_seat`） |
| `_spawn_admitted`・`restart` | 数が上限に収まらない | 動いているラッパーと `held` の和集合が上限に達した | `_over_cap` | 呼び出し元へ返す | `cause: refused`、`items` に `{"refusal": "max-named", "running", "cap"}` | 対象を止めない。上限を上げるか落ちたレーンを中止して打ち直す |
| `restart` | 要求に `name` が無い | 壊れた要求 | `KeyError` | 今のとおり `_handle_file` が結果にする | `cause: invalid` | 後ろの要求は処理する |

`held` が無い要求（名前を読めなかった頼む側、旧いバージョンの頼む側）では、`_held` が空を返し、今の数え方になる。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_spawn_admitted` | `held` に無い名前の通常の起動は、空きがあれば通る | 上限 N で、N−1 本が動き、`held` に止まったレーンが 1 本ある。このとき別の名前の通常の起動は `running: N` で断る。続けて止まったレーンの `--seated` が通り、動くのは N 本 | 空きがあっても `held` の名前は断り、登録簿の `seat` が変わらない。その後の同じシートの `--seated` が通る |
| `restart` | 対象が `held` にあれば除いて数えて通る | 上限 N で、対象を含めて N 本が動き `held` にも対象があれば通る。止まった別のレーンが `held` に 1 本あれば断る | 止まっている別の名前の `restart` は、上限に達していれば断る |

振る舞いが変わるので、現状固定テスト `test_a_restart_ignores_held_names_in_the_request`（`tests/domains/relay/test_relay_hub.py`）は書き替える。置き換えの起動と続きの起動の既存のテストは変えない。

## ndf relay の頼む側

満たす決定: 決定 2、決定 4、決定 5、受け入れ条件 1、2、4、5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_lane_seats` | `domains/relay/cli.py` | 新設 | `_lane_seats(ctx: hub.Context) -> tuple[Optional[list[str]], list[str]]` | 要求の `held`（読めなければ None）と、結果の `warnings` に載せる文を返す |
| `_hub` | 同上 | 変更 | 変えない | 通常の起動と再起動の要求に `held` を載せ、警告を `_outcome` へ渡す |
| `_outcome` | 同上 | 変更 | `_outcome(got: hub.Outcome, warnings: Sequence[str] = ()) -> int` | 結果 JSON に `warnings` を足す |

- `_lane_seats`
  - 事後条件: 1 回の呼び出しで `hub.listing(ctx)` を 1 回、`seats.read` を 1 回だけ呼ぶ。名前が 0 件なら `held` は空の配列にする（None にしない）
  - 副作用: 登録簿とラッパーの状態ファイルを読み、`ndf lanes seats` のプロセスを 1 本起動する
- `_hub`
  - `_lane_seats` を呼ぶのは、次のどちらかのときだけである（`--seated` は `--replace` を要する）
    - `args.action == "restart"`
    - `args.action == "spawn"` で `--replace` が無い
  - 置き換えの起動は今のとおり引数の `--held` を載せ、続きの起動・`stop`・`ls` は何も足さない。続きの起動に載せないのは、ハブが続きの起動では本数を判定せず（`_spawn_admitted` は `_seated_ok` だけを通す）、`held` を使わないためである
- `_outcome`: `_lane_seats` が返した `warnings` を、成功の結果と停止の結果の両方に載せる。`warnings` が空なら、`result.result` が結果に `warnings` の欄を作らない

`--held` が `--replace` を要する規則（`_spawn_flags_error`）は変えない。通常の起動の `held` は、このコマンドの中だけで作る。

### 異常系の処理

どの失敗でも要求は書き出し、起動の可否と終了コードはハブの判定が決める。

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_lane_seats` | 登録簿を読めない | 状態の保存先の誤り | `hub.listing` の `RegistryError` | `held` を載せずに続ける（`seats.read` は呼ばない） | `warnings` に理由 1 行 | 原因を直した次の起動から数える |
| `_lane_seats` | レーンの名前を読めない | 下の「名前の読み」の失敗 | `Seats.names` が None | `held` を載せずに続ける | `warnings` に `Seats.note` | 同上 |
| `_lane_seats` | バージョン 1 の索引がある | プラグインの更新の直後 | `Seats.legacy` が 1 以上 | 読めた名前を載せて続ける | `warnings` に「バージョン 1 の索引の計画 <数> 件を数えていない（その計画の次の起動の許可で書き直される）」 | その計画の次の起動の許可で索引が書き直され、この警告は出なくなる |
| `_lane_seats` | バージョン 1 の件数を読めない | 結果の形の食い違い | `Seats.legacy` が None | 読めた名前を載せて続ける | `warnings` に「サブコマンド lanes seats の metrics.legacy を読めない（バージョン 1 の索引の計画を数えたか分からない）」 | 導入を直す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `relay.seats` | 設定値（上限の設定） | `contracts/limits/relay.seats.json`（`read_by` は `ndf.domains.relay.cli`） | `seconds` 30 |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_outcome` | 上の表の警告の行 | 結果 JSON の `warnings` | DB の接続先、登録簿の一覧の中身 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_lane_seats` | `cli._pending_read`、`hub.listing` | `domains/relay/cli.py` を通読 | `hub.listing` は使う。`_pending_read` は待ちの一覧だけを読むので使えない |

### 単体テストの観点

`seats.read` を差し替えて確かめる（`tests/domains/relay/test_relay_cli.py`）。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_lane_seats` | 読めた名前が `held` になる | 名前 0 件は空の配列。`legacy` が 0 なら警告なし、1 以上ならバージョン 1 の行が 1 行 | 登録簿を読めない・名前を読めないときは `held` なしで警告 1 行。`legacy` が None なら名前を載せて警告 1 行 |
| `_hub` | 通常の起動と再起動の要求に `held` が載り、読み取りは 1 回 | `--replace`・`--seated`・`stop`・`ls` では読まず、`--seated` の要求に `held` が無い | 名前を読めなくても要求を書く |
| `_outcome` | 成功と停止の両方に `warnings` が載る | 空なら `warnings` のキーが無い | — |

## 名前の読み

満たす決定: 決定 2、決定 4、受け入れ条件 4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `read` | `domains/relay/seats.py` | 新設 | `read(plugin_root: Path, timeout: float, listed: list[dict[str, Any]], runner: Any = subprocess.run) -> Seats` | `ndf lanes seats` を 1 回打ち、名前とバージョン 1 の件数を返す |
| `call` | `domains/relay/subcommand.py` | 変更 | `call(plugin_root, args, timeout, runner=subprocess.run, cwd=None, stdin: Optional[str] = None) -> Called` | `stdin` があれば `runner` へ `input=stdin` で渡す |

- `read`
  - `subcommand.call(plugin_root, ["lanes", "seats"], timeout, runner, stdin=json.dumps(listed))` を打つ
  - `items` の要素のうち、オブジェクトで `name` が空でない文字列のものを名前にする
  - `metrics.legacy` は、0 以上の整数（真偽値を除く）のときだけ `legacy` に入れる
  - 副作用: 子プロセスを 1 本起動する
- `call`: `stdin` が None なら `input` を渡さない。今の呼び手（`pending.read`・`lane_question`）は変えない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `call` | 打てない・時間内に返らない | 壊れた導入、`relay.seats` の超過 | `OSError`・`TimeoutExpired` | 呼び出し元へ返す | `note`「サブコマンド lanes seats を打てない: …」 | 読むだけなので何度打ってもよい |
| `call` | 終了コードが 0 以外、結果の `status` が `ok` でない | 計画の DB の誤り、サブコマンドの無い導入 | 結果 JSON の最後の行 | 呼び出し元へ返す | `note`「サブコマンド lanes seats の結果を読めない（終了コード <数>）: …」 | 同上 |
| `read` | 結果の `items` が配列でない | 結果の形の食い違い | 型の確認 | 呼び出し元へ返す（`names` は None、`legacy` は None） | `note`「サブコマンド lanes seats の items が配列でない」 | 導入を直す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Seats` | 型（`NamedTuple`）: `names: Optional[tuple[str, ...]]`、`note: str`、`legacy: Optional[int]` | `domains/relay/seats.py` | — |

`names` が None なのは読めなかったときだけで、そのとき `legacy` も None にする。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read` | `pending.read`、`subcommand.call` | `domains/relay/pending.py`・`subcommand.py` を通読 | `subcommand.call` を使う。形は `pending.read` に合わせる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read` | `items` の `name` が名前になり、`runner` は 1 回で `input` に登録簿の一覧が載る | 0 件は空の組。`legacy` の 0 は 0 のまま | 終了コード 0 以外・時間切れ・`items` が配列でないと `names` が None。`legacy` が無い・負・数でない・真偽値なら `legacy` だけが None |
| `call` | `stdin` を渡すと `input` になる | `stdin` が None なら `input` を渡さない | 今の失敗の扱いのまま |

## サブコマンド ndf lanes seats

満たす決定: 決定 2、決定 3、受け入れ条件 1、2、3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_cmd_seats` | `progress/plan/cli.py` | 新設 | `_cmd_seats(stdin: Optional[TextIO] = None) -> dict[str, Any]` | 標準入力の登録簿の一覧から、結果 JSON を作る |
| `parser` | 同上 | 変更 | 変えない | 引数の無いサブコマンド `seats` を足す |
| `_dispatch` | 同上 | 変更 | 変えない | `seats` はチェックアウトの保存先を求める前に返す |
| `by_name` | `progress/lane/launch.py` | 新設 | `by_name(items: Any) -> Optional[dict[str, dict[str, Any]]]` | `ndf relay ls` の `items` を名前で引ける形にする（配列でなければ None） |
| `wrappers` | 同上 | 変更 | 変えない | 組み替えを `by_name` に任せる（振る舞いは変えない） |

- `_cmd_seats`
  - 事前条件: 標準入力に JSON の配列がある。`stdin` が None なら呼んだ時点の `sys.stdin` を読む
  - 事後条件
    - `items` は `Seated.names` の名前の昇順の `{"name": <名前>}`
    - `metrics.unreadable` は読めない計画を識別する文字列（`<作業ディレクトリ>:<計画の名前>`）の配列
    - `metrics.legacy` は 0 でも必ず置く
  - 副作用: 子プロセスを 1 本も起動しない（`launch.wrappers` と Git を呼ばない）
  - 要素を文字列にしないのは、共通の結果の規約が `items` の要素をオブジェクトに限るためである。文字列にすると `result.emit` は `stopped` に置き換える
- `_dispatch`: `_BEFORE_STORE` の確認の次に `if a.action == "seats": return _cmd_seats()` を置く。作業ディレクトリから保存先を求める処理（`_where`）と、計画を監視する見守りプロセスの確認を通らないので、Git の外の作業ディレクトリから打てる

結果の形は次のとおりである。

```json
{"tool": "lanes", "status": "ok", "summary": "実行中の行を持つレーンのラッパー: 1 本",
 "items": [{"name": "<ラッパーの名前>"}], "metrics": {"unreadable": [], "legacy": 0}}
```

`lanes.result.schema.json` は `metrics` に `unreadable`（文字列の配列）と `legacy`（整数）を、`items` の項目に `name` を足す。どちらも `additionalProperties` が偽なので、足さないと検査に通らない。`lanes.args.schema.json` と `commands.md` は `ndf check --write-spec` で作り直す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_cmd_seats` | 標準入力が端末 | 手で打った | `stdin.isatty()` | 止める（読まずに返し、待たない） | `stopped`（`invalid`）「登録簿の一覧を標準入力に渡す」 | 何も変えない |
| `_cmd_seats` | 一覧が JSON でない・配列でない | 頼む側の誤り | `json.load` の `ValueError`、`by_name` が None | 止める | 同上 | 同上 |
| `_cmd_seats` | 一部の計画を読めない | 下の「マシンの数え方」の失敗 | `Seated.unreadable` | 読めた分で続ける | `status: ok`、`metrics.unreadable` | 読めるようになった次の呼び出しから数える |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_cmd_seats` | `launch.wrappers`、`status_view` の数え方 | `grep -rn "machine_plans\|launch.wrappers" src` | 使えない（`launch.wrappers` と `status_view` はどちらも自分の計画が要る。`wrappers` は `ndf relay ls` のプロセスも起動する） |
| `by_name` | `launch.wrappers` の組み替え | `progress/lane/launch.py` の `wrappers` を読んだ | その中身を切り出して両方で使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_cmd_seats` | 索引の計画の名前を返し、`result.emit` に通しても `ok` のままで `lanes.result.schema.json` に合う。その出力を `seats.read` が同じ名前に読む | 名前 0 件・索引 0 件でも `legacy: 0`。索引の計画 3 件を読む間、`subprocess.run`・`subprocess.Popen` が 0 回 | 端末・JSON でない・配列でないは `stopped`（`invalid`） |
| `_dispatch` | Git の外の作業ディレクトリから通る | — | — |
| `by_name` | `name` を持つ行を名前で引ける | 空の配列は空の辞書。`name` の無い要素は飛ばす | 配列でなければ None（`wrappers` の既存のテストは変えない） |

## マシンの数え方

満たす決定: 決定 3、決定 6、受け入れ条件 1、2、3、5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `read_indexed` | `progress/lane/machine.py` | 新設 | `read_indexed(place: PlanPlace, environ: Mapping[str, str] = os.environ, until: Optional[float] = None) -> PlanLanes` | 索引の 1 件の計画を、Git を起動せず読み取り専用で読む |
| `machine_seats` | 同上 | 新設 | `machine_seats(listed: Mapping[str, Mapping[str, Any]], until: Optional[float] = None) -> Seated` | 索引の計画を読み、実行中の行を持つレーンの名前を作る |
| `index_plan` | 同上 | 変更 | 変えない | 索引をバージョン 2 の形で書く |
| `indexed` | 同上 | 変更 | 変えない | バージョン 2 の `store_root` と `db` も返す |
| `_place` | `progress/plan/run.py` | 新設 | `_place(spec: Mapping[str, Any]) -> machine.PlanPlace` | 起動の値から、索引に書く所在を作る |
| `launch_lane`・`_relaunch` | 同上 | 変更 | 変えない | `PlanPlace` を `_place` で作る |

- `read_indexed`
  - `place.store_root` か `place.db` が None なら、開かずに `readable` が偽の `PlanLanes` を返す
  - `store.indexed_url(place.db, environ)` が None なら、同じく開かない
  - 計画ごとの締め切りは、触る場所の判定がほかの計画 1 件に使う予算（`store.budget(url, peer_wait)`。`peer_wait` は `parallel-run.touches` の値）である。呼び出し全体の締め切り `until` があれば、早いほうを使う。締め切りを過ぎていれば開かない
  - 開けるときは、索引の保存先と解いた接続先から `PeerSource` を作り、`read_peer` と共通の読み取り処理 `_read_within(..., read_only=True)` で読む。この処理は `store.open_existing` を計画ごとの締め切りと `keep=False` で開き、読み終えたら保存先のロックを解放する
  - 開いた中では `read_view(conn, place.plan_id)` だけを読み、`lanes_of` を返す。`read_peer` と違い、更新の検知に使う事象の番号（`last_seq`）は読まない。`store.default_url` は評価しない
  - 読めない計画の鍵は `f"{place.cwd}:{place.plan}"` で、`read_lanes` と同じ形にする
- `machine_seats`
  - `indexed()` を 1 回だけ呼び、`plan_id` ごとに 1 回 `read_indexed` で読む
  - 計画どうしの読みは独立しているので、スレッドのプールで同時に読む。同時に読む件数の上限は `parallel-run.touches` の `count` である。接続を待つ計画があっても、ほかの計画の読みは先に進む
  - `until` を受けたら、すべての `read_indexed` へそのまま渡す
  - 名前は `held_seats(plans, "")` で作る。自分の計画が無いので、除く名前は無い
  - `discover(listed)` は、登録簿で役が conductor の項目から、計画の所在 `(cwd, plan)` を集める。索引に無い所在は読まずに `unreadable` に載せる。読むには計画の ID が要り、ID を求めるには Git の起動が要るためである
  - `legacy` は、上で 1 回呼んだ `indexed()` の結果のうち `store_root` か `db` が None の件数である
- `index_plan`: 本文に `store_root` と `db` を足し、`INDEX_VERSION` を 2 にする。本文が違えば書き直すので、バージョン 1 の索引は次の起動の許可でバージョン 2 になる
- `indexed`: `store_root` が文字列でないとき、`db` が `url`（文字列）と `exact`（真偽値）を持たないときは、その項目を None にする。`_read_index` の検査は `plan_id`・`cwd`・`plan` のままで、バージョン 1 も読む
- `_place`: 次の値を返す。耐久ワークフローのプロセスの中で呼ぶので、相対の SQLite の URL は、DB を開いたときと同じ作業ディレクトリから解ける

```python
PlanPlace(spec["plan_id"], spec["cwd"], spec["plan"], spec["root"], store.index_url(spec["url"]))
```

`machine_plans`・`read_lanes`・`lanes_of`・`held_seats`・`admitted` は変えない。起動の許可は `plan_id`・`cwd`・`plan` だけを使うので、バージョン 1 の索引の計画も今のとおり数える。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_indexed` | バージョン 1 の索引 | 更新の後、その計画の起動の許可がまだ | `store_root` か `db` が None | 呼び出し元へ返す（読めない計画） | `unreadable` と `legacy`。頼む側の `warnings` に 1 行 | 次の起動の許可が書き直す |
| `read_indexed` | 接続先を解けない | 頼む側に同じ `NDF_PROGRESS_DB` が無い、相対パスの SQLite、起動した側でホストか DB 名が決まらなかった PostgreSQL | `indexed_url` が None | 同上 | `unreadable` | 計画と同じ `NDF_PROGRESS_DB` を渡す |
| `read_indexed` | DB を読めない | チェックアウトか DB が無い、表のバージョンが違う、バックアップからの復元（`ndf progress restore`）の実行中、接続の失敗 | 今の `_UNREADABLE` の例外 | 同上（`indexed_url` の呼び出しも同じ `try` に入れる） | `unreadable` | DB もファイルも作らない。次の呼び出しで読み直す |
| `read_indexed` | 1 件の計画の読みが、計画ごとの締め切りに届く | 届かないホスト、応答の遅い DB | `StoreBusy`（`_UNREADABLE` に入る） | その計画だけを読めない計画にし、ほかの計画の集計は続ける | `unreadable` | 次の呼び出しで読み直す |
| `read_indexed` | 呼び出し全体の締め切り `until` を過ぎている | 前の計画の読みが長引いた | 開く前の時刻の比較 | 開かずに読めない計画にする | `unreadable` | 同上 |
| `machine_seats` を呼ぶ側 | サブコマンド全体が返らない | 計画ごとの締め切りでは止まらない待ち | `seats.read` の時間切れ | 全体を読めなかった扱いにする | 頼む側の `warnings` に「打てない」の行 | その回はどの計画も数えない |
| `index_plan` | 索引を書けない | ファイルシステムの誤り | `OSError`（今のとおり `admitted`） | 呼び出し元へ返す（起動しない） | 起動のステップの失敗 | 次の周回で打ち直す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `PlanPlace.store_root` | 型の項目 `Optional[str]` | `progress/lane/machine.py` | None |
| `PlanPlace.db` | 型の項目 `Optional[Mapping[str, Any]]`（`{"url": str, "exact": bool}`） | 同上 | None |
| `Seated` | 型（`NamedTuple`）: `names: tuple[str, ...]`、`unreadable: tuple[str, ...]`、`legacy: int` | 同上 | — |
| `INDEX_VERSION` | 定数 | 同上 | 2 |
| `parallel-run.touches` の `count` | 上限の設定 | `contracts/limits/parallel-run.touches.json` | 4（`machine_seats` が同時に読む計画の数） |

`PlanPlace` の足す 2 項目は省けるので、3 項目で作る既存の呼び出しはそのまま動く。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `index_plan`（起動の許可）と `machine_seats`（頼む側） | 索引のファイル | 取らない。書き込み側は一時ファイルからの改名で置き換えるので、読み込み側は書く前か後の中身を読む | 読むだけ |
| `unindex_plan`（耐久ワークフローの終わり）と `machine_seats` | 索引のファイル | 取らない。消えたファイルは `_read_index` が飛ばす | 同上 |
| 行を始める起動と `machine_seats` | 計画の実行中の行 | 取らない。読んだ後に始まった行は数え落としうる（設計文書の決定 7 の (b)） | この設計では扱わない。手動の起動の判定中に別の起動が割り込まないように順番にすることは、別の課題（https://github.com/devbasex/ai-plugins/issues/4103 ）が扱う |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read_indexed` | `read_lanes`、`read_peer` | `progress/lane/machine.py` を通読 | `read_lanes` は使えない（Git で保存先と ID を解き、`open_store` で開く）。`read_peer`（#4997）・`lanes_of`・`_UNREADABLE` を使う |
| `machine_seats` | `machine_plans`、`held_seats`、`discover` | 同上 | `held_seats`・`discover` を使う。`machine_plans` は `read_lanes` を呼ぶので使えない |
| `_place` | `PlanPlace` を作る 2 か所 | `grep -n "PlanPlace" src/ndf/progress/plan/run.py` | 2 か所で同じ引数になるので 1 つにする |

PR https://github.com/devbasex/ai-plugins/pull/4997 （計画が重なりを判定する「触る場所」をファイル単位にする実装）は、ほかの計画の読み方も変える。`store.open_existing` に締め切りの引数を足し、`machine.py` にほかの計画を読む関数 `read_peer` を足す。この PR が先にマージされたら、`read_indexed` は別の読み方を作らず、その `open_existing` と `read_peer` を土台にする（設計文書の「影響と危険」）。

#4997 は 2026-12-01 に main へマージされた。そのため `open_existing` は `open_existing(url, root, deadline=None, keep=True, read_only=False)` の 1 つにまとめ、読み取り専用の SQLite も #4997 の `_sqlite_existing` の流れで開く（実ファイルを先に確かめ、保存先と `<実ファイル>.lock` の共有のロックを待たずに取り、`mode=ro` で開いて `BEGIN` で始める）。`read_peer` と `read_indexed` は、DB を開いて締め切りの中で読む部分（`_read_within`）を共有する。`_read_within` は `open_existing` を `keep=False` で開き、`read_only` を渡す。`read_peer` は書き込みのできる通常の開き方で、更新の検知に使う事象の番号も読む。`read_indexed` は読み取り専用で開き、畳み込みだけを読む。索引から読む計画 1 件につき `SELECT MAX(seq)` をレーンの数 + 1 回増やさないためである。締め切りに届いた読み（`StoreBusy`）は `_UNREADABLE` に入るので、その計画だけが読めない計画になる。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_indexed` | 頼む側に `NDF_PROGRESS_DB` が無くても、別の DB を指していても、索引の `db` の DB を読む。事象の番号は読まない | 承認や回答を待つ行も実行中に数える | バージョン 1・解けない接続先は開かない（`open_existing` の呼び出し 0 回）。DB の無い保存先は読めない計画になり、ファイルを作らない。全体の締め切りを過ぎていれば開かない |
| `machine_seats` | 両方が読める計画で、起動の許可の `held_seats` と同じ名前になる。独立した計画を同時に読み、`until` を各計画へ渡す | `indexed` は 1 回、同じ `plan_id` は 1 回だけ読む。索引 0 件は空 | 登録簿の conductor の行にだけある計画は `unreadable` で、名前に含めない |
| `index_plan`・`indexed` | バージョン 2 で書き、読み戻せる。同じ中身は書き直さない | 相対の SQLite の URL は実ファイルの絶対パスで残る。バージョン 1 は起動の許可が数え、次の許可でバージョン 2 になる | `db` の形が違えば None。認証情報がファイルに無い |
| `_place` | 行を始める起動と、シートが無い続きの起動の打ち直しが、同じ形の索引を書く | — | — |

## ステートマシンの保存

満たす決定: 決定 3、受け入れ条件 1、3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `index_url` | `progress/store.py` | 新設 | `index_url(url: str, environ: Mapping[str, str] = os.environ) -> dict[str, Any]` | 索引に書く接続先 `{"url", "exact"}` を、起動した側の環境で確定させ、認証情報を除いて作る |
| `indexed_url` | 同上 | 新設 | `indexed_url(db: Mapping[str, Any], environ: Mapping[str, str]) -> Optional[str]` | 索引の接続先から、開いてよい URL を解く |
| `open_existing` | 同上 | 変更 | `open_existing(url: str, root: Path, read_only: bool = False) -> Store` | `read_only` なら、読み取り専用で開き、書き込み中の接続も、バックアップからの戻し（`ndf progress restore`）の終わりも待たない |
| `_readonly_engine` | 同上 | 新設 | `_readonly_engine(path: Optional[Path], url: str) -> sa.Engine` | SQLite と PostgreSQL の読み取り専用の Engine を作る |
| `_try_shared` | 同上 | 新設 | `_try_shared(path: Path) -> IO[str]` | ロックのファイルを共有で待たずに取る |

- `index_url`
  - SQLite: `durable.SQLITE_PREFIX` に `sqlite_path(url)` の実ファイルのパスを続けた URL で、`exact` は真
  - `environ` は索引を書くプロセス（起動の許可）の環境である。読む側の環境は使わない
  - PostgreSQL: 接続を開くプロセスが違えば `PGHOST` などの値も変わるので、計画を起動した側で接続先を確定させる（`_pg_pinned`）
    - URL にもクエリ（`host`・`port`・`user`・`dbname`）にも無いホスト・ポート・ユーザー・DB 名を、`environ` の `PGHOST`・`PGPORT`・`PGUSER`・`PGDATABASE` で補う。補った値はクエリに入れる（ソケットのディレクトリを URL のホスト欄に入れると、読み直すと DB 名の一部になる。PR 5080 の r4-4）
    - ホストが 1 つで、ポートがどこにも無ければ、クエリに `port=5432`（libpq の既定）を入れる（読む側の `PGPORT` で変わらないように。r4-3）。ホストが複数なら SQLAlchemy が `port` を必ず明示して渡すので、補わない
    - `PG_VERIFY` のキー（`sslmode`・`sslrootcert`・`channel_binding`・`hostaddr`・`service` など、サーバーの検証と接続先の選び方を決める秘密でない設定）が無ければ、`environ` の対応する変数（`PGSSLMODE` など）で補う（r4-2）
    - ホストか DB 名が決まらなければ補わずに書き、`indexed_url` が開かない
  - PostgreSQL: そのうえで、パスワードと、`PG_QUERY_KEYS`（接続先の 4 つのキーと `PG_VERIFY` のキー）に無いクエリを除く（`_pg_index`）。自由形式のクエリ（`options` など）は認証情報を持ちうるので残さない（PR 5080 の r3-1）。除いたものが無ければ `exact` は真
  - URL は `sa.engine.URL.create(...)` で組み直し、`render_as_string(hide_password=False)` で文字列にする。`URL.set(password=None)` はパスワードを除かないので使わない（SQLAlchemy で確かめた。2026-12-01）
  - 事後条件: 返す値に認証情報が無い。同じ接続先の URL は、クエリの順が違っても同じ文字列になる
- `indexed_url`
  - SQLite の `db["url"]` のファイルのパスが絶対パスでなければ None（`sqlite_path` に渡すと、呼んだ側の作業ディレクトリで解けてしまう）
  - PostgreSQL の `db["url"]` にホストか DB 名が無ければ None（起動した側で確定できなかった接続先は、頼む側の環境で別の DB に解けてしまう）
  - `exact` が真なら `db["url"]`。`environ` では補わない
  - `environ` は索引を読むプロセス（頼む側）の環境である。使うのは、次の `exact` が偽のときだけである
  - `exact` が偽なら、`environ` の `NDF_PROGRESS_DB` を `environ` で補い（`_pg_pinned`）、除いた値（`_pg_index`）を `db["url"]` と比べる。一致し、かつ除いたキーがどれも `PG_SAFE_DROP`（パスワード・`sslpassword`・クライアント証明書・`application_name` など、サーバーの検証を変えないキー）にあるときだけ、補った値（認証情報を含む）を返す。ほかは None
- `open_existing`
  - `read_only` が偽なら今のまま
  - 真でも、保存先の形・実ファイルの有無・表のバージョンの確認は、今と同じ 1 か所のコードを通り、同じ例外になる
  - SQLite は、実ファイルがあることを確かめてから、次の順に `_try_shared` でロックを取り、`Store.stack` に持たせる
    1. `state.lock`（`durable_locks.store_lock_path(root)`）
    2. `<実ファイル>.lock`
  - その後の `durable.hold_existing_store(root)` は、同じプロセスが共有ロックを持つので待たない
- `_readonly_engine`
  - SQLite: `creator` で `sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=0)` を開き、`isolation_level = None` にして、`begin` で `BEGIN`（DEFERRED）を打つ。`PRAGMA journal_mode` は打たない
  - PostgreSQL（`path` が None）: `durable.sa_url(url)` で開き、`begin` で `SET TRANSACTION READ ONLY` を打つ
- `_try_shared`
  - 既にあるロックのファイルを読み取りで開く（`durable.open_lock_file` は追記で開いてファイルを作るので使わない。PR 5080 の r3-5）。開けなければ `StoreNotReady`
  - `durable_locks.try_flock(handle, fcntl.LOCK_SH)` が偽なら、閉じて `durable.StoreInUse`

`open_store`・`transaction`・`db_lock`・`_sqlite_engine` と `core/durable.py` は変えない。

SQLite の読み取り専用の挙動は、2026-12-01 に SQLite 3.46.1 で確かめた。

| 状態 | 結果 |
| --- | --- |
| 別の接続が `BEGIN IMMEDIATE` で書き込み中 | 確定済みの行を待たずに読める |
| すべての接続が閉じた後 | 読める。`-wal` と `-shm` のファイルが作られる（DB の本体と表は変わらない） |
| `-wal` が残り `-shm` が無い（書き込み側のプロセスが落ちた後の形） | ディレクトリに書ければ読める |
| `-shm` が無く、ディレクトリに書けない | `attempt to write a readonly database` で読めない |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `index_url`・`indexed_url` | URL を読めない | 壊れた `NDF_PROGRESS_DB` か索引 | `sqlite_path` の `UnsupportedUrl`（`make_url` より先に呼ぶ） | 呼び出し元へ返す | 本文に URL を出さない | `read_indexed` は読めない計画にする |
| `open_existing` | 保存先か DB が無い、表のバージョンが違う | 消えたチェックアウト、移行の前 | 今の確認 | 呼び出し元へ返す | `StoreNotReady`・`StoreFormatNewer` | 何も作らず、ロックを放す |
| `_try_shared` | ロックのファイルが無い・開けない | DB の実ファイルだけが残ったチェックアウト | `open` の `OSError` | 呼び出し元へ返す | `StoreNotReady` | ファイルを作らない。読めない計画にする |
| `_try_shared` | 戻しがロックを排他で持つ | `ndf progress restore` の最中 | `try_flock` が偽 | 呼び出し元へ返す | `StoreInUse` | 待たない。次の呼び出しで読む |
| `_readonly_engine` | 読み取り専用で開けない | ディレクトリに書けず `-shm` が無い、権限が無い | `sqlite3.OperationalError` を `_translated` が包む | 呼び出し元へ返す | `StoreUnreachable`。ただし SQLite の例外の文言がロックの取り合い（`database is locked` など、`_translated` が今 `StoreBusy` に分ける文言）なら `StoreBusy` | 書き込み側の接続が開き直した後に読める |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `PG_QUERY_KEYS` | 定数 | `progress/store.py` | `PG_PINNED` のクエリのキー（`host`・`port`・`user`・`dbname`） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `index_url` | `command._without_userinfo`、`URL.render_as_string(hide_password=True)` | `progress/command.py` を読み、SQLAlchemy で組み直しを実行した | 使えない（前者は利用者名も除き、どちらも認証情報のクエリを残す） |
| `indexed_url` | `default_url` | `progress/store.py` を通読 | 使えない（呼んだ側の環境の値を無条件に返す） |
| `_readonly_engine` | `_sqlite_engine`、`durable.check_file` | 同上と `core/durable.py` | `_sqlite_engine` は書き込み用の開き方なので使えない。`mode=ro` の URI の作り方は `check_file` に合わせる |
| `_try_shared` | `db_lock`、`durable.store_lock`、`durable_locks.try_flock` | `grep -n "def lock\|def try_flock\|def store_lock" src/ndf/core/durable_locks.py` | `try_flock` を使う。`db_lock` と `store_lock` の共有は待つので使えない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `index_url` | SQLite は絶対パス、認証情報の無い PostgreSQL は `exact` が真。URL に無いホストと DB 名は `PGHOST`・`PGDATABASE` でクエリに補う。`PGSSLMODE` などの検証の設定もクエリに補って残す | 相対パス・シンボリックリンクは実ファイルになる。同じキーのクエリが 2 つでも落ちない。`sslpassword` を除く。ポートがどこにも無ければ `port=5432`。`PGHOST` のソケットのディレクトリはクエリの `host` に入る | 読めない URL は `UnsupportedUrl` |
| `indexed_url` | `exact` が真なら `db["url"]`（読む側の `PGPORT` で変わらない）。パスワードだけが違う同じ接続先は変数の値 | クエリの `host` だけが違う DB は None。頼む側の `PGHOST` で補うと別の接続先になる変数は None。`sslmode` などの検証の設定が索引と違う変数と、検証に関わるか分からないクエリを持つ変数は None | 変数が無い・相対パスの SQLite・ホストか DB 名の無い PostgreSQL は None |
| `open_existing`（`read_only=True`） | 書き込みを開いたままの接続があっても、確定済みの行を読む | 検査をした日時の目印が古い DB を読み取り専用で開いても、目印・バックアップ・表が変わらない | 表か実ファイルが無ければ `StoreNotReady` でファイルを作らない。戻しのロックがあれば待たずに `StoreInUse` |

接続先と開き方のテストは `tests/progress/test_store_sqlite.py`、索引を通した確認は `tests/progress/test_lane_machine.py` に置く。

## 確定仕様と手順書

満たす決定: 決定 6、決定 7、受け入れ条件 6

`docs/specifications/ndf-parallel-machine-plan-limit.md` は、次のセクションをこの設計の振る舞いに書き直す。

| セクション | 書き直す中身 |
| --- | --- |
| 構成要素と責務 | `machine.py` に `read_indexed`・`machine_seats`、`progress/plan/cli.py` の `ndf lanes seats`、`domains/relay/seats.py` の行、ハブが通常の起動と再起動も `held` を数えること、`relay.seats` を足す |
| 常に成り立つ条件 | 「起動の許可が数える数は、リレーハブが数える数以上」の行を、次の行に直す。レーンの名前と登録簿を読めたときは、起動の許可とリレーハブは同じ規則でレーンの集まりを作って数える。上限内を保つ保証を足す。成り立つ条件は決定 7 の (a)（実行中の行を持つ計画をすべて読めている）と (b)（読んでから判定するまでに、新しく行を持ったレーンが無い）である。超えた場合に数がどう変わるかと、超えた状態がいつ終わるかも書く |
| リレーハブの起動の判定 | `spawn`（`--replace` なし）と `restart` の本数の判定を、動いているラッパーと `held` の和集合に直す。通常の起動に指定した名前が、実行中の行を持つレーンの名前（`held`）に含まれるときは起動を断る、という手順を本文に足し、判定の表にも 1 行足す。最後の段落を、上限を超えうるのは、上限を下げた直後と、上の条件 (a)（計画を読めている）か (b)（読んだ後に新しい行が無い）を欠く場面だけ、に直す |
| マシンの計画の索引 | 下の形に直す |
| 外部連携 | `ndf lanes seats` の小見出しと結果の形を足す |
| エラー処理 | 名前を読めないとき（`held` を載せずに判定し、`warnings` に理由）と、`held` にある名前の通常の起動の行を足す |
| 既知の限界 | 「ハブより早く待つ」の行を消し、決定 7 の表の 8 行を「欠ける条件」の列を添えて足す |
| テスト観点 | この文書の「単体テストの観点」のうち、受け入れ条件を縛る行を足す |

索引の形は、次のように書く。

- 形は `{"version": 2, "plan_id", "cwd", "plan", "store_root", "db": {"url", "exact"}}`。`db.url` は、SQLite が実ファイルの絶対パスの URL、PostgreSQL が、起動の許可のプロセスの環境で補ったうえで、パスワードと、接続先とサーバーの検証を決めないクエリを除いた接続先である
- 起動の許可はバージョンによらず数える。`ndf lanes seats` はバージョン 1 を開かず、次の起動の許可がバージョン 2 に書き直す
- 確定仕様の今の記述 `{"version": 1, "cwd", "plan"}` は `plan_id` を欠いている。この記述も、この形へ直す

索引を消す条件を直す課題（https://github.com/devbasex/ai-plugins/issues/4051 。詳細設計は [issue-4051-design-detail.md](./issue-4051-design-detail.md)）も同じセクションを書き直す。#4051 の実装が先にマージされていれば、この課題の実装が、#4051 の足した索引の形の記述をバージョン 2 に直す。この課題の実装が先なら、#4051 の実装は索引を消す時点と条件の記述だけを足す。

`skills/development-workflow/references/relay.md` は、同時に動かす数の上限の段落に追記する。足すのは、`ndf relay spawn`・`restart` が実行中の行を持つレーンも数えることである。

用語集へ足す語は無い。
