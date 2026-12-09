# 承認資料の確認: 確認の担当を Bash の無い Tool の組で専用の作業ディレクトリに閉じ込め、担当が変えたファイルだけで「直してよいファイルの外を変えた」として止まるようにする詳細設計（#5066）

構成と決定は [設計書](design.md) にある。この文書は、関数の置き場所・仕様・異常系・単体テストの観点を決める。手順の順序と条件は設計書の決定に従い、ここでは繰り返さない。

この文書の語を次のとおり決めておく。

- 承認資料は、承認ゲート（人が設計やリリースを承認する関門。設計の承認の前を「設計のゲート」、リリースの承認の前を「リリースのゲート」と呼ぶ）で人に見せる判断の材料の文書である。確認の担当は、保存先の下の作業用のファイルに書く
- 記録の置き場は、メインディレクトリの `.ndf/var/state/gate-worktrees/` である。担当の書ける場所（担当の作業ディレクトリと保存先）の外にある。所有の記録・ハッシュの記録・前の中身・読ませ直し用の抜き出しを置く
- 直してよい文書は、担当が確認の中で直してよい設計 PR の文書である。抜き出しは、前に読ませた版から変わった段落とその前後だけを切り出したファイルである。前の中身は、抜き出しの元にした、前に読ませた時点の文書である。読ませ直しは、担当が直した文書を 2 回目の読み手役に読ませることである
- 追いつかせるとは、コマンドを打った作業ディレクトリのブランチを、確認が push したコミットへ fast-forward することである
- cross 系は、cross-review と cross-refactoring（別の機能で、同じ worktree の部品 `core/converge/worktree.py` を使う）である
- 確認の担当（担当）は、`ndf document-rebuild gate` が `ndf worker run` で起動する Claude Code である。担当は自分の下で読み手役の AI を立てて文書を読ませる。この設計では、担当は Bash を持たない（設計書の決定 1）
- 本文の「保存先」は、gate に `--state-dir` で渡す状態のディレクトリである。関数の表の列「保存先」は、それとは別で、関数を置くファイルを指す

## モジュールマップ

```text
plugins/ndf/src/ndf/
├── core/
│   ├── worker.py               担当の起動のコマンド
│   ├── worker_busy.py *        実行中の印と終わり方の状態
│   └── converge/worktree.py    worktree の lock・所有の記録・回収
├── domains/docrebuild/
│   ├── gate.py                 確認の流れ
│   ├── gate_workspace.py *     保存先の排他・担当の作業ディレクトリ・保存先の入力の確かめ
│   ├── gate_publish.py *       コミット・送り先の確かめ・push
│   ├── gate_records.py *       手順 9 の記録の書き込み
│   ├── reader_launch.py *      読み手役を立てた時点のハッシュ（hook の入口と当てはめ）
│   ├── catchup.py *            追いつかせる条件
│   ├── drive.py                担当の起動の呼び出し
│   └── cli.py                  サブコマンド
└── progress/
    └── run_review_again.py *   設計のレビューへ戻す事象
```

依存の向き: `cli` → `gate`・`gate_workspace`・`catchup`・`reader_launch`。`gate` → `gate_workspace`・`gate_publish`・`gate_records`・`catchup`・`reader_launch`・`drive`。`docrebuild` に新設する 5 モジュール（`gate_workspace`・`gate_publish`・`gate_records`・`catchup`・`reader_launch`）は `gate` を実行時に取り込まない（`gate_records` は `gate` を型の注記にだけ使う）。`gate_workspace` → `core/converge/worktree` → `core/worker_busy`。`core/worker` → `core/worker_busy`。`progress/run`・`progress/gate/rechecking` → `progress/run_review_again` → `catchup`。

