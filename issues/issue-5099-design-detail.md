# #5099 の詳細設計: 検査の構成が無い merge queue のリポジトリでも、承認済みの PR を手動マージなしで出す

設計書 [issue-5099-design.md](./issue-5099-design.md) の構成要素と構造を、ファイルと関数の粒度へ下ろした文書である。読み手は実装する人とコードレビュー担当で、要る構成要素の小見出しだけを引いて読む。要求は [issue-5099-requirements.md](./issue-5099-requirements.md) にある。

別ファイルにした理由は、新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるためである。新設の関数は 5 つのモジュールで数十個あり、シグネチャを変える関数は `ci_plan._queue_plan` と `merge_approval.render_enqueue` である。

この文書は、実装を終えた後の姿を書く。変える前の振る舞いは「これまで」と書いて区別する。3 つの条件・変更 A と B・B1〜B6・「設定を変えうる」の判定は、設計書の「今の姿」「入出力のコントラクト」「決定の記録」にある。

この文書で使う語は次のとおりである。

- **A・B・B1〜B6・R1〜R4**: A・B は設計書「変更の単位」の 2 つの変更、B1〜B6 は同「B の適用条件」の 6 条件、R1〜R4 は同「この設計が保証しないこと」の 4 つの場合である。条件 (1)〜(3) と「3 つの条件」は、設計書「今の姿」の表の条件である
- **固定先**: 組織のルールセットが SHA で固定する検査のコピー（`ndf-release-queue-check.yml`）を置く、組織の別のリポジトリ（設計書「固定先のコピー（B）」）
- **停止の種類**: `refused`・`transient`・`precondition`・`github`・`ci_pending`・`approval_stale` の意味は、設計書「入出力のコントラクト」の表にある
- **追加の記録・結び付け・追加時刻**: 追加の記録は、PR をキューへ入れる前に書く記録（`ndf:merge-queue-enqueue`）である。結び付けは、入れた項目と承認を結ぶ記録（`ndf:merge-queue-entry`）である。追加時刻は、項目がキューへ入った時刻（GitHub の `enqueuedAt`）である。「入れる」「投入」「追加」は、キューへ入れる同じ操作の呼び方である
- **自己外し**: NDF が自分の項目をキューから外すことである。外す理由は、外す要求の前に、外した記録（`ndf:merge-queue-removal`）へ書く。外す要求の成否は、この記録に入らず、既存の除外の記録（意図と結果）にある
- **経路**: 断りが無ければ、検査の経路（`CHECKED`・`SELF`）を指す。許可の取り方（`design_gate`・`release_gate`・`chat`）は「許可の経路」と書く
- **稼働状況**: GitHub Actions の公開の稼働状況（障害が起きていないか）である

次の 3 点は、設計書とコードを読み合わせて決めた。最初の 2 点は設計書の側も同じ変更で直した。

| 項目 | 詳細設計での決め方 |
| --- | --- |
| 設計書の触るファイル | 設計書の「設計の結果」には、記録の書式を持つ `core/merge_approval.py`、ルールセットの許可の記録を持つ `core/ruleset_permission.py`（新設）、上限の値を持つ `contracts/limits/release.dispatch-retry.json` が無かった。「設計の結果」へ足した |
| 外した記録の読み方 | 設計書の「再投入の数え方」は「直近の追加の記録の追加時刻」と書いていたが、追加の記録は追加時刻を持たない。結び付けの記録（`ndf:merge-queue-entry`）の追加時刻で読む。設計書の側を直した |
| 外す結果の扱いを変える範囲 | 設計書の手順 1 は、`ci_plan.bound_check` が外す結果を見て停止の種類を決めるとだけ書き、経路を限っていない。詳細設計では、NDF だけで照らす経路に限らず、キューの検査を使う経路にも当てる。外せていないのに「承認を取り直す」と返すと、承認が失効した PR がキューに残るためである。受け入れ条件 7 の既存のテストのうち、外す要求の失敗を `approval_stale` と期待するものがあれば、期待値を直す |

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
plugins/ndf/
├── src/ndf/
│   ├── ci_cli.py                      # 変更: サブコマンド queue-setup を足す。失効の経路・マージ済みの入口・経路の受け渡しを変える
│   ├── ci_plan.py                     # 変更: 経路を Plan に持たせる
│   ├── ci_queue.py                    # 変更: NDF だけで照らす経路・マージ後の照合
│   ├── ci_setup.py *                  # ndf ci queue-setup
│   ├── core/
│   │   ├── merge_method.py            # 変更: 経路の選択
│   │   ├── merge_approval.py          # 変更: 追加の種類（kind）と外した記録
│   │   └── ruleset_permission.py *    # ルールセット変更の許可の記録（純粋）
│   └── adapters/
│       ├── github_queue.py            # 変更: キューの項目・変更ファイル・マージ前のコミットの読み取り
│       └── github_rules.py            # 変更: ルールセットの読み書き・コメントの編集情報
├── contracts/
│   ├── limits/release.dispatch-retry.json   # 変更: 自己外しの上限などを足す
│   ├── schemas/limits.schema.json           # 変更: 上の値の型
│   └── schemas/io/ci.args.schema.json       # 変更（ci_cli の引数から生成する）
├── skills/release/references/release-workflow.md   # 変更: 手順の書き換え
└── tests/
    ├── adapters/test_ci_cli_target.py・test_github_rules.py・test_github_merge.py・test_merge_queue.py・test_ci_cli_queue_check.py   # 変更
    ├── adapters/test_ci_cli_queue_self.py *
    ├── adapters/test_ci_cli_queue_setup.py *
    └── core/test_ruleset_permission.py *
```

依存の向き: `ci_cli` → `ci_plan`・`ci_queue`・`ci_setup` → `core`・`adapters` の一方向で、循環は無い。`ruleset_permission` は標準ライブラリだけを読む純粋な層で、`merge_approval` の記録の書式と同じ層に置く。`github_queue` は `github` を最上位で読まない（既存の約束。`github` がこのモジュールを読むため）。そのため、キューの読み取りが使う上限のページ数（`merge_queue.QUEUE_PAGES`）は、呼び手の `ci_queue` が引数で渡す。型の関係は設計書の「構造」を指し、ここでは描き直さない。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `src/ndf/core/merge_method.py` | 変更 | キューの検査を使える構成かで経路を選ぶ | `adapters.github_rules` | モジュール | 新設: `queue_route`、定数 `CHECKED`・`SELF`。削除: `queue_refusal` |
| `src/ndf/ci_plan.py` | 変更 | 経路を決めて `Plan` に持たせ、失効した投入済みの PR の外し方と止め方を 1 か所にまとめる | `merge_method`・`ci_queue`・`github_queue` | `Plan` | 新設: `expire_entry`。変更: `_queue_plan`・`bound_check` |
| `src/ndf/adapters/github_queue.py` | 変更 | キューの項目・先行 PR の変更ファイル・マージ前のコミットを読む | `github_merge`・`github_pulls` | モジュール | 新設: `queue_items`・`pull_files`・`may_change`・`config_oid_at`・`pre_merge_commit` |
| `src/ndf/core/merge_approval.py` | 変更 | 追加の記録に種類を持たせ、外した記録を足す | （既存のまま） | モジュール | 新設: `render_removal`・`removal_total`・`enqueue_kind`・`counted_enqueues`。変更: `render_enqueue`・`_record_of`・`QueueEnqueue`・`QueueRecords` |
| `src/ndf/ci_queue.py` | 変更 | NDF だけで照らす経路でキューへ入れて出し、マージ後に照合する | `merge_approval`・`github_queue`（`ci_plan` から読まれる側で、`ci_plan` は読まない） | `Waiting` | 新設: `merge_self`・`earlier_entries`・`_wait_clear`・`_enqueue_self`・`_after_check`・`_self_dequeue`・`_merged_result`・`config_drift`・`revoked_before`・`_pending_again`。変更: `merge_bound`・`await_queue`・`_Enqueuer`・`requeue_check`・`Waiting` |
| `src/ndf/core/ruleset_permission.py` | 新設 | ルールセット変更の許可の記録の書式・識別子・信用の判定 | 標準ライブラリだけ | モジュール | `ruleset_digest`・`change_id`・`rules_hash`・`render_presentation`・`render_permission`・`render_ruleset_intent`・`render_applied`・`parse_ruleset_record`・`trusted_permission`・`trusted_record` |
| `src/ndf/adapters/github_rules.py` | 変更 | ルールセットの読み書きと、コメントの編集情報・書き手の権限を読む | `ruleset_permission`・`github`（`hub` を引数で受ける） | モジュール | 新設: `ruleset_path`・`read_ruleset`・`find_rulesets`・`ruleset_reach`・`put_ruleset`・`with_rules`・`comments_since`・`comment_edits_of`・`is_admin`・`workflow_reach` |
| `src/ndf/ci_setup.py` | 新設 | `ndf ci queue-setup` の読み取り・提示・回答・適用 | `ruleset_permission`・`github_rules`・`merge_method`・`github_queue` | モジュール | `add_queue_setup`・`queue_setup`・`resolve_target`・`survey`・`change_a`・`change_b`・`b_unmet`・`present`・`answer`・`apply`・`_resume`・`_save_before` |
| `src/ndf/ci_cli.py` | 変更 | サブコマンドを登録する。失効の経路を `expire_entry` へ寄せ、マージ済みの入口から照合へ進め、経路を `Waiting` へ渡す | `ci_setup`・`ci_plan`・`ci_queue` | モジュール | 変更: `_parser`・`_before_reading`・`_numbered_target`・`_send_merge`・`_queue_merge`。削除: `_dequeue_queued` |

## 経路の選択（`core/merge_method.py`・`ci_plan.py`）

満たす決定: 決定 1、決定 5。受け入れ条件 1、7、8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `queue_route` | `core/merge_method.py` | 新設 | `(rules: Sequence[dict], actions_app_id: Optional[int], workflow_text: Optional[str]) -> str` | `queue_checkable` が空なら `CHECKED`、欠けがあれば `SELF` を返す |
| `queue_refusal` | `core/merge_method.py` | 削除 | — | これまで構成の欠けを `refused` の理由にしていたのは、この関数を呼ぶ `_queue_plan` だけだった。この設計では欠けを止める理由にしないため、関数ごと消す（後方互換は求めない） |
| `_queue_plan` | `ci_plan.py` | 変更 | `(args: argparse.Namespace, hub: GitHub, pull: Pull, pair: ConfigPair, commit: str) -> tuple[Plan, Optional[dict]]` | これまでは条件の欠けを `refused` にしていた。この設計では欠けを `Plan(queue=True, route=SELF)` で返し、`refused` にするのは、入口の条件（`--presentation` か `--approval` が無い呼び出し）・規則を読めないとき・`rule_refusal` の 3 つだけにする |
| `expire_entry` | `ci_plan.py` | 新設 | `(hub: GitHub, pull: Pull, approval: int, why: str, entry_at: Optional[str] = None) -> Expiry` | 承認が失効した PR の項目を、結び付けを確かめて外し、外した結果を返す。失効を見つける 3 つの経路（下の表）が共有する |
| `bound_check` | `ci_plan.py` | 変更 | （変えない） | これまでは外す結果によらず `approval_stale` を返していた。この設計では `expire_entry` を呼び、結果で止め方を分ける |

- `_queue_plan`
  - 事前条件: `method_check` が `merge.method` を `merge-queue` と読み、`args.approved_config` を受けている
  - 事後条件: `args.approval` か `args.presentation` が無ければ `refused`（停止理由に足りない引数）。それ以外で `queue_route` が `CHECKED` なら `Plan(queue=True, route=CHECKED)`、`SELF` なら `Plan(queue=True, route=SELF)`
  - 副作用: 規則の一覧・`workflows` の規則が指す定義・Actions のアプリの ID を読む（これまでと同じ）
- `expire_entry`
  - 事前条件: `approval` は呼び手が今の有効な承認として持つ回答の ID。型 `Expiry` は `dequeue: str`（`github_merge` の定数の値）と `stale: bool`（`approval_stale` にしてよいか）を持つ
  - 事後条件: NDF がキューへ入れたと確かめられる項目だけを外す。自動で片付けるのは NDF が作ったものだけだからである。呼び手は外す前に、今のキューの項目の追加時刻を GitHub から読んで渡す（`await_queue` の監視経路は、監視を始めた項目の追加時刻を渡す）。項目と承認の結び付け（`merge_approval.entry_binding`）は、この追加時刻で引く。結果は上から順に次のとおり決める。マージ済みかとキューにあるかは、3 つの経路とも最後に読み直した PR の状態で決める（`settled_result`）。

    | 今の項目の状態 | 結果 | 外すか |
    | --- | --- | --- |
    | PR がマージ済み | `merged` | 外さない。マージされた PR もキューには無いので、キューに無いかより先に見る |
    | PR がマージされずにキューの外にある | `not_queued` | 外さない |
    | 追加時刻を読めなかった（照会の失敗、GitHub が追加時刻を返さない） | `failed` | 外さない。結び付けを引けないため |
    | 結び付いた承認が `approval` と違い、その承認が今も有効（新しい承認で投入された項目） | `superseded` | 外さない |
    | 結び付けの記録が無い（利用者が GitHub から入れた項目か、NDF が入れた後に結び付けを書く前に止まった項目） | `origin_unknown` | 外さない。投入元を確かめられないため |
    | 監視を始めた項目と、今の項目の追加時刻が違う | `entry_changed` | 外さない。別の承認で入れ直された項目を、古い実行が外さないため |
    | 上のどれでもない（`approval` か失効した承認に結び付いた項目） | `merge_approval.dequeue_recorded` の結果 | 外す |

    この設計では、次の 2 つの場合だけ、結び付けの記録が無い項目も外す。
    - コメントを読めないまま待ちの期限が来た場合で、監視してきた項目を NDF が入れたと確かめ済みのとき（この実行の投入の応答か、自分の承認の結び付けで確かめた。追加の記録の時刻が追加時刻の直前にあるだけでは NDF の投入とみなさない）
    - 承認に結び付かない旧来の経路（`--approval` の無い `ndf ci merge`）。この経路はこれまで結び付けを書かずにキューへ入れていた。承認の無い PR を本番へマージさせないため、これまでどおり外す。ただし追加時刻を読めなかった場合は、ほかの経路と同じく外さずに `failed` で打ち直しを案内する

    外す要求は、どの経路も今の項目の追加時刻が分かるときだけ送る（`ci_queue_expiry.dequeue_matched`）。外せなかった失効の `next` は、外そうとした項目の追加時刻を `--queued-at` で引き継ぎ、打ち直した時点で項目が差し替わっていれば外さずに `entry_changed` を返す。承認の証跡が無い PR（`--production-gate` の経路）も、外せたと確かめられなければ `transient` で PR がキューに残り得ることと打ち直しを返す。投入元を確かめられない項目を見守るだけの待ちは、失効・期限でも外さず、キューを出ても入れ直さない

    `stale` は `removed`・`not_queued`・`superseded` のとき真で、それ以外（`failed`・`origin_unknown`・`entry_changed`・`merged`）は偽である。`origin_unknown` で止まるときは `transient` にし、PR がキューに残っていて承認の取り直しを待たずにマージされ得ることと、キューの画面で PR を確かめ、外すなら GitHub で外してから同じコマンドを打ち直す手順を返す
  - 副作用: 外す要求と、既存の意図・結果の記録
- `bound_check`
  - 事後条件: PR がキューにあって承認が失効していたとき、`expire_entry` の `stale` が真なら `approval_stale`、偽なら `transient`

失効を見つける経路は 3 つあり、どれも外した結果を見ずに止めていたため、`expire_entry` を共有する。

| 経路 | これまで | この設計では |
| --- | --- | --- |
| `ci_plan.bound_check`（承認の失効） | 外す結果によらず `approval_stale` | `expire_entry` の結果で `approval_stale` か `transient` |
| `ci_cli._before_reading`（承認済みの HEAD・マージ先の不一致） | `_dequeue_queued` が結び付けも結果も見ずに外す | `expire_entry` を呼び、同じ止め方にする。`_dequeue_queued` は削除する |
| `ci_queue.await_queue` の設定変更・対象移動 | 外す結果を見ずに `approval_stale` | `expire_entry` を、`ci_cli` が `Waiting.expire`（下の `Waiting` の行）へ入れて渡し、`await_queue` が `w.expire(hub, pull, approval, why, entry_at)` と呼んで、同じ止め方にする（`ci_queue` は `ci_plan` を読まないため）。監視する項目の `entry_at` を必ず渡す |

次の 2 点を、3 つの経路で同じにする。1 つ目は、古い承認のコマンドが新しい承認の項目を外さないことである。2 つ目は、結果が `failed` のとき、承認の取り直しを案内せず「PR はキューに残っている」と返すことである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_queue_plan` | `--presentation` か `--approval` が無い | `--approved-config` だけの呼び出し | 関数の先頭 | 止める | `refused`。停止理由に足りない引数を書く（終了コードは停止の種類の表が決める） | 引数を揃えて打ち直す |
| `_queue_plan` | 規則を読めない | `hub.branch_rules` が `GitHubError` | 同じ | 止める（これまでと同じ） | `refused` | そのまま打ち直せる |
| `bound_check` | 外す要求が失敗した・応答の項目が違う | キューの外す変更の失敗 | `release_hold` の結果 | 止める（`transient`） | `transient`。停止理由に「PR はキューに残っている」と失効の事実を書く | 同じ `ndf ci merge`。打ち直しが（設計書の「処理の流れ」の）手順 1 で外し直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `queue_route` | 3 つの条件がそろえば `CHECKED` | 条件 (3) が SHA 固定だけで形が違う・定義の取得が `None` のとき `SELF` | 3 つ全部が欠ければ `SELF` |
| `_queue_plan` | 欠けているとき `refused` でなく `queue=True, route=SELF` | `direct`・規則のある `strict` は変わらず `refused`（受け入れ条件 8） | `--approved-config` 単独で `refused`（アサーション違反で異常終了しない） |
| `bound_check`・`_before_reading`・`await_queue`（失効の 3 つの経路） | 外せたとき `approval_stale` | 新しい承認で投入された項目は外さず（`superseded`）`approval_stale`。項目の追加時刻が違う（`entry_changed`）とき `transient` | 外す要求が失敗する偽の GitHub で、3 つの経路とも `transient` で「PR はキューに残っている」 |

