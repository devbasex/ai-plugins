# プランの CI の待ち: 待っているコミットからテストのチェックの名前を決める処理の詳細設計（#4605）

元の設計書: [issue-4605-design.md](./issue-4605-design.md)

この詳細設計は、#5041 の詳細設計を前提に書く。前提にするのは、その `HeadReader` と `--required-key` の経路である（[issue-5041-design-detail.md](./issue-5041-design-detail.md)）。

## モジュールマップ

```text
.ndf/project.json                        ai-plugins のテストの suite の ci_jobs
plugins/ndf/
├── src/ndf/
│   ├── ci_cli.py                        HeadReader がテストのチェックを決める
│   ├── ci_setup.py                      _job_checks を共有の関数へ寄せる
│   ├── adapters/
│   │   ├── ci.py                        ワークフローのジョブのチェックの名前と、テストのチェックの判定
│   │   └── github.py                    1 つのコミットの複数のファイルを 1 回の要求で読む
│   └── testing/declared.py              設定の本文から suite の ci_jobs を読む
└── tests/
    ├── adapters/test_ci_cli_watch_tests.py *
    └── testing/test_declared_test_checks.py *
```

依存の向き: `ci_cli` → `adapters/ci`・`adapters/github`・`testing/declared`。`adapters/ci` → `testing/declared`（今もある向き）。`ci_setup` → `adapters/ci`。`testing/declared` は標準ライブラリと `identity`・`testing/weight` だけを使う。循環は無い。

分け方の理由（設計書の「解き方の全体像」の最後の箇条からの変更を含む）:

- 設計書は「名前を決める処理は `testing/declared.py` の 1 つの関数に置く」とした。しかし、判定は必須のチェックの名前の規則に依る。規則は、`adapters/ci.py` の `required_key`・`fulfils`・`bare_name` と、分割の番号の形 `_SHARD` である
  - `declared.py` は、モジュールの説明で「標準ライブラリと `ndf.identity`・`ndf.testing.weight` だけで書く（hook の guard も読む）」と決めてある。そのため、`adapters/ci.py` を import できない。`adapters/ci.py` が `declared.py` を import しているので、循環にもなる
  - 規則を `declared.py` へコピーすると、同じ規則が 2 か所に分かれる（設計書の決定 2 の根拠の Value 11 に反する）
- そこで、判定の関数 `test_checks` は名前の規則と同じ `adapters/ci.py` に置く。`adapters/ci.py` には `runner_of` があり、`ci_jobs` を読む前例もある。`runner_of` は、ワークフローのファイルから suite の `runner` を決める。`declared.py` には、`ci_jobs_of` だけを置く。設定の本文から suite の `ci_jobs` を、「テストの suite」と「テストでない suite」に分けて読む部分である。設定を読む規則（`kind` の既定は `test`）を、今の `load_suites` と同じ所に保つためである
- ワークフローの YAML からジョブのチェックの名前を読む処理は、`ci_setup._job_checks` が既にある（ジョブの `name`、無ければジョブ ID の集合）。ジョブ ID ごとの名前が必要なので、`adapters/ci.py` に `workflow_checks`（ジョブ ID → 名前）を作る。`_job_checks` は、その値の集合を返す形に寄せる。YAML を読む処理を 2 つにしない
- 1 つのコミットの複数のファイルを読む処理は、`GitHub.files_in` として adapter に置く。今の `GitHub.files_at`（複数のコミットの 1 つのファイル）と対になる関数である（設計書の決定 2 の「読み方と回数」）

