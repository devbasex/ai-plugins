# 並列開発計画: リポジトリに登録して別の PC で一時停止から再開し、ほかの人の計画を一覧で見られるようにする詳細設計（#5391）

元の設計書は次の 3 つである。

| 文書 | 中身 |
| --- | --- |
| [issue-5391-design.md](./issue-5391-design.md) | 設計書の本体 |
| [issue-5391-design-behavior.md](./issue-5391-design-behavior.md) | データ構造と処理の流れ |
| [issue-5391-design-decisions.md](./issue-5391-design-decisions.md) | 決定 |

この文書は、元の設計書の語と記号を説明せずに使う。それぞれの定義は次の場所にある。

| 語・記号 | 定義の場所 |
| --- | --- |
| 耐久ワークフロー・作業単位・オーガナイザーなど、並列開発計画の語 | 設計書の本体の「この設計で使う語」と「用語」 |
| I1〜I10 | 設計書の本体の「不変条件」 |
| E1〜E12 | 設計書の本体の「ドメインイベント」 |
| C3 | 設計書の本体の「人へ残す判断」の区分 |
| 決定 1〜15 | 決定の記録 |
| 受け入れ条件 1〜30 | 要求仕様書（[issue-5391-requirements.md](./issue-5391-requirements.md)）の「受け入れ条件」 |
| 段階 1〜4 | データ構造と処理の流れの「再開の手順」と「段階ごとの完了の条件」 |

## モジュールマップ

`*` は新設である。コードのパスは `plugins/ndf/src/ndf/` から、コントラクトのパスは `plugins/ndf/` から書く。

```text
progress/
├── registry/                  *
│   ├── __init__.py            *  登録の設定
│   ├── names.py               *  名前の規則（純粋）
│   ├── portable.py            *  持ち運べる形への変換（純粋）
│   ├── scan.py                *  公開の検査（純粋）
│   ├── lock_decide.py         *  ロックの判定（純粋）
│   ├── compare.py             *  再開の比較と承認対象（純粋）
│   ├── record.py              *  登録の控えと PC の識別値
│   ├── refs.py                *  git ref の読み書き
│   ├── lock.py                *  ロックの取得と解放
│   ├── export.py              *  書き出し
│   └── guard.py               *  マージと CD の直前のロックの確認
├── store_transfer.py          *  ステートマシンの一式の読み出しと取り込み
├── store.py                      種類を絞った最後の事象の読み出し
├── run.py                        工程の区切りでの停止
├── lane/{__init__,types,fold,waits,launch}.py
└── plan/
    ├── suspend.py             *  一時停止の進行と区切りの判定
    ├── importing.py           *  取り込み（段階 1〜3）
    ├── reconcile.py           *  再開の照合（段階 4）
    ├── listing.py             *  一覧
    └── {__init__,cli,cli_parser,run,run_decide,run_state,run_acts,deliver_decide,keep,keep_decide,wait,wait_decide,status_view,release_ports,release_settle,release_shared,release_assemble}.py
adapters/{github,github_queue,github_actions}.py
core/release_approval.py
domains/release/{cli,dispatch,dispatch_decide,approval_decide,land}.py
domains/{loop/cli,relay/cli,relay/hub,hooks/guards/launch_answer}.py
ci_cli.py / ci_queue.py
```

依存の向きは、次の上から下への一方向である。

1. エントリポイント（`plan/cli`・`progress/run`・`loop/cli`・`ci_cli`・`release/cli`）
2. `plan/{suspend,importing,reconcile,listing}`
3. `registry/{export,lock,guard}`
4. `registry/{refs,record}`
5. 純粋な判定（`names`・`portable`・`scan`・`lock_decide`・`compare`）

`registry/guard` は、計画の保留を書くために `plan/__init__` を呼ぶ。`plan/__init__` は今も `registry` を import していない。この設計で `plan/__init__` に足す関数でも `registry` を import せず、循環を防ぐ。`adapters/github` は `registry` を知らず、渡された確認の関数を呼ぶだけにする。

分け方の理由:

- 判定を純粋なモジュールに分けるのは、時刻・git・GitHub を差し替えずに表の組み合わせをテストするためである
- `store_transfer.py` を `store.py` から分けるのは、取り込みが事象の番号と時刻を保って書くためである。`append_events` は番号を振り直し、遷移を確かめるので使えない。`store.py`（963 行）も大きくしない
- 設計書の `importing.py` を `importing.py`（段階 1〜3）と `reconcile.py`（段階 4）に分ける。構成要素が 2 つで、照合は取り込まない再開でも呼ぶためである
- `lock.py`・`record.py`・`guard.py`・`compare.py` は、設計書の構造に詳細設計で足した。ロックの I/O・控え・直前の確認・比較は、呼び手が 2 つ以上あるためである
- 設計書が挙げていた `core/release_config.py` と `domains/release/land_judge.py` は変えない。直前の確認は `adapters/github` のフックに置き（決定 13）、`land_judge.approval_state` は今の形のまま照合から呼べる

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `progress/registry/__init__.py` | 新設 | 登録の設定を読む | `settings_roots` | `Settings` | `settings_of`（新設） |
| `progress/registry/names.py` | 新設 | 計画名を判定する | 無し | モジュール | `name_errors`（新設） |
| `progress/registry/portable.py` | 新設 | 識別子とパスを置き換える | `store_transfer` の型・`model` | `Here` | `to_portable`・`from_portable`（新設） |
| `progress/registry/scan.py` | 新設 | 公開してよい形にする | `adapters/secret_lines` | `Policy`・`Finding` | `inspect`・`redact_text`・`blocked_names`（新設） |
| `progress/registry/lock_decide.py` | 新設 | ロックの状態を判定する | 無し | `Lock` | `parse`・`judge`・`acquirable`（新設） |
| `progress/registry/compare.py` | 新設 | 手元と登録を比べる | `model` | `Relation` | `branch`・`relation`・`approval_digest`・`unverified`（新設） |
| `progress/registry/record.py` | 新設 | 控えと PC の識別値を持つ | `core/plan/files`・`identity` | `Record` | `load`・`save`・`pc_id`・`checks_lock`（新設） |
| `progress/registry/refs.py` | 新設 | git ref を読み、コミットして送る | `adapters/git`・`scan` | `RegistryRefs`・`Unreadable` | `push_target`・`heads`・`files`・`read_paths`・`commit`・`push`・`names`・`delete`（新設） |
| `progress/registry/lock.py` | 新設 | ロックを取り、手放す | `refs`・`lock_decide` | モジュール | `lock_commit`・`acquire`・`release`（新設） |
| `progress/registry/export.py` | 新設 | 内容を組んで送る | `store_transfer`・`portable`・`scan`・`refs`・`lock`・`record` | `Context`・`Content`・`Outcome` | `due`・`build`・`run_once`・`final`・`detach`（新設） |
| `progress/registry/guard.py` | 新設 | 送る直前にロックを確かめる | `lock_decide`・`record`・`adapters/github`・`plan` | モジュール | `attach`・`check`（新設） |
| `progress/store_transfer.py` | 新設 | 計画の下のステートマシンを読み書きする | `store` | `MachineRecord` | `read_tree`・`write_machine`（新設） |
| `progress/store.py` | 変更 | 事象の保存 | 今と同じ | モジュール | `read_last_of_kinds`（新設） |
| `progress/plan/suspend.py` | 新設 | 一時停止を進める | `export`・`plan`・`lane/launch`・`relay/stop_signal`・`adapters/git` | `Probe`・`Blocker`・`Gap` | `blockers`・`step`・`submodule_gaps`・`stop_reason`・`boundary_stop`（新設） |
| `progress/plan/importing.py` | 新設 | 登録から手元を作る | `refs`・`lock`・`portable`・`compare`・`record`・`store_transfer`・`worktree/create` | `ResumeResult` | `resume`・`relaunch_lane`・`placeable`・`place_handoffs`・`find_clone`・`lane_head`・`write_question`・`approved_digests`・`confirm_terminal`・`handover_targets`・`handover_answer`（新設） |
| `progress/plan/reconcile.py` | 新設 | GitHub と照合する | `adapters/github`・`land_judge`・`reopening`・`plan` | `Evidence` | `reconcile`・`approval_holds`・`passed_gates`・`lost_work`（新設） |
| `progress/plan/listing.py` | 新設 | 登録された計画を並べる | `refs`・`lock_decide` | `Entry` | `entries`・`expired`（新設） |
| `progress/plan/__init__.py` | 変更 | 計画の遷移 | 今と同じ | モジュール | `suspend_plan`・`finish_suspend`・`hold_plan`・`lift_hold`・`mark_detached`・`mark_reattached`・`resume_handover`（新設）、`start_plan`（変更） |
| `progress/plan/cli.py`・`cli_parser.py` | 変更 | `ndf lanes` のエントリポイント | 上の要素 | モジュール | `_cmd_suspend`・`_cmd_list`（新設）、`_check_start`・`_cmd_create`・`_cmd_request_answer`・`_cmd_request_close`・`_stop_at_boundary`（変更）、`_cmd_request_ask_handover`・`_cmd_request_confirm`・`_cmd_prune`（新設） |
| `progress/plan/{run,run_decide,run_state,run_acts}.py` | 変更 | 書き出しの時機と一時停止、承認を待っていたレーンの起動 | `export`・`suspend`・`importing` | `Export`・`SuspendStep`（新設の act） | `_after_observe`・`_end_of`・`_perform`（変更） |
| `progress/plan/{deliver_decide,keep,keep_decide,wait,wait_decide,status_view}.py` | 変更 | 足した状態の扱い | 今と同じ | モジュール | 状態の分岐（変更） |
| `progress/plan/{release_ports,release_settle,release_shared}.py` | 変更 | 送らなかった CD の起動と、CD の引き継ぎの保留 | `adapters/github` | `DispatchBlocked`（新設） | `handover_digest`（新設）、`dispatch`・`_dispatch_merge`・`_settle_seen`・`_after_dispatch`・`_stuck_reason`（変更） |
| `progress/lane/{__init__,types,fold,waits}.py` | 変更 | 足した事象の畳み込み | 今と同じ | `PlanView` に `hold`・`detached` | `_fold` の表・`_fold_closed`・作業単位の開始と起床の判定（変更） |
| `progress/lane/launch.py` | 変更 | レーンの起動 | 今と同じ | `LaneEnv`（新設） | `spawn`・`replace`・`_spawn_args`（変更） |
| `progress/run.py` | 変更 | `ndf progress next` | `suspend` | モジュール | next のエントリポイント（変更） |
| `domains/loop/cli.py` | 変更 | `ndf loop get` | `suspend` | モジュール | `_get`（変更） |
| `adapters/github.py` | 変更 | 本番へ届く要求の直前のフック | 無し | `GitHub`・`LandingRefused`（新設） | `landing`（新設）、`_send_rest_merge`・`_send_admin_merge`（変更） |
| `adapters/{github_queue,github_actions}.py` | 変更 | 同上 | `github` | モジュール | `put_in_queue`・`update_ref`・`dispatch_workflow`（変更） |
| `ci_cli.py`・`domains/release/cli.py` | 変更 | 確認を付けた `GitHub` を渡す | `guard` | モジュール | `_hub`・`main`（変更） |
| `ci_queue.py` | 変更 | 送らなかった予約の記録を消す | 今と同じ | モジュール | `_put_in_queue`（変更） |
| `core/release_approval.py` | 変更 | 送らなかった応答の記録 | 無し | `DispatchResult` | `render_dispatch_unsent`（新設）、`_dispatch_of`（変更） |
| `progress/plan/release_assemble.py` | 変更 | CD の引き継ぎの保留を、組み立ての世代と再発見した版上げの PR へ移す | 今と同じ | モジュール | `_assembling_seen`・`_plan_ended`（変更） |
| `domains/release/land.py` | 変更 | 渡された HEAD と PR の今の HEAD が同じときだけマージする | 今と同じ | モジュール | `release-steps merge` の `--expected-head`（変更） |
| `domains/release/{approval_decide,dispatch_decide,dispatch}.py` | 変更 | 送らなかった試行を数えない | `release_approval` | `DispatchSlots` | `next_turn`（新設）、`segment`・`send_once`・`_replacement`（変更） |
| `domains/relay/{cli,hub}.py` | 変更 | 登録の保存先をレーンの環境へ渡す | 今と同じ | モジュール | spawn の引数・`spawn_env`（変更） |
| `domains/hooks/guards/launch_answer.py` | 変更 | 再開の承認の回答を記録する | `launch_records` | モジュール | `check`（変更） |

コントラクト・文書・テストで触るファイルは、設計書の「設計の結果」に挙げる。CD の workflow（`.github/workflows/release-cd.yml` と、利用先へ配る CD の workflow の雛形）も変える（下の「取り込み」の関数の仕様の表の「CD の workflow」の行）。

## 登録の設定

満たす決定: 決定 11、受け入れ条件 28

分け方の理由: 読み口を 1 つにし、無効の判定を呼び手ごとに書かないためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `settings_of` | `progress/registry/__init__.py` | 新設 | `settings_of(cwd: Path) -> Settings` | `.ndf/project.json` の `parallel.registry` を `Settings(enabled, publish: frozenset[str], cross_repo: dict[str, frozenset[str]])` にする |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `settings_of` | 設定を読めない | JSON が壊れている・型が違う | 読み口 | 呼び手へ返す（無効にしない） | CLI は `precondition`、耐久ワークフローは `registry_failed` | 直して打ち直せる |

読めない設定を無効と扱わないのは、無効と扱うと、登録を無効にしたときの処理（登録を外す移行。登録に「外した」と書いてロックを手放す）が走り、ほかの PC から再開できなくなるためである。項目が無いときだけ無効にする。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `settings_of` | `settings_roots.ndf_settings_path`・`settings_file_at`、`command.PROJECT_FILE` | `settings_roots.py` を読んだ | 使う。足すのは項目の取り出しだけ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `settings_of` | 3 項目を読む | ファイルが無い・`parallel` が無いと無効 | 壊れた JSON は無効にせず失敗 |

## 名前の規則

満たす決定: 決定 11、受け入れ条件 2、3

