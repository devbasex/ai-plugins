# worktree のテスト環境: DB とキャッシュを 1 組だけ動かし、worktree ごとの接頭辞で分けるの詳細設計（#5456）

元の設計書は [design.md](./design.md) にある。この文書は、設計書の構成要素をファイルと関数の粒度へ下ろす。設計書の決定で説明が済むことは決定の番号で指し、この文書で新たに決めたことには理由を添える。

## モジュールマップ

```text
plugins/ndf/
├── src/ndf/domains/worktree/
│   ├── testenv_store.py*      共用のストアの設定の検査・起動・生死の確認・消すコマンド
│   ├── testenv_decide.py      データの接頭辞を作る純粋な関数を足す
│   ├── testenv.py             割り当て・テスト・破棄・回収から testenv_store を呼ぶ
│   ├── cli_env.py             アクション store-up を足す
│   ├── merged.py              マージの後の回収で、設定の誤りを kept の記録にする
│   └── ndf_settings.py        個人設定の testenv から expose と shared_store を除く
├── contracts/schemas/ndf-settings/worktree.schema.json
├── skills/worktree/schemas/registry.schema.json
└── tests/domains/worktree/
    ├── test_worktree_store.py*
    ├── test_worktree_envs.py
    ├── test_worktree_env_decide.py
    ├── test_worktree_cli.py
    └── test_worktree_merged.py
```

依存の向き: `cli_env`・`merged` → `testenv` → `testenv_store` → `testenv_decide`・`container`・`deps` の一方向で、循環は無い（`merged` から `testenv` への依存は、これまでもある）。`cli_env` は `store-up` のときだけ `testenv_store` を直接呼ぶ。`testenv_store` は `testenv`（`Target` 型と `TestenvError`）を参照しない。

分け方の理由: 共用のストアは別の集約（設計書の「集約」の表）で、`testenv.py` へ足すと割り当ての集約と責務が混ざる（設計書の「影響と危険」の `testenv.py` の行）。`testenv_store` が `Target` を受け取らないのは、`testenv` から `testenv_store` への一方向の依存にするためである（設計書の構成要素の表）。

`testenv_store` の失敗は `StoreError` で返し、`testenv` の境界で `TestenvError` へ包み直す。今の呼び出し元のうち、`cli_env.run_testenv`・`testenv_sweep.close_for_removal`・`_reclaim_one` は `TestenvError` を受ける。包み直せば、これらに新しい例外の型を足さずに済む。この設計では、`cli_env` の `store-up` だけが、起動の `testenv_store.start_store` を `testenv` を通さずに直接呼ぶ。そのため、`run_testenv` で `StoreError` も受けるようにする。

この文書の異常系の表にある「`stopped`（`precondition`）」は、コマンドの結果 JSON の `status` が `stopped` で、止まった理由の種類（`cause.kind`）が `precondition` であることを指す。`testenv_store` の関数 `stopped_services` とは別のものである。

