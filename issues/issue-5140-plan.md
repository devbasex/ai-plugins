# 工程「要求と受け入れ条件」: まとめ用の Issue の要求仕様書 1 本で完了し、同じスプリントのまま先へ進める実装計画（#5140）

受け入れ条件のハッシュ値: #5140=94c8a78d19bb

## 関連リンク

- 要求仕様: [issue-5140-requirements.md](./issue-5140-requirements.md)
- 設計書: [issue-5140-design.md](./issue-5140-design.md)、詳細設計書: [issue-5140-design-detail.md](./issue-5140-design-detail.md)
- モード: standard（スプリントの入力の値。課題が 2 件のスプリントなので、実装計画は省けない）

## 修正対象

詳細設計書の「モジュールマップ」と、構成要素ごとの関数の仕様からコピーした。テストと文書のファイルは設計書の「設計の結果」の触るファイルからコピーした。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/progress/repo_guard.py`（新設） | `repo_id`・`_without_userinfo`・`machine_repo` を移し、所属の照合 `ensure_same_repo` と、それを必要になった時点で 1 回だけ行う `lazy_affiliation`、記録の所属と作業場所の識別を比べる `same_repo`（記録が空なら偽）、定数 `GUARDED` を置く |
| `plugins/ndf/src/ndf/progress/command.py` | `repo_id` を `repo_guard` から読み直す。`with_store` が照合を呼ぶ。`_check_carry` が `same_repo` で写し元を照合し、断る文から識別を外す。`_prepare_new`・`_cmd_new`・`_cmd_toggle` が置き換え・照会の停止・有効に戻すときの値を扱う。`_cmd_new` は照会の一時的な失敗を、待ちの記録と同じ規則（`retry_seconds`）で同じプロセスの中で打ち直す |
| `plugins/ndf/src/ndf/progress/recover.py` | `machine_repo` を `repo_guard` から読み直す |
| `plugins/ndf/src/ndf/core/issue_docs.py` | 本文の 1 行目からまとめた番号を読む `merged_issues` を足す |
| `plugins/ndf/src/ndf/adapters/github_authors.py`（新設） | 番号の一覧について、Issue か・本文・作成者・編集した人を 1 回の照会で読む。存在しない番号と、権限の不足などで読めない番号を誤りの種類で見分ける |
| `plugins/ndf/src/ndf/adapters/github.py`・`github_limits.py` | `GitHub.graphql` が誤りの `path` と種類の組（`typed_paths`）を `GitHubError` に残す（`github.py` は 1 行の変更） |
| `plugins/ndf/src/ndf/progress/requirements_group.py`（新設） | スプリントの番号と出力のパスから、受ける番号・まとめの対応・誤りを決める |
| `plugins/ndf/src/ndf/progress/requirements_wait.py`（新設） | 照会の待ちの記録を作り、読んで、再開してよいかを決める |
| `plugins/ndf/src/ndf/progress/requirements_stage.py` | 出力の検査をまとめの解決へ差し替え、置き換えとまとめの対応をイベントに載せる。移送を要求の工程の回に結び付ける |
| `plugins/ndf/src/ndf/progress/reopening.py` | 開き直しと有効に戻すときに番号を戻す。`keep` の比較と、要求の工程の完了に共通の確定（`complete_requirements`）。`revoker` を `gate/finishing.py` から移し、`run` への依存を外す |
| `plugins/ndf/src/ndf/progress/run.py` | `_finish_stage`・`_resume`・`_drive`・`advance`・`work`・`wait` から、要求の工程の終わり・共通の確定・待ちの判定を呼ぶ |
| `plugins/ndf/src/ndf/progress/gate/finishing.py` | `finish`・`check` の打ち直し・待ち・開き直しの扱い |
| `plugins/ndf/src/ndf/progress/gate/asking.py`・`gate/answering.py`・`run_approval.py` | 設計承認ゲートの資料・提示の記録・回答のイベントに、承認した要求の版を載せる。回答の確定で提示の版を今の文脈と照合する |
| `plugins/ndf/src/ndf/core/merge_approval.py` | `write_revocations` が `hub.dequeue` の結果を捨てずに、PR ごとの結果を返す |
| `plugins/ndf/src/ndf/progress/plan/touches.py` | 設計書を探す番号をスプリントの文脈から取る |
| `plugins/ndf/contracts/workflow/context.schema.json` | `issues` の説明に書き込み元を足す |
| `plugins/ndf/contracts/workflow/progress.json` | `manual_finished` の `from` に `running` を足す（待ちのある要求の工程への `finish`）。`outputs_recorded` を書ける状態に `disabled` を足す（引き継いで無効のままの要求の工程へ、直した SHA-256 を記録する `replayed_finish`） |
| テスト | `tests/progress/test_requirements_stage.py`・`test_requirements_group.py`（新設）・`test_requirements_wait.py`（新設）・`test_repo_guard.py`（新設）・`tests/adapters/test_github_authors.py`（新設） |
| 手順書と確定仕様 | `skills/requirements-design/SKILL.md`・`skills/progress-tracking/SKILL.md`・`skills/issue-plan-strategy/references/parallel-plan.md`・`docs/specifications/ndf-requirements-doc-as-source.md` |

## タスク分解

分け方と順番の理由:

- 行数の上限（1 ファイル 1000 行）に近い `command.py`（985 行）に、照会の停止と有効に戻す扱いを足す。足す前に、詳細設計書が決めたリポジトリの識別の移設を、振る舞いを変えない準備のリファクタリングとして最初に行う（Task 1）。移設でできた余地に後のタスクが積む
- 種類が機能追加なので、次に今の振る舞いを縛る退行テストを置く（Task 2）。まとめないスプリントで、出力の検査が GitHub を読まず、受ける出力と断る理由が変わらないこと（受け入れ条件 10）を、検査を差し替える前に固定する
- 依存の向き（詳細設計書の「依存の向き」）に沿って、下の層から作る。1 行目の形と照会（Task 4）→ まとめの解決（Task 5）→ 出力の検査の差し替え（Task 6）の順で、各タスクは前のタスクの関数を呼ぶ
- 照会の待ち（Task 7）・移送（Task 9）・開き直し（Task 8）は、どれも Task 6 が置く工程の回（`stage_epoch`）と有効な完了（`effective_completion`）を使うので、Task 6 の後に置く
- 移送（Task 9）は、照会の待ち（Task 7）と同じ `contracts/workflow/progress.json` の状態遷移を変えるので、Task 7 の後に置く
- 所属の照合（Task 3）は、ほかのタスクの関数を使わず、移設した `repo_id` だけを使うので、Task 1 の直後に置く
- 1 行目の形と照会（Task 4）とまとめの解決（Task 5）は、`repo_guard` を読まない（照会先は URL の文字列で受ける）。このため、準備と所属の照合（Task 1・3）を待たずに並べて進める。所属の照合が先に必要なのは、解決を通常の入口につなぐ Task 6 である
- 手順書と確定仕様（Task 10）は、振る舞いがそろってから書く

### Task 1: リポジトリの識別を `repo_guard.py` へ移す（準備のリファクタリング）

- **対象ファイル:** `plugins/ndf/src/ndf/progress/repo_guard.py`（新設）、`plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/src/ndf/progress/recover.py`
- **変更内容:** `command.repo_id`・`command._without_userinfo`・`recover.machine_repo` の本体を `repo_guard.py` へ移し、元の場所は同じ名前で読み直すだけにする。今の呼び出し（それぞれ 7 か所）は変えない
- **満たす受け入れ条件:** 無し（振る舞いを変えない）
- **進め方:** テストを変えずに移し、既存のテストの差分が 0 件で通ることを確かめる

### Task 2: まとめないスプリントの出力の検査を縛る退行テスト

- **対象ファイル:** `plugins/ndf/tests/progress/test_requirements_stage.py`
- **変更内容:** 出力がスプリントの Issue のパスだけのとき GitHub を読まないこと、欠けたパスと余分なパスを今の理由で断ることを確かめるテストを足す
- **満たす受け入れ条件:** 10
- **進め方:** 今のコードで通るテストを書く。Task 6 の差し替えの後も通り続けることで退行を拾う

### Task 3: 所属の照合を DB を開く共通の入口に置く

- **対象ファイル:** `plugins/ndf/src/ndf/progress/repo_guard.py`、`plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/tests/progress/test_repo_guard.py`（新設）
- **変更内容:** `ensure_same_repo`・`same_repo`・`lazy_affiliation`・`GUARDED` を置き、`with_store` が `next`・`work`・`finish`・`check`・`move-requirements` に、照合を最初に必要になった時点で 1 回だけ行う関数を渡す。照合を呼ぶのは要求の工程の出力を読む処理と移送だけで、ほかの工程の `next`・`work` では Git を起動しない（設計書の「GitHub を読む回数の上限」）。記録に `repo` が無いステートマシンは、既存の `command.read_own_current` と同じく所属を伏せた文で断る。`_check_carry` も `same_repo` で照合し、断る文から両方の識別を外す
- **満たす受け入れ条件:** 無し（設計書の「処理の流れ」の所属の照合）
- **進め方:** 違うリポジトリで 5 つの入口が本文とファイルを読む前に断るテストと、所属が空の記録を、ID の短いキーが作業場所のキーと同じでも断るテスト、`--carry` の断る文に識別が出ないテストを書いて落とす → 照合を足して通す → 整理

### Task 4: まとめの 1 行目の形と、Issue の書き手の照会

- **対象ファイル:** `plugins/ndf/src/ndf/core/issue_docs.py`、`plugins/ndf/src/ndf/adapters/github_authors.py`（新設）、`plugins/ndf/tests/adapters/test_github_authors.py`（新設）、`plugins/ndf/tests/core/test_issue_docs.py`、`plugins/ndf/src/ndf/adapters/github.py`、`plugins/ndf/src/ndf/adapters/github_limits.py`
- **変更内容:** `merged_issues` が本文の 1 行目 `まとめ: #A #B` を読む。`read_authors` が番号の一覧について、Issue か Pull Request か・本文・作成者・編集した人と編集の履歴の件数を、別名でまとめた 1 回の照会（`GitHub.repository` に `every_error=True`）で読む。存在しない番号は、別名を指す誤りがすべて `NOT_FOUND` のときだけ `missing` にし、`FORBIDDEN` などが混ざれば `GitHubError` を投げる（詳細設計の「別名ごとの不存在と、ほかの誤りの見分け」）。そのため `GitHub.graphql` が誤りの `path` と種類の組（`typed_paths`）を `GitHubError` に残す 1 行を変える。`merged_issues` の単体テストは、設計の結果の表に無い既存の `plugins/ndf/tests/core/test_issue_docs.py` に足す（`issue_docs.py` の既存のテストがここにあるため）
- **満たす受け入れ条件:** 12
- **進め方:** 1 行目でない行・コードの囲みの中を読まないこと、Pull Request の番号を Issue と扱わないこと、履歴が途中までしか返らない応答を見分けること、`FORBIDDEN` と `NOT_FOUND` が混ざった応答を不存在にしないことのテストを書いて落とす → 実装 → 整理

