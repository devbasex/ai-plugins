# development-workflow: Redmine のチケットを、GitHub の Issue と同じ運用で読み書きできるの実装計画（#5418）

受け入れ条件のハッシュ値: #5418=20e63164f931

## 関連リンク

- 要求仕様: [issue-5418-requirements.md](./issue-5418-requirements.md)
  - 課題: https://github.com/devbasex/ai-plugins/issues/5418
  - 受け入れ条件は `5418:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である（取り消し線で変更した条件は、変更後の条件の番号を使う）
- 設計書: [issue-5418-design.md](./issue-5418-design.md)
- 詳細設計書: [issue-5418-design-detail.md](./issue-5418-design-detail.md)
  - 決定の中身: [issue-5418-design-decisions.md](./issue-5418-design-decisions.md)
- モード: `standard`（設定のスキーマと工程の始め方という公開インタフェースに触れ、新設する関数が多いため）

2026-12-08 の設計承認ゲートで、利用者は Redmine への書き込みの承認を外すよう求めた。この計画は、その変更要求に合わせて組み直したものである。前の計画にあった次の 4 単位は、書き込みを承認するための仕組みなので外した（見込みの行数の計 3,220 行）。

| 外した単位 | 見込みの行数 | 外した後の扱い |
| --- | --- | --- |
| 送信待ち | 820 | 作らない。各操作が直接書く（決定 3） |
| 承認 | 880 | 作らない。書き込みごとの承認を求めない（決定 4・5） |
| 送る処理 | 960 | 作らない。書いた後の読み直しと、結果の分からない書き込みの探索は「チケットの読み書き」の単位に残す（決定 10） |
| tickets のコマンド（`connect`・`revoke`・`add`・`pending`・`edit`・`sync`） | 560 | `show`・`search`・`create`・`note`・`status` だけの小さなコマンドに作り直す（Task 6） |

代わりに、直接書くための「チケットの読み書き」（880 行）、本文に記録を書く「本文の NDF のセクション」（420 行）、小さくした「tickets のコマンド」（380 行）を置く。前の計画で承認の単位が持っていた回答の記録のうち、GitHub へ出す前の C5 の承認（決定 16）が使う部分は「公開の承認の回答」（320 行）に分けた。全体の見込みは約 8,580 行から約 7,080 行になる（2026-12-08 の round 22 の指摘で、書き込みのプロジェクトの照合・起票の再送の防止・上書きの報告の運び方・Redmine から得た部分の決め方を足し、作業 4・5・14 の見込みを増やした。round 24 の指摘で、接続先とプロジェクトを承認の証跡で照らす処理と、`url_sha256` の承認の確定の条件を足し、作業 4 の見込みを 760 行から 880 行に増やした）。

外した仕組みに頼っていた Factory と外部のオーガナイザーのレーンからの送信（前のレビューで保留にした 2 件）は、この計画で再評価した。これらの実行は API キーを持たず、送信待ちも無いので、`redmine` のリポジトリでは Redmine の読み書きが要る所で理由を出して止まる。キーを渡すかは受け入れ条件 22 の例外になるので、この計画では実装を予定しない。設計書の「人へ残す判断」で、`ndf relay run` が起動し直した会話・並列開発計画のレーンと合わせて利用者に問う。

## 修正対象

詳細設計書の「モジュールマップ」と、設計書の「設計の結果」の触るファイルから転記する。パスは `plugins/ndf/` からの相対である。関数ごとの仕様は詳細設計書の各節にある。

| ファイル | 変える中身 |
| --- | --- |
| `src/ndf/core/tracker.py`（新設） | 管理先の種類と Redmine の設定を読み、参照の書き方・作業の全体のブランチを判定する（`kind_of`・`redmine_config`・`parse_ref`・`is_work_branch`・`work_branch_name` ほか） |
| `src/ndf/adapters/redmine.py`（新設）・`src/ndf/adapters/http.py` | REST API の呼び出しと応答の変換・キーの保持。`request_json` に制御文字を許す読み取りの指定 `strict_json` を足す |
| `src/ndf/domains/tickets/`（新設。`__init__.py`・`read.py`・`write.py`・`cli.py`・`answers.py`・`publish.py`） | 読み取りとコピー・書き込みと読み直し・`ndf tickets` のサブコマンド・GitHub へ出す前の C5 の承認 |
| `src/ndf/ci_cli.py`・`src/ndf/progress/gate/asking.py`・`answering.py` | 対象のリポジトリを Redmine の照合と同じ `target_repo` で決める。`url_sha256` を変える PR の承認を、`REDMINE_URL` のハッシュが HEAD の値と一致するときだけ確定させる（`check_url_approval`） |
| `src/ndf/core/issue_body.py` | `RedmineBodies`・本文の NDF のセクションの形（`split_body`・`join_body`・`encode_block`・`decode_block`）・`body_store` |
| `src/ndf/adapters/launch_records.py`・`src/ndf/domains/hooks/guards/launch_answer.py` | 公開の承認の質問への回答の記録 |
| `src/ndf/cli.py`・`src/ndf/adapters/run_log.py`・`src/ndf/domains/relay/session_env.py`・`hub.py` | 起動の直後に API キーを取り出し、伏せ字にし、子の環境から外す |
| `src/ndf/progress/command.py`・`run.py`・`records.py`・`issue_values.py`・`invoke.py`・`units_criteria.py`・`progress/plan/idle.py`・`progress/plan/report.py`・`src/ndf/core/refs/__init__.py` | チケットを指す書き方を受け、管理先の部品を通して読み書きする |
| `src/ndf/domains/loop/`・`domains/records/`・`domains/release/`（`acceptance_*`・`record_read.py`）・`domains/materials/cli.py` | 判定の規則は変えず、入力の読み取りと書き込みを管理先の部品に替える。`cleanup_stage.cleanup_tickets` を新設する |
| `src/ndf/domains/crossreview/leftover.py`・`cli.py`・`cli_report.py` | 起票先の Redmine の実装 `RedmineFiling` |
| `src/ndf/domains/backlog/issues_redmine.py`（新設）・`cli.py`・`actions.py`・`reparent.py`・`settle.py`・`tables.py` | 棚卸しの読み書きを Redmine の語で行い、対応先の無い操作の理由を報告に出す |
| `src/ndf/progress/model.py`・`units_guard.py`・`domains/worktree/`（`create.py`・`cli.py`・`merged_decide.py`・`cleanup.py`）・`domains/release/process_pulls.py` | `sprint/` との直接の比較をやめて `is_work_branch` に聞く。`worktree create --ticket --summary` |
| `src/ndf/core/issue_docs.py`・`requirements_decide.py`・`run_trailer_decide.py`・`worker.py` | `redmine#<番号>` を書いて読み、`#<番号>` だけの参照を止める |
| `src/ndf/domains/hooks/guards/tickets_publish.py`（新設）・`domains/crossreview/push.py`・`domains/crossrefactor/local_gate.py`・`final_gate.py`・`domains/docrebuild/gate.py`・`domains/release/assemble.py`・`src/ndf/adapters/git.py` | push・PR の作成と更新・PR のコメントの前に、C5 の承認を公開先と内容の組で照らす。読み替えの設定を公開の操作ごとに 1 回だけ読む（`Git.rewrite_rules`） |
| `contracts/` の設定・表・スキーマ（`project.schema.json` 2 つ・`env.json`・`entrypoints.json`・`ndf-files.json`・`hooks/guards.json`・`tickets.*.schema.json`・`progress.args`・`worktree.args`・`limits/redmine.request.json`・`data/ndf-common-principles.md`）・`docs/contracts/commands.md` | 詳細設計書の「設定と表・手順書」の表のとおり |
| `skills/development-workflow/references/redmine.md`（新設）と各 Skill、`docs/glossary*`（リポジトリの根） | `redmine` の手順の参照 1 本と各 Skill からの 1 行、用語 |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない。数えるコマンドは次のとおりである。

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'
```

## タスク分解

分け方と順番の理由: 種類は機能追加なので、最初に今の振る舞い（`issues.primary` が未設定・`github`・`markdown` のとき）を縛る退行テストを置く。後のタスクは詳細設計書の依存の向き（管理先の判定 → Redmine のアダプター → チケットの読み書き → 本文の NDF のセクション → 工程の各所）の順に積む。各操作は Redmine へ直接書く（決定 3）ので、工程の各所（記録・クローズ・起票・棚卸し）は、読み書きの部品と本文の NDF のセクションができた後に切り替える。工程の各所は互いに触るファイルが重ならないので、共通の部品ができた後は並べて作れる。最後に、要求から棚卸しまでを通すテストで、GitHub の Issue を 1 件も読み書きせず、書き込みのための質問が出ないことを確かめる。どのタスクも、終えた時点で今あるテストがすべて通る。

### Task 1: 今の振る舞いを縛る退行テストを足す

- **対象ファイル:**
  - `plugins/ndf/tests/domains/crossreview/test_crossreview_report.py`
  - `plugins/ndf/tests/core/test_issue_body.py`
- **変更内容:** cross-review の起票の判定と Issue の本文の読み書きを縛るテストを足す。`issues.primary` が未設定・`github`・`markdown` のとき、どちらも今と同じ GitHub の呼び出しになることを縛る。どちらのファイルも転記元の表に無いが、受け入れ条件 23・24 の退行を、今の振る舞いを持つ既存のテストの隣で縛るために足す
- **満たす受け入れ条件:** 5418:23・5418:24
- **進め方:** 今のコードで通るテストを書く（退行テストなので最初から通る）。後のタスクで管理先の分岐を入れても通り続けることを確かめる

### Task 2: 管理先の判定と設定のスキーマを作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/core/tracker.py`
  - `plugins/ndf/tests/core/test_tracker.py`
  - `plugins/ndf/contracts/schemas/ndf-settings/project.schema.json`
  - `plugins/ndf/skills/development-workflow/schemas/project.schema.json`
  - `plugins/ndf/contracts/domains/env.json`
