# レビューの単位のファイル: 実装計画を設計 PR に載せ、単位の大きさと順序を機械で確かめ、承認した分け方を並列に流す

`standard`・`legacy-refactor` の設計のフェーズでは、詳細設計の直後に実装計画と単位のファイル（実装計画と組の JSON）を書き、
設計書・詳細設計書と同じ設計 PR に載せる。設計承認ゲートは工程「ドキュメントレビュー」の終わりに 1 回だけあり、承認する人は
単位の分け方・実行順・並列と直列の表を見て承認する。`ndf plan units check` が単位の実行順を依存から導き、見込みの行数が目安の
400 行を超える単位に警告し、上限の 1,000 行を超える単位や組み方の誤りで止めて、分け方の案を返す。工程「実装」は、承認した
分け方と同じかを確かめてから、先に要る単位をすべてマージした単位を並列に流す。

決定の結論・理由・受け入れた代償は [ndf-review-units-file-and-design-gate-decisions.md](ndf-review-units-file-and-design-gate-decisions.md)
にある。本文の「決定 N」はその文書の決定を指し、コードのコメントの「#3702 の決定 N」と同じ番号である。単位 1 つ分の
作業場所・`impl`・マージ・打ち直し・スプリントの PR は [ndf-implement-stage-review-units.md](ndf-implement-stage-review-units.md)
（#4369）が持つ。実装計画と単位のファイルの書き方は `implementation-plan` の SKILL.md が正である。

## 背景

2026-11-16、#3672（ブランチ戦略の設定の作り直し）の実装が 1 本の PR [#3698](https://github.com/devbasex/ai-plugins/pull/3698)
（319 ファイル・16,757 行）にまとまり、cross-refactoring に約 49 分、cross-review に 2 時間以上かかり、指摘の直しの間に
CI の失敗が 85 件出た。#3092 の実装 PR [#3247](https://github.com/devbasex/ai-plugins/pull/3247)（246 ファイル・24,008 行）も
同じ形で、マージせずに閉じた。レビューの単位ごとに PR を出す決まりは 11.0.10（#3879・#3868）で手順書に入っていたが、
分け方は設計承認の後に決まり、順序と並列を書く欄も大きさを確かめる仕組みも無かった。

