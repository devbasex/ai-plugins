# 承認資料の確認: 確認の担当を Bash の無い Tool の組で専用の作業ディレクトリに閉じ込め、担当が変えたファイルだけで止まるようにする実装計画（#5066）

受け入れ条件のハッシュ値: #5066=58087847bbe2

## 関連リンク

- 要求仕様: [issue-5066-requirements.md](requirements.md)。受け入れ条件は `5066:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 課題: https://github.com/devbasex/ai-plugins/issues/5066 
- 分けた課題: 止まった回の直しを残して次の回で続ける仕組みは、2026-12-09 に利用者の決定でこの計画から外し、#5490（ https://github.com/devbasex/ai-plugins/issues/5490 ）で扱う。受け入れ条件 5066:1〜4 から #5490 へ移るものは無い
- 設計書: [issue-5066-design.md](design.md)。詳細設計書: [issue-5066-design-detail.md](design-detail.md)
- モード: `standard`（関数とモジュールを新設し、スプリントの課題が 4 件あるため）

## 修正対象

詳細設計書の「モジュールマップ」から引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/core/worker_busy.py`（新設） | 担当の実行中の印（lock）と、終わり方の状態を持つ。`busy`・`busy_state`・`AlreadyBusy` |
| `plugins/ndf/src/ndf/core/worker.py` | `Handoff`・`_add_run`・`_cmd_run`・`delegate`・`_args_for` が、tools の権限で起動する引数（Tool の一覧・書ける場所・読み取りだけを許す場所・hook の設定）と実行中の印を引数で受ける |
| `plugins/ndf/src/ndf/adapters/claude.py` | `permission_args` が、読み取りだけを許す場所の並びを受け、`--allowed-tools` に `Read(//<場所>/**)` を足す |
| `plugins/ndf/src/ndf/core/converge/worktree.py` | 確認の worktree を、所有の記録と照らして作り、外し、回収する（`Holder`・`Owned`・`held_reason`・`parse_holder`・`write_owned`・`owned_records`・`add_owned`・`same_owner`・`remove_owned`・`reclaim`） |
| `plugins/ndf/contracts/domains/locations.json` | 所有の記録の置き場 `gate-worktrees` を足す |
| `plugins/ndf/src/ndf/domains/docrebuild/gate_workspace.py`（新設） | 保存先の排他・担当の作業ディレクトリ・保存先の入力の確かめ（`state_lock`・`running_check`・`Workspace`・`input_digests`・`changed_inputs`） |
| `plugins/ndf/src/ndf/domains/docrebuild/gate_publish.py`（新設） | 確かめた版をコミットし、送り先を確かめて送る（`commit_fixed`・`check_destination`・`push_commit`） |
| `plugins/ndf/src/ndf/domains/docrebuild/reader_launch.py`（新設） | 読み手役を立てた時点の対象のハッシュを hook で記録し、担当の記録に当てはめる（`write_targets`・`hook_settings`・`record_launch`・`fill_hashes`） |
| `plugins/ndf/contracts/worker/document-rebuild-gate.md` | 担当への指示を、結果ファイルを Write で書き、確かめの記録に `launch` を書く形にする。抜き出しを読ませた文書を直したら、2 回目の読み手役には起動指示に載った読ませ直し用の抜き出しを読ませると書く |
| `plugins/ndf/src/ndf/domains/docrebuild/gate_records.py`（新設） | 手順 9 の記録を書く（`write_records`・`put_file`・`Final` を移し、`write_pushed` を新設） |
| `plugins/ndf/src/ndf/domains/docrebuild/catchup.py`（新設） | 追いつかせる条件を作り、確かめて早送りする（`sync_of`・`catch_up`） |
| `plugins/ndf/src/ndf/domains/docrebuild/gate.py` | 確認の流れを、担当の作業ディレクトリでの読ませ方・確かめ・送り方に組み直す（詳細設計書の「確認の流れ」の各表） |
| `plugins/ndf/src/ndf/domains/docrebuild/drive.py` | `run_worker_at` が Tool の一覧・書ける場所・hook の設定・実行中の印を渡す |
| `plugins/ndf/src/ndf/domains/docrebuild/cli.py` | `main` が `gate` を保存先の排他の内側で打ち、`sync` と `reader-launched` のサブコマンドを持つ |
| `plugins/ndf/src/ndf/domains/docrebuild/__init__.py` | モジュールの一覧を直す |
| `plugins/ndf/src/ndf/domains/records/pull_view.py` | `PullView` が PR の head のリポジトリを読む |
| `plugins/ndf/src/ndf/progress/run_review_again.py`（新設） | 追いつかせられるときだけ、設計のレビューへ戻す事象を作る（`step_event`・`review_again_drafts` を移す・`blocked_catch_up`） |
| `plugins/ndf/src/ndf/progress/run.py`・`plugins/ndf/src/ndf/progress/gate/rechecking.py` | `_run_step`・`_reread_direct` が、戻す前に追いつかせる |
| `plugins/ndf/contracts/schemas/result.schema.json` と `plugins/ndf/contracts/schemas/io/` の `worker.args`・`document-rebuild.args`・`document-rebuild.result` | 結果と引数の形を足す |
| `plugins/ndf/docs/contracts/commands.md`（`ndf check --write-spec` で作り直す）・`plugins/ndf/skills/development-workflow/references/approval-request.md`・`plugins/ndf/skills/release/references/release-steps.md`・`docs/specifications/ndf-reading-check-before-approval-gate.md` | 追いつかせる手順と新しい流れを書く |
| `plugins/ndf/tests/domains/docrebuild/test_docrebuild_gate.py`・`plugins/ndf/tests/core/converge/test_converge_locks.py` と `plugins/ndf/tests/` の下の新しいテスト | 設計書のテスト設計を確かめる。既存の `test_stops_without_records` の偽の担当は、受け取った作業ディレクトリへ書く形に直す |