- **変更内容:** 詳細設計書の「Issue の管理先（`core/tracker.py`）」の関数を新設する。設定のスキーマに `issues.redmine`（`url` か `url_sha256` のどちらか 1 つ・`project`・`statuses`・`branch_prefix`）を足す。`env.json` には `REDMINE_API_KEY`（`secret: true`）と、非公開の接続先を置く `REDMINE_URL` を足す
- **満たす受け入れ条件:** 5418:3・5418:24
- **進め方:** 失敗するテスト（設定の欠けの理由・`markdown` を GitHub と同じに扱う・チケットを指す URL の比較・`is_work_branch` の履歴）→ 通す最小の実装 → 整理

### Task 3: Redmine のアダプターを作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/adapters/http.py`
  - `plugins/ndf/src/ndf/adapters/redmine.py`
  - `plugins/ndf/tests/adapters/test_redmine.py`
  - `plugins/ndf/contracts/limits/redmine.request.json`
- **変更内容:** 詳細設計書の「Redmine のアダプター」の節のとおり。`request_json` に `strict_json` を足し、`Client` の読み書きと、401・403・404・422・無応答を原因の分かる `RedmineError` にする変換を作る
- **満たす受け入れ条件:** 5418:1・5418:3・5418:25
- **進め方:** 失敗するテスト（HTTP を差し替え、制御文字を含む応答・状態ごとの停止理由・`on_send` の後の無応答）→ 実装 → 整理。HTTP の差し替えには、`on_send` を呼ぶ trace を出す `TracingTransport` を使う

