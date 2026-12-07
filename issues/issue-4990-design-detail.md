# 承認の後のマージ: 保護のある本番ブランチでも、承認を 1 回記録すれば NDF がマージするの詳細設計（#4990）

元の設計書: [issue-4990-design.md](./issue-4990-design.md)。この文書は、設計書の構成要素をファイルと関数の粒度へ下ろす。決定の中身と理由は設計書の「決定の記録」にあり、ここでは番号で指す。

## モジュールマップ

この設計では、新しいファイルを作らず、既存の 6 つのモジュールに関数を足す。触るファイルと依存の向きは次のとおりである（`*` は関数を新設するファイル）。

```text
plugins/ndf/src/ndf/
├── ci_cli.py                 # _send_merge・_Reading.expect を変える
├── ci_plan.py *              # method_check・reconcile_merged を変え、plain_merge を足す
├── ci_queue_merged.py *      # 記録の読み書きと通常のマージの突き合わせを足す
└── adapters/
    ├── github.py *           # _merge_with を変え、保護つきの照会の読み取りを足す
    ├── github_merge.py *     # 保護の判定（純粋な関数）と照会の文を足す
    └── github_queue.py *     # 適用前のコミットと PR の事実を 1 回で読む関数を足す
```

依存の向きは次の 2 本である。`ci_cli` → `ci_plan` → `ci_queue_merged` → `adapters.github_queue` と、`ci_plan` → `adapters.github` → `adapters.github_merge` である。`github_merge` は応答の dict を受けて判定するだけで、ほかのモジュールを呼ばない。逆向きの依存は足さないので、循環は無い。

分け方の理由:

- 保護の判定（決定 6）は、GraphQL の応答を受けて分類を返す純粋な関数として `github_merge.py` に置く。`github_merge.verify` と `refusal_kind` が既にここにあり、同じ照会の応答を同じ場所で照らせる。GitHub の代役を使わずに、表の組み合わせを単体テストで網羅できる
- 照会を打つ処理（ページ送りを含む）は `github.py` の `GitHub` に置く。今の `_verify_read` と同じ場所で、送る直前の照会とマージの要求の間に書き込みを挟まない順序（決定 4）を 1 つのメソッドの中で守れる
- 通常のマージの記録（`ndf:merge-send`・`ndf:merge-check`）と突き合わせは `ci_queue_merged.py` に置く。キューの突き合わせの `config_drift`・`revoked_before` を共有するためである（決定 2）。キューの記録は `core/merge_approval.py` にあるが、新しい記録の読み手は通常のマージの突き合わせだけなので、読み手の近くに置く。キューの記録の読み手（`queue_records_of`）は、コメントの目印の文字列が違うので、新しい記録を数えない
- 送る順序（記録 → 照会 → 要求 → 突き合わせ → 記録）の組み立ては `ci_plan.plain_merge` に置く。キューの経路の `ci_plan.queue_merge` と同じ置き方にそろえる
- 適用前のコミットと、マージの後の PR の事実（マージ先・マージの時刻）を 1 回の照会で読むため（決定 2 の読み取りの回数の表）、`github_queue.py` の履歴の照会に PR の項目を足す。設計書の「設計の結果」の触るファイルに、このファイルを足した

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/ci_plan.py` | 変更 | 送り方を決め、承認に結び付いた通常のマージの順序を組む | `ci_queue_merged`・`adapters.github`・`core.merge_method` | `ci_plan`、`Plan` | `Plan`（変更）、`method_check`（変更）、`plain_merge`（新設）、`reconcile_merged`（変更）、`_unreconciled`（変更）、`UNENFORCEABLE`（削除） |
| `plugins/ndf/src/ndf/ci_cli.py` | 変更 | `ndf ci merge` の結果を組み立てる | `ci_plan` | `ci_cli`、`_Reading` | `_send_merge`（変更）、`_Reading.expect`（変更） |
| `plugins/ndf/src/ndf/ci_queue_merged.py` | 変更 | マージの後の突き合わせと、通常のマージの記録を持つ | `adapters.github_queue`・`core.merge_approval`・`core.release_approval` | `ci_queue_merged` | `PlainBinding`・`PlainSend`・`PlainCheck`・`PlainRecords`（新設）、`render_send`・`render_check`・`plain_records`・`reusable_send`・`pick_plain`・`config_drift_at`・`stale_base_of`・`rejection_ids`・`plain_warnings`・`plain_result`・`plain_reconcile`（新設）、`config_drift`（変更） |
| `plugins/ndf/src/ndf/adapters/github.py` | 変更 | 送る直前の照会とマージの要求を打つ | `adapters.github_merge`・`adapters.github_queue` | `GitHub` | `_merge_with`（変更）、`_guarded_read`（新設）、`_queue_refusal`（新設） |
| `plugins/ndf/src/ndf/adapters/github_merge.py` | 変更 | 送る直前の照会の文と、承認・保護の判定を持つ | 無し | `github_merge`、`MergeExpect`、`MergeRoute` | `Guard`・`Pin`・`RequiredCheck`・`Required`・`CheckResult`（新設）、`guarded_verify_query`・`pin_of`・`required_of`・`chosen_results`・`check_verdict`・`review_verdict`・`state_verdict`・`protection_stop`（新設）、`MergeExpect`・`MergeRoute`（変更） |
| `plugins/ndf/src/ndf/adapters/github_queue.py` | 変更 | 適用前のコミットを求める | `adapters.github`（Protocol） | `github_queue` | `MergedBasis`（新設）、`merged_basis`（新設）、`pre_merge_commit`（変更。中身を `merged_basis` へ移す） |
| `plugins/ndf/tests/adapters/test_ci_cli_target.py` | 変更 | 承認に結び付いた `direct`・保護のある `strict` の送り方と止まり方を縛る | — | — | — |
| `plugins/ndf/tests/adapters/test_ci_cli_queue_merged.py` | 変更 | マージの後の突き合わせと打ち直しを縛る | — | — | — |
| `plugins/ndf/tests/adapters/test_github_merge.py` | 変更 | 保護の判定の純粋な関数を縛る | — | — | — |
| `plugins/ndf/skills/release/references/release-workflow.md` | 変更 | 断ると書いた記述を消し、新しい `outputs` の値を受けたら利用者へ知らせると定める | — | — | — |
| `docs/specifications/ndf-release-approval-from-settings.md`・`docs/specifications/ndf-ci-merge-queue-self-check.md` | 変更 | 断ると書いた記述を、事前に防ぐ範囲とマージの後に知らせる内容へ書き換える | — | — | — |

## 送り方の決定（`ci_plan.method_check`）

満たす決定: 決定 1・決定 3・決定 5、受け入れ条件 1・2・3・6・9

分け方の理由: 印は新しい送り方の種類を作らず、今の `Plan` に欄を足して持たせる。`_send_merge` の分岐（キュー・早送り・通常のマージ）を 1 つ増やすだけで済み、印の無い送り方は欄の既定値で今の経路を通る（決定 3）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Plan` | `plugins/ndf/src/ndf/ci_plan.py` | 変更 | 欄を足す: `bound: bool = False`、`method: str = ""`、`base_tip: str = ""` | `bound` が真なら「キューへ切り替えない」「マージの後に突き合わせる」の 2 つの印を同時に表す。`method` は設定の `merge.method`（`direct`・`strict`）、`base_tip` は `strict` で最新化を確かめた本番ブランチの先頭 |
| `method_check` | `plugins/ndf/src/ndf/ci_plan.py` | 変更 | 変えない: `(args, hub, pull, pair) -> tuple[Plan, Optional[dict]]` | 承認の値つきの `direct` と規則のある `strict` を断らず、`rule_refusal` を通した後に `Plan(bound=True, ...)` を返す |
| `UNENFORCEABLE` | `plugins/ndf/src/ndf/ci_plan.py` | 削除 | — | 使う箇所が無くなるので消す |

