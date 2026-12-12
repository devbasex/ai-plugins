# 工程「実装」: スプリントの途中で承認した設計のユニットも実装するの詳細設計（#5267）

元の設計書は [design.md](./design.md) です。パスは、断りの無いかぎり `plugins/ndf/` からの相対です。

## モジュールマップ

```text
plugins/ndf/src/ndf/
├── progress/
│   ├── add_design.py *        # ndf progress add-design
│   ├── add_import.py *        # ndf progress next が呼ぶ取り込みと後処理
│   ├── command.py             # サブコマンドの登録
│   ├── run.py                 # next から取り込みを呼ぶ・デプロイの開始の排他・完了の照合
│   ├── design_record.py       # 元の承認と有効な追加・承認の世代・取り込み待ち
│   ├── plan_runs.py           # SprintPlan に追加と世代を持たせる
│   ├── units_guard.py         # sprint_plan が追加と世代を埋める・完了の照合
│   ├── units_invoke.py        # 一覧の作り直し（呼び出しだけを足す）
│   ├── units_read.py          # units.json の世代・世代の無い一覧の確かめ・一覧に無いユニット
│   └── gate/
│       ├── entry.py           # Move を受けずに質問と承認資料を作る部品
│       └── answering.py       # 追加の設計の質問への回答の照合
├── core/plan/review_units_decide.py   # Unit に承認した HEAD を持たせる
└── domains/
    └── records/
        ├── cleanup_stage.py           # 閉じる Issue に、取り込みの記録の Issue を足す
        └── cli.py                     # cleanup-stage に --machine を足す
```

依存の向き: `run.py` → `add_import.py` → `design_record.py`・`store.py`。`add_design.py` → `design_record.py`・`gate/entry.py`・`store.py`。`gate/answering.py` → `design_record.py`。`units_guard.py` → `design_record.py`・`plan_runs.py`。`units_invoke.py` → `plan_runs.py`・`units_read.py`・`review_units_decide.py`。`domains/records/cli.py` → `progress/design_record.py`・`domains/records/cleanup_stage.py`（`cli.py` は今も `progress` の `store`・`command` を import している）。`design_record.py` は `add_import.py`・`add_design.py` を import しないので、循環はありません。

分け方の理由: 取り込みは `run.py`（983 行）に置くと行数の上限（1,000 行）を超えます。そのため、設計書のとおり `add_import.py` に置き、`run.py` は呼び出しと排他だけを持ちます。承認の記録を読む関数（元の承認・追加・世代・取り込み待ち）は `design_record.py` だけに置き、`add_design`・回答・取り込み・工程「実装」が同じ読み方を使います（決定 2）。`units_invoke.py`（996 行）には呼び出しの差し替えだけを置き、判定は `units_read.py` に置きます。`units_invoke.py` の行数を増やさないため、今の `approved_texts` と `_task_texts` を `units_read.py` へ移し、空いた行に呼び出しを足します。

事象の扱い: この詳細設計では、取り込みに関わる事象を新しい事象の種類にせず、工程の行に結び付けない（`row_key` を持たない）`outputs_recorded` の事象として、ステートマシン全体へ記録します。取り込みに関わる事象は、取り込みの準備・準備の取り消し・追加の取り込み・追加の承認の失効・知らせの準備・知らせの投稿・後処理の完了・取り込まずに入ったマージです。`outputs_recorded` は今もスプリントの文脈を変える唯一の事象です（`run_view.View.context` が `stages.recorded_outputs` で重ねる）。工程の行に結び付けない出力は、工程の開き直しで消えません（`stages.recorded_outputs` が開き直しで切るのは、`row_key` を持つ、工程の行に結び付いた出力だけである）。種類を足すと事象のコントラクト（`contracts/workflow/progress.json`）を変えることになり、設計書の触るファイルに無いためです。事象の中身は `payload` の `added_design` に置き、`outputs` には Issue の並びを変える取り込みだけが `issues` を載せます。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `src/ndf/progress/add_design.py` | 新設 | PR とユニットのファイルを確かめ、追加の設計の質問を作る | `design_record`・`gate/entry`・`store`・`units_files` | モジュール | `cmd_add_design`・`added_dirs`・`refusal`・`added_target`（新設） |
| `src/ndf/progress/add_import.py` | 新設 | 取り込み待ちを調べ、取り込み・失効・再開・後処理を行う | `design_record`・`store`・`adapters/git`・`adapters/github` | モジュール | `import_pending`・`resume_prepared`・`blocker`・`merge_changes`・`notice_body`・`notice_done`・`merge_commit`・`push_merge`・`after_import`・`sync_worktree`・`report_pull`・`notify_sprint_pull`（新設） |
| `src/ndf/progress/command.py` | 変更 | `add-design` を登録する | `add_design` | モジュール | パーサーの組み立て（登録の行だけ） |
| `src/ndf/progress/run.py` | 変更 | `next` から取り込みを呼び、デプロイの開始を `approval_lock` の中で書き、工程「実装」の完了で照合する。スプリントを完了する前に残った知らせを 1 回試す | `add_import`・`units_guard` | モジュール | `advance`・`_start_once`・`_finish_stage`・`_complete`（変更） |
| `src/ndf/progress/design_record.py` | 変更 | 元の承認の記録と有効な追加・承認の世代・取り込み待ちを読む | `run_view`・`store` | モジュール | `added_records`・`pending_additions`・`prepared_imports`・`approval_generation`・`approved_records`・`imported_issues`・`deadline_reason`（新設）、`mismatches`（変更） |
| `src/ndf/progress/plan_runs.py` | 変更 | 工程の呼び出しに追加と世代を持たせる | 無し | `SprintPlan` | フィールドを足す |
| `src/ndf/progress/units_guard.py` | 変更 | `SprintPlan` の追加と世代を埋め、完了の照合を返す | `design_record`・`plan_runs` | モジュール | `sprint_plan`（変更）、`completion_gaps`（新設） |
| `src/ndf/progress/units_invoke.py` | 変更 | 承認の世代が違えば一覧を作り直し、ユニットごとの HEAD から本文を読む | `units_read`・`plan_runs` | モジュール | `run_stage`・`_units_from_files`・`_held_lineup`・`_announced`（変更）、`approved_texts`・`_task_texts`（`units_read.py` へ移す） |
| `src/ndf/progress/units_read.py` | 変更 | `units.json` の世代、世代の無い一覧の確かめ、一覧に無いユニットを扱う | `review_units_decide`・`units_files` | モジュール | `unit_json`・`unit_from`（変更）、`reusable_without_generation`・`unlisted_units`・`approved_texts`・`task_texts_or_stop`（新設か移設） |
| `src/ndf/progress/gate/entry.py` | 変更 | 承認ゲートの待ちでなくても、質問と承認資料と回答の `routes` を作る | 今の部品 | モジュール | `present_question`（新設）、`present`（変更） |
| `src/ndf/progress/gate/answering.py` | 変更 | 追加の設計の質問への回答を、元と同じ照合と追加の条件で記録する | `design_record` | モジュール | `_matching_question`・`_check_answer`（変更） |
| `src/ndf/core/plan/review_units_decide.py` | 変更 | ユニットに、承認した HEAD を持たせる | 無し | `Unit` | フィールドを足す |
| `src/ndf/domains/records/cleanup_stage.py` | 変更 | PR が閉じる Issue に、呼び手が渡した取り込みの記録の Issue を足す | 無し | モジュール | `closing_issues`・`record_cleanup_stage`（変更） |
| `src/ndf/domains/records/cli.py` | 変更 | `ndf records cleanup-stage` が `--machine` を受け、取り込みの記録の Issue を渡す | `design_record`・`cleanup_stage` | モジュール | `_cleanup_stage`（変更）、パーサーの組み立て |
| `skills/merged/SKILL.md` | 変更 | `ndf records cleanup-stage` にスプリントのステートマシンの ID を `--machine` で渡す | 無し | 無し | 無し |
| `docs/contracts/commands.md` | 変更 | `ndf progress add-design` の引数と結果を載せる | 無し | 無し | 無し |
| `skills/development-workflow/references/approval-answer.md`・`skills/progress-tracking/SKILL.md` | 変更 | 途中で足す設計 PR は `add-design` で問い、承認後は `next` を打つと定める | 無し | 無し | 無し |
| `tests/progress/test_add_design.py` | 新設 | 質問の作成・回答・取り込み・失効・再開を縛る | `add_design`・`add_import` | 無し | 無し |
| `tests/progress/test_units_run.py`・`tests/progress/test_units_invoke.py` | 変更 | 一覧の作り直しと完了の照合を縛る | `units_invoke`・`units_guard` | 無し | 無し |

クラス図は設計書の「構成要素」の図を指し、描き直しません。

## 追加の設計を扱うサブコマンド `ndf progress add-design`

満たす決定: 決定 1、決定 3、決定 5、受け入れ条件 1・4、不変条件 I2

