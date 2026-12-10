# 中継: 登録済みアカウントを 1 回のコマンドで改名できるようにする詳細設計（#5253）

元の設計書は [design.md](./design.md) にある。この文書は、設計書の構成要素をファイルと関数の粒度へ下ろす。

## モジュールマップ

この設計では、改名の記録の置き場と、名前に結び付く記録の移し方を、2 つの新しいモジュールに分けて置く。設計書の構成要素の表は、記録の置き場と読み取りを `account_registry.py` に、使用率・指定・外したアカウントの記録の移し方を `accounts.py` に置いていた。そこから変えた理由は、「分け方の理由」に書く。

```text
plugins/ndf/src/ndf/
├── adapters/
│   └── keychain.py                 # 変更: 識別子と値を 1 回で読む read_marked
└── domains/relay/
    ├── rename_records.py           # * 新設: 改名の記録の置き場・読み書き・指紋・検索
    ├── rename_links.py             # * 新設: 名前に結び付く記録（使用率・指定・外したアカウント）の移し方と、起動の読み替え
    ├── account_rename.py           # * 新設: 改名の手順の本体
    ├── accounts.py                 # 変更: use・clear が指定の錠を取る。use が登録簿のパスを書く。指定の登録簿を読む pin_entry
    ├── account_metered.py          # 変更: API キーの結び付きの付け替えと、add_api_key の確定の見直し
    ├── account_files.py            # 変更: 保留の書き戻しの結果に、保留のファイルを片付けた結果（cleanup）を足す
    ├── account_login.py            # 変更: add の拒否、Keychain のコピーと削除、remove の識別子の引き方
    ├── cli_account.py              # 変更: rename のサブコマンド、remove の拒否
    ├── cli.py                      # 変更: モジュールの説明のサブコマンドの一覧だけ
    ├── wrapper.py                  # 変更: 起動先の指定を読み替えて読む
    ├── wrapper_launch.py           # 変更: 同上
    ├── session_env.py              # 変更: 子へ渡す NDF_CLAUDE_ACCOUNT を読み替えて決める
    ├── launch_inputs.py            # 変更: 外したアカウントを読み替えて読む。キャッシュの鍵に改名の記録を足す
    └── account_choice.py           # 変更: 同上
```

依存の向き: `rename_records` は `account_registry` だけに依存する（末端）。`rename_links` は `accounts`・`account_registry`・`rename_records` に依存する。`account_rename` は 6 つのモジュールに依存する（`rename_records`・`rename_links`・`accounts`・`account_registry`・`account_metered`・`account_login`）。`cli_account` が `account_rename` を呼び、`use` の枝で `rename_links` も読む。`account_login`・`account_metered` は `rename_records` だけを読む。起動の側（`wrapper`・`wrapper_launch`・`session_env`・`launch_inputs`・`account_choice`）は `rename_links` を読む。どの依存も一方向で、`account_registry` と `accounts` は新しいモジュールを import しない。そのため循環は無い。

分け方の理由:

