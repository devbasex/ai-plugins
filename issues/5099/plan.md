# #5099: 検査の構成が無い merge queue のリポジトリでも、承認済みの PR を手動マージなしで出す（実装計画）

受け入れ条件のハッシュ値: #5099=58323f7a4790

## 関連リンク
- 要求仕様: [issue-5099-requirements.md](./issue-5099-requirements.md)（元の課題は https://github.com/devbasex/ai-plugins/issues/5099 ）。受け入れ条件は番号で指す
- 設計書: [issue-5099-design.md](./issue-5099-design.md)、詳細設計書: [issue-5099-design-detail.md](./issue-5099-design-detail.md)
- モード: `standard`（公開インタフェースが変わる機能追加。設計書と詳細設計書があるため、実装計画も省かない）

## 修正対象

詳細設計書の「地図」から引き写した。パスは `plugins/ndf/` からの相対で、関数の仕様は詳細設計書の該当する節にある。

| ファイル | 変える中身 |
| --- | --- |
| `src/ndf/core/merge_method.py` | 構成の欠けを止める理由にせず、経路（キューの検査か NDF だけか）を選ぶ（新設 `queue_route`、削除 `queue_refusal`） |
| `src/ndf/ci_plan.py` | 経路を `Plan` に持たせる。失効した投入済み PR を外せたかで、止め方を分ける |
| `src/ndf/adapters/github_queue.py` | キューの項目・先行 PR の変更ファイル・マージ前のコミットを読む |
| `src/ndf/core/merge_approval.py` | 追加の記録に種類（`kind`）を持たせ、外した記録を足す |
| `src/ndf/ci_queue.py` | NDF だけで照らす経路の待ち・投入・入れた後の確認・自己外し・マージ後の照合 |
| `src/ndf/core/ruleset_permission.py`（新設） | ルールセット変更の許可の記録の書式と信用の判定 |
| `src/ndf/adapters/github_rules.py` | ルールセットの読み書きと、コメントの編集情報・書き手の権限の読み取り |
| `src/ndf/ci_setup.py`（新設） | `ndf ci queue-setup` の読み取り・提示・回答・適用 |
| `src/ndf/ci_cli.py`、`contracts/schemas/io/ci.args.schema.json` | サブコマンド `queue-setup` の登録と引数 |
| `contracts/limits/release.dispatch-retry.json`、`contracts/schemas/limits.schema.json` | 自己外しの上限などの値 |
| `skills/release/references/release-workflow.md`、`docs/glossary/` | 手順書の書き換えと用語の追加（リポジトリの根からの相対） |

## タスク分解

機能単位で分ける。各タスクは、それだけで検証できる大きさにした。

### Task 1: 今の振る舞いを縛る退行テストを固定する
- **対象ファイル:** `plugins/ndf/tests/adapters/test_ci_cli_target.py`、`plugins/ndf/tests/adapters/test_ci_cli_queue_check.py`
- **変更内容:** 経路を変える前に、変えない振る舞いを既存のテストで縛る。次の 2 つの振る舞いが、今は通ることを確かめる。1 つ目は、`direct` と規則のある `strict` で `--approved-config` を受けた `ndf ci merge` が `refused` のままになることである（既存の `test_4795_a_bound_command_refuses_a_method_that_cannot_hold_the_approved_base`）。2 つ目は、照らせる構成がそろうときに、キューの検査が先に並んだ PR の設定の変更を失敗にすることである（既存の `test_4795_the_queue_check_fails_when_an_earlier_entry_changed_the_config`）。足りないときは、構成がそろうときに前に並ぶ項目の確認をしないことを縛るテストを足す。`--approved-config` だけを指定した呼び出しは、構成がそろっていると既存の `_queue_plan` が `queue=True` を返し、`_queue_merge` の `bound` のアサーションに達し得る。この呼び出しで `refused` を返すテストは、新しい拒否動作を要求するので、Task 5 の失敗するテストとして足す（Task 1 には入れない）
- **満たす受け入れ条件:** 5099:7、5099:8
- **進め方:** 新しい実装を入れる前に、既存のテストと足したテストを `plugins/ndf` で実行し、通ることを確かめる（現状固定の既存の退行テストは Task 1 で先に通す。`--approved-config` 単独の `refused` のテストは Task 1 に含めない）

