# Redmine: 利用者の側に一度置いた API キーで工程を進めるための詳細設計（#5574）

元の設計書は [design.md](./design.md) である。この文書は、設計書の構成要素をファイルと関数の粒度へ下ろす。決定の中身は設計書の「決定の記録」を番号で指し、ここで新たに決めたことにだけ理由を書く。

この文書で使う NDF の呼び名は次のとおりである。「この設計で新設」と付けたもの以外は今ある仕組みの呼び名である。今ある仕組みの意味をこの設計で変えるものは、変えた後の意味を「この設計の後は」と書き分ける。

| 呼び名 | 意味 |
| --- | --- |
| ラッパー | 利用者の `claude` を起動し、会話の区切りで自動的に次の会話を始める NDF の仕組み（`ndf relay run`） |
| 並列開発計画（計画） | 複数の作業の流れ（レーン）をまとめて同時に進める単位。`ndf lanes start` で始める |
| レーン | 並列開発計画の中で、作業の流れ 1 つを受け持つ会話。ラッパーが tmux の中で動かす |
| 耐久ワークフロー | 計画を進める処理（`ndf lanes run` の `_cmd_run`）。途中で落ちても、記録した所から続けられる |
| 見守りプロセス | 耐久ワークフローを監視し、落ちたら起動し直すプロセス |
| ハブ | 同じマシンで最初に起動したラッパーが兼ねるプロセス。レーンの起動の要求をファイルで受け取り、同時に動かす数を判定して tmux でレーンを起動する |
| 登録簿 | ハブだけが書く、名前つきのラッパー（レーン）の名前・作業の場所・最初の引数・tmux のセッションの表（`registry.json`） |
| 席 | 登録簿に、レーンの名前ごとに記録した起動の枠。続きの起動は、同じ席なら同時に動かす数の判定を通さない。席の照合は、要求の席と登録簿の席が同じかを比べること |
| 要求元 | ハブへレーンの起動の要求を書くプロセス（`ndf relay spawn`・`restart` など） |
| 起動の値のファイル | この設計で新設。レーンを起動するときに、要求元が接続先（`REDMINE_URL`）をレーンへ渡す、本人だけが読める一時ファイル。レーンが 1 回だけ取り出して消す |
| 中継のアカウントを継いだ起動 | ラッパーが選んだ Claude のアカウント（環境変数 `NDF_CLAUDE_ACCOUNT`）を受け継いで、子の `claude` を起動すること（コードでは `_inherited`） |
| 従量アカウントの起動・キーの起動 | 利用上限の無い従量の接続（Bedrock か Anthropic API）での起動と、登録済みの Claude（Anthropic）の API キーでの起動。ここでの API キーは Claude の接続に使うもので、Redmine の API キーとは別である。どちらも `account_choice` が `--settings` の JSON に従量の設定を重ねる |
| 相手役・修正担当 | cross-review などで、レビューや修正を任せるために NDF が非対話で起動する AI（Codex など） |
| Factory | NDF を Web から使うサービス。人の操作なしに NDF の工程を進める実行（人のいない実行）を起動する。その実行ジョブは環境変数 `NDF_FACTORY_RUN` を持つ。キーの準備を任されることがある |
| マーカー（`NDF_AI_CHILD`） | NDF が起動した AI のプロセスであることを示す、今ある環境変数。この設計の後は、このマーカーのあるプロセスはキーの出所によらずキーを使わない（設計書の決定 4。今は、マーカーによらず、子のプロセスにキーが届かないことで接続しない） |

## モジュールマップ

この設計では、キーのファイル・計画の接続先の記録・起動の値のファイルの 3 つを、新設する 1 つのモジュール（`adapters/redmine_key.py`）にまとめる。3 つとも「ホームの下の、本人だけが読めるファイルを、開いた実体で確かめて読み書きする」同じ規則で守るため、確かめの部品（階層を 1 つずつ開く処理と ACL の確かめ）を共有する。接続先の形をそろえる処理は、最も下の層の `values.py` へ移す。

```text
plugins/ndf/src/ndf/
├── values.py                         # endpoint_key を移し、形の確かめと表示用の形を足す
├── core/tracker.py                   # URL の確かめと parse_ref のエラーの文を変える
├── adapters/
│   ├── redmine_key.py *              # キーのファイル・計画の接続先の記録・起動の値のファイル・ACL の確かめ
│   ├── redmine.py                    # held_key の判定を変え、Client が自分でキーを得ないようにする
│   └── agents.py                     # Codex のシェルのコマンドへマーカー NDF_AI_CHILD を届ける
├── domains/
│   ├── tickets/{cli,context,read}.py # ndf tickets key、context_of の確かめ、停止の分岐
│   ├── records/{close_release,issues_entry}.py
│   ├── release/acceptance_record.py
│   └── relay/{hub,cli}.py            # 起動の値のファイルの要求と ndf relay run の取り出し
└── progress/plan/cli.py              # ndf lanes start の接続先の決定と _cmd_run の読み直し
plugins/ndf/contracts/domains/{env,runtimes}.json
```

依存の向き: `values.py`（標準ライブラリだけ）← `core/tracker.py`・`adapters/redmine_key.py` ← `adapters/redmine.py` ← `domains/*`・`progress/plan/cli.py` の一方向である。`redmine_key.py` は `values.py` と標準ライブラリ（`os`・`pwd`・`fcntl`・`ctypes`・`json`）だけを読み、`core/` と `domains/` を読まない。`domains/relay/cli.py` は計画の保存キーを作るために `progress/plan` の `plan_id` を読む（`domains` から `progress` を読む向きは既にある。例: `domains/relay/wrapper_notice.py`）。循環は無い。

分け方の理由: 接続先をそろえる処理を `values.py` へ移すのは決定 8 のとおり、下の層の `redmine_key.py` からも呼ぶためである。3 種類のファイルを 1 モジュールにまとめるのは、詳細設計で決めた。確かめの規則（「接続先を残すファイルの確かめ」）が 1 つであり、ファイルごとにモジュールを分けると、確かめの部品を別のモジュールへ公開する境界が増えるためである。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/values.py` | 変更 | 接続先の形を確かめ、そろえ、表示用の形にする | 標準ライブラリ | モジュール | `endpoint_problem`（新設）・`endpoint_key`（`core/tracker.py` から移す・変更）・`endpoint_shown`（新設） |
| `plugins/ndf/src/ndf/core/tracker.py` | 変更 | 設定と `REDMINE_URL` を確かめ、参照を読む | `values` | モジュール | `_https`（変更）・`parse_ref`（変更）・`endpoint_key`（削除。`values` へ移す）・`_url_origin`（削除） |
| `plugins/ndf/src/ndf/adapters/redmine_key.py` | 新設 | 本人だけが読めるファイルを開いた実体で確かめて読み書きする | `values` | モジュール | `home_dir`・`_open_home`・`open_private`・`has_acl`・`read_key`・`append_key_log`・`set_key`・`remove_key`・`key_status`・`checkout_ident`・`checkout_match`・`own_record`・`plan_store_key`・`plan_lock`・`read_plan_records`・`write_plan_record`・`drop_plan_record`・`plan_records`・`write_launch_values`・`peek_launch_values`・`bind_launch_name`・`take_launch_values`・`drop_launch_values`・`sweep_launch_values`・`hub_store_key`・`record_result`・`read_result` |
| `plugins/ndf/src/ndf/adapters/redmine.py` | 変更 | キーを持つかを答え、REST API を呼ぶ | `redmine_key`・`values`・`http`・`run_log` | モジュール・`Client` | `take_key`（変更）・`held_key`（変更）・`key_refusal`（新設）・`key_endpoint`（新設）・`no_key_reason`（変更）・`keyed_start_hint`（削除）・`Client.__init__`（変更）・`Client._call`（変更） |
| `plugins/ndf/src/ndf/adapters/agents.py` | 変更 | AI の起動の引数にマーカーの届け方を足す | `contracts.facts` | モジュール | `marker_args`（新設） |
| `plugins/ndf/src/ndf/adapters/claude.py` | 変更 | Claude Code の `--settings` にマーカーを入れ、起動の直前に子へ渡す設定の値を確かめる | `agents` | モジュール | `marker_settings`・`marker_held`（新設）・`call_claude`・`_launch_once`（変更） |
| `plugins/ndf/src/ndf/domains/tickets/context.py` | 変更 | 管理先を確かめて文脈を作る | `tracker`・`redmine_key` | モジュール | `context_of`（変更）・`ConfigDir`（新設）・`TicketsContext`（変更）・`scan_roots_of`（変更）・`via_scope`・`root_ids`・`place_of`（新設）・`user_config_dirs`（変更） |
| `plugins/ndf/src/ndf/domains/tickets/read.py` | 変更 | 送り先を確かめて `Client` を作り、チケットを読む | `redmine`・`values` | モジュール | `client_of`（変更）・`ticket`（変更）・`read_copy`（変更）・`project_defines`（変更）・`_config_hits`（変更） |
| `plugins/ndf/src/ndf/domains/tickets/cli.py` | 変更 | `ndf tickets key` を文脈を開く前に振り分ける | `redmine_key`・`values` | モジュール | `main`（変更）・`key_main`（新設） |
| `plugins/ndf/src/ndf/domains/records/close_release.py` | 変更 | 停止理由の文を差し替える | `redmine` | モジュール | `_closing_context` の停止の文（変更） |
| `plugins/ndf/src/ndf/domains/records/issues_entry.py` | 変更 | 停止理由の文を差し替える | `redmine` | モジュール | 停止の文を作る所（変更） |
| `plugins/ndf/src/ndf/domains/release/acceptance_record.py` | 変更 | 停止理由の文を差し替える | `redmine` | モジュール | 停止の文を作る所（変更） |
| `plugins/ndf/src/ndf/domains/relay/hub.py` | 変更 | 新しい種別の要求を照合して起動し、起動の値のファイルを片付ける | `redmine_key`・`registry` | モジュール | `handle`（変更）・`spawn`（変更）・`restart`（変更）・`spawn_env`（変更）・`_launch`（変更）・`_launch_matches`（新設）・`launch_base_kind`（新設）・`_carries_cap`（変更）・`submit`（変更）・`drain`（変更） |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | 変更 | 要求元で接続先を決め、`ndf relay run` で取り出す | `redmine_key`・`tracker`・`progress.plan` | モジュール | `_hub`（変更）・`_launch_endpoint`（新設）・`_run`（変更）・`_adopt_launch_values`（新設）・`_parser`（変更）・`OWN_OPTIONS`（変更） |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | 変更 | 計画の接続先を決め、耐久ワークフローの入口で読み直し、計画の終わりで消す | `redmine_key`・`tracker`・`places` | モジュール | `_fix_plan_endpoint`（新設）・`_plan_endpoint`（新設）・`_drop_finished_endpoint`（新設）・`_dispatch`（変更）・`_cmd_run`（変更）・`_ensure_keeper`（変更） |
| `plugins/ndf/src/ndf/progress/plan/keep.py` | 変更 | 接続先の記録が無くて止まった耐久ワークフローを起動し直さない | — | モジュール | `run` の結果の分類（変更）・`ensure`（変更） |
| `plugins/ndf/src/ndf/progress/plan/endpoint.py` | 新設 | 計画の接続先の記録と計画の状態を同じロックの下で読み、記録が有効かを決める | `redmine_key` | モジュール | `plan_endpoint`（新設） |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | 計画の状態に `endpoint_token` を書く | — | モジュール | `set_endpoint_token`（新設） |
| `plugins/ndf/src/ndf/progress/plan/run.py` | 変更 | `Where` に主 worktree のルートとチェックアウトの識別を持たせる | — | `Where` | 項目 `main_dir`・`checkout`（新設） |
| `plugins/ndf/src/ndf/progress/command.py` | 変更 | 状態の保存先を求める途中で得たメインディレクトリを返す | — | モジュール | `prepare_checkout_store`（変更） |
| `plugins/ndf/src/ndf/progress/lane/launch.py` | 変更 | 計画のレーンを起動する引数に計画 ID（`--plan-id`）を足す | — | モジュール | `ndf relay spawn --plan` の引数を組む所（変更） |
| `plugins/ndf/src/ndf/domains/relay/account_choice.py` | 変更 | 従量の設定を重ねるときに、元の JSON の `env` を残してマーカーを書く | — | モジュール | `--settings` の JSON に従量の設定を重ねる所（変更） |
| `plugins/ndf/src/ndf/domains/settings/delegate_run_cli.py` | 変更 | 委譲で Codex を起動する引数にマーカーの届け方を足す | `agents` | モジュール | Codex を起動する所（変更） |
| `plugins/ndf/contracts/limits/redmine.plan-record-retention.json`・`redmine.plan-record-sweep.json`・`relay.launch-result-retention.json` | 新設 | 記録の保持期間と片付けの間隔の上限の設定 | — | 上限の設定 | `seconds` |
| `plugins/ndf/contracts/domains/env.json` | 変更 | `REDMINE_URL` を tmux の引数に載せない | — | 表 `env` | `REDMINE_URL` の行の `tmux_arg: false` と説明 |
| 表 `runtimes`（`plugins/ndf/contracts/domains/runtimes.json`） | 変更 | ランタイムごとのマーカーの届け方 | — | 表 `runtimes` | 列 `child_marker_args` |
| `plugins/ndf/docs/contracts/env.md` | 変更 | 環境変数の表の文書を作り直す | — | — | — |
| `plugins/ndf/skills/development-workflow/references/issue-trackers.md` | 変更 | キーの置き方と Factory との取り決め | — | — | — |

型の関係は設計書に「構造」のセクションが無いため、関数の仕様の表と「内部のデータと定数」で示す。

## 接続先をそろえる処理

満たす決定: 決定 8、受け入れ条件 7・8

分け方の理由: 決定 8 のとおり、形の確かめ・そろえる処理・表示用の形を 1 か所に置く。3 つを別の関数にするのは、呼ぶ所ごとに要るものが違うためである（`ndf tickets key status` は表示用の形だけ、`client_of` はそろえた形の比較だけを使う）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `endpoint_problem` | `plugins/ndf/src/ndf/values.py` | 新設 | `(url: str) -> Optional[str]` | 受け入れる形でなければ、満たさない条件の名前を返す。形に合えば `None` |
| `endpoint_key` | `plugins/ndf/src/ndf/values.py` | 変更（`core/tracker.py` から移す） | `(url: str) -> str` | スキームとホストを小文字にし、既定のポートと末尾の `/` を除き、IPv6 のホストの角括弧を残した形を返す |
| `endpoint_shown` | `plugins/ndf/src/ndf/values.py` | 新設 | `(url: str) -> str` | スキーム・ホスト・ポートと、ベースパスがあれば「ベースパスあり（識別子 <8 文字>）」を返す |
| `_https` | `plugins/ndf/src/ndf/core/tracker.py` | 変更 | `(value: Any, field: str) -> str`（変えない） | `endpoint_problem` で確かめ、外れれば値を含めずに入力元と条件の名前を `ConfigError` に入れる |

- `endpoint_key`
  - 事前条件: `endpoint_problem(url)` が `None` である。呼ぶ所（`_https`・`set_key` など）が先に確かめる
  - 事後条件: `endpoint_key(endpoint_key(u)) == endpoint_key(u)` が成り立ち、結果が `urlsplit` で読み直せる `https` の URL である
- `endpoint_shown`
  - 事前条件: `endpoint_problem(url)` が `None` である
  - 事後条件: 結果にベースパスの文字列が含まれない。識別子は `values.text_digest(endpoint_key(url))[:8]`

これまで `endpoint_key` は URL として読めない値を元のまま返していた。この設計では、呼ぶ前に必ず `endpoint_problem` を通すため、読めない値を受け取る経路が無くなる。移した後の `endpoint_key` は、読めない値を受け取ったら `ValueError` を出す（呼ぶ側の確かめ漏れを隠さないため）。`core/tracker.py` の `endpoint_key` と `_url_origin` は消し、呼ぶ所（`domains/tickets/context.py`・`domains/tickets/read.py`・`parse_ref`）を `values.endpoint_key` へ向ける。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `endpoint_problem` | 条件に外れる | 利用者名・パスワード・クエリ・フラグメントがある、`https` でない、ホストが無い、ポートが範囲外か数でない、解析できない | `urlsplit` と `.port` の `ValueError` を含む | 条件の名前を返す | 無し（呼ぶ側が出す） | 再実行できる |
| `_https` | `ConfigError` | `endpoint_problem` が条件の名前を返した | 関数の中 | 止める | 「`REDMINE_URL` が受け入れる形でない（利用者名・パスワードがある）」のように入力元と条件の名前。値は出さない。`stopped` | 値を直して打ち直す |
| `endpoint_key` | `ValueError` | 確かめを通していない値を渡した | 関数の中 | 呼び出し元へ返す | 実装の誤りとして例外のまま | 呼ぶ側を直す |

### 分岐の条件と結果

`endpoint_problem` は次の順に確かめ、最初に外れた条件の名前を返す。順序は、利用者が直す順（まず読めるか、次にスキーム、次に秘密）に合わせた。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `endpoint_problem` | `urlsplit` が `ValueError` | 「URL として読めない」 |
| `endpoint_problem` | スキームが `https` でない | 「`https` でない」 |
| `endpoint_problem` | `hostname` が無い | 「ホストが無い」 |
| `endpoint_problem` | `.port` が `ValueError` か 1〜65535 の外 | 「ポートが正しくない」 |
| `endpoint_problem` | `username` か `password` がある | 「利用者名・パスワードがある」 |
| `endpoint_problem` | `query` がある | 「クエリがある」 |
| `endpoint_problem` | `fragment` がある | 「フラグメントがある」 |
| `endpoint_problem` | どれにも当たらない | `None` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `endpoint_problem` | `values.URL_USERINFO`、`core/tracker.py` の `_https` | `grep -rn "URL_USERINFO\|def _https" plugins/ndf/src/ndf` | 使えない。`URL_USERINFO` は文中の userinfo を伏せる正規表現で、クエリ・ポートを確かめない。`_https` は `https://` とホストしか見ない。`_https` は `endpoint_problem` を呼ぶ側に変える |
| `endpoint_shown` | `tracker.endpoint_of`（SHA-256 の先頭 16 文字） | `grep -rn "def endpoint_of" plugins/ndf/src/ndf` | 使わない。`endpoint_of` は `core/` にあり、下の層の `values.py` から読めない。同じ計算を `values.text_digest` で行い、先頭 8 文字を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `endpoint_problem` | `https://redmine.example.test/redmine` で `None` | ポート 1 と 65535 は通り、0 と 65536 は「ポートが正しくない」 | 表の 7 つの条件ごとに 1 件。`https://u:p@h`・`https://h/?token=x`・`https://h/#x`・`http://h`・`https://h:abc` |
| `endpoint_key` | 大文字のホスト・`:443`・末尾の `/` がそろう | `https://[2001:db8::1]:8443/redmine` が角括弧を保ち、2 回通しても同じ | 確かめていない値で `ValueError` |
| `endpoint_shown` | ベースパスの無い接続先はスキーム・ホスト・ポートだけ | ベースパスに架空のトークンを入れた接続先で、出力にトークンが無い | — |
| `_https` | 形に合う値を返す | — | 各条件で、理由に入力元の名前と条件の名前があり、入力値が無い |

## キーのファイルの部品

満たす決定: 決定 1・2・6、受け入れ条件 5・7・9・10

分け方の理由: 読み取り（`read_key`）と書き換え（`set_key`・`remove_key`）と一覧（`key_status`）を分ける。決定 6 のとおり、書き換えだけがロックを取り、読み取りはロックを取らないためである。ファイルの中身の確かめ（`_parse_entries`）は 3 つが共有する。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `home_dir` | `plugins/ndf/src/ndf/adapters/redmine_key.py` | 新設 | `() -> Path` | `pwd.getpwuid(os.getuid()).pw_dir` を返す。テストはこの関数を差し替える |
| `read_key` | 同上 | 新設 | `(endpoint: str) -> str` | 開いた実体を確かめてキーのファイルを読み、そろえた接続先のキーを返す |
| `set_key` | 同上 | 新設 | `(endpoint: str, key: str, replace: bool, actor: KeyActor) -> KeyOp` | ロックの下で、接続先のキーを置くか置き換え、ファイル全体を入れ替える。既存のキーの置き換えは戻せない操作で、設計書の「人へ残す判断」に載せる |
| `remove_key` | 同上 | 新設 | `(endpoint: str, actor: KeyActor) -> bool` | ロックの下で、接続先の項目だけを消す。項目が無ければファイルを変えずに偽を返す。削除は戻せない操作で、設計書の「人へ残す判断」に載せる |
| `key_status` | 同上 | 新設 | `() -> KeyStatus` | 接続先ごとの状態と、形の違う項目名の件数を返す。キーの値を返さない。項目の状態は `_parse_entries` の結果をそのまま使う |
| `append_key_log` | 同上 | 新設 | `(row: KeyLogRow) -> None` | 事前条件は、呼び出し元が `redmine.lock` を持っていること。記録の末尾が途切れていれば改行で閉じてから、1 行を足して `fsync` する。行の項目と、予告と確定の順序は「キーの登録のコマンド」の「操作の記録」のとおり。キーの値とベースパスを書かない |
| `_parse_entries` | 同上 | 新設 | `(raw: bytes) -> Entries` | UTF-8 の JSON を、重複した項目名を検出しながら読み、項目を「使える」「値が使えない（原因つき）」「項目名が違う」に分ける |
| `_rewrite_keys` | 同上 | 新設 | `(change: Callable[[dict[str, str]], Optional[dict[str, str]]]) -> bool` | ロックを取ってから読み、`change` の結果を一時ファイル経由で入れ替える。`change` が `None` を返せば書かない |

- `read_key`
  - 事前条件: 呼ぶ側（`held_key`）が `issues.primary` が `redmine` だと確かめ済みで、`endpoint` は `endpoint_problem` を通っている
  - 事後条件: 返した値は空でなく、空白と制御文字を含まない
  - 副作用: ファイルを読む。書かない
- `set_key`・`remove_key`
  - 事前条件: `NDF_AI_CHILD` が無い（`key_main` が確かめる）。`endpoint` は確かめ済み
  - 事後条件: `redmine.json` は `0600` の通常のファイルで、ほかの接続先の項目は前と同じ値を持つ
  - 副作用: `.config`・`.config/ndf` を `0700` で作りうる。`redmine.lock`・一時ファイル・`redmine.json` を書く

### 異常系の処理

