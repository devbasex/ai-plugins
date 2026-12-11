# NDF が起動する会話と処理: 親の環境変数を、秘密も含めてそのまま受け継ぐ の実装計画（#5591）

受け入れ条件のハッシュ値: #5591=7d4714926691

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)（Issue https://github.com/devbasex/ai-plugins/issues/5591 ）。受け入れ条件は `5591:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [design.md](./design.md)。詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`（機能追加で、子が受け取る環境変数と `ndf relay ls` の行が変わり公開インタフェースに触れ、触るファイルが 51 あるため）

## 修正対象

詳細設計書の「モジュールマップ」の表と、構成要素ごとの関数の仕様から写す。関数ごとの入力・返り・異常系は詳細設計書にあるので、ここには写さない。テストのファイルは設計書の「設計の結果」の触るファイルから写し、各タスクの「対象ファイル」に載せる。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/bin/env_receive.py` | 新設。`main`・`parse_args`・`receive`・`pane_env` |
| `plugins/ndf/src/ndf/domains/relay/env_handoff.py` | 新設。`handoff_dir`・`open_listener`・`Listener.close`・`deliver`・`receiver_path`・`pane_command` |
| `plugins/ndf/src/ndf/domains/relay/tmux.py` | `socket_path`・`socket_dir`・`minimal_env`・`attach_command`・`Tmux.on`・`Tmux.kill_marked`・`Tmux.discard` を新設し、`Tmux.__init__`・`Tmux._run`・`Tmux.start`・`Tmux.has` を変え、`new_session_args` を消す。定数 `SOCKET` を `ndf-lanes-v2` に替え、`LEGACY_SOCKET` を足す |
| `plugins/ndf/src/ndf/domains/relay/hub.py` | `lane_server`・`_owner_of`・`_triage`・`_settle_cleanups`・`_run_cleanup`・`_retry_orphan`・`_recover_launch`・`_start_verdict` を新設し、`submit`・`drain`・`spawn`・`restart`・`stop`・`_launch`・`_confirm`・`spawn_env`・`listing` を変える。受付箱を `requests-v3` に替える |
| `plugins/ndf/src/ndf/domains/relay/registry.py` | `mark_cleanup`・`clear_cleanup`・`cleanups`・`add_orphan`・`drop_orphan`・`orphans` を新設 |
| `plugins/ndf/src/ndf/domains/relay/procinfo.py` | `lock_holder` を新設 |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | `_stop_one` は停止シグナルのファイルを置かずに停止をリクエストするだけにする。`hub_context` に引数を 1 つ足す |
| `plugins/ndf/src/ndf/domains/relay/session_env.py` | `child_env` から Redmine のキーを外す行を消す。定数 `PARTIAL_DROPS`・`SHARED_MARKS`・`RELAY_PIN` を新設し、`child_env`・`metered_env`・`tool_env`・`with_launched_ndf` がそれを読む |
| `plugins/ndf/src/ndf/__main__.py` | `redmine.take_key(os.environ)` の行と、使わなくなる `import` を消す |
| `plugins/ndf/src/ndf/adapters/redmine.py` | `held_key`・`no_key_reason` を変え、`take_key`・`keyed_start_hint` を消す |
| `plugins/ndf/src/ndf/adapters/run_log.py` | `secret_values` を変え、`add_secret` を消す |
| `plugins/ndf/src/ndf/domains/release/acceptance_record.py`・`domains/records/issues_entry.py`・`domains/records/close_release.py`・`domains/tickets/read.py` | 停止理由の文に `keyed_start_hint()` を足さない。`read.py` の `read_copy` の文を変える |
| `plugins/ndf/src/ndf/progress/plan/keep.py` | `restart_drop_rule` を新設し、`restart_env` がそれを読む |
| `plugins/ndf/src/ndf/checks/spec_render.py` | `withheld_rows` を新設し、`page_env` に「子へ渡さない変数」のセクションを足す |
| `plugins/ndf/contracts/domains/env.json` | 列 `tmux_arg` を消し、列 `child` の説明に止めてよい 2 つの理由を書く |
| `plugins/ndf/docs/contracts/env.md` | `ndf check --write-spec` で作り直す |
| `plugins/ndf/src/ndf/domains/release/ndf_settings.py` | `env_pass` を新設し、`step_env`・`run_step` に `env_pass` の名前を引数で足す。`run_step` は手順の出力を `DEVNULL` へ捨て、失敗の文を手順の名前・失敗の種類・終了コードか秒数と固定の案内だけにする |
| `plugins/ndf/src/ndf/domains/release/trusted_steps.py`・`domains/release/assemble.py`・`adapters/git.py` | `steps_passed`・`Git.rev_parse_all` を新設し、`Trusted`・`run_steps`・`_write`・`_build`・`_pulled_steps` で本番ブランチの `env_pass` を手順まで渡す。`_span` で `base` の本番の SHA を開始時に固定する |
| `plugins/ndf/contracts/schemas/ndf-settings/release.schema.json`・`skills/release/schemas/release.schema.json`・`contracts/domains/ndf-files.json` | リリースの設定にキー `env_pass`（名前の配列。`*` を許さない）を足す |
| `plugins/ndf/docs/contracts/ndf-settings.md` | `ndf check --write-spec` で作り直す |
| `plugins/ndf/tests/domains/release/test_release_files.py`・`test_release_assemble.py`・`test_release_assemble_pulls.py` | `run_step` の直接の呼び出しと差し替え関数を新しいシグネチャ（4 つ目の引数 `passed`）に直す。差し替え関数は受けた `passed` を記録して確かめる |
| `plugins/ndf/skills/development-workflow/references/issue-trackers.md` | キーを持つ会話の始め方と、書き込みの規則（共通原則 C8）を書き直す |
| `plugins/ndf/skills/development-workflow/references/relay.md`・`relay-background.md` | 接続と承認待ちの案内を `ndf relay ls` の `attach` を打つ形にする |
| `plugins/ndf/skills/release/references/release-steps.md` | 「資格情報を使う処理」の節を足す。リリースの手順には資格情報が環境変数で渡らないこと、公開やトークンを使う確かめはマージ後の CI に置くこと、非機密の設定は `env_pass` に名前を 1 つずつ足し、資格情報と値に認証情報が入りうる変数名は書かないこと、手順は `HOME` のファイルの資格情報を読めること、失敗の原因を手元で確かめるのは資格情報も外部への書き込みも伴わない手順だけで、組み立てと同じく絞った環境で打ち、公開や認証を伴う処理は承認を経た CI で確かめることを書く |

## タスク分解

分け方と順番の理由: 変更は、設計書の決定ごとに次の 4 つの流れに分かれる。

- Redmine のキーを取り除かない流れ（決定 1・6）
- レーンへ環境をソケットで渡す流れ（決定 2・5）
- 子へ渡さない変数の一覧を生成する流れ（決定 3・4）
- リリースの手順へ渡す環境を許可リストにする流れ（決定 3）

種類は機能追加なので、最初に、今の「止める変数」と「伏せる値」を縛る退行テストを置く（Task 1）。キーを取り除く処理を外したときに、止めるべき変数まで渡すようになる誤りを、外す前に捕まえるためである。

レーンの流れは、詳細設計書の依存の向き（`hub` → `env_handoff`・`tmux`）に沿って並べる。順は、使う側の無い部品（受け取りと受け渡し・tmux のパスと環境の部品）と、今の起動のままでのリクエストの振り分け → リレーハブの切り替え、である。

- 振り分け（Task 7）を切り替え（Task 8）より先に入れる。切り替えはソケットで依頼元の環境を送るので、その時点で、別のシェルの `drain` が依頼を拾わないようにしておく必要があるためである。振り分けは今の起動の経路のままでも働く
- 失敗の片付けを排他の外で行う処理は、切り替えと同じ Task 8 に入れる。切り替えで新しく足すセッションの探索と停止を、排他の中で行う版を作らないためである
- tmux の `start` のシグネチャを変えると今のリレーハブの呼び出しが壊れるので、`Tmux` のクラスの変更は切り替えと同じ Task 8 に入れる。使う側の無い関数（`socket_path`・`socket_dir`・`minimal_env`・`attach_command`）だけを Task 6 に分ける

一覧の生成（Task 9）は最後に置く。生成は Task 3 の定数と関数を読み、環境変数の表から列 `tmux_arg` を消すには、それを読む `new_session_args` を Task 8 で消しておく必要があるためである。

リリースの許可リスト（Task 10。リリースの手順へ渡す環境を絞る）は、Redmine のキーを取り除く処理を外す Task 2 より先にマージする。Task 2 の後は Redmine のキーが環境に残るので、除外の規則のままの `step_env` では、そのキーとほかの資格情報が、PR のブランチの設定から読むこともあるリリースの手順に渡るためである（設計書の決定 3）。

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

### Task 6: tmux のソケットのパス・ディレクトリ・最小の環境・接続のコマンドを作る部品を足す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/tmux.py`（`socket_path`・`socket_dir`・`minimal_env`・`attach_command`）、`plugins/ndf/tests/domains/relay/test_relay_tmux.py`
- **変更内容:** 詳細設計書の「tmux の呼び出し」のうち、`Tmux` のクラスの外の 4 つの関数を足す。使う側は Task 8 で足すので、この時点の振る舞いは変わらない
- **満たす受け入れ条件:** 5591:2、5591:6
- **進め方:** `tmux-<uid>` が無いときに `0700` で作ること、シンボリックリンク・所有者の違い・ほかの利用者の権限・別の利用者が差し替えられる `TMUX_TMPDIR` の祖先で断ること、`minimal_env` が表の `secret: true` の行によらないこと、`attach_command` の形を先にテストで書く

