# 耐久ワークフローの保存先の用意: NDF の保存先と見分けられないディレクトリを退避せずに止める詳細設計（#5160）

元の設計書は [issue-5160-design.md](./issue-5160-design.md) にある。この文書は、設計書の決定 1〜4 をファイルと関数の粒度へ下ろす。別ファイルにしたのは、関数を 2 つ以上新設し、既存の関数（`_write_format` など）のシグネチャを変えるためである。

来歴の記録（`ndf-origin.json`）は、この変更で新しく置くファイルである。`format.json` を持たない保存先を、NDF が作ったものだと後から見分けるために、NDF が保存先の直下に置く。NDF が保存先の表の位置に保存先を用意したとき（`placed`）と、前のバージョンの保存先を移したとき（`migrated`）に書く。

## モジュールマップ

```text
plugins/ndf/
├── contracts/domains/
│   └── ndf-files.json             NDF の書くファイルの表（チェックアウトの保存先の行と、列 legacy・match を足す）
├── src/ndf/
│   ├── identity.py                来歴の記録の読み書き*・書き途中の一時ファイルの見分け
│   └── core/
│       ├── durable_locks.py       停止の例外 StoreNotNdf*・ロックのファイルの開き方と確かめ
│       ├── durable.py             保存先の見分け*・保存先の用意（最初の確かめと書く直前の確かめ）
│       ├── legacy_store.py        前のバージョンの記録の移し替え（来歴の記録を書く）
│       └── places.py              保存先の表の位置のフォルダの用意（来歴の記録を書く）
└── tests/core/
    ├── test_durable_store.py
    └── test_legacy_store.py
```

依存の向きは、次の 2 本の一方向である。

- `places.py` → `legacy_store.py` → `durable_locks.py` → `identity.py`
- `durable.py` → `durable_locks.py`・`legacy_store.py`・`identity.py`・`ndf.contracts.facts`

来歴の記録は `places.py`・`legacy_store.py`・`durable.py` の 3 つが読み書きする。そのため、3 つのどれもが読める `identity.py` に置く。`core` は `domains` を読まない（設計書の決定 2 の代償）。循環は無い。

分け方の理由: 来歴の記録の形（ファイルの名前・中身・書き方）は 1 か所に置く（Value 11）。保存先かどうかの見分けは、最初の確かめと書く直前の確かめが同じ規則を使う。そのため、ディレクトリの記述子を受ける 1 つの関数（`_judge_store`）にまとめる。ロックのファイルの確かめは、ロックを扱う `durable_locks.py` に置く。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/contracts/domains/ndf-files.json` | 変更 | チェックアウトの保存先の直下に NDF が置く名前を、1 名前 1 行で持つ | `contracts/domains/locations.json` の `ndf-state` | 表 | 列 `legacy`・`match`（新設）、`location` が `ndf-state` の行（新設） |
| `plugins/ndf/src/ndf/identity.py` | 変更 | 来歴の記録を読み書きし、書き途中の一時ファイルを見分ける | 標準ライブラリ | モジュール | `ORIGIN_FILE`（新設）、`write_origin`（新設）、`read_origin`（新設）、`is_origin_work`（新設）、`sweep_origin_work`（新設）、`holds_data`（変更） |
| `plugins/ndf/src/ndf/core/durable_locks.py` | 変更 | 停止の例外と、ロックのファイルの開き方・確かめ方を持つ | `identity` | `StoreNotNdf`（新設）・モジュール | `StoreNotNdf.__init__`（新設）、`open_lock_file`（変更）、`owner_text_ok`（新設）、`lock_place_ok`（新設）、`_held_file_ok`（新設）、`write_owner`（変更）、`lock`・`store_lock`（呼ぶ引数を足すだけ） |
| `plugins/ndf/src/ndf/core/durable.py` | 変更 | 渡されたディレクトリを NDF の保存先と見分けてから用意し、書く直前にもう一度確かめる | `durable_locks`・`identity`・`legacy_store`・`ndf.contracts.facts` | `Seen`（新設）・`Judged`（新設）・モジュール | `_ndf_names`（新設）、`_format_is_ndf`（新設）、`_judge_store`（新設）、`_seen_store`（新設）、`_open_seen`（新設）、`_write_format`（変更）、`_record_dbos`（変更）、`_hold_if_current`（変更）、`_align_store`（変更）、`_retire_store`（変更）、`prepare_store`（変更） |
| `plugins/ndf/src/ndf/core/legacy_store.py` | 変更 | 前のバージョンの記録を移した先に来歴の記録を書き、旧位置のマーカーの移し先を返す | `identity`・`durable_locks` | モジュール | `moved_to`（新設）、`_migrate_target`（変更）、`_difference`（変更） |
| `plugins/ndf/src/ndf/core/places.py` | 変更 | 保存先の表の位置にチェックアウトの保存先を用意したとき、条件に当たれば来歴の記録を書く | `identity`・`legacy_store` | モジュール | `_mark_state`（新設）、`_only_loop_records`（新設）、`prepare`（変更） |
| `plugins/ndf/tests/core/test_durable_store.py` | 変更 | 保存先の見分けと用意のテスト | `ndf.core.durable` | モジュール | 設計書のテスト設計の行ごとのテスト（新設）、古い保存先を `dbos/` だけで作る箇所（変更） |
| `plugins/ndf/tests/core/test_legacy_store.py` | 変更 | 移し替えの来歴の記録と、途中で止まった形からのやり直しのテスト | `ndf.core.legacy_store` | モジュール | 設計書のテスト設計の 5・I3 の行のテスト（新設） |

保存先の用意を呼ぶ 2 つの経路は、今も `places.prepare(places.STATE, …)` を通っているので、呼び出し元は変えない。2 つの経路は次のとおりである。

- プランの実行（`core/plan/cli.py` の `_root`）
- `ndf progress` と並列開発計画の実行（`progress/command.py` の `store_root_of` と `prepare_checkout_store`）

2026-12-07 に、次のコマンドで呼び出し元を集めた。それぞれの保存先の求め方を読んで確かめた。

```text
grep -rn "durable.session(\|prepare_store(" plugins/ndf/src
```

## NDF の書くファイルの表（`ndf-files.json`）

満たす決定: 決定 2、受け入れ条件 5・6

分け方の理由: 名前の一覧は表だけが持ち、`durable.py` は定数を持たない（決定 2）。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 列 `legacy` | 設定値（真偽、省略できる） | `ndf-files.json` の `columns` | 省略は偽。真の行は、この変更を入れた後の NDF が書かず（10 系の NDF が書いた名前）、保存先の用意が古い保存先を見分けるときだけ読む |
| 列 `match` | 設定値（文字列、省略できる） | `ndf-files.json` の `columns` | 省略できる。`ndf-state` の行のうち、直下の名前（`path` の最初の `/` より前。`/` が無ければ `path` 全体）が `<…>` を含む行だけが必ず持つ。Python の正規表現で、直下の名前を `re.fullmatch` で照合する。`loops/<id>/…` のように `<…>` が 2 階層目より下にだけある行は、直下の名前（`loops`）を完全一致で照合するので `match` を持たない |
| `ndf-state` の行（今の名前） | 設定値 | `ndf-files.json` の `rows` | `format.json`・`ndf-origin.json`・`dbos/…`・`backup/…`・`retired/…`・`progress.sqlite`・`progress.sqlite-wal`・`progress.sqlite-shm`・`progress.sqlite.lock`・`progress.sqlite.<hash>.lock`（`match` は `progress\.sqlite\.[0-9a-f]{16}\.lock`）・`.ndf-origin-work-<乱数>/…`（来歴の記録の代わりの経路の作業ディレクトリ。`match` は `\.ndf-origin-work-[0-9A-Za-z_]+`）・`progress.checked`・`progress-work/…`・`loops/<id>/…`（直下の名前は `loops`） |
| `ndf-state` の行（10 系の名前、`legacy` が真） | 設定値 | `ndf-files.json` の `rows` | `sv/…`・`stale/…`（`dbos` は今の行だけを置く） |

上の今の名前は、次の 2 つから集めた候補である。

- 2026-12-07 に `ls` で確かめた直下の名前
- 定数
  - `durable_sweep.py` の `DBOS_DIR`・`RETIRED_DIR`・`BACKUP_DIR`
  - `progress/store.py` の `DB_NAME`・`CHECKED_MARK`・`WORK_DIR`
  - `domains/loop/store.py` の `LOOP_DIR`

実装では、`places.prepare(places.STATE, …)` と `places.resolve(places.STATE, …)` の呼び出し元を 1 つずつ読む。直下に作る名前を漏らさず足す（設計書の「影響と危険」）。`-wal`・`-shm` は SQLite が作る付随のファイルで、`progress.sqlite` を WAL で開くと作られる。

ディレクトリの行は `path` に `/` を含める（決定 1 の「項目の種類」）。`id` は `state-<名前>` の形にし、`kind`・`tracked`・`writer`・`ends` は今の列の規則で埋める。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 表の読み込み（`_ndf_names` を通す） | `ndf-state` の行が読め、直下の名前に `<…>` を含む行はすべて `match` を持つ。`loops/<id>/…` の行は `match` が無くても直下の名前 `loops` で当たる | — | 直下の名前に `<…>` を含み `match` の無い行は照合から外れ、テストが落とす |

直下の名前に `<…>` を含む行の `match` の有無は、`test_durable_store.py` の表の読み込みのテストで確かめる。表の列の型は、今の表の読み込み（`ndf.contracts.facts` の行の検査）が確かめる。

## 来歴の記録（`identity.py`）

満たす決定: 決定 1、受け入れ条件 5・I3

分け方の理由: 書く側（`legacy_store.py`・`places.py`）と読む側（`durable.py`）が同じ形を使うので、名前と形を 1 か所に置く。読む関数はディレクトリの記述子を受け、最初の確かめと書く直前の確かめの両方から同じ形で呼べるようにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ORIGIN_FILE` | `identity.py` | 新設 | 定数 `"ndf-origin.json"` | 来歴の記録のファイルの名前 |
| `write_origin` | `identity.py` | 新設 | `(dir_fd: int, kind: str, at: datetime, source: Optional[Path] = None) -> bool` | 記述子のディレクトリに、書き終えた来歴の記録を既存のファイルを上書きしない方法で置く。置いたら真、既にあれば何もせず偽 |
| `read_origin` | `identity.py` | 新設 | `(dir_fd: int) -> Optional[dict[str, Any]]` | 記述子のディレクトリの来歴の記録を、リンクをたどらずに開き、通常のファイルで決まった形のときだけ中身を返す |
| `holds_data` | `identity.py` | 変更 | 変えない（`(location: Path) -> bool`） | これまでは、書き途中の一時ファイルの名前（`.format.json.` で始まり `.tmp` で終わる）なら種類によらずデータとみなさず、それ以外の名前はすべてデータとみなしていた。この変更では、一時ファイルの名前でも通常のファイルでなければ（リンクなど）データとみなす。また、`is_origin_work` に当たる項目（来歴の作業ディレクトリ）はデータとみなさない。名前の前方一致では判定しない |
| `is_origin_work` | `identity.py` | 新設 | `(name: str, st: os.stat_result) -> bool` | 名前が NDF の書くファイルの表の作業ディレクトリの行の `match`（`\.ndf-origin-work-[0-9A-Za-z_]+`）に `re.fullmatch` で当たり、`st`（`follow_symlinks=False` で取ったもの）がディレクトリのとき真。正規表現は表から 1 プロセスで 1 回読み、コードに写さない。`holds_data`・`durable._judge_store`・`places._mark_state`・`places._only_loop_records`・`legacy_store._migrate_target`・`legacy_store._difference` はすべてこの関数で判定する |
| `sweep_origin_work` | `identity.py` | 新設 | `(dir_fd: int, names: tuple[str, ...]) -> list[str]` | 渡された名前の作業ディレクトリのうち、帰属を確かめられたものだけを消し、消した名前を返す（下の「作業ディレクトリの回収」） |