分け方の理由: PR の変更の一覧から足す Issue を決め、許さない変更を見つける処理（`added_dirs`）と、受け付けるかの判定（`refusal`）は、純粋な関数にします。どちらも、GitHub と git を読む部分（`cmd_add_design`）から分けます。断る条件が多く、入力の組で単体テストするためです。質問と承認資料は、今の設計承認ゲートの部品を `gate/entry.py` の `present_question` に分けて呼びます。これで、資料の書き方を 2 か所に持ちません（決定 1 の「同じ回答の経路に載せる」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `cmd_add_design` | `src/ndf/progress/add_design.py` | 新設 | `(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]` | PR を 1 回読み、変更の一覧を git で求め、確かめを通れば質問を作り、結果 JSON を返す |
| `added_dirs` | 同上 | 新設 | `(changes: Sequence[Change], sprint: Collection[int]) -> AddedDirs` | 変更の全件に下の「変更の規則」を当て、足す番号とディレクトリ、断る理由と規則に外れたパスを返す |
| `changed_files` | 同上 | 新設 | `(g: Git, base: str, head: str) -> list[Change]` | `git diff --raw -z --no-renames --no-abbrev <base> <head>` を 1 回起動し、変更の種類・追加後のモード・パスを返す |
| `refusal` | 同上 | 新設 | `(v: View, pull: PullFacts, dirs: AddedDirs) -> Optional[str]` | 設計書の `refused` の条件を上から順に当て、最初に当たった理由を返す |
| `added_target` | 同上 | 新設 | `(v: View, pull: PullFacts, dirs: AddedDirs, tree: units_files.Tree) -> dict[str, Any]` | 元の記録と同じ形（PR・HEAD・対象の Issue・ユニット）の承認の対象を組む |
| `present_question` | `src/ndf/progress/gate/entry.py` | 新設 | `(st: store.Store, v: View, q: Question, observe: Observe, how: Presenting) -> dict[str, Any]` | 質問から承認資料と回答の `routes` を作る（今の `present` の中の部品を切り出す） |
| `present` | 同上 | 変更 | 変えない | 待ちの質問を組んだ後、`present_question` を呼ぶ |

- `cmd_add_design`
  - 事前条件: ステートマシンが設計承認ゲートを持つ（`design_record.required`）
  - 事後条件: `waiting` のときは、質問の ID `ndf-gate:1:add:<PR>` の質問と承認資料が保存されている。質問は、質問を作った時点の元の承認の回答の事象の番号（`base_seq`。`design_record.approval_seq_of` の値）を持つ。承認の記録・マージ・取り込みは無い
  - 副作用: GitHub の読み取り（PR 1 回）、git の取得（PR の HEAD とスプリントブランチの先頭）、git の差分の読み取り（1 回）、承認資料のファイルの書き込み

変更の一覧は、GitHub のファイルの一覧（上限があり、件数でページが増える）ではなく、git で求めます。比べる 2 点は、スプリントブランチの今の先頭と PR の HEAD の merge-base と、PR の HEAD です。取り込みが入れる変更と同じものを見るためです。

#### 変更の規則

追加の設計の承認で入れてよいのは、新しい Issue の設計文書の追加だけです（決定 3）。取り込みは PR の HEAD の全体をマージするので、この規則は PR のすべての変更に当てます。1 件でも外れる変更があれば、外れたパスを理由に載せて断ります。

| 変更 | 扱い |
| --- | --- |
| 種類が追加（`A`）で、追加後のモードが通常のファイル（`100644`）で、パスが `issues/<番号の並び>/` の直下の `requirements.md`・`design.md`・`design-detail.md`・`plan.md`・`plan.units.json` のどれか。番号の並びのどの番号もスプリントに無い | 許す。番号とディレクトリを足す対象に入れる |
| 上の 5 つのパスへの追加でも、追加後のモードが通常のファイルでない（シンボリックリンク `120000`・gitlink `160000`・実行できるファイル `100755`） | 断る（文書でない） |
| 上の 5 つ以外のファイルの追加（新しい Issue のディレクトリの中でも、その下のディレクトリでも） | 断る（設計文書でない） |
| `issues/` の外の変更（実装のコード・ワークフロー・設定・手順書など） | 断る（実装はユニットのレビューを通して入れる） |
| 種類が変更（`M`）・削除（`D`）・種類の変更（`T`）の変更。パスによらない | 断る（既にあるファイルを変える） |
| 番号の並びに、スプリントにある番号を含むディレクトリへの追加 | 断る（今の Issue のユニットを変える） |
| 同じ番号が 2 つ以上のディレクトリにある | 断る |
| 許す変更が 0 件 | 断る（足す Issue が無い） |
| 足す Issue のディレクトリのどれかに、`plan.units.json` の追加が無い | 断る。そのディレクトリを理由に載せる（新しい Issue のユニットのファイルが無い） |

`--raw` で追加後のモードを読むのは、種類とパスだけでは、通常のファイル・シンボリックリンク・gitlink を区別できないためです。`--no-renames` を付けるので、名前の変更は削除と追加の 2 件として現れ、削除の行で断られます。取り込みも、作ったマージのコミット（M）とスプリントブランチの先頭（T）の差分に同じ規則を当てます（「取り込み」の `blocker`）。質問の後にスプリントブランチが進み、merge-base が変わっても、実際に入る変更で確かめるためです。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `refusal` | 断る | 設計承認ゲートが無い・完了か中止・元の承認が無い・期限切れ・宛先かリポジトリが違う | 判定 | 止める | `stopped`（`refused`）、終了コード 1。理由を載せる | 何も書かない。打ち直せる |
| `added_dirs` | 断る | 「変更の規則」で断る変更がある | 判定 | 止める | `stopped`（`refused`）。規則に外れたパスと種類を載せる | 同上 |
| `added_target` | ユニットのファイルが確かめを通らない | 大きさの上限・受け入れ条件の割り当て | `units_files.check_collected` | 止める | `stopped`（`invalid`）。ファイルのパスと規則 | 同上 |
| `cmd_add_design` | 同じ PR の今の HEAD の承認があり、その `base_seq` が今の `approval_seq_of(v)` と同じ | 打ち直し | `design_record.pending_additions` と `added_records` | 書かずに返す | `ok`。次のコマンドに `ndf progress next` | 無し |
| `cmd_add_design` | PR を読めない | 通信の失敗・API の上限 | `GitHubError` | 止める | `stopped`（`infra_wait`） | 何も書かない。打ち直せる |

同じ PR と HEAD の承認があっても、`base_seq` が今の元の承認の番号と違えば、承認済みとしません。元の設計が承認し直された後の承認は取り込めないので、`ok` を返すと、案内された `next` がその承認を失効にするだけになるためです。この場合は新しい `base_seq` で質問を作り直し、`waiting` を返します。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `added_dirs` | すべての変更が「変更の規則」の 1 行目に当たり、足す各ディレクトリに `plan.units.json` の追加がある | 足す番号に入れる |
| `added_dirs` | 1 件でも断る行に当たる変更がある | 断る（決定 3）。当たった変更をすべて理由に載せる |
| `added_dirs` | 足すディレクトリのどれかに `plan.units.json` の追加が無い（`design.md` だけを足すなど） | 断る。そのディレクトリを理由に載せる |
| `refusal` | 工程「デプロイ」を始めた・スプリントの PR がベースブランチへマージされた | 断る。理由は設計書の「スプリントの成果は出荷の手続きに入った…」 |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `AddedDirs` | 型（`numbers`・`dirs`・`reason`・`outside`） | `add_design.py`（`add_import.py` も import する） | 無し |
| `Change` | 型（`status`・`mode`・`path`）。`mode` は追加後のモード | 同上 | 無し |
| `DESIGN_FILES` | 定数（新しい Issue のディレクトリに許すファイル名） | 同上 | `("requirements.md", "design.md", "design-detail.md", "plan.md", "plan.units.json")` |
| `PullFacts` | 型（`repo`・`number`・`state`・`base`・`head`・`files`・`merged`） | `add_design.py`（`add_import.py` も import する） | 無し |
| `ADDED_KIND` | 定数（回答の事象の `payload.kind`） | `design_record.py` | `"added_design"` |
| `added_gate_id` | 関数（質問の ID） | `design_record.py` | `ndf-gate:1:add:<PR>` |