### Task 2: ルールセット変更の許可の記録を作る
- **対象ファイル:** `plugins/ndf/src/ndf/core/ruleset_permission.py`（新設）、`plugins/ndf/tests/core/test_ruleset_permission.py`（新設）
- **変更内容:** 詳細設計書の「ルールセット変更の許可の記録」の関数（提示・許可・意図・結果の記録の書式、変更の識別子、提示のハッシュ、信用の判定）を、標準ライブラリだけを使う純粋な関数として作る
- **満たす受け入れ条件:** 5099:4
- **進め方:** 許可の記録が無い・識別子が違う・提示のハッシュが違う・書いた人が管理者でない・編集された、のどれでも信用しない失敗するテスト → 通す最小実装 → 整理

### Task 3: 追加の記録に種類を持たせ、外した記録と上限の値を足す
- **対象ファイル:** `plugins/ndf/src/ndf/core/merge_approval.py`、`plugins/ndf/contracts/limits/release.dispatch-retry.json`、`plugins/ndf/contracts/schemas/limits.schema.json`、`plugins/ndf/tests/adapters/test_github_merge.py`
- **変更内容:** 詳細設計書の「NDF だけで照らす経路」のうち、記録の関数と自己外しの上限の値を足す。記録の関数は、`render_enqueue` の `kind`、`render_removal`、`removal_total`、`enqueue_kind`、`counted_enqueues`、`_record_of` である。`kind` を持たない既存の記録は、今のとおり上限に数える
- **満たす受け入れ条件:** 5099:1、5099:2
- **進め方:** 自己外しの後の打ち直しが上限に当たらないこと、`kind` の無い記録を数えること、外した記録が無いときに `after-earlier-entry` にならないことの失敗するテスト → 通す最小実装 → 整理

### Task 4: 前に並ぶ項目と変更ファイルを読む
- **対象ファイル:** `plugins/ndf/src/ndf/adapters/github_queue.py`、`plugins/ndf/tests/adapters/test_merge_queue.py`
- **変更内容:** 詳細設計書の「前に並ぶ項目の読み取り」のうち、`queue_items`・`pull_files`・`may_change` と型（`QueueItem`・`QueueRead`・`PullFiles`）を足す。マージ後の照合の読み取りはタスク 7 で足す
- **満たす受け入れ条件:** 5099:1、5099:6
- **進め方:** 改名（`previous_filename`）、変更ファイルが 3,000 件に達する場合、複数ページの読み取りの間に HEAD が変わる場合、キューの一覧が不完全な場合の失敗するテスト → 通す最小実装 → 整理

### Task 5: 構成の欠けを NDF だけで照らす経路にし、入れる前に待つ
- **対象ファイル:** `plugins/ndf/src/ndf/ci_plan.py`、`plugins/ndf/src/ndf/ci_queue.py`、`plugins/ndf/tests/adapters/test_ci_cli_target.py`、`plugins/ndf/tests/adapters/test_ci_cli_queue_check.py`、`plugins/ndf/tests/adapters/test_ci_cli_queue_self.py`（新設）
- **変更内容:** 詳細設計書の「経路の選択」と「NDF だけで照らす経路」のうち、次の 4 つの部品を足す。ただし、通常の `ndf ci merge` が新しい経路（`SELF`）に入る変更（`merge_method.queue_route` の追加と `queue_refusal` の削除、`_queue_plan` の `SELF` の選択、`ci_cli._send_merge` と `_queue_merge` が `Plan.route` を `Waiting.route`（既定値は `CHECKED`）へ渡す変更）は、投入後の確認と除外（Task 6）とマージ後の照合（Task 7）がそろう Task 7 に移す。この単位では `Waiting.route` を足し、`merge_self` を直接呼ぶテストで確かめる。部品は、経路を持つ `Plan`（`route` の既定値 `CHECKED`）。入れる前の確認と待ち（`earlier_entries`・`_wait_clear`・`_pending_again`）。投入（`_enqueue_self`）。キューを出るまでの承認の読み直し（`await_queue`）。`merge_self` を直接呼ぶテストで、3 つの条件を 1 つずつ欠いた場合と、すべて欠いた場合に `outputs.queue_check` が `self` になる。構成がそろうときは確認を足さない。`--approved-config` 単独の指定で `refused` を返すテストを、失敗するテストとして足す。既存のテストのうち、構成の欠けを `refused` と期待するものがある（`test_4795_a_queue_that_cannot_check_the_approval_is_refused_before_enqueueing`）。その期待値を、新しい経路に合わせて直す
- **満たす受け入れ条件:** 5099:1、5099:2、5099:6（`merge_self` を直接呼ぶテスト）。5099:7、5099:8 は経路を有効にする Task 7 で満たす
- **進め方:** 条件を欠いた 4 通りの失敗するテスト、前に並ぶ項目が設定を変えるとき入れずに待つテスト、承認の後に設定が変わったとき `approval_stale` で止まるテスト → 通す最小実装 → 整理。偽の GitHub と偽の時計を使い、実際の待ちを入れない