設計書の「設計の結果」は、`adapters/ci.py`・`adapters/github.py`・`ci_setup.py` も触るファイルに挙げている。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/testing/declared.py` | 変更 | 設定の本文から suite の `ci_jobs` を、テストとテストでないものに分けて読む | `testing/weight` | `JobRef`（新設）、`CiJobs`（新設） | `ci_jobs_of`（新設） |
| `plugins/ndf/src/ndf/adapters/ci.py` | 変更 | ジョブのチェックの名前を読み、必須のチェックと突き合わせてテストのチェックを決める。設定から決めた名前は分割の番号を保って分類する | `testing/declared` | モジュール | `workflow_checks`（新設）、`test_checks`（新設）、`_job_pattern`（新設）、`read`・`split_failed`・`Classifier`・`is_test_check`（変更。`named`） |
| `plugins/ndf/src/ndf/adapters/github.py` | 変更 | 1 つのコミットの複数のファイルを 1 回の GraphQL の要求で読む | `github_pulls` | `GitHub` | `files_in`（新設） |
| `plugins/ndf/src/ndf/ci_cli.py` | 変更 | `--required-key` の経路で、落ちた必須のチェックがあるときだけテストのチェックを決める | `adapters/ci`・`adapters/github`・`testing/declared` | `HeadReader` | `HeadReader.__call__`（変更）、`HeadReader._tests_for`（新設）、`_watch`（変更）、`_report`（変更） |
| `plugins/ndf/src/ndf/ci_setup.py` | 変更 | `_job_checks` を `workflow_checks` の値の集合にする | `adapters/ci` | モジュール | `_job_checks`（変更） |
| `.ndf/project.json` | 変更 | `pytest-ndf` と `pytest` の `ci_jobs` をジョブ ID で指す | — | 設定 | — |

## 設定から suite の `ci_jobs` を読む（`declared.ci_jobs_of`）

満たす決定: 決定 1、受け入れ条件 4・5

分け方の理由: 上のモジュールマップの理由のとおり。`load_suites` は作業場所のファイルを読む。この経路は GitHub から読んだ本文を受けるので、本文を受ける関数を足す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `JobRef` | `plugins/ndf/src/ndf/testing/declared.py` | 新設 | `NamedTuple(file: str, job: Optional[str])` | `ci_jobs` の 1 項目（`<ファイル>` か `<ファイル>#<ジョブ ID>`） |
| `CiJobs` | 同上 | 新設 | `NamedTuple(tests: tuple[JobRef, ...], others: tuple[JobRef, ...])` | テストの suite とテストでない suite の `ci_jobs` を持つ。プロパティ `files` は、`tests` と `others` のどちらかが指すファイルを重なりなく並べて返す（項目ではなく、2 つの項目から求める） |
| `ci_jobs_of` | 同上 | 新設 | `(project: object) -> CiJobs` | 設定の値の `test.suites` の `ci_jobs` を、`weight.is_test_suite` でテストとテストでないものに分けて読む |

- `ci_jobs_of`
  - 事後条件: 形の違う値は読み飛ばし、例外を上げない。形の違う値は、`test.suites` が並びでない、suite が辞書でない、`ci_jobs` が文字列の並びでない、空の文字列である

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `ci_jobs_of` | 設定の形が違う | 設定の誤り | 関数の中 | 既定値で続ける（その項目を読み飛ばす） | 出力なし。テストのチェックが決まらなければ、今と同じ `check_failed` の側になる | 後始末なし |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `ci_jobs_of` | `kind` の無い suite と `kind: test` をテスト、`kind: lint` をテストでない側へ分け、`#` の前後を `file`・`job` に分ける | suite が無い設定で両方が空（受け入れ条件 4） | `ci_jobs` が文字列でない・suite が辞書でないものを読み飛ばす |

## ジョブのチェックの名前とテストのチェックの判定（`adapters/ci`）

満たす決定: 決定 1、受け入れ条件 1・4・5

分け方の理由: 判定 `test_checks` は GitHub を呼ばない関数にし、設定とワークフローの本文をテストで直接与えられるようにする。式（`${{ … }}`）を含むジョブの名前を突き合わせる規則は、`_job_pattern` 1 つに置く。「必須のチェックに当たるか」と「1 つの名前にまとまるか」の両方が、それを使う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `workflow_checks` | `plugins/ndf/src/ndf/adapters/ci.py` | 新設 | `(text: Optional[str]) -> Optional[dict[str, str]]` | ワークフローの本文から、ジョブ ID → チェックの名前（`name`、無ければジョブ ID）を読む。読めない・`jobs` が無ければ None |
| `_job_pattern` | 同上 | 新設 | `(name: str) -> tuple[str, re.Pattern[str]]` | ジョブの名前から、まとまりの数え方に使う名前（末尾の分割の番号の形を外した名前）と、`${{ … }}` を任意の文字列とした照合の形を作る |
| `test_checks` | 同上 | 新設 | `(jobs: CiJobs, workflows: Mapping[str, Optional[dict[str, str]]], required: Sequence[str]) -> list[str]` | 設計書の決定 1 の規則で、`required` のうちテストを走らせるチェックの名前を返す |
| `ci_setup._job_checks` | `plugins/ndf/src/ndf/ci_setup.py` | 変更 | 変えない | `workflow_checks` の値の集合を返す（振る舞いは変えない） |

