# #4575 の詳細設計: 消えたレーンを `ndf lanes start` 1 つで止まった所から再開する

設計文書 [issue-4575-design.md](./issue-4575-design.md)（以下「設計書」）の構成要素と構造を、ファイルと関数の単位へ下ろした文書である。決定と受け入れ条件の番号は、設計書の「決定の記録」と [要求仕様](./issue-4575-requirements.md) の番号を指す。振る舞いの正本は設計書で、ここは「どこに何を作るか」だけを持つ。語の定義は設計書にあり、この文書で使う主な語は次のとおりである。

| 語 | 一言で | 設計書の定義の場所 |
| --- | --- | --- |
| 指示（再開の指示） | `ndf lanes start` と、利用者が直接打った（`--instructed` の無い）`ndf lanes run` が、実行中の作業へ書く事象 | 「用語」 |
| 持ち越し | 指示を済みにせず、次の読み直しでもう一度分類する | 「指示のあった作業の分類」 |
| 順 1〜順 6 | 分類の条件の番号 | 同 |
| 席 | どの作業のための起動かを登録簿に残す値 | 「今の姿」 |
| 順番表 | レーンの事象を畳み込んで得る、作業の並びと状態 | 「今の姿」 |
| 読み直し | 耐久ワークフローが状態を読んで次の操作を決める 1 回分 | 同 |
| 生死の判定 | レーンの様子を表す値（`alive`・`ended`・`working`・`unknown`） | 同 |
| レーン・conductor・ラッパー | レーンは並列の計画の中の開発の流れ 1 本。conductor はレーンを進める AI の会話。ラッパーは conductor を起動して見守る常駐のプロセス | 同（ラッパー） |
| 耐久ワークフロー・リレーハブ（ハブ） | 耐久ワークフロー（`ndf lanes run`）がレーンの起動を決め、`ndf relay` のコマンドで頼む。ハブはその頼みを処理してラッパーを起動・停止し、登録簿を書く | 同 |
| オーガナイザー・計画のリクエスト（リクエスト） | オーガナイザーはレーンの質問と承認の窓口の会話。計画のリクエストは、その対応待ちを計画のステートマシンに開く記録 | 同 |
| 開発ループ・キー | 開発ループはスプリントを次々に続けて進める作業。この文書の「ループのキー」は、ループを書き換える期限つきの権利で、起動のキー・実行のキー（ロック）・作業のキーとは別 | 「決定 8」 |
| 区切り停止 | `ndf lanes stop` で止めること。実行中の作業は終わりまで流し、次の作業は始めない | 「今の姿」 |
| 回答の後の続きを待つ作業 | 回答が載り、conductor が `row resumed` を打っていない作業 | 「回答待ちの照合（順 4）」 |
| 照らす時刻 | 利用者の停止の時刻と比べる時刻 | 「利用者の停止」 |
| 止まりの知らせ | レーンが止まったことを知らせる計画のリクエスト（`lane_stalled`） | 「古い起動の失敗のリクエスト」「前の起動の記録を忘れる」 |
| 引き渡し・引き継ぎ | `start` が子を起動して見届けること、前のバージョンの `run` から記録を引き継ぐこと | 「`start` と実行中の `run`」 |
| 対応版のロック | 指示を読めるバージョンの `run` が持つロック。持っている間は、実行のキーのロックを次に取る権利を予約している | 同 |

この文書の「今と同じ」は「この変更の前のコードと同じ」を指す。「今の混在の断り」「今の `send`」のように、変更前のコードの部品を指す「今の」も同じである。一方、「今の持ち主の記録」「今の保存先のロック」「今の記録」「今の提示」の「今の」は、処理の時点で対象になっているものを指す。

新設する関数が 2 つ以上で、シグネチャを変える既存の関数もあるので、設計書と別のファイルにした。パスは、断りが無ければ `plugins/ndf/src/ndf/` からの相対である。

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
contracts/        conductor_input.py*  named_cap.py
core/             repo_identity.py*  durable.py  durable_sweep.py  durable_locks.py
progress/         command.py
  lane/           __init__.py  types.py  fold.py  liveness.py  launch.py  machine.py
  gate/           asking.py  release.py  entry.py
  plan/           __init__.py  cli.py  run.py  run_decide.py
                  run_types.py*  recovery_decide.py*  recovery.py*  handoff.py*
domains/relay/    hub.py  hub_decide.py  cli.py  registry.py  wrapper.py
domains/loop/     cli.py  control_decide.py
```

依存の向き: 層は `contracts` → `adapters` → `core` → `progress` → `domains` の順である（`checks/rules.json` の `structure.layers`）。矢印の右の層は左の層を import してよく、逆はしない（`domains` は `progress` を読めるが、`progress` は `domains` を読まない）。中継と進行の両方が使う起動の入力の形は `contracts` に、リポジトリの識別は `core` に置く。`progress` は `domains` を読まず、中継の判断は `ndf relay` の結果 JSON で受け取る。`plan` の中は `run_types` → `recovery_decide` → `run_decide` → `recovery`・`handoff` → `run` → `cli` の一方向である。型を `run_types` へ分けるのは、`run_decide` と `recovery_decide` が互いに読み込む輪を作らないためである。名前が `_decide` で終わるモジュールは、時計・ファイル・耐久の層を読まない。型の関係は設計書の「ドメインモデル」を指す。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `contracts/conductor_input.py` | 新設 | 起動の入力を組み、どの作業を進めるかを読み取る | `contracts.result` | `Parsed`・`Work` | `compose`・`parse`・`advances`（新設） |
| `contracts/named_cap.py` | 変更 | ハブの断りの項目の語を持つ | なし | モジュール | 定数 7 つ |
| `core/repo_identity.py` | 新設 | リポジトリの識別を求める | `adapters.git`・`core.durable` | モジュール | `repo_id`（`progress/command.py` から移す）・`of_checkout`（新設） |
| `progress/command.py` | 変更 | `repo_id` を `core` から読み込む | `core.repo_identity` | モジュール | `repo_id` と `_without_userinfo` を消す |
| `core/durable.py` | 変更 | 引き継ぎと状態の表示が使う耐久の記録の操作 | `core.durable_sweep` | `RunIdent`（新設）・`RunRecord`（変更） | `session`（変更）・`resume`・`send_to`・`steps`・`handover_path`・`restore_retired`・`holds_runs`・`attempt_id`・`run_lock_blocking`（新設） |
| `core/durable_locks.py` | 変更 | タイマーの上限を持つ、止まって待つ flock の部品を持つ | なし | モジュール | 止まる flock（新設） |
| `core/durable_sweep.py` | 変更 | 引き継ぎ中の記録を退避せず、残った一時ファイルを消す | なし | モジュール | `retire_name`・`_drop_orphans`（変更） |
| `progress/lane/__init__.py` | 変更 | 再開の指示と回答のマーカーを順番表へ書く | `progress.store` | モジュール | `request_recovery`・`pending_answer`・`resume_next`（新設）、`record_resumed`（変更） |
| `progress/lane/types.py`・`fold.py` | 変更 | 指示・回答の本文・時刻を畳み込む | なし | `LaneRow`・`Request` | `_row_from`・`_fold_plan_event`（変更） |
| `progress/lane/liveness.py` | 変更 | 指示のあった作業を分類する | `lane.types` | `Materials`・`Sorted` | `classify`・`asking_open`（新設） |
| `progress/lane/launch.py` | 変更 | 続きの入力を組み、ハブの断りを読み分ける | `contracts.conductor_input` | `Guard` | `listing`・`recover_commands`・`with_answer`（新設）、`resume_commands`・`prompt`・`goal_prompt`・`replace`・`read_spawn`・`wrappers`（変更） |
| `progress/lane/machine.py` | 変更 | 起動の許可の結果をそのまま返すことを書き足す | なし | モジュール | `admitted` の説明だけ |
| `progress/gate/asking.py` | 変更 | 同じ `id` のリクエストから、読む 1 件を選ぶ | なし | モジュール | `plan_request`（変更） |
| `progress/gate/release.py` | 変更 | 回答の無いまま閉じたリクエストを開き直す | `gate.asking` | モジュール | `_plan_request`（変更） |
| `progress/gate/entry.py` | 変更 | 回答を受け取る前の `progress next` を断る | `progress.lane` | モジュール | `_unreceived`（新設）、`_progress`（変更） |
| `progress/plan/run_types.py` | 新設 | 判断が受け渡す型 | `lane.types` | `Observe`・`Launch`・`Sleep`・`Snapshot`・`RunState` ほか | `run_decide.py` から移し、項目を足す |
| `progress/plan/recovery_decide.py` | 新設 | 指示の扱い・起動の候補・直前の確かめの判断 | `run_types` | モジュール | `settle`・`candidates`・`after_launch`・`old_failures`・`stale`・`woken`・`waits_from`（新設） |
| `progress/plan/run_decide.py` | 変更 | 読み直しの判断に指示の扱いを組み込む | `recovery_decide` | モジュール | `_candidates`・`_after_observe`・`_after_launch`・`_fail`・`_cancels_given_up`・`_notice_stalls`・`decide`（変更） |
| `progress/plan/recovery.py` | 新設 | 分類・直前の確かめ・待ちの表示の材料を読む | `liveness`・`launch`・`core.durable` | モジュール | `targets`・`facts_for`・`log_recovery`・`waits`（新設） |
| `progress/plan/handoff.py` | 新設 | `start` と `run` の起動・排他・引き継ぎ | `core.durable`・`plan.run` | `Mode` | `start_run`・`acquire`・`capable`・`take_over`・`resume_cancelled`・`notify_ready`・`wait_ready`・`wake`・`handover_state`・`notify_organizer`・`clear_handover`（新設） |
| `progress/plan/run.py` | 変更 | 指示の分類と起動し直しを耐久ステップで打つ | `recovery`・`recovery_decide` | モジュール | `target_id`（新設）、`probes`・`last_moved`・`snapshot_of`・`observe`・`first_input`・`launch_lane`・`_perform`・`advance`・`detach`（変更） |
| `progress/plan/__init__.py` | 変更 | 実行中の計画の開始と待ちの表示 | `lane` | モジュール | `start_plan`・`status_of`・`record_release`（変更） |
| `progress/plan/cli.py` | 変更 | `start`・`run`・`row resumed`・`status` の引数と結果 | `handoff`・`recovery` | モジュール | `_cmd_create`・`_cmd_run`・`_row_resumed`・`_cmd_status`・`_detach_run`・`parser`（変更） |
| `domains/relay/hub_decide.py` | 変更 | 記録の無いラッパーを区別する | なし | `Running` | `unrecorded`（新設）、`mixed`（変更） |
| `domains/relay/registry.py` | 変更 | バージョンの記録の待ち、停止の時刻の記録、起動の控え | `hub_decide`・`signals` | モジュール | `settled`・`read_stops`・`record_stop`・`stopped_since`・`stage_launch`・`commit_launch`・`take_launch`・`drop_launch`・`settle_launches`（新設）、`running`・`_version`（変更） |
| `domains/relay/hub.py` | 変更 | 対象が動いていれば止めずに断る置き換えと、断りの項目 | `registry`・`contracts.conductor_input`・`core.repo_identity` | `Context` | `_unready`・`_occupied`・`_same_work`・`_resend`・`_repeated`（新設）、`submit`・`handle`・`spawn`・`restart`・`_seated_ok`・`_unknown_to_older_hub`・`_carries_cap`（変更） |
| `domains/relay/cli.py` | 変更 | `spawn` の引数と `ls` の `stops` | `hub`・`core.repo_identity` | モジュール | `_hub`・`_parser`・`_spawn_flags_error`（変更） |
| `domains/relay/wrapper.py` | 変更 | ロックの直後に状態を書く | `registry` | `Wrapper` | `run`（変更） |
| `progress/store.py` | 変更 | 書き込みのロックを取らずに読む経路 | なし | モジュール | `open_readonly`（新設） |
| `domains/loop/control_decide.py` | 変更 | キーの引き継ぎ | なし | モジュール | `start`（変更） |
| `domains/loop/cli.py` | 変更 | `--takeover` と回答を受け取る前の `get` | `progress.lane` | モジュール | `_unreceived`（新設）、`_get`・`_add_writes`（変更） |

コード以外で触るファイルは次のとおりである（`plugins/ndf/` からの相対）。

| パス | 変える中身 |
| --- | --- |
| `contracts/workflow/progress.json` | 事象 `{"level": "lane", "kind": "row_recovery_requested", "actors": ["organizer", "durable"], "scope": "row", "from": ["running"]}` |
| `contracts/limits/relay.version-wait.json`（新設） | `seconds` 5・`interval` 0.1 |
| `contracts/limits/parallel-run.handoff.json`（新設） | `seconds` 120（引き渡しの期限。DBOS の起動と回復を含む長さ）・`interval` 0.5・`max_interval` 10（引き継ぎが対象を調べ直す間隔の上限）・`wait_max` 1800（取り消した後のロックの待ちの上限）。`seconds` は `durable.lock-wait`（300 秒）より短くする |
| `contracts/limits/relay.stop-record.json`（新設） | `seconds` 604800（7 日） |
| `contracts/limits/relay.launch-record.json`（新設） | `seconds` 600（起動の控えの照合の期間。ロックを持つラッパーも tmux のセッションも無い控えを、書いてからこの秒の後に消す） |
| `contracts/schemas/io/` の `lanes.result`・`relay.result`・`loop.result`・`progress.result` | 手で直す（設計書の「入出力のスキーマ」） |
| `contracts/schemas/io/` の `*.args`、`docs/contracts/` | `ndf check --write-spec` で生成し直す |
| `skills/development-workflow/references/parallel.md` | 再開の手順と `start` の記述 |
| `docs/glossary/glossary.json`・`docs/glossary.md`・`docs/glossary/ndf-parallel.md`（リポジトリの根から） | 「消えたレーン」「再開の指示」（設計の段階で追加済み。実装で意味が変わったときだけ直す） |

## 起動の入力の形（`contracts/conductor_input`）

満たす決定: 決定 5、受け入れ条件 2・7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `compose` | `contracts/conductor_input.py` | 新設 | `compose(plan: str, lane: str, commands: list[dict]) -> str` | 今の `launch.prompt` と同じ文を組む |
| `parse` | 同 | 新設 | `parse(text: str) -> Optional[Parsed]` | 文の中から計画・レーン・コマンドの並びを読み取る |
| `advances` | 同 | 新設 | `advances(args: Sequence[str], work: Work, repo_of: Callable[[], Optional[str]]) -> bool` | 起動の引数が、作業 `work` を進める入力を持つかを返す |

- `parse`
  - 事後条件: `compose` の定型の最初の出現の直後を `json.JSONDecoder().raw_decode` で読む。後ろに回答の本文などが続いても読める。定型が無い、JSON が配列でない、要素が `argv` を持たなければ `None`
- `advances`
  - 事後条件: 設計書の「指示のあった作業の分類」の表と同じ条件である。スプリントの ID は `argv` の要素の完全一致で比べる。対象は `progress next`・`progress cancel`・`lanes row resumed`・`lanes row end`・`loop start --row`。開発ループは、計画とレーンの名前が一致し、`loop get <レーン>` を持ち、`repo_of()` が `work.repo` と等しいときも当てる。`repo_of` は名前が一致したときだけ呼ぶ

内部の型は次の 2 つで、どちらも `NamedTuple` である。

- `Parsed(plan, lane, commands)`
- `Work(repo, plan, lane, sprint_id, loop: bool)`

定型の文字列はこのモジュールだけが持つ。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `parse` | 読めない文 | 手で書いた入力・別のバージョンの形 | `parse` | 呼び出し元へ `None` | 出力なし（当てない） | 不要 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `compose` | `launch.prompt` | `progress/lane/launch.py` を読んだ | 文をここへ移し、`prompt` は `compose` を呼ぶ |
| `parse` | `launch._last_json`・`result.command` | 同 | 前者は末尾の行の JSON 用で使えない。後者の形（`argv`）を読む |
| `advances` | `plan.lane_of_wrapper` | `progress/plan/__init__.py` を読んだ | 名前の一致だけで入力を読まないので使えない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `compose`・`parse` | `launch.goal_prompt` と `start_prompt` の出力（複数行の 1 要素）を読み戻せる | 回答の本文が後ろに続く・本文の中に定型がある | 定型なし・壊れた JSON は `None` |
| `advances` | ID の一致・開発ループの `loop get` の一致 | ID が一部だけ一致・同じ名前で別のリポジトリ | 引数が空・`repo_of` が `None` |

## リポジトリの識別（`core/repo_identity`）

満たす決定: 決定 5、受け入れ条件 1・7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `repo_id` | `core/repo_identity.py` | 変更（移動） | `repo_id(cwd: Path, root: Path) -> str` | 今と同じ値を返す。`command.repo_id` は読み込んだ名前で残す |
| `of_checkout` | 同 | 新設 | `of_checkout(cwd: Path) -> Optional[str]` | 保存先の根を持たない呼び手のために、`cwd` から同じ値を求める |

- `of_checkout`
  - 副作用: `git` を 3 回起動する（`durable.store_root` の `rev-parse` と、`Git.remote_url` の `worktree list`・`remote get-url`）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `of_checkout` | 識別を求められない | `cwd` が無い・Git の外 | `OSError`・`GitError`・`CalledProcessError` | `None` を返す（そのラッパーは当てない） | 出力なし | 不要 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `of_checkout` | `command.repo_id`・`command.store_root_of` | `grep -rn "repo_id" src/ndf` | `store_root_of` と同じ式（`durable.store_root(identity.load().name, cwd)`）で根を求め、`repo_id` を呼ぶ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `of_checkout` | 同じリポジトリの別の worktree が同じ値 | リモートの無いリポジトリはメインディレクトリのパス | Git の外は `None` |

## ラッパーの登録簿とバージョンの確認（`domains/relay/registry`・`hub_decide`・`wrapper`）

満たす決定: 決定 7、受け入れ条件 14

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_version` | `domains/relay/registry.py` | 変更 | `_version(directory: Path) -> Optional[str]` | 今の持ち主の記録（`state` が `stopped` でなく `pid` が生きている）のバージョンだけを返す |
| `running` | 同 | 変更 | `running(state_dir: Path) -> list[Running]` | 今の保存先のロックを持つのに、今の持ち主の記録が無いものを `pending=True` にする |
| `mixed` | `domains/relay/hub_decide.py` | 変更 | `mixed(own_version: str, running: list[Running]) -> Decision` | 混在の判定の条件は変えない。記録を待つ期限の後も `pending` のラッパーがあれば、旧い NDF が混在する場合と同じに起動を断る |
| `unrecorded` | 同 | 新設 | `unrecorded(running: list[Running]) -> list[str]` | 記録の無いラッパーの名前を返す |
| `settled` | `domains/relay/registry.py` | 新設 | `settled(read: Callable[[], list[Running]], deadline: float, clock, sleep) -> list[Running]` | 記録の無いラッパーが無くなるか期限まで読み直す |
| `run` | `domains/relay/wrapper.py` | 変更 | `run(self, prompt: str) -> Ended` | ロックの直後に状態を `running`（セグメントなし）で書き、`settled` の後に混在を判定する。`NDF_RELAY_ATTEMPT` が空でなければ、状態の `attempt` に持ち、`claude` の環境からは外す |
| `read_stops` | `domains/relay/registry.py` | 新設 | `read_stops(hub: Path, now: datetime) -> dict[str, str]` | 期限内の、名前ごとの最後の停止の時刻 |
| `record_stop` | 同 | 新設 | `record_stop(hub: Path, name: str, now: datetime) -> None` | 停止の時刻を書き、期限を過ぎた行を消す |
| `stopped_since` | 同 | 新設 | `stopped_since(hub: Path, name: str, since: str, now: datetime) -> Optional[str]` | 停止の時刻が `since` と同じか後なら、その時刻を返す |
| `stage_launch` | 同 | 新設 | `stage_launch(hub: Path, name: str, attempt: str, row: Mapping[str, Any], now: datetime) -> None` | 控えの下書き `<ハブの保存先>/launches/<名前>.next`（`{"version": 1, "attempt": 識別子, "at": 書いた時刻, "row": 登録簿に書く行の完成形}`）を書く。前の控えに触れない |
| `commit_launch` | 同 | 新設 | `commit_launch(hub: Path, name: str) -> None` | 下書きを `<名前>.json` へ改名して、起動の控えにする |
| `take_launch` | 同 | 新設 | `take_launch(hub: Path, name: str, attempt: str) -> Optional[dict]` | 同じ識別子の控えの行を返す。無いか識別子が違えば `None`。控えは消さない（呼び手が登録簿を書いた後に `drop_launch` を呼ぶ） |
| `drop_launch` | 同 | 新設 | `drop_launch(hub: Path, name: str) -> None` | 名前の控え・下書き・一時ファイルを消す。無ければ何もしない |
| `settle_launches` | 同 | 新設 | `settle_launches(hub: Path, holder: Callable[[str], Optional[str]], locked: Callable[[str], bool], has_session: Callable[[str], bool], now: datetime) -> None` | 残った控えを照合する。`holder` はロックを持つラッパーの記録の識別子、`locked` はロックの有無、`has_session` は tmux のセッションの有無を返す |

