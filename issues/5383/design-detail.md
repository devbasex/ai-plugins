# 並列開発: NDF のバージョンが上がったら、見守りプロセス・耐久ワークフロー・レーンを新しいバージョンにそろえる詳細設計（#5383）

元の設計書は [design.md](design.md) である。この文書の「決定 3」「受け入れ条件 14」などの番号は、設計書と要求仕様書（[requirements.md](requirements.md)）の番号を指す。以下、N は古いバージョン、M は新しく導入されたバージョンを表す。

「形の番号」は、記録の形の番号（新旧のバージョンが同じ計画の記録を読めるかを表す番号の組。`ndf lanes status` の結果の `metrics.formats`）を指す。見守りプロセスは、導入済みのバージョンの形の番号を自分と比べた結果を、今は `same`（同じ）と `different`（違う）で扱い、この設計で `held`（M を保留中）を足す。

この文書は、次の言葉を表の意味だけで使う。

| 言葉 | 意味 |
| --- | --- |
| 見守りプロセス | `ndf lanes keep <計画>` のプロセス。計画ごとに 1 本だけ動き、子の耐久ワークフローを起動し、異常終了すれば起動し直し、導入済みのバージョンへ移る |
| 耐久ワークフロー | 見守りプロセスの子の `ndf lanes run <計画>` のプロセス。DBOS のワークフローとして計画を進め、記録した耐久ステップを再生して途中から再開できる |
| レーン | 計画の 1 行の作業を進める claude の会話。中継のラッパーの下で動く |
| 中継 | `ndf relay` のコマンド群。claude をラッパーの下で動かし、アカウントの切り替えや質問の転送を行う |
| ラッパー | 中継が claude の子プロセスを包むプロセス。子の状態を見回り、止めてよい時点で子を止めて起動し直す |
| 合図 | （この設計で足す）耐久ワークフローが `ndf relay upgrade` でラッパーの保存先に書く `upgrade.json`。「このバージョンで起動し直してよい」と伝える |
| 見回り | 見守りプロセスとラッパーが一定の間隔で状態を読む処理。見守りプロセスは既定 60 秒（`parallel-run.poll`）、ラッパーは 0.5 秒（`relay.tick`）ごとである。耐久ワークフローの同じ処理は「観測（`observe`）」と呼ぶ（設計書の「今の姿」の表） |
| 手（Step） | 判断の関数（`keep_decide.decide`・`switch_decide.decide`）が返す、次に行う処理の種類（`start`・`migrate`・`fall_back`・`upgrade` など）。見守りプロセスでは `_hand_<手の名前>` が実行する |
| 起動先 | 起動するバージョンの導入先（根）・その `bin/ndf` のパス・バージョンの組。見守りプロセスは導入の一覧から、ラッパーは claude を起動するプラグインとして決める |
| 確かめた起動先 | （この設計で足す）N の見守りプロセスが見回りで読み、その `bin/ndf` で `ndf lanes status` を打って、形の番号とメジャーが同じと確かめた起動先。移行の手（`_hand_migrate`）はここへ移る |
| コマンドの開始時 | `ndf lanes keep` と `ndf lanes run` のコマンドが始まった時点。ここで自分の環境を自分のバージョンにそろえ、開始の行を書く。設計書も同じ語を使う |
| 確かめの期間 | （この設計で足す）M の見守りプロセスが、移行の試みの間に起動した子が `parallel-run.keep` の `stable_seconds` の間動き続けるまでを見る期間。M へ移った直後と保留から M を試し直したときの M の子と、M の子が続けて失敗した後に N で続ける N の子の両方にある。越えたときの扱いだけが違う（M の子は `settle`、N の子は `settle_origin`） |
| 保留 | （この設計で足す）M への移行を延ばし、N で続けている状態。M の子が確かめの期間に `attempts` 回続けて失敗したときと、M の見守りプロセスがコマンドの開始時に失敗して N へ戻ったときに入る。試した回数・次に M を試す時刻・上限に達したかを `hold.json` に持つ。形の番号の比べの結果 `held` は、M がこの状態にあることを表す |
| 出力の写し | 子の出力のファイル `child-<回>.out` の続きを、`relay_tail` で `run.log` へ足すこと。確かめの期間の間は `run.log` に分類の行だけを書き、期間を越えた時点（`settle`・`settle_origin`）から写しを始める。`align` が返す環境の「写し」とは別のものである |
| 読み込みの確認 | （この設計で足す）ラッパーが起動し直した子の claude が、どのバージョンのプラグインを読み込んだかを `loaded.json` で確かめること。確かめの期間とは別のもので、上限は `parallel-run.upgrade` の `loaded_seconds` |

## モジュールマップ

`*` は新設するファイルである。テストのファイルは設計書の「設計の結果」に挙げる。

```text
plugins/ndf/
├── bin/
│   ├── ndf
│   ├── start.py
│   └── keep_back.py *
├── contracts/
│   ├── domains/{env.json, ndf-files.json}
│   ├── hooks/guards.json
│   ├── limits/parallel-run.upgrade.json *
│   └── schemas/limits.schema.json
├── skills/development-workflow/references/{parallel.md, relay.md}
└── src/ndf/
    ├── version_env.py *
    ├── upgrade_handoff.py *
    ├── checks/children.json
    ├── contracts/limits.py
    ├── core/{durable.py, durable_locks.py}
    ├── progress/
    │   ├── lane/launch.py
    │   └── plan/{cli.py, keep.py, keep_decide.py, run.py, run_assemble.py, run_decide.py,
    │             keep_leftover.py *, keep_output.py *, keep_upgrade.py *, run_upgrade.py *}
    └── domains/
        ├── hooks/guards/relay_busy.py
        └── relay/{session_env.py, plugin_update.py, signals.py, cli.py, hub.py, switch_decide.py,
                   wrapper.py, wrapper_launch.py, cli_upgrade.py *, wrapper_upgrade.py *}
```

依存の向き: `version_env`・`upgrade_handoff` は、どの層にも属さない最上位のモジュールである。読むのは `identity` と `contracts.facts` だけである（`upgrade_handoff` は標準ライブラリだけ）。`core` → `progress` → `domains` の層の向き（`checks/rules.json` の `layers`）は変えない。`progress` から `domains` へは読みに行かず、レーンへの合図は今と同じく `ndf relay` のコマンドを打つ。`domains.relay.cli_upgrade` が `progress` と `core` を読む向きは、層の向きの内側である。

分け方の理由:

- 中継と進行の両方が使う規則は、どちらの層からも読める `version_env` に置く（決定 2）。メジャーバージョンの比べもここへ移す。決定 4 は `plugin_update.major_changed` を使うとするが、`progress` は `domains` を読めないためである。`major_changed` はこの関数を呼ぶ形にし、比べは 1 か所のままにする
- 戻り先の引き継ぎは、依存の仮想環境が無い `bin/keep_back.py` と `ndf` の本体の両方が読み書きする。そのため、標準ライブラリだけで動き、システムの python3（下限 3.9。`contracts/data/toolchain.json` の `python.hook_floor`）でも読める `upgrade_handoff` に置く
- `run.py` は 941 行、`wrapper.py` は 926 行で、1 ファイルの上限は 1,000 行である。足す処理は、責務ごとの新しいファイルへ置く。置くファイルは `keep_leftover`・`keep_output`・`keep_upgrade`・`run_upgrade`・`cli_upgrade`・`wrapper_upgrade` である。既存のファイルには、呼ぶ行だけを足す

| パス（`plugins/ndf/` から） | 種類 | 役割 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `src/ndf/version_env.py` | 新設 | 環境を 1 つのバージョンにそろえる規則 | `identity`・`contracts.facts` | モジュール | `align`・`apply`・`same_major`・`_foreign`（新設）、`_resolve`・`_venv_home`（`session_env` から移す） |
| `src/ndf/upgrade_handoff.py` | 新設 | 引き継ぎと保留のファイル、プロセスの照合、記録の行 | 標準ライブラリ | モジュール | `process_started`・`ndf_command`・`same_lock_fd`・`write_private`・`handoff_path`・`read_handoff`・`read_hold`・`write_hold`・`next_hold`・`retry_seconds`・`log_line`（新設） |
| `bin/keep_back.py` | 新設 | 見守りプロセスを N へ戻す | `upgrade_handoff` | モジュール | `go_back`（新設） |
| `bin/start.py` | 変更 | 移行直後の `lanes keep` の失敗を受ける。依存の用意の失敗を引数で分ける | `keep_back` | モジュール | `run_guarded`・`sync_failed`（新設）、`main`（変更） |
| `bin/ndf` | 変更 | 依存の用意の失敗を `start.sync_failed` へ渡す（分岐は持たない） | `start.py` | シェル | `stop_sync_failed`（新設） |
| `src/ndf/core/durable_locks.py` | 変更 | 実行のロックの今の持ち主を返す | 無し（追加の依存） | モジュール | `Holder`・`uses_file`・`run_holder`（新設） |
| `src/ndf/core/durable.py` | 変更 | ロックのパスを 1 か所で作る | `durable_locks` | モジュール | `run_lock_path`（新設）、`run_lock`（呼ぶだけ） |
| `src/ndf/progress/plan/keep_leftover.py` | 新設 | 残った耐久ワークフローを照合して止める | `psutil`・`durable`・`upgrade_handoff` | モジュール | `judge`・`look`・`stop_tree`・`remaining`・`assembling`（新設） |
| `src/ndf/progress/plan/keep_output.py` | 新設 | 確かめの期間の子の出力を受けて分類する | `launch` | モジュール | `open_capture`・`relay_tail`・`classify`（新設） |
| `src/ndf/progress/plan/keep_upgrade.py` | 新設 | 移行・保留・`lanes status` の項目 | `upgrade_handoff`・`version_env`・`keep_leftover` | `Upgrade` | `arrive`・`child_env`・`save_hold`・`find_keeper`・`formats_for`（新設） |
| `src/ndf/progress/plan/keep.py` | 変更 | 見守りプロセスの手 | 上の 3 つ | `_Keeper`・`Ports` | `probe`・`_popen_run`・`_run_down_told`・`_observe_child`・`_hand_start`・`_hand_tell`・`_hand_migrate`・`run`・`hold_lock`（変更）、`_hand_stop_leftover`・`_hand_fall_back`・`_hand_retry_new`・`_hand_settle`・`_hand_settle_origin`（新設）、`_stop_child`・`_read_outcome`（削除） |
| `src/ndf/progress/plan/keep_decide.py` | 変更 | 見守りプロセスの判断 | `version_env`・`upgrade_handoff` | `Seen`・`State`・`Policy` | `needs_probe`・`decide`・`_exited`・`_probed`（変更）、`_no_child`（新設） |
| `src/ndf/progress/plan/cli.py` | 変更 | コマンドの開始時に環境をそろえ、`status` に項目を足す | `keep_upgrade`・`run_upgrade` | モジュール | `_cmd_keep`・`_cmd_run`・`_cmd_status`（変更） |
| `src/ndf/progress/plan/run_upgrade.py` | 新設 | 耐久ワークフローの記録の行と合図の送信 | `upgrade_handoff`・`lane.launch`・`run_decide` | モジュール | `first_execution`・`entered`・`failed_before_resume`・`signal_lanes`（新設） |
| `src/ndf/progress/plan/run.py` | 変更 | `observe` から合図を送り、耐久ステップに目印を付ける | `run_upgrade` | モジュール | `observe`（変更）、ほかの耐久ステップはデコレータを足すだけ |
| `src/ndf/progress/plan/run_assemble.py` | 変更 | 組み立てと承認の後のマージの耐久ステップに目印を付ける | `run_upgrade` | モジュール | `assemble_release`・`give_up_assembly`・`settle_release`・`give_up_settlement` はデコレータを足すだけ |
| `src/ndf/progress/plan/run_decide.py` | 変更 | 合図の宛先を選ぶ | 無し（追加の依存） | モジュール | `upgrade_targets`（新設） |
| `src/ndf/progress/lane/launch.py` | 変更 | `ndf relay upgrade` を打つ | 無し（追加の依存） | モジュール | `upgrade`（新設） |
| `src/ndf/domains/relay/signals.py` | 変更 | `upgrade.json`・`loaded.json` の読み書き | 無し（追加の依存） | モジュール | `write_upgrade`・`read_upgrade`・`update_upgrade`・`write_loaded`・`read_loaded`（新設） |
| `src/ndf/domains/relay/cli_upgrade.py` | 新設 | `ndf relay upgrade` | `signals`・`registry`・`progress`・`core.durable` | モジュール | `parser`・`run`・`check_target`（新設） |
| `src/ndf/domains/relay/cli.py` | 変更 | サブコマンドを登録する | `cli_upgrade` | モジュール | `_parser`（変更）、`HANDLERS` に 1 行 |
| `src/ndf/domains/relay/switch_decide.py` | 変更 | 合図の受理と `upgrade` の手の判断 | `version_env` | `SectionState` | `judge_signal`・`_upgrade`（新設）、`decide`（変更） |
| `src/ndf/domains/relay/wrapper_upgrade.py` | 新設 | 起動し直し・N での継続・読み込みの確認 | `signals`・`account_effective`・`wrapper_launch`・`domains.hooks.env` | `UpgradeSteps` | `_upgrade_state`・`_on_upgrade`・`_restart_pinned`・`_fall_back`・`_check_loaded`・`_hook_ready`・`_log_restart`・`managed_enabled`（新設） |
| `src/ndf/domains/relay/wrapper.py` | 変更 | 起動先の指定と状態の項目 | `wrapper_upgrade` | `Wrapper`・`Launch`・`Section` | `_relaunch`・`_start`・`_state`・`_loop`・`_write_state`（変更） |
| `src/ndf/domains/relay/wrapper_launch.py` | 変更 | 起動の失敗を区分で返す | 無し（追加の依存） | `LaunchFailure`・`LaunchSteps` | `_spawn_target`（変更） |
| `src/ndf/domains/relay/session_env.py` | 変更 | 中継の `PATH` の規則を `version_env` へ移す | `version_env` | モジュール | `with_launched_ndf`（変更）、`should_drop`・`_resolve`・`_venv_home`（削除） |
| `src/ndf/domains/relay/plugin_update.py` | 変更 | メジャーの比べを `version_env` に任せる | `version_env` | モジュール | `major_changed`（中身だけ） |
| `src/ndf/domains/relay/hub.py` | 変更 | 一覧に 3 項目を足す | `signals` | モジュール | `listing`（変更） |
| `src/ndf/domains/hooks/guards/relay_busy.py` | 変更 | SessionStart で読み込んだバージョンを書く | `signals`・`identity` | モジュール | `check`（変更） |
| `src/ndf/contracts/limits.py`・`contracts/schemas/limits.schema.json` | 変更 | 上限の項目 `loaded_seconds` を足す | 無し | `Policy` | 項目だけ |
| `contracts/limits/parallel-run.upgrade.json` | 新設 | 試し直しの間隔と上限 | 無し | 設定 | 無し |
| `contracts/domains/env.json` | 変更 | 列 `upgrade` と 2 つの変数 | 無し | 設定 | 無し |
| `contracts/domains/ndf-files.json`・`contracts/hooks/guards.json` | 変更 | 足すファイルと hook の説明 | 無し | 設定 | 無し |
| `src/ndf/checks/children.json` | 変更 | 新しい最上位の 2 モジュールのオーナー | 無し | 設定 | 無し |
| `skills/development-workflow/references/parallel.md`・`relay.md` | 変更 | 手順書の記述 | 無し | 文書 | 無し |

