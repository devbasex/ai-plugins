# NDF のコマンド: 依存の環境を uv.lock の中身ごとに分ける詳細設計（#4006）

元の設計書は [issue-4006-design.md](./issue-4006-design.md) にある。この文書は、設計書の決定 1〜5 と構成要素をファイルと関数の粒度へ下ろす。別ファイルにした理由は、関数を 2 つ以上新設し、既存の関数（`child_command._boot`）のシグネチャを変えるためである。

## モジュールマップ

```text
plugins/ndf/
├── bin/
│   ├── ndf                     起動スクリプト（シェル）
│   ├── launch_info.py*         起動の情報のスクリプト（環境の名前・状態・作成）
│   └── start.py                起動の補助（使用中のロック・片付けの予定の確かめ）
├── src/ndf/
│   ├── core/cli_venv.py*       環境の名前と記録の規則（標準ライブラリだけ）
│   ├── child_command.py        NDF の子の argv と起動の 1 行
│   ├── progress/run.py         別のセッションで NDF の子を起動する
│   ├── progress/gate/entry.py  os.execv で NDF の子へ置き換わる
│   └── domains/hooks/env.py    hook の環境と、NDF のコマンドの環境の片付け
├── contracts/limits/
│   ├── hook.venv-keep.json
│   └── cli.venv-prune-interval.json*
└── tests/
    ├── bin/test_launch_info.py*
    ├── bin/test_start.py
    ├── domains/hooks/test_env.py
    └── test_child_command.py*
docs/specifications/ndf-rebuild.md   決定 89 の表の NDF のコマンドの行
```

依存の向きは、次の一方向である。

- `bin/ndf` → `bin/launch_info.py` → `core/cli_venv.py`
- `bin/start.py` → `core/cli_venv.py`・`domains/hooks/env.py`
- `child_command.py`・`progress/run.py`・`progress/gate/entry.py` → `core/cli_venv.py`
- `domains/hooks/env.py` → `core/cli_venv.py`・`domains/hooks/tables.py`

`core/cli_venv.py` は標準ライブラリだけを読み、NDF のほかのモジュールを読まない。循環は無い。

