# ユニットの PR: スプリントブランチが動いた直後に衝突を見つけ、次のステップで直すの実装計画（#5231）

受け入れ条件のハッシュ値: #5231=c3372477fb18

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/5231 ）。受け入れ条件は `5231:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [design.md](./design.md)。詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`（ユニットのプランのステップと conductor が読む記録が増えて公開インタフェースが変わり、触るファイルが 22 あるため）

## 修正対象

詳細設計書の「モジュールマップ」の表と、構成要素ごとの関数の仕様からコピーする。関数ごとのシグネチャ・異常系・単体テストの観点は詳細設計書にあるので、ここにはコピーしない。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/adapters/git_merge.py` | 設定を持たない一時の置き場での merge-tree。`Scratch`・`MergeCheck`・`AttrSourceUnsupported`・`scratch_env`・`scratch_repo`・`Scratch.run`・`merge_check`・`_read_merge_tree` を新設し、`merged_tree` は出力の読み取りを `_read_merge_tree` と共有する |
| `plugins/ndf/src/ndf/adapters/git_index.py`・`adapters/git_isolated.py` | index とブランチを押さえたまま作業場所を進め、失敗したら戻す（`hold_branch`・`Hold`・`own_head` を新設） |
| `plugins/ndf/src/ndf/ci_base_record.py`（新設） | 確かめの記録。`branch_key`（`units_wait._branch_key` を移す）・`base_record_path`・`writable_path`・`record_branches`・`read_base_record`・`put_check`・`put_outside`・`put_failure`・`is_older`・`remove_record`・`outside_files`・`row_fields`・`_update`・`_file_lock` と、型 `Pair`・`CheckField`・`OutsideField`・`FailField`・`Record`、定数 `CLEAN`・`CONFLICT`・`UNKNOWN`・`UP_TO_DATE`・`UNIT_INFIX` |
| `plugins/ndf/src/ndf/ci_base_check.py`（新設） | マージ先の確かめ。ユニットのプランの 1 回（`add_base_check`・`run_check`・`_worktree_state`・`_clean_as_checked`・`_checked`・`_driver_involved`・`_merge_clean`・`_merge_in_worktree`・`_outside_of`）と、マージの直後の一巡（`sweep_after_merge`・`attach_sweep`・`_fetch_units`・`_unit_rows`）、プランのステップの判断（`sync_base`・`run_base_sync`・`conflict_verdict`・`run_conflict_check`） |
| `plugins/ndf/src/ndf/adapters/github.py` | `GitHub.open_head_rows` を新設し、`GitHub.open_heads` をそこから導く（返す値は同じ） |
| `plugins/ndf/src/ndf/adapters/ci.py` | `NoChecks.behind` の欄を足し、`NoChecks.__call__` は追いついていない間 `mergeable` を読まない |
| `plugins/ndf/src/ndf/ci_cli.py` | `_parser` に `ndf ci base-check` を登録し、`_merged` が一巡を呼び、`HeadReader.behind` を新設して `_watch` で `NoChecks` へ渡す。増やす行は 8 行以内 |
| `plugins/ndf/src/ndf/core/plan/queue_decide.py` | `within` を新設する |
| `plugins/ndf/src/ndf/domains/worktree/merged.py` | `_clean_pull` が、ユニットのブランチを主 worktree の排他の中で消し、排他を外してから記録も消す（フォークの PR は除く）。`after_merge` が PR を読んだ `hub.repo` を渡す |
| `plugins/ndf/src/ndf/progress/units_flow.py` | `Order` が外のファイルを変えたユニットの反映まで、重なる未開始のユニットを待たせる（`Order.__init__`・`Order.next`・`Order.waiting`・`Order._delayer`）。`outside_reader` を新設し、`_Flow.fill` が止まりの確定した単位を渡す |
| `plugins/ndf/src/ndf/progress/units_invoke.py` | `Order` へ読み手を渡し、`unit_branch` が `UNIT_INFIX` を使う。増やす行は 2 行以内 |
| `plugins/ndf/src/ndf/progress/units_wait.py` | `_branch_key` を `ci_base_record.branch_key` へ移して 3 か所の呼び元（`resume_request`・`_own_record`・`Requests.take`）を差し替え、`unit_rows` が行に確かめの記録を足す |
| `plugins/ndf/contracts/templates/impl.json`・`parts/steps.json` | 部品 `base-check` を足し、確かめのステップを 6 か所に置き、分岐から入る辺を付け替える。部品 `base-sync` は `ndf ci base-sync` に変え、終わっていないマージのガードと無視対象のファイルの保護を足す。`conflict-check` は `ndf ci conflict-check --repo {{repo}}` に変え、PR の HEAD が手元の HEAD と同じときだけ `DIRTY` を衝突と読む。`fix-base-reviewed`・`fix-base-fixed` を足す |
| `plugins/ndf/contracts/worker/kinds.json` | `fix-base` の `optional_inputs` に `base_check` を足し、`summary` を変える |
| `plugins/ndf/contracts/domains/locations.json` | 行 `base-check` を足す |
| `plugins/ndf/contracts/limits/base-check.record-lock.json`（新設） | 記録のロックを待つ上限（30 秒） |
| `plugins/ndf/contracts/causes/base_merged.json`（新設） | 確かめのステップが push の経路へ戻すときの原因 |
| `plugins/ndf/tests/adapters/test_git_merged_tree.py` | `merge_check`・`scratch_env`・`scratch_repo` の単体テスト |
| `plugins/ndf/tests/adapters/test_ci_base_record.py`（新設） | 確かめの記録の単体テスト |
| `plugins/ndf/tests/adapters/test_ci_base_check.py`（新設） | ユニットのプランの 1 回の確かめの単体テスト |
| `plugins/ndf/tests/adapters/test_ci_cli_merge_base_check.py`（新設） | `ndf ci merge` の後の一巡のテスト |
| `plugins/ndf/tests/progress/test_units_flow_outside.py`（新設） | 外のファイルで開始を遅らせるテスト |
| `plugins/ndf/tests/adapters/test_ci_cli_watch_stall.py` | 受け入れ条件 16 の退行テストと、HEAD の追いつきのテスト |

見込みの行数は追加と削除の和である。工程が書く `issues/5231/` と、`ndf check --write-spec` が作り直す `plugins/ndf/docs/contracts/` は数えない。数えるコマンドは次のとおりである。

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude,glob)issues/[0-9]*/**' ':(exclude)plugins/ndf/docs/contracts'
```