`merged.after_merge` は、マージの後の片付けの最後に `testenv.reclaim` を呼ぶが、今は `TestenvError` を受けない。今の `reclaim` は例外を投げないためである。この設計では `reclaim` が設定の誤りで `TestenvError` を投げるので、`after_merge` でこれを受ける（下の「merged」）。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/worktree/testenv_store.py` | 新設 | 共用のストアの設定を読んで検査し、起動・生死の確認・消すコマンドを打つ | `container`・`deps`・`testenv_decide` | `StoreError`・`Store`（dataclass）・モジュール | `parse`・`start_store`・`stopped_services`・`strays`・`ensure_running`・`drop_prefix`・`_file_args`（新設） |
| `plugins/ndf/src/ndf/domains/worktree/container.py` | 変更 | プロジェクトの動いているサービスの名前を 1 回の `docker ps` で読む | 無し | `Shell` | `Shell.services`（新設） |
| `plugins/ndf/src/ndf/domains/worktree/testenv_decide.py` | 変更 | 環境名からデータの接頭辞を作る | 無し | モジュール | `store_prefix`（新設）、`compose_values`（変更。定数 `SHARED_NETWORK_ENV` を使う） |
| `plugins/ndf/src/ndf/domains/worktree/testenv.py` | 変更 | 割り当て・起動・テスト・破棄・回収で共用のストアを扱う | `testenv_store` ほか今のまま | モジュール | `shared_store`・`_check_store`・`_discarding`・`_prefix_to_drop`・`_drop_data`（新設）、`assign`・`compose_values`・`up`・`test_values`・`run_test`・`_down_args`・`down`・`_reclaim_one`・`reclaim`（変更） |
| `plugins/ndf/src/ndf/domains/worktree/cli_env.py` | 変更 | アクション `store-up` を受け、`env` の出力に接頭辞を足す | `testenv`・`testenv_store` | モジュール | `_te_store_up`（新設）、`_te_env`・`run_testenv`（変更）、定数 `TESTENV`・`TESTENV_HANDLERS`（変更） |
| `plugins/ndf/src/ndf/domains/worktree/merged.py` | 変更 | マージの後の回収が設定の誤りで止まっても、片付けの記録を返す | 今のまま（`testenv`） | モジュール | `after_merge`（変更） |
| `plugins/ndf/src/ndf/domains/worktree/ndf_settings.py` | 変更 | 個人設定の `testenv` から 2 つの項目を除いて重ねる | 今のまま | モジュール | `_strip_local_testenv`（新設）、`_local_overrides`（変更） |
| `plugins/ndf/contracts/schemas/ndf-settings/worktree.schema.json` | 変更 | `testenv.shared_store` の形を定める | 無し | — | — |
| `plugins/ndf/skills/worktree/schemas/registry.schema.json` | 変更 | 割り当て表の行の `store_prefix` の形を定める | 無し | — | — |
| `plugins/ndf/tests/domains/worktree/test_worktree_store.py` | 新設 | `testenv_store` と `container.Shell.services` の単体テスト | `testenv_store`・`container` | — | — |
| `plugins/ndf/tests/domains/worktree/test_worktree_envs.py` | 変更 | `testenv` と `ndf_settings` の振る舞いのテスト | `testenv`・`ndf_settings` | — | — |
| `plugins/ndf/tests/domains/worktree/test_worktree_env_decide.py` | 変更 | `store_prefix` のテスト | `testenv_decide` | — | — |
| `plugins/ndf/tests/domains/worktree/test_worktree_cli.py` | 変更 | `store-up` と `env` の結果 JSON のテスト | `cli_env` | — | — |
| `plugins/ndf/tests/domains/worktree/test_worktree_merged.py` | 変更 | マージの後の回収が設定の誤りで止まったときの記録のテスト | `merged` | — | — |

手順書（`test-execution.md`・`ndf-settings.md`・`merged/SKILL.md`）と生成する契約の文書は関数を持たないので、この文書では扱わない。手順書に書く中身は、設計書の構成要素の表の「手順書」の行にある。生成する契約の文書は `ndf check --write-spec` で作り直す（設計書の構成要素の表）。

## testenv_store（新設）

満たす決定: 決定 1・3・9・11、不変条件 I1・I4・I6、受け入れ条件 1・6・7

分け方の理由: 設定の検査（`parse`）と、docker を打つ処理（`start_store`・`ensure_running`・`drop_prefix`）を分ける。検査は `env`・`down`・回収などの docker を打たない経路でも先に要るためである。生死の確認は「止まっているサービス」（`stopped_services`）と「worktree のプロジェクトで動いているサービス」（`strays`）の 2 つの照会に分ける。消す前の確認には `strays` が要らないためである（破棄の直後で、worktree のプロジェクトは関係しない）。分けておけば、`ensure_running` の `environment` を省いて `stopped_services` だけを見られる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `parse` | `testenv_store.py` | 新設 | `parse(section: Mapping[str, Any], repo_name: str) -> Optional[Store]` | `testenv` セクションの `shared_store` を読み、無ければ `None`、形が違うか I6 に反すれば `StoreError` を返す |
| `_file_args` | `testenv_store.py` | 新設 | `_file_args(store: Store, main_dir: Path) -> list[str]` | `compose_files` を `-f <実体の絶対パス>` の並びにする。メインディレクトリの外・symlink・無いファイルを指せば `StoreError` |
| `start_store` | `testenv_store.py` | 新設 | `start_store(store: Store, main_dir: Path, shell: container.Shell) -> None` | `docker compose -p <project> -f … up -d --wait <services…>` をメインディレクトリで打つ |
| `Shell.services` | `container.py` | 新設 | `services(self, project: str) -> list[str]` | プロジェクトのラベルだけで絞った `docker ps` を 1 回打ち、`--format '{{.Label "com.docker.compose.service"}}'` で、動いているコンテナのサービスの名前を返す。終了コードが 0 以外なら空 |
| `stopped_services` | `testenv_store.py` | 新設 | `stopped_services(store: Store, shell: container.Shell) -> list[str]` | 共用のストアのプロジェクトで動いていないサービスの名前を、設定の順で返す。`shell.services(store.project)` を 1 回呼び、そこに無い設定の `services` を返す |
| `strays` | `testenv_store.py` | 新設 | `strays(store: Store, shell: container.Shell, environment: str) -> list[str]` | worktree の環境名のプロジェクトで動いている、設定の `services` の名前を返す（I1）。`shell.services(<環境名のプロジェクト>)` を 1 回呼び、そこにある設定の `services` を設定の順で返す |
| `ensure_running` | `testenv_store.py` | 新設 | `ensure_running(store: Store, shell: container.Shell, environment: Optional[str] = None) -> None` | 共用のストアが動いていなければ、また `environment` を渡したときは I1 に反すれば、`StoreError` |
| `drop_prefix` | `testenv_store.py` | 新設 | `drop_prefix(store: Store, main_dir: Path, shell: container.Shell, prefix: str) -> None` | 共用のストアが動いているのを確かめてから、1 つの接頭辞を消す `drop_command` を打つ |

`parse` には `repo_name` を渡す。I6 の「`<リポジトリ>-wt-` で始まらない」を、環境名と同じ規則（`testenv_decide.slug(repo_name) + "-wt-"`）で判定するためである。`Target` を渡すと `testenv` への依存ができる。

- `parse`
  - 事前条件: `section` は `testenv` セクションのオブジェクト
  - 事後条件: `Store` を返したとき、次が成り立つ。`project` は `container.compose_project(project) == project` を満たし、`<slug(repo_name)>-wt-` で始まらない。`compose_files` と `services` は 1 件以上の空でない文字列で、`compose_files` はどれも `deps.safe_relative` を満たす。`prefix_env` は環境変数の名前の形（`[A-Za-z_][A-Za-z0-9_]*`）で、`drop_command` は空でない。`network` は `shared_network` の値（無ければ空文字）
- `_file_args`
  - 副作用: ファイルの有無と実体のパスを読む
- `start_store`
  - 事前条件: `parse` が返した `Store`
  - 事後条件: 戻ったとき、`--wait` が通り、`services` のコンテナが動いて healthy である
  - 副作用: 外部コマンド `docker compose`。`NDF_SHARED_NETWORK` に `store.network` を渡し、作業ディレクトリはメインディレクトリ
- `stopped_services`・`strays`
  - 副作用: `container.Shell.services`（プロジェクトのラベルで絞った `docker ps` を 1 回）。コンテナとボリュームを変えない（I4・決定 11）
- `ensure_running`
  - 副作用: `stopped_services`・`strays` と同じ
- `drop_prefix`
  - 事前条件: `prefix` は割り当て表の行の `store_prefix`（作り直した値でない。決定 2）
  - 副作用: 外部コマンド `sh -c <drop_command>`。作業ディレクトリはメインディレクトリで、`NDF_STORE_PREFIX`・`NDF_STORE_PROJECT`・設定の `prefix_env` を渡す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `parse` | 必須の項目が無い・型が違う | 設定の誤り | 項目ごとの型の判定 | `StoreError` を呼び出し元へ返す | `stopped`（`precondition`）。`summary` に `testenv.shared_store.<項目>` と期待する形 | 後始末は無い。設定を直して打ち直す |
| `parse` | `project` が compose のプロジェクト名に使えない、または `<リポジトリ>-wt-` で始まる | 設定の誤り（I6） | `container.compose_project`・前方一致 | `StoreError` を返す | `stopped`（`precondition`）。`summary` に `project` の値と理由 | 同上 |
| `parse` | `prefix_env` が環境変数の名前の形でない | 設定の誤り | 正規表現 | `StoreError` を返す | `stopped`（`precondition`）。`summary` に値 | 同上 |
| `_file_args` | メインディレクトリの外・symlink・無いファイルを指す | 設定の誤り・ファイルの消失 | `deps.safe_relative`・`is_symlink`・`realpath`・`is_file` | `StoreError` を返す | `stopped`（`precondition`）。`summary` にパスと理由 | 同上 |
| `start_store` | コンテナの実行系が無い | docker が入っていない | `shell.has_docker()` | `StoreError` を返す | `stopped`（`precondition`）。「コンテナの実行系が見つからない」 | 実行系を入れて打ち直す |
| `start_store` | `docker compose up` が 0 以外で終わる | 定義の誤り・ポートの衝突・healthcheck が通らない | 終了コード | `StoreError` を返す | `stopped`（`precondition`）。`summary` にプロジェクトと終了コード | compose の `up` は冪等なので、原因を直して打ち直す |
| `stopped_services`・`strays` | `docker ps` が失敗する | 実行系の不調 | `Shell.services` が空を返す | 失敗と「動いていない」を区別せず、`docker ps` の結果を空として扱う。`stopped_services` は全部の名前を、`strays` は空を返す（決定 11） | 呼び出し元の扱いに従う | — |
| `ensure_running` | コンテナの実行系が無い | docker が入っていない | `shell.has_docker()` | `StoreError` を返す | `stopped`（`precondition`）。「コンテナの実行系が見つからない」 | 実行系を入れて打ち直す |
| `ensure_running` | 動いていないサービスがある | 共用のストアを起こしていない・止まった | `stopped_services` が 1 件以上 | `StoreError` を返す | `stopped`（`precondition`）。`summary` にプロジェクト・止まっているサービス・`shared_network`・`ndf worktree testenv store-up`（受け入れ条件 7） | `store-up` を打ってから打ち直す |
| `ensure_running` | worktree のプロジェクトで共用のサービスが動いている | テストのコマンドが依存のサービスを起こした（I1） | `strays` が 1 件以上 | `StoreError` を返す | `stopped`（`precondition`）。`summary` にサービスの名前と、`--no-deps` で起動するか定義から外す案内 | 利用者がそのサービスを止めるか `down` を打ってから打ち直す |
| `drop_prefix` | 共用のストアが止まっている | 共用のストアを起こしていない・止まった | `ensure_running` | `StoreError` を返す（消さない） | 呼び出し元が `down` の失敗か回収の `kept` にする（I5） | `store-up` の後に `down` か回収を打ち直す |
| `drop_prefix` | `drop_command` が 0 以外で終わる | 利用先のコマンドの失敗・資格情報の誤り | 終了コード | `StoreError` を返す | プロジェクト・接頭辞・終了コード。コマンドの文字列と標準エラーは載せない | コマンドを直して打ち直す。`drop_command` は消す対象が無くても 0 で終わるように書く（下の「並行と排他」） |

`stopped_services`・`strays` は `docker ps` の失敗を空として扱う。そのため失敗は、`stopped_services` では「全部止まっている」と、`strays` では「worktree のプロジェクトで何も動いていない」と読める。`ensure_running` は先に `stopped_services` を見て止めるので、実行系の不調では必ずテストを止める側へ倒れる（決定 11）。

`drop_prefix` の失敗の `summary` に `drop_command` の文字列と標準エラーを載せないのは、資格情報（`mysql -p<パスワード>` など）がコマンドや出力に含まれうるためである。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `parse` | `section` に `shared_store` が無い | `None`（共用のモードを使わない。受け入れ条件 8） |
| `parse` | `shared_store` がオブジェクトでない | `StoreError` |
| `parse` | 項目の誤りが 2 つ以上ある | 誤りをすべて 1 つの `StoreError` に並べる（1 回の打ち直しで直せるように） |
| `ensure_running` | `stopped_services` が 1 件以上 | `StoreError`（止まっている） |
| `ensure_running` | `stopped_services` が 0 件、`environment` あり、`strays` が 1 件以上 | `StoreError`（I1） |
| `ensure_running` | `stopped_services` が 0 件、`environment` なしか `strays` が 0 件 | 戻る |

- 計算量の注意: `stopped_services` と `strays` は、それぞれ `docker ps` を 1 回だけ打ち、サービスの数によらない。`test`・`up` の前の確認（`environment` あり）では合わせて 2 回、消す前の確認（`environment` なし）では 1 回になる。設定の `services` との突き合わせは、件数（2〜3 件を想定）の積で済む

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Store` | 型（frozen dataclass。`project: str`・`compose_files: tuple[str, ...]`・`services: tuple[str, ...]`・`prefix_env: str`・`drop_command: str`・`network: str`） | `testenv_store.py` | — |
| `StoreError` | 型（`Exception`） | `testenv_store.py` | — |
| `KEY` | 定数 | `testenv_store.py` | `"shared_store"` |
| `PREFIX_ENV` | 定数 | `testenv_store.py` | `"NDF_STORE_PREFIX"` |
| `PROJECT_ENV` | 定数 | `testenv_store.py` | `"NDF_STORE_PROJECT"` |
| `STORE_UP` | 定数（案内に出すコマンド） | `testenv_store.py` | `"ndf worktree testenv store-up"` |
| `_ENV_NAME` | 定数（正規表現） | `testenv_store.py` | `^[A-Za-z_][A-Za-z0-9_]*$` |

