# #4735 の詳細設計: Issue の報告を残したまま、要求をファイルで管理できるようにする

設計文書 [issue-4735-design.md](./issue-4735-design.md)（分割した [issue-4735-design-release.md](./issue-4735-design-release.md) を含む）の構成要素と構造を、ファイルと関数の粒度へ下ろした文書である。要求仕様書は [issue-4735-requirements.md](./issue-4735-requirements.md) にある。

新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるので、詳細設計を別ファイルにした。

「実行の印」（1 回の作業を指す 12 桁の値）の出し方は設計文書の「データ構造」に、「信用する書き手」などの工程の言葉は設計文書の「この文書で使う工程の言葉」にある。

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
plugins/ndf/src/ndf/
├── contracts/
│   ├── internal.py
│   ├── worker_paths.py
│   ├── worker_paths_open.py
│   └── worker_paths_swap.py *
├── adapters/
│   └── git.py
├── core/
│   ├── issue_docs.py
│   ├── issue_body.py *
│   ├── requirements_decide.py *
│   ├── requirements_docs.py *
│   ├── requirements_history.py *
│   ├── run_trailer_decide.py *
│   ├── worker.py
│   ├── plan/inputs_decide.py
│   ├── plan/review_units_decide.py
│   └── route/__init__.py
├── progress/
│   ├── command.py
│   ├── requirements_stage.py *
│   ├── invoke.py
│   ├── issue_values.py
│   ├── records.py
│   └── units_invoke.py
└── domains/
    ├── docrebuild/drive.py
    ├── loop/{acceptance.py, acceptance_decide.py, acceptance_release.py *, cli.py}
    ├── materials/{cli.py, collect.py}
    ├── records/{cli.py, requirements_cmd.py *, close_release.py *, cleanup_stage.py, close_decide.py}
    └── release/{cli.py, record.py, record_read.py, record_unversioned.py, record_decide.py,
                 acceptance_record.py *, acceptance_record_decide.py *}
```

依存は一方向だけで、循環は無い。層は `checks/rules.json` の `structure.layers` の順に `contracts`・`adapters`・`core`・`progress`・`domains` と並ぶ。各層は、並びで前にある層に依存する。要求仕様書の読み出し（`core/requirements_decide.py`・`core/requirements_history.py`・`core/requirements_docs.py`）、スプリント PR の「通した工程」に書く実行の行の形（`core/run_trailer_decide.py`）、本文の書き換え（`core/issue_body.py`）は `core` に置く。`progress` と `domains` の呼ぶ側がそこを使う。`core` から `progress` を呼ばないため、起点コミットの解決は `progress.command.base_ref` を使わずに `Git.commit_or_none` で行う。要求仕様書の 3 つのモジュールは `requirements_docs` → `requirements_history` → `requirements_decide` の向きにだけ import する（`requirements_docs` は `requirements_decide` も直接読む）。型と解析を一番下に置くのは、読み出し（`lookup`）が履歴の検索を呼び、履歴の検索も同じ型と解析を使うためである。実行の行は `progress` が書き `domains/release` が読むので、形と定数はどちらからも読める `core` に置く。構成要素の関係は設計文書の「構成要素」の図を指し、ここでは描き直さない。

**新設のモジュールは、地図の `*` の 12 個である。** うち `core/issue_body.py` と `core/requirements_docs.py` は設計文書の構成要素にもある。構成要素に無く、この文書で足したのが次の 10 個である。

- `core/requirements_decide.py`
- `core/requirements_history.py`
- `core/run_trailer_decide.py`
- `progress/requirements_stage.py`
- `domains/records/requirements_cmd.py`
- `domains/records/close_release.py`
- `domains/loop/acceptance_release.py`
- `domains/release/acceptance_record.py`
- `domains/release/acceptance_record_decide.py`
- `contracts/worker_paths_swap.py`

`progress/requirements_stage.py` を分けるのは、`progress/command.py` に行を足せないためである。このファイルは行数の上限（`checks/rules.json` の `structure.max_lines` の 1,000 行）にちょうど達している。`core/requirements_decide.py` と `core/run_trailer_decide.py` は、上に書いた import の循環と、下の層が上の層を読むことを避けるためである。`contracts/worker_paths_swap.py` を分けるのは、`replace_unchanged` を足すと `contracts/worker_paths.py` が同じ上限を超えるためである。ほかの 6 つは、1 つのモジュールに置くと、上限に近づくか、判断だけの関数と I/O が同じモジュールに混ざるためである。判断だけの関数は、名前が `_decide` で終わるモジュールに置き、外部の I/O を持たない。新設のモジュールは設計文書の「設計の結果」の触るファイルに足した。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `contracts/worker_paths.py` | 変更 | 所有者だけが読める権限でファイルを置き、バイト列で読み、名前が空のときだけ作る | `contracts/worker_paths_open.py` | モジュール | 新設 `read_bytes`・`has_acl`・`create_file`。変更 `write_file`・`staged_write`・`_fill_data`・`RetiredKept` |
| `contracts/worker_paths_open.py` | 変更 | 2 つの名前の指す先を 1 回の操作で入れ替える | libc（`renameat2`・`renameatx_np`） | モジュール | 新設 `exchange` |
| `contracts/worker_paths_swap.py` | 新設 | ファイルが読んだときのままのときだけ、新しい内容と入れ替える | `contracts/worker_paths`・`contracts/worker_paths_open` | モジュール | `replace_unchanged`・`ContentChanged` |
| `contracts/internal.py` | 変更 | 保存した工程の定義へ `requirements_docs` のキーを足す移し方を持つ | `contracts/schemas/internal/common.schema.json` | モジュール | 新設 `_snapshot_v2` |
| `adapters/git.py` | 変更 | ツリーの一覧・名前つきの履歴・オブジェクトの有無・SHA の取得を 1 回の起動で行う | git | `Git` | 新設 `tree_entries`・`name_status_log`・`missing_objects`・`fetch_commits`・`main_and_remote` |
| `core/issue_docs.py` | 変更 | 要求仕様書のパスの形と元の Issue の行を読む | 無し | モジュール | 新設 `requirements_issue`・`requirements_path`・`origin_issues` |
| `core/requirements_decide.py` | 新設 | 要求仕様書の型と、読んだバイト列の解析、条件の版の計算（I/O を持たない） | `core/issue_docs`・`core/plan/inputs_decide` | モジュール | `Doc`・`Criterion`・`Lookup`・`RequirementsError`・`criterion_digest`・`criteria_of`・`criteria_list_digest`・`parse_doc`・`needs_requirements` |
| `core/requirements_docs.py` | 新設 | Issue の番号から要求仕様書を探して返す | `core/issue_docs`・`core/requirements_decide`・`core/requirements_history`・`contracts/worker_paths`・`adapters/git` | モジュール | `base_commit`・`worktree_candidates`・`tree_candidates`・`lookup`・`find` |
| `core/requirements_history.py` | 新設 | 消えた要求仕様書の最終版と、配布した版の要求仕様書を git の履歴から選ぶ | `core/requirements_decide`・`adapters/git` | モジュール | `Touch`・`final_version`・`branch_deleted`・`release_docs` |
| `core/run_trailer_decide.py` | 新設 | スプリント PR の「通した工程」に書く実行の行を組み立て、読む | 無し | `Trailer`・モジュール | `TRAILER_WORDS`（定数）・`run_lines`・`parse_trailer` |
| `core/issue_body.py` | 新設 | Issue の本文を、番号ごとのロックの中で読んで自分のセクションだけ差し替える | `adapters/github`・`filelock` | モジュール | `BodyStore`・`GitHubBodies`・`Rewritten`・`BodyLocks`・`LockError`・`rewrite` |
| `core/plan/inputs_decide.py` | 変更 | 実行と要求仕様書の組ごとの確認の表を読む（`progress` と `domains` が共に使う） | 無し | `TableRow`・`RunTable`・モジュール | 新設 `RUN_HEADING`（定数）・`read_tables`・`counted` |
| `core/plan/review_units_decide.py` | 変更 | 実装計画の版の行と単位の外の行を読み、単位に版を持たせる | `core/requirements_decide` の型 | `Unit`・モジュール | 新設 `criteria_versions`・`outside_units`・`stamped`。変更 `Unit`・`lineup`・`acceptance_args` |
| `core/route/__init__.py` | 変更 | テンプレートの差し込み `acceptance` の自動の組み立てに実行の印とモードを足し、`pr` の前に置くコマンドを値で付け外す | `core/requirements_decide` | モジュール | 変更 `launch_values`・`check_acceptance`・`rendered`。新設 `_by_body_from` |
| `core/worker.py` | 変更 | 確認の記録の手順の文を要求仕様書と実行の印の形にする | 無し | モジュール | 変更 `ACCEPTANCE_RULES`（定数） |
| `progress/command.py` | 変更 | 文脈に実行の印を持たせ、要求の工程の出力を新設のモジュールへ渡す | `progress/requirements_stage` | モジュール | 変更 `_prepare_new`・`_cmd_finish`・`parser`。削除 `_requirements` |
| `progress/requirements_stage.py` | 新設 | 実行の印、要求の工程の出力の記録、要求仕様書の移送を持つ | `core/requirements_docs`・`core/requirements_decide`・`progress/store`・`contracts/worker_paths` | モジュール | `run_mark`・`context_run`・`recorded_docs`・`creation_finish`・`finish_requirements`・`MoveStep`・`resume_step`・`move_one`・`move_requirements`・`add_parser` |
| `progress/invoke.py` | 変更 | 工程の入力のモードと実行の印をプランの値へ渡す | `progress/requirements_stage` | モジュール | 変更 `_fill_from_issue` |
| `progress/issue_values.py` | 変更 | PR の本文の要求の部分（要求仕様書へのリンクと `Refs` の行）の文を組み立てる | `core/requirements_decide` の型 | モジュール | 新設 `requirements_refs` |
| `progress/units_invoke.py` | 変更 | 条件の数と版を要求仕様書から作り、スプリント PR の前に全条件を照らす | `core/requirements_docs`・`core/requirements_decide`・`core/plan/inputs_decide`（`read_tables`・`counted`） | モジュール | 新設 `_all_recorded`。変更 `_read_units`・`_unit_json`・`_held_lineup`・`sprint_pr`。削除 `_criteria_count` |
| `progress/records.py` | 変更 | 進行の記録を共通の書き換えで書き、スプリント PR の「通した工程」に実行の行を足す | `core/issue_body`・`core/requirements_docs`・`core/run_trailer_decide` | モジュール | 変更 `pr_section`・`sync_records`・`GitHubRecords` |
| `domains/records/cleanup_stage.py` | 変更 | クリーンアップの記録を共通の書き換えで書く | `core/issue_body` | モジュール | 変更 `record_issue`・`record_cleanup_stage` |
| `domains/records/requirements_cmd.py` | 新設 | `ndf records requirements show`・`stamp`・`pr-body` のエントリポイント | `core/requirements_docs`・`core/requirements_history`・`domains/release/acceptance_record`・`progress/issue_values` | モジュール | `add_parsers`・`_show`・`_stamp`・`_pr_body`・`write_out`・`stamp_plan` |
| `domains/records/cli.py` | 変更 | `requirements` と `close-release` のサブコマンドを登録し、`close-check --verification` に実行の確かめを足す | `domains/records/requirements_cmd`・`domains/records/close_release` | モジュール | 変更 `_parser`・`_judged`・`_add_close_check`・`_records_view`。新設 `_skipped_deploy` |
| `domains/records/close_decide.py` | 変更 | 確認対象の版が今と同じ行だけで合否を出し、閉じる条件の判定と閉じた後の扱いを決める | `domains/release/record_decide` | モジュール | 変更 `records_verdict`・`_targets_verdict`・`_last_check`。新設 `current_rows`・`ClosedEntry`・`close_verdict`・`after_close` |
| `domains/records/close_release.py` | 新設 | `ndf records close-release`（閉じる・記録を読み直す・開き直す・表を整理する） | `domains/records/close_decide`・`domains/release/record_read`・`domains/loop/acceptance_release`・`progress/flow`・`adapters/github`・`adapters/publish`・`adapters/git` | モジュール | `state_path`・`read_state`・`write_state`・`close_release`・`add_close_release` |
| `domains/loop/acceptance_decide.py` | 変更 | 実行と要求仕様書の組ごとの確認の表を書き換える | `core/plan/inputs_decide`・`core/requirements_decide` の型 | `Check`・モジュール | 新設 `CopyRow`・`table_text`・`table_digest`・`same_rows`・`without_tables`。変更 `Check`・`recorded_body`。削除 `criteria`・`read_checks`・`unrecorded`・`merged`・`checks_table`・`recorded_rows` |
| `domains/loop/acceptance.py` | 変更 | `record`・`show`・`check`・`new-run` のエントリポイント | `core/requirements_docs`・`core/issue_body` | モジュール | 新設 `_new_run`・`parse_digests`。変更 `_record`・`_show`・`_check`・`_check_one`・`add_parsers`。削除 `lock_path`・`_unsettled`・`_reapply` |
| `domains/loop/acceptance_release.py` | 新設 | `show --release` と `prune` | `core/requirements_history`・`domains/release/acceptance_record` | モジュール | `show_release`・`prune`・`_prune_one` |
| `domains/materials/collect.py` | 変更 | 種類と影響を要求仕様書から読み、候補の出所に要求仕様書を足す | `core/requirements_decide` の型 | モジュール | 変更 `issue_materials`・`gather` |
| `domains/materials/cli.py` | 変更 | 要求仕様書を 1 回の読み出しで引いて `gather` へ渡す | `core/requirements_docs` | モジュール | 変更 `main` |
| `domains/docrebuild/drive.py` | 変更 | `issues/` がリンクなら要求仕様書を組にせず、組にするファイルは通常ファイルであることを確かめる | `core/issue_docs` | モジュール | 変更 `requirements_of` |
| `domains/release/record_decide.py` | 変更 | リリース記録に `acceptance` を持たせ、テストの行を版で絞る | 無し | `Record`・モジュール | 変更 `Record`・`render_record`・`parse_record_json`・`to_test`・`_pair_rows` |
| `domains/release/acceptance_record_decide.py` | 新設 | 対応の記録の組み立て・確認対象の版・実行の選び方・有効な記録の選び方 | `core/requirements_decide`（`DIGEST_CHARS`）。判断だけ | `AcceptanceMap`・`RunEntry`・モジュール | `canonical`・`target_digest`・`first_targets`・`corrected_targets`・`chosen_run`・`valid_map`・`map_of` |
| `domains/release/acceptance_record.py` | 新設 | 含めた PR と確認の表を読み、対応の記録を作って書く・読む | `domains/release/acceptance_record_decide`・`core/requirements_history`・`core/run_trailer_decide` | モジュール | `build_map`・`read_map`・`record_acceptance`・`add_record_acceptance` |
| `domains/release/record.py` | 変更 | 記録の PR へ最初に `acceptance` 入りの記録を書き、テストの記録に版を書く | `domains/release/acceptance_record` | モジュール | 変更 `write`・`write_verification`・`_require_retest_reasons` |
| `domains/release/record_unversioned.py` | 変更 | バージョン番号を持たないリポジトリの最初の届け先の記録に `acceptance` を入れる | `domains/release/acceptance_record` | モジュール | 変更 `write_unversioned`・`_made` |
| `domains/release/record_read.py` | 変更 | 対応の記録がある値で `outputs.issues`・`acceptance_targets` を返す | `domains/release/acceptance_record` | モジュール | 変更 `read_release`・`_records_outputs` |
| `domains/release/cli.py` | 変更 | `record-acceptance` と `verification-record --records` の引数 | `domains/release/acceptance_record` | モジュール | 変更 `_parser`・`cmd_verification_record`・`cmd_records`・`_records_selection` |
| `plugins/ndf/contracts/` の `workflow/context.schema.json`・`workflow/stages/requirements.json`・`workflow/stages/worktree.json`・`workflow/progress.json`・`domains/locations.json`・`schemas/internal/common.schema.json`・`schemas/release-verification.schema.json`・`schemas/io/{records,loop,progress,release-steps}.{args,result}.schema.json`・`schemas/io/materials.result.schema.json`・`templates/params.json`・`templates/design.json`・`templates/impl.json`・`domains/ndf-files.json`・`worker/kinds.json`・`worker/document-rebuild.md` | 変更 | 文脈のキー（`run`・`requirements_docs`）・事象（`requirements_move`、完了した要求の工程への `outputs_recorded`）・内部データの形のバージョン・結果 JSON と引数・差し込みの値（`run`・`mode`）・設計と実装のプランの `pr-body` のステップ・起動指示の文 | — | — | — |

手順書（Skill と参照）・用語集・`docs/contracts/` の変更は、最後の「手順書と用語集」にまとめる。

## 要求仕様書の名前と形（`core/issue_docs.py`）

満たす決定: 決定 1・決定 11、受け入れ条件 2、不変条件 I2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `REQUIREMENTS_PATH` | `core/issue_docs.py` | 新設（定数） | `re.Pattern[str]`（`issues/issue-([1-9][0-9]*)-requirements\.md`。`fullmatch` でパス全体を照合する） | 要求仕様書のパスの形。番号は 1 つで、先頭に 0 を付けない。数字は ASCII だけで、全角数字と末尾に改行を付けたパスは当たらない |
| `requirements_issue` | `core/issue_docs.py` | 新設 | `(path: str) -> Optional[int]` | パスが要求仕様書の形なら名前の番号を返し、違えば None を返す |
| `requirements_path` | `core/issue_docs.py` | 新設 | `(number: int) -> str` | 番号の要求仕様書のパスを返す |
| `origin_issues` | `core/issue_docs.py` | 新設 | `(text: str, repo: str) -> frozenset[int]` | 最初の `##` より前の `元の Issue: https://github.com/<repo>/issues/<N>` の行から番号の集合を返す |

- `origin_issues`
  - 事後条件: `repo` が違う URL、形の違う行、最初の `##` より後の行は数えない。大文字と小文字の違う `repo` は同じものとして扱う（GitHub のリポジトリ名の扱いと同じ）

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `requirements_issue` | `_name_numbers` | `core/issue_docs.py` を読んだ | 使わない（番号の並びを返す。要求仕様書の名前は番号が 1 つだけなので、パターンの一致から直に読む） |
| `requirements_path` | `core/issue_docs.PLAN_FILE`（`format` で埋める定数） | `core/issue_docs.py` を読んだ | 同じ形で書く |
| `origin_issues` | `adapters/github_pulls.closing_keyword_issues` | `grep -rn 'def closing_keyword_issues'` | 使えない（closing keywords の語を読み、`元の Issue:` の行を読まない） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `requirements_issue` | `issues/issue-7-requirements.md` → `7` | `issue-78-requirements.md` は `78` で 7 に当たらない | `issue-7-8-requirements.md`・`issue-007-requirements.md`・全角数字の名前・末尾に改行を付けたパス・設計書のパスは None |
| `origin_issues` | 2 行で `{7, 8}` | 最初の `##` の後の行は数えない | 別のリポジトリの URL は数えない |

## 要求仕様書の読み出し（`core/requirements_decide.py`・`core/requirements_docs.py`）

満たす決定: 決定 2・決定 10・決定 11・決定 13、受け入れ条件 2・7・8、不変条件 I2・I4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Criterion` | `core/requirements_decide.py` | 新設（型） | `NamedTuple(number: int, text: str, digest: str)` | 受け入れ条件 1 つと条件の版 |
| `Doc` | `core/requirements_decide.py` | 新設（型） | `NamedTuple(path: str, source: str, commit: Optional[str], issue: int, body: str, criteria: tuple[Criterion, ...], criteria_digest: str)` | 読んだ要求仕様書 1 本 |
| `Lookup` | `core/requirements_decide.py` | 新設（型） | `NamedTuple(docs: dict[int, Doc], missing: tuple[int, ...])` | 番号ごとの要求仕様書と、見つからない番号 |
| `RequirementsError` | `core/requirements_decide.py` | 新設（例外） | `(cause: str, detail: str, gaps: Sequence[dict[str, str]] = ())` | 読めない理由を結果 JSON の `cause` で持つ |
| `criterion_digest` | `core/requirements_decide.py` | 新設 | `(block: str) -> str` | `- [ ]`、`- [x]`、`- [X]` のいずれかで始まる条件の行を、続きの行とともに書かれたまま受け取る。設計書の「条件の版を計算する文」の順に整え、SHA-256 の先頭 12 桁を返す。先頭のチェック状態は版の計算に含めない。どれでも始まらない入力は `ValueError` |
| `criteria_of` | `core/requirements_decide.py` | 新設 | `(body: str) -> tuple[Criterion, ...]` | `## 受け入れ条件` のチェックボックスを、字下げした継続の行を含めて上から番号を振って読み、文の重なりを断る |
| `criteria_list_digest` | `core/requirements_decide.py` | 新設 | `(criteria: Sequence[Criterion]) -> str` | 条件の版を番号の順に改行でつないだ文字列の SHA-256 の先頭 12 桁を返す |
| `parse_doc` | `core/requirements_decide.py` | 新設 | `(path: str, raw: bytes, *, source: str, commit: Optional[str], repo: str) -> Doc` | バイト列を UTF-8 で読み、元の Issue の行と条件を確かめて `Doc` にする |
| `base_commit` | `core/requirements_docs.py` | 新設 | `(git: Git, remote: str, base: str) -> str` | `<remote>/<base>` を 1 回だけコミットに解決する |
| `worktree_candidates` | `core/requirements_docs.py` | 新設 | `(root: Path, numbers: frozenset[int]) -> dict[str, bytes]` | 作業場所の `issues/` から、番号の要求仕様書（`requirements_path` の名前と一致するファイル）を検査を通して読む。`issues/` とファイルの名前は、ディレクトリに記録された名前と完全に一致するものだけを読む |
| `tree_candidates` | `core/requirements_docs.py` | 新設 | `(git: Git, commit: str, numbers: frozenset[int]) -> dict[str, bytes]` | コミットのツリーから、番号の要求仕様書の通常ファイルを、置換参照を読まず欠けたオブジェクトを取得しない環境（`Git.pinned`）で読む |
| `lookup` | `core/requirements_docs.py` | 新設 | `(numbers: Sequence[int], *, root: Path, git: Git, repo: str, base: str, remote: str, ref: Optional[str] = None) -> Lookup` | 読み先を順にたどって番号ごとの要求仕様書を返し、見つからない番号を `missing` に入れる |
| `find` | `core/requirements_docs.py` | 新設 | `(numbers: Sequence[int], **kw: Any) -> list[Doc]` | `lookup` の結果を番号の指定の順に返し（同じ番号は 1 回）、`missing` があれば `incomplete` で止まる |
| `needs_requirements` | `core/requirements_decide.py` | 新設 | `(mode: str) -> bool` | そのモードが要求仕様書を持つかを返す。偽は `legacy-refactor` だけで、空の文字列は真 |