## タスク分解

分け方と順番の理由: 種類は機能追加なので、最初に今の振る舞いを縛る退行テスト（受け入れ条件 14〜16。GitHub の判定を最終の判定として残す）を置く。続きは、詳細設計書の「モジュールマップ」の依存の向きを、使われる側から積む。土台の merge-tree と記録は互いに依存しないので先に並べ、確かめの本体（ユニットのプランの 1 回）をその上に置く。独自のドライバの扱いと触る範囲の外の拾い出しは、本体の分岐が固まってから足す。マージの直後の一巡は本体の `_checked` を使うので本体の後に置く。ユニットのプランへステップを載せるのは、確かめが独自のドライバまで正しく扱えるようになった後にする。先に載せると、ドライバを持つリポジトリでドライバの結果を捨てたマージのコミットが既定のプランから作られるためである。

詳細設計書の表に無いファイルを 3 つ足す。Task 8 の `plugins/ndf/tests/route/test_conflict_check.py`（新設）は、`conflict-check` の判断（`ci_base_check.conflict_verdict`・`run_conflict_check`）を同じプロセスで呼ぶテストの置き場で、今は受け入れ条件 16 を縛るテストが無い（要求仕様書の前提の確認）ために足す。偽の `gh` や `git` の実行ファイルは置かない。Task 6 の `plugins/ndf/tests/core/plan/test_queue.py` は `queue_decide` の既存のテストの置き場で、`within` を同じ場所で縛るために足す。Task 8 の `plugins/ndf/tests/route/test_templates.py` は、テンプレートを展開した経路を確かめる既存のテストの置き場で、設計書のテスト設計の 5・6 の行（展開した経路で確かめる）を縛るために足す。

### Task 1: GitHub の判定を最終の判定として残すことを縛る退行テスト