失敗はすべて `KeyFileError`（中身は「内部のデータと定数」の `Refusal`）で呼び出し元へ返す。`held_key` はこれを覚えて「持たない」と答え、`key_main` は `stopped` で出す。

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_key` | 原因「無い」 | `.config`・`.config/ndf`・`redmine.json` が無いか、接続先の項目が無い | `open_private` の `FileNotFoundError`、項目の検索 | 呼び出し元へ返す | 「Redmine の API キーが無い。接続先を `REDMINE_URL` に設定する（`read -rs REDMINE_URL && export REDMINE_URL` を打ち、URL を貼り付けて Enter を押す）。その後 `ndf tickets key set` を打つ」。`stopped` | `set` の後に打ち直せる |
| `read_key` | 原因「権限が広い」 | 階層・ファイルの持ち主か権限か ACL が表に外れる | `open_private` | 呼び出し元へ返す | 外れたパス・条件・直すコマンド（ACL のときは外すコマンドを出さず、ACL の用途を確かめてから外すよう案内する）。`stopped` | 直して打ち直せる |
| `read_key` | 原因「読めない」（ファイル全体） | JSON でない、トップレベルがオブジェクトでない、項目名の重複 | `_parse_entries` | 呼び出し元へ返す | 「キーのファイルを読めない（項目名の重複）」など。キーの値は出さない。下の「壊れたファイルの直し方」の手順を案内し、`set` での置き直しは案内しない。`stopped` | 利用者がファイルを直してから打ち直せる |
| `read_key` | 原因「読めない」（今の接続先の値） | 今の接続先の値が文字列でない、空白か制御文字を含む | `_parse_entries` の `Entries.bad_values` | 呼び出し元へ返す | 「この接続先のキーの形が違う」と `set` の案内。`stopped` | `set` で置き直せる（ほかの項目はそのまま残る） |
| `read_key` | 原因「読めない」（ACL） | ACL を確かめられない | `has_acl` | 呼び出し元へ返す | 「ACL を確かめられない（<パス>）」。`stopped` | 下の「ACL の確かめ」の案内に従う |
| `read_key` | 原因「空」 | 今の接続先の値が空文字 | `_parse_entries` の `Entries.bad_values` | 呼び出し元へ返す | 「キーが空」と `set` の案内。`stopped` | `set` で置き直せる |
| `set_key`・`remove_key` | 書かずに止まる | 階層の確かめに外れる、ファイル全体が読めない、項目名の重複、指定した接続先以外の項目の値か項目名の形が違う、一時ファイルが ACL を受け継いだ | `open_private`・`_parse_entries`・`has_acl` | 止める | 原因と直し方。ファイルの形が原因なら「壊れたファイルの直し方」を案内する。`stopped` | 一時ファイルは消してから止まる。直して打ち直せる |
| `set_key`・`remove_key` | 入れ替えの失敗 | `os.replace` の `OSError` | `_rewrite_keys` | 止める | 「キーのファイルを入れ替えられない」と `OSError` の種類。`stopped` | 一時ファイルを消す。`redmine.json` は前の中身のまま。打ち直せる |
| `key_status` | 階層の確かめに外れる | 読み取りと同じ | `open_private` | 状態として返す | 外れたパスと条件を一覧に出す。`ok` | — |

原因「無い」の文が設定の手順まで示すのは、URL をコマンドの行に書かせないためである（「計画の開始と再開と耐久ワークフローの起動」の「接続先の渡し方」）。`REDMINE_URL=<URL> ndf …` や `export REDMINE_URL=<URL>` の形で打つと、トークンを含みうる URL がシェルの履歴に残る。

「ACL を確かめられない」を原因「読めない」に含めるのは、詳細設計で決めた。設計書は原因を 4 つ（無い・権限が広い・読めない・空）に限っており、確かめられないことは「権限が広い」と断定できないためである。理由の文には「ACL を確かめられない」と書き、原因を取り違えないようにする。

### 分岐の条件と結果

キーのファイルの形と、読み取り・書き換え・一覧の扱いは、設計書の「キーのファイルの形」の表が持つ。`_parse_entries` はその表の 5 行を次の値に分ける。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_parse_entries` | UTF-8 でない・JSON でない・トップレベルがオブジェクトでない | `KeyFileError(unreadable)` |
| `_parse_entries` | `object_pairs_hook` が同じ項目名を 2 回受けた | `KeyFileError(unreadable, "項目名の重複")` |
| `_parse_entries` | 項目名が `endpoint_problem` を通らないか、`endpoint_key(項目名) != 項目名` | `Entries.bad_names` の件数に数える |
| `_parse_entries` | 項目名は正しく、値が空文字 | `Entries.bad_values` に、項目名と原因 `Cause.empty` の組を入れる |
| `_parse_entries` | 項目名は正しく、値が文字列でない・空白か制御文字を含む | `Entries.bad_values` に、項目名と原因 `Cause.unreadable` の組を入れる |
| `_parse_entries` | どれにも当たらない | `Entries.keys` に入れる |

`_parse_entries` が値の原因まで決めるので、`read_key` と `key_status` は同じ判定結果を使い、JSON を別に検査しない。`read_key` は、`Entries.keys` に今の接続先があればそれを使い、`bad_values` にあれば、そこに入っている原因（「空」か「読めない」）で止まる。`key_status` は、`bad_values` の項目を表示用の接続先と原因（「空」か「形が違う」）で出す。`key_status` に渡すのは `Entries` の項目名と原因だけで、キーの値と元の不正な値は渡さない。

`set_key`・`remove_key` が書くかどうかは、次の表で決める。指定した接続先の値だけが使えない場合は、その値を置き換えるか消しても、ほかの接続先のキーは失われない。そのため、この場合だけは書く。

| ファイルの状態 | `set_key` | `remove_key` |
| --- | --- | --- |
| ファイル全体が読めない・項目名の重複がある | 書かずに止まる | 書かずに止まる |
| 指定した接続先以外に、`bad_values` か `bad_names` の項目がある | 書かずに止まる | 書かずに止まる |
| 指定した接続先の値だけが `bad_values` にある | その項目を新しいキーで置き換える。ほかの項目はそのまま残す | その項目を消す。ほかの項目はそのまま残す |
| どれにも当たらない | 置くか置き換える | 消すか、項目が無ければ偽 |

壊れたファイルの直し方: ファイル全体が読めないときと、ほかの接続先の項目の形が違うときは、NDF は書き換えない。直さずに書けば、ほかの接続先のキーを黙って消すためである。停止理由では、次の手順を案内する。キーの値は出さない。

1. `ndf tickets key status` で、外れている項目（表示用の接続先と原因）と形の違う項目名の件数を確かめる
2. エディタで `~/.config/ndf/redmine.json` を開き、重複した項目名や形の違う項目を直す。直し方が分からなければ、ファイルを本人だけが読める別の名前（例: `redmine.json.broken`）へ移す
3. ファイルを移したときは、接続先ごとに、その接続先を「接続先の渡し方」のとおり `REDMINE_URL` に設定してから `ndf tickets key set` を打ち、キーを置き直す。移したファイルから、ほかの接続先のキーを取り出して置き直せる

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `KEY_DIR` | 定数 | `plugins/ndf/src/ndf/adapters/redmine_key.py` | `(".config", "ndf")` |
| `KEY_FILE`・`KEY_LOCK` | 定数 | 同上 | `"redmine.json"`・`"redmine.lock"` |
| `Cause` | 型（`StrEnum`） | 同上 | `missing`・`too_open`・`unreadable`・`empty` |
| `Refusal` | 型（`NamedTuple`） | 同上 | `cause: Cause`、`path: Optional[Path]`、`condition: str`、`fix: Optional[str]`（直すコマンド） |
| `KeyFileError` | 型（例外） | 同上 | `refusal: Refusal` を持つ |
| `Entries` | 型（`NamedTuple`） | 同上 | `keys: dict[str, str]`、`bad_values: dict[str, Cause]`（項目名から原因 `empty` か `unreadable`）、`bad_names: int` |
| `KeyActor` | 型（`NamedTuple`） | 同上 | `actor: str`（`user`・`factory`）、`route: str`（`terminal`・`stdin`・`factory_job`） |
| `KeyOp` | 型（`StrEnum`） | 同上 | `placed`・`unchanged`・`replaced` |
| `KeyLogRow` | 型（`NamedTuple`） | 同上 | 「キーの登録のコマンド」の「操作の記録」の表の項目。`before`・`after` は予告の行だけが持ち、ほかの行では `None` |
| `KeyStatus` | 型（`NamedTuple`） | 同上 | `rows: tuple[StatusRow, ...]`、`bad_names: int`、`refusal: Optional[Refusal]` |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 別々の接続先への `set`・`remove` | `redmine.json` | `redmine.lock` に `fcntl.flock(LOCK_EX)`。ロックを取った後に読み、`os.replace` の後に放す | `set` は同じ値で何度打っても同じ結果。中断しても `os.replace` の前なら前の中身が残る。一時ファイルは `try/finally` で消す |
| `set` と読み取り（`read_key`） | `redmine.json` | 読み取りはロックを取らない。`os.replace` は 1 回の操作なので、読み手は前か後の片方を読む | 読み取りは書かないので再実行できる |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `key_main`（`set`・`remove`・`status`） | 接続先の表示用の形、原因、外れたパス | 結果 JSON | キーの値、ベースパス、形の違う項目名 |
| `read_key` | 無し（`Refusal` を返すだけ） | — | キーの値 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `home_dir` | `pathlib.Path.home`、`domains/tickets/context.py` の `user_config_dirs` | `grep -rn "Path.home\|getpwuid" plugins/ndf/src/ndf` | 使えない。どちらも `HOME` を読む（決定 2） |
| `read_key`・`set_key`・`remove_key` | `domains/tickets/read.py` の `owner_only_dir`・`write_owner_only` | `grep -rn "def owner_only_dir\|def write_owner_only" plugins/ndf/src/ndf` | 使えない。パスで開き、`O_NOFOLLOW` と階層の確かめと ACL の確かめを持たない。下の層から `domains/` は読めない |
| `_rewrite_keys` | `domains/relay/signals.py` の `replace_json` | `grep -rn "def replace_json" plugins/ndf/src/ndf` | 使えない。一時ファイルの ACL を確かめず、`dir_fd` で開かない |
| `key_status` | 無し | `grep -rn "def .*status" plugins/ndf/src/ndf/adapters` | 該当なし |
| `_parse_entries` | `json.loads` の `object_pairs_hook` | Python の標準ライブラリの資料 | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_key` | 2 つの接続先を持つファイルから今の接続先のキーを返す | 末尾の `/` や大文字のホストの違う `REDMINE_URL` でも同じ項目を読む | 無い・権限が広い（`.config` が `0775`）・リンク・ACL・壊れた JSON・オブジェクトでない・重複・空・型違いの各場合に `Cause` と理由が合い、理由にキーの値が無い。空文字は「空」、数の値は「読めない」になる。壊れた JSON と重複の理由に `set` の案内が無く、直し方の手順がある |
| `set_key` | 新しい接続先を足し、ほかの項目を残す。作ったディレクトリが `0700`、ファイルが `0600`。操作の記録に `placed` の予告と確定の 2 行が足され、キーとベースパスが無い | 同じ接続先へ同じ値を打つと書かずに成功する（`unchanged`）。違う値は `replace` が偽なら止まり、真なら置き換わる。指定した接続先の値だけが空か型違いのファイルで、その項目が置き換わり、ほかの項目が前と同じ値で残る | ほかの項目の形が違う・重複・壊れた JSON・一時ファイルの ACL で書かずに止まり、ファイルが前と同じ中身で、一時ファイルが残らない |
| `remove_key` | 指定の項目だけが消える | 項目が無ければファイルを変えずに偽。指定した接続先の値だけが型違いなら、その項目だけが消える | 書かずに止まる場合は `set_key` と同じ |
| `key_status` | 接続先ごとに表示用の形で並ぶ | 形の違う項目名は件数だけ。空文字の項目は「空」、型違いの項目は「形が違う」で出る | 権限の外れを一覧に出す。出力に元の不正な値が無い |
| `_rewrite_keys` | ロックを取った後に読む | A がロックを持つ間に始めた B は、A の入れ替えの後の中身を読む | `os.replace` の失敗で一時ファイルが消える |

## ACL の確かめ

満たす決定: 決定 1・2・5、受け入れ条件 5・7

分け方の理由: 設計書の「キーのファイルを開くときの確かめ」と「接続先を残すファイルの確かめ」は、確かめる階層と許すビットが違うだけで、開き方は同じである。そのため、階層ごとの規則をデータ（`DirRule`）にし、開く処理（`open_private`）を 1 つにした。ACL の確かめ（`has_acl`）は OS ごとの分岐を持つので、開く処理から分けた。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `open_private` | `plugins/ndf/src/ndf/adapters/redmine_key.py` | 新設 | `(rules: Sequence[DirRule], create: bool) -> int` | `_open_home` が返したホームの記述子を基準に、`rules` の順に `O_NOFOLLOW \| O_DIRECTORY` と `dir_fd` で 1 階層ずつ開いて確かめ、最後のディレクトリの記述子を返す |
| `has_acl` | 同上 | 新設 | `(fd: int, default: bool) -> bool` | 開いた記述子に、本人以外へ権限を足しうる ACL（`default` なら継承の指定の ACL も）があるかを返す。確かめられなければ `KeyFileError(unreadable)` |
| `_check_file` | 同上 | 新設 | `(fd: int, shown: Path) -> None` | 開いたファイルが通常のファイルで、持ち主が自分で、`0o077` のビットが無く、ACL が無いことを確かめる |
| `_open_home` | 同上 | 新設 | `() -> int` | `/` を `O_DIRECTORY` で開き、そこから `os.path.realpath(home_dir())` の各階層を `O_NOFOLLOW \| O_DIRECTORY` と `dir_fd` で 1 階層ずつ開く。開いた各階層を `os.fstat` で確かめ、ホームの記述子を返す |

- `open_private`
  - 事前条件: `rules` は設計書の表の並び（キーのファイルなら `.config`・`.config/ndf`、記録なら `.local`・`.local/state`・`.local/state/ndf`・`redmine`・`plans` か `launch`）
  - 事後条件: 返した記述子のディレクトリと、そこまでの各階層が表の条件を満たす。呼び出し元が記述子を閉じる
  - 副作用: `create` が真なら、無い階層を `os.mkdir(名前, 0o700, dir_fd=親)` で作り、作った後に開いて確かめる
- `_open_home`
  - 事後条件: `/` からホームまでの各階層は、確かめたその記述子を基準に次の階層を開いたものである。パスから開き直す処理は無い。ホームの親までの各階層は、持ち主が自分か root で、グループかほかの利用者が書き込めるなら sticky ビットを持つ。ホームは「ホームディレクトリ」の規則を満たす
  - 副作用: 途中の記述子は、次の階層を開いた後に閉じる
- `has_acl`
  - 副作用: macOS では `ctypes` で libc を読み込む。外部のコマンドを起動しない

確かめた階層とキーを読み書きする階層を一致させるため、`/` からホームまでも、ホームから下と同じく記述子を基準に開く。設計のレビューの前の版で考えていた `_check_ancestors(home) -> None`（今のコードには無い）は、`os.stat` でパスを調べるだけで、開いた記述子を返さなかった。この設計では `_open_home` に置き換え、`open_private` はその記述子だけを使う。ホームのパスに `/home` → `/usr/home` のようなリンクが含まれうるので、`realpath` で解決したパスを 1 階層ずつ開く。解決の後にリンクへ差し替えられた階層は `O_NOFOLLOW` の `ELOOP` で止まる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `open_private` | 原因「無い」 | 階層が無く `create` が偽 | `os.open` の `FileNotFoundError` | 呼び出し元へ返す | 呼び出し元の文 | 開いた記述子を閉じる。再実行できる |
| `open_private` | 原因「権限が広い」 | シンボリックリンク（`ELOOP`）、持ち主が違う、ビットが広い、ACL がある | `os.open` の `OSError(ELOOP)`、`os.fstat`、`has_acl` | 呼び出し元へ返す | パス・条件・直すコマンド（例: `chmod g-w /home/<利用者>/.config`） | 開いた記述子を閉じる。直して打ち直せる |
| `_open_home` | 原因「権限が広い」 | 上の階層の持ち主が他人か、sticky ビット無しで書き込める。解決した後の階層がリンクに差し替えられた | `os.open` の `OSError(ELOOP)`、`os.fstat` | 呼び出し元へ返す | パスと条件。直すコマンドは出さない（root の管理する階層のため） | 開いた記述子を閉じる。再実行できる |
| `has_acl` | 確かめられない | macOS で関数を読み込めない、`errno` が `ENOENT` 以外。Linux で NFSv4 などの別の形式の ACL の属性がある | `ctypes` の呼び出し、`os.listxattr` | 呼び出し元へ返す（原因「読めない」） | 「ACL を確かめられない（<パス>）」と、ACL を確かめられるファイルシステムのホームで使うか、環境変数 `REDMINE_API_KEY` で渡すよう案内する | 再実行できる |
| `has_acl` | Linux で拡張属性を読めない | `os.listxattr` の `ENOTSUP` | `os.listxattr` | ACL 無しとして続ける | 無し | — |

Linux で `ENOTSUP` を「ACL 無し」と扱うのは、詳細設計で決めた。拡張属性を持たないファイルシステム（一部の tmpfs・overlay）は POSIX ACL も持てないため、ACL が付いていることは無い。`ENOTSUP` 以外の `OSError` は「確かめられない」とする。

NFSv4 では、ACL は POSIX ACL の属性ではなく `system.nfs4_acl` の属性で見える（[Linux の NFS クライアント実装](https://github.com/torvalds/linux/blob/master/fs/nfs/nfs4proc.c)）。NFSv4 の ACL はモードのビットと別に読み取りを許せるので、POSIX ACL の属性だけを見ると、ほかの利用者が読めるファイルを見逃す。そこで、Linux では POSIX ACL 以外の ACL の属性（下の `FOREIGN_ACL_XATTRS`）があれば、中身を解釈せずに「確かめられない」とし、キーも接続先の値も使わない。NFSv4 の ACL はモードのビットだけのファイルにも付くので、NFSv4 のホームの利用者は、この変更ではキーのファイルを使えない。代わりに、今までと同じく、キーを環境変数に入れたシェルから `command claude` で始めた会話で工程を進められる。環境変数のキーは、起動の直後の `REDMINE_URL` と同じ接続先へだけ送り、子のプロセスへ渡さない（「キーを持つかを答える処理」）。そのため、NFSv4 のホームの利用者では、ラッパーの会話・レーン・耐久ワークフローは、この変更の後も工程を進められない（設計書の「未確認のまま残ること」）。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `has_acl` | `sys.platform` が `linux`・`FOREIGN_ACL_XATTRS` のどれかがある | 確かめられない |
| `has_acl` | `sys.platform` が `linux`・上に当たらない | `os.listxattr(fd)` に `system.posix_acl_access`（`default` なら `system.posix_acl_default` も）があれば真 |
| `has_acl` | `sys.platform` が `darwin`・`acl_get_fd_np(fd, ACL_TYPE_EXTENDED)` が `NULL` で `errno == ENOENT` | 偽 |
| `has_acl` | `sys.platform` が `darwin`・ACL を得た | `acl_get_entry` で項目を順に読み、`acl_get_tag_type` が `ACL_EXTENDED_ALLOW` の項目が 1 つでもあれば真、拒否（`ACL_EXTENDED_DENY`）の項目だけなら偽。最後に `acl_free` する。列挙の終わりと失敗は下の表で分ける |
| `has_acl` | `sys.platform` が `darwin`・ほかの失敗 | 確かめられない |
| `has_acl` | ほかの OS | 確かめられない |

macOS の `acl_get_entry` は、最後の項目を返した次の `ACL_NEXT_ENTRY` の呼び出しで `-1` を返し、`errno` を `EINVAL` にする（[Apple の acl_get_entry(3)](https://raw.githubusercontent.com/apple-oss-distributions/Libc/main/posix1e/acl_get_entry.3)）。これは列挙の正常な終わりなので、失敗と区別する。

| 呼び出し | 戻り値と `errno` | 扱い |
| --- | --- | --- |
| `ACL_FIRST_ENTRY` | `0` | 1 つ目の項目を調べる |
| `ACL_FIRST_ENTRY` | `-1`・`EINVAL` | 項目が 1 つも無い。許可の項目が無いので偽 |
| `ACL_NEXT_ENTRY`（1 つ以上の項目を読んだ後） | `0` | 次の項目を調べる |
| `ACL_NEXT_ENTRY`（1 つ以上の項目を読んだ後） | `-1`・`EINVAL` | 列挙の正常な終わり。それまでに許可の項目が無ければ偽 |
| どちらでも | `-1`・`EINVAL` 以外の `errno` | 確かめられない |
| `acl_get_tag_type` | `-1` | 確かめられない |
| `acl_get_tag_type` | 許可でも拒否でもないタグ | 確かめられない |

macOS で拒否の項目だけの ACL を許すのは、詳細設計で決めた。macOS の標準のホームディレクトリは、最初から `group:everyone deny delete` という拒否だけの ACL を持つ。ACL の有無だけで判定すると、macOS の利用者は標準の状態で必ず「権限が広い」で止まる。拒否の項目は、モードのビットが許す権限を狭めるだけで、本人以外に権限を足さない。そのため、許可の項目（`ACL_EXTENDED_ALLOW`）だけを外れとして扱う。ホームに限らず、すべての階層とファイルに同じ判定を使う。Linux では、上の表のとおり、POSIX ACL の属性があれば外れとする。POSIX ACL は許可の項目しか持たないので、拒否の項目を見分ける必要は無い。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `DirRule` | 型（`NamedTuple`） | `plugins/ndf/src/ndf/adapters/redmine_key.py` | `name: str`、`forbid: int`（`0o022` か `0o077`）、`root_ok: bool`、`default_acl: bool` |
| `KEY_RULES` | 定数 | 同上 | `.config`（`0o022`）・`ndf`（`0o077`、継承の ACL も見る） |
| `STATE_RULES` | 定数 | 同上 | `.local`・`state`・`ndf`（`0o022`）・`redmine`（`0o077`、継承の ACL も見る） |
| `ACL_TYPE_EXTENDED` | 定数 | 同上 | `0x00000100`（macOS の `sys/acl.h`） |
| `ACL_EXTENDED_ALLOW`・`ACL_EXTENDED_DENY` | 定数 | 同上 | `1`・`2`（macOS の `sys/acl.h` の `acl_tag_t`） |
| `ACL_FIRST_ENTRY`・`ACL_NEXT_ENTRY` | 定数 | 同上 | `0`・`-1`（macOS の `sys/acl.h`。`acl_get_entry` の項目の指定） |
| `FOREIGN_ACL_XATTRS` | 定数 | 同上 | `system.nfs4_acl`・`system.nfs4_dacl`・`system.nfs4_sacl`・`system.richacl`・`system.cifs_acl`・`system.cifs_ntsd`（中身を解釈しない ACL の属性） |

ホームディレクトリの規則（持ち主が自分か root、`0o022`）は、`open_private` が `rules` の前に必ず当てる。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `has_acl` | `domains/entry/place.py` の `/bin/ls -lde` | `grep -rn "ls\", \"-lde\|-lde" plugins/ndf/src/ndf` | 使わない（設計書の方式の比較の表） |
| `open_private`・`_check_file` | `core/places.py` の `read_checkout_id`（`O_NOFOLLOW` で開く） | `grep -rn "O_NOFOLLOW" plugins/ndf/src/ndf` | 使えない。最後のファイルだけを `O_NOFOLLOW` で開き、途中の階層を確かめない |
| `_open_home` | 無し | `grep -rn "S_ISVTX" plugins/ndf/src/ndf` | 該当なし |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `open_private` | 一時ディレクトリのホームで、作って開いた記述子を返す | `umask 002` で作っても `0700` になる。共用の `.local/state/ndf` が `0755` でも通る | 途中がリンク・持ち主が違う・グループから書ける各場合に、パスと直すコマンドが理由にある |
| `has_acl` | 差し替えた `os.listxattr` が ACL の名前を返せば真 | `ENOTSUP` で偽。差し替えた libc が拒否の項目（`group:everyone deny delete` に当たる）だけを返せば偽 | 差し替えた `os.listxattr` が `system.nfs4_acl` を返すと確かめられない。差し替えた libc が許可の項目を 1 つ含めば真。差し替えた libc が拒否の項目を 1 つ返し、次の `ACL_NEXT_ENTRY` で `-1` と `EINVAL` を返すと偽（列挙の正常な終わり）。項目を返さずに最初の `ACL_FIRST_ENTRY` が `-1` と `EINVAL` を返しても偽。libc の読み込みの失敗、`acl_get_fd_np` の `EINVAL`、`acl_get_entry` の `EINVAL` 以外の `errno`、`acl_get_tag_type` の失敗で確かめられない。外部のコマンドを起動しない |
| `_open_home` | `/tmp` の sticky ビットを許す。差し替えた `os.open` の呼び出しが、どれも前の階層の記述子を `dir_fd` に持つ | ホームのパスにリンクを含む場合は、解決した後のパスを開く | sticky の無いグループ書き込みの階層で止まる。解決した後の階層がリンクなら `ELOOP` で止まる |

## キーを持つかを答える処理

満たす決定: 決定 3・4、受け入れ条件 1・9・10・11・12

分け方の理由: 判定（`held_key`）と、持たない理由の文（`no_key_reason`・`key_refusal`）を分ける。判定の結果を覚えるのは決定 3（1 プロセスで 1 度だけ）のとおりで、理由は停止を出す 4 か所（`tickets/read.py` の `ticket` と、`close_release.py`・`issues_entry.py`・`acceptance_record.py` の停止の文）が同じ文を使うためにここに置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `held_key` | `plugins/ndf/src/ndf/adapters/redmine.py` | 変更 | `() -> Optional[str]`（変えない） | `NDF_AI_CHILD` があれば `None`。無ければ、今の `REDMINE_URL` の接続先が環境変数のキーの接続先と同じなら環境変数のキー、そうでなければ `REDMINE_URL` の接続先でキーのファイルを 1 度だけ読み、得た値を、記録に出すときに伏せる値の一覧（`run_log.add_secret`）に加えて返す |
| `key_refusal` | 同上 | 新設 | `() -> Optional[Refusal]` | 直前の `held_key` で得られなかった原因を返す |
| `key_endpoint` | 同上 | 新設 | `() -> Optional[str]` | `held_key` が返したキーの接続先（そろえた形）を返す。環境変数のキーなら起動の直後に組にした接続先、キーのファイルのキーなら選ぶときに使った接続先。キーを持たないときは `None` |
| `no_key_reason` | 同上 | 変更 | `() -> str`（変えない） | 原因ごとの文と `ndf tickets key set` の案内を返す。「`command claude`」の案内を出さない |
| `keyed_start_hint` | 同上 | 削除 | — | 呼ぶ所を `no_key_reason` へ向ける |

- `held_key`
  - 事前条件: 呼ぶ側が `issues.primary` が `redmine` だと確かめ済み（設計書の「今の姿」の表と `context_of`）
  - 事後条件: 1 プロセスで 2 回目以降は、ファイルを開かずに覚えた結果を返す
  - 副作用: キーのファイルを読む（最初の 1 回だけ）。`run_log.add_secret` に値を加える

`take_key`（`adapters/redmine.py` の既存の関数）は、`ndf` のプロセスの起動の直後に呼ばれ、環境変数 `REDMINE_API_KEY` のキーを環境から取り出す。これまでどおり、`NDF_AI_CHILD` があっても取り出し、伏せる値に加える（設計書の「キーを持つかの判定」）。この設計では、`take_key` に次の処理を足す。その時点の `REDMINE_URL` が `endpoint_problem` を通れば、そろえた形をキーと組にして `_held` に覚える。通らないか無ければ、組にする接続先を `None` にする。

環境変数のキーも、起動の直後の接続先と組にする。設計のレビューの前の版の案では、環境変数のキーを利用者が送り先を決めて入れた値とみなし、接続先と組にしなかった。ところが、前景の `ndf lanes run` は `_cmd_run` で `REDMINE_URL` を計画の記録の値へ置き換える。`issues.redmine.url` を設定していないリポジトリでは、`client_of` の食い違いの確かめも働かない。そのままでは、別の Redmine 用のキーを入れたシェルから打つと、そのキーが計画の接続先へ送られる。そこで、環境変数のキーは次のときだけ使う。

| 起動の直後に組にした接続先 | 今の `REDMINE_URL` の接続先 | 環境変数のキー |
| --- | --- | --- |
| ある | 同じ | 使う |
| ある | 違う（`_cmd_run`・`_adopt_launch_values` が置き換えた） | 使わず、キーのファイルを読む |
| 無い（起動の直後に `REDMINE_URL` が無いか形に合わない） | どれでも | 使わず、キーのファイルを読む。送り先を確かめられないため |

使わなかった環境変数のキーも、伏せる値の一覧には残す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `held_key` | キーを得られない | `REDMINE_URL` が無いか形に合わない、`read_key` が `KeyFileError` | 関数の中 | 既定値（`None`）で続け、原因を覚える | 無し（呼ぶ側が `no_key_reason` を出す） | 次のプロセスで読み直す |
| `held_key` | `NDF_AI_CHILD` がある | NDF が起動した AI | 関数の先頭 | `None` を返す。ファイルを開かない | 無し（`ticket()` はコピーを読む） | — |

### 分岐の条件と結果

判定の順序は設計書の「キーを持つかの判定」の図が持つ。覚える値は次のとおりである。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `held_key` | `NDF_AI_CHILD` あり | `None`、原因は「NDF が起動した AI」 |
| `held_key` | マーカー無し・環境変数のキーあり・その接続先が今の `REDMINE_URL` と同じ | 環境変数のキー |
| `held_key` | マーカー無し・環境変数のキーあり・その接続先が無いか今の `REDMINE_URL` と違う | 環境変数のキーを使わず、下の 2 行のとおりキーのファイルを読む |
| `held_key` | マーカー無し・使える環境変数のキー無し・`REDMINE_URL` 無し | `None`、原因「接続先が無い」 |
| `held_key` | マーカー無し・使える環境変数のキー無し・`REDMINE_URL` あり | `read_key` の結果か、その `Refusal` |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `_held` | モジュールの変数 | `plugins/ndf/src/ndf/adapters/redmine.py` | `None`。`take_key` が、環境変数のキーと起動の直後の接続先（無ければ `None`）の組 `EnvKey` を入れる |
| `EnvKey` | 型（`NamedTuple`） | 同上 | `endpoint: Optional[str]`、`key: str` |
| `_looked` | モジュールの変数 | 同上 | `None`。判定の結果を覚える。キーのファイルから得たときは `FileKey`、環境変数のキーは `str`、得られなかったときは `Refusal` |
| `FileKey` | 型（`NamedTuple`） | 同上 | `endpoint: str`（選ぶときに使ったそろえた接続先）、`key: str` |

キーのファイルのキーは、選んだ接続先と組で覚える。同じプロセスの中で、文脈（`context_of` に渡す `env`）が読む接続先と、`held_key` がキーを選んだプロセスの環境の `REDMINE_URL` が違うことがある。組で覚えておけば、`client_of` は `Client` を作る前に、送り先（`endpoint_key(ctx.cfg.endpoint)`）と `key_endpoint()` が一致するかを確かめられる。一致しなければ、キーを送らずに止まる（「停止理由を出す所」の `client_of`）。環境変数のキーも、上の表のとおり起動の直後の接続先と組にし、`client_of` は同じく確かめる。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `held_key` | ファイルのキーを返し、伏せる値に加わる。起動の直後と同じ `REDMINE_URL` なら環境変数のキーを返す。`key_endpoint()` が選んだそろえた接続先を返す | 2 回呼んでもファイルを 1 回しか開かない（差し替えた `read_key` の呼び出しの数）。環境変数のキーでは `key_endpoint()` が起動の直後の接続先を返す | 別の接続先の `REDMINE_URL` で起動し、`REDMINE_URL` を計画の値へ置き換えると、環境変数のキーを使わずキーのファイルを読む。起動の直後に `REDMINE_URL` が無いと、環境変数のキーを使わない。マーカーがあると、環境変数のキーとファイルの両方があっても `None` で、ファイルを開かない |
| `no_key_reason` | 原因ごとに `ndf tickets key set` の案内がある | — | 文に「`command claude`」とキーの値が無い |

## Redmine の REST API の部品

満たす決定: 決定 3・8、受け入れ条件 8・12

分け方の理由: 決定 3 のとおり、`Client` が自分でキーを得る経路を消す。キーは作るときの引数だけで受ける。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Client.__init__` | `plugins/ndf/src/ndf/adapters/redmine.py` | 変更 | `(url: str, key: str, transport: Optional[httpx.BaseTransport] = None) -> None` | キーを必須の引数にする（これまでは `Optional` で、省けば `held_key()` を使った） |
| `Client._call` | 同上 | 変更 | `(req: _Request, hooks: http.SendHooks = http.SendHooks()) -> tuple[int, dict[str, Any] \| None, bool]`（変えない） | `held_key()` を呼ばない。接続の失敗（`Kind.connect`）の理由に `endpoint_shown(self._base)` だけを入れる |