### Task 6: 入れた後の確認と自己外し、失効した投入済み PR の外し方を直す
- **対象ファイル:** `plugins/ndf/src/ndf/ci_plan.py`、`plugins/ndf/src/ndf/ci_cli.py`、`plugins/ndf/src/ndf/ci_queue.py`、`plugins/ndf/tests/adapters/test_ci_cli_target.py`、`plugins/ndf/tests/adapters/test_ci_cli_queue_self.py`
- **変更内容:** 詳細設計書の「NDF だけで照らす経路」のうち、次の部品を足す。入れた後の確認（`_after_check`）。外した記録を書いてから自分の項目を外し、外した項目の追加時刻を照合する処理（`_self_dequeue`）。自己外しを再投入の上限に数えない変更（`requeue_check`）。失効した投入済み PR の外し方を 1 か所にまとめる変更（`expire_entry` を新設し、`bound_check`・`ci_cli._before_reading`・`await_queue` の失効の分岐が呼ぶ。`_dequeue_queued` は削除）。別のコマンドが外した後の自動再投入（`_left`）を、期限を引き継いだ `merge_self` の確認へ通す変更。外す結果を `approval_stale` と期待する既存のテストがあれば期待値を直す。経路によらず失効の経路に当たるので、外す要求の失敗を `approval_stale` と期待する既存のテストがあれば期待値を直す
- **満たす受け入れ条件:** 5099:1、5099:2、5099:6
- **進め方:** 入れる前は空で入れた直後に先行 PR が現れる場合、自己外しの通算が 3 回に当たる場合、外す要求が失敗する場合、応答の追加時刻が合わない場合の失敗するテスト → 通す最小実装 → 整理

### Task 7: マージ後に設定と承認を照合する
- **対象ファイル:** `plugins/ndf/src/ndf/ci_queue.py`、`plugins/ndf/src/ndf/adapters/github_queue.py`、`plugins/ndf/src/ndf/core/merge_method.py`、`plugins/ndf/src/ndf/ci_plan.py`、`plugins/ndf/src/ndf/ci_cli.py`、`plugins/ndf/tests/adapters/test_github_merge.py`、`plugins/ndf/tests/adapters/test_merge_queue.py`、`plugins/ndf/tests/adapters/test_ci_cli_queue_self.py`、`plugins/ndf/tests/adapters/test_ci_cli_target.py`
- **変更内容:** 確認の部品がそろったこの単位で、通常の `ndf ci merge` が新しい経路に入る変更を行う。`merge_method.queue_route` を足し `queue_refusal` を削除する。`_queue_plan` が `SELF` を選ぶ。`ci_cli._send_merge` と `_queue_merge` が `Plan.route` を `Waiting.route` へ渡す。`ci_cli._numbered_target` がマージ済みの PR に `ok` を返す前に、追加の記録の経路が `self` なら照合へ進む。あわせて、詳細設計書の「マージ後の照合」のとおり、次の 5 つを足す。マージ前のコミットの特定（`pre_merge_commit`）。そのコミットの設定の読み取り（`config_oid_at`）。設定の照合（`config_drift`）。承認の取り消しの照合（`revoked_before`）。結果への載せ方（`_merged_result`）。中断の後に既にマージ済みだった入口でも同じ結果にする。構成がそろう経路では照合しない
- **満たす受け入れ条件:** 5099:6、5099:7、5099:8（経路の選択を有効にする）
- **進め方:** `ndf ci merge --pr` を、マージ後に設定変更・チェック導入・承認取り消しのあとで打ち直すテスト。対象 PR 自身が設定を変える場合、後から設定が承認時の値に戻る場合、rebase で複数コミットの場合、方式を特定できない場合の失敗するテスト → 通す最小実装 → 整理