設計書の構成要素のうち、次の 2 つはコードを足す場所が設計書の表の名前と違う。

- 「子を止める直前の照合」: `wrapper_stop._stop_if_clear` は変えない。今の引数 `allow` へ渡す関数を `wrapper_upgrade` が組む
- 「読み込んだバージョンの記録」: `hooks/claude.json` は変えない。SessionStart は登録済みで、書く処理は `relay-busy` の guard に足す

## バージョンの環境

満たす決定: 決定 2、受け入れ条件 1・4・5・6

分け方の理由: 環境を作る `align`（写しを返す）と、自分のプロセスへ当てる `apply` を分ける。中継の子と N の子には写しが必要で、コマンドの開始時の処理は `os.environ` を書き換えるためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `align` | `version_env.py` | 新設 | `align(environ: Mapping[str, str], root: Path) -> dict[str, str]` | 決定 2 の 1〜4 を当てた写しを返す |
| `apply` | `version_env.py` | 新設 | `apply(environ: MutableMapping[str, str], root: Path) -> None` | `environ` を `align` の結果に置き換える |
| `same_major` | `version_env.py` | 新設 | `same_major(own: str, other: str) -> bool` | メジャーバージョンが同じか |
| `_foreign` | `version_env.py` | 新設 | `_foreign(item: Path, root: Path, venv: Path \| None) -> bool` | 解決した要素が、ほかのバージョンの導入先か NDF の仮想環境の下か |
| `with_launched_ndf` | `session_env.py` | 変更 | シグネチャは今のまま | `align(env, keep)` を呼ぶ。`PATH` 以外の変数にも規則が当たる |

- `align`
  - 事前条件: `root` は NDF の根
  - 事後条件: `env.json` の列 `upgrade` が `keep` の変数は元の文字列。`PATH` が入力にあり `root/bin/ndf` が実行できれば、`PATH` の先頭は `root/bin`。`PATH` が無ければ足さない。入力は書き換えない
  - 副作用: `plugin.json` とリンクを読む

詳細設計で決めた扱い:

- `PATH` 以外の変数は、絶対パスの要素だけを判定する。`https://…` を `:` で割った `https` のような相対の要素を作業ディレクトリから解くと、作業ディレクトリ次第で値が壊れるためである。`PATH` は今と同じく相対の要素も解く
- ほかのバージョンの導入先は、要素自身か親をたどって判定する。親が `root.parent` と同じディレクトリで、`plugin.json` の名前が同じでバージョンが違えば、ほかのバージョンの導入先である。消えた導入先は `plugin.json` を読めないので外さない。決定 2 の認定の条件を広げないためである。消えた先を指す要素からは、コマンドが解決されない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `align` | 要素を解けない | 循環するリンク・消えた作業ディレクトリ | `_resolve` が None | 要素を残して続ける | 無し | 不要 |
| `align` | 自分の根の名前を読めない | `plugin.json` が壊れている | `identity.name_of` が None | ほかのバージョンと仮想環境の判定をせず、`PATH` の先頭だけを置く | 無し | 不要 |
| `same_major` | バージョンの形が違う | 手で書いた値 | 先頭の要素の比べ | 文字列の先頭の要素をそのまま比べる（今の `_major` と同じ） | 無し | 不要 |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 値を残す変数 | 設定値 | `contracts/domains/env.json` の列 `upgrade`（値は `keep`） | 決定 2 の 1 の集合 |

`env.json` には `NDF_UPGRADE_FROM`・`NDF_UPGRADE_ATTEMPT`（`set_by: ndf`・`child: drop`）も足す。`child: drop` にするのは、レーンの claude に移行の目印を渡さないためである。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `align` | `session_env.with_launched_ndf`・`should_drop` | `grep -rn "with_launched_ndf\|should_drop" src tests` | 規則を移して使う。呼び手は `launch_inputs`・`wrapper` の 2 つで、シグネチャは変えない |
| `apply` | 無し | `grep -rn "os.environ.clear" src` | `align` を呼ぶだけで新設 |
| `same_major` | `plugin_update._major` | `plugin_update.py` を読んだ | 移して使う |
| `_foreign` | `session_env.should_drop` | 同上 | `bin` に限る条件を外し、`plugin.json` の認定を足して置き換える |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `align`・`_foreign` | 設計書のテスト設計の 1・5・6 の行 | `PATH` が無い・`bin/ndf` が実行できない・URL の値・空の要素 | 循環するリンク・根の `plugin.json` が壊れている |
| `apply` | 消えた変数が `environ` からも消える | 変更が無ければ同じ中身 | 無し |
| `same_major` | `11.3.5` と `11.4.0` は同じ | `11.0.0` と `12.0.0` は違う | 数でない文字列 |
| `with_launched_ndf` | 既存の `test_relay_parts.py` が通る | `PYTHONPATH` の N の要素が外れる | 同上 |

## 見守りプロセス

満たす決定: 決定 1・3・6・8、受け入れ条件 3・7・8・14・15

分け方の理由: `_Keeper` は手を打つだけにし、照合と停止（`keep_leftover`）、子の出力（`keep_output`）、移行と保留（`keep_upgrade`）を分ける。それぞれ、偽の口で単独に確かめたい壊し方が別だからである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `judge` | `keep_leftover.py` | 新設 | `judge(holder: Holder, seen: ProcFacts \| None, host: str, record: Path, plan: str) -> str \| None` | 決定 3 の 3 の条件をすべて満たせば None、外れた条件の名前を返す |
| `look` | `keep_leftover.py` | 新設 | `look(where: Where, plan: str, record: Path) -> Leftover \| None` | ロックの持ち主と `stopping.json` を読み、止める相手（`stoppable`）か、止められない残り（`blocked`）を返す |
| `stop_tree` | `keep_leftover.py` | 新設 | `stop_tree(pid: int, record: Path, seconds: float) -> int` | 決定 3 の 4 の順で本体と子孫を止め、止めた子孫の数を返す |
| `remaining` | `keep_leftover.py` | 新設 | `remaining(record: Path) -> list[int]` | `stopping.json` のうち生きている pid。0 件ならファイルを消す |
| `assembling` | `keep_leftover.py` | 新設 | `assembling(pid: int) -> bool` | 子の子孫に、`ndf_command` で読んだ引数が `plan next` で始まるプロセス（組み立てのプラン）があるか。途中で消えた子孫は飛ばす（設計書の決定 3 の 7） |
| `open_capture` | `keep_output.py` | 新設 | `open_capture(record: Path, serial: int) -> IO[bytes]` | `child-<回>.out` を 0600 で作る |
| `classify` | `keep_output.py` | 新設 | `classify(path: Path, offset: int, code: int) -> tuple[str \| None, str]` | 子の出力から `metrics.outcome` と、分類の項目（`cause.kind` か `status`）と終了コードだけの理由を返す |
| `relay_tail` | `keep_output.py` | 新設 | `relay_tail(path: Path, offset: int, log: Path) -> int` | `offset` より後の完結した行を `run.log` へ足し、次の位置を返す |
| `arrive` | `keep_upgrade.py` | 新設 | `arrive(where: Where, plan: str, record: Path, lock_fd: int \| None) -> Upgrade \| None` | `handoff.json` か `hold.json` から移行の状態を作り、コマンドの開始の行を書く。`hold.json` から作るのは、その `version` が自分のバージョンのときだけ |
| `child_env` | `keep_upgrade.py` | 新設 | `child_env(upgrade: Upgrade \| None, on_origin: bool, environ: Mapping[str, str]) -> dict[str, str]` | 子の環境（`on_origin` なら N の根でそろえる）に `NDF_UPGRADE_FROM`・`NDF_UPGRADE_ATTEMPT` を足す |
| `save_hold` | `keep_upgrade.py` | 新設 | `save_hold(record: Path, upgrade: Upgrade, cause: str) -> Hold` | `upgrade_handoff.next_hold` で次の保留を作り、`write_hold` で `hold.json` に書く。回数と時刻の規則は持たない |
| `probe` | `keep.py` | 変更 | `probe(entry: Path, plan: str, cwd: Path, runner=None) -> Probe \| None` | 返りを `Probe(formats, retry_at, capped)` にする。`formats` に `held` を足す（`metrics.formats` に `hold` がある）。`held` のときだけ `retry_at`（壁時計の秒）と `capped` を `hold` の項目から入れる |
| `_popen_run` | `keep.py` | 変更 | `_popen_run(argv, cwd: Path, out: IO[bytes], env: Mapping[str, str] \| None = None) -> Child` | 子の環境と出力先を受ける |
| `_run_down_told` | `keep.py` | 変更 | `_run_down_told(where, plan) -> frozenset[str]` | 知らせ済みの導入済みのバージョンの集合を返す。形の番号の違いの知らせと `upgrade_failed` のリクエストの両方を数える |
| `_observe_child` | `keep.py` | 変更 | シグネチャは今のまま | 子が無い見回りは `look`、動いていれば `relay_tail` と保留の時刻と、子の子孫に組み立てのプランがあるか（`assembling`）も読む。`assembling` は `needs_probe` の前に読む |
| `_hand_start` | `keep.py` | 変更 | シグネチャは今のまま | `child_env` で起動し、確かめの期間は出力を `open_capture` へつなぐ |
| `_hand_tell` | `keep.py` | 変更 | シグネチャは今のまま | 知らせの理由を、形の番号の違いかメジャーの違いにする |
| `_hand_migrate` | `keep.py` | 変更 | シグネチャは今のまま | 導入済みの起動先を読み直して確かめた起動先と違えば移らない。`stop_tree` で止め、確かめた起動先の根で `version_env.align` した環境を渡して `os.execve` する。`OSError` なら N のまま続ける |
| `_hand_stop_leftover` | `keep.py` | 新設 | `_hand_stop_leftover(step: Step, seen: Seen) -> None` | `stop_tree` で止め、停止の行を書く |
| `_hand_fall_back` | `keep.py` | 新設 | 同上 | `save_hold` して、次の `start` を N の `bin/ndf` にする |
| `_hand_retry_new` | `keep.py` | 新設 | 同上 | N の子を `stop_tree` で止め、確かめの期間を始め直す |
| `_hand_settle` | `keep.py` | 新設 | 同上 | M の子が確かめの期間を越えたら、`hold.json` と `handoff` を消し、出力の写しを始める |
| `_hand_settle_origin` | `keep.py` | 新設 | 同上 | N の子が確かめの期間を越えたら、`hold.json` を残したまま出力の写しを始める |