- `write_origin`
  - 事前条件: `kind` は `migrated` か `placed`。`migrated` は `source` を渡す。`dir_fd` は呼び出し元が保存先を `O_DIRECTORY | O_NOFOLLOW` で開いた記述子で、リンクの保存先には書かない
  - 事後条件: 真を返したときは `ndf-origin.json` が通常のファイルで、`{"kind": …, "at": <ISO 8601>, "source": <パス>}` の 1 行を持つ。`placed` は `source` を持たない。偽を返したときは、既にある `ndf-origin.json` を変えない
  - 副作用: 名前の付かない一時ファイルに書き終えてから、`ndf-origin.json` の名前を付ける。すべて `dir_fd` を基準にした操作で行う
    1. `os.open(".", O_TMPFILE | O_WRONLY, 0o600, dir_fd=dir_fd)` で名前の無いファイルを作り、中身をすべて書いて `fsync` する
    2. `os.link(f"/proc/self/fd/{fd}", "ndf-origin.json", dst_dir_fd=dir_fd, follow_symlinks=True)` で名前を付ける。`ndf-origin.json` が既にあれば（リンクを含む）`FileExistsError` になり、上書きしない
    3. 記述子を閉じる。名前を付けなかったファイルは、閉じると OS が消す
  - 名前の無いファイルを使うのは、どの時点で止まっても回収の必要な名前を保存先に残さないためである。名前を付ける前に止まれば何も残らず、付けた後に止まれば `ndf-origin.json` だけが残る。そのため、一時ファイルを探して消す処理を置かない。名前の形や inode が一致しても、その名前を NDF が作った証拠にはならず、消すと利用者のファイルを消しうるためである
  - 中身はすべてのバイトを書くまで `os.write` を繰り返し、書いたバイト数の合計が中身の長さと一致したときだけ次へ進む。`os.write` が 0 を返したら `OSError` として扱う。短い書き込みは例外にならないためである。どちらの経路も同じである
  - `O_TMPFILE` が使えないとき（Linux 以外、`/proc` が無い、Linux でもファイルシステムが受け付けない `EOPNOTSUPP`・`EISDIR`）は、保存先の中に NDF 専用の作業ディレクトリを作り、そこで書き終えてから公開する（代わりの経路）。完成していない記録を `ndf-origin.json` の名前に置かない。手順は次のとおりで、すべて記述子を基準にした操作で行う
    1. `dir_fd` を基準に、作業ディレクトリ `.ndf-origin-work-<乱数>` を `os.mkdir(…, 0o700, dir_fd=dir_fd)` で作る。名前が既にあれば別の乱数で作り直す。作ったディレクトリを `O_DIRECTORY | O_NOFOLLOW` で開く（以下 `work_fd`）。続けて、`work_fd` を基準に帰属の記録 `owner` を `O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW`（`0o600`）で作り、`flock(LOCK_EX)` を取ってから、`{"ndf": "origin-work", "dev": …, "ino": …}`（`fstat(work_fd)` の番号）を書いて `fsync` する。`owner` の記述子とロックは 4 を終えるまで持つ
    2. `work_fd` を基準に `record` を `O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW`（`0o600`）で作り、中身をすべて書いて `fsync` する
    3. `os.link("record", "ndf-origin.json", src_dir_fd=work_fd, dst_dir_fd=dir_fd, follow_symlinks=False)` で公開する。`ndf-origin.json` が既にあれば `FileExistsError` になり、上書きせずに偽を返す
    4. 後始末として、`work_fd` を基準に `record` と `owner` を、`dir_fd` を基準に作業ディレクトリを消し、最後に `owner` の記述子を閉じる。消す前に、名前の指す装置番号と inode 番号が、自分の開いた記述子（`record`・`owner`・`work_fd`）の `fstat` と一致することを確かめる。一致しなければ消さずに残し、`OSError` として呼び出し元へ伝える
  - 作業ディレクトリは NDF が権限 `0o700` で作った、乱数の名前のディレクトリである。ほかの利用者はその中に置けない。同じ利用者が確かめと削除の間に中身を差し替えることまでは防げないが、NDF のロックに従わない外からの操作は保証の範囲の外とする（設計書の決定 3 の「保証の範囲」と同じ）
  - どちらの経路でも、来歴の記録の権限は `0o600` で、ほかの利用者は移し元のパスを読めない
  - 代償: 代わりの経路で 1〜4 の途中に止まると、作業ディレクトリ（中に `owner` と書きかけの `record` があることもある）が保存先に残る。`ndf-origin.json` には完成した記録しか現れない。残った作業ディレクトリは、次の保存先の用意で `sweep_origin_work` が回収する。1 の `os.mkdir` から `owner` を作るまでの間に止まった空の作業ディレクトリだけは、帰属を確かめられないので残る。保存先の判定と比べでは NDF の名前として扱い、止まらない（「NDF の書くファイルの表」と下の中断の表）