### Task 4: チケットの読み取りと書き込みを作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/tickets/__init__.py`
  - `plugins/ndf/src/ndf/domains/tickets/read.py`
  - `plugins/ndf/src/ndf/domains/tickets/write.py`
  - `plugins/ndf/tests/domains/tickets/test_write.py`
  - `plugins/ndf/contracts/domains/ndf-files.json`
  - `plugins/ndf/src/ndf/adapters/git.py`
  - `plugins/ndf/src/ndf/ci_cli.py`
  - `plugins/ndf/src/ndf/progress/gate/asking.py`
  - `plugins/ndf/src/ndf/progress/gate/answering.py`
- **変更内容:** 詳細設計書の「チケットの読み書き」の `read.py`・`write.py` の節のとおり。キーの有無で Redmine かコピーかを選ぶ `client_of`（手元の正本の宣言・接続先・プロジェクトを、`approved_target` が GitHub の GraphQL API で求めた承認済みの設定と照らす。承認済みの設定は、ベースブランチの先端の Redmine の設定を入れた PR に、既存のマージの承認の証跡で人の承認があるものに限る。照らすリポジトリは `ci_cli._target_repo` から移した `target_repo` で決める。手元の Git の参照は読まない。`url_sha256` のときは `REDMINE_URL` のハッシュで照らす）・`url_sha256` を変える PR の承認を、`REDMINE_URL` のハッシュが HEAD の値と一致するときだけ確定させる `check_url_approval`（工程の承認ゲートと `ndf ci` の質問と回答から呼ぶ）・`ticket`・`ensure_copies`（工程の開始より後のコピーを使い回す）と、書く前にプロジェクトを照らし、書いた後に読み直す `update_body`・`note`・`set_status`・`set_attrs`・`create` を作る。許可の表は `write.py` に置く。起票と注記には識別子と書き込みの記録を持たせ、結果の分からない 1 件だけを打ち直しのときに探す（`resolve_unknown`）。422・結果不明・読み直しの不一致では下書きを残す。`ndf-files.json` に `tickets-root` を足す
- **満たす受け入れ条件:** 5418:3・5418:11・5418:12・5418:13・5418:16・5418:17・5418:22
- **進め方:** 失敗するテスト → 実装 → 整理。失敗するテストで確かめるのは、キーの無い環境で接続が 0 件、作業ツリーの `url` だけを書き換えると書き換えた先へ接続しない、人の承認の証跡の無いコミットで入った設定ではつながらない、手元の `project` を承認済みと違う値にすると接続しない、`REDMINE_URL` が無いかハッシュが違えば `url_sha256` を変える PR の承認の行を書かない、ほかのプロジェクトのチケットへ書かない、204 で状態が変わらない応答と完了の後に `is_closed` が偽の応答は失敗、状態の変更の理由の注記を打ち直しで 2 件にしない、初回の起票で探索の GET が 0 回、応答を失った起票の打ち直しで 1 件のまま、番号を受け取った後の読み直しの不一致で打ち直しても POST しない、見つからなければ送らずに止まる、422 で値を作らず下書きが残る、許可の表に無い項目をどの経路でも断る、境目の後に別の本文の変更の履歴があれば同じ秒でも上書きが結果に出る、別の利用者のコピーを読まない、の 16 である。ロックは同じプロセスの中で取って確かめ、本物の時間を待たない

### Task 5: 本文の NDF のセクションを作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/core/issue_body.py`
  - `plugins/ndf/src/ndf/domains/tickets/__init__.py`
  - `plugins/ndf/tests/core/test_issue_body.py`
- **変更内容:** 詳細設計書の「本文の保存先（`core/issue_body.py`）」の節のとおり。`RedmineBodies`・`split_body`・`join_body`・`encode_block`・`decode_block`・`id_line`・`with_id_line`・`body_store` を作り、`domains/tickets/__init__.py` に `ticket_io` を足す。`BodyStore` に `read_many` を足し、`write` の戻り値を `Optional[Written]` にする。`rewrite` は `Written` の読み直した本文で確かめ（GET を増やさない）、上書きの報告を `Rewritten.overwritten` で返す。工程の結果まで運ぶのは作業 8・9・11
- **満たす受け入れ条件:** 5418:4
- **進め方:** 失敗するテスト（`## 進行` を差し替えても人が書いた部分が変わらない・目印の境界・CRLF・人の部分を変えた `change` は書かない・書いた後の GET が 1 回だけ・`Rewritten.overwritten` に上書きが入る）→ 実装 → 整理

### Task 6: `ndf tickets` のコマンドを作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/tickets/cli.py`
  - `plugins/ndf/contracts/schemas/io/tickets.args.schema.json`
  - `plugins/ndf/contracts/schemas/io/tickets.result.schema.json`
  - `plugins/ndf/contracts/domains/entrypoints.json`
  - `plugins/ndf/docs/contracts/commands.md`
  - `plugins/ndf/tests/domains/tickets/test_cli.py`
