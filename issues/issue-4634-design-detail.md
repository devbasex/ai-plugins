# 工程「リファクタリング」: 範囲をスプリントの変更だけにし、ベースブランチが進んでも中断した実行を続けられるようにするの詳細設計（#4634）

元の設計書は [issue-4634-design.md](./issue-4634-design.md) である。この文書は、設計書の決定 1〜3 を、ファイルと関数の粒度へ下ろす。

別ファイルにしたのは、関数の数が多いためである。

- 新設する関数: 3 つ（`_compare_args`・`_fetch_if_spelling`・`_accepted_args`）
- シグネチャを変える既存の関数: 3 つ（`_reused`・`_reverify`・`_resume_mismatch`）

## モジュールマップ

```text
plugins/ndf/src/ndf/
├── progress/
│   └── command.py                 base_ref（起点を求める関数）
└── domains/crossrefactor/
    └── drive.py                   再開の判定と、取得の順序
plugins/ndf/tests/
├── progress/
│   ├── test_command.py
│   └── test_invoke_refactor.py
└── domains/crossrefactor/
    └── test_drive.py
```

依存の向き: `progress/command.py` は `adapters/git.py` だけを使い、`drive.py` を知らない。`drive.py` は今と同じく次の 2 つを使う。`core/converge/worktree.py`（`fetch_base`・`fetch_head`）と、`adapters/git.py`（完全な SHA の形 `git.FULL_SHA`）である。2 つのファイルの間に依存は無く、新しい依存の向きも足さない。

分け方の理由は次のとおりである。

