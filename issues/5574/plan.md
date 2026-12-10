# Redmine: 利用者の側に一度置いた API キーで、ラッパーの会話・並列開発計画・人のいない実行が工程を進める実装計画（#5574）

受け入れ条件のハッシュ値: #5574=d477aaecf27e

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)
- 設計書: [design.md](./design.md)。詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`（公開インタフェースが変わる機能追加で、触るファイルが 4 を超える）

## 修正対象

詳細設計書の「モジュールマップ」から引き写した。関数ごとの仕様は詳細設計書の各セクションにある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/values.py` | 接続先の形を確かめる処理・そろえる処理・表示用の形を作る処理を置く（`endpoint_problem`・`endpoint_key`・`endpoint_shown`） |
| `plugins/ndf/src/ndf/core/tracker.py` | `_https` を `endpoint_problem` で確かめる形に変え、`parse_ref` のエラーから入力値を外す。`endpoint_key`・`_url_origin` を消す |
| `plugins/ndf/src/ndf/adapters/redmine_key.py`（新設） | 本人だけが読めるファイルを開いた実体で確かめる部品、キーのファイル、計画の接続先の記録、起動の値のファイル |
| `plugins/ndf/src/ndf/adapters/redmine.py` | `held_key` の判定の順序を変え、`key_refusal` を足し、`no_key_reason` の文を変え、`keyed_start_hint` を消す。`Client` はキーを引数だけで受ける |
| `plugins/ndf/src/ndf/adapters/agents.py` | AI の打つシェルのコマンドまでマーカーを届ける起動の引数（`marker_args`） |
| `plugins/ndf/src/ndf/domains/tickets/context.py` | `context_of` が管理先を確かめる。`user_config_dirs` が、OS の利用者の情報から求めたホームと環境変数の設定の場所を、解決せずに返す（`ConfigDir`）。`scan_roots_of` が走査の届かない worktree を起点に残す。`via_scope`・`root_ids`・`place_of` を新設する |
| `plugins/ndf/src/ndf/domains/tickets/read.py` | `client_of` がキーを渡し、食い違いの理由に表示用の形だけを入れる。`ticket`・`read_copy` のキーが無いときの分岐と文。`project_defines`・`_config_hits` が設定ファイルごとに検査するかを決める |
| `plugins/ndf/src/ndf/domains/tickets/cli.py` | `ndf tickets key`（`set`・`remove`・`status`）を文脈を開く前に振り分ける |
| `plugins/ndf/src/ndf/domains/records/close_release.py`・`issues_entry.py`、`plugins/ndf/src/ndf/domains/release/acceptance_record.py` | 停止理由の文を `no_key_reason()` に置き換える |
| `plugins/ndf/src/ndf/domains/relay/hub.py` | 新しい種別の要求の照合、起動の値のファイルの片付け、`spawn_env` から `REDMINE_URL` を外す |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | 要求元で接続先を決めて起動の値のファイルを書く。`ndf relay run` が起動の直後に取り出す |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | `ndf lanes start` で計画の接続先を決め、耐久ワークフローの起動の直後に記録から読み直す |
| `plugins/ndf/contracts/domains/env.json`・`plugins/ndf/docs/contracts/env.md` | `REDMINE_URL` の行に `tmux_arg: false` を足し、説明を改め、文書を作り直す |
| `plugins/ndf/contracts/domains/runtimes.json` | 列 `child_marker_args` を足す |
| `plugins/ndf/skills/development-workflow/references/issue-trackers.md` | キーの置き方、工程を進められる会話と実行、Factory との取り決め |

## タスク分解

分け方と順番の理由: 変更の種類は機能追加なので、最初に今の振る舞い（環境変数のキーで読み書きできる・GitHub Issues のリポジトリでは何も変わらない）を縛るテストを置く。続く順序は、詳細設計書の依存の向き（`values.py` ← `redmine_key.py` ← `redmine.py` ← `domains/*`・`progress/plan/cli.py`）に合わせる。下の層の部品を先に作ってから、使う側を切り替える。キーを読む経路（Task 2〜6）と、計画とレーンへ接続先を届ける経路（Task 8〜12）は、`redmine_key.py` の部品だけを共有する。そのため、キーを読む経路を先に通して受け入れ条件 1・4・9〜11 を確かめ、その後に並列開発計画の経路を積む。AI へのマーカー（Task 7）はどこにも依存しないので、ほかと並べて進められる。文書（Task 13）は、すべての振る舞いがそろった後の姿を書くので最後に置く。

### Task 1: 今の振る舞いを縛る退行テストを置く

- **対象ファイル:** `plugins/ndf/tests/adapters/test_redmine.py`、`plugins/ndf/tests/domains/relay/test_relay_redmine_key.py`
- **変更内容:** 環境変数 `REDMINE_API_KEY` を入れたプロセスでチケットを読み書きできること、NDF が起動した子のプロセスの環境と引数にキーが無いことを、この後の変更の前に縛る。今のコードで通ることを確かめてからコミットする
- **満たす受け入れ条件:** 10
- **進め方:** 今の振る舞いを縛るテストなので、最初から通る。通らなければ、テストの前提を直す（コードは変えない）