- 作業ディレクトリの回収（`sweep_origin_work`）: 名前ごとに次の順に確かめ、どこかで成り立たなければその作業ディレクトリには触らない
    1. `os.stat(名前, dir_fd=dir_fd, follow_symlinks=False)` が `is_origin_work` に当たる。`O_DIRECTORY | O_NOFOLLOW` で開き、`fstat` の番号が 1 の番号と一致する
    2. 中の `owner` を `O_RDWR | O_NOFOLLOW` で開け、通常のファイルで、中身が NDF の形で、`dev` と `ino` が作業ディレクトリの番号と一致する
    3. `owner` に `flock(LOCK_EX | LOCK_NB)` が取れる。取れなければ、書いている途中のプロセスがあるので触らない
    4. ロックを持ったまま中身を読み、`owner` と通常のファイルの `record` のほかに項目が無い
    5. `record`・`owner` の順に消し、作業ディレクトリの番号を 1 と同じく確かめ直してから `os.rmdir` で消す。`os.rmdir` は中身があれば失敗するので、確かめの後に加わったファイルも消さない
  - 呼び出すのは保存先の用意（`durable._hold_if_current`・`durable._align_store`）だけである。`_judge_store` が直下を見るときに作業ディレクトリの名前を集めて `Judged` に載せ、名前があるときだけ、確かめの後に同じ記述子で呼ぶ。そのため、作業ディレクトリが無いふだんの用意では、ディレクトリを読み直す処理は増えない
- `read_origin` が決まった形とみなすのは、JSON のオブジェクトで、次のどちらかのものだけである
  - `kind` が `placed` のもの
  - `kind` が `migrated` で、`source` が前のバージョンの保存先の形（`<…>/<プラグイン名>/state` で終わる絶対パス）のもの

`holds_data` の変更は、同じ関数を使う状態のホームの用意（`identity.prepare_state_dir`）にも効く。そちらでは、一時ファイルの名前のリンクだけを持つ旧い保存先を、データを持つものとして退避するようになる。名前を変えるだけでリンク先は動かないので、利用者のファイルは失われない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `write_origin` | 既にある | 前の実行か並行するほかの起動が書いた、または同じ名前のリンクやファイルがある | `os.link` の `FileExistsError`（どちらの経路も） | 名前の無いファイルを閉じ（代わりの経路では自分の作業ディレクトリを後始末し）、何もせず偽を返す。`ndf-origin.json` は変えない | 無し | 何度呼んでも同じ |
| `write_origin` | 書き込みに失敗する | ディスクの不足・権限 | `os.write`・`fsync`・`os.link` の `OSError` | 名前の無いファイルを閉じてから呼び出し元へ投げる。代わりの経路では、自分の作業ディレクトリを上の 4 の確かめを通したときだけ消し、確かめられなければ残す。どちらの経路でも `ndf-origin.json` は作られていない | 呼び出し元の停止（`legacy_store` は `LegacyError`、`places` は `PlaceError`） | 打ち直せば書き直す |
| `read_origin` | 無い・リンク・通常のファイルでない・JSON でない・形が違う | 来歴の記録が無いか、利用者が同じ名前で置いた | `read_origin` | `None` を返す | 無し（保存先の用意が「来歴の記録が無い」として止まる） | — |

書いている途中でプロセスが落ちても、利用者の操作なしに次の実行が続けられる。止まった時点ごとの扱いは次のとおりである。

| 止まった時点 | 残るもの | 次の実行での扱い |
| --- | --- | --- |
| 名前を付ける前（`O_TMPFILE` の経路） | 何も残らない | `places.prepare` か移し替えが `write_origin` を呼び直して記録を置く |
| 名前を付けた後（`O_TMPFILE` の経路） | `ndf-origin.json` だけ | `places.prepare` は記録があるので書かない。移し替えのやり直しでは、移し先に移し元と同じデータと今回の移し元を指す `ndf-origin.json` があるので、比べ（`_difference`）を通り、`write_origin` が偽を返して移し元の削除へ続く |
| 公開の前（代わりの経路） | 作業ディレクトリ（`owner` と書きかけの `record` を含むことがある） | `ndf-origin.json` は無いので、`places.prepare` か移し替えが `write_origin` を呼び直し、新しい作業ディレクトリで記録を置く。保存先の判定（`_judge_store`・`holds_data`・`_mark_state` の空の判定・`_only_loop_records`）は `is_origin_work` で作業ディレクトリを無視し、移し替えの比べ（`_difference`）も移し先の側では外すので、止まらない。残った作業ディレクトリは、次の保存先の用意で `sweep_origin_work` が回収する |
| 公開の後、後始末の前（代わりの経路） | 完成した `ndf-origin.json` と作業ディレクトリ | `O_TMPFILE` の経路の「名前を付けた後」と同じく続く。作業ディレクトリは上と同じく判定では無視し、次の保存先の用意で回収する |

