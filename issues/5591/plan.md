# NDF が起動する会話と処理: 親の環境変数を、秘密も含めてそのまま受け継ぐ の実装計画（#5591）

受け入れ条件のハッシュ値: #5591=7d4714926691

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)（Issue https://github.com/devbasex/ai-plugins/issues/5591 ）。受け入れ条件は `5591:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [design.md](./design.md)。詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`（機能追加で、子が受け取る環境変数と `ndf relay ls` の行が変わり公開インタフェースに触れ、触るファイルが 40 あるため）

## 修正対象

詳細設計書の「モジュールマップ」の表と、構成要素ごとの関数の仕様から写す。関数ごとの入力・返り・異常系は詳細設計書にあるので、ここには写さない。テストのファイルは設計書の「設計の結果」の触るファイルから写し、各タスクの「対象ファイル」に載せる。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/bin/env_receive.py` | 新設。`main`・`parse_args`・`receive`・`pane_env` |
| `plugins/ndf/src/ndf/domains/relay/env_handoff.py` | 新設。`handoff_dir`・`open_listener`・`Listener.close`・`deliver`・`receiver_path`・`pane_command` |
| `plugins/ndf/src/ndf/domains/relay/tmux.py` | `socket_path`・`socket_dir`・`minimal_env`・`resolve_exe`・`attach_command`・`Tmux.on`・`Tmux.kill_marked`・`Tmux.stop_marked`・`Tmux.discard`・`socket_state`・`classify_listing`・`classify_kill`・`classify_stop` を新設し、`Tmux.__init__`・`Tmux._run`・`Tmux.start`・`Tmux.has` を変え、`new_session_args` を消す。定数 `SOCKET` を `ndf-lanes-v2` に替え、`LEGACY_SOCKET` を足す |
| `plugins/ndf/src/ndf/domains/relay/hub.py` | `lane_server`・`_owner_of`・`_triage`・`_settle_cleanups`・`_run_cleanup`・`_retry_orphan`・`_recover_launch`・`_start_verdict`・`ensure_sweeper`・`sweep` を新設し、`submit`・`drain`・`spawn`・`_spawn_admitted`・`restart`・`_over_cap`・`stop`・`_launch`・`_confirm`・`spawn_env`・`listing` と `Context` を変える。受付箱を `requests-v3` に替える |
| `plugins/ndf/src/ndf/domains/relay/registry.py` | `mark_cleanup`・`clear_cleanup`・`cleanups`・`lane_row`・`add_orphan`・`drop_orphan`・`orphans` を新設 |
| `plugins/ndf/src/ndf/domains/relay/stop_signal.py`・`wrapper.py` | NDF の停止を、起動の印かロックを持つプロセスの識別を名前に入れた宛先付きの通知として、利用者の `touch` する `stop` と別のファイルに置く。ラッパーは `stop` と自分宛ての通知で止まる |
| `plugins/ndf/src/ndf/progress/lane/launch.py` | `replace` が起動の排他の記述子を子へ渡し、`--admit-fd` を付ける |
| `plugins/ndf/src/ndf/domains/relay/procinfo.py` | `lock_holder`・`process_state` を新設 |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | `ls` は `hub.listing(ctx, activity=..., attach=True)` を呼び、`_lane_seats` は `attach` を渡さない。`_stop_one` は停止シグナルのファイルを置かずに停止をリクエストするだけにする。`hub_context` に引数を 1 つ足す。`_under_admit_lock` は起動の排他を放す関数を `Context` へ渡す。副命令 `ndf relay sweep --lock-fd <番号>` を登録する |
| `plugins/ndf/src/ndf/progress/lane/machine.py` | `count` が、起動中・回復中・片付け中のマーカーを持つレーンを 1 本に数える。`admitted`・`recounted` が起動の排他の記述子を `go` へ渡す |
| `plugins/ndf/src/ndf/domains/relay/session_env.py` | `child_env` から Redmine のキーを外す行を消す。定数 `PARTIAL_DROPS`・`SHARED_MARKS`・`RELAY_PIN` を新設し、`child_env`・`metered_env`・`tool_env`・`with_launched_ndf` がそれを読む |
| `plugins/ndf/src/ndf/__main__.py` | `redmine.take_key(os.environ)` の行と、使わなくなる `import` を消す |
| `plugins/ndf/src/ndf/adapters/redmine.py` | `held_key`・`no_key_reason` を変え、`take_key`・`keyed_start_hint` を消す |
| `plugins/ndf/src/ndf/adapters/run_log.py` | `secret_values` を変え、`add_secret` を消す |
| `plugins/ndf/src/ndf/testing/slots.py` | `allowed_env` が、`allow` に一致しても `REDMINE_API_KEY` を渡さない（Task 2）。既定で渡す `LC_` の変数をロケールの区分の名前に限る（Task 6） |
| `plugins/ndf/src/ndf/domains/release/ndf_settings.py` | `run_step` が標準エラーを伏せてから末尾を切り出す |
| `plugins/ndf/src/ndf/domains/release/acceptance_record.py`・`domains/records/issues_entry.py`・`domains/records/close_release.py`・`domains/tickets/read.py` | 停止理由の文に `keyed_start_hint()` を足さない。`read.py` の `read_copy` の文を変える |
| `plugins/ndf/src/ndf/progress/plan/keep.py` | `restart_drop_rule` を新設し、`restart_env` がそれを読む |
| `plugins/ndf/src/ndf/checks/spec_render.py` | `withheld_rows` を新設し、`page_env` に「子へ渡さない変数」のセクションを足す |
| `plugins/ndf/contracts/domains/env.json` | 列 `tmux_arg` を消し、列 `child` の説明に止めてよい 2 つの理由を書く |
| `plugins/ndf/docs/contracts/env.md` | `ndf check --write-spec` で作り直す |
| `plugins/ndf/skills/development-workflow/references/issue-trackers.md` | キーを持つ会話の始め方と、書き込みの規則（共通原則 C8）を書き直す |
| `plugins/ndf/skills/development-workflow/references/relay.md`・`relay-background.md` | 接続と承認待ちの案内を `ndf relay ls` の `attach` を打つ形にする |

## タスク分解

分け方と順番の理由: 変更は、設計書の決定ごとに次の 3 つの流れに分かれる。

- Redmine のキーを取り除かない流れ（決定 1・6）
- レーンへ環境をソケットで渡す流れ（決定 2・5）
- 子へ渡さない変数の一覧を生成する流れ（決定 3・4）

種類は機能追加なので、最初に、今の「止める変数」と「伏せる値」を縛る退行テストを置く（Task 1）。キーを取り除く処理を外したときに、止めるべき変数まで渡すようになる誤りを、外す前に捕まえるためである。

レーンの流れは、詳細設計書の依存の向き（`hub` → `env_handoff`・`tmux`）に沿って並べる。順は、使う側の無い部品（受け取りと受け渡し・tmux のパスと環境の部品）と、今の起動のままでのリクエストの振り分け → リレーハブの切り替え、である。

- 振り分け（Task 7）を切り替え（Task 8）より先に入れる。切り替えはソケットで依頼元の環境を送るので、その時点で、別のシェルの `drain` が依頼を拾わないようにしておく必要があるためである。振り分けは今の起動の経路のままでも働く
- 失敗の片付けを排他の外で行う処理は、切り替えと同じ Task 8 に入れる。切り替えで新しく足すセッションの探索と停止を、排他の中で行う版を作らないためである
- tmux の `start` のシグネチャを変えると今のリレーハブの呼び出しが壊れるので、`Tmux` のクラスの変更は切り替えと同じ Task 8 に入れる。使う側の無い関数（`socket_path`・`socket_dir`・`minimal_env`・`resolve_exe`・`attach_command`）だけを Task 6 に分ける

Redmine のキーを取り除く処理を外す変更（Task 2）は、レーンの起動の切り替え（Task 8）の後にマージする。Task 2 を入れると、`ndf` のプロセスの `os.environ` に Redmine の API キーが残る。Task 8 より前の `Tmux._run` は、`has-session`・`kill-session` などの tmux のクライアントへ親の環境をそのまま渡すので、レーンの起動や停止のたびにキーが tmux サーバーへ送られ、サーバーがデバッグログを有効にしていればログに出る。Task 8 で、tmux のどの操作もクライアントへ最小の環境だけを渡すようにしてから、キーを環境に残す。Task 1 の退行テストは、Task 2 と同じ単位に置くので、同じ順になる。

一覧の生成（Task 9）は最後に置く。生成は Task 3 の定数と関数を読み、環境変数の表から列 `tmux_arg` を消すには、それを読む `new_session_args` を Task 8 で消しておく必要があるためである。

### Task 1: 今の「止める変数」と「伏せる値」を退行テストで縛る

- **対象ファイル:** `plugins/ndf/tests/conftest.py`、`plugins/ndf/tests/domains/relay/test_relay_redmine_key.py`、`plugins/ndf/tests/adapters/test_redact_output.py`
- **変更内容:** 共通の準備で `REDMINE_API_KEY` を外し、開発者のシェルの実物のキーを読まないようにする。列 `child` が `drop` の変数が子の claude の環境に無いこと（条件 8）と、環境にある 8 文字以上の `REDMINE_API_KEY` が実行ログで伏せられること（条件 12）を、今のコードのまま通るテストで縛る。条件 9 は今の `test_relay_metered_fallback.py`・`test_account_registry.py` のまま縛られているので、書き足さない
- **満たす受け入れ条件:** 5591:8、5591:9、5591:12
- **進め方:** 今の振る舞いを縛るテストなので、書いた時点で通る。Task 2 で取り除く処理を外した後も通ることで、退行が無いことを確かめる

### Task 2: Redmine のキーを取り除く処理を外し、使う時に環境から読む

- **対象ファイル:** `plugins/ndf/src/ndf/__main__.py`、`plugins/ndf/src/ndf/adapters/redmine.py`、`plugins/ndf/src/ndf/adapters/run_log.py`、`plugins/ndf/src/ndf/domains/release/acceptance_record.py`、`plugins/ndf/src/ndf/domains/records/issues_entry.py`、`plugins/ndf/src/ndf/domains/records/close_release.py`、`plugins/ndf/src/ndf/domains/tickets/read.py`、`plugins/ndf/src/ndf/domains/relay/session_env.py`、`plugins/ndf/skills/development-workflow/references/issue-trackers.md` と、設計書の「設計の結果」にある停止理由とチケットのテスト（`test_redmine.py`・`test_redact_output.py`・`test_relay_redmine_key.py`・`core/test_issue_body.py`・`backlog/conftest.py`・cross-review の 2 つ・`test_acceptance_ensure.py`・`tickets/` の 3 つ・`test_plan_keep.py`・`test_run_tickets.py`・`support/tickets_world.py`）
- **変更内容:** `__main__.py` の `take_key` の呼び出し、`redmine.take_key`・`keyed_start_hint`、`run_log.add_secret`、`child_env` の Redmine のキーを外す行を消す。`held_key` は環境から読む。4 か所の停止理由から、ラッパーの会話向けの案内を外す。手順書は、キーを入れたシェルから始めればどの会話でもチケットを読み書きでき、書き込んでよいのは共通原則 C8 を満たすときだけだと書き直す。見守りプロセスの起動し直しは、起動の直後にキーが消えなくなることで条件 4 を満たすので、`keep.py` は変えずにテストだけを足す。キーを外す処理をやめても新たにキーが渡らないように、同じ Task で次の 2 つを入れる。(1) `testing/slots.py` の `allowed_env` は、`allow` に一致しても `REDMINE_API_KEY`（`redmine.KEY_ENV`）を渡さない（設計書の決定 3 の表の後）。(2) `domains/release/ndf_settings.py` の `run_step` は、標準エラーの全体を、`run_log.secret_values()` に環境の `REDMINE_API_KEY` の値を長さによらず足した値で `run_log.redact` に通して伏せてから、末尾を切り出して `StepFailed` に入れる（設計書の決定 6 の表）
- **満たす受け入れ条件:** 5591:1、5591:2、5591:3、5591:4、5591:5、5591:12、5591:13、5591:14、5591:16、5591:17
- **進め方:** テストは 2 種類に分ける。1 つ目は、変更の前に落ちる Redmine のテストである。条件 1・3・4・13 と、通常の入口（`ndf.__main__` の起動処理）を通った後も `os.environ` に `REDMINE_API_KEY` と `REDMINE_URL` が残ること（条件 1・3 の前提）を先に書き、落ちることを確かめてから、取り除く処理を外して通す。2 つ目は条件 5 の回帰のテストで、環境変数の表に行の無い試験用の変数 `NDF_TEST_UNLISTED_TOKEN` が、子へ渡す環境に親と同じ値で入ることを確かめる。今の `child_env` が取り除くのは Redmine のキーだけなので、このテストは変更の前から通り、変更の後も通り続けることを確かめる。Redmine の変数が残ることは、条件 5 の証拠には数えない。条件 5 の経路ごとの担当は、ラッパーの会話と作業を任せた AI がこの Task の `test_relay_redmine_key.py`、レーンが Task 8 の `test_relay_hub.py`（渡した環境の比較）である。Task 1 のテストが通り続けることを確かめる。条件 2・14 は、通常の入口がキーを取り除かなくなるこの Task で初めて満たせるので、ここで達成とする。単体の検証は Task 8 の受け渡しのテストと、この Task の「通常の入口を通った後も `os.environ` に Redmine の 2 変数が残る」テストの組み合わせである。そのうえで、設計書の「マージ前の試用」の試用 A を作り物のキーで行い、手順 4 で、キーを持つシェルから先に起動したレーンに `REDMINE_API_KEY` と `REDMINE_URL` がシェルと同じ値で届き、キーを持たないシェルから後に起動したレーンには 2 変数のどちらも無いことを確かめる
  - 受け入れ条件 16・17 のテストも、取り除く処理を外す前に書く。条件 16 は、既定ブランチの `test.env_allow` が `["REDMINE_*"]` と `["*"]` のそれぞれで、作り物のキーを持つ環境から `round_tests.execute` と `core/route/lint.py` の suite を動かし、偽の `subprocess` が受けた環境にキーが無いことを確かめる（`test_crossreview_round_tests.py`・`route/test_lint.py`）。条件 17 は、作り物のキー（8 文字以上のものと、5 文字の英数字のもの）を標準エラーに出して終了コード 1 で終わる手順で `run_step` を呼び、`StepFailed` の文と、`_stopped_of` から作った結果の JSON にキーの値が無いことを確かめる（`test_release_assemble.py`）。どちらも子のプロセスは起動せず、`subprocess` を偽物に差し替える

### Task 3: 子へ渡さない変数の規則を、定数と 1 つの関数にまとめる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/session_env.py`（`child_env`・`metered_env`・`tool_env`・`with_launched_ndf` と、定数 `PARTIAL_DROPS`・`SHARED_MARKS`・`RELAY_PIN`）、`plugins/ndf/src/ndf/progress/plan/keep.py`（`restart_drop_rule`・`restart_env`）、`plugins/ndf/tests/progress/test_plan_keep.py`、`plugins/ndf/tests/domains/relay/test_relay_redmine_key.py`
- **変更内容:** 列の値だけでは表せない止め方を定数と関数に出し、子の環境を作る処理がそれを読む。Task 9 の生成が同じ定数と関数を読むので、規則を 2 か所に書かずに済む。振る舞いは変えない。`restart_drop_rule` の条件つきの集合（`aws-key`）は、今の `restart_env` と同じく、呼び出し元か計画を始めた時に保存した環境のどちらかが AWS を提供元に選んでいるときだけ外す
- **満たす受け入れ条件:** 5591:6、5591:10、5591:11
- **進め方:** 表に `secret: true` の行を足しても子の環境が変わらないテスト（条件 6）と、`restart_env` の外す集合が `restart_drop_rule` と一致するテストを先に書く。`aws-key` の変数は、呼び出し元だけが AWS を選んだとき・保存した環境だけが選んだとき・両方が選んだときに外れ、どちらも選ばないときに残ることを確かめる。条件 10・11 は今のテストのまま通り続けることを確かめる

