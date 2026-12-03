# #5133 の詳細設計: 工程の PR の見分けと、承認を省く判定を `ndf ci merge` に置く

設計文書 [issue-5133-design.md](./issue-5133-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。なぜ GitHub の head と PR を開いてからの設定の版で見分けるか、hook で承認を省かない理由、採らなかった案は設計文書にあり、ここでは繰り返さない。「工程の PR」「工程の外の PR」「PR を開いてからの設定の版」などの語は、設計文書の「用語」の意味で使う。別ファイルにしたのは、新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるためである。

この文書で使う、既存の仕組みの呼び名は次のとおりである。

| 呼び名 | 意味 |
| --- | --- |
| `--production-gate` の形で終える | 承認が要るのに有効な証跡が無いとき、マージせずに `--production-gate` の値で決まる結果を返して終えること（`stop`: 承認待ちで止まる、`defer`: マージせずに ok、`stale`: `approval_stale` で止まる） |
| `TARGET_MOVED` で止まる | マージを送らずに、これまでマージ先が変わったときと同じ結果で終えること。結果は `stopped`（`refused`）で、承認に結び付いたマージと `--production-gate stale` では `approval_stale` になる。呼び手が同じコマンドを打ち直すと、初めの判定からやり直す |
| 設定の版 | 設計文書の用語「PR を開いてからの設定の版」の略。マージ先のブランチが指した各コミットの `.ndf/project.json` の内容を指す。NDF やリリースの版数ではない |
| 判定の値（`Verdict`） | マージ先と設定から決まる、本番へ自動で届くかの値。`AUTOMATIC`・`MANUAL`・`UNSET`・`UNKNOWN`・`NOT_PRODUCTION` の 5 つで、意味は設計文書の用語「判定の値」にある |
| 規則の無い `strict` の早送り | 設定 `merge.method` が `strict` で、マージ先のブランチに GitHub の規則（ruleset）も従来のブランチ保護も無いとき、NDF が GitHub のマージを使わずに本番のブランチを PR の head へ早送りする経路（`ci_plan.strict_fast_forward`。`core/merge_method.py` の表） |

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設。手順書と確定仕様は設計文書の「設計の結果」に従い、ここには載せない）:

```text
plugins/ndf/
├── contracts/
│   ├── domains/env.json
│   └── hooks/guards.json
├── src/ndf/
│   ├── adapters/
│   │   ├── github.py
│   │   ├── github_merge.py
│   │   └── github_pulls.py
│   ├── ci_cli.py
│   ├── ci_plan.py
│   ├── core/
│   │   ├── production_merge.py
│   │   └── release_config.py
│   └── domains/
│       ├── hooks/strict.py
│       ├── release/
│       │   ├── names_decide.py
│       │   └── process_pulls.py *
│       └── worktree/merged_decide.py
└── tests/
    ├── adapters/
    │   ├── test_ci_cli.py
    │   └── test_github_pull.py
    ├── core/
    │   ├── test_production_merge.py
    │   └── test_release_config.py
    └── domains/
        ├── hooks/test_strict.py
        └── release/test_process_pulls.py *
```

依存の向き:

- `ci_cli.py` が、見分けの部品 `process_pulls.py`（通信しない）と、GitHub から版を読む `core/release_config.py` を呼ぶ
- `process_pulls.py` は `names_decide.py`（書式との照合）と `progress/model.py`（ブランチの接頭辞の表）だけを読む。通信もファイルの書き込みもしない
- `core/production_merge.py` は標準ライブラリだけで書いたまま、`process_pulls.py` を読まない。見分けの結果を真偽の値で受ける
- hook（`strict.py`）は `process_pulls.py` も `release_config.py` も読まない
- 循環は無い

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/release/process_pulls.py` | 新設 | head のブランチ名と設定の版の並びから、工程の PR かを 3 値で返す | `names_decide`、`progress.model` | `ndf.domains.release.process_pulls`、`Kind` | `classify`・`judge`・`section_of`・`prefixes`（新設） |
| `plugins/ndf/src/ndf/domains/release/names_decide.py` | 変更 | 書式との形だけの照合を足す | `branch_strategy` | `ndf.domains.release.names_decide` | `fits_branch_form`（新設）、`_pattern`（変更） |
| `plugins/ndf/src/ndf/domains/worktree/merged_decide.py` | 変更 | スプリントの接頭辞を進行の表から読む | `progress.model` | `ndf.domains.worktree.merged_decide` | 定数 `SPRINT_PREFIX` |
| `plugins/ndf/src/ndf/core/production_merge.py` | 変更 | 承認の要否に、工程の外の PR の経路を足し、`unknown` で承認を求めないようにする | `identity` | `ndf.core.production_merge` | `needs_approval`・`reaches_production`（変更） |
| `plugins/ndf/src/ndf/adapters/github_pulls.py` | 変更 | PR の作成時刻と、複数のコミットの 1 ファイルを読む照会の文を持つ。エイリアスの照会を分けた単位ごとに送り、読めた分と読めなかった選択を返す処理を 1 か所に置く | `github_limits` | `Pull`・`Unread` | `Pull.from_rest`・`Pull.from_graphql`（変更）、`FILES_AT`・`read_aliased`（新設）。`Unread` は `github.py` から移す（`github.py` は同じ名前で読み直せる） |
| `plugins/ndf/src/ndf/adapters/github.py` | 変更 | 複数のコミットの 1 ファイルの本文を `github.graphql-batch` 件ごとに 1 回の照会で読む。同じ名前の head の開いた PR を、フォークの PR も含めて数えられるようにする | `github_pulls` | `GitHub` | `files_at`・`aliased_partial`（新設）、`aliased`・`open_pulls_of_head`・`branch_file_with`・`merge`（変更） |
| `plugins/ndf/src/ndf/adapters/github_limits.py` | 変更 | GraphQL の応答が誤りと一緒に返した `data` を失敗に載せ、残りの要求を送らない失敗かを見分ける | — | `GitHubError` | `GitHubError`（項目 `partial`・`paths`、属性 `blocks_rest`） |
| `plugins/ndf/src/ndf/core/release_config.py` | 変更 | マージ先のブランチの更新履歴から、PR を開いてから有効だった設定の版を読む | `GitHub` | `Versions` | `config_versions`・`versions_since`・`effective_commits`（新設）、`read_pair`（変更。本文に出る `read_pair_of` は、`read_pair` を呼ぶ既存の入口） |
| `plugins/ndf/src/ndf/adapters/github_merge.py` | 変更 | 設定の読み取りと送信の直前の確かめで、マージ先のブランチの先端のコミット ID も返す。承認を省く送信では、確かめの照会に履歴の差分のコミットの設定の本文を並べて読む | — | `FileAt`・`MergeExpect`・`Verified` | `FileAt`（項目 `tip`）、`MergeExpect`（項目 `before_verify`）、`Verified`（項目 `versions`）、`verified_of`・`verify`（変更） |
| `plugins/ndf/src/ndf/ci_cli.py` | 変更 | `ndf ci merge` で見分けを呼び、工程の PR と決まらなければ承認を求めない | `process_pulls`、`release_config`、`production_merge` | `ndf.ci_cli`、`_Held`・`_Rejudge` | `_outside`・`_head_target`・`_Rejudge.before_verify`（新設）、`_add_merge`・`_invalid_args`・`_target`・`_held_mismatch`・`_before_reading`・`_approved_by`・`_approval_of`・`_merge`・`_send_merge`・`_Rejudge.__call__`（変更） |
| `plugins/ndf/src/ndf/ci_plan.py` | 変更 | `strict` の早送りで、承認を省くときは設定の blob が同じでも判定し直す。読み直しの照会の前に履歴の差分を読み、その照会に差分のコミットの設定の本文を並べる。判定し直しには本文でなく読み直した `FileAt`（先端のコミット ID を含む）を渡す | — | `ndf.ci_plan` | `strict_fast_forward`・`method_check`（変更） |
| `plugins/ndf/src/ndf/domains/hooks/strict.py` | 変更 | 直の `gh pr merge` を止めるのを `automatic` だけにし、止めるときに対象を付けた `ndf ci merge` を案内する | `identity`、`production_merge`、`git_parse` | `MergeCall`・`ShellContext` | `_guide`・`_remote_url`・`host_of_url`（新設）、`judge`（`GH_HOST` を渡すだけ）・`check`・`_merge_call`・`_assigned`（旧 `_assigned_gh_repo`）・`_moved`・`_first_denial`・`_call_verdict`・`_judge`・`_remote_slug`（変更） |
| `plugins/ndf/src/ndf/domains/hooks/strict_call.py` | 新設（`strict.py` から分ける） | 直の `gh pr merge` の引数を、GitHub CLI（cobra と pflag）と同じ規則で読み、`MergeCall` にする。`strict.py` が 1000 行の上限を超えたため、引数の読み取りを分けた | — | `MergeCall` | `_parse_merge`・`_merge_flags`・`_split_args`・`_short_flags`・`_long_flag`・`_split_repo` |
| `plugins/ndf/src/ndf/domains/hooks/strict_guide.py` | 新設（`strict.py` から分ける） | 止めた呼び出しの打ち直しの案内（下の「処理の手順」の表）を作る。同じ理由で案内を分けた | `identity`、`git_parse`、`strict_call` | — | `_guide`・`_target_host`・`_guide_host`・`_shown_repo`・`_shown_host`・`_shown_flags` |
| `plugins/ndf/contracts/hooks/imports.json` | 変更 | hook のエントリポイントが標準ライブラリだけで読むモジュール（`stdlib_only`）に、上の 2 つを足す | — | — | — |
| `plugins/ndf/contracts/domains/env.json` | 変更 | 環境変数 `GH_HOST` の行（キー `gh-host`）を足す | — | — | — |
| `plugins/ndf/contracts/hooks/guards.json` | 変更 | `merge-production` の要約に、止めるときに `ndf ci merge` を案内することを足す | — | — | — |
| テスト（上のツリーの `tests/`） | 変更・新設 | 下の「単体テストの観点」を縛る | — | — | — |

`env.json`・`adapters/github.py`・`adapters/github_pulls.py`・`core/release_config.py` と、そのテストの `test_github_pull.py`・`test_release_config.py` は、詳細設計でコードを読んで足した。次の 3 つを読むためである。

| 読む値 | 今のコードで読めない理由 |
| --- | --- |
| PR の作成時刻 | `Pull` に無い |
| PR を開いてからマージ先のブランチが指したコミットと、その設定 | ブランチの更新履歴は `GitHub.branch_activity` で読めるが、各コミットの設定をまとめて読む関数と、有効だった版を特定する関数が無い |
| `GH_HOST` の名前 | 環境変数の表に無い |

## 工程の PR の見分け（`process_pulls.py`・`names_decide.py`・`merged_decide.py`）

満たす決定: 決定 1・決定 3、受け入れ条件 3・4・5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Kind` | `process_pulls.py` | 新設 | `class Kind(str, Enum)`: `PROCESS`・`OUTSIDE`・`UNDECIDED` | 見分けの 3 値 |
| `prefixes` | 同上 | 新設 | `prefixes() -> tuple[str, ...]` | 工程の PR の head の接頭辞（進行の表の `branch_prefixes` の `sprint`・`design`）を返す |
| `section_of` | 同上 | 新設 | `section_of(text: Optional[str]) -> object` | 設定の本文から `branch_strategy` のセクションを返す。読めなければ None |
| `classify` | 同上 | 新設 | `classify(head: str, sections: Sequence[object]) -> Kind` | 設定の版の並びのどれかで head が決まりに合うかを 3 値で返す |
| `judge` | 同上 | 新設 | `judge(head: str, now: Optional[str], history: Callable[[], Optional[list[Optional[str]]]]) -> Kind` | 今の設定で見分け、工程の外になりそうなときだけ `history` を呼んで、PR を開いてからの版で見分け直す |
| `fits_branch_form` | `names_decide.py` | 新設 | `fits_branch_form(fmt: str, name: str) -> bool` | 名前がリリースブランチの書式に形だけ合うか（`{version}` は空でない任意の文字列） |
| `_pattern` | 同上 | 変更 | `_pattern(fmt: str, unit: Optional[str], version_form: str = _VERSION_FORM) -> re.Pattern[str]` | `{version}` に当てる形を受けられるようにする。既存の呼び手は既定値のまま |

- `classify`
  - 事前条件: `sections` の各要素は `section_of` の戻り値（dict か None）
  - 事後条件: head が `prefixes()` のどれかで始まれば、設定によらず `PROCESS`。そうでなければ次のとおり
    - 決まりに合う版が 1 つでもあれば `PROCESS`
    - 合う版が無く、読めない版が 1 つでもあれば `UNDECIDED`
    - `sections` が空なら `UNDECIDED`
    - ほかは `OUTSIDE`
- `judge`
  - 事後条件: `classify(head, [section_of(now)])` が `PROCESS` なら、その値を返し `history` を呼ばない。`OUTSIDE` か `UNDECIDED`（今の設定を読めない）なら `history()` を呼ぶ。戻り値が None なら `UNDECIDED` を返す。並びがあれば `classify(head, [section_of(now), *map(section_of, 並び)])` を返す。今の設定を読めなくても、履歴の読めた版で工程の名前に合えば工程の PR とし、承認を省かないためである
  - 副作用: 無し（`history` の中の通信は呼び手が渡す）

### 処理の手順

`classify` が 1 つの版（`branch_strategy` のセクション）に当てる判定は次のとおりである。

| 条件 | 結果 |
| --- | --- |
| セクションが dict でない | 読めない版 |
| `release` が dict で `release.branch` が文字列（キーが無いときは既定 `release/v{version}`）、かつ `fits_branch_form(release.branch, head)` が真 | 合う |
| `branches` が dict で、`branches.base` が空でない文字列で、`branches.production` と違い、head と同じ | 合う |
| 合う条件が無く、`release` が dict でないか、`release.branch` が文字列でないか、`branches` が dict でない | 読めない版 |
| ほか | 合わない |

2 つの条件は、読める方を先に照らす。`release.branch` だけが不正な型でも、読める `branches.base` が head と同じなら工程の PR として承認を求める。

- 繰り返しの終わる条件: 合う版が見つかった時点で `PROCESS` を返して終える
- 計算量の注意: 版の数は「PR を開いた後にマージ先のブランチが更新された回数 + 2」（今の設定・作成時の版・更新後の各版）で、照合は版ごとに正規表現 1 回である

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 工程の head の接頭辞 | 設定値 | `plugins/ndf/contracts/workflow/progress.json` の `branch_prefixes` の `sprint`・`design`（`progress.model.branch_prefix` で読む） | `sprint/`・`design/` |
| `SPRINT_PREFIX` | 定数 | `merged_decide.py`（値は上の表から import の時点で読む。文字列リテラルを消す） | `sprint/` |
| 書式との形だけの照合の形 | 定数 | `names_decide.py` の `_LOOSE_VERSION_FORM` | `.+` |

接頭辞を進行の表から読むのは、ブランチを作る側と見分ける側が同じ値を読むためである（設計文書の「影響と危険」の「壊れうる箇所」）。ブランチを作る側は、これまでも `progress.model.branch_prefix` を使っている（設計 PR の作り直しのブランチ `design/<番号>-redo-…` を作る `redo_decide.branch_name` など）。この設計では作る側を変えない。`design/` は、詳細設計で工程が付ける head を調べて足した（設計文書の決定 1 の表の 1 行目と「未確認のまま残ること」の「工程が付ける head の一覧」）。進行の表の `issue`（`feat/`）は課題のブランチで、マージ先がスプリントブランチなので本番の判定に当たらない。`release`（`release/`）は、リリースブランチの書式（`release.branch`）で見分けるので接頭辞には入れない。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `classify` | `names_decide.NameFormats.is_release_branch` | `grep -n 'def ' plugins/ndf/src/ndf/domains/release/names_decide.py` | 使えない。版の妥当性（semver）を見るので、形だけ合う名前を工程の外にしてしまう。代わりに `fits_branch_form` を足す |
| `fits_branch_form` | `names_decide._pattern` | 同上 | 使う。書式から正規表現を作る規則を 1 か所に保つため、`{version}` の形を引数で受ける |
| `prefixes` | `progress.model.branch_prefix`・`merged_decide.SPRINT_PREFIX` | `grep -rn '"sprint/' plugins/ndf/src plugins/ndf/contracts` | `branch_prefix` を使う。`SPRINT_PREFIX` も同じ表から読むよう直す |
| `section_of` | `ci_plan._strategy_of` | `grep -rn 'def _strategy_of' plugins/ndf/src` | 使えない。`branch_strategy.of_project` の検査を通らない設定を None にするので、古い版の設定で読めない版が増える。ここでは `branch_strategy` のセクションを取り出すだけにする |
| `judge` | 無し | `grep -rn 'history' plugins/ndf/src/ndf/core plugins/ndf/src/ndf/domains/release` | 新設 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `classify` | `fix/typo` は `OUTSIDE`。`sprint/5133-x`・`design/issue-1` は設定によらず `PROCESS`。`release/v11.2.2` は既定の書式で `PROCESS`。`merge_base_branch` で `branches.base` と同じ head は `PROCESS` | `release/vX`（版でない）も `PROCESS`。今の書式が `rel-{version}` で、古い版が `release/v{version}` なら `release/v11.2.2` は `PROCESS`。`sections` が空なら `UNDECIDED` | 読めない版（None・`release` が配列）だけなら `UNDECIDED`。読めない版と合わない版が並べば `UNDECIDED`（`OUTSIDE` にしない）。読めない版と合う版が並べば `PROCESS` |
| `judge` | 今の設定で `PROCESS` なら `history` を呼ばない | `history` が空の並びを返せば、今の設定だけの結果 | `history` が None なら `UNDECIDED` |
| `fits_branch_form` | `release/v{version}` と `release/v1.2.3` は真 | `release/v` は偽（空の版）。`{plugin}` を含む書式は単位の名前を空として照らす | 書式の外の正規表現の文字（`.`）は文字そのものとして照らす |

## 承認の要否（`production_merge.py`）

満たす決定: 決定 1・決定 2・決定 5、受け入れ条件 3・4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `needs_approval` | `plugins/ndf/src/ndf/core/production_merge.py` | 変更 | `needs_approval(v: Verdict, outside: bool = False) -> bool` | 承認の要否。`v` が `AUTOMATIC`・`UNSET` で、`outside` が偽のときだけ真を返す。`UNKNOWN` は偽にする（これまでは真。設計文書の決定 5） |
| `reaches_production` | 同上 | 変更 | 変えない | 承認資料の「本番へ反映され得る」の値。これまでどおり `AUTOMATIC`・`UNSET`・`UNKNOWN` で真を返す。`needs_approval` を呼ばず、自分の集合を持つ |

- `outside` は「工程の PR と決まらなかった」（見分けが `OUTSIDE` か `UNDECIDED`）ことを表す。呼び手（`ci_cli`）が決めて渡す
- `reaches_production` を `needs_approval` から切り離すのは、`UNKNOWN` の承認の要否だけを変え、承認資料の値は変えないためである（設計文書の決定 5）
- `needs_approval` は真偽の値だけを受け、`process_pulls` を読まない。hook が標準ライブラリだけでこのモジュールを読むためである（`strict.py` の docstring）

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `_NEEDS_APPROVAL` | 定数（変更） | `production_merge.py` | `frozenset({Verdict.AUTOMATIC, Verdict.UNSET})`（これまでは `UNKNOWN` を含んでいた） |
| `_REACHES` | 定数（新設） | 同上 | `frozenset({Verdict.AUTOMATIC, Verdict.UNSET, Verdict.UNKNOWN})` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| 無し（`needs_approval` の変更だけ） | `needs_approval`・`_NEEDS_APPROVAL` | ファイルを読んだ | 変更で足りる。見分けを呼ぶ値（`AUTOMATIC`・`UNSET`）は `needs_approval(v)` が真の値と同じなので、別の関数を足さない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `needs_approval` | `AUTOMATIC`・`UNSET` は `outside` が偽なら真、真なら偽 | `UNKNOWN` は `outside` によらず偽。`MANUAL`・`NOT_PRODUCTION` は偽 | — |
| `reaches_production` | `AUTOMATIC`・`UNSET`・`UNKNOWN` は真 | `MANUAL`・`NOT_PRODUCTION` は偽 | — |

## GitHub から読む値（`github_pulls.py`・`github.py`・`release_config.py`）

満たす決定: 決定 1・決定 3・決定 5、受け入れ条件 3・5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Pull`（項目 `created_at`） | `adapters/github_pulls.py` | 変更 | `created_at: str = ""`。`PULL_FIELDS` に `createdAt` を足し、`from_rest` は `created_at`、`from_graphql` は `createdAt` を読む | PR の作成時刻を持つ |
| `FILES_AT` | 同上 | 新設 | GraphQL の文を組む関数（コミットごとに別名を付けた `object(oid:)` の `file(path:)` を 1 つの要求に並べる） | 複数のコミットの 1 ファイルの本文を選ぶ。`GitHub.files_at` の照会と、送信の直前の確かめの照会（`VERIFY_QUERY`・`MERGE_QUEUE_VERIFY_QUERY`・`read_pair` の照会）に足す別名の並びの両方に使う |
| `GitHub.files_at` | `adapters/github.py` | 新設 | `files_at(self, commits: Sequence[str], path: str) -> tuple[list[Optional[str]], set[str]]` | 各コミットの `path` の本文を渡した順に返し、照会に失敗して読めなかったコミットの集合を添える。照会は `github.graphql-batch` 件ごとに 1 回（`GitHub.aliased_partial`） |
| `GitHub.aliased_partial` | 同上 | 新設 | `aliased_partial(self, selections: dict[str, str], batch: str = "github.graphql-batch") -> tuple[dict[str, Any], list[Unread]]` | 既存の `aliased` と同じように選択を上限の件数ごとのエイリアスの照会で読む。失敗を送出せず、読めた分と、読めなかった選択（`Unread`）を返す。照会を上限の件数ごとに分ける処理は、`aliased`・`aliased_partial`・`branch_file_with` の後続の要求で共通にする（`github_pulls.read_aliased`） |
| `GitHubError`（項目 `partial`・`paths`） | `adapters/github_limits.py` | 変更 | `partial: Optional[dict[str, Any]] = None`、`paths: tuple[Optional[tuple[int \| str, ...]], ...] = ()` を足す | GraphQL の応答が誤りと一緒に返した `data` と、`NOT_FOUND` 以外の誤りの `path` を持つ。`GitHub.graphql` はこれまでどおり送出し、`aliased_partial` だけが読めた分に使う |
| `GitHub.open_pulls_of_head` | 同上 | 変更 | `open_pulls_of_head(self, branch: str, enough: int, base: Optional[str] = None, forks: bool = False) -> list[Pull]` | `forks` が真なら、フォークの同じ名前のブランチの PR も候補に数えて返す（`Pull.cross_repository` で見分けられる）。既定の偽では、これまでどおり除く |
| `FileAt`（項目 `tip`） | `adapters/github_merge.py` | 変更 | `tip: Optional[str] = None` を足す。`branch_file_with` と送信の直前の確かめの照会で、ブランチの `target { oid }` も読む | 設定を読んだ時点のマージ先のブランチの先端のコミット ID を持つ。履歴がこのコミットまでつながるかの照合に使う |
| `Versions` | `core/release_config.py` | 新設 | `class Versions(NamedTuple)`: `texts: list[Optional[str]]`、`tip: str`、`last_id: int`、`unread: tuple[str, ...] = ()` | `unread` は、本文を照会できなかったコミット（古い順）である。空でなければ、`texts` は本文を照会できた版だけを古い順に持ち、`versions_since` が `unread` を読み直させる。確かめた設定の版の本文と、履歴の先端と、読んだ更新のうち最も新しい項目の ID（Activity API の `id`）。履歴の先端（`tip`）は、ID が `last_id` の項目の更新後のコミット（`after`）である。`tip` と `last_id` は必ず同じ更新の項目を指す。設定を最初に読んだ時点の先端（`FileAt.tip`）とは別の値で、履歴に `FileAt.tip` より新しい更新があれば、その更新の `after` になる |
| `effective_commits` | 同上 | 新設 | `effective_commits(updates: Iterable[dict], since: Callable[[dict], bool], tip: str) -> Optional[tuple[list[str], int, dict]]` | ブランチの更新（`GitHub.branch_activity` の新しい順の各項目）から、起点の時点でブランチが指していたコミットと、それ以後にブランチが指した各コミットを古い順に返し、読んだ最も新しい項目の ID と、起点の項目を添える。起点は `since` が真を返す最初の項目。特定できなければ None |
| `config_versions` | 同上 | 新設 | `config_versions(hub: GitHub, base_ref: str, created_at: str, tip: Optional[str]) -> Optional[Versions]` | PR を開いてからマージ先のブランチで有効だった設定（`.ndf/project.json`）の版を返す。更新履歴を取得できなければ None。履歴を取得でき、本文の照会が失敗した場合は、最初の照会で失敗しても None にせず、取得済みの本文と、読めなかったコミットの `unread` を返す |
| `Since` | 同上 | 新設 | `class Since(NamedTuple)`: `texts: list[Optional[str]]`、`commits: list[str]`、`tip: str`、`last_id: int` | 送信の直前に履歴の差分を読んだ結果。本文を確かめ済みの版（`texts`）と、本文をまだ読んでいないコミット（`commits`）と、読んだ履歴の最も新しい更新後のコミット（`tip`）と項目の ID を持つ。本文は読まない（送信の直前の確かめの照会に並べて読む） |
| `versions_since` | 同上 | 新設 | `versions_since(hub: GitHub, base_ref: str, created_at: str, held: Versions) -> Optional[Since]` | 更新履歴を新しい順に 1 回だけ読み、前回読んだ最も新しい更新（ID が `held.last_id` の項目）に当たれば、`held.texts` と、前回に本文を読めなかったコミット（`held.unread`）とその後のコミットを返す（その後の更新が無ければ `held.unread` だけ）。先に PR の作成時刻より前の更新に当たれば、読んだ範囲のコミットを全件として返す（`texts` は空）。取得したページを読み直さず、設定の本文も照会しない |

設定の版を、コミットの作成時刻ではなくマージ先のブランチの更新履歴（GitHub の Activity API。`GET /repos/{owner}/{repo}/activity?ref=refs/heads/<ブランチ>`）から特定する。コミットの作成時刻で絞ると、設定を変えたコミットが PR より前に作られ、PR を開いた後に fast-forward でマージ先へ入った場合に、PR を開いた時点で有効だった旧設定を落とすためである。更新履歴の各項目は、項目の ID（`id`）、ブランチが指していたコミット（`before`）、更新後のコミット（`after`）、更新の時刻（`timestamp`）を持つ。

- `effective_commits`
  - 事前条件: `updates` は新しい順。`tip` は判定に使ったマージ先のコミット ID（設定を読んだ時点の先端 `FileAt.tip`）
  - 事後条件: 新しい順に、起点の項目（`since` が真を返す最初の項目）に当たるまで読む。当たったら読むのをやめる
    - 起点の項目に当たらないまま一覧が終われば None。空の応答もこれに当たる。保存期間の外などで、起点まで遡れたと確かめられないためである
    - 隣り合う項目で、新しい側の `before` と古い側の `after` が違えば、その時点で読むのをやめて None（履歴に抜けがある。後のページは取得しない）
    - 読んだ項目の `after`（起点の項目を含む）のどれも `tip` でなければ None。マージ先を読んだ時点と Activity API が返した時点が違い、判定に使ったコミットまで履歴がつながると確かめられないためである。`tip` より新しい項目は版に含める（版が増えると承認を求める側へしか倒れない）
    - 起点より新しい項目が無ければ、空の並びを返す（起点から後にブランチは動いていない）。空の並びを返すのは、起点の項目を確かめられたときだけである
    - 起点より新しい項目があれば、起点の項目の `after`（起点の時点の先端）と、より新しい各項目の `after` を古い順に返す
    - 添える ID は、読んだ項目のうち最も新しいものの `id` である（起点より新しい項目が無ければ起点の項目の `id`）。起点の項目そのものも添え、呼び手がどちらの条件で起点に当たったかを見分けられるようにする
  - 副作用: 無し（一覧は呼び手が渡す。`branch_activity` は反復子なので、読むのをやめた後のページは取得しない）
- `GitHub.files_at`
  - 事後条件: 1 つ目の値の長さは `commits` と同じ。ファイルが無いコミットは None。照会に失敗して読めなかったコミットも None で、2 つ目の値（読めなかったコミットの集合）に入る。失敗は送出しない
  - 事後条件: GitHub が同じ応答に読めた結果と誤りを一緒に返したとき（[実行資源の上限](https://docs.github.com/en/graphql/overview/rate-limits-and-query-limits-for-the-graphql-api#other-resource-limits)など）は、読めた結果を残し、誤りの `path` が指すコミットだけを読めなかったとする。誤りが `path` を持たなければ、値の無いコミットを読めなかったとする。読めない番号（`NOT_FOUND`）の誤りは、ファイルが無いとして読めた側に数える
  - 副作用: 受け取ったコミット全体から同じコミットを除いてから、`github.graphql-batch`（100 件）ずつ GraphQL で 1 回照会する（`GitHub.aliased_partial`）。分ける前に全体で除くので、同じコミットが分ける境界をまたいでも 1 回しか選ばない
  - 副作用: ある要求が失敗しても、GitHub が要求を受けて中身を断った失敗なら、残りの要求を送る。通信の失敗・5xx・上限・認証の失敗（401 と 403）は残りの要求も同じ理由で読めないので、残りを送らずに読めなかったコミットに数える。失敗した要求は打ち直さない
  - 回数の数え方: `config_versions` が渡すコミットは、PR を開いた時点にブランチが指していたコミット（起点の項目の `after`）と、その後の更新ごとにブランチが指したコミットである。回数は、同じコミットを除いた件数を 100 で割って切り上げた値である。たとえば PR を開いた後に 100 回の更新があり、コミットがすべて異なれば 101 件で 2 回になる。最大は、履歴の上限 `github.list-pages` ページ（5,000 項目。起点の項目を含む）を読んだときの 5,000 件で 50 回である
  - 分ける理由: 全件を 1 回に載せると、GitHub の照会ごとの実行資源の上限に当たり、その照会が失敗して `config_versions` が履歴全体を None にする（承認を求めない側へ倒れる）。2026-12-03 に devbasex/ai-plugins の `.ndf/project.json` で測った値は、100 件が 2.6 秒、500 件が 6.2 秒で成功し、1,000 件は約 11 秒で HTTP 502 で打ち切られた。比べた案は次の 3 つである
    - 全件を 1 回: 照会は最少だが、1,000 件程度から失敗する。採らない
    - 500 件ごと: 照会は最大 10 回だが、測った時間が打ち切りの半分を超え、設定のファイルが大きいリポジトリでは打ち切られ得る。採らない
    - `github.graphql-batch`（100 件）ごと: 打ち切りまで余裕があり、ほかのエイリアスの照会と同じ上限の値を使える。採る
- `config_versions`
  - 事後条件: `created_at` か `tip` が空、`effective_commits` が None、`branch_activity` が `GitHubError` を投げたら None。起点は時刻が `created_at` より前の最初の項目。引数の `tip`（設定を最初に読んだ時点の先端 `FileAt.tip`）は、履歴がそこまでつながるかの照合にだけ使い、戻り値には入れない
  - 事後条件: ほかは、`effective_commits` が返したコミットの並び `commits` と ID `last_id` から、履歴の先端 `head` を決めて `Versions(本文, head, last_id, unread)` を返す。本文は、`commits` の全体を 1 回で `files_at` へ渡して得た本文から、読めなかったコミットの分を除いたものである（古い順）。`unread` は、読めなかったコミットを古い順に重なりを除いて並べたもので、無ければ空である。最初の照会で失敗してすべての本文が読めなかった場合も None にせず、`Versions([], head, last_id, 全コミット)` を返す。None にすると、呼び手が送信の直前の差分の照会（`versions_since`）を省くためである。`head` は ID が `last_id` の項目の `after` で、`commits` が空でなければその末尾、空なら起点の項目の `after` である。`commits` が空なら本文を照会せず `Versions([], head, last_id)` を返す。引数の `tip` を入れないのは、設定を最初に読んだ後に別の PR がマージされ、その更新も履歴で確かめた場合に、`last_id` と `tip` が別々の更新を指さないようにするためである。別々の更新を指すと、送信の直前に差分が無い経路（`versions_since` が `held.tip` を返す）で、確かめの照会の先端と古い先端を比べて、確かめ済みの更新なのに `TARGET_MOVED` で止まる
- `versions_since`
  - 事後条件: 起点の条件を「ID が `held.last_id` の項目、または時刻が `created_at` より前の項目」にして、`effective_commits` を 1 回だけ呼ぶ。新しい順に読むので、前回の確認位置がまだ一覧にあれば、先にそれに当たる。コミットではなく更新の項目そのもので照らすのは、先端が A → B → A と動いたときに、最後の A への更新を前回の確認位置と取り違えないためである
  - 事後条件: `effective_commits` の `tip` には、読んだ最も新しい項目の `after` を渡す（履歴の中の照合だけを行う）。読んだ履歴がマージ先の今の先端までつながるかは、呼び手が送信の直前の確かめの応答の先端と `Since.tip` を比べて確かめる（`_Rejudge.__call__`）。先端を先に読むと、その照会と送信の直前の確かめの照会が別に要るためである
  - 事後条件: 起点が ID `held.last_id` の項目なら、`Since(held.texts, held.unread と起点より新しい項目の after, 最も新しい after, 新しい last_id)` を返す。2 つ目の値は、前回に本文を読めなかったコミット（`held.unread`）の後に、`effective_commits` が返した並びから先頭（起点の項目の `after`。`held.texts` で確かめ済み）を除いたものである。起点より新しい更新が無ければ、`commits` には `held.unread` だけを入れ（`held.unread` が空なら空）、`tip` は `held.tip` とする。新しい更新が無くても `held.unread` を除かないのは、前回に本文を読めなかった版を送信の直前に読み直し、その版で工程の PR と分かればマージを止めるためである
  - 事後条件: 起点が作成時刻より前の項目なら（前回の確認位置が一覧から消えていた）、同じ 1 回の読み取りで PR を開いた時点まで遡れているので、`Since([], 返ったすべてのコミット, 最も新しい after, 新しい last_id)` を返す。`config_versions` を呼び直さず、取得したページを読み直さない
  - 事後条件: `effective_commits` が None（履歴に抜けがある・どちらの起点にも当たらないまま一覧が終わる）か、`GitHubError` のときは、その時点で None を返す。全件の読み直しはしない。抜けがある履歴は読み直しても同じ抜けがあり、判定できないことは変わらないためである。呼び手は見分けを `UNDECIDED` にし、承認を求めない（設計文書の決定 5）
  - 副作用: Activity API の照会（1 ページあたり 1 回、最大 `github.list-pages` 回）。前回から更新が少なければ 1 ページで終わる。設定の本文の照会はしない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `GitHub.files_at` | 照会の失敗 | 通信・権限・GraphQL の誤り（同じ応答に読めた結果と誤りが一緒に返る場合を含む） | `GitHub.aliased_partial` | 送出せず、読めなかったコミットの集合として呼び出し元へ返す。同じ応答で読めた本文は残す | — | 再実行できる |
| `config_versions` | 更新履歴を読み切れない | `branch_activity` が `github.list-pages` ページを超えた・通信の失敗 | `branch_activity` | 既定値で続ける（None） | 下の行と同じ | — |
| `config_versions` | 設定の本文の照会の一部か全部が失敗した | 100 件ごとの照会のどれかが失敗した。または、照会の応答で一部のコミットに誤りが返った | `files_at` が返す読めなかったコミットの集合 | 読めた本文を捨てず、読めなかったコミットを `Versions.unread` に入れて返す。送信の直前の差分は `unread` を読み直させる。最初の照会で失敗しても None にしない。読めた分で工程の PR と確定できれば承認を求め、確定できなければ決定 5 を当てる | 読めた旧設定が工程の PR を示していれば、`ndf ci merge` は承認を求める | — |
| `config_versions`・`versions_since` | 有効だった版を特定できない | 履歴に抜けがある・PR を開いた時点まで遡れない（空の応答を含む）・判定に使ったコミットが履歴に無い（`config_versions` だけ）・作成時刻か先端のコミットが空・更新履歴の照会が失敗した（`branch_activity` が `GitHubError` を投げた。`github.list-pages` ページを超えた場合を含む） | `effective_commits`・`config_versions` | 既定値で続ける（None。`judge` が `UNDECIDED` にし、承認を求めない。設計文書の決定 5） | `ndf ci merge` が承認を求めずにマージへ進む | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 更新履歴のページ数の上限 | 設定値 | 既存の `github.list-pages`（`contracts/limits/`） | 既存の値 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `config_versions` | `GitHub.branch_activity`（`record_unversioned.py` が本番ブランチの push を探すのに使う） | `grep -n 'def branch_activity' plugins/ndf/src/ndf/adapters/github.py` | 使う。新しい順に 1 ページずつ読み、呼び手が打ち切れる |
| `GitHub.files_at` | `GitHub.branch_file`・`branch_file_with`・`compare_commits` | `grep -n 'def ' plugins/ndf/src/ndf/adapters/github.py` | 使えない。どれもブランチの先端か 1 つのコミットしか読まないので、版ごとに照会が増える |
| `config_versions` | `read_pair_of` | `grep -n 'def ' plugins/ndf/src/ndf/core/release_config.py` | 使えない。今の設定と PR の HEAD の設定だけを読む |

Activity API の `timestamp` と `before`・`after` の形、保存期間を過ぎた更新が一覧に出ないこと、GraphQL の `object(oid:)` の `file(path:)` が消えたファイルで null になることは、実装の最初に `gh api` で 1 回打って確かめる（AGENTS.md の「外部コマンドを書く前に実行して確かめる」）。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Pull.from_rest`・`from_graphql` | 作成時刻を読む | 無ければ空 | — |
| `effective_commits` | 作成後の更新 2 件と作成前の更新 1 件から、作成時のコミットと更新後の 2 つを古い順に返す。設定を変えたコミットが PR より前に作られ、PR を開いた後に fast-forward で入った履歴でも、作成時のコミット（旧設定）を返す | 作成前の項目があり、その `after` が `tip` で、作成後の更新が無ければ空の並び。作成前の項目に当たったら次のページを読まない。`tip` より新しい更新は版に含める | 空の応答は None（空の並びにしない）。隣り合う項目の `before` と `after` が違えば None。作成前の項目に当たらないまま一覧が終われば None。読んだどの `after` も `tip` でなければ None |
| `versions_since` | 前回読んだ最も新しい項目の後の更新 1 件だけを読み、`held.texts` とその更新後のコミットを返す。設定の本文は照会しない | 前回の後に更新が無ければ、`commits` は `held.unread` だけ（`held.unread` が空なら空）で、`tip` は `held.tip`。前回の後に先端が A → B → A と動いたら、`commits` に B と A の両方を返す（最後の A への更新を起点と取り違えない）。前回の項目が一覧から消えていれば、同じ読み取りで作成時刻まで遡ったコミットを全件として返し（`texts` は空）、`branch_activity` を 2 回目に呼ばない | 抜けがあれば、そこで None を返し、`config_versions` を呼ばない |
| `GitHub.files_at` | 3 つのコミットの本文を渡した順に返す | 同じコミットを 2 回渡しても照会では 1 回選ぶ。分ける境界をまたいで同じコミットがあっても、異なるコミットが 100 件なら照会は 1 回。ファイルの無いコミットは None | 同じ応答で一部のコミットに誤りが返れば、読めた本文を残し、誤りが指すコミットだけを読めなかったとする。応答に `data` が無ければ全件を読めなかったとする。どちらも送出しない |
| `config_versions` | 特定したコミットの本文を返す。設定を最初に読んだ先端より新しい更新が履歴にあれば、`Versions.tip` はその最も新しい更新の `after` で、`last_id` と同じ項目を指す | `created_at` か `tip` が空なら照会せず None。作成後の更新が無ければ `files_at` を呼ばず本文の空の並びで、`Versions.tip` は起点の項目の `after` | `branch_activity` が `GitHubError` なら None。`effective_commits` が None なら None。`files_at` が読めなかったコミットを返せば、そのコミットを除いた本文と、そのコミットの `unread` を返す（すべて読めなくても None にしない） |

## `ndf ci merge`（`ci_cli.py`・`github_merge.py`）

満たす決定: 決定 1・決定 2・決定 3・決定 5、受け入れ条件 1・3・4・5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_add_merge` | `plugins/ndf/src/ndf/ci_cli.py` | 変更 | 変えない | 引数 `--pr-head <ブランチ名>`・`--match-head-commit <SHA>` を足す |
| `_invalid_args` | 同上 | 変更 | 変えない | 下の「処理の手順」の組み合わせを `invalid` で止める |
| `_target` | 同上 | 変更 | 変えない | `--pr-head` なら `_head_target` を呼ぶ |
| `_head_target` | 同上 | 新設 | `_head_target(hub: GitHub, args: argparse.Namespace) -> Pull \| dict` | `--repo` のリポジトリへの開いた PR のうち、head のブランチ名が `--pr-head` のものを、フォークの PR も含めて数える。ちょうど 1 件で、それが同じリポジトリの PR なら返し、ほかは止まる結果を返す |
| `_held_mismatch` | 同上 | 変更 | 変えない | `--match-head-commit` が PR の head を指さなければ `refused` の結果を返す。`--reviewed` の照合を、`--pr` のときに加えて `--pr-head` のときも行う（これまでは `args.pr` があるときだけ照らしていた。`--pr-head` では作業場所の HEAD を読まないので `_worktree_head` も照らさず、照合が抜けるため） |
| `_before_reading` | 同上 | 変更 | 変えない | `--match-head-commit` だけが合わないときは、マージキューから外さずに止まる。これまでの承認した対象・レビューを経た HEAD との不一致は、これまでどおり外す |
| `_outside` | 同上 | 新設 | `_outside(hub: GitHub, pull: Pull, now: FileAt) -> tuple[bool, Optional[Versions]]` | `process_pulls.judge` が `PROCESS` 以外（`OUTSIDE` か `UNDECIDED`）を返すか（第 1 要素）と、確かめた版（第 2 要素）を返す。呼び手は必ず展開し、承認の要否には第 1 要素だけを使う（タプルのまま真偽に使うと `(False, None)` も真になる）。履歴は `release_config.config_versions` で読む。呼ぶのは初めの判定（`_merge`）だけで、送信の直前の差分は `_outside` でなく `_Rejudge.before_verify` が `versions_since` で読む |
| `_approved_by` | 同上 | 変更 | `_approved_by(args, hub, pull, target, verdict, seen=None, outside: bool = False)` | `needs_approval(verdict, outside)` で承認の要否を決める |
| `_approval_of` | 同上 | 変更 | `_approval_of(args, hub, pull, target, pair, verdict, outside: bool)` | `outside` を `_approved_by` へ渡す |
| `ci_plan.method_check` | `plugins/ndf/src/ndf/ci_plan.py` | 変更 | 変えない | 規則の無い `strict` で早送りの `Plan` を返す前に、`args.method` があり設定の `merge.commit` と違えば `refused` の結果を返す。これまでは `args.method` を見ずに `merge.commit` で早送りしていた |
| `_merge` | `plugins/ndf/src/ndf/ci_cli.py` | 変更 | 変えない | 判定の後に `outside` を決めて渡す。`--match-head-commit` は最初に読んだ PR の head の照合に使う。照合に通ったら、送信時の期待 SHA にはその head の完全な SHA を使う |
| `_Held`（項目 `outside`・`versions`・`confirmed`） | `plugins/ndf/src/ndf/ci_cli.py` | 変更 | `outside: bool = False`、`versions: Optional[Versions] = None`、`confirmed: bool = False` を足す | 初めの判定で承認を省いたか、そのとき確かめた設定の版、初めの判定で承認の証跡を確かめたか（`_approval_of` が返した担い手 `approved_by` があるか）を、送信の直前の確かめへ引き継ぐ。`outside` が偽の PR には、証跡を確かめた PR と、初めの判定が `unknown`・`manual`・`not_production` で証跡を探さなかった PR の両方があるので、`confirmed` で分ける |
| `_Rejudge.__call__` | `plugins/ndf/src/ndf/ci_cli.py` | 変更 | `__call__(self, now: FileAt, extra: Sequence[Optional[str]] = (), unread: Collection[int] = ()) -> Optional[MergeOutcome]`（本文に加えて先端のコミット ID と、確かめの照会に並べて読んだ版の本文を受ける。`unread` は `extra` の中の位置（0 始まり）で、誤りのために読めなかった版を指す。`extra` の値が同じ None でも、`unread` にある位置は照会の失敗、無い位置は設定のファイルが無い版である。`github_merge.verify` は `Verified.unread` が空でないときだけ渡す） | 読み直した設定で見分け直し、`needs_approval(again, outside)` で承認の要否を決める。`unread` の位置の版だけを、次の確かめの照会に並べ直す |
| `_Rejudge.before_verify` | `plugins/ndf/src/ndf/ci_cli.py` | 新設 | `before_verify(self) -> tuple[str, ...]` | 承認を省いた送信でだけ、送信の直前の確かめの照会より前に `versions_since` で履歴の差分を読み、確かめの照会に並べて本文を読むコミットを返す。返すのは `github.graphql-batch` 件までで、超えた分の本文は確かめの照会より前に `files_at` で読んで保持する。結果を保持し、同じ送信で 2 回目に呼ばれても履歴と本文を読み直さない |
| `MergeExpect`（項目 `before_verify`） | `adapters/github_merge.py` | 変更 | `before_verify: Callable[[], tuple[str, ...]] = lambda: ()` を足す | 確かめの照会の前に呼び、返ったコミットの設定の本文を同じ照会に並べて読む |
| `Verified`（項目 `versions`・`unread`） | 同上 | 変更 | `versions: tuple[Optional[str], ...] = ()`、`unread: tuple[int, ...] = ()` を足す | `versions` は確かめの照会に並べて読んだ版の本文を、`before_verify` が返した順に持つ。`unread` は `versions` のうち誤りで読めなかった位置を持つ（`github_merge.unread_of`） |
| `verify` | 同上 | 変更 | 変えない | 設定の blob が違うか `expect.always` が真なら、判定し直しを呼ぶ。`fresh.unread` が空なら `expect.rejudge(fresh.config, fresh.versions)`、空でなければ `expect.rejudge(fresh.config, fresh.versions, unread=fresh.unread)` を呼ぶ。読めなかった位置を渡さないと、直接のマージを GitHub が 405 で断ってキューへ切り替えたとき、2 回目の確かめの照会にそのバージョンを並べ直せないためである |
| `verified_of`・`read_pair_of`（確かめの照会の誤りの扱い） | 同上・`core/release_config.py` | 変更 | 変えない | 確かめの照会が `GitHubError` を送出しても、誤りがすべて並べた版の本文（`FILES_AT` の別名）だけを指し、照合に要る項目が応答（`GitHubError.partial`）にそろっていれば、その応答から `Verified`（早送りでは `read_pair_of` の結果）を作る。誤りが指した版の本文は None（読めない版）にする。下の「確かめの照会で版の本文だけが読めないとき」 |

- `_merge`
  - 事後条件: `needs_approval(verdict)` が真（`automatic`・`unset`）のときだけ、`is_outside, versions = _outside(hub, pull, pair.base)` と展開する。`outside` は `is_outside` と同じ値にする。`versions` は `_Held.versions` に入れる。`needs_approval(verdict)` が偽（`unknown`・`manual`・`not_production`）なら `_outside` を呼ばない（照会を増やさない）
  - 事後条件: `_Held.confirmed` は、`_approval_of` が返した担い手 `approved_by` があるとき（初めの判定で承認の証跡を確かめたとき）だけ真にする
  - 事後条件: merge queue のマージ先でも、`outside` が真なら承認を省いてキューへ足す。キューの検査の構成は読まない（設計文書の決定 3）
  - 事後条件: `outside` が真でも、`_approval_of` の `ci_plan.bound_of`・`ci_plan.bound_check`・`trail.cd_now`・`trail.cd_mvv_stale` と、そのための `hub.comments` の読み取りはこれまでどおり行う。省くのは `_approved_by` の中の承認の証跡の探索（`_approval`）だけで、`needs_approval(verdict, outside)` が偽のときに起きる。`_approval_of` は判定の値（`unknown`・`manual`・`not_production` を含む）と `outside` によらず、これまでどおり呼ぶ。承認の後に設定が `manual` へ変わった PR を、古い `--approved-config` でマージさせないためである（`ci_plan.bound_check` が `approval_stale` で止める）
  - 事後条件: `--match-head-commit` は、初めに読んだ PR の head と前方一致で照らすことだけに使う。照らして通ったら、`expect_head` には初めに読んだ完全な SHA（`pull.head_sha`）を使う。短い値を送信時の期待 SHA に使うと、照らした後に同じ短い SHA で始まる別のコミットへ PR が更新されたときに、そのコミットをマージしてしまうためである
  - 事後条件: `outside` が真なら、通常のマージでも `strict` の早送りでも、送信の直前の確かめで設定の blob が初めと同じでも `_Rejudge` を呼ぶ。blob が同じでも、待つ間に設定が変わって元へ戻ると、その間の版で工程の PR に当たることがあるためである。通常のマージは `MergeExpect` の `always` を真にし、`before_verify` に `rejudge.before_verify` を渡す。早送り（`ci_plan.strict_fast_forward`）は、呼ぶ条件に `rejudge.held.outside` を足し、`read_pair_of` の前に `rejudge.before_verify()` を呼んで、返ったコミットの本文を `read_pair_of` の同じ照会に並べる
  - 事後条件: `outside` が偽なら、`before_verify` を渡さない（既定の空の並び）。承認を省かない送信の照会は、これまでと同じである
- `_Rejudge.before_verify`
  - 事後条件: `self.held.outside` が偽なら、履歴を読まずに空の並びを返す
  - 事後条件: `self.held.outside` が真なら、`versions_since(hub, base_ref, created_at, self.held.versions)` を 1 回だけ呼び、結果（`Since` か None）を保持して `Since.commits` を返す（None なら空の並び）。`self.held.versions` が None（初めの判定で履歴を読めなかった）なら、履歴を読まずに None を保持する。同じ送信で 2 回目に呼ばれたら（マージキューのマージ先で、直接のマージを断られた後に確かめの照会をもう一度打つとき）、保持した結果のコミットを返し、履歴と本文を読み直さない
  - 事後条件: 確かめの照会に並べる本文は、`github.graphql-batch`（100 件）までにする。`Since.commits` がこれを超えたら、新しい側の 100 件を返し、残りの古い側の本文は確かめの照会より前に `hub.files_at` で読んで保持する（`files_at` は 100 件ごとに 1 回照会する）。`files_at` が読めなかったコミットの本文は None（読めない版）として保持し、送信の直前には読み直さない。上限を置くのは、初めの判定で本文を読めなかったコミット（`held.unread`）が多いと、`Since.commits` が最大 5,000 件になり、それを 1 回の確かめの照会に並べると、GitHub が照会を打ち切り（2026-12-03 の測定では 1,000 件で約 11 秒後に HTTP 502）、新しい更新が無くても送れなくなるためである（MVV バージョン 11 の Value 2）。コミットの本文はコミットの ID で決まり変わらないので、確かめの照会より前に読んでも判定は変わらない。マージ先・先端・head の照合は、これまでどおり最後の確かめの照会の応答で行う
  - 事後条件: `strict` の早送りでは、並べる件数を `github.graphql-batch` でなく `release_config.pair_room()`（`branch_file_with` の最初の要求の上限から、設定の 1 件と `read_pair` の既存の選択を除いた数）にする（引数 `room`）。読み直しの照会は設定と既存の選択も同じ要求に載せるので、100 件を並べると超えた分が PR とマージ先を確かめた後の要求へ回るためである
  - 事後条件: 確かめの照会で並べて読めた本文は、`__call__` が古い側の本文の後ろへ引き継ぐ。以後の `before_verify` は、その照会で誤りのために読めなかったバージョン（`Verified.unread`）のコミットだけを返す。読めなかったバージョンは、誤りの `path` がそのバージョンの別名を指すもの（`v1` だけでなく `v1.file` や `v1.file.object.text` も含む。GraphQL は子の取得に失敗しても親の節点を返すことがあるため）と、節点が null のものである。誤りの `path` は `partial_repo` が応答に残す（`github_merge.UNREAD_KEY`）。直接のマージを GitHub が 405 で断ってキューへ切り替えたとき、2 回目の確かめの照会に読めた本文を並べ直さず、一時的に読めなかったバージョンだけを確かめ直すためである。読めた本文はコミットの ID で決まるので、引き継いでも判定は変わらない。誤りの無い `file: null`（ファイルが無いバージョン）は読めたものとして扱う。2 回目の照会でも読めなかったバージョンは、読めない版として判定に数える。PR とマージ先の照合は、2 回目の確かめの照会の応答でこれまでどおり行う
- `_Rejudge.__call__`
  - 下の事後条件の `again` は、読み直した設定で判定し直した判定の値である。`needs_approval(again)` は、`outside` を偽として呼んだ結果を指す
  - 事後条件（今の設定だけでの照合）: `needs_approval(again)` が真で、`self.held.outside` が真なら、送信の直前に `outside` を求め直す。最初に、読み直した設定（`now`）だけで `process_pulls.judge` を呼ぶ（`history` は None を返す）。`before_verify` が保持した `Since` が None（履歴を読めなかった）でも呼ぶ。今の設定で head が工程の名前に合えば `PROCESS` になるので、証跡は探さず、マージも送らずに `TARGET_MOVED`（「送信の直前の判定で承認が要ると分かった。判定からやり直す」）を返す。履歴を読めなくても、今の設定だけで工程の PR と決まる場合は承認を省かないためである（要求仕様の受け入れ条件 3 の例外 2）。たとえば、初めの判定では工程の外だった PR が、待つ間に設定のリリースブランチの書式が head に合う形へ変わり、送信の直前の履歴だけを読めなかったときに当たる。この照合は、次の先端の照合より先に行う
  - 事後条件（先端の照合）: 今の設定だけでは工程の PR と決まらず、`Since` があり、`Since.tip` が最終確認で読んだ `now.tip` と違えば、送らずに `TARGET_MOVED`（「マージ先が履歴を読んだ後に更新された。判定からやり直す」）を返す。履歴を読んだ後にマージ先が更新され、その間の版で head が工程の名前に合うようになったかを確かめられないためである
  - 事後条件（履歴での見分け）: `Since.tip` と最終確認で読んだ `now.tip` が一致したら、読み取った設定の版をつないで工程の PR かを判定する。つなぐ順は、`Since.texts`、`before_verify` が確かめの照会より前に読んだ本文、`extra`（確かめの照会に並べて読んだ本文）である。`unread` の位置の版は読めない版（None）として数える。`Since` が None なら、版の並びも None として判定する。`OUTSIDE` か `UNDECIDED` なら、承認を省いて送る（設計文書の決定 5）。`PROCESS`（工程の PR）に変わったときは、証跡は探さず、マージも送らずに、`TARGET_MOVED`（「送信の直前の判定で承認が要ると分かった。判定からやり直す」）を返す。証跡の探索（`_approval`）は利用者とコメントの照会を打つので、確かめの照会の後に呼ぶと、その間に PR のマージ先が変わっても確かめないまま送ってしまうためである。打ち直すと、初めの判定が更新された履歴で `PROCESS` になり、これまでどおり証跡を探して、無ければ `--production-gate` の形で終える
  - 事後条件（キューにある項目の扱い）: 上の 3 つの事後条件のどの `TARGET_MOVED` でも、`_Rejudge` は停止の結果に、キューの項目を残すかを確かめる関数（`MergeOutcome.keep_queue`。`_Rejudge._approved_entry(now)` が作る）を添える。`GitHub._verify_before_send`（`github_queue.release_stopped`）は、PR がキューにあるときだけ、確かめの照会で読んだ項目の追加時刻（`mergeQueueEntry.enqueuedAt`）を渡して呼ぶ。`keep_queue` が真なら、項目を外さずにこの送信だけを止める。偽か、証跡を読めなければ外す
    - `keep_queue` が真になるのは、その追加時刻の項目に結び付いた承認が、今の HEAD・マージ先と、最終確認で読んだ設定のバージョン（`now.oid`）で有効なときだけである。照合はキューの検査（`ndf ci queue-check`）と同じ `ci_queue.entry_approved` で行う。結び付けを書いた write 以上のアカウントを特定し、そのアカウントの提示と回答で照らすので、`ndf ci merge` を別のアカウントで打ち直しても結果は変わらない（MVV バージョン 11 の Value 3）。結び付けの無い項目と、以前の設定に対する承認の項目は外す
    - 別の実行が有効な承認で入れた項目まで取り消すと、すでに消化したキューの待ち時間を失い、入れ直した順番から待ち直すことになるので残す（MVV バージョン 11 の Value 5）
    - 外すときは、承認を読む間に同じ PR が入れ直されていないかを確かめるため、`github_queue.dequeue` に読んだ追加時刻を渡し、今の項目の追加時刻が同じときだけ外す。`keep_queue` が無い停止は、間に照会を挟まないので、これまでどおりノード ID で外す
    - コメントの一覧は、提示に結び付いたマージで `__call__` が読み直した一覧があれば、それを使い、読み直さない
  - 事後条件: `needs_approval(again)` が偽（`unknown`・`manual`・`not_production` に変わった）なら、承認を求めない
  - 事後条件: `self.held.outside` が偽で、`self.held.confirmed` が真（初めの判定で証跡を確かめた）なら、これまでどおり `needs_approval(again)` で決める。送信の直前に承認を省く側へは変えない。`needs_approval(again)` が偽（`unknown` などに変わった）なら、確かめた証跡のまま送り、`approved_by` には初めに確かめた担い手を残す（だれの承認で進めたかを結果から追えるようにする。MVV バージョン 11 の Value 15）。真なら、これまでどおり証跡を探し直し、無ければ `_REJUDGED` で止まる
  - 事後条件: `self.held.outside` も `self.held.confirmed` も偽（初めの判定が `unknown`・`manual`・`not_production` で、証跡を探さなかった）で、`needs_approval(again)` が真（待つ間に `automatic`・`unset` へ変わった）なら、証跡は探さず、マージも送らずに、`TARGET_MOVED`（「送信の直前の判定で承認が要ると分かった。判定からやり直す」）を返す。これまでは、この場合も判定し直しの中で証跡を探し、見つかれば送っていた。この場合は、初めの判定が `unknown`・`manual`・`not_production` だったので `_outside` を呼んでおらず、工程の PR かをまだ見分けていない。そのため、判定からやり直し、やり直した初めの判定で見分けと証跡の確かめを行う。`needs_approval(again)` が偽なら、これまでどおり承認を求めずに送る
  - 事後条件: 承認に結び付いたマージ（`self.held.bound` がある）は、上のどの経路でも、判定し直しの前にこれまでどおりコメントの一覧を読み直し（`hub.comments`）、`ci_plan.bound_void_detail` で回答が今も有効かを照らす。取り消された回答なら `approval_stale` で止まる（設計文書の決定 5 の「変えないもの」）。`--approved-config` の本文との照らし合わせも、これまでどおり最初に行う
  - 副作用: 承認を省いた経路で足す処理（履歴の照合と見分け）は照会しない。履歴は `before_verify` が、本文は確かめの照会が読んだものを使う。次の 2 つの照会は、これまでどおり残す。1 つ目は、承認に結び付いたマージのコメントの一覧の読み直しである。2 つ目は、初めに証跡を確かめた PR が送信の直前にも承認の要る値のときの、証跡の探し直しである。どちらもこれまでの判定し直しが確かめの照会の後に打っていた照会で、承認を省く経路だけが新たに足すものではない
  - 副作用（キューにある項目を残すかの確かめ）: PR がキューに無い停止では、照会を増やさない。PR がキューにある停止では、次の照会を足す。コメントの一覧（`hub.comments`）は 1 ページ 100 件で、最大 50 ページ（`github.list-pages`）を読む。提示に結び付いたマージで `__call__` が読んだ一覧があれば、それを使い、この読み取りは打たない。結び付け・提示・回答の書き手のうち、権限をまだ読んでいない書き手 1 人につき、権限の照会を最大 1 回打つ（`hub.trusts`。読んだ権限は `GitHub` が保持して再利用する）
    - 承認を確かめられた経路: 上の照会だけを打ち、外す要求は送らない。これまでの外す要求（GraphQL の変更 1 回）は減る
    - 確かめられずに外す経路: 上の照会に加え、追加時刻を照らす照会 1 回と外す要求 1 回を打つ。これまでの外す要求 1 回だけと比べ、コメントの取得が最大 50 回、権限の照会が未確認の書き手 1 人につき最大 1 回、追加時刻を照らす照会が 1 回増える
    - 費用を足す理由と代わりの案: 証跡を読まずに常に外す（これまでの振る舞い）と、別の実行が有効な承認で入れた項目の順番を失う（MVV バージョン 11 の Value 5）。足すのはキューにある PR の停止だけで、キューに無い PR と送信できた PR の費用は変わらない

#### 送信の直前に読む履歴

承認を省く送信では、送信の直前の確かめの照会より前に、初めの判定で読んだ最も新しい更新の項目より後の更新履歴だけを読む。初めの判定の後に増えた版だけを足せば、PR を開いてからの版がそろうためである。起点はコミットではなく項目の ID で照らす。先端が同じコミットへ戻る更新（A → B → A）でも、途中の版を読み落とさないためである。前回の項目が一覧から消えていたときも、同じ 1 回の読み取りで PR の作成時刻まで遡り、読んだページを読み直さない（`versions_since`）。

履歴の読み取りは、マージ先の先端が初めの判定と同じでも省かない。先端が A → B → A と動くと、先端も設定の blob も初めと同じになり、確かめの照会の応答からは途中の版 B を見分けられないためである。GitHub の GraphQL にはブランチの更新履歴（Activity API）に当たる項目が無いので、この読み取りは確かめの照会にまとめられない。

代わりに、履歴を確かめの照会より前に読むことで、ほかの照会を確かめの照会にまとめる。

- 差分のコミットの設定の本文は、確かめの照会に別名を付けた `object(oid:)` の `file(path:)` として並べ、同じ 1 回で読む（`FILES_AT` の並び）。並べるのは `github.graphql-batch`（100 件）までで、超えた古い側の本文は確かめの照会より前に `files_at` で 100 件ずつ読む（`_Rejudge.before_verify`）
- 確かめの照会の応答のマージ先の先端が、読んだ履歴の最も新しい更新後のコミット（`Since.tip`）と同じなら、履歴が今の先端までつながっていると分かる。違えば、履歴を読んだ後にマージ先が更新されたので、送らずに `TARGET_MOVED` を返す
- 判定し直しは、確かめの照会の応答だけで行い、確かめの照会から送信までの間に照会を挟まない。そのため、PR のマージ先・head・ベースリポジトリをこれまでの確かめで照らした後に変わる幅は、これまでのマージと同じである。確かめの照会をもう一度打つ必要は無い

承認を省く通常のマージ 1 件あたりの照会の差は、経路ごとに次のとおりである。省ける照会は、`_approved_by` の中の承認の証跡の探索（`_approval`）である。

| 経路 | 足す照会 | 省ける照会 |
| --- | --- | --- |
| 初めの判定 | 更新履歴を 1 ページあたり 1 回（最大 `github.list-pages` 回）。PR を開いてからマージ先が更新されていれば、設定の本文の照会を足す（`files_at`。多くは 1 回。回数の数え方は「GitHub から読む値」の `GitHub.files_at`）。今の設定だけで工程の PR と決まれば 0 回 | 証跡の探索の、PR のコメント一覧の 1 ページあたり 1 回（`--approved-config` などの照らし合わせで同じ一覧を既に読んでいれば 0 回）と、書き手の権限の照会（マーカーを持つコメントの書き手が `MEMBER`・`COLLABORATOR` のとき 1 人あたり 1 回） |
| 送信の直前（通常のマージ・マージキューのマージ先へのキューの追加） | 初めの判定の後の更新履歴を 1 ページあたり 1 回（多くは 1 回、最大 `github.list-pages` 回）。設定の本文は既存の確かめの照会に並べるので 0 回。並べるのは `github.graphql-batch`（100 件）までで、初めの判定で本文を読めなかったコミットが多く 100 件を超えたときだけ、超えた分を `files_at` で 100 件ごとに 1 回読む（最大 5,000 件で 49 回） | 無し |
| 送信の直前（`strict` の早送り） | 同上。設定の本文は既存の読み直しの照会（`read_pair_of`）に並べるので 0 回（100 件を超えた分は同上） | 無し |
| 承認を省かない送信（工程の PR・`unknown`・`manual`・`not_production`） | 0 回 | 無し |

初めの判定の見分けが `UNDECIDED` になる経路は 2 つあり、送信の直前の照会が違う。

- 履歴を取得できない（`config_versions` が None を返し、`_Held.versions` が None になる）。送信の直前の `before_verify` は履歴を読まない
- 履歴は取得できたが、その中に読めない設定の版がある（`config_versions` は `Versions` を返し、`classify` が読めない版のために `UNDECIDED` を返す）。`_Held.versions` は None でないので、送信の直前の `before_verify` は、これまでどおり初めに読んだ最も新しい更新の項目を起点に差分を読む。読めない版があっても、待つ間に足された版で head が決まりに合えば工程の PR に変わるので、この照会は省かない

利用者の照会（`viewer`）は省ける照会に数えない。初めの判定で設定と PR を読む照会（`read_pair`）が同じ要求で `viewer` を読み、証跡の探索はその値を使うので、承認を求める経路でも利用者の照会を別に打たないためである。

PR を開いてからマージ先が更新されていない工程の外の PR では、マージを試みる 1 回あたり、GitHub への要求が差し引き 1 回増える。コメント一覧が 1 ページで、書き手の権限の照会が要らない場合の内訳は次のとおりである。

| 照会 | 承認を求めていたとき | 承認を省くとき |
| --- | --- | --- |
| 初めの判定の更新履歴（Activity API） | 0 回 | 1 回 |
| 初めの判定の設定の本文（`files_at`） | 0 回 | 0 回（PR を開いてからの版が今の設定だけ） |
| 送信の直前の更新履歴（Activity API） | 0 回 | 1 回 |
| 証跡の探索のコメント一覧 | 1 回 | 0 回 |
| 合計 | 1 回 | 2 回 |

増える 1 回は受け入れる。承認を省けるかを決めるには、PR を開いてからの設定の版を確かめる必要がある。送信の直前の 1 回は、先端が A → B → A と動いた場合の途中の版 B を見落とさないために要る（「送信の直前に読む履歴」）。どちらも GraphQL の照会にはまとめられない（MVV バージョン 11 の Value 2「費用が増える仕組みを足すときは、その理由と代わりの案が示される」。代わりの案は下の表で比べた）。

1 つ目の経路で払う照会は、取得できない理由で次のように分かれる。この表は、上の表の「初めの判定」の行のうち、`config_versions` が None を返す場合を分けたものである。

| 履歴を判定に使えない理由 | 初めの判定で払う Activity API の照会 | 送信の直前 |
| --- | --- | --- |
| 最初のページの取得が失敗する（通信・権限） | 1 回 | 履歴を読まない（`held.versions` が None なので `before_verify` は照会しない） |
| 履歴に抜けがある | 抜けを見つけたページまで（`effective_commits` は抜けを見つけた時点で None を返し、後のページを取得しない） | 同上 |
| PR の作成時刻より前の更新に当たらないまま一覧が終わる・ページの上限に達する | 最大 `github.list-pages` 回（最悪の場合） | 同上 |

2 つ目の経路（取得した履歴に読めない設定の版がある）の照会は、取得できた通常の場合と同じである。初めの判定で Activity API を作成時刻まで遡ったページ数（最大 `github.list-pages` 回）と、設定の本文の照会（`files_at`。回数の数え方は「GitHub から読む値」の `GitHub.files_at`）を払う。送信の直前には差分の Activity API を多くは 1 回、最大 `github.list-pages` 回払い、差分の本文は確かめの照会に並べるので 0 回である（上の表の「送信の直前」の行）。

1 つ目の経路の最悪の場合は、PR を開いてからマージ先の更新がページの上限を超えるほど多いか、保存期間を過ぎて作成時刻まで遡れない PR である。この場合、マージを試みるたびに Activity API を最大 `github.list-pages` 回払い、結果は承認を省く（`UNDECIDED`）。費用を抑える案を次のとおり比べた（MVV バージョン 11 の Value 2）。

| 案 | 判定に使えない履歴の照会 | 判定への影響 | 採否 |
| --- | --- | --- | --- |
| 上限まで読み、履歴を取得できなければ（`config_versions` が None）送信の直前は読まない | 初めの判定で最大 `github.list-pages` 回、送信の直前は 0 回 | 上限の内で作成時刻まで遡れる PR は、古い設定の版まで照らせる | 採る。同じ試行の中では読んだ結果を使い回し、送信の直前に読み直さない |
| 履歴の読み取りに `github.list-pages` より小さい専用の上限を設ける | 専用の上限まで | 上限を超える PR が `UNDECIDED` になり、書式を変える前に工程が開いた版上げの PR を工程の外として通す範囲が広がる | 採らない。費用は減るが、古い版で工程の PR と決まるはずの PR を承認なしで通す範囲が広がり、決定 1 の目的に反する |
| 判定に使えなかった結果を PR ごとに保存し、次の試行で読み直さない | 2 回目以降の試行は 0 回 | 保存した後に履歴が読めるようになっても（一時的な失敗が直っても）判定に使えない。保存先と消す時点が要る | 採らない。読めない理由の多くは一時的な失敗で、次の試行で読み直す方が判定に使える。保存先を足すと、端末ごとに結果が分かれる（Value 3） |

工程の外の PR は、これまで証跡を探して見つからず、`--production-gate` の形で止まっていた。承認を得た後の打ち直しでも、同じ証跡の探索がもう 1 回あった。この設計では、承認を省くことで、その止まりと打ち直しの 2 回目の照会も無くなる。

| 案 | 送信の直前に足す照会 | 採否 |
| --- | --- | --- |
| PR を開いた時点までの履歴を毎回読み直す | Activity API を、PR を開いてからの更新の数に応じて最大 `github.list-pages` 回、設定の本文を最大 1 回 | 採らない。初めの判定と同じ照会を繰り返すだけで、確かめられる範囲は差分の案と同じである |
| 差分を読み、前回の項目まで遡れなければ `config_versions` で全件を読み直す | 差分の読み取りに加え、切り替えのたびに同じ先頭のページから最大 `github.list-pages` 回 | 採らない。取得済みのページを読み直すだけで、確かめられる範囲は次の案と同じである |
| 確かめの照会の後に履歴と本文を読み、確かめの照会をもう一度打って、マージ先などが変わっていないかを確かめる（この設計の前の版） | Activity API を多くは 1 回、設定の本文を 0 回か 1 回、確かめの照会をもう 1 回 | 採らない。履歴を確かめの照会より前に読めば、本文と先端の照合を既存の確かめの照会にまとめられ、確かめられる範囲は同じである |
| マージ先の先端が初めの判定と同じなら履歴を読まない | 先端が同じなら 0 回 | 採らない。先端が A → B → A と動いたときに、途中の版 B を読み落とす |
| 確かめの照会より前に、初めに読んだ最も新しい更新の項目か、PR の作成時刻より前の項目の、先に当たった方を起点にして 1 回だけ読む | 多くは Activity API 1 回。設定の本文と先端の照合は既存の確かめの照会にまとめる | 採る。安全性は同じで照会が最も少ない（MVV バージョン 11 の Value 2「費用が増える仕組みを足すときは、その理由と代わりの案が示される」） |

採らなかった案: 承認を省くのを、マージ先を送信の時点で固定できる経路に限る。GitHub のマージの要求（REST の merge・GraphQL の `mergePullRequest`・`enqueuePullRequest`）には、マージ先を固定する引数が無いので、限ると承認を省ける経路が無くなる。

#### 確かめの照会で版の本文だけが読めないとき

確かめの照会に並べた版の本文の一部だけに GitHub が誤りを返しても、照合に要る項目を読めていれば、マージを止めずに判定する。旧設定の版 1 件の取得の誤りが再発するたびに、工程の外の PR が送信の前に止まるのを防ぐためである（MVV バージョン 11 の Value 5）。これまでの確かめの照会は `GitHub.repository` で打ち、`NOT_FOUND` 以外の誤りがあれば送出していた。この設計では、通常のマージ・マージキューのマージ先へのキューの追加（`verified_of`）と、`strict` の早送り（`read_pair_of`）の 3 つの経路で、次のように扱う。

| 誤りの返り方 | 扱い |
| --- | --- |
| 誤りの `path`（`GitHubError.paths`）がすべて並べた版の本文の別名を指し、照合に要る項目（PR のマージ先・head・ベースリポジトリ、マージ先の先端、今の設定の本文と blob。早送りでは `read_pair_of` が読む 2 つの設定と先端）が応答の `data`（`GitHubError.partial`）にそろっている | その `data` から確かめの結果を作り、これまでどおり照合する。誤りが指した版の本文は None（読めない版）にし、ほかの版の本文と合わせて `process_pulls.judge` で判定する。読めた版で工程の PR と分かれば `TARGET_MOVED` で止まる。読めない版のために工程の PR と決められなければ、決定 5 のとおり `UNDECIDED` で承認を求めずに送る |
| 誤りが `path` を持たない・版の本文の別名以外を指す・照合に要る項目が欠ける・応答に `data` が無い | これまでどおり送出し、送らずに止まる。照合できないまま送らないためである |

今の設定の項目は、「欠けている」と「ファイルが無い」を分ける。応答の `file` が null なら、設定のファイルが無いという値なのでそろっているとする。`file` のキーが無い、または blob の oid か本文のキーが無いなら、項目が欠けているので止める。PR などほかの照合の項目も、値が null でもキーがあれば応答に含まれたとみなし、キーが無ければ止める（`github_merge.partial_repo` の `required`）。欠けた項目を「ファイルが無い」と取り違えると、設定を読めない判定（`unknown`）として承認を求めずに送ってしまうためである。

送信の直前の最終確認では、バージョンを並べるかによらず、`GitHub.graphql` に `every_error` を渡し、`NOT_FOUND` の誤りも送出させて、その位置を `GitHubError.paths` に載せる。最終確認は、通常のマージとキューへの追加の確かめの照会（`_verify_read`）と、早送りの読み直し（`read_pair_of` の `every_error`）である。これまでの `GitHub.graphql` は、`NOT_FOUND` だけの誤りなら応答をそのまま返し、ほかの誤りと混ざると `NOT_FOUND` の位置を捨てていた。そのままでは、今の設定の取得が `NOT_FOUND` になって返った `file: null` を、誤りの無い「ファイルが無い」応答と見分けられない。履歴の差分が空のときや、キューへ切り替えた 2 回目の照会で並べるバージョンが無いときも同じなので、件数で分けない。最終確認でない照会は、これまでどおり `NOT_FOUND` を読めた分として扱う。

最終確認の照会が上の表の 2 行目に当たり送出するときも、同じ部分応答（`GitHubError.partial`）で PR がキューにあると分かれば、キューから外してから送出する（`github_queue.leave_unverified`）。今の設定を読めないと承認の要否を確かめられないので、項目を残すかの確かめ（`keep_queue`）は行わない。外せたか外せなかったかは、送出する誤りの文面に添えて報告する。外さないと、`ndf ci merge` は止まっても、承認を確かめていない項目を GitHub が本番ブランチへマージできるためである。

版の本文を読めなかった場合も、照会を打ち直さない。照合はこの応答の値で行うので、確かめの照会から送信までの間に照会を挟まないことは変わらない。

### 処理の手順

`_invalid_args` が止める組み合わせ（足すもの）:

| 条件 | 結果 |
| --- | --- |
| `--pr-head` と `--branch` か `--pr` を同時に渡した | `invalid`（「--pr-head は --branch・--pr と同時に使えない」） |
| `--pr-head` の値に `:` がある（`<所有者>:<ブランチ>`） | `invalid`（「フォークの PR は `--repo <所有者>/<リポジトリ> --pr <番号>` で指定する（URL しか分からないときは、URL の所有者・リポジトリ・末尾の番号を使う）」） |
| `--match-head-commit` を `--pr` も `--pr-head` も無しで渡した | `invalid` |
| `--match-head-commit` が 7〜40 桁の 16 進でない | `invalid` |
| `--branch`・`--pr`・`--pr-head` のどれも無い | `invalid`（これまでの「--branch か --pr のどちらか」に `--pr-head` を足す） |

`_merge` の承認の要否（設計文書の「判定の値ごとの扱い」を関数へ下ろしたもの）:

| 判定の値 | `_outside` | `outside` | 承認 |
| --- | --- | --- | --- |
| `automatic`・`unset` | 真（工程の外・決められない） | 真 | 求めない |
| `automatic`・`unset` | 偽（工程の PR） | 偽 | 証跡を求める |
| `unknown` | 呼ばない | 偽 | 求めない（これまでは証跡を求めていた。設計文書の決定 5） |
| `manual`・`not_production` | 呼ばない | 偽 | 求めない |

`_head_target` の候補の数え方:

| 開いた PR の候補（head のブランチ名が `--pr-head` と同じもの。フォークを含む） | 結果 |
| --- | --- |
| 同じリポジトリの PR が 1 件だけ | その PR を返す |
| 0 件 | 止まる（「開いた PR が無い」） |
| 2 件以上（同じリポジトリの PR が 2 件、同じリポジトリとフォークに 1 件ずつ、など） | 止まる（「2 件以上ある。`--repo <所有者>/<リポジトリ> --pr <番号>` で打ち直す」） |
| フォークの PR が 1 件だけ | 止まる（「フォークの PR は `--repo <所有者>/<リポジトリ> --pr <番号>` で指定する」） |

これまでどおり、`--pr` は番号（整数）だけを受け、URL は受けない。この設計では、`ndf ci merge` 自身が出す打ち直しの案内を次の形にする。案内は、入力の検査（`_invalid_args`）と候補の検索（`_head_target`）のどちらでも、`--repo <所有者>/<リポジトリ> --pr <番号>` の形の例を示し、PR の URL しか分からないときは URL の `<所有者>/<リポジトリ>` と末尾の番号を使うよう添える（例: `https://github.com/devbasex/ai-plugins/pull/5085` なら `--repo devbasex/ai-plugins --pr 5085`）。

hook が止める `gh pr merge <ブランチ名>` に書かれたブランチ名は、同じリポジトリのブランチかフォークのブランチかを区別しない。hook はこの名前を `--pr-head` に写して案内する。フォークの候補を数えずに 1 件と決めると、フォークから作業する利用者が案内どおりに打ったときに、同じリポジトリの同じ名前のブランチから開かれた別の PR をマージしてしまう。そのため、候補はフォークを含めて数え、一意に決まらなければ `--repo <所有者>/<リポジトリ> --pr <番号>` で打ち直すよう求める。

この設計では、`ndf ci merge` を含め NDF が GitHub の API に使う資格情報を、環境変数 `GH_TOKEN`・`GITHUB_TOKEN` が無ければ `gh auth token --hostname github.com` で取る（`ndf.adapters.github.token`）。これまでは `--hostname` を付けずに `gh auth token` を打っていた。`GH_HOST` が別のホストを指していると、そのホストの資格情報が返り、NDF がそれを github.com へ送ってしまう。

`--hostname` を渡すために、毎日の最新の CLI の照らし合わせ（`scripts/plugin-deps.py cli-help`）の見本へ `gh auth token --help` を足す。見本には、`src/ndf` が GitHub CLI に渡すサブコマンドとフラグをすべて含める決まり（`scripts/tests/test_plugin_deps.py` の I12）がある。この見本で、照らし合わせが 1 回の実行で起動する GitHub CLI は 5 回から 6 回に増える。増えるのは、ネットワークも API も使わない `--help` の表示 1 回である。見本はすべて 1 つのコンテナの中で続けて打つので、コンテナの起動の回数は変わらない。比べた案は次のとおりで、照らし合わせで引数を確かめられる案のうち、照らし合わせの決まりを変えずに済む見本の追加を選んだ。

| 案 | GitHub CLI の起動 | 採るか |
| --- | --- | --- |
| `auth token --help` の見本を足す | 6 回 | 採る |
| `--hostname` を渡さず、`gh auth token` を打つときの環境変数に `GH_HOST=github.com` を指定する | 5 回 | 採らない。渡す引数は増えないが、`auth token` が接続先を `GH_HOST` で決めることは `--help` の出力に現れず、照らし合わせで確かめられない。GitHub CLI のこの振る舞いが変わると、別のホストの資格情報を github.com へ送る誤りに気付けない |
| `auth --help` の見本を `auth token --help` に置き換え、子の見本に `--hostname` があることで `token` もあるとみなす | 5 回 | 採らない。I12 の決まり（サブコマンドは親の `--help` の見本で確かめる）と照らし合わせの読み方を変える必要がある。GitHub CLI が使う cobra では、無いサブコマンドに `--help` を付けた呼び出しが親のヘルプを出して成功で終わることがあり、子の見本だけでは `token` があることを確かめられない |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_head_target` | 開いた PR が無い | ブランチ名の誤り・PR が閉じた | `hub.open_pulls_of_head(args.pr_head, enough=2, base=args.base, forks=True)` | 止める | `precondition`（「<ブランチ> の開いた PR が無い。`--repo <所有者>/<リポジトリ> --pr <番号>` で打ち直す（URL しか分からないときは、URL の所有者・リポジトリ・末尾の番号を使う）」） | 再実行できる |
| `_head_target` | 候補が 2 件以上か、フォークの PR だけ | マージ先の違う PR が並ぶ・フォークにも同じ名前のブランチの PR がある | 同上 | 止める | `precondition`（「<ブランチ> の開いた PR を 1 つに決められない（フォークの PR を含む）。`--repo <所有者>/<リポジトリ> --pr <番号>` で打ち直す（URL しか分からないときは、URL の所有者・リポジトリ・末尾の番号を使う）」） | 番号を付けて再実行する |
| `_held_mismatch` | `--pr-head` で選んだ PR の head が `--reviewed` と違う | レビューの後に push された | `git.sha_matches` | 止める（`--pr` のときと同じ） | `refused`（「#<番号> の HEAD がレビューを経た HEAD <SHA> と違う」） | レビューし直して再実行する |
| `ci_plan.method_check` | `--method` が早送りの方式と違う | 規則の無い `strict` で、設定の `merge.commit` と違う方式を指定した | `method_check` | 止める | `refused`（「指定した方式 <method> では早送りできない。設定の方式は <merge.commit>」） | 方式を外すか設定の方式で再実行する |
| `_held_mismatch` | head が `--match-head-commit` と違う | 確かめた後に push された・古い SHA を渡した | `git.sha_matches` | 止める。マージキューの登録は外さない（期待 SHA を満たさない操作を、別に承認を得て登録済みのマージに作用させない） | `refused`（「#<番号> の HEAD が --match-head-commit <SHA> と違う」） | 新しい head を確かめて再実行する |
| `_outside` | 今の設定では head が工程の名前に合わず、履歴を読めない | `config_versions` が None | `process_pulls.judge` | 既定値で続ける（`UNDECIDED`。承認を求めない。設計文書の決定 5） | 承認を求めずにマージへ進む | — |
| `_Rejudge.__call__` | 履歴を読んだ後にマージ先が更新された | 確かめの照会の応答の先端が `Since.tip` と違う | `_Rejudge.__call__` | 止める | `TARGET_MOVED`（「判定からやり直す」） | 再実行できる |
| `verified_of`・`read_pair_of` | 確かめの照会で、並べた版の本文の一部だけに誤りが返った | 旧設定の版の取得の失敗（実行資源の上限など） | `GitHubError.paths`・`GitHubError.partial` | 照合に要る項目がそろっていれば、誤りが指した版を読めない版にして続ける。そろっていなければ、これまでどおり止める | 続けるときは、読めた版で工程の PR と分かれば `TARGET_MOVED`、決められなければ承認を求めずにマージへ進む。止めるときは、これまでの確かめの照会の失敗と同じ | 再実行できる |
| `_Rejudge.before_verify` | 100 件を超えた分の本文の照会の一部か全部が失敗した | 通信・5xx・上限など | `files_at` が返す読めなかったコミットの集合 | 読めなかったコミットを読めない版にして続ける。打ち直さない | 読めた版で工程の PR と分かれば `TARGET_MOVED`、決められなければ承認を求めずにマージへ進む | 再実行できる |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_merged` | これまでどおり `metrics.verdict` と、承認したときだけ `metrics.approved_by`。工程の外で承認を省いたマージは、`verdict` が `automatic`・`unset` で `approved_by` が無い結果として残る。`unknown` のマージも `approved_by` の無い結果として残る | 結果 JSON | token |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_head_target` | `GitHub.open_pulls_of_head`・`_open_pull` | `grep -n 'def _open_pull\|def open_pulls_of_head' plugins/ndf/src/ndf/ci_cli.py plugins/ndf/src/ndf/adapters/github.py` | `open_pulls_of_head` に `forks` を足して使う（これまではフォークの PR を除いていた。ほかの呼び手は既定の偽のまま）。`_open_pull` は最新の 1 件を採るので使えない。候補が 2 件そろうか一覧の終わりまでページを送るので、照会は 1 ページあたり 1 回、1 回の呼び出しで最大 `github.list-pages` 回になる（PR の番号で指定するこれまでの経路には無い照会） |
| `_outside` | `process_pulls.judge`・`release_config.config_versions` | 上の節 | 使う |
| `_Rejudge.before_verify`・確かめの照会に並べる本文 | `github_merge.verified_of`・`verify`・`VERIFY_QUERY`・`MERGE_QUEUE_VERIFY_QUERY`・`release_config.read_pair_of` | `grep -n 'def verify\|def verified_of\|VERIFY_QUERY' plugins/ndf/src/ndf/adapters/github_merge.py` | 使う。既存の確かめの照会に `FILES_AT` の別名の並びを `github.graphql-batch` 件まで足し、照会の回数を増やさない（超えた分だけ `files_at` で先に読む） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_merge` | head が `fix/typo` の PR を、`automatic` と `unset` で証跡なしにマージへ進める（受け入れ条件 4）。merge queue のマージ先でも、キューの検査の構成によらず承認を省いてキューへ足す | 短い `--match-head-commit` で照らして通ったときも、送信の期待 SHA は初めに読んだ完全な SHA | head が `sprint/`・`design/` で始まる PR、リリースブランチの書式に合う版上げの PR（例: `release/v11.2.2`）、設定のベースブランチ（`branches.base`）を head に持つ PR は、証跡が無ければ `--production-gate` の形で終える（受け入れ条件 5）。`unknown` のときは、証跡なしでマージへ進める（受け入れ条件 3）。履歴を読めないときは、今の設定で head が工程の名前に合うかで 2 つに分けて確かめる。合わない PR（例: `fix/typo`）は、証跡なしでマージへ進める（受け入れ条件 3）。合う PR（例: `sprint/5133-x`、今の書式に合う版上げの PR）は、履歴を読めなくても、証跡が無ければ `--production-gate` の形で終える（受け入れ条件 3 の例外 2）。`--approved-config` で承認した後にマージ先の設定が `manual` へ変わった PR は、`approval_stale` で止まる（照らし合わせを判定の値で飛ばさない） |
| `_Rejudge.__call__` | 設定が変わらなければ初めの判定のまま。初めの判定で設定を読んだ後に別の PR がマージされ、その更新も初めの判定の履歴で確かめていれば、送信の直前に差分が無くても `TARGET_MOVED` にせずに送る（`Versions.tip` が最も新しい更新の `after` であること）。承認を省く送信では、`before_verify` が読んだ差分のコミットの本文（確かめの照会に並べて読んだもの）を初めの版に足して見分け直す。再判定で工程の PR と分かれば、証跡を探さずに `TARGET_MOVED` で止まる。承認を省いた経路で `__call__` が足す見分けは照会しない（`_approval` を呼ばない） | 初めに承認を省いた PR は、待つ間に書式が head に合う形へ変われば `TARGET_MOVED` で止まる。待つ間に設定が変わって元の内容へ戻り blob が同じでも、通常のマージと `strict` の早送りの両方で判定し直し、その間の版で head が合えば `TARGET_MOVED` で止まる。初めに証跡を確かめた PR は、これまでどおり `_REJUDGED` で止まる。初めの判定が `manual` で証跡を探さなかった PR は、待つ間に設定が `automatic` へ変わると、証跡を探さず（`_approval` を呼ばず）に `TARGET_MOVED` で止まる。承認に結び付いたマージは、承認を省く経路でも、初めの判定の後に回答が取り消されていれば `approval_stale` で止まる（`hub.comments` と `bound_void_detail` を呼ぶ） | 旧書式の `release/v11.2.2` の PR を開いた後に書式を `rel-{version}` へ変えても、初めの判定でも判定し直しでも証跡を求める。判定し直しで履歴を読めず、読み直した設定でも head が工程の名前に合わなければ、承認を求めずに送る。初めの判定では工程の外で、送信の直前には読み直した設定で head が工程の名前に合い、送信の直前の履歴の読み取りだけが失敗したときは、証跡を探さずに `TARGET_MOVED` で止まる（受け入れ条件 3 の例外 2） |
| `_Rejudge.before_verify`・`verify` | 承認を省く送信では、確かめの照会の前に履歴の差分を 1 回読み、差分のコミットの本文を確かめの照会に並べて読む。確かめの照会は 1 回だけ打つ | 承認を省かない送信では、履歴を読まず、確かめの照会に本文を並べない。マージキューのマージ先で確かめの照会を 2 回打つときも、履歴は 1 回だけ読む | 履歴を読んだ後、確かめの照会までにマージ先が更新されれば、送らずに `TARGET_MOVED`。確かめの照会で PR のマージ先が変わっていれば、これまでどおり送らずに `TARGET_MOVED`。差分のコミットが 101 件なら、確かめの照会に並べるのは新しい側の 100 件で、残りの 1 件は確かめの照会より前に `files_at` で読む。確かめの照会で版の本文の 1 件だけに誤りが返り、照合に要る項目がそろっていれば、その版を読めない版にして判定し、ほかの版で工程の PR と分かれば `TARGET_MOVED`。誤りが照合に要る項目を指すか、`path` を持たなければ、送らずに止まる。通常のマージ・キューの追加・早送りの 3 つの経路で確かめる |
| `_head_target` | 同じリポジトリの開いた PR が 1 件なら、作業場所の `HEAD` によらずその PR の head でマージする | — | 0 件・2 件以上で止まる。同じリポジトリとフォークに同じ名前のブランチの PR が 1 件ずつあれば止まる。フォークの PR だけが 1 件なら止まる。止まるときの案内が `--repo <所有者>/<リポジトリ> --pr <番号>` の形で、URL を `--pr` に渡す例を示さない |
| `ci_plan.method_check` | `--method` が設定の `merge.commit` と同じなら早送りへ進む | `--method` が無ければこれまでどおり `merge.commit` で早送りする | 規則の無い `strict` で `--method` が `merge.commit` と違えば `refused` で止まり、早送りしない |
| `_held_mismatch`・`_before_reading` | `--match-head-commit` が head と同じなら進む | 短い SHA でも前方一致で進む | 違えば `refused`。キューに登録済みの PR でも `dequeue` を呼ばない。`--pr-head` と `--reviewed` を組で渡し、選んだ PR の head が `--reviewed` と違えば `refused` |
| `_invalid_args` | — | — | 上の「処理の手順」の各行 |

テストは GitHub の応答を差し替えて確かめ、子のプロセスを起動しない（設計文書の「テスト設計」の後の段落）。作業場所の `HEAD` と作業ツリーの設定を工程の PR に見える形にしても結果が変わらないことで、「作業場所で見分けない」を縛る（受け入れ条件 3）。

## hook の案内（`strict.py`・`env.json`・`guards.json`）

満たす決定: 決定 2・決定 5、受け入れ条件 1・2・3・6・7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `MergeCall` | `plugins/ndf/src/ndf/domains/hooks/strict_call.py` | 変更（`strict.py` から移す） | `repo: Optional[str]`、`repo_flag: bool = False`（`-R`・`--repo` に空でない値を書いたか。`GH_REPO` は数えない）、`host: Optional[str] = None`、`target: Optional[str] = None`、`match_head: Optional[str] = None`、`method: Optional[str] = None`、`unsupported: tuple[str, ...] = ()`、`extra: tuple[str, ...] = ()`、`unknown: int = 0`、`missing: tuple[str, ...] = ()`、`help: bool = False`、`body_text: bool = False`、`body_file: bool = False`、`body_file_unsure: bool = False` | `gh pr merge` の呼び出しの、マージ先・明示したホスト・対象（番号・URL・ブランチ名）・`--match-head-commit` の値・マージの方式（`merge`・`squash`・`rebase`）・`ndf ci merge` で表せない指定の名前を持つ。`extra` は、最初の位置引数（対象）の後ろに残った位置引数である。`unknown` は、`gh pr merge` に無い指定の数で、名前は持たない。`missing` は、値の要る指定のうち値が無いものの名前である。`help` はヘルプを表示するだけで終わるか、`body_text` は `-b`・`--body` を書いたか、`body_file` は `-F`・`--body-file` の有効な値が空でないと確定したか（GitHub CLI がファイルを読む）、`body_file_unsure` はその値がシェルの展開を含み、展開後に空かを確かめられないかである |
| `ShellContext` | `plugins/ndf/src/ndf/domains/hooks/strict.py` | 変更 | `gh_host: Optional[str] = None`・`added: bool = False` を足す | 文を打つ環境の `GH_HOST` を持つ。`added` は、文の前に外した包む語に、後ろのコマンドへ引数を足しうる語（`xargs`）があったかで、その文 1 つだけの値にする（文の語は包む語を外してから `_merge_call` へ渡すので、外した語の情報をここで渡す） |
| `check` | 同上 | 変更 | `check(raw_payload: object, root: str, gh_repo: Optional[str] = None, gh_host: Optional[str] = None) -> Optional[Verdict]` | hook の起動時の `GH_HOST` も受ける（`judge` が環境変数から渡す） |
| `_assigned` | 同上 | 変更（`_assigned_gh_repo` を改名） | `_assigned(words: List[str], name: str, current: Optional[str]) -> Optional[str]` | 語の並びの `<name>=<値>` の最後の値を返す。`GH_REPO` と `GH_HOST` に使う |
| `_moved` | 同上 | 変更 | 変えない | `export`・代入・`unset` で `GH_HOST` も移す |
| `_first_denial` | 同上 | 変更 | 変えない | 文の前の一時的な代入で `GH_HOST` も移す |
| `_merge_call`・`_parse_merge` | 同上（`_parse_merge` は `plugins/ndf/src/ndf/domains/hooks/strict_call.py`） | 変更・新設 | `_merge_call(words: List[str], gh_repo: Optional[str] = None) -> Optional[MergeCall]`（変えない）、`_parse_merge(args: List[str], gh_repo: Optional[str], added: bool) -> Optional[MergeCall]` | `_merge_call` は前に付く代入・制御構文の語・包む語を外し、`gh` の後ろの語を `_parse_merge` に渡す。`added` は、外した包む語に、後ろのコマンドへ引数を足しうる語（`xargs`）があったかである。`_parse_merge` は次のとおり読む。値を取る引数（`-A`・`--author-email`・`-b`・`--body`・`-F`・`--body-file`・`-t`・`--subject`・`--match-head-commit`・`-R`・`--repo`）の値を対象と取り違えずに読み、上の項目を埋める。名前が `_KNOWN_FLAGS` に無い指定は、値によらず `unknown` に数え、ほかの項目には入れない。値を取る引数が末尾にあり値が無ければ、値を空の文字列にせず `missing` に入れる。`-m`・`-s`・`-r` は方式の長い名前に変えて読む。短い指定の連なりは pflag の `parseSingleShortArg` と同じ規則で読む。字の直後が `=` で後ろに字があれば、その後ろを値にする（`-s=true`）。値を取らない指定は次の字へ進むので、`-s=` の `=` は未知の指定になる。値を取る指定は後ろの字を値にするので、`-R=` の値は空ではなく `=` になり、`GH_REPO` へは戻さない（[pflag の短い指定の値の処理](https://github.com/spf13/pflag/blob/v1.1.0/flag.go#L1101-L1125)）。GitHub CLI は `--help` を真偽値の指定として定義し、`-h` を定義しない（[GitHub CLI のヘルプ指定](https://github.com/cli/cli/blob/v2.106.0/pkg/cmd/root/root.go#L95-L98)）。pflag は定義の無い `-h` に達した時点でヘルプを表示して読み取りを終えるので、`-h` は出現した位置で `help` を真にし、後ろの語を読まない（後の `--help=false` や `-h=false` で取り消さない）。`--help` は真偽値として後の値を有効にし、有効な値が真なら `help` を真にする。値を取らない指定の値は、出現ごとに pflag と同じ規則で読む。真と読むのは、値の無い形と `=1`・`=t`・`=T`・`=true`・`=TRUE`・`=True` である。偽と読むのは `=0`・`=f`・`=F`・`=false`・`=FALSE`・`=False` である。どちらとも読めない値（`--squash=on`）は、pflag がその場で引数の誤りを返す（[pflag v1.1.0 の真偽値の処理](https://github.com/spf13/pflag/blob/v1.1.0/bool.go#L28-L35)）。後に正しい値を書いても誤りは消えないので、この指定を `invalid` に入れ、後の指定で上書きしない。値にシェルが展開する字（`$`・`` ` ``・`{`・`}`・`*`・`?`・`[`・`~`）があれば、展開後に有効な値になりうるので `invalid` に入れず、`unexpanded` に入れる。正しく読めた値どうしは、GitHub CLI と同じく後の値を有効にする（`--disable-auto --disable-auto=false` は解除しない）。`-m`・`--merge`・`-s`・`--squash`・`-r`・`--rebase` のうち、有効な値が真のものがちょうど 1 つなら `method` に入れる。真の方式が 2 つ以上ある・方式の有効な値が偽（`=false`）・対象とマージ先と `--match-head-commit` と方式のほかの指定（`--disable-auto`・`--auto`・`--admin`・`-d`・`--delete-branch` と、`-A`・`-b`・`-F`・`-t` などの値を取る指定）は、`unsupported` に入れる。値を取らない指定は、有効な値が真なら名前（`--disable-auto`）、偽なら `名前=値`（`--disable-auto=false`）で入れる。値を取る指定は名前だけを入れ、本文などの値を案内に写さない。位置引数は、字句を読むときにリダイレクトを外した後の語で数える（`call.extra` の行）。`help` は、ヘルプを表示するだけで終わると確定できたときだけ真にする。確定できるのは、`-h` に達したか `--help` の有効な値が真で、次の 3 つがすべて成り立つときである。(1) 指定の読み取りの誤り（`unknown`・`missing`・`invalid`・`unexpanded`）が無い。GitHub CLI は誤りをヘルプより先に返し、その出力に指定の名前や値を出すので、誤りのありうる呼び出しは名前を伏せた案内へ回す（[Cobra の処理順](https://github.com/spf13/cobra/blob/v1.10.2/command.go#L857-L873)）。(2) `added` が偽。`xargs` は引数を足すので、hook の読んだ語は GitHub CLI が受け取る引数と限らない。(3) `gh` の後ろの語に、シェルが展開しうる字（`_EXPANDABLE`）が無い。展開で `--` や別の指定が入りうるためである。`-F`・`--body-file` の有効な値は、空（`""`・`''` を含む）ならファイルの指定なしとし、展開しうる字を含めば `body_file_unsure` を真にして、空でないとは確定しない |
| `_call_verdict` | 同上 | 変更 | 変えない | `ctx.gh_host` を `_judge` へ渡す |
| `_judge` | 同上 | 変更 | `_judge(here: Optional[Path], call: MergeCall, gh_host: Optional[str] = None) -> Optional[Verdict]` | 作業ツリーの設定が `automatic` のときと、`call.repo` が作業ディレクトリのリポジトリと同じだと確かめられないときに止め、止める理由を `_guide` の案内にする。そのほかでマージ先の設定を読めないとき（下の表）は None を返して通す。`call.help` が真の呼び出しは、ヘルプを表示するだけでマージも自動マージの解除もしないので、マージ先や設定を調べる前に None を返して通す（`gh pr merge --help` を使うたびに、止めて別のコマンドで打ち直させない） |
| `_guide` | `plugins/ndf/src/ndf/domains/hooks/strict_guide.py` | 新設 | `_guide(call: MergeCall, repo: Optional[str], host: Optional[str], undecided: bool = False) -> str` | 決定 2 の表のとおり、打ち直すコマンドか、コマンドを示さない案内を返す。`undecided` は、マージ先を明示したのにホストを決められないことである |
| `_target_host`・`_guide_host` | 同上 | 新設 | `(call: MergeCall, gh_host: Optional[str], remote_host: Optional[str]) -> Optional[str]` | 下の「処理の手順」のとおり、作業ディレクトリのリポジトリと照らすマージ先のホストと、案内で照らすホストを返す。GitHub CLI の設定のファイルは読まない |
| `_shown_repo`・`_shown_host`・`_shown_flags` | 同上 | 新設 | `(値) -> str` | 拒否理由に出す値を、形を確かめたものだけに絞る（下の「拒否理由に出す値」） |
| `_remote_url` | `plugins/ndf/src/ndf/domains/hooks/strict.py` | 新設 | `_remote_url(repo_root: Path) -> Optional[str]` | リモートの URL（`_remote_slug` が読んでいた値） |
| `_remote_slug` | 同上 | 変更 | 変えない | `slug_of_url(_remote_url(repo_root))` |
| `host_of_url` | 同上 | 新設 | `host_of_url(url: str) -> Optional[str]` | git の URL（https・ssh・scp の形）のホスト |

- `_guide`
  - 事前条件: 呼ぶのは止めるときだけ
  - 事後条件: 下の「処理の手順」の表の 1 行の文を返す。コマンドは必ず `--repo` を付ける
  - 副作用: 無し（git もネットワークも使わない）

### 処理の手順

マージ先 `repo` は `call.repo`（URL・`-R`・`--repo`・`GH_REPO`）である。`call.repo` が無い呼び出しにはコマンドを示さないので、作業ディレクトリのリモートは読まない。マージ先を明示した呼び出しのマージ先のホストは、URL・`-R`・`GH_REPO` に書いたホストで決め、無ければ `GH_HOST` で決める。どちらも無ければ、ホストは決められないものとして扱い、`github.com` とは見なさない。GitHub CLI は、ホストを省いた `-R`・`GH_REPO` を既定のホストで解決する（[GitHub CLI のリポジトリ指定](https://github.com/cli/cli/blob/v2.106.0/pkg/cmdutil/repo_override.go#L68-L77)、[GitHub CLI のリポジトリ解決](https://github.com/cli/cli/blob/v2.106.0/internal/ghrepo/repo.go#L36-L53)）。既定のホストは、`GH_HOST` が無ければ GitHub CLI の設定から選ばれ、設定に登録したホストが 1 件ならそのホストになる（[既定ホストの選択](https://github.com/cli/go-gh/blob/v2.17.0/pkg/auth/auth.go#L125-L144)）。そのため、Enterprise のホストだけを登録した利用者では、ホストを省いた `-R` は Enterprise の PR を指す。hook がこれを `github.com` と見なして案内すると、同じ所有者名・リポジトリ名・番号を持つ github.com 上の別の PR をマージさせてしまう。hook は、資格情報も入る GitHub CLI の設定のファイルを読んでホストを確かめることもしない。作業ディレクトリのリモートのホストでも補わない。ホストを決められない呼び出しについて、`_judge` は作業ディレクトリのリポジトリと同じだと確かめられないものとして止める。作業ディレクトリの設定を、別のホストかもしれない PR に当てないためである。案内は、コマンドを示さずに、ホストを含む PR の URL を書いて打ち直すよう求める（下の表の「マージ先を明示したのに、ホストを決められない」行）。空の `--repo` は指定なしとして `GH_REPO` へ戻す。PR の URL のホストは、ユーザー情報とポートを除いたホスト名（`urlsplit` の `hostname`）にする。作業ディレクトリのリモートのホストは、GitHub の接続先（`ssh.github.com` を含む。`git_parse.repo_of_url` の定義）なら `github.com` として照らす。`_judge` は、このホストとリモートのホストが同じことも、作業ディレクトリのリポジトリと同じだと確かめる条件に含める（`GH_HOST` が別のホストを指すと、所有者名とリポジトリ名が同じでも別のリポジトリである）。案内で照らすホスト `host`（`_guide_host`）は、URL・`-R`・`GH_REPO` のホスト・`GH_HOST`・リモートのホストのうち最初の `github.com` でないものとする。`github.com` 以外のホストが一つも見つからない場合は、マージ先を明示していれば上で決めたマージ先のホスト（決められなければ None）、明示していなければ None を返す。`host` は、コマンドを示さない理由にだけ使う。画面や代わりの手順で操作先として示すホストは、URL・`-R`・`GH_REPO` に書いたホスト（`call.host`）だけにする。GitHub CLI は PR の URL のホストを `GH_HOST` より優先する（[GitHub CLI の PR の特定処理](https://github.com/cli/cli/blob/v2.106.0/pkg/cmd/pr/shared/finder.go#L101-L118)）。そのため、`GH_HOST` やリモートのホストを操作先として示すと、github.com の PR の URL を書いた利用者を別のホストの同じ番号の PR へ誘導してしまう。hook は GitHub CLI の設定のファイル（資格情報も入る `hosts.yml`）を読まない。

`_guide` は表を上から順に照らし、最初に当たった行の案内を返す。対象を省いた呼び出しは、対象の値を見る行の条件に当たらない。`-R`・`--repo` を付けていれば `call.repo_flag` の行で、付けていなければ「`call.target` が無い」行で止まる。

| 条件 | 案内 |
| --- | --- |
| `call.unknown` が 0 でない（`gh pr merge` に無い指定がある。名前が `_KNOWN_FLAGS` に無い指定の数） | 元の呼び出しに `gh pr merge` に無い指定がその数だけあり、元の呼び出しは引数の誤りで終わって何もしないこと、指定の名前と綴りを `gh help pr merge` で確かめ、引数を見直してから打ち直すこと。ヘルプを表示するだけの呼び出しは `_judge` が通すので `gh pr merge --help` でも止まらないが、案内には、マージの呼び出しの形をとらない `gh help pr merge` を示す。指定の名前は、資格情報が収まりうるので示さない。コマンドは示さず、自動マージの解除もマージも勧めない。GitHub CLI（[pflag の引数解析](https://github.com/spf13/pflag/blob/v1.1.0/flag.go)）は無い指定を見つけた時点で処理を終えるので、この行を表の最初に照らす。後に照らすと、`--disable-auto` と無い指定を併記した呼び出しに画面での解除を案内し、GitHub CLI では変わらないはずの自動マージを利用者に解除させる |
| `call.missing` が空でない（値の要る指定が末尾にあり、値が無い。例: 末尾の `-R`） | その指定に値が無く、元の呼び出しは引数の誤りで終わって何もしないこと、値を書いて打ち直すこと。コマンドは示さず、自動マージの解除もマージも勧めない。pflag は値の欠落を引数の誤りにする（[pflag の必須値の検査](https://github.com/spf13/pflag/blob/v1.1.0/flag.go#L1023-L1040)）。値の欠落は、明示した空の値（`--repo=`。`GH_REPO` へ戻す）と分ける。分けないと、末尾の `-R` を書き忘れた呼び出しを空の `--repo` と取り違え、PR の URL と方式がそろっていればコマンドを示して、何もしないはずの呼び出しをマージへ変える |
| `call.invalid` が空でない（真偽値として読めない値を書いた指定がある） | その指定が GitHub CLI の読めない値で、元の呼び出しは引数の誤りで終わって何もしないこと、値を直してから打ち直すこと。コマンドは示さず、自動マージの解除もマージも勧めない |
| `call.unexpanded` が空でない（値を取らない指定の値に、`$`・`` ` ``・`{`・`}`・`*`・`?`・`[`・`~` のどれかがある。例: `--disable-auto=$X`） | その値はシェルが展開するので、GitHub CLI が受け取る値を hook は確かめられないこと、その指定を値を付けない形（真のとき）か外した形（偽のとき）で書いて打ち直すこと。コマンドは示さず、自動マージの解除もマージも勧めない。展開後の値が有効な真偽値なら元の呼び出しは正しいので、上の `call.invalid` の行（読めない値と断定する）とは分ける |
| `call.extra` が空でない（対象の後ろに位置引数が残る） | 対象の後ろに引数が残っていることと、PR の番号か URL を 1 つだけ書いて打ち直すこと。コマンドは示さず、自動マージの解除もマージも勧めない。GitHub CLI は対象を 1 つしか受けず、2 つ以上の位置引数は引数の誤りで終える（[マージの引数検査](https://github.com/cli/cli/blob/v2.106.0/pkg/cmd/pr/merge/merge.go#L73-L95)）。この検査は `--auto`・`--disable-auto`・`--admin` の検査より先に行われるので、この行は下の 2 行より先に照らす。後に照らすと、対象を 2 つ書いた `--disable-auto` の呼び出しに解除の手順を示し、元の呼び出しでは変わらない自動マージの設定を利用者に変えさせる。最初の対象だけでコマンドを組み立てると、何もマージしない呼び出しがマージに変わる。位置引数は Bash と同じ規則で数える。字句を読むとき（`strict_shell`）に、引用とエスケープの外のリダイレクトを引数から外す。外すのは、演算子に隣接したファイル記述子の数字（`2>` の `2`）、演算子、転送先の語（`>/dev/null` の `/dev/null`）である。転送先の語は `Redirect` として文の語の並びに残し、`_first_denial` が引数から外す前に、中の置換を検査する。転送先の置換も Bash は実行するので、検査しないと承認を通らない経路になる。転送先の語が無いリダイレクト（末尾の `>` だけ）は、Bash が構文の誤りで実行しないので、コマンドを示さず、転送先を書いて打ち直すよう案内する。`&&` は `&>` より先に区切りとして読む（`cd x&&>log gh pr merge 1` の `cd` を裏で走る文と取り違えない）。ヒアドキュメントの終わりの行は、Bash と同じく引用を外した終わりの語（`$'EOF'` は `EOF`）と論理行で照らす。終わりの語を引用しなければ、行末のバックスラッシュと改行で次の行とつないでから照らし、`<<-` は論理行の先頭のタブだけを外す。字句は入力の文字を別の文字に置き換えずに読み、語ごとに区切り・語・転送先の種類を持つ。引用・置換は改行をまたいでも同じ走査の続きとして読み、入力の終わりまで閉じなければ読めないとして止める。転送先を読み終えてから次の字を見るので、`2>&1>/dev/null` の `1` は転送先として外れ、次のリダイレクトのファイル記述子とは読まない。空白を挟んだ数字（`5085 >out` の `5085`）は位置引数に数える。引用かエスケープした演算子の字（`'>'`・`';'`）は、演算子にも区切りにもせず、位置引数に数える。そのため `5085 '>' 6000` は対象の後ろに引数が残り、この行に当たる |
| `call.repo_flag` が真で、`call.target` が無い（`-R`・`--repo` に空でない値を書き、対象を省いた。`GH_REPO` は数えない） | 対象を省いた呼び出しに `-R`・`--repo` を付けると引数の誤りで終わって何もしないこと、PR の番号か URL を付けて打ち直すこと。コマンドは示さず、自動マージの解除もマージも勧めない（[GitHub CLI の引数検査](https://github.com/cli/cli/blob/v2.106.0/pkg/cmd/pr/merge/merge.go#L86-L132)） |
| `call.unsupported` に、有効な値が真の方式（`--merge`・`--squash`・`--rebase`）が 2 つ以上ある | GitHub CLI は方式を 1 つしか受けず、元の呼び出しは引数の誤りで終わって何もしないこと、方式を 1 つに決めてから打ち直すこと。コマンドは示さず、自動マージの解除もマージも勧めない（同じ引数検査。下の相互排他の検査より先に行われる） |
| `call.unsupported` に `--auto`・`--disable-auto`・`--admin` のうち 2 つ以上がある | GitHub CLI はこの 3 つを 1 つしか受けず、元の呼び出しは引数の誤りで終わって何もしないこと（[GitHub CLI の相互排他の検査](https://github.com/cli/cli/blob/v2.106.0/pkg/cmd/pr/merge/merge.go#L130-L145)）、どの操作をするかを決めてから打ち直すこと。コマンドは示さず、解除の手順もマージも勧めない |
| `call.body_text` と `call.body_file` がどちらも真（`-b`・`--body` を書き、`-F`・`--body-file` に空でない値を書いた） | GitHub CLI は本文の指定を 1 つしか受けず、元の呼び出しは引数の誤りで終わって何もしないこと、どちらかを外して打ち直すこと。コマンドは示さず、自動マージの解除もマージも勧めない。GitHub CLI はこの検査を、自動マージの指定の相互排他の検査の後、解除やマージの前に行う（[GitHub CLI の本文の検査](https://github.com/cli/cli/blob/v2.106.0/pkg/cmd/pr/merge/merge.go#L117-L145)） |
| `call.body_text` と `call.body_file_unsure` がどちらも真（`-b`・`--body` を書き、`-F`・`--body-file` の値がシェルの展開を含む） | `-F`・`--body-file` の値は展開後に空かを hook が確かめられないこと、空でなければ GitHub CLI は併記を引数の誤りとして拒み、空ならファイルの指定なしとして受け付けること、値を確かめ、空でないなら本文の指定を 1 つにし、空なら `-F`・`--body-file` を外して打ち直すこと。コマンドは示さない。併記の誤りと断定すると、空へ展開される値を渡した利用者に `--body` を外させ、指定していた本文がマージコミットに残らない |
| マージ先を明示したのに、ホストを決められない（URL・`-R`・`GH_REPO` にも `GH_HOST` にもホストが無い。`_target_host` が None） | マージ先のホストを決められないこと、GitHub CLI は設定に登録したホストからホストを選ぶのでどのホストの PR か確かめられないこと、ホストを含む PR の URL を書くか、`-R <ホスト>/<所有者>/<リポジトリ>` のように `-R` にホストを足して元の対象（番号かブランチ名）のまま打ち直すこと。対象を省いた呼び出しと空の対象（`""`）の呼び出し（`GH_REPO` だけでマージ先を明示した場合）には、元の呼び出しが対象にする PR（作業中のブランチの追跡先）を確かめ、`-R` にホストを足すのと一緒にその番号を付けるよう求める。ブランチ名は求めない。GitHub CLI は対象を省くと追跡先の `refs/pull/<番号>/head` から PR を決め、ブランチ名を書くと別の検索になるので、追跡先と手元のブランチ名が違うと別の PR をマージしうる（[GitHub CLI の PR 特定処理](https://github.com/cli/cli/blob/v2.106.0/pkg/cmd/pr/shared/finder.go#L119-L176)）。GitHub CLI は空でない `-R` に対象を求めるので、ホストだけを補わせると、打ち直しがもう 1 回要る。所有者名・リポジトリ名は、`_LITERAL_REPO` に合えば元の値を、合わなければ `<所有者>/<リポジトリ>` を示す。コマンドは示さない。この行は、自動マージの解除と別のホストの行より先に照らす。後に照らすと、GitHub CLI が選ぶホストと違うホストの画面で、利用者に自動マージを解除させうる。`-R` にホストを足す形も示すのは、ブランチ名で指定した利用者に PR の URL を調べる手順を増やさないためである。上の処理の手順の段落のとおり、資格情報の入る GitHub CLI の設定のファイルは読まない |
| `call.unsupported` の 3 つのうち `--disable-auto` だけがある（有効な値が真） | `call.body_file` か `call.body_file_unsure` が真なら、GitHub CLI は解除の前に本文のファイルを読み、読めなければ何もしないこと、hook はファイルを読めるかを確かめないので解除の手順は示さないこと、解除に本文は要らないので `-F`・`--body-file` を外して打ち直すことを伝える。そうでなければ、元の操作は自動マージの解除でマージではないこと、`ndf ci merge` では解除できないこと、マージはせず、対象のホストの PR の画面で自動マージを解除すること。画面のホストは `call.host` があればそれを示し、無ければホストの名前を示さない。コマンドは示さない。ホストの行より先に照らし、別のホストでもマージを勧めない。`--disable-auto=false` のように偽の値を書いたときは解除ではないので、この行に当てず、下の `call.unsupported` の行で値ごと示す |
| `host` が `github.com` でない（URL・`-R`・`GH_REPO` のホスト、`GH_HOST`、リモートのホストのどれかが `github.com` でない） | `ndf ci merge` は `github.com` の PR だけを扱うことと、マージ先のホストを伝える。コマンドは示さない。別のホストでは、github.com の経路（下の `call.unsupported` の行から先）と違い、完全な SHA かを先に確認し、その後に引き継げない指定を確認する。余分な引数は、上の `call.extra` の行で既に照らしてある。案内は、次の順に確かめて最初に当たったものを返す。1 つ目に、`call.match_head` があり 40 桁の 16 進でなければ、完全な SHA を書いて打ち直すよう求める（下の `call.match_head` の行と同じ理由。元の呼び出しはマージしないので、代わりの手順は示さない）。2 つ目に、`call.unsupported` が空でなければ、その指定の名前を示し、直接のマージと同じ操作だと確かめられないので代わりの手順を示さない（自動マージの予約・管理者の迂回・ブランチの削除など）。3 つ目に、`call.target` が無ければ、PR の URL を補うよう求める。4 つ目に、対象が `_LITERAL_TARGET` にも別のホストの PR の URL（`_LITERAL_URL`）にも合わないか、`repo` が `_LITERAL_REPO` に合わなければ、展開しうる記号を使わずに PR の URL を書くよう求める。5 つ目に、`call.host` が無いか `_LITERAL_HOST` に合わなければ、操作するホストを示せないので、ホストを含む PR の URL を書くよう求める（別のホストが `GH_HOST` かリモートにしか無い場合）。6 つ目に、`call.host` が `github.com` なら（別のホストが `GH_HOST` かリモートにしか無く、操作先は github.com と確定している）、PR の画面や REST API でのマージは勧めず、NDF のマージの手順（`ndf ci merge`。工程の PR なら承認を求める）へ戻す。github.com の PR は工程の PR でありうるので、画面や API を勧めると NDF の承認を経ずにマージできる経路を案内するためである。案内には元の呼び出しの指定を、`--repo <repo>`、`--pr <番号>`（対象が番号か URL のとき）か `--pr-head <ブランチ名>`（対象が `<所有者>:<ブランチ>` なら番号を確かめて `--pr` に付けるよう求める）、完全な SHA の `--match-head-commit <値>`、`--method <方式>` として指定ごとに示す。`call.method` が無ければ、方式を選んでから実行するよう伝える。`GH_HOST` かリモートが別のホストを指すので、1 つにつないだ実行用のコマンドは示さない。`GH_HOST` の解除や作業ディレクトリの移動は求めない。`ndf ci merge` は `--repo` で対象を決め github.com へ接続するので、どちらもマージの前提ではないためである。7 つ目に、`call.match_head` が無ければ、`call.host` の PR の画面か承認を得た手順で、元の呼び出しと同じ方式でマージするよう案内する。`call.method` があれば、画面で選ぶ方式の名前（`--merge` は Create a merge commit、`--squash` は Squash and merge、`--rebase` は Rebase and merge）を示し、その方式を選べないならほかの方式ではマージしないよう伝える。既定の方式でマージすると、`--squash` などで意図した履歴と違うコミットがマージ先に入るためである。`call.method` が無ければ、元の呼び出しが方式を選んでいないことを伝え、方式を決めてから選ぶよう案内する。最後に、完全な SHA なら、元の呼び出しは PR の head がその SHA と一致するときだけマージすることを伝え、画面のマージボタンはこの条件を確かめないので勧めない。GitHub CLI は、マージ先が merge queue を必須にしていると、追加の指定が無くても PR をキューに入れ、方式もキューの設定に従う（[GitHub CLI のキュー処理](https://github.com/cli/cli/blob/v2.106.0/pkg/cmd/pr/merge/merge.go#L265-L282)、[GitHub Enterprise Server のキュー設定](https://docs.github.com/en/enterprise-server@3.21/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue)）。hook はその設定を確かめられないので、REST API の直接のマージを元の呼び出しと同じ操作としては示さない。マージ先のブランチで merge queue が必須でないと利用者が確かめたときだけの手順として、承認を得て `call.host` の REST API の Pull Request のマージで `sha` と `merge_method` を渡す手順を示し（[GitHub Enterprise Server のマージ API](https://docs.github.com/en/enterprise-server@3.21/rest/pulls/pulls#merge-a-pull-request)）、必須なら承認を得た手順でキューへ入れるよう伝える。`merge_method` には `call.method` を入れる。`call.method` が無ければ、元の呼び出しが方式を選んでいないことを伝え、選んだ方式を渡すよう案内する。方式を省くと API は `merge` で入れるので、元の `--squash`・`--rebase` と違う方式になるためである。GitHub CLI も `--match-head-commit` の値を期待する head の OID として送る（[GitHub CLI のマージ要求](https://github.com/cli/cli/blob/trunk/pkg/cmd/pr/merge/merge.go#L265-L275)） |
| `call.unsupported` が空でない | 表せない指定の名前と、`ndf ci merge` ではその操作を同じ条件で行えないこと、マージしたいならその指定を外して打ち直すこと。コマンドは示さない（設計文書の決定 2。`--disable-auto` をマージへ置き換えないため） |
| `call.match_head` があり、40 桁の 16 進（小文字にして照らす）でない | 確かめたコミットの完全な SHA（40 桁）を `--match-head-commit` に書いて打ち直すこと。コマンドは示さない。GitHub CLI は `--match-head-commit` の値を、期待する head の OID としてそのまま GitHub へ送る（[GitHub CLI のマージ要求](https://github.com/cli/cli/blob/trunk/pkg/cmd/pr/merge/merge.go#L265-L275)）。短い値は完全な OID と一致しないので、元の呼び出しはマージされない。`ndf ci merge` の `--match-head-commit` は短い値を前方一致で照らし、照らした時点の head の完全な SHA でマージする。短い値をそのまま案内に写すと、元の呼び出しの条件が前方一致の条件に変わり、実行した時点の head がマージされるため、短い値は引き継がない |
| `call.target` があり、その値が `_LITERAL_TARGET` に合わない。または、`repo` が `_LITERAL_REPO` に合わない | PR の番号か URL を、変数・ブレース・ワイルドカードを使わずに書いて打ち直すこと。コマンドは示さない（設計文書の決定 2）。hook の語は展開する前の文字列で、元の引用の状態も残らないので、`$`・`` ` ``・`{`・`}`・`*`・`?`・`[`・`~` などを含む値は、元のシェルで別の値か複数の対象に展開されたかを確かめられない。別のリポジトリを明示した呼び出しも止めるので、`$REPO` のようなマージ先もこの行に来る。`call.target` が無く、`repo` が合う呼び出しはこの行に当たらず、後の行へ進む |
| `call.target` が無いか空（`""`・`''`。GitHub CLI は空の対象も追跡先として扱う）（`-R`・`--repo` を付けた呼び出しは上の `call.repo_flag` の行で案内済みで、ここに来るのは `GH_REPO` か、マージ先を明示しない呼び出し） | PR の番号か URL を元の `gh pr merge` に補って打ち直すこと。コマンドは示さない。GitHub CLI は対象を省いた呼び出しで、作業中のブランチの名前ではなく、ブランチの設定が追跡する PR を対象にするので、名前で `--pr-head` を組み立てると別の PR をマージしうる（設計文書の決定 2）。`-R`・`--repo` を付けた呼び出しは、GitHub CLI が引数の誤り（`argument required when using the --repo flag`）で拒み、元の呼び出しは何もマージしない |
| `call.repo` が無い（PR の URL・`-R`・`--repo`・`GH_REPO` のどれも無い） | マージ先を書いていないので、PR の URL か、`-R <ホスト>/<所有者>/<リポジトリ>` と番号（またはブランチ名）を付けて打ち直すこと。コマンドは示さない。GitHub CLI が使う既定のリポジトリは、リモートの URL のほか `remote.<名前>.gh-resolved` と Git の URL の書き換えでも変わり、hook はそれが作業ディレクトリのリモート `repo` と同じだと確かめられないため（設計文書の決定 2） |
| `call.method` が無い | マージの方式がまだ選ばれていないことと、選んだ方式（`merge`・`squash`・`rebase`）を末尾に足して打つことを伝え、下の 3 行と同じ規則で組み立てたコマンドの末尾を `--method` で終えた書式を示す（例: `ndf ci merge --repo devbasex/ai-plugins --pr 5085 --method`）。そのまま実行できるコマンドは示さない。書式をそのまま打っても `--method` に値が無いので、`ndf ci merge` は引数の誤りで終え、マージしない。`gh pr merge` を方式付きで打ち直させないのは、案内を組み立てるためだけに hook に止められる呼び出しを 1 回挟ませないためである。対象が `<所有者>:<ブランチ>` のときは、下のその行の案内を返す。GitHub CLI は merge queue を使わないマージ先で方式が無いと、対話できる端末では方式を尋ね、対話できない端末ではエラーで終える。`--method` の無い `ndf ci merge` はマージ先で許された方式の先頭で黙ってマージするので、元の操作と同じにならない（設計文書の決定 2）。hook はマージ先が merge queue を使うかを確かめられないので、merge queue の有無によらずこの行に当てる |
| `call.target` が番号（ASCII の `0`〜`9` だけ）か、PR の URL | `ndf ci merge --repo <repo> --pr <番号>`。番号にできるのは ASCII の `0`〜`9` だけである。GitHub CLI は全角数字（`５０８５`）の対象を番号でなくブランチ名として扱う（[GitHub CLI の対象の解釈](https://github.com/cli/cli/blob/v2.106.0/pkg/cmd/pr/shared/finder.go#L154-L175)）。一方、`ndf ci merge --pr` は Python の `int` で全角数字も番号 `5085` として受ける。全角数字を番号として案内すると、そのブランチと無関係な PR をマージさせるので、番号として扱わない。全角数字の対象は `_LITERAL_TARGET` にも合わないので、上の `_LITERAL_TARGET` の行でコマンドを示さず、番号か URL を求める |
| `call.target` が `<所有者>:<ブランチ>` | PR の番号か URL を付けて打ち直すこと。コマンドは示さない |
| `call.target` がブランチ名 | `ndf ci merge --repo <repo> --pr-head <ブランチ名>` |

コマンドを示す行では、`call.method` を `--method <方式>` に同じ方式で必ず付ける（方式が無い呼び出しは上の行の書式になり、`--method` の値を空ける）。`call.match_head` があれば `--match-head-commit <値>` を付ける（値の扱いは上の `call.match_head` の行）。コマンドの各引数（`repo`・番号・ブランチ名・SHA・方式）は `shlex.quote` で引用し、シェルの引数 1 つとして組み立てる。引用は出力を安全にするためで、上の `_LITERAL_TARGET`・`_LITERAL_REPO` の確かめの代わりにはしない。`_guide` を呼ぶのは、`_judge` が止めるとき（作業ツリーの設定が `automatic` のときと、`call.repo` が作業ディレクトリのリポジトリと同じだと確かめられないとき）だけである。コマンドの `--repo` に入れるのは `call.repo` だけである。`call.repo` が無い呼び出しは上の「`call.repo` が無い」行で止まり、コマンドを示さない。そのため、作業ディレクトリのリモートで `repo` を補わず、リモートの設定も読まない。

`_judge` の分かれ方（設計文書の決定 5）:

| 場面 | これまで | この設計 |
| --- | --- | --- |
| `call.repo` があり、作業ディレクトリのリポジトリと同じだと確かめられない（cd の先を決められない・作業ディレクトリがリポジトリでない・リモートと違う・リモートを読めない・マージ先のホストを決められない） | 止めていた | この行の扱いは未決で、利用者がこの設計の承認（設計承認ゲート）で止めるか通すかを決める。決まるまでの実装は、これまでどおり止める。理由を `_guide` の案内にし、`--repo` には `call.repo` を入れる（設計文書の決定 5 の「作業場所による差」）。作業ツリーの設定は読まない。利用者が通す案を選んだときは、設計の担当がこの行を「通す（None）」に書き換え、実装も通す側に直す |
| `call.repo` が無く、cd の先が展開・`-`・pushd・popd で、作業ディレクトリを決められない | 止めていた | 通す（None） |
| `call.repo` が無く、作業ディレクトリがリポジトリでない | 止めていた | 通す（None） |
| `call.repo` が無く、リモートを読めない | 止めていた | リモートを読まず、作業ツリーの設定だけで決める。`automatic` なら止める。届け先は利用者が指定した設定なので、NDF が選ぶリモートを読めないことを理由に承認を省かない（プロジェクト MVV の Value 1）。`automatic` でなければ通す |
| 作業ツリーの設定の届け先を読めない（`unknown`） | 止めていた | 通す（None）。利用者が設計 PR への変更要求（2026-12-02）で指定した |
| `manual`・`unset` | 通していた | 変えない |
| `automatic` | 止めていた | 止める。理由を `_guide` の案内にする |

どの通す場面も、hook がマージ先の設定を読めず、本番へ自動で届くと判定できない場面である。マージ先を明示した呼び出しは、作業ディレクトリのリポジトリと同じだと確かめられなければ、打つ場所によって承認の要否が変わる抜け道になるので、利用者が決めるまで通す場面に入れない（設計文書の決定 5 の「作業場所による差」）。通す場面では、NDF が無いときと同じく元の呼び出しを通し、マージの可否は GitHub の規則に任せる。`call.repo` の行は、作業ディレクトリを調べる行より先に照らす。後に置くと、リポジトリの外から `-R` で明示した呼び出しが「作業ディレクトリがリポジトリでない」の行で先に通るためである。

- 繰り返しの終わる条件: 1 行目から順に照らし、最初に当たった行で終える
- 字句の読み方の費用と、比べた案: 字句は、複数行の入力も含めて、入力の先頭から 1 回だけ走査する自前の読み取りで読む。引用・置換・ヒアドキュメントの本文が改行をまたいでも、行を継ぎ足して先頭から読み直すことはしない。置換（`$(...)`・`` `...` ``・`<(...)`・`>(...)`）の中も同じ走査の続きとして読み、Bash が実行する置換の中のスクリプトだけを語に持たせる。単一引用符とエスケープの中の置換と、終わりの語を引用したヒアドキュメントの本文は、Bash が展開しないので持たせない。リダイレクトの演算子は、先頭の字が `<`・`>`・`&` か、`<`・`>` に隣接する数字のときだけ照らす。比べた案は 2 つある。1 つ目は、標準ライブラリの `shlex` で読む案（これまで）である。`shlex` は引用した演算子の字（`'>'`）と演算子を同じ文字列で返し、リダイレクトの隣接も失うので、上の誤りを防げない。2 つ目は、`shlex` の前に引用とリダイレクトを処理する前処理を足す案である。この案は入力を 2 回走査し、引用した字を別の字に置き換える必要があり、リダイレクトのない `cd /work/x && gh pr merge -R owner/repo --squash 5085 --match-head-commit <40 桁>` の読み取りが手元の計測で 1 回あたり 184 µs かかった（`shlex` だけのときは 70 µs）。自前の読み取りは同じ入力で 15.5 µs で、`shlex` だけのときより速いので、この案を採った。ここまでの計測は、どれも 1 行の入力の結果である。複数行の入力は、2026-12-03 に手元で別に測った。100 行と 200 行の引用を含む入力は、どちらも 1 回あたり約 3 µs で、行数が倍になっても所要時間は増えなかった。これまでの読み取りは、引用が閉じるまで行を継ぎ足すたびに先頭から読み直していたので、同じ入力で 0.15 ms と 0.31 ms かかり、行数に比例して増えていた
- 計算量の注意: マージ先を明示しない呼び出しは、リモートの設定（`.git/config` など）を読まない。GitHub CLI の設定のファイルは読まない。git は起動しない
- 拒否理由に出す値: 利用者が書いた値（`GH_HOST`・`GH_REPO` の値、`-R` の値、`--名前=値` の値、`--match-head-commit` の値、対象の後ろに残った引数、PR の URL のユーザー情報）は、資格情報やマージコミットの本文が混ざりうるので、そのまま拒否理由に写さない。出すのは、形を確かめたホスト名（`_LITERAL_HOST`）・`<所有者>/<リポジトリ>`（`_LITERAL_REPO`）・番号と、`gh pr merge` の既知の指定の名前（`_KNOWN_FLAGS`。`--auto`・`--disable-auto`・`--admin` は `_EXCLUSIVE_FLAGS` から取り込み、方式の短い名前 `-m`・`-s`・`-r` は解析で長い名前に変えるので入れない）である。未知の指定は、名前の字にも資格情報が収まるので数だけを出す。`call.invalid`・`call.unexpanded` は指定の名前だけを持ち、`call.extra` は数だけを出す。名前を示せない指定は数だけを出す。40 桁の 16 進と確かめた `--match-head-commit` と、`_LITERAL_TARGET` に合う対象は、コマンドと手順に引き継ぐので出す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `host_of_url` | ホストを読めない | URL の形が違う | 解析の結果が空 | 既定値で続ける（None。`github.com` と確かめられないのでコマンドを示さない） | hook の拒否の理由 | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `_GH_HOST` | 定数 | `strict.py`（名前は `contracts/domains/env.json` のキー `gh-host` の行から `identity.env_name` で読む） | `GH_HOST` |
| `_VALUE_FLAGS` | 定数 | `strict.py` | 上の `_merge_call` の行の 11 個 |
| `_GITHUB_HOST` | 定数 | `strict.py` | `github.com` |
| `_LITERAL_TARGET` | 定数（正規表現） | `strict.py` | ASCII の数字（`0`〜`9`）だけ、`https://github.com/<所有者>/<リポジトリ>/pull/<ASCII の数字>`、または ASCII の英数字と `.`・`_`・`-`・`/` だけで `-` から始まらない名前。全角数字などの ASCII でない字は、どの形にも合わない |
| `_LITERAL_REPO` | 定数（正規表現） | `strict.py` | 英数字と `.`・`_`・`-` だけの `<所有者>/<リポジトリ>` |
| `_LITERAL_URL` | 定数（正規表現） | `strict.py` | `https://<ホスト>[:<ポート>]/<所有者>/<リポジトリ>/pull/<ASCII の数字>`。ホストは英数字と `.`・`-` だけ。別のホストの対象を確かめるときに使う |
| `_LITERAL_HOST` | 定数（正規表現） | `strict.py` | 英数字と `.`・`-` だけのホスト名に、任意で `:<ポート>` を付けたもの |
| `_EXPANDABLE` | 定数（正規表現） | `strict.py` | `$`・`` ` ``・`{`・`}`・`*`・`?`・`[`・`~` のどれか。値を取らない指定の値にあれば `unexpanded` に入れる |

`_VALUE_FLAGS` は `gh help pr merge`（gh 2.106.0、2026-12-02）の FLAGS のうち値を取るものである。`--flag=値` の形も値つきとして読む。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_guide` | `_MERGE_HELP` | ファイルを読んだ | 使う（マージ先を決められない行の案内） |
| `_remote_url` | `_remote_slug` | ファイルを読んだ | `_remote_slug` の URL を読む部分を切り出す |
| `host_of_url` | `slug_of_url`・`git_parse` の URL の読み方 | `grep -n 'urlsplit' plugins/ndf/src/ndf/adapters/git_parse.py` | `slug_of_url` と同じ形（https・ssh・scp）を扱う。scp の形（`git@host:owner/repo`）は `urlsplit` で読めないので、`@` と `:` で切る |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_judge`・`_guide` | 自動で届く設定で、`gh pr merge -R <作業中のリポジトリ> --squash 5085` を止め、理由に `ndf ci merge --repo <作業中のリポジトリ> --pr 5085 --method squash` を出す。PR の URL か `GH_REPO` で作業中と同じリポジトリを書いても、そのリポジトリが案内に載る。`gh pr merge -R <作業中のリポジトリ> --merge fix/typo` は `--pr-head fix/typo --method merge` を出す（受け入れ条件 1） | 方式を書いていない `gh pr merge -R <作業中のリポジトリ> 5085` は、方式が選ばれていないことを伝え、`ndf ci merge --repo <作業中のリポジトリ> --pr 5085 --method` の書式を出す（`--method` の無いコマンドも、方式を勝手に入れたコマンドも示さない）。方式を書いていない `--pr-head` の呼び出しと、40 桁の `--match-head-commit` を付けた呼び出しも、その値を書式に入れる。40 桁の `--match-head-commit` を案内に引き継ぐ。`--subject fix/typo` の値を対象と取り違えない（`--subject` があるのでコマンドは示さない）。`fix/typo-2.x_y` のように英数字と `.`・`_`・`-`・`/` だけのブランチ名は案内に載る | 対象を省いた呼び出しは、作業中のブランチがあっても、detached でも、ブランチの設定が `refs/pull/<番号>/head` を追跡していても、コマンドを示さず PR の番号か URL を求める（受け入れ条件 1・3）。マージ先を書いていない `gh pr merge 5085`・`gh pr merge fix/typo` は、リモートが 1 つでも、`.git/config` に `gh-resolved` が無くても、コマンドを示さず URL か `-R` と番号を求める（受け入れ条件 1）。短い SHA（例: 7 桁）と `$SHA` の `--match-head-commit`、`gh pr merge "$PR"`・`` gh pr merge `cat pr` ``・`gh pr merge fix/{a,b}`・`gh pr merge 'fix/*'`・`a'b;c` の対象、`-R "$REPO"` のマージ先、`GH_HOST=ghe.example.com`、URL のホストが `github.com` でないときはコマンドを示さない。`--disable-auto`・`--auto`・`--admin`・`--delete-branch`・`--squash --rebase`・`--squash=false` では、コマンドを示さず指定の名前を示す。作業中のリポジトリと同じ `-R <自分のリポジトリ>` を付けて対象を省いた呼び出しでも、`--pr-head` を示さず対象を補うよう案内する。作業ツリーの設定を読めない（`unknown`）呼び出しと、マージ先を明示せずに cd の先を決められない・作業ディレクトリがリポジトリでない呼び出しは、止めない（受け入れ条件 3）。`-R other/repo` か別のリポジトリの PR の URL を指定した呼び出しは、作業ツリーの設定が `manual` でも止め、`--repo other/repo` を付けた案内を出す。リポジトリでないディレクトリと、cd の先を決められない呼び出しでも、`-R other/repo` を指定していれば止め、同じ案内を出す |
| `check` | head によらず（`fix/typo`・`sprint/5133-x`・`release/v11.2.2`）止める。作業ツリーとリモート追跡ブランチの設定が違っても止める（受け入れ条件 2） | 届け先が手動だけの設定では止めない（受け入れ条件 6） | 証跡のマーカーを含むコメントを書く呼び出しは、これまでどおり止める（受け入れ条件 7） |
| `host_of_url` | https・ssh・scp の形のホストを返す | ポート付きの ssh の URL | 形の違う文字列は None |