保存先の移し替え（`legacy_store`）の途中で止まった場合も、`places.prepare` の途中で止まった場合も同じである。代わりの経路の作業ディレクトリの名前は、NDF の書くファイルの表に載せる。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `write_origin` | `places._write_ignore_all`、`legacy_store._write_marker`、`identity.format_tmp` | 3 つを読んだ | 使えない。どれも決まった名前の一時ファイルを `write_text` で開くので、同じ名前のリンクをたどる |
| `read_origin` | `legacy_store.moved`、`durable_locks.lock_owner` | 2 つを読んだ | 使えない。どちらもパスを `read_text` で読み、リンクをたどる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `write_origin` | 無いディレクトリの記録を書き、真を返す。直下に `ndf-origin.json` のほかの名前が増えない | 2 回目は偽を返し、中身は 1 回目のまま。`os.link` を差し替えて例外を投げると、例外が伝わり、`ndf-origin.json` もほかの名前も残らない。`O_TMPFILE` を使えない形（`os.open` を差し替えて `EOPNOTSUPP`）でも記録を置け、権限が `0o600` で、作業ディレクトリが残らない。代わりの経路で `os.link` の前に `ndf-origin.json` を読む関数を差し替えて呼ぶと、`ndf-origin.json` は無い（書きかけの記録が見えない）。`os.write` を差し替えて短い書き込み（中身より少ないバイト数）を返すと、残りも書いて完成した記録を置く。0 を返すと `OSError` で止まり、`ndf-origin.json` は作られない。作業ディレクトリだけが残った形（公開の前に止まった）から呼び直すと記録を置け、`write_origin` 自身は残った作業ディレクトリを消さない（回収は `sweep_origin_work`）。作業ディレクトリの中に `owner` が NDF の形で番号付きで置かれる。後始末の前に作業ディレクトリの中の `record` を別のファイルへ差し替えると、そのファイルを消さずに `OSError` を伝える。移し先に移し元と同じデータと、今回の移し元を指す `ndf-origin.json` があり、ほかの名前が無い形（名前を付けた後に止まった）から移し替えをやり直すと、`write_origin` が偽を返して移行が終わる | 同じ名前のリンクがあれば偽を返し、リンク先は変わらない |
| `read_origin` | `placed` と `migrated` の記録を返す | `migrated` の `source` が前のバージョンの保存先でなければ `None` | リンク・ディレクトリ・壊れた JSON は `None` |
| `holds_data` | 通常のファイルの一時ファイルだけなら偽。表の正規表現に完全一致するリンクでない作業ディレクトリだけでも偽 | — | 一時ファイルの名前のリンクがあれば真。`.ndf-origin-work-` で始まるが完全一致しない名前（`.ndf-origin-work-a.b` など）と、一致する名前の通常のファイル・リンクがあれば真 |
| `is_origin_work` | 完全一致する名前のディレクトリで真 | 接頭辞だけの `.ndf-origin-work-` で偽 | 一致する名前のリンク・通常のファイル、`.` を含む名前で偽 |
| `sweep_origin_work` | `owner` が NDF の形で番号が一致し、中身が `owner` と `record` だけの作業ディレクトリを消す | `owner` だけの作業ディレクトリも消す | 別の記述子が `owner` の排他を持つ間・`owner` の無い空の作業ディレクトリ・番号の違う `owner`・利用者のファイルを足した作業ディレクトリ・リンクは消さない |

## 保存先の見分け（`durable.py`）

満たす決定: 決定 1・決定 2・決定 3、受け入れ条件 1〜8、I1・I2

分け方の理由: 見分けの規則は `_judge_store` だけが持ち、最初の確かめ（`_seen_store`）と書く直前の確かめ（`_open_seen`）はどちらもそれを呼ぶ。最初の確かめは、ロックのファイルの場所も見る（決定 3）。書く直前の確かめは、開いた記述子を返し、続く書き込みはその記述子を基準にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Seen` | `durable.py` | 新設 | `@dataclass(frozen=True) Seen(root: Path, exists: bool, root_id: Optional[tuple[int, int]], parent_id: tuple[int, int])` | 最初の確かめで覚えた `root` と親の装置番号と inode 番号 |
| `_ndf_names` | `durable.py` | 新設 | `() -> NameRules` | 表の `ndf-state` の行から、直下の名前の完全一致の組と `match` の正規表現の組を、ファイルかディレクトリかと一緒に返す（1 プロセスで 1 回読む） |
| `_format_is_ndf` | `durable.py` | 新設 | `(dir_fd: int) -> bool` | `format.json` が通常のファイルで、整数の `format` とオブジェクトの `dbos` を持つ JSON のオブジェクトかを返す |
| `Judged` | `durable.py` | 新設 | `@dataclass(frozen=True) Judged(reason: Optional[str], found: Optional[int], dbos: Optional[dict[str, Any]], work_dirs: tuple[str, ...])` | `_judge_store` の結果。`reason` は停止理由（見分けられれば `None`）。`found` は今の `_read_format` と同じ意味の形の番号（空なら `None`、`format.json` が無ければ 0）。`dbos` は `format.json` の `dbos` の値。`work_dirs` は直下で見つけた作業ディレクトリの名前 |
| `_judge_store` | `durable.py` | 新設 | `(dir_fd: int) -> Judged` | 記述子のディレクトリが NDF の保存先と見分けられるかを判定し、判定のために読んだ形の番号と DBOS の記録も返す。`format.json` は 1 回だけ読んで解析する |
| `_seen_store` | `durable.py` | 新設 | `(root: Path) -> Seen` | 最初の確かめ。`root` と親のロックのファイルの場所を確かめ、見分けられれば番号を覚えて返し、見分けられなければ何も作らずに `StoreNotNdf` を投げる |
| `_open_seen` | `durable.py` | 新設 | `(seen: Seen, rejudge: bool = True) -> tuple[int, Judged]` | 書く直前の確かめ。最初に確かめたのと同じディレクトリを開くか、無ければ確かめた親の下に作って開き、`_judge_store` を通った記述子と、その判定の結果を返す。呼び出し元は、形の番号と DBOS の記録を `format.json` から読み直さず、この結果を使う。`rejudge` が偽なら、作るときに名前が既にあれば判定し直さずに `StoreNotNdf` で止まる |

`NameRules` は `_ndf_names` が返す内部の型で、`durable.py` に置く。次の 2 つを持つ。

- `exact: dict[str, bool]`（名前 → ディレクトリか）
- `patterns: tuple[tuple[re.Pattern[str], bool], ...]`

- `_judge_store`
  - 事前条件: `dir_fd` はリンクをたどらずに開いたディレクトリの記述子
  - 事後条件: 判定の間にファイルを作らず、書かない
- `_seen_store`
  - 副作用: 無い。ロックのファイルを作る前に呼ぶ
- `_open_seen`
  - 事後条件: 返す記述子は呼び出し元が閉じる
  - 副作用: `root` が無いときだけ、`os.mkdir(<名前>, dir_fd=<親>)` でディレクトリを作る

`_judge_store` の判定は「分岐の条件と結果」の表のとおりである。

### 分岐の条件と結果

`_judge_store` は、直下の項目を `os.stat(名前, dir_fd=…, follow_symlinks=False)` で見る。上の行から順に当てはめ、最初に当たった行の結果を返す。

| 条件の組み合わせ | 結果 |
| --- | --- |
| 直下に `.git` がある（種類によらない） | 停止理由「`.git` がある」 |
| 直下が空か、通常のファイルの書き途中の一時ファイル（`.format.json.` で始まり `.tmp` で終わる）と、`identity.is_origin_work` に当たる来歴の作業ディレクトリだけ | 見分けられる（空） |
| `format.json` が通常のファイルで、`_format_is_ndf` が真 | 見分けられる（形の番号を持つ保存先） |
| `format.json` があるが、通常のファイルでないか `_format_is_ndf` が偽 | 停止理由「`format.json` が NDF の形でない」 |
| `format.json` が無く、`identity.read_origin` が `None` | 停止理由「来歴の記録が無い」 |
| `format.json` が無く、来歴の記録があり、ほかの直下の名前がすべて `_ndf_names` に当たり、種類（ファイルかディレクトリか、リンクは不可）も合う | 見分けられる（来歴を持つ古い保存先） |
| 上のどれにも当たらない | 停止理由「NDF の置かない名前かリンクがある: <名前を最大 5 つ>」 |

名前の照合は、`exact` の完全一致か、`patterns` の `re.fullmatch` だけで当てる（決定 2）。名前を前方一致で当てる経路は置かない。

`_seen_store` の分岐は次のとおりである。

| 条件の組み合わせ | 結果 |
| --- | --- |
| `root` がリンク（`os.lstat`） | `StoreNotNdf`（理由「渡されたパスがリンクである」） |
| `root` が無い | 親を同じく `os.lstat` で確かめ、リンクでないディレクトリなら `exists` が偽の `Seen`。親が無いかリンクなら `StoreNotNdf` |
| `root` がディレクトリ | `O_DIRECTORY`・`O_NOFOLLOW` で開いて `_judge_store` を通し、通れば `exists` が真の `Seen` |
| 親の `state.lock` か `maint.lock` が `durable_locks.lock_place_ok` を通らない | `StoreNotNdf`（理由にそのパスを載せる） |

表の 1〜3 行目は `root` の状態で分かれ、上から順に当てはめる。4 行目のロックの場所の確かめは、`root` が 1〜3 行目のどれに当たるかによらず、`Seen` を返す前に必ず行う。

`_open_seen` の分岐は、設計書の決定 3 の「書く直前の同じディレクトリの確かめ」の表のとおりである。名前が既にあって作れなかったときは、`rejudge` が真なら `_seen_store` で 1 回だけ判定し直し、判定し直しても作れなければ `StoreNotNdf` で止まる。回数を限らないと、ほかのプロセスが名前を置き続ける場合に止まらなくなる。そのため 1 回に限る。

`_retire_store` が退避の後に新しい保存先を作るときは、`rejudge` を偽にして呼ぶ。退避の後に元のパスへ現れたディレクトリは、空でも NDF が作ったものではないので採用しない。判定し直すと、利用者が同じ名前で用意した空のディレクトリが新しい保存先として書き換えられる。止まるときは、`retired_to` に退避先を持たせる（下の異常系の表）。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 停止理由に載せる名前の上限 | 定数 | `durable.py` の `NOT_NDF_SAMPLE` | 5（決定 4） |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_seen_store` | 見分けられない | 誤ったパス・利用者のディレクトリ・ロックの場所の利用者のファイル | `_judge_store`・`lock_place_ok` | `StoreNotNdf` を投げる | 呼び出し元が結果 JSON（`stopped`・`precondition`、`items` の `reason` は `not_ndf_store`）を出す | 何も作っていない。パスを直して打ち直す |
| `_seen_store` | ディレクトリを開けない | 権限が無い | `os.open` の `PermissionError` | `StoreConfigBroken` を投げる（今の書けない保存先と同じ） | 結果 JSON（`config_broken`） | 権限を直して打ち直す |
| `_open_seen` | 番号が覚えた値と違う | 確かめた後に `root` か親が置き換わった | `_open_seen` | 書かずに `StoreNotNdf` を投げる | 同上（`precondition`） | 親の `state.lock` は残る（I2）。打ち直せば最初から確かめる |
| `_open_seen` | 中身が見分けられなくなった | 確かめた後に利用者のファイルが加わった | `_judge_store` | 書かずに `StoreNotNdf` を投げる | 同上 | 同上 |
| `_ndf_names` | 表を読めない | 表の形の誤り | `ndf.contracts.facts` | 例外をそのまま伝える（今の表の読み込みの失敗と同じ） | 内部の誤りの結果 JSON | 表を直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_ndf_names` | `ndf.contracts.facts.rows` | `facts.py` を読んだ | 使う。`facts.rows("ndf-files", location="ndf-state")` で行を読む |
| `_format_is_ndf` | `_read_format` | `durable.py` を読んだ | 使えない。`_read_format` はパスを読み、`dbos` のキーを確かめない。`_read_format` は形の番号を返す役のまま残す |
| `_judge_store` | `identity.holds_data`、`identity._is_format_tmp` | `identity.py` を読んだ | `_is_format_tmp` の名前の規則を使う。`holds_data` はリンクを区別しないので使わない |
| `_seen_store`・`_open_seen` | `identity.taken_targets`、`identity.retired_name` | `identity.py` を読んだ | 使えない。どちらも退避先の名前を扱い、装置番号と inode 番号の照合を持たない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_judge_store` | 空・今の形の `format.json`・来歴の記録と NDF の名前だけ、の 3 つで `None` | 通常のファイルの一時ファイルだけなら空とみなす | 設計書のテスト設計の決定 1・決定 2 の行（`.git`・`README.md`・`{"format": 1}`・リンクのマーカー・`sv` のリンク・`dbos-backup-p4-20261108`・照合の当たらない例） |
| `_seen_store` | 無い `root` で親の番号を返す | — | リンクの `root`、親の `state.lock` が利用者のファイルかリンク（設計書のテスト設計の 2・I2 の行） |
| `_open_seen` | 覚えた番号と一致すれば記述子を返す。無い `root` は作って返す | 作る直前に同じ名前のディレクトリが置かれたら判定し直す | `root` を別の空のディレクトリへ差し替えると止まる |