質問の ID を元の設計承認ゲートの ID と分けるのは、`approved_of` が工程「ドキュメントレビュー」の最新の回答を元の承認として読むためです。追加の回答の事象は `payload.kind` を `ADDED_KIND` にし、`approved_of` の読み取り（`kind` が `listen` の回答）に入りません。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `added_dirs` | `units_files.paths_naming`・`find_paths` | `grep -n "def paths_naming\|def find_paths" core/plan/units_files.py` | 使う（ディレクトリ名から番号を読む規則を共有する） |
| `added_target` | `design_record.build`・`_record` | `grep -n "def build\|def _record" progress/design_record.py` | 使う（記録の形を共有する） |
| `present_question` | `gate/entry.present` | `sed -n 164,224p progress/gate/entry.py` | 使えない。`run.decide` の待ちの手を前提にする。中の部品（資料の書き出し・`routes`）を切り出す |
| `refusal` | `design_record.required` | `grep -n "def required"` | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `added_dirs` | `issues/5250/` と `issues/5250-5256/` の形を読む | `issues/52500/` を `5250` と読まない | 今の Issue を含む・同じ番号が 2 つ・`design.md` だけを足してユニットのファイルが無い・文書のパスにシンボリックリンクか gitlink を足す・新しい設計文書と一緒に実装のコードかワークフローを足すか変える・既存の設計文書を変える・名前の変更で断る |
| `refusal` | 実装の前・実行中・終了で受け付ける | デプロイの開始の直前 | デプロイの後・スプリントの PR のマージの後・宛先違い |
| `cmd_add_design` | 作業のプロセスが動いていても `waiting` と `routes` を返し、承認を書かない | 同じ HEAD で今の `base_seq` の承認があれば `ok`。元の設計を承認し直した後なら、同じ HEAD の承認があっても `waiting` で問い直す | 確かめを通らないユニットのファイルで `invalid` |

## 承認の回答

満たす決定: 決定 1、決定 5、不変条件 I2

追加の設計の質問への回答は、提示した対象と資料の照合だけを今の経路と共有し、回答が起こす状態の変化は元の設計承認ゲートと分けます。

分け方の理由: 照合（今の対象と回答した者が見た対象の比較 `Target.differs`、提示した対象と提示の識別子の比較 `_check_presented`）を 2 本に分けると、元の設計と追加の設計で照合がずれます。一方、今の回答の経路は、回答から工程の状態を変えます。`_answer_effects` は終了した工程への却下から開き直しを作ります。`_drafts` は工程の出力・Issue の除外・`design_pr` の確定の事象も作ります。追加の質問の工程は終了した工程「ドキュメントレビュー」なので、`payload.kind` を変えるだけでは、追加の設計の却下が元の設計レビューを開き直します。そこで、`_needs_stopped_work`・`_check_answer`・`_drafts` の先頭で質問の ID が `added_gate_id` の形かを見て、追加の質問だけの分岐へ進めます。`_needs_stopped_work` は今、待ちの外の質問への却下に、工程を流す作業が止まっていることを求めます。追加の質問は工程を開き直さないので、この判定から外します。受け付けの期限は `approval_lock` の中で `design_record.deadline_reason` を呼んで確かめ、`next` の取り込みと同じ関数を使います。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_matching_question` | `src/ndf/progress/gate/answering.py` | 変更 | 変えない | 質問の ID が `added_gate_id` の形なら、`add_design` が保存した質問を読む |
| `_check_answer` | 同上 | 変更 | 変えない | 追加の設計の質問なら `_check_added` へ進め、元の設計承認ゲートの判定（`_answer_effects`・`_purpose`・`_plan_reopen`・`design.answer_extra`）を通さない |
| `_check_added` | 同上 | 新設 | `(v: View, q: Question, a: Answer, ports: _Ports, root: Path) -> _Checked` | 下の「追加の質問の回答で許すもの」を確かめ、照合を通った回答を返す。`effects` は空（開き直し・失敗・遅れの扱いが無い）、`planned` は None |
| `_drafts` | 同上 | 変更 | 変えない | 追加の質問なら、回答の事象 1 つ（`run.answered_event`）だけを返す |
| `_needs_stopped_work` | 同上 | 変更 | 変えない | 追加の質問なら偽を返す（作業が動いていても、却下を回答の事象だけで記録する） |

- `_check_answer`
  - 事前条件: `approval_lock` を持っている
  - 事後条件: 追加の設計の回答の事象は、`payload.kind` が `ADDED_KIND` で、値（承認か却下）・`base_seq`・PR・HEAD・対象の Issue・ユニットを持つ。ほかの事象は書かない

#### 追加の質問の回答で許すもの

| 項目 | 承認（`approved`） | 却下（`rejected`） |
| --- | --- | --- |
| 選べる値 | 質問の選択肢は承認と却下の 2 つだけ。ほかの値は断る | 同左 |
| `--by` | `human`（利用者本人の回答）だけを受ける。MVV 判定で承認ゲートを省く経路の回答（`--by service:mvv`）と、オーガナイザーが利用者の回答を中継する経路の回答（`--by organizer`）は断る。ほかの値（`conductor` など）も断る | 同左 |
| `--reason` | 任意 | 必須 |
| 提示した対象と資料 | 提示の記録（`read_presented`）がそろい、回答に提示の時点の HEAD（`--head`）・資料の SHA-256（`--material-sha256`）・提示の識別子（`--presentation`）のすべてがあるときだけ受ける。CLI の `--require-presented` の有無によらず、`_check_added` が欠けを断る。`observe` で今の対象を読み、`Target.differs`（資料の SHA-256 を含む中身の比較）と `_check_presented`（提示した対象と識別子の比較）の両方で照らす。提示の記録が無いか、どれかが違えば何も書かずに断る | 提示の記録（`read_presented`）がそろい、回答の提示の識別子と資料の SHA-256 が提示の記録と同じときだけ受ける。今の PR は読まず（`observe` を呼ばない）、`Target.differs` と `_check_presented` も当てない。提示の後に PR の宛先や HEAD が変わっても、提示した質問を却下できる |
| `--key` | 今と同じ（冪等のキー） | 同左 |
| `--drop`・`--outputs` | 断る（追加の質問はスプリントの Issue も工程の出力も変えない） | 同左 |
| 元の承認の番号 | 今の `approval_seq_of(v)` が質問の `base_seq` と同じこと。違えば断る（理由「元の設計が承認し直された。`add-design` で問い直す」） | 照らさない |
| 受け付けの期限と PR の今の状態 | `add_design.refusal` を同じ PR の今の状態に当て直す（期限・宛先・リポジトリ・元の承認の有無を含む） | 照らさない。デプロイの開始後も、未処理の追加の質問を却下できる |
| 書く事象 | 回答の事象 1 つ。`payload` に `kind: ADDED_KIND`・`base_seq`・追加の記録 | 回答の事象 1 つ。`payload` に `kind: ADDED_KIND`・`base_seq` |
| 書かない事象 | 開き直し（`reopening`）・工程の失敗（`_failed`）・工程の出力（`_outputs`）・Issue の除外（`_dropped`）・`design_pr` の確定（`_confirmed_pr`）・外した課題の移し先（`_carry`）・リリースのリクエストの却下（`_reject_release`） | 同左 |
| 後の扱い | 取り込み待ちになる | 同じ質問の ID への最新の回答が却下なので、取り込み待ちにならない。工程は開き直さない |

元の設計承認ゲートの照合のうち、工程の設計 PR を対象にする確かめ（`check_stage_pr` と `design.outdated`）は、追加の質問には当てません。追加の質問の対象は工程の設計 PR ではなく、`add-design` が確かめた PR だからです。代わりに、承認では `_check_added` が `add_design.refusal` を同じ PR の今の状態に当て直します。却下では、回答と提示した質問の結び付き（提示の識別子と資料の SHA-256）だけを照らし、今の PR との照合・元の承認の番号・受け付けの期限・`refusal` は当てません。却下は何も取り込まないので、PR が変えられた後・期限の後・元の設計の承認し直しの後でも受けられるようにするためです。今の PR との照合は承認だけに当てます。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_check_answer` | 回答した者が `human` でない | AI の経路からの回答 | 回答の `by` | 何も書かずに断る | `model.Refused`。終了コード 1 | 無し |
| `_check_added`（承認だけ） | 期限を過ぎた・PR の宛先かリポジトリが変わった | 工程「デプロイ」が始まった・PR が変えられた | `add_design.refusal`（期限は `deadline_reason`） | 何も書かずに断る | 理由「スプリントの成果は出荷の手続きに入った…」など `refusal` の理由 | 却下は受ける |
| `_check_added` | 提示の記録が無い・回答に HEAD・資料の SHA-256・提示の識別子のどれかが無い | `routes` を使わずに打った | 提示の記録と回答の引数 | 何も書かずに断る | `model.Refused`。足りない値を載せる | `routes` の値で打ち直す |
| `_check_added`（承認だけ） | 元の承認の番号が違う | 質問の後に元の設計が承認し直された | `approval_seq_of(v)` と `q.base_seq` | 何も書かずに断る | 理由「元の設計が承認し直された。`add-design` で問い直す」 | `add-design` を打ち直す |
| `_check_added` | 許さない引数 | `--drop`・`--outputs`・選択肢に無い値・理由の無い却下 | 引数 | 何も書かずに断る | `model.Refused`。終了コード 1 | 引数を直して打ち直せる |
| `_check_added`（承認だけ） | 示した対象・資料と違う | 提示の後に HEAD が進んだ・宛先が変わった・資料が差し替えられた | `Target.differs` と `_check_presented` | 何も書かずに断る | 今と同じ理由 | `add-design` を打ち直して問い直す。却下は受ける |
| `_check_added`（却下） | 提示した質問と結び付かない | 回答の提示の識別子か資料の SHA-256 が提示の記録と違う | 提示の記録 | 何も書かずに断る | `model.Refused` | 提示した `routes` で打ち直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_check_answer` | `--by human` の承認が、`ADDED_KIND` の回答として `base_seq` 付きで記録され、`approved_of` が元の承認を返し続ける | デプロイの開始と同時の回答（先に記録された方が勝つ） | `--by` が `human` でない・HEAD や資料が違う・期限切れ・元の設計が承認し直された後で何も書かない |
| `_drafts`（追加の質問） | 承認でも却下でも、書く事象は回答の 1 つだけ | 工程「ドキュメントレビュー」が終了した後の却下でも開き直さない | `--drop` か `--outputs` 付きの回答を断る |
| `_check_added` | 提示した資料と同じ SHA-256 の承認を受ける | デプロイの開始後・元の設計の承認し直しの後・提示の後に PR の宛先か HEAD が変わった後でも、提示した質問への却下は受ける | 資料を差し替えた後の承認（SHA-256 の違い）・提示の識別子か資料の SHA-256 を省いた承認を断る |
| `_needs_stopped_work` | 工程「実装」の作業が動いている間の追加の却下が、作業を止めずに回答の事象だけで記録される | 元の設計承認ゲートへの待ちの外の却下は、今と同じく作業の停止を求める | 無し |

## 承認の記録の読み手

満たす決定: 決定 2、決定 4、不変条件 I1・I3・I5

追加の承認は、質問を作った時点の元の承認の回答の事象の番号（`base_seq`）を、質問・回答・取り込みの準備・取り込みの記録のすべてに持ち、読み手はこの番号を今の元の承認の番号と比べます。

| 時点 | `base_seq` の扱い |
| --- | --- |
| 質問（`add-design`） | `approval_seq_of(v)` を質問に保存する |
| 回答（`ndf answer`） | 今の `approval_seq_of(v)` と質問の `base_seq` が違えば断る。同じなら回答の事象の `payload` に写す |
| 取り込みの準備 | 回答の `base_seq` を準備の事象に写す |
| 取り込み（`blocker`） | 今の `approval_seq_of(v)` と `Added.base_seq` が違えば失効にする |
| 再開（`resume_prepared`） | 今の `approval_seq_of(v)` と `Prepared.base_seq` が違えば、取り込まずに入ったマージを書く。同じ質問の ID に、準備が指す回答より後の却下があるときも同じ |
| 有効な追加（`added_records`） | `base_seq` が今の `approval_seq_of(v)` と同じ取り込みだけを有効にする |

分け方の理由: 「有効な追加」は、今の元の承認と同じ `base_seq` を持ち、取り込みの事象を持つ追加の回答です。回答の事象の番号の大小では比べません。元の設計が承認し直された後に、古い元の承認を前提にした質問へ回答されると、回答の番号は新しい元の承認より大きくなり、大小では古い前提の追加を見分けられないためです。この判定は取り込み・工程「実装」・`add-design` の 3 か所が使うので、`added_records` 1 つに置きます。比較（`mismatches`）は、Issue の並びの照合だけを元の記録と有効な追加の和で行い、ファイルの比較は記録ごとに今の関数を呼びます。そのため `mismatches` に有効な追加の Issue を渡す引数を足します（シグネチャの変更）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `added_records` | `src/ndf/progress/design_record.py` | 新設 | `(v: View) -> list[Added]` | `base_seq` が今の元の承認の番号と同じで、取り込み済みの追加の承認の記録を事象の順に返す |
| `pending_additions` | 同上 | 新設 | `(v: View) -> list[Added]` | 同じ質問の ID への最新の回答が承認で、取り込みも失効も無い追加を事象の順に返す。`base_seq` は照らさない（照らすのは `blocker` で、違えば失効を書く） |
| `prepared_imports` | 同上 | 新設 | `(v: View) -> list[Prepared]` | 取り込みの準備があり、取り込みも取り消しも無いものを返す |
| `approval_generation` | 同上 | 新設 | `(v: View) -> Optional[str]` | 元の承認と有効な追加の「回答の事象の番号・PR・HEAD」を事象の順に並べた JSON の sha256 の先頭 16 文字 |
| `approved_records` | 同上 | 新設 | `(v: View) -> list[Mapping[str, Any]]` | 元の承認の記録と有効な追加の記録を並べて返す |
| `deadline_reason` | 同上 | 新設 | `(v: View) -> Optional[str]` | 工程「デプロイ」を始めていれば、受け付けない理由を返す |
| `mismatches` | 同上 | 変更 | `(record, tree, context, added: Sequence[int] = ()) -> Compared` | スプリントの Issue を、記録の Issue と `added` の和と比べる |

`Added` と `Prepared` は同じファイルの `NamedTuple` です（「内部のデータと定数」）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `mismatches` | Issue の並びが和と違う | 記録に無い Issue がある（I1） | 比較 | 呼び出し元へ返す | 工程「実装」が `refused` で止まる（今の止まり方） | 無し |
| `mismatches` | 追加の記録の HEAD のユニットのファイルと今の中身が違う | 取り込みの後の編集（I3） | 記録ごとの `_file_mismatches` | 呼び出し元へ返す | 同上。ファイルのパスを載せる | 無し |
| `added_records` | 追加の事象の形が違う | 手で書いた事象 | 読み取り | その事象を読まない | 無し | 無し |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `added_records` | 追加の回答の `base_seq` が今の `approval_seq_of(v)` と同じで、取り込みの事象がその回答の番号を指す | 有効 |
| `added_records` | 元の承認が後で記録し直された（`base_seq` が今の番号と違う） | 有効でない（回答の番号の大小によらず外れる） |
| `pending_additions` | 同じ質問の ID への最新の回答が承認で、取り込みも失効も無い | 取り込み待ち |
| `pending_additions` | 同じ質問の ID への最新の回答が却下 | 取り込み待ちにしない |

- 計算量の注意: どれも事象の並びを 1 回なめるだけで、GitHub を読まない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Added` | 型（`answer_seq`・`base_seq`・`pr`・`head`・`issues`・`record`） | `design_record.py` | 無し |
| `Prepared` | 型（`seq`・`answer_seq`・`base_seq`・`branch`・`tip`・`merge`） | 同上 | 無し |
| `ADDED_PAYLOAD` | 定数（`outputs_recorded` の `payload` のキー） | 同上 | `"added_design"` |
| `ADDED_EVENTS` | 定数（`payload.added_design.event` の値） | 同上 | `("prepared", "cancelled", "imported", "expired", "notice_prepared", "notice_sending", "notice_posted", "notice_failed", "reported", "finished", "unrecorded_merge")` |
| `GENERATION_LEN` | 定数 | 同上 | `16` |
| `NOTICE_RETRIES` | 定数（通信の失敗で知らせを打ち切るまでの回数） | `add_import.py` | `3` |
| `NOTICE_BUDGET` | 定数（知らせの 1 回の試行で、読み取りと書き込みに使う残り時間の秒） | 同上 | `10` |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `added_records` | 取り込み済みの追加を返す | 元の承認を記録し直すと、前の追加が外れる。元の承認の記録し直しより後に、古い `base_seq` の質問へ回答した追加も外れる | 失効した追加は返さない |
| `approval_generation` | 追加が無ければ元の承認だけで決まり、打ち直しで変わらない | 同じ PR と HEAD でも、承認し直せば変わる | 元の承認が無ければ None |
| `mismatches` | 取り込みの後も開始前の比較が通る | 追加の無いスプリントは今と同じ結果 | 記録に無い Issue・取り込み後の編集で違いを返す |