- **変更内容:** `show`・`search`・`create`・`note`・`status` のサブコマンドと、引数と結果の形を作る。`status` は `--key`・`--field`・`--draft`・`--resend` を、`note` は `--draft` を受ける。内容のファイル・下書き・`--field` は、経路の名前を付けて `write.py` へ渡す（許可の表は作業 4 の `write.allowed_fields` が当てる）。`--draft` の下書きの操作の種類と宛先を確かめる。`publish` は Task 14 で足す
- **満たす受け入れ条件:** 5418:7・5418:13・5418:14
- **進め方:** 失敗するテスト（書き込みのサブコマンドが質問を返さずに書く・`--draft` と `--field` で起票できる・表に無い `--field` を断る）→ 実装 → 整理

### Task 7: API キーを保持し、子のプロセスへ渡さない

- **対象ファイル:**
  - `plugins/ndf/src/ndf/cli.py`
  - `plugins/ndf/src/ndf/adapters/run_log.py`
  - `plugins/ndf/src/ndf/domains/relay/session_env.py`
  - `plugins/ndf/src/ndf/domains/relay/hub.py`
  - `plugins/ndf/tests/domains/relay/test_relay_env_key.py`
- **変更内容:** 詳細設計書の「API キーの保持」の節のとおり。起動の直後にキーを取り出して伏せ字の対象に足す。子の環境からキーを外し、spawn の環境ではキーを空文字にする。`ndf relay run` は起動し直す会話にキーを戻さない。テストのファイルは転記元の表に無いが、子の環境の既存のテストの隣で目立つ値のキーを検索するために足す
- **満たす受け入れ条件:** 5418:16・5418:22
- **進め方:** 失敗するテスト（目立つ値のキーが出力・書いたファイル・子の環境と引数に現れない・`ndf relay run` が起動し直す会話の環境にキーが無い）→ 実装 → 整理

### Task 8: 工程の読み書きを管理先の部品に替える

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/command.py`
  - `plugins/ndf/src/ndf/progress/run.py`
  - `plugins/ndf/src/ndf/progress/records.py`
  - `plugins/ndf/src/ndf/progress/issue_values.py`
  - `plugins/ndf/src/ndf/progress/invoke.py`
  - `plugins/ndf/src/ndf/progress/units_criteria.py`
  - `plugins/ndf/src/ndf/progress/plan/idle.py`
  - `plugins/ndf/src/ndf/progress/plan/report.py`
  - `plugins/ndf/src/ndf/core/refs/__init__.py`
  - `plugins/ndf/contracts/schemas/io/progress.args.schema.json`
  - `plugins/ndf/tests/progress/test_run.py`
- **変更内容:** 詳細設計書の「工程の記録と差し込み」の節のとおり。`GitHubBodies()` を直に作る箇所を `body_store(main, tickets.ticket_io)` に、番号の引数の読み取りを `parse_ref` に置き換える。`units_criteria.py` の 2 か所の `GitHubBodies(...).read_many` も `body_store(...).read_many` にする。工程に入るときに工程の開始の時刻を記録し、子を起動する前に `read.ensure_copies(since=<工程の開始>)` でコピーをそろえ、子の環境に `NDF_REDMINE_USER` を入れる。NDF が起動した AI が返した書き込みの案は、結果に載せて前景の会話の AI へ返し、範囲外の起票の手順で書かせる。`rewrite` の `overwritten` を工程の結果の JSON に足す。テストのファイルは転記元の表に無いが、工程の記録の書き直しを今のテストの隣で縛るために足す
- **満たす受け入れ条件:** 5418:1・5418:4・5418:14・5418:17
- **進め方:** 失敗するテスト（チケットを指して始めると題と本文が入力になる・工程に入るたびに本文の `## 進行` が更新され質問が出ない・書けなかった記録を次のコマンドが書き直す・同じ工程で子を何度起動してもコピーの GET が 1 回・上書きが工程の結果に出る）→ 実装 → 整理

### Task 9: 受け入れ条件の確認・完了・クローズを管理先の部品に替える

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/loop/acceptance.py`
  - `plugins/ndf/src/ndf/domains/loop/acceptance_release.py`
  - `plugins/ndf/src/ndf/domains/records/cli.py`
  - `plugins/ndf/src/ndf/domains/records/close_release.py`
  - `plugins/ndf/src/ndf/domains/records/cleanup_stage.py`
  - `plugins/ndf/src/ndf/domains/release/acceptance_prune.py`
  - `plugins/ndf/src/ndf/domains/release/acceptance_record.py`
  - `plugins/ndf/src/ndf/domains/release/record_read.py`
  - `plugins/ndf/src/ndf/domains/materials/cli.py`
  - `plugins/ndf/tests/domains/records/test_close_release.py`
- **変更内容:** 詳細設計書の「受け入れ条件・完了・クローズ」の節のとおり。判定の規則は変えず、読み取りと書き込みだけを替える。`acceptance.py` の `GitHubBodies(...).read_many` は `body_store(...).read_many` にする。クローズは理由の注記を持つ `write.set_status` にし、まとめ用のチケットを閉じた後にだけ元を閉じる。`cleanup_tickets` はコピーと下書きの削除だけを作る（公開の待ちを消す呼び出しは作業 14 が足す）。確認の表とクリーンアップの記録の `rewrite` の `overwritten` を結果に足す。テストのファイルは転記元の表に無いが、クローズの順序を今のテストの隣で縛るために足す
- **満たす受け入れ条件:** 5418:5・5418:6・5418:9
- **進め方:** 失敗するテスト（閉じてよい判定で完了の状態になり、閉じない判定では送らない・まとめ用の 1 行目に元の一覧）→ 実装 → 整理

### Task 10: cross-review と範囲外の起票を Redmine にする

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/crossreview/leftover.py`
  - `plugins/ndf/src/ndf/domains/crossreview/cli.py`
  - `plugins/ndf/src/ndf/domains/crossreview/cli_report.py`
  - `plugins/ndf/tests/domains/crossreview/test_crossreview_leftover_issues.py`
