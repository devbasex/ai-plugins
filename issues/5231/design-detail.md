# ユニットの PR: スプリントブランチが動いた直後に衝突を見つけ、次のステップで直す仕組みの詳細設計（#5231）

元の設計書: [design.md](./design.md)（要求仕様: [requirements.md](./requirements.md)）。この文書は、設計書の構成要素をファイルと関数の粒度へ下ろす。決定の中身は設計書の番号で指し、ここでは書き直さない。

確かめの入口は 2 つあり、この文書では次の呼び名で指す。

| 呼び名 | 何か |
| --- | --- |
| 一巡 | `ndf ci merge` がマージした直後に、マージ先へ出している開いたユニットの PR をすべて確かめる処理 |
| ユニットのプランの 1 回 | ユニットのプランの確かめのステップが、そのユニットだけを確かめる処理 |

「外の欄」「外のファイル」の「外」は、ユニットの触る範囲（`touches`）の外を指す。「反映」は、ユニットの PR のマージをユニットを流す処理が作業場所へ取り込むこと（`Order.finish`）を指す。

## モジュールマップ

触るファイルだけを示す（`*` は新設）。

```text
plugins/ndf/
├── contracts/
│   ├── domains/locations.json                 行 base-check を足す
│   ├── limits/base-check.record-lock.json *   記録のロックを待つ上限
│   ├── templates/impl.json                    確かめのステップ 6 か所と戻り先
│   ├── templates/parts/steps.json             部品 base-check・base-merged・conflict-check の HEAD 照合
│   └── worker/kinds.json                      fix-base の入力に base_check を足す
└── src/ndf/
    ├── adapters/
    │   ├── git_merge.py                       設定を持たない置き場での merge-tree
    │   ├── github.py                          マージ先を指した開いた PR の一覧
    │   └── ci.py                              NoChecks が HEAD の追いつきを待つ
    ├── ci_base_record.py *                    確かめの記録（保存先・更新・古い組の判定）
    ├── ci_base_check.py *                     マージ先の確かめ（一巡と、ユニットのプランの 1 回）
    ├── ci_cli.py                              merge の後の一巡・watch の配線・サブコマンドの登録
    ├── core/plan/queue_decide.py              触る範囲の包含
    ├── domains/worktree/merged.py             後片付けで記録を消す
    └── progress/
        ├── units_flow.py                      Order が外のファイルで開始を遅らせる
        ├── units_invoke.py                    Order へ読み手を渡す・ブランチ名の接頭辞の定数
        └── units_wait.py                      鍵の関数を移す・行に確かめの記録を足す
```

依存の向き: `ci_cli` → `ci_base_check` → `ci_base_record` → `git_merge`・`places`（保存先の表）。`progress/units_*` と `domains/worktree/merged` は `ci_base_record` だけを読み、`ci_base_check`（コマンドの入口）を読まない。`ci_base_record` は `git_merge` を読まず、古い組の判定には渡された `Git` を使う。循環は無い。

