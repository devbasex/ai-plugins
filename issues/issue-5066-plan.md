# 承認資料の確認: 確認の担当を専用の作業ディレクトリで動かし、担当が変えたファイルだけで止まるようにする実装計画（#5066）

受け入れ条件のハッシュ値: #5066=58087847bbe2

## 関連リンク

- 要求仕様: [issue-5066-requirements.md](./issue-5066-requirements.md)。受け入れ条件は `5066:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 課題: https://github.com/devbasex/ai-plugins/issues/5066 
- 設計書: [issue-5066-design.md](./issue-5066-design.md)。詳細設計書: [issue-5066-design-detail.md](./issue-5066-design-detail.md)
- モード: `standard`（関数とモジュールを新設し、スプリントの課題が 4 件あるため）

## 修正対象

詳細設計書の「モジュールマップ」から引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/core/worker_busy.py`（新設） | 担当の実行中の印（lock）と状態を持ち、Claude Code のセッションの子孫の終わりを上限まで待つ。`busy`・`busy_state`・`become_subreaper`・`Descendants`・`AlreadyBusy`・`LeftBehind` |
| `plugins/ndf/src/ndf/core/worker.py` | `Handoff`・`_add_run`・`_cmd_run`・`delegate` が、起動の設定の根と実行中の印を引数で受ける |
| `plugins/ndf/src/ndf/adapters/claude.py` | `LaunchOptions`・`_gated` が、起動した子のプロセス番号を呼び手へ伝える |
| `plugins/ndf/src/ndf/core/converge/worktree.py` | 確認の worktree を、所有の記録と照らして作り、外し、回収する（`Holder`・`Owned`・`held_reason`・`parse_holder`・`write_owned`・`owned_records`・`add_owned`・`same_owner`・`remove_owned`・`reclaim`） |
| `plugins/ndf/contracts/domains/locations.json` | 所有の記録の置き場 `gate-worktrees` を足す |
| `plugins/ndf/src/ndf/domains/docrebuild/gate_workspace.py`（新設） | 保存先の排他・担当の作業ディレクトリ・保存先の入力の確かめ（`state_lock`・`running_check`・`Workspace`・`input_digests`・`changed_inputs`） |
| `plugins/ndf/src/ndf/domains/docrebuild/gate_publish.py`（新設） | 確かめた版を送り、届かなかった直しを残して当てる（`commit_fixed`・`check_destination`・`push_commit`・`write_sending`・`read_sending`・`keep_fix`・`read_kept`・`apply_kept`・`restore_start`・`drop_pr_files`） |
| `plugins/ndf/src/ndf/domains/docrebuild/gate_records.py`（新設） | 手順 9 の記録を書く（`write_records`・`put_file`・`Final` を移し、`write_pushed` を新設） |
| `plugins/ndf/src/ndf/domains/docrebuild/catchup.py`（新設） | 追いつかせる条件を作り、確かめて早送りする（`sync_of`・`catch_up`） |
| `plugins/ndf/src/ndf/domains/docrebuild/gate.py` | 確認の流れを、担当の作業ディレクトリでの読ませ方・確かめ・送り方に組み直す（詳細設計書の「確認の流れ」の各表） |
| `plugins/ndf/src/ndf/domains/docrebuild/drive.py` | `run_worker_at` が起動の設定の根と実行中の印を渡す |
| `plugins/ndf/src/ndf/domains/docrebuild/cli.py` | `main` が `gate` を保存先の排他の内側で打ち、`sync` サブコマンドを持つ |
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
- 同じディレクトリの `test_catchup.py`・`test_docrebuild_gate_worktree.py`
- `tests/progress/test_run_review_again.py`

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` と、`ndf check --write-spec` が作り直す `plugins/ndf/docs/contracts/commands.md` は数えない。数え方は次のコマンドである。

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*' ':(exclude)plugins/ndf/docs/contracts/commands.md'
```

## タスク分解

分け方と順番の理由: `gate.py` は 868 行で、新しい流れを足すと行数の上限（1,000 行）を超える。そこで最初に、記録の書き込みを `gate_records.py` へ移す（プレリファクタリング）。種類は不具合なので、次に再現のテストを置く。その後は依存の向きに沿って、次の順に進める。