`network` は `Store` に持たせる。`start_store` が `NDF_SHARED_NETWORK` を渡すときと、`ensure_running` の案内に載せるときに、`testenv` セクションを読み直さないためである。`NDF_SHARED_NETWORK` の名前は `testenv_decide.SHARED_NETWORK_ENV` の 1 か所に置く（下の testenv_decide）。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `start_store` | 失敗したときのプロジェクトと終了コード | 結果 JSON の `summary`（`StoreError` の文） | compose の標準出力 |
| `ensure_running` | プロジェクト・止まっているサービス・`shared_network`・`store-up`。I1 ではサービスの名前と案内 | 結果 JSON の `summary` | — |
| `drop_prefix` | プロジェクト・接頭辞・終了コード | 結果 JSON の `summary`、回収では `items[].reason` | `drop_command` の文字列・標準出力・標準エラー（資格情報を含みうる） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `parse` | `container.compose_project`（compose のプロジェクト名へ揃える） | `container.py` を読んだ | 使う。`compose_project(project) == project` で、揃える前と後が同じ名前だけを受ける |
| `parse` | `testenv_decide.slug`（環境名の頭を作る） | `testenv_decide.py` を読んだ | 使う。I6 の前方一致を環境名と同じ規則で作る |
| `_file_args` | `testenv.compose_file_args`・`testenv._row_files` | `testenv.py` を読んだ | 使えない。前者は worktree の配下かを `Target` で判定し、後者は外を指す定義を黙って落とす。共用のストアでは、メインディレクトリを基準に、誤りを止める側へ倒す。安全な相対パスの判定は `deps.safe_relative` を使う |
| `start_store` | `container.Shell.docker_run` | `container.py` を読んだ | 使う |
| `stopped_services`・`strays` | `container.Shell.containers`（ラベルで絞った `docker ps`） | `container.py:83-89` を読んだ | 使わない。サービスのラベルで絞るのでサービスごとに 1 回打つことになり、返すのもコンテナの名前でサービスの名前ではない。同じ `PROJECT_LABEL`・`SERVICE_LABEL` を使う `Shell.services` を足し、プロジェクトごとに 1 回の照会にする（決定 11） |
| `ensure_running` | `testenv._workdirs`（停止済みを含むコンテナの作業ディレクトリ） | `testenv.py` を読んだ | 使えない。`-a` で停止済みも数えるため、動いているかの判定にならない |
| `drop_prefix` | `container.Shell.sh`（`sh -c` で設定のコマンドを打つ） | `container.py` と `testenv_sweep._expose` を読んだ | 使う。`expose.open_command` と同じ打ち方に揃える（決定 3） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `parse` | 5 項目がそろえば `Store` を返し、`network` に `shared_network` が入る | `shared_store` が無ければ `None`。`project` が `<リポジトリ>-wtx` のように `-wt-` の手前だけ一致する名前は通る | 項目の欠け・型の誤り・`services` が空の配列・`project` に大文字や `.`・`project` が `<リポジトリ>-wt-` で始まる・`prefix_env` が `1X` で、それぞれ `StoreError`（I6） |
| `_file_args` | メインディレクトリの下のファイルが `-f <実体>` になる | — | `../x.yml`・symlink・無いファイルで `StoreError` |
| `start_store` | docker へ渡る引数が `compose -p <project> -f … up -d --wait <services…>`、作業ディレクトリがメインディレクトリ、`NDF_SHARED_NETWORK` が渡る | — | 実行系が無い・終了コードが 1 で `StoreError`。`summary` にプロジェクトと終了コード |
| `Shell.services` | docker へ渡る引数が `ps --filter label=com.docker.compose.project=<project> --format {{.Label "com.docker.compose.service"}}` で、出力の各行の名前を返す | 動いているコンテナが無ければ空 | 終了コードが 1 なら空 |
| `stopped_services` | 全部動いていれば空。`docker ps` は 1 回だけ打たれる | 1 つだけ止まっていればその名前だけ | `docker ps` が失敗すると全部の名前を返す |
| `strays` | worktree のプロジェクトで何も動いていなければ空 | — | `mysql` が動いていれば `["mysql"]` |
| `ensure_running` | 動いていれば戻る。docker へ渡るのは `ps` だけ（I4）で、`environment` ありで 2 回 | `environment` を省くと `strays` の照会を打たず、`ps` は 1 回 | 止まっている・I1 に反する・実行系が無いで `StoreError`。止まっているときの文にプロジェクト・サービス・`shared_network`・`store-up` が載る（受け入れ条件 7） |
| `drop_prefix` | `sh -c <drop_command>` がメインディレクトリで打たれ、3 つの環境変数に接頭辞とプロジェクトが渡る | — | 止まっていれば `drop_command` を打たずに `StoreError`。終了コード 1 で `StoreError`。文にコマンドの文字列が載らない |

