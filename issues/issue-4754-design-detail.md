# cross-review: push の直後に読んだ PR の head が古いときに、GitHub の反映を待って読み直す詳細設計（#4754）

元の設計書: [issue-4754-design.md](./issue-4754-design.md)

## モジュールマップ

```text
plugins/ndf/
├── contracts/limits/
│   └── cross-review.pr-head-catch-up.json *   # 読み直しの回数・間隔・実経過の上限
├── src/ndf/adapters/
│   └── github.py                               # repository に時間の上限を渡せるようにする
├── src/ndf/domains/crossreview/
│   ├── threads.py                              # スレッドの一覧に期限と古い head での打ち切りを足す
│   ├── carry.py                                # read_prior を 2 つに分ける
│   ├── reviewed_pr.py                          # 祖先の確かめと読み直しの繰り返しを足す
│   └── drive.py                                # 起動の始めの読み込みの順序を変える
└── tests/domains/crossreview/
    └── test_crossreview_pr_head_catch_up.py *  # 受け入れ条件 1〜5 と働く範囲
```

依存の向き（変更後）: `drive.py` が `carry.py` と `reviewed_pr.py` を読む。`reviewed_pr.py` は `carry.py`（読んだ結果の型 `Prior`）と `contracts.limits` を読む。`carry.py` は `reviewed_pr.py` を読まないので循環しない。どれも cross-review の子 M5 の中で、依存の向きの表（`plugins/ndf/src/ndf/checks/children.json`）の子をまたがない。

