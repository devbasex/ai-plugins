# #4850 の詳細設計: cross-review のレビューを決まった回数で終え、終えた時点で関連するテストを成功させる

設計文書 [issue-4850-design.md](./issue-4850-design.md) の構成要素と構造を、ファイルと関数の粒度へ下ろした文書である。決定の中身・状態ファイルのキー・処理の流れの図は設計文書にあり、ここでは繰り返さずに節と決定の番号で指す。責了・通常ラウンドと延長ラウンド・予備延長枠・相手役と席・元の番号などの語の意味も、設計文書の「用語」「処理の流れ」「データ構造」にある。

この詳細設計では、関数を次の 3 つの方針で分ける。

- ラウンドの数え方と終わり方の判定は、状態を読み書きしない純粋な関数（`rounds_decide`）に集め、表どおりに単体テストで縛る
- 状態ファイルの読み書きとロックは `store` に集め、入り口（`cli` のコマンド）だけがロックを取る。内部の関数はロックの文脈（`store.Held`）を引数で受け取る
- テストの実行と CI の読み取りは、駆動（`drive`）から別のモジュール（`round_tests`・`round_ci`）へ出し、`drive` は呼び出しの順序だけを持つ

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
plugins/ndf/
├── contracts/
│   ├── data/review-criteria.json
│   ├── domains/locations.json
│   ├── limits/cross-review.extension-rounds.json *
│   ├── limits/cross-review.state-keep-days.json *
│   ├── limits/cross-review.state-lock.json *
│   ├── limits/cross-review.test-fix-attempts.json *
│   ├── limits/test-run.test.json
│   ├── schemas/io/cross-review.args.schema.json        （ndf check --write-spec が生成）
│   ├── schemas/io/cross-review.result.schema.json
│   └── templates/{impl.json, design.json}
├── docs/contracts/commands.md                          （ndf check --write-spec が生成）
├── skills/cross-review/
│   ├── SKILL.md
│   └── docs/{01-state-and-review.md, 02-fix-and-rotation.md}
└── src/ndf/
    ├── core/route/launch_scripts.py
    ├── progress/plan_runs.py
    ├── testing/
    │   ├── related.py *
    │   ├── means.py
    │   └── slots.py
    └── domains/
        ├── crossrefactor/{tests_decide.py, scope.py}
        └── crossreview/
            ├── cli.py
            ├── store.py
            ├── settings.py
            ├── rounds_decide.py *
            ├── round_tests.py *
            ├── round_ci.py *
            ├── drive.py
            ├── finish_decide.py
            ├── fixer.py
            ├── criteria_decide.py
            ├── round_scope.py
            ├── scope_decide.py
            ├── changes.py
            ├── reviewing.py
            ├── seats.py
            ├── journal.py
            ├── leftover_decide.py
            └── report_decide.py