### Task 5: まとめの解決

- **対象ファイル:** `plugins/ndf/src/ndf/progress/requirements_group.py`（新設）、`plugins/ndf/tests/progress/test_requirements_group.py`（新設）
- **変更内容:** `resolve` が、スプリントの番号と出力のパスから、受ける番号・まとめの対応・誤り（覆わない番号・スプリントの外の番号・重なり・信用できない書き手）を決める。照会の停止は `LookupStopped` で返す
- **満たす受け入れ条件:** 3、4、5、11
- **進め方:** 詳細設計書の「まとめの解決」の分岐の条件と結果の表から 1 行ずつテストを書いて落とす → 実装 → 整理

### Task 6: 出力の検査をまとめの解決へ差し替え、スプリントの番号を置き換える

- **対象ファイル:** `plugins/ndf/src/ndf/progress/requirements_stage.py`、`plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/gate/finishing.py`、`plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/contracts/workflow/context.schema.json`、`plugins/ndf/tests/progress/test_requirements_stage.py`
- **変更内容:** `checked_output`・`converted`・`recorded_docs`・`finish_requirements` がまとめの解決を使い、置き換えとまとめの対応を終了と同じ書き込みに載せる。照会の前にファイルを読んでパスと SHA-256 を確定する。照会先は所属の照合の結果（`Affiliation`）から作り、リモートの無いリポジトリでは照会しない。渡された `issues`・`merged` を外す。`stage_epoch`・`end_of_stage`・`guarded_write`・`effective_completion`・`replayed_finish` を置き、`_finish_stage`・`_finish_refusal`・`_cmd_finish` から呼ぶ。`end_of_stage` は未選別の `merged` に `merge_edits` があれば照会せずに `precondition` で止める。`finish` に、記録済みの作業の結果から出力を組み立てる `--from-work` を足す（`command._add_stage_writes`）。完了の書き込みは、回と文脈の `issues` を書き込みの時点で照合する。完了済みの工程への違う出力を断る
- **満たす受け入れ条件:** 1、2、3、4、5、8、9、11、12
- **進め方:** C の 1 本・C と D の 2 本で完了し文脈の `issues` が置き換わるテストを書いて落とす → 実装 → Task 2 の退行テストが通り続けることを確かめる → 整理

