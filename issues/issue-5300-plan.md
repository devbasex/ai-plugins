# issues/: Issue ごとのディレクトリにまとめ、閉じた Issue の文書が残ったら見つけるの実装計画（#5300）

受け入れ条件のハッシュ値: #5300=894628fc25a9

## 関連リンク

- 要求仕様: [issue-5300-requirements.md](./issue-5300-requirements.md)
- 設計書: [issue-5300-design.md](./issue-5300-design.md)、詳細設計書: [issue-5300-design-detail.md](./issue-5300-design-detail.md)
- モード: `standard`（公開インタフェースが変わり、触るファイルが 128 あるため。要求仕様書の「影響」の表）

## 修正対象

触るファイルは、詳細設計書の[モジュールマップ](./issue-5300-design-detail.md#モジュールマップ)と、設計書の[設計の結果](./issue-5300-design.md#設計の結果)の表から引き写した。関数ごとの仕様は詳細設計書の各セクションにある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/core/issue_docs.py` | パスの形の唯一の定義にする。新しい形の関数を足し、既存の関数と定数を新しい形にする |
| `plugins/ndf/src/ndf/domains/records/issues_decide.py`（新設） | 閉じた Issue の文書・移行の計画・再開の段階を決める純粋な判定 |
| `plugins/ndf/src/ndf/domains/records/issues_cmd.py`（新設） | `ndf records issues check`・`propose`・`answer`・`migrate`・`cleanup` |
| `plugins/ndf/src/ndf/domains/records/cli.py` | `issues` の 5 つのコマンドを登録する |
| `plugins/ndf/src/ndf/domains/records/spec.py` | 確定仕様化の後に空になった Issue のディレクトリを消す |
| `plugins/ndf/src/ndf/core/requirements_docs.py`・`requirements_decide.py`・`requirements_history.py`・`design_results.py`・`progress/requirements_stage.py` | 過去のコミットと工程の記録を、新旧の両方の形で読む（決定 3 の「履歴を読む経路」） |
| `plugins/ndf/src/ndf/core/plan/units_files.py`・`core/plan/cli.py`・`progress/units_sync.py`・`progress/units_read.py`・`progress/units_invoke.py`・`progress/plan/idle.py`・`domains/docrebuild/gate.py`・`domains/docrebuild/drive.py`・`domains/loop/design_tests.py`・`domains/materials/collect.py`・`domains/records/requirements_cmd.py` | 自前の正規表現と定数をやめて `issue_docs` を呼び、Issue のディレクトリを 1 階層下りて読む |
| `plugins/ndf/src/ndf/progress/run.py` | 次の工程を始める前に、作業場所の移行の計画を見る |
| `plugins/ndf/src/ndf/progress/model.py`・`plugins/ndf/contracts/workflow/progress.json` | 事象 `issues_answered`・`issues_refused` と階層 `repo` |
| `plugins/ndf/contracts/schemas/io/records.args.schema.json`・`records.result.schema.json` | 5 つのコマンドの引数と、結果の `items` の欄 |
| `.github/workflows/issues-stale.yml`（新設） | 週 1 回と手動で `check` を打つ |
| 手順書 28 本・`issues/README.md`・ほかの契約とスクリプトの文 | パスの例を新しい形にし、`check`・`propose`・`answer`・`migrate`・`cleanup` の使い方を足す |
| `.ndf/glossary.json`・`docs/glossary/glossary.json` | 用語集の検査の対象パスと保存元を新しい形にする（`migrate --with-settings` が書き換える） |
| `issues/` の下の文書 | このリポジトリの文書を新しい形へ移し、閉じた Issue の文書を片付ける（決定 7） |

`docs/glossary/glossary.json` は、設計書の用語の表にある 2 つの語（Issue のディレクトリ・閉じた Issue の文書）を足すために Task 12 でも触る。

## タスク分解

分け方と順番の理由: 1 回で全部の読み手を切り替えると、コードの直しとテストのパスの直しが合わせて 1,000 行を超える。そこで、パスの形を変える作業を次の 4 段に分ける。どの段の後もテストが通り、NDF が動く。

1. 振る舞いを変えずに、自前でパスの形を持つ読み手を `issue_docs` の呼び出しへ寄せる（Task 1）
2. `issue_docs` に新しい形の関数を足す（Task 2）
3. 過去のコミットと工程の記録を読む側を、新旧の両方の形で読めるようにする（Task 3）
4. 書く側と作業場所を読む側を、新しい形へ切り替える（Task 4）

3 を 4 より先に置くのは、4 で新しい形の文書を持つコミットが生まれた時点で、履歴を読む側が新しい形を読めなければならないためである。順を逆にすると、4 の中で履歴を読むテストが落ちる。

新しいコマンドは、依存の向き（詳細設計書の「`issues_cmd` → `issues_decide` → `issue_docs`」）に沿って、次の順に作る。

1. 検査（Task 5）。残りのコマンドが使う走査（`scan`）と結果の形を、検査が先に決めるため最初にする
2. 追跡しているファイルの移行（Task 6）
3. 人に聞く一覧の保存と回答の記録（Task 7）
4. 追跡していないファイルの片付け（Task 8）
5. 参照と追跡していないファイルの移行（Task 9）。移す前に人の承認が要るので、承認の記録（Task 7）の後に置く
6. 再開の入口（Task 10）

残りのタスクの置き場所は次のとおりである。

| タスク | 置き場所 | 理由 |
| --- | --- | --- |
| 確定仕様化（Task 11） | 新しいコマンドと並列 | `issue_docs` の新しい関数だけを使う |
| 手順書（Task 12） | すべてのコマンドの後 | コマンドの形が決まってから書く |
| このリポジトリの文書の移行と片付け（Task 13） | 最後 | `migrate`・`check`・`cleanup`・`finalize` がそろわないと打てない |

決定 7 は「実装の最初のユニットで片付ける」と書いている。片付けに使うコマンドはこの変更で作るため、コマンドがそろう最後の単位で行う。片付けを配置の変更と同じスプリントの Pull Request に載せるという決定 7 の選択は変わらない。

### Task 1: パスの形を持つ読み手を `issue_docs` の呼び出しへ寄せる

- **対象ファイル:** `plugins/ndf/src/ndf/core/issue_docs.py`、`plugins/ndf/src/ndf/core/plan/units_files.py`、`plugins/ndf/src/ndf/core/plan/cli.py`、`plugins/ndf/src/ndf/progress/units_sync.py`、`plugins/ndf/src/ndf/progress/plan/idle.py`、`plugins/ndf/src/ndf/domains/docrebuild/gate.py`、`plugins/ndf/src/ndf/domains/docrebuild/drive.py`、`plugins/ndf/src/ndf/domains/loop/design_tests.py`、`plugins/ndf/src/ndf/domains/materials/collect.py`、`plugins/ndf/src/ndf/domains/records/requirements_cmd.py`
- **変更内容:** 準備のリファクタリング（下の「リファクタリングの時機」）。`units_files` の `_UNITS_PATH`・`_DESIGN_PATH`・`UNITS_SUFFIX`・`PLAN_SUFFIX`、`units_sync._DOCUMENT`、`gate.GATE_DESIGNS`、`collect.design_files`・`design_tests._designs`・`requirements_cmd._FOLDER`・`idle._design_numbers` が自前で持つ旧い形のパスを、`issue_docs` の関数と定数を呼ぶ形にする。パスの形はまだ旧いままで、振る舞いは変えない
- **満たす受け入れ条件:** 無し（Task 4 で切り替える箇所を `issue_docs` の 1 か所にするための準備）
- **進め方:** 既存のテストを退行テストとして使い、テストの差分を 0 件に保ったまま置き換える。関数ごとに既存のテストが無い読み手には、置き換える前に今の振る舞いを縛るテストを足す

### Task 2: `issue_docs` に新しい形のパスの関数を足す

- **対象ファイル:** `plugins/ndf/src/ndf/core/issue_docs.py`、`plugins/ndf/tests/core/test_issue_docs.py`
- **変更内容:** `dir_name`・`doc_path`・`issue_dir_numbers`・`dir_numbers`・`legacy_parts`・`migrated_path`・`current_path`・`chosen_path` を新設する（詳細設計書の「issue_docs」）。既存の関数と定数はまだ変えない
- **満たす受け入れ条件:** 無し（Task 3〜5 と Task 11 が使う部品）
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。`123` が `1234` に当たらないこと、名前に番号が 2 つ以上ある要求仕様書の行き先が無いことを境界値として先に縛る

### Task 3: 過去のコミットと工程の記録を新旧の両方の形で読む

- **対象ファイル:** `plugins/ndf/src/ndf/core/requirements_docs.py::tree_candidates`、`plugins/ndf/src/ndf/core/requirements_docs.py::lookup`、`plugins/ndf/src/ndf/core/requirements_decide.py`、`plugins/ndf/src/ndf/core/requirements_history.py`、`plugins/ndf/src/ndf/core/design_results.py`、`plugins/ndf/src/ndf/progress/requirements_stage.py`、`plugins/ndf/src/ndf/progress/units_sync.py::_documents`、`plugins/ndf/tests/core/test_requirements_docs.py`、`plugins/ndf/tests/core/test_requirements_history.py`、`plugins/ndf/tests/core/test_design_results.py`、`plugins/ndf/tests/progress/test_requirements_stage.py`、`plugins/ndf/tests/progress/test_units_sync.py`
- **変更内容:** 決定 3 の「履歴を読む経路」。`--ref`・ブランチの起点・リリースの記録・設計の対象範囲の 4 つの読み方が、番号ごとに新旧の両方を候補にし、`chosen_path` で選ぶ。`requirements_history` は basename ではなく Issue の番号で候補をまとめ、配置の変更を削除に数えない。`units_sync._documents` は承認した HEAD の新旧の文書を選び、読み元と反映先のパスの組を返す。`_commit` は読み元の blob を反映先のパスへ書いてコミットする（詳細設計書の「文書を読み書きする側」）。`requirements_stage` は、記録のパスと問い合わせのパスを `current_path` で対応付けて照らすこと（`_last_step`・`move_requirements` の照合）だけを変える。`move_one` がファイルを読む元と書く先は、まだ記録のパスのままにする。書く側が旧い形のまま（Task 4 の前）でも、通常の要求作成と初回の移送が通るためである
- **満たす受け入れ条件:** 無し（要求仕様書の非機能の条件「移行性」を満たす。番号の付いた条件は持たない）
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。テストは決定 3 の「履歴を読む経路」の 8 つのテストを先に書く。Git の子プロセスの起動の回数を数えるテストも含める

### Task 4: 書く側と作業場所を読む側を新しい形へ切り替える

- **対象ファイル:** `plugins/ndf/src/ndf/core/issue_docs.py`、`plugins/ndf/src/ndf/core/requirements_docs.py::worktree_candidates`、`plugins/ndf/src/ndf/core/requirements_docs.py::_listed`、`plugins/ndf/src/ndf/core/plan/units_files.py`、`plugins/ndf/src/ndf/core/plan/cli.py`、`plugins/ndf/src/ndf/progress/units_read.py`、`plugins/ndf/src/ndf/progress/units_invoke.py`、`plugins/ndf/src/ndf/progress/plan/idle.py`、`plugins/ndf/src/ndf/progress/issue_values.py`、`plugins/ndf/src/ndf/core/run_trailer_decide.py`、`plugins/ndf/src/ndf/domains/records/requirements_cmd.py`、`plugins/ndf/contracts/data/review-criteria.json`、`plugins/ndf/contracts/schemas/io/loop.args.schema.json`、`plugins/ndf/contracts/worker/kinds.json`、`plugins/ndf/contracts/workflow/context.schema.json`、`plugins/ndf/contracts/workflow/review-units.schema.json`、`scripts/check-plugin-refs.py`、`scripts/launch-document-rebuild.sh`、`scripts/legacy-branch-decl.json`、`scripts/measure/const-facts.py`、`scripts/ndf-next-parity/parity/features.json`、`scripts/tests/test_ci_heavy_skip.py`、設計の結果に載るテスト（下の「エンジニア向けの補足」）
- **変更内容:** `issue_docs` の `design_issues`・`plan_issues`・`requirements_issue`・`requirements_path` と定数 `DESIGN_FILE`・`PLAN_FILE`・`PLAN_PATH`・`REQUIREMENTS_FILE`・`REQUIREMENTS_PATH` を新しい形にする。`Tree.listing` と要求仕様書の作業場所の読み方が、Issue のディレクトリを 1 階層下りる。書く側を新しい形にするのと同じ単位で、`requirements_stage.move_one` がファイルを読む元と書く先を `current_path(entry["path"])` に切り替える。契約とスクリプトの旧い形のパスを新しい形にする。テストの旧い形のパスを新しい形に直す
- **満たす受け入れ条件:** 2・3・15
- **進め方:** 要求仕様書・設計書・実装計画・単位のファイルが新しい形のパスに置かれる失敗するテストを先に書き、切り替える。要求の工程が書いた新しい形の要求仕様書を、初回の `move-requirements` が worktree の新しい形のパスへ移すテストも先に書く。切り替えた後、旧い形のパスを持つ既存のテストを直して全部を通す

エンジニア向けの補足: 直すテストは、設計書の「設計の結果」に載るテストのうち、Task 3・5〜11 に載せたもの（`test_requirements_history.py`・`test_design_results.py`・`test_requirements_stage.py`・`test_units_sync.py`・`test_issues_cmd.py`・`test_issues_decide.py`）を除いた 43 本である（`test_issue_docs.py`・`test_requirements_docs.py`・`test_run.py` は、Task 2・Task 3・Task 10 とも重なる）。単位のファイルの `files` に 1 本ずつ載せた。

### Task 5: 閉じた Issue の文書を見つける検査

- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/issues_decide.py`、`plugins/ndf/src/ndf/domains/records/issues_cmd.py`、`plugins/ndf/src/ndf/domains/records/cli.py`、`plugins/ndf/contracts/schemas/io/records.args.schema.json`、`plugins/ndf/contracts/schemas/io/records.result.schema.json`、`.github/workflows/issues-stale.yml`、`plugins/ndf/tests/domains/records/test_issues_decide.py`、`plugins/ndf/tests/domains/records/test_issues_cmd.py`
- **変更内容:** `issues_decide` の `issue_dirs`・`stale_items`・`legacy_items`・`verdict`、`issues_cmd` の `scan`・`issue_states`・`check`・`add_parsers`（`check` だけ）を作り、`ndf records issues check` を登録する。週 1 回のワークフローを置く。必須のチェックの照合（`required-checks-check`）に当たるかを打って確かめ、当たれば除外へ書く（設計書の「未確認のまま残ること」）
- **満たす受け入れ条件:** 10・11・12・13
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。設計書のテスト設計の「10・11」「12」「13」「`check` の結果の形」「`check` の照会の回数」の行を先にテストにする

### Task 6: 追跡しているファイルを新しい形へ移す `migrate`

- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/issues_decide.py`、`plugins/ndf/src/ndf/domains/records/issues_cmd.py`、`plugins/ndf/contracts/schemas/io/records.args.schema.json`、`plugins/ndf/tests/domains/records/test_issues_decide.py`、`plugins/ndf/tests/domains/records/test_issues_cmd.py`
- **変更内容:** `migration_plan`（追跡しているファイルの分類）・`migrate_resume`・`migrate`・`commit_moves`・`apply_moves`・`rename_noreplace` を作る。移行は 2 つのコミットに分け、1 つ目は名前の変更だけにする（決定 3 の「移行のコミットの作り方」）。`rename_noreplace` は `renameat2` の `RENAME_NOREPLACE` だけを使い、使えない環境では `link` と `unlink` に切り替えず元を残す。ブランチを進めた後に使えなくなったときは、段階 `rolling_back` を記録してから戻し、打ち直しで戻し済みの組を飛ばして続ける（詳細設計書の `migrate_resume`）
- **満たす受け入れ条件:** 1
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。テスト設計の「`migrate` の冪等」「`migrate` の衝突」「`migrate` が動かす範囲」「`migrate` の残すファイル」「移行のコミット」「リンクの境界」の行を先にテストにする

### Task 7: 人に聞く一覧を保存する `propose` と、回答を記録する `answer`

- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/issues_decide.py`、`plugins/ndf/src/ndf/domains/records/issues_cmd.py`、`plugins/ndf/src/ndf/core/places.py`、`plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/contracts/schemas/io/records.args.schema.json`、`plugins/ndf/contracts/schemas/io/records.result.schema.json`、`plugins/ndf/contracts/workflow/progress.json`、`plugins/ndf/src/ndf/progress/model.py`、`plugins/ndf/tests/domains/records/test_issues_decide.py`、`plugins/ndf/tests/domains/records/test_issues_cmd.py`、`plugins/ndf/tests/progress/test_model.py`
- **変更内容:** `propose`・`answer`・`approval`・`resent`・`refusal_key`・`refused` を作る。`propose` は `--machine` か `NDF_MACHINE_ID` のスプリントを契機にした一覧を保存し（両方あれば一致し、スプリントの `MACHINES.repo` が `repo_id` と同じで、このチェックアウトのスプリントであること（工程の記録に保存したチェックアウトの識別と、`--root` のメインディレクトリの `.ndf/var/checkout-id` の無作為な値の一致）を確かめる）。チェックアウトの識別はスプリントを作るときに工程の記録へ書き、この変更より前のスプリントには、文脈の worktree がこのチェックアウトの worktree の登録にありブランチが合うときだけ書き足す（設計書の決定 5 の「人に聞くこと」）。`repo_id` は `progress/command.py` から `core/places.py` へ移し、`progress.command` はそこから読む。`issues_cmd` が `progress.command` を読まないようにして、依存の輪を作らない。一覧には、完全な削除の前の確かめ直しに使うリポジトリ（owner と名前）も保存する、識別子と一覧のファイルの SHA-256 を返す。同じ依頼の打ち直しには同じ一覧を返す。片付けの一覧は、行ごとに行き先を求め、候補の条件は呼び手から受けずにパスから決め（`candidate_condition`）、行き先の版は、AI が中身を確かめたときに読んだ版を `--destination-version` で受け取って記録する（照会した時点の版は記録しない）。`propose` はリポジトリごとに 1 回の照会で、渡された版の組（確定仕様ならコミットとパスと blob）を裏付け、今の版と照らす。行き先の版が欠けた行や、渡された版が今の版と合わない行があれば、一覧を保存せずに `invalid` で止まる。`answer` は質問に添えた SHA-256（`--sha256`）・一覧のスプリント・回答の経路（`--via`・`--answer-id`）を確かめ、1 つのトランザクションで、事象 `issues_answered` をスプリントへ、拒否の行ごとの拒否の鍵（メインディレクトリの秘密の値による HMAC-SHA256）を `issues_refused` でリポジトリ単位（階層 `repo`）へ追記する（決定 5）。`progress.json` には、階層 `repo` の事象として `issues_refused` と、Task 8 が書く `issues_purged` を足す。結果のスキーマの `metrics` に `list`・`sha256`・`seqs` を、`items` の要素に一覧の行の欄（`target`・`sha256`・`condition`・`destination`）を足す。`model.py` の変え方は詳細設計書のとおりテストで決める
- **満たす受け入れ条件:** 無し（Task 8・9 が人の承認を読むための記録）
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。拒否が次のスプリントでも読め、別の作業場所の同じファイルに当たらないこと、拒否の記録にパスが現れないこと、`--by human` だけで経路の無い回答が承認にならないこと、質問の後に一覧を書き換えると承認にならないこと、回答の後は同じ中身の一覧でも識別子が別になり、結果を受け取らずに打ち直すと同じ識別子になること、行き先の無い片付けの候補が混ざると一覧を保存しないこと、行き先の版が欠けた行か、渡された版と今の版が合わない行があると一覧を保存しないこと、確定仕様の既定のブランチに無関係なコミットが入っても、行き先のパスの blob が同じなら渡された版をそのまま記録すること、拒否の追記の途中で失敗するとどちらの記録も残らないこと、承認を拒否で覆した後の元の承認の再送で拒否が最新のまま残ること、`propose` と `answer` の結果がスキーマの検証を通ることを先に縛る

### Task 8: 追跡していないファイルを退避して片付ける `cleanup`

- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/issues_decide.py`、`plugins/ndf/src/ndf/domains/records/issues_cmd.py`、`plugins/ndf/contracts/schemas/io/records.args.schema.json`、`plugins/ndf/tests/domains/records/test_issues_decide.py`、`plugins/ndf/tests/domains/records/test_issues_cmd.py`
- **変更内容:** `cleanup`・`purge`・`cleanup_resume`・`purge_rows`・`list_disposal` を作る。人の承認があるファイルだけを退避先へ移して照合し、`--purge` で照合済みの行だけを消す（決定 5）。`--purge --machine` はスプリントの契機（スプリントの完了か中止。クリーンアップの工程の完了では足りない）を工程の記録で確かめ、そのスプリントを契機にした一覧を扱い、消す直前に退避先のファイルの識別と SHA-256 を確かめ直す。消す候補の行がある一覧についてだけ、一覧に保存したリポジトリで条件を確かめ直す（`closed_with_destination` は開閉と行き先、`destination_only` は行き先だけ）。崩れたと確かめた行は保留、一時的に確かめられない行は照合済みのまま残す。消す行は「削除中」と削除用の名前を記録してから名前を変え、通知のシグナルを決めて書き込みのリースを取り、リンクの数・識別・SHA-256 を確かめ、手元の記録に `planned` を書いてから消す。消した後に記述子のリンクの数が 0 になったのを確かめて `done` を書く。手元の記録（`.ndf/var/issues-purged.jsonl`）を正本にし、階層 `repo` の事象 `issues_purged` はそこから作る。止まった後は手元の記録を先に読む `purge_resume` で続け、消したか見分けられない行は `unconfirmed` として残す。消した後に、退避先に残る文書と記録のそろい方で一覧の扱いを決め（「削除中」まで進んだ行が無い一覧は記録を求めない）、退避の記録、一覧のファイルの順に消す。通常の候補の Issue の開閉は、退避の前に作業場所ごとに 1 回だけ調べる。一覧の置き場のロックは `durable_locks` の `flock` の関数で取り、記述子を閉じるだけで放す。背景の処理が「保留」「衝突で保全」「見つからない」に決めた行には「未通知」の印を付け、報告のファイルを置いてから外す。スプリントの完了と中止の処理からの呼び出しは Task 10 で足す
- **満たす受け入れ条件:** 13
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。テスト設計の「`cleanup` の実行の条件と状態」「片付けの承認と退避」「追跡しているファイルの片付け」の行を先にテストにする。契機の前の `--purge` で何も消えないこと、途中で止めた `--purge` の打ち直しで残りだけが消えること、照合の後に退避先を編集した行が消えないこと、ほかの記述子が開いているファイル・リンクの数が 2 以上のファイル・消す直前に名前が差し替わったファイルが消えないこと、リースの解除の通知を受けても処理が終了しないこと、退避の後に Issue が再び開いた行が保留になり、GitHub を一時的に読めない行が照合済みのまま残ること、`destination_only` の行が開閉を見ないこと、消す候補が無い一覧で GitHub を読まないこと、消した直後に止めた行が `unconfirmed` として残り削除済みに数えないこと、記録のどこで止めても打ち直しで記録が重複しないこと、完了と中止のどちらの後でも `issues_purged` が標準の追記処理で書けること、行き先が消えた行を移さないこと、`--purge` の後に役目を終えた一覧のファイルが消え「衝突で保全」の行が残る一覧は残ることを含める

### Task 9: 用語集の参照と追跡していないファイルを移す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/issues_decide.py`、`plugins/ndf/src/ndf/domains/records/issues_cmd.py`、`plugins/ndf/tests/domains/records/test_issues_decide.py`、`plugins/ndf/tests/domains/records/test_issues_cmd.py`
- **変更内容:** `ref_rewrites` と `link_rewrites` を作り、`migration_plan` に承認待ちと移せないものの分類を足す。`link_rewrites` は、移動で指し先が変わる Markdown の相対リンク（移した文書の中のリンクと、ほかの文書から移す前のパスを指すリンク）を 2 つ目のコミットで直す。追跡していない文書は、リンクを直した後の本文の SHA-256 を移行の一覧に載せて承認を取る。追跡している `.ndf/glossary.json` は、スプリントの PR が承認ゲートを通ると確かめられないときは承認待ちにする。ステージした追加は、インデックスと作業ツリーの版ごとに照らして移し、版ごとの前後を移行の記録に書いてから動かす（作業ツリーから消したものは作業ツリーに作らない）。`migrate` が承認済みの一覧にある追跡していないファイルを移し、用語集の `pending_source` を書き換え、`--with-settings` で `.ndf/glossary.json` の対象パスを旧い形の glob と一致するときだけ新しい形にする
- **満たす受け入れ条件:** 5
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。テスト設計の「5（用語集の検査）」「`migrate` の用語集」の行を先にテストにする

### Task 10: 再開の入口で移行の計画を見る

- **対象ファイル:** `plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/src/ndf/contracts/result.py`、`plugins/ndf/tests/progress/test_run.py`、`plugins/ndf/tests/progress/test_command.py`、`plugins/ndf/src/ndf/progress/units_sync.py`、`plugins/ndf/tests/progress/test_units_sync.py`
- **変更内容:** `units_sync._layout_view` を新設し、旧い形で承認した文書を移行と同じ変換で新しい配置に写して三者の比べに使う。反映の要否と送る直前の照合と早期の終了は、実際のツリーの新しいパスで確かめる。旧い形の文書は変換した blob を承認したモードでインデックスへ入れて反映し、新しい形の文書は本文を読まずに blob の ID で比べる。`outgoing_errors` は、完了した移行の記録の全体を `commit_moves` と同じ判定（期待する中身との一致）で確かめ、未送信の移行のコミットと 0〜1 個の文書の反映のコミットを 1 回で送る（Task 6・Task 9 の移行の記録と `link_rewrites` を使う。詳細設計書の「文書を読み書きする側」）。`_migration_move` を新設し、`_drive` の `_compared_move` の後、`play_move` の前で呼ぶ。すぐ移せるものがあれば `migrate` のコマンドを、承認待ちがあれば質問を返す（決定 3 の「だれが、いつ `migrate` を打つか」）。スプリントを完了にする `_complete` と中止する `_cmd_cancel` が、事象 `completed`・`cancelled` を書いた後に `issues_cmd.purge` を呼ぶ。`_drive` の入口では、続きの必要な一覧を手元のファイルだけで選び（`due_lists`）、あれば一覧の置き場のロックを待たずに取り、取れたときだけロックの記述子を引き継いで `cleanup --purge --due --report-file --lock-fd` を背景で 1 つだけ起動して待たない（起動に失敗したらロックを放す）。子の標準入出力は `/dev/null` に向け、新しいセッションで起動する。背景の処理の結果は、残した行と、途中で止まったときの `cause`・止まったスプリント・打ち直しのコマンドを 1 回ごとのファイルで受け渡し、次の `next`・`work` が文字列にして `warnings` に載せる。ファイルは、`result.emit` が元の結果を出し標準出力の `flush` が通ったことを確かめてから、載せた分だけ消す。打ち直しのコマンドは `warnings` にだけ載せ、今のスプリントの `next` は変えない。完了・中止の事象を書いた直後に止まった場合はここで続く。削除の処理が止まっても完了と中止は取り消さず、結果の `next` に同じスプリントの `ndf records issues cleanup --purge --machine <ID>` を入れて打ち直せるようにする（決定 5 の「完全な削除」）
- **満たす受け入れ条件:** 無し（非機能の条件「移行性」）
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。テスト設計の「再開の入口」「記録した旧い形のパス」の行と、完了と中止の後に退避先の文書と役目を終えた一覧が片付くこと、完了・中止の事象を書いた直後に止めても次の `next`・`work` の入口が背景で起動し今の工程が待たないこと、一覧が無いか、保全・保留・承認の後に拒否された照合済みの行しか残らない（`list_disposal` が `keep` でほかに進める行が無い）なら入口で起動も GitHub の照会もしないこと、背景で起動した削除が保留・保全にした行が次の `next`・`work` の結果の `warnings` に元のパスと退避先とともに載ること、完了・中止の後の削除が前に終わったスプリントの一時的に確かめられなかった行も確かめ直すこと、入口の打ち直しのコマンドが今のスプリントの `next` を上書きしないこと、自動で呼んだときも退避先に残した行が結果の `warnings` に載ること、削除の処理が止まったときに `next` に打ち直しのコマンドが入ること、続けて通った 2 つの入口で背景の起動が 1 回だけであること（子の起動は代役にする）、背景の削除が止まったときに理由と打ち直しのコマンドが次の `next`・`work` の `warnings` に載ること、結果の形の誤りや標準出力の切断で報告のファイルが消えないこと、旧い形で承認した文書の同期が実際のツリーの新しいパスで照合され、承認したモードで反映されることを先にテストにする

### Task 11: 確定仕様化が空になった Issue のディレクトリを消す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/spec.py`、`plugins/ndf/tests/domains/records/test_spec.py`
- **変更内容:** `finalize` が消す前に境界を確かめ、消した後に `_remove_empty_dirs` で空の Issue のディレクトリを消す（決定 6）。新しい形のパスを `--remove` に渡したとき、用語集の語が確定仕様へ付け替わることも確かめる（設計書の「未確認のまま残ること」）。`test_spec.py` は設計の結果に無いが、詳細設計書がこのテストで確かめると定めているので足す
- **満たす受け入れ条件:** 4
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 12: 手順書・README・用語集を新しい配置に合わせる

- **対象ファイル:** 設計の結果に載る `plugins/ndf/skills/` の下の手順書 28 本、`plugins/ndf/contracts/worker/document-rebuild.md`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/src/ndf/checks/README.md`、`scripts/ndf-next-parity/README.md`、`issues/README.md`、`docs/glossary/glossary.json`
- **変更内容:** パスの例を `issue_docs` が返す形にする。`worktree` に `check` と結果ごとの扱い・片付けの手順と、完全な削除は NDF が完了と中止の後に呼ぶことと止まったときの打ち直しを、`restart` と `development-workflow` に `migrate`・`propose`・`answer` を足す（詳細設計書の「手順書 28 本」）。`issues/README.md` に新しい配置・番号を持たない文書の置き場所・閉じた Issue の文書の扱いを書き、「1 つの issue につき 1 ファイル」の記述を消す。用語集に 2 つの語を足す
- **満たす受け入れ条件:** 14
- **進め方:** 文書なのでテスト駆動にしない（`.md` の文言を照らすテストは書かない）。書いた後に、手順書に書いたコマンドを打って結果を確かめる

### Task 13: このリポジトリの文書を移し、溜まった文書を片付ける

- **対象ファイル:** `.ndf/glossary.json`、`docs/glossary/glossary.json`、`issues/` の下の文書
- **変更内容:** 決定 7 の手順 1〜7。スプリントの作業場所で `migrate --with-settings` を打って追跡している文書を移し、`check` で閉じた Issue の文書を見つけ、開いている Issue のうち確定仕様化だけが残ったものを 4 つの確かめで決めて、`finalize` か `git rm` で片付ける。片付けた文書の一覧を Pull Request の本文に載せる。4 つ目の確かめでは、実装の工程の完了の記録か、`issues/` の外を変えて受け入れ条件の結果を本文に持つ実装の PR のマージを確かめ、設計の PR だけがマージされた準備中の Issue を外す。関連する PR があること・開いた PR が無いこと・ユニットのファイルが無いことだけでは実装済みとしない。メインディレクトリの追跡していない 5 つは、行き先を確かめて `propose` で一覧を保存し、人の承認を求め、承認されたものだけを `cleanup` で片付ける
- **満たす受け入れ条件:** 1・6・7・8・9
- **進め方:** コマンドを打って確かめる作業で、テスト駆動にしない。マージの前に、ブランチの先端のツリーを 2 つの方法で確かめる。旧い配置は、`git ls-tree --name-only HEAD issues/` で直下を列挙し、`issue-` で始まるファイルが無いことを確かめる。新しい配置は、`git ls-tree -r --name-only HEAD issues/` で Issue のディレクトリの中を再帰で列挙し、ディレクトリ名に含まれるすべての番号の開閉を GitHub で確かめる。すべての番号が閉じたディレクトリ（閉じた 11 件を含む）が残っていないことを確かめる。あわせて、作業中の Issue が必要とする文書と、開いている Issue と共有するために残す文書が残っていることを確かめる。実装済みで確定仕様化だけが残った開いている Issue の文書は残す対象ではなく、受け入れ条件 7 のとおり片付けた結果（PR の本文の片付けた文書の一覧）で確かめる

## レビューの単位

分け方の理由: 1 つの課題を 1 単位にすると見込みが約 6,800 行になり上限の 1,000 行を超えるので、タスクの依存の向きで 13 単位に分けた。パスの形を変える作業は、振る舞いを変えない準備 → 新しい関数 → 履歴の読み方 → 切り替えの 4 単位にし、どの単位の後もテストが通るようにした。新しいコマンドは `issues_decide` と `issues_cmd` を共有するので、コマンドごとに単位を分けて直列にした。行数は追加と削除の和で、Task 13 で `migrate` が移すファイル（名前の変更だけで中身の差分は 0 行）と片付けで消す文書（`issues/` の下）と、`migrate` が書き換える `docs/glossary/glossary.json` の `pending_source` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues' ':(exclude)docs/glossary/glossary.json'`）。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| パスの形を issue_docs へ寄せる | Task 1 | 無し | 300 | 1 | 無し | 1 |  |
| 新しい形のパスの定義 | Task 2 | 無し | 350 | 2 | パスの形を issue_docs へ寄せる（どちらも issue_docs.py を触り、新しい関数は準備で寄せた定数の隣に足す） | 2 |  |
| 履歴を新旧の形で読む | Task 3 | 無し | 750 | 3 | 新しい形のパスの定義（旧い形と新しい形の対応付け（legacy_parts・migrated_path・chosen_path）を使う） | 3 |  |
| 新しい形への切り替え | Task 4 | 5300:2・5300:3・5300:15 | 900 | 4 | 履歴を新旧の形で読む（切り替えで新しい形の文書を持つコミットが生まれる前に、履歴を読む側が新しい形を読めなければならない） | 6 |  |
| 閉じた Issue の検査 | Task 5 | 5300:10・5300:11・5300:12・5300:13 | 800 | 3 | 新しい形のパスの定義（Issue のディレクトリの番号を読む関数（issue_dir_numbers・dir_numbers・legacy_parts）を使う） | 4 |  |
| 追跡しているファイルの移行 | Task 6 | 5300:1 | 850 | 4 | 閉じた Issue の検査（同じ issues_decide.py・issues_cmd.py に足し、検査が決めた走査（scan）と結果の形を使う） | 7 |  |
| 人の回答の記録 | Task 7 | 無し | 450 | 5 | 追跡しているファイルの移行（同じ issues_decide.py・issues_cmd.py に足し、拒否の退避に rename_noreplace を使う） | 8 |  |
| 追跡していないファイルの片付け | Task 8 | 5300:13 | 650 | 6 | 人の回答の記録（同じ issues_decide.py・issues_cmd.py に足し、退避の承認を answer の記録から読む） | 9 |  |
| 参照と追跡していないファイルの移行 | Task 9 | 5300:5 | 500 | 7 | 追跡していないファイルの片付け（同じ issues_decide.py・issues_cmd.py に足し、追跡していないファイルの移行の承認を answer の記録から読み、上書きしない移動を共有する） | 10 |  |
| 再開の入口の移行 | Task 10 | 無し | 350 | 8 | 参照と追跡していないファイルの移行（移行の計画（承認待ち・移せないものの分類を含む）がそろってから再開の入口に入れる）、新しい形への切り替え（test_run.py の旧い形のパスを切り替えで直した後に足す） | 11 |  |
| 確定仕様化の空のディレクトリ | Task 11 | 5300:4 | 200 | 3 | 新しい形のパスの定義（空になったディレクトリが Issue のディレクトリかを dir_numbers で決める） | 5 |  |
| 手順書と README | Task 12 | 5300:14 | 650 | 9 | 新しい形への切り替え（手順書のパスの例を切り替えた後の issue_docs の形に合わせる）、再開の入口の移行（手順書が migrate・answer・check を再開の入口とともに説明する）、確定仕様化の空のディレクトリ（確定仕様化の手順に空のディレクトリの扱いを書く） | 12 |  |
| このリポジトリの文書の移行と片付け | Task 13 | 5300:1・5300:6・5300:7・5300:8・5300:9 | 60 | 10 | 手順書と README（docs/glossary/glossary.json を同じく触り、移行と片付けは手順書に書いたとおりに打つ） | 13 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | パスの形を issue_docs へ寄せる | パスの形を issue_docs へ寄せる: 無し | 無し |
| 2 | 新しい形のパスの定義 | 新しい形のパスの定義: 無し | パスの形を issue_docs へ寄せる → 新しい形のパスの定義: どちらも issue_docs.py を触り、新しい関数は準備で寄せた定数の隣に足す |
| 3 | 履歴を新旧の形で読む、閉じた Issue の検査、確定仕様化の空のディレクトリ | 履歴を新旧の形で読む: 閉じた Issue の検査、追跡しているファイルの移行、人の回答の記録、追跡していないファイルの片付け、参照と追跡していないファイルの移行、確定仕様化の空のディレクトリ<br>閉じた Issue の検査: 履歴を新旧の形で読む、新しい形への切り替え、確定仕様化の空のディレクトリ<br>確定仕様化の空のディレクトリ: 履歴を新旧の形で読む、新しい形への切り替え、閉じた Issue の検査、追跡しているファイルの移行、人の回答の記録、追跡していないファイルの片付け、参照と追跡していないファイルの移行、再開の入口の移行 | 新しい形のパスの定義 → 履歴を新旧の形で読む: 旧い形と新しい形の対応付け（legacy_parts・migrated_path・chosen_path）を使う<br>新しい形のパスの定義 → 閉じた Issue の検査: Issue のディレクトリの番号を読む関数（issue_dir_numbers・dir_numbers・legacy_parts）を使う<br>新しい形のパスの定義 → 確定仕様化の空のディレクトリ: 空になったディレクトリが Issue のディレクトリかを dir_numbers で決める |
| 4 | 新しい形への切り替え、追跡しているファイルの移行 | 新しい形への切り替え: 閉じた Issue の検査、追跡しているファイルの移行、人の回答の記録、追跡していないファイルの片付け、参照と追跡していないファイルの移行、確定仕様化の空のディレクトリ<br>追跡しているファイルの移行: 履歴を新旧の形で読む、新しい形への切り替え、確定仕様化の空のディレクトリ | 履歴を新旧の形で読む → 新しい形への切り替え: 切り替えで新しい形の文書を持つコミットが生まれる前に、履歴を読む側が新しい形を読めなければならない<br>閉じた Issue の検査 → 追跡しているファイルの移行: 同じ issues_decide.py・issues_cmd.py に足し、検査が決めた走査（scan）と結果の形を使う |
| 5 | 人の回答の記録 | 人の回答の記録: 履歴を新旧の形で読む、新しい形への切り替え、確定仕様化の空のディレクトリ | 追跡しているファイルの移行 → 人の回答の記録: 同じ issues_decide.py・issues_cmd.py に足し、拒否の退避に rename_noreplace を使う |
| 6 | 追跡していないファイルの片付け | 追跡していないファイルの片付け: 履歴を新旧の形で読む、新しい形への切り替え、確定仕様化の空のディレクトリ | 人の回答の記録 → 追跡していないファイルの片付け: 同じ issues_decide.py・issues_cmd.py に足し、退避の承認を answer の記録から読む |
| 7 | 参照と追跡していないファイルの移行 | 参照と追跡していないファイルの移行: 履歴を新旧の形で読む、新しい形への切り替え、確定仕様化の空のディレクトリ | 追跡していないファイルの片付け → 参照と追跡していないファイルの移行: 同じ issues_decide.py・issues_cmd.py に足し、追跡していないファイルの移行の承認を answer の記録から読み、上書きしない移動を共有する |
| 8 | 再開の入口の移行 | 再開の入口の移行: 確定仕様化の空のディレクトリ | 参照と追跡していないファイルの移行 → 再開の入口の移行: 移行の計画（承認待ち・移せないものの分類を含む）がそろってから再開の入口に入れる<br>新しい形への切り替え → 再開の入口の移行: test_run.py の旧い形のパスを切り替えで直した後に足す |
| 9 | 手順書と README | 手順書と README: 無し | 新しい形への切り替え → 手順書と README: 手順書のパスの例を切り替えた後の issue_docs の形に合わせる<br>再開の入口の移行 → 手順書と README: 手順書が migrate・answer・check を再開の入口とともに説明する<br>確定仕様化の空のディレクトリ → 手順書と README: 確定仕様化の手順に空のディレクトリの扱いを書く |
| 10 | このリポジトリの文書の移行と片付け | このリポジトリの文書の移行と片付け: 無し | 手順書と README → このリポジトリの文書の移行と片付け: docs/glossary/glossary.json を同じく触り、移行と片付けは手順書に書いたとおりに打つ |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | 旧い形のパスを自前の正規表現と定数で持つ 10 ファイルを、`issue_docs` の呼び出しへ寄せる（Task 1） | 同じ形を 1 つのモジュールに集める（決定 3）前に寄せておくと、切り替え（Task 4）が `issue_docs` の 1 か所の変更とテストの直しだけになり、1 単位の上限に収まる。寄せる作業は振る舞いを変えないので、テストの差分 0 件で確かめられる。測った値: `issue_docs.py` は 68 行、13 タスクのうち 4 つ（Task 1〜4）が `issue_docs.py` を触る、`test_issue_docs.py` で旧い形のパスを含む行は 24 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `issues_decide.py`・`issues_cmd.py`（Task 5〜9 の 5 単位が触る）と、`rename_noreplace` と `requirements_stage._move_from` の退避の扱い（同じ形の処理） | 5 単位が同じ 2 ファイルに足していくので、単位をまたいだ重複が出やすい。上書きしない移動と空の退避先の片付けは、`migrate`・`cleanup`・移送で似た形になる |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| Task 13 で #5300 自身の文書も `issues/5300/` へ移る。スプリントの後の工程（完了判定・確定仕様化）を動かす NDF は配布済みの版で、旧い形のパス（`issues/issue-5300-*.md`）しか読まない | Task 13 を最後の単位にして、実装の単位を流す間は旧い形のまま読めるようにする。Task 13 の後の工程を配布済みの版で動かすか、作業場所の版で動かすかは、設計承認の時点で決める（下の「エンジニア向けの補足」） |
| 切り替え（Task 4）の後、同じ時期に別の Pull Request が `issues/issue-*` を足すと、旧い形のファイルが戻る | `check` が `legacy_layout` として知らせる（設計書の「影響と危険」）。Task 13 の直前に `main` を取り込み、`migrate` を打ち直す |
| Task 4 の見込みが上限に近い（約 900 行） | テストのパスの直しが大半なので、超えそうなら契約とスクリプトの直しを Task 12 へ移す。分け直すときは承認を取り直す |

エンジニア向けの補足: 配布済みの NDF（11.3.1）の `issue_docs.PLAN_PATH`・`REQUIREMENTS_PATH` は、旧い形（`issues/issue-<番号>-plan.md`・`issues/issue-<番号>-requirements.md`）だけに当たる正規表現である（`plugins/ndf/src/ndf/core/issue_docs.py` の 19・23 行目）。Task 13 より前の単位では、スプリントブランチの #5300 の文書は旧い形のまま残る。

## 切り戻し手順

- Task 1〜12 は、それぞれの単位の Pull Request を revert すれば戻る。工程の記録は旧い形のパスのまま書き換えないので、戻した後も読める
- Task 13 の追跡しているファイルの移行と片付けは、対象のコミットを revert して戻す
- Task 13 で退避した追跡していないファイルは、Git の履歴に無いので revert では戻らない。退避先（`.ndf/var/issues-cleanup/<一覧の識別子>/`）に実体が残っている間に、元のパスに別のファイルが無いことを確かめてから、退避先から元のパスへ戻す
- `cleanup --purge` で完全に削除したファイルは復元できない

## 完了の定義

- [ ] 受け入れ条件（1〜15）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 6〜9 と 14 は、コマンドを打った結果（`git ls-tree --name-only` の出力、片付けの一覧、人の承認）が Pull Request の本文か作業の報告にある
- [ ] `standard` の確かめの段階（範囲テスト・全体テスト・`bash scripts/check-lint.sh`・`claude plugin validate .`）を通す。詳しくは `quality-gates`
