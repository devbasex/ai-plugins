# 工程「リファクタリング」: 範囲をスプリントの変更だけにし、ベースブランチが進んでも中断した実行を続けられるようにするの詳細設計（#4634）

元の設計書は [issue-4634-design.md](./issue-4634-design.md) である。この文書は、設計書の決定 1〜3 を、ファイルと関数の粒度へ下ろす。

別ファイルにしたのは、関数の数が多いためである。

- 新設する関数: 4 つ（`_compare_args`・`_fetch_if_spelling`・`_accepted_args`・`worktree.base_branch`）
- シグネチャを変える既存の関数: 5 つ（`base_ref`・`launch_scripts.refactor_launch`・`_reused`・`_reverify`・`_resume_mismatch`）

## モジュールマップ

```text
plugins/ndf/src/ndf/
├── core/
│   ├── converge/
│   │   └── worktree.py            --base の値からブランチ名を求める規則（fetch_base から切り出す）
│   └── route/
│       └── launch_scripts.py      既定のリファクタリングの起動の並び
├── progress/
│   ├── command.py                 base_ref（起点を求める関数）
│   └── refactor_values.py         既定のリファクタリングの起動の組み立て
└── domains/crossrefactor/
    └── drive.py                   再開の判定と、取得の順序
plugins/ndf/tests/
├── route/
│   └── test_templates.py
├── progress/
│   ├── test_command.py
│   └── test_invoke_refactor.py
└── domains/crossrefactor/
    └── test_drive.py
```

依存の向き: `progress/command.py` は `adapters/git.py` だけを使い、`drive.py` を知らない。`refactor_values.py` は今と同じく `command.py` と `launch_scripts.py` を使う。`drive.py` は今と同じく次の 2 つを使う。`core/converge/worktree.py`（`fetch_base`・`fetch_tips`・`fetch_head`、新設の `base_branch`）と、`adapters/git.py`（完全な SHA の形 `git.FULL_SHA`）である。新しい依存の向きは足さない。

分け方の理由は次のとおりである。

