# 承認の後のマージ: 保護のある本番ブランチでも、承認を 1 回記録すれば NDF がマージするの実装計画（#4990）

受け入れ条件のハッシュ値: #4990=5123873085f9

## 関連リンク

- 要求仕様: [issue-4990-requirements.md](./issue-4990-requirements.md)（受け入れ条件 1〜11）
- 設計書: [issue-4990-design.md](./issue-4990-design.md)、詳細設計書: [issue-4990-design-detail.md](./issue-4990-design-detail.md)
- モード: `standard`（公開インタフェースの `ndf ci merge` の振る舞いを変える不具合の直しで、設計書と詳細設計書を書いた）

## 修正対象

詳細設計書の「モジュールマップ」の表から引き写す。関数ごとの変える中身は、詳細設計書の構成要素ごとの「関数の仕様」にある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/adapters/github_merge.py` | 保護の判定の純粋な関数（`Guard`・`RuleView`・`Pin`・`RequiredCheck`・`Required`・`CheckResult`・`guarded_verify_query`・`pin_of`・`required_of`・`flagged_required`・`required_targets`・`chosen_results`・`evaluated_results`・`check_verdict`・`review_verdict`・`state_verdict`・`classic_hidden`・`requires_up_to_date`・`protection_stop`）と、`method_check` と共有する案内の文 `STRICT_GUIDE` を足し、`MergeExpect`・`MergeRoute`・`MergeOutcome` に欄を足す |
| `plugins/ndf/src/ndf/domains/release/merge_rejudge.py` | `Rejudge.reading` を足す |
| `plugins/ndf/src/ndf/adapters/github.py` | `GitHub._merge_with`・`GitHub.merge` を変え、`_rule_view`・`_guarded_read`・`_guarded_check`・`_guarded_refusal`・`_queue_refusal` を足す |
| `plugins/ndf/src/ndf/adapters/github_queue.py` | `MergedBasis`・`merged_basis` を足し、`pre_merge_commit` の中身を `merged_basis` へ移す。`send_guarded` が確かめの関数を受け取れるようにする |
| `plugins/ndf/src/ndf/ci_queue_merged.py` | 通常のマージの記録（`PlainBinding`・`PlainSend`・`PlainCheck`・`PlainRecords`・`render_send`・`render_check`・`plain_records`・`reusable_send`・`pick_check`・`pick_send`・`later_confirmed`・`attributed_check`）と突き合わせ（`PlainFound`・`config_drift_at`・`stale_base_of`・`rejection_ids`・`plain_warnings`・`plain_result`・`plain_reconcile`・`plain_unreconciled`）を足し、`config_drift` を `config_drift_at` を呼ぶ形に変える |
| `plugins/ndf/src/ndf/ci_plan.py` | `Plan`・`method_check`・`reconcile_merged` を変え、`plain_merge` を足し、`UNENFORCEABLE` を消す。`_unreconciled` は変えない |
| `plugins/ndf/src/ndf/ci_cli.py` | `_send_merge`・`_approval_of`・`_Reading`・`_Reading.expect` を変える |
| `plugins/ndf/tests/adapters/test_github_merge.py` | 保護の判定の純粋な関数を縛る |
| `plugins/ndf/tests/adapters/test_ci_cli_target.py` | 承認に結び付いた `direct`・保護のある `strict` の送り方と止まり方を縛る |
| `plugins/ndf/tests/adapters/test_ci_cli_queue_merged.py` | マージの後の突き合わせ・記録・打ち直しを縛る |
| `plugins/ndf/skills/release/references/release-workflow.md` | 断ると書いた記述を消し、`outputs` の新しい値を利用者へ知らせると定める |
| `docs/specifications/ndf-release-approval-from-settings.md`・`docs/specifications/ndf-ci-merge-queue-self-check.md` | 断ると書いた記述を、送信前に確認する条件・事前には防げない変更・マージの後に知らせる内容へ書き換える |

## タスク分解

分け方と順番の理由: 種類が不具合なので、最初に再現のテストを置く。続けて、詳細設計書の依存の向き（`ci_cli` → `ci_plan` → `ci_queue_merged`・`adapters.github` → `adapters.github_merge`）の下流から作る。断り（`method_check` の `refused`）は Task 7 で外す。Task 7 は、送る直前の保護の照合（Task 2〜4）と、マージの後の記録と突き合わせ（Task 5・6）がそろった後に置く。先に断りを外すと、保護を迂回できる主体で必須チェックが未達の PR を送れる状態（受け入れ条件 11 を満たさない状態）がスプリントブランチに残るためである。Task 2〜6 は、呼ぶ側がまだ無い部品を足すだけなので、どの時点でも今の振る舞いは変わらない。

### Task 1: 承認の後の `direct` のマージが断られることを再現する

- **対象ファイル:** `plugins/ndf/tests/adapters/test_ci_cli_target.py`
- **変更内容:** 従来のブランチ保護がある `direct` の本番宛ての PR に、承認の値つきの `ndf ci merge` を打つテストを足す。`merge.commit` の方式でマージされ、終了コード 0 になることを確かめる。今は `refused` で落ちるので、`pytest.mark.xfail(strict=True)` を付けておき、Task 7 で外す（この単位だけでテストを通すため）
- **満たす受け入れ条件:** 無し（受け入れ条件 1 は Task 7 で満たす）
- **進め方:** テストを書き、今のコードで落ちることを確かめてから xfail を付ける

### Task 2: 規則の読み直しと必須チェックの判定を足す

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/github_merge.py`（`Guard`・`RequiredCheck`・`Required`・`CheckResult`・`guarded_verify_query`・`required_of`・`flagged_required`・`required_targets`・`chosen_results`・`evaluated_results`・`check_verdict`・`RuleView`・`classic_hidden`）、`plugins/ndf/tests/adapters/test_github_merge.py`
- **変更内容:** 詳細設計書の「マージの送信」の関数の仕様のうち、次の 3 つを、GraphQL の応答の dict を受ける純粋な関数で足す。1 つ目は規則の種類による扱い（決定 6 の「規則の種類による扱い」の表）である。2 つ目は、評価する結果の選び方・送り手・同じ名前の結果・7 日の有効期間・テストマージコミットの判定である。3 つ目は、決定 6 の条件 1 の判定対象である。規則に載る必須チェックに加えて、GitHub が当該 PR で必須と返すチェックも判定対象にする。そのため、照会の文で各結果に `isRequired(pullRequestNumber:)` を並べ、`CheckResult.required` に持たせる。`flagged_required` が結果の選び方で残す前に必須の名前を集め、`required_targets` が規則の必須チェックへ足す
- **満たす受け入れ条件:** 11
- **進め方:** 設計書のテスト設計の「I1・11（決定 6）」「評価する結果の選び方」「送り手と同じ名前の結果」「規則の種類」の行を、代役なしの単体テストで先に書き、通る最小の実装を足して整える。規則に無く、`isRequired` だけで必須と分かるチェックが失敗している応答で、判定対象に入り `not_ci` になるテストも先に書く。`isRequired` が古い check suite の結果にだけある応答で、名前が判定対象に残るテストも書く。`required_of` は REST の実際の表記（`required_status_checks`・`pull_request`）の規則の一覧で判定し、組織とリポジトリのルールセットが同じ種類の規則を別々に返す一覧で、両方の必須チェックが判定対象に入るテストを先に書く。従来の保護の読み漏れ（ブランチの GET の `protection.enabled` が真で照会の `branchProtectionRule` が値なし・ブランチの GET の必須チェックの一部が照会に無い・ブランチの GET の `checks` が指定した `app_id` が照会で値なしか違う）が `classic_hidden` で理由を返すテストを先に書く。従来の保護の承認の数が照会で 1、ブランチの GET で 2 のとき、`required_of` が 2 で判定し、承認が 1 件の PR が止まるテストも先に書く。保護が本当に無い応答とルールセットだけの応答で `classic_hidden` が None を返すテストも先に書く