- **対象ファイル:** `plugins/ndf/tests/adapters/test_ci_cli_watch_stall.py`
- **変更内容:** 設計書のテスト設計の 14・15・16 の行のうち `ndf ci watch` の分。`mergeStateStatus` が `BLOCKED` か `BEHIND` で `mergeable` が真の PR を、`ndf ci watch` が衝突と扱わないテストを足す。`conflict-check` の分は、判断を Python へ移す Task 8 で足す（今のシェルを確かめるには `sh` と `gh` を起動するテストが要るため）。14・15 の既存のテスト（`test_a_conflicting_pr_without_checks_stops_at_once_with_base_conflict`・`test_from_graphql_maps_mergeable_to_the_rest_values`）は残す
- **満たす受け入れ条件:** 5231:14・5231:15・5231:16
- **進め方:** 今の実装で通るテストを書いてコミットする。Task 9 で `NoChecks` を変えた後も通り続けることで退行を縛る

### Task 2: 設定を持たない一時の置き場で merge-tree を打つ

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/git_merge.py`・`plugins/ndf/tests/adapters/test_git_merged_tree.py`
- **変更内容:** 詳細設計書の「設定を持たない置き場での merge-tree」の関数を書く（決定 1）
- **満たす受け入れ条件:** 5231:8
- **進め方:** 詳細設計書の「単体テストの観点」の行ごとに、失敗するテスト → 通す最小の実装 → 整理。作業場所にドライバ `true` と `merge.renames=false` を設定しても「衝突あり」を返す行と、親の `GIT_CONFIG_COUNT` を引き継がない行から始める

### Task 3: 確かめの記録を置き、欄ごとに更新する

- **対象ファイル:** `plugins/ndf/src/ndf/ci_base_record.py`（新設）・`plugins/ndf/contracts/domains/locations.json`・`plugins/ndf/contracts/limits/base-check.record-lock.json`（新設）・`plugins/ndf/src/ndf/progress/units_wait.py`（`_branch_key` の移動と 3 か所の呼び元）・`plugins/ndf/src/ndf/domains/worktree/merged.py`（`_delete_branch`）・`plugins/ndf/tests/adapters/test_ci_base_record.py`（新設）
- **変更内容:** 詳細設計書の「確かめの記録」の関数・型・定数と、保存先の行・上限の設定を置く（決定 7）。後片付けでユニットのブランチを消すときに記録も消す
- **満たす受け入れ条件:** 無し（記録の形と更新の規則だけで、受け入れ条件を満たすのは記録を書く Task 4・6・7）
- **進め方:** 詳細設計書の「単体テストの観点」の行ごとに、失敗するテスト → 通す最小の実装 → 整理。`branch_key` を移した後に `units_wait` の既存のテストが通ることを確かめる

### Task 4: ユニットのプランの 1 回の確かめ（`ndf ci base-check --branch`）

- **対象ファイル:** `plugins/ndf/src/ndf/ci_base_check.py`（新設。`add_base_check`・`run_check`・`_worktree_state`・`_clean_as_checked`・`_checked`・`_merge_clean`・`_merge_in_worktree`）・`plugins/ndf/src/ndf/ci_cli.py`（`_parser`）・`plugins/ndf/contracts/causes/base_merged.json`（新設。`run_check` が返す原因）・`plugins/ndf/tests/adapters/test_ci_base_check.py`（新設）
- **変更内容:** 詳細設計書の「マージ先の確かめ」のうち、ユニットのプランの 1 回の関数を書き、サブコマンドを登録する（決定 3〜6）。分岐の表の行のうち、ドライバが関わらない行と、`--require-pushed` の判定を通す。`--require-pushed` は、追跡参照が古くリモートの先端が手元の HEAD と同じとき（push のステップが `probe` で済んだと判定した後の再開）も `ok` になり、リモートの先端の照会が失敗したときは原因 `precondition`（`base_merged` でない）になることを確かめる。ドライバの判定は Task 5 まで「関わらない」を返す
- **満たす受け入れ条件:** 5231:2・5231:3・5231:4・5231:7・5231:10。5231:3 は 2 つの Task で満たす。この Task は、衝突を作業場所へ展開し、原因 `base_conflict` と衝突したファイルの一覧を結果で返すところまでを受け持つ。その結果を受けて修正担当（`fix-base`）へ進める配線は Task 8 が受け持つ
- **進め方:** 分岐の表の行ごとに、一時のリポジトリで失敗するテスト → 通す最小の実装 → 整理。終わっていないマージで原因 `precondition` を返し作業場所と index を変えない行（受け入れ条件 4）と、取得し直した後の衝突を「衝突あり」とする行（受け入れ条件 7）から始める

### Task 5: 独自のマージドライバが関わるときは作業場所でマージする

- **対象ファイル:** `plugins/ndf/src/ndf/ci_base_check.py`（`_driver_involved`・`run_check`・`_merge_in_worktree`）・`plugins/ndf/tests/adapters/test_ci_base_check.py`
- **変更内容:** 詳細設計書の `_driver_involved` と、分岐の表の「ドライバが関わる」行を書く（決定 5）。フックでコミットが拒まれたときの扱いも含む
- **満たす受け入れ条件:** 5231:2・5231:3。5231:3 のうち、この Task は、独自のドライバが関わるマージで衝突やフックの拒否を作業場所に残し、原因 `base_conflict` を返すところまでを受け持つ。修正担当（`fix-base`）へ進める配線は Task 8 が受け持つ
- **進め方:** 設計書のテスト設計の 2・3 の行（属性 `merge=lockdrv`・改名・日本語のパス・`merge.default` の上書き・フックの拒否・確かめと作業場所で衝突したファイルが違う組）ごとに、失敗するテスト → 通す最小の実装 → 整理

### Task 6: 触る範囲の外のファイルを拾い、記録と知らせに出す

- **対象ファイル:** `plugins/ndf/src/ndf/core/plan/queue_decide.py`（`within`）・`plugins/ndf/src/ndf/ci_base_check.py`（`add_base_check` の `--touches`・`_outside_of`・`run_check`）・`plugins/ndf/tests/core/plan/test_queue.py`・`plugins/ndf/tests/adapters/test_ci_base_check.py`
- **変更内容:** `ndf ci base-check` に `--touches` を足し、`within` と `_outside_of` を書き、`run_check` が外の欄と `warnings` を書く（決定 8 の前半）。テンプレートが `--touches` を渡すのは Task 8 なので、Task 8 はこの Task の後に置く
- **満たす受け入れ条件:** 5231:12
- **進め方:** 失敗するテスト（ディレクトリ `a/` の下と、シンボル `a/b.py::f` のファイルを外と出さない、外のファイルでステップを止めない）→ 通す最小の実装 → 整理

### Task 7: `ndf ci merge` の直後に、開いているユニットの PR を一巡して確かめる

- **対象ファイル:** `plugins/ndf/src/ndf/ci_base_check.py`（`sweep_after_merge`・`attach_sweep`・`_fetch_units`・`_unit_rows`）・`plugins/ndf/src/ndf/adapters/github.py`（`GitHub.open_head_rows`・`GitHub.open_heads`）・`plugins/ndf/src/ndf/ci_cli.py`（`_merged`）・`plugins/ndf/tests/adapters/test_ci_cli_merge_base_check.py`（新設）
- **変更内容:** 詳細設計書の「マージ先の確かめ」のうち一巡の関数と、`open_head_rows` を書き、マージが成功したときだけ `_merged` から呼ぶ（決定 2・6）。一巡は作業場所を書き換えない
- **満たす受け入れ条件:** 5231:1・5231:7・5231:9・5231:11
- **進め方:** 設計書のテスト設計の 1・9・11 の行ごとに、GitHub の既存のテストダブルと一時のリポジトリで失敗するテスト → 通す最小の実装 → 整理。ユニットの PR が 2 本のとき取得が 1 回・記録が 2 件の行から始める

### Task 8: ユニットのプランに確かめのステップを置き、`conflict-check` が HEAD を照らす

- **対象ファイル:** `plugins/ndf/contracts/templates/impl.json`・`plugins/ndf/contracts/templates/parts/steps.json`・`plugins/ndf/contracts/worker/kinds.json`・`plugins/ndf/src/ndf/ci_base_check.py`（`sync_base`・`run_base_sync`・`conflict_verdict`・`run_conflict_check`・`add_base_check` の 2 つのサブコマンドの登録）・`plugins/ndf/tests/route/test_templates.py`・`plugins/ndf/tests/route/test_conflict_check.py`（新設）
- **変更内容:** 詳細設計書の「ユニットのプランと契約の宣言」のとおりに、6 か所の確かめのステップ・分岐の辺の付け替え・原因 `base_merged` の戻り先、`fix-base` の入力、部品 `base-sync`（`ndf ci base-sync`。終わっていないマージのガードと無視対象のファイルの保護）、`conflict-check` の HEAD の照合（`ndf ci conflict-check --repo {{repo}}`）を置く（決定 4・5・9）。原因 `base_merged` の宣言（`contracts/causes/base_merged.json`）は、それを返す Task 4 で置く。実装の最初に、詳細設計書の「実装の最初に確かめること」（`fix-base` の入力の差し込み方）を読んで決める
- **満たす受け入れ条件:** 5231:3・5231:4・5231:5・5231:6・5231:16
- **進め方:** 失敗するテスト → 定義を足す → Task 1 のテストも通ることを確かめる。テストは次のとおりである。展開した経路で 6 か所のステップがあり、マージしたときにその場所の push の経路へ戻り、衝突で `fix-base` へ進む。`lint` へ入るすべての辺から `push` までに確かめがあり、`review-head`・`head-reviewed` の `unreviewed` と `push-fixed` の `next` が確かめへ進む（分岐から入る経路）。`conflict_verdict` の入力は `Pull.merge_state` と同じ小文字にする。PR の HEAD が手元と違えば `dirty` でも None（`ok`）、HEAD が同じで `blocked`・`behind` なら None、HEAD が同じで `dirty` なら `"base_conflict"`（対照例）を返すことを、同じ関数のテストで確かめる（同じプロセスで呼ぶ）。`run_conflict_check` は `--repo` のリポジトリの PR を読む（GitHub のテストダブルで、作業場所のリモートと違うリポジトリを渡して確かめる）。`sync_base` は `MERGE_HEAD` があると返す Git のテストダブルで、`fetch` も `merge` も呼ばずに原因 `precondition` を返し、`refused` を返すテストダブルで原因 `precondition`（`base_conflict` にしない）を返す。`pull.ff=only` を返すテストダブルで `git merge` に `--ff-only` を渡し、履歴が分岐していればマージを始めずに原因 `precondition` を返す。`pull.ff=true` と `merge.ff=only` を返すテストダブルで `--ff` を渡し、`pull.autoStash=false` と `merge.autoStash=true` を返すテストダブルで `--no-autostash` を渡す。マージに渡す SHA は `fetch_ref` が返した SHA である（どれも同じプロセスで呼び、`sh` も `git` も起動しない）。展開したプランがプランの検証（宣言済みの原因の照合を含む）を通り、`base-sync` の `precondition` が `fix-base` へ進まず、`base-check` の `base_merged` が表の戻り先へ進む。空の `touches` を展開した `--touches --out …` を `ndf ci base-check` のパーサーが受け付ける

### Task 9: CI の待ちが、PR の HEAD が追いつくまで衝突を判定しない

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/ci.py`（`NoChecks`）・`plugins/ndf/src/ndf/ci_cli.py`（`HeadReader.behind`・`_watch`）・`plugins/ndf/tests/adapters/test_ci_cli_watch_stall.py`
- **変更内容:** 詳細設計書の「衝突の状態を HEAD で照らす処理」の関数を書く（決定 9）
- **満たす受け入れ条件:** 5231:14・5231:15
- **進め方:** 失敗するテスト（push の直後に前の HEAD の `mergeable: false` を返しても、追いつくまで `base_conflict` にしない。PR の取得回数が増えない）→ 通す最小の実装 → Task 1 のテストも通ることを確かめる