### Task 7: 起動と再起動は依頼したプロセスだけが処理する

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/hub.py`（`submit`・`drain`・`_owner_of`・`_triage`・`stop`・`REQUESTS_DIR`）、`plugins/ndf/src/ndf/domains/relay/cli.py`（`_stop_one`）、`plugins/ndf/tests/domains/relay/test_relay_hub.py`
- **変更内容:** 受付箱を `requests-v3` に替え、リクエストに依頼したプロセスの識別を載せる。`_triage` が処理・残す・断るを決める。リクエスト元が終わったリクエストは、結果のファイルを作らずに `hub-log.jsonl` に書く。今の起動の経路（`-e`）のままで働く。マーカーの集合は Task 8 で渡すので、この時点では空にする。停止の受付も同じタスクで変える。`cli._stop_one` は停止シグナルのファイルを置かずに `hub.submit` で依頼するだけにし、`hub.stop` が受付箱の順で処理が来た時に、今の `ctx.tmux.has` で tmux の中か外かを判定してからシグナルを置く。残した停止のシグナルが先に置かれないようにするためで、判定は Task 8 で `lane_server` に替える
- **満たす受け入れ条件:** 5591:15
- **進め方:** 2 つのプロセスのリクエストがあるとき自分のものだけを処理すること、残した再起動と同じレーンへの停止も残すこと、終わったプロセスのリクエストを断ることを先にテストで書く。停止は公開の CLI（`ndf relay stop` の入口の関数をプロセスの中で呼ぶ）から依頼し、再起動を残している間は停止シグナルのファイルが無く、再起動の後に順番が来てから置かれることを確かめる

### Task 8: レーンの起動をソケットでの受け渡しへ切り替え、失敗の片付けを排他の外で行う

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/tmux.py`（`Tmux` のクラスと `classify_listing`・`classify_kill`・`new_session_args`・`SOCKET`）、`plugins/ndf/src/ndf/domains/relay/hub.py`（`spawn`・`restart`・`stop`・`_launch`・`_confirm`・`spawn_env`・`listing`・`lane_server`・`drain`・`_settle_cleanups`・`_run_cleanup`・`_retry_orphan`・`_recover_launch`・`_start_verdict` と `Context`・`Outcome`）、`plugins/ndf/src/ndf/domains/relay/registry.py`（`mark_cleanup`・`clear_cleanup`・`cleanups`・`add_orphan`・`drop_orphan`・`orphans`）、`plugins/ndf/src/ndf/domains/relay/procinfo.py`（`lock_holder`）、`plugins/ndf/src/ndf/domains/relay/cli.py`（`hub_context`）、`plugins/ndf/skills/development-workflow/references/relay.md`、`plugins/ndf/skills/development-workflow/references/relay-background.md`、`plugins/ndf/tests/domains/relay/test_relay_tmux.py`、`plugins/ndf/tests/domains/relay/test_relay_hub.py`
- **変更内容:**
  - tmux のどの操作も、所属先のソケットの絶対パスと最小の環境で打つ。起動は、一時の名前での作成・印付け・名前の付け替え・ステータス行の設定を 1 回のコマンド列で打つ。`new_session_args` と `-e` を消す
  - `spawn_env` の空文字を入れる行を消す。再起動と置き換えでは、tmux のソケットのディレクトリと受け渡しのソケットを用意してから、動いているレーンを止める
  - `_launch` は、tmux を打つ前に起動中のマーカーを登録簿に書き、期限 D を決めて tmux を打ち、環境を渡し、起動を確かめる。成功した行に `tmux_socket` を書く
  - `stop` の tmux の内外の判定（Task 7 の `ctx.tmux.has`）を `lane_server` に替える。登録簿に所属先が無いレーンは、ロックを実際に持つプロセスを `procinfo.lock_holder` で特定し（`wrapper.json` の PID・argv の照合・`lock_held`。Linux ではさらに `/proc/locks` と一致を確かめ、macOS では `/proc/locks` を使わずに前の 3 つで決める。規則は詳細設計書の `lane_server` の判定表と `procinfo.lock_holder` のテストの行）、そのプロセスとペインの対応を確かめる。確かめられなければシグナルもセッションの停止も行わない
  - 失敗の片付けは、排他の中でマーカーを片付け中に書き換えてから排他を放し、排他の外で、印を確かめて止める。結果は、止めた・対象が無い・確かめられないを分けて完了の記録 `settled/<ID>.<claim>.json` に書き、次の `drain` が完了の手順でマーカーと記録を消す。止めた・対象が無いの分け方は、通常の片付けと回復で同じ関数（`tmux.classify_listing`・`classify_kill`）を使う
  - 確かめられなかったときは、ソケット・起動の印・一時の名前を、行の片付け未確認の記録（`orphans`）に移す。後の `drain` が 1 件ずつ印で再試行し（`_retry_orphan`）、止めたか対象が無いと確かめたら記録を消す。`ndf relay ls` に記録を出し、`ndf relay stop <名前>` は記録のセッションを名前ではなく印で止める
  - 依頼元が中断した起動は、排他の中で回復の担当を確定するだけにし、tmux の一覧の取得と `_confirm` と同じ起動の判定（`_start_verdict`）は排他の外で行う
  - 一覧の各行に `attach` を足し、手順書の接続の案内をそれを打つ形にする