### Task 3: 必須レビュー・下書き・マージの状態の判定と、止める順を足す

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/github_merge.py`（`Pin`・`pin_of`・`review_verdict`・`state_verdict`・`protection_stop`）、`plugins/ndf/tests/adapters/test_github_merge.py`
- **変更内容:** 決定 6 の条件 3・4 と、決定 5 の本番の先頭の照合を足し、`protection_stop` で条件 5 → 1 → 3 → 4 の順に照合する。`Pin` はページの間で値が動いていないかを照合する値で、Task 4 の照会が使う
- **満たす受け入れ条件:** 11
- **進め方:** テスト設計の「必須レビュー」「下書き」の行と、止める順（条件 5 の `refused` が条件 1 の `not_ci` より先）を単体テストで先に書き、実装する

### Task 4: フラグのある送り方で、送る直前に保護を照合してから送る

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/github.py`（`GitHub._merge_with`・`GitHub.merge`・`GitHub._rule_view`・`GitHub._guarded_read`・`GitHub._guarded_check`・`GitHub._guarded_refusal`・`GitHub._queue_refusal`）、`plugins/ndf/src/ndf/adapters/github_merge.py`（`MergeExpect`・`MergeRoute`）、`plugins/ndf/src/ndf/adapters/github_queue.py`（`send_guarded`）、`plugins/ndf/src/ndf/domains/release/merge_rejudge.py`（`Rejudge.reading`）、`plugins/ndf/tests/adapters/test_ci_cli_target.py`
- **変更内容:** `MergeExpect.guard` があるときだけ、方式を `guard.commit` に決め、`record_send` を呼んでから `github_queue.send_guarded` で送る。試行ごとに、書き込みの順番を取った後（照会の最初の応答で未マージと確かめた後）に `_rule_view` でブランチに適用される規則の一覧とブランチの GET を REST で、2 本の並行で読み、両方がそろってから判定する（順番の待ちの間に足された規則を見るため。並行の形は `record_unversioned._pool` にそろえる）。規則の一覧は既存の `branch_rules` と同じく 100 件ごとの全ページを 1 本の中で順に読み、ブランチの GET は 1 回読む。規則の一覧の終わりは、100 件未満のページが返ったことで確かめる。`github.list-pages` のページ数までに終わりを確かめられない場合（上限のページがちょうど 100 件で埋まり、次のページの有無が分からない場合も含む）か、権限で読めない場合は、`unknown` で止めて要求を送らない。書き込みの順番を取った後の確かめ（`_guarded_check`）は、次の順に進む。まず、最初の応答でマージ済みかを確かめる。マージ済みなら、`Pin` を作らずに、マージ先と head を承認したものと照合し、その結果を返す（同じなら送らずに `already=ALREADY_IN_TURN` の成功、違えば `refused`）。マージされていなければ、`Pin` を作って保護に必要なページを読み、`verify`、`protection_stop` の順に照合する。通ったときだけ、同じ順番の中でマージの要求を 1 回、クライアントの再試行なしで打つ。承認の再検査（`Rejudge`）は `Rejudge.reading` で送り直さない接続に差し替え、試行ごとにコメント一覧を読み直す。結果の分からない失敗（5xx・届かない）の後は `merged_onto` で PR を読む。承認したマージ先と head でマージされていれば、この要求がマージしたとは決めずに、`merged_onto` のマージのコミットを `merge_sha` に入れ、`already=ALREADY_SETTLED` で返す。`MergeOutcome.already` は真偽値でなく、マージ済みを見つけた経路を表す文字列にし、`NotSent` を経ても書き換えずに呼び手へ返す。別のマージ先か head でマージされていれば `refused`、マージされていなければ確かめからやり直す。必須の `--method` が `guard.commit` と違えば、記録を書く前に止める。照会の誤りでは、部分応答から版の本文だけを読み、キューにある PR を外さない（`verified_or_leave` を使わない）。要求が断られたら（405・409）、`_guarded_refusal` が PR を 1 回だけ読み、その応答で決める。承認したマージ先と head でマージ済みなら `merge_sha` 付きの `already=ALREADY_REJECTED` の成功を返す（別のマシンから同じ承認で打った実行が先にマージした場合）。別のマージ先か別の head でマージ済みなら、`github_merge.preflight` の文で `refused` を返す。マージされていない 405 では、キューへ切り替えずに、同じ応答を渡した `_queue_refusal` を返す。マージされていない 409 は、同じ応答で今の拒否の分類を返す。`guard` の無い送り方の照会と切り替えは変えない
- **満たす受け入れ条件:** 4、5、11
- **進め方:** GitHub の代役で、テスト設計の「ページの結び付け」「規則の読み直し」「規則の網羅」「従来の保護の省略」「順番の待ちの間の規則」「最新化を求める規則と `direct`」「I1（決定 4）」「I1（決定 5）」「I2」「9（決定 6）」の行を先に書き、実装する。あわせて次の失敗時のテストを先に書く。マージの要求が 5xx を返し、その後に承認が取り消される場合は、送り直しの前の確かめが止め、要求は 1 回だけになる。5xx でも実は承認したマージ先と head でマージ済みの場合は、送り直さずに `merge_sha` 付きの `ALREADY_SETTLED` で返る。順番の中でマージ済みを見つけた場合は `ALREADY_IN_TURN` で返る。照会の後に別のマシンの実行がマージし、この実行の要求が 405 で断られた場合は、`ALREADY_REJECTED` の成功で返り、キューの状態を読まない。405・409 で断られた後に読んだ PR が別のマージ先か別の head でマージ済みの場合は、成功にせず `refused` になる。マージされていない 405 と 409 では、拒否 1 件につき PR の読み取りが 1 回であることも確かめる。足した保護の項目だけが誤りを返し、部分応答で PR がキューにある場合は、`unknown` で止まり、キューから外す要求を送らない。必須の `--method` が `guard.commit` と違う場合は、記録もマージの要求も無い。規則の一覧が 2 ページにわたり、2 ページ目の規則の必須チェックが満たされていない場合は、`not_ci` で止まり、マージの要求を送らない。規則の一覧が `github.list-pages` のページ数までに終わらない場合は、`unknown` で止まり、マージの要求を送らない。上限のページがちょうど 100 件で埋まっている場合も、次のページを読まずに同じく止まることを確かめる。5xx の後に別のマージ先か別の head でマージされていた場合は、成功にせず `refused` になる。初回の承認検査の後に承認が取り消された場合は、順番の中の再検査が止める。順番の中の照会でマージ済みなら、送らず `already` の成功になる。このテストの代役は `potentialMergeCommit: null` を返し、`verify` が呼ばれないことも確かめる。`guard` を付けて `GitHub.merge` を直接呼ぶ形で確かめ、`ndf ci merge` からの経路は Task 7 で確かめる