分け方の理由: 記録を読む側（ユニットを流す処理・`units wait`・後片付け）と書く側（確かめ）は、同じ記録の形を使う。そこで記録の部分を `ci_base_record` に分け、読む側がコマンドの入口を読まずに済むようにした（決定 7、設計書の「構成要素」の `ndf progress units wait`・ユニットを流す処理の行）。`git_merge` には merge-tree の呼び出しだけを足し、記録と判定は持たせない（責務を 1 つにするため。決定 1）。`ci_cli.py`（988 行）と `units_invoke.py`（996 行）は行数の上限に近いので、増やす行は `ci_cli.py` で 8 行以内、`units_invoke.py` で 2 行以内にし、残りは新設のモジュールへ置く。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/adapters/git_merge.py` | 変更 | 一時の置き場で merge-tree を打つ | `git_parse` | `Scratch`（新設）・モジュール | `scratch_env`・`scratch_repo`・`Scratch.run`・`merge_check`・`_read_merge_tree`（新設）。`merged_tree`（読み取りを共有するだけ） |
| `plugins/ndf/src/ndf/ci_base_record.py` | 新設 | 確かめの記録の保存先・更新・古い組の判定 | `places`・`limits`・`git`・`filelock` | `Pair`・`CheckField`・`OutsideField`・`Record`・モジュール | `branch_key`・`record_path`・`read_record`・`put_check`・`put_outside`・`is_older`・`remove_record`・`outside_files`・`row_fields` |
| `plugins/ndf/src/ndf/ci_base_check.py` | 新設 | 一巡とユニットのプランの 1 回の確かめ | `ci_base_record`・`git_merge`・`github`・`queue_decide` | モジュール | `add_base_check`・`run_check`・`sweep_after_merge`・`attach_sweep`・`_worktree_state`・`_checked`・`_driver_involved`・`_merge_clean`・`_merge_in_worktree`・`_outside_of`・`_unit_rows`・`_fetch_units` |
| `plugins/ndf/src/ndf/adapters/github.py` | 変更 | マージ先を指した開いた PR の head の一覧を読む | `github_pulls` | `GitHub` | `open_head_rows`（新設）・`open_heads`（`open_head_rows` から導く。結果は同じ） |
| `plugins/ndf/src/ndf/adapters/ci.py` | 変更 | PR の HEAD が追いつくまで衝突を判定しない | — | `NoChecks` | `NoChecks.behind`（欄）・`NoChecks.__call__` |
| `plugins/ndf/src/ndf/ci_cli.py` | 変更 | merge の後に一巡を呼ぶ・watch に追いつきの判定を渡す | `ci_base_check` | `HeadReader`・モジュール | `HeadReader.behind`（新設）・`_merged`・`_watch`・`_parser` |
| `plugins/ndf/src/ndf/core/plan/queue_decide.py` | 変更 | 変えたファイルが触る範囲の中にあるかを判定する | — | モジュール | `within`（新設） |
| `plugins/ndf/src/ndf/domains/worktree/merged.py` | 変更 | ユニットのブランチを消すときに記録も消す | `ci_base_record` | モジュール | `_delete_branch`（呼ぶ 1 行を足す） |
| `plugins/ndf/src/ndf/progress/units_flow.py` | 変更 | 外のファイルを変えたユニットの反映まで、重なる未開始のユニットを待たせる | `ci_base_record`・`queue_decide` | `Order` | `Order.__init__`・`Order.next`・`Order.waiting`・`Order._delayer`（新設）・`outside_reader`（新設）・`_Flow.fill` |
| `plugins/ndf/src/ndf/progress/units_invoke.py` | 変更 | `Order` へ読み手を渡す | `units_flow`・`ci_base_record` | モジュール | `Order(...)` の呼び出し・ブランチ名の組み立て（接頭辞の定数を使う） |
| `plugins/ndf/src/ndf/progress/units_wait.py` | 変更 | 鍵の関数を共通の場所へ移し、行に確かめの記録を足す | `ci_base_record` | モジュール | `_branch_key`（削除）・`unit_rows` |
| `plugins/ndf/contracts/templates/impl.json`・`parts/steps.json`・`worker/kinds.json`・`domains/locations.json`・`limits/base-check.record-lock.json` | 変更・新設 | 確かめのステップと保存先・上限・入力を宣言する | — | 設定 | 関数は無い |

## 設定を持たない置き場での merge-tree

満たす決定: 決定 1、決定 6、受け入れ条件 7・8・9

分け方の理由: 環境の組み立て（`scratch_env`）は、親の環境を引き継がないことをテストで直接縛るため、一時のディレクトリを作る処理（`scratch_repo`）から分けた。`merged_tree` は使わない。`git_isolated.isolated_env` は親の環境を引き継ぎ（`**base`）、新しいオブジェクトを一時の置き場にだけ書くので、決定 1 の 2 つの条件（親の環境を引き継がない・元のリポジトリへ書く）を満たさないためである。`Git.run_bytes` も `os.environ` の上に値を足すだけで外せないので、`Scratch.run` が `subprocess.run` を直接呼ぶ。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `scratch_env` | `adapters/git_merge.py` | 新設 | `(home: Path, repo: Path, objects: Path) -> dict[str, str]` | 決定 1 の表の 6 つの環境変数（`PATH`・`HOME`・`GIT_CONFIG_GLOBAL`・`GIT_CONFIG_NOSYSTEM`・`GIT_DIR`・`GIT_OBJECT_DIRECTORY`）だけを返す。`PATH` は親の値、ほかは固定値か引数 |
| `scratch_repo` | `adapters/git_merge.py` | 新設 | `(objects: Path, id_length: int = 40) -> Iterator[Scratch]`（`contextmanager`） | 一時のディレクトリに bare リポジトリを作って `Scratch` を渡し、抜けたら消す |
| `Scratch.run` | `adapters/git_merge.py` | 新設 | `(self, *args: str, codes: Sequence[int] = (0,)) -> bytes` | 組み立てた環境で git を 1 回起動し、標準出力を返す |
| `merge_check` | `adapters/git_merge.py` | 新設 | `(scratch: Scratch, unit: str, base: str) -> tuple[str, tuple[str, ...]]` | `--attr-source=<unit>` 付きで `unit` と `base`（どちらも SHA）をこの順に merge-tree し、ツリーと衝突したファイルを返す |
| `_read_merge_tree` | `adapters/git_merge.py` | 新設 | `(raw: bytes, ours: str, theirs: str) -> tuple[str, tuple[str, ...]]` | `merge-tree -z` の出力を、ツリーの ID と衝突したファイルへ分ける。`merged_tree` と共有する |

- `Scratch` は `NamedTuple`（`root: Path`・`env: Mapping[str, str]`）で、`run` の作業ディレクトリは `root`。
- `scratch_repo`
  - 事前条件: `objects` は元のリポジトリのオブジェクトの置き場（`Git.common_dir() / "objects"`）。`id_length` は SHA-256 のリポジトリで 64（`git_isolated.isolated_env` と同じ区別）。
  - 事後条件: bare リポジトリの設定は `git init --bare` の既定のまま。親の `GIT_CONFIG_COUNT`・`GIT_CONFIG_PARAMETERS`・`GIT_DIR`・`GIT_WORK_TREE`・`GIT_INDEX_FILE`・`GIT_ALTERNATE_OBJECT_DIRECTORIES` は子へ渡らない。
  - 副作用: 一時のディレクトリを作って消す。`git init` を 1 回起動する。
- `merge_check`
  - 事前条件: `unit`・`base` は元のリポジトリに取得済みの SHA。git 2.40 以降。
  - 事後条件: 新しいツリーと blob が元のリポジトリのオブジェクトの置き場にある（`GIT_OBJECT_DIRECTORY`）。作業場所と index は変わらない。
  - 副作用: オブジェクトを元のリポジトリへ書く。到達できないまま残り、通常のガベージコレクションが消す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `scratch_repo` | 一時のディレクトリ・`git init` の失敗 | 容量不足・権限 | `scratch_repo` | `GitError` を上げる | 呼び元が「確かめられない」と理由に書く（`ndf ci merge` の `status` は変えず、確かめのステップは 0） | 一時のディレクトリは `finally` で消す。再実行できる |
| `merge_check` | git 2.38・2.39 | `--attr-source` を知らず終了コード 129 | `Scratch.run` が `codes=(0, 1)` の外を `GitError` にする | `GitError`（メッセージに `git version` を含める） | 同上 | 再実行できる（git を上げるまで同じ） |
| `merge_check` | ツリーが出ない | 終了コード 1 が衝突でなく解決できない参照 | `_read_merge_tree` が `FULL_SHA` で見分ける | `GitError` | 同上 | 再実行できる |
| `Scratch.run` | git を起動できない | `PATH` に git が無い | `OSError` | `GitError` | 同上 | 再実行できる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `scratch_env`・`scratch_repo` | `git_isolated.isolated_env`・`Git.isolated` | 読んだ。`isolated_env` は `**base` で親の環境を引き継ぎ、`GIT_OBJECT_DIRECTORY` を一時の置き場にする | 使えない（決定 1 の条件に合わない）。`id_length` の扱いだけ合わせる |
| `Scratch.run` | `Git.run_bytes`・`git._launch` | 読んだ。`_launch` は `os.environ` の上に `env` を足す | 使えない（親の環境を外せない）。`git.py` は 1000 行で足せない |
| `merge_check` | `git_merge.merged_tree` | 読んだ。`--attr-source` を付ける口が無く、`Git.run_bytes` を使う | 出力の読み取り（`_read_merge_tree`）だけ共有する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `scratch_env` | 6 つのキーだけを返し、`HOME` は一時のディレクトリ | 親が `GIT_CONFIG_COUNT`・`GIT_DIR` を持つ環境で呼んでも、返す辞書に入らない | — |
| `scratch_repo` | 抜けるとディレクトリが無い | SHA-256 のリポジトリで `id_length=64` の bare を作る | `git init` の失敗で `GitError` |
| `merge_check` | 一時のリポジトリで衝突の無い組はツリーを返し、そのツリーを元のリポジトリの `git cat-file -e` が読める。衝突のある組は衝突したファイルを返す | 作業場所にドライバ `true` と `merge.renames=false` を設定しても同じ。親が `GIT_CONFIG_COUNT` でドライバを渡しても同じ。`.gitattributes` の `merge=union` で、ユニットの作業場所の `git merge` と同じツリーになる | 存在しない SHA は `GitError`。`--attr-source` を知らない git の代わりに、終了コード 129 を返す偽の `git` で `GitError`（バージョンを含む） |

## 確かめの記録

満たす決定: 決定 4（同じ組の再利用）、決定 7、決定 8（外の欄）、受け入れ条件 1・12

分け方の理由: 設計書の決定 7 のとおり、記録は 2 つの欄（確かめの欄・外の欄）を別々に更新する。欄ごとの書き込みは `put_check`・`put_outside` に分け、読んで書き戻す処理（ロックと置き換え）は 1 つの内部関数（`_update`）にまとめる。古い組の判定（`is_older`）だけが git を使うので、記録の読み書きから分け、`Git` を引数で受ける（テストで偽の履歴を渡せるようにするため）。結果の 3 つの値は文字列の定数にして記録へそのまま書く（一巡・確かめのステップ・`units wait` が同じ値で読む）。再利用の条件（詳細設計で決めた）: 組が記録と同じでも、結果が衝突なしで、マージ先がまだ HEAD に入っていないときは再利用しない（マージに使うツリーを記録に持たせないため）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `branch_key` | `ci_base_record.py` | 変更（`units_wait._branch_key` を移す） | `(branch: str) -> str` | ブランチ名全体の SHA-256 の先頭 16 文字を返す |
| `record_path` | `ci_base_record.py` | 新設 | `(cwd: Path, repo: str, branch: str) -> Path` | `<行 base-check の保存先>/<所有者>__<名前>/<鍵>.json` のパスを返す（ファイルは作らない） |
| `read_record` | `ci_base_record.py` | 新設 | `(path: Path) -> Record` | 記録を読む。無い・読めない・形が違うときは空の `Record` を返す |
| `put_check` | `ci_base_record.py` | 新設 | `(path: Path, branch: str, field: CheckField, g: Git) -> bool` | 確かめの欄を書いて真を返す。記録の組のほうが新しければ書かず偽を返す |
| `put_outside` | `ci_base_record.py` | 新設 | `(path: Path, branch: str, field: OutsideField) -> None` | 外の欄を書く。確かめの欄は読んだまま書き戻す |
| `is_older` | `ci_base_record.py` | 新設 | `(g: Git, held: Pair, new: Pair) -> bool` | `new` が `held` より古いかを `git merge-base --is-ancestor` で判定する |
| `remove_record` | `ci_base_record.py` | 新設 | `(cwd: Path, repo: str, branch: str) -> None` | 記録を消す。無ければ何もしない |
| `outside_files` | `ci_base_record.py` | 新設 | `(path: Path) -> tuple[str, ...]` | 外の欄の「触る範囲の外のファイル」を返す（欄が無ければ空） |
| `row_fields` | `ci_base_record.py` | 新設 | `(rec: Record) -> dict[str, Any]` | `units wait` の行へ足す `base_check`・`outside` を作る（記録が空なら空の辞書） |
| `_update` | `ci_base_record.py` | 新設 | `(path: Path, change: Callable[[Record], Optional[Record]]) -> bool` | ロックを取り、読んだ記録を `change` に渡し、返った記録を一時ファイルから置き換えて書き、書いたら真を返す。`change` が None を返せば書かず偽を返す。ロックを待ち切れないときと書き込みの失敗は例外（`filelock.Timeout`・`OSError`）のまま上げる |

- 型: `Pair(base: str, unit: str)`、`CheckField(at: float, pair: Pair, result: str, files: tuple[str, ...], reason: str)`、`OutsideField(unit: str, files: tuple[str, ...], reason: str)`、`Record(branch: str, check: Optional[CheckField], outside: Optional[OutsideField])`。すべて `NamedTuple`。
- 定数: `CLEAN = "clean"`・`CONFLICT = "conflict"`・`UNKNOWN = "unknown"`（結果）、`UNIT_INFIX = "-u"`（ユニットのブランチ名は `<スプリントブランチ>-u<課題>-<ダイジェスト>`。`units_invoke.py:373` の組み立てがこの定数を使う）。
- `record_path`
  - 事前条件: `cwd` は同じリポジトリの worktree のどれか。`repo` は `<所有者>/<名前>`。
  - 事後条件: どの worktree から呼んでも同じパス（保存先の行の起点がメインディレクトリ（`root: main`）のため）。
- `put_check`
  - 事前条件: `field.pair` の 2 つは完全な SHA。
  - 事後条件: 書いたとき、外の欄は書く前と同じ。記録のマージ先がこの組のマージ先の子孫であるか、マージ先が同じで記録のユニットの SHA がこの組のユニットの子孫なら、書かない。
  - 副作用: ロックファイル（同じフォルダの `.lock`）と記録のファイルを書く。`git merge-base --is-ancestor` を 1〜2 回起動する。
- `put_outside`: 副作用はロックと記録のファイル。git を起動しない（一巡は外の欄を書かないので、組を見る必要が無い）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_record` | JSON が壊れている・形が違う | 書き込み中の中断・手での編集 | `read_record` | 空の `Record` として扱う（記録は使い捨ての写しで、次の確かめが書き直す） | 無し | 次の確かめが書き直す |
| `_update` | ロックを待ち切れない | 別のプロセスが保持し続ける | `filelock.Timeout` | 上げ直す。呼び元（`run_check`・`sweep_after_merge`）が受けて、理由を `warnings` に足して進む | `warnings` に「確かめの記録を書けない」。確かめのステップは確かめの結果で決まる終了コード、一巡は `status` を変えない | 再実行できる |
| `_update` | 書き込みに失敗する | 容量不足・権限 | `OSError` | 同上 | 同上 | 一時ファイルを消して再実行できる |
| `is_older` | git が失敗する | 祖先関係を読めない（SHA が手元に無い） | `GitError` | 古くないとみなして書く（取得した直後の組なので、読めないのは例外的な状況） | 無し | 再実行できる |
| `remove_record` | 消せない | 権限 | `OSError` | 無視する（ブランチの後片付けを止めない） | 無し | 再実行できる |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 一巡（`ndf ci merge` の中）・ユニットのプランの確かめのステップ・`units wait` の読み取り | 同じブランチの記録のファイル | 書く側は `_update` が `FileLock`（同じフォルダの `.lock`）を取り、一時ファイルから `os.replace` で置き換える。読む側は錠を取らず、置き換えの前後どちらかの完全な内容を読む | 同じ組で 2 回書いても記録は同じ。中断しても、置き換えの前は前の記録が残る。待つ上限は `limits.seconds("base-check.record-lock")`（既定 30 秒。記録 1 件の読み書きは数十 ms で終わる） |

