# development-workflow: Redmine のチケットを、GitHub の Issue と同じ運用で読み書きできる — 実装計画（#5418）

受け入れ条件のハッシュ値: #5418=7829045edcab

## 関連リンク

- 要求仕様: [requirements.md](requirements.md)
  - 課題: https://github.com/devbasex/ai-plugins/issues/5418
  - 受け入れ条件は `5418:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である（取り消し線で変更した条件は、変更後の条件の番号を使う）
- 設計書: [design.md](design.md)
- 詳細設計書: [design-detail.md](design-detail.md)
  - 決定の中身: [design-decisions.md](design-decisions.md)
- モード: `standard`（設定のスキーマと工程の始め方という公開インタフェースに触れ、新設する関数が多いため）

2026-12-08 の設計承認ゲートで、利用者は Redmine への書き込みの承認を外し、GitHub の Issue の運用を超える制約を掛けないよう求めた。この計画は、その変更要求に合わせて組み直したものである。前の計画（15 単位・見込みの計 7,080 行）から、GitHub の運用に無い仕組みの単位と処理を外した。

| 外したもの | 前の計画での位置 | 外した後の扱い |
| --- | --- | --- |
| 書き込みを溜める仕組み・書き込みの承認・溜めた書き込みを送る処理・`ndf tickets` の `connect`・`revoke`・`add`・`pending`・`sync` | 変更要求の前の計画の 4 単位（計 3,220 行） | 作らない。各操作が直接書く（決定 3・4）。`ndf tickets` は `show`・`search`・`create`・`note`・`edit`・`status` だけにする（2026-12-09 のレビューで、棚卸しが全件を本文つきで読むための `list` と、親子を結ぶための `parent` を足した）。`edit` は、溜めた書き込みを直す前の計画の `edit` とは別のもので、`gh issue edit --body` に当たる本文の訂正である（設計書の「コマンド」） |
| 公開の承認の回答（署名つきの回答の記録） | 単位「公開の承認の回答」（320 行） | 作らない。GitHub へ出す前の C5 の質問を設けない（決定 16） |
| 公開の照合（公開の待ち・`ndf tickets publish`・hook `tickets-publish`・NDF 自身の push の前の照合） | 単位「GitHub への参照」（800 行）の大半 | 作らない。単位「GitHub への参照」は、参照の形（`redmine#<番号>`）を書く所と読む所の切り替えと `#<番号>` の検査だけにした（その後のレビューで `pr.json`・`Refs` の行の読み書き・検査を呼ぶ場所を足し、340 行） |
| キーを送る前に GitHub から承認済みの設定を読む照合（`approved_target`・`target_repo`）と `url_sha256`（`check_url_approval`） | 単位「チケットの読み書き」（880 行）の一部 | 作らない。キーの送り先は環境変数 `REDMINE_URL` にし、設定の `url` とは手元で比べるだけにする（決定 5） |
| 書き込みの前にチケットのプロジェクトを照らす処理（`check_project`）・コピーの利用者ごとの分けと 24 時間の期限・ブランチの接頭辞の履歴（`prefix_history`） | 単位「チケットの読み書き」「退行テストと管理先の判定」の一部 | 作らない。GitHub の Issue に無い区別で、C8 の文を変えたので要らない（決定 6）。接頭辞の履歴はリリース処理の今の版ごとの読み取りだけで見る |

この計画は 15 単位・見込みの計 5,390 行である。

2026-12-09 に、利用者は手順書の書き方を変えるよう求めた（決定 17）。手順書ごとに `github` と `redmine` の分岐を書き足すのをやめる。手順は課題管理ツールを抽象化した語で書き、ツールごとの事情を 1 つの参照文書にまとめる。これに合わせて、前の単位「手順書」を次の 2 つの単位に分けた。

| 単位 | タスクと見込み | 中身 |
| --- | --- | --- |
| 前の単位「手順書」（分ける前） | Task 14・360 行 | `references/redmine.md` と各 Skill への `redmine` の分岐 |
| 単位「参照文書」 | Task 14・230 行 | 課題管理ツールごとの事情の参照文書・共通原則・用語 |
| 単位「手順の抽象化」 | Task 17・260 行 | 各手順書の GitHub 固有の書き方を、抽象化した語と参照文書のセクションへ寄せる |

worker の作業の定義の `summary` に足す文も、`redmine` の分岐でなく参照文書のセクションを指す文にした（Task 8）。

外した仕組みに頼っていた Factory と外部のオーガナイザーのレーンからの送信（前のレビューで保留にした 2 件）は、この計画で確かめ直した。これらの実行は API キーを持たない。書き込みを溜めてキーを持つ会話へ渡す経路も無くなった。そのため `redmine` のリポジトリでは、Redmine の読み書きが要る所で理由を出して止まる。キーの扱い（環境変数から読み、出力・ログ・子のプロセスに出さない）は変えない。キーを渡すかは受け入れ条件 22 の例外になるので、この計画では実装を予定しない。設計書の「人へ残す判断」で、`ndf relay run` が起動した会話（最初の会話を含む）・並列開発計画のレーンと合わせて利用者に問う。

## 修正対象

詳細設計書の「モジュールマップ」と、設計書の「設計の結果」の触るファイルから転記する。パスは `plugins/ndf/` からの相対である。関数ごとの仕様は詳細設計書の各節にある。

