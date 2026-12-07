# CI の待ち: 必須のチェックが現れないときに衝突を読む監視の詳細設計（#4604）

元の設計書: [issue-4604-design.md](./issue-4604-design.md)

## モジュールマップ

```text
plugins/ndf/
├── src/ndf/
│   └── adapters/ci.py      Watch・NoChecks・stop_when_unlisted
└── tests/adapters/test_ci_cli_watch_stall.py
```

依存の向き: `ci_cli`・`ci_plan`・`domains/release/land` → `adapters/ci`。`adapters/ci` はこの 3 つを import しない。今と同じで、循環は無い。

分け方の理由: 決定 1 のとおり、衝突の確かめは 3 つの待ちが共有する監視 `NoChecks` に置き、`Watch` は判定が `missing` のときも監視に聞く。計算中の PR を待つ読み直しは、`ndf ci watch` の成功の前の確かめ（`ci_cli._confirm_target`）が使う `Watch.until` を監視へ渡して使う。待ちの予算の数え方と間隔の方針を、`Watch` と同じものに保つためである。

`ci_plan.py` の 2 つの関数（`no_checks_watch_result`・`no_checks_merge_result`）は変えない。どちらも、止めた種類を `stall.kind`、説明を `stall.detail` から受け取って結果を組むだけで、`base_conflict` と `infra_wait` の説明は `NoChecks.detail` が組む。リリースのマージの待ち（`domains/release/land_outcome.stalled`）も `stall.kind` をそのまま返し、呼び手（`Lander._blocker`）が種類によらず止まりの結果にするので変えない。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/adapters/ci.py` | 変更 | 判定が `missing` のときも監視に聞き、監視が PR の衝突を読む | `adapters/github`・`adapters/github_pulls` | `Watch`、`NoChecks` | `Watch._round`（変更）、`NoChecks`（項目を足す）、`NoChecks.__call__`（変更）、`NoChecks._unlisted`（新設）、`NoChecks.detail`（変更）、`stop_when_unlisted`（変更） |
| `plugins/ndf/tests/adapters/test_ci_cli_watch_stall.py` | 変更 | 設計書のテスト設計の行を足す | — | — | — |

クラス図は描き直さない（設計書に「構造」のセクションは無い）。

監視の名前 `NoChecks` は変えない（設計書の決定 1 の代償で、詳細設計に任された判断）。名前を変えると、3 つの呼び手と既存のテストの参照がすべて変わる一方、振る舞いは変わらない。役割が「必須のチェックが現れない間の監視」に広がったことは、クラスの docstring の 1 行目に書く。

## 監視（`NoChecks`）と待ち（`Watch`）

満たす決定: 決定 1、決定 2、受け入れ条件 1・3・4・5・6

分け方の理由: 判定が `missing` のときの処理を `NoChecks.__call__` の中に足すと、今の「一覧が空の間」の処理と分岐が混ざる。そこで `missing` の処理を新設の `_unlisted` に分け、`__call__` は判定で振り分けるだけにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Watch._round` | `plugins/ndf/src/ndf/adapters/ci.py` | 変更 | 変えない | 判定が `pending` か `missing` のとき `decided` に聞く。`missing` で `decided` が偽なら、次の周で同じ HEAD のチェックを読み直す。ほかの判定は今と同じく聞かずに返す |
| `NoChecks` | 同上 | 変更 | 項目 `until: Optional[Callable[[Callable[[], Pull], Callable[[Pull], bool]], Pull]] = None` と `unlisted: list[str] = field(default_factory=list)` を足す | 計算中の PR を待ちの予算の残りで読み直す関数と、衝突と決めたときに現れていなかった必須のチェックの名前を持つ |
| `NoChecks.__call__` | 同上 | 変更 | 変えない | 判定が `missing` なら `_unlisted` の結果を返す。`pending` の扱い（一覧が空の間の見張り）は今と同じ |
| `NoChecks._unlisted` | 同上 | 新設 | `(self, reading: Reading) -> bool` | 必須のチェックが現れないまま一覧が終わったとき、PR の `mergeable` で、衝突（止める）・衝突なし（`missing` のまま終える）・読み直しを決める |
| `NoChecks.detail` | 同上 | 変更 | 変えない | `base_conflict` で `unlisted` があれば「現れない必須のチェック（名前）」を添える。`infra_wait` の説明を足す |
| `stop_when_unlisted` | 同上 | 変更 | 変えない | 今の差し込みに加えて、`stall.until` に `watch.until` を入れる |

`NoChecks._unlisted` の入力・返り・異常系:

- 入力: 判定が `missing` の読み取り（`reading.missing` が現れていない必須のチェックの名前）
- 返り: 真なら待ちを終える（`kind` が `base_conflict`・`infra_wait`・`MOVED` か、None のままで `missing`）。偽なら `Watch` が次の周で読み直す
- 異常系: 下の表

`_unlisted` の順序は次のとおりである。

