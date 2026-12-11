# NDF が起動する会話と処理: 親の環境変数を、秘密も含めてそのまま受け継ぐ の実装計画（#5591）

受け入れ条件のハッシュ値: #5591=7d4714926691

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)（Issue https://github.com/devbasex/ai-plugins/issues/5591 ）。受け入れ条件は `5591:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [design.md](./design.md)。詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`（機能追加で、子が受け取る環境変数と `ndf relay ls` の行が変わり公開インタフェースに触れ、触るファイルが 49 あるため）

## 修正対象

詳細設計書の「モジュールマップ」の表と、構成要素ごとの関数の仕様から写す。関数ごとの入力・返り・異常系は詳細設計書にあるので、ここには写さない。テストのファイルは設計書の「設計の結果」の触るファイルから写し、各タスクの「対象ファイル」に載せる。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/bin/env_receive.py` | 新設。`main`・`parse_args`・`receive`・`pane_env` |
| `plugins/ndf/src/ndf/domains/relay/env_handoff.py` | 新設。`handoff_dir`・`open_listener`・`Listener.close`・`deliver`・`receiver_path`・`pane_command` |
| `plugins/ndf/src/ndf/domains/relay/tmux.py` | `socket_path`・`minimal_env`・`attach_command`・`Tmux.on`・`Tmux.kill_id`・`Tmux.discard` を新設し、`Tmux.__init__`・`Tmux._run`・`Tmux.start`・`Tmux.has` を変え、`new_session_args` を消す。定数 `SOCKET` を `ndf-lanes-v2` に替え、`LEGACY_SOCKET` を足す |
| `plugins/ndf/src/ndf/domains/relay/hub.py` | `lane_server`・`_owner_of`・`_triage`・`_settle_cleanups`・`_run_cleanup` を新設し、`submit`・`drain`・`spawn`・`restart`・`stop`・`_launch`・`_confirm`・`spawn_env`・`listing` を変える。受付箱を `requests-v3` に替える |
| `plugins/ndf/src/ndf/domains/relay/registry.py` | `mark_cleanup`・`clear_cleanup`・`cleanups` を新設 |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | `_stop_one` が `hub.lane_server` で所属先を引く。`hub_context` に引数を 1 つ足す |
| `plugins/ndf/src/ndf/domains/relay/session_env.py` | `child_env` から Redmine のキーを外す行を消す。定数 `PARTIAL_DROPS`・`SHARED_MARKS`・`RELAY_PIN` を新設し、`child_env`・`metered_env`・`tool_env`・`with_launched_ndf` がそれを読む |
| `plugins/ndf/src/ndf/__main__.py` | `redmine.take_key(os.environ)` の行と、使わなくなる `import` を消す |
| `plugins/ndf/src/ndf/adapters/redmine.py` | `held_key`・`no_key_reason` を変え、`take_key`・`keyed_start_hint` を消す |
| `plugins/ndf/src/ndf/adapters/run_log.py` | `secret_values` を変え、`add_secret` を消す |
| `plugins/ndf/src/ndf/domains/release/acceptance_record.py`・`domains/records/issues_entry.py`・`domains/records/close_release.py`・`domains/tickets/read.py` | 停止理由の文に `keyed_start_hint()` を足さない。`read.py` の `read_copy` の文を変える |
| `plugins/ndf/src/ndf/progress/plan/keep.py` | `restart_drop_rule` を新設し、`restart_env` がそれを読む |
| `plugins/ndf/src/ndf/checks/spec_render.py` | `withheld_rows` を新設し、`page_env` に「子へ渡さない変数」のセクションを足す |
| `plugins/ndf/contracts/domains/env.json` | 列 `tmux_arg` を消し、列 `child` の説明に止めてよい 2 つの理由を書く |
| `plugins/ndf/docs/contracts/env.md` | `ndf check --write-spec` で作り直す |
| `plugins/ndf/src/ndf/domains/release/ndf_settings.py` | `release_env_allow` を新設し、`step_env`（シグネチャを変える）・`run_step` を変える |
| `plugins/ndf/contracts/schemas/ndf-settings/release.schema.json`・`skills/release/schemas/release.schema.json`・`contracts/domains/ndf-files.json` | リリースの設定にキー `env_allow` を足す |
| `plugins/ndf/docs/contracts/ndf-settings.md` | `ndf check --write-spec` で作り直す |
| `plugins/ndf/skills/development-workflow/references/issue-trackers.md` | キーを持つ会話の始め方と、書き込みの規則（共通原則 C8）を書き直す |
| `plugins/ndf/skills/development-workflow/references/relay.md`・`relay-background.md` | 接続と承認待ちの案内を `ndf relay ls` の `attach` を打つ形にする |
| `plugins/ndf/skills/release/references/release-steps.md` | リリースの手順に資格情報が要るときは既定ブランチの `env_allow` に足すと書く |

## タスク分解

分け方と順番の理由: 変更は、設計書の決定ごとに次の 4 つの流れに分かれる。

- Redmine のキーを取り除かない流れ（決定 1・6）
- レーンへ環境をソケットで渡す流れ（決定 2・5）
- 子へ渡さない変数の一覧を生成する流れ（決定 3・4）
- リリースの手順へ渡す環境を許可リストにする流れ（決定 3）

種類は機能追加なので、最初に、今の「止める変数」と「伏せる値」を縛る退行テストを置く（Task 1）。キーを取り除く処理を外したときに、止めるべき変数まで渡すようになる誤りを、外す前に捕まえるためである。

レーンの流れは、詳細設計書の依存の向き（`hub` → `env_handoff`・`tmux`）に沿って並べる。順は、共有の部品（受け取りと受け渡し）→ tmux の呼び出し → リレーハブの切り替え → リクエストの振り分けと排他の外の片付け、である。tmux の `start` のシグネチャを変えると今のリレーハブの呼び出しが壊れるので、tmux の呼び出し（Task 6）とリレーハブの切り替え（Task 7）は同じ単位にする。失敗の片付けは、Task 7 では排他の中で行い、Task 8 で排他の外へ移す。こうすると、Task 7 の時点でもレーンは起動でき、失敗したセッションも止まる。Task 8 が足すのは、別のレーンの依頼を待たせないことと、依頼したプロセスだけが処理することである。

一覧の生成（Task 9）は最後に近い所に置く。生成は Task 3 の定数と関数を読み、環境変数の表から列 `tmux_arg` を消すには、それを読む `new_session_args` を Task 6 で消しておく必要があるためである。リリースの許可リスト（Task 10）はほかのどのタスクとも同じファイルを触らないので、いつ流してもよい。

### Task 1: 今の「止める変数」と「伏せる値」を退行テストで縛る

- **対象ファイル:** `plugins/ndf/tests/conftest.py`、`plugins/ndf/tests/domains/relay/test_relay_redmine_key.py`、`plugins/ndf/tests/adapters/test_redact_output.py`
- **変更内容:** 共通の準備で `REDMINE_API_KEY` を外し、開発者のシェルの実物のキーを読まないようにする。列 `child` が `drop` の変数が子の claude の環境に無いこと（条件 8）と、環境にある 8 文字以上の `REDMINE_API_KEY` が実行ログで伏せられること（条件 12）を、今のコードのまま通るテストで縛る。条件 9 は今の `test_relay_metered_fallback.py`・`test_account_registry.py` のまま縛られているので、書き足さない
- **満たす受け入れ条件:** 5591:8、5591:9、5591:12
- **進め方:** 今の振る舞いを縛るテストなので、書いた時点で通る。Task 2 で取り除く処理を外した後も通ることで、退行が無いことを確かめる

### Task 2: Redmine のキーを取り除く処理を外し、使う時に環境から読む

- **対象ファイル:** `plugins/ndf/src/ndf/__main__.py`、`plugins/ndf/src/ndf/adapters/redmine.py`、`plugins/ndf/src/ndf/adapters/run_log.py`、`plugins/ndf/src/ndf/domains/release/acceptance_record.py`、`plugins/ndf/src/ndf/domains/records/issues_entry.py`、`plugins/ndf/src/ndf/domains/records/close_release.py`、`plugins/ndf/src/ndf/domains/tickets/read.py`、`plugins/ndf/src/ndf/domains/relay/session_env.py`、`plugins/ndf/skills/development-workflow/references/issue-trackers.md` と、設計書の「設計の結果」にある停止理由とチケットのテスト（`test_redmine.py`・`test_redact_output.py`・`test_relay_redmine_key.py`・`core/test_issue_body.py`・`backlog/conftest.py`・cross-review の 2 つ・`test_acceptance_ensure.py`・`tickets/` の 3 つ・`test_plan_keep.py`・`test_run_tickets.py`・`support/tickets_world.py`）
- **変更内容:** `__main__.py` の `take_key` の呼び出し、`redmine.take_key`・`keyed_start_hint`、`run_log.add_secret`、`child_env` の Redmine のキーを外す行を消す。`held_key` は環境から読む。4 か所の停止理由から、ラッパーの会話向けの案内を外す。手順書は、キーを入れたシェルから始めればどの会話でもチケットを読み書きでき、書き込んでよいのは共通原則 C8 を満たすときだけだと書き直す。見守りプロセスの起動し直しは、起動の直後にキーが消えなくなることで条件 4 を満たすので、`keep.py` は変えずにテストだけを足す
- **満たす受け入れ条件:** 5591:1、5591:3、5591:4、5591:5、5591:12、5591:13
- **進め方:** 条件 1・3・4・5・13 のテストを先に書いて落ちることを確かめ、取り除く処理を外して通す。Task 1 のテストが通り続けることを確かめる

### Task 3: 子へ渡さない変数の規則を、定数と 1 つの関数にまとめる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/session_env.py`（`child_env`・`metered_env`・`tool_env`・`with_launched_ndf` と、定数 `PARTIAL_DROPS`・`SHARED_MARKS`・`RELAY_PIN`）、`plugins/ndf/src/ndf/progress/plan/keep.py`（`restart_drop_rule`・`restart_env`）、`plugins/ndf/tests/progress/test_plan_keep.py`、`plugins/ndf/tests/domains/relay/test_relay_redmine_key.py`
- **変更内容:** 列の値だけでは表せない止め方を定数と関数に出し、子の環境を作る処理がそれを読む。Task 9 の生成が同じ定数と関数を読むので、規則を 2 か所に書かずに済む。振る舞いは変えない
- **満たす受け入れ条件:** 5591:6、5591:10、5591:11
- **進め方:** 表に `secret: true` の行を足しても子の環境が変わらないテスト（条件 6）と、`restart_env` の外す集合が `restart_drop_rule` と一致するテストを先に書く。条件 10・11 は今のテストのまま通り続けることを確かめる

