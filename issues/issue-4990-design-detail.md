# 承認の後のマージ: 保護のある本番ブランチでも、承認を 1 回記録すれば NDF がマージするの詳細設計（#4990）

元の設計書: [issue-4990-design.md](./issue-4990-design.md)。

何を変えるか: 今の `ndf ci merge` は、会話で承認した後のマージを、`merge.method` が `direct` のときと保護のある `strict` のときに `refused` で止める。この変更では、その 2 つでも止めずに通常のマージの要求を送る。送る前に、PR へ送信の記録のコメントを書き、送る直前の照会で承認した条件と本番ブランチの保護（必須チェック・必須レビュー・PR の状態）を確かめる。マージの後には、マージ先・設定・承認・最新化を承認と突き合わせて結果 JSON の `outputs` に載せ、突き合わせの記録のコメントを書く。同じコマンドを打ち直したときは、その記録から初回の結果を返す。

この文書は、設計書の構成要素をファイルと関数の粒度へ下ろす。決定の中身と理由は設計書の「決定の記録」にあり、ここでは番号で指す。

この文書で使う語:

| 語 | 指すもの |
| --- | --- |
| フラグ | 送り方（`Plan`）が持つ「キューへ切り替えない」「マージの後に突き合わせる」の 2 つの真偽値。欄 `bound` が 2 つをまとめて表す。「フラグのある送り方」は、承認に結び付いた `direct` と保護のある `strict` の送り方をいう |
| マーカー | PR のコメントの種類を見分ける文字列（`ndf:merge-send`・`ndf:merge-check`・キューの記録の文字列） |
| 経路の証拠の送信の記録 | 同じ承認に結び付いた送信の記録（`ndf:merge-send`）のうち、作成の時刻がマージより後と確かめられるものを除いた記録。マージより前と確かめられる記録と、マージと同じ秒か時刻を読めない記録を含む。この PR を NDF が承認に結び付いた通常のマージで送ろうとした（その経路でマージされた可能性がある）ことの証拠に使う。選ぶのは `pick_send` で、規則は設計書の決定 4 の「打ち直しの判定」の 2〜4 |
| `anchor` | 承認の取り消しの判定（`revoked_before`）に渡すコメントの ID。この ID 以下のコメントを、時刻によらずマージの時点にあったとみなす。値は、マージより前と確かめられる送信の記録のうち最も新しいもののコメントの ID である。そうした記録が無く、マージと同じ秒か時刻を読めない記録しか無いときは 0 で、`revoked_before` は承認のコメントの ID 以下のコメントと、作成の時刻がマージより前のコメントだけをマージの時点にあったとみなす |
| 主体を確定した突き合わせの記録 | 突き合わせの記録（`ndf:merge-check`）のうち、自分のマージの要求でマージしたと確かめた実行が書いた記録（`PlainCheck.attributed` が真）。主体を確定しない突き合わせの記録（`attributed` が偽）は、5xx の後にマージ済みを見つけた実行が書く |
| 入れ方 | 設定の `merge.method`（`direct`・`strict`・`merge-queue`）。`Plan.method` に入る値 |
| 方式 | 設定の `merge.commit`（`merge`・`squash`・`rebase`）。`--method`・`PlainBinding.method`・`Guard.commit` と、「送る方式」「記録の方式」に入る値 |
| 書き込みの順番 | 同じマシン（同じ OS のユーザー）の NDF が GitHub へ送る書き込みを、間隔を空けて 1 つずつ通す仕組み（`adapters/write_gate.py` の throttler）。順番を取った後・要求を送る直前に確かめを挟める（`github_queue.send_guarded`）。別のマシンの書き込みは止めない |

## モジュールマップ

この設計では、新しいファイルを作らず、既存の 7 つのモジュールに関数を足すか、型の欄を足す。触るファイルと依存の向きは次のとおりである（`*` は関数を新設するファイル）。

```text
plugins/ndf/src/ndf/
├── ci_cli.py                 # _send_merge・_Reading.expect を変える
├── ci_plan.py *              # method_check・reconcile_merged を変え、plain_merge を足す
├── ci_queue_merged.py *      # 記録の読み書きと通常のマージの突き合わせを足す
├── domains/release/
│   └── merge_rejudge.py       # Rejudge.reading を足す（承認の再検査を送り直さない接続で読む）
└── adapters/
    ├── github.py *           # _merge_with を変え、保護つきの照会の読み取りを足す
    ├── github_merge.py *     # 保護の判定（純粋な関数）と照会の文を足す
    └── github_queue.py *     # 適用前のコミットと PR の事実を 1 回で読む関数を足す
```

この設計の関数が使う依存の向きは次の 2 本で、どちらも今のコードに既にある（この設計で新しい依存は足さない）。`ci_cli` → `ci_plan` → `ci_queue_merged` → `adapters.github_queue` と、`ci_plan` → `adapters.github` → `adapters.github_merge` である。この設計が `github_merge` に足す関数は、応答の dict を受けて判定するだけで、ほかのモジュールを呼ばない（`github_merge` 自体は今も `git`・`github_pulls`・`github_rules` を読み込んでいる）。逆向きの依存は足さないので、循環は無い。

分け方の理由:

- 保護の判定（決定 6）は、GraphQL の応答を受けて分類を返す純粋な関数として `github_merge.py` に置く。`github_merge.verify` と `refusal_kind` が既にここにあり、同じ照会の応答を同じ場所で照合できる。GitHub の代役を使わずに、表の組み合わせを単体テストで網羅できる
- 照会を打つ処理（ページ送りを含む）は `github.py` の `GitHub` に置く。今の `_verify_read` と同じ場所で、送る直前の照会とマージの要求の間に書き込みを挟まない順序（決定 4）を 1 つのメソッドの中で守れる
- 通常のマージの記録（`ndf:merge-send`・`ndf:merge-check`）と突き合わせは `ci_queue_merged.py` に置く。キューの突き合わせの `config_drift`・`revoked_before` を共有するためである（決定 2）。キューの記録は `core/merge_approval.py` にあるが、新しい記録の読み手は通常のマージの突き合わせだけなので、読み手の近くに置く。キューの記録の読み手（`queue_records_of`）は、コメントのマーカーの文字列が違うので、新しい記録を数えない
- 送る順序（記録 → 照会 → 要求 → 突き合わせ → 記録）の組み立ては `ci_plan.plain_merge` に置く。キューの経路の `ci_plan.queue_merge` と同じ置き方にそろえる
- 適用前のコミットと、マージの後の PR の事実（マージ先・マージの時刻）を 1 回の照会で読むため（決定 2 の読み取りの回数の表）、`github_queue.py` の履歴の照会に PR の項目を足す。設計書の「設計の結果」の触るファイルに、このファイルを足した

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/ci_plan.py` | 変更 | 送り方を決め、承認に結び付いた通常のマージの順序を組む | `ci_queue_merged`・`adapters.github`・`core.merge_method` | `ci_plan`、`Plan` | `Plan`（変更）、`method_check`（変更）、`plain_merge`（新設）、`reconcile_merged`（変更）、`UNENFORCEABLE`（削除）。`_unreconciled` は変えない |
| `plugins/ndf/src/ndf/ci_cli.py` | 変更 | `ndf ci merge` の結果を組み立てる | `ci_plan` | `ci_cli`、`_Reading` | `_send_merge`（変更）、`_approval_of`（変更）、`_Reading`（欄 `seen` を足す）、`_Reading.expect`（変更） |
| `plugins/ndf/src/ndf/ci_queue_merged.py` | 変更 | マージの後の突き合わせと、通常のマージの記録を持つ | `adapters.github_queue`・`core.merge_approval`・`core.release_approval` | `ci_queue_merged` | `PlainBinding`・`PlainSend`・`PlainCheck`・`PlainRecords`（新設）、`render_send`・`render_check`・`plain_records`・`reusable_send`・`pick_check`・`pick_send`・`later_confirmed`・`attributed_check`・`config_drift_at`・`stale_base_of`・`rejection_ids`・`plain_warnings`・`plain_result`・`plain_reconcile`・`plain_unreconciled`（新設）、`config_drift`（変更） |
| `plugins/ndf/src/ndf/adapters/github.py` | 変更 | 送る直前の照会とマージの要求を打つ | `adapters.github_merge`・`adapters.github_queue` | `GitHub` | `_merge_with`（変更）、`_rule_view`・`_guarded_read`・`_guarded_check`・`_guarded_refusal`・`_queue_refusal`（新設） |
| `plugins/ndf/src/ndf/adapters/github_merge.py` | 変更 | 送る直前の照会の文と、承認・保護の判定を持つ | 無し | `github_merge`、`MergeExpect`、`MergeRoute` | `Guard`・`Pin`・`RequiredCheck`・`Required`・`CheckResult`（新設）、`guarded_verify_query`・`pin_of`・`required_of`・`flagged_required`・`required_targets`・`chosen_results`・`evaluated_results`・`check_verdict`・`review_verdict`・`state_verdict`・`RuleView`（新設）、`classic_hidden`・`requires_up_to_date`・`protection_stop`・`STRICT_GUIDE`（新設）、`MergeExpect`・`MergeRoute`・`MergeOutcome`（変更） |
| `plugins/ndf/src/ndf/domains/release/merge_rejudge.py` | 変更 | 送る直前の承認の再検査 | `adapters.github` | `Rejudge` | `Rejudge.reading`（新設） |
| `plugins/ndf/src/ndf/adapters/github_queue.py` | 変更 | 適用前のコミットを求め、送る直前の確かめを書き込みの順番の中で打つ | `adapters.github`（Protocol） | `github_queue` | `MergedBasis`（新設）、`merged_basis`（新設）、`pre_merge_commit`（変更。中身を `merged_basis` へ移す）、`send_guarded`（変更。確かめの関数を受け取れるようにする） |
| `plugins/ndf/tests/adapters/test_ci_cli_target.py` | 変更 | 承認に結び付いた `direct`・保護のある `strict` の送り方と止まり方を縛る | — | — | — |
| `plugins/ndf/tests/adapters/test_ci_cli_queue_merged.py` | 変更 | マージの後の突き合わせと打ち直しを縛る | — | — | — |
| `plugins/ndf/tests/adapters/test_github_merge.py` | 変更 | 保護の判定の純粋な関数を縛る | — | — | — |
| `plugins/ndf/skills/release/references/release-workflow.md` | 変更 | 断ると書いた記述を消し、新しい `outputs` の値を受けたら利用者へ知らせると定める | — | — | — |
| `docs/specifications/ndf-release-approval-from-settings.md`・`docs/specifications/ndf-ci-merge-queue-self-check.md` | 変更 | 断ると書いた記述を、送信前に確認する条件・事前には防げない変更・マージの後に知らせる内容へ書き換える | — | — | — |

## 送り方の決定（`ci_plan.method_check`）

満たす決定: 決定 1・決定 3・決定 5、受け入れ条件 1・2・3・6・9

分け方の理由: フラグは新しい送り方の種類を作らず、今の `Plan` に欄を足して持たせる。`_send_merge` の分岐（キュー・fast-forward・通常のマージ）を 1 つ増やすだけで済み、フラグの無い送り方は欄の既定値で今の経路を通る（決定 3）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Plan` | `plugins/ndf/src/ndf/ci_plan.py` | 変更 | 欄を足す: `bound: bool = False`、`method: str = ""`、`base_tip: str = ""` | `bound` が真なら「キューへ切り替えない」「マージの後に突き合わせる」の 2 つのフラグを同時に表す。`method` は設定の `merge.method`（`direct`・`strict`）、`base_tip` は `strict` で最新化を確かめた本番ブランチの先頭 |
| `method_check` | `plugins/ndf/src/ndf/ci_plan.py` | 変更 | 変えない: `(args, hub, pull, pair) -> tuple[Plan, Optional[dict]]` | 承認の値つきの `direct` と規則のある `strict` を断らず、`rule_refusal` を通した後に `Plan(bound=True, ...)` を返す。`--approved-config` だけの呼び出しと、設定の方式と違う必須の `--method` は止める。承認の値つきの `direct` で、規則が最新化を求める（`MethodFacts.up_to_date` が真）ときも止める（設計書の決定 6 の「最新化を求める規則と `direct`」）。承認の値の無い呼び出しの `rule_refusal` は変えない |
| `UNENFORCEABLE` | `plugins/ndf/src/ndf/ci_plan.py` | 削除 | — | 使う箇所が無くなるので消す |

この節の「承認の値つき」は、`--presentation`・`--approval`・`--approved-config` の 3 つがそろった呼び出しをいう。今の `method_check` は `--approved-config` の有無だけで分けているが、新しい経路はこの分け方を引き継がない。`--approved-config` だけの呼び出しは、`bound_check` が設定の一致だけを照合し、承認のコメントを照合しないためである（`bound_of` は `--approval` が無いと None を返す）。3 つがそろえば、`method_check` より前に `_approval_of` の `bound_check` が承認を照合し終えている。そのため `method_check` は 3 つがそろったことだけを確かめれば、有効な承認を確かめた呼び出しだけを新しい経路へ進められる。

`Plan` の 2 つのフラグを 1 つの欄 `bound` にまとめた理由: 設計書は 2 つのフラグを挙げる。どちらも「承認に結び付いた `direct` と保護のある `strict`」のときだけ真になり、片方だけが真になる送り方が無い。欄を分けると、片方だけを立てた組み合わせをテストで扱う必要が生じる。

- `method_check`
  - 事後条件: 承認の値つきの本番宛ての `direct` か規則のある `strict` で、`rule_refusal` が None なら、次の値を返す。`Plan(bound=True, branch=pull.base_ref, commit=strategy.merge_commit, method=strategy.merge_method, base_tip=<strict なら compare_tip の tip、direct なら空>)`。承認の値の無い呼び出し・`merge-queue`・規則の無い `strict` の返り値は今と同じ
  - 事後条件: `Plan(bound=True)` の `commit` は、この後に送る方式そのものである。`--require-method` の `--method` が `commit` と違えば、`Plan(bound=True)` を返さずに `refused` を返す（送信の記録を書く前に止める。`_fast_forward_plan` と同じ照合の仕方）。`--require-method` の無い `--method` は使わない
  - 副作用: `strict` では今と同じ比較の GET 1 回（`hub.compare_tip`）。回数は変わらない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `method_check` | 承認の値つきの `direct` なのに規則が最新化を求める | `MethodFacts.up_to_date` が真 | 専用の分岐（`rule_refusal` の後に照合する） | 止める | `refused`。理由の文は `STRICT_GUIDE`（送る直前の `protection_stop` と同じ文） | 後始末は無い。`merge.method` を `strict` に直して打ち直せる |
| `method_check` | 規則と設定が食い違う | `direct` なのに merge queue がある、`strict` なのに最新化を求めない、head が最新を含まない | `merge_method.rule_refusal` | 止める | `refused`（食い違いの理由の文。承認の値の無い呼び出しと同じ文）、終了コードは今の `refused` と同じ | 後始末は無い。設定か PR を直して打ち直せる |
| `method_check` | 規則か設定を読めない | 権限・通信 | `hub.method_rules` が None、`_strategy_of` が None | 止める（今と同じ） | `refused` | 打ち直せる |
| `method_check` | `--approved-config` だけを受けた | `--presentation` か `--approval` が無い | 3 つの値の有無 | 止める。新しい経路へ進めない | `refused`。理由の文は `_queue_plan` と同じ「承認に結び付けるには `--presentation` と `--approval` も要る」 | 後始末は無い。3 つの値をそろえて打ち直せる |
| `method_check` | 必須の方式が設定と違う | `--require-method` の `--method` が `merge.commit` と違う | `args.method` と `strategy.merge_commit` の比較 | 止める。送信の記録も書かない | `refused`（指定した方式と設定の方式） | 設定の方式で打ち直せる |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `method_check` | 承認の値なし（`--approved-config` も無い） | 今と同じ（変えない） |
| `method_check` | `--approved-config` だけ・`merge-queue` | `_queue_plan` の `refused`（変えない） |
| `method_check` | `--approved-config` だけ・`strict`・規則なし | `_fast_forward_plan`（変えない） |
| `method_check` | `--approved-config` だけ・`direct` か規則のある `strict` | `refused`（3 つの値が必要である。今も `refused` なので、止まることは変わらず理由の文だけが変わる） |
| `method_check` | 承認の値つき・`merge-queue` | `_queue_plan`（変えない） |
| `method_check` | 承認の値つき・`direct`・`MethodFacts.up_to_date` が真 | `refused`（理由の文は `STRICT_GUIDE`） |
| `method_check` | 承認の値つき・`direct`・`rule_refusal` が None・最新化を求めない・必須の方式が設定と同じか指定なし | `Plan(bound=True, method="direct")` |
| `method_check` | 承認の値つき・`strict`・規則なし | `_fast_forward_plan`（変えない） |
| `method_check` | 承認の値つき・`strict`・規則あり・`rule_refusal` が None・必須の方式が設定と同じか指定なし | `Plan(bound=True, method="strict", base_tip=tip)` |
| `method_check` | 承認の値つき・`direct` か `strict`・`rule_refusal` が理由を返す | `refused`（食い違いの理由） |
| `method_check` | 承認の値つき・`direct` か規則のある `strict`・必須の `--method` が `merge.commit` と違う | `refused`（指定した方式と設定の方式） |