`Plan` の 2 つの印を 1 つの欄 `bound` にまとめた理由: 設計書は 2 つの印を挙げる。どちらも「承認に結び付いた `direct` と保護のある `strict`」のときだけ真になり、片方だけが真になる送り方が無い。欄を分けると、片方だけを立てた組み合わせをテストで扱う必要が生じる。

- `method_check`
  - 事後条件: 承認の値つきの本番宛ての `direct` か規則のある `strict` で、`rule_refusal` が None なら、次の値を返す。`Plan(bound=True, branch=pull.base_ref, commit=strategy.merge_commit, method=strategy.merge_method, base_tip=<strict なら compare_tip の tip、direct なら空>)`。承認の値の無い呼び出し・`merge-queue`・規則の無い `strict` の返り値は今と同じ
  - 副作用: `strict` では今と同じ比較の GET 1 回（`hub.compare_tip`）。回数は変わらない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `method_check` | 規則と設定が食い違う | `direct` なのに merge queue がある、`strict` なのに最新化を求めない、head が最新を含まない | `merge_method.rule_refusal` | 止める | `refused`（食い違いの理由の文。承認の値の無い呼び出しと同じ文）、終了コードは今の `refused` と同じ | 後始末は無い。設定か PR を直して打ち直せる |
| `method_check` | 規則か設定を読めない | 権限・通信 | `hub.method_rules` が None、`_strategy_of` が None | 止める（今と同じ） | `refused` | 打ち直せる |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `method_check` | 承認の値なし | 今と同じ（変えない） |
| `method_check` | 承認の値つき・`merge-queue` | `_queue_plan`（変えない） |
| `method_check` | 承認の値つき・`direct`・`rule_refusal` が None | `Plan(bound=True, method="direct")` |
| `method_check` | 承認の値つき・`strict`・規則なし | `_fast_forward_plan`（変えない） |
| `method_check` | 承認の値つき・`strict`・規則あり・`rule_refusal` が None | `Plan(bound=True, method="strict", base_tip=tip)` |
| `method_check` | 承認の値つき・`direct` か `strict`・`rule_refusal` が理由を返す | `refused`（食い違いの理由） |

`direct` では規則の照らし合わせのために `hub.method_rules` を読む。今の `direct` の断りは規則を読む前に返していたが、受け入れ条件 6 の「`direct` なのに merge queue がある」を照らすには規則が必要である。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `method_check` | 承認の値つきの `direct`（規則なし・従来の保護だけ・ルールセットだけ）と規則のある `strict` で `bound=True` の `Plan` が返り、`strict` では `base_tip` が `compare_tip` の値 | 承認の値の無い `direct`・`strict`、`merge-queue`、規則の無い `strict` の返り値が今と同じ（受け入れ条件 9） | `direct` で merge queue がある、`strict` で最新化を求めない、head が最新を含まない、規則を読めない、で `refused` |

## マージの送信（`GitHub.merge` と `github_merge`）

満たす決定: 決定 3・決定 4・決定 5・決定 6、受け入れ条件 4・5・6・11、不変条件 I1・I2