### Task 4: ペインで最初に動き、受け取った環境で `bin/ndf` を起動し直す受け取りの側を作る

- **対象ファイル:** `plugins/ndf/bin/env_receive.py`、`plugins/ndf/tests/domains/relay/test_env_handoff.py`
- **変更内容:** 標準ライブラリだけで、引数の読み取り・受け取り・exec に渡す環境の組み立てを書く。受け渡しの形（ヘッダーの長さ・応答のバイト）はこのファイルだけが持つ
- **満たす受け入れ条件:** 5591:2、5591:5、5591:14
- **進め方:** exec と本物のソケットを差し替え、受け取った環境に tmux の 6 つの変数だけが足されること、起動の許可の前の切断では exec しないことを先にテストで書く

### Task 5: 依頼したプロセスが短いパスのソケットで環境を 1 回だけ渡す送り手を作る

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/env_handoff.py`、`plugins/ndf/tests/domains/relay/test_env_handoff.py`
- **変更内容:** ソケットを置くディレクトリの決め方・待ち受け・環境の送信・ペインのコマンドの組み立てを書く。受け渡しの形は Task 4 のファイルを読み込んで使う
- **満たす受け入れ条件:** 5591:2、5591:14
- **進め方:** `socket.socketpair` で Task 4 の受け取りと組にし、名前の不一致・期限 D の超過・許可の後の切断の扱いを先にテストで書く

### Task 6: tmux のどの操作も、所属先のソケットの絶対パスと最小の環境で打つ

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/tmux.py`、`plugins/ndf/tests/domains/relay/test_relay_tmux.py`
- **変更内容:** 詳細設計書の「tmux の呼び出し」の関数を新設・変更し、`new_session_args` と `-e` を消す。起動は、一時の名前での作成・印付け・名前の付け替え・ステータス行の設定を 1 回のコマンド列で打つ
- **満たす受け入れ条件:** 5591:2、5591:6、5591:14
- **進め方:** 偽の `runner` で引数とクライアントの環境を記録し、どの操作にも `-S <絶対パス>` と `-f /dev/null` があり、`-L` と `-e` と秘密の値が無いことを先にテストで書く。`start` のシグネチャが変わるので、Task 7 と同じ単位で流す

