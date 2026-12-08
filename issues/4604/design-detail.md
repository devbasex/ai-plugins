# CI の待ち: 必須のチェックが現れないときに衝突を読む監視の詳細設計（#4604）

元の設計書: [issue-4604-design.md](./issue-4604-design.md)

## モジュールマップ

```text
plugins/ndf/
├── src/ndf/
│   ├── adapters/ci.py      Watch・NoChecks・stop_when_unlisted・Classifier
│   ├── ci_plan.py          known_cause
│   └── domains/release/land_outcome.py   stalled
└── tests/
    ├── adapters/test_ci_cli_watch_stall.py
    └── domains/release/test_release_strategy.py
```

依存の向き: `ci_cli`・`ci_plan`・`domains/release/land` → `adapters/ci`。`adapters/ci` はこの 3 つを import しない。今と同じで、循環は無い。

分け方の理由: 決定 1 のとおり、衝突の確かめは 3 つの待ち（`ndf ci watch`・`ndf ci merge`・リリースのマージの待ち）が共有する監視 `NoChecks` に置く。この設計では、`Watch` が判定 `missing` のときも監視に聞くようにする。GitHub が衝突の有無をまだ計算している PR（`mergeable` が null）を読み直すには、`Watch.until` を監視へ渡して使う。`Watch.until` は、`ndf ci watch` の成功の前の確かめ（`ci_cli._confirm_target`）が使う関数である。こうするのは、待ちの予算の数え方と間隔の方針を、`Watch` と同じものに保つためである。

`ci_plan.py` の 2 つの関数（`no_checks_watch_result`・`no_checks_merge_result`）は変えない。どちらも、止めた種類を `stall.kind` から、説明を `stall.detail` から受け取って結果を組むだけである。`base_conflict` の説明はこれまでどおり `NoChecks.detail` が組む。この設計で足す `infra_wait` の説明も、`NoChecks.detail` が組む。

リリースのマージの待ち（`domains/release/land_outcome.stalled`）は変える。これまで、この待ちは `stall.kind` の文字列だけを返していた。呼び手の `Lander._blocker` は、その種類に「打ち直さずに人へ戻す」という決まった説明を付けて返す。そのままでは、再試行できる予算切れ（`infra_wait`）でも原因が示されず、人の判断へ戻すよう案内されてしまう。この設計では、監視の種類が `infra_wait` のとき、`stalled` が監視の説明（`NoChecks.detail`）を付けた結果（`Landed`）を返す。`_blocker` は `Landed` をそのまま返すので、`_blocker` は変えない。ほかの種類（`base_conflict`・`no_checks`）の扱いは変えない。

マージから引き継いだ落ち（`ndf ci watch --after-merge --merge-failed`）と、この設計の `infra_wait` が重なったときは、引き継いだ落ちを優先する。引き継いだ落ちは確定した失敗で、打ち直しても残る。予算切れは、打ち直せば決まる未確定の状態である。これまでも、引き継いだ落ちはチェックの未出現（`NoChecks`）より先に返す決まりである（`Classifier.from_merge` の docstring）。この設計では、その決まりを判定 `missing` にも広げる。変えるのは次の 2 か所で、出力の条件（`ci_cli._watch` の `classifier.from_merge() is None`）とそろえる。

