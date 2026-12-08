# CI の待ち: 待っているコミットの設定から必須のチェックの並びを読む処理の詳細設計（#5041）

元の設計書: [issue-5041-design.md](./issue-5041-design.md)

## モジュールマップ

```text
plugins/ndf/
├── contracts/
│   ├── schemas/io/ci.args.schema.json   生成物（ndf ci の引数のスキーマ）
│   └── templates/
│       ├── params.json                  差し込みの定義
│       ├── parts/steps.json             プランの CI の待ち
│       ├── docs-ci.json                 設計 PR の CI の待ち
│       ├── design.json ほか 6 つ          共有の CI の待ちを使うテンプレート（params の宣言）
│       └── release.json                 デプロイのマージ（--test={{tests}} を消す）
├── src/ndf/
│   ├── ci_cli.py                        ndf ci watch の引数と HeadReader
│   ├── adapters/github.py               1 つのコミットのファイルを、照会の誤りを保って読む
│   ├── domains/docrebuild/cli.py        ドキュメント再構成の CI の待ち
│   └── progress/
│       ├── invoke.py                    差し込み required_key を設定から埋める
│       └── units_invoke.py              ユニットのプランの差し込みを上書きする
└── tests/
    ├── adapters/test_ci_cli_watch_required_key.py *
    └── progress/test_invoke_required_key.py *
```

依存の向き: プラン（テンプレート）→ `ndf ci watch`（子プロセス）。この設計では、`progress/invoke`・`progress/units_invoke`・`domains/docrebuild/cli` は、並びではなくキーの文字列を渡すだけにする。`ci_cli` を import しない。`ci_cli` → `adapters/github`（設定のファイルの読み取り）・`adapters/ci`（読み取り）。循環は無い。

分け方の理由:

