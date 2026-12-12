# ユニットの PR: スプリントブランチが動いた直後に衝突を見つけ、次のステップで直す仕組みの詳細設計（#5231）

元の設計書: [design.md](./design.md)（要求仕様: [requirements.md](./requirements.md)）。この文書は、設計書の構成要素をファイルと関数の粒度へ下ろす。決定の中身は設計書の番号で指し、ここでは書き直さない。

確かめの入口は 2 つあり、この文書では次の呼び名で指す。

| 呼び名 | 何か |
| --- | --- |
| 一巡 | `ndf ci merge` がマージした直後に、マージ先へ出している開いたユニットの PR をすべて確かめる処理 |
| ユニットのプランの 1 回 | ユニットのプランの確かめのステップが、そのユニットだけを確かめる処理 |

ユニット・プラン・修正担当などの語の定義は、要求仕様書の[「用語」](./requirements.md#用語)にある。この文書では、それに加えて次のことを前提に書く。

| 語 | この文書で前提にすること |
| --- | --- |
| ユニット | ブランチ名は `<スプリントブランチ>-u*` の形である（要求仕様書の前提 1）。一巡はこの形でユニットの PR を探す |
| プラン | ユニットのプランは `impl.json` で宣言する。ステップの結果 JSON の原因（`cause.kind`）で次のステップを選ぶ |
| 補ったユニット | 実装計画の単位の見出しが無い課題を、課題 1 つで 1 ユニットにしたもの。触る範囲（`touches`）が空のことがある |

「外の欄」「外のファイル」の「外」は、ユニットの触る範囲（`touches`）の外を指す。「反映」は、ユニットの PR のマージをユニットを流す処理が作業場所へ取り込むこと（`Order.finish`）を指す。

## モジュールマップ

触るファイルだけを示す（`*` は新設）。

```text
plugins/ndf/
├── contracts/
│   ├── domains/locations.json                 行 base-check を足す
│   ├── limits/base-check.record-lock.json *   記録のロックを待つ上限
│   ├── templates/impl.json                    確かめのステップ 6 か所・戻り先・分岐の付け替え
│   ├── templates/parts/steps.json             部品 base-check、base-sync と conflict-check の置き換え
│   ├── causes/base_merged.json *               確かめのステップが push の経路へ戻す原因
│   └── worker/kinds.json                      fix-base の入力に base_check を足す
└── src/ndf/
    ├── adapters/
    │   ├── git_merge.py                       設定を持たない置き場での merge-tree
    │   ├── git_index.py                       index とブランチを押さえた反映と復旧
    │   ├── git_isolated.py                    一時の管理領域で動く Git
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

依存の向き: `ci_cli` は `ci_base_check` を呼ぶ。`ci_base_check` は `ci_base_record` と `git_merge` を使う。`ci_base_record` は `places`（保存先の表）を使う。`progress/units_*` と `domains/worktree/merged` は `ci_base_record` だけを読み、`ci_base_check`（コマンドの入口）を読まない。`ci_base_record` は `git_merge` を読まず、古い組の判定には渡された `Git` を使う。循環は無い。

分け方の理由: 記録を読む側（ユニットを流す処理・`units wait`・後片付け）と書く側（確かめ）は、同じ記録の形を使う。そこで記録の部分を `ci_base_record` に分け、読む側がコマンドの入口を読まずに済むようにした（決定 7、設計書の「構成要素」の `ndf progress units wait`・ユニットを流す処理の行）。`git_merge` には merge-tree の呼び出しだけを足し、記録と判定は持たせない（責務を 1 つにするため。決定 1）。`ci_cli.py`（988 行）と `units_invoke.py`（996 行）は行数の上限に近いので、増やす行は `ci_cli.py` で 8 行以内、`units_invoke.py` で 2 行以内にし、残りは新設のモジュールへ置く。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/adapters/git_merge.py` | 変更 | 一時の置き場で merge-tree を打つ | `git_parse` | `Scratch`・`MergeCheck`・`Expansion`・`AttrSourceUnsupported`（新設）・モジュール | `scratch_env`・`scratch_repo`・`Scratch.run`・`merge_check`・`merge_to_expand`・`_read_merge_tree`（新設）。`merged_tree`（読み取りを共有するだけ） |
| `plugins/ndf/src/ndf/ci_base_record.py` | 新設 | 確かめの記録の保存先・更新・古い組の判定 | `places`・`limits`・`worker_paths`・`git`・`filelock` | `Pair`・`CheckField`・`OutsideField`・`FailField`・`Record`・モジュール | `branch_key`・`base_record_path`・`writable_path`・`record_branches`・`read_base_record`・`put_check`・`put_outside`・`put_failure`・`is_older`・`remove_record`・`outside_files`・`row_fields` |
| `plugins/ndf/src/ndf/ci_base_check.py` | 新設 | 一巡とユニットのプランの 1 回の確かめ、`conflict-check` の判定 | `ci_base_record`・`git_merge`・`git_remote`・`github`・`queue_decide` | `Checked`・モジュール | `add_base_check`・`run_check`・`sweep_after_merge`・`attach_sweep`・`sync_base`・`run_base_sync`・`conflict_verdict`・`run_conflict_check`・`_worktree_state`・`_clean_as_checked`・`_checked`・`_driver_involved`・`_merge_clean`・`_merge_in_worktree`・`_not_merged`・`_run_after`・`_outside_of`・`_unit_rows`・`_fetch_units` |
| `plugins/ndf/src/ndf/adapters/git_index.py` | 変更 | index とブランチを押さえたまま作業場所を進め、失敗したら戻す（設計書の決定 5 の「押さえて反映する」） | `git`・`git_isolated`・`git_layout` | `Hold`・`Unmoved`・`Unrestored`・モジュール | `hold_branch`・`Hold.advance`・`Hold.put_conflicts`・`Hold.put`・`Hold.narrow`・`Hold.undo`（新設） |
| `plugins/ndf/src/ndf/adapters/git_isolated.py` | 変更 | 一時の管理領域で動く `Git` を作る | — | モジュール | `own_head`（新設） |
| `plugins/ndf/src/ndf/adapters/github.py` | 変更 | マージ先を指した開いた PR の head の一覧を読む | `github_pulls` | `GitHub` | `open_head_rows`（新設）・`open_heads`（`open_head_rows` から導く。結果は同じ） |
| `plugins/ndf/src/ndf/adapters/ci.py` | 変更 | PR の HEAD が追いつくまで衝突を判定しない | — | `NoChecks` | `NoChecks.behind`（欄）・`NoChecks.__call__` |
| `plugins/ndf/src/ndf/ci_cli.py` | 変更 | merge の後に一巡を呼ぶ・watch に追いつきの判定を渡す | `ci_base_check` | `HeadReader`・モジュール | `HeadReader.behind`（新設）・`_merged`・`_watch`・`_parser` |
| `plugins/ndf/src/ndf/core/plan/queue_decide.py` | 変更 | 変えたファイルが触る範囲の中にあるかを判定する | — | モジュール | `within`（新設） |
| `plugins/ndf/src/ndf/domains/worktree/merged.py` | 変更 | ユニットのブランチを消した後に記録も消す | `ci_base_record` | モジュール | `_clean_pull`（新設）・`_delete_branch`・`_clean_branch`・`_one`（`_delete_branch` から `_one` までは、ブランチが消えたか既に無いかを返す。`after_merge` から呼ぶ `_clean_pull` は、ブランチを主 worktree の排他（`mainlock`）の中で消し、記録は排他を外してから、PR を読んだ `hub.repo` の名前で消す。記録の書き手を待つ間に、ほかのレーンのマージやクリーンアップを待たせないためである。`git remote get-url` は打たない。ブランチが既に無いときも記録を消し、前のクリーンアップが消せなかった記録をもう一度の実行で回収する。フォークの PR（`Pull.cross_repository`）のブランチ名はマージ先のリポジトリのユニットを指さないので、記録を消さない） |
| `plugins/ndf/src/ndf/progress/units_flow.py` | 変更 | 外のファイルを変えたユニットの反映まで、重なる未開始のユニットを待たせる | `ci_base_record`・`queue_decide` | `Order` | `Order.__init__`・`Order.hold`・`Order.next`・`Order.waiting`・`Order._delayer`（新設）・`outside_reader`（新設）・`_Flow.fill` |
| `plugins/ndf/src/ndf/progress/units_invoke.py` | 変更 | `Order` へ読み手を渡す | `units_flow`・`ci_base_record` | モジュール | `Order(...)` の呼び出し・ブランチ名の組み立て（接頭辞の定数を使う） |
| `plugins/ndf/src/ndf/progress/units_wait.py` | 変更 | 鍵の関数を共通の場所へ移し、行に確かめの記録を足す | `ci_base_record` | モジュール | `_branch_key`（削除）・`unit_rows` |
| `plugins/ndf/contracts/templates/impl.json`・`parts/steps.json`・`worker/kinds.json`・`domains/locations.json`・`limits/base-check.record-lock.json`・`causes/base_merged.json` | 変更・新設 | 確かめのステップと保存先・上限・入力・原因を宣言する | — | 設定 | 関数は無い |

## 設定を持たない置き場での merge-tree

満たす決定: 決定 1、決定 6、受け入れ条件 7・8・9

分け方の理由: 環境の組み立て（`scratch_env`）は、親の環境を引き継がないことをテストで直接縛るため、一時のディレクトリを作る処理（`scratch_repo`）から分けた。`merged_tree` は使わない。既存の `git_isolated.isolated_env` は、今は親の環境を引き継ぎ（`**base`）、新しいオブジェクトを一時の置き場にだけ書くので、決定 1 の 2 つの条件（親の環境を引き継がない・元のリポジトリへ書く）を満たさないためである。`Git.run_bytes` も `os.environ` の上に値を足すだけで外せないので、`Scratch.run` が `subprocess.run` を直接呼ぶ。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `scratch_env` | `adapters/git_merge.py` | 新設 | `(home: Path, repo: Path, objects: Path) -> dict[str, str]` | 決定 1 の表の 6 つの環境変数（`PATH`・`HOME`・`GIT_CONFIG_GLOBAL`・`GIT_CONFIG_NOSYSTEM`・`GIT_DIR`・`GIT_OBJECT_DIRECTORY`）だけを返す。`PATH` は親の値、ほかは固定値か引数 |
| `scratch_repo` | `adapters/git_merge.py` | 新設 | `(objects: Path, id_length: int = 40) -> Iterator[Scratch]`（`contextmanager`） | 一時のディレクトリに bare リポジトリを作って `Scratch` を渡し、抜けたら消す |
| `Scratch.run` | `adapters/git_merge.py` | 新設 | `(self, *args: str, codes: Sequence[int] = (0,)) -> tuple[int, bytes]` | 組み立てた環境で git を 1 回起動し、終了コードと標準出力を返す。起動は `Scratch.launch` で行う |
| `merge_check` | `adapters/git_merge.py` | 新設 | `(scratch: Scratch, unit: str, base: str) -> MergeCheck` | `--attr-source=<unit>` 付きで `unit` と `base`（どちらも SHA）をこの順に merge-tree し、衝突の有無・ツリー・衝突したファイルを返す。衝突の有無は終了コードだけで決める |
| `_read_merge_tree` | `adapters/git_merge.py` | 新設 | `(raw: bytes, ours: str, theirs: str) -> tuple[str, tuple[str, ...]]` | `merge-tree -z` の出力を、ツリーの ID と衝突したファイルへ分ける。`merged_tree` と共有する |

- `Scratch` は `NamedTuple`（`root: Path`・`env: Mapping[str, str]`・`launch: Callable[..., subprocess.CompletedProcess[bytes]]`。`launch` の既定は `subprocess.run`）で、`run` の作業ディレクトリは `root`。テストは `launch` を差し替えて、子のプロセスを起動せずに終了コードと出力を返せる。
- `MergeCheck` は `NamedTuple`（`conflicted: bool`・`tree: str`・`files: tuple[str, ...]`）。`conflicted` は終了コード 1 なら真、0 なら偽である。Git は衝突したファイルの欄が空でも終了コード 1 を返すことがある（STD1 の「空の一覧を衝突なしと読まない」）。そのため、`files` が空でも `conflicted` が真なら衝突ありとして扱い、`tree` をマージのコミットに使わない。
- `AttrSourceUnsupported` は `GitError` の派生で、`--attr-source` を知らない Git（2.41 より前）が終了コード 129 を返したときに上げる。呼び元は、これを見て作業場所でのマージに切り替える（「マージ先の確かめ」の分岐の表）。
- `scratch_repo`
  - 事前条件: `objects` は元のリポジトリのオブジェクトの置き場（`Git.common_dir() / "objects"`）。`id_length` は SHA-256 のリポジトリで 64（`git_isolated.isolated_env` と同じ区別）。
  - 事後条件: bare リポジトリの設定は `git init --bare` の既定のまま。親の `GIT_CONFIG_COUNT`・`GIT_CONFIG_PARAMETERS`・`GIT_DIR`・`GIT_WORK_TREE`・`GIT_INDEX_FILE`・`GIT_ALTERNATE_OBJECT_DIRECTORIES` は子へ渡らない。
  - 副作用: 一時のディレクトリを作って消す。`git init` を 1 回起動する。
- `merge_check`
  - 事前条件: `unit`・`base` は元のリポジトリに取得済みの SHA。git 2.41 以降（`--attr-source` は 2.41 で入った。[Git 2.41 のリリースノート](https://github.com/git/git/blob/master/Documentation/RelNotes/2.41.0.adoc)）。
  - 事後条件: 新しいツリーと blob が元のリポジトリのオブジェクトの置き場にある（`GIT_OBJECT_DIRECTORY`）。作業場所と index は変わらない。
  - 副作用: オブジェクトを元のリポジトリへ書く。到達できないまま残り、通常のガベージコレクションが消す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `scratch_repo` | 一時のディレクトリ・`git init` の失敗 | 容量不足・権限 | `scratch_repo` | `GitError` を上げる | 呼び元が「確かめられない」と理由に書く（`ndf ci merge` の `status` は変えない。確かめのステップは `ok`（終了コード 0）で進む） | 一時のディレクトリは `finally` で消す。再実行できる |
| `merge_check` | git 2.38〜2.40 | `--attr-source` を知らず終了コード 129 | `merge_check` が終了コード 129 を見分ける | `AttrSourceUnsupported`（メッセージに `git version` を含める） | ユニットのプランの 1 回は作業場所のマージに切り替え、取り込みを続ける（分岐の表）。一巡は「確かめられない」と理由に書く | 再実行できる（git を上げるまで同じ） |
| `merge_check` | ツリーが出ない | 終了コード 1 が衝突でなく解決できない参照 | `_read_merge_tree` が `FULL_SHA` で見分ける | `GitError` | 同上 | 再実行できる |
| `merge_check` | 終了コードが 0・1・129 のどれでもない | 想定しない失敗 | `Scratch.run` が `codes=(0, 1, 129)` の外を `GitError` にする | `GitError` | 呼び元が「確かめられない」と理由に書く | 再実行できる |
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
| `merge_check` | 一時のリポジトリで衝突の無い組はツリーを返し（`conflicted` は偽）、そのツリーを元のリポジトリの `git cat-file -e` が読める。衝突のある組は `conflicted` が真で、衝突したファイルを返す | 作業場所にドライバ `true` と `merge.renames=false` を設定しても同じ。親が `GIT_CONFIG_COUNT` でドライバを渡しても同じ。`.gitattributes` の `merge=union` で、ユニットの作業場所の `git merge` と同じツリーになる（ここまでは実 Git の統合テスト）。`launch` を差し替えて、終了コード 1 で衝突したファイルの欄が空の出力を返すと、`conflicted` が真になる | 存在しない SHA は `GitError`（実 Git）。`launch` を差し替えて終了コード 129 を返すと `AttrSourceUnsupported`（バージョンを含む）。偽の `git` の実行ファイルは置かず、同じプロセスで確かめる |

## 確かめの記録

満たす決定: 決定 4（同じ組の再利用）、決定 7、決定 8（外の欄）、受け入れ条件 1・12

分け方の理由: 設計書の決定 7 のとおり、記録は 3 つの欄（確かめの欄・外の欄・失敗の欄）を別々に更新する。欄ごとの書き込みは `put_check`・`put_outside`・`put_failure` に分け、読んで書き戻す処理（ロックと置き換え）は 1 つの内部関数（`_update`）にまとめる。古い組の判定（`is_older`）だけが git を使うので、記録の読み書きから分け、`Git` を引数で受ける（テストで偽の履歴を渡せるようにするため）。結果の 4 つの値は文字列の定数にして記録へそのまま書く（一巡・確かめのステップ・`units wait` が同じ値で読む）。記録の結果をいつ再利用するかは、この節では決めず、「マージ先の確かめ」の節の `_checked` だけが決める（条件を 1 か所に置くため）。パスを求める処理は読む側と書く側で共有し、フォルダと `.gitignore` を作るのは書く側（`writable_path`）だけにする。`units wait` や後片付けのように読むか消すだけの処理が、利用者の clone に状態用のフォルダを作らないためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `branch_key` | `ci_base_record.py` | 変更（`units_wait._branch_key` を移す） | `(branch: str) -> str` | ブランチ名全体の SHA-256 の先頭 16 文字を返す |
| `base_record_path` | `ci_base_record.py` | 新設 | `(cwd: Path, repo: str, branch: str) -> Path` | `<メインディレクトリ>/<行 base-check の相対パス>/<所有者>__<名前>/<鍵>.json` のパスを返す。メインディレクトリは `places.layout_main_dir` で `.git` の配置から求める（一巡の下調べで毎回呼ぶため）。通常の clone と、共通管理ディレクトリが主 worktree の下にある linked worktree では Git を起動しない。管理領域を別の場所に置いたリポジトリ（`--separate-git-dir` など）では配置から求められないので、`places.main_dir` に切り替えて `git rev-parse` を起動する。記録が無いときも、このときは起動する。求めた起点はプロセスの中で覚えるので、同じプロセスで 2 回目からは起動しない。行 `base-check` は起点がメインディレクトリで環境変数の差し替えを持たないので、`places.prepare` と同じパスになる。フォルダもファイルも作らない |
| `writable_path` | `ci_base_record.py` | 新設 | `(cwd: Path, repo: str, branch: str) -> Path` | `places.prepare` で保存先のフォルダと無視の行を用意し、`<所有者>__<名前>` のフォルダを作ってから `base_record_path` と同じパスを返す。書く側（`run_check`・`sweep_after_merge`）だけが呼ぶ |
| `record_branches` | `ci_base_record.py` | 新設 | `(cwd: Path, repo: str, prefix: str) -> tuple[str, ...]` | `base_record_path` と同じ位置のフォルダにある記録を読み、ブランチ名が `prefix` で始まるものを返す。フォルダが無ければ空。ネットワークは使わない。Git は `base_record_path` と同じ条件でだけ起動する（一巡の下調べ） |
| `read_base_record` | `ci_base_record.py` | 新設 | `(path: Path) -> Record` | 記録を読む。無い・読めない・形が違うときは空の `Record` を返す |
| `put_check` | `ci_base_record.py` | 新設 | `(path: Path, branch: str, field: CheckField, g: Git, create: bool = True) -> bool` | 確かめの欄を書いて真を返す。記録の組のほうが新しければ書かず偽を返す。`create` が偽なら、記録が無いときも書かず偽を返す |
| `put_outside` | `ci_base_record.py` | 新設 | `(path: Path, branch: str, field: OutsideField, create: bool = True) -> bool` | 外の欄を書いて真を返す。確かめの欄は読んだまま書き戻す。`create` が偽なら、記録が無いときは書かず偽を返す |
| `put_failure` | `ci_base_record.py` | 新設 | `(path: Path, branch: str, field: FailField, create: bool = True) -> bool` | SHA の組を得る前に失敗したことを、失敗の欄に書いて真を返す。`create` が偽なら、記録が無いときは書かず偽を返す。確かめの欄と外の欄は読んだまま書き戻す（照合していない組を確かめの欄に書かないため） |
| `is_older` | `ci_base_record.py` | 新設 | `(g: Git, held: Pair, new: Pair) -> bool` | `new` が `held` より古いかを `git merge-base --is-ancestor` で判定する |
| `remove_record` | `ci_base_record.py` | 新設 | `(cwd: Path, repo: str, branch: str, gone: Callable[[], bool]) -> None` | 対象ブランチの記録だと確かめたファイルを名前で消す。無ければ何もしない。消し方は `progress/units_wait._remove_records` と同じで、次の順に行う。(1) 保存先の親を `worker_paths.open_resolved` で信頼できる祖先のリンクだけを解いて 1 回だけ開き、保存先そのものはリンクをたどらずに開く。保存先がリンクなら消さない（利用者がリンクの先に置いた記録のコピーと `.lock` に触れない）。(2) `worker_paths.check_unshared` で、保存先とその祖先の名前をほかの利用者が差し替えられないことを確かめる。確かめられなければ消さず、ロックのファイルも作らない。(3) 書く側と同じロック（`_file_lock`）を取り、`branch` から作った名前（`<ブランチのキー>.json`）を `worker_paths.read_bytes(owned=True)` で、リンクをたどらずに開いた記述子から確かめて読む。記録とみなすのは、リンク数が 1 の通常のファイルで、呼んだ利用者が持ち、グループ・ほかの利用者・拡張 ACL のどれも書き込みを許さず、中身の `branch` が引数と同じものだけである。外れれば消さない。(4) `gone()` が真（ブランチが今も無い）のときだけ、開いた保存先の記述子から `worker_paths.remove_file` で名前を消す。クリーンアップは主 worktree の排他を外してから呼ぶので、その間に同じ名前のブランチが作り直されて書かれた新しい記録を消さないためである（記録の書き手はブランチがあるときだけ書く）。同じフォルダのほかの名前や、ほかの場所に利用者が保存したコピーには触れない。(3) と (4) の間に同じ OS 利用者の別のプロセスが名前を差し替えると、確かめていないファイルを消す。この隙は権限の境界をまたがないので受け入れる（設計書の決定 7 の代償、 https://github.com/devbasex/ai-plugins/issues/5657 の案 A） |
| `outside_files` | `ci_base_record.py` | 新設 | `(path: Path) -> tuple[str, ...]` | 外の欄の「触る範囲の外のファイル」を返す（欄が無ければ空） |
| `row_fields` | `ci_base_record.py` | 新設 | `(rec: Record) -> dict[str, Any]` | `units wait` の行へ足す `base_check`・`outside` を作る（記録が空なら空の辞書）。失敗の欄が確かめの欄より新しければ、`base_check` に失敗の時刻と理由も載せる |
| `_update` | `ci_base_record.py` | 新設 | `(path: Path, change: Callable[[Record], Optional[Record]], create: bool) -> bool` | `_file_lock(path)` でロックを取る。`create` が偽で記録が無ければ、書かず偽を返す（クリーンアップが消した記録を、消す前に記録を読んだ一巡が作り直さないため）。ロックの中で読んだ記録を `change` に渡し、返った記録を一時ファイルから置き換えて書き、書いたら真を返す。`change` が None を返せば書かず偽を返す。ロックを待ち切れないときと書き込みの失敗は例外（`filelock.Timeout`・`OSError`）のまま上げる |
| `_file_lock` | `ci_base_record.py` | 新設 | `(path: Path) -> FileLock` | 同じフォルダの `.lock` に、`limits.seconds("base-check.record-lock")` を上限とする `FileLock` を返す。テストはこの関数を差し替える |

- 名前: パスと読み取りの関数を `base_record_path`・`read_base_record` とするのは、ほかのモジュールの `record_path`（`domains/records/mvv.py`）・`read_record`（`contracts/internal.py`）と同じ名前の関数を検査の規則 `copy-dup` が重複として落とすためである。後続のタスク（`outside_reader` など）もこの名前で呼ぶ。
- 型: `Pair(base: str, unit: str)`、`CheckField(at: float, pair: Pair, result: str, files: tuple[str, ...], reason: str)`、`OutsideField(unit: str, files: tuple[str, ...], reason: str)`、`FailField(at: float, reason: str)`、`Record(branch: str, check: Optional[CheckField], outside: Optional[OutsideField], failure: Optional[FailField])`。すべて `NamedTuple`。
- 定数: `CLEAN = "clean"`・`CONFLICT = "conflict"`・`UNKNOWN = "unknown"`・`UP_TO_DATE = "up_to_date"`（結果）、`UNIT_INFIX = "-u"`（ユニットのブランチ名は `<スプリントブランチ>-u<課題>-<ダイジェスト>`。`units_invoke.py:373` の組み立てがこの定数を使う）。
- 結果の 4 つの値の意味は次のとおりである。`CLEAN` と `CONFLICT` は、記録の組について merge-tree を実際に打った結果だけに使う（設計書の不変条件 I2）。

  | 値 | 意味 | 何で決めたか |
  | --- | --- | --- |
  | `CLEAN` | その組を照合し、衝突が無かった | merge-tree の終了コード 0 |
  | `CONFLICT` | その組を照合し、衝突があった | merge-tree の終了コード 1（衝突したファイルの欄が空でも） |
  | `UP_TO_DATE` | マージ先の SHA がユニットの SHA の祖先で、取り込む必要が無い。merge-tree は打っていない | `git merge-base --is-ancestor`。マージのコミットを作った直後の組もこの値で書く |
  | `UNKNOWN` | 組は得たが、照合に失敗した | merge-tree・ドライバの判定・マージの準備の失敗。理由を書く |
- `base_record_path`
  - 事前条件: `cwd` は同じリポジトリの worktree のどれか。`repo` は `<所有者>/<名前>`。
  - 事後条件: どの worktree から呼んでも同じパス（保存先の行の起点がメインディレクトリ（`root: main`）のため）。
- `put_check`
  - 事前条件: `field.pair` の 2 つは完全な SHA。
  - 事後条件: 書いたとき、外の欄は書く前と同じ。記録のマージ先がこの組のマージ先の子孫であるか、マージ先が同じで記録のユニットの SHA がこの組のユニットの子孫なら、書かない。
  - 副作用: ロックファイル（同じフォルダの `.lock`）と記録のファイルを書く。記録の確かめの欄が無いか組が同じなら Git を起動しない。組が違えば `git merge-base --is-ancestor` を 1〜2 回起動する。
- `put_outside`: 副作用はロックと記録のファイル。git を起動しない（一巡は外の欄を書かないので、組を見る必要が無い）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_base_record` | JSON が壊れている・形が違う | 書き込み中の中断・手での編集 | `read_base_record` | 空の `Record` として扱う（記録は使い捨ての写しで、次の確かめが書き直す） | 無し | 次の確かめが書き直す |
| `base_record_path`・`record_branches` | メインディレクトリを求められない | clone の外 | `places` の `PlaceError` | 上げ直す。`record_branches` の呼び元（`sweep_after_merge`）は「確かめられない」として受ける | 一巡の `warnings` | 再実行できる |
| `_update` | ロックを待ち切れない | 別のプロセスが保持し続ける | `filelock.Timeout` | 上げ直す。呼び元（`run_check`・`sweep_after_merge`）が受けて、理由を `warnings` に足して進む | `warnings` に「確かめの記録を書けない」。確かめのステップは確かめの結果で決まる終了コード、一巡は `status` を変えない | 再実行できる |
| `_update` | 書き込みに失敗する | 容量不足・権限 | `OSError` | 同上 | 同上 | 一時ファイルを消して再実行できる |
| `is_older` | git が失敗する | 祖先関係を読めない（SHA が手元に無い） | `GitError` | 古くないとみなして書く（取得した直後の組なので、読めないのは例外的な状況） | 無し | 再実行できる |
| `remove_record` | 消せない | 権限・保存先がリンク・中身が別のブランチ・ロックを待ち切れない・ブランチの有無を読めない | `OSError`・`worker_paths.EntryError`・`filelock.Timeout`・`GitError`、中身の照合 | 消さずに無視する（ブランチの後片付けを止めない） | 無し | 残った記録は読む側の判断を壊さない |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 一巡（`ndf ci merge` の中）・ユニットのプランの確かめのステップ・`units wait` の読み取り・後片付け（`ndf worktree` のマージ後の削除） | 同じブランチの記録のファイル | 書く側は `_update` が `FileLock`（同じフォルダの `.lock`）を取り、一時ファイルから `os.replace` で置き換える。後片付けの `remove_record` も同じロックの中で消す。読む側は錠を取らず、置き換えの前後どちらかの完全な内容を読む | 同じ組で 2 回書いても記録は同じ。中断しても、置き換えの前は前の記録が残る。待つ上限は `limits.seconds("base-check.record-lock")`（既定 30 秒。記録 1 件の読み書きは数十 ms で終わる） |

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
| `base_record_path`・`record_branches` | `places.resolve`・`places.layout_main_dir`・`places.relpath` | `grep -n 'def ' src/ndf/core/places.py` | `layout_main_dir` と `relpath` を使う（`resolve` は起点が未キャッシュだと `git rev-parse` を起動し、旧位置の移し替えも見るため、下調べには使わない） |
| `writable_path` | `places.prepare` | 同上 | 使う（`prepare("base-check", cwd)` でフォルダを作り、無視の行も足す。書く側だけが呼ぶ） |
| `_update` | `mainlock.held`・`filelock.FileLock`・`os.replace` の書き込み | `grep -rn 'FileLock\|os.replace' src/ndf` | `FileLock` を使う。置き換えの書き込みは `domains/backlog/state.py` と同じ形を自分で持つ（共通の関数が無い） |
| `is_older` | `Git.is_ancestor` | 読んだ | 使う |
| `branch_key` | `units_wait._branch_key` | 読んだ | 移す（3 か所の呼び元を差し替える） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `branch_key` | `design/5214-ndf-cli-u1` が `8ad5168e920843e6` | `a/b` と `a__b` が別の鍵 | — |
| `base_record_path`・`writable_path`・`record_branches` | `writable_path` はフォルダと `.gitignore` を作り、`base_record_path` と同じパスを返す。`record_branches` は接頭辞が合うブランチだけを返す | `base_record_path` と `record_branches` を呼んでも、保存先のフォルダは作られない | — |
| `put_check`・`put_outside`・`put_failure` | 欄ごとに書き、ほかの欄が残る。外の欄を書いた後に確かめの欄を書いても外の欄が残る。失敗の欄を書いても確かめの欄の組と結果は変わらない | 遅く終わった古い組（マージ先が祖先・ユニットが祖先）は書かない。同じマージ先で新しいユニットの SHA は書く | `_file_lock` を差し替えて `filelock.Timeout` を即座に上げると、書かずに例外を上げ、既存のファイルの中身が変わらない（本物のロック待ちはしない）。壊れた JSON は空の記録として上書きされる |
| `is_older` | 一時のリポジトリの祖先・子孫・無関係の 3 組 | 同じ SHA の組は古くない | 手元に無い SHA で `GitError` を古くないと扱う |
| `remove_record` | 書いた記録が消える。同じフォルダのほかの名前と、ほかの場所に利用者が保存したコピーは残る | 無い記録は何もしない。中身が別のブランチか記録でないファイル、名前が `<ブランチのキー>.json` でないファイル、ほかの利用者が書き込めるファイル、リンクは消さない。`gone()` が偽（ブランチが作り直された）なら消さない。消した記録は `record_branches` に数えられない | 消せないファイル・ロックを待ち切れないときに、例外にせず何も消さない。ほかの利用者が書き込めるフォルダと、リンクになった保存先では、何も消さず `.lock` も作らない（リンクの先の記録のコピーも残る）。テストは保存先の起点を一時ディレクトリへ差し替え、Git を起動しない |
| `put_check`・`put_outside`・`put_failure` の `create` | `create` を省けば、記録が無くても作る | `create=False` は、`remove_record` が消した後の記録を作り直さず偽を返す。記録があれば更新する | — |
| `_clean_pull` | ブランチを消したら、PR のリポジトリ名で記録も消す。記録を消すときは主 worktree の排他を持っていない | ブランチが既に無くても、残った記録を消す。フォークの PR は、同じ名前のユニットの記録を消さない。git がマージ済みと認めずブランチを残したら、記録も残す | — |
| `row_fields` | 確かめの欄と外の欄があれば `base_check`・`outside` を返す | 空の記録は空の辞書。失敗の欄が確かめの欄より新しいときだけ失敗の理由を載せる | — |

## マージ先の確かめ

満たす決定: 決定 2・3・4・5・6・8、受け入れ条件 1〜6・9〜12

分け方の理由: 入口は 2 つ（一巡・ユニットのプランの 1 回）で、確かめ自体（`_checked`）と記録の書き込みを共通にする。作業場所を書き換える処理は、ユニットのプランの 1 回の側だけに置き（決定 3、不変条件 I3）、一巡の関数（`sweep_after_merge`・`_fetch_units`・`_unit_rows`）には `Git` の書き換え操作を 1 つも持たせない。マージの作り方は、確かめたツリーを使う `_merge_clean` と、作業場所の設定を読む `_merge_in_worktree` の 2 つに分ける（決定 5 の 2 と 4）。判定（`_worktree_state`・`_driver_involved`）は副作用を持たない関数にして、分岐の表をテストで縛る。サブコマンドの引数は `ci_queue_check.add_queue_check` と同じ形（`add_base_check(sub, hub_of)`）で登録する。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `add_base_check` | `ci_base_check.py` | 新設 | `(sub: Any, hub_of: Callable[[Namespace], GitHub]) -> None` | `ndf ci base-check`・`ndf ci base-sync`・`ndf ci conflict-check` を登録する（`ci_cli.py` の行は増やさない）。`base-check` は `--branch` を渡せばユニットのプランの 1 回、渡さなければ一巡（`--repo`・`--base`）。`--touches` は、実装計画の Task 6（触る範囲の外のファイルを拾う作業。この詳細設計の範囲に入る）で足す |
| `run_check` | `ci_base_check.py` | 新設 | `(args: Namespace) -> dict` | 決定 4・5 のユニットのプランの 1 回。結果 JSON を返し、`ci_cli.main` の `result.emit` が終了コードを決める（下の「結果と終了コード」） |
| `sweep_after_merge` | `ci_base_check.py` | 新設 | `(hub: GitHub, g: Git, base: str) -> Sweep` | マージ先 `base` へ出している開いたユニットの PR すべてを確かめて記録し、`items` と `warnings` を返す。例外を上げない |
| `attach_sweep` | `ci_base_check.py` | 新設 | `(out: dict, sweep: Sweep) -> dict` | `ndf ci merge` の結果 JSON へ `kind: "base_check"` の項目と `warnings` を足す。`status` と既存の項目は変えない |
| `sync_base` | `ci_base_check.py` | 新設 | `(g: Git, remote: str, base: str) -> dict` | 部品 `base-sync` の本体。終わっていないマージがあれば `git fetch` も `git merge` も打たず原因 `precondition` を返す。無ければ、取得・fast-forward の方針・マージの順に進む。取得は `git_remote.fetch_ref(g, remote, "refs/heads/<base>")` で行い、その呼び出しが取得した SHA を使う。同じリポジトリの別の worktree の取得と共有する `FETCH_HEAD` は読まない。`git pull` が `git merge` より優先して読む設定と、マージの後のサブモジュールの更新を決める設定は、`git config --get-regexp -z '^(pull\.(ff|autostash)|merge\.(ff|autostash)|submodule\.recurse|fetch\.recursesubmodules)$'` の 1 回で読み、引数と後の処理に直して引き継ぐ（読み方は下の「`sync_base` の設定の読み方」）。`pull.ff` は、Git の真偽値で偽なら `--no-ff`、真か `only` なら `--ff` にする（`only` を `--ff` にするのは、これまでの `git pull --no-rebase` と同じ結果にするため）。`pull.autoStash` は、Git 2.51 以降なら Git の真偽値で真なら `--autostash`、偽なら `--no-autostash` にし、2.50 以前なら読まない（`git pull` が 2.51 から読むため）。どちらも未設定のときだけ引数を付けず、`git merge` が `merge.ff`・`merge.autoStash` を読む（`git pull` と同じ優先順位）。そのうえで、`untracked_in_the_way(g, <取得した SHA>, since="HEAD")` が重なるファイルを返せば `git merge` を打たずに `refused` とし、無ければ `git merge --no-edit --no-overwrite-ignore <方針の引数> <取得した SHA>` を打つ（これまでの `git pull --no-rebase --no-edit` と同じ取り込みに、上書きの防止を足す）。作業場所を書き換える手段は、設計書の決定 5 の 1 の `base-sync` の項が決める（`hold_branch` を通す）。結果を次の 3 つに分ける。`started` は `ok`、`conflict` は原因 `base_conflict`、`refused` は原因 `precondition` と理由。`refused` には 2 つの場合があり、理由を分ける。1 つは無視対象や追跡していないファイルを上書きする場合である。もう 1 つは、`pull.ff` が未設定で `git merge` が `merge.ff=only` を読み、履歴が分岐していて fast-forward できない場合である（`merge.ff` の最後の値が `only` で、`git merge-base --is-ancestor HEAD <取得した SHA>` が偽なら、こちらと判定する。この祖先判定は `refused` のときだけ打つ）。どちらも `MERGE_HEAD` を作らず HEAD も変わらないので、衝突（`base_conflict`）と分けられる。作業場所に `.gitmodules` があれば、マージの前にサブモジュールのコミットを取得し、`started` で `submodule.recurse` が真なら、上書きを断る形でサブモジュールを切り替えてから `ok` を返す（下の「`sync_base` の設定の読み方」のサブモジュール） |
| `run_base_sync` | `ci_base_check.py` | 新設 | `(args: Namespace) -> dict` | `ndf ci base-sync`。作業場所の `Git` を作って `sync_base` を呼ぶだけ |
| `conflict_verdict` | `ci_base_check.py` | 新設 | `(merge_state: str, head_sha: str, local_head: str) -> Optional[str]` | `conflict-check` の判断。PR の HEAD が手元と違えば None（進む）、`merge_state` が `dirty`（GitHub の `DIRTY` の小文字）なら `"base_conflict"`、ほかは None を返す。副作用を持たない |
| `run_conflict_check` | `ci_base_check.py` | 新設 | `(args: Namespace) -> dict` | `ndf ci conflict-check`。`--repo` のリポジトリの PR を 1 回読み（`Pull.merge_state`・`Pull.head_sha`）、作業場所の HEAD を読んで `conflict_verdict` に渡し、None なら `ok`、原因があればその `stopped` を返す。読めなければ原因 `precondition` |
| `_worktree_state` | `ci_base_check.py` | 新設 | `(g: Git) -> str` | `"merging"`（`MERGE_HEAD` あり）・`"dirty"`（追跡するファイルに未コミットの変更あり）・`"clean"` を返す |
| `_clean_as_checked` | `ci_base_check.py` | 新設 | `(g: Git) -> bool` | `hold_branch` が押さえた後の index で、追跡するファイルに未コミットの変更が無いことを確かめる。ブランチ・確かめた SHA・終わっていないマージは `hold_branch` が確かめる |
| `_checked` | `ci_base_check.py` | 新設 | `(g: Git, scratch: Callable[[], Scratch], path: Path, branch: str, pair: Pair, need_tree: bool, create: bool) -> Checked` | 記録の結果を再利用するか照合し直すかを決める唯一の関数。照合したら `put_check` に `create` を渡して書く。記録を新しく作るのはユニットのプランの確かめのステップ（`run_check` が `create=True` で呼ぶ）だけで、一巡（`sweep_after_merge`）は `create=False` で呼び、既にある記録だけを更新する。`scratch` は一時の置き場を必要になったときに作る関数 |
| `_driver_involved` | `ci_base_check.py` | 新設 | `(g: Git, base_sha: str, unit: str) -> bool` | 両側が変えたファイルに、作業場所の独自のドライバ（`merge.<名前>.driver`）か `merge.default` の `text` 以外が使われるかを、決定 5 の 1〜3 で判定する |
| `_merge_clean` | `ci_base_check.py` | 新設 | `(g: Git, tree: str, head_sha: str, base_sha: str, base: str, branch: str) -> None` | `commit-tree <tree> -p <head_sha> -p <base_sha>` でマージのコミットを作り、`hold_branch` で押さえて `Hold.advance` でブランチ・index・作業場所を進める。進めなければ `GitError` |
| `_merge_in_worktree` | `ci_base_check.py` | 新設 | `(g: Git, base_sha: str, head_sha: str, base: str, branch: str) -> tuple[str, tuple[str, ...]]` | `merge_to_expand` で作業場所の設定のマージの結果を作り、`hold_branch` で押さえて作業場所へ展開する。衝突したファイルの index の状態と `MERGE_HEAD`・`MERGE_MODE`・`MERGE_MSG` を置く。`STARTED`（衝突なし）か `CONFLICTED` と、衝突したファイル（Git がファイルを示さない衝突では空）を返す。展開できなければ `GitError` |
| `_not_merged` | `ci_base_check.py` | 新設 | `(run: _Run, pair: Pair, what: str, exc: Exception) -> dict` | 反映できなかったときの結果を決める唯一の関数。`Unrestored` なら原因 `precondition`、ほかは `UNKNOWN` で `ok`。理由に載せるのは NDF の書いた文と OS の理由だけで、Git の標準エラーは載せない |
| `_run_after` | `ci_base_check.py` | 新設 | `(run: _Run, what: str, *args: str) -> None` | `git merge` が反映の後に行う処理（`post-merge` フック・`git rerere`）を打つ。失敗は `warnings` に足し、出力は載せない |
| `merge_to_expand` | `adapters/git_merge.py` | 新設 | `(g: Git, ours: str, theirs: str) -> Expansion` | 作業場所の設定で `git merge-tree --write-tree` を打ち、終了コードで決めた衝突の有無・ツリー・衝突の行を返す。作業場所は変えない |
| `hold_branch` | `adapters/git_index.py` | 新設 | `(g: Git, branch: str, old: str, new: Optional[str], ready: Callable[[Git], bool], message: str) -> Iterator[Hold]` | `index.lock` と、HEAD・ブランチの参照のロックを持ち、確かめたときのままなら `Hold` を渡す。抜けるときにブランチと `ORIG_HEAD` を確定し、index を置き換える。途中で失敗すれば元へ戻す。押さえられなければ `Unmoved`、戻しきれなければ `Unrestored`（どちらも `GitError`） |
| `Hold.advance`・`Hold.put_conflicts`・`Hold.put`・`Hold.narrow`・`Hold.undo` | `adapters/git_index.py` | 新設 | `(commit) -> bool`・`(stages, id_length) -> None`・`(name, text) -> None`・`() -> None`・`() -> None` | 順に、作業場所と index を進める（上書きになるなら偽）・index に衝突の状態を置く・管理領域のファイルを書く・sparse checkout の範囲へ絞る・書き換えを戻す |
| `own_head` | `adapters/git_isolated.py` | 新設 | `(git: G, gitdir: Path, common: Path, top: Path) -> G` | HEAD などを一時の管理領域で、設定・オブジェクト・参照を共通の管理領域から読む `Git` |
| `_outside_of` | `ci_base_check.py` | 新設 | `(g: Git, base_sha: str, touches: Sequence[str]) -> tuple[str, ...]` | `Git.changed_files(base_sha, "HEAD")` のうち、触る範囲の外のファイルを返す。`touches` が空なら空 |
| `_fetch_units` | `ci_base_check.py` | 新設 | `(g: Git, remote: str, base: str, branches: Sequence[str]) -> tuple[Optional[str], dict[str, str]]` | マージ先と対象の head を 1 回の `git fetch` で取り、マージ先の SHA と、ブランチごとの取得した SHA を返す |
| `_unit_rows` | `ci_base_check.py` | 新設 | `(hub: GitHub, base: str) -> list[HeadRow]` | `open_head_rows(base)` のうち、同じリポジトリの head で、ブランチ名が `<base>-u` で始まるものを返す |
| `open_head_rows` | `adapters/github.py` | 新設 | `(self, base: str) -> list[HeadRow]` | `base` 宛ての開いた PR を REST の一覧で読み、番号・head のブランチ・head の SHA・同じリポジトリの head かを返す |
| `within` | `queue_decide.py` | 新設 | `(changed: str, touches: Sequence[str]) -> bool` | 変えたファイル `changed` が触る範囲の値のどれかの中にあるか。ファイルは同じパス、ディレクトリはその下、シンボルはファイルの部分が同じ（決定 8 の表） |

- `Sweep` は `NamedTuple`（`items: list[dict]`・`warnings: list[str]`）、`HeadRow` は `NamedTuple`（`number: int`・`ref: str`・`sha: str`・`same_repo: bool`）、`Checked` は `NamedTuple`（`field: CheckField`・`tree: Optional[str]`）。`tree` は、この呼び出しで merge-tree を打ち、`conflicted` が偽だったときだけ値を持つ。記録には書かず、呼び出し元（`run_check`）へだけ返す。
- `_checked` の再利用の条件（この関数だけが決める）:

  | 記録の確かめの欄 | `need_tree` | すること |
  | --- | --- | --- |
  | 組が違う・欄が無い | 何でも | merge-tree を打ち、`put_check` に書く |
  | 組が同じで `CONFLICT` | 何でも | 再利用する（マージのコミットにツリーを使わないため） |
  | 組が同じで `CLEAN` | 偽 | 再利用する（`tree` は None） |
  | 組が同じで `CLEAN` | 真 | merge-tree を打ち直す（マージに使うツリーを記録に持たせないため） |
  | 組が同じで `UNKNOWN` | 何でも | 再利用しない。merge-tree を打ち直す（一時の失敗が解けた後に照合を再開するため） |

  `need_tree` は、`run_check` がこの後マージのコミットを作りうるとき（作業場所が `"clean"` のとき）に真にする。一巡は作業場所を書き換えないので偽にする。`UP_TO_DATE` は `run_check` が `_checked` を呼ぶ前に決めるので、ここには来ない。
- 責務か失敗の扱いを変える既存の関数: `ci_cli._merged`（`outcome.merged` のとき `attach_sweep` を呼ぶ）、`GitHub.open_heads`（`open_head_rows` から導く。返す値は同じ）。ほかの呼び出しは引数を足すだけなので、モジュールマップに名前だけ置く。
- 呼ぶ側の決め方（詳細設計で決めた）: `_unit_rows` は、同じリポジトリかを `github_pulls.head_in_repo` で見分ける（REST の head のリポジトリが null の消されたフォークも偽にする）。これは、`ndf ci merge` が今フォークを見分ける形（`Pull.cross_repository`）と同じ判定である。
- `run_check`
  - 事前条件: 作業場所のブランチがユニットのブランチ（`--branch`）。`--remote`・`--base` は取得できる名前。`--repo` はユニットの PR のリポジトリ（テンプレートの `{{repo}}`。記録の位置を決める。省けば作業場所のリモートから決める）。
  - 引数 `--touches`: パスを 0 個以上受け取る（`nargs="*"`）。値が無ければ空の範囲として扱い、外のファイルを拾わない。空の配列を展開した `--touches --out …` の形も受け付ける。
  - 引数 `--require-pushed`: レビューと CI の待ちの直前の 3 か所だけが付ける。付けたときは、ほかの結果が `ok` でも、手元の HEAD が追跡参照 `refs/remotes/<remote>/<branch>` に含まれると分からなければ、リモートの先端も確かめる。追跡参照は、push のステップが `probe`（`git ls-remote` でリモートの先端が手元の HEAD と同じなら `git push` を打たない）で済んだと判定したときには進まず、作られもしないので、追跡参照だけでは push 済みかを決められないためである。含まれるかは `Git.is_ancestor("HEAD", <追跡参照>)` で 1 回読み、真なら push 済みとして `ok` を返す。次の 2 つは、どちらも追跡参照では push 済みかを決められない場合として、リモートの照会へ進む。
    - 祖先判定が偽のとき
    - 祖先判定が `GitError` のとき。追跡参照がまだ無いとき（push のステップが `probe` で済み、一度も `git push` を打っていないユニット）は、`git merge-base --is-ancestor` が参照エラー（終了コード 128）で失敗し、`Git.is_ancestor` は偽でなく `GitError` を上げる。ほかの理由で祖先判定が失敗したときも同じ例外になる

    この 2 つの失敗を種類で分けて扱わないのは、どちらの場合もリモートの照会が push 済みかを決めるからである。分けるには追跡参照があるかを別に読む必要があり、Git の起動が 1 回増える。祖先判定の `GitError` を「push していない」と読んで原因 `base_merged` を返すことはしない（push の経路へ戻る理由にならないため）。リモートの先端は既存の `Git.remote_head(remote, branch)` で 1 回読む。`git ls-remote` のパターンは末尾でも一致するので（`refs/heads/x` は `refs/heads/y/refs/heads/x` にも当たる）、`Git.remote_head` は完全な ref 名を渡し、返った行から名前が完全に同じ行だけを選ぶ。読んだ先端による判定は次の表のとおりで、上の行が先に当たる。

    | リモートの先端 | 判定 | 結果 |
    | --- | --- | --- |
    | 照会が失敗した（`GitError`） | push 済みかを決められない | 原因 `precondition`、理由「リモートの <branch> の先端を読めず、push 済みかを確かめられない」。push の経路へは戻さない |
    | ブランチが無い（None） | push していない | 原因 `base_merged`（push の経路へ戻す。「ユニットのプランと契約の宣言」） |
    | 手元の HEAD と同じ | push 済み | `ok` |
    | 手元にある SHA で、`Git.is_ancestor("HEAD", <先端>)` が真 | push 済み（別の作業場所が後のコミットを push した場合など） | `ok` |
    | 手元にある SHA で、祖先判定が偽 | push していない | 原因 `base_merged` |
    | 祖先判定が `GitError`（先端の SHA が手元に無い） | まだ決められない。偽と読まない | 下の取得へ進む |

    先端の SHA が手元に無いときは、`git_remote.fetch_ref(g, remote, "refs/heads/<branch>")` でリモートのブランチを 1 回取得し、取得した SHA で祖先判定をやり直す。`fetch_ref` は取得先を持たないので、追跡参照も作業場所も変えない。照会と取得の間に push されていれば、取得した SHA のほうが新しいので、それを使う。やり直した祖先判定が真なら `ok`、偽なら原因 `base_merged` を返す。取得が失敗したとき（`GitError`）と、やり直した祖先判定がまた `GitError` のときは、push 済みかを確かめられないので、照会の失敗と同じ原因 `precondition` で止める（理由「リモートの <branch> の先端 <SHA> を取得できず、push 済みかを確かめられない」）。未 push と読んで push の経路へ戻すと、push 済みの HEAD を送り直して non-fast-forward で断られるためである。`git ls-remote` は追跡参照で push 済みと分からないとき（祖先判定が偽か `GitError`）だけ打ち、取得は先端の SHA が手元に無いときだけ打つ。
  - 事後条件: `ok` で返ったとき、作業場所は書き換わっていない。原因 `base_merged` で返ったとき、HEAD が照合した HEAD とマージ先の SHA を親に持つマージのコミットに進んでいるか（`metrics.merged` が真）、手元の HEAD が push されていない（`--require-pushed`）。原因 `base_conflict` のとき、`MERGE_HEAD` が残り、コミットされていない。作業場所に衝突が展開されているか、作業場所のドライバがすべて解いて index に衝突が無いか、マージのコミットがフックで拒まれて結果が index に残っているかのどれかである。原因 `precondition` のとき、作業場所と index は変わっていない（元へ戻しきれなかったときだけは変わっており、残ったものが理由にある）。
  - 結果 JSON の `metrics`: `record`（記録のパス）・`merged`・`result`（記録に書いた結果）・`pair`（この回に照合したマージ先とユニットの SHA。組を得られなければ null）・`files`（修正担当へ渡すファイル。分岐の表のとおり和集合で、この回の値に固定する）。修正担当はブランチ共通の記録ではなく、この `metrics.files` と `metrics.pair` を読む（「ユニットのプランと契約の宣言」の `fix-base`）。
  - 副作用: `git fetch`・`git rev-parse`・`git merge-base --is-ancestor`・`git status`・`git diff` を起動する（`--require-pushed` のときは `git merge-base --is-ancestor` がもう 1 回。追跡参照で push 済みと分からなければ（追跡参照が無いときを含む）、さらに `git ls-remote` が 1 回。読んだ先端が手元の HEAD と違えば `git merge-base --is-ancestor` がもう 1 回。その先端の SHA が手元に無ければ、取得（`fetch_ref`。Git 2.41 以降で 1 回、それより前では 3 回）と祖先判定がもう 1 回ずつ）。記録の確かめの欄・外の欄・失敗の欄を書く。`--out` に結果 JSON を書く。
- 結果と終了コード: `run_check`・`sync_base`・`run_conflict_check` は結果 JSON だけを返し、`ci_cli.main` の `result.emit` が終了コードの表（`contracts/facts/exit-codes.json`）から終了コードを決める。この文書で「`ok`」「原因 `base_conflict`」「原因 `precondition`」「原因 `base_merged`」と書く結果の終了コードは、それぞれ 0・4・3・3 である。プランは終了コードでなく結果 JSON の `cause.kind` で次のステップを選ぶ（`core/plan/steps.py` は標準出力の最後の JSON の行から種類を読み、終了コードの表もルートの判定に終了コードを使わないと定める）。そのため、ステップには `exit_cause` を書かず、`on_cause` だけを書く。直接打つ利用者が受け取る終了コードも、ほかの `ndf ci` のサブコマンドと同じ表の値になる。
- 原因 `base_merged` は新しく宣言する（`contracts/causes/base_merged.json`。意味は「確かめのステップがマージのコミットを作ったか、手元の HEAD が push されていない。push の経路へ戻る」、`exit` は `precondition`、`route` は `step`。既存の `unreviewed` と同じ形）。プランの検証（`model._kind_errors`）は `on_cause` の原因が宣言済みかを照合するので、宣言が無いとプランが流れない。
- `sweep_after_merge`
  - 事前条件: 打った作業ディレクトリが、マージした PR のリポジトリの clone（`g.remote_repo()` が `hub.repo` と同じ）。
  - 事後条件: 作業場所・ブランチ・index を書き換えない。
  - 手順: 最初に `record_branches(cwd, hub.repo, base + UNIT_INFIX)` で、このリポジトリのユニットのプランが書いた記録があるかを見る。ユニットの PR は、最初の push の直前の確かめのステップ（記録を書く）を通ってから開くので、開いたユニットの PR があれば記録もある。記録が無ければ、ネットワークを使わずに終える。Git は `record_branches` が管理領域を別の場所に置いたリポジトリで `git rev-parse` を起動するときを除いて使わない（「確かめの記録」の節の `base_record_path`）。あれば、clone の確かめ・GitHub の一覧・取得・照合へ進む。
  - 副作用: 記録が無いときは、記録の置き場を読むだけ（メインディレクトリを求める Git の起動 0〜1 回、通信なし）。あるときは、`git remote get-url`（1 回）・GitHub の一覧（1 回）・`git fetch`（1 回）・取得した SHA の読み取り（`git rev-parse` に全ブランチをまとめて 1 回）・一時の置き場の作成（1 回）・ユニットごとの `merge_check` と記録の書き込み（書き込みごとに古い組の判定で 0〜2 回。組が記録と同じか記録が無ければ 0 回）。
- `sync_base` の設定の読み方: `git config --get-regexp` は、設定の値を Git が使うときの形に直さずに返す。そこで、Git が `git pull` で解釈するのと同じ規則で読む。
  - 出力の形（git 2.53.0 で確かめた）: `-z` の出力は `キー\n値\0` の繰り返しで、キーは小文字になる（`pull.autostash`）。値を省いた設定（`[pull]` の下の `autoStash` だけの行）は、改行も値も無い `キー\0` になる。同じキーが複数の設定ファイルや複数の行にあれば、システム・利用者・リポジトリの順にすべて出る
  - どの値を検証するか: 2 つのキーで `git pull` の扱いが違うので、分けて読む（git 2.53.0 の `git -c <設定> pull` で確かめた）
    - `pull.ff`: 一覧の最後の値だけを解釈する。前の値は読めなくても構わない（`pull.ff=bad` の後に `pull.ff=only` があれば、`git pull` は成功して `only` を使う。順を逆にすると失敗する）
    - `pull.autoStash`（Git 2.51 以降だけ）: 出現順にすべての値を真偽値として検証し、1 つでも読めなければ読めないとする。すべて読めたときに最後の値を使う（`pull.autostash=bad` の後に `pull.autostash=true` があっても、`git pull` は `bad` を読めずに失敗する）
  - Git の版による違い: `git pull` が `pull.autoStash` を読むのは Git 2.51 からである（[Git 2.51 のリリースノート](https://github.com/git/git/blob/master/Documentation/RelNotes/2.51.0.adoc) の「"git pull" learned to pay attention to pull.autostash configuration variable」）。2.50 以前の `git pull` は `pull.autoStash` を読まず、マージでは `merge.autoStash` だけに従う。この設計でも同じにする
    - 一覧に `pull.autostash` があるときだけ、`git version` を 1 回打って版を読む。無ければ版を読まない（通常の設定では Git の起動が増えない）
    - 2.51 以降なら、上の規則で検証して `--autostash` か `--no-autostash` を渡す
    - 2.50 以前なら、`pull.autostash` の値を検証も解釈もせず、autostash の引数を付けない。`git merge` が `merge.autoStash` を読むので、これまでの `git pull` と同じく、`merge.autoStash=false` の利用者の変更は退避しない
    - 版を読めないとき（`git version` の失敗や、`git version <数>.<数>` で始まらない出力）は、どちらの版として読むかで未コミットの変更を退避するかが変わりうる。そこで、`pull.autoStash` を読んだ結果（2.51 以降の扱い）と、読まない結果（2.50 以前の扱い。`merge.autostash` の最後の値で、未設定なら偽）を比べる。同じなら autostash の引数を付けずに進む（`git merge` が `merge.autoStash` を読み、どちらの版でも同じ結果になる）。違うとき、または片方の値を読めないときは、`git merge` を打たずに原因 `precondition` と理由「Git の版を読めず、pull.autoStash に従って未コミットの変更を退避するかを決められない」を返す。利用者の変更を、これまでと違う形で退避しないためである
    - 版の読み取りの代わりの案と比べた結果（起動の数は `pull.autoStash` を書いた利用者の `base-sync` 1 回あたり）

      | 案 | Git の起動 | 使える条件 | 採るか |
      | --- | --- | --- | --- |
      | 毎回 `git version` を打つ（この設計） | 1 回。`pull.autostash` が無ければ 0 回 | いつでも | 採る |
      | 外部 CLI の版の記録（`cli_floor.version`。実行ファイルのパス・更新時刻・大きさが同じなら記録を使い回す）から引き継ぐ | 実行ファイルごとに最初の 1 回だけ。以後は 0 回 | 版の表（`contracts/domains/cli-floors.json`）に git の行があること。今は `gh`・`claude`・`codex` の 3 行だけで、git の行は無い | 採らない。git の行を足すと、表の決まりで、NDF が git に渡すサブコマンドと引数をすべて `help` の欄に載せ、毎日の照らし合わせ（`scripts/plugin-deps.py`）の対象にする必要がある。この PR の範囲を大きく超える。行が足されたときは、この案へ切り替えられる |
      | ほかのステップが読んだ版を引き継ぐ | — | 版を読んでいる既存のステップが無い。`merge_check` と `fetch_ref` は、版でなく終了コードで古い Git を見分けている | 使えない |
      | 版を読まず、`pull.autoStash` をいつも読む | 0 回 | — | 採らない。2.50 以前で `merge.autoStash=false` の利用者の変更を退避してしまう |
  - `pull.ff` の値: 最後の値が小文字の `only` と一致すれば、Git を起動せずに `--ff` にする。`only` は Git の真偽値の語ではないので、真偽値として先に読む `git pull` と同じく有効な値として受け付ける。`--ff-only` にしないのは、これまでの `git pull --no-rebase --no-edit` と同じにするためである。`git pull` は、コマンド行で `--no-rebase` を指定されると、設定から得た `--ff-only` を `--ff` に置き換える（[Git 2.53.0 の pull の実装](https://github.com/git/git/blob/v2.53.0/builtin/pull.c#L1049)。2.38.0 にも同じ処理がある）。そのため、これまでも `pull.ff=only` の利用者の分岐した履歴はマージで取り込まれ、衝突すれば修正担当へ渡っていた。それ以外の値は下の真偽値の読み方で読み、真で `--ff`、偽で `--no-ff` にする
  - サブモジュール: `sync_base` は、`git pull` がサブモジュールに対して行う 2 つの処理（マージの前の取得と、マージの後の切り替え）を、上書きの防止を保ったまま自分で行う。どちらも、作業場所に `.gitmodules` があるときだけ行う（ファイルがあるかを見るだけで、無ければ Git の起動は増えない）
    - これまでの `git pull` の振る舞い: 取得では、`git fetch` の既定（`on-demand`）か `fetch.recurseSubmodules`・`submodule.recurse` の設定に従い、取得したコミットで変わったサブモジュールのコミットも取得していた。マージの後は、`submodule.recurse` が真なら `git submodule update --recursive --checkout` を打っていた（[Git 2.53.0 の pull の実装](https://github.com/git/git/blob/v2.53.0/builtin/pull.c#L1176-L1178)）。取得に失敗すれば、マージせずに失敗で終わっていた（[同](https://github.com/git/git/blob/v2.53.0/builtin/pull.c#L1025-L1026)）
    - この設計で `git pull` と同じ処理をそのまま使えない理由: 親の取得に使う `fetch_ref` の `git fetch --porcelain` は、設定によらずサブモジュールの再帰の取得を止める（[Git 2.53.0 の fetch の実装](https://github.com/git/git/blob/v2.53.0/builtin/fetch.c#L2489-L2502)）。また、`git submodule update --checkout` は各サブモジュールで `git checkout -q` を打ち、既定では無視対象のファイルを上書きする（[Git 2.53.0 の submodule--helper](https://github.com/git/git/blob/v2.53.0/builtin/submodule--helper.c#L2191-L2197)）。上書きされたファイルは Git からは戻せないので、使わない
    - 再帰の設定: `fetch.recurseSubmodules` があればその最後の値、無ければ `submodule.recurse` の最後の値（真なら取得する、偽なら取得しない）、どちらも無ければ `on-demand`（取得する）とする。`git fetch` と同じ優先順位である。2 つの設定は、設定を読む 1 回の `git config --get-regexp` に含める（正規表現に `fetch\.recursesubmodules` を足す）。`on` と `on-demand` は区別せず、どちらも下の「変わったサブモジュール」だけを取得する。マージに要るのは変わったサブモジュールのコミットだけだからである
    - マージの前の取得: 再帰の設定が取得しない値でなければ、`fetch_ref` で取得した親の SHA を固定したまま、`git diff --raw -z --no-renames HEAD...<取得した SHA>` を 1 回打つ。モードが `160000`（サブモジュール）で、マージ先の側で変わったパスを選ぶ。そのうち作業場所で初期化されたサブモジュール（`<パス>/.git` がある）ごとに、マージ先の指すコミットが無ければ（`git -C <パス> cat-file -e <SHA>^{commit}` が失敗）、`git -C <パス> fetch --no-write-fetch-head` で既定のリモートを取得する。それでも無ければ、`git -C <パス> fetch --no-write-fetch-head <既定のリモート> <SHA>` で SHA を指定して取得する。親の `FETCH_HEAD` も、ほかの worktree と共有する親の参照も変えない
    - 取得に失敗したとき（指定した SHA を取得してもコミットが無いときを含む）は、`git pull` と同じく `git merge` を打たず、原因 `precondition` と理由「サブモジュール <パス> のコミット <SHA> を取得できない」を返す。コミットが無いままマージすると、両側が同じサブモジュールを進めた場合に、祖先関係で解けるはずの変更を衝突として修正担当へ渡すためである
    - マージの後の切り替え: `submodule.recurse` が真で、`git merge` が `started` で終わったときだけ行う。`git submodule status`（再帰しない）を打ち、親が指すコミットと違う（先頭が `+`）初期化済みのサブモジュールごとに、`git -C <パス> checkout -q --no-overwrite-ignore --detach <親が指す SHA>` を打つ。コミットが無ければ、先に上と同じ形で取得する。切り替えたサブモジュールの中に `.gitmodules` があれば、そのサブモジュールを親として同じ手順を繰り返す（入れ子のサブモジュールも同じ保護で切り替える）。初期化されていないサブモジュール（先頭が `-`）は、`git submodule update`（`--init` なし）と同じく切り替えない
    - 切り替えが断られたとき（無視対象か追跡していないファイルを上書きする・サブモジュールに未コミットの変更がある・取得できない）は、そのサブモジュールの作業ツリーを変えずに止める。マージのコミットは残し、原因 `precondition` と理由「サブモジュール <パス> を <SHA> へ切り替えられない（<Git の理由>）。ファイルを移すか変更をコミットしてから、同じステップを再実行する」を返す。再開の手順は `ndf ci base-sync` の再実行だけである。再実行では `git merge` は取り込み済みで何も変えず、切り替えを同じ保護でやり直す。利用者に `git submodule update` を打たせる案内はしない（その手順は無視対象のファイルを上書きするため）
  - 真偽値の読み方: Git の真偽値の規則で読む。整数の書式（16 進・`k` などの単位・範囲）は自分で解釈せず、Git に任せる
    - 次の値は自分で読む。文字の大小は区別しない。値を省いた設定と `true`・`yes`・`on` は真、空の文字列と `false`・`no`・`off` は偽である
    - それ以外の値（数字を含む値など）は、その値ごとに `git config --file /dev/null --type=bool --default <値> --get ndf.value` を 1 回打ち、Git に解釈させる。`--file /dev/null` で利用者の設定を読まず、渡した値だけを解釈させる。標準出力の `true`・`false` を使い、終了コードが 0 でなければ読めない値とする。git 2.53.0 では、`0x10`・`1k`・`-1` が真、`0k` が偽になり、`08`・`2147483648`・`1.0` は読めなかった
    - Git に任せる理由: 整数の書式と範囲（基数の自動判定・単位・`int` の範囲）を自前で写すと、Git の実装と食い違ったときに、Git が受け付ける設定で `base-sync` が止まる。代わりの案の自前の解釈は、この食い違いのおそれと引き換えに起動を省く案なので採らない
    - Git の起動が増えるのは、利用者がこうした値を書いたときだけである。上の語・`only`・未設定のときは増えない
    - `merge.autostash` と `submodule.recurse` も同じ読み方で読む。`merge.autostash` を読むのは、版を読めないときの比べだけである
    - `fetch.recursesubmodules` は、最後の値が小文字の `on-demand` ならそのまま、それ以外は同じ読み方で真偽値として読む。`merge.ff` は、`refused` の理由を分けるためだけに、最後の値が小文字の `only` かを比べる（解釈はしない。`git merge` が自分で読む）
  - 読めない値: `pull.ff` の最後の値が `only` でも真偽値でもないとき、Git 2.51 以降で `pull.autoStash` の値のどれかが真偽値でないときは、`git pull` が失敗するのと同じく、`git merge` を打たずに原因 `precondition` と理由「<キー> の値 <値> を読めない」を返す
- `_driver_involved`
  - 副作用: `git config --get-regexp -z '^merge\.'`（1 回）。ドライバか `merge.default` があれば、`git diff --name-status -M -z` を 2 回と `git check-attr -z --stdin merge` を 1 回起動する。
  - 確かめた振る舞い（git 2.53.0）: `git config --get-regexp` は一致が無いと終了コード 1 を返す。`-z` の出力は `キー\n値\0` の繰り返しである。`check-attr -z --stdin merge` は `パス\0merge\0値\0` の三つ組を返し、値は名前・`set`・`unset`・`unspecified` である。`git diff --name-status -M -z` の改名は `R<類似度>\0元\0先\0` の形である。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `run_check` | 終わっていないマージが残っている | 利用者の手のマージ・修正担当の途中の停止 | `_worktree_state` が `"merging"` | 止める。作業場所と index を残し、記録に理由を書く | 結果 JSON の `cause.kind` が `precondition`、理由は「作業場所に終わっていないマージがある。`git commit` で終えるか `git merge --abort` で取り消してから再開する」 | 利用者が終えるか取り消した後、同じ回でも新しい回でも再実行できる |
| `run_check` | 未コミットの変更がある | worker の作業の途中・手の編集 | `_worktree_state` が `"dirty"` | 確かめと記録だけをして、作業場所を書き換えず `ok` で進む | `warnings` に理由。`ok` | 再実行できる |
| `run_check` | `git fetch`・SHA の読み取りの失敗（組を得る前） | 通信・参照が無い | `GitError` | 確かめの欄は書かない（照合していない組を書かないため）。失敗の欄（`put_failure`）に理由を書き、`ok` で進む（決定 6） | `warnings` に理由。`metrics.pair` は null。`ok` | 再実行できる |
| `run_check` | merge-tree の失敗（組を得た後） | git の一時の失敗 | `GitError` | その組で記録の結果を `UNKNOWN` にして `ok` で進む。次の回は同じ組でも照合し直す（`_checked` の表） | `warnings` に理由。`ok` | 再実行できる |
| `run_check` | Git が 2.41 より前 | `--attr-source` が無い | `AttrSourceUnsupported` | 記録は `UNKNOWN`（理由: Git が古く設定を外した照合ができない）。作業場所が `"clean"` でマージ先が HEAD に入っていなければ、ドライバが関わるときと同じ作業場所のマージ（`_merge_in_worktree`）で取り込む。これまでの `base-sync` と同じ取り込みになり、最初の push の前の取り込みは失われない | 分岐の表の「ドライバが関わる」行と同じ。`warnings` に理由 | 再実行できる |
| `run_check` | 確かめの後にブランチ・HEAD・作業場所が変わった | 利用者のコミット・切り替え・`git reset` | `hold_branch` が、押さえるとき（`update-ref` の `prepare`）か、押さえた後の確かめで `Unmoved` を上げる | 作業場所を書き換えず、`UNKNOWN` と理由で `ok` | `warnings`。`ok` | 次の回が新しい HEAD で確かめ直す |
| `run_check` | 押さえられない | ほかの Git の操作が `index.lock` か参照のロックを持っている・前の強制終了で `index.lock` が残っている | `hold_branch` の `Unmoved` | 作業場所を書き換えず、`UNKNOWN` と理由（`index.lock` のパス）で `ok` | `warnings`。`ok` | ほかの操作が終わった後に再実行できる。残った `index.lock` は、Git の案内と同じく利用者が消す |
| `_merge_clean`・`_merge_in_worktree` | 無視対象か追跡していないファイル・未コミットの変更を上書きする | マージ先が変えたパスに利用者のファイルがある | 反映の `git merge --ff-only --no-overwrite-ignore` が断り、`Hold.advance` が偽 | 作業場所を変えず、`UNKNOWN` と理由で `ok`（`metrics.merged` は偽）。ファイルの中身は元のまま残る | `warnings`。`ok` | ファイルを移した後に再実行できる |
| `_merge_clean`・`_merge_in_worktree` | `commit-tree`・作業場所の設定の `merge-tree` の失敗 | オブジェクトが無い・マージドライバの異常終了 | `GitError` | 押さえる前なので何も変わらない。`UNKNOWN` と決まった文の理由で `ok`。Git とドライバの標準エラーは載せない | `warnings`。`ok` | 再実行できる |
| `hold_branch` | 書き換えの途中か確定で失敗した | 容量・参照の確定の失敗・index の置き換えの失敗 | `OSError`・`GitError` | `Hold.undo` がブランチ・index・作業場所・マージの途中を表すファイルを戻す。`UNKNOWN` と理由で `ok`。参照を確定した後の失敗（index の置き換え）では、`ORIG_HEAD` だけは戻さず、確かめた HEAD を指したまま残る | `warnings`。`ok` | 再実行できる |
| `hold_branch` | 途中で失敗し、元へ戻しきれなかった | 反映の後に、戻すファイルの場所へビルドなどがファイルを作った・復旧も容量で失敗した | `Hold.undo` が `Unrestored` を上げる（`git checkout --no-overwrite-ignore` が断る） | 作られたファイルは消さない。戻せるものは戻し、戻せなかったものを理由に書いて止める | 原因 `precondition`、理由「…作業場所を元へ戻しきれなかった: <残ったもの>。`git status` で残った変更を確かめ、取り除いてから再開する」 | 利用者が取り除いた後に再実行できる |
| `run_check` | `post-merge` フックか `git rerere` が失敗した | 利用者のフックの失敗 | `_run_after` の `GitError` | マージの結果は変えない（`git merge` と同じ） | `warnings` に決まった文。出力は載せない | 再実行は不要 |
| `run_check` | 記録を書けない | ロック・容量 | `filelock.Timeout`・`OSError` | 理由を `warnings` に足して進む | `warnings`。確かめの結果で決まる結果 | 再実行できる |
| `run_check` | 展開の後の `git commit` がフックで拒まれる | `pre-commit` の失敗 | `_worktree_merge`（ドライバが関わる経路） | `MERGE_HEAD` と index を残し、コミットが拒まれたことを示す決まった文を結果に書き、修正担当へ渡す（決定 5 の表）。フックが標準エラーに出した文字列は、トークンなどを含みうるので結果に載せない | 原因 `base_conflict`、`metrics.merged` は偽 | 修正担当が終えるまで、次の確かめのステップは原因 `precondition` で止まる |
| `sweep_after_merge` | clone の外・別のリポジトリ | `--repo` が clone と違う | `record_branches` の `PlaceError`、`g.remote_repo()` と `hub.repo` の比較 | 確かめず、`items` に「確かめられない」（理由: 対象のリポジトリの clone が無い）を 1 件、`warnings` に足す。記録は書かない | `ndf ci merge` の `status` は変えない | 再実行は不要（ユニットのプランの確かめが同じ衝突を拾う） |
| `sweep_after_merge` | 段階 A: 対象の一覧を得る前の失敗（記録の置き場・GitHub の一覧） | 通信・上限 | `PlaceError`・`GitHubError` | PR もブランチも分からないので、`items` に PR 番号の無い「確かめられない」を 1 件と、`warnings` に 1 行を足す。ブランチの記録は書かない | `status` は変えない | 再実行できる |
| `sweep_after_merge` | 段階 B: PR は分かったが SHA の組を得られない（`git fetch`・SHA の読み取りの失敗、取得した head が一覧の SHA と違う） | 通信・取得の間の push | `GitError`・`_fetch_units` の比較 | 対象の PR ごとに `items` へ「確かめられない」と理由を足し、`warnings` に 1 行を足す。ブランチの記録には、確かめの欄でなく失敗の欄（`put_failure`、`create=False`）に理由を書く。古い追跡参照の SHA を今回の組として書かない | `warnings` | 再実行できる。ユニットの次の確かめのステップが組を取り直す |
| `sweep_after_merge` | 段階 C: 組を得た後の照合の失敗 | merge-tree の失敗・Git が 2.41 より前 | `GitError`・`AttrSourceUnsupported` | その PR の組で確かめの欄を `UNKNOWN` と理由で書き、`items` と `warnings` に足す | `warnings` | 再実行できる（`UNKNOWN` は再利用しない） |
| `sync_base` | 無視対象か追跡していないファイルを上書きするのでマージが始まらない | マージ先が追加したパスに利用者のファイルがある | `untracked_in_the_way` が重なるファイルを返す。fast-forward のときは `git merge --no-overwrite-ignore` も断る（`MERGE_HEAD` を作らず、HEAD も変わらない） | 作業場所を変えず止める。修正担当へ渡す衝突（`base_conflict`）と分ける | 原因 `precondition`、理由「マージ先が追加したパスに、作業場所の追跡していないか無視対象のファイルがある（<パス>）。移すか消してから再開する」 | 利用者がファイルを移した後に再実行できる |
| `sync_base` | 履歴が分岐していて fast-forward できないのでマージが始まらない | `pull.ff` が未設定で、`merge.ff` の最後の値が `only`（`git merge` が自分で読む） | `git merge` が `refused` で終わり、`merge.ff=only` で、`git merge-base --is-ancestor HEAD <取得した SHA>` が偽 | 作業場所を変えず止める。上書きの拒否とは別の理由を返す | 原因 `precondition`、理由「merge.ff=only のため、分岐した履歴を fast-forward で取り込めない。手で取り込むか、pull.ff を設定してから再開する」 | 利用者が取り込むか設定を変えた後に再実行できる |
| `sync_base` | 終わっていないマージが残っている | 利用者の手のマージ | `_worktree_state` が `"merging"` | `git fetch` も `git merge` も打たない | 原因 `precondition`、理由は `run_check` と同じ | 終えるか取り消した後に再実行できる |
| `sync_base` | `pull.ff`・`pull.autoStash`（Git 2.51 以降）の値を読めない | 利用者の設定の誤り（`pull.ff=maybe` など） | 「`sync_base` の設定の読み方」の規則に当たらない | `git merge` を打たない（`git pull` も同じ設定で失敗する） | 原因 `precondition`、理由「<キー> の値 <値> を読めない」 | 利用者が設定を直した後に再実行できる |
| `sync_base` | Git の版を読めず、`pull.autoStash` の扱いで退避するかが変わる | `git version` の失敗・見慣れない出力 | 2.51 以降と 2.50 以前の扱いの結果が違う（「`sync_base` の設定の読み方」） | `git merge` を打たない | 原因 `precondition`、理由「Git の版を読めず、pull.autoStash に従って未コミットの変更を退避するかを決められない」 | 利用者が `pull.autoStash` を外すか `merge.autoStash` と合わせた後に再実行できる |
| `sync_base` | マージの前にサブモジュールのコミットを取得できない | 通信・サブモジュールのリモートにコミットが無い | サブモジュールでの `git fetch` の失敗か、取得の後も `git cat-file -e` が失敗 | `git merge` を打たない（`git pull` も取得の失敗でマージしない） | 原因 `precondition`、理由「サブモジュール <パス> のコミット <SHA> を取得できない」 | 通信が戻った後に再実行できる |
| `sync_base` | マージの後にサブモジュールを切り替えられない | 無視対象か追跡していないファイルの上書き・サブモジュールの未コミットの変更・取得の失敗 | `git -C <パス> checkout -q --no-overwrite-ignore --detach <SHA>` の終了コードが 0 でない | そのサブモジュールの作業ツリーを変えない。マージのコミットは残す（`git pull` もマージの後の更新の失敗ではマージを戻さない） | 原因 `precondition`、理由「サブモジュール <パス> を <SHA> へ切り替えられない（<Git の理由>）。ファイルを移すか変更をコミットしてから、同じステップを再実行する」 | 同じステップを再実行できる。再実行では `git merge` は何も変えず、切り替えを同じ保護でやり直す |
| `open_head_rows` | ページ数の上限 | PR が多すぎる | `GitHub.pages` の `GitHubError` | 例外を上げ、`sweep_after_merge` が段階 A として受ける | `warnings` | 再実行できる |

理由: 確かめの失敗でマージの結果を変えない（決定 6）。失敗を段階で分けるのは、確かめの欄に載る組を、実際に照合したか照合を試みた組だけにするためである。ユニット自身の確かめのステップも同じ考え方で、組を得る前の失敗は失敗の欄へ、組を得た後の失敗は確かめの欄の `UNKNOWN` へ書く。反映できなければ `UNKNOWN` に直して `ok` にするのは、確かめの後に HEAD が先へ進んだときに、古いツリーのマージを残さないためである。元へ戻しきれなかったときだけ止めるのは、変わった作業場所を「変更なし」として次のステップへ渡さないためである。

### 分岐の条件と結果

`run_check` が、確かめの結果と作業場所の状態から何をするか。上の行が先に当たる。マージ先が HEAD に入っているか（`git merge-base --is-ancestor <マージ先> HEAD`）は、`merging` の判定の後、`_checked` の前に 1 回だけ読む。入っていれば `UP_TO_DATE` を記録に書き、merge-tree を打たない。作業場所を書き換える行（「すること」に `_merge_clean`・`_merge_in_worktree` がある行）は、どちらも `hold_branch` で押さえて書き換える。下の表の「進めなければ」は、確かめたときから動いていた・押さえられない・上書きになる・途中で失敗して元へ戻した、のどれかで、`UNKNOWN` で `ok` にする。どの行でも、元へ戻しきれなければ原因 `precondition` にする。`--require-pushed` の確かめは、表のどの行でも結果が `ok` になったときにだけ、最後に行う。

| 作業場所の状態 | マージ先が HEAD に入っているか | 確かめの結果 | ドライバが関わるか | することと結果 |
| --- | --- | --- | --- | --- |
| `merging` | — | — | — | 書き換えず原因 `precondition` |
| 何でも | 入っている | `UP_TO_DATE` | — | 何もせず `ok`（`merged` は偽） |
| `dirty` | 入っていない | 何でも | — | 書き換えず `ok` |
| `clean` | 入っていない | `UNKNOWN`（Git が古い以外の失敗） | — | 書き換えず `ok` |
| `clean` | 入っていない | `UNKNOWN`（Git が 2.41 より前） | 判定しない | 下の「関わる」行と同じ作業場所のマージで取り込む |
| `clean` | 入っていない | `CLEAN` | 関わらない | `_merge_clean`（親は照合した HEAD とマージ先）。進めば原因 `base_merged`（`merged` 真）、進めなければ `UNKNOWN` で `ok` |
| `clean` | 入っていない | `CLEAN` | 関わる | `_merge_in_worktree`。`STARTED` なら `git commit`（成功で原因 `base_merged`・`merged` 真、拒まれれば原因 `base_conflict`）。`CONFLICTED` は原因 `base_conflict`。進めなければ `UNKNOWN` で `ok` |
| `clean` | 入っていない | `CONFLICT` | — | `_merge_in_worktree`。`CONFLICTED` なら衝突を作業場所に出して原因 `base_conflict`。`STARTED`（作業場所の設定のドライバがすべて解いた）でもコミットせず、`MERGE_HEAD` を残して原因 `base_conflict`。進めなければ `UNKNOWN` で `ok` |

- 修正担当へ渡すファイル（`metrics.files`）: 記録に書いた確かめの衝突したファイルと、`_merge_in_worktree` が返した衝突したファイルの和集合（重複を除く）。`CONFLICT` の行で `STARTED` のときは、作業場所の衝突が無いので、確かめで見つけたファイルだけになる。修正担当は、マーカーの無いこれらのファイルも両側の変更が残っているかを確かめる（設計書の決定 5 の 3）。
- 「ドライバが関わるか」を判定できないとき（`_driver_involved` が `GitError`）は、関わると扱う。これまでの `base-sync`（`git pull`）と同じ結果になる側へ倒すためである。
- 記録の結果の再利用は `_checked` の表だけが決める。`UNKNOWN` は再利用しない。
- 繰り返しの終わる条件: ユニットごとの確かめは、一巡で PR の数（`open_head_rows` のページ数に上限あり）を超えない。計算量は PR 数 N に対し merge-tree が N 回、`git fetch` と一時の置き場の作成が 1 回。

### 反映の Git の起動の数

確かめ（設定を外した merge-tree）が終わってから結果を返すまでに、NDF が直接起動する Git を数えた（2026-12-12、Git 2.53.0、`git worktree add` で作った作業場所で `ndf ci base-check` を打ち、起動を記録した）。「承認した形」は、状態を読み直してから `git merge` を直接打つ形（コミット `3705cf628a`）である。

| 経路 | 承認した形 | 今の形 | 今の形の内訳 |
| --- | --- | --- | --- |
| 衝突なし | 7 回 | 7 回 | `commit-tree`・`rev-parse --show-toplevel`・`update-ref --stdin`・`symbolic-ref HEAD`・`status`・`merge --ff-only`・`hook run post-merge` |
| 衝突あり | 8 回（追跡していないファイルがあれば 9 回） | 9 回 | `merge-tree`・`commit-tree`・`rev-parse --show-toplevel`・`update-ref --stdin`・`symbolic-ref HEAD`・`status`・`merge --ff-only`・`update-index --index-info`・`rerere` |

sparse checkout の作業場所では、今の形に 2 回（`config core.sparseCheckout`・`sparse-checkout reapply`）が加わる。途中で失敗して元へ戻すときは、さらに最大 5 回（`update-ref`・`rev-parse`・`checkout` と、sparse checkout の 2 回）が加わる。どの起動も通信をしない。

押さえることと展開を別の起動に分ける理由: `git merge` は自分で `index.lock` を取って放すので、確かめから反映までを 1 つのロックで覆えない。NDF がロックを持ち続け、その中で確かめと反映を打つ必要がある。衝突の展開で、マージした結果を作る起動（`merge-tree`）と作業場所へ進める起動（`merge --ff-only`）を分けるのは、無視対象のファイルの上書きを Git が断るのが fast-forward のときだけだからである。

より少ない起動の案との比較:

| 案 | 衝突ありの起動 | 同じ保護になるか |
| --- | --- | --- |
| 承認した形 | 8 回 | ならない。読み直しと `git merge` の間の切り替えと、確かめた後に作られた無視対象のファイルを守れない |
| 押さえた後、一時の管理領域で `git merge --no-commit --no-ff` を 1 回打って展開する（`merge-tree`・`commit-tree`・`update-index` が要らない） | 7 回（重なりを確かめる `ls-files`・衝突の一覧を含む） | ならない。ブランチは守れるが、fast-forward でないので無視対象のファイルを上書きする |
| `commit-tree` を省き、ツリーを `git read-tree -m -u` で展開する | 8 回 | ならない。`read-tree -m -u` は無視対象のファイルを上書きする |
| `rerere` を、設定が有効なときだけ打つ | 9 回 | なる。有効かを読む起動が 1 回要るので減らない |
| 作業場所の根の読み取り（`rev-parse --show-toplevel`）を、確かめの最初のブランチ名の読み取りとまとめる | 8 回 | なる。1 回（数ミリ秒）減る代わりに、`hold_branch` が呼び手に根を渡させる形になり、ほかから呼ぶときに根でない場所を渡せてしまう。取得 1 回（1 秒前後）に比べて小さいので採らない |

同じ保護を満たす案のうち、1 回より多く減らせるものは見つからなかった。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 対象のブランチ名の形 | 定数 | `ci_base_record.UNIT_INFIX` | `"-u"`（`<base>-u` で始まる） |
| 対象の下調べの接頭辞 | 導出 | `sweep_after_merge` が `record_branches` に渡す | `<base>-u`（記録に書いたブランチ名をこの接頭辞で選ぶ） |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 別のユニットのプランの確かめのステップ・一巡 | 元のリポジトリのオブジェクトの置き場 | 排他しない。merge-tree が書くのは内容で決まる ID のオブジェクトで、同じ内容なら同じ ID になるため | 同じ組で何度打っても同じツリー。中断しても到達できないオブジェクトが残るだけ |
| 同じユニットの worker と確かめのステップ | ユニットの作業場所 | プランのステップの切れ目でだけ書き換える（決定 3）。未コミットの変更があれば書き換えない（I4） | 打ち直しても同じ判定になる |
| 利用者のほかの Git の操作と確かめのステップの反映 | ユニットの作業場所の index・HEAD・ブランチ | 反映の間、`index.lock` と、HEAD・ブランチの参照のロックを持つ（`hold_branch`）。どれかを取れなければ、待たずに書き換えをやめる | 失敗すれば元へ戻す。強制終了では `index.lock` が残り、次の確かめは書き換えずに進む |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `run_check` | 結果 JSON（`metrics.record`・`metrics.merged`・`metrics.result`・`metrics.pair`・`metrics.files`）と、衝突・外のファイル・確かめられない理由の `warnings` | `--out` の結果 JSON（標準出力にも同じ） | 認証の値・環境変数の値 |
| `attach_sweep` | PR ごとの `kind: "base_check"` の項目（番号・ブランチ・結果・衝突したファイル・理由） | `ndf ci merge` の結果 JSON | 同上 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `add_base_check` | `ci_queue_check.add_queue_check` | 読んだ | 同じ登録の形を使う |
| `run_check`・`_worktree_state` | `Git.attempt`・`Git.rev_parse` | 読んだ | 使う（`MERGE_HEAD` は `rev-parse -q --verify MERGE_HEAD` の終了コード 1 で無いと読む） |
| `_merge_clean`・`Hold.advance` | `Git.merge_ff`・`git_index.commit_tree` | 読んだ | 使う（`Git.merge_ff` に `--no-overwrite-ignore` を渡す） |
| `hold_branch` | `git_index.move_head`・`git_isolated.scratch_index`・`git_layout.layout_of` | 読んだ | `move_head` は参照だけを進め、ロックを持ち続けられないので使えない。`scratch_index`・`layout_of` は使う |
| `Hold.undo` | `Git.checkout_detached` | 読んだ | 使う（`--no-overwrite-ignore` を渡せるように、`git checkout` に足す引数を受ける形にする） |
| `merge_to_expand` | `git_merge.merged_tree`・`Scratch.run` | 読んだ | `merged_tree` は終了コードと衝突の行を捨てるので使えない。`Scratch.run` は使う |
| `run_check` の `--require-pushed` | `Git.remote_head` | 読んだ。完全な ref 名で `git ls-remote` を 1 回打ち、名前が同じ行だけを読む。照会できなければ `GitError` | 使う |
| `sync_base` | `git_remote.fetch_ref` | 読んだ。`--porcelain` の出力から、その呼び出しが取得した SHA を返す。2.41 未満の Git では `ls-remote` で読んだ SHA を取得する | 使う（共有の `FETCH_HEAD` を読まない） |
| `conflict_verdict`・`run_conflict_check` | `final_gate_decide.before_ci_wait`・`Pull.merge_state` | `grep -rn 'mergeStateStatus\|merge_state' src/ndf` | `before_ci_wait` は `mergeable` も見るので使えない。PR の読み取りは `Pull.merge_state` を使う |
| `_outside_of` | `Git.changed_files` | 読んだ（`-z` で読む） | 使う |
| `_unit_rows`・`open_head_rows` | `GitHub.open_heads`・`github_pulls.head_in_repo` | 読んだ | `open_heads` は同じ一覧を読むので、`open_head_rows` から導く。`head_in_repo` を使う |
| `_fetch_units` | `git.tracking_refspec` | 読んだ | 使う（取得先を追跡ブランチの参照にして、SHA を `rev-parse` で読む） |
| `sweep_after_merge` | `Git.remote_repo` | 読んだ | 使う |
| `within` | `queue_decide.contains`・`overlaps` | 読んだ。キューが 2 本のプランを同時に流せるかの判定で、ディレクトリの値はどれとも重ならないと扱う（#1811） | 使えない（ここで知りたい「変えたファイルが触る範囲の中にあるか」と意味が違う）。`declares_dir`・`file_of`・`split_symbol`・`_norm` は使う |
| `_driver_involved` | `git config`・`check-attr` を呼ぶ既存の関数 | `grep -rn 'check-attr\|get-regexp' src/ndf` | 無い。新しく書く |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `run_check` | 分岐の表の各行を、一時のリポジトリで 1 行ずつ通す。マージのコミットは親が 2 つで、1 つ目が照合した HEAD、2 つ目がマージ先で、前の HEAD が祖先に残る。結果 JSON の `metrics.files` と `metrics.pair` がこの回の値になる | マージ先が HEAD に入っている組は merge-tree を打たず `UP_TO_DATE`（打つ回数を数える）。ドライバ `true`＋`merge.renames=false` で確かめに出ない衝突が作業場所に出て、`metrics.files` に両方が入る。`CONFLICT` の組で作業場所のドライバがすべて解いたとき、`MERGE_HEAD` が残り原因 `base_conflict` で、`metrics.files` に確かめで見つけたファイルが入る。無視対象のファイルとマージ先の追加したパスが重なるとき、無視対象のファイルの中身が残り `UNKNOWN` の `ok`（`_merge_clean` と `_merge_in_worktree` の両方の経路。反映の直前に作られたファイルも）。sparse checkout の範囲の外のファイルが展開されない。`post-merge` フックが確定したブランチと index を見て動き、`ORIG_HEAD` が進める前の HEAD を指す。`rerere` の記録した解決が再利用される。終了コードが衝突で衝突の行が無いときも原因 `base_conflict` | 終わっていないマージで原因 `precondition` とし、作業場所と index が変わらない。フック（`pre-commit` が失敗）で拒まれて原因 `base_conflict`・`merged` 偽。取得失敗は確かめの欄を書かず失敗の欄に理由を書いて `ok`。確かめの後に HEAD を進める・戻す・ブランチを切り替えると、書き換えず `UNKNOWN` の `ok` で、その操作の結果が残る。展開の途中と index の置き換えの失敗で、ブランチ・index・作業場所が元へ戻る。反映の後に作られたファイルがじゃまで戻せなければ、ファイルを残して原因 `precondition`。マージドライバの出力が結果と記録に載らない。`merge_check` が `AttrSourceUnsupported` を上げると（`launch` の差し替え）、作業場所のマージで取り込み、記録は `UNKNOWN` |
| `_checked` | 組が違えば merge-tree を打って書く | 組が同じ `CONFLICT` と、`need_tree` が偽の `CLEAN` は打たない。`need_tree` が真の `CLEAN` は打ち直し、`tree` を返す | 同じ組で `UNKNOWN` を書いた後、次の呼び出しで merge-tree を打ち直し、成功すれば `CLEAN` に書き換わる |
| `sweep_after_merge` | ユニットの PR が 2 本のとき、`git fetch` が 1 回、記録が 2 件、`items` が 2 件 | 記録が無ければ Git の `remote get-url`・`fetch` も GitHub の一覧も呼ばない（呼んだ回数を数える）。マージ済み・閉じた PR・フォークの同名ブランチを選ばない | clone の外では記録を書かず「確かめられない」を 1 件。段階 A（一覧の失敗）は PR 番号の無い 1 件で記録を書かない。段階 B（取得の失敗・head が動いた）は確かめの欄を変えず失敗の欄だけを書く。段階 C は確かめの欄が `UNKNOWN`。例外を上げない |
| `run_check` の `--require-pushed` | 手元の HEAD が追跡参照に含まれれば、`git ls-remote` を打たずに `ok` | マージのコミットを作った後、結果を返す前に中断した状態（前の回の `base-check.json` に `merged: false` が残る）から再開すると、取り込み済みでも原因 `base_merged` を返す。push の後に打ち直すと `ok`。追跡参照が古く、リモートの先端が手元の HEAD と同じとき（push のステップが `probe` で済んだと判定した場合）も `ok` で、同じ経路を繰り返さない（リモートの先端は Git のテストダブルで返す）。追跡参照が無く（祖先判定が `GitError`）、リモートの先端が手元の HEAD と同じときも、`git ls-remote` を打って `ok` を返す。リモートの先端が手元に無い SHA（別の作業場所が HEAD の後にコミットを push した）のときは、`fetch_ref` で取得し直して祖先判定をやり直し、HEAD が祖先なので `ok`（`base_merged` にしない）。手元にあって HEAD を含まない先端なら原因 `base_merged` | `Git.remote_head` の照会が失敗すると原因 `precondition` で、`base_merged` にしない（push の経路へ戻らない）。手元に無い先端の取得が失敗したときと、取得の後も祖先判定が `GitError` のときも、原因 `precondition` |
| `run_check` の `--touches` | `--touches a/ --out x` を受け付ける | 空の配列を展開した `--touches --out x` を受け付け、外のファイルを拾わない（同じプロセスでパーサーに渡して確かめる） | — |
| `sync_base` | 終わっていないマージが無ければ取得とマージを打ち、`started` で `ok`、`conflict` で原因 `base_conflict`。マージに渡す SHA は `fetch_ref` が返した SHA で、`FETCH_HEAD` を読まない | 無視対象のファイルとマージ先の追加したパスが重なるとき、`refused` で原因 `precondition`（`base_conflict` にしない）。`pull.ff=only` で履歴が分岐しているとき、`git merge` に `--ff` を渡し、マージのコミットで取り込んで `ok`（これまでの `git pull --no-rebase` と同じ。衝突すれば原因 `base_conflict`）。`pull.ff=false` で `--no-ff`、`pull.ff=true` で `--ff`、未設定で方針の引数を付けない。`pull.ff=true` と `merge.ff=only` を両方設定したとき、`--ff` を渡して分岐した履歴もマージで取り込む。`pull.autoStash=false` と `merge.autoStash=true` を両方設定したとき `--no-autostash` を渡し、`pull.autoStash=true` で `--autostash`、未設定で付けない。`pull.ff=off` と `pull.ff=No` で `--no-ff`、`pull.ff=on` で `--ff`。値を省いた `pull.autostash`（出力が `キー\0`）で `--autostash`。`pull.ff` が 2 回出たときは最後の値だけを読む（`off` の後に `only` で `--ff`、`bad` の後に `only` でも `--ff`）。`pull.autostash` が `bad` の後に `true` のときは、最後の値が読めても原因 `precondition`（Git 2.51 以降）。Git の版は 2 つの範囲で確かめる（`git version` は Git のテストダブルで返す）。2.51 以降（`git version 2.51.0`）では、`pull.autoStash=true` と `merge.autoStash=false` で `--autostash` を渡す。2.50 以前（`git version 2.50.1` と `2.40.0`）では、同じ設定で autostash の引数を付けず、`pull.autostash=bad` でも止めずにマージする。版を読めない出力では、`pull.autoStash=true` と `merge.autoStash=false` なら `git merge` を打たずに原因 `precondition`。`pull.autoStash=true` と `merge.autoStash=true` なら autostash の引数を付けずにマージする。`pull.autostash` が一覧に無ければ `git version` を打たない。`pull.ff=only` では、真偽値の解釈のための Git を起動せずに `--ff` を渡す（呼んだ回数を数える）。`pull.ff` が未設定で `merge.ff=only`、履歴が分岐しているとき、`refused` で原因 `precondition` と fast-forward できない理由（上書きの理由と別）。同じ設定で fast-forward できる組の上書きの拒否は、上書きの理由になる。`.gitmodules` が無ければ、サブモジュールの取得と切り替えの Git を起動しない（呼んだ回数を数える）。`.gitmodules` があり、マージ先が初期化済みのサブモジュールを手元に無いコミットへ進めたとき、`git merge` の前にそのサブモジュールで取得する。取得に失敗すれば `git merge` を打たずに原因 `precondition`。`fetch.recurseSubmodules=false` では取得しない。`submodule.recurse=true` でマージが `started` のとき、親が指すコミットと違うサブモジュールを `--no-overwrite-ignore` 付きの `checkout` で切り替え、入れ子のサブモジュールも同じ形で切り替える。`git submodule update` は打たない。`conflict`・`refused` のときと、`submodule.recurse` が未設定か偽のときは切り替えない（ここまでは Git のテストダブル）。サブモジュールの無視対象のファイルを更新先のコミットが追跡するとき、切り替えが断られてファイルの中身が残り、原因 `precondition` になることは、実 Git の統合テストで確かめる（一時のディレクトリで親とサブモジュールを作る）。その後の再実行で、`git merge` は何も変えず、切り替えだけをやり直す。数字を含む値は Git に解釈させ、Git のテストダブルが返す結果のとおりに扱う（`pull.ff=1k` が `true` なら `--ff`、`0k` が `false` なら `--no-ff`。`08`・`2147483648` で終了コード 128 なら原因 `precondition`）。`true`・`false` だけの設定では、解釈のための Git を起動しない（呼んだ回数を数える）。Git に解釈させるコマンドの形だけは、実 Git の統合テストを 1 本置いて確かめる（`0x10`・`1k` が真、`0k` が偽、`08`・`2147483648` が読めない。`merge_check` の統合テストと同じく一時のディレクトリで打つ）。`pull.ff=maybe` は `git merge` を打たずに原因 `precondition`（設定は Git のテストダブルで返す） | `MERGE_HEAD` があると返す Git のテストダブルで、`fetch` も `merge` も呼ばずに原因 `precondition`。子のプロセスを起動しない |
| `conflict_verdict` | `dirty` で HEAD が同じなら `"base_conflict"` | PR の HEAD が手元と違えば `dirty` でも None。`blocked`・`behind` は None | — |
| `run_conflict_check` | GitHub のテストダブルが返す PR で `conflict_verdict` の結果を返す（同じプロセスで呼ぶ） | — | PR を読めないとき原因 `precondition`（CLI の終了コードを確かめるなら 3） |
| `_driver_involved` | 属性 `merge=lockdrv` のファイルを両側が変えると真。片側だけなら偽 | 改名（`old`→`new`、`old` の内容変更）・日本語のパス・`merge.default` の上書き（一覧の最後の値）・`-merge` のファイル・`merge.default=text` | `git config` の一致が無い（終了コード 1）を空として扱う。`GitError` は真 |
| `_outside_of` | 触る範囲の外のファイルだけを返す | ディレクトリ `a/`・シンボル `a/b.py::f`・空の `touches`（空を返す） | 差分を読めないとき空にして理由を記録に書く |
| `within` | ファイル・ディレクトリ・シンボルの 3 形 | 根のディレクトリ（`/`）はすべてを含む。`a/` は `a/x.py` を含み `ab/x.py` を含まない | — |
| `attach_sweep` | `items` と `warnings` を足し、`status` は変えない | 一巡が空なら何も足さない | — |

## ユニットのプランと契約の宣言

満たす決定: 決定 4・5・7・9、受け入れ条件 5・6・16

分け方の理由: ステップの並びは設定で、関数を持たない。置き換える今の `base-merge`・`base-fetch` の役割は、設計書の決定 4 にある。プランは、これまでもステップの結果 JSON の `cause.kind` で次のステップを選んでいる（`on_cause`）。そのため、この設計では確かめのステップが結果を原因で返す。マージのコミットを作ったとき、または手元の HEAD が push されていないときは原因 `base_merged` を返し、その場所の push の経路へ戻る。衝突は原因 `base_conflict`、終わっていないマージは原因 `precondition` で返し、ほかは `ok` で次のステップへ進む。結果を読み替えるための別のステップ（以前の案の部品 `base-merged`）は置かない。確かめのステップ自身が原因を返せば、ユニット 1 本あたりのコマンドの起動が確かめの回数（通常 5 回、レビューの前に取り込んで戻ると 8 回）だけ減るためである（設計書の決定 4 の代償）。

確かめのステップは、配列に挿入するだけでは足りない。今の `impl.json` には、`review` と `ci` へ並びの順でなく分岐から入る辺がある（`review-head` と `head-reviewed` の `unreviewed` は `review` へ、`push-fixed` の `next` は `ci` へ進む）。そのため、下の表の「付け替える辺」もあわせて変える。最初の push の確かめは、今の `base-merge` の位置（`test` と `lint` の間）でなく、`lint` と `push` の間に置く。今の `lint` へは `base-sync`・`fix-push`・`fix-base`・`ci-local-before-review`・`ci-fix-lint-before-review`・`lint-test` の 6 つの辺が入り、`base-merge` の位置ではこれらの経路が確かめを通らずに push するためである（受け入れ条件 5 の「どの push の前でも」）。`push-reviewed`・`push-fixed` の前の確かめも同じく `lint-*` と push の間に置くので、6 か所の置き方がそろう。

| 確かめのステップ | 入れる位置（既存の経路） | 付け替える辺 | `ok` のときの進み先 | 原因 `base_merged` の戻り先 | 原因 `base_conflict` の進み先 | 修正担当の後 | `--require-pushed` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `base-check` | `lint` と `push` の間。`base-merge` は消し、`test` の次は `lint` になる | 無し（`lint` へ入る経路はすべて `lint` の次のこの確かめを通る） | `push` | `lint` | `fix-base` | `lint` | 付けない |
| `base-check-before-ci` | `conflict-check` と `ci-before-review` の間 | 無し（`ci-before-review` へ入るのは `conflict-check` の次だけ） | `ci-before-review` | `lint`（`lint`→`base-check`→`push`→`pr`→`conflict-check`→この確かめの順に通る） | `fix-base` | `lint` | 付ける |
| `base-check-review` | `ci-before-review` と `review` の間。`base-fetch` は消す | `review-head` と `head-reviewed` の `on_cause.unreviewed` を `review` から `base-check-review` へ | `review` | `lint` | `fix-base` | `lint` | 付ける |
| `base-check-reviewed` | `lint-reviewed` と `push-reviewed` の間 | 無し（`lint-reviewed` へ入る経路はすべてこの確かめを通る） | `push-reviewed` | `lint-reviewed` | `fix-base-reviewed` | `lint-reviewed` | 付けない |
| `base-check-ci` | `review-head` と `ci` の間 | `push-fixed` の `next` を `ci` から `base-check-ci` へ | `ci` | `lint-reviewed` | `fix-base-reviewed` | `lint-reviewed` | 付ける |
| `base-check-fixed` | `lint-fixed` と `push-fixed` の間 | 無し（`lint-fixed` へ入る経路はすべてこの確かめを通る） | `push-fixed` | `lint-fixed` | `fix-base-fixed` | `lint-fixed` | 付けない |

- 部品 `base-check`（`steps.json`）: `run` は `ndf ci base-check --repo {{repo}} --branch {{branch}} --base {{base}} --remote {{remote}} --out {state_dir}/base-check.json --touches {{touches}}` で、表の 3 か所は `--require-pushed` を足す。`exit_cause` は書かない。`on_cause` は `{"base_conflict": <表の進み先>, "base_merged": <表の戻り先>}`、`next` は表の「`ok` のときの進み先」。`touches` は `impl.json` の `params` にある値の名前で、空の配列のこともある（補ったユニット）。`--touches` は 0 個以上の値を受け取るので、空の配列から `--touches` だけが残っても引数の誤りにならない（「マージ先の確かめ」の `run_check` の引数）。
- 中断からの再開: レビューと CI の待ちの直前の 3 か所は、`--require-pushed` で手元の HEAD が push 済みかを毎回確かめる。確かめのステップがマージのコミットを作った後、結果を返す前に中断しても、再開した同じステップは取り込み済み（`UP_TO_DATE`）と判定したうえで、HEAD が追跡参照にもリモートの先端にも含まれないことから原因 `base_merged` を返し、push の経路へ戻る。前のステップの `base-check.json` が残っていても、それを読んで分岐しないので、古い `merged: false` に引きずられない。戻った後の同じ確かめは、push のステップが実際に `git push` を打って追跡参照を進めたときは追跡参照で、`probe` で済んだと判定して追跡参照が古いままのときはリモートの先端で push 済みと分かり、`ok` で進む。どちらの場合も同じ経路を繰り返さない。直後のステップが push である 3 か所には、`--require-pushed` を付けない。中断から再開しても次の push が手元の HEAD をそのまま送るので、取り込みは失われない。
- 3 つの `fix-base`: `fix-base-reviewed`・`fix-base-fixed` は、既存の部品 `fix-base` の `use` に `id` と `next` を変えて足す。ステップの `next` を場所ごとにそろえるのは、修正担当がマージのコミットを作った後に、その場所の push の経路へ戻すためである（既存の `fix-base` の `next` は `lint` のまま）。
- `ci`・`conflict-check` の `base_conflict` から `base-sync` へ進む経路は残す（GitHub の判定は最終の判定として残す。不変条件 I6）。ただし部品 `base-sync` 自体は変える。`run` は `ndf ci base-sync --remote {{remote}} --base {{base}}` にし、判断は `sync_base` が持つ。`sync_base` は、終わっていないマージがあれば取得もマージもせず原因 `precondition` を返す（設計書の決定 5 の 1）。無ければ、これまでの `git pull --no-rebase --no-edit` と同じ取り込みを `--no-overwrite-ignore` 付きの `git merge` で行う。`git pull` は `--no-overwrite-ignore` を受け付けないためである。マージ先が追加したパスに利用者の無視対象のファイルがあれば、マージは始まらず、ファイルは元のまま残る。これは修正担当へ渡す衝突（原因 `base_conflict`）と分け、原因 `precondition` で止めて利用者にファイルを移すよう伝える。`exit_cause` は消し、`on_cause` は今と同じく `base_conflict` だけを `fix-base` へ進める。部品 `base-sync` を使うほかのテンプレート（`design.json` など 10 個。どれも `params` に `repo` を持つ）も同じ振る舞いになる。
- `conflict-check`（`impl.json` の `run` と `steps.json` の部品）: シェルと `gh pr view` をやめ、`ndf ci conflict-check --repo {{repo}} --pr-file {state_dir}/pr-number`（部品では `--pr-file` の代わりに `--branch {{branch}}`）を打つ。PR の番号はリポジトリの中でしか一意でないので、PR を作ったリポジトリをテンプレートの `{{repo}}` で渡す。作業場所の既定のリモートからは決めない（リモートと PR の作成先が違う利用者で、別のリポジトリの同じ番号の PR を読まないため）。判断は `conflict_verdict` が持つ。PR の HEAD（`Pull.head_sha`）が手元の `HEAD` と違えば判定せずに `ok`、`dirty` のときだけ原因 `base_conflict`。`blocked`・`behind` を衝突と扱わない（受け入れ条件 16。今は縛るテストが無いので足す）。PR を読めないときは今と同じ原因 `precondition`。PR の取得は今の `gh pr view` と同じ 1 回である。`exit_cause` は書かない。
- `kinds.json` の `fix-base`: `optional_inputs` に `base_check`（`{state_dir}/base-check.json` のパス）を足し、`summary` を次の内容に変える。「衝突を解き…。入力 `base_check` があり、その `metrics.pair` のマージ先の SHA が今の `MERGE_HEAD`、ユニットの SHA が今の `HEAD` と同じときだけ、`metrics.files` のファイルを読んでから解く。作業場所に衝突のマーカーが無いファイルも、`metrics.files` に載っていれば両側の変更が残っているかを確かめる。SHA が合わないか `metrics.pair` が null のときは、`base_check` を読まず作業場所の衝突だけを解く」。ブランチ共通の確かめの記録は読まない（並行する一巡が書き換えるため）。GitHub の判定から `base-sync` を経て `fix-base` に来たときは、`{state_dir}/base-check.json` は前の確かめのステップの結果である。`base-sync` が取り込んだマージ先が、その結果の組と同じときだけ SHA が合い、そのファイル一覧は今回のマージにも当てはまる。違えば SHA が合わず読まない。`base_check` が無い（ほかのテンプレートの `fix-base`）ときは今の振る舞いのまま。
- `locations.json`: 行 `base-check`（`root: main`・`path: .ndf/var/base-check`・`tracked: false`・`class: machine`）。

実装の最初に確かめること（設計書の決定に無い、仕組みの読み方）:

- `fix-base` の `base_check` を worker の起動指示へ差し込む方法（`kinds.json` の `inputs`・`optional_inputs` が読む値の出所）。

## 外のファイルで開始を遅らせる処理

満たす決定: 決定 8、受け入れ条件 12・13、不変条件 I5

分け方の理由: 設計書の決定 8 のとおり、待ちの状態を `Order` の中に持たず、`Order.next` のたびに記録の外の欄を読み直して決める（起動し直しても同じ判定になる）。外の欄を読む部分は `Order` の外（`units_flow.outside_reader`）で作って渡す（`Order` に記録の読み書きを知らせず、テストで偽の読み手を渡せるようにする）。`Order` には属性 `outside`（前の起動でマージ済みのユニット）が既にあるので、新しい引数と属性は `beyond` と呼ぶ。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Order.__init__` | `units_flow.py` | 変更 | `(self, units, merged, chained, beyond: Callable[[str], Sequence[str]] = lambda key: ()) -> None` | ユニットのキーから、そのユニットが触る範囲の外で変えたファイルを返す読み手を受ける（既定は常に空） |
| `Order.next` | `units_flow.py` | 変更 | `(self, running, held, failed: Collection[str] = ()) -> Optional[str]` | 候補から `_delayer` が相手を返すユニットを外す。`failed` は止まりが確定したユニットのキー |
| `Order.hold`・`Order.next` の開始 | `units_flow.py` | 変更 | （シグネチャは同じ） | 始めたキーを `started` に加えるときに `begun` にも加える。`Order.again` は変えない（`begun` から消さない） |
| `Order.waiting` | `units_flow.py` | 変更 | `(self, failed, halted) -> tuple[tuple[Unit, str], ...]` | 外のファイルで待たせているユニットに理由「ユニット <名前> が触る範囲の外で <ファイル> を変えたので、その反映を待つ」を返す |
| `Order._delayer` | `units_flow.py` | 新設 | `(self, key: str, failed: Collection[str]) -> Optional[tuple[str, str]]` | ユニット `key` を待たせているユニットのキーとファイルを返す。無ければ None |
| `outside_reader` | `units_flow.py` | 新設 | `(cwd: Path, repo: str, branches: Mapping[str, str]) -> Callable[[str], tuple[str, ...]]` | キーからブランチ名を引き、`ci_base_record.outside_files(base_record_path(...))` を読む関数を返す |
| `_Flow.fill` | `units_flow.py` | 変更 | （シグネチャは同じ） | `order.next` に `self.failures` のキーを渡す |

- 開始済みかどうかを、今起動できるかどうか（`started`）と分けて持つ。今の `Order.again` は `started` からキーを消すので、`started` だけでは始め直しを待つユニットを「まだ始まっていない」と読んでしまう。そこで属性 `begun: set[str]` を足す。`next` が返したキーと `hold` のキーを加え、`again` では消さない。
- `_delayer(key, failed)`: `key` が `begun` にあれば None を返す（始め直すユニット自身は遅らせない。不変条件 I5 の「始まったユニットを止めない」）。待たせる側は「`begun` にあり、まだ反映していない（`taken` に無い）ユニット」から、前の起動でマージ済みのユニット（`outside`）と `failed` と `key` 自身を除いたもの。始め直しを待つ間（`again` の後）も待たせる側に残る。そのユニットの `beyond` が返したファイルのうち、`key` のユニットの `touches` の中にある（`queue_decide.within`）ものが 1 つでもあれば、そのユニットとファイルを返す。`key` のユニットの `touches` が空（補ったユニット）なら None（補ったユニットは、既存の `late` の規則で、ほかに実行中のユニットも起動できるユニットも無いときにだけ 1 つで始まり、ほかのユニットと並んで動かないため。詳細設計で決めた）。
- 互いの範囲に外の変更がある 2 つのユニットは、どちらも `begun` にあるので、始め直しのときに互いを待たない（待ち合って止まることが無い）。
- 待たせる側が止まりとして確定する・反映される・外の欄が空になる、のどれかで、次の `next` から待ちは解ける（読み直すだけで、解除の処理を別に持たない）。
- `outside_reader` の `branches`: キーからブランチ名を引く写像（`units_invoke` が `Requests` に渡している `branches` と同じもの）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `outside_reader` が返す関数 | 記録を読めない | 記録が無い・壊れている | `read_base_record` が空の記録を返す | 外のファイルを空とみなし、遅らせない | 無し | 次の `next` で読み直す |
| `Order._delayer` | 読み手が例外を上げる | 想定しない | 上げない（`outside_files` は例外を上げない） | — | — | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Order.beyond` | 属性（読み手） | `units_flow.py` | `lambda key: ()` |
| `Order.begun` | 属性（開始済みのキー） | `units_flow.py` | 空の集合。`next` と `hold` で足し、`again` では消さない |
| 待つ理由の文 | 文字列 | `Order.waiting` | 上の表の文 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Order._delayer` | `Order.hold`・`Order.again`・`Order.finish`・`taken`・`started` | 読んだ。`again` は `started` からキーを消す | `taken`・`outside` は使う。`started` は始め直しで消えるので使わず、`begun` を足す |
| `outside_reader` | `units_wait.Requests` の `branches` | 読んだ | 同じ写像を受ける |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Order.next`・`_delayer` | 外のファイルと触る範囲が重なる未開始のユニットは、外を変えたユニットが反映されるまで返らず、`waiting` が理由を返す。触る範囲がディレクトリで外のファイルがその下にあるときも待つ。始まったユニットは止めない | 外を変えたユニットが `failed` に入ったら始める。外の欄が空になったら始める。前の起動でマージ済みのユニット（`hold`）は待たせる側に数えない。補ったユニット（`touches` が空）は遅らせない。外を変えたユニットが `again` で始め直しを待つ間も、重なる未開始のユニットは返らない。`again` の後の外を変えたユニット自身は遅らせずに返る。互いの範囲に外の変更がある 2 つのユニットが両方 `again` されても、両方が返る | 読み手が空を返すとき既定と同じ動き |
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
| `conflict-check` | `conflict_verdict` と `run_conflict_check` の行（「マージ先の確かめ」の節）。同じプロセスで呼び、`gh` を起動しない | — | — |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| `UnitNow.branch` とブランチ名 | `units wait` の行で記録を引くとき、`UnitNow.branch`（ユニットの保存先のパス）がユニットのブランチ名と同じ値かを確かめていない。実装の最初に読んで決める（上の節） |
| `fix-base` の入力の差し込み | 上の「実装の最初に確かめること」。`touches` の値の名前は `touches` と確かめた |