- `stop_tree`
  - 事前条件: `pid` は `judge` を通ったか、自分の子。自分の子のときの `pid` は uv で、耐久ワークフローの Python はその子である
  - 処理の順: 本体へ SIGSTOP → 子孫を集めて全部へ SIGSTOP → 新しい子孫が見つからなくなるまで集め直す → `stopping.json` に書く。続けて、全部へ SIGTERM → 全部へ SIGCONT → 待って残りへ SIGKILL
  - 事後条件: 本体と集めた子孫の pid と起動の印が、SIGTERM より前に `stopping.json` にある。記録した後に起動された子孫は無い
  - 副作用: SIGSTOP・SIGTERM・SIGCONT・SIGKILL、`stopping.json`
- `arrive`
  - 事前条件: `keep.lock` を取っている
  - 回数の引き継ぎ: `handoff.json` と、同じ M の `hold.json` の両方を読めるときがある（N へ戻った後に移り直した M）。そのときは、移行元を `handoff.json` から引き継ぐ。失敗の回数・`attempt`・次に試す時刻は `hold.json` から引き継ぐ。`handoff.json` は移ってきた 1 回の記録で、回数を持たないためである。`hold.json` が無ければ回数は 0 から始める
  - 事後条件: 保留の状態（M への試し直し・`settle`・N の子の起動に使う）を持つのは、`hold.json` の `version` が自分のバージョン（保留した M）のときだけである。`go_back` で戻った N の見守りプロセスでは、`read_hold` の条件（導入済みが M・N の `bin/ndf` がある）を満たしても保留の状態を作らず、`hold.json` を消さずに残す。N は M の `lanes status` が足す `hold` の項目で移るかを決める
  - 副作用: `run.log` の行
- `_hand_migrate`
  - 事後条件: `execve` の引数は `lanes keep <計画> --lock-fd <fd>` だけ。環境は `version_env.align(os.environ, 確かめた起動先の根)` の結果で、`PATH` の先頭が移行先の `bin` である。移行先がこの変更を含まない古いバージョンでも、移行先の子とプランのステップが移る前のバージョンの `ndf` を打たない（設計書の決定 1）
  - 移行先がこの変更を含まない古いバージョンになる場面: 利用者がプラグインのバージョンを下げたときである（例: 11.3.11 の見守りプロセスが動いている間に、利用者が 11.3.10 を入れ直す）。見守りプロセスは、導入済みのバージョンが自分と違い、形の番号とメジャーが同じなら、上げる向きでも下げる向きでも移る。下げた先の `bin/ndf` と `start.py` には、コマンドの開始時に環境をそろえる処理が無い
  - 移る前のバージョンの `ndf` を打たない仕組み: 古い `bin/ndf` は、受け取った `PATH` を呼び出し元の値として `NDF_CALLER_PATH` に退避する。`start.py` は子へその値を戻す。そこで `_hand_migrate` は、渡す前に `PATH` を移行先の根でそろえておく。そろえた `PATH` には、移る前のバージョンの `bin` が無く、先頭が移行先の `bin` である。古い `start.py` がこれを子へ戻すので、移行先の耐久ワークフローとプランのステップが名前で打つ `ndf` は、移行先のものになる

`_Keeper` は、`_observe_child` が `probe` に使った起動先を、確かめた起動先として持つ。`keep_decide` へパスを渡さないのは、判断のモジュールがファイルを読まない規則（`decide-pure`）を保つためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `judge`・`look` | 持ち主を確かめられない | 別のホスト・記録が読めない・`psutil.AccessDenied` | `look` | `blocked` を返す | `run.log` に pid とホスト | 間隔を空けて試し直す |
| `stop_tree` | 途中でプロセスが消える | 自分で終わった | `psutil.NoSuchProcess` | 飛ばして続ける | 無し | 不要 |
| `stop_tree` | `stopping.json` を書けない | 容量・権限 | `write_private` の `OSError` | 一時停止したすべてへ SIGCONT を送り、何も止めずに呼び手へ返す | `run.log` に `other` | 次の見回りで試し直す |
| `stop_tree`・`remaining` | 終わらないプロセスが残る | SIGKILL でも終わらない | `psutil.wait_procs` の残り | 子を起動しない | `run.log` に残った pid | 間隔を空けて試し直し、上限で `give_up` |
| `open_capture` | 一時ファイルを作れない | 権限 | `OSError` | 出力を `os.devnull` へ捨てて起動する | 分類は `other` と終了コード | 不要 |
| `classify`・`relay_tail` | 出力を読めない | ファイルが消えた | `OSError` | 分類は `other`、写しは位置を進めない | `run.log` に `other` と終了コード | 不要 |
| `arrive` | `handoff.json` が照合に合わない | 移行でない起動・期限切れ | `read_handoff` が None | 移行元を「不明」にする | コマンドの開始の行 | 不要 |
| `save_hold` | `hold.json` を書けない | 権限 | `OSError` | メモリの状態だけで N を続ける | `run.log` に `other` | 起動し直すと回数は 0 から |
| `_hand_migrate` | 起動先が変わった | `lanes status` で確かめた後にバージョンが上がった | 起動先の読み直し | 移らず子を残す | `run.log` に 1 行 | 次の見回りで確かめ直す |
| `_hand_migrate` | `execv` の失敗 | 起動先が消えた | `OSError` | 排他を継承しない設定に戻し、子を起動し直す | `run.log` に `exec_failed` | N で続く |
| `_hand_fall_back`・`_hand_retry_new` | N の `bin/ndf` が無い | 片付けで消えた | 起動の前の確かめ | 保留を外し、見守りプロセス自身のバージョン（M）で子を起動する | `run.log` に 1 行 | 不要 |
| `_hand_stop_leftover` | `stop_tree` の失敗 | 上の行 | 戻りと `remaining` | 子を起動しない | 停止の行は書かない | 次の見回り |
| `_hand_settle` | ファイルを消せない | 権限 | `OSError` | 警告して続ける | `run.log` に 1 行 | `read_hold` の条件で後の起動が外す |

### 分岐の条件と結果

`judge` は上から順に見て、最初に外れた条件を返す。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `judge` | 記録のホストが違う | `other_host` |
| `judge` | プロセスが無い、または起動時刻（秒で切り捨て）が記録の `at` より後 | `not_owner` |
| `judge` | ロックのファイルを開いていない（相手の `open_files()` に、解決したロックのファイルのパスが無い） | `no_lock_file` |
| `judge` | `ndf_command` が相手の `cmdline()` から取り出した引数が `lanes run <計画> --instructed` でない（`bin/start.py` の形でないときも含む） | `argv` |
| `judge` | 制御端末がある | `terminal` |
| `judge` | 計画の記録の `run.log` も `child-*.out` も開いていない | `output` |
| `judge` | どれにも当たらない | None（止める） |

`child-*.out` を認めるのは、詳細設計で決めた扱いである。決定 3 の 3 は出力の先を `run.log` とするが、決定 8 により確かめの期間の子の出力は `child-<回>.out` へつながる。`run.log` だけを見ると、確かめの期間に見守りプロセスが終わったとき、残った M の子を止められない。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Leftover(kind, pid, version, workflow_id, why)` | 型 | `keep_leftover.py` | 無し |
| `Upgrade(attempt, origin_root, origin_version, failures)` | 型 | `keep_upgrade.py` | 無し |
| `stopping.json` | ファイル | 計画の記録 | `[{"pid", "started"}]` |
| `child-<回>.out`・`keep-back.out` | ファイル | 計画の記録 | 権限 0600 |
| 停止の待ちの秒 | 設定値 | `parallel-run.keep` の `seconds` | 今の値（5） |

`started` は `upgrade_handoff.process_started` の値で、`handoff.json`・合図の `run` と同じ関数で作る。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 2 本の見守りプロセス | `hold.json`・`stopping.json` | 今の `keep.lock` | `stopping.json` が残れば次の見守りプロセスが確かめる |
| `look` と耐久ワークフローのロックの取得 | 実行のロック | 待たない flock をすぐ離す | 取る側は待つので失敗しない |
| `relay_tail` と子の書き込み | `child-<回>.out` | 無し（改行までを読む） | 見守りプロセスが終わると、後の出力は一時ファイルに残る |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_hand_migrate`・`arrive`・`_hand_fall_back`・`_hand_stop_leftover` | 決定 8 の 2 つの表の行 | `run.log`（`upgrade_handoff.log_line`） | 外部の出力・`summary`・環境変数の値 |
| `classify` | 分類の項目と終了コード | `run.log`・計画のリクエスト | `summary`・例外の文 |
| `save_hold` の後（上限に達した） | バージョンと分類 | 計画のリクエスト（種類 `upgrade_failed`）を 1 回 | 同上 |
| `_hand_tell`（上限に達した `held` を受けた N） | バージョンと、`held` の上限の理由 | 計画のリクエスト（種類 `upgrade_failed`）を、導入済みのバージョンごとに 1 回 | 同上 |

これまでは、`_read_outcome` が異常の理由に `summary` を足していた。この設計では、移行の有無によらず `summary` を足さない。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `judge`・`look` | `durable_locks.lock_owner`・`route/lint.process_identity` | `grep -rn "create_time\|lstart\|/stat\"" src` | `lock_owner` は表示の文を返すだけで使えない。起動時刻の比べは `psutil.create_time` を使う。起動引数の照合は `upgrade_handoff.ndf_command` を使い、同じ単位で作る |
| `stop_tree`・`remaining` | `keep._stop_child`・`ndf.process_group` | `keep.py` を読んだ・`grep -rn "children(recursive" src` | `_stop_child` は直接の子だけ。`process_group` は自分が作った組が対象で、別のセッションの相手には使えない。psutil を使う |
| `open_capture` | `keep.save_start` の一時ファイル | `keep.py` を読んだ | 固定の名前で 0600 にするので `os.open` を使う |
| `classify` | `keep._read_outcome`・`launch.last_json` | 同上 | `_read_outcome` を移して直し、`last_json` を使う |
| `relay_tail` | 無し | `grep -rn "tail" src/ndf/progress` | 新設 |
| `arrive`・`child_env`・`save_hold` | `keep.restart_env` | `keep.py` を読んだ | `restart_env` はサブコマンドからの起動し直し用で、目的が違う。`version_env.align` を使う |
| `_hand_stop_leftover`・`_hand_fall_back`・`_hand_retry_new`・`_hand_settle`・`_hand_settle_origin` | `_Keeper` の手の表 | `keep.py` を読んだ | 手の表へ足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `judge`・`look` | 設計書のテスト設計の 7 の行 | 起動と同じ秒の `at`・`child-*.out` だけを開く子 | 条件を 1 つずつ外す・`AccessDenied` |
| `assembling` | 孫の `start.py plan next <プラン>` で真 | 別のセッションに切り離した子孫・子孫 0 件 | 途中で消える子孫 |
| `stop_tree`・`remaining` | 本体と子孫の一時停止・集め直し・記録・SIGTERM の順。本体が uv で、その子の Python が一時停止の後に子コマンドを起動しようとしても記録から漏れない | 子孫 0 件・集め直しで 1 件増える | 書けない・消える・残る |
| `open_capture`・`classify`・`relay_tail` | 分類の行だけが `run.log` に出る | 改行の無い末尾 | 署名付き URL を含む結果 JSON・読めない |
| `arrive`・`child_env`・`save_hold` | 設計書のテスト設計の 14 の行 | 期限ちょうど・上限の回数・`hold.json` の `version` が自分と違う（N へ戻った見守りプロセス。保留の状態を作らず、`hold.json` を残す） | 照合の外れ・書けない |
| `probe`・`_run_down_told` | `hold` で `held` と `retry_at`・`capped` が返る | 知らせ 0 件 | 結果を読めない |
| `_hand_migrate`・`_hand_stop_leftover`・`_hand_fall_back`・`_hand_retry_new`・`_hand_settle`・`_hand_settle_origin` ほかの手 | 引数の形・停止の順 | 起動先が同じ | `execv` の失敗・N の起動先が無い |

## 見守りプロセスの判断

満たす決定: 決定 3・4・6、受け入れ条件 11・14