`key` を必須にすると、`Client(...)` を作るすべての所が影響を受ける。作る所は `client_of` だけにする（`grep -rn "Client(" plugins/ndf/src/ndf` で、テスト以外に `domains/tickets/read.py` の 1 か所だと確かめた）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `Client._call` | `RedmineError(Kind.no_key)` | 空のキーを渡された | 関数の先頭 | 止める | `no_key_reason()` の文。`stopped` | 再実行できる |
| `Client._call` | `RedmineError(Kind.connect)` | 接続できない | `http.request_json` の状態 0 | 止める | 「<表示用の形> へ接続できなかった」。ベースパスは出さない | 再実行できる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Client._call` | 渡したキーを見出しに載せる | — | `held_key` を差し替えて値を返させても使わない。ベースパスに架空のトークンを持つ接続先の接続の失敗で、理由と `run.log` にトークンが無い |

## チケットの文脈

満たす決定: 決定 3・9、受け入れ条件 8・12

分け方の理由: 決定 3 のとおり、`context_of` が自分で管理先を確かめる。決定 9 のとおり、利用者の設定とみなす場所を OS の利用者の情報から求める。

この節で変える検査: `project_defines`（`_config_hits`）は、Claude Code と Codex が読む設定ファイルが、Redmine への接続を変える環境変数を定めていないかを調べる。定めていれば、`client_of` がキーを送らずに止まる（受け入れ条件 8）。この設計では、リポジトリが中身や参照先を決められる設定ファイルを 1 つ残らず検査し、利用者自身の設定だけを検査から外す。判定は設定ファイルごとに行い、次の 3 つを守る。

1. 検査の範囲を走査して見つけた `.claude`・`.codex` は、リンクの解決先がどこでも、すべての設定ファイルを検査する
2. ランタイムが読みうる利用者の設定の場所（以下「候補」。OS から求めたホームと環境変数 `HOME` の `.claude`・`.codex`、`CLAUDE_CONFIG_DIR`・`CODEX_HOME` が指すディレクトリ）の設定ファイルは、その場所へ行き着くパスのどれか 1 つでも、たどる途中で検査の範囲を経由すれば検査する。候補のディレクトリ自体が範囲を経由すれば、名前が `.claude`・`.codex` でなくても、中のすべての設定ファイルが検査の対象になる
3. 作業ディレクトリより上の階層で見つけた `.claude`・`.codex` のうち、1 で検査していないものは、置き場所と種類が「検査から外せる候補」と同じなら候補に加えて 2 の扱いにし、そうでなければすべての設定ファイルを検査する。検査から外せる候補は、OS から求めたホーム・`CLAUDE_CONFIG_DIR`・`CODEX_HOME` のどれかから得た候補である。環境変数 `HOME` だけから得た候補は、読む場所を探すためのもので、上の階層の設定の検査を省く根拠にはならない

### 言葉の定義

| 言葉 | 意味 | 求め方 |
| --- | --- | --- |
| 検査の範囲 | `scan_roots`。メインディレクトリ、`git worktree list` に登録された別の worktree のすべて、今の作業ディレクトリを含む worktree | 走査の起点には `scan_roots_of` の結果を使う。`scan_roots_of` は、先の起点の下にある worktree でも、先の起点の走査が届かない所（`_walk_dirs` が入らない依存のディレクトリ・`.claude`・`.codex`・シンボリックリンクのディレクトリの下）にあれば、別の起点として残す。「範囲の下」の判定には、各起点の `(st_dev, st_ino)` を使い、下の「検査の順序」の 2 に入るときに 1 回だけ求める |
| 範囲を経由する | パスを先頭の要素から 1 つずつたどり、シンボリックリンクに当たれば読んだ先へ置き換えてたどり続けるとき、途中に現れるどれかのパスが検査の範囲の下にある。リンクそのものの位置と、リンクの読み先の両方を数える。リンクを 40 回たどっても終わらなければ、経由するとみなす | `via_scope` |
| 置き場所 | 設定ディレクトリの、親ディレクトリの実体（`os.path.realpath`）と、最後の名前の組。2 つの置き場所は、親ディレクトリの実体と最後の名前がともに一致するときだけ一致する。設定ディレクトリ自体がリンクかどうかと、その解決先は、比較に使わない。置き場所は文字列で比べる。大文字と小文字の表記の違いで一致しなくても、候補にまとまらずにすべて検査する側に倒れるので、検査は漏れない。置き場所は、同じ設定ディレクトリを指す別のパス（ホームの別名 `/home/u` と実体 `/data/u` など）を 1 つの候補にまとめるためだけに使う。リポジトリが参照先を決められるかは、置き場所では判定しない。まとめた候補が持つ元のパスのすべてを「範囲を経由する」で判定する | 絶対パスにしてから `Path(os.path.realpath(p.parent)) / p.name` |
| 範囲の下 | パスか、その祖先のディレクトリのどれかが、検査の範囲の起点のどれかとファイルシステム上で同じディレクトリである。パスの文字列では比べない。大文字と小文字を区別しないファイルシステムでは、表記の違うパスが同じ場所を指すためである | パスとその祖先を `os.stat` し、`(st_dev, st_ino)` が起点のものと一致するかを見る。存在しない要素は飛ばして、その親から比べる |

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `context_of` | `plugins/ndf/src/ndf/domains/tickets/context.py` | 変更 | シグネチャは変えない | `tracker.kind_of(main) != tracker.REDMINE` なら `ConfigError` で止まる。`TicketsContext` の `config_dirs` に `user_config_dirs(env)` の結果を入れる。パスの解決はしない |
| `ConfigDir` | 同上 | 新設 | `NamedTuple`: `path: Path`（解決しない絶対パス）、`kind: Literal["claude", "codex"]`、`exempt: bool`（OS から求めたホーム・`CLAUDE_CONFIG_DIR`・`CODEX_HOME` から得たなら真、環境変数 `HOME` だけから得たなら偽） | 候補 1 つ |
| `scan_roots_of` | 同上 | 変更 | シグネチャは変えない | 先の起点の下にある worktree を除くのは、先の起点から `_walk_dirs` で届くときだけにする（「検査の範囲」の定義） |
| `TicketsContext` | 同上 | 変更 | 項目 `user_dirs: tuple[Path, ...]` を `config_dirs: tuple[ConfigDir, ...]` に置き換える | — |
| `via_scope` | 同上 | 新設 | `(path: Path, root_ids: Collection[tuple[int, int]]) -> bool` | 上の「範囲を経由する」を判定する。`root_ids` は検査の範囲の起点の `(st_dev, st_ino)`。途中に現れる各パスを「範囲の下」の規則で比べる。存在しない要素に当たれば、そこまでで判定する |
| `root_ids` | 同上 | 新設 | `(scan_roots: Sequence[Path]) -> frozenset[tuple[int, int]]` | 検査の範囲の起点の `(st_dev, st_ino)`。`stat` できない起点は除く |
| `place_of` | 同上 | 新設 | `(path: Path) -> Path` | 置き場所を求める |
| `user_config_dirs` | 同上 | 変更 | `(env: Mapping[str, str]) -> tuple[ConfigDir, ...]` | 候補を返す。`redmine_key.home_dir()` の `.claude`・`.codex`、`env` の `HOME` が空でなければその `.claude`・`.codex`、`CLAUDE_CONFIG_DIR`・`CODEX_HOME` が空でなければその場所である。パスの解決もまとめもしない |
| `project_defines` | `plugins/ndf/src/ndf/domains/tickets/read.py` | 変更 | シグネチャは変えない | 下の「検査の順序」のとおりに設定ディレクトリを 1 つずつ `_config_hits` に渡し、最初に見つかった変数で打ち切る |
| `_config_hits` | 同上 | 変更 | `(paths: Sequence[Path], kind: Literal["claude", "codex"], only_via_scope: bool, root_ids: Collection[tuple[int, int]]) -> Iterator[tuple[Path, str]]` | `paths` は同じ設定ディレクトリへ行き着くパスの並び。`kind` が `claude` なら `settings.json`・`settings.local.json`、`codex` なら `config.toml` を、`paths[0]` から読む。`only_via_scope` が偽なら全部のファイルを検査する。真なら、ファイルごとに `paths` の各パスへファイル名をつないだパスを `via_scope` で判定し、どれか 1 つでも真なら検査する |

### 検査の順序

`project_defines` は、検査するディレクトリの一覧を先に作らない。次の順に 1 つずつ求めて検査し、接続を変える変数が見つかった時点で打ち切る。

1. 検査の範囲の下を走査して見つけた `.claude`・`.codex` を、`only_via_scope=False` で検査する。検査したディレクトリのパスを覚えておく。範囲の下のディレクトリは利用者の設定になりえないので、置き場所を求めない
2. ここで初めて、検査の範囲の起点の識別（`root_ids`）と、候補の置き場所（`place_of`）を求める。置き場所を求める前に、`(path, kind)` が同じ候補を 1 つにまとめる（OS から求めたホームと `HOME` が同じパスなら、ここで 1 つになる）。そのうえで、`(place, kind)` が同じ候補を 1 つにまとめ、元のパスをすべて残す。まとめた候補の `exempt` は、元の候補のどれかが真なら真にする
3. `upward_dirs` の各ディレクトリの `.claude`・`.codex` を、下から順に 1 つずつ扱う。1 で検査したパスと同じものだけを飛ばす。範囲の下でも、1 の走査がたどらなかったディレクトリ（`_walk_dirs` が飛ばす依存のディレクトリやシンボリックリンクのディレクトリの下）にあるものは飛ばさない。飛ばさないものは、その時点で置き場所を 1 回求める。`(place, kind)` が `exempt` の真の候補と同じなら、そのパスを候補の元のパスに加え、この時点では検査しない。`exempt` の偽の候補（`HOME` だけから得た候補）と同じときと、どの候補とも同じでないときは、`only_via_scope=False` で検査する
4. 候補を、元のパスのすべてを渡して `only_via_scope=True` で検査する

この設計で足すパスの解決は、候補の置き場所と検査の範囲の識別だけで、どちらも 2 まで遅らせる。キーか接続先が無ければ、`client_of` は設定の検査の前に止まるので、これらは求めない。1 で打ち切れる場合も求めない。2 に入ると、検査の範囲の起点 1 つにつき 1 回の `os.stat` と、パスの違う候補 1 つにつき 1 回の `os.path.realpath` が起きる。3 では、上の階層のディレクトリ 1 つにつき 1 回の `os.path.realpath` が起きる。`context_of` が `scan_roots_of` で Git の管理領域を探すときの既存の解決（`git_layout.layout_of`）は、worktree を見つけるために要るので、この設計では変えない。

重複は `(place, kind)` で判定する。同じディレクトリを Claude Code と Codex の両方が使う場合は、`kind` の違う 2 つの候補として残り、`settings.json`・`settings.local.json` と `config.toml` の両方を検査する。同じディレクトリへ別のパスで行き着く場合（ホームの別名と実体、`CLAUDE_CONFIG_DIR` とホームの `.claude` など）は、1 つの候補にまとまる。どれか 1 つのパスがリポジトリの中のリンクを通れば、そのファイルは検査する。

リポジトリがホームの下にあるときは、3 で上の階層のホームの `.claude` に着く。その置き場所はホームの `.claude` の候補と同じなので、候補に加わる。元のパスのどれも範囲を経由しなければ、その設定ファイルは検査しない。ホームが別名で登録されていても、置き場所は親ディレクトリの実体で比べるので一致する。

環境変数 `HOME` は、ランタイムが設定を読む場所を探すためにだけ使い、検査から外す根拠にはしない。`HOME` の `.claude`・`.codex` は候補に加わり、範囲を経由するファイルは検査する。`HOME` だけから得た候補（`exempt` が偽）は、上の階層の `.claude`・`.codex` と置き場所が同じでも、その検査を省かない。`HOME` をリポジトリの中か、リポジトリの中のリンクを通る場所へ向けた場合、その場所の設定ファイルは範囲を経由するので検査する。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `context_of` | `ConfigError` | 管理先が Redmine でない | 関数の先頭 | 止める | 「`issues.primary` が `redmine` でない」。`stopped` | — |
| `_config_hits` | 候補の設定ファイルが範囲を経由する | `HOME`・`CLAUDE_CONFIG_DIR`・`CODEX_HOME` が範囲の中か、範囲の中のリンクを通る場所を指す。OS から求めたホームの `.claude`・`.codex` か、その中の設定ファイルが、範囲の中か範囲の中のリンクを通る場所を指す。上の階層で見つけたパスが範囲の中のリンクを通る | `via_scope` | そのファイルを検査する | 無し。接続を変える変数があれば `client_of` が止まる | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `context_of` | Redmine のリポジトリで文脈を作る。`place_of`・`root_ids` を呼ばない（呼び出しを数える） | — | `github` と未設定で `ConfigError` |
| `via_scope` | 範囲の外の普通のパスで偽 | 範囲の中にあるリンクを途中に挟み、最終的な実体は範囲の外になるパスで真。リンクの循環で真。起点と大文字・小文字の表記だけが違い、`os.stat` が同じ `(st_dev, st_ino)` を返すパス（`os.stat` を差し替える）で真 | — |
| `scan_roots_of` | 登録済みの worktree がメインディレクトリの外にあれば、起点に加える | メインディレクトリの普通のディレクトリの下にある worktree は、起点に重ねない | メインディレクトリの `node_modules` の下か、シンボリックリンクのディレクトリの下にある worktree は、起点として残る |
| `user_config_dirs` | 差し替えた `home_dir` の `.claude`・`.codex` を `exempt=True` で返す | `HOME` が `home_dir` と違えば、その `.claude`・`.codex` も `exempt=False` で返す。`place_of` を呼ばない | — |
| `project_defines` | 利用者の設定だけに接続を変える変数があっても何も返さない。リポジトリがホームの下にあり、ホームの `settings.json` に `REDMINE_URL` があっても返さない | ホームを別名のパスで登録し（`home_dir` がリンク）、作業ディレクトリを実体のパスにしても、ホームの `settings.json` の `REDMINE_URL` を返さない。最初の `.claude` で変数が見つかると、`place_of`・`root_ids` を呼ばない（呼び出しを数える）。`HOME` と `home_dir` が同じパスなら、`place_of` を候補の種類ごとに 1 回だけ呼ぶ。同じディレクトリを `CLAUDE_CONFIG_DIR` と `CODEX_HOME` に指定すると、両方の種類のファイルを読む | `CLAUDE_CONFIG_DIR`・`CODEX_HOME` をリポジトリの中の `.claude`・`.codex` でない名前のディレクトリ（`<リポジトリ>/conf`）へ向け、その設定に `HTTPS_PROXY` を書くと返す。登録済みの別の worktree の中へ向けても返す。`CLAUDE_CONFIG_DIR` が、リポジトリの中のリンクを途中に通って範囲の外を指しても返す。`~/.claude/settings.json` がリポジトリの中のファイルへのリンクでも、リポジトリの中のリンクを通って範囲の外のファイルを指しても返す。リポジトリの `.claude` を範囲の外の `/tmp/x` へのリンクにし、`CLAUDE_CONFIG_DIR` を `/tmp/x` に向け、`/tmp/x/settings.json` に `REDMINE_URL` を書くと返す。ホームの `.claude` と同じディレクトリへ、リポジトリの中のリンクを通る `CLAUDE_CONFIG_DIR` で行き着くと返す。同じディレクトリを `CLAUDE_CONFIG_DIR` と `CODEX_HOME` に指定してリポジトリの中へ向け、`config.toml` にだけ変数を書いても返す。上の階層のホーム以外の `.claude` が候補へのリンクでも返す。作業ディレクトリが `node_modules` の下にあり、その階層の `.claude` に変数があると返す。`HOME` をリポジトリの中のディレクトリか、リポジトリの中のリンクを通って範囲の外を指す場所へ向け、その `.claude/settings.json` に変数を書くと返す。`HOME` を、ホームではない上の階層のディレクトリへ向けると、その階層の `.claude` の変数を返す。メインディレクトリの `node_modules` の下にある登録済みの worktree の `.claude` に変数があると返す |

## キーの登録のコマンド

満たす決定: 決定 6・7、受け入れ条件 4・5・11

分け方の理由: 決定 6 のとおり、`open_context()` より前に振り分ける。`key` の処理を `key_main` に分け、`main` は先頭で振り分けるだけにする。今の `_parser` は文脈を前提にした引数を持つので、`key` を同じパーサーに混ぜない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `main` | `plugins/ndf/src/ndf/domains/tickets/cli.py` | 変更 | `(argv: list[str]) -> int`（変えない） | `argv[0] == "key"` なら `key_main(argv[1:])` を返し、ほかは今のとおり |
| `key_main` | 同上 | 新設 | `(argv: list[str]) -> int` | `set`・`set --replace`・`remove`・`status` を受け、`NDF_AI_CHILD` のあるプロセスでは `set`・`remove` を断る。`NDF_FACTORY_RUN` のあるプロセスでは `set --replace`・`remove` を断る。`set`・`remove` は接続先を `REDMINE_URL` だけから受けて確かめる。`status` は `REDMINE_URL` を読まず、無くても通る。キーは標準入力だけから受ける |
| `_read_key_input` | 同上 | 新設 | `(stdin: TextIO) -> str` | 端末なら表示を止めて問い、止められなければ読まずに止まる。端末でなければ 1 行を読む。前後の改行を除く |

- `key_main`
  - 事前条件: 無し（リポジトリの外でも打てる）
  - 副作用: `set_key`・`remove_key` を通してキーのファイルを書く
- 引数は argparse で読まない。`argv` がちょうど `["set"]`・`["set", "--replace"]`・`["remove"]`・`["status"]` のどれか（と `-h`・`--help`）でなければ、入力値を引用しない決まった文「`ndf tickets key` は `set`（置き換えは `set --replace`）・`remove`・`status` だけを受け、ほかの引数を受け付けない。キーは標準入力、接続先は `REDMINE_URL` で渡す」を標準エラーへ出し、終了コード 2 を返す。argparse の誤りは、不明なオプションと値を標準エラーに引用するので、利用者が誤って `--key <値>` を打つと、キーが標準エラーの収集先に残るためである
- 置き換えと削除の確かめ: `set_key` は、同じ接続先に同じ値があれば書かずに成功し、違う値があれば `replace` が偽のときは書かずに止まる（原因「登録済み」）。`--replace` と `remove` は、登録済みのキーを消す操作なので、利用者本人の操作に限る。`NDF_FACTORY_RUN` のあるプロセス（Factory の実行ジョブ）では、キーの準備を任されていても断る。準備を任せることは、登録済みのキーを消す承認を含まないためである
- 操作の記録: キーの変更と操作の記録は、どこで中断しても、後から変更の成否と実行者を突き合わせられる順序で書く。記録は 1 回の操作を「予告」と「確定」の 2 行で残し、予告の行には入れ替える前と後のファイルの SHA-256 を書く。こうすると、入れ替えの直後に中断しても、確定の行を書けなくても、今のファイルの SHA-256 と比べて成否が分かる。`set`・`set --replace`・`remove` は、`redmine.lock` を持ったまま次の順に進む
  1. 入れ替える前の `redmine.json` の中身の SHA-256（`before`）と、入れ替えた後の中身の SHA-256（`after`）を求める
  2. 記録の末尾が改行で終わっていなければ（前の追記が途中で終わった）、末尾の途切れた行の後に改行を 1 つ足して行を閉じる。途切れた行は消さず、読むときに飛ばす。こうすると、次に足す行が途切れた行とつながって壊れた JSON になることが無く、その前の読める予告の行も残る
  3. 記録の最後の読める予告の行に、同じ `op_id` の確定の行が無ければ、今の `redmine.json` の SHA-256 をその行の `after`・`before` と比べ、確定の行を足す。`after` と同じなら `applied`、`before` と同じなら `not_applied`、どちらとも違えば `unknown` である
  4. 今回の操作の予告の行（`state: intent`）を足し、`fsync` する。書けなければ（途中まで書けた場合を含む）、ファイルを入れ替えずに止まる
  5. `os.replace` でファイルを入れ替える
  6. 同じ `op_id` の確定の行（`state: applied`）を足す。書けなくても入れ替えは戻さない。「操作の記録を確定できなかった。次の `set`・`remove` が確定する」と警告し、終了コードは成功のままにする

  ファイルを変えない `unchanged`・`refused` は、予告を書かずに確定の行（`state: done`）を 1 行だけ書く。この 2 つも `redmine.lock` を持ったまま書き、手順 2 の途切れた行を閉じる処理と、手順 3 の前の予告の行を確定する処理を先に行う。記録へのどの追記もこの順序を守るよう、`append_key_log` は事前条件を「`redmine.lock` を持っている」とし、行を足す前に手順 2 を自分で行う。`refused` を書く `key_main` も、ロックを取ってから `append_key_log` を呼ぶ。記録はホームの `.local/state/ndf/redmine/key-log.jsonl`（「接続先を残すファイルの確かめ」の規則で守る `0600`）である。項目は次のとおりで、キーの値とベースパスは書かない

  | 項目 | 値 |
  | --- | --- |
  | `at` | UTC の日時 |
  | `op_id` | 操作ごとの `uuid4().hex`。予告と確定の行を対応づける |
  | `state` | `intent`・`applied`・`not_applied`・`unknown`・`done` |
  | `op` | `placed`・`unchanged`・`replaced`・`removed`・`refused` |
  | `endpoint` | 表示用の形（`endpoint_shown`）。表示だけに使う |
  | `endpoint_id` | そろえた接続先の全体（`endpoint_key` の結果）の SHA-256 の 16 進 64 文字。接続先の照合に使う |
  | `actor` | `NDF_FACTORY_RUN` があれば `factory`、無ければ `user` |
  | `route` | `factory_job`・`terminal`・`stdin` |
  | `before`・`after` | 予告の行だけ。入れ替える前と後の `redmine.json` の中身全体の SHA-256 |

  表示用の形の識別子は 8 文字なので、同じホストとポートの 2 つの接続先で重なりうる。そのため、照合には表示用の形を使わず、`endpoint_id` を使う。`before`・`after` は推測できない API キーを含むファイル全体の SHA-256 で、キーの値を復元できない。記録はキーのファイルと同じ `0600` で守る。`status` は、キーのファイルの接続先ごとに `endpoint_id` を求め、同じ `endpoint_id` の最後の操作の `op`・`actor`・`at` と確定の状態を出す。確定の行の無い予告の行は、上の手順 3 と同じ比較で求めた状態を表示する。`status` は読める行だけを読み、途切れた行は飛ばす。`status` は、キーのファイルと記録を同じ時点で読むために、`redmine.lock` に `LOCK_SH` を取ってから両方を読み、読み終えてから放す。書き手は `LOCK_EX` を持ったまま記録とキーのファイルを書き換えるので、`status` の一覧の「キーがある・無い」と最後の操作は、同じ書き換えの前か後の片方を指す。`redmine.lock` が無ければ、まだ一度も書かれていないので、ロックを取らずに読む。`status` は確定の行も、途切れた行を閉じる改行も書かない

  `status` の一覧は、今のキーのファイルの接続先に、記録にだけある接続先を足して作る。`remove` で消した接続先はキーのファイルに無いので、記録の `endpoint_id` ごとに最後の操作を求め、キーのファイルに無い `endpoint_id` は、記録の表示用の形（`endpoint`）と「キーは無い」で出す。最後の操作が確定の行の無い `removed` の予告なら、手順 3 と同じ比較で、削除の成否と実行者を出す
- `_read_key_input` は、端末のとき、`warnings.catch_warnings()` の下で `getpass.GetPassWarning` を例外に変えてから `getpass.getpass` を呼ぶ。Python の `getpass` は、端末の表示を止められないと `GetPassWarning` を出し、表示したまま入力を読み続ける。警告を例外に変えると、読み始める前に止まる。止まったときは「端末の表示を止められないので、キーを読まずに止まった。キーはパイプかファイルのリダイレクトで標準入力から渡す」と出す。文にキーは含まれない（まだ読んでいない）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `key_main` | AI からの `set`・`remove` | `NDF_AI_CHILD` がある | 関数の先頭 | 止める | 「キーの登録と削除は利用者が打つ」。`stopped` | ファイルを変えない |
| `key_main` | Factory からの `set --replace`・`remove` | `NDF_FACTORY_RUN` がある | 関数の先頭 | 止める | 「登録済みのキーの置き換えと削除は利用者本人が打つ」。`stopped` | ファイルを変えない。断ったことを操作の記録に残す |
| `set_key` | 登録済み | 同じ接続先に違う値があり、`--replace` が無い | ロックの下 | 止める | 「この接続先には登録済みのキーがある。置き換えるなら利用者本人が `set --replace` を打つ」。`stopped` | ファイルを変えない |
| `key_main` | 引数の誤り | 受け付けない引数（`--key`・`--url` を含む） | 関数の先頭 | 止める | 入力値を引用しない決まった文を標準エラーへ。終了コード 2 | ファイルを変えない |
| `key_main`（`set`・`remove` だけ） | 接続先が無いか形に合わない | `REDMINE_URL` が無い、`endpoint_problem` が条件の名前を返す | 関数の中 | 止める | 入力元と条件の名前。値は出さない。`stopped` | ファイルを変えない |
| `_read_key_input` | 表示を止められない | 端末の設定を変えられない（`GetPassWarning`） | `getpass` の警告 | 読まずに止める | 「端末の表示を止められないので、キーを読まずに止まった」と標準入力で渡す案内。`stopped` | ファイルを変えない |
| `_read_key_input` | 空のキー・空白か制御文字を含む | 入力の誤り | 関数の中 | 止める | 「キーが空か、空白・制御文字を含む」。`stopped` | ファイルを変えない |

| `key_main` | `KeyFileError` | `set_key`・`remove_key` の失敗 | 呼んだ所 | 止める | `Refusal` の文。`stopped` | 直して打ち直せる |

`status` は全部の項目を出す操作なので（設計書の決定 6）、接続先を確かめない。`REDMINE_URL` の無いシェルからも、登録の一覧を確かめられる。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `key_main` | リポジトリの外の作業ディレクトリで、`NDF_FACTORY_RUN` があっても未登録の接続先への `set` が通り、同じ値の `set` の打ち直しも通る | `status` は `NDF_AI_CHILD` があっても通る。`status` は `REDMINE_URL` が無くても、形に合わない値があっても通る。`remove` で項目が無ければ「無い」 | `NDF_AI_CHILD` で `set`・`remove` を断る。`NDF_FACTORY_RUN` で `set --replace`・`remove` を断り、記録に `refused` と `factory` が残る。`--url <値>`・`--key <架空のキー>` で終了コード 2 になり、標準エラーに渡した値が無い。出力にキーの値が無い |
| 操作の記録 | `set --replace` の後に、同じ `op_id` の予告と確定（`applied`）の 2 行があり、予告の行の `after` が今のファイルの SHA-256 と同じ。`remove` で消した接続先が、`status` に表示用の形と「キーは無い」と最後の操作（`removed`・実行者）で出る | 差し替えた `os.replace` の直後に例外を出して中断すると、次の `status` がその操作を `applied` と実行者つきで出し、次の `set` が確定の行を足す。確定の行の書き込みを失敗させても、警告が出てファイルは入れ替わったままで、次の `set` が `applied` を足す。差し替えた `endpoint_shown` で表示用の形を重ねた 2 つの接続先でも、`status` がそれぞれの最後の操作を出す。`remove` の確定の行の書き込みを失敗させても、`status` がその接続先の削除を `applied` と実行者つきで出す。差し替えた書き込みで確定の行を途中まで書いて失敗させると、次の `set` が改行で途切れた行を閉じてから確定の行を足し、その後の `status` が前の予告の行の操作を `applied` と実行者つきで出す。途切れた行の後に `unchanged` か `refused` を書いても、その行が読める JSON で残る。`remove` の `os.replace` の後で `status` の読み取りを割り込ませても（差し替えた `fcntl.flock` で順序を決める）、「キーがある」と「削除が確定した」が同時に出ない | 予告の行の書き込みを失敗させると、`redmine.json` が前の中身のまま止まる。記録にキーの値とベースパスが無い |
| `_read_key_input` | 端末でない標準入力から 1 行を読む | — | 差し替えた `getpass` が `GetPassWarning` を出すと、標準入力を読まずに止まる |
| `main` | `key` 以外は今のとおり `open_context()` を通る | — | `key` で `open_context()` を呼ばない（差し替えて確かめる） |

## AI の起動

満たす決定: 決定 4、受け入れ条件 11

分け方の理由: 決定 4 のとおり、ランタイムごとの届け方を表 `runtimes` の列に置き、起動の引数を組む所はその列を読むだけにする（分岐をデータにする）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `marker_args` | `plugins/ndf/src/ndf/adapters/agents.py` | 新設 | `(runtime: str) -> MarkerDelivery` | 表 `runtimes` の列 `child_marker_args` を読み、起動の引数に足す配列（`args`）と、Claude Code の `--settings` の `env` に足す値（`settings_env`）を返す。列の無い行と、形の違う値は `ValueError` で止める |
| `marker_settings` | `plugins/ndf/src/ndf/adapters/claude.py` | 新設 | `(argv: Sequence[str], settings_env: Mapping[str, str]) -> MarkedArgv` | 起動の引数の `--settings`（JSON の文字列）に `settings_env` を合成した引数を返す。ファイルは書かない。合成できなければ理由を返す |
| `marker_held` | `plugins/ndf/src/ndf/adapters/claude.py` | 新設 | `(argv: Sequence[str]) -> Optional[str]` | 起動の直前に、引数の `--settings` がちょうど 1 つで、その値が JSON の文字列で、`env.NDF_AI_CHILD` が `"1"` かを確かめる。値がファイルのパスなら、読まずに外れとして理由を返す（下の手順 1 がファイルを断るので、合成を通った引数には現れない）。外れれば理由を返す。引数は書き換えない |

列 `child_marker_args` の値は、どの行も次の 2 つの項目を持つオブジェクトにする。規約の検査で、どの行も両方の項目を持ち、型が合うことを確かめる。

| 項目 | 型 | 読む所 | 意味 |
| --- | --- | --- | --- |
| `args` | 文字列の配列 | Codex などを起動する所が、起動の引数の末尾に足す | シェルのコマンドの環境へマーカーを届ける起動の引数 |
| `settings_env` | 文字列から文字列へのオブジェクト | Claude Code を起動する `claude.py` の `call_claude` が `marker_settings` で `--settings` の `env` に合成する | 設定の層でマーカーを守る値 |

| ランタイム | `args` | `settings_env` |
| --- | --- | --- |
| Claude Code | `[]` | `{"NDF_AI_CHILD": "1"}` |
| Codex | `["-c", "shell_environment_policy.set.NDF_AI_CHILD=\"1\""]` | `{}` |
| agy・kiro | `[]` | `{}` |

`MarkerDelivery` は `args: tuple[str, ...]` と `settings_env: Mapping[str, str]` を持つ `NamedTuple` である。`MarkedArgv` は `argv: tuple[str, ...]` と `problem: Optional[str]`（合成できない理由）を持つ。

`marker_args(runtime).args` は、`ai_child_env()` を子の環境に足して Codex を起動する所の起動の引数に足す。今のコードで当たるのは次の 2 か所である。

- `agents.py` の `_start`（相手役と修正担当）
- 委譲の `domains/settings/delegate_run_cli.py`（`NDF_AI_CHILD=1` を足して CLI へ置き換える）

後者と、下の `claude.py` は、設計書の「設計の結果」の触るファイルに足した。agy と kiro は、シェルのコマンドの環境を絞る設定があるかを確かめていない。そのため、本体の環境に入れるだけにし、両方の項目を空にする。設計書の「未確認のまま残ること」の Codex の行と同じく、実装のときに確かめる。

ここでの本体の環境は、NDF が AI の CLI のプロセス（`claude` など）を起動するときに渡す環境変数を指す。Claude Code では、本体の環境に入れたマーカーを、設定の `env` が上書きしうる。Claude Code はリポジトリの `.claude/settings.json`・`.claude/settings.local.json` の `env` を、本体の環境より後から重ねる（今の `account_effective.effective_env` も同じ順で重ねる）。今は、AI の打つ `ndf` にキーが届かないので、マーカーが消えても接続しない。この設計でキーのファイルを読めるようにした後は、リポジトリの設定が `NDF_AI_CHILD` を空にすれば、AI の打つ `ndf` が利用者のキーで Redmine へ接続しうる。今起きている問題ではなく、この設計で生じる危険で、次の手順で防ぐ。そこで、Claude Code では、`call_claude` の先頭で起動の引数の `--settings` にマーカーを合成し、起動の直前に子へ渡す引数でそれを確かめる。`claude.py` と `account_choice.py` を変える（どちらも設計書の「設計の結果」の触るファイルに足した）。

1. 合成は `call_claude` の先頭で、中継のアカウントを継いだ起動か（`_inherited`）で分かれる前に 1 回だけ行う。中継のアカウントを継がない起動は `plan_claude.begin` を通らず、`base` の引数のまま `_prefaced` へ進むので、分かれた後に置くと、その起動にマーカーが入らない。今の NDF の中で `--settings` を付けるのは `plugin_args`（JSON の文字列）だけで、呼び出し元がファイルを渡す経路は無い。`marker_settings` は、`--settings` を次のように扱う

   | 呼び出し元の引数の `--settings` | 扱い |
   | --- | --- |
   | 無い | `--settings '{"env": {"NDF_AI_CHILD": "1"}}'` を足す |
   | 1 つで、値が JSON の文字列（`plugin_args` が付けた `enabledPlugins` など） | その JSON の `env` に合成する |
   | 1 つで、値がファイルのパス | 合成できない理由を返す。ファイルの中身を新しいファイルへ写すことも、引数へ移すこともしない |
   | 2 つ以上、または JSON のオブジェクトでない | 合成できない理由を返す |

2. 中継のアカウントを継いだ起動では、合成した引数が `plan_claude.begin`・`retry` へ渡る。従量アカウントの起動とキーの起動では、次のとおりにする
   - これまで: `account_choice` が `--settings` の JSON に従量の設定を重ねる。重ねた JSON をファイル（`Built.settings_file`）に書くのは、元の `--settings` がファイルのとき（`_key_write` の `from_file`）だけで、元が JSON の文字列なら、重ねた JSON を引数のまま子へ渡す
   - この設計で変える所: `account_choice.py` の重ね方を、元の JSON の `env` を残したまま従量の設定を足す形に決め、`NDF_AI_CHILD` を `"1"` で書く
   - 結果: 手順 1 で `--settings` のファイルを断るので、この設計の起動は常に JSON の文字列の経路を通り、一時ファイルは作られない。子が受け取る引数（`Built.argv`）の `--settings` の JSON にマーカーが入り、今の `reverify`（`verify`）がその引数をそのまま確かめ直す。この設計は、設定のファイルを新しく作らない
3. `claude.py` の `_launch_once` は、スロットを取って `recheck` を打った後、起動の直前に `marker_held(run.argv)` で、子へ渡す引数の `--settings` がちょうど 1 つで、その値が JSON の文字列で、`env.NDF_AI_CHILD` が `"1"` かを確かめる（ファイルのパスは読まずに外れとする）。合成できなかったときと確かめに外れたときは、AI を起動せずに「NDF_AI_CHILD を設定で守れないので、NDF が起動する AI を起動できない」と出して止まる

`--settings` の層はプロジェクトとローカルの設定より後に重なるので、リポジトリの設定では上書きできない。`plugin_args` は `Permission.FULL` の起動だけが呼ぶので、合成はそこには置かない。

`--settings` より後に重なるのは、管理の設定（マシンの管理者が置く）と、組織のサーバーから配る設定だけである。どちらもリポジトリを変更できる人には変えられない。変えられるのは同じ利用者か管理者の権限での操作で、要求仕様書の対象範囲は、同じ利用者の権限で動くものがキーを読み出すのを防ぐことを含まない。そのため、この 2 つの層は確かめない。`account_effective.effective_env` で適用後の値を確かめる案は採らない。`effective_env` は `domains/relay` にあり、起動の直前の確かめを置く `adapters/claude.py` から読むと依存の向き（`domains` → `adapters`）に反するためである。保証できない場合に起動しないのは、マーカーの無い AI が利用者のキーで接続すると、受け入れ条件 11 に反するためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `marker_args` | 列が無い | ランタイムを足したときの入れ忘れ | 関数の中と、表の規約の検査 | 止める（起動しない） | 「<ランタイム> にマーカーの届け方が無い」。`stopped` | 表を直す |
| `claude.py` の起動 | `--settings` にマーカーを合成できない | `--settings` が 2 つ以上ある、ファイルのパスである、JSON のオブジェクトでない | `marker_settings` と起動の直前の確かめ（`marker_held`） | 止める（起動しない） | 「NDF_AI_CHILD を設定で守れない」と理由。`stopped` | 呼び出し元を直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `marker_args` | Codex の `args` に `shell_environment_policy.set.NDF_AI_CHILD` があり、`settings_env` が空。Claude Code の `settings_env` にマーカーがあり、`args` が空 | — | 列の無い行と、`args` が配列でない行で止まる。表のどの行も両方の項目を持つ |
| `marker_settings` | 権限が `FULL` の起動で、`--settings` の JSON が 1 つで `enabledPlugins` と `env.NDF_AI_CHILD` の両方を持つ | 権限が `FULL` でない起動で `--settings` が無いとき、マーカーだけの `--settings` が付く | `--settings` が 2 つ、ファイルのパス、配列の JSON で、起動せずに止まる。ファイルのパスのとき、新しいファイルができない |
| `call_claude`（エントリポイント） | 中継のアカウントを継がない起動（`NDF_CLAUDE_ACCOUNT` が無い）で、差し替えた子の起動が受け取る引数の `--settings` の `env.NDF_AI_CHILD` が `"1"` | 中継のアカウントを継いだ従量アカウントの起動で、子が受け取る引数の `--settings` の JSON の `env` に、従量の設定とマーカーの両方があり、`Built.settings_file` が `None` である | — |
| `AccountRun.recheck` | 従量アカウントの起動で、`recheck`（`reverify`）が確かめる引数と、子が受け取る引数が同じで、どちらの `--settings` にもマーカーがある | — | — |
| `claude.py` の起動 | リポジトリの `.claude/settings.json` の `env` が `NDF_AI_CHILD` を空にしても、起動の引数の `--settings` の層が後に重なる（`account_effective.effective_env` をテストの中で使い、適用後の値が `"1"` になることを確かめる） | — | 呼び出し元が別の `--settings` を渡すと、起動せずに止まる |

## 計画の接続先の記録

満たす決定: 決定 5・8、受け入れ条件 3・5

分け方の理由: 記録の読み書き（`read_plan_records`・`write_plan_record`・`drop_plan_record`）とロック（`plan_lock`）を分ける。呼び出し元（`ndf lanes start`・計画の終わり・片付け）が、ロックの区間の中で計画の状態の変更と記録の変更をまとめて行うためである。チェックアウトの識別（`checkout_ident`・`own_record`）も分ける。計画の開始と、レーンの起動の要求元が、同じ規則で記録を照合するためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `checkout_ident` | `plugins/ndf/src/ndf/adapters/redmine_key.py` | 新設 | `(main_dir: Path) -> CheckoutIdent` | 呼び出し元が渡したメインディレクトリを `O_DIRECTORY` で開き、`os.fstat` の `st_dev`・`st_ino` と、解決した後のパスを返す。メインディレクトリの求め方は下の「チェックアウトの識別」 |
| `checkout_match` | 同上 | 新設 | `(record: PlanRecord, now: CheckoutIdent) -> Match` | 1 つの記録が今のチェックアウトのものかを、下の「チェックアウトの識別」の表のとおり `same`・`moved`・`other` で返す |
| `own_record` | 同上 | 新設 | `(records: Sequence[PlanRecord], now: CheckoutIdent, token: Optional[str]) -> Optional[PlanRecord]` | 同じ保存キーの記録の中から今のチェックアウトの記録を選ぶ。`token` は、同じロックの区間で読んだ計画の状態の `endpoint_token`（計画が無いか未設定なら `None`）である。`same` の記録があればそれを返す。無ければ、`moved` の記録のうち `token` が引数と同じものを返す。どちらも無ければ `None` を返す。`token` が一致しない `moved` の記録は、移したこのチェックアウトの記録か別のチェックアウトの記録かを見分けられないので、選ばない。読み取り・書き込み・計画の終わりの削除・片付けは、どれもこの関数で選んだ記録だけを扱う |
| `plan_store_key` | 同上 | 新設 | `(ino: int, plan_id: str) -> str` | メインディレクトリの `st_ino` の 10 進と計画 ID を `\0` でつないだ文字列の SHA-256 の 16 進 64 文字を返す。`st_dev` は含めない |
| `plan_lock` | 同上 | 新設 | `(store_key: str, wait: bool = True) -> ContextManager[bool]` | `plans/<保存キー>.lock` を開いて `fcntl.flock(LOCK_EX)` を取り、取った記述子とその名前のファイルが同じ実体かを確かめる。違えば閉じて開き直す。`wait` が偽なら `LOCK_NB` で取り、取れなければ区間に入らずに偽を返す。区間を出るとき、記録のファイル（`<保存キー>.json`）が無ければ、ロックを持ったままロックのファイルを消してから放す |
| `read_plan_records` | 同上 | 新設 | `(store_key: str) -> tuple[PlanRecord, ...]` | 記録のファイルを確かめて読み、どの記録も `PlanRecord` のすべての項目の形を持ち、`plan_store_key(record.ino, record.plan_id)` が `store_key` と同じことを確かめて返す。ファイルが無ければ空。外れれば `KeyFileError` |
| `write_plan_record` | 同上 | 新設 | `(store_key: str, record: PlanRecord, token: Optional[str]) -> None` | 読んだ記録のうち、`own_record(読んだ記録, record の識別, token)` が選んだ 1 つを `record` で置き換え、選ばれなければ足す。ほかの記録はそのまま残す。`read_plan_records` と同じ確かめを書く前に当て、一時ファイル経由で書く |
| `drop_plan_record` | 同上 | 新設 | `(store_key: str, record: PlanRecord) -> None` | `ino` と `token` が `record` と同じ記録だけを消す。記録が 1 つも残らなければ、ファイルを消し、続けてロックのファイルを消す |
| `plan_records` | 同上 | 新設 | `() -> Iterator[tuple[str, Union[tuple[PlanRecord, ...], KeyFileError]]]` | `plans` のディレクトリを 1 回読み、ファイルごとに保存キーと、`read_plan_records` の結果か読めない理由を返す。片付け（`_sweep_plan_records`）だけが使う |

- `write_plan_record`・`drop_plan_record`
  - 事前条件: 呼び出し元が `plan_lock` の区間の中にいる
  - 副作用: `.local/state/ndf/redmine/plans` を `0700` で作りうる
- `plan_lock`
  - 手順: (1) `plans` の記述子を基準に `<保存キー>.lock` を `O_CREAT | O_NOFOLLOW` で開き、`_check_file` で確かめる。(2) `LOCK_EX` を取る（`wait` が偽なら `LOCK_EX | LOCK_NB`）。(3) `os.fstat(記述子)` と `os.stat(名前, dir_fd=plans, follow_symlinks=False)` の `st_dev`・`st_ino` を比べる。名前が無いか実体が違えば、記述子を閉じて (1) へ戻る
  - 事後条件: 区間の中では、その名前のロックのファイルを持つのは 1 つの処理だけである

`\0` でつなぐのは、詳細設計で決めた。区切りの `\0` は、`st_ino` の 10 進にも計画 ID にも現れない字であるためである。

チェックアウトの識別: 記録は、メインディレクトリの実体で、どのチェックアウトの計画かを見分ける。リポジトリの中の `.ndf/var/checkout-id`（`places.read_checkout_id`・`places.checkout_id`）は、`.ndf/var` を書ける別の利用者が差し替えられるので使わない。メインディレクトリの実体を差し替えるには、その親のディレクトリへの書き込みが要る。

- メインディレクトリは、計画の状態の保存先の基準と同じ主 worktree のルートを `places` から受け取る。計画の開始と耐久ワークフローでは、`command.prepare_checkout_store` が保存先を求める途中で `places.main_dir` が返した値である。レーンの起動の要求元では、管理先の判定（`tracker.redmine_main`）が使った `places.layout_main_dir` の値である。どちらも同じディレクトリを返す。Git の管理ディレクトリ（共通ディレクトリ）の親は使わない。`git init --separate-git-dir` などで管理ディレクトリを別の場所に置くと、その親は主 worktree と別の場所になり、同じ親の下に管理ディレクトリを置いた 2 つのチェックアウトが同じ識別になるためである
- 保存キーには `st_ino` だけを入れ、`st_dev` を入れない。`st_dev` は、btrfs のサブボリュームや overlayfs などで、再起動・再マウント・コンテナの作り直しのたびに変わりうる。保存キーに入れると、同じ場所の同じチェックアウトの記録を読めなくなる
- 1 つの保存キーのファイルは、チェックアウトごとの記録を並べて持つ。別のファイルシステムの別のチェックアウトで `st_ino` と計画 ID がたまたま重なっても、それぞれの記録を別々に持てる
- 記録には `st_dev`・`st_ino`・解決した後のパスを書き、読むときに `checkout_match` で次のように照合する

| 記録と今のメインディレクトリ | 結果 | 扱い |
| --- | --- | --- |
| `st_ino` が同じで、パスと `st_dev` の両方が同じ | `same` | 今のチェックアウトの記録として使う |
| `st_ino` が同じで、パスか `st_dev` の片方だけが違う | `moved` | 記録の `token` が計画の状態の `endpoint_token` と同じときだけ、今のチェックアウトの記録として使う。そのときは、ロックの区間の中で、記録のパスと `st_dev` を今の値に書き直す。同じファイルシステムの中でチェックアウトを移したときと、再マウントで `st_dev` が変わったときに当たる。`token` が一致しなければ、別のチェックアウトの記録と同じく扱う |
| `st_ino` が違う、または `st_ino` が同じでパスと `st_dev` の両方が違う | `other` | 別のチェックアウトの記録として、使わず、上書きせずに残す |

同じ場所に clone し直したときは `st_ino` が変わり、別のチェックアウトとして扱う。移した上に再マウントしたチェックアウトは `other` になり、今のチェックアウトの記録が無いものとして扱う。このときは `--resume` で接続先を指定し直す。前の記録は、下の「記録の回収」で消える。`moved` の記録を `token` で確かめるのは、`st_ino` と計画 ID が重なる別のチェックアウトの記録が、パスか `st_dev` の片方だけで一致することがあるためである。一致の度合いだけで選ぶと、その別のチェックアウトの進行中の記録を書き換えるか消してしまう。`token` は開始ごとの乱数で、計画の状態と記録の両方に同じ値があるのは、その計画を進めているチェックアウトの記録だけである。

最後に使った日: 記録の項目 `seen_at` は、そのチェックアウトが記録を最後に使った日（UTC）である。`_fix_plan_endpoint`・`_plan_endpoint` が、ロックの区間の中で記録を読んで使ったとき、`seen_at` が今日でなければ今日に書き直す。書き直しは計画ごとに 1 日 1 回までである。

記録の回収: 片付け（`_sweep_plan_records`）は、次の 2 つに当たる記録を消す。チェックアウトを消したときに残った記録も、2 つ目の条件で消える。

| 記録 | 消す条件 | 根拠 |
| --- | --- | --- |
| `own_record` が選んだ今のチェックアウトの記録で、`checkout_match` が `same` のもの | 計画の保存先に計画が無いか、計画の状態の `endpoint_token` が記録の `token` と違う | コミットの前に終わった開始の取り残しで、計画と対応しない。`moved` の記録は `token` が一致したときだけ選ばれるので、この行では消えない |
| `own_record` が選ばなかった記録（別のチェックアウトの記録と、`token` が一致しない `moved` の記録） | `seen_at` から保持期間（上限の設定 `redmine.plan-record-retention`、既定 2592000 秒＝30 日）を過ぎており、かつ、記録の `main_dir` が存在しないか、存在するディレクトリの `st_ino` が記録と異なる | 記録のパスにそのチェックアウトが無い。移しただけのチェックアウトは、使えば `moved` として `main_dir` と `seen_at` が書き直されるので、保持期間の間に一度でも使えば消えない。保持期間の中は、パスが無くても消さない |

移したチェックアウトと消したチェックアウトは、元のパスだけでは見分けられない。そこで、移したチェックアウトは使われれば記録が書き直されることを根拠にし、保持期間のあいだ使われずに元のパスにも無い記録を、消したチェックアウトの記録とみなす。移したまま保持期間を超えて使わなかった計画は記録を失うが、`--resume` で接続先を指定し直せば続けられる。記録の本文は `0600` で守り、保持期間を過ぎれば消える。

片付けを打つ時点と費用: 片付けは、`ndf lanes start` の初めに、前の片付けから間隔（上限の設定 `redmine.plan-record-sweep`、既定 86400 秒）が過ぎていたときだけ打つ。前の片付けの時刻は `plans/.swept` の更新時刻で持つ。通常の開始で増えるのは、このファイルの `stat` の 1 回だけである。間隔が過ぎていたら、片付け全体の錠（`plans/.sweep.lock`）を `LOCK_EX | LOCK_NB` で取る。取れなければ、ほかの開始が片付けているので、待たずに片付けを飛ばす。取れたら、`.swept` の更新時刻を読み直し、間隔が過ぎていなければ（ほかの開始が直前に片付け終えた）何もせずに錠を放す。同じ時刻に N 件の開始が重なっても、全体を読むのは 1 件だけである。片付けを打つ回は、`plans` のディレクトリを 1 回読み、記録のファイルの数だけ小さな JSON を読み、終えたら `.swept` の更新時刻を今にする。プロセスは起動しない。ファイルごとのロックは `plan_lock(wait=False)` で取り、ほかの処理が持っているファイルは待たずに次の回へ回す。記録のファイル（`.json`）の無いロックのファイル（`.lock`）も、`plan_lock(wait=False)` で取れたら消す。開始する計画そのものの記録は、`_fix_plan_endpoint` が待つロックの下で扱うので、片付けは触れない。

ロックのファイルの回収: `plan_lock` は、記録の無い計画の照会や、接続先が無くて断られた開始でも、ロックのファイルを作る。そこで、`plan_lock` は区間を出るときに記録のファイルが無ければ、ロックを持ったままロックのファイルを消してから放す。待っていた処理は、ロックを取った後の実体の確かめで取り直すので、`drop_plan_record` がロックのファイルを消すときと同じく、区間に入る処理は 1 つに保たれる。強制終了で消しそびれたロックのファイルは、上の片付けが消す。

| 案 | 開始 1 回の費用 | 消したチェックアウトの記録 | 採否 |
| --- | --- | --- | --- |
| 開始のたびに `plans` の全体を読む | ディレクトリを 1 回読み、記録の数だけ JSON を読む | 消せる | 採らない。記録の数に比例する費用が、開始のたびに掛かる |
| 今のチェックアウトの記録だけを索引で選んで読む | 索引の読み書き | 今のチェックアウトの記録しか見ないので、消したチェックアウトの記録を消せない | 採らない |
| 間隔を空けて全体を読む | `stat` の 1 回（間隔ごとに 1 回だけ全体を読む） | 消せる | 採る |

ロックを保持したまま `drop_plan_record` がロックのファイルを消すと、同じ実体のロックを待っていた処理は、消えた実体のロックを得る。続いて名前から新しく作った処理は、別の実体のロックを得る。そのままでは 2 つの処理が同時に区間へ入る。そこで、`plan_lock` はロックを取った後に、名前が今も同じ実体を指すかを確かめ、違えば取り直す。消えた実体のロックを得た処理は、名前が無いか別の実体を指すので取り直し、新しい実体のロックの順番に並ぶ。こうすれば、役目を終えたロックのファイルを片付けても、区間に入る処理は 1 つに保たれる。ロックのファイルは中身を持たないので、記録だけを消してロックのファイルを残す案もある。その案では、終わった計画の数だけ空のファイルが残るので採らない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_plan_records` | `KeyFileError` | 階層かファイルが確かめに外れる、JSON が壊れている、項目が欠けているか形が違う、保存キーが記録の項目から求めた値と違う、接続先が `endpoint_problem` に外れる | `open_private`・`_check_file`・読み取り | 呼び出し元へ返す | 外れたパスと条件と直すコマンド | 直して打ち直せる |
| `write_plan_record` | `KeyFileError`・`OSError` | 書く記録の形が違う、確かめに外れる、一時ファイルの ACL、`os.replace` の失敗 | 同上 | 呼び出し元へ返す | 同上 | 一時ファイルを消す |
| `plan_lock` | `KeyFileError` | ロックのファイルが確かめに外れる | `_check_file` | 呼び出し元へ返す | 同上 | — |
| `checkout_ident` | `OSError` | メインディレクトリを開けない | `os.open` | 呼び出し元へ返す | パスと原因 | 直して打ち直せる |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 記録の本文 | JSON | `.local/state/ndf/redmine/plans/<保存キー>.json` | `{"records": [<PlanRecord の項目>, ...]}` |
| `PlanRecord` | 型（`NamedTuple`） | `plugins/ndf/src/ndf/adapters/redmine_key.py` | `endpoint: str`（そろえた形）・`plan_id: str`・`plan_name: str`・`dev: int`・`ino: int`・`main_dir: str`（解決した後のパス）・`token: str`（`uuid4().hex`。計画の状態の `endpoint_token` と対応づける）・`seen_at: str`（最後に使った日。UTC の `YYYY-MM-DD`） |
| `CheckoutIdent` | 型（`NamedTuple`） | 同上 | `main_dir: str`・`dev: int`・`ino: int` |
| `Match` | 型（`StrEnum`） | 同上 | `same`・`moved`・`other` |
| `redmine.plan-record-retention` | 上限の設定 | `plugins/ndf/contracts/limits/redmine.plan-record-retention.json`。今の `limits.schema.json` と `limits.Policy` にある `seconds` で宣言し、`limits.value("redmine.plan-record-retention", "seconds")` で読む。スキーマと読み手は変えない | 2592000（30 日） |
| `redmine.plan-record-sweep` | 上限の設定 | `plugins/ndf/contracts/limits/redmine.plan-record-sweep.json`。同じく `seconds` で宣言し、`limits.value("redmine.plan-record-sweep", "seconds")` で読む | 86400（24 時間） |