- **満たす受け入れ条件:** 5591:2、5591:5、5591:6、5591:14
- **進め方:** 偽の `runner`・偽の tmux・偽の時計で、次を先にテストに書く
  - どの操作にも `-S <絶対パス>` と `-f /dev/null` があり、`-L` と `-e` と秘密の値が無いこと
  - 渡した環境に `REDMINE_API_KEY` と `REDMINE_URL` が同じ値で入ること
  - 失敗の片付けの順（接続を閉じる → ソケットを消す → 印を確かめてこの起動のセッションを止める）と、片付けの tmux の呼び出しの合計が `Tmux.timeout` 1 回分を超えないこと
  - 所属先が決まらないときに、何も止めず、停止シグナルのファイルも置かないこと
  - 片付けの間に別のレーンの依頼が進むこと、マーカーを書いたプロセスが終われば次のプロセスが引き継ぐこと
  - 通常の片付けで、出力が空で終了コードが 0 でない一覧が `unconfirmed` になり、対象なしと扱われないこと
  - 確かめられなかった片付けが片付け未確認の記録に残り、後の `drain` が印で止めて記録を消すこと。名前の付け替えに失敗した一時の名前のセッションも止まり、同じ名前の別のセッションは止まらないこと

### Task 9: 子へ渡さない変数の一覧を、環境変数の表とコードの規則から生成する