理由: 錠は `domains/worktree/mainlock.py` と同じ `FileLock` と `limits` の形にそろえた。読む側が錠を取らないのは、ユニットを流す処理が `Order.next` のたびに読むので、書き込みで待たせないためである。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 記録の置き場 | 保存先の表の行 | `contracts/domains/locations.json` の行 `base-check` | `root: main`・`path: .ndf/var/base-check`・`tracked: false`・`class: machine`（決定 7） |
| ロックを待つ上限 | 設定値 | `contracts/limits/base-check.record-lock.json` | `seconds: 30`、`read_by: ["ndf.ci_base_record"]` |
| `CLEAN`・`CONFLICT`・`UNKNOWN`・`UNIT_INFIX` | 定数 | `ci_base_record.py` | 上の定数の節 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `record_path` | `places.resolve`・`places.prepare` | `grep -n 'def ' src/ndf/core/places.py` | 使う（`prepare("base-check", cwd)` でフォルダを作り、無視の行も足す） |
| `_update` | `mainlock.held`・`filelock.FileLock`・`os.replace` の書き込み | `grep -rn 'FileLock\|os.replace' src/ndf` | `FileLock` を使う。置き換えの書き込みは `domains/backlog/state.py` と同じ形を自分で持つ（共通の関数が無い） |
| `is_older` | `Git.is_ancestor` | 読んだ | 使う |
| `branch_key` | `units_wait._branch_key` | 読んだ | 移す（3 か所の呼び元を差し替える） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `branch_key` | `design/5214-ndf-cli-u1` が `8ad5168e920843e6` | `a/b` と `a__b` が別の鍵 | — |
| `put_check`・`put_outside` | 欄ごとに書き、ほかの欄が残る。外の欄を書いた後に確かめの欄を書いても外の欄が残る | 遅く終わった古い組（マージ先が祖先・ユニットが祖先）は書かない。同じマージ先で新しいユニットの SHA は書く | ロックを保持した別のスレッドがいて待ち切れないとき、書かずに `filelock.Timeout` を上げる。壊れた JSON は空の記録として上書きされる |
| `is_older` | 一時のリポジトリの祖先・子孫・無関係の 3 組 | 同じ SHA の組は古くない | 手元に無い SHA で `GitError` を古くないと扱う |
| `remove_record` | 書いた記録が消える | 無い記録は何もしない | 権限の無いフォルダで例外にしない |
| `row_fields` | 確かめの欄と外の欄があれば `base_check`・`outside` を返す | 空の記録は空の辞書 | — |