書き込みと読み込みと片付けは、どれも `PlanRecord` の同じ形を確かめる。保存キーは SHA-256 なので、保存キーから計画 ID やチェックアウトは復元できない。そのため、片付けと照合に要る項目はすべて記録に書く。`PlanRecord.endpoint` は、トークンを含みうるベースパスを持つ秘密になりうる。そのため、記録の本文と `PlanRecord` の全体を、表示・ログ・結果の JSON・例外の文に出さない。出すのは、`endpoint_shown` の表示用の形と、`plan_name`・`main_dir`・`seen_at` だけである。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ計画への 2 つの `ndf lanes start` | 計画の接続先の記録と計画の状態 | `plan_lock` の区間の中で、記録の書き込みと計画の状態の変更を行う | 記録と計画の対応は「計画の開始と再開と耐久ワークフローの起動」の「記録と計画の対応」で決める |
| 片付けと、別の計画の開始・再開・耐久ワークフロー | 記録とロックのファイル | 片付けは `plan_lock(wait=False)` で取れたファイルだけを扱う | 取れなかったファイルは次の片付けで扱う。開始する側は片付けを待たない |
| 片付けと、同じ保存キーのファイルを使う処理 | 同上 | 片付けが先に取れば、区間の中で記録とロックのファイルを消す | 待っていた処理は、ロックを取った後に実体の違いに気づいて取り直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `plan_lock` | `progress/plan/keep.py` の `hold_lock`、`identity.lock_held` | `grep -rn "def hold_lock\|flock" plugins/ndf/src/ndf/progress/plan` | 使えない。ロックのファイルをリポジトリの中の記録のディレクトリに置き、本人だけの確かめを持たない |
| `plan_store_key` | `values.text_digest` | `grep -rn "def text_digest" plugins/ndf/src/ndf` | 使う |
| `checkout_ident` | `core/places.py` の `read_checkout_id`・`checkout_id` | `grep -rn "def read_checkout_id\|def checkout_id" plugins/ndf/src/ndf` | 使わない。リポジトリの中の `.ndf/var/checkout-id` を読むので、差し替えられる |
| `read_plan_records`・`write_plan_record`・`drop_plan_record` | `progress/plan/keep.py` の `save_start`・`read_start` | `grep -rn "def save_start\|def read_start" plugins/ndf/src/ndf` | 使えない。リポジトリの中の `start.json` を書く（決定 5 の採らなかった案） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `plan_store_key` | 同じ組で同じ値 | 同じ計画 ID と違う `st_ino` で違う値 | — |
| `checkout_ident`・`checkout_match`・`own_record` | 同じメインディレクトリで `same` | 差し替えた `os.fstat` で `st_dev` だけを変えると `moved`。同じ `st_ino` のディレクトリを別のパスへ移すと `moved`。`.ndf/var/checkout-id` を書き換えても結果が変わらない。同じ保存キーに別のチェックアウトの記録（`other`）があっても、今のチェックアウトの記録を選ぶ。`moved` の記録が 2 つあっても、`token` が計画の `endpoint_token` と同じ 1 つだけを選ぶ | 別のディレクトリで `other`。`st_ino` が同じでパスと `st_dev` の両方が違うと `other`。`token` が一致しない `moved` の記録を選ばず、`write_plan_record` がその記録を書き換えず、片付けが保持期間の中で消さない |
| `read_plan_records`・`write_plan_record` | 書いた `PlanRecord` をそのまま読む。ファイルが `0600` | 無ければ空。同じ保存キーに 2 つのチェックアウトの記録を書くと両方が残り、片方を書き直してももう一方が変わらない | グループに読める・持ち主が違う・ACL・階層がリンクの各場合に値を使わない。項目の欠けた記録、保存キーと項目が合わない記録を読まない。項目の欠けた `PlanRecord` を書かない |
| `plan_lock` | ロックを取った後に実体を比べ、同じなら区間に入る | 差し替えた `os.stat` が 1 回目に別の実体（または `FileNotFoundError`）を返すと、記述子を閉じて開き直し、2 回目で区間に入る。`wait=False` で差し替えた `fcntl.flock` が `BlockingIOError` を出すと、区間に入らずに偽を返す | ロックのファイルが確かめに外れると止まる |
| `drop_plan_record` | 指定した記録だけが消え、ほかのチェックアウトの記録が残る | 最後の記録を消すと、ファイルとロックのファイルが消える | — |