- 設定のキーから並びを取り出す処理は、`ci_cli.py` の最上位の関数 `required_of` 1 つにする。プランの側（`invoke.py`）と `ndf ci watch` の側は、同じ規則で読む。規則は、キーを `.` で区切ったパスと、空でない文字列の並びである。プランの側は今の `_strings`・`definition.dig` を使い、`ndf ci watch` の側は `required_of` を使う。両者は「空でない並びか」の同じ判定を持つ。`ci_cli` から `progress` を import すると層の向きが逆になるので、`required_of` の docstring に `invoke._strings` と同じ判定であることを書く
- この設計では、コミットごとの並びを `HeadReader` が読んで覚える。`HeadReader` に置くのは、HEAD が動いたことを知っている所だからである（決定 1）。これまでも `HeadReader` は、`pull` を読み直し、PR の HEAD が `local` に追いつくのを待っている
- `--test={{tests}}` を消すのは `steps.json` と `docs-ci.json` だけでなく、`release.json` も含める。差し込み `tests` を消すと、`release.json` の `ndf ci merge` の `--test={{tests}}` が埋まらずにプランを組めなくなる。`release.json` の `--test` は今も空の並びしか入らないので、消しても振る舞いは変わらない（設計書の「設計の結果」に足した）
- `ndf ci watch` の引数が変わるので、生成物の `contracts/schemas/io/ci.args.schema.json` を作り直す。作り直しは `plugins/ndf/bin/ndf check --write-spec` で行う（手で直さない。設計書の「設計の結果」に足した）

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/ci_cli.py` | 変更 | `--required-key` を受け、待つコミットの設定から並びを読む | `adapters/github`・`adapters/ci` | `HeadReader`、`RequiredUnset`（新設） | `_watch_parser`（変更）、`_watch`（変更）、`_watch_invalid`（新設）、`required_of`（新設）、`HeadReader.__call__`（変更）、`HeadReader._required_for`（新設） |
| `plugins/ndf/src/ndf/adapters/github.py` | 変更 | 1 つのコミットのファイルを読み、照会の失敗では元の誤りを上げる | `adapters/github_pulls` | `GitHub` | `file_at`（新設） |
| `plugins/ndf/src/ndf/progress/invoke.py` | 変更 | 差し込み `required_key` を、作業場所の設定に並びがあるときだけ埋める | `progress/definition` | モジュール | `FILL_SOURCES`（変更）、`PROJECT_KEYS`（変更）、`_project_value`（変更） |
| `plugins/ndf/src/ndf/progress/units_invoke.py` | 変更 | ユニットのプランの `required_key` を `unit_ci` のキーで上書きする | `units_read` | モジュール | `unit_run`（変更） |
| `plugins/ndf/src/ndf/domains/docrebuild/cli.py` | 変更 | ドキュメント再構成の CI の待ちに `--required-key` を渡す | `progress/invoke` | モジュール | `_ci_watch`（変更） |
| `plugins/ndf/contracts/templates/params.json` | 変更 | 差し込み `required`・`tests` を消し、`required_key` を足す | — | 契約 | — |
| `plugins/ndf/contracts/templates/parts/steps.json` | 変更 | `ci` の引数を `--required-key={{required_key}}` にし、`--test={{tests}}` を消す | — | 契約 | — |
| `plugins/ndf/contracts/templates/docs-ci.json` | 変更 | 同上。`params` の `required`・`tests` を `required_key` に替える | — | 契約 | — |
| `plugins/ndf/contracts/templates/` の `design.json`・`impl.json`・`check.json`・`close.json`・`fix.json`・`merge.json`・`plan-to-spec.json` | 変更 | 共有のステップ `ci` を使うので、`params` の `required`・`tests` を `required_key` に替える | — | 契約 | — |
| `plugins/ndf/contracts/templates/release.json` | 変更 | `release-merge` の `--test={{tests}}` を消し、`params` から `tests` を消す | — | 契約 | — |
| `plugins/ndf/contracts/schemas/io/ci.args.schema.json` | 変更 | 生成し直す | — | 生成物 | — |

## `ndf ci watch` の引数

満たす決定: 決定 1、受け入れ条件 1・2・4

分け方の理由: 引数の組み合わせの確かめは `_watch_invalid` 1 つにし、PR を読む前に止める。今の `--base` と `--head` の組の確かめ（`_watch` の先頭）も、この関数へ移す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_watch_parser` | `plugins/ndf/src/ndf/ci_cli.py` | 変更 | 変えない | `--required` を必須でなくし、`--required-key`（設定のキー。例 `ci.required_checks`）を足す。help に、どちらか一方を渡すことと、`--required-key` は `--test` と組めないことを書く |
| `_watch_invalid` | 同上 | 新設 | `(args: argparse.Namespace) -> Optional[dict]` | `--required` と `--required-key` の両方か、どちらも無いとき、`--required-key` と `--test` を一緒に渡したとき、`--base` だけを渡したときに `invalid` の結果を返す |
| `_watch` | 同上 | 変更 | 変えない | 先頭で `_watch_invalid` を通し、`HeadReader` に `required_key` を渡す。`RequiredUnset` を受けたら `precondition` の結果を返す |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_watch_invalid` | 引数の組み合わせが違う | 呼び手の誤り | 引数の確かめ | 止める | `invalid`。説明に組めない引数の名前 | PR を読まない。引数を直して打ち直す |
| `_watch` | 待つコミットの設定にキーの並びが無い | 設定の誤り・マージ先の取り込みで並びが消えた | `HeadReader` が上げる `RequiredUnset` | 止める | `precondition`。説明にキーと読んだコミットの SHA（先頭 12 桁） | 設定を直して打ち直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_watch_invalid` | `--required` だけ、`--required-key` だけ、`--required` と `--test` で None | — | 両方・どちらも無い・`--required-key` と `--test` で `invalid`。PR を読む呼び出しが 0 回 |
| `_watch` | `--required` と `--test` の呼び出しは設定を読まない（`file_at` の呼び出しが 0 回） | — | `RequiredUnset` で `precondition`、説明にキー |

## 待つコミットの設定から並びを読む（`HeadReader`）

満たす決定: 決定 1、受け入れ条件 1・2・3・4