## マージ先の確かめ

満たす決定: 決定 2・3・4・5・6・8、受け入れ条件 1〜6・9〜12

分け方の理由: 入口は 2 つ（一巡・ユニットのプランの 1 回）で、確かめ自体（`_checked`）と記録の書き込みを共通にする。作業場所を書き換える処理は、ユニットのプランの 1 回の側だけに置き（決定 3、不変条件 I3）、一巡の関数（`sweep_after_merge`・`_fetch_units`・`_unit_rows`）には `Git` の書き換え操作を 1 つも持たせない。マージの作り方は、確かめたツリーを使う `_merge_clean` と、作業場所の設定を読む `_merge_in_worktree` の 2 つに分ける（決定 5 の 2 と 4）。判定（`_worktree_state`・`_driver_involved`）は副作用を持たない関数にして、分岐の表をテストで縛る。サブコマンドの引数は `ci_queue_check.add_queue_check` と同じ形（`add_base_check(sub, hub_of)`）で登録する。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `add_base_check` | `ci_base_check.py` | 新設 | `(sub: Any, hub_of: Callable[[Namespace], GitHub]) -> None` | `ndf ci base-check` を登録する。`--branch` を渡せばユニットのプランの 1 回、渡さなければ一巡（`--repo`・`--base`） |
| `run_check` | `ci_base_check.py` | 新設 | `(args: Namespace) -> dict` | 決定 4・5 のユニットのプランの 1 回。終了コードは結果 JSON の `status` と `cause` で返す |
| `sweep_after_merge` | `ci_base_check.py` | 新設 | `(hub: GitHub, g: Git, base: str) -> Sweep` | マージ先 `base` へ出している開いたユニットの PR すべてを確かめて記録し、`items` と `warnings` を返す。例外を上げない |
| `attach_sweep` | `ci_base_check.py` | 新設 | `(out: dict, sweep: Sweep) -> dict` | `ndf ci merge` の結果 JSON へ `kind: "base_check"` の項目と `warnings` を足す。`status` と既存の項目は変えない |
| `_worktree_state` | `ci_base_check.py` | 新設 | `(g: Git) -> str` | `"merging"`（`MERGE_HEAD` あり）・`"dirty"`（追跡するファイルに未コミットの変更あり）・`"clean"` を返す |
| `_checked` | `ci_base_check.py` | 新設 | `(g: Git, scratch: Scratch, path: Path, branch: str, pair: Pair) -> CheckField` | 記録の組が同じなら記録の結果を使い、違えば `merge_check` で確かめて `put_check` に書く |
| `_driver_involved` | `ci_base_check.py` | 新設 | `(g: Git, base_sha: str, unit: str) -> bool` | 両側が変えたファイルに、作業場所の独自のドライバ（`merge.<名前>.driver`）か `merge.default` の `text` 以外が使われるかを、決定 5 の 1〜3 で判定する |
| `_merge_clean` | `ci_base_check.py` | 新設 | `(g: Git, tree: str, base_sha: str) -> bool` | `commit-tree <tree> -p HEAD -p <base_sha>` でマージのコミットを作り、`git merge --ff-only` で進める。進んだら真 |
| `_merge_in_worktree` | `ci_base_check.py` | 新設 | `(g: Git, base_sha: str) -> tuple[str, tuple[str, ...]]` | `git merge --no-commit --no-ff` を打ち、`"started"`（衝突なし）・`"conflict"`・`"refused"`（マージが始まらない）と、`git diff --name-only --diff-filter=U -z` の衝突したファイルを返す |
| `_outside_of` | `ci_base_check.py` | 新設 | `(g: Git, base_sha: str, touches: Sequence[str]) -> tuple[str, ...]` | `Git.changed_files(base_sha, "HEAD")` のうち、触る範囲の外のファイルを返す。`touches` が空なら空 |
| `_fetch_units` | `ci_base_check.py` | 新設 | `(g: Git, remote: str, base: str, branches: Sequence[str]) -> tuple[Optional[str], dict[str, str]]` | マージ先と対象の head を 1 回の `git fetch` で取り、マージ先の SHA と、ブランチごとの取得した SHA を返す |
| `_unit_rows` | `ci_base_check.py` | 新設 | `(hub: GitHub, base: str) -> list[HeadRow]` | `open_head_rows(base)` のうち、同じリポジトリの head で、ブランチ名が `<base>-u` で始まるものを返す |
| `open_head_rows` | `adapters/github.py` | 新設 | `(self, base: str) -> list[HeadRow]` | `base` 宛ての開いた PR を REST の一覧で読み、番号・head のブランチ・head の SHA・同じリポジトリの head かを返す |
| `within` | `queue_decide.py` | 新設 | `(changed: str, touches: Sequence[str]) -> bool` | 変えたファイル `changed` が触る範囲の値のどれかの中にあるか。ファイルは同じパス、ディレクトリはその下、シンボルはファイルの部分が同じ（決定 8 の表） |

