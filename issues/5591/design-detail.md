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
    ├── domains/relay/{hub,tmux,registry,cli,session_env,procinfo}.py
    ├── domains/relay/env_handoff.py *
    ├── domains/release/{ndf_settings,trusted_steps,assemble,acceptance_record}.py
    ├── domains/records/{issues_entry,close_release}.py
    ├── domains/tickets/read.py
    └── progress/plan/keep.py
```

依存の向き: `hub` → `env_handoff`・`tmux`・`registry`・`session_env` の一方向である。`tmux` は、ディレクトリの安全の確かめ（`safe_dir`）だけを `env_handoff` から読み、`env_handoff` は `tmux` を読まない。`env_handoff` は `bin/env_receive.py` をファイルのパスから読み込み、受け渡しの形（ヘッダーの長さ・応答のバイト）と、フレームの読み書き（`write_frame`・`read_frame`）・ディレクトリの安全の確かめ（`safe_dir`）だけを使う。`env_receive.py` は `ndf` のパッケージを読まない。`checks/spec_render.py` は `session_env` と `keep` の定数と関数を読む（`checks` は層の外にあり、今も `domains.settings` を読んでいる）。循環は無い。

分け方の理由: 受け取りの側は tmux のペインで `python -I` で動き、NDF の仮想環境も `ndf` のパッケージも読めない（決定 2）。そのため、受け渡しの形と、フレームの読み書き・ディレクトリの確かめ方は `env_receive.py` だけが持ち、送る側の `env_handoff` はそのファイルを読み込んで同じ定数と関数を使う。こうすると、受け渡しの形を 2 か所に書かずに済む（Value 8）。tmux を打つ処理は `tmux.py` だけに置き、ソケットの受け渡しは `env_handoff.py` に分ける。tmux のテストと受け渡しのテストを、互いの偽の部品なしで書けるようにするためである。起動の順序（ソケットを作る → レーンを止める → tmux を打つ → 受け渡す → 確かめる → 片付ける）と排他は、今も起動を組み立てている `hub.py` に置く。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/bin/env_receive.py` | 新設 | ペインで最初に動き、ソケットから受け取った環境で `bin/ndf` を exec する | 標準ライブラリ | モジュール | `main`・`parse_args`・`receive`・`pane_env`・`safe_dir`・`write_frame`・`read_frame`（新設） |
| `plugins/ndf/src/ndf/domains/relay/env_handoff.py` | 新設 | ソケットを置くディレクトリを決め、待ち受けを作り、環境を 1 回だけ渡す | `bin/env_receive.py`（ファイル） | `Listener`・モジュール | `handoff_dir`・`open_listener`・`Listener.close`・`deliver`・`receiver_path`・`pane_command`（新設） |
| `plugins/ndf/src/ndf/domains/relay/tmux.py` | 変更 | 所属先のソケットの絶対パスと最小の環境で tmux を打つ | `ndf.testing.slots`・`ndf.contracts.facts`・`env_handoff`（`safe_dir` だけ） | `Tmux`・`Started`・モジュール | `socket_path`・`socket_dir`・`minimal_env`・`attach_command`・`Tmux.on`・`Tmux.kill_marked`・`Tmux.discard`・`classify_listing`・`classify_kill`（新設）、`Tmux.__init__`・`Tmux._run`・`Tmux.start`・`Tmux.has`（変更）、`new_session_args`（削除） |
| `plugins/ndf/src/ndf/domains/relay/hub.py` | 変更 | リクエストしたプロセスのリクエストだけを処理し、ソケットで環境を渡してレーンを起動する | `env_handoff`・`tmux`・`registry`・`session_env`・`account_registry` | `Context`・`Outcome`・モジュール | `lane_server`・`_owner_of`・`_triage`・`_settle_cleanups`・`_run_cleanup`・`_recover_launch`・`_retry_orphan`・`_start_verdict`（新設）、`submit`・`drain`・`spawn`・`restart`・`stop`・`_launch`・`_confirm`・`spawn_env`・`listing`（変更） |
| `plugins/ndf/src/ndf/domains/relay/procinfo.py` | 変更 | レーンのロックを実際に持つプロセスを特定する | `registry`（`wrapper.json` を読む）・`identity` | モジュール | `lock_holder`（新設） |
| `plugins/ndf/src/ndf/domains/relay/registry.py` | 変更 | 登録簿の行の所属先と、起動中・片付け中のマーカーのキーを持つ | — | モジュール | `mark_cleanup`・`clear_cleanup`・`cleanups`・`add_orphan`・`drop_orphan`・`orphans`（新設） |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | 変更 | `ndf relay stop` の個別の停止で、所属先のサーバーを引いてからリクエストする | `hub` | モジュール | `_stop_one`（変更）、`hub_context`（呼ぶ引数を 1 つ足すだけ） |
| `plugins/ndf/src/ndf/domains/relay/session_env.py` | 変更 | Redmine のキーを外す行を消し、止める変数の一部を定数にする | `facts`・`account_registry` | モジュール | `child_env`・`metered_env`・`tool_env`・`with_launched_ndf`（変更）。定数 `PARTIAL_DROPS`・`SHARED_MARKS`・`RELAY_PIN`（新設） |
| `plugins/ndf/src/ndf/__main__.py` | 変更 | 起動の直後にキーを環境から取り除く呼び出しを消す | — | モジュール | 最上位の文だけ |
| `plugins/ndf/src/ndf/adapters/redmine.py` | 変更 | キーを使う時に環境から読む | `run_log` を読まなくなる | モジュール | `held_key`・`no_key_reason`（変更）、`take_key`・`keyed_start_hint`（削除） |
| `plugins/ndf/src/ndf/adapters/run_log.py` | 変更 | 伏せる値を環境と表と値の形だけから作る | — | モジュール | `secret_values`（変更）、`add_secret`（削除） |
| `plugins/ndf/src/ndf/domains/release/acceptance_record.py`・`domains/records/issues_entry.py`・`domains/records/close_release.py`・`domains/tickets/read.py` | 変更 | 停止理由の文から、ラッパーの会話向けの案内を外す | `redmine` | モジュール | 停止理由を組む関数（`keyed_start_hint` を呼ぶ 4 か所。シグネチャは変えない） |
| `plugins/ndf/src/ndf/domains/release/ndf_settings.py` | 変更 | リリースの手順へ渡す環境を、列 `test_command` が真の変数と本番ブランチの `env_pass` に絞り、出力を捨てて失敗の文を固定の形にする | `testing.slots`・`git` | モジュール | `env_pass`（新設）、`step_env`・`run_step`（変更） |
| `plugins/ndf/src/ndf/domains/release/trusted_steps.py`・`domains/release/assemble.py`・`adapters/git.py` | 変更 | 本番ブランチの固定した SHA から `env_pass` を 1 回読み、手順まで引数で渡す。`base` の本番の SHA を開始時に固定する | `ndf_settings` | `Trusted`・モジュール | `steps_passed`・`Git.rev_parse_all`（新設）、`run_steps`・`_write`・`_build`・`_span`・`_pulled_steps`（変更）、`Trusted`（フィールドを足す） |
| `plugins/ndf/contracts/schemas/ndf-settings/release.schema.json`・`skills/release/schemas/release.schema.json`・`contracts/domains/ndf-files.json` | 変更 | リリースの設定にキー `env_pass`（名前の配列。`*` を許さない）を足す | — | スキーマ・表 | — |
| `plugins/ndf/src/ndf/progress/plan/keep.py` | 変更 | 起動し直しで外す変数の規則を 1 つの関数にまとめる | `facts`・`provider_flag` | モジュール | `restart_drop_rule`（新設）、`restart_env`（変更） |
| `plugins/ndf/src/ndf/checks/spec_render.py` | 変更 | `env.md` に「子へ渡さない変数」のセクションと、伏せる範囲の説明を足す | `session_env`・`keep`・`provider_flag` | モジュール | `withheld_rows`（新設）、`page_env`（変更） |
| `plugins/ndf/contracts/domains/env.json` | 変更 | 列 `tmux_arg` を消し、列 `child` の説明に止めてよい 2 つの理由を書く | — | 表 | — |
| `plugins/ndf/docs/contracts/env.md`・`docs/contracts/ndf-settings.md` | 変更 | `ndf check --write-spec` で作り直す | — | 生成物 | — |
| `plugins/ndf/skills/development-workflow/references/issue-trackers.md`・`relay.md`・`relay-background.md`・`skills/release/references/release-steps.md` | 変更 | キーを持つ会話の始め方・接続の案内・リリースの手順に資格情報が渡らないことと資格情報を使う処理の置き場所を書き直す | — | 手順書 | — |

## 環境の受け取り（`bin/env_receive.py`）

満たす決定: 決定 2、受け入れ条件 2・5・14

分け方の理由: 決定 2 のとおり、ペインで最初に動くプログラムは `bin/ndf` より前に動く必要がある。そのため、標準ライブラリだけで書く。引数の読み取り（`parse_args`）・受け取り（`receive`）・exec に渡す環境の組み立て（`pane_env`）を分けるのは、exec と本物のソケットを使わずに、それぞれをテストできるようにするためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `main` | `bin/env_receive.py` | 新設 | `main(argv: list[str], execve=os.execve, now=time.time) -> int` | 引数を読み、環境を受け取れたときだけ `execve` を呼ぶ。受け取れなければ理由を標準エラーへ出して終わる |
| `parse_args` | `bin/env_receive.py` | 新設 | `parse_args(argv: list[str]) -> Args` | `<ソケット> <期限の時刻> -- <コマンド…>` を読み、コマンドの `--name` の次の値をレーンの名前にする |
| `receive` | `bin/env_receive.py` | 新設 | `receive(args: Args, now: Callable[[], float], connect: Callable[[], socket.socket]) -> dict[str, str]` | ソケットを置いたディレクトリとソケットのファイルが自分の権限に属することを確かめてから接続し、名前のフレームを送り、環境のフレームを受け取り、受け取り済みの応答を返し、起動の許可を待つ |
| `safe_dir` | `bin/env_receive.py` | 新設 | `safe_dir(path: Path, uid: int, use: Literal["handoff", "tmux"] = "handoff") -> Optional[str]` | `path` が絶対パスで、祖先も含めて別の利用者が差し替えられないディレクトリかを確かめる（下の規則）。最後のディレクトリの権限の条件は `use` で選ぶ。安全なら None、そうでなければ理由 |
| `write_frame` | `bin/env_receive.py` | 新設 | `write_frame(sock: socket.socket, body: bytes, deadline: float, now: Callable[[], float]) -> None` | 長さのヘッダーと本体を、全部送り終えるまで送る |
| `read_frame` | `bin/env_receive.py` | 新設 | `read_frame(sock: socket.socket, limit: int, deadline: float, now: Callable[[], float]) -> bytes` | 長さのヘッダーを読み、`limit` 以下なら、宣言した長さを全部受け取るまで読む |
| `pane_env` | `bin/env_receive.py` | 新設 | `pane_env(received: Mapping[str, str], own: Mapping[str, str]) -> dict[str, str]` | 受け取った環境に、tmux がペインに入れる 6 つの変数（`TMUX_VARS`）を `own` から足す |