- `criteria_of`
  - 事後条件: 番号は 1 始まりで、数え方は今の `inputs_decide.criteria` と同じ。条件の版が同じ条件が 2 つあれば、重なる番号を挙げて `RequirementsError("check_failed")`
- `parse_doc`
  - 事後条件: `issue` はファイル名の番号。`origin_issues(text, repo)` が返す同じリポジトリの Issue の集合は、ファイル名の番号 1 件だけと等しい（含むだけでは通さない）。別のリポジトリの URL は数えない
- `worktree_candidates`
  - 副作用: 作業場所の根を祖先のリンクを検査しながら開き（`worker_paths.open_resolved`）、その記述子から `issues/` をリンクをたどらずに開く（`open_existing_subdir`）。`issues/` と祖先の検査（`check_unshared`）は、候補を読む前に行う。`issues/` が無いときも、根を同じく検査してから無いとみなす。候補の 1 本ごとの検査は `read_bytes` の `trusted=True` が行い、`check_owned` は呼ばない（同じファイルの所属の判定が 2 回になるためである）
  - 名前の完全一致: Git のツリーは名前を大文字と小文字で区別するので、作業場所でも同じ候補だけを読む。大文字と小文字を区別しないファイルシステムでは、`ISSUES/issue-7-requirements.md` も `issues/issue-7-requirements.md` の名前で開けてしまうためである。確かめ方は次のとおりにする
    - `issues/` と候補のファイルごとに、名前の `stat` と、大文字と小文字を入れ替えた名前の `stat` を打つ（検索権限だけで打てる）。入れ替えた名前が無いか別のエントリを指すなら、区別するファイルシステムとみなし、ディレクトリの一覧は読まない。Linux の通常の作業場所はこちらで、`issues/` の一覧を読む権限が無くても、検索権限とファイルの読み取り権限があれば読める
    - 入れ替えた名前が同じエントリを指すときだけ、区別しないとみなし、そのディレクトリ（根か `issues/`）を読み取りで開き直して一覧と比べる。追加の費用は、そのディレクトリのエントリを 1 回列挙することと、名前の集合をメモリに持つことで、どちらもエントリの数に比例する（作業場所の根と `issues/` の直下だけで、下へは降りない）。この場合だけ、一覧を読む権限が要る
    - 列挙した名前の集合は、`worktree_candidates` の 1 回の呼び出しの間だけ、ディレクトリごとに覚えて残りの候補にも使い、呼び出しが終わると捨てる。覚えるのは作業場所の根と `issues/` の直下の名前だけである。覚えないと、候補のファイルごとに `issues/` を列挙し直すので、列挙の回数が候補の本数に比例する。覚える費用は名前の集合のメモリで、`issues/` のエントリが 1020 件のとき約 85 KiB である
    - 実測（2026-11-29。Linux 7.0・8 コアの開発機で、入れ替えた名前の判定を常に「同じエントリ」にして区別しないファイルシステムを模し、50 回の平均を取った）では、覚える場合と覚えない場合で次のとおりだった。候補が 1 本なら差は無かった。候補が増えると、覚えない場合は列挙の回数が候補の本数に比例して増えたが、覚える場合は 2 回で一定だった。所要時間はどちらの場合も増えたが、覚える場合の増え方は小さかった。このリポジトリの `issues/` は 2026-11-29 に 148 件である

      | `issues/` のほかのエントリ | 候補の本数 | 覚えない場合の列挙・所要時間 | 覚える場合の列挙・所要時間 |
      | --- | --- | --- | --- |
      | 10 件 | 1 本 | 2 回・0.14 ms | 2 回・0.14 ms |
      | 10 件 | 5 本 | 6 回・0.24 ms | 2 回・0.20 ms |
      | 10 件 | 20 本 | 21 回・0.65 ms | 2 回・0.43 ms |
      | 1000 件 | 1 本 | 2 回・0.41 ms | 2 回・0.42 ms |
      | 1000 件 | 5 本 | 6 回・1.57 ms | 2 回・0.52 ms |
      | 1000 件 | 20 本 | 21 回・6.41 ms | 2 回・0.71 ms |

    - 一覧を毎回読む案は採らない。区別するファイルシステムでも照会ごとに `issues/` の全エントリを列挙し、検索権限だけで読めていたディレクトリで止まるためである
  - 個人グループの判定は中身を変えず、今の `worker_paths` の判定を使う。結果は持ち回らず、グループの書き込みを許すかを確かめる箇所で引き直す。持ち回ると、所属が変わった後も前の判定で読むためである。判定の弱さは別の Issue（ https://github.com/devbasex/ai-plugins/issues/4785 ）で扱う
- `lookup`
  - 事前条件: `ref` を渡すときは、作業場所と履歴を読まない
  - 事後条件: 番号ごとに 1 本を返す。番号を指すパスは 1 つなので、同じ読み先に候補が 2 本以上になることは無く、重なりの確かめは持たない
  - 副作用: git の起動は、起点コミットの解決・起点のツリーの一覧（`ls-tree`）・内容の読み出し（`cat-file`）・`<起点コミット>..HEAD` の履歴の照会の各 1 回以下で、番号の数に比例しない。このブランチで消した後に戻した番号があっても増えない。その番号の起点の本文は、履歴の本文を読んだのと同じ `cat-file` へ追加で頼むためである。`ls-tree` は起点から読む番号があるときだけ起動する。`cat-file` は、履歴の判定に使うツリーか読む本文があるときだけ起動する。履歴の判定に使うツリーとは、要求仕様書を消したコミットと親が 3 つ以上のマージ、それぞれの親、HEAD の `issues/` のツリーである。親が 3 つ以上のマージでは、本文を読まなくても、要求仕様書が消えていないかをツリーで照合するために起動する。起点のツリーに該当する通常ファイルが無ければ、起点の本文のためには `cat-file` へ頼まない
  - ファイルの読み出しは `issues/` を 1 回開いた記述子から行う。大文字と小文字を区別しないファイルシステムでは、根と `issues/` の一覧をそれぞれ照会ごとに 1 回以下だけ列挙し、残りの候補にも使う

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `parse_doc` | 元の Issue の URL が欠ける | 要求の工程が行を書かなかった | `origin_issues` の結果にファイル名の番号があるかを見る所 | 止める | `check_failed`。欠けた番号を `gaps` に載せる。終了コード 1 | 要求仕様書に行を足して打ち直せる |
| `parse_doc` | 同じリポジトリの元の Issue が、ファイル名の番号のほかにもある | 複数の Issue の要求を 1 本に書いた | `origin_issues` の結果の集合とファイル名の番号を比べる所 | 止める | `check_failed`。ファイル名の番号でない番号を `gaps` に載せる。終了コード 1 | まとめ用の Issue を作り、その番号の要求仕様書に書き直して打ち直せる |
| `parse_doc` | UTF-8 で読めない | 壊れたファイル | `bytes.decode` | 止める | `check_failed` | 直して打ち直せる |
| `criteria_of` | 条件の文が重なる | 同じ文の条件が 2 つある | 版の集合を作る所 | 止める | `check_failed`。重なる番号を書く | 直して打ち直せる |
| `worktree_candidates` | 候補がリンク・特殊ファイル・ほかの利用者の持ち物、`issues/` か祖先が差し替えられる、ACL の項目がある | 共有の環境で別の利用者が置いた | `worker_paths.check_unshared`・`read_bytes`（`trusted=True`） | 止める（内容を読まない） | `precondition`。理由（`EntryUnsafe` の種類）を書く | 権限を直して打ち直せる |
| `worktree_candidates` | 作業場所の根を開けない | 作業場所が消えた・移された | `open_resolved` の `FileNotFoundError` | 止める（要求仕様書が無いとはみなさない） | `precondition` | 作業場所を戻して打ち直せる |
| `tree_candidates` | エントリのモードが 100644・100755 でない | リンクやサブモジュール | `tree_entries` の結果 | 止める | `precondition` | 直したコミットで打ち直せる |
| `tree_candidates`・`lookup` | ツリーや本文が手元に無い | 部分クローンなど | git の読み出しの失敗か、読めないオブジェクト | 止める（要求仕様書が無いとはみなさない） | `precondition`。git の失敗を示す 1 行。取得の案内は持たない | 利用者が取得して打ち直せる |
| `lookup` | git を読めない・起点のリモート追跡ブランチが無い・履歴が浅い | 取得前、浅い clone | `GitError`・`commit_or_none` が None・`git rev-parse --is-shallow-repository` | 止める | `precondition`。`git fetch` か `--unshallow` を案内する | 取得して打ち直せる |
| `lookup` | 履歴を読む git が 2.36 より前 | `--diff-merges=remerge` を受けない git | `GitError`（ほかの git の失敗と見分けない。決定 13） | 止める | `precondition`。git の失敗を示す行の後に、`git --version` が 2.36 より前なら git を更新し、そうでなければ `git fetch` で取得するよう案内する | git を更新して打ち直せる |
| `find` | 見つからない番号がある | 要求の工程を通っていない | `Lookup.missing` | 止める | `incomplete`。番号を `gaps` に載せる | 要求仕様書を書いて打ち直せる |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `lookup` | `ref` あり | `tree_candidates(ref)` だけを読む |
| `lookup` | `ref` なし、作業場所に候補あり | 作業場所の候補を返す（順 1） |
| `lookup` | `ref` なし、作業場所に無く、`<起点>..HEAD` で消えている | `requirements_history.branch_deleted` の最終版を返す（順 2。`Doc.commit` は `Deleted.commit`） |
| `lookup` | `ref` なし、上のどちらにも無い | 起点コミットのツリーの候補を返す（順 3）。一覧と本文は、上の「手順」のとおり履歴と同じ環境で読む |
| `lookup` | どこにも無い | `missing` に入れる |

- 繰り返しの終わる条件: 番号ごとに最初に見つかった読み先で止める。読み先ごとの読み出しは、残った番号をまとめて 1 回で行う
- 計算量の注意: 番号の集合で 1 回絞った候補だけを読む。ツリーの一覧は番号のパスだけを `ls-tree` に渡して取り、`issues/` の下の無関係なエントリを並べない
- 起点のツリーは、起点から読む番号があるときだけ読む。起点から読む番号とは、作業場所で見つからなかった番号のうち、`<起点>..HEAD` の履歴に削除の記録が無い番号と、削除の記録があっても最終版に選ばれなかった番号である。すべての番号が履歴で見つかる場合、起点を照会しない。起点から読む番号が一つでもあり、そのツリーを読めなければ（部分クローンでツリーが手元に無い、など）、照会全体を `precondition` で止める。履歴で見つかった番号だけを成功の結果として返すことはしない
  - 手順: 履歴の本文は、1 つの `cat-file --batch`（`Git.object_reader`）を開いたまま読む。先に、最終版を選ぶのに要るオブジェクトを読み、選んだ後に要る起点の本文を、同じ `cat-file` へ追加で頼む。選ぶ前には、戻した番号（起点から読む番号）がどれかは分からないためである
    1. `git log` の結果から、作業場所で見つからなかった番号ごとに削除の記録の有無を確かめる
    2. 削除の記録が無い番号があれば、履歴の本文を読む前に起点のツリーを一覧にする。一覧は、履歴と同じ環境（`Git.isolated`）で、作業場所で見つからなかった番号のパスをすべて渡して 1 回だけ取る。削除の記録が無い番号の本文は、履歴の本文と同じ最初の読み出しに入れる。履歴で見つかる番号の起点の本文は読まない
    3. 削除直前の本文と比べるツリーを読み、最終版を選ぶ
    4. 削除の記録があるのに最終版に選ばれなかった番号（このブランチで消した後に戻した、など）が残れば、起点のツリーをまだ一覧にしていないときだけ、その番号のパスで `ls-tree` を 1 回打つ。該当する通常ファイルがあれば、その本文のうちまだ読んでいないものだけを、同じ `cat-file` へ追加で頼む。履歴で読んだ削除直前の内容と同じ id の本文は、読んだ結果を使う。削除の記録が無い番号は手順 2 で起点の本文を指定済みなので、この手順では扱わない（指定を二度組み立てないため）
  - 全番号に削除の記録があり、履歴で全番号を解決できれば、`ls-tree` は 0 回で終わる
  - 比べた案: (1) 履歴を読み終えてから、残った番号の起点の本文を別の `cat-file` で読む案は、履歴と起点の両方を読む照会で `cat-file` の起動が 2 回になる。(2) すべての番号の起点のツリーを履歴の前に読んでまとめる案は、`cat-file` は 1 回で済むが、全部が履歴で見つかる照会でも `ls-tree` が 1 回増え、起点に残る本文を番号の数だけ余分に読み、起点を読めないとその照会も止まる。(3) 削除の記録がある番号の起点の本文も、戻した場合に備えて同じ読み出しで先に読む案は、`cat-file` を 1 回に保てる。しかし、履歴で見つかる番号の起点の本文を照会のたびに読むので、読むバイト数とメモリが増える。この設計は、`cat-file` を開いたまま、選ぶ前と選んだ後に必要な分だけを頼む。そのため (1) の起動も (2) と (3) の余分な読み出しも足さない。
  - 名前の送り方: 1 回の読み出しで要る名前は、まとめて `cat-file` の標準入力へ送る。当初は名前を 1 件送るたびに応答を待つ方式にしていたが、名前ごとにパイプの往復が 1 回あり、履歴の本文が多い照会ほど時間がかかるのでやめた。まとめて送ると、git が標準出力のパイプを満たして入力を読まなくなり、書く側と互いに待ち続けることがある。これを防ぐため、送る量がパイプの容量の最小値（`PIPE_BUF`）以下なら、そのまま書く（前の読み出しの応答は読み終えているので、書き込みで止まらない）。それより長ければ、別のスレッドで書きながら、元のスレッドで応答を読む。標準エラーも別のスレッドで読み続け、git が標準エラーのパイプを満たして止まらないようにする
  - 中断のとき: 読み出しの途中で中断（`KeyboardInterrupt` など）されると、書くスレッドが標準入力を書いている途中で止まっていることがある。この状態で標準入力を閉じようとすると、閉じる処理が書くスレッドの終わりを待ち、照会が終わらない。そのため、中断のときは標準入力を閉じる前に git を終わらせ、書くスレッドと標準エラーを読むスレッドを回収してから、例外をそのまま通す。こうすると `Git.isolated` の一時ディレクトリの後始末まで進む

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `DIGEST_CHARS` | 定数 | `core/requirements_decide.py` | `12`（条件の版・条件一覧の版・実行の印・確認対象の版で共有する。ほかのモジュールはここを読む） |
| `SOURCES` | 定数 | `core/requirements_docs.py` | スキーマ `records.result.schema.json` の列挙を読む。今の値は `("worktree", "history", "tree", "release")`（結果 JSON の `source` の値） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `criteria_of` | `core/plan/inputs_decide.criteria` | `core/plan/inputs_decide.py` を読んだ | 使う（番号の数え方を共有する。条件の文は、同じモジュールの `criteria_blocks` で継続の行まで読む） |
| `criterion_digest`・`criteria_list_digest` | `hashlib.sha256`・`domains/loop/acceptance_decide` の今の表 | `grep -rn sha256 src/ndf/core` | 使う（`hashlib`）。今の確認の表は版を持たないので、版を計算する既存の関数は無い |
| `parse_doc` | markdown-it-py（`domains/materials/collect._tokens`） | `grep -rn MarkdownIt src/ndf` | コードブロックと HTML コメントの範囲だけに使う（`inputs_decide` が読む）。条件の行は `inputs_decide.criteria` が行で読み、数え方を変えない |
| `worktree_candidates` | `contracts/worker_paths.open_workdir`・`read_bytes`・`check_owned`・`check_unshared`・`has_acl` | `contracts/worker_paths_open.py` を読んだ | 使う |
| `tree_candidates` | `Git.blobs`・`adapters/git.REGULAR_MODES` | `adapters/git.py` を読んだ | 使う。ツリーの一覧は新設の `Git.tree_entries` |
| `base_commit` | `progress.command.base_ref` | `progress/command.py` を読んだ | 使えない（`progress` の層にあり、`core` から呼ぶと層の向きに反する）。`Git.commit_or_none` を使う |
| `lookup`・`find` | `domains/docrebuild/drive.requirements_of` | `grep -rn requirements.md src/ndf` | 使えない（作業場所のパスだけを見て、内容を読まない） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `criterion_digest` | 同じ文は同じ版 | 行頭のチェックボックスが `[x]` か `[ ]` か、先頭の `1.` の有無、前後の空白で版が変わらない | 文を 1 字変えると版が変わる |
| `criteria_of` | 3 件を番号つきで返す | 条件 0 件は空の並び | 同じ文の条件 2 つで `check_failed` |
| `parse_doc` | 番号の URL があれば `Doc` | 別のリポジトリの Issue の URL の行があっても読める | 番号の URL の行が無い、または同じリポジトリのほかの番号の URL の行もあると `check_failed` |
| `worktree_candidates` | 追跡していないファイルも読む | `issue-78-requirements.md` と `issue-7-8-requirements.md` は番号 7 に当たらない | リンク・ほかの利用者が書ける・ACL の項目（`has_acl` を差し替え）で内容を返さない |
| `tree_candidates` | 通常ファイルを読む | 100755 も読む | リンクのエントリで止まる |
| `lookup` | 順 1・順 2・順 3 のそれぞれで読める | ローカルのベースブランチが古くても起点より前の削除は返らない | 浅い clone で止まる。読めないツリーを無いとして次の読み先へ進まない |
| `needs_requirements` | `standard` は真 | 空の文字列は真 | `legacy-refactor` だけが偽 |
| `find` | 2 つの番号は要素 2 つ | 同じ番号を重ねると要素 1 つ | 見つからない番号で `incomplete` |

## 履歴とリリースの読み出し（`core/requirements_history.py`）