分け方の理由: 登録の有無と認証ユーザーを引数で受ける純粋な関数にし、`ndf lanes init`・`ndf lanes start` と、単独のスプリント実行計画（並列開発計画のファイルを書かずに、スプリント実行計画の JSON だけを `ndf lanes init` か `ndf lanes start` に渡して作る計画）を作る経路が、同じ判定を呼ぶためである。呼ぶのは新しい計画を作る経路だけで、既にある計画には当てない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `name_errors` | `progress/registry/names.py` | 新設 | `name_errors(name: str, login: Optional[str], taken: bool) -> list[str]` | 合わない理由と正しい形の例を返す（空なら合格） |

形は `<login の小文字>-<YYYYMMDD>-<主題>` である。login は `-` を含みうるので、区切り直さず login の頭の一致で見る。主題は英小文字・数字・`-`・`.` で、全体が git ref の名前として使えることも見る。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `name_errors` | 認証ユーザーが取れない | `login` が None | 先頭 | 理由を返す | `invalid`（`cause.detail` に理由と例） | 何も作らない。認証後に打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `name_errors` | 計画名の検査は `plan.make_plan` の入力の検査、認証ユーザーは `GitHub.viewer` | `grep -n 'def ' progress/plan/__init__.py adapters/github.py` | 日付と作った人を持つ名前の規則は無いので新設。login は `viewer` で取る |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `name_errors` | 合う名前は空 | `-` を含む login・うるう日 | 実在しない日付・別の人・登録済み・login が None |

## 持ち運べる形への変換

満たす決定: 決定 3、受け入れ条件 15

分け方の理由: 変換は DB に触らず `MachineRecord` の並びを受けて返す。往復して元に戻ることを DB 無しで確かめるためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `read_tree` | `progress/store_transfer.py` | 新設 | `read_tree(conn, plan_id: str) -> list[MachineRecord]` | 計画と `parent_id` でつながる下のステートマシンの本体・定義・事象を読む |
| `write_machine` | `progress/store_transfer.py` | 新設 | `write_machine(conn, record: MachineRecord) -> int` | 手元に無い番号の事象を、番号と時刻を保って書き、書いた件数を返す |
| `to_portable` | `progress/registry/portable.py` | 新設 | `to_portable(records, here: Here) -> tuple[list[MachineRecord], list[tuple[str, str]]]` | 絶対パスと `repo` 列を置き換え、`origin_keys` を返す |
| `from_portable` | `progress/registry/portable.py` | 新設 | `from_portable(records, origin_keys, here: Here) -> tuple[list[MachineRecord], set[str]]` | この PC の値へ戻し、clone の無いリポジトリの名前を返す |

- `write_machine`
  - 事前条件: 呼び手がトランザクションを開き、`compare.relation` が追記か置き換えと判定している
  - 事後条件: 同じ内容を 2 回渡しても事象の数は変わらない
  - 副作用: DB の書き込み

置き換えるのは次の 4 つである。

- 識別子の中の `:<12 桁>:`（本体の `id`・`parent_id`・事象の中身・`dedupe_key` の文字列すべて）
- `repo` 列
- パスのうち、メインディレクトリ（clone した場所）までの頭の部分
- 別のリポジトリのレーンの `repo`

clone の無いリポジトリのハッシュを持つステートマシンは、次のように扱う。

- 取り込み: 取り込まない。そのレーンは `lane_repo_missing` で起動せず、登録の控えの `skipped` にパスを残す。仮の識別子で取り込むと、clone した後に同じステートマシンが 2 つになるためである
- 書き出し: そのレーンが登録に含める条件（I3）を満たす間は、そのレーンのファイルを作り直さない。前回受け付けられたコミット（親）の tree にあるファイルを、そのまま引き継ぐ
- clone した後の再開: 手元に無いステートマシンの追記として取り込む

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `write_machine` | 知らない事象の種類 | 新しい NDF が書いた | 書く前 | 止める（全体を巻き戻す） | `precondition`（`written_by` のバージョン） | DB は変わらない。更新して打ち直せる |
| `from_portable` | `origin_keys` に無いハッシュ | 登録が壊れている | 置き換え | 止める | `work_stopped` | DB に書く前なので打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read_tree` | `store.read_machine`・`read_definition`・`read_events` | `grep -n '^def ' progress/store.py` | 使う。足すのは子をたどる処理だけ |
| `write_machine` | `store.append_events`・`create_machine`・`_insert` | 同上 | `append_events` は番号と時刻を保てない。`_insert` を使う |
| `to_portable`・`from_portable` | `model.machine_id`・`command.repo_id` | `grep -rn 'def machine_id\|def repo_id' progress` | ハッシュと `repo` の求め方に使う。置き換えは無いので新設 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_tree` | 計画・レーン・スプリント・開発ループを読む | 子の無い計画 | — |
| `write_machine` | 番号と時刻が保たれる | 2 回目は 0 件 | 知らない種類で何も書かれない |
| `to_portable`・`from_portable` | 別の場所と URL の形へ往復し、`repo` が `repo_id()` と一致 | パスが根そのもの・clone の無いリポジトリ | 知らないハッシュ。取り込んだ計画を `status`・`report`・`wait` で読める |

## 公開の検査

満たす決定: 決定 6、受け入れ条件 26、27

分け方の理由: 次の 3 つは、失敗したときの扱い（伏せて送る / 送らない）が違うためである。

- 値の置き換え（`redact_text`）
- 区分と除くレーンの判定（`inspect`）
- 置き換えられない名前の判定（`blocked_names`）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `redact_text` | `progress/registry/scan.py` | 新設 | `redact_text(text: str) -> tuple[str, list[str]]` | 秘密の形・メールアドレス・絶対パスを `{withheld:<種類>}` にし、種類を返す |
| `blocked_names` | `progress/registry/scan.py` | 新設 | `blocked_names(strings: Iterable[str]) -> list[str]` | git ref の名前・パス・メッセージのうち検査に通らない種類を返す |
| `inspect` | `progress/registry/scan.py` | 新設 | `inspect(content: Content, policy: Policy) -> Inspected` | 除くレーンを外し、承認の無い区分を伏せ、値を置き換え、残りを探し直す |

`Policy` は、`publish`・`cross_repo`・別のリポジトリのレーンのリポジトリごとの公開の範囲を持つ。計画の保存先の公開の範囲は持たない。保存先が公開でも非公開でも、`publish` で承認された区分だけを送るためである（データ構造と処理の流れの「公開する値の扱い（I9）」）。非公開の間に全区分を送ると、後から保存先を公開に変えたときに、その書き出しのコミットが記録の git ref の履歴に残ったまま閲覧者に読める。後から伏せ字で組み直しても、過去のコミットは消えない。別のリポジトリのレーンのリポジトリの公開の範囲は、呼び手（`export.build`）が `GET /repos/{repo}` の `visibility` で読む（I3）。

別のリポジトリの公開の範囲の照会は、記録の git ref へ内容を送る周回にだけ行う。ロックだけを更新する周回と何も送らない周回では照会しない。ロックの中身（`lock.json`）は公開の範囲で変わらず、新しい内容を送らない周回では、照会しても送る値が変わらないためである。判定の順序は次のとおりである。

1. 登録の控えに残した前回の公開の範囲で内容を組み、内容の識別値を求める
2. 識別値が前回受け付けられた値と同じなら、照会せずにロックだけの更新か何もしないへ進む
3. 違えば、送る直前に、含める候補の別のリポジトリを 1 件 1 回ずつ照会する。同じ書き出しの中では、同じリポジトリを 2 回照会しない
4. 照会の結果が控えの値と違えば、新しい範囲で内容を組み直してから送る。組み直しでは照会しない。控えの値は、送りが受け付けられたときに更新する

控えに前回の値が無いとき（初めての書き出し・控えの作り直しの後）は、1 の前に 3 の照会を行う。照会の回数は、内容を送る周回ごとに、別のリポジトリの件数が上限で、別のリポジトリのレーンが無い計画では 0 回である。別のリポジトリが公開から非公開に変わっても内容が変わらない間は送らないので、変わった範囲で何かが新しく送られることは無い。

項目の分類は、事象の種類とキーから区分（決まった形・`names`・`handoff`・`requests`・`reasons`）を引く 1 つの表に持つ。**表に無い文字列は、保存先の公開・非公開によらず、自由記述の 3 区分（`handoff`・`requests`・`reasons`）がすべて設定 `parallel.registry.publish` で承認されたときだけ送る。** 後から足された項目が、分類を忘れたまま公開されないためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `inspect` | `names` が未承認 | I9 | 先頭 | 何も送らせない | `registry_failed`（`names_not_approved`） | 手元は進む。承認後の周回で送る |
| `inspect` | 除くレーンの名前が置き換え後も残る | 構造の外の参照 | 探し直し | 何も送らせない | `registry_failed`（場所だけで値は出さない） | 次の周回でやり直す |
| `blocked_names` | 名前が検査に通らない | 主題などに秘密の形 | push の前 | 全体を送らない | `registry_failed`（`name_withheld`） | 手元は進む |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `redact_text`・`blocked_names` | `adapters/secret_lines` の `SECRET_VALUE`・`ASSIGNED_SECRET`・`redact`、`adapters/run_log` の鍵のブロックのマーカー | `grep -rn 'SECRET_VALUE\|_KEY_BEGIN' .` | 秘密の形の規則は使う。`redact` は行単位で、`SECRET_VALUE` は鍵の `BEGIN` の行しか当たらないので、鍵は `END` までをまとめて伏せる。メールアドレスと絶対パスの規則を足す |
| `inspect` | 区分と除くレーンで伏せる処理 | `grep -rn 'withheld' .` | 無いので新設 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `redact_text` | 3 種類を伏せる | 複数行の鍵・`{main}`（持ち運べる形への変換がメインディレクトリまでの部分を置き換えたマーカー）で始まる値は伏せない | 伏せた後の文に元の値が無い |
| `blocked_names` | 通る名前は空 | 主題にメールアドレスの形 | トークンの形を含む git ref の名前 |
| `inspect` | 保存先が非公開でも、`publish` で承認された区分だけを送る（`publish` が空なら何も送らない） | 表に無いキー・除くレーンが 1 本で自由記述を全部伏せる・`names` だけを承認したレーンを含めると、計画の全体の引継ぎ文書とほかのレーンの文書の自由記述も伏せる | `names` 未承認・git ref が残る |

## 登録の読み書き

満たす決定: 決定 1、2、4、受け入れ条件 6、23

分け方の理由: git を呼ぶ箇所を 1 つにし、強制の指定と削除の経路を持たないこと（I4）と、公開用の author・committer（I8）をここだけで保証するためである。

テストは、送り先の確かめと送る処理を分けて試す。`git_remote.push_url` は GitHub の URL の形しか受け付けず、手元の bare リポジトリのパスは不一致になるためである。

- 送り先の確かめ（`push_target`）は、`Git` の応答（`remote`・`push_urls`・`rewrites_again`）を差し替えて試す。不一致・`GitError`・認証情報を含む URL・別のリポジトリの `pushurl` を、git を起動せずに確かめる
- 送る処理（`push`）は、手元の bare リポジトリをリモートにして試す。`RegistryRefs` は確かめの関数を引数で受け取り、テストだけが bare リポジトリのパスを返す関数を渡す。本番の既定は `push_target` で、確かめにローカルパスを許す分岐を足さない

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `RegistryRefs.heads` | `progress/registry/refs.py` | 新設 | `heads(plan: str) -> tuple[Optional[str], Optional[str]]` | 記録とロックの git ref の最新を読む |
| `RegistryRefs.files` | 同上 | 新設 | `files(commit: str) -> dict[str, tuple[str, bytes]]` | 取得して、パス → モードと中身を返す |
| `RegistryRefs.commit` | 同上 | 新設 | `commit(files, parent: Optional[str], message: str) -> str` | 公開用の値でコミットし、読み直して確かめる |
| `push_target` | 同上 | 新設 | `push_target(git: Git, repo: str) -> tuple[Optional[str], list[str]]` | `git_remote.push_url` を呼び、確かめの途中の `GitError` も理由の付いた不一致（None, 理由）に変える。理由はリモートの名前・直す設定のキー・決まった文だけで作り、設定の値（URL）と例外の原文を入れない。登録の push と一時停止の作業ブランチの push の両方が使う唯一の確かめ |
| `RegistryRefs.push` | 同上 | 新設 | `push(updates: Mapping[str, str]) -> Pushed` | 送り先を `push_target` で計画の保存先だと確かめ、その URL へ `--no-follow-tags --recurse-submodules=no` で直接送る。2 件なら `--atomic` で fast-forward し、受け付け・拒否・不明・送り先の不一致を返す |
| `RegistryRefs.names` | 同上 | 新設 | `names() -> list[tuple[str, Optional[str], Optional[str]]]` | 登録された計画名と 2 つの最新を返す |
| `RegistryRefs.read_paths` | 同上 | 新設 | `read_paths(commits: Sequence[str], paths: Sequence[str]) -> dict[tuple[str, str], Optional[bytes]]` | 渡したコミットをまとめて 1 回の `git fetch` で取得し、指定したパスのファイルだけを 1 回の `git cat-file --batch` で読む。コミットの全ファイルを展開しない |

- `push`
  - 事前条件: コミットは `commit` で作ったもの
  - 事後条件: 受け付けは、送ったすべての git ref に成功が返ったときだけ
  - 副作用: リモートへの push