- 決定 6（手順を `account_rename.py` に置く）は設計書どおりである
- **改名の記録の置き場と読み取りは、`account_registry.py` ではなく新設の `rename_records.py` に置く。** `account_registry.py` は 1,000 行あり、NDF の検査の規則 `lines`（1,000 行を超えるファイルを落とす）の上限ちょうどである。1 行でも足すと落ちる。もう 1 つの理由は依存の向きである。改名の記録は、`add`（`account_login`）・`add-api-key`（`account_metered`）・`remove`（`cli_account`）・起動の側が読む。これらと `account_rename` の両方から import できる末端のモジュールに置けば、`account_rename` を読む向きの依存が生まれない
- **使用率・指定・外したアカウントの記録の移し方は、`accounts.py` ではなく新設の `rename_links.py` に置く。** `accounts.py` は 966 行で、移し方と読み替え（約 80 行の見込み）を足すと 1,000 行を超える。`rename_links.py` が使うのは、`accounts.py` の公開の関数と新設の `pin_lock`・`pin_entry` だけである。公開の関数は `fetch_path`・`held_path`・`pin_path`・`held`・`pinned` で、記録の形は `accounts.py` が持ち続ける。決定 6 の「名前の持ち方が変わったときに直す場所が 1 つ」は、記録の形を `accounts.py` に残すことで保つ
- **`remove` の拒否は `account_registry.remove_account` ではなく `cli_account._acc_remove` に置き、取得の排他の中で確かめる。** 行数の上限のためである。取得の排他の中で確かめても、締め出す範囲は登録の排他の中と変わらない。改名は、記録を書く・消す間、旧い名前と新しい名前の両方の取得の排他を持ち続ける（決定 1）。`_acc_remove` も、外す名前の取得の排他を持ってから `remove_account` を呼ぶ。そのため、改名と `remove` は同じ名前の取得の排他で順に並ぶ
- **起動の読み替えは、`accounts.chosen`・`accounts.held` の中には置かない。指定と外した記録を読む箇所が、`rename_links` の読み替えの関数を呼ぶ。** コードを読むと、ラッパーが起動先を並べるときに読むのは `accounts.pinned` であり、`accounts.chosen` ではなかった。読む箇所は `wrapper._explicit` と `wrapper_launch` の取得の判断である。外したアカウントも、`launch_inputs.Reader._held_until` と `account_choice.usable` が `accounts.held` を読む。そこで、これらの読み手を `rename_links` の読み替えの関数へ替える。`accounts.chosen`・`accounts.held` 自身は `rename_records` を読まない（`accounts` から新しいモジュールを import しないため）

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/relay/rename_records.py` | 新設 | 改名の記録の置き場・読み書き・登録の指紋・名前での検索を持つ | `account_registry` | モジュール `rename_records`、`RenameRecord`、`RenameRecordError` | `fingerprint`・`check_dirs`・`active`・`involving`・`done`・`write_active`・`finish`・`drop`・`moved_dir`・`new_matches`・`busy_text`（新設） |
| `plugins/ndf/src/ndf/domains/relay/rename_links.py` | 新設 | 名前に結び付く記録を新しい名前へ移す関数と、移動の後に止まった改名の読み替えを持つ | `accounts`・`account_registry`・`rename_records` | モジュール `rename_links` | `copy_fetch`・`drop_fetch`・`move_held`・`retarget_pin`・`live`・`name_through`・`pinned_through`・`chosen_through`・`held_through`・`unhold_through`（新設） |
| `plugins/ndf/src/ndf/domains/relay/account_rename.py` | 新設 | 改名の手順（確かめ・再実行の判定・4 つの処理・取り下げ）を持つ | `rename_records`・`rename_links`・`accounts`・`account_registry`・`account_metered`・`account_login` | モジュール `account_rename`、`Renamed`、`RenameError` | `rename`・`_locks`・`_occupied`・`_judge`・`_source`・`_begin`・`_copy`・`_move`・`_fix_statusline`・`_retarget`・`_clean`・`_withdraw`（新設） |
| `plugins/ndf/src/ndf/domains/relay/accounts.py` | 変更 | 指定の錠を公開し、`use`・`clear` がその錠の中で書く。指定の登録簿を読む | 変更なし | モジュール `accounts` | `pin_lock`・`pin_entry`・`held_entries`（新設）、`use`・`clear`・`pinned`・`held`（変更） |
| `plugins/ndf/src/ndf/domains/relay/account_metered.py` | 変更 | API キーの結び付きを付け替え、`add_api_key` で途中の記録を有料の確認の前に見て、確定でキーの名前・結び付き先・途中の記録を見直す | `rename_records` を足す | モジュール `account_metered` | `retarget_keys`（新設）、`add_api_key`（変更） |
| `plugins/ndf/src/ndf/domains/relay/account_login.py` | 変更 | `add` で改名の途中の名前を拒み、改名の Keychain のコピー・削除と `remove` の識別子の引き方を持つ | `rename_records` を足す | モジュール `account_login` | `read_item_marked`・`put_item_copy`・`drop_item_marked`（新設）、`_admit`・`_own_mark`（変更） |
| `plugins/ndf/src/ndf/domains/relay/account_files.py` | 変更 | 保留の書き戻しの結果に、消すはずの保留を片付けた結果を載せる | 変更なし | モジュール `account_files`、`Applied` | `Applied`（`cleanup` を足す）・`_apply`（消せたことを確かめられないと `unconfirmed`、実体が変わって消さないと `replaced`） |
| `plugins/ndf/src/ndf/adapters/keychain.py` | 変更 | 主キーの項目の識別子と値を 1 回の起動で読む | 変更なし | モジュール `keychain`、`Marked` | `read_marked`・`_run_both`・`_mark_of`（新設） |
| `plugins/ndf/src/ndf/domains/relay/cli_account.py` | 変更 | `rename` の引数を受けて結果 JSON にし、`remove` で改名の途中の名前を拒む | `account_rename`・`rename_records`・`rename_links` を足す | モジュール `cli_account` | `_acc_rename`（新設）、`_acc_remove`・`_account_registry`・`parser`（変更） |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | 変更 | モジュールの説明（docstring）のサブコマンドの一覧に `rename` を足す | 変更なし | モジュール `cli` | 関数の変更なし |
| `plugins/ndf/src/ndf/domains/relay/wrapper.py` | 変更 | 起動先の並びに使う指定を読み替えて読み、知らせを画面に出す | `rename_links` を足す | `Wrapper` | `_explicit`（変更） |
| `plugins/ndf/src/ndf/domains/relay/wrapper_launch.py` | 変更 | 取得の判断に使う環境変数 `NDF_CLAUDE_ACCOUNT` と指定の両方を読み替えて読む | `rename_links` を足す | 起動の判断のクラス | `_initial`（変更。引数と返りは変えない） |
| `plugins/ndf/src/ndf/domains/relay/session_env.py` | 変更 | 子へ渡す `NDF_CLAUDE_ACCOUNT` を読み替えた名前にする | `rename_links` を足す | モジュール `session_env` | `_set_values`（呼ぶ関数の差し替えだけ） |
| `plugins/ndf/src/ndf/domains/relay/launch_inputs.py` | 変更 | 改名の記録を 1 回の判断で 1 回だけ読んで読み手へ渡し、外したアカウントを読み替えて読む | `rename_links`・`rename_records` を足す | `Reader`・`Inputs` | `renames`（新設）、`read`・`_held_until`（変更） |
| `plugins/ndf/src/ndf/domains/relay/account_choice.py` | 変更 | 外したアカウントを読み替えて読む | `rename_links` を足す | モジュール `account_choice` | `usable`（呼ぶ関数の差し替えだけ） |

### 設計書の構成要素から変えたこと

設計書の構成要素の表にある `account_registry.py`（変更）と `account_register.py`（変更）は、この詳細設計では変えない。

| 設計書で変えるとしたファイル | 下ろした先 |
| --- | --- |
| `account_registry.py` | `rename_records.py` と `cli_account.py` |
| `account_register.py`（`add` の拒否） | 登録の排他の中の確かめを持つ `account_login._admit` |
| （設計書の構成要素の表に無い） | `account_files.py` を変える。保留の書き戻しの結果（`Applied`）に、保留のファイルを片付けた結果（`cleanup`）を足す（「保留が残ったときの案内」） |

`_admit` は、`add` のログインの前（`add` の `code` が無い枝）と認可コードを渡した後の確定の前の両方で、登録の排他の中で呼ばれる。

### 一覧の取得の後に `load` が None を返したときの呼び手

設計書の外部の調査 STD1 が求めた「一覧の取得（`names`）の後の `load` が None を返したときの呼び手の扱い」は、次のとおり確かめた。止まる呼び手は無いので、読み直しは足さない。

| 呼び手 | `load` が None のときの扱い |
| --- | --- |
| `account_registry._oauth_rows`（`list`） | その名前を飛ばす |
| `account_choice.loaded`（起動先の候補） | その名前を飛ばす |
| `account_login.owner_of`（`add` の本人の確かめ） | その名前を飛ばす |
| `account_metered.add_api_key` | `names` の結果に含まれるかだけを見る（`load` を呼ばない） |
| `entry/legacy.py` | ディレクトリのパスだけを使う（`load` を呼ばない） |

## 改名の記録（`rename_records.py`）

満たす決定: 決定 2・決定 4（識別子の記録）、受け入れ条件 16・19・20・21、不変条件 I3

分け方の理由: 記録の読み書きを、手順（`account_rename`）と、記録を読むだけの側（`add`・`add-api-key`・`remove`・起動）で共有するため、末端のモジュールにまとめた。読むだけの側に手順のモジュールを import させない（モジュールマップの「分け方の理由」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `RenameRecord` | `rename_records.py` | 新設 | `NamedTuple(old: str, new: str, store: str, state_dir: str, generation: str, new_generation: str, old_mark: Optional[str], new_mark: str, fingerprint: str, keys: dict[str, str], moved: tuple[str, ...], moving: bool, login_needed: bool)` | 設計書の「改名の記録は、次の値を持つ」の表の値を持つ |
| `fingerprint` | `rename_records.py` | 新設 | `fingerprint(account: Mapping[str, Any]) -> str` | `account.json` の `registered_at`・`email`・`generation`（無ければ無いこと）から SHA-256 の 16 進を作る |
| `check_dirs` | `rename_records.py` | 新設 | `check_dirs(store: Path, old: str, new: str) -> None` | 確かめ 1 のディレクトリ（`.renaming/`・`active/`・`done/`・`.usage-fetch/`・`.usage-fetch/<旧>/`・`.usage-fetch/<新>/`）が、有ればシンボリックリンクでない実際のディレクトリかを見る |
| `active` | `rename_records.py` | 新設 | `active(store: Path) -> list[RenameRecord]` | `.renaming/active/` を 1 回だけ一覧し、終えていない記録をすべて読む。置き場が無ければ空 |
| `involving` | `rename_records.py` | 新設 | `involving(records: Sequence[RenameRecord], *names: str) -> Optional[RenameRecord]` | `old` か `new` が `names` のどれかと同じ記録を返す（I3 があるので多くて 1 件） |
| `done` | `rename_records.py` | 新設 | `done(store: Path, new: str) -> Optional[RenameRecord]` | `.renaming/done/<new>.json` を読む |
| `write_active` | `rename_records.py` | 新設 | `write_active(store: Path, rec: RenameRecord) -> None` | 記録を `.renaming/active/<new>.json` へ 0600 で書く（置き換え）。`active/` が無ければ 0700 で作る。作った直後に別の改名の `finish` が空の `active/` を消して書けなかったときは、作り直して 1 回だけ書き直す |
| `finish` | `rename_records.py` | 新設 | `finish(store: Path, rec: RenameRecord) -> None` | 記録を `active/` から `done/` へ 1 回の `os.replace` で移す（同じ名前の完了の記録は置き換わる）。移した後、`active/` が空なら `os.rmdir` で消す。ほかの記録が残っていて消せなければ（`OSError`）、そのままにする。起動の側が、記録の無い登録簿で `active/` を開けずに一覧を省けるようにするためである |
| `drop` | `rename_records.py` | 新設 | `drop(store: Path, rec: RenameRecord, place: str) -> bool` | `active` か `done` の記録を消す（取り下げ・「もう無い」・`remove`・次の改名の完了）。消す直前に同じファイルを読み直し、`old`・`new`・`fingerprint`・`new_mark` が `rec` と同じときだけ消して真を返す。違えば消さずに偽。`active` の記録を消した後は、`finish` と同じく空の `active/` を消す |
| `moved_dir` | `rename_records.py` | 新設 | `moved_dir(store: Path, rec: RenameRecord, new_ok: Optional[bool] = None) -> bool` | 設計書の「移動を済ませたかの判定」の表で、この改名が設定ディレクトリの移動を済ませたか（移動の履歴）を返す。記録の `moved` に `config_dir` があれば真。無くて `moving` が真なら、新しい名前のディレクトリの指紋が一致し、旧い名前が無いか不一致のときに真（このときだけディレクトリを読む）。呼び手が `new_matches` の結果を `new_ok` に渡したときは、新しい名前の `account.json` を読み直さずにその値を使う。新しい名前のディレクトリが今も改名した登録かは、この関数では決めず、`new_matches` で別に確かめる。再実行の判定（`account_rename._judge`）と起動の側の読み替え（`rename_links`）は、履歴をこの関数だけで決め、今の登録の照合（`new_matches`）と組み合わせる |
| `new_matches` | `rename_records.py` | 新設 | `new_matches(store: Path, rec: RenameRecord) -> bool` | 新しい名前のディレクトリが今あり、その `account.json` の指紋が記録と同じかを返す（今の登録の照合） |
| `busy_text` | `rename_records.py` | 新設 | `busy_text(rec: RenameRecord) -> str` | 「改名が途中で止まっている。`ndf relay account rename <旧> <新>` を実行し直して終えてから…」の案内の文を作る |

- `write_active`・`finish`・`drop(place="active")`
  - 事前条件: 呼ぶ側が、`rec.old` と `rec.new` の取得の排他と登録の排他を持つ
- `drop(place="done")`
  - 事前条件: 呼ぶ側が、`rec.new`（ファイル名の名前）の取得の排他と登録の排他を持つ。`rec.old` の排他は要らない（設計書の「完了の記録は、新しい名前ごとに 1 つまで残る」の段落。完了の記録を書くのは、その名前の排他を持つ `finish` だけである）
  - 呼び手: `remove` が登録を外し終えた後（`cli_account._forget_after` が返す `forget` の中。`remove_account` が外す名前の取得の排他と登録の排他を持って呼ぶ）。次の改名が `finish` を終えた後（`account_rename.rename` の `_locks` の中で、`done(store, <今回の旧い名前>)` の指紋が今回の記録の指紋と同じときだけ）
  - 事後条件: `write_active` の後は `.renaming/active/<new>.json` が `rec` と同じ中身で、権限が 0600 である。`finish` の後は `active/` に無く、`done/` にある
  - 副作用: 登録簿の下のファイル（`account_registry.write` と `os.replace`）。置き場のディレクトリが無ければ 0700 で作る

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `check_dirs` | 置き場がシンボリックリンクかディレクトリでない | 利用者か別の処理が置いた | `os.lstat` の種類 | `RenameRecordError` を送出する | 手順が `refused` で止める | 何も書いていない。置き場を直してから実行し直せる |
| `active`・`done` | 記録が読めない・JSON の object でない・値の形が違う | 壊れたファイル | 読み取りと形の検査 | `RenameRecordError` を送出する | 改名・`add`・`add-api-key`・`remove` は `refused`。起動の側は、記録を無いものとして扱い、名前を読み替えずに起動を続ける（「起動の側の読み替え」） | 壊れた記録の場所と、下の「壊れた記録からの復旧」の手順を案内に載せる |
| `active`・`done` | 記録がシンボリックリンクか通常のファイルでない | 同上 | `os.open` の `O_NOFOLLOW` と `fstat` | `RenameRecordError` を送出する | 同上 | 同上 |
| `write_active`・`finish`・`drop` | 書けない・移せない | 権限・容量 | `OSError` | 呼び出し元へ送出する | 手順が `unknown` と再実行の案内で止める | 記録が残っていれば、再実行が続きから進む |

`active` を起動の側でも読むので、壊れた記録で起動を止めない扱い（読み替えをしない）にした。止めると、改名と関わりの無いアカウントの起動まで止まるためである。

### 壊れた記録からの復旧

壊れた記録は消さずに保全し、改名した登録を一意に特定できたときだけ資格情報を片付ける。記録には、新旧のどちらが改名した登録か（`fingerprint`）と、旧い Keychain 項目と改名が作った写しを見分ける識別子（`old_mark`・`new_mark`）が入っている。消すと、残った資格情報と写しを片付ける手がかりが失われる。記録は 0600 の一時ファイルからの置き換えで書くので、壊れるのは手で書き換えたときかディスクの故障のときに限られる。

案内の文（`RenameRecordError` を受けた `refused` の文）は、壊れた記録のパスと、今の登録簿と状態の保存先の実際のパスと、次の手順を示す。手順は、どの名前でも `ndf relay account` の操作と子の起動が動いていない間に行う（記録を動かす間に改名や `remove` が走らないため）。

**1. 種類を確かめてから保全する。** 記録のパスを `ls -l`（リンクをたどらない）で見て、種類で分ける。

| 種類 | 保全の仕方 |
| --- | --- |
| 通常のファイル | `cp -p` で権限を保ったまま、`.renaming/` の外の、所有者だけが読めるディレクトリ（0700）へコピーする |
| シンボリックリンク | リンク先を開かず、コピーもしない。`readlink` でリンク先のパスだけを控え、リンクそのものを `mv` で `.renaming/` の外へ移す（`mv` はリンクをたどらない）。リンク先の中身は記録ではないので、以下の手順で読まない |
| ディレクトリ・そのほかの特殊ファイル | 中身を開かず、そのまま `mv` で `.renaming/` の外へ移す |

シンボリックリンクと特殊ファイルは記録として読めないので、復旧の手順 3a の「特定できない」として扱う。

**2. 置き場で分ける。** `.renaming/active/` の記録は終えていない改名の記録、`.renaming/done/` の記録は完了の記録である。ファイル名から新しい名前（`new`）が分かる。

**3. 写しから読み取った値を、使う前に確かめる。** 壊れた記録の値は、手で書き換えられたかディスクの故障で変わったものでありうる。そこで、ファイルの操作や Keychain の操作に使う値は、次の確かめを通ったものだけを使う。通らない値は、読み取れなかったものとして扱う。記録の形が不正で NDF に拒まれた場合も、同じ確かめを通す。

| 値 | 確かめること | 通らないとき |
| --- | --- | --- |
| `old`・`new` | `ndf relay account` が受ける名前の形に合う（パスの区切りや `..` を含まない）。`new` が記録のファイル名と同じ | その値を使う手順をすべて行わない |
| `store` | 案内の文に載った今の登録簿の実際のパスと同じ | この登録簿の登録と照合できないので、手順 4 以降を行わない |
| `old_mark`・`new_mark` | 世代を持つ登録では、どちらの識別子も登録の世代と同じ値になる。そこで、手順 3a で特定した登録の `account.json` の `generation` と同じことを確かめる。世代を持たない登録では、`old_mark` は、前の改名の完了の記録（`.renaming/done/<old>.json`）が読めて、その指紋が特定した登録と同じで、その `new_mark` と同じときだけ通る。世代を持たない登録の `new_mark` は改名のたびに作る乱数で、照らせる記録がほかに無いので、手順 4 の「消す項目の名前に今の登録が無い」の条件を満たすときだけ使う | 削除に使わない。残った Keychain 項目は、利用者が中身を確かめて判断する |
| 新旧の登録 | `<登録簿>/<old>/`・`<登録簿>/<new>/` が、有ればシンボリックリンクでない実際のディレクトリで、その中の `account.json` が通常のファイル（`ls -ld` と `ls -l` で確かめる） | その側の登録を照合に使わない |
| `state_dir` | 案内の文に載った今の状態の保存先の実際のパスと同じ。その下の `relay/` と `relay/accounts/` がシンボリックリンクでない実際のディレクトリで、`pinned.json`・`held.json` が、有ればシンボリックリンクでない通常のファイル（親のディレクトリも含めて `ls -ld` で 1 つずつ確かめる） | その保存先の `pinned.json`・`held.json` を直さない（4a の「直さずに残したとき」）。改名を別のプロジェクトで始めたなら、そのプロジェクトで `ndf relay account rename <旧> <新>` を打てば、その場所の状態の保存先が案内に載る |

確かめを通らない値に依存する更新と資格情報の削除は行わず、記録の保全までで止める。

手順 4a でファイルを書き換える直前には、書き換えるパスを `realpath` で解決する。解決したパスが、上で確かめた登録簿か状態の保存先の下の、想定したパス（`<登録簿>/<new>/account.json`・`<状態の保存先>/relay/accounts/pinned.json`・`held.json`）と同じときだけ書き換える。違えば、途中のディレクトリがリンクで別の場所を指しているので、書き換えずに止める。確かめてから書き換えるまでに、別の処理がディレクトリをリンクへ差し替えることがあるためである。

**3a. 終えていない記録（`active`）を直す。** 保全した写しから、`old`・`new`・`fingerprint`・`old_mark`・`new_mark` を読み取れるか確かめる。

- 全部読み取れて手順 3 の確かめを通り、JSON の形だけが壊れているなら、元の場所で形を直し、同じ `rename <旧> <新>` を実行し直す。再実行が続きから終える。資格情報は手で触らない
- 直せないなら、元の場所の記録を `.renaming/` の外へ移す（ここで `add`・`remove`・`rename` が通るようになる）。続けて、改名した登録が新旧のどちらにあるかを、次の基準で特定する。`old` と `new` の両方を読み取れない場合は特定できない

| 読み取れた値 | 照合の仕方 |
| --- | --- |
| `fingerprint` | 新旧それぞれの `account.json` の `registered_at`・`email`・`generation` から、`rename_records.fingerprint` と同じ計算で指紋を求め、記録と比べる。案内の文に、指紋を求めるコマンドを載せる（コマンドは実装のときに打って確かめてから載せる） |
| `fingerprint` は読めず、`old_mark` か `new_mark` を読めた（世代を持つ登録） | 新旧それぞれの `account.json` の `generation` と比べる（世代を持つ登録は、識別子が世代と同じ値である） |

片方だけが一致したときに限り、その側を改名した登録として扱う。両方が一致する・どちらも一致しない・比べる値を読めないときは、特定できない。特定できなければ、資格情報には触れず、記録の保全までで止める（残った Keychain 項目は、利用者が中身を確かめて判断する）。

**4. 終えていない記録で特定できたときだけ、残った Keychain 項目を片付ける。** 項目は、サービス名と識別子の両方で選ぶ。確かめと削除の間に、利用者や Claude が同じ主キーの項目を作り直しても、作り直された項目を消さないためである（既存の `keychain._marked_args`・`account_login.drop_item_marked` と同じ条件）。

- 有無の確かめ: `security find-generic-password -s <サービス名> -G <識別子>`（終了コード 0 なら、そのサービス名と識別子の項目がある。値を出す `-g`・`-w` は付けない）
- 削除: `security delete-generic-password -s <サービス名> -G <識別子>`（アカウント名 `-a` を付けない。`-a` と `-s` がそろうと `security` は識別子を検索の条件から外し、主キーの項目を消すため）

新旧のサービス名と、Claude が資格情報を読む主キー（サービス名とアカウント名）は、案内の文に載せる。識別子を読めないか、手順 3 の確かめを通らない項目は、どの場合も消さない。

どの場合も、消す項目のサービス名に当たる名前に、今の登録が無いこと（`<登録簿>/<名前>/` が無い）を消す直前に確かめる。そのサービス名を読む登録が無ければ、識別子が別の登録のものに書き換わっていても、生きている登録の資格情報は消えないためである。

| 改名した登録の場所 | 消してよい項目 | 消す前に確かめること | 消さない場合 |
| --- | --- | --- | --- |
| 旧い名前 | 新しい名前のサービス名で、識別子が写しの `new_mark` の項目（改名が作った写し） | 無し | `new_mark` を読めない |
| 新しい名前 | 旧い名前のサービス名で、識別子が写しの `old_mark` の項目 | 新しい名前の主キーで引いた項目（`security find-generic-password -s <新しい名前のサービス名> -a <アカウント名>`。値を出す `-g`・`-w` は付けない）の識別子が、写しの `new_mark` であること（片付け処理と同じ条件。改名の写しが、新しい名前の登録が実際に読む資格情報として残っている） | `new_mark` か `old_mark` を読めない・新しい名前のサービス名に `new_mark` の項目が無い（別の資格情報が新しいサービス名を使っているか、新しい名前の資格情報が無い。旧い項目が残った唯一の資格情報でありうるので保全する） |

**4a. 改名した登録が新しい名前にあれば、付け替えの残りを手で終える。** 記録を移した後は、同じ `rename` を実行し直しても「旧い名前が未登録」で止まり、続きから進めない。移動の後に止まった改名では、次の記録が旧い名前のまま残りうる。どれも、改名した登録が新しい名前にあると復旧の手順 3a で特定できたときだけ行う。特定できなければ行わず、記録の保全までで止める。

この手順では、ファイルを消さず、API キーの登録簿（キーの値を平文で含む `api-keys.json`）を開かず、API キーを登録し直さない。直すのは、記録の写しから読み取れた値で、改名した登録のものと照合できた項目だけである。照合に使う値（`state_dir`・`store`・`generation`・`new_generation`・`new_mark`）を読み取れないか、手順 3 の確かめを通らない項目は、直さずに残す。残したときに起きることは、表の「直さずに残したとき」の列のとおりで、どれも起動を止めない。

手で書き換える間の排他は、手順の前提（どの名前でも `ndf relay account` の操作と子の起動を動かさない）で取る。ファイルの錠を手で取る手段は無いので、確かめてから書き換えるまでの間に、NDF の操作を打たない。書き換える直前に、同じファイルを読み直して、確かめたときと同じ値かを見る。違えば書き換えない。

| 残りうるもの | 確かめ方と照合 | 終え方 | 直さずに残したとき |
| --- | --- | --- | --- |
| `account.json` の `name` | `<登録簿>/<新>/account.json` の `name` | 旧い名前なら新しい名前へ書き換える（権限 0600 を保つ） | 一覧の表示が旧い名前になる。名前は表示用の項目で、起動は動く |
| ステータスラインの記録 | `<登録簿>/<新>/.ndf-statusline-auth.json` | 何もしない。更新時刻から 60 秒を過ぎると、ステータスラインが新しいパスの値で取り直す | — |
| `use` の指定 | 記録の `state_dir` の `relay/accounts/pinned.json` を開き、`account` と `store` を読む（`ndf relay account show` は環境変数 `NDF_CLAUDE_ACCOUNT` を先に返すので、保存済みの指定の確かめには使わない）。あわせて、旧い名前に今の登録が無いこと（`<登録簿>/<旧>/` が無い）を確かめる | 次の 3 つをすべて満たすときだけ、`pinned.json` の `account` の値だけを新しい名前へ書き換える（権限を保つ。`store` は変えない）。`account` が旧い名前である。`store` が記録の `store` と同じか、無い。旧い名前に今の登録が無い。`ndf relay account use <新>` は使わない（`use` は新しい名前の外した間も解くので、認証の失敗で外していた状態が消えるため）。旧い名前に今の登録があれば、指定がその登録を指すのか改名前の登録を指すのか区別できないので、変えない | その場所の指定が効かない。決定 5 の別の場所に残った指定と同じ扱い |
| 一時的に外したアカウントの記録 | 記録の `state_dir` の `relay/accounts/held.json` の、旧い名前の下の `generation` の項目（`until` は終わりの時刻） | 項目があり、旧い名前に今の登録が無いか、今の登録の世代が `generation` と違うときだけ、その項目を新しい名前の下の `new_generation` の項目へ移す。新しい名前の下に同じ世代の項目があれば、`until` の遅い方を残す（付け替え処理と同じ規則）。移す間は、どの名前でも `ndf relay account` の操作と子の起動を動かさない | 外していた間が新しい名前に効かず、認証に失敗するアカウントが起動先に選ばれうる。選ばれた後は、既存の認証の失敗の扱いで外し直される（設計書の旧い版のラッパーと同じ） |
| API キーの結び付き | 確かめない（登録簿を開かない） | 何もしない。手で直す手段は用意しない（結び付きだけを付け替えるコマンドが無く、`add-api-key` で登録し直すと有料のキーの確認が走り、月額の設定と行の世代が作り直されるため） | 一覧の結び付き先が旧い名前のままになる。API キーへの切り替えは結び付きを読まないので動く。旧い名前を別の登録に使い直すと、その登録へ API キーを足す `add-api-key` は、残った結び付きを「1 アカウントに 1 本」の既存の結び付きとみなして拒む。足すには、残ったキーを `ndf relay account remove <キーの名前>` で外す（キーの値が登録簿から消え、取り消せない。値を手元に持つときだけ外す） |
| 世代を持たない登録の Keychain の識別子 | 記録の写しの `new_mark` | 控えておく。これは新しい名前（以下、今回の改名先）の項目の識別子で、復旧の手順 5 の完了の記録の `new_mark` と同じ役目を持つ。後で使う場面は下の 2 つに分かれる | 今回の改名先の項目の持ち主を確かめられず、`remove` の後も残る |
| 旧い名前の使用率の記録 | `<登録簿>/.usage-fetch/<旧>/` | 何もしない（消さない） | 旧い名前を同じ世代で使い直したときだけ、その使用率が参考に使われる。起動先の選択は取り直しで正される |

控えた `new_mark` は、次の 2 つの場面で使う。どちらも、復旧の手順 4 と同じく、サービス名と識別子で選んで消す（`security delete-generic-password -s <サービス名> -G <new_mark>`）。

| 場面 | 消してよい条件 | 消す項目 |
| --- | --- | --- |
| 今回の改名先を `remove` した後 | `remove` が終わり、`Purged.left`（識別子で選べない項目を残した）の警告が出て、今回の改名先に今の登録が無いとき | 今回の改名先のサービス名で、識別子が控えた `new_mark` の項目 |
| 今回の改名先を、さらに別の名前（次の改名先）へ改名した後 | 次の改名が `ok` で終わり、次の改名先の登録が、次の改名が作った資格情報を実際に読んでいると確かめられたとき。確かめは次の 4 つで、すべてを満たすときだけ消す。どれかを満たさなければ消さない。次の改名先の項目が改名の後に別の資格情報へ置き換わっていると、今回の改名先の項目が、その登録に残った唯一の資格情報でありうるためである。(1) 次の改名の完了の記録（`.renaming/done/<次の改名先>.json`）を読み、`old` が今回の改名先、`new` が次の改名先で、`new_mark` を読み取れる。(2) 次の改名先の `account.json` から手順 3a と同じ計算で求めた指紋が、その完了の記録の指紋と同じ。(3) 次の改名先の主キーで引いた項目（`security find-generic-password -s <次の改名先のサービス名> -a <アカウント名>`）の識別子が、その完了の記録の `new_mark` である。(4) 今回の改名先に今の登録が無い | 今回の改名先のサービス名で、識別子が控えた `new_mark` の項目（次の改名のコピー元。次の改名は `old_mark` 無しとして残し、警告する） |

改名した登録が旧い名前にあれば（移動の前に止まった）、旧い名前の登録はそのまま使える。復旧の手順 4 で写しを片付けた後、同じ `rename <旧> <新>` を実行し直せば、初めからやり直せる。

**5. 完了の記録（`done`）は識別子を引き継ぐ。** 完了の記録は、世代を持たない登録の `remove` と次の改名が、今の Keychain 項目を識別するのに使う（`new_mark`）。世代を持つ登録では識別子が世代と同じなので、完了の記録が無くても困らない。

- JSON の形だけが壊れていて、`old`・`new` が手順 3 の確かめを通るなら、元の場所で形を直す
- 直せず、写しから `new_mark` を読めたなら、元の場所の記録を `.renaming/` の外へ移し、写しの `new_mark` を控えておく。後で登録を `remove` すると、NDF は項目を識別できずに残す（既存の `Purged.left` の警告）。そのときは、その名前に今の登録が無いことを確かめてから、復旧の手順 4 と同じく、サービス名と控えた `new_mark` で選んで消す（`security delete-generic-password -s <サービス名> -G <new_mark>`）
- `new_mark` も読めないなら、元の場所の記録を `.renaming/` の外へ移す。識別子を引き継げないので、`remove` の後に残った項目は持ち主を確かめられず、NDF も利用者も消さない。残したくなければ、`ndf relay account add <名前>` でログインし直す（登録し直すと、項目に新しい世代の識別子が付き、以後は NDF が消せる）

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `RENAMING_DIR` | 定数 | `rename_records.py` | `".renaming"` |
| `ACTIVE`・`DONE` | 定数 | `rename_records.py` | `"active"`・`"done"` |
| `MOVED_KINDS` | 定数 | `rename_records.py` | `("usage_fetch", "keychain", "config_dir", "statusline", "api_keys", "pin", "held")`。結果 JSON の `moved` に入る種類の名前 |

`MOVED_KINDS` の順は処理の順で、`moved` は済んだものをこの順に並べる。結果 JSON のスキーマ（`relay.result.schema.json`）の `moved` の列挙はこの定数と同じ値にする。置き場の 2 つのパスは、保存先の表（`ndf-files.json`）に `relay-renaming-active`・`relay-renaming-done` の行として載せる。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `write_active` | `account_registry.write`（0600 の一時ファイルから置き換え） | `grep -n "def write" account_registry.py` | 使う |
| `check_dirs` | `account_files._real_dir` | `grep -n "_real_dir" account_files.py` | 使わない。非公開の関数で、`account_files.py` は 993 行あり公開にする変更も避ける。`os.lstat` と `stat.S_ISDIR` の 3 行で書く |
| `fingerprint` | `account_register.commit_identity` | `grep -n "def commit_identity" account_register.py` | 使えない。本人（メールと組織）を返すだけで、登録の時刻と世代を含まない |
| `active`・`done` | `accounts._read_json` | `grep -n "def _read_json" accounts.py` | 使えない。壊れたファイルを空として読むので、記録の壊れを見分けられない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `fingerprint` | 同じ `account.json` から同じ値 | `generation` が無い登録と、`generation` が空文字の登録で値が違う。`name` だけが違えば同じ値 | — |
| `check_dirs` | 置き場が無い・実際のディレクトリなら通る | `.usage-fetch/<新>/` だけが無い | シンボリックリンクと通常のファイルで送出 |
| `active` | 2 件の記録を読む | 置き場が無ければ空 | 壊れた JSON・シンボリックリンクの記録で送出 |
| `involving` | 旧い名前・新しい名前のどちらで引いても見つかる | 名前を共有しない記録は返さない | — |
| `write_active`・`finish`・`drop` | 書いた記録を `active` が返し、`finish` の後は `done` が返す。最初の改名を終えた後、`active/` が残らない | 同じ名前の完了の記録を置き換える。`drop` は、ファイルの中身が渡した記録と違えば消さずに偽 | 書けないディレクトリで `OSError` |
| `new_matches` | 新しい名前の `account.json` の指紋が記録と同じなら真 | 新しい名前のディレクトリが無い・シンボリックリンク・別の登録で偽 | — |
| `moved_dir` | `moved` に `config_dir` があれば、新しい名前のディレクトリが無くても真（履歴だけを返す）。`new_ok` を渡すと、新しい名前の `account.json` を開かない（読み取りを数える） | `moving` が真で `moved` に `config_dir` が無いとき、新しい名前の指紋が一致し旧い名前が無ければ真、旧い名前が一致して残れば偽 | `moving` が偽なら偽 |

## 改名の手順（`account_rename.py`）

満たす決定: 決定 1・決定 2・決定 3・決定 5・決定 7、受け入れ条件 1〜16・20、不変条件 I1〜I6

分け方の理由: 設計書の「処理の流れ」の 4 つの処理と、再実行の判定・取り下げを、それぞれ 1 つの関数にした。関数を処理ごとに分けたのは、どの処理の後でも記録の `moved` を書いてから次へ進む形にし、テストで各処理の直後に失敗を入れられるようにするためである。各処理は「済んでいれば何もしない」書き方にする（決定 2）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `rename` | `account_rename.py` | 新設 | `rename(store: Path, state_dir: Path, old: str, new: str, environ: Mapping[str, str]) -> Renamed` | 名前の形の検査、同じ名前の判定、排他、確かめ、再実行の判定、4 つの処理を順に行う入口 |
| `Renamed` | `account_rename.py` | 新設 | `NamedTuple(old: str, new: str, moved: tuple[str, ...], warnings: tuple[str, ...])` | 結果 JSON の `items` と `warnings` の元 |
| `RenameError` | `account_rename.py` | 新設 | `RenameError(kind: str, text: str)`（`Exception`） | 原因の種類（`refused`・`unknown`）と案内の文を持つ |
| `_locks` | `account_rename.py` | 新設 | `_locks(store: Path, old: str, new: str) -> ContextManager[None]` | 取得の排他を 2 つ、次に登録の排他を 2 つ、どちらも名前の辞書順で取る |
| `_occupied` | `account_rename.py` | 新設 | `_occupied(store: Path, new: str) -> Optional[str]` | I1 の定義で新しい名前が空いていなければ、その理由の文を返す |
| `_judge` | `account_rename.py` | 新設 | `_judge(store: Path, old: str, new: str, rec: Optional[RenameRecord], environ: Mapping[str, str]) -> Step` | 再実行の判定の表で、次に何をするかを決める。コピー元（旧い名前）の Keychain 項目は読まない（新しい名前の主キーの項目の識別子は、`WITHDRAW` の判定のために読む） |
| `_source` | `account_rename.py` | 新設 | `_source(store: Path, old: str, step: Step, rec: Optional[RenameRecord], environ: Mapping[str, str]) -> Step` | 保留を当てた後に、コピー元の Keychain 項目の識別子と値を 1 回の起動で読み、`Step.source` に入れる。照合する識別子（期待する `old_mark`）は、`RESUME` では記録の `old_mark`、`FRESH` では `_begin` と同じ関数 `_old_mark` で求めた値である。結果は下の「コピー元の確かめ」の表のとおり |
| `_old_mark` | `account_rename.py` | 新設 | `_old_mark(store: Path, old: str, account: Mapping[str, Any]) -> Optional[str]` | 設計書の決定 4 の表の `old_mark` を求める。世代が識別子の形ならその値。世代を持たない登録は、`done(store, old)` の指紋が今の登録と同じならその `new_mark`。どちらでもなければ None。`_source`（`FRESH`）と `_begin` の両方がこの関数を使う |
| `_begin` | `account_rename.py` | 新設 | `_begin(store: Path, state_dir: Path, old: str, new: str) -> RenameRecord` | 通常の改名で、記録の値を決めて `.renaming/active/` へ書く |
| `_copy` | `account_rename.py` | 新設 | `_copy(store: Path, rec: RenameRecord, environ: Mapping[str, str]) -> RenameRecord` | コピー処理（使用率の記録・Keychain） |
| `_move` | `account_rename.py` | 新設 | `_move(store: Path, rec: RenameRecord) -> RenameRecord` | 移動処理（記録の `moving` を真にして書く・設定ディレクトリの rename・`moved` へ `config_dir` を足す・`account.json` の `name`・ステータスラインの記録） |
| `_fix_statusline` | `account_rename.py` | 新設 | `_fix_statusline(config_dir: Path, old_path: str, new_path: str) -> None` | 決定 7 の表で `.ndf-statusline-auth.json` を直すか消す |
| `_retarget` | `account_rename.py` | 新設 | `_retarget(store: Path, rec: RenameRecord) -> tuple[RenameRecord, list[str]]` | 付け替え処理（API キー・`use` の指定・外したアカウントの記録） |
| `_clean` | `account_rename.py` | 新設 | `_clean(store: Path, rec: RenameRecord, environ: Mapping[str, str]) -> tuple[RenameRecord, list[str]]` | 片付け処理（旧い使用率の記録・旧い Keychain 項目・空の使用の届けのディレクトリ） |
| `_withdraw` | `account_rename.py` | 新設 | `_withdraw(store: Path, rec: RenameRecord, environ: Mapping[str, str], after_move: bool) -> None` | 取り下げと「もう無い」の片付けを行い、記録を消す |

`Step` は `_judge` の返りで、`account_rename.py` の中だけの値（下の「内部のデータと定数」）である。

- `rename`
  - 事前条件: 無し（名前の形の検査も行う）
  - 事後条件: `ok` で返ったとき、登録簿に旧い名前の登録は無く、新しい名前の登録が改名前の登録と同じ指紋を持つ。`.renaming/done/<new>.json` があり、`.renaming/active/<new>.json` は無い
  - 副作用: 登録簿の下のファイルとディレクトリ、記録の `state_dir` の指定と外したアカウントの記録、macOS では `security` の起動
- `_move`
  - 事前条件: 記録の `moved` に `config_dir` が無く、新しい名前が I1 の意味で空いている
  - 事後条件: `<store>/<new>/account.json` の `name` が `new` で、ほかの項目は改名前と同じ。`<store>/<old>` は無い
  - 副作用: `os.rename` を 1 回。`account.json` とステータスラインの記録の置き換え

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `rename` | 名前の形が違う | 入力の誤り | `account_registry.check_name`（同じ名前の判定より前） | `AccountError` を送出する | `invalid`、終了コード 1 | 何も書いていない |
| `_locks` | 排他を待ちきれない | ほかの登録・削除・使用率の取得 | `fetch_lock` の偽・`AccountLockTimeout` | 送出する | `store_in_use` | 何も書いていない。実行し直せる |
| `_judge` | 使用中 | 旧い名前で子が動いている | `account_registry.any_live_lease`（使用の届けを消さない） | `RenameError("refused")` | `refused`。「子を終えてから同じ `rename` を実行し直す」 | 何も書いていない。再実行のときは、前回の改名の記録をそのまま残す |
| `_judge` | 削除の途中 | `.removing/<旧>/` が残る | `account_registry.removing` | `RenameError("refused")` | `refused`。`remove <旧>` を先に終える案内 | 何も書いていない |
| `_begin` | 新しい名前が API キーの名前と重なる | 確かめの後に `add-api-key` が結び付けた | API キーの登録簿の排他の中の `account_registry.key_names` | `RenameError("refused")` | `refused` | 記録を書く前に止まる |
| `rename`（`rename` の流れの手順 7） | 保留を当てられない | 保留か資格情報を確かめられない・認証ファイルへ書けない・保留が旧版で当ててよいか分からない | `account_dir.settle_pending` の返り値によらず、呼んだ後も `.ndf-oauth-pending.json` が残る | `RenameError("refused")` | `refused`。案内は、保留が残った理由で分ける（下の「保留が残ったときの案内」の表）。結果・ログ・例外には理由の符号と保留のファイルのパスだけを載せる | `FRESH` は記録を書いていない。`RESUME` は、旧い名前でログインし直す必要があるときだけ取り下げてから止まり、ほかは記録を残す（下の「保留が残ったときの案内」） |
| `_copy` | Keychain の読み書きの失敗 | ロック・時間切れ・拒否 | `keychain.Marked.kind`・`Result.kind` | `RenameError("unknown")` | `unknown`。同じ `rename` の再実行の案内 | 記録を残す。再実行がコピー処理から進む |
| `_move` | rename が失敗する | 移し先ができた・権限 | `OSError` | 送出する | `unknown`。再実行の案内 | `moving` は真、`moved` に `config_dir` は無いまま。旧い名前が一致して残るので、再実行で `_judge` が `RESUME` と判定する |
| `_move` | rename の後、`moved` へ `config_dir` を書けない | 権限・容量 | `OSError` | 送出する | 同上 | `moving` は真。`rename_records.moved_dir` が新しい名前の指紋の一致から移動済みと判定するので、再実行は `AFTER_MOVE` へ進み、起動の側も読み替える。その後に旧い中継で新しい名前を外されても、`moving` が真なので `GONE_AFTER` になり、旧い側の残りも片付く |
| `_move` | rename の後、`account.json` を書けない | 権限・容量 | `OSError` | 送出する | 同上 | `moved` に `config_dir` を足してから `name` を書くので、再実行が `AFTER_MOVE` から `name` を書き直す |
| `_fix_statusline` | 書けない・消せない | 権限 | `OSError` | 送出する | 同上 | 再実行で直す |
| `_retarget` | 新しい名前へ結び付くキーが 2 本以上になる | 失敗の間に旧い中継が別のキーを結び付けた | `account_metered.retarget_keys` | `RenameError("refused")` | `refused`。案内は設計書の処理ごとの移し先の表の API キーの行のとおりで、衝突した 2 本のキーの名前と、`remove <キーの名前>` で外すとキーの値が消えて取り消せないことを書き、値を手元に持つほうを外すよう求める | 登録簿は変えない。記録を残す。どちらを外すかは利用者が決める |
| `_retarget` | 錠を取れない | `use`・`clear`・外したアカウントの書き込みが長く続く | `TimeoutError` | 送出する | `unknown`。再実行の案内 | 記録を残す |
| `_clean` | 新しい Keychain 項目を確かめる読み取りが失敗 | ロック・時間切れ | `read_item_marked` の `failed` | `RenameError("unknown")` | `unknown`。再実行の案内 | 旧い項目を消さない。記録を残す |
| `_clean` | 新しい項目の識別子が `new_mark` と違う（移動の後に Claude が書き直した）、`old_mark` が無い、識別子の外れた旧い項目が残る | 決定 4 の表 | 同上 | 旧い項目を消さずに警告を足して続ける | `ok` と警告 | 記録は完了にする |
| `_clean` | 新しい項目が無い | 移動の後に項目が消えた | `read_item_marked` の `missing` | `old_mark` があるときだけ、旧い項目を `read_item_marked` で読み、識別子が `old_mark` と同じなら `put_item_copy(new_mark)` で戻し、続けて旧い項目の削除へ進む。`old_mark` が無い登録は、旧い主キーの項目の持ち主を確かめられない（移動の後は旧い名前を別の登録が使い直せる）ので戻さず、下の行の扱いにする | 戻せたら `ok` | 読み取りの失敗・`duplicate` は記録を残して `unknown`。再実行で同じ確かめからやり直す |
| `_clean` | 新しい項目が無く、所有を確かめられる旧い項目も無い（`old_mark` が無い登録を含む） | 利用者が項目を消した・旧い項目の持ち主を確かめられない | 同上 | 記録に `login_needed` を真にして完了にする | `refused`。`ndf relay account add <新>` でログインし直す案内。再実行も同じ結果 | 記録は完了にする（`add <新>` を拒まないため） |
| `_withdraw` | 片付けの途中で失敗 | 削除・`security` の失敗 | `OSError`・`Result.kind` | 送出する | `unknown`。再実行の案内 | 記録を残す。実行し直すと、再実行の判定で同じ扱い（取り下げか「もう無い」）になり、残りを片付ける |

#### 保留が残ったときの案内

`rename` の流れの手順 7（保留の解消）で保留が残ったときは、残った理由の符号と保留のファイルのパスを示し、理由ごとに既存の仕組みで進める操作を案内する。改名を拒むかどうかは、返り値ではなく、呼んだ後に保留のファイルが残っているかで決める。返り値が `written` や `none` でも、ファイルが残ることがあるためである。

**理由の符号の取り出し方。** 結果・ログ・例外に載せるのは、次の手順で取り出した文字列の符号と、保留のファイルのパスだけである。`settle_pending` の返り値をそのまま載せない。`Settled.applied` の `auth` と `pending` は資格情報と保留のトークンを含み、`Settled.local` も表示に要らないためである。

- `settle_pending` が文字列を返したときは、その文字列（`kept`・`stuck`・`not_account_local`）を符号にする。`rename` の流れの手順 7 は、`settle_pending` に引数 `gate`（保留の書き戻しを始めてよいかを決める `WriteGate`。一覧の取得が渡す）を渡さないので、`held_pending` は返らない
- `Settled` を返したときは、`applied.result`（`written`・`none`・`untrusted`・`unwritable`）と、次に足す `applied.cleanup` を符号に使う。`applied.auth` は、下の 2 つの判定（`untrusted` の分け方とログインの切れ）にだけ使い、表示しない

**片付けの結果を見分けるために、`account_files.Applied` に `cleanup: str = ""` を足す。** 既存の `account_files._apply` は、当て終えた保留（`written`）と不要と判定した保留（`none`）を消すとき、消す前の `stat` と `unlink` の失敗を握りつぶし、保留の実体が変わっていれば黙って消さずに残す。そのため、これまでの返り値では、消せたか分からない保留と、旧版で当ててよいか分からないために残した保留（`_pending_action` の `hold`。消さない）を区別できなかった。この設計では、`_apply` が `cleanup` に次の値を入れる。

| `cleanup` | 意味 | 改名の扱い |
| --- | --- | --- |
| `""` | 消す処理をしなかった（`hold` か、ほかの理由で保留を残した）か、消せた（`stat` が `FileNotFoundError` の場合を含む） | ファイルが残っていれば、`result` で表の行を選ぶ |
| `unconfirmed` | 消す前の `stat` か `unlink` が `OSError`（`FileNotFoundError` を除く）で失敗し、消せたことを確かめられない | 表の「片付けを確かめられない」の行 |
| `replaced` | 判定した後に保留の実体が変わったので、消さなかった。別の処理が新しい保留を書いた | `settle_pending` をもう 1 回だけ呼び、その結果で判定し直す。2 回目も `replaced` なら `kept` として扱う |

`account_files.py` は今 993 行で、検査の規則 `lines` の上限（1,000 行を超えると落ちる）に収まるよう、足すのは 7 行以内にする。

**`untrusted` は、保留を開けたかで 2 つに分ける。** `account_files` の既存の `_judge` は、保存先の検査（`_open_pending` の `_pending_safe`。所有者・モード・拡張 ACL・所有権を無視するボリュームを、設定ディレクトリと保留のファイルの両方に掛ける）で止めたときと、中身を文字列に変換できないときは、資格情報を読まずに `untrusted` を返す（`applied.auth` が None）。保留を開けて、中身が NDF の書いたものと確かめられない（`seal` が合わない）ときは、読んだ資格情報を付けて返す（`applied.auth` が None でない）。前者は所有者とアクセス権を直せば解消しうるが、ログイン情報が変わっても解消しない。後者はログイン情報が変わると解消する。

**ログインが切れているかは、`applied.auth` があるときだけ `account_dir.login_ended(applied.auth, <今>)` で判定する。** 読んだ資格情報が無いとき（`applied.auth` が None）は、切れていないとして扱う。

**記録が残る再実行（`RESUME`）で取り下げるのは、旧い名前でログインし直す必要があるときだけである。** 案内する `ndf relay account add <旧>` を、記録が残る間は `account_login._admit` が改名の途中の名前として拒むためである。取り下げは `_withdraw(after_move=False)` で行い、コピー元の確かめで止まったときと同じ範囲を片付ける（「コピー元の確かめ」の表）。片付けるのは、この改名が作った新しい名前の Keychain 項目（記録の `new_mark` を持つもの）と、新しい名前の使用率の記録（`new_generation` のファイル）である。旧い名前の登録・旧い Keychain 項目・保留のファイルには触れない。取り下げた後は、記録の無い最初の改名（`FRESH`）と同じ案内を出す。ほかの理由では記録を残す。設定ディレクトリを直すかログイン情報が変わった後に同じ引数で実行し直せば、記録から再開し、作成済みのコピーは、既存の再実行と同じく、宛先の前回のコピーとして旧い項目の最新の値で書き直す（決定 4）。

| 理由 | 取り下げるか（`RESUME`） |
| --- | --- |
| `stuck` | 取り下げる（`add <旧>` が必要） |
| `unwritable`・`none` で `cleanup` が `""`（旧版の保留）・保留を開けた `untrusted` で、ログインが切れている | 取り下げる（`add <旧>` が必要） |
| 上と同じ理由で、ログインが切れていない | 残す（ログイン情報が変われば再開できる） |
| `kept`・片付けを確かめられない・保留を開けない `untrusted`・`not_account_local` | 残す（待つか、設定ディレクトリを直せば再開できる） |

案内には、保留を当てる手段としての `ndf relay account list` の実行も Claude Code の起動も載せない（例外は、保留を開けない `untrusted` の案内の最後の文で、`add <旧>` でログインし直せる時期、つまり旧い名前に再登録が必要と出たかを確かめる手段として `list` を挙げる）。一覧の取得は改名と同じ `settle_pending` を呼ぶだけで、改名を実行し直すのと結果が変わらない。通常の `claude` の起動は、ラッパーが選んだアカウントで起動するので、旧い名前のアカウントの保留を当てるとは限らない。利用者に保留のファイルを手で移させる手順も案内しない。資格情報を含むファイルを NDF の外で扱わせることになるためである。

案内の文は次の表のとおりである。「<パス>」には保留のファイルのパスを入れる。

| 理由 | 既存のコードで返る場合 | 案内の文 |
| --- | --- | --- |
| `kept` | 排他を取れない、保留を一時的に読めない、macOS で Keychain がロックされている・応答しない、確かめた後に認証ファイルが置き換わった、排他のファイルを作れない、認証ファイルへの書き込みに失敗した（権限・容量）。返り値ではこれらを区別できない | 「ログイン情報の更新を、今は認証ファイルへ反映できませんでした（理由: kept。保留のファイル: <パス>）。原因は、ほかの処理が更新している途中か、書き込みの失敗です。しばらく待ってから、同じ引数で `ndf relay account rename <旧> <新>` を実行し直してください。同じ結果が続くときは、macOS なら Keychain のロックが解除されているか、設定ディレクトリに空き容量と書き込みの権限があるかを確かめてから、実行し直してください」 |
| 片付けを確かめられない（`written` か `none` で、`cleanup` が `unconfirmed`） | 保留を当て終えたか、不要と判定したが、保留のファイルを消せたことを確かめられなかった | 「ログイン情報の更新は処理しましたが、保留のファイルを消せたことを確かめられませんでした（保留のファイル: <パス>）。設定ディレクトリを参照・書き込みできる権限があるかを確かめてから、同じ引数で `ndf relay account rename <旧> <新>` を実行し直してください。実行し直すと、この保留は不要と判定され、消されます」 |
| 保留を開けない `untrusted`（macOS だけ。`applied.auth` が None） | 設定ディレクトリか保留のファイルの、所有者が本人でない・グループか他人に権限がある・拡張 ACL が付いている・所有権を無視するボリュームにある。または保留の中身を文字列に変換できない | 「ログイン情報の更新を保存している場所を、本人だけのものと確かめられないため、反映していません（理由: untrusted。保留のファイル: <パス>）。設定ディレクトリと保留のファイルの両方について、所有者が本人であること、グループと他人に権限が無いこと、拡張 ACL（アクセス制御リスト）が付いていないことを確かめ、直してから、同じ引数で `ndf relay account rename <旧> <新>` を実行し直してください。ログイン情報が変わるのを待っても、この状態は解消しません。直しても同じ結果になるときは、保留の中身を読めません。`ndf relay account list` で旧い名前のアカウントに再登録が必要と出た後に、`ndf relay account add <旧>` でログインし直してから改名してください」 |
| 保留を開けた `untrusted`（macOS だけ。`applied.auth` が None でない） | 保留の中身が NDF の書いたものと確かめられない（`seal` が合わない） | 「ログイン情報の更新が、NDF が書いたままの内容と確かめられないため、反映していません（理由: untrusted。保留のファイル: <パス>）」と、`unwritable` の行の案内の 3 文目（「保存されたログイン情報が変わると」で始まる文）以降。ログインが切れているときは、`unwritable` の行と同じく、ログインし直しの文も続ける |
| `not_account_local` | 設定ディレクトリかその中のファイル（認証ファイル・設定ファイル・保留など）が、シンボリックリンクかハードリンクで、共有の設定や別のアカウントと実体を共有している（`account_dir.check_local`）。認証ファイルを読めない場合は、ここではなく `stuck` か `kept` になる（`account_files._unread_verdict`） | 「旧い名前のアカウントの設定ディレクトリ（<設定ディレクトリのパス>）が、このアカウントだけの実体と確かめられません（理由: not_account_local。保留のファイル: <パス>）。改名はしていません。設定ディレクトリと中のファイルがシンボリックリンクやハードリンクでほかと共有されていないかを確かめ、このアカウントだけの実体に戻してから、同じ引数で `ndf relay account rename <旧> <新>` を実行し直してください」 |
| `stuck` | 保留が壊れている・形が違う（Linux で文字列に変換できない場合を含む）、資格情報のトークンの組を読めない、Linux で確かめた実体のまま認証ファイルを開けない、macOS で Keychain の項目が無い・壊れている。待っても変わらない | 「ログイン情報の更新か、今のログイン情報を確かめられないため、改名できません（理由: stuck。保留のファイル: <パス>）。`ndf relay account add <旧>` で旧い名前のアカウントにログインし直してから、同じ引数で `ndf relay account rename <旧> <新>` を実行してください」 |
| `unwritable`（macOS だけ） | 保留を当てると、Keychain へ書き込む 1 行が `security` の上限を超える。行の長さは `mcpOAuth` などほかの欄でも変わり、確かめるたびに測り直す | 「今の内容では、ログイン情報の更新が Keychain に書き込める長さを超えるため、反映できません（理由: unwritable。保留のファイル: <パス>）。ログイン情報のほかの欄が変わらない間は、同じ操作を実行しても反映できません。保存されたログイン情報が変わると（Claude Code が旧い名前のアカウントでトークンを更新したときなど）、この保留は不要と判定されて消え、改名できるようになります。そのときは同じ引数で `ndf relay account rename <旧> <新>` を実行し直してください」。ログインが切れているときは、この後に「旧い名前のアカウントのログインが切れています。`ndf relay account add <旧>` でログインし直してから、同じ引数で改名を実行してください」を続ける |
| 旧版の保留（`none` で `cleanup` が `""`） | 当ててよいかを判断できない（`_pending_action` の `hold`。当てずに消さずに残す） | 「以前の版の NDF が残したログイン情報の更新があり、当ててよいかを判断できないため、反映していません（保留のファイル: <パス>）」と、`unwritable` の行の案内の 3 文目（「保存されたログイン情報が変わると」で始まる文）以降。ログインが切れているときは、`unwritable` の行と同じく、ログインし直しの文も続ける |

`stuck` の案内とログインが切れたときの案内の `add <旧>` は、既存の判定（`account_relogin.relogin_admission`）が通す。この判定は、保留が `stuck` のときと、ログインが切れているときに登録し直しを許す。macOS で Keychain の項目が無いときも `stuck` になるので、ログインし直すと項目が作り直され、手順 8 のコピー元の確かめも通る。登録し直しは、残った保留を消さずにアカウントの `backups/` へ移す（既存の動き。`plugins/ndf/skills/development-workflow/references/relay-accounts.md` の「保留ファイルを確かめられない間は」の段落）。更新の排他が残っているときは、この判定が `BUSY` か `LEFTOVER` で拒み、既存の `add` の案内を出す。

`unwritable`・旧版の保留・保留を開けた `untrusted` は、今のログインが有効な間は `add <旧>` でもログインし直せない（判定が `LIVE` で拒む）。これらの保留が不要と判定されるのは、保存されたログイン情報のトークンの組が、保留を書いたときの組から変わったときである（`_pending_action` の 1 番目の条件）。保留を開けない `untrusted` は組を比べる前に止まるので、ログイン情報が変わっても解消しない。

`_move` で、`os.rename` の前に記録の `moving` を真にして書く。rename と記録の書き込みは 1 回の操作にできないので、どちらの順でも間で止まりうる。先に印を書いておけば、rename の後に止まっても、再実行と起動の側は `moved_dir` で同じく移動済みと判定できる。

`_move` で、`os.rename` の後、`account.json` を書く前に記録の `moved` へ `config_dir` を書く順にした。逆の順だと、`name` を書いた後で記録を書けずに失敗したとき、記録の `moved` からは移動の前に見える。そのため、再実行の `_judge` が「旧が無い・新が一致」の `AFTER_MOVE` に進めず、記録の `moved` を根拠にできなくなる。

### 分岐の条件と結果

`rename` の流れは次の順である。

1. 名前の検査（`account_registry.check_name` を旧・新の順に打つ）
2. 同じ名前なら空の `moved` で `ok`
3. `_locks`
4. `rename_records.check_dirs`
5. `rename_records.active` と `involving`
6. `_judge`（コピー元の Keychain 項目を読まずに、ディレクトリ・記録・新しい名前の項目の識別子で `Step` の種類を決める）
7. `FRESH`・`RESUME` で、旧い名前の設定ディレクトリに保留（`.ndf-oauth-pending.json`）があれば、`account_dir.settle_pending(store, <旧い名前のディレクトリ>, <旧い名前での世代>, <共有の設定ファイル>, <資格情報の保存先の対象>)` を 1 回呼ぶ（設計書の決定 3）。呼んだ後も保留が残れば `RenameError("refused")` で止まる。`FRESH` では記録を書かない。`RESUME` では、旧い名前でログインし直す必要があるとき（`stuck` か、ログインが切れているとき）だけ `_withdraw(after_move=False)` で取り下げてから止まり、ほかは記録を残す（「保留が残ったときの案内」）
8. `FRESH`・`RESUME` で、`_source` がコピー元の Keychain 項目の識別子と値を読む（macOS だけ）。保留を当てた後に読むので、保留から旧い項目へ当てた最新のトークンが `Step.source` に入る。`FRESH` でも `RESUME` でも期待する識別子と照合し、確かめられなければ `FRESH` は記録を書かずに `refused`、`RESUME` は `WITHDRAW` に替える（「コピー元の確かめ」の表）
9. `Step` ごとの処理
10. 完了にした後、前の改名の完了の記録 `done(store, old)` があり、その指紋が今回の記録と同じなら、`drop(place="done")` で消す（`_locks` の中。`old_mark` は `_begin` が引き継ぎ済み）

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_judge` | 記録が無い・旧い名前が登録済み・新しい名前が空き | `FRESH`（確かめ 4〜6 を通れば `_begin` → 4 つの処理） |
| `_judge` | 記録が無い・旧い名前が登録済み・新しい名前が空きでない | `RenameError("refused")`（I1） |
| `_judge` | 記録が無い・旧い名前が未登録 | 完了の記録（`done(store, new)`）を見る。記録の `old` が今回の旧い名前で、旧い名前が何も無く、新しい名前の指紋が一致すれば `DONE`（記録の `login_needed` が真なら、1 回目と同じ `RenameError("refused")` と案内）。そうでなければ `RenameError("refused")`（未登録） |
| `_judge` | 終えていない記録があり、引数が今回と違う | `RenameError("refused")`。案内は `busy_text`（I3） |
| `_judge` | 終えていない記録・記録の `store` が今の登録簿と違う | `RenameError("refused")`。始めた登録簿で実行し直す案内 |
| `_judge` | 終えていない記録・旧が一致・新が空き | `RESUME`（使用中を確かめ直し、`rename` の流れの手順 7 の保留の解消と手順 8 のコピー元の確かめの後、コピー処理から） |
| `_judge` | 終えていない記録・旧が一致・新が空きでないか、新しい名前の主キーの項目が `new_mark` を持たない | `WITHDRAW`（取り下げて `refused`。案内は別の名前で改名し直す） |
| `_judge` | 終えていない記録・`rename_records.moved_dir` が真・`new_matches` が真（旧が無いか不一致） | `AFTER_MOVE`（`moved` に `config_dir` が無ければ足し、`name` とステータスラインの残りを済ませてから付け替え処理へ） |
| `_judge` | 終えていない記録・旧も新も無いか不一致・`moving` が偽（`AFTER_MOVE` の行より先に判定する。`moved_dir` が真でも、新しい名前の登録が消えていればここか次の行へ来る） | `GONE_BEFORE`（`_withdraw(after_move=False)` の後 `refused`） |
| `_judge` | 終えていない記録・旧も新も無いか不一致・`moving` が真 | `GONE_AFTER`（`_withdraw(after_move=True)` の後 `refused`） |