- `Sweep` は `NamedTuple`（`items: list[dict]`・`warnings: list[str]`）、`HeadRow` は `NamedTuple`（`number: int`・`ref: str`・`sha: str`・`same_repo: bool`）。
- 責務か失敗の扱いを変える既存の関数: `ci_cli._merged`（`outcome.merged` のとき `attach_sweep` を呼ぶ）、`GitHub.open_heads`（`open_head_rows` から導く。返す値は同じ）。ほかの呼び出しは引数を足すだけなので、モジュールマップに名前だけ置く。
- 呼ぶ側の決め方（詳細設計で決めた）: `_unit_rows` は、同じリポジトリかを `github_pulls.head_in_repo` で見分ける（REST の head のリポジトリが null の消されたフォークも偽にする）。これは、`ndf ci merge` が今フォークを見分ける形（`Pull.cross_repository`）と同じ判定である。
- `run_check`
  - 事前条件: 作業場所のブランチがユニットのブランチ（`--branch`）。`--remote`・`--base` は取得できる名前。
  - 事後条件: 終了コード 0 で返ったとき、作業場所は書き換わっていないか、HEAD がマージ先の SHA を親に持つマージのコミットに進んでいる（`metrics.merged` が真のときだけ）。終了コード 1 のとき、作業場所に衝突が展開されコミットされていない（マージのコミットがフックで拒まれたときは、結果が index に残りコミットされていない）。終了コード 2 のとき、作業場所と index は変わっていない。
  - 副作用: `git fetch`・`git rev-parse`・`git status`・`git diff` を起動する。記録の確かめの欄と外の欄を書く。`--out` に結果 JSON を書く。
- `sweep_after_merge`
  - 事前条件: 打った作業ディレクトリが、マージした PR のリポジトリの clone（`g.remote_repo()` が `hub.repo` と同じ）。
  - 事後条件: 作業場所・ブランチ・index を書き換えない。
  - 副作用: `git ls-remote`（1 回）・GitHub の一覧（1 回）・`git fetch`（1 回）・一時の置き場の作成（1 回）・ユニットごとの `merge_check` と記録の書き込み。
- `_driver_involved`
  - 副作用: `git config --get-regexp -z '^merge\.'`（1 回）。ドライバか `merge.default` があれば、`git diff --name-status -M -z` を 2 回と `git check-attr -z --stdin merge` を 1 回起動する。
  - 確かめた振る舞い（git 2.53.0）: `git config --get-regexp` は一致が無いと終了コード 1 を返す。`-z` の出力は `キー\n値\0` の繰り返しである。`check-attr -z --stdin merge` は `パス\0merge\0値\0` の三つ組を返し、値は名前・`set`・`unset`・`unspecified` である。`git diff --name-status -M -z` の改名は `R<類似度>\0元\0先\0` の形である。`git ls-remote` は一致が無くても終了コード 0 で、出力が空になる（`--exit-code` を付けたときだけ 2）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `run_check` | 終わっていないマージが残っている | 利用者の手のマージ・修正担当の途中の停止 | `_worktree_state` が `"merging"` | 止める。作業場所と index を残し、記録に理由を書く | 結果 JSON の `cause.kind` が `precondition`、理由は「作業場所に終わっていないマージがある。`git commit` で終えるか `git merge --abort` で取り消してから再開する」。終了コード 2 | 利用者が終えるか取り消した後、同じ回でも新しい回でも再実行できる |
| `run_check` | 未コミットの変更がある | worker の作業の途中・手の編集 | `_worktree_state` が `"dirty"` | 確かめと記録だけをして、作業場所を書き換えず 0 で進む | `warnings` に理由。0 | 再実行できる |
| `run_check` | `git fetch` の失敗・merge-tree の失敗 | 通信・git が古い | `GitError` | 記録の結果を `UNKNOWN` にして 0 で進む（決定 6） | `warnings` に理由。0 | 再実行できる |
| `run_check` | `commit-tree`・`merge --ff-only` の失敗 | オブジェクトが無い・HEAD が動いた | `_merge_clean` が偽 | `UNKNOWN` に直して 0 で進む。作業場所は書き換わらない（`--ff-only` は進められなければ何もしない） | `warnings`。0 | 再実行できる |
| `run_check` | 記録を書けない | ロック・容量 | `filelock.Timeout`・`OSError` | 理由を `warnings` に足して進む | `warnings`。確かめの結果で決まる終了コード | 再実行できる |
| `_merge_in_worktree` | マージが始まらない | 追跡していないファイルの上書きなど | `refused` | 作業場所を変えず、記録を `UNKNOWN` にして 0（`metrics.merged` は偽） | `warnings`。0 | 再実行できる |
| `_merge_in_worktree` | `git commit --no-edit` がフックで拒まれる | `pre-commit` の失敗 | `run_check`（ドライバが関わる経路） | `MERGE_HEAD` と index を残し、拒まれた理由を記録に書き、修正担当へ渡す（決定 5 の表） | 終了コード 1、`metrics.merged` は偽 | 修正担当が終えるまで、次の確かめのステップは 2 で止まる |
| `sweep_after_merge` | clone の外・別のリポジトリ | `--repo` が clone と違う | `g.remote_repo()` と `hub.repo` の比較 | 確かめず、`items` に「確かめられない」（理由: 対象のリポジトリの clone が無い）を 1 件、`warnings` に足す。記録は書かない | `ndf ci merge` の `status` は変えない | 再実行は不要（ユニットのプランの確かめが同じ衝突を拾う） |
| `sweep_after_merge` | `git ls-remote`・GitHub の一覧・`git fetch` の失敗 | 通信・上限 | `GitError`・`GitHubError` | 対象の PR を `UNKNOWN` として記録し、`warnings` に足す | `status` は変えない | 再実行できる |
| `sweep_after_merge` | 取得した head の SHA が一覧の SHA と違う | 取得の間に push された | `_fetch_units` の比較 | その PR だけ `UNKNOWN`（理由: 取得の間に head が動いた） | `warnings` | 次の確かめが組を取り直す |
| `open_head_rows` | ページ数の上限 | PR が多すぎる | `GitHub.pages` の `GitHubError` | 例外を上げ、`sweep_after_merge` が受ける | `warnings` | 再実行できる |

