# cross-review: push の直後に読んだ PR の head が古いときに、GitHub の反映を待って読み直す詳細設計（#4754）

元の設計書: [issue-4754-design.md](design.md)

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
│   └── drive.py                                # 起動の始めの読み込みの順序と、期限を決める時点を変える
└── tests/domains/crossreview/
    └── test_crossreview_pr_head_catch_up.py *  # 受け入れ条件 1〜5 と働く範囲
```

依存の向き（変更後）: `drive.py` が `carry.py` と `reviewed_pr.py` を読む。`reviewed_pr.py` は `carry.py`（読んだ結果の型 `Prior`）と `contracts.limits` を読む。`carry.py` は `reviewed_pr.py` を読まないので循環しない。依存の向きの表（`plugins/ndf/src/ndf/checks/children.json`）は、パッケージをまとまり（表では「子」と呼び、名前を付ける）に分け、まとまりの間で読んでよい向きを決めている。ここで変えるモジュールは、どれも cross-review のまとまり（`domains/crossreview/` を持つ子。表での名前は M5）の中にあり、まとまりをまたぐ読み込みを足さない。

分け方の理由: 決定 3 で、スレッドと head を読む前半と PR コメントを読む後半を `carry.py` の別の関数にする。一致の判定（`seen`・`why_unread`）は既に `reviewed_pr.py` にある。そこで、読み直すかの判定と繰り返しも同じモジュールに置き、`drive.py` は順序を組むだけにする。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/contracts/limits/cross-review.pr-head-catch-up.json` | 新設 | 読み直しの回数（`attempts`: 6）・間隔（`interval`: 10 秒）・最初の読み込みからの実経過の上限（`budget`: 120 秒）と読み手（`read_by`: `ndf.domains.crossreview.reviewed_pr`）を持つ | — | — | — |
| `plugins/ndf/src/ndf/adapters/github.py` | 変更 | GraphQL の `repository` の照会に時間の上限の秒を渡せるようにする。あわせて、期限を過ぎたら初回の送信も再送もしない読み書きの口を返す `within` を足す | `github_limits` | クラス `GitHub` | `repository`（引数 `timeout: Optional[float] = None` を足す。既存の `_limited_to` を使う）、`within`（新設） |
| `plugins/ndf/src/ndf/adapters/github_limits.py` | 変更 | githubkit の再送の判断に、サーバーの誤り（5xx）の再送も残り時間で止める選択を足し、期限切れの例外を置く | — | クラス `RetryWithin`・`Expired` | `RetryWithin.__init__`（引数 `every: bool = False` を足す）、`RetryWithin.__call__`（変更）、`Expired`（新設）、`deadline_client`（新設。既存の `_ThenCall` を使う） |
| `plugins/ndf/src/ndf/domains/crossreview/threads.py` | 変更 | スレッドの一覧を、期限の内でだけ読み、最初のページの head が古ければ後続のページを読まずに返す。1 回の読み込み全体を絶対期限で打ち切る `bounded` を持つ | `adapters.github` | クラス `GitHubPort`・`Reader`、関数 `patient` | `open_threads`（引数 `window: Optional[Window] = None` を足す）、`base`（同じ）、`_thread_nodes`（同じ）、`patient`（引数 `until`・`clock` を足す）、`Window`・`HeadMoved`・`bounded`（新設）。`Expired` は `adapters/github_limits.py` に新設し、`threads` は読み込んで使う |
| `plugins/ndf/src/ndf/domains/crossreview/carry.py` | 変更 | 引き継ぎの材料を、スレッドと head・PR コメントの 2 回に分けて読む | `threads`、`prior_decide` | モジュール `carry` | `read_threads`（新設）、`read_comments`（新設）、`read_prior`（削除） |
| `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py` | 変更 | 読んだ head が手元の先頭の祖先なら、上限まで間隔を空けて読み直す | `carry`、`store`、`contracts.limits`、`tenacity` | モジュール `reviewed_pr` | `must_check`（新設）、`behind`（新設）、`catch_up`（新設）、`_merge_target`（変更。期限を受ける）、`synced_base`（同じ）、`why_unread`（確認が必要かの条件を `must_check` に分けるだけ） |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 変更 | 起動の始めに、対象のリポジトリの確かめ → 読み直し → 一致の判定 → PR コメントの順で進める。同期の前に PR を読む起動では、その読み込みの直前に読み直しの期限を決める | `carry`、`reviewed_pr` | モジュール `drive` | `drive`（変更）、`_start`（変更）、`_drive_rounds`（変更）、`_Run`（欄 `catch_up_until` を足す） |
| `plugins/ndf/tests/domains/crossreview/test_crossreview_pr_head_catch_up.py` | 新設 | 元の設計書のテスト設計の表の 8 行（受け入れ条件 1〜5・決定 3・働く範囲の 2 行）を確かめる | `drive`、`reviewed_pr`、`carry` | — | — |

設計の結果に無いファイルを 1 つ直す。`plugins/ndf/tests/domains/crossreview/test_crossreview_finish.py` は `carry.read_prior` を差し替えて呼んでいる。差し替える先を `carry.read_threads` と `carry.read_comments` に変える。

## 引き継ぎの材料の読み込み（carry）

満たす決定: 決定 3、受け入れ条件 1

分け方の理由: 決定 3。読み直しで回すのはスレッドと head だけで、PR コメントは一致の後に 1 回だけ読む。2 つを 1 つの関数の引数で切り替える形にすると、呼ぶ側の順序（読み直し → 一致の判定 → コメント）が関数の中に隠れる。そのため関数を分ける。`read_prior` は呼び手が `drive._drive_rounds` だけなので消し、2 つの関数を残す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `read_threads` | `plugins/ndf/src/ndf/domains/crossreview/carry.py` | 新設 | `read_threads(prs: Optional[threads.Reader], warnings: list[str], window: Optional[threads.Window] = None) -> Prior` | PR のスレッドの一覧と、同じ応答から読んだ PR を `Prior(threads, (), pr)` で返す。読めなければ注意を `warnings` に足し、スレッドは空にする。`HeadMoved` と `Expired` は受けずに、そのまま呼び手へ送る。`window` は `prs.open_threads` へそのまま渡す（下の「スレッドの一覧の期限と打ち切り」） |
| `read_comments` | `plugins/ndf/src/ndf/domains/crossreview/carry.py` | 新設 | `read_comments(prs: Optional[threads.Reader], warnings: list[str]) -> list[prior_decide.Remark]` | PR コメントを読む。読めなければ注意を `warnings` に足して空を返す |