分け方の理由: 名前の規則・記録のファイルの開き方・ロックの取り方・退避の手順は、起動・NDF の子・片付けの 3 者が同じものを使う。そのため `core/cli_venv.py` の 1 か所に置く（決定 2・決定 3）。毎回の起動で走るのは、`launch_info.py` と `start.py` の確かめだけにする。片付けを始める処理と片付けそのものは `env.py` に置く。`start.py` は予定時刻を過ぎたときだけ `env.py` を読む。そのため、ふだんの起動の所要に `env.py` の import が入らない（決定 4）。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/core/cli_venv.py` | 新設 | 環境の名前と、来歴・使用の記録とロックの規則を 1 か所に持つ | 標準ライブラリ | `Paths`・`State`・`CliVenvError`・モジュール | `lock_hash`、`paths`、`env_id`、`open_record`、`read_marker`、`write_marker`、`hold`、`mark_used`、`state_of`、`retire_to_trash`、`remove_trash`、`only_uv_made`、`hold_running`、`remember_id`・`current_id`、`mark_used_current` |
| `plugins/ndf/bin/launch_info.py` | 新設 | 環境のパスと状態を返し、`--create` で環境を作る | `core/cli_venv.py` | `LaunchError`・モジュール | `describe`、`create`、`run_uv`、`main` |
| `plugins/ndf/bin/ndf` | 変更 | `launch_info.py` の 5 行で環境を決め、その Python で同期して起動する | `bin/launch_info.py` | シェル | 39 行目の `python3 -c` を置き換える手順、環境が無いと返ったときに `launch_info.py --create` をもう 1 回打つ分岐、`--python` の付与、`NDF_CLI_VENV_ID` の受け渡し |
| `plugins/ndf/bin/start.py` | 変更 | 使用中のロックを持ち、片付けの予定時刻を過ぎていれば片付けを始めさせる | `core/cli_venv.py`・`domains/hooks/env.py` | モジュール | `hold_venv`（新設）、`prune_due`（新設）、`main`（変更） |
| `plugins/ndf/src/ndf/child_command.py` | 変更 | NDF の子の起動の 1 行に、環境の番号の照合とロックを足す | `core/cli_venv.py` | モジュール | `_boot`（変更）、`ndf_command`（変更） |
| `plugins/ndf/src/ndf/progress/run.py` | 変更 | 子を起動する前に `.last-used` を更新する | `core/cli_venv.py` | モジュール | `launch_worker`（変更） |
| `plugins/ndf/src/ndf/progress/gate/entry.py` | 変更 | 置き換える前に `.last-used` を更新する | `core/cli_venv.py` | モジュール | `_cmd_work`（変更） |
| `plugins/ndf/src/ndf/domains/hooks/env.py` | 変更 | hash の規則を共有のモジュールへ移し、NDF のコマンドの環境の片付けを足す | `core/cli_venv.py`・`domains/hooks/tables.py` | `Ident`・モジュール | `lock_hash`（変更）、`kick_cli_prune`（新設）、`prune_cli`（新設）、`_retire_cli_env`（新設）、`main`（変更）、`_managed`（説明だけ） |
| `plugins/ndf/contracts/limits/hook.venv-keep.json` | 変更 | `summary` に、NDF のコマンドの環境の片付けもこの秒を使うことを書き足す | — | — | — |
| `plugins/ndf/contracts/limits/cli.venv-prune-interval.json` | 新設 | 片付けの間隔（`seconds: 86400`） | — | — | — |
| `docs/specifications/ndf-rebuild.md` | 変更 | 決定 89 の表の NDF のコマンドの行を `venv/cli-<uv.lock の hash>` に直す | — | — | — |
| `plugins/ndf/tests/bin/test_launch_info.py` | 新設 | `launch_info` の関数のテスト | `bin/launch_info.py` | モジュール | — |
| `plugins/ndf/tests/bin/test_start.py` | 変更 | `hold_venv` と片付けの起動のテスト | `bin/start.py` | モジュール | — |
| `plugins/ndf/tests/domains/hooks/test_env.py` | 変更 | 片付けのテスト | `domains/hooks/env.py` | モジュール | — |
| `plugins/ndf/tests/test_child_command.py` | 新設 | 子の起動の 1 行と、子を起動する前の時刻の更新のテスト | `child_command.py`・`progress/run.py`・`progress/gate/entry.py` | モジュール | — |

## 環境の名前と記録の規則（`core/cli_venv.py`）

満たす決定: 決定 1・決定 2・決定 3・決定 4・決定 5、受け入れ条件 1・2・6、I1〜I4

分け方の理由: 記録のファイルの扱いは、開く（`open_record`）・中身を確かめる（`read_marker`）・置く（`write_marker`）・ロックを取る（`hold`）の 4 つに分ける。ほかの関数は、この 4 つを組み合わせる。設計書の決定 3 の「記録のファイルの開き方」の手順 1〜5 が、この 4 つにそのまま当たる。退避の手順（`retire_to_trash`・`remove_trash`）も、片付けと `--create` の両方が使う。そのためここに置く（決定 4・決定 5）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `lock_hash` | `cli_venv.py` | 新設 | `(plugin_root: Path) -> str` | `<plugin_root>/uv.lock` のバイト列の sha256 の先頭 16 字を返す |
| `paths` | `cli_venv.py` | 新設 | `(venv_root: Path, digest: str) -> Paths` | 環境・来歴のマーカー・`.last-used`・`.in-use` の 4 つのパスを返す |
| `env_id` | `cli_venv.py` | 新設 | `(path: Path) -> Optional[str]` | パスがリンクでないディレクトリなら `<装置番号>:<inode 番号>` を、そうでなければ `None` を返す |
| `open_record` | `cli_venv.py` | 新設 | `(path: Path, create: bool) -> Optional[int]` | リンクをたどらずに開き（`create=True` なら無いとき作る。`create=False` なら既存のファイルだけを開く）、通常のファイル・所有者が自分・リンク数 1 を確かめた記述子を返す。確かめられなければ閉じて `None` |
| `read_marker` | `cli_venv.py` | 新設 | `(fd: int, kind: str) -> Optional[dict[str, Any]]` | 記述子から先頭 256 バイトまでを読み、`{"ndf": kind, …}` の形の JSON のオブジェクトなら返す |
| `write_marker` | `cli_venv.py` | 新設 | `(path: Path, body: dict[str, Any]) -> bool` | 一時ファイルを既存のパスを開かない作り方で作って書き、置く先が無いか NDF の同じ種類の形のときだけ `os.replace` で置く。置いたら真 |
| `hold` | `cli_venv.py` | 新設 | `(path: Path, shared: bool, wait: bool) -> Optional[int]` | ロックのファイルを `open_record(create=True)` で開いてロックを取り、記述子とパスの番号が一致すれば継承しない記述子を返す。違えば 1 回だけ開き直し、それでも違うか取れなければ `None` |
| `mark_used` | `cli_venv.py` | 新設 | `(p: Paths) -> Optional[str]` | `.in-use` の共有を待って取り、その下で `state_of` を読み直す。「使える」なら環境の番号を `env_id` で取り、`.last-used` が NDF の形なら記述子に対して更新時刻を今にする。共有を放してから、「使える」なら番号を、そうでなければ（片付けが先に退避した、など）`None` を返す。`.last-used` を更新できなくても、環境が使えれば番号を返す。`.in-use` を確かめられず共有を取れないとき（設計書の決定 3 の表の「`.in-use`」の行）は、ロックを持たずに `state_of` を読み、「使える」なら時刻を更新せずに番号を返す。`None` は、環境が「使える」でないときだけに返す |
| `state_of` | `cli_venv.py` | 新設 | `(p: Paths) -> State` | 環境を「無い」「使える」「来歴は一致するが壊れている」「NDF が作っていない」の 4 つに分ける（決定 5 の表） |
| `retire_to_trash` | `cli_venv.py` | 新設 | `(venv_root: Path, env: Path, prefix: str) -> Path` | `mkdtemp(prefix=prefix, dir=venv_root)` で容器を作り、容器と環境の番号を持つ記録を書いてから、環境を容器の中の `env` へ移し、記録のパスを返す |
| `only_uv_made` | `cli_venv.py` | 新設 | `(env: Path) -> bool` | 環境の中をリンクをたどらずにすべて見て、どの項目も設計書の決定 4 の「中身の確かめ」に当たるとき真。直下と `bin` の決まった名前は定数 `UV_VENV_NAMES` に置く。RECORD の各行のパスは、その RECORD のある `site-packages` からの相対として解く |
| `remove_trash` | `cli_venv.py` | 新設 | `(record: Path) -> bool` | 記録の番号と容器・`env` を照合し、すべて一致したときだけ `env`・容器・記録の順に消す（設計書の決定 4 の「退避用のディレクトリの消し方」）。退避の記録の `env` は、`only_uv_made` が偽なら消さない。作成の記録で `env` の番号が null（`env` を作ってから番号を記録するまでの間に止まった）なら、`env` があるときだけ何も消さずに偽を返す。`env` が無く容器が空なら容器と記録を消し、容器が無ければ記録だけを消す。消したら真 |
| `hold_running` | `cli_venv.py` | 新設 | `(prefix: Path, expected: str) -> Optional[int]` | `prefix`（`sys.prefix`）の隣の `.in-use` の共有を待って取り、`prefix` の番号が `expected` と一致すればプロセスの終わりまで持つ記述子を返す。`.in-use` を確かめられないときは、ロックを持たずに番号だけを照合し、一致すれば `None` を返す。番号が一致しないか環境のディレクトリが無ければ `CliVenvError` |
| `remember_id`・`current_id` | `cli_venv.py` | 新設 | `(value: Optional[str]) -> None`・`() -> Optional[str]` | このプロセスが照合に使った環境の番号を覚え、返す（`ndf_command` が子へ載せる） |
| `mark_used_current` | `cli_venv.py` | 新設 | `() -> None` | 今のプロセスの `sys.prefix` が `cli-<hash>` の環境なら、その `.last-used` を `mark_used` で更新する。そうでなければ何もしない |

次の 3 つも、`cli_venv.py` に置く。

| 名前 | 中身 |
| --- | --- |
| `Paths` | 4 つのパス（`env`・`origin`・`last_used`・`in_use`）を持つ不変のデータクラス |
| `State` | 4 つの状態の列挙 |
| `CliVenvError` | 確かめられなかった理由とパスを持つ例外 |

- `open_record`
  - 副作用: `create=True` なら `O_RDWR | O_CREAT | O_NOFOLLOW` で開く（`O_TRUNC` は付けない）。ファイルが無ければ作り、あれば中身を変えずに開く。`create=False` なら `O_RDWR | O_NOFOLLOW` で既存のファイルだけを開き、無ければ `None` を返す
- `write_marker`
  - 事後条件: 置いたときは、置く先が通常のファイルで `body` の中身を持つ。置かなかったときは、置く先の中身と更新時刻は変わらない
  - 副作用: 一時ファイル（`.<名前>.<乱数>.tmp`）を `O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW` で作る。置けなければ消す
- `hold`
  - 事後条件: 返した記述子は `os.set_inheritable(fd, False)` 済みで、番号を環境変数に残さない
- `retire_to_trash`
  - 事前条件: 呼ぶ側が `.in-use` の排他を持つ
  - 副作用: 容器と記録を作り、環境の名前を変える

記録の形は次のとおりである。

| ファイル | 形 |
| --- | --- |
| 来歴のマーカー `cli-<hash>.origin` | `{"ndf": "cli-venv-origin", "dev": <装置番号>, "ino": <inode 番号>}` |
| `cli-<hash>.last-used` | `{"ndf": "cli-venv-last-used"}` |
| `.cli-prune-next` | `{"ndf": "cli-venv-prune-next"}` |
| 退避の記録 `.cli-trash-<…>.json`・作成の記録 `.cli-creating-<…>.json` | `{"ndf": "cli-venv-trash", "container": [<dev>, <ino>], "env": [<dev>, <ino>] か null, "hash": <16 字>}`。`env` が null になるのは作成の記録だけで、容器を作ってから `<容器>/env` の番号を書き込むまでの間である（uv を呼ぶ前） |

### 分岐の条件と結果

`state_of` は上の行から順に当てはめる。

| 条件の組み合わせ | 結果 |
| --- | --- |
| `env` が無い（`os.lstat` が `FileNotFoundError`） | 無い |
| `env` がシンボリックリンクである。または、ディレクトリでない | NDF が作っていない |
| 来歴のマーカーが `open_record` か `read_marker` を通らない、または番号が `env_id(env)` と違う | NDF が作っていない |
| `pyvenv.cfg` が無いか、`bin/python` が実行できるファイルでない（`os.access(…, X_OK)` と `os.path.isfile`） | 来歴は一致するが壊れている |
| 上のどれにも当たらない | 使える |

`hold` の照合は 2 回までで打ち切る。NDF は `.in-use` を消さないので、通常は 1 回目で一致する（決定 3）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `lock_hash` | `uv.lock` が無い・読めない | プラグインの置き方の誤り | `read_bytes` の `OSError` | そのまま投げる（呼び出し元が分ける） | `launch_info` では終了コード 3 | 置き方を直して打ち直す |
| `open_record` | リンク・ディレクトリ・ほかの所有者・リンク数 2 以上 | 利用者が同じ名前で置いた | `os.open` の `ELOOP`・`fstat` | 閉じて `None` | 無し（呼び出し元が決定 3 の表で扱う） | ファイルは変わらない |
| `write_marker` | 置く先が NDF の形でない | 利用者の同じ名前のファイル | 置く前の `open_record`・`read_marker` | 一時ファイルを消して偽 | 無し | ファイルは変わらない |
| `hold` | 番号の照合が 2 回続けて違う | 取る間にパスが置き換わった | `hold` | 閉じて `None` | 無し（呼び出し元が「確かめられない」として扱う） | — |
| `hold_running` | 番号が違う、または環境のディレクトリが無い | 起動が `.last-used` を更新してからロックを取るまでに 7 日を超えたと読め（時計が 7 日以上進んだなど）、その間に片付けが環境を消した | `hold_running` | `CliVenvError` を投げる | 呼び出し元が `deps_missing` の結果 JSON で止まる | 打ち直せば新しい環境で動く |
| `remove_trash` | 容器か `env` の番号が違う・容器にほかのファイルがある | 利用者が差し替えたか置いた | `remove_trash` | 何も消さずに偽 | 無し | 次の片付けでも同じく確かめる |

`hold_running` は、`.in-use` を確かめられない（決定 3 の表の「`.in-use`」の行）ときは、ロックを持たずに番号だけを照合し、一致すれば `None` を返す。例外は投げない。`.in-use` を確かめられない環境は、片付けも排他を取れないので消さない。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 起動（`mark_used`）と片付け | `cli-<hash>.in-use`・`.last-used`・環境のディレクトリ | 起動は共有を待って取る。片付けは排他を待たずに取り、取れなければ消さない（決定 3） | 時刻の更新は何度打っても同じ。片付けが止まっても退避の記録から再開できる |
| 同じ環境を作る複数の起動（`--create`） | `cli-<hash>.in-use`・`venv/cli-<hash>` | 排他を待って取り、排他の下で `state_of` を読み直す（決定 5） | 待った起動は、作られた環境を読んで作らずに返る |
| NDF のプロセス・NDF の子（`hold_running`）と片付け | `cli-<hash>.in-use` | プロセスの終わりまで共有を持つ。記述子は継承しない | OS がプロセスの終わりにロックを放す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `lock_hash` | `domains/hooks/env.py` の `lock_hash` | `env.py` を読んだ | 規則を移す。`env.lock_hash` はこの関数を呼ぶ形に変える（決定 2） |
| `open_record`・`hold` | `env._try_lock`、`core/durable_locks.open_lock_file` | 2 つを読んだ | 使えない。どちらもリンクをたどり、種類と所有者を確かめない。`durable_locks` は依存のパッケージを読むので、標準ライブラリだけの起動から読めない |
| `write_marker` | `env.touch_used`、`core/places._write_ignore_all` | 2 つを読んだ | 使えない。どちらも決まった名前を `write_text` で開く |
| `retire_to_trash`・`remove_trash` | `env.prune` の `shutil.rmtree` | `env.py` を読んだ | `shutil.rmtree` だけを使う。今の `prune` は番号の照合を持たない |
| `mark_used`・`hold_running` | 無し | `grep -rn "in-use\|last-used" plugins/ndf/src` | `.last-used` は hook の環境の中のマーカーで、隣のファイルのロックは無い。新設する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `lock_hash` | 同じ中身の 2 つの根で同じ値、違う中身で違う値 | — | `uv.lock` が無ければ `OSError` |
| `open_record` | 自分の通常のファイルで記述子を返す | ファイルが無いとき、`create=True` なら作って記述子を返し、`create=False` なら作らずに `None` を返す | リンク・ディレクトリ・リンク数 2 で `None` |
| `write_marker` | 無い置く先に置く | NDF の形の置く先を置き換える | 利用者の内容のファイルとリンクは変わらない |
| `hold` | 共有と排他を取る。記述子は継承しない | 別の記述子が排他を持つ間、待たない取得は `None` | 取る間に置き換えると開き直す |
| `mark_used` | 共有の下で `.last-used` の更新時刻だけが変わり、環境の番号を返す。`.in-use` が利用者のファイルかリンクでも、環境が使えれば時刻を更新せずに番号を返し、リンク先は変わらない | 共有のロックを待つ間に環境を退避すると（ロックの関数を差し替え、取った直後に環境を移す）、更新せず `None` | `.last-used` が利用者のファイルなら更新せず、番号は返す |
| `state_of` | 決定 5 の表の 4 つの状態 | 来歴のマーカーの番号が違えば「NDF が作っていない」 | リンクの環境は「NDF が作っていない」 |
| `remove_trash` | 記録と番号の一致する容器を消す。`env` を名前を変えて移した後の空の容器と記録を消す | 容器が無ければ記録だけを消す。作成の記録で `env` の番号が null でも、`env` が無く容器が空なら容器と記録を消す | 作成の記録で `env` の番号が null で `env` があれば、自分のディレクトリでも何も消さずに偽。`env` の差し替え・容器へのファイルの追加で何も消さない |
| `hold_running` | 番号が一致すれば記述子を返す | `.in-use` が利用者のファイルかリンクなら、番号が一致すれば `None` を返し、リンク先は変わらない | 同じパスに別のディレクトリか、ディレクトリが無いとき `CliVenvError` |

## 起動の情報のスクリプト（`bin/launch_info.py`）

満たす決定: 決定 2・決定 5、受け入れ条件 1・2・5

分け方の理由: `bin/ndf` から呼ぶエントリポイント（`main`）と、テストから呼ぶ関数（`describe`・`create`）を分ける（決定 2）。uv の起動は `run_uv` の 1 か所にし、テストはこの関数を差し替える。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `LaunchError` | `launch_info.py` | 新設 | `LaunchError(code: int, reason: str)` | 終了コード（2 か 3）と理由の 1 行を持つ |
| `describe` | `launch_info.py` | 新設 | `(root: Path, environ: Mapping[str, str]) -> list[str]` | `plugin.json` と `uv.lock` を読み、起動の 5 行（名前・バージョン・環境のパス・Python のパスか `-`・番号か `-`）を返す。ロックを持たずに読んだ `state_of` が「使える」なら `mark_used` を呼び、返った番号を 5 行目にする。`mark_used` が `None` を返したとき（共有のロックを待つ間に片付けが環境を退避した）は、4 行目・5 行目を `-` にして作成の分岐へ戻す |
| `create` | `launch_info.py` | 新設 | `(root: Path, environ: Mapping[str, str], uv: Callable[[list[str], Mapping[str, str], int], tuple[int, str]] = run_uv) -> list[str]` | `.in-use` の排他の下で決定 5 の「環境の作り方」の手順 1〜8 を行い、起動の 5 行を返す。uv の argv の先頭は `environ["NDF_UV_BIN"]` にする |
| `run_uv` | `launch_info.py` | 新設 | `(argv: list[str], env: Mapping[str, str], cwd_fd: int) -> tuple[int, str]` | 子のプロセスの作業ディレクトリを `cwd_fd`（容器の記述子）へ `os.fchdir` で移してから argv をそのまま起動し（argv の先頭は `bin/ndf` が解決した uv の実行ファイルの絶対パス）、標準出力と標準エラーをすべて受け取って、終了コードと出力を返す。uv を名前で探さない |
| `main` | `launch_info.py` | 新設 | `(argv: list[str]) -> int` | `<根> [--create]` を受け、成功なら 5 行を標準出力へ書いて 0、`LaunchError` なら理由の 1 行を標準エラーへ書いてそのコードを返す |

- `create`
  - 副作用: 容器（`.cli-creating-<…>`）と作成の記録、`venv/cli-<hash>`、来歴のマーカー、`.last-used` を作る。uv を次の 2 回だけ起動する。`<uv>` は `environ["NDF_UV_BIN"]` の値である
    - `<uv> venv --relocatable --project <根> env`。作業ディレクトリは容器で、`env` は相対パスである。渡す環境変数から `UV_VENV_CLEAR` を外す
    - `<uv> sync --frozen --no-dev --inexact --quiet --project <根>` に `UV_PROJECT_ENVIRONMENT=env` と `--python env/bin/python` を付けたもの（どちらも容器からの相対パス）。引数は `bin/ndf` の同期と同じにする。`bin/ndf` は `--create` で得た環境に `uv sync` を打たないので、この同期がその起動の唯一の同期になる
  - 手順の順序: 容器と作成の記録（`env` は null）を作り、`os.mkdir` で空の `<容器>/env` を作って、`env_id` で取った番号を作成の記録へ `write_marker` で書き込む。ここまでを uv を呼ぶ前に済ませる。`uv venv` が戻ったら、`<容器>/env` の番号が記録と同じかを確かめ、違えば置かずに止まる。成功したら、排他の下で `venv/cli-<hash>` が無いことを読み直し、来歴のマーカーと `.last-used` を書いてから名前を変え、最後に容器と作成の記録を消す（設計書の決定 5 の手順 7）
  - 事後条件: 成功したときは `venv/cli-<hash>` が「使える」状態で、容器と作成の記録は無い
  - 最初の手順: `.in-use` を開く前に、`venv/` を `os.makedirs(…, exist_ok=True)` で用意する（キャッシュのホームも無ければ作る）。新しく入れた直後やキャッシュを空にした後は `venv/` が無く、`open_record(create=True)` の `O_CREAT` は親のディレクトリを作らないためである。今の `bin/ndf` は `venv/` の作成を uv に任せているので、`create` が自分で用意する。用意した後に `venv/` を `os.open(…, O_RDONLY | O_DIRECTORY | O_NOFOLLOW)` で開く。シンボリックリンク（`ELOOP`）なら、リンク先に触れずに `LaunchError(3, …)` で止まる。リンクでない通常のディレクトリ以外（ファイルなど。`ENOTDIR`）も同じく止める
  - 記述子を基準にした作成: 開いた `venv/` の記述子（以下 `venv_fd`）を、`create` の終わりまで持つ。`.in-use` の作成、容器の作成、作成の記録の作成と書き込み、`<容器>/env` の作成、`venv/cli-<hash>` への名前の変更、来歴のマーカーと `.last-used` の書き込みは、すべて `venv_fd` を基準にした操作（`dir_fd`・`src_dir_fd`・`dst_dir_fd`）で行う。パスで作らないので、確かめた後に `venv/` がリンクへ置き換わっても、NDF はリンク先にロックや作業ファイルを作らない。容器は `tempfile.mkdtemp` が `dir_fd` を受けないので、`os.mkdir(".cli-creating-<乱数>", 0o700, dir_fd=venv_fd)` で作り、名前が既にあれば別の乱数で作り直す。`open_record`・`write_marker` は記述子を受ける形（`dir_fd` と名前）で呼ぶ
  - uv の作業先の固定: uv は外部のプロセスなので記述子を渡せない。そこで、容器を開いた記述子（`container_fd`。`venv_fd` を基準に `O_DIRECTORY | O_NOFOLLOW` で開き、番号が作成の記録と一致したもの）を `pass_fds` で子へ渡し、子の中で `os.fchdir(container_fd)` してから uv を起動する。uv へは `env` などの容器からの相対パスだけを渡し、`<venv>` を含む絶対パスを渡さない。相対パスは子の作業ディレクトリ、つまり確かめた容器から解決されるので、起動の後に `venv/` がリンクへ置き換えられても、uv は確かめた容器の中へ書く。uv が相対パスを絶対パスへ直すときも、`getcwd` は確かめた容器そのものの今の場所を返す。`UV_PROJECT_ENVIRONMENT` の相対パスは作業ディレクトリから解決される（ https://docs.astral.sh/uv/concepts/projects/config/#project-environment-path ）
  - 固定できないときは uv を起動しない: `os.fchdir` が失敗したら（`preexec_fn` の例外で子は uv を実行しない）、uv を呼ばずに `LaunchError(3, …)` で止まる。さらに、uv を呼ぶ直前に `venv/` のパスの番号が `venv_fd` と一致し、容器の番号が記録と一致することを確かめ、違えば uv を呼ばずに止まる。uv が戻った後も同じ照合をし、違えば置かずに止まる
  - 事前条件: `environ` に `NDF_UV_BIN` がある。`bin/ndf` は、PATH に `uv` があればそのパスを、無ければキャッシュに用意した `uv` の絶対パスを `NDF_UV_BIN` に入れてから `--create` を打つ（今の `bin/ndf` の 62〜92 行）
- キャッシュのホームは `environ` の `XDG_CACHE_HOME`（無ければ `~/.cache`）の下の `<プラグイン名>` で、`bin/ndf` と同じ規則にする

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `describe` | `plugin.json` が無い・読めない | プラグインの置き方 | `json.loads`・`OSError` | `LaunchError(2, …)` | 標準エラーに「plugin.json を読めない: <パス>: <理由>」、終了コード 2 | 置き方を直す |
| `describe` | `uv.lock` が無い・読めない | 同上 | `lock_hash` の `OSError` | `LaunchError(3, …)` | `bin/ndf` が `deps_missing` の結果 JSON で止まる | 同上 |
| `describe`・`create` | NDF が作っていない同じ名前のディレクトリがある | 利用者が置いた | `state_of` | `LaunchError(3, …)`。理由は設計書の決定 5 の表の文 | `deps_missing` の結果 JSON | そのディレクトリを移して打ち直す |
| `create` | `environ` に `NDF_UV_BIN` が無い | `bin/ndf` を通らずに呼んだ | `create` の最初 | 作らずに `LaunchError(3, …)` | `deps_missing` の結果 JSON | `bin/ndf` から打ち直す |
| `create` | `venv/` を作れないか、`venv/` がシンボリックリンクか、通常のディレクトリでないか、uv の前後で `venv/` が別のディレクトリへ置き換わった | 権限・ディスク・利用者が同じ名前で置いた | `os.makedirs` の `OSError`・`O_NOFOLLOW` で開いたときの `ELOOP`・`ENOTDIR`・uv の前後の番号の照合 | 作らずに `LaunchError(3, …)`。理由にそのパスを載せる | `deps_missing` の結果 JSON | 直して打ち直す |
| `create` | `.in-use` を開けないかロックを取れない | 利用者のファイルかリンク | `hold` が `None` | 作らずに `LaunchError(3, …)`。理由にそのパスを載せる | 同上 | ファイルを移して打ち直す |
| `create` | `uv venv` の後に `<容器>/env` の番号が記録と違う | uv がディレクトリを消して作り直した（固定した版の uv では起きない想定） | `env_id` の照合 | 置かずに `LaunchError(3, …)`。容器は番号が合わないので `remove_trash` が消さず、残る | `deps_missing` の結果 JSON | 打ち直せば別の容器で作り直す |
| `create` | `uv venv` か `uv sync` が失敗する | ネットワーク・Python の要件 | `run_uv` の終了コード | 容器を `remove_trash` で消してから `LaunchError(3, <uv の error: の行か最後の行>)` | 同上 | 失敗した呼び出しの Python は残らない。打ち直せば作り直す |
| `create` | 名前を変える前に `venv/cli-<hash>` がある | 排他を持たないものが置いた | 名前を変える前の `os.lstat` | 容器を消してから `LaunchError(3, …)` | 同上 | — |

`create` の失敗で容器を消せなかった（`remove_trash` が偽）ときは、容器と作成の記録を残したまま止まる。次の片付けが作成の記録で見分けて消す（決定 4）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `describe` | `bin/ndf` の 39 行目の `python3 -c`、`env.Ident.of` | 2 つを読んだ | 39 行目の読み方を移す。`Ident.of` は `env.py` を読むので、起動の所要が増える（決定 2） |
| `create` | `env.prepare`・`env._uv_sync` | `env.py` を読んだ | 使えない。hook の環境は一時の場所で `uv sync` だけで作り、Python を固定しない（決定 1・決定 5） |
| `run_uv` | `env._uv_sync` の `subprocess.run`、`bin/ndf` の `NDF_UV_BIN` | 2 つを読んだ | 同じ形（`capture_output`）にする。uv の実行ファイルは `bin/ndf` が解決した `NDF_UV_BIN` を使う |
| `main` | 無し | — | 新設する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `describe` | 違う中身の `uv.lock` で違うパス、同じ中身で同じパス。使える環境で 4 行目に Python、5 行目に番号 | 環境が無いと、壊れた環境で 4 行目・5 行目が `-`。`mark_used` が共有のロックを待つ間に環境が退避されると 4 行目・5 行目が `-` | 来歴の無い同じ名前のディレクトリで終了コード 3、中身と更新時刻は変わらない。`uv.lock` が読めず 3、`plugin.json` が読めず 2 |
| `create` | uv を差し替えて呼ぶと、排他を取ってから読み直し、置いた環境の Python を返す。キャッシュのホームに `venv/` が無い状態から呼んでも、`venv/` と `.in-use` を作って環境を置ける。空のキャッシュからの作成で、差し替えた uv の起動は `venv` と `sync` の 2 回だけで、どちらの argv の先頭も `environ["NDF_UV_BIN"]`（PATH に無いパス）である | 排他を取った直後に環境が置かれると uv を呼ばない。名前を変える処理を差し替えて、変えた直後に止めると、次の `state_of` は「使える」と読む。来歴のマーカーを書いた後、名前を変える前に止めると、次の `create` が作り直す | uv の失敗で `venv/cli-<hash>` も容器も残らず終了コード 3。`uv venv` が環境を残して非ゼロで終わっても、`uv venv` が何も書かずに非ゼロで終わっても、容器も記録も残らない。uv を呼ぶ前に作成の記録に `env` の番号がそろっている。壊れた環境は退避して作り直す。`.in-use` がリンクなら作らずに 3。`NDF_UV_BIN` が無ければ uv を呼ばずに 3。`venv/` がリンクなら作らずに 3、リンク先は変わらない。`venv/` を開いた後、uv を呼ぶ直前の照合より前にリンクへ置き換える（`os.lstat` を差し替え、照合の 1 回目でリンクの番号を返す）と、uv を呼ばずに 3 で、リンク先に `.in-use`・容器・記録は作られない。uv の実行中にリンクへ置き換える（`run_uv` を差し替え、中で置き換える）と、戻った後の照合で置かずに 3。差し替えた `run_uv` が受け取る `cwd_fd` は容器の記述子で、argv に `<venv>` を含む絶対パスが無い |
| `main` | 標準出力は 5 行だけ | — | 失敗のとき標準出力は空 |

## 起動スクリプト（`bin/ndf`）

満たす決定: 決定 2・決定 5、受け入れ条件 1・2・5

分け方の理由: シェルには分岐だけを置き、判断は `launch_info.py` に任せる（決定 2）。

### 変える手順

| 箇所 | 変える前 | 変えた後 |
| --- | --- | --- |
| 39 行 | `python3 -c` で `plugin.json` の名前とバージョンを読む | `meta="$(python3 -I "$root/bin/launch_info.py" "$root" 2>&1)" && code=0 \|\| code=$?` で 5 行を受け、`code` が 2 なら今と同じく終了コード 2、3 なら `stop_deps_missing "$meta"`。成功ならヒアストリングで 5 回 `read` する |
| 98 行 | `UV_PROJECT_ENVIRONMENT="$cache_home/venv/$version"` | `UV_PROJECT_ENVIRONMENT` を 3 行目の環境のパスにする |
| uv を用意し `truthy` を定義した後（92 行の `export NDF_UV_BIN` と 103 行の `truthy` の後、115 行の前） | — | 4 行目が `-` のとき、`UV_NO_SYNC` が真なら `--create` を打たずに `stop_deps_missing` で止まる。理由は「同期を止める UV_NO_SYNC が真で、この uv.lock の環境がまだ無い。UV_NO_SYNC を外して打ち直す」とする。真でなければ、`python3 -I "$root/bin/launch_info.py" "$root" --create` を同じ形で打ち、返った 5 行で読み直し、`created=1` を置く |
| 115 行 | `uv sync …` | `--python <4 行目のパス>` を付ける。`created=1` のときは打たない（`create` が同じ引数の同期を済ませている） |
| `exec` の行 | `uv run --no-sync …` | `--python <4 行目のパス>` を付ける |
| `exec` の前 | — | `export NDF_CLI_VENV_ID=<5 行目>` |

終了コードは `&& code=0 || code=$?` の形で保存する。`set -e` の下でも、コマンド置換の失敗で止まらないようにするためである（決定 2）。

`UV_NO_SYNC` が真で環境が無いときに止まるのは、作成は同期まで済ませないと環境を置けないためである（設計書の決定 5 の手順 5）。同期を止めた利用者の指示に反して同期することはしない。今の `bin/ndf` でも、このときは空の環境で起動し、`start.py` の依存の確かめが `deps_missing` で止まるので、利用者に見える結果は変わらない。

`--create` で得た環境に `uv sync` を打たないのは、`create` が返す環境が、どれも作成の中で同じ `uv.lock` に対して同じ引数で同期を済ませてから置かれたものだからである。排他を待って、ほかの起動が作った環境を受け取った場合も同じである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `bin/ndf` | `launch_info.py` が 2 を返す | `plugin.json` が読めない | `code` | 今と同じく標準エラーに理由を書いて終了コード 2 | 終了コード 2 | 置き方を直す |
| `bin/ndf` | `launch_info.py` が 3 を返す | `uv.lock`・環境の作成・同じ名前のディレクトリ | `code` | `stop_deps_missing` | 結果 JSON（`stopped`・`deps_missing`） | 理由に従って直して打ち直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `bin/ndf` | 手動確認（設計書のテスト設計の「手動確認」の 1 つ目〜5 つ目）。空のキャッシュからの起動で、PATH に `uv` が無くても（キャッシュの `uv` を使って）環境が作られること、uv の `sync` の起動が 1 回だけであることも確かめる | — | 終了コード 3 を `stop_deps_missing` に渡すこと、`UV_NO_SYNC` が真で環境が無ければ `--create` を打たずに止まることは、レビューする人が読んで確かめる |

## 起動の補助（`bin/start.py`）

満たす決定: 決定 3・決定 4、受け入れ条件 4・6、I3

分け方の理由: ロックの取得は `hold_venv`、片付けの予定の確かめは `prune_due` に分け、どちらも `main` の最初に呼ぶ。`env.kick_cli_prune` は、予定時刻を過ぎたときだけ読んで呼ぶ。そのため、ふだんの起動は `.cli-prune-next` の属性を 1 回読むだけで済む（決定 4）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `hold_venv` | `start.py` | 新設 | `(environ: MutableMapping[str, str]) -> Optional[int]` | `NDF_CLI_VENV_ID` を環境変数から取り出して消し、`cli_venv.hold_running` で共有のロックを持ち、`cli_venv.remember_id` で番号を覚える。照合が合わなければ `deps_missing` の終了コードを返し、合えば `None` |
| `prune_due` | `start.py` | 新設 | `(venv_root: Path, now: float) -> bool` | `.cli-prune-next` を `os.lstat` で 1 回読み、無いか更新時刻が今より前なら真。リンクやほかの種類なら偽 |
| `main` | `start.py` | 変更 | 変えない（`() -> int`） | `hold_venv` → `verify_deps` → `restore_caller_env` → 予定時刻を過ぎていれば `env.kick_cli_prune` → `runpy` の順に呼ぶ |

- `hold_venv`
  - 事後条件: ロックの記述子はモジュールの変数に置き、プロセスの終わりまで閉じない。`NDF_CLI_VENV_ID` は `environ` に無い
  - `NDF_CLI_VENV_ID` が無い（`bin/ndf` を通らずに `start.py` を呼んだテストなど）ときは、ロックを取らずに `None` を返す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `hold_venv` | 番号が違う・環境が無い | 起動が `.last-used` を更新してからロックを取るまでに 7 日を超えたと読め、その間に片付けが環境を消した | `cli_venv.hold_running` の `CliVenvError` | 起動し直さずに `emit_deps_missing` を呼び、その終了コードを返す | 結果 JSON（`stopped`・`deps_missing`） | 打ち直せば新しい環境で動く |
| `main` | 片付けを始められない | `.cli-prune.lock`・`.cli-prune-next` を確かめられない | `env.kick_cli_prune` | 片付けを見送り、コマンドは続ける | 無し | 次の起動で試す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `hold_venv` | 番号が一致すれば進み、`NDF_CLI_VENV_ID` を消す | `NDF_CLI_VENV_ID` が無ければロックを取らない | 同じパスに別のディレクトリ・ディレクトリが無い、で `deps_missing`（設計書のテスト設計の 6 の行） |
| `prune_due` | 今より前の更新時刻で真 | 無いとき真 | リンク・ディレクトリで偽。リンク先の更新時刻は変わらない |
| `restore_caller_env` | 今のテストがすべて通る（受け入れ条件 4） | — | — |

## NDF の子の起動（`child_command.py`・`progress/run.py`・`progress/gate/entry.py`）

満たす決定: 決定 3、受け入れ条件 6、I3

分け方の理由: `ndf_command` は argv を組むだけにし、ファイルを読まず書かない（決定 3）。ロックは子の起動の 1 行が自分で取る。子を起動する前に `.last-used` を更新するのは、親が子の終わりを待たずに終わりうる 2 か所だけである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_boot` | `child_command.py` | 変更 | `(streams: tuple[tuple[str, str], tuple[str, str]], venv_id: Optional[str]) -> str` | `venv_id` があれば、`src` を `sys.path` へ入れた直後、`runpy` の前に `cli_venv.hold_running(sys.prefix, <番号>)` と `cli_venv.remember_id(<番号>)` を呼ぶ 1 行を返す。照合が合わなければ `deps_missing` の終了コードで終わる |
| `ndf_command` | `child_command.py` | 変更 | 変えない（`(*args: str, keep_streams: bool = False) -> list[str]`） | `cli_venv.current_id()` を `_boot` へ渡す。ファイルを開かない |
| `launch_worker` | `progress/run.py` | 変更 | 変えない | `subprocess.Popen` の前に `cli_venv.mark_used_current()` を呼ぶ |
| `_cmd_work` | `progress/gate/entry.py` | 変更 | 変えない | `exec_` の前に `cli_venv.mark_used_current()` を呼ぶ |