git の返り値の読み方は、2026-12-07 に git 2.53 と bare リポジトリで確かめた。git ref が無い `ls-remote` は終了コード 0 で出力が空、接続できないと 128 である。`push --porcelain --atomic` は片方が fast-forward でないと終了コード 1 で両方に `[rejected]` を返す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `heads`・`files`・`names`・`read_paths` | 読めない | 通信・認証 | 終了コード | `Unreadable` を送出（「無い」にしない） | 呼び手による（`work_stopped` か `registry_failed`） | 打ち直せる |
| `commit` | 値が合わない | 利用者の Git の設定が混ざった | 読み直し | 送らない | `registry_failed` | 作ったオブジェクトは参照されない |
| `push` | 拒否・応答なし | fast-forward でない・通信 | `--porcelain` の行 | 呼び手が git ref を読み直す | 呼び手による | 打ち直せる |
| `push`・`push_target` | 送り先が計画の保存先でないか、確かめられない | `pushurl`・`insteadOf`・`pushInsteadOf`・push の URL が複数・リモートが無く `git remote get-url` が `GitError` | 送る前の `push_target`（例外もここで不一致に変える） | 何も送らない（読み直さない） | `registry_failed`（`push_target_mismatch`） | 設定を直して打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `heads`・`files`・`names`・`read_paths`・`commit`・`push` | `adapters/git.Git`（`run`・`run_bytes`・`attempt`・`fetch`・`remote`、`env`）、`git_isolated.isolated_env` | `grep -n 'def ' adapters/git*.py` | `Git` を使い、author・committer は `env` で渡す。ブランチの外の git ref を組んで送る操作は無いので新設 |
| `push` の送り先の確かめ | `adapters/git_remote.push_url`（`release_ports.delete_branch` が使う） | `adapters/git_remote.py` と `progress/plan/release_ports.py` を読んだ | `push_target` で包んで使う。一時停止の作業ブランチの push（`suspend.step`）も、レーンのリポジトリを対象に `push_target` で確かめ、登録の push と同じ `--no-follow-tags --recurse-submodules=no` で送る（`units_sync` の push と同じ形）。サブモジュールは `suspend.submodule_gaps` が push の前に確かめる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `heads`・`names` | 2 つの最新を返す | git ref が無い | 接続できないと `Unreadable` |
| `files` | 作った内容と一致 | シンボリックリンクのモードを返す | 無いコミット |
| `commit` | 利用者の設定のメールアドレスと署名が入らない | 親の無いコミット | 検証に合わないと失敗 |
| `push` | bare リポジトリで 2 つが進む。手元のタグとサブモジュールのコミットが送られない（`push.followTags`・`push.recurseSubmodules=on-demand` を設定しても） | 同じ名前の新規作成は拒否 | 片方が古いと両方拒否 |
| `push_target` | `Git` の応答を差し替え、GitHub の URL 1 件なら URL を返す | — | `pushurl` が別のリポジトリ・URL が複数・`git remote get-url` の `GitError` で不一致と理由を返す。`https://<トークン>@github.com/...` の `pushurl` では、理由と `registry_failed`・`suspend_blocked` の結果 JSON のどこにもトークンと URL が現れず、設定のキー `remote.<名前>.pushurl` が現れる。`url.https://<トークン>@github.com/.insteadOf` の読み替えでも、結果 JSON には `url.<伏せ字>.insteadOf` だけが現れ、トークンと URL が現れない |

## 計画のロック

満たす決定: 決定 2、10、13、受け入れ条件 19、20、21、23

分け方の理由: 判定（`lock_decide`）・ロックの I/O（`lock`）・控え（`record`）・直前の確認（`guard`）は呼び手が違う。直前の確認は本番へ届く要求のフック 1 つ（`GitHub.landing`）に集め、経路ごとに確認を書かない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `parse` | `progress/registry/lock_decide.py` | 新設 | `parse(text: str) -> Lock` | `lock.json` を読む（`released_by`・`handover_from` を含む） |
| `judge` | 同上 | 新設 | `judge(lock: Optional[Lock], own: str, now: datetime, ttl: timedelta) -> str` | `none`・`released`・`own`・`own_expired`・`other`・`other_expired` を返す |
| `acquirable` | 同上 | 新設 | `acquirable(state: str, force: bool) -> bool` | 取ってよいか（`other` だけは `force` が必要） |
| `load`・`save` | `progress/registry/record.py` | 新設 | `load(directory: Path) -> Record`・`save(directory, record) -> None` | 控え `registry.json` を読み書きする |
| `pc_id` | 同上 | 新設 | `pc_id() -> str` | 状態の保存先の UUID を返し、無ければ作る |
| `checks_lock` | 同上 | 新設 | `checks_lock(record: Record) -> bool` | 一度受け付けられ、外し終えていないなら真。外し終えた後に再登録が受け付けられた（`plan_reattached` を書いた）なら、再び真 |
| `lock_commit` | `progress/registry/lock.py` | 新設 | `lock_commit(refs, parent, holder: Holder, held: bool, now, released_by: Optional[str] = None, handover_from: Optional[str] = None) -> str` | ロックの子のコミットを作る |
| `acquire` | 同上 | 新設 | `acquire(refs, plan, holder, now, ttl, force, resuming: bool) -> Acquired \| Held` | ロックを読んで判定し、判定に使ったロックのコミットを親にして保持を push する。`resuming` が真なら、取得のコミットの `handover_from` を親から決める（データ構造と処理の流れの「引き継ぎの疑いの見分け方」の表）。断られたら読み直して判定し直す。`Acquired` は `handover_from` を持つ |
| `release` | 同上 | 新設 | `release(refs, plan, parent: str, holder, now, released_by: str, handover_from: Optional[str] = None) -> bool` | 自分の保持のコミットを親にして、解放のコミットを push する。`released_by` は `final_export`・`resume_gate`・`resume_abort`・`detach` のどれかで、ほかの値は `ValueError` にする。`final_export` 以外では、取得のコミットの `handover_from` を写す（空なら空） |
| `attach` | `progress/registry/guard.py` | 新設 | `attach(hub: GitHub, env: Mapping[str, str], cwd: Path) -> GitHub` | 確認が必要な呼び出しなら `landing_check` を付けて返す |
| `check` | 同上 | 新設 | `check(plan_hub: GitHub, plan: str, own: str, ttl, now) -> None` | ロックを GraphQL で 1 回読み、自分の期限内の保持でなければ `LandingRefused` |
| `GitHub.landing` | `adapters/github.py` | 新設 | `landing() -> GitHub` | `landing_check` があれば `sending_once(landing_check)` を返し、無ければ自身を返す |
| `put_in_queue`・`update_ref` | `adapters/github_queue.py` | 変更 | 変えない | 送る側を `landing()` にする |
| `dispatch_workflow`・`_send_rest_merge`・`_send_admin_merge` | `adapters/github_actions.py`・`adapters/github.py` | 変更 | 変えない | 同上 |
| `dispatch` | `progress/plan/release_ports.py` | 変更 | 変えない | `merge` のステップのときだけ確認を通し、`LandingRefused` を `DispatchBlocked` にする |
| `_put_in_queue` | `ci_queue.py` | 変更 | 変えない | 送らなかった予約の記録を `_discard` で消してから送出する |
| `send_once` | `domains/release/dispatch.py` | 変更 | 変えない | 番号を `next_turn` で取り、送らなかった応答を残す |
| `render_dispatch_unsent` | `core/release_approval.py` | 新設 | `render_dispatch_unsent(intent: DispatchIntent, reason: str) -> str` | 状態の代わりに「送らなかった」と理由を持つ応答の記録を作る |
| `DispatchSlots.next_turn` | `domains/release/approval_decide.py` | 新設 | `next_turn(slot: str) -> int` | 送らなかったものを含む全部の意図の次の番号を返す |
| `DispatchSlots.segment` | 同上 | 変更 | 変えない | 送らなかった意図を外す（`used`・待ち・期限に数えない） |
| `_dispatch_merge` | `progress/plan/release_settle.py` | 変更 | 変えない | `DispatchBlocked` を試行に数えず `release_unsent` を書く。引き継ぎの保留の間に送るときは、記録を書く排他の中で送信の許可の 3 つの条件（この PC で書いた閉じる事象・この PC の回答の記録の最後の肯定・ダイジェストの一致）を確かめ直し、`release_dispatched` に `handover_resume`（使った許可のダイジェスト）を書き、起動の入力に `expected_head`（許可のダイジェストに入れた承認した HEAD）を足して送る。`release_unsent` の `stage` は、直前のロックの確認で送る前に止めたら `before_send`、GitHub へ送った後に `PortError` で断られたら `after_send` にする。CD の workflow が入力 `expected_head` を持たなければ、引き継ぎの再開の送信をせずに止める |
| `_observe_run` | `progress/plan/release_settle.py` | 変更 | 変えない | 取り込んだ範囲（`plan_imported`）にある `release_dispatched` では、一覧への反映の待ちの起点を、記録の `at` と取り込んだ時刻の遅い方にする |
| `_settle_seen` | `progress/plan/release_settle.py` | 変更 | 変えない | 承認のリクエストが指す PR の CD の引き継ぎの保留（`handover_held`）と、残っている送信の許可（`handover_allow`。人の再開のダイジェスト）を観測に足す |
| `_after_dispatch` | 同上 | 変更 | 変えない | 送信（`merge`）を返す前に `handover_held` を見る。保留の間は、送信の許可があるときだけ `merge` を返し、ほかは `stuck` を返す。起動の記録の有無（初回の送信か送り直しか）と、試行の回数が上限（`attempt_limit`）に達しているかによらず、この判定を先にする。待ち（`wait`）と結果の記録は変えない |
| `_stuck_reason` | 同上 | 変更 | 変えない | 引き継ぎの保留で止めたときは、新しい理由の文 `HANDOVER_HELD` とダイジェストを返す。文は、起動の記録が欠けうることと、実行の一覧を確かめ、人の回答の後に `--resume-handover` で閉じる手順を案内する |
| `handover_digest` | 同上 | 新設 | `handover_digest(plan: str, stuck: str, ready: lane.Request, last_dispatch: Optional[str], cancelled_run: Optional[str]) -> str` | 計画名・止まりのリクエスト・承認のリクエスト・PR の番号・承認した HEAD（`recorded_head`）・承認資料のダイジェスト・その PR に記録された最後の試行の起動の識別子・止まりの知らせが持つ取り消された実行の ID（無ければ空）から、再開の承認対象のダイジェストを求める（`launch_records.canonical_sha`）。観測した HEAD は使わない。ダイジェストの入力を定義するのはこの関数だけで、`_stuck_reason`（止まりの知らせ）・`_cmd_request_ask_handover`（質問の登録）・`resume_handover`（回答の検証）・`_dispatch_merge`（送信の直前の照合）は、どれもこの関数で求める |
| `resume_handover` | `progress/plan/__init__.py` | 新設 | `resume_handover(conn, pid: str, key: str, reason: str, digest: str, answered: Callable[[str], Optional[Answer]]) -> None` | 保留の PR を指す開いた `release_stuck` を、止まりの理由によらず閉じる（引き継ぐ前から開いていた止まりを含む）。`answered` が返す、同じダイジェストで最後に記録された回答が肯定のラベル（`HANDOVER_RESUME`）で、今の値から求め直したダイジェストと一致するときだけ、`request_closed` を `human` として書き、中身に `resume_handover`（ダイジェスト）と `answer`（回答の記録の位置）を載せる。止まりが `cancelled_run` を持てば、`resume_run` にその ID も載せる。回答が無い・否定のラベル・合わないなら `Refused`。`registry` を import しないため、記録の読み口は呼び手が渡す |
| `_cmd_request_close` | `progress/plan/cli.py`・`cli_parser.py` | 変更 | `--resume-handover <ダイジェスト>` を足す | `importing.handover_answer` で人の回答の記録を引いて `resume_handover` を呼ぶ。断られたら `gate` を返す。`--resume-run` と同時には指定できない |
| `_cmd_request_ask_handover` | 同上 | 新設 | `ndf lanes request ask-handover <計画> <止まりのリクエスト>` | `importing.write_question` で質問を `resume-questions.jsonl` に登録する。人のいる会話（`launch_records.unattended` が偽）では会話の id も一緒に登録し、`AskUserQuestion` に渡す質問の中身を返す。対象は、保留の PR を指す開いた `release_stuck` で、止まりの理由は問わない。質問の本文には、リポジトリ・PR の番号と URL・承認した HEAD・承認の対象のダイジェスト・記録にある最後の試行とそれに結び付いた実行の状態・取り消された実行の ID・確かめられないこと・CD の workflow の実行の一覧の URL・再起動を選ぶと何が起きるかを必ず入れる（データ構造と処理の流れの「人の再開の記録」の表）。選択肢は肯定のラベル `HANDOVER_RESUME`（CD を 1 回だけ起動し直す）と否定のラベル（起動し直さない）の 2 つ。人のいない会話でも質問は登録し、`AskUserQuestion` では問わずに、人が自分の端末で `ndf lanes request confirm` を打つ手順を `gate` で示す（Codex・Factory からの再開） |
| `_fold_closed` | `progress/lane/fold.py` | 変更 | 変えない | `resume_handover` を持つ閉じる事象は、承認のリクエストに送信の許可の候補（`handover_allow` にダイジェストと、取り込んだ範囲の中かどうか）を置く。取り込んだ範囲の中の事象は、許可として使えない印を付ける。試行の回数を 0 に戻さず、`RESUMED`・`RESUMED_RUN` も立てない。`resume_handover` と `resume_run` を両方持つ閉じる事象は、送信の許可の候補に加えて、既存と同じく `RESUMED_RUN` にその実行の ID を置く。`resume_run` だけを持つ閉じる事象は今と同じで、保留を解かない |
| `_fold`（`release_handover_held`・`release_dispatched`・`release_unsent`） | 同上 | 変更 | 変えない | `release_handover_held` は、重複のキー（対象の種類 `pr` か `generation`・PR のリポジトリと番号か世代の ID・元の保持者・固定した記録のコミット）が同じ事象を 1 つに畳み、計画に PR ごとの `handover_held`（理由・元の保持者・登録にだけあった試行）か、組み立ての世代ごとの保留を置く。PR の保留は、同じ PR を指すすべての承認のリクエスト（後で開いたもの・開き直したものを含む）に効かせる。`handover_resume` を持つ `release_dispatched` は、同じダイジェストの `handover_allow` を使ったものとする。`release_unsent` は起動の記録を前の値へ戻し、`stage` が `before_send` のときだけ `handover_allow` も戻す。保留は、その PR が本番ブランチへ入った観測（`landed`）でだけ終わる。その後の後処理の起動し直しは、既存の判定（`post_done`・`cancelled_run`・起動の上限）に任せる。PR が閉じた止まりでは終えず、同じ PR が開き直されれば保留のまま扱う |
| `spawn`・`replace` | `progress/lane/launch.py` | 変更 | 引数に `registry: Optional[LaneEnv] = None` を足す | レーンの環境へ計画の保存先と控えの場所を渡す |

- `check`
  - 事前条件: `GitHub` が書き込みの順番（throttler）を取った後、要求を送る直前に呼ぶ
  - 照会: 計画の保存先のリポジトリに、`repository(owner:, name:) { object(expression: "refs/ndf/locks/<計画名>:lock.json") { ... on Blob { text } } }` を 1 回打ち、Blob の本文（`text`）を `parse` で読む。ブランチの照会と同じ `repository.ref(qualifiedName:)` は使わない。GraphQL の `ref` はブランチとタグしか引けず、専用の git ref では null を返すためである（2026-12-08 に非公開の検証用リポジトリで確かめた。設計書の「配布前の確認」）
  - 断る条件: `object` が null（ロックの git ref か `lock.json` が無い）・Blob でない・`text` が null か空（バイナリか大きすぎる本文）・`parse` が失敗した、のどれかなら、保持と期限を確かめられないので `LandingRefused` を送出し、要求を送らない
  - 事後条件: 戻ったなら、読んだ時点で自分の期限内の保持
  - 副作用: GraphQL の読み出し 1 回