分け方の理由: 子が無い見回り（`_no_child`）に、残りの停止と起動先の選びが加わるので分ける。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_no_child` | `keep_decide.py` | 新設 | `_no_child(policy, state, seen) -> tuple[Step, State]` | 残りがあれば `stop_leftover` か `wait`、無ければ `start` |
| `needs_probe` | `keep_decide.py` | 変更 | `needs_probe(state: State, installed: str \| None, now: float, assembling: bool) -> bool` | メジャーが違えば偽。`now`（壁時計の秒）が `State.hold_until` の前なら偽。組み立てのプランが走っていれば偽 |
| `decide` | `keep_decide.py` | 変更 | シグネチャは今のまま | 下の表の手を返す |
| `_exited` | `keep_decide.py` | 変更 | シグネチャは今のまま | 確かめの期間の失敗が上限なら `fall_back` |
| `_probed` | `keep_decide.py` | 変更 | シグネチャは今のまま | `held` は `seen.hold_retry_at` を `State.hold_until` に入れて `watch`。`seen.hold_capped` なら、`State.checked` に導入済みのバージョンを入れて判定済みにする（`checked` は真偽でなくバージョンの文字列） |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_no_child` | 残りが `blocked` | 止められない持ち主 | `seen.leftover` | 異常終了と同じく数えて `wait`、上限で `give_up` | 今の知らせ | `lanes start --resume` で再開 |
| `_exited` | M の子が終わったと確かめられない | `stopping.json` の残り | `seen.leftover` | `fall_back` にしない | 同上 | 同上 |

### 分岐の条件と結果

上から順に最初に当たった行で決まる。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `decide` | 子が無い・残りが `stoppable` | `stop_leftover` |
| `decide` | 子が無い・残りが `blocked` | `wait` か `give_up` |
| `decide` | 子が無い・残りが無い | `start` |
| `decide` | 子が計画の終わりの語で終わった（子の終わり方 `seen.outcome` が、今の `keep_decide.FINAL_OUTCOMES` の 4 つ（完了・停止・一時停止・取り消しの失敗。`run_decide.OUTCOME_*`）のどれか） | `finish`（利用者の `lanes stop` を含み、N の子を起動しない） |
| `decide` | 確かめの期間の M の子の失敗が `attempts` 回・残りが無い | `fall_back`（`failures` を 0 に戻す） |
| `decide` | ほかの異常終了 | 今の `wait` か `give_up` |
| `decide` | 保留の状態がある（`hold.json` の `version` が自分）・N の子が動作中・`seen.now` が `State.hold_until` 以後・回数が上限の前・組み立てのプランが走っていない（`seen.assembling` が偽） | `retry_new`（`failures` を 0 に戻す） |
| `decide` | 導入済みのメジャーが違う・そのバージョンを知らせていない | `tell_format` |
| `decide` | 形の番号が `same`・組み立てのプランが走っていない | `migrate` |
| `decide` | `held`・上限の前 | `watch`（`hold_until` に `retry_at`。`checked` にしない） |
| `decide` | `held`・上限に達した・そのバージョンを知らせていない | `tell_format`（種類 `upgrade_failed`。`checked` にし、`told` に足す） |
| `decide` | `held`・上限に達した・知らせ済み | `watch`（`checked` にする） |
| `decide` | `different` | 知らせていなければ `tell_format`、ほかは `watch` |
| `decide` | 確かめの期間の M の子が `stable_seconds` 動いた | `settle`（`hold.json` と `handoff` を消し、出力の写しを始める） |
| `decide` | N の子が `stable_seconds` 動いた・出力の写しをまだ始めていない | `settle_origin`（出力の写しだけを始め、`hold.json` は残す） |
| `decide` | ほか | `watch` |

`State.told_format`（真偽値）は、知らせ済みのバージョンの集合 `told` に替える。決定 4 が導入済みのバージョンごとに 1 回を求めるためである。

`held` の扱いは次のとおりである。M の `lanes status` が足す `hold` の項目は、次に試す時刻（`retry_at`）と、上限に達したか（`capped`）を持つ。

保留の時刻は壁時計の秒で比べる。`retry_at` は `hold.json` の壁時計の秒で、プロセスをまたいで比べるためである。一方、今の `Ports.clock` は `time.monotonic` で、子の動作の秒（`uptime`）を測るのに使っている。そのため、`Ports` に壁時計 `wall: Callable[[], float] = time.time` を足し、`_observe_child` が `Seen.now` に入れる。`keep_decide` は今と同じく時計を読まず、`Seen.now` と、`needs_probe` の引数 `now` だけを使う。`Ports.clock` を保留の比べに使わない。単調時計の値は起動からの秒で、壁時計の `retry_at` よりずっと小さいので、比べると「時刻の前」がいつまでも真になる。

`Seen` には、次の 3 つを足す。

- `now: float`（壁時計の秒）
- `probe` の返りから写す `hold_retry_at: float | None`・`hold_capped: bool`
- 子の子孫に組み立てのプランがあるか（`assembling: bool`）

組み立てのプランが走る間は `needs_probe` が偽なので `lanes status` を打たず、`migrate` と `retry_new` も選ばない（設計書の決定 3 の 7）。`State` には `hold_until: float | None`（壁時計の秒）を足す。M の見守りプロセスの保留（`retry_new` の判定）も同じ `hold_until` を使い、`arrive` と `save_hold` が `hold.json` の `retry_at` を入れる。

- 上限の前の `held`: `checked` にせず、`State.hold_until` に `retry_at` を入れる。`needs_probe` は、今の時刻が `hold_until` の前なら偽を返し、`lanes status` を打たない。時刻の後の見回りで打ち直し、`hold` が付かなければ移る。N へ戻った見守りプロセスがもう一度移れるのは、この打ち直しによる
- 上限に達した `held`: 今の `different` と同じく `checked` を導入済みのバージョンにし、打ち直さない。導入済みのバージョンが変われば、今と同じく打ち直す。そのバージョンを `told` に持っていなければ、`_hand_tell` が計画のリクエスト（種類 `upgrade_failed`）を 1 回書く。上限に達したことを知らせる担当を、ここで決める。M の見守りプロセスのコマンドの開始時の失敗（`go_back` の経路）では、`keep_back.py` は標準ライブラリだけで動き計画のリクエストを書けないので、戻った N が書く。M の見守りプロセスが `save_hold` の後に既に書いていれば、`_run_down_told` がそのバージョンを返すので、N は二度書かない。この変更を含まない N は `held` を「形の番号が違う」と読み、今の `tell_format` の知らせを 1 回書く

この扱いで、保留の間に増える `lanes status` の起動は、次に試す時刻ごとに 1 回だけになる。

`fall_back` と `retry_new` は、`State.failures` を 0 に戻す。`fall_back` の時点の回数は `attempts` に達しているので、戻さないと N の子の 1 回の異常終了で `give_up` になる。M への試し直しも、戻さないと 1 回の失敗で `fall_back` になり、`attempts` 回続けた失敗を数えられない。

確かめの期間を越えた子の扱いは、M の子と N の子で分ける。M の子が `stable_seconds` 動いたら `settle` で `hold.json` と `handoff` を消し、出力の写しを始める。N の子が `stable_seconds` 動いたら `settle_origin` で出力の写しだけを始め、`hold.json` は残す。残すのは、試した回数・上限・次に試す時刻を、次の `retry_new` と見守りプロセスの入れ替わりの後に使うためである。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_no_child` | `decide` の中の子が無いときの分岐 | `keep_decide.py` を読んだ | 抜き出して、残りの扱いを足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `decide`・`_no_child`・`_exited`・`_probed`・`needs_probe` | 上の表の 1 行に 1 件 | 失敗が `attempts - 1` と `attempts`・バージョンが 2 回上がる・`fall_back` の後の N の子の最初の異常終了は `wait`（`give_up` でない）・`retry_new` の後の M の子の最初の失敗は `wait`・組み立てのプランが走る間は `needs_probe` が偽で `migrate`・`retry_new` にならず、終わった次の見回りでなる・`held` の `hold_until` の前は `needs_probe` が偽で、後は真（`now` は壁時計の秒で与え、単調時計の小さな値を渡すと真にならないことも確かめる）・上限に達した `held` は打ち直さない・N の子が `stable_seconds` を越えても `hold.json` が残る | `blocked`・残りがある `fall_back` |

## 実行のロックの持ち主

満たす決定: 決定 3・4、受け入れ条件 7

分け方の理由: パスは `durable` が、読み方は `durable_locks` が持つ（今の `run_lock` の分担と同じ）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `run_lock_path` | `durable.py` | 新設 | `run_lock_path(root: Path, run_key: str) -> Path` | ファイルのロックのパス。`run_lock` も使う |
| `uses_file` | `durable_locks.py` | 新設 | `uses_file(database_url: str \| None) -> bool` | ファイルのロックか。`run_lock` と `run_holder` の分岐を 1 つにする |
| `run_holder` | `durable_locks.py` | 新設 | `run_holder(path: Path, name: str, database_url: str \| None = None) -> Holder \| None` | 今持たれていれば持ち主、空いていれば None |

- `run_holder`
  - 副作用: 待たない flock を取ってすぐ離す。PostgreSQL では問い合わせ 1 回。ファイルが無ければ作らない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `run_holder` | 持たれているが記録を読めない | 書きかけ・形の違い | JSON の解析 | `Holder(host=None, pid=None, at=None)` を返す | 呼び手が `blocked` にする | 次の見回り |
| `run_holder` | PostgreSQL へつなげない | 接続の失敗 | `SQLAlchemyError` | 例外を呼び手へ返す | 呼び手が `blocked` にする。文は記録しない | 次の見回り |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Holder(host, pid, at, path)` | 型 | `durable_locks.py` | `path` は PostgreSQL では None |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `run_lock_path` | `durable.run_lock` の中の式 | `durable.py` を読んだ | 抜き出す |
| `uses_file` | `durable_locks.is_sqlite` | 同上 | 使う。None の扱いを足す |
| `run_holder` | `lock_owner`・`_pg_lock_owner`・`try_flock` | `durable_locks.py` を読んだ | `try_flock` と同じ問い合わせを使う。表示の文を返す 2 つは残す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `run_holder`・`uses_file`・`run_lock_path` | 持っている間は pid が返る | 解放後の古い記録は None・URL が None | 記録が壊れている |

## 計画の状態

満たす決定: 決定 4・6、受け入れ条件 11・14

分け方の理由: `lanes status` に足す判断は移行の状態（`keep_upgrade`）に属する。

### 関数の仕様

N の見守りプロセスは、見回りで M の `bin/ndf` を使って `lanes status` を子として打つ（`probe`）。そのため、`formats_for` を実行するのは M のコードで、下の表の「自分」は M、祖先の見守りプロセスは N である。`handoff.json` は、M に置き換わった見守りプロセスが失敗したときに N へ戻るための戻り先の記録である（戻り先の引き継ぎ）。

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `find_keeper` | `keep_upgrade.py` | 新設 | `find_keeper(ancestors: Iterable[ProcFacts], plan: str) -> Keeper \| None` | 近い順に見て、最初の `bin/start.py lanes keep <計画>` の pid と根を返す |
| `formats_for` | `keep_upgrade.py` | 新設 | `formats_for(plan: str, where: Where, record: Path) -> dict[str, Any]` | 自分の形の番号に `major`・`hold` を足すか、`handoff.json` を書く |
| `_cmd_status` | `cli.py` | 変更 | シグネチャは今のまま | `metrics.formats` を `formats_for` にする |

- `formats_for`
  - 副作用: `handoff/<見守りプロセスの pid>.json`

詳細設計で決めた条件は次のとおりである。

- `hold` を足すのは、`hold.json` のバージョンが自分で、次に試す時刻の前か、回数が上限のときだけである。時刻の後は足さないので、N へ戻った見守りプロセスはもう一度移れる。`hold` の値は `{"retry_at": <次に試す時刻>, "capped": <上限に達したか>}` である。この変更を含む N の見守りプロセスは、これで次に `lanes status` を打つ時刻を決める（見守りプロセスの判断のセクション）
- `handoff.json` は、祖先の見守りプロセスがあり、バージョンが違い、`major` も `hold` も足さないときに書く。形の番号を比べるのは見守りプロセスなので、移らない場合にも `handoff.json` を書くことがある。その `handoff.json` は、期限（`stable_seconds`）が切れるか、親の照合に外れるので、後で使われることは無い
- 保留を試し直すときの `attempt` は `hold.json` の値を使う
- 祖先に uv のプロセスもあるが、近い順の最初に当たるのは Python の見守りプロセスである

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `find_keeper` | 祖先を読めない | 権限・消えた | `psutil.Error` | そこで打ち切り None | 無し（今と同じ形の番号） | 次の見回り |
| `formats_for` | `handoff.json` を書けない | 権限・容量 | `OSError` | `hold` を足して移らせない | `warnings` に 1 行、終了コードは今のまま | 次の見回り |

