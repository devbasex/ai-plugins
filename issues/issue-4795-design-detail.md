# #4795 の詳細設計: リリース承認ゲートの質問を設定から組み、承認を 1 回記録すればマージまで進める

設計文書 [issue-4795-design.md](./issue-4795-design.md) の構成要素と構造を、ファイルと関数の粒度へ下ろした文書である。読み手は、実装する人とコードレビューをする人である。要求と受け入れ条件は [issue-4795-requirements.md](./issue-4795-requirements.md) にある。設計の理由は設計文書の「決定の記録」にあり、ここでは繰り返さない。

この文書の表と箇条は、特に「これまで」と書いた所を除き、この設計で作る形を書く。関数の仕様の表の「種類」の列が `新設` か `変更` かで、新しく作るものか、今あるものを変えるものかを示す。

## 地図

この設計では、パッケージとモジュールを次の構成にする（触るファイルだけ。`*` は新設）。パスは `plugins/ndf/` からの相対で、リポジトリの根にあるものは `/` から書く。

```text
plugins/ndf/
├── contracts/
│   ├── domains/release-forms.json
│   ├── domains/release-forms-legacy.json *
│   ├── limits/release.dispatch-retry.json *
│   └── schemas/{result.schema.json, ndf-settings/project.schema.json}
├── src/ndf/
│   ├── adapters/{github.py, github_merge.py, github_rules.py, ci.py}
│   ├── core/
│   │   ├── release_approval.py *   提示・正本の記録の形と、回答の連なりの規則
│   │   ├── release_config.py *     マージ先と PR の HEAD の設定を 1 回の照会で読む
│   │   ├── merge_method.py *       マージの進め方の確かめと早送り
│   │   └── merge_approval.py
│   ├── ci_cli.py
│   ├── ci_queue.py *               ndf ci merge のキューの待ちと ndf ci queue-check
│   ├── domains/
│   │   ├── records/reading.py
│   │   ├── docrebuild/{gate.py, cli.py}
│   │   └── release/{forms_decide.py, materials_decide.py, assemble.py, route_decide.py,
│   │                approval_decide.py, trail.py, land.py, cli.py,
│   │                dispatch.py *, dispatch_decide.py *}
│   └── progress/{run.py, command.py, gate/answering.py}
└── skills/release/assets/workflows/{ndf-release.yml, ndf-release-queue-check.yml *}
/.github/workflows/ndf-release-reusable.yml
/.ndf/project.json
```

依存の向きは、`adapters` ← `core` ← `ci_cli.py`・`ci_queue.py`・`domains` ← `progress` の一方向で、循環は無い。`core` は `domains` を読まない（これまでも、`domains` を読む上位のモジュールは `__main__.py` だけである）。そのため、`ndf ci merge`（`ci_cli.py`）と CD（`domains/release`）の両方が使う規則は `core` に置く。設計文書は、回答の連なりの規則と枠の確定の規則を `approval_decide` の名前で書いている。ただし `ci_cli.py` からも呼ぶので、本体を `core/release_approval.py` に置き、`approval_decide` はそれを呼ぶ。型の関係は設計文書の「ドメインモデル」の集約の表にあり、ここでは描き直さない。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `contracts/domains/release-forms.json` | 変更 | 形ごとの承認の操作（`service` の `approve`）と受け取り方（`pickup`）を持つ | — | 表 | 列 `reach` を消し、列 `pickup` を足す。`mobile`・`procedure`・`document` の `approve` を消す |
| `contracts/domains/release-forms-legacy.json` | 新設 | 古い資料の届き方の文が示した操作を読む | — | 表 | 5 行（形・これまでの文・タグ・GitHub Release・届け先の条件） |
| `contracts/limits/release.dispatch-retry.json` | 新設 | 起動し直し・再開・キューの再投入の回数と、載るまで・結び付けを待つ秒 | — | 上限の表 | `retry`=1・`reopen`=1・`requeue`=1・`listed_seconds`=300・`binding_seconds`=120 |
| `contracts/schemas/result.schema.json` | 変更 | 結果 JSON の `outputs` の語彙を足す | — | スキーマ | `merger`・`repo`・`merge_approval`・`dequeue`・`dispatch`・`run_id`・`run_url`・`stale`・`carry_path` |
| `contracts/schemas/ndf-settings/project.schema.json` | 変更 | `release.cd.merge_on` を既定なしで受ける | — | スキーマ | `merge_on`（`approval_comment`・`dispatch`） |
| `/.ndf/project.json` | 変更 | ai-plugins の起動のしかたを宣言する | — | 設定 | `release.cd.merge_on: approval_comment` |
| `src/ndf/adapters/github.py` | 変更 | キューの結果・キューだけの追加・規則の一覧・workflow の起動と実行の読み取り | `github_merge`・`github_rules` | `GitHub` | 変更: `dequeue`・`merge`・`_enqueue`。新設: `method_rules`・`dispatch_workflow`・`workflow_runs`・`workflow_run`・`run_artifacts`・`run_jobs`・`check_annotations`・`actions_status`・`compare_contains` |
| `src/ndf/adapters/github_merge.py` | 変更 | キューの照会と追加の応答に項目の値を載せる | — | モジュール | `IN_MERGE_QUEUE_QUERY`・`ENQUEUE_MUTATION`・`DEQUEUE_MUTATION`（定数）・`MergeExpect`・`verify`。新設: `Dequeued` |
| `src/ndf/adapters/github_rules.py` | 変更 | 規則の一覧からマージの進め方の事実を取り出す | — | モジュール | 新設: `MethodFacts`・`method_facts_of` |
| `src/ndf/adapters/ci.py` | 変更 | 間隔を伸ばす待ちのループを、CI の読み取り以外にも使えるようにする | — | モジュール | 新設: `poll`。変更: `Watch`（`poll` を使う） |
| `src/ndf/core/release_approval.py` | 新設 | 提示・正本・各種の記録の行の読み書きと、有効な回答と枠の確定の規則 | `approval_words` | モジュール | `Trail`・`Presentation`・`Fixed`・`MaterialFixed`・`Chain`・`render_trail`・`render_request`・`parse`・`parse_request`・`material_fixed`・`answer_chain`・`legacy_presentation_of`・`first_per_key`・`fixed_mismatch` |
| `src/ndf/core/release_config.py` | 新設 | マージ先と PR の HEAD の設定と PR の状態を 1 回の照会で読み、役割ごとに渡す | `adapters.github`・`production_merge` | モジュール | `ConfigPair`・`read_pair`・`reaches_production`・`release_differs` |
| `src/ndf/core/merge_method.py` | 新設 | `merge.method` ごとのマージ前の確かめと、規則の無い `strict` の早送り | `adapters.github`・`github_rules` | モジュール | `method_refusal`・`queue_checkable`・`fast_forward` |
| `src/ndf/core/merge_approval.py` | 変更 | 写しの行を足し、書く規則と I1 の数え方と、キューの記録を 1 か所に置く | `release_approval` | モジュール | 変更: `MergeRow`・`render_merge_row`・`_parse_merge_row`・`merge_judgment`。新設: `JudgmentStale`・`rows_of`・`write_answer_row`・`QueueRecords`・`queue_records_of`・`entry_binding`・`dequeue_recorded` |
| `src/ndf/ci_cli.py` | 変更 | `ndf ci merge` に提示と承認の照合と方式の確かめを足し、`ndf ci answer` を共通の書き込みへ移す | `core`・`ci_queue` | モジュール | 変更: `_parser`・`_merge`・`_approved_by`・`_Rejudge`・`_dequeue_queued`・`_answer`。新設: `_bound_check`・`_method_check`。削除: `_write_answer` |
| `src/ndf/ci_queue.py` | 新設 | 提示に結び付いたマージのキューへの追加・待ち・再投入と、キューの検査 | `core` | モジュール | `enqueue_bound`・`await_bound_queue`・`requeue_check`・`queue_check` |
| `src/ndf/domains/release/forms_decide.py` | 変更 | 設定のリリースの値から {操作} と届き方の行を組む | `facts`・`production_merge` | モジュール | 変更: `Form`・`form_of`・`reach_line`。新設: `ApprovalFacts`・`facts_of`・`operation`・`legacy_reach_matches` |
| `src/ndf/domains/records/reading.py` | 変更 | 質問を承認の事実から組む | `forms_decide`・`release_config` | モジュール | 変更: `gate_questions`・`check`。削除: `_approve_of`・`_no_approve`・`release_form` |
| `src/ndf/domains/release/materials_decide.py` | 変更 | 資料に「マージ先:」「設定の版:」と配布の設定の変更の行を書く | `forms_decide`・`release_approval` | モジュール | 変更: `Facts`・`render` |
| `src/ndf/domains/release/assemble.py` | 変更 | 資料の材料を設定の照会の応答から集める | `release_config` | モジュール | 変更: `collect`。削除: `_deliveries` |
| `src/ndf/domains/docrebuild/gate.py` | 変更 | 質問を承認の事実から組み、読み手役の前に資料の 3 行を照らす | `reading`・`release_config` | モジュール | 変更: `plan_reads`・`drive_gate`。新設: `material_mismatch` |
| `src/ndf/domains/docrebuild/cli.py` | 変更 | 承認の事実を照会から作って `gate` へ渡す | `release_config`・`forms_decide` | モジュール | 変更: `_act`。新設: `_facts`。削除: `_form` |
| `src/ndf/domains/release/route_decide.py` | 変更 | マージする主体と、workflow が扱う PR かを決める | `branch_strategy`・`names_decide` | モジュール | 新設: `Merger`・`cd_handles`・`merger_of` |
| `src/ndf/domains/release/approval_decide.py` | 変更 | CD の判定に固定した値の照合を足し、後処理の完了と起動の枠を決める | `release_approval` | モジュール | 変更: `judge`。新設: `Now`・`merge_done_candidates`・`merge_done`・`dispatch_slots` |
| `src/ndf/domains/release/trail.py` | 変更 | 提示に固定する値と回答の照合・写し・却下のキューからの外しを行う | `release_approval`・`release_config`・`merge_approval` | モジュール | 変更: `Presented`・`present`・`Shown`・`answer`・`judged`。新設: `Answered`・`resume`・`rejected_hold` |
| `src/ndf/domains/release/land.py` | 変更 | 判定で読んだ設定で `Lander` を作り、`--approval` の承認だけで進み、完了の記録を書く | `merge_method`・`approval_decide` | `Lander`・モジュール | 変更: `approval_state`・`ruleset_mismatch`・`Lander.__init__`・`Lander.land`・`Lander._merge`・`Lander._sync`・`Lander._fast_forward`。新設: `Lander._record_release`・`Lander._finish` |
| `src/ndf/domains/release/cli.py` | 変更 | `present`・`answer`・`merge` の引数と結果を変え、`dispatch-merge` を足す | `trail`・`dispatch` | モジュール | 変更: `cmd_present`・`present_routes`・`cmd_answer`・`cmd_approval_check`・`cmd_merge`・`cmd_materials`・`_answer_args`・`_ERRORS`。新設: `cmd_dispatch_merge`・`merge_next` |
| `src/ndf/domains/release/dispatch.py` | 新設 | `dispatch-merge` の読み取り・記録・起動・待ち | `dispatch_decide`・`approval_decide`・`adapters` | モジュール | `run`・`send_once`・`wait_run`・`wait_listed`・`wait_queue`・`cancel_cause` |
| `src/ndf/domains/release/dispatch_decide.py` | 新設 | `dispatch-merge` の表の判定（入出力なし） | `release_approval` | モジュール | `DispatchState`・`Action`・`decide`・`after_run`・`after_queue`・`after_listed`・`deadline_of`・`response_kind`・`pick_running`・`cancel_cause_of` |
| `src/ndf/progress/run.py` | 変更 | `approval_stale` の結果に控えの場所と `--carry` を返す | `contracts.facts`（保存先の表 `locations`） | モジュール | 変更: `stale_routes`・`_failed_report`。新設: `carry_path` |
| `src/ndf/progress/command.py` | 変更 | `retry --carry` で控えを工程の状態へ取り込む | `run` | モジュール | 新設: `_retry_carry` |
| `src/ndf/progress/gate/answering.py` | 変更 | 流し直したゲートで控えの 6 つの値を照らし、回答を記録する | `run`・`merge_approval` | モジュール | 変更: `answer`・`_post_trail`・`github_post`。新設: `carried_answer` |
| `skills/release/assets/workflows/ndf-release.yml` | 変更 | `approval`・`dispatch` の入力・`run-name`・`actions: read` を足す | 共通の workflow | workflow | — |
| `skills/release/assets/workflows/ndf-release-queue-check.yml` | 新設 | キューの検査で設定の版と承認を照らす | `ndf ci queue-check` | workflow | — |
| `/.github/workflows/ndf-release-reusable.yml` | 変更 | 承認ごとの同時実行制御・数字の確かめ・完了の成果物を持つ | `release-steps merge` | workflow | — |

## リリースの形の表と古い文面の表

満たす決定: 決定 1、受け入れ条件 1〜4

### 内部のデータと定数

この設計では、表と上限の値を次の場所に置く。どれも唯一の保存先で、コードは `facts`・`limits` の読み取り関数から得る。

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 列 `approve` | 設定値 | `contracts/domains/release-forms.json` | `service` の行だけ「環境へ反映」（「{マージ先} へマージして」の後に入れ、届く先の括弧を続ける）。ほかの行は持たない |
| 列 `pickup` | 設定値 | 同上 | `package-plugin` の行だけ「パッケージの登録先やマーケットプレイスから利用者が取得する」 |
| 古い文面の 5 行 | 設定値 | `contracts/domains/release-forms-legacy.json` | 設計文書の「古い形の承認を引き継ぐ条件」の表のとおり。列は `form`・`text`・`tag`（真偽）・`github_release`（真偽）・`deliveries`（`any`・`automatic`・`manual`） |
| `retry`・`reopen`・`requeue` | 閾値 | `contracts/limits/release.dispatch-retry.json` | どれも 1 |
| `listed_seconds`・`binding_seconds` | 閾値 | 同上 | 300・120 |
| 待ちの通算の秒 | 設定値 | `contracts/templates/params.json` の `ci_budget` の `default`（今のまま） | 3600 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 表の読み取り（`test_release_forms.py`） | `service` だけが `approve` を持ち、`package-plugin` だけが `pickup` を持つ | 列 `reach` がどの行にも無い | 古い文面の表に 5 つの形がそろわないと落ちる |

## 承認の操作の決定（`forms_decide.py`）

満たす決定: 決定 1、受け入れ条件 1〜4

### 関数の仕様