- **変更内容:** 詳細設計書の「起票」の節のとおり。`RedmineFiling` を新設し、`primary_of` が `redmine` を受ける。読み取りは `read.search_all`・`ticket_list`、書き込みは `write.create` だけを使う。起票した本文は `ndf-id` の行の後ろの最後の行を指摘の目印にし、記録の `redmine#<番号>` を `issues` で読めるようにする。PR のコメントへ書き戻すのは `redmine#<番号>` と公開できる理由だけにし、`post`・`edit` の前に `publish_check` を呼ぶ。テストのファイルは転記元の表に無いが、起票の既存のテストの隣で 2 回目の実行で増えないことを縛るために足す
- **満たす受け入れ条件:** 5418:7・5418:8
- **進め方:** 失敗するテスト（重複が無ければ 1 件・あれば由来の注記・2 回目で増えない・別の worktree からの 2 回目でも増えない・失敗の理由が記録に残る・記録に URL が残らない）→ 実装 → 整理

### Task 11: 棚卸しを Redmine にする

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/backlog/issues_redmine.py`
  - `plugins/ndf/src/ndf/domains/backlog/cli.py`
  - `plugins/ndf/src/ndf/domains/backlog/actions.py`
  - `plugins/ndf/src/ndf/domains/backlog/reparent.py`
  - `plugins/ndf/src/ndf/domains/backlog/settle.py`
  - `plugins/ndf/src/ndf/domains/backlog/tables.py`
  - `plugins/ndf/tests/domains/backlog/test_issues_redmine.py`
- **変更内容:** 詳細設計書の「棚卸し」の節のとおり。開いているチケットを全ページ読み、本文の訂正は `edit_body` で本文に反映し、対応先の無い操作の理由を報告に出す。読み取りは `read.ticket_list`・`version_list`、書き込みは `write.py` の関数だけを使う。対象バージョンは ID と所有するプロジェクトで持ち、名前を 1 つに決められなければ変えない
- **満たす受け入れ条件:** 5418:10
- **進め方:** 失敗するテスト（1 回の応答の上限を超える件数を全件読む・本文の訂正で NDF のセクションが変わらない・行わなかった操作が報告に出る）→ 実装 → 整理

### Task 12: 作業の全体のブランチを設定の接頭辞で作り、`sprint/` と同じに扱う

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/worktree/create.py`
  - `plugins/ndf/src/ndf/domains/worktree/cli.py`
  - `plugins/ndf/contracts/schemas/io/worktree.args.schema.json`
  - `plugins/ndf/src/ndf/progress/model.py`
  - `plugins/ndf/src/ndf/progress/units_guard.py`
  - `plugins/ndf/src/ndf/domains/worktree/merged_decide.py`
  - `plugins/ndf/src/ndf/domains/worktree/cleanup.py`
  - `plugins/ndf/src/ndf/domains/release/process_pulls.py`
  - `plugins/ndf/tests/domains/worktree/test_worktree_cli.py`
- **変更内容:** 詳細設計書の「ブランチの判定と作業場所の用意」の節のとおり。`worktree create --ticket --summary` を足し、`startswith(sprint)` の箇所を `is_work_branch` に置き換える。テストのファイルは転記元の表に無いが、作業場所の用意の既存のテストの隣で名前の形を縛るために足す
- **満たす受け入れ条件:** 5418:19・5418:20
- **進め方:** 失敗するテスト（`<branch_prefix><番号>-<要約>` になる・旧接頭辞の PR も工程の PR と判定される）→ 実装 → 整理

### Task 13: 公開の承認の質問と回答の記録を作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/tickets/answers.py`
  - `plugins/ndf/src/ndf/adapters/launch_records.py`
  - `plugins/ndf/src/ndf/domains/hooks/guards/launch_answer.py`
  - `plugins/ndf/tests/domains/tickets/test_answers.py`
- **変更内容:** 詳細設計書の「公開の承認の回答の記録」の節のとおり。`answers.py`（署名・質問の記録・回答の照合・端末の確認・秘密の形の検査）を作り、`launch-answer` の hook が公開の承認の質問への回答を署名つきで記録するようにする。起動の承認の回答の行と記録の仕方は変えない
- **満たす受け入れ条件:** 5418:21
- **進め方:** 失敗するテスト（公開の承認の質問への回答が署名つきで記録される・起動の承認は今のとおり・4 つの環境変数のどれかがある会話では記録しない・署名の合わない行は承認にならない）→ 実装 → 整理

### Task 14: GitHub に書く参照を `redmine#<番号>` にし、公開の前に確かめる

