# 中継: macOS でも子を止めて切り替え、Keychain のロックと消えた作業ディレクトリを原因どおりに案内する

この文書は、macOS で中継（`ndf relay`）とエントリポイントが失敗するときの扱いを 3 つ決める。

- ラッパー（`ndf relay run`）が子の claude を強制終了するとき、終わりを待つ間は擬似端末のマスター側を読み捨て、macOS でも `relay.child-exit` の秒のうちに子の終わりを確かめる
- `ndf relay account add` が Keychain の項目を見つけられず、claude が資格情報を予備のファイルへ置いていたときは、既定の Keychain のロックを確かめる。ロックされていれば、そのパスを付けた `security unlock-keychain` での解除を案内する
- プラグインの `bin/ndf` とランチャー（`~/.local/bin/ndf`）は、最初に作業ディレクトリを確かめる。読めなければ、消えたパスを出して停止理由 `precondition`（終了コード 3）で止まる

この文書は、上の 3 つの手順・常に成り立つ条件と、そう決めた理由を残す。

| 何を読むか | 正本 |
| --- | --- |
| 利用者が子の止め方とロックの案内をどう読むか | `plugins/ndf/skills/development-workflow/references/relay.md` |
| ラッパーの本体の契約（セグメント・`log.jsonl`・`run` の終了コード） | [ndf-relay-segment-restart.md](ndf-relay-segment-restart.md) |
| ラッパーが子を起動できないときの止まり方（relay の中の作業ディレクトリの確かめ） | [ndf-relay-launch-failure.md](ndf-relay-launch-failure.md) |
| 登録済みアカウントの子の起動の関所と使用の届け | [ndf-relay-account-config-dir.md](ndf-relay-account-config-dir.md) |
| ランチャーが導入を探して `bin/ndf` を呼ぶ仕組み | [ndf-cli-launcher-and-self-install.md](ndf-cli-launcher-and-self-install.md) |
| 停止理由の種類と終了コード | `plugins/ndf/contracts/causes/`・`plugins/ndf/contracts/facts/exit-codes.json` |

## 概要

**例 1: macOS で、子の claude が `ndf-next` のブロックを出した。**

| 順 | 起きること |
| ---: | --- |
| 1 | ラッパーが切り替え（`switch`）を選び、今の子を止める手順（`_stop_child`）を呼ぶ |
| 2 | 子を止める手順は、子へ強制終了のシグナルを送り、終わりを待つ間、擬似端末のマスター側を読んで捨てる |
| 3 | 子は残った出力を読まれて終わる。ラッパーは次のセグメントの子を起動する |

**例 2: SSH で macOS に入ったセッションで `ndf relay account add <名前> --code -` を打った。ログインキーチェーンはロックされている。**

| 順 | 起きること |
| ---: | --- |
| 1 | claude はロックのため Keychain に書けず、資格情報を設定ディレクトリの予備のファイル（`.credentials.json`）へ置く |
| 2 | ndf が Keychain の項目を読むと、項目が無い |
| 3 | 予備のファイルがあるので、ndf は既定の Keychain のパスを引き、`security show-keychain-info <パス>` でロックを確かめる |
| 4 | 終了コード 36（ロック）なので、「Keychain（<パス>）がロックされている（SSH のセッションでは自動で解除されない）。security unlock-keychain <パス> で解除してから ndf relay account add <名前> をやり直す」で止まる |

**例 3: 作業ディレクトリを消した後に `ndf relay run` を打った。**

| エントリポイント | 出るもの |
| --- | --- |
| プラグインの `bin/ndf` | 結果 JSON 1 行（`status: stopped`・`cause.kind: precondition`・`summary` は「作業ディレクトリ <PWD の値> が無い。在るディレクトリへ移ってから実行し直す」）と、同じ文の標準エラー。終了コード 3 |
| ランチャー | 標準エラーに `ndf: 作業ディレクトリ <PWD の値> が無い。在るディレクトリへ移ってから実行し直す` の 1 行。終了コード 3 |

**コンテキストは 2 つに分かれる。** 子の停止と Keychain のロックの確かめは中継（`ndf-relay`）の中で閉じる。作業ディレクトリの確かめは、`python -m ndf` が動く前のエントリポイント（`bin/ndf` とランチャー）が持つ。

### 構成要素と責務