`_job_pattern` の規則:

- 末尾の分割の番号の形は `(<a>/<b>)` とする。`<a>`・`<b>` は、それぞれ数か `${{ … }}` の式である（設計書の「式を数に置き換えると末尾が分割の番号 `(k/n)` になる名前」）。`pytest (${{ matrix.shard }}/6)` のまとまりの名前は `pytest` である
- それ以外の式を含む名前（`test (${{ matrix.os }})`）は、式を含んだままの名前を 1 つのまとまりの名前として数える
- 照合の形は、名前の式でない部分を文字どおりにし、式の部分を 1 文字以上の任意の文字列にした正規表現である

`test_checks` の手順:

1. テスト以外の suite の `ci_jobs` が指すジョブを、すべてのファイルから別に集める（以下「テスト以外のジョブ」）。`job` があればそのジョブ、ファイルだけならそのファイルのすべてのジョブである。テストの候補に入るかどうかに関係なく集める
2. テストの suite の `ci_jobs` が指すジョブを集める（以下「テストの候補」）。`job` があればそのジョブ、ファイルだけならそのファイルのすべてのジョブである。テストの候補から、テスト以外のジョブと同じジョブ（同じファイルの同じジョブ ID）を除く。テストの側が `<ファイル>#<ジョブ ID>` で明示していても除く
3. ファイルだけの指定から集めたジョブは、そのファイルの残りのジョブのまとまりの名前が 1 つのときだけ使う。2 つ以上なら、そのファイルからは集めない（分類の保留）
4. `required` の名前ごとに、テストの候補のどれかに当たるかを調べる。当たれば、テストのチェックに入れる。調べるのは、その名前の検証のキー（`required_key`）である。キーを比べる相手は、候補のジョブごとに次の 2 つである。どちらの照合の形も `_job_pattern` が作る
   - ジョブの名前の照合の形: ジョブの名前を `_job_pattern` に渡して得る照合の形である。キーが分割を名指ししているかによらず比べる
   - まとまりの名前の照合の形: `_job_pattern` が返したまとまりの名前を、もう一度 `_job_pattern` に渡して得る照合の形である。キーが分割を名指ししていないときだけ比べる
   - 例: `Tests / pytest` のキーは前置きを外した `pytest` で、まとまりの名前 `pytest` の照合の形に当たる。`pytest (1/6)` のキーは名指しのまま `pytest (1/6)` で、ジョブの名前 `pytest (${{ matrix.shard }}/6)` の照合の形に当たる
   - ただし、同じ名前が、1 で集めたテスト以外のジョブの照合の形にも同じ手順で当たれば、その名前はテストとして分類しない（保留）。別のワークフローにある同じ名前の lint のジョブも、ここで当たる
5. `workflows` の値が None のファイル（無い・読めない）は、ジョブが無いものとして飛ばす

除く側を優先する理由: 共用のジョブの落ちは、テストの落ちか静的解析の落ちかを結果から決められない。テストの側を優先すると、静的解析の落ちを `test_failed` に分け、プランが静的解析の修正の経路から外れる。除けば、今と同じ `check_failed` の側になる（基本設計の「テストでない suite の `ci_jobs` が指すジョブに当たる必須のチェックは除く」）。

テスト以外のジョブとの照合を足す理由: 2 の除外はジョブの識別子（ファイルとジョブ ID）で行うが、4 の照合はチェックの名前で行う。`required_key` はワークフローの名前の前置きを外すので、別のワークフローのテストのジョブと静的解析のジョブが同じ表示名（たとえばどちらも `check`）を持つと、必須のチェック `check` はどちらのジョブにも当たる。テストの側にだけ当てると、静的解析の落ちを `test_failed` に分け、ユニットがテストの修正へ進む。両方に当たる名前は、どちらのジョブの落ちかを名前から決められないので、ほかの保留と同じく今の `check_failed` の側に倒す。