### Task 5: マージの後の突き合わせの部品を足す

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/github_queue.py`（`MergedBasis`・`merged_basis`・`pre_merge_commit`）、`plugins/ndf/src/ndf/ci_queue_merged.py`（`PlainFound`・`config_drift_at`・`config_drift`・`stale_base_of`・`rejection_ids`・`plain_warnings`・`plain_result`）、`plugins/ndf/tests/adapters/test_ci_cli_queue_merged.py`
- **変更内容:** 適用前のコミットとマージの後の PR の事実を 1 回の照会で読み、`base_drift`・`config_drift`・`approval_revoked`・`stale_base` を突き合わせる。キューの経路の `config_drift` は、切り出した `config_drift_at` を呼ぶだけにし、読み取りの回数と結果を変えない
- **満たす受け入れ条件:** 7
- **進め方:** テスト設計の「7・I3」の行を先に書き、キューの経路の既存のテストが通ったまま切り出す

### Task 6: 通常のマージの送信と突き合わせの記録を足す

- **対象ファイル:** `plugins/ndf/src/ndf/ci_queue_merged.py`（`PlainBinding`・`PlainSend`・`PlainCheck`・`PlainRecords`・`render_send`・`render_check`・`plain_records`・`reusable_send`・`pick_check`・`pick_send`・`later_confirmed`・`attributed_check`）、`plugins/ndf/tests/adapters/test_ci_cli_queue_merged.py`
- **変更内容:** 記録（マーカー `ndf:merge-send`・`ndf:merge-check`）の書式と、実行アカウントが書いた編集されていない記録だけを読む処理を足す。突き合わせの記録には、主体を確定したか（`attributed`）を持たせる。あわせて、記録の使い回しと、打ち直しで使う記録の選び方を足す。返す値は、主体を確定したかを問わず最初に書かれた記録から取り（`pick_check`）、主体の確認は主体を確定した記録の有無で別に判定する（`attributed_check`）。選び方は、マージのコミットだけで照合する突き合わせの記録（`pick_check`）と、マージの時刻を受けて照合する送信の記録（`pick_send`）に分ける。文字列とコメントの一覧だけを扱い、GitHub を呼ばない
- **満たす受け入れ条件:** 8
- **進め方:** テスト設計の「8（決定 4。マージより前の記録）」「I1（決定 4。記録の使い回し）」の行を、コメントの一覧を入力にした単体テストで先に書き、実装する

### Task 7: 承認の後の `direct` と保護のある `strict` を断らずに送る

- **対象ファイル:** `plugins/ndf/src/ndf/ci_plan.py`（`Plan`・`method_check`・`plain_merge`・`UNENFORCEABLE`）、`plugins/ndf/src/ndf/ci_cli.py`（`_send_merge`・`_approval_of`・`_Reading`・`_Reading.expect`）、`plugins/ndf/tests/adapters/test_ci_cli_target.py`
- **変更内容:** `method_check` は、`--presentation`・`--approval`・`--approved-config` の 3 つがそろった `direct` と規則のある `strict` で、`rule_refusal` を通した後に `Plan(bound=True, ...)` を返す。`--approved-config` だけの呼び出しと、設定の方式と違う必須の `--method` は `refused` で止める。`_send_merge` はそれを `plain_merge` へ渡す。`plain_merge` は、`_approval_of` が読んだコメントの一覧（`_Reading.seen`）から送信の記録を探し、`record_send` で渡して `plan.commit` の方式で送る。成功したらコメントを読み直して突き合わせ、記録を書く。Task 1 の xfail を外す
- **満たす受け入れ条件:** 1、2、3、4、6、9
- **進め方:** テスト設計の「1」「2」「3」「4・I1」「6」「2・11（決定 6）」「9」の行を `ndf ci merge` から通すテストで先に書き、実装する。次のテストも先に書く。`--approved-config` だけの `direct` で `refused` になり、記録もマージの要求も無い。承認の値つきの `direct` で規則が最新化を求めると `method_check` が `refused` で止まり、承認の値の無い `direct` の呼び出しは今と同じになるテストも書く。コメントの読み取りは、初回の承認検査で 1 回、送る直前の再検査で試行ごとに 1 回、マージの後に 1 回で、マージの後に読んだ一覧に同じ承認の突き合わせの記録が無く、この実行が最初の記録を書いたときだけ、書いた後に新しく増えたコメントを `comments_since` で 1 回読む。一覧に記録が既にあったときは書いた後に読まないことを、回数を分けて確かめる。書いた後の読み取りが失敗したときと、突き合わせの記録を書けないときは、監査のキーが `pending` になり、この実行の判定が `provisional` に載ることを確かめる。送信の記録の検索のために読み直さない。後から順番を取った同時実行が `already` を受けたら、突き合わせの記録を書かずに打ち直しと同じ結果を返す。先発が突き合わせの記録を書く前に後発がコメントを読む順序では、後発が監査のキーを `pending` にし、判定し直した値を `provisional` にだけ載せて返すテストも書く。`plain_merge` は `MergeOutcome.already` の値で書く記録を決める。`ndf ci merge` から通すテストで、書く突き合わせの記録の件数を確かめる。`ALREADY_IN_TURN` では 0 件。`ALREADY_SETTLED` で突き合わせの記録が無く経路の証拠の送信の記録があれば 1 件（主体を確定しない記録）。`ALREADY_SETTLED` で同じ承認とマージのコミットの記録が既にあるか、マージより後の送信の記録しか無ければ 0 件。主体を確定しない記録を書いた後は、却下のコメントを削除してから打ち直しても同じ値が返るテストを書く。後から確定記録が届いても、打ち直しは最初の記録の値を返すテストも書く。後から届いた記録が `approval_revoked: true` を確かめていれば、返す `approval_revoked` は最初の記録の `unknown` のまま、`later_confirmed` に `approval_revoked` が JSON の真偽値 `true`（文字列の `"true"` ではない）で載るテストも書く。別の実行が主体を確定しない記録を先に書いた場合（マージの後の読み取りの前と、読み取りと書き込みの間の 2 通り）に、マージした実行が返す `outputs` が打ち直しの値と同じになるテストも書く。最後の照会の後・マージの時刻より前に書かれた却下で `approval_revoked: true` になる。同じ承認の 2 実行を重ねると、送信の記録は 2 件、マージの要求は 1 回になる。承認の値の無い呼び出し・`merge-queue`・規則の無い `strict` の既存のテストが通ることを確かめる

### Task 8: マージ済みの PR への打ち直しで、記録から結果を返す

- **対象ファイル:** `plugins/ndf/src/ndf/ci_plan.py`（`reconcile_merged`）、`plugins/ndf/src/ndf/ci_queue_merged.py`（`plain_reconcile`・`plain_unreconciled`）、`plugins/ndf/tests/adapters/test_ci_cli_queue_merged.py`
- **変更内容:** キューの記録が無いとき、同じコメントの一覧から通常のマージの記録を探す。突き合わせの記録は、時刻なしでマージのコミットと照合し（`pick_check`）、あればその値を返す。無ければ、送信の記録があるときだけ、送信の記録に写した方式で `merged_basis` を 1 回読み、その応答のマージの時刻で送信の記録を選ぶ（`pick_send`）。`pick_send` が経路の証拠の記録を返したとき（マージと同じ秒か時刻を読めない記録で `anchor` を 0 にする場合を含む）だけ承認した設定を 1 回読み、`strict` かを決め、設定の方式と記録の方式が違えばその記録を数えない。同じ応答の適用前のコミットを判定し直しに使い、履歴を読み直さない。承認側の値は引数から取り、PR の今の値から組まない。コメントか実行アカウントを読めない（経路を決める前）ときは、今の `_unreconciled` の結果のまま返す。通常のマージの記録が見つかった後に承認した設定を読めないときは、記録を書かずに監査のキーを `pending` にし、`plain_unreconciled` の 4 項目の `unknown` を `provisional` に載せる。送信の記録だけのときは、判定し直した値を主体を確定しない突き合わせの記録に保存し、書いた後に新しく増えたコメントを読んで、保存された記録のうち最初のものの値を返す。書けない・書いた後に読めないときは `pending` と `provisional` で返す
- **満たす受け入れ条件:** 8、9
- **進め方:** テスト設計の「8」と「9」の打ち直しの行を先に書き、実装する。マージの後に書かれた送信の記録しか無い PR を突き合わせないテストを書く。記録の照合では方式を `--method` と比べず、`--require-method` の無い `--method` を省いた・設定と違う値で渡した初回の呼び出しを打ち直すと、初回の `outputs` が返るテストも書く。マージと同じ秒の送信の記録しか無い PR で、設定を 1 回読んで判定し直すテストを書く。マージより後の送信の記録しか無い PR では、設定の読み取りが失敗する代役でも設定を読みに行かず、突き合わせないテストを書く。送信の記録だけの PR へ打ち直すと、主体を確定しない記録が 1 件書かれ、その後に却下のコメントを削除・編集して打ち直しても同じ値が返り、記録は書き足されないテストを書く。記録を書けない代役では `pending` が返るテストも書く。キューの経路の PR と通常のマージの PR のそれぞれで、コメントを読めないときに今の 2 項目の `unknown` が返り、`base_drift`・`stale_base` が載らないテストも書く

### Task 9: 手順書と確定仕様を書き換える

- **対象ファイル:** `plugins/ndf/skills/release/references/release-workflow.md`、`docs/specifications/ndf-release-approval-from-settings.md`、`docs/specifications/ndf-ci-merge-queue-self-check.md`
- **変更内容:** 詳細設計書の「手順書と確定仕様」の表のとおりに書き換える
- **満たす受け入れ条件:** 10
- **進め方:** 文書なのでテスト駆動にしない（`.md` の文言を照合するテストは書かない方針）。レビューで読んで確かめる

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 再現のテスト | Task 1 | 無し | 60 | 1 | 無し | 1 |  |
| 必須チェックの判定 | Task 2 | 4990:11 | 480 | 1 | 無し | 2 |  |
| レビューと状態の判定 | Task 3 | 4990:11 | 380 | 2 | 必須チェックの判定（protection_stop が check_verdict と required_of を呼び、test_github_merge.py も同じファイルを足す） | 4 |  |
| 送る直前の照会 | Task 4 | 4990:4・4990:5・4990:11 | 520 | 3 | レビューと状態の判定（_merge_with が protection_stop を、_guarded_read が Pin と guarded_verify_query を使う）、再現のテスト（どちらも test_ci_cli_target.py にテストを足す） | 6 |  |
| マージの後の突き合わせ | Task 5 | 4990:7 | 380 | 1 | 無し | 3 |  |
| 通常のマージの記録 | Task 6 | 4990:8 | 380 | 2 | マージの後の突き合わせ（render_check が PlainFound を受け、ci_queue_merged.py と test_ci_cli_queue_merged.py を同じく触る） | 5 |  |
| 承認の後のマージへの切り替え | Task 7 | 4990:1・4990:2・4990:3・4990:4・4990:6・4990:9 | 500 | 4 | 送る直前の照会（plain_merge が MergeExpect.guard と record_send を付けて GitHub.merge を呼び、test_ci_cli_target.py も同じく触る）、通常のマージの記録（plain_merge が送信の記録と突き合わせの記録を書き、plain_warnings で突き合わせる） | 7 |  |
| 打ち直しの突き合わせ | Task 8 | 4990:8・4990:9 | 350 | 5 | 承認の後のマージへの切り替え（打ち直しが読む記録は plain_merge が書き、ci_plan.py を同じく触る） | 8 |  |
| 手順書と確定仕様 | Task 9 | 4990:10 | 120 | 6 | 打ち直しの突き合わせ（文書は、断りを外した後の送り方と打ち直しの結果を書くので、コードがそろってから合わせる） | 9 |  |

分け方の理由: 見込みの差分が約 3,100 行で上限の 1,000 行を超えるため、詳細設計書の依存の向きで分けた。下流の部品（保護の判定・突き合わせ・記録）を先に、呼ぶ側の切り替え（Task 7）を後に、打ち直しと文書を最後に置く。部品の単位は呼ぶ側がまだ無いので、マージしても今の振る舞いは変わらない。保護の判定は約 860 行あり 1 単位では目安の 400 行を大きく超えるので、必須チェック（Task 2）と、レビュー・状態・止める順（Task 3）に分けた。再現のテスト（Task 1）は小さいが、ほかのタスクと触るファイルも中身も別なので 1 単位にした。必須チェックの判定（480 行）・送る直前の照会（520 行）・承認の後のマージへの切り替え（500 行）は目安を超えるが、上限の 1,000 行には収まる。どれも行数の半分以上が同じ判定の組み合わせを並べたテストで、さらに分けると判定と、それを縛るテストが別の単位に分かれるため、このままにした。

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 再現のテスト、必須チェックの判定、マージの後の突き合わせ | 再現のテスト: 必須チェックの判定、レビューと状態の判定、マージの後の突き合わせ、通常のマージの記録<br>必須チェックの判定: 再現のテスト、マージの後の突き合わせ、通常のマージの記録<br>マージの後の突き合わせ: 再現のテスト、必須チェックの判定、レビューと状態の判定、送る直前の照会 | 無し |
| 2 | レビューと状態の判定、通常のマージの記録 | レビューと状態の判定: 再現のテスト、マージの後の突き合わせ、通常のマージの記録<br>通常のマージの記録: 再現のテスト、必須チェックの判定、レビューと状態の判定、送る直前の照会 | 必須チェックの判定 → レビューと状態の判定: protection_stop が check_verdict と required_of を呼び、test_github_merge.py も同じファイルを足す<br>マージの後の突き合わせ → 通常のマージの記録: render_check が PlainFound を受け、ci_queue_merged.py と test_ci_cli_queue_merged.py を同じく触る |
| 3 | 送る直前の照会 | 送る直前の照会: マージの後の突き合わせ、通常のマージの記録 | レビューと状態の判定 → 送る直前の照会: _merge_with が protection_stop を、_guarded_read が Pin と guarded_verify_query を使う<br>再現のテスト → 送る直前の照会: どちらも test_ci_cli_target.py にテストを足す |
| 4 | 承認の後のマージへの切り替え | 承認の後のマージへの切り替え: 無し | 送る直前の照会 → 承認の後のマージへの切り替え: plain_merge が MergeExpect.guard と record_send を付けて GitHub.merge を呼び、test_ci_cli_target.py も同じく触る<br>通常のマージの記録 → 承認の後のマージへの切り替え: plain_merge が送信の記録と突き合わせの記録を書き、plain_warnings で突き合わせる |
| 5 | 打ち直しの突き合わせ | 打ち直しの突き合わせ: 無し | 承認の後のマージへの切り替え → 打ち直しの突き合わせ: 打ち直しが読む記録は plain_merge が書き、ci_plan.py を同じく触る |
| 6 | 手順書と確定仕様 | 手順書と確定仕様: 無し | 打ち直しの突き合わせ → 手順書と確定仕様: 文書は、断りを外した後の送り方と打ち直しの結果を書くので、コードがそろってから合わせる |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触るファイルは 273〜1,000 行（最大は `test_ci_cli_target.py` の 1,000 行と `github.py` の 989 行）。同じファイルを触るタスクは最も多い `test_ci_cli_target.py` でも 9 つのうち 3 つ。テストは `test_ci_cli_target.py` 58 件・`test_ci_cli_queue_merged.py` 40 件・`test_github_merge.py` 14 件ある。詳細設計書が新しい関数の置き場を既存のモジュールの中で分けており、1 つのファイルへの集中は無い |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `ci_plan.plain_merge` と `ci_plan.queue_merge` の同じ形の順序（記録 → 送信 → 突き合わせ）、`test_ci_cli_target.py`（3 つの単位がテストを足し、1,000 行を超える見込み） | 2 つの経路の組み立ては、別の単位で同じ形に書かれる。テストのファイルは 3 つの単位が足すので、単位ごとには見えない重複と大きさを、すべての単位がそろった後にまとめて見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 規則の無い `strict` の squash の打ち直しの不具合（ https://github.com/devbasex/ai-plugins/issues/5015 ）の直しが、同じ `ci_plan` を触る | この計画は規則の無い `strict` の分岐を変えない。衝突したら Task 7・8 の実装の時点で取り込む |
| 部品の単位（Task 2〜6）を先にマージした後、切り替え（Task 7）の前に計画が止まる | 部品は呼ぶ側が無いので、止まっても今の振る舞いは変わらない。Task 1 の xfail のテストが、断りが残っていることを示し続ける |

## 完了の定義

- [ ] 受け入れ条件（1〜11）をすべて満たし、条件ごとに確かめ方と結果が対応している（条件 10 はレビューで読んで確かめる）
- [ ] `uv run --frozen --project plugins/ndf pytest -c plugins/ndf/pyproject.toml --rootdir plugins/ndf plugins/ndf/tests/adapters -q` が通る
- [ ] `bash scripts/check-lint.sh`・`python3 scripts/check-script-structure.py`・`python3 scripts/check-ndf-contracts.py` が通る
- [ ] リリースの後の確認（要求仕様書の「リリース後の確認の計画」の条件 1・3・11）は、リリース後テストで記録する