満たす決定: 決定 2、受け入れ条件 7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Touch` | `core/requirements_history.py` | 新設（型） | `NamedTuple(commit: str, path: str, status: str, old: str, mode: str)` | 履歴の中で要求仕様書を変えたコミット、パス、状態（`A`・`M`・`D`）、変更前の blob の id とモード |
| `Deleted` | `core/requirements_history.py` | 新設（型） | `NamedTuple(path: str, commit: str, raw: bytes)` | 消えた要求仕様書の最終版。`commit` は `path` にその内容があるコミット |
| `Starts` | `core/requirements_history.py` | 新設（型） | `NamedTuple(heads: Sequence[str], fallback: Sequence[str] = (), tip: Optional[str] = None)` | 履歴をたどる始点と、読み先のコミット（`tip`） |
| `final_version` | `core/requirements_history.py` | 新設 | `(touches: Sequence[Touch], parents: Mapping[str, tuple[str, ...]], numbers: frozenset[int], starts: Starts, read: Callable[[Sequence[str]], list[Optional[tuple[str, Any]]]]) -> dict[int, Deleted]` | 設計文書の「消えた要求仕様書の最終版の選び方」の順 1〜3 で、番号ごとに 1 つの削除直前の内容を選ぶ |
| `branch_deleted` | `core/requirements_history.py` | 新設 | `(git: Git, base: str, numbers: frozenset[int]) -> dict[int, Deleted]` | `<base>..HEAD` で消えた要求仕様書の最終版を番号ごとに返す |
| `branch_deleted_reading` | `core/requirements_history.py` | 新設 | `(git: Git, base: str, numbers: frozenset[int], also: Callable[[Git, frozenset[int]], Sequence[str]], after: Callable[[Git, frozenset[int]], Sequence[str]] = ...) -> tuple[dict[int, Deleted], dict[str, Optional[tuple[str, Any]]]]` | `branch_deleted` の結果と、`also`・`after` が同じ環境で返す指定のオブジェクトを、`cat-file` の起動 1 回以下で返す。`also` は履歴に削除の記録が無い番号を受け、そうした番号が無ければ呼ばない。`also` の指定は履歴の本文と同じ最初の読み出しに入れる。`after` は、削除の記録があり、かつ最終版に選ばれなかった番号を受け、そうした番号が無ければ呼ばない。削除の記録が無い番号は `also` が受け持つので `after` には渡さない。`after` の指定のうちまだ読んでいないものは、同じ `cat-file` へ追加で頼む。2 つ目の値は、読んだ `also`・`after` の指定と履歴の本文をすべて含み、同じ指定は 1 回だけ読む。番号のパスへの絞り込みは `final_version` と共有する 1 か所（`_within`）で 1 回だけ行い、`Touch` は絞り込みを通った変更だけに作る |
| `release_docs` | `core/requirements_history.py` | 新設 | `(git: Git, remote: str, mapping: Mapping[str, Any], numbers: frozenset[int], repo: str) -> list[Doc]` | 対応の記録の配布コミットと PR の head から、配布した要求仕様書を読む |

- `final_version`
  - 事前条件: `touches` は調べる履歴をすべて読み終えたもの。`parents` は、調べる範囲のすべてのコミット（要求仕様書を変えていないものを含む）の親
  - 事後条件: 返り値は番号をキーにする。番号を指すパスは 1 つなので、選ぶ対象はそのパスの削除である。返す内容は、削除のエントリが持つ変更前の blob（`old`）。`commit` は、削除したコミットの親のうち、ツリーの同じパスがその blob を持つ最初のもの。選べない番号は `RequirementsError("precondition")`
  - `tip` のツリーに残るパスは候補にしない（消した後で戻した）
  - 版を選ぶ削除の、削除直前のモードが 100644・100755 でなければ `precondition`。モードが通常ファイルでない削除の内容は読まない。版に選ばれない古い削除のモードは見ない。親のエントリが通常ファイルでないときも `precondition`
  - 親が 3 つ以上のマージの扱いは、下の「親が 3 つ以上のマージ」の箇条書きのとおり
  - `read`（`Git.objects` の形）は 1 回だけ呼び、blob とツリーを同じ一括読み出しで読む。指定は次の 2 種類で、重複を除いて 1 回ずつ並べる
    - 通常ファイルの削除ごとの `old`
    - ツリーの指定 `<SHA>:issues`（`issues` は要求仕様書のディレクトリ）。SHA は、削除したコミット、その全部の親、`tip`、親が 3 つ以上のマージとその親である。親のツリーが要るのは、`commit` に削除直前の blob を持つ親を選ぶためである
  - 2 親のマージでは再マージの差分（`name_status_log` の `--diff-merges=remerge`）を使う。エントリは競合の解消で人が変えた分だけで、片側の削除がそのまま伝わったマージには無い。親の blob の一致から削除の伝播を推定しない
  - 両側が別々に直した内容を競合の解消で消した場合、`old` は git が作り直したマージの結果で、リポジトリに無い。`read` が None を返すので、`precondition` で止まる
- 親が 3 つ以上のマージ（再マージの差分が出ないので、対象のパスについて親とマージ結果のツリーを照合する）
  - **この確かめは残す。** 外すと直した版の代わりに起点の古い版を読むので、次の判定を持つ。実験の手順と結果は設計書の決定 13 にある
  - 全部の親に無く、マージにある要求仕様書は、そのマージで足された変更として下の判定の中で数える
  - マージの結果に番号の要求仕様書が無ければ、親にあったパスごとに、次のどちらかで `precondition` を返す
    - すべての親がそのパスを持つ
    - パスを持つ親の側だけにある、そのパスの変更が残っている。パスを持つ親ごとに、次の順で判定する
      1. その親と祖先から、パスを持たないすべての親とその祖先を除く
      2. 残った履歴で、同じパスを変えた祖先を持たない変更をすべて集める。分岐した履歴では 2 件以上になる
      3. 各変更の直前の内容がすべて親の内容と一致すれば、元に戻したと判定する。異なる内容が 1 つでもあれば、変更が残っていると判定する。変更が 1 件も無ければ、変更は残っていない
  - どちらでもなければ、パスを持たない親の側の削除が伝わったものとして、止めない。起点より前の削除が伝わった場合も含む
  - 次の場合も止めない。`tip` にそのパスがある。マージより後に削除の記録がある。マージが PR の head からたどれず、そのパスの削除が PR の head の側にある
- `release_docs`
  - 事後条件: 返す `Doc` の `source` は `release`、`commit` は配布コミット（消えたファイルは `Deleted.commit`）。どちらも `<commit>:<path>` に返した本文がある
  - 副作用: `Git.missing_objects`・`fetch_commits`・`name_status_log`・`tree_entries`・`objects` を各 1 回以下呼ぶ。`fetch_commits` は手元に無い SHA があるときだけ打ち、ブランチの名前と `refs/pull/<N>/head` は使わない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `final_version` | 前後の分からない削除で内容が違う | 分かれた履歴で別々に消した | 順 3 | 止める | `precondition`。パスと削除コミットを書く | 人が要求仕様書を置き直して打ち直す |
| `release_docs` | 記録の SHA を取得できない | リモートで消えた・権限が無い | `fetch_commits` の終了コード | 止める | `precondition` | 取得できる環境で打ち直せる |
| `release_docs` | 配布コミットにも履歴にも無い番号 | 要求の工程を通らないモードの Issue | 番号の集合の差 | 呼び出し元へ返す | 呼び出し元が `incomplete`（`legacy-refactor` だけの Issue は呼び出し元が除いて渡す） | 再実行しても同じ |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `final_version` | `tip` のツリーにパスがある | 候補にしない |
| `final_version` | パスの削除が PR の head の履歴にある | その削除だけを使う。1 つも無ければ `fallback`（配布コミット）の履歴の削除を使う（順 1） |
| `final_version` | 削除直前の内容がすべて同じ | その内容（順 2） |
| `final_version` | 内容が違い、ほかのすべての削除を祖先に持つ削除がある | その削除（最も後の削除）の直前の内容（順 2） |
| `final_version` | ほか | 止める（順 3） |

- 計算量の注意: 祖先の判定と、head の履歴に削除コミットがあるかの判定は、`parents` をメモリ上でたどる。`git merge-base` は打たないので、削除の候補が増えても Git の起動は増えない。`parents` を作る `git log` はパスで絞らない。パスで絞ると、要求仕様書を変えていないコミットが出力から落ち、親をたどれなくなるためである。要求仕様書のパスへの絞り込みは、出力を読んだ後に行う
- 親が 3 つ以上のマージの確かめで「同じパスを変えた祖先を持たない変更」を集めるときは、変更をパスごとにまとめる。調べる範囲は、パスを持つ親とその祖先の和集合から、パスを持たない親とその祖先を除いたコミットである。変更の抽出も、変更のあったコミットから子の側へ 1 回たどる走査も、この範囲の中に限る。マージとパスの組ごとの処理量は、子の側へのたどりが範囲のコミット数に比例し、親ごとの照合が親の数と変更の件数の積に比例する。同じパスの変更を 2 件ずつ比べる方法は、変更の件数の二乗で祖先の判定が増えるので採らない

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `final_version` | `Git.is_ancestor`・`Git.blobs` | `adapters/git.py` を読んだ | `Git.blobs` を種類とツリーも返す `Git.objects` に広げて使う（引数で受けて、テストで差し替える）。`Git.is_ancestor` は使わない（呼ぶたびに git を起動する） |
| `branch_deleted`・`release_docs` | `Git.log_of`・`Git.changed_files` | `adapters/git.py` を読んだ | 使えない（親とパスの状態を 1 回で取れない）。新設の `Git.name_status_log` を使う |
| `release_docs` | `domains/release/record_unversioned._first_parent_history` | `grep -rn 'def _first_parent_history'` | 使えない（第 1 親だけをたどり、PR の head の側の削除を見ない） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `final_version` | 同じパスを 2 回消すと、最も後の削除の直前の内容 | squash で配布コミットの削除が古い内容を持つと、PR の head の最終版。要求仕様書を変えていないコミットとマージを挟んでも、後の削除を選ぶ | 前後の分からない削除で内容が違えば止まる。探した順の最初の削除を返さない |
| `branch_deleted` | このブランチで消した版を返す | 起点より前の削除は拾わない | 浅い clone で止まる |
| `release_docs` | リリースブランチで直した版を返す。未マージの `strict` の squash でも読める | マージの後にベースブランチが進んでも同じ版 | git の起動が PR と Issue の数にも削除の候補の数にもよらず各 1 回以下で、`git merge-base` を打たない（`Git` を差し替えて数える） |
| `final_version`（マージの解消） | 片側が消し、他方が直した後のマージで競合を削除で解消すると、直した版を返し、`commit` はその版を持つ親になる | 片側が直してから消し、他方が触らないか元の内容へ戻したマージ（競合が無い）では、消した側の版を返す | 両側が別々に直した内容をマージで消すと、`precondition` で止まる |

## 読むコマンド（`domains/records/requirements_cmd.py`）

満たす決定: 決定 2、受け入れ条件 3・7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `add_parsers` | `domains/records/requirements_cmd.py` | 新設 | `(sub: Any) -> None` | `records requirements show`・`stamp`・`pr-body` の引数を登録する（`pr-body` の仕様は「工程へ渡す値の組み立て」） |
| `_show` | `domains/records/requirements_cmd.py` | 新設 | `(args: argparse.Namespace, root: Path) -> dict[str, Any]` | 読み先を選んで要求仕様書を読み、要求仕様書 1 本につき 1 要素の結果 JSON を返す |
| `write_out` | `domains/records/requirements_cmd.py` | 新設 | `(out: Path, docs: Sequence[Doc], sources: Sequence[Path]) -> dict[str, str]` | 本文を所有者だけが読める権限で書き、パスごとの `body_path` を返す |
| `_stamp` | `domains/records/requirements_cmd.py` | 新設 | `(args: argparse.Namespace, root: Path) -> dict[str, Any]` | `stamp_plan` を呼び、番号ごとの条件の文を結果 JSON で返す |
| `stamp_plan` | `domains/records/requirements_cmd.py` | 新設 | `(root: Path, plan: str, *, git: Git, repo: str, base: str, remote: str) -> list[dict[str, Any]]` | 実装計画の版の行を、1 回の読み出しから作った条件一覧の版で書き直す |
| `_parser` | `domains/records/cli.py` | 変更 | 今のまま | `requirements_cmd.add_parsers` を呼ぶ 1 行を足す |

- `write_out`
  - 事前条件: `sources` は要求の正を置くディレクトリ（`--cwd` の作業場所の `issues/` と、メインディレクトリの `issues/`）。無いものは渡さない
  - 副作用: `out` を `worker_paths.open_workdir` で 1 回開き、1 本目を書く前に、開いた記述子の（デバイス、inode）が `sources` のどれとも違うことを確かめる。続けて `write_file(..., owner_only=True)` で置き、返す前に `check_unshared` を通す
- `stamp_plan`
  - 事前条件: `plan` は作業場所の `issues/` の実装計画（`issue_docs.PLAN_PATH` の形で、`review_units_decide.has_units` が真）
  - 事後条件: 変えるのは `受け入れ条件のハッシュ値: #<番号>=<版>` の行だけ。単位の表の条件の範囲は `cited_criteria` から範囲のまま受け、要求仕様書を読んで範囲の端を条件の数に照らしてから `expand_spans` で展開する（桁の多い番号を誤って書いた範囲で、照らす前にメモリを使い切らないため）
  - 副作用: 実装計画は `worker_paths_swap.replace_unchanged` で書き換える。この設計では、最初に読んだ後に並行して保存された変更を検出したら、その変更を保持して `precondition` で止まる。元のパスに戻せない場合は、下の異常系の表に従い回収先を知らせる。照らしてから `os.replace` で置き換える方式では、照らした後に利用者のエディタが保存した編集を古い本文で上書きする。名前を一時ディレクトリへ移してから照らす方式では、移している間に強制終了すると、元のパスから計画を読めなくなる。そのため、新しい内容のファイルと計画を名前を空けずに入れ替え、外れた側が読んだときのままかを入れ替えた後に確かめ、違えば入れ替えを戻す（関数の表の `replace_unchanged`）。成功を返す条件は、書き換えが要るかどうかで分かれる。書き換えた場合は、外れた側が読み取り時のままで、元のパスが新しいファイルを指すことを確かめてから成功を返す。外れた側に編集が入らなくても、入れ替えた後に別のファイルを元のパスへ移す保存が入れば、ハッシュ値を書いていない計画が元のパスに残るためである。すでにハッシュ値が一致する場合は、回収が必要な残りがなく、計画が読み取り時のままであれば、交換せずに成功を返す
  - 同時に打たれたときの排他: 同じ計画を同時に書き換える実行だけを順に進め、別の計画を書き換える実行は待たせない。そのために、同じ計画に対する残りの確かめから書き換えの後始末までを、`worker_paths_swap.swap_lock` を持ったまま行う。持たないと、後から打った実行が、先に打った実行の入れ替えの途中にある復旧用のディレクトリを止まった残りと読み違えて消し、先の実行の外れた側を失うためである
    - ロックの対象: 計画ごとのロックのファイルに `flock` をかける。復旧用のディレクトリは計画ごとに決まるので、ロックも計画ごとに分ければ、別の計画の残りを読み違えることは無い。`issues/` 全体を 1 つのロックにする案は、同じ作業場所で別々の計画を更新する実行どうしを待たせるので採らない
    - ロックの保存先: ロックのファイルは作業場所に置かない。作業場所に置くと、強制終了でロックのファイルを消せなかったときに、未追跡のファイルとして利用者の `git status` に出て、一括ステージの対象にも入るためである。保存先は `requirements_cmd.lock_place` が次の表で決め、その直下に `swap-<16 桁>.lock` の名前で置く。16 桁は、`issues/` の（デバイス, inode）と計画の名前から作るハッシュ値である

      | 実行の環境 | 保存先 |
      | --- | --- |
      | OS のアカウント情報に実効 UID の項目があり、そのホームの下に保存先を作れる（書き込める） | 状態の既定の保存先 `<ホーム>/.local/state/<プラグイン名>` |
      | アカウント情報に実効 UID の項目が無い（`docker --user` や OpenShift など、任意の UID で動かすコンテナ） | UID ごとの共有の保存先 `/tmp/<プラグイン名>-stamp-<UID>` |
      | ホームの下に保存先を作れない（読み取り専用のホームなど） | 同上 |

      - ホームは OS のアカウント情報（`pwd.getpwuid(os.geteuid()).pw_dir`）から引き、環境変数の `HOME`・`NDF_STATE_HOME`・`XDG_STATE_HOME`・`TMPDIR` は読まない。状態の保存先（`identity.load().state_dir`）はこれらの環境変数で変わるので、そこに置くと、環境変数の違う実行どうしが同じ計画に別々のロックを取る。すると後の実行が、先の実行の入れ替えの途中にある復旧用のディレクトリを止まった残りと読み違えて消し、先の実行が外した計画を失うためである。表のどの行に当たるかは UID のアカウント情報とホームの書き込みの可否だけで決まるので、環境変数の違う実行どうしも同じ保存先を選ぶ
      - 共有の保存先を用意する理由: ホームだけを使うと、アカウント情報に無い UID では `pwd.getpwuid` が `KeyError` で落ち、読み取り専用のホームではロックを作れない。どちらも、作業場所に書き込めても `stamp` で計画を更新できなくなる。`/tmp` の名前はほかの利用者も先に作れるが、保存先を開くときの `check_unshared` が、呼んだ利用者の持ち物でない・ほかの利用者が書き込める保存先を拒み、何も書かずに `precondition` で止まる。同じ考え方の保存先は `adapters/write_gate.py`（`/tmp/ndf-github-<UID>`）にもある
      - `issues/` は `check_unshared` を通るので、名前を作れるのはそのオーナーだけである。そのため、オーナーごとの保存先に置けば、同じ計画を書き換える実行はすべて同じロックを取る
      - 作業場所の中に入る保存先: ロックの保存先が作業場所かメインディレクトリの中に入るとき（ホームを丸ごと管理するリポジトリなど）は、何も書かずに `precondition` で止まり、保存先のパスを知らせる（`_stamp` の `_check_lock_place`）。そうした構成はまれなので、別の保存先を探さずに止めて知らせるほうを選ぶ
    - 開ける人: ロックのファイルは `worker_paths.open_lock` で開き、オーナーだけが読み書きできる（グループとほかの利用者に何も許さない）ファイルだけを使う。`flock` は読み取りで開いた記述子でもかけられるので、ほかの利用者が読めるファイルやディレクトリでロックすると、読めるだけの別の利用者が同じロックを取り、書き換えを止められるためである
    - 待ちの上限: ロックを取れなければ 0.05 秒おきに取り直し（`tenacity`）、上限の設定の `records.stamp-lock`（5 秒）までに取れなければ、何も変えずに `precondition` で止まり、ほかの実行が書き直していると知らせる。名前があると確かめてから開くまでに、先の実行がロックのファイルを消したときも、同じ待ち時間の中で開き直す。上限を秒の単位にしたのは、ロックの中で git もネットワークも使わず、作業場所の中のファイルの操作だけを行うためである。それでも終わらない実行は、一時停止されたか、ファイルシステムが応答しないなど、待っても終わらない状態にあると見なし、利用者を待たせ続けずに止まって知らせる。ロックの中の所要時間は測っていない
    - 後片付け: 抜けるときは、片付けを受け持つ復旧用のディレクトリ（次の項目）が受け持ちの一覧に残っていなければ、ロックを持ったままロックのファイルを消す。消される前のファイルを開いて待っていた実行は、ロックを取った後に、名前がまだ同じファイルを指すかを照らし、違えば開き直す
    - 中断した実行が残した空のディレクトリ: この設計では、NDF が自分で作ったか中身を消し始めた復旧用のディレクトリだけを、空のときに自動で消す。どれがそれに当たるかは、ロックのファイルに書いたディレクトリの（デバイス, inode）の一覧（以下「受け持ちの一覧」）で見分ける。名前だけで見分けると、実行の途中に利用者が同じ名前で作った空のディレクトリまで消すためである
      - 一覧に載せる時点: ディレクトリを作った直後と、前回の残りの中身を消し始める前に、そのディレクトリの（デバイス, inode）を受け持ちの一覧に書く（`swap_lock` が渡す `SwapGuard` の `track`。`replace_unchanged`・`interrupted_swap`・`drop_interrupted` が呼ぶ）
      - 消す時点: ロックを取ったときと抜けるときに、同じ名前のディレクトリが空で、その inode が受け持ちの一覧にあれば消す（`SwapGuard.settle`）。前の実行が、ディレクトリを作ってから記録ファイル `record` を書くまでの間か、`record` を消してからディレクトリを消すまでの間に止まって残したものも、ロックを取ったときにこの確かめで消して続ける
      - 消さないもの: 名前が同じでも inode が受け持ちの一覧に無いディレクトリは、作ったのが利用者かもしれないので消さない
      - 消せなかったとき: 受け持ちの一覧にある空のディレクトリを消せなければ、一覧を書いたロックのファイルを残す。次の実行が同じ確かめをしてから消し直すので、消せる状態に戻して打ち直せば自動で片付く
      - 一覧から外す条件: `SwapGuard.settle` は、一覧にあるディレクトリの持ち主と権限を先に確かめ、その後で中身を確かめて、次の表のとおり一覧から外すか残す。一覧が空になったときだけ、ロックのファイルを消す（上の「後片付け」）
        - 持ち主と権限の確かめ: 名前が一覧と同じディレクトリ（同じ（デバイス, inode））を指すとき、そのディレクトリを実効 UID が所有し、グループとその他の利用者に権限が何も無いことを、中身を見る前に確かめる。所有者自身は、グループやその他の利用者に権限を付けた後も中を読めるので、中身を先に見ると、一時的に権限を広げたディレクトリを「中に項目がある」と判定して一覧から外してしまうためである
        - 表は上の行から順に当てはめ、最初に当たった行の扱いにする

        | 確かめた結果 | 一覧 | 理由 |
        | --- | --- | --- |
        | 名前が消えた、または別の項目（ディレクトリでないもの、リンク、inode が一覧に無いディレクトリ）に置き換わった | 外す | 受け持つディレクトリがもう無い |
        | 持ち主と権限の条件を満たさない（実効 UID の持ち物でない、グループかその他の利用者に権限がある）、開けない、または中を読めない | 残す | 一時的に開けない間や権限を広げている間に打った `stamp` が一覧を消すと、持ち主と権限を戻して打ち直しても自動で片付かなくなる |
        | 条件を満たし、空のディレクトリを削除できた | 外す | 片付け終えた |
        | 条件を満たし、空のディレクトリを削除できない | 残す | 次の実行が同じ確かめをしてから消し直す |
        | 条件を満たし、中に項目がある | 残す（`record` を読まず、中身にも触れない） | 中身のあるディレクトリを一覧に残すか外すかは、この後に `interrupted_swap` が `record` を 1 回読んで決める（次の表）。`settle` でも `record` を読むと、ロックを取ったときと抜けるときの分だけ、同じ実行の中で同じ記録を読み直すことになる |

      - 中身のあるディレクトリの一覧の更新: `interrupted_swap` は、下の「途中で止まった前回の続き」の表で判定した結果を使い、受け持ちの一覧を次のとおり更新する

        | `interrupted_swap` の判定 | 一覧 | 理由 |
        | --- | --- | --- |
        | 「消して続ける」行（`record` と準備中の出力を消す） | 中身を消す前に載せ、ディレクトリを消した後に抜けるときの `settle` が外す | 消し始めてから止まっても、次の実行が空のディレクトリを片付けられる |
        | `data` が記録の inode と違う（入れ替えで外れた側が残る） | 外す（`SwapGuard.forget`） | 有効な `record` が残るので、次の実行も `interrupted_swap` が同じように見分けられ、一覧で覚えておく必要が無い |
        | NDF が作った形と確かめられない（下の表の最終行） | 変えない（載っていれば残し、中身には触れない） | 外すと、利用者が足された項目を取り除いて `stamp` を打ち直したとき、NDF が作った空のディレクトリが「受け持ちの一覧に無い」と扱われ、自動で片付かずに計画の更新が止まる |

        記録が途中で切れている場合は、どこで切れたかで扱いが分かれる。NDF の先頭行と計画の名前を書き終え、inode の行がまだ無いとき（`data` を作った後、中身を書く前）は、上の表の「消して続ける」行に当たり、自動で片付ける。計画の名前を書いている途中で止まったときは、`data` はまだ作っていない。そのため、書いた部分が正しい記録の先頭部分と一致し、`data` が無いときだけ自動で片付ける。`data` があるか、書いた部分が正しい記録と違えば、NDF が作った形と確かめられないので、中身を残して止まる（上の表の最終行）。自動で片付ける 2 つの場合は、下の表の「計画の名前を書き終え」の行と「計画の名前の途中まで」の行に当たる。先頭行と計画の名前を書き終えた後に、inode の行の途中で切れたときの扱いは、次の段落で書く

        inode の行が途中で切れた記録は、受け持ちの一覧で NDF が作ったと確かめられれば自動で片付ける。入れ替えは inode の行を書き終えてから行うので、この記録が残るのは入れ替えの前に止まったときだけで、`data` は無いか準備中の出力である。そのため、ディレクトリの inode が受け持ちの一覧にあり、切れた行が `<デバイス> <inode>` の先頭部分の形をしていれば、`data` が無いときと、`data` の（デバイス, inode）の行が切れた行で始まるときは、下の表の「inode の行の途中で切れた」行として消して続ける。受け持ちの一覧に無いとき、切れた行がその形でないとき、`data` がほかのファイルを指すときは、`data` がどのファイルかを記録から決められないので、中身にも受け持ちの一覧にも触れずに止まる（下の表の最終行）。止まって利用者に片付けを求めると、NDF が作ったと分かっている一時ファイルを利用者が調べて消すことになり、片付けまで打ち直しも通らないためである

        記録が空か、NDF が作ったことを示す先頭行の途中までしか無いときは、記録だけでは作ったのが NDF か利用者かを見分けられないので、受け持ちの一覧で見分ける。自動で片付けるのは、ディレクトリの inode が一覧にあり、書いた部分が正しい記録の先頭部分と一致し、`data` が無いときだけである。`data` は先頭行を書いた後に作るので、先頭行の途中で止まったときに `data` があれば、NDF が書いた順と合わない。この条件を外れるときは、上の表の「NDF が作った形と確かめられない」行として、中身を残して止まる（下の表の「記録が空か NDF の先頭行の途中まで」の 2 行）

        記録は 1 回の書き込みで書く。書けた長さが足りなければ、入れ替えを行わずに失敗として扱い、準備中の出力と記録の削除を試みる。途中で切れた記録が残るのは、次の 2 つの場合である
        - 書き込みの途中で強制終了したとき
        - 短い書き込みから戻った後の削除が終わらなかったとき（削除の途中で強制終了した、`unlink` が失敗した）

        どちらの場合も入れ替えは行っていないので、計画は読んだときのままである。次の実行は、残った記録を下の表の条件に従って判定する。どちらの場合もディレクトリは作った直後に受け持ちの一覧へ載っているので、空き容量か上限を直して打ち直せば、残りは自動で片付く。短い書き込みは空き容量やファイルの大きさの上限（クォータ・`ulimit -f`）で起きるので、`stamp` は権限の失敗と分けて案内する（異常系の表の「記録を書き切れない」行）

        短い書き込みの後の削除が `unlink` の失敗で終わらなかったときは、書き込みの失敗のほうを上げ、片付けの失敗と残った復旧用のディレクトリのパスをその例外に添える（`worker_paths_swap.left_behind`）。片付けの失敗で置き換えると、`stamp` は「権限を直して打ち直す」とだけ案内し、利用者が権限を直しても容量が足りずに打ち直しが通らないためである。書き込みの失敗には、書けなかったファイルのパス（復旧用のディレクトリの記録・`data`、ロックの保存先のロックのファイル）を付ける。`write` と `pwrite` の例外はパスを持たず、ホームと作業場所が別のファイルシステムにあると、どちらの容量を直せばよいかを利用者が判断できないためである
      - 一覧に載らない短い間: 受け持ちの一覧にはディレクトリを作った直後に書くので、作ってから一覧に書くまでのごく短い間に強制終了すると一覧に載らない。そのとき残った空のディレクトリは、下の表の「受け持ちの一覧に無い」行として扱い、自動では消さずに `precondition` で止まってパスを知らせる。この間はディレクトリを作る 1 回の呼び出しと記録を書く 1 回の書き込みの間だけで、止まっても計画と外れた側は失わない。そのため、作る前に記録を書いて作成元を確かめる仕組み（作った後に名前を移す手順が要る）は足さない
    - ロックは要求仕様書を読み終えた後に取るので、git を起動している間はほかの実行を待たせない
    - 後の実行は、ロックを取った後に計画を照合する。最初の読み取りから変わっていれば `precondition` で止まり、変わっていなければ残りの確認と必要な書き換えを続ける。先の実行がハッシュ値を書き換えたときは、計画が変わっているので後の実行は止まり、打ち直せば今の計画から確かめ直す。先の実行が書き換えなかった（ハッシュ値が既に一致していた）ときは、計画は変わっていないので、後の実行は止まらずに復旧用のディレクトリの確認と必要な書き換えを続け、その結果を返す
  - 復旧用のディレクトリ: 入れ替えに使う一時ディレクトリは、計画の名前のハッシュ値から決まる `issues/.ndf-swap-<16 桁>` の 1 つだけである。中には記録ファイル `record` と、新しい内容のファイル `data` だけを置く。記録には最初に NDF が作ったことを示す先頭行と計画の名前を書き、`data` を作った直後（中身を書く前）に、`data` の（デバイス, inode）の行を足す。入れ替えると、`data` の名前は外れた側（入れ替える前の計画）を指し、記録の inode とは違うファイルになる。これにより、強制終了の後でも、残っている `data` が準備中の出力か外れた側かを見分けられる。後始末は `data`、記録、ディレクトリの順に消し、記録を最後まで残す
  - 途中で止まった前回の続き: 書き直す前に、復旧用のディレクトリを `worker_paths_swap.interrupted_swap` で調べる。入れ替える直前に保存が入り、入れ替えた直後に強制終了すると、元のパスには保存より前の本文が残り、保存した本文は復旧用のディレクトリの側に残るためである。残りは計画ごとに 1 つだけで、どこで止まったかで次のように扱う

    | 残りの状態 | どこで止まったか | 扱い |
    | --- | --- | --- |
    | 空のディレクトリで、inode が受け持ちの一覧にある | ディレクトリを作ってから記録を書くまで、または記録を消してからディレクトリを消すまで | 消して続ける（上の「中断した実行が残した空のディレクトリ」）。利用者の操作は要らない |
    | 空のディレクトリで、inode が受け持ちの一覧に無い | NDF の実行が残したと分からない（利用者かほかの手が作ったかもしれない。NDF がディレクトリを作ってから一覧に書くまでのごく短い間に止まった場合も含む） | 消さずに `precondition` で止まり、ディレクトリのパスを知らせる。中身が無いと、NDF が作ったのか利用者が作ったのかを見分けられないためである |
    | 記録が NDF の先頭行と計画の名前を書き終え、inode の行が無い | `data` を作った後、中身を書く前 | 消して続ける（入れ替えていないので、元の計画は変わっていない） |
    | 記録が NDF の先頭行を書き終え、計画の名前の途中までで、書いた部分が正しい記録の先頭部分と一致し、`data` が無い | 計画の名前を書いている途中（`data` を作る前） | 消して続ける（入れ替えていないので、元の計画は変わっていない） |
    | 記録が空か NDF の先頭行の途中までで、書いた部分が正しい記録の先頭部分と一致し、`data` が無く、ディレクトリの inode が受け持ちの一覧にある | 記録の先頭行を書いている途中（`data` を作る前） | 消して続ける（一覧から NDF が作ったと分かり、入れ替えていない） |
    | 記録が空か NDF の先頭行の途中までで、ディレクトリの inode が受け持ちの一覧に無い | NDF の実行が残したと分からない（利用者が同じ名前のディレクトリと `record` を作ったかもしれない） | 消さずに `precondition` で止まり、ディレクトリのパスを知らせる。記録に先頭行が無いと、作ったのが NDF か利用者かを見分けられないためである |
    | 記録の先頭行と計画の名前の後に、改行で終わる inode の行が 1 行だけあり、`data` が無いか記録の inode のまま | 入れ替えの前、入れ替えを戻した後、後始末の途中 | 消して続ける（`data` は準備中の出力で、利用者の編集を持たない） |
    | 記録の先頭行と計画の名前の後に、改行で終わらない inode の行（`<デバイス> <inode>` の先頭部分）があり、ディレクトリの inode が受け持ちの一覧にあり、`data` が無いか、`data` の（デバイス, inode）の行が切れた行で始まる | inode の行の途中で切れた（短い書き込み。入れ替えの前）か、その後の片付けの途中 | 消して続ける（入れ替えていないので、元の計画は変わっていない） |
    | `data` が記録の inode と違う | 入れ替えた後 | `data` のハッシュ値の行を今回の値で書き直したものが、今回書く本文と同じなら、失う編集は無いので消して続ける。違えば、計画も残りも変えずに `precondition` で止まり、`data` のパスを知らせる。消す直前に、中の名前が `record` と `data` だけで、`data` の中身が照らしたときと同じかを確かめ直す。開き直せない・名前が足された・中身が変わったなどで消し終えられなければ、片付いたと扱わずに `precondition` で止まり、`data` のパスを知らせる |
    | オーナーが違う、リンク、記録が無いか読めない、`record` と `data` のほかの名前がある、記録の先頭行か名前が違う、記録が計画の名前の途中までしか無いのに `data` がある、先頭行と計画の名前の後に改行で終わらない inode の行があり、上の「inode の行の途中で切れた」行に当たらない（受け持ちの一覧に無い、行の形が違う、`data` がほかのファイルを指す） | NDF が作った形と確かめられない | 何も消さずに `precondition` で止まり、ディレクトリのパスを知らせる |

    ハッシュ値の行が既に今の値で、書き直しが要らないときも同じ確かめをする。記録の先頭行と計画の名前が正しくても、その後の inode の行が改行で終わっていなければ、記録が不完全と判定する。このときは、上の「inode の行の途中で切れた」行に当たれば片付け、当たらなければ `data` がどのファイルかを記録から決められないので、中身に触れず、受け持ちの一覧にも残す
  - 残りの探し方: 復旧用のディレクトリの名前は計画の名前から決まるので、残りの確かめは名前の `lstat` 1 回で済む（残りがあるときだけ、そのディレクトリの中を列挙して記録を読む）。`issues/` の直下を毎回列挙して `.ndf-` で始まる名前を探す案は、ディレクトリの名前を乱数で付けられるが、残りも書き換えも無い実行にも、`issues/` の全件の列挙と並べ替えを 1 回ずつ足す。また、ほかの処理が作った一時ディレクトリまで調べる対象に入る。計画ごとに決まった名前にすると、同じ計画を同時に書き換えられないが、それは上の排他で元から順に行うので失うものが無い。そのため決まった名前を選ぶ
  - 読み取りの回数: 計画の本文を全体で読むのは、書き直しが要る成功の経路で 3 回である（最初の読み取り、入れ替えの前の照合、入れ替えの後の照合）。入れ替えの前の照合は、最初の読み取りから要求仕様書を読み終えるまでの間（git を起動する数秒）に入った保存の上に、古い本文から作った内容を一瞬でも出さないためにある。入れ替えの後の照合は、前から開いていた記述子への上書きを見つけるためにある。更新時刻と大きさだけで比べる案は、読み取りを 2 回に減らせるが、更新時刻の刻みが粗いファイルシステムで、同じ刻みの中の同じ大きさの上書きを見落とす。最初の読み取りで開いた記述子をそのまま書き直しに渡す案は、入れ替えの前の照合を省けるが、`read_bytes` と `replace_unchanged` の境界を変える。計画は数十 KB で、3 回の読み取りは git の起動に比べて小さいので、見落としの無い 3 回を選ぶ。読み取りは 64 KiB ずつ、読んだ長さを足した位置から続ける

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_show` | `--ref` と `--release` を両方渡した | 引数の誤り | argparse の排他のグループ | 止める | 終了コード 2（argparse） | 直して打ち直せる |
| `_show` | 要求仕様書の読み出しの失敗 | `RequirementsError` | `requirements_docs.find`・`release_docs` | 止める | `cause` をそのまま `result.stopped` に渡す。終了コード 1 | 原因を直して打ち直せる |
| `write_out` | 書き先がリンク・ディレクトリ・特殊ファイル、またはほかの利用者が名前を作れる | 共有の環境 | `worker_paths.check_writable`・`check_unshared` | 止める（何も書かない） | `precondition` | 書き先を直して打ち直せる |
| `write_out` | 出力先が要求の正のディレクトリ（作業場所かメインディレクトリの `issues/`） | 引数の誤り | 開いた出力先と `sources` の（デバイス、inode）の比較 | 止める（1 本も書かない） | `precondition`。同じディレクトリだと書く | 別の出力先を渡して打ち直せる |
| `stamp_plan` | 実装計画の形でない・別の Issue の計画・リンク・外のパス | 引数の誤り | `PLAN_PATH`・`has_units`・番号の重なり・`check_owned` | 止める（何も書かない） | `invalid` | 直して打ち直せる |
| `stamp_plan` | 読んだ後に計画が変わった（中身・所有者・グループ・モード・拡張 ACL のどれか） | 並行する保存（開いたままの記述子への上書き、別のファイルを名前へ移す保存、権限の変更） | 入れ替えた後に、外れた側を開いておいた記述子で確かめ直す（`replace_unchanged`） | 入れ替えを戻して止める（計画は変わった後の内容と権限のまま） | `precondition`。読んだ後に変わったと書く | 打ち直せる |
| `stamp_plan` | 入れ替えた後に計画が別のファイルへ置き換わり、入れ替えを戻せない | 入れ替えと確かめの間に、別のファイルを名前へ移す保存が入った（外れた側に編集が入らない場合を含む） | 入れ替えた後の確かめの最後の、名前が新しい内容のファイルを指すかの確かめ | 止める（今の計画を上書きせず、外れた側を一時ディレクトリに残す。`RetiredKept`） | `precondition`。外れた側の回収先のパスを書く | 回収先と今の計画を見比べてから打ち直せる |
| `stamp_plan` | 入れ替えた直後に止まった（強制終了・割り込み） | 利用者が止めた、プロセスが落ちた | 無し（入れ替えは 1 回の操作で、名前は空かない） | 計画は元のパスに新しい内容で残り、外れた側は記録（`record`）と一緒に復旧用のディレクトリに残る。割り込みのときは `RetiredKept` を上げる | 強制終了は出力無し。割り込みは `precondition` で回収先を書く | 打ち直すと、次の行の確かめをしてから進む |
| `stamp_plan` | 入れ替えの前か後始末の途中で止まった（強制終了） | 利用者が止めた、プロセスが落ちた | 書き直す前の `interrupted_swap`（記録の inode の行と `data` の inode の比較） | 計画は元のパスに読んだときの内容か新しい内容で残る。復旧用のディレクトリには、記録と準備中の出力か、空のディレクトリが残る。ロックの保存先には、受け持ちの一覧を書いたロックのファイルが残る | 出力無し | 同じコマンドを打ち直すと、残りを消して今の計画から書き直す。受け持ちの一覧に載っている空のディレクトリは自動で削除する。ディレクトリを作ってから一覧に載せる前の中断で残った空のディレクトリは自動では消さず、`precondition` で止まってそのパスを知らせる（下の「NDF の作った形でない」の行） |
| `stamp_plan` | 受け持つ空の復旧用のディレクトリを消せない、または権限が無くて開けない | 利用者が `issues/` の書き込みの権限か、そのディレクトリの読み取りの権限を外したなど | `SwapGuard.settle` | 受け持ちの一覧を書いたロックのファイルを残す。空のディレクトリが残るので、続く `interrupted_swap` で止まる | `precondition`。ディレクトリのパスを書く | 消せる状態に戻して打ち直すと、受け持ちの一覧から NDF が残したと分かるので消して続ける |
| `stamp_plan` | 前回の書き直しの外れた側に、今の計画に無い編集がある | 入れ替える直前に保存が入り、入れ替えた直後に止まった。または前回の `RetiredKept` の残りをまだ見比べていない | 書き直す前の `interrupted_swap` と、外れた側のハッシュ値の行を今回の値で書き直した本文の比較 | 残りは計画ごとに 1 つだけなので、その 1 つで決める。今の計画に無い編集があれば、計画も残りも変えずに止める。ハッシュ値の行のほかが今の計画と同じときだけ、残りを消して続ける | `precondition`。外れた側のパスを書く | 外れた側と今の計画を見比べ、要る編集を計画へ移してから残りのディレクトリを消して打ち直せる |
| `stamp_plan` | 復旧用のディレクトリが NDF の作った形でない（inode が受け持ちの一覧に無い空のディレクトリを含む） | 利用者かほかの手が同じ名前のディレクトリを作った、または中に名前を足した | `interrupted_swap`（オーナー・リンク・中の名前・記録の有無・記録の先頭行と計画の名前） | 止める（ディレクトリも計画も変えない） | `precondition`。ディレクトリのパスを書く | 中を確かめて片付けてから打ち直せる |
| `stamp_plan` | 照らした後に外れた側を消し終えられない | 照らしてから消すまでの間に、利用者かほかの手が中に名前を足した・`data` を書き換えた・ディレクトリを移した | `drop_interrupted` が偽を返す | 止める（残りを片付けたと扱わず、計画も変えない） | `precondition`。外れた側のパスを書く | 中を確かめ、要る編集を計画へ移してから残りのディレクトリを消して打ち直せる |
| `stamp_plan` | 同じ計画を同時に打った | 利用者か工程が 2 回起動した | `swap_lock` | 後の実行はロックを取った後に計画を照合する。最初の読み取りから計画が変わっていれば止まる。変わっていなければ、復旧用のディレクトリの確認と必要な書き換えを続ける | 計画が変わっていれば `precondition`。読んだ後に変わったと書く。変わっていなければ、続けた確認と書き換えの結果を返す（成功か、上の行のどれかの `precondition`） | 止まったときは打ち直せる |
| `_stamp` | ロックの保存先が作業場所かメインディレクトリの中にある | ホームか `/tmp` が作業場所かメインディレクトリの中にある | `_check_lock_place` | 止める（何も書かない） | `precondition`。保存先と作業場所のパスを書く | 保存先が作業場所の外になるよう作業場所の場所を変えてから打ち直せる |
| `_stamp` | OS のアカウント情報に実効 UID の項目が無い、またはホームの下に保存先を作れない | 任意の UID で動かすコンテナ、読み取り専用のホーム | `lock_place`（`pwd.getpwuid` の `KeyError`、ホームの書き込みの可否） | 止めずに、UID ごとの共有の保存先 `/tmp/<プラグイン名>-stamp-<UID>` を使って続ける | 止まらなければ成功の結果 JSON | 打ち直しは要らない |
| `stamp_plan` | 共有の保存先 `/tmp/<プラグイン名>-stamp-<UID>` を、ほかの利用者が先に作った | 共有の環境 | `swap_lock` の `check_unshared` | 止める（何も書かない） | `precondition`。安全に読み書きできないと書く | その保存先を片付けてから打ち直せる |
| `stamp_plan` | 同じ計画のロックを上限（`records.stamp-lock`）まで取れない | ほかの実行がロックを持ったまま終わらない | `swap_lock` の `SwapBusy` | 止める（何も書かない） | `precondition`。ほかの実行が書き直していると書く | その実行が終わってから打ち直せる |
| `stamp_plan` | 記録を書き切れない（短い書き込み）、または保存先の容量か大きさの上限で書けない | 保存先の空き容量の不足、クォータ、ファイルの大きさの上限（`ulimit -f`） | `_write_record` の書けた長さの比較（`RecordIncomplete`）、`OSError` の `ENOSPC`・`EDQUOT`・`EFBIG` | 入れ替えを行わずに止め、準備中の出力と記録の削除を試みる。削除が `unlink` の失敗で終わらなければ、書き込みの失敗を上げ、片付けの失敗と残ったディレクトリを添える（`left_behind`）。計画は読んだときのまま | `precondition`。記録を書き切れず計画を更新していないことと、書けなかったファイルのパスと、保存先の空き容量と大きさの上限を確かめる手順を書く（権限を直す案内は出さない）。削除が終わらなければ、残った復旧用のディレクトリのパスと片付けの失敗も書き、そのディレクトリの中を消せる権限に戻すよう案内する | 空き容量か上限を直して打ち直せる。削除が終わらず記録が残っていれば、打ち直したときに「途中で止まった前回の続き」の表の条件で判定し、受け持ちの一覧にあるので自動で片付けてから書き直す。ロックのファイルも、受け持つものが残らなくなった時点で消す |
| `stamp_plan` | 入れ替えに対応しないファイルシステム | NFS など | `exchange` の `OSError` | 止める（何も書かない） | `precondition`。読み書きできないと書く | 対応するファイルシステムの作業場所で打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `add_parsers` | `domains/loop/acceptance.add_parsers` の登録の形 | `domains/loop/acceptance.py` を読んだ | 使う（同じ形でサブコマンドを足す） |
| `write_out` | `domains/records/cli._write_result`（`records design check` の書き出し） | `domains/records/cli.py` を読んだ | 使えない（入力と同じファイルへの上書きを断る検査で、所有者だけの権限にしない）。`worker_paths.write_file` を使う |
| `stamp_plan` | `review_units_decide.has_units`・新設の `stamped` | `core/plan/review_units_decide.py` を読んだ | 使う |
| `_show`・`_stamp` | `core/requirements_docs.find`・`requirements_history.release_docs`・`acceptance_record.read_map` | この文書の各節 | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_show` | 同じ番号を重ねて渡すと要素 1 つ | `--out` で `body` の代わりに `body_path` | 読めない理由ごとの `cause` |
| `write_out` | 0600 で置く | 同名の 0644 のファイルがあっても 0600 になる | 書き先がリンク、差し替えられるディレクトリ、作業場所の `issues/`（別の名前のリンクから指した場合を含む）で何も書かない |
| `stamp_plan` | 版の行を書き、番号ごとの文を返す | 版の行が既にあれば置き換える。前回の外れた側がハッシュ値の行のほかは同じなら消して続ける。入れ替えの前に止まった書きかけの出力は消して続ける | 要求仕様書・設計書・別の Issue の計画・リンク・外のパス・読んだ後の変更・今の計画に無い編集を持つ前回の外れた側・NDF が作った形でない復旧用のディレクトリで書かない。テストは要求仕様書の読み出しを差し替え、Git を起動しない（Git との接続は CLI のテストで確かめる） |