`plan_lock` のテストは、実際のロックの待ちと子プロセスを使わない。`fcntl.flock` と `os.stat` を差し替え、同じプロセスの中で、取る順序と、実体が違ったときに取り直す分岐を確かめる。

## 計画の開始と再開と耐久ワークフローの起動

満たす決定: 決定 5・8、受け入れ条件 2・3・12

分け方の理由: 開始の前処理（`_fix_plan_endpoint`）を `_dispatch` から呼ぶ。接続先は、計画の状態を変えるトランザクション（`COMMANDS[a.action]`）と同じロックの区間で決める。有効な記録が無いときだけ、トランザクションの前に記録を書く。記録が有効かは、記録の `token` と、同じトランザクションで計画の状態に書く `endpoint_token` が一致するかで決める（下の「記録と計画の対応」）。記録と計画の状態を同じロックの下で読んで有効かを判定する処理（`plan_endpoint`）は、耐久ワークフローとレーンの起動の要求元が共有するので、`progress/plan/endpoint.py` に置く。`_cmd_run` は入口で記録を読むだけにし、`run.advance` には触れない。見守りプロセスを起動する前の確かめ（`_keeper_allowed`）は、見守りプロセスを起動するすべての経路が通る 1 つの関数に置く。記録を消す処理（`_drop_finished_endpoint`）は、接続先を最後に使う処理が終わった後に呼ぶ。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `plan_endpoint` | `plugins/ndf/src/ndf/progress/plan/endpoint.py` | 新設 | `(store_url: str, store_root: Path, checkout: CheckoutIdent, plan_id: str) -> PlanEndpointState` | 保存キーを `plan_store_key(checkout.ino, plan_id)` で求め、`plan_lock` の下で記録と、計画 ID の計画の状態の `endpoint_token` を読む。`own_record` で今のチェックアウトの記録を選び、その `token` が `endpoint_token` と一致すれば「ある」を返す。一致しないか記録が無ければ「無い」、読めなければ「読めない」を返す。「ある」のとき、`moved` の書き直しと `seen_at` の書き直しを区間の中で行う |
| `_fix_plan_endpoint` | `plugins/ndf/src/ndf/progress/plan/cli.py` | 新設 | `(a: argparse.Namespace, where: run.Where) -> ContextManager[None]` | Redmine のリポジトリなら、`plan_lock` を取り、下の「記録と計画の対応」で記録を読み分け、設計書の決定 5 の表のとおり接続先を決める。有効な記録が無ければ、新しい `token` を持つ記録をトランザクションの前に書く。有効な記録があれば、その接続先と `token` を使い、記録を書かない。どちらの場合も、使う `token` を `a.endpoint_token` に置く。区間が例外で終わったときの扱いは下の「例外で終わったとき」。ほかの管理先では何もしない |
| `_dispatch` | 同上 | 変更 | シグネチャは変えない | `start` のとき、トランザクションを `_fix_plan_endpoint` の区間の中で行う |
| `_cmd_create` | 同上 | 変更 | シグネチャは変えない | `a.endpoint_token` があれば、計画ファイルを渡す経路（`start_from`）と `--resume` の経路（`resume_plan`）のどちらでも、計画の ID が決まった後に、同じトランザクションの中で `set_endpoint_token` を呼ぶ。`start_from`・`resume_plan` が断って例外を出したときは呼ばれない |
| `set_endpoint_token` | `plugins/ndf/src/ndf/progress/plan/__init__.py` | 新設 | `(conn: sa.Connection, pid: str, token: str) -> None` | 計画の状態の項目 `endpoint_token` に `token` を書く。呼び出し元のトランザクションの中で書き、自分ではコミットしない |
| `_plan_endpoint` | `plugins/ndf/src/ndf/progress/plan/cli.py` | 新設 | `(where: run.Where, plan: str) -> PlanEndpointState` | `where` の保存先・`where.checkout`・`plan_id(where.repo, plan)` で `plan_endpoint` を呼ぶ |
| `_keeper_allowed` | 同上 | 新設 | `(where: run.Where, plan: str) -> Optional[str]` | Redmine の計画で `_plan_endpoint` が「ある」でなければ、見守りプロセスを起動しない理由（下の案内の文）を返す。ほかの管理先と「ある」なら `None` |
| `_cmd_run` | 同上 | 変更 | シグネチャは変えない | Redmine の計画なら、最初に `_plan_endpoint` を呼ぶ。「ある」なら `os.environ["REDMINE_URL"]` をその値で置き換えて続ける。「無い」か「読めない」なら、耐久ワークフローを起動せずに `result.stopped(TOOL, "work_stopped", <案内>, metrics={"outcome": "endpoint_unrecorded"})` を返す |
| `_ensure_keeper`・`_cmd_wait` | 同上 | 変更 | シグネチャは変えない | `keep.ensure` に、起動の直前に打つ確かめとして `_keeper_allowed` を渡す。`keep.ensure` は、見守りプロセスが動いている（`up`）か計画が動いていない（`idle`）ときは呼ばず、起動し直すと決めた後、`detach` の直前にだけ呼ぶ。理由が返れば見守りプロセスを起動せずに理由を `warnings` へ足す。`_cmd_wait` は、このとき `wait.report` に見守りプロセスの不在の定型の警告（`KEEPER_DOWN` の `--resume` の案内）を出させず、`_keeper_allowed` の理由だけを出す。`_ensure_keeper` は、計画が終わっていれば `_drop_finished_endpoint` も呼ぶ |
| `_drop_finished_endpoint` | 同上 | 新設 | `(where: run.Where, plan: str) -> None` | `plan_lock` の下で記録と計画の状態を読み、`own_record` が選んだ今のチェックアウトの記録があり、その `token` が計画の `endpoint_token` と同じで、下の「記録を消す時点」に当たるときだけ、その記録を `drop_plan_record` で消す。同じ保存キーの別のチェックアウトの記録には触れない |
| `_sweep_plan_records` | 同上 | 新設 | `(where: run.Where, starting: str) -> int` | `ndf lanes start` の初めに呼ぶ。「計画の接続先の記録」の「片付けを打つ時点と費用」の間隔が過ぎていたときだけ、`plan_records` で読んだ記録のうち「記録の回収」の表に当たるものを、`plan_lock(wait=False)` で取れたファイルの区間の中で確かめ直して消す。開始する計画の保存キー（`starting`）のファイルと、読めないファイルは扱わない |
| `_cmd_status` | `plugins/ndf/src/ndf/progress/plan/cli.py` | 変更 | シグネチャは変えない | Redmine の計画なら、計画の状態の `endpoint_token` の先頭 8 文字を `metrics.endpoint_token` に出す。`token` は開始ごとの乱数で秘密を含まず、壊れた記録を直すときに、どの記録がこの計画のものかを照らすために使う |
| `keep.ensure` | `plugins/ndf/src/ndf/progress/plan/keep.py` | 変更 | 引数 `allowed: Optional[Callable[[], Optional[str]]] = None` を足す | 見守りプロセスを起動し直すと決めた後、`detach` の直前に `allowed` を呼ぶ。理由が返れば起動せずに、状態の語 `blocked` とその理由を返す。`--resume` の定型の警告は返さない。見守りプロセスが動いている間は呼ばないので、`ndf lanes wait` の 5 秒ごとの見回りで、記録と DB の読み取りは増えない |
| `keep.run` の結果の分類 | `plugins/ndf/src/ndf/progress/plan/keep.py` | 変更 | シグネチャは変えない | `_read_outcome` が読む `metrics.outcome` が `endpoint_unrecorded` なら、起動し直さずに見守りを終える |

- `_fix_plan_endpoint`
  - 事前条件: `start` の引数の確かめ（`_check_start`）を通っている
  - 事後条件: 区間を正常に出たとき、今のチェックアウトの有効な記録があり、計画の状態の変更と、記録と同じ `endpoint_token` もコミットしている
  - 副作用: 記録とロックのファイルを書く

例外で終わったとき: 区間の中で例外が出ても、コミットが終わったかは例外の種類だけでは分からない。コミットの処理そのものが例外を出すことがあるためである。そこで、`_fix_plan_endpoint` は、この呼び出しが記録を書いた場合だけ、ロックを持ったまま新しい接続で計画の状態の `endpoint_token` を読み直し、次のように扱う。どの場合も元の例外をそのまま返す。

| 読み直した `endpoint_token` | 意味 | 記録 |
| --- | --- | --- |
| この呼び出しの `token` と同じ | コミットが終わっていた | 残す |
| 違う、または計画が無い | ロールバックが確かめられた | この呼び出しが書いた記録を消す |
| 読めない | コミットの結果が分からない | 残す。有効かは次に読む処理が `endpoint_token` との照合で決める |