`handoff.json` を書けないときに移らせないのは、戻り先が分からないまま移ると、受け入れ条件 14 を満たせないためである。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `find_keeper` | `NDF_RUNTIME_SESSION` の祖先の探索 | `grep -rn "parents()" src` | 対象がランタイムなので使わない。`ndf_command` を使う |
| `formats_for` | `lane.current_formats` | `progress/lane/__init__.py` を読んだ | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `find_keeper` | uv と Python が並ぶ祖先で Python を返す | 祖先に無い・別の計画 | 読めない祖先 |
| `formats_for` | メジャー違いで `major`・同じなら `handoff.json` | 保留の時刻の前後 | 書けない |

## エントリポイント

満たす決定: 決定 6・8、受け入れ条件 6・14

分け方の理由: 戻り先の引き継ぎ（`upgrade_handoff`）もこのセクションで扱う。Python に届く前（`bin/ndf`）と届いた後（`start.py`）の失敗は、同じ `keep_back.go_back` で N へ戻す。戻り方を 2 通り持たないためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `process_started` | `upgrade_handoff.py` | 新設 | `process_started(pid: int) -> str \| None` | pid の使い回しを見分ける起動の印。ゾンビは None |
| `ndf_command` | `upgrade_handoff.py` | 新設 | `ndf_command(cmdline: Sequence[str]) -> tuple[Path, list[str]] \| None` | `…/bin/start.py <引数>` の根と引数 |
| `same_lock_fd` | `upgrade_handoff.py` | 新設 | `same_lock_fd(fd: int, path: Path) -> bool` | 今の `keep._is_lock_fd` を移す |
| `write_private` | `upgrade_handoff.py` | 新設 | `write_private(path: Path, data: object) -> None` | 0600 で置き換えて書く |
| `handoff_path` | `upgrade_handoff.py` | 新設 | `handoff_path(environ, plugin: str, pid: int) -> Path` | `<キャッシュのホーム>/<プラグイン名>/handoff/<pid>.json` |
| `read_handoff` | `upgrade_handoff.py` | 新設 | `read_handoff(path, pid: int, lock_fd: int, now: float, ttl: float) -> dict \| None` | 決定 6 の 2 の照合に合う中身 |
| `read_hold` | `upgrade_handoff.py` | 新設 | `read_hold(record: Path, installed: str \| None) -> dict \| None` | 決定 6 の 6 の条件に合う中身。外れれば消す |
| `write_hold` | `upgrade_handoff.py` | 新設 | `write_hold(record: Path, hold: Mapping) -> None` | `hold.json` を書く |
| `next_hold` | `upgrade_handoff.py` | 新設 | `next_hold(prev: Mapping \| None, version: str, origin: Mapping, attempt: str, cause: str, now: float, limits: Mapping) -> dict` | 保留の回数の規則の唯一の置き場。前の保留と上限の値（`seconds`・`max_seconds`・`attempts`）を受けて、次の保留を返す |
| `retry_seconds` | `upgrade_handoff.py` | 新設 | `retry_seconds(seconds: float, max_seconds: float, failures: int) -> float` | 倍々の間隔 |
| `log_line` | `upgrade_handoff.py` | 新設 | `log_line(record: Path, event: str, **values: object) -> None` | `run.log` へ `ndf upgrade:` で始まる 1 行 |
| `go_back` | `keep_back.py` | 新設 | `go_back(argv: Sequence[str], pid: int, reason: str, code: int, environ, execv) -> int` | 照合し、保留を書き、出力を `keep-back.out` へつなぎ直し、環境を呼び出し元の値へ戻して N へ `execv` する |
| `run_guarded` | `start.py` | 新設 | `run_guarded(argv: Sequence[str], run: Callable[[], None]) -> int` | 見守りのループに入る前の例外と 0 でない `SystemExit` を受け、`keep_back.go_back` で見守りプロセスを N へ戻す（戻り方は下の `go_back` の事後条件） |
| `run` | `keep.py` | 変更 | シグネチャは今のまま | ループに入る前（`_Keeper.__init__`・`arrive`）の例外では排他のディスクリプタを閉じずに上げる |
| `hold_lock` | `keep.py` | 変更 | シグネチャは今のまま | 引き継いだディスクリプタは `closefd=False` で開き、ファイルオブジェクトの解放で閉じない |
| `main` | `start.py` | 変更 | シグネチャは今のまま | `lanes keep <計画> --lock-fd <fd>` のときだけ `run_guarded` を通す |
| `sync_failed` | `start.py` | 新設 | `sync_failed(argv: Sequence[str], code: int, detail: str, environ, execv) -> int` | 依存の用意の失敗を引数で分ける。`lanes keep`・`lanes run` では理由から uv の出力を除き、`deps_missing` と uv の終了コードだけを結果 JSON にする。`lanes keep <計画> --lock-fd <fd>` なら `keep_back.go_back` を呼んで N へ戻る。ほかの引数では今の理由のまま `emit_deps_missing` を呼ぶ |
| `stop_sync_failed` | `bin/ndf` | 新設 | シェル関数 `stop_sync_failed <uv の終了コード> <詳しい理由>` | uv の終了コード・詳しい理由・`bin/ndf` の引数をそのまま渡して、システムの python3 で `start.sync_failed` を呼ぶ。`exec python3 -I …` で置き換わり、pid を変えない。分岐は持たない |

- `go_back`
  - 事前条件: `argv` は `lanes keep <計画> --lock-fd <fd>`
  - 保留の回数: `go_back` は、計画の記録の `hold.json` を読む。それを上限の設定のファイルの値と一緒に `upgrade_handoff.next_hold` へ渡し、返った保留を `write_hold` で書く。回数と時刻の規則は、`keep_upgrade.save_hold` と同じ `next_hold` だけが持ち、`go_back` には書かない。`next_hold` は標準ライブラリだけで動くので、依存の仮想環境の無い `keep_back.py` からも呼べる
  - 事後条件: 戻れるときは、`hold.json` を書いた後に同じ引数で N の `bin/ndf` に置き換わる。`execv` へ渡す環境は、M の `bin/ndf` が書いた値を含まない（`CLAUDE_PLUGIN_ROOT`・`UV_PROJECT_ENVIRONMENT`・`PYTHONPATH` など）。`NDF_CALLER_*` の写しも含まない
  - 副作用: `hold.json`・`run.log`・標準出力と標準エラーの付け替え・`execv`
- `next_hold`（前の保留から次の保留を作る。値を返すだけで、ファイルの読み書きも `execv` もしない。`hold.json` を読み書きするのは呼び手の `save_hold` と `go_back` である）
  - `prev` の `version` が `version` と同じなら、`failures` に 1 を足す。`attempt` と移行元（`origin_root`・`origin_entry`・`origin_version`）は `prev` から引き継ぐ。`prev` が無い・別のバージョンなら、`failures` を 1 にし、引数の `attempt` と `origin` を使う
  - `failures` が `attempts` に達していなければ、`retry_at` を `now + retry_seconds(seconds, max_seconds, failures)` にする。達していれば `capped` を真にし、`retry_at` を書かない
  - `cause` は今回の失敗の種類に置き換える

詳細設計で決めた扱いは次のとおりである。

- `bin/ndf` の分岐は `start.sync_failed` に置く。シェル関数に分岐を置くと、確かめるテストが bash を子プロセスで起動することになり、テストに書かない形（子のプロセスを起動して確かめる）になるためである。`stop_sync_failed` は `exec` でシステムの python3 に置き換わる。そのため、`go_back` が自分の pid で読む `handoff/<pid>.json` は、N の見守りプロセスが `execv` した pid のまま読める
- `keep_back.py` は `start.sync_failed` から読まれ、`python3 -I` の下で動く。`sys.path` にプラグインの `src` を自分で足す。決定 6 の 4 は `python3 -P` とするが、`-P` は Python 3.11 からの指定で、システムの python3 が 3.9 だと起動できない。`-I` は 3.9 にもあり、呼び出し元のディレクトリと `PYTHONPATH` を探索先に入れない（今の `stop_deps_missing` と同じ）
- `go_back` は `execv` の前に、`environ` を `start.restore_caller_env` で呼び出し元の値へ戻す。`keep_back.py` は、`bin` も `sys.path` に足して `start` を読む。これまでも `bin/ndf` は `uv sync` の前に、`CLAUDE_PLUGIN_ROOT`・`UV_PROJECT_ENVIRONMENT`・`PYTHONPATH` を M の値にする。元の値は `NDF_CALLER_*` に写している。この環境のまま N の `bin/ndf` へ移ると、N はそれを呼び出し元の値として写し直し、`start.py` が子へ戻す。この変更を含まない N は、環境をそろえない。そのため、耐久ワークフローとプランのステップに、M の仮想環境を指す `UV_PROJECT_ENVIRONMENT` が渡る。すると、利用先で打つ `uv run` が NDF の仮想環境を書き換える（#4029 の再発）
- `run_guarded` の経路では、`start.main` が既に `restore_caller_env` を済ませている。ただし、その後の `_cmd_keep` が `version_env.apply` で `os.environ` を M にそろえる。そのため `run_guarded` は `run` を呼ぶ前に `os.environ` の写しを取り、`go_back` へはその写しを渡す
- 例外の受け口は `start.py` に置く。`cli.main` の中に置くと、M のモジュールの import の失敗を受けられない
- 照合の合う `handoff.json` がある間は、`run_guarded` が出力を `keep-back.out` へ向け、見守りのループに入るときに戻す。コマンドの開始時の失敗の例外の文に接続先の URL が載っても、`run.log` に入らないようにするためである
- ループに入ったことは、`upgrade_handoff` のプロセス内のフラグで伝える
- 今の `keep.run` は、`hold_lock` の後を `with lock:` で囲む。そのため、`_Keeper.__init__`（`run_down_told` の DB の読み取りなど）や `arrive` の例外で、ディスクリプタが閉じる。閉じるのは `--lock-fd` のディスクリプタで、`run_guarded` に届く前である。閉じると `go_back` の `read_handoff` が `same_lock_fd` の照合に外れ、`no_handoff` で終わって N へ戻れない。`with lock:` の外へ出すだけでは足りない。`hold_lock` は引き継いだディスクリプタを `os.fdopen` のファイルオブジェクトにして返し、そのオブジェクトは `keep.run` のローカル変数である。そのため、例外の traceback が捨てられた時点でオブジェクトが解放され、ディスクリプタも閉じる。たとえば、`SQLAlchemyError` を `cli.main` の `STOPPABLE` の except 節で受けて抜けた時点である。そこで次の 2 つを決める
  - `hold_lock` は、引き継いだディスクリプタを `os.fdopen(fd, "a+", encoding="utf-8", closefd=False)` で開く。ファイルオブジェクトが解放されても、閉じても、ディスクリプタは閉じない。ディスクリプタはプロセスの終わり（または `execv` の後の新しいプロセス）まで開いたままで、排他もその間持たれる。自分で開いた排他のファイル（`--lock-fd` が無い起動）は今のまま `closefd=True` でよい。移行でない起動なので、戻る経路が無いためである
  - `keep.run` は、`_Keeper` の作成と `arrive` を終えるまでを `with lock:` の外に置き、`with lock:` で囲むのはループの間だけにする
- `hold_lock` は、引き継いだディスクリプタを `execv` で継承しない設定にしている。そのため、`go_back` は `execv` の前に、`--lock-fd` のディスクリプタを継承する設定（`os.set_inheritable(fd, True)`）へ戻す
- `process_started` は `/proc/<pid>/stat` の起動の tick を読み、`/proc` が無ければ `ps -o lstart= -p <pid>`（`LC_ALL=C`）を読む。標準ライブラリだけで動く必要があり、psutil を使えないためである

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `process_started` | 読めない | プロセスが無い・`ps` が無い | `OSError`・終了コード | None（照合は外れる） | 無し | 不要 |
| `read_handoff`・`read_hold` | 無い・壊れている・照合の外れ | 移行でない起動など | 読みと比べ | None | 無し | 不要 |
| `write_private`・`write_hold` | 書けない | 権限・容量 | `OSError` | 呼び手へ返す | 呼び手が扱う | 一時ファイルは消す |
| `log_line` | `run.log` に書けない | 権限 | `OSError` | 標準エラーに警告して続ける | 1 行 | 不要 |
| `go_back` | 戻り先が無い | 照合の外れ | `read_handoff` | 戻らない | `keep_init_failed` と `no_handoff`、または `deps_missing`。元の終了コード | `lanes start --resume` |
| `go_back` | `execv` の失敗 | N が消えた | `OSError` | 戻らない | `back_exec_failed`。元の終了コード | 同上 |
| `run_guarded` | ループに入った後の例外 | 今の不具合 | フラグ | そのまま上げる | 今と同じ | 今と同じ |
| `run`（`keep`） | ループに入る前の例外 | 初期化の DB の読み取り・`arrive` の失敗 | `_Keeper` の作成と `arrive` の例外 | 排他のディスクリプタを閉じずに上げる | `run_guarded` が扱う | `run_guarded` が N へ戻す |
| `go_back`（`sync_failed` から） | `plugin.json` や上限の設定を読めない | 壊れた導入先 | `OSError`・`ValueError` | 戻らない | `deps_missing` と終了コード | `lanes start --resume` |
| `stop_sync_failed` | `python3` が起動できない | システムの python3 が無い | `exec` の失敗 | シェルの終了コード（127）で終わる | 結果 JSON は無い | 同上 |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `handoff/<pid>.json` | ファイル | キャッシュのホーム | `pid`・`started`・`root`・`entry`・`version`・`plan`・`record`・`attempt`・`at` |
| `hold.json` | ファイル | 計画の記録 | `version`・`root`・`origin_root`・`origin_entry`・`origin_version`・`attempt`・`cause`・`failures`・`retry_at` |