コピー元の Keychain 項目の確かめは macOS だけで行い（`account_files.keeps_in_keychain()` が真のとき）、Linux では「確かめられる」として扱う。確かめは `_judge` ではなく、保留を当てた後の `_source` が行う。保留の書き戻しは旧い Keychain 項目の値を書き換えるので、先に読むと、当てる前の古い値を写すことになるためである。`_source` は読んだ旧い項目の値を `Step` に持たせ、`_copy` はその値を使い、読み直さない（決定 4 の「この 1 回で読んだ値を、コピーにも…使い、移動までに読み直さない」）。保留の書き戻しは、この読み取りより前に終わり、移動まで改名が排他を持つので、間に値が変わることは無い。

コピー元の確かめ（`_source`、macOS だけ）は、保留を当てた後に旧い名前の主キーの項目を `read_item_marked` で 1 回読み、次のように分ける。`FRESH` では記録をまだ書いていないので、止まっても何も残らない。

| 期待する識別子 | 読み取りの結果 | `FRESH` | `RESUME` |
| --- | --- | --- | --- |
| 有る | 識別子が同じ | 値を `Step.source` に入れて進む | 同じ |
| 有る | 識別子が違う・項目が無い | `RenameError("refused")`。「旧い名前の Keychain の項目を改名のコピー元と確かめられない。`ndf relay account add <旧>` でログインし直してから改名する」 | `WITHDRAW`（取り下げて同じ案内） |
| 無い（世代を持たない登録の最初の改名） | 項目が有る（識別子の有無を問わない） | 値を `Step.source` に入れて進む（Claude が読む項目そのもの。設計書の決定 4 の右の列） | 同じ |
| 無い | 項目が無い | `RenameError("refused")`。「旧い名前の資格情報が Keychain に無い。`ndf relay account add <旧>` でログインし直す」 | `WITHDRAW`（同じ案内） |
| どちらでも | 読み取りの失敗（ロック・時間切れ・拒否） | `RenameError("unknown")`。再実行の案内 | `RenameError("unknown")`。記録を残す |