分け方の理由: 設計書は担当の作業ディレクトリなどを `gate.py` の中に置くとしている。しかし `gate.py`（868 行）に全部を足すと、行数の上限（1000 行）を超える。そこで、確認の流れと判定を `gate.py` に残し、Git とファイルの操作を役割ごとに分ける。`progress/run.py`（1000 行）と `core/worker.py`（989 行）も同じ理由で、足す処理を別のモジュールに置く。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/core/worker_busy.py` | 新設 | 担当の実行中の印と、終わり方の状態を持つ | `filelock` | `AlreadyBusy` | `busy`・`busy_state` |
| `plugins/ndf/src/ndf/core/worker.py` | 変更 | tools の権限で起動する引数（Tool の一覧・書ける場所・hook の設定）と実行中の印を引数で受ける | `worker_busy` ほか | `Handoff` | `_add_run`・`_cmd_run`・`delegate`・`_args_for` |
| `plugins/ndf/src/ndf/core/converge/worktree.py` | 変更 | 確認の worktree を、所有の記録と照らして作り、外し、回収する | `git`・`worker_busy`・`filelock` | `Holder`・`Owned` | `held_reason`・`parse_holder`・`write_owned`・`owned_records`・`add_owned`・`same_owner`・`remove_owned`・`drop_removed`・`reclaim` |
| `plugins/ndf/contracts/domains/locations.json` | 変更 | 所有の記録の置き場 `gate-worktrees` を足す | — | — | — |
| `plugins/ndf/src/ndf/domains/docrebuild/gate_workspace.py` | 新設 | 1 回の確認の排他・作業ディレクトリ・入力の確かめを持つ | `converge/worktree`・`worker_busy`・`places`・`drive` | `Workspace` | `state_lock`・`running_check`・`Workspace.ensure`・`Workspace.close`・`input_digests`・`changed_inputs` |
| `plugins/ndf/src/ndf/domains/docrebuild/gate_publish.py` | 新設 | 確かめた版をコミットし、送り先を確かめて送る | `git`・`github_pulls`・`drive` | `gate_publish` | `commit_fixed`・`check_destination`・`push_commit` |
| `plugins/ndf/src/ndf/domains/docrebuild/gate_records.py` | 新設 | 手順 9 の記録を書く | `reading` | `Final` | `write_records`（移す）・`write_pushed`・`put_file`（移す） |
| `plugins/ndf/src/ndf/domains/docrebuild/reader_launch.py` | 新設 | 読み手役を立てた時点の対象のハッシュを hook で記録し、担当の記録に当てはめる | `git`・`filelock`・`places` | `ReadTarget` | `write_targets`・`hook_settings`・`record_launch`・`fill_hashes` |
| `plugins/ndf/src/ndf/domains/docrebuild/catchup.py` | 新設 | 追いつかせる条件を作り、確かめて早送りする | `git` | `catchup` | `sync_of`・`catch_up` |
| `plugins/ndf/src/ndf/domains/docrebuild/gate.py` | 変更 | 確認の流れを組む | 上の新設モジュール | `Run`・`Plan` | 「確認の流れ」の各表 |
| `plugins/ndf/src/ndf/domains/docrebuild/drive.py` | 変更 | Tool の一覧・書ける場所・hook の設定・実行中の印を渡す | 変わらない | `drive` | `run_worker_at` |
| `plugins/ndf/src/ndf/domains/docrebuild/cli.py` | 変更 | `gate` を排他の内側で打ち、`sync` と `reader-launched` を持つ | `gate_workspace`・`catchup`・`reader_launch` | `cli` | `main`・`sync` サブコマンド・`reader-launched` サブコマンド |
| `plugins/ndf/src/ndf/domains/docrebuild/__init__.py` | 変更 | モジュールの一覧を直す | — | — | — |
| `plugins/ndf/src/ndf/domains/records/pull_view.py` | 変更 | PR の head のリポジトリを読む | 変わらない | `PullView` | — |
| `plugins/ndf/src/ndf/progress/run_review_again.py` | 新設 | 追いつかせられるときだけ、設計のレビューへ戻す事象を作る | `catchup`・`model`・`stages` | `run_review_again` | `step_event`・`review_again_drafts`（移す）・`blocked_catch_up` |
| `plugins/ndf/src/ndf/progress/run.py`・`progress/gate/rechecking.py` | 変更 | 戻す前に追いつかせる | `run_review_again` | — | `_run_step`・`_reread_direct` |
| `plugins/ndf/contracts/schemas/result.schema.json` と `schemas/io/` の `worker.args`・`document-rebuild.args`・`document-rebuild.result` | 変更 | 結果と引数の形を足す | — | — | — |
| `plugins/ndf/contracts/worker/document-rebuild-gate.md` | 変更 | 担当への指示を、結果ファイルを Write で書き、確かめの記録に `launch` を書く形にする。抜き出しを読ませた文書を直したら、2 回目の読み手役には起動指示に載った読ませ直し用の抜き出しを読ませると書く | — | — | — |
| `plugins/ndf/docs/contracts/commands.md`・Skill の手順書 2 つ・`docs/specifications/ndf-reading-check-before-approval-gate.md` | 変更 | 追いつかせる手順と新しい流れを書く | — | — | — |
| `plugins/ndf/tests/` の下のテスト | 変更・新設 | 設計書のテスト設計を確かめる | — | — | — |

## 保存先の排他

満たす決定: 決定 2

分け方の理由: 排他は結果ファイルを書き終えるまで持つので、取るのは `cli.main`、実体は `gate_workspace` に置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `state_lock` | `gate_workspace.py` | 新設 | `state_lock(state_dir: Path) -> Iterator[None]`（コンテキストマネージャー） | `<保存先>/gate.lock` を待たずに取り、抜けるときに放す |
| `running_check` | `gate_workspace.py` | 新設 | `running_check(repo: git.Git, store: Path, state_dir: Path) -> Optional[Running]` | この保存先の所有の記録のうち、実行中の印が空いていない（`busy_state` が `free` でない）最初の記録を、印の状態（`busy` か `abandoned`）と一緒に返す。`abandoned` の記録のうち、worktree が Git の登録にも無くディレクトリも無いものは、人が外し終えたとみなし、記録・印・状態のファイルを消して数えない |
| `main` | `cli.py` | 変更 | 変えない | `gate` のときは、`_act` と `--out` の書き込みを `state_lock` の内側で行う |

`state_lock` の副作用: 保存先のディレクトリと `gate.lock` を作る。`gate.lock` は消さない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `state_lock` | lock を取れない | 同じ保存先で別の確認が動いている | lock の取得 | `Precondition` を送出する | `main` は標準出力だけに `precondition`（終了コード 3）を返し、`--out` を書かない | 何も書かない。先の確認の後で打ち直す |
| `main` | 排他の中の失敗 | これまでと同じ | これまでと同じ | これまでと同じ | これまでと同じ | lock は抜けるときに放す |

`running_check` が記録を返したら、`drive_gate` は承認資料などを書く前に `precondition` で止まる。止まりの文と結果は、印の状態で分ける。

`Running` は、確認の ID・印の状態・worktree の場所・所有の記録の場所・状態のファイルの場所を持つ。

| 印の状態 | 止まりの文 | 結果に載せるもの | 人がすること |
| --- | --- | --- | --- |
| `busy` | 前の確認の担当がまだ動いている | 載せない | 担当が終わってから打ち直す |
| `abandoned` | 終わり方の分からない担当が残った（`ndf worker run` が強制で終わらされた）。文に所有の記録と状態のファイルの場所と、worktree を外す手順（`git worktree unlock <場所>` の後に `git worktree remove <場所>`）を書く | `outputs.kept_worktrees` に worktree の場所 | 残った Claude Code が無いかを確かめて止め、文の手順で worktree を外す。`git worktree remove` が未保存の変更で断ったら、変更を残すかを人が決める。記録と状態のファイルは、次の確認の `running_check` が消す |

`abandoned` の止まりで場所を返すのは、`drive_gate` の呼ぶ順で `running_check` が回収（`Workspace.ensure` の中の `reclaim`）より前にあるためである。回収は「登録にもディレクトリにも無ければ記録を消す」を持つが、`running_check` で止まる回はそこへ届かない。そのため、外し終えた記録の片付けを `running_check` 自身にも置き、人が worktree を外せば次の確認が進むようにする。

人が手順に従わず、ディレクトリだけを消すこともある。worktree は `git worktree add --lock` で作るので、ディレクトリを消しても Git の登録は lock つきで残り、`git worktree prune` でも消えない。登録が無いことだけを外し終えた条件にすると、この回は記録が消えず、同じ保存先の確認が止まり続ける。そこで `drop_removed` は、ディレクトリが無く、残った登録が `same_owner` でこの記録の確認のものと分かる場合も、外し終えたものとして扱う。その登録は、lock を外してから `git worktree remove <場所>` で、その 1 件だけを消す。ディレクトリが無くても `git worktree remove` は登録を消せる。ディレクトリはもう無いので、この片付けで担当や人の作業が失われることは無い。`git worktree prune` は使わない。prune は場所を指定できず、ディレクトリが見えない lock なしの登録をリポジトリの中からすべて消す。そのため、利用者が別に持つ worktree（外したドライブの上の worktree など）の登録と HEAD の参照まで消し、その worktree だけにあったコミットが gc で失われうるからである。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `state_lock` | `filelock`（依存に入っている） | `pyproject.toml` と `grep -rn "FileLock" src` | `FileLock` を使い、取り方だけを 1 つにまとめる |
| `running_check` | `owned_records`・`busy_state`・`drop_removed`（どれも新設） | この文書の下の仕様 | 3 つを組み合わせるだけである。外し済みの記録の片付けは、`reclaim` と同じ `drop_removed` を使い、別に書かない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `state_lock` | 抜けた後に取り直せる | 保存先がまだ無い | 先に取られていると `Precondition` |
| `running_check` | 記録が無ければ None | 別の保存先の記録は数えない。`abandoned` で worktree が登録にもディレクトリにも無い記録は、記録・印・状態のファイルを消して None | 印が取られていると状態 `busy` を返す。`abandoned` で worktree が残っていると状態 `abandoned` と worktree・記録・状態のファイルの場所を返し、`drive_gate` の結果の `outputs.kept_worktrees` に worktree が載る |
| `main` | `--out` に結果を書く | `sync` は排他を取らない | 取れない回は `--out` を作らない |

## 担当の作業ディレクトリ

満たす決定: 決定 1、決定 2、受け入れ条件 1、2、4

分け方の理由: 1 回の確認で使う worktree の場所と状態を 1 つのオブジェクトにまとめ、`gate.py` は作る・閉じるの 2 つだけを呼ぶ。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Workspace.ensure` | `gate_workspace.py` | 新設 | `ensure(self) -> Path` | 初回は回収の後に worktree を作る。2 回目以降は同じパスを返す |
| `Workspace.close` | `gate_workspace.py` | 新設 | `close(self) -> list[Path]` | 条件を満たせば外し、残した worktree（回収で残ったものを含む）を返す |

`Workspace` は `repo`・`store`・`state_dir`・`check`・`pr`・`head` を持つ。場所は `<保存先>/worktree-<確認の ID>` で、作る前に決まる。