| 要素 | 責務 |
| --- | --- |
| 子を止める手順（`plugins/ndf/src/ndf/domains/relay/child_reap.py` の `reap_child`） | 擬似端末の子を強制終了し、待つ間マスター側を読み捨てて終わりを確かめる。relay のほかのモジュールを読まない |
| ラッパーの子の停止（`wrapper_stop.py` の `StopSteps._stop_child`） | 期限（既定は今から `relay.child-exit` の秒）を決め、ラッパーの時計と `tick` で `reap_child` を呼ぶ |
| 起動の関所の子の停止（`launch_target.py` の `_reaped`） | 関所の子が claude になれなかったとき、`time.monotonic` と 0.05 秒の `tick` で `reap_child` を呼ぶ |
| `security` の呼び出し（`plugins/ndf/src/ndf/adapters/keychain.py` の `keychain_info`・`default_keychain_path`） | `security show-keychain-info <パス>` の終了コードを結果の種類にする。既定の Keychain のパスを引く |
| ロックの確かめ（`account_files.py` の `keychain_locked`） | 既定の Keychain がロックされていればそのパスを返し、確かめられなければ None を返す |
| 途中の項目の読み取り（`account_login.py` の `_read_pending_item`） | 項目が無く予備のファイルがあるときだけ、ロックを確かめる |
| 失敗の文（`account_register.py` の `keychain_failure`） | `security` の結果の種類から利用者への文を組む。ロックの文は、ロックを確かめた Keychain のパスがあるかで分ける |
| 消えた作業ディレクトリの文（`plugins/ndf/cli/src/ndf_cli/cwd_missing.py` の `label`・`message`） | 表示（`PWD` か「（不明）」）と案内の文を 1 か所で持つ。標準ライブラリだけを読む |
| `bin/ndf` の最初の確かめ | uv を探す前に `pwd -P` を打ち、失敗したら `start.py` の `emit_cwd_missing` で止まる |
| `plugins/ndf/bin/start.py` の `emit_cwd_missing` | `cwd_missing.py` をファイルから直に読み、結果 JSON を出して終了コードの表の `precondition` の値を返す |
| ランチャーの `main`（`plugins/ndf/cli/src/ndf_cli/launch.py`） | 導入を探す前に `Path.cwd()` を確かめ、読めなければ 1 行を出して 3 を返す |

## 用語

ラッパー・ランチャー・セグメント・停止理由・結果 JSON は、用語集（`.ndf/glossary.json` の `document` が指す [docs/glossary.md](../glossary.md)）のコンテキスト `ndf-relay`・`ndf-durable`・`ndf-workflow` の語のまま使う。
この文書だけで使う語は次のとおりである。

| 語 | この文書での意味 |
| --- | --- |
| 子 | ラッパーが擬似端末の下で起動した claude のプロセス |
| マスター側 | 擬似端末のうちラッパーが持つ側の fd（`child.fd`）。子の出力はここから読める |
| 起動の関所 | 登録したアカウントで子を起動するとき、子が claude になれたかを確かめてから使用の届けを開ける手順（`launch_target.spawn`） |
| 予備のファイル | claude が Keychain に書けないときに設定ディレクトリへ置く資格情報のファイル（`.credentials.json`） |
| 最後の確かめの猶予 | 子を止める期限を過ぎたと分かった後、偽を返す前に確かめを続ける `2 × tick` 秒 |

## 背景

3 つの不具合は、macOS の実機で、Linux の CI では通っていた振る舞いとして見つかった（#5329・#5326・#5330。まとめは #5331）。根本原因は次のとおりである。

| 部分 | 根本原因 |
| --- | --- |
| 子の停止 | macOS では、終わるプロセスが端末を閉じるとき、端末に残った出力がマスター側で読まれるのを待つ。マスター側を読む者がいないと、SIGKILL の後も子は終了の途中（`ps` の状態 `?Es`）に残り、`isalive()` が真のままになる。Linux の擬似端末は閉じるときに出力を待たない。再現では、止めた後に何もしないと 5 秒を過ぎても終わらず、マスター側を読み続けると 0.00 秒、fd を閉じると 0.21 秒で終わった |
| Keychain のロック | ロックの下では claude が Keychain に書けず、資格情報を予備のファイルへ置く。ndf が読むときには項目が本当に無いので、「項目が無い」の分岐を通り、claude の更新を案内していた。`security` が誤って「項目が無い」を返すのではない |
| 消えた作業ディレクトリ | relay の中の確かめ（[ndf-relay-launch-failure.md](ndf-relay-launch-failure.md)）は `python -m ndf` が動いた後にある。手前の `bin/ndf` は `uv sync` が作業ディレクトリを読めずに失敗し、依存の同期の失敗（`deps_missing`・終了コード 69・「ネットワークを確かめる」）として出していた。ランチャーは `Path.cwd()` の `FileNotFoundError` のトレースバックで終わっていた |