| ファイル | 変える中身 |
| --- | --- |
| `src/ndf/core/tracker.py`（新設） | 管理先の種類と Redmine の設定を読み、参照の書き方・作業の全体のブランチを判定する（`kind_of`・`redmine_config`・`parse_ref`・`is_work_branch`・`work_branch_name` ほか） |
| `src/ndf/adapters/redmine.py`（新設）・`src/ndf/adapters/http.py` | REST API の呼び出しと応答の変換・キーの保持。`request_json` に制御文字を許す読み取りの指定 `strict_json` を足す |
| `src/ndf/domains/tickets/`（新設。`__init__.py`・`read.py`・`write.py`・`cli.py`） | 読み取りとコピー・書き込みと読み直し・`ndf tickets` のサブコマンド |
| `src/ndf/core/issue_body.py` | `RedmineBodies`・本文の NDF のセクションの形（`split_body`・`join_body`・`encode_block`・`decode_block`）・`body_store` |
| `src/ndf/cli.py`・`src/ndf/adapters/run_log.py`・`src/ndf/domains/relay/session_env.py`・`hub.py` | 起動の直後に API キーを取り出し、伏せ字にし、子の環境から外す |
| `src/ndf/progress/command.py`・`run.py`・`records.py`・`issue_values.py`・`invoke.py`・`units_criteria.py`・`progress/plan/idle.py`・`progress/plan/report.py`・`src/ndf/core/refs/__init__.py`・`src/ndf/core/plan/cli.py` | チケットを指す書き方を受け、管理先の部品を通して読み書きする |
| `src/ndf/progress/tickets_port.py`（新設）・`src/ndf/domains/tickets/progress_port.py`（新設）・`src/ndf/__main__.py` | progress は domains を読めないので、progress が使うチケットの読み書きの口（Protocol `Tickets`）を progress に置き、一番上のエントリポイントが実装を差し込む |
| `src/ndf/domains/loop/`・`domains/records/`・`domains/release/`（`acceptance_*`（新設の `acceptance_ensure.py` を含む）・`record_read.py`・`record.py`・`record_unversioned.py`・`cli.py`・`land.py`）・`domains/materials/cli.py` | 判定の規則は変えず、入力の読み取りと書き込みを管理先の部品に替える。`cleanup_stage.cleanup_tickets` を新設する |
| `src/ndf/domains/crossreview/leftover.py`・`cli.py`・`cli_report.py` | 起票先の Redmine の実装 `RedmineFiling`。PR のコメントへは `redmine#<番号>` と公開できる理由だけを書き戻す |
| `src/ndf/domains/backlog/issues_redmine.py`（新設）・`cli.py`・`actions.py`・`reparent.py`・`settle.py`・`tables.py` | 棚卸しの読み書きを Redmine の語で行い、対応先の無い操作の理由を報告に出す |
| `src/ndf/progress/model.py`・`units_guard.py`・`domains/worktree/`（`create.py`・`cli.py`・`merged_decide.py`・`cleanup.py`）・`domains/release/process_pulls.py` | `sprint/` との直接の比較をやめて `is_work_branch` に聞く。`worktree create --ticket --summary` |
| `src/ndf/core/issue_docs.py`・`requirements_decide.py`・`run_trailer_decide.py`・`worker.py`・`src/ndf/domains/records/requirements_cmd.py`・`contracts/templates/pr.json`・`params.json`・`contracts/schemas/io/worker.args.schema.json` | `redmine#<番号>` を書いて読み（`Refs` の行を書く所と読む所の両方）、`#<番号>` だけの参照を止める。PR の題と本文をチケットの原文から作らない |
| `contracts/` の設定・表・スキーマ（`project.schema.json` 2 つ・`env.json`・`entrypoints.json`・`ndf-files.json`・`tickets.*.schema.json`・`progress.args`・`worktree.args`・`limits/redmine.request.json`・`data/ndf-common-principles.md`）・`docs/contracts/commands.md` | 詳細設計書の「設定と表・手順書」の表のとおり |
| `skills/development-workflow/references/issue-trackers.md`（新設）、`docs/glossary*`（リポジトリの根） | 課題管理ツールごとの事情の参照文書（目次は設計書の「手順と課題管理ツールごとの事情」）、用語 |
| 各 Skill の本文と references（詳細設計書の「設定と表・手順書」の 2 つ目の表の 17 ファイル） | GitHub 固有の書き方を、課題管理ツールを抽象化した語と参照文書のセクションへ寄せる。`redmine` の分岐を書かない |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない。数えるコマンドは次のとおりである。

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'
```

## タスク分解

分け方と順番の理由: 種類は機能追加なので、最初に今の振る舞い（`issues.primary` が未設定・`github`・`markdown` のとき）を縛る退行テストを置く。後のタスクは、詳細設計書の依存の向きの順に積む。向きは、管理先の判定と本文のまとまりの形 → Redmine のアダプター → チケットの読み書き → 本文の NDF のセクション → 工程の各所である。本文のまとまりの形（Task 16）は、HTTP を読まない純粋な関数である。チケットの読み書き（Task 4）が注記を包むのに使うので、その前に置く。各操作は Redmine へ直接書く（決定 3）ので、工程の各所（記録・クローズ・起票・棚卸し）は、読み書きの部品と本文の NDF のセクションができた後に切り替える。工程の各所は互いに触るファイルが重ならないので、共通の部品ができた後は並べて作れる。最後に、要求から棚卸しまでを通すテストで、GitHub の Issue を 1 件も読み書きせず、書き込みのための質問が出ないことを確かめる。どのタスクも、終えた時点で今あるテストがすべて通る。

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
- **変更内容:** 詳細設計書の「Issue の管理先（`core/tracker.py`）」の関数を新設する。設定のスキーマに `issues.redmine`（`url`（任意）・`project`・`statuses`・`branch_prefix`）を足す。`env.json` には `REDMINE_API_KEY`（`secret: true`）と、キーの送り先を置く `REDMINE_URL` を足す。`redmine_config` は設定の `url`（任意）と `REDMINE_URL` を別の項目として持つ
- **満たす受け入れ条件:** 5418:3・5418:24
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストで確かめること:
  - 設定の欠けの理由
  - `url` と `REDMINE_URL` を別に持つ
  - `url` の無い設定を読める
  - `markdown` を GitHub と同じに扱う
  - チケットを指す URL の比較
  - `is_work_branch`

### Task 16: 本文のまとまりの形を作る（純粋な関数）

- **対象ファイル:**
  - `plugins/ndf/src/ndf/core/issue_body.py`
  - `plugins/ndf/tests/core/test_issue_body.py`
- **変更内容:**
  - 詳細設計書の「本文の保存先（`core/issue_body.py`）」のうち、HTTP も Redmine も読まない純粋な関数を作る。`encode_block`・`decode_block`・`id_line`・`with_id_line`・`split_body`・`join_body` である
  - 次の 3 つが使うので、Task 4 より前に置く
    - Task 4 の `write.py`（注記を NDF のまとまりで包み `ndf-id` の行を足す）
    - Task 6 の `_show`（`split_body`）
    - Task 10 の `write.create` の `keep_last`（`with_id_line`）
  - 番号は後から足したので 16 だが、Task 2 の後に流す
- **満たす受け入れ条件:** 5418:4
- **進め方:** 失敗するテスト → 実装 → 整理。失敗するテストで確かめること:
  - 書いて読むと元の種類と中身に戻る
  - 中身の `</pre>`・`&`・目印と同じ行・CRLF
  - 乱数か種類の違う目印で読まない
  - まとまりの後ろの人の追記が `after` に入る
  - `keep_last` の行の前に `ndf-id` の行が入る

### Task 3: Redmine のアダプターを作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/adapters/http.py`
  - `plugins/ndf/src/ndf/adapters/redmine.py`
  - `plugins/ndf/tests/adapters/test_redmine.py`
  - `plugins/ndf/contracts/limits/redmine.request.json`
- **変更内容:** 詳細設計書の「Redmine のアダプター」のセクションのとおり。`request_json` に `strict_json` を足し、`Client` の読み書きと、401・403・404・422・無応答を原因の分かる `RedmineError` にする変換を作る
- **満たす受け入れ条件:** 5418:1・5418:3・5418:25
- **進め方:** 失敗するテスト（HTTP を差し替え、制御文字を含む応答・状態ごとの停止理由・`on_send` の後の無応答）→ 実装 → 整理。HTTP の差し替えには、`on_send` を呼ぶ trace を出す `TracingTransport` を使う

### Task 4: チケットの読み取りと書き込みを作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/tickets/__init__.py`
  - `plugins/ndf/src/ndf/domains/tickets/read.py`
  - `plugins/ndf/src/ndf/domains/tickets/write.py`
  - `plugins/ndf/tests/domains/tickets/test_write.py`
  - `plugins/ndf/contracts/domains/ndf-files.json`
- **変更内容:**
  - 詳細設計書の「チケットの読み書き」の `read.py`・`write.py` のセクションのとおりに、次の関数を作る
    - `client_of`: キーの有無で Redmine かコピーかを選ぶ。キーの送り先は `REDMINE_URL` である。会話を始めたディレクトリは `CLAUDE_PROJECT_DIR` に頼らない。次のどれかに当たれば送らずに止まる
      - `REDMINE_URL` が無い
      - `REDMINE_URL` が設定の `url` と違う
      - 検査の範囲のどれかの設定が、接続を変える変数（`REDMINE_URL` とプロキシと TLS の CA の変数）を定義している。設定は `.claude/settings*.json` の `env` か、`.codex/config.toml` の `shell_environment_policy.set` である。検査の範囲は、メインディレクトリ・このリポジトリのすべての作業ツリー・今の作業ツリーの下と、作業ディレクトリから上の各ディレクトリである
    - `ticket`
    - `ensure_copies`: 工程の開始より後のコピーを使い回す
    - `closed_states`: `issues/` の文書の片付けのための開閉を、番号をまとめた一覧の照会で読む。コピーを使わない
    - 書いた後に読み直す `update_body`・`edit_human`・`note`・`set_status`・`set_attrs`・`create`
  - 許可の表は `write.py` に置く
  - 起票と注記には識別子と書き込みの記録を持たせる。結果の分からない 1 件だけを、打ち直しのときに探す（`resolve_unknown`）
  - 起票と注記（理由の注記を含む）は、反映済みにならずに止まるすべての場合で下書きを残す。当たる場合は、接続の失敗・401・403・404・422・5xx・無応答・結果不明・読み直しの不一致・キーや `REDMINE_URL` が無い、である
  - `ndf-files.json` に `tickets-root` を足す
- **満たす受け入れ条件:** 5418:3・5418:11・5418:12・5418:13・5418:16・5418:17・5418:22
- **進め方:** 失敗するテスト → 実装 → 整理。ロックは同じプロセスの中で取って確かめ、本物の時間を待たない。失敗するテストで確かめるのは次の 14 である
  1. キーの無い環境で接続が 0 件
  2. キーを `REDMINE_URL` へ送り、`REDMINE_URL` が無いか設定の `url` と違えば接続が 0 件
  3. プロジェクトの `.claude/settings*.json` の `env` に `REDMINE_URL`・プロキシ・TLS の CA の変数があれば接続が 0 件。この確かめは次を含む
     - 今の作業ディレクトリの上に無いサブディレクトリと別の作業ツリーのファイルも、`CLAUDE_PROJECT_DIR` の無い環境で含む
     - `.claude`・`.codex` か設定ファイルがシンボリックリンクなら解決先を読む。`node_modules` などの `SCAN_SKIP_DIRS` の中は読まない
     - `context_of` が、共通管理ディレクトリの `worktrees/*/gitdir` から、メインディレクトリの外の作業ツリーも範囲に入れる。共通管理ディレクトリは `git_layout.layout_of(main).common` である
     - `--separate-git-dir` の `main` と相対パスの `gitdir` でも、外の作業ツリーを入れる
     - 作業ディレクトリから上の `.claude`・`.codex` も読み、利用者の `~/.claude`・`~/.codex` は読まない
  4. 204 で状態が変わらない応答と、完了の後に `is_closed` が偽の応答は失敗
  5. 状態の変更の理由の注記を、打ち直しで 2 件にしない
  6. 初回の起票で探索の GET が 0 回
  7. 応答を失った起票の打ち直しで 1 件のまま
  8. 番号を受け取った後の読み直しの不一致で打ち直しても POST しない
  9. 見つからなければ送らずに止まる
  10. 422 で値を作らず下書きが残る
  11. 接続の失敗・401・403・404・5xx で止まった起票と注記も下書きが残る
  12. 許可の表に無い項目をどの経路でも断る
  13. 境目の後に別の本文の変更の履歴があれば、同じ秒でも上書きが結果に出る
  14. 接続先を変えると旧接続先のコピーを読まない