理由: 確かめの失敗でマージの結果を変えない（決定 6）。ここで決めた扱いのうち、「`--ff-only` が進められなければ `UNKNOWN` に直して 0」は、HEAD がステップの間に動いたときに間違ったマージを残さないためである。

### 分岐の条件と結果

`run_check` が、確かめの結果と作業場所の状態から何をするか。上の行が先に当たる。

| 作業場所の状態 | 確かめの結果 | マージ先が HEAD に入っているか | ドライバが関わるか | することと終了コード |
| --- | --- | --- | --- | --- |
| `merging` | 何でも | 何でも | 何でも | 書き換えず 2（`precondition`） |
| `dirty` | 何でも | 何でも | 何でも | 書き換えず 0 |
| `clean` | `UNKNOWN` | — | — | 書き換えず 0 |
| `clean` | `CLEAN` | 入っている | — | 何もせず 0（`merged` は偽） |
| `clean` | `CLEAN` | 入っていない | 関わらない | `_merge_clean`。進めば 0（`merged` 真）、進めなければ `UNKNOWN` で 0 |
| `clean` | `CLEAN` | 入っていない | 関わる | `_merge_in_worktree`。衝突なしなら `git commit --no-edit`（成功で 0・`merged` 真、拒まれれば 1）。衝突は 1。始まらなければ `UNKNOWN` で 0 |
| `clean` | `CONFLICT` | 入っていない | — | `_merge_in_worktree`。衝突を作業場所に出して 1。始まらなければ `UNKNOWN` で 0 |

- 修正担当へ渡すファイル: 記録の衝突したファイルと、`_merge_in_worktree` が返した衝突したファイルの和集合（重複を除く）。
- 「ドライバが関わるか」を判定できないとき（`_driver_involved` が `GitError`）は、関わると扱う。これまでの `base-sync`（`git pull`）と同じ結果になる側へ倒すためである。
- 記録の結果の再利用: `pair` が記録の確かめの欄の組と同じで、かつ結果が `CLEAN` でないか、`CLEAN` でマージ先が HEAD に入っているときだけ、`merge_check` を打たない。結果が `CLEAN` でマージ先が入っていないときは、マージに使うツリーを記録に持たせないので打ち直す。
- 繰り返しの終わる条件: ユニットごとの確かめは、一巡で PR の数（`open_head_rows` のページ数に上限あり）を超えない。計算量は PR 数 N に対し merge-tree が N 回、`git fetch` と一時の置き場の作成が 1 回。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 対象のブランチ名の形 | 定数 | `ci_base_record.UNIT_INFIX` | `"-u"`（`<base>-u` で始まる） |
| 対象の下調べのパターン | 導出 | `_fetch_units`・`sweep_after_merge` | `refs/heads/<base>-u*`（`*` は `/` も含めて一致することを確かめた） |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 別のユニットのプランの確かめのステップ・一巡 | 元のリポジトリのオブジェクトの置き場 | 排他しない。merge-tree が書くのは内容で決まる ID のオブジェクトで、同じ内容なら同じ ID になるため | 同じ組で何度打っても同じツリー。中断しても到達できないオブジェクトが残るだけ |
| 同じユニットの worker と確かめのステップ | ユニットの作業場所 | プランのステップの切れ目でだけ書き換える（決定 3）。未コミットの変更があれば書き換えない（I4） | 打ち直しても同じ判定になる |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `run_check` | 結果 JSON（`metrics.record`・`metrics.merged`・`metrics.result`）と、衝突・外のファイル・確かめられない理由の `warnings` | `--out` の結果 JSON（標準出力にも同じ） | 認証の値・環境変数の値 |
| `attach_sweep` | PR ごとの `kind: "base_check"` の項目（番号・ブランチ・結果・衝突したファイル・理由） | `ndf ci merge` の結果 JSON | 同上 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `add_base_check` | `ci_queue_check.add_queue_check` | 読んだ | 同じ登録の形を使う |
| `run_check`・`_worktree_state` | `Git.attempt`・`Git.rev_parse` | 読んだ | 使う（`MERGE_HEAD` は `rev-parse -q --verify MERGE_HEAD` の終了コード 1 で無いと読む） |
| `_merge_clean` | `Git.merge_ff` | 読んだ | 使う（`commit-tree` だけ新しく呼ぶ） |
| `_outside_of` | `Git.changed_files` | 読んだ（`-z` で読む） | 使う |
| `_unit_rows`・`open_head_rows` | `GitHub.open_heads`・`github_pulls.head_in_repo` | 読んだ | `open_heads` は同じ一覧を読むので、`open_head_rows` から導く。`head_in_repo` を使う |
| `_fetch_units` | `git.tracking_refspec` | 読んだ | 使う（取得先を追跡ブランチの参照にして、SHA を `rev-parse` で読む） |
| `sweep_after_merge` | `Git.remote_repo` | 読んだ | 使う |
| `within` | `queue_decide.contains`・`overlaps` | 読んだ。キューが 2 本のプランを同時に流せるかの判定で、ディレクトリの値はどれとも重ならないと扱う（#1811） | 使えない（ここで知りたい「変えたファイルが触る範囲の中にあるか」と意味が違う）。`declares_dir`・`file_of`・`split_symbol`・`_norm` は使う |
| `_driver_involved` | `git config`・`check-attr` を呼ぶ既存の関数 | `grep -rn 'check-attr\|get-regexp' src/ndf` | 無い。新しく書く |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `run_check` | 分岐の表の 7 行を、一時のリポジトリで 1 行ずつ通す。マージのコミットは親が 2 つで、前の HEAD が祖先に残る | 同じ組が続く 2 回目は merge-tree を打たない（打つ回数を数える）。ドライバ `true`＋`merge.renames=false` で確かめに出ない衝突が作業場所に出て、修正担当へ渡すファイルに両方が入る | 終わっていないマージで 2 とし、作業場所と index が変わらない。フック（`pre-commit` が失敗）で拒まれて 1・`merged` 偽。取得失敗で `UNKNOWN` の 0 |
| `sweep_after_merge` | ユニットの PR が 2 本のとき、`git fetch` が 1 回、記録が 2 件、`items` が 2 件 | ユニットのブランチが 0 本なら GitHub の一覧を呼ばない。マージ済み・閉じた PR・フォークの同名ブランチを選ばない | clone の外では記録を書かず「確かめられない」を 1 件。取得中に head が動いた PR だけ `UNKNOWN`。例外を上げない |
| `_driver_involved` | 属性 `merge=lockdrv` のファイルを両側が変えると真。片側だけなら偽 | 改名（`old`→`new`、`old` の内容変更）・日本語のパス・`merge.default` の上書き（一覧の最後の値）・`-merge` のファイル・`merge.default=text` | `git config` の一致が無い（終了コード 1）を空として扱う。`GitError` は真 |
| `_outside_of` | 触る範囲の外のファイルだけを返す | ディレクトリ `a/`・シンボル `a/b.py::f`・空の `touches`（空を返す） | 差分を読めないとき空にして理由を記録に書く |
| `within` | ファイル・ディレクトリ・シンボルの 3 形 | 根のディレクトリ（`/`）はすべてを含む。`a/` は `a/x.py` を含み `ab/x.py` を含まない | — |
| `attach_sweep` | `items` と `warnings` を足し、`status` は変えない | 一巡が空なら何も足さない | — |

