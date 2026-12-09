# テスト環境: 開発コンテナがホストの Docker を使う形でも作業場所をテスト環境へ渡せるようにする、の詳細設計（#5457）

元の設計書は [design.md](./design.md) にある。この文書は、設計書の構成要素をファイルと関数の粒度へ下ろす。新設する関数が 2 つ以上あるため、設計書の「どこを変えるか」に畳まずに別ファイルにした。

## モジュールマップ

```text
plugins/ndf/
├── src/ndf/domains/worktree/
│   ├── hostpath_decide.py *   ホストのパスの判断（純粋な関数）
│   ├── container.py           自分のコンテナのマウントの読み取り（Shell に足す）
│   ├── testenv.py             テスト環境の値の組み立てと起動
│   └── cli_env.py             結果の出力（up・env・compose-env）
├── contracts/schemas/ndf-settings/worktree.schema.json   設定のスキーマ
├── skills/worktree/schemas/worktree.schema.json          同じスキーマの写し
├── skills/worktree/references/{test-execution,ndf-settings}.md
├── skills/docker-container-access/02-dood-access.md
└── tests/
    ├── domains/worktree/test_worktree_hostpath_decide.py *
    ├── domains/worktree/test_worktree_envs.py
    ├── domains/worktree/test_worktree_cli.py
    └── support/worktree_fakes.py
```

依存の向き: `cli_env` → `testenv` → `hostpath_decide`・`container` の一方向で、循環は無い。`hostpath_decide` は `ndf.testing.testenv.within`（パスの区切りで見た包含の判定）だけに依り、`container` も設定も読まない。