## 確認の記録（`domains/loop/`）

満たす決定: 決定 4・決定 10、受け入れ条件 7・9・10、不変条件 I3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `TableRow` | `core/plan/inputs_decide.py` | 新設（型） | `NamedTuple(kind: str, means: str, version: str, number: int)` | 確認の表の 1 行。`version` は条件の版、`number` は表示用の番号 |
| `Check` | `domains/loop/acceptance_decide.py` | 変更（型） | `TableRow` の別名にする（今の `NamedTuple(kind, means)` から欄が増える） | 確認の記録の 1 行 |
| `RunTable` | `core/plan/inputs_decide.py` | 新設（型） | `NamedTuple(run: str, path: str, rows: tuple[TableRow, ...])` | 実行と要求仕様書の組の表 1 つ |
| `read_tables` | `core/plan/inputs_decide.py` | 新設 | `(body: str) -> dict[tuple[str, str], RunTable]` | `## 受け入れ条件の確認` の下の `### 実行 <印> / <パス>` ごとの表を読む |
| `counted` | `core/plan/inputs_decide.py` | 新設 | `(table: Optional[RunTable], criteria: Sequence[tuple[int, str]]) -> dict[int, TableRow]` | （番号、条件の版）の並びを受け、版が合う行だけを今の番号で返す |
| `recorded_body` | `domains/loop/acceptance_decide.py` | 変更 | `(body: str, run: str, path: str, criteria: Sequence[Criterion], pre_merge: Mapping[int, str], post_release: Iterable[int]) -> str` | 指した組の表だけを書き換え、版の合わない行を残し、ほかの組の表を変えない |
| `table_text` | `domains/loop/acceptance_decide.py` | 新設 | `(table: RunTable) -> str` | 表 1 つを見出しつきの Markdown にする |
| `table_digest` | `domains/loop/acceptance_decide.py` | 新設 | `(text: str) -> str` | 退避するコメントの識別子に使う、表の文の SHA-256 の先頭 12 桁を返す |
| `CopyRow` | `domains/loop/acceptance_decide.py` | 新設（型） | `NamedTuple(criterion: str, kind: str, means: str)` | 対応の記録の `tables` の 1 行。表示用の番号と書式は持たない |
| `same_rows` | `domains/loop/acceptance_decide.py` | 新設 | `(table: RunTable, copy: Sequence[CopyRow]) -> bool` | 本文の表の行を（条件の版・区分・手段）の集合にし、対応の記録のコピーの行の集合と比べる。表示用の番号・行の順・列の幅や空白などの書式は比べない |
| `without_tables` | `domains/loop/acceptance_decide.py` | 新設 | `(body: str, same: Mapping[tuple[str, str], Sequence[CopyRow]], saved: Mapping[tuple[str, str], str]) -> tuple[str, list[tuple[str, str]]]` | `same` の組は `same_rows` が真の表だけを、`saved` の組は退避した Markdown（`table_text` でなく本文から切り出した元の文）と文が同じ表だけを消し、消せなかった組を返す |
| `_record` | `domains/loop/acceptance.py` | 変更 | 今のまま（`argparse.Namespace -> dict`） | 要求仕様書を読み、版を照らしてから共通の書き換えで記録する |
| `_show` | `domains/loop/acceptance.py` | 変更 | 今のまま | `--run` なら Issue の本文の表、`--release` なら `acceptance_release.show_release` を返す |
| `_check` | `domains/loop/acceptance.py` | 変更 | 今のまま | Issue ごとに要求仕様書の条件と記録を照らす。`--mode legacy-refactor` だけは `ok` |
| `_check_one` | `domains/loop/acceptance.py` | 変更 | `(doc: Doc, table: Optional[RunTable], wanted: set[int]) -> tuple[list[Criterion], list[Criterion], dict[int, Check]]` | 1 本の要求仕様書の（照らす条件、記録の無い条件、記録）を返す |
| `parse_digests` | `domains/loop/acceptance.py` | 新設 | `(values: list[str], issues: list[int]) -> dict[int, str]` | `<Issue>:<条件一覧の版>` の並びを読む |
| `_new_run` | `domains/loop/acceptance.py` | 新設 | `(a: argparse.Namespace) -> dict[str, Any]` | 無作為な実行の印を `outputs.run` で返す |
| `add_parsers` | `domains/loop/acceptance.py` | 変更 | 今のまま | `--run`・`--criteria-digest`・`--mode`・`new-run`・`prune`・`show` の追加の引数を登録する |
| `show_release` | `domains/loop/acceptance_release.py` | 新設 | `(a: argparse.Namespace) -> dict[str, Any]` | 対応の記録と `--records`（`records` の出力）の版を照らし、配布した要求仕様書と Issue・実行ごとの区分を返す |
| `prune` | `domains/loop/acceptance_release.py` | 新設 | `(a: argparse.Namespace) -> dict[str, Any]` | 閉じた Issue の本文から確認の表を消し、対応の記録にコピーの無い表はコメントへ退避する |
| `_prune_one` | `domains/loop/acceptance_release.py` | 新設 | `(hub: GitHub, bodies: BodyStore, cwd: Path, issue: int, copies: Mapping[tuple[str, str], Sequence[CopyRow]]) -> dict[str, Any]` | Issue 1 件の表の退避と削除。`copies` は対応の記録の `tables` の行（`CopyRow`: `criterion`・`kind`・`means`）で、Markdown に組み直さない |