分け方の理由: 決定 3 で、スレッドと head を読む前半と PR コメントを読む後半を `carry.py` の別の関数にする。一致の判定（`seen`・`why_unread`）は既に `reviewed_pr.py` にある。そこで、読み直すかの判定と繰り返しも同じモジュールに置き、`drive.py` は順序を組むだけにする。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/contracts/limits/cross-review.pr-head-catch-up.json` | 新設 | 読み直しの回数（`attempts`: 6）・間隔（`interval`: 10 秒）・最初の読み込みからの実経過の上限（`budget`: 120 秒）と読み手（`read_by`: `ndf.domains.crossreview.reviewed_pr`）を持つ | — | — | — |
| `plugins/ndf/src/ndf/adapters/github.py` | 変更 | GraphQL の `repository` の照会に、時間の上限の秒を渡せるようにする | — | クラス `GitHub` | `repository`（引数 `timeout: Optional[float] = None` を足す。既存の `_limited_to` を使う） |
| `plugins/ndf/src/ndf/domains/crossreview/threads.py` | 変更 | スレッドの一覧を、期限の内でだけ読み、最初のページの head が古ければ後続のページを読まずに返す | `adapters.github` | クラス `GitHubPort`・`Reader`、関数 `patient` | `open_threads`（引数 `window: Optional[Window] = None` を足す）、`_thread_nodes`（同じ）、`patient`（引数 `until`・`clock` を足す）、`Window`（新設）、`HeadMoved`（新設） |
| `plugins/ndf/src/ndf/domains/crossreview/carry.py` | 変更 | 引き継ぎの材料を、スレッドと head・PR コメントの 2 回に分けて読む | `threads`、`prior_decide` | モジュール `carry` | `read_threads`（新設）、`read_comments`（新設）、`read_prior`（削除） |
| `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py` | 変更 | 読んだ head が手元の先頭の祖先なら、上限まで間隔を空けて読み直す | `carry`、`store`、`contracts.limits`、`tenacity` | モジュール `reviewed_pr` | `must_check`（新設）、`behind`（新設）、`catch_up`（新設）、`why_unread`（確認が必要かの条件を `must_check` に分けるだけ） |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 変更 | 起動の始めに、対象のリポジトリの確かめ → 読み直し → 一致の判定 → PR コメントの順で進める | `carry`、`reviewed_pr` | モジュール `drive` | `drive`（変更）、`_drive_rounds`（変更） |
| `plugins/ndf/tests/domains/crossreview/test_crossreview_pr_head_catch_up.py` | 新設 | 元の設計書のテスト設計の表の 7 行を確かめる | `drive`、`reviewed_pr`、`carry` | — | — |

設計の結果に無いファイルを 1 つ直す。`plugins/ndf/tests/domains/crossreview/test_crossreview_finish.py` は `carry.read_prior` を差し替えて呼んでいる。差し替える先を `carry.read_threads` と `carry.read_comments` に変える。

## 引き継ぎの材料の読み込み（carry）

満たす決定: 決定 3、受け入れ条件 1

分け方の理由: 決定 3。読み直しで回すのはスレッドと head だけで、PR コメントは一致の後に 1 回だけ読む。2 つを 1 つの関数の引数で切り替える形にすると、呼ぶ側の順序（読み直し → 一致の判定 → コメント）が関数の中に隠れる。そのため関数を分ける。`read_prior` は呼び手が `drive._drive_rounds` だけなので消し、2 つの関数を残す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `read_threads` | `plugins/ndf/src/ndf/domains/crossreview/carry.py` | 新設 | `read_threads(prs: Optional[threads.Reader], warnings: list[str], window: Optional[threads.Window] = None) -> Prior` | PR のスレッドの一覧と、同じ応答から読んだ PR を `Prior(threads, (), pr)` で返す。読めなければ注意を `warnings` に足し、スレッドは空にする。`window` は `prs.open_threads` へそのまま渡す（下の「スレッドの一覧の期限と打ち切り」） |
| `read_comments` | `plugins/ndf/src/ndf/domains/crossreview/carry.py` | 新設 | `read_comments(prs: Optional[threads.Reader], warnings: list[str]) -> list[prior_decide.Remark]` | PR コメントを読む。読めなければ注意を `warnings` に足して空を返す |

- `read_threads`
  - 事後条件: `prs` が None なら `Prior()`。スレッドの一覧の続きを読めなくても、最初の応答で読めた PR は `pr` に入る（今の `read_prior` と同じ。#3780）
  - 副作用: GitHub の GraphQL の読み込み（`prs.open_threads()`。スレッドの一覧のページの数だけ）
- `read_comments`
  - 副作用: GitHub の REST の読み込み（`prs.comments()`。一覧のページの数だけ）

### スレッドの一覧の期限と打ち切り（threads）

読み直しの 1 回の読み込みは、2 つの条件で途中で終える。1 つは実経過の期限で、受け入れ条件 3 の 2 分を待ちの合計でなく実際の経過で守るためである。もう 1 つは古い head で、捨てる一覧の後続ページに GitHub の要求を使わないためである（Value 2）。この 2 つを、読み込みの窓 `Window` として `open_threads` に渡す。

| 名前 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `Window` | 新設 | `NamedTuple(until: float, clock: Callable[[], float], keep: Callable[[Optional[ReadPr]], bool])` | 読み込みの期限（`clock` の値で表す時刻）と、最初のページの PR を見て後続のページを読むかを決める関数を持つ |
| `HeadMoved` | 新設 | `Exception` の子 | 1 回の読み込みの途中のページで、head が最初のページと変わったことを示す |
| `GitHubPort.open_threads` | 変更 | `open_threads(window: Optional[Window] = None) -> list[prior_decide.Thread]` | `window` が None なら今と同じ。あれば下の規則で読む |
| `patient` | 変更 | `patient(call, errors, sleep=time.sleep, block=None, until: Optional[float] = None, clock: Callable[[], float] = time.monotonic) -> T` | 二次レート制限の待ちの後の時刻が `until` を超えるなら、待たずに失敗をそのまま送る。`until` が None なら今と同じ |

`window` があるときの `open_threads` の規則:

1. 各ページの要求の前に、残り時間 `window.until - window.clock()` を求める。0 以下なら要求せずに `errors`（「PR の head の読み直しの期限を過ぎた」）を送る。正なら、その秒を時間の上限として `hub.repository(..., timeout=<残り時間>)` で要求する。要求は `patient(..., until=window.until, clock=window.clock)` で包む。二次レート制限からの回復を待つ場合も、期限を超えて待たない
2. 最初のページの応答で `read_pr()` が決まったら、`window.keep(read_pr())` を呼ぶ。偽（head が古い・一致しない）なら、後続のページを要求せずに、それまでのスレッドを返す。呼び手はこの回の一覧を使わず、`read_pr()` だけで判定する
3. 2 ページ目からの応答の head が最初のページと違えば、`HeadMoved` を送る。一覧が 2 つの時点の混ざったものになり、どの head の時点のスレッドかが決まらないためである

`_ahead`（`--base` の起動が先に読んだ一覧）が残っていれば、今と同じくそれを返す。この一覧は同期の前の 1 回の読み込みなので、`catch_up` の 1 回目として扱う。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_threads` | スレッドを読めない | 認証・通信・二次レート制限で `threads.patient` が諦めた | `prs.open_threads()` の例外 | 注意に載せ、スレッドを空にして続ける（今の文「PR のスレッドを読めない（前の実行が残した未解決の指摘を引き継がない）」） | 結果の `warnings` | 状態を書かないので後始末は無い。打ち直せる |
| `read_comments` | PR コメントを読めない | 同上 | `prs.comments()` の例外 | 注意に載せ、空にして続ける（今の文と同じ） | 結果の `warnings` | 同上 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read_threads` | `carry.read_prior` の前半 | `carry.py` を読んだ | 使う。前半をそのまま移す |
| `read_comments` | `carry.read_prior` の後半、`carry.read_reviews` | 同上 | 使う。後半をそのまま移す。`read_reviews` はレビューコメントとレビュー本文を読む別の関数で、相手役を起動する直前に読むので合わせない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_threads` | スレッドと PR を返し、`comments` は空 | `prs` が None で `Prior()` | 一覧の続きで失敗しても、最初の応答の PR を返して注意を 1 件足す |
| `read_comments` | PR コメントを返す | `prs` が None で空 | 読めないと注意を 1 件足して空 |