分け方の理由: 判断を純粋な関数へ分けるのは、設計書の構成要素の図のとおりで、`testenv_decide`・`localenv_decide` と同じ分け方である。マウントは `Shell` が読み、判断へは「読む関数」として渡す。対応表に当たったときに `container inspect` を 1 度も打たないため（受け入れ条件 3 のテスト設計）である。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/worktree/hostpath_decide.py` | 新設 | 対応表とマウントの一覧から、作業場所のホストのパスと根拠を決める | `ndf.testing.testenv` | モジュール `hostpath_decide`（`Table`・`Mount`・`Decision`） | 新設: `parse_setting`・`parse_env`・`by_map`・`parse_mounts`・`by_mounts`・`decide`・`unseen_text`・`map_errors_text` |
| `plugins/ndf/src/ndf/domains/worktree/container.py` | 変更 | 開発コンテナ自身のマウントを Docker に問い合わせる | `socket`（標準ライブラリ） | クラス `Shell` | 新設: `own_mounts` |
| `plugins/ndf/src/ndf/domains/worktree/testenv.py` | 変更 | 判断の結果を `NDF_WORKTREE` へ入れ、`up` で見えない場所と対応表の誤りを止める | `hostpath_decide`・`container` | モジュール `testenv`（`Started`） | 新設: `host_decision`・`start`。変更: `compose_values`・`compose`・`compose_env`・`up` |
| `plugins/ndf/src/ndf/domains/worktree/cli_env.py` | 変更 | 直す前と直した後のパスと根拠を結果 JSON に載せる | `testenv`・`hostpath_decide` | モジュール `cli_env` | 新設: `_te_up`・`_host_fields`・`_host_notes`。変更: `_te_env`・`_te_compose_env`・`TESTENV_HANDLERS`（`up` の行） |
| `plugins/ndf/contracts/schemas/ndf-settings/worktree.schema.json` | 変更 | `testenv.host_paths` を足す | — | — | — |
| `plugins/ndf/skills/worktree/schemas/worktree.schema.json` | 変更 | 上と 1 バイトも違わない写しにする | — | — | — |
| `plugins/ndf/skills/worktree/references/test-execution.md` | 変更 | DooD での振る舞いと対応表の渡し方を書く | — | — | — |
| `plugins/ndf/skills/worktree/references/ndf-settings.md` | 変更 | `host_paths` の書き方を書く | — | — | — |
| `plugins/ndf/skills/docker-container-access/02-dood-access.md` | 変更 | テスト環境では NDF がパスを直すことを書く | — | — | — |
| `plugins/ndf/tests/domains/worktree/test_worktree_hostpath_decide.py` | 新設 | 判断の関数の単体テスト | `hostpath_decide` | — | — |
| `plugins/ndf/tests/domains/worktree/test_worktree_envs.py` | 変更 | `up`・`down`・回収の振る舞いを差し替えたマウントで確かめる | `testenv`・`worktree_fakes` | — | — |
| `plugins/ndf/tests/domains/worktree/test_worktree_cli.py` | 変更 | `up`・`env`・`compose-env` の出力を確かめる | `cli_env`・`worktree_fakes` | — | — |
| `plugins/ndf/tests/support/worktree_fakes.py` | 変更 | `container inspect` の出力を作る補助を足す | `container` | モジュール | 新設: `mounts_output` |

## ホストのパスの判断

満たす決定: 決定 1・2・3・4、受け入れ条件 1・3・4

分け方の理由: 対応表の読み取りを、設定から読む関数（`parse_setting`）と環境変数から読む関数（`parse_env`）に分ける。入力の形が違い（オブジェクトと 1 本の文字列）、どちらを使うかは呼び出し元（`testenv.host_decision`）が決める（決定 3）。置き換えは対応表（`by_map`）とマウント（`by_mounts`）で別の関数にする。当たったかどうかを `None` で返し、順に試す判断を `decide` の 1 か所に置くためである。利用者に見せる文（`unseen_text`・`map_errors_text`）もここに置く。`up` の止まる理由と `env`・`compose-env` の知らせが同じ文になるよう、文の保存先を 1 か所にするためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `parse_setting` | `hostpath_decide.py` | 新設 | `(value: Any) -> Table` | 設定 `testenv.host_paths` の値を対応表に読み、読めない項目を `errors` に並べる |
| `parse_env` | `hostpath_decide.py` | 新設 | `(text: str) -> Table` | 環境変数 `NDF_HOST_PATH_MAP` の値（`<中>=<ホスト>` を `;` で区切った並び）を対応表に読む |
| `by_map` | `hostpath_decide.py` | 新設 | `(worktree: str, entries: tuple[tuple[str, str], ...]) -> Optional[str]` | 作業場所を含む最も長いキーで置き換えたパスを返す。当たらなければ `None` |
| `parse_mounts` | `hostpath_decide.py` | 新設 | `(stdout: Optional[str]) -> Optional[list[Mount]]` | `container inspect --format '{{json .Mounts}}'` の出力をマウントの一覧に読む。読めなければ `None` |
| `by_mounts` | `hostpath_decide.py` | 新設 | `(worktree: str, mounts: list[Mount]) -> Optional[str]` | 作業場所を含む最も深いマウントの `Source` からホストのパスを作る。そのマウントに `Source` が無いか、含むマウントが無ければ `None`（見えない） |
| `decide` | `hostpath_decide.py` | 新設 | `(worktree: str, table: Table, read_mounts: Callable[[], Optional[str]]) -> Decision` | 対応表 → マウントの順に試し、渡すパスと根拠を返す。例外を出さない |
| `unseen_text` | `hostpath_decide.py` | 新設 | `(worktree: str) -> str` | 見えない場所の理由と、直し方 2 つ（保存先をマウントの下へ移す・対応表を渡す）の文を返す |
| `map_errors_text` | `hostpath_decide.py` | 新設 | `(errors: tuple[str, ...]) -> str` | 読めなかった項目を並べ、対応表を使わなかったことを伝える文を返す |

`decide` がマウントの出力ではなく「読む関数」を受けるのは、対応表に当たったときに `container inspect` を打たないためである。読む関数を呼ぶのは、対応表に当たらなかったときの 1 回だけである。

- `parse_env`
  - 事前条件: `text` は空白だけでない（空の値は「環境変数が無い」として呼び出し元が設定を読む）
- `decide`
  - 事前条件: `worktree` は開発コンテナの中の絶対パス
  - 事後条件: `table.errors` があれば、`table.entries` を使わない。`path` と `basis` はマウントから決め、`map_errors` には `table.errors` を入れる。`basis` は渡すパスが `worktree` と違うときだけ `MAP` か `MOUNT` になる
  - 副作用: `read_mounts` を最大 1 回呼ぶ

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `parse_setting` | 値がオブジェクトでない | 設定の書き誤り | 値の型を見る | `errors` に `testenv.host_paths（オブジェクトでない）` を入れて返す | `up` は止まる。`env`・`compose-env` は `summary` に読めなかった項目を添える。ほかのコマンドは知らせを足さず、今と同じ出力で進む（設計書の「対応表の形が違うとき」） | 無し。設定を直して打ち直す |
| `parse_setting` | キーか値が文字列でない・`/` で始まらない | 同上 | 項目ごとに見る | その項目を `<キー>=<値>` の形で `errors` に入れ、残りの項目も読む | 同上 | 同上 |
| `parse_env` | `=` がちょうど 1 つでない・どちらかが `/` で始まらない | 環境変数の書き誤り・パスに `=` を含む | 区切った項目ごとに見る | その項目をそのまま `errors` に入れ、残りの項目も読む | 同上 | 環境変数を直して打ち直す |
| `parse_mounts` | 出力が空・JSON でない・配列でも `null` でもない | 自分のコンテナを引けたが出力が想定と違う | `json.loads` と型を見る | `None` を返す（読めない） | 出力なし。今と同じ値で進む（決定 4） | 無し |
| `by_mounts` | 含むマウントが無い・最も深いマウントに `Source` が無い | 作業場所が開発コンテナの中だけのディレクトリか `tmpfs` にある | 一覧をたどる | `None` を返す（見えない） | `up` は止まり、`env`・`compose-env` は `host_basis` が `unseen` になる | 保存先を移すか対応表を渡して打ち直す |
| `decide` | 失敗しない | — | — | 上の結果を `Decision` にまとめる | — | — |

設計書の決定に無い扱いと、そう扱う理由は次のとおりである。

- `parse_mounts` で `null` は空の一覧として読む。Docker はマウントの無いコンテナで `null` を出す。このとき作業場所はどのマウントにも含まれず、見えない場所である
- `parse_mounts` で一覧の要素に `Destination` が無いものは読み飛ばす。`Source` が無い要素は `Source` を空として残す。最も深いマウントが `Source` を持たないときに、より浅いバインドで誤ってホストのパスを作らないためである（決定 2 の「`Source` が無い種類は見えない」）
- 対応表の項目は、形の誤りがあっても残りを最後まで読む。`summary` に読めなかった項目を 1 度ですべて示すためである

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果（`path`・`basis`・`map_errors`） |
| --- | --- | --- |
| `decide` | 対応表に誤りが無く、対応表に当たる | 置き換えた値・`MAP`（値が同じなら `None`）・空 |
| `decide` | 対応表に当たらない（空を含む）、マウントを読めない | `worktree`・`None`・空 |
| `decide` | 対応表に当たらない、含むマウントがあり `Source` を持つ | 置き換えた値・`MOUNT`（値が同じなら `None`）・空 |
| `decide` | 対応表に当たらない、見えない | `worktree`・`UNSEEN`・空 |
| `decide` | 対応表に誤りがある | `path`・`basis` は上の 2〜4 行目（マウントで決める行）のどれかと同じ・`table.errors` |

- `basis` を「値が変わったときだけ」付けるのは、設計書の出力の表の「直した」「直さなかった」を、渡す値が変わったかどうかの 1 つの基準で決めるためである。ホストと同じパスでマウントした開発コンテナ（設計書の PRD2）は「直さなかった」になる
- 置き換えは、キーか `Destination` を `posixpath.normpath` でそろえ、`within(worktree, キー)` で含むかを見る。結果のパスは、`worktree` がキー（または `Destination`）と同じなら対応表の値（または `Source`）そのものである。その下なら、その値に相対パスを `/` でつないだものである
- 計算量の注意: 対応表とマウントは数十件までなので、一覧を 1 度なめて最も長いものを選ぶ

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Table` | 型（`entries: tuple[tuple[str, str], ...]`・`errors: tuple[str, ...]`） | `hostpath_decide.py` | 空の対応表は `Table((), ())` |
| `Mount` | 型（`destination: str`・`source: str`） | `hostpath_decide.py` | — |
| `Decision` | 型（`worktree: str`・`path: str`・`basis: Optional[str]`・`map_errors: tuple[str, ...]`） | `hostpath_decide.py` | — |
| `MAP`・`MOUNT`・`UNSEEN` | 定数（`"map"`・`"mount"`・`"unseen"`） | `hostpath_decide.py` | 出力の `host_basis` の値 |
| `MAP_ENV` | 定数 | `hostpath_decide.py` | `"NDF_HOST_PATH_MAP"` |
| `SETTING` | 定数 | `hostpath_decide.py` | `"host_paths"` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `by_map`・`by_mounts` | `ndf.testing.testenv.within`（パスの区切りで見た包含の判定） | `is_relative_to\|commonpath\|within` で `plugins/ndf/src` を検索 | 使う。`testenv.py` がすでに `ndf.testing.testenv` に依っており、依存は増えない |
| `by_map`・`by_mounts` | `Path.is_relative_to` | 同じ検索 | 使わない。`within` とふるまいが同じで、文字列のまま扱うほうが `Source` との連結が簡単である |
| `parse_setting`・`parse_env` | `ndf_settings` の読み取り（`_merge`） | `ndf_settings.py` を読む | 設定の重ね合わせは既存のまま使う（共有設定と個人設定の `host_paths` は、キーごとに併合される）。対応表の形の検査を行う関数は無いので新設する |
| `parse_mounts` | `testenv._workdirs`（`inspect -f` の出力の読み取り） | `testenv.py` を読む | 使えない。行ごとのラベルを読む関数で、JSON を読まない |
| `decide` | `testenv_decide.compose_values` | `testenv_decide.py` を読む | 使えない。値の辞書を作るだけで、パスを決めない。設計書のとおり変えない |
| `unseen_text`・`map_errors_text` | 無し | `testenv.py`・`cli_env.py` の `TestenvError` の文を読む | 新設する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `parse_setting` | `{"/work": "/srv/data"}` を 1 件の対応表に読む | `None` は空の対応表で誤り無し。空のオブジェクトも同じ | 配列・`"/work"` に数値・相対パスのキーで、それぞれ `errors` に入る。読めた項目も `entries` に残る |
| `parse_env` | `/a=/x;/b=/y` を 2 件に読む | 末尾の `;` と空の項目を読み飛ばす | `=` の無い項目・`=` が 2 つの項目・相対パスの項目が `errors` に入る |
| `by_map` | `/work` のキーで `/work/wt/a` が `/srv/data/wt/a` になる | `/work` は `/work2/a` に当たらない。`/work` と `/work/wt` の両方が当たれば `/work/wt` を使う。作業場所がキーと同じなら値そのもの | 当たらなければ `None` |
| `parse_mounts` | `bind` と `volume` の 2 件を読む | `null` は空の一覧。`Source` の無い要素は空の `Source` で残る | 空文字・JSON でない文字列・オブジェクト 1 つは `None` |
| `by_mounts` | `/work` → `/srv/data` のバインドで `/srv/data/wt/a` になる。名前付きボリュームの `Source` でも同じ | 入れ子の 2 つのマウント（`/work` と `/work/wt`）で深いほうを使う | 含むマウントが無いと `None`。最も深いのが `tmpfs`（`Source` 無し）なら、浅いバインドがあっても `None` |
| `decide` | 対応表に当たると `read_mounts` を呼ばずに `MAP` を返す。当たらなければマウントから `MOUNT` を返す | 置き換えた値が元と同じなら `basis` は `None` | 読めないと元のパス・`None`。見えないと元のパス・`UNSEEN`。対応表に誤りがあれば、読めた項目に当たってもマウントの結果と `map_errors` を返す |
| `unseen_text`・`map_errors_text` | 文に作業場所のパスか読めなかった項目が入る | — | — |

