# NDF が起動する会話と処理: 親の環境変数を、秘密も含めてそのまま受け継ぐ の詳細設計（#5591）

元の設計書は [design.md](./design.md) にある。決定の番号は設計書の「決定の記録」を、受け入れ条件の番号は要求仕様書（[requirements.md](./requirements.md)）を指す。

## モジュールマップ

この詳細設計では、次のファイルを新設・変更する（`*` は新設）。テストのファイルは各構成要素の「単体テストの観点」で指し、ここには載せない。

```text
plugins/ndf/
├── bin/
│   └── env_receive.py *            環境の受け取り（標準ライブラリだけ）
├── contracts/
│   ├── domains/env.json             環境変数の表
│   ├── domains/ndf-files.json       設定ファイルの保存先の表
│   └── schemas/ndf-settings/release.schema.json
├── docs/contracts/env.md            生成する文書
├── docs/contracts/ndf-settings.md   生成する文書
├── skills/
│   ├── development-workflow/references/{issue-trackers,relay,relay-background}.md
│   └── release/{schemas/release.schema.json,references/release-steps.md}
└── src/ndf/
    ├── __main__.py
    ├── adapters/{redmine,run_log}.py
    ├── checks/spec_render.py
    ├── domains/relay/{hub,tmux,registry,cli,session_env}.py
    ├── domains/relay/env_handoff.py *
    ├── domains/release/{ndf_settings,acceptance_record}.py
    ├── domains/records/{issues_entry,close_release}.py
    ├── domains/tickets/read.py
    └── progress/plan/keep.py
```

依存の向き: `hub` → `env_handoff`・`tmux`・`registry`・`session_env` の一方向で、`env_handoff` と `tmux` は互いを読まない。`env_handoff` は `bin/env_receive.py` をファイルのパスから読み込み、受け渡しの形（ヘッダーの長さ・応答のバイト）だけを使う。`env_receive.py` は `ndf` のパッケージを読まない。`checks/spec_render.py` は `session_env` と `keep` の定数と関数を読む（`checks` は層の外にあり、今も `domains.settings` を読んでいる）。循環は無い。