耐久ワークフローの止まり方を見守りプロセスへ伝える項目は、結果 JSON の `metrics.outcome` の 1 つに決める。停止理由（`cause.kind`）は、宣言済みの `work_stopped` を使い、新しい停止理由を宣言しない。今の `keep._read_outcome` は `metrics.outcome` だけを読むので、書く側と読む側がこの項目でそろう。

計画の保存キーは、チェックアウトの識別の `st_ino` と `plan_id(where.repo, 計画の名前)` から作る（「計画の接続先の記録」の `plan_store_key`）。計画の名前は、`--resume` なら引数、計画のファイルなら `read_inputs` で読んだ `name` である。`_check_start` の後に読み、`a` に置いて `_cmd_create` と共有する。

チェックアウトの識別は、「計画の接続先の記録」の「チェックアウトの識別」のとおりに求めて照合する。`run.Where` に項目 `main_dir`（主 worktree のルート）と `checkout`（`CheckoutIdent`）を足し、`_where` で 1 度だけ求める。`main_dir` は、`command.prepare_checkout_store` が状態の保存先を求める途中で `places.main_dir` から得た値を返すように変えて受け取り、git を打ち足さない。Git の管理ディレクトリの親からは求めない。

記録と計画の対応: 有効な記録が無い場合は、計画の状態を変えるトランザクションの前に、新しい `token` を持つ記録を書く。有効な記録があれば、その接続先と `token` を使い、記録を書き直さない。どちらの場合も、使う `token` を、`_cmd_create` が計画を作るか始めるのと同じトランザクションで計画の状態の `endpoint_token` に書く。計画ファイルを渡す開始も `--resume` も `_cmd_create` を通るので、どちらの経路でも書く。記録が有効なのは、記録の `token` と計画の状態の `endpoint_token` が一致するときだけである。そのため、コミットした開始の記録だけが有効になり、コミットの前に終わった開始と、トランザクションの中で断られた開始の記録は有効にならない。コミットの後に書く処理が無いので、コミットの直後に中断しても、再開に使った接続先は有効な記録として残り、見守りプロセスはそのまま起動できる。設計のレビューの前の版の案では、既存の計画に初めて書く記録をコミットの後に書いていた。その案では、コミットの直後の中断で、再開済みの計画に記録が無くなり、利用者が `--resume` と接続先を打ち直す必要があった。

| 開始の前の状態 | 使う接続先 | 書くもの |
| --- | --- | --- |
| 今のチェックアウトの有効な記録がある（記録の `token` が計画の `endpoint_token` と同じ） | 記録の値 | 記録は書き直さない（`moved` のときのパスと `st_dev`、`seen_at` を除く）。同じ `token` を計画の状態に書く |
| 計画が無い（新しい計画） | シェルの値 | 新しい `token` を持つ記録をトランザクションの前に書き、同じ `token` を計画の状態に書く |
| 計画があり、今のチェックアウトの有効な記録が無い（この変更より前に始めた計画、片付けた計画、前の開始がコミットの前に終わった計画） | シェルの値 | 同上。今のチェックアウトの有効でない記録は書き直す |
| 同じ保存キーに別のチェックアウトの記録（`other`）だけがある | シェルの値 | 上と同じ。別のチェックアウトの記録はそのまま残す |
| 今のチェックアウトの有効な記録が無く、計画の状態に `endpoint_token` があり、計画の状態の保存先を別のチェックアウトと共有している（`NDF_PROGRESS_DB` がある） | — | 書かずに止まる。`--replace-endpoint` を付けたときだけ、上の行と同じく書く（下の「計画の状態の DB を共有するとき」） |


計画の状態の DB を共有するとき: `NDF_PROGRESS_DB` で複数のチェックアウトが同じ DB を使うと、同じリポジトリと計画の名前の計画は同じ計画 ID を持ち、計画の状態の `endpoint_token` は DB に 1 つだけある。一方、接続先の記録とロックは、チェックアウトごとに別の保存キーで持つ。そのままでは、別のチェックアウトからの `--resume` が新しい `token` を書き、先に進めていたチェックアウトの記録が無効になり、その見守りプロセスは次の起動で接続先を復元できない。そこで、計画の状態に `endpoint_token` があるのに今のチェックアウトに有効な記録が無いとき、DB を共有していれば（`NDF_PROGRESS_DB` がある）、`_fix_plan_endpoint` は記録も計画の状態も変えずに止まる。案内は「この計画の接続先は、同じ DB を使う別のチェックアウトが記録している。そのチェックアウトで再開する。このチェックアウトへ移すなら `--replace-endpoint` を付けて打ち直す（移すと、元のチェックアウトの見守りプロセスとレーンは、次の起動で接続先を記録していないとして止まる）」である。`--replace-endpoint` は `ndf lanes start` の新しい引数で、付けたときだけ新しい `token` で上書きする。DB を共有しない既定の保存先（チェックアウトの SQLite）では、計画の状態はそのチェックアウトにしか無いので、有効な記録が無ければ今のとおり新しい `token` で書く。

今の `start_from` は、同じ名前の計画に別の計画のファイルを渡すとトランザクションの中で断る。`resume_plan` は、計画が無ければ断る。断られた開始では `set_endpoint_token` が呼ばれないので、その開始が書いた記録は有効にならず、次の見守りプロセスはその接続先を使わない。

障害が起きた時点ごとの結果は次のとおりである。

| 障害の時点 | 残る状態 | 次の `ndf lanes start` と見守りプロセス |
| --- | --- | --- |
| 記録を書く前（書き込みの失敗を含む） | 記録も計画の状態も変わらない | 前と同じに決める |
| 記録を書いた後、ロールバックが確かめられた例外 | `_fix_plan_endpoint` が自分の書いた記録を消す | 前と同じに決める |
| 記録を書いた後、コミットの結果が分からない例外 | 記録が残る | `endpoint_token` と一致すれば有効な記録として使い、違えば有効でない記録として決め直す |
| 記録を書いた後、コミットの前の強制終了 | 記録はあるが、`token` が計画の `endpoint_token` と違う（新しい計画なら計画が無い） | 有効でない記録として決め直し、書き直す。片付けも消す。見守りプロセスは起動しない |
| コミットの後（例外か強制終了を含む） | 記録と計画の `endpoint_token` が一致する | 記録の値を使う。見守りプロセスは記録の値で起動する |

`PlanEndpointState` は `plan_endpoint` の結果の型（`NamedTuple`）で、`endpoint: Optional[str]`（「ある」のときの接続先）と `refusal: Optional[Refusal]`（「読めない」のときの理由）を持つ。どちらも `None` なら「無い」である。

記録を消す時点: 接続先を最後に使うのは、耐久ワークフローが計画の終わりを処理し終えたときである。中止は `progress/plan/cli.py` の `_cmd_stop` が `stop_plan` で状態を変えるが、その時点では実行中のレーンが残り、耐久ワークフローが後から中止をレーンへ届ける。届けるためにレーンを起動し直すことがあり、そのときも接続先が要る。そのため、状態を変えた時点では消さない。どの経路も、消すのは今のチェックアウトの記録で、`token` が計画の `endpoint_token` と同じものだけである。

| 計画の終わり方 | 記録を消す所 | 条件 |
| --- | --- | --- |
| 完了 | `_cmd_run` の終わり（`run.advance` が返った後）の `_drop_finished_endpoint` | 計画が完了の状態で、耐久ワークフローが正常に終わった |
| 中止 | 同上 | 計画が中止の状態で、耐久ワークフローが中止をすべてのレーンへ届け終えて正常に終わった。`cancel_failed` で終わったときは、`ndf lanes run` の打ち直しで使うので消さない |
| 見守りプロセスが止まっている間に終わった計画 | 後で打たれた `ndf lanes` のコマンドの `_ensure_keeper` の `_drop_finished_endpoint` | 計画が完了か中止の状態で、計画のレーンの行がすべて終わりの状態（`lane.DONE_STATES`）にあり、見守りプロセスが動いていない |
| コミットの前に終わった開始（取り残し）と、消したチェックアウトの記録 | `ndf lanes start` の `_sweep_plan_records` | 「計画の接続先の記録」の「記録の回収」の表 |