- ロックと記録のコミットの親
  - 取得（`acquire`）は、取得してよいかを判定したときに読んだロックのコミットを親にする
  - 更新・書き出し（`run_once`・`final`・`detach`）・解放（`release`）は、控えにある、最後に受け付けられた自分のコミットを親にする。記録の側も、最後に受け付けられた記録のコミットを親にする
  - push を断られたか応答が無いときに読み直した値は、受け付けの判定と `lock_lost` の判定にだけ使う。読み直した別の PC のコミットを親にして送り直さない
- `acquire`・`release`・`pc_id`・`save`
  - 事後条件: `acquire`・`release` は push の受け付けを確かめた結果だけを成功にする
  - 副作用: リモートの git ref か、状態の保存先と控えのファイル

詳細設計で決めたことは次のとおりである。

- **レーンの環境変数**: 計画名は今の `NDF_RELAY_PLAN` を使い、次の 2 つを足す。
  - `NDF_PLAN_REGISTRY_REPO`: 計画の保存先の `<所有者>/<リポジトリ>`
  - `NDF_PLAN_REGISTRY_DIR`: `registry.json` を持つディレクトリ

  `ndf relay spawn --registry-repo --registry-dir` で常に渡し、実行中に登録を有効にしても起動し直さずに確かめられるようにする。更新前の NDF が起動したレーンは、起動し直すまで値を持たない
- **番号の取り方**: 今の `used(slot) + 1` のままだと、送らなかった意図を数えない分だけ打ち直しが同じ番号になり、`first_per_key` が後の記録を無効にする。そこで番号だけは全部の意図から取る
- **まとめたリリースの事象**: まとめたリリース（複数の PR をまとめた承認の後に、耐久ワークフローが `release_settle._dispatch_merge` で CD を起動する経路）で、ロックの確認のために送らなかった起動は、事象 `release_unsent` に記録する。中身は起動の識別子・理由・その前の起動の記録である。事象を畳み込むと、リクエストの起動の記録はこの事象の前の値へ戻る。そのため、送らなかった起動は起動の回数に入らず、`attempts_of` と待ちの判定は変えなくてよい。次の起動は、この事象より後のロックの更新が受け付けられるまで行わない。同じ事象が積み上がるのを防ぐためである
- **`LandingRefused` は `GitHubError` の下に置かない**: `send_guarded` の送り直しに拾われないようにするためである
- **CD の引き継ぎの保留**: 保留は、起動の可否の判定（`_after_dispatch`）で、起動の記録の有無より先に見る。既存の `unlinked` は起動の記録がある前提の状態で、記録の無いリクエストでは `_after_dispatch` が `unlinked` を見る前に送信へ進む。そのため、`_observe_merge` から `unlinked` を返す形にはしない。再開も、既存の `resume_cancelled`（実行 ID の一致だけを確かめ、`organizer` として書く）とは別の `resume_handover` にする。人の回答は、`ask-handover` で登録した質問への肯定の回答だけを数える。送る HEAD は、CD の workflow が承認した HEAD と照らす既存の判定で縛る（データ構造と処理の流れの「起動の記録が欠けうる引き継ぎでは自動で起動しない」）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `parse` | 項目の欠け | 壊れた `lock.json` | 読み | `ValueError` | 呼び手は「読めない」と扱う | — |
| `load` | 控えが壊れている | 手作業の編集など | 読み | 空と扱わず呼び手へ返す | `work_stopped` | 直して打ち直す |
| `save`・`pc_id` | 書けない | ディスク・権限 | 書き込み | 呼び手へ返し、push しない | `registry_failed` | `write_json` の置き換えなので半端に残らない |
| `acquire` | ほかの PC の期限内の保持・push の拒否 | I1 | 判定と読み直し | `Held` を返す | `gate`（持ち主・人・最後の更新） | `--force` で打ち直せる |
| `release` | fast-forward できない | ロックを取られた | 読み直し | 偽を返す | `lock_lost` | 何も変えない |
| `check` | ほかの PC の保持 | `lock_lost` | 判定 | `LandingRefused`、`hold_plan(lock_lost)` | `refused` | 保留を書けなくても送らない |
| `check` | 期限切れ・読めない・項目の欠け・`object` が null か Blob の本文が無い | 通信・更新の遅れ・ロックの git ref が無い | 判定 | `LandingRefused` | 一時的な失敗の結果 | 打ち直せる |
| `attach` | 控えを読めない | 同上 | 読み | 必ず断る確認を付ける | `LandingRefused` と同じ | 打ち直せる |
| `send_once` | 応答の記録を書けない | 通信 | コメントの投稿 | 送ったか不明として数える（今と同じ） | `LandingRefused` の結果 | 打ち直せる |
| `_dispatch_merge` | `release_unsent` を書けない | DB | 追記 | 同上 | 同上 | 次の周回で続ける |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `parallel-registry.export-interval` | 閾値 | `contracts/limits/parallel-registry.export-interval.json` | 600 秒 |
| `parallel-registry.retention` | 閾値 | `contracts/limits/parallel-registry.retention.json` | 30 日 |
| `parallel-registry.lock-ttl` | 閾値 | `contracts/limits/parallel-registry.lock-ttl.json` | 1800 秒 |
| `Record` | 型 | `progress/registry/record.py` | 作った人・保存先・送ろうとしたコミット・受け付けられたコミット・ロックの受け付けの時刻・内容の識別値・最後の番号・済んでいない最後の書き出しと理由・自動の打ち直しの回数・済んでいない外し・承認した入力と引継ぎ文書の選択・`skipped`・最後に送った内容を組んだときの、別のリポジトリのレーンのリポジトリごとの公開の範囲 |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 2 台の PC の取得と書き出し | 2 つの git ref | fast-forward と `--atomic` | 拒否されたら読み直して自分のコミットかを見る |
| 耐久ワークフローと CLI の控えの更新 | `registry.json` | `store.run_lock`（計画の ID）の中で読んで書く | 置き換え書きで、落ちても前の内容が残る |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `parse`・`judge`・`acquirable`・`lock_commit`・`acquire`・`release` | `identity.lock_held`・`store.run_lock` | `grep -rn 'def lock_held\|def run_lock' .` | どちらも同じ PC の中の排他なので使えない |
| `load`・`save` | `core/plan/files.write_json` | `grep -n 'def write_json' -r core` | 使う |
| `pc_id` | `identity` の状態の保存先 | `grep -n '_state_home' identity.py` | 保存先を使う。PC の識別値は無いので UUID を足す |
| `checks_lock` | 無し | `grep -rn 'detached' progress` | 新設 |
| `attach`・`check`・`landing` | `GitHub.sending_once`（`github_limits.once_client`）・`GitHub.repository` | `grep -n 'def sending_once\|def repository' -r adapters` | フックと照会はそのまま使う。重ねても内側のフックが先に動く |
| `render_dispatch_unsent`・`next_turn` | `render_dispatch_result`・`DispatchSlots.used` | `grep -rn 'render_dispatch_result\|def used' core domains/release` | 印と解析は共有する。番号の取り方は `used` では足りない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `parse`・`judge`・`acquirable` | 6 つの状態 | 期限ちょうど | 項目の欠け |
| `load`・`save`・`pc_id`・`checks_lock` | 往復・2 回目も同じ識別値 | 控えが無い・`plan_detached` の後・その後の `plan_reattached` で再び真 | 壊れた控え・書けない保存先 |
| `lock_commit`・`acquire`・`release` | 取得と解放 | 期限切れは指定なしで取れる | 他人の保持・取られた後の解放 |
| `put_in_queue`・`update_ref`・`dispatch_workflow`・`_send_rest_merge`・`_send_admin_merge` | 自分の期限内の保持なら要求が出る | `landing_check` が無いと今と同じ | 確認が断ると要求が出ず、`send_guarded` が送り直さない |
| `attach`・`check`・`landing` | 経路ごとに送る 1 回につき照会 1 回 | 環境の値が無いと今と同じ呼び出し数・別のリポジトリの PR | 他人・期限切れ・読めないで要求が出ない。送り直しの前にも確かめる |
| `_put_in_queue`・`send_once`・`render_dispatch_unsent`・`next_turn`・`segment` | 打ち直しが新しい番号で送れる | 送らなかった後の起動の上限 | 応答を書けないと数える |
| `dispatch`・`_dispatch_merge` | `release_unsent` の後に起動し直せる | `assemble` のステップは確かめない | `lock_lost` で起動しない |
| `_after_dispatch`・`_settle_seen`・`_stuck_reason` | 保留の無いリクエストは今と同じ | 起動の記録が無い保留のリクエストも、記録がある保留のリクエストも送らず `stuck`。保留の間も実行中の CD は待ち、本番へ入れば結果を記録する | 許可のダイジェストが今の PR の HEAD と合わなければ送らない |
| `resume_handover`・`_cmd_request_close`・`_cmd_request_ask_handover`・`_fold_closed` | 肯定の回答があれば `human` で閉じ、1 回だけ送る。試行の回数が上限に達していても送る | 送った後の起動未成立でも自動で送り直さない。直前のロックの確認で送る前に止めると許可が戻り、GitHub が断ると戻らず、次の周回で送らない。`--resume-run 0` で閉じても保留は残る。後で開き直した同じ PR のリクエストも、閉じて開き直した PR も保留になる。保留のある世代で見つけ直した版上げの PR も保留になる。起動の入力に `expected_head` が載り、HEAD が動けば CD はマージしない | 回答の記録が無い・否定の回答・肯定の後に否定を選んだ・ダイジェストが違う・取り込んだ閉じる事象では送らない。人のいない会話では `AskUserQuestion` の中身を返さず、端末の入口を案内する |
| `release_assemble.phase`（既存）・`resume_handover`・`_cmd_request_ask_handover`・`handover_targets`・`_fold` | 旧い PC で CD を取り消して止まっていた計画を別の PC で再開すると、開いていた止まりの知らせに `ask-handover` を打て、肯定の回答の後に 1 回だけ送り、取り消された実行の再開も記録される | 同じ会話で 2 つの PR の質問を続けて登録し、先の質問に答えても後の対象には回答が記録されない。同じ元の保持者から PR の番号の無い 2 つの世代と 1 つの PR を引き継ぐと、3 つの保留が別々に残る。マージ済みで後処理が失敗した PR は、保留が終わり、取り消しが無ければ起動の上限の範囲で後処理のために起動し直す | 後処理の実行を人が取り消していれば、`--resume-run` で閉じるまで起動しない。最後の試行の識別子が同じまま、止まりの知らせの取り消された実行の ID だけが変わると、前の回答では閉じず、送信の直前の照合でも送らない |
| `spawn`・`replace` | 2 つの環境変数が渡る | `registry` が None | — |

## 書き出し

満たす決定: 決定 4、7、8、9、受け入れ条件 1、4、5、7、8、9、21、22

分け方の理由: 時機の判定（`due`）と内容の組み立て（`build`）を分け、送る必要の判定を耐久ワークフローに持たせない。耐久ワークフローは周回ごとに `run_once` を呼ぶだけにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `due` | `progress/registry/export.py` | 新設 | `due(record: Record, boundary_seq: int, now, interval) -> bool` | 区切りの事象があるか、間隔が経ったか |
| `build` | 同上 | 新設 | `build(ctx: Context) -> Content` | 記録・目録・引継ぎ文書を持ち運べる形にして検査し、内容の識別値を付ける |
| `run_once` | 同上 | 新設 | `run_once(ctx, now, *, force: bool = False, hold: bool = True) -> Outcome` | 送るもの（記録とロック / ロックだけ / 何も）を決めて送る |
| `final` | 同上 | 新設 | `final(ctx, now, extra: Sequence[EventDraft] = ()) -> Outcome` | 手元に未記録の事象を加えた最後の書き出しと解放を同じ push で送る |
| `detach` | 同上 | 新設 | `detach(ctx, now) -> Outcome` | 受け付けられた tree の `detached` だけを変え、解放と一緒に送る |

- `run_once`・`final`・`detach`
  - 事後条件: `Outcome` は `sent`・`renewed`・`idle`・`failed`・`lock_lost` のどれか。受け付けたときだけ控えを進める
  - 副作用: push の前に控えへ「送ろうとしたコミット」を書き、push する

`final` は、耐久ワークフローが `running` 以外で終わるときに呼ぶ。控えが一度も受け付けられていないか外し終えていれば何も送らず、外すところなら `detach` にする。`lock_lost` なら打ち直しをやめ、控えに理由を残す。登録を有効に戻した計画は、`run_once` が `detached` を偽にした書き出しとロックの取得を送り、受け付けられたら `mark_reattached` を呼ぶ。