### Task 5: 本文の NDF のセクションを作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/core/issue_body.py`
  - `plugins/ndf/src/ndf/domains/tickets/__init__.py`
  - `plugins/ndf/tests/core/test_issue_body.py`
- **変更内容:** 詳細設計書の「本文の保存先（`core/issue_body.py`）」のセクションのとおり。`RedmineBodies`・`body_store` を作り、`domains/tickets/__init__.py` に `ticket_io` を足す。まとまりの形の関数は、Task 16 で作ったものを使う。`BodyStore` に `read_many` を足し、`write` の戻り値を `Optional[Written]` にする。`rewrite` は `Written` の読み直した本文で確かめ（GET を増やさない）、上書きの報告を `Rewritten.overwritten` で返す。工程の結果まで運ぶのは作業 8・9・11
- **満たす受け入れ条件:** 5418:4
- **進め方:** 失敗するテスト → 実装 → 整理。失敗するテストで確かめること:
  - `## 進行` を差し替えても人が書いた部分が変わらない
  - まとまりの後ろに人の追記がある本文で、まとまりが 1 つのまま
  - 人の部分を変えた `change` は書かない
  - 書いた後の GET が 1 回だけ
  - `Rewritten.overwritten` に上書きが入る

### Task 6: `ndf tickets` のコマンドを作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/tickets/cli.py`
  - `plugins/ndf/contracts/schemas/io/tickets.args.schema.json`
  - `plugins/ndf/contracts/schemas/io/tickets.result.schema.json`
  - `plugins/ndf/contracts/domains/entrypoints.json`
  - `plugins/ndf/docs/contracts/commands.md`
  - `plugins/ndf/tests/domains/tickets/test_cli.py`
- **変更内容:**
  - `show`・`search`・`list`・`create`・`note`・`edit`・`status`・`parent` のサブコマンドと、引数と結果の形を作る
  - `list` は、設定のプロジェクトの開いたチケット（`--state` で閉じたものも）の全件を返す（`read.ticket_list`）。本文・親チケットと、トラッカー・優先度・対象バージョン・状態の ID と名前を付ける。`subproject_id=!*` でサブプロジェクトのチケットを含めない。`--parent` で子だけに絞る
  - `parent` は `write.set_attrs` で親チケットを変える。`show` は親チケットの番号も返す
  - `show` は、人の部分と目印の行・最後の履歴の番号を返す。`edit` は `write.edit_human` で人の部分だけを置き換える（`gh issue edit --body` の代わり）
  - `status` は `--key`・`--field`・`--draft`・`--resend` を受ける
  - `note` は `--kind` と `--draft` を受け、由来の鍵を `<種類>:<--key の値>` にする。`--kind` は `retro`・`origin` だけで、ほかは送らずに止める
  - 内容のファイル・下書き・`--field` は、経路の名前を付けて `write.py` へ渡す（許可の表は作業 4 の `write.allowed_fields` が当てる）
  - `--draft` の下書きの操作の種類と宛先を確かめる
- **満たす受け入れ条件:** 5418:7・5418:13・5418:14
- **進め方:** 失敗するテスト → 実装 → 整理。失敗するテストで確かめること:
  - 書き込みのサブコマンドが質問を返さずに書く
  - `--draft` と `--field` で起票できる
  - 表に無い `--field` を断る
  - `edit` が NDF のまとまりを同じ位置に残し、`show` の後の人の編集があれば書かずに止まる
  - `note --kind retro` で書いた注記が、種類 `retro` のまとまりで包まれる
  - `--kind close` と表に無い種類を送らずに断る
  - 由来のチケット番号が同じで範囲外の項目が違う由来の注記が、2 件とも書かれる
  - `show` の結果が、NDF のセクションを `sections` に、チケットの作成と完了の時刻を `created_on`・`closed_on` に持つ
  - `list` が 250 件を全ページ読んで、本文とトラッカーの名前つきで返す。一覧のリクエストに `subproject_id=!*` を付け、`--parent` で子だけを返す
  - `parent` が今の親と同じなら送らない

### Task 7: API キーを保持し、子のプロセスへ渡さない

- **対象ファイル:**
  - `plugins/ndf/src/ndf/cli.py`
  - `plugins/ndf/src/ndf/adapters/run_log.py`
  - `plugins/ndf/src/ndf/domains/relay/session_env.py`
  - `plugins/ndf/src/ndf/domains/relay/hub.py`
  - `plugins/ndf/tests/domains/relay/test_relay_env_key.py`
- **変更内容:** 詳細設計書の「API キーの保持」のセクションのとおり。起動の直後にキーを取り出して伏せ字の対象に足す。子の環境からキーを外し、spawn の環境ではキーを空文字にする。`ndf relay run` は最初の会話にも起動し直す会話にもキーを渡さず、`NDF_RELAY_DIR` のある会話の停止理由は `command claude` からの起動を案内する。テストのファイルは転記元の表に無いが、子の環境の既存のテストの隣で目立つ値のキーを検索するために足す
- **満たす受け入れ条件:** 5418:16・5418:22
- **進め方:** 失敗するテスト → 実装 → 整理。失敗するテストで確かめること:
  - 目立つ値のキーが、出力・書いたファイル・子の環境と引数に現れない
  - 利用者のシェルにキーがあっても、`ndf relay run` が起動する最初の会話と起動し直す会話の環境にキーが無い
  - `NDF_RELAY_DIR` のある会話の停止理由が `command claude` を案内する