分け方の理由: 決定 1 のとおり、並びは「チェックを読むコミット」の設定から読む。`HeadReader.__call__` がチェックを読む SHA を決めた直後に `_required_for` で並びを決め、同じ SHA の並びは 1 度だけ読む。読んだ並びを `self.required` に入れて今の `read` へ渡すので、`read` と `Reading` は変えない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `HeadReader` | `plugins/ndf/src/ndf/ci_cli.py` | 変更 | 項目 `required_key: Optional[str] = None` と、SHA → 並びを覚える `_required_at: dict[str, list[str]]`、SHA → 読んだ設定の値を覚える `_project_at: dict[str, object]`（どちらも `field(default_factory=dict, init=False)`）を足す。`_project_at` に値を入れるのは `_required_for` である。この設計の中では `_project_at` を読む所は無い。#4605 は、テストを走らせるチェックの名前を、待つコミットの設定とワークフローから決める変更である。#4605 はテストのチェックを決めるときに `_project_at` を読み、同じコミットの設定を 2 度読まない | 並びを、引数の名前か、待つコミットの設定のキーのどちらかから決める |
| `HeadReader.__call__` | 同上 | 変更 | 変えない | 読む SHA（`pinned` か `pull.head_sha`）を決めた後、`required_key` があれば `_required_for(sha)` で `self.required` を決めてから `read` する。追いつきの待ち（`BEHIND`）を返す周は設定を読まない |
| `HeadReader._required_for` | 同上 | 新設 | `(self, sha: str) -> list[str]` | SHA の `.ndf/project.json` を `GitHub.file_at(sha, PROJECT_FILE)` で読み、`required_of` でキーの並びを返す。同じ SHA は覚えた値を返す |
| `GitHub.file_at` | `plugins/ndf/src/ndf/adapters/github.py` | 新設 | `(self, commit: str, path: str) -> Optional[str]` | 1 つのコミットのファイルの本文を読む（無ければ None）。照会が失敗したら、`aliased_partial` が返す `Unread.error`（元の `GitHubError`。`retry_after`・`status`・`unreached` を持つ）をそのまま上げる |
| `required_of` | 同上 | 新設 | `(text: Optional[str], key: str) -> Optional[list[str]]` | 設定の本文のキー（`.` で区切ったパス）の値が空でない文字列の並びならその並び、ほかは None |
| `RequiredUnset` | 同上 | 新設 | `class RequiredUnset(Exception)`（項目 `key: str`・`sha: str`） | 待つコミットの設定にキーの並びが無いことを `_watch` へ知らせる |

- `HeadReader._required_for`
  - 事後条件: 返した並びは空でない。`self._required_at[sha]` に同じ並びがある。`self._project_at[sha]` に、その SHA から読んだ設定の値がある
  - 副作用: GitHub の GraphQL の読み取り（SHA ごとに 1 回）
- `required_of`
  - 事後条件: 本文が無い・JSON として読めない・キーのパスの途中が辞書でない・値が空の並びや文字列でない要素を含む並びなら None

`required_of` を「空でない文字列の並び」に限る理由: プランを組む時点の判定（`invoke._strings`）と同じ条件にする。プランを組む時点で通った並びが、待つ時点で違う規則によって無いと読まれることを避ける（決定 2）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `HeadReader._required_for` | 設定のファイルの照会が失敗した | 通信・上限 | `GitHub.file_at` が上げる元の `GitHubError` | 呼び出し元へ返す（捕まえずに上げる） | `main` の `_github_stopped`。GitHub が回復時刻を返した上限なら、`retry_after` 付きの `infra_wait` | 覚えない。打ち直せる |
| `HeadReader._required_for` | 設定が無い・読めない・キーの並びが無い | そのコミットの設定 | `required_of` が None | 止める（`RequiredUnset` を上げる） | `_watch` が `precondition` | 打ち直しても同じ結果。設定を直す |
| `HeadReader.__call__` | チェックを読めない | 通信・上限 | `check_runs` の `GitHubError` | 今と同じ | 今と同じ | 今と同じ |

照会の失敗を `precondition` にしない理由: 一時的な失敗で並びが無いと読むと、同じコミットの待ちが、取得の成否で `precondition` にも通過にもなるためである。照会の失敗とファイルの無さを分け、前者だけを `GitHubError` にする。