時刻（`at`・`retry_at`）は壁時計の秒で持つ。プロセスをまたいで比べるためである。`keep_back.py` は、上限の値を `contracts/limits/parallel-run.keep.json` と `parallel-run.upgrade.json` から読む。値はコードに写さない。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `sync_failed` | `deps_missing` と uv の終了コード | 結果 JSON | `lanes keep`・`lanes run` では uv の出力 |
| `go_back` | 分類した理由・終了コード・`attempt` | `run.log` | 例外の文・uv の出力 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `process_started` | `lint.leader_start`・`account_registry.proc_start`・`procinfo` | `grep -rn "create_time\|lstart" src` | どれも psutil か層の中で、依存なしに読めない。新設 |
| `ndf_command` | 無し | `grep -rn "start.py" src` | 新設。残りの停止と祖先の探索が使う |
| `same_lock_fd` | `keep._is_lock_fd` | `keep.py` を読んだ | 移す |
| `write_private` | `signals.replace_json`・`keep.save_start` | 両方を読んだ | `signals` は `domains` なので読めない。`save_start` の形を関数にする |
| `handoff_path`・`read_handoff`・`read_hold`・`write_hold` | 無し | `grep -rn "handoff.json\|hold.json" src` | 新設（`records handoff` は引継ぎ文書で別のもの） |
| `retry_seconds` | `keep_decide._exited` の式 | `keep_decide.py` を読んだ | 式を移し、`_exited` もこれを呼ぶ |
| `next_hold` | 無し | `grep -rn "failures" src/ndf/progress/plan` | 新設。`save_hold` と `go_back` の 2 か所が呼ぶ（MVV の Value 11 の「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」） |
| `log_line` | `keep._runlog` | `keep.py` を読んだ | `_runlog` は見守りプロセスの接頭辞を持つ。値つきの行は新設 |
| `go_back`・`sync_failed`・`run_guarded`・`stop_sync_failed` | `start.emit_deps_missing`・`stop_deps_missing` | `bin/` を読んだ | 結果 JSON は今の関数で組む |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `process_started`・`ndf_command`・`same_lock_fd` | 自分の pid・本物の形の引数 | `/proc` が無い経路・`start.py` が末尾 | 無い pid・閉じた fd |
| `write_private`・`handoff_path`・`read_handoff`・`read_hold`・`write_hold`・`retry_seconds`・`log_line` | 往復 | 期限ちょうど・頭打ち | 壊れた JSON・書けない |
| `next_hold` | 同じバージョンの前の保留で `failures` が 1 増え、`attempt` と移行元を引き継ぐ | 無い・別のバージョンの前の保留で 1 から・`attempts - 1` から `attempts` になると `capped` で `retry_at` が無い | 壊れた前の保留（数でない `failures`）は無いものとして扱う |
| `go_back`・`run_guarded` | 読んだ `hold.json` を `next_hold` へ渡し、返った保留を `write_hold` で書く（回数の増え方の場合分けは `next_hold` の行だけで確かめる）。`go_back` → 移り直し（`arrive` が回数を引き継ぐ）→ `go_back` を `attempts` 回繰り返すと `capped` になり、N は打ち直さない。偽の `execv` へ同じ引数。`execv` の環境に M の `CLAUDE_PLUGIN_ROOT`・`UV_PROJECT_ENVIRONMENT`・`PYTHONPATH` と `NDF_CALLER_*` が無く、呼び出し元の値がある | ループに入った直後の例外・`NDF_CALLER_*` が無い環境（何も戻さない）・`run_guarded` の経路では `version_env.apply` の前の環境を渡す | 照合の外れ・`execv` の失敗 |
| `sync_failed` | `lanes keep`・`lanes run` で uv の出力が載らず、`deps_missing` と終了コードだけ。`lanes keep <計画> --lock-fd <fd>` で偽の `execv` を渡すと `go_back` へ進む（引数・uv の終了コード・理由を与え、uv も bash も起動しない） | ほかの引数は今の理由のまま | `--lock-fd` があっても照合が合わなければ分類と終了コードだけで終わる |
| `run`（`keep`）・`hold_lock` | ループの後に排他を閉じる | `cli.main` を通して `_Keeper.__init__` の `SQLAlchemyError` と `arrive` の例外を起こし、例外とその traceback が解放された後（`gc.collect()` の後）に、`--lock-fd` のディスクリプタが開いていて `same_lock_fd` の照合を通る。例外を保持したまま調べるテストにしない | `--lock-fd` が無い起動は今のまま閉じる |

## 耐久ワークフロー

満たす決定: 決定 1・4・8、受け入れ条件 2・8・9・13・15

分け方の理由: 宛先を選ぶ判断は `run_decide`（純粋）、送信と記録は `run_upgrade` に置く。`run.py` の耐久ステップの並びと戻り値は変えない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `entered` | `run_upgrade.py` | 新設 | `entered(where: Where, plan: str) -> None` | コマンドの開始の行 |
| `first_execution` | `run_upgrade.py` | 新設 | `first_execution(fn) -> fn` | 耐久ステップの本体が実際に動いた最初の 1 回に、再開の行を書くデコレータ。`run.py` の耐久ステップと、`run_assemble.py` の 4 つ（`assemble_release`・`give_up_assembly`・`settle_release`・`give_up_settlement`）に付ける |
| `failed_before_resume` | `run_upgrade.py` | 新設 | `failed_before_resume(where: Where, plan: str, exc: BaseException) -> None` | 再開の前の失敗の行 |
| `upgrade_targets` | `run_decide.py` | 新設 | `upgrade_targets(listed: Mapping, wrappers: Sequence[str], own: str, run: Mapping) -> list[tuple[str, str]]` | 合図を送る（名前, 起動の ID） |
| `signal_lanes` | `run_upgrade.py` | 新設 | `signal_lanes(spec: dict, view: PlanView, rows: dict, found: Probes) -> None` | 宛先を選んで 1 回で送り、失敗を数える |
| `observe` | `run.py` | 変更 | シグネチャと戻り値は今のまま | 戻る前に `signal_lanes` を呼ぶ |
| `_cmd_run` | `cli.py` | 変更 | シグネチャは今のまま | `version_env.apply`・`entered` の後に `advance` し、例外は `failed_before_resume` を通して上げる |
| `_cmd_keep` | `cli.py` | 変更 | シグネチャは今のまま | 最初に `version_env.apply(os.environ, identity.ROOT)` |

- `first_execution`
  - 事後条件: `functools.wraps` で名前を保ち、耐久ステップの名前と順序は変わらない
  - 副作用: `run.log` の再開の行。`shutil.which("ndf")` とそのバージョン
- `signal_lanes`
  - 事前条件: 耐久ステップ `observe` の中で呼ぶ
  - 副作用: `ndf relay upgrade` 1 回・`run.log`・計画のリクエスト

`first_execution` は `@durable.step` の内側に付ける。`run_assemble.py` の 4 つにも付けるのは、移行の後に記録に無い最初の耐久ステップが組み立てや承認の後のマージ（この不具合が起きた場面）になりうるためである。付けないと、決定 8 の時点に再開の行が出ず、そのステップで失敗すれば行が残らない。再生では本体が呼ばれないので、記録に無い最初の耐久ステップを DBOS の内部を読まずに判定できる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `entered`・`first_execution` | 行を書けない | 権限 | `log_line` | 警告して耐久ステップを続ける | 標準エラー | 不要 |
| `failed_before_resume` | 分類できない例外 | 想定外 | 例外の型 | `other` にする。例外はそのまま上げる | 今の終了コード | 見守りプロセスが起動し直す |
| `signal_lanes` | 一覧を読めない | `ndf relay ls` の失敗 | `found.wrappers()` が None | 送らない | 無し | 次の観測 |
| `signal_lanes` | コマンドや宛先の失敗 | 終了コード・`failed` | `launch.upgrade` | 宛先ごとに回数を数え、間隔を空ける | `run.log` に `signal_failed` | 上限で 1 回知らせて送らない |
| `signal_lanes` | 想定外の例外 | 不具合 | `signal_lanes` の中 | `observe` を失敗させず、分類の行を書く | `run.log` に `signal_failed` | 次の観測 |

`failed_before_resume` の分類は次のとおりである。

| 失敗 | 分類 |
| --- | --- |
| `durable.StoreInUse` | `lock_busy` |
| DBOS の起動までの例外 | `dbos_init_failed` |
| 起動の後から最初の耐久ステップまで | `recover_failed` |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `upgrade_targets` | 一覧に無い・動いていない | 送らない |
| `upgrade_targets` | `launched` が null（古いラッパー・読み込みの確認中） | 送らない |
| `upgrade_targets` | `launched` が自分のバージョン | 送らない |
| `upgrade_targets` | 残った合図の（`launch`, `to`, `run`）が（今の起動の ID, 自分, 自分のプロセス） | 送らない（`refused` を含む） |
| `upgrade_targets` | ほか | 送る |

計画の状態が中止のときと、最後の行が終わって止める対象のレーン（今の `_halts`）は、`signal_lanes` が `wrappers` から外す。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 宛先ごとの失敗（回数・次の時刻・知らせたか） | プロセス内の辞書。キーは（名前, 起動の ID） | `run_upgrade.py` | 空 |
| 再開の行を書いたか | プロセス内のフラグ | `run_upgrade.py` | 偽 |

### 並行と排他と、外部の状態の確かめ

合図の送信は `observe` の再実行で打ち直されうる。ラッパーに同じ組の合図が残っていれば宛先に入らないので、重ならない。

決定 3 の 5 の「外部の状態を読んでから打つ」は、実装で確かめる。`launch_lane`・組み立ての Pull Request の作成・承認の後のマージを、1 つずつ読む（設計書の「未確認のまま残ること」）。足りない耐久ステップが見つかったら、そのファイルを実装計画の対象に加える。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `entered`・`first_execution`・`failed_before_resume`・`signal_lanes` | 決定 8 の表の値 | `run.log` | コマンドの出力・例外の文 |
| `signal_lanes` | レーンと回数 | 計画のリクエスト（`upgrade_failed`） | 同上 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `entered`・`first_execution`・`failed_before_resume` | `run._log_recovery`・`durable.session` の `before` | `run.py`・`durable.py` を読んだ | `before` は DBOS の起動の前なので再開の行に使えない（決定 8）。行は `log_line` を使う |
| `upgrade_targets` | `run_decide._halts` に当たる判断 | `run.py` を読んだ | 対象が違うので新設 |
| `signal_lanes` | `run.probes` の `wrappers` | 同上 | 1 回の観測で一覧を読み回さないよう使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `entered`・`first_execution`・`failed_before_resume` | 再開の行が 1 回だけ・N の記録を再生して再開する | 再生だけで終わる実行は行が無い・記録に無い最初の耐久ステップが `run_assemble.py` の組み立てかマージでも行が出る | 分類ごとの例外 |
| `upgrade_targets` | 3 宛先 | 組が 1 つ違う | `launched` が null |
| `signal_lanes` | 呼び出し 1 回 | 宛先 0 件は打たない・上限の回数 | 1 宛先だけ失敗・例外 |
| `_cmd_keep`・`_cmd_run` | コマンドの開始時の処理の後の `os.environ` がそろう | 無し | `advance` の例外 |

## レーンの起動の口

満たす決定: 決定 4、受け入れ条件 13

分け方の理由: 進行が中継を呼ぶコマンドは、今の `spawn`・`stop` と同じく `launch.py` に置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `upgrade` | `lane/launch.py` | 新設 | `upgrade(to: str, targets: Sequence[tuple[str, str]], run: Any = None) -> dict[str, str]` | `ndf relay upgrade` を打ち、名前ごとの結果を返す |

- `upgrade`
  - 副作用: 外部コマンド（出力は捕まえ、記録しない）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `upgrade` | 打てない・結果を読めない | `OSError`・JSON でない | `_run`・`last_json` | すべての宛先を `failed` にする | 無し | 呼び手が試し直す |