- `Classifier.cause`: 引き継いだ落ちがあれば、判定 `missing` でもその種類（`check_failed`）を返す。これまでは `pending` と `passed` のときだけ返し、`missing` では `precondition` を返していた
- `ci_plan.known_cause`: 引き継いだ落ちがあり、判定が `missing` なら真を返す。`Watch` は監視に聞かずに待ちを終えるので、PR の照会も `infra_wait` も起きない

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/adapters/ci.py` | 変更 | 判定が `missing` のときも監視に聞き、監視が PR の衝突を読む | `adapters/github`・`adapters/github_pulls` | `Watch`、`NoChecks`、`Classifier` | `Watch._round`・`Watch.run`（変更）、`NoChecks`（項目を足す）、`NoChecks.__call__`（変更）、`NoChecks._unlisted`・`NoChecks.expire`（新設）、`NoChecks.detail`（変更）、`stop_when_unlisted`（変更）、`Classifier.cause`（変更） |
| `plugins/ndf/src/ndf/ci_plan.py` | 変更 | 引き継いだ落ちがあれば、判定 `missing` でも監視に聞かずに待ちを終える | `adapters/ci` | モジュール | `known_cause`（変更） |
| `plugins/ndf/src/ndf/domains/release/land_outcome.py` | 変更 | 監視の `infra_wait` を、監視の説明を付けて返す | `adapters/ci` | モジュール | `stalled`（変更） |
| `plugins/ndf/tests/adapters/test_ci_cli_watch_stall.py` | 変更 | 設計書のテスト設計の行を足す | — | — | — |
| `plugins/ndf/tests/domains/release/test_release_strategy.py` | 変更 | リリースのマージの待ちで `infra_wait` の説明が返ることを確かめる | — | — | — |

クラス図は描き直さない（設計書に「構造」のセクションは無い）。

監視の名前 `NoChecks` は変えない。これは、設計書の決定 1 の代償で詳細設計に任された判断である。名前を変えると、3 つの呼び手と既存のテストの参照がすべて変わる。一方で、振る舞いは変わらない。役割が「必須のチェックが現れない間の監視」に広がったことは、クラスの docstring の 1 行目に書く。

## 監視（`NoChecks`）と待ち（`Watch`）

満たす決定: 決定 1、決定 2、受け入れ条件 1・3・4・5・6

分け方の理由: 判定が `missing` のときの処理を `NoChecks.__call__` の中に足すと、分岐が混ざる。混ざる相手は、今の「一覧が空の間」の処理である。そこで `missing` の処理を新設の `_unlisted` に分け、`__call__` は判定で振り分けるだけにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Watch._round` | `plugins/ndf/src/ndf/adapters/ci.py` | 変更 | 変えない | 判定が `pending` か `missing` のとき `decided` に聞く。`missing` で `decided` が偽なら、次の周で同じ HEAD のチェックを読み直す。ほかの判定は今と同じく聞かずに返す |
| `Watch` | 同上 | 変更 | 項目 `exhausted: Optional[Callable[[Reading], None]] = None` を足す | 監視がチェックの読み直しを求めたまま予算が尽きたことを、監視へ知らせる関数を持つ |
| `Watch.run` | 同上 | 変更 | 変えない | 上限に達した周の判定が `missing`（`decided` が偽を返したときだけそこへ来る）で `exhausted` があれば、上限の結果を返す前に `exhausted(reading)` を呼ぶ。予算の後には GitHub を読まない（「詳細設計で決めたこと」） |
| `NoChecks` | 同上 | 変更 | 項目 `until: Optional[Callable[[Callable[[], Pull], Callable[[Pull], bool]], Pull]] = None`、`remaining: Optional[Callable[[], float]] = None`、`unlisted: list[str] = field(default_factory=list)`、`fresh_for: Optional[Reading] = None`、`short: Optional[str] = None`、`reread: Optional[str] = None`、`before: Optional[Pull] = None` を足す | 計算中の PR を待ちの予算の残りで読み直す関数、待ちの予算の残りの秒を返す関数、止めたときに現れていなかった必須のチェックの名前、`self.pull` をどのチェックの一覧より後に読んだか（その一覧の読み取り）、予算内に済まなかった確かめの種類、チェックの読み直しを求めた理由（`resolved`・`head_moved`・`base_moved`）、手順 5 で差し替える前の対象（予算切れの説明に前と後の SHA かマージ先を書くため）を持つ |
| `NoChecks.__call__` | 同上 | 変更 | 変えない | 判定が `missing` なら `_unlisted` の結果を返す。`pending` の扱い（一覧が空の間の監視）は今と同じ |
| `NoChecks._unlisted` | 同上 | 新設 | `(self, reading: Reading) -> bool` | 必須のチェックが現れないまま一覧が終わったとき、PR の `mergeable` で、衝突（止める）・衝突なし（`missing` のまま終える）・読み直しを決める |
| `NoChecks.expire` | 同上 | 新設 | `(self, reading: Reading) -> None` | `reread` で種類と説明を決める（「詳細設計で決めたこと」の表）。`resolved` なら `infra_wait`・`short` は `reread`・`unlisted` は `reading.missing`。`head_moved` なら `ci_pending`・`short` は `head_moved`・`unlisted` は空（`reading` は差し替える前の HEAD の一覧なので使わない）。`base_moved` なら `infra_wait`・`short` は `base_moved`・`unlisted` は `reading.missing`（HEAD は同じなので一覧は今の HEAD のもの） |
| `Classifier.cause` | 同上 | 変更 | 変えない | 引き継いだ落ち（`from_merge`）が `check_failed` のとき、判定が `pending`・`passed` に加えて `missing` でもその種類を返す |
| `known_cause` | `plugins/ndf/src/ndf/ci_plan.py` | 変更 | 変えない | 今の条件に加えて、引き継いだ落ちがあり判定が `missing` なら真を返す |
| `stalled` | `plugins/ndf/src/ndf/domains/release/land_outcome.py` | 変更 | 引数 `elapsed: float` を足す | 監視の種類が `infra_wait` なら、`Landed(False, "infra_wait", stall.detail(elapsed))` を返す。ほかの種類は今と同じく種類の文字列を返す。呼び手の `Lander._watch` は待ちの結果の `elapsed` を渡す |
| `NoChecks.detail` | 同上 | 変更 | 変えない | `base_conflict` で `unlisted` があれば「現れない必須のチェック（名前）」を添える。`infra_wait` の説明を、`short` ごとに足す（「詳細設計で決めたこと」の表） |
| `stop_when_unlisted` | 同上 | 変更 | 変えない | 今は `watch.decided` と `watch.cap` に監視の値を入れている。この設計では、加えて `stall.until` に `watch.until`、`stall.remaining` に `watch.remaining`、`watch.exhausted` に `stall.expire` を入れる |