## 前に並ぶ項目の読み取り（`adapters/github_queue.py`）

満たす決定: 決定 2、決定 3、決定 6。受け入れ条件 1、6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `queue_items` | `adapters/github_queue.py` | 新設 | `(hub: GitHub, branch: str, pages: int) -> QueueRead` | ブランチ `branch` のキューの項目を 100 件ずつ `pages` ページまで読み、位置・PR 番号・HEAD・追加時刻を返す |
| `pull_files` | `adapters/github_queue.py` | 新設 | `(hub: GitHub, number: int, retries: int) -> PullFiles` | PR `number` の変更ファイルのパス（新旧）と、一覧が完全かを返す |
| `may_change` | `adapters/github_queue.py` | 新設 | `(files: PullFiles, path: str) -> bool` | `files` が `path` を変えうるか。不完全・改名元が分からない・新旧どちらかが `path` のとき真 |
| `config_oid_at` | `adapters/github_queue.py` | 新設 | `(hub: GitHub, sha: str, path: str) -> Optional[str]` | コミット `sha` の `path` のファイルの blob の oid。ファイルが無ければ `None` |
| `pre_merge_commit` | `adapters/github_queue.py` | 新設 | `(hub: GitHub, number: int, method: Optional[str]) -> Optional[str]` | マージ済み PR `number` を適用する前のマージ先のコミット。`method` はマージに使った方式で、投入時の記録の値を渡す（マージ後の規則から読まない）。コミットの形から一意に確定できなければ `None` |

型（同じファイルに置く）:

| 型 | 項目 |
| --- | --- |
| `QueueItem` | `number: int`・`head: str`・`position: int`・`enqueued_at: str` |
| `QueueRead` | `items: tuple[QueueItem, ...]`（位置の昇順）・`complete: bool`（全ページを読み切ったか） |
| `PullFiles` | `head: str`・`base: str`（`base.ref` と `base.sha`）・`paths: frozenset[str]`（`filename` と `previous_filename` の両方）・`unknown_origin: bool`（`renamed`・`copied` で `previous_filename` が無い）・`complete: bool` |

- `queue_items`
  - 事前条件: `pages` は呼び手が `merge_queue.QUEUE_PAGES` を渡す（キューを読む上限を 1 か所にするため）
  - 事後条件: キューが無い（`mergeQueue` が `null`）ときは空で `complete=True`。`pages` ページで読み切れなければ、読んだ分を返して `complete=False`。位置が 1 ずつ増えていない（抜け・重なり・逆転）ときと、同じ PR 番号が 2 回以上現れるとき（ページの間にキューの先頭へ PR が足されると、前のページの末尾の PR が次のページにも現れる）も `complete=False`
  - 副作用: GraphQL の読み取りだけ
- `pull_files`
  - 事後条件: 同じ差分を読んだ根拠を、PR の HEAD・マージ先のブランチとその時点の先端（`base.ref`・`base.sha`）・変更ファイルの総数（`changed_files`）の 3 つの組（以下「根拠」）で持つ。次の順で完全かどうかを決める
    1. 一覧を読む前に、PR を 1 件読んで根拠を控える。1 ページの PR もこの読み取りを省かない（根拠を持たない一覧を完全にしないため）。`changed_files` が取れないときは一覧を読まず、PR だけを読み直す
    2. 一覧が 3,000 件未満で、件数が `changed_files` と違えば、その場で読み直す（完全と判定できない一覧の照合に費用を使わない）
    3. 完全と判定できる候補にだけ、最後に PR をもう一度読んで根拠を比べる。1 ページの PR も省かない
    4. 根拠が違えば `retries` 回まで一覧を読み直し、尽きたら `complete=False`
    5. 一覧が 3,000 件に達したときも、件数が `changed_files` と同じことを必須にする。`changed_files` が 3,000 を超えるときは読み直さず `complete=False`、3,000 件に達して総数が違う（2,999 など）ときは読み直す。読めないなら `complete=False`
  - 対応: `PullFiles.head` は 1 の読み取りの HEAD である。呼び手（`earlier_entries`）は、これがキューの項目の `head`（`QueueItem.head`）と同じときだけ、その一覧を項目の差分として使う。違えば不完全として扱う（変えうるものとして待つ）
  - 副作用: REST の読み取りだけ（`GET /repos/{repo}/pulls/{n}/files` と `GET /repos/{repo}/pulls/{n}`）
  - 読み終わりの再確認は 1 ページの PR でも省かない。呼び手のキューの項目の HEAD との照合は、読み取りの前に控えた HEAD（`PullFiles.head`）だけを比べるので、読み取りの間に HEAD やマージ先の先端が変わり、件数が同じだけの別の差分を、控えた HEAD に結び付けた一覧を検出できない。マージ先の先端（`base.sha`）は PR の応答にだけ現れる。再確認するのは完全と判定できる候補（件数が合う一覧）だけである。根拠が取れない（`base.sha` を読めない）一覧は完全にしない
- `pre_merge_commit`
  - 事後条件: 先に、コミットの形が方式と矛盾しないかを確かめる。`merge_commit_sha` の親が 2 つなら `MERGE` の形、1 つなら `SQUASH` か `REBASE` の形である。`method` と形が矛盾するときは `None` を返す。そのうえで、`MERGE` なら第 1 親を返す。PR のコミット数 n が 1 なら、`SQUASH` でも `REBASE` でも第 1 親が適用前のコミットなので、第 1 親を返す。n が 2 以上の `SQUASH` は、`merge_commit_sha` の第 1 親を返す。n が 2 以上の `REBASE` は、`merge_commit_sha` から第 1 親を n 回たどった先を返す。ただし `method` が記録に無いときは、n が 2 以上なら `None` とする（`SQUASH` と `REBASE` をコミットの形だけでは区別できないため）。次のいずれかのときも `None` を返す。たどる途中で親が 1 つでないコミットがある。`REBASE` でたどったコミットのメッセージの先頭行が、PR のコミット（`pulls/{n}/commits`）と順に一致しない。n が 250 を超える
  - 副作用: REST の読み取りだけ

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `queue_items`・`pull_files`・`config_oid_at`・`pre_merge_commit` | HTTP エラー・応答の形が違う・時間切れ | `GitHubError` | 各関数の呼び出し | 呼び出し元へ返す（`GitHubError` のまま送出） | 呼び手が `transient` か `config_drift: unknown` に変える | 読み取りだけなので後始末は無い。打ち直せる |
| `pull_files` | 一覧が読み切れない | 変更ファイルが 3,000 件を超える・読み直しが `retries` 回で収まらない | `complete=False` で返す | 既定値で続ける（変えうるものとして扱い、待つ側に倒す） | 呼び手が待つ。停止理由に不完全な PR の番号を載せる | 打ち直せる |
| `queue_items` | キューが 10 ページを超える | 1,000 項目を超える | `complete=False` で返す | 既定値で続ける（変えうるものとして扱う） | 同上 | 同上 |
| `config_oid_at` | ファイルが無い | ステータス 404 | `GitHubError` の `status` | 既定値で続ける（`None`。承認時も「無い」なら同じ値） | 無し | 無し |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `files_retries` | 設定値 | `contracts/limits/release.dispatch-retry.json` | 3（複数ページの PR の読み直しの上限。実装で測り直す初期値） |
| `FILES_PAGE`・`FILES_MAX` | 定数 | `adapters/github_queue.py` | 100・3000（GitHub の仕様の値。変更ファイルの 1 ページの件数と全体の上限） |
| 設定のパス | 定数 | `core/production_merge.py` の `PROJECT_FILE`（既存） | `.ndf/project.json` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `queue_items` | `merge_queue.heads` | `adapters/merge_queue.py` を読んだ | 使えない。戻りが（番号, HEAD）だけで、位置と追加時刻が無く、10 ページ超は例外で、不完全と失敗を区別できない。ページ数の上限だけ `QUEUE_PAGES` を使う |
| `pull_files` | `GitHub.pages`、`crossreview/threads.py` のファイル一覧 | `grep -rnE "previous_filename\|/files" src/ndf`。`pages` は全ページを返すので、途中に PR の読み取りを挟めない。`threads.py` は旧パスを見ない | 使えない。ページ送りの形（`per_page` と `page`）だけ `threads.py` と同じにする |
| `config_oid_at` | `GitHub.branch_file_with`・`release_config.read_queue_group` | `adapters/github.py` と `core/release_config.py` を読んだ。`branch_file_with` は選択の文字列を GraphQL の `object(expression: "<ref>:<path>")` に渡し、`read_queue_group` の `blob(sha)` が SHA を式に使って blob の oid を読んでいる | 使う。`read_queue_group` と同じ形（`sha:path` の式の blob の oid）で読み、欠落（`object` が `null`）を `None` にする判定だけを `release_config` の共通部品へ足して、両方から使う |
| `pre_merge_commit` | `GitHub.commit_parents`・`GitHub.pull_commit_count` | `grep -n "def commit_parents\|def pull_commit_count" adapters/github.py` | 使う（親の読み取りとコミット数）。たどる処理だけ新設 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `queue_items` | 101〜1,000 件のキューを全ページ読み、位置の昇順で返す | 10 ページ目に続きがあれば `complete=False`。位置が連続しない・同じ PR 番号が重複するときも `complete=False`。キューが無ければ空で `complete=True` | HTTP エラーで `GitHubError` |
| `pull_files` | 1 ページの PR は、読む前と読み終わりの 2 回 PR を読み、根拠（HEAD・マージ先の先端・件数）が同じで、件数が `changed_files` と同じなら完全。読み取りの間に同じ件数の別の差分へ変わったら読み直す | 件数が合わない一覧は、読み終わりの再確認をせず読み直す。3,000 件で総数が 3,000 なら完全、総数が 2,999 なら読み直し、3,001 なら不完全、総数を読めなければ不完全。同じ HEAD・同じ件数でもマージ先の先端だけが変わったときも読み直す。`PullFiles.head` とキューの項目の HEAD が違えば不完全 | 読み直しが `retries` を超えて不完全。`base.sha` を読めず不完全 |
| `may_change` | 新しいパスが一致で真 | 旧パスだけが一致（`previous_filename`）で真。改名で旧パスを確認できないときも真 | 不完全な一覧は真 |
| `config_oid_at` | blob の oid を返す（`read_queue_group` と同じ値） | ファイルが無ければ `None`（`object` が `null`） | 読み取りの失敗は `GitHubError` |
| `pre_merge_commit` | merge commit・squash は第 1 親。複数コミットの rebase は n 回たどった先 | n が 1・250・251。複数コミットの rebase の後に規則が squash へ変わっても、記録した方式（`REBASE`）で n 回たどる | 親が 2 つで方式が `SQUASH`・メッセージが合わない・方式の記録が無く n が 2 以上 で `None` |