新しいテストのファイルは次の名前にする。`test_docrebuild_gate.py` が 998 行で、確認の流れのテストを足せないためである。

- `tests/core/test_worker_busy.py`
- `tests/domains/docrebuild/test_gate_workspace.py`・`test_gate_publish.py`
- 同じディレクトリの `test_catchup.py`・`test_docrebuild_gate_worktree.py`・`test_reader_launch.py`
- `tests/progress/test_run_review_again.py`

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` と、`ndf check --write-spec` が作り直す `plugins/ndf/docs/contracts/commands.md` は数えない。数え方は次のコマンドである。

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*' ':(exclude)plugins/ndf/docs/contracts/commands.md'
```

## タスク分解

分け方と順番の理由: `gate.py` は 868 行で、新しい流れを足すと行数の上限（1,000 行）を超える。そこで最初に、記録の書き込みを `gate_records.py` へ移す（プレリファクタリング）。種類は不具合なので、次に再現のテストを置く。その後は依存の向きに沿って、次の順に進める。

1. 共有の部品（担当の起動の Tool の組と実行中の印 → worktree の所有と回収、追いつかせる条件 → 読み手役を立てた時点のハッシュ）を先に作る
2. それを使う確認の流れ（担当の作業ディレクトリでの確かめ → 確かめた版の送り）へ切り替える
3. 最後に、手順書と確定仕様を書く

追いつかせる条件は、確認の結果に条件が無ければ今の流れのままなので、確認の流れより先に入れても振る舞いを変えない。Tool の組で起動する引数とハッシュの記録も、gate が渡すまでは使われないので、先に入れても振る舞いを変えない。

### Task 1: 記録の書き込みを `gate.py` から `gate_records.py` へ移す（振る舞いを変えない）

- **対象ファイル:** `plugins/ndf/src/ndf/domains/docrebuild/gate.py`・`gate_records.py`・`__init__.py`
- **変更内容:** `write_records`・`_put_file`（`put_file` に改名）・`Final` を `gate_records.py` へ移し、`gate.py` が取り込む
- **満たす受け入れ条件:** 無し（構造だけを変える）
- **進め方:** テストを足さない。`plugins/ndf/tests/domains/docrebuild/` の既存のテストが変わらず通ることを確かめる

### Task 2: 担当の実行中にほかのプロセスが書いたファイルを欠けに挙げる不具合の再現テスト