### Task 4: ペインで最初に動き、受け取った環境で `bin/ndf` を起動し直す受け取りの側を作る

- **対象ファイル:** `plugins/ndf/bin/env_receive.py`、`plugins/ndf/tests/domains/relay/test_env_handoff.py`
- **変更内容:** 標準ライブラリだけで、引数の読み取り・受け取り・exec に渡す環境の組み立てを書く。受け渡しの形（ヘッダーの長さ・応答のバイト）はこのファイルだけが持つ。大きさの上限は、生の環境（`ENV_BYTES_MAX`。`env_bytes` で数える）と JSON の本体（`FRAME_BYTES` = 6 × `ENV_BYTES_MAX` + 16）で分け、JSON は `ensure_ascii=True` で書く。受け渡しの上限とは別に、OS が exec できるかを確かめる `exec_fits` も置く。合計の上限は、Linux のカーネルと同じ式（`max(min(スタックの上限 ÷ 4, 6,291,456), 131,072)`）で、1 つの文字列の上限は `32 × ページの大きさ` である。`ENV_BYTES_MAX` は、Linux の `execve` が受け付ける文字列の合計の最大の 6,291,456 バイトにし、OS が受け付ける環境を受け渡しの上限で断らない。受け取りは、環境のフレームを読んだ後、`ACK` を返す前に、`ready` の中で、ペインの 6 つの変数を足した最終の環境を作り、スタックの上限のソフトの値を、ペインのコマンドの引数で受けた依頼したプロセスの値（`Args.stack`）にそろえ（`fit_stack`。ハードの値が低ければハードの値まで）、そろえた後の上限と最終の環境で `exec_fits` を確かめ直す。収まらなければ `ACK` を返さずに終わる。`exec_fits` を使う側は Task 8 の `hub.spawn`・`hub.restart` である
- **満たす受け入れ条件:** 5591:2、5591:5、5591:14
- **進め方:** exec と本物のソケットを差し替え、受け取った環境に tmux の 6 つの変数だけが足されること、制御文字とサロゲートだけからなる、生の大きさがちょうど `ENV_BYTES_MAX` の環境が `FRAME_BYTES` を超えずに受け取れること、起動の許可の前の切断では exec しないことを先にテストで書く。続けて、合計が 5 MiB（4 MiB を超え、1 つの変数は 131,072 バイト未満）の環境が送る側の上限で断られずに受け取れること、偽のソケットに書かれる順が環境のフレームの読み取り → `setrlimit` → `ACK` であること、ペインの変数を足すと収まらない環境では `ACK` が書かれず exec しないことを書く