- **対象ファイル:** `plugins/ndf/src/ndf/checks/spec_render.py`（`withheld_rows`・`page_env`）、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/docs/contracts/env.md`、`plugins/ndf/tests/checks/test_spec_docs.py`
- **変更内容:** 「子へ渡さない変数」のセクションと伏せる範囲の説明を生成する。環境変数の表から列 `tmux_arg` を消し、列 `child` の説明に止めてよい 2 つの理由を書く。`ndf check --write-spec` で `env.md` を作り直す
- **満たす受け入れ条件:** 5591:7
- **進め方:** 6 つの起動の形で、関数を通して消えた変数の集合と一覧の行の変数の集合が等しく、どの行にも理由があることを先にテストに書く。止め方の値を足して生成を直さないと `CheckError` になることも書く

### Task 10: リリースの手順へ渡す環境を、テストのコマンドに要る変数と、本番で宣言した非機密の設定だけに絞る

- **対象ファイル:** `plugins/ndf/src/ndf/domains/release/ndf_settings.py`（`env_pass`・`step_env`・`run_step`）、`plugins/ndf/src/ndf/domains/release/trusted_steps.py`（`Trusted`・`run_steps`・`_pulled_steps`）、`plugins/ndf/src/ndf/domains/release/assemble.py`（`steps_passed`・`_span`・`_write`・`_build`）、`plugins/ndf/src/ndf/adapters/git.py`（`Git.rev_parse_all`）、`plugins/ndf/contracts/schemas/ndf-settings/release.schema.json`、`plugins/ndf/skills/release/schemas/release.schema.json`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/skills/release/references/release-steps.md`、`plugins/ndf/tests/domains/release/test_release_steps_cli.py`、`plugins/ndf/tests/domains/release/test_release_files.py`、`plugins/ndf/tests/domains/release/test_release_assemble.py`、`plugins/ndf/tests/domains/release/test_release_assemble_pulls.py`
- **変更内容:** リリースの組み立てで流す設定の手順に、資格情報を環境変数で渡さないようにする。手順に要る非機密の設定（社内 CA の `NODE_EXTRA_CA_CERTS`、認証情報を含まないプロキシの指定の `NO_PROXY` など）は、`.ndf/release.json` に足すキー `env_pass` に名前を 1 つずつ書いて渡す。`*` の前方一致は使えず、テストと静的解析の `test.env_allow` は読まない。渡す環境の規則はどの組み立て方式でも同じで、`env_pass` を読む設定だけが方式ごとに違う。

  | 組み立て方式 | 方式の意味 | `env_pass` を読む設定 |
  | --- | --- | --- |
  | `trunk` | PR を入れずに、本番ブランチの SHA から版上げの PR を組む | 本番の SHA から作った一時の作業場所で `_write` が今も読む設定 |
  | `--prs` | `trunk` のプロジェクトで、承認済みのスプリントの PR を入れて組む | 本番の SHA を `load_at` で今も読む設定（`run.decl`） |
  | `units`（`release_branch`） | リリースブランチの内容から組む | 固定済みの本番の SHA（`pins.production`）。組み立ての作業場所は承認の前の内容なので読まない |
  | `base`（`merge_base_branch`） | マージ先のブランチの内容から組む | 組み立ての開始時に `_span` が `base` の参照と同じ 1 回の `git rev-parse`（`rev_parse_all`）で固定し、範囲の情報 `_Span` の `production` に持たせた本番の SHA。後から参照を読み直さない |

  - `step_env` は、`testing.slots.allowed_env` で列 `test_command` が真の変数を残し、`env_pass` に名前が完全一致する変数を足し、GitHub の認証の値と `GIT_CONFIG_*` を除く
  - `env_pass` は組み立ての起点で 1 回だけ取り出し（`steps_passed`・`Trusted`）、`_write`・`run_steps`・`run_step` へ引数で渡す
  - `_span` の戻り値を 3 つの値の組から `_Span` に替え、`_Span` に既定値つきのフィールド `production` を足す。承認資料を集める `collect` の `shown, until, fork = _span(...)` の展開と、`assemble` の `_Span(*_span(...))` も直す。`rev_parse_all` は `--revs-only --end-of-options` で参照を渡し、終了コードに加えて出力の行数と各行が完全な SHA であることを確かめる（詳細設計書の実測の表）
  - 手順を流す順番（設定に書いた順）と、`writes` の外を変えた手順で止める動きは変えない
  - `run_step` は、手順の標準出力と標準エラーを `subprocess.DEVNULL` へ捨て、文字に直さない。起動できない・時間切れ・終了コードが 0 でない、のどの失敗でも、手順の名前・失敗の種類・終了コードか秒数と固定の案内だけを `StepFailed` の文にし、`except` の外で送出して元の例外を `__cause__`・`__context__` に残さない。案内の相手は `ndf release-steps assemble` を打った利用者か AI で、文は詳細設計書の「リリースの手順へ渡す環境」にある
  - `release-steps.md` に「資格情報を使う処理」の節を足す。公開やトークンを使う確かめはマージ後の CI に置くこと、非機密の設定は `env_pass` に名前を 1 つずつ足すこと、`env_pass` に資格情報と、値に認証情報が入りうる変数名（認証つきのプロキシの URL など）を書かないこと、手順は `HOME` のファイルの資格情報を読めること、失敗の原因を手元で確かめるのは資格情報も外部への書き込みも伴わない手順だけで、組み立てと同じく絞った環境（`env -i`）で打つこと、公開や認証を伴う処理は承認を経た CI で確かめることを書く
  - 絞るのは環境変数だけで、ホームディレクトリの資格情報のファイルは制限しない。NDF はファイルの秘密に関与しないと、プロジェクト MVV の Value 12 が定めているためである
