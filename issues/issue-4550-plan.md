# #4550: 開発計画の名前と形を揃え、耐久ワークフローが 2 つの計画から作業を組む

## 関連リンク

- 要求仕様: [issue-4550-requirements.md](./issue-4550-requirements.md)（正は #4550 の本文）。受け入れ条件は番号で指す
- 設計書: [issue-4550-design.md](./issue-4550-design.md)
- 詳細設計書: [issue-4550-design-detail.md](./issue-4550-design-detail.md)
- モード: `standard`（計画の JSON の形・コマンド・保存する事象を足して変える機能追加）

## 着手の前提

実装は [#4050](https://github.com/devbasex/ai-plugins/issues/4050) と [#3702](https://github.com/devbasex/ai-plugins/issues/3702) の実装が main に入ってから始める（設計書の決定 10）。同じ耐久ワークフロー・工程の定義・単位の流しを変えるので、先に始めると同じ箇所を 2 度作り直すためである。

2026-11-28 の状態は次のとおりで、**どちらも main に無い**。

| 作業 | 課題の状態 | main にあるもの | 実装の状態 |
| --- | --- | --- | --- |
| #3702 | クローズ（2026-11-27） | 設計と確定仕様への参照。`origin/main`（`cf4e3ee1d`）に `units_flow.py` などの実装は無い | ブランチ `sprint/3702-plan-in-design-pr`（`d874972fe`）にあり、main へ未マージ。開いた PR が 2 本（[#4768](https://github.com/devbasex/ai-plugins/pull/4768) の単位の実装、[#4778](https://github.com/devbasex/ai-plugins/pull/4778) の設計）。工程「計画」を設計のフェーズへ移す工程の定義（`plan-design`）は、この時点のブランチに無い |
| #4050 | オープン | 設計だけ（`issues/issue-4050-*.md`） | 実装のブランチは無い。一部の範囲は #4210・#4211 へ分けてある |

課題 #3702 はクローズされているので、**課題の状態では前提を満たしたと判定しない。** 次の 2 つがそろったら着手する。

1. `git cat-file -e origin/main:plugins/ndf/src/ndf/progress/units_flow.py` が通り、`plugins/ndf/contracts/workflow/stages/plan-design.json` が main にある（#3702）
2. `grep -n "def implementation_wait\|def begin_implementation\|def hold_phases" plugins/ndf/src/ndf/progress/lane/*.py` が main で 3 件当たる（#4050）

そろった時点で、詳細設計書の「前提にしたコード」の範囲を読み直し、関数の形が違えば詳細設計を直してから Task 1 を始める。下の行数は 2026-11-28 の #3702 のブランチの値なので、測り直す。

進め方の前提は次の 2 つである。

- このスプリント自体は、今の NDF の流し方で進める。開発計画の新しい仕組みは、`ndf progress new` が `sprint_plan_rule` を書く Task 19 まで働かない
- このスプリントのステートマシンは #3702 より前の定義で作ってあるので、単位は下の「レビューの単位」の表から読まれる。#3702 の後の定義で流し直すことになれば、単位のファイル（`issue-4550-plan.units.json`）を足す

## 修正対象

詳細設計書の「地図」からコピーする。ファイルごとの関数は詳細設計書にある。

| ファイル（`plugins/ndf/` から） | 変える中身 |
| --- | --- |
| `contracts/workflow/sprint-plan.schema.json`（新設）・`parallel-plan.schema.json` | 2 つの計画の形 |
| `contracts/workflow/progress.json`・`progress.schema.json`・`ndf.schema.json`・`context.schema.json`・`stages/*.json` | 事象の種類、`work_kind`、出力のキー |
| `contracts/limits/sprint-run.works.json`・`sprint-run.poll.json`（新設） | 上限と読み直しの間隔 |
| `contracts/templates/parts/steps.json`・`core/route` の描画 | push・PR の作成・マージ・承認の証跡の投稿の部品に操作の種類の欄 `send` を足し、作業の子のプランを組むときだけ送信の包みを付ける |
| `contracts/schemas/io/{progress,lanes}.{args,result}.schema.json`・`docs/contracts/commands.md` | コマンドの規約（生成するものは生成し直す） |
| `src/ndf/progress/plan_doc.py`（新設） | 検査と描画 |
| `src/ndf/progress/works/{__init__,decide,run,cli}.py`（新設） | 判定・耐久ワークフロー・サブコマンド |
| `src/ndf/progress/units_gather.py`（新設） | 実装の集約 |
| `src/ndf/progress/{diffs,units_prepare,run_step}.py`（新設） | プレリファクタリングで移す関数の保存先 |
| `src/ndf/progress/plan/{__init__,cli}.py`・`lane/{__init__,fold,types,rules,liveness}.py` | 並列開発計画 |
| `src/ndf/progress/{run,command,stages,definition,records}.py` | 工程を流す仕組み |
| `src/ndf/progress/{units_invoke,plan_runs,units_guard,units_cli,units_sync,design_record}.py`・`src/ndf/core/plan/cli.py` | 単位の流しと承認の照合 |
| `src/ndf/progress/gate/{answering,asking,entry}.py` | 承認ゲートとレーンの接続 |
| `src/ndf/domains/hooks/guards/{full_test,stop_wait}.py`・`domains/worktree/mainlock.py`・`contracts/domains/*.json`・`contracts/schemas/ndf-settings/pace.schema.json`・`docs/contracts/{env,ndf-settings}.md` | 呼び名の文 |
| `skills/**`（設計書の「設計の結果」の一覧） | 手順書の呼び名と流し方 |
| `docs/glossary/glossary.json` と生成する用語集 | 用語の追加と廃止 |
| `tests/progress/`・`tests/core/plan/` | 各タスクのテスト |

設計書の一覧に無いファイルもある（`units_cli.py`・`gate/entry.py`・`plan_runs.py`・`parts/steps.json`・`units_gather.py` など新設のモジュール）。足す理由は、詳細設計書の「設計書との食い違い」にある。

## タスク分解

最初の 3 つはプレリファクタリング（振る舞いを変えない移動）で、後はコードが働き始める順でなく、依存される順に積む。**Task 19 まで、新しいスプリントは今の流し方のまま**にする。どの単位をスプリントブランチへマージした時点でも、今の流れが壊れないようにするためである。

### Task 1: 差分の分類と `gathered` の関数を `command.py` から分ける

- **対象ファイル:** `progress/command.py`、`progress/diffs.py`（新設）、呼び出し元の import
- **変更内容:** `diff_kinds` から `gathered_commit` までの差分の関数を移す。振る舞いと名前は変えない。足す理由: `command.py` は安全網の 1,000 行に達していて、Task 9・15 の変更が入らない
- **満たす受け入れ条件:** 無し
- **進め方:** 今のテストが通る状態で移す。テストの差分は import だけにする

### Task 2: 開始前の確かめを `units_invoke.py` から分ける

- **対象ファイル:** `progress/units_invoke.py`、`progress/units_prepare.py`（新設）
- **変更内容:** `prepare` とそれだけが使う関数を移す。`units_invoke.prepare` の呼び方は保つ
- **満たす受け入れ条件:** 無し
- **進め方:** Task 1 と同じ

### Task 3: ステップの実行の補助を `run.py` から分ける

- **対象ファイル:** `progress/run.py`、`progress/run_step.py`（新設）
- **変更内容:** 読み手役のステップの引数・入力の組み立てと `sprint_plan` を移す
- **満たす受け入れ条件:** 無し
- **進め方:** Task 1 と同じ

### Task 4: スプリント実行計画の形と検査

- **対象ファイル:** `sprint-plan.schema.json`、`plan_doc.py`
- **変更内容:** スキーマと `sprint_doc_errors`・`sprint_context_errors`・`PlanContext`
- **満たす受け入れ条件:** 3・6
- **進め方:** 設計書の例の JSON が通るテストと、I1〜I4・I9〜I12 を 1 つずつ落とすテスト → 実装

### Task 5: 計画の描画

- **対象ファイル:** `plan_doc.py`
- **変更内容:** `of_sprint`・`of_lanes`・`render`
- **満たす受け入れ条件:** 2・3
- **進め方:** 2 つの計画の見出しと列が揃い、2 回描いて同じになるテスト → 実装

### Task 6: 並列開発計画の形と理由の保存

- **対象ファイル:** `parallel-plan.schema.json`、`plan/__init__.py`、`lane/{__init__,fold,types}.py`、`progress.json`・`progress.schema.json`
- **変更内容:** `version` 2、理由と `after_reasons`・`plan_reason`・`plan_reason_after`、事象 `row_reasoned`
- **満たす受け入れ条件:** 3・8
- **進め方:** 今の `test_lane.py`・`test_plan.py` を `version` 2 の入力にそろえる退行テストを最初に直す。旧い事象がそのまま畳めるテストを足す → 実装

### Task 7: 並列開発計画のコマンド

- **対象ファイル:** `plan/{cli,__init__}.py`、`lanes` の入出力のスキーマ、`commands.md`
- **変更内容:** `lanes show`・`render`・`row reason`、`set --after <先> <理由>`、`start` の再開の判定、`status` の待つ依存先
- **満たす受け入れ条件:** 2・8
- **進め方:** 失敗するテスト → 実装

### Task 8: 工程の作業の種類と出力

- **対象ファイル:** `stages/*.json`、`ndf.schema.json`、`context.schema.json`、`stages.py`、`definition.py`
- **変更内容:** `work_kind`、`work_kinds`、出力のキー
- **満たす受け入れ条件:** 4
- **進め方:** 5 つのモードで種類の表が設計書と合うテスト → 実装

### Task 9: `plan set`・`show`・`render` と `plan_set`

- **対象ファイル:** `works/{__init__,cli}.py`、`gate/entry.py`、`progress.json`
- **変更内容:** `set_plan`・`current_plan`・`PlanContext` の組み立て・サブコマンド
- **満たす受け入れ条件:** 2・6
- **進め方:** 失敗するテスト → 実装

### Task 10: 次の作業を決める関数

- **対象ファイル:** `works/decide.py`、`contracts/limits/sprint-run.*.json`
- **変更内容:** `decide`・`dependency`・`effective_limit`・`changed_upstreams`・`next_interval`
- **満たす受け入れ条件:** 4・5・7
- **進め方:** 詳細設計書の「処理の手順」の表を 1 行ずつテストにする → 実装

### Task 11: 子の作成と子を流す内部の関数

- **対象ファイル:** `works/__init__.py`、`run.py`、`records.py`、`units_cli.py`
- **変更内容:** `child_definition`・`create_child`・`claim_start`・`claim_resume`・`parent_of`、`drive_child`、起動のマーカーの受け付け、公開のコマンドが子を断る、子は進捗記録を書かない
- **満たす受け入れ条件:** 4・7
- **進め方:** 偽の起動で、公開の `next`・`work`・`units run` が子を流さないテストから

### Task 12: 耐久ワークフロー

- **対象ファイル:** `works/{__init__,run,cli}.py`、`progress.json`、`store.py`（`read_events_many`）
- **変更内容:** `read_state`・`works_workflow`・`advance`・`ensure`・`detach`・`wait_works`・合図、`works_running`・`works_idle`・`works_closed`・`work_*` の事象、`claim_close`
- **満たす受け入れ条件:** 4・5・7
- **進め方:** 時計と起動を偽物にし、抜ける直前の回答と落ちた後の起動し直しのテストから

### Task 13: 中止と送信の排他

- **対象ファイル:** `works/{__init__,cli}.py`、`command.py`、`parts/steps.json`、`core/route` の描画、`plan_runs.py`（`send_prefix`）、`merge` を打つテンプレート、`units_invoke.py`・`units_sync.py` の送信箇所
- **変更内容:** `sending`・`op_start`・`settle_ops`・`ndf progress send`・`cancel_requested`
- **満たす受け入れ条件:** 7
- **進め方:** 送信を偽物にし、受理の後に送らないテストから。レビューの単位の `impl`（`unit_template()` を通る経路）の push・PR の作成も、包まれて受理の後に送らないことを確かめる。設計のマージの `approve-gate`・`reject-gate`・`approve-merge`・`reject-merge` も、受理の後は証跡を投稿しないことを確かめる

### Task 14: 単位の流しの子対応と計画の要否

- **対象ファイル:** `units_prepare.py`・`units_invoke.py`・`plan_runs.py`・`run.py`・`run_view.py`
- **変更内容:** `needs_plan`・`fetched`・`works_child`、送る SHA の固定、子は単位の PR まで（`operation` で単位の定義が無い直接の経路は例外で、子の `impl` が今のとおりスプリントの PR を開き、出力に `units_landed` を持たない）、単位の同時実行のスロットの共有
- **満たす受け入れ条件:** 4・9
- **進め方:** 今の単位の経路の退行テスト → 要否の表の 4 行のテスト → `operation` の直接の経路では子がスプリントの PR を開くテスト → 実装

### Task 15: 分け方の承認の照合と起動の確かめ

- **対象ファイル:** `works/__init__.py`、`units_guard.py`、`units_sync.py`、`design_record.py`、`core/plan/cli.py`
- **変更内容:** `approvals_for`・`check_work_start`・`Launch`・`_guard_by_parent`、`standing_answer`（巻き戻した承認を `approved_of`・`approval_seq_of` が返さない）、`sprint_worktree`・`sprint_branch`
- **満たす受け入れ条件:** 6・8
- **進め方:** 更新の前の形の起動の記録で再開できる退行テストから

### Task 16: 親の区間と実装の集約

- **対象ファイル:** `run.py`・`command.py`・`diffs.py`（`commit_diff_kinds`）・`units_gather.py`・`units_invoke.py`・`ci_cli.py`（`metrics.method`）
- **変更内容:** `Action.WORKS`・`Action.AGGREGATE`（区間を閉じた後も工程「実装」は実行中で、集約の後に終了にする）・`Env.works`・`wait --after`・`--timeout 0` の区分・`show` の作業、`aggregate`・`gathered_floor`
- **満たす受け入れ条件:** 5・9
- **進め方:** `gathered` の位置のテスト（境目の 4 種類）と、区間を閉じただけでは工程「実装」が終了にならず、次の `next` が集約を打つテスト → 実装

### Task 17: 依存の受け渡し・やり直し・取り込み待ち・#4050 の待ち

- **対象ファイル:** `works/{__init__,run}.py`、`lane/__init__.py`（`implementation_released`）
- **変更内容:** `upstream_designs`・`rereview`・`merged_into_sprint`・`HoldImplementation`
- **満たす受け入れ条件:** 4・6
- **進め方:** git と排他を偽物にしたテスト → 実装

### Task 18: 承認ゲート・課題を外す回答・レーンの質問・計画のコメント

- **対象ファイル:** `gate/{answering,asking}.py`、`records.py`、`stages/{plan-to-spec,deploy}.json`
- **変更内容:** 子から親を 2 回辿る、`design_question`・`_parent_drops`、`publish_plan`・`last_merged_pr`
- **満たす受け入れ条件:** 5・7・10
- **進め方:** 失敗するテスト → 実装

### Task 19: 切り替えと呼び名と手順書

- **対象ファイル:** `command.py`（`sprint_plan_rule`）、呼び名を持つコードと規約、`skills/**`、`docs/glossary*`
- **変更内容:** `ndf progress new` が `sprint_plan_rule` を書く。呼び名を入れ替え、`execution-plan.md` を `sprint-plan.md` に改名し、手で表を書いて起動する手順を消す
- **満たす受け入れ条件:** 1・5・9
- **進め方:** `sprint_plan_rule` の無い古いスプリントが今のとおり進むテスト → 実装。呼び名は受け入れ条件 1 の `git grep` の当たりを読んで確かめる。手順書の文言を照合するテストは書かない

## レビューの単位

見込みは追加と削除の和で、テストを含み、`contracts/schemas/io/` の生成するスキーマと `docs/glossary.md` などの生成する文書を含まない。合計は約 9,200 行で、1,000 行を超える単位は無い。400 行を超える単位の例は次のとおりである。移動の差分が 2 倍に数えられる Task 2、状態の組み合わせのテストが大きい Task 10・12・15、呼び名を 40 ほどのファイルで入れ替える Task 19。目安を超える単位をさらに分けないのは、分けると片方だけでは呼び出し元の無い関数が残り、単独で読めなくなるためである。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- |
| 差分の関数の分割 | Task 1 | 無し | 520 | 1 |  |
| 開始前の確かめの分割 | Task 2 | 無し | 700 | 2 |  |
| ステップ実行の分割 | Task 3 | 無し | 250 | 3 |  |
| スプリント実行計画の検査 | Task 4 | 4550:3・4550:6 | 400 | 4 |  |
| 計画の描画 | Task 5 | 4550:2・4550:3 | 300 | 5 |  |
| 並列開発計画の形 | Task 6 | 4550:3・4550:8 | 450 | 6 |  |
| 並列開発計画のコマンド | Task 7 | 4550:2・4550:8 | 450 | 7 |  |
| 工程の作業の種類 | Task 8 | 4550:4 | 250 | 8 |  |
| 計画を渡すコマンド | Task 9 | 4550:2・4550:6 | 350 | 9 |  |
| 次の作業の判定 | Task 10 | 4550:4・4550:5・4550:7 | 700 | 10 |  |
| 子の作成と起動 | Task 11 | 4550:4・4550:7 | 500 | 11 |  |
| 耐久ワークフロー | Task 12 | 4550:4・4550:5・4550:7 | 800 | 12 |  |
| 中止と送信の排他 | Task 13 | 4550:7 | 450 | 13 |  |
| 単位の流しと計画の要否 | Task 14 | 4550:4・4550:9 | 450 | 14 |  |
| 承認の照合 | Task 15 | 4550:6・4550:8 | 700 | 15 |  |
| 区間の委譲と実装の集約 | Task 16 | 4550:5・4550:9 | 600 | 16 |  |
| 依存の受け渡しと待ち | Task 17 | 4550:4・4550:6 | 550 | 17 |  |
| 承認ゲートと計画のコメント | Task 18 | 4550:5・4550:7・4550:10 | 600 | 18 |  |
| 切り替えと手順書 | Task 19 | 4550:1・4550:5・4550:9 | 700 | 19 |  |

実行順をすべて別の値にするのは、隣り合う単位が `run.py`・`works/__init__.py`・`plan_doc.py`・`progress.json` を重ねて触るためである。

非機能の条件（待つ理由を読める・移行）は番号が無いので、Task 6・7・16・19 のテストで確かめ、完了判定で要求仕様の「非機能の条件」の表と突き合わせる。

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | `progress/command.py`・`progress/units_invoke.py`・`progress/run.py` を責務で分ける（Task 1〜3） | 2026-11-28 の #3702 のブランチで順に 999 行・989 行・996 行あり、安全網の 1,000 行に当たるので、足す変更が検査を通らない。テストは順に 116 件・47 件・92 件（ファイル名が対象で始まるテストの関数の数）あり、移動を確かめられる |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `plan/run.py` と `works/run.py` の読み直し・起動の同じ形、`lane` と `works` の排他の置き方、`plan_doc.py` の検査と描画の分割 | 2 つの耐久ワークフローを別の単位で作るので、重なりは単位をまたぐ |

プレリファクタリングは、別の課題として先に通さず、このスプリントの先頭の 3 単位にする。分ける境目が #3702 の実装の後の行数で決まり、#3702 が main に入るまで切れないためである。単位ごとの PR になるので、振る舞いを変えない差分は機能の差分と混ざらない。

## リスクと対処

| リスク | 対処 |
| --- | --- |
| #3702・#4050 の実装が、読んだ形と違って main に入る | 着手の前提の 2 つを確かめた後、詳細設計書の「前提にしたコード」を読み直してから始める |
| 行数の上限に、分割の後も当たる | 新しい処理は新しいモジュールに置く。関数は 60 行まで（`rules.json` の NDF701） |
| 途中の単位のマージで、今のスプリントや並列開発計画が壊れる | スプリントの新しい流し方は Task 19 の `sprint_plan_rule` まで働かない。並列の計画の `version` 2（Task 6）はスプリントブランチの中だけで先に入るので、main へのリリースはスプリント全体で 1 回にする |
| 子の `claude` の起動が増え、利用上限やメモリに当たる | 同時実行数の既定を 3 にし、重い起動のスロットで守る。増分はリリースの後に測る（設計書の「未確認のまま残ること」） |
| 利用者の判断が残る点が、実装の途中で今の設計と違う形に決まる | 下の表の単位を始める前に確かめる |

利用者がまだ決めていない点は、詳細設計書の「利用者の判断が残る点」の 7 件である。今の設計のまま計画しているので、決まる形で変わる単位は次のとおりである。

| 点 | 影響する単位 |
| --- | --- |
| 起動の確かめの照合の範囲 | 承認の照合 |
| `--drop` の人の確認 | 承認ゲートと計画のコメント |
| 中止と本番操作 | 中止と送信の排他 |
| 子の再開の承認の再検証 | 子の作成と起動 |
| 公開の場への自動投稿 | 承認ゲートと計画のコメント |
| 設計の承認を尋ねる時機 | 次の作業の判定・承認ゲートと計画のコメント |
| 実装の作業が 1 つのときの単位の PR | 子の作成と起動・単位の流しと計画の要否 |

## 切り戻し手順

- リリースの前は、単位の PR ごとに revert できる。スプリントの PR をマージする前なら main は変わらない
- リリースの後は、直しを含む PATCH で戻す。保存した事象は追記だけで、表の形のバージョンは変えない
- 新しいバージョンで作ったスプリントと並列開発計画は、新しい事象の種類を持つ。古いバージョンの NDF へ戻したときの読み方は確かめていないので、戻す前に新しい流し方のスプリントを終えるか中止する
- `version` 2 で書いた並列の計画の JSON ファイルは、古いバージョンの `init` が受けない

## 完了の定義

- [ ] 受け入れ条件 1〜10 と非機能の条件 2 件をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] 次の 4 つが通る
  - `uv run --frozen --project . --all-extras pytest plugins/ndf/tests -q -n 4`
  - `ndf check`
  - `ndf records glossary render --check`
  - `ndf records glossary meanings`
- [ ] 要求仕様の「リリース後の確認の計画」の 3 条件を、配ったバージョンで確かめる