### Task 5: 依頼したプロセスが短いパスのソケットで環境を 1 回だけ渡す送り手を作る

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/env_handoff.py`、`plugins/ndf/tests/domains/relay/test_env_handoff.py`
- **変更内容:** ソケットを置くディレクトリの決め方・待ち受け・環境の送信・ペインのコマンドの組み立てを書く。受け渡しの形は Task 4 のファイルを読み込んで使う
- **満たす受け入れ条件:** 5591:2、5591:14
- **進め方:** `socket.socketpair` で Task 4 の受け取りと組にし、名前の不一致・期限 D の超過・許可の後の切断の扱いを先にテストで書く

### Task 6: tmux のソケットのパス・ディレクトリ・最小の環境・接続のコマンドを作る部品を足す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/tmux.py`（`socket_path`・`socket_dir`・`minimal_env`・`resolve_exe`・`attach_command`）、`plugins/ndf/src/ndf/testing/slots.py`（`allowed_env`・`LOCALE_CATEGORIES`）、`plugins/ndf/contracts/domains/env.json`（`LC_*` の行の説明）、`plugins/ndf/docs/contracts/env.md`（`ndf check --write-spec` で作り直す）、`plugins/ndf/tests/domains/relay/test_relay_tmux.py`
- **変更内容:** 詳細設計書の「tmux の呼び出し」のうち、`Tmux` のクラスの外の 5 つの関数を足す。この Task で既定の環境が変わるのは、テストのコマンドの経路だけである。`allowed_env` は既にテストのコマンドを起動する処理から呼ばれているので、Task 6 で、テストのコマンドへ既定で渡す `LC_` で始まる変数を、ロケールの区分の名前（`LOCALE_CATEGORIES`）だけに限る。前方一致のままだと、`LC_` で始まる名前の秘密も渡るためである。同じ単位で、環境変数の表の `LC_*` の行の説明をこの規則に直し、`ndf check --write-spec` で `env.md` を作り直す。`minimal_env` は変数の選び方を自分で書かず、`testing.slots.allowed_env` を `allow` なしで呼ぶ。tmux の操作がこの規則を使い始めるのは、`minimal_env` を呼ぶ側を足す Task 8 である。ほかの 4 つの関数も、使う側は Task 8 で足す。別の利用者が tmux の接続先を差し替えられない条件は `socket_dir` だけが持つ。`safe_dir(use="tmux")` はほかの利用者の権限だけを禁じるので、`socket_dir` は、グループが書き込みと検索の両方をできるディレクトリも断る。同じグループの別の利用者がソケットを差し替えると、NDF の起動・停止・片付けのコマンドがその利用者の tmux のサーバーへ送られるためである。Task 8 では、起動・停止・片付け・回復・接続のコマンドの組み立ての前に、既にソケットのファイルがある場合も必ず `socket_dir` を通す
- **満たす受け入れ条件:** 5591:2、5591:6
- **進め方:** `tmux-<uid>` が無いときに `0700` で作ること、シンボリックリンク・所有者の違い・ほかの利用者の権限・グループが書き込みと検索の両方をできる権限（`0770`・`0730`）・別の利用者が差し替えられる `TMUX_TMPDIR` の祖先で断ること、ソケットのファイルが既にあっても同じ確かめで断ること、`minimal_env` が表の `secret: true` の行によらないこと、作り物の秘密 `LC_FAKE_TOKEN` が `minimal_env` にも `allowed_env` にも入らず、`LC_ALL`・`LC_CTYPE` は入ること、`resolve_exe` がシンボリックリンクの直後の `..` を文字列の上で畳まず、OS がたどった先と同じファイルを指すこと（詳細設計書の `resolve_exe` のテストの行）、`attach_command` の形を先にテストで書く