## 読み直しの判定と繰り返し（reviewed_pr）

満たす決定: 決定 1、決定 2、決定 4、受け入れ条件 1・2・3・4・5、不変条件 I1・I2

分け方の理由: 読み直すかの条件は 2 つに分かれる。読んだ PR の確認が必要な起動か（`must_check`）と、読んだ head が手元の先頭の祖先か（`behind`）である。前者は今の `why_unread` の条件をそのまま切り出したものである。`why_unread` と `catch_up` の両方が呼ぶ（同じ条件を 2 か所に書かない）。後者は Git を起動するので、前者が偽の起動では呼ばない。繰り返しは決定 4 のとおり tenacity の `Retrying` で `catch_up` に書く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `must_check` | `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py` | 新設 | `must_check(run: Run) -> bool` | 読んだ PR の確認が必要な起動か（`run.cfg.check_pr` が真か、状態に対象のリポジトリの記録が無い）を返す |
| `behind` | `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py` | 新設 | `behind(run: Run, pr: Optional[threads.ReadPr]) -> bool` | 次の 3 つがすべて成り立つときに真を返す。(1) 読んだ PR の head ブランチがレビューするブランチである。(2) head が手元の先頭（`run.synced_head` か `run.sent`）と違う。(3) head がそのどちらかの祖先である |
| `catch_up` | `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py` | 新設 | `catch_up(run: Run, read: Callable[[list[str], Optional[threads.Window]], carry.Prior], sleep: Callable[[float], None], clock: Callable[[], float]) -> carry.Prior` | `read` を 1 回呼び、確認が必要な起動で `seen` が None かつ `behind` が真の間だけ、方針 `cross-review.pr-head-catch-up` の間隔を空けて読み直し、最後に読んだ結果を返す。最初の読み込みの前に期限（`clock()` に `budget` を足した時刻）を決め、各回の読み込みに窓 `Window(期限, clock, keep)` を渡す |
| `drive` | `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 変更 | `drive(cfg, launch=agents.run_agent, reader_for=None, clean=run_log.redact, ci_for=None, sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> Outcome` | 待ちの関数 `sleep` と時計 `clock` を受け、`_drive_rounds` へ渡す（ほかは変えない） |
| `_drive_rounds` | `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 変更 | `_drive_rounds(run: _Run, launch: Launcher, reader_for: Optional[carry.ReaderFor], sleep: Callable[[float], None], clock: Callable[[], float]) -> Outcome` | 起動の始めの読み込みを、対象のリポジトリの確かめ → `catch_up` → `seen`・`why_unread` → `read_comments` の順にする |

- `catch_up`
  - 事前条件: `run.synced_head` と `run.sent` は同期の後の値である（`drive._start` の後に呼ぶ）
  - 事後条件: 返す `Prior` は最後の読み込みの結果である。2 回目からの読み込みでスレッドを読めなかったときは、その回の `pr` を None にして返す。`read` が足した注意は、最後の読み込みの分だけを `run.warnings` に足す。上限まで読み直しても `behind` が真のままなら、上限まで待ったことを示す注意を 1 件足す
  - 窓の `keep`: 確認が必要な起動では、`seen` が PR を返すとき（一致）だけ真にする。一致しない回は最初のページで読み込みを終え、後続のページを要求しない。確認が不要な起動では常に真にする（今と同じく一覧を最後まで読む）
  - 実経過の期限: 最初の読み込みの直前に `until = clock() + budget` を決める。読み込みの要求と二次レート制限の待ちは、窓を通して `until` を超えない（上の「スレッドの一覧の期限と打ち切り」）。読み直しの待ちの前に `clock() + interval` が `until` を超えるなら、待たずに上限に達したものとして終える。このため、最初の読み込みから返るまでの実経過は `budget`（120 秒）を超えない。期限を過ぎて読み込みが失敗した回は、スレッドを読めなかった回と同じく `pr` を None にして返す
  - 途中で head が変わった回（`HeadMoved`）: その回の一覧を捨て、読み直しの 1 回に数えて、上限と期限の内で次の回を読む。上限か期限に達したら、最後に読んだ head で今と同じ理由の文を作る
  - 副作用: 次の 3 つ
    - `read` の呼び出しを最大 `attempts + 1` 回。GitHub の GraphQL の要求は、一致した回だけスレッドの一覧のページの数で、一致しない回は 1 回である
    - `behind` の Git の起動を読み込みごとに 1 か 2 回
    - `sleep(interval)` を最大 `attempts` 回（期限に届くなら、それより少ない）
- `behind`
  - 副作用: Git の起動（`merge-base --is-ancestor` を、`run.synced_head` と `run.sent` が同じなら 1 回、違えば最大 2 回）
- `_drive_rounds`
  - 事後条件: 確認が必要な起動で、最後に読んだ PR が一致しなければ、今と同じ理由の文で `DriveStopped("precondition")` を送る。一致したか確認が不要なら、PR コメントを 1 回読んで今と同じく進む

`catch_up` の読み込みの関数は、注意の並びを引数で受ける。読み直しのたびに同じ注意（スレッドを読めない）が重ならないよう、回ごとに新しい並びへ書かせ、最後の回の分だけを残すためである。

2 回目からの読み込みでスレッドを読めなかったときに `pr` を None にするのは、`threads.GitHubPort` が前の回に読んだ head を持ち続けるためである。そのままだと、読めなかった回でも前の回の古い head で読み直しを続ける。None にすれば `why_unread` が「PR のスレッドと head を読めない」で止め、設計書の「影響と危険」の扱いになる。1 回目は今の `read_prior` と同じく、一覧の続きを読めなくても最初の応答の PR を使う（#3780）。

`drive` に `sleep` と `clock` を足すのは、テストが待ちと時計を差し替えて実際に待たないためである（要求仕様書の「検証手段」）。読み込みそのものが時間を使う場合は、差し替えた GitHub の応答が差し替えた時計を進めて確かめる。CLI（`crossreview/cli.py`・`docrebuild/cli.py`・`crossrefactor/cli.py`）は渡さずに既定の `time.sleep` を使う。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `behind` | 祖先かを確かめられない | head が手元に無いコミット（Git の終了コード 128）・壊れた参照 | `Git.is_ancestor` の `GitError` | 偽を返す（祖先でないものとして読み直さない。決定 1） | 今と同じ理由の文で止まる（`why_unread`） | 状態を書かないので後始末は無い。打ち直せる |
| `catch_up` | 2 回目からの読み込みでスレッドを読めない | 認証・通信・二次レート制限 | `read` が足した注意 | その回の `pr` を None にして繰り返しを終える | 「PR のスレッドと head を読めない」で `precondition`（今の文）。注意に読めなかった理由が載る | 同上 |
| `catch_up` | 期限を過ぎた | GitHub の応答か二次レート制限からの回復が遅く、最初の読み込みから `budget` 秒に達した | 窓の残り時間が 0 以下、または読み直しの待ちが期限を超える | 次の回を読まずに終える。読み込みの途中なら、その回の `pr` を None にする | 上限まで読み直したときと同じ注意と理由の文で `precondition`。注意の待った秒は実経過の秒にする | 同上 |
| `catch_up` | 読み込みの途中で head が変わった | 読んでいる間に GitHub が push を反映した | `HeadMoved` | その回の一覧を捨て、読み直しの 1 回に数えて次の回を読む | 次の回が一致すればレビューを始める | 同上 |
| `catch_up` | 上限まで読み直しても祖先のまま | GitHub の反映が 60 秒より遅れた | 繰り返しの回数が `attempts + 1` に達した | 最後に読んだ結果を返し、注意「PR の head が手元の先頭の祖先のまま、<attempts> 回読み直しても（<attempts × interval> 秒待っても）GitHub に反映されなかった」を足す | 今と同じ理由の文に、この注意が続けて載る（`precondition`） | 同上 |
| `catch_up` | 方針の値を読めない | 方針のファイルの欠け・形の誤り | `limits.value` の例外 | そのまま送る（ほかの方針を読む関数と同じ扱い） | トレースバック | 方針を直せば打ち直せる |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `catch_up` | 確認が不要な起動（`must_check` が偽） | 1 回だけ読んで返す（`behind` を呼ばない） |
| `catch_up` | 確認が必要・`seen` が PR を返す | 1 回で返す（待たない。受け入れ条件 5） |
| `catch_up` | 確認が必要・`seen` が None・`behind` が偽 | 1 回で返す（待たない。受け入れ条件 4） |
| `catch_up` | 確認が必要・`seen` が None・`behind` が真・上限に達していない | `interval` 秒待って読み直す |
| `catch_up` | 確認が必要・`seen` が None・`behind` が真・上限に達した | 最後の結果を返し、上限まで待った注意を足す（受け入れ条件 2） |

- 繰り返しの終わる条件: tenacity の `stop_after_attempt(attempts + 1)`（決定 2 の「回数の数え方」）と、期限の条件（次の待ちの後の時刻 `clock() + interval` が期限を超える）のどちらか。期限の条件は差し替えた `clock` で判定する関数を `stop` に `|` で足す（tenacity の `stop_after_delay` は自前の時計を使い、テストで差し替えられないため）。`retry_if_result` で上の表の 4 行目と途中で head が変わった回だけを再試行にし、上限に達した後は `retry_error_callback` で最後の結果を返す
- 計算量の注意: 一致した回の読み込みはスレッドの一覧のページの数だけ GraphQL を呼ぶ（決定 3 の代償）。一致しない回は最初のページの 1 回で終える

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `cross-review.pr-head-catch-up` の `attempts` | 設定値 | `plugins/ndf/contracts/limits/cross-review.pr-head-catch-up.json` | 6 |
| `cross-review.pr-head-catch-up` の `interval` | 設定値 | 同上 | 10（秒） |
| `cross-review.pr-head-catch-up` の `budget` | 設定値 | 同上 | 120（秒。最初の読み込みからの実経過の上限。受け入れ条件 3 の 2 分） |
| `CATCH_UP` | 定数（方針の名前） | `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py` | `"cross-review.pr-head-catch-up"` |

値の根拠は決定 2 にある。コードは方針の名前だけを持ち、回数と間隔の値をコードにコピーしない。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `catch_up` | 上限まで待ったことを示す注意（回数と待った秒） | 結果 JSON の `warnings`（`run.warnings`）。止まるときは理由の文に続けて載る | 読んだ PR のスレッドの本文 |

上限まで待った停止の回数を、リリースの後にこの注意の文で数える（設計書の「未確認のまま残ること」）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `must_check` | `reviewed_pr.why_unread` の条件 | `reviewed_pr.py` を読んだ | 使う。`why_unread` の条件を切り出し、`why_unread` もこれを呼ぶ |
| `behind` | `Git.is_ancestor`、`reviewed_pr.seen` | `grep -n 'def is_ancestor' plugins/ndf/src/ndf/adapters/git.py` | `is_ancestor` を使う。`seen` の head ブランチの確かめと同じ条件を持つ |
| `catch_up` | tenacity の `Retrying`（`progress/store.py` の `approval_lock_after_answer`、`adapters/notify.py` の `_retrying`）、`release/tagging.py` の `_await_bump_pull` | `grep -rn 'Retrying' plugins/ndf/src` | tenacity を使う（決定 4）。`_await_bump_pull` の `for` と `sleep` の形は使わない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `catch_up` | 1 回目に祖先、2 回目に一致: 待ち 1 回で一致した PR を返す（受け入れ条件 1）。祖先の回は、スレッドの一覧が 2 ページあっても 1 ページ目の要求だけで終える | 祖先のまま: 読み込み 7 回・待ち 6 回で、上限まで待った注意が 1 件（受け入れ条件 2・I2）。1 回目に一致: 待ち 0 回（受け入れ条件 5）。差し替えた応答が 1 回ごとに時計を 20 秒進めると、最初の読み込みから 120 秒を超える前に読み直しを終える（受け入れ条件 3）。2 ページ目で head が変わった回は捨てて次の回を読む | 2 回目でスレッドを読めない: `pr` が None で終わり、注意はその回の分だけ。二次レート制限の待ちが期限を超える回は、待たずに `pr` が None で終わる |
| `behind` | 同期した先頭の祖先・送り直した先頭の祖先で真 | head が手元の先頭と同じなら偽 | 手元に無いコミット・別の head ブランチで偽（受け入れ条件 4） |
| `must_check` | `--reviewed-pr-out` か `--follow-base` の起動で真 | 状態に対象のリポジトリが無い起動で真 | — |
| `_drive_rounds` | 一致の後に PR コメントを 1 回だけ読む（受け入れ条件 1） | 確認が不要な起動は祖先でも待たずに進む（働く範囲） | 対象のリポジトリが分からず保存済みのラウンドがある状態は、読み込みの前に `store.target_unknown` で止まる（働く範囲） |
| 方針のファイル | `attempts × interval` と `budget` が 120 秒以下（受け入れ条件 3） | — | — |
| `GitHubPort.open_threads` | `window` が None なら今と同じく最後のページまで読む | `keep` が偽なら 2 ページ目を要求しない。各ページの要求に残り時間が時間の上限として渡る | 期限を過ぎていれば要求せずに失敗。2 ページ目で head が変われば `HeadMoved` |
| `patient` | `until` が None なら今と同じ | 待ちの後の時刻がちょうど `until` なら待つ | 待ちの後の時刻が `until` を超えるなら待たずに失敗を送る |