`ndf lanes init` は `hold=False` で呼び、ロックを作らない（I1 の例外）。内容の識別値は、`exported_at` を除いた目録とほかのファイルから作る tree の識別子である。引継ぎ文書を読むのは `build` の中の 1 か所にする（決定 9）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `run_once` | 検査で送れない | I2・I9 | `build` | `failed` | `registry_failed` | 周回は続く |
| `run_once`・`final`・`detach` | push が受け付けられない | 通信 | 読み直し | `failed` | `registry_failed` | 次の区切りか間隔の後に、控えにある最後に受け付けられた自分のコミットを親にして送り直す。読み直した値は親にしない |
| `run_once`・`final`・`detach` | ロックがほかの PC | 取られた | 読み直し | `lock_lost` | `lock_lost`、`plan_held` | 以後送らない |
| `detach` | 失敗が 1 回 | 通信 | 同上 | `plan_held(detach_pending)` | 保留の表示 | 受け付けまで打ち直す |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `run_once` | 内容が同じ・ロックの更新の時機でない | 何も送らない |
| `run_once` | 内容が同じ・時機 | ロックだけを送る |
| `run_once` | 内容が違う | 2 つを `--atomic` で送る |
| `run_once` | 控えに「済んでいない外し」 | `detach` を呼ぶ |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `run_once` | 失敗の理由・伏せた場所と種類 | 計画のリクエスト `registry_failed`・`lock_lost`（同じ理由は重複のキーで 1 件） | 伏せた値・リモートの URL |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `build` | `read_tree`・`to_portable`・`inspect`、`lane` の畳み込み | `grep -n 'def read_view' -r progress/lane` | 部品を順に呼ぶ。目録のレーンの項目は畳み込みと git の読み出し（HEAD・先行の数・変更の有無）から作る |
| `due`・`run_once`・`final`・`detach` | `plan.open_request`、`contracts/limits` の読み口 | `grep -n 'def open_request' progress/plan/__init__.py` | 知らせと閾値は既存を使う。送る処理は新設 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `due` | 区切りの事象ごとに真 | 間隔ちょうど | — |
| `build` | 受け入れ条件 4 の内容がそろう | 500 件と 501 件のかたまり。ロックだけの周回で公開の範囲の照会が 0 回、内容を送る周回で別のリポジトリごとに 1 回、保存先の照会は 0 回 | DB・`run.log`・`start.json` が入らない。別のリポジトリが公開から非公開に変わると、そのレーンを外して組み直す |
| `run_once` | 分岐の表の 4 通り | 応答だけを失うと受け付け | 通信の失敗・`lock_lost` |
| `final`・`detach` | 解放まで 1 回の push | `detach` の書き出しは、目録の `detached` を真にする点のほかは親のコミットと同じ内容になる | 取られた後は両方変わらない |

## 一時停止の進行

満たす決定: 決定 5、受け入れ条件 10、11、12、21、29

分け方の理由: 残りの判定（`blockers`）を純粋にし、操作の順序（`step`）と分ける。`step` は周回ごとに最初から読み直すので、途中の状態を持たず、打ち直しと落ちた後の再開が同じ経路になる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `suspend_plan` | `progress/plan/__init__.py` | 新設 | `suspend_plan(conn, pid, reason) -> None` | `running` の計画に `plan_suspending` を書く |
| `finish_suspend` | 同上 | 新設 | `finish_suspend(conn, pid, key: str) -> None` | 重複のキーで `plan_suspended` を 1 回だけ書く |
| `hold_plan`・`lift_hold` | 同上 | 新設 | `hold_plan(conn, pid, reason) -> None`・`lift_hold(conn, pid) -> None` | 保留を書く・解く |
| `mark_detached`・`mark_reattached` | 同上 | 新設 | `mark_detached(conn, pid) -> None`・`mark_reattached(conn, pid) -> None` | `plan_detached` を書く・再登録の受け付けの後に `plan_reattached` を書き、控えを外し終えていない状態に戻す |
| `start_plan` | 同上 | 変更 | 変えない | `suspending`・`suspended` からも始める |
| `blockers` | `progress/plan/suspend.py` | 新設 | `blockers(probes: Sequence[Probe]) -> list[Blocker]` | 残りのレーンと理由を返す |
| `step` | 同上 | 新設 | `step(ctx) -> str` | 停止シグナル → 確認点 → サブモジュールの確かめ → push → `final` → `finish_suspend` を進め、`suspended` か `blocked` を返す |
| `submodule_gaps` | 同上 | 新設 | `submodule_gaps(lane_git: Git, head: str, remote: str, probe_root: Path, allowed: UrlPolicy = UrlPolicy.default()) -> list[Gap]` | HEAD の tree のすべての gitlink のコミットを、`.gitmodules` から決めた再開の取得先のうち許可する取得先（`allowed`。既定は `https` と `ssh` で、ホストがリモートと同じもの）の今のブランチとタグから取得できるかを、`probe_root` の下に作る一時的なリポジトリで確かめ、取得できないものを `Gap(path, commit, reason, cause)` で返す。`reason` は `unpublished` か `unverified` |
| `_cmd_suspend` | `progress/plan/cli.py` | 新設 | `_cmd_suspend(a) -> int` | `running` なら `suspend_plan` で指示を書く。`suspending` なら `plan_suspending` を書き直さず、残りの確認から続ける（`suspend_blocked` の後の打ち直し）。どちらも見守りプロセスを確かめる |
| `_stop_at_boundary` | 同上 | 変更 | 変えない | 耐久ワークフローの無い計画の `--now` は、ロックを取って最後の書き出しと解放まで行う |

- `step`
  - 事前条件: 状態が `suspending` で、このプロセスが耐久ワークフロー
  - 事後条件: `suspended` を返すのは I6 を満たしたときだけ
  - 副作用: 停止シグナルファイル・作業ブランチの push・git ref の push・DB

確認点は、ラッパーが終わり、コミットしていない変更が無く、HEAD を 2 回読んで同じことである。ラッパーの停止は `stop_signal.location_stop` を使い、tmux を落とす `launch.stop` は使わない（実行中の操作を切らないため）。保留の理由が `lock_lost` のときも同じ停止シグナルを置く。

`submodule_gaps` は、次の手順で確かめる。どの git の呼び出しも決まった引数で起動し、終了コードと機械向けの出力（`-z` と `--format`）だけを読む。git のメッセージの文面は読まない。一時的なリポジトリの置き場 `probe_root` は `.ndf/parallel/<計画名>/probe/` で、`step` は `store.run_lock`（計画の ID）の中で呼ぶので、同じ計画の確かめが重ならない。

1. `probe_root` の下を消す（前の確かめの残り。ファイルの操作で、git を起動しない）
2. `git ls-tree -r -z --full-tree <head>` で、モードが `160000` の項目だけを取り出す。値は HEAD の側のパスと完全なコミット ID（`ls-tree` は ID を省略しない）である。項目が無ければ、ここで終わる。知らせのパスとコミットは、この出力の値を使う
3. `git config --blob <head>:.gitmodules -z --get-regexp '^submodule\..*\.(path|url)$'` で、名前ごとの `path` と `url` を読む。gitlink のパスと `path` が一致する名前の `url` を取得先にする。一致する名前か `url` が無ければ `unverified`（`url_missing`）にする
4. `git config --get remote.<名前>.url`（取得の URL。`insteadOf` を当てる前の値）を読み、相対の URL はこれを基に解決する。そのうえで、相対・絶対のどちらの URL も、次の順で確かめる。どちらかに当たれば、その取得先には接続しない
   - 取得の方式が `https` か `ssh`（`ssh://` と `git@<ホスト>:<パス>` の形）でないか、ホストがリモートの取得の URL のホストと違えば、`unverified`（`url_not_allowed`）にする。文字列の判定で、git を起動しない。`.gitmodules` は作業ブランチの内容で、作業ブランチを変更できる人が書き換えられるので、`ext::`・`file://` などの方式や、承認していない接続先への接続と資格情報の提示を、一時停止を打った利用者の権限で始めさせないためである
   - `Git.rewrites_again` が真と判定すれば `unverified`（`url_rewritten`）にする
5. 取得先の URL ごとに 1 回、`probe_root/<連番>/` へ `git -c protocol.allow=never -c protocol.https.allow=always -c protocol.ssh.allow=always -c http.followRedirects=false -c submodule.recurse=false -c fetch.recurseSubmodules=false -c maintenance.auto=false -c gc.auto=0 clone --bare --filter=tree:0 --no-recurse-submodules <URL> <場所>` を打つ。`protocol.*` は 4 の判定を git の側でも強制し、`http.followRedirects=false` は、許可したホストからのリダイレクトで別のホストへ接続し資格情報を渡すことを防ぐ。コミットだけを取得し（tree と中身は取得しない）、ブランチとタグは新しいリポジトリの中にだけできる。終了コードが 0 でなければ、その取得先の gitlink を `unverified`（`fetch_failed`）にする
6. 同じ取得先の gitlink ごとに、一時的なリポジトリで `GIT_NO_LAZY_FETCH=1 git for-each-ref --count=1 --contains <コミット> --format=%(refname)` を打つ。環境変数は、手元に無いコミットを照会したときに取得先から取りに行かせない（Git 2.44 から）。結果は次のとおりである
   - 終了コード 0 で 1 行 → 到達できる
   - 終了コード 0 で 0 行 → `unpublished`
   - 終了コードが 0 でない → 同じ環境変数で `git cat-file -e <コミット>^{commit}` を打つ。無ければ `unpublished`（取得したブランチとタグの履歴にそのコミットが無い）。あれば `unverified`（`query_failed`）
7. `probe_root` の下を消す（ファイルの操作）。6 までのどこで止まっても、次の確かめの 1 が消す

Git が 2.44 より古く `GIT_NO_LAZY_FETCH` が効かない PC では、5 へ進まず、すべての gitlink を `unverified`（`query_failed`）にする。

レーンごとの git の起動の回数は次のとおりである。比較の元を求める `merge-base` は使わない。

| 場合 | git の起動 | 通信 |
| --- | --- | --- |
| HEAD に gitlink が無い（多くの計画） | 1（2 の `ls-tree`） | 0 |
| gitlink があるとき、レーンごとに | 1（2）＋ 1（3）＋ 1（4 の取得の URL の読み出し） | 0 |
| 取得先の URL ごとに（4 の許可の判定に通ったもの） | 最大 2（4 の `Git.rewrites_again`。読み替えの設定の読み出し `config --get-regexp` と、読み替えに当たらなければリモートの一覧 `remote`）＋ 1（5 の `clone`）。読み替えに当たれば `clone` を打たない | 1 |
| 取得先の URL ごとに（4 の許可の判定に当たらなかったもの） | 0 | 0 |
| gitlink ごとに | 1（6）。照会が失敗したときだけ ＋1 | 0 |

gitlink が無いレーンでも `ls-tree` を 1 回打つのは、停止の確認点で読む作業ツリーの状態からは、gitlink の有無を判断できないためである。確認点の `status` は HEAD との違いだけを返し、変えていない gitlink を出さない。HEAD の読み出しはコミットの ID だけを返す。`.gitmodules` の有無でも判断できない。`.gitmodules` の無い gitlink は `url_missing` で止める対象なので、gitlink を見落とすと、別の PC で作業ツリーを作れない計画の一時停止を完了してしまう。対象は HEAD の tree の全体で、出力のうちモードが `160000` の項目だけを使う。

`clone` は 1 つの取得先から 1 回だけ取得し、入れ子のサブモジュールを取得しない。自動の保守（`gc`・`maintenance`）も動かない。

### サブモジュールの確かめ方の比較

| 方式 | git の起動の回数 | 通信 | 確かめられること | 採否 |
| --- | --- | --- | --- | --- |
| `push --recurse-submodules=check` | push の 1 回に加えて、リモート追跡ブランチがあるサブモジュールごとに `rev-list` が 1 回 | 無し | 手元のリモート追跡ブランチのどれかに含まれるか。追跡ブランチが無いサブモジュールは確かめない。追跡ブランチが古いと、消されたブランチで通り、公開済みでも断る。fork の追跡ブランチでも通る | 採らない。再開する PC が取得できるかを表さない |
| ベースブランチとの差分で変わった gitlink だけを、利用者のサブモジュールのリポジトリへ取得して確かめる | merge-base と差分で 2 回に、変わった gitlink ごとに 4 回 | 変わった gitlink ごとに 1 回 | 変わった gitlink の取得先の今の状態。`.gitmodules` だけを変えた移転と、取得先で届かなくなった変わっていない gitlink を確かめない。利用者の git ref を触り、未初期化のサブモジュールでは確かめられない | 採らない |
| HEAD のすべての gitlink を、取得先ごとの一時的なリポジトリで確かめる（この設計） | 上の表。gitlink が無いレーンは 1 回 | 取得先ごとに 1 回（コミットだけ） | 別の PC の `git submodule update` が使う取得先の、今のブランチとタグから取得できるか | 採る。gitlink が無いレーンの増加は 1 回で済み、利用者のリポジトリに触れない |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `suspend_plan` | 実行中でない | 状態 | 先頭 | `model.Refused` | `refused` | 何も書かない |
| `_cmd_suspend` | `running` でも `suspending` でもない | 状態 | 先頭（`suspend_plan` を呼ぶ前） | 止める | `refused` | 何も書かない。`suspending` は断らず、打ち直しとして続ける |
| `_cmd_suspend` | 登録が無効 | 設定 | 先頭 | 止める | `precondition`（`stop` を案内） | — |
| `step` | 残りがある・push できない | 止まらないレーン・変更・権限 | 確認点と push の後 | `blocked`、ロックを保つ | `suspend_blocked`（対象と理由） | 変更を捨てない。打ち直せる |
| `submodule_gaps` | 取得先のどのブランチとタグからも到達できない | サブモジュールのコミットを公開していない・個人の fork にだけある・取得先でブランチを整理した | 6 の照会が 0 行か、照会が失敗し `cat-file` でコミットが無い | `Gap(unpublished)`。`step` は `blocked`、ロックを保つ。サブモジュールを代わりに送らない | `suspend_blocked`（`submodule_unpublished`。レーン・サブモジュールのパス・コミット） | 人が公開した後に打ち直せる |
| `submodule_gaps` | 確かめられない | `.gitmodules` に一致するパスか URL が無い（`url_missing`）・取得の方式が `https` か `ssh` でないか、ホストがリモートの取得の URL と違う（`url_not_allowed`。接続しない）・この PC の `insteadOf` が取得先を読み替える（`url_rewritten`）・取得先への通信か認証の失敗（`fetch_failed`）・照会の失敗か古い Git（`query_failed`） | 3〜6 | `Gap(unverified)`。`step` は `blocked` | `suspend_blocked`（`submodule_unverified`。レーン・パス・コミット・決まった語の原因） | 打ち直すと、新しい一時的なリポジトリで確かめ直す |
| `step` | 最後の書き出しの失敗 | 通信・`lock_lost` | `final` | `blocked` | `suspend_blocked` | 同上 |
| `step` | 受け付けの後に落ちた | PC の停止 | 次の実行で、控えの送ろうとした記録と解放のコミットが、今のリモートの 2 つの git ref の履歴にそれぞれ含まれるかを見る（最新との等値では見ない。別の PC がその後に再開して git ref を進めていても判定できる） | `finish_suspend` だけ行う。同じ PC の `start --resume` では、手元を `suspended` に確定してから通常の再開の比較へ進む | 完了 | 重複のキーで 1 回 |
| `finish_suspend`・`hold_plan`・`lift_hold`・`mark_detached`・`mark_reattached` | 書き込み元か遷移が合わない・同じ事象がある | 競合 | `append_events` | 重複は何もしない、ほかは `model.Refused` | `refused` | 打ち直せる |
| `_stop_at_boundary` | ほかの PC がロックを持つ | 移った後 | `acquire` | 手元だけ中止する | `lock_lost` を `items` に出す | — |

