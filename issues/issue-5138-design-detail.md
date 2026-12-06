# #5138 の詳細設計: ラッパーの周りの機能を macOS でも Linux と同じに動かす

設計文書 [issue-5138-design.md](./issue-5138-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。この設計では、新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるため、別ファイルにする（新設する関数は 37 個、シグネチャを変える関数は 9 個）。決定の中身は設計文書にあり、ここには書かない。

この文書の「決定 <数>」は設計文書の「決定の記録」の番号、「I<数>」は設計文書の「不変条件」の番号、「STD<数>」「PRD<数>」「LIB<数>」は設計文書の「外部の調査」の番号である。

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
plugins/ndf/
├── src/ndf/
│   ├── adapters/
│   │   └── keychain.py *               # security コマンドで項目を読む・書く・消す
│   └── domains/relay/
│       ├── procinfo.py *               # psutil でプロセスの情報を読む
│       ├── notice.py                   # ラッパーの子の判定
│       ├── observe.py                  # シェルの数
│       ├── hub.py                      # 子の一覧の共有
│       ├── cli.py                      # 作業ディレクトリの表示
│       ├── account_choice.py           # 一時ファイルの掃除
│       ├── account_files.py            # 資格情報の保存先の選択
│       ├── account_dir.py              # 起動の前の確かめ
│       ├── account_login.py            # 登録（ログイン・確定・捨てる）
│       ├── account_register.py         # 登録の確定
│       ├── account_registry.py         # 設定ディレクトリの文字列・削除
│       ├── session_env.py              # 子の環境（外す環境変数）
│       ├── accounts.py                 # 使用率の取得とトークンの更新
│       ├── cli_account.py              # account remove の結果
│       └── launch_inputs.py            # 判定のキャッシュ
└── contracts/
    ├── domains/env.json                # 子へ渡さない環境変数
    └── limits/
        ├── relay.keychain.json *
        ├── relay.keychain-prompt.json *
        └── relay.keychain-recheck.json *
```

依存の向き: `notice`・`observe`・`hub`・`cli`・`account_choice` は `procinfo` だけに頼り、`procinfo` は psutil だけに頼る。資格情報は `account_dir`・`accounts`・`account_login`・`account_register`・`launch_inputs` → `account_files` → `adapters/keychain` の一方向である。`keychain` は `security` コマンドと標準ライブラリだけに頼る。`account_files` は今と同じく `account_registry` を使い、`account_registry` は `account_files` を使わない。循環は無い。型の関係の図は設計文書に無く、ここでも描かない。

| パス | 種類 | 役割 | 依存する先 | モジュール | 新設・変更する関数 |
| --- | --- | --- | --- | --- | --- |
| `domains/relay/procinfo.py` | 新設 | プロセスの親子・名前・実行ファイル・起動引数・作業ディレクトリを OS によらず読む | psutil | `procinfo` | `is_claude_name`・`parent_and_claude`・`is_claude`・`children_map`・`args`・`cwd_label`・`sweep_cmdlines`・`Sweep`・`shuts_out_others`・`owner_only` |
| `domains/relay/notice.py` | 変更 | ラッパーの子かを判定する | `procinfo` | `notice` | `first_claude`・`position`（`info` の型）。`_parent_and_name` を削除 |
| `domains/relay/observe.py` | 変更 | レーンのシェルの数を数える | `procinfo` | `observe` | `live_shells`・`_is_conductor`（新設）。`process_children`・`_parent_of`・`_args` を削除 |
| `domains/relay/hub.py` | 変更 | 子の一覧を読み直しごとに 1 度だけ組む | `procinfo` | `hub` | 呼ぶ先を `procinfo.children_map` へ替えるだけ（関数の仕様に書かない） |
| `domains/relay/cli.py` | 変更 | 消えた作業ディレクトリの表示を出す | `procinfo` | `cli` | `_cwd`。定数 `PROC_CWD`・`DELETED_SUFFIX` を削除 |
| `domains/relay/account_choice.py` | 変更 | 一時ファイルの残りを消す | `procinfo` | `account_choice` | `_sweep`・`_cmdlines`・`_blocked`（新設）。`_cmdline` を削除 |
| `adapters/keychain.py` | 新設 | `security` コマンドで Keychain の項目を読み書きし、結果を種類へ分ける | 標準ライブラリ | `keychain` | `Result`・`service_name`・`account_name`・`default_keychain_path`・`reset_default_keychain_path`・`read`・`write`・`delete`・`exists`・`line_fits`・`_login_name`・`_run`・`_kind` |
| `domains/relay/account_files.py` | 変更 | 資格情報の保存先を OS で選び、読む・置き換える・移す・消す | `keychain`・`account_registry` | `account_files` | `Target`・`keeps_in_keychain`・`check_target`・`read_auth`・`replace_auth`・`apply_pending`・`pending_safe`・`pending_seal`・`item_read`・`item_write`・`item_delete`・`item_absent`・`_guard`・`_shared_services` |
| `domains/relay/account_dir.py` | 変更 | 起動の前に資格情報と設定を確かめる | `account_files` | `account_dir` | `_check_credentials`・`check_account`・`credential_stamps`（新設）・`_probe_stamps`・`_where` |
| `domains/relay/launch_inputs.py` | 変更 | 起動の前の確かめの結果を使い回す | `account_files`・`account_dir` | `launch_inputs` | `LaunchCache`・`Reader._probe`・`_recheck_due`（新設） |
| `domains/relay/account_registry.py` | 変更 | 設定ディレクトリの文字列を 1 か所で決め、登録を外す | — | `account_registry` | `child_config_dir`（新設）・`pending_dir`（`account_login` から移す）・`remove_account`・`Removal` |
| `domains/relay/account_login.py` | 変更 | 登録のログイン・確定の再開・途中の状態を捨てる | `account_files`・`account_register`・`account_registry` | `account_login` | `check_name`・`_start`・`_register`・`_pass_code`・`add`・`discard_pending`・`sweep_pending`・`_discard_expired`・`logout`・`auth_env`・`keychain_failure`（新設）・`check_item`（新設）・`purge_item`（新設）・`_resume`（新設）・`_commit_path`（新設） |
| `domains/relay/account_register.py` | 変更 | 登録の確定で設定ディレクトリを置く | `account_files` | `account_register` | `register_held` |
| `domains/relay/accounts.py` | 変更 | 使用率を取り、トークンを更新する | `account_files` | `accounts` | `_refresh_check`・`_refresh_apply`・`_reread`・`_keep` |
| `domains/relay/cli_account.py` | 変更 | `account remove` の結果を出す | `account_login` | `cli_account` | `_acc_remove` |
| `contracts/domains/env.json` | 変更 | 子へ渡さない環境変数の宣言 | — | — | 行 `CLAUDE_SECURESTORAGE_CONFIG_DIR`（`child: account-only-drop`）と行 `NDF_SHARED_SECURESTORAGE_CONFIG_DIR`（`child: account-set`）を足す。列 `child` の説明に `account-only-drop` を足す |
| `domains/relay/session_env.py` | 変更 | 子の環境を作る | — | `session_env` | `account_env`（`account-only-drop` の変数も外す）・`_account_values`（`NDF_SHARED_SECURESTORAGE_CONFIG_DIR` の値を足す）・`metered_env`（`NDF_SHARED_SECURESTORAGE_CONFIG_DIR` を外し、あれば `CLAUDE_SECURESTORAGE_CONFIG_DIR` へ戻す）。`key_env` は `metered_env` を経由するので変えない |
| `contracts/limits/relay.keychain*.json` | 新設 | `security` の待ちの上限と読み直しの間隔 | — | — | 3 ファイル |

## プロセスの情報の読み取り

満たす決定: 決定 1・2・3、受け入れ条件 1〜6・13・14

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `is_claude_name` | `domains/relay/procinfo.py` | 新設 | `(name: str, exe: str) -> bool` | 名前が `claude` か、実行ファイルのパスの親が `versions` でその親が `claude` なら真 |
| `parent_and_claude` | 同上 | 新設 | `(pid: int) -> Optional[tuple[int, bool]]` | 親の pid と、そのプロセスが claude かを返す。親か名前を読めなければ None |
| `is_claude` | 同上 | 新設 | `(pid: int) -> bool` | `parent_and_claude` の 2 つ目。読めなければ偽 |
| `children_map` | 同上 | 新設 | `() -> Optional[dict[int, list[int]]]` | 親の pid ごとの子の pid（小さい順）を組む。列挙できなければ None |
| `args` | 同上 | 新設 | `(pid: int) -> Optional[list[str]]` | 起動引数。読む間に終わったプロセスは空、権限や ID の不明で読めなければ None |
| `cwd_label` | 同上 | 新設 | `() -> Optional[str]` | 自分の作業ディレクトリのパス（末尾の ` (deleted)` を外す）。読めなければ None |
| `Sweep` | 同上 | 新設 | `NamedTuple(cmdlines: list[list[str]], blind_since: Optional[float])` | 掃除が使う起動引数の一覧と、外した別の UID のプロセスの最も遅い開始時刻 |
| `sweep_cmdlines` | 同上 | 新設 | `() -> Optional[Sweep]` | 全プロセスの起動引数を集める。読めないプロセスの扱いは設計文書の「読めないプロセスの扱い」の表のとおり |

- `parent_and_claude`
  - 事前条件: `pid` は 1 より大きい（呼び手 `first_claude` が確かめる）
  - 事後条件: 実行ファイルを読めない（`AccessDenied`・`ZombieProcess`・空）ときは、実行ファイルが無いものとして名前だけで判定する
  - 副作用: psutil 経由の OS への問い合わせだけ。キャッシュしない（設計文書の外部の調査の STD2: 名前と起動引数は変わりうる）
- `sweep_cmdlines`
  - 事後条件: `blind_since` は外したプロセスの `round(create_time(), 2)` の最大値で、`reg.proc_start` と同じ丸めにする。外したものが無ければ None。Linux では別の UID のプロセスを外さない
  - 副作用: macOS は掃除ごとに `psutil.pids()` からプロセスを作り直し、`process_iter` が前回から保持した `Process` の開始時刻を使わない。外すプロセスは、UID と開始時刻を読んだ後に psutil の同一性（pid と開始時刻）で同じプロセスかを確かめ、別のプロセスへ移っていれば全体を None にする。Linux は `/proc/<pid>/cmdline` をバイトで読み、`os.fsdecode` でパスの文字列へ戻す（CR を変えない）。自分の UID は `os.getuid()` と psutil の `uids()` の `real`・`effective`・`saved` を比べ、どれかが同じなら外さない（設計文書の決定 3）。外してよい OS の見分けは `sys.platform == "darwin"` で、この関数と `shuts_out_others` と `account_files.keeps_in_keychain` が持つ。`/proc` を直に読むかの見分け（`sys.platform` が `linux` で始まる）は `procinfo.py` の中だけが持つ
- `children_map`・`args`
  - Linux は `/proc/<pid>/stat` と `/proc/<pid>/cmdline` を 1 回ずつ直に読む（psutil は `stat` を重ねて読み、`cmdline` の CR を LF に変えるため。設計文書の決定 2）。macOS は psutil で読む
- `parent_and_claude`
  - 名前で claude と決まれば実行ファイル（`exe()`）を読まない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `parent_and_claude` | プロセスが無い・親か名前を読めない | `NoSuchProcess`・`AccessDenied`・`ZombieProcess` | 関数の中の `psutil.Error` | None を返す（呼び手は親のたどりを止める） | 無し | 再実行できる |
| `children_map` | 列挙できない | psutil の列挙の失敗（`OSError`・`psutil.Error`） | `process_iter` の呼び出し | None を返す（レーンは `alive`） | 無し | 次の読み直しで再度組む |
| `children_map` | 1 つのプロセスの親を読めない | 読む間に終わった・権限 | Linux は `stat` の読み取りの `OSError`、macOS は `process_iter` の `ppid` が None | そのプロセスを載せず、一覧は作る | 無し | 無し |
| `args` | 読む間に終わった | `NoSuchProcess`・`ZombieProcess`・`ENOENT`・`ESRCH` | 関数の中 | 空のリストを返す | 無し | 無し |
| `args` | 読めない | `AccessDenied`・ほかの `OSError` | 関数の中 | None を返す（呼び手のシェルの数が None になる） | 無し | 無し |
| `sweep_cmdlines` | 一覧の全体を作れない | 列挙の失敗 | `process_iter` の呼び出し | None を返す（掃除は何も消さない） | 無し | 次の起動で再度見る |
| `sweep_cmdlines` | 別の UID の起動引数を読めない（macOS） | `AccessDenied` で UID が別 | 関数の中 | 一覧から外し、開始時刻を `blind_since` へ入れる。開始時刻を読めなければ全体を None | 無し | 無し |
| `sweep_cmdlines` | 自分の UID・UID 不明・Linux の別の UID で読めない | 権限・読む間の変化 | 関数の中 | 全体を None | 無し | 無し |
| `cwd_label` | 読めない | `psutil.Error`・`OSError` | 関数の中 | None を返す（呼び手が `PWD`・「（不明）」へ落ちる） | 無し | 無し |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `parent_and_claude`・`is_claude` | `notice._parent_and_name`・`reg.proc_start` | `grep -rn "psutil.Process" plugins/ndf/src/ndf/domains/relay` | `_parent_and_name` は名前だけを返すので、置き換えてここへ移す。`proc_start` は開始時刻で別の用途のため使わない |
| `children_map`・`args` | `observe.process_children`・`observe._args` | 同じ検索 | `/proc` のファイルを読む実装で、macOS で動かない。Linux の読み方は `procinfo.py` の Linux の経路へ移し、元を削除する |
| `sweep_cmdlines` | `account_choice._cmdlines`・`reg.proc_start` | 同じ検索 | `_cmdlines` を置き換えて削除する。開始時刻の丸めは `proc_start` と同じ式を使う（`reg.proc_start` を直に呼ぶと pid が要るので、プロセスのオブジェクトから丸める） |
| `cwd_label` | `cli._cwd` の `os.readlink` | `grep -n "PROC_CWD" cli.py` | 置き換えて定数を削除する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `is_claude_name` | `claude`、`2.1.332` と `…/claude/versions/2.1.332` | 親が `versions` でも、その親が `claude` でないパス・空の実行ファイル | — |
| `parent_and_claude` | 実行ファイルでの判定と名前での判定の両方 | 実行ファイルを読めず名前だけで判定 | プロセスが無い・親を読めない |
| `children_map` | 親ごとの小さい順の一覧 | 親を読めないプロセスを除く | 列挙の失敗で None |
| `args` | 起動引数 | 終わったプロセスは空 | `AccessDenied` で None |
| `sweep_cmdlines` | Linux・macOS のそれぞれで全プロセスの引数 | macOS で別の UID の外したものの `blind_since` が最大値 | 自分の UID・UID 不明・開始時刻を読めない・Linux の別の UID・列挙の失敗がどれも None |
| `cwd_label` | ` (deleted)` を外した文字列 | 空文字は None | 読めずに None |

## ラッパーの子の判定

満たす決定: 決定 1、受け入れ条件 1〜3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `first_claude` | `domains/relay/notice.py` | 変更 | `(start_pid: int, info: Callable[[int], Optional[tuple[int, bool]]] = procinfo.parent_and_claude) -> Optional[tuple[int, int]]` | `info` の返りの 2 つ目が真の最初の祖先を返す。これまでは名前の文字列を比べていた |
| `position` | 同上 | 変更 | `(environ, start_pid, info: Callable[[int], Optional[tuple[int, bool]]] = procinfo.parent_and_claude) -> Position` | `info` の型を合わせるだけ。ラッパーの pid との比べ方は変えない |

`first_claude` は、最初の claude で止める規則と、親のたどりの上限（`ANCESTOR_LIMIT`）を変えない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `first_claude` | 親を読めない | `info` が None | 関数の中 | None を返し、`position` が `not-child` にする | アナウンスの文が外の文になる（今と同じ） | 再実行できる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `first_claude` | 名前が `2.1.332` の祖先の親がラッパー → `relay` | その上にラッパーの子の claude がいても最初の claude で止まる | 親を読めない |

## シェルの数

満たす決定: 決定 1、受け入れ条件 4〜6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `live_shells` | `domains/relay/observe.py` | 変更 | `(wrapper_pid: int, children: Optional[Mapping[int, list[int]]]) -> Optional[int]` | 引数 `proc: Path` を外す。conductor（ラッパーが起動した子の claude の会話）の見分けを `_is_conductor` に任せ、その子のシェルを数える |
| `_is_conductor` | 同上 | 新設 | `(pid: int) -> bool` | `procinfo.is_claude(pid)` が真、または起動引数の先頭の basename が `claude` なら真（決定 1 の OR） |
| `process_children` | 同上 | 削除 | — | `procinfo.children_map` に替える。`hub.py` は `functools.cache(procinfo.children_map)` を使う |

- `live_shells`
  - 事前条件: `children` は 1 回の読み直しで 1 度だけ組んだもの
  - 事後条件: conductor が見つからなければ None。conductor の子の起動引数が 1 つでも None なら None（空のリストは「シェルでない」と数える）。ラッパーの子の起動引数を読めないことだけでは None にしない
  - 副作用: `procinfo.args` と `procinfo.is_claude` の呼び出し

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `live_shells` | 子の一覧が無い | `children_map` が None | 引数の None | None を返す（レーンは `alive`） | 無し | 次の読み直しで再度組む |
| `live_shells` | conductor の子の起動引数を読めない | `args` が None | 関数の中 | None を返す | 無し | 次の読み直しで再度数える |
| `live_shells` | conductor の子が読む間に終わった | `args` が空 | 関数の中 | そのプロセスを数えず、残りを数える | 無し | 無し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `live_shells` | 一覧にラッパー → claude → Bash のシェル 2 つで 2。claude は名前が `2.1.332` のものと `claude` のものの 2 通り | ラッパーの子の起動引数が空でも名前と実行ファイルで conductor になる | 一覧が None・conductor の子の起動引数が None・conductor が無い |
| `_is_conductor` | 名前か実行ファイルで真・起動引数の先頭で真 | 両方偽は偽 | — |

## 作業ディレクトリの表示

満たす決定: 受け入れ条件 13

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_cwd` | `domains/relay/cli.py` | 変更 | `(environ: Mapping[str, str]) -> tuple[Path, Optional[str]]` | `Path.cwd()` が失敗したときの表示を `procinfo.cwd_label()`、`PWD`、「（不明）」の順に選ぶ。起動できるかは `Path.cwd()` の失敗だけで決める（今と同じ） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_cwd` | `procinfo.cwd_label` が返せばそれが表示 | 返らなければ `PWD`、無ければ「（不明）」 | `Path.cwd()` が失敗すれば子を起動しない（今の停止理由のテスト） |

## 一時ファイルの掃除

満たす決定: 決定 3、受け入れ条件 14

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_sweep` | `domains/relay/account_choice.py` | 変更 | `(d: Path) -> None` | `d` をリンクをたどって 1 回だけ開き、列挙・有無の確認・削除をその記述子で行う。起動引数の一覧を `procinfo.sweep_cmdlines()` から得る。返りが None なら何も消さない。`blind_since` があり `procinfo.shuts_out_others(fd)` が偽なら何も消さない。候補ごとに `_blocked` を見て残すかを決める |
| `key_target` | 同上 | 変更 | 変えない | 一時ファイルと固定用のファイルを書く前に `settings` を開き、`procinfo.shuts_out_others(fd)` が偽なら書かずに `key_record` を返す |
| `shuts_out_others` | `domains/relay/procinfo.py` | 新設 | `(fd: int) -> bool` | 開いたディレクトリの `fd` を別の UID が辿れないと確かめられたら真。確かめる 3 つの項目と、呼ぶ libc のシンボルと構造体の組は、設計書の決定 3 のとおり。ACL と `fstatfs` は ctypes で libc を呼び、外部コマンドを起動しない。macOS でなければ確かめずに真 |
| `owner_only` | 同上 | 新設 | `(fd: int) -> bool` | `shuts_out_others` の確かめの本体。オーナーとモードはどの OS でも確かめ、拡張 ACL とボリュームの所有権は macOS でだけ確かめる。`shuts_out_others` は macOS でだけこれを呼び、macOS の保留の置き場の確かめ（`account_files`）もこれを呼ぶ |
| `_blocked` | 同上 | 新設 | `(stem: str, since: Optional[float]) -> bool` | 候補の名前の作り手の開始時刻が `since` 以前なら真（残す）。`since` が None なら偽 |
| `_cmdlines`・`_cmdline` | 同上 | 削除 | — | `procinfo.sweep_cmdlines` に替える |

- `shuts_out_others`
  - 事前条件: `fd` はリンクをたどって開いたディレクトリ。パスを開き直さない
  - 事後条件: macOS では、どれか 1 つでも読み取りに失敗するか、アーキテクチャが `arm64`・`x86_64` でなければ偽。macOS でなければ確かめずに真（Linux の起動を変えない。受け入れ条件 16）
- `_blocked`
  - 事前条件: `stem` は `_STEM_RE` に合う（合わない名前は `_owner_ended` が消す候補にしない）
  - 事後条件: 固定用のファイル（`<同じ形>.pin.json`）も、拡張子を除いた名前から同じ形で開始時刻を読む。ファイルの作成時刻・更新時刻は使わない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_sweep` | 起動引数の一覧を作れない | `sweep_cmdlines` が None | 関数の中 | 何も消さない | 無し | 次に API キーで子を起動するときの掃除で再度見る |
| `_sweep` | `settings` を開けない・列挙できない | 権限の変更・消えた | 関数の先頭 | 何も消さない | 無し | 次の掃除で再度見る |
| `_sweep` | `settings` を別の UID が辿れると否定できない | 継承した ACL・所有権を無視するボリューム・モードの変更・読み取りの失敗 | `shuts_out_others` | `blind_since` があれば何も消さない | 無し | 保存先が直れば次の掃除で消す |
| `key_target` | `settings` を別の UID が辿れると否定できない（macOS） | 同上 | `shuts_out_others` | 一時ファイルと固定用のファイルを書かずに起動を止める | 今の保存先を作れないときと同じ `key_record` | 保存先の ACL を外すか保存先を移せば、次の起動で通る |
| `_sweep` | 外した別の UID のプロセスが候補の後に始まった | `blind_since` が作り手の開始時刻以後 | `_blocked` | その候補だけを残し、ほかの候補を続ける | 無し | 次の掃除で同じ判定をやり直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_sweep` | 終わったプロセスの一時ファイルは消え、動いているプロセスが参照するものは残る | `blind_since` が候補 A の作り手より後で候補 B より前なら A だけ残り B は消える。合成の一時ファイルが無く固定用だけでも同じ。更新時刻を新しくしても変わらない | 一覧が None・開始時刻を読めない。`settings` がディレクトリへのシンボリックリンクなら、リンク先にある名前の形が合う終わった作り手のファイルが消え、ほかの名前のファイルは残る。列挙の後に `settings` が別のディレクトリへ差し替わっても、差し替え先の同じ名前のファイルは残る。`blind_since` があり `shuts_out_others` が偽なら何も消えない |
| `shuts_out_others` | 自分の UID・`0700`・ACL 無し・所有権を無視しないで真。macOS でなければ確かめずに真 | `arm64` は `fstatfs`、`x86_64` は `fstatfs$INODE64` を引く | 別の持ち主・グループか他人のビット・ACL あり（項目 0 件も含む）・`MNT_IGNORE_OWNERSHIP`・`fstatx_np` の失敗・`filesec_get_property` の `ENOENT` 以外の失敗・`fstatfs` の失敗・シンボルを引けない・ほかのアーキテクチャのどれも偽（libc の呼び出しは差し替える） |
| `key_target` | 確かめに通れば今と同じく書く | — | macOS で `shuts_out_others` が偽なら、一時ファイルも固定用のファイルも作らずに `key_record` |

## Keychain の読み書き

満たす決定: 決定 4・8、受け入れ条件 7・9・11、I5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Result` | `adapters/keychain.py` | 新設 | `dataclass(frozen)`: `kind: str`、`value: str`（`repr` に出さない）、`code: Optional[int]`、`seconds: float` | `security` の結果。`kind` は `ok`・`locked`・`denied`・`not_found`・`unavailable`・`timeout`・`failed`・`too_long` |
| `service_name` | 同上 | 新設 | `(config_dir: Optional[str]) -> str` | `Claude Code-credentials` に、`config_dir` があれば `-` と NFC 正規化した文字列の SHA-256 の先頭 8 桁を足す |
| `account_name` | 同上 | 新設 | `(environ: Mapping[str, str]) -> str` | `USER`。無いか空なら `_login_name()`（実効 UID の `pwd` の名前。claude の `os.userInfo().username` と同じ）。引けない・英数字と `._-` 以外を含むときは `claude-code-user`（設計文書の決定 4） |
| `default_keychain_path` | 同上 | 新設 | `(seconds: float, retry_after: float) -> Optional[Path]` | `security default-keychain -d user` の出力の引用符と空白を外した値。引けた値はプロセスの間持つ。引けなければ None を返し、失敗した時刻（`time.monotonic()`）を持つ。前の失敗から `retry_after` 秒（呼び手が `relay.keychain-recheck` を渡す）を過ぎるまでは、`security` を打たずに None を返す |
| `read` | 同上 | 新設 | `(config_dir: str, environ, seconds: float) -> Result` | `find-generic-password -a <アカウント名> -s <サービス名> -w` の標準出力を `value` に入れる |
| `write` | 同上 | 新設 | `(config_dir: str, environ, payload: str, seconds: float) -> Result` | `security -i` の標準入力へ `add-generic-password -U -a "…" -s "…" -X "<16 進>"` の 1 行を渡す。`line_fits` が偽なら `security` を起動せずに `Result("too_long")` を返す |
| `line_fits` | 同上 | 新設 | `(config_dir: str, environ, payload: str) -> bool` | `write` が渡す 1 行（改行を除く）の UTF-8 のバイト数が定数 `LINE_LIMIT`（4094。設計文書の決定 4）以下なら真。`security` を起動しない |
| `delete` | 同上 | 新設 | `(config_dir: str, environ, seconds: float) -> Result` | `delete-generic-password -a … -s …` を 1 回だけ打つ。44 なら `ok` に正規化して返す。サービス名だけで打ち直さない（別の設定ディレクトリの項目を消しうる。設計文書の決定 4・9）。`seconds` はこの 1 回の起動の上限 |
| `exists` | 同上 | 新設 | `(config_dir: str, environ, seconds: float) -> Result` | `find-generic-password -s <サービス名>`（`-a` も `-w` も付けない。値を読まない）。見つかれば `ok`、44 なら `not_found` |
| `_run` | 同上 | 新設 | `(args: list[str], stdin: Optional[str], seconds: float) -> Result` | `/usr/bin/security` を `subprocess.run` で打つ。待ちの上限を越えたらプロセスを止めて `timeout` |
| `_kind` | 同上 | 新設 | `(code: int) -> str` | 終了コードを種類へ割り当てる（36 → `locked`、128・51 → `denied`、44 → `not_found`、ほかの 0 以外 → `failed`） |

- `write`・`_run`
  - 事前条件: `payload` は JSON の文字列
  - 事後条件: トークンの値を起動引数に出さない。標準入力にだけ 16 進（`-X`）で渡す（I5）。上限を超える行は、起動引数へ切り替えずに `too_long` を返す。`security` の標準エラーは `Result` へ入れない
  - 副作用: `/usr/bin/security` の起動だけ。ファイルは書かない
- `read`・`write`・`delete`・`exists`: Keychain を指定しない（claude と同じく既定の検索の範囲）。`read`・`write`・`delete` は claude と同じ項目を指すようアカウント名を付け、`exists` は `USER` によらず見つけるようサービス名だけで引く
- `default_keychain_path`: 失敗を時刻つきで持つため、`functools.cache` は使わず、モジュールの変数に成功の値か失敗の時刻を持つ。テストが状態を戻せるよう、持った値を消す関数 `reset_default_keychain_path()` を置く

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_run` | 起動できない | `OSError`（`/usr/bin/security` が無い） | `subprocess.run` | `Result("unavailable")` を返す | 呼び手が決定 8 の文にする | 再実行できる |
| `_run` | 上限を越えた | `TimeoutExpired` | `subprocess.run` | プロセスを止め、`Result("timeout", seconds=上限)` | 同上 | 再実行できる |
| `_run` | 0 以外で終わった | ロック・拒否・項目なし・ほか | 終了コード | `_kind` の種類を `code` つきで返す | 同上 | 再実行できる |
| `write` | 1 行に収まらない | 認証 JSON が大きい | `line_fits` | `security` を起動せずに `Result("too_long")` を返す | 呼び手が決定 8 の文にする | 同じ中身では再実行しても同じ結果 |
| `default_keychain_path` | 引けない | `security` の失敗・出力が空 | 関数の中 | None を返し、失敗した時刻を持つ。`retry_after` 秒を過ぎるまでは `security` を打たずに None を返す | 無し（起動の前の確かめは、スタンプに Keychain のファイルを入れず、60 秒の間隔で読み直す） | `retry_after` 秒を過ぎた後の最初の呼び出しで引き直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read`・`default_keychain_path` | `adapters/training_cache._keychain_oauth` | `grep -rn "security" plugins/ndf/src/ndf` | 学習の設定の確かめ用で、サービス名の固定・上限の別・結果の種類が無い。ラッパーの外の処理なので変えず、使わない |
| `write`・`delete`・`line_fits`・`exists` | 既存に無い | 同じ検索 | 新設する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `service_name` | 既知の設定ディレクトリの文字列から決まった 8 桁（claude 2.1.334 の算出と同じ式） | `None` はハッシュ無し・NFD の文字列も同じ値 | — |
| `account_name` | `USER` の値。`USER` が無いか空なら利用者名 | `USER` が使えない文字を含む・利用者名を引けない・利用者名が使えない文字を含むと `claude-code-user` | — |
| `read`・`write`・`delete`・`exists` | 起動引数に値が無く、標準入力にだけ 16 進で渡る。`delete` は `-a` 付きの 1 回だけで、44 なら打ち直さずに `ok`。`exists` は `-a` を付けない | `read` の値の末尾の改行を落とす | 36・128・51・44・起動できない・上限を越えた・ほかの失敗が表のとおりの種類 |
| `default_keychain_path` | 引いた値を返し、2 回目は `security` を打たない | 出力の引用符を外す。失敗から `retry_after` 秒以内の呼び出しは `security` を打たずに None、過ぎた後は引き直し、引ければ値を返す | 引けなければ None |
| `line_fits`・`write` | 短い資格情報の行は `security` へ渡る | 改行を除いて 4094 バイトちょうどの行は渡り、4095 バイトの行は `security` を起動せずに `too_long` | — |

## 資格情報の保存先

満たす決定: 決定 4・5・6・9、受け入れ条件 7〜11、I1・I5・I17・I19

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Target` | `domains/relay/account_files.py` | 新設 | `NamedTuple(store: Path, name: str, environ: Mapping[str, str], pending: bool = False)` と、`config_dir` プロパティ（`child_config_dir(store, name, pending)` の文字列） | 項目の名前を求める元の文字列と、確かめに使う値を 1 つにまとめる |
| `keeps_in_keychain` | 同上 | 新設 | `() -> bool` | `sys.platform == "darwin"`。呼び手は OS を直に見ない |
| `check_target` | 同上 | 新設 | `(target: Target) -> Optional[str]` | 対象が登録済みか登録の途中の専用ディレクトリであること、共有の項目と別であること（I1）を確かめる。外れれば `not_account_local`、通れば None |
| `read_auth` | 同上 | 変更 | `(local: Fixed, target: Target) -> Union[tuple[dict[str, Any], Seen], str]` | 引数 `target` を足す。返りの 2 つ目 `Seen` は、Linux は `os.stat_result`、macOS は `oauth_hash`（`claudeAiOauth` の全体の SHA-256。新設）の値。以下、組はアクセストークンとリフレッシュトークンの 2 つを指す。呼び手は中身を見ない。理由の符号に `keychain_unavailable` を足す |
| `replace_auth` | 同上 | 変更 | `(local: Fixed, target: Target, seen: Seen, oauth: dict[str, Any], body: dict[str, Any]) -> bool` | 引数 `target` を足す。macOS は書く直前に項目を読み直し、`oauth_hash` が `seen` と同じときだけ書く |
| `apply_pending` | 同上 | 変更 | `(generation: str, local: Fixed, target: Target) -> str` | 引数 `target` を足し、`read_auth`・`replace_auth` へ渡す。保留のファイルは Keychain の外にあるので、読むのに `security` を打たない。結果だけを返す。判定は `apply_pending_read` と同じ |
| `apply_pending_read` | 同上 | 新設 | `(generation: str, local: Fixed, target: Target) -> Applied` | 保留を当て、結果（`written`・`none`・`kept`・`unwritable`・`untrusted`）を `Applied(result, auth, pending)` で返す。macOS では保留のファイルを読む前に、設定ディレクトリと保留のファイル（開く前に持ち主とモード、開いた後に ACL も）を確かめ、当てる前に `seal` を確かめる（確かめる中身と扱いは設計文書の「使用率の取得でのトークンの更新」の、macOS の保留の置き場の確かめの段落が正本）。読む前の確かめで止めたとき（持ち主とモードが合っていても ACL が読むことを拒んで開けないときを含む）は、保留を読まず・当てず・消さずに残し、Keychain の項目も読まずに `untrusted` を返す（`auth` は None。資格情報が要る呼び手が自分で読む）。読んだ中身の文字列を UTF-8 に変換できなければ、ハッシュを計算せずに同じく `untrusted` で残す。`seal` が合わなければ、当てずに残して `untrusted` で `auth` に返す。`written` では `auth` を返さず、呼び手は当てた後の資格情報を読み直す。保留が不要と判定された場合（`none`）、当てずに残した旧版の保留の場合（`none`）、行の上限を超えて書き込みを試さなかった場合（`unwritable`）、`seal` が合わない `untrusted` の場合は、確かめに読んだ資格情報を `auth` に返す。保留を読めない・書く直前に別の更新を見つけた・書き込みに失敗した場合は `kept` で、`auth` を返さず、呼び手はその回の取得を見送る。`unwritable` では、保留の新しい `claudeAiOauth` を `pending` に返す（置き場と `seal` の確かめは済んでいる）。判定は設計文書の「使用率の取得でのトークンの更新」の順（今の組が `base` と違えば捨てる。新しい組の保留は当てる。組の変わらない保留は今の全体が `before` と同じときだけ当てる。`before` の無い旧版の保留で組が同じなら、今と同じか、期限が今より前で期限のほかは今と同じなら捨てる。期限が今より前でほかの欄が違えば当てずに消さずに残す。そうでなければ当てる）。当てる中身の書き込みの 1 行が上限を超えれば、書かずに保留を残して `unwritable`。印は残さず、毎回読んだ中身で測り直す |
| `write_pending` | 同上 | 変更 | `(local: Fixed, generation: str, before: dict[str, Any], oauth: dict[str, Any]) -> bool` | 3 つ目を元の組から元の `claudeAiOauth` に替える。`base` には今までと同じく元の組の `pair_hash`、新しく足す `before` には元の全体の `oauth_hash` を書く。macOS では `seal`（`pending_seal(before, pending)`）も書く。macOS では、書く前に設定ディレクトリを確かめ（設計文書の「使用率の取得でのトークンの更新」の、macOS の保留の置き場の確かめの段落が正本）、確かめられなければ書かずに偽を返す。呼び出した `_keep` が `unsaved` を返す |
| `pending_safe` | 同上 | 新設 | `(local: Fixed) -> bool` | macOS で設定ディレクトリが保留の置き場として信じられるか（`procinfo.owner_only`）。Linux は開き直さずに真。`_refresh_check` が更新の API を呼ぶ前に使う（設計文書の「使用率の取得でのトークンの更新」の、macOS の保留の置き場の確かめの段落が正本） |
| `pending_seal` | 同上 | 新設 | `(base: Mapping[str, Any], pending: Mapping[str, Any]) -> str` | 保留の世代・`base`・`before`・新しい `claudeAiOauth`（`SEALED`。欠けた欄は None）を覆う HMAC-SHA256。鍵は `seal_key`（元の組に前置きを付けた SHA-256 の 32 バイト。組そのものだと 64 バイトを超えたときに HMAC が縮めた鍵が `base` と同じになるため）。`write_pending` が書き、`apply_pending_read` が今の組（元の組と同じと確かめた後）から作り直して、`seal` が 16 進の 64 文字のときだけ `hmac.compare_digest` で比べる |
| `oauth_hash` | 同上 | 新設 | `(oauth: Any) -> str` | `claudeAiOauth` をキーの順に並べた JSON の SHA-256。辞書でなければ空の文字列。`pair_hash`（組の SHA-256）は保留の `base` のために残す |
| `item_read` | 同上 | 新設 | `(target: Target) -> Union[keychain.Result, str]` | 登録用。対象の項目を読み、`Result` か `check_target` の拒否の符号を返す。上限は `relay.keychain-prompt` |
| `item_write` | 同上 | 新設 | `(target: Target, body: dict[str, Any]) -> Union[keychain.Result, str]` | 登録用。本登録の項目へ `body` を書く。書く前に `check_target` を通す |
| `item_delete` | 同上 | 新設 | `(target: Target) -> Union[keychain.Result, str]` | 登録用。項目を消す（`keychain.delete`。アカウント名とサービス名の組の項目だけ）。項目が無いのは `ok`。消す前に `check_target` を通す |
| `item_absent` | 同上 | 新設 | `(target: Target) -> Union[keychain.Result, str]` | 新しく項目を作る前の確かめ（設計文書の決定 9）。`check_target` を通してから `keychain.exists` を呼ぶ。項目が無ければ `ok`、あれば `refused`、見られなければその `Result` を返す。上限は `relay.keychain-prompt` |
| `_guard` | 同上 | 新設 | `(target: Target) -> Optional[str]` | `check_target` の事後条件の 1 つ目と 2 つ目（対象が専用のディレクトリであること）を確かめる。登録済みと登録の途中の 2 つの階層を別の規則で見る。3 つ目（共有の設定と別であること）は `check_target` が確かめる。`check_target` は、対象の実パスを共有の設定ディレクトリの実パスと比べ、対象の項目の名前を `_shared_services` の返りと比べる。どちらか一方でも一致すれば拒む。項目の名前だけでは、共有の設定ディレクトリを別名の symlink で指したときに名前が違っても同じ場所を指すことを見落とすため、両方を比べる |
| `_shared_services` | 同上 | 新設 | `(store: Path, environ: Mapping[str, str]) -> set[str]` | 共有の側の子（ラッパーがアカウントを指定せずに起動する子・従量の接続の子・API キーの子）が実際に使う項目の名前の集合。下の「`_shared_services` に入れる名前」の表のとおり |

- `_shared_services` に入れる名前。登録済みアカウントの子の中で呼ぶと、`CLAUDE_CONFIG_DIR` はそのアカウント自身を指す。共有の側の値は、`session_env.account_env` が入れた `NDF_SHARED_CONFIG_DIR` と `NDF_SHARED_SECURESTORAGE_CONFIG_DIR` から復元する（`session_env.metered_env` が共有の側の子の環境を作るのと同じ規則）

| 名前の元 | 入れる条件 |
| --- | --- |
| ハッシュ無しの `Claude Code-credentials` | 常に |
| 共有の設定ディレクトリ（`account_registry.shared_config_dir(environ)`）の文字列 | 常に。`NDF_SHARED_CONFIG_DIR` があればその値（空なら `~/.claude`）なので、子の中でもアカウント自身を指さない |
| `CLAUDE_CONFIG_DIR` の文字列のまま | `NDF_SHARED_CONFIG_DIR` が無いとき（ラッパーなど、登録済みアカウントの子の外）だけ。子の中ではアカウント自身を指すので入れない |
| 共有の側の `CLAUDE_SECURESTORAGE_CONFIG_DIR` | `NDF_SHARED_SECURESTORAGE_CONFIG_DIR` があればその値、無ければ `CLAUDE_SECURESTORAGE_CONFIG_DIR` があればその値 |
| 保存した従量の接続の設定の `CLAUDE_SECURESTORAGE_CONFIG_DIR` | `account_registry.load_metered(store)` が設定を返し、その `env` にこの変数があるとき。設定を読めないときは入れない（読めない設定では従量の接続の子を起動しないため） |

- `check_target`
  - 事前条件: macOS でだけ呼ぶ。Linux は既存の `account_dir.check_local` が I1 を守る
  - 事後条件:
    - 登録済みの `<保存先>/<名前>` は symlink でなく、実パスの親が保存先の実パスであること
    - 登録の途中の `<保存先>/.pending-<名前>/config` は、`.pending-<名前>` と `config` のどちらも symlink でないこと。`config` の実パスの親の親が保存先の実パスであること
    - 共有の設定と別であること。次の 2 つをどちらも満たす。片方だけを比べる実装にしない
      - 対象の実パスが、共有の設定ディレクトリ（`account_registry.shared_config_dir`）の実パスと違う。共有の設定を別名の symlink で指定すると項目の名前は違っても実パスは一致するので、これで拒む
      - 対象の項目の名前が `_shared_services(target.store, target.environ)` に無い。共有の側の `CLAUDE_SECURESTORAGE_CONFIG_DIR`（親の環境・`NDF_SHARED_SECURESTORAGE_CONFIG_DIR`・保存した従量の接続の設定のどれか）に登録用のディレクトリと同じ文字列を指定した場合は、実パスの比較を通っても、ここで拒む
  - 副作用: `lstat` と `realpath` だけ。項目には触れず、`security` を打たない。I19 は、新しく項目を作る呼び手が `item_absent` で守る（設計文書の決定 9）
- `item_absent`
  - 事前条件: 呼び手が登録の排他（`locked(store, name)`）を持つ
  - 副作用: `security` を 1 回起動する。値は読まない
- `read_auth`（macOS）
  - 事前条件: 項目に触れる前に `check_target` を通す。拒めば `security` を打たずに `not_account_local` を返す
  - 事後条件: 本登録の項目だけを読む。設定ディレクトリの認証ファイル（予備の保存先）は読まない。JSON が壊れているか辞書でなければ `no_credentials`。項目が無い（`not_found`）も `no_credentials`。ロック・拒否・打ち切り・起動できない・ほかの失敗は `keychain_unavailable`
- `replace_auth`（macOS）
  - 事前条件: 読み直しの前に `check_target` を通す。拒めば `security` を打たずに偽を返す
  - 事後条件: 書く値は、直前に読み直した中身の `claudeAiOauth` だけを `oauth` に替えたもの。ほかの欄は読み直した値を残す。読み直しが失敗しても、組が違っても書かずに偽
- `item_*`
  - 副作用: `security` の起動。Linux では呼ばない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `check_target` | 対象が専用のディレクトリでない・共有の設定と同じ | symlink・保存先の外・共有の設定ディレクトリと実パスが一致（別名の symlink で指した場合を含む）・共有の項目の名前と一致 | `_guard`（symlink・保存先の外）と `check_target`（共有の設定ディレクトリとの実パスの比較と、共有の項目の名前との比較の両方） | `not_account_local` を返す。項目には触れない | 呼び手が `refused` で止める | 設定を直せば再実行できる |
| `item_absent` | 同じ名前の項目がある | ハッシュの先頭 8 桁の偶然の一致・利用者が残した項目 | `keychain.exists` の `ok` | `refused` を返す。項目には触れない | 名前を変えて登録するよう `summary` で案内する | 名前を変えて再実行する |
| `item_absent` | 項目の有無を見られない | 決定 8 の各結果 | 返りの `Result` | その `Result` を返す | 呼び手が `keychain_failure` で文にする | ロックを解除して再実行する |
| `read_auth` | 項目を読めない | ロック・拒否・打ち切り・起動できない・ほかの失敗 | `keychain.read` の種類 | `keychain_unavailable` を返す | 起動の前の確かめは理由の符号として出す。使用率の取得はその回を失敗として扱う | 次の見回りで再度読む |
| `replace_auth` | 書けない・組が変わった・直前の読み直しが失敗 | 書き込みの失敗・別の更新・ロック | 関数の中 | 偽を返す。呼び手が保留か `changed` に分ける | 無し | 呼び手の扱いによる（`accounts._reread`） |
| `item_read`・`item_write`・`item_delete` | `security` の失敗 | 決定 8 の表の各結果 | 返りの `Result` | 呼び手へそのまま返す。項目の値と標準エラーを持たせない | 呼び手が `keychain_failure` で文にする | 登録の表（設計文書「処理の流れ」）のとおり |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 登録・削除・使用率の取得のトークンの更新 | 本登録の項目 | 登録の排他（`locked(store, name)`）と更新の排他（`.oauth_refresh.lock`）。今と同じ | 本登録の項目への書き込みは同じ値の上書きで冪等。確定の再開は「登録」の節 |
| ラッパーの外の claude と NDF の書き込み | 本登録の項目 | 取れない。読み直しの `claudeAiOauth` の比較（`oauth_hash`）で見つける | 読み直しと書き込みの間の書き込みは脅威の範囲の外（設計文書「処理の流れ」） |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `read_auth`・`item_*` | 理由の符号・項目の名前（サービス名） | 結果 JSON の `summary`・停止の理由 | トークンの値・標準エラー・`Result.value` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `check_target` | `account_dir.check_local`・`account_registry._refuse_shared_dir` | `grep -n "def check_local\|def _refuse_shared_dir" plugins/ndf/src/ndf/domains/relay` | 登録済みの階層の確かめを同じ規則で書く。登録の途中の階層は `check_local` が扱わないので、ここで新設する |
| `_shared_services` | `account_registry.shared_config_dir`・`account_registry.load_metered` | 同じ検索 | 共有の設定ディレクトリの選び方と、保存した従量の接続の設定の読み方は、この 2 つの関数を使う。項目の名前の組み方だけを足す |
| `item_read`・`item_write`・`item_delete` | `read_auth`・`replace_auth` | 同じ検索 | これらは `Local`（確かめた実体）を前提にし、登録の途中では作れない。別の関数にする |
| `item_absent` | `item_read` | 同じ検索 | `item_read` は値を読み、アカウント名を付けて引く。有無だけをサービス名で引く確かめは別の関数にする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `check_target` | 登録済みと登録の途中の専用のディレクトリで通る | 共有の設定ディレクトリの 3 通りの選び方・別表記（末尾の `/`・`./`・NFD）・共有を指す symlink・保存先の外はどれも `not_account_local`。共有の設定を別名の symlink で指定し、項目の名前は違うが実パスが対象と一致する場合も `not_account_local`。共有の側の `CLAUDE_SECURESTORAGE_CONFIG_DIR` に対象と同じ文字列を指定した場合も、値が親の環境・`NDF_SHARED_SECURESTORAGE_CONFIG_DIR`・保存した従量の接続の設定のどれから来ても `not_account_local`。登録済みアカウントの子の中（`CLAUDE_CONFIG_DIR` がそのアカウント、`NDF_SHARED_CONFIG_DIR` が共有の設定）から同じアカウントを確かめると通る | 保存した従量の接続の設定を読めなくても、ほかの名前で確かめる |
| `read_auth` | macOS で項目から読み、`Seen` が `oauth_hash` | 項目なし・壊れた JSON は `no_credentials` | ロック・拒否・打ち切りは `keychain_unavailable`。予備のファイルがあっても読まない |
| `replace_auth` | 書く直前に読み直した `claudeAiOauth` の全体（`oauth_hash`）が読んだときと同じなら、`claudeAiOauth` だけ替えて書く | ほかの欄（`mcpOAuth` など）が後から変わっていても書き、その値を残す | 組が同じでも期限やスコープが変わっていれば書かない・組が変わっていれば書かない・直前の読み直しの失敗で偽 |
| `item_*` | 書いた項目を読める。消すと読めない | 項目が無い削除は `ok`。同じサービス名で違うアカウント名の項目は消えない | I1 で書かない・消さない |
| `item_absent` | 項目が無ければ `ok` | 違う `USER` で書かれた同じサービス名の項目があっても `refused` | ロックで有無を見られなければその `Result` |

## 起動の前の確かめ

満たす決定: 決定 5・7・8、受け入れ条件 9・10、I17

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_check_credentials` | `domains/relay/account_dir.py` | 変更 | `(local: Local, target: account_files.Target) -> Optional[str]` | `account_files.read_auth` で資格情報を読み、`no_credentials`・`no_refresh`・`keychain_unavailable` を返す。Linux の `_read_fixed` を `read_auth` に統合する |
| `check_account` | 同上 | 変更 | `(store, account, registered, shared, shared_file, launch, target: account_files.Target) -> Union[Checked, str]` | 引数 `target` を足す。`own` のスタンプを `credential_stamps` から得る |
| `credential_stamps` | 同上 | 新設 | `(account: Path) -> dict[str, Optional[tuple]]` | Linux は認証ファイルの `stat_stamp`。macOS は既定の Keychain のファイルの `stat_stamp`。`default_keychain_path` には `retry_after` として `relay.keychain-recheck` を渡す。既定の Keychain のパスを引けなければ空の辞書を返す。比べる項目が無いので `launch_inputs.unchanged` は「変わった」と判定せず、読み直すかは `launch_inputs._recheck_due` の 60 秒の比較だけで決まる |
| `_probe_stamps` | 同上 | 変更 | `(account: Path) -> dict[str, Optional[tuple]]` | 認証ファイルのスタンプを `credential_stamps` に替える |
| `_where` | 同上 | 変更 | `(store, name, environ) -> _Where` | `account` を `reg.child_config_dir(store, name)` から得る（I17）。結果は今の `abspath` と同じ文字列 |
| `ready`・`prepare` | 同上 | 変更 | 変更なし（呼ぶ引数を足すだけ） | `Target` を作って `check_account` へ渡す。`prepare` はキャッシュを使わず毎回読み直す |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_check_credentials` | 項目を読めない（macOS） | ロック・拒否・打ち切り | `read_auth` の返り | `keychain_unavailable`。そのアカウントを飛ばす | 「Keychain を読めない（ロック・拒否・応答なし）。ロックを解除して許可すると次の起動で使う」 | 次の見回りか `prepare` で読み直す |
| `credential_stamps` | 既定の Keychain のパスを引けない | `default_keychain_path` が None | 関数の中 | 空の辞書を返す。判定（成功でも `keychain_unavailable` でも）は 60 秒の間使い回され、アカウントごとの読み取りは 60 秒に 1 回になる | 無し | パスを引ける次の判定から、Keychain のファイルのスタンプを使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_check_credentials` | macOS で項目のあるアカウントが通る | 項目なしが `no_credentials`・リフレッシュトークンなしが `no_refresh` | ロック等が `keychain_unavailable` |
| `credential_stamps` | macOS で Keychain のファイルの `stat` が同じなら変わらない | パスを引けなければ空の辞書で、`Reader._probe` は 60 秒以内なら成功の判定も `keychain_unavailable` の判定も読み直さない | — |
| `prepare` | 成功の判定を使い回している間に読めなくなると `keychain_unavailable` で止まる | — | — |

## 判定のキャッシュ

満たす決定: 設計文書の「macOS の起動の前の確かめのスタンプ」

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `LaunchCache` | `domains/relay/launch_inputs.py` | 変更 | `NamedTuple(stamps, result, at: float)` | 判定を作った時刻 `at`（`time.monotonic()`）を持つ |
| `Reader._probe` | 同上 | 変更 | `(acc, old: Optional[LaunchCache]) -> LaunchCache` | `unchanged` に加えて `_recheck_due(old)` が偽のときだけ前の結果を使う |
| `_recheck_due` | 同上 | 新設 | `(old: LaunchCache) -> bool` | macOS で、`old.at` から `relay.keychain-recheck` を過ぎていれば真（成功と `keychain_unavailable` のどちらも同じ）。Linux は常に偽 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Reader._probe` | `stat` が同じで 60 秒以内なら `security` を打たない | `stat` が変わる・60 秒を過ぎると読み直す。失敗の判定も同じ | Linux は時刻を見ない |

## 登録

満たす決定: 決定 6・7・8・9、受け入れ条件 7・11・12、I17・I18・I19・I20

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `child_config_dir` | `domains/relay/account_registry.py` | 新設 | `(store: Path, name: str, pending: bool = False) -> Path` | 本登録は `abspath(store)/<名前>`、`pending` は `abspath(store)/.pending-<名前>/config`。symlink を解かない |
| `pending_dir` | 同上 | 変更 | `(store: Path, name: str) -> Path` | `account_login` から移す。定数 `PENDING_CONFIG` も同じ場所へ移す（`child_config_dir` が `account_login` を参照して循環しないため） |
| `check_name` | `domains/relay/account_login.py` | 変更 | `(store: Path, name: str) -> None` | macOS を断る分岐を消す |
| `_start` | 同上 | 変更 | `(store, name, environ, now) -> Added` | 子の環境へ `child_config_dir(pending=True)` を渡す。macOS では登録の排他（`locked(store, name)`）を取り、前の途中の状態を捨て、途中のディレクトリを作ってから、ログインの子を起動する前に `item_absent(途中の Target)` で同じ名前の項目が無いことを確かめる。捨てて項目を消せないか、確かめが `ok` でなければ、ログインの子を起動せずに止まる。確かめで止まるときは、今回作った途中のディレクトリだけを `reg.discard` で消し、Keychain の項目を消す `discard_pending` は呼ばない（見つかった項目は別のアカウントのものかもしれないため）。排他はログインの子を起動して認可の URL を読み終えるまで持つ |
| `_register` | 同上 | 変更 | `(store, name, config_dir, environ, now, settle=None) -> Added` | ログインの確かめを、Linux は認証ファイル、macOS は `item_read` の `ok` にする。項目が無い・読めなければ `keychain_failure` の文で止まる。読めた中身が `keychain.line_fits` に収まらなければ、`too_long` として確定を始めずに止まる |
| `_pass_code` | 同上 | 変更 | 変更なし | `finally` の `discard_pending` は、`commit.json` が無いときだけ呼ぶ（下の「`_pass_code` の後始末の条件」） |
| `add` | 同上 | 変更 | 変更なし | 途中のディレクトリに `commit.json` があれば `_resume` へ進む |
| `_resume` | 同上 | 新設 | `(store, name, environ, now, settle) -> Added` | 登録の排他の中で `commit.json` から本人・世代・`stage` を読み、`stage` の続きから確定を続ける（設計文書「確定の途中で止まったときの打ち直し」の表）。途中の項目が無い（44）ときは、下の「処理の手順」のとおり途中の状態を捨てて止まる |
| `_commit_path` | 同上 | 新設 | `(store: Path, name: str) -> Path` | `<途中のディレクトリ>/commit.json` |
| `discard_pending` | 同上 | 変更 | `(store: Path, name: str) -> None` | macOS では途中の項目を先に消し、消せたときだけディレクトリを消す。消せなければ `LoginError` を投げ、ディレクトリを残す（I18）。途中の `config` のディレクトリか、ログインの子を起動した記録 `pending.json` が無ければ項目に触れない（`security` を打たない）。`_start` は `item_absent` を通してからログインの子を起動し、その直後に `pending.json` を書くので、記録があるときの途中の項目はこの登録が作ったものである（設計文書の決定 6） |
| `sweep_pending`・`_discard_expired` | 同上 | 変更 | `(store, now) -> set[str]` ほか | 登録の排他の中で、`commit.json` があり本登録の `account.json` の世代が `commit.json` の世代と同じ（確定が済んだ）ディレクトリは期限によらず消す。それ以外の `commit.json` のあるディレクトリは捨てない。項目を消せなければディレクトリを残す |
| `logout` | 同上 | 変更 | `(store, name, environ) -> bool` | 子の環境へ `child_config_dir(store, name)` を渡す |
| `auth_env` | 同上 | 変更 | 変更なし | 外す変数に、宣言の `account-only-drop` の変数（`CLAUDE_SECURESTORAGE_CONFIG_DIR`）を足す（設計文書の決定 7） |
| `keychain_failure` | 同上 | 新設 | `(result: keychain.Result, name: str) -> LoginError` | 決定 8 の表のとおり、結果の種類を原因の種類と `summary` の文へ割り当てる |
| `check_item` | 同上 | 新設 | `(store: Path, name: str, environ) -> Optional[tuple[str, str]]` | 本登録の項目について `check_target` を呼ぶ（`security` を打たない）。通れば None、拒めば (原因の種類, 文) |
| `purge_item` | 同上 | 新設 | `(store: Path, name: str, environ) -> Optional[tuple[str, str]]` | 本登録の項目を消す。成功か項目なしなら None、失敗なら (原因の種類, 文) |
| `register_held` | `domains/relay/account_register.py` | 変更 | `(store, name, staging, who, now, settle=None) -> str` | macOS では、下の「`register_held` の手順（macOS）」の順に確定する。再開のときは `stage` の続きから同じ関数の手順を使う。Linux は今のまま |

- `register_held` の手順（macOS）。設計文書の「処理の流れ」の順である
  1. 今の登録が無い名前なら、本登録の項目と同じ名前の項目が無いことを確かめる（`item_absent`）
  2. `commit.json` を書く（`stage=started`）
  3. 登録し直しなら、今の登録に `needs_relogin`（ログインし直しが要る印）を立てる。`commit.json` を書いた直後に止まると印が無いまま残るので、`stage=started` の再開もこの手順から行う。既に立っていれば同じ値の上書きになる
  4. 本登録の項目へ書き、`stage=item_written` にする
  5. 途中の項目を消し、`stage=placing` にする
  6. 設定ディレクトリを置く（`account.json` は最後）
  7. 途中のディレクトリを消す

- `commit.json`
  - 内容: `version`・`name`・`email`・`org_id`・`org_name`・`generation`・`started_at`・`stage`。トークンの値を持たない
  - `stage`: `started`（記録を書いた）→ `item_written`（本登録の項目へ書いた）→ `placing`（途中の項目を消し、設定ディレクトリを移し始める）の順に、手順を終えた後で書き替える。書き替えは一時ファイルへ書いてから置き換える
  - 保存先とモード: `<保存先>/.pending-<名前>/commit.json`、0600
- 設定ディレクトリの設置（macOS）
  - 初めての登録は、今と同じく途中の `config` を本登録の場所へ 1 回の `os.replace` で移す。`account.json` は移す前に途中の `config` へ書くので、移し終えた時点で `account.json` も置かれる
  - 登録し直しは、`REPLACED_ON_RELOGIN` のファイルを 1 つずつ移し、`account.json` を最後に移す。`stage=placing` の再開では、途中の `config` に残っているファイルだけを移し、途中の `config` に無いファイルは既に移ったものとして本登録の側を消さない（今の `_replace_on_relogin` は、途中に無い設定のファイルを本登録の側から消すので、再開ではこの分岐を通さない）
- `_pass_code` の後始末の条件
  - `commit.json` が無いまま例外で抜ける（認可コードの誤り・ログインの失敗・本人の確かめの失敗・同じ名前の項目があるなど、確定を始める前の失敗）: 今と同じく `finally` で `discard_pending` を呼ぶ
  - `commit.json` を書いた後に例外で抜ける（本登録の項目へ書けない・途中の項目を消せない・設定ディレクトリを置けないなど）: `discard_pending` を呼ばず、途中の項目・途中のディレクトリ・`commit.json` を残して例外をそのまま伝える。打ち直しが `_resume` で続ける
  - 成功して返る: `register_held` が途中のディレクトリを消し終えているので、`discard_pending` は何もしない
- `discard_pending`
  - 事前条件: 登録の排他を持つ
  - 事後条件: macOS で項目を消せなかったときは、途中のディレクトリが残る
    - `commit.json` があれば、それも残る。次の `ndf relay account add` は `_resume` へ進む
    - `commit.json` が無ければ、同じ名前の新しい登録の 1 回目は、`_start` が `discard_pending` を呼び直して再び失敗するため、ログインを始めない
- `keychain_failure` の結果への対応:

| 結果の種類 | 原因の種類 |
| --- | --- |
| `locked` | `precondition` |
| `denied` | `refused` |
| `not_found` | `refused`（予備のファイルがあれば「claude が Keychain に書けなかった」を添える） |
| `unavailable`・`timeout`・`failed`・`too_long` | `precondition` |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_register` | 途中の項目を読めない・項目なし（`commit.json` なし） | 決定 8 の各結果 | `item_read` の返り | 途中の項目を消し、消せればディレクトリも消して `LoginError` で止まる。登録しない | `summary` に決定 8 の文。原因の種類は表のとおり | 打ち直せる |
| `_start` | 途中の項目と同じ名前の項目がある・有無を見られない | ハッシュの偶然の一致・利用者が残した項目・ロック | `item_absent` の返り | ログインの子を起動せず、今回作った途中のディレクトリだけを消して `LoginError` で止まる。`discard_pending` は呼ばず、Keychain の項目に触れない。44 以外の失敗は「項目なし」とみなさない | `refused` は名前を変えて登録する案内、それ以外は決定 8 の文 | 名前を変えるかロックを解除して再実行する |
| `_register` | 途中の項目の中身が 1 行に収まらない | 認証 JSON が大きい | `keychain.line_fits` | `commit.json` を書かず、途中の状態を捨てて `LoginError` で止まる | 決定 8 の「1 行に収まらない」の文。原因の種類は `precondition` | 同じ資格情報では再実行しても同じ結果 |
| `register_held` | 今の登録が無い名前で、本登録の項目と同じ名前の項目がある・有無を見られない | I19 | `item_absent` の返り | `commit.json` を書かずに `LoginError` で止まる。`_pass_code` が途中の状態を捨てる | 名前を変えて登録するよう案内 | 名前を変えて再実行する |
| `register_held` | 本登録の項目へ書けない | 決定 8 の各結果 | `item_write` の返り | `commit.json`（`stage=started`）・途中の項目・途中のディレクトリを残して `LoginError` で止まる | `summary` に決定 8 の文 | 同じ名前の `account add` で確定を続ける |
| `register_held` | 本登録の項目へ書いた後に途中の項目を消せない | ロックなど | `item_delete` の返り | 設定ディレクトリを移さず、`commit.json`（`stage=item_written`）と途中のディレクトリを残して `LoginError` で止まる | `summary` に決定 8 の文 | 同じ名前の `account add` で消す手順から続ける |
| `register_held` | `account.json` を置いた後に途中のディレクトリを消せない | ファイルの I/O | `reg.discard` の後の残り | 登録は済んだとして返し、途中のディレクトリを残す | 登録の結果を返す | 打ち直しか次の `sweep_pending` が消す（確定が済んだ記録として期限によらず消す） |
| `_resume` | 途中の項目を読めない（`stage=started`） | ロック・拒否・打ち切り・起動できない | `item_read` の返り | 途中の項目も `commit.json` も消さずに止まる | `summary` に決定 8 の文 | ロックを解除して打ち直す |
| `_resume` | 途中の項目が無い（44。`stage=started`） | 項目を消された・名前の食い違い | `item_read` の返り | 「処理の手順」の表のとおり、`commit.json` と途中のディレクトリを捨てて止まる | `summary` に「途中の資格情報が無くなっていたので、途中の登録を捨てた。ndf relay account add <名前> の 1 回目からやり直す」。原因の種類は `refused` | 案内どおり打ち直すと 1 回目としてログインを始める |
| `discard_pending` | 途中の項目を消せない | ロックなど | `item_delete` の返り | ディレクトリを残して `LoginError` を投げる | `summary` に決定 8 の文 | 次の掃除か打ち直しが消し直す |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `add` | `commit.json` がある | `sweep_pending` の後に残っていれば `_resume` へ進む（1 回目・2 回目のどちらでも） |
| `add` | `commit.json` が無く、`code` が無い | `_start`（前の途中の状態を捨て終えてからログインを始める） |
| `add` | `commit.json` が無く、`code` がある | `_finish` |
| `_resume` | `account.json` があり、世代が `commit.json` と同じ | 途中のディレクトリを消し、登録済みとして返す（途中の項目は `stage=placing` の前に消えている） |
| `_resume` | 世代が違い、`stage=started`、途中の項目を読めた | 登録し直しなら、本登録の項目へ書く前に今の登録へ `needs_relogin` を立てる（手順 3。立っていれば同じ値の上書き）。続けて本登録の項目へ書く手順から続ける（同じ値の上書き） |
| `_resume` | 世代が違い、`stage=started`、途中の項目が無い（44） | 続けられない。今の登録が無ければ `item_delete(本登録の Target)` でこの登録のために書いた本登録の項目を消す（無ければ成功）。今の登録があれば本登録の項目に触れず、`needs_relogin` も今の状態のまま変えない（立っていれば残し、無ければ立てない。本登録の項目へ書くのは印を立てた後なので、印が無ければ本登録の項目は前の資格情報のままで、今の登録を使い続けられる）。続けて `commit.json` と途中のディレクトリを消して `LoginError` で止まる。本登録の項目を消せなければ、`commit.json` を残して決定 8 の文で止まる |
| `_resume` | 世代が違い、`stage=item_written` | 途中の項目を読まず、途中の項目を消す手順から続ける |
| `_resume` | 世代が違い、`stage=placing` | 設定ディレクトリを置く手順から続ける（途中の `config` に残ったファイルだけを移す） |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `PENDING_CONFIG`・`pending_dir` | 定数・関数 | `domains/relay/account_registry.py`（`account_login` から移す） | `config`・`<保存先>/.pending-<名前>` |
| `commit.json` | 記録 | `<保存先>/.pending-<名前>/commit.json` | 上の内容 |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `account add` の 1 回目・2 回目・`remove`・使用率の取得 | 本登録の項目・登録の記録 | 登録の排他（`locked(store, name)`）。`_finish` は認可コードを渡す前から持つ。`_resume` と、macOS の `_start` も同じ排他を取る | `commit.json` と `stage` が確定の中断の印。各時点で止まった状態と打ち直しの扱いは設計文書「確定の途中で止まったときの打ち直し」の表 |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `keychain_failure`・`purge_item` | 決まった文・サービス名・原因の種類 | 結果 JSON の `summary` | トークンの値・`security` の標準エラー |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `child_config_dir` | `account_dir._where` の `abspath`・`account_login.pending_dir` | `grep -rn "abspath\|pending_dir" plugins/ndf/src/ndf/domains/relay` | 3 か所の組み方を 1 つにまとめる（I17）。既存の関数は置き換える |
| `_resume` | `_pass_code`・`register_held` | 同じ検索 | 認可コードを渡す部分を除いた確定の部分を呼ぶ。新しいログインは始めない |
| `keychain_failure` | `LoginError` | `grep -n "class LoginError" account_login.py` | 原因の種類と文を持つ既存の例外を使う |
| `purge_item`・`check_item` | `logout`・`item_delete`・`check_target` | 同じ検索 | `account_files.item_delete`・`check_target` を呼ぶ薄い関数。ログアウトとは別の責務 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `child_config_dir` | 相対パスの保存先でも 5 つの呼び手が同じ文字列を使う | symlink を解かない | — |
| `register_held` | macOS で本登録の項目に資格情報があり、途中の項目が無く、一覧に載る。2 つ目を登録しても 1 つ目の項目は変わらない | 確定の各時点（`commit.json` の後・項目へ書いた後・途中の項目を消した後・登録し直しで設定のファイルを 1 つ移した後・`account.json` の後）で止めて `account add` を打ち直すと登録済みになり、移った設定のファイルが残る。期限を過ぎても `sweep_pending` は確定の途中のディレクトリを捨てず、確定が済んだディレクトリは消す | 同じ名前の項目がある・書けない・消せない。途中の項目を消した直後（`stage=placing` を書く前）で止めた打ち直しは、途中の項目が無くても削除を成功とみなして登録済みになる |
| `_start` | 同じ名前の項目が無ければログインの子を起動する | 別のアカウントの項目と途中の項目の名前を重ねると、ログインの子を起動せずに `refused`。このとき見つかった項目は消えず、途中のディレクトリだけが消える | ロック・打ち切りで有無を見られなければ、項目なしとみなさずにログインの子を起動しない |
| `_pass_code` | 成功で途中の状態が消える | 本人の確かめの失敗（`commit.json` の前）は途中の状態を捨てる | `item_write` の失敗を `_pass_code` の外へ伝えると、途中の項目・途中のディレクトリ・`commit.json` が残る |
| `_resume` | `stage` ごとに続きから登録済みになる。登録し直しの `stage=started` では、本登録の項目へ書く前に今の登録へ `needs_relogin` が立つ（`commit.json` を書いた直後に止めた場合を含む） | `stage=started` で途中の項目が無ければ、`commit.json` と途中のディレクトリが消え、続けて打つ `account add <名前>` が 1 回目としてログインを始める。今の登録があれば `needs_relogin` は止まったときの状態のまま（立てた後なら残り、立てる前なら無いまま）で、無ければ本登録の項目が消える | 読み取りのロックでは何も消さない |
| `_register` | 項目あり | 予備のファイルだけがあっても登録しない | 36・128・44・起動できない・打ち切りがどれも登録せず、決定 8 の文と原因の種類 |
| `discard_pending` | 項目を消せればディレクトリも消える | 項目が無ければディレクトリを消す。`pending.json` が無い（ログインの子を起動する前に止まった）途中のディレクトリは、同じ名前の項目があっても `security` を打たずにディレクトリだけを消す | 消せなければディレクトリが残り、同じ名前の 1 回目はログインを始めない |
| `keychain_failure` | 種類ごとに表のとおり | — | ほかの失敗は終了コードを含む |

## 削除

満たす決定: 決定 6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `remove_account` | `domains/relay/account_registry.py` | 変更 | `(store, name, release, settle=None, seen=None, guard: Optional[Callable[[], Optional[tuple[str, str]]]] = None, purge: Optional[Callable[[], Optional[tuple[str, str]]]] = None) -> Removal` | 今の登録を外す分岐（2 つ目）だけで 2 つを呼ぶ。`guard` は、登録の排他を取り、今の `refuse_in_use`・`_refuse_shared_dir` を通した直後、`release` より前に呼ぶ。失敗が返れば `release` を呼ばず、外さずに止める。`purge` は `release` の後・設定ディレクトリを移す前に呼び、失敗が返れば外さずに止める |
| `Removal` | 同上 | 変更 | `NamedTuple(leftovers, kept, logged_out=None, blocked: Optional[tuple[str, str]] = None)` | 項目を消せなかったときの (原因の種類, 文) を `blocked` に持つ |
| `_acc_remove` | `domains/relay/cli_account.py` | 変更 | `(store: Path, a: argparse.Namespace) -> int` | macOS では `guard` に `account_login.check_item`（本登録の `Target` で `check_target` を呼び、`not_account_local`・`refused` を原因の種類と文にする。`security` を打たない）を、`purge` に `account_login.purge_item` を渡す。`blocked` があれば原因の種類と文で止まる。Linux はどちらも渡さない |

- `remove_account`
  - 事前条件: 登録の排他の中。`release`（`claude auth logout` が項目を消す）より前に、`guard` が `check_target`（I1）を確かめる。`purge` も消す前に同じ確かめを通す
  - 事後条件: 前の削除の残りだけを消す分岐（1 つ目）は `guard` も `purge` も呼ばない。項目が無い（44）ときは消せたとみなす。`guard` が拒んだときは、`release` も `purge` も呼ばれず、登録・項目・設定ディレクトリが変わらない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `remove_account` | 対象が専用のディレクトリでない・共有の項目と同じ | I1 | `guard` の返り | `release` を呼ばず、登録を外さず `Removal.blocked` を返す | `summary` に拒んだ理由（`not_account_local`）の文 | 設定を直してから打ち直す |
| `remove_account` | 項目を消せない | 決定 8 の各結果 | `purge` の返り | 登録を外さず `Removal.blocked` を返す | `summary` に決定 8 の文と、ロックを解除して `ndf relay account remove <名前>` をやり直す案内 | 打ち直すと同じ分岐を通る |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `remove_account` | 今の登録を外すと本登録の項目が消える。`guard` が拒むと `release` が呼ばれない（呼ばれたら落ちる差し替えで確かめる）。共有の項目と同じ名前・共有を指す symlink のどちらでも同じ | 前の削除の残りだけを消す打ち直しでは、同じ名前で登録し直した項目が残る（`.removing` があるときと、残りを片付けて `.removing` も無いときの両方）。項目が既に無い打ち直しも外れる。項目を消した直後（登録を外す前）で止めた打ち直しも、項目が無いことを成功とみなして外れる | 消せなければ登録が残り、打ち直すと外れる |

## 使用率の取得とトークンの更新

満たす決定: 決定 5、受け入れ条件 8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_pick` | `domains/relay/accounts.py` | 新設 | `(item: Optional[dict], pending: Optional[Mapping], at: float) -> Optional[dict]` | 使用率の GET に先に送るトークンを 1 つ選ぶ。Keychain のトークンが使えればそれ、使えず保留のトークンが使えればそれ、どちらも使えなければ Keychain のもの。`_credentials` と、更新の応答を保留に残した直後の `_get_with_refresh` が使う |
| `_send_or_spare` | 同上 | 新設 | `(f, o, spare: Optional[Mapping]) -> Optional[Usage]` | `o` で GET し、401 か送る直前の期限切れ（`token`）なら、`spare`（Keychain のトークンを先に選んだときの保留のトークン）が使えてアクセストークンが違う場合だけ、1 度だけ送り直す。同じアクセストークンの再送と更新の POST はしない。書けない保留が残る取得（`_credentials` が `spare` を返す）と、更新の応答を保留に残した回が使う |
| `_refresh_check` | `domains/relay/accounts.py` | 変更 | 変更なし | 当てずに残した保留（`unwritable`・`untrusted`）が残っていれば、元の組で更新し直さずに `skipped` を返す。更新の API を呼ぶ前の読み直しで、macOS では今の中身を書き込みの 1 行にしたときに、`claudeAiOauth` が今の倍の長さまで伸びても `keychain.line_fits` に収まるかを `account_files.refresh_fits` で見る。収まらなければ `skipped` を返し、更新を claude 自身に任せる。続けて macOS では `account_files.pending_safe` で保留の置き場を確かめ、確かめられなければ POST を送らずに `skipped` を返す（設計文書の「使用率の取得でのトークンの更新」の、macOS の保留の置き場の確かめの段落が正本） |
| `_refresh_apply` | 同上 | 変更 | `(f, before, got, new) -> tuple[str, Optional[dict]]`（`before` は POST に使った元の `claudeAiOauth`） | `Target(store, name, environ)` を作って `read_auth`・`replace_auth` へ渡す。最初の `read_auth` が `keychain_unavailable` で、世代が同じ・保存先が専用・`got == "ok"` で `new` があるときは、書き込みを試さずに `_keep` で保留に書く。組が元のままでも、応答の組も元と同じで `claudeAiOauth` の全体が `before` と違えば、POST の間に書かれた値を残して書かない（`fresh` か `changed`）。書けなかったときの分類を `_reread` に任せる |
| `_reread` | 同上 | 変更 | `(f, before, new) -> tuple[str, Optional[dict]]` | 読み直した中身を次の順に判定する。一時的に Keychain を読めない（`keychain_unavailable`）なら保留への書き込みを試し、書ければ `kept_in_pending`、書けなければ `unsaved`。`not_account_local` はそのまま返し、項目が無ければ `changed`。`claudeAiOauth` の全体が応答と一致すれば `ok`（保留を書かない）。元の組が残っていれば保留に書いて `kept_in_pending`（応答の組が元の組と同じときも、全体が一致しなければここ。ただし全体が `before` と違えば、後から書かれた値を残して `fresh` か `changed`）。新しい組だけが一致すれば `ok`（保留を書かない）。それ以外の組なら `fresh` か `changed` |
| `_keep` | 同上 | 変更 | `(local, f, before, new) -> tuple[str, Optional[dict]]` | 保留へ書く。元の組に替えて元の `claudeAiOauth` を `write_pending` へ渡す。書けたら `kept_in_pending` を返す（これまでは `ok`）。呼び手が、項目へ書けた応答と保留に残した応答を見分けて `_pick` を使うためである |

- `_refresh_apply`・`_reread`
  - 事後条件: 一時的に Keychain を読めない（`keychain_unavailable`）ことを理由に応答を捨てない（これまでは `changed` として捨てていた）。保留に書ければ `kept_in_pending`、書けなければ `unsaved`。`not_account_local` はそのまま返し、項目が無ければ `changed` を返す。保留には世代・元の組の `pair_hash`・元の `claudeAiOauth` の `oauth_hash` を書く
  - 更新の API の成功の直後に `_refresh_apply` の最初の読み直しで Keychain の項目を読めなければ、組を比べられないので、書き込みを試さずに成功の応答を保留へ書き、書ければ `kept_in_pending`、書けなければ `unsaved` を返す（`_reread` で一時的に読めないときと同じ扱い）。`got` が `ok` でないとき（`rejected`・ほかの失敗）は、保留に書くトークンが無いので今と同じ結果を返す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_refresh_apply` | 更新の API の成功の直後の最初の読み直しが失敗 | ロック・拒否・打ち切り | 最初の `read_auth` の `keychain_unavailable` | 書き込みを試さずに保留へ書く。保留に書ければ `kept_in_pending`、書けなければ `unsaved` | `unsaved` は取得の記録の `error` | 次の確かめで `apply_pending` が当てられるのは、保留に保存できた場合だけ |
| `_refresh_check` | 書き込みの 1 行に収まらない | 認証 JSON が大きい。`claudeAiOauth` が倍に伸びると収まらない | `account_files.refresh_fits` | 更新の API を呼ばずに `skipped` | 無し | claude 自身が更新する |
| `_reread` | 読み直しが一時的に失敗 | ロック・拒否・打ち切り | `read_auth` の `keychain_unavailable` | 保留へ書く。保留に書ければ `kept_in_pending`、書けなければ `unsaved` | `unsaved` は取得の記録の `error` | 次の確かめで `apply_pending` が当てられるのは、保留に保存できた場合だけ |
| `_reread` | 保存先が専用でない・項目が無い | 保存先の確かめで拒否・項目の削除 | `read_auth` の `not_account_local`・`no_credentials` | 保留に書かずに `not_account_local`・`changed` | 今と同じ | 今と同じ |
| `_refresh_apply`・`_reread` | 成功の応答の組も元の組と同じで、POST の間に同じ組のまま期限などが書かれた | claude 自身の更新 | 応答の組と元の組の比較と、`claudeAiOauth` の全体と `before` の比較 | 応答を書かず、保留にも書かずに `fresh` か `changed` | 無し | 後から書かれた値を使う |
| `_refresh_apply` | 成功の応答の組が新しく、元の組の期限などが POST の間に変わった | claude 自身の期限の書き込み | 応答の組と元の組の比較 | 元の組が残っていれば、Keychain への書き込みを試す（元の組の期限の変更は応答を捨てる理由にしない） | 無し | 書き込みが偽なら `_reread` が扱う |
| `_reread` | 書き込みが偽の後の読み直しで、元の組が残っている（応答の組は新しい） | 書き込みの失敗 | 読み直した組と元の組の比較 | Keychain へ書き直さず、応答を保留へ保存する（書ければ `kept_in_pending`、書けなければ `unsaved`） | `unsaved` は取得の記録の `error` | 次の確かめで `apply_pending` が当てる |
| `write_pending` | macOS で設定ディレクトリをほかの利用者が読める・確かめられない | 権限・ACL・所有権を無視するボリューム | 書く前の確かめ | `write_pending` は保留を書かずに偽を返し、呼び出した `_keep` が `unsaved` を返す | `unsaved` は取得の記録の `error` | 更新の API を呼ぶ前の確かめを通った後に置き場が変わった場合だけ起きる。置き場を直しても、元のリフレッシュトークンが更新で無効になっていれば、claude 自身の更新か再ログインが要る |
| `_refresh_check` | macOS で保留の置き場を確かめられない | 権限・ACL・所有権を無視するボリューム | `pending_safe` の偽 | 更新の POST を送らずに `skipped` | 無し | claude 自身が更新する。置き場を直せば次の取得で更新できる |
| `apply_pending_read` | macOS で設定ディレクトリか保留のファイルを確かめられない | 権限・ACL・所有権を無視するボリューム・ファイルのモード・別の持ち主のファイル | 開く前の持ち主とモード・`owner_only` の偽 | 保留を読まず・当てず・消さずに `untrusted`。Keychain の項目は読まない。使用率の取得は自分で資格情報を読んで取得し、更新の API を呼ばない | 無し | 置き場とファイルを直せば、次の確かめで `seal` を確かめて当てる |
| `apply_pending_read` | macOS で `seal` が合わない・確かめられない | 権限が緩い間の書き換え・`seal` の無い保留・形の違う `seal`・UTF-8 に変換できない文字列 | `seal` の形の確かめ・UTF-8 への変換・`pending_seal` の比較 | 当てず・使用率の取得に渡さず・消さずに `untrusted` | 無し | 組が変われば捨てる |
| `_credentials`・`_fetch_locked` | 書けない保留が残るときの GET が 401 | トークンが取り消された | GET の状態 | Keychain のトークンの 401 なら、保留のトークンが使えてアクセストークンが違う場合だけ、保留のトークンで 1 度取り直す（`_send_or_spare`）。保留のトークンの 401 か、取り直しも 401 なら `http-401` を記録する。更新の POST は送らない | `http-401` | 組が変われば保留は捨てられる |
| `_get_with_refresh` | 期限間近の更新の応答を Keychain に書けず保留に残した（`kept_in_pending`） | 書き込みの失敗・ロック | `_refresh` の結果 | `_pick` で選ぶ。Keychain のトークンがまだ期限内ならそれで先に GET し、401 か送る直前の期限切れなら更新後のトークンで 1 度送り直す（`_send_or_spare`）。Linux で認証ファイルへ書けなかった回も同じ | 取得の結果 | 次の確かめで `apply_pending_read` が保留を当てる |
| `apply_pending_read` | 当てる中身が書き込みの 1 行に収まらない | ほかの欄（`mcpOAuth` など）か応答が大きい | `write_fits` | 書かずに保留を残して `unwritable`。使用率の取得は `_pick` で選ぶ。Keychain のトークンが使えればそれで取得し、使えず保留のトークンが期限内で `scopes` に `user:profile` がある（`scopes` 欄が無い場合は送るときの確かめと同じく持つとみなす）ならそれで取得する。どちらも更新の API を呼ばず、保留を確かめ直さない | 無し | 次の確かめで測り直し、収まれば当てる。組が変われば捨てる |
| `_reread` | 保留に書けない | 容量・I/O | `write_pending` の偽 | 今の `unsaved` の扱い | 今と同じ | 今と同じ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_reread` | 読み直しが新しい組なら保存せず `ok`、元の組なら保存して `kept_in_pending` | 3 つ目の組なら保存せず `fresh` か `changed`。組の変わらない応答で、全体が `before` と違えば保存せず `fresh` か `changed` | 打ち切り・ロックで読めなければ保存して `kept_in_pending`。`not_account_local` では保存しない |
| `apply_pending_read` | 新しい組の保留を当てて `written` を返し、取得は当てた後の資格情報を読む。保留が不要と判定された場合と、行の上限を超えて書き込みを試さなかった場合は、確かめに読んだ資格情報を返し、取得は読み直さない。書く直前に別の更新を見つけた・書き込みに失敗した場合は `kept` で、取得を見送る | 元の組の期限だけが変わっても新しい組の保留は当てる。組の変わらない保留は全体が `before` と違えば捨てる。`before` の無い旧版の保留も当てる。ただし組が同じで期限が今より前の旧版の保留は、期限のほかが今と同じなら捨て、スコープなどが違えば当てずに消さずに残す | 新しい組が既に保存されていれば書かずに捨てる。1 行に収まらなければ残して `unwritable`。ほかの欄が短くなれば当てる。macOS で設定ディレクトリか保留のファイルを確かめられなければ、壊れた保留も読まず消さずに、項目も読まずに `untrusted`。別の持ち主の保留も `untrusted`。`seal` が合わなければ、権限を締め直した後でも当てずに `untrusted`。組が 64 バイトを超えても `base` を鍵にした `seal` は合わない。`before` を消した保留も合わない。形の違う `seal`・UTF-8 に変換できない文字列・ACL が読むことを拒む保留は、例外を上げずに `untrusted` |
| `_refresh_apply` | 組が変わっていれば書かない | 使っている子がいるアカウントは更新しない | 書き込みの失敗で新しいトークンが保留に残る。最初の読み直しがロックで失敗すると、`replace_auth` を一度も呼ばずに保留に残る |
| `_refresh_check` | 収まる中身なら更新へ進む | 収まらない中身なら更新の API を呼ばずに `skipped` | — |

## 契約の値

満たす決定: 決定 7・8

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `CLAUDE_SECURESTORAGE_CONFIG_DIR` | 環境変数の宣言 | `plugins/ndf/contracts/domains/env.json` | `area: accounts`・`set_by: user`・`type: path`・`child: account-only-drop` |
| `NDF_SHARED_SECURESTORAGE_CONFIG_DIR` | 環境変数の宣言 | 同上 | `area: accounts`・`set_by: ndf`・`type: path`・`child: account-set`。登録済みアカウントの子の中で、外す前の `CLAUDE_SECURESTORAGE_CONFIG_DIR` を持つ。親にこの変数があれば親の値、無ければ親の `CLAUDE_SECURESTORAGE_CONFIG_DIR`、どちらも無ければ入れない |
| `account-only-drop` | 列 `child` の値 | 同上 | 登録済みアカウントの子（`session_env.account_env`）と、登録・ログアウトの環境（`account_login.auth_env`）でだけ外す。従量の接続の子と API キーの子には渡す。既存の `account-drop` は、この 3 種類の子のすべてで外す |
| `relay.keychain` | 設定値 | `plugins/ndf/contracts/limits/relay.keychain.json` | 10 秒（ラッパーが操作なしに打つ経路。`read_by` は `ndf.domains.relay.account_files`） |
| `relay.keychain-prompt` | 設定値 | `plugins/ndf/contracts/limits/relay.keychain-prompt.json` | 120 秒（登録・削除。`read_by` は同上） |
| `relay.keychain-recheck` | 設定値 | `plugins/ndf/contracts/limits/relay.keychain-recheck.json` | 60 秒（判定を使い回す上限と、既定の Keychain のパスを引き直すまでの間隔。`read_by` は `ndf.domains.relay.launch_inputs`・`ndf.domains.relay.account_dir`） |

秒数を持つ同じ事実は 3 つのファイルの 1 か所ずつにだけ置き、コードへ数値を書かない。`session_env.account_env` と `account_login.auth_env` は、外す変数を `account-drop` と `account-only-drop` の 2 つの値で宣言から引くように変える。`session_env._without_auth` は `metered_env`・`key_env` と共有しているので変えず、`account_env` の中で `account-only-drop` の変数を外す。`account_env` は外す前の値を `NDF_SHARED_SECURESTORAGE_CONFIG_DIR` に入れ、`metered_env` はその値を `CLAUDE_SECURESTORAGE_CONFIG_DIR` へ戻す（設計文書の決定 7）。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `auth_env`・`session_env.account_env` | 親に `CLAUDE_SECURESTORAGE_CONFIG_DIR` があっても子の環境に入らない | 親に無い場合も入らない | — |
| `session_env.account_env` | 親の `CLAUDE_SECURESTORAGE_CONFIG_DIR` の値が `NDF_SHARED_SECURESTORAGE_CONFIG_DIR` に入る。親に `NDF_SHARED_SECURESTORAGE_CONFIG_DIR` があれば、その値が優先する | どちらも無ければ `NDF_SHARED_SECURESTORAGE_CONFIG_DIR` は入らない | — |
| `session_env.metered_env`・`session_env.key_env` | 親に `CLAUDE_SECURESTORAGE_CONFIG_DIR` があれば、子の環境に親の値のまま入る。親が登録済みアカウントの子なら、`NDF_SHARED_SECURESTORAGE_CONFIG_DIR` の値が `CLAUDE_SECURESTORAGE_CONFIG_DIR` へ戻り、`NDF_SHARED_SECURESTORAGE_CONFIG_DIR` は入らない | 親に無ければ入らない。保存した従量の接続の設定にこの変数があれば、設定の値が優先する | — |