- `_record`
  - 事前条件: `--run` と `--criteria-digest` がある（無ければ argparse が `invalid` の形で断る）
  - 事後条件: Issue の本文の `(run, path)` の表に、渡した条件の番号の今の版の行がそろう。ほかの組の表は変わらない
  - 副作用: その Issue の番号のロックを取り、`issue_body.rewrite(..., verify=...)` で本文を読み・書き・読み直す
- `_new_run`
  - 事後条件: `secrets.token_hex(6)`（12 桁）を返す。打つたびに違う値になり、既定値を持たない
- `show_release`
  - 事後条件: 要求仕様書 1 本につき 1 要素で、`checks` はその Issue の `acceptance_record_decide.chosen_run` の実行の行だけを持つ。実行が無いか印が空の Issue は区分を返さない
- `prune`
  - 副作用: Issue ごとに、まず `issue_body.rewrite` を 1 回呼び、ロックの中で読んだ本文の表を、対応の記録のコピーと `same_rows` で比べる（保存した行データで判定し、Markdown を組み直さない）。退避する表が無ければ、`change` がコピーと同じ表を消した本文を返して終わる（本文の読みは 1 回）。退避する表があれば、この回の `change` は本文を変えずに返し、退避する表を控える。続けてコメントを読み、識別子 `<!-- ndf:acceptance-table <値> -->` と表の文が同じ信用する書き手のコメントが無いときだけ投稿する。退避した表は、本文から切り出した元の Markdown をそのまま控える（識別子の `table_digest` もこの文から計算する）。投稿の後に `rewrite` をもう 1 回呼び、ロックの中で読み直した本文から、コピーと `same_rows` が真の表と、控えた元の Markdown と文が同じ表を、1 回の PATCH で消す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_record` | 要求仕様書が無い | 要求の工程を通っていない | `requirements_docs.find` | 止める（何も書かない） | `incomplete` | 書いて打ち直せる |
| `_record` | 条件一覧の版が今と違う | 確かめた後に条件が並び替わった | `criteria_list_digest` と `--criteria-digest` の比較 | 止める（何も書かない） | `check_failed`。今の版を書く | 確かめ直して打ち直す |
| `_record` | 無い番号を渡した | 引数の誤り | `criteria` の番号の集合 | 止める | `invalid` | 直して打ち直せる |
| `_record` | 当て直しの上限を超えても記録がそろわない | ロックの外の書き手 | `issue_body.rewrite` の `settled` | 止める | `incomplete`（今と同じ文） | 打ち直せる |
| `_check` | 要求仕様書が無い | 同上 | `find` | 止める | `incomplete`。`--mode legacy-refactor` なら読まずに `ok` | 書いて打ち直せる |
| `_check` | `--criteria` で条件を絞る Issue に対応する `--criteria-digest <Issue>:<条件一覧の版>` が無い、または指定した版が現在の版と違う | 実装計画が古い | `parse_digests` と今の版 | 止める | 無ければ `invalid`、違えば `check_failed` | `stamp` を打ち直す |
| `show_release` | `--records` の Issue の集合か版が今読んだ記録と違う | `records` の後の訂正 | `acceptance_targets` の比較 | 止める（何も返さない） | `precondition`。`records` から打ち直すと書く | 打ち直せる |
| `prune` | 対応の記録を読めない | 記録が無い・編集された | `acceptance_record.read_map` | 止める（本文を変えない） | `precondition` | 打ち直せる |
| `_prune_one` | コメントの投稿の後で本文の更新に失敗 | GitHub の一時的な失敗 | `GitHubError` | 呼び出し元へ返す（その Issue を失敗の項目にする） | 項目に理由。全体は `incomplete` | 打ち直すと投稿を省いて本文の更新から続く |
| `_prune_one` | 退避の後に本文の表が変わった | 画面からの編集 | `without_tables` が返す消せなかった組 | 既定値で続ける（その表を残す） | 項目に残した組を書く | 次の `prune` が同じ手順で扱う |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 並行する実装の単位の `record` | 要求仕様書の番号の Issue の本文 | `issue_body.BodyLocks(cwd).path(Issue の番号)` のファイルロック（同じリポジトリの worktree が共有） | 同じ入力で打ち直すと同じ本文になる |
| `record` と進行・クリーンアップの記録 | 同じ Issue の本文 | 同じロック（番号ごと） | 各自のセクションだけを差し替える |
| `prune` の打ち直し | Issue のコメント | 識別子のコメントの有無 | 投稿済みなら本文の更新から再開する |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_record`・`_check` | 要求仕様書のパス・Issue の番号・実行の印・条件の番号と区分 | 結果 JSON の `items`・`outputs` | 条件の文（`gaps` の理由には今と同じく文を載せる） |
| `show_release` | 数えない行と理由 | 結果 JSON の `outputs.skipped` | 要求仕様書の本文（`--out` のときはパスだけ） |
| `prune` | Issue ごとの消した組・退避したコメントの URL・残した組 | 結果 JSON の `items` | 本文の全文 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read_tables`・`table_text` | `core/plan/inputs_decide.checks_table_spans`・`check_rows`・`split_row`・`cell` | `core/plan/inputs_decide.py` を読んだ | 使う（表の切り出しと行の分割） |
| `counted` | `core/requirements_decide.Criterion` | この文書 | 使えない（`requirements_decide` が `inputs_decide.criteria` を読むので、型を受けると循環する）。（番号、条件の版）の組で受ける |
| `table_digest` | `core/requirements_decide.DIGEST_CHARS` | この文書 | 使う |
| `without_tables` | `inputs_decide.section_span` | 同上 | 使う |
| `parse_digests` | `acceptance.parse_criteria`（`<Issue>:<番号>` の読み方） | `domains/loop/acceptance.py` を読んだ | 使えない（値が番号でなく版）。形の確かめだけ同じ書き方にする |
| `_new_run` | `domains/docrebuild/drive.new_check_id` | `grep -rn 'token_hex' src/ndf` | 使えない（桁数が違う）。`secrets.token_hex` を使う |
| `show_release`・`prune` | `acceptance_record.read_map`・`requirements_history.release_docs`・`issue_body.rewrite` | この文書 | 使う |
| `_prune_one` | `GitHub.comments`・`GitHub.trusts`・`adapters/publish.Publisher.comment` | `adapters/github.py`・`adapters/publish.py` を読んだ | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `counted` | 並べ替え・印・番号の違いで記録が付いたまま | 組の表が無ければ 0 件 | 文を直した条件は記録なし |
| `recorded_body` | 指した組の表だけが変わる | 新しい組は表を足す | 版の合わない行を消さない。前の実行の `record` は後の実行の表を変えない |
| `_record` | 本文に条件が無くても要求仕様書の条件の番号で書ける。その Issue の本文に書き、その番号のロックを取る | 変更なしは読み 1 回 | 無い番号・版の違い・要求仕様書なしで書かない |
| `_check` | `--criteria` の和集合。指定の無い Issue が混ざれば全条件 | `--no-criteria` は今のまま | 無い番号で失敗。本文の「進行」が `legacy-refactor` でも `--mode` が違えば止まる |
| `_new_run` | 12 桁の 16 進 | 2 回で違う値 | `record`・`check` は `--run` が無ければ `invalid` |
| `show_release` | 2 つの Issue が別の実行なら、記録は Issue ごとにその実行の行 | すべての実行が `legacy-refactor` の Issue だけが「要求仕様書なし」 | 訂正の後の `--records`、Issue が足されただけの訂正で止まる |
| `same_rows` | 行の集合が同じなら真 | 表示用の番号・行の順・列の幅が違っても真 | 条件の版・区分・手段のどれかが違えば偽 |
| `prune` | 対応の記録のコピーと同じ表は消え、コピーの無い表は退避してから消える。両方がある Issue では、退避の後の 1 回の本文の更新で両方が消える（本文の読み 2 回・更新 1 回） | `--no-release` はすべて退避。コピーと同じ表だけなら本文の読み 1 回・更新 1 回、退避があれば読み 2 回・更新 1 回（呼び出しを差し替えて数える） | `--release` も `--no-release` も無ければ何も変えない。信用しない書き手の同じ識別子では投稿を省かない。退避の間の本文の変更が残る |

## Issue の本文の書き換え（`core/issue_body.py`）

満たす決定: 決定 4、受け入れ条件 10

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `BodyStore` | `core/issue_body.py` | 新設（型） | `Protocol`（`read(number: int) -> str`・`write(number: int, body: str) -> None`） | 本文の読み書きの差し替え口 |
| `GitHubBodies` | `core/issue_body.py` | 新設（型） | `dataclass(hub: GitHub)` | `BodyStore` の GitHub の実装（読みは `issue_body`、書きは REST の PATCH） |
| `Rewritten` | `core/issue_body.py` | 新設（型） | `NamedTuple(body: str, wrote: bool, settled: bool)` | 最後に読んだ本文・1 度でも書いたか・確かめが通ったか |
| `BodyLocks` | `core/issue_body.py` | 新設（型。`domains/loop/acceptance.lock_path` から移す） | `dataclass(cwd: Path)`（`path(issue: int) -> Path`） | Git の共通ディレクトリの下の、番号ごとのロックのパス。共通ディレクトリは最初の 1 回だけ求める |
| `LockError` | `core/issue_body.py` | 新設（型） | `OSError` の下位 | ロックのディレクトリかファイルを用意できない |
| `rewrite` | `core/issue_body.py` | 新設 | `(store: BodyStore, locks: BodyLocks, issue: int, change: Callable[[str], str], *, verify: Optional[Callable[[str], bool]] = None, retries: int = 0) -> Rewritten` | ロックの中で読み、`change` で差し替え、変わったときだけ PATCH し、`verify` があれば読み直して確かめる |

- `rewrite`
  - 事後条件: 本文が変わらなければ読み 1 回で終わる。変われば読み 1 回・PATCH 1 回、`verify` があれば読み直し 1 回。`verify` が偽なら `retries` 回まで読んだ本文からやり直す
  - 副作用: ロックファイル（`filelock`。待ちは `limits.seconds("locks.append")`）。GitHub の読みと PATCH

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `rewrite` | ロックを取れない | 別の書き手が長く持つ | `filelock.Timeout` | 呼び出し元へ返す | 呼び出し元が `store_in_use`（今の確認の記録と同じ） | 打ち直せる |
| `rewrite` | ロックを用意できない | Git の共通ディレクトリに書き込めない | ディレクトリの作成とロックの取得の `OSError` | `LockError` にして呼び出し元へ返す | 進行の記録は対象ごとの誤り、クリーンアップは対象ごとの `failed` の項目。確認の記録は `LockError` を捕まえず、`ndf` コマンドの共通の入口が結果 JSON にする（`status` は `stopped`、`cause.kind` は `unknown`、終了コードは 1） | 書き込めるようにして打ち直せる |
| `rewrite` | 読み・書きの失敗 | GitHub の失敗 | `GitHubError` | 呼び出し元へ返す | 呼び出し元の今の扱い（進行の記録は誤りに載せる、クリーンアップは `failed` の項目） | 打ち直せる |
| `rewrite` | 上限まで確かめが通らない | ロックの外の書き手 | `verify` | 呼び出し元へ返す（`settled=False`） | 呼び出し元が `incomplete` | 打ち直せる |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 確認の記録・進行の記録・クリーンアップの記録・`prune` | 同じ Issue の本文 | 番号ごとのファイルロック。どれも書き換える Issue の番号 | `change` は同じ入力で同じ本文を返す。画面の編集とは排他にならない（設計文書の「Issue の本文の書き換え」） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `BodyStore`・`GitHubBodies` | `progress/records.Records`・`GitHubRecords` | `progress/records.py` を読んだ | 使う（`core` へ移し、`progress/records` はここを読む） |
| `BodyLocks` | `domains/loop/acceptance.lock_path` | `domains/loop/acceptance.py` を読んだ | 使う（移す。ロックのパスは変えない） |
| `rewrite` | `domains/loop/acceptance._reapply` | 同上 | 使う（当て直しの形を一般にして移す） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `rewrite` | 確認の記録と進行の記録が重なっても両方残る（ストアを差し替える） | 変更なしは読み 1 回で PATCH しない | ロックの外で読んだ本文を PATCH しない。上限を超えると `settled=False` |

## モードの判定の材料（`domains/materials/`）

満たす決定: 決定 7・決定 10、受け入れ条件 6・8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `issue_materials` | `domains/materials/collect.py` | 変更 | `(number: int, body: str, files: list[str], designs: list[tuple[str, list[str]]], doc: Optional[Doc]) -> dict[str, Any]` | 種類と公開インタフェースを要求仕様書から読み、無ければ `記載なし`。候補は報告の本文と要求仕様書の両方から拾う |
| `gather` | `domains/materials/collect.py` | 変更 | `(root: Path, numbers: list[int], files: list[str], body_of: Callable[[int], str], docs: Mapping[int, Doc]) -> Gathered` | 番号ごとの要求仕様書を受けて材料を作る |
| `main` | `domains/materials/cli.py` | 変更 | 今のまま | `requirements_docs.lookup` を 1 回呼び、`missing` は要求仕様書なしとして扱う |

- `issue_materials`
  - 事後条件: `doc` があれば `issue_kind(doc.body)`・`public_interface(doc.body)`。無ければ両方 `記載なし`。本文の種類と影響は使わない。候補の `source` に `要求仕様書` が加わる（`materials.result.schema.json` の列挙に足す）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `main` | URL の欠け・検査に通らない | `RequirementsError`（`incomplete` 以外） | `lookup` | 止める | 同じ `cause` で `result.stopped` | 直して打ち直せる |
| `main` | 要求仕様書が無い | 要求の工程の前 | `Lookup.missing` | 既定値で続ける | `ok`。種類と公開インタフェースは `記載なし` | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `issue_materials` | 本文に種類と影響が無く要求仕様書にあれば、その値 | 要求仕様書が無ければ `記載なし` で候補は本文から | 本文に種類と影響があっても使わない |
| `main` | 番号ごとの要求仕様書を引く | 要求仕様書の無い番号が混ざる | URL の欠けで止まる |

## 工程へ渡す値の組み立て（`progress/units_invoke.py`・`progress/issue_values.py` ほか）

満たす決定: 決定 9・決定 10、受け入れ条件 7・8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Unit` | `core/plan/review_units_decide.py` | 変更（型） | 今の欄に `digests: tuple[tuple[int, str], ...]` を足す | 単位が指す Issue ごとの条件一覧の版 |
| `criteria_versions` | `core/plan/review_units_decide.py` | 新設 | `(text: str) -> dict[int, str]` | `受け入れ条件のハッシュ値: #<番号>=<版>` の行を読む（行の見出しは設計書の「実装計画の条件の番号」） |
| `outside_units` | `core/plan/review_units_decide.py` | 新設 | `(text: str) -> tuple[tuple[int, int, str, str], ...]` | `単位の外: #<番号>:<条件の番号>（<区分>、<記録する担当>）` の行を読む |
| `stamped` | `core/plan/review_units_decide.py` | 新設 | `(text: str, digests: Mapping[int, str]) -> str` | 版の行を書き足すか置き換えた実装計画の文を返す |
| `lineup` | `core/plan/review_units_decide.py` | 変更 | `(plans: Sequence[PlanDoc], criteria: Mapping[int, int], issues: Sequence[int], digests: Optional[Mapping[int, str]] = None) -> tuple[Unit, ...]` | `digests` があれば版の行と照らし、どの単位にも単位の外にも無い条件を断る |
| `acceptance_args` | `core/plan/review_units_decide.py` | 変更 | `(unit: Unit, run: str, mode: str) -> list[str]` | `--run`・`--mode`・`--criteria-digest` を足した `check` の引数 |
| `launch_values` | `core/route/__init__.py` | 変更 | 今のまま | `acceptance` の補いに値 `run`・`mode` があれば `--run`・`--mode` を足す |
| `check_acceptance` | `core/route/__init__.py` | 変更 | 今のまま | `--run` の無い並びを断る（`ACCEPTANCE_FLAGS` に `--run`・`--mode`・`--criteria-digest` を足す） |
| `_by_body_from` | `core/route/__init__.py` | 新設 | `(plan: Mapping[str, Any], values: Mapping[str, Value]) -> dict[str, Any]` | `refs` が 1 件以上で `mode` が要求仕様書を持つ場合は `body_from` を持つステップの `run` の先頭に PR の本文を作るコマンドを付け、そうでなければ `body_from` のキーを取り除く。`rendered` が埋める直前に呼ぶ |
| `_fill_from_issue` | `progress/invoke.py` | 変更 | 今のまま | 工程の入力の `mode` と、文脈の実行の印（`requirements_stage.context_run`）を値 `mode`・`run` に入れる |
| `_read_units` | `progress/units_invoke.py` | 変更 | `(g: Git, remote: str, plans: Sequence[PlanDoc], issues: Sequence[int], mode: str, root: Path) -> tuple[Unit, ...]` | `legacy-refactor` は今のまま本文から数え、ほかは要求仕様書から数と版を作る |
| `_unit_json`・`_held_lineup` | `progress/units_invoke.py` | 変更 | 今のまま | `units.json` に版を書き、読むときに今の版と違えば並びを作り直す |
| `_all_recorded` | `progress/units_invoke.py` | 新設 | `(ctx: Context) -> None` | すべての単位のマージの後に、全 Issue の全条件を Issue の本文の 1 回の照会で照らす。`legacy-refactor` は何も読まない |
| `sprint_pr` | `progress/units_invoke.py` | 変更 | 今のまま | PR を開く前に `_all_recorded` を呼ぶ |
| `requirements_refs` | `progress/issue_values.py` | 新設 | `(docs: Sequence[Doc], issues: Sequence[int], repo: str) -> str` | 要求仕様書ごとのリンクの行と、全 Issue の `Refs #<番号>` の行を作る |
| `_pr_body` | `domains/records/requirements_cmd.py` | 新設 | `(args: argparse.Namespace, root: Path) -> dict[str, Any]` | push した head の要求仕様書から `requirements_refs` の文を作り、`--out` のファイルを置き換える |

