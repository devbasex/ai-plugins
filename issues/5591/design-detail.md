# NDF が起動する会話と処理: 親の環境変数を、秘密も含めてそのまま受け継ぐ の詳細設計（#5591）

元の設計書は [design.md](./design.md) にある。決定の番号は設計書の「決定の記録」を、受け入れ条件の番号は要求仕様書（[requirements.md](./requirements.md)）を指す。

この文書で使う呼び名は次のとおりである（詳しくは設計書の「今の姿」）。

| 呼び名 | 意味 |
| --- | --- |
| レーン | 並列開発計画の作業ごとの会話。NDF が tmux のセッションの中で起動する |
| ラッパー | ペインの中で claude の会話を起動し、アカウントの切り替えや再起動を受け持つ `ndf relay run` のプロセス |
| リレーハブ | レーンの起動・再起動・停止のリクエストを処理する仕組み。常駐するプロセスではなく、リクエストしたプロセスのうち排他（`hub.lock`）を取れたものが処理する |
| 受付箱 | リクエストのファイルを置くディレクトリ（この設計では `relay/hub/requests-v3/`） |
| 起動の印 | 起動ごとに作る無作為の値。tmux のセッションに `@ndf_start` として付け、片付けで止めるセッションを確かめる |
| マーカー | 登録簿のレーンの行に書く `pending`。起動中・回復中・片付け中の段階を示す |
| 残す（リクエストを） | 処理せずに受付箱に置いたまま後回しにすること。消すことではない |
| `ndf-lanes-v2` | この設計で NDF がレーンを起動する tmux のソケットの名前。新しい名前にするのは、旧版が起動したサーバーにペインを作らないためである（設計書の決定 2） |
| `ndf-lanes` | 旧版がレーンを起動していた tmux のソケットの名前。更新の前から動いているレーンは、最後のレーンが終わるまでこちらで動き続ける |
| 起動の排他（`admit.lock`） | `<状態の保存先>/parallel/admit.lock` の `flock`。計画のレーンの起動の許可と、中継の起動・再起動が、同じマシンで本数を 1 つずつ判定するための排他で、`hub.lock` より先に取る（今の `durable_locks.admit_lock`） |

## モジュールマップ

この詳細設計では、次のファイルを新設・変更する（`*` は新設）。テストのファイルは各構成要素の「単体テストの観点」で指し、ここには載せない。

```text
plugins/ndf/
├── bin/
│   └── env_receive.py *            環境の受け取り（標準ライブラリだけ）
├── contracts/
│   └── domains/env.json             環境変数の表
├── docs/contracts/env.md            生成する文書
├── skills/
│   └── development-workflow/references/{issue-trackers,relay,relay-background}.md
└── src/ndf/
    ├── __main__.py
    ├── adapters/{redmine,run_log}.py
    ├── checks/spec_render.py
    ├── domains/relay/{hub,tmux,registry,cli,session_env,procinfo}.py
    ├── domains/relay/env_handoff.py *
    ├── domains/release/acceptance_record.py
    ├── domains/records/{issues_entry,close_release}.py
    ├── domains/tickets/read.py
    └── progress/plan/keep.py
```

依存の向き: `hub` → `env_handoff`・`tmux`・`registry`・`session_env` の一方向である。`tmux` は、ディレクトリの安全の確かめ（`safe_dir`）だけを `env_handoff` から読み、`env_handoff` は `tmux` を読まない。`env_handoff` は `bin/env_receive.py` をファイルのパスから読み込み、受け渡しの形（ヘッダーの長さ・応答のバイト）と、フレームの読み書き（`write_frame`・`read_frame`）・ディレクトリの安全の確かめ（`safe_dir`）だけを使う。`env_receive.py` は `ndf` のパッケージを読まない。この設計で、`checks/spec_render.py` が新たに `session_env` と `keep` の定数と関数を読むようになる。`checks` は層の決まり（`checks/rules.json` の `layers`）の外にあるので、この向きの依存は決まりに反しない（`checks` は今も `domains.settings` を読んでいる）。循環は無い。