## testenv_decide（変更）

満たす決定: 決定 2、不変条件 I2、受け入れ条件 2・3

分け方の理由: 接頭辞は環境名だけから決まる純粋な計算なので、環境名を作る `testenv_name` と同じモジュールに置く（決定 2）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `store_prefix` | `testenv_decide.py` | 新設 | `store_prefix(environment: str) -> str` | `"wt"` と、環境名の SHA-1 の 16 進の先頭 12 桁をつないだ 14 文字を返す |

`compose_values` はシグネチャと責務を変えない。辞書のキー `"NDF_SHARED_NETWORK"` を定数 `SHARED_NETWORK_ENV` に置き換えるだけである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `store_prefix` | 無し（どの文字列にも値を返す） | — | — | — | — | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `STORE_PREFIX_HEAD` | 定数 | `testenv_decide.py` | `"wt"` |
| `STORE_PREFIX_DIGEST` | 定数 | `testenv_decide.py` | `12` |
| `SHARED_NETWORK_ENV` | 定数 | `testenv_decide.py` | `"NDF_SHARED_NETWORK"` |

12 桁と頭の `wt` は決定 2 で決めた値である。頭を英字にするのは、数字で始まる DB の名前を引用符で囲まないと受けない DB があるためである。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `store_prefix` | `testenv_name` の要約値（SHA-1 の先頭 6 桁） | `testenv_decide.py` を読んだ | 使えない。要約値は 6 桁しかなく、衝突の余地が大きい。また、要約値は環境名の末尾に付くだけで、環境名そのものは長さが揃わない（`testenv_name` はリポジトリ名とブランチ名を頭に付ける）。要約の計算（`hashlib.sha1(..., usedforsecurity=False)`）は同じ形に揃える |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `store_prefix` | 同じ環境名から同じ値、違う環境名から違う値（受け入れ条件 2・3、I2） | 空文字・40 文字の環境名でも 14 文字で、`[a-z0-9]` だけからなり、`wt` で始まる | — |