`child_encoding` は変えない。`ndf_command()` の頭と比べる今の形のままにする。番号は起動の 1 行の文字列に入るので、同じプロセスの中では一致する。

設計書の決定 4 は、`hook.venv-keep.json` の `read_by` に片付けのモジュールを足すとしている。片付けは `ndf.domains.hooks.env` に置き、このモジュールは既に `read_by` にある。そのため `read_by` は変えない（モジュールマップの表）。

実装では、`ndf_command` の呼び出し元を 1 つずつ読む。親が子の終わりを待たずに終わりうる箇所がこの 2 か所のほかにあれば、同じく `mark_used_current` を足す（設計書の決定 3）。2026-12-07 に `grep -rn "ndf_command(" plugins/ndf/src` で呼び出し元を集めた時点では、この 2 か所が当たる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| 子の起動の 1 行（`_boot`） | 番号が違う・環境が無い | 親の環境が片付けられた | `cli_venv.hold_running` | `deps_missing` の結果 JSON を出して終わる | 結果 JSON（`deps_missing`） | 親を打ち直す |
| `mark_used_current` | `.last-used` を確かめられない | 利用者のファイル | `mark_used` の中 | 更新せずに続ける | 無し | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `ndf_command`・`child_encoding` | ファイルの関数を差し替えても呼ばれない。覚えた番号が起動の 1 行に載る | 番号が無ければロックの文を載せない | — |
| 子の起動の 1 行が呼ぶロック | `.in-use` の共有を取り、記述子は継承しない。親の記述子を閉じた後も、子の記述子がある間は別の記述子で排他を取れない | — | — |
| `launch_worker`・`_cmd_work` | 子を起動する前に `mark_used_current` が 1 回呼ばれる（差し替えて数える） | — | — |