### Task 8: ndf ci queue-setup の読み取り・提示・許可の回答を作る
- **対象ファイル:** `plugins/ndf/src/ndf/ci_setup.py`（新設）、`plugins/ndf/src/ndf/adapters/github_rules.py`、`plugins/ndf/src/ndf/ci_cli.py`、`plugins/ndf/contracts/schemas/io/ci.args.schema.json`、`plugins/ndf/tests/adapters/test_ci_cli_queue_setup.py`（新設）、`plugins/ndf/tests/adapters/test_github_rules.py`
- **変更内容:** 詳細設計書の「`ndf ci queue-setup`」のうち、次の 2 つを作る。読み取り（`survey`）と、2 つの変更（`change_a`・`change_b`・`b_unmet`）の提示である。あわせて、3 つの経路（設計承認・リリース承認・会話）での許可の回答を作る。ルールセットは読むだけで、書き込みはタスク 9 で足す。差分が空のとき、対象を引き継ぐ引数、ルールセットの読み取りに必要な権限の扱いも、この単位で作る
- **満たす受け入れ条件:** 5099:3、5099:4
- **進め方:** 変更 A と B が別の識別子・別の許可になるテスト、B の適用条件 6 つを 1 つずつ欠くテスト、差分が空のテスト、対象を提示から引き継ぐテスト → 通す最小実装 → 整理。`ci_cli.py` は引数の登録だけを足し、処理は `ci_setup.py` に置く（`ci_cli.py` は 995 行のため）

### Task 9: ndf ci queue-setup の適用（許可の確認・書き込み・打ち直し）を作る
- **対象ファイル:** `plugins/ndf/src/ndf/ci_setup.py`、`plugins/ndf/src/ndf/adapters/github_rules.py`、`plugins/ndf/tests/adapters/test_ci_cli_queue_setup.py`、`plugins/ndf/tests/adapters/test_github_rules.py`
- **変更内容:** 詳細設計書の「`ndf ci queue-setup`」のうち適用（`apply`）を作る。許可の記録を信用できるときだけルールセットを書き込む。書き込みの前に変更前の JSON を保存し、書き込みの後に読み直して競合を検出する。書き込みの後に失敗したときの打ち直しは、書き込みを送らず結果の記録だけを書く。権限の無いトークン（403）のときは、ルールセットを変えず、要る権限を示す
- **満たす受け入れ条件:** 5099:3、5099:4、5099:5
- **進め方:** 許可の無い・識別子の違う・編集された記録で書き込みが送られないテスト、書き込みの競合、書き込みの後の失敗と打ち直し、権限の無いトークンの失敗するテスト → 通す最小実装 → 整理

### Task 10: 手順書と用語集を新しい順番に直す
- **対象ファイル:** `plugins/ndf/skills/release/references/release-workflow.md`、`docs/glossary/glossary.json`、`docs/glossary.md`、`docs/glossary/ndf-release.md`
- **変更内容:** 手順書の「merge queue の検査を置く」を、設計書の順番（構成を整えなくても NDF だけの経路で出せる・構成を整えるときは `ndf ci queue-setup`）に書き換え、GitHub の画面でマージする案内を外す。固定先のコピーを対象リポジトリでなく組織の別のリポジトリへ置く手順にする。設計書に出た新しい用語を用語集へ足す
- **満たす受け入れ条件:** 5099:3、5099:9
- **進め方:** 文書の変更なので、書いたコマンドを実際に打って確かめる（手順書に書くコマンドは、書く前に実行する決まり）。`.md` の文言を照合するテストは書かず、レビューで読む（受け入れ条件 9）