作業ディレクトリが読めないのは macOS に限らない。`getcwd(3)` はパスの要素が無くなっていると `ENOENT` で失敗し、Linux でも同じである。

## 対象範囲

含む:

- 擬似端末の子を強制終了して終わりを確かめる手順（ラッパーの子の停止と、起動の関所の子の停止）
- `account add` の途中の項目が無く予備のファイルがあるときの、Keychain のロックの確かめと案内の文
- Keychain のロックの文（`account add` と `account remove` で共通）
- `bin/ndf` とランチャーが、作業ディレクトリが読めないときに止まる形。サブコマンドによらず同じに止まる

含まない:

- Keychain のロックを ndf が解除すること。解除には利用者のパスワードが要り、利用者が打つ
- 項目が無い経路以外（登録の続き・`account remove`）で、ロックされた Keychain を探すこと
- 消えた作業ディレクトリでのメインディレクトリなどへの逃がし。止まって案内するだけにする
- `bin/start.py` を venv の python で直に打ったときの `ImportError`。利用者が打つ経路ではない（`bin/ndf` が `PYTHONPATH` を渡す）

## 仕様

### 集約

| 集約 | 持つもの |
| --- | --- |
| 子を止める手順（`reap_child`） | 強制終了・マスター側の読み捨て・期限と最後の確かめの猶予。ラッパーと起動の関所の 2 か所はこの 1 つを呼び、自分では待たない |
| 失敗の文（`keychain_failure`） | `security` の結果の種類ごとの文。ロックの文はここの 1 か所（`_locked_failure`）にある |
| 消えた作業ディレクトリの文（`ndf_cli.cwd_missing`） | 表示と案内の文。`bin/ndf`（`start.py` 経由）とランチャーの両方がここを読む |

### 子を止める手順

`reap_child(child, deadline, clock, tick) -> bool` は、子の終わりを確かめたら真、最後の確かめの猶予が尽きても子が生きていれば偽を返す。

```mermaid
flowchart TD
  S["呼ばれる"] --> A0{"子が生きている"}
  A0 -->|いいえ| OK["真"]
  A0 -->|はい| T["強制終了<br/>terminate(force=True)"]
  T -->|真| OK
  T -->|偽| A1{"子が生きている"}
  A1 -->|いいえ| OK
  A1 -->|はい| D["マスター側を最大 tick 秒待ち<br/>読めた分を捨てる"]
  D --> A2{"子が生きている"}
  A2 -->|いいえ| OK
  A2 -->|はい| L{"期限か猶予の<br/>期限を過ぎた"}
  L -->|いいえ| D
  L -->|"期限を過ぎた<br/>（初めて）"| G["猶予の期限を<br/>今 + 2 × tick にする"]
  G --> D
  L -->|"猶予の期限を過ぎた"| NG["偽"]
```

- **強制終了の間の待ち**: ptyprocess の `terminate(force=True)` はシグナル（SIGHUP・SIGCONT・SIGINT・SIGKILL）の間に `delayafterterminate` の秒を眠る。呼ぶ間だけ `min(元の値, max(0, 残りの秒) / 4)` に縮め、終われば戻す。期限を過ぎていれば待たずに 4 つを送る。属性の無い子はそのまま打つ
- **読み捨て**: マスター側を `select` で最大 `max(0, min(tick, 期限までの残り))` 秒待ち、読めたら 1 回に最大 65,536 バイト（`DRAIN_BYTES`）を読んで捨てる。読んだ分は端末へも画面の記録（`Section.screen`）へも渡さない
- **読めなくなった後**: EOF・`EIO`・閉じた fd・-1 の fd を受けたら、以後は fd を `select` に渡さず、同じ秒だけ眠って `isalive()` を見る。`fd` の属性が無い子も眠って待つ。EOF の後の fd は `select` がすぐ返るためである
- **最後の確かめの猶予**: 期限を過ぎたと分かった時刻に `2 × tick` を足した時刻まで、期限の前と同じ確かめを続ける。回数ではなく時刻で区切る。読めるデータか EOF があると `select` が待たずに返り、回数では子が終わったと観測できる前に使い切りうるためである。期限を既に過ぎてから呼ばれても（ラッパーの見回りが古い子を `stop_by` を過ぎてから止める場合）、一度も読まずに偽を返すことは無い
- **返る時刻**: 遅くとも、期限を過ぎたと分かった時刻から `2 × tick` 秒後（起動の関所では 0.1 秒後）の頃に返る
- fd は閉じない。`Section.child.fd` が閉じた fd を指したまま残る状態を作らない