## 自分のコンテナのマウントの読み取り

満たす決定: 決定 1・4、非機能の条件（システム環境）

分け方の理由: Docker の起動は `Shell` だけが行う（設計書の「今の姿」）。出力の読み取りは判断の側（`parse_mounts`）に置き、`Shell` は出力をそのまま返す。差し替えた実行系での確かめ（非機能の条件）を、出力の文字列を渡すだけで書けるためである。

`Shell` は、最初に問い合わせた結果を持ち、2 回目からは Docker を起動せずにその結果を返す。見回り・回収は割り当て表の行ごとに値を組み立てるので、結果を持たないと、行の数だけ `container inspect` を打つことになる。自分のコンテナのマウントは 1 回のコマンドの間は変わらず、CLI は 1 回のコマンドで `Shell` を 1 つだけ作って使う（`cli_env.py` の `container.Shell.from_env()`）。そのため、`Shell` に持たせれば、呼び出し元を変えずに 1 回のコマンドで最大 1 回になる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Shell.own_mounts` | `container.py` | 新設 | `(self) -> Optional[str]` | `socket.gethostname()` の名前で `container inspect --format '{{json .Mounts}}'` を打ち、終了コード 0 なら標準出力を、ほかは `None` を返す。結果（`None` も含む）を `Shell` に持ち、同じ `Shell` での 2 回目からは打たずに同じ結果を返す |

- `Shell.own_mounts`
  - 副作用: 外部コマンド（`self.docker_run` 経由。`NDF_DOCKER_COMMAND` の差し替えに乗る）を、同じ `Shell` で最大 1 回打つ
  - 結果の持ち方: `Shell` は `frozen` のデータクラスなので、比較と表示から外した辞書のフィールド（`field(default_factory=dict, compare=False, repr=False)`）に入れる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `Shell.own_mounts` | 終了コードが 0 でない | 自分のコンテナを引けない（ホストで直接動く・DinD・ホスト名を変えた DooD） | 終了コードを見る | `None` を返す（呼び出し元は今のパスのまま進む。決定 4） | 出力なし | 無し |
| `Shell.own_mounts` | Docker を起動できない | 実行系が無い | `run_process` が終了コード 127 を返す | 同上 | 同上 | 無し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Shell.own_mounts` | 差し替えた実行系へ `container inspect --format {{json .Mounts}} <ホスト名>` が届き、出力を返す | 同じ `Shell` で 2 回呼ぶと、`container inspect` は 1 回だけ届き、2 回とも同じ出力を返す | 終了コード 1 で `None`。2 回目も打たずに `None` |

