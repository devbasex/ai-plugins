# #5133 の詳細設計: 工程の PR の見分けと、承認を省く判定を `ndf ci merge` に置く

設計文書 [issue-5133-design.md](./issue-5133-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。なぜ GitHub の head と PR を開いてからの設定の版で見分けるか、hook で承認を省かない理由、採らなかった案は設計文書にあり、ここでは繰り返さない。「工程の PR」「工程の外の PR」「PR を開いてからの設定の版」などの語は、設計文書の「用語」の意味で使う。別ファイルにしたのは、新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるためである。

この文書で使う、既存の仕組みの呼び名は次のとおりである。

| 呼び名 | 意味 |
| --- | --- |
| 提示 | 承認資料を利用者に示したことを、PR のコメントに残した記録 |
| 承認に結び付いた項目・結び付けの無い項目 | merge queue の項目のうち、提示とその承認の回答に結び付けて（`ndf ci merge --approved-config`）入れたものが前者、結び付けずに入れたものが後者である。キューの検査は、これまで後者の多くを照らさずに通していた |
| `--production-gate` の形で終える | 承認が要るのに有効な証跡が無いとき、マージせずに `--production-gate` の値で決まる結果を返して終えること（`stop`: 承認待ちで止まる、`defer`: マージせずに ok、`stale`: `approval_stale` で止まる） |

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
│   ├── ci_queue.py
│   ├── core/
│   │   ├── merge_method.py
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
    │   ├── test_ci_cli_queue_check.py
    │   ├── test_github_pull.py
    │   └── test_github_rules.py
    ├── core/
    │   ├── test_production_merge.py
    │   └── test_release_config.py
    └── domains/
        ├── hooks/test_strict.py
        └── release/test_process_pulls.py *
```

依存の向き:

- `ci_cli.py` と `ci_queue.py` が、見分けの部品 `process_pulls.py`（通信しない）と、GitHub から版を読む `core/release_config.py` を呼ぶ
- `process_pulls.py` は `names_decide.py`（書式との照合）と `progress/model.py`（ブランチの接頭辞の表）だけを読む。通信もファイルの書き込みもしない
- `core/production_merge.py` は標準ライブラリだけで書いたまま、`process_pulls.py` を読まない。見分けの結果を真偽の値で受ける
- hook（`strict.py`）は `process_pulls.py` も `release_config.py` も読まない
- 循環は無い

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/release/process_pulls.py` | 新設 | head のブランチ名と設定の版の並びから、工程の PR かを 3 値で返す | `names_decide`、`progress.model` | `ndf.domains.release.process_pulls`、`Kind` | `classify`・`judge`・`section_of`・`prefixes`（新設） |
| `plugins/ndf/src/ndf/domains/release/names_decide.py` | 変更 | 書式との形だけの照合を足す | `branch_strategy` | `ndf.domains.release.names_decide` | `fits_branch_form`（新設）、`_pattern`（変更） |
| `plugins/ndf/src/ndf/domains/worktree/merged_decide.py` | 変更 | スプリントの接頭辞を進行の表から読む | `progress.model` | `ndf.domains.worktree.merged_decide` | 定数 `SPRINT_PREFIX` |
| `plugins/ndf/src/ndf/core/production_merge.py` | 変更 | 承認の要否に、工程の外の PR の経路を足す | `identity` | `ndf.core.production_merge` | `may_skip`（新設）、`needs_approval`（変更） |
| `plugins/ndf/src/ndf/adapters/github_pulls.py` | 変更 | PR の作成時刻と、複数のコミットの 1 ファイルを読む照会の文を持つ | — | `Pull` | `Pull.from_rest`・`Pull.from_graphql`（変更）、`FILES_AT`（新設） |
| `plugins/ndf/src/ndf/adapters/github.py` | 変更 | 複数のコミットの 1 ファイルの本文を 1 回の照会で読む | `github_pulls` | `GitHub` | `files_at`（新設） |
| `plugins/ndf/src/ndf/core/release_config.py` | 変更 | マージ先のブランチの更新履歴から、PR を開いてから有効だった設定の版を読み、キューのグループの設定の本文も読む | `GitHub` | `PullState`・`QueueGroup`・`Versions` | `config_versions`・`versions_since`・`effective_commits`（新設）、`_pull_of`・`read_queue_group`・`read_pair`（変更） |
| `plugins/ndf/src/ndf/adapters/github_merge.py` | 変更 | 設定の読み取りと送信の直前の確かめで、マージ先のブランチの先端のコミット ID も返す | — | `FileAt`・`MergeExpect` | `FileAt`（項目 `tip`）、`Rejudging` の呼び出し（`tip` を渡す） |
| `plugins/ndf/src/ndf/ci_cli.py` | 変更 | `ndf ci merge` で見分けを呼び、工程の外なら承認を求めない | `process_pulls`、`release_config`、`production_merge`、`ci_queue`、`merge_method` | `ndf.ci_cli`、`_Held`・`_Rejudge` | `_outside`・`_queue_unchecked`・`_head_target`（新設）、`_add_merge`・`_invalid_args`・`_target`・`_held_mismatch`・`_before_reading`・`_approved_by`・`_approval_of`・`_merge`・`_send_merge`・`_Rejudge.__call__`（変更） |
| `plugins/ndf/src/ndf/ci_plan.py` | 変更 | `strict` の早送りで、承認を省くときは設定の blob が同じでも判定し直す。判定し直しには本文でなく読み直した `FileAt`（先端のコミット ID を含む）を渡す | — | `ndf.ci_plan` | `strict_fast_forward`（変更） |
| `plugins/ndf/src/ndf/core/merge_method.py` | 変更 | 必須のチェックのジョブが、配るテンプレートと同じ形で、結び付けの無い項目を見分ける引数を付けてキューの検査を必ず打つかを返す | — | `ndf.core.merge_method` | `unbound_checking`（新設）、定数 `UNBOUND_FLAG`（新設） |
| `plugins/ndf/skills/release/assets/workflows/ndf-release-queue-check.yml` | 変更 | 配るキューの検査のテンプレートで、`ndf ci queue-check` に `--judge-unbound` を付ける | — | — | — |
| `plugins/ndf/contracts/schemas/io/ci.args.schema.json` | 変更 | `queue-check` の引数に `--judge-unbound` を足す | — | — | — |
| `plugins/ndf/src/ndf/ci_queue.py` | 変更 | キューの検査で、結び付けの無い項目も見分ける | `process_pulls`、`release_config`、`production_merge` | `ndf.ci_queue` | `_unbound_refusal`（新設）、`queue_check`・`_unbound`（変更） |
| `plugins/ndf/src/ndf/domains/hooks/strict.py` | 変更 | 直の `gh pr merge` を止めるときに、対象を付けた `ndf ci merge` を案内する | `identity`、`production_merge`、`git_parse` | `MergeCall`・`ShellContext` | `_guide`・`_current_branch`・`_remote_url`・`host_of_url`（新設）、`judge`（`GH_HOST` を渡すだけ）・`check`・`_merge_call`・`_assigned`（旧 `_assigned_gh_repo`）・`_moved`・`_first_denial`・`_call_verdict`・`_judge`・`_remote_slug`（変更） |
| `plugins/ndf/contracts/domains/env.json` | 変更 | 環境変数 `GH_HOST` の行（キー `gh-host`）を足す | — | — | — |
| `plugins/ndf/contracts/hooks/guards.json` | 変更 | `merge-production` の要約に、止めるときに `ndf ci merge` を案内することを足す | — | — | — |
| テスト（上のツリーの `tests/`） | 変更・新設 | 下の「単体テストの観点」を縛る | — | — | — |

`env.json`・`adapters/github.py`・`adapters/github_pulls.py`・`core/release_config.py` と、そのテストの `test_github_pull.py`・`test_release_config.py` は、詳細設計でコードを読んで足した。次の 4 つを読むためである。

| 読む値 | 今のコードで読めない理由 |
| --- | --- |
| PR の作成時刻 | `Pull` に無い |
| PR を開いてからマージ先のブランチが指したコミットと、その設定 | ブランチの更新履歴は `GitHub.branch_activity` で読めるが、各コミットの設定をまとめて読む関数と、有効だった版を特定する関数が無い |
| キューのグループの設定の本文 | `QueueGroup` は oid だけを持つ |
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
  - 事後条件: `classify(head, [section_of(now)])` が `OUTSIDE` でなければ、その値を返し `history` を呼ばない。`OUTSIDE` なら `history()` を呼ぶ。戻り値が None なら `UNDECIDED` を返す。並びがあれば `classify(head, [section_of(now), *map(section_of, 並び)])` を返す
  - 副作用: 無し（`history` の中の通信は呼び手が渡す）

### 処理の手順

`classify` が 1 つの版（`branch_strategy` のセクション）に当てる判定は次のとおりである。

| 条件 | 結果 |
| --- | --- |
| セクションが dict でない、`release` が dict でない、`release.branch` が文字列でない（キーが無いときは既定 `release/v{version}`）、`branches` が dict でない | 読めない版 |
| `fits_branch_form(release.branch, head)` が真 | 合う |
| `branches.base` が空でない文字列で、`branches.production` と違い、head と同じ | 合う |
| ほか | 合わない |

- 繰り返しの終わる条件: 合う版が見つかった時点で `PROCESS` を返して終える
- 計算量の注意: 版の数は「PR を開いた後にマージ先のブランチが更新された回数 + 2」（今の設定・作成時の版・更新後の各版）で、照合は版ごとに正規表現 1 回である

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 工程の head の接頭辞 | 設定値 | `plugins/ndf/contracts/workflow/progress.json` の `branch_prefixes` の `sprint`・`design`（`progress.model.branch_prefix` で読む） | `sprint/`・`design/` |
| `SPRINT_PREFIX` | 定数 | `merged_decide.py`（値は上の表から import の時点で読む。文字列リテラルを消す） | `sprint/` |
| 書式との形だけの照合の形 | 定数 | `names_decide.py` の `_LOOSE_VERSION_FORM` | `.+` |

接頭辞を進行の表から読むのは、ブランチを作る側と見分ける側が同じ値を読むためである（設計文書の「影響と危険」の「壊れうる箇所」）。作る側は `progress.model.branch_prefix` で、設計 PR の作り直しのブランチ `design/<番号>-redo-…` を作る `redo_decide.branch_name` などが使う。`design/` は、詳細設計で工程が付ける head を調べて足した（設計文書の決定 1 の表の 1 行目と「未確認のまま残ること」の 1 行目）。進行の表の `issue`（`feat/`）は課題のブランチで、マージ先がスプリントブランチなので本番の判定に当たらない。`release`（`release/`）は、リリースブランチの書式（`release.branch`）で見分けるので接頭辞には入れない。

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

満たす決定: 決定 1・決定 2、受け入れ条件 3・4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `may_skip` | `plugins/ndf/src/ndf/core/production_merge.py` | 新設 | `may_skip(v: Verdict) -> bool` | 工程の外なら承認を省ける判定の値か（`AUTOMATIC`・`UNSET`）を返す |
| `needs_approval` | 同上 | 変更 | `needs_approval(v: Verdict, outside: bool = False) -> bool` | 承認の要否。`outside` が真で `may_skip(v)` が真なら偽を返す |

- `reaches_production` は `needs_approval(v)`（`outside` を渡さない）のままにする。承認資料の「本番へ反映され得る」の値は、工程の外かどうかで変えない
- `needs_approval` は真偽の値だけを受け、`process_pulls` を読まない。hook が標準ライブラリだけでこのモジュールを読むためである（`strict.py` の docstring）

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `_SKIPPABLE` | 定数 | `production_merge.py` | `frozenset({Verdict.AUTOMATIC, Verdict.UNSET})` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `may_skip` | `needs_approval`・`_NEEDS_APPROVAL` | ファイルを読んだ | 使えない。`UNKNOWN` は承認が要るが省けない値なので、別の集合が要る（設計文書の「判定の値ごとの扱い」） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `needs_approval` | `AUTOMATIC`・`UNSET` は `outside` が偽なら真、真なら偽 | `UNKNOWN` は `outside` によらず真。`MANUAL`・`NOT_PRODUCTION` は偽 | — |

## GitHub から読む値（`github_pulls.py`・`github.py`・`release_config.py`）

満たす決定: 決定 1・決定 3、受け入れ条件 3・5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Pull`（項目 `created_at`） | `adapters/github_pulls.py` | 変更 | `created_at: str = ""`。`PULL_FIELDS` に `createdAt` を足し、`from_rest` は `created_at`、`from_graphql` は `createdAt` を読む | PR の作成時刻を持つ |
| `FILES_AT` | 同上 | 新設 | GraphQL の文を組む関数（コミットごとに別名を付けた `object(oid:)` の `file(path:)` を 1 つの要求に並べる） | 複数のコミットの 1 ファイルの本文を選ぶ |
| `GitHub.files_at` | `adapters/github.py` | 新設 | `files_at(self, commits: Sequence[str], path: str) -> list[Optional[str]]` | 各コミットの `path` の本文を、渡した順に 1 回の照会で返す |
| `FileAt`（項目 `tip`） | `adapters/github_merge.py` | 変更 | `tip: Optional[str] = None` を足す。`branch_file_with` と送信の直前の確かめの照会で、ブランチの `target { oid }` も読む | 設定を読んだ時点のマージ先のブランチの先端のコミット ID を持つ。履歴がこのコミットまでつながるかの照合に使う |
| `Versions` | `core/release_config.py` | 新設 | `class Versions(NamedTuple)`: `texts: list[Optional[str]]`、`tip: str`、`last_id: int` | 確かめた設定の版の本文と、履歴の中で確かめたマージ先の先端のコミット ID と、読んだ更新のうち最も新しい項目の ID（Activity API の `id`） |
| `effective_commits` | 同上 | 新設 | `effective_commits(updates: Iterable[dict], since: Callable[[dict], bool], tip: str) -> Optional[tuple[list[str], int]]` | ブランチの更新（`GitHub.branch_activity` の新しい順の各項目）から、起点の時点でブランチが指していたコミットと、それ以後にブランチが指した各コミットを古い順に返し、読んだ最も新しい項目の ID を添える。起点は `since` が真を返す最初の項目（PR の作成時刻より前の更新、または前回読んだ最も新しい項目と ID が同じ項目）。特定できなければ None |
| `config_versions` | 同上 | 新設 | `config_versions(hub: GitHub, base_ref: str, created_at: str, tip: Optional[str]) -> Optional[Versions]` | PR を開いてからマージ先のブランチで有効だった設定（`.ndf/project.json`）の版を返す。読めなければ None |
| `versions_since` | 同上 | 新設 | `versions_since(hub: GitHub, base_ref: str, created_at: str, held: Versions, tip: Optional[str]) -> Optional[Versions]` | 前回読んだ最も新しい更新（ID が `held.last_id` の項目）より後の更新だけを読み、`held.texts` に足して返す。その項目まで遡れなければ `config_versions` で全件を読み直す |
| `PullState`（項目 `created_at`）・`_pull_of` | 同上 | 変更 | `created_at: str` を足す | キューの検査が PR の作成時刻を読めるようにする |
| `QueueGroup`（項目 `base_text`）・`read_queue_group` | 同上 | 変更 | `base_text: Optional[str] = None` を足す。照会の `base` の選択で `oid` に加えて `text` を読む | キューの検査がグループのマージ先の設定の本文を読めるようにする |

設定の版を、コミットの作成時刻ではなくマージ先のブランチの更新履歴（GitHub の Activity API。`GET /repos/{owner}/{repo}/activity?ref=refs/heads/<ブランチ>`）から特定する。コミットの作成時刻で絞ると、設定を変えたコミットが PR より前に作られ、PR を開いた後に fast-forward でマージ先へ入った場合に、PR を開いた時点で有効だった旧設定を落とすためである。更新履歴の各項目は、項目の ID（`id`）、ブランチが指していたコミット（`before`）、更新後のコミット（`after`）、更新の時刻（`timestamp`）を持つ。

- `effective_commits`
  - 事前条件: `updates` は新しい順。`tip` は判定に使ったマージ先のコミット ID（`ndf ci merge` では設定を読んだ時点の先端 `FileAt.tip`、キューの検査ではグループのマージ先 `merge_group.base_sha`）
  - 事後条件: 新しい順に、起点の項目（`since` が真を返す最初の項目）に当たるまで読む。当たったら読むのをやめる
    - 起点の項目に当たらないまま一覧が終われば None。空の応答もこれに当たる。保存期間の外などで、起点まで遡れたと確かめられないためである
    - 隣り合う項目で、新しい側の `before` と古い側の `after` が違えば None（履歴に抜けがある）
    - 読んだ項目の `after`（起点の項目を含む）のどれも `tip` でなければ None。マージ先を読んだ時点と Activity API が返した時点が違い、判定に使ったコミットまで履歴がつながると確かめられないためである。`tip` より新しい項目は版に含める（版が増えると承認を求める側へしか倒れない）
    - 起点より新しい項目が無ければ、空の並びを返す（起点から後にブランチは動いていない）。空の並びを返すのは、起点の項目を確かめられたときだけである
    - 起点より新しい項目があれば、起点の項目の `after`（起点の時点の先端）と、より新しい各項目の `after` を古い順に返す
    - 添える ID は、読んだ項目のうち最も新しいものの `id` である（起点より新しい項目が無ければ起点の項目の `id`）
  - 副作用: 無し（一覧は呼び手が渡す。`branch_activity` は反復子なので、読むのをやめた後のページは取得しない）
- `GitHub.files_at`
  - 事後条件: 戻り値の長さは `commits` と同じ。ファイルが無いコミットは None
  - 副作用: GraphQL の照会 1 回。重なるコミットは 1 回だけ選ぶ
- `config_versions`
  - 事後条件: `created_at` か `tip` が空、`effective_commits` が None、`branch_activity` か `files_at` が `GitHubError` を投げたら None。起点は時刻が `created_at` より前の最初の項目。ほかは、`effective_commits` が返したコミットの並び `commits` と ID `last_id` から `Versions(files_at(commits, PROJECT_FILE), tip, last_id)` を返す。`commits` が空なら本文を照会せず `Versions([], tip, last_id)` を返す
- `versions_since`
  - 事後条件: 起点を、ID が `held.last_id` の項目にして `effective_commits` を呼ぶ。コミットではなく更新の項目そのもので照らすのは、先端が A → B → A と動いたときに、最後の A への更新を前回の確認位置と取り違えないためである。並びが得られたら、起点より新しい項目の `after` の本文だけを `files_at` で読み、`Versions(held.texts + 読んだ本文, tip, 新しい last_id)` を返す。起点より新しい項目が無ければ本文を照会しない
  - 事後条件: ID が `held.last_id` の項目まで遡れない・履歴に抜けがある・`tip` を確かめられないときは、`config_versions(hub, base_ref, created_at, tip)` で全件を読み直した結果を返す（全件でも特定できなければ None で、承認を求める）
  - 副作用: Activity API の照会（1 ページあたり 1 回）。前回から更新が少なければ 1 ページで終わる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `GitHub.files_at` | 照会の失敗 | 通信・権限・GraphQL の誤り | `self.graphql` | 呼び出し元へ返す（`GitHubError`） | — | 再実行できる |
| `config_versions` | 更新履歴を読み切れない | `branch_activity` が `github.list-pages` ページを超えた・通信の失敗 | `branch_activity` | 既定値で続ける（None） | 下の行と同じ | 再実行しても同じことがある。承認を得てマージする |
| `config_versions` | 有効だった版を特定できない | 履歴に抜けがある・PR を開いた時点まで遡れない（空の応答を含む）・判定に使ったコミットが履歴に無い・作成時刻か先端のコミットが空・上の 2 つ | `effective_commits`・`config_versions` | 既定値で続ける（None。`judge` が `UNDECIDED` にし、承認を求める側へ倒す） | `ndf ci merge` が承認待ちで終える | 再実行できる |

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
| `versions_since` | 前回読んだ最も新しい項目の後の更新 1 件だけを読み、その本文を `held.texts` に足す | 前回の後に更新が無ければ本文を照会しない。前回の後に先端が A → B → A と動いたら、B と A の両方の本文を足す（最後の A への更新を起点と取り違えない） | 前回の項目の ID まで遡れない・抜けがあれば、`config_versions` で全件を読み直す |
| `GitHub.files_at` | 3 つのコミットの本文を渡した順に返す | 同じコミットを 2 回渡しても照会では 1 回選ぶ。ファイルの無いコミットは None | 照会の失敗は `GitHubError` |
| `config_versions` | 特定したコミットの本文を返す | `created_at` か `tip` が空なら照会せず None。作成後の更新が無ければ `files_at` を呼ばず本文の空の並び | `branch_activity` が `GitHubError` なら None。`effective_commits` が None なら None |
| `read_queue_group` | `base_text` に本文を読む | 設定が無いコミットなら None | — |

## `ndf ci merge`（`ci_cli.py`）

満たす決定: 決定 1・決定 2・決定 3、受け入れ条件 1・3・4・5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_add_merge` | `plugins/ndf/src/ndf/ci_cli.py` | 変更 | 変えない | 引数 `--pr-head <ブランチ名>`・`--match-head-commit <SHA>` を足す |
| `_invalid_args` | 同上 | 変更 | 変えない | 下の「処理の手順」の組み合わせを `invalid` で止める |
| `_target` | 同上 | 変更 | 変えない | `--pr-head` なら `_head_target` を呼ぶ |
| `_head_target` | 同上 | 新設 | `_head_target(hub: GitHub, args: argparse.Namespace) -> Pull \| dict` | `--repo` のリポジトリで head が `--pr-head` の開いた PR がちょうど 1 件なら返し、ほかは止まる結果を返す |
| `_held_mismatch` | 同上 | 変更 | 変えない | `--match-head-commit` が PR の head を指さなければ `refused` の結果を返す |
| `_before_reading` | 同上 | 変更 | 変えない | `--match-head-commit` だけが合わないときは、マージキューから外さずに止まる。これまでの承認した対象・レビューを経た HEAD との不一致は、これまでどおり外す |
| `_outside` | 同上 | 新設 | `_outside(hub: GitHub, pull: Pull, now: FileAt, held: Optional[Versions] = None) -> tuple[bool, Optional[Versions]]` | `process_pulls.judge` が `OUTSIDE` を返すか（第 1 要素）と、確かめた版（第 2 要素）を返す。呼び手は必ず展開し、承認の要否には第 1 要素だけを使う（タプルのまま真偽に使うと `(False, None)` も真になる）。履歴は、`held` が無ければ `release_config.config_versions`、あれば `versions_since` で読む |
| `_queue_unchecked` | 同上 | 新設 | `_queue_unchecked(hub: GitHub, pull: Pull, pinned: Optional[_Pinned] = None) -> _QueueState` | マージ先が merge queue を持ち、キューの検査で見分け直せない構成か（`unchecked`）と、読んだ固定の workflow（`pinned`）を返す。見分け直せない構成で承認を省かない理由は設計文書の決定 3 |
| `_Pinned`・`_QueueState` | 同上 | 新設 | `_Pinned(NamedTuple)`: `pin: merge_method.RuleWorkflow`、`text: Optional[str]`。`_QueueState(NamedTuple)`: `unchecked: bool`、`pinned: Optional[_Pinned]` | 規則が固定した workflow とその本文を、送信の直前の確かめで使い回すために持つ |
| `unbound_checking` | `core/merge_method.py` | 新設 | `unbound_checking(text: Optional[str]) -> bool` | 必須のチェックが、配るテンプレートと同じ形で、`merge_group` のときに `ndf ci queue-check --judge-unbound` を 1 つのコマンドとして必ず実行するか |
| `_approved_by` | 同上 | 変更 | `_approved_by(args, hub, pull, target, verdict, seen=None, outside: bool = False)` | `needs_approval(verdict, outside)` で承認の要否を決める |
| `_approval_of` | 同上 | 変更 | `_approval_of(args, hub, pull, target, pair, verdict, outside: bool)` | `outside` を `_approved_by` へ渡す |
| `_merge` | 同上 | 変更 | 変えない | 判定の後に `outside` を決めて渡す。`--match-head-commit` は最初に読んだ PR の head の照合に使う。照合に通ったら、送信時の期待 SHA にはその head の完全な SHA を使う |
| `_Held`（項目 `outside`・`versions`・`workflow`） | 同上 | 変更 | `outside: bool = False`、`versions: Optional[Versions] = None`、`workflow: Optional[_Pinned] = None` を足す | 初めの判定で承認を省いたかと、そのとき確かめた設定の版と、固定の workflow の本文を、送信の直前の確かめへ引き継ぐ |
| `_Rejudge.__call__` | 同上 | 変更 | `__call__(self, now: FileAt) -> Optional[MergeOutcome]`（本文に加えて先端のコミット ID を受ける） | 読み直した設定で見分け直し、`needs_approval(again, outside)` で承認の要否を決める |

- `_merge`
  - 事後条件: `is_outside, versions = _outside(hub, pull, pair.base)` と展開する。`outside` は、`may_skip(verdict)` が真で、`is_outside` が真で、`_queue_unchecked(...).unchecked` が偽のときだけ真。`versions` は `_Held.versions` に、`_queue_unchecked(...).pinned` は `_Held.workflow` に入れる。`may_skip(verdict)` が偽なら `_outside` も `_queue_unchecked` も呼ばない（照会を増やさない）
  - 事後条件: `outside` が真でも、`_approval_of` の `ci_plan.bound_of`・`ci_plan.bound_check`・`trail.cd_now`・`trail.cd_mvv_stale` と、そのための `hub.comments` の読み取りはこれまでどおり行う。省くのは `_approved_by` の中の承認の証跡の探索（`_approval`）だけで、`needs_approval(verdict, outside)` が偽のときに起きる。`_approval_of` は判定の値（`manual`・`not_production` を含む）と `outside` によらず、これまでどおり呼ぶ。承認の後に設定が `manual` へ変わった PR を、古い `--approved-config` でマージさせないためである（`ci_plan.bound_check` が `approval_stale` で止める）
  - 事後条件: `--match-head-commit` は、初めに読んだ PR の head と前方一致で照らすことだけに使う。照らして通ったら、`expect_head` には初めに読んだ完全な SHA（`pull.head_sha`）を使う。短い値を送信時の期待 SHA に使うと、照らした後に同じ短い SHA で始まる別のコミットへ PR が更新されたときに、そのコミットをマージしてしまうためである
  - 事後条件: `outside` が真なら、通常のマージでも `strict` の早送りでも、送信の直前の確かめで設定の blob が初めと同じでも `_Rejudge` を呼ぶ。通常のマージは `MergeExpect` の `always` を真にし、早送り（`ci_plan.strict_fast_forward`）は呼ぶ条件に `rejudge.held.outside` を足す。blob が同じでも、待つ間に設定が変わって元へ戻ると、その間の版で工程の PR に当たることがあるためである
- `_Rejudge.__call__`
  - 事後条件: `may_skip(again)` が真で、`self.held.outside` が真なら、`is_outside, _ = _outside(self._hub, self._pull, now, self.held.versions)` と展開し、`outside = is_outside and not _queue_unchecked(self._hub, self._pull, self.held.workflow).unchecked` を送信の直前に求め直す。履歴は、初めの判定で読んだ最も新しい更新の項目（`held.versions.last_id`）より後の差分だけを読み、その項目まで遡れなければ全件を読み直す（理由は下の「送信の直前に読む履歴」）。初めに読んだマージ方式と必須のチェックの構成は使い回さない。待つ間にルールセットが変わり、検査の無い merge queue へ変わることがあるためである。工程の PR に変わった・構成を確かめられない・見分け直せない構成に変わったときは、これまでどおり証跡を探し、無ければ `_REJUDGED` で止まる
  - 事後条件: `self.held.outside` が偽なら、これまでどおり `needs_approval(again)` で決める（初めに証跡を求めた PR は、送信の直前に承認を省く側へ変えない）
  - 副作用: 承認を省く送信の直前に足す照会は、下の表のとおりである

| 送信の直前に読む情報 | 照会の回数 | 読み直す理由・使い回す条件 |
| --- | --- | --- |
| 規則の一覧（`hub.branch_rules`） | 1 ページあたり 1 回、最大 `github.list-pages` 回 | 待つ間にルールセットが変わり、検査の無い merge queue になることがある。使い回さない |
| GitHub Actions のアプリの ID（`github_queue.actions_app_id`） | 0 回 | `ndf ci merge` は `github.com` の PR だけを扱い、`github.com` では定数を返すので照会しない |
| 規則が固定した workflow の本文 | 0 回か 1 回 | 本文はリポジトリの ID・パス・コミットの SHA で決まり、同じ SHA なら変わらない。規則が固定した 3 つの値が `_Held.workflow` と同じなら使い回し、違うときだけ読む |
| マージ先のブランチの更新履歴 | 1 ページあたり 1 回。初めの判定の後の更新が 1 ページに収まれば 1 回 | 下の「送信の直前に読む履歴」 |
| 設定の本文 | 0 回か 1 回 | 初めの判定の後にブランチが更新されたときだけ読む |

規則の一覧を毎回読み直す代わりに、初めに読んだ規則を使い回す案は採らない。待つ間の規則の変更を見落とし、検査の無い merge queue へ承認なしで入れてしまうためである。

#### 送信の直前に読む履歴

送信の直前の判定し直しでは、初めの判定で読んだ最も新しい更新の項目より後の更新履歴だけを読む。初めの判定の後に増えた版だけを足せば、PR を開いてからの版がそろうためである。起点はコミットではなく項目の ID で照らす。先端が同じコミットへ戻る更新（A → B → A）でも、途中の版を読み落とさないためである。

| 案 | 送信の直前に足す照会 | 採否 |
| --- | --- | --- |
| PR を開いた時点までの履歴を毎回読み直す | Activity API を、PR を開いてからの更新の数に応じて最大 `github.list-pages` 回、設定の本文を最大 1 回 | 採らない。初めの判定と同じ照会を繰り返すだけで、確かめられる範囲は差分の案と同じである |
| 初めに読んだ最も新しい更新の項目から後の差分だけを読み、その項目まで遡れなければ全件を読み直す | 多くは Activity API 1 回。設定の本文は、初めの判定の後に更新があったときだけ 1 回 | 採る。安全性は同じで照会が少ない（MVV バージョン 11 の Value 2「費用が増える仕組みを足すときは、その理由と代わりの案が示される」） |

### 処理の手順

`_invalid_args` が止める組み合わせ（足すもの）:

| 条件 | 結果 |
| --- | --- |
| `--pr-head` と `--branch` か `--pr` を同時に渡した | `invalid`（「--pr-head は --branch・--pr と同時に使えない」） |
| `--pr-head` の値に `:` がある（`<所有者>:<ブランチ>`） | `invalid`（「フォークの PR は番号か URL で指定する」） |
| `--match-head-commit` を `--pr` も `--pr-head` も無しで渡した | `invalid` |
| `--match-head-commit` が 7〜40 桁の 16 進でない | `invalid` |
| `--branch`・`--pr`・`--pr-head` のどれも無い | `invalid`（これまでの「--branch か --pr のどちらか」に `--pr-head` を足す） |

`_merge` の承認の要否（設計文書の「判定の値ごとの扱い」を関数へ下ろしたもの）:

| 判定の値 | `_outside` | `_queue_unchecked` | `outside` | 承認 |
| --- | --- | --- | --- | --- |
| `automatic`・`unset` | 真 | 偽 | 真 | 求めない |
| `automatic`・`unset` | 真 | 真 | 偽 | 証跡を求める |
| `automatic`・`unset` | 偽（工程の PR・決められない） | 呼ばない | 偽 | 証跡を求める |
| `unknown` | 呼ばない | 呼ばない | 偽 | 証跡を求める |
| `manual`・`not_production` | 呼ばない | 呼ばない | 偽 | 求めない |

`_queue_unchecked` は、`hub.branch_rules(pull.base_ref)` を読み、`method_facts_of(...).queue` が偽なら偽を返す。真なら次のどちらかで真を返す。規則か workflow の定義を読めない（`GitHubError`）ときも真を返し、承認を求める側へ倒す。

- `merge_method.queue_checkable(rules, github_queue.actions_app_id(hub), 規則のワークフローの本文)` が空でない（これまでの照合: 起動の条件・ジョブ名・`ndf ci queue-check` の呼び出し）
- `merge_method.unbound_checking(規則のワークフローの本文)` が偽。必須のチェックが、結び付けの無い項目を見分ける NDF で動くと確かめられないときである。従来版の `_unbound` は工程の PR かを見分けずに通すので、従来版で動く workflow では承認を省けない

#### 必須のチェックが新しい判定を実行するかの確かめ方

必須のチェックが新しい判定を実行するかは、NDF の版番号ではなく、`ndf ci queue-check` に付けた引数 `--judge-unbound` で確かめる。新しい版の `ndf ci queue-check` はこの引数を受け、従来版は知らない引数として終了コード 2 で失敗する（`ci_cli` の `parse_args`）。引数を付けた workflow では、新しい版なら結び付けの無い項目を見分け、従来版なら検査が失敗して GitHub がその項目をキューから外す。どちらでも承認なしの工程の PR はマージされない。

`ndf ci merge` は workflow の形だけを確かめ、checkout する NDF の版は確かめない。そのため、従来版を固定して引数を付けた workflow での結果は、キューへ入れる前とキューの中で次のように分かれる。これをこの設計の契約にする。

| workflow の構成 | キューへ入れる前（`ndf ci merge`） | キューの中（`ndf ci queue-check`） |
| --- | --- | --- |
| 新しい版を固定し、引数を付けた | 工程の外の PR は承認を省いてキューへ入れる | 結び付けの無い項目を見分け、工程の PR・決められない項目を失敗にする |
| 従来版を固定し、引数を付けた | 工程の外の PR は承認を省いてキューへ入れる | 知らない引数で検査が失敗し、GitHub が項目をキューから外す。PR はマージされない。workflow の `ref` を新しい版に上げると通る |
| 引数を付けていない（版によらない） | 承認を求める（証跡が無ければ `--production-gate` の形で終える） | これまでどおり |

版番号で比べないのは、次の 2 つの理由による。

- 配るタグの書式（このリポジトリでは `ndf--v<版>`）は ai-plugins の宣言（`.ndf/project.json` の `branch_strategy.release.tag`）にあり、利用者のリポジトリで動く `ndf ci merge` からは読めない
- 見分ける判定を最初に含む版の番号は、この単位をマージした後のリリースで決まる。定数を足す PR の時点では、まだ決まっていない

`unbound_checking` は、配るテンプレートと同じ形の workflow だけを受け入れる。受け入れる形では、`merge_group` で必須のジョブが検査の手順を必ず実行し、その手順が `--judge-unbound` を `ndf ci queue-check` に渡し、検査の失敗がそのままジョブの失敗になる。`if` に `merge_group` という語があるか、`run` に引数の語があるかだけでは、これらを確かめられない。たとえば配るテンプレートの「Pass on pull requests」の手順は、`if` に `merge_group` を含むが、`merge_group` では実行されない。

次のすべてを満たすときだけ真を返す。1 つでも確かめられなければ偽を返し、承認を求める。

| 対象 | 条件 | 確かめる理由 |
| --- | --- | --- |
| workflow | `on` に `merge_group` があり、`defaults.run.shell` が無い | 検査が `merge_group` で起動し、既定のシェル（`bash -e`）で動くことを確かめる |
| ジョブ | `name` が必須のチェックの名前（`ndf-release-config`）のジョブがちょうど 1 つある | 2 つ以上あると、必須のチェックの結果をどちらが出すかを決められない |
| ジョブ | `if`・`needs`・`strategy`・`continue-on-error`・`defaults` が無い | ジョブ自体が飛ばされる（飛ばされたジョブは必須のチェックで成功と扱われる）、複数に分かれる、失敗を成功として扱う構成を除く |
| 検査の手順 | `run` に `ndf ci queue-check` を含む手順がちょうど 1 つある | 別の手順の呼び出しが従来の形で検査することを防ぐ |
| 検査の手順 | `if` が、空白を詰めて `github.event_name == 'merge_group'` と一致する | `merge_group` で必ず実行される条件だけを受ける。否定や別の条件との組み合わせは受けない |
| 検査の手順 | `continue-on-error`・`shell` が無い | 失敗を成功として扱う構成と、終了コードの扱いが既定と違うシェルを除く |
| 検査の手順の `run` | 折り返しを 1 行にまとめた後、`shlex.split` で語に分けられ、シェルの制御の語（`;`・`&&`・`\|\|`・`\|`・`&`・`>`・`<`・`$(`・バッククォート・改行）を含まない、1 つのコマンドである | 検査の終了コードが手順の終了コードになることを確かめる。複数のコマンドやパイプでは、検査の失敗が隠れることがある |
| 検査の手順の `run` | 1 語目が `ndf` か `/bin/ndf` で終わるパス、2・3 語目が `ci`・`queue-check`、4 語目以降に `--judge-unbound` がある | 引数が `ndf ci queue-check` に渡ることを確かめる |

この形に合わないスクリプト（複数のコマンド、変数で組み立てたコマンド、別のスクリプトの呼び出し）は、検査が実行されて失敗が伝わるかを確かめられないので、承認を求める。

どの NDF を checkout したかは照らさない。引数を受けたこと自体が、実行した `ndf ci queue-check` が新しい判定を持つことの確かめになるためである。

`queue_checkable` は承認に結び付いたマージの照合（`queue_refusal`）と共有しているので変えない。新しい判定の確かめは、承認を省くときだけに使う `unbound_checking` に分ける。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_head_target` | 開いた PR が無い | ブランチ名の誤り・PR が閉じた | `hub.open_pulls_of_head(args.pr_head, enough=2, base=args.base)` | 止める | `precondition`（「<ブランチ> の開いた PR が無い。PR の番号か URL を付けて打ち直す」） | 再実行できる |
| `_head_target` | 開いた PR が 2 件以上 | マージ先の違う PR が並ぶ | 同上 | 止める | `precondition`（「<ブランチ> の開いた PR が 2 件以上ある。`--pr <番号>` で打ち直す」） | 番号を付けて再実行する |
| `_held_mismatch` | head が `--match-head-commit` と違う | 確かめた後に push された・古い SHA を渡した | `git.sha_matches` | 止める。マージキューの登録は外さない（期待 SHA を満たさない操作を、別に承認を得て登録済みのマージに作用させない） | `refused`（「#<番号> の HEAD が --match-head-commit <SHA> と違う」） | 新しい head を確かめて再実行する |
| `_outside` | 履歴を読めない | `config_versions` が None | `process_pulls.judge` | 既定値で続ける（`UNDECIDED`。承認を求める） | 証跡が無ければ `--production-gate` の形 | 再実行できる |
| `_queue_unchecked` | 規則か workflow の定義を読めない | 通信・権限 | `hub.branch_rules`・workflow の本文の取得 | 既定値で続ける（真。承認を求める） | 同上 | 再実行できる |
| `_queue_unchecked` | 必須のチェックが新しい判定を実行すると確かめられない | workflow が配るテンプレートと同じ形でない（`--judge-unbound` が無い・必須のジョブが 2 つ以上・検査の手順の `if` が違う・`run` が 1 つのコマンドでない・`continue-on-error` がある など） | `merge_method.unbound_checking` | 既定値で続ける（真。承認を求める） | 同上 | workflow を新しいテンプレートの形にし、`ref` を `--judge-unbound` を受ける版のタグにすれば、承認を省ける |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `UNBOUND_FLAG` | 定数 | `core/merge_method.py` | `--judge-unbound`（`ci_queue.add_queue_check` は引数の名前をこの定数から読む。`merge_method` は `ci_queue` を読まないので循環しない） |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_merged` | これまでどおり `metrics.verdict` と、承認したときだけ `metrics.approved_by`。工程の外で承認を省いたマージは、`verdict` が `automatic`・`unset` で `approved_by` が無い結果として残る | 結果 JSON | token |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_head_target` | `GitHub.open_pulls_of_head`・`_open_pull` | `grep -n 'def _open_pull\|def open_pulls_of_head' plugins/ndf/src/ndf/ci_cli.py plugins/ndf/src/ndf/adapters/github.py` | `open_pulls_of_head` を使う（フォークの PR を除き、2 件目まで読めば足りる）。`_open_pull` は最新の 1 件を採るので使えない。`open_pulls_of_head` は、同じリポジトリの候補が 2 件そろうか一覧の終わりまでページを送るので、照会は 1 ページあたり 1 回、1 回の呼び出しで最大 `github.list-pages` 回になる（PR の番号で指定するこれまでの経路には無い照会） |
| `_outside` | `process_pulls.judge`・`release_config.config_versions` | 上の節 | 使う |
| `_queue_unchecked` | `ci_plan._queue_plan`・`merge_method.queue_checkable`・`queue_refusal`・`queue_workflow` | `grep -n 'queue_checkable\|def _queue_plan' plugins/ndf/src/ndf/ci_plan.py plugins/ndf/src/ndf/core/merge_method.py` | `queue_checkable` を使う。`queue_checkable` は必須のジョブが新しい判定を実行するかを照らさないので、`unbound_checking` を足して組で使う。`_queue_plan` は `merge.method` の照合と組で、結び付いたマージの止まる結果を返すので使えない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_merge` | head が `fix/typo` の PR を、`automatic` と `unset` で証跡なしにマージへ進める（受け入れ条件 4） | merge queue のマージ先で、キューの検査で見分け直せる構成なら承認を省き、見分け直せない構成なら証跡を求める。workflow の `ndf ci queue-check` に `--judge-unbound` が無ければ証跡を求める。短い `--match-head-commit` で照らして通ったときも、送信の期待 SHA は初めに読んだ完全な SHA | `sprint/`・版上げのブランチ・ベースブランチの PR は証跡が無ければ `--production-gate` の形で終える。`unknown` と、履歴を読めないときは証跡を求める（受け入れ条件 3・5）。`--approved-config` で承認した後にマージ先の設定が `manual` へ変わった PR は、`approval_stale` で止まる（照らし合わせを判定の値で飛ばさない） |
| `_Rejudge.__call__` | 設定が変わらなければ初めの判定のまま。承認を省く送信では、初めに読んだ最も新しい更新の項目より後の更新履歴だけを読む。再判定で工程の PR と分かれば、`_outside` の第 1 要素が偽なので止まる | 待つ間に書式が head に合う形へ変われば `_REJUDGED` で止まる。承認を省くときは、待つ間に設定が変わって元の内容へ戻り blob が同じでも、通常のマージと `strict` の早送りの両方で判定し直し、その間の版で head が合えば `_REJUDGED` で止まる | 旧書式の `release/v11.2.2` の PR を開いた後に書式を `rel-{version}` へ変えても、初めの判定でも判定し直しでも証跡を求める。待つ間にマージ先が検査付きの merge queue から検査の無い merge queue に変われば、送信の直前に証跡を求め、無ければ `_REJUDGED` で止まる。規則を読めなければ証跡を求める |
| `_head_target` | 開いた PR が 1 件なら、作業場所の `HEAD` によらずその PR の head でマージする | — | 0 件・2 件以上で止まる |
| `_held_mismatch`・`_before_reading` | `--match-head-commit` が head と同じなら進む | 短い SHA でも前方一致で進む | 違えば `refused`。キューに登録済みの PR でも `dequeue` を呼ばない |
| `_invalid_args` | — | — | 上の「処理の手順」の各行 |
| `unbound_checking`（`test_github_rules.py`。`queue_checkable` のテストと同じ所） | 配るテンプレート（`ref: ndf--v<版>` で `--judge-unbound` 付き）は真 | 検査の手順の `if` が `github.event_name != 'merge_group'` や別の条件との組み合わせなら偽。ジョブに `if`・`needs` があれば偽 | 引数の無い従来のテンプレート、別のジョブだけに引数がある構成、`ndf-release-config` のジョブが 2 つ、`continue-on-error` がある、`run` が `ndf ci queue-check --judge-unbound ... \|\| true` や `echo --judge-unbound; ndf ci queue-check ...` のように 1 つのコマンドでない、`shell` を変えている、YAML を読めないときは偽 |
| `_queue_unchecked` | 初めの判定で読んだ固定の workflow と規則の 3 つの値が同じなら、送信の直前に本文を読まない | 3 つの値のどれかが変われば本文を読み直す | 規則を読めなければ `unchecked` が真 |

テストは GitHub の応答を差し替えて確かめ、子のプロセスを起動しない（設計文書の「テスト設計」の後の段落）。作業場所の `HEAD` と作業ツリーの設定を工程の PR に見える形にしても結果が変わらないことで、「作業場所で見分けない」を縛る（受け入れ条件 3）。

## キューの検査（`ci_queue.py`）

満たす決定: 決定 3、受け入れ条件 5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `add_queue_check` | `plugins/ndf/src/ndf/ci_queue.py` | 変更 | 変えない | 引数 `--judge-unbound`（`merge_method.UNBOUND_FLAG`。値を取らない）を足す。結び付けの無い項目は引数の有無によらず見分ける。引数は、必須のチェックが新しい判定を実行することを `ndf ci merge` が workflow から確かめるための印である |
| `queue_check` | 同上 | 変更 | 変えない | 結び付けの無い項目に、読んだグループ（`group`）・マージ先・グループのマージ先のコミット（`--group-base`）を渡す |
| `_unbound` | 同上 | 変更 | `_unbound(hub: GitHub, group: release_config.QueueGroup, base: str, head: str, seen: Sequence[Authored]) -> dict` | これまでの提示の確かめの後に、`_unbound_refusal` が理由を返せば失敗にする |
| `_unbound_refusal` | 同上 | 新設 | `_unbound_refusal(hub: GitHub, group: release_config.QueueGroup, base: str, group_base: str) -> Optional[str]` | グループのマージ先の設定と、PR を開いてからの版で見分け、承認なしで通せなければ理由を返す |

### 処理の手順

`_unbound_refusal` の判定:

| グループのマージ先の設定（`group.base_text`）の判定 | 見分け（`process_pulls.judge`） | 結果 |
| --- | --- | --- |
| `needs_approval` が偽（`manual`・`not_production`） | 呼ばない | None（通す） |
| `unknown` | 呼ばない | 「マージ先の設定を読めない」 |
| `automatic`・`unset` | `OUTSIDE` | None（通す） |
| `automatic`・`unset` | `PROCESS` | 「工程の PR が承認との結び付けなしにキューにある」 |
| `automatic`・`unset` | `UNDECIDED` | 「工程の PR かを決められない」 |

見分けの `history` には `release_config.config_versions(hub, base, group.pull.created_at, group_base)` を渡す。`group_base` はグループのマージ先のコミット（`merge_group.base_sha`）で、設定の本文 `group.base_text` を読んだコミットと同じである。履歴がこのコミットまでつながると確かめられなければ `UNDECIDED` になり、検査は失敗する。読む履歴はマージ先のブランチの先端までで、グループのマージ先のコミットより後の版を含むことがある。版が増えると `PROCESS` に当たりやすくなるだけなので、承認を求める側へしか倒れない。

キューで前に別の項目が並ぶとき、`merge_group.base_sha` がマージ先のブランチのコミットか、前の項目の一時的なコミットかは、実装の最初に `gh api` で確かめる。一時的なコミットなら履歴に現れないので、結び付けの無い項目はキューで 2 番目以降に並ぶと失敗する。この失敗は承認を求める側（安全側）の誤りなので、実装はこの設計どおり失敗させて進める。通すように変えるかは、確かめた結果を詳細設計に書き足してから決め直す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_unbound` | 工程の PR・決められない項目 | 承認との結び付けの無いままキューへ入った | `_unbound_refusal` | 止める（`_fail`） | キューの検査が失敗し、GitHub がその項目をキューから外す | 承認を得て、結び付いたマージで入れ直す |

工程の PR を、証跡はあるが提示と結び付けずに merge queue へ入れる経路（`--approved-config` 無しの `ndf ci merge`）も、この検査で失敗する。設計文書の決定 3 の「工程の PR と決まった項目、決められない項目は失敗にする」のとおりである。merge queue へ入れる工程の PR は、提示に結び付いたマージ（`ci_plan._queue_plan` の経路）で入れる。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_unbound_refusal` | `production_merge.judge_project_text`・`process_pulls.judge`・`release_config.config_versions` | 上の節 | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_unbound` | head が `fix/typo` で、グループのマージ先の設定が `automatic` で、履歴が `merge_group.base_sha` までつながれば通す | `manual` なら head によらず通す | 承認を省いて足した後にグループのマージ先の書式が head に合う形へ変われば失敗する。`sprint/` の項目、設定を読めない項目、履歴を読めない項目、履歴に `merge_group.base_sha` が無い項目は失敗する |

## hook の案内（`strict.py`・`env.json`・`guards.json`）

満たす決定: 決定 2、受け入れ条件 1・2・3・6・7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `MergeCall` | `plugins/ndf/src/ndf/domains/hooks/strict.py` | 変更 | `repo: Optional[str]`、`repo_flag: bool = False`（`-R`・`--repo` で指定したか）、`host: Optional[str] = None`、`target: Optional[str] = None`、`match_head: Optional[str] = None`、`method: Optional[str] = None`、`unsupported: tuple[str, ...] = ()` | `gh pr merge` の呼び出しの、マージ先・明示したホスト・対象（番号・URL・ブランチ名）・`--match-head-commit` の値・マージの方式（`merge`・`squash`・`rebase`）・`ndf ci merge` で表せない指定の名前を持つ |
| `ShellContext` | 同上 | 変更 | `gh_host: Optional[str] = None` を足す | 文を打つ環境の `GH_HOST` を持つ |
| `check` | 同上 | 変更 | `check(raw_payload: object, root: str, gh_repo: Optional[str] = None, gh_host: Optional[str] = None) -> Optional[Verdict]` | hook の起動時の `GH_HOST` も受ける（`judge` が環境変数から渡す） |
| `_assigned` | 同上 | 変更（`_assigned_gh_repo` を改名） | `_assigned(words: List[str], name: str, current: Optional[str]) -> Optional[str]` | 語の並びの `<name>=<値>` の最後の値を返す。`GH_REPO` と `GH_HOST` に使う |
| `_moved` | 同上 | 変更 | 変えない | `export`・代入・`unset` で `GH_HOST` も移す |
| `_first_denial` | 同上 | 変更 | 変えない | 文の前の一時的な代入で `GH_HOST` も移す |
| `_merge_call` | 同上 | 変更 | `_merge_call(words: List[str], gh_repo: Optional[str] = None) -> Optional[MergeCall]`（変えない） | 値を取る引数（`-A`・`--author-email`・`-b`・`--body`・`-F`・`--body-file`・`-t`・`--subject`・`--match-head-commit`・`-R`・`--repo`）の値を対象と取り違えずに読み、上の項目を埋める。`-m`・`--merge`・`-s`・`--squash`・`-r`・`--rebase` を値の無い形か `=true` の形で 1 つだけ受けたら `method` に入れる。方式が 2 つ以上ある・`=false` の形・対象とマージ先と `--match-head-commit` と方式のほかの指定（`--disable-auto`・`--auto`・`--admin`・`-d`・`--delete-branch` と、`-A`・`-b`・`-F`・`-t` などの値を取る指定）は、指定の名前を `unsupported` に入れる |
| `_call_verdict` | 同上 | 変更 | 変えない | `ctx.gh_host` を `_judge` へ渡す |
| `_judge` | 同上 | 変更 | `_judge(here: Optional[Path], call: MergeCall, gh_host: Optional[str] = None) -> Optional[Verdict]` | 止める判定は変えず、止める理由を `_guide` の案内にする |
| `_guide` | 同上 | 新設 | `_guide(call: MergeCall, repo: Optional[str], host: Optional[str], branch: Optional[str]) -> str` | 決定 2 の表のとおり、打ち直すコマンドか、コマンドを示さない案内を返す |
| `_current_branch` | 同上 | 新設 | `_current_branch(repo_root: Path) -> Optional[str]` | `.git` の `HEAD`（linked worktree では `_linked_git_dir` が指す先の `HEAD`）を読み、`ref: refs/heads/<名前>` なら名前を返す。detached・読めないなら None |
| `_remote_url` | 同上 | 新設 | `_remote_url(repo_root: Path) -> Optional[str]` | リモートの URL（`_remote_slug` が読んでいた値） |
| `_remote_slug` | 同上 | 変更 | 変えない | `slug_of_url(_remote_url(repo_root))` |
| `host_of_url` | 同上 | 新設 | `host_of_url(url: str) -> Optional[str]` | git の URL（https・ssh・scp の形）のホスト |

- `_guide`
  - 事前条件: 呼ぶのは止めるときだけ
  - 事後条件: 下の「処理の手順」の表の 1 行の文を返す。コマンドは必ず `--repo` を付ける
  - 副作用: 無し（git もネットワークも使わない）

### 処理の手順

マージ先 `repo` は、`call.repo`（URL・`-R`・`--repo`・`GH_REPO`）、無ければ作業ディレクトリのリモート（`_remote_slug`）で決める。ホスト `host` は、URL・`-R`・`GH_REPO` に書いたホスト、無ければ `GH_HOST`、無ければリモートの URL のホスト（`host_of_url`）で決める。`_guide` は上から順に照らし、最初に当たった行の案内を返す。

| 条件 | 案内 |
| --- | --- |
| `repo` を決められない | これまでの案内（マージ先の clone へ cd して打ち直す） |
| `host` が `github.com` でない、または `GH_HOST` が `github.com` 以外 | `ndf ci merge` は `github.com` の PR だけを扱うこと、マージ先のホスト、そのホストの画面か承認を得た手順でマージすること。コマンドは示さない |
| `call.unsupported` が空でない | 表せない指定の名前と、`ndf ci merge` ではその操作を同じ条件で行えないこと、マージしたいならその指定を外して打ち直すこと。コマンドは示さない（設計文書の決定 2。`--disable-auto` をマージへ置き換えないため） |
| `call.match_head` があり、`git_parse.SHORT_SHA` に合わない（小文字にして照らす） | 確かめたコミットの SHA を `--match-head-commit` に書いて打ち直すこと。コマンドは示さない |
| `call.target` が番号か、PR の URL | `ndf ci merge --repo <repo> --pr <番号>` |
| `call.target` が `<所有者>:<ブランチ>` | PR の番号か URL を付けて打ち直すこと。コマンドは示さない |
| `call.target` がブランチ名 | `ndf ci merge --repo <repo> --pr-head <ブランチ名>` |
| `call.target` が無く、`call.repo_flag` が真（`-R`・`--repo` でマージ先を明示した。作業中のリポジトリと同じリポジトリでも当たる） | 対象（PR の番号か URL かブランチ名）を元の `gh pr merge` に補って打ち直すこと。コマンドは示さない。GitHub CLI はこの組み合わせを引数の誤り（`argument required when using the --repo flag`）で拒むので、元の呼び出しは何もマージしない。現在のブランチから `--pr-head` を組み立てると、別のリポジトリの同じ名前のブランチの PR をマージしてしまう |
| `call.target` が無く、`_current_branch` が名前を返した | `ndf ci merge --repo <repo> --pr-head <現在のブランチ>` |
| `call.target` が無く、現在のブランチを読めない | ブランチ名か番号を付けて打ち直すこと。コマンドは示さない |

コマンドを示す行では、`call.match_head` があれば `--match-head-commit <値>` を同じ値で付け、`call.method` があれば `--method <方式>` を同じ方式で付ける。`_judge` で止める 3 つの場面（作業ディレクトリのリモートと `call.repo` が違う・設定を読めない（`unknown`）・`automatic`）は、どれもこの案内を理由の後半に使う。止める判定（どの値で止めるか）は変えない。

- 繰り返しの終わる条件: 1 行目から順に照らし、最初に当たった行で終える
- 計算量の注意: 読むファイルは、対象を省いた呼び出しでの `HEAD` 1 つだけ増える。git は起動しない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_current_branch` | `HEAD` を読めない・detached | `.git` が壊れている・detached | `OSError`・`ref: refs/heads/` で始まらない | 既定値で続ける（None。ブランチ名か番号を求める案内） | hook の拒否の理由 | 対象を付けて再実行する |
| `host_of_url` | ホストを読めない | URL の形が違う | 解析の結果が空 | 既定値で続ける（None。`github.com` と確かめられないのでコマンドを示さない） | 同上 | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `_GH_HOST` | 定数 | `strict.py`（名前は `contracts/domains/env.json` のキー `gh-host` の行から `identity.env_name` で読む） | `GH_HOST` |
| `_VALUE_FLAGS` | 定数 | `strict.py` | 上の `_merge_call` の行の 11 個 |
| `_GITHUB_HOST` | 定数 | `strict.py` | `github.com` |

`_VALUE_FLAGS` は `gh help pr merge`（gh 2.106.0、2026-12-02）の FLAGS のうち値を取るものである。`--flag=値` の形も値つきとして読む。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_guide` | `_MERGE_HELP` | ファイルを読んだ | 使う（マージ先を決められない行の案内） |
| `_current_branch` | `domains/worktree/repo.current_branch`・`_linked_git_dir` | `grep -rn 'def current_branch\|def _linked_git_dir' plugins/ndf/src/ndf` | `_linked_git_dir` を使う。`repo.current_branch` は `Git` を通して git を起動するので使えない |
| `_remote_url` | `_remote_slug` | ファイルを読んだ | `_remote_slug` の URL を読む部分を切り出す |
| `host_of_url` | `slug_of_url`・`git_parse` の URL の読み方 | `grep -n 'urlsplit' plugins/ndf/src/ndf/adapters/git_parse.py` | `slug_of_url` と同じ形（https・ssh・scp）を扱う。scp の形（`git@host:owner/repo`）は `urlsplit` で読めないので、`@` と `:` で切る |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_judge`・`_guide` | 自動で届く設定で、`gh pr merge 5085` を止め、理由に `ndf ci merge --repo <マージ先> --pr 5085` を出す。`-R` か URL の別のマージ先が案内に載る。`gh pr merge fix/typo` は `--pr-head fix/typo`、対象を省いた呼び出しは現在のブランチの `--pr-head` を出す（受け入れ条件 1） | 16 進の `--match-head-commit` を案内に引き継ぐ。`--squash` を `--method squash` に引き継ぐ。`--subject fix/typo` の値を対象と取り違えない（`--subject` があるのでコマンドは示さない） | detached では対象を求める（受け入れ条件 3）。`$SHA` の `--match-head-commit`、`GH_HOST=ghe.example.com`、URL のホストが `github.com` でないときはコマンドを示さない。`--disable-auto`・`--auto`・`--admin`・`--delete-branch`・`--squash --rebase`・`--squash=false` では、コマンドを示さず指定の名前を示す。対象を省いて `-R other/repo` を付けた呼び出しと、作業中のリポジトリと同じ `-R <自分のリポジトリ>` を付けた呼び出しでは、どちらも現在のブランチの `--pr-head` を示さず対象を補うよう案内する |
| `check` | head によらず（`fix/typo`・`sprint/5133-x`・`release/v11.2.2`）止める。作業ツリーとリモート追跡ブランチの設定が違っても止める（受け入れ条件 2） | 届け先が手動だけの設定では止めない（受け入れ条件 6） | 証跡のマーカーを含むコメントを書く呼び出しは、これまでどおり止める（受け入れ条件 7） |
| `host_of_url` | https・ssh・scp の形のホストを返す | ポート付きの ssh の URL | 形の違う文字列は None |