- **対象ファイル:** `plugins/ndf/tests/domains/docrebuild/test_docrebuild_gate_worktree.py`
- **変更内容:** 偽の担当が動いている間に、コマンドを打ったディレクトリへ Git が無視しない追跡しないファイルを書くと、結果の欠けにそのファイルが挙がらないことを縛るテストを足す
- **満たす受け入れ条件:** 5066:1
- **進め方:** 失敗するテストを書き、直す前のコードで落ちることを確かめてコミットする

### Task 3: `ndf worker run` が担当を Bash の無い Tool の組で起動し、実行中の印と終わり方の状態を持つ

- **対象ファイル:**
  - `plugins/ndf/src/ndf/core/worker_busy.py`
  - `plugins/ndf/src/ndf/core/worker.py`
  - `plugins/ndf/src/ndf/adapters/claude.py`
  - `plugins/ndf/contracts/schemas/io/worker.args.schema.json`
  - `plugins/ndf/tests/core/test_worker_busy.py`
- **変更内容:** 詳細設計書の「担当の起動」のとおり（設計書の決定 1・2）。最初に、設計書の「確かめていないこと」の 4 項目を、`claude -p` を tools の権限の引数で起動して確かめる。1 つでも前提と違えば、実装を進めずに conductor へ知らせ、設計へ戻す
- **満たす受け入れ条件:** 無し（設計書の決定 1 の Tool の組と、決定 2 の担当の終わりを満たす部品）
- **進め方:** 失敗するテスト（設計書のテスト設計の決定 1 の Tool の組の行と、決定 2 の担当の終わりの行のうち `ndf worker run` の印の所。Claude Code の起動の関数を偽物にし、子のプロセスを起動しない）→ 通す最小の実装 → 整理

### Task 4: 確認の worktree を所有の記録と照らして作り、外し、回収する

- **対象ファイル:**
  - `plugins/ndf/src/ndf/core/converge/worktree.py`
  - `plugins/ndf/contracts/domains/locations.json`
  - `plugins/ndf/tests/core/converge/test_converge_locks.py`
- **変更内容:** 詳細設計書の「worktree の lock と回収」のとおり。外すときに `--force` を使わない
- **満たす受け入れ条件:** 無し（設計書の決定 2 の所有の照らし合わせ・回収・未保存のものを満たす部品）
- **進め方:** 失敗するテスト（設計書のテスト設計の決定 2 の所有の照らし合わせ・回収・未保存のもののうち HEAD の行）→ 通す最小の実装 → 整理

### Task 5: 追いつかせる条件を確かめ、`ndf progress` が条件の合うときだけ設計のレビューへ戻す

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/docrebuild/catchup.py`・`cli.py`・`__init__.py`
  - `plugins/ndf/src/ndf/progress/run_review_again.py`・`run.py`・`gate/rechecking.py`
  - `plugins/ndf/tests/domains/docrebuild/test_catchup.py`
  - `plugins/ndf/tests/progress/test_run_review_again.py`
- **変更内容:** 詳細設計書の「追いつかせる条件」のとおり。`review_again_drafts` を `run.py` から `run_review_again.py` へ移す（`run.py` が 1,000 行のため）。`ndf document-rebuild sync` を足す
- **満たす受け入れ条件:** 無し（設計書の決定 3 の追いつかせる条件を満たす部品）
- **進め方:** 失敗するテスト（設計書のテスト設計の決定 3 の追いつかせる条件の行。通常の読み手役のステップの経路と古い定義のスプリントの経路の両方）→ 通す最小の実装 → 整理

### Task 6: 読み手役を立てた時点の対象のハッシュを hook で記録し、担当への指示を Bash の無い形にする

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/docrebuild/reader_launch.py`・`cli.py`・`__init__.py`
  - `plugins/ndf/contracts/worker/document-rebuild-gate.md`
  - `plugins/ndf/contracts/schemas/io/document-rebuild.args.schema.json`
  - `plugins/ndf/tests/domains/docrebuild/test_reader_launch.py`
- **変更内容:** 詳細設計書の「読み手役を立てた時点のハッシュ」のとおり（設計書の決定 1）。`ndf document-rebuild reader-launched` を足し、担当への指示を、結果ファイルを Write で書き、確かめの記録に `launch` を書く形にする
- **満たす受け入れ条件:** 無し（設計書の決定 1 のハッシュの記録を満たす部品）
- **進め方:** 失敗するテスト（設計書のテスト設計の決定 1 のハッシュの記録の行のうち、hook の入口と当てはめの所）→ 通す最小の実装 → 整理