docs/glossary/{glossary.json, ndf-cross-review.md}
docs/glossary.md
```

依存の向き: `cli` → `drive` → `rounds_decide`・`round_tests`・`round_ci`・`reviewing`・`fixer`・`journal`・`round_scope`・`changes` → `store` の一方向である。`rounds_decide` は `finish_decide` と `criteria_decide` の定数と純粋な関数だけを読み、状態もファイルも読まない。`round_tests` と `round_ci` は `drive` を import せず、必要な値を Protocol（`TestRun`・`CiPort`）で受ける。`ndf.testing.related` は `crossreview` も `crossrefactor` も import せず、両方から呼ばれる。`store` は `crossreview` のほかのモジュールを import しない。このため循環は無い。集約と型の関係は設計文書の「ドメインモデル」と「データ構造」を指し、ここでは描き直さない。

表のパスは `plugins/ndf/` からの相対である。用語集の 2 つ（`docs/glossary/`）だけは、リポジトリの根からの相対である。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `src/ndf/domains/crossreview/store.py` | 変更 | 保存先の決定・状態のロック・状態の読み書き・11.0.54 からの移行・古い保存先の掃除 | `ndf.contracts.facts`・`ndf.contracts.limits`・`fcntl` | モジュール `store`、`Layout`・`Held`・`Opened`・`LockTimeout`・`LockMisuse`・`StateUnreadable` | 新設: `layout_for`・`resolve`・`state_lock`・`open_state`・`progress_broken`・`write_state`・`migrate_legacy`・`sweep`。変更: `state_pr`・`record_current` |
| `src/ndf/domains/crossreview/cli.py` | 変更 | 入り口でロックを取り、保存先を省いた起動の保存先を決める | `store`・`drive`・`report_decide`・`round_ci` | モジュール `cli`、`Hub` | 新設: `_layout`・`_state_session`。変更: `_ready`・`cmd_run`・`cmd_report`・`cmd_state`・`cmd_fix_gate`・`cmd_ingest`・`cmd_scope`・`_post_report`・`_publish`・`_file_leftovers`・`_emit_verdict`・`_with_state`・`_run_parser`・`_github_hub` |
| `src/ndf/domains/crossreview/settings.py` | 変更 | 保存先の検査を、番号の対応とロックのディレクトリまで広げる | `store` | モジュール `settings` | 変更: `outside_checkout` |
| `src/ndf/domains/crossreview/rounds_decide.py` | 新設 | 起動の扱い・ラウンドの種類（通常ラウンドか延長ラウンド）・最後のラウンド・修正の前の判定・終わり方を決める純粋な関数 | `finish_decide`・`criteria_decide` | モジュール `rounds_decide`、`Slot`・`Start`・`RoundPlan`・`PreFix` | `plan`・`next_slot`・`critical_like`・`pre_fix`・`ending`・`tests_resume`・`normalize_legacy` |
| `src/ndf/domains/crossreview/round_tests.py` | 新設 | 関連するテストを選んで実行し、失敗を修正担当に直させて記録を作る | `ndf.testing.related`・`ndf.testing.scoped`・`ndf.testing.slots`・`ndf.testing.means`・`ndf.adapters.git` | モジュール `round_tests`、`TestRun`・`Selection`・`Executed`・`NotRun` | `approved_suites`・`may_run_locally`・`settings_hash`・`select`・`launchable`・`execute`・`status_of`・`carried_of`・`run_round_tests` |
| `src/ndf/domains/crossreview/round_ci.py` | 新設 | ラウンドの始めに PR の先頭のコミットの必須のチェックを 1 回読み、修正担当への入力にする | `ndf.adapters.ci`・`ndf.testing.declared`・`ndf.testing.means` | モジュール `round_ci`、`CiPort`・`CiInput` | `ci_names`・`read_round_ci`・`ci_input` |
| `src/ndf/domains/crossreview/drive.py` | 変更 | ラウンドを計画どおりに回し、テストの成功を条件に終わり方を決める | `rounds_decide`・`round_tests`・`round_ci`・`store` ほか | モジュール `drive`、`Outcome`・`_Run` | 新設: `_round_tests`・`_sign_off`・`_record_fixes`・`_origins`・`_tests_resume`。変更: `drive`・`_start`・`_drive_rounds`・`_round`・`_fix_required`・`_reusable`・`_round_record`・`_verdict`・`_save`・`_keeping`・`_ingest_pending`・`_round_ranges`・`_round_diffs` |
| `src/ndf/domains/crossreview/finish_decide.py` | 変更 | `signed_off`・`test_failed` とテストの停止理由を結果に反映する | — | モジュール `finish_decide`、`Review` | 変更: `_finish`・`as_review`・`summary_of`。定数 `SIGNED_OFF`・`TEST_FAILED` を足す |
| `src/ndf/domains/crossreview/fixer.py` | 変更 | 修正担当への指示にテスト・CI・自己レビューを足し、結果の自己レビューを読む | `criteria_decide`・`store` | モジュール `fixer`、`FixInput` | 変更: `_fix_prompt`・`run_fixer`・`take_fix`・`consume`・`merge_fix` |
| `src/ndf/domains/crossreview/criteria_decide.py` | 変更 | 修正担当への指示の定型文を表から読む | `contracts/data/review-criteria.json` | モジュール `criteria_decide` | 新設: `fixer_tests_by_run`・`fixer_failure_lines`・`fixer_self_review`。削除: `fixer_ci_only` |
| `src/ndf/domains/crossreview/round_scope.py` | 変更 | 差分の起点に責了としたコミットを含める | `scope_decide`・`changes` | モジュール `round_scope` | 新設: `start_of`。変更: `read_since` |
| `src/ndf/domains/crossreview/scope_decide.py` | 変更 | 前回の結果を返す条件にテストの記録と責了を足す | — | モジュール `scope_decide` | 新設: `reusable_record` |
| `src/ndf/domains/crossreview/changes.py` | 変更 | マージ先のマージを行の単位で差し引いた差分と、指摘の行の出所を作る | `ndf.adapters.git` | モジュール `changes`、`MergedDiff` | 新設: `merged_since`・`attribution`・`blame_lines`。削除: `since_diff`・`since_files`・`_pr_paths`・`_added_paths` |
| `src/ndf/domains/crossreview/reviewing.py` | 変更 | 相手役への指示に確かめ直しの指摘を足し、席ごとの `resolved` を返す | `seats`・`journal`・`changes` | モジュール `reviewing`、`Reviewed`・`Prepared` | 変更: `review_prompt`・`review_round`・`_fill_seats`・`pending`・`kept`・`write_since_diff` |
| `src/ndf/domains/crossreview/seats.py` | 変更 | 相手役の回答から `resolved` を読む | `ndf.core.converge.participants` | モジュール `seats`、`_SeatResult` | 変更: `_seat_result`・`launch_reviewers` |
| `src/ndf/domains/crossreview/journal.py` | 変更 | 確かめ直しの対象・回答による「直した」・マージ先の帰属による `parked`・出所を指摘の行へ書く | `leftover_decide`・`changes` | `FindingJournal` | 新設: `recheck_rows`・`apply_resolved`・`park_merged`・`mark_origins` |
| `src/ndf/domains/crossreview/leftover_decide.py` | 変更 | `parked` の理由に、マージ先の変更の 2 つ（`PARKED_BASE`・`PARKED_UNKNOWN`）を足す | — | モジュール `leftover_decide` | 変更: `_parked_reason` |
| `src/ndf/domains/crossreview/report_decide.py` | 変更 | 記録のコメントと結果 JSON に責了・テスト・出所・枠を載せる | — | モジュール `report_decide` | 新設: `result_outputs`。変更: `comment`・`_round_rows`・`final_of` |
| `src/ndf/testing/related.py` | 新設 | 変えたファイルから対応するテストのファイルを選ぶ（cross-review と cross-refactoring が共用）。git は読まない（規則 child-deps）。追跡されるファイルの一覧は呼び出し元が渡す | — | モジュール `related`、`PickedTests` | `is_test_file`・`module_names`・`imports_of`・`names_match`・`tests_for_change`・`picked_in` |
| `src/ndf/testing/means.py` | 変更 | テストの設定のハッシュを外から呼べるようにする | — | モジュール `means` | 変更: `_digest` を `suites_digest` に改名して公開 |
| `src/ndf/testing/slots.py` | 変更 | テストのコマンドへ渡す環境変数を許可の一覧に絞れるようにする（設計文書の決定 5「PR のコードを手元で実行する条件」） | — | モジュール `slots` | 新設: `child_env`。変更: `run_command`（引数 `env` を足す） |
| `src/ndf/domains/crossrefactor/tests_decide.py` | 変更 | 選び方の本体を `related` へ移し、cross-refactoring だけの関数を残す | `ndf.testing.related` | モジュール `tests_decide` | 削除（`related` へ移す）: `is_test_file`・`module_names`・`imports_of`・`_imported`・`_stem`・`names_match`・`PickedTests`・`_tests_of`・`_parsed_imports`・`_import_index`・`tests_for_change` |
| `src/ndf/domains/crossrefactor/scope.py` | 変更 | 作業場所からテストを選ぶ処理を、`tracked(work, ["."])` で追跡されるファイルを一覧にして `related.picked_in` へ渡すだけにする | `ndf.testing.related` | モジュール `scope` | 変更: `tests_for_change` |
| `src/ndf/core/route/launch_scripts.py` | 変更 | 既定のレビューの起動から `--state-dir` を外し、工程の世代を `--gate-rejections` で渡す（設計文書の決定 4） | — | モジュール `launch_scripts` | 変更: `review_command`。削除: `REVIEW_STATE` |
| `src/ndf/progress/plan_runs.py` | 変更 | プランの組み立てに、工程の世代（`StepProgress.generation`。承認ゲートの `request_changes` で 1 つ上がる）をレビューの起動の引数として渡す | — | モジュール `plan_runs` | 変更: プランの引数（`args`）に `gate_rejections` を足す |
| `contracts/templates/impl.json` | 変更 | 差分のレビューのステップをやめ、`review` の成功で未解決のフラグを消す | — | — | ステップ `review`・`review-head`・`head-reviewed`・`resolved` を変更、`review-delta`・`mark-delta-unresolved` を削除。決定 14 を範囲に入れると決まったときは、`review` の前に、マージ先が進んでいればマージするステップと `ci` の待ちを置く。入れるかは、設計文書の「設計の承認で確かめること」の点 5 で、設計の承認のときに承認する人が決める（実装計画の Task 15「レビューの前にマージ先のマージと CI の待ちを置く」） |
| `contracts/templates/design.json` | 変更（決定 14 を範囲に入れると決まったときだけ） | `review` の前に、マージ先が進んでいればマージするステップと `ci` の待ちを置く | — | — | ステップ `review` の前に `base-sync`（マージ先が進んでいるとき）・`ci` を足す。レビューの後の `conflict-check`・`ci` は残す |
| `contracts/data/review-criteria.json` | 変更 | 修正担当への定型文を置き換える | — | — | キー `fixer_ci_only` を `fixer_tests_by_run` に置き換え、`fixer_test_failed`・`fixer_ci_failed`・`fixer_self_review` を足す |
| `contracts/domains/locations.json` | 変更 | 状態の保存先の行を足す | — | — | 行 `cross-review-state`（`root: main`・`path: .ndf/cross-review`・`tracked: false`。`root: main` は、既定ブランチの worktree（メインディレクトリ）の根を起点にし、どの worktree から読み書きしても同じ位置になる） |
| `contracts/limits/cross-review.extension-rounds.json` | 新設 | 予備延長枠の基本の大きさ（2。設計文書の決定 4） | — | — | `count` |
| `contracts/limits/cross-review.state-keep-days.json` | 新設 | 古い保存先を消すまでの日数（30） | — | — | `count` |
| `contracts/limits/cross-review.state-lock.json` | 新設 | 状態のロックを待つ上限の秒（900） | — | — | `lock` |
| `contracts/limits/cross-review.test-fix-attempts.json` | 新設 | テストの修正を試す回数（2） | — | — | `count` |
| `contracts/limits/test-run.test.json` | 変更 | テスト 1 回の上限を cross-review も読む | — | — | `read_by` に `ndf.domains.crossreview.round_tests` を足す |
| `contracts/schemas/io/cross-review.result.schema.json` | 変更 | `items` の `kind` に `test` を足す | — | — | — |
| `contracts/schemas/io/cross-review.args.schema.json`・`docs/contracts/commands.md` | 変更（生成） | `--state-dir` を必須から外した引数の定義を反映する | `cli._parser` | — | — |
| `skills/cross-review/SKILL.md`・`skills/cross-review/docs/01-state-and-review.md`・`skills/cross-review/docs/02-fix-and-rotation.md` | 変更 | 保存先・通常ラウンドと延長ラウンド・責了と、PR を巻き直した（閉じて出し直した。`02-fix-and-rotation.md` の「PR を巻き直す」）後に `run` を打ち直す手順を書き直す | — | — | — |
| `docs/glossary/glossary.json`・`docs/glossary/ndf-cross-review.md` | 変更 | 設計文書の「用語」の 4 語を反映する | — | — | — |

## 保存先の決定（`store`・`cli`・`settings`）

満たす決定: 決定 1・12・13、不変条件 I1・I5・I6、受け入れ条件 3・10

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `layout_for` | `store.py` | 新設 | `(state_dir: Optional[Path], repo_slug: str, main: Path) -> Layout` | `--state-dir` があればそれを PR の保存先そのものとし、無ければ表の行 `cross-review-state` の下の `<所有者>/<リポジトリ>`（小文字）を根にした配置を返す |
| `resolve` | `store.py` | 新設 | `(layout: Layout, pr: int) -> StateRef` | 設計文書「データ構造」の引き方 1〜3 で、渡された番号から元の番号の `StateRef` を決める。ロックは取らない |
| `state_lock` | `store.py` | 新設 | `(layout: Layout, pr: int, command: str) -> ContextManager[Held]` | 元の番号のロックを `fcntl.flock` で取り、取った後に引き直して元の番号と inode を確かめ、持ち主の情報を書く |
| `open_state` | `store.py` | 新設 | `(held: Held, layout: Layout, pr: int, max_rounds: int) -> Opened` | ロックの下で状態を開き、壊れた状態の退避・11.0.54 からの移行・止まった番号の更新の続きを済ませた状態と注意を返す |
| `progress_broken` | `store.py` | 新設 | `(data: Mapping[str, Any]) -> Optional[str]` | 進みを復元できない内容（決定 12 の表の 1 行目）なら理由を、復元できれば None を返す |
| `write_state` | `store.py` | 新設 | `(held: Held, ref: StateRef, data: dict[str, Any]) -> None` | ロックの文脈の元の番号を確かめてから状態ファイルを書く |
| `migrate_legacy` | `store.py` | 新設 | `(held: Held, layout: Layout, pr: int, max_rounds: int) -> Optional[Migrated]` | 決定 13 の手順 1〜6 で、11.0.54 までの保存先から 1 件を選んで新しい保存先へ移す |
| `sweep` | `store.py` | 新設 | `(layout: Layout, now: datetime, pr_closed: Callable[[int], Optional[bool]]) -> list[str]` | 決定 1 の条件に当たる古い PR の保存先・番号の対応・ロックのファイルを消し、消した PR と注意を返す |
| `state_pr` | `store.py` | 変更（責務） | `(state_dir: Path, pr: int) -> StateRef` | PR の保存先の中の `pr` の名前の状態ファイルだけを引く。ほかのファイルを `glob` で開く探し方をやめる |
| `record_current` | `store.py` | 変更（シグネチャ） | `(held: Held, layout: Layout, ref: StateRef, current_pr: int) -> StateRef` | 番号の対応のファイルを先に、状態ファイルの `current_pr`・`current_seq` を後に書く |
| `_layout` | `cli.py` | 新設 | `(args: argparse.Namespace) -> Layout` | 引数の `--state-dir`・`--repo`・作業場所の origin から配置を決める |
| `_state_session` | `cli.py` | 新設 | `(args: argparse.Namespace, command: str, max_rounds: int) -> ContextManager[Session]` | `report`・`merge-fix`・`fix-gate`・`state-file` の始めにロックを取って状態を開き、終わりに外す |
| `_ready` | `cli.py` | 変更（シグネチャ） | `(args: argparse.Namespace, stack: ExitStack) -> tuple[RunConfig, Optional[str], Held, Opened] \| int` | `run` の入り口でロックを取り、`cfg.state_dir` を PR の保存先・`cfg.pr` を元の番号に置き換えた設定を返す |
| `cmd_run`・`cmd_report`・`cmd_state`・`cmd_fix_gate`・`cmd_ingest` | `cli.py` | 変更（責務） | 今のまま | 入り口の 1 か所でロックを取り、内部の関数へ `Held` を渡す。`cmd_run` は始めに `store.sweep` を呼ぶ |
| `cmd_scope` | `cli.py` | 変更（責務） | 今のまま | 読むだけなのでロックを取らず、`store.resolve` で状態を引く |
| `_post_report`・`_publish`・`_file_leftovers` | `cli.py` | 変更（シグネチャ） | 先頭に `held: Held` を足す | 状態を書く箇所を `store.write_state` にする |
| `_with_state`・`_run_parser` | `cli.py` | 変更 | 今のまま | `--state-dir` を `required=False` にする。`_run_parser` に `--gate-rejections`（0 以上の整数。既定 0）を足す |
| `_github_hub` | `cli.py` | 変更（責務） | 今のまま | `Hub` に PR の状態の読み取り（`pr_closed`）と CI を読む関数（`ci`）を足す |
| `outside_checkout` | `settings.py` | 変更（責務） | 今のまま | PR の保存先に加えて、番号の対応とロックのディレクトリもレビューする worktree の外にあるかを確かめる |

- `layout_for`
  - 事前条件: `repo_slug` は `repo.resolve_target_repo` が返した `<所有者>/<リポジトリ>`
  - 事後条件: 既定の配置では `pr_dir(n)` が `<根>/<所有者>/<リポジトリ>/pr-<n>/`、`alias_path(n)` が `<根>/<所有者>/<リポジトリ>/aliases/pr-<n>.json`、`lock_path(n)` が `<根>/<所有者>/<リポジトリ>/locks/pr-<n>.lock` を返す。`--state-dir` の配置では `pr_dir(n)` がどの `n` でも `state_dir` で、番号の対応とロックは `state_dir/aliases/`・`state_dir/locks/` に置く
- `resolve`
  - 事後条件: 返す `StateRef.path` は `layout.pr_dir(origin)` の中の `cross-review-pr<origin>-state.json`。番号の対応のファイルは渡された番号の 1 つだけを開き、ほかの PR の状態ファイルは開かない
  - 副作用: 番号の対応のファイルと、引き方の 3 のときだけ 11.0.54 までの保存先の状態ファイルを読む
- `state_lock`
  - 事前条件: 同じプロセスが同じ元の番号のロックを持っていない
  - 事後条件: 抜けるまで、同じ元の番号の `state_lock` はほかのプロセスでも待つ。ロックのファイルには `{"command", "pid", "at"}` が書かれている
  - 副作用: `locks/` を作り、ロックのファイルを開いて書く
- `open_state`
  - 事後条件: `Opened.data` は I5 を満たす。`Opened.warnings` には退避・移行・番号の更新の続きの理由が載る。状態ファイルが無く移す元も無ければ、元の番号だけを持つ空の状態
  - 副作用: 状態ファイルの退避（`-broken-<時刻>`）・新しい保存先への書き込み・修正の結果ファイルのコピー
- `migrate_legacy`
  - 事後条件: 新しい保存先に状態ファイルがあり、`rounds[]` のすべてに `kind: normal` が書かれ（`rounds_decide.normalize_legacy`）、選ばなかった候補の未解決の指摘が足されている。元のファイルは残る
  - 副作用: 11.0.54 までの保存先（`ndf.progress.run_view.work_root` の親の `progress-work/`）を `cross-review-pr*-state.json` で探して読み、新しい保存先へ状態ファイル・番号の対応・修正の結果ファイルを書く
- `sweep`
  - 事後条件: 消したのは、最終更新から `cross-review.state-keep-days` を過ぎ、`pr_closed` が真を返した PR の保存先だけである。`pr_closed` が偽か None を返した保存先には `swept.json`（`{"checked_at": <時刻>}`）が書かれ、`checked_at` から `cross-review.state-keep-days` の日数が過ぎるまで `pr_closed` を呼ばない
  - 副作用: GitHub の PR の GET（`pr_closed` の中）・ディレクトリの削除・`swept.json` の書き込み

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `layout_for` | 対象のリポジトリが決まらない | `--repo` が無く origin も読めない | `repo.resolve_target_repo` の `RepoUnresolved` | 止める | `status: stopped`・`cause.kind: invalid`（今の `--repo` の形の誤りと同じ） | 何も書かない。`--repo` か `--state-dir` を渡して打ち直す |
| `resolve` | 番号の対応のファイルが JSON として読めない | 書きかけの手動の編集など | `read_object` の `StateBroken` | 既定値で続ける（対応が無いものとして 3 へ進む） | `warnings` に理由 | ファイルは残す。次の `record_current` が書き直す |
| `resolve` | 番号の対応のファイルを開けない | 権限・I/O の誤り（`OSError`） | `Path.read_text` | 止める | `precondition` | 何も書かない。直して打ち直す |
| `state_lock` | 上限の秒まで待ってもロックが取れない | 同じ PR の `run` が続いている | `flock(LOCK_EX \| LOCK_NB)` の繰り返しの時間切れ | 止める（`LockTimeout`） | `precondition`。理由にロックの持ち主のコマンド・プロセスの番号・取った時刻と「終わってから同じコマンドを打ち直す」を載せる | 何も書かない。打ち直せる |
| `state_lock` | 同じプロセスが同じ元の番号のロックを持っている | 実装の誤り（入り口を `run` の中から呼んだ） | プロセスの中の取得済みの番号の集合 | 止める（`LockMisuse` を送る。待ちに入らない） | トレースバック（実装の誤りとして CI のテストで落とす） | 不要 |
| `state_lock` | 開いたファイルが掃除で消された | 掃除が同じ PR の保存先を消した | `os.fstat` と `os.stat` の inode の比較か `FileNotFoundError` | 再試行（開き直して取り直す。待つ上限は通算） | 無し | 無し |
| `open_state` | 進みを復元できない内容 | 決定 12 の表の 1 行目 | `progress_broken` | 既定値で続ける（退避して空の状態） | `warnings` に退避先と理由 | 退避したファイルは残す |
| `open_state` | 状態ファイルを開けない | `OSError` | `read_object` の前の `Path.read_bytes` | 止める（`StateUnreadable`） | `precondition` | 退避しない。直して打ち直すと続きから |
| `write_state` | ロックの文脈と状態の元の番号が違う | 実装の誤り | `held.origin_pr != ref.origin_pr` | 止める（`LockMisuse`） | トレースバック | 書かない |
| `migrate_legacy` | 候補のファイルが読めない・壊れている | 11.0.54 の書きかけ | `read_object` の `StateBroken`・`OSError` | 既定値で続ける（その候補を外す） | `warnings` にパス | 元のファイルは触らない |
| `migrate_legacy` | 修正の結果ファイルの `pr` が合わないか、取り込みの関門が `INGEST` でない | 古い結果 | `read_fix_result` の `FixResultMismatch`・`fixgate_decide.require_fix_for_changes` | 既定値で続ける（コピーしない） | `warnings` にパスと理由 | 元のファイルは残る |
| `migrate_legacy` | 手順 5 と 6 の間で止まった | プロセスの停止 | 次の起動で新しい保存先に状態ファイルが無い | 再試行（手順 1 からやり直す） | 無し | 同じ結果ファイルを同じ名前へコピーし直す（中身が同じ） |
| `record_current` | 手順 2 と 3 の間で止まった | プロセスの停止 | 次の `open_state` で、対応の `seq` が `current_seq` より大きい | 既定値で続ける（3 を書いて直す） | `warnings` に「止まった番号の更新を直した」 | 無し |
| `sweep` | PR の状態の GET が失敗する | ネットワーク・権限・PR が無い | `pr_closed` が None を返す | 既定値で続ける（消さずに `swept.json` を書く） | 無し | 日数が過ぎた後の起動で読み直す |
| `sweep` | 消している PR のロックが取れない | その PR を処理中 | `flock(LOCK_NB)` の失敗 | 既定値で続ける（その PR を消さない） | 無し | 次の起動で再び候補になる |
| `sweep` | ディレクトリを消せない | `OSError` | `shutil.rmtree` | 既定値で続ける | `warnings` にパス | 次の起動で再び候補になる |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `resolve` | 引き方の 1: `pr_dir(pr)` に状態ファイルがある | その状態ファイル |
| `resolve` | 引き方の 2: 無く、`alias_path(pr)` が読めてその `pr` の保存先に状態ファイルがある | 対応の元の番号の状態ファイル |
| `resolve` | 引き方の 3: どれにも当たらず既定の配置で、11.0.54 の候補に `pr` か `current_pr` が渡された番号のものがある | 候補の `pr` を元の番号にした、まだ無い状態ファイルのパス（`open_state` が移す） |
| `resolve` | 引き方の 3: どれにも当たらない | 渡された番号を元の番号にした、まだ無い状態ファイルのパス |
| `open_state` | 新しい保存先に状態ファイルがあり、`progress_broken` が None | そのまま読む。番号の対応の `seq` が `current_seq` より大きければ続きを書く |
| `open_state` | 状態ファイルがあり、`progress_broken` が理由を返す | 退避して空の状態 |
| `open_state` | 状態ファイルが無く、`migrate_legacy` がコピーした | コピーした状態（`progress_broken` を当て、壊れていれば退避して空の状態） |
| `open_state` | 状態ファイルが無く、移す元も無い | 空の状態。PR に自分の記録のコメントがあれば `drive._drive_rounds` が `warnings` に載せる（決定 12） |

- `state_lock` の繰り返しの終わる条件: 取れたとき、`cross-review.state-lock` の秒を過ぎたとき。待つ間隔は 0.5 秒で、内部の定数に置く
- `state_lock` は元の番号を引いてからロックを取るので、取った後に `resolve` をもう一度呼び、元の番号が変わっていればロックを外して取り直す。取り直しは 3 回までで、超えたら `LockTimeout` と同じ `precondition` で止まる
- `migrate_legacy` の計算量の注意: 探す範囲は `progress-work/` の下だけで、名前の照合だけで候補を絞ってから読む。候補は同じ PR のものに限るので、読むのは数件である

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Layout` | 型（`root: Optional[Path]`・`explicit: Optional[Path]` と、`pr_dir`・`alias_path`・`lock_path` のメソッド） | `store.py` | — |
| `Held` | 型（`origin_pr: int`・`fd: int`・`path: Path`） | `store.py` | — |
| `Opened` | 型（`ref: StateRef`・`data: dict`・`warnings: tuple[str, ...]`） | `store.py` | — |
| `Migrated` | 型（`source: Path`・`fix_result: Optional[Path]`・`added: int`） | `store.py` | — |
| `Session` | 型（`layout: Layout`・`held: Held`・`opened: Opened`） | `cli.py` | — |
| `CURRENT_SEQ` | 定数（状態ファイルのキー `current_seq`） | `store.py` | — |
| `STATE_LOCK` | 定数（上限の名前 `cross-review.state-lock`） | `store.py` | 900 秒（`contracts/limits/`） |
| `KEEP_DAYS` | 定数（上限の名前 `cross-review.state-keep-days`） | `store.py` | 30 日（`contracts/limits/`） |
| `LOCK_POLL` | 定数 | `store.py` | 0.5 秒 |
| 保存先の行 `cross-review-state` | 設定値 | `contracts/domains/locations.json` | `main` の `.ndf/cross-review` |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ PR の `run`・`report`・`merge-fix`・`fix-gate`・`state-file --current` | 状態ファイル・番号の対応・修正の結果ファイル | 入り口で `state_lock`（元の番号ごと）。公開のロック（`write_gate.pr_lock`）は状態のロックの後に取る | 状態ファイルは一時の名前から置き換える（`write_object`）。止まっても次の起動が続きから始める |
| `run` の掃除と、別の PR の処理 | 消す PR の保存先・ロックのファイル | 消す PR ごとに `flock(LOCK_NB)`。取れなければ消さない | 消す順は保存先 → 番号の対応 → ロックのファイル。途中で止まっても次の起動で再び候補になる |
| `run` の掃除と、消された PR のロックを待つ処理 | ロックのファイルの inode | 待つ側が取った後に inode を比べて開き直す | 無し |
| 2 つの処理の同じ PR の移行 | 新しい保存先 | 移す前にロックを取り、ロックの下で状態ファイルの有無を確かめ直す | 状態ファイルを最後に書くので、途中で止まれば次の起動が手順 1 からやり直す |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `open_state` | 退避した理由と退避先・移行した元のパス・番号の更新の続き | 結果 JSON の `warnings` | 状態ファイルの中身 |
| `state_lock` | ロックの持ち主（コマンド・プロセスの番号・取った時刻） | ロックのファイル・`precondition` の理由 | 引数の値（秘密を含みうる） |
| `sweep` | 消せなかったパス | 結果 JSON の `warnings` | 消した PR の一覧（読み手がいない） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `layout_for` | `domains/backlog/state.py` の `state_dir`・`repo_key` | `grep -rn "facts.value(\"locations\"" src/ndf` | 使えない。リポジトリのキーを `__` で 1 つの名前にする形で、設計の `<所有者>/<リポジトリ>/` と違う。表の行の読み方（`facts.value("locations", <行>, "path")`）だけを倣う |
| `resolve` | 今の `state_pr` の `glob` の探し方 | `store.py` を読んだ | 使えない。ほかの PR の状態ファイルを開く（設計文書「データ構造」） |
| `state_lock` | `adapters/write_gate.pr_lock` が使う `slot_pool.lock`（ライブラリ `filelock` の `FileLock`）・`hooks/outbox.py` の `fcntl.flock` | `grep -rn "fcntl.flock\|def pr_lock" src/ndf` | `FileLock` は使えない。取った後に、開いたファイルとパスの今のファイルの inode を比べる手段を持たず、掃除がロックのファイルを消した後に別の inode のロックを取る問題（設計文書「データ構造」）を防げない。`fcntl.flock` を直に使い、呼び方（`LOCK_EX \| LOCK_NB` の繰り返しと `LOCK_UN`）は `hooks/outbox.py` に倣う |
| `open_state`・`progress_broken`・`write_state` | `read_object`・`write_object`・`_ref_of` | `store.py` を読んだ | 使う。判定と退避だけを足す |
| `migrate_legacy` | `pending_fix_result`・`read_fix_result`・`fixgate_decide.require_fix_for_changes` | `store.py`・`fixgate_decide.py` を読んだ | 使う |
| `sweep` | `test-slots.keep-days` の掃除（`ndf.testing.slots`） | `grep -rn "keep-days" src/ndf` | 使えない。日数だけで消し、PR の状態を問わない（決定 1 の採らなかった案） |
| `_layout`・`_state_session` | `_ready`・`_or_stop` | `cli.py` を読んだ | 使う。共通の部分を `_state_session` にまとめる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `layout_for` | 既定の配置で所有者とリポジトリが小文字になる | `--state-dir` を渡すと `pr_dir` がどの番号でも同じ | 対象のリポジトリが決まらないと `invalid` |
| `resolve` | 元の番号・出し直した後の番号のどちらでも同じパス | 対応のファイルが指す保存先に状態ファイルが無いと 3 へ進む | ほかの PR の状態ファイルが壊れていても止まらず、開かない。対応のファイルが壊れていると `warnings`。開けないと `precondition` |
| `state_lock` | 2 つ目の処理が待ち、1 つ目が抜けると取れる | 待つ上限を差し替えで短くし、超えると持ち主の情報つきの `precondition` | 同じプロセスの 2 回目で待たずに `LockMisuse`。消されたファイルで待っていた処理が開き直す |
| `open_state` | 状態をそのまま読む | ラウンドの番号が 1・2・4 と飛ぶと退避 | JSON でない・`rounds` が並びでない・`pr` が整数でないと退避。`OSError` は退避せずに `precondition` |
| `record_current` | 2 つのファイルに同じ `seq` | 状態ファイルの書き込みを例外で失敗させた後、新しい番号で引くと直る | 古い `seq` の対応で引くと `current_pr` を書き換えない |
| `migrate_legacy` | 通常と差分の 2 候補から後で読んだ方をコピーし、未解決の指摘を足す | 判定待ちの記録を持つ候補を先に選ぶ。`head` の祖先の関係が無ければ最終更新の新しい方 | `pr` の合わない結果ファイルをコピーしない。手順 5 と 6 の間で止めても次の起動で同じ結果 |
| `sweep` | 30 日を過ぎて閉じた PR を消す | 30 日の前日は消さない | open と読めない PR は残し、`swept.json` の日数の内は再び照会しない（照会の回数を数える差し替え） |