1. `self.pull`（待ち始めか、見張りが前に読んだ PR）がマージされずに衝突していれば（`mergeable` が false）、`kind` を `base_conflict`、`unlisted` を `reading.missing` にして真
2. `self.pull.mergeable` が true なら、`kind` を置かずに真（今と同じ `missing`。待ち始めの一覧が最新なので読み直さない）
3. 計算中（null）なら、`self.until` で PR を読み直す（`done` は「`mergeable` が null でないか、PR が `target` から動いた」）。`until` が None の呼び手（差し込みの前）は、`hub.pull` を 1 回だけ読む
4. 読み直した PR が `target` から動いていれば、今の `__call__` と同じく `retarget` に聞く（真か無ければ `kind` を `MOVED` にして真、偽なら対象を差し替えて偽）
5. 読み直して false なら 1 と同じく真。true なら偽（`Watch` が次の周で同じ HEAD のチェックを読み直し、まだ欠けていれば 2 で真になる）。null のまま予算が尽きたら、`kind` を `infra_wait` にして真

- `NoChecks._unlisted`
  - 副作用: GitHub の PR の読み取り（計算中のときだけ。`until` の間隔で予算の残りまで）
- `stop_when_unlisted`
  - 事後条件: `watch.decided` に監視、`watch.cap` に `stall.left`、`stall.until` に `watch.until` が入っている

詳細設計で決めたこと:

- `until` を項目にして `stop_when_unlisted` が入れる理由: 監視は待ちの予算（`Watch.remaining`）を持たない。`Watch.until` を受ければ、`_confirm_target` と同じ予算・間隔・眠りで PR を読み直せる。項目の既定値を None にし、監視を作る 3 か所（`ci_plan.attach_no_checks`・`land.py`・テスト）の呼び方は変えない
- 計算を待った後のチェックの読み直しを `Watch` の次の周に任せる理由: 読み直しの手段（`Watch.reader`）は `Watch` が持つ。監視の中で読むと、読み取りの関数を監視へも渡すことになる。読み直しの後も `missing` なら、`self.pull.mergeable` が true なので次の呼び出しで真になる
- 計算が決まった後に予算が尽きて次の周が無いときは、チェックを読み直さずに `missing` で終える。予算を使い切った待ちで、ほかの判定へ移る余地が無いためである

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `NoChecks._unlisted` | PR を読めない | 通信・上限 | `hub.pull` の `GitHubError` | 呼び出し元へ返す（今の `__call__` と同じく捕まえない） | `ndf ci watch`・`ndf ci merge` は `main` の `_github_stopped`（`retry_after` があれば `infra_wait`） | 打ち直せる |
| `NoChecks._unlisted` | 予算の終わりまで計算中 | GitHub が衝突の有無を決めない | `until` が返した PR の `mergeable` が null | 止める | `infra_wait`。説明に「#N がマージ先と衝突しているかを、GitHub が待ちの予算内に決めなかった」と現れない必須のチェックの名前 | 打ち直せる |
| `NoChecks._unlisted` | 読み直した PR が動いた | 待つ間の push・マージ先の変更・閉じた | `moved_from` | 今の `__call__` と同じ（`retarget` に聞く） | 呼び手の照らし合わせ（`no_checks_watch_result` など）が組む今の結果 | 今と同じ |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `Watch._round` | 判定が `pending`・`missing` 以外 | 今と同じく結果を返す（監視に聞かない） |
| `Watch._round` | 判定が `pending` か `missing`、`decided` が真 | 結果を返す |
| `Watch._round` | 判定が `pending` か `missing`、`decided` が偽か無い | `pending` は読み直す（今と同じ）。`missing` は `decided` が無ければ今と同じく結果を返し、偽なら読み直す |
| `NoChecks._unlisted` | 読んである PR の `mergeable` が false | 真・`base_conflict` |
| `NoChecks._unlisted` | 読んである PR の `mergeable` が true | 真・種類なし（`missing`） |
| `NoChecks._unlisted` | null → 読み直して false | 真・`base_conflict` |
| `NoChecks._unlisted` | null → 読み直して true | 偽（次の周で読み直す） |
| `NoChecks._unlisted` | null → 予算の終わりまで null | 真・`infra_wait` |
| `NoChecks._unlisted` | マージ済みの PR | 真・種類なし（衝突を読まない。今の `pending` の扱いと同じ） |

- 繰り返しの終わる条件: `Watch.run` の予算（今と同じ）。`until` も同じ予算の残りで終わる
- 計算量の注意: PR の読み取りは、判定が `missing` で計算中のときだけ増える（設計書の文脈と制約）

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Watch._round` | `missing` で監視が真を返すと結果を返す | `decided` の無い `Watch` は今と同じく `missing` で返す | — |
| `NoChecks._unlisted` | 衝突した PR で `base_conflict`、`unlisted` に現れない必須のチェックの名前（受け入れ条件 1・3） | 初めから true で PR を読み直さずに `missing`（受け入れ条件 5）。null → true の間に必須のチェックが現れると、次の周の判定（待つ）を返す（受け入れ条件 4） | 予算の終わりまで null で `infra_wait`。null → false で `base_conflict`（受け入れ条件 4） |
| `NoChecks.detail` | `base_conflict` の説明に衝突と現れない必須のチェックの名前 | `unlisted` が空（一覧が空の場面。#5230）なら今の説明 | — |
| 3 つの呼び手 | `ndf ci merge --required` でも条件 1 の場面で `base_conflict`（設計書の「同じ監視の呼び手」の行） | 一覧が空で衝突した PR は今と同じ `base_conflict`（受け入れ条件 6） | — |

受け入れ条件 2（テンプレートの `on_cause`）は、テンプレートを読むテストで `ci`・`ci-before-review` の `base_conflict` の行き先を確かめる（設計書のテスト設計の 2 の行）。