### Task 7: 照会の待ちと再開

- **対象ファイル:** `plugins/ndf/src/ndf/progress/requirements_wait.py`（新設）、`plugins/ndf/src/ndf/progress/requirements_stage.py`、`plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/gate/finishing.py`、`plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/src/ndf/progress/repo_guard.py`、`plugins/ndf/contracts/workflow/progress.json`、`plugins/ndf/tests/progress/test_requirements_wait.py`（新設）
- **変更内容:** GitHub に届かないとき工程を失敗にせず、待ちの記録を書く。`_finish_stage` は待ちを書いたら停止の結果を返し、`_resume`・`_drive` はそれを返して `work` の駆動のループを抜ける。`next` と `work` は照会の前に待ちを判定し（行が開始前・失敗済みでも、待ちの記録があれば工程を始めない）、時刻の前は結果の `next` に `ndf progress wait <ID>` を返す。`run.wait` には照会・完了・取り消しを足さず、`wait_until_due` で、既存の稼働待ちと同じ間隔で待ちの記録を読み直しながら時刻まで待つ（読み直しは最後のイベントの番号だけを問い合わせ、増えた分だけを読む。別の呼び出しが待ちを書き直したら新しい記録で待ち続ける）。待ちが閉じれば時刻を待たずに今の状態を返し、上限が先なら `wait_timeout` でなく `transient` と `next` に `wait` を返し（レーンの稼働確認が作業の稼働と取り違えないため）、時刻に達したら結果 `ok` と、結果の `next` に `ndf progress next <ID>` を返す。ほかの再開が排他を持つ間は、作業の稼働を待つのと同じく同じプロセスで待つ。照会と完了を書く入口は `next`・`work`・`finish` の 3 つで、時刻の後の `next`・`work`・`finish` は、`claimed_resume` で再開する呼び出しを 1 つに決め（排他は完了か新しい待ちを書き終えるまで持つ）、照会だけをやり直す。これにより、呼び出し側は既存の「工程の作業を待つ」の手順のまま `wait` を背景で起動し、`ok` の `next` を打つだけで再開が進み、時刻の前の `next` を起動せず、呼び出し側のセッションが終わっても引き継いだセッションの `next` が `wait` へつなぐ。待ちの記録には止まった入口（`work`・`finish`）と `finish` の `--reason` を残し、再開で書くイベント（`finished` か `manual_finished`）を入口で決める。回数を使い切ったときは、行が実行中なら工程を失敗にし、開始前・失敗済みなら行の状態を変えない。待ちの記録の後に行の `disabled`・`failed`・`retry`・`cancelled` があるか、スプリントが中止済みなら、その待ちは使わない。待ちのある要求の工程への `disable` は再開と同じ排他を取ってから書き（`work` で止まった実行中の行のため、`progress.json` の `disabled` の `from` に `running` を足し、有効な待ちのある要求の行だけに通す）、完了の書き込み（`guarded_write`）は使った待ちが今も有効かも照合する。`check` は `precondition` の待ちでは `next` を載せない。再開の照会が `precondition` で止まったら、結果に `next` を載せず、直した後のコマンドは `routes` にだけ載せる。`wait`・`check`・`finish`・`new` の待ちの扱い（`new` は同じプロセスの中で `retry_seconds` の秒だけ眠って打ち直す。1 回の眠りは設定の頭打ち（60 秒）までで、GitHub がそれより長い秒を示せば眠らずに `transient` と `cause.retry_after` を返す。眠りはモジュールの `requirements_wait.SLEEP` で受け、テストは公開の入口 `finishing.main` から打つ）、待ちのある実行中の要求の工程への `finish`（`_finish_refusal` と `progress.json` の `manual_finished`）、やり直しの上限（再実行済みの回数で数え、上限で待ちを閉じる）・待つ間の直しの検出を足す。`show`・`wait` を `GUARDED` に足し、この設計で足すデータ（待ちの記録、出力のイベントの `merged`・`split_notes`）を返すときだけ所属を照合する（`repo_guard.guard_new_data`）。`next`・`work`・`wait`・`finish`・`check` が待ちの記録から結果を返すときも、再開の時刻の前か後かによらず、返す前に所属を照合する。書き手の権限の保存は、1 回の検査の中だけで使う。照会の停止理由は、対象の番号か書き手と、状態コード・誤りの種類だけから組み立て、応答の本文を載せない
- **満たす受け入れ条件:** 6、10
- **進め方:** 設計書のテスト設計の「やり直しの上限」「`finish`・`check` の待ち」「最初の停止を伝える」「待つ間の直し」「待ちの書き直しの競合」の行と、詳細設計の `wait`（時刻まで待って `next` を返す。時刻と眠りは差し替え、本物の時間を待たない）・`claimed_resume`（書き終えるまで排他を持つ）・`current_wait`（無効にした後の待ちを使わない）と開始前の行への `finish` の再開の行からテストを書いて落とす → 実装 → 整理