## テスト環境の値の組み立て

満たす決定: 決定 3・5・6、受け入れ条件 1・3・5

分け方の理由: 対応表をどこから読むか（環境変数か設定か。決定 3）と、`Shell` を読む関数として渡すことを `host_decision` の 1 か所にまとめる。`compose_values`・`compose`・`compose_env` は、判断の結果を引数で受け取れるようにする。`up` と `compose-env` が 1 度だけ問い合わせた結果を、値の組み立てと出力の両方に使うためである。引数を省いたときは `compose_values` がその場で判断する。見回りと回収は割り当て表の行ごとに `compose_values` を呼ぶが、マウントの問い合わせは `Shell` が持つ結果を使い回すので、1 回のコマンドで `container inspect` は最大 1 回である（「自分のコンテナのマウントの読み取り」）。判断そのものを行ごとにし直すのは、行ごとに作業場所が違い、対応表とマウントから決めるパスも違うためである。そのため、見回り・回収・`reach`・`down`・`stop` の呼び出し元は今のまま変えなくてよい。`compose_values` の戻り値は変えない。既存のテスト（`test_without_shared_store_up_test_down_keep_todays_calls`）が辞書と照らしているためである（受け入れ条件 5）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `host_decision` | `testenv.py` | 新設 | `(t: Target, worktree: str) -> hostpath_decide.Decision` | 環境変数 `NDF_HOST_PATH_MAP` の値が空白を除いて空でなければ、それを `parse_env` で読む。空か空白だけなら、設定 `testenv.host_paths` を `parse_setting` で読む。読んだ対応表を、`decide` へ `t.shell.own_mounts` と一緒に渡す |
| `compose_values` | `testenv.py` | 変更 | `(t: Target, row: dict[str, Any], decision: Optional[hostpath_decide.Decision] = None) -> dict[str, str]` | `NDF_WORKTREE` に判断の結果の `path` を入れる。見えない場所でも対応表の誤りでも例外にしない |
| `compose` | `testenv.py` | 変更 | `(t: Target, row: dict[str, Any], *args: str, decision: Optional[hostpath_decide.Decision] = None) -> int` | 受けた判断を `compose_values` へ渡す |
| `compose_env` | `testenv.py` | 変更 | `(t: Target, decision: Optional[hostpath_decide.Decision] = None) -> dict[str, str]` | 受けた判断を `compose_values` へ渡す |