## testenv（変更）

満たす決定: 決定 2・4・7・9・10、不変条件 I1・I3・I4・I5、受け入れ条件 1〜8

分け方の理由: 設定の読み取りは `shared_store` の 1 か所にまとめ、`TestenvError` への包み直しもそこで行う。次の 4 つをそれぞれ 1 つの関数にし、`down` と `_reclaim_one` の 2 つの経路から同じ関数を呼ぶ。消す条件と I3 の判定が 2 か所に分かれると、片方だけ直したときに食い違うためである（決定 7）。

| 役割 | 関数 |
| --- | --- |
| 生死の確認 | `_check_store` |
| ボリュームを消す条件 | `_discarding` |
| 消す接頭辞の判定 | `_prefix_to_drop` |
| 消す処理 | `_drop_data` |

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `shared_store` | `testenv.py` | 新設 | `shared_store(t: Target) -> Optional[testenv_store.Store]` | `testenv_store.parse(t.section, t.main_dir.name)` を呼び、`StoreError` を `TestenvError` へ包み直す |
| `_check_store` | `testenv.py` | 新設 | `_check_store(t: Target, row: dict[str, Any]) -> None` | 共用のモードなら、共用のストアが動いていて I1 に反しないことを確かめる |
| `_discarding` | `testenv.py` | 新設 | `_discarding(t: Target, volumes: bool) -> bool` | ボリュームと接頭辞のデータを消す条件（`--volumes` か `discard_volumes` が無し・`true`）かを返す |
| `_prefix_to_drop` | `testenv.py` | 新設 | `_prefix_to_drop(row: dict[str, Any], rows: list[dict[str, Any]]) -> Optional[str]` | 行の `store_prefix` を返す。行に無いか、同じ接頭辞の未解放の別の行があれば `None`（I3・決定 10） |
| `_drop_data` | `testenv.py` | 新設 | `_drop_data(t: Target, row: dict[str, Any]) -> None` | 割り当て表をその場で読み直し（`t.book.rows()`）、`_prefix_to_drop` に渡す。共用のモードで消す接頭辞があれば `testenv_store.drop_prefix` を打ち、失敗を `TestenvError` にする |
| `assign` | `testenv.py` | 変更 | 変えない | これまでのポートの書き込みに加え、共用のモードでは行に `store_prefix` が無ければ同じ書き込みで足し、返す行に含める（決定 10） |
| `compose_values` | `testenv.py` | 変更 | 変えない | これまでの値に加え、行に `store_prefix` があれば `NDF_STORE_PREFIX` を渡す。設定は読まない |
| `up` | `testenv.py` | 変更 | 変えない | `assign` の後、compose を打つ前に `_check_store` で確かめる |
| `test_values` | `testenv.py` | 変更 | 変えない | 共用のモードで行に `store_prefix` があれば、設定の `prefix_env` で接頭辞を渡す |
| `run_test` | `testenv.py` | 変更 | 変えない | `assign` の後、`test_values` の前に `_check_store` で確かめ、止まっていればテストのコマンドを起動しない（受け入れ条件 7） |
| `_down_args` | `testenv.py` | 変更 | 変えない | ボリュームを消すかを `_discarding` で決める（振る舞いは変えない） |
| `down` | `testenv.py` | 変更 | 変えない | 破棄が通り消す条件のときは、解放の前に `_drop_data` を打つ。失敗したら解放しない（I5） |
| `_reclaim_one` | `testenv.py` | 変更 | 変えない | OWN（どのコンテナも行の worktree から起動されている）の破棄が通った後と、NONE（コンテナが 1 つも無い）のときに、消す条件なら `_drop_data` を打つ。失敗したら `kept` にする（I5） |
| `reclaim` | `testenv.py` | 変更 | 変えない | 先頭で `shared_store` を呼び、設定が誤っていれば 1 件も回収せずに `TestenvError` |

`_prefix_to_drop` を `Target` を受けない関数にするのは、I3 の判定を割り当て表の行だけで単体テストできるようにするためである。

`_drop_data` は、呼び出し元から行の一覧を受け取らず、判定の直前に割り当て表を読み直す。`reclaim` がループの前に読んだ一覧を使うと、同じ回収で解放した行が未解放に見え続けるためである。たとえば、同じブランチの worktree を NDF を通さずに 2 回消すと、同じ接頭辞を持つ未解放の行が 2 つ残る。古い一覧で判定すると、どちらの行でももう一方が未解放に見え、2 行とも接頭辞を消さずに解放される。解放した行は次の回収でも対象にならないので、そのデータは消えずに残る（受け入れ条件 5 を満たさない）。読み直せば、先の行では接頭辞のデータを消さずに行だけを解放する。後の行の判定では先の行が解放済みに見えるので、後の行で接頭辞のデータを消す。

`reclaim` は先頭で設定を確かめる。設定の誤りを 1 件ごとの `kept` に散らさず、操作全体を `precondition` で止めるためである（設計書の「設定」の節: 止まる操作に回収を含む）。

- `assign`
  - 事後条件: 共用のモードでは、返す行と割り当て表の行の両方が `store_prefix` を持つ。値は、行にあればその値、無ければ行の `environment` から `testenv_decide.store_prefix` で作った値
  - 副作用: 割り当て表の書き込み（今のポートの書き込みと同じ 1 回）