`Args` は `NamedTuple(socket: str, deadline: float, command: list[str], name: str)` とする。`HandoffBroken` は、フレームを読み書きできないことを表す `env_receive.py` の例外である。

- `main`
  - 事前条件: 引数は `env_handoff.pane_command` が組んだ形である
  - 事後条件: 起動の許可を受け取ったときだけ、`pane_env` の環境で `command[0]` が exec される。それ以外では exec されない
  - 副作用: Unix ソケットへの接続、標準エラーへの出力、`os.execve`
- `receive`
  - 事前条件: `args.deadline` は UNIX 時刻である
  - 事後条件: 返した辞書は、名前と値がどちらも文字列の組だけからなる。接続の前に、`safe_dir(<ソケットのディレクトリ>, os.getuid())` が None で、ソケットのファイルを `lstat` で読んだ結果がソケットの種類で所有者が自分であることを確かめている。どちらかに当たらなければ接続しない
  - 副作用: ソケットの読み書き。操作ごとに、期限までの残りの時間をタイムアウトにする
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
| `parse_args` | 引数の形が違う | `--` が無い・期限が数でない・`--name` が無い | `parse_args` | 止める | 標準エラーに「env_receive: 引数の形が違う」、終了コード 2 | 無し。リクエストした側が期限切れで片付ける |
| `receive` | 接続先を信頼できない | ソケットのディレクトリかその祖先が `safe_dir` の規則に当たらない・ソケットのファイルがソケットでないか所有者が違う | 接続の前の `safe_dir` と `lstat` | 止める（中止）。接続しない | 標準エラーに理由、終了コード 1。値は出さない | 無し。再実行しない（ペインごと終わる） |
| `receive` | 接続できない | ソケットが消えた・権限が違う | `connect` | 止める（中止） | 標準エラーに理由、終了コード 1。値は出さない | 無し。再実行しない（ペインごと終わる） |
| `receive` | 期限 D（決定 2 の「待つ期限」の起動の期限）を過ぎた | 送る側が遅い・止まった | 各操作の前の残り時間の計算と `socket.timeout` | 止める（中止） | 同上 | 同上 |
| `receive` | 許可の前に切断された | 送る側が名前の不一致・期限切れで閉じた。ヘッダーか本体の途中で切れた場合も含む | `read_frame` の長さ 0 の読み取り | 止める（中止） | 同上 | 同上 |
| `receive` | 受け取った内容が環境の形でない | 長さが上限 `FRAME_BYTES` を超える・JSON でない・文字列でない値 | 長さの読み取りと JSON の検査 | 止める（中止） | 同上 | 同上 |
| `main` | exec に失敗した | `bin/ndf` が無い・実行できない | `os.execve` の `OSError` | 止める | 標準エラーに理由、終了コード 1 | 無し。リクエストした側の起動の確認（`_confirm`）が失敗として片付ける |

設計書の決定に無い扱い: 受け取った内容の長さの上限 `FRAME_BYTES` をここで決める（下の「内部のデータと定数」）。上限が無いと、壊れた長さを読んだときに、期限まで大きな読み取りを続けるためである。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `HEADER_BYTES` | 定数 | `bin/env_receive.py` | 4（長さを表すビッグエンディアンの符号なし整数） |
| `FRAME_BYTES` | 定数 | `bin/env_receive.py` | 4 MiB（exec に渡せる引数と環境の合計の上限 `ARG_MAX` より大きい値。手元の Linux では `getconf ARG_MAX` が 2,097,152 バイトだった。2026-12-11 に確かめた） |
| `NAME_BYTES_MAX` | 定数 | `bin/env_receive.py` | 1024（名前のフレームの本体の上限。レーンの名前はこれより短い） |
| `ACK` | 定数 | `bin/env_receive.py` | `b"\x06"`（受け取り済み） |
| `GO` | 定数 | `bin/env_receive.py` | `b"\x01"`（起動の許可） |
| `TMUX_VARS` | 定数 | `bin/env_receive.py` | `TERM`・`COLORTERM`・`TERM_PROGRAM`・`TERM_PROGRAM_VERSION`・`TMUX`・`TMUX_PANE` |

受け渡しの形の定数と、`write_frame`・`read_frame`・`safe_dir` は、このファイルだけが持つ。送る側の `env_handoff` は、このファイルを読み込んで同じ定数と関数を使う。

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
| `receive` | 名前を送り、環境を受け取り、`ACK` を返し、`GO` を受けて辞書を返す | 期限ちょうどの時刻（過ぎたとみなして中止する） | 接続の失敗・期限切れ・許可の前の切断・`ACK` を返しただけで `GO` が来ない・長さが `FRAME_BYTES` を超える・文字列でない値、のどれでも中止する。ソケットのディレクトリの祖先がほかの利用者の書き込めるスティッキーでないディレクトリのとき・ソケットのファイルの所有者が違うときは、接続しない。許可の後の切断では辞書を返す |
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
| `pane_command` | 同上 | 新設 | `pane_command(plugin_root: Path, listener: Listener, deadline: float, name: str, args: Sequence[str]) -> list[str]` | `<リクエスト元の Python> -I <受け取り> <ソケット> <期限> -- <プラグイン>/bin/ndf relay run --name <名前> -- <引数…>` を返す |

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
| `socket_dir` | 同上 | 新設 | `socket_dir(socket: Path, uid: int, create: bool) -> Path` | ソケットを置くディレクトリ（`tmux-<uid>`）を確かめる。`create` が真なら無いときに権限 `0700` で作る。`env_handoff.safe_dir(<ディレクトリ>, uid, use="tmux")` で、祖先も含めて確かめる。ソケットのファイルがあれば、ソケットの種類で所有者が `uid` であることも確かめる（下の事後条件） |
| `minimal_env` | 同上 | 新設 | `minimal_env(environ: Mapping[str, str]) -> dict[str, str]` | 環境変数の表で列 `test_command` が真の変数だけの環境 |
| `attach_command` | 同上 | 新設 | `attach_command(socket: Path, name: str) -> str` | 決定 2 の「端末からの接続」の形のコマンドの文字列 |
| `Tmux.__init__` | 同上 | 変更 | `__init__(self, environ: Mapping[str, str], timeout: float, runner: Any = subprocess.run, socket: Optional[Path] = None)` | `socket` を省けば `socket_path(environ, SOCKET)` にする。最小の環境をここで 1 度だけ作って持つ |
| `Tmux.on` | 同上 | 新設 | `on(self, socket: Path) -> Tmux` | 同じ設定で、指定したサーバーを相手にする `Tmux` |
| `Tmux._run` | 同上 | 変更 | `_run(self, args: Sequence[str], timeout: Optional[float] = None) -> Done` | `[exe, "-S", socket, "-f", "/dev/null", *args]` を最小の環境で打つ。タイムアウトは `timeout` と `self.timeout` の短いほう |
| `Tmux.start` | 同上 | 変更 | `start(self, temp: str, mark: str, name: str, cwd: Path, command: Sequence[str], timeout: float) -> Started` | 決定 2 の手順 3 のコマンド列を 1 回で打ち、作ったセッションの ID を読む |
| `Tmux.has` | 同上 | 変更 | `has(self, name: str, timeout: Optional[float] = None) -> bool` | 名前の完全一致でセッションがあるか |
| `classify_listing`・`classify_kill` | 同上 | 新設 | `classify_listing(done: Done, mark: str) -> Literal["found", "absent", "unconfirmed"]`・`classify_kill(done: Done) -> Literal["stopped", "absent", "unconfirmed"]` | 下の「確認した不在と確認の失敗の分け方」の表で、一覧の取得と停止の結果を分ける。残りの時間が無くて打てなかったときは、呼び出し元が `unconfirmed` にする。`Tmux.discard` と `hub._recover_launch`・`hub._retry_orphan` が同じ関数を使う |
| `Tmux.kill_marked` | 同上 | 新設 | `kill_marked(self, session_id: str, mark: str, timeout: Optional[float] = None) -> Done` | ID のセッションが今回の起動の印 `mark` を持つときだけ止める。1 回の tmux の呼び出しで、`if-shell -F -t <ID> '#{==:#{@ndf_start},<印>}' 'kill-session -t <ID>'` を打つ |
| `Tmux.discard` | 同上 | 新設 | `discard(self, started: Started, mark: str, deadline: float, clock: Callable[[], float]) -> Discarded` | 決定 2 の「片付ける対象と順」の 3 つの場合に分けて、この起動のセッションだけを止める。各 tmux の呼び出しのタイムアウトは、`deadline` までの残りの時間と `self.timeout` の短いほうにする。結果は、止めた（`stopped`）・止める対象が無いと確かめた（`absent`）・打ち切られて確かめられない（`unconfirmed`）の 3 つに分ける |
| `new_session_args` | 同上 | 削除 | — | `-e` を使わなくなるため消す |

`Done` には `out: str = ""`（標準出力）と `timed_out: bool = False` を足す。`Discarded` は `NamedTuple(state: Literal["stopped", "absent", "unconfirmed"], detail: str)` とする。`Started` は `NamedTuple(ok: bool, session_id: Optional[str], unknown: bool, detail: str)` とする。`unknown` は、クライアントがタイムアウトして結果が分からないときに真になる。定数 `SOCKET` は `"ndf-lanes-v2"` に替え、`LEGACY_SOCKET = "ndf-lanes"` を足す。

シグネチャを決めた理由: `start` が受け取る `command` は、`env_handoff.pane_command` が組んだリストで、環境を受け取らない。環境を引数から消すと、呼び出し側の誤りで値が tmux の引数やクライアントの環境に入ることが、型の上で起こらなくなる。

- `Tmux._run`
  - 事後条件: tmux のプロセスの環境は `minimal_env` の結果だけで、引数に環境の値は無い
  - 副作用: 外部コマンド（tmux）