### Task 7: 担当を専用の作業ディレクトリで Tool の組で動かし、そこと保存先の入力だけで確かめる

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/docrebuild/gate_workspace.py`・`gate.py`・`drive.py`・`cli.py`・`__init__.py`
  - `plugins/ndf/tests/domains/docrebuild/test_docrebuild_gate.py`
  - 同じディレクトリの `test_docrebuild_gate_worktree.py`・`test_gate_workspace.py`
- **変更内容:** 詳細設計書の「保存先の排他」「担当の作業ディレクトリ」「読ませる文書の決め方と確かめの場所」「保存先の入力の確かめ」「確認の流れ」のとおり（設計書の決定 1・2）。gate が Tool の組・書ける場所・hook の設定を `ndf worker run` へ渡し、記録にハッシュを当てはめてから確かめる。既存の `test_stops_without_records` の偽の担当を、受け取った作業ディレクトリへ書き、記録に `launch` を書く形に直す
- **満たす受け入れ条件:** 5066:1・5066:2・5066:3・5066:4
- **進め方:** 失敗するテスト → 通す最小の実装（Task 2 のテストも通る）→ 整理。失敗するテストは、設計書のテスト設計の次の行である
  - 1〜4
  - 決定 1: 場所・ハッシュの記録（gate の照合の所）・保存先の入力・起動しない回
  - 決定 2: その回の終わり・未保存のもの・記録の順・保存先の排他・前の回の担当・担当の終わり
  - 決定 3: 確かめの場所・開始時の固定・止まった回

### Task 8: 確かめた版を担当の作業ディレクトリでコミットして PR へ送り、追いつかせる条件を結果で返す

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/docrebuild/gate_publish.py`・`gate.py`・`gate_records.py`
  - `plugins/ndf/src/ndf/domains/records/pull_view.py`
  - `plugins/ndf/contracts/schemas/result.schema.json`
  - `plugins/ndf/contracts/schemas/io/document-rebuild.result.schema.json`
  - `plugins/ndf/tests/domains/docrebuild/test_gate_publish.py`・`test_docrebuild_gate_worktree.py`
- **変更内容:** 詳細設計書の「確かめた版のコミットと push」のとおり
  - コミット・送り先の確かめ・条件付きの push・push の後の記録（`commit_fixed`・`check_destination`・`push_commit`・`write_pushed`）
  - `outputs.review_again.sync` と `outputs.kept_worktrees` を返す所
- **満たす受け入れ条件:** 無し（設計書の決定 3 の確かめた版のコミット・改行の変換・送り先・push の条件・リンク・結果の形を満たす）
- **進め方:** 失敗するテスト（設計書のテスト設計の決定 3 の確かめた版のコミット・改行の変換・送り先・push の条件・リンク・結果の形の行）→ 通す最小の実装 → 整理

### Task 9: 追いつかせる手順と担当の作業ディレクトリ・Tool の組での流れを手順書と確定仕様に書く

- **対象ファイル:**
  - `plugins/ndf/docs/contracts/commands.md`
  - `plugins/ndf/skills/development-workflow/references/approval-request.md`
  - `plugins/ndf/skills/release/references/release-steps.md`
  - `docs/specifications/ndf-reading-check-before-approval-gate.md`
- **変更内容:** 詳細設計書の「手順書と確定仕様」のとおり。`commands.md` は `ndf check --write-spec` で作り直す
- **満たす受け入れ条件:** 無し
- **進め方:** 手順書の変更なのでテスト駆動にしない（`.md` の文言を照合するテストは書かない）。手順書に書く `ndf document-rebuild sync` は、書く前に作業場所で打って結果を確かめる

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