### Task 2: 接続先の形を限り、表示用の形を作る

- **対象ファイル:** `plugins/ndf/src/ndf/values.py`、`plugins/ndf/src/ndf/core/tracker.py`、`plugins/ndf/src/ndf/domains/tickets/context.py`、`plugins/ndf/src/ndf/domains/tickets/read.py`、`plugins/ndf/tests/test_values_endpoint.py`（新設）、`plugins/ndf/tests/core/test_tracker.py`
- **変更内容:** 詳細設計書の「接続先をそろえる処理」と「チケットの参照」。`endpoint_key` を `values.py` へ移し、呼ぶ所（`context.py` の `TicketsContext.endpoint_id`・`read.py` の `client_of` の比較・`parse_ref`）を向け直す。`client_of` の食い違いの理由に表示用の形だけを入れる。テストのファイル `test_values_endpoint.py` は、`values.py` を覆うテストのファイルが無いので新設する
- **満たす受け入れ条件:** 8
- **進め方:** 失敗するテスト（userinfo・クエリの URL を拒む、IPv6 の角括弧を保つ、理由に入力値が無い）→ 通す最小の実装 → 整理

### Task 3: 本人だけが読めるファイルを、開いた実体で確かめる部品を作る

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/redmine_key.py`（新設）、`plugins/ndf/tests/adapters/test_redmine_key.py`（新設）
- **変更内容:** 詳細設計書の「ACL の確かめ」。`home_dir`・`_open_home`・`open_private`・`has_acl`・`_check_file` と、`DirRule`・`KEY_RULES`・`STATE_RULES`・`FOREIGN_ACL_XATTRS`・`Cause`・`Refusal`・`KeyFileError`
- **満たす受け入れ条件:** 7
- **進め方:** 失敗するテスト（途中がリンク・グループが書ける・ACL がある・`umask 002` で作る・`/` からの各階層を前の記述子を基準に開く・NFSv4 の ACL の属性で確かめられない・macOS の拒否だけの ACL を許し許可の項目で止まる）→ 通す最小の実装 → 整理。ACL は `os.listxattr` と libc の読み込みを差し替えて確かめる。あわせて、macOS の `acl_get_entry` が最後の項目の次で返す `-1` と `EINVAL` を列挙の正常な終わりとして偽にし、それ以外の `errno` とタグの読み取りの失敗を確かめられないとするテストを足す

### Task 4: キーのファイルを読み書きする

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/redmine_key.py`、`plugins/ndf/tests/adapters/test_redmine_key.py`
- **変更内容:** 詳細設計書の「キーのファイルの部品」。`read_key`・`set_key`・`remove_key`・`key_status`・`_parse_entries`・`_rewrite_keys`
- **満たす受け入れ条件:** 7
- **進め方:** 失敗するテスト（項目名の重複・形の違う項目・ロックを取った後に読む順序・一時ファイルの ACL）→ 通す最小の実装 → 整理。あわせて、同じ値の `set` は書かずに成功し、違う値は `replace` が偽なら止まる、操作の記録にキーとベースパスが無い、のテストを足す

### Task 5: キーを持つかの判定と停止理由を、キーのファイルに合わせる

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/redmine.py`、`plugins/ndf/src/ndf/domains/tickets/context.py`、`plugins/ndf/src/ndf/domains/tickets/read.py`、`plugins/ndf/src/ndf/domains/records/close_release.py`、`plugins/ndf/src/ndf/domains/records/issues_entry.py`、`plugins/ndf/src/ndf/domains/release/acceptance_record.py`、`plugins/ndf/tests/adapters/test_redmine.py`、`plugins/ndf/tests/domains/tickets/test_read.py`、`plugins/ndf/tests/domains/relay/test_relay_redmine_key.py`
- **変更内容:** 詳細設計書の「キーを持つかを答える処理」「Redmine の REST API の部品」「チケットの文脈」「停止理由を出す所」。`keyed_start_hint` を消すので、呼ぶ 4 か所を同じタスクで `no_key_reason()` へ向ける
- **満たす受け入れ条件:** 1、5、8、9、10、11、12、13
- **進め方:** 失敗するテスト（ラッパーの会話の中でキーのファイルから読み書きする、マーカーがあると両方のキーがあっても送らない、マーカーが無くキーが無ければコピーがあっても止まる、理由にキーの値と「`command claude`」が無い）→ 通す最小の実装 → 整理。あわせて、環境変数のキーは起動の直後の `REDMINE_URL` と組にし、`REDMINE_URL` を別の接続先へ置き換えたときと起動の直後に `REDMINE_URL` が無いときに使わない、のテストを足す

### Task 6: キーの登録のコマンドを足す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/tickets/cli.py`、`plugins/ndf/tests/domains/tickets/test_cli.py`
- **変更内容:** 詳細設計書の「キーの登録のコマンド」。`main` の先頭で `key` を振り分け、`key_main`・`_read_key_input` を足す
- **満たす受け入れ条件:** 4、5
- **進め方:** 失敗するテスト（リポジトリの外で `NDF_FACTORY_RUN` があっても `set` が通り、その後に読み書きできる、マーカーのあるプロセスで `set`・`remove` を断る、`--url` を受け付けない）→ 通す最小の実装 → 整理。あわせて、`NDF_FACTORY_RUN` のあるプロセスで `set --replace` と `remove` を断り記録に `refused` が残る、`status` が接続先ごとに最後の操作を出す、のテストを足す。操作の記録は、入れ替えの直後の中断と確定の行の書き込みの失敗の後に、次の `status` と `set` が成否と実行者を出すこと、表示用の形が重なる 2 つの接続先を `endpoint_id` で見分けること、確定の行が途中まで書けた後でも次の `set` が途切れた行を閉じて成否を確定すること、`remove` で消した接続先の削除の成否と実行者を `status` が出すこと（確定の行を書けなかった削除も含む）、途切れた行の後の `unchanged`・`refused` の行が壊れないこと、`status` がキーのファイルと記録を同じ時点で読むこと、のテストを足す