## 環境の片付け（`domains/hooks/env.py`）

満たす決定: 決定 1・決定 3・決定 4、受け入れ条件 2・6、I3・I4

分け方の理由: 片付けを始める処理（`kick_cli_prune`）と、片付けそのもの（`prune_cli`）と、1 つの環境の退避（`_retire_cli_env`）を分ける。hook の環境の片付け（`prune`）とは対象の名前の空間が違うので、関数を分ける。保持の秒（`hook.venv-keep`）と `tables` の読み方は共有する（決定 1）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `lock_hash` | `env.py` | 変更 | 変えない | `cli_venv.lock_hash` を呼ぶ |
| `kick_cli_prune` | `env.py` | 新設 | `(ident: Ident, now: float, spawn: Callable[..., Any] = subprocess.Popen) -> bool` | `.cli-prune.lock` の排他を待たずに取り、`.cli-prune-next` を NDF の形と確かめて読み直し、まだ過ぎていれば更新時刻を「今 + 間隔」へ進めてから `python -m ndf.domains.hooks.env prune-cli <根>` を切り離して起動する。起動したら真 |
| `prune_cli` | `env.py` | 新設 | `(ident: Ident, now: float) -> list[Path]` | 退避と作成の記録から前回の残りを消し、条件に当たる `cli-` の環境を `_retire_cli_env` で消し、次の予定時刻を書いて、消した環境を返す |
| `_retire_cli_env` | `env.py` | 新設 | `(ident: Ident, p: cli_venv.Paths, keep: float, now: float) -> bool` | 決定 4 の「1 つの環境の消し方」の手順 1〜6 を行う。消したら真 |
| `main` | `env.py` | 変更 | 変えない（`(argv: list[str]) -> int`） | サブコマンド `prune-cli <プラグインの根>` を足す |