## 取り込み

満たす決定: 決定 1、決定 2、決定 5、不変条件 I1・I2、受け入れ条件 4

分け方の理由: 取り込める条件の判定（`blocker`）は、PR の今の状態・記録・ステートマシンだけを受ける純粋な関数にします。git の操作（`merge_commit`・`push_merge`）と GitHub の操作（`report_pull`・`notify_sprint_pull`）は、1 つずつ関数にします。後処理は 3 つを別の関数にして、済んでいないものだけを呼べるようにします（設計書「後処理」）。中断からの再開は `resume_prepared` が先に扱い、`import_pending` はその後に取り込み待ちを順に調べます。

クリーンアップで閉じる Issue に足す追加の Issue は、PR のコメントからではなく、ステートマシンの取り込みの記録から読みます。コメントは書き込みの権限を持つ人なら誰でも書けるので、印の付いたコメントを読むと、取り込んでいない Issue の本文を NDF が書き換えうるためです。知らせのコメントは人が読むためのもので、NDF の読み手はそれを Issue の出所にしません。スプリントの PR を読む今の読み手のうち、受け入れの記録（`acceptance_record`）は、スプリントの PR では「通した工程」の行の Issue（ステートマシンの Issue の並びから書く）を読みます。そのため、この読み手は変えません。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `import_pending` | `src/ndf/progress/add_import.py` | 新設 | `(st: store.Store, machine_id: str, cwd: Path, hub: Callable[[], GitHub]) -> Imported` | 2 つの排他の中で、再開・取り込み待ちの調査・後処理を行い、結果を返す |
| `resume_prepared` | 同上 | 新設 | `(v: View, g: Git, prepared: Prepared) -> list[model.EventDraft]` | 準備の M がスプリントブランチにあるかと、準備の後の却下の有無で、取り消し・取り込みの記録・取り込まずに入ったマージを書く事象を決める |
| `blocker` | 同上 | 新設 | `(v: View, added: Added, pull: PullFacts) -> Optional[str]` | 取り込める承認の表の条件を上から当て、失効の理由を返す。元の承認は `added.base_seq` と今の `approval_seq_of(v)` で比べる（衝突は `merge_commit` が、入る変更は `merge_changes` が見る） |
| `merge_changes` | 同上 | 新設 | `(g: Git, tip: str, merge: str, sprint: Collection[int]) -> Optional[str]` | T と M の差分を `add_design.changed_files` で読み、`add_design.added_dirs` の規則に外れる変更があれば失効の理由を返す |
| `merge_commit` | 同上 | 新設 | `(g: Git, tip: str, head: str, message: str) -> Optional[str]` | `git merge-tree --write-tree` と `git commit-tree` で作業場所を使わずにマージのコミットを作る。衝突なら None |
| `push_merge` | 同上 | 新設 | `(g: Git, remote: str, branch: str, merge: str) -> bool` | `<M>:refs/heads/<ブランチ>` を強制なしで push し、fast-forward でないと断られたら偽を返す |
| `after_import` | 同上 | 新設 | `(st: store.Store, v: View, imported: ImportRecord, hub: GitHub, cwd: Path) -> list[str]` | 後処理のうち済んでいないものを行い、3 つがすべて済めば後処理の完了を書く（下の「後処理の記録」）。人へ戻す理由を返す |
| `sync_worktree` | 同上 | 新設 | `(g: Git, registered: str, tip: str, merge: str) -> Optional[str]` | 作業場所のブランチを照合し、HEAD が T なら M まで fast-forward する。進めない理由を返す |
| `report_pull` | 同上 | 新設 | `(hub: GitHub, imported: ImportRecord) -> Optional[str]` | PR を 1 回読み、開いていれば番号・M・承認した HEAD・今の宛先・今の HEAD を人へ戻す理由にする |
| `notify_sprint_pull` | 同上 | 新設 | `(st: store.Store, v: View, hub: GitHub, imported: ImportRecord, cfg: Optional[tracker.RedmineConfig]) -> None` | 知らせの準備を書き、印付きのコメントを探すか書き、コメントの ID を `notice_posted` で記録する。書けなければ失敗を `notice_failed` で記録し、打ち切るかを決める（下の「知らせの打ち切り」）。`Refs` の行は `issue_values.requirements_refs([], imported.issues, repo, cfg)` で作る |
| `notice_body` | 同上 | 新設 | `(imported: ImportRecord, repo: str, cfg: Optional[tracker.RedmineConfig]) -> str` | 印 `<!-- ndf-added-refs: <取り込みの事象の番号> -->` と、上の `Refs` の行からなるコメントの本文 |
| `advance` | `src/ndf/progress/run.py` | 変更 | 変えない | `run_lock` を取った後、`_drive` の前に `import_pending` を呼ぶ |
| `_start_once` | 同上 | 変更 | 変えない | 工程「デプロイ」の開始は `approval_lock` を取り、取り込み待ちの候補（判定できなかった候補を含む）が無いことを確かめてから書く |
| `imported_issues` | `src/ndf/progress/design_record.py` | 新設 | `(v: View) -> tuple[int, ...]` | 有効な追加（`added_records`）の取り込みの記録にある Issue を、事象の順に重複なく返す |
| `closing_issues` | `src/ndf/domains/records/cleanup_stage.py` | 変更 | `(hub, prs, prefix: str = "", added: Mapping[int, Sequence[int]] = {}) -> dict[int, list[int]]` | 今の読み方で PR ごとの Issue を求めた後に、`added` にある PR へその Issue を足す（重ねない） |
| `record_cleanup_stage` | 同上 | 変更 | 引数 `added: Mapping[int, Sequence[int]] = {}` を足す | `added` を `closing_issues` へ渡す |
| `_cleanup_stage` | `src/ndf/domains/records/cli.py` | 変更 | 変えない | `--machine` があれば、そのステートマシンの文脈の `pr` をキー、`imported_issues` を値にした `added` を作って渡す。無ければ空 |