### Task 7: NDF が起動した AI の打つコマンドまでマーカーを届ける

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/agents.py`、`plugins/ndf/src/ndf/adapters/claude.py`、`plugins/ndf/src/ndf/domains/relay/account_choice.py`、`plugins/ndf/contracts/domains/runtimes.json`、`plugins/ndf/src/ndf/domains/settings/delegate_run_cli.py`、`plugins/ndf/tests/adapters/test_agents_run.py`、`plugins/ndf/tests/adapters/test_claude.py`、`plugins/ndf/tests/domains/relay/test_relay_plan_claude.py`、`plugins/ndf/tests/domains/settings/test_delegate_run_cli.py`
- **変更内容:** 詳細設計書の「AI の起動」。`marker_args` と表 `runtimes` の列 `child_marker_args` を足し、`claude.py` の `call_claude` が先頭で `marker_settings` により `--settings` の JSON へマーカーを入れ、従量アカウントの起動では `account_choice.py` が `--settings` の JSON に従量の設定を重ねるときに元の `env` を残し、`claude.py` の `marker_held` が起動の直前に子へ渡す引数で確かめる。`claude.py`・`account_choice.py`・`delegate_run_cli.py` は設計書の「設計の結果」に無いが、詳細設計書の「AI の起動」が足すと決めているので足す
- **満たす受け入れ条件:** 11
- **進め方:** 失敗するテスト（Codex の起動の引数に `shell_environment_policy.set.NDF_AI_CHILD` がある、列の無い行で止まる、Claude Code の `--settings` の JSON がマーカーを持ちリポジトリの設定の `env` で上書きされない、別の `--settings` を渡されると起動しない）→ 通す最小の実装 → 整理。設計書の「未確認のまま残ること」にある Codex のコマンドの環境は、このタスクで NDF が使う版の Codex で確かめ、結果を単位の PR に書く。あわせて、マーカーの合成を `call_claude` の先頭（中継のアカウントの有無で分かれる前で、権限によらずすべての起動が通る所）に置き、エントリポイントの `call_claude` から、中継のアカウントを継がない起動と、従量アカウントの選択で `--settings` の JSON に従量の設定が重なった起動のそれぞれで、子が受け取る設定にマーカーが残る（どちらも設定のファイルを作らない）、権限が `FULL` でない起動でもマーカーが残る、`--settings` にファイルのパスを渡すと新しいファイルを作らずに止まる、のテストを足す

### Task 8: 計画の接続先の記録を読み書きする

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/redmine_key.py`、`plugins/ndf/tests/adapters/test_redmine_key.py`
- **変更内容:** 詳細設計書の「計画の接続先の記録」。`checkout_ident`・`checkout_match`・`own_record`・`plan_store_key`・`plan_lock`・`read_plan_records`・`write_plan_record`・`drop_plan_record`・`plan_records` と `PlanRecord`。保存キーはメインディレクトリの `st_ino` と計画 ID から作り、`.ndf/var/checkout-id`（`places.checkout_id`・`places.read_checkout_id`）は使わない
- **満たす受け入れ条件:** 3、5
- **進め方:** 失敗するテスト（グループに読める・持ち主が違う・階層がリンクのときに値を使わない、同じ計画 ID と違うメインディレクトリの `st_ino` で別の保存キーになる、`st_dev` だけが変わっても同じ保存キーで `moved` と照合する、項目の欠けた記録を読み書きしない、ロックを取った後に実体が違えば取り直す、同じ保存キーに 2 つのチェックアウトの記録を持て、片方を書き直しても消してももう一方が残る、`plan_lock(wait=False)` がロックを待たずに偽を返す、`drop_plan_record` が最後の記録を消すとロックのファイルも消す）→ 通す最小の実装 → 整理。`plan_lock` のテストは、実際のロックの待ちと子プロセスを使わず、`fcntl.flock` と `os.stat` を差し替えて、同じプロセスの中で取る順序と取り直しの分岐を確かめる。あわせて、`.ndf/var/checkout-id` を書き換えても保存キーが変わらない、のテストを足す