- 起点の規則（決定 1・2）: 次の 2 つは、どちらも `command.base_ref` から起点を得ている。工程の条件 `code_in_diff`（工程「リファクタリング」を流すかを、差分にコードがあるかで決める）と、既定の起動の組み立て（`refactor_values`。`--base` と `--scope` を渡す起動を組む）である。そのため、この関数の中だけで変える
- 再開の判定（決定 3）: 記録の引数と今回の引数を比べる 3 か所（`_reused`・`_reverify`・`_resume_mismatch`）と、取得の順序（`_open`）は、すべて `drive.py` にある。そのため、比べ方の関数も同じファイルに置く

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/progress/command.py` | 変更 | 差分の起点を、リモート追跡ブランチを先に、無ければ手元のブランチで求める | `adapters/git.py` | `command` | `base_ref`（変更） |
| `plugins/ndf/src/ndf/domains/crossrefactor/drive.py` | 変更 | 再開の判定で、`--base` の表記だけが違う引数を、同じベースブランチを指すかで比べる。引数を比べるだけでは判定できないときに限り、取得を比べる前へ移す | `core/converge/worktree.py`・`adapters/git.py` | `drive`、`ArgsMatch`（新設）、`_Fetched`（変更） | `_compare_args`・`_fetch_if_spelling`・`_accepted_args`（新設）、`_reused`・`_reverify`・`_resume_mismatch`・`_fetch_both`・`_open`（変更） |
| `plugins/ndf/tests/progress/test_command.py` | 変更 | 起点を求める関数の期待値を決定 1 に合わせて書き直す | — | — | — |
| `plugins/ndf/tests/progress/test_invoke_refactor.py` | 変更 | 既定の起動が `--base` と `--scope` に渡す値を、受け入れ条件 1〜5・7 で確かめる | — | — | — |
| `plugins/ndf/tests/domains/crossrefactor/test_drive.py` | 変更 | 再開の判定と取得の順序を、受け入れ条件 4〜6 で確かめる | — | — | — |

## 起点を求める関数

満たす決定: 決定 1・決定 2、受け入れ条件 1・2・3・7

分け方の理由: 決定 2 のとおり、工程の条件と既定の起動が同じ関数から起点を得る取り決めを保つため、新しい関数を足さずに `base_ref` の中だけを変える。工程の始まりで求めた起点を引き継ぐ仕組み（`base_refs_once` の `_BASE_REFS`）は、そのまま使う。キー（作業場所とベースブランチ）も、値の形（参照の名前の文字列）も変わらないためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `base_ref` | `plugins/ndf/src/ndf/progress/command.py` | 変更 | `base_ref(git: Git, base: str) -> str`（変えない） | 作業場所で `refs/remotes/<リモート名>/<base>` を読めれば `<リモート名>/<base>` を、読めなければ `<base>` を返す |

- `base_ref`
  - 事後条件: 返す値は `<リモート名>/<base>` か `<base>` のどちらかである。`base_refs_once` の中では、同じ作業場所とベースブランチに同じ値を返す
  - 副作用: `git rev-parse` を最大 1 回打つ（`base_refs_once` の中で 2 回目からは打たない）。`git fetch` は打たない（決定 1 の採らなかった案）

確かめる参照は `refs/remotes/<リモート名>/<base>` の完全な名前にし、返す値は `<リモート名>/<base>` の短い名前にする。完全な名前で確かめるのは、同じ短い名前のタグや手元のブランチを読んでも「リモート追跡ブランチがある」と取り違えないためである。返す値を短い名前にするのは、`--base` に渡る表記を、決定 3 の表記の条件が想定する `<リモート名>/<名前>` の形にそろえるためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `base_ref` | リモート名を求められない（`GitError`） | メインディレクトリを求められない | `git.remote()` | 既定値で続ける（手元の `<base>` を返す） | 出さない | 後始末は無い。再実行できる |
| `base_ref` | リモート追跡ブランチが無い（`GitError`） | リモートが無い・まだ取得していない | `git.rev_parse` | 既定値で続ける（手元の `<base>` を返す） | 出さない | 後始末は無い。再実行できる |
| `base_ref` が返した起点 | 手元のブランチも無く、差分を読めない | リモートもベースブランチも無い | 呼び手（起動の台本の `git diff`、工程の条件の `git merge-base`） | 止める（呼び手の今の扱いのまま） | 既定の起動は `precondition` の結果 JSON（受け入れ条件 7）。工程の条件は、これまでどおり「判定できない」という理由で止まる | 取得し直してから打ち直す |

リモート名を求められないときに手元のブランチへ戻すのは、設計書に無い扱いである。これまでは手元のブランチがあればリモート名を読まなかったので、リモート名の設定を読めない作業場所でも手元のブランチで動いていた。この変更でリモート名を先に読むようになっても、その作業場所を止めないためである。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `base_ref` | 手元の `main` と `origin/main` の両方があると `origin/main` を返す（これまでの期待値を書き直す）。`origin/main` だけがあると `origin/main` を返す | `base_refs_once` の中で 2 回呼ぶと、2 回目は `git` を打たずに同じ値を返す。手元に `origin/main` という名前のタグだけがあり、リモート追跡ブランチが無いときは `main` を返す | リモートが無い作業場所で `main` を返す（受け入れ条件 3）。リモート名を求められない作業場所でも `main` を返す |

受け入れ条件 1・2・4・5・7 の、既定の起動が `--base` と `--scope` に渡す値は、設計書のテスト設計のとおり `test_invoke_refactor.py` で確かめる。

## 再開の判定

満たす決定: 決定 3、受け入れ条件 4・5・6

分け方の理由: 設計書の決定 3 は「同じ比べ方を 1 つの関数にまとめて 3 か所で使う」と決めた。比べ方は、取得の前に決まる部分（表記の条件）と、取得の後でないと決まらない部分（ブランチの条件）に分かれる。そこで次の 3 つに分ける。

- `_compare_args`: 取得の前に、記録の引数と今回の引数を比べて 3 つの結果のどれかを返す。取得しない
- `_fetch_if_spelling`: 比べた結果が「`--base` の表記だけが違う」のときだけ `_fetch_both` を打つ
- `_accepted_args`: 取得の結果からブランチの条件を確かめ、今回の引数として比べる並びを返す

3 か所（`_reused`・`_reverify`・`_resume_mismatch`）は、今の `cfg.args()` の代わりに `_accepted_args` が返す並びと記録を比べる。比べる操作（並びが等しいか）は今のまま 3 か所に残し、どの並びと比べるかだけを 1 つの関数で決める。`_reused` が使う `finished_decide.finished` は引数の並びを受け取るだけなので変えない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ArgsMatch` | `plugins/ndf/src/ndf/domains/crossrefactor/drive.py` | 新設 | `class ArgsMatch(enum.Enum)`（`SAME`・`BASE_SPELLING`・`DIFFERENT`） | 記録の引数と今回の引数を、取得の前に比べた結果の 3 つを表す |
| `_compare_args` | 同上 | 新設 | `_compare_args(recorded: Sequence[str], current: Sequence[str], remote: str) -> ArgsMatch` | 並びが同じなら `SAME`、先頭（`--base`）だけが違い表記の条件に当たるなら `BASE_SPELLING`、それ以外は `DIFFERENT` を返す |
| `_fetch_if_spelling` | 同上 | 新設 | `_fetch_if_spelling(cfg: RunConfig, ports: Ports, repo: git.Git, recorded: Optional[Sequence[str]], remote: str) -> Optional[_Fetched]` | 記録の引数があり、比べた結果が `BASE_SPELLING` のときだけ `_fetch_both` を打って返し、ほかは取得せずに None を返す |
| `_accepted_args` | 同上 | 新設 | `_accepted_args(cfg: RunConfig, recorded: Optional[Sequence[str]], fetched: Optional[_Fetched], remote: str) -> list[str]` | ブランチの条件に当たれば記録の引数の並びを、当たらなければ `cfg.args()` を、今回の引数として比べる並びにして返す |
| `_Fetched` | 同上 | 変更 | フィールド `base_commit: Optional[str]` を足す | `fetch_base` が返した `Base.commit`（ブランチとして取得できたなら None）を持つ |
| `_fetch_both` | 同上 | 変更 | `_fetch_both(cfg: RunConfig, ports: Ports, repo: git.Git) -> _Fetched`（変えない） | 返す `_Fetched` に `base_commit` を入れる |
| `_reused` | 同上 | 変更 | `_reused(cfg: RunConfig, state: Mapping[str, Any], path: Path, head: str, args: Sequence[str]) -> Optional[Finish]` | 完了の記録の引数を `cfg.args()` でなく `args` と比べて、前回の結果を返すかを決める |
| `_reverify` | 同上 | 変更 | `_reverify(cfg: RunConfig, state: Mapping[str, Any], head: str, args: Sequence[str]) -> bool` | 完了の記録の引数を `cfg.args()` でなく `args` と比べる |
| `_resume_mismatch` | 同上 | 変更 | `_resume_mismatch(cfg: RunConfig, state: Mapping[str, Any], path: Path, args: Sequence[str]) -> Optional[Finish]` | 未完了の記録の引数を `cfg.args()` でなく `args` と比べる |
| `_open` | 同上 | 変更 | `_open(cfg: RunConfig, ports: Ports, repo: git.Git, root: Path) -> tuple[Optional[_Run], Optional[Finish]]`（変えない） | 比べた結果が `BASE_SPELLING` のときだけ取得を前へ移し、取得の結果を実行に引き継ぐ |