- `settled`
  - 事後条件: `deadline` は呼び手が 1 回の要求で 1 つ作る。ロックが空いたラッパーは `read` の結果から消える
- `record_stop`
  - 事前条件: `hub.lock` を持つ
  - 副作用: `<ハブの保存先>/stops.json`（`{"version": 1, "stops": {名前: 時刻}}`）を `signals.replace_json` で置き換える
- `stage_launch`・`commit_launch`・`drop_launch`・`settle_launches`
  - 事前条件: `hub.lock` を持つ
  - 事後条件: 下書きは `signals.replace_text(path, text, mode=0o600)` で書く。`launches/` は書く前に `0700` で作り、既にあれば `0700` に直す。`replace_json` は使わない。`commit_launch` は `os.replace` だけを打つ
- `settle_launches`
  - 事後条件: `launches/` が無いか空なら、何も呼ばずに戻る。控えごとに次の順で当てる。(1) `locked` が真で `holder` が控えの識別子と同じなら、控えの行を `save_registry` で書いてから控えを消す (2) `locked` が偽で、`at` から `relay.launch-record` の秒を過ぎ、`has_session` が偽なら消す。`has_session` は、ロックが無く期間を過ぎた控えにだけ呼ぶ (3) ほかは残す。下書き（`.next`）と一時ファイルは消す
- `save_registry`
  - 事後条件: 登録簿も `replace_text(..., mode=0o600)` で書く（行の `args` は回答の本文を含みうる）
- `run`
  - 副作用: `wrapper.json` を書く。`_write_state` は今のまま使う（セグメントが無ければ `section` は `null`）

停止の時刻はマイクロ秒までの UTC の ISO 8601 で書く。`signals.now_iso` は秒までなので使わない。秒に切り捨てると、指示の直後の停止が指示より前に見える。順番表の事象の時刻は SQLite ではタイムゾーンの無い値で戻るので、比べる前に UTC を付ける。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_version` | 記録が壊れている | 書きかけ・手の編集 | `read_state` | 呼び出し元へ `RegistryError`（今と同じ） | `ndf relay` の `invalid` | 打ち直せる |
| `settled` | 期限まで記録が無い | 起動の途中で止まった | `clock` | 最後の一覧を返し、`mixed` が断る | 今と同じ混在の断り | 打ち直せる |
| `record_stop` | 書けない・読めない | 容量不足・権限・破損 | `OSError`・`RegistryError` | `handle` が捕まえて対象は止め、停止の要求は失敗で返す | `ndf relay stop` が `invalid`（止めたことと、停止の時刻が残らず起動し直されうることを文に書く） | 原因を直して打ち直すと時刻が残る |
| `read_stops` | ファイルが壊れている | 手の編集 | JSON の読み | `RegistryError`。起動の要求は断り、停止の要求は上の行のとおり対象を止める | `invalid` | ファイルを消して打ち直す |
| `run` | 状態を書けない | 容量不足 | `OSError` | 今の状態の書き込みと同じ（例外で終わる） | 起動の失敗 | 打ち直せる |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 停止の要求と起動の要求 | `stops.json` | `hub.lock` の中でだけ書く | 同じ名前は後の時刻で上書きする |
| 起動の途中のラッパーと混在の判定 | `wrapper.json` | ロックなしで読み、`pid` と状態で持ち主を見分ける | 記録が無ければ読み直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `unrecorded` | `mixed` の絞り込み | `hub_decide.py` を読んだ | 断らずに名前だけ要るので別にする |
| `settled` | `hub._wait_until` | `hub.py` を読んだ | `Context` に結び付いていてラッパーから呼べないので、時計と眠りを引数にする |
| `read_stops`・`record_stop` | `read_registry`・`save_registry` | `registry.py` を読んだ | 同じ書き方（`replace_json`）を使う。登録簿の行は停止で消えうるので別のファイルにする |
| `stopped_since` | なし | `grep -rn "stopped_at" src/ndf` | 新しく書く |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `stage_launch`・`commit_launch`・`take_launch`・`settle_launches` | 下書きは前の控えを変えず、`commit_launch` の後に同じ識別子で読める。`drop_launch` の後は無い。同じ識別子のロックを持つ控えは登録簿へ書いて消す。umask が 0 でも置き場は `0700`、控え・下書き・登録簿・要求とその一時ファイルは `0600`（本文を書く前の権限を確かめる） | 違う識別子は `None`。照合の期間の前は残り、後は消える。ロックかセッションがある名前は期間の後も残る（時刻は引数で渡す）。置き場が空なら `locked`・`has_session` を呼ばない。残った下書きは消える | 壊れた控えは `RegistryError`。`settle_launches` は壊れた控えもファイルの更新時刻で期間を過ぎ、ロックもセッションも無ければ消す |
| `_version`・`running` | 持ち主の記録のバージョン | 前の持ち主の記録（`stopped`・死んだ `pid`）は未記録 | 壊れた記録は `RegistryError` |
| `settled` | 2 回目の読みで記録が現れる | 複数の未記録でも待ちの合計は 1 つの期限 | 期限切れで `mixed` が断る。10.x のロックは待たない |
| `record_stop`・`stopped_since` | 同じ時刻と後で当たる | 7 日ちょうど・前の停止・別の名前 | 壊れたファイル |
| `run` | 状態を書いた後に混在を判定する | 同じメジャーは通る | 違うメジャーは断る |

## リレーハブと `ndf relay`（`domains/relay/hub`・`cli`）

満たす決定: 決定 6・7、受け入れ条件 7・13・14

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_write_request`・`drain` | `domains/relay/hub.py` | 変更 | 同じ | ハブの保存先を書く前に `0700` で作り（既にあれば直す）、要求のファイルを `replace_text(..., mode=0o600)` で書く。`drain` は各要求を処理する前に `settle_launches` を呼ぶ（控えが無ければディレクトリを 1 回見るだけで戻る。理由と採らなかった案は設計書の「起動の控え」） |
| `submit` | `domains/relay/hub.py` | 変更 | `submit(ctx, request) -> Outcome` | `version-pending` が返れば、排他の外で待って同じ要求を出し直す（以下この節で、要求を「書き直す」は同じ要求を出し直すことで、登録簿の行を「書き直す」は行の内容を更新することである）。`no_wait` なら出し直さずに結果を返し、旧版のハブが要求の種別を知らずに断った場合は `older-hub` にして返す。停止の要求（`stop-recorded`）は、旧版のハブに断られたら出し直す |
| `_resend` | 同 | 新設 | `_resend(ctx, request, data, deadline) -> Optional[dict]` | 返事から、書き直す要求（無ければ `None`）を決める |
| `_unknown_to_older_hub` | 同 | 変更 | 同じ | 新しい種別 `replace-guarded`（`--if-stopped`・`--keep-seat`・`--attempt` のどれかを持つ要求）と `stop-recorded` も旧版の断りと見分ける。`no_wait` でなければ、対応版が処理するまで書き直す |
| `_carries_cap` | 同 | 変更 | 同じ | `--seated` の無い新しい種別にも呼び手の上限を載せる |
| `handle` | 同 | 変更 | `handle(ctx, req) -> Outcome` | 停止の時刻を書いて対象を止める（手順は表の下の「`handle` の停止の手順」）。`replace-guarded` は `spawn` へ回す |
| `spawn` | 同 | 変更 | 同じ | 下の順で確かめて起動し、行に `repo` を残す |
| `restart` | 同 | 変更 | `restart(ctx, name, since: Optional[str] = None) -> Outcome` | `since` の後の停止なら `stopped`。未記録があれば `version-pending` |
| `_unready` | 同 | 新設 | `_unready(ctx, name, others) -> Optional[Outcome]` | 未記録なら `version-pending`、混在なら今の断り |
| `_repeated` | 同 | 新設 | `_repeated(ctx, req, name, running) -> Optional[Outcome]` | 対象がロックを持ち、今の持ち主の記録の `attempt` が要求と同じ場合を扱う。`take_launch` が行を返せば、登録簿へ書いて `drop_launch` を呼び、`repeated` を載せた成功を返す。返さず、登録簿にその名前の行があれば、行に触れずに同じ成功を返す。どちらも無ければ `None`（続く判定へ進む。要求の内容では行を書かない）。記録がまだ無ければ `version-pending` |
| `_replace_ready` | 同 | 変更 | `_replace_ready(ctx, name, entry, target, attempt: str, row: Mapping[str, Any]) -> Optional[Outcome]` | 起動の条件を確かめ、控えの下書きを書いてから対象を止め、下書きを控えにする。`restart` も同じ関数を通る |
| `_occupied` | 同 | 新設 | `_occupied(ctx, req, name, running, entries) -> Optional[Outcome]` | `running` と `same-work` の断り |
| `_same_work` | 同 | 新設 | `_same_work(req, name, running, entries) -> Optional[str]` | 同じ作業を進める別の名前のラッパーの名前 |
| `_seated_ok` | 同 | 変更 | 同じ | 行が無いか席が空の断りに `{"refusal": "no-seat"}` を載せる |
| `_spawn_flags_error` | `domains/relay/cli.py` | 変更 | 同じ | `--if-stopped`・`--keep-seat`・`--attempt` は `--replace` を、`--work-*` は `--if-stopped` を、`--repeat-only` は `--attempt` を要する。`--keep-seat` は `--seated`・`--if-stopped` と併せない。`--attempt` はどれとも併せられる |
| `_parser` | 同 | 変更 | 同じ | `spawn` の引数を足し、`OWN_OPTIONS`・`OWN_FLAGS` にも足す |
| `_hub` | 同 | 変更 | 同じ | 引数を要求へ写し、`ls` は `metrics.stops` を返し、`stop <名前>` は `stop-recorded` を出す。`stop --all`（`_stop_all`）は下の `_stop_all` の事後条件のとおり（`_stop_one` は無くす） |