分け方の理由: 受け取りの側は tmux のペインで `python -I` で動き、NDF の仮想環境も `ndf` のパッケージも読めない（決定 2）。そのため、受け渡しの形は `env_receive.py` だけが持ち、送る側の `env_handoff` はそのファイルを読み込んで同じ定数を使う。こうすると、受け渡しの形を 2 か所に書かずに済む（Value 8）。tmux を打つ処理は `tmux.py` だけに置き、ソケットの受け渡しは `env_handoff.py` に分ける。tmux のテストと受け渡しのテストを、互いの偽の部品なしで書けるようにするためである。起動の順序（ソケットを作る → レーンを止める → tmux を打つ → 受け渡す → 確かめる → 片付ける）と排他は、今も起動を組み立てている `hub.py` に置く。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/bin/env_receive.py` | 新設 | ペインで最初に動き、ソケットから受け取った環境で `bin/ndf` を exec する | 標準ライブラリ | モジュール | `main`・`parse_args`・`receive`・`pane_env`（新設） |
| `plugins/ndf/src/ndf/domains/relay/env_handoff.py` | 新設 | ソケットを置くディレクトリを決め、待ち受けを作り、環境を 1 回だけ渡す | `bin/env_receive.py`（ファイル） | `Listener`・モジュール | `handoff_dir`・`open_listener`・`Listener.close`・`deliver`・`receiver_path`・`pane_command`（新設） |
| `plugins/ndf/src/ndf/domains/relay/tmux.py` | 変更 | 所属先のソケットの絶対パスと最小の環境で tmux を打つ | `ndf.testing.slots`・`ndf.contracts.facts` | `Tmux`・`Started`・モジュール | `socket_path`・`minimal_env`・`attach_command`・`Tmux.on`・`Tmux.kill_id`・`Tmux.discard`（新設）、`Tmux.__init__`・`Tmux._run`・`Tmux.start`・`Tmux.has`（変更）、`new_session_args`（削除） |
| `plugins/ndf/src/ndf/domains/relay/hub.py` | 変更 | リクエストしたプロセスのリクエストだけを処理し、ソケットで環境を渡してレーンを起動する | `env_handoff`・`tmux`・`registry`・`session_env`・`account_registry` | `Context`・`Outcome`・モジュール | `lane_server`・`_owner_of`・`_triage`・`_settle_cleanups`・`_run_cleanup`（新設）、`submit`・`drain`・`spawn`・`restart`・`stop`・`_launch`・`_confirm`・`spawn_env`・`listing`（変更） |
| `plugins/ndf/src/ndf/domains/relay/registry.py` | 変更 | 登録簿の行の所属先と片付け中のマーカーのキーを持つ | — | モジュール | `mark_cleanup`・`clear_cleanup`・`cleanups`（新設） |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | 変更 | `ndf relay stop` の個別の停止で、所属先のサーバーを引いてからリクエストする | `hub` | モジュール | `_stop_one`（変更）、`hub_context`（呼ぶ引数を 1 つ足すだけ） |
| `plugins/ndf/src/ndf/domains/relay/session_env.py` | 変更 | Redmine のキーを外す行を消し、止める変数の一部を定数にする | `facts`・`account_registry` | モジュール | `child_env`・`metered_env`・`tool_env`・`with_launched_ndf`（変更）。定数 `PARTIAL_DROPS`・`SHARED_MARKS`・`RELAY_PIN`（新設） |
| `plugins/ndf/src/ndf/__main__.py` | 変更 | 起動の直後にキーを環境から取り除く呼び出しを消す | — | モジュール | 最上位の文だけ |
| `plugins/ndf/src/ndf/adapters/redmine.py` | 変更 | キーを使う時に環境から読む | `run_log` を読まなくなる | モジュール | `held_key`・`no_key_reason`（変更）、`take_key`・`keyed_start_hint`（削除） |
| `plugins/ndf/src/ndf/adapters/run_log.py` | 変更 | 伏せる値を環境と表と値の形だけから作る | — | モジュール | `secret_values`（変更）、`add_secret`（削除） |
| `plugins/ndf/src/ndf/domains/release/acceptance_record.py`・`domains/records/issues_entry.py`・`domains/records/close_release.py`・`domains/tickets/read.py` | 変更 | 停止理由の文から、ラッパーの会話向けの案内を外す | `redmine` | モジュール | 停止理由を組む関数（`keyed_start_hint` を呼ぶ 4 か所。シグネチャは変えない） |
| `plugins/ndf/src/ndf/domains/release/ndf_settings.py` | 変更 | リリースの手順へ渡す環境を許可リストで絞る | `ndf.testing.slots`・`git` | モジュール | `release_env_allow`（新設）、`step_env`（変更） |
| `plugins/ndf/src/ndf/progress/plan/keep.py` | 変更 | 起動し直しで外す変数の規則を 1 つの関数にまとめる | `facts`・`provider_flag` | モジュール | `restart_drop_rule`（新設）、`restart_env`（変更） |
| `plugins/ndf/src/ndf/checks/spec_render.py` | 変更 | `env.md` に「子へ渡さない変数」のセクションと、伏せる範囲の説明を足す | `session_env`・`keep`・`provider_flag` | モジュール | `withheld_rows`（新設）、`page_env`（変更） |
| `plugins/ndf/contracts/domains/env.json` | 変更 | 列 `tmux_arg` を消し、列 `child` の説明に止めてよい 2 つの理由を書く | — | 表 | — |
| `plugins/ndf/contracts/schemas/ndf-settings/release.schema.json`・`skills/release/schemas/release.schema.json`・`contracts/domains/ndf-files.json` | 変更 | リリースの設定にキー `env_allow` を足す | — | スキーマ・表 | — |
| `plugins/ndf/docs/contracts/env.md`・`docs/contracts/ndf-settings.md` | 変更 | `ndf check --write-spec` で作り直す | — | 生成物 | — |
| `plugins/ndf/skills/development-workflow/references/issue-trackers.md`・`relay.md`・`relay-background.md`・`skills/release/references/release-steps.md` | 変更 | キーを持つ会話の始め方・接続の案内・リリース専用の許可リストを書き直す | — | 手順書 | — |

## 環境の受け取り（`bin/env_receive.py`）

満たす決定: 決定 2、受け入れ条件 2・5・14

分け方の理由: 決定 2 のとおり、ペインで最初に動くプログラムは `bin/ndf` より前に動く必要がある。そのため、標準ライブラリだけで書く。引数の読み取り（`parse_args`）・受け取り（`receive`）・exec に渡す環境の組み立て（`pane_env`）を分けるのは、exec と本物のソケットを使わずに、それぞれをテストできるようにするためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `main` | `bin/env_receive.py` | 新設 | `main(argv: list[str], execve=os.execve, now=time.time) -> int` | 引数を読み、環境を受け取れたときだけ `execve` を呼ぶ。受け取れなければ理由を標準エラーへ出して終わる |
| `parse_args` | `bin/env_receive.py` | 新設 | `parse_args(argv: list[str]) -> Args` | `<ソケット> <期限の時刻> -- <コマンド…>` を読み、コマンドの `--name` の次の値をレーンの名前にする |
| `receive` | `bin/env_receive.py` | 新設 | `receive(args: Args, now: Callable[[], float], connect: Callable[[], socket.socket]) -> dict[str, str]` | 名前を送り、環境を受け取り、受け取り済みの応答を返し、起動の許可を待つ |
| `pane_env` | `bin/env_receive.py` | 新設 | `pane_env(received: Mapping[str, str], own: Mapping[str, str]) -> dict[str, str]` | 受け取った環境に、tmux がペインに入れる 6 つの変数（`TMUX_VARS`）を `own` から足す |

`Args` は `NamedTuple(socket: str, deadline: float, command: list[str], name: str)` とする。

- `main`
  - 事前条件: 引数は `env_handoff.pane_command` が組んだ形である
  - 事後条件: 起動の許可を受け取ったときだけ、`pane_env` の環境で `command[0]` が exec される。それ以外では exec されない
  - 副作用: Unix ソケットへの接続、標準エラーへの出力、`os.execve`
- `receive`
  - 事前条件: `args.deadline` は UNIX 時刻である
  - 事後条件: 返した辞書は、名前と値がどちらも文字列の組だけからなる
  - 副作用: ソケットの読み書き。操作ごとに、期限までの残りの時間をタイムアウトにする

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `parse_args` | 引数の形が違う | `--` が無い・期限が数でない・`--name` が無い | `parse_args` | 止める | 標準エラーに「env_receive: 引数の形が違う」、終了コード 2 | 無し。リクエストした側が期限切れで片付ける |
| `receive` | 接続できない | ソケットが消えた・権限が違う | `connect` | 止める（中止） | 標準エラーに理由、終了コード 1。値は出さない | 無し。再実行しない（ペインごと終わる） |
| `receive` | 期限 D（決定 2 の「待つ期限」の起動の期限）を過ぎた | 送る側が遅い・止まった | 各操作の前の残り時間の計算と `socket.timeout` | 止める（中止） | 同上 | 同上 |
| `receive` | 許可の前に切断された | 送る側が名前の不一致・期限切れで閉じた | 長さ 0 の読み取り | 止める（中止） | 同上 | 同上 |
| `receive` | 受け取った内容が環境の形でない | 長さが上限 `FRAME_BYTES` を超える・JSON でない・文字列でない値 | 長さの読み取りと JSON の検査 | 止める（中止） | 同上 | 同上 |
| `main` | exec に失敗した | `bin/ndf` が無い・実行できない | `os.execve` の `OSError` | 止める | 標準エラーに理由、終了コード 1 | 無し。リクエストした側の起動の確認（`_confirm`）が失敗として片付ける |

設計書の決定に無い扱い: 受け取った内容の長さの上限 `FRAME_BYTES` をここで決める（下の「内部のデータと定数」）。上限が無いと、壊れた長さを読んだときに、期限まで大きな読み取りを続けるためである。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `HEADER_BYTES` | 定数 | `bin/env_receive.py` | 4（長さを表すビッグエンディアンの符号なし整数） |
| `FRAME_BYTES` | 定数 | `bin/env_receive.py` | 4 MiB（exec に渡せる引数と環境の合計の上限 `ARG_MAX` より大きい値。手元の Linux では `getconf ARG_MAX` が 2,097,152 バイトだった。2026-12-11 に確かめた） |
| `ACK` | 定数 | `bin/env_receive.py` | `b"\x06"`（受け取り済み） |
| `GO` | 定数 | `bin/env_receive.py` | `b"\x01"`（起動の許可） |
| `TMUX_VARS` | 定数 | `bin/env_receive.py` | `TERM`・`COLORTERM`・`TERM_PROGRAM`・`TERM_PROGRAM_VERSION`・`TMUX`・`TMUX_PANE` |

受け渡しの形の定数は、このファイルだけが持つ。送る側の `env_handoff` は、このファイルを読み込んで同じ定数を使う。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `main` | 中止の理由（期限切れ・切断・形の違い・名前の欠け） | 標準エラー（ペインの画面。ペインが終わると消える） | 環境の名前と値 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `main`・`receive` | `bin/start.py`（標準ライブラリだけで動く前例） | `ls plugins/ndf/bin` | 使えない。`start.py` は仮想環境の欠けを確かめてから `ndf` を呼ぶもので、受け渡しの処理を持たない。標準ライブラリだけで書く形だけを倣う |
| `receive` | Python の `socket`（`AF_UNIX`）と `struct` | 設計書の外部の調査 LIB3 | 使う |

### 単体テストの観点

テストは `plugins/ndf/tests/domains/relay/test_env_handoff.py` に置き、送る側と組にして `socket.socketpair` で確かめる。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `parse_args` | 決定 2 の形の引数から、ソケット・期限・コマンド・名前を読む | `--name` が最後の要素のとき | `--` が無い・期限が数でない・`--name` が無いと終了コード 2 |
| `receive` | 名前を送り、環境を受け取り、`ACK` を返し、`GO` を受けて辞書を返す | 期限ちょうどの時刻（過ぎたとみなして中止する） | 接続の失敗・期限切れ・許可の前の切断・`ACK` を返しただけで `GO` が来ない・長さが `FRAME_BYTES` を超える・文字列でない値、のどれでも中止する。許可の後の切断では辞書を返す |
| `pane_env` | `REDMINE_API_KEY` と `UV_NO_SYNC` を持つ tmux の環境の下で、キーを持たないリクエスト元の環境を受け取ると、結果はリクエスト元の環境と `TMUX_VARS` だけになる（受け入れ条件 14） | `own` に `TMUX_VARS` の一部が無いとき、無い変数は足さない | 無し |
| `main` | 受け取れたときだけ、偽の `execve` が 1 回呼ばれる | 無し | 受け取れないとき、偽の `execve` が呼ばれない |

## 環境の受け渡し（`domains/relay/env_handoff.py`）

満たす決定: 決定 2、受け入れ条件 2・14

分け方の理由: ディレクトリの選び方（`handoff_dir`）と待ち受けの作成（`open_listener`）を、送る処理（`deliver`）から分ける。決定 2 の手順 2 のとおり、再起動と置き換えではレーンを止める前にソケットを作り、レーンを止めた後に送るためである。ペインのコマンドの組み立て（`pane_command`）もここに置く。受け取りの側の引数の形と、受け渡しの形を同じモジュールでそろえるためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `handoff_dir` | `domains/relay/env_handoff.py` | 新設 | `handoff_dir(environ: Mapping[str, str], uid: int) -> Path` | `XDG_RUNTIME_DIR` が使えればその下の `ndf-handoff/` を、無ければ `/tmp/ndf-handoff-<uid>/` を、権限 `0700` で作って確かめる |
| `open_listener` | 同上 | 新設 | `open_listener(environ: Mapping[str, str]) -> Listener` | 無作為の名前でソケットを作り、待ち受けを始める |
| `Listener.close` | 同上 | 新設 | `close(self) -> None` | 待ち受けを閉じてソケットのファイルを消す。2 回呼んでもよい |
| `deliver` | 同上 | 新設 | `deliver(listener: Listener, name: str, env: Mapping[str, str], deadline: float, clock: Callable[[], float]) -> Delivered` | 接続を待ち、名前が一致したときだけ環境を送り、受け取り済みの応答を期限の前に読めたときだけ起動の許可を送る |
| `receiver_path` | 同上 | 新設 | `receiver_path(plugin_root: Path) -> Path` | `<プラグイン>/bin/env_receive.py` のパス |
| `pane_command` | 同上 | 新設 | `pane_command(plugin_root: Path, listener: Listener, deadline: float, name: str, args: Sequence[str]) -> list[str]` | `<リクエスト元の Python> -I <受け取り> <ソケット> <期限> -- <プラグイン>/bin/ndf relay run --name <名前> -- <引数…>` を返す |

`Listener` は `dataclass(path: Path, sock: socket.socket)`、`Delivered` は `NamedTuple(ok: bool, reason: str)` とする。

- `handoff_dir`
  - 事後条件: 返したディレクトリはシンボリックリンクでなく、所有者が `uid` で、権限が `0700` である
  - 副作用: ディレクトリの作成（`os.mkdir(..., 0o700)`）と `os.lstat`
- `open_listener`
  - 事後条件: `path` のバイト数が `SUN_PATH_BYTES` 以下で、`sock` は待ち受けを始めている
  - 副作用: ソケットのファイルの作成
- `deliver`
  - 事前条件: `listener` は待ち受けを始めている。`deadline` は `new-session` の直前に決めた期限 D（UNIX 時刻）である
  - 事後条件: `ok` が真なら、起動の許可を送り終え、接続を閉じている
  - 副作用: ソケットの読み書き

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `handoff_dir` | ディレクトリを使えない | シンボリックリンクである・所有者が違う・権限が `0700` でない・作れない | `os.lstat` と `os.mkdir` | 呼び出し元へ返す（`HandoffError`） | リレーハブの結果に「受け渡しのディレクトリ <パス> を使えない: <理由>」、原因の種類 `precondition`。`ndf relay` の終了コードは今の `precondition` と同じ | レーンを止める前に返るので、後始末は無い。ディレクトリを直せば再実行できる |
| `open_listener` | ソケットのパスが長すぎる | `XDG_RUNTIME_DIR` が深い | パスのバイト数の比較 | 呼び出し元へ返す（`HandoffError`） | 同上（「ソケットのパスが <n> バイトで、上限 104 バイトを超える」） | 同上 |
| `open_listener` | ソケットを作れない | 名前の衝突・空きが無い | `bind` の `OSError` | 呼び出し元へ返す（`HandoffError`） | 同上 | 同上 |
| `deliver` | 接続が来ない | 受け取りの側が起動しない・期限切れ | `accept` の `socket.timeout` | 呼び出し元へ返す（`Delivered(False, …)`） | リレーハブの結果に「<名前> へ環境を渡せない: <理由>」、原因の種類 `precondition` | 呼び出し元（`hub._launch`）が決定 2 の順に片付ける。リクエストし直せば再実行できる |
| `deliver` | 名前が違う | 別のレーンの受け取りが接続した | 名前の比較 | 呼び出し元へ返す | 同上 | 同上 |
| `deliver` | 受け取り済みの応答が期限の後に届いた・届かない | 受け取りの側が遅い・切れた | 応答を読んだ後の時刻の比較 | 起動の許可を送らずに呼び出し元へ返す | 同上 | 同上 |
| `Listener.close` | ソケットのファイルが既に無い | 2 回目の呼び出し | `unlink(missing_ok=True)` | 既定値で続ける | 無し | 何度呼んでもよい |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `SUN_PATH_BYTES` | 定数 | `domains/relay/env_handoff.py` | 104（macOS の `sun_path` の大きさ。Linux の 108 より小さいほうに合わせる） |
| `NAME_BYTES` | 定数 | 同上 | 4（ソケットの名前の無作為の部分のバイト数。16 進数で 8 桁） |
| 受け渡しの形（`HEADER_BYTES`・`FRAME_BYTES`・`ACK`・`GO`） | 定数 | `bin/env_receive.py`（ここには置かない） | 上の「環境の受け取り」のとおり |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `handoff_dir`・`open_listener` | NDF の状態保存先の関数（`places.relpath`） | `grep -rn 'def relpath' plugins/ndf/src/ndf` | 使えない。状態保存先の下は深いパスになりうる（決定 2 の手順 1） |
| `deliver` | Python の `socket` と `json` | 設計書の外部の調査 LIB3 | 使う |
| `receiver_path`・`pane_command` | `identity.entrypoint`（`<プラグイン>/bin/ndf`） | `grep -n 'def entrypoint' plugins/ndf/src/ndf/identity.py` | 使う。`bin/ndf` のパスはこれで引き、受け取りのパスはその隣とする |

### 単体テストの観点

テストは `plugins/ndf/tests/domains/relay/test_env_handoff.py` に置く。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `handoff_dir` | `XDG_RUNTIME_DIR` が所有者・`0700` なら、その下を返す。無ければ `/tmp/ndf-handoff-<uid>/` を返す | `XDG_RUNTIME_DIR` の権限が `0700` でないときは `/tmp` へ移る | シンボリックリンク・所有者の違い・権限の違いで `HandoffError` |
| `open_listener` | 作ったソケットに接続できる | パスがちょうど 104 バイトなら作れる | 105 バイトで `HandoffError`。ディレクトリが使えないと `HandoffError` |
| `deliver` | `socketpair` で受け取りの `receive` と組み、同じ環境が届き、`ok` が真になる | 応答を期限ちょうどの時刻に読んだら許可を送らない | 名前の違い・接続が来ない・期限の後の応答で、許可を送らずに偽を返す。どの操作でも、操作のタイムアウトは期限までの残りの時間を超えない |
| `pane_command` | 決定 2 の形の引数を返し、どの要素にも環境の値が無い（受け入れ条件 2） | 引数が空 | 無し |

## tmux の呼び出し（`domains/relay/tmux.py`）

満たす決定: 決定 2、受け入れ条件 2・6・14

分け方の理由: どの操作も同じ 3 つ（所属先のソケットの絶対パスを `-S` で指定する・`-f /dev/null` を付ける・最小の環境で起動する）を守る必要がある（決定 2）。そのため、この 3 つは `_run` だけに置き、操作ごとのメソッドには書かない。所属先のサーバーごとに `Tmux` を作り直す `on` を足すのは、新旧 2 つのサーバーを同じ部品で扱うためである。片付け（`discard`）を tmux の部品に置くのは、起動の結果（`Started`）の読み方を tmux の出力の形と同じ所にまとめるためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `socket_path` | `domains/relay/tmux.py` | 新設 | `socket_path(environ: Mapping[str, str], label: str) -> Path` | `$TMUX_TMPDIR`（無ければ `/tmp`）の下の `tmux-<uid>/<label>` の絶対パス |
| `minimal_env` | 同上 | 新設 | `minimal_env(environ: Mapping[str, str]) -> dict[str, str]` | 環境変数の表で列 `test_command` が真の変数だけの環境 |
| `attach_command` | 同上 | 新設 | `attach_command(socket: Path, name: str) -> str` | 決定 2 の「端末からの接続」の形のコマンドの文字列 |
| `Tmux.__init__` | 同上 | 変更 | `__init__(self, environ: Mapping[str, str], timeout: float, runner: Any = subprocess.run, socket: Optional[Path] = None)` | `socket` を省けば `socket_path(environ, SOCKET)` にする。最小の環境をここで 1 度だけ作って持つ |
| `Tmux.on` | 同上 | 新設 | `on(self, socket: Path) -> Tmux` | 同じ設定で、指定したサーバーを相手にする `Tmux` |
| `Tmux._run` | 同上 | 変更 | `_run(self, args: Sequence[str], timeout: Optional[float] = None) -> Done` | `[exe, "-S", socket, "-f", "/dev/null", *args]` を最小の環境で打つ。タイムアウトは `timeout` と `self.timeout` の短いほう |
| `Tmux.start` | 同上 | 変更 | `start(self, temp: str, mark: str, name: str, cwd: Path, command: Sequence[str], timeout: float) -> Started` | 決定 2 の手順 3 のコマンド列を 1 回で打ち、作ったセッションの ID を読む |
| `Tmux.has` | 同上 | 変更 | `has(self, name: str, timeout: Optional[float] = None) -> bool` | 名前の完全一致でセッションがあるか |
| `Tmux.kill_id` | 同上 | 新設 | `kill_id(self, session_id: str) -> Done` | セッションを ID で止める |
| `Tmux.discard` | 同上 | 新設 | `discard(self, started: Started, mark: str) -> Done` | 決定 2 の「片付ける対象と順」の 3 つの場合に分けて、この起動のセッションだけを止める |
| `new_session_args` | 同上 | 削除 | — | `-e` を使わなくなるため消す |

`Done` には `out: str = ""`（標準出力）と `timed_out: bool = False` を足す。`Started` は `NamedTuple(ok: bool, session_id: Optional[str], unknown: bool, detail: str)` とする。`unknown` は、クライアントがタイムアウトして結果が分からないときに真になる。定数 `SOCKET` は `"ndf-lanes-v2"` に替え、`LEGACY_SOCKET = "ndf-lanes"` を足す。

シグネチャを決めた理由: `start` が受け取る `command` は、`env_handoff.pane_command` が組んだリストで、環境を受け取らない。環境を引数から消すと、呼び出し側の誤りで値が tmux の引数やクライアントの環境に入ることが、型の上で起こらなくなる。

- `Tmux._run`
  - 事後条件: tmux のプロセスの環境は `minimal_env` の結果だけで、引数に環境の値は無い
  - 副作用: 外部コマンド（tmux）
- `Tmux.start`
  - 副作用: 外部コマンド。サーバーが動いていなければ、最小の環境で `-f /dev/null` のサーバーを起動する

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `Tmux._run` | tmux を起動できない | 実行ファイルが無い | `OSError` | 呼び出し元へ返す（`Done(False, …)`） | 呼び出し元が結果の文に載せる | 無し |
| `Tmux._run` | タイムアウト | サーバーが応答しない | `TimeoutExpired` | 呼び出し元へ返す（`timed_out=True`） | 同上 | 無し |
| `Tmux.start` | 一時の名前が重なった | 既存のセッションと同じ名前 | 終了コードが 0 でなく、標準出力に ID が無い | 呼び出し元へ返す（`Started(False, None, False, …)`） | 「<名前> の tmux のセッションを作れない: <詳細>」、原因の種類 `precondition` | 何も止めない（決定 2 の (1)） |
| `Tmux.start` | 付け替えか後のコマンドが失敗した | レーンの名前のセッションがすでにある | 終了コードが 0 でなく、標準出力に ID がある | 呼び出し元へ返す（`Started(False, <ID>, False, …)`） | 同上 | 呼び出し元が `discard` で ID のセッションを止める（決定 2 の (2)） |
| `Tmux.start` | 結果が分からない | タイムアウト | `timed_out` | 呼び出し元へ返す（`Started(False, None, True, …)`） | 同上 | 呼び出し元が `discard` でマーカーを持つセッションを探して止める（決定 2 の (3)） |
| `Tmux.discard` | 止められない | セッションが既に終わった・tmux が応答しない | `kill-session` の結果 | 呼び出し元へ返す | リレーハブのログ（`hub-log.jsonl`）の `summary` に詳細を足す | 呼び出し元（`hub._run_cleanup`）は片付けを済んだものとして扱い、片付け中のマーカーを消す |

設計書の決定に無い扱い: 止められなかったときも、片付け中のマーカーを消す。マーカーを残し続けると、同じレーンへの後のリクエストがいつまでも処理されないためである。起動の許可を送る前の失敗で残ったセッションは、環境の受け取りが期限 D で終わり、tmux の既定（`remain-on-exit` が `off`）でペインとともに終わる。この設計では、許可を送った後の失敗で残ったセッションは、ラッパー（ペインで claude の会話を起動する `ndf relay run`）がロックを持つので、`ndf relay ls` の行に出て、`ndf relay stop` で止められる。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `Tmux.discard` | `session_id` がある | `kill-session -t <ID>` を 1 回打つ |
| `Tmux.discard` | `session_id` が無く、`unknown` が真 | `list-sessions -F '#{session_id} #{@ndf_start}'` を打ち、`mark` と一致する行の ID で `kill-session` を打つ。一致が無ければ何も止めない |
| `Tmux.discard` | `session_id` が無く、`unknown` が偽 | 何も打たない |

### 単体テストの観点

テストは `plugins/ndf/tests/domains/relay/test_relay_tmux.py` に置き、偽の `runner` で引数と環境を記録する。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Tmux._run` | どの操作の引数も `-S <絶対パス>` と `-f /dev/null` で始まり、`-L` が無い。クライアントの環境は `minimal_env` の結果だけで、`REDMINE_API_KEY` と表に無い変数が無い（受け入れ条件 2・14） | `timeout` が `self.timeout` より長いときは `self.timeout` | `OSError` とタイムアウトで `Done(False, …)` |
| `Tmux.start` | 1 回の呼び出しで、作成・マーカー付け・付け替え・ステータス行のコマンドを打つ。どのコマンドも対象を明示する。`-e` が無い | 無し | 重なり・付け替えの失敗・タイムアウトを `Started` の 3 つの形に分ける |
| `Tmux.discard` | 上の判定表の 3 行 | マーカーが一致しない行だけのとき、何も止めない | 名前で `kill-session` を打たない |
| `minimal_env` | 表の `secret: true` の行を足しても足さなくても、結果が変わらない（受け入れ条件 6） | 無し | 無し |
| `attach_command` | 決定 2 の形の文字列で、`-S` に所属先のパスがある | 名前に空白を含むとき、引用される | 無し |