返す名前は、`required` の名前そのままである。分割を名指しした必須のチェック（`pytest (1/6)`）は分割の番号を保つ。

- `workflow_checks`
  - 事後条件: `YAML(typ="safe")` で読み、任意のオブジェクトを作らない（設計書の外部の調査 LIB1）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `workflow_checks` | YAML として読めない・`jobs` が辞書でない | ワークフローの誤り | `YAMLError`・形の確かめ | 既定値で続ける（None） | 出力なし。`test_checks` がそのファイルを飛ばす | 後始末なし。何度読んでも同じ結果（設計書の決定 2 の表） |
| `test_checks` | テストのチェックが 1 つも決まらない | suite が無い・一致しない・保留 | 関数の中 | 既定値で続ける（空の並び） | 今と同じく、落ちは `check_failed` | 後始末なし |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `test_checks` | テストの suite が `<ファイル>#<ジョブ ID>` を指し、テストでない suite はそのジョブを指さない | そのジョブを候補にする |
| `test_checks` | テストの suite とテストでない suite が、どちらも同じ `<ファイル>#<ジョブ ID>` を指す | そのジョブを候補から除く（テストでない側を優先） |
| `test_checks` | テストの suite が `<ファイル>#<ジョブ ID>` を指し、テストでない suite がそのファイルだけを指す | そのジョブを候補から除く |
| `test_checks` | テストの suite がファイルだけを指し、テストでない suite が同じファイルのジョブを指す | そのジョブを候補から除く |
| `test_checks` | 同上で、テストでない suite もファイルだけを指す | そのファイルのどのジョブも候補にしない |
| `test_checks` | ファイルだけの指定で、残りのジョブのまとまりの名前が 1 つ | 残りのジョブを候補にする |
| `test_checks` | ファイルだけの指定で、まとまりの名前が 2 つ以上 | そのファイルを保留（候補にしない） |
| `test_checks` | テストの候補の照合の形に当たり、テスト以外のジョブのどの照合の形にも当たらない必須のチェック | テストのチェックに入れる |
| `test_checks` | テストの候補にも、テスト以外のジョブ（テストでない suite が指すすべてのジョブ。テストの候補と別のファイルのものを含む）にも当たる必須のチェック | 保留（テストのチェックに入れない） |

- 繰り返しの終わる条件: ファイル・ジョブ・必須のチェックの有限の並びを 1 回ずつ回す
- 計算量の注意: 必須のチェックの数 × 候補のジョブの数の照合（どちらも数十件まで）

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `workflow_checks` | `ci_setup._job_checks`、`core/merge_method` のワークフローの読み取り、`checks/model._load_yaml` | `grep -rn "YAML(typ" plugins/ndf/src/ndf` | `_job_checks` と同じ規則で、ジョブ ID ごとの値を返す形にし、`_job_checks` をこちらへ寄せる。ほかの 2 つはワークフローの別の項目を読むので使えない |
| `_job_pattern` | `adapters/ci._SHARD`・`bare_name`・`required_key` | `grep -n "_SHARD\|def bare_name\|def required_key" plugins/ndf/src/ndf/adapters/ci.py` | 必須のチェックの側は `required_key` を使う。ジョブの名前の側は式を含むので `_SHARD`（数だけ）では外せず、式も分割の番号に数える形を足す |
| `test_checks` | `adapters/ci.runner_of`（`ci_jobs` からワークフローの suite を選ぶ） | `grep -n "def runner_of" plugins/ndf/src/ndf/adapters/ci.py` | `ci_jobs` の `#` の扱いを合わせる。ファイルから suite を選ぶ向きで、ジョブから必須のチェックを選ぶ判定には使えない |

### 単体テストの観点