`GitHub.files_at` を使わずに `GitHub.file_at` を足す理由: `files_at` の 2 つ目の戻り値は読めなかったコミットの SHA の集合で、元の `GitHubError` を持たない。そこから新しい例外を組むと `retry_after` が失われ、GitHub が回復時刻付きで利用上限を返しても、`_github_stopped` は打ち直せる `infra_wait` でなく `unknown` を返す。`file_at` は `files_at` と同じ選択（`github_pulls.files_at_selections`）を `aliased_partial` で送り、`Unread.error` をそのまま上げる。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `HeadReader.__call__` | `required_key` が None | 今と同じ（渡された並びで読む） |
| `HeadReader.__call__` | `required_key` があり、PR の HEAD が `local` に追いついていない | 設定を読まずに `BEHIND` の読み取りを返す（今と同じ） |
| `HeadReader.__call__` | `required_key` があり、読む SHA が初めて | 設定を読み、並びを覚えて読む |
| `HeadReader.__call__` | `required_key` があり、読む SHA を前に読んだ | 覚えた並びで読む（設定を読まない） |

- 繰り返しの終わる条件: `Watch` の予算（今と同じ）
- 計算量の注意: 設定の読み取りは、待つ間に現れた SHA の数だけ（通常は 1 回）

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 設定のパス | 定数 | `ci_cli.PROJECT_FILE`（今の `merge_rejudge.PROJECT_FILE`。`ndf ci merge` がマージ先の設定を読むのと同じ値） | `.ndf/project.json` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `HeadReader._required_for`・`GitHub.file_at` | `GitHub.files_at`、`GitHub.aliased_partial`、`GitHub.branch_file` | `grep -n "def files_at\|def aliased_partial\|def branch_file" plugins/ndf/src/ndf/adapters/github.py` | `files_at` の選択の組み方（`files_at_selections`）と `aliased_partial` を使う。`files_at` そのものは、失敗を SHA の集合で返して元の誤りを捨てるので使えない。`branch_file` はブランチの先端を読むので使えない |
| `required_of` | `progress/invoke._strings`・`progress/definition.dig` | `grep -n "def _strings\|def dig" plugins/ndf/src/ndf/progress/*.py` | 判定の条件を合わせる。`ci_cli` から `progress` を import すると層の向きが逆になるので、呼ばずに同じ条件で書く |
| `RequiredUnset` | `ci_cli` の止まりの結果を作る関数（`ci_plan.pr_stopped`） | `grep -n "def pr_stopped" plugins/ndf/src/ndf/ci_plan.py` | 結果は `_watch` が `ci_plan.pr_stopped` で組む。例外は、`Watch.reader` の中から待ちを抜けるためだけに使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `HeadReader` | 読むコミットの設定に X が無ければ、X が現れなくても通る（受け入れ条件 1）。Y が加わっていれば Y を待ち、Y が落ちれば落ちる（受け入れ条件 2） | 待つ間に HEAD が新しいコミットへ動くと、新しいコミットの並びで読む（決定 1 の HEAD が動いたとき）。同じ SHA の読み直しで設定の取得が 1 回のまま | 照会の失敗で `GitHubError`。並びが無いと `RequiredUnset` |
| `GitHub.file_at` | コミットのファイルの本文を返す。無いファイルで None | — | 照会の失敗で、`aliased_partial` が返した元の `GitHubError` を上げる（`retry_after`・`status` が保たれる） |
| `_watch`（照会の上限） | — | — | 設定を初めて読むときに GitHub が回復時刻付きで利用上限を返すと、`ndf ci watch` は `retry_after` 付きの `infra_wait` を返す（`unknown` にならない） |
| `required_of` | `ci.required_checks` と `workflow.unit_required_checks` の並びを返す | 空の並びで None | 本文が None・壊れた JSON・パスの途中が並び・文字列でない要素で None |
| `_watch`（受け入れ条件 3・4） | 一覧のほかのチェックが動いている間に必須のチェックが作られていなければ待つ | — | 一覧が終わっても現れなければ `missing`（`precondition`）で、結果の項目に無いチェックの名前 |