| 呼び手 | 期限 | 時計 | `tick` | 偽のときの扱い |
| --- | --- | --- | --- | --- |
| ラッパーの子の停止（`_stop_child`） | 引数の `deadline`。無ければ今から `relay.child-exit` の秒 | ラッパーの `clock` | 設定の `tick` | 停止理由 `refused`・`子（pid N）を強制終了しても 5 秒のうちに終わらない。次の子を起動せずに止める`（`CHILD_ALIVE`） |
| 起動の関所の子の停止（`_reaped`） | 今から `relay.child-exit` の秒 | `time.monotonic` | 0.05 | 使用の届けを残して `ChildLeft`。ラッパーは上と同じ `CHILD_ALIVE` で止まる |

起動の関所は、子が claude になれなかったときと、claude を実行する前に使用の届けへ子のプロセス ID を書けなかったときに子を止める。

ドメインイベントの順は次のとおりである。止めると決めた（`ndf-next` のブロック・回答の受け渡し・設定の変更・起動の関所の失敗）→ シグナルを送った → 終わりを確かめた → 次の子を起動した。
終わりを確かめられなければ、次の子を起動せずに止まる。

### Keychain のロックの確かめ

`_read_pending_item` は、途中の項目の読み取りが失敗したとき、次の順で文を決める。

| 条件 | 文 |
| --- | --- |
| 項目が無く（`not_found`）、予備のファイルがあり、`keychain_locked()` がパスを返した | ロックの文（パスあり。下の表） |
| 項目が無く、予備のファイルがあり、`keychain_locked()` が None | 「claude がこの設定ディレクトリの資格情報を Keychain に置かなかった（claude が Keychain に書けなかった）。claude を更新してから ndf relay account add <名前> をやり直す」 |
| 項目が無く、予備のファイルが無い | 上の文から「（claude が Keychain に書けなかった）」を除いた文。ロックを確かめない（`security` を打たない） |
| 読み取りがほかの種類で失敗した | `keychain_failure` の種類ごとの文。読み取りが直接 `locked` を返せば、ロックの文（パスなし） |

`keychain_locked()` は引数を取らない（`security` の 2 つのコマンドはどちらも環境変数を使わない）。

1. 呼んだ時刻に `relay.keychain` の秒（10 秒）を足した時刻を期限にする
2. `default_keychain_path(10 秒, relay.keychain-recheck の秒)` で既定の Keychain のパスを引く（`security default-keychain -d user`）。引けなければ None
3. 期限までの残りが 0 以下なら、`show-keychain-info` を打たずに None
4. `keychain_info(パス, 残りの秒)` が `locked`（終了コード 36）ならそのパス、ほかの結果（0・起動できない・時間切れ・ほかの終了コード）なら None

`security` の起動は、そのプロセスで既定の Keychain のパスを引けていなければ 2 回、引けていれば 1 回である。前の失敗から `relay.keychain-recheck` の秒が過ぎていなければ、パスを引かず 0 回で None になる。

ロックの文は 2 つある。どちらも `ndf relay account <add か remove> <名前> をやり直す` で終える。パスは `shlex.quote` で囲む。

| 場面 | 文 |
| --- | --- |
| 予備のファイルの経路で、既定の Keychain のロックを確かめた | `Keychain（<パス>）がロックされている（SSH のセッションでは自動で解除されない）。security unlock-keychain <パス> で解除してから ndf relay account add <名前> をやり直す` |
| 項目の読み取り・書き込み・削除が直接 `locked` を返した | `Keychain がロックされている（SSH のセッションでは自動で解除されない）。資格情報を置く Keychain を security unlock-keychain <Keychain のファイル> で解除してから ndf relay account <add か remove> <名前> をやり直す（検索の対象の Keychain は security list-keychains で一覧できる）` |

停止理由の種類はどちらも `precondition`（終了コード 3）である。

### 消えた作業ディレクトリ

```mermaid
flowchart TD
  B["bin/ndf"] --> P{"pwd -P が通る"}
  P -->|はい| U["今と同じに uv を探し<br/>依存を用意する"]
  P -->|いいえ| E["start.emit_cwd_missing<br/>結果 JSON・終了コード 3"]
  L["ランチャーの main"] --> C{"Path.cwd() が通る"}
  C -->|はい| S["今と同じに導入を探す"]
  C -->|いいえ| O["ndf: の 1 行・終了コード 3<br/>導入を探さない"]
```