## NDF だけで照らす経路（`ci_queue.py`・`core/merge_approval.py`）

満たす決定: 決定 1、決定 3、決定 5、決定 6。受け入れ条件 1、2、6、7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `merge_bound` | `ci_queue.py` | 変更 | `(w: Waiting, pair: ConfigPair) -> dict` | これまでは常にキューの検査を使う流れだった。この設計では `w.route` が `SELF` のとき `merge_self` へ渡す |
| `merge_self` | `ci_queue.py` | 新設 | `(w: Waiting, pair: ConfigPair) -> dict` | 入口の状態（マージ済み・キューにある・キューに無い）で分け、入れる前の待ち・投入・入れた後の確認・キューを出るまでの待ちを進める |
| `earlier_entries` | `ci_queue.py` | 新設 | `(w: Waiting, mine: Optional[int], hint: Optional[int]) -> Earlier` | 自分より前に並ぶ項目のうち、設定を変えうる PR を調べる。`hint`（前回の待ちで変えうると分かった先行 PR の番号）の PR を先頭に読み、1 件でも見つかれば残りを読まない |
| `_wait_clear` | `ci_queue.py` | 新設 | `(w: Waiting, pair: ConfigPair) -> Optional[dict]` | 変えうる項目が無くなるまで、`w.deadline`（`merge_self` の入口で決めた通算の期限）まで周期で待つ。止まるときだけ結果を返す |
| `_enqueue_self` | `ci_queue.py` | 新設 | `(w: Waiting, records: QueueRecords, pair: ConfigPair) -> AfterEnqueue` | 追加の記録に種類を付けて投入し、結び付けを書く。結び付けを書けなければ項目を外して止める |
| `_after_check` | `ci_queue.py` | 新設 | `(w: Waiting, entry_at: str) -> AfterCheck` | 入れた後に前の項目をもう一度読み、変えうる項目があれば自分を外す（入れる前に確かめた後で、先行 PR が入ることがあるため） |
| `_self_dequeue` | `ci_queue.py` | 新設 | `(w: Waiting, entry_at: str, reason: str) -> str` | 外した記録を書いてから自分の項目を外し、応答の項目の追加時刻が結び付けた値と同じかを照合する |
| `await_queue` | `ci_queue.py` | 変更 | `(w: Waiting, entry_at: Optional[str], requeued: bool, deadline: Optional[float] = None) -> dict` | これまでは設定のバージョンと PR の状態だけを読み、期限を渡されないときは追加時刻から数え直していた。この設計では `w.route` が `SELF` のとき承認の失効も読み、マージされたら `_merged_result` で照合する。`SELF` では呼び手が必ず `w.deadline` を渡す |
| `_left` | `ci_queue.py` | 変更 | （変えない） | これまでは、別のコマンドが項目を外した記録があれば `_enqueue` を直接呼んで入れ直した。この設計では、`w.route` が `SELF` のとき、期限（`w.deadline`）を引き継いだ `merge_self` の入口（入れる前の `_wait_clear`・投入・`_after_check`）へ渡す。確認を通らない再投入の経路を残さない |
| `_pending_again` | `ci_queue.py` | 新設 | `(w: Waiting, detail: str, dequeue: Optional[str] = None) -> dict` | `ci_pending` を、`--requeue` を付けない同じ `ndf ci merge` を `next` にして返す |
| `Waiting` | `ci_queue.py` | 変更 | フィールド `route: str = CHECKED`・`deadline: Optional[float] = None`・`expire: Optional[Callable[[GitHub, Pull, int, str, Optional[str]], Expiry]] = None` を足す | 経路と、通算の期限と、失効した項目を外す呼び出し可能な値（`ci_plan.expire_entry`）を持つ。`ci_cli` が `Waiting` を作るとき `route` が `SELF` なら `expire` に `expire_entry` を入れる。`merge_self`・`_left` は `w` をそのまま渡すので、`await_queue` の引数は増えない。`SELF` で `expire` が `None` なら実装の誤りとして `await_queue` が `precondition` で止まる。既定値は、これまでと同じ振る舞い（`CHECKED`・期限なし）で、既存の呼び出しを変えない |
| `_Enqueuer.__init__`・`__call__` | `ci_queue.py` | 変更 | `(w: Waiting, turn: int, counted: int, kind: str = "")` | これまでは `used` を次の順番（`turn`）と上限の判定の両方に使った。この設計では 2 つに分ける。`turn` は同じ承認の全追加の記録の数で、次の順番（`turn + 1`）を決め、書いた後の重複の判定にも使う。`counted` は `counted_enqueues` の値で、上限（`1 + requeue_limit()`）の判定だけに使う。追加の記録には `kind`・`route`・`merge_method` を書く |
| `requeue_check` | `ci_queue.py` | 変更 | （変えない） | これまでは有効な追加をすべて数えた。この設計では上限の判定を `counted_enqueues` で行い、`after-earlier-entry` を数えない。GitHub Actions の稼働状況の回復を待つのは `w.deadline` までとする。`_expired` の `left` も同じ数え方にそろえる |
| `render_enqueue` | `core/merge_approval.py` | 変更 | `(approval: int, turn: int, kind: str = "", route: str = "", merge_method: str = "") -> str` | これまでは承認と順番だけを書いた。この設計では `kind`・`route`・`merge_method` があれば行を足す。投入の要求の前に書く記録なので、結び付けを後で書けなかった項目でも、どの承認に基づく投入かをこの記録から確定できる |
| `render_removal` | `core/merge_approval.py` | 新設 | `(approval: int, entry_at: str, reason: str) -> str` | 外した記録（`ndf:merge-queue-removal`）の本文を組む。`reason` は `earlier-entry` か `read-failed`。自己外しの回数は、記録の欄でなく同じ承認の外した記録の件数から数える |
| `removal_total` | `core/merge_approval.py` | 新設 | `(records: QueueRecords, approval: int) -> int` | 同じ承認の外した記録（理由が `earlier-entry` と `read-failed` の両方）の件数（無ければ 0）。記録の欄の値の最大値は使わない |
| `enqueue_kind` | `core/merge_approval.py` | 新設 | `(records: QueueRecords, approval: int, queued_at: Optional[str]) -> str` | 次の追加の種類を決める。`queued_at` は今キューにある項目の追加時刻（無ければ `None`）。外した記録に加えて、既存の除外の意図・結果の記録（`dequeue_recorded` が書く）を読む |
| `counted_enqueues` | `core/merge_approval.py` | 新設 | `(records: QueueRecords, approval: int) -> int` | 再投入の上限に数える追加の数（`after-earlier-entry` を除く。`kind` を持たない記録は数える） |
| `_record_of` | `core/merge_approval.py` | 変更 | （変えない） | これまでは 4 種類の記録を読んだ。この設計では外した記録と追加の記録の `kind` も読む |

型（`ci_queue.py`）:

| 型 | 項目 |
| --- | --- |
| `Earlier` | `blocking: tuple[int, ...]`（変えうる PR の番号）・`incomplete: bool`（キューの一覧が不完全） |
| `AfterEnqueue` | `entry_at: Optional[str]`・`stop: Optional[dict]`（止まるときの結果） |
| `AfterCheck` | `stop: Optional[dict]`・`again: bool`（自分を外して入れる前の待ちへ戻る） |

`merge_approval.py` では、`QueueEnqueue` に `kind: str = ""` を足す。`QueueRecords` には `removals: tuple[QueueRemoval, ...] = ()` を足す。`QueueRemoval` は `comment_id`・`approval`・`entry_at`・`reason` を持つ。`QueueEnqueue` の `kind` に加えて、`route`（`checked` か `self`）と `merge_method`（投入時に `queue_merge_method` が読んだ GitHub のキューの方式 `merge`・`squash`・`rebase`。`.ndf/project.json` の `merge.method` は入れない。マージ済みの入口の照合に使う）を足す。

- `merge_self`
  - 事前条件: `w.route == SELF`。承認と設定は `ci_plan.bound_check` が既に照らしている
  - 事後条件: マージされたら `ok`。止まるなら停止の種類を設計書の結果表のとおり返す
  - 副作用: PR のコメント（追加・結び付け・外した記録）、キューの追加と外す変更、進行の出力（待ちに入った理由と上限の時刻を標準エラーへ 1 行）
- `earlier_entries`
  - 事前条件: `mine` が `None` なら入れる前で、キューの全項目が前に並ぶ。`mine` があれば、その PR 番号の項目より位置が小さい項目が前に並ぶ
  - 事後条件: キューの一覧が不完全なら `incomplete=True`。不完全な PR は `blocking` に載せる
  - 副作用: 読み取りだけ
- `_self_dequeue`
  - 事前条件: `entry_at` は承認に結び付けた項目の追加時刻
  - 事後条件: `github_merge` の定数の値のどれかを返す。応答の照合で違いを見つけたときも `entry_changed` にする（新しい語を足さない）
    - `removed`: 外せて、応答の追加時刻も同じ
    - `not_queued`: 既にキューに無い
    - `merged`: マージされた
    - `entry_changed`: 外す前の照会で読んだ追加時刻か、応答の追加時刻が、結び付けた値と違う。応答に項目が無い、または読めない場合も同じである。別の項目を外した可能性がある
    - `failed`: 外す要求が失敗した
  - 副作用: PR に外した記録を書き（外す直前）、既存の `dequeue_recorded` が意図と結果の記録を書く

### 処理の手順

`merge_self` の入口の分岐と、各段階の結果である。

| 入口の状態 | 手順 | 結果 |
| --- | --- | --- |
| PR がマージ済み | `ci_cli._numbered_target` が `ok` を返す前に、PR の同じ書き手の追加の記録を読む。`route` が `self` の記録があれば `_merged_result` で照合だけを行い、記録の `merge_method` と承認時の設定を使う（マージ後の現行設定は使わない）。記録が無い・`checked` なら、これまでの `ok` のまま | `ok`（警告つきなら `outputs.config_drift`・`outputs.approval_revoked`）。記録の欄は、投入前に書く追加の記録だけから読む |
| PR がキューにある | 結び付けが無ければ書く。書けなければ項目を外して `transient`。次に `_after_check` | 問題なければ `await_queue`。`again` なら下の「入れる前」へ |
| PR がキューに無い | `_wait_clear` → `_enqueue_self` → `_after_check` | 同上 |

`_wait_clear` と `_after_check` の結果を、`merge_self` が次のとおり使う。

| 場面 | 結果 | 次 |
| --- | --- | --- |
| `earlier_entries` が `blocking` も `incomplete` も空 | 待ち終わり | 入れる前なら投入へ。入れた後なら `await_queue` へ |
| 変えうる項目がある（入れる前） | 周期で待つ。待つ間に設定のバージョンが承認と違えば `approval_stale`、`ci_budget` を使い切れば `_pending_again` | 設計書の結果表 |
| 変えうる項目がある（入れた後） | 自己外しの回数にかかわらず、`_self_dequeue(reason="earlier-entry")` で自分を外す。外した結果が `removed` か `not_queued` と確認でき、外した記録を書けていて、`removal_total` が 3 未満なら `again=True` | `_wait_clear` へ戻る（再投入の上限に数えない） |
| 同上で外せたが、外した記録を書けなかった | 自動では入れ直さずに `transient` で止まる（下の「異常系の処理」の `_self_dequeue` の「外した記録を書けない」行）。打ち直しの追加の種類は、`dequeue_recorded` が書いた除外の意図と結果の記録から決める（`enqueue_kind` の表） | 同じ `ndf ci merge` |
| 同上で、3 回目の除外が確認できた（`removal_total` が 3 以上） | キューの外で `ci_pending` を返す。停止理由に、`_wait_clear` が読んだ先行 PR の番号・状態と、解消後の再開条件（先行 PR がキューを出たら同じ `ndf ci merge` を打ち直す）を載せる。先行 PR の扱いの判断が要るときだけ人へ戻す | 承認は有効のまま。項目は外れている |
| 上限に達した実行の打ち直し | 入れる前の `_wait_clear` で、先行 PR がいないことを確認してから投入する。投入後の `_after_check` で変えうる項目を見つけたら、上限にかかわらず外す（外した後は上の行と同じで `ci_pending`） | 投入は 1 つの承認で最大 4 回（最初の 1 回と入れ直し 3 回）。追加の要求を送る前に、`first` と `after-earlier-entry` の追加の記録の合計が 4 に達していないかを判定し、達していれば送らず `ci_pending` を返す（打ち直しも数える。除外は安全のため上限にかかわらず行う）。通常の再投入の上限（`requeue`）は従来どおり別に数える |
| `_self_dequeue` が `failed`・`entry_changed` | 設計書の結果表のとおり `transient` | 同じ `ndf ci merge` |
| 読み取りの失敗（入れる前） | 入れずに `transient` | 同じ `ndf ci merge` |
| 読み取りの失敗（入れた後） | `_self_dequeue(reason="read-failed")` を試み、外せたかで `transient` の文面を分ける。`read-failed` の外した記録も `removal_total` の件数に数える（外す回数を制限するため）が、次の追加の種類は `requeue` で、再投入の上限に数える | 同上 |