`NoChecks._unlisted` の入力・返り・異常系:

- 入力: 判定が `missing` の読み取り（`reading.missing` が現れていない必須のチェックの名前）
- 返り: 真なら待ちを終える。そのときの `kind` は `base_conflict`・`infra_wait`・`MOVED` のどれかか、None のまま（`missing`）である。偽なら、`Watch` が次の周で読み直す
- 異常系: 下の表

`_unlisted` の順序は次のとおりである。

必須のチェックが欠けた状態で一覧が終わったとき、マージ可否がその一覧より前に読んだ値なら、true でも false でも PR を一度読み直してから `missing` と衝突を区別する。最新なのはチェックの一覧であり、`self.pull` に持つマージ可否とは読んだ時点が違う。待つ間にマージ先へ別の PR が入ると、対象の PR の HEAD が変わらないまま衝突が生じうる。逆に、マージ先の変更を別の PR が取り消せば、対象の PR の HEAD が変わらないまま衝突が解ける。どちらの向きも、対象の PR へのマージ先の取り込みを待たずに起きる。

マージ済みの PR の衝突は読まない。今の `pending` の扱いと同じである。`self.pull` がマージ済み（`merged` が真）なら、1 へ進まず、PR を読み直さずに `kind` を置かずに真を返す（`missing`）。

0. PR を読む直前に、待ちの予算が残っているかを確かめる。PR を読むのは、1 の `hub.pull` と、4 で `self.pull` が初めから null のときの `until` の最初の読み取りである。`self.remaining` があり、その値が 0 以下なら、PR を読まずに真を返す。このとき `kind` を `infra_wait`、`short` を `unchecked`、`unlisted` を `reading.missing` にする
   - 許す読み取りの境界: 上限の時刻に読むチェックの一覧は、今の `Watch` のとおり読んでよい（`_next_wait` が上限までの残りに縮めて、上限の時刻に最後の 1 回を読む）。その一覧を読んだ後に予算が尽きていれば、PR の照会は始めない
   - `remaining` が None の監視（`stop_when_unlisted` を通さずに作った監視）は確かめずに読む