分け方の理由: 判定（決定 6 の条件 1・3・4・5 と決定 5 の本番の先頭）は `github_merge` の純粋な関数に分け、`GitHub` は照会を打って応答を渡すだけにする。照会の文は「キューへ切り替えない」印のある送り方だけが使う別の関数（`guarded_verify_query`）にし、今の `verify_query` には手を入れない。印の無い送り方の照会が変わらないことを、関数が別であることで保つ（受け入れ条件 9）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Guard` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `NamedTuple(commit: str, strict: bool, base_tip: str)` | 保護の判定に使う承認側の値（承認した方式・`strict` か・最新化を確かめた本番の先頭） |
| `MergeExpect` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 変更 | 欄を足す: `guard: Optional[Guard] = None`、`record_send: Optional[Callable[[], Optional[MergeOutcome]]] = None` | `guard` があれば保護つきの照会で照らし、405 でキューへ切り替えない。`record_send` は送る直前の照会の前に 1 回呼ぶ |
| `MergeRoute` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 変更 | 欄を足す: `no_queue: bool = False` | 真なら 405 を受けてもキューへ入れない |
| `guarded_verify_query` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(body: str = "", after: PageCursors = PageCursors()) -> str` | `verify_query` の項目に、規則・チェックの結果・レビュー・`isDraft`・`mergeStateStatus`・本番の先頭・テストマージコミット・`updatedAt` を並べた照会の文 |
| `Pin` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `NamedTuple(head: str, base: str, base_tip: str, test_merge: str, updated_at: str)` | ページの間で変わっていないかを照らす 5 つの値（決定 6 の「ページを足すときの結び付け」） |
| `pin_of` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(repo: dict) -> Optional[Pin]` | 応答から `Pin` を読む。どれかが欠ければ None |
| `RequiredCheck` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `NamedTuple(context: str, app_id: Optional[int])` | 必須チェック 1 つ（名前と送り手の App） |
| `Required` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `NamedTuple(checks: tuple[RequiredCheck, ...], approvals: Optional[int], fine: tuple[str, ...], linear: bool, methods: Optional[tuple[str, ...]], unverifiable: tuple[str, ...])` | 読み直した規則を、NDF が照らす形へまとめたもの |
| `required_of` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(repo: dict) -> Optional[Required]` | ルールセットの規則（`Ref.rules`）と従来の保護（`Ref.branchProtectionRule`）を、決定 6 の「規則の種類による扱い」の表で分ける。読めなければ None |
| `CheckResult` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `NamedTuple(name: str, kind: str, app_id: Optional[int], state: str, at: Optional[float])` | 評価に使う結果 1 つ。`kind` は `check_run` か `status` |
| `chosen_results` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(commit: dict) -> list[CheckResult]` | 1 つのコミットの結果から、決定 6 の「評価する結果の選び方」の 1〜3 で評価する結果だけを残す |
| `check_verdict` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(req: RequiredCheck, merge: Sequence[CheckResult], head: Sequence[CheckResult], now: float) -> Optional[tuple[str, str]]` | 必須チェック 1 つの合否。合格なら None、不合格なら `(拒否の分類, 理由の文)` |
| `review_verdict` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(req: Required, reviews: Sequence[dict], decision: Optional[str]) -> Optional[tuple[str, str]]` | 決定 6 の条件 3 の判定 |
| `state_verdict` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(is_draft: Optional[bool], merge_state: Optional[str]) -> Optional[tuple[str, str]]` | 決定 6 の条件 4 の判定 |
| `protection_stop` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(number: int, repo: dict, guard: Guard, now: float) -> Optional[MergeOutcome]` | 決定 5 の本番の先頭と、決定 6 の条件 5 → 1 → 3 → 4 の順に照らし、最初に止まった条件の結果を返す。すべて通れば None |
| `GitHub._merge_with` | `plugins/ndf/src/ndf/adapters/github.py` | 変更 | 変えない | `expect.guard` があれば、`record_send` → `_guarded_read` → `verify` → `protection_stop` の順に照らしてから送る。405 では `_queue_refusal` を返し、キューへ入れない |
| `GitHub._guarded_read` | `plugins/ndf/src/ndf/adapters/github.py` | 新設 | `(number: int, variables: dict[str, Any], expect: MergeExpect) -> tuple[dict[str, Any], int] \| MergeOutcome` | 保護つきの照会を打ち、後続のページを先頭の `Pin` に固定して読み、最後のページで `Pin` を照らす。応答をまとめた dict と並べたバージョンの件数を返し、ページの間で動いたら `TARGET_MOVED` の結果を返す |
| `GitHub._queue_refusal` | `plugins/ndf/src/ndf/adapters/github.py` | 新設 | `(pull: Pull, exc: GitHubError) -> MergeOutcome` | 405 を受けた印のある送り方で、キューの状態を 1 回読み、キューが有効なら案内つきの `refused`、それ以外は今の拒否の分類を返す |
| `GitHub.merge` | `plugins/ndf/src/ndf/adapters/github.py` | 変更 | 変えない | `expect.guard` があれば `MergeRoute(no_queue=True)` で組む |

`check_verdict` が head とテストマージコミットの結果を別の引数で受ける理由: 決定 6 の「結果を読むコミット」は、テストマージコミットに結果があればそれを使う。無ければ head の結果を使う。2 つを混ぜた一覧で受けると、どちらのコミットの結果かを `CheckResult` に持たせることになり、選び方の 1〜3 がコミットをまたいで働いてしまう。

`protection_stop` が条件 5 を先に照らす理由: 条件 5 は打ち直しても進まない `refused` である。条件 1 の `not_ci` を先に返すと、利用者は待って打ち直し、その後に `refused` を受ける。

- `GitHub._merge_with`
  - 事前条件: `expect.guard` があるときは `expect.always` が真（承認に結び付いたマージだけが `guard` を持つ）
  - 事後条件: `guard` があるとき、`record_send` が止める結果を返した・照会が止めた場合は、マージの要求を送っていない。最後の照会とマージの要求の間に GitHub への書き込みが無い
  - 副作用: `record_send` が PR へのコメント 1 件を書く（同じ承認の記録が既にあれば書かない）。照会は GraphQL 1 回＋100 件を超えるページごとに 1 回。405 のときだけキューの状態の照会 1 回
- `GitHub._guarded_read`
  - 副作用: GraphQL の照会。後続のページのチェックの結果は、`repository.object(oid:)` に先頭のページの `test_merge`・`head` を指定して読む。規則は先頭のページの `base` の `ref` から、レビューは PR から読む。最後のページに `Pin` の 5 つの値を並べる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `GitHub._merge_with` | 送信の記録を書けない | 通信・権限 | `record_send` が結果を返す | 止める。照会もマージの要求も送らない | `record_send` が返した分類（`unknown`）と理由の文 | 打ち直せる |
| `GitHub._guarded_read` | ページの間に `Pin` のどれかが変わった | PR の更新・本番の進み・コメントとレビューの追加 | 最後のページの `Pin` と先頭のページの比較 | 止める | `TARGET_MOVED` | 打ち直すと先頭のページから読む |
| `GitHub._guarded_read` | 照会が誤りを返す | 通信・権限 | `GitHubError` | 規則か PR の値が無いときは `unknown` で止める。届かない・上限は今の `_verify_read` と同じく投げ直す | `unknown` | 打ち直せる |
| `protection_stop` | `strict` で本番の先頭が `guard.base_tip` と違う | 必須チェックを待つ間に本番が進んだ | `Pin.base_tip` | 止める | `TARGET_MOVED`（決定 5） | 最新化してから打ち直す |
| `protection_stop` | NDF が照らせない規則がある | `Required.unverifiable` が空でない・直線の履歴で `merge`・`methods` に承認した方式が無い・細かいレビューの条件 | `required_of`・`review_verdict` | 止める | `refused`。理由の文は規則の名前と `QUEUE_GUIDE` | 設定を変えるまで進まない |
| `check_verdict` | 必須チェックが失敗・実行中・未報告・期限切れ | CI の結果 | 選んだ結果の値と時刻 | 止める | `not_ci` | 待って打ち直せる |
| `check_verdict` | 指定の App の結果がコミットステータスだけ | 利用先の設定 | 決定 6 の「送り手と同じ名前の結果」の表の最後の行 | 止める | `refused`（`QUEUE_GUIDE` つき） | 設定を変えるまで進まない |
| `review_verdict` | 承認の数の不足・変更の要求・`reviewDecision` の未達 | レビュー | 最新のレビューの数え上げ | 止める | `not_ci` | レビューの後に打ち直せる |
| `review_verdict` | レビューの一覧を読めない・`reviewDecision` が表に無い値 | 通信・GitHub の新しい値 | 応答の形 | 止める | `unknown` | 打ち直せる |
| `state_verdict` | 下書き・`BLOCKED`・`BEHIND`・`DIRTY`・`UNKNOWN`・値なし | PR の状態 | `isDraft`・`mergeStateStatus` | 止める | `not_ci`・`base_conflict`・`unknown` | 打ち直せる |
| `GitHub._queue_refusal` | 405 でキューが有効 | 送る直前に merge queue が足された | キューの状態の照会の `isMergeQueueEnabled` | 止める。キューへ入れない | `refused`。`merge.method` を `merge-queue` に直す案内 | 設定を直して承認し直す |
| `GitHub._queue_refusal` | 405 でキューが無い・状態を読めない | 必須チェック・競合など | 照会の結果か `GitHubError` | 今の拒否の分類を返す | `refusal_kind` の分類 | 打ち直せる |

`check_verdict` で時刻を読めない結果を数えない扱いと、`review_verdict` で `reviewDecision` が値なしなら止めない扱いは、設計書の決定 6 にある。

### 分岐の条件と結果

`check_verdict` と `review_verdict` と `state_verdict` の判定表は、設計書の決定 6 の 3 つの表をそのまま使う。3 つの表は、送り手と同じ名前の結果・5 つの条件・規則の種類による扱いである。ここで足すのは、表の行を関数の中で照らす順序だけである。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `protection_stop` | `required_of` が None | `unknown` |
| `protection_stop` | `guard.strict` で `Pin.base_tip != guard.base_tip` | `TARGET_MOVED` |
| `protection_stop` | 条件 5 が未達 | `refused` |
| `protection_stop` | 必須チェックのどれかで `check_verdict` が値を返す | その値（`refused` があれば `not_ci` より先に返す） |
| `protection_stop` | `review_verdict` が値を返す | その値 |
| `protection_stop` | `state_verdict` が値を返す | その値 |
| `protection_stop` | どれも返さない | None（送る） |
| `check_verdict` | テストマージコミットに同じ名前の結果がある | テストマージコミットの結果だけで判定する |
| `check_verdict` | テストマージコミットに無く head にある | head の結果だけで判定する |
| `check_verdict` | どちらにも無い | `not_ci`（未報告） |

- 繰り返しの終わる条件: `_guarded_read` は、チェック・規則・レビューのそれぞれで `pageInfo.hasNextPage` が偽になるまで読む。ページ数の上限は今の `_page_cap` と同じ値を使い、超えたら `unknown` で止める
- 計算量の注意: `chosen_results` は 1 つのコミットの結果を 1 回なめて辞書にまとめる。必須チェックごとに全結果を探し直さない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `CHECK_TTL` | 定数（秒） | `plugins/ndf/src/ndf/adapters/github_merge.py` | `7 * 24 * 3600`（決定 6 の有効期間） |
| `CHECKED_KINDS` | 定数（集合） | `plugins/ndf/src/ndf/adapters/github_merge.py` | `REQUIRED_STATUS_CHECKS`・`PULL_REQUEST`・`REQUIRED_LINEAR_HISTORY` |
| `IGNORED_KINDS` | 定数（集合） | `plugins/ndf/src/ndf/adapters/github_merge.py` | `CREATION`・`DELETION`・`NON_FAST_FORWARD`・`BRANCH_NAME_PATTERN`・`TAG_NAME_PATTERN` |
| `PASSING_CONCLUSIONS` | 定数（集合） | `plugins/ndf/src/ndf/adapters/github_merge.py` | `SUCCESS`・`NEUTRAL`・`SKIPPED` |
| `MERGEABLE_STATES` | 定数（集合） | `plugins/ndf/src/ndf/adapters/github_merge.py` | `CLEAN`・`HAS_HOOKS`・`UNSTABLE` |
| `QUEUE_GUIDE` | 定数（文） | `plugins/ndf/src/ndf/adapters/github_merge.py` | 「`merge.method` を `merge-queue` にするか `merge.actor: human` にする」の案内 |

規則の種類は、照らす・読み飛ばすの 2 つの集合だけを持ち、どちらにも無い種類を「確かめられない」とする。今後 GitHub が足す種類を、表を直さずに安全側へ倒すためである（決定 6）。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ PR への `ndf ci merge` の打ち直し、人の画面の操作 | PR のコメント・PR の先頭・本番ブランチ | 取らない。マージの要求に先頭の SHA を添え、GitHub の 409 に任せる（受け入れ条件 5） | 送信の記録は同じ承認なら使い回すので、打ち直しても 1 件のまま（決定 4） |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `protection_stop` | 止めた条件と、規則・チェックの名前 | 結果 JSON の `summary`（`MergeOutcome.detail`） | token・コメントの本文 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `guarded_verify_query` | `github_merge._verify_fields`・`verify_query` | `grep -n "def _verify_fields\|def verify_query" plugins/ndf/src/ndf/adapters/github_merge.py` | `_verify_fields` を呼んで項目を足す。`verify_query` は変えない |
| `required_of` | `core.merge_method.rule_refusal`・`GitHub.method_rules`・`github_merge.ruleset_merge_methods` | `grep -rn "def method_rules\|def ruleset_merge_methods\|def _rule_params" plugins/ndf/src/ndf` | `method_rules` は REST の一覧で、従来の保護の必須チェックを読まないので使えない（決定 6 の採らなかった案）。`ruleset_merge_methods` は REST の形の規則を読むので使えない。GraphQL の形を読む関数を新設する |
| `chosen_results`・`check_verdict` | `ci_cli` のチェックの待ち（`Reading`） | `grep -rn "class Reading\|def read_checks" plugins/ndf/src/ndf` | 待ちは `--required` の名前で結果を読むだけで、check suite の選び方・送り手・期間を持たないので使えない。待ちの処理は条件 2 としてそのまま残す |
| `state_verdict` | `github_merge.refusal_kind`・`_REFUSAL_KINDS` | `grep -n "_REFUSAL_KINDS" plugins/ndf/src/ndf/adapters/github_merge.py` | 分類の表は使う。`refusal_kind` は先頭の SHA の比較を含み、`isDraft` を読まないので、表だけを共有する |
| `pin_of` | `github_merge.target_of` | `grep -rn "def target_of" plugins/ndf/src/ndf` | マージ先と先頭は `target_of` で読み、残りの 3 つを足す |
| `GitHub._guarded_read` | `GitHub._verify_read`・`github_queue.verified_or_leave` | `grep -n "def _verify_read" plugins/ndf/src/ndf/adapters/github.py` | 最初のページは `_verify_read` と同じ手順（`before_verify` の本文を並べる・部分の誤り）で打つ。ページ送りだけを足す |
| `GitHub._queue_refusal` | `GitHub._queue_state`・`github_merge.refusal_kind` | `grep -n "def _queue_state" plugins/ndf/src/ndf/adapters/github.py` | `_queue_state(pull, None)` で `isMergeQueueEnabled` を読み、キューが無ければ今の分類の手順を呼ぶ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `required_of` | ルールセットだけ・従来の保護だけ・両方で、必須チェック（送り手あり・なし）と承認の数を読む | `branchProtectionRule` が値なしで誤り無し → 従来の条件なし。`CREATION` などだけ → 照らす規則なし | `WORKFLOWS`・`REQUIRED_DEPLOYMENTS`・`UNKNOWN`・表に無い種類・従来の `requiresDeployments` などが真 → `unverifiable` に入る。読めない → None |
| `chosen_results` | ワークフローごとに最新の check suite だけを残す | 作成の時刻が同じなら `databaseId` が最大の check suite。同じ check suite の同じ名前は `databaseId` が最大 | 古い成功と新しい失敗・実行中 → 新しい方が残る |
| `check_verdict` | `SUCCESS`・`NEUTRAL`・`SKIPPED` で 7 日以内 → 合格。送り手の表の合格の行 | ちょうど 7 日前・時刻なし → 数えない。テストマージコミットにだけ結果がある・head にだけある | 送り手の表の `not_ci` と `refused` の各行。head は合格でテストマージコミットが失敗 → `not_ci` |
| `review_verdict` | 規則なし → None。承認の数を満たし変更の要求なし・`reviewDecision` 値なし → None | 承認の数 0 で `CHANGES_REQUESTED` あり → `not_ci` | 承認の不足（`reviewDecision` が `APPROVED` でも）→ `not_ci`。一覧なし・表に無い値 → `unknown`。細かい条件 → `refused` |
| `state_verdict` | `isDraft` 偽で `CLEAN`・`HAS_HOOKS`・`UNSTABLE` → None | `isDraft` 真で `CLEAN` → `not_ci` | `BLOCKED`・`BEHIND` → `not_ci`、`DIRTY` → `base_conflict`、`UNKNOWN`・表に無い値・値なし・`isDraft` 値なし → `unknown` |
| `protection_stop` | すべて通れば None | `direct` で規則なし → 条件 1・3 なしで送る | `strict` で本番の先頭が違う → `TARGET_MOVED`。条件 5 と条件 1 が両方未達 → `refused` |
| `GitHub._guarded_read` | ページ 1 つで照会 1 回 | チェック 101 件で 2 ページ。後続のページは先頭のページの SHA で読む | ページの間に `Pin` の 5 つのどれかが変わる → `TARGET_MOVED` |
| `GitHub._merge_with` | 印のある送り方で、記録 → 照会 → 要求の順に打つ | 印の無い送り方は `verify_query` のまま、100 件を超えてもページを読まない（受け入れ条件 9） | 記録を書けない → 照会も要求も送らない。405 でキューあり → `refused`、キューなし → 今の分類 |

## マージの後の突き合わせ（`ci_queue_merged`）

満たす決定: 決定 2・決定 4・決定 5、受け入れ条件 7、不変条件 I3

分け方の理由: 4 つの突き合わせ（`base_drift`・`config_drift`・`approval_revoked`・`stale_base`）は、適用前のコミットを 1 回求めて共有する（決定 2）。そのため `config_drift` から「適用前のコミットを受け取って設定を照らす」部分を `config_drift_at` へ切り出し、キューの経路の `config_drift` はその関数を呼ぶ形に変える。キューの経路の読み取りの回数と結果は変わらない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `MergedBasis` | `plugins/ndf/src/ndf/adapters/github_queue.py` | 新設 | `NamedTuple(before: Optional[str], base_ref: Optional[str], merged_at: Optional[str])` | マージの後の PR の事実と、適用前のコミット |
| `merged_basis` | `plugins/ndf/src/ndf/adapters/github_queue.py` | 新設 | `(hub: GitHub, number: int, merge_sha: str, method: str) -> MergedBasis` | 履歴の照会の最初のページに PR のマージ先とマージの時刻を並べ、適用前のコミットと一緒に返す |
| `pre_merge_commit` | `plugins/ndf/src/ndf/adapters/github_queue.py` | 変更 | 変えない | `merged_basis(...).before` を返す |
| `config_drift_at` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(hub: Any, base_ref: str, before: Optional[str], approved: Optional[str]) -> str` | 適用前のコミットの設定の oid を承認した値と照らし、`ok`・`drift`・`unknown` を返す |
| `config_drift` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 変更 | 変えない | `pre_merge_commit` で適用前のコミットを求めてから `config_drift_at` を呼ぶ |
| `stale_base_of` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(hub: Any, before: Optional[str], head: str) -> str` | 適用前のコミットを head が含むかを比較の GET 1 回で照らし、`ok`・`true`・`unknown` を返す |
| `rejection_ids` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(w: Any, merged_at: Optional[str], seen: Sequence[Authored], anchor: int) -> tuple[int, ...]` | `revoked_before` が `yes` と判定したときに、判定に使った却下のコメントの ID を返す |
| `plain_warnings` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(w: Any, basis: MergedBasis, bound: PlainBinding, strict: bool, seen: Sequence[Authored], anchor: int) -> PlainFound` | 4 つを突き合わせ、違いか `unknown` の項目だけを載せた `outputs`、注意の文、却下の ID を返す |
| `plain_result` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(number: int, merge_sha: str, found: PlainFound, how: str, note: str = "") -> dict` | `ok` の結果 JSON を組む。`summary` の末尾に注意の文と `note` を添える |