- `_all_recorded`
  - 事前条件: 工程の入力のモードを `requirements_decide.needs_requirements` で確かめる。偽（`legacy-refactor`）なら、要求仕様書も Issue の本文も読まずに戻る。単位ごとの `check`・`_read_units`・`pr-body` も同じ関数でモードを分ける
  - 事後条件: 記録の無い条件があれば、条件を挙げて `UnitsStopped("incomplete")`。区分 `リリース後` の行は検証の結果が無くても記録ありに数える
  - 副作用: `domains/loop/acceptance.read_bodies` と同じ形の 1 回の GraphQL の照会（`GitHub.nodes`）。子プロセスは起動しない
- `requirements_refs`
  - 事後条件: リンクは `https://github.com/<repo>/blob/<Doc.commit>/<path>`。要求仕様書の行は重なりなし、`Refs #<番号>` は `issues` の全件
- `_pr_body`（`ndf records requirements pr-body --issue=<番号>... --mode=<モード> --branch=<ブランチ> --remote=<名前> --out=<ファイル> [-- <続けて打つコマンド>...]`）
  - 事前条件: head は作業場所の `HEAD` を 1 回だけ解決した SHA。`--remote` の `refs/heads/<ブランチ>`（`git ls-remote`）がその SHA であることを、打つたびに照会する。本文のリンクと `ls-remote` のリポジトリは `--remote`（`Git.remote_repo`）で、`gh pr create` の作り先もこれと同じであること。作り先は、環境変数 `GH_REPO` があればその値、無ければ `gh repo view --json nameWithOwner` の値で、大文字と小文字を区別せずに比べる（`gh repo view` は `GH_REPO` を読まない）。`requirements_docs.find(..., ref=<SHA>)` で読み、作業場所の要求仕様書（`worktree_candidates`）が読んだ内容と同じであること
  - 事後条件: `--issue` が 0 件か `--mode` が `legacy-refactor` なら、何も読まず書かずに `ok`。ほかは `--out` の中身が `requirements_refs` の文だけになる。モードが空なら要求仕様書を求める
  - 副作用: `--out` を `worker_paths.write_file(private=True)` で置き換え、`check_unshared` を通す
  - `--` の後にコマンドがあるとき: 成功したら結果 JSON を出さず、そのコマンドへ `os.execvp` で置き換わる（標準出力の結果と終了コードは続きのコマンドのもの）。失敗したら続きを打たずに、停止の結果 JSON を出す。テストは置き換えの関数を差し替える

**PR の本文は、PR を作るコマンドの直前に head から作り直す。** 独立したステップは足さず、設計と実装のテンプレート（`contracts/templates/design.json`・`impl.json`）の `pr` のステップに、前に置くコマンド `body_from` を足す。

```json
{"use": "pr", "body_from": ["ndf", "records", "requirements", "pr-body", "--issue={{refs}}", "--mode={{mode}}", "--branch={{branch}}", "--remote={{remote}}", "--out={{body_file}}", "--"]}
```

テンプレートを埋めるコード（`core/route`）が、値を見て `body_from` を扱う。埋めた後のプランに `body_from` のキーは残らない。

| `refs` と `mode` | `pr` のステップの `run` |
| --- | --- |
| `refs` が 1 件以上で、`requirements_decide.needs_requirements(mode)` が真 | `body_from` の後ろに共有の `run` をつないだ並び |
| `refs` が空か、`mode` が `legacy-refactor` | 共有の `run` のまま。`pr-body` は起動しない |

- 2 つのテンプレートの `params` に `refs` と `mode` を足し、`params.json` の `mode` の既定は空の文字列にする。`ndf progress` から組むと、`refs` は工程の入力のすべての Issue（今の `invoke._fill_refs`）、`mode` は工程の入力が入る。単位の経路の実装のプランも同じ値になる。`invoke` と `units_invoke` はこのために変えない
- `issue_values` が、プランを組む時点に本文のファイルを書く処理は変えない（このモジュールに足すのは `requirements_refs` である）。プランを組む時点では今のまま Issue の本文を `body_file` に書き、`legacy-refactor` ではそれがそのまま PR の本文になる。ほかのモードは `pr-body` が置き換える。組む時点で要求仕様書を読まないのは、その時点の `HEAD` が PR の head ではなく、worker のコミットの前の内容を指すためである
- `ndf route render`・`run` の単発の利用で `refs` を省くと、渡した `body_file` がそのまま本文になる。`refs` を渡すと `body_file` を置き換えるので、`params.json` の `body_file` の説明に書く
- `pr` のステップから打ち直しても `pr-body` を通るので、リモートの head を照会し直す。前の push の後に直したコミットを push していない場合も、共同作業者がリモートのブランチを進めた場合も、head が違うので PR を作らずに止まる
- PR が既にあれば、今のまま `pr` のステップの `probe` がその番号を使い、`run` を打たない。本文は書き換えず、`pr-body` も起動しない
- push した SHA を実行の保存先に控えて照会を省く案は採らない。控えは前に push した事実だけを示し、その後にリモートが進んだことを検出できない。省けるのは PR 1 本につき `git ls-remote` 1 回で、控えを持つ理由になる実測も無い（Value 8）
- 置き場所を `ndf records requirements` にする理由は 2 つある。要求仕様書を読むコマンドと同じ読み方を使えることと、`domains` から `progress` の `requirements_refs` を呼ぶ向きが層の決まりに合うことである。共有の `push`・`pr` のステップ（`parts/steps.json`）と `pr` のテンプレートは変えないので、コミットから本文を組む経路と `fix`・`close` のテンプレートには影響しない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `lineup` | 版の行が無い・今の版と違う | 実装計画を書いた後に条件を直した | `criteria_versions` と `digests` | 止める | `UnitsUnreadable` → `invalid`（理由に Issue と今の版） | `stamp` を打ち直す |
| `lineup` | どの単位にも単位の外にも無い条件 | 割り当ての漏れ | 条件の集合の差 | 止める | `invalid`。条件を挙げる | 実装計画を直す |
| `_read_units` | 要求仕様書を読めない | `RequirementsError` | `find` | 止める | `UnitsStopped(<cause>)` | 直して打ち直せる |
| `_all_recorded` | 記録の無い条件 | 単位の外の条件・飛ばした単位 | `inputs_decide.counted` | 止める（PR を作らない） | `incomplete`。条件を挙げる | 記録してから打ち直す |
| `_pr_body` | head に要求仕様書が無い・読めない | 要求仕様書をコミットしていない、元の Issue の行が欠ける | `find(ref=head)` の `RequirementsError` | 止める（`--out` を書かず、PR を作らない） | `cause` をそのまま返す（無ければ `incomplete` で番号を `gaps` に載せる）。終了コード 1。プランは `pr` で止まる | コミットして push し、打ち直す |
| `_pr_body` | 作業場所の要求仕様書が head の内容と違う | 未コミットの直し | 作業場所と head の内容の比較 | 同上 | `precondition`。パスを書く。終了コード 1 | コミットして push し、打ち直す |
| `_pr_body` | リモートの head が作業場所の `HEAD` と違う・照会できない | 直した後に push していない、共同作業者がリモートを進めた、リモートに届かない | `git ls-remote` の結果 | 同上 | `precondition`。手元とリモートをそろえて push するよう案内する。終了コード 1 | そろえて打ち直す |
| `_pr_body` | `gh` の作り先が `--remote` のリポジトリと違う・調べられない | GitHub CLI の既定リポジトリを別に設定した | `GH_REPO` か `gh repo view` の値の比較 | 同上 | `precondition`。両方の名前と `gh repo set-default` を案内する。終了コード 1 | 設定をそろえて打ち直す |
| `_pr_body` | `--out` を差し替えられる・リンク | 共有の環境 | `worker_paths` の検査（`EntryUnsafe`） | 同上 | `precondition`。終了コード 1 | 権限を直して打ち直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `criteria_versions`・`outside_units` | `review_units_decide._parse`（markdown-it-py） | `core/plan/review_units_decide.py` を読んだ | 使えない（表の外の行を読む）。行の正規表現で読む |
| `stamped` | `inputs_decide.section_span` | `core/plan/inputs_decide.py` を読んだ | 使えない（版の行は節に属さない）。行の置き換えで書く |
| `_all_recorded` | `domains/loop/acceptance.read_bodies` | `domains/loop/acceptance.py` を読んだ | 使えない（`domains` の層にあり `progress` から呼べない）。同じ `GitHub.nodes` を呼び、表は `inputs_decide.read_tables`・`counted` で読む |
| `requirements_refs` | `pr` のテンプレートの `Refs` の行（`contracts/templates/pr.json`） | `grep -rn Refs contracts/templates` | 使えない（コミットの件名から組む）。同じ行の形にそろえる |
| `_pr_body` | `_show` の `--ref`・`--out`、`write_out` | 「読むコマンド」の節 | 使えない（要求仕様書の本文を書き出し、PR の本文の形を作らず、head の照らしもしない）。読み出しは `requirements_docs.find`、書き出しは `worker_paths.write_file` を使う |
| `pr-body` を `pr` の前に置く形 | `ndf route test -- <コマンド>`（コマンドを後ろに受ける形）・`parts/steps.json` の `pr`・`push` の `probe` | `contracts/templates/parts/steps.json` を読んだ | `ndf route test` と同じく `--` の後に受ける。共有の `push`・`pr` は変えない。head の照らし方は `push` の `probe` と同じにする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `lineup` | 版が合えば今の並び | `digests` が None（`legacy-refactor`）は今のまま | 並べ替えの後の古い版・版の行の無い計画・割り当ての漏れで止まる |
| `acceptance_args` | `--run`・`--mode`・`--criteria-digest` が付く | 補った単位も `--run` を持つ | — |
| `_all_recorded` | 全件に記録があれば通る。区分 `リリース後` の記録だけで通る | 要求仕様書 3 本でも照会 1 回（呼び出しを差し替えて数える）。`legacy-refactor` は単位をすべてマージした後、要求仕様書も確認の行も無いままスプリント PR を開け、照会は 0 回 | 単位の外の条件に記録が無ければ止まる |
| `requirements_refs` | 要求仕様書ごとのリンクと全 Issue の `Refs` | 要求仕様書 2 本でリンク 2 行・`Refs` 2 行 | `Refs` が 1 件欠けると落ちる |
| `_pr_body` | `--out` が head のコミットを指すリンクと `Refs` に置き換わり、続きのコマンドへ置き換わる | `legacy-refactor` と `--issue` 0 件は `--out` を変えない。モードが空なら要求仕様書を求める。`git ls-remote` と作り先の照会は打つたびに各 1 回（呼び出しを差し替えて数える。`GH_REPO` があれば `gh` は 0 回） | head に無い・作業場所と違う・リモートの head と違う・`gh` の作り先が違う場合は、`--out` を変えず、続きを打たずに止まる |
| 設計と実装のテンプレート | `refs` と要求仕様書を持つモードでは `pr` の `run` が `pr-body` で始まる | `refs` が空か `legacy-refactor` では共有の `pr` と同じ並びで、`pr-body` が現れない。単位の経路の実装のプランも同じ | 組んだプランに `body_from` のキーが残ると `model.parse` で落ちる |

## 進行の記録・クリーンアップの記録（`progress/records.py`・`core/run_trailer_decide.py`・`domains/records/cleanup_stage.py`）

満たす決定: 決定 4、受け入れ条件 10

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `GitHubRecords`・`Records` | `progress/records.py` | 変更 | `core/issue_body.GitHubBodies`・`BodyStore` を指す名前にする | 読み書きの型を共通にする |
| `run_lines` | `core/run_trailer_decide.py` | 新設 | `(issues: Sequence[int], tables: Sequence[tuple[int, str]], run: str, mode: str) -> str` | 「通した工程」に足す `対象の Issue`・`確認の表`・`実行`・`モード` の行を作る |
| `pr_section` | `progress/records.py` | 変更 | `(v: View, tables: Sequence[tuple[int, str]]) -> str` | 今の工程の行の前に `run_trailer_decide.run_lines` の行を置く |
| `sync_records` | `progress/records.py` | 変更 | 今のまま | 書き先ごとに `issue_body.rewrite` で書く。PR の書き先では `requirements_docs.lookup` で `tables` を作る |
| `record_issue` | `domains/records/cleanup_stage.py` | 変更 | `(store: BodyStore, locks: BodyLocks, issue: int, stamp: str) -> dict[str, Any]` | `issue_body.rewrite` で工程「クリーンアップ」の記録を付ける |
| `record_cleanup_stage` | `domains/records/cleanup_stage.py` | 変更 | `(hub: GitHub, prs: Iterable[int], cwd: Path) -> list[dict[str, Any]]` | `record_issue` へストアと、実行で 1 つの `BodyLocks` を渡す |

- `sync_records`
  - 事後条件: 本文が変わらない書き先は読み 1 回で終わる（今と同じ回数）
  - 副作用: 手元の要求仕様書の読み出し（`lookup`）が PR の書き先 1 件につき 1 回。GitHub の呼び出しは増えない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `sync_records` | 要求仕様書を引けない（PR の書き先） | `RequirementsError` | `lookup` | 呼び出し元へ返す（誤りに載せる） | 今の「進捗記録を書けない」の文に理由 | 打ち直せる |
| `record_issue` | ロックを取れない | 並行する書き込み | `filelock.Timeout` | 呼び出し元へ返す | `failed` の項目 | 打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `run_lines` | `pr_section` の行の組み立て | `progress/records.py` を読んだ | 使う（同じ行の形にする）。行の語は `run_trailer_decide.TRAILER_WORDS` を読み、読む側の `parse_trailer` と同じ語にする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `run_lines`・`parse_trailer` | 要求仕様書 2 本で `確認の表` の行が 2 つ。書いた行を読み戻すと同じ値 | Issue 1 つ | 行の無い本文は None |
| `sync_records`・`record_issue` | 今のテストが通る | 変更なしで PATCH しない | 確認の記録と重なっても両方残る |

## リリースの対応の記録（`domains/release/`・`domains/records/`）

満たす決定: 決定 2・決定 4、受け入れ条件 7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `RunEntry` | `domains/release/acceptance_record_decide.py` | 新設（型） | `NamedTuple(pr: int, head: str, base: str, merged_at: str, issues: tuple[int, ...], run: str, mode: str, tables: tuple[dict[str, Any], ...])` | `runs` の 1 件 |
| `AcceptanceMap` | 同上 | 新設（型） | `NamedTuple(commit: str, release_pr: Optional[int], release_head: Optional[str], runs: tuple[RunEntry, ...], targets: dict[int, str], version: str, unit: Optional[str])` | 対応の記録 |
| `Trailer` | `core/run_trailer_decide.py` | 新設（型） | `NamedTuple(issues: tuple[int, ...], tables: tuple[tuple[int, str], ...], run: str, mode: str)` | 「通した工程」の行 |
| `parse_trailer` | 同上 | 新設 | `(body: str) -> Optional[Trailer]` | PR の本文の「通した工程」から実行の行を読む |
| `canonical` | `domains/release/acceptance_record_decide.py` | 新設 | `(value: Any) -> bytes` | キーを名前順、空白なし、UTF-8 の JSON。`tables` はパス、`rows` は条件の版の順に並べる |
| `target_digest` | 同上 | 新設 | `(*parts: Any) -> str` | `canonical` をつないだものの SHA-256 の先頭 12 桁 |
| `first_targets` | 同上 | 新設 | `(m: AcceptanceMap) -> dict[int, str]` | 最初の記録の Issue ごとの版（`commit`・番号・選ぶ実行の値。入力は設計文書の「確認対象の版」） |
| `corrected_targets` | 同上 | 新設 | `(prev: Mapping[int, str], before: Mapping[int, Any], after: Mapping[int, Any]) -> dict[int, str]` | 訂正の前後の読み出し結果を比べ、同じなら引き継ぎ、違えば前の版とつないで新しい版にする |
| `chosen_run` | 同上 | 新設 | `(m: AcceptanceMap, issue: int) -> Optional[RunEntry]` | その Issue を含み、マージが最も新しい実行（`merged_at` が空なら最も新しい） |
| `valid_map` | 同上 | 新設 | `(comments: Sequence[tuple[Authored, bool]], version: str, unit: Optional[str]) -> Optional[AcceptanceMap]` | 信用する書き手の記録のうち、訂正が無ければ最初、あれば最も新しい訂正を選ぶ。編集されたものがあれば例外 |
| `map_of` | 同上 | 新設 | `(raw: Mapping[str, Any], version: str, unit: Optional[str]) -> Optional[AcceptanceMap]` | JSON を型にし、形が違えば None |
| `build_map` | `domains/release/acceptance_record.py` | 新設 | `(hub: GitHub, git: Git, rec: Record, release_pr: Optional[int], release_head: Optional[str], commit: str) -> AcceptanceMap` | 含めた PR と `確認の表` の Issue の本文をまとめて 1 回ずつ読み、対応の記録を作る |
| `read_map` | 同上 | 新設 | `(hub: GitHub, pr: int, version: str, unit: Optional[str]) -> AcceptanceMap` | 記録の PR のコメントを 1 回読み、有効な対応の記録を返す |
| `record_acceptance` | 同上 | 新設 | `(args: argparse.Namespace) -> dict[str, Any]` | 手で置いたリリース記録に対応の記録を足すか、`--reason` で訂正する |
| `add_record_acceptance` | 同上 | 新設 | `(sub: Any) -> None` | `release-steps record-acceptance` の引数を登録する |
| `Record` | `domains/release/record_decide.py` | 変更（型） | 今の欄に `acceptance: Optional[dict[str, Any]] = None` を足す | リリース記録の JSON に `acceptance` を持つ |
| `render_record`・`parse_record_json` | 同上 | 変更 | 今のまま | `acceptance` を書き、読む |
| `to_test`・`_pair_rows` | 同上 | 変更 | `to_test(released, issues, verifications, targets: Optional[Mapping[int, str]] = None)`・`_pair_rows(verifications, environment, issue, target: Optional[str] = None)` | `targets` があれば版が今と同じ行だけを数える |
| `write` | `domains/release/record.py` | 変更 | 今のまま | ほかの PR より先に記録の PR（`included` の最も小さい番号）へ書き、そこに有効な `acceptance` があれば作り直さない |
| `write_verification` | 同上 | 変更 | `(..., records: Optional[Mapping[str, Any]] = None)` | 記録の行の `target` に `acceptance_targets` の版を書く |
| `_require_retest_reasons` | 同上 | 変更 | 今のまま | 版が今と同じ行だけから再テストの理由を求める |
| `write_unversioned`・`_made` | `domains/release/record_unversioned.py` | 変更 | 今のまま | 最初の届け先の記録の PR に `acceptance` を入れ、2 つ目以降と `--correct-targets` では入れない |
| `read_release`・`_records_outputs` | `domains/release/record_read.py` | 変更 | 今のまま | 対応の記録があれば `outputs.issues`・`acceptance_targets` を返し、`bodies` は `null`、`to_test` は常に返す。`to_test` は `--issues` を渡しても使わず、`outputs.issues` と同じ記録の一覧から作る |
| `cmd_records`・`cmd_verification_record`・`_parser`・`_records_selection` | `domains/release/cli.py` | 変更 | 今のまま | `--records` の受け渡しと `record-acceptance` の登録 |
| `current_rows` | `domains/records/close_decide.py` | 新設 | `(issue: int, rows: Sequence[Mapping[str, Any]], target: Optional[str]) -> tuple[list[Mapping[str, Any]], bool]` | 版が今と同じ行と、版の違う行か版の無い行があるかを返す |
| `records_verdict`・`_targets_verdict`・`_last_check` | 同上 | 変更 | 今のまま | `view` の `acceptance_targets` があれば、設計文書の `close-check` の 2 つの表で判定する |
| `read_release`・`_records_outputs` の `released_at` | `domains/release/record_read.py` | 変更 | 今のまま | 選んだ値と単位の最後のリリース記録の投稿時刻を `outputs.released_at` に足す（`records_outputs` のスキーマにも足す） |
| `_records_view` | `domains/records/cli.py` | 変更 | 今のまま | `records close-release` の `not_applicable` の結果も、`outputs` が `records_outputs` に合えば受ける |
| `_skipped_deploy` | `domains/records/cli.py` | 新設 | `(root: Path, machine_id: str, issue: int, rows: Sequence[Mapping[str, Any]]) -> Optional[str]` | `machine_id` のステートマシンでデプロイの工程が飛ばされ、Issue がその入力にあり、記録の `state_machine` が `machine_id` と同じかを確かめ、違えば止める理由を返す |
| `_judged`・`_add_close_check` | 同上 | 変更 | 今のまま | `--verification` に `--skipped-deploy` を必須にする |
| `ClosedEntry` | `domains/records/close_decide.py` | 新設（型） | `NamedTuple(issue: int, target: str, closed_at: str)` | このコマンドが閉じた 1 件 |
| `close_verdict` | 同上 | 新設 | `(issue: int, view: Mapping[str, Any], conditions: Mapping[str, Condition], stage: str, retro_after: bool) -> Verdict` | 設計文書の「閉じる条件の判定」。`records_verdict` の合否に、`stage` の最終工程の記録を足す。閉じる前と照合し直すときの両方が呼ぶ |
| `after_close` | 同上 | 新設 | `(entry: ClosedEntry, targeted: bool, closable: bool, state: str, closed_at: str) -> str` | `keep`・`reopen`・`report` を返す。`closed_at` が違うか開いていれば `report`、対象から外れたか閉じてよくなければ `reopen`、ほかは `keep`。`closable` は読み直した版での `close_verdict` が `CLOSE` かで、`entry.target` との違いだけでは開き直さない |
| `state_path` | `domains/records/close_release.py` | 新設 | `(main_root: Path, record_pr: int, version: str, unit: Optional[str]) -> Path` | `.ndf/closing/pr<記録の PR>-<値と単位の SHA-256 の先頭 12 桁>.json` |
| `read_state`・`write_state` | 同上 | 新設 | `(path: Path) -> list[ClosedEntry]`・`(path: Path, entries: Sequence[ClosedEntry]) -> None` | 状態ファイルを読み、置き換えて書く |
| `close_release` | 同上 | 新設 | `(args: argparse.Namespace, root: Path) -> dict[str, Any]` | 設計文書の「閉じた後の照合し直し」の順 1〜7 |
| `add_close_release` | 同上 | 新設 | `(sub: Any) -> None` | `--pr`・`--version`・`--unit`・`--release`・`--require` と、`--stage`（`デプロイ`・`リリース後テスト`・`振り返り` のどれか。必須）を登録する |

