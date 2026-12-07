# relay: macOS でも子を止めて切り替え、Keychain のロックと消えた作業ディレクトリを正しく案内するの詳細設計（#5331）

元の設計書: [issue-5331-design.md](./issue-5331-design.md)

## モジュールマップ

```text
plugins/ndf/
├── bin/
│   ├── ndf                         … 最初に作業ディレクトリを確かめる（変更）
│   └── start.py                    … cwd_label と emit_cwd_missing を足す（変更）
├── cli/src/ndf_cli/
│   └── launch.py                   … main の最初で作業ディレクトリを確かめる（変更）
├── contracts/limits/
│   └── relay.keychain-recheck.json … read_by に account_files を足す（変更）
├── src/ndf/adapters/
│   └── keychain.py                 … keychain_info を足す（変更）
├── src/ndf/domains/relay/
│   ├── child_reap.py *             … 子を強制終了して終わりを待つ手順（新設）
│   ├── wrapper_stop.py             … _stop_child が reap_child を呼ぶ（変更）
│   ├── launch_target.py            … _reaped が reap_child を呼ぶ（変更）
│   ├── account_files.py            … keychain_locked を足す（変更）
│   ├── account_login.py            … _read_pending_item がロックを確かめる（変更）
│   └── account_register.py         … locked の文を直す（変更）
└── skills/development-workflow/references/
    └── relay.md                    … 子の止め方とロックの案内の記述（変更）
```

依存の向き: `wrapper_stop`・`launch_target` → `child_reap`（`child_reap` は relay のほかのモジュールを読まない）。`account_login` → `account_files` → `adapters/keychain`。`bin/ndf` → `bin/start.py`。ランチャーはプラグインのどれにも依存しない。どれも一方向で、輪は無い。