- **満たす受け入れ条件:** 無し（要求仕様の非機能の条件「セキュリティ」を満たす）
- **進め方:** 次を先にテストに書く。4 つの組み立て方式で、本番の固定した SHA の `env_pass` の変数（`NODE_EXTRA_CA_CERTS` など）と列 `test_command` が真の変数だけが手順に渡ること（差し替えた `run_step` が受けた `passed` で確かめる）。本番の `env_pass` に指定していない `REDMINE_API_KEY`・`NPM_TOKEN`・表に無い資格情報は渡らないこと。本番の `test.env_allow` に `NPM_*` を指定しても `NPM_TOKEN` は渡らないこと。`env_pass` に名前を書いた変数は、名前が完全一致すれば値を確かめずに渡ること（資格情報かどうかを NDF は見分けない。書かないことは手順書で案内する）。`env_pass` の `*` は何も許さないこと。GitHub の認証の値と `GIT_CONFIG_*` は `env_pass` に載せても渡らないこと。`units`・`base` で組み立ての作業場所の `env_pass` にだけ足した変数は渡らないこと。`base` で組み立ての途中に本番ブランチの参照を動かしても、開始時の SHA の `env_pass` が渡ること。`trunk` と `--prs` で git の起動が増えないこと。`rev_parse_all` が無い参照と `-` で始まる参照を混ぜると、終了コードが 0 でも `GitError` になること。承認資料を集める `collect` が `trunk`・`base` で今と同じ資料を返すこと（既存のテストのまま通ること）。`subprocess.run` を差し替え、秘密の値を含む `OSError`・`TimeoutExpired` を送出させても、`StepFailed` の文・`__cause__`・`__context__` に値が無く、固定の案内が付くこと。`subprocess.run` に渡る出力の先が `DEVNULL` であること。既存の `test_release_files.py`・`test_release_assemble.py`・`test_release_assemble_pulls.py` の `run_step` の呼び出しと差し替え関数は、新しいシグネチャに直す。手順の順番と `writes` の外の変化で止まる動きは、それらのテストのまま通ることを確かめる