計画ごとの記録のディレクトリ（`.ndf/parallel/<計画>/`。計画の接続先の記録とは別）を片付けるコマンドは、設計書の「設計の結果」で「計画の片付け」とだけ書かれている。今のコードでは場所を確かめられなかった（`grep -rn "record_dir(" plugins/ndf/src/ndf` で、`.ndf/parallel/<計画>/` を消す処理は見つからない）。そのため、片付けのコマンドには頼らず、上の表の 4 つの経路で消す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_fix_plan_endpoint` | 有効な記録が無く、`REDMINE_URL` が無い・形に合わない・設定の `url` と違う | 利用者の環境 | 関数の中 | 止める（`model.Refused`） | 入力元と条件の名前、表示用の形。`stopped` | 記録も計画の状態も変えない。直して打ち直せる |
| `_fix_plan_endpoint` | 有効な記録があり、`REDMINE_URL` が記録と違う | 別の接続先のシェル | 関数の中 | 止める | 両方の表示用の形と「別の計画として始める」案内 | 同上 |
| `_fix_plan_endpoint` | 別のチェックアウトが接続先を記録している | 共有の DB の計画に `endpoint_token` があり、今のチェックアウトに有効な記録が無く、`--replace-endpoint` が無い | 関数の中 | 止める | 上の「計画の状態の DB を共有するとき」の案内。`stopped` | 記録も計画の状態も変えない。そのチェックアウトで再開するか、`--replace-endpoint` を付けて打ち直せる |
| `_fix_plan_endpoint` | `KeyFileError` | 保存先の階層か記録が確かめに外れる | `open_private`・`read_plan_records` | 止める。記録を消しも上書きもしない | 下の「読めない記録の直し方」の原因ごとの案内 | 計画の状態を変える前に止まる |
| `_fix_plan_endpoint` | 区間の中の例外 | 計画の状態の変更かコミットの失敗 | 区間の `except` | 上の「例外で終わったとき」のとおり、読み直した `endpoint_token` で記録を残すか消すかを決め、例外をそのまま返す | 元の例外の文 | 前からの有効な記録は書き直していないので残る |
| `_cmd_run` | 記録が無い | この変更より前に始めた計画、片付けた計画、開始がコミットの前に終わった計画（記録の `token` が計画の `endpoint_token` と違う） | 関数の先頭 | 耐久ワークフローを起動せずに止まる。環境変数のキーがあっても同じ | 「この計画は接続先を記録していない。接続先を、下の「接続先の渡し方」のとおり環境変数 `REDMINE_URL` に設定してから `ndf lanes start --resume <計画>` を打つ」。`stopped`（`cause.kind` は `work_stopped`、`metrics.outcome` は `endpoint_unrecorded`） | `--resume` が記録を書いた後、同じ `ndf lanes start` の `_detach_keep` が見守りプロセスを起動する。利用者が `run` を打ち直す必要は無い |
| `_cmd_run` | 記録が読めない | 記録の権限・ACL・JSON の破損 | 関数の先頭 | 同上 | `--resume` は案内しない。下の「読めない記録の直し方」の原因ごとの案内。`stopped`（同上） | 直した後に `ndf lanes run` か、次の `ndf lanes` のコマンドで見守りプロセスが起動する |
| `_ensure_keeper`・`_cmd_wait` | 同上 | 同上 | `_keeper_allowed` | 見守りプロセスを起動しない | 同じ案内を `warnings` に足す | 同上 |

記録の欠落と読み取りの拒否は、キーの有無より先に、Redmine を使う入口（耐久ワークフローの起動とレーンの起動）で止める。`held_key` は環境変数のキーを使いうるし、`no_key_reason` は計画の記録の理由を知らない。キーを読む所まで進めると、利用者にはキーの再登録か `REDMINE_URL` の不足が案内され、計画の記録を直せば続くことが伝わらないためである。

接続先の渡し方: 接続先の URL はベースパスにトークンを含みうるので、案内では URL をコマンドの行に書かせない。`REDMINE_URL=<接続先> ndf …` の形で打つと、シェルの履歴に URL が残るためである。案内は、環境変数の名前 `REDMINE_URL` と、履歴に残さずに設定する手順（`read -rs REDMINE_URL && export REDMINE_URL` を打ち、URL を貼り付けて Enter を押す）を示し、その後に打つコマンドを `ndf lanes start --resume <計画>` のように URL を含まない形で示す。

読めない記録の直し方: 記録が保護の条件に外れたときは、開始の側も同じ確かめで止まる。そのため、`--resume` を案内しても直らない。原因ごとに次のように案内し、どの場合も記録を NDF が消したり上書きしたりしない。案内の文に、記録の本文と接続先の URL は出さない（「計画の接続先の記録」の「内部のデータと定数」）。

| 原因 | 案内 | 直した後 |
| --- | --- | --- |
| 権限が広い・持ち主が違う | 外れたパスと条件と直すコマンド（例: `chmod 600 <記録のパス>`） | 同じ記録をそのまま使う |
| ACL がある・確かめられない | ACL の用途を確かめてから外すよう案内する（外すコマンドは出さない） | 同じ記録をそのまま使う |
| JSON が壊れている・項目が欠けている・接続先が形に合わない | 記録のパスを示し、エディタで壊れた記録だけを `PlanRecord` の形に直すよう案内する。同じファイルのほかの記録は、別のチェックアウトの進行中の計画の記録でありうるので、消さずに残すよう添える。どの記録が今のチェックアウトのものかは、記録の `main_dir`・`seen_at` と、計画の状態の `endpoint_token` を出す `ndf lanes status <計画>` の値（`endpoint_token` の先頭 8 文字）を記録の `token` と照らして確かめるよう案内する。直せないときだけ、ファイルを本人だけが読める別の名前へ移すよう案内する。そのときは、(1) 移したファイルはトークンを含みうる接続先の URL を持つので本人だけが読める場所に置くこと、(2) 移したファイルは NDF の片付けの対象から外れるので、復旧した後に利用者が消すこと、(3) 同じファイルにあった別のチェックアウトの計画も、それぞれのチェックアウトで `--resume` を打ち直す必要があること、を添える。そのうえで、「接続先の渡し方」のとおり `REDMINE_URL` を設定し、`ndf lanes start --resume <計画>` を打つよう案内する | 直した記録か、`--resume` で書き直した記録を使う |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_fix_plan_endpoint` | 管理先が Redmine でない | 何もしない。`REDMINE_URL` を記録しない |
| `_fix_plan_endpoint` | 有効な記録が無い（計画の有無によらない）・`REDMINE_URL` が確かめを通る | シェルの値と新しい `token` をトランザクションの前に書き、`_cmd_create` が同じ `token` を計画の状態に書く |
| `_fix_plan_endpoint` | 有効な記録がある・`REDMINE_URL` 無し | 記録の値と `token` で進む。記録は書かない |
| `_fix_plan_endpoint` | 有効な記録がある・`REDMINE_URL` が同じ形 | 同上 |
| `_fix_plan_endpoint` | 有効な記録がある・`REDMINE_URL` が違う形 | 止まる |
| `_fix_plan_endpoint` | 記録が読めない | 止まる（記録を変えない） |
| `_cmd_run`・`_keeper_allowed` | `_plan_endpoint` が「ある」 | 記録の値で続ける |
| `_cmd_run`・`_keeper_allowed` | `_plan_endpoint` が「無い」か「読めない」 | 耐久ワークフローも見守りプロセスも起動しない |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `ndf lanes start` と、見守りプロセスの起動し直し・別の `ndf lanes` コマンドの `_ensure_keeper`・`ndf lanes wait`・前景の `ndf lanes run` | 記録 | `_cmd_run` と `_keeper_allowed` も `plan_endpoint` で `plan_lock` を取ってから読む。`start` が書いている途中の記録は読まない | `start` が先なら記録の値で起動する。`_cmd_run` が先で記録が無ければ、耐久ワークフローを起動せずに止まり、見守りプロセスも終わる。後から `start --resume` が記録を書いた後、同じ `ndf lanes start` の `_detach_keep` が見守りプロセスを起動するので、利用者は再開を打ち直さない |
| 耐久ワークフローの終わりと、別の `_ensure_keeper` | 記録 | どちらも `_drop_finished_endpoint` で `plan_lock` を取る | 先に消した側の後は、もう一方が記録の無いことを確かめて何もしない |
| `_sweep_plan_records` と、別の計画の開始・耐久ワークフロー | 記録 | 片付けは `plan_lock(wait=False)` で取れたファイルだけを扱う | 取れなかったファイルは次の片付けで扱う。開始は、開始する計画と関係の無いロックを待たない |
| `_sweep_plan_records` と、同じ計画の開始 | 記録 | 片付けは開始する計画の保存キーのファイルを扱わない。ほかのプロセスの開始とは、`plan_lock` の区間の中で記録が有効でないことを確かめ直す | 開始が先にコミットすれば `endpoint_token` が一致するので消さない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_fix_plan_endpoint` | 新しい計画で、コミットの後に記録があり、記録の `token` と計画の `endpoint_token` が同じ。記録の無い既存の計画を `--resume` で再開すると、`resume_plan` の経路でも計画の状態に `endpoint_token` が書かれ、`_plan_endpoint` が「ある」を返す | 有効な記録のある再開で、記録のファイルが書き直されない（`seen_at` が今日なら更新時刻も変わらない）。新しい計画で、記録だけがあり計画が無い状態から、別の `REDMINE_URL` で決め直す（コミットの前の強制終了）。既存の計画に記録の無い状態で、差し替えたトランザクションがコミットの前に例外を出すと記録が残らない。差し替えたコミットが、計画の状態を書いた後に例外を出すと、記録が有効のまま残り、`_plan_endpoint` が「ある」を返す。読み直しの接続を失敗させると記録が残る。同じ名前の計画に別の計画のファイルを渡した開始が断られると、記録が有効にならない。同じ計画のファイルを渡した `start` も、記録があれば再開として扱う | 並べた 2 つの `start` の後の側が違う接続先で止まる。記録の書き込みの失敗で、計画の状態が変わらない（新しい計画）。記録が読めないと、記録を変えずに原因ごとの案内で止まる。GitHub Issues のリポジトリで記録しない |
| 保存キーとチェックアウトの識別 | 同じメインディレクトリと計画 ID で同じ値 | 同じ計画 ID と別のメインディレクトリで別の値。差し替えた `os.fstat` で `st_dev` だけを変えても同じ保存キーで記録を読み、記録の `dev` が書き直される。`--separate-git-dir` で管理ディレクトリを同じ親の下に置いた 2 つのチェックアウトで、保存キーが別になる。同じ保存キーに別のチェックアウトの記録があっても、計画を始められ、両方の記録が残る | `.ndf/var/checkout-id` を書き換えても保存キーが変わらない |
| `_cmd_run` | 別の `REDMINE_URL` のシェルから打っても記録の値を使う | 計画が完了で正常に終わると記録が消え、`cancel_failed` では残る | 記録が無いと、環境変数のキーがあっても耐久ワークフローを起動せず、結果 JSON の `metrics.outcome` が `endpoint_unrecorded` で案内に `--resume` がある。案内の文に `REDMINE_URL=` の形のコマンドが無い。記録が読めないと、案内に `--resume` が無く原因ごとの直し方がある |
| `keep.run` | — | — | 差し替えた耐久ワークフローの出力に、`_cmd_run` が実際に返す結果 JSON を流すと、`_read_outcome` が `endpoint_unrecorded` を読み、起動し直さずに見守りを終える |
| `_ensure_keeper`・`_cmd_wait` | 記録があれば今のとおり見守りプロセスを起動する。見守りプロセスが動いている間は、差し替えた `_keeper_allowed`・`plan_lock` が呼ばれない | 見守りプロセスが動かず、終わった計画のレーンの行がすべて終わりの状態なら記録を消す（`_ensure_keeper`） | 記録が無ければ、どちらも差し替えた `keep.ensure` を呼ばず、`warnings` に案内がある。記録が読めないとき、`_cmd_wait` の `warnings` に `--resume` の文（`KEEPER_DOWN` を含む）が無く、原因ごとの直し方がある |
| 共有の DB | `NDF_PROGRESS_DB` で DB を共有する 2 つのチェックアウトで、先のチェックアウトが記録した計画を後のチェックアウトから `--resume` すると、記録も `endpoint_token` も変えずに止まる | `--replace-endpoint` を付けると、新しい `token` で書き、先のチェックアウトの `_plan_endpoint` が「無い」を返す。DB を共有しない既定の保存先では、`endpoint_token` があって記録が無くても、`--replace-endpoint` なしで書く | — |
| `_cmd_status` | Redmine の計画で `metrics.endpoint_token` に先頭 8 文字が出る | GitHub Issues の計画では出ない | — |
| `_drop_finished_endpoint` | 終わった計画の今のチェックアウトの記録を消す | 同じ保存キーに別のチェックアウトの進行中の記録があると、その記録が残る | `token` が計画の `endpoint_token` と違う記録を消さない |
| `_sweep_plan_records` | 計画の無い記録と、`token` が計画の `endpoint_token` と違う今のチェックアウトの記録を消す。元のパスに無く、`seen_at` から保持期間を過ぎた別のチェックアウトの記録を消す | 間隔が過ぎていなければ `plans` を読まない（差し替えた `os.scandir` が呼ばれない）。差し替えた `fcntl.flock` が別の計画のファイルで `BlockingIOError` を出すと、待たずにそのファイルを飛ばし、開始が続く。チェックアウトを移した後（記録のパスが無い）も、`st_dev` が変わった後も、保持期間の中なら記録を消さない | 読めない記録を消さない |
| `_cmd_stop` | 中止の状態を確定しても記録を消さない | — | — |

## レーンの起動の値

満たす決定: 決定 5・8、受け入れ条件 2・3・6・12

分け方の理由: 次の 4 つを分ける。

| 処理 | 置く所 |
| --- | --- |
| 起動の値のファイルの読み書き | `redmine_key.py` |
| 要求元の接続先の決定 | `relay/cli.py` の `_launch_endpoint` |
| ハブの照合 | `hub.py` の `_launch_matches` |
| 取り出し | `relay/cli.py` の `_adopt_launch_values` |

決定 5 のとおり、値を書く側・照合する側・使う側が別のプロセスであり、それぞれの側の関数が自分の確かめだけを持つためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `write_launch_values` | `plugins/ndf/src/ndf/adapters/redmine_key.py` | 新設 | `(hub_key: str, values: LaunchValues) -> LaunchHandle` | 時刻と乱数から識別子を作る。`launch/<ハブの保存キー>/` のディレクトリの錠（`.lock`）に `LOCK_SH` を取ってから、一時の名前（`<識別子>.tmp`）で `0600` のファイルを作り、その記述子に `LOCK_SH` を取った後にディレクトリの錠を放す。本文を書き、`<識別子>.json` の名前で公開する。記述子を持つ `LaunchHandle` を返す |
| `peek_launch_values` | 同上 | 新設 | `(hub_key: str, ident: str) -> LaunchValues` | 識別子の形と、識別子の中のハブの保存キーが `hub_key` と同じことを確かめ、`launch/<hub_key>` のディレクトリの記述子を基準に確かめて読む。消さない（ハブの照合が使う） |
| `bind_launch_name` | 同上 | 新設 | `(hub_key: str, ident: str, name: str) -> None` | `peek_launch_values` と同じく `hub_key` との一致を確かめる。名前を省いた起動で、ハブが割り当てた名前をファイルの `name` に書く。ディレクトリの錠に `LOCK_SH` を取ってから同じディレクトリの一時ファイル（`<識別子>.bind.tmp`）を作り、その記述子に `LOCK_SH` を取った後にディレクトリの錠を放し、書いて入れ替える |
| `take_launch_values` | 同上 | 新設 | `(hub_key: str, ident: str) -> LaunchValues` | 識別子の形と `hub_key` との一致を確かめ、同じディレクトリの `<識別子>.taken` へ `os.rename` で移してから、移したファイルに `LOCK_SH` を取って読み、読んだ後に消す |
| `drop_launch_values` | 同上 | 新設 | `(hub_key: str, ident: str) -> None` | 識別子の形と `hub_key` との一致を確かめ、`<識別子>.json` と `<識別子>.taken` のうち、持ち主が自分の通常のファイルだけを消す。無ければ何もしない |
| `sweep_launch_values` | 同上 | 新設 | `(hub_key: str, referenced: Callable[[str], bool]) -> int` | `launch/<ハブの保存キー>/` のファイルを片付け、消した数を返す。`.json` と `.taken` は、`LOCK_EX` を待たずに取れて、`referenced(識別子)` が偽のものを消す。一時ファイル（`.tmp` と `.bind.tmp`）は、ディレクトリの錠の `LOCK_EX` を待たずに取れたときだけ、ファイルの `LOCK_EX` を待たずに取れたもの（書き手が終わっている）を消す。ディレクトリの錠を取れなければ、一時ファイルはこの回は片付けない |
| `hub_store_key` | 同上 | 新設 | `(hub_dir: Path) -> str` | ハブの状態ディレクトリの解決した後のパスの SHA-256 の先頭 16 文字を返す |
| `_launch_endpoint` | `plugins/ndf/src/ndf/domains/relay/cli.py` | 新設 | `(action: str, name: Optional[str], cwd: Path, plan: Optional[str], entry: Optional[Mapping[str, Any]]) -> Optional[LaunchValues]` | 起動先が Redmine のリポジトリなら、設計書の決定 5 の表のとおり接続先を決め、確かめた `LaunchValues` を返す。`name` は省いた起動では `None` のまま書く。Redmine でなければ `None` |
| `_hub` | 同上 | 変更 | シグネチャは変えない | `ls` では、ハブの排他を待たずに取れたとき、`hub.settle_claimed` で、前のハブが残した `.claimed` のうち結果を確定できるものを確定する。そのうえで、下の「確定した結果の記録」に残る結果のうち、要求元が時間切れで終わった要求（`requester_gone` が真）の要求 ID・対象の名前・結果を一覧に出す。`drain` が先に確定して `.claimed` を消した要求も、この記録から出る。`_launch_endpoint` が値を返せば `write_launch_values` で書き、新しい種別の要求に識別子だけを載せる。`submit` が時間切れで要求が未処理と確定したときと、ハブが照合で断った回答を受け取ったときに、自分が書いた識別子で `drop_launch_values` を呼ぶ。`restart` は、Redmine でない起動先でも `RESTART_LAUNCH` で頼み、読んだ登録の世代（`expect_gen`）を要求に載せる。`ls` では、ハブの排他を待たずに取れたときだけ `sweep_launch_values` を呼ぶ |
| `_adopt_launch_values` | 同上 | 新設 | `(ident: Optional[str], expected: LaunchTarget) -> Optional[str]` | `ident` があれば取り出し、ファイルの対象を `expected` と照合し、`os.environ["REDMINE_URL"]` を置き換える。`ident` が無く `NDF_RELAY_SPAWNED` があれば `REDMINE_URL` を消す。失敗なら、値を含まない理由を返す |
| `_run` | 同上 | 変更 | シグネチャは変えない | `--launch-values` を受ける。ラッパーの錠を取った後、起動を続ける状態を書く前に `_adopt_launch_values` を呼ぶ。理由が返れば、今回のラッパーの状態ファイル（`wrapper.json`）に `state: stopped` と理由を書き、錠を放して終わる（下の「起動に失敗した理由の受け渡し」） |
| `_parser`・`OWN_OPTIONS` | 同上 | 変更 | — | `run` のパーサーに `--launch-values` を足し、`OWN_OPTIONS["run"]` にも足す。`spawn` のパーサーに `--plan-id` を足し、`OWN_OPTIONS["spawn"]` にも足す。足さないと、`_split_claude_args` が未登録のオプションの手前に `--` を挿入し、識別子や計画 ID が Claude Code の引数へ回る |
| `submit` | `plugins/ndf/src/ndf/domains/relay/hub.py` | 変更 | シグネチャは変えない | 時間切れのとき、`requests-v2/<要求 ID>.json` の `unlink` が成功すれば「未処理」、`FileNotFoundError` なら「ハブが引き受けた」と区別して返す。引き受けた後は、`<要求 ID>.claimed` に触れず、回答を待つ側がいなくなったことを示す `<要求 ID>.gone`（空のファイル）を作る |
| `drain` | 同上 | 変更 | シグネチャは変えない | 要求を処理する前に、ハブの排他の下で `<要求 ID>.json` を `<要求 ID>.claimed` へ `os.rename` で移して引き受ける。移せなければ処理しない。処理の後、確定した結果を、下の「確定した結果の記録」に `record_result` で 1 回だけ書く。続けて、`.gone` が無ければ回答を書き、`.claimed` と `.gone` を消す。確定した結果の記録は消さない。結果を判定できるまでは `.claimed` を消さない。排他を取った直後に `settle_claimed` を呼び、残っている `.claimed`（前のハブが処理の途中で終わった）を、下の「処理の途中で終わった要求」のとおり確かめてから、同じ手順で記録と回答を書いて消す。要求元が `.gone` を作る前にハブが処理を終えていた場合に残る、対応する `.claimed` の無い `.gone` と、その要求の回答のファイルも消す。最後に `sweep_launch_values` を呼ぶ |
| `record_result` | `plugins/ndf/src/ndf/adapters/redmine_key.py` | 新設 | `(hub_key: str, result: LaunchResult) -> bool` | 確定した結果を `launch/<ハブの保存キー>/results/<要求 ID>.json` に、一時の名前で書いてから `os.link` で名前を付けて作る。同じ名前が既にあれば書かずに偽を返す（要求 ID ごとに 1 回だけ）。作れたときだけ真を返し、呼び出し元はそのときだけ `hub-log.jsonl` に 1 行を足す |
| `read_result` | 同上 | 新設 | `(hub_key: str, request_id: str) -> Optional[LaunchResult]` | 要求 ID の形を確かめ、`open_private` で開いた `results` の記述子を基準に、持ち主が自分の `0600` の通常のファイルだけを読む。中身の `request_id` がファイルの名前の要求 ID と同じときだけ返す |
| `settle_claimed` | `plugins/ndf/src/ndf/domains/relay/hub.py` | 新設 | `(state_dir: Path) -> list[Settled]` | ハブの排他の下で、残っている `.claimed` を、下の「処理の途中で終わった要求」の手順で確かめる。結果を確定できたものは `drain` と同じ手順で、まだ記録が無ければ記録し、回答と片付けを続け、確定した要求の一覧を返す。要求の処理（対象を止める・起動する）はやり直さない。`drain` の初めと、排他を待たずに取れた `ndf relay ls` が呼ぶ |
| `_launch_matches` | 同上 | 新設 | `(req: Mapping[str, Any], entries: Mapping[str, Mapping[str, Any]], name: str) -> Optional[str]` | 新しい種別の要求なら、要求の `expect_gen` を登録簿の項目の `launch_gen` と照らす。識別子があれば、`peek_launch_values` で読んだ対象を、要求の対象・ハブが決めた名前・登録簿の項目に照らす。食い違えば理由を返す。副作用は無い |
| `launch_base_kind` | 同上 | 新設 | `(kind: str) -> str` | 新しい種別を、同じ起動の種類の今の種別へ対応づける（`LAUNCH_BASE_KINDS`）。今の種別はそのまま返す |
| `handle` | 同上 | 変更 | シグネチャは変えない | `launch_base_kind` で振り分け、新しい 3 つの種別を `spawn`・`restart` へ渡す |
| `_carries_cap`・`spawn` の置き換えの判定・席の照合 | 同上 | 変更 | シグネチャは変えない | 種別の比較をすべて `launch_base_kind(kind)` で行う |
| `spawn`・`restart` | 同上 | 変更 | シグネチャは変えない | 名前を決めた後、対象を止める前に `_launch_matches` を呼ぶ。断るときは起動の値のファイルに触れない（消すのは要求元か、排他の下の片付け）。名前を省いた起動では、照合の後に `bind_launch_name` で割り当てた名前を書く。登録簿の項目に世代（`launch_gen`）と、処理した要求 ID（`launch_request`）を書く |
| `_launch` | 同上 | 変更 | シグネチャは変えない | 識別子があれば `ndf relay run` の引数に `--launch-values <識別子>` を足す。照合を通った後に tmux の起動か `_confirm` が失敗すれば `drop_launch_values` を呼ぶ（照合で自分の要求のファイルだと確かめた後なので消してよい） |
| `spawn_env` | 同上 | 変更 | シグネチャは変えない | 返す環境から `REDMINE_URL` を外す。`NDF_RELAY_PLAN` は計画が無くても空の値で必ず入れ、tmux のサーバーに残った別の計画名で上書きされないようにする |

- `write_launch_values`
  - 事後条件: 返した `LaunchHandle` を閉じるまで、`sweep_launch_values` はそのファイルを消さない。`<識別子>.json` の名前が見えた時点で、ファイルには既に `LOCK_SH` が掛かっている。一時の名前のファイルを作ってから `LOCK_SH` を取るまでの間は、書き手がディレクトリの錠の `LOCK_SH` を持つ。片付けは一時ファイルを消す前にディレクトリの錠の `LOCK_EX` を取るので、その間の一時ファイルを消さない。書き手が公開の前に終われば、OS がロックを放し、次の片付けで消える
  - 副作用: `.local/state/ndf/redmine/launch/<ハブの保存キー>` を `0700` で作りうる
- `take_launch_values`
  - 事後条件: 同じ識別子で 2 つのプロセスが取り出しても、1 つだけが値を得る。取り出しの途中で終わったときは `<識別子>.taken` が残り、`sweep_launch_values` が回収する
- `_launch_endpoint` が計画の接続先を使う経路では、保存キーを起動の経路ごとに次のように得る。リポジトリの識別（`command.repo_id`）は `git remote` などの起動を伴うので、既に識別を持つ経路では求め直さない

  | 経路 | 保存キーの得方 | 増える git の起動 |
  | --- | --- | --- |
  | 計画のレーン（耐久ワークフローが `progress/lane/launch.py` の引数で `ndf relay spawn --plan` を打つ） | 耐久ワークフローが確定した計画 ID（`plan_id(where.repo, 計画の名前)`）を、引数 `--plan-id <計画 ID>` で渡す。計画 ID は `plan:<リポジトリの識別の SHA-256 の先頭>:<計画の名前>` の形で、秘密を含まない。受け取った側は、起動先のメインディレクトリの `st_ino` と受け取った計画 ID から保存キーを `plan_store_key` で求め直す。保存キーそのものは受け取らない | 無し |
  | 利用者が手で打つ `ndf relay spawn --plan`（`--plan-id` 無し） | 管理先の判定（`tracker.redmine_main`）が同じ要求の中で `places.layout_main_dir` から求めたメインディレクトリと、そのメインディレクトリを渡す `places.repo_id_at(cwd, main)` の識別から計画 ID を求める。メインディレクトリは求め直さない | `remote get-url` の 1 回。`places.repo_id_at` は、リモート名を `git.remote_of(main)`（`.ndf/worktree.json` を読むだけで git を起動しない）から得る。今の `repo_id` は `Git.remote()` の中の `main_worktree_of` で主 worktree を git で求め直すので、手で打つ経路では使わない。メインディレクトリが `.git` の配置から分からないとき（管理ディレクトリを別の場所に置いたリポジトリなど）だけ、`layout_main_dir` の既存のフォールバックで 1 回増える |
  | 計画の名前を持つ登録の `ndf relay restart` | 同上 | 同上 |
  | 計画の無い起動 | 計画 ID も保存キーも使わない | 無し |

  手で打つ起動と名前を指した起動し直しは、利用者が 1 回ずつ打つ操作で、計画が自動で繰り返す経路ではない。そのため、識別を求め直す起動の増加をこの 2 つに限る。`tracker.redmine_main` は判定に使ったメインディレクトリを返すので、`_launch_endpoint` はその値を受け取り、`checkout_ident` と `places.repo_id_at` に渡す。`places.repo_id_at(cwd, main)` は `places.repo_ids` と同じ値を返す新設の関数で、主 worktree のルートを引数で受け取る点だけが違う

- `--plan-id` の受け取り: `relay/cli.py` の `_parser` の `spawn` のパーサーに `--plan-id` を足し、`OWN_OPTIONS["spawn"]` にも足す。`--launch-values` と同じく、足さないと `_split_claude_args` が未登録のオプションの手前に `--` を挿入し、計画 ID が Claude Code の引数へ回る
- 計画の記録の確かめ: どの経路（計画のレーン・手で打つ `spawn --plan`・計画の名前を持つ登録の `restart`）でも、要求元は、起動先の設定に `url` があるかによらず、次をすべて確かめる。どれかに外れれば、要求を書かずに止まる
  1. `--plan-id` で受け取ったときは、計画 ID が `plan:<16 進>:<名前>` の形で、名前の部分が引数の `--plan` と同じである
  2. `plan_endpoint` を、起動先の計画の状態の保存先・起動先のメインディレクトリの `checkout_ident`・計画 ID で呼ぶ。`plan_endpoint` は、保存キーを今のチェックアウトの `st_ino` と計画 ID から求め、`plan_lock` の下で、記録の `plan_id` が計画 ID と同じで、`own_record` が選んだ今のチェックアウトの記録の `token` が計画の状態の `endpoint_token` と同じときだけ「ある」を返す。コミットの前に終わった開始が残した記録は `endpoint_token` と一致しないので、使わない。リモートの URL を変えた後に残った旧リモートの同じ名前の計画は計画 ID が違うので、保存キーも違い、使われない
  3. 設定に `url` があれば、記録の接続先とそろえた形が同じである

  起動先の計画の状態の保存先は、求めたメインディレクトリを渡す `places.resolve(places.STATE, cwd, main=main)` で求め、git を起動しない（`places.resolve` に主 worktree のルートを受け取る引数 `main` を足す）。DB の URL は今の `store.default_url(root)` で決め、`NDF_PROGRESS_DB` があればその DB を読む。計画の状態は、その DB を開いて読むだけで、プロセスを起動しない。保存キーは受け手が今のチェックアウトの `st_ino` と計画 ID から求め、`read_plan_records` が記録の `plan_id` と保存キーの一致を確かめる。そのため、ほかの計画の計画 ID を渡すと 1 で外れ、ほかのチェックアウトの記録は `own_record` が選ばない

識別子の形と扱い: 識別子は `<ハブの保存キー 16 桁の 16 進>-<time.time_ns() の 20 桁>-<secrets.token_hex(8) の 16 桁>` で、`LAUNCH_IDENT` の正規表現に完全に一致するものだけを受け付ける。ハブの要求の保存先は信頼しないので、`peek`・`take`・`drop`・`bind` は最初に形を確かめ、外れればファイルに触れずに「識別子の形が違う」で断る。続けて、識別子の中のハブの保存キーが、呼び出し元が別に渡した保存キーと同じかを確かめ、違えばファイルに触れずに「別のハブの識別子」で断る。渡す保存キーは、ハブ（照合・失敗時の削除）では処理しているハブの状態ディレクトリから、`ndf relay run`（取り出し）では自分の状態の保存先から、要求元（削除）では要求を書いたハブの状態ディレクトリから、それぞれ `hub_store_key` で求める。識別子の中の値だけで選ぶと、要求の保存先を書き換えられる別の利用者が、同じ起動対象を持つ別のハブの識別子を指定して、そのハブの接続先を先に取り出させたり消させたりできるためである。ディレクトリは、確かめた保存キーで決める。開くのは、`open_private` で開いた `launch/<ハブの保存キー>` の記述子を基準にした `<識別子>.json` と `<識別子>.taken` だけで、パスの文字列では開かない。消す前には `os.stat(名前, dir_fd=…, follow_symlinks=False)` で、持ち主が自分の通常のファイルかを確かめ、外れれば消さない。形の確かめと持ち主の確かめは、起動の値のファイル以外を動かさないための防ぎである。その要求がファイルを消してよいかは別に決める（下の「照合に失敗した要求の扱い」）。

起動の値のファイルの管理の範囲は、ハブと同じにする。`launch/` は OS の利用者につき 1 つだが、ハブの排他と要求の保存先（`requests-v2`）は、`NDF_STATE_HOME`・`XDG_STATE_HOME` で選んだ状態の保存先ごとに別である。そのまま 1 つの `launch/` を片付けると、別の状態の保存先のハブが処理中の要求のファイルまで消しうる。そこで、要求を書くハブの状態ディレクトリから `hub_store_key` を求め、`launch/<ハブの保存キー>/` に置く。`sweep_launch_values` は、自分のハブの保存キーのディレクトリだけを片付ける。

ハブの引き受け: 今の `hub.drain` は、要求を読んで処理した後に要求のファイルを消す。そのため、要求元が時間切れで `unlink` に成功しても、ハブが処理していないとは限らない。この設計では、ハブが処理を始める前に `.claimed` へ移して引き受け、移せたときだけ処理する。要求元の `unlink` とハブの `rename` は、どちらか一方だけが成功する。

| 要求元の時間切れの `unlink` | 意味 | 起動の値のファイルを消す側 |
| --- | --- | --- |
| 成功 | ハブは引き受けていない。この要求は処理されない | 要求元 |
| `FileNotFoundError` | ハブが引き受けた（処理中か処理済み） | 要求元は消さない。`.claimed` も消さず、`.gone` を作る。照合を通した後に起動に失敗したらハブが、取り出したら `ndf relay run` が消す。照合で断られたファイルと、どれでもないファイルは、取り残しとして `sweep_launch_values` が消す |

ハブが引き受けた後に要求元が起動の値のファイルを消すと、ハブが旧レーンを止めた後で引き継ぎのファイルが無くなり、後継も立たない。この契約はそれを防ぐ。要求元が `.claimed` を消さないのは、ハブが処理の途中で中断したときに、次のハブが `.claimed` を手がかりに今回の要求の結果を確かめるためである。回答を待つ側がいないことは `.gone` で示し、ハブはその要求の回答を書かずに、確定した結果の記録にだけ残す。利用者は、時間切れの後に `ndf relay ls` を打てば結果を確かめられる。`ls` は、ハブの排他を待たずに取れたとき `settle_claimed` で確定できる結果を確定し、時間切れの後の要求の結果を一覧に出すので、次の要求が無くても結果が出る。ハブが処理中で排他を取れないときは、`ls` はその要求を「処理中」と出す。旧版のハブは `*.json` だけを読み、`.claimed` を作らないので、新しい種別の要求を「知らないリクエスト」と断る今の振る舞いは変わらない。

新旧の種別の対応: 新しい種別は、ハブの中のどの判定でも、同じ起動の種類の今の種別として扱う。上限の引き継ぎ（`_carries_cap`）・席の照合・既存のレーンの置き換えの判定は、すべて `launch_base_kind` の結果で比べる。

| 新しい種別 | 対応する今の種別 | 要求元 |
| --- | --- | --- |
| `SPAWN_LAUNCH`（`spawn-launch`） | `HELD_SPAWN`（`spawn-held`） | `ndf relay spawn`（置き換えでない） |
| `REPLACE_LAUNCH`（`replace-launch`） | `REPLACE`（`replace`） | `ndf relay spawn --replace` |
| `RESTART_LAUNCH`（`restart-launch`） | `restart` | `ndf relay restart` |

名前を省いた起動: `ndf relay spawn` は `--name` を省ける。省いたときは、要求元が `LaunchValues.name` を `None` で書き、ハブが排他の下で `_spawn_admitted` で名前を割り当てる。ハブは割り当てた名前で照合し、`bind_launch_name` でファイルの `name` に書いてから、`--name <割り当てた名前>` で `ndf relay run` を起動する。`ndf relay run` はファイルの `name` と自分の `--name` の一致を求める。`name` が `None` のまま残ったファイルは、取り出しで断る。

今回の起動の値: `_adopt_launch_values` は、照合する値を `LaunchTarget`（`name`・`cwd`・`plan`）として明示的に受け取る。`_run` は、`name` を `--name`、`cwd` を起動した作業ディレクトリの解決した後のパス、`plan` を環境の `NDF_RELAY_PLAN`（空なら `None`）から作る。ハブの `spawn_env` が `NDF_RELAY_PLAN` を計画の有無によらず必ず入れるので、tmux のサーバーに別の計画名が残っていても、今回の起動の値で照合できる。計画外の起動では、ファイルの `plan` も `None` で、両方が `None` のときに一致とみなす。

起動に失敗した理由の受け渡し: 書く側と読む側は、今のラッパーの状態ファイルで合わせる。

| 側 | すること |
| --- | --- |
| 書く側（`_run`） | ラッパーの錠を取った後、起動を続ける状態（`starting` の次の状態）を書く前に取り出す。取り出せなければ、成功を示す状態は書かず、`registry.wrapper_dir(<状態の保存先>, <名前>)` の `wrapper.json` に `{"state": "stopped", "reason": "<値を含まない理由>"}` を、錠を持ったまま書く。理由は「起動の値のファイルが無い」「対象が違う」などである。書いた後に錠を放して終わる |
| 読む側（ハブの `_confirm`） | 今のまま `registry.start_seen` で `wrapper.json` を読む。`state` が `stopped` なら `ended` に理由が入るので、期限を待たずに要求元へ理由を返す |

これは、今のラッパーが判定で断るとき（#4575 の決定 7）と同じ書き方である。別のファイルに理由を書くと、`_confirm` は読めずに期限まで待つ。

照合に失敗した要求の扱い: ハブの要求の保存先は信頼しないので、照合に失敗した要求は副作用なしで断る。識別子の形と持ち主だけでは、その要求がファイルを消してよいとは言えないためである。起動の値のファイルを消すのは、次の 3 つに限る。(1) 要求元が、自分が書いた識別子で消す（未処理と確定したときと、断られた回答を受け取ったとき）。(2) ハブが、照合を通した後の起動の失敗で消す。(3) ハブの排他の下の片付け（`sweep_launch_values`）が、参照されずロックも無いファイルを消す。

世代の照合: `ndf relay restart` は、起動先が Redmine でなく起動の値のファイルを作らないときも、`RESTART_LAUNCH` で頼み、要求元が起動先の判定に使った登録の世代を `expect_gen` に載せる。ハブは、対象を止める直前に登録簿の項目の `launch_gen` と比べ、違えば対象を止めずに断る。待っている間に同じ名前のレーンが別のもの（たとえば Redmine のレーン）に置き換わっても、新しいレーンを止めない。旧版のハブは `RESTART_LAUNCH` を「知らないリクエスト」と断る。`RESTART_LAUNCH` は `RESENT_KINDS` に入るので、断られた要求元は、種別を `restart` へ戻さずに、同じ中身（種別 `RESTART_LAUNCH`・`expect_gen`・起動の値のファイルの識別子）を新しい要求 ID で書き直し、対応するハブ（自分の `drain` を含む）が処理するまで待つ（今の `submit` の再送と同じ）。旧版のハブは断るだけで対象を止めないので、世代の照合は、書き直した要求を処理する対応するハブが行う。起動の値のファイルは、待っている間は消さずに残し、対応するハブが識別子で受け取る（設計書の決定 5 の、起動の値のファイルを消す場合の表）。書き直した要求を待つ間に時間切れになったときの扱いは、上の「ハブの引き受け」の表のとおりである。

処理の途中で終わった要求: 前のハブが残した `.claimed` は、処理を始める前に終わった場合にも、後継を起動した後で結果を書く前に終わった場合にも、結果を書いた後で `.claimed` を消す前に終わった場合にも残る。一律に失敗と答えると、起動済みの置き換えを失敗と報告し、利用者の打ち直しで後継が止められる。そこで、まず `read_result` で同じ要求 ID の確定した結果の記録を読む。記録があれば、前のハブが確定した結果をそのまま使い、登録簿とラッパーの今の状態では判定し直さない。確定した後に後継が終わっていても、今回の要求の結果は変わらない。このときは結果を書き直さず、`hub-log.jsonl` にも足さず、残っている回答と片付けだけを続ける。記録が無い要求だけを、次の表で登録簿と照合する。

確定した結果の記録: 確定した結果は、要求の保存先（`requests-v2`）ではなく、ホームの本人だけが書ける `launch/<ハブの保存キー>/results/<要求 ID>.json` に置く。要求の保存先は信頼しないので、そこに結果を置くと、要求の保存先を書ける別の利用者が起動や置き換えの結果を偽装できるためである。`results` は「接続先を残すファイルの確かめ」の規則（`0700` の階層・`0600` のファイル・持ち主が本人・ACL が無い）で守り、`read_result` は確かめに外れたファイルと、中身の要求 ID が名前と違うファイルを使わない。項目は `request_id`・`kind`・`name`（対象の名前）・`outcome`（`ok`・`failed`・`unknown`）・`reason`（値を含まない理由）・`requester_gone`（要求元が時間切れで終わっていたか）・`at` である。接続先は書かない。記録は `os.link` で作るので、要求 ID ごとに 1 回だけできる。`hub-log.jsonl` の行は、記録を作れた処理だけが足すので、中断から戻った処理が同じ結果を二重に足すことは無い。記録を作った後で `hub-log.jsonl` に足す前に中断したときは、記録だけが残り、`ls` はその記録から結果を出す。記録は、`sweep_launch_values` が保持期間（上限の設定 `relay.launch-result-retention`、`seconds` で宣言し既定 604800 秒＝7 日）を過ぎたものを消す。

| 登録簿の状態 | 回答 |
| --- | --- |
| 対象の名前の項目の `launch_request` がこの要求 ID で、`registry.start_seen` が起動を続けていると読む | 成功（後継は起動済み） |
| 同上で、`start_seen` が終わったと読む | 失敗。終わりの理由を添える |
| 同上で、`start_seen` が `up=False` かつ `ended=None` を返す（ラッパーの状態がまだ無いか、`starting` のまま） | 結果が未確定。`.claimed` を残し、回答も記録も書かずに、次の `drain` か、排他を待たずに取れた `ndf relay ls`（`settle_claimed`）でもう一度確かめる。`.claimed` を作ってから `_confirm` の期限を過ぎても未確定なら、結果不明として次の行と同じく答え、`.claimed` を消す。どちらの場合も失敗とは答えず、対象を止めない |
| どの項目の `launch_request` もこの要求 ID でない | 結果不明（`cause` は `unknown`）。回答に対象の名前と、今の登録簿の項目の状態（動いているか・世代）を入れ、「打ち直す前に `ndf relay ls` で対象を確かめる」と案内する。対象を止めない |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_launch_endpoint` | 計画の接続先が決まらない | 計画のレーンで、計画の記録が無い | 関数の中 | 止める（要求を書かない）。環境変数のキーがあっても同じ | `_cmd_run` と同じ `--resume` の案内。`stopped` | 何も書かない。`--resume` の後に続けられる |
| `_launch_endpoint` | 計画の接続先が決まらない | 計画のレーンで、計画の記録が読めない（権限・ACL・JSON の破損・項目の欠け・別のチェックアウトの記録） | 関数の中 | 止める（要求を書かない）。環境変数のキーがあっても同じ | `--resume` は案内しない。「計画の開始と再開と耐久ワークフローの起動」の「読めない記録の直し方」の原因ごとの案内と、外れたパスと条件。`stopped` | 何も書かない。記録を直した後に続けられる |
| `_launch_endpoint` | 接続先が決まらない | 計画の外の起動で、要求元の `REDMINE_URL` が無い・形に合わない・設定の `url` と違う | 関数の中 | 止める（要求を書かない） | 入力元と条件の名前、表示用の形。`stopped` | 何も書かない。直して打ち直せる |
| `_hub` | 起動の値のファイルを書けない | `KeyFileError`・`OSError` | `write_launch_values` | 止める | パスと条件。`stopped` | 書きかけの一時ファイルを消す |
| `_hub` | 時間切れ（ハブが引き受けた） | ハブの処理が長い | `submit` | 起動の値のファイルと `.claimed` を消さず、`.gone` を作って終わる | 「ハブが処理を引き受けた（要求 ID <要求 ID>）。打ち直す前に、結果を `ndf relay ls` で確かめる」。`stopped` | ハブか `ndf relay run` が消す |
| `peek`・`take`・`drop`・`bind` | 識別子の形が違う | 要求の保存先の書き換え | 関数の先頭 | 断る。ファイルに触れない | 「識別子の形が違う」。識別子は出さない | — |
| `peek`・`take`・`drop`・`bind` | 別のハブの識別子 | 識別子の中のハブの保存キーが、渡された保存キーと違う（要求の保存先の書き換え） | 関数の先頭 | 断る。ファイルに触れない | 「別のハブの識別子」。識別子は出さない | — |
| `_launch_matches` | 対象か世代が食い違う | ハブの要求の保存先の書き換え、置き換えと起動し直しの重なり | 関数の中 | 断る（対象を止めない。ファイルに触れない） | 「起動の値のファイルの対象が要求と違う」か「登録が要求の後に変わった」。`invalid` | 要求元が回答を受けて自分のファイルを消す。要求元がいなければ片付けが消す |
| `_launch_matches` | ファイルが無い・確かめに外れる | 取り残しの片付けの誤り、権限 | `peek_launch_values` | 断る（ファイルに触れない） | 理由とパス。`precondition` | 同上 |
| `_launch` | tmux の起動か `_confirm` の失敗 | 既存の起動の失敗 | 今の判定 | 今のまま断る | 今の文。`_confirm` は `wrapper.json` の `stopped` の理由を返す | ハブが `drop_launch_values`（照合を通した後なので） |
| `settle_claimed` | 前のハブの `.claimed` の結果が分からない | 前のハブが登録の前か後で終わった | `launch_request` の照合 | 結果不明として答える | 対象の名前・今の状態と「打ち直す前に `ndf relay ls` で確かめる」案内。`unknown` | 対象を止めない |
| `_adopt_launch_values` | 取り出せない | 先に取り出された、無い、読めない、確かめに外れる、対象が自分と違う、名前が割り当てられていない | 関数の中 | 起動の失敗として終わる | 値を出さずに理由を、今回の起動の終わりの記録に書く。`_confirm` が期限を待たずに要求元へ返す | ファイルは `take_launch_values` の中で消える。途中で終われば `.taken` が残り、`sweep_launch_values` が消す |
| `sweep_launch_values` | 1 件を消せない | `OSError` | 関数の中 | 次のファイルへ進む | 無し | 次の `drain` か `ls` で消す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 登録簿の項目 `launch_request` | 登録簿の項目 | `registry` の項目 | 登録を書いた要求の要求 ID |
| 要求の項目 `expect_gen` | 要求の JSON の項目 | `RESTART_LAUNCH` の要求 | 要求元が読んだ登録の `launch_gen` |
| `LaunchValues` | 型（`NamedTuple`） | `plugins/ndf/src/ndf/adapters/redmine_key.py` | `endpoint`・`kind`・`name: Optional[str]`（省いた起動では `None`。ハブが割り当てた名前を書く）・`cwd`・`plan: Optional[str]`・`gen: Optional[str]`（起動し直しの登録の世代） |
| `LaunchTarget` | 型（`NamedTuple`） | `plugins/ndf/src/ndf/domains/relay/cli.py` | `name: str`・`cwd: str`・`plan: Optional[str]` |
| `LaunchHandle` | 型 | `plugins/ndf/src/ndf/adapters/redmine_key.py` | `ident: str` と、`LOCK_SH` を持つ記述子。`close()` で放す |
| `LAUNCH_IDENT` | 定数 | 同上 | `^[0-9a-f]{16}-[0-9]{20}-[0-9a-f]{16}$` |
| `LaunchResult` | 型（`NamedTuple`） | 同上 | `request_id`・`kind`・`name`・`outcome`（`ok`・`failed`・`unknown`）・`reason`・`requester_gone: bool`・`at`。「確定した結果の記録」の項目 |
| `relay.launch-result-retention` | 上限の設定 | `plugins/ndf/contracts/limits/relay.launch-result-retention.json`。`seconds` で宣言し、`limits.value("relay.launch-result-retention", "seconds")` で読む | 604800（7 日） |
| `SPAWN_LAUNCH`・`REPLACE_LAUNCH`・`RESTART_LAUNCH` | 定数 | `plugins/ndf/src/ndf/domains/relay/hub.py` | `"spawn-launch"`・`"replace-launch"`・`"restart-launch"`。`RESENT_KINDS` に加える |
| `LAUNCH_BASE_KINDS` | 定数 | 同上 | `{SPAWN_LAUNCH: HELD_SPAWN, REPLACE_LAUNCH: REPLACE, RESTART_LAUNCH: "restart"}` |
| 要求の項目 `launch_values` | 要求の JSON の項目 | ハブの要求 | 起動の値のファイルの識別子 |
| 登録簿の項目 `launch_gen` | 登録簿の項目 | `registry` の項目 | 登録を書くたびに `uuid4().hex` |