分け方の理由: 決定 2（子を止める手順を 1 か所に寄せる）。`child_reap` を `wrapper_stop` の中に置かないのは、`launch_target` が `wrapper_stop` を import すると `wrapper_stop` → `wrapper_launch` → `launch_target` の輪になるためである。ロックの判定を `account_files` に置くのは、Keychain の項目を読む手（`item_read`）と `security` の待ちの上限（`QUIET_LIMIT`・`PROMPT_LIMIT`）が既にそこにあり、`keychain_failure`（純粋な文の組み立て）に外部コマンドを持ち込まないためである。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/relay/child_reap.py` | 新設 | 擬似端末の子を強制終了し、待つ間マスター側を読み捨てて終わりを確かめる | `os`・`select`・`errno` | モジュール | `reap_child`（新設） |
| `plugins/ndf/src/ndf/domains/relay/wrapper_stop.py` | 変更 | ラッパーの子を止める手順 | `child_reap` | `StopSteps` | `_stop_child`（変更）、`_terminate_by`（削除） |
| `plugins/ndf/src/ndf/domains/relay/launch_target.py` | 変更 | 起動の関所（登録したアカウントの子が claude になれたかを確かめる手順）の子の後始末 | `child_reap` | モジュール | `_reaped`（変更） |
| `plugins/ndf/src/ndf/adapters/keychain.py` | 変更 | `security` の呼び出し | `subprocess` | モジュール | `keychain_info`（新設） |
| `plugins/ndf/src/ndf/domains/relay/account_files.py` | 変更 | 登録用の Keychain の読み書き | `adapters/keychain` | モジュール | `keychain_locked`（新設。ロックされた既定の Keychain のパスか None） |
| `plugins/ndf/contracts/limits/relay.keychain-recheck.json` | 変更 | 設定 `relay.keychain-recheck` の契約 | — | JSON | `read_by` に `ndf.domains.relay.account_files` を足す |
| `plugins/ndf/src/ndf/domains/relay/account_login.py` | 変更 | ログインした資格情報の読み取り | `account_files`・`account_register` | モジュール | `_read_pending_item`（変更） |
| `plugins/ndf/src/ndf/domains/relay/account_register.py` | 変更 | 登録の失敗の文 | `account_files` | モジュール | `keychain_failure`（変更: `locked` の文と引数 `keychain_file`） |
| `plugins/ndf/bin/start.py` | 変更 | 依存の欠けと作業ディレクトリの欠けの結果 JSON | 標準ライブラリ | モジュール | `cwd_label`（新設）、`emit_cwd_missing`（新設） |
| `plugins/ndf/bin/ndf` | 変更 | エントリポイント | `bin/start.py` | シェル | `stop_cwd_missing`（新設のシェル関数） |
| `plugins/ndf/cli/src/ndf_cli/launch.py` | 変更 | ランチャーのエントリポイント | `os`・`sys` | モジュール | `main`（変更）、`cwd_label`（新設） |

## 子の停止（A: #5329）

満たす決定: 決定 1・2・7、受け入れ条件 1・2・4

直す理由: macOS では、終わりかけの子が端末を閉じるとき、端末に残った出力がマスター側で読まれるのを待つ。誰もマスター側を読まないと、SIGKILL の後も子は終了の途中のまま残り、`isalive()` が真のままになる（設計書の決定 1）。そのため、この設計では、終わりを待つ間マスター側を読み捨てる。

起動の関所は、登録したアカウントで子を起動するとき、子が claude になれたかを確かめる手順（`launch_target.py`）である。子が claude になれなければ、`_reaped` で子を止める。

分け方の理由: 決定 2。止める期限の時計（`clock`）と待ちの単位（`tick`）を引数で受け、ラッパー（`self.clock`・`self.s.tick`）と起動の関所（`time.monotonic`・`0.05`）の両方が同じ関数を呼べるようにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `reap_child` | `plugins/ndf/src/ndf/domains/relay/child_reap.py` | 新設 | `reap_child(child: Any, deadline: float, clock: Callable[[], float], tick: float) -> bool` | 子を `terminate(force=True)` で止め、終わりを確かめたら真。`deadline` を過ぎても `2 × tick` 秒の猶予の間は確かめを続け、猶予が尽きても子が生きていれば偽。待つ間はマスター側を読み捨てる |
| `StopSteps._stop_child` | `plugins/ndf/src/ndf/domains/relay/wrapper_stop.py` | 変更 | 変えない（`(self, sec, deadline=None) -> bool`） | 期限を決めて `reap_child(sec.child, deadline, self.clock, self.s.tick)` を返す |
| `_reaped` | `plugins/ndf/src/ndf/domains/relay/launch_target.py` | 変更 | 変えない（`(child) -> bool`） | `reap_child(child, time.monotonic() + limits.seconds("relay.child-exit"), time.monotonic, 0.05)` を返す（`relay.child-exit` は子の終わりを待つ秒の設定で、5 秒。今の `_reaped` と同じ読み方） |

- `reap_child`
  - 事前条件: `child` は `isalive()`・`terminate(force)` を持つ。`fd` の属性が無い子（テストの子）では、fd を読まずに `tick` の秒ずつ眠って `isalive()` を見る。`delayafterterminate` の属性が無い子では、待ちを縮めずに `terminate(force=True)` をそのまま打つ（今の `_terminate_by` と同じ）。2 つの属性の有無は別々に扱う
  - 事後条件: 真なら `child.isalive()` が偽。偽なら、最後の確かめの猶予（下）が尽きた後の `isalive()` も真だった。返るのは遅くとも、期限を過ぎたと分かった時刻から `2 × tick` 秒後の頃である。`child.fd` は開いたまま（閉じない。決定 1）
  - 副作用: シグナルを送る。マスター側の fd を読む（読んだ分は捨て、端末へも画面の記録へも渡さない。決定 2）。`delayafterterminate` は呼ぶ間だけ `min(元の値, max(0, 残り) / 4)` に縮め、終われば戻す（今の `_terminate_by` と同じ）。`max(0, …)` を外すと、期限を過ぎてから呼ばれたとき負の秒になり、`PtyProcess.terminate()` の中の `time.sleep` が `ValueError` を投げて子を回収できない
  - テストで差し替える入口: `clock` は引数で渡す。EOF・`EIO` の後と `fd` の無い子で眠る `time.sleep` は、`child_reap.time.sleep` を `clock` を進める関数に差し替える。どのテストも本物の時間を待たない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `reap_child` | 読むと `OSError`（`EIO` など） | 子の側の端末が閉じた | `os.read` | 以後は読まずに `select` を使わず `tick` の秒ずつ `isalive()` を見る | 無し | 無し |
| `reap_child` | 読むと 0 バイト | EOF | `os.read` | 同上 | 無し | 無し |
| `reap_child` | `select` が `ValueError`・`OSError` | fd が -1 か閉じている（待ちの秒は `max(0, …)` で負にしないので、期限を過ぎたことでは起きない） | `select.select` | 同上 | 無し | 無し |
| `reap_child` | 期限までに終わらない | 子が終わらない | 期限の確かめ | 最後の確かめの猶予（下）が尽きた後も真なら偽を返す | 呼び手が今の `CHILD_ALIVE` で止まる（今と同じ） | 呼び手が次の子を起動しない（今と同じ） |

`select` の待ちは `max(0, min(tick, 残り))` 秒とする。残りが負のまま `select.select` に渡すと `ValueError` になり、上の表で「fd が閉じている」と扱われて読み捨てが抜けるためである。

期限を過ぎたら、偽を返す前に、最後の確かめとして `2 × tick` 秒の猶予を置く（決定 1）。猶予の期限は、期限を過ぎたと分かった時刻（`clock()` の値）に `2 × tick` を足した時刻である。回数ではなく時刻で区切るのは、`select` が読めるデータか EOF があれば待たずに返るためである。回数で区切ると、読み捨てで子が終了の処理を再開しても、終わったと観測できる前に確かめを使い切りうる。

猶予の間の確かめ方は、期限の前の待ちと同じである。

1. `select` を最大 `max(0, min(tick, 猶予の残り))` 秒待ち、読めた分を捨てる
2. EOF・`EIO` の後と `fd` の無い子では、`select` の代わりに `max(0, min(tick, 猶予の残り))` 秒眠る
3. `isalive()` を見る。偽なら真を返す
4. 猶予の残りが 0 以下なら偽を返す（直前の 3 で `isalive()` が真だった）。そうでなければ 1 へ戻る

読めるデータが続く間は、`select` がすぐ返って 1〜3 を繰り返し、そのたびに出力を読み捨てる。この間も猶予の期限までは `isalive()` を見続けるので、読み捨ての直後に子が終わる場合を取りこぼさない。

最後の確かめを置くのは、期限を既に過ぎてから `reap_child` が呼ばれる経路があるためである。ラッパーは定期の見回りの中の `_stop_revoked` で古い子を止め、そのときの期限は、子を止めると決めた時刻に `relay.child-exit` の秒を足した `stop_by` である。見回りが遅れて `stop_by` を過ぎてから呼ぶと、待ちの間が 0 秒になる。最後の確かめが無ければ、macOS でマスター側を読めば終わる子を、一度も読まずに「終わらなかった」と判定してしまう。読んだ直後の `isalive()` は子の終わりが間に合わず真になりうるので、猶予の `2 × tick` 秒の間、確かめを続ける。そのため `reap_child` は、期限を過ぎたと分かった時刻から最大 `2 × tick` 秒後に返る。

最後の確かめのテスト（`clock` と `child_reap.time.sleep` を差し替え、本物の時間を待たない）:

| 偽の子 | 確かめること |
| --- | --- |
| 猶予の間ずっと読めるデータがあり、何回か読まれた後に `isalive()` が偽になる | 猶予の期限の前に `select` が何度すぐ返っても、子が終わった時点で真を返す |
| 猶予の間ずっと読めるデータがあり、最後まで `isalive()` が真 | 猶予の期限を過ぎてから偽を返す。それより前には返さない |
| 猶予の初めに EOF を返し、眠りの後に `isalive()` が偽になる | EOF の後は眠りで待ち、子が終わった時点で真を返す |
| `delayafterterminate` を持ち、期限を過ぎた `deadline` で呼ぶ | `terminate` を呼んだ時の `delayafterterminate` が 0 で、呼んだ後は元の値に戻る |

### 分岐の条件と結果

| 条件 | 結果 |
| --- | --- |
| 呼んだ時点で `isalive()` が偽 | シグナルを送らず真 |
| `terminate(force=True)` が真 | 真 |
| 読み捨てと待ちの間に `isalive()` が偽になった | 真 |
| 期限を過ぎ、猶予の `2 × tick` 秒の間に `isalive()` が偽になった | 真 |
| 期限を過ぎ、猶予が尽きた後の `isalive()` も真 | 偽 |

## Keychain のロック（B: #5326）

満たす決定: 決定 3・4、受け入れ条件 5・6・7

分け方の理由: `security` を打つ手は `adapters/keychain` に、期限と「登録用の確かめ」は `account_files` に、文は `account_register.keychain_failure` に置く今の分け方に合わせる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `keychain_info` | `plugins/ndf/src/ndf/adapters/keychain.py` | 新設 | `keychain_info(path: Path, seconds: float) -> Result` | `security show-keychain-info <path>` を打ち、終了コードを今の `_KINDS` で種類にした `Result` を返す（値は持たない） |
| `keychain_locked` | `plugins/ndf/src/ndf/domains/relay/account_files.py` | 新設 | `keychain_locked() -> Optional[Path]`（引数なし。`security` の 2 つのコマンドはどちらも環境変数を使わない） | 既定の Keychain のパスを `keychain.default_keychain_path` で引き、`keychain_info(パス, 残りの秒)` が `locked` ならそのパスを返す。引けない・ほかの結果・待ちの秒が尽きたときは None |
| `_read_pending_item` | `plugins/ndf/src/ndf/domains/relay/account_login.py` | 変更 | 変えない | 項目が無く予備のファイル（claude が Keychain に書けないときに設定ディレクトリへ置く `.credentials.json`）があり、`keychain_locked()` がパスを返したら `keychain_failure(Result("locked"), name, keychain_file=<そのパス>)` で止まる。それ以外は今と同じ |
| `keychain_failure` | `plugins/ndf/src/ndf/domains/relay/account_register.py` | 変更 | 引数 `keychain_file: Optional[Path] = None` を足す。ほかは変えない | `locked` の文を、ロックを確かめた Keychain のパスがあるか（`keychain_file`）で 2 つに分ける（決定 4。下の表）。`<add か remove>` は今の `retry` の組み立てのまま |

`locked` の文（決定 4）:

| 場面 | `keychain_file` | 文 |
| --- | --- | --- |
| 予備のファイルの経路で、既定の Keychain のロックを確かめた | ロックを確かめたパス | 「Keychain（<パス>）がロックされている（SSH のセッションでは自動で解除されない）。security unlock-keychain <パス> で解除してから ndf relay account <add か remove> <名前> をやり直す」 |
| 項目の読み取り・書き込み・削除が直接 `locked` を返した（どの Keychain かは分からない） | None | 「Keychain がロックされている（SSH のセッションでは自動で解除されない）。資格情報を置く Keychain を security unlock-keychain <Keychain のファイル> で解除してから ndf relay account <add か remove> <名前> をやり直す（検索の対象の Keychain は security list-keychains で一覧できる）」 |

文に入れるパスは `shlex.quote` で囲む（パスに空白があってもそのまま打てるようにする）。

- `keychain_locked`
  - 事前条件: macOS（`_read_pending_item` は macOS の経路だけで呼ばれる）
  - 待ちの秒: 2 つの `security` の待ちを合わせて、設定 `relay.keychain`（`QUIET_LIMIT`。10 秒）の秒までにする。呼んだ時刻にその秒を足した時刻を期限とし、パスを引く `default_keychain_path` にはその秒を、`keychain_info` には期限までの残りの秒を渡す。残りが 0 以下なら `keychain_info` を打たずに None を返す。登録を続けられないと分かった後の診断で、利用者の操作を待たないので、許可の画面へ応答する時間を残す `relay.keychain-prompt`（`prompt_seconds()`。120 秒）は使わない。使うと、案内が出るまで最大 120 秒待たせる。`relay.keychain` の契約の `read_by` には `account_files` が既にある
  - `default_keychain_path` の 2 つ目の値（失敗の後に引き直すまでの秒）: `account_dir.look_up_keychain_path` と同じ設定 `relay.keychain-recheck` を `limits.seconds` で読む。`account_dir` は `account_files` を import しているので、`account_files` からは `account_dir.RECHECK_LIMIT` を読まず、設定の名前を文字列で書く。そのため `account_files` がこの設定の新しい読み手になり、設定の契約（`plugins/ndf/contracts/limits/relay.keychain-recheck.json`）の `read_by` に `ndf.domains.relay.account_files` を足す。足さないと `ndf check` の `limit-readers` が未宣言の読み手として止める
  - テストで差し替える入口: `_read_pending_item` のテストは `account_files.keychain_locked` を差し替える。`keychain_locked` のテストは `keychain.default_keychain_path` と `keychain.keychain_info` を差し替える
  - 事後条件: パスを返すのは、`show-keychain-info` が終了コード 36 を返したときだけ
  - 副作用: `security` の起動の回数は、そのプロセスで既定の Keychain のパスを引けているかで決まる。引けていなければ 2 回（パスを引く `default-keychain -d user` と `show-keychain-info`）、引けていれば 1 回（今の `default_keychain_path` は引けた値をプロセスの間持つ。この設計で足すものではない）。前の失敗から `relay.keychain-recheck` の秒が過ぎていなければ、パスを引かず 0 回で None になる。`account add` は 1 回の登録で終わるプロセスなので、ふつうは 2 回になる。終了コード 36 を `locked` とする対応は今の `_KINDS` にある

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `keychain_locked` | 既定の Keychain のパスを引けない | `security default-keychain` の失敗 | `keychain.default_keychain_path` が None | None | 今の「claude が Keychain に書けなかった」の文（受け入れ条件 7） | 無し |
| `keychain_locked` | パスを引くのに待ちの秒を使い切った | 応答の遅れ | 期限までの残りが 0 以下 | `keychain_info` を打たずに None | 同上 | 無し |
| `keychain_locked` | `security` を起動できない・時間切れ・36 でも 0 でもない | 環境・応答なし | `keychain_info` の `kind` | None | 同上 | 無し |
| `_read_pending_item` | ロック | 既定の Keychain（ふつうは login.keychain）がロックされている | `keychain_locked` がパスを返した | `LoginError("precondition", <決定 4 の、パスを入れた文>)` で止める | 決定 4 の、パスを入れた文。終了コードは今の `precondition`（3） | 利用者が解除してから打ち直す |

## 消えた作業ディレクトリ（C: #5330）

満たす決定: 決定 5・6、受け入れ条件 8・9・10

分け方の理由: `bin/ndf` は結果 JSON を自分で組まず、今の `stop_deps_missing` と同じに `start.py` の関数へ渡す。ランチャーの表示の求め方は 1 つの関数に置き、`main` から呼ぶ。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `cwd_label` | `plugins/ndf/bin/start.py` | 新設 | `cwd_label(environ: Mapping[str, str]) -> str` | `PWD` が `/` で始まればその値、そうでなければ（無い・相対）「（不明）」 |
| `emit_cwd_missing` | `plugins/ndf/bin/start.py` | 新設 | `emit_cwd_missing(environ: Mapping[str, str]) -> int` | `cwd_label(environ)` を表示にして、結果 JSON（`tool: cli`・`status: stopped`・`cause.kind: precondition`・`summary`: 「作業ディレクトリ <表示> が無い。在るディレクトリへ移ってから実行し直す」）を標準出力へ 1 行で出し、同じ `summary` の文を標準エラーへも書き、終了コードの表（`plugins/ndf/contracts/facts/exit-codes.json`）の `precondition` の値（3）を返す。今の `emit_deps_missing` と同じ出し方である |
| `stop_cwd_missing` | `plugins/ndf/bin/ndf` | 新設（シェル関数） | `stop_cwd_missing` | `python3 -I` で `emit_cwd_missing(os.environ)` を呼び、その終了コードで `exit` する。`PWD` の読み分けはしない（`start.py` の `cwd_label` に任せる） |
| `cwd_label` | `plugins/ndf/cli/src/ndf_cli/launch.py` | 新設 | `cwd_label(environ: Mapping[str, str]) -> str` | `PWD` が絶対パスならその値、そうでなければ「（不明）」 |
| `main` | `plugins/ndf/cli/src/ndf_cli/launch.py` | 変更 | 変えない | 最初に `Path.cwd()` を打ち、`OSError` なら `ndf: 作業ディレクトリ <cwd_label> が無い。在るディレクトリへ移ってから実行し直す` を標準エラーへ出して `PRECONDITION` を返す |

- `bin/ndf` の確かめ: プラグインの根と `plugin.json` を読んだ直後（uv を探す前）に `if ! pwd -P >/dev/null 2>&1; then stop_cwd_missing; fi` を置く。`root` の今の求め方（`cd -P "$(dirname "$self")"` の絶対パス。変えない）は作業ディレクトリに依らないので、確かめより前に置いてよい。`bin/ndf` を相対パスで打つと、消えた作業ディレクトリではシェルがファイルを見つけられず、このファイルに届かない。届いたときの `$self` は絶対パスか、PATH の上の絶対パスのリンクである
- テスト: 表示の 3 通り（`PWD` が絶対・相対・無い）と結果 JSON・終了コードは、`tests/bin/test_start.py` から `start.emit_cwd_missing` を同じプロセスで呼んで確かめる。`bin/ndf` を子のプロセスで打つテストは置かない。シェルの `pwd -P` の分岐は、Mac の手元で消えた作業ディレクトリから `bin/ndf relay run` を直す前と後に打ち、コマンドと結果を実装の PR に残す（設計書の決定 5・7）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `bin/ndf` | 作業ディレクトリが読めない | 消えた・権限が無い | `pwd -P` の失敗 | 止める | 結果 JSON（`precondition`）・終了コード 3 | 在るディレクトリへ移って打ち直す |
| `bin/ndf` | `python3` が無い | 環境 | `stop_cwd_missing` の `python3` | 今の `stop_deps_missing` と同じ（シェルの誤りの終了コードのまま） | `python3` の誤り | 今と同じ |
| `main` | 作業ディレクトリが読めない | 同上 | `Path.cwd()` の `OSError` | 止める | 標準エラーの 1 行・終了コード 3 | 同上 |

権限が無いために作業ディレクトリが読めない場合も「無い」と出す。どちらも利用者の手当ては「在る・読めるディレクトリへ移る」で同じであり、`getcwd` の誤りの種類で文を分ける分岐を増やさない。

### 分岐の条件と結果

| 条件 | `bin/ndf` | ランチャー |
| --- | --- | --- |
| 作業ディレクトリが読める | 今と同じ | 今と同じ |
| 読めない・`PWD` が絶対パス | `summary` に `PWD` の値・終了コード 3 | 1 行に `PWD` の値・終了コード 3 |
| 読めない・`PWD` が無いか相対 | `summary` に「（不明）」・終了コード 3 | 1 行に「（不明）」・終了コード 3 |

## 文書（relay.md）

満たす決定: 決定 1・4

`plugins/ndf/skills/development-workflow/references/relay.md` の子の止め方の行（「強制終了しても `relay.child-exit` の秒のうちに子が終わらなければ…」）に、待つ間マスター側を読み捨てることを 1 文足す。Keychain のロックの案内の記述があれば、決定 4 の文に合わせる。