## 保存先の用意の流れ（`durable.py`）

満たす決定: 決定 3・決定 4、受け入れ条件 1〜8、I1〜I3

分け方の理由: 3 つの書く経路（設計書の決定 3 の (a)・(b)・(c)）は、それぞれが持つロックの下で `_open_seen` を呼び、返った記述子で書く。書き込みの関数（`_write_format`・`_record_dbos`）は記述子を受ける形に変え、パスの操作でリンクをたどらないようにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `prepare_store` | `durable.py` | 変更 | 変えない（`(root: Path, now: datetime \| None = None) -> StoreReady`） | 繰り返しの各回の最初に `_seen_store` を呼び、その `Seen` を下の 3 つへ渡す |
| `_hold_if_current` | `durable.py` | 変更 | `(root: Path, seen: Seen) -> bool` | `seen.exists` が偽なら、ロックを取らずに偽を返す（今の「無い保存先は偽」と同じ。作成は `_align_store` が行う）。共有のロックを取ったら、まず `_open_seen` を呼ぶ。`format.json` の形の番号が今のものでも NDF の形でない（`dbos` のキーが無いなど）なら、`_record_dbos` を呼ばず、登録せずにロックを閉じて `StoreNotNdf` で止まる（`_open_seen` を入れる前は `_format_is_ndf` を直接呼ぶ。下の段落）。`_read_format` は呼ばず、`_open_seen` が返す `Judged.found` で今の形かを決める。今の形なら `Judged.dbos` を `_record_dbos` へ渡し、`Judged.work_dirs` があれば `identity.sweep_origin_work` を呼ぶ。どちらも済んでから `_held_stores` へ登録する。失敗したら登録せずにロックを閉じて伝える |
| `_align_store` | `durable.py` | 変更 | `(root: Path, now: datetime, seen: Seen) -> Path \| None` | 排他を取った直後に `_open_seen` を 1 回呼び、返った `Judged.found` を「排他の下で読み直した形の番号」として、下の「`_align_store` の分岐」の表のとおりに書くか、退避へ渡すか、止まる。書くときは同じ記述子を使い、`_open_seen` を呼び直さない。`Judged.work_dirs` があれば `identity.sweep_origin_work` を呼ぶ。既にある `format.json` を置き換えることは無い |
| `_retire_store` | `durable.py` | 変更 | `(root: Path, found: int, now: datetime, seen: Seen) -> Path` | 旧い NDF のロックと退避先を確かめた後、名前を変える直前に `_open_seen` を通す。名前を変えた後は、親の下に新しく作る形の `Seen` で `_open_seen(…, rejudge=False)` を通して書く |
| `_write_format` | `durable.py` | 変更 | `(dir_fd: int) -> None` | 記述子のディレクトリに、既存のパスを開かない作り方で一時ファイルを作って書き、`os.replace(src_dir_fd=…, dst_dir_fd=…)` で `format.json` へ置き換える |
| `_record_dbos` | `durable.py` | 変更 | `(dir_fd: int, found: Optional[dict[str, Any]]) -> None` | 呼び出し元が `_open_seen` から受けた DBOS の記録（`found`）が今のものと違えば、記述子のディレクトリへ `_write_format` で書き直す。`format.json` を読み直さない |

`_align_store` の分岐は、上の行から順に当てはめ、最初に当たった行の結果にする。