- 起点の規則（決定 1・2）: 次の 2 つは、どちらも `command.base_ref` から起点を得ている。工程の条件 `code_in_diff`（工程「リファクタリング」を流すかを、差分にコードがあるかで決める）と、既定の起動の組み立て（`refactor_values`。`--base` と `--scope` を渡す起動を組む）である。そのため、起点を決める規則はこの関数の中だけで変える。呼び手の 2 か所と起動の並び（`launch_scripts.refactor_launch`）は、この関数が返す 2 つの値（差分に渡す参照と `--base` の表記）を使い分けるためだけに変える
- 再開の判定（決定 3）: 記録の引数と今回の引数を比べる 3 か所（`_reused`・`_reverify`・`_resume_mismatch`）と、取得の順序（`_open`）は、すべて `drive.py` にある。そのため、比べ方の関数も同じファイルに置く。`--base` の値からブランチ名を求める規則は、今は `worktree.fetch_base` の中にしか無い。比べ方でも同じ規則を使うため、`worktree.base_branch` に切り出して 2 か所から使う

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/progress/command.py` | 変更 | 差分の起点を、リモート追跡ブランチを先に、無ければ手元のブランチで求める | `adapters/git.py` | `command`、`BaseRef`（新設） | `base_ref`・`_sprint_range`（変更） |
| `plugins/ndf/src/ndf/progress/refactor_values.py` | 変更 | 既定の起動に、差分に渡す参照と `--base` の表記を分けて渡す | `command.py`・`launch_scripts.py` | `refactor_values` | `_default_launch`（変更） |
| `plugins/ndf/src/ndf/core/route/launch_scripts.py` | 変更 | 起動の並びで、台本の `git diff` に渡す参照と `--base` の値を別の引数で受ける | — | `launch_scripts` | `refactor_launch`（変更） |
| `plugins/ndf/src/ndf/core/converge/worktree.py` | 変更 | `--base` の値からブランチ名を求める規則を関数に切り出し、`fetch_base` もそれを使う | `adapters/git.py` | `worktree` | `base_branch`（新設）、`fetch_base`（変更。振る舞いは変えない） |
| `plugins/ndf/src/ndf/domains/crossrefactor/drive.py` | 変更 | 再開の判定で、`--base` の表記だけが違う引数を、同じベースブランチを指すかで比べる。引数を比べるだけでは判定できないときに限り、ブランチの取得を比べる前へ移す | `core/converge/worktree.py`・`adapters/git.py` | `drive`、`ArgsMatch`（新設） | `_compare_args`・`_fetch_if_spelling`・`_accepted_args`（新設）、`_reused`・`_reverify`・`_resume_mismatch`・`_open`（変更） |
| `plugins/ndf/tests/route/test_templates.py` | 変更 | 台本の `git diff` が完全な名前の参照を使い、`--base` が短い表記になることを確かめる | — | — | — |
| `plugins/ndf/tests/progress/test_command.py` | 変更 | 起点を求める関数の期待値を決定 1 に合わせて書き直す | — | — | — |
| `plugins/ndf/tests/progress/test_invoke_refactor.py` | 変更 | 既定の起動が `--base` と `--scope` に渡す値を、受け入れ条件 1〜5・7 で確かめる | — | — | — |
| `plugins/ndf/tests/domains/crossrefactor/test_drive.py` | 変更 | 再開の判定と取得の順序を、受け入れ条件 4〜6 で確かめる | — | — | — |

## 起点を求める関数

満たす決定: 決定 1・決定 2、受け入れ条件 1・2・3・7

分け方の理由: 決定 2 のとおり、工程の条件と既定の起動が同じ関数から起点を得る取り決めを保つため、新しい関数を足さずに `base_ref` の中で起点を決める。工程の始まりで求めた起点を引き継ぐ仕組み（`base_refs_once` の `_BASE_REFS`）は、そのまま使う。キー（作業場所とベースブランチ）は変わらず、値の形だけが文字列から `BaseRef` に変わる。

`base_ref` は、同じ起点を 2 つの形で返す。

- 差分に渡す参照（`BaseRef.ref`）: `refs/remotes/<リモート名>/<base>` か `refs/heads/<base>` の完全な名前。`git diff` と `git merge-base` はこちらを使う
- `--base` に渡す表記（`BaseRef.arg`）: `<リモート名>/<base>` か `<base>` の短い名前。状態ファイルの引数の比べ方（決定 3）が使う

2 つに分けるのは、短い名前を Git が解決し直すと、確かめた参照と別のコミットを指しうるためである。たとえば `origin/main` という名前のタグや手元のブランチがあると、Git はリモート追跡ブランチよりそちらを先に選ぶ。そのまま差分に使うと、確かめたリモート追跡ブランチとは別のコミットを起点にし、スプリントの外のファイルが範囲に入る。`--base` の表記を短い名前のままにするのは、決定 3 の表記の条件が想定する `<リモート名>/<名前>` の形にそろえるためである。`ndf refactor run` は `--base` の値を Git に解決させず、`worktree.fetch_base` でブランチ名にしてから取得するので、短い名前でも取り違えない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `BaseRef` | `plugins/ndf/src/ndf/progress/command.py` | 新設 | `class BaseRef(NamedTuple)`（`ref: str`・`arg: str`） | 差分に渡す完全な名前の参照と、`--base` に渡す短い表記の組を持つ |
| `base_ref` | 同上 | 変更 | `base_ref(git: Git, base: str) -> BaseRef` | 作業場所で `refs/remotes/<リモート名>/<base>` を読めれば `BaseRef("refs/remotes/<リモート名>/<base>", "<リモート名>/<base>")` を、読めなければ `BaseRef("refs/heads/<base>", "<base>")` を返す |
| `_sprint_range` | 同上 | 変更 | 変えない | `git merge-base` に `base_ref(...).ref` を渡す |
| `_default_launch` | `plugins/ndf/src/ndf/progress/refactor_values.py` | 変更 | 変えない | `base_ref` の `ref` を台本の起点に、`arg` を `--base` に渡す |
| `refactor_launch` | `plugins/ndf/src/ndf/core/route/launch_scripts.py` | 変更 | `refactor_launch(branch: str, diff_ref: str, base: str, gate: Sequence[str]) -> list[str]` | `["bash", "-c", REFACTOR_WITH_PR, branch, diff_ref, <ndf>, "refactor", "run", "--branch", branch, "--base", base, *gate]` を返す。台本の本文は変えない（`$1` の起点を `git diff` に渡す） |

- `base_ref`
  - 事後条件: 返す `arg` は `<リモート名>/<base>` か `<base>` のどちらかで、`ref` はそれに対応する完全な名前である。`base_refs_once` の中では、同じ作業場所とベースブランチに同じ値を返す
  - 副作用: 参照の確認に `git rev-parse` を最大 1 回打つ。`git fetch` は打たない（決定 1 の採らなかった案）。初回は、リモート名を読むための Git の起動も増える。下の「リモート名を先に読むことで増える起動」を参照
  - `base_refs_once` の中で 2 回目からは、参照の確認もリモート名の読み込みも打たない

#### リモート名を先に読むことで増える起動

これまでは、手元のベースブランチを読めればリモート名を読まなかった。この設計では、リモート追跡ブランチを先に確かめるため、どの作業場所でも先にリモート名（`Git.remote()`）を読む。リモート名は主 worktree の設定（`.ndf/worktree.json`）にあり、主 worktree を求めないと読めない。

`Git.remote()` は `main_worktree_of` を通して主 worktree を求める。そのとき起動する Git の数は、作業場所の構成で次のように決まる。どれも、キャッシュが空のときの上限である。

| 作業場所の構成 | 起動する Git | 増える起動の上限 |
| --- | --- | --- |
| 主 worktree（Git ディレクトリと共通 Git ディレクトリが同じ） | 作業場所の `repo_roots`（`git rev-parse`） | 1 回 |
| linked worktree で、共通 Git ディレクトリの末尾が `.git` | 作業場所の `repo_roots`、主 worktree の候補（`.git` の親）の `repo_roots` | 2 回 |
| linked worktree で、共通 Git ディレクトリの末尾が `.git` でない（`--separate-git-dir` など） | 作業場所の `repo_roots`、共通 Git ディレクトリでの `Git.toplevel()`（`git rev-parse --show-toplevel`）、主 worktree の候補の `repo_roots` | 3 回 |

増えるのは、手元のベースブランチだけで済んでいた作業場所である。

どの呼び出しが結果を共有できるかは、次のとおりである。

- `repo_roots` の結果と、求めた主 worktree は、`adapters/git.py` のモジュールのキャッシュ（`_ROOTS`）に覚える。キャッシュは CLI の 1 回の起動（1 プロセス）の間残る。同じプロセスで、同じ作業場所か主 worktree の `repo_roots` を先に求めた処理があれば、その分は起動しない
- `settings_roots.roots_once` が覚えるのは、設定を読む根（`Git.toplevel()` の結果）だけである。`repo_roots` のキャッシュとは別なので、`roots_once` の中で根を求めていても、`Git.remote()` の起動は減らない
- 共通 Git ディレクトリでの `Git.toplevel()` は、どちらのキャッシュにも入らない。ただし、求めた主 worktree を `_ROOTS` に覚えるので、同じプロセスの 2 回目からは起動しない
- `base_refs_once` の中の 2 回目からは、`base_ref` 自身が値を覚えているので、どの起動も打たない

リモート名を呼び手から受け取る形は採らない。2 つの呼び手（`_sprint_range`・`_default_launch`）は、どちらもリモート名をまだ求めていないためである。受け取る形にしても、起動の数は減らない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `base_ref` | リモート名を求められない（`GitError`） | メインディレクトリを求められない | `git.remote()` | 既定値で続ける（手元の `BaseRef("refs/heads/<base>", "<base>")` を返す） | 出さない | 後始末は無い。再実行できる |
| `base_ref` | リモート追跡ブランチが無い（`GitError`） | リモートが無い・まだ取得していない | `git.rev_parse` | 既定値で続ける（手元の `BaseRef("refs/heads/<base>", "<base>")` を返す） | 出さない | 後始末は無い。再実行できる |
| `base_ref` が返した起点 | 手元のブランチも無く、差分を読めない | リモートもベースブランチも無い | 呼び手（起動の台本の `git diff`、工程の条件の `git merge-base`） | 止める（呼び手の今の扱いのまま） | 既定の起動は `precondition` の結果 JSON（受け入れ条件 7）。工程の条件は、これまでどおり「判定できない」という理由で止まる | 取得し直してから打ち直す |

リモート名を求められないときに手元のブランチへ戻すのは、設計書に無い扱いである。これまでは手元のブランチがあればリモート名を読まなかったので、リモート名の設定を読めない作業場所でも手元のブランチで動いていた。この変更でリモート名を先に読むようになっても、その作業場所を止めないためである。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `base_ref` | 手元の `main` と `origin/main` の両方があると、`ref` が `refs/remotes/origin/main`、`arg` が `origin/main` になる（これまでの期待値を書き直す）。`origin/main` だけがあっても同じ値になる | `base_refs_once` の中で 2 回呼ぶと、2 回目は `git` を打たずに同じ値を返す。手元に `origin/main` という名前のタグだけがあり、リモート追跡ブランチが無いときは、`arg` が `main` になる | リモートが無い作業場所で `arg` が `main` になる（受け入れ条件 3）。リモート名を求められない作業場所でも `arg` が `main` になる |
| `_sprint_range`・`refactor_launch` | 既定の起動の台本の `git diff` と、工程の条件の `git merge-base` が、`refs/remotes/origin/main` を使う | `origin/main` という名前のタグと、リモート追跡ブランチ `origin/main` の両方があり、別のコミットを指すとき、差分の起点はリモート追跡ブランチのコミットになり、`--base` は `origin/main` になる | — |

受け入れ条件 1・2・4・5・7 の、既定の起動が `--base` と `--scope` に渡す値は、設計書のテスト設計のとおり `test_invoke_refactor.py` で確かめる。タグと追跡ブランチの両方があるケースは、台本の `git diff` を実際に打つ `test_templates.py` の既存のテスト（`_run_refactor_wrap` を使う、PR の番号を渡す場面）の作業場所に、同じ名前のタグとリモート追跡ブランチを置いて確かめる。子のプロセスを起動するテストは増やさない。工程の条件の `git merge-base` に渡す参照は、偽の Git で確かめる。

## 再開の判定

満たす決定: 決定 3、受け入れ条件 4・5・6

分け方の理由: 設計書の決定 3 は「同じ比べ方を 1 つの関数にまとめて 3 か所で使う」と決めた。比べ方は、取得の前に決まる部分（表記の条件）と、取得の後でないと決まらない部分（ブランチの条件）に分かれる。そこで次の 3 つに分ける。

- `_compare_args`: 取得の前に、記録の引数と今回の引数を比べて 3 つの結果のどれかを返す。取得しない
- `_fetch_if_spelling`: 比べた結果が「`--base` の表記だけが違う」のときだけ、そのブランチを取得する
- `_accepted_args`: 取得できたかでブランチの条件を確かめ、今回の引数として比べる並びを返す

記録と今回で `--base` の表記だけが違うのは、この変更の前のバージョン（版上げの前）が止めた実行である。これまでの既定の起動は `--base` に `main` のような手元のブランチ名を渡して状態ファイルに記録しており、この変更の後は `origin/main` を渡す。そのため、版上げの前に止まった実行の記録は `--base main`、版上げの後の今回の引数は `--base origin/main` になる。以下の「版上げの前の記録」は、この `--base main` の記録を指す。

3 か所（`_reused`・`_reverify`・`_resume_mismatch`）は、今の `cfg.args()` の代わりに `_accepted_args` が返す並びと記録を比べる。比べる操作（並びが等しいか）は今のまま 3 か所に残し、どの並びと比べるかだけを 1 つの関数で決める。`_reused` が使う `finished_decide.finished` は引数の並びを受け取るだけなので変えない。

ブランチの確かめの取得は、通常の取得（`_fetch_both`）と分ける。`_fetch_both` が使う `worktree.fetch_base` は、ブランチとして取得できないと、`--base` をタグや短縮した SHA として解決し、PR のマージ先を GitHub に照会して別のブランチを取得し直す。ブランチの確かめでこの代わりの経路を通すと、表記の違う記録で止まるだけの実行が、GitHub の照会と 2 回目の取得を打つ。ブランチの確かめでは、ブランチとして取得できるかだけが分かればよいので、代わりの経路を通さない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `base_branch` | `plugins/ndf/src/ndf/core/converge/worktree.py` | 新設 | `base_branch(base: str, remote: str) -> str` | `--base` の値から先頭の `<remote>/` を 1 回だけ除いたブランチ名を返す。今の `fetch_base` の中の規則を切り出したもの |
| `fetch_base` | 同上 | 変更 | 変えない | ブランチ名を `base_branch` で求める（振る舞いは変えない） |
| `ArgsMatch` | `plugins/ndf/src/ndf/domains/crossrefactor/drive.py` | 新設 | `class ArgsMatch(enum.Enum)`（`SAME`・`BASE_SPELLING`・`DIFFERENT`） | 記録の引数と今回の引数を、取得の前に比べた結果の 3 つを表す |
| `_compare_args` | 同上 | 新設 | `_compare_args(recorded: Sequence[str], current: Sequence[str], remote: str) -> ArgsMatch` | 並びが同じなら `SAME`、先頭（`--base`）だけが違い表記の条件に当たるなら `BASE_SPELLING`、それ以外は `DIFFERENT` を返す |
| `_fetch_if_spelling` | 同上 | 新設 | `_fetch_if_spelling(cfg: RunConfig, repo: git.Git, recorded: Optional[Sequence[str]], remote: str) -> Optional[_Fetched]` | 記録の引数があり、比べた結果が `BASE_SPELLING` のときだけ、PR のブランチと `base_branch(cfg.base, remote)` を `worktree.fetch_tips` で 1 回取得する。取得できれば `_Fetched` を返す。取得しなかったときと、取得に失敗して取得先にブランチが無いと確認できたときは None を返す。取得に失敗し、ブランチがあると分かったとき（PR のブランチが無い場合を含む）と、ブランチの有無を照会できなかったときは、取得の `GitError` を上げる |
| `_accepted_args` | 同上 | 新設 | `_accepted_args(cfg: RunConfig, recorded: Optional[Sequence[str]], fetched: Optional[_Fetched], remote: str) -> list[str]` | ブランチの条件に当たれば記録の引数の並びを、当たらなければ `cfg.args()` を、今回の引数として比べる並びにして返す |
| `_reused` | 同上 | 変更 | `_reused(cfg: RunConfig, state: Mapping[str, Any], path: Path, head: str, args: Sequence[str]) -> Optional[Finish]` | 完了の記録の引数を `cfg.args()` でなく `args` と比べて、前回の結果を返すかを決める |
| `_reverify` | 同上 | 変更 | `_reverify(cfg: RunConfig, state: Mapping[str, Any], head: str, args: Sequence[str]) -> bool` | 完了の記録の引数を `cfg.args()` でなく `args` と比べる |
| `_resume_mismatch` | 同上 | 変更 | `_resume_mismatch(cfg: RunConfig, state: Mapping[str, Any], path: Path, args: Sequence[str]) -> Optional[Finish]` | 未完了の記録の引数を `cfg.args()` でなく `args` と比べる |
| `_open` | 同上 | 変更 | `_open(cfg: RunConfig, ports: Ports, repo: git.Git, root: Path) -> tuple[Optional[_Run], Optional[Finish]]`（変えない） | 比べた結果が `BASE_SPELLING` のときだけブランチの取得を前へ移し、取得できればその結果を実行に引き継ぐ |

`_reused`・`_reverify`・`_resume_mismatch` に引数 `args` を足す。ブランチの条件は取得の結果で決まるが、3 つの関数は今は取得の結果を受け取らないためである。`_Fetched` をそのまま渡さずに並びを渡すのは、3 つの関数が比べるのは引数の並びだけで、取得の中身を知る必要が無いためである。

`_fetch_if_spelling` が返す `_Fetched` は、`_fetch_both` が `--base` をブランチとして取得できたときと同じ値になる（`base_branch` がブランチ名、`base_tip` と `diff_base` がそのブランチの先頭）。そのため `_Fetched` の形は変えない。

- `_compare_args`
  - 事前条件: `recorded` と `current` は `RunConfig.args` が作る並びで、先頭が `--base` の値である
  - 事後条件: `BASE_SPELLING` を返すのは、次のすべてが成り立つときだけである
    - 2 つの並びの長さが同じで、先頭より後ろがすべて同じ
    - 先頭の 2 つの値が違う
    - 先頭の 2 つの値のどちらも完全な SHA（`git.FULL_SHA`）でない
    - 先頭の 2 つの値に `worktree.base_branch(値, remote)` を当てた結果が同じで、空でない
  - 2 つの値の両方に同じ規則を当てるので、`origin/main` と `origin/origin/main` は `main` と `origin/main` になり、`DIFFERENT` になる。`ndf refactor run` は 2 つの値を別のブランチとして取得するためである
- `_fetch_if_spelling`
  - 副作用: `BASE_SPELLING` のときだけ `git fetch` を 1 回打つ（`worktree.fetch_tips`）。取得できなかったときだけ、取得先のブランチの有無を `Git.remote_head`（`git ls-remote` を 1 回）で確かめる。コミットとして解決し直さず、GitHub（`_base_of_pr`）にも照会しない
  - 取得の失敗を 2 つに分けるのは、ネットワークの一時的な失敗で、範囲もブランチも同じ実行を引数の違いと取り違えないためである。`git fetch` の失敗だけでは、ブランチが無いのか、通信に失敗したのかを見分けられない。見分けずにすべて状態を残して `precondition` で止める案と比べた得失は、設計書の決定 3 の「採らなかった案」にある
    - `remote_head` が None を返した（取得先にブランチが無いと確認できた）: None を返す。ブランチの条件に当たらない
    - `remote_head` が SHA を返した（ブランチはあるのに取得できなかった。PR のブランチが無い場合を含む）か、`GitError` を上げた（照会できなかった）: 取得の `GitError` を上げる。状態ファイルは変えない
- `_accepted_args`
  - 事後条件: 記録の引数の並びを返すのは、次の 3 つがすべて成り立つときだけである。ほかはすべて `cfg.args()` を返す
    - `recorded` が None でない
    - `_compare_args` が `BASE_SPELLING` を返す
    - `fetched` が None でない（`base_branch(cfg.base, remote)` をブランチとして取得できた）
- `_open`
  - 事後条件: 実行を続けるときの `_Run` は、`_fetch_if_spelling` が取得できていればその結果を使う。そうでなければ、今と同じく `_fetch_both` を 1 回打った結果を使う。1 回の `_open` で `_fetch_both` を打つのは多くとも 1 回である
  - 副作用: 完了の記録を使う経路で、`_fetch_if_spelling` が取得できたときは、PR の先頭だけの取得（`worktree.fetch_head`）を打たない。PR の先頭には `_Fetched.head` を使う

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_fetch_if_spelling` | 取得先にブランチが無い | `--base` の名前がタグや短縮した SHA でブランチでない。追跡参照だけが残り、リモートのブランチが消えている | `worktree.fetch_tips` の失敗の後、`Git.remote_head` が None を返す | 既定値で続ける（None を返し、`_accepted_args` が `cfg.args()` を返す。3 か所が今と同じく違いとして扱う） | 未完了の記録なら `_resume_mismatch` の `invalid`、終了コード 2。完了の記録なら再利用せずに打ち直す | 未完了の記録は状態ファイルのパスを示す。前の引数で打ち直すか、状態ファイルを消して打ち直す |
| `_fetch_if_spelling` | ブランチを取得できず、無いとも確認できない（`GitError`） | ネットワークの失敗・認証の失敗。ブランチはあるが PR のブランチを取得できない | `worktree.fetch_tips` の失敗の後、`Git.remote_head` が SHA を返すか `GitError` を上げる | 呼び出し元へ返す（`cli.py` の `STOP_KINDS` が `precondition` にする） | `precondition` の結果 JSON、終了コード 3 | 状態ファイルは変えない。通信を直してから同じ引数で打ち直せる |
| `_open`（続けるときの `_fetch_both`） | PR のマージ先を読めない（`DriveStopped`）・取得もコミットの解決もできない（`GitError`） | 今と同じ | `_base_of_pr`・`worktree.fetch_base` | 今のまま | 今のまま（`precondition`、終了コード 3） | 今のまま |
| `_resume_mismatch` | 範囲など、`--base` 以外の引数が違う | スプリントにファイルを足した・引数を変えた | 並びの比較 | 止める（今のまま） | `invalid` の結果 JSON、終了コード 2。説明に状態ファイルのパスを載せる | 同上 |