- `_drop_data`
  - 事前条件: 環境のコンテナの破棄が通ったか、コンテナが無いと確かめた
  - 副作用: 割り当て表の読み取り（1 回）と、`testenv_store.drop_prefix`（`docker ps` と `sh -c <drop_command>`）
- `down`
  - 事後条件: 戻ったとき、消す条件なら接頭辞の DB とキーが消え、行は解放されている。`TestenvError` を投げたとき、行は未解放のまま残る
- `_reclaim_one`
  - 事後条件: `result` が `reclaimed`・`released` のとき、消す条件なら接頭辞の DB とキーが消えている。`kept` のとき行は未解放のまま残る

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `shared_store` | 設定の誤り | `StoreError` | `testenv_store.parse` | `TestenvError` へ包み直して返す | `stopped`（`precondition`） | 設定を直して打ち直す |
| `assign` | 設定の誤り | 同上 | 先頭の `shared_store` | スロットを取る前に `TestenvError` を返す | `stopped`（`precondition`） | 行を作らないので後始末は無い |
| `_check_store` | 止まっている・I1 に反する | `StoreError` | `testenv_store.ensure_running` | `TestenvError` へ包み直して返す | `stopped`（`precondition`）。文は `ensure_running` のもの | `store-up` か、worktree のプロジェクトのサービスを止めてから打ち直す |
| `up` | 同上 | 同上 | `_check_store` | compose を打たずに返す | 同上 | 割り当ての行は残る（今の `up` の失敗と同じ） |
| `run_test` | 同上 | 同上 | `_check_store` | テストのコマンドを起動せずに返す | 同上（受け入れ条件 7） | 同上 |
| `_drop_data` | 消せない | 止まっている・`drop_command` の失敗 | `testenv_store.drop_prefix` | `TestenvError` へ包み直して返す | 呼び出し元に従う | 呼び出し元に従う |
| `down` | 消せない | 同上 | `_drop_data` | 解放せずに `TestenvError` を返す（I5） | `stopped`（`precondition`）。文の頭に「データの接頭辞を消せない。スロットは解放していない」 | コンテナの破棄は済んでいる。`down` を打ち直すと、compose の `down` は冪等で、消す処理だけがやり直される |
| `_reclaim_one` | 消せない | 同上 | `_drop_data` | `kept` を返し、行を残す（I5） | `items[].reason` にプロジェクト・接頭辞・終了コード。全体の終了コードは 0 | 次の回収では、コンテナが無いので NONE の経路で消す処理だけをやり直す |
| `reclaim` | 設定の誤り | `StoreError` | 先頭の `shared_store` | 1 件も回収せずに `TestenvError` を返す | `ndf worktree testenv reclaim` では `stopped`（`precondition`）。`ndf worktree merged` では、`after_merge` が受けて回収の結果を `kept` にする（下の「merged」） | 設定を直して打ち直す |