### Task 8: 工程の読み書きを管理先の部品に替える

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/command.py`
  - `plugins/ndf/src/ndf/progress/run.py`
  - `plugins/ndf/src/ndf/progress/records.py`
  - `plugins/ndf/src/ndf/progress/issue_values.py`
  - `plugins/ndf/src/ndf/progress/invoke.py`
  - `plugins/ndf/src/ndf/progress/units_criteria.py`
  - `plugins/ndf/src/ndf/progress/units_invoke.py`
  - `plugins/ndf/src/ndf/progress/gate/entry.py`
  - `plugins/ndf/src/ndf/progress/gate/finishing.py`
  - `plugins/ndf/src/ndf/progress/plan/idle.py`
  - `plugins/ndf/src/ndf/progress/plan/report.py`
  - `plugins/ndf/src/ndf/core/refs/__init__.py`
  - `plugins/ndf/src/ndf/core/plan/cli.py`
  - `plugins/ndf/contracts/schemas/io/progress.args.schema.json`
  - `plugins/ndf/contracts/worker/kinds.json`
  - `plugins/ndf/contracts/schemas/result.schema.json`
  - `plugins/ndf/contracts/workflow/context.schema.json`
  - `plugins/ndf/contracts/workflow/stages/retrospective.json`
  - `plugins/ndf/src/ndf/core/worker_outcome.py`
  - `plugins/ndf/src/ndf/core/worker.py`
  - `plugins/ndf/src/ndf/contracts/worker_kinds.py`
  - `plugins/ndf/src/ndf/progress/tickets_port.py`
  - `plugins/ndf/src/ndf/domains/tickets/progress_port.py`
  - `plugins/ndf/src/ndf/__main__.py`
  - `plugins/ndf/tests/progress/test_run.py`
- **変更内容:** 詳細設計書の「工程の記録と差し込み」のセクションのとおり。
  - チケットの読み書きの口
    - `progress` は `domains` を import できない（構造の検査の層の順）。そのため、progress がチケットを読み書きする箇所は、新設の `progress/tickets_port.py` の口だけを通す
    - 口は、Protocol `Tickets` と、差し込まれた実装へ渡す `ticket_io`・`ensure_copies`・`note`・`acceptance_bodies`・`flush_pending` である
    - 実装は新設の `domains/tickets/progress_port.py` に置く。`__main__.py` が `tickets_port.set_tickets` で差し込む（今の `command.set_issue_docs` と同じ形）
    - `redmine` で差し込まれていなければ `invalid` で止まる
  - 本文の読み書きの置き換え
    - `GitHubBodies()` を直に作る箇所を `body_store(main, tickets_port.ticket_io)` に置き換える。番号の引数の読み取りは `parse_ref` に置き換える
    - `units_criteria.py` の 2 か所の `GitHubBodies(...).read_many` は、次のように替える
      - `count_sprint_criteria` を `body_store(...).read_many` にする。引数に `main` を足し、呼び出し元の `read_units` と `units_invoke.py` が渡す
      - スプリントの PR の前の全件確認（`all_recorded`）を、`redmine` では `tickets_port.acceptance_bodies` にする
    - `all_recorded` は、キーを持たないバックグラウンドの `work` の中で走る。そのため Task 9 の `acceptance.read_bodies` と同じく、キーの無い worker の手元の記録を本文に重ねて数える
    - `redmine` の `legacy-refactor` では、`ndf plan units` の受け入れ条件の数を `units_criteria.requirement_counts` が数える。数える元はチケットの本文である。`core/plan/cli._criteria_counts` は GitHub の Issue の本文を読まない
    - `records.sync_records` の書き先は、種類ごとに保存先を選ぶ（`records.tracker_records`）。PR の `## 通した工程` は、`redmine` でも `GitHubBodies` で PR の本文に書く
    - 承認ゲートの回答と工程の開き直しも、`github_records` を `records.tracker_records` に置き換える。それぞれ `gate/entry._cmd_give` と `gate/finishing._reopen_stage` である
  - コピーと手元の記録
    - 工程に入るときに、工程の開始の時刻を記録する。子を起動する前に、`tickets_port.ensure_copies(since=<工程の開始>)` でコピーをそろえる
    - 手元の受け入れ条件の記録は、`sync_records` が `tickets_port.flush_pending` で本文へ書く
    - NDF が起動した AI が返した書き込みの案は、結果に載せて前景の会話の AI へ返し、範囲外の起票の手順で書かせる
    - `rewrite` の `overwritten` を工程の結果の JSON に足す
  - PR の題と本文
    - `redmine` では、`issue_values` がチケットの題と本文を `title`・`body_file` に写さない
    - `title` は新しい引数 `--pr-title` から入れる。AI がチケットの題を書き直した題で、`redmine` では必須である
    - `body_file` は参照の行だけのファイルにする（決定 16）
    - `invoke.py` は差し込みの値 `ref_prefix` に `redmine` を入れ、`records.py` は `run_lines` に `prefix` を渡す
  - 振り返り
    - 工程 `振り返り` では、worker `retrospective` が全文を文脈の `pr` の PR のコメントへ 1 件投稿し、`retro_url` を返す
    - `records.retro_notes` は、対象のチケットごとに `振り返り: <URL>` の種類 `retro` の注記を書く。由来の鍵は `retro:<コメントの識別子>` である
    - キーが無ければ URL を手元の進行の状態に残し、次の前景のコマンドが書く
    - `retro_url` は `redmine` でだけ必須にする。そのため、作業の定義に `optional_outputs` を足す（`worker_kinds.py`・`worker_outcome.require_outputs`・`worker.py`）。`retrospective` は `optional_inputs` に `pr`、`optional_outputs` に `retro_url` を持つ
    - `summary` には、参照文書（`skills/development-workflow/references/issue-trackers.md`）の次のセクションに従うことを足す。全文の置き場とチケットへ辿る経路はセクション 8「振り返りの置き場」に、全文に載せる内容はセクション 9「GitHub に載せる内容」に従う
    - `core/worker.py` は、`kinds.json` に無い種類と欄の無い作業の `optional_outputs` を空として扱う
    - 値を渡すため、`retro_url` を `result.schema.json` の `$defs/outputs` と `context.schema.json` に足す。`stages/retrospective.json` では、`outputs` と `optional_outputs` に足す。同じ工程の `optional_inputs` には `pr` を足す
    - `redmine` で `pr` が無ければ、worker を起動せずに止まる
  - ほかの作業の定義の `summary`
    - 同じ `kinds.json` の `requirements`・`design`・`design-detail` の `summary` には、次のことを足す。チケットの原文の扱いとチケットを指す書き方は、セクション 9 とセクション 2「チケットを指す書き方」に従う
    - どの `summary` にも `redmine` の分岐を書かない（決定 17）
  - `issues/` の文書の片付け
    - `redmine` では、前景の `wait` が完了・中止を返すとき、`with_purge` を `launched=False` で呼ぶ。背景の `work` で完了したスプリントの文書を片付けるためである（詳細設計書の「`issues/` の文書の片付け」）
    - 管理先は、`wait` に足す引数 `cwd`（`_cmd_wait` が渡す）から見る。`with_purge` は、差し込まれた `command.issue_docs` の今ある口である
    - `progress` は `domains` を読まないので、`issues_entry` を直接呼ばず、`IssueDocs` の型も変えない
    - キーの有無による扱いは、Task 9 が `with_purge` に足す `redmine` の分岐が持つ。そのため、この単位は完了とクローズ（Task 9）の後に流す
  - テストのファイルは転記元の表に無いが、工程の記録の書き直しを今のテストの隣で縛るために足す
- **満たす受け入れ条件:** 5418:1・5418:4・5418:5・5418:14・5418:17・5418:21
- **進め方:** 失敗するテスト → 実装 → 整理。失敗するテストで確かめること:
  - チケットを指して始めると、題と本文が入力になる
  - 工程に入るたびに本文の `## 進行` が更新され、質問が出ない
  - 書けなかった記録を次のコマンドが書き直す
  - 同じ工程で子を何度起動しても、コピーの GET が 1 回
  - 上書きが工程の結果に出る
  - `redmine` で `title` と `body_file` に、チケットの題と本文が無い
  - `--pr-title` が無いと工程に入らない
  - PR の `## 通した工程` が PR の本文に書かれ、同じ番号のチケットへは書かれない
  - `redmine` の `legacy-refactor` で、`ndf plan units` がチケットの本文から条件を数え、GitHub の読み取りが 0 件
  - 振り返りの工程で、対象のチケットごとに指す注記が 1 件ずつ書かれ、全文は写されない
  - 振り返りの後にリリースの記録が新しくなっても、打ち直しで新しい注記が書かれる
  - 本物の定義を読んで、`retro_url` が `retro_notes` まで届く
  - `github` で `retro_url` の無い結果が ok で通る
  - `redmine` で `pr` が無いと worker を起動しない
  - 別の PR のコメントの URL では書かない
  - 起動指示に参照文書のセクションを指す文が載り、`kinds.json` に `redmine` の語が無い
  - `kinds.json` に無い種類と欄の無い作業の `worker run` が落ちない
  - `redmine` で、背景の `work` が完了させたスプリントの退避した文書が、完了を返す前景の `wait` の中で削除される
  - キーの無い `wait` の完了の結果の `next` に、`cleanup --purge --machine <ID> --with-retries` が載る
  - `wait` が `with_purge` を `launched=False` で 1 回呼び、`cwd` の無い呼び出しと `github` では呼ばない
  - `redmine` で各単位の worker が手元にだけ記録した条件を、バックグラウンドの `work` の中の `all_recorded` が記録ありに数え、スプリントの PR へ進む
  - `redmine` で `Tickets` が差し込まれていなければ `invalid` で止まる。`github` では差し込まれていなくても今のとおり動く
  - `progress/` のモジュールが `ndf.domains` を import しない（今の構造の検査）
  - `redmine` で承認ゲートに回答しても、`retry --later` で開き直しても、`## 進行` がチケットに書かれ、同じ番号の GitHub の Issue を読み書きしない
  - `redmine` の `legacy-refactor` で、工程「実装」の単位の読み取りが GitHub を読まずに、チケットの本文から条件を数える
  - メインディレクトリの外の作業ツリーを作業ディレクトリにして口を通すと、その作業ツリーの設定のプロキシで接続せずに止まる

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
  - `plugins/ndf/src/ndf/domains/release/record.py`
  - `plugins/ndf/src/ndf/domains/release/record_unversioned.py`
  - `plugins/ndf/src/ndf/domains/release/cli.py`
  - `plugins/ndf/src/ndf/domains/release/land.py`
  - `plugins/ndf/src/ndf/domains/release/acceptance_record_decide.py`
  - `plugins/ndf/src/ndf/domains/release/acceptance_ensure.py`
  - `plugins/ndf/src/ndf/domains/records/requirements_cmd.py`
  - `plugins/ndf/skills/release/references/release-steps.md`
  - `plugins/ndf/src/ndf/domains/materials/cli.py`
  - `plugins/ndf/tests/domains/records/test_close_release.py`
  - `plugins/ndf/src/ndf/domains/records/issues_cmd.py`
  - `plugins/ndf/src/ndf/domains/records/issues_conditions.py`
  - `plugins/ndf/src/ndf/domains/records/issues_cleanup.py`
  - `plugins/ndf/src/ndf/domains/records/issues_purge.py`
  - `plugins/ndf/src/ndf/domains/records/issues_quarantine.py`
  - `plugins/ndf/src/ndf/domains/records/issues_entry.py`
  - `plugins/ndf/tests/domains/records/test_issues_ticket_states.py`