- `import_pending`
  - 事前条件: 呼び手（`advance`）が `run_lock` を持ち、作業のプロセスが動いていない
  - 事後条件: 取り込み待ちの各候補に、取り込み・失効・何も書かない（判定できなかった）のどれかが決まっている。取り込みの記録の `outputs.issues` は、取り込みの前の Issue の並びに、追加の設計 PR が足した Issue を加えたもの。工程「実装」以降に終了した工程があれば、取り込みの記録と同じ書き込みの中で、その工程を開き直す事象（`gate/rechecking.py` の部品で作る）も書く
  - 副作用: `approval_lock` の取得、PR の読み取り、git の取得・コミットの作成・push、ステートマシンへの追記
- `after_import`
  - 副作用: 作業場所の fast-forward、PR の読み取り、スプリントの PR へのコメント
- `closing_issues`
  - 事後条件: GitHub の経路は、今と同じく GitHub が解決した `closingIssuesReferences` を使い、本文の文字列からは番号を拾わない。Redmine の経路は、今と同じく本文の `Refs redmine#<番号>` を拾う。どちらの経路でも、`added` の Issue はこの後に足す
  - 副作用: 今と同じ（PR の読み取り 1 回）。コメントは読まない
- `notify_sprint_pull`
  - 副作用: 知らせの準備があり ID が無いときだけ、PR のコメントの読み取り（100 件ごとに 1 回）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `blocker` | 取り込めない | PR が閉じた・宛先が変わった・HEAD が進んだ・期限切れ・元の承認の記録し直し・同じ Issue の取り込み済み | 判定 | 失効を書き、次の候補へ | 結果の `items` に PR と当たらなかった条件 | 失効は取り消さない。問い直しは `add-design` から |
| `merge_commit` | 衝突 | スプリントブランチとの衝突 | `merge-tree` の終了コード | 失効を書く | 同上 | 同上 |
| `import_pending` | PR を読めない | 通信の失敗・API の上限 | `GitHubError` | 何も書かず次の候補へ | `items` に「判定できなかった」。工程「デプロイ」だけを起動せず `infra_wait` | 次の `next` が読み直す |
| `push_merge` | fast-forward でない | T の後のほかの書き込み | push の終了コード | 準備の取り消しを書き、設計書の「取り込みの手順」の手順 1 から 1 回だけやり直す。2 回目も断られたら取り込み待ちのまま | `items` に「push を断られた」 | 次の `next` がやり直す |
| `resume_prepared` | push の後に元の承認が変わった・期限切れ・利用者が追加を却下した | 再開までの間の記録し直しか却下 | M が祖先で、`blocker` の承認と期限の条件が当たるか、準備が指す回答より後に同じ質問の ID への却下がある | Issue を足さず、取り込まずに入ったマージを書く | `stopped`（`unrecorded_merge`）。M と、戻すか承認し直すかの判断を人へ戻す。却下のときは理由に「取り込みの途中で却下された設計がスプリントブランチに入った」 | 人が判断する |
| `sync_worktree` | 違うブランチにいる・手元だけのコミットがある | 作業場所の状態 | ブランチの照合（`units_invoke._checked_branch` と同じ規則） | 進めない | 工程「実装」の起動の前に今の照合の理由で止まる | 作業場所を直して `next` を打ち直す |
| `notify_sprint_pull` | コメントを書けない（打ち直せば書けうる） | 通信の失敗・5xx・上限・残り時間を過ぎた | `GitHubError.recoverable`・`github_limits.Expired` | 準備を残して続ける。失敗の回数を残す。その場で待たない | `warnings` に載せる。どの工程の起動も待たせない | 工程を進める次の `next` が同じ本文のコメントを探してから書く。続けて 3 回失敗するか、スプリントを完了するまで書けなければ打ち切る |
| `notify_sprint_pull` | コメントを書けない（打ち直しても書けない） | 権限が無い・PR が無い・ロックされた | `GitHubError.recoverable` が偽 | 打ち切る（`notice_failed`、`retryable: false`） | 結果の `items` に「知らせ未送信」（PR の番号と理由）。人に投稿を求めない | 打ち直さない |
| `report_pull` | PR が開いたまま | 宛先の変更・push の後の HEAD の前進 | PR の読み取り | PR を閉じない | 人へ戻す理由に 5 つの値 | 無し |

#### 知らせの打ち切り