## プランの差し込み `required_key`

満たす決定: 決定 1、決定 2、受け入れ条件 1・2

分け方の理由: 決定 2 のとおり、プランを組む時点では作業場所の設定のキーに並びがあることだけを確かめる。今の出所の表（`FILL_SOURCES`・`PROJECT_KEYS`）と、足りない値の挙げ方（`_missing`）はそのまま使う。そのため、`_project_value` の中で `required_key` だけを「並びがあればキーの文字列、無ければ None」にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `FILL_SOURCES`・`PROJECT_KEYS` | `plugins/ndf/src/ndf/progress/invoke.py` | 変更 | — | `required` の行を `required_key` に替える（パスは `("ci", "required_checks")` のまま） |
| `_project_value` | 同上 | 変更 | 変えない | `required_key` なら、パスの値が空でない文字列の並び（`_strings`）のときだけパスを `.` でつないだ文字列を返し、ほかは None |
| `unit_run` | `plugins/ndf/src/ndf/progress/units_invoke.py` | 変更 | 変えない | `ctx.unit_ci["required"]` が空でなければ、上書き `required_key` に `ctx.unit_ci["key"]` を入れる（今の `required` の上書きを置き換える）。空なら今と同じく CI のステップを外す |
| `_ci_watch` | `plugins/ndf/src/ndf/domains/docrebuild/cli.py` | 変更 | 変えない | `invoke._project_value("required_key", project)` があれば `--required-key=<キー>` を渡す |

`params.json` では、`required`（並び）と `tests`（並び・既定は空）を消し、`required_key`（並びでない値。既定なし。説明は「CI の待ちが待つ必須のチェックの並びを持つ設定のキー（`ndf ci watch --required-key`）」）を足す。`release_required` は `ndf ci merge --required` の並びで、この設計の対象外なので変えない。

各テンプレートの `params` の宣言も、実際の差し込みに合わせる。`core/route._one_template_errors` は、定義の無い名前を `params` に持つテンプレートと、`params` と使う差し込みが食い違うテンプレート（`_param_name_errors`）をエラーにするためである。宣言を直さないと、テンプレートの検査とプランの組み立てが止まる。

| テンプレート | `params` の変更 |
| --- | --- |
| `design.json`・`impl.json`・`check.json`・`close.json`・`fix.json`・`merge.json`・`plan-to-spec.json` | `required`・`tests` を `required_key` に替える（共有のステップ `ci` を使う） |
| `docs-ci.json` | `required`・`tests` を `required_key` に替える |
| `release.json` | `tests` を消す（`release_required` は残す） |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_project_value` | 作業場所の設定にキーの並びが無い | 設定に `ci.required_checks` が無い | `_strings` が None | 呼び出し元へ返す（今の `_missing` が足りない値として `required_key` を挙げる） | 今の「足りない値」の止まりと同じ形で、名前が `required_key` | 設定を直してプランを組み直す |
| `_ci_watch` | 設定にキーの並びが無い | 同上 | `_project_value` が None | ここでは止めない。`--required-key` を渡さずに `ndf ci watch` を打ち、`ndf ci watch` が `invalid` を返す | `ndf ci watch` の結果をそのまま返す | 設定を直して打ち直す |

`_ci_watch` で並びが無いときに止めずに打つ理由: 今も並びが無ければ `--required` を渡さずに打ち、`ndf ci watch` が引数の誤りで止まる。ドキュメント再構成の止まり方を変えない。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_project_value` | `ci.required_checks` があれば `"ci.required_checks"` | 空の並びで None | 文字列でない要素で None。`ndf progress` がプランを組まずに `required_key` を足りない値に挙げる（決定 2） |
| `unit_run` | `workflow.unit_required_checks` を持つ設定で、プランの CI の待ちの引数に `--required-key=workflow.unit_required_checks`（設計書の「ユニットのキー」の行） | ユニットの並びが空で CI のステップが外れる（今と同じ） | — |
| テンプレート | 組んだプランの CI の待ちの引数に `--test` が無い（設計書の「テンプレート」の行） | — | — |