- 繰り返しの終わる条件: 自己外しの通算が 3 回に当たる、`ci_budget`（キューの待ちの通算の秒）を使い切る、承認が失効する、設定のバージョンが変わる、PR がキューを出る
- 計算量の注意: 周期ごとの要求数は設計書の決定 3 の費用の表のとおり。待つと決まった周期は、先行 PR 1 件（`hint`）の変更ファイルだけを読む

`enqueue_kind` の決め方（設計書の「再投入の数え方」の順）:

| 条件 | 結果 |
| --- | --- |
| 同じ承認の外した記録（理由 `earlier-entry`）があり、その `entry_at` が同じ承認の最新の結び付け（`ndf:merge-queue-entry`）の追加時刻と同じで、同じ追加時刻の項目について、既存の除外の意図の記録と、結果が `removed` の記録（`dequeue_recorded` が書く。同じ書き手）の両方がある。かつ `queued_at` がその追加時刻と違う（項目が今のキューに無い） | `after-earlier-entry` |
| 外した記録（理由 `earlier-entry`）だけを書けなかった。同じ承認を根拠にし、最新の結び付けの追加時刻を確かめた理由 `earlier-entry` の除外の意図と、結果が `removed` の記録の両方がある。かつ `queued_at` がその追加時刻と違う | `after-earlier-entry`。NDF の記録の失敗だけを理由に、通常の再投入の上限を使わないため |
| 外した記録（理由 `earlier-entry`）と除外の意図はあるが、結果の記録が無い・結果が `removed` でない | 項目が今のキューに残っていれば、同じ外した記録を使って `_self_dequeue` を実行し直す（要求を送る前に中断した場合）。項目が既に無く除外の結果の記録も無い場合は、GitHub 側が外した可能性を除けないので `requeue` |
| 外した記録の理由が `read-failed` | `requeue` |
| 上に当たらず、同じ承認の追加の記録がある | `requeue` |
| 同じ承認の追加の記録が無い | `first` |

外す要求を送る前に中断し、その間に別の理由（キューの検査の失敗など）で GitHub 側が項目を外した場合は、除外の結果の記録が無いので、2 行目の「項目が既に無く結果の記録も無い」に当たり `requeue`（再投入の上限に数える）になる。自己外しと外部要因の除外を、結果の記録で区別するためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `earlier_entries` | 読み取りの失敗 | `GitHubError` | `merge_self` が受ける | 入れる前は入れずに止める。入れた後は自分を外す | `transient`（設計書の結果表） | 同じ `ndf ci merge`。入れた後なら次の打ち直しが（設計書の「処理の流れ」の）手順 1 で外し直す |
| `_enqueue_self` | 結び付けのコメントを書けない | `Publisher.comment` の失敗 | 結び付けを書く直後 | 応答で特定した項目を外し、止める。外す要求が成功するまでの間に GitHub がマージできる窓は残る。この窓は、投入の前に書いた追加の記録（承認の ID・`route`・`merge_method`）で回復する。マージが先に成立したら、`_merged_result` は、投入の応答の項目の追加時刻か項目の識別子と照合できた追加の記録に限り承認を確定し、`outputs.entry_unbound: true` の警告を返す。承認の取り消し・設定の差の照合は、その記録の値で行う。照合できなければ承認を確定せず、`outputs.config_drift` と `outputs.approval_revoked` を `unknown` にして知らせる。この窓を、設計書の「この設計が保証しないこと」の R4 として利用側が受け入れる | `transient`。外せなかったときは停止理由に「PR はキューに残っている。承認に結び付いていない」。マージが先に成立したときは `ok` に `outputs.entry_unbound` を添える | 同じ `ndf ci merge` |
| `_enqueue_self` | 追加の記録が上限・別のコマンドに負けた | 既存の `_Enqueuer` の判定 | 既存どおり | 既存どおり（`_pending`・待つ） | 既存どおり | 既存どおり |
| `_self_dequeue` | 外した記録を書けない | `Publisher.comment` の失敗 | 外す直前 | 追加時刻を突き合わせた自分の項目は外し（I2）、自動では入れ直さずに止める。打ち直しは、除外の意図と結果の記録から `after-earlier-entry` と決め、再投入の上限に数えない（`enqueue_kind` の表）。除外の意図か結果の記録も書けなかったときは `requeue` で、再投入の上限に数える | `transient` | 同じ `ndf ci merge` |
| `_self_dequeue` | 応答の追加時刻が結び付けた値と違う・応答に項目が無い | 照合から外すまでの間に項目が入れ替わった | 応答の `Dequeued.entry_at` | 止める（自動で再投入しない） | `transient`。停止理由に「別の項目を外した可能性」と、現在の状態、再開の条件（同じ `ndf ci merge` を打ち直す）を書く | 同じ `ndf ci merge`。外れた項目と除外結果を記録から照合できた実行だけが再投入する（既存の `removed_by_other` は、同じ書き手の記録から、外れた項目の追加時刻を持つ `removed` の結果を照合する）。応答に項目が無いなど、項目を特定できない場合は自動復旧をせず、現在の状態と再開の条件を返す |
| `await_queue`（`SELF`） | 承認コメントの読み取りの失敗 | `GitHubError` | 周期の読み取り | 監視を終えず、`w.deadline` までの間、次の周期で再照会する（間隔は既存の `poll` の方針）。期限までに読めなければ、結び付けた項目（追加時刻を持つ）を、`w.expire` に監視中の `entry_at` を渡して外す。今の項目の追加時刻が違えば外さず、`transient` で「別の項目に入れ替わった」と知らせる。外せなければ通知する | 外せたとき `transient`（承認を確かめられず外した）。外せなかったとき `transient` で停止理由に「PR はキューに残っている。承認を確認できていない」 | 打ち直しは、設計書の「処理の流れ」の手順 1 から承認を確かめる。項目を特定できないとき、または追加時刻が違うときは、外さずにこの通知で人に回す |
| `_merged_result` | マージ前のコミットを特定できない・設定を読めない | `pre_merge_commit` が `None`・`config_oid_at` が `GitHubError` | 照合の中 | 既定値で続ける（`outputs.config_drift` を `unknown` にする。警告の無い状態にしない） | `ok` に `outputs.config_drift: unknown` を添える | 無し |
| `await_queue`（`SELF`） | 継続的なコメント取得失敗 | 期限まで `GitHubError` が続く | 周期の読み取り | 上の行どおり | 同上 | 無し |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `earlier_removals` | 設定値 | `contracts/limits/release.dispatch-retry.json`（型は `contracts/schemas/limits.schema.json`）。`requeue_limit` と同じく `limits.value(RETRY, ...)` で読む | 3（自己外しの通算の上限。実運用で測り直す初期値） |
| 追加の種類の語（`first`・`after-earlier-entry`・`requeue`） | 定数 | `core/merge_approval.py` | 設計書の 3 つ |
| 外した理由の語（`earlier-entry`・`read-failed`） | 定数 | 同じファイル | 設計書の `earlier-entry` と、入れた後に読み取りが失敗したときの `read-failed` |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ承認での `ndf ci merge` の 2 つのコマンド | PR のコメント（追加の記録）とキューの項目 | 追加の記録の順番（`turn`。先に書いた記録だけが追加の要求を送る）。変えない | 外した記録を外す直前に書くので、書いた後に中断しても、打ち直しは上の `enqueue_kind` の表で `kind` を決める。項目がキューに残っていれば、同じ外した記録で外し直す |
| 自己外しの通算の数え方 | 同じ承認の外した記録 | 外した記録は件数で数え（`removal_total`）、`_Enqueuer` と同じく外す要求の前に記録を書いてから全記録を読み直す。自分の記録が、コメントの順で先頭 `earlier_removals` 件に入らなければ、外した後に入れ直さず `ci_pending` で止まる（外すこと自体は上限にかかわらず行う）。2 つの実行が別々の項目の除外を記録しても、件数は足し合わさり、上限（3 回）を超えて投入する側へは倒れない。投入は、除外の記録が確定した後の `turn` で直列にする | 無し |
| 別の PR の追加・外す | キュー | GitHub が持つ。NDF は自分の項目だけを外す | 外す前に追加時刻を照合し、応答でも照合する（決定 6） |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_wait_clear` | 待ちに入った理由（先行 PR の番号）と待つ上限の時刻（1 行） | 標準エラー（進行の出力） | 無し |
| `_self_dequeue` | 外した記録 | PR のコメント（`ndf:merge-queue-removal`） | 無し |
| `merge_self` | `outputs.queue_check`（`self`）・`outputs.config_drift`・`outputs.approval_revoked` | 結果 JSON | 無し |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_enqueue_self` | `_Enqueuer`・`_bind`・`requeue_check`・`_enqueue` | `ci_queue.py` を読んだ | 使う（`_Enqueuer` に `kind` を足し、結び付け・上限の判定を共用）。`_enqueue` は結果が `await_queue` で終わるので、入れた後の確認を挟むため別関数にした |
| `_self_dequeue` | `merge_approval.dequeue_recorded`・`github_queue.dequeue` | `grep -n "def dequeue" adapters/github_queue.py core/merge_approval.py` | 使う。外す前の照合と意図・結果の記録は既存。応答の追加時刻の照合と外した記録だけ新設 |
| `_wait_clear` | `adapters.ci.poll`・`_appeared` | `grep -n "def poll" adapters/ci.py` | 使う（待ちの間隔の方針と期限の扱い） |
| `revoked_before` | `merge_approval.bound_void` | `core/merge_approval.py` を読んだ。`bound_void` は、提示の更新・書き手の違い・固定した値の違い・回答の欠落でも「有効な承認が無い」と文で返す | 判定の部分だけを使う。`bound_void` の失敗を取り消しと同一視しない。理由の種類（回答の連なりで承認が却下に変わった `revoked`、それ以外の `not_current`）を返す `merge_approval.void_kind` を足し、`bound_void` と同じ判定を共有する |
| `merge_self` | `merge_bound`・`await_queue` | `ci_queue.py` を読んだ | 使う（待ちと設定のバージョンの読み直し） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `merge_self` | 欠けた構成で、前に並ぶ項目が無ければ入れて出る（`outputs.queue_check` が `self`） | 入れる前から設定を変える項目がある → 待つ → 消えて入れる。入れた直後に項目が現れる → 自分を外し、再投入の上限に数えず待ちへ戻る。通算 3 回で `ci_pending`（先行 PR の番号。`next` なし） | 承認の失効・設定の変更で `approval_stale`。読み取りの失敗（入れる前・入れた後） |
| `earlier_entries` | 先行 PR が設定を変えなければ空 | `hint` を先頭に読み、1 件で打ち切る。位置が自分より後ろの項目は読まない | キューが不完全・変更ファイルが不完全で待つ側 |
| `_self_dequeue` | 外せて応答の追加時刻が同じ | 既にキューに無い・マージ済み。別々の項目の除外が同じ回数を書いても件数で数え、投入の上限を守る | 応答の追加時刻が違う・項目が無い・外す要求の失敗 |
| `enqueue_kind` | 初回は `first` | 外した記録が無い・外す要求が失敗して項目が残る場合は `after-earlier-entry` にならない。`kind` を持たない記録は上限に数える。外した記録を書いた後に要求を送る前に中断し、GitHub が項目を外した場合は `requeue`。理由 `read-failed` は `requeue` | 外した記録の追加時刻が最新の結び付けと違う。結果の記録が無い |
| `counted_enqueues` | `requeue` と `first` を数える | `after-earlier-entry` を数えない。自己外しの後の投入でも次の `turn` が進み、過去の記録と競合しない | `kind` が無い古い形を数える |
| `_Enqueuer` | 数えない種類を書いた後も `turn` が進む | 上限は数える種類だけで判定し、自己外し後の投入が回数を消費しない | 上限に当たった承認で `_pending` |
| `_pending_again` | `next` が `--requeue` なしの同じコマンド | 受けた引数に `--requeue` が含まれるとき取り除く | — |
| 通算の期限（`w.deadline`） | 入れる前の待ち・自己外し後の待ち・GitHub Actions の稼働状況の回復の確認・投入後の監視が、同じ期限を使う | 偽の時計で、待ちを 2 回に分けても `ci_budget` の合計を超えない。既存の項目で再開するときは追加時刻から数え、消費済みの時間を差し引く | 期限切れで `_pending_again` |

## マージ後の照合（`ci_queue.py`・`adapters/github_queue.py`）