## ラウンドの計画（`rounds_decide`）

満たす決定: 決定 2・3・4、不変条件 I2・I4、受け入れ条件 1・4・5・8・9・20

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `plan` | `rounds_decide.py` | 新設 | `(rounds: Sequence[Mapping[str, Any]], pending: Optional[Mapping[str, Any]], max_rounds: int, reserve: int, rejections: int, recorded_rejections: int, reusable: bool) -> RoundPlan` | 設計文書「ラウンドの数え方」の起動の扱いの表を上から当て、起動の扱いと、PR を通した通常ラウンドと延長ラウンドの数を返す |
| `next_slot` | `rounds_decide.py` | 新設 | `(plan: RoundPlan, done: Sequence[Mapping[str, Any]], number: int, extend: Optional[str]) -> Optional[Slot]` | 記録済みのラウンドから、次のラウンドの番号・`kind`・`extended`・`last` を決める。回せなければ None |
| `critical_like` | `rounds_decide.py` | 新設 | `(open_: Sequence[Mapping[str, Any]], handed: Sequence[Any]) -> bool` | 決定 3 の「critical と同じに扱う項目」が 1 つでもあるかを返す |
| `pre_fix` | `rounds_decide.py` | 新設 | `(slot: Slot, reserve_left: int, critical: bool, needs_fix: bool) -> PreFix` | 設計文書「処理の流れ」の修正の前の判定 1〜3 を返す |
| `ending` | `rounds_decide.py` | 新設 | `(slot: Slot, pre: PreFix, critical: bool, fixed: bool, tests: str, self_review: bool) -> Optional[str]` | 「最後のラウンドと責了」の表で、ラウンドの終わり方（`finish_decide` の FINALS）か、次へ進むなら None を返す |
| `tests_resume` | `rounds_decide.py` | 新設 | `(last: Mapping[str, Any], head: str, same_conditions: bool) -> bool` | 決定 6 の「`not_run` の再開」の表で、止まったラウンドのテストから始めるかを返す |
| `normalize_legacy` | `rounds_decide.py` | 新設 | `(rounds: list[dict[str, Any]], pending: Optional[dict[str, Any]], max_rounds: int) -> None` | 決定 13 の「正規化」の表で、移したラウンドと判定待ちの記録に `kind`・`last`（判定待ちが延長なら `extended`）を書く |

- `plan`
  - 事前条件: `rounds` は `store.progress_broken` を通った並び。`reserve` は上限の宣言 `cross-review.extension-rounds` の値（2）。`rejections` は `--gate-rejections` の値（省略は 0）、`recorded_rejections` は状態の `gate_rejections`（無ければ 0）。`reusable` は `drive._reusable` の結果
  - 事後条件: `RoundPlan.rejections` は `max(rejections, recorded_rejections)` で、`drive` はこの値を状態の `gate_rejections` に書く。`RoundPlan.reserve` は `reserve + RoundPlan.rejections`。`normal_used`・`extension_used` は記録済みのラウンドの `kind` ごとの数で、記録から数え直すので戻らない。`rejections` が `recorded_rejections` より大きければ、`start` は `REJECTED`（前回の結果を返す条件を満たしていても）。`start` が `RESUME` のとき、`stopped_kind` と `stopped_extended` に止まったラウンドの `kind` と `extended`（通常ラウンドなら None）を書く