- `build_map`
  - 事前条件: `included` の PR はすべてマージ済み。`release_pr` と同じ PR だけは `strict` の squash の未マージを許す
  - 事後条件: `runs` は単位の `included` の PR だけから作る。「通した工程」の行が無い PR は `Refs` と closing keywords の Issue を `issues` にし、`run`・`mode` を空、`tables` を空にする
  - 副作用: `GitHub.pulls`・`GitHub.nodes`（PR と Issue の本文、各 1 回）と、未照会の書き手ごとの `GitHub.permission`
- `record_acceptance`
  - 事後条件: 有効な `acceptance` があれば何も書かない。無ければ元の記録を指すコメントを 1 回追記する。`--reason` なら前後の `release_docs` の読み出しを比べた `targets` を持つ訂正を追記し、元を残す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `build_map` | マージしていない PR・配布コミットを確かめられない・単位を選べない | 記録の前提が欠ける | `GitHub.pulls`・`record.landed_commit`・単位の数 | 止める（何も書かない） | `precondition` | 前提を満たして打ち直せる |
| `read_map` | 記録が無い・編集された・形が違う | 旧い記録・手での編集 | `valid_map`・`map_of` | 止める | `precondition` | `record-acceptance` を打つ |
| `write` | 途中の PR で失敗 | GitHub の失敗 | `GitHubError` | 呼び出し元へ返す | 今のまま | 打ち直すと記録の PR の `acceptance` は 1 回目のまま |
| `write_verification` | 対応の記録がある値で `--records` が無い | 手順の漏れ | `read_map` の結果 | 止める（何も書かない） | `precondition` | `records` を打って渡す |
| `_skipped_deploy` | デプロイを通った実行・入力に無い Issue・別の実行の記録 | 誤った経路 | ステートマシンの行と記録の `state_machine` | 止める | `precondition` | 正しい ID で打ち直す |
| `close_release` | 対応の記録が無い | 旧い記録 | `read_release` の結果に `acceptance_targets` が無い | 止める（何も書かない） | `not_applicable`。`outputs` に読み出し結果を載せる | その出力を保存し、今の手順（`close-check` と `gh issue close`）で閉じる |
| `close_release` | close は成功したが状態を書く前に中断 | プロセスの停止 | 打ち直しで、閉じているのに状態ファイルに無い | 既定値で続ける（開き直さない） | `already_closed`。閉じてよくなければ理由を添える | 人が決める |
| `close_release` | 読み直し・開き直し・表の整理の失敗 | GitHub の失敗 | `GitHubError` | 止める（読み直しと開き直しの失敗では状態ファイルを残す。整理の失敗では閉じた Issue を開き直さない） | `incomplete` | 打ち直すと続きから進む |
| `close_release` | ロックを取れない | 二重の起動 | `filelock.Timeout`（状態ファイルごと） | 止める | `store_in_use` | 打ち直せる |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `records_verdict` | 数える行がある | バージョン番号を持つリポジトリは最後の 1 件、持たないリポジトリは `pair_verdict` でまとめる |
| `records_verdict` | 数える行が無く、版の違う行か版の無い行がある | 閉じない（「再検証待ち」） |
| `records_verdict` | 数える行が無く、`--require` が有効で、設定でリリース後テストの条件を外していない | 閉じない |
| `records_verdict` | 次のすべてに当たる。数える行が無い。訂正でその Issue の確認対象の版が変わったか、訂正でその Issue が足された。同じリリースと単位にテストの記録が 1 件以上ある | 閉じない（設定でリリース後テストの条件を外していれば当てない） |
| `records_verdict` | ほか | 今の「その Issue の行が無い」扱い |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `ACCEPTANCE_KEY` | 定数 | `domains/release/acceptance_record_decide.py` | `"acceptance"`（リリース記録の JSON のキー。スキーマの正は `release-verification.schema.json`） |
| `TRAILER_WORDS` | 定数 | `core/run_trailer_decide.py` | `("対象の Issue", "確認の表", "実行", "モード")`（`run_lines` と `parse_trailer` がここを読む） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `build_map` | `record.released`・`landed_commit`・`included_pulls`・`GitHub.pulls`・`GitHub.nodes`・`GitHub.trusts` | `domains/release/record.py`・`adapters/github.py` を読んだ | 使う |
| `build_map`（行の無い PR の Issue） | `adapters/github_pulls.closing_keyword_issues` | `grep -rn closing_keyword_issues` | 使う |
| `valid_map` | `record_read.candidates`（信用する書き手と訂正の選び方） | `domains/release/record_read.py` を読んだ | 使えない（バージョンと届け先の一覧の選び方で、最初の投稿を選ばない）。`Authored.edited` と `GitHub.trusts` は使う |
| `canonical`・`target_digest` | `record_decide._json_block` | `domains/release/record_decide.py` を読んだ | 使えない（表示用で、キーの順と空白を決めない） |
| `corrected_targets` | `requirements_history.release_docs` | この文書 | 使う（前後の読み出し） |
| `chosen_run` | 無し | `grep -rn merged_at src/ndf/domains/release` | 新設 |
| `first_targets`・`map_of` | `record_decide.parse_record_json`（JSON から型へ） | `domains/release/record_decide.py` を読んだ | 使えない（リリース記録の欄だけを読む）。同じ形の確かめ方（`_is_int`・`_numbers`）は使う |
| `read_map` | `record._trusted_bodies`・`GitHub.comments` | `domains/release/record.py` を読んだ | 使えない（本文だけを返し、`edited` と投稿の順を落とす）。`GitHub.comments` を直に使う |
| `record_acceptance`・`add_record_acceptance` | `cli.cmd_record` の引数の形 | `domains/release/cli.py` を読んだ | 使う（`--pr`・`--version`・`--unit` を同じ名前にする） |
| `current_rows` | `close_decide._rows_of` | `domains/records/close_decide.py` を読んだ | 使う（Issue で絞った後に版で絞る） |
| `_skipped_deploy` | `progress/command.read_current`・`store` | `progress/command.py` を読んだ | 使う |
| `close_release` | `domains/records/cli._close_check`・`record_read.read_release`・`acceptance_release.prune`・`flow.close_rules`・`close_decide.conditions_of`・`GitHub.nodes`・`GitHub.rest`・`Publisher.comment` | `domains/records/cli.py`・`adapters/github.py`・`adapters/publish.py` を読んだ | 使う。判定は `close_verdict` を呼び、`_close_check` は呼ばない（保存したファイルを読む形のため）。整理は `prune` と同じ関数（`_prune_one`）を、順 4 で読んだ記録のコピーで呼ぶ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `build_map` | 要求仕様書 2 本で `tables` に両方 | 行の無い PR は `run` が空 | マージしていない PR で止まる |
| `write` | 打ち直しで `acceptance` が変わらず増えない | 2 つ目の届け先・`--correct-targets` で作り直さない | — |
| `corrected_targets` | 要求仕様書か確認の表が変われば版が変わる | 別の PR の `base`・`merged_at` だけの訂正は版を引き継ぐ | A→B→A で前の版に戻らない |
| `read_release` | `Refs` だけの PR の Issue が `outputs.issues`・`to_test` に入る | 0 件の一覧も空の配列で返す。訂正で足された Issue は、古い一覧を `--issues` に渡しても `outputs.issues` と `to_test` の両方に入る | 対応の記録が無い値は `outputs.issues` のキーを持たない。PR の本文と権限を読まない |
| `records_verdict` | 確認対象の版が同じ合格で閉じる | バージョン番号を持たないリポジトリで合格の後の保留でも合格 | 訂正で足した Issue、版の無い行、`--require` で行が無い Issue は閉じない |
| `_skipped_deploy` | デプロイを飛ばした実行の記録を受ける | — | ID なし・デプロイを通った実行・前の実行の記録で止まる |
| `close_verdict` | 本番の記録・テストの合格・最終工程の記録がそろえば `CLOSE` | 設定で外した条件は求めない。`デプロイ` はテストの記録が無くても閉じる | リリース記録が無い、「振り返り:」の行が無いか古い、不合格がある場合は閉じない |
| `after_close` | 版が同じで閉じてよいなら `keep`。版が変わっても新しい版で閉じてよければ `keep` | 対象から外れた Issue は `reopen` | `closed_at` が違うか開いていれば `report` |
| `close_release` | 閉じて照合し、表を整理して、状態ファイルが消える | 読み直しの失敗の後の打ち直しで開き直る。整理の前に中断した後の打ち直しで、閉じている Issue の表が整理される。記録の読み出し 2 回・状態の照会 2 回（呼び出しを差し替えて数える） | 状態ファイルに無い閉じた Issue は開き直さない。対応の記録が無ければ何も書かず、記録の読み出しは 1 回 |

## 実行の印と要求の工程の出力（`progress/command.py`・`progress/requirements_stage.py`）

満たす決定: 決定 2・決定 3・決定 4、受け入れ条件 1・7、不変条件 I3

ここでの移送は、メインディレクトリの要求仕様書を worktree へ移すことである。順 1〜6 は設計文書の「要求仕様書の移送」にある。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `run_mark` | `progress/requirements_stage.py` | 新設 | `(machine_id: str) -> str` | ステートマシンの ID の SHA-256 の先頭 12 桁 |
| `context_run` | 同上 | 新設 | `(context: Mapping[str, Any], machine_id: str) -> str` | 文脈の `run` を返し、無い旧いステートマシンは ID から導く |
| `recorded_docs` | 同上 | 新設 | `(root: Path, issues: Sequence[int], paths: Sequence[str]) -> list[dict[str, str]]` | 要求の工程の出力のパスを検査を通して読み、パスと SHA-256 の組にする |
| `creation_finish` | 同上 | 新設（`command._requirements` を移す） | `(snap: stages.Snapshot, path: Optional[str], root: Path, issues: Sequence[int]) -> tuple[list[tuple[str, str]], dict[str, Any]]` | `--requirements` の出力を確かめ、終了のマーカーの一覧と文脈へ足す `requirements_docs` を返す |
| `finish_requirements` | 同上 | 新設 | `(st: store.Store, machine_id: str, output: Mapping[str, Any], root: Path, reason: Optional[str]) -> list[int]` | 要求の工程への `finish` で、完了済みなら出力の記録だけを足し、未完了なら今のとおり終了も書く |
| `MoveStep` | 同上 | 新設（型） | `Enum`（`stashed`・`written`・`done`） | 移送の進捗の事象 `requirements_move` の値 |
| `resume_step` | 同上 | 新設 | `(last: Optional[MoveStep], stashed: bool) -> int` | 最後の進捗と退避ファイルの有無から、再開する順を返す。ファイルは変えない |
| `move_one` | 同上 | 新設 | `(st: store.Store, machine_id: str, main_dir: Path, worktree: Path, entry: Mapping[str, str]) -> dict[str, Any]` | 1 つのパスを設計文書の順 1〜6 で移す |
| `move_requirements` | 同上 | 新設 | `(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]` | `ndf progress move-requirements` のエントリポイント |
| `add_parser` | 同上 | 新設 | `(sub: Any) -> None` | `move-requirements` の引数を登録する |
| `_prepare_new` | `progress/command.py` | 変更 | 今のまま | 文脈に `run`（`--carry` ならコピー元の値、無ければ導いた値）と `requirements_docs` を入れる |
| `_cmd_finish` | `progress/command.py` | 変更 | 今のまま | 工程が要求の工程なら `finish_requirements` へ渡す |
| `parser` | `progress/command.py` | 変更 | 今のまま | `requirements_stage.add_parser` を呼ぶ |
| `_snapshot_v2` | `contracts/internal.py` | 新設 | `(row: Row) -> Row` | 保存した定義の要求の工程の `outputs` に `requirements_docs`、作業場所の用意の任意の入力に同じキーを足す |

- `finish_requirements`
  - 事後条件（要求の工程が未完了）: 今の `finish` と同じく終了のマーカー（`manual_finished`）を書き、出力を文脈へ書く。工程は完了になる
  - 事後条件（要求の工程が完了済み）: 状態は変えない。`outputs_recorded` の事象が 1 件増える
  - どちらの場合も、対象の Issue のうち要求仕様書のパスが出力に無いものがあれば何も書かない
- `move_one`
  - 事前条件: 実行とパスの組ごとのファイルロック（Git の共通ディレクトリの下）を、進捗を読む前に取る
  - 退避の完了: `os.link` と `unlink` の間で中断すると、元の名前と退避先が同じ inode を指して両方残る。このときは、元の名前を固定の名前 `<退避ファイル>.unlinking`（退避先と同じディレクトリ）へ `os.rename` で移し、移した先と退避ファイルの inode が同じことを確かめてから消す。違えば別のファイルに差し替わっているので、`os.link`（既存を上書きしない）で元の名前へ戻してから `.unlinking` を消し、`precondition` で止まる
  - `resume_step` を呼ぶ前の処理: `move_one` は、元の名前が退避ファイルと同じ inode を指すか（`linked`）を調べ、真なら上の「退避の完了」を済ませる。`resume_step` は、この処理が成功した後の状態（元の名前が退避ファイルと同じ inode を指さない状態）でだけ呼ぶ。止まった場合は呼ばない
  - `.unlinking` の残り: `move_one` は、`resume_step` を呼ぶ前に毎回この名前を調べる。あれば前の回が移した直後に中断しているので、上と同じ確かめをする。退避ファイルと同じ inode なら消す。違えば元の名前へ戻して `.unlinking` を消し、`precondition` で止まる。元の名前が埋まっていて戻せなければ、`.unlinking` を残してその場所を知らせる。名前は実行の ID とファイル名から決まるので、打ち直しで必ず見つかる
  - 事後条件: 照合したバイト列そのものを作業場所へ書く。元の名前の既存ファイルを上書きしない
  - 副作用: 退避先 `issues/.ndf-move-<ID の先頭 12 桁>-<ファイル名>`（所有者だけのディレクトリ）への `os.link` と `unlink`（既にあれば失敗する方法）。事象 `requirements_move` の追記
  - 順 6（元が追跡ファイルのとき）: 復元元のコミットを `git.commit_or_none("HEAD")` で 1 回だけ解決し、`Git.blobs` で `<そのコミット>:<パス>` のバイト列を読み、`worker_paths.create_file` で作る。`git checkout -- <パス>` は使わない。インデックスから復元し、そこにあるファイルを上書きするためである。名前が埋まっていて内容が復元するバイト列と同じなら、戻し終えたものとして完了にする（作った直後の中断からの再開）。違えば何も変えずに `precondition` で止まる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `recorded_docs` | 対象の Issue の要求仕様書のパスが無い・読めない | 出力の漏れ | パスの番号と `issues` の比較・検査 | 止める（完了にしない） | `invalid`（工程の出力の規約の誤りと同じ） | 直して打ち直せる |
| `move_one` | SHA-256 が記録と違う | 工程の完了の後に書き直された | 順 2 | 止める（元の名前へ戻す） | `precondition`。退避先に残したならその場所を書く | 内容を読み、`finish` で記録し直す |
| `move_one` | 作業場所の同じパスに未コミットの別の内容 | 手での編集 | 順 4 | 止める（戻す） | `precondition` | 片付けて打ち直す |
| `move_one` | 元の名前に別のファイルができた | 並行する試行 | 順 3・5・6 の戻し | 止める（上書きしない） | `precondition`。場所を書く | 人が見て打ち直す |
| `move_requirements` | ロックを取れない | 二重の起動 | `filelock.Timeout` | 止める | `store_in_use` | 打ち直せる |
| `_snapshot_v2` | 保存した定義に要求の工程が無い | モードが違う | 工程の名前の照合 | 既定値で続ける（そのまま返す） | — | — |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `move_one`（`resume_step` を呼ぶ前） | 進捗なしか「退避した」か「書いた」・`linked` が真 | 元の名前を安全に外して退避を済ませる（「退避の完了」）。成功したら、退避ありの状態で `resume_step` を呼ぶ |
| `resume_step`（前提: 元の名前が退避ファイルと同じ inode を指さない） | 進捗なし・退避なし | 順 1 |
| `resume_step` | 進捗なしか「退避した」・退避あり | 順 2 |
| `resume_step` | 「退避した」・退避なし | 順 1 |
| `resume_step` | 「書いた」・退避あり | 順 5 |
| `resume_step` | 「書いた」・退避なし | 順 6 |
| `resume_step` | 「完了」 | 何もしない |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ移送の二重の起動 | 退避ファイル・メインディレクトリのパス | 実行とパスの組ごとのファイルロック | `resume_step` の表で再開する |
| 移送と同じ Issue の別の試行 | メインディレクトリの同じパス | 退避で名前を外し、照合したバイト列だけを書く | 照合の後の書き込みは移送先に混ざらない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `run_mark` | `core/requirements_decide.DIGEST_CHARS`・`hashlib` | この文書 | 使う |
| `context_run` | `command.machine_context` | `progress/command.py` を読んだ | 使う（文脈を読んでから `run` を引く） |
| `resume_step` | 無し | `grep -rn resume src/ndf/progress` | 新設（`units_invoke.resume_of` は単位の回の再開で、移送の進捗を読まない） |
| `move_requirements`・`add_parser` | `command.with_store`・`add_cwd`・`add_stage_target` | `progress/command.py` を読んだ | 使う（ストアの開き方と引数の形を同じにする） |
| `recorded_docs` | `requirements_docs.worktree_candidates` の検査 | この文書 | 使う |
| `creation_finish`・`finish_requirements` | `command._requirements`・`_cmd_finish`・`stages.outputs_draft`・`_append` | `progress/command.py` を読んだ | 使う（移して要求の工程の分岐を足す） |
| `move_one` | `contracts/worker_paths.read_bytes`・`write_file`・`check_owned` | `contracts/worker_paths.py` を読んだ | 使う。退避は `os.link`（既にあれば `FileExistsError`）で、`os.rename` は既存を上書きするので使わない。順 6 の復元は新設の `create_file` と `Git.blobs` を使う（`write_file` は既存を置き換える） |
| `move_one` | `worktree` の手順 3（メインディレクトリの変更を移す） | `plugins/ndf/skills/worktree/SKILL.md` を読んだ | 使えない（照合が無い） |
| `_snapshot_v2` | `_snapshot_v1`・`stage_value_key` | `contracts/internal.py` を読んだ | 使う（同じ形で足す） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `context_run` | 別のステートマシンで値が変わる | `--carry` でコピー元と同じ。旧いステートマシンは再開しても `--carry` しても ID から導いた値 | — |
| `finish_requirements` | 未完了の工程に打つと完了になり出力が残る。完了した工程に打つと出力だけが残り状態は変わらない | 更新より前の定義を保存した実行でも残る（`_snapshot_v2`） | パスの欠けた出力を断る |
| `move_one` | 照合したバイト列を書く | 退避のリンクを作った直後・元の名前を `.unlinking` へ移した直後・退避の直後・書いた直後・順 6 でファイルを作った直後の中断から終わる。リンクの直後の中断では、元の名前を外してから順 6 でコミット済みの内容へ戻る | 照合の後の書き直しで移さない。`.unlinking` が別のファイルなら元の名前へ戻して止まる。二重の起動で退避ファイルを上書きしない。順 6 の直前に元の名前へ書かれた内容を上書きしない |

## Git アダプターと保存先の検査（`adapters/git.py`・`contracts/worker_paths.py`）

