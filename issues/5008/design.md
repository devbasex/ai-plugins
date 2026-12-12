# worktree の依存物とディスクの空き: 並列開発を続けても満杯にならず、空きが減れば新しい作業が止まる（#5008）

これまで、`.venv` は worktree ごとに約 500 MB の実体で作られていた。マージ済みの Pull Request の cross-refactoring の作業場所も残り続け、空きを見る仕組みも無かった。そのため 2026-11-30 にディスクが満杯になり、計画が約 3 時間止まった。この設計では、NDF が worktree を作るときに、worktree と同じファイルシステムにある uv のキャッシュから `.venv` を作る（2 つ目以降はほとんど空きが減らない）。この設計では、マージ済みの作業場所を工程「クリーンアップ」で片付ける。また、空きが下限を下回れば、それ以上の worktree の作成とレーンの起動を止めてオーガナイザーへ知らせる。調べた製品と仕様は末尾の「外部の調査」に、採らなかった案は「決定の記録」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5008-requirements.md](requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

要求の 3 つの困りごと（`.venv` の重複・作業場所の残り・空きを見ないこと）は、どれも同じ欠けから来ている。「NDF が作業のために作るものが、ディスクの空きを考えずに増える」という欠けである。そのため 1 本の設計で扱う。下の図の ★ が変える位置である。

```mermaid
graph TD
    A[worktree を作る<br/>ndf worktree create] --> B[AI がテストを打つ<br/>uv run]
    B --> C[★ .venv を実体で複写<br/>キャッシュが別の FS]
    D[cross-refactoring の<br/>作業場所 rf PR] --> E[★ マージ後の<br/>クリーンアップの対象外]
    E --> F[作業場所と .venv が残る]
    G[計画を進める<br/>耐久ワークフロー] --> H[★ 空きを見ずに<br/>レーンを起動]
    A --> I[★ 空きを見ずに作る]
```

設計に要る今の構造は次のとおりである。

- **依存物の作られ方。** worktree を作るコマンド（`plugins/ndf/src/ndf/domains/worktree/create.py`）は `git worktree add` だけを打ち、依存物を用意しない。依存の用意（`ndf worktree deps`。`deps.py`）は手で打つか、テスト環境・ローカル環境の用意から呼ばれたときだけ動く。`.venv` は、AI が worktree で最初にテストのコマンドを打ったときに uv が作る
- **uv のキャッシュの位置。** この環境では、uv のキャッシュ（`~/.cache/uv`）は `/` に、worktree は `/work` にある。そのためハードリンクを張れない（`ln` が `Invalid cross-device link` を返した。2026-12-01）。同じファイルシステムにキャッシュを置いて `.venv` を 2 つ作ると、2 つ目で減った空きは 3,564 KB だった。1 つ目の 450,132 KB の 0.8% である（2026-12-01 の実測。`_pytest/main.py` のリンク数は 3）
- **`.venv` は worktree ごとに中身が違う。** このリポジトリの `.venv` は `playwright_kit` を editable で入れている。その `.pth`（`/work/ai-plugins/.venv/lib/python3.14/site-packages/_editable_impl_playwright_kit.pth`）は、worktree の中のパスを指す。1 つの `.venv` を複数の worktree で使うと、別の worktree のコードでテストが走る
- **作業場所の片付け。** cross-refactoring の作業場所（`rf<PR>/`）は、今は `.ndf/var/work/` の下に、前のバージョンでは `.worktrees/.ndf/` の下にある。その worktree が外れるのは次の 2 つのときだけである（`crossrefactor/cli.py` の `_release_held`）。実行が最後の検証の工程（最終ゲート）まで終わったときと、人が `ndf refactor release --pr <番号>` を打ったときである。マージの後のクリーンアップ（`ndf worktree merged`。工程「クリーンアップ」のプラン `contracts/templates/merged.json`）は、PR の head のブランチの worktree だけを外す。2026-12-01 には、`.worktrees/.ndf/` の下に作業場所が 55 個残っていた。その worktree 81 個のうち 80 個に NDF の lock が掛かっていた。81 個とも、追跡しているファイルの変更も、無視されない未追跡のファイルも無かった
- **作業場所に掛かる 2 種類のロック。** 作業場所には、性質の違うロックが 2 つ掛かる。1 つは git の worktree の lock（`git worktree lock --reason <理由>`）である。`git worktree remove` と `git worktree prune` から worktree を守る。NDF は作業場所の worktree を作った直後にこの lock を掛ける。理由は `ndf <工程> pr<番号> host=<ホスト名> at=<時刻>` の形で書く（`core/converge/worktree.py` の `LOCK_PREFIX`・`held_reason`）。例は `ndf cross-refactoring pr4850 host=c436bd87a470 at=2026-12-01T00:57:00+00:00` である。理由を前置きとオーナーへ分けるのは `parse_holder` である。もう 1 つは PR のロック（`<作業場所の親>/locks/rf<PR>.lock` のファイルの排他ロック。`workspace.hold_pr`）である。同じ PR の `ndf refactor run` と `ndf refactor release` が同時に動かないようにする、実行の排他である。git の lock とは別物で、プロセスが終われば外れる。既存の片付け（`worktree.release`）は、理由が `ndf ` で始まる lock を外した後に `git worktree remove --force` を打つ
- **lock のホスト名は、コンテナを作り直すと変わる。** 2026-12-01 に `.worktrees/.ndf/` の下で lock が掛かっていた worktree は 80 個あった。その理由は、どれも `ndf cross-refactoring pr<番号> host=<ホスト名> at=<時刻>` の形だった。ホスト名は 3 種類あり、今のホスト（`c436bd87a470`）のものは 32 個だった。残りの 48 個は別の 2 つのホスト名で、どちらもコンテナのホスト名の形（16 進の 12 桁）である。作り直す前のコンテナが、同じ `/work` のリポジトリに掛けたものと見られる
- **レーンの起動。** 行とは、計画に並んだスプリントや開発ループの 1 件である。計画を進める耐久ワークフロー（`progress/plan/run.py`）は、行を始める起動の前に、マシン全体の本数の上限だけを見る（`progress/lane/machine.py` の `admitted`）。上限に当たった起動は「待ち」（結果の `waiting`）として失敗に数えず、次の読み直しで数え直す。読み直しとは、耐久ワークフローが計画の DB とレーンの状態を一定の間隔で読み、起動・知らせ・完了を決め直す 1 回のことである
- **空きを読む処理は無い**（`git grep -n -i -E 'disk_usage|statvfs|shutil\.disk' -- plugins/ndf/src plugins/ndf/contracts plugins/ndf/scripts` → 0 件、2026-12-01）

## 文脈と制約

- 走っている AI の作業は途中で止めない（要求の「含まない」）。止めるのは新しい worktree の作成と、行を始めるレーンの起動だけにする
- `--force` が要る削除は、共通原則の C4（戻せない操作は必ず人の承認を要する）に当たり、承認ゲートを通らない経路では行えない。マージ後のクリーンアップは承認なしで流れるため、`--force` を使わずに外す
- 共通の部品は、worktree・cross-refactoring・計画の 3 つの領域から読むので、どの領域からも import できるパッケージに置く必要がある。どのパッケージがどこを import できるかは、子の表（`plugins/ndf/src/ndf/checks/children.json`）が決め、規則 `child-deps` が CI で検査する。子の表は、ndf のパッケージを「子」という単位に分け、子ごとに記号・作る順番の番号・先に要る子（import してよい子）を持つ。表の規則 IG2 は、子の順番が、先に要る子の順番より大きいことを求める（作り終えた子は除く）。worktree の領域（記号 M8）と cross-refactoring の領域（M4）はどちらも順番 6 なので、一方が他方を先に要る子にできず、互いを import できない。計画の領域（P3）は順番 5 である
- 設定のファイル（`.ndf/*.json`）にキーを足すときは、スキーマと保存先の表（`contracts/domains/ndf-files.json`）の `keys` をそろえる（規則 `spec-decl`）
- 開いたリクエストが残る計画は完了しない（`run_decide` の既存の条件 I16）。そのため、新しく足す知らせのリクエストには閉じる条件を持たせる
- uv が無い・`uv.lock` が無いリポジトリでも、worktree の作成とレーンの起動は今と同じに動く

## 解き方の全体像

```mermaid
graph TD
    S[空きの確認<br/>worktree と DB の FS] -->|下限以上| W[worktree を作る]
    S -->|下回る| X[作らずに止める<br/>infra_wait]
    W --> U[依存物の共有<br/>同じ FS の uv キャッシュ]
    L[行を始める起動] --> S2[空きの確認]
    S2 -->|下回る| R[起動を待たせ<br/>disk_low を知らせる]
    S2 -->|下限以上| GO[起動する<br/>知らせを閉じる]
    M[工程 クリーンアップ] --> C[マージ済みの<br/>作業場所を片付ける]
```

- この設計では、NDF がテストを打つ worktree を作るとき、`uv.lock` があれば `uv sync --frozen` を 1 回打つ。使うのは、worktree と同じファイルシステムにある uv のキャッシュである。`.venv` はキャッシュからのリンクで作る。対象は次の 3 つである。`ndf worktree create` の worktree、cross-refactoring の作業場所の書き込み用の worktree（`work`）、手元の最終ゲートの検証用の作業場所である。テストを打たない読み取り用の worktree（`read/<ランタイム>`）には打たない。入れる extras と groups は、リポジトリの設定（`.ndf/worktree.json` の `deps.uv_sync_args`）から読む。AI が後で打つテストのコマンドは、その `.venv` をそのまま使う
- この設計では、新しく作業を始めるときだけ空きを読む。対象は、`ndf worktree create`（スプリントの作業の単位の worktree もこのコマンドで作る。`units_invoke.py`）、cross-refactoring の作業場所を新しく作るとき、行を始めるレーンの起動の 3 つである。走っている実行を止めないため、作業場所の再開、手元の最終ゲートの検証用の作業場所、リリースの一時の worktree では読まない。読むのは worktree の保存先とステートマシンの DB の保存先のファイルシステムで、下限を下回れば作らない・起動しない。レーンでは起動を待ちにして、オーガナイザーへ `disk_low` のリクエストを 1 回出して知らせる。空きが戻って起動できたら、そのリクエストを閉じる
- この設計では、工程「クリーンアップ」のプランが、PR の worktree の片付けに続けて `ndf refactor release --merged` を打つ。このコマンドは、マージ済みの PR の作業場所を、その PR の作業として NDF が掛けた lock を外したうえで、`--force` を使わずに外す
- この設計では、下限を `.ndf/worktree.json` の `disk.free_floor_gib` で変えられるようにする。書かなければ、ファイルシステムの大きさの 10% を 5 GiB 以上・20 GiB 以下に収めた値になる

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| worktree（`ndf-worktree`） | worktree・依存物・依存の用意・依存物の共有・空きの下限 |
| 並列開発（`ndf-parallel`） | レーン・行を始める起動・リクエスト・オーガナイザー |
| cross-refactoring（`ndf-cross-refactoring`） | 作業場所 |

3 つのコンテキストは、空きの確認と依存物の共有を共有カーネルとして持つ。どちらも保存先の層（子の表の記号 PL1。保存先の解決を持つ順番 3 の子で、3 つの領域のどれもが先に要る子にしている）に置き、3 つのコンテキストはその入出力の形（確かめたディレクトリ・空き・下限・判定）だけを共有する。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| worktree | worktree の作成（`ndf worktree create`） | worktree | — | 空きの判定・依存物の共有の結果 |
| 作業場所 | cross-refactoring の作業場所の管理（`crossrefactor/workspace.py`） | 作業場所 | 作業場所の worktree（`work`・`read/<ランタイム>`） | PR の番号・lock の理由 |
| 計画 | 計画を進める耐久ワークフロー（`progress/plan/run.py`） | 計画 | レーン・リクエスト | 空きの判定・起動の待ち |

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | worktree | 確かめたファイルシステムのどれかで空きが下限を下回るとき、新しい worktree を作らない | 作らずに `infra_wait` で止め、確かめたディレクトリごとの空きと下限を結果に載せる |
| I2 | 計画 | 確かめたファイルシステムのどれかで空きが下限を下回るとき、行を始める起動を打たず、起動の失敗に数えない | 起動を待ちにして、次の読み直しで確かめ直す |
| I3 | 計画 | `disk_low` のリクエストは、空きで待たせた起動が残る間だけ開いている | 空きで待たせた起動が無くなった読み直しで閉じる |
| I4 | 計画 | 走っている作業の続きと、走っている AI には、空きの判定を当てない。続きとは、既に始まっている行のレーンに打つ次の 3 つである。レーンが出した質問へ回答した後に、そのレーンを動かし直す起動。レーンを中止する操作。`/goal` の入れ直し。`/goal` は、レーンの AI に工程を最後まで続けさせる指示で、認証の失敗などで外れたときに入れ直す | 続きの起動は空きを確かめずに打つ |
| I5 | 作業場所 | 片付けるのはマージ済みの PR の作業場所だけである。PR のロックを取れない作業場所と、外してよい lock（決定 5）でない lock・追跡しているファイルの変更・無視されない未追跡のファイル・push していないコミット（HEAD が PR の最後のコミットからも、リモート追跡ブランチからも届かない）を持つ worktree は外さない | 外さずに残し、作業場所と理由を結果に載せる |
| I6 | worktree | 下限の設定の形が違うとき、既定の値に置き換えない | worktree の作成は `invalid` で止め、レーンの起動は、打ち直しても直らない失敗（`final`）として `launch_failed` で知らせる |
| I7 | worktree | 依存物の共有は、worktree ごとに別の `.venv` を作り、ほかの worktree の `.venv` の中身を書き換えない | 共有できなければ `.venv` を作らずに警告を返し、テストのコマンドが今と同じに `.venv` を作る |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | worktree を作った | worktree の作成 | 依存物の共有 |
| E2 | worktree に依存物を用意した | 依存物の共有 | AI のテストのコマンド（`.venv` をそのまま使う） |
| E3 | 空きを確かめた | 空きの確認 | worktree の作成・レーンの起動 |
| E4 | 新しい作業を止め、オーガナイザーへ知らせた | worktree の作成（結果）・計画を進める耐久ワークフロー（`disk_low` のリクエスト） | 呼んだ工程・オーガナイザー（`ndf lanes wait`） |
| E5 | Pull Request がマージされた | 人かマージキュー | 工程「クリーンアップ」 |
| E6 | 使い終えた作業場所と依存物を消した | cross-refactoring の片付け（`ndf refactor release --merged`） | クリーンアップの結果 |
| E7 | 止めた操作を打ち直し、worktree を作ってレーンを起動した | 計画を進める耐久ワークフロー（次の読み直し）・打ち直した工程 | オーガナイザー（`disk_low` が閉じる） |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| 空きの確認（新設 `ndf.core.disk_space`） | 渡されたディレクトリ（無ければ最も近い親）のファイルシステムごとに空きと下限を求め、下回るものを返す。下限は設定 `disk.free_floor_gib`、無ければ `contracts/limits/` の設定 `worktree.disk-floor` から求める。設定の形が違えば例外にする |
| 依存物の共有（新設 `ndf.core.uv_share`） | worktree の根に `uv.lock` があり `uv` を打てるとき、worktree と同じファイルシステムの uv のキャッシュを選び、`uv sync --frozen` に設定 `deps.uv_sync_args` の引数を足して打つ。結果（用意した・用意しない理由・失敗の末尾）を返す |
| worktree の作成（`domains/worktree/create.py`・`cli.py`） | 作る前に空きを確かめ、作った後に依存物を共有する。止めた理由と警告を結果に載せる |
| cross-refactoring の作業場所（`domains/crossrefactor/workspace.py`） | 作業場所を新しく作るときだけ空きを確かめる。書き込み用の worktree（`work`）にだけ依存物を共有する。マージ済みの PR の作業場所を一覧にして片付ける（lock を外す処理は `--force` を使わない新しい処理で、既存の `worktree.release` は使わない） |
| 手元の最終ゲート（`domains/crossrefactor/local_gate.py`） | 検証用の作業場所を作った後に依存物を共有する |
| cross-refactoring のコマンド（`domains/crossrefactor/cli.py`） | `ndf refactor release --merged` を受け、PR の状態を読み、作業場所の片付けの結果を返す |
| 工程「クリーンアップ」のプラン（`contracts/templates/merged.json`） | PR の worktree の片付けの後に `ndf refactor release --merged` を打つ |
| レーンの起動（`progress/plan/run.py` の `launch_lane`） | 行を始める起動の前に空きを確かめ、下回れば待ちの結果（理由 `disk`）を返す |
| 起動の許可（`progress/lane/machine.py`） | 待ちの理由に `disk` を足し、待ちの結果の形を作る |
| 計画の判断（`progress/plan/run_decide.py`・`run_acts.py`） | 空きで待たせた起動があれば `disk_low` を 1 回知らせ、無くなれば閉じる |
| 設定と表（`worktree.schema.json`・`ndf-files.json`・`locations.json`・`contracts/limits/` の設定・上限の設定のスキーマ `limits.schema.json` と方針の型 `contracts/limits.py`・停止理由の表・子の表） | キー `disk` と `deps.uv_sync_args`、保存先の行 `uv-cache`、上限 `worktree.disk-floor`・`worktree.uv-share`、上限の設定のキー `min_gib`・`max_gib`、`infra_wait` の意味、PL1 のパッケージ |
| 手順書（`worktree`・`merged`・`cross-refactoring`・`development-workflow` の `parallel.md`） | 依存物の共有と空きの下限、作業場所の片付け、`disk_low` への対処を書く |

```mermaid
graph TD
    subgraph PL1[保存先の層 PL1]
        DS[空きの確認]
        US[依存物の共有]
    end
    subgraph M8[worktree M8]
        WC[worktree の作成]
    end
    subgraph M4[cross-refactoring M4]
        WS[作業場所]
        LG[手元の最終ゲート]
        RM[release --merged]
    end
    subgraph P3[計画 P3]
        LL[レーンの起動]
        RD[計画の判断]
    end
    WC --> DS
    WC --> US
    WS --> DS
    WS --> US
    LG --> US
    RM --> WS
    LL --> DS
    LL --> RD
```

設定と表・手順書・工程「クリーンアップ」のプランは呼び出しの関係を持たないので、図に描かない。起動の許可はレーンの起動の中で、空きの確認の後に通る。

ファイルと関数の粒度の詳細設計は [issue-5008-design-detail.md](design-detail.md) にある。新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるため、別ファイルにした。

## 入出力のコントラクト

| 名前 | 入力 | 出力 | 失敗の形 | 互換性 |
| --- | --- | --- | --- | --- |
| `ndf worktree create` | 変えない | 成功の `warnings` に、空きを読めなかったディレクトリと、依存物を共有しなかった理由を足す。`items` に `kind: uv_share` の 1 件（`result` は `prepared`・`prepared_unverified`・`skipped`・`failed`。`prepared_unverified` は `.venv` を作ったが、キャッシュと共有できたかを確かめられなかったとき） | 空きが下限を下回れば `status: stopped`・`cause.kind: infra_wait`。`items` に確かめたファイルシステムごとの `kind: disk`（`name` はディレクトリ、`free_gib`・`floor_gib`、`result` は `low`・`ok`）。下限の設定の形が違えば `cause.kind: invalid` | 今の入力と返りのキーは変えない。止まり方が 1 つ増える |
| `ndf refactor release --merged` | `--pr` の代わりに `--merged` を受ける（2 つは同時に渡せない）。`--work` は今と同じ | `items` に作業場所ごとの `kind: workspace`（`name` は作業場所のパス、`pr`、`result` は `removed`・`kept`・`open`、`kept` には `reason`）。`metrics` に `removed`・`kept` | PR の状態を読めなければ `status: stopped`・`cause.kind: transient`（何も消さない） | 新しいオプション。`--pr` の振る舞いは変えない |
| レーンの起動の待ち（耐久ステップの結果） | — | `waiting.reason: disk` と `waiting.disks`（ディレクトリ・`free_gib`・`floor_gib` の並び） | 下限の設定の形が違えば `{"ok": false, "final": true, "detail": …}` | 待ちの理由に 1 つ足す。待ちを失敗に数えない扱いは変えない |
| 計画のリクエスト `disk_low` | — | 中身は `kind: disk_low`・`lane: ""`・`detail`（空きと下限を GiB で示す文。書き方は「非機能の実現方式」の運用・保守性の行）・`disks`。マシンのディスクについての知らせで、特定のレーンのものではないので、`lane` は空にする。知らせのキー（同じ知らせを重ねて開かないよう、出した知らせを覚えておくための名前）は `disk_low` である | — | リクエストの種類に 1 つ足す |
| 設定 `.ndf/worktree.json` の `disk` | `{"free_floor_gib": <0 以上の数>}`。0 は確認しない | — | 数でない・負なら、スキーマの検査で落ちる | キーを 1 つ足す。書かない利用者には既定の値が当たる |
| 設定 `.ndf/worktree.json` の `deps.uv_sync_args` | 文字列の並び。`uv sync --frozen` の後ろに足す引数（例: `["--all-extras"]`）。書かなければ何も足さず、uv の既定（extras なし・既定の groups）で入れる | — | 文字列の並びでなければ、スキーマの検査で落ちる | 既存のキー `deps` に 1 つ足す。このリポジトリは、テストのコマンド（`.ndf/project.json` の `uv run --frozen --project . --all-extras`）に合わせて `["--all-extras"]` を書く |

## 処理の流れ

worktree の作成（`ndf worktree create`）:

```mermaid
graph TD
    A[設定を読む] -->|形が違う| E1[invalid で止める]
    A --> B[worktree の保存先と<br/>DB の保存先の空き]
    B -->|下回る| E2[infra_wait で止める]
    B -->|読めない| W[警告に載せて続ける]
    B -->|下限以上| C[git worktree add]
    W --> C
    C --> D[依存物の共有]
    D -->|失敗・時間切れ| F[警告に載せて成功で返す]
    D -->|済み・不要| G[成功で返す]
```

cross-refactoring の作業場所の書き込み用の worktree（`work`）と、手元の最終ゲートの検証用の作業場所も、`git worktree add` の後に同じ依存物の共有を通す。読み取り用の worktree（`read/<ランタイム>`）は、提案と計画の担当がコードを読むだけでテストを打たないので、共有しない。そのため `uv sync` の起動は、worktree の作成 1 回につき 1 回、作業場所 1 つにつき 1 回（`work` の分）、最終ゲートの検証 1 回につき 1 回である。空きを確かめるのは、作業場所を新しく作るときだけである。再開と検証用の作業場所では確かめない（走っている実行を止めないため）。

行を始めるレーンの起動:

```mermaid
sequenceDiagram
    participant R as 耐久ワークフロー
    participant L as レーンの起動
    participant D as 空きの確認
    participant P as 計画の DB
    R->>L: 行を始める起動
    L->>D: worktree と DB の保存先
    alt 下回る
        D-->>L: 下回ったディレクトリ
        L-->>R: 待ち（理由 disk）
        R->>P: disk_low を開く（開いていなければ）
    else 下限以上
        L->>L: 起動の許可を通して起動
        L-->>R: 起動した
        R->>P: disk_low を閉じる（空きの待ちが残らなければ）
    end
```

マージ済みの作業場所の片付け（`ndf refactor release --merged`）は、次の順に進む。

1. このリポジトリの作業場所を、今の保存先と前のバージョンの保存先から集める。1 つも無ければ、GitHub を読まずに `removed: 0` で返す（cross-refactoring を使わないリポジトリでは、CLI の起動 1 回だけで終わる）
2. PR の状態を GitHub から 1 回で読む
3. マージ済みの PR ごとに、PR のロック（`locks/rf<PR>.lock`）を待たずに取る。取れなければ、ほかの実行が使っているので残す
4. 取れたら、作業場所の worktree ごとに git の lock の理由を読み、決定 5 の規則で外してよいかを決める。外してよい lock なら外す。外してよくない lock、追跡しているファイルの変更、無視されない未追跡のファイル、push していないコミットのどれかがあれば残す。作業場所は detached HEAD なので、push していないコミットがあっても `git status` は空になる。そのため、HEAD が PR の最後のコミットの祖先か、リモート追跡ブランチのどれかに含まれるかも確かめる
5. 残さない worktree は、`git worktree remove`（`--force` なし）で外す。既存の `worktree.release` は `--force` を打つので使わない
6. 外せなかった worktree が無ければ、状態ファイルをログの記録だけにする（`--pr` の片付けと同じ）

## 非機能の実現方式

| 大項目 | 要求の条件 | 実現方式 | 確かめ方 |
| --- | --- | --- | --- |
| 性能・拡張性 | 空きの確認は、worktree の作成 1 回・レーンの起動 1 回あたり 0.1 秒以内に終わる | ファイルシステムごとに `shutil.disk_usage` を 1 回呼ぶ（2026-12-01 の実測で 0.028 ミリ秒）。同じファイルシステムのディレクトリは 1 回にまとめる | テストで 3 つのディレクトリの確認を 100 回打ち、1 回あたりの時間を測る |
| 運用・保守性 | 止めた理由は、利用者が読んで分かる語で、空きの量と下限を GB の単位で示す | 要求の「GB の単位」は、設定（`free_floor_gib`）と同じ GiB（2^30 バイト）と読む。止めた文と `disk_low` の `detail` は、設定と結果のキー（`free_gib`・`floor_gib`）と同じ GiB の値を小数 1 桁で示し、単位を「GiB」と書く（例: 「/work の空き 4.2 GiB が下限 5.0 GiB を下回ったので、新しい worktree を作らない」）。10^9 バイトの GB へは換算しない。設定に書いた値と、利用者が見る下限の数をそろえるためである | 結果の `summary` と `disk_low` の `detail` に、`floor_gib` と同じ値が GiB で入ることをテストで確かめる |
| システム環境 | Linux と macOS の両方で空きを読める | 標準ライブラリの `shutil.disk_usage`（Unix で動く）を使い、プラットフォームごとの分岐を持たない | CI（Linux）のテストと、`shutil.disk_usage` の対応の記述（LIB2） |

## 決定の記録

### 決定 1: 2 つ目以降の worktree で空きを減らさないため、worktree を作るときに同じファイルシステムの uv のキャッシュから `.venv` を作る

- **質問**: 同じ `uv.lock` の `.venv` を、worktree の間でどう実体に複写しないようにするか
- **選んだ案**: NDF がテストを打つ worktree を作った直後に、worktree と同じファイルシステムの uv のキャッシュを使って `uv sync --frozen` を打つ。入れる extras と groups はリポジトリごとに違うので、設定 `deps.uv_sync_args` の引数を後ろに足す（書かなければ uv の既定で入れる）。`.venv` は worktree ごとに別のディレクトリで、ファイルはキャッシュからのリンクになる。AI が後で打つテストのコマンドは、この `.venv` をそのまま使う。AI のテストのコマンドは `UV_CACHE_DIR` を渡されずに動くので、NDF と別のキャッシュ（この環境では `/` の `~/.cache/uv`）を見る。それでも、`.venv` に要るパッケージがそろっていれば、`uv run` は入れ直さない。2026-12-01 に、NDF のキャッシュで用意した `.venv` へ既定のキャッシュのまま `uv run --frozen --all-extras` を打つと、減った空きは 28 KB だった。足りないパッケージがあれば、そのパッケージだけが既定のキャッシュから複写される。worktree は PR の head から作ることがあるので、この準備ではビルドを起動しない（`--no-build --no-install-local`）。入るのはロックファイルにある公開済みの wheel だけで、プロジェクト自身と手元のパスの依存は、後でテストのコマンドが今と同じに入れる。設定 `deps.uv_sync_args` は extras と groups を選ぶ引数だけを受け、同期先は `--project` で作った worktree に固定する
- 採らなかった案: `.ndf/project.json` のテストのコマンドから uv の引数を読み取る（コマンドは文字列で、`uv run` の引数のうち `uv sync` にも通じるものを選び出す規則を持つことになる）
- 採らなかった案: いつも `--all-extras --all-groups` で入れる（このリポジトリのテストのコマンドに合わせた値で、利用先ではテストに要らない重い extras や groups まで取得してリンクする）
- 採らなかった案: `UV_PROJECT_ENVIRONMENT` で `uv.lock` ごとに 1 つの `.venv` を共有する（editable で入れたパッケージの `.pth` が 1 つの worktree を指す。ほかの worktree のテストが、別の worktree のコードで走る）
- 採らなかった案: 設定 `deps.copy_from_main` でメインディレクトリの `.venv` をハードリンクでコピーする（`.venv` の中のスクリプトと `.pth` が元のパスを指し、コピーした先では使えない）
- 採らなかった案: セッションの環境変数 `UV_CACHE_DIR` を中継とセッション開始の hook で渡す（Claude Code と Codex で渡し方が違い、NDF の外で起動したセッションと外部 AI のコマンドでは効かない）
- 採らなかった案: uv の設定 `link-mode` を `symlink` にする（STD2 が、キャッシュを消すと入れたパッケージがすべて壊れると記す）
- **代償**: テストを打つ worktree を 1 つ作るたびに、uv の子のプロセスの起動が 2 回増える（読み取り用の worktree には打たない）。1 回は既定のキャッシュの場所を求める `uv cache dir`、もう 1 回は `uv sync` である。2026-12-11 にこの環境で `uv cache dir` を 5 回打つと、1 回 7〜9 ミリ秒だった。2026-12-01 にこのリポジトリ（`--all-extras`、`.venv` は 440 MB）で測ると、`uv sync` は空のキャッシュから取得して作ると 0.9 秒、キャッシュがあると 0.3 秒だった。取得の時間は回線で変わるので、2 つの起動に合わせて 600 秒の上限を置く（決定 3）。キャッシュに無いパッケージは作成の時点で取得する
- 作り方: ライブラリやサービスを使う・標準に倣う
- 比べた候補: LIB1 / STD1 / STD2 / PRD1
- 根拠: Value 2「費用が増える仕組みを足すときは、その理由と代わりの案が示される」・Value 4「ai-plugins の流儀を、使う側のプロジェクトに持ち込まない」・Value 12「調べて分析した、実績のある最新のやり方で作られる」（MVV バージョン 11）。STD1・PRD1

### 決定 2: 利用者の uv の設定を変えずにリンクさせるため、キャッシュは既定の位置が同じファイルシステムならそれを使い、違えばメインディレクトリの `.ndf/var/uv-cache` を使う

- **質問**: worktree と同じファイルシステムのキャッシュを、どこに置くか
- **選んだ案**: uv の既定のキャッシュ（`uv cache dir`）が worktree と同じファイルシステムなら、それを使う。既定のキャッシュは、worktree の中の uv の設定（PR が変えうる `cache-dir`）を読まないよう、環境変数と利用者・システムの設定だけで求め、同期では `UV_CACHE_DIR` で明示する。違えば保存先の表に足す行 `uv-cache`（メインディレクトリの `.ndf/var/uv-cache`）を使う。どちらも worktree と別のファイルシステムなら（`NDF_WORKTREE_BASE` で作業場所を別のディスクへ移したときなど）共有せず、理由を警告に載せる
- 採らなかった案: いつも NDF のキャッシュを使う（既定のキャッシュでリンクできる環境でも、同じパッケージをもう 1 つ持つ）
- 採らなかった案: 利用者の uv の設定ファイル（`~/.config/uv/uv.toml`）に `cache-dir` を書く（利用者のローカル環境を黙って書き換える。共通原則の C6「利用者のローカル環境を黙って書き換える」操作は必ず人の承認を要する）
- **代償**: 既定のキャッシュと別のファイルシステムの環境では、パッケージをキャッシュ 2 か所に持つ（2026-12-01 のこのリポジトリでは約 450 MB を 1 回）
- 作り方: 標準に倣う
- 比べた候補: PRD1 / STD1
- 根拠: Value 6「自動で片付けるのは NDF が自分で作ったものだけである」・Value 4「どのプロジェクトでもそのまま使える」（MVV バージョン 11）。PRD1

### 決定 3: 依存物を用意できなくても作業を止めないため、共有の失敗は警告にして worktree の作成を成功で返す

- **質問**: `uv sync` が失敗したとき（グループの衝突・取得の失敗・時間切れ）に、worktree の作成を止めるか
- **選んだ案**: 止めない。この呼び出しが作った `.venv` だけを消し、打ったコマンドと終了コードを警告と `kind: uv_share` の項目に載せて成功で返す。uv の標準エラーは載せない（uv は入力の URL をエラーに再掲し、プライベートなインデックスの URL には認証情報が含まれうるため）。時間の上限は `contracts/limits/` の設定 `worktree.uv-share` の既存のキー `seconds`（600）に置き、`uv cache dir` と `uv sync` に合わせて当てる。AI のテストのコマンドは今と同じに `.venv` を作る
- 採らなかった案: 失敗したら worktree の作成を止める（共有はディスクの節約で、無くても作業は進められる）
- **代償**: 失敗した worktree では、今と同じに約 500 MB を使う
- 根拠: Value 5「待つだけで止まらない」（MVV バージョン 11）

### 決定 4: 片付けを cross-refactoring の領域に保つため、マージ済みの作業場所の片付けを `ndf refactor release --merged` に置き、工程「クリーンアップ」のプランから打つ

- **質問**: マージの後のクリーンアップで、cross-refactoring の作業場所をどのコマンドが片付けるか
- **選んだ案**: 既存の片付けのコマンド `ndf refactor release` に `--merged` を足し、このリポジトリの作業場所のうちマージ済みの PR のものをまとめて片付ける。前のバージョンの保存先（`.worktrees/.ndf/`）も集めるので、この変更の前から残る作業場所も最初のクリーンアップで消える。プラン `merged` は `ndf worktree merged` の後に、このコマンドを別のステップで打つ。手順書 `merged` にも同じ 1 行を足す
- 採らなかった案: `ndf worktree merged` の中で片付ける（worktree の領域と cross-refactoring の領域は、子の表で同じ順番 6 にある。「文脈と制約」のとおり、一方から他方を import できない。作業場所の保存先・ロック・状態ファイルの知識を 2 か所に持つことにもなる）
- 採らなかった案: `ndf refactor run` の開始時に、ほかのマージ済みの作業場所を片付ける（cross-refactoring を流さない期間は残り続ける）
- **代償**: マージ 1 回ごとに、クリーンアップの工程で CLI の起動が 1 回増える。作業場所が 1 つでもあれば、GitHub から PR の状態を読む API の呼び出しも 1 回増える。作業場所が 1 つも無いリポジトリでは GitHub を読まずに返すので、増えるのは CLI の起動 1 回だけである
- 根拠: Value 6「使うほど散らからない」・Value 9「1 つのモジュール・クラス・関数が 1 つの責務を持ち」（MVV バージョン 11）

### 決定 5: 人の承認なしに流れる片付けで C4 に当たらないため、作業場所の worktree は NDF の lock を外してから `--force` を使わずに外す

- **質問**: マージ済みの作業場所の worktree を、どう外すか
- **選んだ案**: 外してよい lock だけを外し、`git worktree remove` を `--force` なしで打つ。無視されたファイル（`.venv`・`.cross_refactoring/`）は git がそのまま消す。追跡しているファイルの変更・無視されない未追跡のファイル・push していないコミット・外してよくない lock がある worktree は、外さずに理由を返す。`git worktree remove` は `--force` が無くても、detached HEAD の上の push していないコミットを守らないので、HEAD がほかの参照から届くかを NDF が確かめる。人が `ndf refactor release --pr <番号>` を打てば、今と同じに外せる。2026-12-01 に残っていた worktree 81 個は、どれもこの手順で外せる状態だった（この時点で確かめたのは lock と `git status` だけで、HEAD が届くかは確かめていない）
- **外してよい lock の見分け方**: lock の理由を `parse_holder` で前置きとオーナー（`host=`・`at=`）に分ける。前置きが、片付ける作業場所の PR の作業として NDF が書くものと一致する lock だけを、外してよい lock とする。NDF が書く前置きは `worktree.lock_reason(launch_decide.SKILL, <PR>)` で、`launch_decide.SKILL` は `cross-refactoring` である（例: `ndf cross-refactoring pr4850`）。一致しない lock は外さない。次の表のとおりである

| lock の理由 | 呼び方 | `--merged` での扱い |
| --- | --- | --- |
| lock が無い | — | 外す（変更があれば git が拒むので残す） |
| `ndf cross-refactoring pr<その PR> host=<どのホストでも> at=<時刻>` | その PR の NDF の lock | lock を外してから外す |
| `ndf cross-refactoring pr<その PR>`（オーナーの無い前の形） | その PR の NDF の lock | lock を外してから外す |
| `ndf ` で始まるが、工程か PR の番号が違う | ほかの作業の NDF の lock | 外さない |
| `ndf ` で始まらない・理由が空 | 利用者の lock | 外さない |

- ホスト名で見分けない理由: lock のホスト名はコンテナを作り直すと変わり、2026-12-01 に残っていた lock 80 個のうち 48 個は今と違うホスト名だった（「今の姿」）。ホスト名が違う lock を外さないと、この変更の前から残る作業場所（受け入れ条件 7）の多くが消えない。マージ済みの PR の作業はもう進まないので、その PR の lock はどのホストが掛けたものでも使い終えている。同じ PR を別の実行が使っている間は、手順 3 の PR のロックが取れないので、外さずに残す。PR のロック（`locks/rf<PR>.lock`）は実行の排他で、git の lock とは別である
- 採らなかった案: このホストが掛けた lock だけを外す（コンテナを作り直す前の lock が残り続け、受け入れ条件 7 を満たさない）
- 採らなかった案: 既存の `worktree.release` をそのまま使う（`ndf ` で始まる lock をすべて外し、`--force` を打つ）
- 採らなかった案: `--pr` の片付けと同じに `--force` で外す（承認ゲートを通らない経路で `--force` を打つと C4 に当たる）
- 採らなかった案: マージ後のクリーンアップの退避（`trash.evacuate`）を使う（worktree の領域の部品で、cross-refactoring の領域から読めない。作業場所に退避の要るファイルは残っていなかった）
- **代償**: 変更が残った worktree は人が片付けるまで残る。別のマシンが同じリポジトリをネットワークのファイルシステムで共有し、ファイルの排他ロックがマシンの間で効かない配置では、マージ済みの PR の作業場所を別のマシンの実行が使っていても外しうる
- 根拠: Value 6「戻せない削除は人に確かめてから行う」（MVV バージョン 11）

### 決定 6: 満杯になる前に止め、利用者の開発機を止め続けないため、空きの下限の既定をファイルシステムの大きさの 10% を 5 GiB 以上・20 GiB 以下に収めた値にする

- **質問**: 空きの下限の既定の値をいくつにするか（要求の未決）
- **選んだ案**: ファイルシステムごとに、大きさの 10% を求める。それが 5 GiB を下回れば 5 GiB、20 GiB を上回れば 20 GiB にした値を下限にする（`max(5 GiB, min(大きさの 10%, 20 GiB))`）。割合・最小・最大は、`contracts/limits/` の設定 `worktree.disk-floor` に置く。割合は、既にある割合のキー `ratio`（0 より大きく 1 以下）に 0.1 を書く。最小と最大は、ディスクの量を表すキーが上限の設定のスキーマ（`contracts/schemas/limits.schema.json`）に無いので、`min_gib`（5）と `max_gib`（20）を足す。どちらも 0 以上の数で、説明は「空きの下限の最小・最大の GiB（worktree.disk-floor）」とする。既にある `factor`（1 以上の倍率）と `gib`（テストのスロットのメモリの重み）は意味が違うので使わない。この既定なら、2026-11-30 の 290 GB のボリュームでは空き 20 GiB（約 21.5 GB）を下回った時点で止まる。1 TB のディスクで空きが 80 GB（使用率 92%）の開発機では、下限は 20 GiB で、新しい作業は止まらない
- 採らなかった案: 大きさの 10% と 5 GiB の大きい方にする（上限が無いと、1 TB（約 931 GiB）のディスクでは下限が約 93 GiB になる。マシン全体の使い方で空きが 93 GiB を切っている開発機では、版を上げた直後から worktree の作成とレーンの起動がすべて止まり、NDF の作業では空きが戻らない。STD3 の 10% は専用のノードのための値で、利用者の手元の開発機は適用の範囲の外である）
- 採らなかった案: 決まった量（例: 10 GiB）だけにする（小さなディスクでは、大きさに比べて下限が大きすぎる）
- 採らなかった案: 下限を置かずに満杯の手前（例: 1 GiB）で止める（止めた後も走っている作業がテストと `.venv` で空きを使い、DB の書き込みが落ちうる）
- **代償**: 200 GiB より大きなディスクでは、下限が大きさの 10% より小さくなり、止めた後に走っている作業が使える空きは 20 GiB である。2026-11-30 のように十数個の worktree が同時に動く計画で 20 GiB が足りるかは測っていない（「未確認のまま残ること」）。設定で上げ下げできる
- 作り方: 自前で作る・標準に倣う
- 比べた候補: STD3 / PRD2 / LIB2 / LIB3
- 根拠: Value 3「同じ手順は毎回同じ結果になる」・Value 4「どのプロジェクトでもそのまま使える」（MVV バージョン 11）。STD3（割合だけを採り、上限を足した）

### 決定 7: 下限を利用者が変えられるよう、設定を `.ndf/worktree.json` の `disk.free_floor_gib` に置く

- **質問**: 下限を変える設定をどこに置くか
- **選んだ案**: スキーマと保存先の表を持つ worktree の設定に、キー `disk`（中の `free_floor_gib` は 0 以上の数。0 は確認しない）を足す。空きの確認は同じスキーマの部分で値を確かめ、形が違えば既定の値に置き換えずに止める
- 採らなかった案: テストのスロットの設定 `.ndf/resources.json` に置く（保存先の表とスキーマを持たず、規則 `spec-decl` の外にある）
- 採らなかった案: 環境変数だけで変える（ファイルに残らず、レーンと手で打つコマンドで値が食い違う）
- **代償**: 同じディスクを使う複数のリポジトリが、別々の下限を持ちうる
- 根拠: Value 4「設定か引数を渡せば同じ工程が使える」・Value 11「重複と冗長が無い」（MVV バージョン 11）

### 決定 8: 空きを読めないことで作業を止めないため、読めないディレクトリは警告にして進める

- **質問**: 空きを読めないとき（ディレクトリが無い・権限が無い）に、止めるか進めるか（要求の未決）
- **選んだ案**: ディレクトリが無ければ、在る最も近い親のファイルシステムを読む。それでも読めなければ止めずに進め、worktree の作成は警告に、レーンの起動は `run.log` の 1 行に、読めなかったディレクトリと理由を残す
- 採らなかった案: 読めなければ止める（空きの確認は満杯を防ぐ安全の網で、読めない環境ではすべての作業が止まる）
- **代償**: 読めない環境では、満杯を防げない
- 根拠: Value 5「速く届く」（MVV バージョン 11）

### 決定 9: 止める範囲を新しい作業に絞るため、空きは worktree の作成と行を始める起動の前だけで確かめる

- **質問**: 計画の見回り（読み直しのたび）でも空きを確かめるか（要求の未決）
- **選んだ案**: 確かめるのは、worktree を作る前と、行を始めるレーンの起動の前だけにする。起動を待たせている間は、読み直しのたびに起動を試みるので、そこで確かめ直す
- 採らなかった案: 読み直しのたびに確かめ、起動の予定が無くても知らせる（走っている作業は止めないので、知らせても次にすることが無い）
- **代償**: 走っている作業だけで空きが減っても、新しい作業を始めるまで知らせは出ない
- 根拠: Value 1「人の判断を、読み切れる量の大事な所だけにする」（MVV バージョン 11）

### 決定 10: 空きが戻れば人の手を要らずに続けるため、レーンの起動は待ちにして `disk_low` で知らせ、空きの待ちが無くなれば閉じる

- **質問**: 空きが足りないとき、計画を進める耐久ワークフローはレーンの起動をどう扱い、どう知らせるか
- **選んだ案**: 本数の上限と同じに待ち（理由 `disk`）にし、起動の失敗に数えない。空きで待たせた起動が初めて出た読み直しで、計画のリクエスト `disk_low` を 1 回開く。空きで待たせた起動が無くなった読み直し（空きが戻って起動した・起動する行が無くなった）で閉じる。閉じないと計画が完了しないため、行が無くなったときも閉じる
- 採らなかった案: 起動の失敗（`launch_failed`）として知らせる（人がリクエストを閉じるまで起動し直さず、受け入れ条件 13 を満たさない）
- 採らなかった案: レーンごとに知らせる（原因はマシンのディスク 1 つで、同じ知らせがレーンの数だけ重なる）
- **代償**: リクエストの種類が 1 つ増え、オーガナイザーの手順書に対処を足す
- 根拠: Value 3「同じ手順は毎回同じ結果になる」・Value 1「人の判断を、読み切れる量の大事な所だけにする」（MVV バージョン 11）

### 決定 11: 打ち直せば通る止まりとして扱うため、worktree の作成で止めた理由を `infra_wait` にする

- **質問**: `ndf worktree create` が空きで止まったときの停止理由を何にするか
- **選んだ案**: 停止理由の表の `infra_wait`（基盤の待ち。打ち直しの間隔を置いて再試行する）にし、意味に「ディスクの空きが下限を下回った」を足す。作業マシンのメモリが足りずテストを止めたときと同じ扱いである
- 採らなかった案: `precondition`（人へ戻り、空きが戻っても自動で打ち直さない）
- 採らなかった案: 新しい停止理由を足す（打ち直しの扱いが `infra_wait` と同じで、表の値を増やす理由が無い）
- **使い切った後の再開**: `infra_wait` の打ち直しは 3 回である。間隔は 600 秒・1,200 秒・2,400 秒と延びる（`contracts/limits/cause.infra-wait.json`）。空きが約 70 分のうちに戻らなければ、その工程は `infra_wait` のまま止まる（停止理由の表の `exhausted: step`）。この後の再開は次のとおりにし、自動で待ち続ける仕組みは足さない
  - レーンで走っているスプリントの工程（作業の単位の worktree の作成など）が止まると、レーンの conductor（レーンで工程を進める AI）の手が止まる。レーンの止まりは、既存の知らせ（レーンの生死の判定の `idle_conductor`・`ended`）でオーガナイザーへ届く。オーガナイザーは、空きが下限以上に戻ったことを確かめてから、同じ工程を打ち直す。手順書 `parallel.md` の `disk_low` への対処に、この打ち直しも書く
  - レーンの外で人が打った `ndf worktree create` は、人が空きを戻した後に同じコマンドを打ち直す
  - どちらも、打ち直せば worktree が作られる。止めた記録（ステートマシンの DB の行）を人が手で直す必要は無い。受け入れ条件 13 の「同じ操作を打ち直す」は、この打ち直しに当たる。人の手を要らずに続くのは、決定 10 のレーンの起動だけである
- 採らなかった案: 空きの止まりを打ち直しの回数に数えず、空きが戻るまで工程の中で待ち続ける（走っているレーンが、終わりの見えない待ちで AI のセッションを持ち続ける。走っている作業の途中の待ちは、知らせて打ち直す既存の経路に乗せれば、仕組みを増やさずに済む）
- **代償**: 空きを戻すのに約 70 分より長くかかると、走っているスプリントの工程は、オーガナイザーか人が打ち直すまで止まったままになる
- 根拠: Value 3「同じ手順は毎回同じ結果になる」・Value 11「同じ規則・定数・処理は 1 か所にまとまり」（MVV バージョン 11）

### 決定 12: 3 つの領域から同じ部品を読むため、空きの確認と依存物の共有を保存先の子（PL1）に置く

- **質問**: worktree・cross-refactoring・計画の 3 つの領域が読む部品を、どの子に置くか
- **選んだ案**: `ndf.core.disk_space` と `ndf.core.uv_share` を新設し、子の表の PL1（保存先の解決を持つ子。順番 3）のパッケージに足す。PL1 は、M8・M4・P3 のどれもが先に要る子に挙げているので、3 つの領域のどれからも import できる。PL1 はまだ閉じていない（作り直しを終えた印が付いていない）ので、パッケージを足せる。どちらの部品も保存先（worktree・作業場所・DB・キャッシュ）のファイルシステムを扱う
- 採らなかった案: テストの子（T1。`ndf.testing`）に置く（T1 は閉じた子、つまり作り直しを終えた子で、作業を足すには追補の子（閉じた子を後から直すための、記号の後ろに `+` を付けた子。例: `T1+`）を表に足す必要がある）
- 採らなかった案: 3 つの領域にそれぞれ書く（同じ判定を 3 か所に持つ）
- **代償**: PL1 の責務が、保存先の解決からファイルシステムの空きと依存物まで広がる
- 根拠: Value 9「下の層は上の層を読まず、依存の輪が無い」・Value 11「重複と冗長が無い」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。`uv.lock` を持つリポジトリでは worktree の作成のたびに `uv sync` が走る。`uv.lock` を持たないリポジトリでは依存物の共有は何もしない。空きの確認はリポジトリの種類によらず働く
- **プロジェクトごとに違うもの**: 下限は設定（`.ndf/worktree.json` の `disk.free_floor_gib`）で受ける。`uv sync` で入れる extras と groups は設定（同じファイルの `deps.uv_sync_args`）で受ける。キャッシュの保存先はファイルシステムの配置から決め、設定にしない
- **当たるモード**: すべてのモード（worktree を作る工程と、並列開発計画のレーンの起動）
- **走っているスプリントの中の worktree の作成**: 作業の単位の worktree を作るステップ（`units_invoke.py`）も空きで止まり、`infra_wait` の打ち直しに入る。単位の作業はまだ始まっていないので、コミットしていない変更は失われない。打ち直しを使い切った後は、決定 11 のとおりオーガナイザーか人が打ち直す
- **リリースの worktree**: リリースの工程が作る一時の worktree（`domains/release/`）は空きを確かめない。出している途中のリリースを止めないためである
- **作成の時間**: テストを打つ worktree を作るたびに `uv cache dir` と `uv sync` を 1 回ずつ打つ（2026-12-11 の実測で `uv cache dir` は 1 回 7〜9 ミリ秒、2026-12-01 のこのリポジトリで `uv sync` はキャッシュがあれば 0.3 秒）。新しいマシンでの最初の worktree は、キャッシュへの取得の分だけ作成が遅くなる（同じ日の実測で 0.9 秒）。待つ時間の上限は、2 つの起動を合わせて 600 秒である
- **キャッシュの増え方**: `.ndf/var/uv-cache` は、使ったパッケージのバージョンの数だけ増え、NDF は消さない。増え方は「未確認のまま残ること」に置く
- **同じファイルを触る別の変更**: 計画の判断（`run_decide.py`）と起動の許可（`machine.py`）は並列開発の変更が頻繁に触る。実装は最新の `main` から切る

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス（uv か npm で依存物を入れるサービス） | `uv.lock` があれば依存物の共有が働く。npm だけなら共有は働かない | 設計・設計の検査・cross-review・MVV 判定は今と同じ。worktree の作成とレーンの起動で空きを確かめる | 無し |
| モバイルアプリ（Gradle・CocoaPods などで依存物を入れる） | `uv.lock` を持たないので共有は働かない | 空きの確認だけが働く | 無し |
| 業務文書だけ（依存物を持たない） | 共有は働かない | 空きの確認だけが働く | 無し |

### このリポジトリだけの事情

- このリポジトリのテストのコマンドは `--all-extras` を付けて打つので、`.ndf/worktree.json` に `deps.uv_sync_args: ["--all-extras"]` を書く。下限とキャッシュの保存先は既定のまま動かす

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| 依存物の共有 | worktree ごとの依存物を、同じファイルシステムにあるパッケージのキャッシュからのリンクで作り、ファイルの実体を worktree の数だけ複写しないこと。依存物のディレクトリは worktree ごとに別である | 追加（`ndf-worktree`） |
| 空きの下限 | worktree の保存先とステートマシンの DB の保存先のファイルシステムで、新しい worktree の作成と行を始めるレーンの起動を許す空きの最小の量。既定はファイルシステムの大きさの 10% を 5 GiB 以上・20 GiB 以下に収めた値 | 追加（`ndf-worktree`） |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1・I7 | `uv.lock` を持つ worktree を作ると、worktree と同じファイルシステムのキャッシュを指定して `uv sync --frozen` を打つ（打つコマンドと環境変数を差し替えて確かめる）。既定のキャッシュが同じファイルシステムなら `UV_CACHE_DIR` を渡さない | キャッシュのファイルシステムを比べないように壊す・`UV_CACHE_DIR` を渡さないように壊す |
| 1（設定） | `deps.uv_sync_args` があればその引数を `uv sync --frozen` の後ろに足し、無ければ何も足さない | 引数を固定の値にするよう壊す |
| 1（対象） | cross-refactoring の作業場所では `work` にだけ `uv sync` を打ち、`read/<ランタイム>` には打たない | 読み取り用の worktree にも打つよう壊す |
| 2・3 | worktree ごとに別の `.venv` のパスで用意する（`UV_PROJECT_ENVIRONMENT` を渡さない） | 共有の `.venv` のパスを渡すように壊す |
| 4・I7 | 用意のコマンドは `--frozen` で、その worktree の `uv.lock` を読む（作業ディレクトリが worktree の根） | 作業ディレクトリをメインディレクトリにするよう壊す |
| 5・6 | マージ済みの PR の作業場所は、最終ゲートの記録が空でも `check_failed` でも、`--merged` で worktree が外れ、状態ファイルがログの記録だけになる | 最終ゲートの記録を条件に足すよう壊す |
| 7 | 前のバージョンの保存先（`.worktrees/.ndf/rf<PR>`）の作業場所も集めて片付ける | 今の保存先だけを集めるよう壊す |
| 8 | 開いている PR・マージせずに閉じた PR・状態を読めない PR の作業場所は残し、`result: open` か `kept` で返す | PR の状態を見ずに片付けるよう壊す |
| 9・I5 | PR のロックを別のプロセスが持つ作業場所は残し、理由を返す。利用者の lock・ほかの作業の NDF の lock・追跡しているファイルの変更・push していないコミットを持つ worktree は外さない。その PR の NDF の lock は、別のホスト名でもオーナーの無い前の形でも外す。`--force` を打たない | ロックを待って取るよう壊す・`--force` を足すよう壊す・HEAD の確かめを外すよう壊す・`ndf ` の前置きだけで外すよう壊す・ホスト名で外さないよう壊す |
| 決定 4 | 作業場所が 1 つも無いと、GitHub を読まずに `removed: 0` で返す | 作業場所が無くても PR の状態を読むよう壊す |
| 10・12・I1 | worktree の保存先か DB の保存先のどちらかで空きが下限を下回ると、`git worktree add` を打たずに `infra_wait` で止め、`items` に確かめたディレクトリごとの空き・下限が出る。2 つが同じファイルシステムなら 1 件にまとめる | DB の保存先を確かめないよう壊す |
| 11・12・I2 | 空きが下回ると、行を始める起動は待ちの結果（理由 `disk`）を返し、計画の判断は失敗に数えず `disk_low` を 1 回開く | 待ちを失敗に数えるよう壊す・知らせを読み直しのたびに開くよう壊す |
| 13・I3 | 空きが戻った後の読み直しで起動が打たれ、`disk_low` が閉じる。起動する行が無くなったときも閉じ、計画が完了する | 閉じる条件を消すよう壊す |
| 14 | 空きが下限以上のとき、worktree の作成の結果とレーンの起動の結果が今と同じ | 下限と空きの比べ方を逆にするよう壊す |
| 15・I4 | 続きの起動（回答の後・中止・`/goal` の入れ直し）は、空きが下回っていても打たれる | 続きの起動にも確認を当てるよう壊す |
| 16 | 設定が無ければ既定（大きさの 10% を 5 GiB 以上・20 GiB 以下に収めた値）、設定があればその値、0 なら確認しない | 設定を読まないよう壊す・20 GiB の上限を外すよう壊す |
| 17・I6 | 値が数でない・負なら、worktree の作成は `invalid` で止まり、レーンの起動は `final` の失敗になって理由が出る | 形の違う値を既定に置き換えるよう壊す |
| 決定 3 | `uv sync` が失敗・時間切れになっても、worktree の作成は成功で返り、警告と `kind: uv_share` の `failed` が出る | 失敗で止めるよう壊す |
| 決定 8 | 空きを読めないディレクトリは警告にして進める。無いディレクトリは在る最も近い親を読む | 読めなければ止めるよう壊す |
| 非機能（性能） | 3 つのディレクトリの確認が 1 回あたり 0.1 秒以内に終わる | ディレクトリごとに子のプロセスを起動するよう壊す |

## 子の表の変更

| 記号か表 | 項目 | 変更の前 | 変更の後 |
| --- | --- | --- | --- |
| PL1 | `packages` | `ndf.core.places`・`ndf.domains.places`・`ndf.place_paths` | `ndf.core.places`・`ndf.domains.places`・`ndf.place_paths`・`ndf.core.disk_space`・`ndf.core.uv_share` |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5008 | 実装する | — | `.ndf/worktree.json`、`plugins/ndf/src/ndf/core/disk_space.py`（新設）、`plugins/ndf/src/ndf/core/uv_share.py`（新設）、`plugins/ndf/src/ndf/checks/children.json`、`plugins/ndf/src/ndf/domains/worktree/create.py`、`plugins/ndf/src/ndf/domains/worktree/cli.py`、`plugins/ndf/src/ndf/domains/crossrefactor/workspace.py`、`plugins/ndf/src/ndf/domains/crossrefactor/local_gate.py`、`plugins/ndf/src/ndf/domains/crossrefactor/cli.py`、`plugins/ndf/src/ndf/progress/plan/run.py`、`plugins/ndf/src/ndf/progress/plan/run_decide.py`、`plugins/ndf/src/ndf/progress/plan/run_acts.py`、`plugins/ndf/src/ndf/progress/lane/machine.py`、`plugins/ndf/contracts/domains/locations.json`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/schemas/ndf-settings/worktree.schema.json`、`plugins/ndf/contracts/limits/worktree.disk-floor.json`（新設）、`plugins/ndf/contracts/limits/worktree.uv-share.json`（新設）、`plugins/ndf/contracts/schemas/limits.schema.json`、`plugins/ndf/src/ndf/contracts/limits.py`、`plugins/ndf/contracts/causes/infra_wait.json`、`plugins/ndf/contracts/templates/merged.json`、`plugins/ndf/contracts/schemas/io/worktree.result.schema.json`、`plugins/ndf/contracts/schemas/io/refactor.args.schema.json`、`plugins/ndf/contracts/schemas/io/refactor.result.schema.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/docs/contracts/files.md`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/skills/worktree/SKILL.md`、`plugins/ndf/skills/worktree/references/ndf-settings.md`、`plugins/ndf/skills/merged/SKILL.md`、`plugins/ndf/skills/cross-refactoring/SKILL.md`、`plugins/ndf/skills/cross-refactoring/docs/01-state-and-propose.md`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`docs/glossary/glossary.json`、`docs/glossary.md`、`plugins/ndf/tests/core/test_disk_space.py`（新設）、`plugins/ndf/tests/core/test_uv_share.py`（新設）、`plugins/ndf/tests/domains/worktree/test_worktree_git.py`、`plugins/ndf/tests/domains/crossrefactor/test_refactor_cli.py`、`plugins/ndf/tests/domains/crossrefactor/test_local_gate.py`、`plugins/ndf/tests/progress/test_plan_run.py`、`plugins/ndf/tests/progress/test_lane_machine.py`、`plugins/ndf/tests/progress/test_plan_run_stall.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 実際の並列開発での空きの減り | 2 つ目の `.venv` の減りは 2026-12-01 の実測で 0.8% だった。レーンが並ぶ実際の計画で 10% 以下に収まるかは、リリースの後にこの環境で worktree を 2 つ作って `df` と `du -s` を比べて確かめる（要求仕様書の「リリース後の確認の計画」の条件 1） |
| 前から残る作業場所の状態 | 2026-12-01 には 81 個の worktree がどれも `--force` なしで外せる状態だった。リリースの時点で変更を持つ worktree が増えていれば、その分は残る。リリースの後の最初のクリーンアップで `.worktrees/.ndf/` を見て確かめる（同じ計画の条件 7） |
| `.ndf/var/uv-cache` の増え方 | 依存のバージョンを上げるたびに増えるが、速さは測っていない。リリースの後 1 か月の大きさを `du -s` で測り、増え続けるなら片付けを別の課題にする |
| `uv sync` で解けないリポジトリ | 設定 `deps.uv_sync_args` に互いに衝突する extras や groups を書いた uv のプロジェクトでは `uv sync` が失敗し、決定 3 のとおり共有されない。利用先で起きる割合は、利用先の worktree の作成の警告で分かる |
| 既定の下限の最大 20 GiB で足りるか | 止めた後も、走っている作業はテストと `.venv` で空きを使う。2026-11-30 のように十数個の worktree が同時に動く計画で、20 GiB の残りで満杯にならないかは測っていない。リリースの後、`disk_low` が開いた計画で、閉じるまでの空きの最小を `df` で記録して確かめる |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | uv のキャッシュとリンクの仕組み、ディスクの空きの閾値に事実上の標準がある |
| 主要な製品 | 調べる | パッケージのストアをプロジェクトの間で共有する製品と、空きで処理を止める製品のやり方を比べる |
| ライブラリとサービス | 調べる | 依存物の共有に uv をそのまま使えるか、空きを読むのに標準ライブラリで足りるかを決める |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | uv のキャッシュの説明（Caching） | キャッシュは、uv が操作する Python の仮想環境と同じファイルシステムに置く。違えばリンクできず、遅い複写になる | 決定 1・2 で、worktree と同じファイルシステムのキャッシュを選ぶ | https://docs.astral.sh/uv/concepts/cache/ （2026-12-01） |
| STD2 | uv の設定 `link-mode` | 既定は macOS と Linux で `clone`（コピーオンライトの複製）、Windows で `hardlink`。`symlink` はキャッシュを消すと入れたパッケージが壊れる。コピーオンライトを持たないファイルシステム（この環境の `/work` は ext4）では、既定のままでハードリンクが張られた（2026-12-01 の実測で `_pytest/main.py` のリンク数が 3） | 決定 1 で `link-mode` を変えず、`symlink` を採らない | https://docs.astral.sh/uv/reference/settings/#link-mode ・uv 0.13.9 の `uv help pip install` の `--link-mode`（2026-12-01） |
| STD3 | Kubernetes の Node-pressure Eviction | kubelet の既定のハードの閾値は `nodefs.available<10%`（ほかに `imagefs.available<15%`・`memory.available<100Mi`）。対象は Pod を動かす専用のノードである | 決定 6 で、下限の割合を 10% にする。利用者の開発機は専用のノードではないので、20 GiB の上限を足す | https://kubernetes.io/docs/concepts/scheduling-eviction/node-pressure-eviction/ （2026-12-01） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | pnpm | パッケージのストアからプロジェクトへハードリンクを張る。ストアはプロジェクトと同じファイルシステムに置き、置けなければそのファイルシステムのマウント位置に別のストアを作る | 決定 1 のリンクで共有する形と、決定 2 のファイルシステムごとにキャッシュを選ぶ形 | https://pnpm.io/faq ・ https://pnpm.io/settings/store （2026-12-01） |
| PRD2 | NDF のテストのスロット（このリポジトリ） | メモリの下限を全体の 10% と 2 GiB の大きい方にし（earlyoom の既定に揃える）、誤った設定は既定へ落とさず止める | 決定 6 の「割合と最小の大きい方」と、決定 7 の形の違う値を止める扱い | `plugins/ndf/src/ndf/testing/limits.py` の `default_limits`・`load_limits`（2026-12-01） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | uv | 0.13.9（この環境） | MIT OR Apache-2.0 | 確かめられなかった | 無し | 満たす。同じファイルシステムのキャッシュで、2 つ目の `.venv` の空きの減りが 0.8% だった | `uv --version`・https://pypi.org/project/uv/ （2026-12-01） |
| LIB2 | Python 標準ライブラリ `shutil.disk_usage` | Python 3.14.4（この環境） | PSF | — | 無し | 満たす。Unix と Windows で使え、1 回 0.028 ミリ秒だった | https://docs.python.org/3/library/shutil.html ・`python3 -c 'import shutil; shutil.disk_usage("/work")'`（2026-12-01） |
| LIB3 | psutil の `disk_usage` | 7.2.2（根の `pyproject.toml` の `procs`） | BSD-3-Clause | 確かめていない | 確かめていない | 満たすが、標準ライブラリで足りるため依存を足さない | `pyproject.toml`（2026-12-01） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| uv の最新のリリースの日付 | 検索「uv pypi release history astral license MIT Apache」 | 検索結果は PyPI の古いキャッシュ（0.11.31 まで）だけで、0.13.9 以降の日付を読めなかった |
| psutil の最新のリリースの日付 | 試していない | 依存を足さないと決めたため |

調べた量: 候補 8 件・取得の試み 5 回。