- `compose_values`
  - 事前条件: 無し。`decision` を省くか、`decision.worktree` が行の作業場所と違えば、その場で `host_decision` を呼ぶ
  - 副作用: `decision` を省いたときは `host_decision` を呼ぶ。`container inspect` を打つのは、対応表に当たらず、かつ同じ `Shell` でまだ問い合わせていないときだけである

`decision.worktree` が行と違うときにその場で判断し直すのは、別の作業場所の判断を誤って使わないためである。`decision.worktree` と行のパスを比べるだけで確かめられる。そのため、呼び出し元に「行と同じ作業場所の判断を渡す」ことを求めない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `host_decision` | 失敗しない（対応表の誤り・見えない場所は `Decision` に入る） | — | — | — | — | — |
| `compose_values` | 判断が `UNSEEN`・`map_errors` あり | 作業場所が見えない・対応表の書き誤り | `Decision` を見る | 止めずに続ける（見えないときは元のパスを、対応表に誤りがあるときはマウントから決めた値を入れる。決定 6） | `down`・`stop`・見回り・回収・`reach` は今と同じ出力 | 無し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `host_decision` | 設定の対応表に当たると `container inspect` を打たない | 環境変数が空文字なら設定を読む。環境変数があれば設定の項目を使わない | 環境変数の形が違えば `map_errors` が入る |
| `compose_values` | 差し替えたマウントで `NDF_WORKTREE` がホストのパスになる | 自分のコンテナを引けないと今と同じ辞書（受け入れ条件 5） | 見えない場所でも例外にせず元のパスを入れる |
| `compose`・`compose_env` | 受けた判断の `path` が `NDF_WORKTREE` に入り、`container inspect` を打ち直さない | 判断を省くと 1 度だけ打つ | — |
| `reclaim`・`testenv_sweep.reap` | 作業場所の違う 2 つの行を回すと、`container inspect` は 1 回だけ打たれ、それぞれの行の `NDF_WORKTREE` がその行のホストのパスになる | 対応表に当たると 1 回も打たない | — |