1. `self.fresh_for` が今の `reading` でなく（この一覧より前に読んだ PR で）、`mergeable` が true か false なら、`hub.pull` で PR を 1 回読み直し、`self.pull` と `self.fresh_for`（今の `reading`）を入れ替える。読み直した PR が `target` から動いていれば 5 へ、null なら 4 へ進む。読み直す前の値を、6 のために覚えておく
2. 読み直した（またはこの一覧より後に読んだ）PR がマージされずに衝突していれば（`mergeable` が false）、真。このとき `kind` を `base_conflict`、`unlisted` を `reading.missing` にする
3. この一覧より後に読んだ PR の `mergeable` が true なら、`kind` を置かずに真（今と同じ `missing`）。ただし、1 で false から true に変わったときは 6 と同じく偽にする
4. 計算中（null）なら、`self.until` で PR を読み直す。`done` は「`mergeable` が null でないか、PR が `target` から動いた」である。`stop_when_unlisted` を通さずに作った監視（`until` が None）は、`hub.pull` を 1 回だけ読む
   - 1 で読み直した PR が null のときは、同じ PR を続けて読まない。`until` へ渡す読み取りの関数は、最初の呼び出しで 1 の PR を返し、2 回目から `hub.pull` を読む。1 で読まずに `self.pull` が初めから null のときは、0 の確かめを通った後に、最初の呼び出しから `hub.pull` を読む
   - 読み取りの関数は、`hub.pull` を呼ぶたびに、その直前に `self.remaining` を確かめる。0 以下なら GitHub を読まずに、最後に読んだ PR（null のまま）を返す。`until` は眠った後、残りを確かめる前に読み取りの関数を呼ぶ（`Watch.until` は変えない）。そのため、残りの確かめを読み取りの関数の側に置く。こうすると、残りの秒まで眠って期限に達した後に PR を読むことが無くなる。`until` は null の PR を受け取り、残りが 0 なので返る。監視は `kind` を `infra_wait`、`short` を `undecided` にする
5. 読み直した PR が `target` から動いていれば、今の `__call__` と同じく `retarget` に聞く。`retarget` が真か無ければ、`kind` を `MOVED` にして真。偽なら、差し替える前の対象を `self.before` に残してから対象を差し替え、偽を返す。`reread` は、HEAD が動いたか（`before.head_sha` と新しい PR の `head_sha` が違う）で分ける
   - HEAD が動いた: `head_moved`。HEAD を固定しない（`--head` の無い）`ndf ci watch` が、待つ間の push に追いつくときである。マージ先も同時に変わっていれば、説明に両方を書く
   - HEAD が同じでマージ先だけが変わった: `base_moved`。`--base` の無い `ndf ci watch` で、待つ間に PR のマージ先が付け替えられたときである（`moved_from` はマージ先の違いでも真になり、`follow_reader` の `retarget` は `--base` が無ければ偽を返す）
6. 4 で読み直して false なら、2 と同じく真。true なら偽。1 で false から true に変わったときも偽（3 の偽も同じ）。偽を返すときは `reread` を `resolved` にする。衝突が解けた後か計算を待った後は、必須のチェックが新しく登録されうるためである。このとき `Watch` が次の周で同じ HEAD のチェックを読み直す。予算が尽きて次の周が無いときは、`Watch.run` が `expire` を呼び、`missing` でなく `infra_wait` になる（「詳細設計で決めたこと」）。まだ欠けていれば、次の呼び出しの 1 で PR を 1 回読み直してから決まる。null のまま予算が尽きたら、`kind` を `infra_wait`、`short` を `undecided` にして真

- `NoChecks._unlisted`
  - 副作用: GitHub の PR の読み取り。判定が `missing` で `mergeable` が true か false のとき 1 回（一覧より前に読んだ値のときだけ）、計算中のときは `until` の間隔で予算の残りまで。1 の読み直しが null で予算の残りが 0 なら、読み取りは 1 の 1 回だけである。期限に達した後には、どの経路でも PR を読まない