### Task 7: リレーハブのレーンの起動を、ソケットでの受け渡しへ切り替える

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/hub.py`（`spawn`・`restart`・`stop`・`_launch`・`_confirm`・`spawn_env`・`listing`・`lane_server` と `Context`・`Outcome`）、`plugins/ndf/src/ndf/domains/relay/cli.py`（`_stop_one`・`hub_context`）、`plugins/ndf/skills/development-workflow/references/relay.md`、`plugins/ndf/skills/development-workflow/references/relay-background.md`、`plugins/ndf/tests/domains/relay/test_relay_hub.py`
- **変更内容:** `spawn_env` の空文字を入れる行を消す。再起動と置き換えでは、ソケットを作ってから動いているレーンを止める。`_launch` は期限 D を決めて tmux を打ち、環境を渡し、起動を確かめる。成功した行に `tmux_socket` を書き、`stop` と `cli._stop_one` は `lane_server` で所属先を引く。一覧の各行に `attach` を足し、手順書の接続の案内をそれを打つ形にする。失敗の片付けは、この時点では排他の中で `Tmux.discard` を呼んで行う（Task 8 で排他の外へ移す）
- **満たす受け入れ条件:** 5591:2、5591:5、5591:14
- **進め方:** 渡した環境に `REDMINE_API_KEY` と `REDMINE_URL` が同じ値で入ること、失敗の片付けの順（接続を閉じる → ソケットを消す → この起動のセッションを止める）、所属先が決まらないときに何も止めないことを、偽の tmux と偽の時計で先にテストに書く

### Task 8: 起動と再起動は依頼したプロセスだけが処理し、失敗の片付けを排他の外で行う

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/hub.py`（`submit`・`drain`・`_owner_of`・`_triage`・`_settle_cleanups`・`_run_cleanup`・`_launch`・`Outcome`）、`plugins/ndf/src/ndf/domains/relay/registry.py`（`mark_cleanup`・`clear_cleanup`・`cleanups`）、`plugins/ndf/tests/domains/relay/test_relay_hub.py`
- **変更内容:** 受付箱を `requests-v3` に替え、リクエストに依頼したプロセスの識別を載せる。`_triage` が処理・残す・断るを決める。片付けが要る失敗では、排他の中で登録簿に片付け中の印を書いてから排他を放し、排他の外で片付け、次の `drain` で印を消す
- **満たす受け入れ条件:** 5591:14、5591:15
- **進め方:** 2 つのプロセスのリクエストがあるとき自分のものだけを処理すること、残した再起動と同じレーンへの停止も残すこと、片付けの間に別のレーンの依頼が進むこと、印を書いたプロセスが終われば次のプロセスが引き継ぐことを先にテストで書く