この仕様で、分け方の誤りを実装の前に人が直せるようにし、読み落とせる手順書の目安を機械の判定に置き換える
（[#3702](https://github.com/devbasex/ai-plugins/issues/3702)）。あわせて、設計承認ゲートで止まった時点の設計 PR に
詳細設計が載り、マージの後に詳細設計とレビューを流し直さないようにする（[#4420](https://github.com/devbasex/ai-plugins/issues/4420)
の条件 1・2。決定 1）。

## 用語

単位のファイル・実行順・分け方の案の定義は用語集（[docs/glossary.md](../glossary.md)）にある。レビューの単位・単位の PR・
集めた時点（`gathered`）も同じ用語集にある。この文書で使うほかの語は次のとおりである。

| 語 | 意味 |
| --- | --- |
| 承認の記録 | 設計承認ゲートで承認した対象（レビューした PR・HEAD・マージ先、スプリントブランチ、実行対象、上限、受け入れ条件の数、単位）。承認の回答の事象の payload のキー `design_target` が SSOT で、ファイルは作らない |
| 実行対象 | スプリントの課題、課題ごとの扱い（「実装する」「マージする」（他の課題へ統合する）「閉じる」）と統合先、実装計画を省いた課題 |
| 分け方の承認が要るスプリント | 保存した工程の定義で、工程「ドキュメントレビュー」の設計承認ゲートがそのモードに流れるスプリント（`design_record.required`）。`standard`・`legacy-refactor` が当たる |
| 補った単位 | 単位の欄が無い課題と実装計画を省いた課題を、課題全体で 1 つにした単位（`units_decide.single`）。触るファイルが分からない |
| 古い定義のスプリント | 保存した工程の定義の工程「実装」の `optional_inputs` に `plan_omitted` が無いスプリント。この仕様より前に作ったもの |

## 対象範囲

含むのは、設計のフェーズの工程の並び、単位のファイルの形と確かめ、承認の記録、承認した文書の反映、工程「実装」の
並列の実行と承認との照合、supervisor の入口（`ndf progress units run`）、実装のプランの最初の確かめ（`guard`）である。
実装の途中で単位を分け直す仕組み、実行中の単位の中断とレビューの後に外から変えられた PR の復旧（#4218）、設計 PR の本文の
形（#4420 の条件 3）は含まない。実装の途中で広がった分の扱いは決定 11 にある。

## 構成要素

パスは `plugins/ndf/` からの相対である。依存の向きは `contracts` → `adapters` → `core` → `progress` → `domains` で、
`units_decide` は標準ライブラリだけを読む。

| 要素 | 責務 |
| --- | --- |
| 単位のファイルの形（`contracts/workflow/review-units.schema.json`） | タスクと単位の形 |
| 単位の判定（`src/ndf/core/plan/units_decide.py`） | 実行順・マージの順・触るファイル・行数を導き、規則 U1〜U6 の違反・W1 の警告・分け方の案を返す。ファイルも git も読まない。`parse`・`judge`・`split`・`single` |
| 単位の読み書き（`src/ndf/core/plan/units_files.py`） | 単位のファイル・実装計画・上限の設定を作業ツリーかコミット（`Tree`）から読み、実装計画の 2 つの表を作る。`find`・`paths_naming`・`load`・`parse_text`・`limits_of`・`collect`・`check`・`render_tables`・`differs`・`design_units_of` |
| 設計の結果の読み手（`src/ndf/core/plan/inputs_decide.py` の `design_handlings`） | 設計書の「設計の結果」の表の扱いと統合先 |
| コマンド `ndf plan units render`・`check`（`src/ndf/core/plan/cli.py`） | 読み書きと判定を呼び、結果 JSON を返す |
| 承認の記録（`src/ndf/progress/design_record.py`） | ステップの出力から記録を組み（`build`）、今の PR と比べ（`stale`）、未了に戻すイベントを作り（`reset_drafts`）、回答から読み（`approved_of`）、今の中身と比べ（`mismatches`）、外した課題で絞る（`without_issues`）。承認の要否（`required`）も返す |
| 承認ゲートとのつなぎ（`src/ndf/progress/gate/design.py`・`entry.py`・`answering.py`、`progress/run.py`・`folding.py`） | 資料を出す時点と回答を確定する時点で記録と比べ、違えばステップを未了に戻す。承認の回答に記録を添える |
| 同じ工程の出力の受け渡し（`src/ndf/progress/stages.py` の `carried_values`・`carried_inputs`） | `reviewed` はステップ `design-pr-review`、`design_units` はステップ `units-check` の出力からだけ取り、後のステップの入力に重ねる |
| 単位を流す処理（`src/ndf/progress/units_invoke.py`・`units_flow.py`） | 開始前の確かめ（`prepare`）、単位のファイルからの並び（`units_files.lineup_from_files`）、並列の実行とマージ（`units_flow`） |
| キューの待ち（`src/ndf/progress/units_queue.py`） | マージキューで待つ単位と、作業場所へ反映できていないマージの状態・記録・問い合わせの時刻（`read`・`action`・`Board`） |
| 承認した文書の反映（`src/ndf/progress/units_sync.py`） | 送り先を確かめ、承認した文書をスプリントブランチへ反映して push する（`push_url`・`destination_errors`・`outgoing_errors`・`sync_approved`） |
| 実装のプランの確かめ（`src/ndf/progress/units_guard.py`） | 起動の記録（`record_launch`）と、プランを通すかの判定（`guard`）。単位を流す工程に承認の要否と記録を持たせる（`sprint_plan`） |
| コマンド `ndf progress units run`・`sync`・`guard`（`src/ndf/progress/units_cli.py`） | supervisor の入口と、工程・プランのステップが打つ確かめ |
| 送り先の URL の読み取り（`src/ndf/adapters/git.py`） | `github_target`・`Git.push_urls`・`Git.rewrites_again` |
| テンプレート（`contracts/templates/design-pr-review.json`・`docs-ci.json`・`design-merge-approved.json`・`impl.json`） | 設計 PR のレビュー・CI の待ち・承認した対象のマージ・実装の前の `guard` |
| 工程の定義（`contracts/workflow/stages/design.json`・`document-review.json`・`plan-design.json`・`plan.json`・`implement.json`、`modes/standard.json`・`legacy-refactor.json`） | 設計のフェーズの並びとモードごとのステップ |
| 上限の既定（`contracts/limits/review-units.target-lines.json`・`review-units.max-lines.json`） | 400 と 1,000 |

## 仕様

### 集約と常に成り立つ条件

| 集約 | オーナー | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 単位の分け方 | 工程「計画」（承認の後は読むだけ。例外は実際の行数の追記） | 単位のファイル | タスク・レビューの単位 | 依存と理由・見込みの行数・触るファイル |
| 単位の実行 | 工程「実装」 | 単位の PR | — | 単位のブランチ・レビューした HEAD |

単位のファイルは、NDF の設計（書き手）と NDF のブランチ戦略（工程「実装」）が同じ形のまま共有するデータ形式である。
設計書の「設計の結果」の表は課題ごとのまま変えない（決定 3）。

| # | 常に成り立つ条件 | 破れたときの扱い |
| --- | --- | --- |
| I1 | タスクはちょうど 1 つの単位に入り、依存に輪が無い | 確かめが止める |
| I2 | 先に要る単位には理由がある | 確かめが止める |
| I3 | 依存で前後が決まらない 2 つの単位は、同じファイルを触る予定を持たない | 確かめが止める |
| I4 | 見込みの行数が上限を超える単位が無い | 確かめが止めて案を返す |
| I5 | 実装を始められるのは、設計承認ゲートで承認した分け方と実行対象だけである。承認が要るのに承認の記録が無ければ流さない。手で組んだ実装のプランからも流さない | 実装を始めずに止まる |
| I6 | 単位は、先に要る単位をすべてマージして作業場所へ反映した後に始める | その単位と後に続く単位を始めない |
| I7 | 設計 PR の cross-review・単位の確かめ・CI・MVV 判定・承認資料・承認の回答は、同じリポジトリ・設計 PR・HEAD・マージ先に対応する | 資料を出さず、回答を確定せず、ドキュメントレビューをやり直す |
| I8 | 承認した文書を送るのは、送り先のリポジトリとブランチがゲートの記録に一致するときだけである。取得と送信の相手は照合した URL そのもので、認証情報を含む URL は使わない | 反映もコミットも push もせずに止まる |

### 設計のフェーズの工程の並び（決定 1）

```mermaid
flowchart LR
  S["設計<br/>設計 PR を開く"] --> DD[詳細設計] --> P["計画<br/>実装計画 ＋ 単位のファイル"] --> RB[再構成] --> DR["ドキュメントレビュー<br/>レビュー → 単位の確かめ → CI<br/>→ MVV 判定 → 承認の前の確認<br/>→ 設計承認ゲート → マージ → 反映"]
  DR --> IM["実装<br/>承認と照らす → 並列に流す"]
```

| モード | 工程の並び（設計のフェーズ） | 設計承認ゲートのある工程 |
| --- | --- | --- |
| `standard`・`legacy-refactor` | 設計 → 詳細設計 → 計画（`plan-design`。`phase: design`） → ドキュメント再構成 → ドキュメントレビュー | ドキュメントレビュー |
| `documentation` | 設計 → 素材の収集と出典の確定 → ドキュメント再構成 → ドキュメントレビュー（計画は実装のフェーズ） | 設計 |
| `light`・`operation` | 設計（`operation` の計画は実装のフェーズ。`light` は計画を持たない） | 無し（工程「設計」は MVV 判定とマージだけを流す） |

工程「設計」は設計書を書いて設計 PR を開き、レビューする。`standard`・`legacy-refactor` ではマージしない。詳細設計・計画・
再構成は同じブランチへ書き足して push する。工程ごとのステップとモードの指定（`metadata.ndf.modes`）は次のとおりである。

| 工程 | ステップ（順） | 流すモード |
| --- | --- | --- |
| 設計（`design.json`） | `design`・`design-review` | すべて |
| 同 | `design-mvv`・`design-merge` | `light`・`operation`・`documentation` |
| 同 | `design-reading`・`design-gate` | `documentation` |
| ドキュメントレビュー（`document-review.json`） | `docs-pr`・`docs-review`・`docs-merge` | `documentation` |
| 同 | `design-pr-review`（レビュー）→ `units-check`（`ndf plan units check --design-gate`）→ `docs-ci`（CI の待ち）→ `design-mvv` → `design-reading`（承認の前の確認）→ `design-gate` → `design-merge-approved` → `design-sync`（`ndf progress units sync`） | `standard`・`legacy-refactor` |
| 計画（`plan-design.json`） | `plan`（作業の種類 `implementation-plan`） | `standard`・`legacy-refactor` |

工程の入出力は次のとおりである。`definition._stage_def` は、選んだモードで残るステップに `*-mvv` が無ければ出力から
`mvv_gate` を外し、`units-check` が無ければ出力と任意の入力から `reviewed`・`design_units` を外す。工程「ドキュメントレビュー」は、
選んだモードで `design-pr-review` が流れなければ、必須の入力から `issues` と `mode` を外す。

| 工程 | 必須の入力 | 任意の入力 | 出力 |
| --- | --- | --- | --- |
| 設計 | `issues`・`worktree`・`mode`・`pace`・`mvv_ref` | `mvv_gate` | `design_pr`・`mvv_gate`（`standard`・`legacy-refactor` では `design_pr` だけ） |
| ドキュメントレビュー（`standard`・`legacy-refactor`） | `issues`・`worktree`・`branch`・`mode` | `pace`・`mvv_ref`・`mvv_gate`・`design_pr`・`plan_omitted`・`reviewed`・`design_units` | `mvv_gate`・`reviewed`・`design_units` |
| ドキュメントレビュー（`documentation`） | `worktree`・`branch` | 同上 | 無し |
| 計画（`plan-design`・`plan`） | `issues`・`worktree`・`mode` | — | `plan_omitted`（`plan` では任意の出力） |
| 実装 | `issues`・`worktree`・`mode` | `branch`・`plan_omitted` | `gathered` |

`standard`・`legacy-refactor` で工程「ドキュメントレビュー」を無効にする宣言（`workflow.stages`）は断られる。断りの理由に、
`.ndf/project.json` の項目を消す直し方を載せる。

### 単位のファイル

単位のファイルは `issues/issue-<番号の並び>-plan.units.json` に置き、番号の並びは組の実装計画と同じである。値は例である。

```json
{
  "version": 1,
  "issues": [3672],
  "tasks": [
    {"id": "T1", "title": "ブランチ戦略の既定の表を置く", "files": ["plugins/ndf/contracts/domains/branch-strategy-presets.json"], "lines": 320, "criteria": ["3672:2"], "after": []},
    {"id": "T2", "title": "設定を読む部品を作る", "files": ["plugins/ndf/src/ndf/core/branch_strategy.py"], "lines": 380, "criteria": ["3672:1"], "after": ["T1"]}
  ],
  "units": [
    {"name": "コントラクト", "tasks": ["T1"], "after": []},
    {"name": "読む部品", "tasks": ["T2"], "after": [{"unit": "コントラクト", "reason": "読む部品が既定の表を読む"}]}
  ]
}
```

| 値 | 持つ所 | 導く値（ファイルに書かない） |
| --- | --- | --- |
| タスクの題・触るファイル・見込みの行数・満たす受け入れ条件・先に要るタスク | `tasks[]` | 単位の触るファイル・行数・受け入れ条件（どれもタスクの和） |
| 単位の含むタスク・先に要る単位と理由 | `units[]` | 実行順・マージの順 |
| 実際の行数（任意） | `units[].actual_lines`（実装の後に書き足し、`render` で表を作り直す） | — |

- タスクの `id` は `T` と実装計画の「タスク分解」の番号をつないだ文字列である（`Task 2` は `T2`）
- タスクの `id` と単位の名前は 1 つのファイルの中で重ならなければよい。単位は「単位のファイルと単位の名前」の組で識別する
- 1 つの課題を 2 つの単位のファイルに載せない。`issues` が 2 つ以上のファイルでは、タスクの課題を `issue` で書く
- `tasks[].after` と `units[].tasks` は同じファイルの中だけを指す。別のファイルの単位が先に要るときは、`units[].after` に `issue`（そのファイルに載る課題の番号のどれか）を足す
- `criteria` は `<課題の番号>:<受け入れ条件の番号>` の配列で、範囲を使わず 1 件ずつ書く。条件の無いタスクは空の配列にする。どのタスクにも条件の無い単位は、受け入れ条件を突き合わせない指定（`ndf loop acceptance check --no-criteria`）で流す
- 触るファイルは具体的なパスで書き、ディレクトリは書かない。触るファイルは予測であり、実装がほかのファイルを変えても失敗にしない
- スキーマは `additionalProperties: false`、`version` は定数 1 である。`title` と `lines`（0 以上の整数）は必須で、`tasks`・`units`・各単位の `tasks` は 1 つ以上、各単位の `tasks` は重複を許さない。`tasks[].files` は先頭と末尾の `/`、`//`、`.` と `..` の区切り、`*?[]` を断る
- 実装計画を省く課題はファイルで表さず、`single` で課題全体を 1 単位にする（行数の確かめを当てない）

### 単位の判定（決定 4・5・6・8）

`judge(files, limits, criteria)` は全ファイルを 1 つのグラフにし、導く値・違反・警告・分け方の案を返す。例外は投げず、
判定できないことは `Finding` で返す。`criteria` のキーは、受け入れ条件を指してよい課題のすべてである。

- 実行順は「先に要る単位の実行順の最大 + 1」（無ければ 1）で、`graphlib.TopologicalSorter` の順に決める。輪の上の単位と輪の下流は実行順とマージの順を 0 にし、U3・U4 は同じように当てる
- マージの順は、実行順が 1 以上の単位に、実行順・単位の最小の課題の番号・ファイルの中の並びの順で 1 から振る。同時にマージの準備ができた単位を選ぶときだけ使う
- U6 の単位すべてと、W1 のうちタスクが 2 つ以上の単位に `split` を当てる

| 規則 | 当たる組み方 | 扱い |
| --- | --- | --- |
| U1 | ファイルの中でタスクの `id` か単位の名前が重なる。1 つの単位の `tasks` に同じタスクが重なる。1 つの課題を 2 つのファイルが持つ。指した先が無い。タスクか単位の依存が輪になる | 止める |
| U2 | ファイルにタスクか単位が無い。タスクが 0 個か 2 個以上の単位にある。タスクの `issue` がファイルの `issues` に無い。`criteria` がスプリントの対象でない課題を指す（統合元は対象に含む）。番号が 1 未満か本文の受け入れ条件の数より大きい | 止める |
| U3 | 別の単位に属する 2 つのタスクの依存を、単位の依存（間接を含む）が覆っていない。同じ単位の中の依存は当たらない | 止める |
| U4 | 依存（間接を含む）で前後が決まらない 2 つの単位が、同じファイルを触る。1 つの組の違反は重なるファイルをまとめて 1 件にする | 止める |
| U5 | 単位の依存の理由が前後の空白を除くと空 | 止める |
| U6 | 見込みの行数が上限を超える | 止める |
| W1 | 見込みの行数が目安を超え、上限以下である | 警告 |

U4 は、ファイルから触る単位を引く索引で候補の組を集める。ファイルごとの触る単位の数の 2 乗の和が単位の数の 2 乗を超える
ときは、索引をやめて総当たりにする。

分け方の案（`split`。決定 8）は、超えた単位のタスクを依存の順（同じ順はタスクの番号）に並べ、前から足して目安を超える手前で
区切る。1 つで目安を超えるタスクはそれだけで 1 区切りにする。案の名前は `<元の名前> <番号>` で、後の区切りは直前の区切りを
先に要る単位にする（理由「分け方の案: 依存の順」）。元の単位の「先に要る単位」は最初の区切りが引き継ぎ、元の単位を指していた
依存は最後の区切りへ付け替える（`Proposal.repoint`）。1 つで上限を超えるタスクがあれば `units` を空にして `resplit` に返し、
区切りが 1 つなら `units` を空にする。案を当てた後に残る違反を `remaining` に入れる。ファイルは書き換えない。空の `units` の
案は、元の単位とその単位への依存をそのまま残す意味である。

### コマンド `ndf plan units`

| コマンド | 入力 | 動き |
| --- | --- | --- |
| `ndf plan units render --issue N... [--omitted N]...` | `--issue` はスプリントの全課題、`--omitted` は実装計画を省いた課題（工程の出力 `plan_omitted` と同じ値） | 全課題の単位のファイルから実行順を導き、組の実装計画すべての「レビューの単位」と「並列と直列」の表を書き直す。続けて同じプロセスで同じ入力の `check --docs` を返す。置き換える直前に実装計画を読み直し、読んだ後に変わっていればどれも書き換えずに `stopped`（`precondition`） |
| `ndf plan units check [--issue N]... [--omitted N]... [<ファイル>...] [--docs] [--design-gate]` | `--issue` が無く環境変数 `NDF_STAGE_INPUT` があれば、入力の `issues`・`plan_omitted`・`worktree` を使う | 確かめの結果 JSON を返す。ファイルは書かない |

`check` の結果 JSON:

| 場合 | 中身 |
| --- | --- |
| 通る（`ok`） | `items` に単位ごとの `kind: unit`（`name`・`file`・`order`・`merge`・`after`・`issues`・`tasks`・`criteria`・`lines`・`touches`）。`tasks` は担当タスクの `id` と所属の課題（`issue`）の並び |
| 目安の超過 | `warnings` |
| 違反 | `stopped`（`invalid`）で `kind: violation`（`rule`・`unit`・`reason`）。欠落は `rule: missing`、タスクの食い違いは `tasks`、表の食い違いは `tables` |
| 行数の超過（目安と上限のどちらも） | `kind: split`（分け方の案）を添える |

`--docs` は設計承認ゲートの前の確かめで、次を足す。

| 確かめ | 止める条件 |
| --- | --- |
| 欠落 | `--issue` の課題のうち、扱いが「マージする」「閉じる」でなく、`--omitted` にも無く、単位のファイルも無い課題が 1 件でもある |
| タスクの集合 | 実装計画の「タスク分解」の番号と単位のファイルの `tasks[].id` が集合で一致しない。実装計画に同じ番号の見出しが 2 つ以上ある |
| 表 | 実装計画の 2 つの表が `render_tables` の結果と違う（手で直した表） |

課題の扱いは、番号の並びに課題を含む設計書（`issues/issue-<番号の並び>-design.md`。`-design-detail.md` は含めない）の
「設計の結果」の表から読み、設計書の無い課題は「実装する」とする。受け入れ条件の数は、課題の本文を 1 回の一括読み取りで
読んで数える。読む課題は、`--issue` があればその課題（統合元を含む）、無ければ読んだファイルの `issues` とタスクの
`criteria` が指す課題である。取得の失敗は GitHub の失敗として止め、違反にしない。

`--design-gate`（ステップ `units-check`）は次のように動く。

- 入力は `NDF_STAGE_INPUT` の `reviewed`（同じ工程の `design-pr-review` の出力）で、無いか null なら `stopped`（`precondition`）。`workflow.launch.review` を指定していれば、理由に直し方を書く
- 読み元は作業ツリーではなく `reviewed.head` のコミットである。作業場所の HEAD がそのコミットと違えば `stopped`（`approval_stale`）
- `--docs` が無くても実装計画と突き合わせる。入力に `design_pr` があれば `reviewed.pr` と比べ、違えば `stopped`（`refused`）
- 通れば結果の `outputs.design_units` に `head`・`branch`（入力の `branch`。無ければ `stopped`（`precondition`））・`issues`・`handling`（番号の文字列をキーに `{"handling", "into"}`）・`omitted`・`limits`（`{"target", "max"}`）・`criteria`（課題ごとの受け入れ条件の数）・`units`（`kind: unit` の項目）を返す

### 設計 PR のレビュー・CI・MVV 判定（I7）

テンプレート `design-pr-review` は、レビューの起動（`{{review}} --follow-base {{findings}}`）→ 設計の検査 → push の順に流す。
既定のレビューの起動は `core/route.review_command` が `--purpose design` にし、差し込み `design_pr` の番号の PR を
`gh pr view` で読んで、その URL が示すリポジトリと番号を cross-review の `--repo`・`--pr` に渡す。ブランチ名では PR を探さない。
URL が github.com の PR でなければ `precondition` で止まる。番号が無ければプランを組まずに止まる。

`ndf cross-review run --follow-base` は次のように動く（`RunConfig.follow_base`）。

- 始めに PR の今のマージ先を読み、そのブランチを取得して差分の比較元にする。取得するリモートの取得元が PR のベースリポジトリと違えば `precondition`（`check_base_source`）。読んだ PR も確かめる（`check_pr`）
- ラウンドの比較元のブランチは `mvv.mvv_branch` に記録する。前のラウンドと比較元のブランチが違えば、前の収束の結果も前の HEAD からの差分も使わず、新しい比較元との全差分をレビューする
- 詳細レビューを通ったセクションの記録は、比較元のブランチ（`reviewed_base_branch`）と差分の起点（`reviewed_base_commit`。比較元と HEAD の merge-base）を持つ。起点が違えば、2 つの起点でセクションの本文と親の見出しの並びを比べ、両方が同じセクションの記録だけを引き継ぐ。本文を読めなければ、すべての記録を外す
- すべての結果（止まる結果と前の収束を返す結果を含む）に `outputs.reviewed`（`{"repo","pr","head","base"}`。相手役の全員が読んだ最後のラウンドの値）を載せる。1 つでも決まらなければ null を載せる
- 工程から組むプランは、変更要求の指摘を保存先の `findings.json` で渡す（`--findings`）。`invoke.plan_path` がプランを描くたびに書き直す。利用者の変更要求は、直したか区分 `needs_user` の見送りにするまで収束にしない

`design-pr-review` の結果に `reviewed` が無いか null なら、`progress/invoke` がステップを `approval_stale` で止める。
`workflow.launch.review` で差し替えたレビューの起動も同じステップで打ち、後ろに `--follow-base` と `findings` の引数が付く。
差し替えた起動は、`--follow-base` を受けて PR の今の宛先を比較元にし、結果の `outputs.reviewed` を返す契約である。

テンプレート `docs-ci` は、レビューしたリポジトリ・PR・HEAD の必須のチェックを待つ（`ndf ci watch --repo --pr --head --base`）。
`base` には `reviewed.base` が入る。`--head` を渡すと、待ちの開始時と必須チェックが通った時点に PR を読み、次の順に照合する。

| 順 | PR | 扱い |
| --- | --- | --- |
| 1 | マージされずに閉じている | `precondition` |
| 2 | HEAD かマージ先がレビューの結果と違う | `approval_stale` |
| 3 | マージ済みで HEAD とマージ先が同じ | 衝突を読まず、必須チェックが通れば成功 |
| 4 | 開いていて HEAD とマージ先が同じ | 衝突があれば `base_conflict`。衝突の有無が計算中（REST の `mergeable` が `null`、GraphQL の `UNKNOWN`）なら、待ちの開始時は CI の待ちへ進み、必須チェックが通った後は待ちの予算の残りで読み直す（`Watch.until`）。決まらなければ `infra_wait` |

`--base` は `--head` と組でだけ受け、単独は `invalid` である。`base_conflict` なら、`docs-ci` はレビューしたマージ先を
マージして（解けなければ worker が解く）push し、`head-check` が手元の HEAD を `reviewed_head` と比べて、違えば
`approval_stale` を返す。CI の失敗は直さずに工程を止める。

MVV 判定（`ndf records mvv gate`）の設計の判定は、工程「設計」と工程「ドキュメントレビュー」のどちらの入力の形も受ける
（`mvv_gate.GATE_STAGES`）。入力に `reviewed` があれば、作業場所のブランチから PR を探さずに、そのリポジトリと番号の PR を
判定する。判定の直前に読んだ PR の head か base が `reviewed` と違えば、判定もコメントもせず `approval_stale` で止まる。

### 承認の記録（決定 11・13）

承認の記録の材料は、ステップの出力 `reviewed`（`design-pr-review`）と `design_units`（`units-check`）だけである。2 つは
結果の `outputs` のスキーマ（`contracts/schemas/result.schema.json`）と文脈のスキーマ（`context.schema.json`）にあり、後のステップは
`stages.carried_inputs` で同じ工程の済んだステップからだけ受ける。文脈に残る前の回の値は使わない。受け渡しのファイルは作らない。

記録の形（`design_record.build`）:

```json
{"version": 1, "review": {"repo", "pr", "head", "base"}, "sprint_branch": "<design_units.branch>",
 "targets": {"issues", "handling", "omitted"}, "limits": {"target", "max"}, "criteria": {"<課題>": 数}, "units": [...]}
```

`build` は、`reviewed` か `design_units` が無いか null のとき、`design_units.head` が `reviewed.head` と違うときに組まない。
単位のファイル・実装計画・設計文書の中身は記録に写さず、記録の HEAD から読む。

承認ゲートとのつなぎは次のとおりである。

| 場所 | 振る舞い |
| --- | --- |
| 資料を出す時点（`gate/entry`） | 記録を組んで今の PR と比べる（`stale`）。違えば資料を出さず、工程の先頭から設計承認ゲートまでを未了に戻すイベント（`reset_drafts`）を書いて `ndf progress next` を案内する。合えば承認資料に単位の表・警告・省いた課題を足す。質問の PR は `review.pr` |
| 回答を確定する時点（`gate/answering`） | 同じく比べ、違えば回答を書かずに `reset_drafts`。承認なら payload に `design_target` を足す。承認の後に head かマージ先が変われば、待ちへ戻すかわりに `reset_drafts` |
| MVV 判定が人の承認を省く回答（`run._consume`） | 判定が読んだ PR の `repo`・`pr`・`base`・`head` を記録の `review` と比べ、1 つでも違うか欠ければ回答を作らず `reset_drafts` |
| ステップの `approval_stale`（`run._step_draft`） | `units-check`・`docs-ci`・`design-mvv`・`design-merge-approved` が `approval_stale` で止まれば、`reset_drafts` の後に失敗のイベントを同じ書き込みで書く。`retry` と `next` で `design-pr-review` から流れる |

承認の後のマージはテンプレート `design-merge-approved`（`ndf ci merge --repo --pr --approved-head --approved-base --verify-merged`）で
行う。記録が無ければ `approval_stale` で止まり、マージしない。`--verify-merged` はマージ済みの PR の HEAD と宛先も承認の値と比べ、
違えば `refused` にする。`--verify-merged` は `--pr`・`--approved-head`・`--approved-base` と組でだけ受ける。本番チャネルの判定
（`invoke.PRODUCTION_GATE`）は `design-merge` と同じ `STALE` である。`design-merge`（工程「設計」から呼ぶモードと古い定義の
スプリント）は承認の引数を渡さず、今のままマージする。

承認で変更を求められたら、工程「ドキュメントレビュー」を初めから流し直し、求められた変更を cross-review の修正の対象に
加える。直した後の `check` が大きさを数え直す。

**課題を外す回答**（`--drop`）は、記録を残る課題へ絞る（`without_issues`）。`targets.issues`・`handling`・`omitted`・`criteria` から
外した課題を除き、`units` は残る課題の単位だけを残して `judge` で順を求め直す。次のどれかなら `Refused` にし、変更を求めて
実装計画を分け直すよう理由に書く。

- 1 つの単位のファイルが、外す課題と残す課題の両方を持つ
- 扱いが「マージする」の課題と統合先の、片方だけを外す
- 絞った後の `judge` に違反がある（残る単位が外した単位を先に要る、など）

### 承認した文書の反映（`ndf progress units sync`。I8）

`sync_approved` はステップ `design-sync` と `ndf progress units sync` が打つ。反映するファイルは、記録の HEAD にある単位の
ファイル・実装計画と、番号の並びが一致する `-requirements.md`・`-design.md`・`-design-detail.md` である。`doc_prs: base`
（設計 PR のマージ先がベースブランチ）のときだけ反映するものがあり、`ndf progress next` の経路（設計 PR の head がスプリント
ブランチ自身）では確かめだけで終わる。

確かめは次の順である。

1. 承認の記録（`approved_of`）がある。後の変更要求があれば無い扱いになる
2. 送り先（`destination_errors`。下の表）。1 件でも違えば `refused`
3. 前の反映の記録（`<work_root>/design-sync.json` の `{"record_head", "commit"}`）があり、送り先の先端が `commit` を含めば `ok`。手元だけが含めば push からやり直す
4. 手元が記録の HEAD を含み、送り先の先端も含めば、PR を読まずに `ok`
5. 記録の PR がマージ済みで、head と base が記録と同じ。base の正しい宛先は `pr_target("doc", <branch>)`（設計 PR の head がスプリントブランチ自身なら `pr_target("sprint")`）
6. 作業場所の反映するファイルに未コミットの変更が無く、マージの途中でない（`precondition`）。スプリント側も変えて中身が記録の HEAD と違うファイルがあれば `base_conflict`
7. 反映するファイルだけを記録の HEAD から取り出してコミットし、HEAD を `design-sync.json` に書く
8. 送るコミットの各ファイルが記録の HEAD と同じで、送り先の先端から新しく送るコミットが「反映するファイルだけを変えたマージでないコミット 1 つまで」である。違えば push しない
9. 照合した URL へ `git push --no-follow-tags --recurse-submodules=no -- <URL> <SHA>:refs/heads/<記録の sprint_branch>` を打ち、同じ URL から先端を読み直して届いたことを確かめる。拒否されれば `precondition` で、`git rebase` で載せ直すよう理由に書く。強制はしない

| 確かめる値 | 合う条件 |
| --- | --- |
| 送り先の URL（`push_url`） | `git remote get-url --push --all` が 1 行で、`github_target` が GitHub の 3 つの形（`https://github.com/<所有者>/<リポジトリ>`・`ssh://git@github.com/…`・`git@github.com:…`）の全体一致で解析でき、認証情報を含まず、リポジトリが記録の `review.repo` と同じで、git がもう一度書き換えない（`rewrites_again`。`insteadOf`・`pushInsteadOf` が先頭に当たるか、URL と同じ名前のリモートがあれば真） |
| スプリントのリポジトリ | ステートマシンの `repo` を `github_target` で解析でき、記録の `review.repo` と同じ |
| 送り先のブランチ | 記録の `sprint_branch`、文脈の `branch`、作業場所の今のブランチの 3 つが同じ |
| 配布先として宣言したブランチでないこと | `branch_strategy` の `branches.base`・`branches.production`・`channels[].ref`・`release.deliveries[].branch` に含まれない |

リポジトリの比較は大文字小文字を区別しない。取得（`git fetch --no-tags -- <URL> refs/heads/<sprint_branch>` の `FETCH_HEAD`）と
push には照合した URL の文字列をそのまま渡し、リモート名を渡さない。理由の文には `<所有者>/<リポジトリ>` と当たった条件だけを
出し、URL を出さない。URL を相手に push するので、手元の `refs/remotes/<remote>/<ブランチ>` は次の取得まで進まない。

### 工程「実装」

```mermaid
flowchart TB
  R{"分け方の承認が要る"} -->|要る| H{"承認の記録がある"}
  H -->|無い| X["理由を示して始めない"]
  H -->|ある| B{"単位のファイルと実行対象が<br/>承認と同じ"}
  B -->|違う| X
  B -->|同じ| C["check"]
  R -->|要らない| A{"単位の欄か<br/>単位のファイルがある"}
  A -->|どの課題にも無い| OLD["impl を 1 回"]
  A -->|単位のファイルがある| C
  A -->|単位の欄だけ・古い定義| T["#4369 の表の経路"]
  A -->|単位の欄だけ・新しい定義| X
  C -->|違反| X
  C -->|通る| G["先に要る単位をマージ済みの単位を<br/>上限の本数まで並列に流す"]
  G --> M["終わった単位から 1 つずつマージ"]
  M --> N{"実行中・始められる・待ちが残る"}
  N -->|はい| G
  N -->|いいえ| Q{"全部反映できた"}
  Q -->|いいえ| Y["残りを示して止まる"]
  Q -->|はい| P["スプリントの PR を開き gathered を記録"]
```

工程「実装」に `per_unit` が無い定義は図に入らず、`impl` を 1 回流す。

#### 開始前の確かめ（`prepare`）

上で止まれば下は見ない。

1. 分け方の承認が要るのに承認の記録が無ければ、`precondition` で始めない。理由は `ndf progress restore` で状態を戻すか利用者に判断を求めることで、ドキュメントレビューを流し直す案内はしない（設計 PR はマージ済みのため）
2. #4369 の開始前の確かめ（作業場所のブランチの取得・配布先でないこと・リモートの先端まで ff）。単位の経路かは、単位のファイルか実装計画の「レビューの単位」の見出しが手元か取得した先端にあるかで決める。承認が要るスプリントは常に単位の経路にする。ここで決まった HEAD を `start_head` とし、以後の照合と検査に使う
3. 承認が要るなら、記録の head か反映のコミット（`design-sync.json` の `record_head` が記録の head と同じもの）が `start_head` と同じか祖先である（`git merge-base --is-ancestor`）。単位をマージしてブランチが進んだ後の打ち直しも通る
4. 記録があれば、今の中身と比べる（`mismatches`。下の表）。1 件でもあれば `refused` で、項目ごとの記録の値と今の値を返す。起動に使う課題・扱い・省いた課題・上限・受け入れ条件の数は記録の値にする
5. 承認が要らず、単位のファイルが無く単位の欄があるとき、古い定義なら #4369 の表の経路（表から読み、並びの順に 1 つずつ流す）。新しい定義なら始めない
6. 承認が要るなら、記録の `targets.omitted` の課題を補った単位にする。全部の課題が省いた課題でも単位の経路を続ける。承認が要らず欄もファイルも無ければ `impl` を 1 回
7. 単位のファイルを `units_files.check`（`docs` は偽）に通す。違反があれば `invalid`
8. 担当タスクの本文を実装計画から読む。読むコミットは、承認が要れば記録の head、それ以外は `start_head` である。担当タスクごとに対応する見出しが 1 つだけあることを確かめる。すべて確認できたら `start_head` の SHA を指定して push し、単位を起動する

`mismatches` が比べるもの:

| 比べるもの | 今の値の取得元 | 比べ方 |
| --- | --- | --- |
| スプリントの課題 | 文脈の今の `issues`（`--drop` の後の値） | 全体が記録の `targets.issues` と同じ |
| 単位のファイルのパスの集合 | 記録の HEAD と作業場所の HEAD の、記録の課題の番号を 1 つ以上含む単位のファイル（`paths_naming`） | 追加・削除・改名を違いとする |
| 単位のファイルの中身 | 記録の課題から、省いた課題と扱いが「マージする」「閉じる」の課題を除いた番号のファイル（`find`） | 両方の HEAD を `parse_text` で読み、`differs`（`actual_lines` を除いて比べる）。検証を通らないファイルと、同じ HEAD で 1 つの番号が 2 つ以上のファイルの名前に含まれる場合も違いとする |
| 課題ごとの扱いと統合先 | 作業場所の HEAD の設計書の「設計の結果」の表 | 記録の課題に絞って比べる |
| 実装計画を省いた課題 | 文脈の `plan_omitted` | 記録の課題に絞って比べる |

実装計画の本文は比べない。worker への作業内容は記録の HEAD の実装計画から取り出すので、承認の後に本文を書き換えても実装には
使われない。記録の HEAD が手元に無ければ、`Git.remote()` のリモートから 1 回取得する。分け方の承認が要るスプリントの実装の
開始の確かめは、記録の上限と受け入れ条件の数を使い、課題の本文を読み直さない。承認が要らないスプリントは、その時点の設定を
読む。

#### 単位の並び

`units_files.lineup_from_files` が `check` の単位を #4369 の `Unit` にする。`Unit` は先に要る単位の鍵（`after`）・マージの順
（`merge`）・担当タスクと所属の課題（`task_ids`）を持つ。単位の指示のファイル（`unit.md`。#4369 の `unit_file`）には、担当
タスクの「タスク分解」の本文を依存の順に書き、worker とレビューの相手役はこの本文を作業内容の正とする。

単位の代表の課題は、単位のタスクの所属の課題のうち番号が最も小さいものである。ブランチ名、PR の題と本文、実装のプランの
`--issue` がこの値を使う。

#### 並列の実行とマージ（決定 9）

`units_flow` が、単位をいつ始め、いつマージし、失敗でどれを始めないかを決める。起動・マージ・GitHub の読み取りは呼んだ
スレッドで 1 つずつ行い、`impl` のプランだけを `ThreadPoolExecutor` で同時に流す。

- 単位は、先に要る単位をすべてマージして作業場所へ反映したら始める。依存していない単位の終了は待たない。グラフは `graphlib.TopologicalSorter` で組み、反映済みの単位（PR がマージ済みで、`start_head` がマージのコミットを含む）とそれを指す依存は除く
- 1 回の実装で同時に流す本数の上限は `named_cap.read` の値（既定 6）で、1 回の実装の中の本数である。マシン全体の重い起動は今ある `ndf.slot_pool` が抑える。上限を超える単位は待ち、枠が空いた順にマージの順で始める。上限の値が壊れていれば `invalid`
- 作業場所は、その単位を始める時点のスプリントブランチの先端から作る
- マージの要求は 1 度に 1 つ送る。終わった単位から順に送り、同時に終わった単位はマージの順で選ぶ。マージが失敗するか待ちになった単位があっても、ほかの準備ができた単位のマージを進める
- 単位の HEAD がスプリントブランチの HEAD を含まずにマージを断られた単位（`Outdated`）は、始め直して最新化・テスト・レビューを通してから送り直す
- マージ済みの単位は、スプリントの作業場所がそのマージのコミットを含むまで進めてから終わりにする。同時に分かったマージはまとめて 1 回で反映する。反映できないマージは反映待ち（`units/ingest.json` の単位の名前ごとの `{"sha", "merged_at"}`）にし、次の問い合わせの時刻に反映直す
- 失敗で始めないのは、その単位に依存する単位（間接を含む）だけである。`cause.kind` が `usage_limit` なら新しい単位を始めず、実行中を待って結果を保存し、成功した単位はマージする
- 全単位が反映済みなら #4369 の `sprint_pr`。残りがあれば `stopped` で、残りの単位と理由を `cause.detail` に書く。残りの原因が待ちの上限だけなら、種類は `ci_pending` か `infra_wait` にする

マージキューの待ちは `units_queue` が持つ。

- 状態は `GitHub.pulls(rest_fallback=False)` の GraphQL で読み、REST へ読み替えない。REST の応答には PR がキューにあるかの項目が無いためである。問い合わせは待ちの PR 100 件ごとに 1 回である
- 読むのは次の問い合わせの時刻に達したときだけで、間隔は `test-triage.check-wait`（結果が変わらない間は延ばす）である。実行中の単位が無く待ちだけが残るときは、差し替えられる `sleep` で次の時刻まで眠る
- 打ち直しでは、#4369 の `resume_of` がマージを返す単位でも、先に状態を読む

| 読んだ状態 | 扱い |
| --- | --- |
| マージ済み | 作業場所を進め、始められるようになった単位を空いた枠で始める |
| キューにある | 待つ |
| 開いたままキューに無い | `ndf ci merge` を 1 回だけ打ち直す。打つ前に単位の `queue.json` の `resent` を真にし、打ち直しても回数を数え直さない。もう一度外れたら単位の失敗 |
| 状態を取得できない | 待ちのままで、打ち直さない |
| 閉じている | 単位の失敗 |

待ちの上限は `ci_budget`（既定 3600 秒）で、PR ごとに `queue.json` の `queued_at`（最初にキューの待ちになった時刻）から、
反映待ちは `merged_at` から数える。打ち直しても数え直さない。超えた PR は読むのをやめて `ci_pending` の失敗にし、GitHub の
利用枠が戻る時刻が上限より後なら `infra_wait` の失敗にする。

補った単位は触るファイルが分からないので、単位のファイルの単位に起動待ち・実行中・キューの待ち・反映待ちが無くなり、
すべてが終わりか失敗か始められない状態になった後に、課題の番号の順に 1 つずつ流す。単位のファイルの単位が失敗しても始める。
上限を超えてキューに残りうる PR か、期限を超えて反映できていないマージがある間は始めない。

| その起動の最後に分かった状態 | 補った単位の起動の保留 |
| --- | --- |
| マージ済み、閉じている | 解く |
| 開いたままキューに無く、再送は済んでいる | 解く（その単位は失敗） |
| キューにある・状態を取得できない・この起動で再送してマージを確かめられない | 続ける |

### 実装を流すコマンド（`ndf progress units run`。決定 12）

`ndf progress units run <ID> [--cwd <作業場所>]` は supervisor の入口で、工程「実装」だけを `ndf progress next` と同じ処理
（`run.decide`・`run.play_move`）で流し、同じ工程のイベントを書く。別のプロセスを起動せずその場で流すことと、工程「実装」の
外へ進まないことだけが `next` と違う。承認した HEAD や承認が要らないという指定は引数で受けない。

1. ステートマシンの `run_lock` を取り、同じロックの中で `run.launching` を見る。`next` が起動した作業がまだロックを取っていなければ、何も流さず「作業が動いている」結果（次は `ndf progress wait <ID>`）を返す
2. `run.decide` が工程「実装」の `Action.START` か `Action.RESUME` を返す間、`run.play_move` を打つ

| 抜けた時点 | 結果 |
| --- | --- |
| 工程「実装」の `Action.FAILED` | `next` と同じ失敗の結果。再試行を選ぶまで打ち直しても流さない |
| 工程「実装」の `Action.GATE` | `next` と同じ回答の待ちの結果 |
| ほかの工程・完了で、この実行で工程「実装」を流した | `ok`。次は `ndf progress next <ID>` |
| 1 手も流していないが、工程「実装」が完了か、開始条件（`when`）が偽で飛ばした（打ち直し） | 流し終えた実行と同じ `ok`。工程は流さず、初回に残した進捗記録の警告を載せる |
| 1 手も流しておらず、上のイベントも無い | `stopped`（`precondition`）。次の 1 手の工程とアクションを理由に書く |

打ち直しの警告は工程のイベントから読み（`run_view.completion_warnings`）、課題と PR の本文を読み書きしない。表示を直すときは
`ndf progress resync <ID>` を打つ。`--cwd` を指定したときは、結果の後続コマンド（`ndf progress`・`ndf answer`）にも同じ
`--cwd` を足す（`command.run_main`）。supervisor は工程「実装」に `ndf progress finish` を打たない。承認の回答だけがあって
設計 PR のマージや `design-sync` が残るときは、次の工程が「ドキュメントレビュー」なので始まらない。

### 実装のプランの確かめ（`ndf progress units guard`。決定 12）

テンプレート `impl` は、マージ済みの確かめ（`done-check`）の次、実装の前にステップ `guard`
（`ndf progress units guard --issue {{issue}} {{acceptance}} --base {{base}} --branch {{branch}} --unit-file={{unit_file}}`）を持つ。
`guard` は `queue_decide.RESUME_ALWAYS` にあり、打ち直しで途中から流すときも毎回通る。`plan_start` の判定では `pr` より前の
ステップとして扱う。

単位を流す処理は、単位を起動するたびに、作業の保存先の `units/guard/<ブランチの sha256 の先頭 16 字>.json` に
`{"branch", "base", "record_head", "approval_seq", "issues", "unit_sha256"}` を書く（`record_launch`）。`approval_seq` は承認の回答の
事象の番号、`issues` は代表の課題と `acceptance` の課題を合わせて重複を除いた集合、`unit_sha256` は指示のファイルの中身の
sha256（指示の無い単位は空）である。

`guard` は、終わっていないスプリントのうち、プランの対象の課題とスプリントの今の `issues`（承認で外した課題を除く）が重なるか、
スプリントの `branch` が `--base` と一致するものを候補にする。候補は定義の文脈で絞ってから、候補だけの全事象で判定し直す
（`store.read_sprint_definitions`・`read_events_of_kind`）。

| 見つけた状態 | 扱い |
| --- | --- |
| 承認が要る候補のうち、ブランチ・宛先・対象の課題の集合・指示のファイルのハッシュ・承認の記録の HEAD・承認の回答の事象の番号が現在の承認で起動した記録とすべて一致し、レビューが読む指示（環境変数 `NDF_UNIT_FILE`）のハッシュも同じものがある | 通す |
| 承認が要る候補があり、一つも一致しない | `refused`。`ndf progress units run <ID>` を打つよう理由に書く |
| 承認が要る候補が無く、宛先がスプリントブランチ（`sprint/` で始まる）で、宛先と一致する候補も無い | 承認が要るかを判定できないので止める |
| 候補があり、どれも承認が要らない | 通す |
| 保存した状態か指示のファイルを読めない | `precondition` |
| スプリントが見つからず、宛先がスプリントブランチでない | 単発の実装として通す |

### 古い定義のスプリント（決定 10）

この仕様より前に作ったスプリントは、単位のファイルへ変換せず、保存した工程の定義の並びのまま流れる。承認の記録との比較は
受けない。

| 保存した定義と実装計画 | 流し方 |
| --- | --- |
| 工程「実装」に `per_unit` が無い | `impl` を 1 回 |
| `per_unit` があり、単位のファイルがある | 単位のファイルを読む |
| `per_unit` があり、単位の欄があって単位のファイルが無い | #4369 の表の経路（表から読み、並びの順に 1 つずつ流す） |
| `per_unit` があり、単位の欄もファイルも無い | `impl` を 1 回 |

### 工程の出力の失敗の後の開始

全ステップが済んだ後の工程の出力の検査で失敗した工程を `ndf progress retry` と `next` で始め直すと、`folding.start_progress` が
保存したステップの結果から工程の出力を組み、工程の出力の規約で検証する。通れば工程の開始の事象の payload に `keep_steps` を
書き、ステップを流し直さずに工程の完了と出力だけを足す。通らなければ先頭のステップからやり直す。NDF を直前の版へ戻した間に
出力の検査で失敗したスプリントも、承認ゲートの回答とステップの記録を失わずに続く。

## データ・設定

| 置き場所 | 中身 |
| --- | --- |
| `issues/issue-<番号の並び>-plan.units.json` | 単位のファイル（上の「単位のファイル」） |
| `.ndf/project.json` の `workflow.review_units` | `{"target_lines", "max_lines"}`（1 以上の整数。どちらも任意）。片方だけ書けばもう片方は既定。`target_lines` が `max_lines` 以上なら `invalid`。スキーマは `project-workflow.schema.json` と `ndf-settings/project.schema.json` |
| `contracts/limits/review-units.target-lines.json`・`review-units.max-lines.json` | 既定の 400 と 1,000。読み手は `ndf.core.plan.units_files` |
| 文脈（`context.schema.json`） | `plan_omitted`（1 以上の整数の配列）・`reviewed`・`design_units`（object か null） |
| 承認の回答の事象の payload | `design_target`（承認の記録） |
| 工程の作業の保存先 | `design-sync.json`（反映のコミット）、単位ごとの `queue.json`（`{"pr", "resent", "queued_at"}`）、`units/ingest.json`（反映待ち）、`units/guard/*.json`（起動の記録） |
| 環境変数 | `NDF_STAGE_INPUT`（`check` の入力）、`NDF_MACHINE_ID`（`sync` の ID を省いたときと工程のスクリプトのステップへ渡す値）、`NDF_UNIT_FILE`（レビューが読む指示） |

実装計画の 2 つの表は `render_tables` が作る。「レビューの単位」の列は単位・含むタスク（`Task 1・2` の形）・満たす受け入れ
条件・見込みの差分の行数・実行順・先に要る単位（`名前（理由）`、別のファイルは `名前（#<課題>。理由）`）・マージの順・実際の
行数（`units[].actual_lines` だけから作る）である。「並列と直列」は実行順の昇順に、その実行順の単位、依存が無く触るファイルが
重ならないので並列に流れる単位、直列に残す依存ごとの理由を書く。セクションが無ければ「タスク分解」の後に足す。

## 外部連携

| 相手 | 使い方 |
| --- | --- |
| GitHub GraphQL | 単位の PR のマージキューの状態（`GitHub.pulls(rest_fallback=False)`）、課題の本文の一括読み取り（受け入れ条件の数） |
| GitHub REST・`gh` | 設計 PR の URL・HEAD・マージ先・衝突の有無（`ndf ci watch`・`ndf ci merge`） |
| git | 記録の HEAD のコミットの読み取り（`git ls-tree`・`git show`）、反映の取得と push（照合した URL） |

## エラー処理

| 場所 | 失敗 | 扱い（停止理由の種類） |
| --- | --- | --- |
| `units_files.load` | JSON でない・スキーマに合わない・パスがディレクトリかシンボリックリンク | `invalid`。ファイル名と行かタスクの `id` |
| `units_files.limits_of` | `target_lines` が `max_lines` 以上 | `invalid` |
| `ndf plan units check` | 欠落・番号の重なり・タスクの集合の違い・表の食い違い・違反 | `invalid` |
| 同 | 課題の本文を読めない | GitHub の失敗の分類のまま |
| `design-pr-review` | `outputs.reviewed` が無いか null | `approval_stale`。`retry` の後はレビューから流れる |
| `docs-ci` | 閉じた PR | `precondition`。レビューから流し直さない |
| 同 | HEAD かマージ先がレビューと違う | `approval_stale`。レビューから流し直す |
| 同 | 必須のチェックの失敗 | 工程を止める |
| `design-merge-approved` | 未マージで head か base が承認と違う | `approval_stale`。レビューから流し直す |
| 同 | マージ済みで head か base が承認と違う | `refused`。流し直さない（#4420 の条件 2） |
| `prepare` | 承認の記録が無い・照合の違い・単位の違反・担当タスクの見出しが 0 件か 2 件以上 | `precondition`・`refused`・`invalid` |
| `units_flow` | プランのスレッドの例外 | その単位の失敗（`invoke.plan_failure` の分類） |
| 同 | 反映（`units_invoke.advance`）の取得か ff の失敗 | `precondition` |
| `sync_approved` | 承認の記録が無い・未マージ・未コミットの変更・マージの途中・push の拒否 | `precondition` |
| 同 | 送り先の違い・head か base の違い・コミットの中身が承認と違う・手元だけの別のコミット | `refused` |
| 同 | スプリント側の変更との競合 | `base_conflict`。ファイル名 |
| `guard` | 照合の違い | `refused` |

## セキュリティ

- 反映の push は照合した URL にだけ送り、取得もその URL から読む。照合の後に git の設定を読み直さない
- 認証情報を含む push の URL は止め、理由に `git remote set-url --push <remote> https://github.com/<所有者>/<リポジトリ>.git` と credential helper（`gh auth setup-git`）か ssh の鍵での認証を書く。理由の文に URL は出さない
- 送り先の照合が見るのは git に渡す URL までである。ssh の設定の `HostName`、`core.sshCommand`、プロキシ、GitHub のリポジトリ改名の転送、照合の後に利用者が git の設定を書き換えることは防がない
- 設計 PR の直接のマージで、宛先の照合とマージの要求の間に宛先を変える隙間は防がない（GitHub がマージの条件にできるのは HEAD だけである）。キュー経由のマージは、投入の後に PR を読み直して宛先が変わっていればキューから外す
- NDF 自身の状態の保存先の書き換えは防がない。テンプレートを使わずにプランの JSON を一から書くことも `guard` は防がない

## 運用

- 計画の担当は、実装計画と単位のファイルを書いて `ndf plan units render --issue N... [--omitted N]...` を打ち、通るまで直してコミットする。省いた課題の番号は工程の出力 `plan_omitted` に返す（無ければ空の配列）。手順は `implementation-plan` の SKILL.md にある
- 承認資料には `check` の `items` と `warnings` から作る単位の表と、省いた課題（行数は確かめていない）を載せる。「マージの順」は同時に準備ができた単位を選ぶ順で、実際にマージされる順は準備ができた順である
- supervisor は工程「実装」を `ndf progress units run <ID>` で流し、`ndf progress finish` は打たない。`doc_prs: base` では、先に `ndf progress units sync` で反映する。実行計画の実装の行は `check` の `items` から置く
- 承認の後に分け方を直すには、承認を取り直す。承認の後の単位のファイルは、実際の行数の追記を除いて書き換えない
- push の URL が認証情報を含む形（CI や devcontainer の `x-access-token`）、ssh の別名（`git@github-work:`）や `ssh.github.com`、2 つ以上、`insteadOf`・`pushInsteadOf` がもう一度当たる設定では、`design-sync` が止まる
- `workflow.launch.review` でレビューの起動を差し替えたプロジェクトは、起動が `--follow-base`・`--findings` を受けて `outputs.reviewed` を返すまで、`standard`・`legacy-refactor` のドキュメントレビューで止まる。設定を削って既定の起動に戻してもよい
- この仕様を含む版から 11.0.52 へ戻すと、この仕様の後に作ったスプリントは 11.0.52 では進めない（工程「計画」の `optional_outputs` と `plan_omitted`・`reviewed`・`design_units` を 11.0.52 が拒む）。戻す前に対象のスプリントを終えるか、戻している間は対象のスプリントに `ndf progress next` と `retry` を打たない。失敗が記録された場合は、この仕様を含む版に戻して `ndf progress retry <ID> <工程> --reason <理由>`、`ndf progress next <ID>` の順に打つ

## テスト観点

| 観点 | 縛る振る舞い |
| --- | --- |
| 工程の並び（受け入れ条件 1・4、#4420 の条件 1・2） | `standard`・`legacy-refactor` で「計画」が詳細設計の後・再構成の前にあり、設計承認ゲートがドキュメントレビューに 1 つだけある。マージは承認した HEAD で承認の後に行い、マージの後に詳細設計・再構成・ドキュメントレビューのレビューは流れない。ほかのモードの流れるステップは変わらない。`documentation` のドキュメントレビューは必須の入力が `worktree`・`branch` だけで、出力に `mvv_gate` が無い（`tests/progress/test_definition.py`） |
| 実行順と表（受け入れ条件 2・I2） | `render` が実行順・先に要る単位・マージの順と並列と直列の理由を書き、2 回打って同じになる。理由の無い依存は止まる。`check --docs` は手で直した表を落とす |
| 機械が読む形（受け入れ条件 3） | `check` の結果が単位・実行順・触るファイル・受け入れ条件・担当タスクと所属の課題を持つ |
| 並列の起動（受け入れ条件 3） | 依存の無い単位を上限の本数まで同時に流し、枠が空けば始める。先に要る単位をマージした単位は、依存していない単位の実行中でも始める |
| マージ（受け入れ条件 3） | 終わった単位は番号が先の単位の実行中でもマージする。要求は 1 度に 1 つで、キューの待ちの後に次を送る。同時の準備はマージの順で選ぶ |
| キューの待ち（受け入れ条件 3） | キューでマージされたら後の単位を始める。GraphQL で 100 件ごとに 1 回読み、REST へ読み替えない。キューから外れたときだけ 1 回打ち直し、取得できなければ待つ。上限は打ち直しをまたいで数え、上限を超えた PR が残る間は補った単位を始めない。反映待ちの期限は `merged_at` から数え続ける。時計と眠りは差し替える |
| 計画を省く課題（受け入れ条件 4） | 承認が要らず欄もファイルも無ければ `impl` を 1 回。承認が要るスプリントは全部の課題が省いても課題ごとの単位を流す。欄の無い課題が混ざれば課題 1 つの 1 単位になる |
| 上限と案（受け入れ条件 5・6・I4） | 上限を超える単位で停止、目安を超える単位で警告し、案を返す。案は依存の順で上限を超えない。設定が既定より先に効き、片方だけなら残りは既定、目安が上限以上なら止まる。承認の後に設定の上限を下げても承認した単位は始められる |
| 実例の大きさ（受け入れ条件 7） | 400・401・1,000・1,001 行と、#3698・#3247 の 16,757 行・24,008 行の単位で、上限を超えれば停止し、400 行以下では警告も案も出ない（`tests/core/plan/test_units_decide.py`） |
| #3672 の分け方（受け入れ条件 8） | #3672 の詳細設計の「ファイル配置」の表から作った fixture（`tests/core/plan/fixtures/units/issue-3672.units.json`。4 群に分け、行数は #3698 の同じパスの追加と削除の和）を 1 単位にすると停止し、案が上限に収まる複数の単位になり、コントラクト → 読む部品と解析 → 読み手の付け替え → 削除とテストの移し替えの順になる |
| 規則（I1・I3） | U1〜U4 の違反でそれぞれの番号を返す。別のファイルの同じ `T1` と、同じ単位の中のタスクの依存は通る |
| 承認との照合（I5） | 承認の後に単位のファイルを足す・消す・改名する・読み込むファイルの中身を変える・扱い・統合先・省いた課題を変えると始まらない。読み込まない既存のファイルの変更と、実際の行数だけの追記では始まる。記録が無ければ `units run` でも始まらない。指示のファイルは承認した本文を持つ。手で組んだプランは課題か指示か宛先が違えば `guard` で止まる |
| レビューと承認の対象（I7） | HEAD かマージ先がレビューと違えば cross-review からやり直す。宛先が変われば新しい宛先との全差分を読む。記録と違えば資料を出さず、回答を確定せず、マージしない。`design-merge-approved` はマージ済みの PR も照合する。`design-merge` は承認の引数を求めない |
| 受け渡し（決定 13） | 値は同じ工程の済んだステップから渡り、保存先に受け渡しのファイルを作らない。`reviewed` が決まらない起動は前の値を使わず止まる |
| 欠落（`check --docs`） | 省いていない課題の単位のファイルが 1 件でも無ければ止まる。省いた課題と「マージする」「閉じる」では止まらない。片側だけのタスクと番号の重なりで止まる |
| 送り先（I8） | 別のリポジトリ・別ホストの同じ名前（`notgithub.com`・`github.com.example.com`）・解析できない形・認証情報・2 つ以上の URL・もう一度書き換わる設定・別のブランチ・手元だけの別のコミットのどれでも、コミットも push も起きない。引数は照合した URL で token を含まない。読み取り用と書き込み用の URL が違っても、送り先に届けば完了にする。偽の ssh（`GIT_SSH_COMMAND`）で受ける手元の bare リポジトリの ref で確かめる（`tests/progress/test_units_sync.py`・`tests/adapters/test_git.py`） |
| `doc_prs: base` | 回答が無い・変更要求の後・未マージでは反映しない。スプリント側の追記と未コミットの編集を残して止まる。反映済みの打ち直しは何もしない。push の失敗の後はリモートに届くまで完了にしない |
| `units run`（決定 12） | 失敗の後と回答の待ちの間は起動しない。回答の待ちは `next` に引き継がれる。起動マーカーがある間と `when` が偽のときも起動しない。完了の後の打ち直しは初回と同じ結果と警告を返す。`--cwd` の後続コマンドをそのまま打てる |
| 失敗と利用上限（I6） | その単位だけの失敗では依存する単位だけを始めず、ほかは流してマージする。`usage_limit` の後は新しい単位を始めず、起動済みの結果を保存する。打ち直しはマージ済みを飛ばす |
| 古い定義（決定 10） | 新しい定義で欄があるのにファイルが無ければ始まらない。古い定義は `per_unit` が無ければ `impl` を 1 回、あれば表の経路で流れる |

## 関連リンク

- 要求と受け入れ条件: [#3702](https://github.com/devbasex/ai-plugins/issues/3702)。実装は sprint PR [#4793](https://github.com/devbasex/ai-plugins/pull/4793)
- 決定の記録: [ndf-review-units-file-and-design-gate-decisions.md](ndf-review-units-file-and-design-gate-decisions.md)
- 単位を 1 つずつ流す処理: [ndf-implement-stage-review-units.md](ndf-implement-stage-review-units.md)（#4369）
- レビューの単位とリファクタリングの時機: [ndf-review-units-and-refactoring-timing.md](ndf-review-units-and-refactoring-timing.md)
- 設計 PR の本文と承認ゲート: [#4420](https://github.com/devbasex/ai-plugins/issues/4420)
- 手順書: `plugins/ndf/skills/implementation-plan/SKILL.md`・`plugins/ndf/skills/design/SKILL.md`・`plugins/ndf/skills/development-workflow/references/agent-layers.md`