### Task 9: 計画の開始・再開と耐久ワークフローの起動で接続先を決める

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/plan/keep.py`、`plugins/ndf/src/ndf/progress/plan/wait.py`（記録が無いか読めないときの定型の警告を抑える）、`plugins/ndf/src/ndf/progress/plan/__init__.py`（`set_endpoint_token`）、`plugins/ndf/src/ndf/progress/plan/endpoint.py`（新設。`plan_endpoint`）、`ndf lanes start` の引数 `--replace-endpoint`、`plugins/ndf/contracts/limits/redmine.plan-record-retention.json`・`plugins/ndf/contracts/limits/redmine.plan-record-sweep.json`（新設）、`plugins/ndf/src/ndf/progress/plan/run.py`（`Where.main_dir`・`Where.checkout`）、`plugins/ndf/src/ndf/progress/command.py`（`prepare_checkout_store`）、`plugins/ndf/tests/progress/test_plan_keep.py`
- **変更内容:** 詳細設計書の「計画の開始と再開と耐久ワークフローの起動」。`_fix_plan_endpoint`・`_plan_endpoint`・`_drop_finished_endpoint` を足し、`_dispatch`・`_cmd_run`・`_ensure_keeper` と `keep.run` の結果の分類を変える。保存キーとチェックアウトの識別は、`_where` が `command.prepare_checkout_store` から受け取る主 worktree のルート（`places.main_dir`）で求め、`.ndf/var/checkout-id` は使わない。有効な記録が無い場合は、計画の状態を変える前に接続先を記録する。有効な記録があれば、その接続先と `token` を使い、記録を書き直さない。`_cmd_create` は、計画ファイルを渡す経路でも `--resume` の経路でも、計画の変更と同じトランザクションで `set_endpoint_token` を呼び、記録の `token` と計画の状態の `endpoint_token` が一致するときだけ記録を有効とする。記録する時点と識別の取得元は、詳細設計書の「計画の接続先の記録」の「チェックアウトの識別」と、「計画の開始と再開と耐久ワークフローの起動」の「記録と計画の対応」に従う。記録を消すのは、耐久ワークフローが計画の終わりを処理し終えた後と、見守りプロセスが止まっている間に終わった計画を `_ensure_keeper` が見つけたときと、間隔を空けて打つ `_sweep_plan_records` の回収である。どれも今のチェックアウトの、`token` が一致する記録だけを消す（回収の保持期間の条件を除く）。中止の状態を確定する `_cmd_stop` では消さない。`keep.py` は設計書の「設計の結果」に無いが、詳細設計書が足すと決めているので足す。計画の記録を片付けるコマンドで記録を消す場所は、詳細設計書のとおりこのタスクで探し、あれば足す
- **満たす受け入れ条件:** 3、12
- **進め方:** 失敗するテスト（記録のある計画を `REDMINE_URL` の無いシェルから再開できる、別の `REDMINE_URL` で止まる、並べた 2 つの `start`、コミットの前の強制終了（記録はあるが `token` が計画と一致しない）とコミットの直後の強制終了（既存の計画の再開でも記録が有効のまま残る）、チェックアウトを移した後と `st_dev` が変わった後も記録を読み片付けが消さない、記録が無いと環境変数のキーがあっても耐久ワークフローを起動せず `--resume` を案内する、完了と中止の後に記録が消え `cancel_failed` では残る、見守りプロセスが止まった間に終わった計画の記録を `_ensure_keeper` が消す、GitHub Issues のリポジトリでは記録しない、`start.json` に `REDMINE_URL` が無い）→ 通す最小の実装 → 整理。あわせて、既存の計画に記録の無い開始で、コミットの前の失敗と、同じ名前の別の計画のファイルで断られた開始の記録が有効にならない、記録が読めないときは記録を変えずに原因ごとの案内で止まり `--resume` を案内しない、`ndf lanes wait` も記録が無ければ見守りプロセスを起動せず、記録が読めないときに `--resume` の定型の警告を出さない、`_cmd_run` が実際に返す結果 JSON を `keep._read_outcome` に通すと起動し直さない、計画の無い取り残しの記録を片付けが消す、記録の無い既存の計画を `--resume` で再開すると `endpoint_token` が書かれ耐久ワークフローが起動する、コミットの結果が分からない例外で記録を残す、有効な記録のある再開で記録を書き直さない、`_drop_finished_endpoint` が同じ保存キーの別のチェックアウトの記録を消さない、片付けが別の計画のロックを待たず間隔の中では `plans` を読まない、元のパスに無く保持期間を過ぎた別のチェックアウトの記録を片付けが消す、案内の文に `REDMINE_URL=` の形のコマンドが無い、`token` が一致しない `moved` の記録を選ばず書き換えも削除もしない、DB を共有するとき別のチェックアウトの記録を `--replace-endpoint` なしで無効にしない、`ndf lanes wait` が見守りプロセスの動いている間は記録を読まない、同時の開始で片付けの全体の読み取りが 1 回だけになる、記録の無い計画の照会でロックのファイルが残らない、のテストを足す

### Task 10: レーンの起動の値のファイルを読み書きする

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/redmine_key.py`、`plugins/ndf/contracts/limits/relay.launch-result-retention.json`（新設）、`plugins/ndf/tests/adapters/test_redmine_key.py`
- **変更内容:** 詳細設計書の「レーンの起動の値」のうち、ファイルの部品（`write_launch_values`・`peek_launch_values`・`bind_launch_name`・`take_launch_values`・`drop_launch_values`・`sweep_launch_values`・`hub_store_key`・`record_result`・`read_result`・`LaunchValues`・`LaunchHandle`・`LAUNCH_IDENT`）
- **満たす受け入れ条件:** 6
- **進め方:** 失敗するテスト（`os.rename` が先に移されたと答えると取り出しを断る、公開の前に `LOCK_SH` を取る、要求元か取り出す側が `LOCK_SH` を持つ間は片付けない、取り出しの途中で残った `.taken` を片付ける、別のハブの保存キーのディレクトリに触れない、形の外れた識別子でファイルに触れない、1 件の `OSError` で片付けが止まらない）→ 通す最小の実装 → 整理。競合は、実際のロックの待ちと子プロセスを使わず、`fcntl.flock`・`os.rename`・`os.unlink` を差し替えて、同じプロセスの中で順序と競合に負けたときの分岐を確かめる。あわせて、`record_result` が要求 ID ごとに 1 回だけ記録を作り `read_result` が名前と中身の要求 ID の違うファイルを使わない、保持期間を過ぎた結果の記録を片付ける、書き手が公開の前に終わった `.tmp`・`.bind.tmp` を片付け、書き込み中（`LOCK_SH` がある）の一時ファイルを残す、一時ファイルを作ってからロックを取るまでの間に割り込んだ片付けがディレクトリの錠を取れずに消さない、識別子の中のハブの保存キーが渡された保存キーと違えばファイルに触れずに断る、のテストを足す