- `stop_when_unlisted`
  - 事後条件: `watch.decided` に監視、`watch.cap` に `stall.left`、`stall.until` に `watch.until`、`stall.remaining` に `watch.remaining`、`watch.exhausted` に `stall.expire` が入っている

詳細設計で決めたこと:

- `until` を項目にして `stop_when_unlisted` が入れる理由: 監視は待ちの予算（`Watch.remaining`）を持たない。`Watch.until` を受ければ、`_confirm_target` と同じ予算・間隔・眠りで PR を読み直せる。項目の既定値は None にする。監視を作る 3 か所（`ci_plan.attach_no_checks`・`land.py`・テスト）の呼び方は変えない
- 計算を待った後のチェックの読み直しを、`Watch` の次の周に任せる理由: 読み直しの手段（`Watch.reader`）は `Watch` が持つ。監視の中で読むと、読み取りの関数を監視へも渡すことになる。読み直しの後も `missing` なら、次の呼び出しの 1 で PR を 1 回読み直して決まる
- 監視がチェックの読み直しを求めた（`_unlisted` が 3・5・6 で偽を返した）まま予算が尽きた場合は、その一覧で `missing`（`precondition`）を返さない。結果は読み直しを求めた理由で分ける（下の表）。3・6 の偽（衝突の有無が決まった後）は `infra_wait` で、チェックの一覧を待ちの予算内に読み直せなかったことを示す。5 の偽（対象の差し替え）は、HEAD が動いたなら `ci_pending`、マージ先だけが変わったなら `infra_wait` である
  - 理由: その一覧は、衝突が解ける前か計算を待つ前に読んだものである。その後に必須のチェックが登録されていても、一覧には現れない。古い一覧のまま `missing` を返すと、チェックの登録を待つべき PR を設定の誤りとして止めてしまう
  - 予算の後に読み直さない理由: 利用者が `--budget` で渡した待ちの上限を超えて、チェックの一覧（ページ分割で複数の照会になりうる）と PR の照会を始めないためである（Value 2）。読み直す時間が予算に残っていれば、今と同じく `Watch` が上限の時刻に最後の 1 回を読む（`_next_wait` が上限までの残りに縮める）
  - 置き場所: 上限に達したかは `Watch.run` が自分の時計で決める。上限に達した周の判定が `missing` なら（`decided` が偽を返したときだけそこへ来る）、`Watch.run` は `exhausted`（`stall.expire`）を呼んでから上限の結果を返す。`expire` は、読み直しを求めた理由（`reread`）で種類を決める（下の表）。新しい HEAD へ差し替えた後（`head_moved`）は、新しい HEAD のチェックをまだ 1 度も読んでいない。そのため、差し替える前の一覧の `reading.missing` を新しい HEAD に結び付けず、衝突を確かめたとも書かない。CI がまだ終わっていないときと同じ `ci_pending` にする。マージ先だけが変わった後（`base_moved`）は、HEAD が同じなので一覧は今の HEAD のものである。確かめられなかったのは新しいマージ先との衝突だけなので、`infra_wait` にする。3 つの呼び手（`ndf ci watch`・`ndf ci merge --required`・リリースのマージの待ち）は、`stall.kind` があれば `NoChecks.detail` の説明で結果を組む。`ci_cli._watch` と `ci_cli` のマージは今のまま組む。リリースのマージの待ちは、`land_outcome.stalled` を変えて組む（モジュールマップの後の段落）。そのため、停止理由と説明の両方がそろって変わる。`_report` の `CI: missing` の文は出ない。引き継いだ落ちがある `ndf ci watch` は、監視に聞かずに引き継いだ落ちを返す（同じ段落）
  - 監視が決めずに `Watch` が決める理由: 監視が予算の残りを見て決めると、監視が見た後に時計が進み、`Watch` の側では予算が尽きていることがある。その場合は、`kind` の無いまま古い一覧で上限の結果が返ってしまう
  - 増える呼び出し: 無い。予算が尽きた後に GitHub を読まない