分け方の理由: 受け取りの側は tmux のペインで `python -I` で動き、NDF の仮想環境も `ndf` のパッケージも読めない（決定 2）。そのため、受け渡しの形と、フレームの読み書き・ディレクトリの確かめ方は `env_receive.py` だけが持ち、送る側の `env_handoff` はそのファイルを読み込んで同じ定数と関数を使う。こうすると、受け渡しの形を 2 か所に書かずに済む（Value 8）。tmux を打つ処理は `tmux.py` だけに置き、ソケットの受け渡しは `env_handoff.py` に分ける。tmux のテストと受け渡しのテストを、互いの偽の部品なしで書けるようにするためである。起動の順序（ソケットを作る → レーンを止める → tmux を打つ → 受け渡す → 確かめる → 片付ける）と排他は、今も起動を組み立てている `hub.py` に置く。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/bin/env_receive.py` | 新設 | ペインで最初に動き、ソケットから受け取った環境で `bin/ndf` を exec する | 標準ライブラリ | モジュール | `main`・`parse_args`・`receive`・`pane_env`・`safe_dir`・`write_frame`・`read_frame`・`env_bytes`・`exec_fits`（新設） |
| `plugins/ndf/src/ndf/domains/relay/env_handoff.py` | 新設 | ソケットを置くディレクトリを決め、待ち受けを作り、環境を 1 回だけ渡す | `bin/env_receive.py`（ファイル） | `Listener`・モジュール | `handoff_dir`・`open_listener`・`Listener.close`・`deliver`・`receiver_path`・`pane_command`（新設） |
| `plugins/ndf/src/ndf/domains/relay/tmux.py` | 変更 | 所属先のソケットの絶対パスと最小の環境で tmux を打つ | `ndf.testing.slots`・`ndf.contracts.facts`・`env_handoff`（`safe_dir` だけ） | `Tmux`・`Started`・モジュール | `socket_path`・`socket_dir`・`minimal_env`・`resolve_exe`・`attach_command`・`socket_state`・`Tmux.on`・`Tmux.kill_marked`・`Tmux.discard`・`classify_listing`・`classify_kill`・`classify_stop`・`Tmux.stop_marked`（新設）、`Tmux.__init__`・`Tmux._run`・`Tmux.start`・`Tmux.has`（変更）、`new_session_args`（削除） |
| `plugins/ndf/src/ndf/domains/relay/hub.py` | 変更 | リクエストしたプロセスのリクエストだけを処理し、ソケットで環境を渡してレーンを起動する | `env_handoff`・`tmux`・`registry`・`session_env`・`account_registry` | `Context`・`Outcome`・モジュール | `lane_server`・`_owner_of`・`_triage`・`_settle_cleanups`・`_run_cleanup`・`_recover_launch`・`_retry_orphan`・`ensure_sweeper`・`sweep`・`_start_verdict`（新設）、`submit`・`drain`・`spawn`・`restart`・`stop`・`_launch`・`_confirm`・`spawn_env`・`listing`・`_spawn_admitted`・`_over_cap`（変更） |
| `plugins/ndf/src/ndf/domains/relay/procinfo.py` | 変更 | レーンのロックを実際に持つプロセスを特定する | `registry`（`wrapper.json` を読む）・`identity` | モジュール | `lock_holder`・`process_state`（新設） |
| `plugins/ndf/src/ndf/domains/relay/registry.py` | 変更 | 登録簿の行の所属先と、起動中・片付け中のマーカーのキーを持つ | — | モジュール | `mark_cleanup`・`clear_cleanup`・`cleanups`・`lane_row`・`add_orphan`・`drop_orphan`・`orphans`（新設） |
| `plugins/ndf/src/ndf/domains/relay/stop_signal.py`・`wrapper.py` | 変更 | NDF の停止は、起動の印かロックを持つプロセスの識別を名前に入れた宛先付きの通知（`stop.mark-<印>`・`stop.holder-<PID>-<起動時刻>`）として置き、利用者の `touch` する `stop` と分ける。ラッパーは `stop` と自分宛ての通知で止まる。`ndf-files` の表に宛先付きの通知の行を足す | `facts` | モジュール | `location_stop`・`has_stop`（引数 `mark`・`holder` を足す）・`holder_token`（新設）、`wrapper.Wrapper` の停止シグナルを読む箇所（`NDF_RELAY_MARK` を渡す） |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | 変更 | `ndf relay stop` の個別の停止で、所属先のサーバーを引いてからリクエストする。NDF が内部で起動する副命令 `ndf relay sweep --lock-fd <番号>` を足す | `hub` | モジュール | `_stop_one`（変更）、`hub_context`（呼ぶ引数を 1 つ足すだけ）、`ndf relay sweep` の入口（新設。`--lock-fd` を受けて `hub.sweep` を呼ぶだけ） |
| `plugins/ndf/src/ndf/domains/relay/session_env.py` | 変更 | Redmine のキーを外す行を消し、止める変数の一部を定数にする | `facts`・`account_registry` | モジュール | `child_env`・`metered_env`・`tool_env`・`with_launched_ndf`（変更）。定数 `PARTIAL_DROPS`・`SHARED_MARKS`・`RELAY_PIN`（新設） |
| `plugins/ndf/src/ndf/__main__.py` | 変更 | 起動の直後にキーを環境から取り除く呼び出しを消す | — | モジュール | 最上位の文だけ |
| `plugins/ndf/src/ndf/adapters/redmine.py` | 変更 | キーを使う時に環境から読む | `run_log` を読まなくなる | モジュール | `held_key`・`no_key_reason`（変更）、`take_key`・`keyed_start_hint`（削除） |
| `plugins/ndf/src/ndf/adapters/run_log.py` | 変更 | 伏せる値を環境と表と値の形だけから作る | — | モジュール | `secret_values`（変更）、`add_secret`（削除） |
| `plugins/ndf/src/ndf/domains/release/acceptance_record.py`・`domains/records/issues_entry.py`・`domains/records/close_release.py`・`domains/tickets/read.py` | 変更 | 停止理由の文から、ラッパーの会話向けの案内を外す | `redmine` | モジュール | 停止理由を組む関数（`keyed_start_hint` を呼ぶ 4 か所。シグネチャは変えない） |
| `plugins/ndf/src/ndf/progress/plan/keep.py` | 変更 | 起動し直しで外す変数の規則を 1 つの関数にまとめる | `facts`・`provider_flag` | モジュール | `restart_drop_rule`（新設）、`restart_env`（変更） |
| `plugins/ndf/src/ndf/checks/spec_render.py` | 変更 | `env.md` に「子へ渡さない変数」のセクションと、伏せる範囲の説明を足す | `session_env`・`keep`・`provider_flag` | モジュール | `withheld_rows`（新設）、`page_env`（変更） |
| `plugins/ndf/contracts/domains/env.json` | 変更 | 列 `tmux_arg` を消し、列 `child` の説明に止めてよい 2 つの理由を書く | — | 表 | — |
| `plugins/ndf/docs/contracts/env.md` | 変更 | `ndf check --write-spec` で作り直す | — | 生成物 | — |
| `plugins/ndf/skills/development-workflow/references/issue-trackers.md`・`relay.md`・`relay-background.md` | 変更 | キーを持つ会話の始め方と接続の案内を書き直す | — | 手順書 | — |

## 環境の受け取り（`bin/env_receive.py`）

満たす決定: 決定 2、受け入れ条件 2・5・14

分け方の理由: 決定 2 のとおり、ペインで最初に動くプログラムは `bin/ndf` より前に動く必要がある。そのため、標準ライブラリだけで書く。引数の読み取り（`parse_args`）・受け取り（`receive`）・exec に渡す環境の組み立て（`pane_env`）を分けるのは、exec と本物のソケットを使わずに、それぞれをテストできるようにするためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `main` | `bin/env_receive.py` | 新設 | `main(argv: list[str], execve=os.execve, now=time.time) -> int` | 引数を読み、環境を受け取れたときだけ `execve` を呼ぶ。受け取れなければ理由を標準エラーへ出して終わる |
| `parse_args` | `bin/env_receive.py` | 新設 | `parse_args(argv: list[str]) -> Args` | `<ソケット> <期限の時刻> <スタックの上限> -- <コマンド…>` を読み、コマンドの `--name` の次の値をレーンの名前にする |
| `receive` | `bin/env_receive.py` | 新設 | `receive(args: Args, now: Callable[[], float], connect: Callable[[], socket.socket], ready: Callable[[dict[str, str]], dict[str, str]]) -> dict[str, str]` | ソケットを置いたディレクトリとソケットのファイルが自分の権限に属することを確かめてから接続し、名前のフレームを送り、環境のフレームを受け取る。受け取った環境を `ready` に渡し、`ready` が exec に使う最終の環境を返したときだけ受け取り済みの応答（`ACK`）を返し、起動の許可を待つ。返すのは `ready` が返した最終の環境である |
| `ready`（`main` の中で組む関数） | `bin/env_receive.py` | 新設 | `ready(received: dict[str, str]) -> dict[str, str]` | `ACK` の前に、exec できる状態をそろえる。(1) `pane_env(received, os.environ)` で最終の環境を作る。(2) `fit_stack(args.stack)` でスタックの上限のソフトの値をそろえる。(3) そろえた後の上限と最終の環境で、`reserve` を 0 にして `exec_fits` を確かめ直す。足した 6 つの変数の実際のバイト数が `TMUX_RESERVE` を超えたときも `NotRunnable` を上げる。収まらなければ `NotRunnable` を上げる |
| `fit_stack` | `bin/env_receive.py` | 新設 | `fit_stack(want: Optional[int], getrlimit=resource.getrlimit, setrlimit=resource.setrlimit) -> Optional[int]` | `RLIMIT_STACK` のソフトの値を `want`（None は無制限）にする。ハードの値が `want` より低ければハードの値にする。設定した後のソフトの値（None は無制限）を返す |
| `safe_dir` | `bin/env_receive.py` | 新設 | `safe_dir(path: Path, uid: int, use: Literal["handoff", "tmux"] = "handoff") -> Optional[str]` | `path` が絶対パスで、祖先も含めて別の利用者が差し替えられないディレクトリかを確かめる（下の規則）。最後のディレクトリの権限の条件は `use` で選ぶ。安全なら None、そうでなければ理由 |
| `write_frame` | `bin/env_receive.py` | 新設 | `write_frame(sock: socket.socket, body: bytes, deadline: float, now: Callable[[], float]) -> None` | 長さのヘッダーと本体を、全部送り終えるまで送る |
| `read_frame` | `bin/env_receive.py` | 新設 | `read_frame(sock: socket.socket, limit: int, deadline: float, now: Callable[[], float]) -> bytes` | 長さのヘッダーを読み、`limit` 以下なら、宣言した長さを全部受け取るまで読む |
| `pane_env` | `bin/env_receive.py` | 新設 | `pane_env(received: Mapping[str, str], own: Mapping[str, str]) -> dict[str, str]` | 受け取った環境に、tmux がペインに入れる 6 つの変数（`TMUX_VARS`）を `own` から足す |

`Args` は `NamedTuple(socket: str, deadline: float, stack: Optional[int], command: list[str], name: str)` とする。`stack` は依頼したプロセスのスタックの上限のソフトの値（バイト数。`unlimited` は None）である。`HandoffBroken` は、フレームを読み書きできないことを表す `env_receive.py` の例外である。`NotRunnable` は、受け取った環境と引数では exec できないことを表す `env_receive.py` の例外で、理由の文を持つ。

- `main`
  - 事前条件: 引数は `env_handoff.pane_command` が組んだ形である
  - 事後条件: 起動の許可を受け取ったときだけ、`receive` が返した最終の環境（`ready` が組み、確かめ直した環境）で `command[0]` が exec される。それ以外では exec されない
  - 副作用: Unix ソケットへの接続、スタックの上限の設定（`resource.setrlimit`）、標準エラーへの出力、`os.execve`
- `receive`
  - 事前条件: `args.deadline` は UNIX 時刻である
  - 事後条件: 返した辞書は、名前と値がどちらも文字列の組だけからなり、`ready` が返した最終の環境である。接続の前に、`safe_dir(<ソケットのディレクトリ>, os.getuid())` が None で、ソケットのファイルを `lstat` で読んだ結果がソケットの種類で所有者が自分であることを確かめている。どちらかに当たらなければ接続しない。`ACK` を送るのは、`ready` が例外を上げずに返した後だけである。`ready` が `NotRunnable` を上げたら、`ACK` を送らずに接続を閉じ、例外をそのまま `main` へ上げる
  - 副作用: ソケットの読み書き。操作ごとに、期限までの残りの時間をタイムアウトにする
- `ready`・`fit_stack`
  - 順序: 最終の環境を作る → スタックの上限をそろえる → 確かめ直す、の順で行い、すべて `ACK` の前に終える。確かめ直しには、ペインの 6 つの変数を足した最終の環境と、そろえた後のソフトの値から下の式で決めた上限を使う
  - 異常: 確かめ直しで収まらなければ `NotRunnable`（理由は `exec_fits` の文）。`setrlimit` が失敗したら、設定せずに今のソフトの値で確かめ直す
- `read_frame`・`write_frame`
  - 事後条件: `read_frame` は、宣言した長さのバイト列をちょうど返す。ストリームでは 1 回の送信と 1 回の読み取りが対応しないので、ヘッダーも本体も、足りなければ読み足す
  - 異常: 読み終える前に相手が切った（長さ 0 の読み取り）・宣言した長さが `limit` を超える・期限を過ぎた、のどれでも `HandoffBroken` を上げる

受け渡しの順と各フレームの形は次のとおりである。受け取りの側と送る側は、どちらもこの表のとおりに読み書きする。

| 順 | 向き | 形 | 上限 |
| --- | --- | --- | --- |
| 1 | 受け取り → 送る側 | 名前のフレーム: 4 バイトの長さ（ビッグエンディアンの符号なし整数）と、レーンの名前の UTF-8。空の名前と、UTF-8 として読めないバイト列は形の違いとする | `NAME_BYTES_MAX` |
| 2 | 送る側 → 受け取り | 環境のフレーム: 同じ長さのヘッダーと、名前と値の文字列の組だけからなる JSON の UTF-8 | `FRAME_BYTES` |
| 3 | 受け取り → 送る側 | `ACK` の 1 バイト | 1 |
| 4 | 送る側 → 受け取り | `GO` の 1 バイト | 1 |

`safe_dir` の規則: `path` は絶対パスでなければならない。`/` から順に各要素を `lstat` で確かめる。各ディレクトリは、所有者が root か `uid` で、グループかほかの利用者が書き込めるならスティッキービットを持つ（`/tmp` など）。シンボリックリンクの要素は、所有者が root か `uid` で、置かれたディレクトリがこの規則を満たすときだけ辿り、辿った先も同じ規則で確かめる（macOS の `/tmp` → `/private/tmp`）。最後のディレクトリは、シンボリックリンクでなく、所有者が `uid` である。権限の条件は使い道で分ける。受け渡し用（`use="handoff"`。送る側の `handoff_dir` と受け取りの側の `receive`）では、権限を `0700` ちょうどに限る。禁止の bit が無いことだけを見ると、所有者が書き込めない `0500` も通り、待ち受けを作れないためである。tmux 用（`use="tmux"`。`tmux.socket_dir`）では、所有者が読み書きと実行をでき、ほかの利用者の権限（`S_IRWXO`）を持たないことを条件にする。tmux 3.2 が `-L` のときに行う確かめに、ソケットを作るのに要る所有者の権限を足した条件である。祖先の規則は、どちらの使い道でも同じ関数で確かめる。別の利用者が祖先を書き換えられると、最後のディレクトリだけを確かめても、確かめた後にパスを差し替えられるためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `parse_args` | 引数の形が違う | `--` が無い・期限が数でない・スタックの上限がバイト数でも `unlimited` でもない・`--name` が無い | `parse_args` | 止める | 標準エラーに「env_receive: 引数の形が違う」、終了コード 2 | 無し。リクエストした側が期限切れで片付ける |
| `receive` | 接続先を信頼できない | ソケットのディレクトリかその祖先が `safe_dir` の規則に当たらない・ソケットのファイルがソケットでないか所有者が違う | 接続の前の `safe_dir` と `lstat` | 止める（中止）。接続しない | 標準エラーに理由、終了コード 1。値は出さない | 無し。再実行しない（ペインごと終わる） |
| `receive` | 接続できない | ソケットが消えた・権限が違う | `connect` | 止める（中止） | 標準エラーに理由、終了コード 1。値は出さない | 無し。再実行しない（ペインごと終わる） |
| `receive` | 期限 D（決定 2 の「待つ期限」の起動の期限）を過ぎた | 送る側が遅い・止まった | 各操作の前の残り時間の計算と `socket.timeout` | 止める（中止） | 同上 | 同上 |
| `receive` | 許可の前に切断された | 送る側が名前の不一致・期限切れで閉じた。ヘッダーか本体の途中で切れた場合も含む | `read_frame` の長さ 0 の読み取り | 止める（中止） | 同上 | 同上 |
| `receive` | 受け取った内容が環境の形でない | 長さが上限 `FRAME_BYTES` を超える・JSON でない・文字列でない値 | 長さの読み取りと JSON の検査 | 止める（中止） | 同上 | 同上 |
| `receive`（`ready`） | 受け取った環境では exec できない | ペインの変数を足した最終の環境と引数が、そろえた後のスタックの上限で決まる合計の上限か、1 つの文字列の上限を超える | `ready` の `exec_fits` | 止める（中止）。`ACK` を送らない | 標準エラーに `exec_fits` の理由、終了コード 1。値は出さない | 無し。送る側は `ACK` の前の切断として起動の失敗にする。止める前の `hub` の確かめ（下の「実行する側の上限をそろえる」）を通った依頼では起きない |
| `main` | exec に失敗した | `bin/ndf` が無い・実行できない | `os.execve` の `OSError` | 止める | 標準エラーに理由、終了コード 1 | 無し。リクエストした側の起動の確認（`_confirm`）が失敗として片付ける |

設計書の決定に無い扱い: 受け取った内容の長さの上限 `FRAME_BYTES` をここで決める（下の「内部のデータと定数」）。上限が無いと、壊れた長さを読んだときに、期限まで大きな読み取りを続けるためである。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `HEADER_BYTES` | 定数 | `bin/env_receive.py` | 4（長さを表すビッグエンディアンの符号なし整数） |
| `ENV_BYTES_MAX` | 定数 | `bin/env_receive.py` | 6,291,456 バイト（6 MiB）。exec に渡す生の環境の大きさ（`env_bytes`。名前と値を `os.fsencode` したバイト数に、`=` と終端の 2 バイトを足した和）の上限である。Linux の `execve` が受け付ける引数と環境の文字列の合計は、スタックの上限が無制限でも `_STK_LIM`（8 MiB）の 4 分の 3 の 6,291,456 バイトまでで、環境だけでもこれを超えられない（下の「合計の上限」の式）。macOS の合計の上限 `ARG_MAX` は 1,048,576 バイトである。そのため、OS が受け付ける環境はこの上限で断られない。2026-12-11 に Ubuntu 22.04（カーネル 7.0）で、スタックの上限を無制限にしたプロセスから、5,200,209 バイトの環境で `execve` できることと、6.5 MB の環境では `Argument list too long` になることを確かめた |
| `FRAME_BYTES` | 定数 | `bin/env_receive.py` | 6 × `ENV_BYTES_MAX` + 16 バイト（37,748,752 バイト）。環境のフレームの本体（JSON）の上限である。生の環境と JSON では大きさが違う。JSON は `ensure_ascii=True` で書くので、生の 1 バイトは最も長くて 6 バイト（制御文字や `os.environ` のサロゲートの `\u00XX`・`\udcXX`）になり、名前と値の組ごとの引用符・区切りも 6 バイトで、組ごとの生の 2 バイトの 3 倍に収まる。そのため、`ENV_BYTES_MAX` 以内の環境は、どんな文字を含んでもこの上限を超えない |
| `NAME_BYTES_MAX` | 定数 | `bin/env_receive.py` | 1024（名前のフレームの本体の上限。レーンの名前はこれより短い） |
| `ACK` | 定数 | `bin/env_receive.py` | `b"\x06"`（受け取り済み） |
| `GO` | 定数 | `bin/env_receive.py` | `b"\x01"`（起動の許可） |
| `TMUX_VARS` | 定数 | `bin/env_receive.py` | `TERM`・`COLORTERM`・`TERM_PROGRAM`・`TERM_PROGRAM_VERSION`・`TMUX`・`TMUX_PANE` |
| `TMUX_RESERVE` | 定数 | `bin/env_receive.py` | 4,096。`TMUX_VARS` を足す前の環境で `exec_fits` を確かめるときに、6 つの変数のために足す予備のバイト数。`hub` の止める前の確かめだけが使い、`ready` は 0 を渡す |

大きさの上限は、生の環境（`ENV_BYTES_MAX`）と JSON の本体（`FRAME_BYTES`）で分ける。送る側の上限の確かめは生の環境の大きさだけで行い、JSON にした後の大きさでは断らない。`hub.spawn`・`hub.restart` は、動いているレーンを止める前（今の `_checked_env` の確かめと同じ所）に `env_handoff` を通して `env_bytes` を読み、`ENV_BYTES_MAX` を超えれば「<名前> へ渡す環境が <バイト数> バイトで、上限 <上限> バイトを超える」と `precondition` を返す。止めた後に上限で断ることは無い。

exec できるかの確かめは、受け渡しの上限とは別に行う（`env_receive.exec_fits(env: Mapping[str, str], argv: Sequence[str], limit: int, page: int, reserve: int) -> Optional[str]`。収まれば None、収まらなければ理由）。`ENV_BYTES_MAX` は受け渡しの形の上限で、OS が `execve` で受け付けるかは、引数と環境の合計の上限と、Linux では 1 つの文字列の上限で決まる（[Linux の execve(2)](https://www.man7.org/linux/man-pages/man2/execve.2.html)・[`MAX_ARG_STRLEN` の定義](https://raw.githubusercontent.com/torvalds/linux/master/include/uapi/linux/binfmts.h)）。

- 数え方: 引数は 1 つずつ、環境は 1 つの変数を `名前=値` と終端の NUL を合わせた 1 つの文字列として数える。合計は、すべての文字列のバイト数とポインタの大きさの和に、引数 `reserve` を足した値である。`reserve` は、まだ足していない変数のための予備で、呼び出し元で分ける。動いているレーンを止める前の `hub` は、tmux がペインで足す 6 つの変数がまだ入っていない受け渡しの環境で確かめるので、`reserve` に予備 `TMUX_RESERVE`（4,096 バイト）を渡す。ペインの受け取りの `ready` は、6 つの変数を足した後の最終の環境で確かめるので、`reserve` に 0 を渡す。足した変数は実際のバイト数で数えに入るので、予備を二重に足さない。`ready` は、足した 6 つの変数の実際のバイト数（`名前=値` と NUL とポインタ）が `TMUX_RESERVE` を超えたときは、`hub` の確かめの前提が崩れたとして `NotRunnable` を上げる。こうすると、`hub` で通った環境は、6 つの変数が予備に収まる限り `ready` でも通る
- 1 つの文字列の上限: Linux では `32 × page`（`page` は `os.sysconf("SC_PAGE_SIZE")`。4 KiB のページなら 131,072 バイト、64 KiB のページなら 2,097,152 バイト）で、環境の変数は `名前=値` と NUL を合わせた長さで比べる。macOS には 1 つの文字列の上限が無いので見ない
- 合計の上限 `limit`: Linux のカーネルと同じ式で、`execve` を呼ぶプロセスのスタックの上限（`RLIMIT_STACK` のソフトの値）から決める（[合計の上限の計算](https://github.com/torvalds/linux/blob/master/fs/exec.c)・[`ARG_MAX`](https://github.com/torvalds/linux/blob/master/include/uapi/linux/limits.h)）。式は `max(min(スタックの上限 ÷ 4, 6,291,456), 131,072)` である。6,291,456 バイトは `_STK_LIM`（8 MiB）の 4 分の 3 で、スタックの上限が無制限（`RLIM_INFINITY`）でもこの値になる。131,072 バイトは `ARG_MAX` で、ページの大きさによらない下限である。`32 × page` は 1 つの文字列の上限で、合計の上限には使わない。macOS では `os.sysconf("SC_ARG_MAX")` を使う
- 実行する側の上限をそろえる: 後継が exec できる上限は、動いているレーンを止める前に `hub` が確かめ、確かめられなければ止めずに `precondition` を返す。ペインで `execve` するのは tmux のサーバーの子で、ペインはサーバーのスタックの上限を受け継ぐ。ソフトの値はペインの受け取りが `fit_stack` でそろえられるが、ハードの値はサーバーより上げられない。そのため、`ndf-lanes-v2` のサーバーに別のセッションが残ると、後継はそのサーバーのハードの値に縛られる。たとえば依頼したプロセスのソフトの値が 8 MiB でも、サーバーのハードの値が 1 MiB なら、後継の合計の上限は 262,144 バイトになり、400 KiB の環境では exec できない（2026-12-11 に Ubuntu 22.04 で、ソフトとハードを 1 MiB にしたシェルから 400,000 バイトの環境で `execve` すると `Argument list too long` になり、8 MiB では通ることを確かめた）。後継がどのサーバーの下で起動するかは、動いているレーンを止める前には確定できない。確かめた時点でソケットがあっても、止めるレーンが最後のセッションならその停止でサーバーは終わり、ソケットが無くても、起動中の印を保存して排他を放した別のレーンの依頼元が、自分の低い上限で先にサーバーを作りうる（設計書の決定 2 の「起動の間の排他」）。そのため、`hub` はサーバーのハードの値を読まず、次の順で確かめる
  1. 依頼したプロセスの `resource.getrlimit(RLIMIT_STACK)` のソフトの値を `want` とする。ペインのコマンドの引数 `<スタックの上限>` にもこの値（バイト数か `unlimited`）を載せる
  2. 動いているレーンを止める依頼（再起動と置き換えで、レーンのラッパーのロックが取られている。`identity.lock_held`）は、スタックの上限によらずカーネルが受け付ける下限（上の式の下限 131,072 バイト。macOS では `SC_ARG_MAX`）で `exec_fits` を確かめる。どのサーバーの下で起動しても、この下限は保証できるからである。普段の環境はこの下限に収まるので、tmux の呼び出しは増えない
  3. 新しい起動と、止めるレーンが無いと確かめた再起動と置き換え（ラッパーのロックが取られていない。旧ラッパーが既に終わった登録行の再開を含む）は、`want` から上の式で決めた `limit` で確かめる。低い上限のサーバーの下で起動して失敗しても、動いていたレーンは無く、失敗はペインの受け取りが `ready` で確かめ直して返す
  4. 収まらなければ、動いているレーンを止めずに `precondition` を返す。止める依頼の文は「<名前> の環境と引数は <バイト数> バイトで、どの tmux のサーバーの下でも起動できる大きさ（<下限> バイト）を超えるので、止める前に後継の起動を保証できない。環境を減らすか、`ndf relay stop` で止めてから新しく起動する」とする。新しい起動の文は「<名前> の環境と引数では、tmux のサーバーの下で起動できない: <理由>」とする

  ロックの有無はファイルの `flock` を試すだけで、tmux は打たない。ロックが取られているか確かめられないときは、動いているとみなして手順 2 で判定する。

  代償: 環境と引数が 131,072 バイトを超えるレーンは、ラッパーが動いている間は再起動と置き換えを断られる。止めてから新しく起動すれば、依頼したプロセスの上限で進められる。採らなかった案: `ndf-lanes-v2` のサーバーのハードの値を読んで判定する（読んだサーバーが停止の後も残るとは限らず、最後のセッションの停止と、別のレーンの先のサーバーの作成のどちらでも外れる）

  ペインの受け取りは、`ACK` の前に `fit_stack(want)` でソフトの値をそろえ、最終の環境で確かめ直す（上の `ready`）。テストでは、依頼したプロセスのソフトの値が 8 MiB で環境と引数が 400 KiB の再起動と置き換えが、ラッパーのロックが取られているときは、tmux を打たずに、動いているレーンを止めずに `precondition` で返ることを確かめる。同じ大きさの新しい起動と、旧ラッパーが終わってロックの無い登録行の再起動は、`want` で確かめて進むことを確かめる。`hub` の確かめを下限ちょうど（予備 4,096 バイトを含めて 131,072 バイト）で通った環境に、偽のペインの 6 つの変数（合計 4,096 バイト以下）を足して `ready` に渡すと、上限 131,072 バイトでも `NotRunnable` にならないことも確かめる

- 確かめる時機: `hub.spawn`・`hub.restart` は、`env_bytes` と同じ所（動いているレーンを止める前）で、ペインが exec する `bin/ndf relay run …` の引数と渡す環境で、上の手順 1〜4 のとおりに `exec_fits` を呼び、理由があれば手順 4 の文で `precondition` を返す

受け渡しの形の定数と、`write_frame`・`read_frame`・`safe_dir`・`env_bytes` は、このファイルだけが持つ。送る側の `env_handoff` は、このファイルを読み込んで同じ定数と関数を使う。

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
| `parse_args` | 決定 2 の形の引数から、ソケット・期限・スタックの上限・コマンド・名前を読む | `--name` が最後の要素のとき | `--` が無い・期限が数でない・`--name` が無いと終了コード 2 |
| `receive` | 名前を送り、環境を受け取り、偽の `ready` が返した最終の環境で `ACK` を返し、`GO` を受けてその環境を返す。`ready` を呼ぶのは環境のフレームを読み終えた後で、`ACK` を書くのは `ready` が返った後である（偽のソケットに書かれた順で確かめる） | 期限ちょうどの時刻（過ぎたとみなして中止する） | 接続の失敗・期限切れ・許可の前の切断・`ACK` を返しただけで `GO` が来ない・長さが `FRAME_BYTES` を超える・文字列でない値、のどれでも中止する。ソケットのディレクトリの祖先がほかの利用者の書き込めるスティッキーでないディレクトリのとき・ソケットのファイルの所有者が違うときは、接続しない。許可の後の切断では辞書を返す |
| `exec_fits` | 偽の `limit` に収まる環境と引数で None | `reserve` を足した合計がちょうど `limit` で None、1 バイト超えると理由。`page` が 4,096 のとき、`名前=値` と NUL を合わせて 131,072 バイトの変数で None、1 バイト超えると理由。`page` が 65,536 のときは 2,097,152 バイトが境界になる。値だけが 131,072 バイト未満でも、名前と `=` と NUL を足して超える変数は理由を返す。`limit` の式は、スタックの上限 256 KiB・ページ 64 KiB で 131,072（下限。`32 × page` の 2,097,152 ではない）、8 MiB で 2,097,152、無制限で 6,291,456 になる | 無し（そろえ方と止める前の確かめは下の 2 行） |
| `ready`・`fit_stack` | 偽の `setrlimit` でソフトの値を `Args.stack` にそろえ、ペインの 6 つの変数を足した最終の環境で `exec_fits` を通れば、その環境を返す。偽のソケットには、`setrlimit` の呼び出しより後に `ACK` が書かれる | ハードの値が `Args.stack` より低いとき、ソフトの値はハードの値になる。受け取った環境だけなら収まり、ペインの変数を足すと超える環境は、`ACK` を書かずに `NotRunnable` で終わる | そろえた後の上限で収まらないとき・`setrlimit` が失敗して今の値でも収まらないときは、`ACK` を書かずに終了コード 1 で終わり、`execve` を呼ばない |
| `hub` の止める前の確かめ（`exec_fits` の手順 1〜4） | 環境と引数が 131,072 バイトの下限に収まる依頼は、tmux を打たずに進む | 依頼したプロセスのソフトの値が 8 MiB、環境と引数が 400 KiB の再起動と置き換えは、`ndf-lanes-v2` のソケットの有無によらず、tmux を打たずに、動いているレーンを止めずに `precondition` で返る。同じ大きさの新しい起動は 8 MiB から決めた上限で進む | 無し |
| `env_bytes`・`FRAME_BYTES` | 制御文字・サロゲート・4 バイトの UTF-8 の文字だけからなる値で、生の大きさがちょうど `ENV_BYTES_MAX` の環境を JSON にしても `FRAME_BYTES` を超えず、受け取れる。1 つの変数が 131,072 バイト未満で、合計が 5 MiB の環境（4 MiB を超える）も、送る側の上限で断られずに受け取れる | `ENV_BYTES_MAX` を 1 バイト超える環境は、置き換えと再起動で動いているレーンを止める前に `precondition` で断る | 無し |
| `read_frame`・`write_frame` | 送った名前と環境が、そのまま読める | 送る側がヘッダーと本体を 1 バイトずつ分けて送っても、同じバイト列が読める。名前がちょうど `NAME_BYTES_MAX` バイト | ヘッダーの途中・本体の途中で切れると `HandoffBroken`。`NAME_BYTES_MAX` を 1 バイト超える名前・UTF-8 でない名前・空の名前は形の違い |
| `safe_dir` | 受け渡し用では、自分が所有する `0700` のディレクトリで None。tmux 用では `0700` と `0750` で None | スティッキービットを持つ誰でも書ける祖先（`/tmp`）は通す。root が所有するシンボリックリンクの祖先は辿る | 相対パス・スティッキーでない誰でも書ける祖先・ほかの利用者が所有する祖先・最後のディレクトリがシンボリックリンク・所有者の違いで理由を返す。受け渡し用では `0500`・`0750` で理由を返す。tmux 用では `0500`・`0705` で理由を返す |
| `pane_env` | `REDMINE_API_KEY` と `UV_NO_SYNC` を持つ tmux の環境の下で、キーを持たないリクエスト元の環境を受け取ると、結果はリクエスト元の環境と `TMUX_VARS` だけになる（受け入れ条件 14） | `own` に `TMUX_VARS` の一部が無いとき、無い変数は足さない | 無し |
| `main` | 受け取れたときだけ、偽の `execve` が 1 回呼ばれる | 無し | 受け取れないとき、偽の `execve` が呼ばれない |

## 環境の受け渡し（`domains/relay/env_handoff.py`）

満たす決定: 決定 2、受け入れ条件 2・14

分け方の理由: ディレクトリの選び方（`handoff_dir`）と待ち受けの作成（`open_listener`）を、送る処理（`deliver`）から分ける。決定 2 の手順 2 のとおり、再起動と置き換えではレーンを止める前にソケットを作り、レーンを止めた後に送るためである。ペインのコマンドの組み立て（`pane_command`）もここに置く。受け取りの側の引数の形と、受け渡しの形を同じモジュールでそろえるためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `handoff_dir` | `domains/relay/env_handoff.py` | 新設 | `handoff_dir(environ: Mapping[str, str], uid: int) -> Path` | `XDG_RUNTIME_DIR` が絶対パスで、`env_receive.safe_dir` の規則を満たせば、その下の `ndf-handoff/` を使う。満たさなければ `/tmp/ndf-handoff-<uid>/` を使う。選んだディレクトリを権限 `0700` で作り、`safe_dir` で祖先まで確かめる |
| `open_listener` | 同上 | 新設 | `open_listener(environ: Mapping[str, str]) -> Listener` | 無作為の名前でソケットを作り、待ち受けを始める |
| `Listener.close` | 同上 | 新設 | `close(self) -> None` | 待ち受けを閉じてソケットのファイルを消す。2 回呼んでもよい |
| `deliver` | 同上 | 新設 | `deliver(listener: Listener, name: str, env: Mapping[str, str], deadline: float, clock: Callable[[], float]) -> Delivered` | 接続を待ち、`read_frame` で読んだ名前のフレームが一致したときだけ環境のフレームを `write_frame` で送り、受け取り済みの応答を期限の前に読めたときだけ起動の許可を送る |
| `receiver_path` | 同上 | 新設 | `receiver_path(plugin_root: Path) -> Path` | `<プラグイン>/bin/env_receive.py` のパス |
| `pane_command` | 同上 | 新設 | `pane_command(plugin_root: Path, listener: Listener, deadline: float, name: str, args: Sequence[str]) -> list[str]` | `<リクエスト元の Python> -I <受け取り> <ソケット> <期限> <スタックの上限> -- <プラグイン>/bin/ndf relay run --name <名前> -- <引数…>` を返す。スタックの上限は、リクエスト元の `RLIMIT_STACK` のソフトの値（バイト数か `unlimited`）で、環境の値ではない |

`Listener` は `dataclass(path: Path, sock: socket.socket)`、`Delivered` は `NamedTuple(ok: bool, reason: str)` とする。

- `handoff_dir`
  - 事後条件: 返したディレクトリについて `env_receive.safe_dir(<ディレクトリ>, uid)` が None である。つまり、絶対パスで、祖先を別の利用者が差し替えられず、最後のディレクトリはシンボリックリンクでなく、所有者が `uid` で、権限が `0700` である。`XDG_RUNTIME_DIR` が相対パスか、それ自身か祖先が規則に当たらなければ、`/tmp` の側を使う。`/tmp` の側も当たらなければ `HandoffError` で、安全を確かめられない保存先は使わない
  - 副作用: ディレクトリの作成（`os.mkdir(..., 0o700)`）と、祖先ごとの `os.lstat`
- `open_listener`
  - 事後条件: `path` のバイト数が `SUN_PATH_BYTES` 以下で、`sock` は待ち受けを始めている。上限は終端の NUL の 1 バイトを除いた長さである
  - 副作用: ソケットのファイルの作成
- `deliver`
  - 事前条件: `listener` は待ち受けを始めている。`deadline` は `new-session` の直前に決めた期限 D（UNIX 時刻）である
  - 事後条件: `ok` が真なら、起動の許可を送り終え、接続を閉じている
  - 副作用: ソケットの読み書き

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `handoff_dir` | ディレクトリを使えない | `XDG_RUNTIME_DIR` の側も `/tmp` の側も `safe_dir` の規則に当たらない（祖先を別の利用者が書き換えられる・シンボリックリンクである・所有者が違う・権限が `0700` でない）・作れない | `safe_dir` と `os.mkdir` | 呼び出し元へ返す（`HandoffError`） | リレーハブの結果に「受け渡しのディレクトリ <パス> を使えない: <理由>」、原因の種類 `precondition`。`ndf relay` の終了コードは今の `precondition` と同じ | レーンを止める前に返るので、後始末は無い。ディレクトリを直せば再実行できる |
| `open_listener` | ソケットのパスが長すぎる | `XDG_RUNTIME_DIR` が深い | パスのバイト数の比較 | 呼び出し元へ返す（`HandoffError`） | 同上（「ソケットのパスが <n> バイトで、上限 103 バイトを超える」） | 同上 |
| `open_listener` | ソケットを作れない | 名前の衝突・空きが無い | `bind` の `OSError` | 呼び出し元へ返す（`HandoffError`） | 同上 | 同上 |
| `deliver` | 接続が来ない | 受け取りの側が起動しない・期限切れ | `accept` の `socket.timeout` | 呼び出し元へ返す（`Delivered(False, …)`） | リレーハブの結果に「<名前> へ環境を渡せない: <理由>」、原因の種類 `precondition` | 呼び出し元（`hub._launch`）が決定 2 の順に片付ける。リクエストし直せば再実行できる |
| `deliver` | 名前が違う・名前のフレームの形が違う | 別のレーンの受け取りが接続した・名前が `NAME_BYTES_MAX` を超えるか UTF-8 でない・フレームの途中で切れた | `read_frame` と名前の比較 | 呼び出し元へ返す | 同上 | 同上 |
| `deliver` | 受け取り済みの応答が期限の後に届いた・届かない | 受け取りの側が遅い・切れた | 応答を読んだ後の時刻の比較 | 起動の許可を送らずに呼び出し元へ返す | 同上 | 同上 |
| `Listener.close` | ソケットのファイルが既に無い | 2 回目の呼び出し | `unlink(missing_ok=True)` | 既定値で続ける | 無し | 何度呼んでもよい |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `SUN_PATH_BYTES` | 定数 | `domains/relay/env_handoff.py` | 103（パス自体のバイト数の上限。macOS の `sun_path` は 104 バイトで、終端の NUL に 1 バイトが要る。Python はファイルシステム上のパスの長さが `sun_path` の大きさ以上だと `OSError` にする（[CPython の Unix ソケットのアドレスの処理](https://github.com/python/cpython/blob/3.13/Modules/socketmodule.c#L1693-L1706)）。Linux の 108 バイトより小さいほうに合わせる） |
| `NAME_BYTES` | 定数 | 同上 | 4（ソケットの名前の無作為の部分のバイト数。16 進数で 8 桁） |
| 受け渡しの形（`HEADER_BYTES`・`NAME_BYTES_MAX`・`FRAME_BYTES`・`ACK`・`GO`）と `write_frame`・`read_frame`・`safe_dir` | 定数と関数 | `bin/env_receive.py`（ここには置かない） | 上の「環境の受け取り」のとおり |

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
| `handoff_dir` | `XDG_RUNTIME_DIR` が所有者・`0700` で、祖先も規則を満たすなら、その下を返す。無ければ `/tmp/ndf-handoff-<uid>/` を返す | `XDG_RUNTIME_DIR` の権限が `0700` でないとき・相対パスのとき・祖先をほかの利用者が書き換えられるときは `/tmp` へ移る | `/tmp` の側も、シンボリックリンク・所有者の違い・権限の違いで `HandoffError` |
| `open_listener` | 作ったソケットに接続できる | パスがちょうど 103 バイトなら作れる | 104 バイトで `HandoffError`（`bind` を呼ぶ前に返す）。ディレクトリが使えないと `HandoffError` |
| `deliver` | `socketpair` で受け取りの `receive` と組み、同じ環境が届き、`ok` が真になる | 応答を期限ちょうどの時刻に読んだら許可を送らない。名前のフレームが 1 バイトずつ分かれて届いても、一致を判定できる | 名前の違い・名前のフレームの途中の切断・接続が来ない・期限の後の応答で、許可を送らずに偽を返す。どの操作でも、操作のタイムアウトは期限までの残りの時間を超えない |
| `pane_command` | 決定 2 の形の引数を返し、どの要素にも環境の値が無い（受け入れ条件 2） | 引数が空 | 無し |

## tmux の呼び出し（`domains/relay/tmux.py`）

満たす決定: 決定 2、受け入れ条件 2・6・14

分け方の理由: どの操作も同じ 3 つ（所属先のソケットの絶対パスを `-S` で指定する・`-f /dev/null` を付ける・最小の環境で起動する）を守る必要がある（決定 2）。そのため、この 3 つは `_run` だけに置き、操作ごとのメソッドには書かない。所属先のサーバーごとに `Tmux` を作り直す `on` を足すのは、新旧 2 つのサーバーを同じ部品で扱うためである。片付け（`discard`）を tmux の部品に置くのは、起動の結果（`Started`）の読み方を tmux の出力の形と同じ所にまとめるためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `socket_path` | `domains/relay/tmux.py` | 新設 | `socket_path(environ: Mapping[str, str], label: str) -> Path` | `$TMUX_TMPDIR`（無ければ `/tmp`）を `os.path.realpath` で解決した下の `tmux-<uid>/<label>` の絶対パス。ファイルシステムには触れない |
| `socket_dir` | 同上 | 新設 | `socket_dir(socket: Path, uid: int, create: bool) -> Path` | ソケットを置くディレクトリ（`tmux-<uid>`）を確かめる。`create` が真なら無いときに権限 `0700` で作る。`env_handoff.safe_dir(<ディレクトリ>, uid, use="tmux")` で、祖先も含めて確かめる。続けて、グループが書き込み（`S_IWGRP`）と検索（`S_IXGRP`）の両方をできるディレクトリを断る。ソケットのファイルがあれば、ソケットの種類で所有者が `uid` であることも確かめる（下の事後条件）。NDF が tmux を打つ前（起動・停止・片付け・回復・接続のコマンドの組み立て）は、既にソケットのファイルがある場合も、必ずこの関数を通す |
| `minimal_env` | 同上 | 新設 | `minimal_env(environ: Mapping[str, str]) -> dict[str, str]` | 環境変数の表で列 `test_command` が真の変数だけの環境。選び方は自分で書かず、`testing.slots.allowed_env(environ)` を `allow` なしで呼んだ結果を返す。表の `LC_*` の行は、`allowed_env` の中で、前方一致ではなくロケールの区分の名前（`testing.slots.LOCALE_CATEGORIES`。`LC_ALL`・`LC_CTYPE`・`LC_COLLATE`・`LC_MESSAGES`・`LC_MONETARY`・`LC_NUMERIC`・`LC_TIME` と glibc の `LC_ADDRESS`・`LC_IDENTIFICATION`・`LC_MEASUREMENT`・`LC_NAME`・`LC_PAPER`・`LC_TELEPHONE`）だけに当てる。前方一致のままだと、`LC_` で始まる名前の秘密も tmux のクライアントへ渡り、サーバーのデバッグログに出るためである。テストの経路も同じ規則になる。プロジェクトの設定の `test.env_allow` に書いた `*` は、今のとおり前方一致にする。テストの経路と tmux の経路で、表の同じ行から同じ変数が選ばれるようにするためである。プロジェクトの設定の `test.env_allow` は、テストの経路の呼び出し元だけが `allow` に渡す |
| `resolve_exe` | 同上 | 新設 | `resolve_exe(environ: Mapping[str, str], cwd: Path) -> Optional[str]` | tmux の実行ファイルを、下の「実行ファイルの解決」のとおりに絶対パスにする。`Tmux.__init__` がこの関数だけを使う。`listing` が旧版の行の所属先を確かめるときは、一覧を取るプロセスの `Tmux.exe`（同じくこの関数で解決したもの）を使う |
| `attach_command` | 同上 | 新設 | `attach_command(exe: str, socket: Path, pin: Union[Pin, PanePin]) -> str` | 決定 2 の「端末からの接続」の形のコマンドの文字列。`Pin` は `NamedTuple(server_pid: int, session_id: str, mark: str)` で、`listing` が行の `tmux_server` の `pid`（`Server.pid`。起動時刻は使わない）・`tmux_session`・`tmux_mark` から作る。コマンドは、共通の前半（`env -i` の最小の環境・固定の `/bin/sh -c 'exec "$0" "$@"'`・`exe`・`-S <ソケット>`）と、行の種類で決まる後半からなる。後半は `if-shell -F -t <ID> '#{&&:#{==:#{pid},<server_pid>},#{==:#{@ndf_start},<印>}}' 'attach-session -E -t <ID>' 'display-message -p ndf-attach-mismatch'` で、名前を使わない。サーバーとセッションの照合を、接続を実行するサーバーの側で行い、同じパスに作り直したサーバーや、同じ名前で作り直したセッションには接続しない。旧版の行では、`listing` が `lane_server` と同じ確かめで得た `Pinned` から `PanePin`（`NamedTuple(server_pid: int, session_id: str, pane_id: str, pane_pid: int)`。`tmux.py` に置き、`hub` の型に依存しない）を作って渡す。そのときの後半は `if-shell -F -t <pane_id> '#{&&:#{&&:#{==:#{pid},<server_pid>},#{==:#{session_id},<session_id>}},#{==:#{pane_pid},<pane_pid>}}' 'attach-session -E -t <session_id>' 'display-message -p ndf-attach-mismatch'` で、`Tmux.stop_pinned` と同じくサーバー・セッション・ペインを照らし合わせてから接続する。どちらの形でも、名前だけで接続するコマンドは作らない。`exe` は解決済みの絶対パスである。呼び出し元（`listing`）は、`tmux_socket` のある行では登録簿の行の `tmux_exe` を、旧版の行では所属先の照会に使った `Tmux.exe`（一覧を取るプロセスで `resolve_exe` が解決したもの）を渡す。ソケットも、旧版の行では照会に使った `ndf-lanes` のパスを渡す。`env -i` で作った最小の環境で固定の `/bin/sh -c 'exec "$0" "$@"'` を呼び、`exe`・`-S`・ソケットと、上の後半の語を、その後ろの引数として `shlex.quote` で引用して並べる。`exe` を `env` の直後に置かないのは、`=` を含むパスを `env` が環境変数の代入として扱うからである |
| `Tmux.__init__` | 同上 | 変更 | `__init__(self, environ: Mapping[str, str], timeout: float, runner: Any = subprocess.run, socket: Optional[Path] = None)` | `socket` を省けば `socket_path(environ, SOCKET)` にする。実行ファイルは `resolve_exe(environ, Path.cwd())` で決め、`self.exe: Optional[str]` に持つ。None のときは、`_run` が子プロセスを起動せず、実行ファイルを解決できなかった理由（`NDF_RELAY_TMUX` の値か `tmux`）を入れた `Done(False, …)` を返す。None を起動の引数の先頭に置くと、`subprocess.run` が `OSError` ではなく `TypeError` を送出するためである。最小の環境をここで 1 度だけ作って持つ |
| `Tmux.on` | 同上 | 新設 | `on(self, socket: Path, exe: Optional[str] = None, dir_missing: bool = False) -> Tmux` | 同じ設定で、指定したサーバーを相手にする `Tmux`。`exe` を渡せばその実行ファイルで打ち、省けば自分の `exe` を使う。既にあるレーンへの操作では、`lane_server` が登録簿の行かマーカーの `tmux_exe` を渡す。`dir_missing` は、`lane_server` が `socket_dir(create=False)` で `FileNotFoundError` を受けたときだけ真にする。真の `Tmux` は、ディレクトリとソケットの所有者・権限を確かめられていないので、tmux を打たない（`stop_marked` と `has` は `socket_state` も読まず、ソケットのファイルが無いときと同じに扱う） |
| `Tmux._run` | 同上 | 変更 | `_run(self, args: Sequence[str], timeout: Optional[float] = None) -> Done` | `[exe, "-S", socket, "-f", "/dev/null", *args]` を最小の環境で打つ。タイムアウトは `timeout` と `self.timeout` の短いほう |
| `Tmux.start` | 同上 | 変更 | `start(self, temp: str, mark: str, name: str, cwd: Path, command: Sequence[str], timeout: float, procs: procinfo.Procs) -> Started` | 決定 2 の手順 3 のコマンド列を 1 回で打ち、作ったセッションの ID とサーバーの識別（PID と起動時刻）を読む |
| `socket_state` | 同上 | 新設 | `socket_state(socket: Path) -> Literal["present", "absent", "unreadable"]` | tmux を打つ前に、ソケットのファイルを `os.lstat` で読む。読めてソケットの種類なら `present`、`FileNotFoundError`（ファイルか親のディレクトリが無い）なら `absent`、ほかの `OSError`（権限など）かソケットでない種類なら `unreadable`。tmux 3.2 は、ソケットが無いときの接続の失敗（`ENOENT`）を `no server running` ではなく `error connecting to <パス> (No such file or directory)` と出す（[tmux 3.2 の接続エラーの処理](https://github.com/tmux/tmux/blob/3.2/client.c#L262-L272)）ので、出力の文ではなく、打つ前にこの関数で不在を確かめる。サーバーを一度も起動していない候補に tmux を打たずに済む |
| `Tmux.has` | 同上 | 変更 | `has(self, name: str, timeout: Optional[float] = None) -> Literal["present", "absent", "unconfirmed"]` | 名前の完全一致でセッションがあるかを、ある・無いと確かめた・確かめられないの 3 つで返す。真偽値で返すと、確かめられなかったサーバーを、セッションが無いサーバーと区別できないためである。`dir_missing` が真の `Tmux` では、`socket_state` も `socket_dir` も読まず、tmux も打たずに `absent` を返す。後から同じパスにディレクトリやソケットが現れても、所有者・権限を確かめていないので検査も接続もしない。そうでなければ、先に `socket_state(self.socket)` を読み、`absent` なら tmux を打たずに `absent`、`unreadable` なら tmux を打たずに `unconfirmed` を返す。`present` のときだけ `has-session` を 1 回打つ。終了コード 0 は `present`。`can't find session`・`no server running`・`error connecting to <パス> (No such file or directory)`（`lstat` の後に消えた）は `absent`。タイムアウト・ほかのエラー（権限の拒否を含む）・実行ファイルを解決できないときは `unconfirmed` |
| `classify_listing`・`classify_kill`・`classify_stop` | 同上 | 新設 | `classify_listing(done: Done, mark: str, server: Optional[Server], procs: procinfo.Procs) -> Observed`・`classify_kill(done: Done, server: Optional[Server], procs: procinfo.Procs) -> Observed`・`classify_stop(done: Done, server: Optional[Server], procs: procinfo.Procs) -> Observed` | 下の「確認した不在と確認の失敗の分け方」の表で、一覧の取得・印つきの停止（ID）・登録済みのレーンの停止（名前）の結果を分ける。`server` は記録か行に持つサーバーの識別、`procs` は応答元の起動時刻と記録したサーバーの生死を読む部品である。`stage` と、応答元が記録したサーバーと確かめられたときの識別も `Observed` で返す。`Tmux.discard`・`Tmux.stop_marked`・`hub._recover_launch`・`hub._retry_orphan` はどれもこの 3 つだけで分け、自分では分けない。残りの時間が無くて打てなかったときと、ソケットのファイルが無いときは、`done` の代わりに打たなかったことを表す `Done` を渡し、同じ表で分ける |
| `Tmux.kill_marked` | 同上 | 新設 | `kill_marked(self, session_id: str, mark: str, timeout: Optional[float] = None) -> Done` | ID のセッションが今回の起動の印 `mark` を持つときだけ止める。1 回の tmux の呼び出しで `display-message -p 'ndf-server #{pid}' \; if-shell -F -t <ID> '#{==:#{@ndf_start},<印>}' 'kill-session -t <ID>' 'display-message -p ndf-mark-mismatch'` を打つ。印が一致しなければ止めずに `ndf-mark-mismatch` を出力するので、止めたか止めなかったかを同じ呼び出しの出力で分けられる |
| `Tmux.stop_marked` | 同上 | 新設 | `stop_marked(self, name: str, mark: str, server: Optional[Server], procs: procinfo.Procs, timeout: Optional[float] = None) -> Observed` | 登録済みのレーンの存在の確かめと停止を 1 回の呼び出しで行う。`dir_missing` が真の `Tmux` では、`socket_state` も tmux も呼ばず、打たなかったことを表す `Done` を `classify_stop` に渡す（分け方の表の 3 行目）。そうでなければ、tmux を打つ直前に `socket_dir(self.socket, os.getuid(), create=False)` で、ソケットの親のディレクトリとソケットのファイルの所有者・権限を確かめ直す（`socket_dir` にはディレクトリではなくソケットのパスを渡す）。`lane_server` の確かめの後にディレクトリが作り直されていても、確かめていないソケットへ接続しないためである。ここで `FileNotFoundError` なら打たずに 3 行目で分け、`TmuxDirError` なら打たずに `unconfirmed`（`stage` は `failed`）とする。確かめを通れば `socket_state` を読み、`present` のときだけ `display-message -p 'ndf-server #{pid}' \; if-shell -F -t '=<名前>:' '#{==:#{@ndf_start},<印>}' 'kill-session -t =<名前>' 'display-message -p ndf-mark-mismatch'` を打つ。`server` は行の `tmux_server` である。結果は `classify_stop` で分け、`absent` と `foreign` を返すのは、行のレーンが動いていないと確かめたときだけである（下の分け方の表） |
| `Tmux.stop_pinned` | 同上 | 新設 | `stop_pinned(self, pinned: Pinned, name: str, procs: procinfo.Procs, timeout: Optional[float] = None) -> Observed` | `lane_server` が `Pinned` で返したセッションだけを、1 回の tmux の呼び出しで止める。打つのは `display-message -p 'ndf-server #{pid}' \; if-shell -F -t <pane_id> '<条件>' 'kill-session -t <session_id>' 'display-message -p ndf-name-mismatch'` で、条件はサーバーの PID・セッションの ID・セッションの名前・ペインのプロセスの PID の 4 つがすべて `Pinned` と一致することである（下の「確かめたセッションの引き継ぎ」）。打つ前の確かめは `stop_marked` と同じで、結果は `classify_stop(done, pinned.server, procs)` でそのまま返す |
| `Tmux.discard` | 同上 | 新設 | `discard(self, started: Started, mark: str, server: Optional[Server], deadline: float, clock: Callable[[], float], procs: procinfo.Procs) -> Observed` | 決定 2 の「片付ける対象と順」の 3 つの場合に分けて、この起動のセッションだけを止める。`server` はマーカーのサーバーの識別である。各 tmux の呼び出しのタイムアウトは、`deadline` までの残りの時間と `self.timeout` の短いほうにする。結果は `classify_listing`・`classify_kill` の `Observed` をそのまま返す |
| `new_session_args` | 同上 | 削除 | — | `-e` を使わなくなるため消す |