### Task 11: ハブが起動の値のファイルを照合し、`ndf relay run` が取り出す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/hub.py`、`plugins/ndf/src/ndf/domains/relay/cli.py`、`plugins/ndf/tests/domains/relay/test_relay_redmine_key.py`、`plugins/ndf/tests/domains/relay/test_relay_hub.py`
- **変更内容:** 詳細設計書の「レーンの起動の値」のうち、使う側（`hub.py` の `handle`・`spawn`・`restart`・`_launch`・`_launch_matches`・`launch_base_kind`・`_carries_cap`・`submit`・`drain`、`relay/cli.py` の `_run`・`_adopt_launch_values`・`run` のパーサーと `OWN_OPTIONS`）と、新しい 3 つの要求の種別。`drain` は処理の前に要求を `.claimed` へ移して引き受け、初めに `settle_claimed`、最後に `sweep_launch_values` を呼ぶ。`ndf relay ls` も、ハブの排他を待たずに取れたときに `settle_claimed` と `sweep_launch_values` を呼ぶ
- **満たす受け入れ条件:** 2、6
- **進め方:** 失敗するテスト（グローバル環境に別の `REDMINE_URL` を持つ tmux のサーバーでもファイルの値で置き換わる、ファイルが無ければ起動の失敗で、理由が期限を待たずに要求元へ返る、対象や世代の食い違いで断る、旧版のハブが断ると書き直す、ハブの `_launch` が組み立てる引数の並びをそのまま `ndf relay` の入口に通すと `--launch-values` が `_run` に届く、名前を省いた `spawn` がハブの割り当てた名前で起動する、計画外の起動で別の計画名の残る tmux のサーバーでも照合が通る、`spawn --replace` の新しい種別が置き換えとして扱われ上限が載る、ハブが引き受けた後の時間切れで要求元が起動の値のファイルを消さない）→ 通す最小の実装 → 整理。あわせて、照合に失敗した要求でハブが起動の値のファイルを消さず要求元が消す、Redmine でない起動先の `restart` も世代が変わっていれば対象を止めない、前のハブが残した `.claimed` を登録簿の `launch_request` で確かめて成功・失敗・結果不明を答え、`start_seen` が未確定なら `.claimed` を残して失敗と答えない、要求元が時間切れで `.claimed` を消さず `.gone` を作り、ハブが回答を書かずに `hub-log.jsonl` に結果を残す、確定した結果の記録のある `.claimed` は登録簿を読まずにその結果で答え、記録と `hub-log.jsonl` の行を増やさない、結果はホームの本人だけが書ける `results` に置き要求の保存先の偽の結果を使わない、`drain` が先に確定した要求の結果も `ndf relay ls` が出す、ハブの排他を待たずに取れた `ndf relay ls` が `settle_claimed` で確定できる結果を確定し一覧に出す、取り出しの失敗で `wrapper.json` に `state: stopped` と理由が書かれ `_confirm` が期限を待たずに返す、のテストを足す