### 分岐の条件と結果

計画の状態と保留で分岐する既存の箇所を、次のように扱う。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `start_plan`、`plan/cli.py` の `RECOVERED_STATES` | `suspending`・`suspended` | `plan_started` で再開する |
| `pause_plan`・`complete_plan`・`model.is_terminal`、idle の `WRITABLE`、`release_assemble`・`run_order` | 足した状態 | 既存の条件を変えない。たとえば idle の `WRITABLE` は今の `running` と `paused` のまま残し、`model.is_terminal` は今の終端の状態の判定のまま残す。足した `suspending`・`suspended` は、`WRITABLE` に加えず、終端の状態にも加えない。そのため、これらの関数は 2 つの状態では動かない |
| `stop_plan` | 足した状態 | 中止できる |
| 作業単位の開始（`lane/__init__.py`）・`lane/waits.py` の起床 | `running` でないか保留 | 始めない・起こさない（I5） |
| `run_state.WATCHED_STATES` | `suspending` | 足す（生存・精算・触る場所を読み続ける） |
| `run_decide` の `OBSERVED_STATES` | `suspending` | 足さない（起動と割り当てをしない） |
| `run_decide` | 保留 | 起動・割り当て・新しいリリースをしない |
| `deliver_decide` の `_deliveries`・`_reportable` | `suspending` | 指示を配らない。知らせは一時停止と登録の種類だけ（停止したレーンの `lane_stalled` を出さない） |
| `release_settle` | `suspending` か保留 | 新しいマージの起動をせず、途中のものを待つ |
| `_end_of` | `suspended` | 結果 `SUSPENDED` で終わる（`OUTCOMES_RESTARTABLE` と `keep_decide.FINAL_OUTCOMES` に足す） |
| `_end_of` | 控えに済んでいない最後の書き出しがあり、前の失敗が回復しうるもので、打ち直しの回数が上限（`contracts/limits/`、既定 6 回）未満 | 終わらず、間隔ごとに打ち直す |
| `_end_of` | 控えに済んでいない最後の書き出しがあり、前の失敗が同じ操作では直らないものか、打ち直しの回数が上限に当たった | 控えの送ろうとしたコミットと理由を残し、`registry_failed` を知らせて終わる |
| `keep.ensure` | `suspending` か、打ち直しを続ける（上の 1 行目の）済んでいない最後の書き出し | 耐久ワークフローを起動し直す。止めた後の済んでいない書き出しでは起動し直さない |
| `wait`・`wait_decide` | `suspended` | 見守りプロセスが終わったことを確かめてから完了を返す |
| `status_view` | 足した状態・保留・済んでいない書き出し | 表示名「一時停止の途中」「一時停止」と理由を出す |

`progress.json` には次を足す。

| 種類 | 足すもの | 書き込み元 |
| --- | --- | --- |
| 状態 | `suspending`・`suspended` と表示名 | — |
| 事象 | `plan_suspending`・`plan_imported`・`plan_reconciled`・`approval_verified`・`release_handover_held` | organizer |
| 事象 | `plan_suspended` | durable |
| 事象 | `plan_held` | durable・conductor |
| 事象 | `plan_hold_released` | organizer・durable |
| 事象 | `plan_detached`・`plan_reattached` | durable・organizer |
| 事象 | `release_unsent` | workflow |

`PlanView` の保留は `hold`（理由）にする。今の `LaneRow.held`（工程の待ち）とは別の値である。

耐久ワークフローが周回ごとに実行する操作の型（act）に、`Export` と `SuspendStep` の 2 つを足し、`_after_observe` が観測のたびに出す。時機の判定は `run_once` と `step` が持つ。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 耐久ワークフロー・打ち直した `suspend`・同じ PC の再開 | 計画の状態 | `append_events` の期待番号と重複のキー | 同じ `plan_suspended` は 1 回 |
| 耐久ワークフローの最後の push と、同じ PC の `start --resume`（一時停止の取りやめ） | 計画の状態と、リモートの 2 つの git ref | `step` は全体を `store.run_lock`（計画の ID）の中で呼ぶ（上の `submodule_gaps` の手順の段落）。確認点を通った後は、同じ `run_lock` の中で状態が `suspending` のままかを読み直してから、最後の書き出しを push し、`finish_suspend` まで進める。`start_plan` で `suspending` から戻す再開も、同じ `run_lock` の中で状態を読んで書く | 取りやめが先なら、`step` は読み直しで `running` を見て送らない。push が先なら、再開はロックが外れた後に `suspended`（または受け付けを判定して確定した状態）から通常の再開としてロックを取り直す。`running` に戻した後に `suspended` を送り、ロックを解放する順序は起きない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `suspend_plan`・`finish_suspend`・`hold_plan`・`lift_hold`・`mark_detached`・`mark_reattached` | `pause_plan`・`stop_plan`、`store.append_events` | `grep -n '^def ' progress/plan/__init__.py` | `pause_plan` と同じ形で足す。`paused` は別の PC へ渡せない停止なので流用しない |
| `submodule_gaps` | `push --recurse-submodules=check`、`Git.run_bytes`・`Git.rewrites_again` | git の `submodule.c` の `push_unpushed_submodules` と `submodule_needs_pushing` を読んだ | `check` は手元のリモート追跡ブランチしか見ないので使わない（上の「サブモジュールの確かめ方の比較」）。git の起動と、この PC の読み替えの判定は `Git` を使う |
| `blockers`・`step` | `launch.stop`・`stop_signal.location_stop`・`Git.worktrees`、ラッパーの生存の読み取り | `grep -rn 'def location_stop\|def worktrees' .` | 停止シグナルと git の読み出しを使う。確認点の判定は新設 |
| `_cmd_suspend` | `_cmd_stop`・`keep.ensure` | `grep -n '_cmd_' progress/plan/cli.py` | 同じ形で足し、見守りは `ensure` を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `suspend_plan`・`finish_suspend`・`hold_plan`・`lift_hold`・`mark_detached`・`mark_reattached`・`start_plan` | 状態の移り方の図どおり。再登録の後に完了すると最後の書き出しとロックの解放を送る | 同じキーの 2 回目 | 実行中でない計画の一時停止 |
| `blockers` | 残り 0 | 回答待ちのレーン | 変更・止まらない・HEAD が動く |
| `submodule_gaps` | 取得先（手元の bare リポジトリ。正常と境界値のテストに限り、許可する取得の方式に手元のパスを足した判定を引数で渡す）のブランチにあるコミットは空を返す。gitlink が無いと git の起動は 1 回。手元でサブモジュールを初期化していなくても確かめられる | 名前とパスが違うサブモジュール。コミット ID はそのままで `.gitmodules` の URL だけを移転先に変えると、移転先で確かめる。ベースブランチだけが参照し取得先から消えたコミットは `unpublished`。相対の URL は取得の URL を基にし、push の URL を使わない。1 回目の途中で止めた後に取得先のブランチを消して打ち直すと `unpublished` になる | 取得先に届かないと `unverified`（`fetch_failed`）。この PC の `insteadOf` が読み替えると `url_rewritten`。`.gitmodules` の URL が `ext::`・`file://`・`http://` の方式か、リモートと違うホストなら `url_not_allowed` で、`clone` を打たない（git の起動の回数で確かめる）。許可したホストが別のホストへリダイレクトしても接続しない。`.gitmodules` に一致が無いと `url_missing`。どちらの側にも無いコミットは `unpublished`。利用者のサブモジュールのリポジトリの git ref と、`fetch.pruneTags` を有効にした手元のタグが変わらない。結果に URL と git の原文が入らない。終わった後に `probe_root` が空 |
| `step`・`_cmd_suspend` | `suspended` まで。`suspend_blocked` の後の打ち直しが `plan_suspending` を書き足さずに続く | 受け付けの後で落とす・落とした後に別の PC が再開して git ref を進めてから復旧する・マージの途中・同じ PC の取りやめを最後の push の前と後に挟む | 残り 4 種類のそれぞれで push と解放をしない・無効な設定・送り先が別のリポジトリのブランチを push しない。手元にしか無いサブモジュールのコミットを参照する作業ブランチでは、`suspend_blocked`（`submodule_unpublished`）になり、レーンとコミットが載り、作業ブランチもサブモジュールも送られず、`plan_suspended` を書かない。サブモジュールを公開した後の打ち直しで完了する |
| `_stop_at_boundary` | 耐久ワークフローの無い計画の中止で解放 | 一度も登録していない計画 | 他人の保持 |

## 工程の区切りでの停止

満たす決定: 決定 5、受け入れ条件 10

分け方の理由: 判定（`stop_reason`）を `ndf progress next` と `ndf loop get` で共有し、読み出しを `boundary_stop` の 1 つにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `read_last_of_kinds` | `progress/store.py` | 新設 | `read_last_of_kinds(conn, machine_id, kinds) -> dict[str, model.Event]` | 種類ごとの最後の事象を 1 回の SQL で読む |
| `stop_reason` | `progress/plan/suspend.py` | 新設 | `stop_reason(events: Mapping[str, Event]) -> Optional[str]` | 一時停止か保留なら理由を返す |
| `boundary_stop` | 同上 | 新設 | `boundary_stop(st, sprint_id: Optional[str], cwd: Path, env) -> Optional[str]` | 当たる計画だけを読んで理由を返す |
| next のエントリポイント・`_get` | `progress/run.py`・`domains/loop/cli.py` | 変更 | 変えない | 理由があれば次の 1 手を返さず、止まる結果を返す |

`boundary_stop` は、DB を読む前に 2 つをファイルで見る。設定で登録が有効か。控えに `checks_lock` が真を返すか（登録を外し終えていないか）。どちらでもなければ何も読まない。控えの場所は `NDF_PLAN_REGISTRY_DIR`、無ければ `NDF_RELAY_PLAN` の名前から求める。計画の全体は畳み込まない。計画の事象は大きく（実例で約 11 MB）、工程ごとに読むためである。開発ループのスプリントは、ループの状態の `row` から引く。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `boundary_stop` | 設定か控えを読めない | 壊れたファイル | 読み | 止まる側に倒す | 止まる結果（理由は読めないファイル） | 直して打ち直せる |

読めないときに止めるのは、一時停止の指示を見落とすと、別の PC へ渡す途中の計画が次の工程を始めるためである。レーンの環境を持たない呼び出しは、控えを求めないので影響を受けない。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read_last_of_kinds` | `read_last_of_kind`・`read_events_of_kind` | `grep -n '^def read' progress/store.py` | 前者は種類ごとに 1 回の SQL、後者は全件を返すので新設 |
| `stop_reason`・`boundary_stop` | `lane.sprint_row` | `grep -n 'def sprint_row' progress/lane/__init__.py` | 親の計画を引くのに使う。判定は新設 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_last_of_kinds` | 種類ごとの最後 | 当たらない種類 | — |
| `stop_reason` | 一時停止・保留 | 解いた後・再開した後は None | — |
| `boundary_stop`・next・`_get` | 次の 1 手を返さない | 無効・親の無いスプリントで DB の読み出しの回数が今と同じ | 壊れた控え |

## 取り込み

満たす決定: 決定 3、9、14、受け入れ条件 3、13、16、17、20