`FRESH` でも期待する識別子を求めて照合するのは、前に改名した世代を持たない登録を再び改名するとき、旧い名前の主キーに別の資格情報が置かれていれば写さないためである。期待する識別子は `_old_mark` が完了の記録 `done(store, old)` の指紋を照合して求め、`_begin` は同じ値を記録の `old_mark` に書く。

`_copy` の Keychain の分岐は、設計書の決定 4 の表のとおりである。宛先の主キーの項目を `read_item_marked` で読み、次のように分ける。

| 宛先の状態 | 結果 |
| --- | --- |
| 項目が無い | `put_item_copy`（`new_mark` 付きの「無いときだけ作る」）。`duplicate` なら `RenameError("refused")` で止め、記録は残す（再実行が `WITHDRAW` の行へ進む） |
| 識別子が `new_mark` で、値がコピー元と同じ | 何もしない |
| 識別子が `new_mark` で、値がコピー元と違う | `drop_item_marked(new_mark)` の後に `put_item_copy`。`duplicate` なら `refused` |
| 識別子が `new_mark` でない | `_judge` が `WITHDRAW` にしているので、ここには来ない |
| 読み取りの失敗 | `RenameError("unknown")` で止め、再実行を案内する |

- 繰り返しの終わる条件: `_retarget` は API キーの登録簿の行を 1 回だけ走査する。`active` は置き場を 1 回だけ一覧する
- 計算量の注意: 登録簿のキーの行と終えていない記録の数に比例する。どちらも数件で、起動の側が読むのも `active` の 1 回だけである

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Step` | 型（`dataclass(frozen=True)(kind: str, source: Optional[str], why: Optional[str])`） | `account_rename.py` | `kind` は `FRESH`・`DONE`・`RESUME`・`AFTER_MOVE`・`WITHDRAW`・`GONE_BEFORE`・`GONE_AFTER`。`source` はコピー元の確かめで読んだ旧い項目の値（macOS の `RESUME`・`FRESH` だけ）。`why` は `refused` の案内 |
| `STATUSLINE_FILE` | 定数 | `account_dir.py` の `LOCAL_NAMES` の既存の値を参照する | `".ndf-statusline-auth.json"`。新しい定数を作らない |
| ステータスラインの記録の項目 | 定数 | `account_rename.py` | `("configDirectory", "projectsDirectory")`。`claude auth status` の出力の項目名で、ほかに持つ場所が無い |

`Step.source` は資格情報の値を持つ。値が `repr` に出ないよう、`Step` を `dataclass(frozen=True)` にし、`NamedTuple` にしない。`source` は `field(repr=False)` にする（`keychain.Result.value` と同じ扱い）。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `rename a b` と `rename b a` | 登録簿の `a`・`b` | `_locks` が取得の排他・登録の排他とも辞書順（`a` → `b`）に取る（決定 1） | 後から取った方が、先の記録（`involving`）を見て `refused` で止まるか、先の改名が終えた後の状態で判定する |
| `rename` と `add`・`remove`・`add-api-key` | 旧い名前・新しい名前の登録 | `add` と `remove` は同じ名前の取得の排他と登録の排他を取る。`add-api-key` は API キーの登録簿の排他を取る | 記録が残る間はこの版の 3 つが拒む（受け入れ条件 19・21） |
| `rename` とラッパーの使用率の取得 | `.usage-fetch/<名前>/` | 取得の排他（`fetch_lock`）を旧い名前・新しい名前の両方で取る | 取得の最中は記録を移さない |
| `rename` の付け替えと `use`・`clear` | `pinned.json` | 両方が `accounts.pin_lock` を取る | 指定の書き込みが失われない |
| `rename` の付け替えとラッパーの `hold` | `held.json` | 両方が既存の `held.json` の錠（`accounts._rewrite`）を取る | 同上 |
| `rename` の付け替えと別の登録簿の改名 | API キーの登録簿 | 登録簿ごとの API キーの登録簿の排他（`BOOK_LOCK`） | 記録の `keys` と行の世代で書き換える行を選ぶ |

排他を持つ順は、取得の排他（旧・新の辞書順）→ 登録の排他（同じ順）→ 最も内側で短く API キーの登録簿の排他・`pinned.json` の錠・`held.json` の錠である。最も内側の 3 つは同時に 2 つ以上を持たない。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `rename` | `old`・`new`・`moved` | 結果 JSON の `items` | Keychain の値・API キーの値・トークン |
| `_retarget` | 別の保存先に残りうる指定の案内。`store` の無い指定を書き換えた知らせ。旧い名前を別の登録が使っていて書き換えなかった知らせ | 結果 JSON の `warnings` | 同上 |
| `_clean` | 旧い Keychain 項目を消さなかった案内。触れずに残した記録の案内 | 結果 JSON の `warnings` | 同上。項目はアカウント名とサービス名だけで示す |
| `RenameError` | 原因の種類と案内 | 結果 JSON の `status`・`summary` | 同上 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_locks` | `cli_account._fetching`・`account_registry.locked` | `grep -n "def _fetching\|def locked"` | `account_registry.locked` と `accounts.fetch_lock` を使う。`_fetching` は CLI の中の関数で、名前の検査を呼び手に任せる作りなので使わない |
| `_occupied` | `account_registry.removing`・`account_registry.pending_dir`・`account_registry.key_names` | `grep -n "def removing\|def pending_dir\|def key_names"` | 使う |
| `_judge` | `account_registry.any_live_lease`・`account_registry.refuse_in_use` | 設計書の「今の姿」 | `any_live_lease` を使う。`refuse_in_use` は使用の届けを消すので使わない |
| `_move` | `account_registry.write`・`account_registry.secure` | `grep -n "def write\|def secure"` | 使う。移した後に `secure(store, new)` で 0700・0600 を確かめる |
| `_fix_statusline` | `account_registry.write` | 同上 | 使う |
| `_withdraw` | `rename_links.drop_fetch`・`account_login.drop_item_marked` | この詳細設計 | 使う |
| `_old_mark` | `account_login._own_mark` | `grep -n "def _own_mark" account_login.py` | 使わない。`account_login` の非公開の関数で、`account_rename` から呼ぶと非公開の関数への依存ができる。引く条件（完了の記録の `new` が対象の名前で、指紋が今の登録と同じ）は同じなので、`rename_records.done` を直に読む |
| `_begin` | `account_registry.legacy_generation`・`account_files.new_mark` | `grep -n "def legacy_generation\|def new_mark"` | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `rename` | 世代を持つ登録と持たない登録で、一覧・`account.json`・使用率の記録・指定・外したアカウント・API キーが新しい名前になる（受け入れ条件 1〜8） | 同じ名前で空の `moved`。形の違う同じ名前（`../x` を 2 つ）は `invalid`。終えた後の再実行で 1 回目と同じ `moved` | 名前の形の誤り・排他の時間切れで何も変えない |
| `_locks` | `rename a b` と `rename b a` を 2 本のスレッドで同時に打ってもデッドロックしない | 片方の名前の排他だけが取られている | 待ちきれなければ `store_in_use` |
| `_occupied` | 空きなら None | `names` に載らない空のディレクトリ・シンボリックリンク・`.removing/<新>/`・`.pending-<新>`・同じ名前の API キーのどれも空きでない | — |
| `_source` | 保留を当てた後の旧い項目の値が `Step.source` に入る（保留から旧い項目へ当てた最新のトークンが新しい名前へ写る）。`FRESH` でも期待する識別子と照合する | 世代を持たない登録で、前の改名の完了の記録の指紋が一致すれば、その `new_mark` を期待する識別子にし、旧い名前の主キーに識別子の違う項目があれば写さずに `refused`（記録を書かない）。完了の記録の指紋が違えば期待する識別子は無く、主キーの項目を写す。Linux では読まずに「確かめられる」 | `FRESH`・`RESUME` の各々で、識別子が違う・項目が無い・読み取りの失敗が、上の表の結果になる |
| `_judge` | 再実行の判定の表の各行が表の `Step` を返す。`moved` に `config_dir` があり新旧のディレクトリがどちらも無ければ `GONE_AFTER` | 完了の記録があり、旧い名前を使い直した登録がある | 使用中・削除の途中・別の改名の途中・別の登録簿の記録で `refused`。使用の届けを消さない |
| `_begin` | `old_mark` に `_old_mark` と同じ値を書く。記録の値が設計書の表のとおり（世代を持たない登録の `new_generation` は新しい名前の旧世代値、`new_mark` は乱数） | 前の改名の完了の記録の指紋が一致すれば `old_mark` を引き継ぐ | API キーの名前と重なれば記録を書かない |
| `rename`（保留の解消） | 世代を持たない登録で、保留だけに更新済みのトークンがあると、改名の前に認証ファイルへ当たり、改名の後の起動で捨てられない | 保留が無ければ `settle_pending` を呼ばない | 当てられない保留が残れば記録を書かずに `refused` |
| `_copy` | 使用率の記録と Keychain 項目を新しい側へコピーする。旧い側は消さない | 前回のコピーが古ければ書き直す。同じなら何もしない | 書き直しが `duplicate` なら `refused`。読み取りの失敗で `unknown` |
| `_move` | ディレクトリが移り、`name` だけが変わる。0700・0600 | `moved` に `config_dir` があれば rename を打たない | rename の失敗で `moved` が変わらない。rename の直後に記録の書き込みだけを失敗させると、再実行は `AFTER_MOVE` へ進み、起動の側も読み替える。さらに旧い中継で新しい名前を外してから実行し直すと `GONE_AFTER` になり、旧い側の使用率の記録と `old_mark` の項目が片付く |
| `_fix_statusline` | 決定 7 の表の 4 つの状態 | `/accounts/team` の改名で `/accounts/team2/...` を変えない | 書けなければ送出 |
| `_retarget` | 記録の `keys` の行と、旧い名前を指す行を書き換える | 旧い名前が登録し直されていれば、`keys` に無い行は変えない | 結び付きが 2 本になれば何も変えずに `refused` |
| `_clean` | 新しい項目を確かめてから `old_mark` の旧い項目を消す。旧い使用率の記録と空のディレクトリを消す | `old_mark` が無い・識別子の外れた旧い項目は消さずに警告。旧い名前を同じ世代の別の登録が使えば使用率の記録を残す。新しい項目が無ければ旧い項目から戻してから消す。両方無ければ `refused` で、再実行も `refused` | 読み取りの失敗で旧い項目を消さずに `unknown` |
| `_withdraw` | 記録・`new_mark` の項目・`new_generation` の使用率の記録を消す | `after_move` のときだけ旧い側も消す。識別子の無い項目に削除を呼ばない | 途中の失敗で記録を残し、再実行で続きを消す |