知らせのコメントは、スプリントが完了するまでの `next` の中で、取り込み 1 件につき `next` 1 回あたり 1 回だけ試し、完了の後は打ち直しません。完了したステートマシンには追記できず（`store.append_events` が呼ぶ `model.check_event` が断る）、今の `next` と `wait` はスプリントの完了を返した後に次に打つコマンドを返さないので、完了の後に打ち直す経路を足すと、遷移の規則と完了の応答の両方を変えることになるためです。知らせは人が読むためのもので、実装・受け入れ条件の確認・クリーンアップは取り込みの記録から Issue を読むので、知らせが残っても成果は変わりません。

1 回の試行は次のとおり行います。

- 読み取り（コメントの一覧）と書き込み（コメントの投稿）は、どちらも `hub.within` で残り時間（`NOTICE_BUDGET`）を区切った `GitHub` で行う。今の GitHub の接続は、上限の解除を待ち、5xx を送り直す。知らせのためにその場で待たないよう、残り時間を過ぎた試行は `github_limits.Expired` で終える
- 投稿は `hub.sending_once` で送り、失敗を送り直さない。送る直前に `notice_sending`（送ったかもしれない印）を記録する。投稿の応答が届かず成否が分からないときは、次の試行が先に同じ本文のコメントを探し、あればその ID を記録して送り直さない
- 書けなかった理由は、今の分類（`GitHubError.recoverable`。不達・5xx・上限。上限を示す 403 も含む）と `Expired` を「打ち直せば書けうる」とし、それ以外を「打ち直しても書けない」とする。状態コードだけでは分けない

| 書けなかった理由 | 例 | 扱い | 記録 |
| --- | --- | --- | --- |
| 打ち直せば書けうる | 通信の失敗・5xx・上限（429、上限を示す 403）・残り時間を過ぎた | 工程を進める次の `next` で 1 回だけ試す。知らせのために `next` を増やさない。続けて 3 回失敗したら打ち切る | 失敗の回数を `notice_failed`（`retryable: true`）で残す |
| 打ち直しても書けない | 書き込みの権限が無い 403・PR が無い 404・PR がロックされた 422 など | 打ち直さない | `notice_failed`（`retryable: false`）と理由を残す |

打ち切った知らせは、後処理として済んだものと数え、結果に「知らせ未送信」（`items` の種類 `notice_unsent`。PR の番号と理由）として示します。人へ戻す理由にはせず、人に投稿を求めません。工程はどれも待たせません。

スプリントを完了する `next`（`Action.COMPLETE`）は、知らせを試し直しません。同じ `next` の始めの `import_pending` が、後処理として 1 回試しているためです。`run._complete` は、その後も知らせが済んでいない取り込みについて、完了を書く同じ書き込みの中で、次の順に事象を並べます。

1. 打ち切りの `notice_failed`（`retryable: false`、理由「スプリントの完了までに書けなかった」）
2. 後処理の完了（`finished`）。同期か報告が済んでいなければ、済んでいないものの名前を `left` に載せる
3. スプリントの完了

完了の結果には、知らせ未送信の PR と、`left` に載った後処理を `items` に載せます。3 つの事象は 1 回の書き込みの中で完了の事象より前に並ぶので、完了した後の追記を断る規則に当たらず、遷移の規則を変えずに書け、利用者は後から記録で後処理の結果を確かめられます。

#### 後処理の記録

作業場所の同期は HEAD で判定します。PR の状態の報告は `reported`、知らせの結果は知らせの事象に記録します。`after_import` はこれらを見て、後処理の完了（`finished`）を書きます。

| 後処理 | 済んだかの判定 | 記録する関数と事象 |
| --- | --- | --- |
| 作業場所の同期 | 作業場所の HEAD が M を含む | 記録しない（`sync_worktree` が進めるだけ） |
| PR の状態の報告 | `reported` がある | `report_pull` が PR を読めた時点で `reported`（PR の状態・宛先・HEAD と、人へ戻す理由の有無）を記録する。マージ済みで報告が要らなかった場合も記録する。次の `next` は記録を使い、PR を読み直さない |
| 足した Issue の知らせ | 下の「知らせが済んだかの規則」 | `notify_sprint_pull` が、コメントの ID を `notice_posted`、送る直前の印を `notice_sending`、失敗を `notice_failed` で記録する |

知らせが済んだかの規則は、`add_import.notice_done` の 1 か所に置き、`after_import`・`notify_sprint_pull`・`run._complete` と設計書の後処理の表が同じ規則を参照します。次のどれかに当たれば済んでいます。

| 条件 | 理由 |
| --- | --- |
| `notice_posted` がある | コメントを書いた |
| 打ち切りの `notice_failed`（`retryable: false` か 3 回目）がある | 打ち切った |
| スプリントの PR がまだ無い（文脈に `pr` が無い） | PR を開くときに、テンプレートが Issue の並びから本文の `Refs` に載せる |
| スプリントの PR を記録した事象が、取り込みの事象より後にある | PR を開いたときに、取り込んだ Issue が本文の `Refs` に載った |

済んでいる取り込みには、知らせの準備も書かず、コメントも読みません。PR の本文と重なる知らせを書かないためです。

`after_import` は、同期・報告・知らせの 3 つが済んだときだけ後処理の完了を書きます（スプリントの完了の書き込みは上の例外）。`run.advance` は記録を書かず、`after_import` を呼ぶだけです。後処理の完了が無い取り込みはすべて再開の対象で、`notice_posted` か `reported` だけがあって後処理の完了が無い取り込み（記録の直後に止まったもの）も含みます。再開では、済んだ後処理を飛ばし、残りだけを行います。

`push_merge` のやり直しを 1 回に限るのは、設計書の決めた扱いです。`notify_sprint_pull` の失敗でどの工程も待たせないのも、設計書の後処理の表のとおりです。実装・受け入れ条件の確認・クリーンアップは取り込みの記録から Issue を読み、知らせのコメントを読まないためです。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `resume_prepared` | M がスプリントブランチの先頭の祖先でない | 準備の取り消しを書き、取り込み待ちとして最初から調べる |
| `resume_prepared` | M が祖先で、元の承認が準備のときと同じで期限の内、準備の後の却下が無い | 取り込みを記録する（PR が開いているかは見ない） |
| `resume_prepared` | M が祖先で、元の承認が変わったか期限切れ | 取り込まずに入ったマージを書き、`unrecorded_merge` |
| `resume_prepared` | M が祖先で、準備が指す回答より後に同じ質問の ID への却下がある | 取り込みを記録せず、取り込まずに入ったマージを書き、`unrecorded_merge`。入ったマージを人へ報告する |
| `resume_prepared` | M が祖先でなく、準備の後の却下がある | 準備の取り消しを書く。却下が最新の回答なので、取り込み待ちにも入らない |
| `after_import` | 作業場所の HEAD が M を含む | 同期は済んでいる |
| `after_import` | `reported` がある | 報告は済んでいる。PR を読み直さない |
| `after_import` | `notice_done` が真（「知らせが済んだかの規則」） | 知らせは済んでいる |
| `notify_sprint_pull` | 打ち切りの `notice_failed` がある | 何もしない（コメントを読まない） |
| `notify_sprint_pull` | 知らせの準備があり ID が無く、打ち切っていない | コメントを 100 件ごとに読む。書き手が信用する投稿者（`hub.trusts`）で、本文が `notice_body` の結果と同じコメントがあれば、その ID を記録する。無ければ書く |
| `notify_sprint_pull` | 同じ印のコメントがあるが、本文が `notice_body` の結果と違うか、書き手を信用しない | 既投稿とみなさず、正しい本文のコメントを書く |

却下は、準備の前後を問わず受けます（`_check_added` は却下に期限も元の承認の番号も当てない）。準備の前の却下は、`pending_additions` から外れるので取り込まれません。push の後・取り込みの記録の前に受けた却下は、`resume_prepared` が見つけ、通常の取り込みを止めて、すでに入ったマージを人へ報告します。

- 繰り返しの終わる条件: 取り込み待ちは事象の順に 1 回ずつ調べ、先頭の失効で止めない
- 計算量の注意: 取り込み待ちが無いスプリントでは PR を読まず、GitHub の呼び出しは増えない

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `next` の取り込みと、元の設計承認ゲートの回答・工程の開き直し | 元の承認の記録 | `run_lock` → `approval_lock` の順に取る（今の `gate/rechecking.py` と同じ順） | 準備・取り込み・後処理の事象で、済んだ書き込みを飛ばす |
| `next` の取り込みと、追加の設計の質問への `ndf answer` | 取り込み待ちの並び・受け付けの期限 | 回答は `approval_lock` の中で期限を確かめる | 回答が先なら取り込まれ、デプロイの開始が先なら回答が断られる |
| `next` のデプロイの開始と取り込み | 期限 | デプロイの開始を `approval_lock` の中で書く | 同上 |
| 取り込みの push と、ほかの者のスプリントブランチへの push | スプリントブランチ | 強制なしの push（GitHub が fast-forward でない push を断る） | 準備の取り消しと 1 回のやり直し |
| 取り込みと、プロセスを経ない工程「実装」の完了の書き込み | 承認の世代 | ステートマシンへの 1 回の書き込みが `rev` で相手の状態を読み直す | 後に書いた側が照合で止まる（I5） |