**`handle` の停止の手順**

1. `stop-recorded` と `stop` は、処理の初めに停止の時刻を書く。書けなくても対象を止め、失敗を返す
2. `names` を持つ要求は、全部の名前の時刻を書いてから、tmux にある対象のセッションをすべて終了させる
3. `stop_wait` の 1 つの期限の中で、まとめてロックの空きを待つ
4. 名前ごとの結果を `items` に載せる

tmux に無い対象は次の表のとおりに扱う。`signalled` は停止シグナルのファイルを置けた名前の並びである。

| 条件 | 結果 |
| --- | --- |
| `signalled` にある | 終了を待たずに成功（「tmux の外。今のセッションが終わると止まる」） |
| `signalled` に無く、ロックが持たれている | 失敗（「停止シグナルを置けず、tmux の外なので止められない」） |
| `signalled` に無く、ロックが空いている | 成功 |

- `spawn`
  - 事後条件: 起動した行は `repo` を持つ（要求にあるときだけ）。`restart` は行の値を引き継ぐ。起動するラッパーの環境には、いつも `NDF_RELAY_ATTEMPT` を入れる（要求に `attempt` が無ければ空。`NDF_RELAY_SPIN` と同じ理由）。`restart` は止める前の対象の記録の `attempt` を入れる
  - 事後条件: 置き換え・`restart`・対象の無い起動は、`_replace_ready` で次の順に打つ。(1) `_preflight` (2) `attempt` が空でなければ `stage_launch`。行は、登録簿に書く完成形（`{**entry, "version": ctx.version}`。`restart` は `{**_current(entry), "version": ctx.version}`）である。書けなければ、対象を止めずに `invalid` を返す (3) 対象を止める。止められなければ下書きを消し、前の控えに触れずにその結果を返す (4) `attempt` が空なら `drop_launch`、空でなければ `commit_launch`
  - 事後条件: 起動に成功したら、控えに書いたのと同じ行を登録簿へ書いてから控えを消す。起動に失敗したら、tmux のセッションが無く、ロックを持つラッパーも無い場合だけ控えを消し、どちらかが残れば控えを残す。`restart` は今と同じに成否によらず行を登録簿へ書き、その後に控えを消す。停止の要求で対象が止まった名前の控えも消す
  - 副作用: tmux のセッションの停止と作成、登録簿の書き込み
- `_stop_all`
  - 事後条件: 動いているラッパーが 0 本なら、要求を出さず、`items` が空で `metrics.stopped` が 0 の成功を返す
  - 事後条件: 全対象に停止シグナルのファイルを置く。置けない名前があっても後続を続ける。その後、`{"kind": "stop-recorded", "names": [全対象], "signalled": [置けた名前]}` を 1 件出す
  - 事後条件: 名前ごとの `ok` は、ハブの結果が成功の場合に真（ハブは上の `handle` のとおりに、シグナルの成否を合わせて判定する）。ハブが応答しなければ全部を偽にし、置けたシグナルは残ると `summary` に書く。`metrics.stopped` は `ok` の本数で、1 本でも偽なら今と同じ `refused` で返す
- `_hub`
  - 事後条件: `--repo-id` が無く、起動の入力が開発ループ（`loop get`）を持つときだけ、`of_checkout(cwd)` を要求に添える。`hub.lock` の外で行う

`spawn` に足す引数は次のとおりである。

- `--if-stopped`
- `--keep-seat`（作業を始める起動で、同じ席の動いているラッパーを残す）
- `--attempt <識別子>`（同じ試行で起動済みのラッパーを残す）
- `--repeat-only`（同じ試行で起動済みかを確かめるだけで、何も起動せず止めない）
- `--work-sprint <ID>`・`--work-lane <レーン>`・`--work-loop`
- `--no-wait`・`--unless-stopped-since <時刻>`
- `--repo-id <識別>`

作業の識別の計画名は今の `--plan` を、リポジトリは `--repo-id` を使う。断りの項目の語は `contracts/named_cap` の定数（`NO_SEAT`・`RUNNING_REFUSAL`・`SAME_WORK`・`VERSION_PENDING`・`OLDER_HUB`・`STOPPED_REFUSAL`・`NOT_REPEATED`）だけに書く。

### 処理の手順

`spawn` は上から順に確かめ、最初に当たった結果を返す。どれも対象を止める前である。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `spawn` | 要求に `unless_stopped_since` があり、`stopped_since` が当たる | `stopped`（`stopped_at` を載せる） |
| `spawn` | 要求に `attempt` があり、対象がロックを持ち、今の持ち主の記録がまだ無い | `version-pending`。何も止めない |
| `spawn` | 要求に `attempt` があり、対象がロックを持ち、記録の `attempt` が同じ | `_repeated` が成功を返せば何も止めない。控えも登録簿の行も無ければ、次の行へ進む |
| `spawn` | 要求に `repeat_only` があり、上の 2 行に当たらない | `not-repeated`。何も止めず起動しない |
| `spawn` | 対象を除いて記録の無いラッパーがある | `version-pending`（`name` と `unversioned`） |
| `spawn` | 対象を除いたラッパーでバージョンが混在 | 今の混在の断り |
| `spawn` | `replace` でなく対象が動いている | 今の「既に動いている」 |
| `spawn` | `if_stopped` で、対象がロックを持つ | `running` |
| `spawn` | `keep_seat` で、対象がロックを持ち、登録簿の行の `seat` が要求と同じ | `running` |
| `spawn` | `if_stopped` で、作業の識別があり、`_same_work` が名前を返す | `same-work` と `name` |
| `spawn` | `seated` で `_seated_ok` が断る | `no-seat`（別の席は項目なし） |
| `spawn` | `seated` でなく上限を超える | 今の `max-named` |
| `spawn` | ほか | 今と同じに止めてから起動する |

