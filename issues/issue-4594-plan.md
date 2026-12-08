# 実装の工程: ユニットの PR が Draft のままでも、レビューと CI が済めば工程が Draft を外してマージする実装計画（#4594）

受け入れ条件のハッシュ値: #4594=a97d18e119b4

## 関連リンク

- 要求仕様: [issue-4594-requirements.md](./issue-4594-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/4594 ）。受け入れ条件は `4594:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-4594-design.md](./issue-4594-design.md)、詳細設計書: [issue-4594-design-detail.md](./issue-4594-design-detail.md)
- モード: `standard`。`ndf ci merge` に引数 `--ready` と停止理由 `checks_pending` が増え、スプリントの課題が 6 件あるため

## 修正対象

詳細設計書の「モジュールマップ」と構成要素ごとの関数の仕様から転記する。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/adapters/github_pulls.py` | `Pull` に `draft`・`node_id` を足し、`from_rest`（`draft`・`node_id`）と `from_graphql`（`isDraft`・`id`）で読む。`PULL_FIELDS` に `isDraft id` を足す |
| `plugins/ndf/src/ndf/adapters/github_merge.py` | `MergeOutcome` に `merge_state`・`base_ref` を足す。`ReadyMark`・`RollupRun`・`Rollup`・`ready_mark_of`・`rollup_runs_of`・`ready_at_of`、問い合わせの文 `MARK_READY_MUTATION`・`REQUIRED_ROLLUP_QUERY`・`READY_EVENT_QUERY`、定数 `CHECKS_PENDING`・`ROLLUP_PAGES` を新設する |
| `plugins/ndf/src/ndf/adapters/github.py` | `GitHub.mark_ready`・`required_rollup`・`ready_event_at` を新設し、`_merge_with` が断られた後の `merge_state`・`base_ref` を `MergeOutcome` に入れる |
| `plugins/ndf/src/ndf/adapters/ci.py` | 名前ごとに選んだ実行そのものを返す関数を `latest` から分け（#3594 で直した後の規則のまま）、`_next_interval` を公開する |
| `plugins/ndf/src/ndf/ci_ready.py`（新設） | 回の保存先の証跡の確かめ `round_evidence`、解除の記録 `ReadyRecord`（`load`・`save`・`drop`）、Draft の解除 `mark`、解除の時刻の回復 `recover`、読み取りの失敗の分け方 `read_failure`、待ちの読み分け `sort_after_ready`（結果は `Sorted`）、記録を消す判定 `finish` |
| `plugins/ndf/src/ndf/ci_cli.py` | `_add_merge_options` に `--ready` と `--ready-budget` を足し、`_invalid_args` が 4 つの引数のそろいを確かめる。今の `_merge` の本体を `_merge_checked` へ移し、`_merge` は `--ready` があれば `ci_ready.finish` で包む。断られた後の読み分けと送り直しを `_after_refusal` に置く |
| `plugins/ndf/contracts/causes/checks_pending.json`（新設） | 停止理由 `checks_pending` の定義（`ci_pending.json` と同じ扱い） |
| `plugins/ndf/contracts/schemas/io/ci.args.schema.json` | `plugins/ndf/bin/ndf check --write-spec` で作り直す（手で直さない） |
| `plugins/ndf/src/ndf/progress/units_invoke.py` | `merge_unit` が `--ready <回の保存先>` と `--ready-budget <スプリントで有効な ci_budget の秒>` を渡す。`_start_unit` は、比較元の記録の無い前のバージョンの回で PR が Draft のときだけ、`review_base_blocks` でこれから起動するレビューの比較元を確かめ、前の回の PR の番号を書いた新しい回でレビューのステップから再開する。`merge_unit` は `checks_pending` で `MergeRetry` を上げる。`_start_unit` の中の `merge` が `MergeRetry` にも打ち直しの `Ticket` を付ける |
| `plugins/ndf/src/ndf/progress/units_flow.py` | マージだけを打ち直せる回の判定 `merge_only` を新設し、`resume_of` と `ci_ready.round_evidence` が使う。`merge_only` は比較元の記録を条件にしない。`RoundState` に `reviewed_base` を足し、前のバージョンの回を見分けられるようにする。`remerge` は `_start_unit` が先に読んだ PR の状態を受け取れるようにする。`MergeRetry` を新設し、`WAIT_KINDS` に `checks_pending` を足す。`_Flow.settle`・`poll`・`result` が、チェックの待ちと `retry_after` 付きの `infra_wait` を時刻で打ち直す。`RetryNote` を新設し、`remerge` が PR を読む前に打ち直しの時刻を確かめ、`MergeRetry` を `Unconfirmed` に包まない |
| `plugins/ndf/src/ndf/core/route/launch_scripts.py` | ユニットのレビューの起動 `UNIT_REVIEW` が、`--reviewed-pr-out` と並べて `--reviewed-base-out "$d/reviewed-base"` を足す |
| `plugins/ndf/src/ndf/domains/crossreview/cli_args.py`・`cli.py` | `ndf cross-review run` に `--reviewed-base-out` を足し、差分を取った起点を `branch <名前>` か `commit <SHA>` で、`--reviewed-out` より先に同じ書き方で書く。出力先を `_output_paths` に加え、重なりと `--findings` との重複を片付けの前に断る |
| `plugins/ndf/src/ndf/progress/units_queue.py` | `Board.add_pending`・`due_pending` を新設し、`waiting`・`_target` に打ち直しの時刻を含める。`State` に `draft` を足す（読み取りの回数は変わらない） |
| `plugins/ndf/skills/development-workflow/SKILL.md` | 「テストを CI に寄せる」の 4 から `pr-draft` を消し、ステップ `pr` の振る舞いと、マージの前に工程が Draft を外すことを書く |
| `plugins/ndf/tests/adapters/test_github_mark_ready.py`（新設） | `Pull` の読み方と adapter の問い合わせのテスト |
| `plugins/ndf/tests/adapters/test_ci_cli_merge_ready.py`（新設） | `ndf ci merge --ready` を `main` から呼ぶテスト（設計書のテスト設計の受け入れ条件 1〜4 の行） |
| `plugins/ndf/tests/progress/test_units_invoke_draft.py`（新設） | `merge_unit` と工程の待ちのテスト |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。生成物の `ci.args.schema.json` は数える（差分は数行）。

## タスク分解

分け方と順番の理由: 種類は不具合なので、各単位の最初に、その単位が直す食い違いの再現テストを置く。全体の見込みは 1,370 行で上限の 1,000 行を超えるため、依存の向きで 3 つの単位に分ける。順は次のとおりである。

1. GitHub への問い合わせの部品（PR を読む型と adapter）を作る
2. `ndf ci merge` がその部品で Draft を外し、待ちを読み分ける
3. 工程の側（`merge_unit` と待ちの一覧）が `--ready` を渡して待ちを扱う

部品だけの単位は振る舞いを変えないので、単独で通る。`ndf ci merge` の単位は、`--ready` を渡す呼び出し元がまだ無くても今の呼び出しを変えない。工程の単位を最後にするのは、`--ready` を受けない `ndf ci merge` へ渡すと、ユニットのマージが引数の誤りで止まるためである。

### Task 1: PR を読む型が Draft と node ID を読めない不具合の再現テストと、`Pull` の直し

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/github_pulls.py`・`plugins/ndf/tests/adapters/test_github_mark_ready.py`
- **変更内容:** `Pull` に `draft`・`node_id` を足し、REST の `draft`・`node_id` と GraphQL の `isDraft`・`id` を読む。`PULL_FIELDS` に `isDraft id` を足す（詳細設計の「PR を読む型」）
- **満たす受け入れ条件:** 無し（設計書のテスト設計の「`Pull` の読み方」の行。受け入れ条件 1・3 の前提）
- **進め方:** 失敗するテスト（REST の `draft: true` と GraphQL の `isDraft: true` で Draft と読む。項目が無い・`null` で偽）を書き、今の `Pull` で落ちることを確かめてコミットする → 通す最小の実装 → 整理

### Task 2: Draft を外す mutation と、必須のチェック・Draft 解除のイベントの読み取りを adapter に足す

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/github_merge.py`・`plugins/ndf/src/ndf/adapters/github.py`・`plugins/ndf/tests/adapters/test_github_mark_ready.py`
- **変更内容:** 詳細設計の「GitHub への問い合わせ」のとおり、問い合わせの文 3 つ、応答の読み方 3 つ、送る関数 3 つを足す。応答の読み方は `ready_mark_of`・`rollup_runs_of`・`ready_at_of` である。送る関数は `mark_ready`・`required_rollup`・`ready_event_at` である。`_merge_with` は、断られた後の `merge_state`・`base_ref` を返す
- **満たす受け入れ条件:** 無し（受け入れ条件 1・4 の部品。条件は Task 4・5 で `ndf ci merge` から確かめる）
- **進め方:** 失敗するテスト（詳細設計の単体テストの観点の表の `mark_ready`・`rollup_runs_of`・`ready_at_of`・`_merge_with` の行）→ 通す最小の実装 → 整理

### Task 3: Draft のユニットの PR で `ndf ci merge` がマージまで進まない不具合の再現テスト

- **対象ファイル:** `plugins/ndf/tests/adapters/test_ci_cli_merge_ready.py`
- **変更内容:** Draft の PR に `ndf ci merge` を打つテストを足す。引数は `--pr`・`--branch`・`--base`・`--reviewed` と `--ready` をそろえる。テストは、Draft を外してからマージした結果を返すことを縛る
- **満たす受け入れ条件:** 4594:1
- **進め方:** 失敗するテストを書き、今の `ndf ci merge` で落ちる（`--ready` を受けない）ことを確かめてコミットする

### Task 4: `ndf ci merge --ready` が突き合わせの後に解除の記録を書いて Draft を外す

- **対象ファイル:** `plugins/ndf/src/ndf/ci_ready.py`・`plugins/ndf/src/ndf/ci_cli.py`・`plugins/ndf/src/ndf/progress/units_flow.py`（`merge_only`）・`plugins/ndf/contracts/schemas/io/ci.args.schema.json`・`plugins/ndf/tests/adapters/test_ci_cli_merge_ready.py`
- **変更内容:** `ReadyRecord`・`mark`・`recover`・`finish` を `ci_ready.py` に置く。変える関数は `_add_merge_options`・`_invalid_args`・`_merge`・`_merge_checked` である。変え方は詳細設計の「`ndf ci merge` の流れ」のとおりである（設計書の決定 1・3）。`--ready` があり PR が Draft なら、承認と方式の確かめの後に回の保存先の証跡を確かめる。工程と同じ `merge_only` の条件（プランの成功・マージが止まっていない・レビューした HEAD）と、レビューした PR（`reviewed-pr`）・レビューの比較元（`reviewed-base`）が今の対象と同じことである。対象のリポジトリは `_target_repo` で 1 回だけ決め、GitHub の照会・証跡の照合・解除の記録で共有する。Draft を外す直前に PR を読み直し、変わっていれば外さない。Draft の解除は、承認の証跡と方式の確かめの後、マージを送る直前に置く。引数の誤りと証跡の不足では、`--ready` が指すディレクトリのファイルに触れない。引数のスキーマは `plugins/ndf/bin/ndf check --write-spec` で作り直す
- **満たす受け入れ条件:** 4594:1・4594:2・4594:3・4594:4
- **進め方:** 失敗するテスト → 通す最小の実装（Task 3 のテストも通る）→ 整理。失敗するテストは、設計書のテスト設計の次の行から作る
  - 受け入れ条件 1 の最初の行
  - 2・2（引数のそろい）・2（mutation の後の変化）
  - 3・3（ほかの呼び出し元）
  - 4・4（応答の無い失敗）・4（応答を失った後の打ち直し）・4（打ち直しの再確認で Draft が外れていた）
  - 2（送る直前の再確認）・2（`--repo` を省いた呼び出し）
  - 決定 2（記録の消去）
  - 詳細設計の `_merge_checked` の異常の列（mutation を打たないケース）と、`_invalid_args` の異常の列（既存のファイルが変わらない）
  - 1（期限の後の打ち直し）と、詳細設計の `_merge_checked`（打ち直しの最初）の行

### Task 5: Draft を外した後の必須のチェックを読み分け、進行中なら `checks_pending` で返す

- **対象ファイル:** `plugins/ndf/src/ndf/ci_ready.py`・`plugins/ndf/src/ndf/ci_cli.py`・`plugins/ndf/src/ndf/adapters/github_merge.py`・`plugins/ndf/src/ndf/adapters/ci.py`・`plugins/ndf/contracts/causes/checks_pending.json`・`plugins/ndf/tests/adapters/test_ci_cli_merge_ready.py`
- **変更内容:** `Sorted` と `sort_after_ready`（設計書の決定 2 の表・期限・登録の猶予）を `ci_ready.py` に足す。名前ごとの畳み方は `adapters/ci.py` の `latest` と共通にし（#3594 の後）、間隔は `_next_interval` を公開して使う。`_after_refusal` で送り直しを 1 回に限る。打ち直しの回は、マージを送る前に読み分ける。定数 `CHECKS_PENDING` と停止理由の定義を足す
- **満たす受け入れ条件:** 4594:1・4594:4
- **進め方:** 失敗するテスト（設計書のテスト設計の受け入れ条件 1 の括弧つきの行のうち、工程の待ちを除く 17 行。`sort_after_ready` の境界値は詳細設計の単体テストの観点のとおり）→ 通す最小の実装 → 整理

### Task 6: `merge_unit` が `--ready` を渡し、チェックの待ちのユニットを待ちの一覧に載せて打ち直す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/units_invoke.py`・`plugins/ndf/src/ndf/progress/units_flow.py`・`plugins/ndf/src/ndf/progress/units_queue.py`・`plugins/ndf/src/ndf/core/route/launch_scripts.py`・`plugins/ndf/src/ndf/domains/crossreview/cli_args.py`・`plugins/ndf/src/ndf/domains/crossreview/cli.py`・`plugins/ndf/tests/progress/test_units_invoke_draft.py`
- **変更内容:** 詳細設計の「工程の待ち」のとおりに変える。`_watching` の `ci_budget` の求め方を `_ci_budget` に移し、`merge_unit` が `--ready` と `--ready-budget` を渡して `MergeRetry` を上げ、`_Flow` と `Board` が打ち直しの時刻だけでチェックの待ちと `retry_after` 付きの `infra_wait` を扱う。`merge_unit` は打ち直しの時刻と再試行を始めた時刻を `merge.json` に書き、`ci_budget` を超える打ち直しは予約しない。`land` は `merge.json` から `RetryNote` を作って `remerge` に渡し、`remerge` は PR を読む前にその時刻を確かめる。`units_queue.action` の経路は通さない。`ndf cross-review run` が `--reviewed-base-out` に差分の起点（`branch <名前>` か `commit <SHA>`）を書き、ユニットのレビューの起動（`UNIT_REVIEW`）がその出力先を回の保存先の `reviewed-base` にする（`ndf ci merge --ready` の初回の照合に使う）。比較元の記録の無い前のバージョンの回は、記録を補わない。PR が Draft でなければ今と同じくマージから再開し、Draft なら `review_base_blocks` で比較元を確かめてから、前の回の PR の番号を書いた新しい回でレビューのステップから再開する
- **満たす受け入れ条件:** 4594:1・4594:2
- **進め方:** 失敗するテスト（設計書のテスト設計の受け入れ条件 1（工程の待ちとほかのユニット）・1（一時的な失敗の打ち直し）と 2（呼び出し元）・2（前のバージョンの回）・2（比較元の出力先）の行。時刻は差し替えた時計で進める）→ 通す最小の実装 → 整理

### Task 7: 手順書から `pr-draft` を消し、ステップ `pr` と Draft の解除の振る舞いを書く

- **対象ファイル:** `plugins/ndf/skills/development-workflow/SKILL.md`
- **変更内容:** 「テストを CI に寄せる」の 4 から `pr-draft` を消し、次の 2 つを書く（設計書の決定 5）
  - 実装のプランは、実装の後に Draft でない PR を出す（ステップ `pr`）
  - Draft の PR でも、ユニットのマージの前に工程が Draft を外す
- **満たす受け入れ条件:** 4594:5
- **進め方:** 手順書の変更なのでテスト駆動にしない（`.md` の文言を照合するテストは書かない）。次の 2 つを確かめる
  - `git grep -n "pr-draft" plugins/ndf/skills/development-workflow/SKILL.md` が 0 件である
  - 記述がステップ `pr` の振る舞いと合う（読んで確かめる）

## レビューの単位

分け方の理由: 見込みの差分が 1,370 行で、上限の 1,000 行を超える。そこで、タスクの依存の向き（部品 → `ndf ci merge` → 工程）で 3 つに分ける。どの単位も単独でテストが通り、マージした後も今の呼び出しの振る舞いを変えない。`ndf ci merge` の単位は #5041 の単位の後に流す。どちらも `ndf ci` の引数を変えて生成物 `ci.args.schema.json` を作り直す。並列に流すと、同じファイルで衝突するためである。手順書（Task 7）は 10 行で、工程の振る舞いを書く文なので、工程の単位にまとめる。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Draft の読み取りと解除の部品 | Task 1・2 | 無し | 310 | 1 | 無し | 2 |  |
| ndf ci merge の Draft の解除と待ち | Task 3・4・5 | 4594:1・4594:2・4594:3・4594:4 | 770 | 2 | Draft の読み取りと解除の部品（ndf ci merge が、Pull の draft・node_id と GitHub.mark_ready・required_rollup・ready_event_at を使う）、必須のチェックの並びを待つコミットの設定から読む（#5041。どちらも ndf ci の引数を変え、生成物 ci.args.schema.json を作り直す。同じ ci_cli.py も触る）、後の skipped が先の落ちを隠さない（#3594。必須のチェックを名前ごとに畳む規則に、#3594 で直した後の adapters/ci.py の latest を使い、同じ関数を分けて変える） | 7 |  |
| 工程のチェックの待ちと手順書 | Task 6・7 | 4594:1・4594:2・4594:5 | 290 | 3 | ndf ci merge の Draft の解除と待ち（merge_unit が渡す --ready と、受け取る停止理由 checks_pending は ndf ci merge の側が作る。先にマージしないと、ユニットのマージが引数の誤りで止まる） | 9 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | Draft の読み取りと解除の部品 | Draft の読み取りと解除の部品: 後の skipped が先の落ちを隠さない（#3594）、必須のチェックが現れないときに衝突を読む（#4604）、1 つのコミットの複数のファイルを 1 回の GraphQL の要求で読む（#4605）、テストのチェックを待つコミットから決める（#4605）、必須のチェックの並びを待つコミットの設定から読む（#5041）、関連テストの suite の選び方を縛る（#5114） | 無し |
| 2 | ndf ci merge の Draft の解除と待ち | ndf ci merge の Draft の解除と待ち: 必須のチェックが現れないときに衝突を読む（#4604）、1 つのコミットの複数のファイルを 1 回の GraphQL の要求で読む（#4605）、テストのチェックを待つコミットから決める（#4605）、関連テストの suite の選び方を縛る（#5114） | Draft の読み取りと解除の部品 → ndf ci merge の Draft の解除と待ち: ndf ci merge が、Pull の draft・node_id と GitHub.mark_ready・required_rollup・ready_event_at を使う<br>必須のチェックの並びを待つコミットの設定から読む（#5041） → ndf ci merge の Draft の解除と待ち: どちらも ndf ci の引数を変え、生成物 ci.args.schema.json を作り直す。同じ ci_cli.py も触る<br>後の skipped が先の落ちを隠さない（#3594） → ndf ci merge の Draft の解除と待ち: 必須のチェックを名前ごとに畳む規則に、#3594 で直した後の adapters/ci.py の latest を使い、同じ関数を分けて変える |
| 3 | 工程のチェックの待ちと手順書 | 工程のチェックの待ちと手順書: 必須のチェックが現れないときに衝突を読む（#4604）、1 つのコミットの複数のファイルを 1 回の GraphQL の要求で読む（#4605）、テストのチェックを待つコミットから決める（#4605）、関連テストの suite の選び方を縛る（#5114） | ndf ci merge の Draft の解除と待ち → 工程のチェックの待ちと手順書: merge_unit が渡す --ready と、受け取る停止理由 checks_pending は ndf ci merge の側が作る。先にマージしないと、ユニットのマージが引数の誤りで止まる |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るコードの行数は `ci_cli.py` 984 行・`github.py` 989 行・`units_invoke.py` 990 行・`units_flow.py` 738 行・`github_merge.py` 609 行・`github_pulls.py` 541 行・`units_queue.py` 262 行。新しい処理の大半（解除の記録・読み分け）は詳細設計で新設の `ci_ready.py` へ分けてあり、大きいファイルへの追加はそれぞれ数十行である。同じコードのファイルを最も多く触るのは `ci_cli.py`・`ci_ready.py` で、7 タスク中 2 つ（29%）。覆うテストは `test_ci_cli*.py` 371 件・`test_github*.py` 248 件・`test_units*.py` と `test_wait_units.py` 229 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `ci_cli.py` の大きさと、`github.py` の GraphQL の読み取りの関数の形 | `ci_cli.py`（984 行）は、この課題の `ndf ci merge` の単位と #5041・#4605 が触り、1,000 行を超える。`ndf ci watch` の部分を分けるかを単位をまたいで見る。`github.py` には、この課題の `required_rollup`・`ready_event_at` と #4605 の `files_in` が、同じ形（1 回の GraphQL の要求で読み、失敗を `GitHubError` で上げる）で足される |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 走り直した必須のチェックが進行中のとき、REST のマージが HTTP 405 で断られることを、設計の時点で試していない（設計書の「確かめられなかったこと」） | Task 5 のテストは、断られる形と保留される形（マージが通る）の両方を置く。保留されてもマージされるだけなので受け入れ条件 1 は満たす |
| 突き合わせから mutation が届くまでの間の push は、GitHub の側で不可分にできない（設計書の決定 1 の設計上の制約） | mutation の応答の HEAD とマージ先を突き合わせ、違えばマージを送らず `refused` で止まる（Task 4 のテスト） |

## 完了の定義

- [ ] 受け入れ条件 4594:1〜5 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 3 つの単位がそれぞれ単独でテストを通し、`ndf ci merge` の単位が #5041 の単位の後にマージされている