## レビューの単位

分け方の理由: 合わせた見込みは約 3,250 行で、上限の 1,000 行を超える。そこで、設計書の決定ごとの 4 つの流れを別の単位にし、レーンの流れは詳細設計書の依存の向き（共有の部品 → 使う側）で 4 つに分けた。どの単位も単独でテストが通り、マージした後も動く。マージの順は、資格情報が途中の版で広く渡らない順にした（リリースの許可リスト → Redmine のキー、依頼の振り分け → レーンの起動の切り替え）。

目安の 400 行を超える単位と、2 つのタスクをまとめた単位の理由は次のとおりである。

- 「レーンの起動の切り替え」（約 950 行）: 目安の 400 行を超える。tmux の `start` のシグネチャを変えると今のリレーハブが動かなくなるので、`Tmux` のクラスの変更とリレーハブの切り替えを分けられない。失敗の片付けを排他の外で行う処理も、切り替えが足す片付けを排他の中で行う版を作らないために同じ単位にした
- 「環境の受け渡し」（約 550 行）: 受け取りと送り手が受け渡しの形を共有し、同じテストのファイルで組にして確かめる（詳細設計書の「単体テストの観点」）ので、1 つの単位にした。新しいファイルを足すだけで、使う側はまだ無い
- 「Redmine のキー」（約 420 行）: 退行テスト（Task 1）と取り除く処理を外す変更（Task 2）を同じ単位にし、レビューする人が縛ったテストと外した行を並べて読めるようにした