`merged_basis` で、設計書の決定 2 の表に挙がる「マージした主体」を読まない理由: 決定 4 で、マージした主体は経路の判定に使わないと決めており、突き合わせの 4 つの項目も使わない。読み手の無い値を読まない。

`PlainFound` は `NamedTuple(outputs: dict[str, Any], notes: list[str], revoked_by: tuple[int, ...])` で、保存先は `plugins/ndf/src/ndf/ci_queue_merged.py` である。

- `plain_warnings`
  - 事前条件: `w.bound` は承認した値（`--approved-base`・`--approved-head`・`--approved-config`）から組んだ `BoundNow`。PR の今の値から組まない（決定 4 の「打ち直しで使う承認側の値」）
  - 事後条件: `outputs` には `base_drift`・`config_drift`・`approval_revoked`・`stale_base` のうち、違いか `unknown` の項目だけがある。`strict` でなければ `stale_base` を載せない
  - 副作用: `config_oid_at` の GraphQL 1 回、`strict` なら比較の GET 1 回。コメントは `seen` を使い、読み直さない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `merged_basis` | 適用前のコミットを求められない | 履歴の形が方式と合わない・読めない | `_history_page` が None、`GitHubError` | 既定値で続ける（`before` を None） | `config_drift`・`stale_base` が `unknown` | 打ち直すと判定し直す |