### Task 10: 外のファイルを変えたユニットの反映まで、重なる未開始のユニットを待たせる

- **対象ファイル:** `plugins/ndf/src/ndf/progress/units_flow.py`（`Order`・`outside_reader`・`_Flow.fill`）・`plugins/ndf/src/ndf/progress/units_invoke.py`・`plugins/ndf/src/ndf/progress/units_wait.py`（`unit_rows`）・`plugins/ndf/tests/progress/test_units_flow_outside.py`（新設）
- **変更内容:** 詳細設計書の「外のファイルで開始を遅らせる処理」の関数を書き、`unit_rows` が行に `base_check`・`outside` を足す（決定 8 の後半）。実装の最初に、`UnitNow.branch` とユニットのブランチ名の対応を読んで決める（詳細設計書の「未確認のまま残ること」）
- **満たす受け入れ条件:** 5231:12・5231:13
- **進め方:** 詳細設計書の「単体テストの観点」の行ごとに、偽の読み手で失敗するテスト → 通す最小の実装 → 整理

## レビューの単位

分け方の理由: 合わせた見込みは約 2,400 行で、上限の 1,000 行を超える。そこで、詳細設計書の依存の向き（merge-tree と記録 → 確かめの本体 → ドライバ・一巡 → 外のファイル → プランのステップ）で分けた。どの単位も単独でテストが通り、マージした後も既存の振る舞いを変えない。新しいコマンドは、「プランのステップ」の単位まで既定のプランから打たれない。一巡は `ndf ci merge` の後に記録を書き、結果の `items` と `warnings` に項目を足すだけで、`status` と作業場所を変えない。退行テスト（Task 1）は小さいので最初の単位「merge-tree」にまとめた。「確かめの本体」は 400 行で目安の上限にあたる。分けないのは、分岐の表が作業場所の状態と確かめの結果の組で 1 つの関数（`run_check`）に集まり、行の一部だけでは単独でテストできないためである。「外のファイル」は、拾う側（Task 6）と遅らせる側（Task 10）が同じ記録の外の欄でつながるので 1 つにした。「一巡」と「ドライバ」は同じ `ci_base_check.py` を触るが関数が重ならないので、並列に流す。「プランのステップ」は「外のファイル」の後に置く。テンプレートが `ndf ci base-check` に `--touches` を渡すので、`--touches` を受け付ける Task 6 より先にマージすると、既定のプランが未対応の引数で止まるためである。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| merge-tree | Task 1・2 | 5231:8・5231:14・5231:15・5231:16 | 230 | 1 | 無し | 1 |  |
| 記録 | Task 3 | 無し | 300 | 1 | 無し | 2 |  |
| 確かめの本体 | Task 4 | 5231:2・5231:3・5231:4・5231:7・5231:10 | 400 | 2 | merge-tree（確かめが一時の置き場の merge-tree（merge_check）を呼ぶ）、記録（確かめが記録（put_check・read_base_record）を読み書きする） | 3 |  |
| ドライバ | Task 5 | 5231:2・5231:3 | 300 | 3 | 確かめの本体（ドライバの判定が run_check の分岐と _merge_in_worktree を変える） | 5 |  |
| 一巡 | Task 7 | 5231:1・5231:7・5231:9・5231:11 | 380 | 3 | 確かめの本体（一巡が確かめ（_checked）と同じ ci_base_check.py のモジュールを使う） | 6 |  |
| 外のファイル | Task 6・10 | 5231:12・5231:13 | 370 | 4 | ドライバ（外の欄の書き込みを、ドライバの分岐を足した run_check に足す）、記録（遅らせる処理が記録の外の欄（outside_files）を読む） | 7 |  |
| プランのステップ | Task 8 | 5231:3・5231:4・5231:5・5231:6・5231:16 | 300 | 5 | 確かめの本体（ステップ base-check がコマンド ndf ci base-check を打つ）、ドライバ（独自のドライバを持つリポジトリで、ドライバの結果を捨てたマージのコミットを既定のプランから作らないよう、判定がそろってから載せる）、外のファイル（テンプレートが渡す --touches を、Task 6 が ndf ci base-check に足す） | 8 |  |
| CI の待ち | Task 9 | 5231:14・5231:15 | 120 | 2 | merge-tree（同じテストのファイル test_ci_cli_watch_stall.py を触り、退行テストの後に追いつきのテストを足す） | 4 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | merge-tree、記録 | merge-tree: 記録<br>記録: merge-tree、CI の待ち | 無し |
| 2 | 確かめの本体、CI の待ち | 確かめの本体: CI の待ち<br>CI の待ち: 記録、確かめの本体、ドライバ、一巡、外のファイル、プランのステップ | merge-tree → 確かめの本体: 確かめが一時の置き場の merge-tree（merge_check）を呼ぶ<br>記録 → 確かめの本体: 確かめが記録（put_check・read_base_record）を読み書きする<br>merge-tree → CI の待ち: 同じテストのファイル test_ci_cli_watch_stall.py を触り、退行テストの後に追いつきのテストを足す |
| 3 | ドライバ、一巡 | ドライバ: 一巡、CI の待ち<br>一巡: ドライバ、外のファイル、プランのステップ、CI の待ち | 確かめの本体 → ドライバ: ドライバの判定が run_check の分岐と _merge_in_worktree を変える<br>確かめの本体 → 一巡: 一巡が確かめ（_checked）と同じ ci_base_check.py のモジュールを使う |
| 4 | 外のファイル | 外のファイル: 一巡、CI の待ち | ドライバ → 外のファイル: 外の欄の書き込みを、ドライバの分岐を足した run_check に足す<br>記録 → 外のファイル: 遅らせる処理が記録の外の欄（outside_files）を読む |
| 5 | プランのステップ | プランのステップ: 一巡、CI の待ち | 確かめの本体 → プランのステップ: ステップ base-check がコマンド ndf ci base-check を打つ<br>ドライバ → プランのステップ: 独自のドライバを持つリポジトリで、ドライバの結果を捨てたマージのコミットを既定のプランから作らないよう、判定がそろってから載せる<br>外のファイル → プランのステップ: テンプレートが渡す --touches を、Task 6 が ndf ci base-check に足す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 増える処理の大半は新設の `ci_base_check.py`・`ci_base_record.py` に入り、既存のファイルへは関数か欄を足すだけである。上限の 1000 行に近い既存のファイルは `github.py` 999 行（10 タスクのうち 1 つが触る。`open_heads` を覆うテスト 39 個）・`units_invoke.py` 996 行（1 つ。2 行以内）・`ci_cli.py` 988 行（3 つ。8 行以内。覆うテスト 512 個）で、`ci.py` 889 行・`units_wait.py` 795 行・`units_flow.py` 738 行（覆うテスト 120 個）は 1〜2 タスクだけが触る |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | 4 つの単位が積み重ねる `ci_base_check.py` と `test_ci_base_check.py` の一時のリポジトリの準備、`ci_base_record._update` の置き換えの書き込みと `domains/backlog/state.py` の同じ形、`git_merge.scratch_env` と `git_isolated.isolated_env` の環境の組み立て | 複数の単位が同じファイルを積み重ねるか、同じ形の処理が 2 か所に分かれる（詳細設計書の「既存の部品の再利用」で共通の関数が無いと確かめた箇所） |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `github.py` は 999 行で、`open_head_rows` を足すと `ndf check` の行数の安全網（1000 行）を超えうる | `open_heads` を `open_head_rows` から 1 行で導いて相殺する。それでも超えるときは、一覧の行を `HeadRow` へ直す処理を、`head_in_repo` のある `github_pulls` へ置く |
| `ci_cli.py`（988 行）と `units_invoke.py`（996 行）が安全網を超える | 詳細設計書の上限（`ci_cli.py` は 3 つの単位で合わせて 8 行以内、`units_invoke.py` は 2 行以内）を守り、残りは新設のモジュールへ置く。単位の PR ごとに `ndf check` を通す |
| `impl.json` の経路が増え、到達できないステップや抜けのある経路ができる | 既存のテンプレートの検査と、Task 8 の展開した経路のテストで落とす |
| 単位の PR どうしが同じ `ci_base_check.py` を触って衝突する | 同じ関数を触る単位は直列にした（「並列と直列」）。並列の「一巡」と「ドライバ」は関数が重ならない |

## 完了の定義

- [ ] 受け入れ条件（5231:1〜5231:16）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `uv run --frozen --project . --all-extras pytest plugins/ndf/tests -q -n 4`、`bash scripts/check-lint.sh`、`ndf check`、`claude plugin validate .` が通る
- [ ] 手動確認: 同じスプリントのユニットの PR を 2 本開いた状態で `ndf ci merge` で 1 本をマージし、もう 1 本の記録と `ndf progress units wait` の行に確かめの結果が出る