取り残しの判定は、設計書の「書かれた要求の識別子の要求のファイルが無いもの」を、詳細設計で次の 2 つの条件に置き換える。どちらも満たすファイル（`.json` と `.taken`）だけを消す。

- 要求の保存先（`requests-v2/*.json` と `requests-v2/*.claimed`）のどの要求も、項目 `launch_values` にその識別子を持たない。要求 ID ではなく起動の値のファイルの識別子で照らすのは、旧版のハブが断ったときに要求元が新しい要求 ID で書き直す（`submit`）ため、ファイルに書いた要求 ID が古くなるためである
- ファイルの `LOCK_SH` を、`LOCK_EX | LOCK_NB` で取れる。要求元は公開する前から、取り出す `ndf relay run` は読み終えるまで `LOCK_SH` を持つ。要求元がファイルを書いてから要求を書くまでの間や、取り出しの途中に `drain` が走っても消さないためである。要求元か取り出す側が強制終了すれば、OS がロックを放すので取り残しとして消える

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 要求元の書き込みと `drain` の片付け | `launch/<ハブの保存キー>/<識別子>.json` と一時ファイル | 要求元はディレクトリの錠の `LOCK_SH` を持ったまま一時ファイルを作って `LOCK_SH` を取り、その後に公開する。片付けは、一時ファイルにはディレクトリの錠とファイルの両方の `LOCK_EX \| LOCK_NB`、公開したファイルにはファイルの `LOCK_EX \| LOCK_NB` を取れたときだけ消す | 要求元が終われば次の `drain` で片付く |
| 別の状態の保存先のハブの片付け | 同上 | 片付けるのは自分のハブの保存キーのディレクトリだけ | 別のハブのファイルに触れない |
| 同じ識別子を取り出す 2 つの `ndf relay run` | 同上 | `os.rename` の成否で 1 つに決める | 負けた側は起動の失敗で終わる |
| 取り出しの途中と `drain` の片付け | `<識別子>.taken` | 取り出す側の `LOCK_SH` | 途中で終われば次の `drain` か `ls` で片付く |
| 置き換えと起動し直しの重なり | 登録簿の項目 | ハブの排他（今のまま）と `launch_gen` の照合 | 世代が違えば断る |
| 要求元の時間切れとハブの処理 | 要求のファイル | ハブは処理の前に `.claimed` へ移して引き受け、要求元は `.json` の `unlink` の成否で未処理かを決める | 一方だけが成功する。引き受けた後は要求元が起動の値のファイルを消さないので、ハブが旧レーンを止めた後でも後継が起動できる |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_launch_endpoint`・`_launch_matches`・`_adopt_launch_values` | 表示用の形・識別子・断った理由 | 結果 JSON・`hub-log.jsonl` | 接続に使う URL（ベースパス）。形の外れた識別子 |
| `_launch` | `--launch-values <識別子>` | tmux の起動の引数 | 接続先そのもの |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `write_launch_values`・`peek_launch_values`・`take_launch_values`・`drop_launch_values` | `domains/relay/signals.py` の `replace_json`、ハブの要求のファイル | `grep -rn "def replace_json\|REQUESTS_DIR" plugins/ndf/src/ndf/domains/relay` | 使えない。ハブの状態ディレクトリに置き、本人だけの確かめを持たない（決定 5） |
| `write_launch_values` の公開 | `core/places.py` の `publish_new`（一時の名前で書いてから `os.link` で名前を付ける） | `grep -rn "def publish_new" plugins/ndf/src/ndf` | 形を倣う。`dir_fd` で開かず ACL を確かめないので、そのままは使わない |
| `sweep_launch_values` | 無し | `grep -rn "def .*sweep\|def .*prune" plugins/ndf/src/ndf/domains/relay` | 該当なし |
| `_launch_endpoint` | `tracker.redmine_main`・`tracker.redmine_config` | `grep -rn "def redmine_main\|def redmine_config" plugins/ndf/src/ndf` | 使う（起動先の判定と設定の `url`） |
| `_adopt_launch_values` | `again.NAME` を読んで消す `_run` の処理 | `grep -rn "again.NAME" plugins/ndf/src/ndf` | 形を倣う（読んだら消す） |
| `_launch_matches` | `hub._seated_ok`（登録簿と要求の照合） | `grep -rn "def _seated_ok" plugins/ndf/src/ndf` | 使えない。席の照合で、対象の名前・`cwd`・計画を見ない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_launch_endpoint` | 計画のレーンは記録の値、`spawn --cwd` は要求元の値、`restart` は登録簿の計画の記録の値。手で打つ `spawn --plan` で、差し替えた `places.main_dir` と `git.main_worktree_of` が呼ばれず、差し替えた git の実行が `remote get-url` の 1 回だけである（`.git` の配置から分かる linked worktree で数える） | Redmine でない作業場所から `--cwd <Redmine>` で起動先を Redmine と判定。名前を省いた `spawn` で `name` が `None` | 要求元の値が無い・形に合わない・`url` と違うときに要求を書かない。計画の記録が無いと、環境変数のキーがあっても `--resume` を案内する。計画の記録が読めないと、`--resume` を案内せず原因ごとの直し方を出す |
| `write_launch_values` | 公開した名前のファイルに `LOCK_SH` が掛かっている（差し替えた `os.link` の呼び出しの前に `flock` が呼ばれた順序で確かめる） | — | — |
| `peek`・`take`・`drop`・`bind` | 形に合う識別子で動く | — | `../x`・`a/b`・別の長さの識別子で、差し替えた `os.open`・`os.unlink` が呼ばれずに断る。別のハブの保存キーを持つ識別子で、そのハブのディレクトリのファイルが残り、差し替えた `os.open` が呼ばれない。リンクか他人のファイルを `drop` が消さない |
| `take_launch_values` | 読んだ後に `.taken` が消える | 差し替えた `os.rename` が `FileNotFoundError` を出すと、先に取り出されたものとして断る | 読む途中の失敗で `.taken` が残る |
| `_adopt_launch_values` | 別の `REDMINE_URL` を持つ tmux のサーバーでも、ファイルの値で置き換わる | `--launch-values` の無いハブの起動で `REDMINE_URL` が消える。計画外の起動で、環境の `NDF_RELAY_PLAN` が空ならファイルの `plan` の `None` と一致する | 無い・2 回目の取り出し・対象違い・名前が `None` のままで起動の失敗。`wrapper.json` に `state: stopped` と理由が書かれ、`registry.start_seen` がその理由を返す |
| `_run`（入口） | ハブの `_launch` が組み立てる引数の並びを、そのまま `ndf relay` の入口（`main`）に通すと、`--launch-values` が `_run` に届き、Claude Code の引数に回らない | — | — |
| `spawn`（入口） | 耐久ワークフローの `progress/lane/launch.py` が組み立てる引数の並びを、そのまま `relay.main` に通すと、`--plan-id` が `_launch_endpoint` に届き、Claude Code の引数に回らない | — | — |
| 計画の記録の確かめ | 計画 ID とチェックアウトが起動対象と一致し、`token` が計画の `endpoint_token` と同じなら記録の値を使う | 設定に `url` の無いリポジトリでも、別の計画の計画 ID か、名前の部分が `--plan` と違う計画 ID を渡すと要求を書かずに止まる。同じチェックアウトでリモートの URL を変えた後、旧リモートの同じ名前の計画の記録を使わない。手で打つ `spawn --plan` と `restart` でも、コミットの前に終わった開始が残した記録（`token` が一致しない）では要求を書かずに止まる | 形の違う計画 ID で、要求を書かずに止まる |
| `_launch_matches` | 対象が一致すれば通る | 世代だけが違えば断る。名前を省いた要求は、ハブが決めた名前で照合する。Redmine でない起動先の `RESTART_LAUNCH` でも、`expect_gen` が登録と違えば対象を止めずに断る | ファイルが無ければ断る。断ったとき、差し替えた `drop_launch_values` が呼ばれない |
| `sweep_launch_values` | 要求の無いファイルと、取り残しの `.taken`・`.tmp`・`.bind.tmp` を消す | 要求元か取り出す側が `LOCK_SH` を持つ間は消さない。差し替えた `fcntl.flock` で、一時ファイルを作ってからファイルの `LOCK_SH` を取るまでの間に片付けを割り込ませても、ディレクトリの錠を取れずにその一時ファイルを消さない。書き直しで要求 ID が変わっても消さない。`.claimed` の要求が指すファイルは消さない。別のハブの保存キーのディレクトリに触れない | 1 件の `OSError` で止まらない |
| `settle_claimed`・`record_result`・`read_result` | 確定した結果の記録のある `.claimed` は、登録簿を読まずにその結果で答え、記録も `hub-log.jsonl` の行も増やさない | 後継が成功を記録した後で終わっていても、記録の成功を答える。`drain` が先に確定して `.claimed` を消した要求も、`ndf relay ls` が記録から要求 ID・対象・結果を出す。同じ要求 ID で `record_result` を 2 回呼ぶと 2 回目は偽を返し、`hub-log.jsonl` の行は 1 つだけである。要求の保存先に置いた偽の結果のファイルと、`results` の中の他人のファイル・名前と中身の要求 ID が違うファイルを確定した結果として使わない。ハブの排他を待たずに取れた `ndf relay ls` が、次の要求が無くても、確定できる `.claimed` を確定し、時間切れの後の要求の結果を一覧に出す。要求の処理をやり直さない（差し替えた `spawn`・`restart` が呼ばれない） | — |
| `submit`・`drain` | ハブが `.claimed` へ移してから処理する | 要求元の `unlink` が先なら、ハブは処理しない。ハブの `rename` が先なら、要求元は起動の値のファイルも `.claimed` も消さず、`.gone` を作る。`.gone` のある要求は、ハブが回答を書かずに確定した結果の記録に `requester_gone` を真で書き、`.claimed` と `.gone` を消す。要求元の時間切れの後にハブが処理の途中で中断しても、次の `drain` が `.claimed` から結果を確かめる | 前のハブが残した `.claimed` を、次の `drain` が登録簿の `launch_request` で確かめ、起動済みなら成功、終わっていれば失敗、記録が無ければ結果不明（対象を止めない）と答えて消す。`start_seen` が `up=False` かつ `ended=None` なら `.claimed` を残し、`_confirm` の期限を過ぎた後の `drain` で結果不明と答える（失敗とは答えない） |
| `launch_base_kind` | 新しい 3 つの種別が今の種別に対応する | `REPLACE_LAUNCH` で席を指定しない要求に上限が載り、置き換えとして扱われる（`spawn --replace` が通常の起動として断られない） | — |
| `spawn_env` | 返す環境に `REDMINE_URL` が無い | 計画が無いとき `NDF_RELAY_PLAN` が空の値で入る | — |
| `handle` | 新しい種別を受ける | — | 旧版のハブを差し替えて断らせると、要求元が書き直す |

ロックと改名の競合は、実際のロックの待ちや子プロセスを使わずに確かめる。`fcntl.flock`・`os.rename`・`os.unlink` を差し替え、同じプロセスの中で、呼ばれる順序と、競合に負けたときの分岐を確かめる。

## チケットの参照

満たす決定: 決定 8、受け入れ条件 8

分け方の理由: 決定 8 のとおり、エラーに入力値を入れない。シグネチャは変えない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `parse_ref` | `plugins/ndf/src/ndf/core/tracker.py` | 変更 | `(text: str, cfg: RedmineConfig) -> int`（変えない） | 読めない参照の `RefError` に、受け付ける形と満たさなかった点（番号が無い・接続先が違う）だけを入れる。接続先の比較は `values.endpoint_key` で行う |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `parse_ref` | `RefError` | 番号が無い、接続先が違う、URL として読めない | 関数の中 | 止める | 「チケットを指す参照として読めない（接続先が違う）。`redmine#<番号>`・`<接続先>/issues/<番号>`・`#<番号>`・`<番号>` で書く」。入力値は出さない | 直して打ち直せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `parse_ref` | 4 つの形を読む | IPv6 のホストの URL を読む | ベースパスに架空のトークンを持つ読めない URL で、エラーにトークンが無い |

## 接続の失敗の理由

満たす決定: 決定 8、受け入れ条件 8

分け方の理由: `Client._call` の変更は「Redmine の REST API の部品」の小見出しに書いた。接続の失敗の理由は表示用の形だけを入れ、テストの観点も同じ小見出しにある。

## 停止理由を出す所

満たす決定: 決定 4、受け入れ条件 9・11

分け方の理由: 変える所は、`tickets/read.py` の `ticket` と、`close_release.py`・`issues_entry.py`・`acceptance_record.py` の停止の文の 4 か所である。どれもシグネチャを変えない。3 つの停止の文は、今の `keyed_start_hint()` を埋め込んだ文を `no_key_reason()` に置き換えるだけである。`ticket()` だけは分岐を変える。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ticket` | `plugins/ndf/src/ndf/domains/tickets/read.py` | 変更 | `(ctx: TicketsContext, number: int) -> Ticket`（変えない） | キーを持たないとき、`NDF_AI_CHILD` があればコピーを読み、無ければ `RedmineError(Kind.no_key, no_key_reason())` で止まる |
| `read_copy` | 同上 | 変更 | シグネチャは変えない | コピーが無いときの文から「`command claude`」の案内を消し、「呼び出し元に読ませる」とだけ書く |
| `client_of` | 同上 | 変更 | シグネチャは変えない | 食い違いの理由に `endpoint_shown` の形だけを入れる。`key_endpoint()` が `None` でなく、送り先の `endpoint_key(ctx.cfg.endpoint)` と違えば、`Client` を作らずに止まる。一致すれば `Client(endpoint, held_key(), transport)` でキーを渡す |
| 停止の文 | `plugins/ndf/src/ndf/domains/records/close_release.py`・`plugins/ndf/src/ndf/domains/records/issues_entry.py`・`plugins/ndf/src/ndf/domains/release/acceptance_record.py` | 変更 | シグネチャは変えない | 「環境変数を入れた会話で打つ」の文を `no_key_reason()` に置き換える |
| `progress/tickets_stage.py` の停止の文 | — | 変えない | — | 既に `no_key_reason()` を使うので、文が新しくなるだけ |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `ticket` | キーが無い（マーカー無し） | キーのファイルの原因 | `held_key` | 止める。コピーがあっても返さない | 原因と `ndf tickets key set` の案内。`stopped` | `set` の後に打ち直せる |
| `ticket` | コピーが無い（マーカーあり） | 呼び出し元がコピーを置いていない | `read_copy` | 止める（`CopyUnavailable`） | 「チケット <番号> のコピーが無い。呼び出し元に読ませる」 | 呼び出し元が読んだ後に続けられる |
| `client_of` | `endpoint_mismatch` | `REDMINE_URL` と設定の `url` が違う | 関数の中 | 止める | 両方の表示用の形。`stopped` | 直して打ち直せる |
| `client_of` | `endpoint_mismatch` | キーのファイルのキーを選んだ接続先と、送り先が違う | 関数の中 | 止める。キーを送らない | 両方の表示用の形と「キーを選んだ接続先と送り先が違う」。`stopped` | 同じ `REDMINE_URL` で打ち直せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `ticket` | キーのファイルのキーで読み、コピーを置き換える | マーカーありでコピーを読む | マーカー無しでキーが無ければ、コピーがあっても止まる |
| `client_of` | 確かめを通れば `Client` にキーを渡す | 環境変数のキーも、組にした接続先が送り先と同じときだけ渡す | 食い違いの理由に URL のベースパスが無い。プロセスの環境の `REDMINE_URL` で選んだファイルのキーを、別の接続先の `env` で作った文脈へ渡すと、`Client` を作らずに止まる |
| 停止の文（3 か所） | — | — | 文に「`command claude`」が無く `ndf tickets key set` がある |

## 課題管理ツールごとの事情

満たす決定: 決定 7、受け入れ条件 14

分け方の理由: 文書の変更で、関数を持たない。`plugins/ndf/skills/development-workflow/references/issue-trackers.md` のセクション 1「課題管理ツールの決め方と接続」に、次の 3 つを書く。

- キーの置き方: 接続先を、履歴に残さない手順（`read -rs REDMINE_URL && export REDMINE_URL`）で環境変数 `REDMINE_URL` に設定し、`ndf tickets key set` にキーを標準入力で渡す。確かめは `ndf tickets key status`、消すのは `remove`
- 工程を進められる会話と実行: キーのファイルを置けば、ラッパーの会話・レーン・耐久ワークフロー・人のいない実行で進められる。NDF が起動した AI は接続しない
- Factory との取り決め: 設計書の決定 7 の 3 つの箇条。あわせて、Factory の実行ジョブは未登録の接続先にキーを置くだけで、登録済みのキーの置き換え（`set --replace`）と削除（`remove`）は断られ、利用者本人が打つこと

環境変数の表（`plugins/ndf/contracts/domains/env.json`）は、`REDMINE_URL` の行に `tmux_arg: false` を足し、説明に「tmux の引数と tmux の環境に載せず、レーンへは起動の値のファイルで渡す」を足す。`REDMINE_API_KEY` の行の説明の「無ければチケットを書かず、コピーを読むだけ」を「無ければキーのファイルを読む」に改める。表を変えたら `plugins/ndf/docs/contracts/env.md` を作り直す。表 `runtimes`（`plugins/ndf/contracts/domains/runtimes.json`）は、列 `child_marker_args` を足し、4 行に値を入れる（「AI の起動」の小見出し）。
