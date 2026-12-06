# issues/: Issue ごとのディレクトリにまとめ、閉じた Issue の文書が残ったら見つけるの詳細設計（#5300）

元の設計書: [issue-5300-design.md](./issue-5300-design.md)

新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるので、詳細設計を別ファイルにした。

## モジュールマップ

```text
plugins/ndf/
├── contracts/
│   ├── schemas/io/records.args.schema.json      # issues の 5 つのコマンドの引数
│   ├── schemas/io/records.result.schema.json    # items の category・numbers・entries・reason・root
│   └── workflow/progress.json                   # 事象 issues_answered・階層 repo・事象 issues_refused
└── src/ndf/
    ├── core/
    │   ├── issue_docs.py            # パスの形の唯一の定義（拡張）
    │   ├── requirements_decide.py   # parse_doc が旧い形も受ける
    │   ├── requirements_docs.py     # Issue のディレクトリを下りて読む・コミットで新旧を選ぶ
    │   ├── requirements_history.py  # 番号で候補をまとめる・配置の変更を削除に数えない
    │   ├── design_results.py        # 新旧の設計書を読む
    │   └── plan/units_files.py      # Tree.listing が Issue のディレクトリを下りる
    ├── domains/records/
    │   ├── issues_decide.py *       # 純粋な判定（開閉・移行の計画・再開・片付け）
    │   ├── issues_cmd.py *          # check・propose・answer・migrate・cleanup
    │   ├── cli.py                   # issues の登録
    │   └── spec.py                  # 空になった Issue のディレクトリを消す
    └── progress/
        ├── run.py                   # 次の工程の前に移行の計画を見る・完了の後に完全な削除を呼ぶ
        ├── command.py               # 中止の後に完全な削除を呼ぶ
        └── requirements_stage.py    # 記録のパスを対応付けて照らす
```

依存の向き: `issues_cmd` → `issues_decide` → `issue_docs` の一方向である。`issue_docs` が依存するのは、今と同じ `inputs_decide` だけである。`progress/run.py` は `issues_decide`（計画を作る）と `issues_cmd` の読み取りの関数（作業場所を調べる）を呼ぶ。`progress/run.py` の `_complete` と `progress/command.py` の `_cmd_cancel` は、契機の事象を書いた後に `issues_cmd.purge` を呼ぶ。`issues_cmd` は `progress.command` を読まない。リポジトリの識別（`repo_id`）は、この変更で `progress/command.py` から下の層の `core/places.py` へ移し、`progress` と `issues_cmd` の両方がそこから呼ぶ。`issues_cmd` が使う `progress` の部品は、事象を追記する `progress.store` だけである。循環は無い。