### Task 9: 子へ渡さない変数の一覧を、環境変数の表とコードの規則から生成する

- **対象ファイル:** `plugins/ndf/src/ndf/checks/spec_render.py`（`withheld_rows`・`page_env`）、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/docs/contracts/env.md`、`plugins/ndf/tests/checks/test_spec_docs.py`
- **変更内容:** 「子へ渡さない変数」のセクションと伏せる範囲の説明を生成する。環境変数の表から列 `tmux_arg` を消し、列 `child` の説明に止めてよい 2 つの理由を書く。`ndf check --write-spec` で `env.md` を作り直す
- **満たす受け入れ条件:** 5591:7
- **進め方:** 6 つの起動の形で、関数を通して消えた変数の集合と一覧の行の変数の集合が等しく、どの行にも理由があることを先にテストに書く。止め方の値を足して生成を直さないと `CheckError` になることも書く

### Task 10: リリースの手順へ渡す環境を、既定ブランチの許可リストで絞る

- **対象ファイル:** `plugins/ndf/src/ndf/domains/release/ndf_settings.py`（`release_env_allow`・`step_env`・`run_step`）、`plugins/ndf/contracts/schemas/ndf-settings/release.schema.json`、`plugins/ndf/skills/release/schemas/release.schema.json`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/skills/release/references/release-steps.md`、`plugins/ndf/tests/domains/release/test_release_steps_cli.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_round_tests.py`、`plugins/ndf/tests/route/test_lint.py`
- **変更内容:** リリースの設定にキー `env_allow` を足し、リリースの手順には列 `test_command` が真の変数と既定ブランチの `env_allow` の変数だけを渡す。生成する `ndf-settings.md` を作り直し、手順書に足し方と、`test.env_allow` へ足さないことを書く
- **満たす受け入れ条件:** 無し（要求仕様の非機能の条件「セキュリティ」を満たす）
- **進め方:** `REDMINE_API_KEY`・表に無い資格情報・`test.env_allow` だけの変数がリリースの手順に渡らないこと、リリース専用の `env_allow` の変数がラウンドテストと push の前の静的解析に渡らないことを先にテストに書く