分け方の理由: 課題全体の見込みは 2,360 行で、1 つの単位の上限（1,000 行）を超える。依存の向き（共有の部品を作る → 使う側を切り替える → 手順書を書く）で 7 つの単位に分ける。プレリファクタリングは振る舞いを変えないので単独の単位にする。担当の起動の Tool の組と実行中の印、worktree の所有と回収、追いつかせる条件、読み手役を立てた時点のハッシュは、どれも呼ぶ側がまだ無くても単独でテストが通る部品なので、それぞれ 1 つの単位にする。担当の作業ディレクトリでの確かめ（Task 7）と確かめた版の送り（Task 8）は、片方だけでは担当の直しが PR に届かず流れが壊れる。そのため、再現のテストと合わせて 1 つの単位に束ねる（見込み 880 行）。手順書と確定仕様は、確認の流れの実装の後に打って確かめるので、最後の単位にする。確認の流れの単位は #5125 の単位と同じ `test_docrebuild_gate.py` を触るので、#5125 の後に置く。止まった回の直しの保持と再開（前の版の単位、見込み 500 行）は #5490 に分けたので、この計画に無い。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 記録の書き込みを分ける | Task 1 | 無し | 200 | 1 | 無し | 2 |  |
| 担当の起動の Tool の組と実行中の印 | Task 3 | 無し | 260 | 1 | 無し | 3 |  |
| 確認の worktree の所有と回収 | Task 4 | 無し | 320 | 2 | 担当の起動の Tool の組と実行中の印（回収の条件に、担当の実行中の印（worker_busy）が空いたかを使う） | 7 |  |
| 追いつかせる条件 | Task 5 | 無し | 380 | 2 | 記録の書き込みを分ける（同じ docrebuild/__init__.py のモジュールの一覧を直す） | 8 |  |
| 読み手役を立てた時点のハッシュ | Task 6 | 無し | 240 | 3 | 追いつかせる条件（同じ docrebuild/cli.py にサブコマンドを足す） | 10 |  |
| 担当の作業ディレクトリで確かめて送る | Task 2・7・8 | 5066:1・5066:2・5066:3・5066:4 | 880 | 4 | 記録の書き込みを分ける（push の後に書く記録（write_pushed）を gate_records.py に足し、gate.py は行数の上限に近い）、確認の worktree の所有と回収（担当の作業ディレクトリを、所有の記録と lock つきの worktree で作り、回収する）、担当の起動の Tool の組と実行中の印（担当を Tool の組で起動し、担当が終わったかを実行中の印の lock が空いたかで見分ける）、追いつかせる条件（送った後に返す追いつかせる条件を、ndf progress が確かめてから設計のレビューへ戻す）、読み手役を立てた時点のハッシュ（確かめの記録のハッシュを、hook が書いた行から当てはめる）、承認資料の 3 行を読めない理由（#5125。同じ test_docrebuild_gate.py を触る） | 11 |  |
| 手順書と確定仕様 | Task 9 | 無し | 80 | 5 | 担当の作業ディレクトリで確かめて送る（手順書に書く ndf document-rebuild sync と確定仕様の流れは、確認の流れの実装の後に打って確かめる） | 12 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 記録の書き込みを分ける、担当の起動の Tool の組と実行中の印 | 記録の書き込みを分ける: 差し込みの処理を fill.py へ移す（#4804）、既定値の中の差し込みを埋める（#4804）、担当の起動の Tool の組と実行中の印、確認の worktree の所有と回収、GitHub の誤りの止まりと理由の文（#5107）、包み直す所の文（#5107）、承認資料の 3 行を読めない理由（#5125）<br>担当の起動の Tool の組と実行中の印: 差し込みの処理を fill.py へ移す（#4804）、既定値の中の差し込みを埋める（#4804）、記録の書き込みを分ける、追いつかせる条件、読み手役を立てた時点のハッシュ、GitHub の誤りの止まりと理由の文（#5107）、包み直す所の文（#5107）、承認資料の 3 行を読めない理由（#5125） | 無し |
| 2 | 確認の worktree の所有と回収、追いつかせる条件 | 確認の worktree の所有と回収: 差し込みの処理を fill.py へ移す（#4804）、既定値の中の差し込みを埋める（#4804）、記録の書き込みを分ける、追いつかせる条件、読み手役を立てた時点のハッシュ、GitHub の誤りの止まりと理由の文（#5107）、包み直す所の文（#5107）、承認資料の 3 行を読めない理由（#5125）<br>追いつかせる条件: 差し込みの処理を fill.py へ移す（#4804）、既定値の中の差し込みを埋める（#4804）、担当の起動の Tool の組と実行中の印、確認の worktree の所有と回収、GitHub の誤りの止まりと理由の文（#5107）、包み直す所の文（#5107）、承認資料の 3 行を読めない理由（#5125） | 担当の起動の Tool の組と実行中の印 → 確認の worktree の所有と回収: 回収の条件に、担当の実行中の印（worker_busy）が空いたかを使う<br>記録の書き込みを分ける → 追いつかせる条件: 同じ docrebuild/__init__.py のモジュールの一覧を直す |
| 3 | 読み手役を立てた時点のハッシュ | 読み手役を立てた時点のハッシュ: 差し込みの処理を fill.py へ移す（#4804）、既定値の中の差し込みを埋める（#4804）、担当の起動の Tool の組と実行中の印、確認の worktree の所有と回収、GitHub の誤りの止まりと理由の文（#5107）、包み直す所の文（#5107）、承認資料の 3 行を読めない理由（#5125） | 追いつかせる条件 → 読み手役を立てた時点のハッシュ: 同じ docrebuild/cli.py にサブコマンドを足す |
| 4 | 担当の作業ディレクトリで確かめて送る | 担当の作業ディレクトリで確かめて送る: 差し込みの処理を fill.py へ移す（#4804）、既定値の中の差し込みを埋める（#4804）、GitHub の誤りの止まりと理由の文（#5107）、包み直す所の文（#5107） | 記録の書き込みを分ける → 担当の作業ディレクトリで確かめて送る: push の後に書く記録（write_pushed）を gate_records.py に足し、gate.py は行数の上限に近い<br>確認の worktree の所有と回収 → 担当の作業ディレクトリで確かめて送る: 担当の作業ディレクトリを、所有の記録と lock つきの worktree で作り、回収する<br>担当の起動の Tool の組と実行中の印 → 担当の作業ディレクトリで確かめて送る: 担当を Tool の組で起動し、担当が終わったかを実行中の印の lock が空いたかで見分ける<br>追いつかせる条件 → 担当の作業ディレクトリで確かめて送る: 送った後に返す追いつかせる条件を、ndf progress が確かめてから設計のレビューへ戻す<br>読み手役を立てた時点のハッシュ → 担当の作業ディレクトリで確かめて送る: 確かめの記録のハッシュを、hook が書いた行から当てはめる<br>承認資料の 3 行を読めない理由（#5125） → 担当の作業ディレクトリで確かめて送る: 同じ test_docrebuild_gate.py を触る |
| 5 | 手順書と確定仕様 | 手順書と確定仕様: 差し込みの処理を fill.py へ移す（#4804）、既定値の中の差し込みを埋める（#4804）、GitHub の誤りの止まりと理由の文（#5107）、包み直す所の文（#5107） | 担当の作業ディレクトリで確かめて送る → 手順書と確定仕様: 手順書に書く ndf document-rebuild sync と確定仕様の流れは、確認の流れの実装の後に打って確かめる |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | 記録の書き込み（`write_records`・`_put_file`・`Final`）を `gate.py` から `gate_records.py` へ移す（Task 1） | `gate.py` は 868 行で、新しい流れを足すと上限の 1,000 行を超える。9 タスクのうち 3 つ（Task 1・7・8、33%）が `gate.py` を触る。覆うテストは `test_docrebuild_gate.py`（31 件）にある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `core/converge/worktree.py` の worktree の lock と回収、`gate_workspace.py` の作業ディレクトリの扱い | 確認の worktree と、cross-review・cross-refactoring が使う worktree の扱いが同じモジュールに並ぶ。lock と後片付けの処理が重複していないかを、単位をまたいで見る候補にする |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 確認の流れの単位は見込みが 880 行で、上限の 1,000 行に近い | 実装の途中で上限を超えそうなら、Task 8 の送り先の確かめとリンクの確かめを後の単位へ移せるかを、単位の PR を出す前に conductor へ知らせる（承認の後の単位のファイルは書き換えない） |
| Claude Code の 4 つの振る舞い（Agent で立てた読み手役の Tool、`--settings` の hook、書ける場所の外の読み取り、場所を指定した読み取りの許可）を確かめていない | Task 3 の最初に確かめる。前提と違えば実装を進めずに設計へ戻す（設計書の「確かめていないこと」） |

## 完了の定義

- [ ] 受け入れ条件 5066:1〜4 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `standard` の確かめの段階（範囲のテスト・lint・単位の PR の `cross-review` の収束）を通す