### Task 8: 開き直しと有効に戻すときに番号を戻す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/reopening.py`、`plugins/ndf/src/ndf/progress/gate/asking.py`、`plugins/ndf/src/ndf/progress/gate/answering.py`、`plugins/ndf/src/ndf/progress/run_approval.py`、`plugins/ndf/src/ndf/core/merge_approval.py`、`plugins/ndf/src/ndf/adapters/github_merge.py`、`plugins/ndf/src/ndf/adapters/github_queue.py`、`plugins/ndf/src/ndf/progress/requirements_stage.py`、`plugins/ndf/src/ndf/domains/docrebuild/gate.py`、`plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/gate/finishing.py`、`plugins/ndf/tests/progress/test_requirements_stage.py`
- **変更内容:** 開き直した後の完了で、まとめを分けた回（前回の完了の `merged` のまとめ用の番号が今回の `issues` に無い回）だけ、前回の要求仕様書のうち、分けたまとめ用の番号と今回の `issues` の番号のものに限って（前回が C→A と単独の B なら、前回の C と B）、`end_of_stage` が前回の要求仕様書のパス・前回の SHA-256・今回の出力での扱い（無い・SHA-256 が変わった・同じ）・所在（同じ完了の番号・パス・SHA-256 の移送の記録で「書いた」か「終えた」のときは「最後に移した `worktree`」と現在の所在は確かめていないこと、退避だけなら「未確認」、移送前でメインディレクトリの SHA-256 が同じなら「メインディレクトリのファイルを読み、記録と同じ SHA-256 を確認した」と照合した日時（完了の確定や前回の時点の所在は示さない））を `split_notes` として出力のイベントに載せる（自動の完了・待ちからの再開・`finish` で同じ）。`domains/docrebuild/gate.py` は承認資料を作るときに PR に結び付いたスプリントの `split_notes` を読み、前回の要求仕様書のリポジトリの中のパス・SHA-256・今回の出力での扱いと、引き継ぎを NDF が確かめていないことの節を足す（読んだかどうかは NDF が確かめられないので「読まなかった」とは書かない）（作業場所の絶対パスと worktree の識別は載せない）。要求の工程を開き直すときと `enable` で有効に戻すとき、起点の番号から設計承認ゲートで外した番号を引いた `issues` を同じ書き込みで追記する。`--carry` で起点と `merged` を引き継ぎのイベントに載せる。要求の工程を無効にしたときだけ、要求仕様書を引き継いだマーカー（`carried_requirements`）と `move_binding` も載せる（要求仕様書のパスと SHA-256 は作成の時点の文脈だけに置き、イベントには写さない）。引き継ぎのイベントは `created` の直後で `disabled` より前に書く（`_new_drafts`）。設計承認ゲートの資料を書くとき、提示した承認の対象（`<質問の ID>.target.json`）に文脈の `issues` と `requirements_docs` を足し、違えば資料を出し直す（`gate/asking.py` の `write_material`・`presented_stale`）。`keep` で開き直した工程の対象（番号・パス・SHA-256・`merged`）を、承認した提示の記録と比べ、変われば後の工程を開き直して承認を取り消す。比較と確定は `reopening.complete_requirements` に置き（排他 `store.approval_lock` を取った直後に回・`issues`・承認を読み直し、検査に使った値と同じときだけ承認の取り消しを送る）、自動の完了（`run._finish_stage`）・待ちからの再開（`run.advance`・`run.work`）・`finish`（`finishing._cmd_finish`）のすべてから呼ぶ。`wait` は完了を書かず、時刻に達したら `next` を返すだけなので、`wait` から始まった再開も `run.advance` でこの確定処理を通る。排他は `store.approval_lock_after_answer` で取り、取った直後に回・`issues`・`design_approval`（設計承認ゲートを持つ工程の行の履歴から、今も有効な最後の承認の回答を選ぶ共通の関数。要求の完了の前後では選ばない。`effective_completion` は使わない。検査の時点と `approved_target` も同じ関数で選ぶ）の番号を読み直して、検査に使った値と同じときだけ取り消しを送る。`revoker` を `reopening.py` へ移し、取り消しの失敗の区分と待ちの秒を `RevokeStopped` で返し、待ちの記録から取り消しを再開する。再開は照会を含む検査をやり直し、取り消しの対象を求め直して、取り消し済みの記録（PR の番号・承認の対象・`approvals` の組）と一致する取り消しだけを飛ばす（検査の結果は待ちの記録に残さない）。`core/merge_approval.write_revocations` は、捨てていた `hub.dequeue` の結果を PR ごとの結果（`RevokeOutcome`）にして返し、途中で例外が出たときは、それまでの結果を `RevocationsStopped` に載せて投げる。`revoker` は詳細設計の「承認の取り消しで止まったときの再開」の表で振り分け、行がそろい（書いた・既にあった・取り消す承認が無いと確かめた・確定済みの承認のコメントが削除か編集されて失効の行も無い）、`removed`・`not_queued`・`superseded`・`merged`・外す必要なしの PR を取り消し済みにする。`gone` は失効の行の書き込みだけを省き、キューから外すかは既存の `_revoke_one` のとおり決める。`RevokeOutcome` は別のアカウントの承認（`holders`）を PR ごとに持ち、残る PR は取り消し済みにしない。`failed` は原因で分け、`transient` は `retry_after` を待ちの記録へ引き継いで止め、`permission`・`other` は `precondition` で止め、`permission` は権限を管理する人に確認を頼む案内、`other` は失敗した操作と理由を示す案内に分ける（`Dequeued` に失敗した操作 `operation` と理由 `reason` を足し、`github_queue._failed`・`dequeue`・`github_merge.dequeue_decision` が入れる）。`entry_changed` は `transient` で止める。`merged` は PR とマージのコミットを警告に載せ、止まったときは待ちの記録の `merged_prs` に残して再開の完了の警告に載せる。同じ回の待ちの記録を書き直すときは、止まった処理の種類（`lookup`・`revoke`）によらず `merged_prs` と `revoked` を持ち越す。既存の呼び出し元も `revoker` の警告を結果に足す。開き直した設計は既存の作り直し（`redo_decide`）で進める。`reopening.work_stopped` は `store.launching` を読み、`run` への依存を外す。打ち直しは何も書かずに成功にする
- **満たす受け入れ条件:** 13
- **進め方:** 設計書のテスト設計の「開き直し」「有効に戻す」「`--carry` の開き直し」「`--carry` の移送」「`--later keep`」「閉じる対象（完了し直し）」の行と、前回が C→A と単独の B で今回 A・B に分けた回の `split_notes` に前回の B が入るテストを書いて落とす → 実装 → `python -c "import ndf.progress.gate.entry"` と `ndf progress --help` で循環 import が無いことを確かめる → 整理