| `merged_basis` | マージ先かマージの時刻を読めない | 応答の欠落 | 値なし | 既定値で続ける | `base_drift` が `unknown`、時刻が要る `approval_revoked` が `unknown` になりうる | 同上 |
| `config_drift_at` | 設定を読めない | 通信 | `GitHubError` | 既定値で続ける | `config_drift: unknown` | 同上 |
| `stale_base_of` | 比較を読めない | 通信 | `GitHubError` | 既定値で続ける | `stale_base: unknown` | 同上 |
| `plain_warnings` | どれかを読めない | 上のどれか | 各関数 | 成功を失敗にしない（I3） | `ok` に `unknown` を載せる | 同上 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `merged_basis` | `merge`・`squash`・`rebase` の 1 コミットで、マージ先と時刻と適用前のコミットを 1 回の照会で返す | `rebase` の 101 コミットで 2 ページ | 履歴が線形でない → `before` が None |
| `config_drift` | キューの経路の既存のテスト（`test_ci_cli_queue_merged.py`）が通り、照会の回数が変わらない | — | — |
| `config_drift_at` | 同じ oid → `ok`、違う → `drift` | 承認した値が None → `unknown` | `before` が None・読めない → `unknown` |
| `stale_base_of` | 含む → `ok`、含まない → `true` | `identical` → `ok` | 読めない・`before` が None → `unknown` |
| `plain_warnings` | 違いが無ければ `outputs` が空 | `direct` では `stale_base` を載せない | 4 つそれぞれの違いで該当するキーだけが載る。読めなければ `unknown` |