ブランチの確かめで通信に失敗したときは、引数の違いとして扱わずに `precondition` で止まる。状態ファイルは残るので、利用者は状態ファイルを消さずに、同じ引数で打ち直せば続けられる。

### 分岐の条件と結果

`_open` で、記録の引数と今回の引数の比べ方ごとに、取得の回数と結果が次のように分かれる。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_open` | 完了の記録があり、`_compare_args` が `SAME` | 今と同じく `fetch_head` を打ち、`_reused` で前回の結果を返すかを決める。続けるときは後で `_fetch_both` を 1 回打つ |
| `_open` | 完了の記録があり、`_compare_args` が `DIFFERENT` | 今と同じく `fetch_head` を打つ。`_reused` は引数の違いで再利用しない |
| `_open` | 完了の記録があり、`_compare_args` が `BASE_SPELLING` で、ブランチを取得できた | `fetch_head` の代わりに `_fetch_if_spelling` の取得を使い、記録の引数の並びと比べて再利用を決める。続けるときはこの取得の結果を使い、取得し直さない |
| `_open` | 完了の記録があり、`_compare_args` が `BASE_SPELLING` で、取得先にブランチが無いと確認できた | 今と同じく `fetch_head` を打ち、`cfg.args()` と比べる（再利用しない）。続けるときは後で `_fetch_both` を 1 回打つ。この経路だけ、取得が 1 回とブランチの確認（`git ls-remote`）が 1 回増える |
| `_open` | `_compare_args` が `BASE_SPELLING` で、ブランチの有無を確認できない（記録が完了でも未完了でも） | `precondition` で止まる。状態ファイルは変えない |
| `_open` | 未完了の記録があり、`_compare_args` が `SAME` か `DIFFERENT` | 今と同じく取得の前に `_resume_mismatch` で比べる。`DIFFERENT` なら取得せずに `invalid` で止まる |
| `_open` | 未完了の記録があり、`_compare_args` が `BASE_SPELLING` で、まだ取得していない | `_fetch_if_spelling` で 1 回取得し、取得できれば続ける。取得先にブランチが無いと確認できれば `invalid` で止まる。止まる経路は、これまで取得せずに止まっていたので、取得 1 回とブランチの確認 1 回が増える。GitHub への照会は増えない |
| `_open` | 記録の引数が無い（初めての実行・完了の記録を捨てた後） | 今と同じく比べずに `_fetch_both` を 1 回打って続ける |

完了の記録の経路と未完了の記録の経路の両方で `BASE_SPELLING` になるのは、完了の記録を確かめ直すと決めて状態を残した（`_reverify` が真）ときだけである。そのときは完了の記録の経路で取得した結果を使い回し、2 回目の取得はしない。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `base_branch` | `origin/main` から `main`、`main` から `main` を返す | `origin/origin/main` から `origin/main` を返す（先頭を 1 回だけ除く） | — |
| `_compare_args` | 同じ並びで `SAME`。先頭が `main` と `origin/main` で、ほかが同じなら `BASE_SPELLING`（どちらの向きでも） | 先頭が `origin/main` と `origin/origin/main` なら `DIFFERENT`（どちらの向きでも）。先頭が `origin/main` と `upstream/main`（リモート名が違う）なら `DIFFERENT`。先頭が完全な SHA なら `DIFFERENT`。先頭が `origin/` と空の名前なら `DIFFERENT`。長さが違えば `DIFFERENT` | 先頭が表記の条件に当たっても、範囲のファイルが 1 つ違えば `DIFFERENT`（受け入れ条件 6） |
| `_fetch_if_spelling` | `BASE_SPELLING` で `fetch_tips` を 1 回打ち、ブランチの先頭を持つ `_Fetched` を返す | 記録の引数が無いか、`SAME`・`DIFFERENT` なら取得しない（偽の取得の呼び出し回数で確かめる） | 取得が `GitError` で `remote_head` が None なら None を返し、コミットとして解決し直さず、偽の GitHub に照会しない（設計書のテスト設計の「ブランチでない表記の切り替え」「追跡参照だけが残ったブランチ」）。取得が `GitError` で `remote_head` も `GitError` なら `GitError` を上げる |
| `_accepted_args` | 取得できた（`fetched` が None でない）なら記録の並びを返す | `_compare_args` が `BASE_SPELLING` でなければ `cfg.args()` を返す | 取得できなかった（`fetched` が None）なら `cfg.args()` を返す |
| `_reused`・`_reverify` | `args` が完了の記録の引数と同じなら、今と同じく再利用するか確かめ直す | `args` が記録の並びで、`cfg.args()` と `--base` の表記だけが違うときも再利用する | `args` が記録と違えば、今と同じく再利用しない |
| `_resume_mismatch` | `args` が未完了の記録と同じなら続ける（受け入れ条件 4・5 の版上げの前の記録） | 記録に `args` が無ければ今と同じく比べない | 範囲が違えば `invalid` で止まり、状態ファイルのパスを示す（受け入れ条件 6・範囲まで違う版上げの前の記録） |
| `_open` | `BASE_SPELLING` で続けるとき、取得を 1 回だけ打ち、`fetch_head` と `_fetch_both` を打たない | 範囲が違う記録の再開と、`--base` が完全な SHA の完了の記録の再利用で、比べる前に取得しない（設計書のテスト設計の「取得の順序」） | `BASE_SPELLING` で取得先にブランチが無ければ、取得 1 回と確認 1 回の後に `invalid` で止まり、GitHub に照会しない。ブランチの有無を確認できなければ、状態ファイルを変えずに `precondition` で止まる |