- **対象ファイル:**
  - `plugins/ndf/src/ndf/core/issue_docs.py`
  - `plugins/ndf/src/ndf/core/requirements_decide.py`
  - `plugins/ndf/src/ndf/core/run_trailer_decide.py`
  - `plugins/ndf/src/ndf/core/worker.py`
  - `plugins/ndf/tests/core/test_issue_docs.py`
  - `plugins/ndf/src/ndf/domains/tickets/publish.py`
  - `plugins/ndf/src/ndf/domains/tickets/cli.py`
  - `plugins/ndf/src/ndf/domains/hooks/guards/tickets_publish.py`
  - `plugins/ndf/contracts/hooks/guards.json`
  - `plugins/ndf/src/ndf/domains/crossreview/push.py`
  - `plugins/ndf/src/ndf/domains/crossrefactor/local_gate.py`
  - `plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py`
  - `plugins/ndf/src/ndf/domains/docrebuild/gate.py`
  - `plugins/ndf/src/ndf/domains/release/assemble.py`
  - `plugins/ndf/src/ndf/domains/records/cleanup_stage.py`
  - `plugins/ndf/src/ndf/adapters/git.py`
  - `plugins/ndf/tests/domains/tickets/test_publish.py`
- **変更内容:** 詳細設計書の「GitHub に書く参照」の節のとおり。`ticket_ref_hits` を新設し、`#<番号>` だけの参照と closing keywords の形を止める。C5 の承認（決定 16）の公開の待ち・`ndf tickets publish`・Redmine から得た部分の決め方（`redmine_marks`・`redmine_parts`。新しいコミットの 1 つずつを照らす）・照合（`publish_check`）・シェルツールの公開を止める hook `tickets-publish`・NDF 自身が push する 5 つのファイルの push の直前の照合・`--run` による再開を作る。読み替えの設定とリモートの名前は公開の操作ごとに 1 回だけ読む（`adapters/git.py` に `Git.rewrite_rules` を足す）。回答の記録（hook と `answer_row`）は作業 13 で作ったものを使い、この作業では変えない。作業 9 の `cleanup_tickets` に、残った公開の待ちを消す `publish.drop_branch_waits` の呼び出しを足す（`cleanup_stage.py`）。テストのファイルのうち `test_issue_docs.py` は転記元の表に無いが、参照の読み書きの既存のテストの隣で縛るために足す
- **満たす受け入れ条件:** 5418:21
- **進め方:** 失敗するテスト → 実装 → 整理。失敗するテストの観点は、詳細設計書の「GitHub に書く参照」の単体テストの観点の表にある（題だけに `#<番号>` がある PR の作成と更新も止まる・承認の前の push と PR のコメントが止まる・リポジトリ A 向けの承認でリポジトリ B への push が止まる・キーの無いプロセスの push は `--run` で出る・途中のコミットで足して後で消した題で止まる・コードだけの push は承認なしで出る など）

### Task 15: 手順書・共通原則・用語を書く

- **対象ファイル:**
  - `plugins/ndf/skills/development-workflow/references/redmine.md`
  - `plugins/ndf/skills/development-workflow/SKILL.md`
  - `plugins/ndf/skills/out-of-scope/SKILL.md`
  - `plugins/ndf/skills/requirements-design/SKILL.md`
  - `plugins/ndf/skills/backlog-refinement/SKILL.md`
  - `plugins/ndf/skills/progress-tracking/SKILL.md`
  - `plugins/ndf/skills/retrospective/SKILL.md`
  - `plugins/ndf/skills/worktree/SKILL.md`
  - `plugins/ndf/contracts/data/ndf-common-principles.md`
  - `docs/glossary/glossary.json`
  - `docs/glossary.md`
  - `docs/glossary/ndf-workflow.md`
- **変更内容:** `redmine` の手順の参照 1 本と各 Skill からの 1 行を書く。キーを入れて起動した会話で工程を進めることと、`ndf relay run`・並列開発計画のレーン・Factory では工程を通せないことを書く。共通原則の C8 の行を決定 6 の文に改め、用語を足す。承認ゲートの定義は変えない。`url_sha256` を変える PR では、承認ゲートの質問（会話の中だけに出す）に `REDMINE_URL` の値を載せることと、ハッシュが PR の値と違えば承認ゲートが止まること（作業 4 の `check_url_approval`）を、`redmine` の手順の参照に書く
- **満たす受け入れ条件:** 5418:15・5418:18
- **進め方:** 文書なのでテスト駆動にしない。書いたコマンドは打って結果を確かめ、承認ゲートの定義が 2 つのままであることを既存の検査で確かめる

### Task 16: 要求から棚卸しまでを通して確かめる

- **対象ファイル:**
  - `plugins/ndf/tests/domains/tickets/test_workflow.py`
- **変更内容:** Redmine の応答を差し替え、要求・記録・完了・クローズ・起票・棚卸しを通す。GitHub の Issue の作成・読み取り・書き換えが 0 件であること、書き込みのための質問が 1 件も出ないことを確かめる。チケット番号と同じ番号の GitHub の Issue と PR を読まないことも確かめる
- **満たす受け入れ条件:** 5418:2・5418:14・5418:23
- **進め方:** 通しのテストを書き、落ちたらその箇所のタスクの側を直す

## レビューの単位