### Task 7: 起動と再起動は依頼したプロセスだけが処理する

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/hub.py`（`submit`・`drain`・`_owner_of`・`_triage`・`stop`・`REQUESTS_DIR`）、`plugins/ndf/src/ndf/domains/relay/cli.py`（`_stop_one`）、`plugins/ndf/tests/domains/relay/test_relay_hub.py`
- **変更内容:** 受付箱を `requests-v3` に替え、リクエストに依頼したプロセスの識別を載せる。`_triage` が処理・残す・断るを決める。リクエスト元が終わったリクエストは、結果のファイルを作らずに `hub-log.jsonl` に書く。今の起動の経路（`-e`）のままで働く。マーカーの集合は Task 8 で渡すので、この時点では空にする。停止の受付も同じタスクで変える。`cli._stop_one` は停止シグナルのファイルを置かずに `hub.submit` で依頼するだけにし、`hub.stop` が受付箱の順で処理が来た時に、今の `ctx.tmux.has` で tmux の中か外かを判定してからシグナルを置く。残した停止のシグナルが先に置かれないようにするためで、判定は Task 8 で `lane_server` に替える。tmux の外のラッパーへの停止は、順番が来た時点でシグナルのファイルを置いてすぐ返し、今の `hub.stop` の tmux の停止とラッパーの錠が空くまでの待ちを通らない。待ちを通すと、`ndf relay stop --all` が端末で直接起動した会話の終了まで返らず、続くラッパーへの通知が遅れるか、タイムアウトするためである。tmux の中のラッパーは今のとおり止めて錠が空くまで待つ
- **満たす受け入れ条件:** 5591:15
- **進め方:** 2 つのプロセスのリクエストがあるとき自分のものだけを処理すること、残した再起動と同じレーンへの停止も残すこと、終わったプロセスのリクエストを断ることを先にテストで書く。停止は、`cli._stop_one` を通る公開の CLI の入口 `ndf relay stop --all`（`cli.main` に引数を渡してプロセスの中で呼ぶ）から依頼し、再起動を残している間は停止シグナルのファイルが無く、再起動の後に順番が来てから置かれることを確かめる。同じ入口で、tmux の外のラッパーへの停止が、偽の時計を進めずにシグナルのファイルを置いて返り、錠を持ったままのラッパーがいても次のラッパーの停止へ進むことも確かめる

### Task 8: レーンの起動をソケットでの受け渡しへ切り替え、失敗の片付けを排他の外で行う

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/tmux.py`（`Tmux` のクラス（`Tmux.stop_pinned` を含む）と `classify_listing`・`classify_kill`・`classify_stop`・`new_session_args`・`SOCKET`）、`plugins/ndf/src/ndf/domains/relay/hub.py`（`spawn`・`_spawn_admitted`・`restart`・`stop`・`_launch`・`_confirm`・`spawn_env`・`listing`・`lane_server`・`drain`・`_over_cap`・`_settle_cleanups`・`_run_cleanup`・`_retry_orphan`・`_recover_launch`・`_start_verdict`・`ensure_sweeper`・`sweep`・`reap`・`_stop_outcome` と `Context`・`Outcome`）、`plugins/ndf/src/ndf/domains/relay/registry.py`（`mark_cleanup`・`clear_cleanup`・`cleanups`・`add_orphan`・`drop_orphan`・`orphans`）、`plugins/ndf/src/ndf/domains/relay/procinfo.py`（`lock_holder`・`process_state`）、`plugins/ndf/src/ndf/domains/relay/cli.py`（`hub_context`・`_under_admit_lock`・`_parser`・`main`・`_stop_all`。副命令 `ndf relay sweep --lock-fd <番号>` の登録）、`plugins/ndf/src/ndf/progress/lane/machine.py`（`count`・`_admit_lock`・`admitted`・`recounted`・`Go`）、`plugins/ndf/src/ndf/progress/lane/launch.py`（`Seat`・`replace`・`_spawn`・`_relay`・`_run`）、`plugins/ndf/src/ndf/core/durable_locks.py`（`admit_lock`）、`plugins/ndf/src/ndf/progress/plan/run.py`・`plugins/ndf/src/ndf/progress/plan/run_leave.py`（`go` から `launch.Seat` へ `admit_fd` を渡す。`run_leave` では `_launch_leave`・`_reserving`・`machine.recounted` へ渡す関数も中継する）、`plugins/ndf/src/ndf/progress/plan/run_seat.py`（`continue_launch` と `retry_without_seat` が `admit_fd` を受ける。`retry_without_seat` の `again` と `counted` のある分岐が `go` へ中継する）、`plugins/ndf/tests/progress/test_plan_run_seat.py`、`plugins/ndf/tests/progress/test_plan_run_leave_order.py`、`plugins/ndf/contracts/causes/stop_unconfirmed.json`（新設）、`plugins/ndf/src/ndf/domains/relay/stop_signal.py`（`location_stop`・`has_stop`・`holder_token`）、`plugins/ndf/src/ndf/domains/relay/wrapper.py`（停止シグナルを読む箇所）、`plugins/ndf/src/ndf/domains/relay/wrapper_launch.py`（claude を起動する直前の停止シグナルの確かめ）、`plugins/ndf/skills/development-workflow/references/relay.md`、`plugins/ndf/skills/development-workflow/references/relay-background.md`、`plugins/ndf/tests/domains/relay/test_relay_tmux.py`、`plugins/ndf/tests/domains/relay/test_relay_hub.py`、`plugins/ndf/tests/domains/relay/test_relay_cli_parse.py`、`plugins/ndf/tests/domains/relay/test_relay_cli_seats.py`、`plugins/ndf/tests/progress/test_lane_machine.py`
- **変更内容:**
  - tmux のどの操作も、所属先のソケットの絶対パスと最小の環境で打つ。起動は、一時の名前での作成・印付け・名前の付け替え・ステータス行の設定を 1 回のコマンド列で打つ。`new_session_args` と `-e` を消す
  - `spawn_env` の空文字を入れる行を消す。再起動と置き換えでは、tmux のソケットのディレクトリと受け渡しのソケットを用意してから、動いているレーンを止める
  - `_launch` は、期限 D を決め、tmux を打つ前に起動中のマーカーを登録簿に書いてから、リレーハブの排他を放す。排他の外で tmux を打ち、環境を渡し、起動を確かめる。排他を取り直して登録簿を読み直してから、成功した行に `tmux_socket` と起動の印 `tmux_mark` を書く。`tmux_socket` のある行の停止・置き換え・再起動は、名前ではなく、行の `tmux_mark` と同じ印を持つセッションだけを止める
  - 本数の上限の判定（`_over_cap`）に予約済みの名前を足す。起動と置き換えの `_spawn_admitted` と再起動の `restart` は、マーカー（起動中・回復中・片付け中のどれか）を持つレーンの名前を予約済みとして `_over_cap` へ渡す。`_over_cap` は、動いているラッパーの名前・`held`・予約済みの名前の和集合から置き換える対象を除いた数で判定する。判定と起動中のマーカーの保存は、排他を放さずに続けて行う（詳細設計書の `_spawn_admitted`・`restart`・`_over_cap` の行）。マーカーの保存だけを入れると、残り 1 枠で別の名前の起動が重なったときに、両方が同じ空き枠を使うためである
  - マシンの起動の排他（`parallel/admit.lock`）を持つ範囲を、起動の枠を予約するまでに縮める。今の `cli._hub` は、通常の起動と再起動で `_under_admit_lock` が `hub.submit` の結果を受けるまで起動の排他を持つので、`hub.lock` を放すだけでは別の名前の通常の起動が進まない。そこで、`Context` に起動の排他を放す関数（既定は何もしない）を足し、`cli._under_admit_lock` が自分の持つ排他を放す関数を渡す。`_launch` は、起動中のマーカーを保存した直後、`hub.lock` を放す前にそれを呼ぶ。マーカーを保存した時点で、そのレーンは上の規則で枠を予約しているので、排他を放した後に判定する別の起動はその枠を使えない。計画の起動の許可（`progress/lane/machine.count`）もこの枠を数えるように、`listing` の行にマーカーを持つかを載せ、`count` はマーカーを持つ行を動いているラッパーと同じく 1 本に数える。`_triage` が依頼を残したときは、理由が同じ名前のマーカーでも、同じ名前の先の依頼でも、`submit` はその時点で同じ関数を呼んで起動の排他を放し、排他なしで順番を待つ。マーカーを理由にするときだけ放すと、排他を放して待つ先の依頼の後に、同じ名前の後の依頼が排他を取り、先の依頼を理由に残されたまま排他を持ち続ける。先の依頼は排他を取り直せず、2 つが互いを待つためである。待っている間に、ほかのレーンが待機から戻ったり、起動を終えてマーカーが消えたりしうるので、依頼に載せた `held`・`standby` は古くなる。そこで、順番が確定したとき（受付箱で自分より前に同じ名前の依頼もマーカーも無いと、排他なしで登録簿と受付箱を読んで分かったとき）に、依頼元は `hub.lock` を取る前に起動の排他を取り直し、`_lane_seats` で `held`・`standby`・`held_unknown` を 1 回だけ読み直して依頼を書き換えてから処理する。順番の確かめを何度繰り返しても、`_lane_seats`（`ndf lanes seats` を子のプロセスで起動して計画の状態を読む）は呼ばない。費用は、残された依頼 1 件につき `ndf lanes seats` の起動 1 回で、残されなかった依頼には増えない。待っている依頼は、自分より前の依頼とマーカーが消えるのを待つだけでなく、消す処理も自分で進める。先の依頼元が `admit.lock` を持たずに終わると、その依頼を断る処理と、期限 D を過ぎたマーカーの回復は `drain` の中にしか無く、ほかの依頼が来なければ誰も `drain` を呼ばないためである。そこで、順番の確かめで、前にあるのが依頼元の終わった依頼か、段階の表で引き継げるマーカー（`launch` で依頼元が終わり期限 D を過ぎた・`recover` か `cleanup` で担当が終わったか `work_deadline` を過ぎた）だと分かったら、待っている依頼元は起動の排他を取らずに `hub.lock` だけを取り、回復だけを行う `hub.reap` を呼ぶ。`reap` は `drain` と同じ `_triage` と `_settle_cleanups` で、依頼元の終わった依頼を断り、マーカーを引き継いで排他の外で `_recover_launch`・`_run_cleanup` を行う。受付箱の依頼は 1 件も処理しない（自分の依頼も含め、新しい起動・再起動・停止を許可しない）。新しい起動の許可は、今のとおり起動の排他を取り直した後の `drain` だけが行う。`reap` を呼ぶのは前にあるものが引き継げると分かったときだけなので、先の依頼元が生きて処理している間は `hub.lock` を取りに行かない採らなかった案: ハブが自分で数えられる値（動いているラッパーとマーカー）だけで判定し、読み直さない（計画の実行中の行を持つが、ラッパーの落ちたレーンと待機中のレーンを数えられず、#5151 の上限の判定が崩れる）。採らなかった案: 順番の確かめのたびに読み直す（待つ間ずっと子のプロセスの起動が続く）。排他を取る順（起動の排他 → `hub.lock`）は今と同じなので、互いに待ち合うことは無い。本数の最後の判定は、その後に `hub.lock` の中で、読み直した値と予約した枠で行う。計画の置き換えの起動（`machine.admitted`・`machine.recounted` の中の `go`）も同じ時点で排他を放せるようにする。計画は親のプロセスで起動の排他を持ったまま、`launch.replace` で子の `ndf relay spawn --replace` を打つ。そこで、親は排他を持つ記述子を `pass_fds` で子へ渡し、`--admit-fd <番号>` で番号を伝える。記述子の受け渡しの道筋は次のとおりである。`durable_locks.admit_lock` は、今は何も返さない（`None`）ので、排他を持つファイルの記述子の番号を返すように変える。`machine._admit_lock` はそれを受け、`machine.admitted`・`machine.recounted` は `go` の引数 `admit_fd` で渡す（型 `Go` に足す）。`go` を作る側（`plan/run.py`・`plan/run_leave.py`）は、それを `launch.Seat` の `admit_fd` に入れる。席の記録が無いレーンの続きの起動（`plan/run_seat.py` の `retry_without_seat`）では、`machine.admitted` に渡す `again` が受けた値を元の `go` に中継するので、`again` も `admit_fd` を受けて `go` へそのまま渡す。待機から戻るレーンの続きの起動（`run_leave._launch_leave`）は `again` を通らない。`machine.recounted` と `machine.admitted` の中の `_reserving` が、排他の中で数えた `counted` と排他の記述子を `_launch_leave(spec, act, counted, admit_fd)` に渡し、`_launch_leave` は `run_seat.continue_launch(..., counted, admit_fd=admit_fd)` を呼ぶ。`continue_launch` は初回の `go(*counted, seated=True, admit_fd=admit_fd)` に渡し、席が無いときの `retry_without_seat(..., counted, admit_fd=admit_fd)` も、`counted` がある分岐の `go(*counted, admit_fd=admit_fd)` に同じ値を渡す。`_launch_leave` の中の `go` は受けた値を `launch.Seat` の `admit_fd` に入れる。`launch.replace` は `admit_fd` があれば `--admit-fd <番号>` を足し、`_spawn`・`_relay`・`_run` を通して `subprocess.run` の `pass_fds` へ渡す。子の `cli._hub` は、その記述子に `flock(LOCK_UN)` を打つ関数を `Context` の排他を放す関数にする。`flock` の排他は開いたファイルに付くので、子が放せば親の排他も外れる。親が後で記述子を閉じても害は無く、子が放す前に終わっても、親が閉じた時点で外れる
  - `stop` の tmux の内外の判定（Task 7 の `ctx.tmux.has`）を `lane_server` に替える。`Tmux.has` は、ある・無いと確かめた・確かめられないの 3 つを返す形に変える。登録簿に行もラッパーの錠も無いレーンは、どのセッションも止めず、両方の候補で無いと確かめたときだけ「動いていない」とし、それ以外は `precondition` を返す。登録簿に所属先が無いレーンは、ロックを実際に持つプロセスを `procinfo.lock_holder` で特定し（`wrapper.json` の PID・argv の照合・`lock_held`。Linux ではさらに `/proc/locks` と一致を確かめ、macOS では `/proc/locks` を使わずに前の 3 つで決める。規則は詳細設計書の `lane_server` の判定表と `procinfo.lock_holder` のテストの行）、そのプロセスとペインの対応を確かめる。確かめられなければシグナルもセッションの停止も行わない
  - `Tmux.has` の今の呼び出し元（`hub._spawn_admitted`・`hub.stop`・`hub._confirm`。`cli._stop_one` は Task 7 で消える）を、3 つの値に合わせて直す。新しいレーンの起動は `absent` で進め、`present` で「既に動いている」と断り、`unconfirmed` で `precondition` を返す。`_confirm` は `present` だけを起動の確認に数える（詳細設計書の「`Tmux.has` の呼び出し元の移行」）。`Tmux.has` と片付けの一覧の取得と `Tmux.stop_marked` は、先にソケットのファイルを `lstat` で読み、無ければ tmux を打たない。`Tmux.has`（登録簿に行も錠も無いレーン）は、ソケットが無ければ `absent` とする。片付けと登録済みのレーンの停止は、ソケットが無いだけではセッションが無いとせず、起動したサーバーのプロセスが終わったと確かめたときだけ無いとする（詳細設計書の「サーバーの識別」）
  - 失敗の片付けは、排他の中でマーカーを片付け中に書き換えてから排他を放し、排他の外で、印を確かめて止める。結果は、止めた・対象が無い・確かめられないを分けて完了の記録 `settled/<ID>.<claim>.json` に書き、次の `drain` が完了の手順でマーカーと記録を消す。止めた・対象が無いの分け方は、通常の片付けと回復で同じ関数（`tmux.classify_listing`・`classify_kill`）を使う
  - 確かめられなかったときは、ソケット・tmux の実行ファイル・起動の印・一時の名前を、行の片付け未確認の記録（`orphans`）に移す。記録を足した `drain` が、`hub.ensure_sweeper` で、切り離した片付けのプロセス（`ndf relay sweep --lock-fd <番号>`。動いていなければ起動する）に再試行を任せる。片付けのプロセスは、排他を持つ記述子を受け継いで起動するので、2 本は動かない。`cli` に副命令 `sweep` と引数 `--lock-fd` を登録し、受けた記述子で `hub.sweep` を呼ぶ。ログは既存の `hub-log.jsonl` にだけ書く
  - 片付けのプロセスは、後の依頼が無くても、次に試してよい時刻（`retry_at`）を過ぎた記録を 1 件ずつ、起動の印で再試行する（`_retry_orphan`）。止めたか対象が無いと確かめた記録は消す。`retry_at` が null の記録は再試行の候補にせず、保留の確かめの時刻（`check_at`）だけで次の確かめを予約する。通知の無い間は、候補の時刻と `check_at` のうち最も早い時刻まで眠る
  - 既にあるセッションに打つ一覧の取得と停止は、同じ 1 回の呼び出しの先頭に `display-message -p 'ndf-server #{pid}'` を付けて応答したサーバーの PID を読み、起動時刻と合わせて記録したサーバーかを照らし合わせる。一覧は `display-message -p 'ndf-server #{pid}' \; list-sessions -F '#{session_id} #{@ndf_start} #{session_name}'` にそろえる。分け方は `classify_listing`・`classify_kill`・`classify_stop` の 3 つの関数だけが持ち、記録したサーバーの識別と生死を読む部品を受け取って、`stage` を含む `Observed` を返す。一度分かった識別は置き換えない。ソケットのファイルが無いときや別のサーバーの一覧しか読めないときは、記録したサーバーのプロセスが終わったと確かめたときだけ対象が無いとし、そうでなければ記録を残す。プロセスの生死は、終わった・生きている・確かめられないの 3 つに分ける
  - 再試行の間隔と保留は、詳細設計書の「再試行の間隔」の表に従う。サーバーの応答が無い記録は、間隔を倍にして最大 1 時間とし、記録を作ってから 24 時間を過ぎたら保留にして tmux での再試行をやめる。エラーの応答を受けた記録は、3 回続けば保留にして 1 日 1 回の再試行にし、さらに 7 回続けば tmux での再試行をやめる。記録したサーバーに届かない記録は、tmux での再試行をしない
  - 保留の記録が再試行へ戻るか片付く条件と、応答の無かった記録を前倒しする条件は、詳細設計書の「片付けへ戻る条件」の表だけに従う。表の 5 つは、同じソケットでの起動の確定（応答の無かった記録の前倒し）・記録したサーバーの終了（記録を消す）・ソケットの識別の変化（再試行に戻す）・サーバーの識別もソケットも無い状態が消えた時刻から 24 時間（休止にし、確かめた状態を通知する）・休止の記録のソケットの再出現（再試行に戻す）である。同じサーバーでの別のレーンの起動や停止の成功では、エラーの応答を受けた記録を再試行に戻さない
  - 片付けのプロセスは、休止でない記録（保留の記録を含む）が 1 件も無くなれば終わる。休止の記録だけが残ったときも終わる。休止の記録は `retry_at` も `check_at` も持たず、次に起きる時刻が無いためである。休止の記録のソケットが現れたら、次の `drain` が休止を解いて `ensure_sweeper` で起動し直す（詳細設計書の「片付けへ戻る条件」の 5 行目）。保留の記録が残る間は、`check_at` ごとの確かめのために終わらない
  - `_retry_orphan` の完了の記録には、観測したソケットの識別（無ければ null）を必ず書き、サーバーの識別は記録に値が無いときだけ書く。片付けのプロセスと `drain` は同じ規則で反映し、完了の記録に無いサーバーの識別を、記録の値を消す意味に取らない
  - `unconfirmed` の反映は、回数と次回の時刻の更新と同じ保存で記録の `claim` を消す。`ndf relay ls` に記録を出す。`ndf relay stop <名前>` は記録を扱わず、記録の片付けは自動の再試行だけが行う
  - 依頼元が中断した起動は、排他の中で回復の担当を確定するだけにし、tmux の一覧の取得と `_confirm` と同じ起動の判定（`_start_verdict`）は排他の外で行う
  - 起動に使う tmux の実行ファイル（解決済みの絶対パス）を起動中のマーカーと成功した行の `tmux_exe` に書き、回復・片付け・既にあるレーンの停止はその実行ファイルで打つ。新しいセッションは依頼したプロセスで解決した実行ファイルで作り、解決できなければ動いているレーンを止めない。一覧の各行の `attach` は行の実行ファイルで組む。手順書の接続の案内をそれを打つ形にする