- `bin/ndf` は、プラグインの根と `plugin.json` を読んだ直後、uv を探す前に `pwd -P` を打つ。`pwd -P` は OS の `getcwd` を打つので、消えたディレクトリで失敗し、同じ名前で作り直したディレクトリでは通る
- 失敗したら、シェル関数 `stop_cwd_missing` が `python3 -I` で `start.emit_cwd_missing(os.environ)` を呼び、その終了コードで `exit` する。依存の欠けで止まる `stop_deps_missing` と同じく、共通のシェル関数 `stop_with_start` を通る。`-I` で呼び出し元のディレクトリ・`PYTHONPATH`・利用者の site を import の探索先に入れない
- `emit_cwd_missing` は `cli/src/ndf_cli/cwd_missing.py` をファイルから直に読む（`bin/ndf` は依存の環境を用意する前に動き、ランチャーのパッケージを import できないため）
- ランチャーは、導入を探す範囲（プロジェクトのスコープの導入・`.claude/settings.local.json`・Codex の信頼）を作業ディレクトリで決める。作業ディレクトリが読めないまま探すと、ふだんと違う導入を選びうるので、探さずに止まる
- 表示は `PWD` が `/` で始まればその値、無いか相対なら「（不明）」である。シェルは `PWD` を読み分けない
- 権限が無いために作業ディレクトリが読めない場合も「無い」と出す。利用者の手当ては「在る・読めるディレクトリへ移る」で同じである
- `bin/ndf` を相対パスで打つと、消えた作業ディレクトリではシェルがファイルを見つけられず、このファイルに届かない

### 常に成り立つ条件

| # | 条件 |
| --- | --- |
| I1 | 擬似端末の子を強制終了して終わりを待つ手順は `reap_child` の 1 つで、ラッパーの子の停止と起動の関所の子の停止はどちらもこれを呼ぶ |
| I2 | `reap_child` が真を返したとき、子の `isalive()` は偽である。偽を返すのは、最後の確かめの猶予が尽きた後の `isalive()` も真だったときだけである |
| I3 | `reap_child` は、期限を過ぎてから呼ばれても、偽を返す前にマスター側を読む |
| I4 | `select`・`delayafterterminate` に負の秒を渡さない |
| I5 | 読み捨てた子の出力は、端末へも画面の記録へも渡さない。マスター側の fd は閉じない |
| I6 | 子を止めた結果（止めたか・止まらなかったときの停止理由 `CHILD_ALIVE`）と `relay.child-exit` の秒（5 秒）は、読み捨てを持たない手順と同じである |
| I7 | ロックを確かめるのは、途中の項目が無く予備のファイルがあるときだけである。成功の経路と予備のファイルが無い経路では `security` を足さない |
| I8 | ロックの文がパスを名指すのは、`show-keychain-info` が終了コード 36 を返した Keychain だけである。確かめていない経路では解除する Keychain を断定しない |
| I9 | ロックの確かめの 2 つの `security` の待ちは、合わせて `relay.keychain` の秒（10 秒）までである |
| I10 | 作業ディレクトリが読めないとき、`bin/ndf` とランチャーは依存の同期と導入の探索の前に止まり、「ネットワークを確かめる」もトレースバックも出さない |
| I11 | 作業ディレクトリが読めるとき、`bin/ndf` とランチャーの振る舞いは確かめを持たないものと同じである。`uv sync` がネットワークなどで失敗すれば、今と同じ `deps_missing` で止まる |
| I12 | 消えた作業ディレクトリの表示と文は `ndf_cli.cwd_missing` の 1 か所にある |

### 決定と理由