- 繰り返しの終わる条件（`submit`）: `version-pending` の書き直しは、最初の返事から `relay.version-wait` の秒まで。過ぎたら今と同じ混在の断りの文にする。書き直しの要求には、`unless_stopped_since` が無ければ最初の要求の時刻を持たせる
- 計算量の注意（`_same_work`）: 調べるのはロックを持つ別名のラッパーの行だけで、識別は行の `repo`、無ければ `cwd` ごとに 1 回求める

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `spawn` | 停止の記録・状態を読めない | 壊れたファイル | `RegistryError` | `handle` が `invalid` にする | `ndf relay spawn` の `invalid` | 打ち直せる |
| `submit` | `no_wait` の要求を旧版のハブが断る | 旧版がハブの排他を持つ | `_unknown_to_older_hub` | 書き直さず `older-hub` で返す | 呼び手の扱い | 呼び手が打ち直す |
| `submit` | ハブが応答しない | 旧版がハブを持ち続ける | `hub_wait` | 今と同じ `wait_timeout` | 起動の失敗に数える | 打ち直せる。耐久ワークフローは同じ識別子で打ち直す |
| `_same_work` | 行の `cwd` から識別を求められない | ディレクトリが無い | `of_checkout` が `None` | そのラッパーは当てない | なし | 不要 |
| `_hub` | `--repo-id` が無く識別を求められない | Git の外 | 同 | `repo` を載せずに起動する | なし | 不要 |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `handle` | 断りの項目を含む結果 | 結果 JSON と `hub-log.jsonl`（今の形） | 起動の入力の本文 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_resend` | `submit` の旧版向けの書き直し | `hub.py` を読んだ | 同じ `_write_request` を使い、判断だけを分ける |
| `_unready` | `_refused`・`hub_decide.mixed` | 同 | 両方を呼ぶ |
| `_occupied` | `spawn` の `target` の判定 | 同 | `target` は tmux も見るので、ロックを持つかは `registry.all_running` の名前で見る |
| `_same_work` | `conductor_input.advances` | 本書 | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `spawn` | 止まった対象を起動し行に `repo` | 席が空の行・行なし・席を書く前のバージョンの行 | `running`・`same-work`・`stopped`・`no-seat` で tmux を止めない。`keep_seat` は同じ席なら止めず、別の席・席の無い行なら置き換える。同じ `attempt` の記録を持つラッパーは、控えがあれば登録簿の行が無くても止めずに成功し、行を戻して控えを消す。戻した行は `version` を含めて通常の起動の行と同じで、要求の `cwd` と入力が違っても控えの値になる。控えが無く行があれば（起動の成功の後）、行に触れずに成功する。控えも行も無ければ `repeated` にしない（`repeat_only` は `not-repeated`）。控えの下書きを書けなければ、置き換えも `restart` も対象を止めない。対象を止められなければ前の控えが残る。起動の確認が失敗してセッションが残れば控えを残し、セッションもロックも無ければ消す。起動の成功の後は控えが残らない。違う `attempt` は置き換える。記録がまだ無ければ `version-pending` |
| `handle` | 動いていない名前への `stop-recorded` と `stop` も時刻を書く | 置き換えの中の停止は書かない。旧版のハブが `stop-recorded` を断れば、呼び手は書き直す。`signalled` にある tmux の外の対象は、時刻を書いて待たずに成功し、`signalled` に無くて動いている対象は失敗する。`stop --all` は対象が 0 本なら要求を出さない。1 本のシグナルを置けなくても残りの対象には置く。置けなかった対象は tmux で止められなければ失敗になり、`metrics.stopped` に数えない。全部のシグナルを置いた後に要求を 1 件だけ出し、ハブの応答が無くてもシグナルは置かれている。`names` の待ちは対象の数に比例して延びない | 知らない種別 |
| `submit`・`_resend` | 記録の後の書き直しで通る | 期限切れ・`no_wait`・旧版の「知らないリクエスト」（`no_wait` は `older-hub`、ほかは書き直し） | 待つ間の停止で `stopped` |
| `_hub`・`_spawn_flags_error` | 引数が要求へ写る。`ls` が `stops` を返す | 開発ループでない手動の起動は Git を起動しない | 組み合わせの誤りは終了コード `invalid` |

## レーンの順番表（`progress/lane`）と事象の表

満たす決定: 決定 1・2、受け入れ条件 8・9・12、不変条件 I1

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `request_recovery` | `progress/lane/__init__.py` | 新設 | `request_recovery(conn, view: PlanView, actor: str) -> list[str]` | 実行中の作業すべてへ指示を書き、スプリントの ID を返す |
| `record_resumed` | 同 | 変更 | `record_resumed(conn, sprint_id: str, actor: str, answer_seq: Optional[int]) -> Optional[int]` | 番号が最後の回答と同じならマーカーを書く |
| `pending_answer` | 同 | 新設 | `pending_answer(conn, sprint_id: str) -> Optional[PendingAnswer]` | 回答の後の続きを待つ作業の、番号と本文 |
| `resume_next` | 同 | 新設 | `resume_next(sprint_id: str, seq: int) -> dict` | `row resumed <ID> --answer <番号>` の `next` を組む |
| `_row_from` | `progress/lane/fold.py` | 変更 | 同じ | 下の項目を畳み込む |
| `_fold_plan_event` | 同 | 変更 | `_fold_plan_event(view, ev: model.Event) -> PlanView` | リクエストに開いた時刻を持たせる |

- `request_recovery`
  - 事前条件: 呼び手のトランザクションの中。計画の状態は呼び手が確かめる
  - 事後条件: 中止した計画でも書く。未着手と終わった作業には書かない
  - 副作用: レーンのステートマシンへの追記（`lock_plan` の後に `store.append_events`）
- `record_resumed`
  - 事後条件: レーンの外のスプリントは今と同じく `None`。番号が違う・無いときは書かずに `AnswerMismatch`（`model.Refused` の子。`pending: Optional[PendingAnswer]` を持つ）を送出する。番号の読みと書き込みは、`lock_plan` を取った同じトランザクションで行う

`LaneRow` に足す項目は `recovery_seq: int = 0`・`recovery_at`・`answer_body: str = ""`・`started_at` である。`Request` には `opened_at` を足す。回答の本文は `row_answered` の payload の `answer` から取り、`answer` の文字列が無ければ JSON のまま持つ。`PendingAnswer(seq, body)` は `lane/types.py` に置く。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `request_recovery` | 追記がぶつかる | 同時の書き込み | `store.Conflict` | 呼び出し元へ返す | `start` が `refused`。`run` は終了コード 0 でない | 打ち直せる |
| `record_resumed` | 番号が無い・違う | 古い入力 | 関数の中 | 書かずに `AnswerMismatch` | 下の `_row_resumed` | 返った `next` を打つ |
| `pending_answer` | スプリントが無い | レーンの外 | `sprint_row` | `None` | なし | 不要 |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `start`・`run`・`answered`・`row resumed` | レーンのステートマシン | `lock_plan` と事象の番号の照合 | 指示は追記だけで、重ねて書くと最後の番号が効く |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `request_recovery` | `cancel_pending`・`checked_write` | `progress/lane/__init__.py` を読んだ | `cancel_pending` と同じ形で書く。指示は組み換えでないので `checked_write` を通さない |
| `pending_answer` | `sprint_row`・`LaneRow.awaiting_next` | 同 | 使う |
| `resume_next` | `result.command` | 同 | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `request_recovery` | 実行中の 3 レーンに 1 件ずつ | 中止した計画・実行中が無い | 未着手へ直に書くと表の検査が断る |
| `record_resumed` | 同じ番号で書く | 間に回答が増えた・番号なし・レーンの外 | 書かずに本文と番号を持つ |
| `_row_from`・`_fold_plan_event` | 指示の番号と時刻・回答の本文・開いた時刻 | 2 回目の指示 | 知らない種類は読み飛ばす |

## 生死の判定（`progress/lane/liveness`）

満たす決定: 決定 3、受け入れ条件 7・9・11

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `classify` | `progress/lane/liveness.py` | 新設 | `classify(m: Materials) -> Sorted` | 設計書の分類の表の順 1〜6 を当てる |
| `asking_open` | 同 | 新設 | `asking_open(requests: Iterable[Request], row: LaneRow, lane: str, release_id: Optional[str]) -> bool` | 今の作業の未回答の質問かリリースのリクエストが開いているか |

内部の型は次の 2 つである。

- `Materials(listed: bool, expected_running: bool, other: Optional[str], cancelled: bool, awaiting: bool, asking: bool, sprint: str)`
- `Sorted(kind, other: Optional[str] = None)`

`Materials` の項目は次のとおりである。

| 項目 | 中身 |
| --- | --- |
| `listed` | ラッパーの一覧を読めたか |
| `expected_running` | 期待する名前のラッパーが動いているか |
| `other` | 同じ作業を進める別の名前のラッパーの名前。無ければ `None` |
| `cancelled` | 計画が中止か |
| `awaiting` | 回答の後の続きを待つ作業か |
| `asking` | 今の作業の未回答の質問かリリースのリクエストが開いているか（`asking_open`） |
| `sprint` | 工程の様子。`working`・`idle`・`gate`・`unknown` |

`kind` の語は `done`・`carry`・`lost`・`ended` で、このモジュールの定数にする。`classify` が返すのは `done`（期待する名前のラッパーが動いていて、指示を済ませる）・`carry`（持ち越す）・`lost`（消えた）の 3 つである。`ended`（作業そのものが完了か中止）は `classify` が返さない。`recovery.targets` が、指示を持つ完了・中止の作業を `ended` として `works` に載せ、`classify` には実行中の作業だけを渡す。

`sprint` は今の `sprint_wait` の語を使う。ただし指示の分類では、`ndf progress wait` の結果が `stopped` で、`wait_timeout` でも `metrics.machine_id` を持つ結果でもなければ（記録を読めない停止理由）、`recovery` が `unknown` にする。`sprint_wait` と生死の判定は変えない。

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `classify` | `listed` が偽 | `carry` |
| `classify` | `expected_running` | `done` |
| `classify` | `other` がある | `carry`（名前を持つ） |
| `classify` | `cancelled` でも `awaiting` でもなく `asking` | `carry` |
| `classify` | `sprint` が `working` か `unknown` | `carry` |
| `classify` | ほか | `lost` |
| `asking_open` | 開いた `lane-release` の `id` が `release_id` と同じ | 真 |
| `asking_open` | 開いた `lane_question` のレーンが同じで、`opened_at` が `row.started_at` と `row.answered_at` の両方より後 | 真 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `classify` | 6 行それぞれ | 中止した計画の作業と回答の後の作業は順 4 を飛ばす | 一覧もスプリントも読めない |
| `asking_open` | 今の提示の `id` | 古い提示の `id`・回答より前の質問・閉じたリクエスト | `release_id` が `None` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `classify` | `judge`・`sprint_wait` | `liveness.py` を読んだ | 生死の判定は順と分けが違うので使えない。`sprint_wait` と `wrapper_running` は使う |
| `asking_open` | `release.release_request_of` | `gate/asking.py` を読んだ | 質問（`Question`）が要るので使えない。`id` で照らす |

## 起動の呼び出し（`progress/lane/launch`）

満たす決定: 決定 5・6・8、受け入れ条件 1・2・8・13

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `resume_commands` | `progress/lane/launch.py` | 変更 | `resume_commands(sprint_id, seq: int, loop=None, takeover: bool = False) -> list[dict]` | `row resumed --answer` から続ける並び。`takeover` は引き継ぎを先頭に置く |
| `recover_commands` | 同 | 新設 | `recover_commands(sprint_id, loop: str) -> dict` | `loop start <レーン> --row <ID> --session <S> --takeover` を組む |
| `goal_prompt` | 同 | 変更 | `goal_prompt(plan, lane, sprint_id, loop=None, takeover: bool = False) -> str` | `takeover` なら開発ループの引き継ぎを並びの先頭に足す |
| `with_answer` | 同 | 新設 | `with_answer(text: str, body: str, marks: bool) -> str` | 直近の回答の本文を後ろに足す。`marks` が真なら、あわせて「`row resumed` が断られたら後のコマンドを打たない」の 1 文を足す |
| `prompt` | 同 | 変更 | 同じ | `conductor_input.compose` を呼ぶ |
| `replace` | 同 | 変更 | `replace(repo, plan, lane, cwd, first, seat: Seat, guard: Guard = Guard()) -> dict` | `--repo-id`・`--no-wait`・時刻・`--attempt`・`--repeat-only` と、対象が動いていれば止めずに断る指定（`--if-stopped`・`--keep-seat`）を渡す |
| `read_spawn` | 同 | 変更 | 同じ | 断りの項目を結果の項目にする |
| `listing` | 同 | 新設 | `listing(run=None, activity=False) -> Optional[tuple[dict, dict]]` | ラッパーの一覧と停止の時刻 |
| `wrappers` | 同 | 変更 | 同じ | `listing` の一覧の側を返す |

`Guard(since: Optional[str] = None, work: Optional[Work] = None, keep_seat: bool = False, attempt: Optional[str] = None, repeat_only: bool = False)` は `NamedTuple` である。`work` があれば `--if-stopped` と `--work-*` を、`keep_seat` があれば `--keep-seat` を、`attempt` があれば `--attempt` を、`repeat_only` なら `--repeat-only` を付ける。`work` を持つのは指示による起動し直しだけで、`keep_seat` を持つのは作業を始める起動だけである。2 つを併せ持つ起動は無い。耐久ワークフローの起動は `--no-wait` を常に付ける。`read_spawn` の返りは次の形にする（`ok` と `detail` はいつも持つ）。

| 断りの項目 | 返りに足す項目 |
| --- | --- |
| `max-named` | `waiting`（今と同じ） |
| `no-seat` | `no_seat: True` |
| `running` | `running: True` |
| `same-work` | `same_work: <名前>` |
| `version-pending` | `pending: True` |
| `stopped` | `stopped: <停止の時刻>` |
| `older-hub` | `older_hub: True` |
| `not-repeated` | `not_repeated: True` |
| 断りの項目ではなく、停止理由が `wait_timeout` か、結果の JSON が無い | `unanswered: True` |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `replace` | 打てない・結果が読めない | 導入が壊れた・引数を知らない旧い導入が選ばれた | `OSError`・結果 JSON なし | `ok: False` と標準エラーの末尾（今と同じ） | 起動の失敗に数える | 打ち直せる |
| `listing` | 一覧を読めない | コマンドの失敗 | `_probe` | `None`（分類は持ち越し） | なし | 次の読み直し |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `recover_commands` | `loop_commands` | `launch.py` を読んだ | 作業を始める並びで `--takeover` を持たないので別にする |
| `with_answer` | `start_prompt` | 同 | 後ろへ足すだけなので別の関数にする |
| `listing` | `wrappers`・`_probe` | 同 | `_probe` を使い、`wrappers` はこれを呼ぶ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `resume_commands`・`goal_prompt` | 番号を持つ。開発ループは引き継ぎが `row resumed` より前 | 中止の並びは `loop start` を持たない | — |
| `with_answer` | 本文を含み `conductor_input.parse` が読める | 本文が複数行 | 本文が空なら足さない |
| `replace`・`read_spawn` | 引数の並び | 断りの 8 種類と `unanswered`。`repeated` を持つ成功は `ok: True` | 結果 JSON なし |

## リリースのリクエストと工程を進めるコマンド（`progress/gate`）

満たす決定: 決定 3、受け入れ条件 8・9

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `plan_request` | `progress/gate/asking.py` | 変更 | 同じ | 同じ `id` のうち、回答を持つもの（複数なら最後に開いたもの）、無ければ開いているもののうち最後に開いたものを返す。どちらも無ければ `None` |
| `_plan_request` | `progress/gate/release.py` | 変更 | 同じ | 上が `None` なら同じ `id` で開き直す。計画の ID を引いて `lane.lock_plan` を取り、その後に待っている質問・提示・リクエストを読み直す。現在の質問から求めた `request_id` が `request_id(q)` と一致するときだけ、古い提示を閉じて開く |
| `record_release` | `progress/plan/__init__.py` | 変更 | 同じ | 回答を提示（依頼の `id`）ごとに 1 件だけ保存する |
| `_unreceived` | `progress/gate/entry.py` | 新設 | `_unreceived(st, machine_id: str) -> Optional[dict]` | 回答の後の続きを待つ作業なら、断りの結果を組む |
| `_progress` | 同 | 変更 | 同じ | `next` は、回答の取り込みと見直しより前に `_unreceived` を調べる |

- `_plan_request`
  - 事後条件: 確認と作成を、計画の排他（`lane.lock_plan`）を取った 1 つのトランザクションで行う。同時に呼んでも、同じ提示への開いたリクエストは 1 件である
  - 事後条件: 排他を取った接続で現在の質問を読み、保存済みの提示を反映する。その質問から求めた `request_id` が、呼び出し時の `request_id(q)` と一致する場合だけ処理を続ける。スプリントが待っていないか一致しなければ、何も閉じず作らずに `None` を返す。読み直しは排他を取った接続で行い、別の接続でステートマシンを開かない（SQLite の書き込みのロックと取り合うため）
- `record_release`
  - 事後条件: 計画の排他（`lane.lock_plan`）を取ってから計画を読み、同じトランザクションで確かめて書く。中身の `kind` が `lane-release` の依頼は、渡されたキーも含めて提示（依頼の `id`）ごとにまとめる
    - その `id` の依頼が既に回答（`release`）を持てば、`model.Refused`（回答を持つ依頼のキーと、残った重複は `ndf lanes request close` で閉じることを文に書く）で何も書かない
    - 提示ごとに、渡されたキーのうち最後に開いた 1 件だけを、`release` を持つ `request_closed` で閉じる
    - 同じ `id` のほかの開いた依頼（渡されたものと渡されていないもの）は、`release` を持たない `request_closed`（理由「同じ提示の依頼へ回答した」）で閉じる
    - `release` の `batch` は、今と同じに渡されたキーの並びを持つ。`release_counts` は `release` を持つ依頼を数えるので、同じ提示は 1 件になる
  - 種類の語 `RELEASE_KIND` は `progress/plan` へ移し、`gate/asking` はそれを読み込む（`gate/asking` は `plan` を読み込むので、逆向きの import は輪になる）
- `_unreceived`
  - 事後条件: 結果は `stopped`（`refused`）で、`metrics.answer` に本文、`next` に `resume_next` を持つ。ステートマシンへ何も書かない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_unreceived` | レーンの記録を読めない | DB の失敗 | `command.run_main` の例外の変換 | 止める（今の停止理由） | `ndf progress next` が `stopped` | 打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_unreceived` | `lane.pending_answer`・`result.stopped` | 本書 | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `plan_request`・`_plan_request` | 回答なしで閉じた後に開き直し、開き直しへの回答を読む。同じ `id` の重複は、(a) 先に開いた依頼だけが回答を持てばその回答を採り、(b) 両方が回答を持てば最後に開いた依頼の回答を採り、(c) どちらも回答が無く開いたものがあれば開き直さない。計画の排他の後にリクエストを読む。古い提示の `q` を持つ呼び出しは、新しい提示の依頼を閉じない | 変更要求で閉じたもの（回答あり）は開き直さない | 古い提示の回答を読まない |
| `record_release` | 重複の 1 件への回答で、残りの開いた依頼が回答なしで閉じ、回答の数は 1 増える | 重複の 2 件を同時に渡すと、最後に開いた 1 件だけが回答を持ち、回答の数は 1 増える。`id` の違う依頼は、それぞれに回答が載る | 同じ `id` の依頼が回答を持てば断り、事象を書かない |
| `_progress`・`_unreceived` | 断り、マーカーの後は進む | `progress wait` は変わらない・レーンの外 | 断るときにステートマシンが変わらない |

## 開発ループ（`domains/loop`）

満たす決定: 決定 8、受け入れ条件 2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `start` | `domains/loop/control_decide.py` | 変更 | `start(state, c, ttl, row=None, takeover: bool = False) -> Decision` | `takeover` は、ループが `row` の作業に結び付いているか、どの作業にも結び付いていないときだけ、別のセッションが持つループのキーを取る |
| `_add_writes` | `domains/loop/cli.py` | 変更 | 同じ | `start --takeover` を足す |
| `_unreceived` | 同 | 新設 | `_unreceived(root: Path, row: str) -> Optional[dict]` | 結び付いた作業が回答の後の続きを待つなら、本文と `next` の結果 |
| `_get` | 同 | 変更 | 同じ | `state.row` があれば `_unreceived` を先に調べる |

- `_unreceived`
  - 事後条件: 結果は `stopped`（`refused`）で、形は `progress next` の断りと同じ
  - 事前条件: `root` は、ループの記録を開くときに求めた保存先の根（`durable.store_root`）を使い回す。`get` 1 回あたりの Git の起動は今と同じである
  - 副作用: 進行の記録を `progress.store.open_readonly`（新設）で読む。`open_existing` は SQLite で `PRAGMA journal_mode=WAL` と `BEGIN IMMEDIATE` を打ち、書き込みのロックを取るので使わない。保存先の作成・旧い形の退避・表の作成をしない。`command.prepare_checkout_store` は使わない

- `open_readonly(url: str, root: Path) -> Store`（`progress/store.py`・新設）
  - 事後条件: `open_existing` と同じ条件（保存先の形・DB の実ファイル・表のバージョン）を確かめ、満たさなければ `StoreNotReady`・`StoreFormatNewer`
  - SQLite: `open_existing` と同じ実ファイルの共有の `db_lock` を、実ファイルへ接続する前に取り、返した `Store` の接続をすべて閉じるまで持つ。このロックは SQLite の書き込みのトランザクションとは別で、DB の復元（`restore`）によるファイルの差し替えと読み取りを調停する
  - SQLite: パスを `Path.resolve().as_uri()` で URI に直し（`?` と `#` を含むパスでも指したファイルを開くため）、`?mode=ro` を付けて接続し、`journal_mode` を設定せず、トランザクションは `BEGIN`（`IMMEDIATE` を付けない）。書き込みのロックを取らないので、ほかの書き込みを待たない
  - PostgreSQL: `open_existing` と同じ

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `start` | 別の作業のループ | `--row` が違う | 判断 | 今と同じに断る | `refused` | 打ち直さない |
| `_unreceived` | 進行の記録を読めない | DB の失敗・保存先が今の形でない（`StoreNotReady`） | `_run` の例外 | 止める（次の 1 手を返さない） | `stopped` | 打ち直せる |