## リレーハブ（`domains/relay/hub.py`）

満たす決定: 決定 1・2・5、受け入れ条件 2・14・15

分け方の理由: 決定 5 の「自分のリクエストだけを処理し、処理を残したリクエストのレーンへの後のリクエストも残す」判定を、`_triage` の 1 つの関数にまとめる。受付箱を読む順と残す理由を 1 か所で読めるようにするためである。片付けは排他の外で行うので（決定 2）、`drain` は排他の中の処理（`_settle_cleanups` とリクエストの処理）と、排他の外の処理（`_run_cleanup`）に分ける。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `submit` | `domains/relay/hub.py` | 変更 | 変えない | 起動と再起動のリクエストに、リクエストしたプロセスの識別（`owner`: PID と起動時刻）を載せる |
| `drain` | 同上 | 変更 | 変えない | 排他の中で、終わった片付けを確定し、`_triage` が処理すると決めたリクエストを古い順に処理する。片付けが必要な失敗が出たら、マーカーを書いて排他を放し、排他の外で片付ける |
| `_owner_of` | 同上 | 新設 | `_owner_of(req: Mapping[str, Any]) -> Literal["mine", "other", "gone"]` | リクエストの `owner` が自分か、生きているほかのプロセスか、終わったプロセスか |
| `_triage` | 同上 | 新設 | `_triage(req: Mapping[str, Any], owner: str, held: set[str], cleaning: Collection[str]) -> Literal["handle", "skip", "refuse"]` | リクエストを処理するか、残すか、断るかを決める（下の判定表） |
| `_settle_cleanups` | 同上 | 新設 | `_settle_cleanups(ctx: Context, base: Path, entries: dict[str, dict[str, Any]]) -> list[Leftover]` | 片付けの済んだマーカーを消して結果を書く。終わったプロセスのマーカーは自分のものに書き換え、排他の外で片付ける対象として返す |
| `_run_cleanup` | 同上 | 新設 | `_run_cleanup(ctx: Context, base: Path, job: Leftover) -> None` | 排他の外で、ソケットのファイルを消し、この起動のセッションを止め、片付けの済んだことをファイルに書く |
| `spawn` | 同上 | 変更 | 変えない | 置き換えでは、ソケットを作ってから動いているレーンを止める。成功した行に `tmux_socket` を書く |
| `restart` | 同上 | 変更 | 変えない | ソケットを作ってから動いているレーンを止める。所属先のサーバーを `lane_server` で引く |
| `_launch` | 同上 | 変更 | `_launch(ctx: Context, name: str, entry: Mapping[str, Any], env: Mapping[str, str], listener: env_handoff.Listener) -> Outcome` | 期限 D を決めて tmux を打ち、環境を渡し、起動を確かめる。失敗したら、接続とソケットを閉じ、片付ける対象（`Leftover`）を結果に添える |
| `_confirm` | 同上 | 変更 | `_confirm(ctx: Context, name: str, deadline: float) -> Outcome` | 待つ上限を、期限 D までの残りの時間にする |
| `stop` | 同上 | 変更 | 変えない | 所属先のサーバーを `lane_server` で引いてから止める。所属先が決まらなければ何も止めずに `precondition` を返す |
| `lane_server` | 同上 | 新設 | `lane_server(ctx: Context, name: str, entry: Optional[Mapping[str, Any]]) -> Union[Tmux, Outcome, None]` | 決定 2 の「レーンの所属先」の規則で、レーンのあるサーバーを返す。動いていないと分かれば None |
| `spawn_env` | 同上 | 変更 | 変えない | Redmine のキーに空文字を入れる行を消す |
| `listing` | 同上 | 変更 | 変えない | 各行に `attach`（`tmux.attach_command` の文字列。所属先が分からない行は None）を足す |