| 決定 | 理由 |
| --- | --- |
| 強制終了の後の待ちの間、マスター側を読み捨てる。fd を閉じる形と `PtyProcess.close(force=True)` は使わない | 再現でマスター側を読むと 0.00 秒で終わった。fd を閉じると `Section.child.fd` が閉じた fd を指したまま残り、同じ fd を `select` に渡す経路をすべて確かめ直す費用が要る。`close(force=True)` は終わらなければ例外を投げ、待ちを期限に収められない。ptyprocess を替えても、候補の pexpect は同じ ptyprocess の上で同じ止め方をするので直らない |
| 子を止める手順を `child_reap` の 1 つにし、ラッパーと起動の関所の両方から呼ぶ | 同じ原因が 2 か所にあり、片方だけを直すと別の場面で同じ不具合が戻る。`child_reap` を `wrapper_stop` に置かないのは、`launch_target` が `wrapper_stop` を import すると `wrapper_stop` → `wrapper_launch` → `launch_target` の輪になるためである |
| 最後の確かめの猶予を回数ではなく時刻で区切る | 読めるデータか EOF があると `select` がすぐ返り、回数では終わりを観測する前に使い切りうる |
| ロックの確かめを、項目が無く予備のファイルがある失敗の経路だけに置く | claude が予備のファイルへ逃がす代表の原因がロックである。成功の経路に `security` の起動を足さない。SSH のセッションかどうかで推す形は採らない（SSH でも解除済みなら書け、GUI でもロックされうる） |
| `show-keychain-info` には既定の Keychain のパスを必ず渡す | パスを省くと `Keychain "<NULL>"` と出て終了コード 0 を返し、既定の Keychain のロックを見たとは読めない |
| ロックの確かめの待ちを `relay.keychain`（10 秒）にし、`relay.keychain-prompt`（120 秒）を使わない | 登録を続けられないと分かった後の診断で、利用者の操作を待たない。120 秒を使うと、案内が出るまで最大 120 秒待たせる |
| ロックの文で、確かめた Keychain だけをパスで名指す | `security unlock-keychain` は引数を省くと既定の Keychain を解除する。直接ロックを返す経路では、ロックされた Keychain が既定のものとは限らない。その経路で Keychain ごとに `show-keychain-info` を打つと、起動が Keychain の数だけ増える |
| `bin/ndf` は uv を探す前に作業ディレクトリを確かめる。`uv sync` の出力の文で理由を分ける形は採らない | uv のバージョンで文が変わり、依存のファイルが無い場合とも区別できない。プラグインの根へ移ってから続ける形は、`relay run` 以外のサブコマンドを別のリポジトリで黙って動かす |
| ランチャーは導入を探さずに 1 行で止まる | 作業ディレクトリが無いまま探すとふだんと違う導入を選びうる。選んだ `bin/ndf` も同じ理由で止まる。ランチャーのほかの停止も標準エラーの 1 行と終了コード 3 である |
| 消えた作業ディレクトリの表示と文をランチャーのパッケージの `cwd_missing.py` に置き、`start.py` はそのファイルを直に読む | ランチャーはプラグインを import できず、`bin/ndf` は依存の環境の前に動く。標準ライブラリだけのファイルを 1 つ置けば、両方が同じ文を使える |

## データ・設定

| 項目 | 形 |
| --- | --- |
| `relay.child-exit` | 5 秒。子の終わりを確かめるまで待つ上限。読み手は `launch_target`・`wrapper_launch`・`wrapper_stop` |
| `relay.keychain` | 10 秒。利用者の操作なしに `security` を打つ経路（ラッパーの起動の前の確かめ・使用率の取得・登録の失敗の後のロックの確かめ）の待ちの上限 |
| `relay.keychain-recheck` | 60 秒。既定の Keychain のパスを引けなかった後、引き直すまでの間隔。設定の名前は `account_files.RECHECK_LIMIT` が持ち、`account_dir`・`launch_inputs` はそれを参照する。契約（`plugins/ndf/contracts/limits/relay.keychain-recheck.json`）の `read_by` に `ndf.domains.relay.account_files` がある |
| `reap_child` の 1 回の読み捨ての上限 | 65,536 バイト（`child_reap.DRAIN_BYTES`） |
| `bin/ndf` の結果 JSON | `{"tool": "cli", "status": "stopped", "summary": <文>, "items": [], "metrics": {}, "cause": {"kind": "precondition", "detail": <文>}}`。終了コードは `contracts/facts/exit-codes.json` の `precondition` の行（3） |

## 外部連携

| 相手 | 依る振る舞い |
| --- | --- |
| ptyprocess 0.7.0（ISC） | `terminate(force=True)` はシグナルの間に `delayafterterminate` の秒を眠るだけで、マスター側を読まない。止めた後の `isalive()` と `fd` を使う |
| macOS の `security(1)` | `default-keychain -d user` が既定の Keychain のパスを出す。`show-keychain-info <パス>` はロックされていれば終了コード 36 を返す（`adapters/keychain.py` の `_KINDS` が `locked` と読む）。`unlock-keychain` は引数を省くと既定の Keychain を解除する |
| `getcwd(3)` | 作業ディレクトリのパスの要素が無くなっていると `ENOENT` で失敗する。`pwd -P`・`os.getcwd()`・uv はこれで作業ディレクトリを読む |