- `prune_cli`
  - 事後条件: `.cli-prune-next` の更新時刻は、残った `cli-` の環境のうち最も早く 7 日を迎える時刻と「今 + 間隔」の遅い方である（書けなければ変えない）
  - 副作用: 環境のディレクトリ・来歴のマーカー・`.last-used`・容器・記録を消す。`.in-use` と `.cli-prune.lock` は消さない

### 分岐の条件と結果

`prune_cli` が環境を対象にする条件は、設計書の決定 4 の「対象」の 6 つをすべて満たすことである。`_retire_cli_env` は、排他の下でそのうちの来歴のマーカーと `.last-used` を読み直し、続けて `only_uv_made` で中身を確かめる。中身を見るのは排他の下の 1 回だけで、`prune_cli` の走査では見ない。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `prune_cli` | 名前が `cli-[0-9a-f]{16}` に完全一致しない | 触らない |
| `prune_cli` | 名前は一致するが、`state_of` が「使える」でも「壊れている」でもない | 触らない |
| `prune_cli` | `state_of` が「壊れている」で、中に `pyvenv.cfg` が無い | 触らない（設計書の決定 4 の対象は `pyvenv.cfg` を必須にする） |
| `prune_cli` | `.last-used` を確かめられないか、7 日より新しい | 触らない |
| `_retire_cli_env` | `.in-use` の排他を取れない | 消さない |
| `_retire_cli_env` | 排他の下で読み直すと条件が崩れている | 消さない |
| `_retire_cli_env` | `only_uv_made` が偽（利用者が置いたと見られる項目がある） | 消さない。次の片付けでも同じく確かめる |
| `_retire_cli_env` | 上のどれにも当たらない | 退避して消す |
| `prune_cli`（前回の残り） | `.cli-trash-*.json`・`.cli-creating-*.json` が NDF の形 | `remove_trash`。`.cli-creating-` は記録の hash の `.in-use` の排他を待たずに取れたときだけ |
| `prune_cli`（前回の残り） | 記録の無い `.cli-trash-*` | 触らない |