`Context` には `clock: Callable[[], float] = time.time`（期限 D を UNIX 時刻で決める時計。テストで差し替える）を足す。`Outcome` には `leftover: Optional[Leftover] = None` を足し、結果のファイルへ書くときは外す。`Leftover` は `NamedTuple(name: str, request: str, socket: str, handoff: str, started: tmux.Started, mark: str, outcome: Outcome)` とする。`socket` は tmux のソケットのパス、`handoff` は受け渡しのソケットのパスである。

シグネチャを決めた理由: `_launch` が待ち受けを引数で受けるのは、決定 2 の手順 2 のとおり、待ち受けをレーンを止める前に作るためである。待ち受けを作るのは `spawn` と `restart` で、作れなければレーンを止めずに返す。片付ける対象を `Outcome` に添えるのは、`spawn`・`restart`・`handle` のシグネチャを変えずに、`drain` まで届けるためである。

- `drain`
  - 事後条件: 排他を持つ時間は、リクエスト 1 件ごとに決定 2 の「排他を持つ時間」の (a)〜(c) の和を超えない。片付けは排他の外で行う
  - 副作用: 受付箱・結果・登録簿・`cleaned/` のファイルの読み書き、tmux（`spawn`・`restart`・`stop` を通して）
- `_run_cleanup`
  - 副作用: 受け渡しのソケットのファイルの削除、tmux の `kill-session`（1 回か、探す呼び出しと合わせて 2 回）、`cleaned/<リクエストの ID>.json` の作成

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `drain` | リクエストしたプロセスが終わっていた | リクエストの後に `ndf` が止まった | `_owner_of` が `gone` | 断る | 結果に「リクエスト元が終わった」、原因の種類 `precondition`（読む者はいない） | リクエストのファイルを消す。新しいリクエストなら再実行できる |
| `spawn`・`restart` | 待ち受けを作れない | `env_handoff.HandoffError` | `open_listener` | 呼び出し元へ返す | 「<名前> を起動しない: <理由>」、`precondition` | レーンを止める前に返るので、後始末は無い |
| `_launch` | tmux のセッションを作れない・環境を渡せない・起動を確かめられない | `Started` が失敗・`Delivered` が偽・`_confirm` が偽 | 各処理の戻り値 | 接続を閉じる → 待ち受けを閉じてソケットを消す、を排他の中で行い、`leftover` を添えて返す | 片付けの後に、今と同じ文と `precondition` | `drain` がマーカーを書き、排他の外で片付ける。リクエストし直せば再実行できる |
| `stop`・`restart` | 所属先が決まらない | 次のどれか。(1) 旧バージョンの行で、リクエストしたシェルの `TMUX_TMPDIR` のサーバーにレーンが無い。(2) 登録簿に無く、ラッパーのロックがあるレーンが両方のサーバーにある。(3) 同じレーンがどちらのサーバーにも無い。ロックも無いレーンがどちらにも無いときは当たらない（下の `lane_server` の判定表） | `lane_server` | 呼び出し元へ返す | 「起動した時と `TMUX_TMPDIR` が違うシェルからは、旧バージョンのレーンを特定できない」などの文と `precondition` | 何も止めない。起動した時のシェルからもう一度打てる |
| `_run_cleanup` | セッションを止められない | tmux が応答しない | `Tmux.discard` の戻り値 | 既定値で続ける（片付けの済んだことを書く） | `hub-log.jsonl` の `summary` に詳細を足す | マーカーは次の `drain` が消す。セッションが残っても、同じレーンへの後のリクエストは止まらない |
| `_settle_cleanups` | マーカーを書いたプロセスが終わっていた | 片付けの途中で `ndf` が止まった | マーカーの `owner` を `_owner_of` と同じ規則で見る | マーカーの `owner` を自分に書き換え、排他の外で片付けを引き継ぐ | 無し | 何度引き継いでもよい（片付けは同じ ID とマーカーを対象にし、2 回目は何も止めない） |