- **変更内容:** 詳細設計書の「受け入れ条件・完了・クローズ」のセクションのとおり。判定の規則は変えず、読み取りと書き込みだけを替える。
  - 受け入れ条件の確認
    - `acceptance.py` の `GitHubBodies(...).read_many` は、`body_store(...).read_many` にする
    - キーを持たない worker が打つ `acceptance record` は、本文を書かずに手元に記録する（`save_pending`）
    - `acceptance check`・`acceptance show --run` が使う `read_bodies` は、本文と手元の記録を合わせて返す。Task 8 の `all_recorded` も、差し込みの口を通してこの関数で数える
    - キーを持つプロセスが `flush_pending` で本文の確認の表へ書く。その後、書いた行だけを手元の記録から取り除く。足すのと取り除くのは同じロックの中で行い、書いている間に足された行は残す
    - 確認の表とクリーンアップの記録の `rewrite` の `overwritten` を、結果に足す
    - 確認の表を整理するときに残す表は、`prune_one` が保存の処理（`TablePoster`）を受ける形にする。`redmine` では、`_noted` がそのチケットへ種類 `acceptance-table` の注記として残す（GitHub のコメントへは書かない）。返す値は `redmine#<番号>#change-<履歴の ID>` である
  - 振り返りとクローズ
    - `redmine` では、振り返りの判定（`close_release._retro_after`）が、チケットの種類 `retro` の注記の `created_on` を最後のリリースの記録と比べる
    - クローズは、理由の注記を持つ `write.set_status` にする。まとめ用のチケットを閉じた後にだけ、元を閉じる
    - `cleanup_stage.closing_issues` は、`redmine` では PR の本文の `Refs redmine#<番号>` からクリーンアップの記録の対象を集める。`cleanup-stage` は、記録を書けたチケットについてだけ `cleanup_tickets` を呼ぶ
    - `cleanup_tickets` は、コピーと反映済みの下書きを消し、送れていない下書きは残す
    - `close-release` は、`redmine` では `gh issue close` を案内しない
  - リリース記録と対応の記録
    - `redmine` でキーを持たない CD の workflow がリリース記録を書くときは、対応の記録を作らずにリリース記録を書く。当たるのは `release-steps record`・`record --version`・`--approval` を受けたマージの 3 つである
    - そのとき、後回しにした単位ごとの `record-acceptance` のコマンド（結果 JSON のコマンドの形）を、記録の PR の `items[]` に載せる。`next` には載せない。`record.write` の返り値は 3 つになり、`cmd_record` と `land` が受ける
    - `build_map` は、課題の本文を呼び出し側の `read_bodies` で読む
    - 対応の記録を読むキーを持つコマンドは、`ensure_of` が返す関数を使う。対応の記録が無ければ、同じプロセスで足して続きへ進む。当たるコマンドは次の 4 つである。`records` の絞り込みの経路・`show --release`・`close-release`・要求仕様書をリリースから読む `requirements_cmd.release_requirements`
    - 足す処理（`defers_acceptance`・`ensure_of`・`ensure_map`・`deferred_of`）は、新設の `acceptance_ensure.py` に置く。`Deferred`・`acceptance_command` は `acceptance_record_decide.py` に置く。`record`・`record_read`・`acceptance_record` の間に import の輪を作らないためである
    - 本番ブランチの名前は、`ensure_of` が設定から読む
    - `read_map` は `ensure` を呼ぶ前に、`read_with_map` と同じく `record_read.representative_of` でリリース記録を 1 件選ぶ。そのとき、書き手を `trusts_strict` で確かめる。選べなければ今の `AcceptanceError` で止まる
    - `requirements_cmd.py` は Task 13 も触るが、この作業が後に流れて `ensure` を足す
    - キーが無いか、コミットを決められないときだけ `precondition` で止まり、コマンドを `next` に 1 件載せる
    - `release-steps.md` に、`redmine` の CD では対応の記録を次に読むコマンドが足すことを書く
  - `issues/` の文書の片付け（`ndf records issues check`・`propose`・`cleanup`・`cleanup --purge`）
    - `redmine` では、メインディレクトリの設定で管理先を決め、課題の開閉を GitHub の Issue でなくチケットから読む。`issues_conditions.states_of` が Task 4 の `read.closed_states` を渡す
    - 読めなければ「確かめられない」にして、退避と削除へ進めない
    - 管理先は、根ごとにそのメインディレクトリの設定で決める。別のリポジトリの根を並べても混ぜない
    - 削除は背景へ回さない。キーを持つ前景の `next` の入口（`due_lists` の未試行の行だけ、`purge` 1 回）と、完了・中止の記録の中で進める
    - 読めなかった理由は `ClosedStates.reason` で運ぶ。`check` の停止文（`_report`）と削除の警告に、Redmine の理由と直し方を出す
    - キーの無いプロセスと、確かめられずに残した行の警告には、`cleanup --purge --machine <ID> --with-retries` を載せる。詳しくは詳細設計書の「`issues/` の文書の片付け」にある
    - 前景の `wait` が完了を返すときの削除は、`progress/run.py` を持つ Task 8 が、この単位の後に行う
    - Redmine を読めずに残した行は、`reason` を符号 `UNREADABLE` のまま残す。理由の文は `Verdict`・結果の行の欄 `detail` で運び、`report_warnings` が並べる
  - テストのファイルは転記元の表に無いが、クローズの順序と片付けの開閉を今のテストの隣で縛るために足す
- **満たす受け入れ条件:** 5418:2・5418:5・5418:6・5418:9
- **進め方:** 失敗するテスト → 実装 → 整理。失敗するテストで確かめること:
  - 閉じてよい判定で完了の状態になり、閉じない判定では送らない
  - リリースの後の振り返りの注記で、最終工程が `振り返り` のチケットが閉じる
  - `ndf tickets note --kind retro` で書いた注記も、`_retro_after` が数える
  - `redmine` でキーの無い worker の `acceptance record` が、Redmine へのリクエスト 0 件で手元に残り、続く `acceptance check` が止まらない
  - キーを持つプロセスが、手元の記録を本文の確認の表へ書いて消す
  - `flush_pending` が読んだ後に足した 1 行は手元に残り、次に書かれる
  - まとめ用の 1 行目に元の一覧
  - 後片付けの後も、送れていない下書きが残る
  - `redmine` で、PR の本文の `Refs redmine#<番号>` のチケットにクリーンアップの記録が書かれる
  - `redmine` で同じ番号の閉じた GitHub の Issue があっても、開いたチケットの文書は片付けの候補にならず、GitHub の Issue を読まない
  - 開閉を読めないチケットの文書は完全な削除へ進まず、警告に `cleanup --purge --machine <ID> --with-retries` が載る
  - 設定の無い worktree を `--root` に渡しても、その根の番号をチケットから読む
  - `redmine` と `github` のリポジトリの根をどちらの順で並べても、読み取り先が混ざらない
  - キーの無いプロセスの `with_purge` が、`warnings` と返す結果の `next` の両方に `cleanup --purge --machine <ID> --with-retries` を入れる
  - Redmine を読めずに残した行の警告に、`report_warnings` が `detail` の理由を並べる
  - キーが無いときの `check` の停止文が、Redmine の理由と `REDMINE_API_KEY` の案内になる
  - キーを持つ `next` の入口で、背景を起動せずに未試行の行の削除まで進み、`tried` の行だけなら照会が 0 件
  - `issues_cleanup`・`issues_purge`・`issues_conditions` が `issues_cmd` を import しない
  - `read_map` が、書き込み権限の無い書き手のリリース記録から対応の記録を作らない
  - `redmine` でキーのある `release_requirements` が、対応の記録の無いリリースに同じプロセスで記録を足して、要求仕様書を返す

### Task 10: cross-review と範囲外の起票を Redmine にする

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/crossreview/leftover.py`
  - `plugins/ndf/src/ndf/domains/crossreview/cli.py`
  - `plugins/ndf/src/ndf/domains/crossreview/cli_report.py`
  - `plugins/ndf/tests/domains/crossreview/test_crossreview_leftover_issues.py`
- **変更内容:** 詳細設計書の「起票」のセクションのとおり。
  - `RedmineFiling` を新設し、`primary_of` が `redmine` を受ける
  - 読み取りは `read.search_all`・`ticket_list`、書き込みは `write.create` だけを使う
  - 起票した本文は、`ndf-id` の行の後ろの最後の行を指摘の目印にする。記録の `redmine#<番号>` を `issues` で読めるようにする
  - `issues_url` も差し替えて `redmine#` を返し、記録の番号を往復させる
  - 見つけたチケットの作者は、`ticket_trusted` で Redmine の利用者 ID と照らす。利用者 ID は、今の利用者と記録の `ticket_account_ids` である。GitHub のアカウント ID とは混ぜない
  - PR のコメントへ書き戻すのは、`redmine#<番号>` と公開できる理由だけにする
  - テストのファイルは転記元の表に無いが、起票の既存のテストの隣で、2 回目の実行で増えないことを縛るために足す
- **満たす受け入れ条件:** 5418:7・5418:8
- **進め方:** 失敗するテスト → 実装 → 整理。失敗するテストで確かめること:
  - 重複が無ければ 1 件、あれば由来の注記
  - 2 回目で増えない
  - 別の worktree からの 2 回目でも増えない
  - 失敗の理由が記録に残る
  - 記録に URL が残らない
  - 記録の `redmine#<番号>` が読み戻せる
  - 別の利用者が状態の無い環境で打ち直しても増えない
  - ほかの利用者が目印を書いたチケットを信用しない