自動の片付けと起動の時の修復は、対象の条件が違う。

| 処理 | 対象にする条件 | 来歴のマーカーが一致し `pyvenv.cfg` だけが無い環境 |
| --- | --- | --- |
| 自動の片付け（`prune_cli`） | 設計書の決定 4 の「対象」の 6 つ（`pyvenv.cfg` と、中身が uv の作ったものだけであることを必須にする） | 消さない |
| 起動の時の修復（`create`） | 設計書の決定 5 の表の「来歴のマーカーは一致するが壊れている」（来歴のマーカーと番号の一致だけを求める） | 次の `ndf` の起動が `--create` で退避して作り直す。退避した容器は `remove_trash` が消す |

- 繰り返しの終わる条件: `venv/` の直下を 1 回だけ走査する
- 計算量の注意: 消す環境 1 つにつき、`only_uv_made` の走査と `shutil.rmtree` がそれぞれ数百 ms 掛かる。切り離したプロセスで走るので、起動の所要には入らない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 片付けの間隔 | 設定値 | `plugins/ndf/contracts/limits/cli.venv-prune-interval.json` の `seconds`（`read_by` は `ndf.domains.hooks.env`） | 86400（1 日） |
| 保持の秒 | 設定値 | `plugins/ndf/contracts/limits/hook.venv-keep.json` の `seconds` | 604800（7 日。今の値） |
| 環境の名前の形 | 定数 | `cli_venv.py` の `NAME_RE` | `cli-[0-9a-f]{16}`（`re.fullmatch`） |
| 片付けのロックと予定 | 定数 | `cli_venv.py` の `PRUNE_LOCK`・`PRUNE_NEXT` | `.cli-prune.lock`・`.cli-prune-next` |
| 退避と作成の接頭辞 | 定数 | `cli_venv.py` の `TRASH_PREFIX`・`CREATING_PREFIX` | `.cli-trash-`・`.cli-creating-` |
| uv が作る決まった名前 | 定数 | `cli_venv.py` の `UV_VENV_NAMES` | 実装の時に、指定バージョンの uv（0.13.7）の `uv venv` が作る直下と `bin` の名前を確かめて置く |