`_reused`・`_reverify`・`_resume_mismatch` に引数 `args` を足す。ブランチの条件は取得の結果で決まるが、3 つの関数は今は取得の結果を受け取らないためである。`_Fetched` をそのまま渡さずに並びを渡すのは、3 つの関数が比べるのは引数の並びだけで、取得の中身を知る必要が無いためである。

- `_compare_args`
  - 事前条件: `recorded` と `current` は `RunConfig.args` が作る並びで、先頭が `--base` の値である
  - 事後条件: `BASE_SPELLING` を返すのは、2 つの並びの長さが同じで、先頭より後ろがすべて同じで、先頭の 2 つの値が表記の条件に当たるときだけである。表記の条件は、片方が `<名前>`、もう片方が `<remote>/<名前>` で、`<名前>` が空でなく、どちらも完全な SHA（`git.FULL_SHA`）でないことである
- `_fetch_if_spelling`
  - 副作用: `BASE_SPELLING` のときだけ `git fetch` を 1 回打つ（`_fetch_both`）。`--base` が完全な SHA なら `BASE_SPELLING` にならないので、GitHub への問い合わせ（`_base_of_pr`）は増えない
- `_accepted_args`
  - 事後条件: 記録の引数の並びを返すのは、次の 4 つがすべて成り立つときだけである。ほかはすべて `cfg.args()` を返す
    - `recorded` が None でない
    - `_compare_args` が `BASE_SPELLING` を返す
    - `fetched.base_commit` が None である
    - `fetched.base_branch` が表記の条件の `<名前>` と同じである