取る順を `run_lock` → `approval_lock` にするのは、設計書の決めた順で、今の開き直しと同じ順にしてデッドロックを避けるためです。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `import_pending` | 取り込み・失効・判定できなかった候補の PR と理由 | `next` の結果 JSON の `items` と `warnings` | git の認証情報 |
| `after_import` | PR の状態の報告（人へ戻す理由）・知らせ未送信（`notice_unsent`） | 結果 JSON の `items`・`reported` の事象 | 無し |
| 事象 | 準備・取り消し・取り込み・失効・知らせ（準備・送る直前の印・投稿・失敗）・報告・後処理の完了・取り込まずに入ったマージ | ステートマシン（`outputs_recorded` の `payload.added_design`） | 無し |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `merge_commit` | `adapters/git_merge.merged_tree`・`adapters/git_index.commit_tree` | `grep -n "def merged_tree" adapters/git_merge.py`・`grep -n "def commit_tree" adapters/git_index.py` | 使う。`merged_tree` が衝突したファイルを返せば None、無ければ `commit_tree` で T と承認した HEAD を親にしたコミットを作る |
| `push_merge` | `units_invoke._push_sprint` | `grep -n "def _push_sprint"` | 使えない。強制の有無と断られたときの扱いが違う（今は失敗を上げる）。push の部品（`Git`）は共有する |
| `sync_worktree` | `units_invoke._checked_branch`・`_catch_up` | `grep -n "def _checked_branch\|def _catch_up"` | 照合の規則は使う（`_checked_branch` を呼ぶ）。fast-forward は `_catch_up` を使う |
| `blocker` | `design_record.moved_reason` | `grep -n "def moved_reason"` | 使う（PR・HEAD・宛先の比較） |
| `notify_sprint_pull` | `acceptance_record.trusted_comments` | `grep -n "def trusted_comments"` | 使う（同じ印のコメントを探す） |
| `notice_body` | `issue_values.requirements_refs` | `grep -n "def requirements_refs" progress/issue_values.py` | 使う。要求仕様書の並びを空で渡すと `Refs` の行だけを返し、管理先が Redmine なら `Refs redmine#<番号>` で書く。スプリントの PR のテンプレートと同じ書き方になる |
| `merge_changes` | `add_design.changed_files`・`added_dirs` | 同じ詳細設計の「追加の設計を扱うサブコマンド」 | 使う（質問の時点と同じ規則） |
| `_cleanup_stage` の `--machine` | `records/cli.py` の判定の入力（`stage_inputs.stage_inputs_of`）の `--machine` | `grep -n "args.machine" domains/records/cli.py` | 形を合わせる（同じ CLI の `--machine` と同じ受け方） |
| `import_pending` | `gate/rechecking.py` の開き直しの事象 | `grep -n "def _restart_stage\|reset_drafts"` | 使う（終了した工程「実装」以降を開き直す事象を作る） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `import_pending` | 承認の後の `next` が取り込んでから工程を起動する | 取り込み待ちが無いと PR を読まない | 読めない候補は失効にせず残し、デプロイだけを起動しない |
| `blocker` | 条件がそろえば None | 同じ Issue を足す 2 つの承認は先の 1 つだけ通る | 閉じた PR・進んだ HEAD・宛先の変更・期限切れ・元の承認の記録し直し（`base_seq` の違い） |
| `merge_changes` | 新しい Issue の設計文書の追加だけなら None | 質問の後にスプリントブランチが進んでも、T と M の差分で確かめる | 実装のコードかワークフローの変更を含めば失効 |
| `merge_commit`・`push_merge` | 承認した HEAD をコミットの ID で取得してマージを作る | PR のブランチを消した後もコミットの ID で取得できる | 衝突で None。fast-forward でない push は 1 回だけやり直す |
| `resume_prepared` | push の直後に止まると、PR がマージ済みでも取り込みを記録する | 準備の後・push の前の停止は取り消す | 元の承認の記録し直しの後、または push の後に却下を受けた後は `unrecorded_merge` で、取り込みを記録しない |
| `sync_worktree` | HEAD が T なら M まで進める | HEAD が M を含めば何もしない | 同じ T を指す別のブランチでは進めない |
| `report_pull` | マージ済みなら報告しない | 宛先が同じでも開いていれば報告する | NDF は PR を閉じない |
| `notify_sprint_pull`（打ち切り） | 通信の失敗の後、次の `next` で書ければ `notice_posted` を残す | 3 回目の通信の失敗で打ち切り、それ以降の `next` ではコメントを読まず書かない（呼び出しの回数で確かめる）。上限を示す 403 は打ち直せる失敗に数え、権限不足の 403 は 1 回目から打ち切る | 打ち切りは「知らせ未送信」として結果に載り、人へ戻す理由にならない |
| `notify_sprint_pull`（待たない） | 偽の接続が上限の解除を待たせても、残り時間で試行を終え、打ち直せる失敗に数える | 投稿の応答が届かなかった次の試行は、同じ本文のコメントを見つけて送り直さない | 投稿を `sending_once` 以外で送ると落ちる |
| `run._complete` | 同じ `next` の始めに試した知らせを、完了の前に試し直さない（コメントの読み取りと投稿の回数で確かめる） | 済んでいない知らせは、`notice_failed`・`finished`・完了の順の 1 回の書き込みで残る | 同期か報告が済んでいなければ、`finished` の `left` に載り、完了の結果の `items` に出る。完了した後は次の手を返さない（今と同じ） |
| `after_import` | 3 つの後処理が済めば後処理の完了を 1 回だけ書く | `notice_posted` か `reported` の直後に止まると、次の `next` が後処理の完了を書く。`reported` があれば PR を読み直さない | 同期か報告が済んでいなければ、知らせが済んでも後処理の完了を書かない |
| `notice_done` | `notice_posted` か打ち切りがあれば真 | スプリントの PR が無いか、PR を記録した事象が取り込みより後なら真で、知らせの準備を書かない | PR を開いた後の取り込みで、コメントも打ち切りも無ければ偽 |
| `notify_sprint_pull` | 印付きのコメントを 1 つ書き、本文を書き換えない。GitHub では `Refs #<番号>`、Redmine では `Refs redmine#<番号>` の行を書く | ID の記録の前に止まると、同じ本文のコメントを見つけて 2 つ目を書かない | 書けなければ次の `next` で続ける。同じ印で別の Issue を載せたコメントを既投稿とみなさない |
| `closing_issues` | GitHub の経路で `closingIssuesReferences` の Issue に `added` の Issue を足す。Redmine の経路で本文の `Refs redmine#` の Issue に足す | `added` が空なら今と同じ結果 | 印付きのコメントに書かれた、取り込みの記録に無い Issue を拾わない |

## 工程の呼び出しに持たせる値

満たす決定: 決定 4、決定 5、不変条件 I4・I5

分け方の理由: ユニットを流す処理は `design_record` を import できません（今の `sprint_plan` の注記）。そのため、今の `differences` と同じく、関数を `SprintPlan` に持たせて渡します。完了を書く時点の照合（`completion_gaps`）は、ステートマシンを読み直すので `units_guard.py` に置き、`run.py` の `_finish_stage` が工程「実装」で呼びます。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `SprintPlan` | `src/ndf/progress/plan_runs.py` | 変更 | フィールド `added: tuple[Mapping[str, Any], ...] = ()`・`generation: Optional[str] = None` を足す | 有効な追加と、今の承認の世代を持つ |
| `sprint_plan` | `src/ndf/progress/units_guard.py` | 変更 | 変えない | `added`・`generation` を埋め、`differences` に有効な追加の Issue を渡す |
| `completion_gaps` | 同上 | 新設 | `(v: View, s: stages.StageDef, work_dir: Path) -> list[str]` | 一覧の世代と今の世代の違い（I5）と、承認したユニットのうち一覧に無いものと未マージのもの（I4）を返す |
| `_finish_stage` | `src/ndf/progress/run.py` | 変更 | 変えない | 工程「実装」では `completion_gaps` が空のときだけ終了を書き、空でなければ失敗を書く |

- `completion_gaps`
  - 経路の判定: `units.json` の有無ではなく、`prepare` が経路を選ぶのに使う事実から決める。設計承認ゲートを持つスプリント（`design_record.required` が真。`SprintPlan.required`）では、`prepare` は必ずユニットの経路を選び、従来の経路（`prepare` が None を返し、`run_stage` が None を返す）を選ばない。そのため、このスプリントで元の承認の記録と有効な追加（`approved_records`）のどれかがユニットを持つのに `units.json` が無ければ、I4・I5 の失敗として「承認したユニットの一覧が作られていない」を返す。設計承認ゲートを持たないスプリントには承認したユニットが無く、I4・I5 の照合の対象が無いので空を返す
  - 事後条件: 終了の事象は、照合の時点の `v.rev` で書く（間に取り込みが入れば書き込みが断られ、次の手で読み直す）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `completion_gaps` | 一覧が無い | 承認の記録がユニットを持つのに、`units.json` が作られていない（I4・I5） | 承認の記録と `units.json` の有無 | 完了にせず止める | 工程の失敗。理由「承認したユニットの一覧が作られていない」 | 打ち直しで一覧を作る |