`infra_wait` の説明（`NoChecks.detail`）は、予算内に済まなかった確かめの種類（`short`）で分ける。どの説明にも、現れていない必須のチェックの名前と、打ち直せることを添える。

| `short` | 起きたこと | 説明 |
| --- | --- | --- |
| `undecided` | 予算の終わりまで GitHub が衝突の有無を計算していた | 「#N がマージ先と衝突しているかを、GitHub が待ちの予算内に決めなかった」 |
| `unchecked` | PR を読む前に予算が尽きた | 「#N がマージ先と衝突しているかを、待ちの予算内に確かめられなかった」 |
| `reread` | 衝突なしと決まった後に、チェックの一覧を読み直す前に予算が尽きた | 「#N の衝突の有無が決まった後に、必須のチェックの一覧を待ちの予算内に読み直せなかった」 |

対象を差し替えた後に予算が尽きたときは、差し替える前の対象（`self.before`）と今の対象から説明を組む。

| `short` | 種類 | 起きたこと | 説明 | 現れていない必須のチェックの名前 |
| --- | --- | --- | --- | --- |
| `head_moved` | `ci_pending` | 待つ間の push に追いついた直後に予算が尽きた | 「#N の HEAD が待つ間に <前の SHA> から <新しい SHA> へ動き、新しい HEAD の必須のチェックを待ちの予算内に読めなかった」。マージ先も変わっていれば「（マージ先 <前> → <後>）」を添える | 添えない（新しい HEAD ではまだ確かめていない） |
| `base_moved` | `infra_wait` | 待つ間にマージ先だけが付け替えられた直後に予算が尽きた | 「#N のマージ先が待つ間に <前> から <後> へ変わり、新しいマージ先と衝突しているかを待ちの予算内に確かめられなかった」 | 添える（HEAD は同じで、一覧は今の HEAD のもの） |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `NoChecks._unlisted` | PR を読めない | 通信・上限 | `hub.pull` の `GitHubError` | 呼び出し元へ返す（今の `__call__` と同じく捕まえない） | `ndf ci watch`・`ndf ci merge` は `main` の `_github_stopped`（`retry_after` があれば `infra_wait`） | 打ち直せる |
| `NoChecks._unlisted` | 予算の終わりまで計算中 | GitHub が衝突の有無を決めない | `until` が返した PR の `mergeable` が null | 止める | `infra_wait`。説明は上の表の `undecided` | 打ち直せる |
| `NoChecks._unlisted` | PR を読む前に予算が尽きた | 上限の時刻に読んだ一覧で必須のチェックが欠けていた | 0 の `self.remaining` | 止める（PR を読まない） | `infra_wait`。説明は上の表の `unchecked` | 打ち直せる |
| `NoChecks.expire` | チェックを読み直す前に予算が尽きた | 衝突が解けたか計算が終わった直後に上限が来た | `Watch.run` の上限の判定 | 止める（GitHub を読まない） | `infra_wait`。説明は上の表の `reread`。`CI: missing` の文は出ない | 打ち直せる |
| `NoChecks.expire` | 新しい HEAD のチェックを読む前に予算が尽きた | 待つ間の push に追いついた直後に上限が来た | `Watch.run` の上限の判定（`reread` が `head_moved`） | 止める（GitHub を読まない） | `ci_pending`。説明は上の表の `head_moved`。前の HEAD の現れていないチェックの名前は出ない | 打ち直せる |
| `NoChecks.expire` | 新しいマージ先との衝突を確かめる前に予算が尽きた | マージ先だけが付け替えられた直後に上限が来た | `Watch.run` の上限の判定（`reread` が `base_moved`） | 止める（GitHub を読まない） | `infra_wait`。説明は上の表の `base_moved` | 打ち直せる |
| `land_outcome.stalled` | リリースのマージの待ちで予算が尽きた | 上の 3 つの `infra_wait` のどれか | `stall.kind` が `infra_wait` | 監視の説明を付けて返す | `Landed` の種類が `infra_wait`、説明は `NoChecks.detail`。「打ち直さずに人へ戻す」は付かない | 打ち直せる |
| `NoChecks._unlisted` | 読み直した PR が動いた | 待つ間の push・マージ先の変更・クローズ | `moved_from` | 今の `__call__` と同じ（`retarget` に聞く） | 呼び手の突き合わせ（`no_checks_watch_result` など）が組む今の結果 | 今と同じ |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `Watch._round` | 判定が `pending`・`missing` 以外 | 今と同じく結果を返す（監視に聞かない） |
| `Watch._round` | 判定が `pending` か `missing`、`decided` が真 | 結果を返す |
| `Watch._round` | 判定が `pending` か `missing`、`decided` が偽か無い | `pending` は読み直す（今と同じ）。`missing` は `decided` が無ければ今と同じく結果を返し、偽なら読み直す |
| `NoChecks._unlisted` | この一覧より後に読んだ PR の `mergeable` が false | 真・`base_conflict` |
| `NoChecks._unlisted` | この一覧より前に読んだ PR の `mergeable` が false → 1 回読み直して false | 真・`base_conflict` |
| `NoChecks._unlisted` | この一覧より前に読んだ PR の `mergeable` が false → 1 回読み直して true | 偽（次の周でチェックを読み直す） |
| `NoChecks._unlisted` | この一覧より後に読んだ PR の `mergeable` が true | 真・種類なし（`missing`） |
| `NoChecks._unlisted` | この一覧より前に読んだ PR の `mergeable` が true → 1 回読み直して true | 真・種類なし（`missing`） |
| `NoChecks._unlisted` | この一覧より前に読んだ PR の `mergeable` が true → 1 回読み直して false | 真・`base_conflict` |
| `NoChecks._unlisted` | null → 読み直して false | 真・`base_conflict` |
| `NoChecks._unlisted` | null → 読み直して true | 偽（次の周で読み直す） |
| `NoChecks._unlisted` | null → 予算の終わりまで null | 真・`infra_wait` |
| `Watch.run` | 眠る秒が 0 以下で、その周の判定が `missing`、`decided` が偽 | 読み直さずに `exhausted` を呼び、上限の結果を返す。監視の `reread` が `resolved` なら `infra_wait`（`short` は `reread`）、`head_moved` なら `ci_pending`、`base_moved` なら `infra_wait` になる |
| `NoChecks._unlisted` | 4 の `until` が眠った後、読み取りの関数を呼んだ時点で予算の残りが 0 以下 | PR を読まずに最後の値（null）を返し、真・`infra_wait`（`short` は `undecided`） |
| `Classifier.cause` | 引き継いだ落ちが `check_failed`、判定が `missing` | `check_failed`（これまでは `precondition`） |
| `known_cause` | 引き継いだ落ちがあり、判定が `missing` | 真（監視に聞かない） |
| `land_outcome.stalled` | 動いていない PR で、監視の種類が `infra_wait` | `Landed(False, "infra_wait", stall.detail(elapsed))` |
| `land_outcome.stalled` | 動いていない PR で、監視の種類がそれ以外 | 今と同じく種類の文字列 |
| `Watch.run` | 眠る秒が 0 以下で、上の条件に当たらない | 今と同じく上限の結果 |
| `NoChecks._unlisted` | 1 で読み直して null、予算の残りが 0 | GitHub を読み直さずに真・`infra_wait`（`short` は `undecided`） |
| `NoChecks._unlisted` | PR を読む直前（1 か、初めから null の 4）で予算の残りが 0 以下 | PR を読まずに真・`infra_wait`（`short` は `unchecked`） |
| `NoChecks._unlisted` | マージ済みの PR | 真・種類なし（衝突を読まない。今の `pending` の扱いと同じ） |