## 名前に結び付く記録の移し方と起動の読み替え（`rename_links.py`・`accounts.py`）

満たす決定: 決定 3・決定 5、受け入れ条件 4・5・8、設計書の「移動処理の後に失敗したとき」

分け方の理由: 記録の形は `accounts.py` が持つ。改名のための移し方と読み替えは、`rename_links.py` が `accounts.py` の公開の関数だけで組み立てる（モジュールマップの「分け方の理由」）。起動の読み替えを `rename_links.py` に置くのは、`accounts.py` から `rename_records` を import しないためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `copy_fetch` | `rename_links.py` | 新設 | `copy_fetch(store: Path, old: str, generation: str, new: str, new_generation: str) -> bool` | `fetch_path(old, generation)` を `fetch_path(new, new_generation)` へ 0600 でコピーする。元が無ければ偽 |
| `drop_fetch` | `rename_links.py` | 新設 | `drop_fetch(store: Path, name: str, generation: str, keep_if: Optional[str]) -> bool` | その世代のファイルを消し、ディレクトリが空なら消す。`keep_if` がその名前に今ある登録の世代と同じなら消さずに偽 |
| `move_held` | `rename_links.py` | 新設 | `move_held(state_dir: Path, old: str, generation: str, new: str, new_generation: str, old_current: Optional[str]) -> bool` | `held.json` の錠の中で、旧い名前の下の `generation` の項目だけを新しい名前の下の `new_generation` へ移す。新しい名前の下に同じ世代の項目があれば、終わりの遅い方を残す（設計書の「外したアカウントの項目が重なったとき」）。`old_current`（呼び手が登録の排他の中で読んだ、旧い名前の今の登録の世代。無ければ None）が `generation` と同じなら、どちらの登録の項目か区別できないので移さずに偽を返す。呼び手（`_retarget`）は偽（区別できずに移さなかった）を受けたら、「旧い名前の下に、外したアカウントの記録を残した」という警告を足す。真でも偽でも、`moved` に `held` を足す |
| `retarget_pin` | `rename_links.py` | 新設 | `retarget_pin(state_dir: Path, store: Path, old: str, new: str, old_reused: bool) -> Optional[str]` | `pin_lock` の中で指定を読み直し、決定 5 の表のとおり書き換える。警告があれば返す |
| `live` | `rename_links.py` | 新設 | `live(store: Path, records: Sequence[RenameRecord]) -> tuple[RenameRecord, ...]` | 下の「読み替えに使う記録の条件」を満たす記録だけを返す。記録ごとに、先に `new_matches` を 1 回呼び、偽なら `moved_dir` を呼ばずに外す。真なら `moved_dir(store, rec, new_ok=True)` を呼ぶ。新しい名前の `account.json` は記録ごとに 1 回だけ読む。記録が空なら何も読まない |
| `name_through` | `rename_links.py` | 新設 | `name_through(name: str, store: Path, records: Sequence[RenameRecord]) -> tuple[str, Optional[str]]` | 1 つの名前を、下の「読み替えの条件」で読み替える。返りは（名前, 知らせの文）。環境変数の名前と指定の名前の両方がこれを通る |
| `pinned_through` | `rename_links.py` | 新設 | `pinned_through(state_dir: Path, store: Path, records: Sequence[RenameRecord]) -> tuple[Optional[str], Optional[str]]` | `accounts.pin_entry` で指定の名前と `store` を読み、`store` が今の登録簿と同じか無いときだけ `name_through` を通す。返りは（名前, 知らせの文） |
| `chosen_through` | `rename_links.py` | 新設 | `chosen_through(environ: Mapping[str, str], state_dir: Path, store: Path, records: Sequence[RenameRecord]) -> Optional[str]` | `accounts.chosen` と同じ順（`NDF_CLAUDE_ACCOUNT` が先、無ければ指定）で名前を決め、環境変数の名前は `name_through`、指定は `pinned_through` で読み替える |
| `held_through` | `rename_links.py` | 新設 | `held_through(state_dir: Path, store: Path, now: float, generations: Mapping[str, str], records: Sequence[RenameRecord]) -> dict[str, float]` | `accounts.held` の代わりに呼ぶ。`held.json` を `accounts.held_entries` で 1 回だけ読み、その中身から、今の登録の外した間と、移動の後に止まった改名の旧い名前の下の記録の世代の項目（新しい名前の項目として）を求める（下の「外したアカウントの読み替え」）。`store` は読み手の今の登録簿で、`generations` はその登録簿の登録の世代である |
| `unhold_through` | `rename_links.py` | 新設 | `unhold_through(state_dir: Path, store: Path, name: str, generations: Mapping[str, str], records: Sequence[RenameRecord]) -> None` | `account use <名前>` が外した間を解くときに、`accounts.unhold` の代わりに呼ぶ。`name` を新しい名前とする記録のうち、`held_through` が読み替えに使う記録について、旧い名前の下の記録の `generation` の組（名前, 世代）を求め、`accounts.unhold(state_dir, name, also=<求めた組>)` を 1 回呼ぶ。新しい名前の項目と旧い名前の下の項目を、`held.json` の 1 回の錠の中で一緒に消す |
| `unhold` | `accounts.py` | 変更 | `unhold(state_dir: Path, name: str, also: Sequence[tuple[str, str]] = ()) -> None` | `name` の外した間を世代を問わず消し、同じ `_rewrite`（1 回の錠）の中で `also` の（名前, 世代）の項目も消す。`also` を省けば今のまま |
| `held_entries` | `accounts.py` | 新設 | `held_entries(state_dir: Path) -> dict[str, dict[str, float]]` | `held.json` を 1 回読み、名前 → 世代 → 終わりの時刻を返す。`held` はこれを呼ぶ形に変える |
| `pin_entry` | `accounts.py` | 新設 | `pin_entry(state_dir: Path) -> Optional[tuple[str, Optional[str]]]` | `pinned` と同じ検査で指定を読み、（名前, `store` の値。無ければ None）を返す。`pinned` はこれを呼んで名前だけを返す形に変える |
| `pin_lock` | `accounts.py` | 新設 | `pin_lock(state_dir: Path) -> ContextManager[None]` | `pinned.json` の錠（`pinned.json.lock`）を `relay.signal-lock` の秒数まで待って取る。取れなければ `TimeoutError` |
| `use` | `accounts.py` | 変更 | `use(state_dir: Path, name: str, store: Optional[Path] = None) -> None` | `pin_lock` の中で `{"account": name, "store": <store の実際のパス>}` を書く。`store` を省けば `account` だけ |
| `clear` | `accounts.py` | 変更 | `clear(state_dir: Path) -> bool`（シグネチャは変えない） | `pin_lock` の中で消す。錠を取れなければ `TimeoutError` を送出する（これまでは錠を取らなかった） |

