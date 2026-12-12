# 承認の前の確認: 欠けで止まっても、読み手役の指摘で直した設計の文書をコミットして残し、やり直しを止めない実装計画（#5392）

受け入れ条件のハッシュ値: #5392=05f483bfb1f3

## 関連リンク

- 要求仕様: [issue-5392-requirements.md](requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/5392 ）。受け入れ条件は `5392:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-5392-design.md](design.md)・詳細設計書: [issue-5392-design-detail.md](design-detail.md)
- モード: `standard`（スプリントの課題が 5 件あり、承認の前の確認が作業場所と設計 PR へ書く振る舞いを変えるため）

## 修正対象

詳細設計書の「モジュールマップ」と、構成要素ごとの関数の仕様から転記する。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/docrebuild/held_fix.py`（新設） | 確認の記録（`CheckRecord`・`Hold`・`write_check_record`・`read_check_record`・`records_for`）、詳細のファイル（`Outside`・`write_outside`・`outside_ref`）、消す処理（`drop_files`）、公開前の検査（`public_check`・`new_identifiers`）、作業場所を動かさないコミットと bundle（`commit_blobs`・`write_bundle`・`replace_bundle`・`advance`）、取り込み（`fetch_bundle`・`own_fix`・`fix_index`・`merge_detached`） |
| `plugins/ndf/src/ndf/domains/docrebuild/gate.py` | `hold_fixes`・`_resume_fix`・`_send_row`・`_align_local` を新設する。`drive_gate`・`open_review_again`・`same_tree`・`_outside_fixable`・`push_fixed`・`_push_head` を変える（設計書の決定 1〜4） |
| `plugins/ndf/src/ndf/domains/records/reading.py` | `pending_review` が、リポジトリ・ブランチ・PR の番号・ゲートで再レビュー待ちの行を選ぶ |
| `plugins/ndf/contracts/schemas/internal/reading-docs.schema.json` | 再レビュー待ちの行に `state_dir` の欄を足し、`review_pending` の必須に `gate`・`pr`・`state_dir` を足す |
| `plugins/ndf/contracts/domains/ndf-files.json` | 確認の記録・詳細のファイル・bundle の名前の行を足す |
| `plugins/ndf/src/ndf/progress/stages.py` | `reading_flags` が、設計のレビューが読んだ head を `--reviewed` に渡す（決定 4） |
| `plugins/ndf/src/ndf/progress/folding.py` | `reading_args` が `reading_flags` に済んだステップの結果を渡す |
| `plugins/ndf/src/ndf/domains/worktree/merged.py` | `_held_bundles`・`_drop_delivered`・`_drop_stale_records`・`discard_held` を新設し、`after_merge` がマージ先に届いた bundle と、作業場所の無い詳細のファイル・bundle の無い確認の記録を消す |
| `plugins/ndf/src/ndf/domains/worktree/cli.py`・`plugins/ndf/skills/merged/SKILL.md` | `ndf worktree merged` に、利用者が捨ててよいと答えた届いていない直しを PR の番号と確認の id で消す引数 `--discard-held` を足し、conductor が問う手順を Skill に足す（決定 4） |
| `plugins/ndf/tests/domains/docrebuild/test_gate_incomplete_fixes.py`（新設）・`plugins/ndf/tests/progress/test_reading_hold_retry.py`（新設）・`plugins/ndf/tests/domains/worktree/test_worktree_merged.py` | 設計書のテスト設計の各行のテスト。設計書の表の「`plugins/ndf/tests/progress/` の工程の入口から `retry` を確かめるテスト」は `test_reading_hold_retry.py` に置く。`test_worktree_merged.py` は設計書の表に無いファイルで、足す理由は Task 7 にある |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

分け方と順番の理由: 種類は不具合なので、最初に、欠けで止まった後の作業場所に worker の直しが未コミットで残ることを再現するテストを置く。続くタスクは、詳細設計の 4 つの構成要素を、依存の向き（共有の部品 → 使う側）で並べる。確認の記録と詳細のファイル（Task 2）は、止まる時点もやり直しも後片付けも読むので先に置く。公開前の検査（Task 3）は、止まる時点のコミットの前に必ず通す部品なので、それを呼ぶ止まる時点の保存（Task 4）より前に置く。やり直しは、行の補完（Task 5）と宛先への送り直し（Task 6）に分ける。行の補完が終わらないと送る行が決まらないためである。消す時点（Task 7）は、行が解消される `--reviewed` の受け渡しと後片付けで、前のすべてが作るファイルを消すので最後に置く。

### Task 1: 欠けで止まった後に worker の直しが未コミットで残る不具合の再現テスト

- **対象ファイル:** `plugins/ndf/tests/domains/docrebuild/test_gate_incomplete_fixes.py`
- **変更内容:** worker が直してよいファイルを直し、記録に欠けを残して終えた場合を作る。このとき、`--gate design` の確認が `incomplete` で止まった後の作業場所に、コミットの候補の未コミットの変更が無いことを縛るテストを書く（設計書のテスト設計の 1）
- **満たす受け入れ条件:** 5392:1
- **進め方:** 失敗するテストを書き、直す前のコードで落ちることを確かめてコミットする

### Task 2: 確認の記録と詳細のファイルを、作業場所の外に置く

- **対象ファイル:** `plugins/ndf/src/ndf/domains/docrebuild/held_fix.py`・`plugins/ndf/contracts/domains/ndf-files.json`・`plugins/ndf/src/ndf/domains/docrebuild/gate.py`・`plugins/ndf/tests/domains/docrebuild/test_gate_incomplete_fixes.py`
- **変更内容:** 詳細設計の「確認の記録と詳細のファイル」のとおりにする。範囲の外の変更のパスは詳細のファイルにだけ書き、共有される結果の `gaps` には種類・件数・確認の id・相対名だけを載せる（決定 2）。`same_tree` は停止の理由に詳細の参照を載せる
- **満たす受け入れ条件:** 5392:4・5392:5
- **進め方:** 失敗するテスト（設計書のテスト設計の決定 2、決定 2（外だけ）、4）→ 通す最小の実装 → 整理。受け入れ条件 5 は既存の #4599 のテストを変えずに通すことで確かめる

### Task 3: 公開前の検査で、伏せる値と新しい識別子のある直しを保留にする部品を置く

- **対象ファイル:** `plugins/ndf/src/ndf/domains/docrebuild/held_fix.py`・`plugins/ndf/tests/domains/docrebuild/test_gate_incomplete_fixes.py`
- **変更内容:** 詳細設計の「欠けで止まる前の直しの保存」の `public_check`・`new_identifiers` を置く。候補の今の中身を blob にして 2 つの検査に通し、保留の種類（`masked`・`new_identifier`）と文書の相対パスを返す。止まる時点の手順への組み込みは Task 4 で行う
- **満たす受け入れ条件:** 無し（設計書の決定 1 の手順 2 を縛る）
- **進め方:** 失敗するテスト（詳細設計の単体テストの観点。PR の head の文書にも要求仕様書にも無いホスト名を足したら保留、PR の head にすでにある URL を使うだけなら保留にしない）→ 通す最小の実装 → 整理

### Task 4: 欠けで止まる前に、直しをコミットして設計 PR へ送る

- **対象ファイル:** `plugins/ndf/src/ndf/domains/docrebuild/held_fix.py`・`plugins/ndf/src/ndf/domains/docrebuild/gate.py`・`plugins/ndf/contracts/schemas/internal/reading-docs.schema.json`・`plugins/ndf/tests/domains/docrebuild/test_gate_incomplete_fixes.py`
- **変更内容:** 詳細設計の「欠けで止まる前の直しの保存」のとおり、`hold_fixes` が決定 1 の手順 1〜6 を順に行う。一時のインデックスでコミットを作り（`commit_blobs`）、bundle を書いてから HEAD を進める（`write_bundle`・`advance`）。続けて `gate`・`pr`・`state_dir` つきの再レビュー待ちの行を書き、`_push_head` でそのコミットを送る。CI を待たずに `incomplete` で止まる。`--gate release` は今のまま。`_push_head` は #4912 の `_push_refs` が返すブランチすべてへ送る
- **満たす受け入れ条件:** 5392:1・5392:2・5392:6
- **進め方:** 失敗するテスト（設計書のテスト設計の 2、3（変更が無い）、3（承認資料だけ）、決定 1（公開前の検査）、決定 1（中断）、リリース、6）→ 通す最小の実装（Task 1 のテストも通る）→ 整理

### Task 5: やり直しで、再レビュー待ちの行を選び、足りない行を補う

- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/reading.py`・`plugins/ndf/src/ndf/domains/docrebuild/held_fix.py`・`plugins/ndf/src/ndf/domains/docrebuild/gate.py`・`plugins/ndf/tests/domains/docrebuild/test_gate_incomplete_fixes.py`・`plugins/ndf/tests/progress/test_reading_hold_retry.py`
- **変更内容:** 詳細設計の「やり直しでの取り込み」のうち、決定 3 の手順 1〜3a を置く。`pending_review` が PR の番号とゲートで行を選ぶ。`_resume_fix` が、コミットの前・インデックスの前に止まった回を続ける。行が無ければ bundle から取り込み（`fetch_bundle`）、4 点を確かめて（`own_fix`）行を書き足す。行があっても行のコミットが手元に無ければ、bundle から取り込んでから使う。作業場所に範囲の外の変更か積まれたコミットがあれば、作業場所を動かす前に `precondition` で止まる
- **満たす受け入れ条件:** 5392:3
- **進め方:** 失敗するテスト（設計書のテスト設計の 3、決定 3（作業場所の確かめが先）、決定 3（対象の PR）、決定 3（積まれたコミット）、決定 3（作り直し）、決定 3（自分のコミットかの確かめ））→ 通す最小の実装 → 整理

### Task 6: やり直しで、宛先へ行のコミットを送り、手元をそろえる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/docrebuild/held_fix.py`・`plugins/ndf/src/ndf/domains/docrebuild/gate.py`・`plugins/ndf/tests/domains/docrebuild/test_gate_incomplete_fixes.py`
- **変更内容:** 詳細設計の「やり直しでの取り込み」のうち、決定 3 の手順 3b・4・5 を置く。`_send_row` は、宛先ごとのリモートの先頭を 1 回だけ取得し、その SHA を判定・マージの起点・push の期待値（`--force-with-lease`）に共用する。先頭を取り直さない。取得した PR の先頭に行の元の PR の head（記録の `head`）が含まれなければ、何も送らずに行を取り下げて（`withdrawn`）止まる。含まれれば、宛先の表のとおりに送る。スプリントブランチだけへ送る直前の照会で PR の先頭が変わっていたときと、期待値で push が拒まれたときは、行と bundle を残して止まり、`retry` で取り直す（取り下げない）。分岐したときは一時の作業場所でマージし（`merge_detached`）、bundle を先に置き換えてから（`replace_bundle`）マージのコミットの行を書き足す。`_align_local` が手元の HEAD を PR の head まで `--no-overwrite-ignore` を付けて fast-forward する
- **満たす受け入れ条件:** 5392:3
- **進め方:** 失敗するテスト（設計書のテスト設計の決定 3（宛先）、決定 3（手元をそろえる））→ 通す最小の実装 → 整理

### Task 7: 再レビューの解消を `--reviewed` で受け、役目を終えた記録と bundle を消す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/stages.py`・`plugins/ndf/src/ndf/progress/folding.py`・`plugins/ndf/src/ndf/domains/docrebuild/held_fix.py`・`plugins/ndf/src/ndf/domains/docrebuild/gate.py`・`plugins/ndf/src/ndf/domains/worktree/merged.py`・`plugins/ndf/src/ndf/domains/worktree/cli.py`・`plugins/ndf/skills/merged/SKILL.md`・`plugins/ndf/tests/domains/docrebuild/test_gate_incomplete_fixes.py`・`plugins/ndf/tests/progress/test_reading_hold_retry.py`・`plugins/ndf/tests/domains/worktree/test_worktree_merged.py`
- **変更内容:** 詳細設計の「再レビューの解消と消す時点」のとおりにする。確認の記録と詳細のファイルを消す `drop_files` を `held_fix.py` に足し、`open_review_again`・`same_tree`・`_resume_fix` の消す時点から呼ぶ。自動で消すのは、専用のディレクトリの管理ファイルで NDF が作ったと確かめられるものだけである。保存先を工程が渡したか、利用者が `--state-dir` で直接指定したかでは分けない。次の `design-reading` の起動が、設計のレビューが読んだ head を `--reviewed` に持ち、行を `review_resolved` にする。確認の記録は、bundle も詳細のファイルも無いときだけ消し、どちらかがあれば残す（push の後の bundle は PR のマージまで残るので、ふつうは後片付けまで残る）。スプリントの後片付けが、bundle を消す。後片付けが自動で消すのは、記録の PR がマージ済みで、後片付けの時点で取得したマージ先のブランチが bundle のコミットを含むときだけである。PR の head のブランチに届いただけでは自動で消さない（PR のブランチは書き換えや削除ができ、未マージの直しを復元する唯一のコピーを失うため）。届いていない bundle は自動では消さず、結果の `items`（`kind` が `held_fix`・`result` が `kept`）に PR の番号と確認の id を載せる。結果を受けた conductor が利用者にその直しを捨ててよいかを問い、捨ててよいと答えたときだけ、`ndf worktree merged --discard-held <PR 番号>:<確認の id>` でその bundle と確認の記録を消す。入口の `discard_held` と CLI の引数を足し、conductor の手順を `merged` の Skill に足す（詳細設計の「届いていない直しを捨てる手順」）。作業場所を消した後に、作業場所の無い詳細のファイルと bundle の無い確認の記録を消す（決定 4）。後片付けのテストは、`after_merge` の既存のテストのファイル `test_worktree_merged.py` に足す（承認資料のコピーの片付けのテストが同じファイルにあるため）
- **満たす受け入れ条件:** 5392:3
- **進め方:** 失敗するテスト（設計書のテスト設計の 3 の次の起動が `--reviewed <コミット>` を持ち、欠けていた確かめの記録が埋まること、決定 4 の各時点。届いていない bundle は後片付けで `kept` に載り、`--discard-held` で指定した PR の番号と確認の id の bundle と記録だけが消え、打たなければ残ること）→ 通す最小の実装 → 整理

## レビューの単位

分け方の理由: 見込みの差分は合わせて約 1,800 行で 1,000 行を超えるので、タスクの依存の向きで 6 つの単位に分ける。どの単位も新設の `held_fix.py` か `gate.py` の同じ関数（`open_review_again` など）を触り、前の単位が置いた部品を使うので、直列に流す。Task 1 の再現テストは、それを通す止まる時点の保存（Task 4）と同じ単位にする（単位は単独でテストが通る必要がある）。この単位は見込み 480 行で目安の 400 行を超えるが、`render` が示す分け方の案（再現テストだけを先の単位にする）は、落ちるテストだけの単位になるので採らない。Task 4 の手順 1〜6 は 1 つの関数 `hold_fixes` の順序で、途中で切ると中断に強い順序（作業場所の外へ残してから作業場所を進める）が単位の間で崩れるため、これ以上は分けない。公開前の検査（Task 3）は部品だけの単位にして、止まる時点の保存の単位より先に流す。止まる時点の保存は最初から検査を呼ぶ形で入り、検査の無いコミットと push の経路を途中の単位でも作らない。#4912 の単位「反映と承認の前の確認が設計 PR のブランチを読む」は `_push_head` に送る git ref の決め方を足すので、止まる時点の保存の単位はその後に流す。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 確認の記録と詳細のファイル | Task 2 | 5392:4・5392:5 | 280 | 1 | 無し | 4 |  |
| 公開前の検査の部品 | Task 3 | 無し | 200 | 2 | 確認の記録と詳細のファイル（保留の種類を確認の記録の型（Hold）で返し、同じ新設の held_fix.py と test_gate_incomplete_fixes.py に足す） | 8 |  |
| 欠けの前に直しを残す | Task 1・4 | 5392:1・5392:2・5392:6 | 480 | 3 | 公開前の検査の部品（止まる時点の保存が、コミットの前に公開前の検査を呼ぶ）、反映と承認の前の確認が設計 PR のブランチを読む（#4912。_push_head が送るコミットを変える。送る git ref は #4912 が新設する _push_refs が決め、同じ _push_head を #4912 も変える） | 11 |  |
| やり直しで直しを補う | Task 5 | 5392:3 | 300 | 4 | 欠けの前に直しを残す（止まる時点が書いた確認の記録・bundle・再レビュー待ちの行（gate・pr・state_dir つき）を読む） | 12 |  |
| やり直しで宛先へ送る | Task 6 | 5392:3 | 280 | 5 | やり直しで直しを補う（補った行を宛先へ送る。同じ open_review_again の手順の続きを足す） | 13 |  |
| 再レビューの解消と消す時点 | Task 7 | 5392:3 | 280 | 6 | やり直しで宛先へ送る（送った行を --reviewed で解消し、前の単位が作る確認の記録と bundle を消す。同じ open_review_again を変える） | 14 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 確認の記録と詳細のファイル | 確認の記録と詳細のファイル: 指摘を担当へ渡す（#4431）、処理の記録の形と秘匿（#4431）、cross-review の処理の記録（#4431）、承認ゲートの前で止める（#4431）、設計 PR を別のブランチから出す（#4912）、反映と承認の前の確認が設計 PR のブランチを読む（#4912）、再レビューが返せなかった理由（#4987）、直した head を再レビューする（#4987） | 無し |
| 2 | 公開前の検査の部品 | 公開前の検査の部品: 指摘を担当へ渡す（#4431）、処理の記録の形と秘匿（#4431）、cross-review の処理の記録（#4431）、承認ゲートの前で止める（#4431）、設計 PR を別のブランチから出す（#4912）、反映と承認の前の確認が設計 PR のブランチを読む（#4912）、再レビューが返せなかった理由（#4987）、直した head を再レビューする（#4987） | 確認の記録と詳細のファイル → 公開前の検査の部品: 保留の種類を確認の記録の型（Hold）で返し、同じ新設の held_fix.py と test_gate_incomplete_fixes.py に足す |
| 3 | 欠けの前に直しを残す | 欠けの前に直しを残す: 指摘を担当へ渡す（#4431）、処理の記録の形と秘匿（#4431）、cross-review の処理の記録（#4431）、承認ゲートの前で止める（#4431）、再レビューが返せなかった理由（#4987）、直した head を再レビューする（#4987） | 公開前の検査の部品 → 欠けの前に直しを残す: 止まる時点の保存が、コミットの前に公開前の検査を呼ぶ<br>反映と承認の前の確認が設計 PR のブランチを読む（#4912） → 欠けの前に直しを残す: _push_head が送るコミットを変える。送る git ref は #4912 が新設する _push_refs が決め、同じ _push_head を #4912 も変える |
| 4 | やり直しで直しを補う | やり直しで直しを補う: 指摘を担当へ渡す（#4431）、処理の記録の形と秘匿（#4431）、cross-review の処理の記録（#4431）、承認ゲートの前で止める（#4431）、再レビューが返せなかった理由（#4987）、直した head を再レビューする（#4987） | 欠けの前に直しを残す → やり直しで直しを補う: 止まる時点が書いた確認の記録・bundle・再レビュー待ちの行（gate・pr・state_dir つき）を読む |
| 5 | やり直しで宛先へ送る | やり直しで宛先へ送る: 指摘を担当へ渡す（#4431）、処理の記録の形と秘匿（#4431）、cross-review の処理の記録（#4431）、承認ゲートの前で止める（#4431）、再レビューが返せなかった理由（#4987）、直した head を再レビューする（#4987） | やり直しで直しを補う → やり直しで宛先へ送る: 補った行を宛先へ送る。同じ open_review_again の手順の続きを足す |
| 6 | 再レビューの解消と消す時点 | 再レビューの解消と消す時点: 指摘を担当へ渡す（#4431）、処理の記録の形と秘匿（#4431）、cross-review の処理の記録（#4431）、承認ゲートの前で止める（#4431）、再レビューが返せなかった理由（#4987）、直した head を再レビューする（#4987） | やり直しで宛先へ送る → 再レビューの解消と消す時点: 送った行を --reviewed で解消し、前の単位が作る確認の記録と bundle を消す。同じ open_review_again を変える |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 一番多く触る `docrebuild/gate.py`（868 行）は、詳細設計が git の操作を新設の `held_fix.py` に分け、`gate.py` には手順の順序だけを置くと決めている（詳細設計の「モジュールマップ」の分け方の理由）。7 タスクのうち `gate.py` を触るのは 5 つ（71%）だが、どれも新設の関数か、変える関数が 1〜3 個。覆うテストは `test_docrebuild_gate.py`（31 件）・`test_docrebuild_run.py`（36 件）・`test_docrebuild_gate_notes.py`（5 件）・`test_reading.py` と `test_reading_docs.py` にある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `docrebuild/gate.py` の送る git ref と送るコミットの決め方（この課題の `_push_head`・`_send_row` と #4912 の `_push_refs`）、`progress/folding.py` の承認の前の確認の引数（この課題の `reading_args` と #4912 の `reading_run`） | どちらも 2 つの課題の単位が同じ関数かその隣へ足す。宛先と引数の決め方が 2 か所に分かれていないかを、単位をまたいで見る候補にする |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `docrebuild/gate.py` は今 868 行で、5 つのタスクが関数を足すと NDF のモジュールの 1,000 行の目安を超えうる（`domains/release/land_*.py` の冒頭の注記が同じ目安で分けた前例） | 各タスクのリファクタリングのステップで行数を確かめ、目安を超えるときは、そのタスクが足した手順の関数を `held_fix.py` の隣の同じパッケージの別モジュールへ移す。移したファイルはそのタスクの「変更内容」に理由を添えて足す |
| 確認の実行中に利用者が直してよいファイルを編集すると、worker の直しと見分けられず一緒に push する（設計書の「影響と危険」「未確認のまま残ること」） | 今の成功の経路にも同じ穴があり、この計画の範囲の外とする（設計書のとおり） |

## 完了の定義

- [ ] 受け入れ条件 5392:1〜6 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 単位ごとに `cross-review` が収束し、スプリントの完了判定がすべての受け入れ条件と突き合わせて通る（詳しくは `quality-gates`）