`Workspace.ensure` の副作用: 所有の記録を書き、worktree を作る。`Workspace.close` の副作用: worktree の lock（`git worktree add --lock` で掛けたもの）を外し、worktree・実行中の印と状態のファイル・ハッシュの記録・所有の記録を消す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `Workspace.ensure` | worktree を作れない | 同じ場所に何かがある、Git の失敗 | `add_owned` | `Precondition` を送出する。何も消さない | `precondition`、終了コード 3 | `creating` の記録は次の回収が片付ける |
| `Workspace.close` | 外せない | 未保存のファイル、HEAD の違い、担当が動いている | `remove_owned` | 送出せず、残した場所を返す | 結果の `outputs.kept_worktrees` | worktree と lock を残す。人が中を見て消す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Workspace.ensure` | `release/workspace.py`・`crossrefactor/workspace.py`、`lock_review_worktree` | 各モジュールを読んだ | どれも作った後に lock するか lock しない。作成と lock を 1 回のコマンドで行う形は無い |
| `Workspace.close` | `converge/worktree.release` | `core/converge/worktree.py` を読んだ | cross 系の持ち主の照らし方で、無視されるファイルと HEAD を確かめないので使えない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Workspace.ensure` | detached で lock の付いた worktree ができる | 2 回呼んでも 1 つ | 場所が使われていると消さずに `Precondition` |
| `Workspace.close` | 変更が無ければ消える | 作っていない回は何もしない | 無視されるファイルがあると残る |

## worktree の lock と回収

満たす決定: 決定 2

分け方の理由: lock の理由の形は cross 系の作業と同じ部品を使うので、同じモジュールに置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `held_reason` | `converge/worktree.py` | 変更 | `held_reason(tool: str, pr: int, host: Optional[str] = None, at: Optional[str] = None, check: Optional[str] = None) -> str` | `check` があれば理由の末尾に `id=` を足す |
| `parse_holder` | `converge/worktree.py` | 変更 | 変えない | `id=` のある理由とない理由の両方を読み、`Holder.check` に入れる |
| `write_owned` | `converge/worktree.py` | 新設 | `write_owned(store: Path, owned: Owned) -> None` | `<確認の ID>.json` を置き換えで書く |
| `owned_records` | `converge/worktree.py` | 新設 | `owned_records(store: Path, host: str) -> list[Owned]` | このホストの記録を読む |
| `add_owned` | `converge/worktree.py` | 新設 | `add_owned(repo: git.Git, store: Path, owned: Owned, reason: str) -> Owned` | `creating` を書き、hook を動かさずに lock つきで作り、`created` にする |
| `same_owner` | `converge/worktree.py` | 新設 | `same_owner(owned: Owned, block: Mapping[str, str]) -> bool` | Git の登録 1 件が、記録と同じ確認のものかを判定する |
| `remove_owned` | `converge/worktree.py` | 新設 | `remove_owned(repo: git.Git, store: Path, owned: Owned) -> Optional[str]` | 外してよい条件を確かめて外す。外せなければ理由を返す |
| `drop_removed` | `converge/worktree.py` | 新設 | `drop_removed(repo: git.Git, store: Path, owned: Owned) -> bool` | worktree のディレクトリが無く、Git の登録も無いか、残った登録が `same_owner` で記録と同じ確認のものなら、外し終えたとみなす。残った登録は `git worktree unlock <場所>` の後に `git worktree remove <場所>` で、その 1 件だけを消す（`git worktree prune` は使わない）。その後、記録・印・状態のファイルを消して真を返す。ほかは何も変えずに偽を返す。`reclaim` と `running_check` の両方が呼ぶ |
| `reclaim` | `converge/worktree.py` | 新設 | `reclaim(repo: git.Git, store: Path, host: str, own_state_dir: Path) -> list[Path]` | 回収の lock を取り、終わった回の worktree と記録を片付け、残した場所を返す。ほかの保存先の記録は、その保存先の `gate.lock` を取れたときだけ扱う |

事後条件: `remove_owned` は `--force` を使わない。理由を返すときは worktree・lock・記録のどれも変えない。

副作用: `write_owned`・`add_owned`・`remove_owned`・`reclaim` は、記録の置き場と Git の worktree の登録を変える。

### 内部のデータと定数

`Owned` は、ホスト・確認の ID・worktree の場所・保存先・元の head・状態（`creating`・`created`・`unlocking`）・push を確かめたコミットを持つ。置き場は `places.resolve("gate-worktrees", cwd)`（メインディレクトリの `.ndf/var/state/gate-worktrees`。追跡せず、持ち主だけが読める）である。lock の Tool の名前は `document-rebuild-gate` にする。状態は、worktree を作る前に `creating`、作れたら `created` を書く。`unlocking` は、`remove_owned` が worktree の lock を外す直前に書く。lock を外してから削除を終えるまでに落ちた回の worktree を、回収が `same_owner` で同じ確認のものと見分けるためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `write_owned` | 書けない | 権限・容量 | 書き込み | `OSError` を送出する | `precondition`、終了コード 3 | worktree を作る前なら何も残らない |
| `add_owned` | 作れない | Git の失敗 | `git worktree add` | `GitError` を送出する | 呼び手が `precondition` にする | 次の回収が記録を片付ける |
| `remove_owned` | 外せない | 条件を満たさない、Git の失敗 | 各確かめ | 理由を返す | `outputs.kept_worktrees` | 条件がそろえば次の回収が外す |
| `reclaim` | 回収の lock を取れない | 別の確認が回収中 | lock の取得 | 回収を飛ばす | 出力は変わらない | 次の回が回収する |
| `reclaim` | 記録が読めない | 壊れた JSON | `owned_records` | その記録を飛ばし、ログに残す | 出力は変わらない | 記録は残す |

### 分岐の条件と結果

`reclaim` は記録ごとに、上から順に見る。

確認の側は、worktree を作ってから `ndf worker run` が印を取るまでと、担当が終わった後の確かめとコミットの間、実行中の印を持たない。その間も確認は自分の保存先の `gate.lock` を持ち続けるので、回収はまずその lock で、動いている確認の worktree を見分ける。

| 条件 | 結果 |
| --- | --- |
| 記録の保存先がこの回の保存先でなく、その保存先の `gate.lock` を待たずに取れない | 触らない（その保存先で確認が動いている） |
| 実行中の印が `busy` | 触らない |
| ディレクトリが無く、登録も無いか、残った登録が同じ確認のもの | 残った登録をその 1 件だけ `git worktree remove <場所>` で消し、記録と印・状態のファイルを消す（`drop_removed`） |
| 実行中の印が `abandoned` | worktree には触らず、場所を返す（担当の Claude Code が残っているかもしれないので人へ戻す） |
| `same_owner` が偽 | worktree には触らず、場所を返す |
| 偽でなく、`remove_owned` が理由を返す | 残して、場所を返す |
| ほか | 外す |

この回の保存先の記録は、この回が `gate.lock` を既に持っているので、取り直さずに扱う（`own_state_dir` で見分ける）。ほかの保存先の `gate.lock` は、その記録を扱う間だけ持ち、扱い終えたら放す。その間にその保存先で確認を始めると、`state_lock` が取れずに `precondition` で止まる。