分け方の理由: 比較と承認対象（`compare`）を純粋にし、書き換えの前に人の承認が必要なものを全部洗い出せるようにする。段階 1〜3 は、それぞれ完了の条件を読み直して飛ばせる関数にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `branch` | `progress/registry/compare.py` | 新設 | `branch(local: bool, record: Record, heads, descends: bool) -> str` | 再開の分岐の表（未登録・初めての書き出しが受け付けられなかった・控えの補い・名前の重なり・通常）を返す。初めての書き出しが受け付けられなかった場合は、未登録と同じく手元から再開し、控えの送ろうとしたコミットを残す |
| `relation` | 同上 | 新設 | `relation(local, remote, shared) -> Relation` | `create`・`keep`・`append`・`rewritten`・`conflict` と範囲を返す。伏せた値は一致とみなす |
| `approval_digest` | 同上 | 新設 | `approval_digest(plan, commit, ranges, side, handoffs, inputs) -> str` | 再開の承認対象のダイジェストを作る |
| `unverified` | 同上 | 新設 | `unverified(inputs, approved) -> list[LaunchInput]` | この PC で確かめていない起動の入力を返す。入力には、作業単位の定義と引継ぎ文書のほか、段階 3 で作業場所を作るリポジトリ・作業ブランチ・コミットを含める |
| `placeable` | `progress/plan/importing.py` | 新設 | `placeable(path: str, mode: str, plan: str, sprints) -> bool` | 引継ぎ文書として置いてよいか（I10） |
| `place_handoffs` | 同上 | 新設 | `place_handoffs(main: Path, files, record: Record) -> list[str]` | 段階 2。承認した選択どおりに置く |
| `find_clone` | 同上 | 新設 | `find_clone(main: Path, repo: str) -> Optional[Path]` | 別のリポジトリの clone を 1 つだけ見つける |
| `lane_head` | 同上 | 新設 | `lane_head(lane, fetchable, suspended: bool) -> tuple[Optional[str], Optional[str]]` | 作業場所の HEAD と起動しない理由を返す |
| `write_question` | 同上 | 新設 | `write_question(state_dir, plan, sides: Mapping[str, str], items) -> dict` | 承認の質問と、ラベル → ダイジェストのリクエストを残す |
| `approved_digests` | 同上 | 新設 | `approved_digests(state_dir, plan) -> dict[str, str]` | 人の回答の記録にあるダイジェスト → 選んだ側を返す |
| `confirm_terminal`・`_cmd_request_confirm` | 同上・`progress/plan/cli.py` | 新設 | `confirm_terminal(state_dir, plan, digest: str) -> Optional[Answer]`・`ndf lanes request confirm <計画> <ダイジェスト>` | 標準入力と標準エラー出力が端末のときだけ、`resume-questions.jsonl` に登録した同じダイジェストの質問の本文と選択肢を表示し、承認者の名前・選ぶ側・ダイジェストの先頭 8 文字を受け、一致すれば `resume-answers.jsonl` に `via: terminal` で追記する。端末でない・登録した質問が無い・先頭 8 文字が違う・入力の中断なら記録せず `gate` を返す |
| `resume` | 同上 | 新設 | `resume(ctx, plan, *, force, adopt, approved) -> ResumeResult` | ロック（取得のコミットに引き継ぎの疑いを書く）→ 固定（読む記録のコミットを 1 つに決める）→ 洗い出し → 段階 1〜3 → `reconcile` を進める |
| `handover_targets` | 同上 | 新設 | `handover_targets(view, from_holder: Optional[str], side: str, registry_dispatches, local_dispatches, registry_holds, local_holds) -> HandoverTargets` | CD の引き継ぎの保留にする PR と組み立ての世代を返す。`from_holder` があれば、まとめたリリースのリクエスト（承認の有無と起動の記録の有無を問わない）が指す、結果の記録の無い PR のすべてと、結果の記録の無い組み立ての世代（版上げの PR の番号を記録していないものを含む）。`--adopt local` では、登録にある `release_dispatched` の起動の識別子のうち手元に無いものが指す PR と、登録にある終わっていない `release_handover_held` のうち手元に無いもの（PR と組み立ての世代。元の保持者と理由を写す） |
| `_assembling_seen`・`_plan_ended` | `progress/plan/release_assemble.py` | 変更 | 変えない | 保留のある組み立ての世代で、開いた版上げの PR（`open_bump`）を見つけ直したら、`release_ready` を開く前に、世代の保留をその PR へ移す事象 `release_handover_held`（PR と元の世代）を書く。書けなければ `release_ready` を開かない |
| `release-steps merge` | `domains/release/cli.py`・`land.py` | 変更 | `--expected-head <SHA>` を足す | 渡されたときは、PR の今の HEAD が同じときだけマージし、違えば理由を返してマージしない。通常の承認が新しい HEAD にそろっていても通さない |
| CD の workflow | `.github/workflows/release-cd.yml`・利用先へ配る CD の workflow の雛形 | 変更 | 入力 `expected_head` を足す | `step=merge` で `expected_head` があれば `release-steps merge --expected-head` に渡す |
| `handover_answer` | `progress/plan/importing.py` | 新設 | `handover_answer(state_dir, digest: str) -> Optional[Answer]` | `resume-answers.jsonl` で、同じダイジェストの最後の人の回答（選んだラベルと記録の位置）を返す |
| `relaunch_lane` | `progress/plan/importing.py` | 新設 | `relaunch_lane(ctx, plan, lane) -> Optional[str]` | `resume_inputs` で待っていたレーンを、人の回答の記録とダイジェストを確かめ、組（起動するコミットを含む）と段階 2〜4 のそのレーンの分を照合し直してから起動できるかを返す（起動しない理由か None） |
| `_check_start` | `progress/plan/cli.py` | 変更 | 変えない | 登録が有効なら、手元に無い計画の `--resume` を断らない。設定が無効でも、控えの `checks_lock` が真（外しが受け付けられていない）なら `resume` を通す |
| `_cmd_request_answer` | 同上 | 変更 | 変えない | 種類 `resume_inputs` の回答は `--by human` の申告を根拠にせず、`--approved <ダイジェスト>` を求め、`approved_digests` の人の回答の記録に同じダイジェストが無ければ `gate` で断る |
| `_cmd_create` | 同上 | 変更 | 変えない | 有効なら名前を判定し、`run_once` で登録する（`init` は `hold=False`） |
| `check` | `domains/hooks/guards/launch_answer.py` | 変更 | 変えない | 再開のリクエストにも当て、`resume-answers.jsonl` へ追記する |

- `resume`
  - 事前条件: 登録が有効か、控えの `checks_lock` が真（設定を無効にした後、外しが受け付けられるまで。解除を送る前に止まった PC が、期限切れのロックを取った別の PC と同時に動かないため）
  - 事後条件: 回答の無い承認の扱いは、承認が関わる範囲で 2 つに分かれる（データ構造と処理の流れの「起動の入力の確かめ」の表）
    - 計画の全体に関わる入力（計画の定義・計画の引継ぎ文書）か、事象の列の置き換え（C3）に回答が無ければ、DB と引継ぎ文書を変えずにロックを解放し、`gate` で終わる
    - 1 本のレーンにだけ関わる入力に回答が無ければ、そのレーンの `resume_inputs` のリクエストを DB に書き、そのレーンと順序の上でその後に続くレーンだけを起動しない。ほかのレーンは段階 1〜4 を通って起動し、ロックは耐久ワークフローが持ち続ける
    - どちらの場合も、返すレーンは照合が済んだものだけである
  - 副作用: git ref の push・DB（段階 1 は 1 回のトランザクション）・引継ぎ文書・worktree
- `resume` の CD の引き継ぎの保留
  - 引き継ぎの疑いは、手元のファイルに書かず、`acquire` が取得のコミットの `handover_from` に書く。取得が受け付けられた直後に落ちても、打ち直しは自分の保持のコミットから `handover_from` を読み直すので、疑いを失わない。計画の全体の承認で `gate` を返すときは、`release(..., released_by="resume_gate", handover_from=...)` で疑いを解放のコミットに写す
  - 段階 1 では、`handover_from` が空でないか `--adopt local` を選んだとき、`handover_targets` の結果を `release_handover_held` として書く。取り込むときは `plan_imported` と同じトランザクションで、取り込まないときはそれだけを 1 回のトランザクションで書く。保留の対象が組み立ての世代だけでも書く。重複のキーは、対象の種類（`pr` か `generation`）・対象を指す値（PR ならリポジトリと番号、組み立ての世代なら世代の ID）・元の保持者・固定した記録のコミットの組である。PR の番号がまだ無い世代どうしを、世代の ID で区別するためである
  - 耐久ワークフローの起動は、段階 1 の後である。耐久ワークフローのロックの更新は `handover_from` を空にする
- `place_handoffs`
  - 事前条件: 段階 1 が済んでいる
  - 事後条件: `.ndf/handoff/` の外に書かない
  - 副作用: ファイル。置き換える手元の文書は、退避先 `<名前>.local-<承認したときの手元の内容のハッシュの先頭 12 桁>.md` へコピーしてから、登録の文書を一時ファイルから `os.replace` で置く。元のパスが空になる時点を作らない。打ち直しは元のパスの内容のハッシュで、済んだ・やり直す・問い直すを決める（データ構造と処理の流れの「引継ぎ文書を置くときの検証（I10）」）
- `write_question`
  - 副作用: 状態の保存先の `resume-questions.jsonl`

**承認の回答の保存先**は、状態の保存先の `resume-questions.jsonl` と `resume-answers.jsonl` にする。設計書の図は回答を手元の記録から探すと描くが、計画が手元に無い PC には DB に回答を残すステートマシンが無い。回答の記録には、人の回答だけを記録する今の仕組み（hook `launch-answer`）を広げて使う。こうすると、AI が `--approved` を打つだけでは承認として通らない。`--approved` は、記録にあり、今の内容から求め直した値と一致するときだけ使う。人の回答を記録する入口は 2 つあり、どちらも同じ `resume-answers.jsonl` へ、ダイジェストと選んだ側を書く。Codex と Factory には `AskUserQuestion` が無いので、Claude Code の会話に限らず再開を完結できるように、端末の入口を足す（MVV の Value 15「人も AI も同じ入口から使える」）。

| 入口 | 使える環境 | 人の回答だと判断する根拠 |
| --- | --- | --- |
| `AskUserQuestion` の回答を hook `launch-answer` が記録する | 人のいる Claude Code の会話 | 登録した質問の本文のハッシュと会話の id が一致し、回答が選択肢のどれかと同じ |
| 人が自分の端末で `ndf lanes request confirm <計画> <ダイジェスト>` を打つ | どの環境でも（Codex・Factory を含む） | 標準入力と標準エラー出力がどちらも端末で、`resume-questions.jsonl` に登録した同じダイジェストの質問の本文と選択肢を表示した後に、人が承認者の名前・選ぶ側・ダイジェストの先頭 8 文字を入れ、先頭 8 文字が一致した |

端末の入口は、既存の起動設定の承認（`ndf settings launch approve` の `_confirm_terminal`）と同じ判断の根拠を使う。AI が打つコマンドは端末に結び付かないので、この入口では記録されない。どちらの入口も、記録には入口の種類（`via`）と承認者を残し、`approved_digests` と `handover_answer` は入口を区別せずに同じダイジェストの最後の回答を使う。`gate` と `resume_inputs` と `ask-handover` の結果の `items` には、Claude Code の会話での問い方と、端末で打つコマンドの両方を示す。1 本のレーンにだけ関わる入力も、同じ記録で承認を確かめる。`ndf lanes answer` の `--by human` は呼び出し元の申告で、人が答えた証拠にならないためである。

- `resume` は、レーンの組から求めたダイジェストを載せた計画のリクエスト `resume_inputs` を開き、同じ質問を `write_question` で `resume-questions.jsonl` に残す
- 人の回答は、上の表の 2 つの入口（hook `launch-answer` と `ndf lanes request confirm`）が `resume-answers.jsonl` に記録したものだけを数える
- `ndf lanes answer` でこの種類に答えるときは `--approved <ダイジェスト>` が必要で、記録に同じダイジェストの人の回答が無ければ、リクエストを回答済みにせず `gate` を返す
- 耐久ワークフローは、そのレーンを起動する直前に `relaunch_lane` で同じ記録を読み直す。リクエストが回答済みでも、記録とダイジェストが合わなければ起動しない

`resume` は、控えに済んでいない最後の書き出しがあれば `final` だけを打ち直して終わる。ロックを失った保留は、`--force` で取り直せたら `lift_hold` で解く。一時停止を経ない中断の後は、レーンを起動する前に、`lost_work` の結果を計画の知らせ（種類 `resume_lost_work`。回答を求めない）として記録する。

起動の引数は、今の `launch` の記録のうち、スキーマで型が決まった項目だけから組む。自由記述の起動の引数は使わない。承認の有無で引数の組み方は変えない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `resume` | git ref を読めない | 通信 | `Unreadable` | 止める | `work_stopped` | 何も書き換えない。打ち直せる |
| `resume` | 他人の期限内のロック | I1 | `acquire` | 止める | `gate` | `--force` |
| `resume` | 形のバージョン・`detached`・名前の重なり | 登録の内容 | 固定の直後 | ロックを解放して止める | `precondition`・`refused` | 更新するか元の PC で直す |
| `resume` | 計画の全体に関わる承認が無いか合わない | C3・計画の定義と計画の引継ぎ文書の起動の入力 | 洗い出しの後 | ロックを解放して止める | `gate`（失うものと側ごとのダイジェスト） | 承認して打ち直す |
| `resume` | 1 本のレーンにだけ関わる承認が無いか合わない | そのレーンと子の定義・引継ぎ文書・起動するコミット | 洗い出しの後 | そのレーンと順序の上で後に続くレーンだけを起動しない。ロックは保ち、ほかのレーンは段階 1〜4 を通して起動する | レーンごとの `resume_inputs`（ダイジェストを載せる） | 人の回答の後、耐久ワークフローが `relaunch_lane` で照合し直して起動する |
| `relaunch_lane` | 回答の記録が無い・ダイジェストか組が合わない・照合で読めない | 申告だけの回答・承認の後の変更・通信 | 起動の直前 | 起動しない | 合わなければ `resume_inputs` を開き直す。読めなければ `lane_not_resumable`（`reconcile_unreachable`） | 次の周回で読み直す |
| `resume` | 途中の失敗 | 任意の段階 | 各段階 | 止める | 失敗の結果 | 済んでいない最初の段階から打ち直せる |
| `place_handoffs` | 手元の内容が承認の後に変わった | 人の編集 | 書く直前 | 置かずに止める | `gate` | 段階 2 から続ける |
| `place_handoffs` | 置けないファイル | I10 | `placeable` | 飛ばす | `items` に名前を出す | — |
| `find_clone` | 0 個か 2 個以上 | clone の置き方 | 走査 | None | `lane_not_resumable`（`lane_repo_missing`） | ほかのレーンは続ける |
| `write_question` | 書けない | 権限 | 追記 | 止める | `work_stopped` | ロックは解放する |
| `approved_digests` | 他人が読める記録 | 権限 | `whole_rows` | 無いと扱う | `gate` | — |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ PC の 2 回の再開・動いている耐久ワークフロー | DB と控え | `store.run_lock`（計画の ID） | 段階 1 が済んだかは、今回の再開が書くべき事象がすべて DB にあるかで判定する。以前の再開で書いた `plan_imported` があることは、済んだ根拠にしない。取り込む再開では、今回取り込むステートマシンを先に求める。対象は、clone のあるリポジトリのステートマシンのうち、固定した記録に手元より後の事象があるものである。対象のどれか 1 つでも、取り込む範囲の最後の番号の事象が手元の DB に無ければ、未実行とする。記録のコミットが同じ `plan_imported` があっても、その範囲に含まれないステートマシンについては、済んだ根拠にしない。clone が無くて前回の取り込みから外したレーンを、clone を用意した後の再開で追記するためである（「持ち運べる形への変換」の clone の無いリポジトリの扱い）。取り込まない再開（`--adopt local` を含む）では、`handover_targets` が今回返した保留の対象（PR と組み立ての世代）のうち 1 つでも、重複のキーが同じ `release_handover_held` が無ければ未実行とする。この照合は取り込む再開でも行い、組み立ての世代は世代の ID で照合する。取り込む事象も保留の対象も無ければ、段階 1 を飛ばす |
| 別の PC の書き出し | 記録の git ref | ロックを取ってから固定する | 打ち直すと固定し直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `branch`・`relation` | `progress` の定義の移行・畳み込み | `grep -rn 'common_prefix\|def .*compare' progress` | 履歴どうしの比較は無いので新設 |
| `approval_digest`・`unverified` | `launch_records.canonical_sha` | `grep -n 'def canonical_sha' adapters/launch_records.py` | ダイジェストは使う。入力の組の照合は新設 |
| `placeable`・`place_handoffs` | 引継ぎ文書の読み書き、`core/plan/files` | `grep -rn 'handoff' progress` | 保存先の外へ出ないことを確かめて置く処理は無いので新設 |
| `find_clone` | `plan/touches._clone_of`、`Git.remote_repo` | `grep -rn '_clone_of\|def remote_repo' .` | `_clone_of` はレーンの cwd を前提にするので使えない。origin の読み取りは `remote_repo` を使う |
| `lane_head` | `domains/worktree/create.create` | `grep -n '^def ' domains/worktree/create.py` | worktree の作成は `create` を使う。HEAD の選び方は新設 |
| `write_question`・`approved_digests` | `adapters/launch_records`（`write_row`・`whole_rows`・`option_labels`・`unattended`） | `domains/hooks/guards/launch_answer.py` を読んだ | 使う。ファイルの ID を `contracts/domains/ndf-files.json` に足す |
| `resume` | `plan.resume_plan`・耐久ワークフローの起動 | `grep -n 'def resume_plan' progress/plan/__init__.py` | 最後に今の再開をそのまま呼ぶ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `branch`・`relation` | データ構造と処理の流れの「手元の記録と登録の比べ方」の表の行ごと | 件数が同じで中身が違う・短い置き換えの履歴・伏せた値だけが違う | 先頭が一致しない |
| `approval_digest`・`unverified` | 同じ入力で同じ値 | 同じ内容を別のレーンに割り当てる | 側や中身を変えると別の値。定義と引継ぎ文書が同じでも、起動するコミットか作業ブランチだけを変えると別の値で、確かめていない入力に戻る |
| `placeable`・`place_handoffs` | 置いて 2 回目は飛ばす | 伏せた本文は手元を残す。退避先へのコピーと置き換えの間で止めて打ち直すと、元のパスに手元の文書が残っていて、置き換えを完了する | `..`・シンボリックリンク・承認の後の書き換え |
| `find_clone`・`lane_head` | データ構造と処理の流れの「レーンの作業場所（段階 3）」の表の 6 行 | worktree は clone に数えない | 2 個の clone。起動の直前に作業場所の HEAD が承認した組と違えば起動しない |
| `write_question`・`approved_digests`・hook の `check` | 選んだ側のダイジェストが残る | 同じ質問の 2 回目 | 自由入力の回答・無人の会話は記録しない |
| `handover_targets`・`acquire`・`release` | ほかの PC の保持から取ると、承認の有無と起動の記録の有無によらず、結果の記録の無い PR と組み立ての世代を返す | `final_export` の解放の後は空。ほかの PC の `resume_gate`・`resume_abort`・`detach` と、種類の分からない解放の後は疑いが残る。この PC の `resume_gate` の解放の後に同じ PC で打ち直すと、疑いが無ければ付かず、あれば残る。取得の直後に落として打ち直しても保留が書かれる。`--adopt local` で、両方に初回の記録があり登録にだけ再試行がある。登録にだけ終わっていない保留があり、`release_dispatched` は無い | 未知の `released_by` は書けない |
| `confirm_terminal`・`_cmd_request_confirm` | 端末で先頭 8 文字が一致すると `via: terminal` で記録し、`approved_digests`・`handover_answer`・`relaunch_lane` がその回答を使う（Codex から再開した計画の `gate`・`resume_inputs`・`ask-handover` を完結できる） | 同じダイジェストで端末の否定の後に会話で肯定すると最後の肯定を使う | 標準入力が端末でない・登録した質問が無い・先頭 8 文字が違う・入力の中断では記録しない |
| `resume`・`_check_start`・`_cmd_create` | 別の clone で次の工程から続く。計画の全体の承認で `gate` を返して打ち直しても、ほかの PC から取った再開の保留が書かれる。`--adopt local` を選んだ再開でも保留が書かれる | 各段階の後で落として打ち直す・初回の push を通信で失敗させた計画を手元から再開する・設定を無効にした直後（外しの受け付けの前）の再開がロックを取る | 異常系の表の行ごと |
| `relaunch_lane`・`_cmd_request_answer` | 1 本のレーンの承認待ちの間、依存の無いほかのレーンが起動する。人の回答の後にそのレーンだけが起動する | 承認待ちのレーンの後に続くレーンも待つ | `--by human` だけの回答・ダイジェストの違う回答・承認の後に起動するコミットを変えた登録では起動しない |