満たす決定: 決定 2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Git.tree_entries` | `adapters/git.py` | 新設 | `(self, commit: str, *paths: str) -> list[tuple[str, str, str, str]]` | `git ls-tree -z` 1 回で、`paths` に当たるエントリの（モード・種類・id・パス）を返す。下へは降りず、ディレクトリはエントリとして返す |
| `Git.pinned` | 同上 | 新設 | `(self) -> Git` | 置換参照を読まず（`GIT_NO_REPLACE_OBJECTS`）、欠けたオブジェクトを取得しない（`NO_LAZY_FETCH`）`Git` を返す。`--ref` のツリーと本文はこの中で読む |
| `Git.isolated` | 同上 | 新設 | `(self, objects: Path, id_length: int) -> ContextManager[Git]` | 利用者の設定と置換参照を読まず、取得先を持たない一時の git ディレクトリで動く `Git` を返す。`name_status_log` と本文の `objects` はこの中で呼ぶ |
| `Git.name_status_log` | 同上 | 新設 | `(self, include: Sequence[str], exclude: Sequence[str]) -> list[tuple[str, tuple[str, ...], list[tuple[str, str, str, str]]]]` | `git log` で、範囲のすべてのコミットの（コミット・親・（状態・パス・変更前の blob とモード）の並び）を返す。引数と形式は下の箇条書き |
| `Git.history_start` | 同上 | 新設 | `(self) -> tuple[bool, Path, str]` | `git rev-parse` 1 回で（浅いか・オブジェクトの保存先・HEAD の SHA）を返す |
| `Git.objects` | 同上 | 新設 | `(self, *names: str) -> list[Optional[tuple[str, Any]]]` | `git cat-file --batch` 1 回で（種類・中身）を返す。ツリーは名前ごとの（モード・id）の表。`blobs` はこれを呼ぶ |
| `Git.object_reader` | 同上 | 新設 | `(self) -> ContextManager[Callable[..., list[Optional[tuple[str, Any]]]]]` | `Git.objects` と同じ形で読む関数を返す。何回呼んでも 1 つの `git cat-file --batch` へ追加で頼み、起動は 1 回だけ。1 回も頼まなければ起動しない。前に読んだ結果を見てから次に読むものを決めるときに使う。1 回の呼び出しの名前はまとめて送り、長い入力は別のスレッドで書きながら応答を読む（理由とパイプの詰まりの防ぎ方は、上の「名前の送り方」）。例外で抜けるときは git を終わらせてから例外を通す |
| `Git.missing_objects` | 同上 | 新設 | `(self, specs: Sequence[str]) -> frozenset[str]` | `git cat-file --batch-check` 1 回で、`missing` と返る指定の集合を返す |
| `Git.fetch_commits` | 同上 | 新設 | `(self, remote: str, shas: Sequence[str]) -> Completed` | SHA を指定した 1 回の `git fetch` |
| `Git.main_and_remote` | 同上 | 新設 | `(self) -> tuple[Path, str]` | 1 回の `git worktree list` から、メインディレクトリ（一覧の先頭）とその設定のリモート名を返す。一覧が空なら `GitError`。`Git.remote` もこれを呼び、メインディレクトリの求め方を 1 か所にまとめる |
| `read_bytes` | `contracts/worker_paths.py` | 新設 | `(wd: WorkDir, name: str, *, owned: bool = False, trusted: bool = False) -> Optional[bytes]` | `read_file` と同じ検査でバイト列を返す（`read_file` はこれを呼んで復号する）。`trusted` が真なら、種類と持ち主を開く前に確かめ、開いた記述子で種類・持ち主・書き込み権限・ACL を確かめる。呼び出し側は先に `check_unshared(wd)` を呼ぶ |
| `has_acl` | 同上 | 新設 | `(fd: int) -> bool` | 開いた記述子に拡張 ACL の項目があるか（Linux は `_has_acl`、macOS は `_has_acl_darwin`）。確かめられなければ真 |
| `create_file` | 同上 | 新設 | `(wd: WorkDir, name: str, data: bytes) -> bool` | 一時ディレクトリに書いてから `os.link` で公開する。名前が埋まっていれば何も変えずに偽を返す |
| `replace_unchanged` | `contracts/worker_paths_swap.py` | 新設 | `(wd: WorkDir, name: str, expected: bytes, text: str, *, guard: Optional[SwapGuard] = None) -> None` | `name` を開いた記述子を持ったまま、中身が `expected` と同じかを確かめ、`text` の新しい inode を復旧用のディレクトリ（`recovery_dirname`）に作って `exchange` で `name` と入れ替える（名前は空かない）。作ったディレクトリは直後に `guard` の受け持ちの一覧へ載せる。ディレクトリには、先頭行と名前を書いた記録 `record` を最初に作り、新しい inode を作った直後にその（デバイス, inode）の行を足す。呼び手は `swap_lock` を持ち、先に `interrupted_swap` で残りを片付けてから、`swap_lock` の `guard` を渡して呼ぶ。外れた側が開いた inode と同じで、中身・所有者・グループ・モード・更新時刻が読んだときのままで、拡張 ACL が無く、名前がまだ新しい inode を指せば終わる。外れた側が変わっていて、名前がまだ新しい inode を指すときは、入れ替えを戻して `ContentChanged` を上げる。名前が新しい inode を指さない（外れた側が読んだときのままの場合を含む）か戻せなければ、外れた側を復旧用のディレクトリに残し、回収先を持つ `RetiredKept` を上げる。後始末は `data`・記録・ディレクトリの順に消す。アクセス権は開いた記述子の `stat` からコピーし、置き換えを拒む条件は `write_file` と同じ |
| `interrupted_swap` | `contracts/worker_paths_swap.py` | 新設 | `(wd: WorkDir, name: str, *, guard: Optional[SwapGuard] = None) -> Optional[InterruptedSwap]` | `name` の復旧用のディレクトリだけを調べる（`wd` の直下は列挙しない）。記録があり、入れ替えの前か後始末の途中で止まった残りは、消して None を返す。外れた側が残っていれば `swapped` で、ディレクトリの名前・`data` のパス・中身を返す。NDF が作った形と確かめられなければ（記録の無い空のディレクトリを含む）、何も消さずに `unknown` で返す。`swap_lock` を持ったまま呼び、中身を消し始める前にディレクトリを `guard` の受け持ちの一覧へ載せる |
| `recovery_dirname` | 同上 | 新設 | `(name: str) -> str` | 復旧用のディレクトリの名前 `.ndf-swap-<name の SHA-256 の先頭 16 桁>` |
| `lock_name` | 同上 | 新設 | `(wd: WorkDir, name: str) -> str` | `swap_lock` のロックのファイルの名前 `swap-<16 桁>.lock`。16 桁は `wd` の（デバイス, inode）と `name` から作る SHA-256 の先頭 |
| `SwapGuard` | 同上 | 新設（型） | `track(st: os.stat_result) -> None`・`settle() -> bool` | `swap_lock` が渡す。`track` は、作ったか中身を消し始める復旧用のディレクトリの（デバイス, inode）を、ロックのファイルの受け持ちの一覧に書く。`settle` は、一覧にある空のディレクトリを消し、消せなかったものと、権限が無くて開けないなど確かめられなかったものを一覧に残して、残るものが無ければ真を返す |
| `SwapBusy` | 同上 | 新設（型） | `EntryError` の下位 | `swap_lock` が待ちの上限までにロックを取れなかった。何も変えていない |
| `swap_lock` | 同上 | 新設 | `(wd: WorkDir, name: str, locks: Path) -> ContextManager[SwapGuard]` | 保存先 `locks` の `name` ごとのロックのファイル（`lock_name`。`open_lock` で開く所有者だけのファイル）に `flock` の排他のロックを取る。同じ名前の書き換えと残りの片付けを、ほかのプロセスと順に行い、別の名前は待たせない。取れなければ上限の設定の `records.stamp-lock` の秒まで取り直し、それでも取れなければ `SwapBusy`。取ったときと抜けるときに `SwapGuard.settle` を呼び、受け持つものが残らなければ、抜けるときにロックを持ったままファイルを消す |
| `lock_place` | `domains/records/requirements_cmd.py` | 新設 | `() -> Path` | `stamp` のロックの保存先 `<ホーム>/.local/state/<プラグイン名>`。ホームは OS のアカウント情報から引き、環境変数を読まない。アカウント情報に実効 UID が無いか、ホームの下に作れなければ `/tmp/<プラグイン名>-stamp-<UID>` |
| `drop_interrupted` | `contracts/worker_paths_swap.py` | 新設 | `(wd: WorkDir, left: InterruptedSwap, *, guard: Optional[SwapGuard] = None) -> bool` | `interrupted_swap` が `swapped` で返した復旧用のディレクトリを、`data`・記録・ディレクトリの順に消し、消し終えたら真を返す。開き直せない・記録が無い・`record` と `data` のほかの名前がある・`data` の中身が照らした `left.data` と違う・`unknown` のときは消さずに偽を返す。呼び手が、外れた側に失う編集が無いと照らした後に `guard` を渡して呼び、偽なら止まる。中身を消し始める前にディレクトリを `guard` の受け持ちの一覧へ載せる |
| `left_behind` | `contracts/worker_paths_swap.py` | 新設 | `(exc: BaseException) -> Optional[LeftBehind]` | `replace_unchanged` が上げた書き込みの失敗（`OSError`。短い書き込みの `RecordIncomplete` を含む）に、片付けられず残った復旧用のディレクトリのパス（`path`）と片付けの失敗（`error`）が添えてあれば返す。`stamp` はこれを読んで、容量の案内に残ったディレクトリの場所を添える。`RecordIncomplete` は書き切れなかった記録のパスを `path` に持つ |
| `_tmp_location` | `contracts/worker_paths.py` | 変更 | 今のまま | 開いた一時ディレクトリの今のパスを、Linux は `/proc/self/fd` から、macOS は `fcntl` の `F_GETPATH` から引く。どちらも、そのパスが開いた inode を指すと確かめたときだけ返す |
| `exchange` | `contracts/worker_paths_open.py` | 新設 | `(src_dir_fd: int, src: str, dst_dir_fd: int, dst: str) -> None` | 2 つの名前の指す先を 1 回の操作で入れ替える（Linux は `renameat2` の `RENAME_EXCHANGE`、macOS は `renameatx_np` の `RENAME_SWAP`）。どちらも使えなければ何も変えずに `OSError` |
| `write_file`・`staged_write`・`_fill_data` | 同上 | 変更 | 今の引数に `owner_only: bool = False` を足す | 真なら公開の前に新しい inode を 0600 にし、置き換える前のファイルの権限を引き継がない |

- `name_status_log`
  - コマンド: `git -c core.attributesFile=<null> -c log.diffMerges=off log --raw --no-abbrev --no-renames --diff-merges=remerge -z --format=<コミットと親> --end-of-options <include>... ^<exclude>...`
  - 事前条件: `include` と `exclude` の要素は、すべて完全な SHA（40 桁か 64 桁の 16 進）。違えば起動せずに `ValueError`。ref の名前や範囲の記法は、呼び出し側が SHA に解決してから渡す。複数の head も 1 回の起動で渡す
  - `--diff-merges=remerge` は、マージを git が自動でやり直した結果と、実際のマージコミットとの差分を出す。付けないと、マージコミットは SHA と親だけが出て、競合の解消で足したファイルと消したファイルを拾えない。親ごとの差分（`separate`）は、どの親との差分かが書式に出ず、片側の変更が伝わっただけのエントリと区別できないので使わない
  - `Git.isolated` の中で打つ。利用者とリポジトリの設定・属性・置換参照を読まない一時の git ディレクトリで、オブジェクトは alternates で読み、再マージが作るオブジェクトは一時ディレクトリに書く。再マージは外部のマージドライバーを起動し得て、結果が手元の設定で変わるためである。本文を読む `cat-file` も同じ環境で打つので、置換参照で本文が変わらず、取得先の設定が無い部分クローンの欠けたオブジェクトは取得せずに無いと分かる。格納先が読み取り専用でも読める
  - 終了コードが 0 でも標準エラーに `error:`・`fatal:` の行があれば `GitError`（再マージの失敗はマージの見出しを落とすことがある）
  - 起動は 1 回である。git 2.36 以上を必須にする。古い git は `--diff-merges=remerge` を受けないので `GitError` になり、別の指定で打ち直さない（決定 13）
  - 親が 3 つ以上のマージコミットには差分が出ず、省いた警告の行は読み飛ばして親は残す。消えたファイルは「親が 3 つ以上のマージ」の確かめで扱う
  - `--raw --no-abbrev` を付けて、消えた内容を変更前の blob の id で受け取る

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `Git.*` | git の失敗 | 履歴が無い・権限 | 終了コード | 呼び出し元へ返す（`GitError`） | 呼び出し元が `precondition` | 打ち直せる |
| `read_bytes` | リンク・読めない | 共有の環境 | `_open_file` | 呼び出し元へ返す（`EntryUnsafe`・`EntryUnreadable`） | 呼び出し元が `precondition` | 権限を直して打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Git.tree_entries` | `domains/project/check.py` の `ls-tree -r HEAD` | `grep -rn ls-tree src/ndf` | 使えない（各所で直に打っている）。アダプターに 1 つ置く |
| `Git.name_status_log` | `Git.log_of` | `adapters/git.py` を読んだ | 使えない（リビジョンを 1 つしか受けず、`--end-of-options` の後に置く）。`Git.run_bytes` も使えない（終了コードが 0 のときは標準出力しか返さず、終了コードが 0 でも標準エラーの `error:`・`fatal:` の行で止める判定ができない）。モジュールの `_start` で git を 1 回起動し、終了コード・標準出力・標準エラーを受け取ってから、上の箇条書きの順に判定する |
| `Git.missing_objects` | `Git.blobs`（`cat-file --batch`） | 同上 | 使えない（内容まで読む）。同じ `run_bytes` を使う |
| `Git.fetch_commits` | `Git.fetch` | 同上 | 使う（refspec に SHA を渡す） |
| `read_bytes`・`has_acl` | `_open_file`・`_has_acl`・`_has_acl_darwin` | `contracts/worker_paths.py` を読んだ | 使う（公開する名前を足す） |
| `Git.main_and_remote` | `Git.remote`・`remote_of` | `adapters/git.py` を読んだ | `Git.remote` はメインディレクトリのパスを返さない。呼び手で同じ規則を書き直さず、`Git.remote` の中身を移して両方を返す |
| `replace_unchanged` | `staged_write`・`create_file`・`_retire`・`_restore_retired` | `contracts/worker_paths.py` を読んだ | 使えない（`staged_write` は `os.replace` で公開し、照らした後の保存を上書きする。`create_file` は既存の名前を置き換えない。`_retire` は名前を一時ディレクトリへ移すので、移している間に強制終了すると元の名前から読めなくなる）。一時ディレクトリの作成・アクセス権のコピー・後始末（`_make_tmp_dir`・`_fill_data`・`_clean_tmp`）だけを使い、公開は `exchange` にする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Git.missing_objects` | 無いパスだけを返す | 親子のパスを同時に渡しても両方を判定する | — |
| `write_file(owner_only=True)` | 0600 で置く | 同名の 0644 があっても 0600 | 書き先がリンクで書かない |

## ドキュメント再構成（`domains/docrebuild/drive.py`）

満たす決定: 決定 1・決定 11、受け入れ条件 2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `requirements_of` | `domains/docrebuild/drive.py` | 変更 | 今のまま | 設計書の名前の番号ごとに、`issue_docs.requirements_path(番号)` の通常ファイルを組にする |
| `gate_doc` | `domains/docrebuild/gate.py` | 新設 | `(path: str) -> bool` | 設計承認の前に読み手役に読ませる文書（要求仕様書・設計書・詳細設計書）かを判定する。要求仕様書は `issue_docs.requirements_issue` で判定し、cross-review と同じファイルを要求仕様書として扱う |

これまで設計承認の文書の選別（`GATE_DOCS`）は、要求仕様書の名前の形を独自の正規表現で持っていたので、番号を複数持つ名前や全角数字の名前も要求仕様書として読み手役に渡していた。この設計では `gate_doc` が要求仕様書の判定を `issue_docs.requirements_issue` に任せ、同じ PR で cross-review と設計承認が別のファイルを要求仕様書として扱わないようにする。

組にするファイルの名前は今と変えない。`issues/` がシンボリックリンクなら組にせず、組にするファイルは通常ファイルであることを確かめる。作業場所の外を読み手役に渡さないためである。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `requirements_of` | `issue-7-8-design.md` と、番号 7 と 8 の要求仕様書が組になる | `issue-7-8-requirements.md` と番号の一部（`78`）は組にしない | リンクと、リンクの `issues/` の中は組にしない |
| `gate_doc` | 要求仕様書は、番号が 1 つのファイルを読ませる。設計書と詳細設計書は、番号が 1 つでも複数でも読ませる | `issue-7-8-requirements.md`・全角数字・先頭に 0 を付けた名前は要求仕様書として読ませない | 実装計画は読ませない |

## worker の起動指示（`contracts/worker/`・`core/worker.py`）

満たす決定: 決定 1・決定 4、受け入れ条件 1・7

関数は変えない。起動指示の文だけを変える。

| 保存先 | 変える前 | 変えた後 |
| --- | --- | --- |
| `core/worker.py` の `ACCEPTANCE_RULES` | `ndf loop acceptance record --issue <番号>` で区分を記録する | 単位の指示の `--run` と条件一覧の版を添えて `record` を打つ。条件の文は要求仕様書（`ndf records requirements show`）から読む |
| `contracts/worker/kinds.json` | 要求の工程の worker が Issue の本文へ要求を書く | 要求仕様書のファイルへ書き、Issue の本文を変えない |
| `contracts/worker/document-rebuild.md` | 要求仕様のコピー | 要求仕様書 |

## 手順書と用語集

満たす決定: 決定 1・決定 5・決定 6・決定 7・決定 8・決定 9、受け入れ条件 1・3・4・5・6

関数を持たないので、変える中身だけを並べる。

| 保存先 | 変える中身 |
| --- | --- |
| `skills/requirements-design/SKILL.md`・`references/spec-template.md`・`references/document-roles.md` | 本文へ要求を書く手順と一致の確かめを消し、要求仕様書に `元の Issue:` の行を書く。不具合は「今の姿」に根本原因を書く。設計文書の「進行中の作業」の手順を置く。まとめ用の Issue の起票・本文の 1 行目・元の Issue との結び方（親子の関係を変えない。決定 14）・まとめる相手が減った場合・元の Issue の工程が先に始まっていた場合の扱いを置く（要求仕様書の「まとめ用の Issue の扱い」） |
| `skills/backlog-refinement/SKILL.md` | 棚卸しで同じ要求仕様書で扱えると分かった場合の、まとめ用の Issue の起票と結び方（1 行目の一覧だけで結び、まとめ用の Issue を sub-issue の親にも子にもしない。`references/grouping.md` のクラスタの親はまとめ用の Issue に使わない。決定 14） |
| `skills/issue-plan-strategy/references/parallel-plan.md` | まとめ用の Issue の番号を作業の単位にし、1 行目の一覧の番号を置き換える組み方と、始めた後にまとめた場合の扱い。「親の課題を新しく起票せず、GitHub の sub-issue にも写さない」のうち親を起票しない部分を、同じ要求仕様書で扱える場合はまとめ用の Issue を作る決まりに直す（要求が別の組は親を作らない。sub-issue に写さない部分は残す） |
| `skills/design/SKILL.md`・`references/design-template.md`・`references/deliverables.md` | 手順 7 の「仕様のコピーが課題の本文と一致しているか」を消し、要求仕様書を読む |
| `skills/development-workflow/SKILL.md`・`references/approval-request.md`・`references/agent-layers.md`・`references/glossary.md` | 出所の表を要求仕様書にし、「種類と影響」の行を足す。手で組むプランの例に `--run`・`--mode` を足す |
| `skills/progress-tracking/SKILL.md` | 受け入れ条件のマーカーを付ける手順を消す。まとめ用の Issue を閉じた後に、conductor が元の Issue を 1 件ずつ確かめて、リンクを添えて閉じる手順を足す。デプロイを飛ばした実行でなければ、先に `records` を打たずに `ndf records close-release` を打つ手順にする（`close-check`・`gh issue close`・照合し直し・`prune` を手順書の AI が組み立てない）。`not_applicable` のときは、その出力で今の手順へ進む |
| `skills/quality-gates/SKILL.md`・`references/design-match.md`・`references/definition-of-done.md`・`skills/fix/SKILL.md`・`skills/pr-review/SKILL.md`・`skills/pr/SKILL.md` | 要求への指摘の直しと実装で変えた条件の直しを要求仕様書の差分にする。PR の本文を要求仕様書へのリンクと `Refs` にする |
| `skills/release-verification/SKILL.md`・`skills/release/SKILL.md`・`references/release-steps.md` | `acceptance show --release` を 1 回打つ手順、マージの前の証跡を使う条件の確かめ（`git cat-file --batch-check` と `git --literal-pathspecs diff --quiet`）、`record-acceptance`、旧方式の Issue（設計文書の「マージ済みで残るのがリリース後テストだけの場合」）の手順 |
| `skills/worktree/SKILL.md`・`skills/document-rebuild/SKILL.md`・`skills/implementation-plan/SKILL.md` | `move-requirements` を打つ手順、`stamp` を打つ手順と「単位の外」の行 |
| `docs/glossary/glossary.json`・`docs/glossary.md`・`docs/glossary/ndf-design.md`・`docs/glossary/ndf-workflow.md` | 設計文書の「用語」の表のとおり足す・意味を変える・外す（`ndf records glossary render` で作り直す） |
| `docs/contracts/commands.md`・`docs/contracts/files.md`・`contracts/domains/ndf-files.json`・`contracts/domains/locations.json` | 新しいサブコマンドと、要求仕様書・退避先のファイル・`close-release` の状態ファイル。保存先 `ndf-closing`（メインディレクトリの `.ndf/closing`、追跡しない）を足し、状態ファイルは `close-release` が終えたときに消す |