コマンドの終了コードが 0 でなくても、`metrics.results` が読めればそれを使う。一部の宛先だけの失敗で `stopped` になるためである。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `upgrade` | `_entry`・`_run`・`last_json` | `launch.py` を読んだ | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `upgrade` | 引数の形 | 1 宛先 | 打てない・一部だけ失敗 |

## 中継のコマンド

満たす決定: 決定 4・6、受け入れ条件 11・13・14

分け方の理由: `cli.py` は引数の登録だけにする（今の `cli_context`・`cli_cache` と同じ形）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `parser` | `cli_upgrade.py` | 新設 | `parser(sub, help_text: str) -> None` | `upgrade --to <バージョン> <名前>=<起動の ID> …` |
| `check_target` | `cli_upgrade.py` | 新設 | `check_target(name: str, to: str, state_dir: Path, own: str) -> tuple[Mapping \| None, str]` | 書いてよければ合図の `run`、だめなら理由 |
| `run` | `cli_upgrade.py` | 新設 | `run(args: argparse.Namespace) -> int` | 宛先ごとに確かめて書き、`metrics.results` を返す |
| `_parser` | `cli.py` | 変更 | シグネチャは今のまま | `parser` を呼ぶ |

- `check_target`
  - 副作用: 登録簿・計画の DB・実行のロックを読む
- `run`
  - 副作用: `upgrade.json`

`check_target` は、次の順に確かめる。

1. ラッパーが動いている
2. `--to` が自分のバージョン
3. 登録簿の行に `plan` がある
4. 計画の形の番号が自分と同じ（`lane.format_check`）
5. 実行のロックの持ち主が同じホストで生きていて、その根のバージョンが `--to`

`plan` の無いラッパーは `precondition` にする。合図は送り手の耐久ワークフローに結び付ける（決定 4 の 4）ので、計画の外のラッパーには `run` を作れないためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `parser`・`run` | 宛先の形が違う | `=` が無い・名前や ID の形 | `NAME_RE`・`LAUNCH_ID_RE` | 何も書かない | `stopped`（`invalid`） | 直して打ち直す |
| `check_target` | 前提が合わない | 上の確かめ | 各確かめ | その宛先は `precondition` | `stopped`。ほかの宛先は書く | 打ち直せる |
| `check_target`・`run` | DB やファイルの失敗 | 接続・権限 | 例外 | その宛先は `failed` | `stopped`。例外の文は載せない | 打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `parser` | `cli_context.parser` | `cli.py` を読んだ | 同じ形で新設 |
| `check_target` | `registry.read_registry`・`identity.lock_held`・`command.prepare_checkout_store`・`lane.format_check`・`durable_locks.run_holder` | `cli.py`・`hub.py`・`progress/plan/cli.py` を読んだ | 使う |
| `run` | `result.result`・`result.stopped` | `cli.py` を読んだ | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `parser`・`check_target`・`run` | すべて `written` で `ok` | 一部だけ `precondition` | 設計書のテスト設計の 11・決定 6 の行・形の違い |

## シグナルファイル

満たす決定: 決定 4・6、不変条件 I3・I4

分け方の理由: `upgrade.json` は `ndf relay upgrade` とラッパーの 2 者が書くので、比べて書き換える口（`update_upgrade`）を分ける。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `write_upgrade` | `signals.py` | 新設 | `write_upgrade(directory: Path, data: Mapping, wait: float) -> bool` | 残っている合図を置き換える |
| `read_upgrade` | `signals.py` | 新設 | `read_upgrade(directory: Path) -> dict \| None` | 形の合う合図 |
| `update_upgrade` | `signals.py` | 新設 | `update_upgrade(directory: Path, seen: Mapping, new: Mapping \| None, wait: float) -> bool` | 中身が `seen` のままなら `new` にする（None は消す） |
| `write_loaded` | `signals.py` | 新設 | `write_loaded(directory: Path, launch: str, version: str) -> bool` | `loaded.json` |
| `read_loaded` | `signals.py` | 新設 | `read_loaded(directory: Path, launch: str) -> str \| None` | 今の起動の ID のときだけバージョン |

- `write_upgrade`・`update_upgrade`・`write_loaded`
  - 副作用: 中継の保存先のファイル

`signals.py` の冒頭のコメントにある、シグナルファイルの一覧の表（ファイル・書き手・中身）に `upgrade.json`・`loaded.json` を足す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `write_upgrade`・`update_upgrade` | ロックを取れない・書けない | 競合・権限 | `held`・`OSError` | 偽 | `write` は宛先が `failed`。`update` は次の見回りで読み直す | 打ち直せる |
| `read_upgrade` | 壊れている | 手で書いた | 形の確かめ | None（合図が無いとして扱う） | 無し | 次の `write_upgrade` が置き換える |
| `write_loaded` | 書けない | 権限 | `OSError` | 偽。hook は通す | ラッパーが `load_unconfirmed` | 不要 |
| `read_loaded` | 無い・別の起動 | 古い記録 | 起動の ID | None | 無し | 不要 |

壊れた `upgrade.json` で `SignalError` を上げないのは、バージョンの合図が読めないことを理由に会話を止めないためである。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `upgrade.json` | ファイル | ラッパーの保存先 | `to`・`launch`・`run`（`host`・`pid`・`started`）・`at`・`refused`・`failures`・`retry_at` |
| `loaded.json` | ファイル | ラッパーの保存先 | `launch`・`version` |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `ndf relay upgrade` とラッパーの書き換え・削除 | `upgrade.json` | `upgrade.json.lock` と中身の比べ | 新しい合図を、古い合図を読んだラッパーが消さない |

子を止めるロック（`STOP_LOCK`）を使わないのは、子を止めている間に送り手を待たせないためである。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `write_upgrade`・`read_upgrade`・`update_upgrade`・`write_loaded`・`read_loaded` | `held`・`replace_json`・`_read` | `signals.py` を読んだ | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `write_upgrade`・`read_upgrade`・`update_upgrade` | 往復と置き換え | 中身が変わっていれば書き換えない | 壊れた JSON |
| `write_loaded`・`read_loaded` | 往復 | 別の起動の ID | 書けない |

## 切り替えの判断

満たす決定: 決定 5・6、受け入れ条件 9・10・12・13、不変条件 I3

分け方の理由: 合図を受理するか（`judge_signal`）と、いま打つか（`_upgrade`）は材料が違うので分ける。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `judge_signal` | `switch_decide.py` | 新設 | `judge_signal(signal: Mapping, launch: str, launched: str \| None, own: str, run_alive: bool, now: float) -> str` | `drop`・`refuse`・`wait`・`ready` |
| `_upgrade` | `switch_decide.py` | 新設 | `_upgrade(state: SectionState) -> Step \| None` | 止めてよい時点と作業 0 件なら `upgrade` の手 |
| `decide` | `switch_decide.py` | 変更 | シグネチャは今のまま | 見回りでのアカウントの切り替え（利用上限の手前の切り替え）の手が出ていないときに、`_alive` が `active` を返すか、監視だけが残って止まったときの `wait_background`（`MONITOR_WAIT`）を返したら、`_upgrade` を呼ぶ |

今の `_alive` は、作業が 0 件で監視だけが残る子について、出力と入力が `relay.stall`（1,800 秒）止まると、`wait_background`（`MONITOR_WAIT`）を返す。`active` は返さない。`ndf lanes wait` などを監視として残して 30 分以上待っているレーンは、この分岐に当たる。そのため `decide` は、この分岐でも `_upgrade` を呼び、`upgrade` の手が返れば `wait_background` より先にそれを使う。監視の待ちを返すのは `_upgrade` が None を返したときだけである。作業が 1 件以上残る止まり（`found.count` がある）は今のまま `wait_background` で、`_upgrade` を呼ばない。

`SectionState` に `upgrade_to: Optional[str]` と `upgrade_safe: bool` を足す。`Step.kind` に `upgrade` を足す（`busy="zero"`）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_upgrade` | 作業の有無を確かめられない | 記録が無い | `background is None` | `wait_background` | 今の理由の文 | 次の見回り |
| `_upgrade` | 再起動ループに当たる | 短いセグメントの続き | `_spin_or` | `spin` | 今の 1 行 | 今と同じ |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `judge_signal` | 起動の ID が違う、または送り手が止まった | `drop` |
| `judge_signal` | `to` が `launched` と同じ | `drop` |
| `judge_signal` | `refused` がある | `wait`（記録し直さない） |
| `judge_signal` | `to` のメジャーが自分と違う | `refuse` |
| `judge_signal` | `retry_at` の前 | `wait` |
| `judge_signal` | ほか | `ready` |
| `_upgrade` | `upgrade_to` が無い | None |
| `_upgrade` | 止めてよい時点の前 | None（`active` のまま） |
| `_upgrade` | 作業が 1 件以上か不明 | `wait_background` |
| `_upgrade` | ほか | `upgrade` |

停止シグナルファイルは、今の `STOP_HELD` に `upgrade` を足して扱う。`LAUNCHES` にも足し、再起動ループの数え方はほかの起動し直しと同じにする。

最初の入力は「NDF を N から M へ上げて起動し直した。進めている工程の Skill は使う前に読み直す。中断したところから続ける」と監視の再開の文である。今の `MONITOR_RESUME` は「アカウントの切り替えで終了した」と書くので、理由の語だけを差し込む形にする。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `judge_signal` | `plugin_update.major_changed` | 読んだ | `version_env.same_major` を使う |
| `_upgrade` | `_guard`・`_wait_background`・`_spin_or` | `switch_decide.py` を読んだ | 後の 2 つを使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `judge_signal` | `ready` | `retry_at` ちょうど | 表の各行 |
| `_upgrade`・`decide` | 設計書のテスト設計の 9・10・12 の行 | 監視だけ残る・監視だけ残り `relay.stall` の秒を超えた子（`upgrade` になる）・アカウントの候補が無い | 質問・作業 1 件・引継ぎや再起動が先に当たる |

## ラッパーの起動し直し・同じ会話を続ける手・子を止める直前の照合

満たす決定: 決定 5・6・7、受け入れ条件 9・12・14、不変条件 I3・I4

分け方の理由: `Wrapper` の基底クラス `UpgradeSteps` に、合図の読み、起動し直し、N での継続、読み込みの確認を分ける。読み込みの確認は、画面の中継を止めないよう見回りのたびに 1 回ずつ見る。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_upgrade_state` | `wrapper_upgrade.py` | 新設 | `_upgrade_state(sec: Section, alive: bool, idle: float) -> tuple[str \| None, bool]` | 合図を `judge_signal` で扱い、`upgrade_to`・`upgrade_safe` を返す |
| `_on_upgrade` | `wrapper_upgrade.py` | 新設 | `_on_upgrade(step: Step, sec: Section) -> Ended \| None` | 決定 6 のラッパーの 5〜8 |
| `_restart_pinned` | `wrapper_upgrade.py` | 新設 | `_restart_pinned(step, sec, target: plugin_update.Target) -> Ended \| None` | 起動先を指定して `_relaunch` し、読み込みの確認の待ちを置く |
| `_fall_back` | `wrapper_upgrade.py` | 新設 | `_fall_back(step, sec, origin: plugin_update.Target, failure: LaunchFailure) -> Ended \| None` | N で起動し直し、合図を新しい起動の ID へ書き換える |
| `_check_loaded` | `wrapper_upgrade.py` | 新設 | `_check_loaded() -> Ended \| None` | `loaded.json`（N では `busy` も）を読み、成功か失敗を決める。M で失敗したら子を止めて `_fall_back` へ回す |
| `_hook_ready` | `wrapper_upgrade.py` | 新設 | `_hook_ready(root: Path) -> bool` | 起動先の根の hook の仮想環境（`env.venv_python(env.Ident.of(root))`）が実行できるか。無ければ `env.kick_prepare` を呼んで偽を返す |
| `_log_restart` | `wrapper_upgrade.py` | 新設 | `_log_restart(result: str, **values: object) -> None` | `version_restart` の行 |
| `managed_enabled` | `wrapper_upgrade.py` | 新設 | `managed_enabled(environ: Mapping[str, str]) -> bool` | 管理設定で `ndf@…` が有効か |
| `_relaunch` | `wrapper.py` | 変更 | `_relaunch(step, sec, choice, reason, handover_asked, target: plugin_update.Target \| None = None)` | `target` があれば導入の一覧を読み直さず、作業ディレクトリと停止の要求だけを確かめる |
| `_start` | `wrapper.py` | 変更 | シグネチャは今のまま | `Launch.plugin_dir` があれば `--plugin-dir` を足す |
| `_state` | `wrapper.py` | 変更 | シグネチャは今のまま | `_upgrade_state` の値を載せる |
| `_loop` | `wrapper.py` | 変更 | シグネチャは今のまま | 見回りで `_check_loaded` を呼ぶ |