worktree を外す処理（`testenv_sweep.close_for_removal`）は、今のまま `TestenvError` を受けて理由を返す。そのため、`down` が失敗すると worktree が残る（決定 4）。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_prefix_to_drop` | 行に `store_prefix` が無い | `None`（決定 10: 接頭辞を渡していない行は消さない） |
| `_prefix_to_drop` | 行に `store_prefix` があり、`worktree` の違う未解放の行が同じ `store_prefix` を持つ | `None`（I3） |
| `_prefix_to_drop` | 行に `store_prefix` があり、同じ値の未解放の別の行が無い | 行の `store_prefix` |
| `_drop_data` | `shared_store` が `None` | 何もしない（受け入れ条件 8） |
| `_drop_data` | 共用のモードで `_prefix_to_drop` が `None` | 何もしない |
| `_drop_data` | 共用のモードで `_prefix_to_drop` が値を返す | `testenv_store.drop_prefix` |
| `down` | 破棄が通った・`_discarding` が偽 | 解放する（接頭辞は消さない。決定 7） |
| `down` | 破棄が通った・`_discarding` が真 | `_drop_data` の後に解放する |
| `_reclaim_one` | FOREIGN（別の位置から起動されたコンテナがある） | 今のまま `kept`（接頭辞も消さない） |
| `_reclaim_one` | OWN で破棄が失敗 | 今のまま `kept` |
| `_reclaim_one` | OWN で破棄が通った、または NONE | `_discarding(t, False)` が真なら `_drop_data`、その後に解放する |

I3 の「別の行」を `worktree` の違いで判定するのは、同じ `worktree` の未解放の行は `acquire` が 1 つしか作らないためである（設計書の I3 の段落）。行の `id` で判定すると、`id` を持たない古い行で判定を誤る。

- 計算量の注意: `_drop_data` は呼ばれるたびに割り当て表のファイルを 1 回読み、`_prefix_to_drop` は全行を 1 回なめる。行の数はスロットの数（64）と解放済みの行で、回収 1 回あたり、ファイルの読み取りは消す対象の行の数だけ、行の比較は行の数の 2 乗になる。数百行の規模では問題にならない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 行の `store_prefix` | 割り当て表の項目（文字列） | 割り当て表（形は `registry.schema.json`） | 無し（共用のモードで `assign` が書く） |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 2 つのプロセスの `assign`（同じ worktree） | 割り当て表の行 | 今の割り当て表のファイルのロック（`Allocations.editing`）の中で `store_prefix` を書く | 同じ環境名から同じ値を作るので、どちらが書いても同じ値になる |
| 2 つのプロセスの回収、または回収と `down` | 共用のストアの同じ接頭辞のデータ | 取らない | `drop_command` は消す対象が無くても 0 で終わるように書くことを手順書で求める（MySQL の `DROP DATABASE IF EXISTS`、Valkey の `UNLINK` は無いキーで失敗しない）。2 回打たれても結果は同じになる |
| 回収（`_prefix_to_drop` を判定してから `drop_command` を打つまで）と、同じブランチの worktree の作り直しの `assign` | 同じ接頭辞のデータ | 取らない | 判定の後に作り直した worktree がテストを始めると、そのデータが消えうる。次の `test` が DB を作り直すので、失うのはその回のテストのデータだけである |

`drop_command` を打つ間は割り当て表のロックを握らない。`drop_command` は利用先のコマンドで時間の上限が無く、握ると、その間すべての worktree の `assign` が待たされるためである。3 行目の競合は、上の理由でロックを握らない代わりに受け入れる。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_reclaim_one` | 消せなかった行の `reason`（プロジェクト・接頭辞・終了コード） | 結果 JSON の `items[]` | `drop_command` の文字列と出力 |
| `down` | 消せなかったときの文 | 結果 JSON の `summary` | 同上 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `shared_store` | `Target.at` | `testenv.py` を読んだ | 使えない。`at` は値を返すだけで検査しない。セクションの値は `t.section` をそのまま `parse` へ渡す |
| `_check_store` | `reach`（サービスのコンテナが worktree を見ているか） | `testenv.py` を読んだ | 使えない。確かめる対象が違う（`reach` は worktree のコンテナの中身、こちらは共用のストアの生死） |
| `_discarding` | `testenv_decide.discards_volumes` | `testenv_decide.py` を読んだ | 使う。`_discarding` は `volumes or discards_volumes(t.at("discard_volumes"))` で、`_down_args` の今の式をそのまま移す |
| `_prefix_to_drop` | `placement.owner_of`（同じ環境名の別の行の worktree を見て持ち主を決める） | `ndf/testing/testenv.py` を読んだ | 使えない。コンテナの作業ディレクトリを比べる関数で、接頭辞の比べ方を持たない。未解放の判定は `allocations.active` を使う |
| `_drop_data` | `testenv_store.drop_prefix` | — | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `shared_store` | 設定があれば `Store`、無ければ `None` | — | 設定の誤りで `TestenvError` |
| `assign` | 共用のモードで行に `store_prefix` が入り、2 回目も同じ値（受け入れ条件 3）。2 つの worktree で違う値（受け入れ条件 2） | 設定の前に取った未解放の行に、次の `assign` で書き足される（決定 10）。`shared_store` が無ければ行に `store_prefix` が無く、今の出力と同じ（受け入れ条件 8） | 設定の誤りで、行を作らずに `TestenvError` |
| `compose_values` | 行に `store_prefix` があれば `NDF_STORE_PREFIX` が入る | 行に無ければ入らない（作り直さない） | — |
| `up` | 共用のストアが動いていれば今と同じ compose を打つ | — | 止まっていれば compose を打たずに `TestenvError`。worktree のプロジェクトで `mysql` が動いていれば止まり、文に `mysql` が載る（I1） |
| `test_values` | `prefix_env` で接頭辞が渡る | 共用のモードでなければ今と同じ値 | — |
| `run_test` | 3 つの worktree が `test` を打つ間、docker へ渡る共用のストアのプロジェクト名を含む引数は `ps` だけ（受け入れ条件 1・I4） | — | 止まっていればテストのコマンドを起動せずに `TestenvError`（受け入れ条件 7） |
| `_discarding` | `--volumes` で真 | `discard_volumes` が無し・`true` で真、`false` で偽 | — |
| `_prefix_to_drop` | 行の値を返す | 行に `store_prefix` が無ければ `None` | 同じ値の未解放の別の行があれば `None`（I3） |
| `_drop_data` | 共用のモードで `drop_command` が 1 回打たれる | 共用のモードでなければ何も打たない。呼ぶ前に割り当て表で解放した同じ接頭辞の行は、未解放と数えない | `drop_command` が 1 で `TestenvError` |
| `down` | worktree を外すと、その worktree の接頭辞でだけ `drop_command` が 1 回打たれる（受け入れ条件 4） | `discard_volumes: false` では打たれない（決定 7）。`--volumes` でも docker へ渡る引数に共用のストアのプロジェクト名が現れない（受け入れ条件 6・I4） | `drop_command` が 1 で `TestenvError`、行は未解放のまま（I5） |
| `_reclaim_one` | 消えた worktree の接頭辞でだけ `drop_command` が打たれる（受け入れ条件 5） | NONE（コンテナが無い）でも compose を打たずに `drop_command` が打たれてから解放される。`store_prefix` の無い行では打たれない（決定 10） | `drop_command` が 1 で `kept`、`reason` にプロジェクトと終了コード（I5） |
| `reclaim` | 共用のモードでなければ今と同じ（受け入れ条件 8） | worktree の消えた未解放の 2 行が同じ接頭辞を持つと、1 回の回収で 2 行とも解放され、`drop_command` がその接頭辞で 1 回だけ打たれる（受け入れ条件 5・I3） | 設定の誤りで、1 件も回収せずに `TestenvError` |

## cli_env（変更）

満たす決定: 決定 1、受け入れ条件 7