- **満たす受け入れ条件:** 5591:5、5591:6
- **進め方:** 条件 2・14 は、通常の入口がまだ Redmine のキーを取り除くこの版では満たせないので、Task 2 で達成とする。この Task では、その前提になる、ソケットでの受け渡しと、先に起動したシェルの値が後のレーンに混ざらないことを単体で確かめる。偽の `runner`・偽の tmux・偽の時計で、次を先にテストに書く
  - どの操作にも `-S <絶対パス>` と `-f /dev/null` があり、`-L` と `-e` と秘密の値が無いこと
  - 渡した環境に、依頼元の任意の変数（作り物の秘密の変数 `NDF_TEST_UNLISTED_TOKEN` を含む）が同じ値で入ること。通常の入口では Task 2 を入れるまで `ndf.__main__` が Redmine のキーを取り除くので、Redmine のキーがレーンに届くことはここでは確かめない。続けて別の環境の依頼元から別のレーンを起動すると、先の依頼元にだけあった変数（作り物の `STALE`）が後のレーンの環境に無いこと
  - 失敗の片付けの順（接続を閉じる → ソケットを消す → 印を確かめてこの起動のセッションを止める）と、片付けの tmux の呼び出しの合計が `Tmux.timeout` 1 回分を超えないこと
  - 所属先が決まらないときに、何も止めず、停止シグナルのファイルも置かないこと
  - 新しいレーンの起動が、`ndf-lanes-v2` のソケットのファイルが無い状態でも、セッションの無いサーバーでも通り、tmux の有無を確かめられないときは `precondition` で断ること。ソケットのファイルが無い候補には `runner` を呼ばないこと
  - `failed` が 3 回続いた記録が保留になり、1 日ごとの再試行が 7 回続けて失敗すると選ばれなくなること。`retry_at` が null の記録があっても、ほかの記録の再試行が進むこと
  - ソケットのファイルが消えても、サーバーのプロセスが生きているか確かめられなければ記録が残り、ソケットが現れると印で再試行し、サーバーのプロセスが終わると tmux を打たずに記録が消えること。同じパスの別のサーバーの一覧に印が無くても、記録を消さないこと。サーバーの識別もソケットも無い記録は、消えずに休止になること
  - 一覧と停止のどの呼び出しも先頭に応答元の名乗りがあり、別のサーバーが応答したときは、印の無い一覧・`can't find session`・`ndf-mark-mismatch` のどれでも、記録したサーバーが終わったと確かめられなければ `unconfirmed` になること。`kill_marked` の `ndf-mark-mismatch` を `stopped` にしないこと。回復の 1 回の一覧から名前とサーバーの識別を受け取り、`started` の行に `tmux_server` が残ること。サーバーの識別もソケットも無い記録が、ソケットが消えた時刻から 24 時間で休止になり、ソケットが現れると `drain` で再試行に戻ること
  - 同じサーバーで別のレーンの起動や停止が成功しても、エラーの応答を受けた保留の記録の `retry_at` が変わらないこと
  - 完了の記録の `socket_id` と `server` が、片付けのプロセスと `drain` のどちらの反映でも同じ規則で写り、`server` の無い完了の記録で記録の値が消えないこと
  - 登録済みのレーンの停止・再起動・置き換えで、ソケットのファイルが無いだけでは「動いていない」とせず、起動したサーバーのプロセスが終わったと確かめられなければ `precondition` を返し、行の状態を変えないこと
  - `tmux_socket` のある行の停止が `Tmux.stop_marked` の 1 回の呼び出しで済み、`list-sessions` を打たないこと
  - 通常の起動の成功で、`new-session` の出力の PID と偽の `Procs.start` の起動時刻が行の `tmux_server` に保存されること。その後にソケットが消えても、偽の `Procs.state` が `ended` なら `restart` が進むこと
  - 新しい起動と置き換えのそれぞれで、依頼元が `GO` の後に終わったときの回復の `started` が、通常の成功と同じ `cwd`・`args`・`role`・`plan`・`seat`・`version` の行を保存し、行にあった `orphans` が残ること
  - マーカーか片付け未確認の記録しか無い行が、`listing` で `registered: false` になり、`restart` は「登録簿に無い」で断り、`lane_server` は登録簿の行が無いときの判定に進むこと（`registry.lane_row`）
  - `tmux_socket` のある行への停止で、`stop_marked` が `stopped` を返した後にだけ、行の `tmux_mark` を宛先にした通知（`stop.mark-<印>`）が置かれ、`stop` は置かれないこと。同じ名前で別の印を持つラッパーは、ラッパー本体（`wrapper.py`）でも claude を起動する直前（`wrapper_launch.py`）でも、その通知で止まらないこと。ラッパーの起動の後に宛先の違う通知が届き、その後に利用者が `stop` を `touch` したとき、ラッパーが止まること（`touch` が既にあるファイルの中身を変えなくても、手動の停止が届く）。`absent`・`foreign`・`unconfirmed` ではシグナルのファイルが置かれないこと
  - 旧版の登録行で、レーンのロックが取られていないときは、`restart` が旧サーバーに tmux を打たずに後継を新サーバーで起動し、`stop` が何も止めずに「動いていない」と返すこと
  - `attach` のコマンドが、`tmux_socket` のある行では、サーバーの PID と起動の印を `if-shell -F` の条件に含めてセッションの ID で接続する形になり、`tmux_server`・`tmux_session`・`tmux_mark` のどれかが null の行は `attach` が None になること
  - 通常の起動で `Started.server` が分かると、`GO` を送る前にマーカーの `server` に保存されること
  - 回復の旧担当が終わっていても、停止の予告（`settled/<ID>.<claim>.kill`）が残っていれば、片付け中として引き継ぎ `started` を書かないこと
  - `exec_fits` が理由を返す環境の置き換えと再起動が、ラッパーのロックが取られているとき、動いているレーンを止める前に `precondition` で断られること。旧ラッパーが終わってロックの無い登録行を 400 KiB の環境で再起動すると、依頼したプロセスの上限で確かめて後継が起動すること。止める前の確かめ（予備 4,096 バイトを含む）を下限ちょうどで通った環境が、ペインの 6 つの変数を実際のバイト数で足した `ready` の確かめ（予備 0）でも通ること。新しい起動の `limit` が依頼したプロセスのスタックの上限からカーネルと同じ式（`max(min(上限 ÷ 4, 6,291,456), 131,072)`）で決まり、64 KiB ページでスタックが小さいときは 131,072 になること。環境と引数が 131,072 バイトの下限に収まる依頼では、`Tmux.has` と前処理の tmux の呼び出しの回数が変わらないこと。依頼したプロセスのソフトの値が 8 MiB で環境と引数が 400 KiB の再起動と置き換えが、`ndf-lanes-v2` のソケットの有無によらず下限で判定され、tmux を打たずに、動いているレーンを止めずに `precondition` で返ること。同じ大きさの新しい起動は依頼したプロセスの上限で確かめて進むこと（詳細設計書の「実行する側の上限をそろえる」）
  - 停止・再起動・置き換えのどれでも、既にあるレーンを止める呼び出しの結果が `unconfirmed` のとき、停止が実行されなかったと確かめられた場合（tmux を打たなかった・名乗りの無い接続の失敗・別のサーバーの応答）だけ `precondition` を返し、それ以外（タイムアウト・名乗りの後の切断・ほかの失敗）は `Observed.maybe_ran` が真になって `stop_unconfirmed` を返し、どちらでも後継を起動しないこと。`Observed` を `maybe_ran` を渡さずに作ると偽になり、`classify_listing`・`classify_kill` の結果では常に偽であること。`tmux_socket` のある行では、止めようとしたセッションが元の印で片付け未確認の記録に移り、その後に同じ名前の後継が登録されても、片付けのプロセスが後継のセッションに停止を送らないこと。`cli.main` に `relay stop <名前>` を渡してプロセスの中で呼ぶと、結果の JSON の原因の種類が `stop_unconfirmed` になること（`contracts/causes/stop_unconfirmed.json` が無いと `result.stopped` が断る）。`cli.main` に `relay stop --all` を渡し、停止が未確認のレーン・停止を断られたレーン・止まったレーンが混在するとき、結果の JSON の項目の `cause` がそれぞれ `stop_unconfirmed`・`precondition`・null になり、`metrics.stop_unconfirmed` が 1 で、全体の原因の種類が `refused` になること。未確認のレーンだけが失敗したときは全体が `stop_unconfirmed` になること
  - 回復の `started` の完了の記録に `session_id` があり、片付けのプロセスと `drain` のどちらが反映しても行に同じ `tmux_session` が残ること
  - 回復の旧担当の停止の予告が、引き継いで片付け中に書き換えた保存の後に消え、その間で中断しても次の `drain` が消すこと。`recover` のままの間は残ること
  - 旧バージョンの行と登録簿に無くロックがあるレーンの所属先を調べる呼び出しが読み取りだけで（`set-option` を含まず）、候補の両方のサーバーの、利用者が作った同じ名前のセッションの設定を変えないこと。停止が `Tmux.stop_pinned` で打たれ、`if-shell -F` の条件にサーバーの PID・セッションの ID・名前・ペインのプロセスの PID が入って、どれか 1 つが違う偽のサーバーでは `kill-session` が実行されず、確かめた後に同じ名前で作り直したセッションと、名乗りの PID が違うサーバーのセッションを止めずに `precondition` を返すこと
  - `Pinned` と `Outside` への停止が `stop.holder-<PID>-<起動時刻>` の通知になり、宛先の `wrapper.json` に `stop_notice: true` が無いとき（同じ `version` の値でも）だけ中身の空の `stop` も置かれ、新しいラッパーが `starting` から `running` と待機へ状態を変えて `wrapper.json` を書き直した後でも `stop_notice: true` が残り、その後の停止で `stop` が置かれないこと、`wrapper.json` を読めないときは何も置かれずに `precondition` が返り、`Pinned` では `stop_pinned` が `stopped` を返した後にだけ置かれること。照合の失敗（`ndf-name-mismatch`）と停止の未確認ではファイルが置かれず、どちらの場合も、同じ名前で別に起動した後継のラッパー（PID か起動時刻が違う）が、ラッパー本体でも claude を起動する直前でも止まらないこと
  - `work_deadline` を過ぎた回復中のマーカーを、旧担当が生きているか生死が `unknown` のときは片付け中として引き継ぎ、新しい担当が `started` を書かないこと
  - 生の大きさが `ENV_BYTES_MAX` を超える環境の置き換えと再起動が、動いているレーンを止める前に `precondition` で断られること
  - `attach` が None の行の `attach_reason` が、所属先が分からない・旧版の行で対応を確かめられない・登録簿に行が無い・ソケットの安全を確かめられないで `unknown_server`・`legacy_row`・`unregistered`・`unsafe_socket` に分かれること。旧版の登録行で、偽の `/proc/locks` でロックを持つラッパーが一覧を取るプロセスで解決した `ndf-lanes` のサーバーのペインにいれば、そのサーバーの PID・セッションの ID・ペインを照合し、照会に使った実行ファイルとソケットで `attach-session -E` する `attach` になること。ロックを持つラッパーが別の `TMUX_TMPDIR` のサーバーにいれば、そちらに同じ名前のセッションがあっても `legacy_row` になり、`ndf-lanes-v2` は照会しないこと。`cli._lane_seats` が読む一覧（`attach` を渡さない `listing`）では、旧版の行があっても tmux を打たず、`attach` と `attach_reason` を作らないこと。登録簿に行の無いラッパーと片付けの記録だけの行は `unregistered` になること。旧版の行が無い一覧では tmux を打たないこと。名前だけで接続するコマンド（`attach -t`）がどの行にも載らないこと
  - `tmux_socket` のある行の停止・置き換え・再起動で、同じパスに作り直したサーバーにある、行の `tmux_mark` と印の違う同じ名前のセッションを止めないこと
  - 登録簿に行もラッパーの錠も無いレーンで、同じ名前のセッションが片方の候補にだけあるときも、片方の候補で有無を確かめられないときも、何も止めずに `precondition` を返すこと
  - 受け渡しと起動の確認の間（受け取り側が期限 D まで応答しないときを含む）と片付けの間に、別のレーンの依頼が進み、同じレーンへの後の依頼は残ること。マーカーを書いたプロセスが終われば次のプロセスが引き継ぐこと
  - 先のレーンが受け渡しの応答を待つ間に、別の名前の通常の起動（`cli.main` に `relay spawn` の引数を渡してプロセスの中で呼ぶ）が、起動の排他と `hub.lock` を取ってハブの結果を受けること。偽の時計と偽の起動処理で、先のレーンの期限 D を待たずに後の起動の結果が返ることを確かめる。同じ間に、計画の起動の許可（`machine.count`）が先のレーンを 1 本に数えること。先のレーンが計画の置き換え（`machine.admitted` の `go` から `--admit-fd` を付けて打つ子。子の起動は偽の `run` に差し替え、同じプロセスで `cli.main` を呼ぶ）でも、受け渡しを待つ間に別の名前の通常の起動が空き枠を使って結果を受けること
  - レーン `a` の受け渡しの間に、`a` への後の再起動が起動の排他を取って依頼し、`_triage` に残されると、その依頼元が起動の排他を放し、別の名前 `b` の通常の起動が `a` の期限 D と `a` の後の依頼を待たずに結果を受けること
  - レーン `a` への後の再起動を残している間に、待機していたレーン `w` が戻ってマーカーも消えたとき、順番が来た依頼元が起動の排他を取り直して `held`・`standby` を読み直し、`w` を待機として引かずに本数を数えること
  - 同じ名前の依頼 `p`（先）と `q`（後）で、`p` が排他を放して待ち、マーカーが消えた直後に `q` が排他を取って `p` を理由に残されると、`q` も排他を放し、`p` が排他を取り直して処理され、別の名前の依頼も進むこと（偽の時計）。順番の確かめを何度繰り返しても、偽の `_lane_seats` は順番が確定した後の 1 回だけ呼ばれること
  - 席の記録が無いレーンの続きの起動で、`machine.admitted` が `again` に渡した `admit_fd` が、元の `go` と `launch.Seat` まで同じ番号で届くこと
  - 待機から戻るレーンの続きの起動（`run_leave._launch_leave`）で、`machine.recounted` と `_reserving` が渡した `admit_fd` が、`run_seat.continue_launch` の初回の `go(..., seated=True)` と、席が無いときの `retry_without_seat` の `counted` の分岐の再実行の両方で、`launch.Seat` と偽の `subprocess.run` の `pass_fds` に同じ番号で届くこと
  - 同じ名前の先の依頼の依頼元が、起動中のマーカーを書いた後に `admit.lock` を持たずに終わり、ほかの依頼が来ないとき、待っている後の依頼が偽の時計で期限 D を過ぎた後に `hub.reap` を呼んでマーカーを回復し、先の依頼を断ってから、起動の排他を取り直して自分の依頼を処理すること。`reap` の中では受付箱の依頼が 1 件も処理されず、先の依頼元が生きている間は `reap` が呼ばれないこと
  - 計画の置き換えで、`durable_locks.admit_lock` が返した記述子が `machine.admitted` の `go`・`launch.Seat`・`launch._run` を通って、偽の `subprocess.run` の `pass_fds` と `--admit-fd` に同じ番号で渡ること
  - 所属先が登録簿で分からず前処理の tmux を 2 回打つとき、1 回目が偽の時計で時間を使うと、2 回目は残りの時間で打たれ、残りが無ければ打たずに `unconfirmed` になり、合計が `Tmux.timeout` 1 回分を超えないこと
  - 上限まで残り 1 枠で、レーン `a` の起動中のマーカーを保存して排他を放した後（`ctx.unlocked` の偽物の中）に、別の名前 `b` の起動も、止まっている登録済みのレーン `c` の再起動も、上限で断ること。`a` のマーカーが消えた後は、動いているラッパーの数だけで判定すること
  - 通常の片付けで、出力が空で終了コードが 0 でない一覧が `unconfirmed` になり、対象なしと扱われないこと
  - 確かめられなかった片付けが片付け未確認の記録に残り、後の依頼が無くても片付けのプロセスが印で止めて記録を消すこと（片付けのプロセスの起動は偽の `spawn_sweeper` に差し替え、`sweep` は偽の時計で呼ぶ）。名前の付け替えに失敗した一時の名前のセッションも止まり、同じ名前の別のセッションは止まらないこと
  - `cli.main` に `relay sweep --lock-fd <番号>` を渡してプロセスの中で呼ぶと、引数を解析し、渡した記述子で `hub.sweep`（偽物に差し替える）に到達すること
  - `silent` の記録が、作ってから 24 時間を過ぎた反映で保留になって `retry_at` が null になり、同じソケットでの起動の確定かソケットの識別の変化でだけ再試行に戻ること
  - 休止の記録だけがあり、そのソケットが現れていない間は、別のレーンの依頼の `drain` が `ensure_sweeper` で子を起動しないこと（偽の `spawn_sweeper` が呼ばれない）
  - 記録が休止になり休止の記録だけが残ると、`sweep` が偽の時計を進めずに終わること。その後に休止の記録のソケットが現れると、`drain` が休止を解き、`ensure_sweeper` で片付けのプロセスを起動し直すこと