## テスト環境の起動

満たす決定: 決定 6、受け入れ条件 1・4

分け方の理由: `up` の戻り値（終了コード）は変えない。既存のテストが `testenv.up(t) == 0` と照らしているためである。出力に判断の結果を載せるため、終了コードと判断を返す `start` を新設し、`up` は `start` の終了コードを返すだけにする。出力のために判断をもう 1 度問い合わせる形は採らない。2 回の問い合わせの間でマウントが変わると、起動に使った値と出力が食い違うためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `start` | `testenv.py` | 新設 | `(t: Target, profile: Optional[str] = None, value: Optional[str] = None, wait: tuple[str, ...] = ()) -> Started` | 割り当ての前に判断を 1 度行い、対応表の誤りか見えない場所なら止め、ほかは今の `up` の手順で起動して終了コードと判断を返す |
| `up` | `testenv.py` | 変更 | 変えない（`-> int`） | `start(...).rc` を返す。見えない場所と対応表の誤りで `TestenvError` を出すようになる |

`Started` は `rc: int` と `decision: hostpath_decide.Decision` を持つ型で、`testenv.py` に置く。

- `start`
  - 事前条件: 無し
  - 事後条件: 止めたときは割り当て表の行を取っておらず、compose を 1 度も打っていない。起動したときは `compose` に同じ判断を渡している
  - 副作用: `container inspect` を最大 1 回、ほかは今の `up` と同じ（割り当て表への書き込み・`docker compose up`）