満たす決定: 決定 1。受け入れ条件 6、7（R1〜R4 の知らせ方）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_merged_result` | `ci_queue.py` | 新設 | `(w: Waiting, pair: ConfigPair) -> dict` | マージ済みの PR の結果 JSON に、`outputs.queue_check` と、設定・承認の照合の警告を足して返す |
| `config_drift` | `ci_queue.py` | 新設 | `(w: Waiting, number: int, method: Optional[str]) -> str` | マージ直前の設定のバージョンが承認時と同じなら `ok`、違えば `drift`、特定できなければ `unknown` |
| `revoked_before` | `ci_queue.py` | 新設 | `(w: Waiting, merged_at: str) -> str` | マージされた時刻より前に、承認が取り消されていたかを `yes`・`no`・`unknown` で返す |

- `_merged_result`
  - 事前条件: PR がマージ済み（`await_queue` がマージを見たとき、または `merge_self` の入口がマージ済みのとき）
  - 事後条件: `w.route` が `SELF` のとき `outputs.config_drift` を返す（`drift` か `unknown` のときだけ。`ok` は載せない）。`outputs.approval_revoked` は `revoked_before` が `yes` のときだけ真で、`unknown` のときは `unknown` を載せる。`CHECKED` のときは、これまでの結果と同じで、照合しない（受け入れ条件 7）
  - 副作用: 読み取りだけ（投入前に書いた追加の記録・マージ済み PR・親コミット・設定の blob・コメント）。方式は記録の `merge_method` を使い、マージ後の規則からは読まない
- `config_drift`
  - 事後条件: 対象 PR 自身が `.ndf/project.json` を変えるマージは、適用前のコミットの設定を読むので、`drift` にならない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `config_drift` | 方式を読めない・マージ前のコミットを特定できない・設定を読めない | `method` が `None`・`pre_merge_commit` が `None`・`GitHubError` | 関数の中 | 既定値で続ける（`unknown`） | 結果 JSON の `outputs.config_drift: unknown` | 無し。マージは済んでいる |
| `revoked_before` | コメントを読めない | `GitHubError` | 関数の中 | 呼び出し元へ返す（`_merged_result` が `outputs.approval_revoked` を載せずに続ける。マージは済んでいるため、読めないことで成功を失敗にしない） | 警告を載せられない旨を停止理由でなく `summary` の末尾に書く | 無し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `config_drift` | 設定が同じなら `ok`。違えば `drift` | 後から設定が承認時の値に戻っても、適用前のコミットが違えば `drift`。対象 PR 自身が設定を変えても `ok`。rebase の複数コミットで第 1 親を使うと PR 内のコミットになる偽の GitHub でも誤警告・見落としにならない | 特定できなければ `unknown` |
| `revoked_before` | 承認が回答の連なりで却下に変わり、その回答がマージより前なら `yes` | マージより後なら `no`。同一時刻・時刻を読めない・提示の更新や記録の欠落で `bound_void` が失敗した場合は `unknown`（取り消しとは報告しない） | コメントを読めないとき |
| `_merged_result` | 中断後に既にマージ済みの入口でも同じ結果。`ndf ci merge --pr` をマージ後に再実行したとき、`ok` を返す前に照合し、マージ後に `merge.method` が変わっても、チェックが導入されても、記録の方式で同じ警告になる | `CHECKED` では警告の欄を足さない。記録が無ければ照合せず、これまでの `ok` | — |

## ルールセット変更の許可の記録（`core/ruleset_permission.py`）

満たす決定: 決定 4。受け入れ条件 3、4

**純粋な層である。** GitHub へつながず、書式・識別子・信用の判定だけを持つ。記録の行の形（`見出し: 値`）は、既存の `merge_approval` と同じにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ruleset_digest` | `core/ruleset_permission.py` | 新設 | `(value: Any, chars: int = 16) -> str` | キーを並べ替えた JSON の SHA-256 の先頭 `chars` 桁 |
| `rules_hash` | `core/ruleset_permission.py` | 新設 | `(rules: Sequence[dict]) -> str` | 規則の配列の SHA-256 の全桁。適用の期待値には使わない（期待値は設計書の「書き込みの競合と打ち直し」の手順 3 の定義で、規則の配列だけでなく、更新が受ける項目の全体から作る） |
| `reach_digest` | `core/ruleset_permission.py` | 新設 | `(scope: Scope, reach: RulesetReach) -> str` | 実際の適用範囲（ルールセットの適用条件と、リポジトリごとに条件を解決したブランチ）のハッシュ（16 桁）。提示に書く。全部を解決できていなければ `UnresolvedReach`。リポジトリのルールセット（`scope.org` が無い）では、適用先が `scope.repo` の 1 件だけでなければ `UnresolvedReach`（別のリポジトリが混ざった一覧で識別子と提示を作らない。r9-3） |
| `change_id` | `core/ruleset_permission.py` | 新設 | `(scope: Scope, current: Sequence[dict], added: Sequence[dict], reach: RulesetReach, removed: Sequence[dict] = ()) -> str` | 対象（種類・ID・組織名）の今の規則・足す規則・実際の適用範囲（`reach`）・外すチェック（変更 C の `removed`）を合わせた変更の識別子（16 桁）。呼び手は提示の時と適用の直前に同じ形の `reach` を読んで再計算する。`reach` は適用先を最後まで取得できたとき（`complete` が真）だけ受け、`None`・途中までの一覧・空や不明な適用先・ブランチをまだ読んでいない（`None` の）リポジトリはハッシュにせず `UnresolvedReach` で止まる（書き込みの前に止まる）。ブランチを読み終えて、条件に当たるものが無かったリポジトリ（空の一覧）は受けてハッシュに入れる |
| `approval_statement` | `core/ruleset_permission.py` | 新設 | `(shown_hash: str, change: str, scope: Scope, by: str) -> str` | 会話での許可に必要な承認の文（1 行）。承認者・提示のハッシュ・識別子・対象を含む。AI は提示の後にこの文を承認者へ示し、承認者が返した文を回答の抜粋にする |
| `render_presentation` | `core/ruleset_permission.py` | 新設 | `(shown: Shown) -> str` | 提示のコメントの本文（変更・対象・適用範囲のハッシュ・足す規則・外すチェック・影響・固定先）を組む。外部から得た値（対象の名前・本番ブランチ・影響・固定先・規則）は、コードスパンに入れた JSON（`` `"…"` ``）で書き、Markdown として解釈させない。変更 C は外すチェックの名前と発行元を `外すチェック` に書く（C 以外は空、C は空にできない）。提示のハッシュは本文のハッシュなので、外すチェックと適用範囲のハッシュが許可に入る |
| `render_permission` | `core/ruleset_permission.py` | 新設 | `(given: Given) -> str` | 回答のコメントの本文（提示のハッシュ・識別子・対象・`route`・回答した人・`evidence`）を組む。`chat` は、承認の文と日時（解析して秒までの時差付き ISO 8601 で書く。日時でない・時差の無い値は `ValueError`）の 2 行だけを `回答の抜粋` に載せ、回答の全文は載せずに SHA-256 を `原文のハッシュ` に書く（全文は呼び手がアクセスを制限した保存先に置く）。`Given.original` に会話の回答の原文を渡す。原文の空白（改行の折り返しと連続する空白）を 1 つの空白にそろえ、前後の空白を除いた文が、今の提示への承認の文（`approval_statement`）と完全に一致するときだけ記録を作る。承認の文に否定・条件・前置きなど別の文言を添えた回答、承認の文を引用して拒否した回答、別の提示や識別子・対象・承認者への承認の文は、一致しないので `ValueError` で記録を作らない。部分一致で受けると、「〜を許可する、とは書かない」のような拒否も許可として記録してしまうからである。原文のハッシュは、その原文（UTF-8）から作る（前の提示への回答をうっかり渡しても、新しい提示への許可として記録しない。r9-1）。`Given` の `quote` は `answered_at`・`original`（会話の回答の原文）に変えた |
| `render_ruleset_intent` | `core/ruleset_permission.py` | 新設 | `(intent: Intent) -> str` | 適用の意図のコメント（識別子・期待値のハッシュ・変更前のハッシュ・許可の URL）を組む。変更前の JSON は、手元に残したこと（`KEPT_LOCALLY`）と原文のハッシュだけを書き、原文も保存先のパスも載せない。GitHub は `bypass_actors` をルールセットの書き込み権限のある人にだけ返すので、公開・非公開を問わず、コメントの読み手へ閲覧範囲を広げない |
| `render_applied` | `core/ruleset_permission.py` | 新設 | `(applied: Applied) -> str` | 結果のコメント（対象・識別子・許可の URL・`route`・変更前の JSON・時刻・`source`）を組む。変更前の JSON は、設計書の「許可の記録の作り方」の「結果」の行のとおり、手元に残したこと（`KEPT_LOCALLY`）と原文のハッシュだけを書く。保存先のパスは載せない（`render_ruleset_intent` と同じ理由）。復旧に使うのは原文のハッシュで、手元のファイル名にも同じハッシュが入る |
| `parse_ruleset_record` | `core/ruleset_permission.py` | 新設 | `(body: str, mark: str) -> Optional[Record]` | 本文の先頭にあるマーカーを確認し、各欄の値を `Record.fields` に格納する。先頭がマーカーでない・必須の欄が無いときは `None`。外部から得た値は `_code_span` 形式（コードスパンに入れた JSON）で記録するので、呼び手は `Record.lossless`（文字列）・`Record.data`（配列・オブジェクト）で元の値を取り出す（`fields` の値をそのままパスや規則として使わない）。対象の名前（`リポジトリ`・`組織`）も同じ形で、`record_scope` が戻す |
| `trusted_permission` | `core/ruleset_permission.py` | 新設 | `(comments: Sequence[CommentEdit], shown_hash: str, change: str, scope: Scope, is_admin: Callable[[str], bool], verify_evidence: Optional[Callable[[str, str, str, str, Scope, Answer], bool]] = None) -> Optional[Record]` | 提示のハッシュ・識別子・対象が一致し、書き手と承認者（回答した人）がともに管理者で、編集されていない回答のうち最も新しいもの。`chat` は、抜粋が承認の文（`approval_statement`）と決めた形式の日時の 2 行で、原文のハッシュがあるものだけを数える（空白だけ・承認でない・別の提示や対象の文は数えない）。ゲートは `verify_evidence(証跡の URL, 承認者, 提示のハッシュ, 識別子, 対象, 回答)` が真のものだけを数え、渡されなければ、また回答の作成時刻が無ければ数えない（`回答` は判定中の回答コメントの ID・URL・作成時刻・経路で、同じ証跡を指す回答が複数あっても区別できる。呼び手が証跡を読み、読んだコメントの所属先（ホスト・リポジトリ・PR か Issue の番号）が証跡の URL と同じで、編集されておらず（編集の情報を読めなければ数えない）、そのゲートの回答を既存の判定規則（設計承認ゲートはマージの承認の証跡 `merge_approval.parse_merge_row`、リリース承認ゲートはリリースの承認の証跡 `release_approval.parse` かその写し）で読んで担い手 `user` の承認であり、回答より前からあり、承認者本人が書き、承認者・提示のハッシュか識別子・対象があることを確認する。却下・保留の記録は数えない。本文に承認者の名前があるだけの、別の人が書いた記録は数えない）。新しい順に権限を判定して最初の有効な回答で終わり、同じアカウントの判定は 1 回の呼び出しの中で使い回す |
| `trusted_record` | `core/ruleset_permission.py` | 新設 | `(comments: Sequence[CommentEdit], mark: str, viewer_id: int, change: str, scope: Scope, permission_url: str) -> Optional[Record]` | 意図・結果のコメントのうち、実行アカウントが書いた・未編集・対象と識別子と許可の URL が一致するもの |

型（同じファイルに置く）:

| 型 | 項目 |
| --- | --- |
| `Scope` | `repo`・`org: Optional[str]`・`ruleset_id` |
| `CommentEdit` | `comment_id`・`author`・`author_id`・`body`・`url`・`last_edited_at: Optional[str]`・`includes_created_edit: bool`・`created_at: Optional[str]`（GraphQL の `createdAt`） |
| `Answer` | `comment_id`・`url`・`created_at`・`route`（`verify_evidence` へ渡す判定中の回答） |
| `RulesetReach` | `conditions`（適用条件）・`branches`（対象のリポジトリの全件から、そのリポジトリで条件を解決したブランチの一覧への対応。`~DEFAULT_BRANCH` は条件の字面が変わらなくても既定ブランチの変更で適用先が変わるため、解決した先をハッシュに入れる）・`complete: bool`（適用先を最後まで取得できたときだけ真。読んでいる途中のリポジトリがあれば偽）。リポジトリの値は 3 通りに分ける。読み終えて当たるブランチがあれば、その一覧。読み終えて当たるものが無ければ空の一覧（組織のルールセットで、条件のブランチを持たないリポジトリ）。まだ読んでいなければ `None`。`None` や、一覧でない値・空や文字列でない名前を含む値は `UnresolvedReach`（`ValueError` の子） |
| `Record` | `comment_id`・`author`・`url`・`fields: Mapping[str, str]` |
| `Shown`・`Given`・`Intent`・`Applied` | それぞれ書く欄を持つ値。`Shown` は `reach`（実際の適用範囲）と `removed`（変更 C で外すチェックと発行元）を持つ。`Shown.impact` はコメントへそのまま載るので、公開してよい要約（対象のリポジトリ数など）だけを渡す |

- `change_id`
  - 事後条件: 同じ対象・同じ規則・同じ足す規則・同じ適用範囲・同じ外すチェックなら同じ値。どれかが変わると別の値になる（規則が同じでも適用範囲が広がれば別の値になり、既存の許可は効かない）
- `trusted_permission`
  - 事前条件: `is_admin` は、対象がリポジトリのルールセットならリポジトリの admin 権限、組織のルールセットなら組織のオーナーかを返す（コメントの書き手と、回答に書かれた承認者の 2 つのアカウントで判定する）
  - 確かめられない範囲: 承認の文を返したのが実際に人であること。コードは、承認の文の内容（承認者・提示のハッシュ・識別子・対象）と、書き手・承認者の権限、ゲートの証跡の呼び手による確認までを保証する
  - 事後条件: `last_edited_at` が `None` で `includes_created_edit` が偽のコメントだけを数える。この 2 つの欄を取得できなかったコメント（`CommentEdit` を組めなかったもの）は、呼び手が渡さない。ゲートの回答は `created_at`（GraphQL の `createdAt`）があるものだけを数える。呼び手（`comment_edits_of`）は `createdAt` を要求して `created_at` に入れ、取得できなかったときは `None` にする

### 適用範囲の取得の方法と要求数