設計書の決定に無い扱い: 片付けの済んだことを、プロセスのメモリではなく `relay/hub/cleaned/<リクエストの ID>.json` のファイルで示す。片付けたプロセスが排他を取り直せないまま終わっても、次に排他を取ったプロセスがマーカーを消して結果を書けるようにするためである。このファイルにはリクエストの ID と終わった時刻だけを書き、環境の値は書かない。

### 分岐の条件と結果

`_triage` の判定表。`drain` は受付箱を古い順に読み、「残す」としたリクエストのレーンの名前を `held` に足していく。

| リクエストの種類 | リクエスト元 | レーンの名前が `held` か片付け中にある | 結果 |
| --- | --- | --- | --- |
| どれでも | どれでも | ある | 残す（`skip`） |
| `spawn`・`spawn-held`・`replace`・`restart` | 自分 | 無い | 処理する（`handle`） |
| 同上 | ほかの生きているプロセス | 無い | 残す。名前を `held` に足す |
| 同上 | 終わったプロセス | 無い | 断る（`refuse`） |
| `stop` | どれでも（`owner` を持たない） | 無い | 処理する |
| 名前を決めない `spawn` | 自分以外 | — | 残すが、`held` には足さない（決定 5） |

- 繰り返しの終わる条件: 受付箱を読み終えたとき、または片付けが必要な失敗が出たとき（その時点で排他を放す）
- 計算量の注意: `_owner_of` はリクエストごとにプロセスの起動時刻を 1 回読む（`account_registry.proc_start`）。同じ `owner` は 1 回の `drain` の中で結果を使い回す