### Task 12: 要求元が接続先を決めてレーンへ渡し、tmux の引数と環境から外す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/cli.py`、`plugins/ndf/src/ndf/domains/relay/hub.py`、`plugins/ndf/src/ndf/progress/lane/launch.py`（`--plan-id`）、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/docs/contracts/env.md`、`plugins/ndf/tests/domains/relay/test_relay_redmine_key.py`、`plugins/ndf/tests/domains/relay/test_relay_cli.py`
- **変更内容:** 詳細設計書の「レーンの起動の値」のうち、要求元（`relay/cli.py` の `_hub`・`_launch_endpoint`、`spawn` のパーサーと `OWN_OPTIONS["spawn"]` の `--plan-id`）と `hub.py` の `spawn_env`（`REDMINE_URL` を外し、`NDF_RELAY_PLAN` を必ず入れる）。環境変数の表の `REDMINE_URL` の行に `tmux_arg: false` を足し、`REDMINE_API_KEY` の行の説明を改め、`env.md` を作り直す
- **満たす受け入れ条件:** 2、3、6
- **進め方:** 失敗するテスト（計画のレーンは記録の値、`spawn --cwd` は起動先で Redmine と判定する、処理する側の環境の値を使わない、`new-session` の引数と tmux へ渡す環境に `REDMINE_URL` が無い、GitHub Issues のレーンでは `REDMINE_URL` が消える）→ 通す最小の実装 → 整理。あわせて、耐久ワークフローが `--plan-id` を渡す計画のレーンでは、要求元がリポジトリの識別を求め直さない（差し替えた `command.repo_id` が呼ばれない）、`progress/lane/launch.py` が組み立てる引数の並びをそのまま `relay.main` に通すと `--plan-id` が Claude Code の引数に回らない、設定に `url` の無いリポジトリでも別の計画の計画 ID で止まり、リモートの URL を変えた後に旧リモートの同じ名前の計画の記録を使わない、手で打つ `spawn --plan` でメインディレクトリを求め直さず、git の実行が `remote get-url` の 1 回だけである（差し替えた `places.main_dir`・`git.main_worktree_of` が呼ばれない）、手で打つ `spawn --plan` と `restart` でもコミットの前に終わった開始の記録（`endpoint_token` と一致しない）を使わない、計画の記録が読めないときに `--resume` を案内しない、のテストを足す

### Task 13: 課題管理ツールごとの事情の文書を書き直す

- **対象ファイル:** `plugins/ndf/skills/development-workflow/references/issue-trackers.md`
- **変更内容:** 詳細設計書の「課題管理ツールごとの事情」の 3 つ（キーの置き方、工程を進められる会話と実行、Factory との取り決め）
- **満たす受け入れ条件:** 14
- **進め方:** 文書の変更なのでテスト駆動にしない（`.md` の文言を照合するテストは書かない決まり）。書く前に、文書に載せる `ndf tickets key` のコマンドを打って結果を確かめる

## レビューの単位