`direct` では規則の照合のために `hub.method_rules` を読む。今の `direct` の断りは規則を読む前に返していたが、受け入れ条件 6 の「`direct` なのに merge queue がある」を照合するには規則が必要である。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `method_check` | 承認の値つきの `direct`（規則なし・従来の保護だけ・ルールセットだけ）と規則のある `strict` で `bound=True` の `Plan` が返り、`strict` では `base_tip` が `compare_tip` の値。`commit` が設定の `merge.commit` | 承認の値の無い `direct`・`strict`、`merge-queue`、規則の無い `strict` の返り値が今と同じ（受け入れ条件 9）。`--approved-config` だけの規則の無い `strict` は今と同じ fast-forward | `direct` で merge queue がある、`strict` で最新化を求めない、head が最新を含まない、規則を読めない、で `refused`。`--approved-config` だけの `direct` と規則のある `strict` で `refused`、マージの要求も送信の記録も無い。必須の `--method` が設定の方式と違えば `refused`、送信の記録も無い |

## マージの送信（`GitHub.merge` と `github_merge`）

満たす決定: 決定 3・決定 4・決定 5・決定 6、受け入れ条件 4・5・6・11、不変条件 I1・I2

分け方の理由: 判定（決定 6 の条件 1・3・4・5 と決定 5 の本番の先頭）は `github_merge` の純粋な関数に分け、`GitHub` は照会を打って応答を渡すだけにする。照会の文は「キューへ切り替えない」フラグのある送り方だけが使う別の関数（`guarded_verify_query`）にし、今の `verify_query` には手を入れない。フラグの無い送り方の照会が変わらないことを、関数が別であることで保つ（受け入れ条件 9）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Guard` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `NamedTuple(commit: str, strict: bool, base_tip: str)` | 保護の判定に使う承認側の値（承認した方式・`strict` か・最新化を確かめた本番の先頭）。`commit` は実際に送る方式でもある |
| `RuleView` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `NamedTuple(rules: tuple[dict, ...], branch: dict)` | 試行ごとに書き込みの順番を取った後に REST で読んだ、ブランチに適用される規則の一覧（`rules/branches/<branch>`。規則ごとの `type`・`parameters`・適用元をそのまま持つ）と、ブランチの GET の応答（`branches/<branch>`）。照会したアカウントによって返す値を変えないと GitHub の文書が定める読み取りである（設計書の STD10） |
| `classic_hidden` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(view: RuleView, repo: dict) -> Optional[str]` | 従来の保護を照会で読めていないと見なす理由の文を返す（無ければ None）。`view.branch` の `protection.enabled` が真なのに照会の `branchProtectionRule` が値なし。`protection.required_status_checks` の必須チェック（`contexts` と `checks` の `context`）のどれかが `branchProtectionRule` の必須チェックに無い。`checks` の `app_id` が送り手を指定している（値がある）のに、照会の同じ名前の必須チェックの `app { databaseId }` が値なしか違う値。照会のまま送り手を問わない必須チェックとして判定すると、別の App が報告した同じ名前の合格で通ってしまうためである。`protected` が真なのに、`protection.enabled` が真でなく `view.rules` も空。ルールセットの規則は `view.rules` を正本にするので、ここでは照合しない |
| `MergeExpect` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 変更 | 欄を足す: `guard: Optional[Guard] = None`、`record_send: Optional[Callable[[], Optional[MergeOutcome]]] = None` | `guard` があれば保護つきの照会で照合し、405 でキューへ切り替えない。`record_send` は送る直前の照会の前に 1 回呼ぶ |
| `MergeRoute` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 変更 | 欄を足す: `no_queue: bool = False` | 真なら 405 を受けてもキューへ入れない |
| `MergeOutcome` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 変更 | 欄を足す: `already: str = ""` | 空でなければ、この実行の要求がマージしたと決められないマージ済みで、値はマージ済みを見つけた経路を表す（`ALREADY_IN_TURN`・`ALREADY_SETTLED`・`ALREADY_REJECTED`） |
| `Rejudge.reading` | `plugins/ndf/src/ndf/domains/release/merge_rejudge.py` | 新設 | `(reader: GitHub) -> Rejudge` | 読み取りに使う接続だけを `reader` に差し替えた写し。書き込みの順番の中の承認の再検査を、再試行しない接続で読むために使う |
| `guarded_verify_query` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(body: str = "", after: PageCursors = PageCursors()) -> str` | `verify_query` の項目に、従来の保護の細目（`branchProtectionRule`）・チェックの結果（check suite の `workflowRun.event` を含む）・レビュー・`isDraft`・`mergeStateStatus`・本番の先頭・テストマージコミット・`updatedAt`・`merged`・`mergeCommit { oid }` を並べた照会の文 |
| `Pin` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `NamedTuple(head: str, base: str, base_tip: str, test_merge: str, updated_at: str)` | ページの間で変わっていないかを照合する 5 つの値（決定 6 の「ページを足すときの結び付け」） |
| `pin_of` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(repo: dict) -> Optional[Pin]` | 応答から `Pin` を読む。`head`・`base`・`base_tip`・`updated_at` のどれかが欠ければ None。テストマージコミット（`potentialMergeCommit`）が値なしなら `test_merge` を空にして返す。GitHub はマージされていない PR でも、計算中・下書き・競合のときにテストマージコミットを返さないことがあるためである（[GitHub GraphQL の PullRequest](https://docs.github.com/en/graphql/reference/pulls#pullrequest)）。空の `test_merge` は、ページの間の照合でも空どうしで一致とみなす |
| `RequiredCheck` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `NamedTuple(context: str, app_id: Optional[int])` | 必須チェック 1 つ（名前と送り手の App） |
| `Required` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `NamedTuple(checks: tuple[RequiredCheck, ...], approvals: Optional[int], fine: tuple[str, ...], linear: bool, methods: Optional[tuple[str, ...]], unverifiable: tuple[str, ...])` | 読み直した規則を、NDF が照合する形へまとめたもの。`checks` は規則に載る必須チェックだけで、GitHub が PR ごとに必須と返すチェックは含まない（`required_targets` で足す） |
| `required_of` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(view: RuleView, repo: dict) -> Optional[Required]` | ルールセットの規則（REST の一覧 `view.rules`。種類は REST の表記 `required_status_checks` などのまま扱う）と従来の保護（照会の `Ref.branchProtectionRule` と、ブランチの GET の `view.branch.protection` が返した細目を項目ごとに厳しい方へ重ねたもの。承認の数は大きい方、真偽の条件はどちらかが真なら真、必須チェックは両方の名前を合わせる。GET が返さない項目は照会の値だけを使う）を、決定 6 の「規則の種類による扱い」の表で分ける。同じ種類の規則が適用元ごとに複数あれば、必須チェックはすべて足し、承認の数は最大、細かいレビューの条件はどれかが真なら真、方式は `ruleset_merge_methods` と同じくどの規則も許すものだけにする。読めなければ None |
| `CheckResult` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `NamedTuple(name: str, kind: str, app_id: Optional[int], state: str, at: Optional[float], required: bool)` | 評価に使う結果 1 つ。`kind` は `check_run` か `status`。`required` は、その結果に GitHub が返した `isRequired(pullRequestNumber:)` の値 |
| `flagged_required` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(commit: dict) -> frozenset[str]` | 1 つのコミットのすべての結果（選び方で残す前）から、`isRequired` が真の結果の名前を集める |
| `required_targets` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(req: Required, flagged: frozenset[str]) -> tuple[RequiredCheck, ...]` | 決定 6 の条件 1 の判定対象。規則の必須チェック（`req.checks`）に、`flagged` のうち規則に同じ名前が無いものを `RequiredCheck(name, None)` として足す |
| `chosen_results` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(commit: dict) -> list[CheckResult]` | 1 つのコミットの結果から、決定 6 の「評価する結果の選び方」の 1〜5 で評価する結果だけを残す。起動イベントが適格でない GitHub Actions の結果（2）は残さない。外部の App の結果は check suite で絞らず、App と名前の組ごとに最新の `CheckRun` を残す（3）。残した結果の `required` は応答の値のまま持つ |
| `evaluated_results` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(merge: Sequence[CheckResult], merge_has_any: bool, head: Sequence[CheckResult]) -> Sequence[CheckResult]` | 決定 6 の「結果を読むコミット」。テストマージコミットに結果が 1 つでもあれば（`merge_has_any`。選び方で残す前のすべての結果で数える）テストマージコミットの結果を、無ければ head の結果を返す。PR につき 1 回呼び、すべての必須チェックに同じ一覧を使う |
| `check_verdict` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(req: RequiredCheck, results: Sequence[CheckResult], now: float) -> Optional[tuple[str, str]]` | 必須チェック 1 つの合否。`results` は `evaluated_results` が返した 1 つのコミットの結果。合格なら None、不合格なら `(拒否の分類, 理由の文)` |
| `review_verdict` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(req: Required, reviews: Sequence[dict], decision: Optional[str]) -> Optional[tuple[str, str]]` | 決定 6 の条件 3 の判定 |
| `state_verdict` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(is_draft: Optional[bool], merge_state: Optional[str]) -> Optional[tuple[str, str]]` | 決定 6 の条件 4 の判定 |
| `requires_up_to_date` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(view: RuleView, repo: dict) -> bool` | 読み直した規則が最新化を求めるか。ルールセットの `required_status_checks` の `parameters.strict_required_status_checks_policy`、ブランチの GET の `protection.required_status_checks.strict`、照会の `branchProtectionRule.requiresStrictStatusChecks` のどれかが真なら真。`protection_stop` が条件 5 で、`guard.strict` が偽（`direct`）なのに真なら、`STRICT_GUIDE` を理由の文にした `refused` で止める |
| `protection_stop` | `plugins/ndf/src/ndf/adapters/github_merge.py` | 新設 | `(number: int, repo: dict, view: RuleView, guard: Guard, now: float) -> Optional[MergeOutcome]` | 決定 5 の本番の先頭、従来の保護の読み漏れ（`classic_hidden`）、決定 6 の条件 5 → 1 → 3 → 4 の順に照合し、最初に止まった条件の結果を返す。すべて通れば None。条件 1 は `required_targets` が返す判定対象のすべてを `check_verdict` で照合する |
| `GitHub._merge_with` | `plugins/ndf/src/ndf/adapters/github.py` | 変更 | 変えない | `expect.guard` があれば、方式を `guard.commit` に決め、`record_send` を 1 回呼んでから、`github_queue.send_guarded` で送る。書き込みの順番を取った後の確かめ（`_guarded_check`）が `_guarded_read` → `verify` → `protection_stop` を照合し、通ったときだけ同じ順番の中でマージの要求を 1 回打つ。要求が断られたら（405・409）、`_guarded_refusal` の結果を返す。キューへは入れない |
| `GitHub._guarded_read` | `plugins/ndf/src/ndf/adapters/github.py` | 新設 | `(reader: GitHub, number: int, variables: dict[str, Any], expect: MergeExpect) -> tuple[dict[str, Any], int] \| MergeOutcome` | 送り直さない接続 `reader` で保護つきの照会を打つ。最初の応答で PR がマージ済みなら、`Pin` を作らずページも読まずに、マージ済みの判定の結果（下の表）を返す。マージされていなければ、後続のページを先頭の `Pin` に固定して読み、最後のページで `Pin` を照合する。応答をまとめた dict と並べたバージョンの件数を返し、ページの間で動いたら `TARGET_MOVED` の結果を返す。規則（`Ref.rules`）は読まない |
| `GitHub._guarded_check` | `plugins/ndf/src/ndf/adapters/github.py` | 新設 | `(number: int, variables: dict[str, Any], expect: MergeExpect) -> Callable[[GitHub], Callable[[], None]]` | `send_guarded` が試行ごとに呼ぶ確かめを作る。`check(reader)` が返す関数は順番を取った後に呼ばれ、手順は下の「確かめの順序」のとおり（`_rule_view` もこの中で読む）。止める結果かマージ済みの結果なら `github_merge.NotSent`、読めなければ `github_queue.GuardUnread` を投げる |
| `GitHub._guarded_refusal` | `plugins/ndf/src/ndf/adapters/github.py` | 新設 | `(number: int, pull: Pull, exc: GitHubError, expect: MergeExpect, expect_head: str) -> MergeOutcome` | 要求が断られた（405・409）フラグのある送り方で、順番の外で PR を 1 回だけ読み（`self.pull(number)`）、その応答 `after` で次の順に決める。承認したマージ先と head でマージ済みなら `MergeOutcome(merged=True, already=ALREADY_REJECTED, merge_sha=after.merge_sha)`。別のマージ先か別の head でマージ済みなら `refused`（`github_merge.preflight` の文）。マージされていない 405 は `_queue_refusal(pull, after, exc)`。マージされていない 409 などは、今の拒否の分類と同じく `refusal_kind(after, pull.head_sha)` と `behind` を返す。拒否 1 件で PR を読むのは 1 回で、今の拒否の分類（`self.pull(number)` を 1 回）と同じ回数である |
| `GitHub._queue_refusal` | `plugins/ndf/src/ndf/adapters/github.py` | 新設 | `(pull: Pull, after: Pull, exc: GitHubError) -> MergeOutcome` | 405 を受けたフラグのある送り方で、キューの状態を 1 回読み、キューが有効なら案内つきの `refused`、それ以外は `_guarded_refusal` が読んだ `after` で今の拒否の分類を返す。PR を読み直さない |
| `GitHub._rule_view` | `plugins/ndf/src/ndf/adapters/github.py` | 新設 | `(reader: GitHub, branch: str) -> RuleView` | 書き込みの順番を取った後、照会の最初の応答で PR がマージされていないと確かめてから、送り直さない接続で、ブランチに適用される規則の一覧（既存の `branch_rules` と同じ読み方。100 件ごとに 1 ページ）とブランチの GET を 1 回ずつ読む。順番の待ちの間に足された規則を見るためである。2 つは互いに依らないので、`ThreadPoolExecutor` の 2 本で並行に読み（前例は `record_unversioned._pool`）、両方が返ってから `RuleView` を作る。規則の一覧のページは 1 本の中で順に読む。片方が失敗しても、もう片方の終わりを待ってから扱いを決める。届かない・5xx は `GuardUnread`（順番を放してから取り直す）、上限のページを超えた・権限で読めないは `NotSent` の `unknown`。両方が失敗したときは `NotSent` を先にする（取り直しても直らないため） |
| `GitHub.merge` | `plugins/ndf/src/ndf/adapters/github.py` | 変更 | 変えない | `expect.guard` があれば `MergeRoute(no_queue=True)` で組む |
| `github_queue.send_guarded` | `plugins/ndf/src/ndf/adapters/github_queue.py` | 変更 | 引数を足す: `check: Optional[Callable[[GitHub], Callable[[], None]]] = None` | `check` があれば、試行ごとに今の `send_guard` の代わりに `check(reader)` を `sending_once` の `before_send` に渡す。無ければ今と同じ |

読むコミットを `check_verdict` の外の `evaluated_results` で PR につき 1 回だけ選ぶ理由: 決定 6 の「結果を読むコミット」は、必須チェックごとでなく PR の単位で、テストマージコミットか head のどちらか 1 つを選ぶ。必須チェックごとに選ぶと、テストマージコミットに名前の無い必須チェックを head の結果で補ってしまい、GitHub が通さない PR を送る。2 つのコミットの結果を混ぜた一覧も作らない。混ぜると、選び方の 1〜5 がコミットをまたいで働いてしまう。

`protection_stop` が条件 5 を先に照合する理由: 条件 5 は打ち直しても進まない `refused` である。条件 1 の `not_ci` を先に返すと、利用者は待って打ち直し、その後に `refused` を受ける。

条件 1 の判定対象は、規則に載る必須チェックと、GitHub が当該 PR で必須と返したチェック（`isRequired(pullRequestNumber:)` が真）の和である。規則だけを評価すると、GitHub が当該 PR で必須と返した失敗チェックを見落とし、保護を迂回できる実行アカウントで本番へマージしてしまう。データは次の順に流す。

1. `guarded_verify_query` は、テストマージコミットと head の check run とコミットステータスのそれぞれに `isRequired(pullRequestNumber: $number)` を並べる
2. `flagged_required` は、2 つのコミットのすべての結果から、選び方で残す前に `isRequired` が真の名前を集める。古い check suite の結果だけが `isRequired` を持っていても、名前を判定対象から失わない
3. `required_targets` は、規則の必須チェックに、集めた名前のうち規則に無いものを送り手を問わない必須チェックとして足す
4. `protection_stop` は、`evaluated_results` で読むコミットを 1 回だけ選び、判定対象のすべてを `check_verdict` で照合する。結果は、選んだコミットについて `chosen_results` で選んだ最新のものを使う

送る方式は `guard.commit` に固定する。今の `GitHub.merge` は、方式を省くと許可された方式の一覧から選ぶ。そのため、承認した設定の方式で保護を照合しながら、別の方式でマージできてしまう。フラグのある送り方では次のように決める。

- `plain_merge` は `method=plan.commit`、`require_method=True` で `hub.merge` を呼び、`Guard.commit` にも同じ `plan.commit` を入れる
- `_merge_with` は、受けた `method` が `guard.commit` と違えば、記録を書く前に `method_refusal` で止める。許可された方式の一覧に `guard.commit` が無いときも同じく止める
- 保護の判定（直線の履歴・`PULL_REQUEST` の `allowedMergeMethods`）、送信の記録の `PlainBinding.method`、マージの要求の方式は、すべてこの `chosen`（＝`guard.commit`）を使う

この設計では、フラグのある送り方の送信の直前の確かめを、書き込みの順番を取った後に打つと決める。最後の照会の後に `route.send` を呼ぶ順番だけでは、実際に送る直前の確かめにならない。今の REST の接続は GitHub クライアントの再試行を使い、`RetryWithin` は 5xx の再試行を残している。そのため、5xx の後に承認が取り消されても、確かめ直さないマージの要求が送り直される。フラグのある送り方では、既存の `github_queue.send_guarded` を使い、次の契約にする。

- マージの要求は `sending_once` の接続で打ち、クライアントの再試行を使わない
- 確かめ（`_guarded_check`）は、書き込みの順番を取った後・送る直前に、試行ごとに打つ。送り直すときは、確かめも先頭のページからやり直す
- 結果の分からない失敗（`unsure_failure`。5xx・届かない）の後は、順番の外で PR を読む。`send_guarded` の `settled` には既存の `github_queue.merged_onto(hub, number, expect.base, expect_head)` を包んだ関数を渡す。マージ先と head が承認したもの（`expect.base`・`expect_head`）と違えば、`NotSent` の `refused` で止める。結果が分からない間に、別の実行が別の head か別のマージ先でマージしたものを、利用者が承認した操作の成功として返さないためである。マージされていなければ、確かめから送り直す（`SEND_TRIES` 回まで）
- マージ先と head が同じでマージ済みでも、この要求がマージしたとは決めない。`merged_onto` はマージした主体を照合しないので、同じ間に別の実行か画面の操作が同じ head をマージした場合と区別できない。そこで、この場合は `MergeOutcome(merged=True, already=ALREADY_SETTLED, merge_sha=<merged_onto が返したマージのコミット>)` を返す。順番の中でマージ済みを見つけたときと同じく `merge_sha` を必ず入れる。省くと `pick_check` がマージのコミットで既存の突き合わせの記録を選べない。その後の扱いは、下の「`already` になった経路」の表のとおり
- 順番の中の承認の再検査も、送り直さない接続で読む。`verify` は `Rejudge` を通り、承認のコメント一覧を読み直す（`Rejudge._stale_stop`）。この読み取りを省くと、初回の承認検査の後に取り消された承認でマージしてしまうので、試行ごとに必ず読む。`_guarded_check` は `rejudge.reading(reader)`（読み取りに使う接続だけを `reader` に差し替えた写し。新設）で照合する。読めない不達・5xx は `GuardUnread` にし、順番を放してから取り直す
- 確かめの照会が読めない不達・5xx は、順番を放してから取り直す（`GuardUnread`）。上限とほかの失敗は送り直さずに返す
- 代償: 確かめの照会（GraphQL 1 回＋ページ）と承認の再検査の間、同じマシンのほかの書き込みが待つ。規則の一覧とブランチの GET（REST 2 回）も順番の中で読むので、この待ちに入る。2 回は並行で読むので、延びるのは遅い方の 1 回分（規則の一覧がページを送るときはそのページの合計）である。同時に打つのは 2 件で、GitHub の二次的な上限（同時に 100 件まで）に収まる。順番の待ちの間に足された規則を見るためで、理由は設計書の決定 6 の「規則の読み方と読む時点」にある。今の `send_guard` は PR を 1 回読むだけなので、待つ時間が延びる

`_guarded_check` は、今の `send_guard` が照合していたマージ済みの判定を引き継ぎ、マージ済みかを最初に確かめる。同じマシンで同じ承認を並行して打った実行のうち、後から順番を取った実行は、ここでマージ済みを見て送らない。書き込みの順番は別のマシンの書き込みを止めないので、別のマシンの実行どうしはここで防げず、後に届いた要求を GitHub が断った後に `_guarded_refusal` がマージ済みを見つける。並行実行の契約（「並行と排他」）はこの 2 つの判定に頼る。確かめの順序は次のとおりである。

1. 保護つきの照会の最初の応答を読む
2. 最初の応答でマージ済み（`merged` が真）なら、`merged`・`mergeCommit`・`baseRefName`・`headRefOid` を `github_merge.preflight(..., expect_head, expect.base)` で照合し、下の表の結果を返す。`Pin` は作らず、後続のページも規則（`_rule_view`）も読まず、`verify` と `protection_stop` も呼ばない。マージ済みの PR では GitHub がテストマージコミット（`potentialMergeCommit`）を返さないことがあり、`Pin` を作れないためである（[GitHub GraphQL の PullRequest リファレンス](https://docs.github.com/en/graphql/reference/pulls#pullrequest)）。承認の再検査で止めると、`already` を返すべき呼び出しを止めてしまうためでもある
3. マージされていなければ、`_rule_view` で、ブランチに適用される規則の一覧とブランチの GET を並行で読み、両方がそろってから次へ進む。マージ済みの PR では読まない
4. `Pin` を作り、保護の判定に必要な後続のページを読む。`pin_of` が None なら `unknown` で止める。テストマージコミットが未計算（`Pin.test_merge` が空）でも止めずに進め、扱いは `protection_stop` で決める（下の「テストマージコミットが未計算のとき」）
5. `verify`（承認の再検査。`reader` で読む）を照合する
6. `protection_stop` を照合する
7. どれも止めなければ、同じ順番の中でマージの要求を 1 回打つ

| 照会で読んだ PR | 返すもの | 突き合わせの記録 |
| --- | --- | --- |
| マージされていない | 保護の判定（`verify` → `protection_stop`）へ進む | — |
| マージ先と head が承認したものと同じでマージ済み | `NotSent` で `MergeOutcome(merged=True, merge_sha=mergeCommit, already=ALREADY_IN_TURN)` を返し、マージの要求を送らない。保護の条件では止めない | 書かない。書くのはマージした実行だけである。`plain_merge` は `already` を受けたら、マージの後のコメントを 1 回読み、打ち直しと同じ `plain_reconcile` の結果（`metrics.merge: already`）を返す。突き合わせの記録がまだ無いときの結果は、下の「`already` になった経路」の表のとおり |
| 別のマージ先か別の head でマージ済み | `NotSent` で `refused`（`preflight` の文） | 書かない |

`MergeOutcome` に欄 `already: str = ""` を足す。空でなければ、この実行の要求がマージしたと決められないマージ済みである。値はマージ済みを見つけた経路で、`plain_merge` は書く記録をこの値で決める。

| 値（`github_merge` の定数） | マージ済みを見つけた所 | この実行がマージの要求を送ったか |
| --- | --- | --- |
| `ALREADY_IN_TURN`（`"in_turn"`） | 書き込みの順番の中の照会（`_guarded_check` の手順 2） | 送っていない |
| `ALREADY_SETTLED`（`"settled"`） | 5xx・不達の後の `settled`（`merged_onto`） | 送ったが、結果が分からない |
| `ALREADY_REJECTED`（`"rejected"`） | 要求が 405・409 で断られた後に `_guarded_refusal` が読んだ PR | 送ったが、GitHub が断った。この実行の要求はマージしていない |

`_guarded_check` は `NotSent` に `ALREADY_IN_TURN` の結果を載せ、`send_guarded` の `settled` を包む関数は `ALREADY_SETTLED` の結果を、`_guarded_refusal` は `ALREADY_REJECTED` の結果を返す。`_merge_with` は、`NotSent` を受けたときも結果の `already` を書き換えずに呼び手へ返す。真偽値 1 つでは、要求を送らなかった・断られた経路（記録を書かない）と、結果の分からない経路（記録を書く）を区別できず、送っていない実行が記録を書くか、5xx の後に必要な記録を書かないことになるので、経路を値で渡す。

`plain_merge` は、マージの後の結果を、PR に保存された突き合わせの記録を正本として返す。保存された記録を確かめられないときは、マージが済んだことと、監査の結果が未確定であることを分けて返す。未確定の判定を、確定した `outputs` として返さない（Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」）。

監査の結果が未確定のときの返し方: `ok`（マージは済んでいる）の `outputs` で、監査のキー（`base_drift`・`config_drift`・`approval_revoked`、`strict` では `stale_base` も）をすべて `pending` にし、この実行が判定した値を `provisional` に載せる。`summary` には「マージは済んでいます。監査の結果は、PR に保存された記録を確かめられなかったため未確定です。同じコマンドを打ち直すと、保存された記録を探し、あればその結果を返します。記録が無ければ、その時点で取得できる情報から判定し直し、記録に保存できたときだけ確定した結果として返します」と添える。`outputs` は違いの無い項目を載せない契約なので、未確定をキーの欠落で表すと「違い無し」と読まれる。そのため、値 `pending` で表す。手順書（`release-workflow.md`）は、`pending` を受けたら利用者にマージ済みと監査の未確定を知らせ、`provisional` の値を未確定として示し、同じコマンドを打ち直す（Task 9）。確定した値として扱ってよいのは、監査のキーが `pending` でない応答だけである。打ち直しで記録が見つからず判定し直した値は、記録に保存できたときにだけ `pending` でない値で返るので、この 1 つの規則で見分けられる。

`plain_merge` は `already` を受けたら、マージの後のコメントを 1 回読み、`plain_reconcile` と同じ手順で記録を選ぶ。返すものと書く記録は、経路と、読めた記録で次のように決める。

| 経路 | 読めた記録 | 返すもの | 書く記録 |
| --- | --- | --- | --- |
| どちらでも | 同じ承認とマージのコミットの突き合わせの記録がある（主体を確定したかを問わない） | その中で `pick_check` が選ぶ記録の値（確定） | 書かない。主体を確定しない記録が既にあるときも書き足さない |
| `ALREADY_IN_TURN`・`ALREADY_REJECTED` | 突き合わせの記録が無く、経路の証拠の送信の記録がある | 監査は未確定（`pending`）。送信の記録と今読めた情報から判定し直した値を `provisional` に載せる | 書かない。この実行はマージの要求を送っていないか、送った要求を GitHub に断られた。NDF の別の実行がマージしたなら、その実行が主体を確定した突き合わせの記録（`attributed` が真）を書く。打ち直すとその記録の値を返す |
| `ALREADY_SETTLED` | 突き合わせの記録が無く、経路の証拠の送信の記録がある | 判定し直した値を記録に書き、下の「返す値と主体の確認の記録の選び方」の手順 2 で決める | 主体を確定しない突き合わせの記録を 1 件書く |
| どちらでも | 経路の証拠の送信の記録が無い（`pick_send` が None。マージより後の送信の記録しか無い） | 今と同じ `ok`（`metrics.merge: already`）。突き合わせない | 書かない。送信の記録より前に別の操作で成立したマージに、この承認の監査結果を結び付けない |
| どちらでも | マージの後のコメントを読めない | 監査は未確定（`pending`）。`provisional` は確かめられなかった項目を `unknown` にした判定 | 書かない |

`ALREADY_IN_TURN`・`ALREADY_REJECTED` で判定し直した値を確定値として返さない理由: この 2 つの経路では、同じ承認の別の実行がマージしており、その実行が突き合わせの記録をまだ書いていないだけのことが多い。ここで判定し直した値（たとえば、この実行だけがコメントを読めずに `approval_revoked: unknown`）を確定値として返すと、先にマージした実行が記録を保存した後の打ち直しは、その記録の別の値を返す。画面の操作でマージされた場合など、突き合わせの記録が後で現れないこともある。そのときは、打ち直しが `plain_reconcile` の「送信の記録だけ」の行で判定し直し、その値を主体を確定しない記録に保存してから返す。

`ALREADY_SETTLED` で経路の証拠が無い場合は、実際にはまず起きない。この実行は送信の記録を書いた後に順番の中で未マージを確かめてから送るので、マージの時刻は送信の記録より前にならない。それでも、時刻の比較で前と確かめられない記録しか無ければ、上の表の 4 行目で扱い、記録を書かない（同じ秒の記録は決定 4 のとおり経路の証拠に使う）。

判定し直した値は安全側に倒れる（取り消しが無いと確かめられないものは `unknown`）ので、取り消しを見落としたとは返さない。たとえば、却下が見つからなければ、マージした実行が書く主体を確定した突き合わせの記録は `approval_revoked` を載せないが、判定し直しでは `unknown` を載せる（決定 4 の「送信の記録だけ」の行）。

主体を確定しない突き合わせの記録: 突き合わせの記録が無く、経路の証拠の送信の記録があるとき、判定し直した値を `ndf:merge-check` の記録に書く。書くのは、`ALREADY_SETTLED` の実行と、マージ済みの PR への打ち直し（`plain_reconcile` の「送信の記録だけ」）の 2 つだけである。記録には「主体を確定していない」ことを示す値（`PlainCheck.attributed = False`）を付ける。これで次の 2 つを両立する。

- だれが・どの経路で何を行ったかを偽らない（Value 15）。この記録は、この承認の実行がマージしたとは主張しない。この要求がマージしたか、同じ間に別の操作がマージしたかを区別できないことをそのまま残す
- 打ち直しの結果を変えない（Value 3）。打ち直しはこの記録の値を返す。後から却下のコメントが編集・削除されても、`approval_revoked: true` が `unknown` に変わらない

書き込みは、この 2 つの経路でだけ 1 件増える。`issue_comment` で起動する workflow を持つ利用先では、該当する workflow 1 本当たり 1 件の実行も増える。

返す値と主体の確認の記録の選び方: 同じ承認とマージのコミットに突き合わせの記録が複数あるとき、返す値を決める選び方と、マージの主体を確かめる選び方を分ける。

| 目的 | 選び方 | 理由 |
| --- | --- | --- |
| 返す値（`pick_check`） | 主体を確定したかを問わず、コメントの ID が最小の記録（最初に書かれた記録） | 先に返した判定を再現するため。たとえば、5xx を受けた実行が主体を確定しない記録に `approval_revoked: unknown` を書いた後で、マージした実行が却下の無いことを確かめた主体を確定した突き合わせの記録を書いても、打ち直しは最初の記録の `unknown` を返し続ける。後から届いた記録で値を切り替えると、同じ打ち直しの結果が記録の届いた時刻で変わる（Value 3 に反する） |
| マージの主体の確認（`attributed_check`） | 主体を確定した記録（`attributed` が真）があるか | 返す値とは別に、この承認の実行がマージしたと確かめられるかを示すため。`summary` に、主体を確定した記録があればそのことを、無ければ主体を確定していないことを添える |
| 後から確かめた違いの知らせ（`later_confirmed`） | 返す値に選んだ記録より後に保存された、同じ承認とマージのコミットの記録のうち、返す値が `unknown` か違い無しの項目で違い（真偽値の `true`・文字列の `drift`。`outputs` の同じキーと同じ型）を確かめたもの | 最初の記録の値を返し続けると、後から確かめた取り消しや違いを利用者が知れない。返す値は変えずに、別のキーで知らせる。`unknown` を `true` に変えるような、違いを確かめた方向の知らせだけを載せ、違い無しや `unknown` への変化は載せない（より弱い判定で先の判定を打ち消さない） |

突き合わせの記録を書く実行も、保存された記録を正本として、打ち直しと同じ選び方で返す値を決める。マージした実行（`plain_merge` の成功の経路）と、主体を確定しない記録を書く実行（`ALREADY_SETTLED`）の両方が、次の順に進む。

1. マージの後に読んだコメントに、同じ承認とマージのコミットの突き合わせの記録が既にあれば、その中で `pick_check` が選ぶ記録の値を確定値として返す。返す値はこの時点で決まるので、書いた後にコメントを読み直さない。主体を確定しない記録を書く実行は、書き足さない。マージした実行は、主体の確認のために主体を確定した記録を書くが、返す値は既にあった記録の値のままにする。自分の判定は、記録を書けたかによらず、読んだ一覧に加えて `later_confirmed` で照合する。自分が確かめた違い（たとえば取り消し）は、書き込みに失敗しても `later_confirmed` で知らせる。このために読み直しはしない。追記が保存されなかったときの返し方は、保存されなかったと確かめられたかで分ける。返す値（先の記録の値）はどちらでも変えない。GitHub が書き込みを拒否したと確かめられた（4xx の応答）ときは、`outputs.check_unsaved` を `true` にし、`summary` に「この実行が確かめた違いは PR の記録に保存できませんでした。打ち直しではこの知らせが返らないことがあります」と添える。書き込みの要求が通信の失敗・時間切れ・5xx で終わり、保存されたかが分からないときは、`outputs.check_save_unconfirmed` を `true` にし、`summary` に「この実行が確かめた違いを PR の記録に保存できたかを確かめられませんでした」と添える。`check_unsaved` は載せない。GitHub が保存した後に応答が途切れたかもしれないためである（Value 13）。たとえば、先の記録が `approval_revoked: unknown` で、マージした実行が取り消しを確かめたが追記を GitHub に拒否された場合、応答は `approval_revoked: unknown`・`later_confirmed` に `approval_revoked: true`・`check_unsaved: true` になる。手順書は、`check_unsaved` を受けたら確かめた違いとそれが保存されなかったことを、`check_save_unconfirmed` を受けたら確かめた違いとその保存を確かめられなかったことを利用者へ知らせる（Task 9）
2. 既に無ければ、自分の判定を記録に書き、書いた後に新しく増えたコメントを読む。手順は次のとおりで、境界の扱いの理由は設計書の決定 2 の「マージの後の読み取りの回数」の比較の表にある。読んだ一覧から `pick_check` が選ぶ記録の値を確定値として返す。
   1. 基準の時刻: マージの後に読んだ一覧（`list[Authored]`）の `created_at` の最大値から 1 秒引いた時刻を、`plain_merge` がマージの後の読み取りの直後に求めて持っておく。`Authored` は更新の時刻を持たないので、型は変えずに作成の時刻を使う
   2. 読む: `github_rules.comments_since(hub, number, since)` で REST の dict の一覧を読み、`Authored.from_rest` で `Authored` に直す
   3. 重ねる: マージの後の一覧と 2 の一覧を `comment_id` で重ね、同じ ID は 2 の方（新しい内容）を使う。`comment_id` が 0 のコメントは重ねずに残す。古い順（`comment_id` の昇順）に並べ直して `plain_records` に渡す。渡す前に、重ねた一覧について下の「記録の編集の確かめ」の照会を 1 回打つ。REST で編集されたコメントは `edited` が真になり、今の規則のとおり記録に数えない

   書いた後に読むのは、マージの後の読み取りから書き込みまでの間に、別の実行が先に記録を書くことがあるためである。マージの後のコメントを読めなかった実行は基準の時刻を持たないので、全ページを 1 回読む。結果は次のとおりである
   - 読めた: `pick_check` が選ぶ記録の値を確定値として返す。自分の記録が選ばれれば自分の判定、先に書かれた記録があればその値になる
   - 読めない（通信・権限）: 監査は未確定（`pending`）として返し、自分の判定を `provisional` に載せる。自分の記録が最初の記録かどうかを確かめられないためである
   - 自分の記録を書けない: 監査は未確定（`pending`）として返し、自分の判定を `provisional` に載せる。書いていない判定は打ち直しで返らないためである

既存の記録を確かめられた実行は、その後の打ち直しと同じ値を返す。確かめられなかった実行は、手順 2 のとおり監査を未確定として返し、確定値を返さない。たとえば、5xx を受けた実行が主体を確定しない記録に `approval_revoked: unknown` を書いた後でマージした実行が突き合わせを終えると、マージした実行も `unknown` を返す。2 つの実行は同じ承認の同じ操作なので、記録に残った最初の判定を、その操作の結果として扱う。後から保存された記録が違いを確かめた項目は、`later_confirmed` で別に知らせる（上の表）。この例では、マージした実行が取り消しを確かめて `true` を保存していれば、マージした実行もその後の打ち直しも、`approval_revoked: unknown` に加えて `later_confirmed` に `approval_revoked: true` を返す。代償は、最初の記録を書いた実行ごとの、新しく増えたコメントの読み取り 1 回（普通は 1 ページ）である。

記録の編集の確かめ: `plain_records` は、REST の `created_at` と `updated_at` の比較（`Authored.edited`）に加えて、GraphQL の編集の情報（`lastEditedAt`・`includesCreatedEdit`）で編集されていないと確かめた記録だけを値に使う。REST の時刻は秒までなので、作成と同じ秒に編集された記録は `edited` が偽のまま残る。その記録を値に使うと、編集された判定（たとえば `approval_revoked`）が最初の記録の値として返り、同じ操作を打った結果が初回と変わる（Value 3）。承認のルールセットの記録（`core/ruleset_permission.py` の `trusted_record`）も同じ理由で `github_rules.comment_edits_of` を使っており、その照会と判定を使い回す。

| 案 | GraphQL の照会 | 採否と理由 |
| --- | --- | --- |
| REST の `edited` だけで判定する（今の規則） | 0 回 | 採らない。作成と同じ秒の編集を見落とし、編集された記録の値を確定値として返す |
| 読んだコメントをすべて `comment_edits_of` で照会する | コメント 100 件ごとに 1 回 | 採らない。記録でない人のコメントまで照会し、コメントが多い PR ほど回数が増える |
| GraphQL でコメントの一覧を本文ごと読み、REST の読み取りを置き換える | REST の 1 回を GraphQL の 1 回に置き換え（増えない） | 採らない。承認の照合（`_approval_of`）・キューの記録（`queue_records`）・取り消しの判定（`revoked_before`）が同じ `Authored` の一覧を REST の形で読むので、記録のためだけに読み方を分けると同じ PR の一覧を 2 回読むか、承認の経路の読み取りまで作り直すことになる。この Issue の範囲を超える |
| 記録の候補だけを照会する（採る） | 候補が無ければ 0 回。候補があれば 1 回（候補 100 件ごとに 1 回。普通は送信と突き合わせの記録の数件） | 採る。照会は実行アカウントが書いた記録のマーカー付きのコメントに絞られ、記録の無い PR とキューの経路の PR では増えない |

採る案の照会の回数（編集の情報）: `plain_merge` は、マージの後の読み取りの後に 1 回、最初の記録を書いた後の読み取りの後に 1 回（打つときだけ）。`plain_reconcile` は、記録を探した一覧に候補があるときに 1 回と、主体を確定しない記録を書いた後の読み取りの後に 1 回（打つときだけ）。送る前の `reusable_send` の検索は、今回と 6 つの値が同じ送信の記録があるときだけ 1 回照会する。突き合わせの記録と別の承認の送信の記録は、送る前には使わないので照会しない。このほか、打ち直しで未確認の送信の記録しか無いときだけ、マージの時刻を得る照会が 1 回増える（下の、判定の表の行 2 に使うマージの時刻の比較の表）。

呼び出し側の契約（Task 7・8）: `Authored` は REST の `node_id` を持つ（`Authored.from_rest` が写す）。呼び手は、`plain_records` に渡すのと同じ一覧（`got.seen`・マージの後の一覧・重ねた後の一覧・`queue_records` が読んだ一覧）から `ci_queue_merged.edit_targets` で候補を取る。候補が空でなければ `github_rules.comment_edits_of(hub, targets)` を打ち、`ci_queue_merged.edit_flags(...)` で直した対応を `plain_records(comments, viewer, edited)` へ渡す。候補が空なら照会せず、空の対応を渡す。コメントの一覧は読み直さない。候補の取り方は、送る前とマージの後で次のように分ける。

| 時点 | 候補の取り方 | 理由 |
| --- | --- | --- |
| 送る前（`got.seen` から `reusable_send` で探す） | `edit_targets(comments, viewer, send_for=b)`。今回と 6 つの値が同じ送信の記録だけ | 送る前に使うのは、使い回す送信の記録だけである。ほかの記録を照会すると、使わない記録の数に比例して GraphQL の呼び出しが増える |
| マージの後と打ち直し | `edit_targets(comments, viewer)`。実行アカウントが書いた記録のすべて | `pick_check`・`pick_send`・`later_confirmed` が、別の承認やマージのコミットの記録と照合するため |

送る前に、使い回す候補の送信の記録の編集の情報が返らないときは、その記録を使い回さず、新しい送信の記録を書いて進める。送信の記録が 1 件増えるだけで、マージの判定には影響しないためである。

編集の情報が返らない記録は値に使わない: 照会の応答に節点が無い・欄が欠ける・`node_id` が無い記録は、編集されたとも編集されていないとも確かめていない。そこで、突き合わせの記録は `PlainRecords.unconfirmed_checks` に、送信の記録は `PlainRecords.unconfirmed_sends` に、コメントの ID と作成の時刻（`Unconfirmed`）だけを持たせて分け、値に使わない。本文は書き換えられているかもしれないので、承認の値は持たない。`edited_checks` には混ぜない。`record_edited: true` は `edited_checks` が 1 以上のときだけ返し、2 つの `unconfirmed_*` はこのフラグの判定に使わない。編集の情報が欠けただけの記録を、利用者に編集済みと報告しないためである（Value 13）。

編集の情報が欠けた記録があっても、それが返す値を変えうるときだけ、確定値を返さずに保留する。後から書かれた記録の欠けで保留にすると、初回の確定値を保存した記録が読めるのに、同じ操作の結果が `pending` に変わるためである（Value 3）。`plain_merge` と `plain_reconcile` は、記録を選んで値を返す手順のどの早期リターンよりも先に、次の順に判定する。最初に当たった行で返し、記録は書き足さない。

| 順 | 条件（判定する関数） | 返すもの | 理由 |
| --- | --- | --- | --- |
| 1 | `check_unsettled(records, chosen)` が真。`chosen` は `pick_check` が選んだ記録。選んだ記録より前に書かれた（コメントの ID が小さい）未確認の突き合わせの記録があるか、`chosen` が None で未確認の突き合わせの記録が 1 件でもある | 監査のキーを `pending` にする。`provisional` には `chosen` の値を載せ、`chosen` が None なら、この実行の判定（`plain_reconcile` では `plain_unreconciled(..., strict=None)` の `unknown`）を載せる | 未確認の記録が本当の最初の記録かもしれない。`chosen` の値を確定値として返すと、初回と違う値を返しうる。`chosen` より後の未確認の記録は最初の記録を変えないので、保留にしない |
| 2 | `chosen` が None で、経路の証拠に使える確かめた送信の記録も無く（`pick_send` が None を返す場合を含む）、`send_unsettled(records, merged_at)` が真。マージより後と確かめられない（前・同じ秒・時刻を読めない）未確認の送信の記録がある。確かめた送信の記録がマージより後にしか無い場合も判定する | 1 と同じく `pending`。`provisional` にはこの実行の判定（`plain_reconcile` では `plain_unreconciled(..., strict=None)` の `unknown`）を載せる | 経路の証拠になりうる送信の記録の有無を確かめられない。送信の記録が無いときと同じ None（今と同じ `ok`）を返すと、監査の結果も、監査が未確定であることも利用者に届かない。マージより後の記録だけなら、受け入れ条件 8 の対象外なので保留にしない（`pick_send` と同じ扱い） |
| 3 | `chosen` が None で、`pick_send` が経路の証拠と `anchor` を返し、`anchor_unsettled(w, records, merged_at, seen, anchor)` が真。マージより前と確かめられ、今の `anchor` より新しい未確認の送信の記録（`anchor_candidates`）があり、そのどれかを `anchor` に採ると `revocation` の値か根拠の却下が変わる | 適用される監査のキー（`base_drift`・`config_drift`・`approval_revoked`、`strict` なら `stale_base` も）をすべて `pending` にし、この実行で判定した値は `provisional` にだけ載せる。主体を確定しない突き合わせの記録は書かない | その記録を確かめられれば `pick_send` がそれを `anchor` に選び、`revoked_before` の取り消しの判定が変わりうる。確かめていない `anchor` で求めた判定を記録に書くと、次の打ち直しでもその値が確定値として返る（Value 13）。`anchor` より古い記録とマージと同じ秒・後の記録は `anchor` を変えないので保留にしない。未確認の本文は確かめていないので、承認の値で候補を絞らない。そのかわり、候補を `anchor` に採っても判定が変わらない（たとえば同じ PR に残った別の承認の送信の記録で、間に却下が無い）なら保留にしない |
| 4 | どれにも当たらない | 下の手順のとおり（`pick_check` の値・送信の記録だけの判定し直し・None） | — |

`pending` を返すときは、手順書が利用者への案内を原因で分けられるように、原因を `outputs.pending_cause` に載せる。

| `pending` になった場面 | `pending_cause` |
| --- | --- |
| 上の判定の表の 1〜3（記録の編集の有無を確かめられない） | `unverified` |
| 突き合わせの記録の書き込みを、GitHub が拒否したと確かめられた（4xx の応答。権限が無い・ロックされているなど。「返す値と主体の確認の記録の選び方」の手順 2） | `write_failed` |
| 突き合わせの記録を保存できたかが分からない。書き込みの要求が通信の失敗・時間切れ・5xx で終わった場合（GitHub が保存した後に応答が途切れたかもしれない）と、書き込みは通ったが書いた後のコメントを読めない場合（同じ手順 2） | `save_unconfirmed` |
| マージの後のコメントを読めない・承認した設定を読めないなど、上のどちらとも言えない | 載せない |


行 2 の判定に使うマージの時刻は、時刻だけを得る読み方で読む。打ち直しの手順 4 で `merged_basis` を既に読んでいれば、その `merged_at` を使い、読み直さない。読んでいなければ、次の表の案を比べ、方式を空にした `merged_basis` を 1 回だけ読む。

| 案 | 追加の照会 | 採否と理由 |
| --- | --- | --- |
| 未確認の送信の記録の本文から方式を取り、`merged_basis` を読む | GraphQL 1 回。方式が `rebase` なら、さらに 100 コミットごとに 1 回 | 採らない。行 2 の判定に要るのはマージの時刻だけで、適用前のコミットは使わない。`rebase` のときは使わない履歴のページまで読む。本文は書き換えられているかもしれないので、方式の値も信用できない |
| 方式を空にして `merged_basis` を読み、`merged_at` だけを使う（採る） | GraphQL 1 回（マージのコミット 1 件だけを読む。履歴のページは読まない） | 採る。PR のマージの時刻は方式によらず同じ応答から得られ、照会は 1 回で済む。未確認の送信の記録が無い PR では読まない（0 回） |
| 時刻を読まず、未確認の送信の記録が 1 件でもあれば保留にする | 0 回 | 採らない。マージより後の送信の記録しか無い PR（受け入れ条件 8 の対象外）まで `pending` になる |

最初の記録より後の未確認の記録は、返す値を変えないので保留にしない。ただし、後の記録に頼る 2 つの知らせは、その記録を数えていないので欠けているかもしれない。1 つは `later_confirmed` の違い（たとえば後の記録が確かめた承認の取り消し）、もう 1 つは `attributed_check` の主体の確認である。そこで、`later_unsettled(records, chosen)` が真なら、`plain_merge` と `plain_reconcile` は返す値をそのままにして `outputs.later_unconfirmed: true` を添える。`summary` には「後から保存された監査の記録の一部を確かめられなかったため、後から確かめた違いと、マージの主体の確認が欠けている場合があります」と添える。この知らせが無いと、利用者は取り消しの知らせや主体の確認が無いことを、記録が無いことと区別できない（Value 3・Value 13）。


照会そのものが失敗したとき（`GitHubError`）は、その一覧のコメントを読めなかったときと同じに扱う。

- `GitHub._merge_with`
  - 事前条件: `expect.guard` があるときは `expect.always` が真（承認に結び付いたマージだけが `guard` を持つ）。`method` は `guard.commit` と同じ
  - 事後条件: `guard` があるとき、`record_send` が止める結果を返した・確かめが止めた場合は、マージの要求を送っていない。どの試行でも、確かめとマージの要求の間に GitHub への書き込みが無く、マージの要求は直前の確かめを通った後にだけ送る
  - 副作用: `record_send` が PR へのコメント 1 件を書く（同じ承認の記録が既にあれば書かない）。試行ごとに、順番の中で REST を 2 回（規則の一覧 1 回。規則が 100 件を超えるごとに 1 ページ。ブランチの GET 1 回）と、照会を GraphQL 1 回＋100 件を超えるページごとに 1 回。承認の再検査のコメント一覧を試行ごとに 1 回（100 件を超えるごとに 1 ページ）。結果の分からない失敗の後だけ PR の読み取り 1 回。405 のときだけキューの状態の照会 1 回
- `GitHub._guarded_read`
  - 副作用: GraphQL の照会。後続のページのチェックの結果は、`repository.object(oid:)` に先頭のページの `test_merge`・`head` を指定して読む。従来の保護の細目は先頭のページの `base` の `ref` から、レビューは PR から読む。ルールセットの規則は読まない（`_rule_view` が REST で読む）。最後のページに `Pin` の 5 つの値を並べる
  - 照会の誤りの扱い: 部分応答の解釈とキューの取り消しを分ける。部分応答は、誤りが設定のバージョンの本文（照会に並べた `.ndf/project.json` の各バージョン）だけを指し、確認に必要な項目がそろっているときだけ読む（`github_merge.partial_repo`）。`github_queue.verified_or_leave` と `leave_unverified` は呼ばず、PR がキューにあってもキューから外さない。フラグのある送り方はキューへ入れないので、キューにある項目は別の実行が入れたものである。この経路はその項目の承認と追加時刻を持たないので、外せば別の実行の有効な承認を消してしまう

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `GitHub._merge_with` | 送信の記録を書けない | 通信・権限 | `record_send` が結果を返す | 止める。照会もマージの要求も送らない | `record_send` が返した分類（`unknown`）と理由の文 | 打ち直せる |
| `GitHub._guarded_read` | ページの間に `Pin` のどれかが変わった | PR の更新・本番の進み・コメントとレビューの追加 | 最後のページの `Pin` と先頭のページの比較 | 止める | `TARGET_MOVED` | 打ち直すと先頭のページから読む |
| `GitHub._merge_with` | 送る方式が承認した方式と違う | 必須の `--method` と `guard.commit` の食い違い・許可された方式に無い | `method` と `guard.commit` の比較、`allowed_merge_methods` | 止める。記録も照会もマージの要求も送らない | `refused`（`method_refusal`） | 設定の方式で打ち直せる |
| `GitHub._merge_with` | マージの要求の結果が分からない | 5xx・届かない | `unsure_failure` | 順番の外で PR を読み、マージ済みならその結果を返す。マージされていなければ確かめから送り直す | マージ済みなら成功、送り直しで止まればその分類 | `SEND_TRIES` 回を超えたら投げ直す。打ち直せる |
| `GitHub._guarded_read` | 照会が誤りを返す | 通信・権限 | `GitHubError` | 規則か PR の値が無いときは `unknown` で止める。キューにある PR を外さない。届かない・5xx は `GuardUnread` で順番を放してから取り直し、上限は投げ直す | `unknown` | 打ち直せる |
| `protection_stop` | `strict` で本番の先頭が `guard.base_tip` と違う | 必須チェックを待つ間に本番が進んだ | `Pin.base_tip` | 止める | `TARGET_MOVED`（決定 5） | 最新化してから打ち直す |
| `protection_stop` | 従来の保護を照会で読めていない | 照会したアカウントの権限で GitHub が `branchProtectionRule` か必須チェックを省いた | `classic_hidden` | 止める | `unknown`。理由の文に、ブランチの GET と照会が食い違った項目を書く | 打ち直せる。食い違いが続くなら、保護を読める token で打つ |
| `GitHub._rule_view` | 規則の一覧かブランチの GET を読めない | 通信・権限・上限のページ | `GitHubError` | 届かない・5xx は順番を放してから取り直す。ほかは止める | `unknown` | 打ち直せる |
| `protection_stop` | NDF が照合できない規則がある | `Required.unverifiable` が空でない・直線の履歴で `merge`・`methods` に承認した方式が無い・細かいレビューの条件 | `required_of`・`review_verdict` | 止める | `refused`。理由の文は規則の名前と `QUEUE_GUIDE` | 設定を変えるまで進まない |
| `protection_stop` | `direct` なのに規則が最新化を求める（`method_check` の後に規則が足された） | `requires_up_to_date` が真 | 専用の分岐（条件 5 の中で、`QUEUE_GUIDE` の判定より先に照合する） | 止める | `refused`。理由の文は `STRICT_GUIDE`（`method_check` と同じ文） | `merge.method` を `strict` に直して打ち直せる |
| `check_verdict` | 必須チェックが失敗・実行中・未報告・期限切れ | CI の結果 | 選んだ結果の値と時刻 | 止める | `not_ci` | 待って打ち直せる |
| `check_verdict` | 指定の App の結果がコミットステータスだけ | 利用先の設定 | 決定 6 の「送り手と同じ名前の結果」の表の最後の行 | 止める | `refused`（`QUEUE_GUIDE` つき） | 設定を変えるまで進まない |
| `review_verdict` | 承認の数の不足・変更の要求・`reviewDecision` の未達 | レビュー | 最新のレビューの数え上げ | 止める | `not_ci` | レビューの後に打ち直せる |
| `review_verdict` | レビューの一覧を読めない・`reviewDecision` が表に無い値 | 通信・GitHub の新しい値 | 応答の形 | 止める | `unknown` | 打ち直せる |
| `state_verdict` | 下書き・`BLOCKED`・`BEHIND`・`DIRTY`・`UNKNOWN`・値なし | PR の状態 | `isDraft`・`mergeStateStatus` | 止める | `not_ci`・`base_conflict`・`unknown` | 打ち直せる |
| `GitHub._merge_with` | マージの要求が断られた（405・409）が、PR は承認したマージ先と head でマージ済み | 別のマシンから同じ承認で打った実行が先にマージした（書き込みの順番は別のマシンの書き込みを止めない） | `_guarded_refusal` が読んだ PR（`after.merged`） | 拒否の分類へ進まず、マージ済みとして扱う | `ok`（`metrics.merge: already`）。結果は「`already` になった経路」の表の `ALREADY_REJECTED` の行 | 打ち直せる。打ち直しは記録から同じ結果を返す |
| `GitHub._queue_refusal` | 405 でキューが有効 | 送る直前に merge queue が足された | キューの状態の照会の `isMergeQueueEnabled` | 止める。キューへ入れない | `refused`。`merge.method` を `merge-queue` に直す案内 | 設定を直して承認し直す |
| `GitHub._queue_refusal` | 405 でキューが無い・状態を読めない | 必須チェック・競合など | 照会の結果か `GitHubError` | 今の拒否の分類を返す | `refusal_kind` の分類 | 打ち直せる |

`check_verdict` で時刻を読めない結果を数えない扱いと、`review_verdict` で `reviewDecision` が値なしなら止めない扱いは、設計書の決定 6 にある。

### 分岐の条件と結果

`check_verdict` と `review_verdict` と `state_verdict` の判定表は、設計書の決定 6 の 3 つの表をそのまま使う。3 つの表は、送り手と同じ名前の結果・5 つの条件・規則の種類による扱いである。ここで足すのは、表の行を関数の中で照合する順序だけである。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `protection_stop` | `required_of` が None | `unknown` |
| `protection_stop` | `classic_hidden` が理由を返す（従来の保護の読み漏れ） | `unknown`。理由の文に、ブランチの GET と照会が食い違った項目を書く |
| `protection_stop` | `guard.strict` で `Pin.base_tip != guard.base_tip` | `TARGET_MOVED` |
| `protection_stop` | 条件 5 が未達 | `refused` |
| `protection_stop` | `Pin.test_merge` が空（テストマージコミットが未計算）で、`isDraft` が真 | `not_ci`（下書き） |
| `protection_stop` | `Pin.test_merge` が空で、`mergeStateStatus` が `DIRTY` | `base_conflict` |
| `protection_stop` | `Pin.test_merge` が空で、上の 2 つに当たらない | `unknown`（計算中。打ち直すと計算を終えた値で判定し直す） |
| `protection_stop` | 必須チェックのどれかで `check_verdict` が値を返す | その値（`refused` があれば `not_ci` より先に返す） |
| `protection_stop` | `review_verdict` が値を返す | その値 |
| `protection_stop` | `state_verdict` が値を返す | その値 |
| `protection_stop` | どれも返さない | None（送る） |
| `evaluated_results` | テストマージコミットに結果が 1 つでもある | テストマージコミットの結果だけを返す。テストマージコミットに名前の無い必須チェックは、head にあっても未報告になる |
| `evaluated_results` | テストマージコミットに結果が 1 つも無い | head の結果だけを返す |
| `check_verdict` | `results` に同じ名前の結果が無い | `not_ci`（未報告） |

テストマージコミットが未計算のとき: `pin_of` と `protection_stop` は、下書きと競合という確定した状態を、テストマージコミットの有無より先に判定する。テストマージコミットが無いと条件 1 の「結果を読むコミット」を決められないが、下書きや競合の PR では、GitHub がテストマージコミットを作らないまま値が確定していることがある。この順にしないと、確定した拒否の理由（`not_ci`・`base_conflict`）に届かず、打ち直しを促す `unknown` を返してしまう。照合する順は、条件 5（打ち直しても進まない `refused`）→ テストマージコミットが空なら条件 4 の下書きと `DIRTY` → それにも当たらなければ `unknown` → 条件 1 → 3 → 4 である。テストマージコミットが空のときに head の結果で条件 1 を判定することはしない。計算を終えるとテストマージコミットに結果が付き、判定に使うコミットが変わりうるためである。

- 繰り返しの終わる条件: `_guarded_read` は、チェックとレビューのそれぞれで `pageInfo.hasNextPage` が偽になるまで読む。ページ数の上限は今の `_page_cap` と同じ値を使い、超えたら `unknown` で止める
- 計算量の注意: `chosen_results` は 1 つのコミットの結果を 1 回なめて辞書にまとめる。必須チェックごとに全結果を探し直さない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `CHECK_TTL` | 定数（秒） | `plugins/ndf/src/ndf/adapters/github_merge.py` | `7 * 24 * 3600`（決定 6 の有効期間） |
| `CHECKED_KINDS` | 定数（集合） | `plugins/ndf/src/ndf/adapters/github_merge.py` | `required_status_checks`・`pull_request`・`required_linear_history`（REST の `type` の表記。既存の `github_rules.REQUIRED_RULE`・`PULL_REQUEST_RULE` を使う） |
| `IGNORED_KINDS` | 定数（集合） | `plugins/ndf/src/ndf/adapters/github_merge.py` | `creation`・`deletion`・`non_fast_forward`・`branch_name_pattern`・`tag_name_pattern`（REST の `type` の表記） |
| `PASSING_CONCLUSIONS` | 定数（集合） | `plugins/ndf/src/ndf/adapters/github_merge.py` | `SUCCESS`・`NEUTRAL`・`SKIPPED` |
| `MERGEABLE_STATES` | 定数（集合） | `plugins/ndf/src/ndf/adapters/github_merge.py` | `CLEAN`・`HAS_HOOKS`・`UNSTABLE` |
| `QUEUE_GUIDE` | 定数（文） | `plugins/ndf/src/ndf/adapters/github_merge.py` | 「`merge.method` を `merge-queue` にするか `merge.actor: human` にする」の案内 |
| `STRICT_GUIDE` | 定数（文） | `plugins/ndf/src/ndf/adapters/github_merge.py` | 「マージ先の規則が最新化を求めるので、`merge.method` を `strict` に直す」の案内。`method_check` と `protection_stop` の両方がこの 1 つを使う。最新化は `strict` にすれば NDF が確かめられるので、`QUEUE_GUIDE`（キューか人の手のマージ）へは案内しない |

規則の種類は、照合する・読み飛ばすの 2 つの集合だけを持ち、どちらにも無い種類を「確かめられない」とする。今後 GitHub が足す種類を、表を直さずに安全側へ倒すためである（決定 6）。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ PR への `ndf ci merge` の打ち直し、人の画面の操作 | PR のコメント・PR の先頭・本番ブランチ | 取らない。マージの要求に先頭の SHA を添え、GitHub の 409 に任せる（受け入れ条件 5） | 前の実行が終わった後に打ち直すなら、送信の記録は同じ承認なら使い回すので 1 件のまま（決定 4） |
| 同じ承認での `ndf ci merge` の同時実行（利用者が 1 つ目の終了を待たずに 2 つ目を打つ） | PR のコメント（送信の記録） | 取らない。重複を許す | 2 つの実行がともに記録なしと判断すると、送信の記録が実行ごとに 1 件書かれる（2 実行なら最大 2 件）。マージは 1 回だけである。後から確かめる実行がマージ済みを見つける所は、2 つの実行が同じマシン（同じ OS のユーザー）かどうかで分かれる。同じマシンなら、書き込みの順番が 2 つの確かめと要求を 1 つずつ通すので、後から順番を取った実行は順番の中の照会でマージ済みを見て送らず、`ALREADY_IN_TURN` の成功を返す（「マージの送信」のマージ済みの表）。別のマシンなら、書き込みの順番は互いを止めないので、両方が照会で未マージを読み、両方がマージの要求を送ることがある。GitHub は後に届いた要求を断る（405 か 409）ので、マージは 1 回のままである。断られた実行は拒否の分類へ進む前に PR を 1 回読み、承認したマージ先と head でマージ済みなら `ALREADY_REJECTED` の成功を返す（異常系の処理の表）。どちらの場合も、突き合わせの記録はマージした実行だけが書く。後から確かめる実行が、マージした実行の突き合わせの記録より先にコメントを読んだときは、「マージの送信」の「`already` になった経路」の表のとおり、監査を未確定（`pending`）として返し、判定し直した値は `provisional` にだけ載せる。突き合わせの記録が書かれた後の打ち直しは、その記録の値を返し、その後は変わらない。マージした実行が突き合わせの記録を書いていればそれを返し、書けていなくても、重複した送信の記録は 6 つの値が同じで、`pick_send` は決定 4 の順（マージより前と確かめられるうちの最も新しいもの）で 1 件を選ぶからである。費用は、同時に打った実行の数から 1 を引いた数の余分な送信の記録と、余分な記録 1 件につき、`issue_comment` で起動する workflow 1 本当たり 1 件の実行である |

同時実行で記録の検索と追加を直列化しない理由: 記録は PR のコメントなので、マシンをまたいで排他を取る手段が GitHub に無い。同じマシンの中だけの排他では、別のマシンの実行との重複を防げない。毎回の書き込みの直前にコメントを読み直す方法は、すべての実行で読み取りを 1 回増やす。同時実行は利用者がまれに起こす操作で、重複しても増えるのはコメントと workflow の実行だけで、マージの回数と結果は変わらない。そのため、重複を許す契約にした。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `protection_stop` | 止めた条件と、規則・チェックの名前 | 結果 JSON の `summary`（`MergeOutcome.detail`） | token・コメントの本文 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `guarded_verify_query` | `github_merge._verify_fields`・`verify_query` | `grep -n "def _verify_fields\|def verify_query" plugins/ndf/src/ndf/adapters/github_merge.py` | `_verify_fields` を呼んで項目を足す。`verify_query` は変えない |
| `required_of`・`GitHub._rule_view` | `GitHub.branch_rules`・`github_merge.ruleset_merge_methods`・`github_rules._review_count`・`GitHub._classic_facts` | `grep -rn "def branch_rules\|def ruleset_merge_methods\|def _review_count\|def _classic_facts" plugins/ndf/src/ndf` | ルールセットの規則は REST の形で読むので、`branch_rules` の読み方、`ruleset_merge_methods` の方式の重ね方、`_review_count` の承認の数の読み方をそのまま使う。従来の保護の有無は `_classic_facts` と同じくブランチの GET の `protection.enabled` で見る。`method_rules` の結果（`MethodFacts`）は `method_check` の時点の値なので使わない。従来の保護の細目だけは GraphQL の形を読む関数を新設する |
| `chosen_results`・`evaluated_results`・`check_verdict` | `ci_cli` のチェックの待ち（`Reading`） | `grep -rn "class Reading\|def read_checks" plugins/ndf/src/ndf` | 待ちは `--required` の名前で結果を読むだけで、check suite の選び方・送り手・期間を持たないので使えない。待ちの処理は条件 2 としてそのまま残す |
| `state_verdict` | `github_merge.refusal_kind`・`_REFUSAL_KINDS` | `grep -n "_REFUSAL_KINDS" plugins/ndf/src/ndf/adapters/github_merge.py` | 分類の表は使う。`refusal_kind` は先頭の SHA の比較を含み、`isDraft` を読まないので、表だけを共有する |
| `pin_of` | `github_merge.target_of` | `grep -rn "def target_of" plugins/ndf/src/ndf` | マージ先と先頭は `target_of` で読み、残りの 3 つを足す |
| `GitHub._guarded_read` | `GitHub._verify_read`・`github_queue.verified_or_leave`・`github_merge.partial_repo` | `grep -n "def _verify_read\|def verified_or_leave\|def leave_unverified" plugins/ndf/src/ndf/adapters/github.py plugins/ndf/src/ndf/adapters/github_queue.py` | 最初のページは `_verify_read` と同じく `before_verify` の本文を並べて打ち、ページ送りを足す。部分の誤りは `partial_repo` で版の本文だけを読む。`verified_or_leave` は使わない。読めないときに `release` が無ければ PR のノード ID だけでキューから外すので、足した保護の項目の読み取りの誤りだけで、別の実行が有効な承認で入れた PR を外してしまう |
| `GitHub._merge_with` の送信 | `github_queue.send_guarded`・`send_guard`・`GitHub.sending_once`・`unsure_failure` | `grep -n "def send_guarded\|def send_guard\|def unsure_failure" plugins/ndf/src/ndf/adapters/github_queue.py` | `send_guarded` の、書き込みの順番を取った後に確かめて 1 回だけ送り、結果が分からなければ読み直してから送り直す手順をそのまま使う。確かめの関数だけを差し替えられるようにする |
| `GitHub._guarded_refusal`・`GitHub._queue_refusal` | `GitHub._queue_state`・`github_merge.refusal_kind`・`github_merge.preflight`・`GitHub._merge_with` の今の拒否の分類 | `grep -n "def _queue_state\|refusal_kind(after" plugins/ndf/src/ndf/adapters/github.py` | 今の拒否の分類が読む `after = self.pull(number)` を 1 回だけにし、マージ済みの判定と `refusal_kind` の両方に渡す。`github_queue.merged_onto` は PR を自分で読むので、この経路では使わない。`_queue_state(pull, None)` で `isMergeQueueEnabled` を読み、キューが無ければ `after` で今の分類を返す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `required_of` | ルールセットだけ・従来の保護だけ・両方で、必須チェック（送り手あり・なし）と承認の数を読む。従来の保護の承認の数が照会で 1、ブランチの GET で 2 → 2。照会で偽、GET で `require_code_owner_reviews` が真 → 細かいレビューの条件。GET が `required_pull_request_reviews` を返さない → 照会の値。REST の実際の表記（`required_status_checks`・`pull_request`）の一覧で判定する | `branchProtectionRule` が値なしで誤り無し → 従来の条件なし。`creation` などだけ → 照合する規則なし。組織とリポジトリの `required_status_checks` が別の名前を求める → 両方の名前が判定対象に入る。`pull_request` が 2 つで承認の数が 2 と 1 → 2 | `workflows`・`required_deployments`・`merge_queue`・表に無い種類・従来の `requiresDeployments` などが真 → `unverifiable` に入る。`pull_request` の `parameters` に表に無い項目が真 → 細かいレビューの条件。読めない → None |
| `classic_hidden` | 保護が本当に無い（規則の一覧が空、`protection.enabled` が偽、`protected` が偽、`branchProtectionRule` が値なし）→ None で送る。従来の保護が照会とブランチの GET の両方に同じ必須チェックで見える → None | ルールセットだけで保護されたブランチ（`protected` が真、`protection.enabled` が偽、規則の一覧に規則がある）→ None | `branchProtectionRule` が誤りなしの値なしで `protection.enabled` が真 → 理由を返す。ブランチの GET の必須チェックの一部が照会に無い → 理由を返す。ブランチの GET の `checks` が `app_id` を指定し、照会の同じ名前の `app` が値なし → 理由を返す。`app { databaseId }` が `app_id` と違う → 理由を返す。`app_id` が値なしで照会の `app` も値なし → None。`protected` が真で `protection.enabled` が真でなく規則の一覧も空 → 理由を返す |
| `GitHub._rule_view` | 試行ごとに、書き込みの順番を取った後（照会の最初の応答で未マージと確かめた後）に、規則の一覧を 1 回（100 件ごとに 1 ページ）とブランチの GET を 1 回、2 本の並行で読む。保護の無い `direct` でも同じ回数 | 送り直す試行でも、試行ごとに読み直す。順番の待ちの間に足された規則を見つける | 規則の一覧かブランチの GET が 5xx → 順番を放してから取り直す。権限で読めない → `unknown` で、要求を送らない。片方が 5xx でもう片方が権限で読めない → `unknown`。片方が先に失敗しても、もう片方が返るまで判定へ進まず、要求も送らない |
| `chosen_results` | ワークフローごとに最新の check suite だけを残す。同じ外部の App が 2 つの必須チェックを別々の check suite で合格と報告 → 両方が残る | 作成の時刻が同じなら `databaseId` が最大の check suite。同じ check suite の同じ名前は `databaseId` が最大。起動イベントが `push`・`pull_request`・`pull_request_review`・`pull_request_target`・`deployment`・`deployment_status` のそれぞれ → 残る | 古い成功と新しい失敗・実行中 → 新しい方が残る。同じ外部の App の同じ名前で、古い check suite に成功・新しい check suite に失敗 → 新しい失敗が残る。最新の check suite の起動イベントが `workflow_dispatch`・`schedule`・値なし → その `CheckRun` は合格の `SUCCESS` でも残らず、古い適格な check suite の成功も残らない（未報告になる） |
| `check_verdict` | `SUCCESS`・`NEUTRAL`・`SKIPPED` で 7 日以内 → 合格。送り手の表の合格の行 | ちょうど 7 日前・時刻なし → 数えない。テストマージコミットにだけ結果がある・head にだけある | 送り手の表の `not_ci` と `refused` の各行。head は合格でテストマージコミットが失敗 → `not_ci` |
| `evaluated_results` | テストマージコミットに結果が 1 つも無い → head の結果を返す | 2 つの必須チェック A・B で、A がテストマージコミットだけに、B が head だけに合格を報告 → テストマージコミットの結果を返し、`protection_stop` は B を未報告として `not_ci` で止める。テストマージコミットの結果が必須でないチェックだけ → テストマージコミットの結果を返す | — |
| `flagged_required`・`required_targets` | `isRequired` が真の名前を集め、規則の必須チェックに足す | 規則と同じ名前は重ねない。`isRequired` が古い check suite の結果にだけある → 名前は残る | 規則に無く、`isRequired` だけで必須と分かるチェックが失敗 → `protection_stop` が `not_ci` |
| `review_verdict` | 規則なし → None。承認の数を満たし変更の要求なし・`reviewDecision` 値なし → None | 承認の数 0 で `CHANGES_REQUESTED` あり → `not_ci` | 承認の不足（`reviewDecision` が `APPROVED` でも）→ `not_ci`。一覧なし・表に無い値 → `unknown`。細かい条件 → `refused` |
| `state_verdict` | `isDraft` 偽で `CLEAN`・`HAS_HOOKS`・`UNSTABLE` → None | `isDraft` 真で `CLEAN` → `not_ci` | `BLOCKED`・`BEHIND` → `not_ci`、`DIRTY` → `base_conflict`、`UNKNOWN`・表に無い値・値なし・`isDraft` 値なし → `unknown` |
| `protection_stop` | すべて通れば None | `direct` で規則なし → 条件 1・3 なしで送る | `strict` で本番の先頭が違う → `TARGET_MOVED`。条件 5 と条件 1 が両方未達 → `refused`。`direct` で `requires_up_to_date` が真 → `STRICT_GUIDE` の `refused`（`method_check` の同じ場合の文と一致する。`QUEUE_GUIDE` を含まない）。テストマージコミットが値なしの応答で、`isDraft` が真 → `not_ci`、`mergeStateStatus` が `DIRTY` → `base_conflict`、どちらでもない（計算中）→ `unknown`。`pin_of` は、テストマージコミットだけが値なしなら None を返さない |
| `GitHub._guarded_read` | ページ 1 つで照会 1 回 | チェック 101 件で 2 ページ。後続のページは先頭のページの SHA で読む | ページの間に `Pin` の 5 つのどれかが変わる → `TARGET_MOVED`。足した保護の項目だけが誤りを返し、部分応答で PR がキューにある → `unknown` で止まり、キューから外す要求を送らない |
| `GitHub._merge_with` | フラグのある送り方で、記録 → 順番を取る → 照会 → 要求の順に打つ。要求の方式が `guard.commit` | フラグの無い送り方は `verify_query` のまま、100 件を超えてもページを読まない（受け入れ条件 9） | 記録を書けない → 照会も要求も送らない。別のマシンの実行が照会と要求の間にマージし、この実行の要求が 405 で断られる（代役は PR をマージ済みにしてから 405 を返す）→ `merge_sha` 付きの `ALREADY_REJECTED` の成功を返し、キューの状態を読まず、拒否として返さない。断られた後に別のマージ先か別の head でマージされている → `refused`。405 でキューあり → `refused`、キューなし → 今の分類。必須の `--method` が `guard.commit` と違う → 記録も要求も無い。要求が 5xx で、その後に承認が取り消される → 送り直しの前の確かめが止め、要求は 1 回だけ。要求が 5xx でも実はマージ済み → 送り直さずに成功。要求が 5xx の後、別のマージ先か別の head でマージされている → `refused` で、成功として返さない。初回の承認検査の後・順番の中の再検査の前に承認が取り消される → `approval_stale` で要求を送らない。順番の中の再検査のコメント取得が 5xx → 順番を放して取り直す。順番の中の照会で、承認したマージ先と head でマージ済み（代役は `potentialMergeCommit: null` を返す）→ `Pin` を作らず、`verify` も呼ばず、要求を送らず `already` の成功、保護の条件で止めない。要求が 5xx の後、承認したマージ先と head でマージ済み → `already`（`ALREADY_SETTLED`）と `merge_sha` を返す。`_merge_with` 自身は突き合わせの記録を書かない（書くのは呼び手の `plain_merge`。下の `plain_merge` の行） |

## マージの後の突き合わせ（`ci_queue_merged`）

満たす決定: 決定 2・決定 4・決定 5、受け入れ条件 7、不変条件 I3

分け方の理由: 4 つの突き合わせ（`base_drift`・`config_drift`・`approval_revoked`・`stale_base`）は、適用前のコミットを 1 回求めて共有する（決定 2）。そのため `config_drift` から「適用前のコミットを受け取って設定を照合する」部分を `config_drift_at` へ切り出し、キューの経路の `config_drift` はその関数を呼ぶ形に変える。キューの経路の読み取りの回数と結果は変わらない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `MergedBasis` | `plugins/ndf/src/ndf/adapters/github_queue.py` | 新設 | `NamedTuple(before: Optional[str], base_ref: Optional[str], merged_at: Optional[str])` | マージの後の PR の事実と、適用前のコミット |
| `merged_basis` | `plugins/ndf/src/ndf/adapters/github_queue.py` | 新設 | `(hub: GitHub, number: int, merge_sha: str, method: str) -> MergedBasis` | 履歴の照会の最初のページに PR のマージ先とマージの時刻を並べ、適用前のコミットと一緒に返す |
| `pre_merge_commit` | `plugins/ndf/src/ndf/adapters/github_queue.py` | 変更 | 変えない | `merged_basis(...).before` を返す |
| `config_drift_at` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(hub: Any, base_ref: str, before: Optional[str], approved: Optional[str]) -> str` | 適用前のコミットの設定の oid を承認した値と照合し、`ok`・`drift`・`unknown` を返す |
| `config_drift` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 変更 | 変えない | `pre_merge_commit` で適用前のコミットを求めてから `config_drift_at` を呼ぶ |
| `stale_base_of` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(hub: Any, before: Optional[str], head: str) -> str` | 適用前のコミットを head が含むかを比較の GET 1 回で照合し、`ok`・`true`・`unknown` を返す |
| `rejection_ids` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(w: Any, merged_at: Optional[str], seen: Sequence[Authored], anchor: int) -> tuple[int, ...]` | `revoked_before` が `yes` と判定したときに、判定に使った却下のコメントの ID を返す |
| `plain_warnings` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(w: Any, basis: MergedBasis, bound: PlainBinding, strict: bool, seen: Optional[Sequence[Authored]], anchor: int) -> PlainFound` | 4 つを突き合わせ、違いか `unknown` の項目だけを載せた `outputs`、注意の文、却下の ID を返す |
| `plain_result` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(number: int, merge_sha: str, found: PlainFound, how: str, note: str = "") -> dict` | `ok` の結果 JSON を組む。`summary` の末尾に注意の文と `note` を添える |

`merged_basis` で、設計書の決定 2 の表に挙がる「マージした主体」を読まない理由: 決定 4 で、マージした主体は経路の判定に使わないと決めており、突き合わせの 4 つの項目も使わない。読み手の無い値を読まない。

`PlainFound` は `NamedTuple(outputs: dict[str, Any], notes: list[str], revoked_by: tuple[int, ...])` で、保存先は `plugins/ndf/src/ndf/ci_queue_merged.py` である。

- `plain_warnings`
  - 事前条件: `w.bound` は承認した値（`--approved-base`・`--approved-head`・`--approved-config`）から組んだ `BoundNow`。PR の今の値から組まない（決定 4 の「打ち直しで使う承認側の値」）
  - 事後条件: `outputs` には `base_drift`・`config_drift`・`approval_revoked`・`stale_base` のうち、違いか `unknown` の項目だけがある。`strict` でなければ `stale_base` を載せない
  - 副作用: `config_oid_at` の GraphQL 1 回、`strict` なら比較の GET 1 回。コメントは `seen` を使い、読み直さない。`seen` は呼び手がマージの後に読んだ一覧である（初回は `plain_merge`、打ち直しは記録を探した一覧）。`seen` が None（読めなかった）なら `approval_revoked` を `unknown` にする

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `merged_basis` | 適用前のコミットを求められない | 履歴の形が方式と合わない・読めない | `_history_page` が None、`GitHubError` | 既定値で続ける（`before` を None） | `config_drift`・`stale_base` が `unknown` | 打ち直すと判定し直す |
| `merged_basis` | マージ先かマージの時刻を読めない | 応答の欠落 | 値なし | 既定値で続ける | `base_drift` が `unknown`、時刻が必要な `approval_revoked` が `unknown` になりうる | 同上 |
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
| `plain_warnings` | 違いが無ければ `outputs` が空 | `direct` では `stale_base` を載せない | 4 つそれぞれの違いで該当するキーだけが載る。読めなければ `unknown`。`seen` が None → `approval_revoked: unknown` |

## 通常のマージの記録と送る順序（`ci_plan.plain_merge`・`ci_queue_merged` の記録）

満たす決定: 決定 4、受け入れ条件 8、不変条件 I1

分け方の理由: 記録の書式と読み方は `ci_queue_merged` に、書く時点の組み立ては `ci_plan.plain_merge` に分ける。書式の関数は文字列とコメントの一覧だけを扱うので、GitHub の代役なしにテストできる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `PlainBinding` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `NamedTuple(approval: int, presentation: int, config: str, method: str, base: str, head: str)` | 記録と引数を照合する 6 つの値。`method` は実際に送る方式（`plan.commit`＝`Guard.commit`）。打ち直しで引数から組むときは `method` を空にし、照合では方式を比べない（下の「方式の照合」） |
| `PlainSend` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `NamedTuple(comment_id: int, created_at: Optional[str], binding: PlainBinding)` | 送信の記録 1 件 |
| `PlainCheck` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `NamedTuple(comment_id: int, binding: PlainBinding, merge_sha: str, outputs: dict[str, Any], revoked_by: tuple[int, ...], send_id: Optional[int], attributed: bool)` | 突き合わせの記録 1 件。`attributed` が偽なら、5xx・不達の後にマージ済みを見つけ、主体を確定せずに書いた記録 |
| `PlainRecords` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `NamedTuple(sends: tuple[PlainSend, ...], checks: tuple[PlainCheck, ...], edited_checks: int, unconfirmed_checks: tuple[Unconfirmed, ...] = (), unconfirmed_sends: tuple[Unconfirmed, ...] = ())` | PR の記録の一覧。`edited_checks` は、実行アカウントが書いた `ndf:merge-check` の記録のうち、REST か GraphQL の編集の情報で編集されたと分かったものの数（本文の承認とマージのコミットは照合しない）。`unconfirmed_checks`・`unconfirmed_sends` は、突き合わせ・送信の記録のうち、編集の情報が返らず編集の有無を確かめられないもの（`Unconfirmed(comment_id: int, created_at: str)`）。監査のキーを `pending` にする条件は「記録の編集の確かめ」の判定の表にある。`edited_checks` が 1 以上なら、`plain_merge` と `plain_reconcile` は `record_edited: true` を返す（設計書の決定 4 の「打ち直しの結果を保証する範囲」）。`unconfirmed_checks`・`unconfirmed_sends` はこのフラグの判定に使わない |
| `render_send` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(b: PlainBinding) -> str` | 送信の記録（マーカー `ndf:merge-send`）の本文 |
| `render_check` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(b: PlainBinding, merge_sha: str, found: PlainFound, send_id: Optional[int], attributed: bool = True) -> str` | 突き合わせの記録（マーカー `ndf:merge-check`）の本文。違いが無ければ「違い無し」の行を書く。`attributed` が偽なら「主体を確定していない」行を書く |
| `edit_targets` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(comments: Sequence[Authored], viewer: Viewer, send_for: Optional[PlainBinding] = None) -> list[dict]` | 編集の情報を読む記録の候補（実行アカウントが書き、REST で編集されておらず、記録のマーカーを含み、承認の証跡のマーカーを含まないコメント）を、`github_rules.comment_edits_of` へ渡す `{"node_id": ...}` の形で返す。`send_for` を渡すと、その 6 つの値と同じ送信の記録だけを返す（送る前の検索）。候補が無ければ空で、呼び手は照会しない |
| `edit_flags` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(edits: Iterable[dict]) -> dict[int, bool]` | `comment_edits_of` の応答を、コメントの ID から「編集されたか」（`lastEditedAt` があるか `includesCreatedEdit` が真）への対応にする |
| `plain_records` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(comments: Sequence[Authored], viewer: Viewer, edited: Mapping[int, bool]) -> PlainRecords` | 実行アカウントが書き、REST と GraphQL の編集の情報の両方で編集されていないと確かめた記録だけを値として読む（前提 3）。編集されたと分かった突き合わせの記録は数だけを `edited_checks` に、`edited` に無い記録は数だけを `unconfirmed_checks` に数え、どちらも値に使わない（「記録の編集の確かめ」） |
| `check_unsettled` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(records: PlainRecords, chosen: Optional[PlainCheck]) -> bool` | 未確認の突き合わせの記録が、`pick_check` の選ぶ最初の記録を変えうるか（「記録の編集の確かめ」の判定の表の 1） |
| `later_unsettled` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(records: PlainRecords, chosen: PlainCheck) -> bool` | `chosen` より後に未確認の突き合わせの記録があるか。真なら `later_unconfirmed: true` を添える（返す値は変えない） |
| `anchor_candidates` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(records: PlainRecords, merged_at: Optional[str], anchor: int) -> tuple[int, ...]` | `anchor` の代わりになりうる未確認の送信の記録の ID（マージより前と確かめられ、`anchor` より新しいもの）。作成の時刻と ID だけで選び、本文の承認の値では絞らない。マージの時刻を読めなければ空 |
| `anchor_unsettled` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(w: Any, records: PlainRecords, merged_at: Optional[str], seen: Sequence[Authored], anchor: int) -> bool` | `anchor_candidates` のどれかを `anchor` に採ると、`revocation` の値か根拠の却下が変わるか（判定の表の 3）。`seen` は読み済みの一覧で、読み直さない |
| `send_unsettled` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(records: PlainRecords, merged_at: Optional[str]) -> bool` | 未確認の送信の記録のうち、マージより後と確かめられないものがあるか（判定の表の 2。`pick_send` と同じ時刻の比べ方） |
| `reusable_send` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(records: PlainRecords, b: PlainBinding) -> Optional[PlainSend]` | 同じ 6 つの値の送信の記録があれば返す（決定 4 の「送信の記録の使い回し」） |
| `pick_check` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(records: PlainRecords, b: PlainBinding, merge_sha: str) -> Optional[PlainCheck]` | 決定 4 の「打ち直しの判定」の 1。`b.method` が空なら方式を除く 5 つの値、空でなければ 6 つの値と、マージのコミットが一致する突き合わせの記録を選ぶ。複数あれば、主体を確定したかを問わず、コメントの ID が最小の記録（最初に書かれた記録）を選ぶ（「返す値と主体の確認の記録の選び方」）。マージの時刻を使わない |
| `later_confirmed` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(records: PlainRecords, b: PlainBinding, merge_sha: str, chosen: PlainCheck) -> dict[str, Any]` | `chosen`（`pick_check` が選んだ記録）より後に保存された、同じ承認とマージのコミットの突き合わせの記録を古い順に照合し、`chosen` で `unknown` か違い無しの項目のうち、後の記録が違い（`approval_revoked`・`stale_base` は真偽値の `True`、`base_drift`・`config_drift` は文字列の `"drift"`）を持つものを集める。値は後の記録の `PlainCheck.outputs` の値をそのまま写し、文字列へ直さない。`outputs` の同じキーと同じ型にして、読み手が 1 つの比べ方で両方を読めるようにするためである（JSON では `true` と `"drift"`）。無ければ空。`plain_merge`・`plain_reconcile` が `outputs.later_confirmed` に載せ、`summary` に「最初の記録の後に、次の違いが確かめられました」と添える |
| `attributed_check` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(records: PlainRecords, b: PlainBinding, merge_sha: str) -> bool` | 同じ承認とマージのコミットに、主体を確定した突き合わせの記録があるか。返す値の選択には使わず、`summary` の主体の説明だけに使う |
| `pick_send` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(records: PlainRecords, b: PlainBinding, merged_at: Optional[str]) -> tuple[Optional[PlainSend], int]` | 決定 4 の「打ち直しの判定」の 2〜4。マージの時刻と比べて、経路の証拠に使う送信の記録と `anchor` を返す。`anchor` は、マージより前と確かめられる送信の記録のうち最も新しいもののコメントの ID で、`revoked_before` がこの ID 以下のコメントをマージの時点にあったとみなすために使う。マージと同じ秒か時刻を読めない記録しか無ければ 0（`anchor` を使わず、承認のコメントの ID と作成の時刻で判定する）。使える記録が無ければ `(None, 0)` |
| `plain_merge` | `plugins/ndf/src/ndf/ci_plan.py` | 新設 | `(args: argparse.Namespace, hub: GitHub, got: Any, rejudge: merge_rejudge.Rejudge, expect_head: str, plan: Plan) -> dict` | 送信の記録を照会の前に書くよう `MergeExpect` を組んで `hub.merge` を送り、成功したら突き合わせて突き合わせの記録を書き、結果を返す |

記録の選び方を `pick_check` と `pick_send` の 2 つに分けた理由: 送信の記録の採否と `anchor` には PR のマージの時刻が必要である。しかし今の `Pull` はマージの時刻を持たず、時刻は `merged_basis` の照会で初めて読む。突き合わせの記録は、マージのコミットの SHA で照合でき、時刻が不要である。そこで、時刻なしの `pick_check` を先に照合し、見つからないときだけ `merged_basis` を読んで、その `merged_at` で `pick_send` を照合する。時刻なしで送信の記録を選ぶと、マージの後に別の実行が書いた送信の記録まで経路の証拠に採ってしまう。その結果、本来は突き合わせない PR に結果を返すことになる。

- `plain_merge`
  - 事前条件: `plan.bound` が真。`args.presentation`・`args.approval`・`args.approved_config` がある（`method_check` が `bound=True` を返すのはこのときだけ）。`got.seen` は、`_approval_of` が承認の照合（`bound_check`）のために読んだコメントの一覧で、None でない（3 つの値がそろい、設定が承認と同じときは必ず読む）
  - 事後条件: マージが成功したら `ok`。保存された記録を確かめられたときは、`outputs` の値は、同じ承認とマージのコミットの突き合わせの記録のうち `pick_check` が選ぶ記録（最初に書かれた記録）の値で、その後の打ち直しが返す値と同じである（「返す値と主体の確認の記録の選び方」）。確かめられないとき（記録を書けない・書いた後の読み取りに失敗した）は、監査のキーを `pending` にし、この実行の判定を `provisional` に載せる。確定値として返さない
  - 送る前のコメント: 送信の記録の使い回し（`reusable_send`）は、`got.seen` から探す。読み直さない。承認の照合と記録の検索で同じ PR の一覧を 2 回読まないためである
  - マージの後のコメント: マージが成功したら、コメントを読み直して `plain_warnings` へ渡す。送る前の一覧（`got.seen`）は使わない。最後の照会からマージの確定までに書かれた却下を拾うためである（決定 2 の読み取りの回数の表）。マージより後の却下は、`revoked_before` がマージの時刻で除く。読み直せなければ、`seen` を None で渡し、この実行の判定の `approval_revoked` を `unknown` にする。このときは既存の記録の有無を確かめていないので、記録を書いた後に全ページを 1 回読んで返す値を決める
  - `anchor`: マージの後に `merged_basis` で読んだ `merged_at` で `pick_send` を照合し、得た値を使う。この実行が書いた送信の記録か使い回した記録が選ばれる
  - 副作用: 送る前に実行アカウントを 1 回読む（記録の書き手を照合するため）。コメントの一覧を `plain_records` に渡すたびに、記録の候補があれば GraphQL の編集の情報を 1 回読む（「記録の編集の確かめ」）。送信の記録 1 件（使い回せば 0 件）、マージの要求、突き合わせの記録 1 件を書く。書いた後のコメントの読み取りは、マージの後に読んだコメントに同じ承認とマージのコミットの突き合わせの記録が無かったときだけ打つ（新しく増えたコメントを 1 回。マージの後に読めなかったときは全ページを 1 回）。既に記録があったときは、返す値が書く前に決まっているので打たない
  - コメントの読み取りの回数: 初回の承認検査（`_approval_of`）で 1 回、送る直前の承認の再検査で試行ごとに 1 回、マージの後に 1 回（それぞれ 100 件を超えるごとに 1 ページ）。マージの後に読んだ一覧に同じ承認の突き合わせの記録が無く、この実行が最初の記録を書いたときだけ、書いた後に新しく増えたコメントを 1 回読む（普通は 1 ページ）。送信の記録の検索には初回の一覧を使い、`plain_merge` は検索のために読み直さない。送る直前の再検査には毎回新しい一覧を使う。初回の一覧を再検査に使い回すと、その後に取り消された承認を見落とすためである

`plain_merge` が送信の記録を `MergeExpect.record_send` のコールバックで渡す理由: 決定 4 は「送信の記録を書く → 送る直前の照会 → 通ったときだけマージの要求」の順序を求める。照会とマージの要求は `GitHub._merge_with` の中で続けて打つ。記録を書く時点もその中に置かないと、`_merge_with` が照会より前に行う確認（`preflight`・方式の選択）の前に書くことになる。その場合、その確認で止まると記録だけが残る。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `plain_merge` | 実行アカウントを読めない | 通信 | `GitHubError` | 止める（送らない） | `unknown` | 打ち直せる |
| `plain_merge` | マージの後にコメントを読めない | 通信 | `GitHubError` | 既定値で続ける（成功を失敗にしない）。この実行の判定の `approval_revoked` を `unknown` にして記録を書き、書いた後に全ページを 1 回読む | 読めれば `pick_check` が選ぶ記録の値。読めなければ監査のキーが `pending`、判定は `provisional` | 打ち直しは保存された記録の値を返す |
| `plain_merge` | 最初の記録を書いた後のコメントを読めない | 通信・権限 | `GitHubError` | 既定値で続ける | `ok` で、監査のキーが `pending`、この実行の判定が `provisional` | 打ち直しは保存された記録（最初に書かれた記録）の値を返す |
| `plain_merge` | 送信の記録を書けない | 通信・権限 | `record_send` の中の `GitHubError` | 止める（照会も要求も送らない） | `unknown` | 打ち直せる |
| `plain_merge` | 突き合わせの記録を書けない | 通信・権限 | `GitHubError` | 既定値で続ける | `ok` で、監査のキーが `pending`、この実行の判定が `provisional`。`summary` に記録を書けなかったことを添える | 打ち直しは「送信の記録だけ」の行で判定し直す |
| `plain_merge` | 先の突き合わせの記録があり、主体を確定した自分の記録の追記を GitHub が拒否した（4xx） | 権限・ロック・利用上限 | `GitHubError` | 既定値で続ける。返す値は先の記録の値のまま | `ok`。自分の判定で確かめた違いを `later_confirmed` に載せ、`check_unsaved: true` を載せる。`summary` に保存できなかったことを添える | 打ち直しは先の記録の値を返し、この実行が確かめた違いは返らないことがある |
| `plain_merge` | 先の突き合わせの記録があり、主体を確定した自分の記録の追記が通信の失敗・時間切れ・5xx で終わった | 通信 | `GitHubError` | 既定値で続ける。返す値は先の記録の値のまま | `ok`。自分の判定で確かめた違いを `later_confirmed` に載せ、`check_save_unconfirmed: true` を載せる（`check_unsaved` は載せない）。`summary` に保存を確かめられなかったことを添える | 打ち直しは先の記録の値を返す。追記が保存されていれば、この実行が確かめた違いも `later_confirmed` で返る |
| `plain_records` | 記録の本文が壊れている・編集されている | 人の編集 | 書式の読み取り・`edited`・`edit_flags` | 数えない | 編集された突き合わせの記録があれば `record_edited: true` | — |
| `plain_records` | 記録の編集の情報が返らない | 照会の応答の欠け | `edited` に ID が無い | 値に使わず `unconfirmed_checks`・`unconfirmed_sends` に数える | 「記録の編集の確かめ」の判定の表の行 1〜3 のどれかに当たれば（各行の前提とする手順の位置で判定する）、監査のキーが `pending` で、`pending_cause` が `unverified`。`record_edited` は付けない | 編集の情報を読めれば確定値を返す |
| `plain_merge`・`plain_reconcile` | 編集の情報の照会が失敗する | 通信・権限 | `comment_edits_of` の `GitHubError` | その一覧のコメントを読めなかったときと同じ | 同じ | 同じ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `render_send`・`render_check`・`plain_records` | 書いた本文を読み直すと同じ値になる | 違いが無い `render_check` は「違い無し」を書き、読み直すと空の `outputs` | 別のアカウント・編集された記録・`ndf:release-approval` を含む本文は数えない。REST の時刻では編集が見えず（作成と同じ秒）、GraphQL の編集の情報で編集されている → 値に使わず `edited_checks` に数える。編集の情報が返らない突き合わせの記録 → 値に使わず `unconfirmed_checks` に数え、`edited_checks` には数えない。`edit_targets` は記録の候補だけを返し、候補が無ければ空。実行アカウントの突き合わせの記録が編集されている → `edited_checks` が 1 で、`plain_reconcile` の返す値に `record_edited: true` が載る。最初の記録が編集され、後の記録が残る → 後の記録の値に `record_edited: true` を添えて返し、初回の確定値としては返さない |
| `reusable_send` | 同じ 6 つの値の記録を返す | 6 つのうち 1 つでも違えば None | — |
| `later_confirmed` | 主体を確定しない記録（`approval_revoked: unknown`）の後に、主体を確定した記録（`approval_revoked: true`）が保存された → `{"approval_revoked": True}`（JSON では `{"approval_revoked": true}`。文字列の `"true"` ではない）。後の記録が `config_drift: drift` → `{"config_drift": "drift"}`。返す `outputs.approval_revoked` は `unknown` のまま | 後の記録が違い無しか `unknown` → 載せない。後の記録が無い → 空 | 後の記録の承認・マージのコミットが違う → 数えない。編集された記録 → 数えない |
| `pick_check` | マージのコミットが一致する突き合わせの記録を選ぶ（時刻なしで照合できる） | 主体を確定しない記録の後に主体を確定した記録が書かれた → 最初の主体を確定しない記録（たとえば `approval_revoked: unknown`）を返し続け、`attributed_check` は真 | マージのコミットが違う突き合わせの記録は選ばない |
| `pick_send` | マージより前の送信の記録のうち最も新しいものと、その ID の `anchor` | 送信の記録がマージと同じ秒だけ・`merged_at` が None → `anchor` 0 で記録を返す | マージより後の送信の記録しか無い → `(None, 0)` |
| `plain_merge` | 記録 → 照会 → 要求 → 突き合わせ → 記録の順に打ち、最初の記録を書いたときだけ、書いた後に新しく増えたコメントを読む。送る前のコメントの読み取りは 0 回で、`got.seen` から記録を探す | 3 回打ち直しても送信の記録は 1 件。同じ承認で 2 つの実行を同時に打ち、どちらも記録なしの一覧を読む → 送信の記録は 2 件、マージの要求は 1 回、打ち直しの結果は 1 件のときと同じ | 記録を書けない → 要求を送らない。突き合わせの記録を書けない → `ok` で、監査のキーが `pending`、この実行の判定が `provisional` に載る。最後の照会の後・マージの時刻より前に却下が書かれる → `approval_revoked: true`。マージの後にコメントを読めず、書いた後の全ページの読み取りは通る → 自分の記録が最初なら `approval_revoked: unknown` を確定値で返す。書いた後の読み取りが失敗する → `pending` と `provisional` で返し、その後の打ち直しは最初の記録の値を返す。先の記録が `approval_revoked: unknown` で、マージした実行が取り消しを確かめ、主体を確定した記録の追記を GitHub が拒否する（4xx）→ `approval_revoked: unknown`・`later_confirmed` に `approval_revoked: true`・`check_unsaved: true` を返す。同じ追記が 5xx で終わる → `check_unsaved` を載せず、`check_save_unconfirmed: true` を返す。同時実行で、後発（`ALREADY_IN_TURN`・`ALREADY_REJECTED`）が先発の突き合わせの記録より先にコメントを読む → 後発は `pending` を返し、判定し直した値を `provisional` にだけ載せる。その後の打ち直しは先発の記録の値を返す。コメントの読み取りの回数: マージの後に読んだ一覧に記録が無く、この実行が最初の記録を書いた → 書いた後に `comments_since` を 1 回（基準は一覧の `created_at` の最大値から 1 秒前）。返った dict を `Authored` に直し、`comment_id` で重ねてから `plain_records` に渡す（同じ ID は新しい内容を使う）。一覧に記録が既にあった → 書いた後の読み取りは 0 回。境界と同じ秒に書かれた先の記録と、`since` で返った編集済みの記録の扱い（数えない）も確かめる。`ndf ci merge` から通すテストで、順番の中でマージ済み（`ALREADY_IN_TURN`）で突き合わせの記録が無い → 書く突き合わせの記録は 0 件。要求が 5xx で、実際にはこの要求でマージが成立し、突き合わせの記録が無い（`ALREADY_SETTLED`）→ `merge_sha` 付きの `already` を返し、主体を確定しない突き合わせの記録を 1 件書く。`ALREADY_SETTLED` で、同じ承認とマージのコミットの主体を確定しない記録が既にある → その値を返し、書く記録は 0 件。`ALREADY_SETTLED` で、マージより後の送信の記録しか無い → 突き合わせない `ok` で、書く記録は 0 件。5xx を受けた実行が主体を確定しない記録に `approval_revoked: unknown` を書き、その後に別の実行が却下の無い主体を確定した記録を書く → 打ち直しは `approval_revoked: unknown` を返し続け、`summary` は主体を確定した記録があることを示す。その後に却下のコメントを削除・編集してから打ち直す → 書いた記録の値（たとえば `approval_revoked: true`）がそのまま返る。要求が 5xx で、別の実行の主体を確定した記録が既にある → `merged_onto` の SHA で `pick_check` がその記録を選び、その値を返し、記録を書き足さない。マージした実行がマージの後にコメントを読んだ時点で、別の実行の主体を確定しない記録（`approval_revoked: unknown`）が既にある → マージした実行も `unknown` を返し、主体を確定した記録を 1 件書く。マージした実行のマージの後の読み取りと書き込みの間に、別の実行が主体を確定しない記録を書く → 書いた後の読み直しで先の記録を選び、`unknown` を返す。その後の打ち直しも同じ値を返す |

## 打ち直しの突き合わせ（`ci_plan.reconcile_merged`）

満たす決定: 決定 4、受け入れ条件 8・9

分け方の理由: キューの記録を探す今の手順の後ろに、通常のマージの記録を探す手順を足す。コメントの一覧は今の `ci_queue.queue_records` が読んだものを使い、2 回読まない（決定 2 の読み取りの回数）。判定は `ci_queue_merged.plain_reconcile` に分け、`reconcile_merged` は経路の振り分けだけにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `reconcile_merged` | `plugins/ndf/src/ndf/ci_plan.py` | 変更 | 変えない | キューの追加の記録が無ければ、同じコメントの一覧から通常のマージの記録を探し、`plain_reconcile` へ渡す。どちらも無ければ None（今と同じ `ok`） |
| `_unreconciled` | `plugins/ndf/src/ndf/ci_plan.py` | 変えない | `(pull: Pull) -> dict` | 経路を決められないときの `ok`（`config_drift`・`approval_revoked` が `unknown`）。今のまま |
| `plain_reconcile` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(w: Any, records: PlainRecords, b: PlainBinding, seen: Sequence[Authored], merge_sha: str) -> Optional[dict]` | 下の順で記録を選び、突き合わせの記録があればその値を `outputs` に載せた `ok`（`metrics.merge: already`）を返す。送信の記録だけなら、判定し直した値を主体を確定しない突き合わせの記録に保存し、保存された記録のうち最初のものの値を返す（保存できなければ `pending`）。通常のマージの経路と決まらなければ None |
| `plain_unreconciled` | `plugins/ndf/src/ndf/ci_queue_merged.py` | 新設 | `(number: int, merge_sha: str, strict: Optional[bool]) -> dict` | 通常のマージの経路と決まった後に読めなかったときの `ok`。監査のキー（`base_drift`・`config_drift`・`approval_revoked`、`strict` が真か None なら `stale_base` も）を `pending` にし、同じキーの `unknown` を `provisional` に入れる。記録は書かない（読めない間の `unknown` を保存しないため） |

打ち直しで読めなかったときの結果を、経路を決められたかで分ける。コメントか実行アカウントを読めない時点では、記録を探せないので、キューの経路か通常のマージかを区別できない。共有の `_unreconciled` を 4 項目へ変えると、キューの経路を打ち直した利用者にも、今は返らない `base_drift` と `stale_base` が返る。受け入れ条件 9（`merge-queue` の動きは変わらない）に反するので、次のように分ける。

| 読めなかった時点 | 返すもの | 理由 |
| --- | --- | --- |
| コメントか実行アカウントを読めない（経路を決める前） | 今の `_unreconciled(pull)` のまま（`config_drift`・`approval_revoked` が `unknown`）。`summary` は今と同じく、記録を読めず突き合わせられなかったことを示す | 経路が分からず、キューの経路の結果を変えない（受け入れ条件 9）。通常のマージの利用者も、`unknown` と `summary` で突き合わせられなかったことを知り、打ち直せる |
| 通常のマージの記録が見つかった後に、承認した設定を読めない | `plain_unreconciled(..., strict=None)`（4 項目が `pending`、`provisional` に 4 項目の `unknown`） | 経路が通常のマージと決まっているので、決定 4 の表の 4 項目を未確定として返す |
| 通常のマージの記録が見つかった後に、マージの後の事実（`merged_basis`）か設定（`config_oid_at`）か比較を読めない | `plain_warnings` が、読めなかった項目だけを `unknown` にする | 決定 2 と同じ |

方式の照合: 打ち直しでは、記録の方式を `--method` と比べない。初回は `--require-method` の無い `--method` を無視し、設定の `merge.commit` を送って記録する。そのため、`--method` を省いた呼び出しや、設定と違う値を渡した呼び出しを打ち直すと、引数の方式が記録と食い違う。食い違いで記録を見落とすと、初回に保存した `approval_revoked` や `base_drift` を利用者が受け取れない。方式は承認した設定（`--approved-config` の版）の `merge.commit` で一意に決まるので、承認した設定が同じ記録なら方式も同じである。そこで、照合は承認・提示・承認した設定・マージ先・先頭の 5 つで行い、方式は選んだ記録から取る。履歴の照会（`merged_basis`）の方式と、送信の記録がマージより前かの判定は、別の必要として扱う。履歴の照会には方式が必要だが、方式は送信の記録に写してある（実行アカウントが書き、編集されていない記録だけを数える）。そこで、履歴の照会には候補の送信の記録の方式を使い、設定は読まない。送信の記録がマージより前かは、その照会で得たマージの時刻で決める。設定は、経路の証拠に使う送信の記録が決まった後に 1 回だけ読み、`strict` かを決める。そのとき、設定の `merge.commit` が記録の方式と違えば、その記録を数えない（人が書き換えた記録を経路の証拠にしない）。この順なら、マージより後の送信の記録しか無い PR では設定を読まず、設定を読めないときでも、時刻で対象外と決まった PR に 4 項目の `unknown` を返さない。

`plain_reconcile` の手順（記録の選び方とマージの時刻の出どころ）:

0. `records` は、`queue_records` が読んだ一覧（`seen`）を、`plain_merge` と同じ「記録の編集の確かめ」の手順で `plain_records` に通したもの（候補があれば GraphQL の照会が 1 回）。下の 1 の早期リターンより先に、「記録の編集の確かめ」の判定の表の 1 を当てる。`pick_check` の結果で `check_unsettled` が真なら、記録を書かずに `pending` を返し、ここで終える。判定の表の 2 は、None を返す手前の 2 と 5 で当てる
1. `pick_check(records, b, pull.merge_sha)` で突き合わせの記録を探す。`b.method` は空で、方式を除く 5 つの値で照合する。時刻は使わない。見つかれば、その値を返す。ほかの読み取りはしない
2. 見つからず、方式を除く 5 つの値が一致する確かめた送信の記録が 1 件も無いときは、次のとおりにする。未確認の送信の記録も無ければ、None を返す（今と同じ `ok`）。未確認の送信の記録があれば、方式を空にした `merged_basis` を 1 回読み、その `merged_at` で `send_unsettled` を判定する（判定の表の下の比較の表）。真なら記録を書かずに `pending` を返し、偽なら None を返す
3. 候補の送信の記録のうち、コメントの ID が最大のものの方式を、履歴の照会の方式にする。方式がこれと違う候補は除く（同じ承認した設定の記録なら方式は同じなので、違うのは書き換えられた記録だけである）
4. 3 の方式で `merged_basis` を 1 回読む。マージの時刻（`merged_at`）は、この応答の PR の項目から得る
5. `pick_send(records, b, basis.merged_at)` で、経路の証拠に使う送信の記録と `anchor` を決める。確かめた送信の記録がマージより後にしか無ければ、None を返す前に、4 の `merged_at` をそのまま使って `send_unsettled` を判定する（読み直さない）。真なら記録を書かずに `pending` を返し、偽なら None を返す（決定 4 の「打ち直しの判定」の 4）。経路の証拠を得たときは、同じ `merged_at` と `anchor` で `anchor_unsettled` を判定し、結果（保留するか）を持っておく。ここでは返さない。ここまで設定を読まない
6. 承認した設定のファイル（`--approved-config` の版）を 1 回読み、`strict` かを決める。読めなければ、記録を書かずに `plain_unreconciled(..., strict=None)` を返し、ここで終える。返す `ok`（`metrics.merge: already`）は、監査の 4 項目が `pending` で、`provisional` に 4 項目の `unknown` が入る。設定の `merge.commit` が 5 で選んだ記録の方式と違えば、その記録を数えず None を返す
7. 4 で読んだ `basis` をそのまま `plain_warnings` へ渡す。適用前のコミットとマージの時刻のために履歴を読み直さない。コメントは記録を探した一覧（`seen`）を使う
8. 5 で持っておいた `anchor_unsettled` が真なら、7 の判定を記録に書かず、適用される監査のキーをすべて `pending`・`pending_cause` を `unverified` にし、7 の判定を `provisional` に載せて返す（判定の表の 3）。6 の設定の読み取りと方式の照合、7 の判定は、保留するときも省かない。`provisional` に載せる値も、`strict` かと方式を確かめたうえで求めるためである。偽なら、7 の判定を、主体を確定しない突き合わせの記録（`PlainCheck.attributed = False`）に書く。書いた後は、`plain_merge` と同じ「返す値と主体の確認の記録の選び方」の手順 2（基準の時刻・`comments_since`・ID で重ねる）で新しく増えたコメントを読み、`pick_check` が選ぶ記録の値を返す。書けない・書いた後に読めないときは、監査のキーを `pending` にし、7 の判定を `provisional` に載せる。6 で設定を読めないときは 6 で返しているので、ここへは来ない

- `reconcile_merged`
  - 事後条件: 承認側の値は `--approved-base`・`--approved-head`・`--approved-config` から取る。`pull.base_ref`・`pull.head_sha` から組まない。今のキューの経路の `BoundNow` の組み立ては変えない
  - 副作用: 送信の記録だけで経路の証拠の記録があるときは、主体を確定しない突き合わせの記録を 1 件書き、書いた後に新しく増えたコメントを 1 回（普通は 1 ページ）読む。送信の記録だけのときに、`merged_basis` の照会を 1 回（`rebase` は 100 コミットごとに 1 ページ）読む。方式は送信の記録から取る。マージより後の送信の記録しか無いときも、`merged_basis` の 1 回は読む（時刻が無いと前後を決められない）。承認した設定のファイル（`--approved-config` の oid の blob）は、`pick_send` が経路の証拠の送信の記録を返したときだけ 1 回読む。マージより前と確かめられる記録のほか、マージと同じ秒か時刻を読めない記録だけがあって `anchor` を 0 にする場合（決定 4 の「打ち直しの判定」の 3）も読む

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `reconcile_merged` | コメントか実行アカウントを読めない | 通信 | `GitHubError` | 既定値で続ける。経路を決めない | 今の `_unreconciled(pull)` の `ok`（`config_drift`・`approval_revoked` が `unknown`。キューの経路と同じ） | 打ち直せる |
| `plain_reconcile` | 承認した設定を読めない | 通信・blob が無い | `GitHubError`・値なし | 既定値で続ける。記録は書かない | `plain_unreconciled(..., strict=None)` の `ok`（監査の 4 項目が `pending`、`provisional` に 4 項目の `unknown`） | 打ち直せる。読めるようになれば判定し直して保存する |
| `plain_reconcile` | 判定し直した値を記録に書けない・書いた後に読めない | 通信・権限 | `GitHubError` | 既定値で続ける | `ok` で、監査のキーが `pending`、判定した値が `provisional` | 打ち直せる。書けていれば次の打ち直しはその記録の値を返す |
| `plain_reconcile` | 判定し直しで取り消しが見つからない | 却下のコメントが削除されたかもしれない | `revoked_before` が `no` | `unknown` にする（決定 4 の表） | `approval_revoked: unknown` | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `reconcile_merged` | 突き合わせの記録がある PR で初回と同じ `outputs` を返し、マージの要求を送らない | 1 回目が 405、2 回目でマージした PR で 2 回目の記録を選ぶ。承認したマージ先と実際が違う PR で `base_drift` | 記録が無い PR（規則の無い `strict` の fast-forward・画面のマージ）では今の `ok`。コメントか実行アカウントを読めない → キューの経路の PR でも通常のマージの PR でも、今の `_unreconciled` と同じ 2 項目の `unknown`（`base_drift`・`stale_base` は載らない） |
| `plain_unreconciled` | 監査のキーが `pending` で、`provisional` に `unknown` が入る。`strict` が偽なら `stale_base` を載せない | `strict` が None → `stale_base` も `pending` で、`provisional` に `stale_base: unknown` | — |
| `plain_reconcile` | 記録の値をそのまま載せる。却下を後で編集・削除しても変わらない。突き合わせの記録があれば `merged_basis` を読まない。初回に `--require-method` の無い `--method` を設定と違う値で渡した（または省いた）呼び出しを打ち直すと、初回の `outputs` が返る | 送信の記録だけ → `merged_basis` を 1 回読み、その `merged_at` で記録を選び、同じ `basis` で判定し直す（履歴の照会は 1 回）。取り消しが無ければ `approval_revoked: unknown`。判定した値を主体を確定しない記録に 1 件書き、書いた後の読み取りで選んだ記録の値を返す。その後に却下のコメントを削除・編集して打ち直しても、記録の値が返り、記録は書き足さない。書けない・書いた後に読めない代役 → `pending` と `provisional` | マージと同じ秒の送信の記録しか無い → `anchor` 0 で経路の証拠に使い、承認した設定を 1 回読んで `strict` かと方式を確かめ、判定し直す。マージより後に書かれた送信の記録しか無い → None（突き合わせない）で、設定を読まない。マージより後の送信の記録しか無く、設定の読み取りが失敗する代役 → 設定を読みに行かず None。マージより前の記録があり、承認した設定を読めない → 監査のキーが `pending` で、`provisional` に 4 項目の `unknown`。記録は書かない。設定の `merge.commit` が記録の方式と違う → None |

## 結果の組み立て（`ci_cli._send_merge`・`_Reading`）

満たす決定: 決定 1・決定 2、受け入れ条件 1・7

分け方の理由: `_send_merge` は送り方で振り分けるだけにし、フラグのある送り方は `ci_plan.plain_merge` へ渡す。キューの経路（`ci_plan.queue_merge`）と同じ置き方である。`_Reading.merged` は変えない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_send_merge` | `plugins/ndf/src/ndf/ci_cli.py` | 変更 | 変えない | `plan.bound` なら `ci_plan.plain_merge` を返す。ほかは今と同じ |
| `_Reading` | `plugins/ndf/src/ndf/ci_cli.py` | 変更 | 欄を足す: `seen: Optional[list[Authored]] = None` | `_approval_of` が承認の照合のために読んだコメントの一覧。`plain_merge` が送信の記録を探すときに使い、読み直さない |
| `_approval_of` | `plugins/ndf/src/ndf/ci_cli.py` | 変更 | 返り値に読んだ `seen` を足す | `_merge` は返った `seen` を `_Reading` に入れてから `_send_merge` へ渡す |
| `_Reading.expect` | `plugins/ndf/src/ndf/ci_cli.py` | 変更 | 引数を足す: `guard: Optional[Guard] = None`、`record_send: Optional[Callable[[], Optional[MergeOutcome]]] = None` | 足した 2 つを `MergeExpect` へ渡す |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_send_merge` | フラグのある送り方の失敗 | 上の各構成要素 | `ci_plan.plain_merge` | 呼び出し元へ返す | `plain_merge` の結果のまま | 各構成要素のとおり |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_send_merge` | `bound` の `Plan` で `plain_merge` を通り、`merge.commit` の方式でマージし終了コード 0。管理者の迂回を呼ばない（受け入れ条件 1） | フラグの無い `Plan` は今の `hub.merge` の経路 | — |

## 手順書と確定仕様

満たす決定: 決定 1・決定 2、受け入れ条件 10

分け方の理由: 文書の変更は、コードの関数に下ろさない。書き換える内容は設計書の構成要素の表にある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/skills/release/references/release-workflow.md` | `direct` と保護のある `strict` を断ると書いた記述を消す。`outputs` に `base_drift`・`config_drift`・`approval_revoked`・`stale_base` が載ったら、値と意味を利用者へ知らせると定める。`check_unsaved` が `true` なら、`later_confirmed` の違いを知らせたうえで、GitHub がその追記を拒否したため PR の記録に保存されておらず、打ち直しでは返らないことがあると知らせると定める。`check_save_unconfirmed` が `true` なら、`later_confirmed` の違いを知らせたうえで、その追記を保存できたかを確かめられなかったことを知らせ、保存されなかったとは書かないと定める。`later_confirmed` が載ったら、最初の記録の後に違い（たとえば承認の取り消し）が確かめられたことを、`outputs` の違いと同じく利用者へ知らせると定める。値が `pending` なら、マージは済んだが監査の結果が未確定であることを知らせ、`provisional` の値を未確定として示し、同じコマンドを打ち直すと定める。打ち直しは 1 回の報告につき 2 回までとする。2 回目の打ち直しも `pending` なら、それ以上打たずに未確定のまま報告を終える。そのときに利用者へ知らせる内容は、応答の `pending_cause` で次のように分ける。どの場合も、監査が未確定であることと `provisional` の値は必ず知らせる。`pending_cause` が `write_failed`（GitHub が記録の書き込みを拒否したと確かめた）なら、監査の記録を PR に保存できなかったことを知らせる。GitHub が返した拒否の理由（権限が無い・PR がロックされている・API の利用上限など）を応答から確認できる場合は、その理由と対応を案内する。理由を確認できない場合は、GitHub が書き込みを拒否したことだけを伝え、原因を推測して書かない。原因を取り除いた後に同じコマンドを打つと、記録を保存して確認できれば確定した値が返ると添える。記録の書き込み権限が戻らない利用先では、打ち直しても `pending` が続き、コメントの読み取りと書き込みの API の呼び出しだけが増えるためである。`pending_cause` が `save_unconfirmed`（書き込みの応答が途切れたか、書いた後のコメントを読めず、保存の成否が分からない）なら、記録を保存できたかを確かめられなかったことを知らせる。記録は保存されているかもしれないので、保存できなかったとは書かず、書き込み権限の確認も案内しない。打ち直しでは PR に保存された記録を探すと添える。同じ承認とマージのコミットに対応し、実行アカウントが書いた未編集の記録を確認できれば、その記録に基づく確定値が返る。記録を確認できなければ、再び `pending` が返ることがある。`pending_cause` が `unverified`（PR にある監査の記録が編集されていないことを確かめられなかった）なら、記録は PR にあるが確かめられなかったことを知らせ、書き込み権限の案内はしない。時間を置いて同じコマンドを打てば確定した値が返ることがあると添える。`pending_cause` が無い（コメントを読めないなど、原因を特定できない）なら、監査が未確定であることと `provisional` の値だけを知らせ、原因や直し方を推測して書かない。`record_edited` が `true` なら、監査の記録が編集されたため、最初に返した結果と違う場合があることを知らせる。`later_unconfirmed` が `true` なら、後から保存された監査の記録の一部を確かめられず、後から確かめた違い（`later_confirmed`）とマージの主体の確認が欠けている場合があることを知らせる。確定した値として扱ってよいのは `pending` でない応答だけで、打ち直しが記録を見つけるか、判定し直した値を記録に保存できたときに返ると書く。記録の書き込みに失敗した場合や画面の操作でマージされた場合は、打ち直しても保存された記録が無いことがあり、そのときは打ち直しがその時点の情報で判定し直すと書く |
| `docs/specifications/ndf-release-approval-from-settings.md` | 断ると書いた記述を消し、次の 3 つを書く。(1) 送信前に確認する条件（決定 6 の 5 つの条件と決定 5 の本番の先頭）。(2) 最後の照会からマージの確定までに起きる変更のうち、事前に防げないもの（規則や必須レビューの変更、承認の取り消し、設定の変更など）。(3) マージの後に検出して返す差分（`base_drift`・`config_drift`・`approval_revoked`・`stale_base`）と、その時点でも判定できない項目（`unknown` になる場合と、事後にも確かめない規則や必須レビューの変更）。利用者が、最後の照会の後の変更まで防げると読まないようにするためである（受け入れ条件 10）。あわせて、打ち直しの結果が初回と同じになるのは記録のコメントが編集も削除もされていない間であることと、記録が編集されると `record_edited` で知らせるが、削除は検知できないことを書く。また、記録のコメントで `issue_comment` の `created` の workflow が起動し、該当する workflow が N 本ならマージ 1 回につき 2N 件の実行が増えること、記録のマーカー（`ndf:merge-send`・`ndf:merge-check`）、増分を避ける設定が `merge.actor: human` だけであることを書く（設計書の決定 4 の「利用先が選ぶときの判断の条件」） |
| `docs/specifications/ndf-ci-merge-queue-self-check.md` | `config_drift`・`approval_revoked` を通常のマージでも使うことと、`config_drift_at` の共有を書く |

文言を固定するテストは書かず、レビューで読んで確かめる。