- 繰り返しの終わる条件: `Watch.run` の予算（今と同じ）。`until` も同じ予算の残りで終わる。予算が尽きた後には PR を読まない。上限の時刻のチェックの一覧は、今と同じく読む
- 計算量の注意: PR の読み取りは、判定が `missing` のときだけ増える。`mergeable` が true か false なら 1 回、計算中なら予算の残りまで（設計書の文脈と制約）

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Watch._round` | `missing` で監視が真を返すと結果を返す | `decided` の無い `Watch` は今と同じく `missing` で返す | — |
| `Watch.run` | — | 予算の末尾の照会で `mergeable` が null か false から true に変わったとき、予算の後にチェックの一覧も PR も読まず、停止理由が `infra_wait` になり `precondition` にならない（受け入れ条件 4）。予算の残りでチェックを読み直せたときは、その一覧の判定を返す | — |
| `NoChecks._unlisted` | — | 予算の残りが 0 で、1 の読み直しが null なら、PR の読み取りが 1 回だけで `infra_wait`。上限の時刻に読んだ一覧で必須のチェックが欠け、予算の残りが 0 以下なら、PR の読み取りが 0 回で `infra_wait`（`mergeable` が手元で true か false の場合と、初めから null の場合の両方） | — |
| 結果の出力（`ndf ci watch`・`ndf ci merge --required`） | — | 衝突なしと決まった直後に予算が尽きると、結果 JSON の停止理由が `infra_wait`、説明が `reread` の文と現れない必須のチェックの名前になり、`CI: missing` を含まない。PR を読む前に尽きたときは `unchecked` の文になる | — |
| `NoChecks._unlisted` | 衝突した PR で、PR を 1 回読み直しても false なら `base_conflict`、`unlisted` に現れない必須のチェックの名前（受け入れ条件 1・3）。待ち始めに false で、待つ間にマージ先だけが変わって読み直した PR が true なら、`base_conflict` を返さず次の周でチェックを読み直す（HEAD は同じ） | 初めから true で、PR を 1 回だけ読み直して true なら `missing`（受け入れ条件 5）。待つ間にマージ先が進んで、読み直した PR が false なら `base_conflict`。null → true の間に必須のチェックが現れると、次の周の判定（待つ）を返す（受け入れ条件 4） | 予算の終わりまで null で `infra_wait`。null → false で `base_conflict`（受け入れ条件 4） |
| `NoChecks._unlisted`（期限の後の照会） | — | 時計と眠りを差し替え、`mergeable` が null のまま 4 の `until` が残りの秒まで眠ると、期限の後の PR の照会が 0 回で、`infra_wait`（`undecided`） | — |
| `NoChecks.expire`（差し替えの後） | — | HEAD を固定しない `ndf ci watch` で、1 の読み直しで PR の HEAD が動いて `retarget` が偽を返した直後に予算が尽きると、停止理由が `ci_pending`、説明が前と後の SHA を含む `head_moved` の文で、前の HEAD の現れていない必須のチェックの名前を含まない。`--base` の無い `ndf ci watch` で、HEAD が同じままマージ先だけが変わった直後に予算が尽きると、停止理由が `infra_wait`、説明が前と後のマージ先を含む `base_moved` の文で、HEAD が動いたとは書かない | — |
| `Classifier.cause`・`known_cause`（引き継いだ落ち） | `--after-merge --merge-failed lint` で、必須のチェックが欠け、一覧に完了した別のチェックがあると、PR を読まずに停止理由が `check_failed` | — | — |
| `land_outcome.stalled`（リリースのマージの待ち） | — | 衝突なしと決まった直後に予算が尽きると、`Landed` の種類が `infra_wait`、説明が `reread` の文で、「打ち直さずに人へ戻す」を含まない | — |
| `NoChecks.detail` | `base_conflict` の説明に衝突と現れない必須のチェックの名前 | `unlisted` が空（一覧が空の場面。#5230）なら今の説明 | — |
| 3 つの呼び手 | `ndf ci merge --required` でも、受け入れ条件 1 の場面で `base_conflict`（設計書の「同じ監視の呼び手」の行） | 一覧が空で衝突した PR は今と同じ `base_conflict`（受け入れ条件 6） | — |

受け入れ条件 2（テンプレートの `on_cause`）は、テンプレートを読むテストで確かめる。確かめるのは、`ci`・`ci-before-review` の `base_conflict` の行き先である（設計書のテスト設計の 2 の行）。