## 通常のマージの記録と送る順序（`ci_plan.plain_merge`・`ci_queue_merged` の記録）

満たす決定: 決定 4、受け入れ条件 8、不変条件 I1

分け方の理由: 記録の書式と読み方は `ci_queue_merged` に、書く時点の組み立ては `ci_plan.plain_merge` に分ける。書式の関数は文字列とコメントの一覧だけを扱うので、GitHub の代役なしにテストできる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `PlainBinding` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `NamedTuple(approval: int, presentation: int, config: str, method: str, base: str, head: str)` | 記録と引数を照らす 6 つの値 |
| `PlainSend` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `NamedTuple(comment_id: int, created_at: Optional[str], binding: PlainBinding)` | 送信の記録 1 件 |
| `PlainCheck` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `NamedTuple(comment_id: int, binding: PlainBinding, merge_sha: str, outputs: dict[str, Any], revoked_by: tuple[int, ...], send_id: Optional[int])` | 突き合わせの記録 1 件 |
| `PlainRecords` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `NamedTuple(sends: tuple[PlainSend, ...], checks: tuple[PlainCheck, ...])` | PR の記録の一覧 |
| `render_send` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(b: PlainBinding) -> str` | 送信の記録（印 `ndf:merge-send`）の本文 |
| `render_check` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(b: PlainBinding, merge_sha: str, found: PlainFound, send_id: Optional[int]) -> str` | 突き合わせの記録（印 `ndf:merge-check`）の本文。違いが無ければ「違い無し」の行を書く |
| `plain_records` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(comments: Sequence[Authored], viewer: Viewer) -> PlainRecords` | 実行アカウントが書き、編集されていない記録だけを読む（前提 3） |
| `reusable_send` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(records: PlainRecords, b: PlainBinding) -> Optional[PlainSend]` | 同じ 6 つの値の送信の記録があれば返す（決定 4 の「送信の記録の使い回し」） |
| `pick_plain` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(records: PlainRecords, b: PlainBinding, merge_sha: str, merged_at: Optional[str]) -> PlainPick` | 決定 4 の「打ち直しの判定」の 1〜4 で記録を選ぶ |
| `plain_merge` | `plugins/ndf/src/ndf/ci_plan.py` | 新設 | `(args: argparse.Namespace, hub: GitHub, got: Any, rejudge: merge_rejudge.Rejudge, expect_head: str, plan: Plan) -> dict` | 送信の記録を照会の前に書くよう `MergeExpect` を組んで `hub.merge` を送り、成功したら突き合わせて突き合わせの記録を書き、結果を返す |

`PlainPick` は `NamedTuple(check: Optional[PlainCheck], send: Optional[PlainSend], anchor: int)` で、保存先は `plugins/ndf/src/ndf/ci_queue_merged.py` である。`check` があれば記録の値を返し、`send` だけなら判定し直し、どちらも無ければ突き合わせない。

- `plain_merge`
  - 事前条件: `plan.bound` が真。`args.presentation`・`args.approval`・`args.approved_config` がある（`method_check` が `bound=True` を返すのはこのときだけ）
  - 事後条件: マージが成功したら、`outputs` に違いの値を載せた `ok`。突き合わせの記録を書けなければ、`summary` にそのことを添えた同じ `ok`
  - 副作用: 実行アカウントとコメントを 1 回ずつ読む（記録の使い回しのため）。送信の記録 1 件（使い回せば 0 件）、マージの要求、突き合わせの記録 1 件を書く

`plain_merge` が送信の記録を `MergeExpect.record_send` のコールバックで渡す理由: 決定 4 は「送信の記録を書く → 送る直前の照会 → 通ったときだけマージの要求」の順序を求める。照会とマージの要求は `GitHub._merge_with` の中で続けて打つ。記録を書く時点もその中に置かないと、`_merge_with` が照会より前に行う確認（`preflight`・方式の選択）の前に書くことになる。その場合、その確認で止まると記録だけが残る。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `plain_merge` | 実行アカウントかコメントを読めない | 通信 | `GitHubError` | 止める（送らない） | `unknown` | 打ち直せる |
| `plain_merge` | 送信の記録を書けない | 通信・権限 | `record_send` の中の `GitHubError` | 止める（照会も要求も送らない） | `unknown` | 打ち直せる |
| `plain_merge` | 突き合わせの記録を書けない | 通信・権限 | `GitHubError` | 既定値で続ける | `ok` と `outputs` はそのまま。`summary` に記録を書けなかったことを添える | 打ち直しは「送信の記録だけ」の行で判定し直す |
| `plain_records` | 記録の本文が壊れている・編集されている | 人の編集 | 書式の読み取り・`edited` | 数えない | 無し | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `render_send`・`render_check`・`plain_records` | 書いた本文を読み直すと同じ値になる | 違いが無い `render_check` は「違い無し」を書き、読み直すと空の `outputs` | 別のアカウント・編集された記録・`ndf:release-approval` を含む本文は数えない |
| `reusable_send` | 同じ 6 つの値の記録を返す | 6 つのうち 1 つでも違えば None | — |
| `pick_plain` | マージのコミットが一致する突き合わせの記録を選ぶ | 送信の記録がマージと同じ秒だけ → `anchor` 0 で `send` を返す | マージより後の送信の記録しか無い → どちらも None。マージのコミットが違う突き合わせの記録は選ばない |
| `plain_merge` | 記録 → 照会 → 要求 → 突き合わせ → 記録の順に打つ | 3 回打ち直しても送信の記録は 1 件 | 記録を書けない → 要求を送らない。突き合わせの記録を書けない → `ok` に注意を添える |

## 打ち直しの突き合わせ（`ci_plan.reconcile_merged`）

満たす決定: 決定 4、受け入れ条件 8・9

分け方の理由: キューの記録を探す今の手順の後ろに、通常のマージの記録を探す手順を足す。コメントの一覧は今の `ci_queue.queue_records` が読んだものを使い、2 回読まない（決定 2 の読み取りの回数）。判定は `ci_queue_merged.plain_reconcile` に分け、`reconcile_merged` は経路の振り分けだけにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `reconcile_merged` | `plugins/ndf/src/ndf/ci_plan.py` | 変更 | 変えない | キューの追加の記録が無ければ、同じコメントの一覧から通常のマージの記録を探し、`plain_reconcile` へ渡す。どちらも無ければ None（今と同じ `ok`） |
| `_unreconciled` | `plugins/ndf/src/ndf/ci_plan.py` | 変更 | `(pull: Pull, strict: Optional[bool] = None) -> dict` | 読めなかったときの `ok` に `base_drift` も載せ、`strict` が真か None なら `stale_base` も載せる |
| `plain_reconcile` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(w: Any, pick: PlainPick, b: PlainBinding, strict: Optional[bool], merge_sha: str) -> dict` | 突き合わせの記録があればその値を、送信の記録だけなら判定し直した値を `outputs` に載せた `ok`（`metrics.merge: already`）を返す |