分け方の理由: 課題は 1 つだが、見込みの差分は全体で約 7,080 行あり、上限の 1,000 行を超えるので、タスクの依存の向きで分ける。共通の部品（管理先の判定 → アダプター → チケットの読み書き → 本文の NDF のセクション・コマンド）を先に、それを使う工程の各所を後にする。工程の各所（記録・クローズ・起票・棚卸し・ブランチ・参照）は触るファイルが重ならないので、共通の部品の後に並べて流せる。手順書は、書く対象のコマンドとブランチの扱いができた後にする。目安の 400 行を超える単位は、アダプター・チケットの読み書き・棚卸し・GitHub への参照のように、1 つの部品の振る舞いを 1 か所のテストで縛るために分けない方がよいものである。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 退行テストと管理先の判定 | Task 1・2 | 5418:3・5418:23・5418:24 | 560 | 1 | 無し | 1 |  |
| Redmine のアダプター | Task 3 | 5418:1・5418:3・5418:25 | 600 | 2 | 退行テストと管理先の判定（アダプターが管理先の判定の型（RedmineConfig・Ticket・Note）を使う） | 2 |  |
| チケットの読み書き | Task 4 | 5418:3・5418:11・5418:12・5418:13・5418:16・5418:17・5418:22 | 880 | 3 | Redmine のアダプター（読み取りと書き込みがアダプターの Client と応答の変換を使う） | 4 |  |
| 本文の NDF のセクション | Task 5 | 5418:4 | 420 | 4 | チケットの読み書き（RedmineBodies が read.ticket と write.update_body を TicketIO として使う） | 6 |  |
| tickets のコマンド | Task 6 | 5418:7・5418:13・5418:14 | 380 | 4 | チケットの読み書き（サブコマンドが read.py と write.py を呼ぶ） | 7 |  |
| API キーの保持 | Task 7 | 5418:16・5418:22 | 220 | 3 | Redmine のアダプター（起動の直後にアダプターの take_key でキーを取り出す） | 5 |  |
| 工程の読み書き | Task 8 | 5418:1・5418:4・5418:14・5418:17 | 480 | 5 | 本文の NDF のセクション（進捗記録を body_store で本文の NDF のセクションに書く） | 9 |  |
| 完了とクローズ | Task 9 | 5418:5・5418:6・5418:9 | 400 | 5 | 本文の NDF のセクション（確認の表とクリーンアップの記録を body_store で書き、クローズを write.set_status で送る） | 10 |  |
| 起票 | Task 10 | 5418:7・5418:8 | 380 | 7 | チケットの読み書き（起票を write.create で送り、重複の探索に read.search_all を使う）、GitHub への参照（PR のコメントへの書き戻しの前に publish_check を呼ぶ） | 13 |  |
| 棚卸し | Task 11 | 5418:10 | 600 | 5 | 本文の NDF のセクション（本文の訂正を BodyLocks と split_body を使って書き、一覧を read.py で読む） | 11 |  |
| ブランチ | Task 12 | 5418:19・5418:20 | 380 | 2 | 退行テストと管理先の判定（is_work_branch と work_branch_name を使う） | 3 |  |
| 公開の承認の回答 | Task 13 | 5418:21 | 320 | 4 | チケットの読み書き（質問と回答の保存先に TicketsContext を使う） | 8 |  |
| GitHub への参照 | Task 14 | 5418:21 | 800 | 6 | 公開の承認の回答（C5 の承認の質問と回答の照合に answers.py を使う）、tickets のコマンド（ndf tickets publish を同じ cli.py に足す）、完了とクローズ（後片付けの cleanup_tickets（作業 9 が作る）に、残った公開の待ちを消す publish.drop_branch_waits の呼び出しを足す） | 12 |  |
| 手順書 | Task 15 | 5418:15・5418:18 | 420 | 7 | tickets のコマンド（手順書が ndf tickets のサブコマンドを書く）、ブランチ（手順書が worktree create --ticket --summary を書く）、GitHub への参照（手順書が ndf tickets publish と公開の前の確かめを書く） | 14 |  |
| 通しの確かめ | Task 16 | 5418:2・5418:14・5418:23 | 240 | 8 | API キーの保持（通しのテストがこの単位の振る舞いを通る）、工程の読み書き（通しのテストがこの単位の振る舞いを通る）、完了とクローズ（通しのテストがこの単位の振る舞いを通る）、起票（通しのテストがこの単位の振る舞いを通る）、棚卸し（通しのテストがこの単位の振る舞いを通る）、ブランチ（通しのテストがこの単位の振る舞いを通る）、GitHub への参照（通しのテストがこの単位の振る舞いを通る） | 15 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 退行テストと管理先の判定 | 退行テストと管理先の判定: 無し | 無し |
| 2 | Redmine のアダプター、ブランチ | Redmine のアダプター: ブランチ<br>ブランチ: Redmine のアダプター、チケットの読み書き、本文の NDF のセクション、tickets のコマンド、API キーの保持、工程の読み書き、完了とクローズ、起票、棚卸し、公開の承認の回答、GitHub への参照 | 退行テストと管理先の判定 → Redmine のアダプター: アダプターが管理先の判定の型（RedmineConfig・Ticket・Note）を使う<br>退行テストと管理先の判定 → ブランチ: is_work_branch と work_branch_name を使う |
| 3 | チケットの読み書き、API キーの保持 | チケットの読み書き: API キーの保持、ブランチ<br>API キーの保持: チケットの読み書き、本文の NDF のセクション、tickets のコマンド、工程の読み書き、完了とクローズ、起票、棚卸し、ブランチ、公開の承認の回答、GitHub への参照、手順書 | Redmine のアダプター → チケットの読み書き: 読み取りと書き込みがアダプターの Client と応答の変換を使う<br>Redmine のアダプター → API キーの保持: 起動の直後にアダプターの take_key でキーを取り出す |
| 4 | 本文の NDF のセクション、tickets のコマンド、公開の承認の回答 | 本文の NDF のセクション: tickets のコマンド、API キーの保持、ブランチ、公開の承認の回答<br>tickets のコマンド: 本文の NDF のセクション、API キーの保持、工程の読み書き、完了とクローズ、棚卸し、ブランチ、公開の承認の回答<br>公開の承認の回答: 本文の NDF のセクション、tickets のコマンド、API キーの保持、工程の読み書き、完了とクローズ、棚卸し、ブランチ | チケットの読み書き → 本文の NDF のセクション: RedmineBodies が read.ticket と write.update_body を TicketIO として使う<br>チケットの読み書き → tickets のコマンド: サブコマンドが read.py と write.py を呼ぶ<br>チケットの読み書き → 公開の承認の回答: 質問と回答の保存先に TicketsContext を使う |
| 5 | 工程の読み書き、完了とクローズ、棚卸し | 工程の読み書き: tickets のコマンド、API キーの保持、完了とクローズ、起票、棚卸し、ブランチ、公開の承認の回答、GitHub への参照、手順書<br>完了とクローズ: tickets のコマンド、API キーの保持、工程の読み書き、棚卸し、ブランチ、公開の承認の回答<br>棚卸し: tickets のコマンド、API キーの保持、工程の読み書き、完了とクローズ、起票、ブランチ、公開の承認の回答、GitHub への参照、手順書 | 本文の NDF のセクション → 工程の読み書き: 進捗記録を body_store で本文の NDF のセクションに書く<br>本文の NDF のセクション → 完了とクローズ: 確認の表とクリーンアップの記録を body_store で書き、クローズを write.set_status で送る<br>本文の NDF のセクション → 棚卸し: 本文の訂正を BodyLocks と split_body を使って書き、一覧を read.py で読む |
| 6 | GitHub への参照 | GitHub への参照: API キーの保持、工程の読み書き、棚卸し、ブランチ | 公開の承認の回答 → GitHub への参照: C5 の承認の質問と回答の照合に answers.py を使う<br>tickets のコマンド → GitHub への参照: ndf tickets publish を同じ cli.py に足す<br>完了とクローズ → GitHub への参照: 後片付けの cleanup_tickets（作業 9 が作る）に、残った公開の待ちを消す publish.drop_branch_waits の呼び出しを足す |
| 7 | 起票、手順書 | 起票: API キーの保持、工程の読み書き、棚卸し、ブランチ、手順書<br>手順書: API キーの保持、工程の読み書き、起票、棚卸し、通しの確かめ | チケットの読み書き → 起票: 起票を write.create で送り、重複の探索に read.search_all を使う<br>GitHub への参照 → 起票: PR のコメントへの書き戻しの前に publish_check を呼ぶ<br>tickets のコマンド → 手順書: 手順書が ndf tickets のサブコマンドを書く<br>ブランチ → 手順書: 手順書が worktree create --ticket --summary を書く<br>GitHub への参照 → 手順書: 手順書が ndf tickets publish と公開の前の確かめを書く |
| 8 | 通しの確かめ | 通しの確かめ: 手順書 | API キーの保持 → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>工程の読み書き → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>完了とクローズ → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>起票 → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>棚卸し → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>ブランチ → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>GitHub への参照 → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触る既存のファイルで大きいのは `progress/run.py`（1,000 行・テスト 63 件）、`core/worker.py`（989 行）、`progress/command.py`（985 行・テスト 86 件）、`domains/crossreview/cli.py`（949 行）、`progress/invoke.py`（940 行・テスト 67 件）。どれも変えるのは `GitHubBodies()` の生成・番号の読み取り・ブランチの比較の置き換えか、関数 1 つの追加である。同じファイルを触るタスクは、`tests/core/test_issue_body.py`（Task 1・5）、`domains/tickets/__init__.py`（Task 4・5）、`domains/tickets/cli.py`（Task 6・14）を除いて 16 のうち 1 つだけで、集中していない。重なる 3 つは、どれも後のタスクが前のタスクの完了を待つ依存の向きにあり、同時には触らない。新しい処理は新設のモジュール（`core/tracker.py`・`adapters/redmine.py`・`domains/tickets/`）に置くので、大きいファイルの上へは積まない |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `RedmineFiling`（`domains/crossreview/leftover.py`）と `domains/backlog/issues_redmine.py` の検索と起票、`domains/records/cleanup_stage.py` の後片付け | 起票・棚卸し・クローズの 3 つの単位が、それぞれ `write.py` の呼び出しとチケットの検索を書く。単位をまたいで同じ形の処理が重複していないかを見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 共通の部品の単位（チケットの読み書き・本文の NDF のセクション）のインターフェースが、後の工程の各所の単位で足りないと分かる | 後の単位で足りない引数や関数が見つかったら、その単位の中で共通の部品へ足し、足した理由をその単位の PR に書く。シグネチャを変える場合は詳細設計書に照らし、設計と食い違うなら止めて判断を求める |
| 見込みの行数が外れ、1 つの単位が 1,000 行を超える | 実装の途中で超えると分かったら、承認した分け方は変えずに報告し、扱いを判断してもらう（承認の後に分け方を直すには承認を取り直す） |
| 設計の承認で、キーを渡すプロセスの範囲（設計書の「人へ残す判断」）が変わる | 渡すと決まったら、その経路の設計と単位を足す計画を作り直す。この計画の単位は、キーを渡さない前提で単独に完結する |

## 完了の定義

- [ ] 受け入れ条件（5418:1〜5418:25）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 範囲のテストが単位ごとに通り、スプリントの終わりに全体のテストが通る（受け入れ条件 23）
  - 範囲のテストのコマンドは次のとおりである

    ```bash
    uv run --frozen --project plugins/ndf pytest -c plugins/ndf/pyproject.toml --rootdir plugins/ndf <変更した範囲のテスト> -q
    ```

- [ ] テストが実際の Redmine のサーバーに接続しない（受け入れ条件 25）