設計書のテスト設計の「決定 1」の行と受け入れ条件 4・5 の行を、`test_checks` の入力で確かめる。入力は `CiJobs`・ワークフローの読んだ値・必須のチェックの並びである。テストのファイルは `plugins/ndf/tests/testing/test_declared_test_checks.py` である。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `workflow_checks` | `name` のあるジョブはその名前、無いジョブはジョブ ID | `jobs` が空で空の辞書 | 読めない本文・`jobs` の無い本文で None |
| `_job_pattern` | `pytest (${{ matrix.shard }}/6)` のまとまりの名前が `pytest`、照合の形が `pytest (1/6)` に当たる | `test (${{ matrix.os }})` が `test (ubuntu)` に当たり、まとまりの名前は式を含んだまま | 式の無い名前は文字どおりにだけ当たる |
| `test_checks` | ai-plugins の設定（書き換え後）と `pytest.yml` の形で `["pytest"]`（受け入れ条件 1） | ファイルだけの指定で分割と集約のジョブだけなら `pytest`。`Tests / pytest` と `pytest (1/6)` の必須のチェックにも当たる | ファイルだけの指定で、分割と集約のジョブに加えて、チェックの名前が `pytest-scope` の必須でないジョブが同じファイルにあれば保留（設計書のテスト設計の「ファイルだけで別のジョブが同居する」）。lint だけが必須なら保留、テストと lint が同じファイルだけを指せば空（受け入れ条件 5）。テストと lint の suite がどちらも `<ファイル>#<ジョブ ID>` で同じジョブを指せば、そのジョブの必須のチェックを返さない。テストの suite が `#<ジョブ ID>` で指し、lint の suite が同じファイルだけを指しても返さない。別のワークフローのテストのジョブと lint のジョブが同じ名前 `check` を持つとき、必須のチェック `check`・`Tests / check`・`Lint / check` を返さない |
| `ci_setup._job_checks` | 今のテストが通る（振る舞いを変えない） | — | — |

## 1 つのコミットの複数のファイルを読む（`GitHub.files_in`）

満たす決定: 決定 2

分け方の理由: 設計書の決定 2 の「読み方と回数」のとおりにする。パスごとの選択（`github_pulls.files_at_selections([SHA], パス)` の値）を、パスを名前にした 1 つの辞書にまとめる。その辞書を `GitHub.aliased_partial` へ渡す。照会の失敗とファイルの無さを分けて返す形は、今の `files_at` に合わせる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `GitHub.files_in` | `plugins/ndf/src/ndf/adapters/github.py` | 新設 | `(self, sha: str, paths: Sequence[str]) -> dict[str, Optional[str]]` | コミット `sha` の各パスの本文を返す（無いファイルは None）。照会が失敗した選択があれば `GitHubError` を上げる |

- `GitHub.files_in`
  - 事後条件: 返す辞書は `paths` のすべてを（重なりを除いて）キーに持つ。要求の回数はパスの数を `github.graphql-batch` で割って切り上げた数
  - 副作用: GitHub の GraphQL の読み取り

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `GitHub.files_in` | 照会が失敗した選択がある | 上限・通信・5xx | `aliased_partial` の `Unread` | 呼び出し元へ返す（最初の `Unread.error` を上げる） | `ndf ci watch` の `main` の `_github_stopped`（`retry_after` があれば `infra_wait`） | 打ち直せる |

読めた本文があっても失敗を上げる理由: 一部のワークフローだけで分類すると、取得の成否で結果が変わる。同じコミットの同じ落ちが、`test_failed` にも `check_failed` にもなる（設計書の決定 2 の「読めないときの扱い」）。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `GitHub.files_in` | 4 つのパスを 1 回の要求で読む | 無いファイルは None で失敗にしない | 照会の失敗で `GitHubError`（`retry_after` を保つ） |

## CI の待ちがテストのチェックを決める（`HeadReader`）

満たす決定: 決定 2、受け入れ条件 1・2・3