## レビューの単位

分け方の理由: 合わせた見込みは約 3,300 行で、上限の 1,000 行を超える。そこで、設計書の決定ごとの 4 つの流れを別の単位にし、レーンの流れは詳細設計書の依存の向き（共有の部品 → 使う側）で 3 つに分けた。どの単位も単独でテストが通り、マージした後も動く。

目安の 400 行を超える単位と、2 つのタスクをまとめた単位の理由は次のとおりである。

- 「レーンの起動の切り替え」（約 800 行）: 目安の 400 行を超える。tmux の `start` のシグネチャを変えると今のリレーハブが動かなくなるので、tmux の呼び出しとリレーハブの切り替えを分けられない
- 「環境の受け渡し」（約 550 行）: 受け取りと送り手が受け渡しの形を共有し、同じテストのファイルで組にして確かめる（詳細設計書の「単体テストの観点」）ので、1 つの単位にした。新しいファイルを足すだけで、使う側はまだ無い
- 「依頼の振り分け」（約 480 行）: リクエストを残す判定と片付け中の印が互いを前提にする（印のあるレーンへの依頼を `_triage` が残す）ので分けない
- 「Redmine のキー」（約 420 行）: 退行テスト（Task 1）と取り除く処理を外す変更（Task 2）を同じ単位にし、レビューする人が縛ったテストと外した行を並べて読めるようにした

行数は `git diff --shortstat <ベース>...HEAD -- . ':(exclude)uv.lock'` で数え、生成する `docs/contracts/env.md`・`docs/contracts/ndf-settings.md` も数える。

<!-- ndf plan units render が書き直す -->

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Redmine のキー | Task 1・2 | 5591:1・5591:3・5591:4・5591:5・5591:8・5591:9・5591:12・5591:13 | 420 | 1 | 無し | 1 |  |
| 止める規則 | Task 3 | 5591:6・5591:10・5591:11 | 160 | 2 | Redmine のキー（同じ関数 session_env.py::child_env と同じテストのファイル test_plan_keep.py・test_relay_redmine_key.py を触り、Redmine のキーを外す行を消した後の child_env を定数へ書き換える） | 4 |  |
| 環境の受け渡し | Task 4・5 | 5591:2・5591:5・5591:14 | 550 | 1 | 無し | 2 |  |
| レーンの起動の切り替え | Task 6・7 | 5591:2・5591:5・5591:6・5591:14 | 800 | 2 | 環境の受け渡し（_launch が env_handoff.open_listener・deliver・pane_command を呼び、ペインのコマンドが bin/env_receive.py から始まる） | 5 |  |
| 依頼の振り分け | Task 8 | 5591:14・5591:15 | 480 | 3 | レーンの起動の切り替え（同じ関数 hub.py::_launch・Outcome と同じテストのファイル test_relay_hub.py を触り、Tmux.discard と Started で片付けを排他の外へ移す） | 6 |  |
| 一覧の生成 | Task 9 | 5591:7 | 300 | 3 | 止める規則（withheld_rows が session_env の PARTIAL_DROPS・SHARED_MARKS・RELAY_PIN と keep.restart_drop_rule を読む）、レーンの起動の切り替え（環境変数の表から列 tmux_arg を消すには、それを読む tmux.new_session_args を先に消しておく必要がある） | 7 |  |
| リリースの許可リスト | Task 10 | 無し | 320 | 1 | 無し | 3 |  |

## 並列と直列