### Task 9: 移送を要求の工程の回に結び付け、設計書を探す番号を文脈から取る

- **対象ファイル:** `plugins/ndf/contracts/workflow/progress.json`、`plugins/ndf/src/ndf/progress/requirements_stage.py`、`plugins/ndf/src/ndf/progress/plan/touches.py`、`plugins/ndf/tests/progress/test_requirements_stage.py`、`plugins/ndf/tests/progress/test_plan_touches.py`
- **変更内容:** 移送の記録に有効な完了の番号を載せ、同じ回の記録だけを読み、退避の前に排他の内側で読み直す。退避ファイルの名前に完了の番号を入れ、`_continue_move` は今回の番号の退避ファイルを使う。完了のイベントに `move_binding` を載せ、その完了が有効な間は番号の無い記録も旧い名前の退避ファイルも使わない。有効な完了が `move_binding` を持たない（更新より前の版の完了か、旧版の `--carry` の引き継ぎ）ときに限り、詳細設計の「採る進捗と退避先の選び方」の条件を満たす旧い名前の退避ファイルを今の番号の名前へ改名して使う。`effective_completion` は作成の時点の文脈（定義の改訂のスナップショット）を引数で受け、旧版の引き継ぎを見分ける。採る進捗と退避先は `move_state` の 1 か所で決め、`move_one` と `replayed_finish` の両方が使う（`_last_step` は採った記録が完了の番号を持つかも返す）。`replayed_finish` は、引き継いで無効のままの行へも直した SHA-256 を記録し（`progress.json` の `outputs_recorded` の `from` に `disabled` を足す）、移送は今の文脈の `requirements_docs` を読む。`replayed_finish` は、移送の記録があるだけでは移送済みとみなさない。`_design_from_merge` が設計書を探す番号を文脈の `issues` から取る。`touches.py` のテストは、設計の結果の表に無い既存の `plugins/ndf/tests/progress/test_plan_touches.py` に足す（設計書の「未確認のまま残ること」で実装に任せた保存先で、`touches.py` の既存のテストがここにあるため）
- **満たす受け入れ条件:** 7、8
- **進め方:** C の要求仕様書を移すテストと、C の番号で設計書を読むテストに加え、旧版の記録から続けるテスト（旧版の `--carry --disable` の記録で移す。新しい版と旧版のそれぞれで、引き継いだ後・移す前にファイルを直した `finish` が `disabled` の行に新しい SHA-256 を記録し、`move-requirements` が直した内容を移す。「書いた」の後に本文がメインディレクトリへ戻ったときの `finish` が SHA-256 を比べる。旧版の移送が元の名前を `.unlinking` へ外した直後で記録が無い状態から、記録済みの SHA-256 と同じ旧い名前の退避先で移し終える。旧版で移し終えた後の `finish` の打ち直しがファイルを読まずに成功する。採った最後の記録が完了の番号を持つときは旧い名前の退避先を使わない）を書いて落とす → 実装 → 整理