分け方の理由: 決定 2 の「ワークフローを読む時点」のとおりにする。ワークフローを読むのは、読んでいるコミットで落ちた必須のチェックを見つけたときと、`always_tests` が真のとき（下の「`always_tests` を置く理由」）だけである。`HeadReader.__call__` は、まずテストのチェックを空として読む。落ちた必須のチェック（`failed_other`）があるか `always_tests` が真のときだけ、`_tests_for(sha)` で名前を決め、同じチェックの一覧で読み直す。チェックの一覧を GitHub から読み直さない。設定の値は、#5041 の `_required_for` が SHA ごとに覚えたもの（`_project_at`）を使う。設定を 2 度読まない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `HeadReader` | `plugins/ndf/src/ndf/ci_cli.py` | 変更 | 項目 `always_tests: bool = False` と、SHA → テストのチェックを覚える `_tests_at: dict[str, list[str]]`（`init=False`）を足す。設定の値は #5041 の `_project_at` が SHA ごとに覚えたものを使う | テストのチェックの名前を、`required_key` があるときは読んでいるコミットから決める |
| `HeadReader.__call__` | 同上 | 変更 | 変えない | `required_key` があるとき、落ちた必須のチェックがあるか `always_tests` が真なら `_tests_for(sha)` で `self.tests` を決め、同じチェックの一覧で読み直す |
| `HeadReader._tests_for` | 同上 | 新設 | `(self, sha: str) -> list[str]` | 覚えた設定から `ci_jobs_of` を読む。テストの suite の `ci_jobs`（`CiJobs.tests`）が空なら、GitHub を読まずに空の並びを覚えて返す。空でなければ、`CiJobs.files` のファイルを `GitHub.files_in` で読み、`test_checks` で名前を決めて覚える |
| `_watch` | 同上 | 変更 | 変えない | `--required-key` のとき、停止理由を決める分類（`Classifier`。`named` を真にする）と `known_cause` に `reader.tests` を使う。`HeadReader` の読み直しも `read` に `named` を真で渡す。`always_tests` を「`--after-merge` があり `--merge-failed` が空でない」ときに真にする |
| `_report` | 同上 | 変更 | 引数 `tests: Optional[list[str]] = None` を足す（None なら今と同じ `args.test`） | 結果の項目の `test` を、決めたテストのチェックで付ける |
| `read`・`split_failed`・`Classifier`・`is_test_check` | `plugins/ndf/src/ndf/adapters/ci.py` | 変更 | 引数（`Classifier` は項目）`named: bool = False` を足す | 真なら、チェックがテストのチェックかを `fulfils`（必須のチェックの検証のキー `required_key` の規則。分割を名指しした名前はその分割だけに当たる）で決める。偽なら今と同じ `bare_names` で決める |

設定から決める経路で `named` を真にする理由: `test_checks` は、分割を名指しした必須のチェック（`pytest (1/6)`）を分割の番号を保ったまま返す。その名前を今の `read` と `Classifier` に渡すと、`bare_names` が分割の番号を外して `pytest` にまとめる。すると、テストと判定した分割が 1 件だけでも、同じ名前にまとまる別の分割の落ちまで `test_failed` になり、プランが誤った修正の経路へ進む。`--test` で手で渡す名前は、今と同じく分割ジョブの一致で数える（#3153）ので、`named` は偽のままにする。結果 JSON の `test` には、`test_checks` が返した名前をそのまま書く。

- `HeadReader._tests_for`
  - 事前条件: `_required_for(sha)` が同じ SHA の設定を読んで覚えている
  - 事後条件: `self._tests_at[sha]` に返した並びがある。同じ SHA の 2 回目は GitHub を読まない
  - 副作用: GitHub の GraphQL の読み取り（SHA ごとに 1 回。テストの suite の `ci_jobs` が空なら 0 回）
  - テストの suite の `ci_jobs` が空なら照会しない理由: `CiJobs.files` は、テストでない suite が指すファイルも返す。テストの候補が無いのにそれらを読むと、静的解析のワークフローだけを設定したリポジトリで、必須のチェックが落ちた SHA ごとに照会が 1 回増える。その照会が失敗すると、本来の `check_failed` を返せずに止まる。テストの候補が無ければ `test_checks` は必ず空を返すので、読まずに決めても結果は変わらない