cross 系の `sweep_orphans` は記録の置き場を読まないので、2 つの回収は互いの worktree に当たらない。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `write_owned`・`owned_records` | `files.write_json`、保存先の表 `places` | `grep -rn "def write_json" src` | 書き込みと場所の解決はこの 2 つを使う |
| `add_owned` | `lock_review_worktree` | `core/converge/worktree.py` を読んだ | 作成済みの worktree へ後から lock する関数で、作成と同時には掛けられない |
| `same_owner` | `holder_of`・`parse_holder` | 同上 | 理由の読み取りは `parse_holder` を使う |
| `remove_owned` | `release` | 同上 | 条件が違う。上の「担当の作業ディレクトリ」と同じ |
| `reclaim` | `orphans`・`sweep_orphans` | 同上 | プロセスの有無で lock の持ち主を見る回収で、所有の記録と実行中の印を読まない。登録の読み方（`_blocks`）は使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `held_reason`・`parse_holder` | `id=` が往復する | `id=` の無い既存の理由が読める | — |
| `write_owned`・`owned_records` | 書いた記録が読める | 別のホストは返さない | 壊れた記録を飛ばす |
| `add_owned` | 記録が `created` になる | 作る前に `creating` がある | 作れないと `GitError` |
| `drop_removed` | 登録もディレクトリも無い記録と、印・状態のファイルが消える | ディレクトリだけを消し、lock つきの登録が残った回は、登録・記録・印・状態のファイルが消える | ディレクトリが残る回と、残った登録が別の確認のもの（`id=` が違う）の回は偽で何も消さない。ディレクトリが見えない lock なしの別の登録（利用者の worktree に見立てる）は、どの回でも消えない |
| `same_owner` | `id=` が一致 | `unlocking` で HEAD が一致し lock が無い | 場所だけの一致は偽 |
| `remove_owned` | 記録と印が消える | push 済みのコミットが HEAD | 追跡しないファイル・無視されるファイル・別の HEAD で残る |
| `reclaim` | 別の保存先の回の残りを外す | 外し済みの記録を消す | 回収の lock が取られていれば飛ばす。記録の保存先の `gate.lock` が取られていれば、印が空いていて変更が無くてもその記録を飛ばす。印が `abandoned` なら外さずに場所を返す |

## 担当の起動

満たす決定: 決定 1、決定 2、受け入れ条件 3

分け方の理由: Tool の組で起動する引数と実行中の印は、確認に限らない起動の性質なので、`ndf worker run` の側に置く。Tool の組の値（`Read,Grep,Glob,Write,Edit,Agent`）は gate の定数 1 か所に置き、`ndf worker run` は渡された値をそのまま使う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `busy` | `worker_busy.py` | 新設 | `busy(path: Path) -> Iterator[None]`（コンテキストマネージャー） | 印の lock を待たずに取り、状態のファイルに `running` を書く。抜けるときは例外でも `done` を書いてから lock を放す |
| `busy_state` | `worker_busy.py` | 新設 | `busy_state(path: Path) -> str` | lock を待たずに取れなければ `busy`。取れて状態が `running` なら `abandoned`。ほか（状態が `done`、ファイルが無い）は `free`。試しに取った lock はすぐ放す |
| `run_worker_at` | `drive.py` | 変更 | `run_worker_at(state_dir: Path, cwd: Path, kind: str, prompt: str, runner: Runner, launch: Optional[Confined] = None) -> tuple[dict[str, Any], Path]` | `launch` があれば `--tools`・`--add-dir`・`--hook-settings`・`--busy-lock` を渡す |
| `_add_run` | `worker.py` | 変更 | 変えない | `--tools`・`--add-dir`（複数可）・`--hook-settings`・`--busy-lock` を足す |
| `_args_for` | `worker.py` | 変更 | `_args_for(system, root, cwd, grant=None, confined: Optional[Confined] = None) -> claude.PluginArgs` | `confined` があれば `claude.ClaudeCall(system, Permission.TOOLS, tools=..., readable=...)` で引数を作り、`--settings <hook の設定>` を足す |
| `delegate` | `worker.py` | 変更 | 変えない | `handoff.confined` があれば `launch_settings.prepared` を呼ばずに `_args_for` へ渡す。無ければこれまでどおり |
| `_cmd_run` | `worker.py` | 変更 | 変えない | `--busy-lock` があれば、`_deliver` を `busy` の内側で呼ぶ |

`Confined` は、Tool の一覧・書ける場所として足すディレクトリの並び（保存先と、読ませ直し用の抜き出しの置き場所の `<確認の ID>.reread/`）・hook の設定のファイル・実行中の印のファイルを持つ（`drive.py` に置き、`worker.py` は引数から同じ形を作る）。`Handoff` に `confined: Optional[Confined]` を足す。引数を渡さない呼び出しは、これまでと同じに full の起動で、起動の設定を読む。

`claude.permission_args` は変えない。読ませ直し用の抜き出しの置き場所は、保存先と同じく `readable` に並べて `--add-dir` で渡す。`--allowed-tools` の `Read(//<場所>/**)` だけで読ませる形は採らない。確定仕様（[cross-review-participants-and-seats.md](../../docs/specifications/cross-review-participants-and-seats.md) の「読み取りの境界」）のとおり、`--restricted` の起動は範囲の外の読み取りを許可の規則によらず断るからである。置き場所は担当も書けるので、書き換えは `fill_hashes` の照らし合わせで止める。tools の権限で `readable` を渡すと、`--tools`・`--allowed-tools`・`--restricted`・`--add-dir`・`--permission-mode dontAsk` が出る（[claude.py](../../plugins/ndf/src/ndf/adapters/claude.py) の `permission_args`）。`--settings` は `permission_args` の外で、`_args_for` が足す。

`busy` の副作用: 印のファイルと、その隣の状態のファイル（`<確認の ID>.busy-state`）を作る。状態のファイルを印と分けるのは、`filelock` が lock のファイルを開くときに中身を切り詰めるためである。

この設計では、担当は Bash を持たず、MCP も読まない（`claude.minimal_args` の `--strict-mcp-config`）。担当が書くのは Claude Code のプロセスの Write と Edit だけなので、`ndf worker run` は Claude Code が終わった時点で `done` を書く。子孫のプロセスは待たない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `busy` | lock を取れない | 同じ印の担当が動いている | lock の取得 | `AlreadyBusy` を送出し、`worker` の入口が `precondition` にする | `precondition`、終了コード 3 | Claude Code を起動しない |
| `busy` | `ndf worker run` が強制で終わらされた | 人や OS が止めた | 次に `busy_state` を呼んだ側 | 状態が `running` のまま残る | 同じ保存先の次の確認は `running_check` で `precondition`（終わり方の分からない担当が残った）。記録と状態のファイルの場所を文に書き、`outputs.kept_worktrees` に worktree を載せる | 人が残った Claude Code を止め、止まりの文の手順で worktree を外す。記録と状態のファイルは、次の確認の `running_check` が消す |
| `_args_for` | 起動の引数を作れない | Tool の一覧が空 | `permission_args` の `ValueError` | `precondition` にする | `precondition`、終了コード 3 | 起動しない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `busy`・`busy_state` | `filelock`、`gate_workspace.state_lock` | `grep -rn "FileLock" src` | `FileLock` を使う。`state_lock` は確認の側のモジュールにあり、`core` からは使えない |
| `_args_for` の tools の権限 | `claude.permission_args`・`claude.minimal_args`、`core/converge/participants.py` の `READ_TOOLS`・`readable` | `adapters/claude.py`・`participants.py` を読んだ | 引数はこの 2 つで作れる。cross-review の読み手が同じ組み合わせ（tools の権限と `readable`）を使っている |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `busy`・`busy_state` | 抜けると状態が `done` になり `free` | 例外で抜けても `done`。状態のファイルが無ければ `free` | 取られていると `AlreadyBusy` と `busy`。lock が空いて状態が `running`（強制で終わらされたのに見立てる）なら `abandoned` |
| `_args_for`・`delegate` | `confined` があると、引数に `--tools Read,Grep,Glob,Write,Edit,Agent`・`--add-dir <保存先>`・`--permission-mode dontAsk`・`--settings <hook の設定>` が出て、Bash が出ない。読ませ直し用の抜き出しの置き場所は `<確認の ID>.reread/` だけが `--add-dir` に出て、`<確認の ID>.old/` と記録の置き場の全体は出ない。gate が担当を起動する時点で、`<確認の ID>.reread/` のディレクトリがある（`write_targets` が作る） | `.ndf/launch.json` に工程の指定があっても、`confined` のある起動は `launch_settings.prepared` を呼ばない（呼ぶと落ちる偽物で確かめる） | Tool の一覧が空で `precondition` |
| `run_worker_at`・`_cmd_run` | 引数が `ndf worker run` の argv に渡る | 引数が無ければこれまでの argv | — |