### Task 9: 子へ渡さない変数の一覧を、環境変数の表とコードの規則から生成する

- **対象ファイル:** `plugins/ndf/src/ndf/checks/spec_render.py`（`withheld_rows`・`page_env`）、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/docs/contracts/env.md`、`plugins/ndf/tests/checks/test_spec_docs.py`
- **変更内容:** 「子へ渡さない変数」のセクションと伏せる範囲の説明を生成する。環境変数の表から列 `tmux_arg` を消し、列 `child` の説明に止めてよい 2 つの理由を書く。`ndf check --write-spec` で `env.md` を作り直す
- **満たす受け入れ条件:** 5591:7
- **進め方:** 6 つの起動の形で、関数を通して消えた変数の集合と一覧の行の変数の集合が等しく、どの行にも理由があることを先にテストに書く。止め方の値を足して生成を直さないと `CheckError` になることも書く

## レビューの単位

分け方の理由: 合わせた見込みは約 2,930 行で、上限の 1,000 行を超える。そこで、設計書の決定ごとの 3 つの流れを別の単位にし、レーンの流れは詳細設計書の依存の向き（共有の部品 → 使う側）で 4 つに分けた。どの単位も単独でテストが通り、マージした後も動く。マージの順は、途中の版で秘密が漏れない順にした。別のシェルの環境がレーンへ渡らないように、依頼の振り分けをレーンの起動の切り替えより先に入れる。Redmine の API キーが tmux のクライアントへ渡らないように、レーンの起動の切り替えを「Redmine のキー」より先に入れる（「タスク分解」の順の理由）。

どの単位も [#5610](https://github.com/devbasex/ai-plugins/issues/5610) を待たずにマージしてよい。#5610 は、リリースの手順に資格情報が渡る危険を扱う課題である（設計書の決定 7 の「出す条件」）。#5610 への依存を外すことは、2026-12-11 に利用者が設計承認ゲートで変更を求めて決めたので、反映済みである。ただし、単位「Redmine のキー」でリリースの手順へキーが渡ることは秘密に触れる判断（共通原則 C1）なので、設計承認ゲートで利用者が承認した後に限ってマージする（設計書の決定 7 の「承認の扱い」）。

レーンの流れの単位を、「Redmine のキー」を含まない版で試用するときは、通常の入口がまだ Redmine のキーを取り除く。そのため設計書の試用 A の手順 4 では、`t1`・`t3` に `NDF_TEST_UNLISTED_TOKEN` がシェル A と同じ値であり、`t2`・`t4` に `NDF_TEST_UNLISTED_TOKEN` も `STALE` も無いことだけを確かめる（シェル B からは `NDF_TEST_UNLISTED_TOKEN` を外す）。通常の入口から Redmine のキーがレーンに届くこと（条件 2）と、キーを持たないシェルから後に起動したレーンにキーが無いこと（条件 14）は、「Redmine のキー」を入れた後に、作り物のキーで手順 4 の Redmine の 2 つの変数の比較を足して確かめる。そのため、条件 2・14 は単位「Redmine のキー」で達成とする。

目安の 400 行を超える単位と、2 つのタスクをまとめた単位の理由は次のとおりである。

- 「レーンの起動の切り替え」（約 950 行）: 目安の 400 行を超える。tmux の `start` のシグネチャを変えると今のリレーハブが動かなくなるので、`Tmux` のクラスの変更とリレーハブの切り替えを分けられない。失敗の片付けを排他の外で行う処理も、切り替えが足す片付けを排他の中で行う版を作らないために同じ単位にした
- 「環境の受け渡し」（約 550 行）: 受け取りと送り手が受け渡しの形を共有し、同じテストのファイルで組にして確かめる（詳細設計書の「単体テストの観点」）ので、1 つの単位にした。新しいファイルを足すだけで、使う側はまだ無い
- 「Redmine のキー」（約 420 行）: 退行テスト（Task 1）と取り除く処理を外す変更（Task 2）を同じ単位にし、レビューする人が縛ったテストと外した行を並べて読めるようにした

行数は `git diff --shortstat <ベース>...HEAD -- . ':(exclude)uv.lock'` で数え、生成する `docs/contracts/env.md` も数える。

<!-- ndf plan units render が書き直す -->

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 環境の受け渡し | Task 4・5 | 無し | 550 | 1 | 無し | 1 |  |
| tmux の部品 | Task 6 | 無し | 200 | 2 | 環境の受け渡し（socket_dir が祖先の確かめに env_handoff の safe_dir を使う） | 3 |  |
| 依頼の振り分け | Task 7 | 無し | 340 | 1 | 無し | 2 |  |
| レーンの起動の切り替え | Task 8 | 5591:5・5591:6・5591:15 | 950 | 3 | 環境の受け渡し（_launch が env_handoff.open_listener・deliver・pane_command を呼び、ペインのコマンドが bin/env_receive.py から始まる）、tmux の部品（Tmux._run と hub が tmux.socket_path・socket_dir・minimal_env・attach_command を呼ぶ）、依頼の振り分け（ソケットで依頼元の環境を送る前に、依頼したプロセスだけが自分の依頼を処理するようにしておく。逆順だと、別のシェルの drain が依頼を拾い、そのシェルの環境をペインへ送る。同じ関数 hub.py::drain と同じテストのファイル test_relay_hub.py も触る） | 4 |  |
| Redmine のキー | Task 1・2 | 5591:1・5591:2・5591:3・5591:4・5591:5・5591:8・5591:9・5591:12・5591:13・5591:14・5591:16・5591:17 | 420 | 4 | レーンの起動の切り替え（キーを環境に残す前に、tmux のどの操作でもクライアントへ最小の環境だけを渡しておく。逆順だと、旧実装の Tmux._run が has-session・kill-session などに親の環境を渡し、Redmine の API キーが tmux サーバーのデバッグログに出る） | 5 |  |
| 止める規則 | Task 3 | 5591:6・5591:10・5591:11 | 160 | 5 | Redmine のキー（同じ関数 session_env.py::child_env と同じテストのファイル test_plan_keep.py・test_relay_redmine_key.py を触り、Redmine のキーを外す行を消した後の child_env を定数へ書き換える） | 6 |  |
| 一覧の生成 | Task 9 | 5591:7 | 300 | 6 | 止める規則（withheld_rows が session_env の PARTIAL_DROPS・SHARED_MARKS・RELAY_PIN と keep.restart_drop_rule を読む）、レーンの起動の切り替え（環境変数の表から列 tmux_arg を消すには、それを読む tmux.new_session_args を先に消しておく必要がある） | 7 |  |

## 並列と直列

<!-- ndf plan units render が書き直す -->

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 環境の受け渡し、依頼の振り分け | 環境の受け渡し: 依頼の振り分け<br>依頼の振り分け: 環境の受け渡し、tmux の部品 | 無し |
| 2 | tmux の部品 | tmux の部品: 依頼の振り分け | 環境の受け渡し → tmux の部品: socket_dir が祖先の確かめに env_handoff の safe_dir を使う |
| 3 | レーンの起動の切り替え | レーンの起動の切り替え: 無し | 環境の受け渡し → レーンの起動の切り替え: _launch が env_handoff.open_listener・deliver・pane_command を呼び、ペインのコマンドが bin/env_receive.py から始まる<br>tmux の部品 → レーンの起動の切り替え: Tmux._run と hub が tmux.socket_path・socket_dir・minimal_env・attach_command を呼ぶ<br>依頼の振り分け → レーンの起動の切り替え: ソケットで依頼元の環境を送る前に、依頼したプロセスだけが自分の依頼を処理するようにしておく。逆順だと、別のシェルの drain が依頼を拾い、そのシェルの環境をペインへ送る。同じ関数 hub.py::drain と同じテストのファイル test_relay_hub.py も触る |
| 4 | Redmine のキー | Redmine のキー: 無し | レーンの起動の切り替え → Redmine のキー: キーを環境に残す前に、tmux のどの操作でもクライアントへ最小の環境だけを渡しておく。逆順だと、旧実装の Tmux._run が has-session・kill-session などに親の環境を渡し、Redmine の API キーが tmux サーバーのデバッグログに出る |
| 5 | 止める規則 | 止める規則: 無し | Redmine のキー → 止める規則: 同じ関数 session_env.py::child_env と同じテストのファイル test_plan_keep.py・test_relay_redmine_key.py を触り、Redmine のキーを外す行を消した後の child_env を定数へ書き換える |
| 6 | 一覧の生成 | 一覧の生成: 無し | 止める規則 → 一覧の生成: withheld_rows が session_env の PARTIAL_DROPS・SHARED_MARKS・RELAY_PIN と keep.restart_drop_rule を読む<br>レーンの起動の切り替え → 一覧の生成: 環境変数の表から列 tmux_arg を消すには、それを読む tmux.new_session_args を先に消しておく必要がある |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 一番大きい `hub.py` は 638 行で、触るタスクは 9 のうち 2 つ（Task 7・8）、覆うテストは `test_relay_hub.py` の 56 件である。次に大きい `spec_render.py`（702 行）は 1 タスクだけが触る。#436 のように 1 つのファイルにタスクが集まる形ではない |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | Task 7・8 が続けて触る `hub.py` の `drain` | 2 つの単位が同じ関数 `drain` を順に書き換えるので、単位をまたいで見ないと重複が分からない。列 `test_command` で環境を絞る処理は、Task 6 で `tmux.minimal_env` が `testing.slots.allowed_env` を呼ぶ形にし、初めから 1 か所にする |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 自動のテストは tmux とペインのコマンドを偽の起動処理に差し替えるので、本物の tmux のサーバーでの動きを確かめられない | 設計書の「マージ前の試用」（試用 A〜C）を tmux 3.2 と最新の tmux で行い、結果をレーンの流れの最後の単位の PR の本文の「確かめたこと」に書く |
| [#5574](https://github.com/devbasex/ai-plugins/issues/5574) が同じ Redmine のアダプターを消す予定である | 先に入れた方に後の方が合わせる。Task 2 の変更は削るものが中心で、競合は小さい |
| 単位「Redmine のキー」をマージすると、版上げ PR の承認前に実行するリリースの設定の手順へ Redmine の API キーが渡る | `NPM_TOKEN` などほかの資格情報と同じ扱いにし、設計承認ゲートで利用者が承認していればマージは止めない。資格情報すべての危険は [#5610](https://github.com/devbasex/ai-plugins/issues/5610) で扱う（設計書の決定 7 の「出す条件」） |

## 切り戻し手順

- 単位ごとの PR を、マージの逆の順で revert すれば戻る。依存のある組は、次の順を守る
  - 「レーンの起動の切り替え」を「依頼の振り分け」より先に戻す。逆に戻すと、ソケットで環境を送る版で、別のシェルの `drain` が依頼を拾う
  - 「Redmine のキー」を「レーンの起動の切り替え」より先に戻す。逆に戻すと、キーを環境に残す版で、tmux のクライアントへ親の環境を渡す旧実装に戻る
- 「レーンの起動の切り替え」の後に起動したレーンは `ndf-lanes-v2` のサーバーにいるので、戻した版の `ndf relay stop` は届かない。戻す前に `ndf relay stop` でレーンを止めておく。登録簿に起動中・片付け中のマーカーが無いことも確かめる
- 「依頼の振り分け」を戻すと、受付箱が `requests-v2` に戻り、`requests-v3` に残ったリクエストは処理されない。戻す前に受付箱が空であることを確かめる

## 完了の定義

- [ ] 受け入れ条件（5591:1〜15）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 要求仕様書の「検証手段」のテストが通る
- [ ] 設計書の「マージ前の試用」を tmux 3.2 と最新の tmux で行い、結果を実装 PR の本文に書いた
- [ ] レビューする人が、`env.md` の「子へ渡さない変数」の各行の理由が 2 つのどちらかに当たるかを読んで判定した（条件 7）