判断を割り当ての前に置くのは、止めるときにスロットを取らないためである。現在の作業場所の行の `worktree` は `t.key` なので、割り当ての前でも同じパスで判断できる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `start` | 対応表の形が違う | 設定か環境変数の書き誤り | `decision.map_errors` が空でない | 止める（`TestenvError(map_errors_text(...))`）。見えない場所より先に見る | `stopped`・`cause.kind` は `precondition`・終了コードは 0 以外。`summary` に読めなかった項目 | 行もコンテナも作っていないので後始末は無い。直して打ち直せる |
| `start` | 作業場所が見えない | どのマウントにも含まれない | `decision.basis == UNSEEN` | 止める（`TestenvError(unseen_text(...))`） | 同上。`summary` に理由と直し方 2 つ | 同上 |

対応表の誤りを見えない場所より先に見るのは、対応表を直せば見えない場所も解消することがあり、利用者が先に直すべきなのは自分の書いた値だからである。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `start` | 差し替えたマウントで `docker compose up` の環境の `NDF_WORKTREE` がホストのパスになり、`Started.decision.basis` が `MOUNT` | 自分のコンテナを引けないと今と同じ呼び出しの並び（`container inspect` が 1 つ増えるだけ） | 見えない場所と対応表の誤りで `TestenvError`、compose の呼び出しが 0 件、割り当て表に行が無い |
| `up` | `start` の終了コードを返す | — | 同上の `TestenvError` がそのまま出る |

## 結果の出力

満たす決定: 決定 6、受け入れ条件 4、非機能の条件（運用・保守性）

分け方の理由: 次の 2 つの処理を、`up`・`env`・`compose-env` の 3 つの処理で共有する。1 つは直したかどうかで載せる項目を決める処理（`_host_fields`）で、もう 1 つは `summary` に添える知らせ（`_host_notes`）である。3 つの出力が同じ規則で項目を載せるためである。`TESTENV_HANDLERS` の `up` の項目を、今の無名関数から `_te_up` に分ける。`start` の判断を出力へ載せる処理が要るためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_host_fields` | `cli_env.py` | 新設 | `(d: hostpath_decide.Decision) -> dict[str, str]` | `basis` が `MAP`・`MOUNT` なら `host_worktree`・`host_basis` を、`UNSEEN` なら `host_basis` だけを、ほかは空を返す |
| `_host_notes` | `cli_env.py` | 新設 | `(d: hostpath_decide.Decision) -> str` | `UNSEEN` なら「`up` ならここで止まる」と `unseen_text` を、`map_errors` があれば `map_errors_text` を、`summary` に添える文として返す。無ければ空 |
| `_te_up` | `cli_env.py` | 新設 | `(tool: str, t: testenv.Target, args: argparse.Namespace) -> dict[str, Any]` | `testenv.start` を呼び、終了コードが 0 でなければ今の `_rc` と同じ `stopped` を、0 なら `ok` を返す。直したときだけ `metrics` に `worktree`（直す前）と `_host_fields` の値を載せ、直さなかったときは今と同じ出力にする |
| `_te_env` | `cli_env.py` | 変更 | 変えない | 行の値に `_host_fields(host_decision(t, t.key))` を足し、`summary` に `_host_notes` を添える |
| `_te_compose_env` | `cli_env.py` | 変更 | 変えない | 判断を 1 度行って `compose_env` へ渡し、割り当てがあるときだけ `metrics` に `host_basis` を足し、`summary` に `_host_notes` を添える |

`_te_compose_env` の `metrics` に `host_worktree` を載せないのは、直した後のパスが一覧の `NDF_WORKTREE` の値と同じだからである（設計書の出力の表）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_te_up` | `TestenvError` | `start` が止めた | 今の `run_testenv` の `except` | 呼び出し元へ返す（今の扱いのまま） | `stopped`・`precondition`・終了コードは 0 以外 | 直して打ち直せる |
| `_te_env`・`_te_compose_env` | 見えない場所・対応表の誤り | 作業場所が見えない・対応表の書き誤り | `Decision` を見る | 既定値で続ける（`ok`） | `summary` に知らせ、`host_basis` に `unseen` | 無し |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_te_up` | `worktree`・`host_worktree`・`host_basis`（直したときだけ） | 結果 JSON の `metrics` | 対応表の全体（読めなかった項目だけを `summary` に出す） |
| `_te_env` | `host_worktree`・`host_basis` | 結果 JSON の `items` と `metrics` | 同上 |
| `_te_compose_env` | `host_basis` | 結果 JSON の `metrics` | 同上 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_te_up` | 直したとき `metrics` に 3 つの値が載る | 直さなかったとき、今の出力（`起動 を終えた`）と同じ | 見えない場所で `stopped`・終了コード 0 以外・`summary` に直し方 2 つ |
| `_te_env` | 直したとき `host_worktree`・`host_basis` が載る | 自分のコンテナを引けないと今の出力と同じ（`host_basis` も注意も載らない） | 見えない場所で `host_basis` が `unseen`、`summary` に「`up` ならここで止まる」。対応表の誤りで `summary` に読めなかった項目 |
| `_te_compose_env` | 直したとき `host_basis` が載り、一覧の `NDF_WORKTREE` がホストのパス | 割り当てが無いとき今の出力と同じ | 見えない場所で `host_basis` が `unseen`、`NDF_WORKTREE` は元のパス |
| `_host_fields`・`_host_notes` | 上の 3 つの処理のテストで縛る | — | — |