## 読み手役を立てた時点のハッシュ

満たす決定: 決定 1、受け入れ条件 3

分け方の理由: hook の入口（`ndf document-rebuild reader-launched`）と gate の当てはめが同じ記録の形を読み書きするので、1 つのモジュールに置く。`gate.py` を取り込まない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `write_targets` | `reader_launch.py` | 新設 | `write_targets(store: Path, check: str, cwd: Path, width: int, targets: Sequence[ReadTarget]) -> Path` | 対象ごとの `ReadTarget` と、担当の作業ディレクトリ・リポジトリの blob の id の桁数（`width`）を `<確認の ID>.targets.json` に置き換えで書く。抜き出しを読ませる直してよい文書の前の中身（`Read.old`）を `<確認の ID>.old/<文書のパス>` に書く。`<確認の ID>.reread/` を空のディレクトリとして作る。担当の起動の `--add-dir` に渡す場所を、起動の時点で必ずあるようにするためである。中身は hook が最初の Agent の呼び出しで書く |
| `hook_settings` | `reader_launch.py` | 新設 | `hook_settings(store: Path, check: str) -> Path` | PreToolUse（`matcher` は `Agent`）の hook で `ndf document-rebuild reader-launched --store <置き場> --check <確認の ID>` を打つ設定を、`<確認の ID>.hooks.json` に書く。`ndf` は絶対パス（`identity.entrypoint`）で書く |
| `record_launch` | `reader_launch.py` | 新設 | `record_launch(store: Path, check: str) -> int` | `<確認の ID>.reads.jsonl` の lock を取り、行の数 + 1 を番号として、`targets.json` の対象ごとのハッシュを 1 行足す。種類ごとの求め方は下の表のとおりで、`git hash-object --stdin-paths` は 1 行につき 1 回だけ打つ。抜き出しを読ませる直してよい文書は、読ませ直し用の抜き出しを今の中身から作り直して書いた後に、最初の抜き出しの id（`part`）と読ませ直し用の抜き出しの id（`reread`）の両方を書く。番号を返す |
| `fill_hashes` | `reader_launch.py` | 新設 | `fill_hashes(store: Path, check: str, report: Mapping[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]]]` | 担当の記録の各確かめの `launch` の番号の行から、その対象のハッシュを `hash` に入れた記録と、番号の行が無い確かめの欠けを返す。行に `part` と `reread` の両方がある対象は、1 回目の確かめに `part`、2 回目に `reread` を入れる。あわせて、読ませ直し用の抜き出しのファイルごとに、今の中身の id を最後の行の `reread` と照らし、違うか消えていれば「直してよいファイルの外を変えた」の欠けを返す |
| `reader-launched` サブコマンド | `cli.py` | 新設 | `ndf document-rebuild reader-launched --store <置き場> --check <確認の ID>` | 標準入力（hook の入力）を読み捨て、`record_launch` を呼ぶ。hook の決まりに合わせ、許可を返さず終了コード 0 で終える |

`verify_worker` は、`fill_hashes` が返した記録で、これまでの `_as_whole` と `_target_gap` を行う。`fill_hashes` の欠けは `_target_gap` の欠けに足す。

`ReadTarget` は、対象の名前・読ませるファイル・ハッシュの種類・質問のキー（種類が `key` のときだけ）・読ませ直しの情報（抜き出しを読ませる直してよい文書のときだけ。担当の作業ディレクトリの文書・前の中身のファイル・読ませ直し用の抜き出しの置き場所）を持つ。前の中身と読ませ直し用の抜き出しは、記録の置き場の別のディレクトリに置く。同じパスに書くと、最初の hook が前の中身を抜き出しで上書きし、以後の抜き出しが文書の全体に近くなるからである。

- 前の中身（`Read.old`）: gate が担当を起動する前に、記録の置き場の `<確認の ID>.old/<文書のパス>` に書く。hook は読むだけで、書き換えない
- 読ませ直し用の抜き出し: gate が担当を起動する前に、`write_targets` が `<確認の ID>.reread/` を空のディレクトリとして作る。中身は、hook が Agent の呼び出しごとに `<確認の ID>.reread/<文書のパス>` に書く
- 担当の起動の `--add-dir` に足すのは `.reread/` だけで、`.old/` は足さない。`.old/` は担当の書ける場所の外にあり、担当は読むことも書くこともできない。`.reread/` は担当も書けるので、hook が最後に書いた中身との照らし合わせ（`fill_hashes`）で書き換えを止める

読ませるファイルは、`plan_reads` が決めた起動指示のパス（文書の全体なら担当の作業ディレクトリのファイル、抜き出しなら保存先の抜き出し、承認資料なら作業用のファイル、質問の文なら一覧）と同じにする。

ハッシュの種類は 4 つで、今の照合（`gate.current_hash` と `gate._as_whole`）が比べる値と同じにする。

| 種類 | 対象 | 求め方 | 照合する相手 |
| --- | --- | --- | --- |
| `blob` | 文書の全体 | 担当の作業ディレクトリで `git hash-object --stdin-paths` | `current_hash` の文書の blob |
| `part` | 文書の抜き出し | 抜き出しのバイト列から `mvv.blob_id(raw, width)`（Git を起動しない。`_plan_doc` が `Read.part_blob` を求めるのと同じ関数） | `_as_whole` が全体の blob へ読み替える |
| `reread` | 直してよい文書の読ませ直し用の抜き出し | 担当の作業ディレクトリの文書をバイト列で読み `utf-8`・`replace` で文字列にし（`_as_whole` と同じ読み方）、前の中身と合わせて `gate_decide.changed_part` で抜き出しを作り、置き場所へ書いてから、その文字列の `mvv.blob_id(part.encode("utf-8"), width)` を求める | `_as_whole` が今の blob へ読み替える。`_as_whole` は確かめの時点の文書から `changed_part(Read.old, 今の中身)` の id を作り直して今の blob に対応させるので、hook が同じ `Read.old` と同じ関数で作った id は、最後の読み手役の後に文書が変わっていなければ一致する |
| `sha256` | 承認資料 | `gate._file_text` と同じく `read_text(encoding="utf-8")` で読み（CRLF は `\n` にそろう）、その文字列を `reading.sha256` に渡す。バイト列の SHA-256（`_digest`）は使わない | `current_hash` の承認資料の SHA-256 |
| `key` | 質問の文 | `targets.json` の質問のキー（`plan.key`）を写す。ファイルは読まない | `current_hash` の質問のキー |