- 実行ファイルの解決（`resolve_exe`）: 起動時に `Tmux.__init__` が実行ファイルを解決する。`tmux_exe` の無い旧版の行では、`listing` が一覧を取るプロセスの `Tmux.exe` で所属先を確かめ、接続のコマンドにも同じ実行ファイルを載せる。確かめに使った実行ファイルとコマンドの実行ファイルが同じなので、照合したサーバーと違うサーバーへは接続しない。`attach_command` は解決済みのパスを受け取るだけで、解決し直さない。呼んだプロセスの作業ディレクトリ `cwd` と `environ` の `PATH` を基準に、次の順で絶対パスを決める。一覧のコマンドは別のディレクトリでも打たれるので、相対の値は載せない。絶対化は `os.path.join(cwd, <パス>)` で行い、`os.path.abspath`・`os.path.normpath` で `..` を文字列の上で畳まない。シンボリックリンクの直後の `..` を、OS がリンクをたどった後に解決するのと同じ結果にするためである
  - 値に `/` を含む（`/usr/local/bin/tmux`・`./bin/tmux` など）: 絶対パスはそのまま、相対パスは `cwd` に繋ぐ。そのパスが実行できるファイル（`os.access(<パス>, os.X_OK)` かつ通常のファイル）でなければ解決できない
  - 値が名前だけ: `shutil.which(<値>, path=environ の PATH)` で探す。`PATH` に相対のディレクトリがあると `which` は相対パスを返すので、その結果も `cwd` に繋ぐ。見つからなければ解決できない
  - 解決できないとき: None を返す。`Tmux._run` は子プロセスを起動せずに失敗を返す。旧版の行の `listing` で解決できなければ、所属先を確かめずに、その行の `attach` を `null`、`attach_reason` を `legacy_row` にする