## 設定のスキーマ

満たす決定: 決定 3、受け入れ条件 3

分け方の理由: 関数を持たない。2 つのスキーマのファイルは、1 バイトも違わない写しのままにする（2 つが 1 バイトでも違うと、`scripts/check-ndf-contracts.py` の検査が別の定義とみなして落ちる）。

`testenv.properties` に `host_paths` を足す。型はオブジェクトで、`propertyNames` と `additionalProperties` の値を、`/` で始まる文字列（`pattern: "^/"`）に限る。`description` には、キーが開発コンテナの中のパス、値がホストのパスであることと、機器ごとに違うので個人設定へ書くことを書く。個人設定から除く項目（`LOCAL_TESTENV_EXCLUDED`）には足さない（決定 3）。

## 手順書

満たす決定: 決定 3・4・5・6、受け入れ条件 6

分け方の理由: 関数を持たない。`.md` の文言を照合するテストは書かず、レビューで読む（設計書のテスト設計）。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/skills/worktree/references/test-execution.md` | 「コンテナの中（DooD）では、バインド元をデーモンから見たパスにするのはプロジェクトの compose の定義の持ち物である」の段落を消し、NDF が `NDF_WORKTREE` をホストのパスへ直して渡すこと・直した根拠を出力で確かめる方法・見えない場所で `up` が止まるときの直し方・自分のコンテナを引けない DooD（ホスト名を変えた環境）では対応表を渡すことを書く。変数の表の `NDF_WORKTREE` の行を「バインド元に使う作業場所の絶対パス（DooD ではホストのパス）」にする |
| `plugins/ndf/skills/worktree/references/ndf-settings.md` | 「テスト実行を分けるリポジトリ」の表に `host_paths` の行を足し、「機械ごとに違う値は個人設定へ書く」に対応表の例と環境変数 `NDF_HOST_PATH_MAP` の書き方を足す |
| `plugins/ndf/skills/docker-container-access/02-dood-access.md` | 「bind mountの注意点」に、`ndf worktree testenv` のテスト環境では NDF がパスを直して渡すことと、`test-execution.md` への案内を足す |

## テストの補助

満たす決定: 受け入れ条件 1・3・4・5

分け方の理由: 今の `FakeShell` は `argv[1:3]` をキーに出力を返し、決めていないキーには終了コード 0 と空の出力を返す。この設計では `FakeShell` を変えない。`container inspect` の空の出力は `parse_mounts` が「読めない」と読むので、既存のテストは今のパスのまま通る。マウントを差し替えるテストのために、出力の JSON を作る補助を足す。

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `mounts_output` | `plugins/ndf/tests/support/worktree_fakes.py` | 新設 | `(*mounts: tuple[str, str, str]) -> Completed` | `(Type, Source, Destination)` の並びから、`container inspect --format '{{json .Mounts}}'` と同じ形の出力を作る |