- `Tmux.start`
  - 事前条件: 呼び出し元（`hub._launch`）が、`socket_dir(self.socket, os.getuid(), create=True)` を済ませている
  - 副作用: 外部コマンド。サーバーが動いていなければ、最小の環境で `-f /dev/null` のサーバーを起動する
- `socket_dir`
  - 事後条件: 返したディレクトリは、シンボリックリンクでないディレクトリで、所有者が `uid` で、ほかの利用者の権限（`S_IRWXO`）を持たない。祖先も `safe_dir` の規則を満たし、別の利用者が `TMUX_TMPDIR` の祖先を差し替えて `tmux -S` の接続先をすり替えられない。tmux 3.2 は `-L` のときにだけ `tmux-<uid>` を作って同じ確かめをし（[tmux 3.2 のソケットのパスの解決](https://github.com/tmux/tmux/blob/3.2/tmux.c#L456-L478)）、`-S` のときはディレクトリを作らずにソケットを `bind` する（[ソケットの作成](https://github.com/tmux/tmux/blob/3.2/server.c#L94-L123)）。そのため、`-S` を使うこの設計では NDF が同じことをする。`create` が偽で、ディレクトリが無ければ `FileNotFoundError` を上げ、呼び出し元はサーバーが動いていないとみなす
  - 使う所: 起動の前（`create=True`）と、所属先のサーバーへ tmux を打つ前のすべて（`create=False`）。登録簿に保存した `tmux_socket` のパスで停止・再起動・接続のコマンドを作るときも、`lane_server` がこの確かめを通してから `Tmux` を返す。確かめに当たらなければ `precondition` で、何も止めない
  - 副作用: `create` が真ならディレクトリの作成（`os.mkdir(..., 0o700)`。既にあれば作らない）と `os.lstat`

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `socket_dir` | ディレクトリを使えない | シンボリックリンクである・ディレクトリでない・所有者が違う・ほかの利用者の権限がある・祖先を別の利用者が差し替えられる・ソケットのファイルの種類か所有者が違う・作れない | `os.lstat` と `os.mkdir` | 呼び出し元へ返す（`TmuxDirError`） | リレーハブの結果に「tmux のソケットのディレクトリ <パス> を使えない: <理由>」、原因の種類 `precondition` | `hub` は `spawn`・`restart` の待ち受けを作る所で呼ぶので、レーンを止める前に返り、後始末は無い。ディレクトリを直せば再実行できる |
| `Tmux._run` | tmux を起動できない | 実行ファイルが無い | `OSError` | 呼び出し元へ返す（`Done(False, …)`） | 呼び出し元が結果の文に載せる | 無し |
| `Tmux._run` | タイムアウト | サーバーが応答しない | `TimeoutExpired` | 呼び出し元へ返す（`timed_out=True`） | 同上 | 無し |
| `Tmux.start` | 一時の名前が重なった | 既存のセッションと同じ名前 | 終了コードが 0 でなく、標準出力に ID が無い | 呼び出し元へ返す（`Started(False, None, False, …)`） | 「<名前> の tmux のセッションを作れない: <詳細>」、原因の種類 `precondition` | 何も止めない（決定 2 の (1)） |
| `Tmux.start` | 付け替えか後のコマンドが失敗した | レーンの名前のセッションがすでにある | 終了コードが 0 でなく、標準出力に ID がある | 呼び出し元へ返す（`Started(False, <ID>, False, …)`） | 同上 | 呼び出し元が `discard` で、ID のセッションが印を持つときだけ止める（決定 2 の (2)） |
| `Tmux.start` | 結果が分からない | タイムアウト | `timed_out` | 呼び出し元へ返す（`Started(False, None, True, …)`） | 同上 | 呼び出し元が `discard` で起動の印を持つセッションを探して止める（決定 2 の (3)） |
| `Tmux.discard` | 止められない | セッションが既に終わった・tmux が応答しない・片付けの期限を過ぎた | `kill_marked` の結果と、呼び出しの前の残りの時間 | 呼び出し元へ返す。分け方は下の「確認した不在と確認の失敗の分け方」のとおりで、`_recover_launch` と同じ規則である | 呼び出し元が結果の文と `hub-log.jsonl` に載せる | 呼び出し元（`hub._run_cleanup`）は、`unconfirmed` を片付け済み（`cleaned`）と分けて完了の記録に書く。`unconfirmed` は、片付け未確認の記録（`orphans`）に移して後の `drain` で再試行する |

確認した不在と確認の失敗の分け方（`Tmux.discard` と `hub._recover_launch` で共通。`tmux.py` の関数 `classify_listing`・`classify_kill` に置き、両方がこれを呼ぶ）:

| 呼び出し | 結果 | 分類 |
| --- | --- | --- |
| `list-sessions` | 終了コード 0 で、印を持つ行がある | 対象あり（続けて `kill_marked` を打つ） |
| `list-sessions` | 終了コード 0 で印を持つ行が無い・`no server running` で終わった | `absent`（確認した不在） |
| `list-sessions` | タイムアウト・上の 2 つ以外の終了コード（出力が空でも）・残りの時間が無くて打てない | `unconfirmed` |
| `kill_marked` | 終了コード 0 | `stopped` |
| `kill_marked` | `can't find session`・`no server running` で終わった | `absent`（停止の前に消えたと確認した） |
| `kill_marked` | タイムアウト・ほかのエラー・残りの時間が無くて打てない | `unconfirmed` |

設計書の決定に無い扱い: 止めたかを確かめられなかったとき（`unconfirmed`）は、レーンの行のマーカーを消し、代わりに片付け未確認の記録（`orphans`。下の「片付け未確認の記録」）に移す。マーカーを残し続けると、tmux が応答しない間、同じレーンへの後のリクエストがいつまでも処理されないためである。片付け未確認の記録は、ソケットと起動の印と一時の名前を持ち、後の `drain` が印で対象を確かめて自動で片付けを再試行する。起動の許可を送る前の失敗で残ったセッションは、環境の受け取りが期限 D で終わり、tmux の既定（`remain-on-exit` が `off`）でペインとともに終わる。この設計では、許可を送った後の失敗で残ったセッションは、ラッパー（ペインで claude の会話を起動する `ndf relay run`）がロックを持つので、`ndf relay ls` の行に出て、`ndf relay stop` で止められる。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `Tmux.discard` | `session_id` がある | `kill_marked(<ID>, mark)` を 1 回打つ。ID はサーバーごとの値なので、ID だけでは止めない。サーバーが入れ替わって同じ ID が別のセッションに使われていても、印が一致しないので止めない |
| `Tmux.discard` | `session_id` が無く、`unknown` が真 | `list-sessions -F '#{session_id} #{@ndf_start}'` を打ち、`mark` と一致する行の ID で `kill_marked` を打つ。一致が無ければ何も止めない |
| `Tmux.discard` | `session_id` が無く、`unknown` が偽 | 何も打たない |

### 単体テストの観点

テストは `plugins/ndf/tests/domains/relay/test_relay_tmux.py` に置き、偽の `runner` で引数と環境を記録する。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Tmux._run` | どの操作の引数も `-S <絶対パス>` と `-f /dev/null` で始まり、`-L` が無い。クライアントの環境は `minimal_env` の結果だけで、`REDMINE_API_KEY` と表に無い変数が無い（受け入れ条件 2・14） | `timeout` が `self.timeout` より長いときは `self.timeout` | `OSError` とタイムアウトで `Done(False, …)` |
| `Tmux.start` | 1 回の呼び出しで、作成・起動の印付け・付け替え・ステータス行のコマンドを打つ。どのコマンドも対象を明示する。`-e` が無い | 無し | 重なり・付け替えの失敗・タイムアウトを `Started` の 3 つの形に分ける |
| `Tmux.discard` | 上の判定表の 3 行 | 起動の印が一致しない行だけのとき、何も止めない。期限まで 1 回分しか残らないとき、2 回の呼び出しの和が片付けの期限（`Tmux.timeout` 1 回分）を超えない。`list-sessions` の後に残りが 0 なら `kill_marked` を打たない | 名前で `kill-session` を打たない。ID だけの `kill-session` を打たない |
| `classify_listing`・`classify_kill` | 終了コード 0 で印を持つ行がある一覧は `found`、`kill_marked` の終了コード 0 は `stopped` | 終了コード 0 の空の一覧・`no server running`・`can't find session` は `absent` | タイムアウト・出力が空で終了コードが 0 でない一覧・ほかのエラーは `unconfirmed` |
| `Tmux.kill_marked` | 引数が `if-shell -F -t <ID> '#{==:#{@ndf_start},<印>}' 'kill-session -t <ID>'` の 1 回の呼び出しになる | 無し | 無し |
| `socket_dir` | `create` が真で、`tmux-<uid>` が無いときに `0700` で作る。既にある正しいディレクトリはそのまま使う | `create` が偽で無ければ `FileNotFoundError` | シンボリックリンク・ファイル・所有者の違い・ほかの利用者の権限・スティッキーでない誰でも書ける祖先・所有者の違うソケットのファイルで `TmuxDirError` |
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
| `_settle_cleanups` | 同上 | 新設 | `_settle_cleanups(ctx: Context, base: Path, entries: dict[str, dict[str, Any]]) -> list[Leftover]` | 下の段階の表のとおりに、完了の記録のあるマーカーを完了の手順で消し、引き継ぐマーカーの担当を自分に確定して、排他の外で回復か片付けを行う対象として返す。排他の中では tmux を打たない |
| `_recover_launch` | 同上 | 新設 | `_recover_launch(ctx: Context, base: Path, job: Leftover) -> None` | 排他の外で、中断した起動のセッションを一覧で探し、`_start_verdict` で起動を判定する。失敗なら印を持つセッションを止める。成功でも失敗でも、結果（`started`・`cleaned`・`unconfirmed`）を先に完了の記録として公開してから、排他を待たずに取り直して反映を試みる。取れなければ、次の `drain` が記録を反映する |
| `_start_verdict` | 同上 | 新設 | `_start_verdict(name: str, seen: registry.StartSeen, has_session: bool) -> Outcome` | 起動の成否の判定。`_confirm` と `_recover_launch` が同じ関数を使う。ラッパーが判定と停止要求の処理を通った（`seen.up`）ときだけ成功にし、錠を持つだけの状態や、起動を断って書いた `stopped` は失敗にする |
| `_retry_orphan` | 同上 | 新設 | `_retry_orphan(ctx: Context, base: Path, job: Leftover) -> None` | 排他の外で、片付け未確認の記録のソケットと起動の印で `Tmux.discard` を `work_deadline` まで打ち、結果（`cleaned`・`unconfirmed`）を完了の記録に書く。反映は `_run_cleanup` と同じ手順で、`cleaned` なら記録を消し、`unconfirmed` なら記録を残して担当を外す |
| `_run_cleanup` | 同上 | 新設 | `_run_cleanup(ctx: Context, base: Path, job: Leftover) -> None` | 排他の外で、マーカーの `work_deadline`（担当を確定した時刻 + `Tmux.timeout`）を期限として、受け渡しのソケットのファイルを消し、その期限を渡した `Tmux.discard` でこの起動のセッションを止め、結果を完了の記録に書く |
| `spawn` | 同上 | 変更 | 変えない | 置き換えでは、tmux のソケットのディレクトリ（`tmux.socket_dir(..., create=True)`）と受け渡しのソケットを用意してから、動いているレーンを止める。成功した行に `tmux_socket` を書く |
| `restart` | 同上 | 変更 | 変えない | `spawn` と同じく 2 つを用意してから動いているレーンを止める。所属先のサーバーを `lane_server` で引く |
| `_launch` | 同上 | 変更 | `_launch(ctx: Context, name: str, entry: Mapping[str, Any], env: Mapping[str, str], listener: env_handoff.Listener) -> Outcome` | 期限 D・一時の名前・起動の印を決め、tmux を打つ前に、登録簿のレーンの行へ起動中のマーカーを書いて保存する。続けて tmux を打ち、環境を渡し、起動を確かめる。成功したら、`tmux_socket` を書いた行とマーカーの削除を 1 回で保存する。失敗したら、接続とソケットを閉じ、片付ける対象（`Leftover`）を結果に添える |
| `_confirm` | 同上 | 変更 | `_confirm(ctx: Context, name: str, deadline: float) -> Outcome` | 待つ上限を、期限 D までの残りの時間にする。成否の判定は `_start_verdict` に移す |
| `stop` | 同上 | 変更 | 変えない | 受付箱の順で処理が来た時点で、所属先を `lane_server` で引く。所属先のサーバーか tmux の外と確かめた後に、停止シグナルのファイルを置き、tmux の中ならセッションを止める。所属先が決まらなければ、停止シグナルのファイルも置かずに `precondition` を返す。行に片付け未確認の記録があれば、下の「片付け未確認の記録」の箇条のとおり 1 件を `Outcome.leftover` に添え、同じ `drain` が排他の外で印で止める |
| `lane_server` | 同上 | 新設 | `lane_server(ctx: Context, name: str, entry: Optional[Mapping[str, Any]]) -> Union[Tmux, Outside, Outcome, None]` | 決定 2 の「レーンの所属先」の規則で、レーンのあるサーバーを返す。ラッパーが tmux の外で動いていると確かめられれば `Outside`、動いていないと分かれば None |
| `spawn_env` | 同上 | 変更 | 変えない | Redmine のキーに空文字を入れる行を消す |
| `listing` | 同上 | 変更 | 変えない | 各行に `attach`（`tmux.attach_command` の文字列。所属先が分からない行は None）と、片付け未確認の記録の一覧 `orphans` を足す |

`Context` には `clock: Callable[[], float] = time.time`（期限 D を UNIX 時刻で決める時計。テストで差し替える）を足す。`Outcome` には `leftover: Optional[Leftover] = None` を足し、結果のファイルへ書くときは外す。`Leftover` は `NamedTuple(name: str, request: str, socket: str, handoff: str, started: tmux.Started, mark: str, outcome: Outcome)` とする。`socket` は tmux のソケットのパス、`handoff` は受け渡しのソケットのパスである。`Outside` は、ラッパーが tmux の外で動いていることを表す値（フィールドを持たない）である。

登録簿のレーンの行のマーカー（`pending`）は、起動中・回復中・片付け中の 3 つの段階（`phase` が `launch`・`recover`・`cleanup`）を持つ。どれも、リクエストしたプロセスの PID と起動時刻（`requester`）・担当のプロセスの PID と起動時刻（`owner`）・担当を割り当てるたびに作り直す無作為の識別子（`claim`。16 進数 16 桁）・リクエストの ID・一時の名前・起動の印・期限 D・2 つのソケットのパスを持つ。回復中と片付け中は、担当が排他の外の作業を終えるべき時刻（`work_deadline`。担当を確定した時刻 + `Tmux.timeout`）も持ち、片付け中ではセッションの ID か結果が分からないことも持つ。起動中のマーカーを tmux を打つ前に書くのは、`GO` を送った後で登録を確定する前にリクエストしたプロセスが終わっても、次に排他を取ったプロセスが今回のセッションを印で見つけ、起動を確定するか片付けを続けられるようにするためである。

排他の外の作業（回復と片付け）の結果は、プロセスのメモリではなく、完了の記録 `relay/hub/settled/<リクエストの ID>.<claim>.json` に書く。記録の本文の必須の項目は、リクエストの ID・書いた担当の `claim`・`result`・終わった時刻の 4 つで、環境の値は書かない。`claim` は、担当を割り当てるたびに（`launch` から `recover`・`cleanup` への書き換え、期限切れの引き継ぎ、片付け未確認の記録の再試行のどれでも）新しい値に作り直す。期限を過ぎてから再開した旧担当の記録は、`claim` で今の担当の記録と区別できる。完了の記録と `claim` の決まりはこの段落と下の 3 つの箇条だけで定め、ほかの箇所はここを参照する。

- 公開: 担当は、記録を書く直前に登録簿を読み（排他は取らない）、マーカーの `claim` が自分のものでなければ書かない。書くときは一時のファイルに書いてから名前を変える
- 反映: 排他の中で、マーカーの `claim` と同じ `claim` の記録だけを反映する。違う `claim` の記録は反映せずに消す（公開の確かめと反映の間に引き継がれた旧担当の記録である）
- 担当は記録を書いた後に排他を待たずに取り直して反映を試み、取れなければ次の `drain` が反映する

記録の `result` は次の 3 つのどれかである。

| `result` | 意味 | 反映（完了の手順の 1） |
| --- | --- | --- |
| `started` | 回復で、印を持つセッションがレーンの名前で、`_start_verdict` が成功した | `tmux_socket` を書いたレーンの行を保存する。`hub-log.jsonl` に書く |
| `cleaned` | 印を持つセッションを止めた。または、一覧を正常に取得できて印を持つセッションが無かった。または、`kill_marked` が「対象が無い」で終わり、停止の前に消えたと確かめた | リクエストしたプロセスが生きていれば結果のファイルを書く。終わっていれば診断を `hub-log.jsonl` に書く |
| `unconfirmed` | 上の「確認した不在と確認の失敗の分け方」で `unconfirmed` になった | `cleaned` と同じ書き先に「<名前> の起動のセッションが残っているかを確かめられなかった。NDF が後で自動で片付ける」を書く。マーカーの内容（起動時のソケットの絶対パス・起動の印・一時の名前・分かればセッションの ID・リクエストの ID・レーンの名前）を片付け未確認の記録に移す。同じ行の `tmux_socket` は書き換えない |

片付け未確認の記録（登録簿のレーンの行の `orphans`。リクエストの ID をキーにした辞書で、マーカーとは別に持つ。記録だけが残るレーンは、マーカーだけの行と同じく、記録だけの行になる）は、確かめられなかったセッションを、名前ではなくソケットと起動の印で追い続けるための記録である。名前の付け替えに失敗したセッションは一時の名前のまま残りうるので、レーンの名前では見つからず、名前で止めると同じ名前の別のセッションを止めうる。

- 再試行: `_settle_cleanups` は、担当の無い記録か `work_deadline` を過ぎた記録を、`drain` ごとに 1 件だけ選び、`owner`・新しい `claim`・`work_deadline` を書いて、排他の外の `_retry_orphan` の対象として返す。`_retry_orphan` は、記録のソケットで `list-sessions` を打ち、印を持つセッションがあれば `kill_marked` を打つ（tmux の呼び出しは最大 2 回、合計は `Tmux.timeout` 1 回分まで）。分類は上の表のとおりで、`stopped`・`absent` なら記録を消し、`unconfirmed` なら残して次の `drain` が再試行する。結果は完了の記録と同じ決まりで公開と反映を行い、比べる `claim` はマーカーではなく片付け未確認の記録のものである
- 1 件だけ選ぶのは、tmux が応答しない間、`drain` ごとの tmux の呼び出しを増やしすぎないためである。記録が無ければ tmux の呼び出しは増えない
- 同じレーンへのリクエストは、片付け未確認の記録があっても後回しにせず、そのまま処理する（`_triage` は記録を見ず、`registry.cleanups` も記録を返さない）。片付けは印で対象を特定するので、後から同じ名前で起動したセッションは止めない
- 一覧と停止: `ndf relay ls` は、各行に片付け未確認の記録の一覧（`orphans`。リクエストの ID・ソケットのパス・作った時刻）を載せる。`ndf relay stop <名前>` を受けた `hub.stop` は、その行の記録のうち、担当の無い記録か `work_deadline` を過ぎた記録の最も古い 1 件の担当を自分に確定し（`owner`・新しい `claim`・`work_deadline`）、`Outcome.leftover` に添える。同じ `drain` が排他を放した後に `_retry_orphan` で印を確かめて止め、残りの記録は後の `drain` が 1 件ずつ再試行する。名前で止めるのは、レーンの行の今のセッションだけで、記録のセッションは名前では止めない

マーカーの段階ごとに、`_settle_cleanups` と `_triage` は次の表（段階の表）のように扱う。上の行から順に当てはめる。

| 段階 | 完了の記録 | リクエスト元・担当 | `_settle_cleanups` | `_triage`（同じレーンへのリクエスト） |
| --- | --- | --- | --- | --- |
| どれでも | マーカーと同じ `claim` の記録がある | どれでも | 完了の手順を行う（担当が生きていても行う） | 残す |
| どれでも | 違う `claim` の記録だけがある | どれでも | その記録を消し、下の行で扱う | 残す |
| `launch` | 無い | リクエスト元が生きている | 何もしない（そのプロセスが排他を持って起動を進めている） | 残す |
| `launch` | 無い | リクエスト元が終わっていて、期限 D の前 | 何もしない（環境の受け取りがまだ待っている） | 残す |
| `launch` | 無い | リクエスト元が終わっていて、期限 D を過ぎた | `phase` を `recover` に、`owner` を自分に、`claim` を新しい値に、`work_deadline` を今 + `Tmux.timeout` に書き換えて保存し、`_recover_launch` の対象として返す | 残す |
| `recover`・`cleanup` | 無い | 担当が生きていて、`work_deadline` の前（自分も含む） | 何もしない（担当が排他の外で作業している） | 残す |
| `recover`・`cleanup` | 無い | 担当が終わった、または `work_deadline` を過ぎた | `owner` を自分に、`claim` を新しい値に、`work_deadline` を今 + `Tmux.timeout` に書き換えて保存し、`recover` なら `_recover_launch`、`cleanup` なら `_run_cleanup` の対象として返す | 残す |

担当が生きていても `work_deadline` を過ぎれば引き継ぐのは、担当が別のリクエストを待つなどして生き続けても、回復や片付けが止まったままにならないようにするためである。担当の作業は `work_deadline` までに終わる（tmux の呼び出しの合計が `Tmux.timeout` 1 回分を超えない）ので、過ぎてもまだ記録が無ければ、担当は記録を書かずに終わったか、止まっている。

シグネチャを決めた理由: `_launch` が待ち受けを引数で受けるのは、決定 2 の手順 2 のとおり、待ち受けをレーンを止める前に作るためである。待ち受けを作るのは `spawn` と `restart` で、作れなければレーンを止めずに返す。片付ける対象を `Outcome` に添えるのは、`spawn`・`restart`・`handle` のシグネチャを変えずに、`drain` まで届けるためである。

- `drain`
  - 事後条件: 排他を持つ時間は、リクエスト 1 件ごとに決定 2 の「排他を持つ時間」の (a)〜(c) の和を超えない。片付けは排他の外で行う
  - 副作用: 受付箱・結果・登録簿・`settled/` のファイルの読み書き、tmux（`spawn`・`restart`・`stop` を通して）
- `_launch`
  - 事後条件: tmux を打つ前に、起動中のマーカーを登録簿に保存している。返るときには、成功ならマーカーが消えて `tmux_socket` を持つ行が保存され、失敗ならマーカーが残っている（`drain` が片付け中へ書き換え、`owner` を自分に、`claim` を新しい値に、`work_deadline` を今 + `Tmux.timeout` にする）
- `_run_cleanup`（排他の外）
  - 事後条件: tmux の呼び出しの合計の待ちは、`work_deadline` まで、つまり `Tmux.timeout` 1 回分を超えない
  - 手順: 受け渡しのソケットのファイルを下の「受け渡しのソケットの片付け」で消す → `Tmux.discard` を `work_deadline` まで打つ → `Discarded.state` が `stopped`・`absent` なら `cleaned`、`unconfirmed` なら `unconfirmed` の完了の記録を書く（分け方は tmux の節の「確認した不在と確認の失敗の分け方」） → 排他を待たずに取れれば完了の手順を行う
- `_recover_launch`（排他の外）
  1. `work_deadline` までの残りの時間で、マーカーのサーバーに `list-sessions -F '#{session_id} #{@ndf_start} #{session_name}'` を 1 回打ち、`classify_listing` で分ける（`Tmux.discard` と同じ規則）。`unconfirmed` なら、手順 4 へ進む
  2. `registry.start_seen` を 1 回読み、`_start_verdict(name, seen, <印を持つセッションがレーンの名前である>)` で判定する。`_confirm` と同じ判定なので、錠だけを持つ状態や、ラッパーが起動を断って終わった状態は成功にしない。成功なら `started` とする
  3. 成功でなければ、印を持つセッションがあればその ID と印で `kill_marked` を残りの時間で打ち、`classify_kill` で分ける。`stopped`・`absent` は `cleaned`、`unconfirmed` は `unconfirmed` とする。一覧が `absent` なら、止めるものが無いので `cleaned` とする
  4. 受け渡しのソケットのファイルを、下の「受け渡しのソケットの片付け」で消す。成功でも失敗でも行う
  5. 完了の記録を書き、排他を待たずに取れれば完了の手順を行う。取れなければ、次の `drain` が完了の手順を行う
- 受け渡しのソケットの片付け（`_run_cleanup`・`_recover_launch`）: 依頼元がプロセスごと終わると、`Listener.close` を通らずにソケットのファイルが残る。マーカーに記録したパスについて、親のディレクトリが `env_receive.safe_dir` の受け渡し用の規則を満たし、ファイルを `lstat` で読んだ結果がソケットの種類で所有者が自分のときだけ消す（`unlink(missing_ok=True)`）。当たらなければ消さずに `hub-log.jsonl` に書く。別のファイルに差し替えられていても消さないためである
- `_settle_cleanups` の完了の手順（完了の記録があるマーカー。段階によらない）。どこで中断しても、次の `drain` が同じ手順を続きからやり直せる順にする
  1. 記録の `result` を上の表のとおり反映する。記録のリクエストの ID と `claim` がマーカーと違えば反映しない。`unconfirmed` なら、マーカーの内容を片付け未確認の記録に移す
  2. 登録簿からマーカーを消して保存する（手順 1 の行の保存・記録の移し替えと同じ 1 回の保存にする）
  3. 完了の記録を消す。マーカーの無い完了の記録は、手順 3 の前に中断した残りなので、手順 3 だけを行う

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `drain` | リクエストしたプロセスが終わっていた | リクエストの後に `ndf` が止まった | `_owner_of` が `gone` | 断る | 結果のファイルは作らない（読む者がいない）。`hub-log.jsonl` に、リクエストの ID・種類・レーンの名前と「リクエスト元が終わった」を書く | リクエストのファイルを消す。新しいリクエストなら再実行できる |
| `spawn`・`restart` | 待ち受けを作れない・tmux のソケットのディレクトリを使えない | `env_handoff.HandoffError`・`tmux.TmuxDirError` | `open_listener`・`tmux.socket_dir` | 呼び出し元へ返す | 「<名前> を起動しない: <理由>」、`precondition` | レーンを止める前に返るので、後始末は無い |
| `_launch` | tmux のセッションを作れない・環境を渡せない・起動を確かめられない | `Started` が失敗・`Delivered` が偽・`_confirm` が偽 | 各処理の戻り値 | 接続を閉じる → 待ち受けを閉じてソケットを消す、を排他の中で行い、`leftover` を添えて返す | 片付けの後に、今と同じ文と `precondition` | `drain` が起動中のマーカーを片付け中へ書き換え、排他の外で片付ける。リクエストし直せば再実行できる |
| `stop`・`restart` | 所属先が決まらない | 下の `lane_server` の判定表で結果が `precondition` の行。旧バージョンの行で、旧ラッパーのプロセスがそのサーバーのペインの中にあると確かめられない場合を含む | `lane_server` | 呼び出し元へ返す | 「起動した時と `TMUX_TMPDIR` が違うシェルからは、旧バージョンのレーンを特定できない」などの文と `precondition` | 何も止めない。停止シグナルのファイルも置かない。起動した時のシェルからもう一度打てる |
| `_run_cleanup`・`_recover_launch`・`_retry_orphan` | セッションを止めたかを確かめられない | 上の分け方の表で `unconfirmed` の行 | `classify_listing`・`classify_kill` | `unconfirmed` の完了の記録を書く（片付けを済ませた `cleaned` とは分ける） | 結果のファイルか `hub-log.jsonl` に、確かめられなかったことと、NDF が後で自動で片付けること | 完了の手順でマーカーを片付け未確認の記録へ移す。後の `drain` が印で再試行する。同じレーンへの後のリクエストは止まらない |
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
| ある | ある | 無し（`socket_dir(<パス>, uid, create=False)` だけ） | 確かめを通ればそのパスの `Tmux`。`TmuxDirError` なら `precondition`、ディレクトリが無ければ None（動いていない） |
| ある | 無い（旧バージョンの行） | `ndf-lanes` のパスにソケットがあれば `list-panes -s -t '=<名前>' -F '#{pane_pid}'` を 1 回。続けて、レーンのロックを実際に持つプロセスを `procinfo.lock_holder` で特定し、その祖先を読む | ロックを持つ旧ラッパーの祖先に、そのサーバーのそのセッションのペインのプロセスがあると確かめられたときだけ、そのサーバー。ロックを持つプロセスを特定できなければ `precondition`。ソケット・セッション・旧ラッパーのどれかが確かめられなければ `precondition`（同じ名前のセッションがあるだけでは、そのサーバーを所属先にしない） |
| 無い・ラッパーのロックがある | — | `ndf-lanes-v2` と `ndf-lanes` の両方で `list-panes -s -t '=<名前>' -F '#{pane_pid}'`（最大 2 回）。続けて、レーンのロックを実際に持つプロセスを `procinfo.lock_holder` で特定し、その祖先を読む | ロックを持つプロセスの祖先に、片方のサーバーのそのセッションのペインのプロセスがあれば、そのサーバー。同じ名前のセッションが両方にあっても、ロックを持つプロセスがいる側に決まる。祖先に tmux のプロセスが無ければ `Outside`（tmux の外の正規のラッパー）。それ以外（ロックを持つプロセスを特定できない・祖先の tmux がどちらの候補でもない・読めない）は `precondition` |
| 無い・ロックも無い | — | `ndf-lanes-v2` と `ndf-lanes` の両方で `has-session`（最大 2 回） | 片方だけにあればそのサーバー。両方にあれば `precondition`。どちらにも無ければ None（動いていない） |

旧バージョンの行の確かめ方と、ロックも無い未登録のレーンは、設計書の決定 2 を補う扱いで、ここで決める。

- ラッパーとペインの対応: 旧バージョンの行と、登録簿に無くロックがあるレーンは、所属先のパスを記録していない。どちらも、ロックを持つラッパーのプロセスがどのサーバーのペインの中にあるかで所属先を決め、同じ名前のセッションがあるだけでは決めない。対応を確かめられなければ、停止シグナルのファイルも置かず、セッションも止めない
- ロックを持つプロセスの特定（`procinfo.lock_holder(directory: Path, name: str) -> Optional[int]`）: 起動引数（`relay run --name <名前>`）は、同じ名前で別に起動してロックを取れなかったラッパーにも一致するので、それだけではプロセスを選ばない。ラッパーは、ロックを取った後にだけ状態のファイル（`wrapper.json`）へ自分の PID を書き、ロックを取れなかったラッパーは書かずに終わる（`wrapper.Wrapper.run`。11.0.0 からどの版も同じ）。そこで、`wrapper.json` の `pid` を候補にし、次の 3 つがそろったときだけロックを持つプロセスとする。(1) ロックが取られている（`identity.lock_held`）。(2) その PID のプロセスが生きていて、起動引数が `relay run` と `--name <名前>` を含む（PID の使い回しを除く）。(3) Linux では、`/proc/locks` の `FLOCK` の `WRITE` の行のうち、ロックのファイルの装置番号と inode が一致する行がちょうど 1 つで、その PID と一致する。macOS では `/proc/locks` が無いので (1)(2) で決める。どれかに当たらなければ None で、`lane_server` は `precondition` を返す
- 旧バージョンの行: 旧版の登録簿の行は所属先のパスを持たない。異なる `TMUX_TMPDIR` のサーバーにも同じ名前のセッションがありうるので、同じ名前のセッションの存在だけでは、旧レーンがそのサーバーにあるとは言えない。旧ラッパーはペインのコマンドとして動くので、そのサーバーのペインの子孫にあれば、そのサーバーが所属先である。tmux の呼び出しは、`has-session` を `list-panes` に替えるだけで 1 回のままである
- ロックも無い未登録のレーン: どちらのサーバーにも無ければ、止めるセッションもラッパーも無いので、今の `stop` と同じく「動いていない」とする。`precondition` にすると、`ndf relay stop` が何も動いていないレーンで失敗するためである。両方にあるときは、どちらを止めればよいか分からないので `precondition` とする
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
| 起動中・回復中・片付け中のプロセスと、同じレーンへリクエストするプロセス | 登録簿のレーンの行と tmux のセッション | 排他の中で、tmux を打つ前に起動中のマーカー（`pending`）を書く。失敗したら片付け中へ書き換えてから排他を放す。マーカーのあるレーンへのリクエストは `_triage` が残す | マーカーを書いたプロセスが終わるか、担当が `work_deadline` を過ぎても完了の記録を書かなければ、次に排他を取ったプロセスが、段階の表のとおりに引き継ぐ。排他の中では tmux を打たない。片付けは印を確かめてから止めるので、2 回目は何も止めない |
| 片付け中のプロセスと、別のレーンへリクエストするプロセス | `hub.lock` | 片付けは排他の外なので、待たない | 無し |
| リクエストしたプロセスと、ペインの環境の受け取り | 受け渡しのソケット | 1 つのリクエストに 1 つのソケット（無作為の名前）。接続は 1 回だけ受ける | 中断したらソケットを消す。受け取りの側は exec しない |

この取り方を選んだ理由: 決定 2 の「片付けの期限と排他」のとおり、先の起動の失敗で別のレーンのリクエストを待たせないためである。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `drain` | リクエストの ID・成否・`summary`・原因の種類（今と同じ） | `relay/hub/hub-log.jsonl` | 環境の名前と値 |
| `_run_cleanup`・`_recover_launch`・`_retry_orphan` | 完了の記録（項目は「完了の記録」の段落のとおり） | `relay/hub/settled/<リクエストの ID>.<claim>.json` | 環境の値 |
| `_launch`・`drain` | 登録簿の `pending`（段階、プロセスの PID と起動時刻、リクエストの ID、セッションの ID か一時の名前、起動の印、期限 D、2 つのソケットのパス） | `relay/hub/registry.json` | 環境の値 |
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
| `drain`・`_triage` | 2 つのプロセスのリクエストがあるとき、自分のリクエストだけを処理し、もう一方を残す（受け入れ条件 15） | 残した再起動と同じレーンへの後の停止も残し、再起動の後に処理する。停止を残している間は、停止シグナルのファイルが無い | 終わったプロセスのリクエストを断り、結果のファイルを作らない。名前を決めない起動は後のリクエストを残す理由にしない |
| `_launch` | 渡した環境に `REDMINE_API_KEY` と `REDMINE_URL` が同じ値で入る（受け入れ条件 2）。tmux を打つ前に起動中のマーカーが登録簿に保存されている | 期限 D を過ぎて読んだ応答には許可を送らない | どこで失敗しても、接続を閉じる → ソケットを消す → この起動のセッションを止める、の順になる。名前でセッションを止めない（受け入れ条件 14） |
| `_settle_cleanups`・`_recover_launch`（起動の中断） | `GO` を送った後に依頼元が終わった起動を、期限 D の後に、印を持つセッションと `_start_verdict` の成功から `started` として確定する。排他の中では tmux を打たず、一覧の取得の間に別のレーンの依頼が進む | 期限 D の前は何もしない。完了の記録のリクエストの ID がマーカーと違えば反映しない | 印を持つセッションが無いとき・錠だけで `up` が無いとき・ラッパーが起動を断って `stopped` を書いたときは成功にしない。結果のファイルを作らず、`hub-log.jsonl` に書く |
| `_recover_launch`（結果の分け方） | 一覧が正常で印を持つセッションが無い・`no server running`・`kill_marked` が `can't find session` なら `cleaned` | `kill_marked` の前に残りの時間が尽きたら打たずに `unconfirmed` | 一覧の取得が打ち切られた・終了コードが 0 でない（出力が空でも）・`kill_marked` がほかのエラーで失敗したときは `unconfirmed`（`cleaned` にしない） |
| 完了の記録の `claim` | 今の担当の `claim` の記録だけを反映する | 旧担当が `work_deadline` の後に再開して `unconfirmed` を書いても、新担当の作業中にマーカーは消えない。公開の直前にマーカーの `claim` が変わっていれば、旧担当は記録を書かない | 違う `claim` の記録は反映せずに消す |
| `unconfirmed` の反映と再試行 | 回復でも通常の片付けでも、マーカーがソケット・印・一時の名前を持つ片付け未確認の記録に移り、`ndf relay ls` の `orphans` に出る。後の `drain` が印で止め、`stopped`・`absent` で記録が消える | `drain` ごとに再試行は 1 件だけ。名前の付け替えに失敗した一時の名前のセッションも、印で止まる | レーンの行の `tmux_socket` を書き換えない。`ndf relay stop <名前>` は、同じ名前の別のセッションを止めない |
| `classify_listing`・`classify_kill`（両経路で共通） | 通常の片付けでも回復でも、終了コード 0 の空の一覧と `no server running` は `absent` | `kill_marked` の `can't find session` は `absent` | 通常の片付けで、出力が空で終了コードが 0 でない一覧は `unconfirmed` で、対象なしと扱わない |
| `_start_verdict` | `up` のときだけ成功 | 錠を持つが `up` も `stopped` も無いときは失敗 | `stopped` があれば、その理由で失敗 |
| `_settle_cleanups`（段階の表） | 段階の表の各行のとおりに扱い、`_triage` はどの段階のマーカーでも同じレーンのリクエストを残す | 担当が生きていても `work_deadline` を過ぎれば引き継ぐ。担当が別のリクエストを待って生き続け、`started` の記録を書いた後に排他を取れなかった場合も、次の `drain` が記録を反映する | `work_deadline` の前で担当が生きていれば引き継がない |
| `_settle_cleanups`（完了の手順） | `launch`・`recover`・`cleanup` のどの段階でも、完了の記録があれば、反映 → マーカーの削除 → 記録の削除の順に進み、ファイルが残らない。記録は、担当が生きている場合も終わった場合も、引き継ぎより先に処理する | 手順 2 の後で中断した残りの記録を、次の `drain` が消す | 依頼元が終わっていれば結果のファイルを作らず、診断を `hub-log.jsonl` に書く |
| `_run_cleanup` | `Tmux.discard` に `work_deadline` が渡る。`stopped`・`absent` は `cleaned`、`unconfirmed` は `unconfirmed` の記録になる | 一覧の取得で期限をほぼ使い切ったとき、停止の呼び出しのタイムアウトは残りの時間になり、合計が `Tmux.timeout` 1 回分を超えない | 無し |
| 受け渡しのソケットの片付け | 依頼元が終わった起動の回復と片付けで、マーカーのパスのソケットのファイルが消える。成功の回復でも消える | 既に無ければ何もしない | ソケットでないファイル・所有者の違うファイル・規則に当たらないディレクトリの下のファイルは消さない |
| `spawn`・`restart` | 置き換えと再起動で、ソケットを作ってから動いているレーンを止める。成功した行に `tmux_socket` がある | 無し | 待ち受けを作れなければ、動いているレーンを止めずに `precondition` |
| `drain`（排他） | 失敗したら、排他の中でマーカーを書いてから排他を放し、排他の外で片付け、次の `drain` でマーカーを消す | 排他を持つ時間が (a)〜(c) の和を超えない | 片付けの間に別のレーンのリクエストが進む。マーカーを書いたプロセスが終われば、次のプロセスが引き継ぐ |
| `lane_server`・`stop` | 所属先の分かる行は、所属先を決めるのに tmux を打たず（上の判定表の 1 行目）、存在の確かめの `has-session` を 1 回だけ打つ。停止シグナルのファイルは、`stop` の処理が来て所属先を確かめた後に置く。tmux の外のラッパー（`Outside`）では、停止シグナルのファイルだけを置く | ロックの無い未登録のレーンがどちらにも無ければ None。旧バージョンの行で、同じ名前のセッションがあっても旧ラッパーがそのペインの中に無ければ `precondition` | 上の判定表の `precondition` の行で、何も止めず、停止シグナルのファイルも置かない |
| `lane_server`（ロックを持つプロセス） | 偽の `/proc/locks` でロックを持つプロセスがペインの中にあれば、そのサーバー。同じ名前のセッションが両方にあっても、その側だけを止める | 同じ起動引数のラッパーが 2 つあり、ロックを取れなかった方だけが別のサーバーのペインにいるとき、ロックを持つ側に決まる | ロックを持つプロセスを特定できないときは `precondition` で、停止シグナルのファイルも置かない |
| `procinfo.lock_holder` | `wrapper.json` の `pid` が生きていて起動引数が一致し、ロックが取られていれば、その PID を返す。Linux では `/proc/locks` の行とも一致する | macOS（`/proc/locks` が無い）でも、`wrapper.json` の PID で決まる。別のファイルのロックの行は数えない | PID が終わっている・起動引数が違う・ロックが取られていない・Linux で `/proc/locks` の PID と違うときは None |
| `listing` | 行ごとに `attach` があり、所属先のソケットを指す | 所属先が分からない行は None | 無し |
| `spawn_env` | リクエスト元の `REDMINE_API_KEY` が同じ値で入る | 無し | 無し |

## 登録簿と一覧（`domains/relay/registry.py`・`domains/relay/cli.py`）

満たす決定: 決定 2、受け入れ条件 14

分け方の理由: 登録簿の行のキーの名前（`tmux_socket`・`pending`・`orphans`）は、`registry.py` だけが持つ。`hub.py` と `cli.py` は、キーの名前を書かずに、この関数を通して読み書きする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `mark_cleanup` | `domains/relay/registry.py` | 新設 | `mark_cleanup(entries: dict[str, dict[str, Any]], name: str, mark: Mapping[str, Any]) -> dict[str, dict[str, Any]]` | レーンの行にマーカー（`pending`。`mark` の `phase` が `launch`・`recover`・`cleanup` のどれかを表す）を書く。行が無ければ、マーカーだけの行を作る |
| `clear_cleanup` | 同上 | 新設 | `clear_cleanup(entries: dict[str, dict[str, Any]], name: str) -> dict[str, dict[str, Any]]` | マーカーを消す。マーカーだけの行は、行ごと消す |
| `cleanups` | 同上 | 新設 | `cleanups(entries: Mapping[str, Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]` | マーカーを持つレーンの名前とマーカー |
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

## リリースの手順へ渡す環境（`domains/release/ndf_settings.py`・`trusted_steps.py`・`assemble.py`・リリースの設定のスキーマ）

満たす決定: 決定 3、非機能（セキュリティ）

分け方の理由: 決定 3 のとおり、リリースの組み立てで流す設定の手順には、どの組み立て方式でも資格情報を環境変数で渡さず、非機密の設定は `.ndf/release.json` の新しいキー `env_pass` で名前を 1 つずつ渡す。手順を流す場所・順番・`writes` の外の変化で止める動き（`trusted_steps.require_declared`）は今のまま変えない。変えるのは、手順へ渡す環境を作る処理、`env_pass` を本番ブランチの固定した SHA から読んで手順まで引数で渡す処理、手順の出力の扱いと失敗の文を作る処理である。

組み立て方式ごとの扱いは次の表のとおりである。手順に渡す環境の規則はどの行も同じで、`env_pass` を読む設定だけが違う。

| 組み立て方式 | 方式の意味 | 手順を流す場所（今と同じ） | `env_pass` を読む設定 | 増える git の起動 |
| --- | --- | --- | --- | --- |
| `trunk` | PR を入れずに、本番ブランチの SHA から版上げの PR を組む | 本番の SHA から作った一時の作業場所 | `_write` がその作業場所から今も読む設定（本番の SHA の `.ndf/release.json`） | 無し |
| `--prs` | `trunk` のプロジェクトで、承認済みのスプリントの PR を入れて組む | 本番の SHA だけを取り出した一時の作業場所。手順が `writes` に書いた差分だけを、PR を取り込んだ別の作業場所へ当てる | `load_at(repo_git, run.pulled.production)` で今も読む設定（`run.decl`） | 無し |
| `units`（`release_branch`） | リリースブランチの内容から組む | 組み立ての作業場所（承認の前の内容） | 固定済みの本番の SHA（`pins.production`）を `load_at` で読んだ設定 | 設定の手順が段階にあるときだけ 1 回 |
| `base`（`merge_base_branch`） | マージ先のブランチの内容から組む | 同上 | 組み立ての開始時に `_span` が固定した本番の SHA を `load_at` で読んだ設定 | 同上。SHA の固定は、`base` の参照と同じ 1 回の `git rev-parse` で行うので増えない |

`units`・`base` で組み立ての作業場所の `.ndf/release.json` を読まないのは、その内容がまだ承認されておらず、PR で `env_pass` を広げられるためである。`base` で本番の SHA を開始時に固定するのは、リモート追跡の参照が別の worktree の取得でも進むためで、`_span` が `base` の SHA を固定するのと同じ理由である（プロジェクト MVV の Value 3「同じ手順は毎回同じ結果になる」）。

手順に渡す環境の規則は、どの方式でも次のとおりである。

- 列 `test_command` が真の変数（`testing.slots.allowed_env(environ)`。`allow` は渡さない）と、`env_pass` に名前が完全一致する変数だけを渡す
- `env_pass` の要素に `*` を含むもの、名前の形（`^[A-Za-z_][A-Za-z0-9_]*$`）に合わないものは、何も許さない（スキーマの検査でも止める）
- GitHub の認証の値（`github.TOKEN_ENV`）と `GIT_CONFIG_*` は、`env_pass` に載っていても渡さない
- cross-review のテストと静的解析の `test.env_allow`（`*` の前方一致を許す）は読まない

手順の標準出力と標準エラーは、`subprocess.DEVNULL` へ捨てる。文字に直さないので、読めない文字コードの出力で `UnicodeDecodeError` が起きることも無い。手順が失敗したときの停止の理由は、手順の名前・失敗の種類・終了コードか制限の秒数と、固定の案内だけにする。手順の出力、コマンドの引数、例外の原文は、停止の理由にも、`StepFailed` の例外のつながり（`__cause__`・`__context__`）にも残さない。手順はホームディレクトリの資格情報のファイルを読めるので、その値が出力や引数に入っても、名前や形で伏せる規則では見分けられないためである。固定の案内は、`ndf release-steps assemble` を打った利用者か AI に向けた次の文である。「リリースの手順には資格情報を環境変数で渡さない。公開やトークンを使う処理は、版上げの PR のマージ後に動く CI のワークフローへ移す。非機密の設定は .ndf/release.json の env_pass に名前を足す。原因を手元で確かめるのは、資格情報も外部への書き込みも伴わないと確かめた手順だけにし、組み立てと同じく絞った環境（env -i で、テストのコマンドに要る変数と env_pass の変数だけを渡す）で打つ。公開や認証を伴う処理は、承認を経た CI で確かめる（release-steps.md の「資格情報を使う処理」）」。NDF は失敗の原因が資格情報かどうかを見分けないので、どの失敗にも同じ案内を添える。

この設計が絞るのは環境変数だけである。手順は `HOME`（列 `test_command` が真）を受け取るので、ホームディレクトリの資格情報のファイルと Git の認証ヘルパーはこれまでどおり読める。NDF はファイルの秘密に関与しない（プロジェクト MVV の Value 12）ので制限せず、設計書の「人へ残す判断」に載せる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `env_pass` | `domains/release/ndf_settings.py` | 新設 | `env_pass(settings: NdfSettings) -> tuple[str, ...]` | 本番の SHA から読んだ設定の中身（`settings.raw`）から、キー `env_pass` の要素のうち名前の形に合うものだけを返す。git もファイルも読まない。キーが無ければ空 |
| `step_env` | 同上 | 変更 | `step_env(environ: Mapping[str, str], passed: Sequence[str]) -> dict[str, str]` | `testing.slots.allowed_env(environ)` の結果に、`passed` に名前が完全一致する変数を足し、GitHub の認証の値と `GIT_CONFIG_*` を除いて返す |
| `run_step` | 同上 | 変更 | `run_step(root: Path, step: Step, version: str, passed: Sequence[str]) -> None` | `step_env(os.environ, passed)` の環境で、標準出力と標準エラーを `subprocess.DEVNULL` にして手順を流す。失敗は下の異常系の表の 3 つの経路で、どれも固定の形の文で `StepFailed` にする。`StepFailed` は `except` の外で作って送出し、元の例外をつながりに残さない |
| `Trusted` | `domains/release/trusted_steps.py` | 変更 | フィールド `env_pass: tuple[str, ...]` を足す | `--prs` で `run.decl` から読んだ `env_pass` を持つ |
| `run_steps` | 同上 | 変更 | `run_steps(root: Path, decl: NdfSettings, facts: Facts, passed: Sequence[str]) -> set[str]` | 今と同じく設定の順に手順を流し、各手順の `run_step` に `passed` を渡す |
| `_pulled_steps` | 同上 | 変更 | 変えない | `trusted.env_pass` を `run_steps` へ渡す |
| `_Span` | `domains/release/assemble.py` | 変更 | フィールド `production: Optional[str] = None` を末尾に足す（既定値があるので、3 つの値で作る今の呼び出しはそのまま） | 範囲の情報に、組み立てで `env_pass` を読む本番の SHA を持たせる。`base` だけが値を持つ |
| `_span` | 同上 | 変更 | `_span(repo_git: Git, target: Target, kind: SpanKind) -> _Span`（これまでの 3 つの値の組から `_Span` に替える） | `base` で、`base` の参照と本番ブランチの参照を `rev_parse_all` の 1 回で解決し、`production` に本番の SHA を入れる。ほかの方式は `production` を None にする |
| `collect` と `assemble` の `_span` の呼び出し | 同上 | 変更 | 変えない | `collect` は `shown, until, fork = _span(...)` の展開をやめ、`span = _span(...)` を受けて `span.shown`・`span.until` を使い、`_facts` へ `span` をそのまま渡す。`assemble` は `_Span(*_span(...))` を `_span(...)` に替える。承認資料を集める `collect` は `production` を使わない |
| `steps_passed` | 同上 | 新設 | `steps_passed(kind: SpanKind, decl: NdfSettings, repo_git: Git, production: Optional[str]) -> tuple[str, ...]` | PR を入れない組み立てで、上の表の設定から `env_pass` を取り出す。`trunk` は `decl`（本番の SHA の作業場所の設定）、`units`・`base` は `production`（固定した SHA）を `load_at` で読む |
| `_write` | 同上 | 変更 | `_write(root: Path, decl: NdfSettings, read: _Read, passed: Sequence[str]) -> list[str]` | `passed` を `run_steps` へ渡す。`_build` は、設定の手順が段階にあるときだけ `steps_passed` を呼ぶ |
| `Git.rev_parse_all` | `adapters/git.py` | 新設 | `rev_parse_all(*refs: str) -> list[str]` | 複数の参照を 1 回の `git rev-parse --revs-only --end-of-options <参照 1>^{commit} <参照 2>^{commit} …` でコミットの完全な SHA へ解決し、渡した順に返す。終了コードが 0 で、標準出力が渡した参照と同じ数の行で、どの行も完全な SHA（`FULL_SHA`）のときだけ成功とし、それ以外は `GitError` |

シグネチャを変える理由: `step_env` はこれまで除外の規則で、渡す名前を受けなかった。許可リストに替えると、`env_pass` の名前を引数で受ける必要がある。`run_step`・`run_steps`・`_write` は、`env_pass` を手順ごとに読み直さず、組み立ての起点を固定する所で 1 回だけ読んで渡すために引数を足す。`run_steps` を呼ぶのは `assemble._write` と `trusted_steps._pulled_steps` の 2 か所である（`grep -rn 'run_steps\|run_step(' plugins/ndf/src/ndf/domains/release`）。`_span` は、`base` の本番の SHA を開始時に固定して範囲の情報と一緒に渡すために、戻り値を `_Span` に替える。

- `run_step`
  - 事後条件: `StepFailed` の文は、手順の名前・失敗の種類・終了コードか秒数・固定の案内だけからなる。手順の出力、コマンドの引数（`{version}` を置き換えた後のものを含む）、例外の文字列を含まない。`StepFailed` の `__cause__` と `__context__` は None である

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `run_step` | 手順を起動できない | コマンドが無い・実行の権限が無い（`OSError`） | `subprocess.run` の例外 | 種類だけを記録し、`except` の外で `StepFailed` を送出する（元の例外を捨てる） | 「手順 <名前> を起動できない」と固定の案内。終了コード 1 | コマンドを直して打ち直す。リリースブランチを送る前なので、今と同じく打ち直せる |
| `run_step` | 手順が時間切れになった | `timeout_seconds` を過ぎた（`TimeoutExpired`。例外の文字列にコマンドの引数が入る） | `subprocess.run` の例外 | 同上 | 「手順 <名前> が <秒数> 秒で時間切れ」と固定の案内。終了コード 1 | 同上 |
| `run_step` | 手順が失敗した（資格情報や非機密の設定が無くて失敗した場合を含む） | 終了コードが 0 でない | `returncode` | `StepFailed`（出力は `DEVNULL` へ捨ててあり、読まない） | 「手順 <名前> が終了コード <N> で失敗」と固定の案内。終了コード 1 | 資格情報を使う処理を CI へ移すか、非機密の設定を `env_pass` に足してから打ち直す |
| `run_step` | 出力を文字に直せない | 実行環境の文字コードで読めない出力 | 起きない（出力を読まない） | — | — | — |
| `steps_passed`・`env_pass` | `env_pass` を読めない | 本番の `.ndf/release.json` が無い・キーが無い | キーの有無 | 既定値で続ける（空。列 `test_command` が真の変数だけを渡す） | 手順が失敗すれば、上の行の文 | 本番ブランチの `env_pass` に足して打ち直す |
| `env_pass` | 値の形が違う | 配列でない・`*` を含む・名前の形に合わない要素 | 型と形の確かめ | 既定値で続ける（形の違う要素を除く） | 無し（スキーマの検査が本番ブランチへのマージの前に止める） | 同上 |
| `_span` | 本番ブランチの参照を解決できない（`base`） | 取得の後に参照が無い | `rev_parse_all` の `GitError` | 止める（今の `base` の参照の解決の失敗と同じ扱い） | 今と同じ | 取得をやり直して打ち直す |

### 既存の部品の再利用

| 変える関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `step_env` の絞り込み | `testing.slots.allowed_env` | `grep -n 'def allowed_env' plugins/ndf/src/ndf/testing/slots.py` | 列 `test_command` が真の名前を残す部分だけ使う（`allow` は渡さない）。`allow` の `*` は前方一致なので、`env_pass` の完全一致は `step_env` で足す |
| `env_pass` の読み込み | `ndf_settings.load_at`（コミットの設定を 1 回の起動で読む）と `ndf_settings.load`（作業場所の設定） | `grep -n 'def load_at\|def load' plugins/ndf/src/ndf/domains/release/ndf_settings.py` | 使う。`trunk` と `--prs` はすでに読んだ結果の `raw` から取り出し、git を呼び直さない |
| `rev_parse_all` | `Git.rev_parse`（`--verify --quiet --end-of-options` で 1 つの参照を解決する） | `grep -n 'def rev_parse' plugins/ndf/src/ndf/adapters/git.py` と、git 2.53.0 での実測（下の表） | 完全な SHA かの検証だけを共有する。`--verify` は参照を 1 つしか受けないので、引数を変えて新設する |

`git rev-parse` に参照を 2 つ渡したときの振る舞いを、git 2.53.0 で確かめた結果は次のとおりである。`rev_parse_all` は表の 4 行目の形（`--revs-only --end-of-options`）を使い、出力の行数と形で失敗を見分ける。

| 引数 | 終了コード | 標準出力 |
| --- | --- | --- |
| `--verify A^{commit} B^{commit}` | 128 | 無し（「Needed a single revision」） |
| `--end-of-options A^{commit} B^{commit}`（`--verify` を外しただけ） | 0 | `--end-of-options` の行と SHA 2 行。SHA の列として扱えない |
| `A^{commit} 無い参照^{commit} B^{commit}` | 128 | 解決できた分の SHA と、解決できない参照の文字列が途中まで出る |
| `--revs-only --end-of-options A^{commit} B^{commit}` | 0 | SHA 2 行（引数の順） |
| `--revs-only --end-of-options A^{commit} 無い参照^{commit}` | 0 | SHA 1 行だけ。解決できない参照は黙って落ちる |
| `--revs-only --end-of-options -x^{commit} B^{commit}`（`-` で始まる参照） | 0 | 何も出ない |

表の最後の 2 行のとおり、終了コードが 0 でも参照が落ちることがあるので、行数が渡した参照の数と同じであることと、各行が完全な SHA であることを必ず確かめる。

### 単体テストの観点

テストは `plugins/ndf/tests/domains/release/test_release_steps_cli.py` に置く。`run_step`・`run_steps` のシグネチャが変わるので、旧いシグネチャで `run_step` を直接呼ぶ `test_release_files.py` と、旧いシグネチャの差し替え関数を使う `test_release_assemble.py`・`test_release_assemble_pulls.py` も直す。差し替え関数は 4 つ目の引数で受けた `passed` を記録し、方式ごとに本番の `env_pass` が渡ったことを確かめる。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `step_env` | 列 `test_command` が真の変数（`HOME`・`PATH`・`LC_ALL` など）と、`passed` の `NODE_EXTRA_CA_CERTS` が渡る | `passed` が空なら、列 `test_command` が真の変数だけ | `REDMINE_API_KEY`・`NPM_TOKEN`・表に無い資格情報は `passed` に無ければ渡らない。`passed` の `NPM_*` は `NPM_TOKEN` を許さない。`GH_TOKEN`・`GIT_CONFIG_COUNT` は `passed` に載せても渡らない |
| `rev_parse_all` | 2 つの参照が引数の順の SHA 2 行になる | 無し | 無い参照・`-` で始まる参照を混ぜると、終了コードが 0 でも行数が足りず `GitError` になる。`git` の出力に `--end-of-options` の行が混ざる形を使わない |
| `collect`（承認資料の収集） | `trunk`・`base` で、`_span` が `_Span` を返すようになっても、今と同じ資料が集まる（今のテストのまま通る） | 無し | 無し |
| `steps_passed`・`_span`・リリースの組み立て | 4 つの方式で、本番の固定した SHA の `env_pass` が手順に渡る（差し替えた `run_step` が受けた `passed` で確かめる）。`trunk` と `--prs` で git の起動が今と同じ数 | `units`・`base` で設定の手順が段階に無ければ、git の起動が増えない。`base` で、組み立ての途中に本番ブランチの参照を別のコミットへ動かしても、開始時の SHA の `env_pass` が渡る | `units`・`base` で、組み立ての作業場所の `env_pass` にだけ足した変数は渡らない。本番の `test.env_allow` にだけ載せた変数（`NPM_*` を含む）は渡らない |
| `run_step`（失敗の文） | 3 つの失敗の経路で、文が手順の名前・失敗の種類・終了コードか秒数・固定の案内だけになる | 無し | `subprocess.run` を差し替え、秘密の値を含む `OSError`・`TimeoutExpired` を送出させても、`StepFailed` の文・`__cause__`・`__context__` に値が無い。`subprocess.run` に渡る `stdout`・`stderr` が `DEVNULL` で、`text` を指定しない |
| `env_pass` | 渡した設定の `raw` の値を返し、git を呼ばない | 無し | キーが無いときは空。`*` を含む要素と名前の形に合わない要素を除く |

## 手順書（`issue-trackers.md`・`relay.md`・`relay-background.md`・`release-steps.md`）

満たす決定: 決定 1・2・3

分け方の理由: 手順書は関数を持たないので、直す中身だけを書く。設計書の構成要素の表の行に対応する。

| ファイル | 直す中身 | 決定 |
| --- | --- | --- |
| `skills/development-workflow/references/issue-trackers.md` | 「ラッパーを通さずに会話を始める」と「次のプロセスは API キーを持たない」を、「キーを入れたシェルから始めれば、ラッパーの会話・レーン・作業を任せた AI でもチケットを読み書きできる」に書き直す。キーがあっても、書き込んでよいのは共通原則 C8（GitHub Issues と `issues.primary` で設定した課題管理を除く外部の課題管理への書き込みは、人の承認が要る）を満たすときだけだと書く | 1 |
| `skills/development-workflow/references/relay.md`・`relay-background.md` | 接続と承認待ちの案内を、`ndf relay ls` の各行の `attach` を打つ形に書き直す。自分で `tmux attach` を打つと端末の環境がサーバーへ送られることを書く | 2 |
| `skills/release/references/release-steps.md` | 「資格情報を使う処理」の節を足す。リリースの手順には、どの組み立て方式でも資格情報が環境変数で渡らないこと。社内 CA の指定や認証情報を含まないプロキシの指定（`NO_PROXY`、ユーザー名とパスワードを含まない `HTTPS_PROXY`）など非機密の設定は、本番ブランチの `.ndf/release.json` の `env_pass` に名前を 1 つずつ足せば渡ること（`*` は使えない。`test.env_allow` の名前は渡らない）。プロキシの URL のように、組み立てを動かす環境によっては値に認証情報が入る変数名は、`env_pass` に書かないこと（NDF は名前が一致すれば値をそのまま渡し、値の中身は確かめない）。手順が失敗したときの停止の理由には出力が載らない。原因を手元で確かめるのは、資格情報も外部への書き込みも伴わないと確かめた手順だけにし、`env -i` でテストのコマンドに要る変数と `env_pass` の変数だけを渡して、組み立てと同じく絞った環境で打つこと。公開や認証を伴う処理は、通常のシェルで打ち直さず、承認を経た CI で確かめること。公開やトークンを使う確かめは、版上げの PR のマージ後に本番の SHA で動く CI のワークフローに置くこと。`env_pass` には資格情報を書かないこと（NDF は値を見て見分けない）。手順は `HOME` のファイルの資格情報を読めるので、組み立てで流す手順にファイルの資格情報を使わせないこと。手順は設定に書いた順に流れ、`writes` の外を変えた手順があればコミットとパッチの作成の前に止まること（今と同じ）を書く | 3 |