分け方の理由: 決定 3 の「パスの形の唯一の定義」を `issue_docs` に置き、判定（`issues_decide`）とファイル・GitHub・Git の読み書き（`issues_cmd`）を分ける。判定を純粋な関数にすると、`check` と `migrate` と次の工程を決める処理が同じ計画を使い、テストでファイルと GitHub を用意せずに分岐を縛れる。既存の `*_decide.py` と `*_cmd.py` の分け方（`requirements_decide`・`requirements_cmd`）に合わせた。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/core/issue_docs.py` | 変更 | 文書のパスを組み立て、パスから番号と種類を読み、旧い形を新しい形へ対応付ける | `core.plan.inputs_decide` | モジュール | 新設: `dir_name`・`doc_path`・`issue_dir_numbers`・`dir_numbers`・`legacy_parts`・`migrated_path`・`current_path`・`chosen_path`。変更: `design_issues`・`plan_issues`・`requirements_issue`・`requirements_path`・定数 `DESIGN_FILE`・`PLAN_FILE`・`PLAN_PATH`・`REQUIREMENTS_FILE`・`REQUIREMENTS_PATH` |
| `plugins/ndf/src/ndf/domains/records/issues_decide.py` | 新設 | 閉じた Issue の文書・移行の計画・移行と片付けの再開の段階を決める | `core.issue_docs` | モジュール | `issue_dirs`・`stale_items`・`legacy_items`・`verdict`・`migration_plan`・`candidate_condition`・`link_rewrites`・`ref_rewrites`・`migrate_resume`・`cleanup_resume`・`purge_rows`・`purge_resume`・`refusal_key`・`refused`・`approval`・`resent`・`list_disposal` |
| `plugins/ndf/src/ndf/domains/records/issues_cmd.py` | 新設 | 作業場所と GitHub を読み、判定を呼び、ファイルを移す・退避する | `issues_decide`・`core.issue_docs`・`core.places`・`adapters.git`・`adapters.github`・`contracts.worker_paths`・`progress.store`・`domains.records.glossary` | モジュール | `needs_scan`・`scan`・`issue_states`・`due_lists`・`check`・`propose`・`answer`・`migrate`・`commit_moves`・`apply_moves`・`cleanup`・`purge`・`rename_noreplace`・`add_parsers` |
| `plugins/ndf/src/ndf/domains/records/cli.py` | 変更 | `ndf records issues` の 5 つのコマンドを登録する | `issues_cmd` | モジュール | `_parser`（`issues_cmd.add_parsers(sub)` を足すだけ） |
| `plugins/ndf/src/ndf/domains/records/spec.py` | 変更 | 文書を消した後、空になった Issue のディレクトリを消す | `contracts.worker_paths` | モジュール | 変更: `finalize`。新設: `_remove_empty_dirs` |
| `plugins/ndf/src/ndf/core/requirements_docs.py` | 変更 | 作業場所では Issue のディレクトリを下りて読み、コミットでは新旧の候補から選ぶ | `core.issue_docs` | モジュール | 変更: `worktree_candidates`・`tree_candidates`・`_listed`・`lookup` |
| `plugins/ndf/src/ndf/core/requirements_decide.py` | 変更 | `parse_doc` が新旧どちらのパスも受ける。`Lookup` が警告を持つ | `core.issue_docs` | モジュール | 変更: `parse_doc`・`Lookup` |
| `plugins/ndf/src/ndf/core/requirements_history.py` | 変更 | 履歴の候補を番号でまとめ、配置の変更を削除に数えない | `core.issue_docs` | `_History` とモジュール | 変更: `_History._specs`・`_History.tree`・`_History.entry`・`_History.held`・`_paths`・`_relevant`・`_choose`・`release_docs`・`_release_found` |
| `plugins/ndf/src/ndf/core/design_results.py` | 変更 | 設計のマージコミットの新旧の設計書と詳細設計書を読む | `core.issue_docs`・`core.plan.units_files` | モジュール | 変更: `_results_documents`・`_detail_files` |
| `plugins/ndf/src/ndf/core/plan/units_files.py` | 変更 | `Tree.listing` が Issue のディレクトリを 1 階層下りる。正規表現を `issue_docs` へ移す | `core.issue_docs` | `Tree` とモジュール | 変更: `Tree.listing`・`design_paths`・`_design_rows`・`paths_naming`。削除: `_UNITS_PATH`・`_DESIGN_PATH`・`UNITS_SUFFIX`・`PLAN_SUFFIX` |
| `plugins/ndf/src/ndf/core/plan/cli.py` | 変更 | 実装計画の書き換えを Issue のディレクトリごとに開く | `core.issue_docs` | モジュール | 変更: `_render` |
| `plugins/ndf/src/ndf/progress/units_sync.py` | 変更 | 承認した HEAD の文書を `issue_docs` の関数で選ぶ | `core.issue_docs` | モジュール | 変更: `_documents`・`_differing`・`_tip_after_checks`・`_push_documents`・`_commit`・`outgoing_errors`。新設: `_layout_view`。削除: `_DOCUMENT` |
| `plugins/ndf/src/ndf/progress/units_read.py` | 変更 | 実装計画を新しい形で拾う | `core.issue_docs` | モジュール | 名前だけ（`plan_issues` の振る舞いが変わる） |
| `plugins/ndf/src/ndf/progress/units_invoke.py` | 変更 | 案内の文の旧い形のパスを新しい形にする | — | モジュール | 文字列リテラルだけ |
| `plugins/ndf/src/ndf/progress/plan/idle.py` | 変更 | 基のブランチの設計済みの Issue を Issue のディレクトリから拾う | `core.issue_docs` | モジュール | 変更: `_design_numbers` |
| `plugins/ndf/src/ndf/progress/requirements_stage.py` | 変更 | 記録のパスを新しい形へ対応付けて照らし、移す | `core.issue_docs` | モジュール | 変更: `_last_step`・`move_one`・`move_requirements` |
| `plugins/ndf/src/ndf/progress/run.py` | 変更 | 次の工程の前に作業場所の移行の計画を見る。スプリントを完了にした後に完全な削除の処理を呼ぶ | `domains.records.issues_decide`・`domains.records.issues_cmd` | モジュール | 変更: `_drive`・`_complete`。新設: `_migration_move` |
| `plugins/ndf/src/ndf/progress/command.py` | 変更 | ステートマシンを中止した後に完全な削除の処理を呼ぶ。`repo_id` を `core.places` から読む | `domains.records.issues_cmd`・`core.places` | モジュール | 変更: `_cmd_cancel`。移す: `repo_id`・`_without_userinfo`（`core/places.py` へ。`progress.command` は `places.repo_id` を読み込んで同じ名前で持つので、今の 7 か所の呼び出し元（`command.repo_id`）は変えない） |
| `plugins/ndf/src/ndf/core/places.py` | 変更 | リポジトリの識別（`repo_id`）を持つ | `adapters.git` | モジュール | 新設: `repo_id`（`progress/command.py` から移す。振る舞いは変えない） |
| `plugins/ndf/src/ndf/progress/issue_values.py` | 変更 | docstring の例のパス | — | モジュール | 名前だけ |
| `plugins/ndf/src/ndf/core/run_trailer_decide.py` | 変更 | docstring の例のパス | — | モジュール | 名前だけ |
| `plugins/ndf/src/ndf/core/plan/review_units_decide.py`・`units_decide.py` | 変更しない | `issue-{番号}` は単位の名前でパスでないので変えない。「設計の結果」に載るのは、検索の語 `issue-{` に当たったためである | — | — | — |
| `plugins/ndf/src/ndf/domains/docrebuild/gate.py` | 変更 | 組み直しの関門の対象を `issue_docs` の関数で決める | `core.issue_docs` | モジュール | 変更: `gate_doc`。削除: `GATE_DESIGNS` |
| `plugins/ndf/src/ndf/domains/docrebuild/drive.py` | 変更 | 設計書と組になる要求仕様書を Issue のディレクトリから選ぶ | `core.issue_docs` | モジュール | 変更: `requirements_of` |
| `plugins/ndf/src/ndf/domains/loop/design_tests.py` | 変更 | HEAD の設計書を Issue のディレクトリを含めて読む | `core.issue_docs` | モジュール | 変更: `_designs` |
| `plugins/ndf/src/ndf/domains/materials/collect.py` | 変更 | 設計書を Issue のディレクトリを下りて読む | `core.issue_docs`・`contracts.worker_paths` | モジュール | 変更: `design_files` |
| `plugins/ndf/src/ndf/domains/records/requirements_cmd.py` | 変更 | 実装計画のパスの確かめを新しい形にする | `core.issue_docs` | モジュール | 変更: `_FOLDER` の求め方と、実装計画のパスを確かめる箇所（今の 228・257 行目） |
| `plugins/ndf/contracts/schemas/io/records.args.schema.json` | 変更 | `issues check`・`propose`・`answer`・`migrate`・`cleanup` の引数（各コマンドの登録から生成する） | — | — | — |
| `plugins/ndf/contracts/schemas/io/records.result.schema.json` | 変更 | `items` の要素に `category`・`numbers`・`entries`・`reason`・`root` | — | — | — |
| `plugins/ndf/contracts/workflow/progress.json` | 変更 | 事象 `issues_answered`・階層 `repo`・事象 `issues_refused` | — | — | — |
| `plugins/ndf/src/ndf/progress/model.py` | 変更 | 階層 `repo` のステートマシンを扱う | — | モジュール | テストで決める |
| `.github/workflows/issues-stale.yml` | 新設 | 週 1 回と手動で `check` を打つ | — | — | — |
| `.ndf/glossary.json` | 変更 | 用語集の検査の対象パス | — | — | — |

上の表に無い「設計の結果」のファイルは、パスの例と説明の文を新しい形にするだけで、関数を持たない。手順書・テスト・`scripts/`・`docs/glossary/glossary.json`・`issues/README.md`・ほかのコントラクトがこれに当たる。手順書は「手順書 28 本」の小見出しにある。

`issue_docs` の定数を参照するだけのファイルは、「設計の結果」に無い。定数と関数の名前を保つので変えない。`domains/records/mvv_gate.py`・`domains/records/design_check.py`・`domains/crossreview/drive.py`・`domains/docrebuild/select_decide.py` がこれに当たる。`select_decide.ISSUES_DIR`（`"issues/"`）は前方一致に使っているだけで、新しい形のパスにも当たる。

## issue_docs

満たす決定: 決定 1・2・3、受け入れ条件 1・2・3

分け方の理由: 決定 3 のとおり、パスの組み立て・番号の読み取り・新旧の対応付けを 1 つのモジュールに集める。組み立てる関数（`doc_path`）と読む関数（`dir_numbers`・`design_issues` など）が同じ定数から作られるので、片方だけが変わることが無い。履歴で新旧のどちらを採るかを `chosen_path` 1 つに置くのは、決定 3 の「4 つの処理が同じ関数を使う」を満たすためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `dir_name` | `core/issue_docs.py` | 新設 | `(numbers: Iterable[int]) -> str` | 番号を重複なく昇順に並べ、`-` でつないだ Issue のディレクトリの名前を返す |
| `doc_path` | `core/issue_docs.py` | 新設 | `(numbers: Iterable[int], kind: str) -> str` | `issues/<dir_name>/<kind>` を返す。`kind` は決定 1 の表の名前か `design-<主題>.md` |
| `issue_dir_numbers` | `core/issue_docs.py` | 新設 | `(name: str) -> frozenset[int]` | ディレクトリの名前が `^[1-9][0-9]*(-[1-9][0-9]*)*$` なら番号の集合、違えば空集合を返す |
| `dir_numbers` | `core/issue_docs.py` | 新設 | `(path: str) -> frozenset[int]` | パスが `issues/<Issue のディレクトリ>/<名前>` なら番号の集合、違えば空集合を返す |
| `design_issues` | `core/issue_docs.py` | 変更 | `(path: str) -> frozenset[int]`（変えない） | これまで `issues/issue-<並び>-design*.md` を読んでいた。この変更で `issues/<並び>/design*.md` を読む |
| `plan_issues` | `core/issue_docs.py` | 変更 | `(path: str) -> frozenset[int]`（変えない） | これまで `issues/issue-<並び>-plan.md` を読んでいた。この変更で `issues/<並び>/plan.md` を読む |
| `requirements_issue` | `core/issue_docs.py` | 変更 | `(path: str) -> Optional[int]`（変えない） | これまで `issues/issue-<番号>-requirements.md` を読んでいた。この変更で `issues/<番号>/requirements.md` だけを読み、番号の並びのディレクトリの中の `requirements.md` は None を返す |
| `requirements_path` | `core/issue_docs.py` | 変更 | `(number: int) -> str`（変えない） | `issues/<番号>/requirements.md` を返す |
| `legacy_parts` | `core/issue_docs.py` | 新設 | `(path: str) -> Optional[tuple[frozenset[int], str]]` | 旧い形（`issues/issue-<並び>-<残りの名前>`）なら番号の集合と残りの名前を返し、違えば None を返す |
| `migrated_path` | `core/issue_docs.py` | 新設 | `(path: str) -> Optional[str]` | 旧い形のパスを、名前だけから新しい形のパスへ対応付ける。行き先が決まらないパス（番号が 2 つ以上の `requirements.md`）と、旧い形でないパスは None を返す |
| `current_path` | `core/issue_docs.py` | 新設 | `(path: str) -> str` | 記録のパスを照らすときの形。旧い形で行き先が決まれば新しい形を、そうでなければ渡したパスを返す |
| `chosen_path` | `core/issue_docs.py` | 新設 | `(new: str, legacy: str, present: Container[str]) -> tuple[Optional[str], Optional[str]]` | 1 つのコミットにある候補から採るパスと、警告の文（無ければ None）を返す |

- `migrated_path`
  - 事後条件: `migrated_path(p)` が None でなければ、`dir_numbers` がその番号を返し、`legacy_parts(p)` の残りの名前と新しいパスの basename が同じである。決定 1 の表の名前はそのまま対応する（`-design.md` → `design.md`、`-plan.units.json` → `plan.units.json`）
- `chosen_path`
  - 事後条件: 新しい形が `present` にあれば新しい形を採る。旧い形だけなら旧い形を採る。両方あれば新しい形を採り、警告の文に旧い形のパスを入れる。どちらも無ければ（None, None）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `doc_path` | `ValueError` | 番号が空、0 以下、`kind` に `/` を含む | 関数の入口 | 呼び出し元へ返す | 呼び出し元の止まり方（コードの誤りなので、呼び出し元は捕まえない） | 書き込みの前に上がるので後始末は無い |
| `legacy_parts`・`migrated_path`・`dir_numbers` | 当たらない | 形が違う | 正規表現の `fullmatch` | 既定値で続ける（空集合か None） | 無し | 無し |

`doc_path` が誤りで止まるのは、番号の無いパスを組み立てると `issues/` の直下に名前の無い文書を書くためである。読む側の関数は誤りにせず空を返す。今の `design_issues` と同じ扱いで、`issues/` の直下の番号を持たない文書（決定 2）を読み飛ばすためである。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `ISSUE_DIR` | 定数（正規表現） | `core/issue_docs.py` | `^[1-9][0-9]*(?:-[1-9][0-9]*)*$` |
| `KINDS` | 定数（種類 → ファイルの名前） | `core/issue_docs.py` | 決定 1 の表の 6 行（`design-<主題>.md` は `DESIGN_FILE` の正規表現で受ける） |
| `DESIGN_FILE` | 定数（正規表現） | `core/issue_docs.py` | `^issues/([1-9][0-9]*(?:-[1-9][0-9]*)*)/design[^/]*\.md$`（詳細設計書と分けた設計書を含む。今と同じ範囲） |
| `PLAN_FILE` | 定数（書式） | `core/issue_docs.py` | `issues/{number}/plan.md` |
| `PLAN_PATH` | 定数（正規表現） | `core/issue_docs.py` | `^issues/(<並び>)/plan\.md$` |
| `UNITS_PATH` | 定数（正規表現） | `core/issue_docs.py` | `^issues/(<並び>)/plan\.units\.json$`（`units_files._UNITS_PATH` から移す） |
| `REQUIREMENTS_FILE` | 定数（書式） | `core/issue_docs.py` | `issues/{number}/requirements.md` |
| `REQUIREMENTS_PATH` | 定数（正規表現） | `core/issue_docs.py` | `issues/([1-9][0-9]*)/requirements\.md` |
| `LEGACY_PATH` | 定数（正規表現） | `core/issue_docs.py` | `^issues/issue-([1-9][0-9]*(?:-[1-9][0-9]*)*)-([^/]+)$` |

数字は ASCII だけを使い、`fullmatch` でパス全体と合わせる。`\d` は全角数字に当たり、`$` は末尾の改行の前に当たる。今の `REQUIREMENTS_PATH` はこの 2 つを避ける書き方をしており、同じ書き方をほかの正規表現にも広げる。`issue_docs` の中では `DESIGN_FILE` を `fullmatch` で呼ぶ。`DESIGN_FILE` を使うほかのモジュール（`mvv_gate`・`design_check`）の `match` の呼び出しは、この変更で直さない。そのため、これらのモジュールで当たる範囲は今と変わらない（末尾の改行の扱いも今のまま）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `dir_name`・`doc_path` | `issue_docs.PLAN_FILE.format` | `grep -rn "PLAN_FILE\|REQUIREMENTS_FILE" plugins/ndf/src` | 書式の定数は番号 1 つしか受けないので、並びを組む関数を足す。書式の定数は既存の呼び出し（`select_decide`）のために残す |
| `issue_dir_numbers`・`dir_numbers`・`legacy_parts` | `issue_docs._name_numbers` | `issue_docs.py` を読んだ | 使う。正規表現を渡して番号の集合を返す今の関数をそのまま使う |
| `migrated_path`・`current_path`・`chosen_path` | 無し | `grep -rn "migrat\|legacy" plugins/ndf/src/ndf/core` | 旧い形を対応付ける関数は無いので新設する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `dir_name` | `[4062, 4061, 4064]` → `4061-4062-4064` | 重複した番号を 1 つにする | 空の並びと 0 で `ValueError` |
| `doc_path` | `([5300], "design.md")` → `issues/5300/design.md` | `design-<主題>.md` | `kind` に `/` で `ValueError` |
| `dir_numbers`・`design_issues` | `issues/7-8/design.md` → {7, 8} | `123` が `issues/1234/design.md` に当たらない。`issues/ai-dev-guideline/x.md`・`issues/README.md`・`issues/old/x.md` は空集合 | 全角数字・先頭の 0・末尾の改行は空集合 |
| `requirements_issue` | `issues/5300/requirements.md` → 5300 | `issues/7-8/requirements.md` は None | 旧い形は None |
| `migrated_path` | `issues/issue-5300-design.md` → `issues/5300/design.md`。`issue-159-telemetry.md` → `issues/159/telemetry.md` | `issue-4061-4062-4064-requirements.md` は None | 新しい形・番号の無い名前は None |
| `chosen_path` | 新だけ・旧だけ | 両方で新と警告 | どちらも無い |

## 文書を読み書きする側

満たす決定: 決定 3（「履歴を読む経路」）、受け入れ条件 2・3・5・15

分け方の理由: 作業場所を読む関数は新しい形だけを読む。`issue_docs.chosen_path` を使うのは、Git の履歴とツリーを読む処理だけである。設計書の決定 3 が挙げる 4 つの処理の実装（`tree_candidates`・`_History`・`release_docs`・`_results_documents`・`_detail_files`）と、承認した HEAD のツリーを読む `units_sync._documents` がこれに当たる。`current_path` を使うのは、記録やパスを新しい形へ対応付けて比べる処理（`parse_doc`・`requirements_stage`・`units_sync._documents` の反映）だけである。各モジュールが自分で持っていた正規表現と定数は消し、`issue_docs` の関数を呼ぶ。消すのは `units_files._UNITS_PATH`・`_DESIGN_PATH`、`gate.GATE_DESIGNS`、`units_sync._DOCUMENT` である。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Tree.listing` | `core/plan/units_files.py` | 変更 | `(self) -> dict[str, Optional[tuple[str, str, str]]]`（変えない） | これまで `issues/` の直下の項目を返していた。この変更で、直下の項目に加えて、Issue のディレクトリの中の項目を `issues/<dir>/<名前>` で返す。コミットでは 1 回の `ls-tree -r` で読む |
| `design_paths` | `core/plan/units_files.py` | 変更 | `(names: Sequence[str], issues: Sequence[int]) -> list[str]`（変えない） | 作業場所の列挙に使う。`issue_docs.design_issues` を使い、名前が `design.md` のものを対象にする（分けた設計書と詳細設計書を含めない。今の `_DESIGN_PATH` と同じ範囲） |
| `paths_naming` | `core/plan/units_files.py` | 変更 | 変えない | 単位のファイルの形を `issue_docs.UNITS_PATH` で読む |
| `_results_documents`・`_detail_files` | `core/design_results.py` | 変更 | 変えない | 過去のコミットから設計の対象範囲を求める。`design_paths` は新しい形しか返さないので、ここでは使わない。設計本文と詳細設計のそれぞれで、番号ごとに新しい形（`issue_docs.doc_path(numbers, "design.md")`・`doc_path(numbers, "design-detail.md")`）と旧い形の候補を列挙し、`chosen_path` で選ぶ。詳細設計書のパスを `path.removesuffix(DESIGN_SUFFIX)` で作る処理はやめる |
| `worktree_candidates` | `core/requirements_docs.py` | 変更 | `(root: Path, numbers: frozenset[int]) -> dict[str, bytes]`（変えない） | `issues/` を開いた後、番号ごとに `<番号>/` をリンクをたどらずに開き、`requirements.md` を読む。ディレクトリが無い番号は飛ばす |
| `tree_candidates` | `core/requirements_docs.py` | 変更 | `(git: Git, commit: str, numbers: frozenset[int]) -> tuple[dict[str, bytes], list[str]]` | 番号ごとに新旧の 2 つのパスを `ls-tree` 1 回で調べ、`chosen_path` で選んだ本文と警告を返す |
| `_listed` | `core/requirements_docs.py` | 変更 | 変えない | 渡すパスを、番号ごとの新旧の 2 つにする |
| `lookup` | `core/requirements_docs.py` | 変更 | 変えない | `tree_candidates` の警告を `Lookup.warnings` へ入れる |
| `Lookup` | `core/requirements_decide.py` | 変更 | `NamedTuple(docs, missing, warnings: tuple[str, ...] = ())` | 警告を持つ |
| `parse_doc` | `core/requirements_decide.py` | 変更 | 変えない | 番号を `requirements_issue(current_path(path))` で読み、新旧のどちらのパスにも同じ検証を通す |
| `_History._specs`・`tree`・`entry`・`held` | `core/requirements_history.py` | 変更 | 変えない | これまで `<commit>:issues` の 1 つのツリーを読み、basename をキーにしていた。この変更で、`<commit>:issues` と、番号ごとの `<commit>:issues/<番号>` のツリーを同じ `cat-file` で読み、パス全体をキーにする |
| `_paths`・`_relevant` | `core/requirements_history.py` | 変更 | `_paths(numbers) -> dict[str, int]`（変えない） | 番号ごとに新旧の 2 つのパスを番号へ対応させる |
| `_choose` | `core/requirements_history.py` | 変更 | 変えない | 番号ごとに新旧の削除を合わせ、配置の変更（下の表）を除いた最後の削除を採る |
| `release_docs`・`_release_found` | `core/requirements_history.py` | 変更 | 変えない | 本番に入れたコミットのツリーで、番号ごとに `chosen_path` で選ぶ |
| `_design_numbers` | `progress/plan/idle.py` | 変更 | 変えない | `ls-tree -r --name-only <base> issues/` の各パスに `design_issues` と `migrated_path` を通して番号を拾う（基のブランチが旧い形のときも拾う） |
| `_designs` | `domains/loop/design_tests.py` | 変更 | 変えない | `ls-tree -r` の結果に、`design_issues(p)` か `design_issues(migrated_path(p))` が当たるものを読む。`--ref` を受けないが、HEAD が旧い形の worktree でも読めるようにする |
| `design_files` | `domains/materials/collect.py` | 変更 | 変えない | `issues/` を開いた後、名前の番号に当たる Issue のディレクトリを `open_existing_subdir` で開き、`check_unshared` を確かめてから読む |
| `requirements_of` | `domains/docrebuild/drive.py` | 変更 | 変えない | 設計書の番号ごとの `requirements_path(n)` を読む。番号の並びのディレクトリと `issues/` のどちらかがリンクなら組にしない |
| `gate_doc` | `domains/docrebuild/gate.py` | 変更 | 変えない | `requirements_issue(path)` か、`dir_numbers(path)` があって basename が `design.md`・`design-detail.md` のパスを関門の対象にする |
| `_documents` | `progress/units_sync.py` | 変更 | 変えない | 承認した HEAD のツリーから同期する文書を選び、反映先（今の作業場所の新しい形のパス）の一覧を返す。新しい形は、`dir_numbers(path)` に記録の Issue が含まれ、basename が `KINDS` の名前のもの。旧い形は、`legacy_parts(path)` の番号に記録の Issue が含まれ、`migrated_path` が決まり、さらに移した後の basename が `KINDS` の名前のものだけを拾う。新旧で同じ選別をするので、`issue-159-telemetry.md` のような補足の資料は旧い形でも同期しない。番号と種類ごとに `chosen_path` で 1 つ選ぶ |
| `_layout_view` | `progress/units_sync.py` | 新設 | `(s: _Sync, commit: str) -> dict[str, tuple[str, str]]` | 1 つのコミットの同期の対象の文書を、新しい配置に写した（反映先のパス → （モード, blob の ID））で返す。三者の比べ（承認した HEAD・マージの基点・手元の HEAD）にだけ使い、実際のツリーの代わりにはしない（下の `_differing` の行）。新しい形の文書は、一覧の（モード, blob の ID）をそのまま返し、本文を読まない。旧い形の文書だけ、`migrate` と同じ変換（`migrated_path` による名前の変更と、`issues_decide.link_rewrites` による相対リンクの書き換え）を当てる。変換の組は、1 回の反映の中で 1 つに決め、承認した HEAD・マージの基点・手元の HEAD のどの写しにも同じ組を使う。組は、作業場所の完了した移行の記録の組に、承認した HEAD で選んだ旧い形の文書自身の（旧いパス, 新しいパス）を足したものである。承認した設計 PR で初めて足された文書は、別のスプリントブランチを移した記録の組に無いためである（記録が無ければ、選んだ旧い形の文書の組だけ）。コミットごとに組を変えると、基点と承認した HEAD に同じ本文があっても、承認した HEAD で初めて足したリンク先の移動の有無で変換が変わり、比べる順によってリンクが旧いパスを指すか、誤って `base_conflict` になるためである。リンクの指し先は次の順で決める。(1) 写すコミット自身のツリーで、リンク元の旧いパスからリンク先を解決する。そのコミットにリンク先が無いリンクは、移す前から壊れているので書き換えない（`migrate` と同じ）。(2) 解決したリンク先のパスが組にあれば新しいパス、無ければ同じパスを移動後の指し先とし、リンク元の新しいパスからの相対パスに書き直す。手元の HEAD にリンク先があるかで書き換えを省くことはしない。省くと、旧い階層からの相対パスのまま残り、同じ名前の別のファイルを指すことがあるためである。(3) 移動後の指し先が反映先（手元の HEAD のツリー）に無いときも、本文は (2) のとおりにし、リンク先が無いことを結果の `warnings` にリンク元とリンク先のパスで載せる。変換が必要な blob の本文は、1 回の反映の中でまだ読んでいないものを `cat-file --batch` の 1 回のセッションでまとめて読み、blob の ID で共有する。変換の結果は、（blob の ID, 旧いパス, 写すコミットのツリーでのリンク先の解決の結果）ごとに持つ。組は 1 回の反映で 1 つなので、組をキーに入れる必要は無い。変換した本文の blob の ID は、リポジトリのオブジェクトの形式（`rev-parse --show-object-format` を 1 回読む）に合わせてプロセスの中で求め、Git を起動しない。そのため、新しい形だけの通常の同期では、本文の読み出しはこれまでと同じく 0 件である |
| `_differing`・`_tip_after_checks`・`_push_documents`・`_import_documents` | `progress/units_sync.py` | 変更 | 変えない | 比べ方を 2 つに分ける。(1) 三者の比べ（`base_conflict` の判定）では、承認した HEAD・マージの基点・手元の HEAD を `_layout_view` で新しい配置に写してから比べる。そのため、旧い形の基点にある文書を移行した手元の文書は「独立した編集」に数えず、移行で直した相対リンクも承認した中身との違いに数えない。(2) 反映の要否・送る直前の照合・早期の終了では、比べる相手のコミットの実際のツリー（写さない）の新しい形のパスの（モード, blob の ID）が、承認した HEAD の写しと同じかを見る。写した同士で比べると、送るコミットに旧いパスしか無くても一致し、後続の工程が新しいパスで文書を読めないためである。これまでの早期の終了（記録した反映のコミットか承認した HEAD が送り先に含まれれば「反映するものは無い」と返す）も、送り先の先端の実際のツリーで新しいパスがすべて写しと同じときだけ返し、そうでなければ反映を続ける |
| `_commit` | `progress/units_sync.py` | 変更 | 変えない | 反映先のパスごとに、手元の HEAD の実際のツリーと承認した HEAD の写しを比べ、違うものだけを反映してコミットする。違うものが無ければ、これまでと同じくコミットを作らない。写しが承認した HEAD の同じパスの blob と同じ（新しい形のまま承認した通常の同期）なら、これまでと同じく `checkout_paths(s.head, files)` の 1 回でまとめて取り出す。名前か本文が変わる文書（旧い形で承認した文書）は、作業ツリーへ本文を書いて `git add` することはしない。パスごとの clean フィルターで本文が変わり、承認したモードも反映されないためである。`git commit -- <パス>` も使わない。パスを指定したコミットは作業ツリーから中身を取り直すので、用意した blob がそのままコミットされる保証が無く、パスを外すと利用者の無関係なステージまでコミットに入るためである。代わりに、`issues_cmd.commit_moves` と同じ一時のインデックスの部品（`GIT_INDEX_FILE` を一時のファイルに向ける）を共用して、次の順でコミットを作る。(1) 変換した本文を `git hash-object -w --no-filters --stdin-paths` で blob にする。(2) 一時のインデックスに手元の HEAD のツリーを `read-tree` で読み、対象のパスだけを、その blob と承認した HEAD のモード（これまでと同じく通常のファイルのモード `REGULAR_MODES` だけを受け付け、ほかは `refused`）で `update-index --index-info` する。旧いパスのエントリがあれば同じ入力で消す。(3) `write-tree` と `commit-tree` でコミットを作り、`update-ref` で手元の HEAD と同じときだけブランチを進める。(4) 利用者のインデックスへは対象のパスのエントリだけを `update-index --index-info` で入れ、ほかのステージはそのまま保つ。(5) `git checkout-index -f --` で対象のパスだけを作業ツリーへ反映する。どちらの場合も Git の起動は文書の数によらず一定である。新しい形のまま承認した通常の同期は、これまでと同じく `checkout_paths` と `commit` の 2 回である |
| `outgoing_errors` | `progress/units_sync.py` | 変更 | `(git: Git, tip: str, head: str, allowed: Sequence[str], migration: Optional[MigrateRecord] = None) -> list[str]` | これまで「送り先に無いコミットは 0 件か、`allowed` のファイルだけを変えるマージでない 1 件」だけを許していた。この変更で、作業場所の完了した移行の記録（`migration`）があれば、まず移行の全体を確かめる。記録の元の `HEAD` を親に、記録のコミット（1〜2 個）を `issues_cmd.check_migration_commits` で照らす（`commit_moves` が作るときと同じ関数で、期待する中身との一致を見る）。一部の移行のコミットが既に送り先に届いていても、全体を確かめる。そのうえで、送り先に無いコミットの並びが「記録の移行のコミットのうち送り先にまだ無いもの（記録の順の後ろの部分で、0〜2 個）」に「文書の反映のコミット 0〜1 個」が続く形のときだけ許す。文書の反映のコミットは、反映する中身が移行だけでそろうと作られないので 0 個も許す。記録の移行のコミットのうち送り先に届いたものは、送り先の先端の祖先でなければならない。記録に無いコミットが混ざるか、並びが違えば、今と同じく送らない。送り先が先に進み、push を拒まれた利用者が案内どおり rebase すると、移行のコミットは別の SHA で作り直される。そのため、記録の SHA が手元の HEAD の履歴に無いときは、送り先に無いコミットの先頭の 1〜2 個を、その実際の親と記録の移動の組で `check_migration_commits` に照らす。通れば、作り直された移行のコミットとみなし、移行の記録のコミットと元の `HEAD` をその値に書き換えてから続ける。通らなければ送らずに `precondition` で止まり、`migrate` をやり直すよう案内する。移行の検証は、1 回の同期の中で同じ（親, コミット, 移動の組）について 1 回だけ行う。`_tip_after_checks` と `_push_documents` はどちらも送り先に無いコミットを確かめるので、`_Sync` に検証済みの組を持たせ、2 回目は移行のツリーと生成先を組み立て直さない。前後で変わりうる送り先の先端からの範囲と、文書の照合だけをやり直す |
| `_render` | `core/plan/cli.py` | 変更 | 変えない | 実装計画を Issue のディレクトリごとに `open_resolved` で開いて書き換える。全部の準備が済むまでどれも置き換えない今の約束は、ディレクトリをまたいで保つ |
| `_last_step` | `progress/requirements_stage.py` | 変更 | 変えない | 記録のパスと問い合わせのパスを、どちらも `current_path` で対応付けてから比べる |
| `move_one` | `progress/requirements_stage.py` | 変更 | 変えない | 読み元と書き先に `current_path(entry["path"])` を使い、本文を記録の SHA-256 で確かめる。事象には記録のパスをそのまま書く。worktree の Issue のディレクトリが無ければ作る |
| `move_requirements` | `progress/requirements_stage.py` | 変更 | 変えない | `move_target` に渡すパスを `current_path` で対応付ける |

旧い HEAD で設計を承認した直後に NDF を更新した場合も、送るのは 1 回にする。移行のコミットと文書の反映のコミットを、送る前にそれぞれの許可範囲で確かめ、確かめた最後のコミットの SHA を 1 回の push で送る。

1. 次の工程を決める処理が返した `migrate` で、worktree に移行のコミットを作る（決定 3）
2. `units_sync` が、手元の HEAD の実際のツリーと承認した HEAD の写し（`_layout_view`）が違う文書だけを反映先へ書いてコミットする。違う文書が無ければ（承認した本文が移行だけでそろう）、コミットを作らない
3. `outgoing_errors` が、記録の移行の全体を確かめたうえで、送り先に無いコミットが「記録の移行のコミットのうち未送信の後ろの部分（0〜2 個）」と「文書の反映の 0〜1 個」の並びかを確かめ、通れば最後の SHA を 1 回で送る。移行のコミットだけが未送信の場合も、一部の移行のコミットが既に届いている場合も、打ち直しで残りを送れる

旧い形で承認した文書の反映では、Git の起動が増える。同期 1 回あたりの起動の数を次の表で比べた。

| 案 | 反映とコミットに使う Git の起動 | 正しさ |
| --- | --- | --- |
| これまでの形（作業ツリーへ書いて `git add`、`git commit -- <パス>`） | 2 回 | clean フィルターで本文が変わり、承認したモードも入らない。送る前の照合で止まる |
| 一時のインデックスでコミットを作る（採る案） | 8 回（`hash-object`・`read-tree`・`update-index`・`write-tree`・`commit-tree`・`update-ref`・利用者のインデックスへの `update-index`・`checkout-index`） | 用意した blob とモードがそのままコミットされ、利用者のステージを保つ |
| 移行の処理の一時のインデックスに、文書の反映も載せて 1 つのコミットにする | 移行と合わせて数回減る | 移行のコミットに文書の反映が混ざり、`check_migration_commits` の期待する中身との一致が成り立たなくなる |

採る案は、これまでより 6 回多い。ただし、増えるのは旧い形で承認した文書を反映するときだけで、1 つのスプリントで NDF を更新した後の最初の同期の 1 回に限られる。新しい形のまま承認した通常の同期は、これまでと同じ 2 回である。Git の部品は `commit_moves` と共用し、新しい書き方は足さない。正しさを保てる案の中で起動が最も少ないので、この案を採る。

移行のコミットだけを先に送る案も比べた。この案は、今の `outgoing_errors` を変えずに済む。一方で、移行を伴う同期のたびに push が 1 回増え、送り先の HEAD を読み直す確かめも 1 回増える。許可範囲を 2 つに分けても、移行のコミットの確かめは `commit_moves` と同じ関数を呼ぶだけで、同期の側に新しい規則は増えない。そのため 1 回で送る案を採る。

テストでは次を確かめる。

- 旧い形の HEAD で設計を承認し、その後に `migrate` で移行のコミット（相対リンクを直した 2 つ目のコミットを含む）を作った worktree から `units sync` を打つ。文書が新しい形のパスに反映され、移行で直した相対リンクが戻らず、push は 1 回である
- マージの基点に旧い形の文書があり、承認した HEAD だけがその本文を直した場合に、`base_conflict` で止まらず同期できる
- 承認した HEAD にある旧い形の補足の資料（`issue-<番号>-telemetry.md`）は送らない
- 新しい形のまま承認した N 件の文書の通常の同期で、文書の取り出しに使う Git の起動が N によらず 1 回で、本文の読み出しが 0 件である
- 記録に無いコミットが混ざった worktree では何も送らずに止まる
- 移行の後に旧いパスしか持たないコミットを送ろうとすると、写した同士が一致しても送らない。旧い形の承認済み HEAD が送り先に含まれていても、送り先の新しいパスに文書が無ければ「反映するものは無い」で終わらず反映する
- 承認した設計 PR で初めて足した旧い形の設計書（別のスプリントブランチの移行の記録の組に無い）を同期すると、その文書の相対リンクが新しい階層から同じファイルを指す
- 実行ビット付きの承認した文書と、パスごとの clean フィルターを持つリポジトリで、反映のコミットが承認したモードと変換した本文をそのまま持ち、送る前の照合を通る
- 承認した本文が移行だけでそろう場合（反映のコミットが 0 個）と、2 つの移行のコミットのうち 1 つ目だけが送り先に届いた場合に、打ち直しで残りを 1 回で送れる

- `tree_candidates`
  - 副作用: `git ls-tree` 1 回と `git cat-file` 1 回（今と同じ上限）
- `_History`
  - 副作用: 読むツリーの指定が番号の数だけ増えるが、すべて今の 1 回の `cat-file --batch` のセッションに入れる。`ls-tree` をコミットごとに起動しない（決定 3）
- `move_one`
  - 副作用: worktree の `issues/<番号>/` を `open_workdir(create=True)` で作る。メインディレクトリ側は今と同じく `open_workdir` で開く

`tree_candidates` の戻り値を変えるのは、警告を `lookup` まで運ぶためである。呼び出し元は `lookup` の中だけなので、変更の範囲は `requirements_docs.py` に収まる。

### 分岐の条件と結果

`_choose` は、旧い形を消したコミットが配置の変更かを次の表で決める。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_choose` | 旧い形を消したコミットの結果のツリーに、同じ番号の新しい形がある | 配置の変更。削除に数えない（新しい形を同じコミットで足したかは問わない） |
| `_choose` | 旧い形を消したコミットの結果のツリーに、同じ番号の新しい形が無い | 削除に数える |
| `_choose` | 新しい形を消したコミット | 削除に数える |
| `_choose` | 削除が 2 つ以上残る | 今と同じく履歴の上で最後の削除を採る |

- 繰り返しの終わる条件: 番号ごとの削除の数で終わる。今と変わらない
- 計算量の注意: 結果のツリーを見るために、削除のコミットごとに `<commit>:issues/<番号>` のツリーを読む。これは今の `_specs` が親のツリーを読むのと同じ `cat-file` のセッションに入れる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `worktree_candidates`・`design_files`・`_render` | `EntryUnsafe` | Issue のディレクトリがリンク、ほかの利用者が書き込める | `open_existing_subdir`・`check_unshared` | 止める | 今と同じ `precondition` | 読むだけ・書く前に止まるので後始末は無い。直して打ち直せる |
| `tree_candidates` | 両方の形がある | 移行で衝突して旧い形を残したコミット | `chosen_path` | 既定値で続ける（新しい形を採る） | 結果の `warnings` に旧い形のパス | 無し |
| `move_one` | 対応付けたパスに本文が無い | メインディレクトリで移行の前後が食い違う | 本文の読み出し | 止める | 今の `MoveStopped`（`precondition`） | 移送の段階の記録は今と同じなので、打ち直せる |
| `_History` | `<commit>:issues/<番号>` が `missing` を返し、同じバッチで読んだ `<commit>:issues` のツリーに `<番号>` のエントリが無い | 旧い形のコミットや、その Issue のディレクトリがまだ無いコミット（正常） | 同じ `cat-file --batch` のセッションで読んだ `<commit>:issues` のエントリ | 既定値で続ける（そのコミットの新しい形の候補は無いとして、旧い形の候補だけで選ぶ） | 無し | 無し |
| `_History` | `<commit>:issues` のツリーに `<番号>` のエントリがあるのに、そのオブジェクトが `missing` を返す | 部分クローンで欠けた・浅い履歴 | 同上 | 止める | 今と同じ `RequirementsError("precondition")` | 取得の後で打ち直せる |
| `Tree.listing` | Issue のディレクトリが通常のディレクトリでない（リンク・サブモジュール） | 手で置いた | モードの確かめ | 呼び出し元へ返す | 今の `UnitsFileError`（`invalid`） | 無し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Tree.listing` | 新しい形のコミットと作業場所の両方で `issues/5300/plan.md` が並ぶ | 番号を持たない直下の文書も並ぶ | Issue のディレクトリがリンクで `UnitsFileError` |
| `tree_candidates`・`lookup` | 旧い形だけのコミットを `--ref` で読む | 両方の形で新しい形と警告 | ツリーを読めない |
| `_History`・`_choose` | 旧い形で書き、`migrate` で移し、新しい形で本文を直し、確定仕様化で消した履歴から、消す直前の本文を返す | 前のコミットから新しい形があり、後で旧い形だけを消した履歴を削除に数えない。`requirements.md` を 2 つの番号が持つコミットで取り違えない | Git の子プロセスの数が、候補のコミットの数によらず今の上限に収まる |
| `release_docs`・`_results_documents` | 旧い形のコミットの SHA から当時の文書を読む。旧い形の設計本文と詳細設計書だけを持つ設計 PR のマージコミットから、設計の対象範囲を求められる | 両方の形のコミットで、`--ref`・ブランチの起点・リリースの記録が同じ本文 | — |
| `_History`（サブツリーの欠け） | 旧い形の要求仕様書しか無い履歴を読める（`<commit>:issues/<番号>` が無いのは正常） | — | `<commit>:issues` にエントリがあるのにオブジェクトが欠けた部分クローンで止まる |
| `_documents`・`_layout_view` | 更新の前に旧い形で承認した実装計画と設計を、移行の後の作業場所へ同期できる。移行で直した相対リンクが戻らない | 承認した HEAD に新旧の両方があれば新しい形を選ぶ。旧い形の基点の文書を移行した手元を独立した編集に数えない | 旧い形の補足の資料（`telemetry.md` など）を選ばない |
| `_last_step`・`move_one` | 旧い形で記録した後に `migrate` を打ち、`move-requirements` の打ち直しが移送済みで終わる | 移送の前にメインディレクトリを移しても初回の移送が通る | 対応付けたパスに本文が無くて止まる |
| `_design_numbers`・`_designs`・`gate_doc`・`_documents`・`requirements_of`・`design_files` | 新しい形から拾う | まとめた設計のどの番号でも拾う。`design-detail.md` を設計書に数えない（`design_paths`） | 詳細設計のパスを、旧い名前から `-design.md` を切り落として作る実装なら、このテストが失敗する（新しい形では `doc_path` で `design-detail.md` を作る） |

## 次の工程を決める処理

満たす決定: 決定 3（「だれが、いつ `migrate` を打つか」）、受け入れ条件 2

片付けの流れ（設計書の決定 5）: この節の `_complete`・`_cmd_cancel`・`_drive`（入口）は、流れの最後の完全な削除を呼ぶ。

1. `propose` が、人に聞く一覧を保存する。一覧の「行」は、ファイル 1 つである
2. `answer` が、その一覧への人の回答を工程の記録へ書く
3. `cleanup --list` が、承認された行のファイルを退避先へ移し、中身を一覧と照合する
4. スプリントを完了か中止にしたとき、`purge`（`cleanup --purge`）が、照合済みの行の退避先のファイルを完全に消す

分け方の理由: 計画を作る判定は `issues_decide.migration_plan` に置き、`run.py` はその結果を次の手へ変えるだけにする。`ndf progress next` と `work` が共有する `_drive` の中、`_compared_move` の後で `play_move` の前に置くので、どの再開の経路も通る（決定 3）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_migration_move` | `progress/run.py` | 新設 | `(d: Drive, v: View, m: Move) -> Optional[dict[str, Any]]` | 次の操作（`Move`）が工程を動かす操作（開始と `Action.RESUME`）であるときに、調べる作業場所の移行の計画を作り、`migrate` のコマンド・人への質問・止まりのどれかを結果として返す。返す物が無ければ警告を足して None を返す |
| `_drive` | `progress/run.py` | 変更 | 変えない | スプリントの工程の記録にチェックアウトの識別が無く、進捗の保存先がこのチェックアウトの既定の SQLite（`NDF_PROGRESS_DB` を設定していない）のときだけ、動かしているチェックアウトの識別（メインディレクトリの `.ndf/var/checkout-id` の無作為な値。パスは書かない）を書き足す（`propose` の照合に使う。この変更より前に作ったスプリントのため）。共有の PostgreSQL では元のチェックアウトを示す記録が無いので書き足さない。worktree のパスとブランチ名は別のホストの clone でも同じになりうるので、根拠にしない（設計書の決定 5 の「人に聞くこと」）。`_compared_move` の後、`play_move` の前に `_migration_move` を呼び、結果があればそれを返す |
| `_complete` | `progress/run.py` | 変更 | 変えない | 事象 `completed` を書いた後に、そのスプリントについて `issues_cmd.purge(st, main_dir, hub, machine_id)` を同期で呼び、`include_retries=True` を渡す。`purge` は、そのスプリントの一覧に加えて、既に完了か中止になったほかのスプリントの一覧のうち、一時的に確かめられなかった照合済みの行（今の承認を持つもの）が残る一覧も扱う（設計書の決定 5 の「契機と、処理を呼ぶ箇所」）。`purge` が止まってもスプリントの完了は取り消さず、打ち直しのコマンドを結果の `next` に入れる（完了したスプリントの `next` はほかの操作に使わない）。退避先に残した行は `warnings` に載せる |
| `_cmd_cancel` | `progress/command.py` | 変更 | 変えない | 事象 `cancelled` を書いた後に、同じく `issues_cmd.purge` を `include_retries=True` で同期で呼ぶ。止まったときと残した行の扱いは `_complete` と同じ。そのステートマシンを契機にした一覧が無ければ、一覧のディレクトリを 1 回読むだけで終わる |
| `_drive`（入口） | `progress/run.py` | 変更 | 変えない | 最初に `issues_cmd.take_purge_report(main_dir)` で、前に背景で起動した `purge` が残した結果（`.ndf/var/issues-purge-reports/` のファイル）を読み、文字列にした行を `warnings` に載せる。読んだファイルは、`next`・`work` の出力の入口（`progress/command.py`）で、`result.emit` が元の結果を出したことと標準出力の `flush` が例外なく終わったことを確かめた後に、`issues_cmd.drop_purge_reports` で消す。このため `result.emit` に、元の結果を出したか（形の誤りで代わりの `stopped` を出していないか）を呼び手が知る手段と、出した後の `flush` を足す。次に `issues_cmd.due_lists(st, main_dir)` で、続きの必要な一覧を手元のファイルと工程の記録だけから選ぶ。あれば、一覧の置き場のロック（`.ndf/var/issues-lists/lock`。`flock`）を `timeout=0` で取る。取れたら、ロックを放さずに、その記述子を `pass_fds` で子へ引き継いで `ndf records issues cleanup --purge --due --report-file --lock-fd <番号>` を背景で 1 つだけ起動し、起動の後に親の記述子を閉じて、待たずに今の工程を進める。起動では、子の標準入力・標準出力・標準エラーを `subprocess.DEVNULL` に向け、`start_new_session=True` にし、`close_fds=True` で引き継ぐ記述子をロックの 1 つだけにする。`next`・`work` の標準出力を子が持つと、パイプ越しに結果を読む呼び手が、子が終わるまで EOF を受け取れないためである。子の結果は報告のファイルだけで渡し、親は子の終了を待たない。子は引き継いだ記述子でロックを持ったまま処理し、終われば閉じる。起動に失敗したら親が記述子を閉じてロックを放す。取れなければ、前の処理が動いているか別の入口が起動の途中なので起動しない。テストでは、子のプロセスを起動する関数を代役にして、2 つの入口が続けて通ったときに起動が 1 回だけで、起動に失敗した後は次の入口がロックを取れることを確かめる。起動したことと打ち直しのコマンドは `warnings` にだけ載せ、今のスプリントの `next` は変えない |

- `_migration_move`
  - 事前条件: `v` は `_compared_move` が照らした後の記録
  - 事後条件: 返す結果は次の表のどれか。None を返すときに「承認待ち」か「移せない」があれば、`d.warnings` に質問か理由が入っている
  - 副作用: まず `issues_cmd.needs_scan` で、作業場所の移行の記録・`issues/` の直下の名前・用語集の参照・`.ndf/glossary.json` の対象パスだけを読む。必要なときだけ `issues_cmd.scan`（`git ls-files` と旧い形のファイルの SHA-256）を読む。GitHub を読まない。ファイルを書かない

### 分岐の条件と結果

表は上から見て、最初に当たった行で決める。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_migration_move` | 次の操作が工程を動かす操作（開始・`Action.RESUME`）でない | None（調べない） |
| `_migration_move` | `needs_scan` が「何も無い」を返す | None（`scan` を呼ばない） |
| `_migration_move` | 作業場所に段階が `done` でない移行の記録がある | `ok` の結果で、`next` に続きの `migrate`（記録に `with_settings` があればそれも）を入れる。新しい候補は調べない。記録の `with_settings` は承認の代わりにならず、追跡していない設定は続きの `migrate` が書く直前に承認と SHA-256 を確かめ直す（`migrate` の「追跡していない `.ndf/glossary.json` の書き換え」） |
| `_migration_move` | 「承認待ち」か「移せない」に、スプリントの工程が読む文書（スプリントの Issue の番号を名前に持ち、移した後の名前が `issue_docs` の種類の表にあるもの）がある。表に無い名前（`telemetry.md` など）は、スプリントの番号を持っていてもこの行に当てず、下の 2 行で扱う | `stopped`（`needs_human`）。承認待ちなら `items` に一覧と `next` に `propose` と `answer` のコマンド。移せないならファイルと理由 |
| `_migration_move` | 計画に「すぐ移せる」がある | `ok` の結果で、`next` に `ndf records issues migrate --root <作業場所>` を入れる。計画の設定の行が「すぐ移せる」ときだけ `--with-settings` を付ける。ほかの Issue の承認待ちは `d.warnings` に質問として足す |
| `_migration_move` | 「承認待ち」がある（ほかの Issue のファイル・設定・書き先だけ） | None。人への質問と `propose` のコマンドを `d.warnings` へ足し、次の工程へ進む |
| `_migration_move` | 「移せない」だけ | None。理由を `d.warnings` へ |
| `_migration_move` | 何も無い | None |

調べる作業場所は、スプリントの文脈に worktree のパスがあればその worktree、無ければ `d.cwd` のメインディレクトリである（決定 3）。工程を動かす操作のときだけ調べる。1 回の `_drive` では次の操作を決める処理が最大で工程の数の 3 倍ほど繰り返されるので、`needs_scan` と `scan` の結果は `Drive` に作業場所ごとに持ち、同じ `_drive` の中では作業場所を読み直さない。`migrate` を返した後は `_drive` を抜けるので、移行の後の作業場所は次の起動で読み直す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_migration_move` | 作業場所を読めない | worktree が消えた・権限 | `issues_cmd.scan` | 既定値で続ける（警告を足して None） | `warnings` に理由 | 次の `next` で打ち直す |
| `_migration_move` | `git ls-files` が失敗 | Git の誤り | `issues_cmd.scan` | 同上 | 同上 | 同上 |

読めないときに工程を止めないのは、決定 4 の「別の Issue の文書や一時的な失敗のために新しいスプリントを止めない」と同じ理由である。スプリント自身の要求仕様書を読めなければ、次の工程が今と同じ止まり方をする。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_migration_move` | `Drive.warn`・`result.stopped`・`_cmd` | `run.py` を読んだ | 使う。警告と結果の組み立ては今の関数で行い、計画は `issues_decide.migration_plan`、走査は `issues_cmd.needs_scan` と `scan` を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_complete`・`_cmd_cancel`・`_drive`（入口） | 完了と中止の後に、そのスプリントを契機にした退避先の文書が消え、一覧のファイルが片付く。退避先に残した行が呼び出し元の `warnings` に載る | 完了・中止の事象を書いた直後に止めた後、どのスプリントの `next`・`work` でも入口が背景で削除を起動し、今の工程の結果は待たずに返る。一覧のファイルが無いか、保全・保留・一時的に確かめられずに試みた行しか残らなければ、背景の起動も GitHub の照会もしない | 削除の処理が止まっても完了・中止は取り消されず、`next` に同じスプリントの打ち直しのコマンドが入る。`_drive` では打ち直しのコマンドが `warnings` に入り、今のスプリントの `next` は変わらない |
| `_migration_move` | すぐ移せるものがあると `migrate` を返す。`next` と `work` の両方で通る。設計や実装の工程が動作中・失敗の状態で旧い形へ戻した作業場所から、`next` と `work` が続きの前に `migrate` を返す | 移せないものだけなら警告を付けて次の工程。ほかの Issue の承認待ちだけなら質問を警告に足して次の工程。`migrate` を返し続けない。段階が `built` の移行の記録があれば続きの `migrate` を先に返す。追跡していない設定が承認待ちなら `--with-settings` を付けない。旧い形の名前が無い作業場所では `git ls-files` を起動せず本文を読まない | スプリントの Issue のファイルが承認待ちで止まる。作業場所を読めなくても工程は止まらない |

## issues_decide

満たす決定: 決定 3・4・5、受け入れ条件 10・11・12・13

分け方の理由: ファイルと GitHub に触れない判定だけを置く（設計書の構成要素の表）。`check`・`migrate`・`cleanup` と次の工程を決める処理が同じ関数を呼ぶので、判定が 1 か所に収まる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `issue_dirs` | `domains/records/issues_decide.py` | 新設 | `(files: Sequence[FileSeen]) -> list[IssueDir]` | 走査したファイルを Issue のディレクトリごとにまとめる。ファイルを持たないディレクトリは含めない |
| `stale_items` | `domains/records/issues_decide.py` | 新設 | `(dirs: Sequence[IssueDir], closed: Mapping[int, bool], unread: frozenset[int], root: Optional[str]) -> list[dict[str, Any]]` | 名前のすべての番号が閉じたディレクトリを `stale_docs`、読めなかった番号を持つディレクトリを `unreadable` の行にする |
| `legacy_items` | `domains/records/issues_decide.py` | 新設 | `(files: Sequence[FileSeen], refs: Sequence[GlossaryRef], root: Optional[str]) -> list[dict[str, Any]]` | 旧い形のファイルを `legacy_layout`、用語集の旧い形の参照を `legacy_reference` の行にする |
| `verdict` | `domains/records/issues_decide.py` | 新設 | `(items: Sequence[Mapping[str, Any]], unread: frozenset[int]) -> tuple[str, Optional[str]]` | 設計書の「`status` と `cause.kind`」の表を上から見て（状態, 停止理由）を返す |
| `migration_plan` | `domains/records/issues_decide.py` | 新設 | `(seen: Scan, approved: Mapping[str, str], records: Sequence[MoveRecord], where: str, *, settings_gate: bool, unmovable: Mapping[str, str]) -> MigrationPlan` | 旧い形のファイル・参照・設定と、参照の書き先を「すぐ移せる」「承認待ち」「移せない」に分ける |
| `ref_rewrites` | `domains/records/issues_decide.py` | 新設 | `(refs: Sequence[GlossaryRef], pairs: Sequence[MoveRecord], present: Mapping[str, str]) -> dict[str, str]` | 移し元と移し先の組があり、判定する時点の移し先の SHA-256（`present`）が組の SHA-256 と同じ参照だけを、語 → 新しいパスで返す。`present` を作る段階は呼び出し側が決める（下の表） |
| `migrate_resume` | `domains/records/issues_decide.py` | 新設 | `(stage: Optional[str], branch: str, record: Optional[MigrateRecord]) -> tuple[str, ...]` | `branch` は、ブランチが今指しているコミットの SHA である。記録の段階と、`branch` が記録の元の `HEAD`・作ったコミット・どちらでもないのどれに当たるかから、行う手順（`build`・`branch`・`index`・`worktree`）か止まり（`moved_branch`）を返す |
| `cleanup_resume` | `domains/records/issues_decide.py` | 新設 | `(origin: Optional[FileId], quarantine: Optional[FileId]) -> str` | 「退避前」の行の続け方（`move`・`preserve`・`verify`・`verify_keep_origin`・`missing`）を返す。`FileId` はデバイス・i ノードの番号・リンクの数 |
| `link_rewrites` | `domains/records/issues_decide.py` | 新設 | `(docs: Mapping[str, bytes], pairs: Sequence[tuple[str, str]], existing: Collection[str]) -> dict[str, bytes]` | 移動の組から、Markdown の相対リンクの書き換えを決め、書き換えたファイルのパスと後の本文を返す。移した文書の中のリンクは移す前のパスを起点に解決して移した後のパスからの相対パスに直し、ほかの文書から移す前のパスを指すリンクは移した後のパスへ向ける。指し先が `existing`（ツリーにあるパス）に無いリンク・URL・アンカーだけのリンクは書き換えない |
| `candidate_condition` | `domains/records/issues_decide.py` | 新設 | `(path: str) -> str` | 片付けの行の候補の条件をパスだけから決める。`dir_numbers` か `legacy_parts` が番号を返せば `closed_with_destination`、どちらも空なら `destination_only`。呼び手の指定は受けない |
| `purge_rows` | `domains/records/issues_decide.py` | 新設 | `(rows: Sequence[QuarantineRow], approval: Optional[Approval], checked: Mapping[int, str]) -> PurgePlan` | 消してよい行・保留にする行・照合済みのまま残す行を分ける。対象は「照合済み」と、名前が残る「削除中」の行で、今の承認があるものだけ。`checked` は行ごとの確かめ直しの結果（`ok`・`broken`・`unknown`）で、`ok` は消す、`broken` は保留、`unknown` は照合済みのまま残して試みたことを記録する。条件の名前ごとに確かめる中身（`closed_with_destination` は開閉と行き先、`destination_only` は行き先だけ）は呼び出し側が決める |
| `refusal_key` | `domains/records/issues_decide.py` | 新設 | `(secret: bytes, repo: str, root: str, operation: str, path: str, sha256: str) -> str` | 組を決まった順に並べた文字列の HMAC-SHA256（拒否の鍵）を返す。`secret` はメインディレクトリの `.ndf/var/issues-refusal.key` の値で、呼び出し側（`issues_cmd`）が読む。進捗の保存先には、組でなくこの鍵だけを書く（設計書の決定 5） |
| `refused` | `domains/records/issues_decide.py` | 新設 | `(refusals: Collection[str], key: str) -> bool` | 今見つけたファイルの拒否の鍵が、記録した拒否の鍵にあるかを返す |
| `approval` | `domains/records/issues_decide.py` | 新設 | `(answers: Sequence[Answer], listed: ListRecord, list_sha256: str) -> Optional[Approval]` | 一覧の識別子への回答のうち、経路（`via` が `chat`・`lane`、`lane` なら `answer_id` あり）を持ち、回答の SHA-256（質問に添えた値）が `list_sha256`（一覧のファイルから求め直した値）と同じものの最新を返す。最新が拒否なら None |
| `resent` | `domains/records/issues_decide.py` | 新設 | `(answers: Sequence[Answer], new: Answer) -> Optional[Answer]` | 同じ一覧に、同じ回答と同じ経路（`via`・`answer_id`）の事象が既にあればそれを返す。`answer` は返った事象の番号を返し、何も書かない |
| `list_disposal` | `domains/records/issues_decide.py` | 新設 | `(listed: ListRecord, rows: Sequence[QuarantineRow], held: Collection[str], journal: Mapping[str, str], recorded: bool) -> str` | スプリントを完了か中止にした後の一覧の扱い（`remove`・`keep`）を、設計書の決定 5 の「一覧のファイルを残す期間」の表で返す。`held` は退避先に文書が残っている行のパスで、1 つでもあれば `keep`。「削除中」まで進んだ行が無ければ、削除の記録を求めずに `remove`。進んだ行があれば、行ごとの手元の記録（`journal`）と進捗の記録（`recorded`）がそろうまで `keep`。最新の回答は判定に使わない |
| `purge_resume` | `domains/records/issues_decide.py` | 新設 | `(journal: Optional[str], quarantine: Optional[FileId], purging: Optional[FileId]) -> str` | 「削除中」の行の続け方（`mark_purged`・`unconfirmed`・`recheck`・`rename`・`preserve`・`missing`）を、手元の記録の最後の種類と 2 つの名前の有無から、設計書の決定 5 の再開の表で返す。手元の記録を先に見る |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `stale_items` | ディレクトリの番号のどれかが `unread` | `unreadable`（ほかの番号が閉じていても `stale_docs` にしない） |
| `stale_items` | 番号がすべて読めて、すべて閉じている | `stale_docs`。`entries` はファイルごとの `{path, tracked, glossary_terms}` |
| `stale_items` | 番号のどれかが開いている | 行にしない |
| `verdict` | `unread` が空でない | （`stopped`, `github`） |
| `verdict` | `items` が 1 行以上 | （`stopped`, `check_failed`） |
| `verdict` | それ以外 | （`ok`, None） |
| `migration_plan` | `HEAD` にあるファイルで、`where` が worktree で、移し先が空 | すぐ移せる（インデックスに無ければ、ステージした削除として残す） |
| `migration_plan` | `HEAD` にあるファイルで、`where` がメインディレクトリ | 行にしない（決定 3 の表の 3 行目。動かさない） |
| `migration_plan` | `unmovable` にあるファイル（前の `migrate` が、上書きしない名前の変更を使えずに `noreplace_unsupported` で残したもの） | 移せない（理由は `noreplace_unsupported`）。工程が読む文書なら次の工程を決める処理が止まり、補足の資料なら `warnings` に載せて工程を進める（設計書の決定 3 の 1 と 4）。同じ環境で `migrate` を返し続けない |
| `migration_plan` | `HEAD` に無く、インデックスにある（ステージした追加）か、どこにも追跡されていないファイルで、承認済みの一覧にあり、元の SHA-256 が同じで、今の移動の組で `link_rewrites` を当てた本文の SHA-256 が一覧の「リンクを直した後」と同じ。ステージした追加では、インデックスの版と作業ツリーの版の両方が、一覧の行のそれぞれの値（`index_before`・`index_after`・`before`・`after`）と合う | すぐ移せる |
| `migration_plan` | 同上で、承認済みの一覧に無いか、元の SHA-256 が違うか、リンクを直した後の SHA-256 が違う（承認の後にほかの文書の移し先が衝突などで変わった） | 承認待ち（今の組で作り直した一覧で聞き直す） |
| `migration_plan` | `migrated_path` が None、または移し先にファイルがある | 移せない（理由は `undetermined` か `conflict`） |
| `migration_plan` | 用語集の参照で、`ref_rewrites` が新しいパスを返し、書き先が追跡されている | すぐ移せる。返さなければ移せない（理由は `unrecorded`） |
| `migration_plan` | 用語集の参照で、`ref_rewrites` が新しいパスを返し、書き先（正本・生成先）が追跡されていない | 承認済みの一覧にあり書き先の SHA-256 が同じならすぐ移せる。無ければ承認待ち |
| `migration_plan` | 設定 `.ndf/glossary.json` の対象パスが旧い形の glob と一致し、設定が追跡されていて、`settings_gate` が真 | 設定の行をすぐ移せる |
| `migration_plan` | 同上で、設定が追跡されていないか、`settings_gate` が偽 | 承認済みの一覧（操作 `settings`）にあり、設定の SHA-256 が一覧の「書き換える前」と同じならすぐ移せる（`--with-settings` を返す）。追跡の有無で条件を変えない。追跡している設定では、書き換える版（`HEAD`・インデックス・作業ツリー）ごとに照らす（`migrate` の「追跡している設定の個別の承認」）。無ければ承認待ち |
| `migrate_resume` | 記録が無い | `build`・`branch`・`index`・`worktree` |
| `migrate_resume` | ブランチが記録の元の `HEAD` を指し、段階が `branched` より前 | `build`・`branch`・`index`・`worktree`（作り直す） |
| `migrate_resume` | ブランチが記録の作ったコミットを指し、段階が `branched` より前 | `index`・`worktree`（ブランチを進めた後、記録を書く前に止まった） |
| `migrate_resume` | ブランチが作ったコミットを指し、ブランチ済み | `index`・`worktree` |
| `migrate_resume` | ブランチが作ったコミットを指し、インデックス済み | `worktree` |
| `migrate_resume` | 完了 | 空 |
| `migrate_resume` | 段階が `rolling_back`（ブランチは作ったコミットか元の `HEAD`） | `rollback`（戻し済みの組を飛ばして続ける。戻せない組があれば止まる） |
| `migrate_resume` | 段階が `rolling_back` より前で、ブランチがどちらも指さない | `moved_branch`（止まる） |
| `cleanup_resume` | 元あり・退避先なし | `move`（実行の条件を確かめ直してから） |
| `cleanup_resume` | 元なし・退避先あり | `verify` |
| `cleanup_resume` | 元あり・退避先あり・デバイスと i ノードの番号が同じ | `preserve`（原子的な名前の変更だけで移すので NDF の操作では起きない。どちらも消さずに保全する） |
| `cleanup_resume` | 元あり・退避先あり・別のファイル | `verify_keep_origin`（元のファイルは移さない） |
| `cleanup_resume` | 元なし・退避先なし | `missing` |

`ref_rewrites` に渡す `present` は、判定する段階で次のように作る。

| 場面 | `present` の作り方 |
| --- | --- |
| 初回の、`HEAD` にあるファイル（`commit_moves` の中） | `R100` を確かめた 1 つ目のコミットのツリーから、移し先の blob を読んで求めた SHA-256。ファイルはまだ動いていない |
| 追跡していないファイルとステージした追加 | `apply_moves` で作業ツリーへ移した後の、移し先のファイルの SHA-256 |
| 打ち直し | 移行の記録の組と、作業ツリーの移し先のファイルの今の SHA-256 |

- 計算量の注意: どの関数も、渡した行の数に比例する。GitHub とファイルを読まない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `FileSeen` | 型（`path`・`in_head`・`in_index`・`in_worktree`・`sha256`・`glossary_terms`。`tracked` は `in_index` から求める。`sha256` は旧い形のファイルだけ読み、ほかは None） | `issues_decide.py` | — |
| `ListRecord` | 型（`list_id`・`operation`・`root`・`repo`（GitHub の owner と名前。完全な削除の前の確かめ直しに使う）・`machine_id`・`purge_trigger`・`rows`。行は `{path, target, sha256, condition, destination, destination_version, before, after, index_before, index_after}`。`index_before`・`index_after` はステージした追加のインデックスの版の元とリンクを直した後の SHA-256 で、作業ツリーの版の `before`・`after` と別に持つ（部分ステージで本文が違うため）。`destination_version` は行き先の版（確定仕様のパスなら `{commit, blob}`、Issue・PR の URL なら `{body_sha256}`）。一覧のファイルの SHA-256 は持たず、読んだファイルから求める） | `issues_decide.py` | — |
| `Answer` | 型（`list_id`・`list_sha256`（質問に添えた一覧のファイルの SHA-256）・`value`・`by`・`via`・`answer_id`・`seq`） | `issues_decide.py` | — |
| `IssueDir` | 型（`path`・`numbers`・`entries`） |
| `PurgePlan` | 型（`delete`・`held`・`unknown`。`purge_rows` が分けた行） | `issues_decide.py` | — |
| `GlossaryRef` | 型（`term`・`path`。用語集の `pending_source`） | `issues_decide.py` | — |
| `MoveRecord` | 型（`source`・`target`・`sha256`） | `issues_decide.py` | — |
| `Scan` | 型（`files`・`refs`・`existing`。1 つの作業場所の走査の結果） | `issues_decide.py` | — |
| `MigrationPlan` | 型（`ready`・`awaiting`・`blocked`。行は `{path, target, tracked, sha256, reason}`） | `issues_decide.py` | — |
| `QuarantineRow` | 型（`list_id`・`index`（一覧の行の番号。`list_id` との組を削除の記録の識別子にする）・`path`・`sha256`・`quarantine`・`purge_name`・`state`・`file_id`。`file_id` は照合したときのデバイスと i ノードの番号。`purge_name` は「削除中」にするときに決めた削除用の名前） | `issues_decide.py` | — |
| `CATEGORIES` | 定数 | `issues_decide.py` | `legacy_layout`・`legacy_reference`・`stale_docs`・`unreadable`・`moved`・`left`・`quarantined`・`restored`・`preserved`・`held`・`missing`・`skipped`・`purged` |
| `MIGRATE_STAGES` | 定数 | `issues_decide.py` | `built`・`branched`・`indexed`・`rolling_back`・`done` |
| `QUARANTINE_STATES` | 定数 | `issues_decide.py` | `pending`（退避前）・`verified`（照合済み）・`restored`（復元済み）・`preserved`（衝突で保全）・`missing`（見つからない）・`purging`（削除中）・`held`（保留）・`purged` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `issue_dirs`・`stale_items`・`legacy_items`・`verdict` | `records.close_decide`・`cleanup_stage`（閉じる課題の判定） | `grep -rn "closed\|state" plugins/ndf/src/ndf/domains/records/*_decide.py` | 使えない。PR から閉じる課題を読む判定で、ディレクトリと番号の開閉の判定ではない |
| `migration_plan`・`ref_rewrites` | `spec_decide.plan_glossary`（用語の保存元の付け替え） | `spec_decide.py` を読んだ | 付け替えの適用（`apply_plan`）だけを使う。どの参照を書き換えるかの判定は移行の記録で決まるので新設する |
| `migrate_resume`・`cleanup_resume` | `requirements_stage` の移送の段階（`MoveStep`） | `requirements_stage.py` を読んだ | 使えない。移送の事象に結び付いた段階で、移行と片付けの段階と違う |
| `purge_rows`・`purge_resume`・`due_lists`・`refusal_key`・`refused`・`resent`・`list_disposal` | 無し | `grep -rn "purge\|refus" plugins/ndf/src/ndf/domains/records` | 新設する |

`category` の値は結果 JSON に出るので、`records.result.schema.json` の列挙と同じ値にする。値の正本はスキーマで、`issues_decide.py` はスキーマから読む（`contracts.load_as`）。2 か所に同じ列挙を持たないためである。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `issue_dirs` | Issue のディレクトリごとにまとめる | ファイルの無いディレクトリを含めない。番号の無いディレクトリを含めない | — |
| `legacy_items` | 旧い形のファイルと参照の行 | 番号を持たない直下の文書を行にしない | — |
| `stale_items` | 全部閉じたディレクトリを返す。追跡の有無が混ざったディレクトリで `entries` がファイルごとの `tracked` を返す | 1 つでも開いていれば返さない（受け入れ条件 13） | 一部の番号を読めないとき、読めた分の `stale_docs` と読めなかった分の `unreadable` を一緒に返す |
| `verdict` | `ok` | 旧い形だけで `check_failed` | 読めない番号で `github`。`ok` を返さない |
| `migration_plan` | 3 つの分類 | メインディレクトリの追跡しているファイルを動かさない。ステージした追加は承認待ち、ステージした削除はすぐ移せる。追跡していない設定と書き先は承認待ち。追跡している設定も `settings_gate` が偽なら承認待ちで、`migrate --with-settings` を返さない。`unmovable` のファイルは移せない。承認の後に移し先の組が変わり、リンクを直した後の SHA-256 が一覧と違うファイルは承認待ち | 行き先が決まらない要求仕様書は移せない |
| `ref_rewrites` | 1 つ目のコミットのツリーの blob から作った `present` で、初回の参照を書き換える | 旧いパスが無く新しいパスがあるだけでは書き換えない | 記録と中身が違う |
| `migrate_resume`・`cleanup_resume` | 表の各行 | 完了で空。ブランチが作ったコミットを指し記録が `built` のとき `index` から | ブランチが記録のどちらも指さないと止まる |
| `purge_rows` | 照合済みで承認に合い、確かめ直しが `ok` の行を消す | 名前が残る「削除中」の行にも今の承認と条件を当てる。`destination_only` の行は開閉を見ない | 承認の後の拒否・承認の無い行は対象にしない。`broken` は保留、`unknown` は照合済みのまま残す。退避前・衝突で保全・保留・復元済みの行は対象にしない |
| `approval` | 経路を持つ最新の承認 | 承認の後の拒否で None | `--by human` でも経路が無ければ None。一覧のファイルを書き換えた後は、ファイルの中の値を合わせても、回答の SHA-256 と合わずに None |
| `resent` | 同じ回答と経路の再送を返す | 承認・拒否の後に元の承認と同じ経路の承認が来ても、それを返して書き足させない | 別の `answer_id` は再送でない |
| `list_disposal` | 退避先に文書が無く記録がそろった一覧と、移行・設定の一覧は `remove` | 「削除中」まで進んだ行が無い未回答・拒否の一覧は、承認の番号が無くても `remove`。承認の後に復元済み・見つからないで終わり、その後に拒否された一覧も `remove` | 「衝突で保全」「保留」、照合済みのまま残した行があれば `keep`。手元の記録か進捗の記録が欠けていれば `keep` |
| `purge_resume` | 表の各行 | `done` があれば `mark_purged`。`planned` だけで両方の名前が無ければ `unconfirmed` | 手元の記録が無く両方の名前が無ければ `missing`。両方が別のファイルなら `preserve` |
| `link_rewrites` | 移した `issues/5300/requirements.md` の `README.md`・`../plugins/ndf/src/ndf/progress/requirements_stage.py` へのリンクが、移す前と同じファイルを指す。ほかの文書から `issue-5300-requirements.md` を指すリンクが新しいパスを指す | 指し先も同じ移行で移るリンクは移した後の指し先を指す | URL・アンカーだけのリンク・移す前から壊れているリンクは書き換えない |
| `candidate_condition` | `issues/5300/design.md` と `issues/issue-5300-design.md` は `closed_with_destination` | `issues/ai-dev-guideline/x.md`・`issues/execution-plan-issue-1574.md` は `destination_only` | 作業中の Issue の文書は、呼び手が何を望んでも `closed_with_destination` になり、Issue が開いていれば退避されない |
| `refusal_key`・`refused` | 同じ組と同じ秘密の値で真 | 別の作業場所の同じファイルで偽。鍵の文字列にパスが現れない。秘密の値を知らなければ、パスと本文の候補から同じ鍵を作れない | 中身が変われば偽。秘密の値が変われば偽（もう一度聞く） |

## issues_cmd

満たす決定: 決定 3・4・5・7、受け入れ条件 1・10・11・12

分け方の理由: ファイル・Git・GitHub・進捗の保存先を読み書きする処理をここに集め、判定は `issues_decide` に渡す。`migrate` のコミットを作る関数（`commit_moves`）と、利用者のインデックスと作業ツリーを動かす関数（`apply_moves`）を分ける。設計書の決定 3 の「移行のコミットの作り方」の手順のうち、コミットを作る 1〜3 と、ブランチ・インデックス・作業ツリーを動かす 5〜7 の間（手順 4）で移行の進み具合の記録を書き、再開の境にするためである。上書きしない移動（`rename_noreplace`）は `migrate` と `cleanup` の両方で使うので 1 つにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `needs_scan` | `domains/records/issues_cmd.py` | 新設 | `(root: Path) -> NeedsScan` | 作業場所の終わっていない移行の記録、`issues/` の直下の名前（旧い形に当たるか）、用語集の旧い形の参照、`.ndf/glossary.json` の対象パス（`check.paths`）の旧い形の glob だけを読み、`scan` が必要か、続きの `migrate` が必要かを返す。Git を起動せず、文書の本文を読まない |
| `scan` | `domains/records/issues_cmd.py` | 新設 | `(root: Path, *, digests: bool, head: bool) -> issues_decide.Scan` | 作業場所の `issues/` の直下と Issue のディレクトリのファイル、`git ls-files -s -z -- issues`（インデックス）の追跡の有無、用語集の `pending_source`、`.ndf/glossary.json` の対象パスを読む。`head` のときだけ `git ls-tree -r -z HEAD -- issues`（`HEAD`）も読む。`HEAD` の情報は移行の分類（`HEAD` とインデックスの組み合わせ）にだけ使うので、`check` は `head=False` で呼び、追跡の有無をインデックスから決める。移行の計画を作る `migrate` と `_migration_move` は `head=True` で呼ぶ。`digests` のとき、旧い形のファイルだけの SHA-256 を読む |
| `due_lists` | `domains/records/issues_cmd.py` | 新設 | `(st: store.Store, main_dir: Path) -> list[str]` | 続きの必要な一覧があるスプリントの識別子を返す。一覧のファイル・退避の記録・手元の記録と、契機のスプリントの状態と回答の事象だけを読み、GitHub と Git を読まない。選ぶのは、`purge` が進められる行か片付けがある一覧だけである（今の承認を持つ未試行の照合済みの行・削除中の行・手元の記録と進捗の記録がそろっていない行や一覧・`list_disposal` が `remove` を返すのに一覧のファイルか退避の記録が残る一覧・「未通知」の印が残る行がある一覧）。今の承認の無い照合済みの行（承認の後に拒否された行）と、`list_disposal` が `keep` を返しほかに当たらない一覧は選ばない |
| `take_purge_report` | `domains/records/issues_cmd.py` | 新設 | `(main_dir: Path) -> tuple[list[str], list[Path]]` | 背景で起動した `purge` が 1 回の実行ごとに書いた結果のファイル（`.ndf/var/issues-purge-reports/<識別子>.json`、`0600`）を読む。ファイルは、退避先に残した行と見つからなかった行（`items`）に加え、途中で止まったときの状態・`cause`・止まったスプリント・打ち直しのコマンド（スプリントが決まれば `cleanup --purge --machine <ID>`、決まらなければ `cleanup --purge --due`）を持つ。行ごとに、元のパス・退避先のパス・理由・元へ戻す手順を 1 つの文字列にまとめ、止まった記録があれば理由と打ち直しのコマンドも 1 つの文字列にして返す（共通の `result.schema.json` は `warnings` の要素に文字列を求めるため）。読んだファイルのパスも返し、ここでは消さない。ファイルが無ければ空を返す。返した文字列は `next`・`work` の結果 JSON（手元の出力）の `warnings` にだけ載せ、進捗の保存先の事象には書かない |
| `drop_purge_reports` | `domains/records/issues_cmd.py` | 新設 | `(paths: Sequence[Path]) -> None` | `next`・`work` の出力の入口が、`result.emit` が元の結果を出したことと標準出力の `flush` が例外なく終わったことを確かめた後に、その結果の `warnings` に実際に載せた文字列の元のファイルだけを消す。形の誤りで代わりの結果を出したとき、パイプ先が切れたとき、出力の前に止まったときはファイルを残し、次の起動で改めて届ける。書き手は毎回新しいファイルを名前の変更で置くので、読んだ後に足されたファイルは消さない |
| `issue_states` | `domains/records/issues_cmd.py` | 新設 | `(hub: GitHub, numbers: Iterable[int]) -> tuple[dict[int, bool], frozenset[int]]` | 番号ごとの閉じているかを `aliased_partial` 1 回で読み、読めなかった番号を返す |
| `check` | `domains/records/issues_cmd.py` | 新設 | `(roots: Sequence[Path], hub: Callable[[Path], GitHub]) -> dict[str, Any]` | 作業場所ごとに `scan` し、作業場所ごとの GitHub のリポジトリ（`hub(root)` の owner と名前）でまとめる。リポジトリごとに番号を重複なく集めて `issue_states` を 1 回ずつ呼び、結果をそのリポジトリの作業場所の行にだけ当てる。行と `verdict` から結果 JSON を作る |
| `propose` | `domains/records/issues_cmd.py` | 新設 | `(st: store.Store, root: Path, op: str, paths: Sequence[str], destinations: Mapping[str, str], versions: Mapping[str, str], *, machine: Optional[str], machine_env: Optional[str], main_dir: Path) -> dict[str, Any]` | 移行と設定は移行の計画から、片付けは渡した行（`paths` と `destinations`）から、承認が必要な行の一覧（`ListRecord`）を作る。同じ依頼の打ち直しなら前の一覧を返し、そうでなければ識別子を新しく発行して、メインディレクトリの追跡しない `.ndf/var/issues-lists/<一覧の識別子>.json` に保存する。結果に識別子と一覧のファイルの SHA-256 を返す。片付けの行の候補の条件は、呼び手から受けず `issues_decide.candidate_condition` がパスから決める（Issue の番号を持てば `closed_with_destination`、持たなければ `destination_only`）。片付けの行には、行き先の版（確定仕様のパスなら AI が確かめたときの既定のブランチのコミットとそのパスの blob の SHA、Issue・PR の URL なら本文の SHA-256）も記録する。記録するのは、AI が中身を確かめたときに読んで `versions`（`--destination-version`。書式は設計書の決定 5 の「行き先の版の渡し方」）で渡した版である。`propose` は、確定仕様なら渡されたコミットが既定のブランチの履歴にあり、そのコミットでのパスの blob が渡された blob と同じことと、今の既定のブランチの同じパスの blob が渡された blob と同じことを確かめる（先端が進んでいても、そのパスの blob が同じなら受け付ける）。Issue・PR なら今の本文の SHA-256 と照らす。合わなければ保存せずに `invalid` を返す。行き先の Issue・PR の URL の owner と名前が一覧のリポジトリ（`root` の GitHub のリポジトリ）と違うときも、保存せずに `invalid` を返す（設計書の決定 5 の一覧の「行き先」）。片付けの一覧には、完全に削除する契機（`machine_id` のスプリントと、契機の種類）を入れる。契機のスプリントは `machine`（`--machine`）か `machine_env`（`NDF_MACHINE_ID`）から決め、下の事前条件で確かめる |
| `answer` | `domains/records/issues_cmd.py` | 新設 | `(st: store.Store, list_id: str, list_sha256: str, value: str, by: str, via: str, answer_id: Optional[str], *, machine_env: Optional[str], main_dir: Path) -> dict[str, Any]` | 保存した一覧を読み、ファイルから求めた SHA-256 が `list_sha256`（質問に添えた値）と合うか、`machine_env`（`NDF_MACHINE_ID`）が一覧のスプリントと食い違わないかを確かめる。再送でなければ、1 つのトランザクションで、回答を事象 `issues_answered` で一覧のスプリントへ、拒否なら行ごとの拒否の鍵を `issues_refused` でリポジトリ単位へ追記する。経路の確かめは `recover` と同じ（`via` が `lane` なら `answer_id` が必要） |
| `migrate` | `domains/records/issues_cmd.py` | 新設 | `(root: Path, *, dry_run: bool, with_settings: bool, st: Optional[store.Store], machine: Optional[str]) -> dict[str, Any]` | 移行の計画を作り、`HEAD` にあるファイルをコミットで、承認済みの追跡していないファイルとステージした追加を名前の変更で移し、参照を書き換える。書き換える前に、`glossary.layout`・`glossary.render` の書き先をすべて列挙して境界を確かめる |
| `commit_moves` | `domains/records/issues_cmd.py` | 新設 | `(git: Git, pairs: Sequence[tuple[str, str]], refs: Sequence[GlossaryRef], render: Callable[[Mapping[str, bytes]], Mapping[str, bytes]]) -> tuple[str, Optional[str], dict[str, tuple[bytes, bytes]]]` | 一時のインデックスで、名前の変更だけのコミットを作る。そのツリーの blob で `ref_rewrites` を呼び、参照・設定・`glossary.render` の生成先・相対リンク（`link_rewrites`）の書き換えだけのコミットのオブジェクトを作り、2 つのコミットを `check_migration_commits` で確かめる。2 つのコミットの SHA と、書き換えたファイルごとの（前の中身, 後の中身）を返す。ブランチは進めない |
| `settings_gate` | `domains/records/issues_cmd.py` | 新設 | `(root: Path, st: Optional[store.Store], machine: Optional[str]) -> bool` | 移行の 2 つ目のコミット（追跡している `.ndf/glossary.json` の変更）を、マージの前に人が差分として見るかを返す。`migrate --root` はスプリントの外の worktree でも直接打てるので、まず `root` が進行中のスプリントのものかを確かめる。`machine` は `NDF_MACHINE_ID`（次の工程を決める処理が返すコマンドに付ける）で、次の 3 つが確かめられなければ偽にする。`machine` のスプリントが進捗の保存先にあり完了でも中止でもない / スプリントの文脈の worktree のパスが `root` と同じで、`root` の今のブランチがスプリントのブランチと同じ / 承認対象の PR がそのスプリントブランチを head とするスプリントの PR である。PR の結び付きは GitHub を読まずに、既存の記録だけで確かめる（`_migration_move` は GitHub を読まない）。スプリントの文脈に PR の記録（番号と head のブランチ）があれば、その head がスプリントのブランチと同じこと。PR の記録がまだ無ければ（PR を作る工程の前）、そのスプリントのモードの工程の定義に、スプリントのブランチを head にして PR を作る工程があること。PR の記録があって head が違うか、記録を読めないときは確かめられないものとする。初回の `_migration_move` と、再開した `migrate` の書く直前の確かめは、どちらもこの同じ記録を読む。そのうえで、次の 3 つがすべて確かめられたときだけ真にする。そのスプリントの記録のモードの工程の定義に、スプリントの PR の承認ゲートの工程がある / ブランチ運用の宣言で、その PR の取り込み先が承認ゲートの対象のブランチと合う / 承認ゲートが見る差分がその PR 自身の差分である（後の版上げの PR の差分ではない）。`st` か `machine` が無い（スプリントの外の直接の実行）、またはどれかが確かめられないときは偽で、設定の差分は操作 `settings` の一覧で人の承認を求める（C7）。移行の計画（`migration_plan` の `settings_gate`）と `migrate` の書く直前の確かめの両方がこの関数を呼び、分類と実行で同じ条件を使う |
| `check_migration_commits` | `domains/records/issues_cmd.py` | 新設 | `(git: Git, parent: str, commits: Sequence[str], pairs: Sequence[tuple[str, str]], render: Callable[[Mapping[str, bytes]], Mapping[str, bytes]]) -> list[str]` | 移行のコミットを、親のツリーと移動の組から期待する中身と照らし、外れた点を返す。変えてよいフィールドやパスを許すだけでは、無関係なリンク先や生成文書の変更が通るので、期待する変更を求め直して一致を求める。1 つ目は、親のツリーの `pairs` のエントリの名前だけを変えたツリーと一致すること（差分が `pairs` の `R100` だけ）。2 つ目は、1 つ目のツリーを元に、`ref_rewrites` による用語集の `pending_source` の値、旧い形の glob を新しい形にした `.ndf/glossary.json` の対象パスの値（2 つ目のコミットが設定を変えるときだけ）、`link_rewrites` による相対リンクの指し先を当て、書き換えた用語集から `render` で作り直した生成先を置いたツリーと、一致すること。どちらかのツリーの ID が違えば、違うパスを返す。`commit_moves` が作った直後と、`units_sync.outgoing_errors` が送る前の両方がこの関数を呼び、許可範囲を 1 か所で持つ |
| `apply_moves` | `domains/records/issues_cmd.py` | 新設 | `(root: Path, record: MigrateRecord, steps: Sequence[str]) -> list[dict[str, Any]]` | 記録の段階から、ブランチを進める・利用者のインデックスのパスの付け替えと参照のファイルの反映・作業ツリーのファイルの移動と参照のファイルの反映を順に行い、段階ごとに記録を書く |
| `cleanup` | `domains/records/issues_cmd.py` | 新設 | `(list_id: str, *, st: store.Store, main_dir: Path, hub: Callable[[Path], GitHub]) -> dict[str, Any]` | 保存した一覧を読み、承認と実行の条件を確かめ、退避・照合・復元を行う。通常の候補の Issue の開閉は、一覧の `closed_with_destination` の行の元のパスから番号を集め（新しい形は `dir_numbers`、旧い形は `legacy_parts`）、退避を始める前に `issue_states` で 1 回だけ照会して、行ごとにその結果を引く。開閉を読めない番号の行は退避しない |
| `purge` | `domains/records/issues_cmd.py` | 新設 | `(st: store.Store, main_dir: Path, hub: Callable[[str], GitHub], machine_id: Optional[str], *, include_retries: bool = False, report_file: bool = False, lock_fd: Optional[int] = None) -> dict[str, Any]` | 一覧のファイルを読み、契機のスプリントが完了か中止の一覧を選ぶ。`machine_id` があれば、そのスプリントの一覧だけを選ぶ（`cleanup --purge --machine` の打ち直しは、指定したスプリントの外に触れない）。`include_retries`（完了・中止の処理からの自動の呼び出しだけが渡す）のときは、それに加えて、既に完了か中止になったほかのスプリントの一覧のうち一時的に確かめられなかった照合済みの行（今の承認を持つもの）が残る一覧も選ぶ。`machine_id` が None（`cleanup --purge --due`）なら、`due_lists` と同じ条件で続きの必要な一覧をすべて選ぶ。消す候補の行がある一覧の行から、リポジトリごとに照会する対象を重複なく集め、一覧に保存したリポジトリ（`hub` は owner と名前から GitHub を作る）ごとに 1 回で条件と行き先の版を確かめ直し、結果を各一覧の行へ戻す。`report_file`（背景の起動）のときは、退避先に残した行と見つからなかった行に加え、途中で止まったときの状態・`cause`・止まったスプリント（決まらなければ空）・打ち直しのコマンドを、`.ndf/var/issues-purge-reports/` に新しいファイルとして書く（一時のファイルに書いてから名前を変える）。止まった処理の途中でも、このファイルを書いてから終える。行を `held`・`preserved`・`missing` に決めるときは、同じ退避の記録の書き込みで、行に「未通知」の印と、利用者に届ける元のパス・退避先・理由を残す。報告のファイルは未通知の行から作り、名前の変更で置いた後に印を外す。どの起動でも、最初に未通知の行が残っていれば、そこから報告のファイルを作り直す。`lock_fd`（`--lock-fd`）は入口が取って引き継いだ一覧の置き場のロックの記述子で、渡されたらロックを取り直さずにそれを使い、終えるときに閉じる。消す直前の確かめを通った行だけを完全に削除して記録する。その後、`list_disposal` が `remove` を返した一覧の退避の記録と一覧のファイルを消す |
| `rename_noreplace` | `domains/records/issues_cmd.py` | 新設 | `(src: WorkDir, name: str, dst: WorkDir, new: str) -> None` | 宛先にファイルがあれば失敗する原子的な名前の変更。`renameat2(RENAME_NOREPLACE)` だけを使う。使えない環境（`ENOSYS`・`EINVAL`）では `link` と `unlink` に切り替えず、元を動かさずに呼び出し元へ返す（`link` の後に元のパスへ保存し直された新しいファイルを `unlink` が消すため）。別のファイルシステム（`EXDEV`）でもコピーに切り替えず、元を動かさずに呼び出し元へ返す |
| `add_parsers` | `domains/records/issues_cmd.py` | 新設 | `(sub: argparse._SubParsersAction) -> None` | `issues check`・`propose`・`answer`・`migrate`・`cleanup` を登録する |

- `needs_scan`
  - 副作用: `issues/` の一覧を 1 回、用語集のファイルを 1 回、`.ndf/glossary.json` を 1 回、移行の記録を 1 回読む。Git の子プロセスを起動しない
- `scan`
  - 副作用: `git ls-files -s -z -- issues` を 1 回起動する。`head` のときだけ `git ls-tree -r -z HEAD -- issues` も 1 回起動する（`check` は起動しない。作業場所の用意で 2 つの作業場所を調べても、Git の起動は `ls-files` の 2 回で済む）。`digests` のときだけ、旧い形のファイルの本文を読んで SHA-256 を求める（`check` は求めない）
- `issue_states`
  - 副作用: GitHub の GraphQL を `github.graphql-batch` 件ごとに呼ぶ（`aliased_partial`）
- `propose`
  - 事前条件: 片付けの一覧は、`paths` のすべてに `destinations` と、書式どおりの `versions` があり、`versions` が上の照合を通る。1 つでも欠けるか合わなければ何も保存せずに `invalid`。契機のスプリントは次をすべて満たす。満たさなければ何も保存せずに `precondition`: `machine` と `machine_env` のどちらかがある / 両方あれば同じ / 進捗の保存先にある階層 `sprint` のステートマシンで、完了でも中止でもない / スプリントの `MACHINES.repo` が `places.repo_id(root)` と同じ（共有の PostgreSQL では保存先にあるだけで同じリポジトリと決められない） / このチェックアウトのスプリントである。工程の記録に保存したチェックアウトの識別（メインディレクトリの `.ndf/var/checkout-id` の無作為な値）が、`root` のメインディレクトリ（Git の共通ディレクトリの親）の同じファイルの値と同じで、`root` が worktree なら文脈の worktree のパスが `root` と同じ（同じリモートの別の clone のスプリントを区別するため。`machine` と `machine_env` の一致は呼び出し側が揃えられるので、この確かめに使わない）。識別が無ければ `precondition`
  - 事後条件: 作業場所・操作・スプリント・行がすべて同じで、回答も退避の記録も無い一覧があれば、その識別子を返して何も書かない（打ち直し）。それ以外は新しい識別子を発行し、回答か退避の記録がある一覧と同じ中身でも同じにならない。一覧のファイルは書いた後に変えない
  - 副作用: 一覧のファイルを `0600` で書く。打ち直しの判定のために `.ndf/var/issues-lists/` の一覧と、各一覧への回答の事象を読む。片付けの一覧では、行き先の版を読むため、行き先のリポジトリごとに GitHub を 1 回照会する（移行と設定の一覧では照会しない）
- `answer`
  - 事前条件: `list_id` の一覧があり、一覧のファイルから求めた SHA-256 が `list_sha256` と同じ。`machine_env` が無いか、一覧のスプリントと同じ。一覧のスプリントが完了でも中止でもない。`via` が `chat` か `lane` で、`lane` なら `answer_id` がある
  - 事後条件: `issues_answered` と、拒否の行ごとの `issues_refused` が両方とも記録されているか、どちらも記録されていない。再送なら記録は増えない
  - 副作用: 1 つの `store.transaction` の中で、拒否の記録のステートマシン（階層 `repo`、名前 `issues`）が無ければ作り、事象を追記する。`issues_refused` には拒否の鍵だけを書き、作業場所とファイルのパスを書かない
- `migrate`
  - 事前条件: `HEAD` にあるファイルを移すのは worktree だけ（決定 3）。メインディレクトリでは追跡していないファイルだけを扱う
  - 追跡していない `.ndf/glossary.json` の書き換え: `with_settings` は、書き換えてよい理由ではなく、書き換えを試みる指示として扱う。次の工程を決める処理が返したコマンド・利用者や AI の直接の実行・移行の記録の `with_settings` を引き継いだ再開のどれでも、`migrate` 自身が書き込みの直前に次の 2 つを確かめる。1 つでも合わなければ設定を書かずに元のまま残し、設定の行を `left`（理由は `settings_unapproved`）で返して、ほかの移行は続ける
    1. `issues_decide.approval` が、操作 `settings` の一覧に対する今の承認を返す（人の経路を持つ回答で、承認の後に拒否が無く、回答の SHA-256 が一覧のファイルから求め直した値と同じ）
    2. 設定のファイルを開いて読んだ今の SHA-256 が、その一覧の「書き換える前」の SHA-256 と同じ。読んだ中身から書き換えた後の中身を作り、照合した記述子のファイルへ書く
    - 追跡している設定は、`issues_cmd.settings_gate(root, st, machine)` が真のときだけ、この確かめをせずに 2 つ目のコミットへ載せる（決定 3。既存の承認ゲートで人が見る）。確かめられなければ、追跡していない設定と同じく操作 `settings` の一覧への今の承認と SHA-256 を確かめ、合わなければ設定を `left`（`settings_unapproved`）で返す
  - 追跡している設定の個別の承認: `settings_gate` が偽で操作 `settings` の一覧の承認を使うときは、2 つ目のコミットを `HEAD` の版から作るので、承認を照らす相手も実際に書き換える版にする。`propose` は追跡している設定の行に、`HEAD` の版の「書き換える前」と「書き換えた後」の SHA-256 を記録し、質問にはその差分を示す。`migrate` は書く直前に、次のように版ごとに確かめる
    - `HEAD` の版: SHA-256 が一覧の「書き換える前」と同じときだけ、承認された「書き換えた後」の中身で 2 つ目のコミットへ載せる。違えば設定を書き換えず、`left`（`settings_unapproved`）で返す
    - インデックスと作業ツリーの版: `HEAD` の版と同じ中身（一覧の「書き換える前」）のときだけ、承認された「書き換えた後」へ置き換える。違う版は利用者の承認していない変更なので触らずに残し、`left`（理由は `user_changed`）で返す。上の `apply_moves` の「参照のファイルの反映」のように旧い値だけを置き換えることも、設定では行わない
    - テストでは、作業ツリーの版だけを承認し `HEAD` の版が違う worktree で、2 つ目のコミットに設定が載らないことと、インデックスと作業ツリーの版が `HEAD` と違う worktree で、それらの版が書き換わらないことを確かめる
  - 追跡していないファイルを移す直前に、元の SHA-256 が一覧と同じことに加え、実際の移動の組で `link_rewrites` を当てた本文の SHA-256 が一覧の「リンクを直した後」と同じことを確かめる。違えば（承認の後にほかの文書の移し先が衝突などで変わった）、そのファイルは移さずに `left`（理由は `rewrite_changed`）で返し、次の計画で承認待ちに戻して聞き直す
  - ステージした追加は、インデックスの版と作業ツリーの版のそれぞれに `link_rewrites` を当て、両方の元とリンクを直した後の SHA-256 が一覧の行の値と合うときだけ移す。インデックスにはリンクを直したインデックスの版の blob を `update-index --index-info` で新しいパスに入れ、作業ツリーにはリンクを直した作業ツリーの版を書く。片方でも合わなければどちらも動かさず `left`（`rewrite_changed`）で返す。`git add` の後に作業ツリーから消したファイルは、`propose` が一覧の行の `before`・`after` を null（作業ツリーの版が無い）で記録し、質問にもそう示す。`migrate` は、作業ツリーに今もファイルが無いことを照らし、インデックスの版だけを新しいパスへ移し、作業ツリーにはファイルを作らない（利用者の削除を保つ）。作業ツリーにファイルが現れていれば、承認と違うので `left`（`rewrite_changed`）で返す。どちらかの版を変える前に、移行の記録へ行ごとに版ごとの（旧いパス, 新しいパス, 元の SHA-256, リンクを直した後の SHA-256）を書く。打ち直しでは版ごとに、新しいパスにリンクを直した後の版があり旧いパスに無ければ移し終えた、旧いパスに元の版があれば未着手とみなし、未着手の版だけを移す。どちらにも当たらなければ `left`（`rewrite_changed`）で返す。テストでは次の 4 つを確かめる。部分ステージでインデックスと作業ツリーの本文が違う文書を移すと、両方の版がそれぞれのリンクだけを直されて新しいパスに残る。承認の後に作業ツリーだけを変えると、両方とも元のパスに残る。インデックスだけを付け替えた直後に止めた後の打ち直しで、作業ツリーの版が移る。作業ツリーから消したステージした追加を移しても、作業ツリーにファイルが現れない
  - 追跡しているファイルを移すときは、ブランチを進める前（設計書の手順 4 の前）に、`issues/` の中の一時のファイルを同じディレクトリの中で `rename_noreplace` して使えるかを確かめる。使えなければブランチとインデックスを進めずに、移す対象をすべて `left`（`noreplace_unsupported`）で返す。手順 7 で初めて使えないと分かったときは、戻し始める前に記録の段階を `rolling_back` にして戻す対象を書き、移し終えたファイルを戻し、インデックスに逆の付け替えを当て、ブランチを元の `HEAD` へ戻す。すべて戻ったと確かめた後にだけ、記録を移したファイルの無い完了の記録にする（設計書の手順 7 と再開の表の「戻し中」）。戻しの途中で止まったときと、旧いパスに別のファイルがあって戻せないときは、段階を `rolling_back` のまま残し、打ち直しで戻し済みの組を飛ばして続ける。テストでは、`rename_noreplace` が `EINVAL` を返す環境の代役で、ブランチ・インデックス・作業ツリーがどれも元のまま残ることを確かめる
  - `rename_noreplace` を使えずに残したファイルは、移行の記録に `noreplace_unsupported` として書き、次の `migration_plan` に `unmovable` として渡す
  - 事後条件: worktree では、作業場所の `issues/` の直下に、`left` で返したもの以外の旧い形のファイルが無い。メインディレクトリでは、追跡していない旧い形のファイルのうち `left` で返したもの以外が無い。メインディレクトリの追跡しているファイルは動かさず、結果にも載せない（決定 3 の表の 3 行目）。移行の記録の段階が `done`
  - 副作用: 作業場所の追跡しない `.ndf/tmp/issues-migrate/`（保存先の表の `ndf-tmp`）に移行の記録を書く。ブランチを進める。利用者のインデックスを書き換える。ファイルを移す。参照のファイル（用語集の正本・生成先）を書き換える。`with_settings` のとき `.ndf/glossary.json` を書き換える（追跡していなければ、上の 2 つの確かめが通ったときだけ）
- `commit_moves`
  - 事後条件: 1 つ目のコミットと親の差分が `R100` だけで、2 つ目のコミットの差分が用語集の `pending_source` の値、`.ndf/glossary.json` の対象パスの値、`glossary.render` の生成先の文書、移動で指し先が変わる Markdown の相対リンクの指し先（移した文書の中のリンクと、追跡している Markdown から移す前のパスを指すリンク）だけである。リンクの書き換えは `issues_decide.link_rewrites` が、1 つ目のコミットのツリーの Markdown と移動の組から決める。そうでなければ何も残さずに止まる
  - 副作用: `GIT_INDEX_FILE` を一時のファイルに向けた `read-tree`・`update-index --index-info`・`write-tree`・`commit-tree`。一時のファイルは抜けるときに消す
- `apply_moves`
  - 参照のファイルの反映: `commit_moves` が返した（前の中身, 後の中身）を使う。インデックスのエントリと作業ツリーのファイルが前の中身と同じなら後の中身にする。違えば（利用者の変更がある）、利用者の中身に旧い値が同じキーで残っているときだけ、その値を新しい値へ置き換える。残っていなければ触らずに `left`（理由は `user_changed`）で返す。操作 `settings` の個別の承認で書き換える `.ndf/glossary.json` には、この旧い値だけの置き換えを当てない。インデックスと作業ツリーの版は、上の `migrate` の「追跡している設定の個別の承認」のとおり、承認した `HEAD` の版と同じときだけ書き換え、違えば `left`（`user_changed`）で返す。打ち直し（ブランチ済み・インデックス済みからの再開）でも、同じく版ごとに照らす
- `cleanup`
  - 事前条件: `issues_decide.approval` が、保存した一覧に対する承認を返す（経路を持つ回答で、一覧の操作が `cleanup`、一覧の識別子が同じで、回答の SHA-256 が一覧のファイルから求め直した値と同じ）
  - 副作用: メインディレクトリの追跡しない `.ndf/var/issues-cleanup/<一覧の識別子>/`（保存先の表の `ndf-var`）に、`0700` の退避先と退避の記録を作る。ファイルを移す・戻す・消す
- `purge`
  - 事前条件: 扱う一覧のスプリントが完了（事象 `completed`）か中止（事象 `cancelled`）である。クリーンアップの工程の完了だけでは満たさない。`machine_id` を渡して満たさなければ `precondition`。`machine_id` が None なら満たす一覧だけを選ぶ
  - 事後条件: 手元の記録（`.ndf/var/issues-purged.jsonl`）が完全な削除の正本で、進捗の記録（階層 `repo` の `issues_purged`）はそこから作る。行の `purged` と手元の記録の `done` が対応する。消したか確かめられない行は `unconfirmed` として承認と元のパスが残り、`purged` にしない
  - 副作用: 一覧のファイルを 1 回列挙し、契機のスプリントの状態を読む。消す候補の行（照合済みか、名前が残る削除中で、今の承認があるもの）を、扱うすべての一覧から集め、一覧に保存したリポジトリごとに照会する対象を重複なく集めて、GitHub をリポジトリごとに 1 回照会して条件を確かめ直す（Issue の開閉・Issue と PR の本文の SHA-256・既定のブランチの確定仕様のパスの blob と、行に記録したコミットが既定のブランチの履歴に含まれるか）。同じリポジトリの一覧が N 件あっても照会は 1 回である。候補の行が無ければ GitHub を読まない。退避先のファイルを消す。手元の記録に追記し、階層 `repo` のステートマシンが無ければ作って `issues_purged` を追記する。`list_disposal` が `remove` を返した一覧は、退避の記録のディレクトリを消してから、一覧のファイルを消す
  - 再開: 最初に手元の記録を読む。「削除中」の行は `purge_resume` で続ける。手元の記録に `done` があるのに進捗の記録に無い一覧は、手元の記録から `issues_purged` を作って追記する。一覧のファイルを最後に消すので、退避の記録を消す途中で止まっても打ち直しで見つかる
  - 完全な削除の手順: 消す行ごとに次の順で行う
    1. 削除用の名前を決めて退避の記録に書き、行を `purging` にする。削除用の名前は一覧の退避の記録のディレクトリ（`0700`）の中に置き、一覧の置き場のロック（`.ndf/var/issues-lists/lock`）を持つ間だけ触る
    2. 退避先のファイルを削除用の名前へ `rename_noreplace` で移し、`O_NOFOLLOW` で開く
    3. `fcntl(F_SETSIG)` でリースの解除の通知を処理を持つシグナルにしてから、`fcntl(F_SETLEASE, F_WRLCK)` で書き込みのリースを取る。取れなければ（ほかの記述子が開いている・ファイルシステムや OS が対応しない）消さない
    4. `fstat` のリンクの数が 1 で、デバイスと i ノードの番号が行の `file_id` と同じで、リースを取った後に読んだ SHA-256 が一覧と同じか確かめる
    5. 手元の記録に、記録の識別子（`list_id` と `index` の組）の `planned` が無ければ追記する
    6. リースの解除の通知を受けていないこと、削除用の名前を `fstatat(AT_SYMLINK_NOFOLLOW)` した番号が開いた記述子と同じことを確かめ、リースを持ったまま `unlinkat` する
    7. 開いた記述子の `fstat` のリンクの数が 0 になったことを確かめ、リースを手放す。0 でなければ名前が差し替わっていたので、手元の記録にその事実を書いて `stopped`（`precondition`）で止まる
    8. 手元の記録に `done` を追記し、行を `purged` にする
    - 3・4・6 が合わなければ、元の退避先の名前へ戻す。3 と 4 は行を `preserved` に、6 で通知を受けたときは `verified` のまま残す
  - 一覧の記録: 一覧のすべての行を終えたら、手元の記録から、その一覧の `issues_purged`（一覧の識別子・スプリントの識別子・承認の事象の番号・記録の種類ごとの記録の識別子）を作り、階層 `repo` に無ければ追記する。「削除中」まで進んだ行が無い一覧には書かない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `scan` | `issues/` か Issue のディレクトリがリンク、ほかの利用者が書き込める | 手で置いた・別の利用者 | `open_resolved`・`check_unshared` | 呼び出し元へ返す | 呼び出し元が `precondition` で止まる（次の工程を決める処理は警告にする） | 読むだけなので打ち直せる |
| `scan` | `git ls-files` が失敗 | Git の誤り | 終了コード | 呼び出し元へ返す | 同上 | 同上 |
| `issue_states` | 読めない選択がある | GitHub の失敗・権限 | `aliased_partial` の `Unread` | 呼び出し元へ返す（読めなかった番号として） | `check` が `github` にする | 同上 |
| `check` | 開閉を一部か全部読めない | GitHub の失敗 | `issue_states` の `Unread` | 呼び出し元へ返す | `stopped`（`github`）。`unreadable` の行と、読めた分の行 | 何も書かないので打ち直せる |
| `check` | `--root` がリポジトリでない・`issues/` がリンク | 指定の誤り | `scan` | 止める | `stopped`（`invalid` か `precondition`） | 同上 |
| `migrate` | 移し元・移し先・`issues/`・Issue のディレクトリがリンクか、リポジトリの外を指す。所有者が違う | 手で置いた・別の利用者 | `scan` と移す直前（`open_resolved`・`check_owned`） | 止める | `stopped`（`precondition`）。何も書かない | 打ち直せる |
| `migrate` | 移し先にファイルがある | 衝突 | `migration_plan` と `rename_noreplace` | 既定値で続ける | 行を `left`（`reason` が `conflict`）。ほかは移す | 次の `check` が `legacy_layout` で知らせる |
| `migrate` | 参照の書き先（用語集の正本・生成先・設定）がリポジトリの外かリンク、所有者が違う | 設定で外を指した・手で置いた | 書き換える前の書き先の列挙（`glossary.layout`・`glossary.render`）と `open_resolved`・`check_owned` | 止める | `stopped`（`precondition`）。何も書かない | 打ち直せる |
| `migrate` | `with_settings` だが、追跡していない設定に今の承認が無いか、設定の SHA-256 が承認した一覧の「書き換える前」と違う | 承認を取らずに打った・記録のフラグを引き継いだ再開・承認の後に利用者が設定を編集した | 設定を書く直前（`issues_decide.approval` と、開いた設定の SHA-256） | 既定値で続ける | 設定の行を `left`（`reason` が `settings_unapproved`）。設定は元のまま。ほかは移す | 次の工程を決める処理が設定の行を承認待ちに戻し、人に聞き直す |
| `migrate` | ブランチが記録の元の `HEAD` と作ったコミットのどちらも指さない | 利用者がブランチを動かした | `migrate_resume` | 止める | `stopped`（`precondition`）。記録とブランチの状態 | 人が戻すか記録を消してから打ち直す |
| `commit_moves` | 差分が `R100` だけでない、参照の差分が対象の値以外を変える | 想定外の内容 | `git diff --name-status -M100%` と値の比べ | 止める | `stopped`（`precondition`）。ブランチもインデックスも変えない | 記録は `built` まで書かないので、打ち直すと最初から作る |
| `apply_moves` | ブランチを進めた後に止まる | 割り込み・ディスク | 段階ごとの記録と実際のブランチ | 止める | `stopped`（`interrupted`） | 打ち直すと `migrate_resume` が実際のブランチと記録から段階を決めて続ける |
| `apply_moves` | インデックスを読んだ後、書く前にインデックスが変わった | 利用者が同時にステージした | `index.lock` を取った後の、読んだときのインデックスのチェックサムとの比べ | 止める | `stopped`（`store_in_use`）。インデックスを書かない | ロックを外し、打ち直すと読み直して続ける |
| `cleanup` | 承認が無い・拒否・別の一覧の回答だけ・経路の無い回答だけ・一覧のファイルの SHA-256 が回答の値と違う | 回答の前に打った・質問の後に一覧を書き換えた | `issues_decide.approval` | 止める | `stopped`（`precondition`）。何も移さない | 回答の後に打ち直す |
| `purge` | 契機に達していない | スプリントを完了か中止にする前に打った | 工程の記録 | 止める | `stopped`（`precondition`）。何も消さない | 契機の後に打ち直す（完了と中止の処理が呼ぶ） |
| `purge` | 削除用の名前と退避先の名前が別のファイル | 削除の途中で退避先に別のファイルが置かれた | `purge_resume` | 既定値で続ける | 行を `preserved`。どちらも消さない | その行は残す |
| `purge` | 削除・記録・一覧のファイルや退避の記録の片付けのどれかが止まった | 権限・割り込み・保存先の失敗 | 各操作の失敗 | 止める（その一覧の残りは次の打ち直しで続ける。ほかの一覧は続ける） | `stopped`（`interrupted`）。`next` に `ndf records issues cleanup --purge --machine <ID>`。完了と中止の処理は、これを自分の結果の `next` へ移す。`_drive` の入口は背景で起動するので、打ち直しのコマンドを `warnings` にだけ載せ、今のスプリントの `next` を変えない | 打ち直すか、次の `next`・`work` の入口で残りを消す |
| `purge` | リースを取れない・リンクの数が 1 でない | ほかのプロセスがファイルを開いている・別のハードリンクがある・ファイルシステムや OS がリースに対応しない | `fcntl(F_SETLEASE)`・`fstat` | 既定値で続ける | 行を `preserved`（`reason` に理由）。`ok` のまま、`next` は付けない | その行は消さずに残す |
| `purge` | 候補の条件が崩れた | 退避の後に Issue が再び開いた・行き先が消えた | 一覧に保存したリポジトリへの照会 | 既定値で続ける | 行を `held`（`reason` に理由）。`ok` のまま。以後は自動で試みない | 退避先に残り、元のパスへ戻せる |
| `purge` | 条件を一時的に確かめられない | GitHub を読めない | 同上 | 既定値で続ける | 行は `verified` のまま。試みたことを退避の記録に残し、`items` に `reason` 付きで載せる。`ok` のまま | 次にどれかのスプリントを完了か中止にしたとき、または打ち直したときに確かめ直す。`_drive` の入口では扱わない |
| `purge` | リースの解除の通知を受けた | 消す前にほかのプロセスがファイルを開こうとした | 通知のシグナルの処理 | 既定値で続ける（その行だけ中断） | 行は `verified` のまま。処理は終了しない | 次の契機か打ち直しで続ける |
| `purge` | 消した後に記述子のリンクの数が 0 でない | 消す直前に削除用の名前が別のファイルへ差し替わった | `unlinkat` の後の `fstat` | 止める | `stopped`（`precondition`）。手元の記録に事実を書く | 人が退避の記録を確かめる |
| `purge` | 消す直前の確かめが合わない | 照合の後に退避先を編集した・差し替えた | 削除用の名前へ移した後の `fstat` と SHA-256 | 既定値で続ける | 行を `preserved`。ほかの行は続ける | その行は消さずに残す |
| `cleanup` | 元と退避先が別のファイルシステム | 作業場所とメインディレクトリが別のディスク | `rename_noreplace` の `EXDEV` | 既定値で続ける | 行を `skipped`（`reason` が `cross_device`）。元のファイルは動かない | 次の `check` でもう一度提案する |
| `cleanup` | 退避の直前の確かめが合わない | 追跡された・Issue が開いた・参照が増えた・中身が違う | 行ごとの確かめ | 既定値で続ける | 行を `skipped`。ほかの行は続ける | その行は次の `check` でもう一度提案する |
| `cleanup` | 照合が合わない | 退避の後に差し替わった | 退避先の SHA-256 | 既定値で続ける | 行を `restored`。戻せなければ `preserved` | `restored` の行は片付け済みとして扱わない |
| `cleanup` | 途中で止まる | 割り込み | 退避の記録 | 止める | `stopped`（`interrupted`） | 打ち直すと `cleanup_resume` で続ける |
| `propose` | スプリントが決まらない・食い違う・完了か中止・別のリポジトリ・別の clone・別のスプリントの worktree | `--machine` も `NDF_MACHINE_ID` も無い・両者が違う・保存先に無い識別子・共有の保存先で別のリポジトリか同じリモートの別の clone のスプリントを指定した・`--root` の worktree を使わないスプリントを指定した | 引数と記録の読み出し・`places.repo_id` と `MACHINES.repo`・文脈の worktree の Git の共通ディレクトリ | 止める | `stopped`（`precondition`）。何も書かない | 正しいスプリントを指定して打ち直せる |
| `propose` | 片付けの行に条件か行き先が無い | 行き先を確かめていない候補を渡した | 引数 | 止める | `stopped`（`invalid`）。一覧を保存しない | 確かめた行だけで打ち直せる |
| `propose` | 渡された行き先の版が今の版と違う | AI が中身を確かめた後に行き先が編集された | 行き先のリポジトリへの照会 | 止める | `stopped`（`invalid`）。一覧を保存しない | AI が行き先の中身を確かめ直し、読んだ版で打ち直す |
| `answer` | 回答を書けるスプリントが無い | 一覧のスプリントが完了か中止 | 記録の読み出し | 止める | `stopped`（`precondition`） | 新しい一覧で聞き直す |
| `answer` | 一覧が無い・一覧のファイルの SHA-256 が `--sha256` と違う・`NDF_MACHINE_ID` が一覧と別のスプリント・`--via lane` で `--answer-id` が無い | 識別子の誤り・質問の後の一覧の書き換え・別のスプリントからの回答・経路の書き忘れ | 一覧の読み出しと引数 | 止める | `stopped`（`precondition`）。何も書かない | 直して打ち直せる |
| `answer` | 事象の追記の途中で失敗した | 保存先の失敗・割り込み | `store.transaction` | 止める | `stopped`（保存先の今の停止理由）。トランザクションを戻すので、どちらの事象も残らない | 打ち直すと両方を書く |
| `rename_noreplace` | 宛先がある | 衝突 | `EEXIST` | 呼び出し元へ返す | 呼び出し元が `left` か `preserved` にする | 元のファイルは動かない |
| `rename_noreplace` | 別のファイルシステム | `renameat2` が `EXDEV` | `EXDEV` | 呼び出し元へ返す | 呼び出し元が `left` か `skipped` にする | 元のファイルは動かない |
| `rename_noreplace` | 上書きしない名前の変更を使えない | OS かファイルシステムが `RENAME_NOREPLACE` に対応しない | `ENOSYS`・`EINVAL` | 呼び出し元へ返す | 呼び出し元が `left` か `skipped`（`reason` が `noreplace_unsupported`）にする | 元のファイルは動かない |

`apply_moves` の止まりを `interrupted` にするのは、ブランチ済みの後は打ち直しで続けられることを、利用者と次の工程に伝えるためである。`commit_moves` の止まりは何も残さないので、打ち直しで最初から作る `precondition` にする。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ作業場所への 2 つの `migrate` | ブランチ・インデックス・移行の記録 | 作業場所ごとのファイルのロック（`.ndf/tmp/issues-migrate/lock`。`filelock` で `timeout=0`） | 取れなければ `store_in_use` で止まる。記録の段階から続けるので 2 回打っても結果は同じ |
| `migrate` と利用者の `git` の操作 | インデックス | 手順 6 で、インデックスを読む前にそのチェックサム（ファイルの末尾の SHA）を覚え、付け替えたインデックスを一時のファイル（`GIT_INDEX_FILE`）で作る。書き込むときに `index.lock` を `O_CREAT\|O_EXCL` で取り、今のインデックスのチェックサムが覚えた値と同じときだけ、作ったインデックスを `index.lock` に書いて `index` へ名前を変える。違えば書かずにロックを外して止まる。`git` の側はロックがある間は書けない | 付け替えの前に止まっても、実際のインデックスと記録から 6 を続ける。止まったときは利用者のステージがそのまま残る |
| 同じ一覧への 2 つの `cleanup`、`cleanup` と `purge` | 退避の記録・退避先・一覧のファイル | 一覧の置き場のファイルのロック（`.ndf/var/issues-lists/lock`。`propose` と同じ 1 つのロック）。ロックのファイルは、`purge` が消す退避の記録のディレクトリ（`.ndf/var/issues-cleanup/<一覧の識別子>/`）と一覧のファイルの外に置き、どの処理も消さない。`purge` は取ったロックを、扱う一覧のファイルを消し終えるまで持つ。`cleanup` と `purge` は、ロックを取った後に一覧のファイルと退避の記録を読み直し、一覧のファイルが無くなっていればその一覧を扱わずに終える | 取れなければ `store_in_use`。退避の記録から続ける |
| 同じ一覧への 2 つの `answer` | 進捗の保存先 | 保存先のトランザクション | 同じ回答の再送は `resent` で記録を増やさない |
| 同じ引数の 2 つの `propose` | 一覧の置き場 | 置き場のファイルのロック（`.ndf/var/issues-lists/lock`） | 後から取った側は、先に保存した一覧を打ち直しとして返す |
| `check` と `migrate`・`cleanup` | 作業場所のファイル | 取らない | `check` は読むだけなので、途中の状態を見ても次の `check` で正しい結果になる |

`migrate` のロックは、`filelock` のファイルのロックで取る。プロセスが落ちてもロックが残らないためである。一覧の置き場のロック（`cleanup`・`purge`・`propose` と、背景の起動の入口）は、`filelock` を使わず、`core/durable_locks.py` の `flock` の関数で取る。`filelock` は解放のときに明示的に `flock` を外すので、背景の起動で記述子を子へ引き継いだ後に親が解放すると、同じ開いたファイルを共有する子のロックまで外れ、背景の削除の途中で別の `cleanup` や `purge` が同じ退避の記録を触れてしまう。そのため、このロックはどの経路でも同じ関数で取り、放すときは記述子を閉じるだけにする（`LOCK_UN` をしない）。プロセスが落ちれば記述子が閉じてロックも外れるので、残らない点は `filelock` と同じである。`--lock-fd` を受けた子は、記述子のデバイスと i ノードの番号がロックのファイルと同じで、その記述子で排他のロックを待たずに取れることを確かめてから使う。ロックのファイルを、そのロックで守る対象と一緒に消すと、消してから対象を消すまでの間に別のプロセスが同じパスに新しいロックのファイルを作って取れてしまう。そのため、片付けの 3 つの処理は消されない置き場のロック 1 つを共有する。別々の一覧の片付けも 1 つずつ進むが、片付けはスプリントの完了・中止と人の承認の後にしか走らないので、待ちはほとんど生じない。インデックスの `index.lock` だけは、Git との取り決めに合わせて `O_CREAT|O_EXCL` で作るので、プロセスが落ちると残る。要求仕様書を worktree へ移す処理（`requirements_stage.move_one`）も同じ形でロックを取っている。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `check`・`migrate`・`cleanup` | 行（`category`・`path`・`numbers`・`reason`・`root`） | 結果 JSON | ファイルの本文 |
| `answer` | 回答者の名前・経路（`via`・`answer_id`）・操作・一覧の識別子・質問に添えた一覧のファイルの SHA-256・回答 | 進捗記録（事象 `issues_answered`） | 作業場所のパスと一覧の行 |
| `propose` | 一覧の識別子・操作・作業場所・スプリント・行（行き先を含む）・契機 | 一覧のファイル（`.ndf/var/issues-lists/`）。一覧のファイルの SHA-256 は結果 JSON に返す | — |
| `answer`（拒否） | 拒否の鍵（`refusal_key`） | 進捗記録（事象 `issues_refused`） | リポジトリ・作業場所・ファイルのパス・本文の SHA-256 そのもの |
| `migrate` | 作ったコミット・元の `HEAD`・付け替えるパスの組・参照のファイルの前後の中身・段階 | 移行の記録（`.ndf/tmp/issues-migrate/`） | — |
| `cleanup`・`purge` | 一覧の識別子・パス・SHA-256・退避先・削除用の名前・状態・照合したときのデバイスと i ノードの番号 | 退避の記録（`.ndf/var/issues-cleanup/<一覧の識別子>/`） | — |
| `purge` | 記録の種類（`planned`・`done`・`unconfirmed`・`missing`）・記録の識別子（`list_id` と `index`）・一覧の識別子・承認の事象のスプリントの識別子と番号・作業場所・元のパス・行き先・本文の SHA-256・時刻 | 完全な削除の正本（メインディレクトリの `.ndf/var/issues-purged.jsonl`、`0600`。`purge` では消さない） | — |
| `purge` | 一覧の識別子・スプリントの識別子・承認の事象の番号・記録の種類ごとの記録の識別子（手元の記録から作る写し） | 進捗記録（階層 `repo` の事象 `issues_purged`。完了・中止したスプリントには `model.check_event` が追記を拒むので書かない） | パス |

追跡していないファイルの名前と行き先は、PR の本文と進捗の記録（事象）には出さない。出すのは、コマンドの結果 JSON（手元の出力）と、追跡しないファイル（一覧のファイル・退避の記録・手元の記録・移行の記録）だけである（決定 5）。工程の結果の `report` と `warnings` は `_step_draft` がステップの事象として進捗の保存先に書くので、作業場所の用意の工程は、`check`・`migrate`・`cleanup` の結果から追跡していないファイルのパスと行き先を除いた要約（種類ごとの件数・番号・追跡しているファイルのパス・手元で表示し直すコマンド）だけを工程の結果に入れる。テストでは、追跡していないファイルを含む作業場所で作業場所の用意を通し、ステップの事象の `report` と `warnings` にそのパスと行き先が現れないことを確かめる。

`warnings` は、書き先によって次の 2 種類に分かれる。追跡していないファイルのパスと行き先を載せてよいのは、手元だけの出力のほうである。

| 種類 | 書き先 | 追跡していないファイルのパスと行き先 | この設計で書く処理 |
| --- | --- | --- | --- |
| 工程の結果の `warnings`（ステップの結果の `res.warnings`） | `_step_draft` がステップの事象に書き、進捗の保存先に残る | 載せない。件数・番号・追跡しているファイルのパス・手元で表示し直すコマンドだけ | 作業場所の用意の工程（`check`・`migrate`・`cleanup` の結果の要約） |
| 次の操作の結果の `warnings`（`Drive.warnings` と、完了・中止の結果） | `command.with_warnings` などで `next`・`work`・`cancel` の結果 JSON にだけ載り、事象には書かない | 載せてよい | `_migration_move` の質問と `propose` のコマンド、`take_purge_report` の行、`_complete` と `_cmd_cancel` の退避先に残した行 |

テストでは、`_migration_move`・`take_purge_report`・`_complete`・`_cmd_cancel` が追跡していないファイルのパスを含む `warnings` を返した後も、進捗の保存先の事象にそのパスが現れないことを確かめる。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `issue_states` | `GitHub.aliased_partial`・`GitHub.nodes`・`issues_gh.issue_state` | `adapters/github.py` を読んだ | `aliased_partial` を使う。`nodes` は途中の失敗で読めた分も返さず、`issue_state` は番号ごとに 1 回呼ぶので使わない（設計書の入出力のコントラクト） |
| `scan` | `requirements_docs.worktree_candidates` の開き方・`worker_paths.open_resolved`・`open_existing_subdir`・`check_unshared` | `requirements_docs.py` を読んだ | 開き方の関数を使う。番号を決めずにディレクトリを列挙するので、`worktree_candidates` そのものは使えない |
| `commit_moves` | `adapters/git_isolated.isolated_env`（`GIT_INDEX_FILE` を持つ環境） | `grep -rn GIT_INDEX_FILE plugins/ndf/src` | 使わない。利用者の設定を読まない別の Git ディレクトリを作る関数で、作業場所のオブジェクトへコミットを書く移行には合わない。`Git` に環境変数を渡して一時のインデックスだけを差し替える |
| `rename_noreplace` | 無し | `grep -rn "RENAME_NOREPLACE\|renameat2" plugins/ndf/src` | 新設する |
| `answer` | `run.answer`・`recover` の `--by`・`--via`・`--answer-id`（`run_failed.VIAS`） | `run.py`・`recover.py`・`run_failed.py` を読んだ | `run.answer` は工程が回答を待っているときしか書けないので使わない。経路の選択肢は `run_failed.VIAS` を使い、`recover` と同じ引数にする。事象の追記は `store.append_events` を使う |
| `propose` | `requirements_stage._stash_dir`・`jsonfile` の書き込み | `requirements_stage.py`・`records/jsonfile.py` を読んだ | 追跡しない `.ndf/var/` の開き方と JSON の書き込みを使う。一覧の識別子は `uuid.uuid4().hex` で作る |
| `check` | `result.result`・`result.stopped` | `contracts/result.py` を読んだ | 使う。結果 JSON の組み立ては今の関数で行う |
| `apply_moves` | `Git.run`（`update-ref`・`update-index`） | `adapters/git.py` を読んだ | 使う。ブランチは `update-ref <ref> <新> <元>` で元の値を確かめて進める |
| `add_parsers` | `requirements_cmd.add_parsers` | `records/cli.py` を読んだ | 同じ形にする（`cli._parser` から呼ぶ） |
| `cleanup` の行ごとの確かめ | `requirements_stage._stash_dir`（移送の退避先） | `requirements_stage.py` を読んだ | 退避先の開き方は使う。移送の段階の記録は移送の事象に結び付いているので使わない |
| `migrate` の参照の書き換え | `records.glossary.load`・`spec._glossary` | `spec.py` を読んだ | `glossary.load` と、文書の作り直し（`glossary.render`）を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `check` | 旧い形と閉じた Issue の文書の両方の行。結果がスキーマの検証を通る | 同じリポジトリの `--root` を 2 つ渡して照会は 1 回。別のリポジトリの作業場所で同じ番号の開閉が違っても、それぞれのリポジトリの開閉で決まる。ファイルを持たない Issue のディレクトリを数えない | 開閉を読めないとき `github` で止まり `ok` を返さない |
| `needs_scan`・`scan` | 旧い形の名前があるときだけ `scan` が必要になる。文書は移行済みで `.ndf/glossary.json` の対象パスだけが旧い形でも、設定の行が計画に載り、`check` が `legacy_reference` を返す | 移行済みの作業場所で Git を起動せず本文を読まない。`check` は SHA-256 を読まず、`git ls-tree` を起動しない（作業場所 1 つにつき Git の起動は `ls-files` の 1 回） | — |
| `propose` | 一覧を保存し、識別子と一覧のファイルの SHA-256 を返す。結果がスキーマの検証を通る。別のスプリントの識別子、`--root` の worktree を使わないスプリント、`NDF_MACHINE_ID` と食い違う `--machine`、`NDF_MACHINE_ID` と `--machine` を同じ値に揃えて渡した同じリモートの別の clone のスプリント（worktree がまだ無いときも）、共有の保存先にある別のリポジトリのスプリント（`--root` がメインディレクトリのときも）では保存しない | 結果を受け取らずに同じ引数で打ち直すと同じ識別子で、一覧のファイルは増えない。前の一覧に回答か退避の記録がある後で同じ中身を打つと別の識別子。`--machine` が無く `NDF_MACHINE_ID` があればそのスプリントを契機にする。作業場所の用意より前（文脈に worktree が無い）に、プランの工程の環境（`run.py` が渡す `NDF_MACHINE_ID`）から打つと一覧を保存でき、続く `answer` も記録できる | 承認が必要な行が無ければ空の一覧を作らない。行き先を確かめた行と確かめていない行が混ざると `invalid` で何も保存しない。スプリントが決まらなければ `precondition` |
| `migrate` | worktree で移した後、直下に `issue-` で始まるファイルが無い。用語集の参照が初回の同じ実行で書き換わり、手元の用語集と設定にも反映される | 2 回打っても同じ。`--dry-run` は何も書かない。メインディレクトリでは追跡しているファイルを動かさず結果にも載せない。ステージした追加と削除を保つ | 移し先の衝突で `left`。リンクの境界で `precondition`。書き先がリポジトリの外で `precondition` |
| `commit_moves` | 1 つ目は `R100` だけ、2 つ目は対象の値と生成先だけ | 利用者のインデックスに無関係なステージや対象のステージがあっても載らない。`HEAD` に無いステージした追加は載らない | 確かめる前にブランチを進めない |
| `apply_moves` | ステージした中身が新しいパスに残る。参照のファイルの手元の中身が新しい参照になる | ブランチ済み・インデックス済みで止めた後の打ち直しで、残りだけを行う。`update-ref` の直後で記録が `built` のまま止めた後の打ち直しで、インデックスと作業ツリーを新しい配置にする。利用者が参照のファイルを変えていても、旧い値が残る箇所だけを直し、残らなければ `left` | 二重に付け替えない。読んだ後にインデックスが変わると書かずに止まり、利用者のステージが残る |
| `cleanup` | 承認の後に退避して照合する | 5 つの状態から打ち直して続く。同じファイルが両方の名前を持つ行は消さずに保全する。通常の候補が N 件あっても、GitHub への開閉の照会は作業場所のリポジトリごとに 1 回。旧い形の要求仕様書の行も番号が決まって照会される。開閉を読めない番号の行は退避しない | `--by human` でも経路の無い回答・拒否・別の一覧・承認の後の拒否では何も移さない。質問の後に一覧のファイルとその中の値を一緒に書き換えると何も移さない。宛先を上書きしない。別のファイルシステムでは元を残す。行に記録した行き先が消えた行を移さない |
| `purge` | 契機の後に、スプリントの全部の一覧で、照合済みで承認に合い確かめ直しが `ok` の行だけを消し、役目を終えた一覧のファイルと退避の記録を消す。完了と中止のどちらの後でも、`issues_purged` が標準の `store.append_events` で階層 `repo` に書ける。`issues_purged` は手元の記録から作られ、両者が食い違わない | 消す前・消した直後・`done` の後・`purged` の後・`issues_purged` の後のどこで止めても、打ち直しで記録が重複しない。消した直後に止めた行は `unconfirmed` として承認と元のパスが残り、`purged` にならない（消したかを見分けられない範囲）。名前が残る削除中の行に今の承認と条件を当て、合わなければ元の名前へ戻す。退避先と削除用の名前が同じファイルを指す行は、どちらも消さずに保全する。退避の記録を消した後、一覧のファイルを消す前に止めても打ち直しで一覧を消す。消す候補の行が無い一覧では GitHub を読まない。同じリポジトリの一覧が複数あっても照会はリポジトリごとに 1 回。完了・中止の後の `purge` が、前に終わったスプリントの一時的に確かめられなかった行も確かめ直す。`report_file` のとき、残した行が結果のファイルに書かれ、次の `take_purge_report` が文字列にして返し、結果が `result.schema.json` の検証を通る。結果の出力の前に止めるとファイルが残り、次の起動で届く。背景の書き込みと読み取りが重なっても、読んだ後に置かれたファイルは消えない。`cleanup --purge --machine <ID>` の打ち直しは、指定したスプリントの一覧だけを扱い、ほかのスプリントの退避先を消さない。入口は続きの必要なスプリントが N 件でも子のプロセスを 1 つだけ起動し、前の処理がロックを持つ間は起動しない。worktree を消した後も一覧のリポジトリで確かめ直せる。`destination_only` の行は開閉を見ない。`due_lists` は、承認の後に拒否された照合済みの行だけの一覧と `keep` の一覧を選ばない | 行き先の Issue・PR の本文の SHA-256 が承認のときと違う行と、確定仕様の blob が変わり記録したコミットが既定のブランチの履歴に無い行は消さずに保留にする。ほかの記述子が開いている・リンクの数が 2 以上・消す直前に名前が差し替わったファイルを消さない。リースの解除の通知で処理が終了せず、その行は照合済みのまま残る。退避の後に Issue が再び開いた行と行き先が消えた行は保留。GitHub を一時的に読めない行は照合済みのまま残り、次の契機で続く |
| `answer` | 承認と拒否が回答者の名前・経路・一覧の識別子とともに残る。結果がスキーマの検証を通る | 拒否を次のスプリントでも読める。同じ回答の再送で記録が増えない。承認を拒否で覆した後に元の承認を再送しても拒否が最新。拒否の事象に作業場所とファイルのパスが現れない | スプリントが無い、一覧が無い、`--sha256` が一覧のファイルと合わない、`NDF_MACHINE_ID` が別のスプリント、`--via lane` で `--answer-id` が無いと止まる。拒否の追記の途中で失敗させると、スプリントとリポジトリ単位のどちらの記録も残らない |
| `rename_noreplace` | 移る | `renameat2` の `RENAME_NOREPLACE` を使えない環境で、`link` と `unlink` に切り替えず元が動かない | 宛先があると元が動かない。`EXDEV` で元が動かない |

## spec.finalize

満たす決定: 決定 6、受け入れ条件 4

分け方の理由: 空のディレクトリを消す処理を `finalize` の中の 1 つの関数に置く（決定 6）。消す前の境界の確かめを同じ関数で行い、`migrate` と同じ開き方（`open_resolved`）を使う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `finalize` | `domains/records/spec.py` | 変更 | 変えない | これまで `--remove` のファイルを `unlink` するだけだった。この変更で、消す前に境界を確かめ、消した後に空になった Issue のディレクトリを消す |
| `_remove_empty_dirs` | `domains/records/spec.py` | 新設 | `(root: Path, removed: Sequence[str]) -> list[str]` | 消したファイルの親が Issue のディレクトリで、空であれば消し、消したディレクトリを返す |

- `_remove_empty_dirs`
  - 事後条件: 追跡していないファイルが残るディレクトリは残る。`issues/` そのものは消さない
  - 副作用: `rmdir`（空でなければ失敗し、その失敗を無視する）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `finalize` | `issues/`・Issue のディレクトリ・ファイルがリンクか、所有者が違う | 手で置いた・別の利用者 | 消す前の `open_resolved` と `check_owned` | 止める | `SpecError` → `stopped`（`precondition`。今の `cli._spec` の扱い） | 用語集を書く前に止まるので、何も変わらない |
| `_remove_empty_dirs` | ディレクトリが空でない | 追跡していないファイルが残る | `rmdir` の `ENOTEMPTY` | 既定値で続ける | 無し | 次の `check` が知らせる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_remove_empty_dirs` | `requirements_stage._move_from` の空の退避先の `rmdir` | `requirements_stage.py` を読んだ | 同じ形（`rmdir` の失敗を無視する）にする。関数は移送の退避先に結び付いているので呼ばない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `finalize`・`_remove_empty_dirs` | 新しい形の文書を消し、空のディレクトリも消える。新しい形のパスの語が確定仕様へ付け替わる | 追跡していないファイルが残れば消えない。番号の無いディレクトリは消さない | Issue のディレクトリがリンクで何も消さずに止まる |

## ワークフロー issues-stale.yml

満たす決定: 決定 4、受け入れ条件 10

分け方の理由: 週 1 回と手動（`workflow_dispatch`）で `ndf records issues check` を打つだけのジョブを 1 つ置く。必須のチェックにしないので、`pull_request` では起動しない（決定 4）。

| 項目 | 値 |
| --- | --- |
| 起動 | `schedule`（週 1 回。曜日と時刻はこのリポジトリだけの事情として設計書の表に書く）と `workflow_dispatch` |
| 権限 | `contents: read`・`issues: read` |
| 手順 | チェックアウト → NDF を `uv` で入れる → `ndf records issues check` |
| 認証 | `check` の手順の環境に、読み取り権限のジョブのトークンを `GH_TOKEN: ${{ github.token }}` で渡す。既存の `ndf-release-queue-check.yml` と同じ渡し方で、NDF の GitHub の読み出しはこの変数で認証する |
| 失敗の扱い | 結果の `status` が `ok` でなければ失敗にする（`stopped` の `github` も失敗にする。受け入れ条件 12） |

必須のチェックの照合（`required-checks-check`）に当たるかは、設計書の「未確認のまま残ること」のとおり実装で確かめる。

## 手順書 28 本

満たす決定: 決定 1・3・4、受け入れ条件 2・3・14

分け方の理由: 手順書は関数を持たないので、変えることを 2 つに分ける。

| 変えること | 手順書 |
| --- | --- |
| 文書のパスの例を新しい形で書く（`issues/<番号>/requirements.md` など） | 「設計の結果」に載る `plugins/ndf/skills/` の下の手順書のすべてと `plugins/ndf/contracts/worker/document-rebuild.md` |
| `check` と結果ごとの扱い（決定 4 の表）を足す。片付けの手順（決定 5）と、追跡していないファイルを退避する前の `propose` と人への質問の文を足す。完全な削除はスプリントを完了か中止にしたときに NDF が呼ぶので手順書から打たないことと、結果の `next` に `cleanup --purge --machine <そのスプリント>` が出たら同じコマンドを打ち直すことを書く。質問の文は、元のパスと行き先の表を添える形（設計書の決定 5）にする | `plugins/ndf/skills/worktree/SKILL.md` |
| 旧い形のファイルを見つけたら `migrate` を打つことと、`propose` で一覧を保存し、識別子と SHA-256 を添えて聞き、利用者の回答を受けてから `answer --sha256 --via` で記録することを足す。利用者の回答が無いまま `answer` を打たないことを書く | `plugins/ndf/skills/restart/SKILL.md`・`plugins/ndf/skills/development-workflow/SKILL.md` |

パスの例は `issue_docs` の関数が返す形と同じにする。手順書のパスの形は検査しない（`.md` の文言を照らすテストは書かない）。

## 設定 .ndf/glossary.json

満たす決定: 決定 3、受け入れ条件 5

分け方の理由: 用語集の検査の対象パスを、旧い形の glob から新しい形へ変える。

| 旧い形（今） | 新しい形 |
| --- | --- |
| `issues/*-requirements.md` | `issues/*/requirements.md` |
| `issues/*-design.md` | `issues/*/design.md` |
| `issues/*-design-decisions.md` | `issues/*/design-decisions.md` |
| `issues/*-design-detail.md` | `issues/*/design-detail.md` |

このリポジトリの設定は、この変更の実装の中で `migrate --with-settings` が書き換える（決定 3）。利用先のリポジトリの設定は、利用先で `migrate --with-settings` を打ったときに書き換わる。

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 対象パスの glob（`check.paths`） | 設定値 | `.ndf/glossary.json` | `issues/*/requirements.md`・`issues/*/design.md`・`issues/*/design-decisions.md`・`issues/*/design-detail.md` |

`migrate` は、対象パスの値が旧い形の glob と一致するときだけ新しい形に置き換える。利用者が独自に書いた glob は書き換えず、`legacy_reference` の行に残す。利用者の設定を推測で書き換えないためである（C7）。

## 設計書へ反映したもの

`contracts/workflow/progress.json`・`progress/model.py`・`ndf records issues answer` の 3 つは、設計書の「設計の結果」「入出力のコントラクト」と決定 5 へ反映した。