この設計では、次の型と関数を足し、変える。

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Form` | `domains/release/forms_decide.py` | 変更 | `NamedTuple(id, label, supported, why, approve: Optional[str], pickup: Optional[str])` | 列 `reach` を外し、`pickup` を持つ |
| `form_of` | 同上 | 変更 | `(name: str) -> Form` | 表の行から新しい `Form` を作る（失敗の扱いは今のまま） |
| `ApprovalFacts` | 同上 | 新設 | `NamedTuple(form: Form, base: str, production: str, tag: Optional[str], github_release: bool, automatic: tuple[Delivery, ...], manual: tuple[Delivery, ...])` | 質問と資料が問う操作を決める事実 |
| `facts_of` | 同上 | 新設 | `(section: Mapping[str, Any], base: str) -> ApprovalFacts` | 設定の `branch_strategy` のセクションと PR のマージ先から事実を集める |
| `operation` | 同上 | 新設 | `(f: ApprovalFacts) -> str` | 設計文書の「質問の文・選択肢の説明・承認資料の届き方」の表と「並べる順」で {操作} を組む |
| `reach_line` | 同上 | 変更 | `(f: ApprovalFacts) -> str` | 「- 届き方: {表示名}: {操作}。{受け取り方}」を返す（`pickup` が無ければ「。」以下を付けない） |
| `legacy_reach_matches` | 同上 | 新設 | `(lines: Sequence[str], f: ApprovalFacts) -> bool` | 古い資料の「## 届き方」の行が、今の事実と同じ操作と届け先を示すか（引き継ぐ条件の 1〜3） |

- `facts_of`
  - 事前条件: `section` は `branch_strategy.load` が検証したセクションの辞書である
  - 事後条件: `form` が設定に無い・表に無い・扱わない形なら `FormUnsupported` を送出する。`automatic` と `manual` は、本番のチャネルに当たる届け先（`reaches(row, "production")`）を `kind` で分けたもので、設定の並びを保つ
- `operation`
  - 事後条件: `base != production` なら「{base} へマージ」だけを返す。それ以外は、「並べる順」の 1〜3 のうち、ある部分を次の順に並べて返す
    1. マージ（いつも入れる）。`tag` があり `approve` を持ち `automatic` があるときは「{base} へマージして{approve}（届く先: {target を・で並べたもの}）」、それ以外で `automatic` があれば「{base} へマージ（届く先: {target を・で並べたもの}）」、無ければ「{base} へマージ」
    2. タグ（`tag` があるときだけ）。`github_release` が真なら作るものを「タグと GitHub Release」、偽なら「タグ」とする。`package-plugin` は「…を作って公開」、ほかは「…を作成」。後ろに 3 が続くときは、語尾を「作って公開し」「作成し」にする。どの部分も「する」を付けられる語で終え、質問の「{操作}してよいですか」と説明の「{操作}します」に入れても文が崩れないようにする
    3. 手動の届け先（`manual` があるときだけ）。「マージの後に手動でリリース（届け先: {target を・で並べたもの}）」
  - 部分のつなぎ方は、設計書の「並べる順」の「つなぎ方」の規則に従う
  - 同じ引数から同じ文字列を返す（`gate_questions` の約束を保つ）
- `legacy_reach_matches`
  - 事後条件: 形の行の文が古い文面の表の行と 1 字も違わず一致し、その行の `tag`・`github_release` が今の事実と一致し、届け先の行の集まり（`delivery_line` で組んだもの）が順を問わず一致するときだけ真。マージ先が本番でなければ偽

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `facts_of` | 形を扱えない | `form` が無い・表に無い・`desktop` など | `form_of` | 呼び出し元へ返す（`FormUnsupported`） | 呼び出し元が `FormMissing` か `precondition` に写す | 設定を直して打ち直す |
| `legacy_reach_matches` | 古い文が読めない | 表に無い文・行が欠けた資料 | 関数の中 | 偽を返す | 呼び出し元が新しく提示する | 再実行は不要 |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果（例は ai-plugins の設定） |
| --- | --- | --- |
| `operation` | `base` が本番でない | `develop へマージ` |
| `operation` | `package-plugin`・`tag` あり・`github_release` 真・自動 2 行 | `main へマージ（届く先: main ブランチ（install.sh が取得）・GitHub Pages のインストーラ）し、タグと GitHub Release を作って公開` |
| `operation` | `service`・`tag` あり・自動あり・手動あり | `main へマージして環境へ反映（届く先: 本番環境）し、タグと GitHub Release を作成し、マージの後に手動でリリース（届け先: 社内ポータル）` |
| `operation` | `tag` が `null`（`github_release` によらない）・自動なし・手動なし | `main へマージ` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `facts_of` | `deliveries_of`・`reaches` | `grep -n 'def deliveries_of\|def reaches' forms_decide.py` | 使う。チャネルの選び方を 2 か所に書かない |
| `operation` | `reading._approve_of` | `grep -rn '_approve_of' src` | 使えない。形の固定の文しか返さない。`operation` へ置き換えて消す |
| `legacy_reach_matches` | `delivery_line` | 同上 | 使う。古い資料の届け先の行と同じ関数で組んで比べる |
| `ApprovalFacts` | `materials_decide.Facts` | 読んで比べた | 使えない。資料の材料（PR の一覧など）を含み、質問を組む側が持てない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `operation`（`test_release_forms.py`） | 設計文書の「テスト設計」の条件 1〜3・手動の届け先の行の文になる | マージ先が本番でない PR・自動と手動の混在・`tag` だけ | — |
| `facts_of` | `automatic`・`manual` が本番の行だけになる | `channel` が `null` の行を含む | 形が `None`・表に無い・`desktop` で `FormUnsupported` |
| `legacy_reach_matches` | NDF 11.0.52 の資料の写し（固定のファイル 2 つ）と同じ設定で真 | 届け先の順を入れ替えても真 | `tag`・`github_release`・届け先の 1 行のどれかを変えると偽 |

## 質問の組み立て（`reading.py`）

満たす決定: 決定 1、受け入れ条件 1〜4

### 関数の仕様

この設計では、質問を形の名前ではなく承認の事実から組む。

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `gate_questions` | `domains/records/reading.py` | 変更 | `(gate: str, number: int, title: str, facts: Optional[ApprovalFacts]) -> list[dict[str, Any]]` | `release` では `forms_decide.operation(facts)` を {操作} に入れる |
| `check` | 同上 | 変更 | `(gate, number, material, root, hub) -> tuple[list[str], list[dict]]`（引数は今のまま） | 設定を手元ではなく `release_config.read_pair` の応答から読み、質問を組む |

- `gate_questions`
  - 事前条件: `gate` が `release` なら `facts` は `None` でない
  - 事後条件: `release` で `facts` が `None` なら `FormMissing`。文型は今のまま
- `check`
  - 副作用: GitHub の GraphQL を 1 回（`read_pair`）。今の PR の取得と `git fetch` は今のまま

これまでの `release_form(root)` と `_approve_of`・`_no_approve` は消す。手元の設定を読む経路が残ると、質問と資料が別の設定から組まれるためである（設計文書の「設定の取得元」）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `gate_questions` | 事実が無い | 呼び出し元が設定を読めなかった | 関数の入口 | 止める（`FormMissing`） | 呼び出し元の `precondition` | 設定を直して打ち直す |
| `check` | 設定を読めない | GraphQL の失敗 | `read_pair` | 呼び出し元へ返す（`GitHubError`） | 今の `check` と同じ | 打ち直せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `gate_questions`（`test_reading_docs.py`） | 質問と「承認する」の説明が `operation` の文を含む | 同じ引数で 2 回呼んで同じ文になる | `facts=None` で `FormMissing` |
| `check` | 偽の GitHub の HEAD の設定で質問が組まれる | 手元の設定を別の届け先にしても質問が変わらない | 照会の失敗を送出する |

## 承認資料の組み立て（`materials_decide.py`・`assemble.py`）

満たす決定: 決定 1、受け入れ条件 1〜3、I2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Facts` | `domains/release/materials_decide.py` | 変更 | `NamedTuple(channel, planned, pulls, changes, instructions, head, versioned, approval: ApprovalFacts, config_oid: str, before: Optional[str] = None)` | `form`・`deliveries` を `approval` にまとめ、設定の版と、マージ先の設定で組んだ変更前の {操作} を持つ |
| `render` | 同上 | 変更 | `(facts: Facts) -> str` | HEAD の行の後に「マージ先:」「設定の版:」の行を書き、届き方を `reach_line(facts.approval)` で書く。`before` があれば「- 配布の設定の変更:」の行を足す |
| `collect` | `domains/release/assemble.py` | 変更 | `(root: Path, hub: GitHub, target: Target, strategy: Strategy, config: ConfigPair \| BaseConfig) -> materials_decide.Facts` | 届き方の材料を HEAD の設定から、マージ先と設定の版をマージ先の設定から取る。既にある PR では `config`（`ConfigPair`）の両側から、PR を作る前の集計では手元で固定したコミットの設定と `config`（`BaseConfig`）から取る |

- `collect`
  - 事前条件: 既にある PR の資料（`--pr` を渡した `materials`。リリース方式を問わない）と `assemble` では、`config` は資料の HEAD と同じ HEAD で読んだ照会の応答（`ConfigPair`）である。`assemble` では、検査を通ったコミットを push し、PR を作った後に、その PR の番号で読む。`read_pair` は PR 番号が要るためである
  - 事前条件: `assemble` は、push の前に、2 つのリリースの設定の差とマージ先の先端を含むことを、版上げのコミットの固定した SHA について確かめ終えている。確かめ方は PR を作る前の集計と同じで、`BaseConfig`（`read_base`）と手元の Git（`merge-base --is-ancestor`）を使う。PR を作った後に初めて確かめると、追いついていない版上げを拒んだ後もリモートに PR が残り、打ち直しがその PR で止まるためである
  - 事前条件: PR を作る前の集計（`--pr` を渡さない `release_branch`・`trunk`・`merge_base_branch` の `materials`）では、HEAD は手元で固定した未公開のコミットで、GitHub の照会では読めない。`config` はマージ先の設定と先端の SHA だけを読んだ `BaseConfig` で、HEAD の設定は手元のコミットから git の 1 回の起動で読む
  - 事後条件: 2 つのリリースの設定が違い（`release_differs`）、HEAD がマージ先の先端を含まなければ `TrailError`
  - `release_differs` には、マージ先と HEAD の `branch_strategy` のセクションを渡す。マージ先のセクションは、どちらの経路でも照会で読んだ `config.base` の本文を `branch_strategy.of_project` で検証して取る。HEAD のセクションは、`ConfigPair` では `config.head` の本文を同じく検証して取り、`BaseConfig` では届き方を組むために手元のコミットから読んだ設定（`branch_strategy.load_at_commit`）をそのまま使う。HEAD の設定を読み直さないので、git の起動も照会も増えない
  - 副作用: 2 つの設定が違うときだけ、HEAD がマージ先の先端を含むかを 1 回確かめる。`ConfigPair` では比較の GET（`GitHub.compare_contains`）、`BaseConfig` では手元の Git（`merge-base --is-ancestor`）を使う。比較の API は GitHub にある HEAD しか比べられないためである。`BaseConfig` の先端の SHA が手元に無ければ、含まないとして止まる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `collect`（既にある PR。`ConfigPair`） | マージした後の設定が決まらない | PR が配布の設定を変え、マージ先に追いついていない | `release_config.release_differs` と比較の GET（`GitHub.compare_contains`） | 止める（`TrailError`） | `release-steps` の `refused`。理由に PR をマージ先に追いつかせること | 追いついた後に打ち直す |
| `assemble`（push の前。`BaseConfig`） | マージした後の設定が決まらない | 版上げのコミットが配布の設定を変え、マージ先の先端を含まない。先端の SHA が手元に無い場合も含む | `release_config.release_differs` と手元の Git（`merge-base --is-ancestor`） | 止める（`TrailError`）。push も PR の作成もしない | `release-steps` の `refused`。理由に、版上げの元のブランチをマージ先に追いつかせること | リモートに何も残らないので、追いついた後に `assemble` を打ち直す |
| `assemble`（PR の作成の後。`ConfigPair`） | PR の本文の資料を組めない | 照会の失敗、応答の HEAD が push した SHA と違う、push の後にマージ先が進んで先端を含まなくなった | `read_pair`・`release_config.release_differs`・`GitHub.compare_contains` | 止める。PR の本文は書かない | 照会の失敗は `release-steps` の失敗、ほかは `refused`。どちらも結果に PR 番号を返す | `assemble` は打ち直さない（リモートにリリースブランチが既にあるとして止まる）。先端を含まなくなったときは PR をマージ先に追いつかせる。その後、返った PR 番号で `materials --pr` を打って資料を作り直し、その資料で提示する |
| `collect`（PR を作る前の集計。`BaseConfig`） | マージした後の設定が決まらない | 手元で固定した HEAD が配布の設定を変え、マージ先の先端を含まない。先端の SHA が手元に無い場合も含む | `release_config.release_differs` と手元の Git（`merge-base --is-ancestor`） | 止める（`TrailError`） | `release-steps` の `refused`。理由に、集計の元のブランチをマージ先に追いつかせること | 追いついた後に打ち直す |
| `collect` | 比較を読めない | REST の失敗 | `compare_contains` | 呼び出し元へ返す（`GitHubError`） | `release-steps` の失敗 | 打ち直せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `render`（`test_release_materials.py`） | 「マージ先:」「設定の版:」の行と、`pickup` を含む届き方の行を書く | `before` があるときだけ変更の行を書く | — |
| `collect`（`test_release_materials.py`） | 手元・マージ先・HEAD の設定を別の届け先にしても、届き方は HEAD、oid はマージ先の値になる | 組み立ての `writes` が届け先を変える `assemble` で HEAD の設定が使われる | HEAD が先端を含まないと `TrailError` |

## 読み手役の確かめを起動するコード（`docrebuild/gate.py`・`docrebuild/cli.py`）

満たす決定: 決定 1、I2（資料と提示の時点の照合）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `plan_reads` | `domains/docrebuild/gate.py` | 変更 | `(run: Run, rows: Sequence[Mapping[str, Any]], facts: Optional[ApprovalFacts]) -> Plan` | 承認の事実から質問を組む |
| `drive_gate` | 同上 | 変更 | `(args, hub_of, ci_watch, facts_of: Callable[[GitHub, PullView], tuple[Optional[ApprovalFacts], Optional[ConfigPair]]]) -> dict` | 設計ゲートでは事実を読まず、リリースのゲートでは 1 回の照会から事実と照会の応答を得る |
| `material_mismatch` | 同上 | 新設 | `(material: str, pair: ConfigPair) -> Optional[str]` | 資料の HEAD・「マージ先:」「設定の版:」の行が照会の応答と違えば理由を返す |
| `_facts` | `domains/docrebuild/cli.py` | 新設 | `(hub: GitHub, view: PullView) -> tuple[ApprovalFacts, ConfigPair]` | `read_pair` と `facts_of` を呼ぶ。読めなければ `gate.Precondition` |

- `drive_gate`
  - 事後条件: `--gate release` で `material_mismatch` が理由を返せば、読み手役を起動せずに `stopped` を返す。理由には `release-steps materials` で作り直すことを書く。設計ゲートでは照合しない
  - 副作用: リリースのゲートだけ GraphQL を 1 回

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `drive_gate` | 資料が古い | 資料を組んだ後に設定かマージ先が変わった | `material_mismatch` | 止める | `stopped`（`precondition`）と作り直しの案内 | 資料を作り直して打ち直す |
| `_facts` | 設定を読めない | 照会の失敗・形の誤り | `read_pair`・`facts_of` | 止める（`Precondition`） | `stopped`（`precondition`） | 打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `material_mismatch` | `approval_decide.material_head` | `grep -n 'def material_head' approval_decide.py` | 使う（`release_approval.material_fixed` へ移し、3 行を同時に読む） |
| `_facts` | `docrebuild/cli._form` | 読んで比べた | 使えない。手元の設定を読む。置き換えて消す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `drive_gate`（`tests/domains/docrebuild/test_docrebuild_gate.py`） | 行が一致する資料で読み手役を起動する | 設計ゲートの資料（行が無い）でも起動する | 資料を組んだ後にマージ先の設定を変えると起動せずに止まる |

## マージする主体の決定（`route_decide.py`）