この設計では、変更の識別子に実際の適用範囲を入れるため、提示の時と適用の直前の 2 回、`ruleset_reach` が GitHub の API で適用範囲を読む。費用が増える仕組みなので、条件ごとの読み方と API の要求数、採らなかった案をここに書く。要求数は 1 回の読み取り（提示か適用の直前の片方）あたりの値で、1 回の変更では 2 倍になる。N は組織のリポジトリ数、B はそのリポジトリのブランチ数、k は条件に字面で書かれたブランチ名の数で、一覧は 1 ページ 100 件で読む。

| 読むもの | 読み方 | 要求数 |
| --- | --- | --- |
| 対象のリポジトリ（リポジトリのルールセット） | REST の `GET /repos/{owner}/{repo}` を読み、応答の `default_branch` を `~DEFAULT_BRANCH` の解決に使う。コメントの書き手（`Publisher.visibility()`）は公開範囲だけを GraphQL で読むので、その応答は使えない。同じ段階で `GET /repos/{owner}/{repo}` を読み済みなら、その応答を `repo_info` に渡して読み直さない。今の呼び手（`ci_setup._reach`）には読み済みの応答が無いので渡さない | 1（`repo_info` を渡したときは 0） |
| 対象のリポジトリ（組織のルールセット、`repository_name`・`repository_id`） | `GET /orgs/{org}/repos` を読み、条件で絞る | ⌈N/100⌉ |
| 対象のリポジトリ（組織のルールセット、`repository_property`） | 上に加えて `GET /orgs/{org}/properties/values` を読み、条件で絞る | ⌈N/100⌉ × 2 |
| `~DEFAULT_BRANCH` | 上のリポジトリ情報（REST の `GET /repos/{owner}/{repo}` か `GET /orgs/{org}/repos` の 1 件）の `default_branch` を使う。ブランチの一覧は読まない | 0 |
| ワイルドカードを含まない字面のブランチ名（`refs/heads/main` など） | `GET /repos/{owner}/{repo}/branches/{branch}` で有無を読む。404 は「読み終えて当たらない」として扱う | 対象のリポジトリごとに k |
| `~ALL`・ワイルドカードを含むパターン | [ブランチの一覧](https://docs.github.com/en/rest/branches/branches#list-branches)（`GET /repos/{owner}/{repo}/branches`）を読み、パターンに当てる。同じリポジトリの条件がいくつあっても一覧は 1 回だけ読む | 対象のリポジトリごとに ⌈B/100⌉ |

同じ段階の中では読み直さない。`ruleset_reach` が返した値を、同じ段階の `reach_digest` と `change_id` の両方に渡す。字面の名前とパターンが同じリポジトリに並ぶときは、一覧を読むなら一覧から字面の名前も当て、個別の読み取りはしない。

提示の時に読んだ値は、適用の直前には使い回さない。2 つの段階の間は承認を待つので数日あくことがあり、その間に既定ブランチの変更やブランチの作成で適用範囲が変わりうるためである。適用の直前に読み直して識別子を作り直し、利用者が見た範囲と同じときだけ書き込む。

採らなかった案:

| 案 | 要求数 | 採らない理由 |
| --- | --- | --- |
| 条件の字面だけをハッシュに入れ、ブランチを読まない | 0 | `~DEFAULT_BRANCH` は字面が変わらないまま既定ブランチの変更で適用先が変わり、利用者が見ていないブランチへ規則が及ぶ |
| `~DEFAULT_BRANCH` だけを解決し、`~ALL`・パターンは字面のまま入れる | ブランチの一覧の分が 0 になる | 提示の後にパターンに当たるブランチが作られると、利用者が見ていないブランチへ規則が及んでも識別子が変わらない |
| GraphQL で複数のリポジトリの `refs` をまとめて読む | リポジトリ数に比例しない（1 回の問い合わせに数リポジトリ） | リポジトリとブランチの 2 重のページ送りになり、読んでいる途中の判定が複雑になる。費用の差を測っていないので、まず REST で作り、対象のリポジトリが多い組織で要求数が問題になったときに測って切り替える |

### 既存のコピーの確かめ（B5）の要求数

B5 では、変更 B が当たるリポジトリごとに、`ndf-release-config` を発行するワークフローが既にあるかを確かめる。`.github/workflows` の一覧を読み、定義を一覧の順に読んで、見つけた時点で残りの定義は読まない。

一覧が空だったリポジトリでは、リポジトリの根（`GET /repos/{owner}/{repo}/contents`）を 1 回だけ読み足す。GitHub は、ディレクトリが無いときも、Contents を読む権限が無いときも 404 を返すためである。根を読めればディレクトリが無いと判断し、読めなければ権限が無いとして変更 B を出さない。

| 読むもの | 要求数 |
| --- | --- |
| `.github/workflows` の一覧 | 対象のリポジトリごとに 1 |
| ワークフローの定義 | 対象のリポジトリごとに、`ndf-release-config` が見つかるまでに読んだ定義の数（見つからなければ定義の数） |
| リポジトリの根 | 一覧が空だったリポジトリごとに 1 |

採らなかった案:

| 案 | 要求数 | 採らない理由 |
| --- | --- | --- |
| 一覧の 404 を「ディレクトリが無い」とみなし、根を読まない | 根の分が 0 になる | ワークフローを読む権限の無いリポジトリでも既存のコピーが無いと判断する。その結果、同じ名前のチェックと重なる変更 B を提示してしまう |
| 一覧の代わりに、根のツリーを再帰で読む（`GET /repos/{owner}/{repo}/git/trees/{ref}?recursive=1`） | リポジトリごとに 1（一覧と根の 2 回が 1 回になる） | 応答にリポジトリの全ファイルが入るので、大きなリポジトリでは応答が重い。件数の上限を超えると途中で切れる（`truncated`）ため、別の読み方も併せて持つ必要がある |
| 同じ調査で読んだ Contents の結果を使い回す | 0 | 同じ調査で Contents を読むのは、`--base` を省いたときに対象のリポジトリの `.ndf/project.json` を読む 1 回だけである。ほかのリポジトリには使い回せる結果が無い |

### 提示の打ち直しの確かめの要求数

この設計では、`--permit --present` を同じ入力で打ち直したときに、同じ提示を書き足さずに前の提示の URL を返す。前の提示は、書き込み先の PR か Issue のコメントを GitHub から読んで探す。探すのは、実行アカウントが書いた、編集されていない、同じ本文のコメントである。これは `--answer` が提示として受け付ける条件と同じなので、返した提示への回答が拒まれることは無い。

読むのは、変更の対象のルールセットが最後に更新された時刻（ルールセットの `updated_at`）より後のコメントだけである。提示の本文には変更の識別子が入り、識別子はルールセットの今の規則から作る。そのため、同じ本文の提示は、ルールセットが今の規則になった後にしか書かれない。一覧は REST の `GET /repos/{owner}/{repo}/issues/{number}/comments` に `since` を付けて読み、時刻での絞り込みは GitHub が行う。こうすると、初めての提示でも PR か Issue の古い履歴は読まない。本文と書き手が同じコメントがあったときだけ、編集の有無を GraphQL で読む（REST のコメントは `lastEditedAt` を返さないため）。

読む件数が `github.list-pages` のページ数を超えたときは、前の提示が無いとは言えない。この場合は提示を書かずに `github` で止まる（同じ提示を 2 つ書くのを避けるため）。ルールセットに `updated_at` が無いときは、時刻で絞らずに全部を読み、同じ上限で止まる。

ルールセットを変えてから元の規則に戻した場合は、戻す前の提示がルールセットの更新より前になり、見つからない。この場合は提示をもう 1 つ書く。これは打ち直しではなく、ルールセットが途中で変わった後の新しい提示として扱う。

回答（`--permit --answer`）は、提示が返した URL（`#issuecomment-<ID>` の付いた提示のコメントの URL）を `--on` に受け、そのコメントだけを直接読む。コメントの一覧はさかのぼらないので、上限を超える履歴の PR や Issue でも、提示が返した URL から許可を記録できる。許可の打ち直しの確かめは、提示の作成時刻より後のコメントだけを同じ方法で読む。`--on` に番号を渡したときは一覧を全部読み、上限を超えたら提示のコメントの URL を求めて止まる。

要求数は次のとおりである。C' はルールセットの更新より後のコメント数、M は提示より後のコメント数で、一覧は 1 ページ 100 件で読む。

| 場面 | REST の一覧 | GraphQL |
| --- | --- | --- |
| 初めての提示（前の提示が無い） | ⌈C'/100⌉（C' が 100 件未満なら 1） | 0 |
| 提示の打ち直し（前の提示が見つかる） | ⌈C'/100⌉ | 1 |
| 回答（提示のコメントの URL） | 提示のコメントの GET が 1、許可の打ち直しの確かめが ⌈M/100⌉ | 1（提示の編集の有無）。前の許可が見つかればさらに 1 |

採らなかった案:

| 案 | 要求数 | 採らない理由 |
| --- | --- | --- |
| 最新の 100 件だけを読む | 常に 1 | 提示の後にコメントが 100 件を超えて付くと、前の提示を見つけられずに同じ提示を書き足す |
| 新しい側から 100 件ずつ、上限のページ数までさかのぼる | 初めての提示で min(P, ⌈C/100⌉)（P は上限のページ数、C は全コメント数） | 初めての提示で履歴の全部を読む。上限で打ち切ると、上限より古い提示を見落として同じ提示を書き足す。回答の側が古い順に全部を読むと、上限を超える履歴では提示が成功しても回答できない |
| 書いた提示のコメントの ID を手元のファイルに覚え、打ち直しではそのコメントだけを読む | 覚えていれば 1。消えた・変わったときは、さらに一覧の分が増える | 別の作業場所や端末から打ち直すと記録が無く、見つけられない。記録が正本（GitHub のコメント）の外に増え、片付ける経路も要る |
| コメントの検索（`GET /search/issues` の `in:comments`） | 1 | 返るのは Issue と PR で、コメントは特定できない。検索の索引は書いた直後に反映されないことがあり、直後の打ち直しで見落とす |

### 適用の要求数

この設計では、`--apply` が書き込みの前に 2 種類の読み直しをする。費用が増える仕組みなので、増える要求数と、採らなかった案をここに書く。

| 読み直し | 増える要求数 | 読む理由 |
| --- | --- | --- |
| 書き込みの直前のルールセットの読み直し（手順 6） | 適用 1 回につき `GET` が 1。共有の書き込みの順番を待った後、PUT を送る直前に読む。`put_ruleset` は、読み直しの関数を `before_send` として `GitHub.sending_once(before_send)` に渡し、返った書き手の `rest` で PUT を 1 回だけ送る（`GitHub.rest` 自体は `before_send` を受けない）。5xx などの結果の分からない失敗を共通の再試行で送り直さず、打ち直し（手順 0）が今の状態を読み直して突き合わせる | PUT は規則の配列全体を置き換える。識別子を計算した後に別の管理者が足した規則は、書き込みの後の突き合わせでは見つからず（書いた本体と同じに見える）、変更前の JSON にも入っていないので、黙って消える |
| 固定先を開示した変更 B の、固定先の今の SHA の読み直し | 変更 B 1 回につき `GET /repos/{repo}/commits` が 1。固定先を伏せた提示は、対象を決めるときに今の SHA を読んでいるので増えない | 提示に載った SHA をそのまま使うと、承認の後に固定先のワークフローが直されても、直す前のワークフローを組織のルールセットへ固定する |

ゲートの経路（`design_gate`・`release_gate`）の許可では、証跡のコメントが編集されていないかも確かめる。REST のコメントは `lastEditedAt` を返さないので、編集の情報は GraphQL で読む。要求数は、証跡の置き場所で次のように変わる。

| 証跡の置き場所 | 増える要求数 | 読み方 |
| --- | --- | --- |
| 許可と同じ PR か Issue（`--on`）で、提示の後に書かれたもの | 0 | 許可・意図・結果の記録を読む一覧（`comments_since`）に既に入っている。記録の編集の情報を読む GraphQL の要求（100 件ごとに 1 回）に証跡も混ぜ、別の要求を送らない |
| それ以外（別の PR・提示より前） | 異なる証跡のコメント 1 件につき、REST の `GET /issues/comments/{id}` が 1 と GraphQL が 1 | 一覧に無いので、コメントを読んでから編集の情報を読む |

ゲートの証跡のコメントと、書き手が管理者かの照会は、1 回の `--apply` の中で読んだ結果を使い回す。打ち直しの突き合わせ（手順 0）で期待値と合わず、許可の確かめ（手順 1）へ進むときも、同じ証跡と同じアカウントを読み直さない。

採らなかった案:

| 案 | 要求数 | 採らない理由 |
| --- | --- | --- |
| 書き込みの直前に読み直さず、書き込みの後の照合だけにする | 0 | 間に足された規則は PUT で消え、後の照合では書いた本体と同じに見えるので、消えたことに気付けない |
| 条件付きの更新（`If-Match` と ETag）で、変わっていれば GitHub に断らせる | 0（PUT に条件を付けるだけ） | ルールセットの更新の API が条件付きの更新を受けるかは文書に無く、確かめていない（設計書の「未確認のまま残ること」）。受けない場合は条件が無視され、消える規則を防げない |
| 別の PR にある証跡の編集の情報を、REST だけで判定する（`updated_at` と `created_at` の比較） | 証跡 1 件につき GraphQL の 1 が 0 になる | `updated_at` は反応の追加など編集以外でも変わるので、編集されていない承認を数えなくなる。設計書の「編集されていない」の定義（STD7）は `lastEditedAt` と `includesCreatedEdit` を使う |
| 別の PR にある証跡を、すべての許可の分まとめて 1 回の GraphQL で読む | 証跡が複数あるとき、GraphQL を 1 回にまとめられる | 許可は新しい順に判定し、最初に有効なものが見つかれば残りの証跡は読まない。ふつうは許可が 1 件なので、まとめると読まなくてよい証跡まで読むことになる |
| 固定先の SHA を読み直さず、提示の SHA を使う | 0 | 承認していないワークフローを固定する。識別子が SHA を含むので、読み直せば変わったことを識別子の不一致として書き込みの前に止められる |

### 権限照会の回数（実測）

組織向けの権限照会はコメントごとの API 呼び出しになるため、`trusted_permission` が `is_admin` を呼ぶ回数を、実装を呼んで数えた（2026-12-02）。入力は、一致する回答が 6 件あり、新しい順に非管理者（bob）が 3 件、管理者（alice）が 3 件並ぶ場合である。

| 実装 | `is_admin` の呼び出し |
| --- | --- |
| これまで（一致する候補をすべて判定してから最新を選ぶ） | 6 回 |
| この設計（新しい順に判定し、書き手ごとに結果を使い回す） | 2 回（bob で 1 回、alice で 1 回） |

最新の回答が有効な場合は、一致する候補の数によらず 1 回で終わる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `parse_ruleset_record` | 本文の形が違う | 手で書かれた・編集された | 各行の読み取り | 既定値で続ける（`None`。無いものとして扱う） | 無し（呼び手が `precondition` にする） | 無し |
| `trusted_permission`・`trusted_record` | 条件を 1 つでも満たさない | 編集・書き手の権限・対象の違い | 各コメント | 既定値で続ける（そのコメントを無いものとして扱う） | 無し | 無し |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 記録のマーカー（`ndf:ruleset-presentation`・`ndf:ruleset-permission`・`ndf:ruleset-intent`・`ndf:ruleset-applied`） | 定数 | `core/ruleset_permission.py`。名前空間は `identity.FIXED_WORDS["workflow_namespace"]`（既存） | 設計書の名前 |
| 経路の語（`design_gate`・`release_gate`・`chat`） | 定数 | 同じファイル | 設計書の 3 つ |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `ruleset_digest` | `core/branch_strategy.py` の `digest_of` | `grep -rnE "hashlib.sha256" src/ndf` | 正規化 JSON の SHA-256 を下位の `core/canonical_digest.py`（`sha256_of`）へ移し、両方がそこを使う。桁数は `chars` で切り出す |
| `render_*`・`parse_ruleset_record` | `merge_approval` の `render_enqueue`・`_line`・`_int_line` | `core/merge_approval.py` を読んだ | 書式の形（見出し: 値）は同じにする。関数は別の記録のため新設 |
| `trusted_permission` | `GitHub.trusts`・`Authored.edited` | `grep -rnE "lastEditedAt\|includesCreatedEdit" src/ndf`（0 件） | 使えない。`Authored.edited` は `updated_at` の比較で、反応の追加でも変わるため、`lastEditedAt` を使う新設の型にする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `change_id` | 同じ入力で同じ値 | 対象が違う（ID・組織名）・今の規則が違うと別の値。規則が同じでも適用範囲が広がる・条件が同じでも解決したブランチ（既定ブランチ）が違う・外すチェックが違うと別の値。読み終えて当たるブランチが無いリポジトリ（空の一覧）は受け、そのリポジトリに当たるブランチがあるときと別の値 | ブランチをまだ読んでいない（`None`）・`complete` が偽（読んでいる途中）なら `UnresolvedReach`・リポジトリのルールセットで適用先が対象のリポジトリ 1 件でない（別のリポジトリが混ざる・対象でない・同じリポジトリが 2 件）なら `UnresolvedReach` |
| `render_presentation`・`parse_ruleset_record` | 変更 C の外すチェックと発行元が機械で読め、提示のハッシュに入る | Markdown の構文・改行・連続する空白・行の区切りの文字を含む値が、読み戻して同じ値になる | 変更 C 以外に外すチェックを書く・C で空にするとエラー |
| `render_permission` | `chat` は、空白をそろえた原文が今の提示への承認の文と完全に一致すれば記録を作り、原文のハッシュは渡した原文（そろえる前）から作る | 空白の違い（前後の空白・改行での折り返し・連続する空白）だけなら通る | 原文が空・承認の文が無い・承認の文に否定や条件や前置きなど別の文言を添えた回答・承認の文を引用して拒否した回答・前の提示（違うハッシュ）や別の識別子・対象・承認者への承認の文なら `ValueError` |
| `render_ruleset_intent` | 変更前の JSON のハッシュと「手元の追跡しない保存先に残した」が載る | 非公開のリポジトリでも原文を載せない | 原文・保存先のパス・手元の絶対パスがコメントに出ない |
| `trusted_permission` | 3 つの経路（`design_gate`・`release_gate`・`chat`）で同じ形の回答が通る。ゲートは `verify_evidence` が真のとき | `updatedAt` だけが違い `lastEditedAt` が `None` のコメントは編集と見なさない | 編集された・書き手か承認者が管理者でない・組織名が違う・提示のハッシュが違う・空白だけか承認の文でない会話の回答・回答の抜粋に承認文と日時以外の内容が含まれるコメント・原文のハッシュが無い・ゲートの証跡が確認できないコメントは数えない |
| `trusted_record` | 実行アカウントが書いた未編集の意図が通る | 許可の URL が違う意図は無いものとして扱う | 実行アカウント以外・編集済みは無いものとして扱う |

## `ndf ci queue-setup`（`ci_setup.py`・`adapters/github_rules.py`・`ci_cli.py`）

満たす決定: 決定 4。受け入れ条件 3、4、5、9

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `add_queue_setup` | `ci_setup.py` | 新設 | `(sub: Any, hub_of: Callable[[argparse.Namespace], GitHub]) -> None` | サブコマンド `queue-setup` の引数を登録する |
| `queue_setup` | `ci_setup.py` | 新設 | `(hub: GitHub, args: argparse.Namespace) -> dict` | 引数の組み合わせを確かめ、読み取り・提示・回答・適用に振り分ける |
| `resolve_target` | `ci_setup.py` | 新設 | `(hub: GitHub, args: argparse.Namespace, shown: Optional[Record]) -> Target` | 対象（リポジトリ・本番ブランチ・ルールセット・組織・固定先）を決める。提示の記録があればそれを使い、渡された引数と違えば `precondition` |
| `survey` | `ci_setup.py` | 新設 | `(hub: GitHub, target: Target) -> Survey` | 足せる変更（A・B）・満たさない条件（`blocked`・`pending`）・固定先の状態を読む |
| `change_a` | `ci_setup.py` | 新設 | `(rules: Sequence[dict], ruleset: dict) -> Optional[Change]` | グループの方式が `ALLGREEN` でないとき、リポジトリのルールセットへ足す変更 A を返す |
| `change_c` | `ci_setup.py` | 新設 | `(target: Target, ruleset: dict, copies: Sequence[str]) -> Optional[Change]` | 既存のコピーを発行元とする必須の `ndf-release-config` があるとき、その必須設定を外す変更 C を返す。許可を得た `--apply` だけが適用し、適用後に読み直して外れたことを確かめる |
| `change_b` | `ci_setup.py` | 新設 | `(target: Target, ruleset: Optional[dict], unmet: Sequence[Unmet]) -> Optional[Change]` | 組織のルールセットを持てて、B1〜B6 を全部満たすときだけ、変更 B を返す |
| `b_unmet` | `ci_setup.py` | 新設 | `(hub: GitHub, target: Target, template: Optional[TemplateFacts]) -> list[Unmet]` | B1〜B6 のうち満たさないものを、直し方つきで返す |
| `present` | `ci_setup.py` | 新設 | `(hub: GitHub, target: Target, change: Change, on: int) -> dict` | B の条件を確かめ直し、提示のコメントを書き、提示のハッシュを返す |
| `answer` | `ci_setup.py` | 新設 | `(hub: GitHub, args: argparse.Namespace, shown: Record) -> dict` | 経路ごとの必須の引数を確かめ、回答のコメントを書き、その URL を返す |
| `apply` | `ci_setup.py` | 新設 | `(hub: GitHub, args: argparse.Namespace) -> dict` | 打ち直しの照合、許可の照合、変更前の保存、意図の記録、書き込み、書き込み後の照合、結果の記録を順に行う |
| `_resume` | `ci_setup.py` | 新設 | `(hub: GitHub, target: Target, comments: Sequence[CommentEdit], change: str) -> Optional[dict]` | 信用する意図があり、今のルールセットのハッシュが期待値（設計書の「書き込みの競合と打ち直し」の手順 3 の定義）と同じなら、書き込まずに結果の記録だけを書く |
| `_save_before` | `ci_setup.py` | 新設 | `(target: Target, change: str, ruleset: dict) -> Saved` | 変更前の JSON をローカルへ保存し、手元の絶対パスとハッシュを返す。コメントには原文のハッシュと「手元の追跡しない保存先に残した」だけを載せ、パスは載せない（マシン固有の作業ディレクトリ名を公開先へ出さない）。別の worktree から適用しても、保存先は主 worktree の `.ndf/var` の下である。手元の絶対パスは、結果の `outputs.applied.before` と停止理由だけに返す。打ち直しでは、意図に書いたハッシュと同じ原文のファイルをこの端末で確かめられたときだけ、絶対パスを返す。確かめられない（別の端末やクローンから打ち直した）ときは、主 worktree のルートからの相対の決まった名前（`.ndf/var/queue-setup/…`）を返し、原文を確かめられなかったことと意図のコメントの URL を要約に書く |
| `_parser` | `ci_cli.py` | 変更 | （変えない） | これまでは 4 つのサブコマンドを登録した。この設計では `add_queue_setup` も呼ぶ |
| `ruleset_path` | `github_rules.py` | 新設 | `(scope: Scope) -> str` | `/orgs/{org}/rulesets/{id}` か `/repos/{repo}/rulesets/{id}` |
| `read_ruleset`・`put_ruleset` | `github_rules.py` | 新設 | `(hub, scope) -> dict`・`(hub, scope, body: dict, before_send: Callable[[], None]) -> dict` | ルールセットの読み取りと、規則の配列全体を置き換える更新。`put_ruleset` は `hub.sending_once(before_send).rest("PUT", …)` で送る。共有の書き込みの順番を取った後、送る直前に `before_send`（呼び手の読み直しと突き合わせ）を呼び、例外なら送らない。結果の分からない失敗（5xx など）を共通の再試行で送り直さない |
| `find_rulesets` | `github_rules.py` | 新設 | `(hub, repo: str, org: Optional[str], branch: str) -> list[dict]` | 本番ブランチに当たるルールセットを探す（対象が 1 つに決まらないとき `--ruleset` を求めるため） |
| `ruleset_reach` | `github_rules.py` | 新設 | `(hub: GitHub, scope: Scope, ruleset: dict, repo_info: Optional[dict] = None) -> RulesetReach` | ルールセットの適用条件から、実際の適用範囲を読む。取得の方法と API の要求数は「適用範囲の取得の方法と要求数」のとおり。`repo_info` は、同じ段階で読み済みのリポジトリ情報（`GET /repos/{owner}/{repo}` の応答）で、渡されれば読み直さない。ページを読み切れない・一覧の取得に失敗したリポジトリは `None` にし、`complete` を偽にして返す |
| `with_rules` | `github_rules.py` | 新設 | `(ruleset: dict, added: Sequence[dict]) -> dict` | 今のルールセットに、足す規則だけを加えた本体（同じ種類の規則は置き換え、ほかは変えない） |
| `comments_since` | `github_rules.py` | 新設 | `(hub: GitHub, number: int, since: str = "") -> list[dict]` | PR か Issue のコメントを REST の形で古い順に読む。`since` を渡せば、その時刻より後に作成か更新されたコメントだけを GitHub が返す。`github.list-pages` のページ数を超えたら `GitHubError`（呼び手は、見つからなかったとは扱わずに止まる）。要求数は「提示の打ち直しの確かめの要求数」のとおり |
| `comment_edits_of` | `github_rules.py` | 新設 | `(hub: GitHub, comments: Sequence[dict]) -> list[dict]` | REST で読んだコメントの `node_id` で、GraphQL の `nodes` から `lastEditedAt`・`includesCreatedEdit`・`createdAt` を読む（100 件ごとに 1 回。空なら要求しない）。`createdAt` は `CommentEdit.created_at` に入れる。`createdAt` が返らないコメントは `created_at` を `None` にして渡す（ゲートの回答としては数えられず、会話の回答の判定には影響しない） |
| `is_admin` | `github_rules.py` | 新設 | `(hub: GitHub, scope: Scope, login: str) -> bool` | リポジトリのルールセットは admin 権限（`GitHub.permission`）、組織のルールセットは `GET /orgs/{org}/memberships/{login}` の役割がオーナーか。組織に属さない（404）なら偽にする。トークンに照会の権限が無い（403）ときは、オーナーでないとは言えないので偽にせず `GitHubError` を投げる。`apply` はこれを、許可が無いとは報告せず、組織の権限 `Members: read` が要ることを停止理由に書いて `github` で止まる |
| `workflow_reach` | `github_rules.py` | 新設 | `(hub: GitHub, repo: str) -> Reach` | 固定先の公開・非公開と、Actions の共有設定を読む（B4） |

型（`ci_setup.py`）:

| 型 | 項目 |
| --- | --- |
| `Target` | `repo`・`base`・`ruleset: Scope`・`org_scope: Optional[Scope]`・`workflow_repo`・`workflow_path`・`workflow_sha` |
| `Change` | `id`・`kind: "A" or "B" or "C"`・`added: tuple[dict, ...]`・`removed: tuple[dict, ...]`（変更 C で外すチェックと発行元。A・B は空）・`scope: Scope`・`impact`・`shown: tuple[dict, ...]`（提示に載せる、今回足す差分）・`since: str`（対象のルールセットの `updated_at`。提示の打ち直しの確かめで読むコメントの起点） |
| `Unmet` | `code: "B1"〜"B6" か条件 1〜3`・`reason`・`fix`・`blocked: bool` |
| `Survey` | — |
| `TemplateFacts` | 固定先のリポジトリ・パス・SHA・形が同じか・`NDF_TAG` が残っていないか・タグを解決できたか |
| `Saved` | `path`・`inline: Optional[str]`・`sha256` |

- `apply`
  - 事前条件: `--on` と `--change` を受けている。`--permit` と同時に指定しない
  - 事後条件: 許可の記録があり、識別子が今のルールセットから再計算した値と同じときだけ書き込む。書き込み後に読み直し、足した規則以外が変わっていなければ結果のコメントを書き、`outputs.applied` を返す
  - 副作用: ローカルの変更前の JSON（保存先とファイル名は設計書の「書き込みの競合と打ち直し」の手順 2 のとおり）、意図・結果のコメント、ルールセットの更新（PUT）
- `present`
  - 事後条件: B の条件（B1〜B6）を確かめ、1 つでも欠ければ書かずに `precondition`。提示のコメントに、対象・固定先のリポジトリ・パス・SHA を機械で読める形で載せる。足す規則の欄には今回足す差分だけを載せ、`workflows` の項目は固定先のリポジトリの ID（`repository_id`）を除いてパスと SHA だけにする。提示は公開のリポジトリにも書くので、資源の ID を置かない。固定先が公開か書き先と同じリポジトリのときは「固定先のリポジトリ」の欄に完全名を示す。そうでなければ固定先の名前・パス・SHA（名前のハッシュも）を載せず、伏せたことだけを書く。突き合わせは変更の識別子と提示のハッシュで行い、ID を含む更新の全体は変更の識別子が縛る

### 処理の手順

`apply` の順序（設計書の「書き込みの競合と打ち直し」の手順 0〜6 を、検査の順に並べ直し、B の再確認（手順 3）を足したもの。設計書の 1 が下の 1・2、設計書の 2 が 4、3 が 5、4 が 6、5 が 7、6 が 8 に当たる）:

| 手順 | 条件 | 結果 |
| --- | --- | --- |
| 0 | 信用する意図があり、その意図が参照した許可が今も信用でき、今のルールセットのハッシュが期待値と同じ。期待値は、設計書の「書き込みの競合と打ち直し」の手順 3 の定義のとおりである。手順 7 で書き込みの後に比べるのと同じ項目なので、その照合を通る状態だけを適用済みとする。後から同じ提示へ別の許可が記録されても、意図が参照した許可で確かめる | `_resume`（書き込まない）。結果のコメントが既にあれば何もせず同じ結果を返し、無ければ `source: observed` で書く |
| 1 | ルールセットを読み直し（この値が基準。A も B も同じ 1 回の読み取り）、識別子を再計算して、違う・提示のハッシュが違う・許可が無い | `precondition`（書き込まない） |
| 2 | 足せる変更が 0 件で、手順 0 に当たらない | `precondition`（`nothing_to_change`） |
| 3 | B のとき、適用の直前に B1〜B6 と固定先を確かめ直し、提示と違う | `precondition` |
| 4 | `_save_before` が失敗 | `transient`（書き込まない） |
| 5 | 意図のコメントを書けない | `transient`（書き込まない） |
| 6 | `put_ruleset` に、読み直しと突き合わせの関数を `before_send` として渡す。`put_ruleset` は `GitHub.sending_once(before_send)` の書き手で PUT を 1 回だけ送り、共有の書き込みの順番を取った後、送る直前に `before_send` を呼ぶ。`before_send` はルールセットを読み直し、手順 1 の基準と違えば書き込まずに `precondition` で止まる（PUT は規則の配列全体を置き換えるので、間に別の管理者が足した規則を消さないため）。同じなら書き込む（手順 1 の基準の JSON に、足す規則を加え、`Change.removed` のチェックだけを外して PUT。PUT の本体も基準から組む。`removed` は提示し承認したものと同じ値で、これ以外の規則は外さない） | HTTP のエラーは下の異常系の表 |
| 7 | 書き込み後に読み直し、足した規則以外が手順 1 の基準の値と違う | `precondition`。停止理由に変更前の JSON を実際に保存した場所（ローカルのファイル）と意図のコメント。自動で復元しない |
| 8 | 結果のコメントを書く | `outputs.applied`（`source` は `applied`） |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `queue_setup` | 引数の組み合わせが違う | `--permit` に `--present` も `--answer` も無い・両方ある、`--apply` と `--permit` の同時指定、`chat` で `--evidence` | 先頭 | 止める | `invalid`（`chat` の `--evidence` は設計書どおり `precondition`） | 引数を直して打ち直す |
| `apply` | 許可の記録が無い・識別子が違う・提示のハッシュが違う | 許可が無い・変更の後にルールセットが変わった | 手順 1 | 止める | `precondition` | 提示から取り直す |
| `apply` | 変更前の JSON を保存できない・意図を書けない | ディスクの失敗・コメントの失敗 | 手順 4・5 | 止める（書き込まない） | `transient` | 同じ `--apply` |
| `apply` | 書き込みが 403 | トークンの権限が無い | 手順 6 | 止める | `github`。停止理由に要る役割（リポジトリは管理者、組織は組織の管理者）と、トークンに要る権限（リポジトリのルールセットはそのリポジトリの権限、組織のルールセットはその組織の権限の `Administration: write`） | 権限を整えて打ち直す |
| `apply` | 書き込みが 422 | GitHub が規則を断った | 手順 6 | 止める | `refused`。停止理由に GitHub の応答 | 無し |
| `apply` | 書き込み後の読み直しの差 | 別の管理者の変更と重なった | 手順 7 | 止める（復元しない） | `precondition`。停止理由に変更前の JSON の保存先 | 手で戻す。同じ `--apply` は意図の照合を通る |
| `apply` | 書き込みの成功後に、読み直しか結果のコメントの書き込みに失敗 | `GitHubError` | 手順 7・8 | 止める | `transient` | 同じ `--apply`。手順 0 が適用済みを照合する |
| `present`・`apply` | B の条件が欠ける | 設計書の B の適用条件の表 | `b_unmet` | 止める | `precondition`。停止理由に欠けた条件と直し方 | 直して打ち直す |
| `survey` | 規則・ルールセットを読めない | `GitHubError` | 読み取り | 呼び出し元へ返す | `transient` | 打ち直す |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ変更の `--apply` が 2 つ | ルールセット | 排他を取れない（GitHub に条件付き更新が無いと想定）。書き込みの直前の読み直しと、書き込み後の照合で見つける | 意図のコメントに期待値のハッシュを書き、打ち直しが適用済みを照合する。ローカルの保存名には原文の SHA-256 を入れ、既にあるファイルは書き換えないので、同じ識別子の別の原文が前の原文を上書きしない |
| 別の管理者の変更 | ルールセット | 同上（検出できない窓が残る。設計書の「未確認のまま残ること」） | 変更前の JSON の保存先を示す |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `present` | 提示のコメント | PR か Issue のコメント | 無し |
| `answer` | 回答のコメント | 同上 | 無し |
| `apply` | 意図・結果のコメント、変更前の JSON | 同上、ローカルの保存先 | トークン。変更前の JSON の原文と保存先のパスは、公開・非公開を問わずコメントへ載せない（`bypass_actors` はルールセットの書き込み権限のある人にだけ返り、組織のルールセットは公開されていない適用条件や資源 ID を含み得る） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read_ruleset`・`put_ruleset`・`find_rulesets` | `GitHub.rest`・`GitHub.branch_rules`・`rule_facts` の個別の GET | `grep -rn "/rulesets" src/ndf` | 読み取りは `rest` と `branch_rules` を使う。書き込み（PUT）と組織のパスは既存に無いので新設 |
| `is_admin` | `GitHub.permission`・`trusts_strict` | `grep -n "def permission" adapters/github.py` | リポジトリのルールセットには `permission` を使う（`admin` を要求）。組織のオーナーの判定は新設 |
| `comments_since`・`comment_edits_of` | `GitHub.comments`・`GitHub.pages` | `grep -n "def comments\|def pages" adapters/github.py` | 一覧は `GitHub.pages` に `since` を渡して使う（`GitHub.comments` は絞り込みを受けない）。REST のコメントは `lastEditedAt` を返さないので、編集の情報は候補だけを GraphQL で読む |
| `present`・`answer`・`apply` の書き込み | `Publisher.comment` | `grep -n "def comment" adapters/publish.py` | 使う（書く前の秘密の検査を通す）。`Publisher.comment` は検査の後に本文を伏せ字へ変えて投稿できるので、提示のハッシュを計算した本文と投稿された本文が一致することを契約にする。投稿の前に、伏せ字で本文が変わるなら `comment_unchanged`（`precondition`）で投稿を止め、内容を確認できる提示を作り直せるようにする。投稿後は、返ったコメントの本文のハッシュが提示のハッシュと同じことを確かめる |
| `queue_setup` の経路選択 | `merge_method.queue_checkable`・`queue_workflow`・`template_shape`（`workflow_shape`） | `core/merge_method.py` を読んだ。`workflow_shape` はイベント名・ジョブ名・コマンド文字列と `if` の `merge_group` の有無だけを比べ、検査ステップの実行条件と失敗の伝播を判定しない | `queue_checkable` と `queue_workflow` は使う。B3 は `workflow_shape` に頼らず、固定先のコピーが許容するタグの置換を除いて配布テンプレートと同一かを比べる（`template_shape` を同一判定へ強める）。CHECKED 経路の判定（`queue_route`）は変えず、B3 だけを強める |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `queue_setup`（読み取り） | 足せる変更 A・B が別の識別子で出る。ai-plugins の形（リポジトリのルールセットだけ）で変更が 0 件・`blocked` だけ・`next` なしで完了する | 準備待ち（`pending`）のとき 0 件でも `next` に準備の手順を返す | 空の差分で `--permit`・`--apply` を打つと `precondition`（`nothing_to_change`）。許可・更新は作らない |
| `survey`・`b_unmet` | B1〜B6 を全部満たすと B を出す | B1〜B6 を 1 つずつ欠く偽の GitHub で B の提示も適用も送られない。組織のルールセットの適用先のうち `--repo` 以外のリポジトリだけに、既存のコピー（B5）や承認済みの PR（B6、マージ先ごと）がある場合も B を出さない。`NDF_TAG` が残る・タグが解決できない。固定先が非公開で対象が公開 | 固定先にコピーが無い・形が違うとき B を出さず、置く PR の手順を `next` に返す。検査ステップの条件を変えた・失敗を握りつぶすコピー（形だけは同じ）は B3 で出さない。既存のルールが対象リポジトリのコピーを必須にしているとき、削除の前に依存を読み、必須設定の取り外しを許可に含める手順を返す |
| `present`・`answer` | 3 つの経路で回答のコメントの形が同じ。`chat` は `--quote` 必須。提示の本文が秘密の検査で変わるとき `comment_unchanged` で止まる | 対象の引き継ぎ: 提示のコメントの URL（リポジトリ付き）か `--repo` を `--on` と一緒に渡して回答・適用ができ、`next` が対象の引数つきで返る。同じ番号が 2 つのリポジトリにあるテスト。コメントが上限を超える PR でも、提示が返した URL から許可を記録できる。初めての提示はコメントの一覧 1 回で GraphQL を打たず、打ち直しは一覧 1 回と GraphQL 1 回で前の提示を返す。変更 B の提示に固定先のリポジトリの ID が載らない | 提示と違う対象で `precondition`。`chat` で `--evidence` を渡すと `precondition`。前の提示があるかを上限までに確かめきれなければ、提示を書かずに `github` で止まる |
| `apply` | 許可があれば書き込む。A を先に B を後に打つ。B の許可で A は書かず、A の許可で B は書かない。`--org` の書き込みに `merge_queue` の規則を含まない | 変更前の JSON がローカルに保存され、コメントにはハッシュだけが載る。書き込み後の差で止まり、復元しない | 許可なし・識別子の違い・編集済み・admin でない・別の組織への流用で書き込みの要求が送られない。403 は `github`、422 は `refused`。適用済みの打ち直しは二重に書き込まない |
| `with_rules` | 足す規則だけを加える | 同じ種類の規則は置き換える。古い JSON を書き戻さない | — |
| `comments_since`・`comment_edits_of`・`is_admin` | 一覧は `since` を付けて読む。`lastEditedAt`・`includesCreatedEdit`・`createdAt` を読み、`createdAt` が `CommentEdit.created_at` に入る（正規のゲートの回答が `trusted_permission` で数えられる） | 組織のオーナーと一般のメンバーを分ける | `lastEditedAt`・`includesCreatedEdit` が返らない・取得に失敗したとき、証跡として受け付けない。`createdAt` だけが返らないとき、`created_at` が `None` になり、ゲートの回答として数えられない |

## 手順書（`skills/release/references/release-workflow.md`）

満たす決定: 決定 1、決定 4。受け入れ条件 9

**関数は無い。** 「merge queue の検査を置く」のセクションを、次の 4 点に書き換える。文言を `.md` の検査で縛らず、レビューで読んで確かめる（要求仕様書の検証手段）。

| 項目 | これまで | この設計では |
| --- | --- | --- |
| 検査が要るか | これまでの `ndf ci merge` は、3 つの条件のいずれかが欠けると `refused` で止まった | この設計では同じ 3 つの条件で経路を選ぶ（そろえば `CHECKED`、欠ければ `SELF`）。条件がそろわなくても NDF だけで照らす経路で出せる。タグの置換と確認は、固定する workflow を準備して B を適用するときに行う |
| 構成を整える順番 | ファイルを置く PR → ルールセットの変更 | まず `ndf ci queue-setup` の読み取りを実行する。A が提示された場合は、許可を得て適用する（A が不要・適用済みなら飛ばす）。B が利用できる場合に限り、固定先の準備と既存のコピーの移行を行い、B の許可を別に取って適用する。B が利用できない環境では、NDF だけの経路で出す |
| コピーの置き場所 | 対象リポジトリの `.github/workflows/` | 組織の別のリポジトリ（固定先）。対象リポジトリには置かない |
| 手動マージ | 構成が整うまで人が画面でマージする案内があった | 案内しない。出せないときは `queue-setup` か `ndf ci merge` の `next` を示す |