## レビューの単位
（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 許可の記録 | Task 2 | 5099:4 | 480 | 1 | 無し | 1 |  |
| 追加の記録の種類 | Task 3 | 5099:1・5099:2 | 250 | 1 | 無し | 2 |  |
| 先行 PR の読み取り | Task 4 | 5099:1・5099:6 | 350 | 1 | 無し | 3 |  |
| 経路の選択と入れる前の確認 | Task 1・5 | 5099:1・5099:2・5099:6・5099:7・5099:8 | 860 | 2 | 追加の記録の種類（投入が追加の記録の種類と外した記録を使う）、先行 PR の読み取り（入れる前の確認が先行 PR の変更ファイルの読み取りを使う） | 4 |  |
| 入れた後の確認と自己外し | Task 6 | 5099:1・5099:2・5099:6 | 480 | 3 | 経路の選択と入れる前の確認（NDF だけで照らす経路の投入と待ちに積む。同じ関数と同じテストファイルを触る） | 6 |  |
| マージ後の照合 | Task 7 | 5099:6・5099:7・5099:8 | 420 | 4 | 入れた後の確認と自己外し（キューを出るまでの待ち（await_queue）と、マージ済みの入口（merge_self）に照合を足す） | 8 |  |
| queue-setup の提示と許可 | Task 8 | 5099:3・5099:4 | 880 | 2 | 許可の記録（提示と許可の回答が許可の記録の書式と信用の判定を使う） | 5 |  |
| queue-setup の適用 | Task 9 | 5099:3・5099:4・5099:5 | 600 | 3 | queue-setup の提示と許可（適用が提示と許可の回答を読み、同じファイルに積む） | 7 |  |
| 手順書と用語集 | Task 10 | 5099:3・5099:9 | 180 | 5 | マージ後の照合（手順書が案内する ndf ci merge の返りと待ちの手順がそろってから書く）、queue-setup の適用（手順書が案内する ndf ci queue-setup のコマンドがそろってから書く） | 9 |  |