## 再開の照合

満たす決定: 決定 12、受け入れ条件 14、18

分け方の理由: 承認を引き継ぐ判定（`approval_holds`）と戻す工程の判定（`passed_gates`）を、GitHub の読み出しから分ける。登録の内容を書き換えた場合の組み合わせを、読み出し無しでテストするためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `approval_holds` | `progress/plan/reconcile.py` | 新設 | `approval_holds(request: Request, evidence: Optional[Evidence]) -> bool` | HEAD・資料のダイジェスト・提示がリクエストと一致する承認の記録があるか |
| `passed_gates` | 同上 | 新設 | `passed_gates(view, imported: tuple[int, int], stage_defs) -> list[str]` | 取り込んだ範囲の事象で過ぎた承認ゲートの工程を返す |
| `lost_work` | 同上 | 新設 | `lost_work(manifest, view) -> list[dict]` | 一時停止を経ない中断で失われた可能性のある作業を並べる |
| `reconcile` | 同上 | 新設 | `reconcile(ctx, lanes) -> dict[str, Optional[str]]` | レーンごとに照合して書き、起動しない理由を返す。CD の引き継ぎの保留が付いた PR を指す開いた `release_stuck` があれば、再開の結果の `items` に PR とそのキーを載せ、`next` に `ndf lanes request ask-handover` の形を示す（新しい止まりの知らせは作らない） |

- `reconcile`
  - 事前条件: 段階 1〜3 が済み、ロックを持つ（一度も登録していない計画を除く）
  - 事後条件: `plan_reconciled`（レーン名）は、そのレーンの対象をすべて読めたときだけ書く。マージとリリースの確定した結果は、この PC の照合が GitHub で確かめて書いた記録（`plan_imported` の取り込んだ範囲の外にあり、リポジトリ・対象・HEAD を持つもの）だけを打ち直しで再利用する。取り込んだ範囲にある完了の記録は、読み出しを省く根拠にしない
  - 副作用: GitHub の読み出し・DB（マージとリリースの記録、`approval_verified`、開き直し）

### 分岐の条件と結果

GitHub に承認者・権限・対象への結び付きの 3 つがそろって残る経路を調べた結果は次のとおりである。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `approval_holds` | `release_ready` の承認（`ndf release-steps answer` が残す `ndf:release-approval` の記録） | 引き継げる。`land_judge.approval_state(hub, pr, None, human_only=True)` が承認で、記録の HEAD・資料の SHA-256・提示がリクエストと一致するとき |
| `approval_holds` | `ndf:merge-approval` の記録 | 開き直す。資料のダイジェストを持たず、本番へ届く承認にしか書かれない |
| `approval_holds` | 本番へ届かない設計の承認・レーンの質問とレッドラインの回答 | 開き直す。GitHub に記録が無い |
| `approval_holds` | GitHub の review の承認（`approval.via: review`） | 開き直す。リクエストと資料のダイジェストに結び付かない |

承認の対象を見分けるダイジェストは、承認資料の SHA-256（`model.MATERIAL_KEY`）と PR の HEAD である。目録の `approvals` にこの 2 つが無い承認は開き直す。

戻す工程は、登録の定義のコピーではなく、**この PC の工程のコントラクト**で決める。設計の承認ゲートは `design-gate` を持つ工程（`design`・`document-review`）、本番の承認ゲートは `deploy` である。登録の定義を書き換えてゲートを外せないようにするためである。

次の 2 つがそろうと、`reopening.plan_reopen(v, stage, later=REOPEN, ...)` で戻す。

- 取り込んだ範囲の事象で、ゲートの工程が通過した状態（`finished`・`manual_finished`・`carried`、またはモードの除外でない無効化）になっている
- 承認を確かめられない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `reconcile` | 読み出しの失敗 | 通信・権限 | 対象ごと | そのレーンを起動しない | `lane_not_resumable`（`reconcile_unreachable`） | 打ち直すと残りだけ読む |
| `reconcile` | 完了・中止のスプリントを戻せない | 終端 | `plan_reopen` の `Refused` | そのレーンを起動しない | `lane_not_resumable` | 人が作業単位をやり直すか中止する |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 打ち直した照合 | DB の記録 | `resume` の `run_lock` の中 | 書き込みは重複のキーを持つ。変わりうる対象は実行ごとに 1 回読み直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `approval_holds` | `land_judge.approval_state`・`trail.judged`（write 以上の未編集のコメントだけを数える） | `grep -rn 'def approval_state\|def judged' domains/release` | 読み出しと権限の確認に使う。一致の判定だけを足す |
| `passed_gates` | `reopening.plan_reopen`、工程のコントラクトの `gates` | `contracts/workflow/stages/*.json` と `progress/reopening.py` を読んだ | 戻す操作は使う。取り込んだ範囲で過ぎたゲートの判定は新設 |
| `lost_work` | `lane` の畳み込みのリクエストと行の状態 | `grep -n 'def read_view' -r progress/lane` | 畳み込みを入力にして新設 |
| `reconcile` | `release_ports` の GitHub の読み出し、`plan.record_release`・`answer_request` | `grep -n '^def ' progress/plan/__init__.py progress/plan/release_ports.py` | 読み出しと記録は使う。順序は新設 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `approval_holds` | 一致で引き継ぐ | 同じ HEAD の別のリクエスト | HEAD・資料・提示の違い、マージの記録だけ |
| `passed_gates` | ゲートの工程を返す | 取り込んだ範囲の外・モードの除外 | 登録の定義からゲートを消しても返す |
| `lost_work` | 4 種類を並べる | `suspended` の後は空 | — |
| `reconcile` | 済んだマージを繰り返さない | 1 実行で対象ごとの読み出し 1 回。打ち直しでは、この PC の照合が書いた完了の記録の対象を読み直さない | 失敗した対象のレーンだけ止める。登録に書き足された完了の記録だけでは、マージとリリースを完了にしない |

## 一覧

満たす決定: 決定 1、8、受け入れ条件 1、24、25、30

分け方の理由: 一覧（`listing.py`）は読み出しだけの経路にし、DB を開かず、push を呼ばない。`listing.py` が使うのは `refs` の読み出しの関数だけである。git ref を消す push は、`cli.py` の `_cmd_prune` が呼ぶ `RegistryRefs.delete` だけが行う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `entries` | `progress/plan/listing.py` | 新設 | `entries(refs, now, ttl) -> list[Entry]` | 計画ごとの作った人・時刻・状態の表示名・ロックの持ち主と最後の更新・期限切れを返し、完了と中止を後ろに並べる |
| `_cmd_list` | `progress/plan/cli.py` | 新設 | `_cmd_list(a) -> int` | 結果の形にして返す |
| `expired` | `progress/plan/listing.py` | 新設 | `expired(entry: Entry, now, retention) -> bool` | 完了か中止で、完了または中止の状態を書き出した最後の時刻（目録の `exported_at`）から保持期間を過ぎたか。ロックの `updated_at` は使わない |
| `_cmd_prune` | `progress/plan/cli.py` | 新設 | `_cmd_prune(a) -> int` | `expired` を確かめ、削除の対象のダイジェストを、削除先のリポジトリ（`push_target` で正規化した `<所有者>/<リポジトリ>`）・計画名・2 つの git ref の最新のコミットから求める。`push_target` を呼ぶのは、このダイジェストを求めるときの 1 回だけである。人の回答の記録（`importing.write_question`・`approved_digests`）に、そのダイジェストで肯定の回答があるときだけ、`RegistryRefs.delete` を呼ぶ。消す直前の push 先の確かめは `delete` の中で行い、`_cmd_prune` では繰り返さない |
| `RegistryRefs.delete` | `progress/registry/refs.py` | 新設 | `delete(plan: str, repo: str, expected: tuple[str, str]) -> Pushed` | 中で `push_target` を 1 回呼び、返った URL のリポジトリが `repo` と同じことを確かめる。その URL をそのまま `git push` に渡し（リモートの名前は渡さず、送るときに push 先を解決し直させない）、2 つの git ref を、問うたときの最新のコミットを前提に `git push --atomic --force-with-lease=<git ref>:<コミット>` の削除で消す。前提と違えば両方断られ、両方とも残る |

`entries` が読むのは、目録（`manifest.json`）とロック（`lock.json`）の 2 つだけである。事象の記録のかたまりと引継ぎ文書は、一覧に出さないので読まない。1 回の一覧で外部へ出す呼び出しは、登録の件数によらず次の 3 回に固定する。

1. `RegistryRefs.names` で、すべての git ref の名前と最新を 1 回の `git ls-remote` で読む
2. `read_paths` で、すべての計画の記録とロックの最新のコミットを 1 回の `git fetch` でまとめて取得する
3. 同じ `read_paths` の中で、2 つのファイルだけを 1 回の `git cat-file --batch` で読む

`git fetch` は手元に無いオブジェクトだけを送らせる。記録は追記だけで前のかたまりが変わらないので、2 回目からの一覧で送られるのは前回からの差分である。計画ごとに `files` を呼ぶ形は採らない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `entries`・`_cmd_list` | git ref を読めない | 通信 | `Unreadable` | 止める | `work_stopped` | 打ち直せる |
| `entries` | 1 件の目録かロックが壊れている | 手作業の push | 解析 | その計画を「読めない」で出し、続ける | `items` に出る | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `entries`・`_cmd_list` | `RegistryRefs.names`・`read_paths`、`judge`、`status_view` の表示名 | `grep -n '^def ' progress/plan/status_view.py` | 読み出し・判定・表示名を使う。`files` はコミットの全ファイルを展開するので一覧では使わない。`status_view` は手元の畳み込みが前提なので一覧の組み立ては新設 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `expired`・`_cmd_prune`・`delete` | 保持期間を過ぎた完了の計画を、肯定の回答の後に消す。`git push` に渡る宛先が、`push_target` で照らした URL そのものである。承認の後の削除 1 件で `push_target` は `delete` の中の 1 回だけ呼ばれる | 保持期間ちょうど・一時停止と実行中は期限の対象にしない | 回答が無い・否定の回答・問うた後に git ref が進んだ・削除先のリポジトリが問うたときと違う（同じ計画名とコミットを持つ複製でも）・照らした後に push 先の設定を変えたときは、両方の git ref が残る |
| `entries`・`_cmd_list` | 受け入れ条件 24 の項目。保持期間を過ぎた計画に印が付く。前後で git ref と DB が変わらない。計画が 3 件でも git の呼び出しは `ls-remote`・`fetch`・`cat-file` の 3 回で、記録のかたまりと引継ぎ文書を読まない | 作った人が空は「不明」・期限切れの実行中・0 件 | 接続できない・壊れた目録 |