満たす決定: 決定 2、決定 5、受け入れ条件 5・10

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Merger` | `domains/release/route_decide.py` | 新設 | `StrEnum`（`review`・`human`・`workflow`・`workflow_dispatch`・`ndf_ci_merge`） | マージする主体の 5 つの値 |
| `cd_handles` | 同上 | 新設 | `(strategy: Strategy, base_ref: str, head_ref: str) -> bool` | PR を CD の workflow が扱うか（`approval-check` と同じ規則） |
| `merger_of` | 同上 | 新設 | `(strategy: Strategy, base_ref: str, head_ref: str) -> Merger` | 設計文書の「マージする主体」の表を上から当てる |

- `merger_of`
  - 事後条件: `cd_handles` が真で `merge_on` が `approval_comment` なら `workflow`、`dispatch` か書かないなら `workflow_dispatch`
- `cmd_approval_check` は、これまでのマージ先とリリースブランチの書式の分岐を `cd_handles` へ置き換える

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `cd_handles` | `cli.cmd_approval_check` の分岐・`names_decide.formats_of` | `sed -n 180,196p domains/release/cli.py` | 使う（分岐の本体を移し、`cmd_approval_check` もこれを呼ぶ） |
| `merger_of`・`Merger` | `route_decide.landing_of`・`trail.trail_writer` | `grep -n 'def landing_of\|def trail_writer' domains/release/*.py` | 使う（`approval.via`・`merge.actor` の読み方は同じ値から取る）。workflow が扱うかと `merge_on` を読む関数は無いので足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `merger_of`（`test_release_approval.py`） | 表の 4 行がそれぞれの値になる | `trunk` で版を上げない `main` 宛ての PR が `ndf_ci_merge` になる | `cd` の有無だけで分けると落ちる組み合わせ |

## 提示・正本の記録の形と回答の規則（`core/release_approval.py`）

満たす決定: 決定 2、I1・I2・I3

この設計では、これまで `approval_decide` にあった証跡と提示の読み書き（`Trail`・`Presentation`・`render_trail`・`render_request`・`parse`・`parse_request`・`material_head` と、行の見出しの定数）を、このモジュールへ移す。`ndf ci merge` が写しの元の回答と提示を読むためである。`approval_decide` は移した名前を読み込んで使い、CD の判定だけを持つ。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Fixed` | `core/release_approval.py` | 新設 | `NamedTuple(base: str, production: bool, config: str, merger: str)` | 提示が固定した 4 行（MVV 判定の正本では `production` を使わない） |
| `Presentation` | 同上 | 変更（移す） | `NamedTuple(order, head, material, hashed, comment_id: int, author_id: int, edited: bool, fixed: Optional[Fixed], repo: Optional[str], number: Optional[int])` | 提示 1 件。4 行が無い古い形では `fixed` が `None` |
| `Trail` | 同上 | 変更（移す） | `NamedTuple(order, author, answer, sha, by, material, comment_id: int, author_id: int, edited: bool, presentation: Optional[int], after: Optional[int \| Literal["none"]], judged: Optional[Fixed])` | 正本 1 件。「回答した提示:」「前の回答:」と、MVV 判定の 3 行を持つ |
| `render_request` | 同上 | 変更（移す） | `(material: str, head: str, material_sha256: str, fixed: Fixed, repo: str, number: int) -> str` | 提示のコメントに 4 行とリポジトリ・PR 番号を書く |
| `render_trail` | 同上 | 変更（移す） | `(answer: str, sha: str, by: str, material_sha256: Optional[str], presentation: Optional[int], after: Optional[str], judged: Optional[Fixed]) -> str` | 正本に「回答した提示:」「前の回答:」か MVV 判定の 3 行を書く |
| `parse`・`parse_request` | 同上 | 変更（移す） | `(c: Authored, order: int) -> Optional[Trail]`・`(c: Authored, order: int) -> Optional[Presentation]` | コメントから読み、ID・書き手の ID・編集の有無を持たせる |
| `MaterialFixed`・`material_fixed` | 同上 | 新設 | `NamedTuple(head, base: Optional[str], config: Optional[str])`・`(material: str) -> Optional[MaterialFixed]` | 資料の HEAD・「マージ先:」・「設定の版:」の行を読む |
| `Chain`・`answer_chain` | 同上 | 新設 | `NamedTuple(latest: Optional[Trail], members: frozenset[int])`・`(answers: Sequence[Trail], presentation: Presentation) -> Chain` | 設計文書の「`--after` の照合」の規則 1〜5 で、提示への有効な最新の回答と連なりを決める |
| `legacy_presentation_of` | 同上 | 新設 | `(answer: Trail, presented: Sequence[Presentation]) -> Optional[Presentation]` | 「回答した提示:」が無い回答を、前で最も新しく HEAD と SHA-256 が同じ提示に結び付ける |
| `first_per_key` | 同上 | 新設 | `(records: Sequence[tuple[Hashable, int]]) -> dict[Hashable, int]` | 同じキーの記録のうち、コメントの ID が最も小さい 1 件を有効にする（起動の意図・再開・キューへの追加の記録で共有） |
| `fixed_mismatch` | 同上 | 新設 | `(fixed: Fixed, now: Fixed) -> list[str]` | 違う行の名前を返す（`workflow` と `workflow_dispatch` は互いに別の値として比べる） |

- `answer_chain`
  - 事前条件: `answers` は同じ提示への回答（`presentation` の ID か、古い形なら `legacy_presentation_of` で結び付いたもの）である。書き手と編集の条件は呼び出し元が先に絞る
  - 事後条件: 「前の回答:」が無い回答は投稿の順で直前の回答を親とみなす。規則 2・5 で除いた回答は `members` に入らない。値が混じる集まりでは最も早い却下が有効になる
  - 計算量: 回答の数を n として O(n log n)（集まりごとに並べ替える）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `parse`・`parse_request` | 行が読めない | 手で書いた・壊れたコメント | 関数の中 | `None` を返す（数えない） | 無し | — |
| `render_trail` | 値が不正 | 回答の語彙・SHA の形 | 関数の入口 | 止める（`ValueError`。今のまま） | 呼び出し元の `TrailError` | 呼び出し元を直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `answer_chain` | `approval_decide.judge` の投稿の順の比較 | 読んで比べた | 使えない。投稿の順で最後の回答を選ぶ |
| `first_per_key` | `merge_approval.write_merge_row` の識別子の重なりの確かめ | `grep -n 'record_id' core/merge_approval.py` | 使えない。同じ識別子を書かないだけで、並行して書いた記録から 1 件を選ばない |
| `material_fixed` | `approval_decide.material_head` | 同上 | 使う（同じ読み方で 3 行に広げ、`material_head` はこれを呼ぶ） |
| `legacy_presentation_of` | `approval_decide.latest_presentation` | 同上 | 使えない。HEAD への最新の提示を返すだけで、回答の前の提示を選ばない |
| `fixed_mismatch` | `merge_approval.MergeTarget.same` | `grep -n 'def same' core/merge_approval.py` | 使えない。4 つの値の一致だけを返し、違う行の名前を返さない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `answer_chain`（`test_trail.py`） | 承認 → 却下 → 承認の連なりで最後の承認 | 設計文書の規則 2 の例（A・B・D・C の順）で D。同じ `--after` の同じ値の承認 2 件で早い方 | 承認と却下が同じ集まりなら却下 |
| `legacy_presentation_of` | 前で最も新しい提示に結び付く | 提示より前の回答を結び付けない | SHA-256 が違えば `None` |
| `first_per_key` | キーごとに最小の ID | 1 件だけ | 空の入力で空 |

## マージの承認の書き込みと数え方（`core/merge_approval.py`）

満たす決定: 決定 2、決定 3、I1・I3・I4・I5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `MergeRow` | `core/merge_approval.py` | 変更 | `NamedTuple(answer, by, target, production, record_id, origin: Optional[int] = None, comment_id: int = 0)` | 写しは元の回答のコメントの ID を持つ |
| `render_merge_row`・`_parse_merge_row` | 同上 | 変更 | 今のまま | 「元の回答:」の行を書き、読む |
| `rows_of` | 同上 | 新設 | `(comments: Sequence[Authored], viewer: Viewer) -> list[MergeRow]` | 読んだコメントの一覧から数える行を返す（`merge_rows` はこれを呼ぶ） |
| `merge_judgment` | 同上 | 変更 | `(rows: Sequence[MergeRow], now: MergeTarget, origins: Mapping[int, OriginState]) -> Optional[MergeRow]` | 写しは `origins` が「数える」とした元の回答だけを候補にし、却下の取り消しは元の回答の投稿の順で比べる |
| `OriginState` | 同上 | 新設 | `NamedTuple(counts: bool, rejected_in_chain: bool, order: int)` | 元の回答 1 件の I1 の判定結果（呼び出し元が `release_approval` の規則で作る） |
| `origin_states` | 同上 | 新設 | `(comments: Sequence[Authored], viewer: Viewer, now: MergeTarget, fixed_now: Fixed) -> dict[int, OriginState]` | 正本と提示を読み、写しの元の回答ごとに I1 の 5 つの条件と却下の連なりを決める |
| `write_answer_row` | 同上 | 新設 | `(hub: GitHub, row: MergeRow, viewer: Viewer, reaches: bool, seen: Optional[Sequence[Authored]] = None) -> str` | 承認で `reaches` が偽なら書かずに `not_required`、それ以外は同じ識別子が無ければ書いて `written`、あれば `already` |
| `JudgmentStale` | 同上 | 新設 | `class JudgmentStale(TrailError)` | MVV 判定の後に HEAD・マージ先・設定が変わった |
| `QueueRecords`・`queue_records_of` | 同上 | 新設 | `NamedTuple(enqueues, bindings, dequeues, results)`・`(comments, viewer, approval: Optional[int]) -> QueueRecords` | キューへの追加・結び付け・外す意図・外した結果の 4 つの記録を読む |
| `entry_binding` | 同上 | 新設 | `(records: QueueRecords, enqueued_at: str) -> Optional[Binding]` | 今の項目の追加時刻を持つ最も新しい結び付け |
| `DequeueOutcome` | 同上 | 新設 | `NamedTuple(dequeue: str, record: str, error: Optional[str])` | 外す変更の結果（`outputs.dequeue` の値）と、記録の成否（`written`・`intent_failed`・`result_failed`）を別々に持つ。`error` は記録の失敗の内容 |
| `dequeue_recorded` | 同上 | 新設 | `(hub: GitHub, number: int, entry_at: Optional[str], basis: int, reason: str) -> DequeueOutcome` | 外す意図を書き、`hub.dequeue` を呼び、結果を書く。意図を書けなくても `hub.dequeue` は呼ぶ |

- `write_answer_row`
  - 事前条件: `reaches` は `release_config.reaches_production` の値（マージ先と HEAD の設定の論理和）
  - 事後条件: 却下は `reaches` によらず書く。同じ `record_id` の行を重ねない。写しの `record_id` は `release-approval:<元の回答のコメントの ID>`
  - 副作用: コメントの一覧の読み取り（`seen` を渡せば 0 回）と、書くときだけ投稿 1 回
- `dequeue_recorded`
  - 事後条件: 意図の記録は `hub.dequeue` の前に書く。照会と外す変更の間に書き込みを挟まない。結果の記録は `hub.dequeue` が値を返したときだけ書く
  - 事後条件（意図を書けないとき）: 意図の投稿が失敗しても、`hub.dequeue` は同じ `entry_at` で呼ぶ。外す変更は PR が誤ってマージされるのを防ぐ操作で、記録は外された側が入れ直すための補助だからである。結果の記録は、指す意図の記録が無いので書かない。返す値は、`dequeue` に `hub.dequeue` の結果、`record` に `intent_failed`、`error` に投稿の失敗の内容である。この場合、外された項目の承認のコマンドは記録を見つけられず、入れ直さずに止まる（設計文書の「確かめた項目にだけ外す」の、記録が無いときの扱い）。安全側に倒れるだけで、PR は誤ってマージされない
  - 事後条件（結果を書けないとき）: `dequeue` に `hub.dequeue` の結果、`record` に `result_failed` を返す。外す変更の結果は変えない
  - 副作用: 投稿 2 回と、`hub.dequeue` の GraphQL（意図を書けないときは投稿 1 回の試みと GraphQL）

これまでの `ci_cli._write_answer` の規則は `write_answer_row` へ移す（決定 3）。`ndf ci answer` と `release-steps answer` の両方がこれを呼ぶ。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `write_answer_row` | 投稿できない | REST の失敗 | `Publisher.comment` | 呼び出し元へ返す（`GitHubError`） | `answer` が `failed` と写しを補う `next` | 正本は残す。`--resume` で補える |
| `write_answer_row` | 利用者を読めない | `viewer` の ID が 0 | `rows_of` | 止める（`TrailError`、`NO_LOGIN`） | `TrailError` | 読める token で打ち直す |
| `dequeue_recorded` | 意図を書けない | REST の失敗 | `Publisher.comment` | 外す変更は送り、結果の記録は書かない。`record: intent_failed` で返す | `outputs.dequeue` は外す変更の結果のまま。理由に、記録を書けなかったことと、外された項目の承認のコマンドは自動では入れ直さないので、そのマージのコマンドを打ち直せばキューへ入れ直せることを書く | 記録だけを補う打ち直しは無い（外された側がマージのコマンドを打ち直す） |
| `dequeue_recorded` | 結果を書けない | REST の失敗 | `Publisher.comment` | `record: result_failed` で返す | `outputs.dequeue` は外す変更の結果のまま。理由に、結果の記録を書けなかったことを書く | 外された側の待ちは、結果の無い意図の記録として 1 回読み直してから止まる |
| `dequeue_recorded` | 外せない | GraphQL の失敗 | `hub.dequeue` | `failed` を書いて返す | `outputs.dequeue: failed` | 却下は `--resume` で打ち直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `rows_of` | `merge_rows` | 読んだ | 使う（本体を取り出し、`merge_rows` は読み取りと `rows_of` の呼び出しだけにする） |
| `write_answer_row` | `ci_cli._write_answer`・`write_merge_row` | `grep -rn '_write_answer\|write_merge_row' src` | 使う。規則を移し、書き込みは `write_merge_row` を呼ぶ |
| `origin_states` | `release_approval.answer_chain`・`same_writer` | 同上 | 使う |
| `dequeue_recorded` | `GitHub.dequeue` | 同上 | 使う（結果を返す形に変える） |
| `queue_records_of`・`entry_binding` | `rows_of`・`same_writer` | 同上 | 使う（書き手と編集の条件は同じ関数で見る）。キューの記録を読む関数は無いので足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `merge_judgment`（`test_ci_cli_target.py`） | 有効な最新の承認の写しを数える | 提示し直した後の前の写し・規則 2 で除いた却下を数えない | 別のアカウントの写し・設定の版か主体が違う写しを数えない |
| `write_answer_row`（`test_ci_cli_answer.py`・`test_trail.py`） | 反映される承認で `written` | 2 回目で `already`。反映されない承認で `not_required`。設定が `unknown` で書く | 投稿の失敗を送出する |
| `dequeue_recorded` | 偽の GitHub に届く要求の順が「意図の投稿 → 照会 → 外す → 結果の投稿」 | 項目が入れ替わると `entry_changed` | 外す変更の失敗で `dequeue: failed`。意図の投稿だけが失敗する偽の GitHub で、照会と外す変更は届き、結果の投稿は届かず、`dequeue: removed`・`record: intent_failed` を返す。結果の投稿だけが失敗すると `dequeue: removed`・`record: result_failed` |

## マージ先と PR の HEAD の設定の照会（`core/release_config.py`）

満たす決定: 決定 1、決定 2、I2・I4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ConfigPair` | `core/release_config.py` | 新設 | `NamedTuple(base: FileAt, head: FileAt, pull: PullState, default_branch: str, strict_protected: bool)` | 1 回の応答から取った 2 つの設定と PR の状態 |
| `PullState` | 同上 | 新設 | `NamedTuple(number, base_ref, head_ref, head_sha, merged, in_queue, merged_at, enqueued_at: Optional[str])` | 照会で読んだ PR の状態 |
| `BaseConfig` | 同上 | 新設 | `NamedTuple(base: FileAt, base_ref: str, tip_sha: str)` | PR を作る前の集計で読む、マージ先の設定と先端の SHA。PR がまだ無いので HEAD の設定と PR の状態を持たない |
| `read_base` | 同上 | 新設 | `(hub: GitHub, base_ref: str) -> BaseConfig` | `branch_file_with` にマージ先の先端の oid を別名で載せ、マージ先の `.ndf/project.json` と先端の SHA を 1 回で読む |
| `read_pair` | 同上 | 新設 | `(hub: GitHub, number: int, base_ref: str, head_sha: str) -> ConfigPair` | `branch_file_with` に HEAD の `.ndf/project.json`・PR の状態・既定のブランチ・従来の保護の `requiresStrictStatusChecks` を別名で載せて 1 回で読む。返すのは、応答の PR の状態と、その状態の `base_ref`・`head_sha` で読んだ設定の本文の組だけである |
| `PairMoved` | 同上 | 新設 | `class PairMoved(GitHubError)` | 照会に使った `base_ref`・`head_sha` が、同じ応答の PR の状態と違った |
| `reaches_production` | 同上 | 新設 | `(pair: ConfigPair, repo: str) -> bool` | マージ先と HEAD の両方の設定を `production_merge.judge` で判定し、どちらかが反映されるなら真 |
| `release_differs` | 同上 | 新設 | `(base: Mapping, head: Mapping) -> bool` | マージ先と HEAD の `branch_strategy` のセクション（検証済み）を受け、`release` が違うか。`ConfigPair` と `BaseConfig` のどちらの経路でも、呼び出し元が 2 つのセクションを組んで渡す（`collect` の箇条） |

- `read_pair`
  - 副作用: GraphQL 1 回（`branch_file_with` の 1 回目の要求に収まる件数で選択を組む）
  - 事後条件: どのコマンドも、同じ判定のために 2 回目を打たない。本文と oid は同じ応答から取る。`PairMoved` のときも、自動では打ち直さない（下の箇条）
  - 例外: `--approval` を受けた `ndf ci merge` が規則の無い `strict` で早送りするときだけ、CI の待機の後に 1 回打ち直す（下の「`ndf ci merge` の照合とキューの待ち」の `_merge` の表）。これは `PairMoved` の打ち直しではなく、待つ間に変わりうる設定を、本番のブランチを進める直前に照らし直すための、必ず行う照会である
  - 事後条件: 照会に使った `base_ref`・`head_sha` が、応答の `pull.base_ref`・`pull.head_sha` と 1 字も違えば、`ConfigPair` を返さずに `PairMoved` を送出する。照会の本文は呼び出し元が先に読んだ ref と SHA で選ぶので、その間に PR が更新されると、新しい PR の状態と古い HEAD の設定の組が返りうるためである。組が食い違ったまま返すと、利用者は新しい HEAD への質問として古い HEAD の届け先を示されたまま承認できる。照会は打ち直さず、呼び出し元が止まって、利用者か会話のセッションがコマンドを打ち直す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_pair` | 照会の失敗 | ネットワーク・認証 | `branch_file_with` | 呼び出し元へ返す（`GitHubError`） | 呼び出し元ごとの失敗 | 打ち直せる |
| `read_pair` | PR の状態が読めない | 応答に `pullRequest` が無い | 関数の中 | 止める（`GitHubError` を送出） | 同上 | 打ち直せる |
| `read_pair` | 照会の間に PR が変わった | 呼び出し元が ref と SHA を読んだ後に、マージ先の付け替えか push があった | 応答の PR の状態と引数の比較 | 止める（`PairMoved`） | `present`・`answer`・`materials` は `stopped`（`refused`）、`ndf ci merge` は `TARGET_MOVED`、CD の判定は承認待ち。どれも理由に「照会の間に PR が更新された。打ち直す」と書く | そのまま打ち直せる（打ち直すと新しい ref と SHA で読む） |
| `reaches_production` | 設定が読めない・本番の設定が無い | `unknown`・`unset` | `production_merge.judge` | 真を返す（反映されるとみなす） | 無し | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read_pair` | `GitHub.branch_file_with` | `grep -n 'def branch_file_with' adapters/github.py` | 使う。照会を新しく書かない |
| `reaches_production` | `production_merge.judge`・`reaches_production` | `grep -n 'def reaches_production' core/production_merge.py` | 使う。2 つの判定の論理和だけを足す |
| `release_differs` | `branch_strategy.of_project`・`load_at_commit`・`canonical_json` | `grep -n '^def ' core/branch_strategy.py` | 使う（`release` のセクションを `canonical_json` で比べる。セクションの検証は、呼び出し元が照会の本文なら `of_project`、手元のコミットなら `load_at_commit` で済ませる） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_pair`（`test_github_branch_file_with.py`） | 偽の GraphQL に届く要求が 1 回 | 選択の件数が上限の 1 つ手前 | 応答に PR が無いと送出する。応答の PR の `head_sha` か `base_ref` が引数と違うと `PairMoved` を送出し、組を返さない |
| `reaches_production` | マージ先が手動だけで HEAD が自動を足すと真 | 両方とも手動だけで偽 | 片方が `unknown` で真 |

## 提示と回答（`trail.py`・`approval_decide.py`・`release/cli.py`）

満たす決定: 決定 2、決定 4、受け入れ条件 5・7・8・9、I1〜I5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Presented` | `domains/release/trail.py` | 変更 | `NamedTuple(head, asked, judgment, presentation: Optional[int], fixed: Fixed, after: Optional[int], copy_missing: bool, reject_hold: bool)` | 提示の結果。回答のコマンドと `next` を組む値を持つ |
| `present` | 同上 | 変更 | `(hub: GitHub, number: int, material: str, pair: ConfigPair, merger: Merger, reask: bool = False) -> Presented` | 却下の保留の確かめ → 古い形の分岐 → 資料の照合 → 提示を省く判定 → 提示の順に進む |
| `Shown` | 同上 | 変更 | `NamedTuple(head, material_sha256=None, presentation: Optional[int]=None, after: Optional[str]=None, judged: Optional[Fixed]=None)` | 回答のコマンドが運ぶ値 |
| `Answered` | 同上 | 新設 | `NamedTuple(judgment, merge_approval: Optional[str], dequeue: Optional[str], origin: int)` | `answer` と `resume` の結果 |
| `answer` | 同上 | 変更 | `(hub: GitHub, number: int, value: str, by: str, shown: Shown, pair: ConfigPair, merger: Merger, writer: str = WRITER_ANSWER) -> Answered` | 照合し、正本を書き、有効かを読み直す。却下なら、写しより先に `dequeue_recorded`（`entry_at` なし、根拠は却下の正本）でキューから外す。その後に写しを作る |
| `resume` | 同上 | 新設 | `(hub: GitHub, number: int, origin: int, pair: ConfigPair, merger: Merger) -> Answered` | 元の回答から写しだけを補い、却下なら `dequeue_recorded` で確かめた項目にだけキューから外す |
| `rejected_hold` | 同上 | 新設 | `(comments: Sequence[Authored], viewer: Viewer, pair: ConfigPair, merger: Merger) -> Optional[int]` | 設計文書の「資料の照合で止まる場合の却下の再開」の 5 つの条件がそろえば、却下の正本の ID を返す |
| `judged` | 同上 | 変更 | `(hub: GitHub, pull: Pull, now: Now, human_only: bool = False) -> Read` | CD の判定に判定の時点の値を渡す |
| `Now` | `domains/release/approval_decide.py` | 新設 | `NamedTuple(head: str, fixed: Fixed, timeline: Optional[Timeline] = None)` | 判定の時点の HEAD と 4 行と、古い形の記録のときだけ読むタイムライン |
| `judge` | 同上 | 変更 | `(found: Sequence[Trail], presented: Sequence[Presentation], now: Now) -> Judgment` | 設計文書の「CD の workflow が正本を数える条件」の表で数え、`Judgment` に `stale`（`user`・`mvv`）を持たせる |
| `present_routes` | `domains/release/cli.py` | 変更 | `(repo: str, pr: int, presentation: int, after: Optional[int]) -> dict` | `--repo`・`--presentation`・`--after` を持つ回答のコマンド |
| `merge_next` | 同上 | 新設 | `(repo: str, pr: int, shown: Presented, merger: Merger, strategy: Strategy, approval: int) -> Optional[dict]` | 主体ごとのマージのコマンド（`ndf ci merge` の全引数か `dispatch-merge`）を組む |
| `cmd_present`・`cmd_answer` | 同上 | 変更 | `(args) -> dict` | `read_pair` を 1 回打ち、主体を決め、結果の表のとおりに `outputs` と `next` を返す |
| `_answer_args` | 同上 | 変更 | `(p) -> None` | `--repo`・`--presentation`・`--after`・`--resume`・`--judged-base`・`--judged-config` を足す。`--answer` は `--resume` が無いときだけ必須 |
| `_ERRORS` | 同上 | 変更 | 定数 | `JudgmentStale` を `TrailError` より前に置き、`approval_stale` へ写す |

- `present`
  - 事前条件: `pair` は同じコマンドで 1 回だけ読んだ応答である
  - 事後条件: 新しく提示したら `asked` が真で `presentation` に新しいコメントの ID が入る。提示を省くのは、最新の提示の HEAD・SHA-256・4 行が今と同じで回答があり、主体が `ndf_ci_merge` なら提示と回答の書き手が今の token と同じときだけ。`reask` なら提示を省く条件を満たしていても新しく書かずに `GATE` を返す
  - 副作用: 提示するときだけ投稿 1 回。古い形の記録があるときだけタイムラインの GraphQL 1 回
- `answer`
  - 事前条件: `by == "user"` なら `shown.presentation` と `shown.after` がある。`by == "mvv"` なら `shown.judged` がある
  - 事後条件: 照合（提示が最新か・4 行・書き手）が 1 つでも通らなければ、どちらの証跡も書かずに `TrailError`（MVV 判定は `JudgmentStale`）。正本を書いた後の読み直しで自分が有効な最新の回答でなければ写しを書かずに `TrailError`。却下では、写しより先に `dequeue_recorded` を `entry_at` なしで呼び、根拠（`basis`）に却下の正本の ID を渡す。外す意図と外した結果の記録は `resume` と同じく書く。外す意図の記録に失敗しても、外す変更は送る（`dequeue_recorded` の事後条件）。外す処理と写しの投稿は、片方が失敗してももう片方を試みる。`outputs.dequeue` には外す変更の結果を返し、記録の失敗（`DequeueOutcome.record`）は理由にだけ書く。外す変更が `removed`・`not_queued`・`entry_changed` なら、記録の失敗だけでは止めず、`--resume` も返さない
    - `dequeue_recorded` を使う理由: 却下を読み直してから外す変更を送るまでの間にも、利用者が再承認し、そのマージのコマンドが PR をキューへ入れ直すことがある。コメントの読み直しと GitHub の外す変更は別の要求なので、その間の入れ直しを防げない。外す意図と結果を記録しておけば、新しい承認の待ちが、設計文書の「確かめた項目にだけ外す」の条件で自分の項目が外されたと分かり、1 回だけ入れ直せる。根拠が却下なので、却下より前の承認の待ちは、承認が今は有効でないため入れ直さない
    - `entry_at` を渡さない理由: 却下の前に読んだ照会の追加時刻は、却下の後にキューにある項目を確かめる値にならない。照会の後に入った却下より前の承認の項目も外す必要があるので、項目を確かめずに外し、守る相手の回復は上の記録に任せる
  - 副作用: 正本・写しの投稿と、却下のときだけキューの GraphQL と外す意図・結果の投稿 2 回
- `resume`
  - 事後条件: 写しの対象と `reaches` は元の提示が固定した値から取る。却下では、4 行の照合が通らなくても、後の承認が無ければ `dequeue_recorded` で確かめた項目にだけ外す。後の承認があれば `superseded`
  - 事後条件（失敗のとき）: 写しの投稿と外す処理のどちらか、または両方が失敗したら、`next` を返さない。`--resume` を返すのは最初の `answer` だけで、`--resume` の結果からは打ち直しを返さない。GitHub の障害や権限の不足が続くとき、CLI の起動と GitHub への要求を繰り返さずに、止まった理由を利用者へ届けるためである。両方が失敗したときは、`outputs.merge_approval: failed` と `outputs.dequeue: failed` を両方返し、理由には外す処理の失敗を先に書く（PR がキューに残ると本番へマージされうるため）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `present` | 資料が古い | 資料の HEAD・マージ先・設定の版が今と違う | `material_fixed` と `pair` の比較 | 止める（`TrailError`） | `stopped`（`refused`）と作り直しの案内 | 資料を作り直す |
| `present` | 工程の承認資料を渡した | 資料に 2 行が無い | 同上 | 止める（`TrailError`） | 同上 | 設計 PR は工程の承認ゲートで扱う |
| `answer` | 提示が古い・4 行が違う | 提示の後に変わった | `fixed_mismatch` | 止める（`TrailError`） | `stopped`（`refused`）と作り直しの案内 | 資料を作り直す |
| `answer` | 提示の書き手が違う | 別のアカウントで提示した | `same_writer` | 止める（`TrailError`） | 同じアカウントで提示し直す案内 | 提示し直す |
| `answer` | 別の回答が先に記録された | 再送の間に利用者が回答した | `answer_chain` | 止める（`TrailError`） | `present` を打ち直す案内 | 書いた正本は消さない |
| `answer` | MVV 判定の後に変わった | HEAD・マージ先・設定 | `--presented`・`--judged-*` と `pair` の比較 | 止める（`JudgmentStale`） | `stopped`（`approval_stale`）と `routes.retry` | 工程が流し直す |
| `answer` | 写しを書けない | REST の失敗 | `write_answer_row` | 正本を残して止める | `stopped`、`outputs.merge_approval: failed`、`next` に `--resume` | `--resume` で補う |
| `resume` | 写しをまた書けない | REST の失敗が続く | `write_answer_row` | 正本を残して止める | `stopped`、`outputs.merge_approval: failed`、`next` 無し。理由に正本が残ることと写しを補うコマンドを書く | 自動では打ち直さない。原因を直した後に理由のコマンドか `present` から続ける |
| `answer` | キューから外せない | 外す変更（GraphQL）の失敗 | `dequeue_recorded` | 正本を残し、写しの投稿を試みてから止める | `stopped`、`outputs.dequeue: failed`、`next` に却下への `--resume`（写しも失敗していれば、同じ `--resume` が両方を補う） | `--resume` を 1 回打つ |
| `answer`・`resume` | 外す意図か結果の記録だけを書けない | REST の失敗 | `dequeue_recorded` の `record` | 外す変更の結果で決める。記録の失敗だけでは止めない | `outputs.dequeue` は外す変更の結果（`removed` など）。理由に記録を書けなかったことを書く。写しが書けていれば `next` を返さない | 外された項目の承認のコマンドは自動では入れ直さない。そのマージのコマンドを打ち直せばキューへ入れ直せる |
| `resume` | キューから外せない（写しの投稿も失敗した場合を含む） | 外す変更（GraphQL）の失敗が続く | `dequeue_recorded` | 正本を残して止める | `stopped`、`outputs.dequeue: failed`、`next` 無し。理由に、PR がキューに残っている（マージされうる）こと、外す処理の失敗の内容、原因を直した後に打つ `answer --resume <元の回答のコメントの ID>` を書く。失敗の種類を `outputs.dequeue_cause`（`transient`・`permission`・`other`。`result.schema.json` の列挙に足す）で返す。`GitHubError` の HTTP の状態が 401・403 か、GraphQL のエラーの種類が権限の不足なら `permission`、通信の失敗・5xx なら `transient`、それ以外は `other` とする。写しも失敗していれば `outputs.merge_approval: failed` を併せて返す | CLI は続けて打ち直さない。`transient` なら、会話のセッションが GitHub の稼働状況で復旧を確かめた後に、理由のコマンドを 1 回打つ（設計文書の手順 4 の表）。`permission`・`other` は利用者へ戻す |
| `answer`・`resume` | 外す前にマージされた | キューが先に完了した | `Dequeued.merged` | 止める（`TrailError`） | 理由にマージコミットの SHA | 戻せない。利用者へ伝える |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `cmd_present` | 主体が `review`・`human` | `OK`、`outputs.writer` が `github`・`land`、`next` 無し |
| `cmd_present` | 新しく提示した | `GATE`、`routes.approved`・`rejected` |
| `cmd_present` | 既存の承認で写しが要り、欠けている | `OK`、`next` に `--resume` |
| `cmd_present` | 既存の承認で写しがあるか要らない | `OK`、`next` に `merge_next` の結果（`workflow` と、`merge_on` を書かない `workflow_dispatch` では無し） |
| `cmd_present` | 既存の却下 | `OK`、写しが欠けているかキューにあり後の承認が無ければ `next` に却下への `--resume` |
| `answer` | 有効な最新の回答が `--after` の回答と同じ | 新しい回答として書く |
| `answer` | 有効な最新の回答が `--after` の子で、同じ値・同じ書き手・未編集 | 正本を書かず、写しが無ければ作る |
| `answer` | それ以外 | 書かずに `TrailError` |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ `--after` を持つ 2 つの `answer` | PR のコメント | 取らない。投稿の後の読み直しと `answer_chain` で有効な 1 件を決める | 有効でない側は `TrailError`。正本は消さず、どの判定も数えない |
| `answer`（却下）と `ndf ci merge`（キューへの追加） | merge queue の項目 | 取らない。両方が自分の書き込みの後に相手の状態を読み直す | 設計文書の「この設計が保証しないこと」の範囲だけ残る |
| `answer` の写しの打ち直し | 写しのコメント | 記録の識別子 `release-approval:<ID>` で重ねない | `--resume` は何度打っても 1 件 |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `cmd_present`・`cmd_answer` | `outputs.writer`・`merger`・`repo`・`state`・`merge_approval`・`dequeue` | 結果 JSON | 資料の本文（PR のコメントに書く前に伏せる値は今のまま `Publisher` が伏せる） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `resume` | `answer` の照合 | 読んで比べた | 使う（照合の内部関数を共有し、正本の投稿だけを省く） |
| `rejected_hold` | `release_approval.answer_chain`・`merge_judgment` | `grep -rn 'answer_chain\|merge_judgment' src` | 使う |
| `merge_next` | `result.command` | `grep -n 'def command' contracts/result.py` | 使う |
| `Answered` | `approval_decide.Judgment` | 読んだ | 使えない。写しとキューの結果を持たない。`Judgment` を中に持つ |
| `Now` | `trail.Read` | 読んだ | 使えない。判定の時点の 4 行を持たない |
| `cmd_dispatch_merge` | `cli.cmd_merge` | 読んだ | 使えない。CD の中で打つマージで、起動の要求を送らない。引数の受け方（`_pr`・`_common`）は使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `cmd_present`（`test_trail.py`） | 処理の手順の表の 5 行の出力が `result.schema.json` と `result.answer_errors` を満たす | `--reask` で新しいコメントを書かない | 資料が古いと `TrailError` |
| `answer`（`test_trail.py`） | 承認で正本と写しが 1 件ずつ。却下で、偽の GitHub に届く要求の順が「正本の投稿 → 読み直し → 外す意図の投稿 → 照会 → 外す → 結果の投稿 → 写しの投稿」 | 再送で正本が増えない。却下の読み直しの後、外す変更の前に承認 B のコマンドが PR を入れ直す順で、外した結果の記録が残り、B の待ちが 1 回だけ入れ直す | 照合・書き手・先の回答・MVV 判定の後の変化・写しの失敗・外せないの各行。却下で外す意図の投稿だけが失敗する偽の GitHub でも、外す変更が届いて `outputs.dequeue: removed` を返し、理由に記録の失敗が載り、`--resume` を返さない |
| `resume` | 写しだけを 1 件書く | 2 回目で `already` | 打ち直しの間の却下で `TrailError`。後の承認があると `superseded`。写しの投稿の失敗では `next` を返さない。外す処理だけが失敗しても `next` を返さない（`answer` の外す処理の失敗から `--resume` を打ち、そこでも失敗させる順で、`--resume` が 1 回だけ打たれる）。写しと外す処理の両方を失敗させると、`next` 無しで `merge_approval`・`dequeue` の両方が `failed` になる。外す変更が 502 で失敗すると `dequeue_cause: transient`、403 で失敗すると `permission` を返す |
| `judge`（`test_release_approval.py`） | 4 行が同じ利用者の承認を数える | 3 行を持つ MVV 判定を提示の ID なしで数える | 設定の版・主体・マージ先が違えば数えず、`stale` を返す |

## workflow の起動と待ち（`release-steps dispatch-merge`）

満たす決定: 決定 2、受け入れ条件 5

`dispatch-merge` の入出力は 2 つのモジュールに分ける。`dispatch_decide.py` は設計文書の表をそのまま関数にした入出力の無い判定だけを持つ。`dispatch.py` は GitHub の読み取り・記録の投稿・起動の要求・待ちを持ち、判定は `dispatch_decide` と `approval_decide` だけに任せる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `merge_done_candidates` | `domains/release/approval_decide.py` | 新設 | `(comments: Sequence[Authored], number: int, head: str, approval: int) -> list[DoneRecord]` | (a)〜(c) を満たす編集されていない後処理の完了の記録 |
| `merge_done` | 同上 | 新設 | `(candidates: Sequence[DoneRecord], runs: Mapping[int, Optional[RunFacts]], workflow_path: str, default_branch: str, intents: frozenset[int]) -> Optional[DoneRecord]` | (d) を満たす記録（読めなかった実行は数えない）。実行の `path` を最初の `@` で分け、前の部分（`@` が無ければ全体）を `workflow_path` と比べる（GitHub の実行の API は `path` を `.github/workflows/build.yml@main` の形で返すことがある）。設計文書の「起動した ref の確かめ」のとおり、`event` が `workflow_dispatch`、`head_branch` が `default_branch`、`@` の後の ref があればそれも `default_branch` か `refs/heads/<default_branch>`、`display_title` の `dispatch=` の値が `intents` に含まれる実行だけを数える。`default_branch` は照会の `PullState` と同じ応答の `ConfigPair.default_branch`、`intents` は同じ承認の有効な起動の意図の記録のコメントの ID（`dispatch_slots` が数えたもの）である。`RunFacts` は `event` と `head_branch` を持つ。`workflow_path` は呼び出し元が、照会で読んだマージ先の設定の `release.cd.workflow` から `.github/workflows/<値>` として組む（起動の `dispatch_workflow`・一覧の `workflow_runs` に渡す値と同じ設定から取る） |
| `dispatch_slots` | 同上 | 新設 | `(comments: Sequence[Authored], viewer: Viewer, approval: int) -> DispatchSlots` | 有効な再開の記録と、枠・再開ごとの有効な意図の記録（`first_per_key` を呼ぶ） |
| `DispatchState` | `domains/release/dispatch_decide.py` | 新設 | `NamedTuple(pull: PullState, runs: tuple[RunFacts, ...], slots: DispatchSlots, responses: Mapping[int, Optional[int]], done: Optional[DoneRecord], valid: Optional[bool], deadline: Optional[str], now: str, flags: Flags)` | 判定に要る値をすべて持つ |
| `Action` | 同上 | 新設 | `NamedTuple(kind: str, send: bool, slot: Optional[str], outputs: dict, next: Optional[tuple[str, ...]], cause: Optional[str], detail: str)` | 起動するか・何を返すか |
| `decide` | 同上 | 新設 | `(s: DispatchState) -> Action` | 「`dispatch-merge` の打ち直し」の表・「起動の要求の記録」の表・上限・期限・`--recheck`・`--redispatch`・`--reopen`・`--after-cancel` を順に当てる |
| `after_run` | 同上 | 新設 | `(s: DispatchState, run: RunFacts, cancel: Optional[str]) -> Action` | `--wait-run` の完了の表 |
| `after_queue` | 同上 | 新設 | `(s: DispatchState) -> Action` | `--wait-queue` のキューを出た後の表 |
| `after_listed` | 同上 | 新設 | `(s: DispatchState, status: Optional[str]) -> Action` | 載るまでの上限に当たった後の稼働状況ごとの分岐 |
| `deadline_of` | 同上 | 新設 | `(s: DispatchState, given: Optional[str], own_intent_at: Optional[str]) -> Optional[str]` | 「期限の起点」の箇条で期限を決める（マージ済みでは `None`）。起点は、`s.slots` の最も新しい有効な再開の記録（無ければ「再開: なし」）と同じ再開の ID を持つ意図の記録の、最も早い投稿時刻である |
| `response_kind` | 同上 | 新設 | `(status: Optional[int], run_id: Optional[int]) -> str` | `rejected`（4xx）・`uncertain`（応答なし・5xx）・`run`（200 と ID）・`accepted`（204） |
| `pick_running` | 同上 | 新設 | `(runs: Sequence[RunFacts]) -> Optional[RunFacts]` | `in_progress` を優先し、無ければ最も遅く作られた未完了 |
| `cancel_cause_of` | 同上 | 新設 | `(annotations: Optional[Sequence[str]]) -> str` | `human`・`operational`・`unknown`（読めない・無い・合わない注記は `unknown`） |
| `run` | `domains/release/dispatch.py` | 新設 | `(hub: GitHub, args: DispatchArgs) -> dict` | 照会・一覧・コメントを読み、`decide` の結果で `send_once` か待ちへ進む |
| `send_once` | 同上 | 新設 | `(hub: GitHub, args: DispatchArgs, action: Action, s: DispatchState) -> dict` | 意図の記録を書き、一覧を読み直して自分が有効なときだけ起動の要求を送り、応答の記録を書く |
| `wait_run` | 同上 | 新設 | `(hub: GitHub, args: DispatchArgs, run_id: int) -> dict` | 実行の完了を `poll` で待ち、`after_run` で返す |
| `wait_listed` | 同上 | 新設 | `(hub: GitHub, args: DispatchArgs) -> dict` | 最も新しい意図の記録の ID を `dispatch=` に持つ実行が載るまで待ち、載れば `wait_run` へ移る |
| `wait_queue` | 同上 | 新設 | `(hub: GitHub, args: DispatchArgs) -> dict` | PR がキューを出るまで `poll` で待ち、`after_queue` で返す |
| `cancel_cause` | 同上 | 新設 | `(hub: GitHub, run_id: int) -> str` | 取り消された実行のジョブと注記を読み、`cancel_cause_of` で決める |
| `cmd_dispatch_merge` | `domains/release/cli.py` | 新設 | `(args) -> dict` | 引数を `DispatchArgs` にして `dispatch.run` を呼ぶ |

- `run`
  - 事前条件: `--approval` は整数。`--wait-run`・`--wait-listed`・`--wait-queue`・`--recheck`・`--redispatch`・`--reopen`・`--after-cancel` は互いに排他（argparse の排他グループ）
  - 事後条件: 起動の要求を送るのは `send_once` だけである。待ちのコマンドは起動の要求を送らない
  - 副作用: GraphQL 1 回（`read_pair`）、実行の一覧（REST、ページ数ぶん）、コメントの一覧（REST）1 回、`--reopen` の記録の投稿
- `send_once`
  - 事後条件: 有効でなければ起動せず、`running` と `--wait-listed` の `next` を返す。応答を受け取れなければ応答の記録を書かない
  - 副作用: 投稿 2 回・コメントの一覧の読み直し 1 回・起動の要求 1 回
- `wait_run`・`wait_listed`・`wait_queue`
  - 事後条件: 期限は `--deadline` をそのまま使い、決め直さない。偽の時計と偽の眠りを受ける（`poll` の引数）
- `deadline_of`
  - 事後条件: PR がマージ済みなら `None`。`--reopen` の実行では `given` を無視する。それ以外で `given` があれば `given` を返す。今の再開の区間に意図の記録があれば、その最も早い投稿時刻に `ci_budget` を足した時刻を返す。無ければ `own_intent_at`（自分が書いた意図の記録の `created_at`）から決め、それも無ければキューへの追加時刻から決める。どれも無ければ `None`
  - 再開の後の初回の起動: 今の再開の区間に意図の記録が無いので、`own_intent_at` から決める。再開の前の区間の記録の時刻は使わない
  - セッションを替えた後の待ちの再開: `given` が無い `dispatch-merge`・`--recheck` は、コメントの一覧から同じ起点を求め直す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `run` | 承認が古い | 判定の時点で `--approval` が今有効な承認でない | `approval_decide.judge` | 止める | `approval_stale` と `outputs.stale` | 資料を作り直して承認を取り直す |
| `run` | `merge_on` を書かない設定 | 起動の入力を送れない | 設定の値 | 止める | `invalid`。手動の起動の案内 | 手順書のとおり `gh workflow run` |
| `send_once` | 意図の記録を書けない | REST の失敗 | `Publisher.comment` | 起動せずに呼び出し元へ返す | `stopped` と待ちのフラグの無い `next` | 打ち直せる |
| `send_once` | 起動の要求の失敗 | 4xx・5xx・通信の失敗 | `dispatch_workflow` | `response_kind` で分け、記録を書いて返す | `stopped` か `--wait-listed` の `next` | 4xx は打ち直しで送る。5xx と通信の失敗は送らずに待つ |
| `wait_run` | 実行の読み取りの失敗 | REST の失敗 | `workflow_run` | 次の間隔で読み直す（期限まで） | 期限で `stopped`（`ci_pending`） | `--recheck` で確かめ直す |
| `wait_run` | 実行が取り消された | 置き換え・人・GitHub | `RunFacts.conclusion` | `cancel_cause` で分ける | `cancelled` の `stopped` か、待ちのフラグの無い `dispatch-merge` の `next` | 人の取り消しは `--after-cancel` を受けたときだけ起動する |
| `wait_listed` | 載らない | 要求から実行が作られなかった | 載るまでの上限 | `actions_status` を読んで `after_listed` | `--redispatch` の `next` か `stopped`（`ci_pending`） | 上限の中でだけ起動し直す |
| `cancel_cause` | ジョブ・注記を読めない | REST の失敗 | `run_jobs`・`check_annotations` | `unknown` を返す（人の取り消しと同じ扱い） | `cancelled` の `stopped` | 利用者の指示で `--after-cancel` |

### 処理の手順

`decide` は設計文書の表をこの順に当てる。表の中身は設計文書にあり、ここでは当てる順と終わる条件だけを書く。

| 順 | 当てる表・条件 | 当たったときの結果 |
| --- | --- | --- |
| 1 | PR がマージ済みで、`merge_done` が記録を返す | `done` |
| 2 | PR が未マージで、`valid` が偽（`--recheck`・`--redispatch`・`--reopen`・`--after-cancel` でも同じ） | `approval_stale`。起動の要求も記録も書かない |
| 3 | `--reopen` | 条件 (1)〜(3) を見て、通れば再開の記録を書く行動を返し、以後の枠を数え直す。通れば、順 4 以降は新しい再開の区間の意図の記録だけで当てる |
| 4 | 最も新しい有効な意図の記録（`--reopen` の後は、今の再開の区間のもの）から起動した実行が一覧に無い | 「起動の要求の記録」の表（`response_kind` で分ける） |
| 5 | 「`dispatch-merge` の打ち直し」の表 | `running`・`done`・`queued`・`dispatched` |
| 6 | 送る行に当たり、枠の上限か通算の期限（未マージのとき）に当たる | `stopped`、`next` 無し |
| 7 | 送る行に当たり、`--recheck` | 送らずに「期限切れや実行が見つからない後の確かめ直し」の表 |
| 8 | 送る行に当たり、最も新しい有効な意図の記録の実行が取り消され、置き換え先が無く、`--after-cancel` が無い | `cancel_cause` の結果で `cancelled` の `stopped` か、失敗として起動 |

- `--reopen` を順 4 より先に当てる理由: 受理されたか分からない起動の要求（応答を受け取れなかった要求など）も、枠を使い切る経路である（設計文書の「同じ承認での起動し直しの上限」の試験の箇条）。順 4 を先に当てると、その実行が一覧に無い間は、`--reopen` を打っても順 4 の待ちが返り、再開の確かめに届かない。利用者が障害を直して `--reopen` を打っても、期限の切れた実行の待ちに戻ってしまう。そこで、`--reopen` は古い起動の意図を参照する分岐より先に確かめ、通れば再開の前の意図の記録を順 4 の対象から外す
  - 試験では、意図の記録が 2 件あり、どちらにも応答の記録が無く、実行の一覧が空のまま枠を使い切った一覧を作る。その一覧で、承認が有効なまま `--reopen` を打つと、待ちを返さずに再開の記録を書き、起動の要求を 1 回送ることを確かめる
- 順 2 を順 3・順 4 より先に当てる理由: 承認が失効した後に、記録済みの起動の意図が一覧に無いと、順 4 の表は 4xx の行で起動の要求を送り、応答の無い行では待ちを返す。どちらも、利用者に承認の取り直しを知らせる前に workflow を起動するか待ちに戻る。そこで、PR が未マージなら、どのフラグでも承認の有効性を先に判定する。PR がマージ済みなら承認の有効性は見ない（後処理だけが残っている）
- 繰り返しの終わる条件: 待ちは `--deadline`（マージ済みの後処理では実行の作成時刻からの `ci_budget`）か、実行・キュー・一覧の状態の確定で終わる。起動の要求は 1 つの承認につき（`retry` + 1）×（`reopen` + 1）× 2 回を超えない
- 計算量の注意: 実行の一覧は `created>=<正本の投稿時刻>` と `event=workflow_dispatch` で絞り、`per_page=100` で最後まで読む

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| マーカー `ndf:merge-dispatch`・`ndf:merge-dispatch-result`・`ndf:merge-dispatch-reopen`・`ndf:release-merge-done` | 定数 | `core/release_approval.py` | — |
| 実行の名前の正規表現 | 定数 | `domains/release/dispatch_decide.py` | `^ndf merge pr=<番号> approval=<ID> dispatch=[0-9]+$` |
| 成果物の名前 | 定数 | 同上 | `ndf-release-merge-done-<コメントの ID>` |
| 起動の要求の版の見出し | 定数 | `adapters/github.py` | `X-GitHub-Api-Version: 2022-11-28` |
| 稼働状況の宛先 | 定数 | `adapters/github.py` | `https://www.githubstatus.com/api/v2/components.json` |
| 枠・再開・載るまでの秒 | 閾値 | `contracts/limits/release.dispatch-retry.json` | 上の「リリースの形の表と古い文面の表」 |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ承認の 2 つの `dispatch-merge` | 起動の枠 | 取らない。意図の記録の「順番:」と `first_per_key` で 1 件を有効にする | 有効でない側は送らずに `--wait-listed` |
| 同じ承認の 2 つの workflow の実行 | 本番のブランチ・戻す PR | 共通の workflow の承認ごとの `concurrency` と、`release-steps merge` の最初の完了の記録の確かめ | 重なった実行は完了の記録を見て成功で終わる |
| `dispatch-merge` と会話のセッションの入れ替え | PR のコメント | 記録をすべて PR のコメントに置く | 同じ `--approval` で `--recheck` を打てば続く |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `run`・待ちの関数 | `outputs.dispatch`・`run_id`・`run_url`・`stale`・`repo` | 結果 JSON | token |
| `send_once` | 意図の記録・応答の記録 | PR のコメント | 応答の本文全体（状態コードと実行の ID・URL だけ） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `wait_run`・`wait_listed`・`wait_queue` | `adapters/ci.Watch` | `grep -n 'class Watch' adapters/ci.py` | 間隔の方針だけを使う。`Watch` は CI の `Reading` に型が固定されているので、間隔のループを `poll` に取り出して両方から使う |
| `wait_run` | `gh run watch` | 設計文書の「外部の調査」 | 使えない。通算の期限と伸びる間隔を当てられない |
| `decide` | `land._held_release` などの既存の判定 | `grep -rn 'workflow_dispatch' src` | 使えない。起動の枠を扱う判定は無い |
| `merge_done_candidates` | `trail._has_trusted_mark` | `grep -n '_has_trusted_mark' trail.py` | 使えない。HEAD と承認の ID を照らさない |
| `cancel_cause` | 無し | `grep -rn 'annotations' src` | 新しく書く |
| `merge_done`・`dispatch_slots` | `release_approval.first_per_key` | `grep -n 'first_per_key' core/release_approval.py` | `dispatch_slots` は使う。`merge_done` は読んだ値を照らすだけで、共有する部品は無い |
| `after_run`・`after_queue`・`after_listed`・`deadline_of`・`response_kind`・`pick_running`・`cancel_cause_of` | `adapters/ci.State`・`check_of` | `grep -n 'class State\|def check_of' adapters/ci.py` | 使えない。チェックの状態の語彙で、workflow の実行の `status`・`conclusion` と起動の応答を扱わない |
| `run`・`send_once` | `trail.post_status`・`Publisher.comment` | `grep -rn 'Publisher(hub).comment' src` | 投稿は `Publisher.comment` を使う。順序と読み直しを持つ関数は無いので足す |

### 単体テストの観点

`tests/domains/release/test_dispatch.py` を足す。偽の GitHub と偽の時計で動かし、本物の時間を待たない。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `deadline_of` | 再開の記録が無い一覧で、最初の意図の記録から期限を決める | 再開の前の意図の記録が期限を過ぎた一覧で `--reopen` を打つと、再開の後の自分の意図の記録から期限を決める。再開の後に `--deadline` 無しで打ち直すと、再開の後の最初の意図の記録から同じ期限になる | `--reopen` に再開の前の `--deadline` を渡しても使わない |
| `decide` | 設計文書の「`dispatch-merge` の打ち直し」の試験の箇条 | 2 ページ目の実行・`waiting`・`pending`・`updated_at` と `mergedAt` が同じ秒 | 上限・期限・取り消し・`approval_stale` の各行 |
| `send_once` | 起動の要求が 1 回 | 残りの枠が 1 回で 2 つが並ぶ順 | 意図の記録を書けないと送らない |
| `merge_done` | 成果物がそろう記録を数える。`cd.workflow` に `ndf-release.yml` 以外の名前（`release-cd.yml`）を宣言した設定でも数える。公式の応答の形（`path` が `.github/workflows/release-cd.yml@main`）の値を、一覧の応答と実行の詳細の応答の両方から渡しても数える | 期限切れの印 `expired` が真でも数える。`@` の無い `path` でも数える | 指す実行が無い・別の承認・`failure`・成果物が無い・読めない・実行の `path` のファイルの部分が宣言した workflow と違う（`.github/workflows/other.yml@main`）。成果物・`display_title`・結論がそろっても、別の ref の成功した実行（`head_branch` が既定のブランチと違う実行、`path` が `.github/workflows/release-cd.yml@refs/heads/other` の実行）・`event` が `workflow_dispatch` でない実行・`dispatch=` の値が `intents` に無い実行は数えない |
| `after_run`・`after_queue`・`after_listed` | 完了の表の各行 | キューで待つ間の期限切れの後のマージ | 稼働状況が `major_outage` で起動しない |
| `cancel_cause_of` | 3 つの形 | 空の注記 | 合わない注記で `unknown` |

## `ndf ci merge` の照合とキューの待ち（`ci_cli.py`・`ci_queue.py`）

満たす決定: 決定 2、受け入れ条件 5・7・8・9、I1・I2・I5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_parser` | `ci_cli.py` | 変更 | `() -> ArgumentParser` | `merge` に `--approved-config`・`--presentation`・`--approval`・`--requeue`、`queue-check` のサブコマンドを足す |
| `_merge` | 同上 | 変更 | `(args) -> dict` | `read_pair` を 1 回打ち、`_bound_check` → `_approved_by` → `_method_check` → マージかキューへの追加の順に進む |
| `_bound_check` | 同上 | 新設 | `(args, hub: GitHub, pull: Pull, pair: ConfigPair, seen: Sequence[Authored]) -> Optional[dict]` | `--approved-config` と、`--presentation`・`--approval` の照合。止まる前にキューの項目を外すかを決める |
| `_approved_by` | 同上 | 変更 | `(args, hub, pull, target, verdict, seen: Sequence[Authored], fixed_now: Fixed) -> tuple[Optional[str], Optional[dict]]` | 読んだコメントの一覧から `rows_of`・`origin_states`・`merge_judgment` で数える |
| `_Rejudge.__init__` | 同上 | 変更 | `(hub, pull, target, verdict, approved_by, approved_config: Optional[str], bound: Optional[Bound])` | 読み直した oid を `--approved-config` と照らし、承認が要らない判定でも `--approval` を照らす。`bound` があれば、設定の oid が同じでも呼ばれる（下の `_merge` の事後条件） |
| `_method_check` | 同上 | 新設 | `(args, hub: GitHub, pull: Pull, pair: ConfigPair) -> Optional[dict]` | 本番宛ての PR で `merge_method.method_refusal` を呼ぶ。`--approved-config` を受けたら `direct` と規則がある `strict` を止める |
| `_dequeue_queued` | 同上 | 変更 | `(hub: GitHub, pull: Pull, entry_at: Optional[str] = None, basis: Optional[int] = None) -> Optional[str]` | `entry_at` があれば `dequeue_recorded` で確かめた項目にだけ外し、結果を返す |
| `_answer` | 同上 | 変更 | `(args) -> dict` | 書き込みを `write_answer_row` に任せる |
| `enqueue_bound` | `ci_queue.py` | 新設 | `(hub: GitHub, pull: Pull, bound: Bound) -> EnqueueResult` | 追加の記録を書き、読み直して有効なときだけ `queue_only` で追加し、受理された追加時刻で結び付けを書く |
| `await_bound_queue` | 同上 | 新設 | `(hub: GitHub, pull: Pull, bound: Bound, budget: float, clock, sleep) -> dict` | キューを出るまで設定の oid と PR の状態を読み、違えば外して `approval_stale`、外されたら入れ直すかを決める |
| `requeue_check` | 同上 | 新設 | `(hub: GitHub, records: QueueRecords, bound: Bound) -> Optional[dict]` | 再投入の 3 つの条件（照合・稼働状況・回数） |
| `queue_check` | 同上 | 新設 | `(args) -> dict` | `ndf ci queue-check`。グループのブランチ名から PR を特定し、項目の記録で承認を決めて照らす |

- `_merge`
  - 事後条件: `--approval` を受けた実行で `merge.method` が `merge-queue` なら、`queue_checkable` が通らないとキューへ追加せずに `refused`。追加したら `await_bound_queue` で待つ。`--approval` を受けない実行（工程の `ndf ci merge`）は、照合とキューの待ちを足さず、これまでどおりに進む
  - 直前の照合: `--approval` を受けた実行は、必要な CI の待機（`--required`）を終えた後、マージの操作を送る直前に、必ず `_Rejudge` で回答を照らす。設定の oid と HEAD が変わらなくても省かない。CI を待つ間に利用者が却下を記録しても、設定と HEAD は変わらないためである。`_Rejudge` は PR のコメントの一覧を読み直し、`answer_chain` で `--approval` が今も有効な最新の承認かを確かめる。有効でなければ、操作を送らずに `approval_stale` で止まる
    - これまでの `MergeExpect` は、設定の oid が違うときだけ `rejudge` を呼んだ。この設計では `MergeExpect` に `always: bool` を足し、`--approval` を受けた実行では真にする。`verify` は、`always` が真なら oid が同じでも `rejudge` を呼ぶ
    - 操作ごとの順序は次のとおりにする。`direct` と規則がある `strict` は `--approved-config` を受けると送る前に止まるので、`--approval` の経路には残らない

      | マージの操作 | 順序 |
      | --- | --- |
      | キューへの追加（`enqueue_bound`） | CI の待機 → `GitHub.merge(queue_only=True)` の直前の確かめ（`verify` から `_Rejudge`） → 追加の記録 → 追加 |
      | 規則の無い `strict` の早送り（`merge_method.fast_forward`） | CI の待機 → `_merge` が `read_pair` を打ち直し、その応答の設定の本文で `_Rejudge` を呼ぶ → `fast_forward`（`beforeOid` で先端を固定） |

  - 副作用: GraphQL 1 回（`read_pair`）、コメントの一覧 1 回（承認が要らない判定で `--approval` を受けたときも 1 回）、規則の一覧の REST（本番宛てのとき）、`strict` の比較の GET。`--approval` を受けた実行では、直前の照合のためにコメントの一覧をもう 1 回読む。早送りでは、加えて GraphQL を 1 回打ち直す
- `queue_check`
  - 事後条件: 項目の記録が無く、最新の提示が `ndf_ci_merge` を固定していれば失敗。どちらも無ければ通す。照らす経路で確かめられないことは失敗にする
  - 副作用: GraphQL 1 回・コメントの一覧（結び付けを待つ間は待つ長さに応じて）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_merge` | 設定を読めない | GraphQL の失敗 | `read_pair` | 止める | `stopped`（今の GitHub の失敗の扱い） | 打ち直せる |
| `_bound_check` | 設定が変わった | oid が `--approved-config` と違う | `pair.base.oid` | 外すかを決めて止める | `approval_stale` | 資料を作り直す |
| `_bound_check` | 古いコマンド | `--approval` が今の有効な承認でない | `answer_chain` | 外すかを決めて止める | `approval_stale`、`outputs.dequeue`（`superseded` を含む） | 今のコマンドを打つ |
| `_approved_by` | 承認が無い | 写しが無い・数えない | `merge_judgment` | キューから外して止める | 終了コード 10 | `present` を打ち直す |
| `_method_check` | 進め方が GitHub と違う | 規則の一覧と設定の食い違い | `method_refusal` | 送らずに止める | `refused` と直し方 | 設定か規則を直す |
| `enqueue_bound` | 追加の記録を書けない | REST の失敗 | `Publisher.comment` | 追加せずに止める | `stopped` | 打ち直せる |
| `await_bound_queue` | 期限 | キューの検査が終わらない | `poll` | 結び付けた項目なら外して止める | `stopped`（`ci_pending`）と、外せて枠が残れば `--requeue` の `next` | `--requeue` で 1 回だけ入れ直す |
| `queue_check` | 照らせない | 記録・提示・回答が見つからない、oid が違う | 関数の中 | 失敗で終える | workflow のジョブの失敗（終了コード 1） | キューはその項目をマージしない |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ承認の 2 つの `ndf ci merge` | キューへの追加の枠 | 追加の記録の「順番:」と `first_per_key` | 有効でない側は追加せず、現れた項目に結び付けを書いて待つ |
| 古いコマンドの後始末と新しい承認の待ち | キューの項目 | 外す照会に追加時刻を載せて確かめる。意図と結果の記録 | 新しい承認の待ちが結果の記録を見て 1 回だけ入れ直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_bound_check` | `_held_mismatch` | `grep -n '_held_mismatch' ci_cli.py` | 使う（HEAD とマージ先の照合はこれまでのまま先に打つ） |
| `_method_check` | `land.ruleset_mismatch` | 同上 | 使えない（`domains` にある）。規則を `core/merge_method.py` へ移して両方から呼ぶ |
| `await_bound_queue` | `Lander._await_queue`・`_queued_refusal` | `grep -n '_await_queue\|_queued_refusal' land.py` | 使えない。設定の oid を照らさず、`domains` にある。間隔は `poll` を使う |
| `queue_check` | `merge_queue.py` | `grep -n '^def ' adapters/merge_queue.py` | 使えない。項目と承認の結び付けを扱わない |
| `enqueue_bound`・`requeue_check` | `GitHub._enqueue`・`GitHub.actions_status` | `grep -n 'def _enqueue' adapters/github.py` | 使う（追加は `_enqueue`、稼働状況は `dispatch-merge` と同じ関数）。記録と枠の確定は `first_per_key` を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_merge`（`test_ci_cli_target.py`・`test_ci_cli_rejudge.py`） | 写しを数えて `--method` の方式でマージする | 手動の届け先だけでも `--approval` を照らす。`_Rejudge` の時点の設定の変化で止まる | 設計文書の「テスト設計」の I1・承認が要らない判定への変化・古いコマンドの行。設定と HEAD を変えずに CI の待機中に却下を記録すると、キューへの追加も早送りも送らずに `approval_stale` で止まる |
| `enqueue_bound`・`await_bound_queue` | 追加 → マージで `OK` | 枠が 1 回で 2 つが並ぶ順で追加が 1 回 | 期限・設定の変化・結び付けの失敗 |
| `queue_check` | 結び付いた承認で照らして通す | 結び付けを待つ間に現れる | 承認 A の項目に B の回答だけ・提示を消す・oid の違い |

## マージの進め方の確かめと早送り（`core/merge_method.py`）

満たす決定: 決定 2、受け入れ条件 5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `method_refusal` | `core/merge_method.py` | 新設 | `(method: str, commit: str, facts: MethodFacts, contains_tip: Optional[bool]) -> Optional[str]` | 設計文書の `merge.method` の表で、送らずに止まる理由を返す |
| `queue_checkable` | 同上 | 新設 | `(rules: Sequence[dict], actions_app_id: int, workflow_text: Optional[str]) -> list[str]` | 照らせる構成の 3 つの条件のうち満たさないものを返す |
| `fast_forward` | 同上 | 新設 | `(hub: GitHub, branch: str, tip: str, head: str, commit: str, number: int) -> MergeOutcome` | これまでの `Lander._fast_forward` の本体を移す。提示が固定した本番のブランチを、照合した先端 `tip` から進んでいないときだけ進める。参照の更新は、REST の `PATCH git/refs`（`force: false`）をやめ、GraphQL の `updateRefs`（[参照の更新](https://docs.github.com/en/graphql/reference/mutations#updaterefs) ）に `beforeOid: tip` を付けて送る |
| `ruleset_mismatch` | `domains/release/land.py` | 変更 | `(strategy: Strategy, facts: RuleFacts) -> list[dict]` | 進め方の判定を `method_refusal` へ任せ、承認の数の照合だけを持つ |
| `Lander._fast_forward` | 同上 | 変更 | 今のまま | `merge_method.fast_forward` を呼ぶ |

- `fast_forward`
  - 事後条件: 本番のブランチの先端が `tip` と 1 字も違わないときだけ更新する。この一致は GitHub が `beforeOid` で確かめ、CLI の読み取りと比較に頼らない。`force: false` だけでは、先端が `tip` から進んでも、進んだ先が更新先のコミットの祖先なら早送りとして受け付けられるためである（たとえば、別の経路で PR の HEAD の途中のコミットが本番へ入った場合）
  - 副作用: GraphQL 1 回（`updateRefs`）。これまでの REST の `PATCH` 1 回を置き換えるので、回数は増えない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `fast_forward` | 先端が進んだ | 照合の後に本番へ別の変更が入った（進んだ先が PR の HEAD の祖先の場合を含む） | `updateRefs` の `beforeOid` の不一致による拒否 | 呼び出し元へ返す（`MergeOutcome` の拒否） | `refused` | PR を追いつかせて打ち直す |
| `queue_checkable` | 規則のファイルを読めない | REST の失敗 | 呼び出し元の読み取り | 満たさない条件として返す | `refused` と直し方 | 規則を直して打ち直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `method_refusal` | `land.ruleset_mismatch` | `sed -n 154,190p land.py` | 使う（本体を移す） |
| `fast_forward` | `Lander._fast_forward` | `sed -n 600,631p land.py` | 使う（本体を移し、参照の更新だけを `updateRefs` の `beforeOid` へ替える。先端を含む HEAD を進める振る舞いは `test_strict_without_ruleset_fast_forwards_only_a_head_that_contains_the_tip` が固定する） |
| `queue_checkable` | `github_rules.rule_facts_of` | `grep -n 'def ' adapters/github_rules.py` | 使えない。グループの方式・発行元・workflow の規則を読まない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `method_refusal`（`test_github_rules.py`） | 4 つの方式で通る組み合わせ | 最新化を従来の保護だけで求める `strict` | キューが無い `merge-queue`・キューがある `direct`・先端を含まない `strict` |
| `queue_checkable` | 3 条件がそろう。`merge_group` だけにした版では、`merge_group` だけを起動の条件に持つ固定した定義を、条件 2 の無い規則の一覧で通す | GitHub Enterprise Server の Actions の ID | `HEADGREEN`・発行元が無い・`sha` の無い `workflows` の規則。`merge_group` だけにした版では、`pull_request` も持つ固定した定義を条件 3 で拒む |
| `fast_forward` | 先端を含む HEAD を進め、送った `updateRefs` が `beforeOid` に照合した先端を持つ | 偽の PR のマージ先を付け替えても本番だけが進む | 先端が進むと拒まれる。先端が PR の HEAD の祖先へ進んだ場合（`force: false` だけなら早送りとして通る場合）も拒まれる |

## CD の判定とマージ（`land.py`）

満たす決定: 決定 2、I2・I5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `approval_state` | `domains/release/land.py` | 変更 | `(hub: GitHub, number: int, approval: Optional[int] = None) -> Gauged` | マージ先の設定を読み、`Strategy` を作り直し、`judge` に今の 4 行を渡す。`--approval` を受けたら、数えた正本がその ID のときだけ承認とする |
| `Gauged` | 同上 | 新設 | `NamedTuple(read: trail.Read, strategy: Strategy, pair: ConfigPair)` | 判定の結果と、判定に使った設定 |
| `Lander.__init__` | 同上 | 変更 | `(hub, budget, gauged: Gauged, approval: Optional[int] = None, output: Optional[Path] = None)` | 判定で読んだ設定から本番のブランチ・承認の方式・マージの方式を決める |
| `Lander.land` | 同上 | 変更 | `(number: int) -> Landed` | `--approval` があれば最初に後処理の完了の記録を見て、あれば成功で終える |
| `Lander._merge` | 同上 | 変更 | `(pull, deadline, method, bypass=False, jump=False, queue_only=False) -> Landed` | `queue_only` なら通常のマージを送らずキューへの追加だけを送る |
| `Lander._sync` | 同上 | 変更 | `(pull, deadline, landed=None) -> Landed` | 戻す PR の経路と方式を、ベースブランチの規則の一覧から決めて `_merge` へ渡す |
| `Lander._record_release` | 同上 | 新設 | `(pull: Pull, landed: Landed) -> bool` | 本番の PR のマージを確かめた時点で、戻す PR より先に、リリースの記録（これまで共通の workflow が別のコマンド `release-steps record` で書いたもの）を書く。書けたか、要らなければ真 |
| `Lander._finish` | 同上 | 新設 | `(pull: Pull, done: Landed, recorded: bool) -> Landed` | 戻す PR のマージとリリースの記録の両方を終えたときだけ完了の記録を投稿し、`GITHUB_OUTPUT` に `done_comment` を書く |
| `cmd_merge` | `domains/release/cli.py` | 変更 | `(args) -> dict` | `--approval` を整数で受け、`merge_on: dispatch` で受けなければ `invalid` |

- `approval_state`
  - 副作用: GraphQL 1 回（`read_pair`）。古い形の記録があるときだけタイムラインの GraphQL 1 回
- `Lander._record_release`
  - 事前条件: `--approval` を受けた実行で、本番の PR のマージを確かめた（`Landed` がマージ済みで `production_sha` がある）
  - 手順: 設定がリリースの記録を求める（これまでの `outputs.records` が真）なら、`cmd_record` と同じ記録の関数（`record.write`。版を持たない設定では `_unversioned_result` と同じ書き込み）を同じプロセスの中で呼ぶ。呼ぶのは本番のマージを確かめた直後で、戻す PR のマージ（`_sync`）より前である。マージ済みからの再開（`Lander._resume_merged`）でも、戻す PR より先に呼ぶ
  - 理由: リリースの記録は、本番へ反映したことの記録で、戻す PR の成否とは関わらない。これまでの共通の workflow も、本番へ反映済みで `production_sha` と `records` があれば、戻す PR で失敗していても記録を書いた。戻す PR の後に置くと、戻す PR が失敗し続けて再開の上限に当たった場合に、本番は出ているのにリリースの記録が欠ける
  - 事後条件: 記録の関数が失敗しても、戻す PR のマージへ進む（`False` を返す）。戻す PR と記録は独立に進め、どちらか片方の失敗で他方を省かない
- `Lander._finish`
  - 事前条件: `--approval` を受けた実行である
  - 手順: (1) 戻す PR のマージを終えたかを見る。(2) `_record_release` が真を返したかを見る。(3) (1) と (2) がどちらも成り立つときだけ、後処理の完了の記録を投稿する。戻す PR の成功は、完了の記録の条件であって、リリースの記録の条件ではない。結果に記録の済んだことを示す出力（`recorded` など）は足さない。下の事後条件のとおり、workflow は出力ではなく `approval` の入力の有無で記録の担当を決めるので、読み手が無いためである
  - 事後条件: 戻す PR かリリースの記録のどれかが残っていれば、完了の記録を書かない。完了の記録があるのに、リリースの記録が欠けている状態を作らない。`approval` を受けた実行では、リリースの記録を書くのは `release-steps merge` だけである。共通の workflow は、`approval` の入力が空でなければ、マージのコマンドの成否や `production_sha`・`records` の出力によらず `release-steps record` を打たない。これまでの workflow は、マージのコマンドが失敗しても `production_sha` と `records` があれば `record` を打つ。成功の出力で分けると、記録を書いた後に完了の記録の投稿だけが失敗した実行で、同じ実行の中で記録のための CLI が余分に 1 回起動し、書いた記録を GitHub から読み直すためである。記録が欠けた実行は、マージ済みからの再開（`Lander._resume_merged`）が補う。`approval` を受けない実行は、これまでどおり共通の workflow が `release-steps record` を打つ
  - 再開: 記録の関数は、既にある記録を重ねずに書く（`record.write` の `WRITTEN` と既存の区別）。そのため、記録の途中で失敗した実行の後に、マージ済みからの再開（`Lander._resume_merged`）で `_record_release` と `_finish` をもう一度通ると、欠けた記録だけを補い、戻す PR も済んでいれば完了の記録を書く
  - 副作用: リリースの記録の書き込み（これまで別のコマンドで打った分を移すので、CLI の起動は 1 回減る）、完了の記録の投稿 1 回、`GITHUB_OUTPUT` への 1 行

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `approval_state` | 固定した値が違う | 承認の後に設定・マージ先・主体が変わった | `judge` | 承認待ちを返す | `release-steps merge` の承認待ちと `outputs.stale` | 資料を作り直す |
| `Lander.land` | 完了の記録を読めない | REST の失敗 | `run_artifacts`・`workflow_run` | 記録が無いものとして判定へ進む | 無し | マージ済みからの再開で重ならない |
| `cmd_merge` | 承認の ID が整数でない・無い | 手で起動した | argparse・設定の値 | 止める | `invalid` | `dispatch-merge` で起動する |
| `Lander._record_release` | リリースの記録を書けない | REST の失敗・記録の前提の不足 | 記録の関数 | 戻す PR のマージへは進む。完了の記録を書かず、成果物も上げずに失敗で終える（本番は出ている） | `stopped` と理由 | `dispatch-merge` がマージ済みからの再開で起動し直し、欠けた記録を補ってから完了の記録を書く |
| `Lander._finish` | 完了の記録を書けない | REST の失敗 | `Publisher.comment` | 成果物を上げずに失敗で終える（本番は出ている） | `stopped` と理由 | `dispatch-merge` がマージ済みからの再開で起動し直し、記録を書き直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Lander._finish`・`Gauged` | `Lander._record`・`trail.write_human_record` | `grep -n 'def _record\|def write_human_record' domains/release/*.py` | 使えない。迂回と人のマージの記録で、承認の ID と実行の ID を書かない。投稿は `Publisher.comment` を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `approval_state`（`test_release_approval.py`） | 4 行が同じ承認で承認 | 3 行を持つ MVV 判定 | マージ先を本番以外へ変えると承認待ち |
| `Lander.land`（`test_release_approval.py`） | 完了の記録がある承認で判定へ進まない | キューへの追加だけで終わった先の実行では判定へ進む | `--approval` が別の承認なら承認待ち |
| `Lander._sync` | 本番だけにキューがあると戻す PR は通常のマージ | ベースにもキューがあればキューへの追加と、その方式（`squash`） | — |
| `Lander._record_release`・`Lander._finish` | リリースの記録を戻す PR より先に書き、両方を終えた後に完了の記録を 1 件書く | 記録が既にある再開で、記録を重ねずに完了の記録を書く | リリースの記録の書き込みが失敗すると、完了の記録も `done_comment` も書かない。戻す PR のマージが失敗し続ける偽の GitHub で、初回と再開（`_resume_merged`）を再開の上限まで繰り返しても、リリースの記録は初回に 1 件だけ書かれて残り、完了の記録は書かれない |

## GitHub の読み書き（`adapters/github.py`・`github_merge.py`・`github_rules.py`・`ci.py`）

満たす決定: 決定 2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Dequeued` | `adapters/github_merge.py` | 新設 | `NamedTuple(result: str, merge_sha: Optional[str], entry_at: Optional[str])` | `removed`・`not_queued`・`failed`・`merged`・`entry_changed` と添える値 |
| `IN_MERGE_QUEUE_QUERY`・`ENQUEUE_MUTATION`・`DEQUEUE_MUTATION` | 同上 | 変更 | 定数 | `merged`・`mergeCommit { oid }`・`mergeQueueEntry { enqueuedAt }` を載せる |
| `MergeExpect`・`verify` | 同上 | 変更 | `MergeExpect` に `always: bool = False` を足す。`verify` の引数は今のまま | `always` が真なら、設定の oid が同じでも `rejudge` を呼ぶ |
| `GitHub.dequeue` | `adapters/github.py` | 変更 | `(number: int, entry_at: Optional[str] = None) -> Dequeued` | 照会の結果で分け、`entry_at` が違えば外さない。外す変更の失敗では照会を 1 回だけ打ち直す |
| `GitHub.merge` | 同上 | 変更 | `(number, expect_head=None, method=None, require_method=False, jump=False, expect=None, queue_only=False) -> MergeOutcome` | `queue_only` なら REST のマージを送らない |
| `GitHub._enqueue` | 同上 | 変更 | 今の引数のまま、`-> Optional[str]` | 受理された追加の応答の追加時刻を返す |
| `GitHub.method_rules` | 同上 | 新設 | `(branch: str) -> Optional[MethodFacts]` | 規則の一覧だけを読む（ruleset の ID ごとの GET・ブランチの GET を打たない） |
| `GitHub.compare_contains` | 同上 | 新設 | `(base: str, head: str) -> Optional[bool]` | 比較の GET 1 回で、`head` が `base` の先端を含むか |
| `GitHub.dispatch_workflow` | 同上 | 新設 | `(workflow: str, ref: str, inputs: Mapping[str, str]) -> DispatchResponse` | 起動の要求を版の見出しと `return_run_details` で送り、状態コード・実行の ID・URL を返す。応答を受け取れなければ状態コードを `None` |
| `GitHub.workflow_runs` | 同上 | 新設 | `(workflow: str, created_after: str) -> list[dict]` | 絞り込んだ一覧を最後のページまで読む |
| `GitHub.workflow_run`・`run_artifacts`・`run_jobs`・`check_annotations` | 同上 | 新設 | `(run_id: int) -> Optional[dict]`・`(run_id: int, name: str) -> Optional[list[dict]]`・`(run_id: int) -> Optional[list[dict]]`・`(check_run_id: int) -> Optional[list[str]]` | 読めなければ `None` |
| `GitHub.actions_status` | 同上 | 新設 | `() -> Optional[str]` | github.com の宛先だけ稼働状況の `Actions` の `status` を読む。Enterprise Server と失敗は `None` |
| `MethodFacts`・`method_facts_of` | `adapters/github_rules.py` | 新設 | `NamedTuple(queue: bool, queue_method: Optional[str], up_to_date: bool, present: bool)`・`(rules: Sequence[dict], classic_strict: bool) -> MethodFacts` | 規則の一覧と従来の保護の最新化を論理和で合成する（`merge_facts` と同じ規則） |
| `poll` | `adapters/ci.py` | 新設 | `(read: Callable[[], T], settled: Callable[[T], bool], until: float, clock, sleep, changed: Callable[[T, T], bool] = operator.ne) -> tuple[T, bool]` | 方針 `test-triage.check-wait` の間隔で、`settled` か `until` まで読み直す |
| `Watch` | 同上 | 変更 | 今のまま | 間隔の計算を `poll` へ任せる（振る舞いは変えない） |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `GitHub.dequeue` | 照会の失敗・値が欠ける | GraphQL の失敗 | 関数の中 | `failed` を返す（`not_queued` にしない） | 呼び出し元の `outputs.dequeue: failed` | 打ち直せる |
| `GitHub.dispatch_workflow` | 通信の失敗・時間切れ | ネットワーク | `rest` | 状態コード `None` で返す（送出しない） | 呼び出し元が `uncertain` と扱う | 打ち直しでも送らずに待つ |
| `GitHub.actions_status` | 読めない | 外部の失敗 | 関数の中 | `None` を返す | 呼び出し元が障害の情報なしと扱う | — |
| `poll` | 期限 | `until` に当たった | 関数の中 | 最後の値と偽を返す | 呼び出し元の `ci_pending` | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `method_rules` | `rule_facts`・`branch_rules` | `grep -n 'def rule_facts\|def branch_rules' adapters/github.py` | `branch_rules` を使う。`rule_facts` は迂回の可否のための読み取りを含むので使わない |
| `dispatch_workflow`・`workflow_runs` | `gh workflow run`・`gh run list` | 設計文書の「外部の調査」 | 同じ REST を `GitHub.rest` で送る。子のプロセスは起動しない |
| `poll` | `Watch` の間隔のループ | `sed -n 552,640p adapters/ci.py` | 取り出して使う。同じ役割の 2 つ目のループを書かない |
| `method_facts_of` | `merge_facts` | `grep -n 'def merge_facts' adapters/github_rules.py` | 同じ合成の規則を使う |
| `Dequeued` | `MergeOutcome` | `grep -n 'class MergeOutcome' adapters/github_merge.py` | 使えない。マージの結果の型で、キューから外した結果の 5 つの値を持たない |
| `compare_contains`・`workflow_run`・`run_artifacts`・`run_jobs`・`check_annotations`・`actions_status` | `GitHub.rest` | `grep -n 'def rest' adapters/github.py` | 使う（どれも `rest` の上の薄い読み取りにする） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `GitHub.dequeue`（`test_github_merge.py`） | キューにある PR で `removed` | 追加時刻が違えば `entry_changed` | 応答から `merged` が欠けると `failed` |
| `GitHub.merge`（`test_github_merge.py`） | `queue_only` で REST のマージの要求が 0 回 | — | — |
| `GitHub.dispatch_workflow`（`test_github_actions.py`） | 本文と宛先と版の見出し | `204` で実行の ID が無い | 通信の失敗で状態コード `None` |
| `poll`（`tests/adapters/`） | 結果が変わらない間は間隔が伸びる | 期限の時刻に最後の 1 回を読む | — |

## 設計 PR の回答の控え（`progress/run.py`・`progress/command.py`・`progress/gate/answering.py`）

満たす決定: 決定 4、受け入れ条件 6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `carry_path` | `progress/run.py`（実体は新設の `progress/carry.py` の `path`。控えの読み取りと形の検査も持つ。経路が `human` でない・時刻が ISO 8601 の日時でない・PR や記録の 1 行に載る値に改行がある控えは誤りにする） | 新設 | `(root: Path, machine_id: str) -> Path` | ステートマシンの保存先（`Store.root`）の下の `carry/<工程の実行の ID の SHA-256 の頭>.json` を返す。`_failed_report` は保存先を持たないので、控えの場所と質問の文・資料は `gate/entry.py` の `stale_hint` が足す（実装で、`.ndf/tmp` の下でなく既存の保存先の下へ置くと決めた） |
| `stale_routes` | 同上 | 変更 | `(machine_id: str, stage: str) -> tuple[dict, dict]` | `approval_stale` の `retry` には、控えのファイルの有無によらず `--carry` を付ける。控えがあるときの案内（問い直さずに打つ）は `stale_hint` が結果の summary に書く |
| `stale_hint` | `progress/gate/entry.py` | 新設 | `(st, v, m, out, cwd, observe) -> dict` | `approval_stale` で止まった結果に `outputs.carry_path`・`carry_question`・`carry_material_path`・`carry_material_sha256` を足す。控えへ写す対象の 6 つの値は、控えと同じキー名で `metrics.carry` に置く。取り込み済みの控えのファイルが残っていれば消す。MVV 判定がゲートを省いた工程と、残っている判定が今の PR・HEAD・マージ先と違う工程（`asking.judged_elsewhere`）では、控えの場所も質問と資料も足さない。承認資料は `- 質問の id:` の行を持たず、流し直したゲートの資料と同じ SHA-256 になる |
| `live_carry`・`drop_carry`・`take_carry` | `progress/gate/answering.py` | 新設 | `live_carry(v, stage)`・`drop_carry(st, machine_id, q, why)`・`take_carry(st, machine_id, q, observe, post, viewer, env)` | 引き継げる控え（最後の `retry` が持ち、その後に回答（控えを使ったかによらない）も使わない記録も無いもの）を返す・使わない記録（`step_recorded` の status `carry_dropped`）を書く・6 つの値を照らして `answer` を書く。残っている MVV 判定が今の対象と違えば、`take_carry` は控えを捨て、同じ書き込みで MVV 判定と読み手役のステップを未了に戻す。`present` が質問と資料を組んだ後に呼び、記録するか判定を打ち直すなら `Carried` を上げて `_progress` が続きを流す |
| `_started`（`progress/folding.py`） | 同上 | 変更 | — | `approval_stale` で失敗した行を始め直すとき、承認ゲートと読み手役のステップを未了に戻す。直前の `retry` が会話の回答を取り込んでいなければ、MVV 判定のステップも未了に戻して今の対象で判定し直す。直前の `retry` の時点で控えのファイルがあれば（取り込んだ、または読み込めず `carry_unread` を記録した）、工程の承認ゲートを待ちの記録を持つステップと同じに扱い、MVV 判定で省かない。このゲートの MVV 判定のステップには `--ask-human` を足し（`folding.judging_run`）、マージの承認の証跡を書かせない |
| `_retry_carry` | `progress/command.py` | 新設 | `(conn, machine_id: str, stage: str, path: Path) -> Optional[str]` | 控えを読み、流し直しの記録と同じトランザクションで工程の状態に残し、確定の後にファイルを消す。SHA-256 を返す。ファイルが無ければ取り込まずに `None` を返し、`retry` は控え無しで流し直す（失敗にしない） |
| `carried_answer` | `progress/gate/answering.py` | 新設 | `(v: run.View, q: Question, viewer: Optional[Viewer], env) -> Optional[Carry]`（質問 `q` が見る対象 `seen` を持つ） | 6 つの値と回答者の login・回答の経路・原文・受け取った時刻がそろう控えを返す。回答者の login が無い控えは返さない（引き継がずに質問と資料を出し直す）。回答者は控えの login（会話のセッションの申告）と公開用の識別子から取る。取り込んだ主体の公開用の識別子は環境変数 `NDF_PUBLIC_ACTOR` から取り、無ければ `非公開` にする。取り込んだ主体のローカルの記録は `viewer`（ゲートが既に打つ照会の応答の token の利用者）の login と数値の ID から決め、読めなければ「未確認」にする。2 つは別の項目に置く |
| `answer` | 同上 | 変更 | `(st, machine_id, a: Answer, observe, post) -> dict` | 控えから引き継いだ回答の記録と控えの消去を同じトランザクションで書く |
| `_post_trail`・`github_post` | 同上 | 変更 | 今のまま | PR の証跡のコメントに、回答者（`<控えの公開用の識別子か 非公開>（会話のセッションの申告）`）と、取り込んだ主体（`<NDF_PUBLIC_ACTOR の値か 非公開>`）を別の行で書く。login と数値の ID は書かない（ローカルの回答の記録にだけ置く。Value 17）。回答の経路（`human`）・受け取った時刻・控えの SHA-256 も書く（回答の原文は書かない） |

- `_retry_carry`
  - 事後条件: DB の書き込みが失敗すればファイルを消さない。消すのに失敗しても `retry` は失敗にしない
  - 副作用: 工程の状態の DB の書き込み 1 回と、ファイルの削除
- `carried_answer`
  - 事後条件: 6 つの値の 1 つでも違う控えは、照らした時点で工程の状態から消す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_retry_carry` | 控えが壊れている | JSON の誤り・値の欠け | 関数の中 | 取り込まずに `retry` だけを進める | `retry` の結果の理由に書く | 質問を出し直す |
| `_retry_carry` | DB の書き込みの失敗 | 状態の DB の失敗 | トランザクション | 止める（ファイルを残す） | 今の `retry` の失敗 | 同じ `retry --carry` を打ち直す |
| `answer` | 回答の記録の失敗 | DB の失敗 | トランザクション | 止める（控えを残す） | ゲートの失敗 | `ndf progress next` で再開する |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `carry_path` | 保存先の表の `ndf-tmp` | `grep -n 'ndf-tmp' contracts/domains/locations.json` | 使う。新しい保存先の行を足さない |
| `_retry_carry` | `answering._carry` | `grep -n 'def _carry' progress/gate/answering.py` | 使えない。課題を次の計画へ引き継ぐ処理で、回答の控えを扱わない。流し直しの記録は今の `retry` の書き込みを使う |
| `carried_answer` | `answering._check_presented` | `sed -n 177,200p progress/gate/answering.py` | 使う（HEAD と資料の照合はこれを呼び、リポジトリ・PR 番号・マージ先・質問の文の照合を足す） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_retry_carry`（`test_command.py`） | 取り込むとファイルが消える | 消せないときに次の結果で消える | DB の書き込みの失敗でファイルが残る |
| `carried_answer`・`answer`（`test_gate_answering.py`） | 6 つの値がそろえば回答を待たずに進み、記録に回答者（控えの値）・取り込んだ主体（偽の `viewer` の login と ID）・回答の経路・原文・時刻・SHA-256・参照が載る | 証跡のコメントに原文と、控えの login・`viewer` の login と ID が載らず、公開用の識別子（無ければ `非公開`）だけが載る。控えの回答者 A と別のアカウント B の `viewer` で再開すると、記録の回答者が A、取り込んだ主体が B と別の項目に載る。`viewer` が読めないと取り込んだ主体が「未確認」と載る | マージ先か資料の本文が違うと引き継がない。回答者の login・回答の経路・原文・時刻のどれかが無いと引き継がない |
| `stale_routes`・`_retry_carry`（`test_run.py`・`test_command.py`） | 控えがあれば `--carry` と問い直さない理由を持つ | 控えが無くても `--carry` を持つ。同じセッションで、控えの無い時点の結果を受けてから控えを書き、その結果の `routes.retry` を打つと控えが取り込まれる | 控えが無いまま `retry --carry` を打つと、失敗せずに控え無しで流し直す |

## workflow の定義（`ndf-release.yml`・`ndf-release-reusable.yml`・`ndf-release-queue-check.yml`）

満たす決定: 決定 2

この設計では、workflow を次のとおりにする。workflow には判定の条件を書かず、NDF の CLI を打つだけにする。

| workflow | 足すもの・変えるもの |
| --- | --- |
| `skills/release/assets/workflows/ndf-release.yml` | `workflow_dispatch` の `inputs` に `approval`・`dispatch`（どちらも文字列・省略可）。呼び出すジョブ（`jobs.release`）の `with:` に `approval: ${{ inputs.approval || '' }}` を足し、受け付けた承認の ID を共通の workflow へ渡す（`dispatch` は `run-name` にだけ使い、渡さない）。`run-name` を `ndf merge pr=<番号> approval=<ID> dispatch=<ID>`（`step` が `merge` のときだけ）。呼び出すジョブの `permissions` に `actions: read`。`uses:` の参照を新しい NDF のタグへ上げる。`concurrency` は足さない |
| `/.github/workflows/ndf-release-reusable.yml` | `workflow_call` の `inputs` に `approval`。最上位の `concurrency` の `group` を、`merge` で `approval` があれば `ndf-merge-<リポジトリ>-<PR>-<approval>`、無ければ `ndf-merge-<リポジトリ>-<PR>` にする（`cancel-in-progress: false`）。`merge` のジョブに `actions: read` と `env: APPROVAL: ${{ inputs.approval }}`。`APPROVAL` が空でないときだけ、`^[0-9]+$` の確かめを行い、`release-steps merge` に `--approval "$APPROVAL"` を足す。空のときは確かめを行わず、`--approval` も渡さない。空のときの扱い（`merge_on` ごとに進むか `invalid` で止まるか）は CLI が決める。テンプレートを先に更新し、`merge_on: dispatch` をまだ書いていない利用先で、承認のコメントでの起動と従来の手動の起動を止めないためである。`APPROVAL` が空でなければ、後の `release-steps record` の手順を、マージの手順の成否と出力によらず飛ばす（手順の `if` は `inputs.approval == ''` を条件に含める。「CD の判定とマージ」の `Lander._finish`）。出力 `done_comment` があるときだけ成果物を上げる手順 |
| `skills/release/assets/workflows/ndf-release-queue-check.yml` | `on: pull_request` と `merge_group`。ジョブ名 `ndf-release-config`。`merge_group` のときだけ NDF を導入して `ndf ci queue-check --repo … --group-head … --group-base … --head-ref …` を打つ。`pull_request` では成功で終える。実装の前に、設計文書の「未確認のまま残ること」の「必須のチェックを別に求める必要」を確かめる。`merge_group` だけで起動する定義で、失敗の項目がマージされず、通常の PR がキューに入ってマージされることを両方確かめたときだけ、設計文書のその行の (a)〜(d) を同じ PR でそろえて変える。`pull_request` の起動と、`queue_checkable` の条件 2（必須のチェックと発行元の固定）を外し、条件 3 が固定した定義に求める起動の条件を `merge_group` だけにし、下の「キューの検査」の試験の行も `on` が `merge_group` だけの形に直す。条件 3 だけを残すと、配ったテンプレートを固定した利用先で `ndf ci merge` が `refused` を返す |

### 単体テストの観点

workflow は動かさず、定義を YAML として読む試験 `tests/skills/test_release_workflows.py`（新設）で確かめる。

| 対象 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 共通の workflow | `inputs.approval` が `run:` に式で現れず `env:` から渡る。数字の確かめの手順が `release-steps merge` の前にある | 別の PR・別の承認の `group` が別になる。`APPROVAL` が空のときは数字の確かめを飛ばし、`--approval` を付けずに `release-steps merge` を打つ。`release-steps record` の手順の `if` が `inputs.approval == ''` を含み、マージの手順の結果（`failure()`・`always()`）だけでは打たれない | — |
| テンプレートから共通の workflow まで | `workflow_dispatch` の `inputs.approval` が、呼び出すジョブの `with.approval` を通って、共通の workflow の `inputs.approval` と `release-steps merge --approval` の `env` まで同じ名前でつながる（定義を読んでたどる） | `approval` を省いた起動で `with.approval` が空の文字列になる | — |
| テンプレート | 呼び出すジョブの `permissions` が共通の workflow の `merge` のジョブが求める権限をすべて含む。`concurrency` が無い | — | — |
| キューの検査 | `on` に 2 つの起動があり、どちらもジョブ名が `ndf-release-config` | — | — |

## 結果と設定の契約（`result.schema.json`・`project.schema.json`・`.ndf/project.json`）

満たす決定: 決定 2、受け入れ条件 5

### 内部のデータと定数

この設計では、結果 JSON の `outputs` と設定に次の項目を足す。値の列挙は設計文書の「`present` と `answer` の結果」と各節の表にあり、スキーマはそれを写す。

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `outputs.merger` | 型（列挙の文字列） | `contracts/schemas/result.schema.json` | `review`・`human`・`workflow`・`workflow_dispatch`・`ndf_ci_merge` |
| `outputs.repo` | 型（文字列） | 同上 | — |
| `outputs.merge_approval` | 型（列挙） | 同上 | `written`・`already`・`not_required`・`failed` |
| `outputs.dequeue` | 型（列挙） | 同上 | `removed`・`not_queued`・`failed`・`merged`・`superseded`・`entry_changed` |
| `outputs.dispatch` | 型（列挙） | 同上 | `dispatched`・`running`・`done`・`queued`・`cancelled` |
| `outputs.run_id`・`outputs.run_url` | 型（整数・文字列） | 同上 | — |
| `outputs.stale` | 型（列挙） | 同上 | `user`・`mvv` |
| `outputs.carry_path` | 型（文字列） | 同上 | — |
| `release.cd.merge_on` | 設定値（既定なし） | `contracts/schemas/ndf-settings/project.schema.json` | 書かなければ従来のテンプレートとみなす |
| ai-plugins の `merge_on` | 設定値 | `/.ndf/project.json` | `approval_comment` |

## 手順書

満たす決定: 決定 4、決定 5、受け入れ条件 5・6・10

この設計では、手順書を次のとおりに直す。関数は無い。`.md` の文言を固定する試験は書かず、実装の PR のレビューで読んで確かめる。

| ファイル | 直すこと |
| --- | --- |
| `skills/release/SKILL.md` | 「リリースの場合」「リリースの形」のタグ・GitHub Release の記述を `tag`・`github_release` の値で分け、マージする主体を `outputs.merger` で分ける |
| `skills/release/references/release-steps.md` | 設計文書の「承認からマージまでの手順」の手順 1〜4 と、手順 4 の表 |
| `skills/release/references/release-workflow.md` | 手順 4 に `merge_on` の 2 つの値と移行の 2 つの手順（テンプレートの置き換えの後に `merge_on: dispatch`）。キューの検査のテンプレートの置き方とルールセットの固定 |
| `skills/development-workflow/references/approval-request.md`・`production-merge.md` | 設定の値による場合分けと、設計 PR を会話で承認したときの控えのファイルの書き方（一時ファイルに書いてから名前を変える）と `retry --carry` |

`release-steps answer` を `present` の `routes` を使わずに組む呼び出し元（オーガナイザーがまとめて出すリリースと `waiting.md` の手順）を、実装の最初に `grep -rn 'release-steps answer' plugins/ndf` で探す。見つかった呼び出し元は `routes` から組むように直す。見つかったファイルは設計文書の「設計の結果」に足してから直す。
