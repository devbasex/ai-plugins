# issues/: Issue ごとのディレクトリにまとめ、閉じた Issue の文書が残ったら見つけるの詳細設計（#5300）

元の設計書: [issue-5300-design.md](./issue-5300-design.md)

新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるので、詳細設計を別ファイルにした。

## 設計書に足すもの

詳細設計を書く中で、設計書の「設計の結果」と「入出力のコントラクト」に無いものが 3 つ必要になった。この文書はこの 3 つを足した前提で書いている。設計書への反映は、設計書を直す工程に任せる。

| 足すもの | 設計書の足す場所 | なぜ必要か |
| --- | --- | --- |
| `plugins/ndf/contracts/workflow/progress.json` | 「設計の結果」の触るファイル | 決定 3・5 は、移行と片付けへの人の回答をスプリントの記録へ追記し、拒否をスプリントに属さないリポジトリ単位で記録すると決めている。事象の種類と書き手は、この表に載っていないと `store.append_events` が拒む。この表に、事象 `issues_answered`（スプリント）と、階層 `repo` と事象 `issues_refused` を足す |
| `plugins/ndf/src/ndf/progress/model.py` | 「設計の結果」の触るファイル | 階層 `repo` のステートマシンの識別子（`model.machine_id`）と、工程を持たない階層の扱いを足す。足す量は、上の表を変えた後にテストで決める |
| `ndf records issues answer` | 「入出力のコントラクト」の表の 4 行目 | 決定 5 の「実行の条件」は、回答者が人（`--by human`）で、操作・作業場所・一覧の識別子に結び付いた承認を求める。今ある回答のコマンド（`ndf progress answer`・`ndf answer`）は、工程が回答を待っているときにしか書けない（`run.answer_draft`）。移行と片付けの質問は工程の待ちではないので、回答を書くコマンドが別に必要になる |

`ndf records issues answer` の入出力は次のとおりである。

| コマンド | 入力 | 出力（結果 JSON） |
| --- | --- | --- |
| `ndf records issues answer --operation migrate\|cleanup --root <ディレクトリ> --list <一覧の識別子> --value approved\|refused --by <回答者> [--machine <ID>]` | 人への質問の回答を記録する。`--machine` が無ければ、環境変数 `NDF_STAGE_INPUT` のスプリントを使う。`refused` は、一覧の行ごとにリポジトリ単位の拒否も記録する。ファイルには触れない | 記録した事象の番号（`metrics.seqs`）。回答を書けるスプリントが無ければ `precondition` |

## モジュールマップ

```text
plugins/ndf/
├── contracts/
│   ├── schemas/io/records.args.schema.json      # issues の 4 つのコマンドの引数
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
    │   ├── issues_cmd.py *          # check・migrate・cleanup・answer
    │   ├── cli.py                   # issues の登録
    │   └── spec.py                  # 空になった Issue のディレクトリを消す
    └── progress/
        ├── run.py                   # 次の工程の前に移行の計画を見る
        └── requirements_stage.py    # 記録のパスを対応付けて照らす
```

依存の向き: `issues_cmd` → `issues_decide` → `issue_docs` の一方向で、`issue_docs` はどこにも依存しない（今の `inputs_decide` だけ）。`progress/run.py` は `issues_decide`（計画を作る）と `issues_cmd` の読み取りの関数（作業場所を調べる）を呼ぶ。`issues_cmd` は `progress` を呼ばず、事象の追記は `progress.store` の関数だけを使う。循環は無い。