### Task 10: 手順書と確定仕様

- **対象ファイル:** `plugins/ndf/skills/requirements-design/SKILL.md`、`plugins/ndf/skills/progress-tracking/SKILL.md`、`plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md`、`plugins/ndf/skills/requirements-design/references/in-progress-work.md`、`docs/specifications/ndf-requirements-doc-as-source.md`
- **変更内容:** 要求の工程の中でまとめた場合は conductor の手当てが必要ないこと、1 行目にはスプリントの Issue だけを挙げることを書く。手順 7a には、開き直した要求の工程の中では完了を確かめるまで C の本文と状態を変えないことと、その例外（C を出力に残して一部の番号だけを外すときも、作業の担当も conductor も 1 行目を書き換えない。作業の担当は C と B の出力と、1 行目の変更案（`merge_edits`）を返す。要求の工程の終わりは検査も照会もせずに `precondition` で止まる。conductor は利用者が write 以上の権限を持つかを確かめてから（write 未満なら write 以上の人に頼む）編集を頼み、編集の後に `ndf progress finish <ID> 要求と受け入れ条件 --reason '<理由>' --from-work` を打つ（出力の JSON は書かない）。A・B に分けた回も、完了の後の 1 行目の変更は利用者に頼み（すべての番号を外すので、1 行目は「この Issue は #A と #B に分けました」にする）、C を閉じるのは利用者の会話での承認の後にする）を書く。progress-tracking の「まとめ用の Issue を閉じた後」の手順 3 も、`gh issue edit --body-file` で conductor が 1 行目を書き換える手順をやめ、変更案を利用者に示し、write 以上の人に編集を任せる手順に変える。GitHub が条件付きの更新を受けないので、AI が本文を書くと利用者の編集を上書きしうるためである（設計書の「C の本文を変える時点」）。完了が断られたら、conductor が報告の変える前の 1 行目を示して、利用者に元に戻すかを問うことと、出力に残した C を閉じるのはリリースの後の通常の手順であることも書く。開き直して A・B に分ける回について、設計書の「前回の C の要求仕様書は読まず、消さない」のとおり書く。手順 7a には、A・B の Issue の本文から書き、イベントの記録からはパスの一覧と SHA-256 だけを読み、前回の作業場所とメインディレクトリの C は読まず消さないこと、まとめるか分けるかを決めてから正式なパスに書き、下書きは作業の保存先に置くこと、A・B の正式なパスに未コミットの変更か、未追跡か無視設定の対象のファイルがあれば上書きせずに止まること（判定は `Git.changed_among` と同じ `git status --porcelain -z --ignored=matching --untracked-files=all -- <パス>`）を書く（前回の C の直しの引き継ぎは #5409）。人へ知らせる事項の記録（`split_notes`）と承認資料への掲載は Task 8 の変更で行い（`end_of_stage` は Task 6 で置く）、手順書には conductor が `ndf progress show` の `split_notes` を利用者への報告に写すことを書く。`in-progress-work.md` には、`ndf progress new --requirements` を背景で起動して完了の通知を受け、待つ間はほかの作業を進めることを書く（照会の一時的な失敗では `new` が同じプロセスで眠って打ち直すので、前面で打つとその間ほかのレーンに手を付けられない）。確定仕様には、所属の照合は閲覧の権限の境界ではなく、境界は DB の接続の権限であり、`NDF_PROGRESS_DB` で DB を共有するのは互いのスプリントを読んでよい人どうしに限ることを書く（設計書の「照合が守るものと守らないもの」）
- **満たす受け入れ条件:** 9、13
- **進め方:** テスト駆動にしない（文書の変更で、文言を照合するテストは書かない決まり）。書いた手順のコマンドを打って結果を確かめる