`_run` の捕まえる例外に、`durable.StoreStopped`・`model.Refused`・`sqlalchemy.exc.SQLAlchemyError` を足す。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_unreceived` | `gate.entry._unreceived` | 本書 | `progress.gate` を開発ループから読むと依存が広いので、`lane.pending_answer` と `resume_next` だけを共有する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `start` | 期限内の別のキーを引き継ぐ | 結び付きの無いループ・始まっていないループ | 別の作業・止めたループは断る |
| `_get`・`_unreceived` | 断りと `next` | 結び付きの無いループは今と同じ。Git の起動は増えない | 記録が読めなければ止まる。旧い形の保存先を退避しない。ほかの接続が書き込みのトランザクションを持つ間も読め、`journal_mode` を変えない。復元が排他の `db_lock` を持つ間は開かず、読む間は復元が排他を取れない |

## 判断の型と関数（`progress/plan/run_types`・`recovery_decide`・`run_decide`）

満たす決定: 決定 3・4・6、受け入れ条件 3・6・7・8・9・10・11・12・13

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `settle` | `progress/plan/recovery_decide.py` | 新設 | `settle(state: RunState, snap: Snapshot) -> RunState` | 指示を済ませる・停止で取り消す・前の記録を忘れる・取り消しを忘れる |
| `candidates` | 同 | 新設 | `candidates(state, snap, base: list[Launch]) -> list[Launch]` | 今の候補へ優先順位を当て、起動し直しの候補を足す |
| `after_launch` | 同 | 新設 | `after_launch(state, act, value, policy) -> Optional[RunState]` | `skipped`・`running`・`same_work`・`stopped`・`older_hub` を数える。当たらなければ `None` |
| `old_failures` | 同 | 新設 | `old_failures(snap) -> list[Withdraw]` | 閉じる古い起動の失敗のリクエスト |
| `stale` | 同 | 新設 | `stale(act: Launch, now: Facts) -> Optional[str]` | 起動する直前の確かめ。起動しない理由を返す |
| `woken` | 同 | 新設 | `woken(state, snap) -> bool` | 直前の待ちがメッセージで終わり、読んだ時刻が期限より前か |
| `waits_from` | 同 | 新設 | `waits_from(steps: Sequence[tuple[str, Any]], current: Mapping[str, tuple[int, bool]]) -> dict[str, dict]` | 耐久のステップの並びから、上限で待つ起動し直しを出す |
| `_candidates` | `progress/plan/run_decide.py` | 変更 | 同じ | `candidates` を通す |
| `_after_observe` | 同 | 変更 | 同じ | `old_failures` を、止まりの知らせの取り下げの後に打ち、`Sleep` に期限を持たせる |
| `_after_launch` | 同 | 変更 | 同じ | `after_launch` を先に呼び、`no_seat` を覚え、成功した指示を済みにする |
| `_fail` | 同 | 変更 | 同じ | `snap.read_at` があり、同じキーの開いた起動の失敗（`snap.reported`）があれば知らせを重ねず、キーを `reported` に入れる。`read_at` が無ければ今と同じに知らせる |
| `_cancels_given_up` | 同 | 変更 | 同じ | 利用者が停止したために中止させる起動を出さなかった作業も、中止の起動を諦めた作業に数える |
| `_notice_stalls` | 同 | 変更 | 同じ | 起動し直す予定のレーンと、直前に `recover:` で起動したレーンを知らせない |
| `decide` | 同 | 変更 | 同じ | `Sleep` の結果（メッセージの有無）を覚え、起こされた読み直しは回数を進めず `tried` も消さない |

型の変更は `run_types.py` に置き、`run_decide` は今の名前で公開し直す。どの新しい項目も既定値を持ち、前のバージョンの記録の辞書から作れる。

**前のバージョンの記録の再生**: `RunState` は耐久の記録に保存しないので、復元する処理は要らない。起動し直した `lanes_workflow` は、今と同じに初期の `RunState` から `decide` を進め、各ステップは記録した結果を返す。DBOS が記録と照らすのはステップの順番と関数名で、引数は照らさない（記録のあるステップは中身を実行しない）。したがって守る条件は、前のバージョンのスナップショットから、前と同じ操作の列が出ることである。操作の列に効く新しい分岐は、次の表の条件でだけ切り替わる。

| 新しい分岐 | 前のバージョンの記録で切り替わらない理由 |
| --- | --- |
| 指示の扱い（`settle`・`candidates` の持ち越し・起動し直し・照合）、`old_failures`、起動し直し予定のレーンの止まりを知らせない扱い | `works` が空である |
| 利用者の停止で候補を作らない扱い、`_cancels_given_up` の停止の分 | `stops` が空で、記録した起動の結果に `stopped` が無いので、`halted_by_user` が空のままである |
| `after_launch` の返りごとの扱い | 記録した起動の結果に新しい項目が無い |
| 起こされた読み直し（`woken`）と待ちの秒・回数 | `read_at` が無いので偽である。回数の数え方は今と同じ値になる（下の表で、起動してから 1 回目は 1） |
| `_fail` の知らせを重ねない扱い | `read_at` が無ければ今と同じに知らせる |

`Launch` の `retried`・`since`・`read_at` などの値は、前の記録の再生でも新しい規則で組む。これらは起動のステップの引数で、操作の列を変えない。記録のあるステップでは使われない。結果を記録する前に終わった最後の起動のステップだけは、この値で実際に実行する。そのステップは「起動する直前の確かめ」を通り、`read_at` の無いスナップショットから組んだ操作は、指示の番号が 0 である。

| 型 | 足す項目 |
| --- | --- |
| `Launch` | `reconcile: bool = False`・`recovery: bool = False`・`instruction: int = 0`・`since: Optional[str] = None`・`read_at: Optional[str] = None`・`seatless: bool = False`・`retried: bool = False`・`attempt: Optional[str] = None` |
| `Observe` | `settled: tuple[str, ...] = ()`（済んだか停止で取り消した指示の `<ID>:<番号>`。これらは分類しない） |
| `Snapshot` | `read_at`・`works`・`asked_at`・`cancelled_at`・`stops`・`failure_requests` |
| `RunState` | `handled`・`forgotten`・`halted_by_user`（ID と停止の時刻）・`deadline`・`woke`・`full_wait`・`seatless`・`unsettled`・`first_since` |

足す項目の型と中身は次のとおりである。時刻の文字列は、タイムゾーンを持つ UTC の ISO 8601（マイクロ秒まで）で、比べる前に日時へ変える。タイムゾーンの無い事象の時刻には UTC を付ける。「既定値」は、前のバージョンの記録に項目が無いときの値でもある。

| 項目 | 型（既定値） | 中身 |
| --- | --- | --- |
| `Snapshot.read_at` | `Optional[str]`（`None`） | 読み直した時刻 |
| `Snapshot.works` | `list[dict]`（空） | 指示のある作業。キーは下の段落 |
| `Snapshot.asked_at` | `dict[str, str]`（空） | 実行中の作業のスプリントの ID → 作業を実行中にした事象・最後の回答・最後の指示の時刻の遅い方 |
| `Snapshot.cancelled_at` | `Optional[str]`（`None`） | 計画の中止の時刻 |
| `Snapshot.stops` | `dict[str, str]`（空） | ラッパーの名前 → 最後の停止の時刻 |
| `Snapshot.failure_requests` | `list[list]`（空） | 開いた起動の失敗の `[リクエストのキー, 起動のキー, レーン, 開いた時刻]` |
| `RunState.handled` | `tuple[str, ...]`（空） | 済んだ指示の `<スプリントの ID>:<指示の番号>` |
| `RunState.forgotten` | `tuple[str, ...]`（空） | 前の記録を忘れた指示の `<スプリントの ID>:<指示の番号>` |
| `RunState.halted_by_user` | `tuple[tuple[str, str], ...]`（空） | `(スプリントの ID, 停止の時刻)` |
| `RunState.deadline` | `Optional[float]`（`None`） | 今の待ちの期限（UNIX 時刻の秒）。計画で 1 つ。起動の手では変えない。`woken` は `read_at` を同じ単位に変えて比べる |
| `RunState.full_wait` | `bool`（真） | 直前に返した待ちの秒が間隔の全体か。`woke` が偽でこれが真なら、間隔の全体を時間切れまで待った。前のバージョンが書いた記録には `full_wait` の項目が無い。その記録の待ちは、すべて間隔の全体を待ったものとして扱い、値は真になる |
| `RunState.woke` | `bool`（偽） | 直前の待ちがメッセージで終わったか（`Done(Sleep)` の値が None でない） |
| `RunState.first_since` | `tuple[tuple[str, str], ...]`（空） | 作業を始める起動の `(起動のキー, 照らす時刻)`。`_reopen_closed` が戻すキーは外す |
| `RunState.seatless` | `tuple[str, ...]`（空） | 席が無いと断られた起動のキー |
| `RunState.unsettled` | `tuple[tuple[str, str, Optional[str]], ...]`（空） | 結果が確定していない起動の `(起動のキー, 試行の識別子, 照らす時刻)` |

`Snapshot.works` の 1 件は `{lane, row, sid, seq, at, kind, other, loop, awaiting, wrapper_running, seated}` である。`seated` は、動いているラッパーの登録簿の席が、この作業の席と一致するかである。`Launch.key` は、`recovery` で `goal` がある候補だけ `recover:<ID>:<指示の番号>` にし、ほかは今と同じである。

### 処理の手順

指示のある作業の候補は次のとおりである。指示が済んだ作業は今の候補のままにする。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `candidates` | 作業を始める起動で、同じキーが `attempts` か `history` にある | `retried=True`（置き換える）。無ければ偽（`--keep-seat`） |
| `candidates` | 実行中の作業の起動 | `since` は `asked_at` の値。中止させる起動は `cancelled_at` との遅い方。指示が済んだ作業の打ち直しも同じ |
| `candidates` | 作業を始める起動 | `since` は `first_since` の値、無ければ `read_at`（`_after_launch` が `first_since` に残す） |
| `candidates` | 利用者の停止で取り消した作業（`halted_by_user` にある） | `recover:`・`next:`・`goal:`・`cancel:` を作らない |
| `candidates` | キーが `unsettled` にある起動 | `attempt` と `since` を覚えた値にする。候補に無くなったキーは `settle` が `unsettled` から外す |
| `candidates` | 指示が未処理・分類が `carry` | その作業の `next:`・`goal:`・`cancel:` を作らない |
| `candidates` | 未処理・`lost`・中止した計画 | `Launch(cancel=ID, recovery=True)` |
| `candidates` | 未処理・`lost`・回答の後の続き | `Launch(resume=ID, seq=回答の番号, recovery=True)` |
| `candidates` | 未処理・`lost`・ほか | `Launch(goal=ID, recovery=True)`。認証の入れ直しの回数は見ない |
| `settle` | 次のどちらか。(a) 分類が `ended`。(b) 分類が `done` で、かつ、次のどちらかを満たす。その作業の続きの起動のキー（`recover:`・`next:`・`goal:`・`cancel:`）が `unsettled` に無い。または、そのキーが `failed` にある | 指示を `handled` に足す |
| `candidates` | 未処理・`done`・その作業の続きの起動のキーが `unsettled` にある | そのキーの `Launch(reconcile=True)`。`launch_lane` は `repeat_only` だけを打ち、直前の確かめはしない |
| `after_launch` | `reconcile` の起動の `not_repeated` | `unsettled` から外し、`tried` に足す。`handled`・`attempts`・`history` に足さない |
| `after_launch` | `reconcile` の起動の失敗（`unanswered` を含み、`stopped` は除く） | 失敗に数え、`unsettled` のキー・識別子・照らす時刻を残す。回数が尽きれば `failed` に残り、`settle` が指示を済ませる |
| `settle` | 未処理でラッパーが動かず、停止の時刻が照らす時刻（設計書の「利用者の停止」の表の時刻）と同じか後 | `halted_by_user` に足す |
| `settle` | `asked_at` か `cancelled_at` が停止より後 | `halted_by_user` から外す |
| `settle` | `lost` で、`<ID>:<番号>` が `forgotten` に無い | 下の記録を消し、`<ID>:<番号>` を `forgotten` に足す |
| `after_launch` | `older_hub` | `tried` に足し、`unsettled` に `(キー, 返りの attempt, act.since)` を置く。`attempts`・`history`・`launched` に足さない |
| `_after_launch` | `unanswered` | `unsettled` に同じ形で置き、あとは今の失敗と同じに数える |
| `_after_launch` | 起動できた、`running`、`stopped`、ほかの失敗 | `unsettled` からキーを外す（`reconcile` の失敗は上の行で、外さない）。起動の待ち・`skipped`・`same_work` では変えない |
| `after_launch` | `skipped` か `same_work` | `tried` にだけ足す |
| `after_launch` | `running` | `launched` に足す（`started`・`history` に足さない）。指示による起動し直しは `handled` にも足す。作業を始める起動は、`launched` に残して起動の期限を数える |
| `after_launch` | `stopped`・続きの起動 | `halted_by_user` に足す |
| `after_launch` | `stopped`・作業を始める起動 | 回数を使い切った扱い。そのキーの `attempts` を `Policy.attempts` にし、`failed` に足し、`unreported` に起動の失敗を足す（`final` には足さない） |

忘れる記録は次の 2 つである。

- `launched`・`tried`・`waits`・`failed`・`final`・`attempts`・`unreported`・`reported`・`seatless`・`unsettled` のうち、キーが `cancel:<ID>`・`next:<ID>:`・`goal:<ID>`・`recover:<ID>:` のもの
- `noticed` のうち、そのレーンと行の止まりのキー

`history` は変えない（認証の入れ直しの回数と、知らせに載せる試みの回数の元である）。

`stale` は、設計書の「起動する直前の確かめ」の表の順に当てる。材料の `Facts` は `recovery.facts_for` が読んだ値で、項目は 計画の状態・順番表・`wakeable`・工程の実行の有無・質問の有無 の 5 つである（型の定義は実装で `run_types.py` に置く）。

`woken` が真の読み直しは、メッセージで起こされた読み直しである。待ちの手と回数は次の表のとおりに扱う。

| 項目 | `woken` が真 | `woken` が偽 |
| --- | --- | --- |
| 読み直しの回数（`RunState.waits`） | 進めない | 下の規則で進める |
| `deadline` | 変えない | `read_at` と待つ秒の和 |
| 待ちの手の秒 | `deadline` までの残り（0 以上） | 間隔の全体 |
| `full_wait` | 偽 | 真 |

`woken` が偽の読み直しの回数は、`RunState.waits` に値があるかで分ける。

| `waits` の値 | 置く値 |
| --- | --- |
| 無い（起動してから 1 回目）で、`woke` が偽かつ `full_wait` が真 | 1 |
| 無いで、ほか | 0 |
| ある | 今と同じに 1 進める |

`_fail` が、新しいスナップショット（`snap.read_at` がある）で同じキーの開いた起動の失敗（`snap.reported`）があって知らせを重ねないときは、そのキーを `reported` に足す。`_reopen_closed` が、利用者がリクエストを閉じたことを検出できるようにするためである。

`_cancels_given_up` は、中止した計画の実行中の作業を調べる。どの作業も「中止させる起動が `failed` にある」か「作業が `halted_by_user` にある」なら真を返す。`snap.read_at` が無い（前のバージョンの記録）ときは、`woken` は偽である。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `settle` | 済み・取り消し・忘却 | 同じ指示で 2 回目の読み直しは忘れない。停止と指示が同じ時刻 | 前のバージョンのスナップショット（`works` が空）は状態を変えない |
| `candidates` | 3 種類の起動し直し | 持ち越しの間は候補を作らない。1 作業の候補は 1 つまで | 指示の無い消えたレーンは起動しない |
| `after_launch`・`_after_launch` | 5 種類の返り。`older_hub` は失敗にも起動にも数えず、`unanswered` は失敗に数え、どちらも識別子と照らす時刻を次の操作へ渡す | 作業を始める起動の `stopped`。確かな返りで `unsettled` が消える。`reconcile` の失敗は回数が尽きるまで同じ識別子で打ち直し、`not_repeated` は指示を残して次の読み直しが分類する | ほかの返りは `None` |
| `old_failures` | 指示より前の `launch_failed` を、席の一致するラッパーが動くか終わった作業で閉じる | 指示より後のもの・中止した計画 | 別の作業の席のラッパーが動くだけで作業が実行中なら閉じない |
| `stale` | 表の 7 行 | 2 度目の回答は 1 度目のマーカーがあっても起動する。指示の番号が 0 の、前のバージョンが記録した操作 | 中止の後の続きの操作 |
| `woken` | 期限前は回数を進めない | 期限ちょうど。起動の手は期限を変えない。期限までの残りの秒だけ待った後の読み直しでは、`waits` に値があるキーは 1 進み、起動してから 1 回目のキーは 0 になる | `read_at` なし |
| `waits_from` | 待ちを出す | 後の起動の成功・`running`・失敗で消える | 項目の無い古いステップ |
| `decide` | 前のバージョンのスナップショット列から同じ操作の列 | `final` の作業は次の指示で 1 回打つ。直前に失敗したキーは、起こされた読み直しの新しい指示で打ち、`waits` は引き継がない。中止がすべて停止で抑えられたら `cancel_failed`。`older_hub` のキーは次の通常の読み直しで打ち、起こされた読み直しでは打たない | 同じキーの開いた失敗を重ねず、閉じれば打ち直す。`read_at` の無いスナップショットでは、開いた失敗があっても今と同じに知らせの操作を出す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `settle` | `_reopen_closed`・`_expire_launched` | `run_decide.py` を読んだ | 消す条件が違うので別にする |
| `candidates` | `_launches`・`_candidates` | 同 | `_launches` の結果を受けて絞る |
| `after_launch` | `_after_launch`・`_fail` | 同 | 失敗の数え方は `_fail` のまま |
| `old_failures` | `_withdrawable`・`Withdraw` | 同 | 操作の型と閉じる耐久ステップを使う |
| `stale` | `lane.wakeable_lanes` | `lane/rules.py` を読んだ | 結果を材料として受け取る |
| `woken`・`waits_from` | `_tick_waits` | `run_decide.py` を読んだ | 期限の判定と待ちの抽出は無いので書く |

## 耐久ワークフローと読み取り（`progress/plan/run`・`recovery`）

以降の表には、`recovery.py` の関数のほかに、`handoff.py` の関数（`handover_state`・`notify_organizer`・`clear_handover`）も載せる。置き場は表の「ファイル」の列のとおりで、地図の `handoff.py` の行と同じである。

満たす決定: 決定 1・3・4・6、受け入れ条件 1・3・5・11・13、非機能の運用・保守性

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `targets` | `progress/plan/recovery.py` | 新設 | `targets(spec, view, rows, probes, settled: Sequence[str]) -> list[dict]` | 指示のある作業の材料を読み、`classify` の結果を `works` にする |
| `facts_for` | 同 | 新設 | `facts_for(spec, act: Launch) -> Facts` | 起動の直前の確かめの材料 |
| `log_recovery` | 同 | 新設 | `log_recovery(spec, lane, name, work: str, reason: str, attempt: str) -> None` | 同じ `attempt` の行が無ければ、`run.log` に 1 行足す |
| `waits` | 同 | 新設 | `waits(where: Where, view, rows, listed) -> Waits` | `status` に載せる起動し直しの待ちと、確かめられなかった理由 |
| `handover_state` | `progress/plan/handoff.py` | 新設 | `handover_state(where, plan) -> Optional[dict]` | `<記録の名前>.takeover-wait` と対応版のロックから、引き継ぎの `waiting`・`stopped` を返す。開始の排他は待たずに試し、取れた中で対応版のロックを試す。取れなければロックを試さず、ファイルがあれば `waiting` を返す |
| `notify_organizer` | 同 | 新設 | `notify_organizer(where, plan, state: str, body: dict) -> None` | `kind` が `handover` の計画のリクエストを開く（同じ `state` が開いていれば何もしない）。書けない状態の計画では何もしない |
| `clear_handover` | 同 | 新設 | `clear_handover(where, plan) -> None` | `<記録の名前>.takeover-wait` を消し、開いている `handover` のリクエストを閉じる |
| `probes` | `progress/plan/run.py` | 変更 | 同じ | `sprint` を 1 回の読み直しの中で作業ごとに 1 回にする |
| `last_moved` | 同 | 変更 | 同じ | 指示の事象を数えない |
| `snapshot_of` | 同 | 変更 | 引数に `extra: Mapping = {}` を足す | `works`・`read_at`・`stops`・`failure_requests` を載せる |
| `observe` | 同 | 変更 | `observe(spec, spent=(), settled=())` | `targets` を打ち、結果をスナップショットに載せる |
| `first_input` | 同 | 変更 | 同じ | `recovery` の候補と、指示を受けた作業（`recovery_seq` が 0 より大きい）の回答の後の候補に開発ループの引き継ぎを足し、回答の本文を足す |
| `launch_lane` | 同 | 変更 | 同じ | 直前の確かめ → 起動 → 席が無いと断られたら、起動の許可を通して起動し直す → 別のラッパーのバージョンが未記録なら、許可の排他を放して待ち、直前の確かめからやり直す → 起動し直しの記録を残す |
| `_perform` | 同 | 変更 | 同じ | `Sleep` の `recv` の結果を `Done` の値にする（耐久のステップは足さない） |
| `target_id` | 同 | 新設 | `target_id(plan: str) -> tuple[str, bool]` | 流す耐久ワークフローの ID と、新しく流すか |
| `advance` | 同 | 変更 | `advance(where, plan, pol, ready: Callable[[], None] = lambda: None, session: Optional[Callable] = None) -> dict` | 流すか回復し、索引に載せ、`ready` を呼んでから結果を待つ。`ready` より前の失敗では呼ばない |
| `detach` | 同 | 変更 | `detach(plan, cwd, extra: Sequence[str] = ()) -> subprocess.Popen` | 引数を足して切り離し、プロセスを返す |

- `Waits(lanes: dict[str, dict], warnings: list[str])` は `NamedTuple` である。`lanes` はレーン名から `machine_wait` の中身を引く辞書で、`warnings` は結果の `warnings` に載せる文である
- `targets`
  - 事後条件:
    - 指示の無い作業と `settled` の作業は調べない。
    - ただし `settled` の作業で、指示より前に開いた起動の失敗が開いているものは、分類せずに `wrapper_running`・`seated` と作業の状態だけを `works` に載せる（`kind` は空）。
    - 指示を持つ完了・中止の作業は `classify` に渡さず `ended` で載せる。
    - `progress wait` が記録を読めない停止理由を返した作業は `sprint` を `unknown` にする。
    - 回答の後の作業と中止した計画の作業は `progress/run.read` と `is_live` を、ほかは `probes.sprint` の結果を使う。
    - `ndf progress wait` を追加で打たない。
    - `lane-release` の照合は、`progress wait` を読んだ後に計画のリクエストを読み直す。
  - 副作用: `ndf relay ls`・`ndf progress wait` の起動、進行の記録の読み取り
- `launch_lane`
  - 事後条件: 返りは `ok`・`detail`・`attempt` と、当たる項目（`skipped`・`waiting`・`no_seat`・`running`・`same_work`・`stopped`・`older_hub`・`unanswered`・`final`）。指示による起動し直しは `recovery: {lane, row, seq, at}` を持つ。`halt` は今と同じ
  - 副作用: `ndf relay spawn` の起動、`run.log` への追記、起動の許可の排他
- `log_recovery`
  - 副作用: `record_dir(cwd, plan) / RUN_LOG` へ、設計書の「起動し直しの待ちの表示」の下の形の 1 行を足す。`試行 <attempt>` を持つ行が既にあれば足さない。起動し直しの行は標準エラーへ重ねて書かない
- `waits`
  - 事後条件: 開始の排他を待たずに試す。取れなければ実行のキーのロックを試さず、`lanes` が空で、`warnings` に「`start` が処理中で、起動し直しの待ちは確かめていない」を持つ値を返す。取れれば、その中で実行のキーのロックを試し、そのロックが取れれば（`run` が動いていない）`lanes` も `warnings` も空で返す。指示があってラッパーの動いていない実行中の作業が無ければ、耐久の記録を読まない
  - 副作用: 耐久の記録の読み取り（DBOS を起動しない）

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `launch_lane` | `stale` が理由を返し、指示による起動し直し | `repeat_only` の起動を 1 回打つ。成功（`repeated`）なら起動の成功（`ok`）にして `log_recovery` を打つ。ほかは `skipped` |
| `launch_lane` | `act.reconcile` が真 | `stale` を呼ばず `repeat_only` の起動を 1 回打つ。成功（`repeated`）なら起動の成功にして `log_recovery` を打つ。ほかは返りの項目のまま返す |
| `launch_lane` | `stale` がほかの理由を返す | `skipped` |
| `launch_lane` | `halt` でない起動 | 識別子は `act.attempt`、無ければ `durable.attempt_id()` を 1 回求め、このステップのすべての試行に `--attempt` で渡し、返りの `attempt` に載せる |
| `launch_lane` | 続きの起動で `seatless` が偽 | 席を指定して打つ（`--seated`） |
| `launch_lane` | 上の返りが `no_seat`、または `seatless` | `machine.admitted` で上限を確かめ、引数 `--seat <席>` は付けたまま、`--seated`（登録簿の席が一致すれば上限の判定を省く引数）だけを外して打つ（`--replace` は `--seat` を要する）。返りに `no_seat` を残す |
| `launch_lane` | 作業を始める起動 | 今と同じに `machine.admitted` を通す。`retried` が偽（前のバージョンが記録した操作を含む）なら `--keep-seat` を付ける |
| `launch_lane` | 返りが `pending`（別のラッパーのバージョンが未記録） | 許可の排他を出てから眠り、`stale` と起動をやり直す。眠る秒は 1 回目が `interval`、以後は毎回 2 倍で、期限までの残りを超えない |
| `launch_lane` | 返りが `older_hub` | 眠らずに `older_hub: True` を返して終わる |
| `target_id` | 耐久ワークフロー ID の連番を小さい順に調べ、記録が無い ID | その ID を新しく流す |
| `target_id` | `PENDING`・`ENQUEUED` | その ID（DBOS の起動が回復する） |
| `target_id` | その ID が区切り停止か、中止の起動の断念で終わっている | 次の連番の ID へ |
| `target_id` | ほかの終わり方・`ERROR` | 例外（通知せずに 0 でない終了） |

- 繰り返しの終わる条件（`launch_lane` の未記録）: 最初の `pending` から `relay.version-wait` の秒。過ぎたら混在の失敗にする。打ち直しは、上限 5 秒・初めの間隔 0.1 秒で最大 6 回である。`submit` と `settled` の中の読み直しはプロセスを起動しないので、`interval` の一定の間隔のままにする。すべての試行は `act.since` を渡す
- `advance` の順は次のとおりである。ロックの取得（`session`）→ DBOS の起動 → `target_id` → 新しければ `durable.spawn` → `machine.index_plan` → `ready()` → `durable.result`。区切りと中止の断念の後に次の番号へ進む今の繰り返しは `target_id` が持つ

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `targets` | 記録・一覧を読めない | コマンドと DB の失敗 | 各読み | 分類は `carry`（`listed` 偽か `sprint` が `unknown`） | なし | 次の読み直し |
| `launch_lane` | 起動する入力を組めない | 別のリポジトリ・対象外の作業 | `launch.Unsupported` | `final`（今と同じ） | `launch_failed` | 次の指示 |
| `launch_lane` | 直前の確かめの材料を読めない | DB の失敗 | `facts_for` | `ok: False` の失敗に数える | 回数が尽きれば `launch_failed` | 打ち直せる |
| `log_recovery` | 追記できない | 容量不足 | `OSError` | `run` のプロセスのログ（標準エラー）に警告を出して続ける（起動は済んでいる） | 直接打った `run` では端末に警告が出る。切り離した `run` では標準エラーも `run.log` への出力なので、残らないことがある | 打ち直さない |
| `waits` | 耐久の記録を読めない | ファイルの退避・バージョンの違い | 例外 | `waits` が例外を捕まえ、`lanes` を空にして `warnings` に理由を持たせて返す | `status` は成功 | 打ち直せる |
| `advance` | 流すものが無い | `ERROR` で終わった | `target_id` | 例外を呼び出し元へ | `run` が `stopped` | 次の `start` |
| `observe` | 読めない | 今と同じ | 今と同じ | 今と同じ | 今と同じ | 今と同じ |
| `detach` | 起動できない | `bin/ndf` が無い | `OSError` | 呼び出し元へ返す | `start` が `stopped` | 打ち直せる |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `log_recovery` | レーン・ラッパー名・作業のキー・続ける作業・理由 | `run.log` | 回答の本文・起動の入力 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `targets` | `read_snapshot`・`liveness.judge_lanes`・`progress.run.is_live` | `run.py`・`liveness.py`・`progress/run.py` を読んだ | `probes` と `is_live` を使う |
| `facts_for` | `first_input` の読み | `run.py` を読んだ | 同じ接続の開き方（`_conn`）を使う |
| `log_recovery` | `detach` の `RUN_LOG`・`record_dir` | 同 | 使う |
| `waits` | `durable.workflows`・`machine_waits` | `core/durable.py`・`plan/__init__.py` を読んだ | 状態の読みは `workflows` を使い、ステップの読みだけ足す |
| `target_id` | `advance` の番号の繰り返し・`durable.status` | `run.py` を読んだ | 繰り返しを移す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `targets`・`probes` | 3 レーンの分類 | `progress wait` は作業ごとに 1 回まで。指示なしは調べない | 一覧が読めない |
| `launch_lane`・`facts_for` | 起動し直しと `run.log` の 1 行。行の追記の前後で中断して打ち直しても 1 行。旧版のハブの断りは眠らずに返る。`act.attempt` があればその識別子で打つ。直前の確かめが断る指示の起動し直しは、`repeated` なら成功 | 席が無い → 上限で `waiting`、先のレーンが待っても後のレーンは判定する。未記録の待ちは排他の外で、差し替えた時計で上限の 5 秒の打ち直しは 6 回以下 | `skipped`・`running` は `run.log` に書かない |
| `observe`・`snapshot_of`・`last_moved` | スナップショットの新しい項目 | 指示の時刻を最後に動いた時刻にしない | — |
| `first_input` | 引き継ぎ・回答の本文 | 中止の並びは引き継ぎなし。指示が済んだ後の回答の後の打ち直し（`recovery` が偽で `recovery_seq` が 0 より大きい）は引き継ぎを持つ | `Unsupported` |
| `advance`・`target_id` | `ready` が結果の待ちより前 | 区切り停止の後は次の番号 | `ERROR` は通知なし（耐久の層は差し替える） |
| `waits` | 待ちを載せる | `run` が終わった後・指示の番号が進んだ後は出ない。開始の排他が使用中なら `lanes` が空で `warnings` がある | 記録なし |
| `_perform` | `recv` の結果が `Done` の値になる | 時間切れは None | 耐久のステップの数が今と同じ |

## 耐久の層（`core/durable`・`durable_sweep`）

満たす決定: 決定 1・2、受け入れ条件 5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `session` | `core/durable.py` | 変更 | `session(root, run_key, database_url=None, *, acquire: Optional[Callable[[], ContextManager]] = None, before: Optional[Callable[[], None]] = None)` | ロックの取り方を差し替えられ、片付けと起動の前に `before` を呼ぶ。ロックを取れなければ `None` を渡し、起動しない |
| `resume` | 同 | 新設 | `resume(database_url: str, workflow_id: str) -> None` | DBOS を起動せずに取り消した記録を再開する |
| `send_to` | 同 | 新設 | `send_to(database_url: str, workflow_id: str, message: Any, topic: str) -> None` | DBOS を起動せずにメッセージを送る |
| `steps` | 同 | 新設 | `steps(database_url: str, workflow_id: str) -> list[tuple[str, Any]]` | ステップの名前と結果の並び |
| `handover_path` | 同 | 新設 | `handover_path(root: Path, run_key: str) -> Path` | 引き継ぎ中の印のパス（`<記録の名前>.handover`） |
| `retire_name` | `core/durable_sweep.py` | 変更 | 同じ | 保存の期限より新しい印があれば退避しない |
| `_drop_orphans` | 同 | 変更 | 同じ | `dbos/*.sqlite.restoring*` のうち、実行のキーのロックを待たずに取れたものを消す |
| `attempt_id` | `core/durable.py` | 新設 | `attempt_id() -> Optional[str]` | 流れているステップの `<耐久ワークフローの ID>/<作成の時刻>/<ステップの番号>`（`DBOS.workflow_id`・`DBOS.step_id`）。作成の時刻は覚えず、呼ばれるたびに `DBOS.list_workflows(workflow_ids=[ID], load_input=False, load_output=False)` で読む。ステップの外では `None` |
| `run_lock_blocking` | 同 | 新設 | `run_lock_blocking(root: Path, run_key: str, timeout: float) -> ContextManager[Path]` | 実行のキーのロックを、`LOCK_NB` を付けない flock で取る（止まる flock の部品は `core/durable_locks.py` に足し、それを呼ぶこの関数は `core/durable.py` に置く）。取った後にロックのファイルが作り直されていれば開き直す。`timeout` は `signal.setitimer` の `SIGALRM` で掛け、超えれば持ち主を添えた `StoreInUse`。主スレッドで DBOS の起動の前に呼ぶ。引き継ぎだけが使う |
| `restore_retired` | `core/durable.py` | 新設 | `restore_retired(root: Path, run_key: str, runs: Sequence[RunIdent]) -> bool` | 今の記録に実行が 1 つも無ければ（ファイルや表が無い場合を含む）、設計書の「退避された記録を戻す」の順で、`runs` を持つ記録を `retired/` から戻す。今の記録に実行が 1 つでもあれば、状態に依らず何も移さず真。写し先は `os.open`（`O_CREAT \| O_EXCL`、`0o600`）で先に作ってから `Connection.backup` で写す（`_backup_before_migration` のように `sqlite3.connect` に作らせない）。今の記録も候補も `check_file` を通してから照合する。今の記録で続けるか、戻せたら真。`runs` が空なら `ValueError`。呼び手は実行のキーのロックを持つ |
| `holds_runs` | 同 | 新設 | `holds_runs(path: Path, runs: Sequence[RunIdent]) -> bool` | SQLite を読み取り専用で開き（URI は `Path.resolve().as_uri()` に `?mode=ro` を付けて作る）、`runs` の ID と作成の時刻がすべてあるかを返す。ファイルか表が無ければ偽。`runs` が空なら `ValueError`。壊れ・権限は例外 |
| `RunRecord` | 同 | 変更 | `created_at: Optional[int] = None` | DBOS の作成の時刻（ミリ秒）を持つ |

`RunIdent(workflow_id: str, created_at: int)` は `NamedTuple` で、耐久ワークフローの 1 つの実行を指す。引き継ぎ中の印は、この並びを JSON で持つ。

状態を読む関数は今の `workflows`、取り消しは今の `cancel_before_launch` を使う。開始の排他と対応版のロックは今の `run_lock(root, key, wait=False)` を別のキーで使う。並列の計画の耐久の記録はチェックアウトの保存先の SQLite（`run_url`）だけである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `session` | `before` が失敗 | 指示を書けない | 例外 | DBOS を起動せず、ロックを放して呼び出し元へ | `run` が `stopped` | 打ち直せる |
| `resume`・`send_to`・`steps` | 記録を開けない | ファイルが無い・壊れた | 例外 | 呼び出し元へ返す（クライアントは再試行しない） | 呼び手の扱い | 打ち直せる |
| `restore_retired` | 今の記録が壊れている・読めない | 破損・権限 | `check_file` が偽、`holds_runs` の `sqlite3.DatabaseError`・`OSError` | 何も移さず呼び出し元へ `StoreBroken` | `run` が `stopped`（パスと理由） | 印は残る。原因を直して打ち直す |
| `restore_retired` | 退避先の候補が壊れている・読めない | 同上 | 同上 | その候補を飛ばして警告し、次を調べる | ログの警告 | 不要 |
| `restore_retired` | 写し・改名が失敗する | 容量不足・権限 | `OSError`・`sqlite3.Error` | 一時ファイルを消して呼び出し元へ | `run` が `stopped` | 印は残る。打ち直せる |
| `restore_retired` | 戻す途中で終わる | コンテナの再起動 | — | 今の記録は `runs` を持たないか、置き換え済みの完全なファイル | なし | 打ち直すと同じ記録になる |
| `restore_retired` | 戻す記録が無い | 保存の期限切れ・手で消した | 偽を返す | `resume_cancelled` が止まる（印を残し、新しい ID で始めない） | `run` が `stopped`（印のパスと理由） | 印を消して打ち直すと新しい ID で始まる |
| `retire_name` | 印の時刻を読めない | 印が消えた | `FileNotFoundError` | 印なしと扱う | なし | 不要 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `resume`・`send_to`・`steps` | `_client`・`cancel_before_launch`・`send` | `core/durable.py` と `dbos/_client.py`（`resume_workflow`・`send`・`list_workflow_steps`）を読んだ | `_client` を使う。今の `send` は DBOS の起動が要るので使えない |
| `handover_path` | `_dbos_dir`・`run_name` | `core/durable.py` を読んだ | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `session` | `before` はロックの後、起動の前 | ロックを取れなければ起動しない | `before` の例外で起動しない |
| `resume`・`send_to`・`steps` | SQLite で取り消し → 送る → 再開し、済んだステップを打ち直さない | 当たる記録なし | 壊れたファイル |
| `restore_retired`・`holds_runs` | 印を見ない退避（今の `retire_name` の条件）の後に戻し、同じ ID を再開して済んだステップを打ち直さない | 今の場所に空の SQLite・付随ファイルだけがある。同じ ID の別の実行があれば、実行中でも `SUCCESS`・`ERROR` でも移さない。時刻と連番の付いた退避名。各操作の直後の中断からの打ち直し。umask が 0 でも、移した記録と戻した記録の権限が `0600` | 戻す記録が無ければ偽。今の記録の破損は何も移さず例外。実行の行は読めてステップの結果の表が壊れた記録（今の記録は例外、候補は飛ばす）。移した今の記録は各中断の後も開ける。空の `runs` |
| `_drop_orphans`・`attempt_id` | ロックの空いた一時ファイルを消す。打ち直しは同じ値 | ロックが持たれていれば消さない。照会は入出力を読まない | ステップの外は `None` |
| `retire_name`・`handover_path` | 印があれば退避しない | 期限より古い印は無視 | 印なしは今と同じ |

## サブコマンドと引き継ぎ（`progress/plan/__init__`・`cli`・`handoff`）

満たす決定: 決定 1・2、受け入れ条件 1・4・5・12、非機能の移行性

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `start_plan` | `progress/plan/__init__.py` | 変更 | `start_plan(conn, pid) -> str` | 実行中は断らず、未着手と区切り停止は `plan_started` を書き、前の状態を返す |
| `status_of` | 同 | 変更 | 引数に `recovering: Mapping[str, dict] = {}` を足す | 起動し直しの待ちも `machine_wait` に載せる |
| `_cmd_create` | `progress/plan/cli.py` | 変更 | 同じ | `start` は前の状態が実行中か区切り停止なら指示を書く |
| `_detach_run` | 同 | 変更 | `_detach_run(out, where, prior: str)` | `handoff.start_run` を呼び `run_pid` を載せる |
| `_cmd_run` | 同 | 変更 | 同じ | `--instructed`・`--handoff`・`--takeover` で `Mode` を決める。`advance` へ渡す `ready` は、`clear_handover` を打ち、`--handoff` があれば `notify_ready` を打つ。完了した計画も `clear_handover` を打つ |
| `_row_resumed` | 同 | 変更 | 同じ | `--answer` を渡し、`AnswerMismatch` を本文と `next` の断りにする |
| `_cmd_status` | 同 | 変更 | 同じ | `recovery.waits` の `lanes` を `status_of` の `recovering` に渡し、`warnings` を結果の `warnings` に足す。`handoff.handover_state` を `metrics.handover` に載せる |
| `parser` | 同 | 変更 | 同じ | `row resumed --answer`（省ける）と `run` の 3 つの引数 |
| `start_run` | `progress/plan/handoff.py` | 新設 | `start_run(where, plan, prior: str) -> Started` | 設計書の「`start` と実行中の `run`」の表のとおりに起動か合図をする |
| `acquire` | 同 | 新設 | `acquire(root, plan, mode: Mode) -> ContextManager[Optional[Any]]` | 実行のキーのロックを、開始の排他を持つ間にだけ試す |
| `capable` | 同 | 新設 | `capable(root, plan) -> ContextManager[bool]` | 対応版のロック（指示を読めるバージョンの `run` が持つ。実行のキーのロックを次に取る権利の予約を兼ねる）を待たずに取る |
| `take_over` | 同 | 新設 | `take_over(where, plan) -> bool` | 終わっていない実行を調べて取り消す。手順と返り値は、表の下の「`take_over` の中身」 |
| `resume_cancelled` | 同 | 新設 | `resume_cancelled(where, plan) -> None` | 残った一時ファイルを消す。期限内の印があれば `restore_retired` で確かめ（今の記録に実行が無ければ戻し）、今の記録にある印の実行のうち `CANCELLED` のものを再開し、状態にかかわらず印を消す。印が無ければ何も再開しない。`<記録の名前>.takeover-wait` はここでは消さない |
| `notify_ready` | 同 | 新設 | `notify_ready(root, plan, ident: str) -> None` | 準備完了のファイルを書く |
| `wait_ready` | 同 | 新設 | `wait_ready(root, plan, ident, proc, clock, sleep) -> str` | `ready`・`exited`・`timeout` を返し、読んだファイルを消す |
| `wake` | 同 | 新設 | `wake(where, plan) -> Optional[str]` | 実行中の ID へ起こすメッセージを送る。失敗は警告の文を返す |

**`take_over` の中身**

1. この計画の終わっていない実行を調べる。取り消す実行が無ければ（記録のファイルや表が無い場合を含む）、印を変えず、ファイルを作らずに偽を返す
2. 取り消す実行を、下の表のとおりに引き継ぎ中の印へ載せる
3. その実行を取り消し、起こすメッセージを送って、真を返す

| 引き継ぎ中の印 | 書く内容 |
| --- | --- |
| 保存の期限内の印が無い | 新しく書く |
| 期限内の印があり、今の記録が印の実行を持つ（`holds_runs`） | 載っていない実行を足す |
| 期限内の印があり、今の記録が印の実行を持たない | 今の実行へ書き直す |

内部の型は次の 2 つである。

- `Mode(instructed: bool, handoff: Optional[str], takeover: bool)`。`instructed` は、`start` が指示を書いた後に起動した `run` であること。`handoff` は、準備完了の通知を親（`start`）へ返すための識別子。`takeover` は、前のバージョンの `run` から記録を引き継ぐ `run` であること
- `Started(pid: Optional[int], note: str)`

排他のキーは `lanes-<計画名>`（実行）・`lanestart-<計画名>`（開始）・`lanescapable-<計画名>`（対応版）で、このモジュールに置く。準備完了のファイルは `<記録の名前>.ready.<識別子>` で、`handover_path` と同じディレクトリに置く。

- `start_run`
  - 事前条件: 指示は書いてコミットしてある
  - 事後条件: 起動した子が通知する前に開始の排他を放さない
  - 事後条件: `start` は開始の排他の中で先に対応版のロックを試し、持たれていれば実行のキーのロックを試さない
  - 副作用: 子プロセスの起動と終了、排他、耐久の記録へのメッセージ
- `acquire`
  - 事後条件: 下の表のとおりに、`mode.takeover` を先に見る。引き継ぎの子は `handoff` と `takeover` の両方を持つためである

| `mode` | 開始の排他 | 対応版のロック | 実行のキーのロック |
| --- | --- | --- | --- |
| `takeover`（`handoff` の有無を問わない） | 準備完了の通知の後、対象を調べ直す間だけ、試すたびに取って放す。取り消した後は取らない | 通知の前に取り、持ち続ける | 通知の後、`take_over` の結果で待ち方を分ける（手順は表の下の「`takeover` の手順」） |
| `handoff` だけ | 取らない（親が持つ） | 1 回だけ取る | 1 回だけ試す。どちらかが取れなければ `None` |
| ほか | 試すたびに取って放す | 取れたときだけ先へ進み、実行のキーのロックが取れなければ放す | `interval` の間隔で繰り返し、`durable.lock-wait` で `StoreInUse` |

**`takeover` の手順**

1. 通知の前に、`<記録の名前>.takeover-wait` と `handover` の知らせを書く
2. `take_over` が偽の間は、実行のキーのロックを取れないたびに `take_over` を打ち直す。間隔は `interval` から 2 倍にして `max_interval` で止める。期限内の印があるだけでは次の手順へ移らない
3. この `run` の `take_over` が真を返した後だけ、`durable.run_lock_blocking` の止まる flock で `wait_max` まで待つ。確認は繰り返さない
4. `durable.lock-wait`（手順 2 の調べ直し）か `wait_max`（手順 3 の flock）を超えれば `StoreInUse`

引き継ぎは、名前の似た次の 3 つを使う。

| もの | 役割 | 書く時点 | 消す（閉じる）時点 |
| --- | --- | --- | --- |
| 引き継ぎ中の印（`<記録の名前>.handover`） | 取り消す実行を控え、片付けに記録を退避させない | 実行を取り消す前 | 印の実行を確かめ、必要な再開を終えた後 |
| `<記録の名前>.takeover-wait` | 引き継ぎの開始の時刻を持ち、`status` の表示に使う | 準備完了の通知の前 | どの `run` でも、対象の耐久ワークフローを流し始めた後 |
| 計画のリクエスト（`kind` が `handover`） | オーガナイザーに知らせる | 待ちに入る前。上限を超えたら `stopped` のものに開き直す | 対象の耐久ワークフローを流し始めた後 |

`handover_state` は、`.takeover-wait` が無ければ何も返さない。ファイルがあって対応版のロックが持たれていれば `waiting` を、空いていれば `stopped` を返す

- `take_over`
  - 副作用: 印の書き込み、`cancel_before_launch`、`send_to`
- `resume_cancelled`
  - 事前条件: 実行のキーのロックを持つ。`session` の `before` の中で、指示を書く前に呼ぶ

`run` が `before` に渡す処理は、`resume_cancelled` の後、`--instructed` でなければ `request_recovery`（書き手は `durable`）である。

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `start_run` | 前の状態が新しく作った計画か未着手（区切り停止は下の 2 行） | `--instructed` で起動して pid を返す（今と同じに待たない） |
| `start_run` | 区切り停止で、実行のロックが空くか、持ち手が対応版 | 同上（子がロックを待つ） |
| `start_run` | 区切り停止で、持ち手が前のバージョン | `--instructed --handoff <識別子> --takeover` で起動して通知を待つ |
| `start_run` | 実行中の計画で、対応版のロックも実行のキーのロックも空いている | `--instructed --handoff` で起動して通知を待つ |
| `start_run` | 実行中・持ち手が対応版（対応版のロックが持たれている。実行のロックの空きは問わない） | `wake`。`pid` は `None` |
| `start_run` | 実行中・持ち手が前のバージョン | `--takeover` を足して起動し、通知を待つ |
| `start_run` | 子が通知せず終わり、持ち手が対応版 | `wake`。`pid` は `None` |
| `start_run` | 子が通知せず終わり、持ち手が前のバージョン | `--takeover` を 1 回だけ起動する |
| `start_run` | 子が通知せず終わり、ロックの持ち手も無い | 失敗 |
| `start_run` | 期限を過ぎても子が通知せず、終わってもいない | 子を終了させ、終了を確かめて失敗 |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `start_run` | 子が動けない | 記録を開けない・バージョンの違い | `wait_ready` | 止める | `stopped`（`run.log` のパスを添える）。終了コード 0 でない | 指示は残る。打ち直せる |
| `acquire` | 上限まで取れない | 持ち手が終わらない | `StoreInUse` | 止める | `run.log` に停止理由 | 打ち直せる |
| `take_over` | 取り消せない | 記録を開けない | 例外 | 通知せずに終わる | `start` が失敗 | 印は残り、次の `run` が扱う |
| `resume_cancelled` | 再開できない | 同上 | 例外 | 止める（印を残す） | `run` が `stopped` | 打ち直せる |
| `wake` | 送れない | 記録が無い・開けない | 例外 | 警告にして成功 | `warnings` | 次の読み直しが指示を読む |
| `notify_ready` | 書けない | 容量不足 | `OSError` | 子を止める | `start` が失敗 | 打ち直せる |
| `capable` | 取れない | ほかの `run` が持つか予約している | 戻り値 | 偽を渡す。呼び手は実行のキーのロックを試さない（待つ `run` は繰り返し、子は通知せずに終わる） | なし | 不要 |
| `wait_ready` | 期限切れ | 起動が遅い | `clock` | `timeout` を返す | `start_run` の扱い | 打ち直せる |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `start` と `start`・直接の `run` | 実行のキーのロック | 開始の排他の中でだけ試す | 2 回目の `start` は対応版のロックを見て子を起動しない |
| `status` と `start` | 実行のキーのロック | `status` も開始の排他の中で試す。`status` は排他を待たず、使用中ならロックを試さずに返る | — |
| 引き継ぎの `run` と片付け | 耐久の記録のファイル | 引き継ぎ中の印 | 途中で終わっても次の `run` が再開する |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `start_run` | 起動した pid（無ければ `null`）・引き継ぎの案内・`run.log` のパス | 結果 JSON | 計画のファイルの中身 |
| `take_over` | 取り消した ID | `run.log` | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `start_run` | `run.detach` | `plan/run.py` を読んだ | 使う（引数と返りを変える） |
| `acquire`・`capable` | `durable.run_lock`・`locks.wait_lock` | `core/durable.py`・`durable_locks.py` を読んだ | `run_lock(wait=False)` を使う。`wait_lock` は開始の排他を挟めないので繰り返しは書く。取り消した後の止まる flock は今の部品に無い（`file_run_lock` の待ちも間隔を空けた繰り返し）ので、`core/durable_locks` に足す |
| `take_over`・`resume_cancelled`・`wake` | `cancel_before_launch`・`workflows` | 同 | 使う。ID の順は `run.workflow_id` を使う |
| `notify_ready`・`wait_ready` | `progress/run.py` の起動のマーカー | `progress/run.py` を読んだ | プロセス群の生死を見る形で、子の準備は分からないので書く |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `start_plan`・`_cmd_create` | 実行中で成功し記録を作り直さない | 区切り停止は再開と指示。ファイル名と `name` が違う | 完了・中止は断る |
| `start_run`・`wait_ready`・`notify_ready` | 表の 9 行（起動・排他・時計を差し替える）。区切り停止で前のバージョンがロックを持つ場合は、単独のテストで引き継ぎと通知の待ちを確かめる（起動・排他・時計はこのテストでも差し替え、子プロセスと本物の時間の待ちを使わない） | 通知の前の 2 回目の `start` は子を起動しない | 期限切れの子を終了させる |
| `acquire`・`capable` | 開始の排他の中で試す | `handoff` だけなら 1 回。`handoff` と `takeover` の両方で取り消した後は、試行も照会も増えず、上限で `StoreInUse`（差し替えたロックで確かめる）。期限内の印があるだけでは止まる flock に入らない。対象が見つからない間は間隔が倍々で `max_interval` まで延び、`durable.lock-wait` で `StoreInUse`。実行のロックが空いても、対応版のロックをほかが持てば取らない | 上限で `StoreInUse` |
| `take_over`・`resume_cancelled`・`wake` | 印（ID と作成の時刻を持つ） → 取り消し → 退避されていれば戻す → 再開 → 印を消す。期限内の印がある場合も対象を印に載せて取り消し、合図を送り、真を返す。今の記録が印の実行を持てば足し、持たなければ書き直す。再開の直後の中断と、取り消し前の正常終了は、再開せずに印を消す。前の `run` がロックを取った直後で実行がまだ無い場合は、待ちの間に現れた実行を取り消す | 当たる記録なし・次の番号の ID・記録のファイルなし（作らない） | 送れなくても成功 |
| `_row_resumed`・`parser` | `next` を打つとマーカー | 番号なし・古い番号 | 結果がスキーマを通る |
| `_cmd_run` | `--instructed` は指示を書かない | 引数なしは書く | 完了した計画は流さない。DBOS の起動か対象の ID の確認が失敗すると `.takeover-wait` が残り、流し始めた後は消える |
| `_cmd_status`・`status_of`・`_detach_run` | `machine_wait` と `run_pid` が `null` の成功。`waits` の `warnings` が結果の `warnings` に載る | 待ちなし | 記録を読めない警告 |

## 手順書（`parallel.md`）

満たす決定: 決定 2・3、受け入れ条件 15

関数は無い。`skills/development-workflow/references/parallel.md` に「再開する」の見出しを足し、次を書く。文言を照合するテストは置かない。

- 打つコマンドは `ndf lanes start <計画のファイル>`。起動し直されるレーンと、されないレーン（回答待ち・工程が動いている・読めない・別の名前のラッパーが同じ作業を進めている・再開を指示した後に利用者が止めた）
- 停止との前後。再開を指示した後に停止したレーンは、その指示では起動しない。停止の後に `start` を打てば、手で止めておいたレーンも起動の対象に戻る
- 手で起動しないこと。手で起動した会話があれば `ndf relay ls` で名前を確かめて `ndf relay stop` で止めてから `start` を打つ
- 開いたままのレーンの質問は、今の「質問に回答する」の手順（`ndf lanes answered` で回答を載せ、`ndf lanes request close` で閉じる）で扱う
- 引き継ぎの知らせ（`kind` が `handover` のリクエスト）。`waiting` ならほかの計画やレーンの作業を進める。`stopped` なら、設計書の「止めてよいプロセスの確かめ」で応答しない前の `run` を特定して止めてから、`start` を打ち直す（`run.log` の pid だけでは止めない）
- まとめたリリースの結果は `ndf lanes release` で記録する。リリースのリクエストは、閉じても開き直す
- 「セッションの切り替え」の `start` の記述を、実行中の計画では指示を書く、へ直す。`ndf lanes stop` と `ndf relay stop` のセクションに、`start` を打つと戻ることを書く