行数は `git diff --shortstat <ベース>...HEAD -- . ':(exclude)uv.lock'` で数え、生成する `docs/contracts/env.md` も数える。

<!-- ndf plan units render が書き直す -->

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| リリースの許可リスト | Task 10 | 無し | 320 | 1 | 無し | 1 |  |
| Redmine のキー | Task 1・2 | 5591:1・5591:3・5591:4・5591:5・5591:8・5591:9・5591:12・5591:13 | 420 | 2 | リリースの許可リスト（take_key と child_env の取り除きを外すと、除外の規則のままの step_env では Redmine のキーとほかの資格情報が、PR のブランチの設定から読むこともあるリリースの手順へ渡る（決定 3）。許可リストを先に入れる） | 5 |  |
| 止める規則 | Task 3 | 5591:6・5591:10・5591:11 | 160 | 3 | Redmine のキー（同じ関数 session_env.py::child_env と同じテストのファイル test_plan_keep.py・test_relay_redmine_key.py を触り、Redmine のキーを外す行を消した後の child_env を定数へ書き換える） | 7 |  |
| 環境の受け渡し | Task 4・5 | 5591:2・5591:5・5591:14 | 550 | 1 | 無し | 2 |  |
| tmux の部品 | Task 6 | 5591:2・5591:6 | 200 | 1 | 無し | 3 |  |
| 依頼の振り分け | Task 7 | 5591:15 | 340 | 1 | 無し | 4 |  |
| レーンの起動の切り替え | Task 8 | 5591:2・5591:5・5591:6・5591:14 | 950 | 2 | 環境の受け渡し（_launch が env_handoff.open_listener・deliver・pane_command を呼び、ペインのコマンドが bin/env_receive.py から始まる）、tmux の部品（Tmux._run と hub が tmux.socket_path・socket_dir・minimal_env・attach_command を呼ぶ）、依頼の振り分け（ソケットで依頼元の環境を送る前に、依頼したプロセスだけが自分の依頼を処理するようにしておく。逆順だと、別のシェルの drain が依頼を拾い、そのシェルの環境をペインへ送る。同じ関数 hub.py::drain と同じテストのファイル test_relay_hub.py も触る） | 6 |  |
| 一覧の生成 | Task 9 | 5591:7 | 300 | 4 | 止める規則（withheld_rows が session_env の PARTIAL_DROPS・SHARED_MARKS・RELAY_PIN と keep.restart_drop_rule を読む）、レーンの起動の切り替え（環境変数の表から列 tmux_arg を消すには、それを読む tmux.new_session_args を先に消しておく必要がある） | 8 |  |

## 並列と直列