| 条件の組み合わせ | 結果 |
| --- | --- |
| `format.json` があり、`_format_is_ndf` が偽 | 書き込みも退避もせずに `StoreNotNdf` で止まる |
| 排他の下で読み直した形の番号が今より新しい | 今の `_refuse_newer` と同じく `StoreFormatNewer` で止まる |
| 排他の下で読み直した形の番号が今のもの（ほかのプロセスが先に用意した） | 書かず退避もせずに `None` を返し、`prepare_store` の繰り返しで共有のロックを取り直す（今と同じ） |
| 空と読めた | 最初に通した `_open_seen` の記述子で `_write_format` で書く |
| 形の番号が 0 で、`format.json` が無く（`os.lstat` が `FileNotFoundError`）、`identity.read_origin` が `placed` を返し、`dbos/` が無い | 退避せずに、最初に通した `_open_seen` の記述子で `_write_format` で書く（設計書の決定 1 の表の `placed` の扱い） |
| ほかの古い保存先（`migrated` の記録を持つもの、`placed` でも `dbos/` を持つものを含む） | `_retire_store` へ渡す |

1 行目の確かめは、実装の段階で置き場所を変える。`_open_seen` を入れる前の段階（実装計画 [issue-5160-plan.md](./issue-5160-plan.md) の Task 3「保存先の表の位置の用意が来歴の記録を書く」まで）は、`_align_store` と `_hold_if_current` が `_format_is_ndf` を直接呼ぶ。`_judge_store` がまだ無く、既存の `format.json` を置き換えず退避もしないためである。`_open_seen` を入れる段階（同じ実装計画の Task 6「書く直前と退避の後にも確かめ、10 系の保存先を引き継ぐ」）では、書く直前と名前を変える直前の確かめを `_open_seen` の `_judge_store` へ集め、`_align_store` と `_hold_if_current` から `_format_is_ndf` の直接の呼び出しを外す。`_open_seen` は書く前と退避の前に必ず通るので、1 行目と同じ `format.json` を止める。

`format.json` を読んで解析する回数は、今の形の保存先を開く通常の経路（`prepare_store` が 1 回目の `_hold_if_current` で返る経路）の全体で 2 回にする。これまでの 2 回（`_hold_if_current` の `_read_format` と `_record_dbos`）と同じである。内訳は、ロックを取る前の最初の確かめ（`_seen_store` の `_judge_store`）の 1 回と、共有のロックの下の確かめ（`_open_seen` の `_judge_store`）の 1 回である。`_hold_if_current` は `_read_format` を呼ばず、`_record_dbos` も読み直さず、どちらも `_open_seen` が返す `Judged` を使う。ロックの下の 1 回を省けないのは、最初の確かめの後に中身が変わることがあるためである（設計書の決定 3）。作成と退避の経路（`_align_store`・`_retire_store`）は、排他の下の `_open_seen` の 1 回ずつが加わる。

- `_write_format`
  - 事後条件: `format.json` は通常のファイルで、`{"format": STORE_FORMAT, "dbos": {…}}` を持つ。一時ファイルの名前は `.format.json.<pid>.<乱数>.tmp` で、`.format.json.` で始まり `.tmp` で終わる形を保つ
  - 副作用: 一時ファイルを `O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW` で作る。失敗したら作った一時ファイルを消す