`use` の `store` を省けるようにしたのは、呼び手が `cli_account.run` の 1 か所だけで、テストの呼び出しを変えずに済ませるためである。`cli_account.run` は `account_registry.store_dir(os.environ)` を渡す。`pinned` は `account` だけを読むので変えず、旧い中継も同じファイルを読める。

読み替えに使う記録の条件は、名前の読み替え（`name_through`）と外したアカウントの読み替え（`held_through`）で共通である。条件の確かめは `live` だけが行い、呼び手は `rename_records.active` の記録を `live` で 1 回絞ってから、読み替えの関数（`name_through`・`pinned_through`・`chosen_through`・`held_through`・`unhold_through`）へ渡す。読み替えの関数は、受けた記録を条件を満たすものとして扱い、`moved_dir`・`new_matches` を呼び直さない。1 回の判断の中で、照合を読み手ごとに繰り返さないためである。条件は次のすべてである。

- `rename_records.moved_dir` が真である（移動の履歴。設計書の「移動を済ませたかの判定」。再実行の判定と同じ関数を使う）
- `rename_records.new_matches` が真である（新しい名前のディレクトリが今も改名した登録である）。履歴が有っても、移動の後に新しい名前の登録が消えたか別の登録に替わっていれば、読み替えない
- 記録の `store` が、読み手が呼び手から受けた今の登録簿の実際のパスと同じである

記録の `moved` の `pin`・`held`（改名を始めた場所の付け替えの進み具合）は、共通の条件にしない。改名が書き換えるのは、記録の `state_dir` の `pinned.json` と `held.json` だけで、環境変数と別の状態の保存先は書き換えないためである。名前の読み替えは、受けた名前の今の値が記録の旧い名前のときだけ読み替えるので、付け替えの済んだ指定は新しい名前のまま通る。外したアカウントの読み替えだけは、読み手の状態の保存先が記録の `state_dir` と同じで、`moved` に `held` があるとき、そこでは旧い名前の下を読まない（付け替えが済み、残った項目は別の登録のものである）。

#### 名前の読み替え（`name_through`・`pinned_through`・`chosen_through`）

記録の旧い名前と同じ名前を受けたとき、旧い名前に登録が無ければ新しい名前へ読み替える。旧い名前に登録が有れば読み替えず、旧い名前のまま返す。どちらの場合も知らせの文（設計書の「改名が途中で止まっている。`ndf relay account rename <旧> <新>` を実行し直す」）を返す。

指定（`pinned.json`）は、指定の `store` で読み替えるかを決める。

| 指定の `store` | 扱い |
| --- | --- |
| 今の登録簿と同じ | 読み替える |
| 別の登録簿 | その登録簿のアカウントを指した指定なので、読み替えず、知らせも出さない |
| 無い（この版より前の `use` が書いた） | 今の登録簿の指定とみなして読み替える。決定 5 で改名が `store` の無い指定を書き換えるのと同じ扱いである |

環境変数 `NDF_CLAUDE_ACCOUNT` は、同じ環境の `NDF_ACCOUNTS_DIR` の登録簿の名前を指すので、`store` を照合せずに `name_through` を通す。環境変数を指定より先に使う今の順は変えない。

知らせの文は、ラッパーの 1 回の起動で、同じ記録について 1 回だけ出す。環境変数の名前の知らせは `wrapper_launch` の `_initial` が、指定の知らせは `Wrapper._explicit` と `_initial` が受け、`Wrapper` が持つ「知らせ済みの記録（`old`・`new` の組）」の集まりで重複を落としてから `self._say` で出す。環境変数と指定が同じ旧い名前を指していても、知らせは 1 行である。ラッパーの外の `session_env._set_values` は名前だけを使い、知らせは出さない（ラッパーが起動する子の環境は `decided=True` で決まるので、この経路を通らない）。

#### 外したアカウントの読み替え（`held_through`）

`held.json` の項目は名前と世代で決まるので、旧い名前の下の、記録の `generation` の項目は、改名した登録のものと分かる。`held_through` は、`held.json` を `accounts.held_entries` で 1 回だけ読み、同じ中身から次を求める。2 回に分けて読むと、その間に付け替え処理が項目を移したとき、どちらの読み取りにも項目が無く、外しているアカウントが候補に戻るためである。読み取りの回数も、今の `accounts.held` の 1 回から増やさない。

1. 今の登録の外した間（`accounts.held` と同じ。名前ごとに、`generations` の世代の項目で、終わりが `now` より後のもの）
2. 共通の条件を満たす記録ごとに、新しい名前の今の世代（`generations[new]`）が記録の `new_generation` と同じなら、旧い名前の下の `rec.generation` の項目を、新しい名前の外した間として足す。新しい名前に既に外した間があれば、終わりの遅い方を使う

2 を飛ばすのは、旧い名前の今の登録の世代（`generations[old]`）が記録の `generation` と同じで、どちらの登録の項目か区別できないときと、読み手の状態の保存先が記録の `state_dir` と同じで `moved` に `held` があるときである。旧い名前に別の世代の登録が有っても、項目は区別できるので足す。