## 並列と直列
（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 許可の記録、追加の記録の種類、先行 PR の読み取り | 許可の記録: 追加の記録の種類、先行 PR の読み取り、経路の選択と入れる前の確認、入れた後の確認と自己外し、マージ後の照合<br>追加の記録の種類: 許可の記録、先行 PR の読み取り、queue-setup の提示と許可、queue-setup の適用<br>先行 PR の読み取り: 許可の記録、追加の記録の種類、queue-setup の提示と許可、queue-setup の適用 | 無し |
| 2 | 経路の選択と入れる前の確認、queue-setup の提示と許可 | 経路の選択と入れる前の確認: 許可の記録、queue-setup の提示と許可、queue-setup の適用<br>queue-setup の提示と許可: 追加の記録の種類、先行 PR の読み取り、経路の選択と入れる前の確認、入れた後の確認と自己外し、マージ後の照合 | 追加の記録の種類 → 経路の選択と入れる前の確認: 投入が追加の記録の種類と外した記録を使う<br>先行 PR の読み取り → 経路の選択と入れる前の確認: 入れる前の確認が先行 PR の変更ファイルの読み取りを使う<br>許可の記録 → queue-setup の提示と許可: 提示と許可の回答が許可の記録の書式と信用の判定を使う |
| 3 | 入れた後の確認と自己外し、queue-setup の適用 | 入れた後の確認と自己外し: 許可の記録、queue-setup の提示と許可、queue-setup の適用<br>queue-setup の適用: 追加の記録の種類、先行 PR の読み取り、経路の選択と入れる前の確認、入れた後の確認と自己外し、マージ後の照合 | 経路の選択と入れる前の確認 → 入れた後の確認と自己外し: NDF だけで照らす経路の投入と待ちに積む。同じ関数と同じテストファイルを触る<br>queue-setup の提示と許可 → queue-setup の適用: 適用が提示と許可の回答を読み、同じファイルに積む |
| 4 | マージ後の照合 | マージ後の照合: 許可の記録、queue-setup の提示と許可、queue-setup の適用 | 入れた後の確認と自己外し → マージ後の照合: キューを出るまでの待ち（await_queue）と、マージ済みの入口（merge_self）に照合を足す |
| 5 | 手順書と用語集 | 手順書と用語集: 無し | マージ後の照合 → 手順書と用語集: 手順書が案内する ndf ci merge の返りと待ちの手順がそろってから書く<br>queue-setup の適用 → 手順書と用語集: 手順書が案内する ndf ci queue-setup のコマンドがそろってから書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るファイルの行数は `ci_queue.py` が 426、`ci_plan.py` が 192、`merge_approval.py` が 780 で、大きなファイルへの集中は無い（同じファイルを触るタスクの割合は、`ci_queue.py` がタスク 10 のうち 3、`test_ci_cli_target.py` が 3）。`ci_cli.py`（995 行）は引数の登録だけを足し、処理は新設の `ci_setup.py` に置く。覆うテストは `test_ci_cli_target.py` が 54 件ある（タスク 1 で退行を固定する） |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `ci_queue.py` の `merge_bound` と `merge_self` の分岐、`github_queue.py` と `github_rules.py` の読み取りの共通部分 | 複数の単位（経路の選択・入れた後の確認・マージ後の照合）が同じ `ci_queue.py` を触り、キューの読み取りとルールセットの読み取りは同じ形のページ送りと失敗の扱いを持つため |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 構成の欠けを `refused` と期待する既存のテストが、経路の変更で落ちる | タスク 5 とタスク 6 で、期待値を新しい経路に合わせて直す。受け入れ条件 7・8 の既存のテストは、タスク 1 で固定した後も通し続ける |
| 同じ `ci_queue.py` を 3 つの単位が触り、並列に流すと衝突する | 単位の依存で直列にした（経路の選択 → 入れた後の確認 → マージ後の照合） |
| 実機のルールセットの更新を確かめられない（ai-plugins の組織は組織のルールセットを持てない） | 偽の GitHub の応答で形を縛る。設計書の「未確認のまま残ること」に載せてあり、実機の確認はリリース後に、`queue-setup` を使うリポジトリが現れたときに行う |
| 「経路の選択と入れる前の確認」（見込み 860 行）と「queue-setup の提示と許可」（見込み 880 行）が、実装で上限の 1,000 行に近づく | 承認の後は単位を分け直さないので、設計 Pull Request のレビューで見込みの行数を確かめ、超えそうなら承認の前に分ける（前者はタスク 1 を、後者は許可の回答を「queue-setup の適用」の単位へ移す案がある）。実装中に外れたときは、実際の行数を単位のファイルへ追記して残す |
| 偽の時計を使わないテストが実際の待ちを入れる | 待ちの上限は偽の時計で確かめる（設計書のテスト設計「待ちの進め方」） |

## 切り戻し手順
- 単位ごとの Pull Request を `revert` すれば戻せる。データ移行は無い
- ルールセットへの書き込み（`ndf ci queue-setup --apply`）は、保存結果に示された場所から変更前の JSON を取得して戻す。変更前の JSON がコメントの上限を超えるときは、意図のコメントにハッシュだけが残るので、ローカルのバックアップが必要になる。競合があったときは、現在の規則と比較し、戻す差分を確認してから適用する。NDF は自動で復元しない（設計書の決定 4）

## 完了の定義
- [ ] 受け入れ条件 1〜9 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] CI の pytest-ndf ジョブで、Task 1〜9 が変更・追加したテストファイルをすべて実行し、チェック名と結論を記録する（`.ndf/project.json` の `test.ci.only: true` に従い、ローカルでは全体の suite を打たない）。対象は `test_ci_cli_target.py`・`test_ci_cli_queue_check.py`・`test_ci_cli_queue_self.py`・`test_ci_cli_queue_setup.py`・`test_github_rules.py`・`test_github_merge.py`・`test_merge_queue.py`・`test_ruleset_permission.py`
- [ ] リポジトリの根で `bash scripts/check-lint.sh` が通る
- [ ] 受け入れ条件 9 は、停止理由の文と手順書の該当セクションをレビューで読んで確かめた