`_unreconciled` のシグネチャを変える理由: 決定 4 の表は、承認した設定が `strict` か読めないときだけ `stale_base` にも `unknown` を載せると定める。今の `_unreconciled` は PR しか受けず、`strict` かを知らない。

- `reconcile_merged`
  - 事後条件: 承認側の値は `--approved-base`・`--approved-head`・`--approved-config` から取る。`pull.base_ref`・`pull.head_sha` から組まない。今のキューの経路の `BoundNow` の組み立ては変えない
  - 副作用: 送信の記録だけのときに、承認した設定のファイル（`--approved-config` の oid の blob）を 1 回読み、`merge.method` が `strict` かを決める

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `reconcile_merged` | コメントか実行アカウントを読めない | 通信 | `GitHubError` | 既定値で続ける | `_unreconciled(pull, None)` の `ok`（4 つとも `unknown`） | 打ち直せる |
| `reconcile_merged` | 承認した設定を読めない | 通信・blob が無い | `GitHubError`・値なし | 既定値で続ける | `_unreconciled(pull, None)` の `ok` | 打ち直せる |
| `plain_reconcile` | 判定し直しで取り消しが見つからない | 却下のコメントが削除されたかもしれない | `revoked_before` が `no` | `unknown` にする（決定 4 の表） | `approval_revoked: unknown` | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `reconcile_merged` | 突き合わせの記録がある PR で初回と同じ `outputs` を返し、マージの要求を送らない | 1 回目が 405、2 回目でマージした PR で 2 回目の記録を選ぶ。承認したマージ先と実際が違う PR で `base_drift` | 記録が無い PR（規則の無い `strict` の早送り・画面のマージ）では今の `ok`。読めなければ `unknown` を載せた `ok` |
| `_unreconciled` | `strict` が偽なら `stale_base` を載せない | `strict` が None → `stale_base: unknown` | — |
| `plain_reconcile` | 記録の値をそのまま載せる。却下を後で編集・削除しても変わらない | 送信の記録だけ → 判定し直し、取り消しが無ければ `approval_revoked: unknown` | — |