### Task 11: 棚卸しを Redmine にする

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/backlog/issues_redmine.py`
  - `plugins/ndf/src/ndf/domains/backlog/cli.py`
  - `plugins/ndf/src/ndf/domains/backlog/actions.py`
  - `plugins/ndf/src/ndf/domains/backlog/reparent.py`
  - `plugins/ndf/src/ndf/domains/backlog/settle.py`
  - `plugins/ndf/src/ndf/domains/backlog/tables.py`
  - `plugins/ndf/tests/domains/backlog/test_issues_redmine.py`
- **変更内容:** 詳細設計書の「棚卸し」のセクションのとおり。開いているチケットを全ページ読み、本文の訂正は `edit_body` で本文に反映し、対応先の無い操作の理由を報告に出す。読み取りは `read.ticket_list`・`version_list`、書き込みは `write.py` の関数だけを使う。対象バージョンは ID と所有するプロジェクトで持ち、名前を 1 つに決められなければ変えない
- **満たす受け入れ条件:** 5418:10
- **進め方:** 失敗するテスト → 実装 → 整理。失敗するテストで確かめるのは次のとおりである
  - 1 回の応答の上限を超える件数を全件読む
  - 一覧のリクエストに `subproject_id=!*` を付ける
  - トラッカーと優先度を名前で分類できる
  - 本文の訂正で NDF のセクションが変わらない
  - 行わなかった操作が報告に出る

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
- **変更内容:** 詳細設計書の「ブランチの判定と作業場所の用意」のセクションのとおり。`worktree create --ticket --summary` を足し、`startswith(sprint)` の箇所を `is_work_branch` に置き換える。リリース処理は版ごとの設定から `branch_prefix` も読む。テストのファイルは転記元の表に無いが、作業場所の用意の既存のテストの隣で名前の形を縛るために足す
- **満たす受け入れ条件:** 5418:19・5418:20
- **進め方:** 失敗するテスト（`<branch_prefix><番号>-<要約>` になる・旧接頭辞の PR も工程の PR と判定される）→ 実装 → 整理

### Task 13: GitHub に書く参照を `redmine#<番号>` にする

- **対象ファイル:**
  - `plugins/ndf/src/ndf/core/issue_docs.py`
  - `plugins/ndf/src/ndf/core/requirements_decide.py`
  - `plugins/ndf/src/ndf/core/run_trailer_decide.py`
  - `plugins/ndf/src/ndf/core/worker.py`
  - `plugins/ndf/contracts/schemas/io/worker.args.schema.json`
  - `plugins/ndf/src/ndf/progress/issue_values.py`
  - `plugins/ndf/src/ndf/domains/records/requirements_cmd.py`
  - `plugins/ndf/src/ndf/domains/release/acceptance_record.py`
  - `plugins/ndf/contracts/templates/pr.json`
  - `plugins/ndf/contracts/templates/params.json`
  - `plugins/ndf/tests/core/test_issue_docs.py`
- **変更内容:** 詳細設計書の「GitHub に書く参照」のセクションのとおり。
  - 参照を `redmine#<番号>` で書いて読む。設定に `url` を置いたリポジトリでだけ、URL も書く
  - `Refs` の行は、書く所と読む所を同じ形に切り替える。書く所は `pr.json`・`requirements_refs`、読む所は `pr.json` の `probe`・`acceptance_record.referenced_issues` である
  - PR の本文の「通した工程」の「対象の Issue」と「確認の表」の行も、書く `run_lines` と読む `parse_trailer` を同じ `redmine#<番号>` の形に切り替える
  - 管理先は次のとおりに渡す
    - `pr.json` には、差し込みの値 `ref_prefix`（`params.json`）で渡す
    - `requirements_refs` には、引数 `cfg` で渡す
    - `run_lines`・`parse_trailer`・`referenced_issues` には、引数 `prefix` で渡す
  - `#<番号>` だけの参照と closing keywords の形を止める。そのために次を足す
    - `ticket_ref_hits` を新設する
    - `closing_commits` に対象の番号の引数を足す
    - `ndf worker closing-check` に `--ticket`・`--title`・`--body-file` を足す
  - worker へ渡す規則文（`system_prompt` の `WORK_RULES`）は、`redmine` ではコミットでチケットを `件名 （redmine#12）` の形で指すよう指示する
  - `issue_values.py` と `acceptance_record.py` は作業 8・9 も触るが、この作業が先に流れる（依存の向き）
  - テストのファイルの `test_issue_docs.py` は転記元の表に無いが、参照の読み書きの既存のテストの隣で縛るために足す
- **満たす受け入れ条件:** 5418:21
- **進め方:** 失敗するテスト → 実装 → 整理。失敗するテストで確かめること:
  - 題だけに `#<番号>` がある PR の作成と更新も止まる
  - `redmine` で `closing-check` に `--ticket` が無いと止まる
  - `（#123）` のコミットが `closing_commits` に当たる
  - `redmine` の worker の規則文が `（redmine#12）` の形を指示する
  - `pr.json` が `Refs redmine#123` を書き、既存の PR の確かめでも読む
  - 件名に `（#123）` を持つコミットから、`pr.json` が PR を作らない
  - `referenced_issues` が `Refs redmine#123` を読む
  - `run_lines` が書いた `対象の Issue: redmine#7` の行を `parse_trailer` が読む
  - 設定に `url` を置かないリポジトリでは URL を書かない

### Task 14: 課題管理ツールごとの事情の参照文書・共通原則・用語を書く

- **対象ファイル:**
  - `plugins/ndf/skills/development-workflow/references/issue-trackers.md`
  - `plugins/ndf/contracts/data/ndf-common-principles.md`
  - `docs/glossary/glossary.json`
  - `docs/glossary.md`
  - `docs/glossary/ndf-workflow.md`
- **変更内容:**
  - 参照文書 `issue-trackers.md`（題は「課題管理ツールごとの事情」）を新設する
  - 冒頭に、手順の本文で使う語とセクションの対応の表を置く
  - セクション 1〜10 は、設計書の「手順と課題管理ツールごとの事情」の目次のとおりに、GitHub Issues と Redmine の 2 列の表で書く。各セクションに書くことは次のとおりである
    - セクション 1
      - キーを入れたシェルからラッパーを通さずに（`command claude` で）起動した会話で、工程を進めること
      - `ndf relay run` が起動した会話（`ndf self install` が置くラッパーで `claude` と打った会話を含む）・並列開発計画のレーン・Factory では、工程を通せないこと
      - `REDMINE_URL` に接続先を入れること（設定に `url` を置くリポジトリでも要る）
      - `REDMINE_URL` を、プロジェクトの Claude Code と Codex の設定に置かないこと
    - セクション 2
      - コミットの `（redmine#<番号>）`・PR の本文の `Refs redmine#<番号>`
      - `closing-check` の `--ticket` と PR の `--title`・`--body-file`
      - マージした PR の本文から `Refs redmine#<番号>` を拾うこと
    - セクション 3〜6: `gh issue` と `ndf tickets` の対応
      - `show` の `sections`・`created_on`・`closed_on`・注記の種類
      - `search`、`create --key`
      - 由来の注記 `note <重複先> --kind origin --key <元のチケット番号>-<範囲外の項目の短い名前>`
      - `show` と `edit --since`、`list` と `list --parent`
      - `status <番号> done|rejected|reopen --key <鍵> --note-file <理由>`。`--note-file` は `gh issue close --comment` に当たり、理由を添えて閉じる手順では必ず渡す
      - 重複で閉じる側への由来の注記と `rejected`
      - 実装の PR を `gh pr list --state all --search "redmine#<番号> in:body"` で引くこと
    - セクション 7
      - 決定 14 の対応の表
      - 親子を結ぶ `parent <子> <親>`・親の子を読む `list --parent`・子の親を読む `show` の `parent`
      - マイルストーンの説明に当たるものを持たないこと（表が無いときの手順で進める）
    - セクション 8: 振り返りの置き場
      - 全文を記録の PR のコメント 1 件に置き、チケットへは種類 `retro` の注記で指す
      - 工程を通さないときは `ndf tickets note <番号> --kind retro --key <コメントの識別子>`
      - 手で閉じる条件 3 の確かめ方
    - セクション 9: 決定 16 の公開の制限
      - 要求仕様書・設計書・詳細設計・実装計画・PR・コミット・振り返りのコメントのどれにも原文を載せない
      - 「リクエスト（原文）」の欄は、チケットの参照と読んだ日付・題を載せるときも書き直す
      - 設定に `url` が無ければ Redmine の URL を書かない
    - セクション 10
      - `ndf worktree create --ticket --summary`
      - 作業の全体のブランチが残っている間は `branch_prefix` を変えないこと
  - 共通原則の C8 の行の操作の列を、次の文に改める（決定 6）。「GitHub Issues と、`.ndf/project.json` の `issues.primary` で設定した課題管理を除く、外部の課題管理（Redmine・Notion など）へ書き込む」
  - 用語を足す
  - 承認ゲートの定義は変えない