- `_open`
  - 事後条件: 実行を続けるときの `_Run` は、`_fetch_if_spelling` が取得していればその結果を使う。取得していなければ、今と同じく `_fetch_both` を 1 回打った結果を使う。1 回の `_open` で `_fetch_both` を打つのは多くとも 1 回である
  - 副作用: 完了の記録を使う経路で、`_fetch_if_spelling` が取得したときは、PR の先頭だけの取得（`worktree.fetch_head`）を打たない。PR の先頭には `_Fetched.head` を使う

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_fetch_if_spelling` | PR のマージ先を読めない（`DriveStopped`） | `--base` をブランチとして取得できず、コミットとして解決したときに GitHub を読めない | `_base_of_pr`（`_fetch_both` の中） | 止める。`_open` が今と同じく `Finish(exc.kind, exc.detail)` にする | `precondition` の結果 JSON、終了コード 3 | 状態ファイルは変えない。同じコマンドで打ち直せる |
| `_fetch_if_spelling` | 取得もコミットの解決もできない（`GitError`） | PR のブランチが無い・`--base` が指す先が無い | `worktree.fetch_base` | 呼び出し元へ返す（`cli.py` の `STOP_KINDS` が `precondition` にする） | `precondition` の結果 JSON、終了コード 3 | 状態ファイルは変えない。取得し直してから打ち直せる |
| `_accepted_args` | ブランチの条件に当たらない | `--base` をタグやコミットとして解決した。追跡参照だけが残り、リモートのブランチが消えている | `fetched.base_commit` が None でない | 既定値で続ける（`cfg.args()` を返し、3 か所が今と同じく違いとして扱う） | 未完了の記録なら `_resume_mismatch` の `invalid`、終了コード 2。完了の記録なら再利用せずに打ち直す | 未完了の記録は状態ファイルのパスを示す。前の引数で打ち直すか、状態ファイルを消して打ち直す |
| `_resume_mismatch` | 範囲など、`--base` 以外の引数が違う | スプリントにファイルを足した・引数を変えた | 並びの比較 | 止める（今のまま） | `invalid` の結果 JSON、終了コード 2。説明に状態ファイルのパスを載せる | 同上 |

### 分岐の条件と結果

`_open` で、記録の引数と今回の引数の比べ方ごとに、取得の回数と結果が次のように分かれる。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_open` | 完了の記録があり、`_compare_args` が `SAME` | 今と同じく `fetch_head` を打ち、`_reused` で前回の結果を返すかを決める。続けるときは後で `_fetch_both` を 1 回打つ |
| `_open` | 完了の記録があり、`_compare_args` が `DIFFERENT` | 今と同じく `fetch_head` を打つ。`_reused` は引数の違いで再利用しない |
| `_open` | 完了の記録があり、`_compare_args` が `BASE_SPELLING` | `fetch_head` の代わりに `_fetch_both` を打つ。ブランチの条件に当たれば記録の引数の並びと比べて再利用を決め、当たらなければ `cfg.args()` と比べる。続けるときはこの取得の結果を使い、取得し直さない |
| `_open` | 未完了の記録があり、`_compare_args` が `SAME` か `DIFFERENT` | 今と同じく取得の前に `_resume_mismatch` で比べる。`DIFFERENT` なら取得せずに `invalid` で止まる |
| `_open` | 未完了の記録があり、`_compare_args` が `BASE_SPELLING` で、まだ取得していない | `_fetch_both` を先に打ち、ブランチの条件に当たれば続け、当たらなければ `invalid` で止まる（止まる経路だけ取得が 1 回増える） |
| `_open` | 記録の引数が無い（初めての実行・完了の記録を捨てた後） | 今と同じく比べずに `_fetch_both` を 1 回打って続ける |

完了の記録の経路と未完了の記録の経路の両方で `BASE_SPELLING` になるのは、完了の記録を確かめ直すと決めて状態を残した（`_reverify` が真）ときだけである。そのときは完了の記録の経路で取得した結果を使い回し、2 回目の取得はしない。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_compare_args` | 同じ並びで `SAME`。先頭が `main` と `origin/main` で、ほかが同じなら `BASE_SPELLING`（どちらの向きでも） | 先頭が `origin/main` と `upstream/main`（リモート名が違う）なら `DIFFERENT`。先頭が完全な SHA なら `DIFFERENT`。先頭が `origin/` と空の名前なら `DIFFERENT`。長さが違えば `DIFFERENT` | 先頭が表記の条件に当たっても、範囲のファイルが 1 つ違えば `DIFFERENT`（受け入れ条件 6） |
| `_fetch_if_spelling` | `BASE_SPELLING` で `_fetch_both` を 1 回打つ | 記録の引数が無いか、`SAME`・`DIFFERENT` なら取得しない（偽の取得の呼び出し回数で確かめる） | `_base_of_pr` が `DriveStopped` を上げれば、そのまま上げる |
| `_accepted_args` | ブランチとして取得できた（`base_commit` が None）なら記録の並びを返す | `base_branch` が表記の条件の名前と違えば `cfg.args()` を返す | タグとして解決した（`base_commit` がある）なら `cfg.args()` を返す（設計書のテスト設計の「ブランチでない表記の切り替え」「追跡参照だけが残ったブランチ」） |
| `_reused`・`_reverify` | `args` が完了の記録の引数と同じなら、今と同じく再利用するか確かめ直す | `args` が記録の並びで、`cfg.args()` と `--base` の表記だけが違うときも再利用する | `args` が記録と違えば、今と同じく再利用しない |
| `_resume_mismatch` | `args` が未完了の記録と同じなら続ける（受け入れ条件 4・5 の版上げの前の記録） | 記録に `args` が無ければ今と同じく比べない | 範囲が違えば `invalid` で止まり、状態ファイルのパスを示す（受け入れ条件 6・範囲まで違う版上げの前の記録） |
| `_open` | `BASE_SPELLING` で続けるとき、`_fetch_both` を 1 回だけ打ち、`fetch_head` を打たない | 範囲が違う記録の再開と、`--base` が完全な SHA の完了の記録の再利用で、比べる前に `_fetch_both` を打たない（設計書のテスト設計の「取得の順序」） | `BASE_SPELLING` でブランチの条件に当たらなければ、取得の後に `invalid` で止まる |