## 結果の組み立て（`ci_cli._send_merge`・`_Reading`）

満たす決定: 決定 1・決定 2、受け入れ条件 1・7

分け方の理由: `_send_merge` は送り方で振り分けるだけにし、印のある送り方は `ci_plan.plain_merge` へ渡す。キューの経路（`ci_plan.queue_merge`）と同じ置き方である。`_Reading.merged` は変えない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_send_merge` | `plugins/ndf/src/ndf/ci_cli.py` | 変更 | 変えない | `plan.bound` なら `ci_plan.plain_merge` を返す。ほかは今と同じ |
| `_Reading.expect` | `plugins/ndf/src/ndf/ci_cli.py` | 変更 | 引数を足す: `guard: Optional[Guard] = None`、`record_send: Optional[Callable[[], Optional[MergeOutcome]]] = None` | 足した 2 つを `MergeExpect` へ渡す |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_send_merge` | 印のある送り方の失敗 | 上の各構成要素 | `ci_plan.plain_merge` | 呼び出し元へ返す | `plain_merge` の結果のまま | 各構成要素のとおり |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_send_merge` | `bound` の `Plan` で `plain_merge` を通り、`merge.commit` の方式でマージし終了コード 0。管理者の迂回を呼ばない（受け入れ条件 1） | 印の無い `Plan` は今の `hub.merge` の経路 | — |

## 手順書と確定仕様

満たす決定: 決定 1・決定 2、受け入れ条件 10

分け方の理由: 文書の変更は、コードの関数に下ろさない。書き換える内容は設計書の構成要素の表にある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/skills/release/references/release-workflow.md` | `direct` と保護のある `strict` を断ると書いた記述を消す。`outputs` に `base_drift`・`config_drift`・`approval_revoked`・`stale_base` が載ったら、値と意味を利用者へ知らせると定める |
| `docs/specifications/ndf-release-approval-from-settings.md` | 断ると書いた記述を、送る直前に防ぐ範囲（決定 6 の 5 つの条件と決定 5）と、マージの後に知らせる値へ書き換える |
| `docs/specifications/ndf-ci-merge-queue-self-check.md` | `config_drift`・`approval_revoked` を通常のマージでも使うことと、`config_drift_at` の共有を書く |

文言を固定するテストは書かず、レビューで読んで確かめる。