<!-- ndf plan units render が書き直す -->

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | Redmine のキー、環境の受け渡し、リリースの許可リスト | Redmine のキー: 環境の受け渡し、レーンの起動の切り替え、依頼の振り分け、リリースの許可リスト<br>環境の受け渡し: Redmine のキー、止める規則、リリースの許可リスト<br>リリースの許可リスト: Redmine のキー、止める規則、環境の受け渡し、レーンの起動の切り替え、依頼の振り分け、一覧の生成 | 無し |
| 2 | 止める規則、レーンの起動の切り替え | 止める規則: 環境の受け渡し、レーンの起動の切り替え、依頼の振り分け、リリースの許可リスト<br>レーンの起動の切り替え: Redmine のキー、止める規則、リリースの許可リスト | Redmine のキー → 止める規則: 同じ関数 session_env.py::child_env と同じテストのファイル test_plan_keep.py・test_relay_redmine_key.py を触り、Redmine のキーを外す行を消した後の child_env を定数へ書き換える<br>環境の受け渡し → レーンの起動の切り替え: _launch が env_handoff.open_listener・deliver・pane_command を呼び、ペインのコマンドが bin/env_receive.py から始まる |
| 3 | 依頼の振り分け、一覧の生成 | 依頼の振り分け: Redmine のキー、止める規則、一覧の生成、リリースの許可リスト<br>一覧の生成: 依頼の振り分け、リリースの許可リスト | レーンの起動の切り替え → 依頼の振り分け: 同じ関数 hub.py::_launch・Outcome と同じテストのファイル test_relay_hub.py を触り、Tmux.discard と Started で片付けを排他の外へ移す<br>止める規則 → 一覧の生成: withheld_rows が session_env の PARTIAL_DROPS・SHARED_MARKS・RELAY_PIN と keep.restart_drop_rule を読む<br>レーンの起動の切り替え → 一覧の生成: 環境変数の表から列 tmux_arg を消すには、それを読む tmux.new_session_args を先に消しておく必要がある |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 一番大きい `hub.py` は 638 行で、触るタスクは 10 のうち 2 つ（Task 7・8）、覆うテストは `test_relay_hub.py` の 56 件である。次に大きい `spec_render.py`（702 行）は 1 タスクだけが触る。#436 のように 1 つのファイルにタスクが集まる形ではない |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | (1) 既定ブランチの許可リストを読む処理（`ndf_settings.release_env_allow` と `core/route/lint.py` の `default_branch_env_allow`）、(2) 環境を許可リストで絞る処理（`tmux.minimal_env`・`ndf_settings.step_env` と `testing.slots.allowed_env`）、(3) Task 7・8 が続けて触る `hub.py` の起動と片付けの流れ | (1) は設計で `lint.py` を変えないために読み方だけを倣ったので、同じ形の処理が 2 つ残る。(2) は同じ列 `test_command` で絞る処理が 3 か所になる。(3) は 2 つの単位が同じ関数 `_launch` を順に書き換えるので、単位をまたいで見ないと重複が分からない |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 自動のテストは tmux とペインのコマンドを偽の起動処理に差し替えるので、本物の tmux のサーバーでの動きを確かめられない | 設計書の「マージ前の試用」（試用 A〜C）を tmux 3.2 と最新の tmux で行い、結果をレーンの流れの最後の単位の PR の本文の「確かめたこと」に書く |
| Task 7 の時点では失敗の片付けを排他の中で行うので、片付けの間に別のレーンの依頼が待つ | Task 8 を同じスプリントで続けて流し、マージ前の試用は Task 8 の後に行う |
| [#5574](https://github.com/devbasex/ai-plugins/issues/5574) が同じ Redmine のアダプターを消す予定である | 先に入れた方に後の方が合わせる。Task 2 の変更は削るものが中心で、競合は小さい |

## 切り戻し手順

- 単位ごとの PR を revert すれば戻る。ただし、「レーンの起動の切り替え」の後に起動したレーンは `ndf-lanes-v2` のサーバーにいるので、戻した版の `ndf relay stop` は届かない。戻す前に `ndf relay stop` でレーンを止めておく
- 「依頼の振り分け」を戻すと、受付箱が `requests-v2` に戻り、`requests-v3` に残ったリクエストは処理されない。戻す前に受付箱が空であることを確かめる

## 完了の定義

- [ ] 受け入れ条件（5591:1〜15）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 要求仕様書の「検証手段」のテストが通る
- [ ] 設計書の「マージ前の試用」を tmux 3.2 と最新の tmux で行い、結果を実装 PR の本文に書いた
- [ ] レビューする人が、`env.md` の「子へ渡さない変数」の各行の理由が 2 つのどちらかに当たるかを読んで判定した（条件 7）