1. 共有の部品（担当の実行中の印 → worktree の所有と回収、追いつかせる条件）を先に作る
2. それを使う確認の流れ（担当の作業ディレクトリでの確かめ → 確かめた版の送り）へ切り替える
3. 最後に、止まった回の直しの保持と手順書を足す

追いつかせる条件は、確認の結果に条件が無ければ今の流れのままなので、確認の流れより先に入れても振る舞いを変えない。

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

### Task 3: 担当の実行中の印と状態を持ち、Claude Code のセッションの子孫を上限まで待ってから `ndf worker run` を終える

- **対象ファイル:**
  - `plugins/ndf/src/ndf/core/worker_busy.py`
  - `plugins/ndf/src/ndf/core/worker.py`
  - `plugins/ndf/src/ndf/adapters/claude.py`
  - `plugins/ndf/contracts/schemas/io/worker.args.schema.json`
  - `plugins/ndf/tests/core/test_worker_busy.py`
- **変更内容:** 詳細設計書の「担当の起動」のとおり（設計書の決定 2）。起動の設定の根を引数で受ける（決定 1）
- **満たす受け入れ条件:** 無し（設計書の決定 2 の担当の終わりと子孫の待ちを満たす部品）
- **進め方:** 失敗するテスト（設計書のテスト設計の決定 2 の子孫の待ちの行。子を待つ関数・待つ候補のプロセスとセッションの ID を返す関数・時計を偽物にし、子のプロセスを起動せず実時間も待たない）→ 通す最小の実装 → 整理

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

### Task 6: 担当を専用の作業ディレクトリで動かし、そこと保存先の入力だけで確かめる

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/docrebuild/gate_workspace.py`・`gate.py`・`drive.py`・`cli.py`・`__init__.py`
  - `plugins/ndf/tests/domains/docrebuild/test_docrebuild_gate.py`
  - 同じディレクトリの `test_docrebuild_gate_worktree.py`・`test_gate_workspace.py`
- **変更内容:** 詳細設計書の「保存先の排他」「担当の作業ディレクトリ」「読ませる文書の決め方と確かめの場所」「保存先の入力の確かめ」のとおり（設計書の決定 1・2）。既存の `test_stops_without_records` の偽の担当を、受け取った作業ディレクトリへ書く形に直す
- **満たす受け入れ条件:** 5066:1・5066:2・5066:3・5066:4
- **進め方:** 失敗するテスト → 通す最小の実装（Task 2 のテストも通る）→ 整理。失敗するテストは、設計書のテスト設計の次の行である
  - 1〜4
  - 決定 1: 場所・起動の設定・保存先の入力・起動しない回
  - 決定 2: その回の終わり・未保存のもの・記録の順・保存先の排他・前の回の担当・担当の終わり
  - 決定 3: 確かめの場所・開始時の固定

### Task 7: 確かめた版を担当の作業ディレクトリでコミットして PR へ送り、追いつかせる条件を結果で返す

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/docrebuild/gate_publish.py`・`gate.py`・`gate_records.py`
  - `plugins/ndf/src/ndf/domains/records/pull_view.py`
  - `plugins/ndf/contracts/schemas/result.schema.json`
  - `plugins/ndf/contracts/schemas/io/document-rebuild.result.schema.json`
  - `plugins/ndf/tests/domains/docrebuild/test_gate_publish.py`・`test_docrebuild_gate_worktree.py`
- **変更内容:** 詳細設計書の「確かめた版のコミットと push、直しの保持」のうち、次の所
  - コミット・送り先の確かめ・条件付きの push・push の後の記録（`commit_fixed`・`check_destination`・`push_commit`・`write_pushed`）
  - `outputs.review_again.sync` を返す所
- **満たす受け入れ条件:** 無し（設計書の決定 3 の確かめた版のコミット・改行の変換・送り先・push の条件・リンク・結果の形を満たす）
- **進め方:** 失敗するテスト（設計書のテスト設計の決定 3 の確かめた版のコミット・改行の変換・送り先・push の条件・リンク・結果の形の行）→ 通す最小の実装 → 整理。push の条件の行は、この Task では「push は断られ、ブランチはそのままで、記録は書かれない」までを確かめる。「直しが保存先に残る」は、直しを残す部品（`keep_fix`）を作る Task 8 で確かめる