<!-- ndf plan units render が書き直す -->

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | リリースの許可リスト、環境の受け渡し、tmux の部品、依頼の振り分け | リリースの許可リスト: 環境の受け渡し、tmux の部品、依頼の振り分け、レーンの起動の切り替え<br>環境の受け渡し: リリースの許可リスト、Redmine のキー、止める規則、tmux の部品、依頼の振り分け<br>tmux の部品: リリースの許可リスト、Redmine のキー、止める規則、環境の受け渡し、依頼の振り分け<br>依頼の振り分け: リリースの許可リスト、Redmine のキー、止める規則、環境の受け渡し、tmux の部品 | 無し |
| 2 | Redmine のキー、レーンの起動の切り替え | Redmine のキー: 環境の受け渡し、tmux の部品、依頼の振り分け、レーンの起動の切り替え<br>レーンの起動の切り替え: リリースの許可リスト、Redmine のキー、止める規則 | リリースの許可リスト → Redmine のキー: take_key と child_env の取り除きを外すと、除外の規則のままの step_env では Redmine のキーとほかの資格情報が、PR のブランチの設定から読むこともあるリリースの手順へ渡る（決定 3）。許可リストを先に入れる<br>環境の受け渡し → レーンの起動の切り替え: _launch が env_handoff.open_listener・deliver・pane_command を呼び、ペインのコマンドが bin/env_receive.py から始まる<br>tmux の部品 → レーンの起動の切り替え: Tmux._run と hub が tmux.socket_path・socket_dir・minimal_env・attach_command を呼ぶ<br>依頼の振り分け → レーンの起動の切り替え: ソケットで依頼元の環境を送る前に、依頼したプロセスだけが自分の依頼を処理するようにしておく。逆順だと、別のシェルの drain が依頼を拾い、そのシェルの環境をペインへ送る。同じ関数 hub.py::drain と同じテストのファイル test_relay_hub.py も触る |
| 3 | 止める規則 | 止める規則: 環境の受け渡し、tmux の部品、依頼の振り分け、レーンの起動の切り替え | Redmine のキー → 止める規則: 同じ関数 session_env.py::child_env と同じテストのファイル test_plan_keep.py・test_relay_redmine_key.py を触り、Redmine のキーを外す行を消した後の child_env を定数へ書き換える |
| 4 | 一覧の生成 | 一覧の生成: 無し | 止める規則 → 一覧の生成: withheld_rows が session_env の PARTIAL_DROPS・SHARED_MARKS・RELAY_PIN と keep.restart_drop_rule を読む<br>レーンの起動の切り替え → 一覧の生成: 環境変数の表から列 tmux_arg を消すには、それを読む tmux.new_session_args を先に消しておく必要がある |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 一番大きい `hub.py` は 638 行で、触るタスクは 10 のうち 2 つ（Task 7・8）、覆うテストは `test_relay_hub.py` の 56 件である。次に大きい `spec_render.py`（702 行）は 1 タスクだけが触る。#436 のように 1 つのファイルにタスクが集まる形ではない |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | (1) 環境を許可リストで絞る処理（`tmux.minimal_env` と `testing.slots.allowed_env`。`ndf_settings.step_env` は `allowed_env` を呼ぶ）、(2) Task 7・8 が続けて触る `hub.py` の `drain` | (1) は同じ列 `test_command` で絞る処理が 2 か所になる。(2) は 2 つの単位が同じ関数 `drain` を順に書き換えるので、単位をまたいで見ないと重複が分からない |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 自動のテストは tmux とペインのコマンドを偽の起動処理に差し替えるので、本物の tmux のサーバーでの動きを確かめられない | 設計書の「マージ前の試用」（試用 A〜C）を tmux 3.2 と最新の tmux で行い、結果をレーンの流れの最後の単位の PR の本文の「確かめたこと」に書く |
| [#5574](https://github.com/devbasex/ai-plugins/issues/5574) が同じ Redmine のアダプターを消す予定である | 先に入れた方に後の方が合わせる。Task 2 の変更は削るものが中心で、競合は小さい |

## 切り戻し手順

- 単位ごとの PR を、マージの逆の順で revert すれば戻る。依存のある組は、次の順を守る
  - 「Redmine のキー」を「リリースの許可リスト」より先に戻す。逆に戻すと、Redmine のキーが環境に残ったまま除外の規則の `step_env` に戻り、キーがリリースの手順に渡る
  - 「レーンの起動の切り替え」を「依頼の振り分け」より先に戻す。逆に戻すと、ソケットで環境を送る版で、別のシェルの `drain` が依頼を拾う
- 「レーンの起動の切り替え」の後に起動したレーンは `ndf-lanes-v2` のサーバーにいるので、戻した版の `ndf relay stop` は届かない。戻す前に `ndf relay stop` でレーンを止めておく。登録簿に起動中・片付け中のマーカーが無いことも確かめる
- 「依頼の振り分け」を戻すと、受付箱が `requests-v2` に戻り、`requests-v3` に残ったリクエストは処理されない。戻す前に受付箱が空であることを確かめる

## 完了の定義

- [ ] 受け入れ条件（5591:1〜15）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 要求仕様書の「検証手段」のテストが通る
- [ ] 設計書の「マージ前の試用」を tmux 3.2 と最新の tmux で行い、結果を実装 PR の本文に書いた
- [ ] レビューする人が、`env.md` の「子へ渡さない変数」の各行の理由が 2 つのどちらかに当たるかを読んで判定した（条件 7）