- `_on_upgrade`
  - 事前条件: `decide` が `upgrade` を返した
  - 事後条件: 子を止めるのは、起動先と管理設定を確かめ、`_stop_if_clear` の照合が通った後だけ
  - 副作用: `claude plugin list`・子の停止と起動・`upgrade.json`・`log.jsonl`
- `_check_loaded`
  - 事後条件: 成功なら `launched` を書く。`Section.upgrading` の状態が `started` のときは、合図も消す
  - 副作用: 失敗では子を止める

`_stop_if_clear` の `allow` は、次の 3 つを合わせた関数にする。

- 作業 0 件（今の `_BUSY_ALLOW["zero"]`）
- 停止シグナルファイルが無い
- 合図の起動の ID が今の子のものである

詳細設計で決めた扱いは次のとおりである。

- `_on_upgrade` は、起動先を確かめた後、子を止める前に `_hook_ready` を呼ぶ。偽なら子を止めず、合図の `retry_at` を `parallel-run.upgrade` の間隔で書いて次の見回りへ回す。用意の失敗の記録（`env.failed_path`）があるときだけ失敗の回数を足す。hook の仮想環境が無い版の最初の起動では hook が `hooks/boot.py` として動き、`loaded.json` を書かないためである
- N の起動先は、今の子の `launched_root` とする。分からなければ起動し直さない（`launched` が null のラッパーには合図が送られない）
- 読み込みを確かめるまで `launched` は null にする。送り手は null の宛先へ送らないので、読み込みの確認の間に合図が重ならない
- 読み込みの確認の間は合図を読まない。起動の ID が変わっているので、読むと自分の合図を消してしまう
- 読み込みの確認の間に子が終わったら、期限を待たず `load_unconfirmed` と終了コードで失敗にする
- M の起動の `load_unconfirmed` は、子を止めた後に `_fall_back` で控えた N へ起動し直す。止まるのは N への起動で確かめられないときだけである
- 失敗で子が動いていれば `_stop_if_clear` で止める。質問があってロックの中の照合が通らなければ、次の見回りで止める

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_upgrade_state` | 送り手を確かめられない | `process_started` が None・別のホスト | `run` の比べ | `drop` | 無し | 次の観測で送り直される |
| `_upgrade_state` | 合図を書き換えられない | ロック・権限 | `update_upgrade` が偽 | この見回りは手を出さない | 無し | 次の見回り |
| `_on_upgrade` | 起動先を確かめられない・バージョンが違う | 一覧が読めない | `_confirm_plugin` | 子を止めず、回数と `retry_at` を書く | `log.jsonl` に `list_unreadable` | 上限で `refused` |
| `_on_upgrade` | 管理設定が別のバージョンに固定 | 組織の設定 | `managed_enabled` と一覧のバージョン | 子を止めず `refused` | `managed_pinned` | バージョンが変わった合図で再試行 |
| `_on_upgrade` | 止める直前の照合が外れた | 質問・作業・停止 | `_stop_if_clear` が `held` | 子も合図も残す | 無し | 次の見回り |
| `_on_upgrade` | 子が終わらない | 強制終了の失敗 | `alive` | 今の `CHILD_ALIVE` で止まる | 今の 1 行 | `ndf relay restart` |
| `_restart_pinned` | `start_failed` | `GateFailed`・`NotFound`・`OSError` | `LaunchFailure` | `_fall_back`。管理設定で固定されていれば止まる | 区分と終了コード | N で続く |
| `_restart_pinned` | `stopped`・`child_left` | 停止の要求・子の残り | 同上 | N を起動せず止まる | 区分 | 今と同じ |
| `_restart_pinned` | アカウントの用意の失敗 | 今の経路の失敗 | `_start` の `Ended` | N を起動せず止まる（N でも同じ失敗になる） | 今の文 | 今と同じ |
| `_fall_back` | N でも起動できない | N が消えた | `_start` の戻り | 止まる | `failed` と区分 | `ndf relay restart` |
| `_check_loaded` | M で期限切れ・バージョンが違う・子が終わった | hook が動かない | `read_loaded` | 子を止めて `_fall_back` で N へ起動し直す | `failed`（`load_unconfirmed`）の後に `fallback` | N で続く |
| `_check_loaded` | N で期限切れ・バージョンが違う・子が終わった | hook が動かない | `read_loaded`・`read_busy` | 子を止めて終わる | `failed`（`load_unconfirmed`） | `ndf relay restart` |
| `_hook_ready` | M の hook の仮想環境が無い | 依存が変わった版の最初の起動 | `venv_python` が実行できない | 子を止めず、用意を起動して次の見回りで確かめ直す。用意の失敗の記録があれば回数を足し、上限で `refused` | `log.jsonl` に `hook_env_missing` | 用意ができれば次の見回りで起動し直す |
| `_log_restart` | 書けない | 権限 | 今の `append_log` | 続ける | 無し | 不要 |
| `managed_enabled` | 設定を読めない・壊れている | 権限 | `OSError`・`ValueError` | 固定されているとして扱い、子を止めない | `refused`（`managed_pinned`） | 設定が直れば次の合図 |

読めない管理設定を固定として扱うのは、`--plugin-dir` が効くと確かめられないまま子を止めないためである。ファイルが無い場合は固定でない。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Launch.plugin_dir` | 項目 | `wrapper.py` | None |
| `Section.upgrading`（待つバージョン・期限・`started` か `fallback`・`from`・合図の写し） | 項目 | `wrapper.py` | None |
| `Wrapper.launched` | 属性（子が読み込んだバージョン） | `wrapper.py` | 起動先の確認のバージョン。読み込みの確認の間は None |

`_ACTIONS` に `"upgrade": UpgradeSteps._on_upgrade` を足す。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_log_restart` | 設計書の入出力の `version_restart` の項目と `loaded_by` | `log.jsonl` | 擬似端末の出力・例外の文 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_upgrade_state`・`_on_upgrade`・`_restart_pinned`・`_fall_back` | `_on_resume`・`_relaunch`・`_stop_if_clear`・`_confirm_plugin` | `wrapper.py`・`wrapper_stop.py`・`wrapper_update.py` を読んだ | 使う。`_on_resume` はアカウントの替えを持つので呼ばない |
| `_check_loaded` | `signals.read_busy`・`_first_payout` の期限の見方 | 読んだ | `read_busy` を使う |
| `_hook_ready` | `hooks/env.venv_python`・`kick_prepare`・`failed_path` | `domains/hooks/boot.py`・`env.py` を読んだ | 使う。boot の経路は標準ライブラリだけで Python 3.9 でも動く必要があり、`signals`（`identity` が 3.11 の `datetime.UTC` を使う）を読めないので、boot の経路で `loaded.json` を書く案は採らない |
| `_log_restart` | `Wrapper._log` | 読んだ | 使う |
| `managed_enabled` | `account_effective.MANAGED_FILES`・`MANAGED_DIR`・`REMOTE_SETTINGS`・`key_helper.listing` | `grep -rn "managed-settings" src` | 場所と列挙を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_upgrade_state`・`_on_upgrade` | 設計書のテスト設計の 9・12・13・14 の行 | 起動先を確かめてから子を止めるまでの間に質問が入る | 異常系の各行 |
| `_restart_pinned`・`_fall_back` | `--plugin-dir` と `PATH` | 回数が上限 | `LaunchFailure` の 3 区分 |
| `_check_loaded`・`_log_restart` | `loaded_json`・`session_start` | 期限ちょうど | 別の起動の記録・子の終了・M の `load_unconfirmed` で N へ起動し直す |
| `_hook_ready` | 仮想環境がある | 用意の途中 | 仮想環境が無い（子を止めない）・用意の失敗の記録がある |
| `managed_enabled` | 有効・無効 | ファイルが無い | 壊れた JSON |

## 起動の結果

満たす決定: 決定 6・8、受け入れ条件 6・14

分け方の理由: 呼び手が例外の型では区分できないので、`_spawn_target` で区分にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_spawn_target` | `wrapper_launch.py` | 変更 | シグネチャは今のまま | 起動先を指定した起動し直しでは、失敗を `LaunchFailure` で上げる |

`LaunchFailure` は `Halt` の下位の例外である。持つ項目は次の 3 つである。

| 項目 | 値 |
| --- | --- |
| `kind` | `stopped`・`child_left`・`start_failed` |
| `why` | `gate_failed`・`exe_missing`・`spawn_failed`・`child_left` |
| `exit_code` | 終了コード |

`Halt` の下位にするので、`_try` の後始末と `_start` の今の受け口を変えない。`_start` は受けた `LaunchFailure` を `self.launch_failure` に残し、`wrapper_upgrade` が読む。指定の有無は `self.pinned_launch` で持つ。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_spawn_target` | 指定した起動し直しの失敗 | 停止・子の残り・起動の失敗 | 今の `except` の各節 | `LaunchFailure`。`Ended.reason` は区分と終了コードだけから作る | 区分 | 呼び手が決める |
| `_spawn_target` | 指定の無い起動の失敗 | 同上 | 同上 | 今のまま | 今のまま | 今と同じ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_spawn_target` | 子を返す | 指定の有無で変換が違う | 例外の文の URL が理由に出ない |

## ラッパーの状態と一覧

満たす決定: 決定 4、受け入れ条件 13

分け方の理由: 送り手の重複の判定は最新の合図が必要なので、`listing` は `upgrade.json` を直接読む。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_write_state` | `wrapper.py` | 変更 | シグネチャは今のまま | `launched`・`launch`・`upgrade` を載せ、どれかが変われば書き直す |
| `listing` | `hub.py` | 変更 | シグネチャは今のまま | 同じ 3 項目を返す。動いていない行は null |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_write_state`・`listing` | 状態や合図を読めない | 起動の途中・壊れている | 今の `read_state`・`read_upgrade` | 項目を null にする | 一覧は出る | 次の読み |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_write_state`・`listing` | 3 項目が載る | 合図だけが変わった見回りで書き直す | 古い `wrapper.json`（項目が無い） |

## 読み込んだバージョンの記録

満たす決定: 決定 6

分け方の理由: SessionStart で今の起動へ書く guard が `relay-busy` にあり、書く条件（子の会話）が同じである。guard を増やすと SessionStart の読み込みが増える。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `check` | `relay_busy.py` | 変更 | シグネチャは今のまま | 子の会話の SessionStart で `loaded.json` も書く |

バージョンは、hook の環境の `CLAUDE_PLUGIN_ROOT` の `plugin.json` を `identity.version_of` で読む。`source` が `compact`・`clear` でも書く。`NDF_HOOK_OFF` で `relay-busy` を止めた環境では、作業の件数が不明になる。件数が不明なら `upgrade` の手が出ない。そのため、読み込みの確認の失敗は起きない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `check` | バージョンを読めない・書けない | 環境の欠け・権限 | None・`write_loaded` が偽 | 書かずに通す | 無し | ラッパーが期限で扱う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `check` | `loaded.json` と `busy` が書かれる | `compact`・子でない会話 | `CLAUDE_PLUGIN_ROOT` が無い |

## 合図の上限の設定

満たす決定: 決定 4・6

分け方の理由: 3 つの試し直し（合図の送信・レーンの起動し直し・M への試し直し）は同じ値を読む。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `seconds` | 設定値 | `parallel-run.upgrade.json` | 30 |
| `max_seconds` | 設定値 | 同上 | 600 |
| `attempts` | 設定値 | 同上 | 5 |
| `loaded_seconds` | 設定値 | 同上 | 90 |

値は詳細設計で決めた。`seconds` は観測の間隔（既定 60 秒）より短くし、最初の失敗は次の観測で試し直せるようにする。`max_seconds` は一時的な失敗が直ってから 10 分以内に試し直す値である。`attempts` は今の `parallel-run.keep` と同じにする。`loaded_seconds` は、長い会話の `--resume` で SessionStart が遅れても失敗にしないよう、hook の上限（6 秒）より大きく取る。実機の起動の時間は測っていないので、リリースの後の確認で見直す。

`read_by` には、実際に引くモジュール（`keep_upgrade`・`run_upgrade`・`wrapper_upgrade`）を書く。`ndf check` の規則 `limit-readers` が突き合わせる。

## 手順書

満たす決定: 決定 1・5・7

分け方の理由: 設計書の構成要素の表のとおり、2 つの見出しだけを直す。

- `parallel.md` の「この設計のバージョンへの入れ替え」: 手で起動し直さなくても、見守りプロセス・耐久ワークフロー・レーンがそろうことを書く
- `relay.md` の「プラグインの更新とラッパーのバージョン」: 計画のレーンは合図で `--resume` の起動し直しを受けることと、ラッパーのプロセス自身は入れ替わらないことを書く