- `_hold_if_current`
  - 事後条件: 真を返したときだけ、`_held_stores[root]` に共有のロックがある

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_hold_if_current` | 書く直前の確かめで止まる | 共有を取った後に中身が変わった | `_open_seen` | 登録せずにロックを閉じ、`StoreNotNdf` を伝える | 結果 JSON（`precondition`） | 親の `state.lock` は残る。`_held_stores` に残らないので、同じプロセスの次の呼び出しも最初から確かめる |
| `_hold_if_current` | `_record_dbos` が失敗する | 書けない | `_write_format` の `OSError` | 登録せずにロックを閉じて伝える | 今と同じ | 同上 |
| `_align_store` | 書く直前の確かめで止まる | 排他を取った後に中身が変わった | `_open_seen` | 書かずに `StoreNotNdf` を伝える | 結果 JSON（`precondition`） | 親の `state.lock` は残る |
| `_retire_store` | 名前を変える前の確かめで止まる | 旧い NDF のロックを取る間に中身が変わった | `_open_seen` | 名前を変えずに `StoreNotNdf` を伝える | 同上 | 何も動いていない |
| `_retire_store` | 名前を変えた後の確かめで止まる | 退避の後の `root` に、ほかのもの（空のディレクトリを含む）が置かれた | `_open_seen(…, rejudge=False)` | `StoreNotNdf` を、`paths` に渡されたパスと退避先、`retired_to` に退避先を持たせて投げる。メッセージに「`<渡されたパス>` を `<退避先>` へ退避したが、その後の確かめで止まった」と書く（決定 4） | 結果 JSON（`precondition`）。`items` に退避先が載る | 退避した記録は退避先に残る |
| `_write_format` | 書けない | ディスクの不足・権限 | `OSError` | 作った一時ファイルを消して伝える | `_retire_store` の中なら今と同じ `StoreConfigBroken` | 打ち直せば書き直す |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ保存先を使う複数の NDF のプロセス | 保存先のディレクトリ・親の `state.lock` | 今の形を使う経路は共有、作成と退避は排他（今と同じ）。どの経路も書く直前に、持っているロックの下で `_open_seen` を通す | `prepare_store` は止まるまで何も書かないので、打ち直せば最初から確かめる |
| NDF のロックに従わない外からの書き込み | 保存先のディレクトリ | 防げない（設計書の決定 3 の「保証の範囲」） | 最後の確かめと名前の変更の間に入ったファイルは、退避先へ一緒に移って残る |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `prepare_store` | 受け入れ条件 6・7・8（古い番号の退避・空への作成・今の形の利用） | 退避した後の繰り返しの回で、新しい `root` を見分けて使う | 受け入れ条件 1〜4 の停止 |
| `_hold_if_current` | 今の形なら登録して真。`format.json` を開いて解析する関数を差し替えて数えると、今の形の保存先を開く `prepare_store` の全体で 2 回である。作業ディレクトリが残っていれば `sweep_origin_work` が 1 回呼ばれ、無ければ呼ばれない | 今の形の `format.json` が残っていれば、確かめの後に `README.md` だけを足しても止まらない（`_judge_store` は妥当な `format.json` で見分けるため） | 確かめの直後に `README.md` を足し、`format.json` を `dbos` のキーの無い形へ書き換えると、登録されずロックが放されている（設計書のテスト設計の決定 3 の行） |
| `_align_store` | 空なら書く。`placed` の来歴の記録と `loops/<名前>/record.jsonl` だけを持つ保存先は、退避されずに `format.json` が書かれ、`loops/` が元の場所に残る | `placed` の記録と `dbos/` を持つ保存先は退避される。`placed` の記録と読めない `format.json` を持つ保存先では、`StoreNotNdf` で止まり、`format.json` と `loops/` が元のパスに残り、退避先も新しい保存先も作られない。`migrated` の記録を持つ保存先は今と同じく退避される | `_read_format` の直後に `README.md` を足すと書かずに止まる |
| `_retire_store` | 古い保存先を退避して新しく書く | — | 旧いロックの取得の中で `.git` を足すと名前を変えずに止まる。退避の後だけ止めると `retired_to` が載る。名前を変えた直後に元のパスへ空のディレクトリを置くと、そのディレクトリに書かずに止まり、`retired_to` が載る |
| `_write_format` | 書いた `format.json` が今の形 | — | `.format.json.<今の pid>.tmp` のリンクがあっても、リンク先は変わらない |

## ロックのファイル（`durable_locks.py`）

満たす決定: 決定 3・決定 4、受け入れ条件 2・4、I2

分け方の理由: ロックのファイルの確かめは、最初の確かめ（パスで見る `lock_place_ok`）と、排他を取った後の確かめ（記述子で見る `_held_file_ok`）に分ける。どちらも中身の形は `owner_text_ok` の 1 か所で判定する。`write_owner` の中で確かめれば、排他で書く経路（`lock`・`store_lock`）のどれも漏れない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `StoreNotNdf` | `durable_locks.py` | 新設 | `StoreNotNdf(message: str, paths: tuple[Path, ...] = (), retired_to: Optional[Path] = None)`。`kind = "precondition"`、`reason = "not_ndf_store"` | 保存先と見分けられないディレクトリで止まったことを表し、退避の後に止まったときは退避先を持つ |
| `open_lock_file` | `durable_locks.py` | 変更 | 変えない（`(path: Path) -> IO[str]`） | これまでは `open(path, "a")` で開き、リンクをたどっていた。この変更では、`os.open(path, O_RDWR \| O_CREAT \| O_NOFOLLOW)` で開き、読み書きできる記述子を返す。リンクをたどらない。`O_TRUNC` と `O_APPEND` は付けない |
| `owner_text_ok` | `durable_locks.py` | 新設 | `(text: str) -> bool` | 中身が空か、`write_owner` が書く `host`・`pid`・`at` を持つ JSON のオブジェクトの 1 行かを返す |
| `lock_place_ok` | `durable_locks.py` | 新設 | `(path: Path) -> bool` | パスが無いか、リンクでない通常のファイルで中身が `owner_text_ok` を通るかを返す |
| `_held_file_ok` | `durable_locks.py` | 新設 | `(handle: IO[str], path: Path) -> bool` | 排他を取った記述子が、今のパスと同じ inode で、リンク数 1 の通常のファイルで、同じ記述子の先頭から読んだ中身が `owner_text_ok` を通るかを返す（設計書の決定 3 の 3 つ） |
| `write_owner` | `durable_locks.py` | 変更 | `(handle: IO[str], path: Path) -> None` | `_held_file_ok` が偽なら書かずに `StoreNotNdf` を投げる。真なら、同じ記述子で先頭へ戻り（`seek(0)`）、空にして（`truncate(0)`）オーナーの記録を書く |

`lock` と `store_lock` は `write_owner` へパスを渡すだけで、シグネチャと責務は変えない。

`open_lock_file` の変更は、ほかの呼び出し元（`progress/lane/machine.py`・`progress/store.py`）にも効く。どちらも NDF が作るロックのファイルで、リンクを置く経路は無いので振る舞いは変わらない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `open_lock_file` | パスがリンク | 利用者か別のツールがリンクを置いた | `os.open` の `ELOOP` | `StoreNotNdf` を投げる | 結果 JSON（`precondition`）。`items` にそのパス | 何も書いていない |
| `open_lock_file` | 作れない | 権限・ディスク | `OSError` | 今と同じ `StoreConfigBroken` | 今と同じ | 今と同じ |
| `write_owner` | 記述子の確かめが通らない | 確かめた後の置き換え・ハードリンク・利用者の中身 | `_held_file_ok` | 書かずに `StoreNotNdf` を投げる。記述子は呼び出し元（`store_lock`・`_held_exclusive` の `finally`）が閉じる | 結果 JSON（`precondition`） | ファイルの中身は変わらない |

`open_lock_file` がリンクで止まる扱いは、`StoreConfigBroken` でなく `StoreNotNdf` にする。書き込みの権限の問題ではなく、NDF のものでないファイルが置かれていることを示すためである（決定 4 の理由と同じ）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `StoreNotNdf` | `StoreRetireTargetExists`・`StoreConfigBroken` | `durable_locks.py` を読んだ | `StoreStopped` を継ぐ形を同じにする。`StoreConfigBroken` は意味が違うので使わない（決定 4） |
| `owner_text_ok` | `lock_owner` | `durable_locks.py` を読んだ | 使えない。`lock_owner` はパスを読み、表示の文を返す |
| `lock_place_ok`・`_held_file_ok` | `identity._open_existing`、`identity._try_exclusive` | `identity.py` を読んだ | 使えない。旧い NDF のロックを開くだけで、種類とリンク数を確かめない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `StoreNotNdf` | `stopped` の結果の `kind` が `precondition`、`items` の `reason` が `not_ndf_store` | `retired_to` を渡したとき `paths` に退避先がある | — |
| `owner_text_ok` | 空と `write_owner` の 1 行で真 | 末尾の改行の有無で変わらない | 利用者の文で偽 |
| `lock_place_ok` | 無いパスと、NDF のロックのファイルで真 | — | リンク・ディレクトリ・利用者の中身で偽 |
| `write_owner` | NDF のロックのファイルなら書く。`open_lock_file` で開いた記述子で、既存の空のファイルと、オーナーの記録を持つファイルのどちらも、排他を取った後に読んで確かめてから書ける | — | 確かめの後に利用者のファイルへ差し替えるか、ハードリンクにすると、書かずに止まる（設計書のテスト設計の決定 3 の行） |

## 前のバージョンの記録の移し替え（`legacy_store.py`）

満たす決定: 決定 1、受け入れ条件 5、I3

分け方の理由: 来歴の記録は、移し終えて比較で一致を確かめた後、移し元を消す前に書く（設計書の決定 1 の (3) の順序）。旧位置のマーカーの移し先を読む関数は、`places.py` が引き継ぎに使うので、マーカーを書く側と同じモジュールに置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `moved_to` | `legacy_store.py` | 新設 | `(legacy: Path) -> Optional[Path]` | `legacy` は今の `moved` と同じく前のバージョンのディレクトリ（`<git の共通ディレクトリ>/ndf`。`places._legacy_dir(cwd)` の値）を受ける。マーカー `legacy / STATE / FORMAT_FILE`（`<…>/ndf/state/format.json`）が通常のファイルで読め、`format` が `MOVED_FORMAT` なら、`MOVED_KEY` の移し先のパスを返す。そうでなければ `None` |
| `_migrate_target` | `legacy_store.py` | 変更 | 変えない | `state` では、まず `_settle` の前に、移し元の `state` の直下に `ndf-origin.json` か、来歴の作業ディレクトリの名前の行の正規表現に完全に一致する名前（種類によらない）があるかを確かめる。照合の正規表現は `identity.is_origin_work` と同じく表から読む。あれば、何もコピーせず、来歴の記録も書かず、移し元を残して `LegacyError` で止まる。無ければ、`_settle` の後、`_drop_source` の前に、移し先を `O_DIRECTORY \| O_NOFOLLOW` で開いた記述子で `identity.write_origin(<記述子>, "migrated", now, source=legacy / STATE)` を呼ぶ |
| `_difference` | `legacy_store.py` | 変更 | 変えない | `name` が `state` のときだけ、移し先の側の `ndf-origin.json` を比べから外す。外すのは、移し元に同じ名前が無く、移し先の記録が `read_origin` で妥当な `migrated` で、その `source` が今回の移し元（`legacy / STATE`）と同じときに限る。移し先の側の `identity.is_origin_work` に当たる項目も、移し元に同じ名前が無いときに限って外す。移し元の側の同じ名前のファイルは外さず、今と同じく比べる |

- `moved_to`
  - 副作用: マーカー `legacy / STATE / FORMAT_FILE` をリンクをたどらずに開いて読む。パスの組み立ては今の `moved` と `_write_marker` と同じにする

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_migrate_target` | 来歴の記録を書けない | ディスクの不足・権限 | `write_origin` の `OSError` | 今の `_as_legacy_error` で `LegacyError` にする | 今の移し替えの停止と同じ（`precondition`） | 移し元は残るので、打ち直せば移し直す |
| `_migrate_target` | 移し元に `ndf-origin.json` か来歴の作業ディレクトリの名前がある | 利用者が同じ名前のファイルを置いた | `_settle` の前 | 何もコピーせず、来歴の記録を書かず、移し元を消さずに `LegacyError` で止まる。理由に「移し元 `<パス>` に NDF の来歴の記録と同じ名前のファイルがあり、移し先に来歴を書けない。そのファイルを移してから打ち直す」と書く | `precondition` | 移し元は残る。ファイルを移して打ち直せば移し直す |
| `moved_to` | マーカーが無い・リンク・読めない | 移していない、または壊れたマーカー | `moved_to` | `None` を返す | 無し | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_migrate_target` | 移した先に `migrated` の来歴の記録がある（設計書のテスト設計の 5・I3 の通常の移行の行）。移し元に `ndf-origin.json` があると、移し先を作らずに止まり、そのファイルを移し元から移して打ち直すと移行が終わる | 来歴の記録を書いた後、移し元を消す前に止めた形からやり直すと通る | — |
| `_difference` | 移し先にだけある、今回の移し元を指す `migrated` の来歴の記録は同じとみなす | 移し先の来歴の記録が別の移し元を指すか形が違えば、違いとして返す | 移し元にある同じ名前のファイルは比べの対象に残り、移し先に同じ中身が無ければ違いとして返す。`_migrate_target` は移し元を消さずに止まる。来歴の記録のほかの差は今と同じく違いとして返す |
| `moved_to` | 今の `_write_marker` が書いたマーカーから移し先を返す | — | リンクのマーカー・壊れた JSON で `None` |

## 保存先の表の位置の用意（`places.py`）

満たす決定: 決定 1、受け入れ条件 5、I1・I3

分け方の理由: 来歴の記録を書く条件の判定は `_mark_state` に閉じ、`prepare` は行 `ndf-state` のときに呼ぶだけにする。ループの記録だけかの判定は、判定の規則が長いので `_only_loop_records` に分ける。`core` は `domains/loop` を読まないので、ループのイベントの形はスキーマの必須のキー（`version`・`at`・`kind`）で確かめる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `prepare` | `places.py` | 変更 | 変えない | 行が `ndf-state` なら、今の `_make` でフォルダを用意した後に `_mark_state` を呼ぶ |
| `_mark_state` | `places.py` | 新設 | `(path: Path, cwd: Path) -> None` | 最初に `path` を `O_DIRECTORY \| O_NOFOLLOW` で開き、リンクなら何も書かずに戻る（続く保存先の用意がリンクを拒む）。開けたら、その記述子を基準に下の分岐の表を当てはめ、当たれば同じ記述子で `identity.write_origin` を呼ぶ |
| `_only_loop_records` | `places.py` | 新設 | `(dir_fd: int) -> bool` | 直下が `loops/` だけ（通常のファイルの一時ファイル `.format.json.<…>.tmp` と、`identity.is_origin_work` に当たる来歴の作業ディレクトリは無視する）で、その下がディレクトリだけで、各ディレクトリの中が `record.jsonl` だけで、各行が `version`・`at`・`kind` を持つ JSON のオブジェクトかを返す。どれもリンクをたどらずに見る |

### 分岐の条件と結果

`_mark_state` は上の行から順に当てはめ、最初に当たった行の結果にする。

| 条件の組み合わせ | 結果 |
| --- | --- |
| `format.json` か来歴の記録がある（種類によらない） | 書かない |
| `legacy_store.moved_to(_legacy_dir(cwd))` が `path.resolve()` と同じ | `migrated` の記録を、移し元を `_legacy_dir(cwd) / "state"` にして書く |
| `path` が空（直下が無いか、通常のファイルの `format.json` の一時ファイルと、`identity.is_origin_work` に当たる来歴の作業ディレクトリだけ） | `placed` の記録を書く |
| `dbos/` が無く、`_only_loop_records(path)` が真 | `placed` の記録を書く |
| 上のどれにも当たらない（`backup/` だけ、`dbos/` だけなど） | 書かない |

`placed` を書くかは、フォルダを自分で作ったかでなく、開いたフォルダの中身だけで決める。作ったフォルダは空なので、空の判定で `placed` が付く。作った後に同じパスへ別のディレクトリが置かれても、作った対象と開いた対象を結び付ける手段が無いので、中身の判定を省かない。

`moved_to` へ渡すのは、旧位置の今の `_legacy_dir(cwd)`（`<git の共通ディレクトリ>/ndf`）である。マーカーはその下の `state/format.json` にある。`state` まで含めたパスを渡すと `<…>/ndf/state/state/format.json` を読み、マーカーを見つけられない。来歴の記録の移し元には、前のバージョンの保存先 `_legacy_dir(cwd) / "state"` を書く（`read_origin` が `<…>/<プラグイン名>/state` の形を求めるため）。マーカーの引き継ぎは `placed` より先に置く。10 系の名前を持つ保存先に `placed` を付けると、`dbos/` を持つ古い保存先が退避されずに今の形として使われうるためである（設計書の決定 1 の表の `placed` の扱い）。

`_mark_state` は、来歴の記録を書く前に `ndf-state` そのものをリンクをたどらずに開く。今の `_make` は、既にあるリンクの参照先がディレクトリなら通す。`write_origin` の `O_NOFOLLOW` は末尾のファイル名にしか効かないので、記述子を基準にしないとリンク先へ来歴の記録を書いてしまう。

- 繰り返しの終わる条件: `_only_loop_records` は、条件に合わない項目を 1 つ見つけた時点で偽を返す
- 計算量の注意: `record.jsonl` の全行を読む。この判定は、来歴の記録も `format.json` も無いフォルダでだけ走るので、1 つのチェックアウトで記録が付くまでの最初の数回に限られる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_mark_state` | 来歴の記録を書けない | ディスクの不足・権限 | `write_origin` の `OSError` | `PlaceError("precondition", …)` にする（今の `_make` と同じ） | 結果 JSON（`precondition`） | 打ち直せば書き直す |
| `_only_loop_records` | 読めない行・読めないファイル | 利用者のファイル・権限 | `json.loads`・`OSError` | 偽を返す（記録を付けない） | 無し（続く保存先の用意が止まる） | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_mark_state` | `legacy_store.moved`、`_ensure_migrated` | `places.py`・`legacy_store.py` を読んだ | `moved` は真偽だけを返すので、移し先を返す `moved_to` を新設して使う |
| `_only_loop_records` | `domains/loop/store.py` の `LoopStore.read`、`contracts/internal.py` の `loop-event` | 2 つを読んだ | 使えない。`core` から `domains` を読まない。必須のキーはスキーマ（ `contracts/schemas/internal/loop-event.schema.json` ）の `required` と同じ 3 つにする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_mark_state` | 作った直後と空で `placed`、`_legacy_dir(cwd)` の下の `state/format.json` のマーカーが今のフォルダを指せば `migrated` | `loops/<名前>/record.jsonl` だけで `placed` | `backup/` だけ・`dbos/` だけ・マーカーが別の場所を指す、で書かない（設計書のテスト設計の決定 1・I1 と 5・I3 の行）。フォルダを作った後、`_mark_state` が開く前に、中身を持つ別のディレクトリへ差し替える（`_make` を差し替える）と、そのフォルダが空でもループの記録だけでもなければ書かない。`loops/<名前>/record.jsonl` を置いた保存先で、`places.prepare` から `durable.session` までの通常の保存先の用意を呼ぶと、`placed` の記録が書かれて止まらない。`ndf-state` を空のディレクトリへのシンボリックリンクにして `ndf progress` の保存先の用意の経路（`progress/command.py` の `prepare_checkout_store`）を呼ぶと、保存先の用意が止まり、リンク先に `ndf-origin.json` が作られない |
| `_only_loop_records` | ループの記録だけで真 | 空の `loops/` で真。`loops/` と通常のファイルの `.format.json.<…>.tmp` だけでも真。`loops/` と来歴の作業ディレクトリだけでも真 | `loops/` の隣に `.ndf-origin.json.<…>.tmp` などの別の名前、`record.jsonl` の隣に別のファイル、壊れた行、リンクで偽 |