## エラー処理

| 失敗 | 検出する場所 | 利用者に見える出力と終了コード | 続け方 |
| --- | --- | --- | --- |
| 最後の確かめの猶予の後も子が生きている | `reap_child` の偽 | ラッパーの停止理由 `refused`・`CHILD_ALIVE` の文 | 子を手で止めてから打ち直す |
| 読み捨ての途中で EOF・`EIO`・閉じた fd | `reap_child` の読み捨て | 無し（眠って待つ形へ移る） | 無し |
| 既定の Keychain がロックされている | `keychain_locked` がパスを返した | ロックの文（パスあり）・`precondition`・3 | 利用者が `security unlock-keychain <パス>` を打ってから `account add` をやり直す |
| ロックを確かめられない（パスを引けない・待ちを使い切った・`security` を起動できない・時間切れ・36 でも 0 でもない） | `keychain_locked` が None | 予備のファイルがある「項目が無い」の文（claude の更新を案内） | 文のとおり |
| `bin/ndf` で作業ディレクトリが読めない | `pwd -P` の失敗 | 結果 JSON（`precondition`）と標準エラー・3 | 在るディレクトリへ移って打ち直す |
| `bin/ndf` で `python3` が無い | `stop_cwd_missing` の `python3` | `python3` の誤りとシェルの終了コード（依存の欠けで止まるときと同じ） | 環境を直す |
| ランチャーで作業ディレクトリが読めない | `Path.cwd()` の `OSError` | 標準エラーの 1 行・3 | 在るディレクトリへ移って打ち直す |

## セキュリティ

- ndf も、そのテストも `security unlock-keychain` を打たない。解除には利用者のパスワードが要る
- ロックの確かめは `show-keychain-info` だけで、Keychain の項目の値を読まない。`keychain_info` の結果は値を持たない
- 失敗の文に資格情報の値と `security` の標準エラーを入れない。文に入れるのは Keychain のファイルのパスだけである

## 運用

- 子の止め方とロックの案内の利用者向けの記述は `references/relay.md` にある
- 消えた作業ディレクトリでの停止は、結果 JSON の `cause.kind` が `precondition` で、`summary` が「作業ディレクトリ」で始まる。依存の同期の失敗（`deps_missing`）とは種類で見分けられる

### 未確認・残リスク

- ロックされた Keychain に GUI のセッションで `show-keychain-info` を打ったとき、解除の画面を出すかは確かめていない。期限（10 秒）の内に返らなければ、予備のファイルがある「項目が無い」の文のまま出す
- 偽の子と出力を続ける子での確かめが、ネイティブの claude の終わり方と同じかは、macOS の実機で `ndf-next` のブロックの後に手の `/exit` なしで次のセグメントの子が起動するかで確かめる（リリース後テスト）
- 既定の Keychain が login.keychain でない利用者では、既定の方のロックを見る
- `bin/ndf` のシェルの `pwd -P` の分岐と、本物の擬似端末の子の停止は、常設のテストで縛らない。実装の PR で macOS の手元で、直す前と後に打った結果を残している

## テスト観点

常設のテストは、子のプロセスを起動せず、本物の時間を待たないものだけにする。macOS で落ちる形は、読まれるまで生き続ける偽の子（`os.pipe` の読み口を `fd` に持ち、書き口のデータが読み切られるまで `isalive()` が真）で、OS に依らずに作る。
`clock` と `child_reap.time.sleep` を差し替え、`relay.child-exit` の本物の秒を待たない。