読ませ直し用の抜き出しを hook が作るのは、担当が Bash を持たず、保存先の最初の抜き出しは守る入力なので書き換えられないからである。2 回目も変わった段落とその前後だけを読ませ、読み手役の入力のトークンをこれまでと同じにする（設計書の決定 1 の「直した文書の読ませ直し」）。記録の置き場に置くのは、保存先に置くと、hook が書いた後に担当が書き換えて読み手役に読ませられ、記録した id と読み手役が読んだ中身が食い違っても、どの確かめにも現れないからである。担当への指示（`contracts/worker/document-rebuild-gate.md`）に、抜き出しを読ませた文書を直したら、2 回目の読み手役には起動指示に載った読ませ直し用の抜き出しを読ませると書く。hook はどの Agent の呼び出しでも作り直すので、作り直しの費用は、Agent の呼び出しごとに、抜き出しを読ませる直してよい文書 1 件につきファイルの読み書き 1 回と段落の比べ 1 回である（Git は起動しない）。

副作用: `write_targets`・`hook_settings` は記録の置き場にファイルを書く。`write_targets` は前の中身を `<確認の ID>.old/` の下に書く。`record_launch` は `reads.jsonl` に 1 行足し、読ませ直し用の抜き出しを記録の置き場の `<確認の ID>.reread/` の下に書く（`.old/` は読むだけ）。`.reread/` を除き、どれも担当が書ける場所（担当の作業ディレクトリ・保存先・`.reread/`）の外にあるので、担当は書き換えられない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `write_targets`・`hook_settings` | 書けない | 権限・容量 | 書き込み | `OSError` を送出する | `precondition`、終了コード 3 | 担当を起動しない |
| `record_launch` | 対象を読めない | 担当が対象を消した | ファイルの読み取り | その対象のハッシュを null にして行を書く | 出力は変わらない。gate はその確かめを欠けにする | — |
| `record_launch` | 行を書けない | 権限・容量 | 書き込み | 終了コード 0 で終え、標準エラーに理由を書く（読み手役の起動を止めない） | 出力は変わらない。gate はその番号の行が無いので欠けにする | 打ち直す |
| `fill_hashes` | 番号の行が無い | 担当が番号を誤った、hook が動かなかった | 行の照らし合わせ | 欠け（読み手役を立てた記録が無い）にする | `incomplete`、終了コード 6 | 打ち直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `hook_settings` | `domains/hooks/registration.py`（中継の子へ `--settings` で渡す起床の hook） | 読んだ | `--settings` で hook を渡す前例。hook の入口を絶対パスで書く理由（プラグインの根の環境変数が渡らない）も同じである。設定の形は Claude Code の hook の設定で、関数は確認のものとして別に置く |
| `record_launch` | `gate.current_hash`・`gate._file_text`・`gate._as_whole`、`reading.sha256`、`mvv.blob_id`、`gate_decide.changed_part` | `gate.py`・`records/mvv.py`・`records/reading.py`・`gate_decide.py` を読んだ | 種類ごとの計算は照合する側と同じ規則にする。`gate.py` を取り込まないため、承認資料は `read_text(encoding="utf-8")` の文字列を `reading.sha256` に渡し、文書の全体の blob は `git hash-object --stdin-paths` でまとめて求め、抜き出しは `mvv.blob_id` で求め、読ませ直し用の抜き出しは `changed_part` で作る |
| `fill_hashes` | `gate._as_whole` | 同上 | 抜き出しのハッシュから全体のハッシュへの読み替えは、これまでどおり `_as_whole` が行う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `write_targets`・`hook_settings` | 書いた設定の hook が `Agent` にだけ当たり、`ndf` の絶対パスを打つ。`write_targets` の後に `<確認の ID>.reread/` が空のディレクトリとしてある | 対象が 1 つ | — |
| `record_launch` | 2 回呼ぶと番号 1・2 の行ができ、間に文書を書き換えると 2 行目のハッシュが変わる。文書の全体は `git hash-object` の値、抜き出しは `mvv.blob_id` の値、承認資料は SHA-256、質問の文は `targets.json` の質問のキーになる | 同時に 2 回呼んでも番号が重ならない（別の `FileLock` で順を作る）。抜き出しを読ませる直してよい文書は `part` と `reread` の両方が入り、読ませ直し用の抜き出しが今の中身の変わった段落とその前後だけになる | 対象のファイルが無いとハッシュが null |
| `record_launch`（承認資料） | CRLF を含む承認資料（PR の本文を Web 画面で編集したのに見立てる）で、hook の値が `current_hash` と同じになり、1 回目の確かめが通る | 改行が LF だけの承認資料 | — |
| `fill_hashes` | `launch` の番号の行のハッシュが `hash` に入る | 抜き出しを読ませた対象の 1 回目の `hash` は、`_as_whole` で開始時の全体の blob に読み替わる（作った時点の抜き出しの `part` が `Read.part_blob` と一致する）。2 回目は `reread` が入り、`_as_whole` で直した後の今の blob に読み替わる | 行の無い番号が欠けになる。最後の hook の後に読ませ直し用の抜き出しを書き換えるか消すと、「直してよいファイルの外を変えた」の欠けになる |

## 読ませる文書の決め方と確かめの場所

満たす決定: 決定 1、決定 3、受け入れ条件 1、3、4