分け方の理由: 決定 3 の「パスの形の唯一の定義」を `issue_docs` に置き、判定（`issues_decide`）とファイル・GitHub・Git の読み書き（`issues_cmd`）を分ける。判定を純粋な関数にすると、`check` と `migrate` と次の工程を決める処理が同じ計画を使い、テストでファイルと GitHub を用意せずに分岐を縛れる。既存の `*_decide.py` と `*_cmd.py` の分け方（`requirements_decide`・`requirements_cmd`）に合わせた。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/core/issue_docs.py` | 変更 | 文書のパスを組み立て、パスから番号と種類を読み、旧い形を新しい形へ対応付ける | `core.plan.inputs_decide` | モジュール | 新設: `dir_name`・`doc_path`・`issue_dir_numbers`・`dir_numbers`・`legacy_parts`・`migrated_path`・`current_path`・`chosen_path`。変更: `design_issues`・`plan_issues`・`requirements_issue`・`requirements_path`・定数 `DESIGN_FILE`・`PLAN_FILE`・`PLAN_PATH`・`REQUIREMENTS_FILE`・`REQUIREMENTS_PATH` |
| `plugins/ndf/src/ndf/domains/records/issues_decide.py` | 新設 | 閉じた Issue の文書・移行の計画・移行と片付けの再開の段階を決める | `core.issue_docs` | モジュール | `issue_dirs`・`stale_items`・`verdict`・`migration_plan`・`ref_rewrites`・`migrate_resume`・`cleanup_resume`・`purge_rows`・`refused` |
| `plugins/ndf/src/ndf/domains/records/issues_cmd.py` | 新設 | 作業場所と GitHub を読み、判定を呼び、ファイルを移す・退避する | `issues_decide`・`core.issue_docs`・`adapters.git`・`adapters.github`・`contracts.worker_paths`・`progress.store`・`domains.records.glossary` | モジュール | `scan`・`issue_states`・`check`・`migrate`・`commit_moves`・`apply_moves`・`cleanup`・`answer`・`rename_noreplace`・`add_parsers` |
| `plugins/ndf/src/ndf/domains/records/cli.py` | 変更 | `ndf records issues` の 4 つのコマンドを登録する | `issues_cmd` | モジュール | `_parser`（`issues_cmd.add_parsers(sub)` を足すだけ） |
| `plugins/ndf/src/ndf/domains/records/spec.py` | 変更 | 文書を消した後、空になった Issue のディレクトリを消す | `contracts.worker_paths` | モジュール | 変更: `finalize`。新設: `_remove_empty_dirs` |
| `plugins/ndf/src/ndf/core/requirements_docs.py` | 変更 | 作業場所では Issue のディレクトリを下りて読み、コミットでは新旧の候補から選ぶ | `core.issue_docs` | モジュール | 変更: `worktree_candidates`・`tree_candidates`・`_listed`・`lookup` |
| `plugins/ndf/src/ndf/core/requirements_decide.py` | 変更 | `parse_doc` が新旧どちらのパスも受ける。`Lookup` が警告を持つ | `core.issue_docs` | モジュール | 変更: `parse_doc`・`Lookup` |
| `plugins/ndf/src/ndf/core/requirements_history.py` | 変更 | 履歴の候補を番号でまとめ、配置の変更を削除に数えない | `core.issue_docs` | `_History` とモジュール | 変更: `_History._specs`・`_History.tree`・`_History.entry`・`_History.held`・`_paths`・`_relevant`・`_choose`・`release_docs`・`_release_found` |
| `plugins/ndf/src/ndf/core/design_results.py` | 変更 | 設計のマージコミットの新旧の設計書と詳細設計書を読む | `core.issue_docs`・`core.plan.units_files` | モジュール | 変更: `_results_documents`・`_detail_files` |
| `plugins/ndf/src/ndf/core/plan/units_files.py` | 変更 | `Tree.listing` が Issue のディレクトリを 1 階層下りる。正規表現を `issue_docs` へ移す | `core.issue_docs` | `Tree` とモジュール | 変更: `Tree.listing`・`design_paths`・`_design_rows`・`paths_naming`。削除: `_UNITS_PATH`・`_DESIGN_PATH`・`UNITS_SUFFIX`・`PLAN_SUFFIX` |
| `plugins/ndf/src/ndf/core/plan/cli.py` | 変更 | 実装計画の書き換えを Issue のディレクトリごとに開く | `core.issue_docs` | モジュール | 変更: `_render` |
| `plugins/ndf/src/ndf/progress/units_sync.py` | 変更 | 承認した HEAD の文書を `issue_docs` の関数で選ぶ | `core.issue_docs` | モジュール | 変更: `_documents`。削除: `_DOCUMENT` |
| `plugins/ndf/src/ndf/progress/units_read.py` | 変更 | 実装計画を新しい形で拾う | `core.issue_docs` | モジュール | 名前だけ（`plan_issues` の振る舞いが変わる） |
| `plugins/ndf/src/ndf/progress/units_invoke.py` | 変更 | 案内の文の旧い形のパスを新しい形にする | — | モジュール | 文字列リテラルだけ |
| `plugins/ndf/src/ndf/progress/plan/idle.py` | 変更 | 基のブランチの設計済みの Issue を Issue のディレクトリから拾う | `core.issue_docs` | モジュール | 変更: `_design_numbers` |
| `plugins/ndf/src/ndf/progress/requirements_stage.py` | 変更 | 記録のパスを新しい形へ対応付けて照らし、移す | `core.issue_docs` | モジュール | 変更: `_last_step`・`move_one`・`move_requirements` |
| `plugins/ndf/src/ndf/progress/run.py` | 変更 | 次の工程の前に作業場所の移行の計画を見る | `domains.records.issues_decide`・`domains.records.issues_cmd` | モジュール | 変更: `_drive`。新設: `_migration_move` |
| `plugins/ndf/src/ndf/progress/issue_values.py` | 変更 | docstring の例のパス | — | モジュール | 名前だけ |
| `plugins/ndf/src/ndf/core/run_trailer_decide.py` | 変更 | docstring の例のパス | — | モジュール | 名前だけ |
| `plugins/ndf/src/ndf/core/plan/review_units_decide.py`・`units_decide.py` | 変更しない | `issue-{番号}` は単位の名前でパスでないので変えない。「設計の結果」に載るのは、検索の語 `issue-{` に当たったためである | — | — | — |
| `plugins/ndf/src/ndf/domains/docrebuild/gate.py` | 変更 | 組み直しの関門の対象を `issue_docs` の関数で決める | `core.issue_docs` | モジュール | 変更: `gate_doc`。削除: `GATE_DESIGNS` |
| `plugins/ndf/src/ndf/domains/docrebuild/drive.py` | 変更 | 設計書と組になる要求仕様書を Issue のディレクトリから選ぶ | `core.issue_docs` | モジュール | 変更: `requirements_of` |
| `plugins/ndf/src/ndf/domains/loop/design_tests.py` | 変更 | HEAD の設計書を Issue のディレクトリを含めて読む | `core.issue_docs` | モジュール | 変更: `_designs` |
| `plugins/ndf/src/ndf/domains/materials/collect.py` | 変更 | 設計書を Issue のディレクトリを下りて読む | `core.issue_docs`・`contracts.worker_paths` | モジュール | 変更: `design_files` |
| `plugins/ndf/src/ndf/domains/records/requirements_cmd.py` | 変更 | 実装計画のパスの確かめを新しい形にする | `core.issue_docs` | モジュール | 変更: `_FOLDER` の求め方と、実装計画のパスを確かめる箇所（今の 228・257 行目） |
| `plugins/ndf/contracts/schemas/io/records.args.schema.json` | 変更 | `issues check`・`migrate`・`cleanup`・`answer` の引数 | — | — | — |
| `plugins/ndf/contracts/schemas/io/records.result.schema.json` | 変更 | `items` の要素に `category`・`numbers`・`entries`・`reason`・`root` | — | — | — |
| `plugins/ndf/contracts/workflow/progress.json` | 変更 | 事象 `issues_answered`・階層 `repo`・事象 `issues_refused` | — | — | — |
| `plugins/ndf/src/ndf/progress/model.py` | 変更 | 階層 `repo` のステートマシンを扱う | — | モジュール | テストで決める |
| `.github/workflows/issues-stale.yml` | 新設 | 週 1 回と手動で `check` を打つ | — | — | — |
| `.ndf/glossary.json` | 変更 | 用語集の検査の対象パス | — | — | — |

上の表に無い「設計の結果」のファイル（手順書・テスト・`scripts/`・`docs/glossary/glossary.json`・`issues/README.md`・ほかのコントラクト）は、パスの例と説明の文を新しい形にするだけで、関数を持たない。手順書は「手順書 28 本」の小見出しにある。

`issue_docs` の定数を参照するだけで「設計の結果」に無いファイル（`domains/records/mvv_gate.py`・`domains/records/design_check.py`・`domains/crossreview/drive.py`・`domains/docrebuild/select_decide.py`）は、定数と関数の名前を保つので変えない。`select_decide.ISSUES_DIR`（`"issues/"`）は前方一致に使っているだけで、新しい形のパスにも当たる。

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

数字は ASCII だけを使い、`fullmatch` でパス全体と合わせる。今の `REQUIREMENTS_PATH` の扱い（`\d` が全角数字に当たる、`$` が末尾の改行の前に当たる）を、ほかの正規表現にも広げる。`DESIGN_FILE` を `fullmatch` に変えても、使っている側（`mvv_gate`・`design_check`）は `match` で呼んでいて `$` で終わるので、当たる範囲は変わらない。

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

分け方の理由: 作業場所を読む関数は新しい形だけを読み、Git の履歴とツリーを読む 4 つの処理と記録を照らす処理だけが `issue_docs.chosen_path`・`current_path` を使う（決定 3）。各モジュールが自分で持っていた正規表現と定数（`units_files._UNITS_PATH`・`_DESIGN_PATH`、`gate.GATE_DESIGNS`、`units_sync._DOCUMENT`）は消し、`issue_docs` の関数を呼ぶ。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Tree.listing` | `core/plan/units_files.py` | 変更 | `(self) -> dict[str, Optional[tuple[str, str, str]]]`（変えない） | これまで `issues/` の直下の項目を返していた。この変更で、直下の項目に加えて、Issue のディレクトリの中の項目を `issues/<dir>/<名前>` で返す。コミットでは 1 回の `ls-tree -r` で読む |
| `design_paths` | `core/plan/units_files.py` | 変更 | `(names: Sequence[str], issues: Sequence[int]) -> list[str]`（変えない） | `issue_docs.design_issues` を使い、名前が `design.md` のものだけを返す（分けた設計書と詳細設計書を含めない。今の `_DESIGN_PATH` と同じ範囲） |
| `paths_naming` | `core/plan/units_files.py` | 変更 | 変えない | 単位のファイルの形を `issue_docs.UNITS_PATH` で読む |
| `_results_documents`・`_detail_files` | `core/design_results.py` | 変更 | 変えない | 詳細設計書のパスを、`path.removesuffix(DESIGN_SUFFIX)` でなく `issue_docs.doc_path(numbers, "design-detail.md")` で作る。旧い形の設計書が選ばれたコミットでは、旧い形の詳細設計書を `chosen_path` で選ぶ |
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
| `_documents` | `progress/units_sync.py` | 変更 | 変えない | `dir_numbers(path)` に記録の Issue が含まれ、basename が `KINDS` の名前のものを選ぶ |
| `_render` | `core/plan/cli.py` | 変更 | 変えない | 実装計画を Issue のディレクトリごとに `open_resolved` で開いて書き換える。全部の準備が済むまでどれも置き換えない今の約束は、ディレクトリをまたいで保つ |
| `_last_step` | `progress/requirements_stage.py` | 変更 | 変えない | 記録のパスと問い合わせのパスを、どちらも `current_path` で対応付けてから比べる |
| `move_one` | `progress/requirements_stage.py` | 変更 | 変えない | 読み元と書き先に `current_path(entry["path"])` を使い、本文を記録の SHA-256 で確かめる。事象には記録のパスをそのまま書く。worktree の Issue のディレクトリが無ければ作る |
| `move_requirements` | `progress/requirements_stage.py` | 変更 | 変えない | `move_target` に渡すパスを `current_path` で対応付ける |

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
| `worktree_candidates`・`design_files`・`_render` | `EntryUnsafe` | Issue のディレクトリがリンク、ほかの利用者が差し替えられる | `open_existing_subdir`・`check_unshared` | 止める | 今と同じ `precondition` | 読むだけ・書く前に止まるので後始末は無い。直して打ち直せる |
| `tree_candidates` | 両方の形がある | 移行で衝突して旧い形を残したコミット | `chosen_path` | 既定値で続ける（新しい形を採る） | 結果の `warnings` に旧い形のパス | 無し |
| `move_one` | 対応付けたパスに本文が無い | メインディレクトリで移行の前後が食い違う | 本文の読み出し | 止める | 今の `MoveStopped`（`precondition`） | 移送の段階の記録は今と同じなので、打ち直せる |
| `_History` | Issue のディレクトリのツリーを読めない | 部分クローンで欠けた・浅い履歴 | `cat-file` の結果 | 止める | 今と同じ `RequirementsError("precondition")` | 取得の後で打ち直せる |
| `Tree.listing` | Issue のディレクトリが通常のディレクトリでない（リンク・サブモジュール） | 手で置いた | モードの確かめ | 呼び出し元へ返す | 今の `UnitsFileError`（`invalid`） | 無し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Tree.listing` | 新しい形のコミットと作業場所の両方で `issues/5300/plan.md` が並ぶ | 番号を持たない直下の文書も並ぶ | Issue のディレクトリがリンクで `UnitsFileError` |
| `tree_candidates`・`lookup` | 旧い形だけのコミットを `--ref` で読む | 両方の形で新しい形と警告 | ツリーを読めない |
| `_History`・`_choose` | 移行をまたいで本文を直し、確定仕様化で消した履歴から確定仕様化の直前の本文 | 前のコミットから新しい形があり、後で旧い形だけを消した履歴を削除に数えない。`requirements.md` を 2 つの番号が持つコミットで取り違えない | Git の子プロセスの数が、候補のコミットの数によらず今の上限に収まる |
| `release_docs`・`_results_documents` | 旧い形のコミットの SHA から当時の文書を読む | 両方の形のコミットで、`--ref`・ブランチの起点・リリースの記録が同じ本文 | — |
| `_last_step`・`move_one` | 旧い形で記録した後に `migrate` を打ち、`move-requirements` の打ち直しが移送済みで終わる | 移送の前にメインディレクトリを移しても初回の移送が通る | 対応付けたパスに本文が無くて止まる |
| `_design_numbers`・`_designs`・`gate_doc`・`_documents`・`requirements_of`・`design_files` | 新しい形から拾う | まとめた設計のどの番号でも拾う。`design-detail.md` を設計書に数えない（`design_paths`） | 旧い名前の `-design.md` を切り落として詳細設計のパスを作ると落ちる |

## 次の工程を決める処理

満たす決定: 決定 3（「だれが、いつ `migrate` を打つか」）、受け入れ条件 2

分け方の理由: 計画を作る判定は `issues_decide.migration_plan` に置き、`run.py` はその結果を次の手へ変えるだけにする。`ndf progress next` と `work` が共有する `_drive` の中、`_compared_move` の後で `play_move` の前に置くので、どの再開の経路も通る（決定 3）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_migration_move` | `progress/run.py` | 新設 | `(d: Drive, v: View, m: Move) -> Optional[dict[str, Any]]` | 手が工程を始めるときに、調べる作業場所の移行の計画を作り、`migrate` のコマンド・人への質問・止まりのどれかを結果として返す。返す物が無ければ警告を足して None を返す |
| `_drive` | `progress/run.py` | 変更 | 変えない | `_compared_move` の後、`play_move` の前に `_migration_move` を呼び、結果があればそれを返す |

- `_migration_move`
  - 事前条件: `v` は `_compared_move` が照らした後の記録
  - 事後条件: 返す結果は次の表のどれか。None のときは `d.warnings` に「移せない」ものの理由が入っている
  - 副作用: 作業場所の `issues/` と `git ls-files` を読む。GitHub を読まない。ファイルを書かない

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_migration_move` | 手が工程を始める手でない | None（調べない） |
| `_migration_move` | 計画に「すぐ移せる」がある | `ok` の結果で、`next` に `ndf records issues migrate --root <作業場所> --with-settings`（worktree のとき）を入れる |
| `_migration_move` | 「すぐ移せる」が無く、「承認待ち」がある | `stopped`（`needs_human`）。`items` に移す一覧、`next` に `ndf records issues answer --operation migrate ...` |
| `_migration_move` | 「承認待ち」か「移せない」に、スプリントの Issue の番号を名前に持つファイルがある | `stopped`（`needs_human`）。ファイルと理由 |
| `_migration_move` | 「移せない」だけ | None。理由を `d.warnings` へ |
| `_migration_move` | 何も無い | None |

調べる作業場所は、スプリントの文脈に worktree のパスがあればその worktree、無ければ `d.cwd` のメインディレクトリである（決定 3）。手が工程を始めるときだけ調べるのは、1 回の `_drive` で手が最大で工程の数の 3 倍ほど回り、そのたびに作業場所を走査しないためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_migration_move` | 作業場所を読めない | worktree が消えた・権限 | `issues_cmd.scan` | 既定値で続ける（警告を足して None） | `warnings` に理由 | 次の `next` で打ち直す |
| `_migration_move` | `git ls-files` が失敗 | Git の誤り | `issues_cmd.scan` | 同上 | 同上 | 同上 |

読めないときに工程を止めないのは、決定 4 の「別の Issue の文書や一時的な失敗のために新しいスプリントを止めない」と同じ理由である。スプリント自身の要求仕様書を読めなければ、次の工程が今と同じ止まり方をする。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_migration_move` | `Drive.warn`・`result.stopped`・`_cmd` | `run.py` を読んだ | 使う。警告と結果の組み立ては今の関数で行い、計画は `issues_decide.migration_plan`、走査は `issues_cmd.scan` を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_migration_move` | すぐ移せるものがあると `migrate` を返す。`next` と `work` の両方で通る | 移せないものだけなら警告を付けて次の工程。`migrate` を返し続けない | スプリントの Issue のファイルが承認待ちで止まる。作業場所を読めなくても工程は止まらない |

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
| `migration_plan` | `domains/records/issues_decide.py` | 新設 | `(seen: Scan, approved: Mapping[str, str], records: Sequence[MoveRecord], where: str) -> MigrationPlan` | 旧い形のファイルと参照を「すぐ移せる」「承認待ち」「移せない」に分ける |
| `ref_rewrites` | `domains/records/issues_decide.py` | 新設 | `(refs: Sequence[GlossaryRef], records: Sequence[MoveRecord], digests: Mapping[str, str]) -> dict[str, str]` | 移行の記録に組があり、移し先の SHA-256 が記録と同じ参照だけを、語 → 新しいパスで返す |
| `migrate_resume` | `domains/records/issues_decide.py` | 新設 | `(stage: Optional[str]) -> tuple[str, ...]` | 移行の記録の段階から、行う手順（`build`・`branch`・`index`・`worktree`）を返す |
| `cleanup_resume` | `domains/records/issues_decide.py` | 新設 | `(origin: bool, quarantine: bool) -> str` | 「退避前」の行の続け方（`move`・`verify`・`verify_keep_origin`・`missing`）を返す |
| `purge_rows` | `domains/records/issues_decide.py` | 新設 | `(rows: Sequence[QuarantineRow], approval: Approval) -> list[QuarantineRow]` | 「照合済み」で、承認の一覧の識別子と SHA-256 の組に合う行だけを返す |
| `refused` | `domains/records/issues_decide.py` | 新設 | `(refusals: Sequence[Refusal], key: RefusalKey) -> bool` | リポジトリ・作業場所・操作・パス・SHA-256 の組が、前回の拒否と同じかを返す |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `stale_items` | ディレクトリの番号のどれかが `unread` | `unreadable`（ほかの番号が閉じていても `stale_docs` にしない） |
| `stale_items` | 番号がすべて読めて、すべて閉じている | `stale_docs`。`entries` はファイルごとの `{path, tracked, glossary_terms}` |
| `stale_items` | 番号のどれかが開いている | 行にしない |
| `verdict` | `unread` が空でない | （`stopped`, `github`） |
| `verdict` | `items` が 1 行以上 | （`stopped`, `check_failed`） |
| `verdict` | それ以外 | （`ok`, None） |
| `migration_plan` | 追跡しているファイルで、`where` が worktree で、移し先が空 | すぐ移せる |
| `migration_plan` | 追跡しているファイルで、`where` がメインディレクトリ | 行にしない（決定 3 の表の 3 行目。動かさない） |
| `migration_plan` | 追跡していないファイルで、承認済みの一覧にあり SHA-256 が同じ | すぐ移せる |
| `migration_plan` | 追跡していないファイルで、承認済みの一覧に無いか SHA-256 が違う | 承認待ち |
| `migration_plan` | `migrated_path` が None、または移し先にファイルがある | 移せない（理由は `undetermined` か `conflict`） |
| `migration_plan` | 用語集の参照で、`ref_rewrites` が新しいパスを返す | すぐ移せる。返さなければ移せない（理由は `unrecorded`） |
| `migrate_resume` | 記録が無い・ブランチ済みでない | `build`・`branch`・`index`・`worktree` |
| `migrate_resume` | ブランチ済み | `index`・`worktree` |
| `migrate_resume` | インデックス済み | `worktree` |
| `migrate_resume` | 完了 | 空 |
| `cleanup_resume` | 元あり・退避先なし | `move`（実行の条件を確かめ直してから） |
| `cleanup_resume` | 元なし・退避先あり | `verify` |
| `cleanup_resume` | 元あり・退避先あり | `verify_keep_origin`（元のファイルは移さない） |
| `cleanup_resume` | 元なし・退避先なし | `missing` |

- 計算量の注意: どの関数も、渡した行の数に比例する。GitHub とファイルを読まない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `FileSeen` | 型（`path`・`tracked`・`sha256`・`glossary_terms`） | `issues_decide.py` | — |
| `IssueDir` | 型（`path`・`numbers`・`entries`） | `issues_decide.py` | — |
| `GlossaryRef` | 型（`term`・`path`。用語集の `pending_source`） | `issues_decide.py` | — |
| `MoveRecord` | 型（`source`・`target`・`sha256`） | `issues_decide.py` | — |
| `Scan` | 型（`files`・`refs`・`existing`。1 つの作業場所の走査の結果） | `issues_decide.py` | — |
| `MigrationPlan` | 型（`ready`・`awaiting`・`blocked`。行は `{path, target, tracked, sha256, reason}`） | `issues_decide.py` | — |
| `QuarantineRow` | 型（`list_id`・`path`・`sha256`・`quarantine`・`state`） | `issues_decide.py` | — |
| `CATEGORIES` | 定数 | `issues_decide.py` | `legacy_layout`・`legacy_reference`・`stale_docs`・`unreadable`・`moved`・`left`・`quarantined`・`restored`・`preserved`・`missing`・`skipped`・`purged` |
| `MIGRATE_STAGES` | 定数 | `issues_decide.py` | `built`・`branched`・`indexed`・`done` |
| `QUARANTINE_STATES` | 定数 | `issues_decide.py` | `pending`（退避前）・`verified`（照合済み）・`restored`（復元済み）・`preserved`（衝突で保全）・`missing`（見つからない）・`purged` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `issue_dirs`・`stale_items`・`legacy_items`・`verdict` | `records.close_decide`・`cleanup_stage`（閉じる課題の判定） | `grep -rn "closed\|state" plugins/ndf/src/ndf/domains/records/*_decide.py` | 使えない。PR から閉じる課題を読む判定で、ディレクトリと番号の開閉の判定ではない |
| `migration_plan`・`ref_rewrites` | `spec_decide.plan_glossary`（用語の保存元の付け替え） | `spec_decide.py` を読んだ | 付け替えの適用（`apply_plan`）だけを使う。どの参照を書き換えるかの判定は移行の記録で決まるので新設する |
| `migrate_resume`・`cleanup_resume` | `requirements_stage` の移送の段階（`MoveStep`） | `requirements_stage.py` を読んだ | 使えない。移送の事象に結び付いた段階で、移行と片付けの段階と違う |
| `purge_rows`・`refused` | 無し | `grep -rn "purge\|refus" plugins/ndf/src/ndf/domains/records` | 新設する |

`category` の値は結果 JSON に出るので、`records.result.schema.json` の列挙と同じ値にする。値の正本はスキーマで、`issues_decide.py` はスキーマから読む（`contracts.load_as`）。2 か所に同じ列挙を持たないためである。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `issue_dirs` | Issue のディレクトリごとにまとめる | ファイルの無いディレクトリを含めない。番号の無いディレクトリを含めない | — |
| `legacy_items` | 旧い形のファイルと参照の行 | 番号を持たない直下の文書を行にしない | — |
| `stale_items` | 全部閉じたディレクトリを返す。追跡の有無が混ざったディレクトリで `entries` がファイルごとの `tracked` を返す | 1 つでも開いていれば返さない（受け入れ条件 13） | 一部の番号を読めないとき、読めた分の `stale_docs` と読めなかった分の `unreadable` を一緒に返す |
| `verdict` | `ok` | 旧い形だけで `check_failed` | 読めない番号で `github`。`ok` を返さない |
| `migration_plan` | 3 つの分類 | メインディレクトリの追跡しているファイルを動かさない | 行き先が決まらない要求仕様書は移せない |
| `ref_rewrites` | 記録と SHA-256 が同じ参照だけ | 旧いパスが無く新しいパスがあるだけでは書き換えない | 記録と中身が違う |
| `migrate_resume`・`cleanup_resume` | 表の各行 | 完了で空 | — |
| `purge_rows` | 照合済みで承認に合う行 | 同じパスに同じ中身を作り直しても古い承認を使わない | 退避前・衝突で保全・復元済みの行を返さない |
| `refused` | 同じ組で真 | 別の作業場所の同じファイルで偽 | 中身が変われば偽 |

## issues_cmd

満たす決定: 決定 3・4・5・7、受け入れ条件 1・10・11・12

分け方の理由: ファイル・Git・GitHub・進捗の保存先を読み書きする処理をここに集め、判定は `issues_decide` に渡す。`migrate` のコミットを作る関数（`commit_moves`）と、利用者のインデックスと作業ツリーを動かす関数（`apply_moves`）を分けるのは、決定 3 の手順 1〜3 と 5〜7 の間に記録を書いて再開の境にするためである。上書きしない移動（`rename_noreplace`）は `migrate` と `cleanup` の両方で使うので 1 つにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `scan` | `domains/records/issues_cmd.py` | 新設 | `(root: Path) -> issues_decide.Scan` | 作業場所の `issues/` の直下と Issue のディレクトリのファイル、`git ls-files -- issues` の追跡の有無、用語集の `pending_source` を読む |
| `issue_states` | `domains/records/issues_cmd.py` | 新設 | `(hub: GitHub, numbers: Iterable[int]) -> tuple[dict[int, bool], frozenset[int]]` | 番号ごとの閉じているかを `aliased_partial` 1 回で読み、読めなかった番号を返す |
| `check` | `domains/records/issues_cmd.py` | 新設 | `(roots: Sequence[Path], hub: Callable[[Path], GitHub]) -> dict[str, Any]` | 作業場所ごとに `scan` し、番号を重複なく集めて `issue_states` を 1 回呼び、行と `verdict` から結果 JSON を作る |
| `migrate` | `domains/records/issues_cmd.py` | 新設 | `(root: Path, *, dry_run: bool, with_settings: bool, st: Optional[store.Store]) -> dict[str, Any]` | 移行の計画を作り、追跡しているファイルをコミットで、承認済みの追跡していないファイルを名前の変更で移し、参照を書き換える |
| `commit_moves` | `domains/records/issues_cmd.py` | 新設 | `(git: Git, pairs: Sequence[tuple[str, str]], rewrites: Mapping[str, bytes]) -> tuple[str, Optional[str]]` | 一時のインデックスで、名前の変更だけのコミットと参照の書き換えだけのコミットのオブジェクトを作り、差分を確かめて SHA を返す。ブランチは進めない |
| `apply_moves` | `domains/records/issues_cmd.py` | 新設 | `(root: Path, record: MigrateRecord, steps: Sequence[str]) -> list[dict[str, Any]]` | 記録の段階から、ブランチを進める・利用者のインデックスのパスを付け替える・作業ツリーのファイルを移すを順に行い、段階ごとに記録を書く |
| `cleanup` | `domains/records/issues_cmd.py` | 新設 | `(list_id: str, *, purge: bool, st: store.Store, main_dir: Path) -> dict[str, Any]` | 承認と実行の条件を確かめ、退避・照合・復元か、`--purge` の完全な削除を行う |
| `answer` | `domains/records/issues_cmd.py` | 新設 | `(st: store.Store, machine_id: str, op: str, root: Path, list_id: str, value: str, by: str) -> dict[str, Any]` | 回答を事象 `issues_answered` でスプリントへ追記し、拒否なら行ごとに `issues_refused` をリポジトリ単位で追記する |
| `rename_noreplace` | `domains/records/issues_cmd.py` | 新設 | `(src: WorkDir, name: str, dst: WorkDir, new: str) -> None` | 宛先にファイルがあれば失敗する名前の変更。`renameat2(RENAME_NOREPLACE)` が使えなければ `link` してから `unlink` する |
| `add_parsers` | `domains/records/issues_cmd.py` | 新設 | `(sub: argparse._SubParsersAction) -> None` | `issues check`・`migrate`・`cleanup`・`answer` を登録する |

- `scan`
  - 副作用: `git ls-files -z -- issues` を 1 回起動する。ファイルの SHA-256 を読む
- `issue_states`
  - 副作用: GitHub の GraphQL を `github.graphql-batch` 件ごとに呼ぶ（`aliased_partial`）
- `migrate`
  - 事前条件: 追跡しているファイルを移すのは worktree だけ（決定 3）。メインディレクトリでは追跡していないファイルだけを扱う
  - 事後条件: 作業場所の `issues/` の直下に、`left` で返したもの以外の旧い形のファイルが無い。移行の記録の段階が `done`
  - 副作用: 作業場所の追跡しない `.ndf/tmp/issues-migrate/`（保存先の表の `ndf-tmp`）に移行の記録を書く。ブランチを進める。利用者のインデックスを書き換える。ファイルを移す。`with_settings` のとき `.ndf/glossary.json` を書き換える
- `commit_moves`
  - 事後条件: 1 つ目のコミットと親の差分が `R100` だけで、2 つ目のコミットの差分が用語集の `pending_source` と `.ndf/glossary.json` の対象パスの値だけである。そうでなければ何も残さずに止まる
  - 副作用: `GIT_INDEX_FILE` を一時のファイルに向けた `read-tree`・`update-index --index-info`・`write-tree`・`commit-tree`。一時のファイルは抜けるときに消す
- `cleanup`
  - 事前条件: 回答が人（`by` が `human`）で、操作が `cleanup`、作業場所と一覧の識別子が同じ承認の事象がある
  - 副作用: メインディレクトリの追跡しない `.ndf/var/issues-cleanup/<一覧の識別子>/`（保存先の表の `ndf-var`）に、退避先と退避の記録を作る。ファイルを移す・戻す・消す
- `answer`
  - 副作用: 進捗の保存先へ事象を追記する。拒否の記録のステートマシン（階層 `repo`、名前 `issues`）が無ければ作る

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `scan` | `issues/` か Issue のディレクトリがリンク、ほかの利用者が差し替えられる | 手で置いた・別の利用者 | `open_resolved`・`check_unshared` | 呼び出し元へ返す | 呼び出し元が `precondition` で止まる（次の工程を決める処理は警告にする） | 読むだけなので打ち直せる |
| `scan` | `git ls-files` が失敗 | Git の誤り | 終了コード | 呼び出し元へ返す | 同上 | 同上 |
| `issue_states` | 読めない選択がある | GitHub の失敗・権限 | `aliased_partial` の `Unread` | 呼び出し元へ返す（読めなかった番号として） | `check` が `github` にする | 同上 |
| `check` | 開閉を一部か全部読めない | GitHub の失敗 | `issue_states` の `Unread` | 呼び出し元へ返す | `stopped`（`github`）。`unreadable` の行と、読めた分の行 | 何も書かないので打ち直せる |
| `check` | `--root` がリポジトリでない・`issues/` がリンク | 指定の誤り | `scan` | 止める | `stopped`（`invalid` か `precondition`） | 同上 |
| `migrate` | 移し元・移し先・`issues/`・Issue のディレクトリがリンクか、リポジトリの外を指す。所有者が違う | 手で置いた・別の利用者 | `scan` と移す直前（`open_resolved`・`check_owned`） | 止める | `stopped`（`precondition`）。何も書かない | 打ち直せる |
| `migrate` | 移し先にファイルがある | 衝突 | `migration_plan` と `rename_noreplace` | 既定値で続ける | 行を `left`（`reason` が `conflict`）。ほかは移す | 次の `check` が `legacy_layout` で知らせる |
| `commit_moves` | 差分が `R100` だけでない、参照の差分が対象の値以外を変える | 想定外の内容 | `git diff --name-status -M100%` と値の比べ | 止める | `stopped`（`precondition`）。ブランチもインデックスも変えない | 記録は `built` まで書かないので、打ち直すと最初から作る |
| `apply_moves` | ブランチを進めた後に止まる | 割り込み・ディスク | 段階ごとの記録 | 止める | `stopped`（`interrupted`） | 打ち直すと `migrate_resume` の段階から続ける |
| `cleanup` | 承認が無い・拒否・別の一覧の回答だけ | 回答の前に打った | 事象の読み出し | 止める | `stopped`（`precondition`）。何も移さない | 回答の後に打ち直す |
| `cleanup` | 退避の直前の確かめが合わない | 追跡された・Issue が開いた・参照が増えた・中身が違う | 行ごとの確かめ | 既定値で続ける | 行を `skipped`。ほかの行は続ける | その行は次の `check` でもう一度提案する |
| `cleanup` | 照合が合わない | 退避の後に差し替わった | 退避先の SHA-256 | 既定値で続ける | 行を `restored`。戻せなければ `preserved` | `restored` の行は片付け済みとして扱わない |
| `cleanup` | 途中で止まる | 割り込み | 退避の記録 | 止める | `stopped`（`interrupted`） | 打ち直すと `cleanup_resume` で続ける |
| `answer` | 回答を書けるスプリントが無い | `--machine` も `NDF_STAGE_INPUT` も無い、完了か中止 | 記録の読み出し | 止める | `stopped`（`precondition`） | 打ち直せる |
| `rename_noreplace` | 宛先がある | 衝突 | `EEXIST` | 呼び出し元へ返す | 呼び出し元が `left` か `preserved` にする | 元のファイルは動かない |

`apply_moves` の止まりを `interrupted` にするのは、ブランチ済みの後は打ち直しで続けられることを、利用者と次の工程に伝えるためである。`commit_moves` の止まりは何も残さないので、打ち直しで最初から作る `precondition` にする。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ作業場所への 2 つの `migrate` | ブランチ・インデックス・移行の記録 | 作業場所ごとのファイルのロック（`.ndf/tmp/issues-migrate/lock`。`filelock` で `timeout=0`） | 取れなければ `store_in_use` で止まる。記録の段階から続けるので 2 回打っても結果は同じ |
| `migrate` と利用者の `git` の操作 | インデックス | 利用者のインデックスは手順 6 で付け替えるだけにし、`git` の `index.lock` を取る（`update-index` が取る） | 付け替えの前に止まっても、記録が `branched` なので 6 から続く |
| 同じ一覧への 2 つの `cleanup` | 退避の記録・退避先 | 一覧ごとのファイルのロック（`.ndf/var/issues-cleanup/<一覧の識別子>/lock`） | 取れなければ `store_in_use`。退避の記録から続ける |
| `check` と `migrate`・`cleanup` | 作業場所のファイル | 取らない | `check` は読むだけなので、途中の状態を見ても次の `check` で正しい結果になる |

ロックをファイルに置くのは、移送（`requirements_stage.move_one`）が同じ形でロックを取っていて、プロセスが落ちてもロックが残らないためである。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `check`・`migrate`・`cleanup` | 行（`category`・`path`・`numbers`・`reason`・`root`） | 結果 JSON | ファイルの本文 |
| `answer` | 回答者・経路・操作・作業場所・一覧の識別子・回答 | 進捗記録（事象 `issues_answered`） | 一覧の行の本文 |
| `answer`（拒否） | リポジトリ・作業場所のパス・操作・パス・SHA-256 | 進捗記録（事象 `issues_refused`） | 同上 |
| `migrate` | 作ったコミット・元の `HEAD`・付け替えるパスの組・段階 | 移行の記録（`.ndf/tmp/issues-migrate/`） | — |
| `cleanup` | 一覧の識別子・パス・SHA-256・退避先・状態 | 退避の記録（`.ndf/var/issues-cleanup/<一覧の識別子>/`） | — |

追跡していないファイルの名前は、結果 JSON と手元の記録にだけ出し、PR の本文には出さない（決定 5）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `issue_states` | `GitHub.aliased_partial`・`GitHub.nodes`・`issues_gh.issue_state` | `adapters/github.py` を読んだ | `aliased_partial` を使う。`nodes` は途中の失敗で読めた分も返さず、`issue_state` は番号ごとに 1 回呼ぶので使わない（設計書の入出力のコントラクト） |
| `scan` | `requirements_docs.worktree_candidates` の開き方・`worker_paths.open_resolved`・`open_existing_subdir`・`check_unshared` | `requirements_docs.py` を読んだ | 開き方の関数を使う。番号を決めずにディレクトリを列挙するので、`worktree_candidates` そのものは使えない |
| `commit_moves` | `adapters/git_isolated.isolated_env`（`GIT_INDEX_FILE` を持つ環境） | `grep -rn GIT_INDEX_FILE plugins/ndf/src` | 使わない。利用者の設定を読まない別の Git ディレクトリを作る関数で、作業場所のオブジェクトへコミットを書く移行には合わない。`Git` に環境変数を渡して一時のインデックスだけを差し替える |
| `rename_noreplace` | 無し | `grep -rn "RENAME_NOREPLACE\|renameat2" plugins/ndf/src` | 新設する |
| `answer` | `run.answer`・`recover` の `--by` | `run.py`・`recover.py` を読んだ | `run.answer` は工程が回答を待っているときしか書けないので使わない。事象の追記は `store.append_events` を使う |
| `check` | `result.result`・`result.stopped` | `contracts/result.py` を読んだ | 使う。結果 JSON の組み立ては今の関数で行う |
| `apply_moves` | `Git.run`（`update-ref`・`update-index`） | `adapters/git.py` を読んだ | 使う。ブランチは `update-ref <ref> <新> <元>` で元の値を確かめて進める |
| `add_parsers` | `requirements_cmd.add_parsers` | `records/cli.py` を読んだ | 同じ形にする（`cli._parser` から呼ぶ） |
| `cleanup` の行ごとの確かめ | `requirements_stage._stash_dir`（移送の退避先） | `requirements_stage.py` を読んだ | 退避先の開き方は使う。移送の段階の記録は移送の事象に結び付いているので使わない |
| `migrate` の参照の書き換え | `records.glossary.load`・`spec._glossary` | `spec.py` を読んだ | `glossary.load` と、文書の作り直し（`glossary.render`）を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `check` | 旧い形と閉じた Issue の文書の両方の行。結果がスキーマの検証を通る | `--root` を 2 つ渡して照会は 1 回。ファイルを持たない Issue のディレクトリを数えない | 開閉を読めないとき `github` で止まり `ok` を返さない |
| `migrate` | 移した後、直下に `issue-` で始まるファイルが無い。用語集の参照が書き換わる | 2 回打っても同じ。`--dry-run` は何も書かない | 移し先の衝突で `left`。リンクの境界で `precondition` |
| `commit_moves` | 1 つ目は `R100` だけ、2 つ目は対象の値だけ | 利用者のインデックスに無関係なステージや対象のステージがあっても載らない | 確かめる前にブランチを進めない |
| `apply_moves` | ステージした中身が新しいパスに残る | ブランチ済み・インデックス済みで止めた後の打ち直しで、残りだけを行う | 二重に付け替えない |
| `cleanup` | 承認の後に退避して照合する | 4 つの状態から打ち直して続く。`--purge` は照合済みで承認に合う行だけを消す | AI の回答・拒否・別の一覧では何も移さない。宛先を上書きしない |
| `answer` | 承認と拒否が回答者・経路・一覧の識別子とともに残る | 拒否を次のスプリントでも読める | スプリントが無いと止まる |
| `rename_noreplace` | 移る | `renameat2` が無い環境で `link`・`unlink` | 宛先があると元が動かない |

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
| 失敗の扱い | 結果の `status` が `ok` でなければ失敗にする（`stopped` の `github` も失敗にする。受け入れ条件 12） |

必須のチェックの照合（`required-checks-check`）に当たるかは、設計書の「未確認のまま残ること」のとおり実装で確かめる。

## 手順書 28 本

満たす決定: 決定 1・3・4、受け入れ条件 2・3・14

分け方の理由: 手順書は関数を持たないので、変えることを 2 つに分ける。

| 変えること | 手順書 |
| --- | --- |
| 文書のパスの例を新しい形で書く（`issues/<番号>/requirements.md` など） | 「設計の結果」に載る `plugins/ndf/skills/` の下の手順書のすべてと `plugins/ndf/contracts/worker/document-rebuild.md` |
| `check` と結果ごとの扱い（決定 4 の表）を足す。片付けの手順（決定 5）と、追跡していないファイルを退避する前の人への質問の文を足す | `plugins/ndf/skills/worktree/SKILL.md` |
| 旧い形のファイルを見つけたら `migrate` を打つことと、`answer` で回答を記録することを足す | `plugins/ndf/skills/restart/SKILL.md`・`plugins/ndf/skills/development-workflow/SKILL.md` |

パスの例は `issue_docs` の関数が返す形と同じにする。手順書のパスの形は検査しない（`.md` の文言を照らすテストは書かない）。

## 設定 .ndf/glossary.json

満たす決定: 決定 3、受け入れ条件 5

分け方の理由: 用語集の検査の対象パスを、旧い形の glob（今の `issues/*-requirements.md`・`issues/*-design.md`・`issues/*-design-decisions.md`・`issues/*-design-detail.md` の 4 つ）から、新しい形（`issues/*/requirements.md`・`issues/*/design.md`・`issues/*/design-decisions.md`・`issues/*/design-detail.md`）へ変える。このリポジトリの設定は、この変更の実装の中で `migrate --with-settings` が書き換える（決定 3）。利用先のリポジトリの設定は、利用先で `migrate --with-settings` を打ったときに書き換わる。

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 対象パスの glob（`check.paths`） | 設定値 | `.ndf/glossary.json` | `issues/*/requirements.md`・`issues/*/design.md`・`issues/*/design-decisions.md`・`issues/*/design-detail.md` |

`migrate` は、対象パスの値が旧い形の glob と一致するときだけ新しい形に置き換える。利用者が独自に書いた glob は書き換えず、`legacy_reference` の行に残す。利用者の設定を推測で書き換えないためである（C7）。