間隔は、`start.py` でなく `kick_cli_prune` で読む。上限の設定を読むモジュールを `env.py` の 1 つにするためである。`start.py` は予定時刻を過ぎたかを属性で確かめるだけで、間隔を知る必要が無い。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 予定時刻を過ぎたと読んだ複数の起動 | `.cli-prune.lock`・`.cli-prune-next` | 排他を待たずに取る。取れなければ何もしない。取れたら読み直す | 片付けを起動するのは 1 回だけ（設計書のテスト設計の 6 の最後の行） |
| 片付けと起動・NDF のプロセス | `cli-<hash>.in-use` | 片付けは排他を待たずに取る（`cli_venv` の「並行と排他」） | — |
| 片付けの中断 | 容器・退避の記録 | 記録を名前を変える前に書く | 次の片付けが記録から消す |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `prune_cli` | 何も出さない（標準出力と標準エラーは `DEVNULL` に切り離される。今の `kick_prepare` と同じ） | — | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `kick_cli_prune` | `env.kick_prepare` | `env.py` を読んだ | 切り離して起動する形（`start_new_session=True`・`DEVNULL`）を同じにする。排他は `cli_venv.hold` を使う |
| `prune_cli` | `env.prune` | `env.py` を読んだ | 使えない。名前の形・マーカーの場所・排他のファイルが違う（決定 1）。保持の秒の読み方（`tables.policy_value`）だけを同じにする |
| `_retire_cli_env` | `cli_venv.retire_to_trash`・`remove_trash` | 上の「環境の名前と記録の規則」 | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `kick_cli_prune` | 予定時刻を過ぎていれば 1 回起動し、`.cli-prune-next` を先へ進める | 2 回続けて呼んでも 1 回だけ起動する | `.cli-prune-next` が利用者のファイルかリンクなら起動せず、中身と更新時刻は変わらない |
| `only_uv_made` | RECORD に載るファイル・`*.dist-info`・`__pycache__` の `.pyc`・`UV_VENV_NAMES` だけの環境で真 | 空の `site-packages` で真 | 直下・`bin`・`site-packages` の下に RECORD に載らないファイルが 1 つでもあれば偽。リンクはたどらない |
| `prune_cli` | 古く、ロックの無い `cli-` の環境を消し、`.in-use` を残す | 排他の後に読み直した `.last-used` が新しければ消さない。利用者のファイルを 1 つ足した環境は消さない | 設計書のテスト設計の 6・I3 と 6・I4 の行（バージョンの名前の環境・`<名前>.lock`・hook の環境・`cli-<hash>.bak`・来歴の無い環境・リンクの記録・差し替えた環境・利用者の `.last-used`）。来歴のマーカーが一致し `pyvenv.cfg` だけが無い環境は、古くても消さない |
| `prune_cli`（前回の残り） | 記録と番号の一致する容器を消す | 容器が無ければ記録だけを消す | 記録の無い容器・番号の違う容器・差し替えた `env`・作成中の `.cli-creating-` を消さない |