- `read_threads`
  - 事後条件: `prs` が None なら `Prior()`。スレッドの一覧の続きを読めなくても、最初の応答で読めた PR は `pr` に入る（今の `read_prior` と同じ。#3780）
  - 例外: `HeadMoved` と `Expired` を送る。今の `read_prior` は一覧の読み込みの例外をすべて注意に変えるが、この 2 つは注意に変えない。`HeadMoved` を注意に変えると、`catch_up` は読み直せる回を「スレッドを読めない」回と見分けられず、`precondition` で止めてしまう。`Expired` を注意に変えると、最初のページで一致した PR と空の一覧が返り、期限を過ぎたのに一致した head だけでレビューが始まってしまう。そのため、ほかの例外を受ける節より前で、この 2 つを受けずに送る
  - 副作用: GitHub の GraphQL の読み込み（`prs.open_threads()`。スレッドの一覧のページの数だけ）
- `read_comments`
  - 副作用: GitHub の REST の読み込み（`prs.comments()`。一覧のページの数だけ）

### スレッドの一覧の期限と打ち切り（threads）

この設計では、読み直しの 1 回の読み込みを、実経過の期限と古い head の 2 つの条件で途中で終える。期限は、受け入れ条件 3 の 2 分を、待ちの合計でなく実際の経過で守るためにある。古い head での打ち切りは、捨てる一覧の後続ページに GitHub の要求を使わないためにある（Value 2）。期限と打ち切りの条件は、読み込みの窓 `Window` として `open_threads` に渡す。窓を渡すのは、読んだ PR の確認が必要な起動の読み込みだけである。確認が不要な起動は、`window=None` で今と同じく 1 回だけ、一覧を最後まで読む（`reviewed_pr` の節の `catch_up`）。

| 名前 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| `Window` | 新設 | `NamedTuple(until: float, clock: Callable[[], float], keep: Callable[[Optional[ReadPr]], bool])` | 読み込みの期限（`clock` の値で表す絶対時刻）と、最初のページの PR を見て後続のページを読むかを決める関数を持つ |
| `Expired` | 新設（`adapters/github_limits.py` に置き、`threads` は読み込んで使う。送信の直前の確かめが GitHub を扱う層にあるため） | `Exception` の子 | 期限を過ぎたので、要求を送らなかったか、読み込みを待つのをやめたことを示す。`read_threads` はこの例外を受け止めずに呼び手へ送出する（raise。この節の「送る」は例外の送出を指し、GitHub への要求の送信は「送信」と書く）。`catch_up` は、内側（送信の直前の確かめ）が送出したものも、外側（`bounded`）が送出したものも、同じ停止に変える |
| `HeadMoved` | 新設 | `Exception` の子。欄 `first: ReadPr`・`last: ReadPr` | 1 回の読み込みの途中のページで、head が最初のページと変わったことを示す。最初のページと、変わったページで読んだ PR を持つ。読み込みの失敗とは別の例外で、`read_threads` は受けずに呼び手へ送る |
| `bounded` | 新設 | `bounded(until: float, clock: Callable[[], float], call: Callable[[], T]) -> T` | `call` を daemon のスレッドで動かし、`until - clock()` 秒だけ終わりを待つ。終わればその結果か例外を返す。期限までに終わらなければ、待つのをやめて `Expired` を送る |
| `GitHubPort.open_threads` | 変更 | `open_threads(window: Optional[Window] = None) -> list[prior_decide.Thread]` | `window` が None なら今と同じ。あれば下の規則で読む |
| `patient` | 変更 | `patient(call, errors, sleep=time.sleep, block=None, until: Optional[float] = None, clock: Callable[[], float] = time.monotonic) -> T` | 二次レート制限で待つ前に、待ちの後の時刻が `until` を超えるなら、待たずに `Expired` を送る。`until` が None なら今と同じ |

今の読み込みは、1 回の読み込み全体の期限を持たない（二次レート制限の待ちと通信の段階ごとの上限だけがある）。この設計で、期限を外側と内側の 2 か所に足して守る。外側の期限で、呼び手が待つ時間を制限する。内側では、送信の直前ごとに残り時間を確かめ、期限の後に新しい要求を送らない。送信ごとのタイムアウトは通信の段階ごとにしか効かないため、読み込み全体の期限は外側で守る。

1. **外側（呼び手が待つ時間の制限）**: `catch_up` は、各回の読み込み（`read`）と、その回の祖先の確かめ（`behind`）を `bounded(until, clock, ...)` の中で呼ぶ。読み込みには、スレッドの書き手を確かめる `hub.viewer()` の初回の照会と、全ページの要求と、二次レート制限での待ちが含まれる。HTTPX のタイムアウト（`_limited_to`）は、接続・送信・応答の読み取りなど通信の段階ごとの上限で、段階をまたいだ期限にはならない。そのため、呼び手が待つ時間は `bounded` が制限する。期限を過ぎて待つのをやめた実行スレッド（`bounded` が起動した daemon スレッド。レビューのスレッドとは別のもの）は、下の内側の規則により新しい要求を送らず、HTTPX の段階ごとの上限で後から終わる。このとき `catch_up` は `Expired` を受けて止まる側へ進み、その起動は同じ `GitHubPort` で PR を読み書きしない。このため、後から終わったスレッドが `GitHubPort` の状態（読んだ head など）を書き換えても、結果は変わらない
2. **内側（期限の後の新しい送信を止める）**: 窓のある読み込みは、`GitHubPort.hub` の代わりに、期限の内でだけ送る口 `hub.within(remaining)` を使う。`remaining` は `window.until - window.clock()` を返す関数である。この口を作るのは `GitHubPort.open_threads` で、窓のある呼び出しの初回に `self.hub.within(remaining)` で作り、窓の期限 `window.until` と組で `GitHubPort` に覚える（欄 `_within: Optional[tuple[float, GitHub]]`）。同じ `until` の窓で呼ばれた 2 回目からは覚えた口を使い、`until` が違えば作り直す。1 回の `catch_up` は期限を 1 つしか持たないので、口は 1 回の `catch_up` で 1 つだけ作られる。ページの要求と、書き手の確認（`viewer()`。キャッシュが空のときの初回の照会を含む）の両方がこの口を通る。期限の確かめは、githubkit が HTTP の要求を実際に送る直前の 1 か所に置く
    - 送る直前の確かめ: `within` の口の githubkit のクライアントは `github_limits.deadline_client` で作る。このクライアントの throttler は、既存の `_ThenCall`（`once_client` が使う、順番を取った後・送る直前に関数を呼ぶ throttler）で、呼ぶ関数は「`remaining()` が 0 以下なら `Expired` を送る」である。githubkit は、初回の送信も自分の再送も `_request` の中で throttler を通してから送る（githubkit 0.17.1 の `githubkit/core.py` の `request` の繰り返しと `_request`。2026-12-07 に読んで確かめた）。このため、初回・githubkit の再送・`patient` の再試行・`viewer()` のどの送信も、送る直前に期限を確かめる。`_ThenCall` は呼んだ関数の例外をそのまま呼び手へ返し、githubkit は `GitHubException` だけを受けるので、`Expired` はそのまま `GitHub` の呼び出し元へ届く。`GitHub` の誤りの変換（`GitHubError` へ変える処理）は `Expired` を変換せずに送る。`open_threads` と `read_threads` も受けずに送るので、`Expired` は `catch_up` まで届く
    - 送る時間の上限: 送る直前の確かめを通ったページの要求は、`open_threads` がその時点の残り時間を通信の段階ごとの上限として `repository(..., timeout=<残り時間>)` で送る。段階をまたいだ期限は外側の `bounded` が守る
    - githubkit の再送の前の待ち: githubkit は、サーバーの誤り（5xx）と上限の応答を、呼び手に返す前に `time.sleep` で待ってから再送する。今の `RetryWithin` は上限の待ちだけを残り時間と比べ、5xx の再送は既定のまま行う。`deadline_client` は `RetryWithin(remaining, every=True)` を使い、5xx も含めて、再送の前の待ちが残り時間を超えるなら再送しない。待ちが残り時間に収まって再送するときも、再送の送信の直前に上の確かめが働く
    - `patient` の待ち（二次レート制限）: `call` は `patient(call, ..., until=window.until, clock=window.clock)` で包み、待ちの後の時刻が期限を超えるなら待たずに `Expired` を送る。待ってから呼び直す `call` の送信も、上の確かめを通る