`always_tests` を置く理由: `--merge-failed` の名前は、マージの処理から引き継いだ落ちである。読んでいるコミットの一覧に落ちが無くても、テストかどうかを分ける必要がある（`Classifier.from_merge`）。テンプレートは `--after-merge` を使っていない。それでも、手で打つ使い方で分類が変わらないようにする。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `HeadReader._tests_for` | ワークフローの照会が失敗した | 上限・通信 | `GitHub.files_in` の `GitHubError` | 呼び出し元へ返す（覚えない） | `main` の `_github_stopped`（`retry_after` があれば `infra_wait`）。テストのチェックが無いものとみなして `check_failed` を返すことはしない | 打ち直せる |
| `HeadReader._tests_for` | テストのチェックが決まらない | suite が無い・保留など | テストの suite の `ci_jobs` が空か、`test_checks` が空 | 既定値で続ける（空を覚える）。テストの suite の `ci_jobs` が空なら照会しないので、照会の失敗も起きない | 今と同じく `check_failed` | 後始末なし |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `HeadReader.__call__` | `required_key` が None | 今と同じ（`--test` の名前で読む。設定もワークフローも読まない） |
| `HeadReader.__call__` | `required_key` があり、落ちた必須のチェックが無く、`always_tests` が偽 | テストのチェックを空のまま返す（ワークフローを読まない） |
| `HeadReader.__call__` | `required_key` があり、落ちた必須のチェックがあるか `always_tests` が真、SHA が初めて | `_tests_for` で決めて読み直す |
| `HeadReader.__call__` | 同上で、SHA を前に読んだ | 覚えた名前で読み直す（GitHub を読まない） |
| `HeadReader._tests_for` | テストの suite の `ci_jobs` が空（テストでない suite の `ci_jobs` はあってもよい） | ワークフローを読まずに空の並びを覚えて返す |

### 単体テストの観点

設計書のテスト設計の受け入れ条件 1〜4 と「決定 2」の行を確かめる。確かめ方は、GitHub を差し替えて `ndf ci watch --required-key=ci.required_checks` を打つことである。テストのファイルは `plugins/ndf/tests/adapters/test_ci_cli_watch_tests.py` である。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `HeadReader.__call__` | `pytest (1/6)` の落ちで停止理由 `test_failed`、結果の項目の `test` が真（受け入れ条件 1・2）。必須のチェック `pytest (1/6)` と `pytest (2/6)` のうちテストと決めたのが `pytest (1/6)` だけなら、`pytest (2/6)` の落ちは `check_failed` で、結果 JSON の `test` は `pytest (1/6)` | 必須のチェックがすべて通るコミットでワークフローを読まない。同じ SHA の落ちの読み直しで取得が 1 回のまま。HEAD が動くと新しいコミットで決め直す。読んでいるコミットで `unit-tests` に改名されていれば、その落ちを `test_failed` | ワークフローの照会の失敗で `_github_stopped` と同じ停止理由。`lint` の落ちは `check_failed`（受け入れ条件 5） |
| `_watch` | `--required` と `--test` の呼び出しは設定もワークフローも読まない（決定 2 の「手で渡す名前」） | テストの suite の無い設定のコミットで今と同じ結果（受け入れ条件 4）。テストの suite の `ci_jobs` が無く、静的解析の suite がワークフローを 1 件指す設定で、必須のチェックが落ちてもワークフローの照会が 0 回で、停止理由が `check_failed` | — |

受け入れ条件 3（テンプレートの `on_cause` の行き先）は、テンプレートを読むテストで確かめる（設計書のテスト設計の 3 の行）。

## ai-plugins の設定

満たす決定: 決定 1（このリポジトリだけの事情）、受け入れ条件 1

分け方の理由: 設計書の「このリポジトリだけの事情」のとおり。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| テストの suite の `ci_jobs` | `.ndf/project.json` | 変更 | — | `pytest-ndf` を `.github/workflows/pytest.yml#pytest-shard`、`pytest` を `.github/workflows/pytest.yml#pytest` にする |

### 異常系の処理

設定の値の変更なので、関数の失敗は無い。`ci_jobs` のほかの読み手は `#` より前だけを読むので、振る舞いは変わらない。ほかの読み手は `adapters/ci.runner_of`・`domains/project/write.py` で、次のコマンドで確かめた。

```bash
grep -rn "ci_jobs" plugins/ndf/src/ndf
```

### 単体テストの観点

設計書のテスト設計の「1（ai-plugins の設定の書き換え）」の行のとおり、受け入れ条件 1 の入力はこの設定から作る。設定の値そのものをテストで照合しない。