分け方の理由: `store-up` は割り当てを取らないので、`testenv` を通さずに `testenv_store.start_store` を直接呼ぶ。今のアクションと同じく 1 つのアクションに 1 つのハンドラ（`TESTENV_HANDLERS`）を置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_te_store_up` | `cli_env.py` | 新設 | `_te_store_up(tool: str, t: testenv.Target, args: argparse.Namespace) -> dict[str, Any]` | 共用のストアを起動し、結果 JSON を返す。設定が無ければ `ok` と「適用外」 |
| `_te_env` | `cli_env.py` | 変更 | 変えない | これまでの項目に加え、行に `store_prefix` があれば `items` と `metrics` に載せる |
| `run_testenv` | `cli_env.py` | 変更 | 変えない | これまでの `TestenvError` に加え、`testenv_store.StoreError` も `precondition` にする |

- `_te_store_up`
  - 副作用: `testenv_store.start_store`（`docker compose up`）
  - 結果 JSON: `ok`。`summary` は「共用のストアを起動した: <project>（<services>）」、`metrics` は `{"project": …, "services": […]}`

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_te_store_up` | 設定の誤り・起動の失敗 | `TestenvError`・`StoreError` | `testenv.shared_store`・`testenv_store.start_store` | `run_testenv` へ返す | `stopped`（`precondition`） | 原因を直して打ち直す |
| `run_testenv` | `StoreError` | `store-up` の失敗 | `except` | `result.stopped(tool, "precondition", str(exc))` | 同上 | 同上 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_te_store_up` | `ok` と、`summary`・`metrics` にプロジェクトとサービス | `shared_store` が無ければ `ok` と「適用外」 | 起動が終了コード 1 で `stopped`（`precondition`） |
| `_te_env` | 共用のモードで `store_prefix` が載る | 共用のモードでなければ今と同じ項目（受け入れ条件 8） | — |

## merged（変更）

満たす決定: 無し（`testenv.reclaim` が `TestenvError` を投げるようになることへの追従）

分け方の理由: `after_merge` が回収を呼ぶのは、worktree とブランチを片付けた後である。そこで設定の誤りを `cli._run` まで流すと、Python のトレースバックで落ち、片付けの記録と結果 JSON が返らない。回収だけが行われなかったことを、記録の 1 件として返す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `after_merge` | `merged.py` | 変更 | 変えない | これまでの片付けに加え、`testenv.reclaim` の `TestenvError` を受け、回収しなかったことを記録の 1 件にする |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `after_merge` | 回収が設定の誤りで止まる | `testenv.reclaim` の `TestenvError` | `except testenv.TestenvError` | `rec.add("testenv", "reclaim", outcomes.KEPT, <例外の文>, swept=True)` を足し、片付けの記録を返す | 結果 JSON の `items[]` に、`swept` が `true` で `result` が `kept` の 1 件。ほかの回収の結果と同じく `swept` を付けるので、手順書の読み方で回収の結果として読める（下の段落）。`reason` は設定の誤りの文（`shared_store` の項目と期待する形）。全体の終了コードは今と同じ | worktree とブランチの片付けは済んでいる。設定を直した後、次の `merged` か `ndf worktree testenv reclaim` で回収する |

`/ndf:merged` の結果を読む AI と利用者は、手順書（`merged/SKILL.md` と `test-execution.md` の「クリーンアップ」）に沿って、`swept` が `true` の行を回収の結果として読む。そこで、この設計では、この行に `swept` を付け、手順書の結果の一覧に、回収しなかった理由として次の 2 つを足す（設計書の構成要素の表の「手順書」の行）。

- 設定の誤りで回収しなかった（この節の行）
- 接頭辞のデータを消せなかった（`_reclaim_one` の `kept`。I5）

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `after_merge` | — | — | `testenv.reclaim` が `TestenvError` を投げても、片付けの記録が返り、`kind` が `testenv`・`swept` が `true`・`result` が `kept` の 1 件が載る |

## ndf_settings（変更）

満たす決定: 決定 8

分け方の理由: 除く処理を `_local_overrides` の中に書くと、項目ごとの型の判定と、入れ子の項目の除外が 1 つのループに混ざる。`testenv` の値だけを受けて除く関数に分け、`_local_overrides` は `testenv` のときにそれを呼ぶ。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_strip_local_testenv` | `ndf_settings.py` | 新設 | `_strip_local_testenv(section: dict[str, Any]) -> tuple[dict[str, Any], list[str]]` | 個人設定の `testenv` から `LOCAL_TESTENV_EXCLUDED` の項目を除いた値と、除いた項目の名前（`testenv.expose` のように、セクション名を前に付けた形）を返す |
| `_local_overrides` | `ndf_settings.py` | 変更 | 変えない | `testenv` は `_strip_local_testenv` を通してから重ね、除いて空になれば重ねない。除いた項目は `local_ignored` に載せる |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_strip_local_testenv` | 無し（除くだけで失敗しない） | — | — | — | 除いた項目は、今の反映しなかった項目と同じく `local_ignored` に載る | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `LOCAL_TESTENV_EXCLUDED` | 定数 | `ndf_settings.py` | `("expose", "shared_store")` |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_strip_local_testenv` | `shared_store` と `expose` が除かれ、ほかの項目は残る | 2 つだけを持つ `testenv` は空になる | — |
| `_local_overrides` | 個人設定の `testenv.shared_store`・`testenv.expose` が重ねた後の設定に現れず、`local_ignored` に載る（決定 8） | 除いて空になった `testenv` は重ねない。共有設定の `shared_store` はそのまま残る | — |

## 設定と割り当て表のスキーマ（変更）

満たす決定: 決定 1・2・3、不変条件 I6

分け方の理由: スキーマは文書の生成と `ndf check` が読む形の定めで、実行時の検査は `testenv_store.parse` が持つ。I6（`<リポジトリ>-wt-` で始まらない）はリポジトリ名に依存するので、スキーマでは表せず `parse` だけが判定する。

| ファイル | 足す項目 | 形 |
| --- | --- | --- |
| `worktree.schema.json` | `testenv.shared_store` | オブジェクト。必須は `project`・`compose_files`・`services`・`prefix_env`・`drop_command`。`project` は `^[a-z0-9][a-z0-9_-]*$`、`compose_files` と `services` は `minItems: 1` の文字列の配列、`prefix_env` は `^[A-Za-z_][A-Za-z0-9_]*$`、`drop_command` は `minLength: 1`。`additionalProperties` は同じセクションの `expose` に揃えて `true`。`description` に個人設定から重ねないことを書く |
| `registry.schema.json` | 行の `store_prefix` | 文字列。`^wt[0-9a-f]{12}$` |

### 単体テストの観点

| 対象 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 2 つのスキーマ | 今の `ndf check` のスキーマの検査が通る | — | — |

## 設計の結果との突き合わせ

モジュールマップの表のパスは、設計書の「設計の結果」の触るファイルに含まれる。設計の結果のうち、次の 5 本は表に無い。

- 関数を持たない手順書 3 本: `test-execution.md`・`ndf-settings.md`・`merged/SKILL.md`
- 生成する契約の文書 2 本: `plugins/ndf/docs/contracts/ndf-settings.md`・`commands.md`

設計書の構成要素の表の 10 行は、どれもこの文書の小見出しかモジュールマップの補足に下りている。