- `pre_fix`
  - 事前条件: `reserve_left` は、この修正を相手役が読む延長ラウンドを今のラウンドの後にあといくつ回せるかの数。呼び出し元の `drive._drive_rounds` が `RoundPlan.reserve - extension_used` から、`slot.kind` が `extension` なら 1 を引いて渡す（今のラウンドはまだ `rounds[]` に記録されておらず、`extension_used` に入っていないため）
  - 事後条件: `slot.last` が真で `critical` が真なら、`reserve_left` が 0 のときだけ `STOP`、1 以上なら `FIX`
- `next_slot`
  - 事前条件: 呼び出し元の `drive._drive_rounds` は、起動の最初に `_tests_resume` を `next_slot` より先に当てる。`_tests_resume` が真なら `next_slot` を呼ばず、止まったラウンドの記録の `round`・`kind`・`extended`・`last` のまま、そのラウンドのテストから続ける（ラウンドを足さないので予備延長枠を使わず、残りが 0 でも続ける）。したがって `next_slot` が受け取る `done` の最後のラウンドが `not_run` なら、`_tests_resume` は偽である。`extend` は延長ラウンドを足す理由（`rerun`・`rejected`・`resume`・`critical`）か None。同じ起動の中では、前のラウンドの `pre_fix` が `FIX` で `slot.last` が真なら `critical`。起動の最初の呼び出しでは、`RoundPlan.start` が `RERUN` なら `rerun`、`REJECTED` なら `rejected`。`RESUME` で止まったラウンドが修正の記録と `critical_like`（修正の前の判定で critical と同じに扱う項目があった最後のラウンドに書く印）を持てば `critical`。`last` が真というだけでは `critical` にしない。critical の無い修正の後で止まったラウンド（ラウンドのテストの途中で止まったラウンドなど）もあるからである。修正を送れなかったラウンドは `_fix_required` が `errored` にする。それ以外の `RESUME` で `RoundPlan.stopped_kind` が `extension` なら、`RoundPlan.stopped_extended`（止まった延長ラウンドの `extended` の値）。こうして、延長ラウンドで止まった後の再開は、通常ラウンドが残っていても延長ラウンドを 1 つ足す（設計文書「ラウンドの数え方」の起動の扱いの表）。引き継いだ値は `critical` のことがある。たとえば通常 4 ラウンド目と延長 1 で critical を直し、延長 2（`critical`）が相手役の CLI の誤りで `errored` になった後の再開では、`extend` は `critical` で予備延長枠の残りは 2 − 2 = 0 になる。このとき修正担当は `pre_fix` を通っており、止まった延長ラウンドの相手役はもう起動されていたので、実装の誤りではない。下の表のとおり None を返して人へ戻す
  - 不変条件の確かめ: `extend` が `critical` で予備延長枠が 0 のときに `ValueError` を送るのは、`done` の最後のラウンドが、修正の記録と `critical_like` を持つ `changes_required` のとき（critical の修正を読む延長ラウンドを今から足す場合）だけである。`pre_fix` は予備延長枠が残るときだけ `FIX` を返すので、この組み合わせは `pre_fix` を通さずに修正担当を起動したことを示す。最後のラウンドが `errored`・`incomplete_reviewers`、または `_tests_resume` が偽の `not_run` の延長ラウンドなら（止まった延長ラウンドの値を引き継いだ場合）、`ValueError` を送らずに None を返す。`_tests_resume` が真になる `not_run` の再開は `next_slot` より先に当たり、予備延長枠を使わないので、ここには来ない
  - 事後条件: 次の値を返す。表は上から順に当てる

    | 条件 | 返す値 |
    | --- | --- |
    | `extend` が None で、通常ラウンドが残っている | `kind: normal`。`last` は残りが 1 のときだけ真 |
    | `extend` が None で、通常ラウンドが残らない（通常ラウンドで止まった後の `RESUME` の再開） | `extend` を `resume` として下の行を当てる |
    | `extend` があり、予備延長枠が残っている | `kind: extension`・`extended: <extend>`・`last: True` |
    | `extend` があり、予備延長枠が残らない | None（`drive` は `max_rounds`・`incomplete` で返す）。延長ラウンドの再開で `critical` を引き継いだとき（最後のラウンドが `errored`・`incomplete_reviewers`、または `_tests_resume` が偽の `not_run`）も同じ。`ValueError` を送るのは上の「不変条件の確かめ」の場合だけ |

    延長ラウンドは、どれも最後のラウンドなので `last` は真である（設計文書の「最後のラウンドと責了」の表）

- `ending`
  - 事後条件: 次のとおり（上から順に当てる）
    - どのラウンドでも、テストが `failed` のままなら、下の 2 つより先に `test_failed`
    - 最後でないラウンド: 修正かテストの修正が入れば None（`changes_required` のまま次へ）、入らずテストが通れば `converged`
    - 最後のラウンド: `PreFix.STOP` なら終わり方 `max_rounds`（上限に達して止まる終わり方の値。引数の `max_rounds` とは別）。critical で修正が入れば None（延長ラウンドへ）。critical でなく、修正が入りテストが通り、自己レビューがあれば `signed_off`、自己レビューが無ければ `errored`。修正が入らずテストが通れば `converged`

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `plan` | 判定待ちの記録が `kind` を持たない | 正規化の漏れ（実装の誤り） | 記録のキーの確かめ | 止める（`ValueError` を送る） | `drive` が `precondition` に変える | 状態は変えない |
| `plan` | `--gate-rejections` が負の数 | 呼び出しの誤り | 引数の確かめ（`cli`） | 止める | `status: stopped`・`cause.kind: invalid` | 状態は変えない。正しい値で打ち直す |
| `next_slot` | `extend` が `critical` なのに予備延長枠が 0 で、`done` の最後のラウンドが修正の記録と `critical_like` を持つ `changes_required`（延長ラウンドの再開で `critical` を引き継いだときは当たらず、None を返す） | `pre_fix` を通さずに修正担当を起動した（実装の誤り） | 数の確かめ | 止める（`ValueError`） | `drive` が `precondition` に変える | 状態は変えない |
| `ending` | 自己レビューが無いのに責了の条件に当たる | 修正担当が `self_review` を書かなかった | 引数 `self_review` | 呼び出し元へ返す（`errored`） | `status: stopped`・`work_stopped`（今の `errored` と同じ） | 次の起動は再開 |

### 処理の手順

`plan` は設計文書「ラウンドの数え方」の起動の扱いの表、`ending` は「最後のラウンドと責了」の表、`normalize_legacy` は決定 13 の 2 つの表を、そのまま上から順に当てる。表を関数の中に書き直さず、テストで表の行ごとに縛る。表に無い組み合わせは次のとおりとする。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `plan` | 最後のラウンドが `changes_required` で修正の記録を持たない（この設計で回したラウンド。`last` を持つので、決定 13 で移したラウンドと見分けられる） | `RESUME`（`errored` と同じ行。取り込み待ちの結果ファイルは `_ingest_pending` が先に取り込むので、ここに来るのは取り込みの後に修正の記録が無いときだけ） |
| `pre_fix` | `critical` が偽で `needs_fix` も偽 | `PreFix.TEST`（修正担当を起動しない） |
| `ending` | 修正の前の判定が `TEST` で、テストの修正が入った | 修正の入ったラウンドとして扱う（収束にしない） |