`lane_server` の判定表（決定 2 の「レーンの所属先」）。

| 登録簿の行 | `tmux_socket` | 確かめる tmux の呼び出し | 結果 |
| --- | --- | --- | --- |
| ある | ある | 無し | そのパスの `Tmux` |
| ある | 無い（旧バージョンの行） | `ndf-lanes` のパスにソケットがあれば `has-session` を 1 回 | セッションがあればそのサーバー。ソケットかセッションが無ければ `precondition` |
| 無い・ラッパーのロックがある | — | `ndf-lanes-v2` と `ndf-lanes` の両方で `has-session`（最大 2 回） | 片方だけにあればそのサーバー。両方にあるかどちらにも無ければ `precondition` |
| 無い・ロックも無い | — | 同上 | 片方だけにあればそのサーバー。どちらにも無ければ None（動いていない） |

ロックも無い未登録のレーンは、設計書の決定 2 に書いていない場合で、ここで決める。どちらのサーバーにも無ければ、止めるセッションもラッパーも無いので、今の `stop` と同じく「動いていない」とする。`precondition` にすると、`ndf relay stop` が何も動いていないレーンで失敗するためである。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `REQUESTS_DIR` | 定数 | `domains/relay/hub.py` | `"requests-v3"` |
| `OWNED_KINDS` | 定数 | 同上 | `spawn`・`spawn-held`・`replace`・`restart` |
| `CLEANED_DIR` | 定数 | 同上 | `"cleaned"` |
| 一時の名前の前置き | 定数 | 同上 | `"ndf-start-"`（後ろに無作為の 16 進数 8 桁） |
| 起動のマーカーの長さ | 定数 | 同上 | 16 バイト（16 進数で 32 桁） |
| 期限 D | 値 | `_launch` の局所の値 | `ctx.clock()` + `ctx.started.seconds`（`new-session` の直前） |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 別々のシェルの `ndf` の `drain` | 受付箱・結果・登録簿 | 今と同じ `hub.lock`（待たずに取る） | 自分のリクエストだけを処理するので、取れなかったプロセスは次の `drain` で自分のリクエストを処理する |
| 片付け中のプロセスと、同じレーンへリクエストするプロセス | 登録簿のレーンの行と tmux のセッション | 排他の中で登録簿の行に片付け中のマーカー（`cleanup`）を書いてから排他を放す。マーカーのあるレーンへのリクエストは `_triage` が残す | マーカーを書いたプロセスが終われば、次に排他を取ったプロセスが引き継ぐ。片付けは ID とマーカーを対象にするので、2 回目は何も止めない |
| 片付け中のプロセスと、別のレーンへリクエストするプロセス | `hub.lock` | 片付けは排他の外なので、待たない | 無し |
| リクエストしたプロセスと、ペインの環境の受け取り | 受け渡しのソケット | 1 つのリクエストに 1 つのソケット（無作為の名前）。接続は 1 回だけ受ける | 中断したらソケットを消す。受け取りの側は exec しない |