- **満たす受け入れ条件:** 5418:15・5418:18・5418:26
- **進め方:** 文書なのでテスト駆動にしない。書いたコマンドは打って結果を確かめ、承認ゲートの定義が 2 つのままであることを既存の検査で確かめる

### Task 17: 各手順書の GitHub 固有の書き方を、抽象化した語と参照文書へ寄せる

- **対象ファイル:**
  - `plugins/ndf/skills/development-workflow/SKILL.md`
  - `plugins/ndf/skills/development-workflow/references/context-window.md`
  - `plugins/ndf/skills/out-of-scope/SKILL.md`
  - `plugins/ndf/skills/requirements-design/SKILL.md`
  - `plugins/ndf/skills/requirements-design/references/spec-template.md`
  - `plugins/ndf/skills/design/SKILL.md`
  - `plugins/ndf/skills/backlog-refinement/SKILL.md`
  - `plugins/ndf/skills/backlog-refinement/references/no-work.md`
  - `plugins/ndf/skills/backlog-refinement/references/overhaul.md`
  - `plugins/ndf/skills/backlog-refinement/references/grouping.md`
  - `plugins/ndf/skills/progress-tracking/SKILL.md`
  - `plugins/ndf/skills/retrospective/SKILL.md`
  - `plugins/ndf/skills/worktree/SKILL.md`
  - `plugins/ndf/skills/pr/SKILL.md`
  - `plugins/ndf/skills/merged/SKILL.md`
  - `plugins/ndf/skills/estimate/SKILL.md`
  - `plugins/ndf/skills/estimate/references/rules.md`
  - `plugins/ndf/skills/issue-plan-strategy/SKILL.md`
  - `plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md`
  - `plugins/ndf/skills/issue-plan-strategy/references/sprint-plan.md`
  - `plugins/ndf/skills/plan-to-spec/SKILL.md`
- **変更内容:**
  - 詳細設計書の「設定と表・手順書」の 2 つ目の表のとおり、各手順書の GitHub 固有の書き方を書き換える
    - 書き換える対象: `gh issue` のコマンド・`#<番号>` の書き方・Issue の本文への「振り返り:」の行・原文の引用など
    - 書き換えた後の形: 課題管理ツールを抽象化した語と、参照文書のセクションへの相対パスのリンクである。語の例は「チケットを読む」「課題管理ツールにチケットを起票する」「チケットを閉じる」「チケットを指す書き方で書く」などである
  - `redmine` の分岐は書かない
  - `progress-tracking/SKILL.md` の `close-release` の結果の表の `stopped`（`precondition`）の行に、次のことを足す。結果に `next` があれば、それを打ってから `close-release` を打ち直す
  - 次の語は書き換えない（決定 17 の「当てる範囲」）
    - 上流のリポジトリへの起票（`out-of-scope/references/issue-target.md`）
    - 別のリポジトリへ渡る並列開発計画（`parallel-cross-repo.md`）
    - 棚卸しのマイルストーン・sub-issue・ラベルの語
  - 語は残しても、GitHub の Issue の親子とマイルストーンを直に読み書きする `gh api`・`gh search issues` のコマンドは寄せる。寄せる先は、表のとおり抽象化した語と参照文書のセクション 3・4・7 である。当たるのは `grouping.md`・`backlog-refinement/SKILL.md`・`retrospective/SKILL.md`・`sprint-plan.md` である
  - `backlog-refinement/SKILL.md` の「課題の保存先が GitHub でないときは検査せず」を改める。全件を本文つきで返せない課題管理ツール（`markdown`）のときだけ、検査しない形にする
- **満たす受け入れ条件:** 5418:2・5418:26
- **進め方:** 文書なのでテスト駆動にしない。書き換えた後に、次の 3 つを確かめる
  - `grep -rniE 'redmine|ndf tickets' --include='*.md' plugins/ndf/skills plugins/ndf/agents` の当たりが、参照文書だけである
  - `grep -rnE 'gh (issue|api|search issues)' --include='*.md' plugins/ndf/skills plugins/ndf/agents` の当たりが、参照文書と書き換えない対象だけである。書き換えない対象は、上流のリポジトリへの起票・別のリポジトリへ渡る並列開発計画・`gh pr` と GitHub のリポジトリそのものを読む例である
  - 書き換えた各手順の GitHub Issues の列のコマンドが、今の手順と同じ操作である

### Task 15: 要求から棚卸しまでを通して確かめる

- **対象ファイル:**
  - `plugins/ndf/tests/domains/tickets/test_workflow.py`
- **変更内容:** Redmine の応答を差し替え、要求・記録・完了・クローズ・起票・棚卸しを通す。GitHub の Issue の作成・読み取り・書き換えが 0 件であること、書き込みのための質問が 1 件も出ないことを確かめる。チケット番号と同じ番号の GitHub の Issue と PR を読まないことも確かめる。GitHub へ出る PR の題と本文に、チケットの題と本文の原文が無いことも確かめる
- **満たす受け入れ条件:** 5418:2・5418:14・5418:23
- **進め方:** 通しのテストを書き、落ちたらその箇所のタスクの側を直す

## レビューの単位