分け方の理由: どちらも `gate.py` の既存の関数が読む場所を変えるだけなので、場所を返すメソッドを `Run` に 1 つずつ置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Run.docs_root` | `gate.py` | 新設 | `docs_root(self) -> Path` | worktree を作っていればその場所、なければ `args.cwd` |
| `Run.docs_git` | `gate.py` | 新設 | `docs_git(self) -> git.Git` | `docs_root` の Git |
| `doc_file`・`current_hash`・`dirty_files`・`_as_whole` | `gate.py` | 変更 | 変えない | 文書と変更の一覧を `docs_root` から読む |
| `plan_reads`・`_plan_doc` | `gate.py` | 変更 | 変えない | 全体を読ませるパスを worktree にする。対象は、これまでどおり開始時の head の blob で決める |
| `verify_worker` | `gate.py` | 変更 | `verify_worker(run, plan, report, before, inputs: Mapping[Path, Optional[str]]) -> dict[str, Mapping[str, Any]]` | 先に `reader_launch.fill_hashes` で記録にハッシュを入れ、これまでの欠けに、ハッシュの行が無い確かめと保存先の入力の変化を足す |
| `gate_prompt` | `gate.py` | 変更 | 変えない | 手順書の「承認の前の確認」のセクションを起動指示に埋め込む。結果ファイルを Write で書く例と、確かめの記録に `launch` を書く形を載せる（`contracts/worker/document-rebuild-gate.md`）。抜き出しを読ませる直してよい文書ごとに、読ませ直し用の抜き出しの置き場所（記録の置き場の `<確認の ID>.reread/<文書のパス>`）を、直した後の 2 回目に読ませるファイルとして載せる |

`Plan` は変えない。`_as_whole` はこれまでどおり、抜き出しのハッシュを全体のハッシュへ読み替える。文書の全体の内容（`complete_check` の `contents`）も `docs_root` から読む。`docs_root` が返す worktree の場所は、`Workspace` が作る前に決まるので、`plan_reads` は worktree を作る前に起動指示のパスを決められる。

### 異常系の処理

どれも読むだけで、失敗の扱いはこれまでと同じである（`drive.regular_file` の拒否と `Precondition`）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Run.docs_root`・`Run.docs_git` | `Run.args.cwd`・`Run.g` | `gate.py` を読んだ | コマンドを打ったディレクトリだけを指す。PR の読み取りと `same_tree` はそのまま使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Run.docs_root`・`Run.docs_git` | worktree を指す | 担当を起動しない回は `args.cwd` | — |
| `doc_file`・`current_hash`・`dirty_files`・`_as_whole` | 担当が直した後の本文で照合が通る | 抜き出しを読ませた文書 | 文書がリンクなら止まる |
| `plan_reads`・`_plan_doc` | 起動指示のパスが worktree | 抜き出しを読ませる文書は保存先の抜き出しを指す | — |
| `gate_prompt` | 起動指示に手順書のセクションと `launch` の書き方が入る。抜き出しを読ませる直してよい文書には、読ませ直し用の抜き出しの置き場所が 2 回目に読ませるファイルとして入る | 抜き出しを読ませる文書が直してよい文書でなければ、置き場所は入らない | — |
| `verify_worker` | 欠けが無い | コマンドを打ったディレクトリの変更は挙がらない | 直してよいファイルの外の変更と、ハッシュの行の無い `launch` で `Incomplete` |

## 保存先の入力の確かめ

満たす決定: 決定 1、受け入れ条件 3

分け方の理由: 保存先は worktree の外にあるので、`git status` と別の比べが必要である。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `input_digests` | `gate_workspace.py` | 新設 | `input_digests(files: Iterable[Path]) -> dict[Path, Optional[str]]` | 起動の前の SHA-256 を取る |
| `changed_inputs` | `gate_workspace.py` | 新設 | `changed_inputs(before: Mapping[Path, Optional[str]]) -> list[dict[str, str]]` | 変わったか消えたファイルを「直してよいファイルの外を変えた」の欠けにする |

対象は、質問の一覧・質問の文・素材のファイル・前に読ませた承認資料・文書の抜き出し・起動指示のうち、直してよいファイルでないものである。承認資料の作業用のファイルは、直してよい回だけ除く。起動指示は担当の起動の直前に書かれるので、期待する値を書く内容の文字列から作る。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `input_digests` | `gate._digest` | `gate.py` を読んだ | 1 ファイルの計算は `_digest` を使う。`gate_workspace` へ移し、`gate.py` はそこから取り込む |
| `changed_inputs` | `_outside_fixable` | 同上 | `git status` の一覧の比べで、保存先の外れた場所を比べられない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `input_digests`・`changed_inputs` | 変化が無ければ空 | 無いファイルが無いまま | 書き換え・削除が欠けになる（保存先が無視される場所でも） |

## 確かめた版のコミットと push

満たす決定: 決定 3

分け方の理由: Git の操作を `gate_publish` に置き、呼ぶ順序と記録は `gate.py` が持つ。止まった回の直しを残して次の回で当てる部品は、#5490（ https://github.com/devbasex/ai-plugins/issues/5490 ）で扱い、ここには置かない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `commit_fixed` | `gate_publish.py` | 新設 | `commit_fixed(g: git.Git, start: str, verified: Mapping[str, bytes], number: int) -> str` | 確かめた版だけをコミットし、親・差分のパス・blob を確かめる |
| `check_destination` | `gate_publish.py` | 新設 | `check_destination(g: git.Git, remote: str, head_repo: str) -> None` | 実際の送り先が PR の head のリポジトリ 1 つかを確かめる |
| `push_commit` | `gate_publish.py` | 新設 | `push_commit(g: git.Git, remote: str, branch: str, start: str, commit: str) -> str` | 条件を付けて送り、`pushed`・`rejected`・`unknown` を返す |
| `write_pushed` | `gate_records.py` | 新設 | `write_pushed(record: Mapping[str, Any]) -> None` | push した回の記録（読ませた行・承認資料・完了の行）を書く |
| `push_fixed` | `gate.py` | 変更 | `push_fixed(run: Run, docs: Sequence[str], record: Optional[Mapping[str, Any]]) -> str` | コミット・送り先の確かめ・push・記録を、決定 3 の順に呼ぶ |

事後条件: `commit_fixed` はコミットの hook を動かす。確かめで違えば、コミットを送らない。

副作用（関数ごとに変えるもの）:

| 関数 | 変えるもの |
| --- | --- |
| `commit_fixed` | worktree |
| `push_commit` | リモート |
| `write_pushed` | 記録 |
| `push_fixed` | これらの全部と、所有の記録の push したコミット |

### 異常系の処理

どの失敗でも記録を書かない。worktree に担当の直しかコミットが残るので、`Workspace.close` は外さずに場所を返し、結果の `outputs.kept_worktrees` に載る。

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `commit_fixed` | コミットできない、確かめで違う | hook の失敗や書き換え | コミットの直後 | `Precondition` を送出する | `precondition`、終了コード 3。`outputs.kept_worktrees` | worktree を人へ戻す |
| `check_destination` | 送り先が違う・複数 | `pushurl`・`pushInsteadOf` | `Git.push_repos` との比べ | `Precondition` を送出する | 同上 | 送らない。設定を直して打ち直す |
| `push_commit` | 断られた | ブランチが進んだ・巻き戻った・消えた | `--porcelain` の `!` の行 | `rejected` を返す | `precondition`。`outputs.kept_worktrees` | worktree を人へ戻す |
| `push_commit` | 結果が分からない | 通信の失敗 | 状態の行が無い | `unknown` を返す | `precondition`。`outputs.kept_worktrees` | PR へ届いていれば、次の回の設計のゲートは `same_tree` で止まる。人がコマンドを打ったディレクトリを追いつかせて打ち直す（見分けて続ける仕組みは #5490） |
| `write_pushed` | 書けない | 記録の読み書きの失敗 | 書き込み | これまでと同じく送出する | `precondition` | push は済んでいる。人が追いつかせて打ち直す |
| `push_fixed` | 上の各失敗 | 同上 | 同上 | 送出する | 同上 | push の前の失敗は記録を書かない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `commit_fixed` | `push_fixed`、`Git.run_bytes`・`tree_entries`・`diff_between` | `gate.py`・`adapters/git.py` を読んだ | 今の `push_fixed` はコミットを確かめない。確かめは 3 つの部品で組む |
| `check_destination` | `Git.push_repos`、`github_pulls.same_repo` | 同上 | そのまま使い、条件だけを書く |
| `push_commit` | `_push_head`、`Git.attempt` | 同上 | `_push_head` は条件を付けず、結果を区別しないので置き換える |
| `write_pushed` | `write_records` の push した回の分岐 | `gate.py` を読んだ | その分岐を切り出す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `commit_fixed` | 確かめた版の blob のコミット | `eol=crlf` の文書 | hook が書き換えると `Precondition` |
| `check_destination` | 1 つで一致 | 大文字と小文字の違い | `pushurl` の追加 |
| `push_commit` | `pushed` | `push.followTags` でもタグを送らない | 進んだ・巻き戻った・消えたブランチで `rejected` |
| `write_pushed`・`push_fixed` | 記録が push の後に書かれる | 差し戻す回は読ませた行を書かない | 断られた回は記録が無く、worktree が残る |

## 確認の流れ

満たす決定: 決定 2、決定 3、受け入れ条件 2、3

分け方の理由: `drive_gate` は 60 行の上限があるので、担当の起動と、作業ディレクトリの後始末を関数に分ける。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `run_reader` | `gate.py` | 新設 | `run_reader(run: Run, plan: Plan, runner: drive.Runner) -> tuple[Optional[dict[str, Any]], dict[str, Mapping[str, Any]]]` | `Workspace.ensure` で worktree を用意し、ハッシュの記録の設定（`write_targets`・`hook_settings`）を書いてから、Tool の組で担当を起動する。実行中の印を確かめてから `verify_worker` を呼ぶ |
| `finish_workspace` | `gate.py` | 新設 | `finish_workspace(run: Run, out: dict[str, Any]) -> dict[str, Any]` | `Workspace.close` を呼び、残した場所があれば `kept_worktrees` を結果に足す |
| `open_review_again` | `gate.py` | 変更 | 変えない | PR の head がコミットを含まなければ `review_cancelled` にする。戻す結果に `sync` を足す |
| `_review_again` | `gate.py` | 変更 | `_review_again(check: str, commit: str, docs: list[str], sync: Mapping[str, str]) -> dict[str, Any]` | `outputs.review_again.sync` を入れる |
| `complete_check` | `gate.py` | 変更 | 変えない | push した回は、再レビュー待ちの行と記録を `push_fixed` が書いた後に、CI を待つ |

`_push_head` は消す。push の後の順序は、所有の記録にコミットを書く、再レビュー待ちの行、記録（差し戻す回は書かない）、CI の待ち、PR の取得し直しである。

`run_reader` の副作用: worktree を作り、記録の置き場にハッシュの記録の設定を書き、担当を起動する。`finish_workspace` の副作用: 条件を満たせば worktree を外す。

### 呼ぶ順

`drive_gate` は次の順に呼ぶ。

1. `same_tree`（設計のゲートだけ。リリースのゲートでは呼ばない）と `running_check`
2. `plan_reads`。全体を読ませる文書のパスは `docs_root`（worktree の場所）にする
3. 読ませる対象があれば `run_reader`。無ければ担当を起動せず、worktree も作らない
4. 確かめが通れば `push_fixed`
5. どの出口でも `finish_workspace`

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `run_reader` | 担当が返っても印が空いていない | `ndf worker run` が強制で終わらされた | `busy_state` が `free` でない | 確かめずに `Precondition` | `precondition`。`outputs.kept_worktrees` | worktree に触らない。人へ戻す |
| `run_reader` | 担当が止まった・欠けがある | これまでと同じ | `worker_report`・`verify_worker` | これまでと同じ結果か `Incomplete` | 終了コードはこれまでと同じ（欠けは 6） | 担当の直しが残れば `finish_workspace` が worktree を残す |
| `finish_workspace` | 外せない | 未保存のファイル、HEAD の違い、担当が動いている | `Workspace.close` | 送出せず、元の結果に `outputs.kept_worktrees` を足す | 元の止まりのまま | 人が worktree の中を見て消す |

`finish_workspace` は元の結果の種類と終了コードを変えない。どの出口でも 1 回呼ぶ。

### 並行と排他

| lock | 持つ間 | 取れないとき |
| --- | --- | --- |
| `<保存先>/gate.lock` | 確認の始めから `--out` を書き終えるまで | 何も書かずに止まる |
| ほかの保存先の `gate.lock`（回収が取る） | 回収がその保存先の記録を扱う間 | その記録を飛ばす。回収が持つ間に、その保存先で始めた確認は何も書かずに止まる |
| `<置き場>/<確認の ID>.busy` | `ndf worker run` が Claude Code を動かす間 | その worktree を扱わない |
| `<置き場>/<確認の ID>.reads.jsonl` の lock | hook が 1 行を足す間 | 待って取る（読み手役を並べて立てたとき、番号を重ねないため。持つ時間はハッシュの計算 1 回分） |
| `<置き場>/reclaim.lock` | 回収の間 | 回収を飛ばす |

`reads.jsonl` の lock のほかは、どれも待たずに取る。`reads.jsonl` の lock は、ほかの lock を持ったまま取ることがないので、取る順によるデッドロックは起きない。

### ログと記録の出力

回収で触らなかった worktree と読めなかった記録は、警告のログに場所を残す。保存先の入力の中身はログに出さない。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `run_reader`・`finish_workspace` | `drive_gate` の中の処理、`_leave_unmasked` | `gate.py` を読んだ | `drive_gate` の起動の部分を移す。`_leave_unmasked` は承認資料の戻しにこれまでどおり使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `run_reader` | 担当の cwd が worktree で、Tool の組と書ける場所が渡る | 読ませる対象が無ければ呼ばず、worktree を作らない | 印が `busy` か `abandoned` なら確かめない |
| `finish_workspace` | worktree と記録が残らない | 作っていない回は何もしない | 担当の直しが残る回は worktree を残し、`kept_worktrees` を足す |
| `open_review_again`・`_review_again`・`complete_check` | 結果に `sync` がある | PR の head がコミットを含まない | — |

## 追いつかせる条件

満たす決定: 決定 3

分け方の理由: 確認のコマンドと `ndf progress` の両方が使うので、`gate.py` を取り込まないモジュールに置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `sync_of` | `catchup.py` | 新設 | `sync_of(g: git.Git, remote: str, repo: str, branch: str, commit: str) -> dict[str, str]` | `workdir`・`branch`・`remote`・`repo`・`base`・`commit` を作る。`base` はコミットの親 |
| `catch_up` | `catchup.py` | 新設 | `catch_up(review_again: Mapping[str, Any], cwd: Path) -> Optional[str]` | 設計書の決定 3 の選んだ案の 7 番目の項目（追いつかせる条件）に挙げた値を確かめて fast-forward する。できなければ違った条件を返す |
| `blocked_catch_up` | `run_review_again.py` | 新設 | `blocked_catch_up(report: Mapping[str, Any], cwd: Path) -> Optional[str]` | 結果に `review_again` があれば `catch_up` を呼ぶ。無ければ None |
| `_run_step` | `run.py` | 変更 | 変えない | 読み手役のステップが成功しても、追いつかせられなければ `precondition` の失敗の事象にする |
| `_reread_direct` | `rechecking.py` | 変更 | 変えない | 追いつかせられなければ `precondition` の止まりを返す |

`cli.py` の `sync` サブコマンドは、`ndf document-rebuild sync --result <gate の --out> --out <ファイル>` で `catch_up` を呼ぶ。`--result` に `review_again` が無ければ、何もせずに成功を返す。

結果の形は `result.schema.json` の `outputs` に足す。`review_again` の必須に `sync` を加える。任意の項目として、`kept_worktrees`（パスの並び）を足す。

`catch_up` の副作用: `git fetch` と `git merge --ff-only` を打つ。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `catch_up` | 条件が違う、fetch や早送りの失敗 | 利用者の切り替え・編集、通信 | 各確かめと Git の戻り | 送出せず、理由を返す | `sync` サブコマンドは `precondition`、終了コード 3 | 作業場所は変わらない。直して打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `sync_of`・`catch_up` | `converge/worktree` の同期（`SyncResult`）、`grep -rn "ff-only" src` | 読んで検索した | 取り出しているブランチと取得元を照らして早送りする部品は無い |
| `blocked_catch_up` | `stages.review_again_of` | `progress/stages.py` を読んだ | 値の取り出しはこれを使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `sync_of` | 6 つの値がそろう | — | — |
| `catch_up` | 早送りする | HEAD が既にコミットなら何も打たない | 作業場所・ブランチ・HEAD・取得元・取ってきた先・未コミットの変更の違い |
| `blocked_catch_up`・`_run_step`・`_reread_direct` | 追いつけばレビューへ戻す | `review_again` の無い結果 | 追いつけなければ戻さずに止まる |

## 手順書と確定仕様

`approval-request.md` の「承認ゲートの質問」と `release-steps.md` に、`ndf document-rebuild sync` を打つ手順を足す（設計書の決定 3 の選んだ案の 7 番目の項目）。確定仕様の手順 4・5 は、担当の作業ディレクトリと Tool の組での流れに書き直す。既存のテスト `test_stops_without_records` の偽の担当は、受け取った作業ディレクトリへ書き、確かめの記録に `hash` の代わりに `launch` を書く形に直す。