`within` が返す口は、元の `GitHub` と書き手の確認の結果（`viewer()` の値）を共有する。既存の `_limited_to` は `GitHub` を新しく作るので、新しい口の `_viewer` は空になる。`within` はこの作り方を写さず、`GitHub(self.repo, github_limits.deadline_client(self.api, remaining), _viewer=self._viewer, gate=self.gate)` で作る。`_viewer` は今も `list[Viewer]`（読んだら 1 件）の欄なので、同じ並びのオブジェクトをそのまま渡せば、どちらの口が `_remember_viewer` で足した値も両方から見える。シグネチャは `within(self, remaining: Callable[[], float]) -> GitHub` で、`deadline_client` のシグネチャは `deadline_client(api: Client, remaining: Callable[[], float]) -> Client`（`api` と同じ設定で、throttler を `_ThenCall(api.config.throttler, <remaining() が 0 以下なら Expired を送出する関数>)` に、再送の判断を `RetryWithin(remaining, every=True)` に替えたクライアントを返す。`once_client` と同じ作り方）である。元の口で既に読んでいれば（`branch_file` が読んだ場合を含む）、期限の内の経路でも照会しない。期限の内の経路で初めて読んだ値は、同じ入れ物を通して元の口にも残る。

`window` があるときの `open_threads` の規則:

1. 各ページの要求は、上の内側の規則のとおりに送る
2. 最初のページの応答で `read_pr()` が決まったら、`window.keep(read_pr())` を呼ぶ。偽（head が古い・一致しない）なら、後続のページを要求せずに、それまでのスレッドを返す。呼び手はこの回の一覧を使わず、`read_pr()` だけで判定する
3. 2 ページ目からの応答の head が最初のページと違えば、`HeadMoved(first, last)` を送る。一覧が 2 つの時点の混ざったものになり、どの head の時点のスレッドかが決まらないためである

`_ahead` は、`--base` にコミットを渡した起動（と `--follow-base` の起動）が、同期（起動の始めにリモートからレビューするブランチを取得すること）の前に PR のマージ先を読むため、先に 1 回読んでおいたスレッドの一覧である（元の設計書の「今の姿」）。この設計では、この読み込みを「最初に PR を読み始めた時点」として扱い、期限もページ間の head の照合も、同期の後の回と同じ契約にそろえる（2026-12-07 のレビューの指摘による）。

1. **期限はこの読み込みから数える**: 読んだ PR の確認が必要な起動（`must_check` が真）では、`drive._start` が `GitHubPort.base` を呼ぶ直前に `until = clock() + budget` を決め、`_Run.catch_up_until` に覚える。`must_check` は設定と状態のファイルだけで決まり、同期の前にも求められる。`base` には窓 `Window(until, clock, keep=<常に真>)` を渡し、呼び出しを `bounded(until, clock, ...)` で包む。この読み込みにも、内側（送信の直前の確かめ・`patient` の待ち）と外側（`bounded`）の期限が働く。`keep` を常に真にするのは、同期の前は手元の先頭が決まらず、古い head かを判定できないためである（一覧は最後まで読む）。後の `catch_up` は、`catch_up_until` があれば新しく期限を決めずにその値を使う。確認が不要な起動は、今と同じく窓を渡さずに読む
2. **この読み込みで期限を過ぎたら、同期の前に止める**: `Expired` は `reviewed_pr._merge_target` が今の例外と同じく受け、「PR #<番号> のマージ先のブランチを読めないので、MVV と比較元を決められない: <誤り>」で止める。`Expired` の文には「PR の head の読み直しが期限（<budget> 秒）を過ぎた」を入れる。同期の前なので、作業場所は変わらない
3. **ページ間の head を照合する**: この読み込みでも規則 3 を当てる。2 ページ目からの応答の head が最初のページと違えば、`base` はマージ先の名前（最初のページの `baseRefName`）だけを返し、一覧を `_ahead` に残さない。読んだ PR（`_read`）も空に戻す。混ざった一覧を、最後のページの head で同期の後に採らないためである。`HeadMoved` は送らない（同期に必要なマージ先の名前は読めているため）。確認が不要な起動でも同じに捨てる
4. **同期の後の 1 回目**: `_ahead` が残っていれば、`catch_up` の 1 回目として今と同じくそれを返す。新しく送信する要求は無いので、送信の直前の確かめは働かない。`catch_up` は `GitHubPort.prefetched()`（`_ahead` を持つか）で読み込みの前にこれを知り、1 回目を `bounded` を通さずに受け取る。この一覧は期限の内で読み終えているので、同期の間に期限に達していても捨てずに `seen` で照らす。照らすのは手元の値どうしの比較だけで、GitHub への要求も Git の起動も伴わない。期限の前後で結果が変わらないようにするためである（PR 5571 の r2-4）。期限を過ぎた後に始めないのは、新しい要求・Git の起動・待ちだけである（下の「`catch_up`」の「実経過の期限」）。判定は 2 回目からの回と同じ手順で行う（2026-12-07 に決めた）。`catch_up` が `read_pr()` を `seen` で照らし、一致すればその一覧を使う。一致しなければ一覧を使わず、祖先の確かめ（`behind(run, pr, until)`）を `bounded` の中で行う。祖先なら間隔を空けて次の回を読み直し、祖先でなければ読み直さずに止める（規則 2 と同じ結果）。上の 3 で `_ahead` を捨てた場合は、1 回目を GitHub から読み直す（窓のある読み込み。期限は 1 で決めた `until`）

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
| `read_threads` | スレッドと PR を返し、`comments` は空 | `prs` が None で `Prior()` | 一覧の続きで失敗しても、最初の応答の PR を返して注意を 1 件足す。最初のページの後、2 ページ目の要求の前に `Expired` が送られると、注意を足さず、一致した PR も空の一覧も返さずに `Expired` をそのまま送る。`HeadMoved` も注意を足さずにそのまま送る |
| `read_comments` | PR コメントを返す | `prs` が None で空 | 読めないと注意を 1 件足して空 |