## ユニットのプランと契約の宣言

満たす決定: 決定 4・5・7・9、受け入れ条件 5・6・16

分け方の理由: ステップの並びは設定で、関数を持たない。置き換える今の `base-merge`・`base-fetch` の役割は、設計書の決定 4 にある。戻り先は設計書の「処理の流れ」の表の「マージのコミットを作ったときに戻る先」どおりにする。プランが次のステップを選ぶ手段は、終了コードから原因へ、原因から次のステップへ進める形（`exit_cause`・`on_cause`）しか無い。そのため、`ndf ci base-check` の結果で push の経路へ戻る形は次のように実現する。設計書の「マージのコミットを作ったことは `metrics.merged` で返す」を受け、確かめのステップの直後の小さなステップ（部品 `base-merged`）が `--out` の結果 JSON を読み、終了コード 1 の原因 `merged` に変える。終了コード 0 は「進む」のまま（設計書の入出力のコントラクト）。

| 置く場所（確かめのステップの直後に来るステップ） | 確かめのステップ | マージしたときの戻り先 | 衝突のとき | 修正担当の後 |
| --- | --- | --- | --- | --- |
| 最初の push（`base-merge` を置き換える） | `base-check` | `lint` | `fix-base` | `lint` |
| `ci-before-review`（`conflict-check` の後） | `base-check-before-ci` | `lint`（`push`→`pr`→`conflict-check`→この場所の順に通る） | `fix-base` | `lint` |
| `review`（`base-fetch` を置き換える） | `base-check-review` | `lint` | `fix-base` | `lint` |
| `push-reviewed`（`lint-reviewed` の後） | `base-check-reviewed` | `lint-reviewed` | `fix-base-reviewed` | `lint-reviewed` |
| `ci`（レビューの後。`review-head` の後） | `base-check-ci` | `lint-reviewed` | `fix-base-reviewed` | `lint-reviewed` |
| `push-fixed`（`lint-fixed` の後） | `base-check-fixed` | `lint-fixed` | `fix-base-fixed` | `lint-fixed` |

- 部品 `base-check`（`steps.json`）: `run` は `ndf ci base-check --branch {{branch}} --base {{base}} --remote {{remote}} --touches <プランの値 touches> --out {state_dir}/base-check.json`、`exit_cause` は `{"1": "base_conflict", "2": "precondition"}`、`on_cause` は `{"base_conflict": "fix-base"}`、`next` は直後の `base-merged-*`。
- 部品 `base-merged`: `run` は `python3 -c` で `{state_dir}/base-check.json` の `metrics.merged` が真なら終了コード 1 を返し、`exit_cause` は `{"1": "merged"}`、`on_cause` の `merged` を上の「マージしたときの戻り先」にする。結果 JSON を読めなければ 0 で進む（確かめのステップが書かなかった・壊れたときは、マージしていないのと同じ）。
- 3 つの `fix-base`: `fix-base-reviewed`・`fix-base-fixed` は、既存の部品 `fix-base` の `use` に `id` と `next` を変えて足す。ステップの `next` を場所ごとにそろえるのは、修正担当がマージのコミットを作った後に、その場所の push の経路へ戻すためである（既存の `fix-base` の `next` は `lint` のまま）。
- `base-sync` と `ci`・`conflict-check` の `base_conflict`→`base-sync` の経路は変えない（GitHub の判定は最終の判定として残す。不変条件 I6）。
- `conflict-check`（`impl.json` の `run` と `steps.json` の部品）: `gh pr view` を `--json mergeStateStatus,headRefOid` に変え、`headRefOid` が `git rev-parse HEAD` と違えば判定せずに 0 で終える。`DIRTY` のときだけ終了コード 1（`base_conflict`）。`BLOCKED`・`BEHIND` を衝突と扱わない（受け入れ条件 16。今は縛るテストが無いので足す）。
- `kinds.json` の `fix-base`: `optional_inputs` に `base_check`（`{state_dir}/base-check.json` のパス）を足し、`summary` を「衝突を解き…。入力 `base_check` があれば、その `metrics.record` が指す確かめの記録の衝突したファイルを読んでから解く。作業場所に衝突のマーカーが無いファイルも、記録に載っていれば両側の変更が残っているかを確かめる」に変える。`base_check` が無い（ほかのテンプレートの `fix-base`）ときは今の振る舞いのまま。
- `locations.json`: 行 `base-check`（`root: main`・`path: .ndf/var/base-check`・`tracked: false`・`class: machine`）。

実装の最初に確かめること（設計書の決定に無い、仕組みの読み方）:

- `fix-base` の `base_check` を worker の起動指示へ差し込む方法（`kinds.json` の `inputs`・`optional_inputs` が読む値の出所）。
- `--touches` に渡すプランの値の名前（`impl.json` が `touches` をどの名前で持つか）。

## 外のファイルで開始を遅らせる処理

満たす決定: 決定 8、受け入れ条件 12・13、不変条件 I5