`account use <名前>` は、外した間を解くときに、`accounts.unhold` の代わりに `unhold_through` を呼び、新しい名前の項目と旧い名前の下の項目を `held.json` の 1 回の錠の中で一緒に消す。2 回の書き込みに分けると、新しい名前の項目を消した直後に改名の再実行（`move_held`）が旧い項目を新しい名前の下へ移し、後の書き込みでは旧い名前の下に消す項目が無くなるためである。1 回の錠の中で消せば、付け替えがその前に入っても後に入っても、新旧どちらの項目も残らない。読み替えで効いている旧い名前の下の項目を残すと、利用者が認証を直して外した間を解いても、読み替えで外した間が戻り、そのアカウントが候補に戻らないためである。消すのは、`held_through` が 2 で足す項目と同じもの（区別できる項目）だけである。

- `copy_fetch`・`drop_fetch`・`move_held`・`retarget_pin`
  - 事前条件: 呼ぶ側（`account_rename`）が、旧い名前と新しい名前の取得の排他と登録の排他を持つ
  - 事後条件: 実行し直しても結果が変わらない（コピー先が同じ中身なら書かない。移し済みの項目は移さない）
  - 副作用: 登録簿の `.usage-fetch/`、記録の `state_dir` の `pinned.json`・`held.json`

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `copy_fetch`・`drop_fetch` | 読めない・書けない | 権限・容量 | `OSError` | 送出する | 手順が `unknown` | 実行し直せる |
| `move_held`・`retarget_pin`・`use`・`clear` | 錠を取れない | 長い書き込み | `TimeoutError` | 送出する | 改名は `unknown`。`use`・`clear` は既存の保存先の書けない失敗と同じ扱い | 何も書いていない。実行し直せる |
| `retarget_pin` | 指定が壊れている | 壊れたファイル | `accounts.pinned` の `AccountError` | 書き換えずに警告を返す | `ok` と警告（`clear` で消してから指定し直す案内） | 指定は利用者が直す |
| `pinned_through`・`chosen_through`・`held_through` | 記録が壊れている | 壊れたファイル | 呼び手が渡す `records` を作る `rename_records.active` の `RenameRecordError` | 呼び手が空の `records` で続け、知らせの文を出す | 画面に 1 行 | 起動は止めない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `copy_fetch` | 中身が同じで、ラッパーの読み取り（`windows_of`）が同じ窓を返す | 世代を持たない登録で、ファイル名が新しい名前の旧世代値になる | 書けなければ送出 |
| `drop_fetch` | 消してディレクトリが空なら消す | 同じ名前に同じ世代の別の登録があれば残す | — |
| `move_held` | その世代の項目だけを移す | 別の世代の項目（別の登録簿の同じ名前）を動かさない。新しい名前の下に同じ世代の項目があれば、終わりの遅い方が残る（新しい側が遅い場合と旧い側が遅い場合の両方） 。旧い名前の今の登録が記録と同じ世代なら移さずに偽を返し、旧い名前の下に残す | 錠を取れなければ送出 |
| `retarget_pin` | 決定 5 の表の 4 行 | 別の名前の指定を変えない | 壊れた指定は警告だけ |
| `live` を通した `pinned_through`・`chosen_through` | 移動の後に止まった改名の旧い名前を新しい名前に読み替え、知らせを返す。指定の付け替えが済んだ（`moved` に `pin`）後も、環境変数の旧い名前と別の状態の保存先の旧い名前の指定は読み替える。`moved` に `config_dir` があっても、新しい名前の登録が消えたか別の登録に替わっていれば読み替えない。`moved` に `config_dir` が無く `moving` が真で、新しい名前の指紋が一致する記録でも読み替える | 旧い名前に登録が有れば読み替えない。指紋が違えば読み替えない。指定の `store` が別の登録簿なら読み替えない。`store` の無い指定は読み替える。環境変数と指定の両方があれば環境変数の名前を読み替えて使う | 記録が無ければ読み替えない |
| `held_through` | 旧い名前の下の項目が新しい名前に効く | 旧い名前を別の世代の登録が使い直していても効く。旧い名前の今の登録が記録と同じ世代なら足さない。新しい名前の外した間が長ければそちらを使う。付け替えが済んだ記録（`moved` に `held`）では足さない | — |
| `held_through`（読み取り） | `held.json` の読み取りが、記録の数によらず 1 回である（呼び出しを数える） | 付け替え処理が新旧の項目を移す前と後のどちらの中身を読んでも、外した間が効く。新しい名前の登録が消えたか別の登録に替わった記録では足さない。別の登録簿の記録（`rec.store` が受けた `store` と違う）では足さない | — |
| `unhold_through` | `account use <新>` の後、読み替えで効いていた旧い名前の下の項目も消え、新しい名前が候補に戻る。消す組を求めた後、`accounts.unhold` の書き込みの前に `move_held` を割り込ませても、新しい名前の下にも旧い名前の下にも項目が残らない | 区別できない項目（旧い名前の今の登録が同じ世代）は消さない | 錠を取れなければ送出 |
| `use`・`clear` | 改名の付け替えと並行しても書き込みが失われない | `store` を省いた `use` は `account` だけを書く | 錠を取れなければ送出 |

## 起動の側の読み替え（`wrapper.py`・`wrapper_launch.py`・`session_env.py`・`launch_inputs.py`・`account_choice.py`）

満たす決定: 設計書の「移動処理の後に失敗したとき」の「この版のラッパー」の列

分け方の理由: 読み替えは `rename_links` の関数に集め、起動の側は呼ぶ関数を替えるだけにした。起動で増える読み取りは、設計書の「外したアカウントの項目が重なったとき」の表のとおりである。改名の記録が無い通常の起動では、判断のたびに `.renaming/active/` を開こうとして無いと分かる 1 回だけにする。改名が途中で止まっている間は、それに記録の読み取りと、記録ごとの照合（`live`）1 回が加わる。読んだ記録と照合の結果は判断をまたいで持ち越さない（キャッシュしない）。キャッシュは、読む速さや費用を実測した根拠を設計に書いてから足すためである（MVV の Value 8）。

ラッパーの中で記録を読むのは `launch_inputs.Reader` だけにし、ラッパーの読み手はそこから受け取る。ラッパーの外の読み手（`session_env._set_values` と `account_choice.usable`）は、それぞれ `rename_records.active` を 1 回だけ読む。

- `Reader.renames()` を新設する。呼ぶたびに `rename_records.active` を 1 回呼び（`active/` が無ければ、開けずに空を返すだけで一覧は読まない）、`rename_links.live` で絞った記録を返す。結果はキャッシュしない。`RenameRecordError` なら空の記録と知らせの文を返す。知らせは、同じ記録について `Reader` の 1 回の起動で 1 回だけ返す
- `renames()` を呼ぶのは、`_held_until` を呼ぶ 3 つの入口で、どれも 1 回の判断で 1 回である。`Reader.read` は結果を `Inputs.renames` に入れ、同じ値を `_held_until` へ渡す。`Reader.registered`（macOS で起動の知らせを作る経路）と `Reader.recheck`（実行中に子を止める直前の確かめ）も、それぞれ `renames()` を 1 回呼んで `_held_until` へ渡す。`recheck` は止める直前の今の状態で判断するので、前の `read` の記録を使い回さない
- ラッパーの読み手（`Wrapper._explicit`・`wrapper_launch` の `_initial`）は、直前の `read` が入れた `Inputs.renames` を使い、自分では `renames()` も `rename_records.active` も呼ばない
- ラッパーの外の読み手（`session_env._set_values` の、起動先を決めていない枝と `account_choice.usable`）は、`rename_records.active` を 1 回呼び、`live` で 1 回絞ってから読み替えの関数へ渡す。ラッパーは `decided=True` で呼ぶので、`session_env` のこの枝を通らない

そのため、1 回の判断で、記録が無いときは `active/` を開こうとする 1 回だけで、一覧は読まない。一度改名を終えた登録簿でも、`finish` が空の `active/` を消すので同じである。記録があるときは、それに一覧が 1 回と、記録ごとの照合（新しい名前の `account.json` の読み取り 1 回）が加わる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Wrapper._explicit` | `wrapper.py` | 変更 | 変えない | `accounts.pinned` の代わりに、直前の `read` の `Inputs.renames` の記録で `rename_links.pinned_through` を読み（環境変数は読まない。今のまま）、知らせの文があれば、知らせ済みの記録で重複を落としてから `self._say` で出す |
| `_initial`（取得の判断） | `wrapper_launch.py` | 変更 | 変えない | 環境変数 `NDF_CLAUDE_ACCOUNT` の名前を `rename_links.name_through` で、指定を `accounts.pinned` の代わりに `rename_links.pinned_through` で、どちらも `inputs.renames` の記録で読み替える。環境変数と指定の知らせの文は、`Wrapper` の知らせ済みの記録で重複を落としてから `self._say` で出す（環境変数だけが旧い名前を指すときも、ここで知らせが出る）。明示の並び（環境変数 → 指定）と、環境変数の名前が使えるときに壊れた指定で止めない扱い（`AccountError`）は今のまま |
| `_set_values` | `session_env.py` | 変更 | 変えない | 起動先を決めていない枝（`decided` が偽で `account` が None）だけ、`accounts.chosen` の代わりに `rename_records.active` を 1 回読んで `rename_links.live` で絞り、`rename_links.chosen_through` を呼ぶ |
| `Reader.renames` | `launch_inputs.py` | 新設 | `renames(self) -> tuple[tuple[RenameRecord, ...], Optional[str]]` | 上の「分け方の理由」のとおり、呼ぶたびに `rename_records.active` を 1 回呼び、`live` で絞る。キャッシュしない。返りは（`live` で絞った記録, 壊れた記録の知らせ） |
| `Reader.read`・`Inputs` | `launch_inputs.py` | 変更 | 変えない（`Inputs` に `renames` を足す） | 最初に `renames()` を 1 回呼び、`Inputs.renames` に入れる |
| `Reader._held_until` | `launch_inputs.py` | 変更 | `_held_until(generations, now, records)` | `accounts.held` の代わりに `rename_links.held_through(self.state_dir, self.store, ...)` を呼ぶ。今のキャッシュ（`held.json` のスタンプと世代が鍵）の鍵に、受けた記録を足す。呼び手は `read`・`registered`・`recheck` の 3 つで、どれも直前に呼んだ `renames()` の記録を渡す |
| `Reader.registered`・`Reader.recheck` | `launch_inputs.py` | 変更 | 変えない | `_held_until` を呼ぶ前に `renames()` を 1 回呼び、その記録を渡す |
| `usable` | `account_choice.py` | 変更 | 変えない | `accounts.held` の代わりに、受けた登録簿（`store`）で `rename_records.active` を 1 回読んで `rename_links.live` で絞り、`rename_links.held_through(state_dir, store, ...)` を呼ぶ |

`launch_inputs._usage` の `accounts.held` は、使用率のキャッシュが切れる時刻（外した間の終わり）を求めるだけなので変えない。`_held_until` の今のキャッシュの鍵に受けた記録を足すのは、改名の記録が増えたり完了したりしても、外したアカウントの判定が古いキャッシュのまま残らないようにするためである。新しいキャッシュを足すのではなく、今あるキャッシュの鍵を足すだけで、記録は同じ判断の中で `renames()` が求めた値なので、読み取りは増えない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `Wrapper._explicit`・`Reader._held_until` | 改名の記録が壊れている | 壊れたファイル | `RenameRecordError` | 空の `records` で続ける | 画面に 1 行（記録の場所と、`rename` を実行し直す案内） | 起動は止めない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Wrapper._explicit` | 移動の後に止まった改名の旧い名前の指定で、新しい名前が並びの先に来て、知らせが 1 回出る | 旧い名前に登録が有れば旧い名前のまま | 壊れた記録で起動が止まらない |
| `Reader._held_until` | 旧い名前の下の外した記録が新しい名前に効く。`read`・`registered`（macOS の起動の知らせ）・`recheck`（子を止める直前の確かめ）のどの経路でも効く | 記録が完了するとキャッシュが読み直される。`recheck` は、前の `read` の後に改名が完了していれば、完了の後の状態で判断する | 同上 |
| `_initial` | 移動の後に止まった改名の旧い名前を `NDF_CLAUDE_ACCOUNT` だけで渡すと、新しい名前が明示の先頭に来て、知らせが 1 行出る。環境変数と指定が同じ旧い名前なら、知らせは 1 行。環境変数と指定の両方があれば、環境変数の名前が先 | 指定だけが旧い名前でも読み替わる | 壊れた指定と、使える環境変数の名前があれば止まらない（今のまま） |
| `Reader.renames` | 通常の起動の経路（`Reader.read` → `_explicit` → `_initial`）で、読み取りを数える。改名の記録が無いとき、1 回の判断で `rename_records.active` が 1 回で、`active/` の一覧と記録の読み取り、`moved_dir`・`new_matches` は 0 回。記録が 1 件あるとき、一覧が 1 回、新しい名前の `account.json` の読み取りが 1 回 | 最初の改名を `finish` で終えた後の登録簿でも、一覧は 0 回（空の `active/` が残らない）。移動の後、`moved` へ `config_dir` を書く前に止まった記録（`moving` が真）でも、新しい名前の `account.json` の読み取りは 1 回 | 壊れた記録で空を返し、知らせは 1 回 |

## API キーの結び付き（`account_metered.py`）

満たす決定: 決定 1、受け入れ条件 6・19、不変条件 I1

分け方の理由: API キーの登録簿の形は `account_metered.py` が持つので、付け替えもここに置く（決定 6 の「オーナーのファイルが自分の記録の移し方を持つ」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `retarget_keys` | `account_metered.py` | 新設 | `retarget_keys(store: Path, keys: Mapping[str, str], old: str, new: str, old_registered: bool) -> list[str]` | API キーの登録簿の排他の中で読み直し、書き換える行を選んで `account` を新しい名前にする。書き換えた行の名前を返す |
| `add_api_key` | `account_metered.py` | 変更 | 変えない | 1 回目の `BOOK_LOCK` を関数の先頭（既存の名前の検査の前）へ移し、その中で最初に途中の記録を見る。キーの名前か結び付き先が終えていない改名の旧い名前・新しい名前なら、既存の名前の検査より先に `refused`（`busy_text`）で止め、有料の `_verify_key` を呼ばない。続けて既存の名前の検査と `_refuse_taken` を今の順で行う。確定（2 回目の `BOOK_LOCK` の中）では、途中の記録・キーの名前が登録済みアカウントの名前でないこと・結び付き先が登録済みであることを、すべて見直す |

`retarget_keys` が書き換える行は、記録の `keys` にある行（キーの名前と行の世代が同じもの）と、`old_registered` が偽のときに限りほかに旧い名前を指す行である。`old_registered` を呼び手から受けるのは、登録の排他を持つ `account_rename` がその場で確かめた値を使うためである。