この取り方を選んだ理由: 決定 2 の「片付けの期限と排他」のとおり、先の起動の失敗で別のレーンのリクエストを待たせないためである。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `drain` | リクエストの ID・成否・`summary`・原因の種類（今と同じ） | `relay/hub/hub-log.jsonl` | 環境の名前と値 |
| `_run_cleanup` | リクエストの ID と終わった時刻 | `relay/hub/cleaned/<リクエストの ID>.json` | 環境の値 |
| `drain` | 登録簿の `cleanup`（プロセスの PID と起動時刻、セッションの ID か一時の名前、起動のマーカー、2 つのソケットのパス） | `relay/hub/registry.json` | 環境の値 |
| `listing` | `attach` のコマンドの文字列（`$PATH` などは展開しない） | `ndf relay ls` の結果の JSON | 環境の値 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_owner_of` | `account_registry.proc_start`（PID の使い回しと区別する起動時刻） | `grep -rn 'def proc_start' plugins/ndf/src/ndf` | 使う。届けの生死を見る `account_registry._seen` は非公開で、届けの形（`owner`・`child`）に合わせてあるので使わない |
| `_triage` | `hub_decide`（ハブの判断の関数） | `grep -n '^def ' plugins/ndf/src/ndf/domains/relay/hub_decide.py` | 使えない。`hub_decide.py` はこの設計で触るファイルに入っていない。判定は 1 つの関数で済むので `hub.py` に置く |
| `_settle_cleanups`・`_run_cleanup` | `signals.held`・`signals.replace_json` | `grep -n 'def held\|def replace_json' plugins/ndf/src/ndf/domains/relay/signals.py` | 使う |
| `lane_server` | `Tmux.has` | 上の tmux の呼び出し | 使う |

### 単体テストの観点

テストは `plugins/ndf/tests/domains/relay/test_relay_hub.py` に置き、偽の tmux・偽の時計・`socketpair` を使う。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `drain`・`_triage` | 2 つのプロセスのリクエストがあるとき、自分のリクエストだけを処理し、もう一方を残す（受け入れ条件 15） | 残した再起動と同じレーンへの後の停止も残し、再起動の後に処理する | 終わったプロセスのリクエストを断る。名前を決めない起動は後のリクエストを残す理由にしない |
| `_launch` | 渡した環境に `REDMINE_API_KEY` と `REDMINE_URL` が同じ値で入る（受け入れ条件 2） | 期限 D を過ぎて読んだ応答には許可を送らない | どこで失敗しても、接続を閉じる → ソケットを消す → この起動のセッションを止める、の順になる。名前でセッションを止めない（受け入れ条件 14） |
| `spawn`・`restart` | 置き換えと再起動で、ソケットを作ってから動いているレーンを止める。成功した行に `tmux_socket` がある | 無し | 待ち受けを作れなければ、動いているレーンを止めずに `precondition` |
| `drain`（排他） | 失敗したら、排他の中でマーカーを書いてから排他を放し、排他の外で片付け、次の `drain` でマーカーを消す | 排他を持つ時間が (a)〜(c) の和を超えない | 片付けの間に別のレーンのリクエストが進む。マーカーを書いたプロセスが終われば、次のプロセスが引き継ぐ |
| `lane_server`・`stop` | 所属先の分かる行は 1 回だけ `has-session` を打つ | ロックの無い未登録のレーンがどちらにも無ければ None | 上の判定表の `precondition` の 3 つの場合で、何も止めない |
| `listing` | 行ごとに `attach` があり、所属先のソケットを指す | 所属先が分からない行は None | 無し |
| `spawn_env` | リクエスト元の `REDMINE_API_KEY` が同じ値で入る | 無し | 無し |

## 登録簿と一覧（`domains/relay/registry.py`・`domains/relay/cli.py`）

満たす決定: 決定 2、受け入れ条件 14

分け方の理由: 登録簿の行のキーの名前（`tmux_socket`・`cleanup`）は、`registry.py` だけが持つ。`hub.py` と `cli.py` は、キーの名前を書かずに、この関数を通して読み書きする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `mark_cleanup` | `domains/relay/registry.py` | 新設 | `mark_cleanup(entries: dict[str, dict[str, Any]], name: str, mark: Mapping[str, Any]) -> dict[str, dict[str, Any]]` | レーンの行に片付け中のマーカーを書く。行が無ければ、マーカーだけの行を作る |
| `clear_cleanup` | 同上 | 新設 | `clear_cleanup(entries: dict[str, dict[str, Any]], name: str) -> dict[str, dict[str, Any]]` | マーカーを消す。マーカーだけの行は、行ごと消す |
| `cleanups` | 同上 | 新設 | `cleanups(entries: Mapping[str, Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]` | マーカーを持つレーンの名前とマーカー |
| `_stop_one` | `domains/relay/cli.py` | 変更 | 変えない | `ctx.tmux.has(name)` の代わりに `hub.lane_server` で所属先を引き、tmux の中にあれば停止をリクエストする |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_stop_one` | 所属先が決まらない | `lane_server` が `Outcome` を返した | 戻り値の型 | 呼び出し元へ返す | その `Outcome` の文と `precondition` | 停止シグナルのファイルは置いたままにする（今と同じ） |
| `mark_cleanup`・`clear_cleanup`・`cleanups` | 無し（辞書の操作だけで、読み書きは呼び出し元の `read_registry`・`save_registry`） | — | — | — | — | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `mark_cleanup`・`clear_cleanup` | 行のある名前ではマーカーだけを足して消す | 行の無い名前では、消した後に行が残らない | 無し |
| `_stop_one` | 所属先のサーバーにあれば停止をリクエストする | 無し | 所属先が決まらなければ `precondition` を返し、停止をリクエストしない |

## Redmine のキーの読み方（`__main__.py`・`adapters/redmine.py`・`adapters/run_log.py`・停止理由を組む 4 か所）

満たす決定: 決定 1・6、受け入れ条件 1・3・12・13

分け方の理由: 決定 1 のとおり、キーを持つ場所を環境の 1 か所にする。`held_key` の名前とシグネチャは変えない。呼び出しが 15 か所あり（`grep -rn 'held_key()' plugins/ndf/src/ndf` で `def` の行を除いた数）、どれも戻り値の意味が変わらないためである。戻り値は、キーがあれば文字列、無ければ None である。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `held_key` | `adapters/redmine.py` | 変更 | 変えない（`held_key() -> Optional[str]`） | 環境変数 `REDMINE_API_KEY` を読んで返す。空文字は None |
| `no_key_reason` | 同上 | 変更 | 変えない | 「API キーが無い（環境変数 REDMINE_API_KEY を入れた会話で打つ）」だけを返す |
| `take_key`・`keyed_start_hint` | 同上 | 削除 | — | 呼び出し元とともに消す |
| `secret_values` | `adapters/run_log.py` | 変更 | 変えない | 伏せる値を、名前が秘密の形の環境変数・表の `secret` の変数の値（8 文字以上）だけから作る。`add_secret` で足した値は無くなる |
| `add_secret` | 同上 | 削除 | — | 呼び出し元（`take_key`）とともに消す |
| 停止理由を組む関数 | `acceptance_record.py`・`issues_entry.py`・`close_release.py`・`tickets/read.py` | 変更 | 変えない | 文の後ろに `keyed_start_hint()` を足さない。`read.py` の `read_copy` の文は「環境変数 REDMINE_API_KEY を入れた会話で `ndf tickets show <番号>` を打つ」にする |

`__main__.py` は `redmine.take_key(os.environ)` の行とその説明のコメントを消し、使わなくなる `import` を消す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `held_key` | キーが無い | 環境変数が無いか空 | `os.environ.get` | None を返す（今と同じ。呼び出し元が `no_key_reason` で止まる） | 今の停止理由から、ラッパーの会話向けの案内を除いた文。終了コードと原因の種類は変えない | キーを入れたシェルからもう一度打てる |

### 単体テストの観点

テストは `plugins/ndf/tests/adapters/test_redmine.py`・`tests/adapters/test_redact_output.py`・`tests/domains/relay/test_relay_redmine_key.py` と、停止理由の文を見る既存のテストに置く。開発者のシェルの実物のキーを読まないように、`plugins/ndf/tests/conftest.py` の共通の準備で `REDMINE_API_KEY` を外す。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `held_key` | 環境のキーを返す。`ndf` を起動した後も環境にキーが残る（受け入れ条件 1） | 空文字は None | 無し |
| `secret_values` | 環境にある 8 文字以上の `REDMINE_API_KEY` が伏せる値に入る（受け入れ条件 12） | 7 文字の値は入らない | 無し |
| 停止理由を組む関数 | `NDF_RELAY_DIR` がある会話で、文に `REDMINE_API_KEY` があり、「キーを渡さない」の案内が無い（受け入れ条件 13） | 無し | 無し |

## 子の環境を作る処理と見守りの起動し直し（`session_env.py`・`progress/plan/keep.py`）

満たす決定: 決定 1・3・4、受け入れ条件 3・4・5・6・8・9・10

分け方の理由: 決定 4 の「一覧の各行と生成元の対応」のとおり、列の値だけでは表せない規則を定数と関数にし、子の環境を作る処理と文書の生成の両方がそれを読む。同じ規則を 2 か所に書かないためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `child_env` | `domains/relay/session_env.py` | 変更 | 変えない | Redmine のキーを外す行を消す。`NDF_RELAY_PIN` を外す処理は定数 `RELAY_PIN` を読む |
| `metered_env` | 同上 | 変更 | 変えない | 外す 3 個の変数を定数 `SHARED_MARKS` から読む |
| `tool_env`・`with_launched_ndf` | 同上 | 変更 | 変えない | 値の一部を外す変数の名前を、定数 `PARTIAL_DROPS` から読む |
| `restart_drop_rule` | `progress/plan/keep.py` | 新設 | `restart_drop_rule() -> tuple[frozenset[str], frozenset[str]]` | 起動し直しで呼び出し元から外す変数を、常に外す集合と、AWS を提供元に選んでいないときだけ外す集合（`aws-key`）の組で返す |
| `restart_env` | 同上 | 変更 | 変えない | 外す変数を `restart_drop_rule` から読む |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `PARTIAL_DROPS` | 定数（名前と、外す部分の説明の対応） | `domains/relay/session_env.py` | `PYTHONPATH`: NDF の `src`。`PATH`: 別のバージョンの NDF の `bin` |
| `SHARED_MARKS` | 定数 | 同上 | `NDF_SHARED_CONFIG_DIR`・`NDF_SHARED_SECURESTORAGE_CONFIG_DIR`・`NDF_ACCOUNT_GENERATION` |
| `RELAY_PIN` | 定数 | 同上 | `NDF_RELAY_PIN` |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `restart_drop_rule` | 環境変数の表を読めない | 表の形が違う | `facts.rows` | 呼び出し元へ返す（今の `restart_env` と同じ例外） | 今と同じ | 今と同じ |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `restart_drop_rule` | `keep.restart_env` の中の集合の組み立てと `provider_flag.metered_checked` | `grep -n 'def restart_env' -A13 plugins/ndf/src/ndf/progress/plan/keep.py` | 使う。今の組み立てをそのまま関数へ移す |

### 単体テストの観点

テストは `plugins/ndf/tests/progress/test_plan_keep.py`・`tests/domains/relay/test_relay_redmine_key.py` に置く。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `child_env` | `REDMINE_API_KEY` と表に無い変数が同じ値で残る（受け入れ条件 1・5）。`drop` の変数は無い（受け入れ条件 8） | `secret: true` の行を足しても結果が同じ（受け入れ条件 6） | 無し |
| `account_env`・`metered_env`・`key_env` | 親の Claude の認証の変数が無く、従量課金の接続と API キーでは資格情報の保存先が残る（受け入れ条件 9。今のテストのまま） | 無し | 無し |
| `restart_env` | 呼び出し元の `REDMINE_API_KEY` が同じ値で残る（受け入れ条件 4）。外す集合が `restart_drop_rule` と一致する | AWS を選んだときと選ばないときで `aws-key` の扱いが変わる | 認証の秘密があった計画は起動し直さない（受け入れ条件 10。今のテストのまま） |

## 文書の生成と環境変数の表（`checks/spec_render.py`・`contracts/domains/env.json`）

満たす決定: 決定 3・4・6、受け入れ条件 7

分け方の理由: 決定 4 のとおり、一覧の行を作る処理を `withheld_rows` に分け、`page_env` はセクションを並べるだけにする。生成のテストが、行の作り方を直接確かめられるようにするためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `withheld_rows` | `checks/spec_render.py` | 新設 | `withheld_rows() -> list[list[str]]` | 決定 3 の表の行（渡さない子・変数・止める理由）を、決定 4 の生成元から作る |
| `page_env` | 同上 | 変更 | 変えない | 今の表の後ろに「子へ渡さない変数」のセクションを足す。前置きに、決定 6 の伏せる範囲と、範囲の外の秘密を伏せる方法を書く |

`env.json` では、列の定義から `tmux_arg` を消し、行から `"tmux_arg": false` を消す。列 `child` の説明に「`drop`・`account-drop`・`account-only-drop` は、渡すと子が動かない変数か、違うアカウント・課金先で子が動く変数にだけ使う」を足す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `withheld_rows` | 止め方の値に、行の作り方の無いものがある | 表の `child` に新しい値を足し、生成を直していない | 値ごとの行の対応に無い値 | 止める（`CheckError`） | `ndf check` の指摘と終了コード 1 | 生成の処理に行を足してもう一度打つ |

### 単体テストの観点

テストは `plugins/ndf/tests/checks/test_spec_docs.py` に置き、決定 4 の振る舞いのテストの形で書く。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `withheld_rows` | 決定 4 の表の 6 つの起動の形で、関数を通して消えた変数と値の一部が消えた変数の集合が、生成した一覧の当たる行の変数の集合と等しい。どの行にも理由がある | NDF が値を入れ替える変数（決定 3 の表の後の 3 種類）は比べる対象から除く | 止め方の値を足して生成を直さないと `CheckError` |
| `page_env` | 生成した `env.md` がコミットした文書と一致する | 無し | 表を直して文書を作り直さないと落ちる |

## リリースの手順へ渡す環境（`domains/release/ndf_settings.py`・リリースの設定のスキーマ）

満たす決定: 決定 3、非機能（セキュリティ）

分け方の理由: 決定 3 のとおり、許可リストは既定ブランチの設定からだけ読む。`run_step` のシグネチャを変えずに済むように、許可リストを読む処理を `release_env_allow` に分け、`run_step` の中で呼ぶ。`run_step` を呼ぶ `trusted_steps.py` と `assemble.py` は、この設計で触るファイルに入っていない。こうすると、手順の設定をどのコミットから読むかにかかわらず、同じ許可リストを使える。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `release_env_allow` | `domains/release/ndf_settings.py` | 新設 | `release_env_allow(root: Path, *, git_of: Callable[[Path], Git] = Git) -> tuple[str, ...]` | リモートの既定ブランチ（`refs/remotes/<remote>/HEAD`）にコミットされた `.ndf/release.json` の `env_allow` を読む。読めなければ空 |
| `step_env` | 同上 | 変更 | `step_env(environ: Mapping[str, str], allow: Sequence[str]) -> dict[str, str]` | 列 `test_command` が真の変数と `allow` の変数だけを返す |
| `run_step` | 同上 | 変更 | 変えない | `step_env(os.environ, release_env_allow(root))` の環境で手順を流す |

シグネチャを変える理由: `step_env` はこれまで除外の規則で、許可する名前を受けなかった。許可リストに替えると、許可する名前を引数で受ける必要がある。`step_env` の呼び出し元は `run_step` だけである（`grep -rn 'step_env' plugins/ndf/src plugins/ndf/tests`）。

`NdfSettings` には `env_allow` を持たせない。手順の設定は PR のブランチから読むことがあり（`load_at`）、そこから許可リストを読ませないためである。

- `release_env_allow`
  - 副作用: 外部コマンド（`git show`）を 1 回

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `release_env_allow` | 既定ブランチの設定を読めない | `refs/remotes/<remote>/HEAD` が無い・ファイルが無い・JSON でない | `GitError`・`OSError`・`ValueError` | 既定値で続ける（空。列 `test_command` が真の変数だけを渡す） | 無し。資格情報が必要な手順は、今の `StepFailed` の文で失敗する | 既定ブランチに `env_allow` を足してもう一度打つ |
| `release_env_allow` | 値の形が違う | `env_allow` が配列でない・文字列でない要素 | 型の確かめ | 既定値で続ける（形の違う要素を除く） | 無し（スキーマの検査が既定ブランチへのマージの前に止める） | 同上 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `release_env_allow` | `core/route/lint.py` の `default_branch_env_allow` | `grep -rn 'def default_branch_env_allow' plugins/ndf/src/ndf` | 使えない。読むファイルとキー（`.ndf/project.json` の `test.env_allow`）が違う。`lint.py` を変えずに済むよう、同じ読み方（`refs/remotes/<remote>/HEAD` を git に辿らせる）だけを倣う |
| `step_env` の絞り込み | `testing.slots.allowed_env` | `grep -n 'def allowed_env' plugins/ndf/src/ndf/testing/slots.py` | 使う（`*` の前方一致もそのまま使える） |

### 単体テストの観点

テストは `plugins/ndf/tests/domains/release/test_release_steps_cli.py`・`tests/domains/crossreview/test_crossreview_round_tests.py`・`tests/route/test_lint.py` に置く。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `step_env`・`run_step` | 列 `test_command` が真の変数と、既定ブランチの `env_allow` の変数だけが渡る | `env_allow` が空なら、列 `test_command` が真の変数だけ | `REDMINE_API_KEY`・表に無い資格情報・`test.env_allow` だけに載せた変数が渡らない |
| `release_env_allow` | 既定ブランチの値を返す | 作業場所と PR のブランチの `.ndf/release.json` の値は読まない | 読めないときは空 |
| ラウンドテストと静的解析 | リリース専用の `env_allow` に載せた変数が、cross-review のラウンドテストのコマンドと push の前の静的解析の suite に渡らない | 無し | 無し |

## 手順書（`issue-trackers.md`・`relay.md`・`relay-background.md`・`release-steps.md`）

満たす決定: 決定 1・2・3

分け方の理由: 手順書は関数を持たないので、直す中身だけを書く。設計書の構成要素の表の行に対応する。

| ファイル | 直す中身 | 決定 |
| --- | --- | --- |
| `skills/development-workflow/references/issue-trackers.md` | 「ラッパーを通さずに会話を始める」と「次のプロセスは API キーを持たない」を、「キーを入れたシェルから始めれば、ラッパーの会話・レーン・作業を任せた AI でもチケットを読み書きできる」に書き直す。キーがあっても、書き込んでよいのは共通原則 C8 を満たすときだけだと書く | 1 |
| `skills/development-workflow/references/relay.md`・`relay-background.md` | 接続と承認待ちの案内を、`ndf relay ls` の各行の `attach` を打つ形に書き直す。自分で `tmux attach` を打つと端末の環境がサーバーへ送られることを書く | 2 |
| `skills/release/references/release-steps.md` | リリースの手順に資格情報が必要なときは、既定ブランチの `.ndf/release.json` の `env_allow` に名前を足すこと、`test.env_allow` には足さないことを書く | 3 |