| `completion_gaps` | 世代が違う | 一覧を作った後に取り込んだ（I5） | 世代の比較 | 完了にせず止める | 工程の失敗。理由「承認の世代が変わった。`ndf progress next` で打ち直す」 | 打ち直しで一覧を作り直す |
| `completion_gaps` | 一覧に無いユニットがある | 一覧の作り直しの漏れ（I4） | `units_read.unlisted_units` | 完了にせず止める | 理由にユニットのファイルのパス | 無し |
| `completion_gaps` | 未マージのユニットがある | 流していない | マージ済みの一覧 | 今の仕組みで流すか止まる | 今と同じ | 打ち直せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `sprint_plan` | 追加の無いスプリントで `added` が空、世代が元の承認だけで決まる | 元の承認が無ければ None | 無し |
| `completion_gaps` | 世代が同じで、全ユニットがマージ済みなら空 | 設計承認ゲートを持たないスプリントでは、`units.json` が無くても空 | 承認の記録がユニットを持つのに `units.json` が無いと失敗を返す・一覧の後に取り込みを書くと世代の違いを返す・一覧に無いユニットのパスを返す |

## ユニットを流す処理

満たす決定: 決定 2、決定 4、受け入れ条件 1〜3・6、不変条件 I3・I4

分け方の理由: 一覧は、元の承認の記録と有効な追加の記録ごとに `_units_from_files` の今の読み方で組み、記録ごとの HEAD を `Unit.source` に持たせます。担当タスクの本文は `Unit.source` ごとにまとめて読みます。git の起動は、まだ本文を読んでいない HEAD 1 つにつき 2 回（`Tree.listing()` の `ls-tree` と、`read_all()` の blob の読み取り）で、ユニットの数ではなく記録の数に比例します。開始前の確かめが読んだ本文（`Lineup.bodies`）があるユニットは読み直しません。世代の無い既存の一覧を使い続けてよいかの判定（決定 4 の (1)・(2)）は、`units_read.reusable_without_generation` 1 つに置きます。`units_invoke.py` の行数を増やさないため、`approved_texts` と `_task_texts` を `units_read.py` へ移します。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Unit` | `src/ndf/core/plan/review_units_decide.py` | 変更 | フィールド `source: str = ""` を足す | そのユニットを承認した記録の HEAD を持つ |
| `unit_json`・`unit_from` | `src/ndf/progress/units_read.py` | 変更 | 変えない | `source` を書き、無ければ空で読む |
| `reusable_without_generation` | 同上 | 新設 | `(held: Mapping[str, Any], rebuilt: Sequence[Unit], original_head: str) -> bool` | 世代の無い一覧の `source` が元の承認の HEAD と同じで、組み直した一覧とユニットの定義のすべてが同じときだけ真 |
| `unlisted_units` | 同上 | 新設 | `(approved: Sequence[str], units: Sequence[Unit]) -> list[str]` | 承認の記録に載ったユニットのファイルのうち、一覧のどのユニットも指さないもののパスを返す |
| `approved_texts` | 同上 | 移設 | `(root: Path, source: str, units: Sequence[Unit]) -> dict[str, list[str]]` | 今の関数を移す（中身は変えない） |
| `task_texts_or_stop` | 同上 | 移設 | `(root: Path, units: Sequence[Unit], fallback: str, known: Mapping[str, Sequence[str]] = {}) -> dict[str, list[str]]` | 今の `_task_texts` を移す。`known` に本文があるユニットは読まない。残りを読み元（`Unit.source`、空なら `fallback`）ごとにまとめ、読み元 1 つにつき `approved_texts` を 1 回呼ぶ |
| `_units_from_files` | `src/ndf/progress/units_invoke.py` | 変更 | 変えない | 承認が要れば `sprint.added` の記録ごとにも並びを組み、ユニットに記録の HEAD を持たせる |
| `run_stage` | 同上 | 変更 | 変えない | 保存した一覧の世代が `sprint.generation` と違えば `prepare` で作り直す。一覧に世代が無ければ `reusable_without_generation` で決める。`sprint.generation` が `None` のときは世代の照合をせず、従来の判定（条件一覧の変化だけで作り直す）を使う |
| `_announced` | 同上 | 変更 | 変えない | `units.json` に `generation` を書く |
| `_held_lineup` | 同上 | 変更 | 変えない | `generation` を読む |

`task_texts_or_stop` の読み元を `source` 1 つから「ユニットごとの `Unit.source` と、空のときの `fallback`」に変えるのは、読み元がユニットごとに違うためです。呼び手は `fallback` に `Lineup.source` を、`known` に `Lineup.bodies` を渡します。`Unit.source` が空のユニット（追加の無いスプリントで、`source` を書く前に保存した一覧のユニット）は、`Lineup.source` から読みます。

| 呼び出しの場面 | git の起動 |
| --- | --- |
| 追加の無いスプリントで、開始前の確かめが本文を読んだ直後（`Lineup.bodies` がある） | 0 回（今と同じ） |
| 保存した一覧を読み直した打ち直し（`Lineup.bodies` が無い）で、読み元が 1 つ | 2 回（今と同じ） |
| 元の承認と追加 1 つで読み元が 2 つ、どちらも未読 | 4 回 |
| 読み元が 2 つで、元の承認の本文は `Lineup.bodies` にある | 2 回 |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_units_from_files` | 追加の記録の HEAD が手元に無く、取得もできない | PR のブランチの削除と取得の失敗 | `design_record._fetched` | 止める | `stopped`（`precondition`）。コミットを載せる | 取得できれば打ち直せる |
| `_units_from_files` | 記録と今の中身が違う | I1・I3 | `sprint.differences` | 止める | `stopped`（`refused`）。ファイルのパス | 無し |
| `task_texts_or_stop` | 実装計画を読めない | 記録の HEAD に実装計画が無い | `units_files.UnitsFileError` | 止める | `stopped`（`invalid`） | 無し |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `run_stage` | 保存した一覧が無い | `prepare` で作る |
| `run_stage` | 今の世代（`sprint.generation`）が `None`（設計承認ゲートを持たず、元の承認の記録が無いスプリント） | 世代を照合せず、`reusable_without_generation` も呼ばない。従来どおり保存した一覧を使い、条件一覧の変化（`units_criteria.stale_digests`）があるときだけ `prepare` で作り直す。世代は書き足さない |
| `run_stage` | 世代があり、今の世代と同じ | 保存した一覧を使う |
| `run_stage` | 世代があり、今の世代と違う | `prepare` で作り直す。マージ済みのユニットは今の仕組みで飛ばす |
| `run_stage` | 世代が無く、`reusable_without_generation` が真 | 保存した一覧を使い、今の世代を書き足す |
| `run_stage` | 世代が無く、偽 | 作り直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `run_stage` | 取り込みの後の打ち直しで、一覧に足したユニットが入り、マージ済みの元のユニットを飛ばす | 追加の無いスプリントで、一覧と流す順が今と同じ。設計承認ゲートを持たないスプリント（`sprint.generation` が `None`）で、保存した一覧からの打ち直しが `prepare` を呼ばない（`prepare` を差し替えて呼び出しの回数 0 を確かめる） | 世代を照合しないと落ちる |
| `reusable_without_generation` | `source` と定義のすべてが同じなら真 | 名前・ファイル・順が同じで担当 Task か依存だけが違えば偽 | `source` が違えば偽 |
| `task_texts_or_stop` | 承認の後に実装計画を変えても、渡る本文は承認した HEAD のもの。`source` が空のユニットは `fallback` から読む | 読み元が 2 つで未読なら git の起動は 4 回、片方が `known` にあれば 2 回（git を呼ぶ部品を差し替えて回数を数える） | 読めなければ `invalid` |
| `unlisted_units` | 一覧がすべてを指せば空 | 補ったユニット（`supplemented`）を数えない | 足したユニットが一覧に無ければパスを返す |

## 手順書

満たす決定: 決定 1

分け方の理由: 手順書は関数を持ちません。会話で流すときの担当を書き換えます。

### 定義の変更

| ファイル | 変える前 | 変えた後 |
| --- | --- | --- |
| `skills/development-workflow/references/approval-answer.md` | 途中で足す設計 PR の扱いが無い | 途中で足す設計 PR は `ndf progress add-design <ID> --pr <番号>` で問い、`routes` の `ndf answer` に `--by human` を補って記録し、続けて `ndf progress next` を打つ。`gh` で直接マージしない |
| `skills/progress-tracking/SKILL.md` | 同上 | 取り込み・失効・`unrecorded_merge` の読み方と、人へ戻す理由への応じ方 |
| `docs/contracts/commands.md` | 無し | `ndf progress add-design` の引数と、`waiting`・`ok`・`refused`・`invalid` の結果 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 手順書 | 文言を照合するテストは書かない（リポジトリの決まり）。`ndf check` の参照の検査が通る | 無し | 無し |