分け方の理由: 課題は 1 つだが、見込みの差分は全体で約 5,390 行あり、上限の 1,000 行を超えるので、タスクの依存の向きで分ける。共通の部品（管理先の判定 → アダプター → チケットの読み書き → 本文の NDF のセクション）を先に、それを使う工程の各所を後にする。工程の各所（記録・クローズ・起票・棚卸し・ブランチ・参照）は触るファイルが重ならないので、共通の部品の後に並べて流せる。参照文書は、書く対象のコマンドとブランチの扱いができた後にし、手順の抽象化は、指す先の参照文書ができた後にする。目安の 400 行を超える単位は、アダプター・チケットの読み書き・工程の読み書き・棚卸しで、1 つの部品の振る舞いを 1 か所のテストで縛るために分けない方がよいものである。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 退行テストと管理先の判定 | Task 1・2・16 | 5418:3・5418:4・5418:23・5418:24 | 550 | 1 | 無し | 1 |  |
| Redmine のアダプター | Task 3 | 5418:1・5418:3・5418:25 | 520 | 2 | 退行テストと管理先の判定（アダプターが管理先の判定の型（RedmineConfig・Ticket・Note）を使う） | 2 |  |
| チケットの読み書き | Task 4 | 5418:3・5418:11・5418:12・5418:13・5418:16・5418:17・5418:22 | 640 | 3 | Redmine のアダプター（読み取りと書き込みがアダプターの Client と応答の変換を使う）、退行テストと管理先の判定（注記を encode_block で包み、with_id_line で ndf-id の行を足す） | 5 |  |
| 本文の NDF のセクション | Task 5 | 5418:4 | 230 | 4 | チケットの読み書き（RedmineBodies が read.ticket と write.update_body を TicketIO として使う） | 7 |  |
| tickets のコマンド | Task 6 | 5418:7・5418:13・5418:14 | 260 | 4 | チケットの読み書き（サブコマンドが read.py と write.py を呼ぶ） | 8 |  |
| 起票 | Task 10 | 5418:7・5418:8 | 300 | 4 | チケットの読み書き（起票を write.create で送り、重複の探索に read.search_all を使う） | 9 |  |
| API キーの保持 | Task 7 | 5418:16・5418:22 | 180 | 3 | Redmine のアダプター（起動の直後にアダプターの take_key でキーを取り出す） | 6 |  |
| 工程の読み書き | Task 8 | 5418:1・5418:4・5418:5・5418:14・5418:17 | 460 | 6 | 本文の NDF のセクション（進捗記録を body_store で本文の NDF のセクションに書く）、GitHub への参照（requirements_refs と ticket_ref_hits を使い、同じ issue_values.py を後から触る）、完了とクローズ（完了を返す wait が、完了とクローズが redmine の分岐を足す with_purge を呼ぶ）、参照文書（作業の定義の summary が参照文書の節を指す） | 13 |  |
| 完了とクローズ | Task 9 | 5418:2・5418:5・5418:6・5418:9 | 420 | 5 | 本文の NDF のセクション（確認の表とクリーンアップの記録を body_store で書き、クローズを write.set_status で送る）、GitHub への参照（referenced_issues の prefix を使い、同じ acceptance_record.py を後から触る） | 10 |  |
| 棚卸し | Task 11 | 5418:10 | 520 | 5 | 本文の NDF のセクション（本文の訂正を BodyLocks と split_body を使って書き、一覧を read.py で読む） | 11 |  |
| ブランチ | Task 12 | 5418:19・5418:20 | 260 | 2 | 退行テストと管理先の判定（is_work_branch と work_branch_name を使う） | 3 |  |
| GitHub への参照 | Task 13 | 5418:21 | 340 | 2 | 退行テストと管理先の判定（github_ref と bare_refs を使う） | 4 |  |
| 参照文書 | Task 14 | 5418:15・5418:18・5418:26 | 230 | 5 | tickets のコマンド（参照文書が ndf tickets のサブコマンドを書く）、ブランチ（参照文書が worktree create --ticket --summary を書く）、GitHub への参照（参照文書が GitHub に書く参照の形を書く） | 12 |  |
| 手順の抽象化 | Task 17 | 5418:2・5418:26 | 260 | 6 | 参照文書（手順が参照文書の節を指す） | 14 |  |
| 通しの確かめ | Task 15 | 5418:2・5418:14・5418:23 | 220 | 7 | API キーの保持（通しのテストがこの単位の振る舞いを通る）、工程の読み書き（通しのテストがこの単位の振る舞いを通る）、完了とクローズ（通しのテストがこの単位の振る舞いを通る）、起票（通しのテストがこの単位の振る舞いを通る）、棚卸し（通しのテストがこの単位の振る舞いを通る）、ブランチ（通しのテストがこの単位の振る舞いを通る）、GitHub への参照（通しのテストがこの単位の振る舞いを通る） | 15 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 退行テストと管理先の判定 | 退行テストと管理先の判定: 無し | 無し |
| 2 | Redmine のアダプター、ブランチ、GitHub への参照 | Redmine のアダプター: ブランチ、GitHub への参照<br>ブランチ: Redmine のアダプター、チケットの読み書き、本文の NDF のセクション、tickets のコマンド、起票、API キーの保持、完了とクローズ、棚卸し、GitHub への参照<br>GitHub への参照: Redmine のアダプター、チケットの読み書き、本文の NDF のセクション、tickets のコマンド、起票、API キーの保持、棚卸し、ブランチ | 退行テストと管理先の判定 → Redmine のアダプター: アダプターが管理先の判定の型（RedmineConfig・Ticket・Note）を使う<br>退行テストと管理先の判定 → ブランチ: is_work_branch と work_branch_name を使う<br>退行テストと管理先の判定 → GitHub への参照: github_ref と bare_refs を使う |
| 3 | チケットの読み書き、API キーの保持 | チケットの読み書き: API キーの保持、ブランチ、GitHub への参照<br>API キーの保持: チケットの読み書き、本文の NDF のセクション、tickets のコマンド、起票、工程の読み書き、完了とクローズ、棚卸し、ブランチ、GitHub への参照、参照文書、手順の抽象化 | Redmine のアダプター → チケットの読み書き: 読み取りと書き込みがアダプターの Client と応答の変換を使う<br>退行テストと管理先の判定 → チケットの読み書き: 注記を encode_block で包み、with_id_line で ndf-id の行を足す<br>Redmine のアダプター → API キーの保持: 起動の直後にアダプターの take_key でキーを取り出す |
| 4 | 本文の NDF のセクション、tickets のコマンド、起票 | 本文の NDF のセクション: tickets のコマンド、起票、API キーの保持、ブランチ、GitHub への参照、参照文書、手順の抽象化<br>tickets のコマンド: 本文の NDF のセクション、起票、API キーの保持、完了とクローズ、棚卸し、ブランチ、GitHub への参照<br>起票: 本文の NDF のセクション、tickets のコマンド、API キーの保持、工程の読み書き、完了とクローズ、棚卸し、ブランチ、GitHub への参照、参照文書、手順の抽象化 | チケットの読み書き → 本文の NDF のセクション: RedmineBodies が read.ticket と write.update_body を TicketIO として使う<br>チケットの読み書き → tickets のコマンド: サブコマンドが read.py と write.py を呼ぶ<br>チケットの読み書き → 起票: 起票を write.create で送り、重複の探索に read.search_all を使う |
| 5 | 完了とクローズ、棚卸し、参照文書 | 完了とクローズ: tickets のコマンド、起票、API キーの保持、棚卸し、ブランチ、参照文書、手順の抽象化<br>棚卸し: tickets のコマンド、起票、API キーの保持、工程の読み書き、完了とクローズ、ブランチ、GitHub への参照、参照文書、手順の抽象化<br>参照文書: 本文の NDF のセクション、起票、API キーの保持、完了とクローズ、棚卸し | 本文の NDF のセクション → 完了とクローズ: 確認の表とクリーンアップの記録を body_store で書き、クローズを write.set_status で送る<br>GitHub への参照 → 完了とクローズ: referenced_issues の prefix を使い、同じ acceptance_record.py を後から触る<br>本文の NDF のセクション → 棚卸し: 本文の訂正を BodyLocks と split_body を使って書き、一覧を read.py で読む<br>tickets のコマンド → 参照文書: 参照文書が ndf tickets のサブコマンドを書く<br>ブランチ → 参照文書: 参照文書が worktree create --ticket --summary を書く<br>GitHub への参照 → 参照文書: 参照文書が GitHub に書く参照の形を書く |
| 6 | 工程の読み書き、手順の抽象化 | 工程の読み書き: 起票、API キーの保持、棚卸し、手順の抽象化<br>手順の抽象化: 本文の NDF のセクション、起票、API キーの保持、工程の読み書き、完了とクローズ、棚卸し、通しの確かめ | 本文の NDF のセクション → 工程の読み書き: 進捗記録を body_store で本文の NDF のセクションに書く<br>GitHub への参照 → 工程の読み書き: requirements_refs と ticket_ref_hits を使い、同じ issue_values.py を後から触る<br>完了とクローズ → 工程の読み書き: 完了を返す wait が、完了とクローズが redmine の分岐を足す with_purge を呼ぶ<br>参照文書 → 工程の読み書き: 作業の定義の summary が参照文書の節を指す<br>参照文書 → 手順の抽象化: 手順が参照文書の節を指す |
| 7 | 通しの確かめ | 通しの確かめ: 手順の抽象化 | API キーの保持 → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>工程の読み書き → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>完了とクローズ → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>起票 → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>棚卸し → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>ブランチ → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る<br>GitHub への参照 → 通しの確かめ: 通しのテストがこの単位の振る舞いを通る |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触る既存のファイルで大きいのは `progress/run.py`（1,000 行・テスト 63 件）、`core/worker.py`（989 行）、`progress/command.py`（985 行・テスト 86 件）、`domains/crossreview/cli.py`（949 行）、`progress/invoke.py`（940 行・テスト 67 件）。どれも変えるのは `GitHubBodies()` の生成・番号の読み取り・ブランチの比較の置き換えか、関数 1 つの追加である。同じファイルを触るタスクは、`tests/core/test_issue_body.py`（Task 1・16・5）、`core/issue_body.py`（Task 16・5）、`domains/tickets/__init__.py`（Task 4・5）、`progress/issue_values.py`（Task 8・13）、`domains/release/acceptance_record.py`（Task 9・13）を除いて 16 のうち 1 つだけで、集中していない。重なる 5 つは、どれも後のタスクが前のタスクの完了を待つ依存の向きにあり、同時には触らない。新しい処理は新設のモジュール（`core/tracker.py`・`adapters/redmine.py`・`domains/tickets/`）に置くので、大きいファイルの上へは積まない |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `RedmineFiling`（`domains/crossreview/leftover.py`）と `domains/backlog/issues_redmine.py` の検索と起票、`domains/tickets/cli.py` の起票 | 起票・棚卸し・クローズの 3 つの単位が、それぞれ `write.py` の呼び出しとチケットの検索を書く。単位をまたいで同じ形の処理が重複していないかを見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 共通の部品の単位（チケットの読み書き・本文の NDF のセクション）のインターフェースが、後の工程の各所の単位で足りないと分かる | 後の単位で足りない引数や関数が見つかったら、その単位の中で共通の部品へ足し、足した理由をその単位の PR に書く。シグネチャを変える場合は詳細設計書に照らし、設計と食い違うなら止めて判断を求める |
| 見込みの行数が外れ、1 つの単位が 1,000 行を超える | 実装の途中で超えると分かったら、承認した分け方は変えずに報告し、扱いを判断してもらう（承認の後に分け方を直すには承認を取り直す） |
| 設計の承認で、キーを渡すプロセスの範囲（設計書の「人へ残す判断」）が変わる | 渡すと決まったら、その経路の設計と単位を足す計画を作り直す。この計画の単位は、キーを渡さない前提で単独に完結する |

## 完了の定義

- [ ] 受け入れ条件（5418:1〜5418:26）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 範囲のテストが単位ごとに通り、スプリントの終わりに全体のテストが通る（受け入れ条件 23）
  - 範囲のテストのコマンドは次のとおりである

    ```bash
    uv run --frozen --project plugins/ndf pytest -c plugins/ndf/pyproject.toml --rootdir plugins/ndf <変更した範囲のテスト> -q
    ```

- [ ] テストが実際の Redmine のサーバーに接続しない（受け入れ条件 25）