- `retarget_keys`
  - 事前条件: 呼ぶ側が旧い名前と新しい名前の登録の排他を持つ
  - 事後条件: 新しい名前へ結び付く行は 1 本以下で、どの行の `key` も読んだ値のまま
  - 副作用: `api-keys.json` の置き換え

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `retarget_keys` | 書き換えた後に新しい名前へ結び付く行が 2 本以上になる | 失敗の間に旧い中継が新しい名前へ別のキーを結び付けた | 書き換える前の数え上げ | 何も書かずに `MeteredError("refused")`。文に衝突した 2 本のキーの名前を入れる（値は入れない） | `refused`。`_retarget` の行の案内 | 利用者がキーを 1 本外した後に実行し直せる |
| `retarget_keys` | 排他を待ちきれない | `add-api-key` などが長く持つ | `AccountLockTimeout` | 送出する | `store_in_use` | 実行し直せる |
| `add_api_key` | キーの名前か結び付き先が、終えていない改名の名前 | 改名が途中で止まっている | 1 回目の `BOOK_LOCK` の中の `rename_records.active` | `MeteredError("refused")`。既存の名前の検査（`invalid`）より先 | `refused`。`busy_text` の案内 | 何も書いていない。キーの確認（有料）も打たない |
| `add_api_key` | 結び付き先が未登録か、終えていない改名の名前 | 改名が確かめと確定の間に進んだ | 確定の中の `reg.names`・`rename_records.active` | `MeteredError("refused")` | `refused`。改名を終えてから実行し直す案内 | 何も書いていない |
| `add_api_key` | キーの名前が登録済みアカウントの名前になった | 確かめと確定の間に改名が終わり、キーの名前が改名の新しい名前になった（終えた改名の途中の記録は消えている） | 確定の中の `reg.names` | `MeteredError("invalid")`（最初の検査と同じ種類と文） | `invalid` | 何も書いていない。同じ名前を OAuth の登録と API キーが共有しない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `retarget_keys` | 結び付いた行の `account` だけが変わり、値が同じ | 旧い名前が登録し直されていれば `keys` に無い行は変えない | 2 本になる場合に何も変えずに `refused` |
| `add_api_key` | 改名と関わりの無い名前は今のまま登録できる | 確かめの後に改名が進んだ場合を、確定の直前に記録を置いて再現する。確かめの後に改名が終わり、キーの名前で OAuth の登録ができた場合を、確定の直前にディレクトリを置いて再現し、`invalid` で何も書かない | 終えていない改名の旧い名前・新しい名前（移動の後で登録済みの新しい名前をキーの名前にした場合を含む）を、`_verify_key` を呼ばずに `refused` |

## Keychain のコピーと、`add`・`remove` の確かめ（`account_login.py`・`adapters/keychain.py`）

満たす決定: 決定 4、受け入れ条件 17・19・21

分け方の理由: Keychain の読み書きでは、アダプター（`adapters/keychain.py`）だけが `security` を起動する。登録の名前から項目を指す関数は `account_login.py` が持つ（設計書の構成要素）。`account_files.py` は 993 行で上限に近いため、改名の 3 つの関数は `account_files.item_*` と同じ形で `account_login.py` に置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Marked` | `adapters/keychain.py` | 新設 | `dataclass(frozen=True)(kind: str, mark: Optional[str] = None, value: str = field(default="", repr=False), seconds: float = 0.0)` | `kind` は `missing`・`ok`・`failed`。`ok` は値を必ず持ち、識別子は有れば持つ |
| `read_marked` | `adapters/keychain.py` | 新設 | `read_marked(config_dir: str, environ: Mapping[str, str], seconds: float) -> Marked` | `security find-generic-password -a <アカウント名> -s <サービス名> -g` を 1 回打ち、標準出力の属性の一覧から識別子を、標準エラーの `password:` の行から値を読む |
| `_run_both` | `adapters/keychain.py` | 新設 | `_run_both(args: list[str], seconds: float) -> tuple[Result, str]` | `_run` と同じ上限と種類で打ち、標準エラーも返す |
| `_mark_of` | `adapters/keychain.py` | 新設 | `_mark_of(out: str) -> Optional[str]` | 属性の一覧の `"gena"<blob>=` の行から識別子を取り出す。`valid_mark` の形でなければ None |
| `read_item_marked` | `account_login.py` | 新設 | `read_item_marked(store: Path, name: str, environ: Mapping[str, str]) -> Marked` | `check_target` を通してから `read_marked` を `PROMPT_LIMIT` の秒数で打つ |
| `put_item_copy` | `account_login.py` | 新設 | `put_item_copy(store: Path, name: str, environ: Mapping[str, str], value: str, mark: str) -> keychain.Result` | 新しい名前のサービス名の項目へ、識別子付きの「無いときだけ作る」で書く |
| `drop_item_marked` | `account_login.py` | 新設 | `drop_item_marked(store: Path, name: str, environ: Mapping[str, str], mark: str) -> keychain.Result` | サービス名と識別子で選んだ項目だけを消す（`keychain.delete` の `mark`） |
| `_admit` | `account_login.py` | 変更 | 変えない | 登録の排他の中で、名前が終えていない改名の旧い名前か新しい名前なら `LoginError("refused")` を送出する（使用中の確かめの直後） |
| `_own_mark` | `account_login.py` | 変更 | 変えない | 世代が識別子の形でない（世代を持たない）登録では、`rename_records.done(store, name)` の記録の指紋が今の登録と一致すればその `new_mark` を返す |

`read_marked` は値を `_password` で元の文字列へ戻す（既存の `read` と同じ）。戻せないときは `failed` にする。`put_item_copy` は値を `write` の `payload` に渡し、`security -i` の標準入力に 16 進で入る（既存の `write` と同じ）。値は起動引数に載らない。

`_own_mark` が引くのは完了の記録だけである。終えていない記録の `new_mark` を使わないのは、改名の途中の名前を `remove` が拒むためと、移動の前の旧い名前の項目に今回の宛先の識別子を当てないためである（設計書の構成要素）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_marked` | 項目が無い | — | 終了コード 44 | `Marked("missing")` | 呼び手が決める | — |
| `read_marked` | ロック・拒否・時間切れ・起動できない | Keychain の状態 | `_kind` | `Marked("failed")` | 呼び手が `unknown` で止める | 実行し直せる |
| `read_marked` | 値を元へ戻せない・`password:` の行が無い | 出力の形が違う | `_password` の None | `Marked("failed")` | 同上 | 同上 |
| `put_item_copy` | 既に項目がある | 書き直しの間に別の項目が作られた | `duplicate` | 呼び手へ返す | 手順が `refused` で止める | 記録を残す。再実行が取り下げへ進む |
| `put_item_copy` | 1 行に収まらない | 値が長い | `too_long` | 呼び手へ返す | 手順が `unknown` で止める | 実行し直しても同じ。案内に値の長さの上限を書く |
| `_admit` | 改名の途中の名前 | 改名が失敗して記録が残る | `rename_records.involving` | `LoginError("refused")` | `refused`。`busy_text` の案内 | 改名を実行し直して終えれば `add` できる |
| `_own_mark` | 完了の記録が壊れている | 壊れたファイル | `RenameRecordError` | None を返す（識別子で消さない） | `remove` は主キーの項目が残れば既存の `Purged.left` の警告 | 項目は残る。利用者がキーチェーンアクセスで消す |

`_own_mark` で記録が壊れていたときに `remove` を止めず None にしたのは、既存の「識別子を引けない旧い登録」と同じ扱いにするためである。消せなかった項目は既存の警告で知らせる。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `read_marked` | 種類・識別子・経過秒 | 呼び手への返り | 値（`repr` に出さず、例外の文にも入れない） |
| `put_item_copy`・`drop_item_marked` | 種類・終了コード | 呼び手への返り | 値（既存の `_without_value` を通す） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read_marked` | `keychain.read`・`keychain.exists` | `grep -n "def read\|def exists" adapters/keychain.py` | 使えない。`read` は `-w` で値だけを返し、識別子を返さない。`exists` は値を読まない。2 回の起動にすると、間に作り直された別の項目を読む（決定 4）。値の復元には `_password` を使う |
| `_run_both` | `keychain._run` | 同上 | 使えない。標準出力しか返さない。上限の時間と種類の決め方は `_run` と同じ書き方にする |
| `put_item_copy` | `account_files.item_write` | `grep -n "def item_write" account_files.py` | 使えない。`body`（dict）を JSON にして書く関数で、読んだ値の文字列をそのまま書けない。`keychain.write` を直に呼ぶ |
| `drop_item_marked` | `account_files.item_delete` | `grep -n "def item_delete" account_files.py` | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_marked` | 識別子と値を 1 回の起動で返す。起動引数に値が無い | 識別子の無い項目でも値を返す。`gena` が 16 進で出る形と文字列で出る形 | 44 で `missing`。36・時間切れで `failed`。戻せない値で `failed`。`repr` に値が出ない |
| `put_item_copy` | `create` と識別子付きで 1 回書く | — | `duplicate`・`too_long` をそのまま返す |
| `drop_item_marked` | 識別子で選んで消す | 見つからなければ `ok`（`deleted` は偽） | 失敗の種類を返す |
| `_admit` | 改名と関わりの無い名前は今のまま | ログインの前と確定の前の両方で拒む | 改名の旧い名前・新しい名前で `refused` |
| `_own_mark` | 世代を持つ登録は世代を返す（今のまま） | 世代を持たない登録で、完了の記録の指紋が一致すれば `new_mark`、違えば None | 壊れた完了の記録で None |

## サブコマンド（`cli_account.py`・`cli.py`）

満たす決定: 設計書の「入出力のコントラクト」、受け入れ条件 9〜13・18・21

分け方の理由: CLI は引数を受けて結果 JSON にするだけで、手順は `account_rename.rename` に任せる。`remove` の拒否をここに置く理由は、モジュールマップの「分け方の理由」にある。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_acc_rename` | `cli_account.py` | 新設 | `_acc_rename(store: Path, a: argparse.Namespace) -> int` | `account_rename.rename(store, identity.load().state_dir, a.old, a.new, os.environ)` を呼び、`items=[{old, new, moved}]` と警告で `ok` を出す |
| `run`（`use` の枝） | `cli_account.py` | 変更 | 変えない | `accounts.use` に登録簿のパスを渡す。外した間を解く `accounts.unhold` の代わりに、`rename_records.active` を 1 回読んで `rename_links.live` で絞り、`rename_links.unhold_through` を呼ぶ（新旧の項目を 1 回の錠の中で消す）。記録の読み取りと外した間を解く処理は、指定を保存した後の後始末なので、どちらも `_cleanup` の中で行う。`rename_records.active` が `RenameRecordError` を送出したときは、空の記録で `unhold_through` を呼び、指定した名前の外した間だけを解く（下の異常系の表） |
| `_cleanup` | `cli_account.py` | 変更 | 変えない | 受ける例外に `rename_records.RenameRecordError` を足す。`OSError` と同じく、結果の警告の 1 行にして、確定した操作を失敗にしない |
| `_acc_remove` | `cli_account.py` | 変更 | 変えない | 名前の形が正しければ、経路の判定の前に `rename_records.involving(active(store), name)` を見る。OAuth の経路では、`remove_account` を呼ぶ `_fetching(store, name)` の中で、`remove_account` の直前にもう 1 回見る。終えていない改名の名前なら何も変えずに `refused`（`busy_text`）。登録を外し終えたら、`forget` の中で完了の記録 `done(store, name)` を `drop(place="done")` で消す（指紋が外した登録と同じときだけ） |
| `_account_registry` | `cli_account.py` | 変更 | 変えない | `account_rename.RenameError` を種類のまま、`rename_records.RenameRecordError` を `refused` で結果 JSON にする |
| `parser` | `cli_account.py` | 変更 | 変えない | `rename` に位置引数 `old`・`new` を足す |
| `ACCOUNT_REGISTRY` | `cli_account.py` | 変更 | — | `AccountSub("rename", "登録済みアカウントの名前を、ログインし直さずに変える", _acc_rename)` を `remove` の前に足す |

`_acc_remove` の今の流れでは、OAuth の登録でない名前を API キーの削除へ回す。改名の途中で、移動の前の新しい名前はまだ登録されていない。そこで、改名の記録の確かめを、OAuth の登録かどうかの判定より前に置く。こうすると、その名前は API キーの削除へ回らず、改名の再実行の案内で止まる（受け入れ条件 21）。

ただし、経路の判定の前の確かめだけでは足りない。今のコードは、経路の判定（`names` を読む）と `remove_account` の間で取得の排他を外し、取り直す。その間に改名が記録を書いて設定ディレクトリを移すと、移ってきた登録を後の削除が外す。そこで、OAuth の経路では、`remove_account` を呼ぶ `with _fetching(store, name):` の中の、`remove_account` の直前で記録を見直す。取得の排他は `remove_account` が返るまで持ち続け、改名は記録を書く間も移動の間も両方の名前の取得の排他を持つので、見直しの後に改名が割り込むことは無い。API キーの経路では見直さない。改名の新しい名前は API キーの名前と重ならない（I1）ので、改名の途中の名前で外れる API キーは無い。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_acc_rename` | 手順の失敗 | 「改名の手順」の異常系の各行 | `_account_registry` の例外の受け | 原因の種類のまま結果 JSON にする | `refused`・`invalid`・`store_in_use`・`unknown` | 書き始めた後の失敗は、同じ `rename` の再実行を案内する |
| `run`（`use` の枝） | 改名の記録が壊れている | 壊れたファイル | `rename_records.active` の `RenameRecordError` | 指定は保存済みなので、空の記録で続け、指定した名前の外した間を解く。旧い名前の下の、読み替えで効いていた項目は、どの改名の項目か確かめられないので消さない | `ok`（終了コード 0）。警告に、壊れた記録のパスと「壊れた記録からの復旧」の案内を 1 行で載せる | 起動の側も壊れた記録を無いものとして扱うので、旧い名前の下の項目は新しい名前に効かない。復旧を終えれば、改名の記録の扱いが戻る |
| `run`（`use` の枝） | 外した間を解けない | 錠を取れない・書けない | `OSError` | 今と同じく、指定は保存したまま警告にする | `ok` と警告（打ち直してよい） | 打ち直せる |
| `_acc_remove` | 改名の途中の名前 | 改名が失敗して記録が残る | 取得の排他の中の `involving` | 何も変えずに `refused` | `refused`。`busy_text` | 改名を実行し直して終えれば外せる |
| `_acc_remove` | 改名の記録が壊れている | 壊れたファイル | `RenameRecordError` | 何も変えずに `refused` | `refused`。記録を消さずに保全し、新旧の登録と資格情報の対応を確かめてから復旧する案内（「壊れた記録からの復旧」） | 復旧の手順を終えれば外せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_acc_rename` | 終了コード 0、`status` が `ok`、`items` が 1 件 | 同じ名前で空の `moved` | 各原因の種類と終了コード。結果 JSON と標準エラーに偽の資格情報・API キーの値が入らない |
| `_acc_remove` | 改名と関わりの無い名前は今のまま外せる（既存のテストの期待値を変えない）。外した名前の完了の記録が、指紋が同じなら消える | 移動の前の新しい名前（未登録）でも API キーの削除へ回らずに止まる。経路の判定の後、`remove_account` の直前に記録を置くと、何も外さずに `refused` | 改名の旧い名前・新しい名前で何も変えずに `refused` |
| `parser` | `rename a b` を受ける | — | 引数が 1 つなら使い方の誤り |
| `run`（`use` の枝） | 指定を保存し、改名の読み替えで効いていた旧い名前の下の項目も消える | 改名の記録が無ければ、今と同じく指定した名前の外した間だけを消す | 壊れた記録があっても終了コード 0 で、指定が保存され、指定した名前の外した間が解け、警告に記録のパスが載る |