## 読み直しの判定と繰り返し（reviewed_pr）

満たす決定: 決定 1、決定 2、決定 4、受け入れ条件 1・2・3・4・5、不変条件 I1・I2

分け方の理由: 読み直すかの条件は 2 つに分かれる。読んだ PR の確認が必要な起動か（`must_check`）と、読んだ head が手元の先頭の祖先か（`behind`）である。前者は今の `why_unread` の条件をそのまま切り出したものである。`why_unread` と `catch_up` の両方が呼ぶ（同じ条件を 2 か所に書かない）。後者は Git を起動するので、前者が偽の起動では呼ばない。繰り返しは決定 4 のとおり tenacity の `Retrying` で `catch_up` に書く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `must_check` | `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py` | 新設 | `must_check(cfg: RunConfig, data: Mapping[str, Any]) -> bool` | 読んだ PR の確認が必要な起動か（`cfg.check_pr` が真か、状態 `data` に対象のリポジトリの記録が無い）を返す。同期の前の `drive._start` も呼ぶので、`Run` でなく設定と状態を受ける |
| `behind` | `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py` | 新設 | `behind(run: Run, pr: Optional[threads.ReadPr], until: Optional[float] = None) -> bool` | 次の 3 つがすべて成り立つときに真を返す。(1) 読んだ PR の head ブランチがレビューするブランチである。(2) head が手元の先頭（`run.synced_head` か `run.sent`）と違う。(3) head がそのどちらかの祖先である |
| `catch_up` | `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py` | 新設 | `catch_up(run: Run, read: Callable[[list[str], Optional[threads.Window]], carry.Prior], sleep: Callable[[float], None], clock: Callable[[], float], bounded: Callable[..., carry.Prior] = threads.bounded, prefetched: bool = False) -> carry.Prior` | 確認が不要な起動では、`read(warnings, None)` を 1 回だけ呼んで返す。確認が必要な起動では、最初の読み込みの前に期限（`clock()` に `budget` を足した時刻）を決め、各回の読み込みと祖先の確かめを `bounded` の中で、窓 `Window(期限, clock, keep)` を渡して呼ぶ。ただし `prefetched` が真（同期の前に読んだ一覧が `_ahead` に残っている。呼び手の `read_checked` が `Reader.prefetched()` で決める）なら、1 回目の読み込みだけは `bounded` を通さず、時刻によらず受け取る。`seen` が None かつ `behind` が真の間と、変わった先の head が読み直せる `HeadMoved` を受けた回の後だけ、方針 `cross-review.pr-head-catch-up` の間隔を空けて読み直し、最後に読んだ結果を返す。`bounded` はテストが差し替える |
| `drive` | `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 変更 | `drive(cfg, launch=agents.run_agent, reader_for=None, clean=run_log.redact, ci_for=None, sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> Outcome` | 待ちの関数 `sleep` と時計 `clock` を受け、`_start` と `_drive_rounds` へ渡す（ほかは変えない） |
| `_start` | `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 変更 | `_start(cfg, reader_for, clean, clock: Callable[[], float]) -> _Run` | 同期の前に PR のマージ先を読む起動で、確認が必要なら読み込みの直前に読み直しの期限を決め、`_Run.catch_up_until` に覚える（上の「スレッドの一覧の期限と打ち切り」の `_ahead` の 1） |
| `_merge_target` | `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py` | 変更 | `_merge_target(cfg, reader_for, window: Optional[threads.Window] = None) -> str` | `window` があれば `bounded(window.until, window.clock, lambda: reader.base(window))` で読む。`Expired` も今の例外と同じく受けて止める |
| `_drive_rounds` | `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 変更 | `_drive_rounds(run: _Run, launch: Launcher, reader_for: Optional[carry.ReaderFor], sleep: Callable[[float], None], clock: Callable[[], float]) -> Outcome` | 起動の始めの読み込みを、対象のリポジトリの確かめ → `catch_up` → `seen`・`why_unread` → `read_comments` の順にする |

- `catch_up`
  - 事前条件: `run.synced_head`（同期で取得したレビューするブランチの先頭）と `run.sent`（前の起動が push できなかった修正のコミットを、この起動が同期で取得した先頭へ載せ直して push したコミット。送り直しが無ければ `run.synced_head` と同じ）は、同期の後の値である（`drive._start` の後に呼ぶ）
  - 事後条件: 返す `Prior` は最後の読み込みの結果である。2 回目からの読み込みでスレッドを読めなかったときは、その回の `pr` を None にして返す。`read` が足した注意は、最後の読み込みの分だけを `run.warnings` に足す。上限まで読み直しても `behind` が真のままなら、上限まで待ったことを示す注意を 1 件足す
  - 確認が不要な起動（`must_check` が偽）: 窓を渡さず（`window=None`）、`bounded` も通さずに 1 回だけ読む。期限・古い head での打ち切り・`HeadMoved` はどれも働かず、今と同じく一覧を最後まで読む。保存済みのラウンドを再開する起動が、ページを読む間の head の更新や期限で、未解決の指摘を引き継げなくならないためである
  - 窓の `keep`（確認が必要な起動だけ）: `seen` が PR を返すとき（一致）だけ真にする。一致しない回は最初のページで読み込みを終え、後続のページを要求しない
  - 実経過の期限: 最初の読み込みの直前に `until = clock() + budget` を決める。ただし、同期の前に PR を読んだ起動では、`drive._start` がその読み込みの直前に決めた `run.catch_up_until` を使う（最初に PR を読み始めた時点から数える。要求仕様書の前提 1）。期限を過ぎた後の扱いを先の 3 つの箇条で、場面ごとの止め方を後の 3 つの箇条で決める。
    - 期限を過ぎた後は、GitHub への新しい要求・Git の起動・読み直しの待ちを始めない
    - 例外として、期限の内で読み終えた同期の前の一覧（`prefetched` が真の 1 回目）は、期限の後でも `seen` で照らす。照らすのは手元の値の比較だけで、時間を使わない。捨てると、一致する一覧を読んでいた起動まで止まってしまう。照らした結果が一致しなければ、`bounded` が祖先の確かめを呼ばずに `Expired` を送り、期限切れとして止まる
    - そのため、`catch_up` が返るまでの実経過が `budget`（120 秒）を超えるのは、同期が期限を越えて長引いた場合だけである。`catch_up` 自身が期限を越えて待ったり、要求を送ったりすることは無い
    - 期限の守り方: 各回の読み込みと祖先の確かめは `bounded(until, clock, ...)` の中で呼ぶので、書き手の確認（`hub.viewer()`）と `git merge-base` も含めて `until` までしか待たない。中の各送信（githubkit の中の再送を含む）も、送る直前に残り時間を確かめる（上の「スレッドの一覧の期限と打ち切り」の外側と内側）。祖先の確かめは `behind(run, pr, until)` で呼び、Git の起動に既存の締め切り（`Git` の `deadline`。`time.monotonic()` の値）を渡す。祖先の確かめの後に `clock()` が期限に達していれば、確かめの結果（真か偽か）によらず、読み直さずに期限切れとして終える。この優先は、`HeadMoved` の回の祖先の確かめ（下の箇条）にも当てる。本番の `clock` は `time.monotonic` なので、Git の締め切りと同じ時計で数える。
    - 次の待ちが期限に収まらない回（止まる理由の文は、head が違うというこれまでの文）: 読み直しの待ちの前に `clock() + interval` が `until` を超えるなら、待たずにその時点で読み直しを終え、最後に読んだ結果（`seen` が None の古い head の PR）を返す。上限まで待った注意の代わりに、注意「PR の head の読み直しの次の待ち（<interval> 秒）が期限（<budget> 秒）に収まらないので、待たずに止めた」を足す。`_drive_rounds` は、今の precondition の停止（`DriveStopped("precondition")`）と同じく `why_unread` の head が違うという理由の文で止め、止まるときの詳細に理由の文に続けてこの注意を載せる（期限切れが止まった理由として見える）。
    - 読み込みの途中で期限を過ぎた回（止まる理由の文は「PR のスレッドと head を読めない」）: 期限を過ぎた回は、内側の `Expired`（`read_threads` がそのまま送る）も外側の `Expired`（`bounded`）も、同じ停止に変える。その回で読んだ PR は、最初のページで一致していても使わず、`pr` を None にし、注意「PR の head の読み直しが期限（<budget> 秒）を過ぎた」を足して返す。`_drive_rounds` は `why_unread` の「PR のスレッドと head を読めない」で止める。期限は 1 回目の読み込みの途中でも働き、#3780 の「最初の応答の PR を使う」扱いは期限切れの回には当てない
  - 途中で head が変わった回（`read` が送った `HeadMoved`）: その回の一覧を捨て、次の順に決める。(1) 読み直せる回か（回数が上限に達していない、かつ `clock() + interval` が期限を超えない）を先に見る。読み直せなければ、`behind` を呼ばずに `HeadMoved` を送出する（どちらにしても結果は `HeadMoved` なので、Git を起動しない）。読み直せない理由が期限（次の待ちが期限に収まらない）のときは、上の「次の待ちが期限に収まらない」注意も足す。(2) 読み直せる回なら、変わった先の PR（`last`）で決める。`last` が一致する（`seen` が PR を返す）なら、読み直しの 1 回に数えて次の回を読む。一致しなければ `behind(run, last, until)` を呼ぶ。(3) 祖先の確かめの後に `clock()` が期限に達していたら、確かめの結果によらず期限切れとして終える（その回の `pr` を None にし、期限の注意を足す。`HeadMoved` は送らない）。(1) は確かめを始める前に「次の待ちが期限に収まらない」と分かる場合で、結果は `HeadMoved` になる。(3) は確かめの間に実際の期限に達した場合で、結果は期限切れになる。(4) 期限に達していなければ、`behind` が真なら読み直しの 1 回に数えて次の回を読み、偽なら（手元に無い head・祖先でない head・別の head ブランチ）待たずに `HeadMoved` を送る。受け入れ条件 4 の「祖先でない head は読み直さずに止まる」を、ページの間で変わった head にも当てるためである。`read_threads` は `HeadMoved` を注意に変えずに送るので、`catch_up` は読み込みの失敗と見分けられる
  - `HeadMoved` の回で上限か期限に達したとき: その回の PR を読み込みの結果として返さず、`HeadMoved` をそのまま送る。最初のページの head は一致していたり、変わった先の head が `run.synced_head` か `run.sent` と同じだったりするので、PR として返すと `seen` が一致を返し、一覧を捨てた回のままレビューが始まってしまうためである。止める処理は `_drive_rounds` が受け持つ
  - 副作用: 次の 3 つ
    - `read` の呼び出しを最大 `attempts + 1` 回。GitHub の GraphQL の要求は、一致した回だけスレッドの一覧のページの数で、一致しない回は 1 回である
    - `behind` の Git の起動を、`seen` が None の回にだけ 1 か 2 回。ただし 1 回の `catch_up` の中では、同じ head ブランチと head の組の結果を使い回し、Git を起動し直さない（比較先の `run.synced_head`・`run.sent` は読み直しの間に変わらない）。`seen` が PR を返した回・確認が不要な起動・読み込みの途中で期限を過ぎた回では 0 回（`HeadMoved` の回は、読み直せる回だけ `last` について同じ回数。読み直せない回は 0 回）
    - `sleep(interval)` を最大 `attempts` 回（期限に届くなら、それより少ない）
- `behind`
  - 副作用: Git の起動（`merge-base --is-ancestor` を、`run.synced_head` と `run.sent` が同じなら 1 回、違えば最大 2 回）。`until` があれば、締め切りを持つ `Git` で起動する。締め切りまでに終わらない・時間が残っていない Git は `GitError` になり、下の異常系の表のとおり偽を返す
- `_drive_rounds`
  - 事後条件: 確認が必要な起動で、最後に読んだ PR が一致しなければ、今と同じ理由の文で `DriveStopped("precondition")` を送る。一致したか確認が不要なら、PR コメントを 1 回読んで今と同じく進む
  - 事後条件: `catch_up` が `HeadMoved` を送ったら、相手役を起動せずに `DriveStopped("precondition")` を送る。理由の文は「PR の head が読み込みの途中で <first の head> から <last の head> に変わり、スレッドの一覧を 1 つの時点で読めなかった」とする。変わった先の PR（`last`）で `why_unread` が理由を返せば、その文を続ける。観測した head は理由の文にだけ使い、`run.read_pr` には入れない

`catch_up` の読み込みの関数は、注意の並びを引数で受ける。読み直しのたびに同じ注意（スレッドを読めない）が重ならないよう、回ごとに新しい並びへ書かせ、最後の回の分だけを残すためである。

読み直しの回でスレッドを読めなかったときに `pr` を None にするのは、一覧の欠けた回でレビューを始めないためである。読み直しの回とは、2 回目からの回と、同期の前に読んだ一覧をページ間の head の変化で捨て、1 回目に GitHub から取り直す回（`run.catch_up_until` があり `prefetched` が偽）である（PR 5571 の r3-2）。`read_threads` は読めなかった回のスレッドを空にするので、その回の head が一致していても、スレッドに残った前の実行の未解決の指摘を引き継げない（PR 5571 の r2-3）。読んだ PR は `GitHubPort` が回の読み始めに空へ戻すので、読めなかった回が前の回の head を返すことは無い。None にすれば `why_unread` が「PR のスレッドと head を読めない」で止め、設計書の「影響と危険」の扱いになる。起動で初めて PR を読む 1 回目（`run.catch_up_until` が無い）だけは、今の `read_prior` と同じく、一覧の続きを読めなくても最初の応答の PR を使う（#3780）。

`behind` の結果を 1 回の `catch_up` の中で使い回す（PR 5571 の r1-7）根拠は、Git の起動の回数である。上限まで同じ古い head が返る起動では、使い回さないと `merge-base --is-ancestor` を最大 7 回（比較先が 2 つなら 14 回）起動し、使い回すと 1 回（2 回）になる。2026-12-10 に ai-plugins（28,029 コミット）の手元で `git merge-base --is-ancestor HEAD~1 HEAD` を 20 回起動して測ると、1 回 2.6 ミリ秒だった。所要時間の差は 1 回の起動で十数ミリ秒で、読み直しの待ち（10 秒ずつ）に比べて小さい。それでも、値は 1 回の `catch_up` の中にだけ持ち（保存せず、比較先が変わる次の起動へ持ち越さない）、古くなる危険が無いので、プロセスの起動を減らす側を採る。

`drive` に `sleep` と `clock` を足すのは、テストが待ちと時計を差し替えて実際に待たないためである（要求仕様書の「検証手段」）。`catch_up` の期限切れは、`bounded` を差し替えて確かめる（差し替えた `bounded` が `Expired` を送る）。`bounded` 自体のテストは、スレッドを起動しない境界（残り時間が 0 以下）だけにする。期限までに終わらない `call` を本物のスレッドで確かめると、1 ケースごとに本物の秒を待つためである（tdd-cycle の「テストに書かないもの」）。`bounded` の残りの部分は、標準ライブラリの `threading.Thread` の `join(timeout)` を呼ぶだけの薄い包みにする。githubkit の再送を伴うテストも書かない。githubkit は再送の前に `time.sleep` で本物の時間を待ち（最短でも 1 秒）、通信を `MockTransport` に差し替えてもこの待ちは省かれないためである。再送の判断と待ちの秒は `RetryWithin` を直接呼んで確かめ、`MockTransport` を使うテストは再送が起きない場合（送らない・再送しない判断）だけにする（Value 12 の「テストは速く」）。読み込みそのものが時間を使う場合は、差し替えた GitHub の応答が差し替えた時計を進めて確かめる。CLI（`crossreview/cli.py`・`docrebuild/cli.py`・`crossrefactor/cli.py`）は渡さずに既定の `time.sleep` を使う。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `behind` | 祖先かを確かめられない | head が手元に無いコミット（Git の終了コード 128）・壊れた参照 | `Git.is_ancestor` の `GitError` | 偽を返す（祖先でないものとして読み直さない。決定 1） | 今と同じ理由の文で止まる（`why_unread`） | 状態を書かないので後始末は無い。打ち直せる |
| `catch_up` | 読み直しの回（2 回目からの回と、同期の前の一覧を捨てて取り直す 1 回目）でスレッドを読めない | 認証・通信・二次レート制限 | `read` が足した注意 | その回の `pr` を None にして繰り返しを終える | 「PR のスレッドと head を読めない」で `precondition`（今の文）。注意に読めなかった理由が載る | 同上 |
| `catch_up` | 期限を過ぎた | GitHub の応答・二次レート制限からの回復・祖先の確かめが遅く、最初の読み込みから `budget` 秒に達した | 内側の `Expired`、祖先の確かめの後の `clock()` が期限に達した | 次の回を読まずに終える。その回の `pr` を None にし、期限の注意を足す（1 回目の途中でも同じ） | 「PR のスレッドと head を読めない」で `precondition`。注意に期限の秒が載る | 同上 |
| `catch_up` | 読み込みの途中で head が変わった | 読んでいる間に GitHub が push を反映した | `read` が送った `HeadMoved` | その回の一覧を捨てる。読み直せる回で、`last` が一致するか祖先なら、読み直しの 1 回に数えて次の回を読む。読み直せない回（上限か期限）は `behind` を呼ばずに `HeadMoved` を送る | 次の回が一致すればレビューを始める。上限か期限に達したら、`_drive_rounds` が「PR の head が読み込みの途中で変わり…」の文で `precondition` | 同上 |
| `catch_up` | 次の読み直しの待ちが期限に収まらない | 古い head のまま、残り時間が `interval` 秒より短くなった | 待ちの前の `clock() + interval` が `until` を超える（tenacity の `stop` に足した期限の条件） | 待たずに読み直しを終え、最後に読んだ結果（古い head の PR）を返し、注意「PR の head の読み直しの次の待ち（<interval> 秒）が期限（<budget> 秒）に収まらないので、待たずに止めた」を足す。上限まで待った注意は足さない | 今の precondition の停止と同じく、`why_unread` の head が違うという理由の文で `DriveStopped("precondition")`。理由の文に続けてこの注意が載る | 同上 |
| `catch_up` | 1 回の読み込みが期限までに終わらない | GitHub の応答・書き手の確認（`hub.viewer()`）が遅い | `bounded` の `Expired` | 待機を打ち切り、その回の `pr` を None にして期限の注意を足す。`_drive_rounds` は「PR のスレッドと head を読めない」で停止する | 「PR のスレッドと head を読めない」で `precondition`。注意に期限の秒が載る | 同上。待つのをやめたスレッドは新しい要求を送らず、HTTPX の上限で後から終わり、結果に影響しない |
| `catch_up` | 変わった先の head が読み直せない | ページの間で、手元に無い head・祖先でない head・別の head ブランチに変わった | `HeadMoved` の `last` が一致せず、期限の内の `behind` も偽（確かめの後に期限に達していれば、上の期限切れの行が先に当たる） | 待たずに `HeadMoved` を送る | `_drive_rounds` が「PR の head が読み込みの途中で変わり…」の文で `precondition` | 同上 |
| `catch_up` | 上限まで読み直しても祖先のまま | GitHub の反映が 60 秒より遅れた | 繰り返しの回数が `attempts + 1` に達した | 最後に読んだ結果を返し、注意「PR の head が手元の先頭の祖先のまま、<attempts> 回読み直しても（<attempts × interval> 秒待っても）GitHub に反映されなかった」を足す | 今と同じ理由の文に、この注意が続けて載る（`precondition`） | 同上 |
| `catch_up` | 方針の値を読めない | 方針のファイルの欠け・形の誤り | `limits.value` の例外 | そのまま送る（ほかの方針を読む関数と同じ扱い） | トレースバック | 方針を直せば打ち直せる |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `catch_up` | 確認が不要な起動（`must_check` が偽） | `window=None` で 1 回だけ読んで返す（`bounded`・`behind` を呼ばず、期限と打ち切りも働かない） |
| `catch_up` | 確認が必要・`seen` が PR を返す | 1 回で返す（待たない。受け入れ条件 5） |
| `catch_up` | 確認が必要・`seen` が None・`behind` が偽 | 1 回で返す（待たない。受け入れ条件 4） |
| `catch_up` | 確認が必要・`seen` が None・`behind` が真・上限に達していない | `interval` 秒待って読み直す |
| `catch_up` | 確認が必要・`seen` が None・`behind` が真・上限に達した | 最後の結果を返し、上限まで待った注意を足す（受け入れ条件 2） |
| `catch_up` | 確認が必要・`seen` が None・`behind` が真・上限に達していない・次の待ちが期限に収まらない | 待たずに最後の結果を返し、次の待ちが期限に収まらない注意を足す。`_drive_rounds` が今と同じ理由の文で `precondition` |
| `catch_up` | 確認が必要・`HeadMoved`・読み直せない回（上限か期限） | `behind` を呼ばずに `HeadMoved` を送る |
| `catch_up` | 確認が必要・`HeadMoved`・読み直せる回・`last` が一致する | `interval` 秒待って読み直す |
| `catch_up` | 確認が必要・`HeadMoved`・読み直せる回・`last` が一致しない・祖先の確かめの後に期限に達した | 期限切れとして終える（`pr` を None にし、期限の注意を足す。`HeadMoved` は送らない） |
| `catch_up` | 確認が必要・`HeadMoved`・読み直せる回・`last` が一致しない・期限の内で `behind(last)` が真 | `interval` 秒待って読み直す |
| `catch_up` | 確認が必要・`HeadMoved`・読み直せる回・`last` が一致しない・期限の内で `behind(last)` が偽 | 待たずに `HeadMoved` を送る（受け入れ条件 4） |
| `catch_up` | 確認が必要・`Expired`（内側か外側） | `pr` を None にし、期限の注意を足して返す |
| `catch_up` | 確認が必要・`prefetched` が真の 1 回目・期限を過ぎている | `bounded` を通さずに同期の前の一覧を受け取り、`seen` で照らす。一致すれば返す。一致しなければ `bounded` が祖先の確かめを呼ばずに `Expired` を送り、期限切れとして返す |
| `catch_up` | 確認が必要・`run.catch_up_until` があり `prefetched` が偽の 1 回目・一覧の続きを読めない | `pr` を None にして返す（同期の前の一覧を捨てて取り直した回なので、#3780 の扱いを当てない） |

- 繰り返しの終わる条件（tenacity に渡す `stop`）: 次の 2 つのどちらか
  - 回数: `stop_after_attempt(attempts + 1)`（決定 2 の「回数の数え方」）
  - 期限: 次の待ちの後の時刻 `clock() + interval` が期限を超える。差し替えた `clock` で判定する関数を `stop` に `|` で足す（tenacity の `stop_after_delay` は自前の時計を使い、テストで差し替えられないため）
- 1 回の試行の値: tenacity の 1 回の試行は、`HeadMoved` と `Expired` を例外のまま tenacity へ送出せず、試行の中で受け止めて、次の型の値に変える
  - 型: `_Try`（新設。`reviewed_pr.py` の `NamedTuple(prior: Optional[carry.Prior], moved: Optional[HeadMoved], again: bool)`）。`again` が再試行の印で、`moved` があれば `prior` は None である
  - 読み込みが返った回: `_Try(<その回の Prior>, None, again)`。`again` は `seen` が None かつ `behind` が真のときだけ真
  - `HeadMoved` を受けた回: 読み直せる回で、`last` が一致するか期限の内で祖先なら `_Try(None, <HeadMoved>, True)`。それ以外は `_Try(None, <HeadMoved>, False)`（止める印）。ただし祖先の確かめの後に期限に達した回は、期限切れの `_Try(<`pr` が None の `Prior`>, None, False)` にする
  - `Expired` を受けた回: 期限切れの `_Try(<`pr` が None の `Prior`>, None, False)`
- 再試行の判定: `retry_if_result` は `again` が真の値だけを再試行にする（上の表で「`interval` 秒待って読み直す」とした 3 つの行）
- 繰り返しを抜けた後: 最後の値の `moved` があれば、その `HeadMoved` を送出する（上限・期限で抜けた場合は `retry_error_callback` で、止める印で抜けた場合は繰り返しの後で）。無ければ `prior` を返す。`stop` の期限の条件で抜けたときは「次の待ちが期限に収まらない」注意を、回数の条件で抜けたときは上限まで待った注意を足す
- 計算量の注意: 一致した回の読み込みはスレッドの一覧のページの数だけ GraphQL を呼ぶ（決定 3 の代償）。一致しない回は最初のページの 1 回で終える

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `cross-review.pr-head-catch-up` の `attempts` | 設定値 | `plugins/ndf/contracts/limits/cross-review.pr-head-catch-up.json` | 6 |
| `cross-review.pr-head-catch-up` の `interval` | 設定値 | 同上 | 10（秒） |
| `cross-review.pr-head-catch-up` の `budget` | 設定値 | 同上 | 120（秒。最初の読み込みからの実経過の上限。受け入れ条件 3 の 2 分） |
| `_Try` | 型（1 回の試行の値） | `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py` | — （上の「繰り返しの終わる条件」の箇条） |
| `CATCH_UP` | 定数（方針の名前） | `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py` | `"cross-review.pr-head-catch-up"` |

値の根拠は決定 2 にある。コードは方針の名前だけを持ち、回数と間隔の値をコードにコピーしない。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `catch_up` | 上限まで待ったことを示す注意（回数と待った秒）。次の待ちが期限に収まらずに止めたことを示す注意（間隔と期限の秒） | 結果 JSON の `warnings`（`run.warnings`）。止まるときは理由の文に続けて載る | 読んだ PR のスレッドの本文 |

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
| `catch_up` | 1 回目に祖先、2 回目に一致: 待ち 1 回で一致した PR を返す（受け入れ条件 1）。祖先の回は、スレッドの一覧が 2 ページあっても 1 ページ目の要求だけで終える | 祖先のまま: 読み込み 7 回・待ち 6 回で、上限まで待った注意が 1 件（受け入れ条件 2・I2）。1 回目に一致: 待ち 0 回（受け入れ条件 5）。差し替えた応答が 1 回ごとに時計を 20 秒進めると、最初の読み込みから 120 秒を超える前に読み直しを終える（受け入れ条件 3）。2 ページ目で head が変わり、変わった先の head が手元の先頭か、その祖先なら、その回は捨てて次の回を読む。差し替えた `bounded` が `Expired` を送る回（書き手の確認が遅い場合）は、`pr` が None で終わる |  2 回目でスレッドを読めない: `pr` が None で終わり、注意はその回の分だけ。二次レート制限の待ちが期限を超える回は、待たずに `pr` が None で終わる。最後の読み直しまで `HeadMoved` が続くと、PR を返さずに `HeadMoved` を送る（最初のページの head が手元の先頭と一致していても）。1 回目の最初のページで一致し、2 ページ目の送信の前に内側が `Expired` を送ると、一致した PR を使わずに `pr` が None で終わる。期限の直前に古い head を読み、差し替えた祖先の確かめが時計を期限まで進めると、待たずに期限切れで終わる。`HeadMoved` の `last` が手元に無い head か祖先でない head なら、待ちも次の読み込みも無く `HeadMoved` を送る。最後の読み直しの回か、次の待ちが期限を超える回で `HeadMoved` を受けると、差し替えた祖先の確かめが呼ばれずに `HeadMoved` を送る。`HeadMoved` の回で、差し替えた `last` の祖先の確かめが時計を期限まで進めると、確かめの結果が真でも偽でも、`HeadMoved` ではなく期限切れ（`pr` が None・期限の注意）で終わる |
| `behind` | 同期した先頭の祖先・送り直した先頭の祖先で真 | head が手元の先頭と同じなら偽 | 手元に無いコミット・別の head ブランチで偽（受け入れ条件 4） |
| `must_check` | `--reviewed-pr-out` か `--follow-base` の起動で真 | 状態に対象のリポジトリが無い起動で真 | — |
| `_start` と `_merge_target` | `--base` にコミットを渡した確認が必要な起動で、同期の前の読み込みに時計を 50 秒進める応答を差し替えると、`catch_up` の期限はその読み込みの直前から 120 秒で、同期の後の待ちは残りの 70 秒に収まる（受け入れ条件 3） | 確認が不要な起動は、同期の前の読み込みに窓を渡さない | 同期の前の読み込みで、差し替えた `bounded` が `Expired` を送ると、同期せずにマージ先を読めない理由の文で止まる |
| `GitHubPort.base` | 全ページで head が同じなら、一覧を `_ahead` に残し、次の `open_threads` は要求せずにそれを返す | — | 2 ページ目で head が変わると、マージ先の名前は返すが一覧も読んだ PR も残さず、次の `open_threads` は 1 ページ目から読み直す（最後のページの head が同期の後の先頭と一致していても、混ざった一覧を採らない） |
| `_drive_rounds` | 一致の後に PR コメントを 1 回だけ読む（受け入れ条件 1） | 確認が不要な起動は祖先でも待たずに進む（働く範囲）。確認が不要な起動では、読み込みに窓が渡らず（`window` が None）、ページの間で head が変わっても一覧を最後まで読んで進む | 対象のリポジトリが分からず保存済みのラウンドがある状態は、読み込みの前に `store.target_unknown` で止まる（働く範囲）。`catch_up` が `HeadMoved` を送ると、相手役を起動せずに、変わる前と後の head を載せた文で `precondition` |
| 方針のファイル | `attempts × interval` と `budget` が 120 秒以下（受け入れ条件 3） | — | — |
| `GitHubPort.open_threads` | `window` が None なら今と同じく最後のページまで読む | `keep` が偽なら 2 ページ目を要求しない。各ページの初回と再試行のどちらの送信にも、送る直前に求め直した残り時間が時間の上限として渡る | 期限を過ぎていれば要求せずに失敗。2 ページ目で head が変われば `HeadMoved` |
| `RetryWithin(every=True)` | `RetryWithin` を直接呼び、5xx の誤りと残り時間を渡すと、残り時間が十分なら再送の判断と待ちの秒が既定と同じ | `every` が偽なら、5xx の判断は残り時間によらず既定と同じ | 再送の前の待ちが残り時間を超えるか、残り時間が 0 以下なら、再送しない判断を返す |
| `deadline_client` と `GitHub.within` | — | `httpx.MockTransport` で要求を数える。残り時間が 0 以下のとき、ページの要求も、キャッシュが空の `viewer()` の初回の照会も、送られず（数が 0）に `Expired` が呼び元へ届く。元の口で `viewer()` を読み済みなら、`within` の口の `viewer()` は要求を送らない（数が 0）。`within` の口で初めて読んだ `viewer()` の値は、元の口の `viewer()` も要求を送らずに返す | 1 回目の応答が 5xx で、`RetryWithin` が再送しないと判断する設定なら、要求は 1 回だけで `GitHubError` になる |
| `patient` | `until` が None なら今と同じ | 待ちの後の時刻がちょうど `until` なら待つ | 待ちの後の時刻が `until` を超えるなら、待たずに `Expired` を送り、要求をもう送らない（差し替えた `call` が 2 回目に呼ばれない） |
| `bounded` | — | 残り時間が 0 以下なら、スレッドを起動せず `call` も呼ばずに `Expired` を送る | — |