分け方の理由: 設計書の決定 8 のとおり、待ちの状態を `Order` の中に持たず、`Order.next` のたびに記録の外の欄を読み直して決める（起動し直しても同じ判定になる）。外の欄を読む部分は `Order` の外（`units_flow.outside_reader`）で作って渡す（`Order` に記録の読み書きを知らせず、テストで偽の読み手を渡せるようにする）。`Order` には属性 `outside`（前の起動でマージ済みのユニット）が既にあるので、新しい引数と属性は `beyond` と呼ぶ。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Order.__init__` | `units_flow.py` | 変更 | `(self, units, merged, chained, beyond: Callable[[str], Sequence[str]] = lambda key: ()) -> None` | ユニットのキーから、そのユニットが触る範囲の外で変えたファイルを返す読み手を受ける（既定は常に空） |
| `Order.next` | `units_flow.py` | 変更 | `(self, running, held, failed: Collection[str] = ()) -> Optional[str]` | 候補から `_delayer` が相手を返すユニットを外す。`failed` は止まりが確定したユニットのキー |
| `Order.waiting` | `units_flow.py` | 変更 | `(self, failed, halted) -> tuple[tuple[Unit, str], ...]` | 外のファイルで待たせているユニットに理由「ユニット <名前> が触る範囲の外で <ファイル> を変えたので、その反映を待つ」を返す |
| `Order._delayer` | `units_flow.py` | 新設 | `(self, key: str, failed: Collection[str]) -> Optional[tuple[str, str]]` | ユニット `key` を待たせているユニットのキーとファイルを返す。無ければ None |
| `outside_reader` | `units_flow.py` | 新設 | `(cwd: Path, repo: str, branches: Mapping[str, str]) -> Callable[[str], tuple[str, ...]]` | キーからブランチ名を引き、`ci_base_record.outside_files(record_path(...))` を読む関数を返す |
| `_Flow.fill` | `units_flow.py` | 変更 | （シグネチャは同じ） | `order.next` に `self.failures` のキーを渡す |

- `_delayer(key, failed)`: 待たせる側は「始めた（`started`）が、まだ反映していない（`taken` に無い）ユニット」から、前の起動でマージ済みのユニット（`outside`）と `failed` を除いたもの。そのユニットの `beyond` が返したファイルのうち、`key` のユニットの `touches` の中にある（`queue_decide.within`）ものが 1 つでもあれば、そのユニットとファイルを返す。`key` のユニットの `touches` が空（補ったユニット）なら None（補ったユニットは `late` の規則で単独に始まるため。詳細設計で決めた）。
- 待たせる側が止まりとして確定する・反映される・外の欄が空になる、のどれかで、次の `next` から待ちは解ける（読み直すだけで、解除の処理を別に持たない）。
- `outside_reader` の `branches`: キーからブランチ名を引く写像（`units_invoke` が `Requests` に渡している `branches` と同じもの）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `outside_reader` が返す関数 | 記録を読めない | 記録が無い・壊れている | `read_record` が空の記録を返す | 外のファイルを空とみなし、遅らせない | 無し | 次の `next` で読み直す |
| `Order._delayer` | 読み手が例外を上げる | 想定しない | 上げない（`outside_files` は例外を上げない） | — | — | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Order.beyond` | 属性（読み手） | `units_flow.py` | `lambda key: ()` |
| 待つ理由の文 | 文字列 | `Order.waiting` | 上の表の文 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Order._delayer` | `Order.hold`・`Order.finish`・`taken`・`started` | 読んだ | 待たせる側の判定にこの属性を使う |
| `outside_reader` | `units_wait.Requests` の `branches` | 読んだ | 同じ写像を受ける |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Order.next`・`_delayer` | 外のファイルと触る範囲が重なる未開始のユニットは、外を変えたユニットが反映されるまで返らず、`waiting` が理由を返す。触る範囲がディレクトリで外のファイルがその下にあるときも待つ。始まったユニットは止めない | 外を変えたユニットが `failed` に入ったら始める。外の欄が空になったら始める。前の起動でマージ済みのユニット（`hold`）は待たせる側に数えない。補ったユニット（`touches` が空）は遅らせない | 読み手が空を返すとき既定と同じ動き |
| `outside_reader` | 記録の外の欄のファイルを返す | 記録が無ければ空 | 壊れた記録で空 |
| `unit_rows`（`units_wait.py`） | 記録があれば行に `base_check`・`outside` を足す | 記録が無い行は今のまま | — |

`unit_rows` の変更: `records: Optional[Callable[[str], Record]] = None` を足し、渡されたときだけ各行に `ci_base_record.row_fields(records(u.branch))` を足す。`UnitNow.branch` はユニットの保存先のパスで、ユニットのブランチ名と同じ値か分からない（未確認）。実装の最初に `units_wait.Requests` の `branches` の鍵との対応を読み、同じでなければパスからブランチ名を引く写像を `units_invoke` から渡す。引けなければ行へ足さず、ほかの動作は変えない。

## 衝突の状態を HEAD で照らす処理

満たす決定: 決定 9、受け入れ条件 14〜16、不変条件 I6・I7

分け方の理由: 設計書の決定 9 のとおり、`ndf ci watch` の引数と結果の形は変えず、読み手（`HeadReader`）が持つ追いつきの状態を `NoChecks` へ渡す。`NoChecks` は PR を読み直す回数を増やさず、読み手の読み直しを共有する。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `HeadReader.behind` | `ci_cli.py` | 新設 | `(self) -> bool` | 作業場所の HEAD（`local`）があり、読んだ PR の HEAD がまだそれに追いついていなければ真 |
| `NoChecks.behind` | `adapters/ci.py` | 変更（欄を足す） | `Callable[[], bool]`（既定 `lambda: False`） | 読み手がまだ追いついていないかを返す関数 |
| `NoChecks.__call__` | `adapters/ci.py` | 変更 | `(self, reading: Reading) -> bool` | チェックの一覧が空の判定で、追いついていない間は `mergeable` を読まず、衝突の判定も PR の読み直しもしない |

- `_watch`（`ci_cli.py`）は `ci_plan.follow_reader` の後に `stall.behind = reader.behind` の 1 行を足す。`--head` 付き（`pinned`）の `HeadReader` は `local` が None なので、偽を返し、今のまま `approval_stale` の経路になる。
- `NoChecks.__call__`: 一覧が空で結論の出ていない読み取り（今の最初の早期の `return False` の後）で、`self.behind()` が真なら `False` を返す。タイマ（`since`）は変えない。
- 事後条件: `behind` が偽のとき、振る舞いは今と同じ。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `NoChecks.__call__` | PR の HEAD がいつまでも追いつかない | GitHub の反映の遅れ | 待ちの予算（`Watch`）が切れる | 今と同じ（予算切れ） | 今と同じ | 打ち直せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `NoChecks.__call__` | push の直後に前の HEAD の `mergeable: false` を返しても、読み手が追いつくまで `base_conflict` にしない。追いついた後の `mergeable: false` は `base_conflict` | 追いつくまでの PR の取得回数が、読み手の読み直しの回数から増えない | `behind` の既定（偽）では今のテスト（`test_ci_cli_watch_stall.py`）が通る |
| `conflict-check` | PR の HEAD が手元と違うとき 0。`DIRTY` のときだけ 1 | `BLOCKED`・`BEHIND` で `mergeable` が真なら 0 | 取得できないとき今と同じ `precondition` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| `UnitNow.branch` とブランチ名 | `units wait` の行で記録を引くとき、`UnitNow.branch`（ユニットの保存先のパス）がユニットのブランチ名と同じ値かを確かめていない。実装の最初に読んで決める（上の節） |
| `fix-base` の入力の差し込み・`touches` の値の名前 | 上の「実装の最初に確かめること」の 2 点 |