### Task 8: 止まった回と送れなかった回の直しを残し、次の回が続きから始める

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/docrebuild/gate_publish.py`・`gate.py`
  - `plugins/ndf/contracts/schemas/result.schema.json`
  - `plugins/ndf/contracts/schemas/io/document-rebuild.args.schema.json`
  - 同じディレクトリの `document-rebuild.result.schema.json`
  - `plugins/ndf/tests/domains/docrebuild/test_gate_publish.py`・`test_docrebuild_gate_worktree.py`
- **変更内容:** 詳細設計書の「確かめた版のコミットと push、直しの保持」のうち、次の所
  - 送る前の情報と直しの保持・当て直し（`write_sending`・`read_sending`・`keep_fix`・`read_kept`・`apply_kept`・`restore_start`・`drop_pr_files`）
  - `outputs.kept_fix`
- **満たす受け入れ条件:** 無し（設計書の決定 3 の送った後の中断・止まった回・続きから始めるを満たす）
- **進め方:** 失敗するテスト（設計書のテスト設計の決定 3 の送った後の中断・止まった回・続きから始めるの行と、push の条件の行のうち「直しが保存先に残る」所）→ 通す最小の実装 → 整理

### Task 9: 追いつかせる手順と担当の作業ディレクトリでの流れを手順書と確定仕様に書く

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

分け方の理由: 課題全体の見込みは 2,600 行で、1 つの単位の上限（1,000 行）を超える。依存の向き（共有の部品を作る → 使う側を切り替える → 足す）で 6 つの単位に分ける。プレリファクタリングは振る舞いを変えないので単独の単位にする。担当の実行中の印、worktree の所有と回収、追いつかせる条件は、どれも呼ぶ側がまだ無くても単独でテストが通る部品なので、それぞれ 1 つの単位にする。担当の作業ディレクトリでの確かめ（Task 6）と確かめた版の送り（Task 7）は、片方だけでは担当の直しが PR に届かず流れが壊れる。そのため、再現のテストと合わせて 1 つの単位に束ねる（見込み 880 行）。直しの保持は、無くても止まった回の worktree が外されずに残るだけで直しは失われないので、後の単位に分ける。確認の流れの単位は #5125 の単位と同じ `test_docrebuild_gate.py` を触るので、#5125 の後に置く。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 記録の書き込みを分ける | Task 1 | 無し | 200 | 1 | 無し | 2 |  |
| 担当の実行中の印 | Task 3 | 無し | 320 | 1 | 無し | 3 |  |
| 確認の worktree の所有と回収 | Task 4 | 無し | 320 | 2 | 担当の実行中の印（回収の条件に、担当の実行中の印（worker_busy）が空いたかを使う） | 7 |  |
| 追いつかせる条件 | Task 5 | 無し | 380 | 2 | 記録の書き込みを分ける（同じ docrebuild/__init__.py のモジュールの一覧を直す） | 8 |  |
| 担当の作業ディレクトリで確かめて送る | Task 2・6・7 | 5066:1・5066:2・5066:3・5066:4 | 880 | 3 | 記録の書き込みを分ける（push の後に書く記録（write_pushed）を gate_records.py に足し、gate.py は行数の上限に近い）、確認の worktree の所有と回収（担当の作業ディレクトリを、所有の記録と lock つきの worktree で作り、回収する）、担当の実行中の印（担当が終わったかを、実行中の印の lock が空いたかで見分ける）、追いつかせる条件（送った後に返す追いつかせる条件を、ndf progress が確かめてから設計のレビューへ戻す）、承認資料の 3 行を読めない理由（#5125。同じ test_docrebuild_gate.py を触る） | 10 |  |
| 直しの保持と再開 | Task 8・9 | 無し | 500 | 4 | 担当の作業ディレクトリで確かめて送る（残す直しは担当の作業ディレクトリの作業ファイルから作り、送る前の情報は push の流れに足す） | 11 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 記録の書き込みを分ける、担当の実行中の印 | 記録の書き込みを分ける: 差し込みの処理を fill.py へ移す（#4804）、既定値の中の差し込みを埋める（#4804）、担当の実行中の印、確認の worktree の所有と回収、GitHub の誤りの止まりと理由の文（#5107）、包み直す所の文（#5107）、承認資料の 3 行を読めない理由（#5125）<br>担当の実行中の印: 差し込みの処理を fill.py へ移す（#4804）、既定値の中の差し込みを埋める（#4804）、記録の書き込みを分ける、追いつかせる条件、GitHub の誤りの止まりと理由の文（#5107）、包み直す所の文（#5107）、承認資料の 3 行を読めない理由（#5125） | 無し |
| 2 | 確認の worktree の所有と回収、追いつかせる条件 | 確認の worktree の所有と回収: 差し込みの処理を fill.py へ移す（#4804）、既定値の中の差し込みを埋める（#4804）、記録の書き込みを分ける、追いつかせる条件、GitHub の誤りの止まりと理由の文（#5107）、包み直す所の文（#5107）、承認資料の 3 行を読めない理由（#5125）<br>追いつかせる条件: 差し込みの処理を fill.py へ移す（#4804）、既定値の中の差し込みを埋める（#4804）、担当の実行中の印、確認の worktree の所有と回収、GitHub の誤りの止まりと理由の文（#5107）、包み直す所の文（#5107）、承認資料の 3 行を読めない理由（#5125） | 担当の実行中の印 → 確認の worktree の所有と回収: 回収の条件に、担当の実行中の印（worker_busy）が空いたかを使う<br>記録の書き込みを分ける → 追いつかせる条件: 同じ docrebuild/__init__.py のモジュールの一覧を直す |
| 3 | 担当の作業ディレクトリで確かめて送る | 担当の作業ディレクトリで確かめて送る: 差し込みの処理を fill.py へ移す（#4804）、既定値の中の差し込みを埋める（#4804）、GitHub の誤りの止まりと理由の文（#5107）、包み直す所の文（#5107） | 記録の書き込みを分ける → 担当の作業ディレクトリで確かめて送る: push の後に書く記録（write_pushed）を gate_records.py に足し、gate.py は行数の上限に近い<br>確認の worktree の所有と回収 → 担当の作業ディレクトリで確かめて送る: 担当の作業ディレクトリを、所有の記録と lock つきの worktree で作り、回収する<br>担当の実行中の印 → 担当の作業ディレクトリで確かめて送る: 担当が終わったかを、実行中の印の lock が空いたかで見分ける<br>追いつかせる条件 → 担当の作業ディレクトリで確かめて送る: 送った後に返す追いつかせる条件を、ndf progress が確かめてから設計のレビューへ戻す<br>承認資料の 3 行を読めない理由（#5125） → 担当の作業ディレクトリで確かめて送る: 同じ test_docrebuild_gate.py を触る |
| 4 | 直しの保持と再開 | 直しの保持と再開: 差し込みの処理を fill.py へ移す（#4804）、既定値の中の差し込みを埋める（#4804）、GitHub の誤りの止まりと理由の文（#5107）、包み直す所の文（#5107） | 担当の作業ディレクトリで確かめて送る → 直しの保持と再開: 残す直しは担当の作業ディレクトリの作業ファイルから作り、送る前の情報は push の流れに足す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | 記録の書き込み（`write_records`・`_put_file`・`Final`）を `gate.py` から `gate_records.py` へ移す（Task 1） | `gate.py` は 868 行で、新しい流れを足すと上限の 1,000 行を超える。9 タスクのうち 4 つ（Task 1・6・7・8、44%）が `gate.py` を触る。覆うテストは `test_docrebuild_gate.py`（31 件）にある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `core/converge/worktree.py` の worktree の lock と回収、`gate_workspace.py` の作業ディレクトリの扱い | 確認の worktree と、cross-review・cross-refactoring が使う worktree の扱いが同じモジュールに並ぶ。lock と後片付けの処理が重複していないかを、単位をまたいで見る候補にする |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 確認の流れの単位は見込みが 880 行で、上限の 1,000 行に近い | 実装の途中で上限を超えそうなら、Task 7 の送り先の確かめとリンクの確かめを後の単位へ移せるかを、単位の PR を出す前に conductor へ知らせる（承認の後の単位のファイルは書き換えない） |
| subreaper（`PR_SET_CHILD_SUBREAPER`）は Linux だけで使える | Linux 以外での扱いは詳細設計書の「担当の起動」の異常系に従う。テストは子を待つ関数と、待つ候補のプロセスとセッションの ID を返す関数を偽物にし、実際の子のプロセスを起動しない |

## 完了の定義

- [ ] 受け入れ条件 5066:1〜4 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `standard` の確かめの段階（範囲のテスト・lint・単位の PR の `cross-review` の収束）を通す