分け方の理由: 見込みの差分が 1,000 行を大きく超えるので、タスクの依存の向きで 11 の単位に分けた。どの単位も、終えた時点でテストが通り、それまでの振る舞いを壊さない。新設の `redmine_key.py` は 4 つのタスクが足していく。そこで、キーのファイル（単位「キーのファイル」）、計画の接続先の記録、起動の値のファイルの順に単位を分けた。同じファイルの末尾へ並べて足す行の衝突を避けるため、これらは依存で直列にした。ハブと `ndf relay run` の受け取る側（単位「ハブの照合と取り出し」）は、値を書く側（単位「レーンへの受け渡しと文書」）より先にする。受け取る側が先にあれば、書く側を足した時点でレーンへ値が届くためである。行数は、追加と削除の和の見込みで、`uv.lock` と `plugins/ndf/docs/contracts/env.md`（表から作り直すファイル）を数えない。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 退行テストと接続先の形 | Task 1・2 | 5574:8・5574:10 | 350 | 1 | 無し | 1 |  |
| 開いた実体の確かめ | Task 3 | 5574:7 | 350 | 1 | 無し | 2 |  |
| キーのファイル | Task 4 | 5574:7 | 380 | 2 | 開いた実体の確かめ（キーのファイルを、確かめの部品（open_private・has_acl）で開く。同じ新設のファイルに足す）、退行テストと接続先の形（キーのファイルの項目名を、values.py へ移した endpoint_problem・endpoint_key でそろえる） | 4 |  |
| キーを持つかの判定 | Task 5 | 5574:1・5574:5・5574:8・5574:9・5574:10・5574:11・5574:12・5574:13 | 390 | 3 | キーのファイル（held_key がキーのファイルを read_key で読む）、退行テストと接続先の形（同じファイル（tickets/context.py・tickets/read.py・退行テストのファイル）を触り、表示用の形 endpoint_shown を使う） | 5 |  |
| キーの登録のコマンド | Task 6 | 5574:4・5574:5 | 260 | 4 | キーを持つかの判定（人のいない実行のテストが、set で置いたキーで読み書きできることを、ファイルを読む held_key で確かめる） | 7 |  |
| AI へのマーカー | Task 7 | 5574:11 | 130 | 1 | 無し | 3 |  |
| 計画の接続先の記録 | Task 8 | 5574:3・5574:5 | 220 | 3 | キーのファイル（同じ新設のファイル redmine_key.py の末尾へ足すので、並べると行が衝突する） | 6 |  |
| 計画の開始と耐久ワークフロー | Task 9 | 5574:3・5574:12 | 380 | 4 | 計画の接続先の記録（ndf lanes start と _cmd_run が plan_lock・read_plan_records・write_plan_record を使う） | 8 |  |
| 起動の値のファイル | Task 10 | 5574:6 | 260 | 4 | 計画の接続先の記録（同じ新設のファイル redmine_key.py の末尾へ足すので、並べると行が衝突する） | 9 |  |
| ハブの照合と取り出し | Task 11 | 5574:2・5574:6 | 380 | 5 | 起動の値のファイル（ハブと ndf relay run が peek_launch_values・take_launch_values・sweep_launch_values を使う）、キーを持つかの判定（同じテストのファイル test_relay_redmine_key.py を触る） | 10 |  |
| レーンへの受け渡しと文書 | Task 12・13 | 5574:2・5574:3・5574:6・5574:14 | 380 | 6 | ハブの照合と取り出し（要求元が書く新しい種別の要求を、ハブと ndf relay run が受け取れるようにしてから書き始める。同じファイル hub.py・relay/cli.py を触る）、計画の開始と耐久ワークフロー（計画のレーンの接続先を、ndf lanes start が書いた計画の接続先の記録から読む）、キーの登録のコマンド（文書に載せる ndf tickets key のコマンドを、書く前に打って確かめる） | 11 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 退行テストと接続先の形、開いた実体の確かめ、AI へのマーカー | 退行テストと接続先の形: 開いた実体の確かめ、AI へのマーカー<br>開いた実体の確かめ: 退行テストと接続先の形、AI へのマーカー<br>AI へのマーカー: 退行テストと接続先の形、開いた実体の確かめ、キーのファイル、キーを持つかの判定、キーの登録のコマンド、計画の接続先の記録、計画の開始と耐久ワークフロー、起動の値のファイル、ハブの照合と取り出し、レーンへの受け渡しと文書 | 無し |
| 2 | キーのファイル | キーのファイル: AI へのマーカー | 開いた実体の確かめ → キーのファイル: キーのファイルを、確かめの部品（open_private・has_acl）で開く。同じ新設のファイルに足す<br>退行テストと接続先の形 → キーのファイル: キーのファイルの項目名を、values.py へ移した endpoint_problem・endpoint_key でそろえる |
| 3 | キーを持つかの判定、計画の接続先の記録 | キーを持つかの判定: AI へのマーカー、計画の接続先の記録、計画の開始と耐久ワークフロー、起動の値のファイル<br>計画の接続先の記録: キーを持つかの判定、キーの登録のコマンド、AI へのマーカー | キーのファイル → キーを持つかの判定: held_key がキーのファイルを read_key で読む<br>退行テストと接続先の形 → キーを持つかの判定: 同じファイル（tickets/context.py・tickets/read.py・退行テストのファイル）を触り、表示用の形 endpoint_shown を使う<br>キーのファイル → 計画の接続先の記録: 同じ新設のファイル redmine_key.py の末尾へ足すので、並べると行が衝突する |
| 4 | キーの登録のコマンド、計画の開始と耐久ワークフロー、起動の値のファイル | キーの登録のコマンド: AI へのマーカー、計画の接続先の記録、計画の開始と耐久ワークフロー、起動の値のファイル、ハブの照合と取り出し<br>計画の開始と耐久ワークフロー: キーを持つかの判定、キーの登録のコマンド、AI へのマーカー、起動の値のファイル、ハブの照合と取り出し<br>起動の値のファイル: キーを持つかの判定、キーの登録のコマンド、AI へのマーカー、計画の開始と耐久ワークフロー | キーを持つかの判定 → キーの登録のコマンド: 人のいない実行のテストが、set で置いたキーで読み書きできることを、ファイルを読む held_key で確かめる<br>計画の接続先の記録 → 計画の開始と耐久ワークフロー: ndf lanes start と _cmd_run が plan_lock・read_plan_records・write_plan_record を使う<br>計画の接続先の記録 → 起動の値のファイル: 同じ新設のファイル redmine_key.py の末尾へ足すので、並べると行が衝突する |
| 5 | ハブの照合と取り出し | ハブの照合と取り出し: キーの登録のコマンド、AI へのマーカー、計画の開始と耐久ワークフロー | 起動の値のファイル → ハブの照合と取り出し: ハブと ndf relay run が peek_launch_values・take_launch_values・sweep_launch_values を使う<br>キーを持つかの判定 → ハブの照合と取り出し: 同じテストのファイル test_relay_redmine_key.py を触る |
| 6 | レーンへの受け渡しと文書 | レーンへの受け渡しと文書: AI へのマーカー | ハブの照合と取り出し → レーンへの受け渡しと文書: 要求元が書く新しい種別の要求を、ハブと ndf relay run が受け取れるようにしてから書き始める。同じファイル hub.py・relay/cli.py を触る<br>計画の開始と耐久ワークフロー → レーンへの受け渡しと文書: 計画のレーンの接続先を、ndf lanes start が書いた計画の接続先の記録から読む<br>キーの登録のコマンド → レーンへの受け渡しと文書: 文書に載せる ndf tickets key のコマンドを、書く前に打って確かめる |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触る既存のファイルで最も大きいのは `adapters/claude.py`（980 行）と `progress/plan/cli.py`（823 行）で、どちらも起動か入口の処理に足すだけである。同じファイルを触るタスクの割合は、新設の `redmine_key.py` の 4/13 が最も高く、既存のファイルでは `hub.py`・`relay/cli.py` の 2/13 である。そのファイルを読み込むテストのファイルは `progress/plan/cli` が 13、`relay/hub` が 13、`relay/cli` が 14、`adapters/redmine` が 10 あり、積む前に覆いが足りない箇所は無い |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | (1) `redmine_key.py` の 3 種類のファイル（キーのファイル・計画の接続先の記録・起動の値のファイル）の、一時ファイルを経由して書く処理の重複。(2) 計画の開始（`progress/plan/cli.py` の `_fix_plan_endpoint`）と、レーンの要求元（`relay/cli.py` の `_launch_endpoint`）が、それぞれ設計書の決定 5 の表で接続先を決める処理の重複 | (1) は別々の単位で同じファイルへ足すので、単位の中では重複が見えない。(2) は別々の単位が、同じ表を別のファイルで実装する |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| Codex の `shell_environment_policy.set` が、コマンドの環境を絞る設定を入れた状態でもマーカーを届けるかが、資料を読んだだけで未確認である（設計書の「未確認のまま残ること」） | Task 7 で、NDF が使う版の Codex で絞る設定を入れて確かめる。届かなければ、単位「AI へのマーカー」を止めて設計へ戻す |
| macOS の ACL の確かめ（`acl_get_fd_np`）は、CI が Linux なので実機で通らない | テストは libc を差し替えて分岐を確かめる。実機の確かめはリリース後に macOS の利用者が行う（設計書の「未確認のまま残ること」） |
| Redmine の子プロジェクトの検索（[#5564](https://github.com/devbasex/ai-plugins/issues/5564)）が `tickets/read.py` を触りうる | 先にマージされたら、単位「キーを持つかの判定」の取り込みで行の衝突を解く。振る舞いは重ならない（設計書の「影響と危険」） |
| `held_key` が「キーを持つ」と答えるプロセスが増え、キーを持たない前提の分岐（`tickets_stage` の未書き込みのマーカー、`loop/acceptance` の手元の記録の書き出し）が書き込む側へ進む | 目的どおりの変化として、Task 5 のテストでレーンの中から書き込むことを確かめる |

## 完了の定義

- [ ] 受け入れ条件 1〜14 をすべて満たし、条件ごとに確かめ方（要求仕様書の「検証手段」）と結果が対応している
- [ ] 各単位で、変更した範囲のテスト（`uv run --frozen --project plugins/ndf pytest -c plugins/ndf/pyproject.toml --rootdir plugins/ndf <範囲> -q`）と、`bash scripts/check-lint.sh`・`python3 scripts/check-script-structure.py`・`python3 scripts/check-ndf-contracts.py` が通る
- [ ] すべての単位をマージした後、スプリントブランチで全体のテストが通る
- [ ] リリース後の確認の計画（要求仕様書）の 5 行を、配ったバージョンで確かめる。Factory の行は Factory の側の準備ができるまで未確認として残す