- 繰り返しの終わる条件: `drive._drive_rounds` は `next_slot` が None を返すか、`ending` が終わり方を返したときに止まる。`next_slot` は記録の数から決まるので、PR を通した総数は `--max-rounds` と予備延長枠の大きさの和を超えない
- 起動の最初の `next_slot` が None のとき（延長ラウンドが要るのに予備延長枠が残らない）は、相手役も修正担当も起動せず、ラウンドを記録せずに `max_rounds`・`incomplete` で返す
- 設計の承認で、設計文書の「設計の承認で確かめること」の点 1（通常ラウンドの最後のラウンドで critical が残るときに延長ラウンドへ進むか）か点 2（予備延長枠を使い切った後に critical が残るときに人へ戻すか）にほかの案が選ばれたときは、`pre_fix` と `next_slot` の 2 つだけを変える（点 1 のほかの案 (a)「修正担当を起動せず、critical を人へ戻して止まる」なら、通常ラウンドの最後のラウンドの critical で `STOP` を返す）。点 4（変更要求で予備延長枠を足すのをどの承認ゲートに当てるか）で設計の承認ゲートだけと決まったときは、工程の組み立て（`plan_runs`）が設計の工程にだけ `--gate-rejections` を渡す

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Slot` | 型（`round: int`・`kind: str`・`extended: Optional[str]`・`last: bool`） | `rounds_decide.py` | — |
| `Start` | 型。設計文書「ラウンドの数え方」の起動の扱いの表に 1 つずつ対応する。`PENDING` は判定待ちのラウンドのやり直し、`FIRST` は最初の起動、`REUSE` は相手役を起動せずに前回の結果を返す起動、`REJECTED` は変更要求の後の掛け直し、`RERUN` は終わった後の掛け直し、`RESUME` は途中で止まった後の再開 | `rounds_decide.py` | — |
| `RoundPlan` | 型（`start`・`normal`・`reserve`・`rejections`・`normal_used`・`extension_used`・`stopped_kind`・`stopped_extended`。`normal` は `max_rounds`。`stopped_kind` と `stopped_extended` は `RESUME` のときに止まったラウンドの `kind` と `extended` で、`next_slot` が延長ラウンドの再開を見分けるのに使う） | `rounds_decide.py` | — |
| `PreFix` | 型（`STOP`・`FIX`・`TEST`） | `rounds_decide.py` | — |
| `NORMAL`・`EXTENSION` | 定数（`rounds[].kind` の値） | `rounds_decide.py` | — |
| `RERUN`・`REJECTED_BY_GATE`・`RESUMED`・`CRITICAL_FIXED` | 定数（`rounds[].extended` の値 `rerun`・`rejected`・`resume`・`critical`） | `rounds_decide.py` | — |
| `cross-review.extension-rounds` | 上限の宣言（キー `count`） | `contracts/limits/cross-review.extension-rounds.json` | 2 |
| `CRITICAL` | 定数（重要度の名前） | `contracts/data/review-criteria.json` の重要度の尺度から `criteria_decide` が読む | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `plan`・`next_slot` | `drive._drive_rounds` の `range(first, first + cfg.max_rounds)` | `drive.py` を読んだ | 使えない。数を起動ごとに数え、ラウンドの種類を持たない |
| `plan` の `reserve` | `ndf.contracts.limits` の宣言の読み方（`cross-review.test-fix-attempts` と同じ） | `contracts/limits/` を読んだ | 使う。宣言のファイルを 1 つ足す |
| `critical_like` | `criteria_decide.severity_of`・`criteria_decide.blocking`・`journal.handable` | `criteria_decide.py`・`journal.py` を読んだ | 使う。重要度の読み方はそのまま使い、critical か None かの判定だけを足す |
| `pre_fix`・`ending` | `drive._verdict`・`fixgate_decide.require_fix_for_changes` | `drive.py`・`fixgate_decide.py` を読んだ | 使えない。最後のラウンドの区別とテストの条件を持たない。`oscillation.returned` の振動の判定は `drive._verdict` に残して先に当てる |
| `tests_resume` | `scope_decide._matches` | `scope_decide.py` を読んだ | 使う。条件が同じかは `drive` が `_matches` で決めて真偽で渡す |
| `normalize_legacy` | 無し | `grep -rn "\"kind\"" src/ndf/domains/crossreview` | 新しく書く |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `plan` | 起動の扱いの表の行ごとに 1 件（設計文書の例の各行を含む） | 上限 4 で通常 3 を記録して `changes_required`・修正あり・`last` 偽 → `RESUME` で通常の残り 1。`rejections` が記録より 1 大きければ、前回の結果を返す条件を満たしていても `REJECTED`。`rejections` が記録より小さければ記録の値を使う | `last` を持たない移したラウンドの `changes_required` は `RERUN` |
| `next_slot` | 通常ラウンドの `--max-rounds` 番目だけ `last` が真 | 通常 2 で収束した後の `rerun` は、通常ラウンドが残っていても `kind: extension`。通常 4 の後の `RESUME` は `extended: resume`。通常 2・延長 1（`rerun`）で延長ラウンドが `errored` の後の `RESUME` は、通常ラウンドが残っていても `kind: extension`・`extended: rerun`。延長 2 を記録した後は、変更要求が無ければ None、変更要求 1 なら `extended: rejected` を 1 つ返す。通常 4・延長 1（`critical`）・延長 2（`critical`、`errored`）の後の `RESUME`（`extend` は引き継いだ `critical`、予備延長枠の残り 0）は None で、`ValueError` にならない。通常 4・延長 1（`critical`）・延長 2（`critical`、テストが `not_run`・`wait_timeout`）の後に同じ HEAD・同じ条件で再開すると、`_drive_rounds` は `next_slot` を呼ばずに延長 2 のテストから続け、`max_rounds`・`incomplete` にならない。同じ例でコミットを足して再開したとき（`_tests_resume` が偽）は None | 最後のラウンドが修正の記録を持つ `changes_required` で、`extend` が `critical`、予備延長枠が 0 なら `ValueError` |
| `critical_like` | critical の行・重要度の無い行・足すべき内容のどれか 1 つで真 | major だけなら偽 | 尺度に無い重要度は真 |
| `pre_fix` | 判定 1〜3 の各行 | 予備延長枠 2 で critical がある最後のラウンドについて、次の 3 件。通常ラウンドの最後で延長の記録 0（`reserve_left` 2）なら `FIX`。延長ラウンドで延長の記録 0（今のラウンドを引いて `reserve_left` 1）なら `FIX`。延長ラウンドで延長の記録 1（今のラウンドを引いて `reserve_left` 0）なら `STOP` | — |
| `ending` | 「最後のラウンドと責了」の表の 4 行 | 指摘 0 件でテストの修正だけが入った最後のラウンドは `signed_off` | 自己レビューが無ければ `errored` |
| `tests_resume` | HEAD も条件も同じなら真 | HEAD が同じで相手役が違えば偽 | — |
| `normalize_legacy` | すべてのラウンドに `kind: normal` | 判定待ちの記録より前に記録済みのラウンドが 3 つ（上限 4）なら、判定待ちの記録は `normal`・`last` 真。4 つなら `extension`・`extended: resume` | — |

## 範囲（`round_scope`・`changes`・`reviewing`）

満たす決定: 決定 8、受け入れ条件 2・7・17・18

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `start_of` | `round_scope.py` | 新設 | `(g: git.Git, record: Mapping[str, Any], basis: scope_decide.Basis, head: str) -> str` | 起点に選んだラウンドの `head` か、条件を満たすときの `signed_off.commit` を返す |
| `read_since` | `round_scope.py` | 変更（責務） | 今のまま | 起点を `start_of` で決める |
| `merged_since` | `changes.py` | 新設 | `(g: git.Git, start: str, head: str, base: str) -> MergedDiff` | 起点より後にマージ先がマージされていれば、起点とマージ先をマージしたツリーから HEAD への差分を作り、衝突したファイルの塊を「帰属を判定できない」と記録する |
| `attribution` | `changes.py` | 新設 | `(merged: MergedDiff, path: str, line: Optional[int]) -> str` | 指摘の場所が、PR の変更（`pr`）・マージ先の変更（`base`）・判定できない（`unknown`）のどれかを返す |
| `since_diff`・`since_files`・`_pr_paths`・`_added_paths` | `changes.py` | 削除 | — | ファイルの単位の絞り込みをやめる（決定 8 の採らなかった案） |
| `write_since_diff` | `reviewing.py` | 変更（シグネチャ） | `(run: ReviewingRun, round_no: int, merged: changes.MergedDiff) -> Path` | `merged_since` の差分の本文を書く |
| `_round_ranges`・`_round_diffs` | `drive.py` | 変更（責務） | 今のまま | `merged_since` を呼び、`Prepared` に `MergedDiff` を持たせる |

- `merged_since`
  - 事前条件: `start` は HEAD の祖先。`base` は `--base`（`--follow-base` なら PR の今のマージ先）を取得したコミット
  - 事後条件: `b = merge-base(head, base)` が `start` の祖先なら、`MergedDiff.text` は `<start>..<head>` の差分で、`tree` は None。祖先でなければ、`git merge-tree --write-tree --name-only --no-messages <start> <b>` のツリーから HEAD への差分である。衝突したファイルは `<start>..<head>` の差分に置き換え、`unknown` にそのファイルの塊の HEAD の行の範囲を持つ
  - 副作用: `git merge-base`・`git merge-tree`・`git diff` の起動（作業場所と index は変えない）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `merged_since` | `git merge-tree` が終了コード 1 | 衝突 | 終了コード | 既定値で続ける（衝突したファイルだけ `<start>..<head>` にし、その塊を「帰属を判定できない」と記録する） | `warnings` に衝突したファイルの数 | 無し |
| `merged_since` | `git merge-tree` が 0・1 以外か、git が 2.38 より古い | 引数の誤り・git のバージョン | `GitError` | 止める | `precondition`（git のバージョンと理由） | 作業場所は変えていない。git を上げて打ち直す |
| `start_of` | `signed_off.commit` が HEAD の祖先でない | PR の巻き直し（閉じて出し直すこと）などで履歴が書き換わった | `g.is_ancestor` | 既定値で続ける（`rounds[].head` を起点にする） | 無し | 無し |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `start_of` | 記録が `signed_off` を持ち、今回の比較の条件で使え（`round_scope.read_origin` と同じ条件）、`signed_off.commit` が HEAD の祖先 | `signed_off.commit` |
| `start_of` | ほか | `record["head"]` |
| `attribution` | 行が `unknown` の範囲の中 | `unknown` |
| `attribution` | 行が `MergedDiff` の差分の追加か変更の行 | `pr` |
| `attribution` | 行が無い指摘 | `pr`（今の扱いのまま修正担当へ渡す） |
| `attribution` | ほか | `base` |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `MergedDiff` | 型（`text: str`・`tree: Optional[str]`・`rows: dict[str, frozenset[int]]`（HEAD の変更行）・`unknown: dict[str, tuple[range, ...]]`） | `changes.py` | — |
| `PARKED_BASE`・`PARKED_UNKNOWN` | 定数（`parked` の理由の文） | `leftover_decide.py` | 「マージ先の変更への指摘」・「マージ先の変更か判定できない」 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `start_of` | `round_scope.read_origin`・`scope_decide.origin_record` | `round_scope.py`・`scope_decide.py` を読んだ | 使う。選んだ記録から起点を取り出す部分だけを足す |
| `merged_since` | `changes._diff_files`・`_parsed_hunks`・`git.Git.diff_between`・`git.Git.merge_base` | `grep -n "def " src/ndf/adapters/git.py` | 使う。`merge-tree` の起動だけを `g.run` で足す（外部の調査の STD3） |
| `attribution` | `changes.commentable_lines`・`leftover_decide.location` | `changes.py`・`leftover_decide.py` を読んだ | 使う。行の範囲の読み方を倣う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `start_of` | 責了の後は `signed_off.commit` | 相手役が変わると `head` | 祖先でなければ `head` |
| `merged_since` | マージ先だけが変えたファイルと、同じファイルの別の行が差分に入らない（一時のリポジトリ） | マージが無ければ `<start>..<head>` と同じ | 衝突した組で、衝突しないファイルはツリーからの差分、衝突したファイルの塊が「帰属を判定できない」と記録される |
| `attribution` | PR の行は `pr`、マージ先だけの行は `base` | 塊の境界の行 | 「帰属を判定できない」と記録した塊の中は `unknown` |

## 関連するテストの選び方（`ndf.testing.related`）

満たす決定: 決定 5、受け入れ条件 15

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `is_test_file`・`module_names`・`imports_of`・`names_match`・`tests_for_change`・`PickedTests` | `testing/related.py` | 新設（`crossrefactor/tests_decide.py` から移す。中身は変えない） | 今の `tests_decide` のまま | 今の `tests_decide` の docstring のとおり |
| `picked_in` | `testing/related.py` | 新設（`crossrefactor/scope.py` の `tests_for_change` の本体を移す） | `(work: Path, changed: Sequence[str], tracked: Iterable[str]) -> PickedTests` | 呼び出し元が渡した追跡されるファイル `tracked` のうちテストのファイルを `work` から読み、`tests_for_change` で選ぶ。git は呼ばない（`ndf.testing` は `ndf.adapters.git` を読まない。規則 child-deps） |
| `tests_for_change` | `crossrefactor/scope.py` | 変更（責務） | 今のまま | `related.picked_in(work, changed, tracked(work, ["."]))` を返すだけにする。一覧にできないときは今の `tracked` のとおり `ScopeError` |
| `suites_digest` | `testing/means.py` | 変更（`_digest` の改名と公開） | `(suites: list[Mapping[str, Any]]) -> str` | 今の `_digest` のまま |

- 移した名前は `tests_decide` から `from ndf.testing.related import ...` で読み、`crossrefactor` のほかのモジュール（`drive.py`・`verify.py`・`cli.py`）の呼び方を変えない
- 追跡されるファイルの一覧づくりと、その失敗（`GitError`）の扱いは呼び出し元の責務である。cross-review では `round_tests.select` が `g.run("ls-files", "-z")` で一覧にして `picked_in(work, changed, tracked)` と呼び、`GitError` を `precondition` に変える。cross-refactoring では `scope.tests_for_change` が `scope.tracked` で一覧にする（`GitError` は `ScopeError` に変わる）
- `picked_in` は選んだファイルを辞書順に並べる（今の `tests_for_change` の `sorted`）。同じ差分とテストの一覧から、同じ並びが返る（条件 15）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `picked_in` | テストのファイルを読めない | 権限・バイナリ | 今の `_read` が None を返す | 既定値で続ける（名前の対応だけで選ぶ。`PickedTests.unreadable` に載る） | `round_tests` が `warnings` に載せる | 無し |
| `round_tests.select`（呼び出し元） | 追跡されるファイルを一覧にできない | git の誤り | `picked_in` を呼ぶ前の `git ls-files` の `GitError`（`picked_in` は git を呼ばないので、この失敗は起きない） | 止める | `round_tests` が `precondition` に変える | 打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `related` の 6 つ | `crossrefactor/tests_decide.py` | `grep -rn "tests_for_change\|is_test_file" src/ndf` | 移す（外部の調査の LIB3） |
| `picked_in` | `crossrefactor/scope.py` の `tracked`・`_read` | `scope.py` を読んだ | `_read` は移す。`tracked` は git を呼ぶので `scope.py` に残し、一覧を引数で受ける |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `picked_in` | Python のソースを import するテストと、名前の対応するテストが選ばれる | 変えたのがテストのファイルだけならそれ自身 | 読めないテストのファイルは `unreadable` |

今の `tests/domains/crossrefactor/test_scope_tests.py` は、import の先を `ndf.testing.related` に変えて通し続ける。

## ラウンドのテスト（`round_tests`）

満たす決定: 決定 5・6、不変条件 I3、受け入れ条件 12・13・14・15

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `approved_suites` | `round_tests.py` | 新設 | `(g: git.Git, base: str) -> tuple[Any, bool]` | マージ先のコミット `base` の `.ndf/project.json` から `test.suites` を読み、PR の HEAD の `test.suites` と違うかを添えて返す（違えば呼び出し元が `warnings` に載せる） |
| `may_run_locally` | `round_tests.py` | 新設 | `(cross_repo: bool, permission: Optional[str]) -> bool` | フォークでなく、権限が `admin`・`maintain`・`write` のどれかのときだけ真。権限を読めなかった（None）ときは偽 |
| `settings_hash` | `round_tests.py` | 新設 | `(suites: Any) -> str` | `approved_suites` が返した `test.suites` の設定の内容のハッシュを `means.suites_digest` で返す。作業場所の設定は読まない |
| `select` | `round_tests.py` | 新設 | `(work: Path, g: git.Git, start: str, head: str, carried: Sequence[str], suites: Any) -> Selection` | `<start>..<head>` で変わったファイルと引き継いだファイルから、テストのファイルとコマンドを決める |
| `launchable` | `round_tests.py` | 新設 | `(command: str, path_env: str) -> Optional[str]` | 決定 6 の「コマンドを始める前の確かめ」で、起動できない理由か、確かめない・確かめて通ったなら None を返す |
| `execute` | `round_tests.py` | 新設 | `(run: TestRun, sel: Selection, head: str, digest: str, previous: Sequence[Mapping[str, Any]]) -> list[Executed]` | 前の記録の成功を再利用しながらコマンドを 1 つずつテストのスロットで実行する |
| `status_of` | `round_tests.py` | 新設 | `(executed: Sequence[Executed], sel: Selection) -> str` | 決定 6 の表の上から順に `status` を決める |
| `carried_of` | `round_tests.py` | 新設 | `(previous: Optional[Mapping[str, Any]], digest: str) -> list[str]` | 前のラウンドのテストの記録から、成功していないファイルと、設定が変わったときの選んだファイルを返す |
| `run_round_tests` | `round_tests.py` | 新設 | `(run: TestRun, start: str, carried: Sequence[str], fix: Callable[[Sequence[Executed]], bool]) -> dict[str, Any]` | 選ぶ → 実行する → 失敗なら `fix` で直させて選び直す、を回数の上限まで回し、`rounds[].tests` の記録を返す |

- `may_run_locally`
  - 引数の出どころ: `drive` が `run` の起動の始めに 1 回だけ、`gh pr view --json isCrossRepository,author` と `gh api repos/{owner}/{repo}/collaborators/{login}/permission` を読み、結果を `_Run` に持つ。ラウンドごとには読み直さない。読み取りに失敗したときは `permission` を None として渡す（実行しない側へ倒す）
- `select`
  - 事後条件: `Selection.files` は `related.picked_in` の結果と `carried` の和を辞書順に並べたもの。`runs` は `scoped.scoped_runs(suites, files)`、`unrunnable` は、`files` のうち `scoped_runs` のどのコマンドにも入らなかった残りのファイルで、テストのファイルであるもの。`unmapped` は `PickedTests.unmapped` の数
  - 事前条件: `related.picked_in` は git を呼ばないので、`select` が `git ls-files -z` で追跡されるファイルを一覧にして `tracked` に渡す
  - 副作用: `git diff --name-only --no-renames <start> <head>` と `git ls-files -z` の起動・テストのファイルの読み取り
- `launchable`
  - 事後条件: 先頭が `名前=値` か、先頭の語が `$`・`` ` ``・`'`・`"`・`\`・`~`・`*`・`?`・`[` を含むか、シェルの組み込みか予約語なら None（確かめない）。`/` を含まない名前は `shutil.which(名前, path=path_env)` が None なら理由を返す。`/` を含むパスは `os.access(パス, X_OK)` が偽なら理由を返す。語の切り出しは `shlex.split` で、切り出せなければ None
- `execute`
  - 事前条件: `head` は作業場所の今の HEAD
  - 事後条件: 同じ `head`・同じ `digest`・同じコマンドの文字列で `passed` の記録が `previous` にあるコマンドは、実行せずに `reused: True`・`passed: True` で返す
  - 事前条件: `run.local_ok` が真。偽なら `execute` を呼ばず、`run_round_tests` が選んだファイルをすべて `unrunnable` に入れ、`untrusted: True` の記録を作る
  - 副作用: `slots.run_command(command, worktree, timeout, suites=run.suites, env=slots.child_env(os.environ, allow=run.env_allow))` の起動（テストのスロットの取得とテストのプロセス）。`suites` と `env_allow` はマージ先から読んだ設定で、作業場所の設定を読み直さない
- `slots.child_env`
  - 引数: `allow` は、マージ先の設定の `test.env_allow`（変数の名前の並び。末尾の `*` を許す）。`approved_suites` が `test.suites` を読むのと同じマージ先のコミットから読む。宣言が無ければ空
  - 事後条件: 引数の環境のうち、既定の許可の一覧（`PATH`・`HOME`・`USER`・`LOGNAME`・`SHELL`・`LANG`・`LANGUAGE`・`LC_*`・`TERM`・`TZ`・`TMPDIR`・`XDG_CACHE_HOME`・`XDG_DATA_HOME`・`VIRTUAL_ENV`）か `allow` に当たる名前の変数だけを持つ新しい辞書を返す（設計文書の決定 5「子のプロセスへ渡す環境変数を絞る」）。`run_command` は、`env` を受けたときはその辞書にテストのスロットの変数（`held.env`）を足して子へ渡し、`env` を省いたときは今のとおり `os.environ` を渡す（cross-refactoring の呼び出しは変えない）
- `run_round_tests`
  - 事後条件: 返す記録は設計文書「データ構造」の `rounds[].tests` の形で、`head` は最後にテストした HEAD。`status` が `passed`・`none`・`unrunnable` なら、最後の `head` で選んだ集合の全体が成功か再利用である（I3）
  - 副作用: `fix` の中の修正担当の起動とコミット

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `execute` | テストのスロットの空きを待ちきれない・メモリの監視が止めた | 同じマシンの別の作業 | `slots.Stopped`（`slots.CAUSE_OF` で `wait_timeout`・`infra_wait`） | 止める（`NotRun(cause)` を送る） | `status: stopped`・`cause.kind: wait_timeout` か `infra_wait`。`items` に止まったコマンド | テストは `not_run` で記録。同じ HEAD で打ち直すとそのラウンドのテストから続く |
| `execute` | 起動できない | `launchable` が理由を返す・`Popen` の `OSError`・終了コード 127 か 126 | `launchable`・`slots.run_command` の例外と終了コード | 止める（`NotRun("deps_missing")`） | `cause.kind: deps_missing`。`items` と `warnings` にコマンドと理由（名前か終了コード） | 同上。依存を用意して打ち直す |
| `execute` | 時間切れ | テストが `test-run.test` の秒を超えた | `subprocess.TimeoutExpired` | 呼び出し元へ返す（`failed` として記録。cross-refactoring の検証と同じ扱い） | 失敗したコマンドとして修正担当へ渡る | 子孫まで止めてある（`slots.run_command`） |
| `execute` | 中断（Ctrl+C） | 利用者の操作 | `KeyboardInterrupt` | 呼び出し元へ返す（そのまま送る） | 今の中断と同じ | スロットは返してある。打ち直すと続きから |
| `run_round_tests` | 回数を使い切っても失敗 | テストの修正が通らない | 試した回数と `cross-review.test-fix-attempts` の比較 | 呼び出し元へ返す（`status: failed`） | `drive` が `test_failed` で終える。`items` に失敗したコマンド | 修正のコミットは `drive` が push する |
| `run_round_tests` | `fix` が偽を返した | 修正担当が結果を書かない・送れない | `fix` の戻り値 | 呼び出し元へ返す（`status: failed`。試した回数に数える） | 同上 | 同上 |
| `select` | 差分のファイルか追跡されるファイルを一覧にできない | git の誤り | `GitError`（`git diff`・`git ls-files`） | 止める | `precondition` | 打ち直せる |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `status_of` | 実行したコマンドのどれかが失敗 | `failed` |
| `status_of` | 選んだコマンドが 1 件以上で、すべて成功か再利用 | `passed`（`unrunnable` のファイルが別にあってもよい） |
| `status_of` | 選んだコマンドが 0 件で、テストのファイルがある | `unrunnable` |
| `status_of` | 選んだコマンドが 0 件で、テストのファイルも無い | `none` |
| `carried_of` | 前の記録の `settings` が今の `digest` と同じ | 前の記録の失敗したコマンドのファイルと、`not_run` のときの選んだファイル |
| `carried_of` | 前の記録の `settings` が今と違う | 前の記録の `runs[]` のファイル・`unrunnable`・`carried` のすべて |

- `not_run` は `status_of` に来ない。`execute` が `NotRun` を送った時点で、`run_round_tests` が `status: not_run`・`cause` の記録を作って `NotRun` を送り直す
- 繰り返しの終わる条件: `status` が `failed` 以外になったとき、試した回数が `cross-review.test-fix-attempts`（2）に達したとき、`NotRun` を送ったとき。修正の後は、その時点の HEAD を `head` にして `select` から呼び直し、前の失敗のファイルを `carried` に残す
- 計算量の注意: `select` はテストのファイルをすべて読む（今の cross-refactoring と同じ）。1 回のテストの修正ごとに読み直すので、最大で 3 回読む

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `TestRun` | 型（Protocol: `cfg.worktree`・`g`・`warnings`・`note`・`suites`（マージ先から読んだ `test.suites`）・`env_allow`（同じコミットから読んだ `test.env_allow`）・`local_ok`（`may_run_locally` の結果）） | `round_tests.py` | — |
| `Selection` | 型（`runs`・`files`・`unrunnable`・`unmapped`・`carried`） | `round_tests.py` | — |
| `Executed` | 型（`suite`・`command`・`files`・`head`・`code`・`passed`・`reused`） | `round_tests.py` | — |
| `NotRun` | 型（例外。`cause: str`・`command: str`・`detail: str`） | `round_tests.py` | — |
| `FIX_ATTEMPTS` | 定数（上限の名前 `cross-review.test-fix-attempts`） | `round_tests.py` | 2（`contracts/limits/`） |
| `RUN_POLICY` | 定数（上限の名前 `test-run.test`） | `round_tests.py` | 900 秒（cross-refactoring の検証と同じ宣言） |
| `NOT_LAUNCHED` | 定数（起動できなかったとみなす終了コード） | `round_tests.py` | `(126, 127)` |
| `OUTPUT_TAIL` | 定数（修正担当へ渡す出力の末尾の行数） | `round_tests.py` | 80 行 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `settings_hash` | `means._digest` | `grep -rn "sha256" src/ndf/testing` | 使う（`suites_digest` に改名して公開） |
| `select` | `related.picked_in`・`scoped.scoped_runs`・`scoped.fill_paths` | `scoped.py` を読んだ | 使う |
| `launchable` | `shutil.which`・`os.access`・`shlex.split` | 標準ライブラリ | 使う。組み込みと予約語の一覧は `bash` の `compgen -b`・`compgen -k` の結果を定数に置く |
| `execute` | `slots.run_command`・`crossrefactor/verify._passes` | `grep -rn "run_command(" src/ndf` | `slots.run_command` を使う。`_passes` は成否だけを返し、`Stopped` と終了コード 127・126 を分けないので使わない |
| `status_of`・`carried_of`・`run_round_tests` | `crossrefactor/local_gate` のテストの記録 | `local_gate.py` を読んだ | 使えない。検証の単位で 1 回打つ形で、選び直しと引き継ぎを持たない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `select` | 同じ差分から同じコマンドの並び | 差分が空でも `carried` は選ばれる | git の誤りで `precondition` |
| `launchable` | `pytest` が `PATH` にあれば None | `$PYTHON -m pytest`・`"$VENV/bin/pytest"`・`~/bin/jest`・`PATH=$PWD/bin tool` は None | 無い名前・実行の権限の無いパスは理由 |
| `execute` | 実行したコマンドの成否（起動を数える差し替え） | 同じ HEAD・設定・コマンドの成功は起動しない | `Stopped` は `NotRun`、127・126 と `OSError` は `deps_missing`、時間切れは失敗 |
| `status_of` | 決定 6 の表の 5 行 | 成功の suite と `unrunnable` のファイルが混ざると `passed` | — |
| `carried_of` | 失敗したファイルを引き継ぐ | 設定が変わると `unrunnable` のファイルも引き継ぐ | 前の記録が無ければ空 |
| `run_round_tests` | 失敗 → 修正 → 成功 | テストの修正で変えた実装のファイルのテストが加わる | 2 回直しても失敗すれば `failed`。`test.ci.only` が真でも、suite の `scope_command`（選んだテストのファイルだけを実行するコマンド）を実行し、suite の全体を実行する `command` は実行しない（理由は設計文書の決定 5） |

## CI の失敗の読み取り（`round_ci`）

満たす決定: 決定 7、受け入れ条件 16

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ci_names` | `round_ci.py` | 新設 | `(worktree: Path) -> tuple[tuple[str, ...], tuple[str, ...]]` | プランの `ci` のステップの `--required`・`--test` と同じ値（必須のチェックは PR の HEAD の `.ndf/project.json` の `ci.required_checks`、テストのチェックは空）を返す |
| `read_round_ci` | `round_ci.py` | 新設 | `(port: CiPort, head: str, names: tuple[tuple[str, ...], tuple[str, ...]], seen: dict[str, dict[str, Any]], previous: Optional[Mapping[str, Any]]) -> Optional[dict[str, Any]]` | チェックの一覧を 1 回読み、`rounds[].ci` の記録を返す。同じ起動の同じ HEAD の確定した結果は `seen` から返す |
| `ci_input` | `round_ci.py` | 新設 | `(record: Optional[Mapping[str, Any]]) -> CiInput` | 記録から、修正担当へ渡す失敗したチェックの名前とテストの id、関連するテストに足すファイルを返す |

- `read_round_ci`
  - 事後条件: 必須のチェックが無ければ None。`record["failed"]` は `adapters/ci.read` の `failed_tests` と `failed_other` の名前、`record["skipped"]` は `stale` と、結論が取り消しの名前。`failed_tests_of` は、`failed_tests` があり、その check run の `id` が `previous["check_runs"]` に無いときだけ呼ぶ
  - 副作用: GitHub の REST の GET（`check_runs`・`failed_tests_of`）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_round_ci` | チェックの一覧を読めない | ネットワーク・権限・上限 | `GitHubError` | 既定値で続ける（None。待たずに進む） | `warnings` に 1 行 | 次のラウンドで読み直す |
| `read_round_ci` | 失敗したテストの id を読めない | 成果物の期限切れなど | `FailedTests` の欠け | 既定値で続ける（名前だけを渡す） | 無し | 無し |
| `ci_names` | 設定を読めない | `.ndf/project.json` が壊れている | `declared.read_ndf_settings` | 既定値で続ける（必須のチェック無し） | 無し | 無し |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `CiPort` | 型（Protocol: `check_runs(sha) -> list[dict]`・`failed_tests(checks) -> FailedTests`） | `round_ci.py` | — |
| `CiInput` | 型（`failed: tuple[str, ...]`・`tests: tuple[str, ...]`・`files: tuple[str, ...]`） | `round_ci.py` | — |

テストのチェックの名前は、プランの値 `tests` と同じく既定で空である（`contracts/templates/params.json`。プロジェクトの設定から埋める経路は無い）。この設計では、空のときは、失敗した必須のチェックをすべて「テスト以外」として名前だけを修正担当へ渡し、`failed_tests_of` は呼ばない。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `ci_names` | `means.REQUIRED_CHECKS_KEYS`・`declared.read_ndf_settings` | `grep -rn "required_checks" src/ndf` | 使う |
| `read_round_ci` | `adapters/ci.read`・`adapters/ci.failed_tests_of`・`GitHub.check_runs` | `ci.py`・`github.py` を読んだ | 使う（プランの `ci` のステップと同じ経路） |
| `ci_input` | `scoped.files_of` | `scoped.py` を読んだ | 使う（テストの id からファイルへ戻す） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_round_ci` | 失敗した必須のチェックの名前が記録に入る | 同じ起動の同じ HEAD の確定した結果は取得しない。起動をまたぐと取得し直す。check run の `id` が変われば失敗したテストを読み直す（取得を数える差し替え） | 読めなければ None で `warnings`。取り消しと必須でないチェックは `failed` に入らない |
| `ci_input` | 名前とファイル | 記録が None なら空 | — |

## 修正担当の起動（`fixer`・`criteria_decide`）

満たす決定: 決定 3・5・7、不変条件 I4、受け入れ条件 5・14・16

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_fix_prompt` | `fixer.py` | 変更（シグネチャ） | `(run: FixRun, open_: Sequence[dict[str, Any]], handed: Sequence[fin.Handed], result_path: Path, extra: FixInput) -> str` | テストの失敗・CI の失敗・自己レビューの求めを指示に足す。`test.ci.only` の文を「テストは `run` が実行する」に置き換える |
| `run_fixer` | `fixer.py` | 変更（シグネチャ） | `(run: FixRun, round_no: int, open_: …, handed: …, launch: Launcher, extra: FixInput = FixInput()) -> Optional[dict[str, Any]]` | `extra` を指示へ渡す |
| `take_fix` | `fixer.py` | 変更（責務） | 今のまま | 結果ファイルの `self_review`（空でない文字列）を修正の記録に残す |
| `consume` | `fixer.py` | 変更（シグネチャ） | `(held: store.Held, path: Path, round_no: int, label: str = "round") -> None` | ロックの文脈を確かめてから結果ファイルを移す |
| `merge_fix` | `fixer.py` | 変更（シグネチャ） | `(held: store.Held, ref: store.StateRef, state_dir: Path, path: Path, handed: Sequence[fin.Handed] = ()) -> int` | `cmd_ingest` が開いた状態へ、ロックの下でマージする |
| `fixer_tests_by_run` | `criteria_decide.py` | 新設（`fixer_ci_only` を置き換える） | `() -> str` | 「テストは `run` が実行するので自分では実行しない」の定型文を表から読む |
| `fixer_failure_lines` | `criteria_decide.py` | 新設 | `(tests: Sequence[tuple[str, str]], ci: Sequence[str]) -> list[str]` | 失敗したテストのコマンドと出力の末尾、失敗したチェックの名前を指示の行にする |
| `fixer_self_review` | `criteria_decide.py` | 新設 | `() -> str` | 責了のラウンドで `self_review` を求める定型文を表から読む |

- `run_fixer` の副作用は今のまま（修正担当の起動・結果ファイルの読み書き）。`FixRun` の Protocol に `held: store.Held` を足し、`run_fixer` の中の `consume` へ渡す。`extra.tests_only` が真（テストの修正だけを頼む）のときは、`open_` と `handed` を空にして呼ぶ

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `run_fixer` | 修正担当が結果を書かない・結果が合わない | 今のまま | 今のまま | 呼び出し元へ返す（None） | 今のまま（`warnings`） | テストの修正で起動したときは、`round_tests` が試した回数に数える |
| `take_fix` | 責了のラウンドで `self_review` が無いか空 | 修正担当の書き漏れ | 結果ファイルのキー | 既定値で続ける（記録に `self_review` を持たせない） | `drive` が `rounds_decide.ending` で `errored` にする | 次の起動は再開 |
| `consume`・`merge_fix` | ロックの文脈と元の番号が違う | 実装の誤り | `held.origin_pr` の比較 | 止める（`store.LockMisuse`） | トレースバック | 何も変えない |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `FixInput` | 型（`test_failures: tuple[tuple[str, str], ...]`・`ci: round_ci.CiInput`・`self_review: bool`・`tests_only: bool`） | `fixer.py` | すべて空・偽 |
| `fixer_tests_by_run`・`fixer_test_failed`・`fixer_ci_failed`・`fixer_self_review` | 設定値（定型文） | `contracts/data/review-criteria.json` | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `fixer_tests_by_run`・`fixer_failure_lines`・`fixer_self_review` | `criteria_decide.fixer_ci_only`・`criteria_decide._table` | `criteria_decide.py` を読んだ | 使う。表から定型文を読む形をそのまま使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_fix_prompt` | テストの失敗と CI の失敗の名前が入り、テストを自分で実行しない文が入る | `test.ci.only` が真でも偽でも同じ文 | — |
| `take_fix` | `self_review` が記録に残る | 空白だけの文は残らない | — |

## 判定と終わり方（`drive`・`finish_decide`）

満たす決定: 決定 2〜7・11、不変条件 I2〜I4、受け入れ条件 1・4〜9・12・13・20

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `drive` | `drive.py` | 変更（シグネチャ） | `(cfg: RunConfig, launch: Launcher = …, reader_for: … = None, clean: … = …, *, held: store.Held, opened: store.Opened, ci_for: Optional[Callable[[], round_ci.CiPort]] = None) -> Outcome` | ロックの文脈と開いた状態を受け取り、ラウンドを計画どおりに回す |
| `_start` | `drive.py` | 変更（シグネチャ） | `(cfg, reader_for, clean, held: store.Held, opened: store.Opened) -> _Run` | `store.state_pr`・`store.read_state` の代わりに `opened` を使い、`opened.warnings` を注意へ足す |
| `_drive_rounds` | `drive.py` | 変更（責務） | 今のまま | `rounds_decide.plan` で起動の扱いを決める。起動の最初に `_tests_resume` が真なら、`next_slot` を呼ばずに止まったラウンドの記録の値で `_round` をテストから回す。その後は `next_slot` が None か終わり方が出るまで `_round` を回す |
| `_round` | `drive.py` | 変更（シグネチャ） | `(run: _Run, slot: rounds_decide.Slot, launch: Launcher) -> Optional[str]` | 範囲・CI の読み取り・レビュー・修正の前の判定・修正・テスト・終わり方の順に進める |
| `_fix_required` | `drive.py` | 変更（シグネチャ） | `(run, slot, head, record, pending, launch, extra: fixer.FixInput) -> bool` | 修正担当を起動して送る。送れれば真、送れなければ `record["verdict"]` を `errored` にして偽 |
| `_round_tests` | `drive.py` | 新設 | `(run: _Run, slot: rounds_decide.Slot, record: dict[str, Any], start: str, launch: Launcher) -> str` | `round_tests.run_round_tests` を呼び、テストの修正を `_fix_required` に頼み、記録を `record["tests"]` に置いて `status` を返す |
| `_sign_off` | `drive.py` | 新設 | `(run: _Run, record: dict[str, Any]) -> bool` | 責了の条件（I4）を確かめ、`record["signed_off"]` を書く |
| `_record_fixes` | `drive.py` | 新設 | `(run: _Run, record: dict[str, Any], before: str) -> None` | そのラウンドで送ったコミットを `git rev-list <before>..<送った HEAD>` で `record["fixes"]` に書く |
| `_origins` | `drive.py` | 新設 | `(run: _Run, record: Mapping[str, Any], prep: reviewing.Prepared, fresh: Sequence[str]) -> dict[str, int]` | 新しい指摘の出所を `changes.blame_lines` で決め、`journal.mark_origins` に書かせて数を返す |
| `_tests_resume` | `drive.py` | 新設 | `(run: _Run) -> bool` | 最後のラウンドが `not_run` で、`rounds_decide.tests_resume` が真なら、そのラウンドのテストから続ける |
| `_reusable` | `drive.py` | 変更（責務） | 今のまま | 「前回の結果を返す条件」の表を `scope_decide.reusable_record` で当てる |
| `_round_record` | `drive.py` | 変更（シグネチャ） | `(run: _Run, slot: rounds_decide.Slot, prep: reviewing.Prepared) -> dict[str, Any]` | `kind`・`extended`・`last` を書く |
| `_verdict` | `drive.py` | 変更（責務） | 今のまま | 振動の判定だけを残し、収束・修正の要否は `rounds_decide` に移す |
| `_save`・`_keeping`・`_ingest_pending` | `drive.py` | 変更（責務） | 今のまま | 状態の書き込みを `store.write_state(run.held, …)` にする |
| `reusable_record` | `scope_decide.py` | 新設 | `(record: Mapping[str, Any], basis: Basis, head: str, digest: str, mvv_needed: bool) -> bool` | 「前回の結果を返す条件」の表の `converged` と `signed_off` の列を当てる |
| `_finish` | `finish_decide.py` | 変更（責務） | 今のまま | `signed_off` を `converged` と同じく `status: ok` にし、`Review.stop` があればその停止理由で止める |
| `as_review`・`summary_of` | `finish_decide.py` | 変更（責務） | 今のまま | `Review.stop`・`signed_off`・`tests` を `summary.json` に書き、読み戻す |

- `_round`
  - 事後条件: 記録には `kind`・`last`（延長ラウンドなら `extended`）があり、修正の前の判定で `STOP` なら修正担当を起動していない。`converged`・`signed_off` なら `record["tests"]` が I3 を満たす
  - 副作用: 相手役・修正担当の起動、push、テストの実行、GitHub の GET
- `_sign_off`
  - 事後条件: 真を返したとき、`record["signed_off"]` に `commit`（送った HEAD）・`self_review`・`mvv_checked`（`_mvv_checked(run, commit)`）があり、`record["tests"]["head"]` が `commit` に等しい

`Outcome` に `signed_off: Optional[dict]`・`tests: Optional[dict]`・`stop: Optional[tuple[str, str]]` を足す。`reviewed_head` は、責了で終えたときは `signed_off.commit` にする。`finish_decide.Review` に `stop: Optional[tuple[str, str]]` を足し、`_finish` は `stop` があれば欠けの判定より先に `Verdict(STOPPED, stop[0], …)` を返す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_round` | 相手役が誰も差分を読めない・一部が読めない | 今のまま | 今のまま（`_round_results`） | 今のまま（`precondition`・`incomplete_reviewers`） | 今のまま | `rounds_decide.plan` が再開にする |
| `_round_tests` | テストを実行できない | `round_tests.NotRun` | 例外 | 止める（修正のコミットを送ってから、`record["verdict"]` を `errored`・`Outcome.stop` を `(cause, detail)` にする） | `status: stopped`・`cause.kind` は `wait_timeout`・`infra_wait`・`deps_missing` | テストは `not_run` で記録。打ち直すと `_tests_resume` が続ける |
| `_round_tests` | 回数を使い切っても失敗 | テストの修正が通らない | `status` が `failed` | 呼び出し元へ返す（`test_failed`） | `status: stopped`・`cause.kind: test_failed`。`items` に失敗したコマンド | 修正のコミットは送ってある。次の起動は掛け直しで、延長ラウンドを 1 つ回す |
| `_sign_off` | 自己レビューが無い | 修正担当の書き漏れ | `fix["self_review"]` | 呼び出し元へ返す（偽。`ending` が `errored`） | `work_stopped`（今の `errored` と同じ） | 再開 |
| `_fix_required` | 修正を送れない | push の失敗 | `fixer.send_fix` の偽 | 呼び出し元へ返す（偽。`errored`） | 今のまま | 今のまま（`_resend` が次の起動で送る） |
| `_origins` | `git blame` が失敗する | 行が無い・ファイルが無い | `GitError` | 既定値で続ける（その指摘は `unknown`） | 無し | 無し |
| `_drive_rounds` | 状態が無いのに PR に自分の記録のコメントがあり、移す状態も無い | 別のマシンで動いた | `carry.read_prior` の記録のコメント | 既定値で続ける（1 ラウンド目から） | `warnings` に理由（決定 12） | 無し |

### 処理の手順

`_round` は設計文書「処理の流れ」の図の順に、次の関数を呼ぶ。

| 順 | 呼ぶもの | 条件 |
| --- | --- | --- |
| 1 | `_prepare_round`（範囲）・`round_ci.read_round_ci` | `_tests_resume` が偽のとき |
| 2 | `_round_results`・`_enter_raised`・`journal.apply_resolved`・`journal.park_merged`・`_origins` | `_tests_resume` が偽のとき |
| 3 | `rounds_decide.critical_like`・`rounds_decide.pre_fix` | 2 の後 |
| 4 | `_fix_required`（`extra` に CI の失敗と、最後のラウンドで critical が無ければ `self_review` の求め） | `pre_fix` が `FIX` |
| 5 | `_round_tests`（起点は `round_scope.start_of`） | `pre_fix` が `STOP` 以外か、`_tests_resume` が真のとき |
| 6 | `_record_fixes`・`_sign_off`・`rounds_decide.ending` | いつも（`STOP` なら `ending` が `max_rounds` を返す） |

`_tests_resume` が真のときは、1〜4 を飛ばして 5 から始める。

- `_drive_rounds` の起動の最初の判断: `_tests_resume` を `next_slot` より先に当てる。真なら止まったラウンドの記録の `round`・`kind`・`extended`・`last` で `_round` を呼び、予備延長枠を使わない（残りが 0 でも続ける）
- `_drive_rounds` の繰り返しの終わる条件: `_round` が終わり方を返したとき、`rounds_decide.next_slot` が None を返したとき（終わり方は `max_rounds`）
- `_reusable` は `plan` の前に呼び、`plan` へ真偽を渡す。真なら相手役を起動せずに `_summary(…, reused=True)` を返す（今のまま）

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_round_tests` | `round_tests.run_round_tests`・`fixer.run_fixer` | 本書の「ラウンドのテスト」 | 使う |
| `_sign_off` | `drive._mvv_checked`・`drive._final_head` | `drive.py` を読んだ | 使う |
| `_record_fixes` | `run.pushed`・`git.Git.run` | `drive.py` を読んだ | 使う（`rev-list` だけを足す） |
| `_origins` | `changes.blame_lines`・`leftover_decide.location` | 本書の「新しい指摘の出所」 | 使う |
| `_tests_resume` | `rounds_decide.tests_resume`・`scope_decide._matches` | 本書の「ラウンドの計画」 | 使う |
| `reusable_record` | `scope_decide._matches`・`scope_decide.read_by_all_head` | `scope_decide.py` を読んだ | 使う。テストの記録と責了の列だけを足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_drive_rounds` | 設計文書「テスト設計」の条件 1・4・5・8・9・20 の行（相手役と修正担当とテストは差し替え） | 掛け直しが通常ラウンドの残りによらず延長ラウンドになり、予備延長枠を使い切ると `max_rounds`・`incomplete`。変更要求の後の掛け直しは、基本の 2 を使い切っていても延長ラウンドを 1 つ回す | `pending_review` があれば番号と数を進めない |
| `_round` | major だけの最後のラウンドで修正担当を 1 回起動して `signed_off` | 指摘 0 件で CI だけが失敗した最後のラウンドは `signed_off` | テストの修正を使い切ると、次のラウンドの相手役を起動せずに `test_failed`（起動を数える差し替え） |
| `_round_tests` | 成功で `passed` | 文書だけの差分は `none` | `NotRun` で修正担当を起動せずに止まる |
| `_tests_resume` | 同じ HEAD で再開するとテストから | コミットを足すと相手役のレビューから | 相手役を変えるとテストから再開しない |
| `reusable_record` | `converged`・`signed_off` の列ごとに 1 件 | `signed_off` の `head` が今の HEAD と違っても `commit` が等しければ真 | 設定のハッシュ・重点・比較基点・比較元のブランチ・責了のコミットの MVV の検査のどれかが違えば偽。テストの記録の無い記録は偽 |
| `_finish` | `signed_off` は `status: ok` で注意を足さない | — | `stop` があればその停止理由 |

## 未解決の指摘の確かめ直し（`reviewing`・`seats`・`journal`）

満たす決定: 決定 9、不変条件 I7、受け入れ条件 19

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `recheck_rows` | `journal.py` | 新設 | `(self) -> list[dict[str, Any]]` | `handable()` のうち、`redline`・`by: ndf`・`parked` を除いた確かめ直しの対象を返す |
| `apply_resolved` | `journal.py` | 新設 | `(self, resolved: Mapping[str, frozenset[str]], seats: Sequence[str], head_ok: bool, raised_keys: frozenset[str]) -> list[str]` | 決定 9 の 4 つの条件をすべて満たす指摘を「直した」にし、その id を返す |
| `review_prompt` | `reviewing.py` | 変更（責務） | 今のまま | `recheck_rows` の番号・本文・場所と、回答の `resolved` の形を指示に足す |
| `review_round`・`_fill_seats` | `reviewing.py` | 変更（責務） | 今のまま | 席ごとの `resolved` を `Reviewed.resolved` に集める |
| `pending`・`kept` | `reviewing.py` | 変更（責務） | 今のまま | 判定待ちの記録に `resolved` を残し、使い直すときに戻す |
| `_seat_result` | `seats.py` | 変更（責務） | 今のまま | 回答の `{"resolved": [{"id": …}]}` を `participants.listed_of(text, "resolved")` で読む |
| `launch_reviewers` | `seats.py` | 変更（シグネチャ） | `(...) -> tuple[list[dict[str, Any]], dict[str, Unread], dict[str, frozenset[str]]]` | 席ごとの `resolved` を 3 つ目に返す |

- `apply_resolved`
  - 事前条件: `head_ok` は、ラウンドの `prep.head` が今の HEAD に等しく、判定待ちから使い直した回答も同じ HEAD のもの
  - 事後条件: 1 席でも結果が欠けたラウンドでは何も変えない（呼び出し元が `unread` のときは呼ばない）。直したにした行は `outcome: fixed`・`reason` が「相手役が今のコミットに残っていないと確かめた」。スレッドへの返信と resolve は、今の記録のコメントの公開が「直した」の行に行う

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_seat_result` | `resolved` が無いか形が違う | 相手役の出力 | `listed_of` が None・要素に `id` が無い | 既定値で続ける（その席は何も挙げていない） | 無し | 無し |
| `apply_resolved` | 挙がった id がジャーナルに無いか対象外 | 相手役の誤り | `recheck_rows` の id との照合 | 既定値で続ける（無視） | 無し | 無し |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `recheck_rows` | `journal.handable` | `journal.py` を読んだ | 使う |
| `apply_resolved` | `journal.restore_fixed`・`oscillation.finding_key` | `journal.py`・`reviewing._raised_keys` を読んだ | 使う。出し直しの判定は `_raised_keys` と同じキー |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `apply_resolved` | 全席が挙げた指摘が直したになる | 2 席のうち 1 席だけが挙げると残る。同じラウンドで出し直されると残る | `redline` と `by: ndf` は全席が挙げても変わらない |
| `_seat_result` | `resolved` を読む | 空の並び | 形が違えば空 |

## 新しい指摘の出所（`journal`・`changes`）

満たす決定: 決定 10、受け入れ条件 11

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `blame_lines` | `changes.py` | 新設 | `(g: git.Git, start: str, head: str, path: str, lines: Sequence[int]) -> dict[int, Optional[str]]` | 1 つのファイルの指摘の行をまとめて `git blame --porcelain -L` で引き、行ごとに最後に変えたコミット（範囲の境界なら None）を返す |
| `mark_origins` | `journal.py` | 新設 | `(self, origins: Mapping[str, str]) -> None` | 新しい指摘の行に `origin` を書く |
| `park_merged` | `journal.py` | 新設 | `(self, fids: Sequence[str], where: Callable[[Mapping[str, Any]], str]) -> list[str]` | 決定 8 の帰属で、マージ先の変更か判定できない場所の指摘を `parked` にし（`redline` で判定できないものは除く）、その id を返す |
| `_parked_reason` | `leftover_decide.py` | 変更（責務） | 今のまま | `PARKED_BASE`・`PARKED_UNKNOWN` の理由を返す |

- `blame_lines` の副作用: `git blame` の起動（ファイルごとに 1 回）
- `drive._origins` は、レビューの範囲が前のラウンドの head からの差分であるラウンドだけで呼ぶ。`blame_lines` の結果を、すべてのラウンドの記録の `fixes` と照らして（差分の起点は相手役が読めずに止まったラウンドを飛ばすので、1 つ前の番号のラウンドに限らない。起点以前の修正は `blame_lines` が None を返す）、設計文書の決定 10 の 4 つ（`fix`・`change`・`earlier`・`unknown`）に分け、`record["origins"]` に数を書く

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `blame_lines` | 行が今のファイルに無い・ファイルが無い | 指摘の誤り | `git blame` の終了コード | 呼び出し元へ返す（空の辞書。`_origins` が `unknown` にする） | 無し | 無し |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `blame_lines` | `drive._line_start`・`changes.touched_since` | `grep -rn "blame" src/ndf` | 使えない。行が変わったかは返すが、どのコミットが変えたかを返さない（決定 10） |
| `mark_origins`・`park_merged` | `journal.sort`・`journal.unpark` | `journal.py` を読んだ | `parked` の付け方と理由の置き方を倣う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `blame_lines` | 1 回の起動で複数の行を引く（一時のリポジトリ） | 範囲の境界の行は None | 無い行は空 |
| `park_merged` | マージ先だけの行の指摘が `parked`（理由 `PARKED_BASE`） | 判定できない塊の中の指摘は `PARKED_UNKNOWN` | 判定できない塊の中の `redline` は `parked` にしない |

## 記録（`report_decide`・`cli`）

満たす決定: 決定 3・6・10、受け入れ条件 6・7・11

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `result_outputs` | `report_decide.py` | 新設 | `(signed_off: Optional[Mapping[str, Any]], tests: Optional[Mapping[str, Any]]) -> dict[str, Any]` | 結果 JSON の `outputs.signed_off`（`commit`・`tests` のコマンドと成否）と `outputs.tests` を作る。自己レビューの本文は入れない |
| `comment` | `report_decide.py` | 変更（責務） | 今のまま | 責了の行に「自己レビューを残した」の定型の文、手元で実行しなかったテストのファイル、帰属を判定できない指摘の件数を載せる |
| `_round_rows` | `report_decide.py` | 変更（責務） | 今のまま | ラウンドの表に枠（`kind`）・テストの `status`・出所の数の列を足す |
| `final_of` | `report_decide.py` | 変更（責務） | 今のまま | `signed_off`・`test_failed` を終わり方として読む |
| `_emit_verdict` | `cli.py` | 変更（シグネチャ） | `(verdict, mvv=None, *, signed_off=None, tests=None, **extra) -> int` | `result_outputs` を `outputs` に足し、`test_failed` などのときは失敗したコマンドを `items`（`kind: test`）に載せる |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `result_outputs` | 責了としたコミット・テストのコマンドと成否 | 結果 JSON の `outputs` | 自己レビューの本文（状態ファイルにだけ置く） |
| `comment` | 責了の定型の文・`unrunnable` のファイル・出所の数・帰属を判定できない件数 | PR の記録のコメント | テストの出力（秘密を含みうる） |
| `_emit_verdict` | 失敗・起動できなかったコマンド | 結果 JSON の `items`（`run_log.redact` を通す） | コマンドの環境変数の値 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `result_outputs` | `report_decide.mvv_outputs` | `report_decide.py` を読んだ | 形を倣う（`outputs` の 1 つのキーを作る純粋な関数） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `result_outputs` | `signed_off` の `commit` とテストのコマンドが載る | 責了でなければ `signed_off` を出さない | 自己レビューの本文が出ない |
| `comment` | 責了・テスト・出所の列 | `unrunnable` のファイルがあるときだけ一覧を載せる | 自己レビューの本文が出ない |

## プランのテンプレート（`impl.json`・`launch_scripts`）

満たす決定: 決定 1・11、受け入れ条件 3・7・19

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `review_command` | `core/route/launch_scripts.py` | 変更（責務） | 今のまま | `--state-dir` を渡さない `ndf cross-review run` を組む |
| `rejection_values` | `progress/plan_runs.py` | 新設 | `(run: StageRun, values) -> dict` | 工程の世代が 1 以上で、起動の並びが `ndf cross-review run` を持つときだけ `--gate-rejections <世代>` を足す。`workflow.launch.review` で別のコマンドに差し替えた起動には足さない |
| `REVIEW_STATE` | `core/route/launch_scripts.py` | 削除 | — | 使う先が無くなる |

`impl.json` のステップは次のように変える。

| ステップ | 変える中身 |
| --- | --- |
| `review` | `exec` をやめ、`"$@" --reviewed-out "$0"` の終了コードを受け、0 のときだけ `rm -f {state_dir}/unresolved` をしてから同じ終了コードで終わる。差分のレビューのフラグ（`unresolved-delta`・`delta-recheck`・`delta-base`）の引数を外す |
| `review-head`・`head-reviewed` | `delta-recheck` の確かめを外し、`on_cause` の `unreviewed` を `review` へ向ける。レビューした HEAD の記録が無く `{state_dir}/unresolved` があれば通す（延長ラウンドが残らない掛け直しはどのコミットも読まないので、CI まで進めて `resolved` で `incomplete` にする。決定 4） |
| `resolved` | 確かめるフラグを `{state_dir}/unresolved` だけにする。レビューした HEAD の記録が無ければ、未レビューのコミットが残ることも出力する |
| 単位の経路の `{{review}}`（`UNIT_REVIEW`） | 終了コード 6 で `--reviewed-out` が書かれていなければ、読んだ PR を確かめずに 6 のまま返す |
| `review-delta`・`mark-delta-unresolved` | 削除する |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| ステップ `review` | `rm -f` が失敗する | 権限 | シェルの終了コード | 止める | 終了コード 1（ステップの失敗） | フラグは残る。打ち直すと同じ HEAD で前回の結果を返し、もう一度消す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| ステップ `review` | 終了コード 0 でフラグが消え、`resolved` が通る | — | 0 以外ではフラグが残る |
| `review_command` | `--state-dir` を含まない | 設計のテンプレートは `--purpose design` | — |