| 観点 | 満たすこと | テスト |
| --- | --- | --- |
| ラッパーの子の停止 | 偽の子を `_stop_child` が期限のうちに止め、真を返すこと。期限を既に過ぎた `deadline` でも、読み捨てて真を返すこと | `tests/domains/relay/test_relay_child_reap.py` |
| 起動の関所の子の停止 | 同じ偽の子を `launch_target._reaped` が止め、真を返すこと（`ChildLeft` にならない） | 同上 |
| 最後の確かめの猶予 | 猶予の間に読めるデータが続いても、子が終わった時点で真を返すこと。最後まで終わらない子は、猶予の期限を過ぎてから偽を返し、それより前には返さないこと。EOF の後は眠って待ち、子が終わった時点で真を返すこと | 同上 |
| 強制終了の間の待ち | 期限を過ぎた `deadline` で呼ぶと `delayafterterminate` が 0 で、呼んだ後は元の値に戻ること。`terminate` で終わった子は読みを待たずに真を返すこと | 同上 |
| 読み捨ての 1 回 | 読めた分を捨てて fd を保つこと。1 回に `DRAIN_BYTES` までしか読まないこと。待ちの間に何も無ければ fd を保つこと。EOF・`EIO`・閉じた fd・-1・`select` の `OSError` で None を返し眠らないこと。fd が None なら待ちの秒だけ眠ること。ほかの例外は外へ出ること | `tests/domains/relay/test_relay_child_reap_drain.py` |
| ロックの案内 | 項目が無く予備のファイルがあり `show-keychain-info` が 36 のとき、文が `security unlock-keychain <確かめたパス>` を含み、claude の更新を案内しないこと | `tests/domains/relay/test_account_register_require_ok.py` |
| ロックでないときの文 | `show-keychain-info` が 0 のとき文が変わらないこと。予備のファイルが無いとき文が変わらず、ロックを確かめないこと。読み取りが直接ロックを返したとき、文が `security unlock-keychain <Keychain のファイル>` と `security list-keychains` を含み、既定の Keychain を断定しないこと（`add`・`remove` の両方） | 同上 |
| ロックを確かめられないとき | `show-keychain-info` がロック以外を返す・既定の Keychain のパスを引けない・パスを引くのに待ちを使い切ったとき None で、文が変わらないこと。`show-keychain-info` に渡す期限がパスを引いた後の残りの秒であること | 同上 |
| `security` の呼び出し | `show-keychain-info <パス>` の終了コードを種類にし、値を持たないこと | `tests/adapters/test_keychain.py` |
| 既存のロックの文 | 直接ロックを返す経路の文が `security unlock-keychain` を含むこと。macOS の登録の偽の環境では、ロックの確かめも実の `security` を打たないこと | `tests/domains/relay/test_account_register_mac.py`・`test_account_cleanup_mac.py`・`tests/support/relay_mac_fakes.py` |
| `bin/ndf` の止まり方 | `start.emit_cwd_missing` を同じプロセスで呼ぶと、終了コード 3・`cause.kind` が `precondition`・`summary` に `PWD` の値を含み「ネットワーク」を含まないこと。`PWD` が無いか相対なら「（不明）」 | `tests/bin/test_start.py` |
| `bin/ndf` の依存の失敗 | 作業ディレクトリが在るときの `uv sync` の失敗は、今と同じ `deps_missing` の結果 JSON 1 行で止まること | 同上 |
| ランチャーの止まり方 | 消えた作業ディレクトリで `main` を呼ぶと、例外を出さずに 3 を返し、導入を探さず、標準エラーの 1 行に `PWD` の値か「（不明）」を含むこと | `tests/domains/entry/test_launcher.py` |
| 退行しない | 既存の relay とランチャーのテストが通ること | `tests/domains/relay/`・`tests/domains/entry/` |
| macOS の実機（リリース後テスト） | ラッパーの下の claude が `ndf-next` のブロックを出すと、手の `/exit` なしに次のセグメントの子へ切り替わること。ロックされた login.keychain の下の `account add` が解除を案内すること。消えた作業ディレクトリで `bin/ndf relay run` とランチャーの `relay run` がパスを出して止まること | 手動 |

`bin/ndf` を子のプロセスで打つテストと、本物の擬似端末の子を起動するテストは置かない。Linux の CI では直す前も通り、戻りを止められないためである。

## 関連リンク

- [ndf-relay-launch-failure.md](ndf-relay-launch-failure.md)（relay の中の作業ディレクトリの確かめ）
- [ndf-relay-segment-restart.md](ndf-relay-segment-restart.md)（ラッパーの本体の契約）
- [ndf-relay-account-config-dir.md](ndf-relay-account-config-dir.md)（起動の関所と使用の届け）
- [ndf-cli-launcher-and-self-install.md](ndf-cli-launcher-and-self-install.md)（ランチャー）
- 手順書: [relay.md](../../plugins/ndf/skills/development-workflow/references/relay.md)
- 課題 [#5331](https://github.com/devbasex/ai-plugins/issues/5331)・[#5329](https://github.com/devbasex/ai-plugins/issues/5329)・[#5326](https://github.com/devbasex/ai-plugins/issues/5326)・[#5330](https://github.com/devbasex/ai-plugins/issues/5330)