- 起動時の実行ファイルの記録: `_launch` は、tmux を打つ前に書く起動中のマーカーに、起動に使う `Tmux.exe`（解決済みの絶対パス）を `tmux_exe` として入れる。成功したら、`tmux_socket`・`tmux_exe`・`tmux_mark`（マーカーの起動の印）・`tmux_server`（サーバーの識別。分からなければ null）を書いた行の保存とマーカーの削除を 1 回で行う。回復（`_recover_launch`）・片付け（`_run_cleanup`）・片付け未確認の再試行（`_retry_orphan`）は、マーカーか記録の `tmux_exe` の実行ファイルで tmux を打ち、回復の結果 `started` では同じ値を行の `tmux_exe` に、マーカーの起動の印を行の `tmux_mark` に保存する。`listing` は行の値を `attach_command` に渡す。
- 既にあるレーンと新しいセッションの区別: 既にあるレーンへの操作（停止・再起動の前の存在の確かめと停止）は、`lane_server` が返す `Tmux`（行の `tmux_socket` と `tmux_exe`。`Tmux.on(<ソケット>, <tmux_exe>)`）で打つ。行に `tmux_exe` が無い旧版の行では、依頼したプロセスの `Tmux.exe` を使う。`tmux_socket` のある行の存在の確かめと停止は、名前だけでは止めない。`Tmux.stop_marked(<名前>, <行の tmux_mark>, <行の tmux_server>)` を 1 回打つ。`stopped` は止めた、`absent` と `foreign` は「動いていない」とする。`unconfirmed` は、下の「停止が実行されたか分からないとき」の規則で、停止・再起動・置き換えに共通の 2 つに分ける。どちらでも行の状態を変えず、新しいセッションも作らない。ソケットのファイルが無いだけでは「動いていない」としない。ソケットを失った tmux のサーバーとセッションは動き続けるので、旧レーンの会話が動いたまま停止済みと扱うことになるためである。存在の確かめと停止を 1 回にまとめるので、今の停止と同じ回数である。同じパスにサーバーが作り直され、同じ名前の別のセッションがあっても、印が一致しないので止めない。新しいセッションの作成は、依頼したプロセスで解決した `Tmux.exe` で打つ。`spawn` の置き換えと `restart` は、動いているレーンを止める前に、依頼したプロセスの `Tmux.exe` が None でないことを確かめ、None なら止めずに `precondition`（「tmux の実行ファイルを解決できない: <値>」）を返す。一覧を取る場所や `PATH` で実行ファイルを選び直すと、同じレーンへの接続のコマンドが起動時と別の tmux を指しうるためである
- 停止が実行されたか分からないとき: `stop`・`restart`・置き換えは、既にあるレーンを止める tmux の呼び出し（`stop_marked`・`Tmux.stop_pinned`）が `unconfirmed` になったとき、停止が実行されなかったと確かめられるかどうかで、同じ規則で結果を分ける。tmux のクライアントは、起動してからサーバーへの接続を済ませた後にコマンドを送る。送った後に接続が切れると、タイムアウトでなくても結果を失う（[tmux 3.2 のクライアント](https://github.com/tmux/tmux/blob/3.2/client.c)）。そのため、タイムアウトか終了コードだけでは、停止が実行されなかったとは決めない。`Observed` に `maybe_ran: bool = False`（停止が実行された可能性がある）を足し、`classify_stop`（`stop_marked` と `Tmux.stop_pinned` の両方の結果を分ける）が埋める。偽にするのは、実行されなかったと確かめられた場合だけで、それ以外の `unconfirmed` はすべて真にする
  - 実行されなかったと確かめられる場合（`maybe_ran` を偽にする）: (1) tmux を打たなかった（ソケットの確かめで断った・ソケットのファイルが無い・`dir_missing`・残りの時間が無い・実行ファイルを解決できない）。(2) 終了コードが 0 以外で、標準エラーが `no server running on <パス>` か `error connecting to <パス> (<理由>)` で終わり、名乗りの行が無い（サーバーへの接続で失敗し、コマンドを送っていない）。(3) 名乗りの PID か起動時刻が記録と違う（別のサーバーが応答した。停止の条件は記録したサーバーの PID か印を含むので、そのサーバーでは実行されない）
  - 実行されなかったと確かめられた（`maybe_ran` が偽）: 何も変えていないので、「<名前> を止めていない: <理由>」と `precondition` を返す。再起動と置き換えは後継を起動しない
  - 実行された可能性がある（`maybe_ran` が真。タイムアウト・名乗りの後の切断・上のどれにも当たらない失敗）: tmux のサーバーは、送られた停止をクライアントが終わった後でも実行しうる。原因の種類 `stop_unconfirmed`（新設。`contracts/causes/stop_unconfirmed.json`。意味「停止が実行された可能性があり、止まったかを確かめられない」、`exit` は `precondition` と同じ、`route` は `human`、`retry` は null）で返す。再起動と置き換えは後継を起動しない。`tmux_socket` のある行では、確かめ直しを元の起動の印に固定するために、止めようとしたセッション（ソケット・`tmux_exe`・`tmux_server`・`tmux_mark`・名前）を、片付け未確認の記録（`orphans`）に移す。片付けのプロセスがその印で確かめ直し、残っていれば止め、無ければ記録を消す。印で照らし合わせるので、その間に同じ名前の後継が登録されても、後継には停止を送らない。最初の停止がサーバーに届かなかった場合は、片付けのプロセスが後から最初の停止を実行することになるが、それでよい。利用者はこのレーンの停止（再起動と置き換えでは、後継の起動の前の停止）を依頼しており、結果の文でも NDF が後で止めると伝えているためである。文は「<名前> への停止が実行されたかを確かめられない。NDF が起動の印で確かめ直し、残っていれば止める。状態は `ndf relay ls` の `orphans` に出る」とする。再起動と置き換えでは後継を起動していないので、この文の後に「後継は起動していない。`orphans` から消えた後に再起動を依頼し直す」を足す。利用者に `ndf relay stop` の打ち直しは案内しない。打ち直すと登録簿を名前で引き直し、その間に登録された後継の印で止めうるためである。`Pinned`（旧版と未登録のレーン）は起動の印を持たず記録に移せないので、文は「<名前> への停止が実行されたかを確かめられない。`ndf relay ls` の `running` でラッパーが動いているかを確かめる」とし、NDF からは確かめ直さない
  - 公開の CLI まで: `hub.stop`・`restart`・置き換えの `Outcome` は、原因の種類 `stop_unconfirmed` をそのまま持つ。`hub` は `Observed.maybe_ran` を、停止の結果から `Outcome` を作る 1 つの関数 `hub._stop_outcome(name: str, seen: Observed, mark: Optional[str]) -> Optional[Outcome]` だけで読む。`mark` は、`tmux_socket` のある行では行の `tmux_mark`（片付け未確認の記録へ移すときに使う）、`Pinned` では None である。`stopped` と、`mark` がある行の `absent`・`foreign`（動いていない）では None を返す。`Pinned` の `absent`・`foreign` と、`maybe_ran` が偽の `unconfirmed` では `precondition` の `Outcome`、`maybe_ran` が真の `unconfirmed` では `stop_unconfirmed` の `Outcome` を返す。`stop`・`restart`・置き換えはこの関数を通す。`cli._outcome` は今のとおり `result.stopped` で結果の JSON にし、`result.stopped` は原因の種類の表（`contracts/causes/`）に `stop_unconfirmed` があるので受け付ける
  - 一括停止（`ndf relay stop --all`）: `cli._stop_all` は `_outcome` を通らず、レーンごとの `_stop_one` の `Outcome` から項目を作る。項目に `cause`（`Outcome.cause`。止めたレーンは null）を足し、`metrics` に `stop_unconfirmed`（停止が未確認のレーンの数）を足す。全体の原因の種類は、失敗のすべてが `stop_unconfirmed` なら `stop_unconfirmed`、ほかの失敗が 1 つでもあれば今のとおり `refused` とする。混在しても、どのレーンが停止を断られ、どのレーンの停止が未確認かは項目の `cause` で分かる

`Tmux.has` の呼び出し元の移行: 戻り値を真偽値から 3 つの値に変えると、文字列はどれも真になるので、今の呼び出し元を同じ変更ですべて直す。2026-12-11 に `grep -rn 'tmux.has(' plugins/ndf/src/ndf` で数えた呼び出し元は 4 か所で、扱いは次のとおりである。

| 呼び出し元 | 今の使い方 | この設計での扱い |
| --- | --- | --- |
| `hub._spawn_admitted`（`name in names or ctx.tmux.has(name)`） | 同じ名前のレーンが既に動いているかの判定 | 新しいセッションを作る `ndf-lanes-v2` で `Tmux.has` を打つ。`present` なら今と同じく「既に動いている」とし、`absent` なら起動を進める。`unconfirmed` なら起動せず、「<名前> の tmux のセッションの有無を確かめられない」と `precondition` を返す。サーバーを一度も起動していなければ、ソケットのファイルが無いので tmux を打たずに `absent` になり、新しいレーンを起動できる。旧サーバーで動く同じ名前のレーンは、動いているラッパー（`names`）で見つかる |
| `hub.stop`（`not identity.lock_held(lock) and not ctx.tmux.has(name)`） | 動いていないかの判定 | `lane_server` の判定表に替える（実装計画の Task 7 で一度 `ctx.tmux.has` の判定に移り、Task 8 で替える） |
| `hub._confirm`（`hub_decide.Started(True, ctx.tmux.has(name), last.up)`） | 起動したセッションがあるか | `_start_verdict` の `has_session` に `has(name) == "present"` を渡す。`absent` と `unconfirmed` は起動を確かめられないので失敗にし、決定 2 の順で片付ける |
| `cli._stop_one`（`if ctx.tmux.has(name)`） | tmux の中か外かの判定 | 実装計画の Task 7 で呼び出しを消す（下の「登録簿と一覧」の `_stop_one`） |

`Server` は `NamedTuple(pid: int, start: float)`（tmux のサーバーのプロセスの PID と起動時刻。下の「サーバーの識別」）とする。`Done` には `out: str = ""`（標準出力）と `timed_out: bool = False` を足す。`Observed` は `NamedTuple(state: Literal["found", "stopped", "absent", "foreign", "unconfirmed"], stage: Optional[Literal["silent", "failed", "unreachable"]], server: Optional[Server], session_id: Optional[str], session_name: Optional[str], detail: str, maybe_ran: bool = False)` とする。`maybe_ran` は上の「停止が実行されたか分からないとき」の規則で `classify_stop` だけが埋め、`classify_listing`・`classify_kill` の結果と、`unconfirmed` でない結果では既定値の偽のままにする。`stage` は `state` が `unconfirmed` のときだけ持つ。`server` は、応答元が記録したサーバーと確かめられたとき（記録が null で応答元を名乗りから特定できたときを含む）だけ、その識別を持つ。`session_id` と `session_name` は一覧で印を持つ行が見つかったとき（`found`）の値である。`procinfo.Procs` は `start(pid: int) -> Optional[float]`（そのプロセスの起動時刻。読めなければ None）と `state(server: Optional[Server]) -> Literal["alive", "ended", "unknown"]`（下の `process_state`）を持つ部品で、テストでは偽物に差し替える。`Started` は `NamedTuple(ok: bool, session_id: Optional[str], unknown: bool, detail: str, server: Optional[Server] = None)` とする。`unknown` は、クライアントがタイムアウトして結果が分からないときに真になる。`server` は、`new-session -P -F '#{session_id} #{pid}'` の出力から読んだサーバーの PID と、`procinfo.Procs.start` で読んだそのプロセスの起動時刻の組である。出力が無いか起動時刻を読めなければ None にする。成功したときも、付け替えか後のコマンドが失敗したときも、出力があれば返す。定数 `SOCKET` は `"ndf-lanes-v2"` に替え、`LEGACY_SOCKET = "ndf-lanes"` を足す。

シグネチャを決めた理由: `start` が受け取る `command` は、`env_handoff.pane_command` が組んだリストで、環境を受け取らない。環境を引数から消すと、呼び出し側の誤りで値が tmux の引数やクライアントの環境に入ることが、型の上で起こらなくなる。

- `Tmux._run`
  - 事後条件: tmux のプロセスの環境は `minimal_env` の結果だけで、引数に環境の値は無い
  - 副作用: 外部コマンド（tmux）
- `Tmux.start`
  - 事前条件: 呼び出し元（`hub._launch`）が、`socket_dir(self.socket, os.getuid(), create=True)` を済ませている
  - 副作用: 外部コマンド。サーバーが動いていなければ、最小の環境で `-f /dev/null` のサーバーを起動する
- `socket_dir`
  - 事後条件: 返したディレクトリは、シンボリックリンクでないディレクトリで、所有者が `uid` で、ほかの利用者の権限（`S_IRWXO`）を持たず、グループが書き込みと検索の両方をできる権限（`S_IWGRP` と `S_IXGRP` の組）も持たない。後者を断るのは、`safe_dir` の `use="tmux"` がほかの利用者の権限だけを禁じるので、同じグループの別の利用者が、確かめの後でもソケットを消して自分のソケットに差し替えられるためである。差し替えられると、NDF の起動・停止・片付けのコマンドが別の利用者の tmux のサーバーへ送られる。祖先も `safe_dir` の規則を満たし、別の利用者が `TMUX_TMPDIR` の祖先を差し替えて `tmux -S` の接続先をすり替えられない。tmux 3.2 は `-L` のときにだけ `tmux-<uid>` を作って同じ確かめをし（[tmux 3.2 のソケットのパスの解決](https://github.com/tmux/tmux/blob/3.2/tmux.c#L456-L478)）、`-S` のときはディレクトリを作らずにソケットを `bind` する（[ソケットの作成](https://github.com/tmux/tmux/blob/3.2/server.c#L94-L123)）。そのため、`-S` を使うこの設計では NDF が同じことをする。`create` が偽で、ディレクトリが無ければ `FileNotFoundError` を上げる。この関数が保証するのは例外を上げるところまでで、サーバーが動いているかは判定しない。登録済みのレーンが動いていないかは、ディレクトリが無いだけでは決めず、`Tmux.stop_marked` が `classify_stop` の分け方の表（下の「確認した不在と確認の失敗の分け方」）で、記録したサーバーの生死から決める（`hub.lane_server` の判定表の、登録簿の行と `tmux_socket` がある行も同じ扱い）
  - 使う所: 起動の前（`create=True`）と、所属先のサーバーへ tmux を打つ前のすべて（`create=False`）。登録簿に保存した `tmux_socket` のパスで停止・再起動・接続のコマンドを作るときも、`lane_server` がこの確かめを通してから `Tmux` を返す。ディレクトリかソケットの権限・所有者などの確かめが `TmuxDirError` になったときは、`lane_server` が `precondition` を返し、何も止めない。ディレクトリが無い（`FileNotFoundError`）ときは `precondition` にせず、`lane_server` は tmux を打たない印を付けた `Tmux`（`Tmux.on(<パス>, <tmux_exe>, dir_missing=True)`）を返し、登録済みのレーンの停止は `Tmux.stop_marked` へ進む。このとき `stop_marked` は tmux を呼ばず、分け方の表の 3 行目で、記録したサーバーの状態だけから分ける。記録したサーバーの終了を確認できた場合は `absent` とする。サーバーが生きている場合と、生死を確認できない場合は `unconfirmed` とする。後から同じパスにディレクトリやソケットが現れても、所有者・権限を確かめていないので接続しない
  - 副作用: `create` が真ならディレクトリの作成（`os.mkdir(..., 0o700)`。既にあれば作らない）と `os.lstat`

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `socket_dir` | ディレクトリを使えない | シンボリックリンクである・ディレクトリでない・所有者が違う・ほかの利用者の権限がある・グループが書き込みと検索の両方をできる・祖先を別の利用者が差し替えられる・ソケットのファイルの種類か所有者が違う・作れない | `os.lstat` と `os.mkdir` | 呼び出し元へ返す（`TmuxDirError`） | リレーハブの結果に「tmux のソケットのディレクトリ <パス> を使えない: <理由>」、原因の種類 `precondition` | `hub` は `spawn`・`restart` の待ち受けを作る所で呼ぶので、レーンを止める前に返り、後始末は無い。ディレクトリを直せば再実行できる |
| `Tmux._run` | tmux の実行ファイルを解決できない | `NDF_RELAY_TMUX` のパスに実行できるファイルが無い・`PATH` に `tmux` が無い | `self.exe` が None | 子プロセスを起動せずに `Done(False, "tmux の実行ファイルを解決できない: <値>")` を返す | 呼び出し元が結果の文に載せる（レーンの起動なら起動の失敗） | 無し。tmux を入れるか `NDF_RELAY_TMUX` を直して打ち直す |
| `Tmux._run` | tmux を起動できない | 解決した後に実行ファイルが消えた・実行できない | `OSError` | 呼び出し元へ返す（`Done(False, …)`） | 呼び出し元が結果の文に載せる | 無し |
| `Tmux._run` | タイムアウト | サーバーが応答しない | `TimeoutExpired` | 呼び出し元へ返す（`timed_out=True`） | 同上 | 無し |
| `Tmux.start` | 一時の名前が重なった | 既存のセッションと同じ名前 | 終了コードが 0 でなく、標準出力に ID が無い | 呼び出し元へ返す（`Started(False, None, False, …)`） | 「<名前> の tmux のセッションを作れない: <詳細>」、原因の種類 `precondition` | 何も止めない（決定 2 の (1)） |
| `Tmux.start` | 付け替えか後のコマンドが失敗した | レーンの名前のセッションがすでにある | 終了コードが 0 でなく、標準出力に ID がある | 呼び出し元へ返す（`Started(False, <ID>, False, …)`） | 同上 | 呼び出し元が `discard` で、ID のセッションが印を持つときだけ止める（決定 2 の (2)） |
| `Tmux.start` | 結果が分からない | タイムアウト | `timed_out` | 呼び出し元へ返す（`Started(False, None, True, …)`） | 同上 | 呼び出し元が `discard` で起動の印を持つセッションを探して止める（決定 2 の (3)） |
| `Tmux.discard` | 止められない | セッションが既に終わった・tmux が応答しない・片付けの期限を過ぎた | `kill_marked` の結果と、呼び出しの前の残りの時間 | 呼び出し元へ返す。分け方は下の「確認した不在と確認の失敗の分け方」のとおりで、`_recover_launch` と同じ規則である | 呼び出し元が結果の文と `hub-log.jsonl` に載せる | 呼び出し元（`hub._run_cleanup`）は、`unconfirmed` を片付け済み（`cleaned`）と分けて完了の記録に書く。`unconfirmed` は、片付け未確認の記録（`orphans`）に移し、片付けのプロセス（`ndf relay sweep`）が再試行する |

サーバーの識別（`server`）: tmux のサーバーのプロセスの PID（`#{pid}`）と、そのプロセスの起動時刻の組（`Server`）である。起動時刻は PID の使い回しと区別するために、`procinfo.Procs.start` で NDF の側が読む。起動中のマーカー、成功した行（`tmux_server`）、片付け未確認の記録に持つ。決まりは次の 5 つである

- 応答元の名乗り: NDF が既にあるセッションに打つ一覧の取得と停止（`Tmux.discard`・`Tmux.kill_marked`・`Tmux.stop_marked`・`hub._recover_launch`・`hub._retry_orphan`）は、どれも同じ 1 回の tmux の呼び出しの先頭に `display-message -p 'ndf-server #{pid}'` を付け、応答したサーバーの PID を 1 行目に出させる。tmux はコマンド列を順に実行し、対象のセッションはそのコマンドを実行するときに探すので、後ろのコマンドが `can't find session` で失敗しても 1 行目は出る（tmux 3.2 での確かめは設計書の試用 A の手順 13）。tmux の呼び出しは増えない。新しいセッションの作成は `new-session -P -F '#{session_id} #{pid}'` の出力から読む
- 応答元の照合: 1 行目の PID と、その PID のプロセスの起動時刻（`Procs.start`）が、記録した `server` と一致すれば、応答元は記録したサーバーである。記録が null なら、名乗りを読めて起動時刻も読めた応答元を、起動したサーバーとみなして記録を埋める（起動のクライアントがタイムアウトして出力が無かった場合。`Observed.server` で返す）。一度分かった `server` は置き換えない
- サーバーに届かない: 次のどれかなら、記録したサーバーに届かなかったとみなす。ソケットのファイルが無い（tmux を打たない）。`no server running` か `error connecting to <パス> (No such file or directory)` で終わり、名乗りが無い。名乗りの PID か起動時刻が記録と違う（同じパスにある別のサーバー）。名乗りが無いか、応答元の起動時刻を読めない。tmux のサーバーはソケットのファイルを消されても動き続け、`SIGUSR1` を受けると同じパスにソケットを作り直す（[tmux 3.2 のマニュアルの `-S` と `SIGUSR1`](https://github.com/tmux/tmux/blob/3.2/tmux.1)）ので、どの経路で分かっても、別のサーバーの出力（印の無い一覧・`can't find session`・`ndf-mark-mismatch`）を、記録したサーバーのセッションが無い根拠にはしない
- 生死: 記録したサーバーの生死は `procinfo.process_state(server) -> Literal["alive", "ended", "unknown"]`（新設。`Procs.state` の本体）で読む。プロセスが無い（`psutil.NoSuchProcess`）か、起動時刻が記録と違えば `ended`。起動時刻が一致すれば `alive`。権限の拒否（`psutil.AccessDenied`）などで読めなければ `unknown`。`server` が null でも `unknown`。`account_registry.proc_start` は読めないときも None を返すので、None を終わったとは扱わない
- サーバーに届かないときは、記録したサーバーが `ended` のときだけセッションが無い（`absent`）とし、`alive` と `unknown` では確かめられない（`unconfirmed`、`stage` は `unreachable`）とする

確認した不在と確認の失敗の分け方（`classify_listing`・`classify_kill`・`classify_stop`。`Tmux.discard`・`Tmux.stop_marked`・`hub._recover_launch`・`hub._retry_orphan` で共通）。打つ前に `socket_state` でソケットのファイルを読み、無ければ tmux を打たない。上の行から順に当てはめる。「同じサーバー」は、名乗りが記録したサーバーと一致したか、記録が null で応答元を特定できたことを指す:

| # | 呼び出しと結果 | 分類 |
| --- | --- | --- |
| 1 | `socket_state` が `unreadable`（権限などで読めない。tmux を打たない） | `unconfirmed`、`stage` は `failed` |
| 2 | タイムアウト・残りの時間が無くて打てない | `unconfirmed`、`stage` は `silent` |
| 3 | サーバーに届かない（上の「サーバーの識別」の 3 つ目の決まり。ソケットのファイルが無い場合を含む） | 記録したサーバーの `process_state` が `ended` なら `absent`。`alive`・`unknown` なら `unconfirmed`、`stage` は `unreachable` |
| 4 | 同じサーバーで、一覧が終了コード 0 で、印を持つ行がある | `found`（その行の ID と名前を返す。続けて `kill_marked` を打つ） |
| 5 | 同じサーバーで、一覧が終了コード 0 で、印を持つ行が無い | `absent` |
| 6 | 同じサーバーで、`kill_marked`・`stop_marked`・`stop_pinned` が終了コード 0 で、名乗りの後に出力が無い | `stopped` |
| 7 | 同じサーバーで、`kill_marked` が `ndf-mark-mismatch` を出力した | `absent`（一覧で見つけた ID が、印の違う別のセッションになっていた。同じサーバーの ID は使い回されないので、この起動のセッションはもう無い） |
| 8 | 同じサーバーで、`stop_marked` が `ndf-mark-mismatch` を、`stop_pinned` が `ndf-name-mismatch` を出力した | `foreign`（同じ名前の別のセッションか、確かめたペインがもう無い。止めない。tmux 3.2a では、確かめたペインが終わった後の `stop_pinned` も `ndf-name-mismatch` を出して終了コード 0 で終わる） |
| 9 | 同じサーバーで、`kill_marked`・`stop_marked`・`stop_pinned` が `can't find session` か `can't find pane` で終わった | `absent` |
| 10 | 同じサーバーで、上のどれでもない終了コード（出力が名乗りだけでも） | `unconfirmed`、`stage` は `failed` |

設計書の決定に無い扱い: 止めたかを確かめられなかったとき（`unconfirmed`）は、レーンの行のマーカーを消し、代わりに片付け未確認の記録（`orphans`。下の「片付け未確認の記録」）に移す。マーカーを残し続けると、tmux が応答しない間、同じレーンへの後のリクエストがいつまでも処理されないためである。片付け未確認の記録は、ソケットと起動の印と一時の名前を持ち、片付けのプロセス（`ndf relay sweep`。下の「片付け未確認の記録」）が印で対象を確かめて自動で片付けを再試行する。起動の許可を送る前の失敗で残ったセッションは、環境の受け取りが期限 D で終わり、tmux の既定（`remain-on-exit` が `off`）でペインとともに終わる。この設計では、許可を送った後の失敗で残ったセッションは、ラッパー（ペインで claude の会話を起動する `ndf relay run`）がロックを持つので、`ndf relay ls` の行に出て、`ndf relay stop` で止められる。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `Tmux.discard` | `session_id` がある | `kill_marked(<ID>, mark)` を 1 回打つ。ID はサーバーごとの値なので、ID だけでは止めない。サーバーが入れ替わって同じ ID が別のセッションに使われていても、印が一致しないので止めない |
| `Tmux.discard` | `session_id` が無く、`unknown` が真 | `display-message -p 'ndf-server #{pid}' \; list-sessions -F '#{session_id} #{@ndf_start} #{session_name}'` を打ち、`mark` と一致する行の ID で `kill_marked` を打つ。一致が無ければ何も止めない |
| `Tmux.discard` | `session_id` が無く、`unknown` が偽 | 何も打たない |

### 単体テストの観点

テストは `plugins/ndf/tests/domains/relay/test_relay_tmux.py` に置き、偽の `runner` で引数と環境を記録する。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Tmux._run` | どの操作の引数も `-S <絶対パス>` と `-f /dev/null` で始まり、`-L` が無い。クライアントの環境は `minimal_env` の結果だけで、`REDMINE_API_KEY` と表に無い変数が無い（受け入れ条件 2・14） | `timeout` が `self.timeout` より長いときは `self.timeout` | `OSError` とタイムアウトで `Done(False, …)` |
| `Tmux.start` | 1 回の呼び出しで、作成・起動の印付け・付け替え・ステータス行のコマンドを打つ。どのコマンドも対象を明示する。`-e` が無い。出力の `#{session_id} #{pid}` と偽の `Procs.start` から、`Started.server` に PID と起動時刻が入る。`hub._launch` の通常の起動の成功で、行に `tmux_server` が保存される | 出力に PID が無いか起動時刻を読めなければ `server` は None | 重なり・付け替えの失敗・タイムアウトを `Started` の 3 つの形に分ける |
| `Tmux.discard` | 上の判定表の 3 行 | 起動の印が一致しない行だけのとき、何も止めない。期限まで 1 回分しか残らないとき、2 回の呼び出しの和が片付けの期限（`Tmux.timeout` 1 回分）を超えない。`list-sessions` の後に残りが 0 なら `kill_marked` を打たない | 名前で `kill-session` を打たない。ID だけの `kill-session` を打たない |
| `classify_listing`・`classify_kill`・`classify_stop` | 分け方の表の各行のとおりに分ける。同じサーバーの一覧に印を持つ行があれば `found`、同じサーバーの停止で名乗りの後に出力が無ければ `stopped` | 同じサーバーの空の一覧と `can't find session` は `absent`。`no server running`・名乗りの無い出力・名乗りの PID か起動時刻の違う出力・ソケットのファイルが無いときは、偽の `Procs.state` が `ended` なら `absent`、`alive`・`unknown` なら `unconfirmed`（`stage` は `unreachable`）。記録が null で名乗りのある応答は、その識別を `Observed.server` で返す | 別のサーバーの印の無い一覧・`can't find session`・`ndf-mark-mismatch` を `absent` にしない。`kill_marked` の `ndf-mark-mismatch` を `stopped` にしない。タイムアウトは `silent`、出力が空で終了コードが 0 でない一覧とほかのエラーは `failed` の `unconfirmed` |
| `Tmux.kill_marked` | 引数が `display-message -p 'ndf-server #{pid}' \; if-shell -F -t <ID> '#{==:#{@ndf_start},<印>}' 'kill-session -t <ID>' 'display-message -p ndf-mark-mismatch'` の 1 回の呼び出しになる | 無し | 無し |
| `Tmux.stop_marked` | 1 回の呼び出しで、同じサーバーの名乗りの後に出力が無ければ `stopped`。打つ前の確かめで `socket_dir` に渡すのは `self.socket`（ソケットのパス）で、親のディレクトリではない | 同じサーバーの `ndf-mark-mismatch` は `foreign` で止めない。同じサーバーの `can't find session` は `absent`。ソケットのファイルが無いときと、`dir_missing` が真の `Tmux`（その後にディレクトリとソケットを置いても）では `runner` を呼ばず、偽の `Procs.state` が `ended` なら `absent`、`alive`・`unknown` なら `unconfirmed`。打つ直前の `socket_dir` が `TmuxDirError` なら `runner` を呼ばずに `unconfirmed` | 別のサーバーの名乗り（PID か起動時刻が違う）の後の `ndf-mark-mismatch` と `can't find session`、名乗りの無い `no server running` は、記録したサーバーが `ended` でなければ `unconfirmed`。タイムアウトとほかのエラーも `unconfirmed` |
| `Tmux.has` | 終了コード 0 は `present` | ソケットのファイルが無ければ `runner` を呼ばずに `absent`。`dir_missing` が真の `Tmux` では、その後に同じパスへディレクトリとソケットを置いても、`runner` を呼ばずに `absent`。`can't find session`・`no server running`・`error connecting to <パス> (No such file or directory)` は `absent` | ソケットのファイルを権限で読めないときは `runner` を呼ばずに `unconfirmed`。タイムアウト・ほかのエラー（`error connecting to <パス> (Permission denied)` を含む）・実行ファイルを解決できないときは `unconfirmed` で、`absent` にしない |
| `socket_state` | ソケットの種類のファイルは `present` | ファイルか親のディレクトリが無ければ `absent` | 権限の拒否と、ソケットでない種類のファイルは `unreadable` |
| `socket_dir` | `create` が真で、`tmux-<uid>` が無いときに `0700` で作る。既にある正しいディレクトリはそのまま使う | `create` が偽で無ければ `FileNotFoundError`。`0750`（グループは読み取りと検索だけ）と `0720`（グループは書き込みだけで、検索できないので中身を消せない）は通す | シンボリックリンク・ファイル・所有者の違い・ほかの利用者の権限・`0770` と `0730`（グループが書き込みと検索の両方をできる。ソケットのファイルが既にあっても断る）・スティッキーでない誰でも書ける祖先・所有者の違うソケットのファイルで `TmuxDirError` |
| `minimal_env` | 表の `secret: true` の行を足しても足さなくても、結果が変わらない（受け入れ条件 6） | 無し | 無し |
| `resolve_exe` | 絶対パスの値はそのまま。`./bin/tmux` は `cwd` に繋いだパス。名前だけの値は `PATH` で見つけたパス | `cwd` の下のシンボリックリンク `link`（別のディレクトリの `sub` を指す）を使った `link/../tmux` は、文字列の上で畳まず、OS がたどった先（`sub` の親の `tmux`）と同じファイルを指す。`PATH` の相対のディレクトリで見つけた `tmux` は `cwd` に繋いだパス | `PATH` で見つからない名前と、実行できるファイルの無いパスは None |
| `attach_command` | 決定 2 の形の文字列で、`-S` に所属先のパスがある。`Pin` では、`attach-session` の前に `if-shell -F -t <ID>` でサーバーの PID と起動の印を照らし合わせる形で、`=<名前>` を含まない。`PanePin` では、`if-shell -F -t <ペインの ID>` でサーバーの PID・セッションの ID・ペインの PID を照らし合わせる形で、`=<名前>` を含まない。`if-shell` から `attach-session` で接続できることと、PID か印が違うと接続しないことは、試用 A の手順 5 で確かめる。`env -i` の直後のコマンドは `/bin/sh` で、`exe` はその後ろの引数にある | 名前に空白を含むとき、引用される。`/tmp/a=b/tmux` のように `=` を含む `exe` は、`shlex.split` で分けた結果で固定の `/bin/sh -c 'exec "$0" "$@"'` より後ろに 1 つの引数として並ぶ（文字列の検査だけで、コマンドは起動しない）。シェルで実際に動くことは、設計のときに GNU env で確かめた（2026-12-11）。実物の確認は試用 A の手順 5 で行う | 無し |
| `Tmux._run` | `self.exe` が解決済みのとき、`[exe, "-S", …]` で打つ | 無し | `self.exe` が None のとき、`runner` を呼ばずに `Done(False, …)` を返し、理由に解決できなかった値がある |

## リレーハブ（`domains/relay/hub.py`）

満たす決定: 決定 1・2・5、受け入れ条件 2・14・15

分け方の理由: 決定 5 の「自分のリクエストだけを処理し、処理を残したリクエストのレーンへの後のリクエストも残す」判定を、`_triage` の 1 つの関数にまとめる。受付箱を読む順と残す理由を 1 か所で読めるようにするためである。片付けは排他の外で行うので（決定 2）、`drain` は排他の中の処理（`_settle_cleanups` とリクエストの処理）と、排他の外の処理（`_run_cleanup`）に分ける。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `submit` | `domains/relay/hub.py` | 変更 | 変えない | 起動と再起動のリクエストに、リクエストしたプロセスの識別（`owner`: PID と起動時刻）を載せる |
| `drain` | 同上 | 変更 | 変えない | 排他の中で、終わった片付けを確定し、`_triage` が処理すると決めたリクエストを古い順に処理する。起動の受け渡しと確認の間は、`_launch` が排他を放す（決定 2 の「起動の間の排他」）。片付けが必要な失敗が出たら、マーカーを片付け中へ書き換えて排他を放し、排他の外で片付ける |
| `reap` | 同上 | 新設 | `reap(ctx: Context) -> None` | 同じ名前の先の依頼かマーカーのために待っている依頼元が、起動の排他を持たずに `hub.lock` だけを取って呼ぶ、回復だけの処理。`drain` と同じ `_triage` で依頼元の終わった依頼を断り、`_settle_cleanups` で引き継げるマーカーを引き継いで、排他の外で `_recover_launch`・`_run_cleanup` を行う。受付箱の依頼は、自分の依頼も含めて 1 件も処理しない。新しい起動・再起動・停止の許可は `drain` だけが行う。待っている依頼元は、順番の確かめで、前にあるのが依頼元の終わった依頼か、段階の表で引き継げるマーカーだと分かったときだけ呼ぶ（実装計画の Task 8）。先の依頼元が `admit.lock` を持たずに終わり、ほかの依頼が来なくても、待っている依頼が自分で前を空けられるようにするためである |
| `_owner_of` | 同上 | 新設 | `_owner_of(req: Mapping[str, Any]) -> Literal["mine", "other", "gone"]` | リクエストの `owner` が自分か、生きているほかのプロセスか、終わったプロセスか |
| `_triage` | 同上 | 新設 | `_triage(req: Mapping[str, Any], owner: str, held: set[str], cleaning: Collection[str]) -> Literal["handle", "skip", "refuse"]` | リクエストを処理するか、残すか、断るかを決める（下の判定表） |
| `_settle_cleanups` | 同上 | 新設 | `_settle_cleanups(ctx: Context, base: Path, entries: dict[str, dict[str, Any]]) -> list[Leftover]` | 下の段階の表のとおりに、完了の記録のあるマーカーを完了の手順で消し、引き継ぐマーカーの担当を自分に確定して、排他の外で回復か片付けを行う対象として返す。排他の中では tmux を打たない |
| `_recover_launch` | 同上 | 新設 | `_recover_launch(ctx: Context, base: Path, job: Leftover) -> None` | 排他の外で、中断した起動のセッションを一覧で探し、`_start_verdict` で起動を判定する。失敗なら印を持つセッションを止める。成功でも失敗でも、結果（`started`・`cleaned`・`unconfirmed`）を先に完了の記録として公開してから、排他を待たずに取り直して反映を試みる。取れなければ、次の `drain` が記録を反映する |
| `_start_verdict` | 同上 | 新設 | `_start_verdict(name: str, seen: registry.StartSeen, has_session: bool) -> Outcome` | 起動の成否の判定。`_confirm` と `_recover_launch` が同じ関数を使う。ラッパーが判定と停止要求の処理を通った（`seen.up`）ときだけ成功にし、錠を持つだけの状態や、起動を断って書いた `stopped` は失敗にする |
| `ensure_sweeper` | 同上 | 新設 | `ensure_sweeper(ctx: Context, base: Path, entries: Mapping[str, Mapping[str, Any]]) -> None` | `hub.lock` の中で呼ぶ。休止でない片付け未確認の記録（保留の記録を含む）があり、`sweep.lock` を取れれば、排他を持つ記述子を渡して `ndf relay sweep` を切り離して起動する。取れなければ起こす合図を送る。起動は `Context` に足す `spawn_sweeper: Callable[[int], None]`（引数は渡す記述子。テストでは偽物に差し替える）で行う（下の「片付け未確認の記録」） |
| `sweep` | 同上 | 新設 | `sweep(ctx: Context, lock_fd: Optional[int]) -> int` | `ndf relay sweep` の本体。`lock_fd` の排他を引き継ぐか `sweep.lock` を取り、片付け未確認の記録が無くなるまで、1 件ずつ `_retry_orphan` で再試行する。時刻は `Context.clock`、起こす合図を待つ眠りは `Context` に足す `wait_wake: Callable[[float], None]`（引数は起きる時刻。テストでは偽物に差し替える）を使う |
| `_retry_orphan` | 同上 | 新設 | `_retry_orphan(ctx: Context, base: Path, job: Leftover) -> None` | 片付けのプロセス（`sweep`）だけが、排他の外で呼ぶ。`Tmux.discard` は使わず、記録のソケットで `list-sessions` を打って印を引き直し、見つかれば `kill_marked` を打つ（`classify_listing`・`classify_kill` で分ける。期限は `work_deadline`）。結果（`cleaned`・`unconfirmed`）と、`unconfirmed` なら `Observed.stage`（`silent`・`failed`・`unreachable`）を完了の記録に書く。手順と反映は下の「片付け未確認の記録」の「再試行の中身」と「反映と `claim` の無効化」のとおり |
| `_run_cleanup` | 同上 | 新設 | `_run_cleanup(ctx: Context, base: Path, job: Leftover) -> None` | 排他の外で、マーカーの `work_deadline`（担当を確定した時刻 + `Tmux.timeout`）を期限として、受け渡しのソケットのファイルを消し、その期限を渡した `Tmux.discard` でこの起動のセッションを止め、結果を完了の記録に書く |
| `_spawn_admitted`・`restart`・`_over_cap` | 同上 | 変更 | `_over_cap` に予約済みの名前 `reserved: Collection[str]` を足す。`_spawn_admitted` と `restart` は変えない | `_over_cap` を呼ぶ 2 か所（起動と置き換えの `_spawn_admitted`、再起動の `restart`）は、どちらも登録簿の `registry.cleanups(entries)` の名前（マーカーを持つレーン）を予約済みの名前として `_over_cap` へ渡す。`_over_cap` は、動いているラッパーの名前・`held`・予約済みの名前の和集合から置き換える対象を除いた数で判定する（設計書の決定 2 の「本数の上限と起動の枠」）。判定と `_launch` の起動中のマーカーの保存は、排他を放さずに続けて行う |
| `spawn` | 同上 | 変更 | 変えない | 置き換えでは、依頼したプロセスの `Tmux.exe` が解決できていることを確かめ、tmux のソケットのディレクトリ（`tmux.socket_dir(..., create=True)`）と受け渡しのソケットを用意してから、動いているレーンを止める。成功した行の保存は `_launch` が行う |
| `restart` | 同上 | 変更 | 変えない | `spawn` と同じく、実行ファイルの解決を確かめ、2 つを用意してから動いているレーンを止める。所属先のサーバーを `lane_server` で引き、止めるのはその `Tmux`（登録簿の `tmux_exe`）で打つ。`tmux_socket` のある行は、行の `tmux_mark` と同じ印を持つセッションだけを止める（上の「既にあるレーンと新しいセッションの区別」） |
| `_launch` | 同上 | 変更 | `_launch(ctx: Context, name: str, entry: Mapping[str, Any], env: Mapping[str, str], listener: env_handoff.Listener) -> Outcome` | 排他の中で期限 D・一時の名前・起動の印を決め、tmux を打つ前に、登録簿のレーンの行へ起動中のマーカーを書いて保存する。マーカーには起動に使う `tmux_exe` も入れる。保存したら `ctx.unlocked()` の中で排他を放し、tmux を打ち、環境を渡し、起動を確かめる。抜けて排他を取り直したら登録簿を読み直す。`Started` が返り、`server` が分かったら、`GO` を送る前に `ctx.locked()`（排他を待って取り、すぐ放す。`unlocked` の逆）の中でマーカーの `server` に書いて保存する。`GO` の直後に依頼元が終わっても、回復が記録したサーバーと照らし合わせられるようにするためである。成功したら、`tmux_socket`・`tmux_exe`・`tmux_mark` と、`Started.server` を `tmux_server` として、`Started.session_id` を `tmux_session` として書いた行とマーカーの削除を 1 回で保存する。失敗したら、接続とソケットを閉じ、片付ける対象（`Leftover`）を結果に添える。`Leftover.started` が `server` を持つので、`drain` はマーカーを片付け中へ書き換えるときに、マーカーの `server` が null ならその値を書く。保存した `tmux_server` は、後の停止・再起動で、ソケットが消えた後に記録したサーバーの終了を確かめるのに使う |
| `_confirm` | 同上 | 変更 | `_confirm(ctx: Context, name: str, deadline: float) -> Outcome` | 待つ上限を、期限 D までの残りの時間にする。成否の判定は `_start_verdict` に移す |
| `stop` | 同上 | 変更 | 変えない | 受付箱の順で処理が来た時点で、所属先を `lane_server` で引く。tmux の外（`Outside`）と確かめたら、ロックを持つプロセスに結び付けた停止シグナルのファイルを置く。tmux の中なら、先にセッションを止め、止めたと確かめた（`stopped`）後にだけ停止シグナルのファイルを置く。`Pinned` では `Tmux.stop_pinned` で止め、`stopped` の後に、ロックを持つプロセスを宛先にした通知（下の「停止シグナルと起動の印」）を置く。`absent`・`foreign`・`unconfirmed` では置かない。`Outside` と `Pinned` で置くのは `stop.holder-<PID>-<起動時刻>` で、値の `stop_notice` が偽（ロックを持つプロセスが旧版のラッパーと確かめた）ときだけ、加えて中身の空の `stop` も置く（下の「停止シグナルと起動の印」の「返し方」）。`tmux_socket` のある行では、先に `stop_marked` で行の `tmux_mark` のセッションを照らし合わせて止め、結果が `stopped` のときだけ、その後に行の `tmux_mark` を名前に入れた宛先付きの通知 `stop.mark-<印>` を置く。共有の `stop` には何も書かない。置くファイルとラッパーの読み方は、下の「停止シグナルと起動の印」の表のとおりである。ラッパーは自分の起動の印と同じ印のシグナルだけで止まる（下の「停止シグナルと起動の印」）。結果が `absent`・`foreign`・`unconfirmed` なら、シグナルのファイルを置かない。シグナルを照合より先に置くと、ラッパーがそれを読んで止まった後に `stop_marked` がタイムアウトしても停止を取り消せず、「何も変えずに `precondition`」という結果と食い違うためである。`unconfirmed` の結果は、上の「停止が実行されたか分からないとき」の規則で、実行されなかったと確かめられた場合の `precondition` と、実行された可能性がある場合の `stop_unconfirmed` に分ける。この順序（照合と停止の後にシグナル）でも、ラッパーの保存の機会は失われない。今のラッパーでも、認証の保存などを済ませる合図は、停止シグナルのファイルではなく、`kill-session` でペインのプロセスに届く SIGHUP である（`wrapper_launch._stops_interrupt` が SIGHUP を中断に変え、保存を待ってから抜ける）。`stop` が `stopped` の後に待つ `stop_wait` と `save_wait` の和は、この保存を終えてラッパーの錠が空くまでの時間である。この設計でもこの合図は変えず、ラッパーのこの部分に手を入れない。停止シグナルのファイルの役目は、今と同じく、ラッパーに次のセグメントを始めさせないことと、tmux の外のラッパーを止めることだけである。`tmux_socket` のある行は、行の `tmux_mark` と同じ印を持つセッションだけを止める（上の「既にあるレーンと新しいセッションの区別」）。所属先が決まらなければ、停止シグナルのファイルも置かずに `precondition` を返す。片付け未確認の記録は扱わない（下の「片付け未確認の記録」の「一覧と停止」） |
| `lane_server` | 同上 | 新設 | `lane_server(ctx: Context, name: str, entry: Optional[Mapping[str, Any]]) -> Union[Tmux, Pinned, Outside, Outcome, None]` | 決定 2 の「レーンの所属先」の規則で、レーンのあるサーバーを返す。`tmux_socket` のある行では `Tmux` を返す。旧バージョンの行と、登録簿に無くロックがあるレーンでは、ペインとロックの対応を確かめたセッションを `Pinned`（`NamedTuple(tmux: Tmux, server: Server, session_id: str, pane_id: str, pane_pid: int, holder: int, holder_start: float, stop_notice: bool)`）で返す。`server` は名乗りの PID と `Procs.start` で読んだ起動時刻、`pane_id`・`pane_pid` はロックを持つプロセスを子孫に持つペイン、`holder`・`holder_start` はロックを持つプロセスの PID と起動時刻である。所属先を調べる段階では、どのセッションの設定も変えない。ラッパーが tmux の外で動いていると確かめられれば `Outside`、動いていないと分かれば None |
| `spawn_env` | 同上 | 変更 | 変えない | Redmine のキーに空文字を入れる行を消す |
| `listing` | 同上 | 変更 | `listing(ctx: Context, activity: bool = False, attach: bool = False) -> list[dict[str, Any]]` | `attach` が真のときだけ、各行に `attach`（`tmux.attach_command` の文字列。実行ファイルは行の `tmux_exe`。登録簿にレーンの行が無い行（`registry.lane_row` が None。NDF が起動していないラッパーと、片付けの記録だけが残った行）は、接続先を記録していないので None にし、`attach_reason` を `unregistered` にする。`registry.lane_row` が返す登録済みの行で `tmux_socket` の無い旧版の行は、`lane_server` の判定表の「ある・無い（旧バージョンの行）」の行と同じ確かめを行う。対象は、一覧を取るプロセスの環境で解決した `ndf-lanes` のパスのサーバーだけで、`list-panes` を 1 回打ち、`procinfo.lock_holder` でロックを持つ旧ラッパーがそのペインの中にいるかを確かめる。`ndf-lanes-v2` は照会しない。旧版のレーンは `ndf-lanes` にしか作られていないためである。`Pinned` が返れば、そこから作った `PanePin` を、照会に使った `Tmux` の実行ファイル（一覧を取るプロセスの `Tmux.exe`）とソケットのパスとともに `attach_command` に渡す。旧版の行には `tmux_exe` が無いので、登録簿の値は使わない。`Pinned` 以外なら None にし、`attach_reason` を `legacy_row` にする。旧版の行が無ければ tmux の呼び出しは増えない。`attach` が偽のときは、`attach` と `attach_reason` を作らず、旧版の行の照会も `socket_dir` の確かめも行わない。`attach` を真にするのは `cli` の `ls` の出力の経路だけで、起動の排他の中で一覧を読む `cli._lane_seats`（通常の `spawn` と `restart`）は今のとおり `attach` を渡さない。そのため、移行の間も、起動と再起動の許可の判定に tmux の呼び出しは増えず、排他を持つ時間も延びない。所属先が分からない行も None。`tmux_socket` のある行は、コマンドを作る前に `socket_dir(<行の tmux_socket>, os.getuid(), create=False)` で親のディレクトリとソケットの所有者・権限を確かめ、`FileNotFoundError`（ディレクトリが無い）か `TmuxDirError` なら None にする。グループが書き込みと検索の両方をできるディレクトリも、`socket_dir` が `TmuxDirError` で断るので None になる。確かめていないパスや差し替えられるパスのコマンドを載せると、利用者がそれを打ったときに、別の利用者のソケットへ端末の入力を送るおそれがある。`tmux_socket` のある行は、行の `tmux_server`・`tmux_session`・`tmux_mark` を `pin` として渡す。どれかが null の行は `attach` を None にし、`attach_reason` を `unknown_server` にする。`attach` が None の行には、理由 `attach_reason` を載せる。値は、所属先が分からない `unknown_server`・旧版の行で対応を確かめられない `legacy_row`・登録簿に行が無い `unregistered`・ディレクトリかソケットの安全を確かめられない `unsafe_socket`（ディレクトリが無いときを含む）の 4 つで、`attach` がある行は null である。`socket_dir` を通ったディレクトリは、所有者が利用者で、所有者のほかに中身を差し替えられる利用者がおらず、祖先も `safe_dir` の規則を満たす。そのため、接続のコマンドを打つときには確かめ直さない）と、片付け未確認の記録の一覧 `orphans` を足す |

`Context` には `clock: Callable[[], float] = time.time`（期限 D を UNIX 時刻で決める時計。テストで差し替える）と、`unlocked: Callable[[], ContextManager[None]]`（`drain` が設定する。入るときに `hub.lock` を放し、抜けるときに待って取り直す。テストでは放した区間を記録する偽物に差し替える）と、`locked: Callable[[], ContextManager[None]]`（`unlocked` の中で使う。入るときに `hub.lock` を待って取り、抜けるときに放す）を足す。`Outcome` には `leftover: Optional[Leftover] = None` を足し、結果のファイルへ書くときは外す。`Leftover` は `NamedTuple(name: str, request: str, socket: str, handoff: str, started: tmux.Started, mark: str, outcome: Outcome)` とする。`socket` は tmux のソケットのパス、`handoff` は受け渡しのソケットのパスである。`Outside` は、ラッパーが tmux の外で動いていることを表す値で、フィールドは `holder`・`holder_start`・`stop_notice` である（上の関数の表の `lane_server` の行のとおり）。`Pinned` は、`lane_server` がペインとロックの対応を確かめたセッションを表す値で、フィールドは上の関数の表の `lane_server` の行のとおりである（サーバーの識別・セッションの ID・ペインの ID と PID・ロックを持つプロセスの PID と起動時刻・`stop_notice`（宛先のラッパーが宛先付きの通知を読めるか））。確かめる段階では、セッションに何も書き込まない（下の「確かめたセッションの引き継ぎ」）。

登録簿のレーンの行のマーカー（`pending`）は、起動中・回復中・片付け中の 3 つの段階（`phase` が `launch`・`recover`・`cleanup`）を持つ。どれも、リクエストしたプロセスの PID と起動時刻（`requester`）・担当のプロセスの PID と起動時刻（`owner`）・担当を割り当てるたびに作り直す無作為の識別子（`claim`。16 進数 16 桁）・リクエストの ID・一時の名前・起動の印・期限 D・2 つのソケットのパス・起動に使う tmux の実行ファイル（`tmux_exe`）・分かればサーバーの識別（`server`。下の tmux の節の「サーバーの識別」）・起動が成功したときに保存するレーンの行の中身（`entry`。`cwd`・`args`・`role`・`plan`・`seat`・`version` など、今の `spawn`・`restart` が起動の後に登録簿へ保存する値）を持つ。回復中と片付け中は、担当が排他の外の作業を終えるべき時刻（`work_deadline`。担当を確定した時刻 + `Tmux.timeout`）も持ち、片付け中ではセッションの ID か結果が分からないことも持つ。`entry` を持つのは、依頼元が起動の途中で終わっても、回復で登録するレーンを元のディレクトリ・引数・役割・計画・席で再起動できるようにするためである。新しい起動と置き換えのどちらでも、通常の成功と回復の `started` は、マーカーの `entry` に `tmux_socket`・`tmux_exe`・`tmux_mark`・`tmux_server` を足した同じ行を保存する。どちらも、行に既にある片付け未確認の記録（`orphans`）は消さずに残す。起動中のマーカーを tmux を打つ前に書くのは、`GO` を送った後で登録を確定する前にリクエストしたプロセスが終わっても、次に排他を取ったプロセスが今回のセッションを印で見つけ、起動を確定するか片付けを続けられるようにするためである。

排他の外の作業（回復と片付け）の結果は、プロセスのメモリではなく、完了の記録 `relay/hub/settled/<リクエストの ID>.<claim>.json` に書く。記録の本文の必須の項目は、リクエストの ID・書いた担当の `claim`・`result`・終わった時刻の 4 つで、環境の値は書かない。`result` が `started` の記録は、一覧で見つけたセッションの ID（`session_id`）も必須とし、反映する者はそれを行の `tmux_session` に写す。どのプロセスが反映しても同じ `tmux_session` が残るようにするためである。`_retry_orphan` の記録は、この再試行で観測した 2 つの値も持つ。完了の記録を書いた後に担当が止まっても、観測した値が反映で失われないためである。反映する者（片付けのプロセスと `drain`）は、どちらも同じ規則で片付け未確認の記録へ写す。

| 項目 | 完了の記録に書く値 | 反映の規則 |
| --- | --- | --- |
| `socket_id` | 必ず書く。打つ前の `socket_state` で読んだソケットの装置番号と inode。ファイルが無いか読めなければ null | 片付け未確認の記録の `socket_id` を、この値（null を含む）で置き換える。null は「前の確かめでソケットが無かった」を表し、後でソケットが現れたことを変化として見つけるのに使う |
| `server` | 一覧から PID と起動時刻を読めて、片付け未確認の記録の `server` が null だったときだけ書く。読めなかったときと、記録に値があるときは書かない | 片付け未確認の記録の `server` が null で、完了の記録に `server` があるときだけ写す。それ以外は記録の値を残す。完了の記録に無いことを、値を消す意味に取らない |

`claim` は、担当を割り当てるたびに（`launch` から `recover`・`cleanup` への書き換え、期限切れの引き継ぎ、片付け未確認の記録の再試行のどれでも）新しい値に作り直す。期限を過ぎてから再開した旧担当の記録は、`claim` で今の担当の記録と区別できる。完了の記録と `claim` の決まりはこの段落と下の 3 つの箇条だけで定め、ほかの箇所はここを参照する。

- 公開: 担当は、記録を書く直前に登録簿を読み（排他は取らない）、マーカーの `claim` が自分のものでなければ書かない。書くときは一時のファイルに書いてから名前を変える
- 反映: 排他の中で、マーカーの `claim` と同じ `claim` の記録だけを反映する。違う `claim` の記録は反映せずに消す（公開の確かめと反映の間に引き継がれた旧担当の記録である）
- 担当は記録を書いた後に排他を待たずに取り直して反映を試み、取れなければ次の `drain` が反映する
- 停止の予告: 回復の担当は、`kill_marked` を打つ前に、完了の記録と同じ決まりで予告の記録 `settled/<ID>.<claim>.kill` を公開する。公開できなかった（`claim` が自分のものでなかった）ときは打たない。予告は完了の記録の反映で一緒に消す。旧担当の予告は、引き継ぎで `phase` を `cleanup` に書き換えて保存した後に消す。書き換えた後は、予告が無くても `started` にならないので、予告は役目を終えている。保存と削除の間で中断しても、`drain` は `_settle_cleanups` のたびに、マーカーの今の `claim` と違う `claim` の予告のうち、マーカーの `phase` が `cleanup` か、マーカーが無いものを消す。`phase` が `recover` の間は、旧担当の予告は引き継ぎの判断に使うので残す。tmux のクライアントが送ったコマンドは、クライアントが終わってもサーバーが実行するので、担当が終わったことは、停止が実行し終わったことを意味しない。予告があれば、停止が送られたかもしれないと分かる

記録の `result` は次の 3 つのどれかである。

| `result` | 意味 | 反映（完了の手順の 1） |
| --- | --- | --- |
| `started` | 回復で、印を持つセッションがレーンの名前で、`_start_verdict` が成功した | マーカーの `entry` に、マーカーの `tmux_socket`・`tmux_exe` と、起動の印を `tmux_mark` として、サーバーの識別を `tmux_server` として、完了の記録の `session_id` を `tmux_session` として足したレーンの行を保存する（通常の成功と同じ行。行の `orphans` は残す）。`tmux_server` はマーカーの `server` で、null なら完了の記録の `server`（回復の一覧の名乗りから読んだ値）を使う。`hub-log.jsonl` に書く |
| `cleaned` | 印を持つセッションを止めた。または、一覧を正常に取得できて印を持つセッションが無かった。または、`kill_marked` が「対象が無い」で終わり、停止の前に消えたと確かめた | リクエストしたプロセスが生きていれば結果のファイルを書く。終わっていれば診断を `hub-log.jsonl` に書く |
| `unconfirmed` | 上の「確認した不在と確認の失敗の分け方」で `unconfirmed` になった | `cleaned` と同じ書き先に「<名前> の起動のセッションが残っているかを確かめられなかった。NDF が後で自動で片付ける」を書く。マーカーの内容（起動時のソケットの絶対パス・起動に使った tmux の実行ファイル `tmux_exe`・分かればサーバーの識別 `server`・起動の印・一時の名前・分かればセッションの ID・リクエストの ID・レーンの名前）を片付け未確認の記録に移す。マーカーの `owner`・`claim`・`work_deadline` は移さない。同じ行の `tmux_socket` は書き換えない |

片付け未確認の記録（登録簿のレーンの行の `orphans`。リクエストの ID をキーにした辞書で、マーカーとは別に持つ。記録だけが残るレーンは、マーカーだけの行と同じく、記録だけの行になる）は、確かめられなかったセッションを、名前ではなくソケットと起動の印で追い続けるための記録である。名前の付け替えに失敗したセッションは一時の名前のまま残りうるので、レーンの名前では見つからず、名前で止めると同じ名前の別のセッションを止めうる。

マーカーと片付け未確認の記録しか持たない行は、登録されたレーンとして扱わない。新しい起動が失敗して記録だけが残った行を登録済みと扱うと、利用者に登録済みと案内され、再起動や停止が旧版の行の経路へ入るためである。判定は `registry.lane_row(entries, name)`（新設）だけが行う。行があり、`pending` と `orphans` のほかに起動の内容（`cwd` など、起動の成功で保存する値）を持つときだけ行を返し、そうでなければ None を返す。`listing` はこの関数で `registered` を決め、記録だけの行も `registered: false` で `orphans` を載せて一覧に出す。`lane_server` は、この関数が None を返すレーンを、判定表の「登録簿の行が無い」の行で扱う。`restart` は、この関数が None なら今の「登録簿に無い。spawn で起動する」で断る

片付け未確認の記録の再試行は、リレーハブへの依頼とは別の「片付けのプロセス」（`ndf relay sweep`）が行う。リレーハブは常駐せず、`drain` は依頼を出したプロセスだけが呼ぶので、`drain` に再試行を任せると、利用者が次の依頼を出さない間は tmux が復旧しても片付かないためである。

- 片付けのプロセスの起動: `drain` は、片付け未確認の記録を足した保存の直後に、`hub.lock` を持ったまま `ensure_sweeper` を呼ぶ。`ensure_sweeper` は、片付けのプロセスの排他（`relay/hub/sweep.lock` の `flock`）を待たずに取ろうとする。取れなければ片付けのプロセスが動いているので、起こす合図（下の「起こす合図」）を送るだけにする。取れたら、その排他を持ったファイル記述子を `pass_fds` で子へ渡して `ndf relay sweep --lock-fd <番号>` を切り離して起動し（`keep.detach` と同じく `start_new_session=True`）、子の起動を待たずに自分の記述子を閉じる。`flock` の排他は開いたファイルに付くので、子が記述子を受け継いだ時点から子が排他を持ち、親が閉じても外れない。そのため、子がまだ動き始めていない間に別の `drain` が `ensure_sweeper` を呼んでも、排他を取れず、2 本目を起動しない。起動に失敗したときは、親が記述子を閉じれば排他が外れ、次の `drain` が起動し直す。記録の無い `drain` は何もしない。休止の記録だけがあり、どの休止の記録のソケットもまだ現れていない `drain` も、子を起動しない。起動しても、子は手順 2 で何もせずに終わるためである（ソケットが現れた場合は、下の「片付けへ戻る条件」の行 5 で休止を解いてから呼ぶ）。休止でない記録（保留の記録を含む）が残っているのに片付けのプロセスが終わっていた場合（マシンの再起動など）は、次に記録のある登録簿を読んだ `drain` が同じ確かめで起動し直す
- 片付けのプロセスの出力: 子の標準出力と標準エラー出力は `/dev/null` へ向け、専用のログのファイルは作らない。診断（起動・終了・再試行の結果・予期しない例外の要約）は、リレーハブの既存の診断ログ `relay/hub/hub-log.jsonl` に 1 行ずつ足す。役目を終えた後に残るファイルを増やさないためである（Value 6）。`hub-log.jsonl` の保持の扱いは今のまま変えない
- 起こす合図: 片付けのプロセスは、排他を持った直後、最初に登録簿を読むより前に、名前付きパイプ（`relay/hub/sweep.wake`）を開き、終わるまで閉じない。パイプが無ければ所有者だけが読み書きできる `0600` で作り、`lstat` で名前付きパイプであることと所有者が自分であることを確かめる。開くのは、読み出しのための非ブロックの記述子と、書き手がいなくなっても読み出しが終端に達し続けないための、自分の書き出しの記述子の 2 つである。眠る間は、読み出しの記述子を `select` で次に起きる時刻まで待つ。`drain` は、片付けのプロセスに知らせる事があるとき（動いている片付けのプロセスがいるのに記録を足したとき・下の「片付けへ戻る条件」で `retry_at` を早めたとき）に、このパイプを書き出しのために非ブロックで開いて 1 バイト書く。読み手がいなければ開けずに終わるので、何もしない（`drain` は待たない）。パイプを開くより前の合図は届かないが、その時点の記録の追加や前倒しは、開いた後の最初の登録簿の読み込みで見える。開いた後の合図は、片付けのプロセスが眠っていない間に届いてもパイプに溜まるので、次の `select` がすぐ返る。片付けのプロセスは、合図で起きたら溜まったバイトを読み捨てて手順 1 に戻る
- 片付けのプロセスの繰り返し: `--lock-fd` で受けた記述子の排他をそのまま使う。`--lock-fd` が無ければ `sweep.lock` を待たずに取り、取れなければ（別の片付けのプロセスが動いている）すぐ終わる。排他を持ったら次を繰り返す
  1. `hub.lock` を待って取り、マーカーの無い完了の記録を `_settle_cleanups` の完了の手順と同じ規則で反映する
  2. 休止でない片付け未確認の記録（保留の記録を含む）が 1 件も無ければ、`hub.lock` を持ったまま `sweep.lock` を放し、`hub.lock` を放して終わる。この順にするので、終わる直前に `drain` が記録を足しても、その `drain` の `ensure_sweeper` は `sweep.lock` を取れ、新しい片付けのプロセスを起動する
  3. `check_at` を持つ記録（下の「再試行の間隔」で保留にした記録）のうち、`check_at` を過ぎた記録を、tmux を打たずに確かめ、下の「片付けへ戻る条件」の表の 2〜4 行目を当てはめる。どれにも当たらなければ `check_at` を今 + 1 時間にする。これらを 1 回の保存で行う
  4. `retry_at` が null でない記録だけを再試行の候補にし、記録ごとに「選べる時刻」を決める。担当の無い記録は `retry_at`、担当のある記録は `retry_at` と `work_deadline` の遅いほうである。`retry_at` が null の記録は候補にも時刻の比較にも入れず、`check_at` だけで次の確かめを予約する。選べる時刻を過ぎた候補を古い順に 1 件選び、`owner`・新しい `claim`・`work_deadline` を書いて保存し、`hub.lock` を放す。選べる候補が無ければ、`hub.lock` を放し、候補の選べる時刻と、`check_at` を持つ記録の `check_at` のうち、最も早い時刻まで、起こす合図を待ちながら眠ってから手順 1 に戻る。担当を書いた直後に前の片付けのプロセスが止まり、`work_deadline` の前に起動し直した場合も、その記録の選べる時刻は `work_deadline` なので、それまで休まずに排他を取り直すことはない
  5. 選んだ記録を、排他の外の `_retry_orphan` で再試行し、手順 1 に戻る
- 眠り方を選んだ理由: 通知の無い間は次に選べる時刻まで眠るので、間隔が 1 時間に達した記録だけが残るとき、`hub.lock` の取得と登録簿の読み込みは 1 時間に 1 回で済む。採らなかった案: 60 秒ごとに登録簿を読み直して、早めた `retry_at` に気づく（記録が 1 時間ごとの間隔に達していても、1 時間に最大約 60 回、共有の `hub.lock` の取得と登録簿の読み込みが足され、依頼の `drain` と排他を取り合う）。採らなかった案: 合図にシグナル（`SIGUSR1` と `signal.sigtimedwait`）を使う（`sigtimedwait` は macOS に無い）
- 担当と反映の分担: 記録の担当を確定し、tmux を打つのは、片付けのプロセスだけである（手順 4・5）。完了の記録の照合と反映は、片付けのプロセス（手順 1 と、`_retry_orphan` の後）と `drain`（`_settle_cleanups` の完了の手順の「マーカーの無い完了の記録」）のどちらも行う。片付けのプロセスが完了の記録を書いた後、反映の前に止まっても、次の `drain` か次の片付けのプロセスが反映する。利用者の `ndf relay stop` は、担当の確定も反映も行わない（下の「一覧と停止」）
- 再試行の中身（`_retry_orphan`）: `Tmux.discard` は使わない。`Tmux.discard` はセッションの ID があれば一覧を引かずに `kill_marked` を打つが、再試行では、記録にセッションの ID があっても、毎回一覧で印を引き直す。手順は次のとおりで、tmux の呼び出しは最大 2 回、合計は `work_deadline` まで（`Tmux.timeout` 1 回分）である
  1. 記録のソケットを `socket_state` で読む。`present` なら、記録のソケットで `display-message -p 'ndf-server #{pid}' \; list-sessions -F '#{session_id} #{@ndf_start} #{session_name}'` を打つ。`classify_listing(done, <記録の印>, <記録の server>, procs)` で分ける（ソケットが無ければ打たずに同じ関数で分ける）。対象ありなら手順 2 へ、`absent` なら `cleaned`、`unconfirmed` なら表の `stage` で `unconfirmed` とする
  2. `found` なら、印が一致した行の ID と印で `kill_marked` を打ち、`classify_kill(done, <記録の server>, procs)` で分ける。`stopped`・`absent` なら `cleaned`、`unconfirmed` なら `unconfirmed` とする
  3. `unconfirmed` の `stage` は、上の表で決まる 3 つのどれかである。`silent` はサーバーの応答が無かった（タイムアウトか、残りの時間が無くて打てなかった）。`failed` はサーバーが応答したがエラーで終わった。`unreachable` は記録したサーバーに届かず、そのサーバーが終わったとも確かめられなかった
  4. 完了の記録に `result` と、`unconfirmed` なら `stage` を書く。あわせて、観測した `socket_id` と、上の完了の記録の表の条件に当たれば `server` を書く。公開は完了の記録と同じ決まりで行い、比べる `claim` はマーカーではなく片付け未確認の記録のものである。書いた後に `hub.lock` を待って取り、自分で反映する
- 反映と `claim` の無効化: `_retry_orphan` の完了の記録の反映は、1 回の保存で次をまとめて行い、その保存の後に完了の記録を消す。`cleaned` なら記録を消す。`unconfirmed` なら、記録の `owner`・`claim`・`work_deadline` を消し、完了の記録の `stage` を片付け未確認の記録の `stage` に写し、反映した時刻を `tried_at` に書き、前倒しの印 `nudged` を消し、完了の記録の `socket_id` と `server` を上の完了の記録の表の規則で写し、`tries` と `retry_at` を下の「再試行の間隔」のとおりに更新する。保存と完了の記録の削除の間で中断しても、残った完了の記録の `claim` は片付け未確認の記録の `claim`（消えたか、次の担当の新しい値）と一致しないので、次に反映する者（片付けのプロセスか `drain`）は反映せずに消す。マーカーから移した記録も `claim` を持たない形で作るので、完了の手順の 3 の前に中断して残ったマーカーの完了の記録も、移した記録には反映されない
- 再試行の間隔: 記録は、`unconfirmed` を反映した回数（`tries`）・続けて `failed` を反映した回数（`fails`）・`retry_at`・`stage`・`tried_at`・`nudged`・`socket_id`・`server`・作った時刻（`created_at`）・保留の確かめの時刻（`check_at`。保留でなければ null）・ソケットが無いと最初に確かめた時刻（`gone_since`。ソケットがあれば null）・休止の印（`dormant`）を持つ。マーカーから移したときは、`tries` と `fails` を 0、`retry_at` と `tried_at` を移した時刻 + 60 秒と移した時刻、`stage` を `silent`、`nudged` を偽、`check_at` を null にし、`socket_id` は移した時に読んだ値、`server` はマーカーの値にする。`unconfirmed` を反映するたびに、`tries` を 1 増やし、`stage` を写し、次の表で `fails`・`retry_at`・`check_at` を決める

  | 反映した `stage` | `fails` | `retry_at` | `check_at` | 理由 |
  | --- | --- | --- | --- | --- |
  | `silent`（記録を作ってから 24 時間以内） | 0 に戻す | 反映した時刻 + 60 秒 × 2^`tries`（最大 1 時間） | null | サーバーが一時的に応答しなくても、復旧すれば利用者の操作なしで片付く |
  | `silent`（記録を作ってから 24 時間を過ぎた） | 0 に戻す | null（tmux での再試行をやめる） | 反映した時刻 + 1 時間 | 保留。同じサーバーが 24 時間応答しないなら、同じ観測を繰り返しても結果は変わらない。以後は tmux を打たず、プロセスとソケットの観測（下の「片付けへ戻る条件」）だけを続け、再試行する根拠が変わったときだけ tmux を打つ（Value 2） |
  | `failed`（反映後の `fails` が 1〜2） | 1 増やす | `silent` と同じ間隔 | null | 一時的なエラーなら数回で解ける |
  | `failed`（反映後の `fails` が 3〜9） | 1 増やす | 反映した時刻 + 24 時間 | 反映した時刻 + 1 時間 | 保留。1 日に 1 回だけ再試行し、同じサーバーの一時的なエラーが解けたかを確かめる |
  | `failed`（反映後の `fails` が 10） | 1 増やす | null（tmux での再試行をやめる） | 反映した時刻 + 1 時間 | 保留の後の 1 日ごとの再試行が 7 回続けて失敗した。同じエラーの繰り返しに tmux の起動を使わない（Value 2「費用・時間・繰り返しの上限に当たれば、手を広げずにやめるか縮める」） |
  | `unreachable` | 変えない | null | 反映した時刻 + 1 時間 | 記録したサーバーに tmux では届かないので、打っても無駄である |

  `failed` の記録 1 件が足す tmux の起動は、保留の後は 1 日に最大 2 回（一覧と停止）を 7 日までで、合計で最大 14 回である。`silent` の記録 1 件が足す tmux の起動は、作ってから 24 時間の間の再試行（間隔が 1 時間に達するまでの 6 回と、その後の 1 時間ごとの約 22 回）の 1 回につき最大 2 回で、合計で約 56 回である。その後は、下の表の行 1・3 で `retry_at` が戻ったときだけ打つ。`check_at` を持つ記録を保留と呼び、`ndf relay ls` の `orphans` に `held: true` で載せる
- 片付けへ戻る条件: 保留の記録が再試行へ戻るか片付く条件と、`silent` の記録を前倒しする条件は、次の表だけで定める。表に無い出来事（同じサーバーでの別のレーンの起動や停止の成功など）では、`retry_at` も `fails` も変えない。サーバーが応答することは、`failed` の記録がエラーを受けた時点で分かっていたので、ほかの操作の成功は、一覧の取得や停止のエラーが解けた根拠にならないためである。どの行も tmux を打たない（`lstat` とプロセスの起動時刻の読み取りだけ）

  | # | 観測 | 観測する者と時機 | 対象の記録 | 変更 |
  | --- | --- | --- | --- | --- |
  | 1 | 記録と同じソケットのパスで起動を確定した（`_launch` の成功・回復の `started` の反映） | `drain`。その保存と同じ 1 回の保存で | `stage` が `silent` で `nudged` が偽の記録（24 時間を過ぎて保留にした記録を含む） | `retry_at` を「今」と「`tried_at` + 60 秒」の遅いほうにし、`nudged` を真にする。保留の記録なら `check_at` を null に戻す。サーバーが応答するようになったことが、応答の無かった記録の事情を変えるためである。`nudged` は次の反映で消えるので、前倒しは 1 回の試みにつき 1 回までである |
  | 2 | 記録した `server` の `process_state` が `ended` | 片付けのプロセスの手順 3（`check_at` ごと） | 保留の記録 | 記録を `cleaned` として消し、`hub-log.jsonl` に書く。サーバーが終われば、そのセッションも無い。`alive`・`unknown` では消さない |
  | 3 | ソケットの識別が記録の `socket_id` と違う（null からソケットが現れた場合を含む） | 片付けのプロセスの手順 3。`drain` も行 1 と同じ保存で、そのソケットの記録について確かめる | 保留の記録 | `fails` を 0 に戻し、`retry_at` を今、`check_at` を null にする。`gone_since` を null に戻す。次の再試行は、応答元の名乗りの PID と起動時刻で、記録したサーバーかを確かめてから印で照らし合わせる。別のサーバーなら、表の `unreachable` に戻る |
  | 4 | `server` が null で、ソケットのファイルが無い状態が、それを最初に確かめた時刻（`gone_since`）から 24 時間続いた | 片付けのプロセスの手順 3 | 保留の記録 | 記録を休止（`dormant` を真、`check_at` を null）にし、`hub-log.jsonl` に確かめた状態を「<名前> の起動の印 <印> を持つセッションは、<ソケット> にソケットも tmux のサーバーも 24 時間無いので、今は届かない。同じソケットに tmux のサーバーが現れたら、NDF が印で照らし合わせて片付ける」と書く。利用者に確認は求めない。`gone_since` は、手順 3 か再試行でソケットのファイルが無いと分かった最初の時刻で、ソケットが現れたら null に戻す。そのため、一覧がタイムアウトし続けた後にソケットが消えた場合も、消えた時刻から 24 時間を数える。起動のクライアントがタイムアウトして出力が無く、ソケットも作られなかった場合が当たる |
  | 5 | 休止の記録のソケットのファイルが現れた | `drain`（どの依頼でも。排他の中で、休止の記録のソケットを `lstat` で読むだけ） | 休止の記録 | 休止を解き（`dormant` を偽）、`gone_since` を null、`retry_at` を今にする。次の再試行は名乗りと印で照らし合わせ、記録が null なら応答元を起動したサーバーとみなす |

  休止の記録は、片付けのプロセスの候補にも `check_at` にも入らないので、片付けのプロセスは休止の記録だけが残ると終わる。`ndf relay ls` の `orphans` には `dormant: true` で載る

  行 1・3・5 で記録を変えたら、保存の後に `ensure_sweeper` を呼ぶ（片付けのプロセスが終わっていれば起動し、動いていれば合図を送る）。片付けのプロセスは、休止でない記録が 1 件も無くなると終わる（Value 6）。保留の記録が残る間は、`check_at` ごとの確かめのために終わらない
- 間隔を設けるのは、応答しない tmux サーバーの記録や片付けられない記録が残っても、tmux の起動と `Tmux.timeout` 分の待ちを繰り返さないためである（Value 2）。1 回に 1 件だけ選ぶのも、同じ理由である。再試行は片付けのプロセスだけが行うので、`drain` と、結果を待つ `submit` の tmux の呼び出しと待ちは、記録があっても増えない
- 同じレーンへのリクエストは、片付け未確認の記録があっても後回しにせず、そのまま処理する（`_triage` は記録を見ず、`registry.cleanups` も記録を返さない）。片付けは印で対象を特定するので、後から同じ名前で起動したセッションは止めない
- 一覧と停止: `ndf relay ls` は、各行に片付け未確認の記録の一覧（`orphans`。リクエストの ID・ソケットのパス・作った時刻・`tries`・`retry_at`）を載せる。`ndf relay stop <名前>` は、記録を扱わず、レーンの行の今のセッションだけを止める。記録のセッションを片付けるのは片付けのプロセスだけで、利用者の操作も、後の依頼も要らない。そのため、利用者が同じ名前で起動し直したレーンを止めずに、古いセッションだけが片付く

マーカーの段階ごとに、`_settle_cleanups` と `_triage` は次の表（段階の表）のように扱う。上の行から順に当てはめる。

| 段階 | 完了の記録 | リクエスト元・担当 | `_settle_cleanups` | `_triage`（同じレーンへのリクエスト） |
| --- | --- | --- | --- | --- |
| どれでも | マーカーと同じ `claim` の記録がある | どれでも | 完了の手順を行う（担当が生きていても行う） | 残す |
| どれでも | 違う `claim` の記録だけがある | どれでも | その記録を消し、下の行で扱う | 残す |
| `launch` | 無い | リクエスト元が生きている | 何もしない（そのプロセスが排他の外で起動を進めている） | 残す |
| `launch` | 無い | リクエスト元が終わっていて、期限 D の前 | 何もしない（環境の受け取りがまだ待っている） | 残す |
| `launch` | 無い | リクエスト元が終わっていて、期限 D を過ぎた | `phase` を `recover` に、`owner` を自分に、`claim` を新しい値に、`work_deadline` を今 + `Tmux.timeout` に書き換えて保存し、`_recover_launch` の対象として返す | 残す |
| `recover`・`cleanup` | 無い | 担当が生きていて、`work_deadline` の前（自分も含む） | 何もしない（担当が排他の外で作業している） | 残す |
| `recover` | 無い | 担当が終わったと確かめた（`process_state` が `ended`）が、旧担当の `claim` の停止の予告（`settled/<ID>.<claim>.kill`）がある | `phase` を `cleanup` に書き換え、下の `cleanup` の行と同じに引き継ぐ。遅れて実行される旧担当の停止が、新しい担当の確定したレーンを止めないためである | 残す |
| `recover` | 無い | 担当が終わったと確かめた（`process_state` が `ended`）。停止の予告が無い | `owner` を自分に、`claim` を新しい値に、`work_deadline` を今 + `Tmux.timeout` に書き換えて保存し、`_recover_launch` の対象として返す | 残す |
| `recover` | 無い | `work_deadline` を過ぎたが、担当が生きているか、生死を確かめられない | `phase` を `cleanup` に書き換え、`owner`・`claim`・`work_deadline` は下の行と同じに書き換えて保存し、`_run_cleanup` の対象として返す。旧担当は手順 3 で同じ起動の印に `kill_marked` を打ったかもしれず、その結果が分からない間に新しい担当がそのセッションを `started` と確定すると、遅れて届いた旧担当の停止が登録したレーンを止めるためである。依頼元はもう終わっているので、起動を確定せずに片付ける | 残す |
| `cleanup` | 無い | 担当が終わった、または `work_deadline` を過ぎた | `owner` を自分に、`claim` を新しい値に、`work_deadline` を今 + `Tmux.timeout` に書き換えて保存し、`_run_cleanup` の対象として返す。片付け中のマーカーは、引き継いでも `started` にしない | 残す |

担当が生きていても `work_deadline` を過ぎれば引き継ぐのは、担当が別のリクエストを待つなどして生き続けても、回復や片付けが止まったままにならないようにするためである。担当の作業は `work_deadline` までに終わる（tmux の呼び出しの合計が `Tmux.timeout` 1 回分を超えない）ので、過ぎてもまだ記録が無ければ、担当は記録を書かずに終わったか、止まっている。

シグネチャを決めた理由: `_launch` が待ち受けを引数で受けるのは、決定 2 の手順 2 のとおり、待ち受けをレーンを止める前に作るためである。待ち受けを作るのは `spawn` と `restart` で、作れなければレーンを止めずに返す。片付ける対象を `Outcome` に添えるのは、`spawn`・`restart`・`handle` のシグネチャを変えずに、`drain` まで届けるためである。

- `drain`
  - 事後条件: 排他を持つ時間は、リクエスト 1 件ごとに決定 2 の「排他を持つ時間」の (a)・(b) の和を超えない。起動の受け渡しと確認、片付けは排他の外で行う
  - 副作用: 受付箱・結果・登録簿・`settled/` のファイルの読み書き、tmux（`spawn`・`restart`・`stop` を通して）
- `_launch`
  - 事後条件: tmux を打つ前に、起動中のマーカーを登録簿に保存し、その後に排他を放している。tmux・受け渡し・`_confirm` の間は排他を持たない。マーカーには起動に使った `tmux_exe` がある。返るときには、成功ならマーカーが消えて `tmux_socket`・`tmux_exe`・`tmux_mark`・`tmux_server`（`Started.server`。読めなければ null）を持つ行が保存され、失敗ならマーカーが残っている（`drain` が片付け中へ書き換え、`owner` を自分に、`claim` を新しい値に、`work_deadline` を今 + `Tmux.timeout` にする）
- `_run_cleanup`（排他の外）
  - 事後条件: tmux の呼び出しの合計の待ちは、`work_deadline` まで、つまり `Tmux.timeout` 1 回分を超えない
  - 手順: 受け渡しのソケットのファイルを下の「受け渡しのソケットの片付け」で消す → `Tmux.discard` を `work_deadline` まで打つ → `Observed.state` が `stopped`・`absent` なら `cleaned`、`unconfirmed` なら `unconfirmed` の完了の記録を書く（分け方は tmux の節の「確認した不在と確認の失敗の分け方」） → 排他を待たずに取れれば完了の手順を行う
- `_recover_launch`（排他の外）
  1. `work_deadline` までの残りの時間で、マーカーのサーバーに `display-message -p 'ndf-server #{pid}' \; list-sessions -F '#{session_id} #{@ndf_start} #{session_name}'` を 1 回打ち、`classify_listing(done, <マーカーの印>, <マーカーの server>, procs)` で分ける（`Tmux.discard` と同じ関数）。この 1 回の出力から、印を持つセッションの ID と名前（`Observed.session_id`・`session_name`）と、応答元のサーバーの識別（`Observed.server`）を受け取る。`unconfirmed` なら、手順 4 へ進む
  2. `registry.start_seen` を 1 回読み、`_start_verdict(name, seen, <Observed.session_name がレーンの名前である>)` で判定する。`_confirm` と同じ判定なので、錠だけを持つ状態や、ラッパーが起動を断って終わった状態は成功にしない。成功なら `started` とする
  3. 成功でなければ、印を持つセッションがあればその ID と印で `kill_marked` を残りの時間で打ち、`classify_kill(done, <マーカーの server>, procs)` で分ける。`stopped`・`absent` は `cleaned`、`unconfirmed` は `unconfirmed` とする。一覧が `absent` なら、止めるものが無いので `cleaned` とする
  4. 受け渡しのソケットのファイルを、下の「受け渡しのソケットの片付け」で消す。成功でも失敗でも行う
  5. 完了の記録を書く。`started` なら、一覧の `Observed.session_id` を記録の `session_id` に書く。マーカーの `server` が null で `Observed.server` があれば、その識別も完了の記録の `server` に書く。排他を待たずに取れれば完了の手順を行う。取れなければ、次の `drain` が完了の手順を行う
- 受け渡しのソケットの片付け（`_run_cleanup`・`_recover_launch`）: 依頼元がプロセスごと終わると、`Listener.close` を通らずにソケットのファイルが残る。マーカーに記録したパスについて、親のディレクトリが `env_receive.safe_dir` の受け渡し用の規則を満たし、ファイルを `lstat` で読んだ結果がソケットの種類で所有者が自分のときだけ消す（`unlink(missing_ok=True)`）。当たらなければ消さずに `hub-log.jsonl` に書く。別のファイルに差し替えられていても消さないためである
- `_settle_cleanups` の完了の手順（完了の記録があるマーカー。段階によらない）。どこで中断しても、次の `drain` が同じ手順を続きからやり直せる順にする
  1. 記録の `result` を上の表のとおり反映する。記録のリクエストの ID と `claim` がマーカーと違えば反映しない。`unconfirmed` なら、マーカーの内容を片付け未確認の記録に移す
  2. 登録簿からマーカーを消して保存する（手順 1 の行の保存・記録の移し替えと同じ 1 回の保存にする）
  3. 完了の記録を消す
  - マーカーの無い完了の記録は、同じリクエストの ID の片付け未確認の記録（`orphans`）と照らし合わせてから消す。`_retry_orphan` の結果は、マーカーではなくこの記録に対応するからである
    - 片付け未確認の記録があり、`claim` が一致する: 先に「片付け未確認の記録」の「反映と `claim` の無効化」の箇条のとおり結果を反映する（`cleaned` なら記録を消し、`unconfirmed` なら担当と `claim` を消して `tries` と `retry_at` を更新する）。反映と同じ 1 回の保存の後に、完了の記録を消す
    - 片付け未確認の記録はあるが `claim` が違う: 引き継がれた旧担当の記録なので、反映せずに消す
    - マーカーも片付け未確認の記録も無い: 手順 3 の前に中断した残りなので、手順 3 だけを行う

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `drain` | リクエストしたプロセスが終わっていた | リクエストの後に `ndf` が止まった | `_owner_of` が `gone` | 断る | 結果のファイルは作らない（読む者がいない）。`hub-log.jsonl` に、リクエストの ID・種類・レーンの名前と「リクエスト元が終わった」を書く | リクエストのファイルを消す。新しいリクエストなら再実行できる |
| `spawn`・`restart` | 待ち受けを作れない・tmux のソケットのディレクトリを使えない | `env_handoff.HandoffError`・`tmux.TmuxDirError` | `open_listener`・`tmux.socket_dir` | 呼び出し元へ返す | 「<名前> を起動しない: <理由>」、`precondition` | レーンを止める前に返るので、後始末は無い |
| `_launch` | tmux のセッションを作れない・環境を渡せない・起動を確かめられない | `Started` が失敗・`Delivered` が偽・`_confirm` が偽 | 各処理の戻り値 | 接続を閉じる → 待ち受けを閉じてソケットを消す、を排他の外で行い、排他を取り直してから `leftover` を添えて返す | 片付けの後に、今と同じ文と `precondition` | `drain` が起動中のマーカーを片付け中へ書き換え、排他の外で片付ける。リクエストし直せば再実行できる |
| `stop`・`restart` | 所属先が決まらない | 下の `lane_server` の判定表で結果が `precondition` の行。旧バージョンの行で、旧ラッパーのプロセスがそのサーバーのペインの中にあると確かめられない場合を含む | `lane_server` | 呼び出し元へ返す | 「起動した時と `TMUX_TMPDIR` が違うシェルからは、旧バージョンのレーンを特定できない」などの文と `precondition` | 何も止めない。停止シグナルのファイルも置かない。起動した時のシェルからもう一度打てる |
| `_run_cleanup`・`_recover_launch`・`_retry_orphan` | セッションを止めたかを確かめられない | 上の分け方の表で `unconfirmed` の行 | `classify_listing`・`classify_kill` | `unconfirmed` の完了の記録を書く（片付けを済ませた `cleaned` とは分ける） | 結果のファイルか `hub-log.jsonl` に、確かめられなかったことと、NDF が後で自動で片付けること | 完了の手順でマーカーを片付け未確認の記録へ移す。片付けのプロセス（`ndf relay sweep`）が、後の依頼を待たずに印で再試行する。同じレーンへの後のリクエストは止まらない |
| `_settle_cleanups` | 担当が作業を終えていない | 担当のプロセスが終わった・`work_deadline` を過ぎても記録が無い | マーカーの `owner` を `_owner_of` と同じ規則で見る・`work_deadline` と時計の比較 | `owner`・`claim`・`work_deadline` を書き換え（`claim` の決まりは「完了の記録」の段落）、排他の外で回復か片付けを引き継ぐ | 無し | 何度引き継いでもよい（片付けは印を確かめて止めるので、2 回目は何も止めない） |

設計書の決定に無い扱い: 排他の外の作業の結果を、完了の記録 `relay/hub/settled/<リクエストの ID>.<claim>.json` で示す。担当が排他を取り直せないまま終わっても、生き続けて別のリクエストを待っていても、次に排他を取ったプロセスが反映できるようにするためである。本文の項目は、上の「完了の記録」の段落で定めたとおりである。役目を終えたファイルは、完了の手順の 3 で消す（Value 6）。起動中・回復中のマーカーと `work_deadline` も、設計書の決定 2 に無い扱いで、ここで決める。

### 分岐の条件と結果

`_triage` の判定表。`drain` は受付箱を古い順に読み、「残す」としたリクエストのレーンの名前を `held` に足していく。

| リクエストの種類 | リクエスト元 | レーンの名前が `held` にあるか、レーンの行にマーカー（起動中・回復中・片付け中のどれか）がある | 結果 |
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

| 登録簿の行 | `tmux_socket` | 確かめる tmux の呼び出しとプロセスの情報 | 結果 |
| --- | --- | --- | --- |
| ある | ある | 無し（`socket_dir(<パス>, uid, create=False)` だけ） | 確かめを通ればそのパスの `Tmux`（行に `tmux_exe` があればその実行ファイル。`Tmux.on(<パス>, <tmux_exe>)`）。ディレクトリとソケットの確かめでは、同じパスにサーバーが作り直されたことは分からないので、`stop`・`restart`・置き換えは、返った `Tmux` で行の `tmux_mark` を持つセッションだけを止める。`TmuxDirError` なら `precondition`。ディレクトリが無い（`FileNotFoundError`）ときも None にせず、tmux を打たない印を付けたそのパスの `Tmux`（`Tmux.on(<パス>, <tmux_exe>, dir_missing=True)`）を返す。動いていないかは `Tmux.stop_marked` が tmux を呼ばずに、分け方の表の 3 行目で、記録したサーバーの終了を確かめて決める（ソケットのファイルが無いだけでは「動いていない」としない） |
| ある | 無い（旧バージョンの行） | `ndf-lanes` のパスにソケットがあれば `display-message -p 'ndf-server #{pid}' \; list-panes -s -t '=<名前>' -F '#{session_id} #{pane_id} #{pane_pid}'`（読み取りだけで、セッションの設定を変えない）を 1 回。続けて、レーンのロックを実際に持つプロセスを `procinfo.lock_holder` で特定し、その祖先を読む | ロックを持つ旧ラッパーの祖先に、そのサーバーのそのセッションのペインのプロセスがあると確かめられたときだけ、そのサーバーと、名乗りのサーバーの識別と、確かめたセッションとペインを `Pinned` で返す。ロックを持つプロセスを特定できなければ `precondition`。ソケット・セッション・旧ラッパーのどれかが確かめられなければ `precondition`（同じ名前のセッションがあるだけでは、そのサーバーを所属先にしない）。ただし、レーンのロックが取られていない（`identity.lock_held` が偽）ときは、旧ラッパーは終わっている。tmux を打たずに None（動いていない）を返す。`restart` と置き換えは、旧サーバーのセッションに触れずに後継を新サーバーで起動する。`stop` は何も止めずに「動いていない」と返す。旧サーバーに同じ名前のセッションが残っていても、ロックを持つ旧ラッパーがいないので、NDF のレーンとは確かめられず、止めない |
| 無い・ラッパーのロックがある | — | `ndf-lanes-v2` と `ndf-lanes` のうち、`socket_state` が `present` の候補で `display-message -p 'ndf-server #{pid}' \; list-panes -s -t '=<名前>' -F '#{session_id} #{pane_id} #{pane_pid}'`（読み取りだけで、セッションの設定を変えない）（最大 2 回。ソケットの無い候補には打たない）。続けて、レーンのロックを実際に持つプロセスを `procinfo.lock_holder` で特定し、その祖先を読む | ロックを持つプロセスの祖先に、片方のサーバーのそのセッションのペインのプロセスがあれば、そのサーバーと確かめたセッションを `Pinned` で返す。同じ名前のセッションが両方にあっても、ロックを持つプロセスがいる側に決まる。祖先に tmux のプロセスが無ければ `Outside`（tmux の外の正規のラッパー。`NamedTuple(holder: int, holder_start: float, stop_notice: bool)`）。`stop_notice` は `lock_holder` が返した `Holder` の値で、停止のときに置くファイルを決める（「停止シグナルと起動の印」）。それ以外（ロックを持つプロセスを特定できない・祖先の tmux がどちらの候補でもない・読めない）は `precondition` |
| 無い・ロックも無い | — | `ndf-lanes-v2` と `ndf-lanes` の両方で `Tmux.has`。ソケットのファイルが無い候補は `socket_state` だけで `absent` になり、tmux を打たない。tmux を打つのはソケットのある候補だけで、2 回になるのは新旧の両方のサーバーが動いているとき（旧版のレーンが残る移行の間）だけである | 両方が `absent` なら None（動いていない）。どちらかが `present` か `unconfirmed` なら `precondition` で、どのセッションも止めない（登録簿の行ともロックを持つラッパーとも対応しないので、NDF のレーンだと確かめられない） |

旧バージョンの行の確かめ方と、ロックも無い未登録のレーンは、設計書の決定 2 を補う扱いで、ここで決める。

停止シグナルと起動の印: 停止シグナルのファイルはレーンの名前のディレクトリに置くので、名前だけで置くと、古い登録簿の行への停止が、同じ名前で別に起動したラッパーにも届く。そこで、NDF が送る停止は、宛先を名前に入れた別のファイル（宛先付きの通知）にし、利用者が `touch` する手動停止用の `stop` とは分ける。宛先を `stop` の中身に書くと、`touch` は既にあるファイルを空にしないので、古い宛先の中身が残った `stop` を利用者が `touch` しても、ラッパーが手動の停止と認識できないためである。ファイルと読み方は次のとおりである。

| ファイル | 置く者 | ラッパーの扱い |
| --- | --- | --- |
| `stop` | 利用者の `touch`・旧版の NDF。この版の NDF は、`Outside` と `Pinned` への停止で、宛先のラッパーの `stop_notice` が偽（旧版のラッパーと確かめた）ときだけ、宛先付きの通知に加えて中身の空の `stop` を置く（下の「返し方」）。それ以外の停止では置かない | 中身によらず止まる（今のとおり） |
| `stop.mark-<起動の印>` | `tmux_socket` のある行への停止。`stop_marked` が `stopped` を返した後に限って、行の `tmux_mark` で置く（`stop_signal.location_stop(directory, mark=<印>)`） | 印が自分の `NDF_RELAY_MARK` と同じなら止まる。`spawn_env` は、ペインの環境に起動の印を `NDF_RELAY_MARK` として入れる |
| `stop.holder-<PID>-<起動時刻>` | `Outside` と `Pinned` への停止。確かめたロックを持つプロセスの PID と起動時刻で置く（`stop_signal.holder_token(pid, start)` で名前を作る）。`Pinned` では、`Tmux.stop_pinned` が `stopped` を返した後にだけ置き、`foreign`・`absent`・`unconfirmed`（`maybe_ran` が真の場合を含む）では置かない | 自分の PID と `account_registry.proc_start` で作った値と同じなら止まる |

`tmux_socket` のある行は、所属先のパスが分かっても、行の `tmux_mark` のセッションが今もあるかは `stop_marked` を打つまで分からないので、印で宛先を決める。`Outside` と `Pinned` も、確かめた後にそのラッパーが終わり、同じ名前の後継が起動しうるので、ロックを持つプロセスで宛先を決める。ラッパーは `stop_signal.has_stop(directory, mark, holder)` で、`stop` と、自分宛ての通知のどちらかがあれば止まり、止まるときに両方を消す。宛先が自分でない通知では止まらず、そのファイルを消す。ラッパーはレーンのロックを持って動くので、宛先のラッパーは既に終わっており、その通知を読む者はいないためである。

旧版のラッパーは `stop` しか読まないので、`Outside` と `Pinned` への停止では、宛先のラッパーが宛先付きの通知を読めるかを、ロックを持つプロセスに結び付いた記録で決める。版数では決めない。このリポジトリは実装の PR ごとに版を上げないので、通知に対応する前と後の実装が同じ版数を名乗りうるためである。

- 記録: この版のラッパーは、`wrapper.json` を書く共通の関数 `wrapper.Wrapper._write_state` で、`pid` と同じ書き込みに毎回 `stop_notice: true` を入れる。`_write_state` は `starting` の後も、`running` や待機などへ状態が変わるたびにファイル全体を書き直すので、起動時だけ書くと、状態を更新した後の新しいラッパーが旧版と判定されるためである。`stop_notice` を書くのは、宛先付きの通知を読むラッパーだけである
- 判定: `procinfo.lock_holder` は、`wrapper.json` の `pid` がロックを持つプロセスだと確かめてから、その PID と、同じ読み取りで得た `stop_notice` を `Holder`（`NamedTuple(pid: int, stop_notice: bool)`）で返す（下の「ロックを持つプロセスの特定」）。`hub.stop` はファイルを読み直さない。PID が一致したときの `stop_notice` だけを使うので、別のラッパーの記録で判定することは無い
- 返し方: `stop_notice` が真なら、宛先付きの通知だけを置く。`stop_notice` が無い（偽）なら、ロックを持つプロセスが旧版のラッパーだと確かめられたので、宛先付きの通知に加えて、今のとおり中身の空の `stop` を置く。`wrapper.json` を読めないか `pid` がロックを持つプロセスと一致しないときは、`lock_holder` が None を返し、今の規則どおり何も置かずに `precondition` を返す。旧版と確かめていないラッパーに宛先の無い `stop` を置くことは無い
- 残る危険: 旧版のラッパーへ `stop` を置いたときだけ、確かめた後にそのラッパーが終わり、同じ名前の後継が起動すると、後継も止まりうる。これは今の NDF の動きと同じで、旧版のレーンが残る間だけ起きる。`tmux_socket` のある行のラッパーは、この版が起動したものなので、`stop` を置かない。後継もこの版が起動するので、旧版のラッパーが後継になることは無い

- ラッパーとペインの対応: 旧バージョンの行と、登録簿に無くロックがあるレーンは、所属先のパスを記録していない。どちらも、ロックを持つラッパーのプロセスがどのサーバーのペインの中にあるかで所属先を決め、同じ名前のセッションがあるだけでは決めない。対応を確かめられなければ、停止シグナルのファイルも置かず、セッションも止めない
- ロックを持つプロセスの特定（`procinfo.lock_holder(directory: Path, name: str) -> Optional[Holder]`。`Holder` は `NamedTuple(pid: int, stop_notice: bool)` で、`stop_notice` は同じ `wrapper.json` の値（上の「停止シグナルと起動の印」））: 起動引数（`relay run --name <名前>`）は、同じ名前で別に起動してロックを取れなかったラッパーにも一致するので、それだけではプロセスを選ばない。ラッパーは、ロックを取った後にだけ状態のファイル（`wrapper.json`）へ自分の PID を書き、ロックを取れなかったラッパーは書かずに終わる（`wrapper.Wrapper.run`。11.0.0 からどの版も同じ）。そこで、`wrapper.json` の `pid` を候補にし、次の 3 つがそろったときだけロックを持つプロセスとする。(1) ロックが取られている（`identity.lock_held`）。(2) その PID のプロセスが生きていて、起動引数が `relay run` と `--name <名前>` を含む（PID の使い回しを除く）。(3) Linux では、`/proc/locks` の `FLOCK` の `WRITE` の行のうち、ロックのファイルの装置番号と inode が一致する行がちょうど 1 つで、その PID と一致する。macOS では `/proc/locks` が無いので (1)(2) で決める。どれかに当たらなければ None で、`lane_server` は `precondition` を返す
- 旧バージョンの行: 旧版の登録簿の行は所属先のパスを持たない。異なる `TMUX_TMPDIR` のサーバーにも同じ名前のセッションがありうるので、同じ名前のセッションの存在だけでは、旧レーンがそのサーバーにあるとは言えない。旧ラッパーはペインのコマンドとして動くので、そのサーバーのペインの子孫にあれば、そのサーバーが所属先である。tmux の呼び出しは、`has-session` を `list-panes` に替えるだけで 1 回のままである
- 確かめたセッションの引き継ぎ: `Pinned` を受けた `stop`・`restart`・置き換えは、名前ではなく、確かめたセッションとペインを照らし合わせてから止める。止めるコマンドは `Tmux.stop_pinned` の `display-message -p 'ndf-server #{pid}' \; if-shell -F -t <Pinned.pane_id> '#{&&:#{&&:#{==:#{pid},<Pinned.server.pid>},#{==:#{session_id},<Pinned.session_id>}},#{&&:#{==:#{session_name},<名前>},#{==:#{pane_pid},<Pinned.pane_pid>}}}' 'kill-session -t <Pinned.session_id>' 'display-message -p ndf-name-mismatch'` の 1 回である。
  - 照合をサーバーの側の条件に入れる理由: サーバーの PID・セッションの ID・名前・ペインのプロセスの PID の照合は、`if-shell -F` の条件に入れる。`display-message` の名乗りは出力するだけで後ろのコマンドを止めないので、出力で PID の違いに気づく時点では、作り直したサーバーの同じ ID・同じ名前のセッションを既に止めうるためである（[tmux 3.2 の if-shell](https://github.com/tmux/tmux/blob/3.2/cmd-if-shell.c#L68-L91)）
  - ペインのプロセスの PID を入れる理由: サーバーの PID だけだと、同じソケットに作り直したサーバーが同じ PID を使い回したときに、同じ ID・同じ名前のセッションを区別できない。tmux の `#{start_time}` は秒の単位なので、同じ秒に起動したサーバーも区別できない（[tmux 3.2 の書式](https://github.com/tmux/tmux/blob/3.2/format.c)）。ペインのプロセスは、確かめたロックを持つプロセスの祖先である。作り直したサーバーで条件が一致するには、サーバーとペインの 2 つのプロセスが、それぞれ同じ役割で同じ PID を使い回す必要がある
  - 所属先を調べる段階で印を付けない理由: 設計のレビューの途中には、調べる呼び出しの中で `set-option` で候補のセッションに `@ndf_pin` を付け、その値を条件に入れる案があった（今のコードには無い処理で、この設計では採らない）。この案では、ラッパーとペインを照らし合わせる前に両方の候補へ書き込むので、利用者が作った同じ名前のセッションの設定も書き換える（[tmux 3.2 の set-option](https://github.com/tmux/tmux/blob/3.2/cmd-set-option.c#L138-L165)）。照らし合わせた後に印を付ける案も、照らし合わせた後の呼び出しが 1 回増え、その呼び出しの照合はこの停止の条件と同じなので、守れる範囲は変わらない。そのため、調べる段階は読み取りだけにし、どのセッションの設定も変えない
  - 止めない場合: 名乗りの PID か起動時刻が `Pinned.server` と違うとき・`can't find session` か `can't find pane` のとき・`ndf-name-mismatch` のときは何も止めず、停止シグナルのファイルも置かずに `precondition` を返す（結果の分け方は `classify_stop` の表の 3・8・9 行目）。確かめた後にセッションが終わり、同じ名前のセッションが作り直されても、tmux のセッションの ID は同じサーバーの中で使い回されないので、作り直したセッションは止まらない
  - tmux での確かめ: 2026-12-11 に、Ubuntu 22.04 の tmux 3.2a（Docker の `ubuntu:22.04` に入れたもの）と手元の tmux 3.6 で、試用専用の `TMUX_TMPDIR` と `-f /dev/null` を使って次を確かめた。どちらの版でも結果は同じだった。(1) 調べるコマンドは `ndf-server <PID>` と `$0 %0 <ペインの PID>` を出して終了コード 0 で終わり、その後の `show-options -t '=lane1:'` にユーザーオプションは無かった。(2) 止めるコマンドは、4 つがすべて一致したときだけ名乗りの後に出力なしで終了コード 0 で終わり、`lane1` が止まって同じサーバーの別のセッション `other` は残った。(3) ペインのプロセスの PID・サーバーの PID・名前のどれか 1 つだけを違う値にすると、`ndf-name-mismatch` を出して終了コード 0 で終わり、セッションは残った。(4) 止めた後にもう一度打つと、ペインが無くても `ndf-name-mismatch` を出して終了コード 0 で終わった。(5) サーバーを止めて同じソケットで起動し直し、同じ ID・同じペインの ID・同じ名前のセッションを作って同じコマンドを打つと、`ndf-name-mismatch` を出し、作り直したセッションは残った。(6) 名前の無いセッションを調べると、`can't find window: <名前>` で終了コード 1 になった。`lane_server` はこれを、そのサーバーにそのセッションが無いと扱う
- ロックも無い未登録のレーン: 両方のサーバーで無いと確かめれば、止めるセッションもラッパーも無いので、今の `stop` と同じく「動いていない」とする。`precondition` にすると、`ndf relay stop` が何も動いていないレーンで失敗するためである。同じ名前のセッションが片方にでもあれば、止めずに `precondition` とする。登録簿の行もロックを持つラッパーも無いので、そのセッションが NDF のレーンだとは確かめられず、利用者が手で作ったセッションを止めると、そこで動いている作業が失われるためである。有無を確かめられなかった候補（`unconfirmed`）も、セッションが無いとは扱わずに `precondition` とする
- tmux の外のラッパー: tmux の外で正規に起動した `ndf relay run` は、登録簿に無く、ロックを持ち、どちらのサーバーにもセッションが無い。この場合は、停止シグナルのファイルを置くだけで止まる（今の `_stop_one` の tmux の外の扱い）。別の `TMUX_TMPDIR` のサーバーで動くラッパーと区別するため、ラッパーのプロセスの祖先に tmux があるかを読む

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `REQUESTS_DIR` | 定数 | `domains/relay/hub.py` | `"requests-v3"` |
| `OWNED_KINDS` | 定数 | 同上 | `spawn`・`spawn-held`・`replace`・`restart` |
| `SETTLED_DIR` | 定数 | 同上 | `"settled"` |
| 一時の名前の前置き | 定数 | 同上 | `"ndf-start-"`（後ろに無作為の 16 進数 8 桁） |
| 起動の印の長さ | 定数 | 同上 | 16 バイト（16 進数で 32 桁） |
| 期限 D | 値 | `_launch` の局所の値 | `ctx.clock()` + `ctx.started.seconds`（`new-session` の直前） |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 別々のシェルの `ndf` の `drain` | 受付箱・結果・登録簿 | 今と同じ `hub.lock`（待たずに取る） | 自分のリクエストだけを処理するので、取れなかったプロセスは次の `drain` で自分のリクエストを処理する |
| 起動中・回復中・片付け中のプロセスと、同じレーンへリクエストするプロセス | 登録簿のレーンの行と tmux のセッション | 排他の中で、tmux を打つ前に起動中のマーカー（`pending`）を書いてから排他を放す。成功も失敗も、排他を取り直して登録簿を読み直してから保存する。失敗したら片付け中へ書き換えてから排他を放す。マーカーのあるレーンへのリクエストは `_triage` が残す | マーカーを書いたプロセスが終わるか、担当が `work_deadline` を過ぎても完了の記録を書かなければ、次に排他を取ったプロセスが、段階の表のとおりに引き継ぐ。排他の中では tmux を打たない。片付けは印を確かめてから止めるので、2 回目は何も止めない |
| 起動中・片付け中のプロセスと、別のレーンへリクエストするプロセス | `hub.lock` | 受け渡し・起動の確認・片付けは排他の外なので、待たない | 無し |
| リクエストしたプロセスと、ペインの環境の受け取り | 受け渡しのソケット | 1 つのリクエストに 1 つのソケット（無作為の名前）。接続は 1 回だけ受ける | 中断したらソケットを消す。受け取りの側は exec しない |

この取り方を選んだ理由: 決定 2 の「起動の間の排他」と「片付けの期限と排他」のとおり、あるレーンの受け取り側の応答待ちや先の起動の失敗で、別のレーンのリクエストを待たせないためである。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `drain` | リクエストの ID・成否・`summary`・原因の種類（今と同じ） | `relay/hub/hub-log.jsonl` | 環境の名前と値 |
| `_run_cleanup`・`_recover_launch`・`_retry_orphan` | 完了の記録（項目は「完了の記録」の段落のとおり） | `relay/hub/settled/<リクエストの ID>.<claim>.json` | 環境の値 |
| `_launch`・`drain` | 登録簿の `pending`（段階、プロセスの PID と起動時刻、リクエストの ID、セッションの ID か一時の名前、起動の印、期限 D、2 つのソケットのパス、tmux の実行ファイル） | `relay/hub/registry.json` | 環境の値 |
| `drain`・`_settle_cleanups` | リクエスト元が終わったリクエストの診断（リクエストの ID・種類・レーンの名前・`summary`）と、引き継いで確定した起動 | `relay/hub/hub-log.jsonl` | 環境の値 |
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
| `reap` | 同じ名前の先の依頼の依頼元が、起動中のマーカーを書いた後に終わり、ほかの依頼が来ないとき、待っている依頼が偽の時計で期限 D を過ぎた後に `reap` を呼び、マーカーが回復され、先の依頼が断られる。その後、待っている依頼は起動の排他を取り直して `drain` で処理される | 期限 D の前は `reap` を呼ばない。先の依頼元が生きている間も呼ばない | `reap` の中では受付箱の依頼が 1 件も処理されず、偽の `_launch` は呼ばれない |
| `drain`・`_triage` | 2 つのプロセスのリクエストがあるとき、自分のリクエストだけを処理し、もう一方を残す（受け入れ条件 15） | 残した再起動と同じレーンへの後の停止も残し、再起動の後に処理する。停止を残している間は、停止シグナルのファイルが無い | 終わったプロセスのリクエストを断り、結果のファイルを作らない。名前を決めない起動は後のリクエストを残す理由にしない |
| `_launch` | 渡した環境に `REDMINE_API_KEY` と `REDMINE_URL` が同じ値で入る（受け入れ条件 2）。tmux を打つ前に、`tmux_exe` を持つ起動中のマーカーが登録簿に保存されている。成功すると行に `tmux_socket`・`tmux_exe`・`tmux_mark` があり、マーカーが無い | 期限 D を過ぎて読んだ応答には許可を送らない | どこで失敗しても、接続を閉じる → ソケットを消す → この起動のセッションを止める、の順になる。名前でセッションを止めない（受け入れ条件 14） |
| `_settle_cleanups`・`_recover_launch`（起動の中断） | `GO` を送った後に依頼元が終わった起動を、期限 D の後に、印を持つセッションと `_start_verdict` の成功から `started` として確定する。排他の中では tmux を打たず、一覧の取得の間に別のレーンの依頼が進む | 期限 D の前は何もしない。完了の記録のリクエストの ID がマーカーと違えば反映しない | 印を持つセッションが無いとき・錠だけで `up` が無いとき・ラッパーが起動を断って `stopped` を書いたときは成功にしない。結果のファイルを作らず、`hub-log.jsonl` に書く |
| `_recover_launch`（結果の分け方） | 同じサーバーの一覧で印を持つセッションが無いとき・同じサーバーの `kill_marked` が `can't find session` か `ndf-mark-mismatch` のときは `cleaned`。1 回の一覧から名前とサーバーの識別を受け取り、`started` ではマーカーの `server` が null でも行に `tmux_server` が残る。新しい起動と置き換えのそれぞれで、依頼元が `GO` の後に終わったときの回復の `started` が、通常の成功と同じ `cwd`・`args`・`role`・`plan`・`seat`・`version` の行を保存し、行にあった `orphans` が残る | `kill_marked` の前に残りの時間が尽きたら打たずに `unconfirmed`。`no server running` と名乗りの違う出力は、偽の `Procs.state` が `ended` なら `cleaned`、`alive`・`unknown` なら `unconfirmed`（`stage` は `unreachable`）で記録が残る | 一覧の取得が打ち切られた・終了コードが 0 でない（出力が名乗りだけでも）・`kill_marked` がほかのエラーで失敗したときは `unconfirmed`（`cleaned` にしない） |
| 完了の記録の `claim` | 今の担当の `claim` の記録だけを反映する | 旧担当が `work_deadline` の後に再開して `unconfirmed` を書いても、新担当の作業中にマーカーは消えない。公開の直前にマーカーの `claim` が変わっていれば、旧担当は記録を書かない | 違う `claim` の記録は反映せずに消す |
| `unconfirmed` の反映と再試行 | 回復でも通常の片付けでも、マーカーがソケット・tmux の実行ファイル・印・一時の名前を持つ片付け未確認の記録に移り、`ndf relay ls` の `orphans` に出る。記録を足した `drain` が `ensure_sweeper` で片付けのプロセスを起動する（`Context.spawn_sweeper` は偽物に差し替え、子のプロセスは起動しない）。`sweep` を偽の時計と偽の `wait_wake` で呼ぶと、後の依頼が無くても印で止め、`stopped`・`absent` で記録が消え、記録が無くなると終わる。`_retry_orphan` は、記録にセッションの ID があっても `list-sessions` を先に打つ | 偽の `spawn_sweeper` が渡された記述子を `os.dup` で持ち続ける（子が排他を受け継いだが、まだ動き始めていない状態）間に、別の `drain` が 2 回 `ensure_sweeper` を呼んでも、`spawn_sweeper` は 1 回しか呼ばれず、2 回目以降は起こす合図だけを送る。`spawn_sweeper` が例外を投げると排他が外れ、次の `ensure_sweeper` が起動する。`sweep` は、最初に登録簿を読むより前にパイプを開き、`wait_wake` の間も同じ記述子を持ち続ける。手順 4 で `hub.lock` を放してから `wait_wake` に入るまでの間に `drain` が記録を足すか前倒しして合図を書くと、`wait_wake` はすぐ返り、古い予定時刻まで眠らない（偽の `wait_wake` は、溜まったバイトがあればすぐ返す）。`sweep` は 1 回に 1 件だけ再試行し、選べる時刻の前の記録を選ばない。担当があり `work_deadline` が先の記録だけが残るとき、`wait_wake` に渡す起きる時刻は `work_deadline` で、その前に `hub.lock` を取り直さない。合図が無い間は、選べる時刻のうち最も早い時刻まで `hub.lock` を取らない。`stage` が `silent` の記録は、`tries` が 8 を超えても、1 時間ごとに選ぶ。`failed` を 3 回続けて反映した記録は保留になり、24 時間後まで選ばれない。保留の後に 7 回続けて `failed` なら、もう選ばれない。保留の記録だけが残る間も `sweep` は終わらず、`check_at` ごとに `runner` を呼ばずにソケットとサーバーのプロセスを読む。ソケットのファイルが無くてもサーバーのプロセスが生きていれば記録は残り、ソケットが現れると印で再試行する。サーバーのプロセスが終われば記録が消え、記録が無くなると `sweep` は終わる。完了の記録の `socket_id` と `server` が、片付けのプロセスと `drain` のどちらが反映しても片付け未確認の記録に写る。ソケットの識別が記録と違えば、保留が解けて `retry_at` が今になり `fails` が 0 に戻る。同じソケットのパスで起動が成功したときも、識別が違えば同じく保留が解け、同じなら保留のままである。保留の記録の 24 時間後の再試行が `silent` なら保留が解け、`failed` なら保留が 24 時間続く。`retry_at` が null の記録が先頭にあっても、ほかの記録が選ばれ、眠る時刻は `check_at` と候補の時刻の最も早いほうになる。同じサーバーで別のレーンの起動か停止が成功しても、`failed` の保留の記録の `retry_at` と `fails` は変わらない。同じパスの別のサーバーの一覧（PID が違う）に印が無くても `cleaned` にせず、記録の `server` も置き換えない。偽の `process_state` が `unknown` を返すと記録は残る。`server` が null でソケットの無い記録は、ソケットが無いと最初に確かめた時刻から 24 時間で休止になり、消えない。休止の記録は、ソケットが現れると `drain` で休止が解けて再試行される。ソケットが 23 時間あった後に消えた記録は、消えた時刻から数える。`server` を書かない完了の記録を反映しても、記録の `server` は残る。`sweep` が記録が無いと判断して `sweep.lock` を放した後に `drain` が記録を足すと、`ensure_sweeper` が新しい片付けのプロセスを起動する。同じソケットのパスで起動が成功すると、`stage` が `silent` で `nudged` が偽の記録だけ、`retry_at` が今と `tried_at` + 60 秒の遅いほうになり、合図が送られる。続けて起動が成功しても、同じ記録はもう前倒しされない。`stage` が `failed` の記録（一覧の取得のエラーと停止のエラー）の `retry_at` は変わらない。一覧の取得がタイムアウトすると `silent`、エラーの終了コードなら `failed`、`kill_marked` のエラーなら `failed` になる。`drain` は記録があっても tmux を打たない。片付けのプロセスが `unconfirmed` の完了の記録を書いた後、反映の前に止まると、次の `drain` が反映する。マーカーの無い完了の記録は、`claim` の一致する片付け未確認の記録へ反映してから消える。`unconfirmed` の反映を保存した後、完了の記録を消す前に中断すると、次に反映する者はその記録を反映せずに消し、`tries` は 1 回だけ増えている。マーカーから移した記録へ、マーカーの完了の記録が反映されない。名前の付け替えに失敗した一時の名前のセッションも、印で止まる | レーンの行の `tmux_socket` を書き換えない。片付け未確認の記録があるレーンで、同じ名前で起動し直したレーンを `ndf relay stop <名前>` で止めると、記録は残り、`tries` と `retry_at` は変わらない。記録の印のセッションは止めない。片付けのプロセスは専用のログのファイルを作らず、診断は `hub-log.jsonl` に書く |
| `classify_listing`・`classify_kill`（両経路で共通） | 通常の片付けでも回復でも、同じサーバーの終了コード 0 の空の一覧は `absent` | 同じサーバーの `kill_marked` の `can't find session` は `absent`。`no server running` は、偽の `Procs.state` が `ended` のときだけ `absent` で、`alive`・`unknown` では `unconfirmed`（`stage` は `unreachable`）で記録が残る | 通常の片付けで、出力が空で終了コードが 0 でない一覧は `unconfirmed` で、対象なしと扱わない。一覧と停止の間にソケットが別のサーバーへ替わった場合（2 回目の名乗りが違う）は、`can't find session` でも `unconfirmed` |
| `_start_verdict` | `up` のときだけ成功 | 錠を持つが `up` も `stopped` も無いときは失敗 | `stopped` があれば、その理由で失敗 |
| `_settle_cleanups`（段階の表） | 段階の表の各行のとおりに扱い、`_triage` はどの段階のマーカーでも同じレーンのリクエストを残す。`work_deadline` を過ぎた `recover` のマーカーは、旧担当が生きているか生死が `unknown` なら `cleanup` へ書き換えて引き継ぎ、新しい担当は `started` を書かない。旧担当が `ended` なら `recover` のまま引き継ぐ | 担当が生きていても `work_deadline` を過ぎれば引き継ぐ。担当が別のリクエストを待って生き続け、`started` の記録を書いた後に排他を取れなかった場合も、次の `drain` が記録を反映する | `work_deadline` の前で担当が生きていれば引き継がない |
| `_settle_cleanups`（完了の手順） | `launch`・`recover`・`cleanup` のどの段階でも、完了の記録があれば、反映 → マーカーの削除 → 記録の削除の順に進み、ファイルが残らない。記録は、担当が生きている場合も終わった場合も、引き継ぎより先に処理する | 手順 2 の後で中断した残りの記録を、次の `drain` が消す | 依頼元が終わっていれば結果のファイルを作らず、診断を `hub-log.jsonl` に書く |
| `_run_cleanup` | `Tmux.discard` に `work_deadline` が渡る。`stopped`・`absent` は `cleaned`、`unconfirmed` は `unconfirmed` の記録になる | 一覧の取得で期限をほぼ使い切ったとき、停止の呼び出しのタイムアウトは残りの時間になり、合計が `Tmux.timeout` 1 回分を超えない | 無し |
| 受け渡しのソケットの片付け | 依頼元が終わった起動の回復と片付けで、マーカーのパスのソケットのファイルが消える。成功の回復でも消える | 既に無ければ何もしない | ソケットでないファイル・所有者の違うファイル・規則に当たらないディレクトリの下のファイルは消さない |
| `spawn`・`restart` | 置き換えと再起動で、ソケットを作ってから動いているレーンを止める。成功した行に `tmux_socket` と、依頼したプロセスで解決した `tmux_exe` がある。再起動で止める tmux の呼び出しは、行の古い `tmux_exe` を使う | 無し | 待ち受けを作れない・依頼したプロセスで tmux の実行ファイルを解決できなければ、動いているレーンを止めずに `precondition` |
| `_spawn_admitted`・`restart`（本数の上限） | 上限まで残り 1 枠のとき、レーン `a` の起動中のマーカーを保存して排他を放した後（`ctx.unlocked` の偽物の中）に、別のプロセスが依頼した別の名前 `b` の起動を判定すると、上限で断る。同じ状態で、止まっている登録済みのレーン `c` の再起動を判定しても、上限で断る | 予約済みの名前が動いているラッパーか `held` と同じ名前なら 1 本と数える。置き換えでは対象の名前を予約済みでも数えない。`a` のマーカーが消えた後（成功して動いているラッパーになった・失敗の片付けを終えた）は、動いているラッパーの数だけで判定する | 無し |
| `drain`（排他） | 起動中のマーカーを保存してから排他を放し、受け渡しと起動の確認を排他の外で行う。失敗したら、排他を取り直してマーカーを片付け中へ書き換えてから排他を放し、排他の外で片付け、次の `drain` でマーカーを消す | 排他を持つ時間が (a)・(b) の和を超えない | 受け渡しと起動の確認の間（受け取り側が期限 D まで応答しない場合を含む）と片付けの間に、別のレーンのリクエストが進む。マーカーを書いたプロセスが終われば、次のプロセスが引き継ぐ |
| `lane_server`・`stop` | 所属先の分かる行は、所属先を決めるのに tmux を打たず（上の判定表の 1 行目）、`Tmux.stop_marked` を 1 回だけ打ち（`list-sessions` は打たない）、行の `tmux_mark` と同じ印を持つセッションだけを止める。同じパスに作り直した別のサーバーに同じ名前のセッションがあっても止めない。このとき「動いていない」とするのは、記録したサーバー（行の `tmux_server`）が終わったと確かめた場合だけである。記録したサーバーが生きている場合と、生死を確かめられない場合は `precondition` を返す。停止シグナルのファイルは、`stop_marked` が `stopped` を返した後にだけ、行の `tmux_mark` を宛先にした通知（`stop.mark-<印>`）として置く。`absent`・`foreign`・`unconfirmed` ではシグナルのファイルを置かず、偽のラッパーは止まらない。印が違う通知では、同じ名前で別に起動したラッパーが止まらず、その通知を消す。宛先の違う通知が後から届いた後でも、利用者が `touch` した `stop` ではそのラッパーが止まる。旧バージョンの行と登録簿に無くロックがあるレーンは、`Tmux.stop_pinned` で止め、確かめた後に同じ名前で作り直したセッションと、名乗りの PID が違うサーバーのセッションは止めずに `precondition` を返す。所属先を調べる呼び出しの引数に `set-option` が無く、偽の tmux が受けたどのコマンドも候補のセッションの設定を変えない。`stop_pinned` が `stopped` を返した後にだけ、`stop.holder-<PID>-<起動時刻>` の通知が置かれ、同じ名前で別に起動した後継（PID か起動時刻が違う）はそのシグナルで止まらない。`ndf-name-mismatch`（照合の失敗）・`can't find pane`・`unconfirmed` ではシグナルのファイルが置かれない。tmux の外のラッパー（`Outside`）では、`stop.holder-<PID>-<起動時刻>` の通知だけを置く。宛先の `wrapper.json` に `stop_notice: true` が無いとき（旧版のラッパーと確かめたとき）だけ、中身の空の `stop` も置く。`wrapper.json` の `pid` がロックを持つプロセスと一致しなければ、何も置かずに `precondition` を返す。`wrapper.json` の `version` が同じ値でも、`stop_notice` の有無で置くファイルが変わる | ロックの無い未登録のレーンが両方の候補で `absent` なら None。片方にだけ同じ名前のセッションがあるか、片方が `unconfirmed` なら `precondition` で、何も止めない。旧バージョンの行で、同じ名前のセッションがあっても旧ラッパーがそのペインの中に無ければ `precondition` | 上の判定表の `precondition` の行で、何も止めず、停止シグナルのファイルも置かない |
| `lane_server`（ロックを持つプロセス） | 偽の `/proc/locks` でロックを持つプロセスがペインの中にあれば、そのサーバー。同じ名前のセッションが両方にあっても、その側だけを止める | 同じ起動引数のラッパーが 2 つあり、ロックを取れなかった方だけが別のサーバーのペインにいるとき、ロックを持つ側に決まる | ロックを持つプロセスを特定できないときは `precondition` で、停止シグナルのファイルも置かない |
| `procinfo.lock_holder` | `wrapper.json` の `pid` が生きていて起動引数が一致し、ロックが取られていれば、その PID と `wrapper.json` の `stop_notice` を `Holder` で返す。`stop_notice` の無いファイルでは偽になる。Linux では `/proc/locks` の行とも一致する | macOS（`/proc/locks` が無い）でも、`wrapper.json` の PID で決まる。別のファイルのロックの行は数えない | PID が終わっている・起動引数が違う・ロックが取られていない・Linux で `/proc/locks` の PID と違うときは None |
| `listing` | 行ごとに `attach` があり、所属先のソケットと行の `tmux_exe` を指す。一覧を取るプロセスの `PATH` と作業ディレクトリを変えても、`tmux_exe` のある行のコマンドは変わらない | 所属先が分からない行は None。行の `tmux_socket` のディレクトリが無い行と、`socket_dir` が `TmuxDirError` を上げる行（ほかの利用者の権限がある・権限が `0770` と `0730` でグループが書き込みと検索の両方をできるなど）は None。`0750`（グループは読み取りと検索だけ）・`0720`（グループは書き込みだけで、検索できないので中身を消せない）・`0700` の行はコマンドを返す。`tmux_socket` の無い旧版の登録行は、ロックを持つラッパーがペインにいるサーバーのセッションへ、サーバーの PID・セッションの ID・ペインを照合して接続するコマンドになり、別の `TMUX_TMPDIR` のサーバーに同じ名前のセッションがあっても、そちらは指さない。旧版の行が無い一覧では tmux を打たない。None の行の `attach_reason` は、所属先が分からない行で `unknown_server`、旧版の行で対応を確かめられない行で `legacy_row`、登録簿に行が無い行で `unregistered`、ディレクトリが無い行と `socket_dir` が断った行で `unsafe_socket` | 無し |
| `spawn_env` | リクエスト元の `REDMINE_API_KEY` が同じ値で入る | 無し | 無し |

## 登録簿と一覧（`domains/relay/registry.py`・`domains/relay/cli.py`）

満たす決定: 決定 2、受け入れ条件 14

分け方の理由: 登録簿の行のキーの名前（`tmux_socket`・`tmux_exe`・`tmux_mark`・`tmux_server`・`pending`・`orphans`）は、`registry.py` だけが持つ。`hub.py` と `cli.py` は、キーの名前を書かずに、この関数を通して読み書きする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `mark_cleanup` | `domains/relay/registry.py` | 新設 | `mark_cleanup(entries: dict[str, dict[str, Any]], name: str, mark: Mapping[str, Any]) -> dict[str, dict[str, Any]]` | レーンの行にマーカー（`pending`。`mark` の `phase` が `launch`・`recover`・`cleanup` のどれかを表す）を書く。行が無ければ、マーカーだけの行を作る |
| `clear_cleanup` | 同上 | 新設 | `clear_cleanup(entries: dict[str, dict[str, Any]], name: str) -> dict[str, dict[str, Any]]` | マーカーを消す。マーカーだけの行は、行ごと消す |
| `cleanups` | 同上 | 新設 | `cleanups(entries: Mapping[str, Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]` | マーカーを持つレーンの名前とマーカー |
| `lane_row` | 同上 | 新設 | `lane_row(entries: Mapping[str, Mapping[str, Any]], name: str) -> Optional[Mapping[str, Any]]` | 登録されたレーンの行を返す。行が無いか、`pending` と `orphans` だけの行なら None（上の「片付け未確認の記録」の段落） |
| `add_orphan`・`drop_orphan` | 同上 | 新設 | `add_orphan(entries: dict[str, dict[str, Any]], name: str, record: Mapping[str, Any]) -> dict[str, dict[str, Any]]`・`drop_orphan(entries: dict[str, dict[str, Any]], name: str, request: str) -> dict[str, dict[str, Any]]` | 片付け未確認の記録を行の `orphans` に足す・消す。記録だけの行は、最後の記録を消すと行ごと消す |
| `orphans` | 同上 | 新設 | `orphans(entries: Mapping[str, Mapping[str, Any]]) -> list[tuple[str, Mapping[str, Any]]]` | 片付け未確認の記録を、レーンの名前と組にして古い順に返す |
| `_stop_one` | `domains/relay/cli.py` | 変更 | 変えない | 停止シグナルのファイルを置かず、`ctx.tmux.has(name)` も打たずに、停止を `hub.submit` でリクエストするだけにする。所属先の確かめと停止シグナルのファイルの作成は、受付箱の順で処理が来たときに `hub.stop` が行う |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_stop_one` | 所属先が決まらない | `hub.stop` の中で `lane_server` が `Outcome` を返した | `hub.submit` の結果 | 呼び出し元へ返す | その `Outcome` の文と `precondition` | 停止シグナルのファイルは置かれていない。ラッパーは止まらず、利用者に見える結果と一致する |
| `mark_cleanup`・`clear_cleanup`・`cleanups` | 無し（辞書の操作だけで、読み書きは呼び出し元の `read_registry`・`save_registry`） | — | — | — | — | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `mark_cleanup`・`clear_cleanup` | 行のある名前ではマーカーだけを足して消す | 行の無い名前では、消した後に行が残らない | 無し |
| `lane_row` | 起動の内容を持つ行を返す | `orphans` だけの行・`pending` だけの行・両方だけの行は None。その名前で `listing` は `registered: false` と `orphans` を載せ、`restart` は「登録簿に無い」で断り、`lane_server` は登録簿の行が無い場合の判定に進む | 無し |
| `_stop_one` | 停止シグナルのファイルを置かずに停止をリクエストする | 無し | 所属先が決まらなければ `precondition` を返し、停止シグナルのファイルが無い |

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
| `restart_drop_rule` | `progress/plan/keep.py` | 新設 | `restart_drop_rule() -> tuple[frozenset[str], frozenset[str]]` | 起動し直しで呼び出し元から外す変数を、常に外す集合と、条件つきで外す集合（`aws-key`）の組で返す。条件つきの集合は、呼び出し元の環境か、計画を始めた時に保存した環境（`start.json` の `env`。従量課金の接続の設定を含む）のどちらかが AWS を提供元に選んでいるときだけ外す。どちらも AWS を選んでいなければ外さない。AWS のアクセスキーは、アプリを利用者へ届ける操作などにも使うためである（今の `restart_env` と同じ条件）。`restart_env` と `withheld_rows` は、この関数が返す組と同じ条件で外すかを決める |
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
| `restart_env` | 呼び出し元の `REDMINE_API_KEY` が同じ値で残る（受け入れ条件 4）。外す集合が `restart_drop_rule` と一致する | 呼び出し元だけが AWS を選んだとき・保存した環境だけが AWS を選んだとき・両方が選んだときは `aws-key` の変数が呼び出し元から外れ、どちらも選ばないときは呼び出し元の値が残る | 認証の秘密があった計画は起動し直さない（受け入れ条件 10。今のテストのまま） |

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
| `withheld_rows` | 起動し直しの `aws-key` の行の理由に、`restart_drop_rule` と同じ条件（呼び出し元か保存した環境が AWS を選んでいるとき）を書く。決定 4 の表の 6 つの起動の形で、関数を通して消えた変数と値の一部が消えた変数の集合が、生成した一覧の当たる行の変数の集合と等しい。どの行にも理由がある | NDF が値を入れ替える変数（決定 3 の表の後の 3 種類）は比べる対象から除く | 止め方の値を足して生成を直さないと `CheckError` |
| `page_env` | 生成した `env.md` がコミットした文書と一致する | 無し | 表を直して文書を作り直さないと落ちる |

## 手順書（`issue-trackers.md`・`relay.md`・`relay-background.md`）

満たす決定: 決定 1・2

分け方の理由: 手順書は関数を持たないので、直す中身だけを書く。設計書の構成要素の表の行に対応する。

| ファイル | 直す中身 | 決定 |
| --- | --- | --- |
| `skills/development-workflow/references/issue-trackers.md` | 「ラッパーを通さずに会話を始める」と「次のプロセスは API キーを持たない」を、「キーを入れたシェルから始めれば、ラッパーの会話・レーン・作業を任せた AI でもチケットを読み書きできる」に書き直す。キーがあっても、書き込んでよいのは共通原則 C8（GitHub Issues と `issues.primary` で設定した課題管理を除く外部の課題管理への書き込みは、人の承認が要る）を満たすときだけだと書く | 1 |
| `skills/development-workflow/references/relay.md`・`relay-background.md` | 接続と承認待ちの案内を、`ndf relay ls` で一覧を取り、その行の `attach` にコマンドがあれば実行する形に書き直す。`attach` が `null` なら、NDF は接続先を照合できないか、ソケットの安全を確かめられていない。どれに当たるかは、同じ行の `attach_reason`（`unknown_server`・`legacy_row`・`unregistered`・`unsafe_socket`）で分かる。`legacy_row` は、旧版が起動したレーンで、一覧を取ったシェルからロックを持つラッパーとペインの対応を確かめられなかった場合である。多くは、レーンを起動した時と `TMUX_TMPDIR` が違うシェルで一覧を取ったときに起きる。この場合は再起動も同じ理由で断られる（`precondition`）ので、まず起動した時と同じ `TMUX_TMPDIR` のシェルから `ndf relay ls` を取り直し、コマンドが載ればそれを打つ、と案内する。`unknown_server` は、この版で起動したが、起動したサーバーかセッションを記録できなかったレーンである。この場合は、`ndf relay restart <名前>` で再起動し、所属先を記録できれば、次の一覧に接続のコマンドが載る、と案内する。`unregistered` は、登録簿に行が無いラッパー（NDF が起動していないもの）か、起動に失敗して片付けの記録だけが残った行で、`restart` は登録簿に行が無いと断るので案内しない。ラッパーを自分で起動した場合はその端末から操作し、片付けの記録だけの行は `orphans` が消えるのを待つ、と案内する。`unsafe_socket` は、記録したソケットのディレクトリの権限や所有者が安全でないか、ディレクトリが無い場合で、シェルを替えても解決しないので、接続せずに、そのディレクトリの権限と所有者を確かめるよう案内する。自分で `tmux attach` を打つと端末の環境がサーバーへ送られることも書く | 2 |