## レビューの単位

分け方の理由: 見込みの差分は合わせて 3,300 行ほどで、上限の 1,000 行を超えるので、詳細設計書の依存の向きで 6 つに分けた。どの単位も前の単位の上で単独でテストが通る。所属の照合は準備のリファクタリングと同じファイルを触り、ほかの単位の関数を使わないので、準備と束ねて最初に流す。まとめの解決は所属の照合を読まないので、準備と所属の照合と並べて最初に流す。手順書と確定仕様は、記述が開き直しの振る舞いに最も依存するので、開き直しの単位に束ねる。照会の待ちと移送は、どちらも `contracts/workflow/progress.json` の状態遷移を変える（照会の待ちは `manual_finished`、移送は `outputs_recorded`）。同じファイルを前後なしに変えると単位の検査が重なり（U4）として断るので、移送を照会の待ちの後に置く。目安の 400 行を超える単位が 4 つ（まとめの解決 800 行・出力の検査と番号の置き換え 710 行・照会の待ち 600 行・開き直しと手順書 750 行）あるが、どれも上限の 1,000 行に収まる。`render` の分け方の案のとおりにタスクごとに分けると、実行順は 5 段階から 8 段階に増え、先行する単位を待つ回数が増える。#5140 のレビューの単位も 6 件から 9 件に増え、単位ごとの PR と cross-review の回もそれだけ増える。束ねた 2 つのタスクは、片方が作る関数をもう片方が最初に使う組（照会とまとめの解決、退行テストと検査の差し替え）か、振る舞いとその手順書の組なので、1 回のレビューで合わせて読める。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 準備と所属の照合 | Task 1・3 | 無し | 320 | 1 | 無し | 2 |  |
| まとめの解決 | Task 4・5 | 5140:3・5140:4・5140:5・5140:11・5140:12 | 800 | 1 | 無し | 3 |  |
| 出力の検査と番号の置き換え | Task 2・6 | 5140:1・5140:2・5140:3・5140:4・5140:5・5140:8・5140:9・5140:10・5140:11・5140:12 | 710 | 2 | まとめの解決（出力の検査がまとめの解決（resolve）を呼ぶ）、準備と所属の照合（照会先を所属の照合の結果から作る） | 4 |  |
| 照会の待ち | Task 7 | 5140:6・5140:10 | 600 | 3 | 出力の検査と番号の置き換え（待ちの記録が工程の回（stage_epoch）を使い、end_of_stage・_finish_stage・_cmd_finish を同じ関数で変える）、準備と所属の照合（command.py の _cmd_new に足す行が、移設でできた余地を使う） | 5 |  |
| 移送と設計書を探す番号 | Task 9 | 5140:7・5140:8 | 300 | 4 | 出力の検査と番号の置き換え（移送が有効な完了（effective_completion）を使い、同じテストのファイルを触る）、照会の待ち（progress.json の状態遷移を両方が変える（照会の待ちは manual_finished、移送は outputs_recorded）） | 6 |  |
| 開き直しと手順書 | Task 8・10 | 5140:9・5140:13 | 750 | 5 | 照会の待ち（gate/finishing.py の _cmd_finish を同じ関数で変える）、移送と設計書を探す番号（開き直しの後の移送のテストが移送の回の結び付けを使い、同じテストのファイルを触る） | 7 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 準備と所属の照合、まとめの解決 | 準備と所属の照合: 要求仕様書のパスの一覧を必須の出力にする（#4974）、まとめの解決<br>まとめの解決: 要求仕様書のパスの一覧を必須の出力にする（#4974）、準備と所属の照合 | 無し |
| 2 | 出力の検査と番号の置き換え | 出力の検査と番号の置き換え: 要求仕様書のパスの一覧を必須の出力にする（#4974） | まとめの解決 → 出力の検査と番号の置き換え: 出力の検査がまとめの解決（resolve）を呼ぶ<br>準備と所属の照合 → 出力の検査と番号の置き換え: 照会先を所属の照合の結果から作る |
| 3 | 照会の待ち | 照会の待ち: 要求仕様書のパスの一覧を必須の出力にする（#4974） | 出力の検査と番号の置き換え → 照会の待ち: 待ちの記録が工程の回（stage_epoch）を使い、end_of_stage・_finish_stage・_cmd_finish を同じ関数で変える<br>準備と所属の照合 → 照会の待ち: command.py の _cmd_new に足す行が、移設でできた余地を使う |
| 4 | 移送と設計書を探す番号 | 移送と設計書を探す番号: 要求仕様書のパスの一覧を必須の出力にする（#4974） | 出力の検査と番号の置き換え → 移送と設計書を探す番号: 移送が有効な完了（effective_completion）を使い、同じテストのファイルを触る<br>照会の待ち → 移送と設計書を探す番号: progress.json の状態遷移を両方が変える（照会の待ちは manual_finished、移送は outputs_recorded） |
| 5 | 開き直しと手順書 | 開き直しと手順書: 要求仕様書のパスの一覧を必須の出力にする（#4974） | 照会の待ち → 開き直しと手順書: gate/finishing.py の _cmd_finish を同じ関数で変える<br>移送と設計書を探す番号 → 開き直しと手順書: 開き直しの後の移送のテストが移送の回の結び付けを使い、同じテストのファイルを触る |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | `command.repo_id`・`command._without_userinfo`・`recover.machine_repo` を `progress/repo_guard.py` へ移す（Task 1） | `command.py` は 985 行で、上限の 1000 行まで 15 行しか無い。照会の停止（Task 7）と有効に戻す扱い（Task 8）を足すと超える。移設で約 20 行の余地ができ、あわせて照合が `command.py` を読む循環を避けられる（詳細設計書の「分け方の理由」）。触るファイルの行数は `run.py` 1000・`command.py` 985・`plan/touches.py` 872・`requirements_stage.py` 720・`gate/finishing.py` 706・`recover.py` 677・`reopening.py` 173。同じファイルを触るタスクの割合は `requirements_stage.py` が 10 タスク中 3、`gate/finishing.py` が 3、`command.py` が 4。覆うテストは `test_requirements_stage.py` の 64 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `progress/requirements_stage.py` と `progress/gate/finishing.py` の `_cmd_finish`。あわせて、要求仕様書のパスの一覧を工程の終わりで変換する扱い（`requirements_stage.converted` と、#4974 が置く `contracts/internal.py` の `CONVERTED_AT_END`） | `requirements_stage.py` は 3 つの単位（出力の検査・照会の待ち・移送）が足し、720 行から上限の 1000 行に近づく。`_cmd_finish` は 3 つの単位（出力の検査・照会の待ち・開き直し）が分岐を足す。工程の終わりの変換は 2 つの課題が別々の場所で変える |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `run.py` は 1000 行ちょうどで、Task 6・7 が呼び出しを足すと上限を超える | 処理は `requirements_stage.py`・`requirements_wait.py` に置き、`run.py` には呼び出しだけを足す。足した行数は、詳細設計書のとおりほかの行を移して埋める |
| `test_requirements_stage.py` は 972 行で、Task 2・6・8・9 のテストを足すと 1000 行を超える | 行数の上限に当たったら、足すテストを主題ごとの新しいテストのファイルへ分け、そのタスクの変更内容に分けた理由を書く |
| 照会の待ちの状態の形は、`run.py` の行数の中で実装で決める（設計書の「未確認のまま残ること」） | Task 7 の中で決め、持つ値と `next`・`wait`・`finish`・`check` の扱いは設計書のとおりにする |

## 完了の定義

- [ ] 受け入れ条件（1〜13）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 範囲のテスト（`tests/progress/test_requirements_stage.py`・`test_requirements_group.py`・`test_requirements_wait.py`・`test_repo_guard.py`・`tests/adapters/test_github_authors.py`・`tests/core/test_issue_docs.py`・`tests/progress/test_plan_touches.py`）が通る
- [ ] 実装の確かめの段階（`quality-gates`）の証跡がそろっている
