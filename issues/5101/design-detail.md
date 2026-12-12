# #5101 の詳細設計: レーンの中ほどにある未着手の作業を、1 回の `lane add --replace` で別のレーンへ移す

設計書 [issue-5101-design.md](design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。新設する関数が 14 個と例外が 3 つ、シグネチャを変える関数が 10 個あるため、設計書から分けた。新設するのは `tail_refs`・`_tail_walk`・`_tail_referenced`・`_cycle_graph`・`_cycle_text`・`_row_depth`・`plan_findings`・`migrating`・`read_version`・`reading`・`plan_lock_key`・`_lane_add_input`・`upgrade_version`・`shown_target` と、例外 `MigrationNeeded`・`MigrationBusy`・`MigrationUnknown` である。シグネチャを変えるのは次の 10 個である。戻り値か引数の並びを変えるのは `_replace_afters`・`_after_errors`・`plan_payload`・`_cmd_lane_add` で、呼び出し側も直す。既定値のある引数を足すだけなのは `plan_errors`・`checked_write`・`cancel_row`・`_plan_errors` で、今の呼び出しを変えなくてよい。`_errors_now` は戻り値を、`_new_errors` は引数 `before` を、文の集合から違反のキーの集合へ変える（`_new_errors` には既定値のある引数も足す）。`_new_errors` の `before` には `_errors_now` の戻り値か空の集合を渡しているので、この 2 つも今の呼び出しの書き方は変えなくてよい。読み手は実装する人とコードレビューをする人で、構成要素ごとに引いて読む。

この設計では、レーンに新しい値「後ろの行の after」を足す。意味は設計書の「用語」の表のとおりで、コード上の名前は `tail_after` である。レーンが持つ待ちの値のうち、そのレーンの行の 1 つ（基準の行）に結び付けたものである。基準の行より後ろに並ぶ行だけが、値の指す行が終わるのを待つ。値の例（`la`・`lb`・`a3` など）は設計書の例と同じ計画を指す。

この文書で使う語と例の計画は次のとおりである。

| 語 | 意味 |
| --- | --- |
| レーン | 並列開発計画の下で、行を順に 1 つずつ進める開発の流れ（`la`・`lb` など）。レーンどうしは同時に進む |
| 行 | レーンの中で順に進む 1 件。行のキー（`r1`・`r2`…）で指す |
| 作業 | スプリント実行計画に並べる 1 件で、レーンの行として起動する。作業の名前（`a1`〜`a4`）で指す |
| `after` の書き方 | スプリント実行計画を指すレーン（`LaneSpec.sprint_plan` がある）の行は、利用者が `after` に作業の名前（`la/a3`）で書く。計画には行のキー（`la/r3`）で保存する |

例の計画: レーン `la` に行 `r1`〜`r4`（作業 `a1`〜`a4`。`a1` は実行中、ほかは未着手）がある。これまでは、`r3`（`a3`）を新しいレーン `lb` へ `--replace` で移すと I21 で断られていた。この設計では、移すと `la/r3` は中止になり、`lb` の `after` は `la/r1`・`la/r2`、`la` の後ろの行の after は `{"r3": ["lb/r1"]}` になる（設計書の「入出力のコントラクト」の表と同じ）。この文書の「受け入れ条件 1 の後」はこの状態を指す。

## 地図

パッケージ・モジュール構成（触るファイルだけ。新設するファイルは無い）:

```text
plugins/ndf/
├── src/ndf/progress/
│   ├── store.py                     # 表の版
│   ├── lane/
│   │   ├── __init__.py              # 形の番号の比べ方
│   │   ├── types.py                 # LaneSpec・ScopeChange
│   │   ├── fold.py                  # 事象の畳み込み
│   │   └── rules.py                 # 計画の決まり・待ち・起動の順
│   └── plan/
│       ├── __init__.py              # --replace・move・after の解決
│       ├── status_view.py           # status の表示
│       └── touches.py               # 触る場所の比べ直し
├── tests/progress/
│   ├── test_plan_lane_add.py
│   ├── test_plan.py
│   ├── test_lane.py
│   ├── test_lane_order.py
│   └── test_store.py
├── skills/issue-plan-strategy/references/{parallel-plan.md, sprint-plan.md}
├── skills/development-workflow/references/{parallel.md, parallel-checks.md}
└── docs/contracts/commands.md
docs/
├── glossary/glossary.json
├── glossary/ndf-parallel.md
└── glossary.md
```

依存の向き: `plan/*` → `lane/rules.py` → `lane/types.py` の一方向である。`lane/fold.py` は `lane/types.py` を読み、`lane/rules.py` を読まない。`lane/__init__.py` は `store.py` の `SCHEMA_VERSION` を読み、`store.py` は `lane` を読まない。この設計で足す関数も、この向きを変えない。`tail_refs` は `rules.py` に置く。`lane/__init__.py` は `rules.py` の関数を名前を挙げて取り込んで公開しているので、`from ndf.progress.lane.rules import (...)` の並びに `tail_refs as tail_refs` と `Fresh as Fresh` を足す。`plan/__init__.py` はこれらを `lane.tail_refs`・`lane.Fresh` として使う。`RuleError` と `plan_findings` も同じ並びに足して公開する。輪は無い。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/progress/store.py` | 変更 | 読み書きできる表の版を 3 まで広げる（新しく作る保存先は版 2 のまま）。版 2 の保存先は開いても書き換えず、後ろの行の after を要る書き込みと同じトランザクションで、旧版の操作を締め出してから版の値だけ書き換える | `durable`・`store_deadline`・SQLAlchemy | モジュール `store` | `SCHEMA_VERSION`（変更）、`ensure_schema`・`open_existing`（変更）、`migrating`・`read_version`・`reading`・`upgrade_version`・`shown_target`・`MigrationNeeded`・`MigrationBusy`・`MigrationUnknown`（新設）、`_translated`（変更） |
| `plugins/ndf/src/ndf/progress/lane/__init__.py` | 変更 | 計画が記録した表の版 2 と 3 のどちらも受ける。違反をキーで比べる。`tail_refs`・`Fresh`・`RuleError`・`plan_findings` を公開する | `store`・`lane/rules.py` | モジュール `lane` | `TABLE_VERSIONS`（新設の定数）、`plan_lock_key`（新設）、`format_check`・`checked_write`・`cancel_row`・`lock_plan`（変更）、`rules` からの取り込みの並び（4 つの名前を足す） |
| `plugins/ndf/src/ndf/progress/lane/types.py` | 変更 | レーンの設定に後ろの行の after を持たせる | 無し | `LaneSpec`・`ScopeChange` | フィールド `tail_after`（新設） |
| `plugins/ndf/src/ndf/progress/lane/fold.py` | 変更 | 後ろの行の after を初期値の空と `lane_changed` の置き換えで畳み込む | `lane/types.py` | モジュール `fold` | `_spec`・`_changed_spec`・`_scope_change`（変更） |
| `plugins/ndf/src/ndf/progress/lane/rules.py` | 変更 | 待ち・起動の順・輪の検査・I18・I38 で後ろの行の after を読む | `lane/types.py`・`model`・`graphlib` | モジュール `rules` | `tail_refs`・`_tail_walk`・`_tail_referenced`・`_cycle_graph`・`_cycle_text`・`_row_depth`・`plan_findings`（新設）、`implementation_wait`・`_order_graph`・`_after_errors`・`plan_errors`・`change_errors`・`wakeable_lanes`（変更） |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | `--replace` の書き分けと表の版の確かめ、`move` の I39、作業の名前の案内、違反のキーでの比べ、計画に実際の表の版を記録すること | `lane`・`store` | モジュール `plan` | `_replace_afters`・`_add_lane`・`move_row`・`resolve_after`・`_plan_errors`・`_new_errors`・`_errors_now`・`plan_payload`・`create_plan`（変更） |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | 変更 | `lane add` の入力ファイルを保存先を開く前に 1 回だけ読む。書き込みが移行を要したら、締め出したトランザクションの中で書き込みだけを走らせ直す。SQLite では通知を待つ間に保存先を開いたままにしない | `store`・`plan` | モジュール `cli` | `_lane_add_input`（新設）、`_dispatch`・`_cmd_lane_add`・`_cmd_wait`（変更） |
| `plugins/ndf/src/ndf/progress/plan/run_order.py` | 変更 | 既定の順序を足すかの判定で、違反をキーで比べる | `lane` | モジュール `run_order` | `_adds_errors`（変更） |
| `plugins/ndf/src/ndf/progress/plan/status_view.py` | 変更 | レーンの要素に `tail_after` を載せる | `lane` | モジュール `status_view` | `_lane_items`（変更） |
| `plugins/ndf/src/ndf/progress/plan/touches.py` | 変更 | 後ろの行の after の変更も順序の変更として数える | `lane` | モジュール `touches` | `_compared_pairs`（変更） |
| `plugins/ndf/tests/progress/test_plan_lane_add.py` | 変更 | `--replace` の受け入れ条件 1〜8 と、隣り合う作業・移した先をもう一度移す場合 | `plan` | テスト | 中ほどの行で I21 を確かめる既存の場合を、輪になる別の入力へ書き換える |
| `plugins/ndf/tests/progress/test_plan.py` | 変更 | `move` の I39、入口ごとの輪の断りの文、`status` の表示と版を書き換えないこと、比べ直し、表の版 2 の保存先からの `start --resume`、計画に記録する表の版、通知を待つ間のロック | `plan` | テスト | — |
| `plugins/ndf/tests/progress/test_lane.py` | 変更 | 輪の検査（辺の数・終わりの節点・終わった行の除外）、I18・I38、畳み込み | `lane` | テスト | — |
| `plugins/ndf/tests/progress/test_lane_order.py` | 変更 | 待ちの判定と起動の並び | `lane.rules` | テスト | — |
| `plugins/ndf/tests/progress/test_store.py` | 変更 | 開いても版を書き換えないこと、移行と旧版の締め出し、読むだけの経路での版 2 | `store` | テスト | — |
| `plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md` | 変更 | 決まり I18・I21・I38・I39 と後ろの行の after の説明 | — | 手順書 | — |
| `plugins/ndf/skills/issue-plan-strategy/references/sprint-plan.md` | 変更 | `--replace` で中ほどの作業を移せること | — | 手順書 | — |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 変更 | 実装の待ちが後ろの行の after も待つこと | — | 手順書 | — |
| `plugins/ndf/skills/development-workflow/references/parallel-checks.md` | 変更 | I21 の断りの文の読み方と直し方 | — | 手順書 | — |
| `plugins/ndf/docs/contracts/commands.md` | 変更 | `status` の `tail_after`、`lane add --replace`・`move` の断り | — | 契約の文書 | — |
| `docs/glossary/glossary.json` | 変更 | 「後ろの行の after」の追加、「実装の待ち」の意味の変更 | — | 用語集の正本 | — |
| `docs/glossary/ndf-parallel.md`・`docs/glossary.md` | 変更 | `ndf records glossary render` が作り直す | — | 用語集の文書 | — |

## 後ろの行の after の保存と読み戻し

満たす決定: 決定 1・決定 2、受け入れ条件 3、設計書の「影響と危険」の「変える前に作った計画」

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `LaneSpec.tail_after` | `plugins/ndf/src/ndf/progress/lane/types.py` | 新設（フィールド） | `tail_after: Mapping[str, tuple[str, ...]] = field(default_factory=dict)` | 基準の行のキー → 保存した `after` の値（行のキー）の並びを持つ。並びは書いた順 |
| `ScopeChange.tail_after` | 同上 | 新設（フィールド） | `tail_after: Optional[Mapping[str, tuple[str, ...]]] = None` | `lane_changed` が後ろの行の after を変えたことを `scope_log` に残す。変えていなければ None |
| `_spec` | `plugins/ndf/src/ndf/progress/lane/fold.py` | 変更 | 変えない | `lane_added` から作る `LaneSpec` の `tail_after` を空にする（`lane_added` は値を持たない） |
| `_changed_spec` | 同上 | 変更 | 変えない | 中身に `tail_after` のキーがあれば全体をその値で置き換え（空の object なら空）、キーが無ければ今の値を残す |
| `_scope_change` | 同上 | 変更 | 変えない | 中身の `tail_after` を `ScopeChange.tail_after` に積む。`touches`・`after`・`tail_after` のどれも無ければ積まない |
| `_lane_items` | `plugins/ndf/src/ndf/progress/plan/status_view.py` | 変更 | 変えない | `tail_after` が空でないレーンだけ、要素に `tail_after`（object。値は array of string）を載せる |
| `_compared_pairs` | `plugins/ndf/src/ndf/progress/plan/touches.py` | 変更 | 変えない | レーンの設定の変更（`c.row is None`）のうち、`after` か `tail_after` が None でないものを順序の変更として数え、全行を比べ直す |

- `_changed_spec`
  - 事後条件: `set --after`・`set --touches` が書く事象（`tail_after` のキーを持たない）を畳み込んでも、保存済みの `tail_after` は変わらない
  - 事後条件: 値は `tuple` に直して持つ（`{k: tuple(v) for k, v in body["tail_after"].items()}`）。事象の JSON の list をそのまま持たない
- `_lane_items`
  - 事後条件: `tail_after` を持たないレーンの要素は、これまでと同じキーの集まりである

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_changed_spec` | `tail_after` の値が object でない | 事象の改ざんか、この設計の外で書いた事象 | `dict(...)` の変換 | 止める（`TypeError` などをそのまま上げる。今の `touches`・`after` と同じ扱い） | 読んだコマンドが異常終了する | 事象は書き換えない。原因の事象を直すまで再実行しても同じ |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `tail_after`（`lane_changed` の中身のキー） | 事象の中身 | `plugins/ndf/src/ndf/progress/lane/fold.py` が読み、`plugins/ndf/src/ndf/progress/plan/__init__.py` が書く | キー無し（今の値を残す） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_spec`・`_changed_spec` | `tail_after: {"r3": ["lb/r1"]}` の `lane_changed` で値が入る | `tail_after` のキーが無い `lane_changed`（`set --after`・`set --touches`）で値が残る。`tail_after: {}` で空になる。`tail_after` を持たない事象だけの計画は空 | object でない値で落ちる |
| `_lane_items` | `tail_after` を持つレーンに `tail_after` が載る | 持たないレーンにキーが無い | — |
| `_compared_pairs` | `tail_after` だけを変えた `lane_changed` の後、全行が比べ直しの対象になる | `touches` だけを変えた事象では、これまでどおり | — |

## 待ちの判定と起動の順

満たす決定: 決定 1・決定 2・決定 5、受け入れ条件 2・3・4・5、設計書の「テスト設計」の「起動の並び」

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_tail_walk` | `plugins/ndf/src/ndf/progress/lane/rules.py` | 新設 | `_tail_walk(spec: LaneSpec, rows: list[LaneRow]) -> Iterator[tuple[str, tuple[str, ...]]]` | レーンの行を並び順に 1 回たどり、行のキーと、その行に効く後ろの行の after の値（それまでに通った基準の行の値を書いた順に積み、重複を除いたもの）の組を返す。値の並びは、新しい基準の行を通ったときだけ作り直し、ほかの行では前の行の並びをそのまま渡す |
| `tail_refs` | 同上 | 新設 | `tail_refs(spec: LaneSpec, rows: list[LaneRow], key: str) -> list[str]` | 行 `key` に効く後ろの行の after の値（基準の行が `key` より前にある値）を、基準の行の並び順・値の書いた順で、重複を除いて返す。`key` の行まで並びを 1 回たどり、通った基準の行の値を 1 つの並びに足していき、`key` の行で 1 回だけ取り出す。`_tail_walk` と違い、基準の行ごとに並びを作り直さない。1 行だけを問う呼び手（`implementation_wait`・`move_row`・`_replace_afters`・`wakeable_lanes`）が使う |
| `implementation_wait` | 同上 | 変更 | 変えない | 待つ先を `(*spec.after, *tail_refs(...))` の満たしていない値（重複を除く）にし、後ろに `touches_wait` を足す |
| `_order_graph` | 同上 | 変更 | 変えない | 行ごとの `after` の辺に、その行に効く後ろの行の after の値も加える。レーンの全行を扱うので、行ごとに `tail_refs` を呼ばず、`_tail_walk` でレーンを 1 回たどって得る |
| `_row_depth` | 同上 | 新設 | `_row_depth(graph: _CycleGraph) -> dict[_Node, int]` | 輪の検査と同じ行の単位のグラフ（`_cycle_graph`）で、各節点の前に並ぶ、終わっていない待ちの鎖の長さ（深さ）を返す。待つ先の無い節点が 0。計画のどれかのレーンが後ろの行の after を持つときだけ使う |
| `wakeable_lanes` | 同上 | 変更 | 変えない | 計画のどのレーンも後ろの行の after を持たなければ、これまでどおりレーンの深さ（`_after_depth`）で並べる。持つレーンがあれば、`_cycle_graph` を 1 回作り、各レーンの次に起動する行を、その行の節点の深さ（`_row_depth`）の小さい順に並べる。同じ深さは計画の並び。空きが 2 未満のときは、次に起動する行ごとに、その行に効く `after` と後ろの行の after（`tail_refs`）のうち、満たされていない値を集める。その値が指す側（待ち先のレーンか行。今の `_after_sources` が引く起点）に未着手の行が残っていれば、その次に起動する行（待つ側）を候補から外す。待つだけで起動の枠を使い、待ち先が起動できなくなるのを避けるためである |

- `tail_refs`
  - 事前条件: `rows` は `spec.name` のレーンの行（`_rows_of(lanes, spec.name)`）
  - 事後条件: `key` が `rows` に無ければ空。基準の行が `rows` に無い値は返さない（I38 は `_after_errors` が知らせる）。`key` が基準の行と同じなら、基準の行は `key` より前ではないので、その値を返さない
- `implementation_wait`
  - 事後条件: レーンの `after` の値が先、後ろの行の after の値が後ろに並ぶ（これまでの並びを先頭に保つ）

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `tail_refs` | 基準の行 `r3` が `key` の行 `r4` より前 | 値を返す |
| `tail_refs` | 基準の行と `key` が同じ、か基準の行が後ろ | 返さない |
| `tail_refs` | 基準の行の後ろに `row add` で足した行（受け入れ条件 3 の「末尾に行を足しても」） | 足した行も基準の行より後ろなので返す |
| `wakeable_lanes` | `free` が None か 2 以上 | 絞らない（これまでどおり） |
| `wakeable_lanes` | `free` が 2 未満で、返す行に効く満たされていない値のどれかについて、値が指す側に未着手の行が残る | その行を外す |
| `_row_depth` | グラフに輪がある（書き込みの検査より前からある違反） | 深さを求めず、すべて 0 とみなす（並びは計画の並びになる。今の `_after_depth` が輪でも止まるのと同じ扱い） |

起動の並びを、レーンの `after` のグラフの深さから、行の単位のグラフの深さへ変える。中ほどの行を移すと、レーンの単位では輪になるためである。移した先の `lb` は元の `la` の前の行を待ち、`la` の後ろの行は `lb` を待つ。行の順序は正しくても、レーンに縮めると `la → lb → la` になる。今の `_after_depth` は輪の所で止まるので、辺を足しても `la` が `lb` より先に並びうる。例えば、`la`・`lc` の中ほどから `lb`・`ld` へ移し、`la/r2`・`lc/r2` が完了した後を考える。`la`・`lc` の次の行は、移した先の `lb/r1`・`ld/r1` を待っている。空き 2 枠を `la`・`lc` の次の行が使うと、その 2 行は実装へ入れずに待ち、待たれている `lb/r1`・`ld/r1` は起動できない。行の単位の深さでは、`lb/r1`・`ld/r1` の深さが `la`・`lc` の次の行より小さいので、先に並ぶ。

行の単位の深さを使うのは、計画のどれかのレーンが後ろの行の after を持つときだけにする。行の単位のグラフを作ると、呼び出しごとに終わっていない行 N 件を調べ、レーンの中の辺を N 本張る。これは、レーンとその `after` だけを見る今の `_after_depth` より大きい。後ろの行の after が無い計画では、レーンの中で後ろの行が前の行の待ち先になることは無いので、レーンの単位の深さで並べても、待たれている行が後回しになることは無い。そのため、中ほどの移動を使わない利用者の `status` や起動の候補の計算は、これまでと同じ費用で済む。

| 計画 | 並びの決め方 | 1 回の呼び出しの処理 |
| --- | --- | --- |
| どのレーンも後ろの行の after を持たない | `_after_depth`（これまでどおり） | レーンの数と `after` の値の数に比例 |
| 後ろの行の after を持つレーンがある | `_cycle_graph` と `_row_depth` | 終わっていない行の数と値の数に比例 |

実装の PR では、`wakeable_lanes` を 1 回呼ぶときに `_cycle_graph` が調べた行の数と張った辺の数を数える。中ほどの移動を使わない計画（`_after_depth` を使う）と、中ほどの N−2 行を移した計画（N は 10 と 50）の両方で数え、下の計算量の段落の 3 つの数と一緒に本文に書く。

計算量は、レーンの全行の待ちを求める処理（`_order_graph`・`wakeable_lanes`）で、基準の行をどう調べるかによって決まる。同じレーンの中ほどの行を繰り返し移せるので、基準の行は 1 つとは限らない。先頭と末尾を残して中ほどの行を順に移すと、元の行の数 N に対して基準の行は N−2 まで増える。そのため、次の 2 つの方式を比べ、後者を採る。

| 方式 | 基準の行を調べる回数（1 レーン） | 採否 |
| --- | --- | --- |
| 行ごとに `tail_refs` を呼び、すべての基準の行を調べる | 行の数 × 基準の行の数。最大で N×(N−2) | 採らない。未変更の計画に比べ、`_order_graph` を 1 回作るたびに、待ちの出力とは関係の無い確認が最大 N×(N−2) 回増える |
| `_tail_walk` で並びを 1 回たどり、基準の行を通ったときだけ効く値の並びを作り直す | 行の数 ＋ 基準の行の値の数 | 採る |

待ちの出力そのもの（行ごとに効く値を辺として張る数）は、どちらの方式でも同じで、「基準の行より後ろの行の数 × 効く値の数」の和である。これは待ちを表すのに必要な量なので減らせない。減らすのは、出力の外の走査（基準の行を調べる回数）と、値の並びのコピーである。

`_tail_walk` は、基準の行を通るたびに、効く値の並びを作り直す（それまでの値をコピーする）。全行に辺を張る `_order_graph` では、作り直した並びを後ろの行が使うので、コピーは出力に見合う。1 行だけを問う入口（`wakeable_lanes` の絞り込みなど）で `_tail_walk` を使うと、途中の基準の行で作り直した並びは使われない。中ほどの移動が M 回あるレーンの末尾の行を調べるたびに、コピーが最大 M×(M+1)/2 件増える。そのため、1 行だけを問う入口は `tail_refs` を使い、値を 1 つの並びに足していって、候補の行の位置で 1 回だけ取り出す。

実装の PR では、次の 3 つを分けて数えて示す。数える計画は、N 行のレーンで中ほどの N−2 行を順に移したもので、N は 10 と 50 とする。数えた結果は PR の本文に書き、時間を測るテストや回数を固定するテストは足さない。

| 数えるもの | 入口 |
| --- | --- |
| 基準の行を調べた回数 | `_order_graph` を 1 回作るとき、`wakeable_lanes` を空き 1 枠で 1 回呼ぶとき |
| 張った辺の数 | `_order_graph` を 1 回作るとき |
| 値の並びへのコピーの件数 | 同上の 2 つの入口 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `tail_refs` | `_after_sources`・`_rows_matching`（`after` の起点を引く） | `grep -n "def _after_sources\|def _rows_matching" plugins/ndf/src/ndf/progress/lane/rules.py` | 使えない。どちらも「値が指す側」の行を引く関数で、「値が効く側」の行（待つ行）を選ぶ関数は無い |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `tail_refs` | `{r3: [lb/r1]}` で `r4` に `lb/r1` を返す | `r3` 自身・`r2` には返さない。末尾に足した `r5` にも返す。`key` が無ければ空 | 基準の行がレーンに無い値は返さない |
| `_tail_walk` | 基準の行が 2 つ（`{r2: [lb/r1], r4: [lc/r1]}`）のレーンで、`r3` に `lb/r1`、`r5` に `lb/r1`・`lc/r1` を返し、どの行についても `tail_refs` と同じ値を返す | 基準の行を持たないレーンでは、どの行にも空を返す | — |
| `implementation_wait` | 受け入れ条件 1 の後、`(la, r4)` が `lb/r1` を含み、`lb/r1` の完了か中止で外れる | `(lb, r1)` は `la/r2` の完了まで空にならない | — |
| `_order_graph` | `la/r4` と `lb/r1` の間に辺があり、I13 が同時に動き得る組として扱わない | — | — |
| `_row_depth`・`wakeable_lanes` | `la`・`lc` の中ほどの作業を `lb`・`ld` へ移す。あわせて計画の先頭に、`after` で移動元のレーン `la`・`lc` の作業を指す別のレーンを置く（レーンの深さに後ろの行の after の辺を足しただけの並べ方では、`la`・`lc` が `lb`・`ld` より前に来る状況を作るため）。`la/r2`・`lc/r2` が完了した後、空き 2 枠のとき `lb/r1`・`ld/r1` が `la`・`lc` の次の行より前に並ぶ | どのレーンも後ろの行の after を持たない計画では、これまでと同じ並びを返し、`_cycle_graph` を作らない。空き 1 枠で、起点に未着手の行が残る待つ行を外す。輪のある計画でも止まらずに計画の並びで返す | — |

## 輪の検査と断りの文

満たす決定: 決定 3・決定 4、受け入れ条件 5・8・9・10、不変条件 I21・I38

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_cycle_graph` | `plugins/ndf/src/ndf/progress/lane/rules.py` | 新設 | `_cycle_graph(view: PlanView, lanes: Lanes) -> _CycleGraph` | 決定 3 の表のとおり、終わっていない行とレーンの終わりを節点にした辺と、レーンをまたぐ辺ごとの出どころを作る |
| `_cycle_text` | 同上 | 新設 | `_cycle_text(view: PlanView, lanes: Lanes, cycle: Sequence[_Node], graph: _CycleGraph, fresh: Optional[Fresh]) -> str` | `graphlib` が返した輪の節点の並びから、設計書の「入出力のコントラクト」の形の断りの文を作る。レーンの `after` の値は、持つレーンが `fresh` にあるかで直し方の案内を分ける |
| `_after_errors` | 同上 | 変更 | 前: `(view, lanes) -> list[str]`。後: `(view: PlanView, lanes: Lanes, fresh: Optional[Fresh] = None) -> list[RuleError]` | `after` と `tail_after` の値の先の確かめ、I38 の確かめ、`_cycle_graph` の輪の検査をまとめて返す。`fresh` を `_cycle_text` へ渡す |
| `plan_findings` | 同上 | 新設 | `plan_findings(view: PlanView, lanes: Lanes, fresh: Optional[Fresh] = None) -> list[RuleError]` | 計画の決まりの違反を、同じ違反かを比べるキーと、利用者に見せる文の組で返す。今の `plan_errors` の本体をここへ移す |
| `plan_errors` | 同上 | 変更 | 前: `(view, lanes) -> list[str]`。後: `(view: PlanView, lanes: Lanes, fresh: Optional[Fresh] = None) -> list[str]` | `plan_findings` の文だけを返す。文を表示するだけの呼び手のために残す |
| `checked_write` | `plugins/ndf/src/ndf/progress/lane/__init__.py` | 変更 | 末尾に `fresh: Optional[Fresh] = None` を足す | 書く前と書いた後の違反を、文ではなく `plan_findings` のキーで比べる。新しく当たった違反の文は `fresh` を渡して作る |
| `cancel_row` | 同上 | 変更 | 末尾に `fresh: Optional[Fresh] = None` を足す | `fresh` を `checked_write` へ渡す |
| `_plan_errors`・`_new_errors`・`_errors_now` | `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | `_plan_errors`・`_new_errors` の末尾に `fresh: Optional[lane.Fresh] = None` を足す。`_errors_now` と `_new_errors` の `before` は、文の集合からキーの集合に変える | 違反をキーで比べ、新しく当たった違反の文を `fresh` を渡して作る。計画を作る経路（`create_plan`。`init`・`start`）は計画のファイルの全レーンを、`lane add`（`--replace` を含む）は足すレーンを渡す |
| `_adds_errors` | `plugins/ndf/src/ndf/progress/plan/run_order.py` | 変更 | 変えない | 既定の順序を足す前と後の違反を、文ではなくキーで比べる |
| `resolve_after` | `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | 変えない | 作業の名前で指すレーンを作業に無い名前で書いた断りに、作業の名前で書くことと指せる作業の名前を添える |

- `_after_errors`
  - 事後条件: レーンの `after` だけを持ち、どの行もまだ終わっていない計画では、これまでと同じ入力で輪を断る（文の形は変わる）
  - 事後条件: 同じ計画を 2 回検査すると同じキーを返す。節点と辺は `view.lanes` と行の並びの順にたどり、集合の順に頼らない
- `plan_findings`
  - 事後条件: 輪（I21）の違反のキーは、`I21:` に、輪の中でレーンをまたぐ辺の出どころ（値を持つレーン・基準の行・保存した値）を並べ替えて続けたものである。行の状態の表示名と、直し方の案内（`fresh` で変わる部分）はキーに入れない。ほかの違反のキーは、これまでの文のままである

違反を文ではなくキーで比べるのは、同じ違反の文が書き込みの途中で変わるためである。これまで `checked_write` と `_new_errors` は、書く前と後の文の一致で「新しく当たった」かを決めていた。例えば、`a3` を `lb` へ移すときに、足す `lb` の設定ファイルの `after` に `la/a4` を書くと、この書き込みは輪を作るので断られるべきである。`_add_lane` は、後ろの行の after を書いた後で `cancel_row` を呼び、元の行 `la/r3` を中止にする。`cancel_row` の中の `checked_write` から見ると、この輪は自分が書く前からある。ところが、輪の文に入る基準の行 `la/r3` の表示が「未着手」から「中止」に変わるので、文で比べると、同じ輪が新しい違反として見つかる。その結果、最後の `_new_errors` に届く前に `checked_write` が断り、足そうとした `lb` を `set --after` で直すよう案内してしまう。キーで比べれば、`cancel_row` の検査では同じ輪とみなして通し、最後の `_new_errors` が、足すレーンを `fresh` に入れた文で断る。`checked_write` が先に断る場合に備えて、`cancel_row` にも同じ `fresh` を渡す。
- `_cycle_graph`
  - 事後条件: 辺の数は「終わっていない行の数 ＋ 終わっていない先を指す値の数」以下である（レーンの中の並びの辺は、終わっていない行 1 つにつき 1 本）。`edges` は集合なので、始点と終点が同じ値は 1 本の辺にまとまる。例えば、最初の終わっていない行が基準の行より後ろにあるレーンで、レーンの `after` と後ろの行の after が同じ行を指すと、どちらも同じ始点から同じ終点へ張るので、辺は 1 本になる
  - 事後条件: 1 本の辺にまとまった値の出どころは、`sources` にすべて残す。上の例では、その辺の出どころはレーンの `after` と後ろの行の after の 2 件である。断りの文で、利用者が `set --after` で直せるレーンの `after` を落とさないためである
- `_cycle_text`
  - 事前条件: `cycle` は `graphlib.CycleError.args[1]`（先頭と末尾が同じ節点で、各節点が次の節点の直前に終わるもの）

### 処理の手順

`_cycle_graph` の辺の張り方は、設計書の決定 3 の表を次の判定に下ろしたものである。

| 値の出どころ | 値が指す先の状態 | 始点 | 終点 |
| --- | --- | --- | --- |
| レーンの中の並び | — | 終わっていない行 | 同じレーンで次の終わっていない行。無ければ `(レーン, None)`（レーンの終わり） |
| レーンの `after` の `<レーン>/<行>` | 行が終わっていない | その行 | 待つレーンで最初の終わっていない行。無ければ待つレーンの終わり |
| 同上 | 行が完了か中止 | 辺を張らない | — |
| レーンの `after` の `<レーン>` | `after_met` が偽（終わっていない行が残る。行を持たないレーンも含む） | 指すレーンの終わり | 上と同じ |
| 同上 | `after_met` が真（行があり、すべて完了か中止） | 辺を張らない | — |
| 後ろの行の after の値 | レーンの `after` の値と同じ判定（`<レーン>/<行>` を指す値なら指す行が終わっていないとき、`<レーン>` を指す値なら `after_met` が偽のとき） | レーンの `after` の値と同じ（指す行か、指すレーンの終わり） | 基準の行より後ろで最初の終わっていない行 |
| 同上（基準の行より後ろに終わっていない行が無い） | — | 辺を張らない | — |
| 指す先が計画に無い・行が無い | — | 辺を張らない（`_after_errors` の先の確かめが知らせる） | — |

後ろの行の after は、基準の行より後ろの行だけを待たせる値である。後ろに終わっていない行が無ければ、今その値で待つ行は無いので、辺を張らない。レーンの終わりへ張ると、待つ行が無いのに輪を作ってしまう。例えば、`la/r3` を `lb` へ移した後、`la/r2` が未着手のまま最後の `la/r4` を中止したとする。ここで `set lb --after la` を打つと、`la` の終わりから `lb/r1` への辺が張られる。後ろの行の after の値をレーンの終わりへ張ると、`lb/r1` から `la` の終わりへの辺もでき、解ける順序なのに I21 で断ってしまう。

後で `row add` が基準の行より後ろに行を足すと、その行に値が効くようになる。`row add` は `checked_write` を通り、書いた後の計画で `_after_errors` を走らせる。そのとき、足した行は基準の行より後ろの最初の終わっていない行になり、辺が張られる。そのため、足した行に効く待ちが輪を作るなら、`row add` が I21 で断る。

レーン全体を指す値で、指すレーンの行がすべて終わっているときに辺を張らないのは、決定 3 の「終わった行は順序を縛らない」をレーンの終わりにも当てるためである。行の値で終わった行へ辺を張らないのと同じ扱いで、これを外すと、行がすべて終わったレーンを経由する輪をこれまでどおり断ってしまう。行を持たないレーンは `after_met` が偽なので、終わりの節点から辺を張る（決定 3 の「行を持たないレーン」）。

`_cycle_text` は次の順に文を組む。

| 部分 | 作り方 |
| --- | --- |
| 先頭 | `after が輪になる（I21）: ` に、節点のレーンの名前を隣り合う同じ名前をまとめて ` → ` でつないだ並び（例: `la → lb → la`） |
| 辺の出どころ | 隣り合う節点の組のうち、`_CycleGraph.sources` に出どころがある組（レーンをまたぐ辺）を輪の順に、`、` でつないで括弧に入れる |
| レーンの `after` の出どころ | `レーン <持つレーン> の after: <表示の値>` |
| 後ろの行の after の出どころ | `レーン <持つレーン> の行 <基準の行>（作業 <作業の名前>、<状態の表示名>）より後ろの待ち: <表示の値>。lane add --replace が書いた値で、set では変えられない`。基準の行が作業を持たなければ `（<状態の表示名>）` だけにする |
| 表示の値 | 指す行が作業の名前を持ち、そのレーンが `sprint_plan` を持てば `<レーン>/<作業の名前>（行 <レーン>/<行>）`。ほかは保存した値のまま |
| 末尾 | 輪にあるレーンの `after` の出どころを、持つレーンが保存済みか、このコマンドで足すレーン（`fresh`）かで 2 つに分け、それぞれ下の表の文で続ける。値は `レーン <持つレーン> の after の <作業の名前か保存した値>` を `、` でつなぐ。両方あれば保存済みの側を先に書く。レーンの `after` の出どころが 1 つも無ければ `。この書き込みは、移した作業の順序と食い違う。移す行か順序を見直す` |

レーンの `after` の値の直し方は、そのレーンが保存済みかどうかで変わる。断られた書き込みは丸ごと戻るので、このコマンドで足そうとしたレーンは保存されていない。そのレーンを `set --after` で指しても、レーンが無いので直せない。そこで、`fresh` のレーンの値は、コマンドに渡したファイルで直すよう案内する。

| 値を持つレーン | 入口 | 末尾の文 |
| --- | --- | --- |
| 保存済みのレーン | どの入口でも | `。set --after で直せる値: <値の並び>` |
| このコマンドで足すレーン | `lane add`（`--replace` を含む） | `。追加するレーンの設定ファイルの after で直す値: <値の並び>` |
| 同上 | `init`・`start`（計画を作る） | `。計画のファイルの after で直す値: <値の並び>` |

例: `la` の中ほどの作業 `a3` を、`after` に `la/a4` を書いた新しいレーン `lb` の設定で移すと、輪の出どころは `lb` の `after` の `la/a4` と、`la` の後ろの行の after になる。`lb` は書き込みごと戻るので、末尾は `。追加するレーンの設定ファイルの after で直す値: レーン lb の after の la/a4` になる。

`Fresh` は `NamedTuple`（`lanes: frozenset[str]`・`entry: Literal["lane_add", "create"]`）で、`lane/rules.py` に置き、`lane/__init__.py` が同じ名前で公開する。`fresh` が None なら、どのレーンも保存済みとして扱う（`set` と行の組み換えの経路）。`lane add` は、`--replace` の有無によらず、足すレーンを `Fresh` に入れて `cancel_row` と `_new_errors` に渡す。

`resolve_after` の文は、作業の名前で指すレーン（`works` にあるレーン）に作業に無い名前を書いたときだけ変える。

| 条件 | 文 |
| --- | --- |
| 指せる作業がある | `after の先 <値> がレーンの作業に無い（I21）。レーン <レーン> は作業の名前で指す（行のキーでは指せない）。指せる作業: <作業の名前の並び>`（作業の名前は行の並び順に、カンマと空白で区切る） |
| 指せる作業が無い（すべて中止） | `after の先 <値> がレーンの作業に無い（I21）。レーン <レーン> は作業の名前で指す（行のキーでは指せない）。指せる作業は無い` |
| 中止した行の作業の名前（`gone` に当たる） | 変えない（これまでの案内のまま） |

- 繰り返しの終わる条件: `graphlib.TopologicalSorter(...).prepare()` は輪を 1 つ見つけた時点で `CycleError` を上げる。1 回の検査で知らせる輪は 1 つで、これまでと同じである
- 計算量の注意: 節点は「終わっていない行の数 ＋ レーンの数」、辺は上の事後条件の上限以下で、どちらも行と値の数に比例する。所要の測り方は設計書の決定 3 の代償のとおり実装の PR で示す

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `_Node` | 型（`tuple[str, Optional[str]]`。レーンと行のキー。行のキーが None ならレーンの終わり） | `plugins/ndf/src/ndf/progress/lane/rules.py` | — |
| `_EdgeSource` | 型（`NamedTuple`: `holder: str`・`base: Optional[str]`・`value: str`。`base` が None ならレーンの `after`、あれば後ろの行の after の基準の行） | 同上 | — |
| `_CycleGraph` | 型（`NamedTuple`: `edges: dict[_Node, set[_Node]]`・`sources: dict[tuple[_Node, _Node], list[_EdgeSource]]`） | 同上 | — |
| `Fresh` | 型（`NamedTuple`: `lanes: frozenset[str]`・`entry: Literal["lane_add", "create"]`。このコマンドで足すレーンと入口） | 同上（`lane/__init__.py` が公開する） | — |
| `RuleError` | 型（`NamedTuple`: `key: str`・`text: str`。違反を比べるキーと、利用者に見せる文） | 同上（`lane/__init__.py` が公開する） | — |

`graphlib` には先に終わるものの集まり（predecessors）を渡すので、`edges` を待つ側から引ける形に裏返して渡す。`CycleError.args[1]` の並びは「各節点が次の節点の直前」なので、隣り合う組 `(u, v)` がそのまま `sources` のキーになる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_after_errors` | 輪がある | 書き込みが待ちの輪を作った | `graphlib.CycleError` | 呼び出し元へ返す（違反の一覧に足す） | 呼び手の `Refused` が `_cycle_text` の文を出し、終了コード 1 | トランザクションごと戻る。値を直して再実行できる |
| `_after_errors` | 後ろの行の after の基準の行がレーンに無い（I38） | `--replace` 以外の書き込みか事象の改ざん | 基準の行のキーと `_rows_of` の照合 | 呼び出し元へ返す | `レーン <レーン> の後ろの行の after の基準 <行> がレーンの行に無い（I38）`、終了コード 1 | 同上 |
| `_after_errors` | 後ろの行の after の値の先が計画に無い | 同上 | レーンの `after` と同じ照合 | 呼び出し元へ返す | `レーン <レーン> の行 <基準の行> より後ろの待ちの先 <値> が計画に無い`（行が無ければ「レーンの順番表に無い」）、終了コード 1 | 同上 |
| `resolve_after` | 作業の名前で指すレーンに無い名前を書いた | 行のキーか誤った作業の名前を書いた | `works[name].get(rest)` | 呼び出し元へ返す（`_refuse_if`） | 上の表の文、終了コード 1 | 何も書かない。作業の名前で書き直して再実行できる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_cycle_graph` | `_order_graph`（行の前後の鎖） | `sed -n 149,170p plugins/ndf/src/ndf/progress/lane/rules.py` | 使えない。`_order_graph` は終わった行も節点にし、レーン全体の値をレーンの末尾の行から引くので、決定 3 の「終わった行を外す」「レーンの終わりの節点」と合わない。I13 の判定には終わった行も節点にした形が要るので、`_order_graph` の節点の形は変えずに、輪の検査のグラフを別の関数に分ける |
| `_cycle_graph` | `graphlib`（標準ライブラリ） | 設計書の外部の調査の LIB1 | 使う（輪の検出だけ） |
| `_cycle_text` | `model.label`（状態の表示名） | `grep -n "def label" plugins/ndf/src/ndf/progress/model.py` | 使う |
| `_cycle_text` | `_shown_value`（触る場所の表示） | `sed -n 768,784p plugins/ndf/src/ndf/progress/lane/rules.py` | 使えない。触る場所の 2 つを並べる関数で、`after` の値の表示とは別物 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_cycle_graph` | レーン 3 本（1 本は行なし）・行 5 行・`after` の値 2 件・後ろの行の after の値 1 件（どれも別の辺になる値）で、辺が「行の数＋値の数」 | 行がすべて終わったレーンを指す値・終わった行を指す値では辺を張らない。行を持たないレーンを参照する側と参照される側に置いた輪を見つける。基準の行より後ろの行がすべて終わったレーンの後ろの行の after では辺を張らない。最初の終わっていない行が基準の行より後ろにあるレーンで、レーンの `after` と後ろの行の after が同じ行を指すと、辺は 1 本で、その辺の `sources` に 2 件とも残る | — |
| `_after_errors` | 受け入れ条件 1 の後の計画で空。設計書の決定 3 の例（`a1`〜`a5`、2 回目の移動）で空。`la/r3` を `lb` へ移し、`la/r2` を未着手のまま最後の `la/r4` を中止した後、`lb` の `after` に `la` を書いても空 | レーンの `after` だけの既存の輪の入力（`test_lane.py`・`test_plan.py` の既存の場合）を今も断る。上の中止の後に `la` の末尾へ `row add` した行が輪を作るなら、`row add` を I21 で断る | I38 の基準の行が無いと知らせる。後ろの行の after の先が無いと知らせる |
| `_cycle_text` | 設計書の例の `set lb --after la/a1 la/a2 la/a4` の断りの文が、`la/a4（行 la/r4）`・`lb/a3（行 lb/r1。…set では変えられない）`・`set --after で直せる値` の `la/a4` を含む | 輪にレーンの `after` が無いとき、直せる値の代わりに「移す行か順序を見直す」を出す。同じ辺にまとまったレーンの `after` と後ろの行の after を、どちらも出どころに出す | `lane add --replace` で、足すレーンの設定の `after` が輪を作ると、`set --after` ではなく「追加するレーンの設定ファイルの after で直す値」を出す。`init` で計画のファイルの `after` が輪を作ると「計画のファイルの after で直す値」を出す |
| `plan_findings`・`checked_write` | 基準の行 `la/r3` を未着手から中止にしても、同じ輪のキーは変わらず、`cancel_row` の検査は新しい違反とみなさない | `fresh` を変えても、同じ輪のキーは変わらない | 設計書の例どおり、`lb` の設定ファイルの `after` に `la/a4` を書いて `a3` を移すと、`cancel_row` の検査は通り、最後の `_new_errors` が「追加するレーンの設定ファイルの after で直す値」の文で断る。計画は変わらない |
| `resolve_after` | `la/r3` を書くと「作業の名前で指す」と指せる作業の名前を出す | 中止した行の作業の名前を出さない。指せる作業が無いときの文 | 中止した行の作業の名前は、これまでの案内のまま |

## 行の中止・移動の決まり

満たす決定: 決定 1・決定 5、不変条件 I18・I39、設計書の「不変条件」の下の「移した作業を取りやめる」

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_tail_referenced` | `plugins/ndf/src/ndf/progress/lane/rules.py` | 新設 | `_tail_referenced(view: PlanView, lane: str) -> set[str]` | 別のレーンの後ろの行の after が指す、レーン `lane` の行のキーを返す |
| `change_errors` | 同上 | 変更 | 変えない | 後ろの行の after だけが指す行は、後ろへ回すことだけを断り、中止は通す |
| `move_row` | `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | 変えない | 計画の排他を取ってから、移す行に効く後ろの行の after に満たされていない値があれば断る（I39） |

- `change_errors`
  - 事後条件: 別のレーンの `after` が指す行は、これまでどおり中止も後ろへ回すことも断る。`_referenced` と `_tail_referenced` の両方に入る行は、`_referenced` の扱い（中止も断る）を採る
- `move_row`
  - 事前条件: 呼ぶ側は書き込みのトランザクションの中で呼ぶ（今のとおり）
  - 事後条件: 断ったときは事象を 1 件も書かない
  - 副作用: この設計で、PostgreSQL で `lane.lock_plan` を取るようにする（`pg_advisory_xact_lock`。同じトランザクションの中の `checked_write` が取り直しても待たない）

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `change_errors` | 行が `_referenced` にあり、中止か後ろへ回す | 断る（これまでどおり） |
| `change_errors` | 行が `_tail_referenced` にだけあり、後ろへ回す | 断る（I18） |
| `change_errors` | 行が `_tail_referenced` にだけあり、中止する | 通す |
| `move_row` | 行が作業を持つ（I37） | 断る（これまでどおり。I39 より先に確かめる） |
| `move_row` | 行に効く `tail_refs` の値のどれかが `after_met` で偽 | 断る（I39） |
| `move_row` | 効く値がすべて満たされているか、値が無い | これまでどおり移す |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `change_errors` | 後ろの行の after が指す行を後ろへ回した | 移した作業を、後ろで待つ行より後ろへ並べ替えようとした | `_tail_referenced` | 呼び出し元へ返す（`checked_write` が `Refused`） | `行 <レーン>/<行> は別のレーンの後ろの行の after が指していて、後ろへ回せない（I18）`、終了コード 1 | 何も書かない。取りやめるなら `row cancel` で中止できる |
| `move_row` | 満たされていない後ろの行の after が効く行を移した | `row add` で足した入力だけの行（作業を持たない行）を、移した作業が終わる前に移そうとした | `lane.tail_refs` と `lane.after_met` | 止める（`model.Refused`） | `レーン <レーン> の行 <行> には、終わっていない待ち（<値を , でつなぐ>）が後ろの行の after で効いていて、move では待ちが落ちる（I39）。lane add --replace <レーン>/<行> で移すか、待ち先が終わってから移す`、終了コード 1 | 何も書かない。待ち先が終わった後に再実行できる |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `move_row` と、同じ計画への `lane add --replace` | 計画の事象（`tail_after`）と元のレーンの行 | この設計で、`move_row` の先頭で `lane.lock_plan` を取るようにし、その後で計画を読む。I39 の確かめと行の中止・追加が同じ排他の中に入る。SQLite は書き込みのトランザクションが 1 つなので、今のまま | 断れば何も書かないので、同じコマンドを打ち直せる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_tail_referenced` | `_referenced` | `sed -n 452,456p plugins/ndf/src/ndf/progress/lane/rules.py` | 使えない。`_referenced` の結果は「中止も後ろへ回すことも断る」行で、後ろの行の after の行（後ろへ回すことだけ断る）を混ぜると中止まで断る。同じ形の関数を並べ、`change_errors` で扱いを分ける |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_tail_referenced`・`change_errors` | 受け入れ条件 1 の後、`lb/r1` の中止が通り、`implementation_wait(la, r4)` が空になる | `la` の `after` と後ろの行の after の両方が指す行は、中止を断る | `lb/r1` を後ろへ回すと I18 で断る |
| `move_row` | `lb/r1` が完了か中止の後、`la` の末尾に足した入力だけの行を移せる | 後ろの行の after の効かない行（基準の行より前）は、これまでどおり移せる | 受け入れ条件 1 の後、末尾に足した入力だけの行の `move` を I39 で断り、計画が変わらない |

## `--replace` の `after` の書き換え

満たす決定: 決定 1・決定 2・決定 5、受け入れ条件 1・2・3・6・7・8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_replace_afters` | `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | 前: `(view, rows, src, dest) -> tuple[list[str], dict[str, list[str]]]`。後: `(view: lane.PlanView, rows: lane.Lanes, src: tuple[str, str], dest: str) -> tuple[list[str], dict[str, dict[str, Any]]]` | 足すレーンの `after` に加える値と、レーン → `lane_changed` の中身（`after` と `tail_after` のどちらか、または両方）を返す |
| `_add_lane` | 同上 | 変更 | 変えない | `_replace_afters` が返した中身をそのまま `lane_changed` の `payload` にする。元の行を中止にする `cancel_row` と、書いた後の検査（`_new_errors`）の両方に、足すレーンを `Fresh(frozenset({足すレーン}), "lane_add")` として渡す。すべての検査を通った後、`tail_after` を書いていて保存先が版 2 なら `MigrationNeeded` を上げ、移行と一緒に走らせ直させる（「保存先の表の版」の節） |

戻り値の 2 つ目は、`after` の並びから事象の中身へ変える。元のレーンへは `tail_after` だけを書き、別のレーンへは `after` と `tail_after` の両方を書くことがあるためである。並びのままだと、`_add_lane` が「どのキーへ書くか」を分岐し直すことになる。

- `_replace_afters`
  - 事前条件: `_replace_target` が通った後に呼ぶ（元の行は未着手）
  - 事後条件: 返す中身は、変わったキーだけを持つ。`tail_after` を持つときは、そのレーンの後ろの行の after の全体（今の値に足した後のもの）で、`_changed_spec` の置き換えと合う
  - 事後条件: 値はどれも行のキー（`<レーン>/<行>`）か、元から入っていたレーン全体の値

### 処理の手順

足すレーンの `after` に加える値（1 つ目の戻り値）:

| 値 | 条件 |
| --- | --- |
| 元のレーンで元の行より前の終わっていない行 | これまでどおり |
| 元のレーンの `after` の満たされていない値 | これまでどおり |
| `lane.tail_refs(元のレーンの設定, 元のレーンの行, 元の行)` の満たされていない値 | この設計で足す（隣り合う作業を続けて移すとき） |

別のレーンの中身（元のレーン以外。2 つ目の戻り値）:

| そのレーンの値 | 書き換え |
| --- | --- |
| `after` の `<元のレーン>/<元の行>` | 移した先の行（`<足すレーン>/r1`）へ付け替える（これまでどおり） |
| `after` の `<元のレーン>` | 移した先の行を足す（これまでどおり） |
| `tail_after` の各基準の行の値 | 上の 2 行と同じ付け替えを、基準の行ごとに行う。変わればその全体を `tail_after` に書く |

元のレーンの中身（2 つ目の戻り値）。「後ろ」は元の行より後ろ、「前」は元の行より前の行を指す。

| 後ろに未着手の行 | 前に終わっていない行 | 元のレーンが `sprint_plan` を持つ | 書く中身 |
| --- | --- | --- | --- |
| 無い | — | — | 何も書かない（分岐 1） |
| ある | 無い | — | `after`: `[*今の after, 移した先の行]`（分岐 2。決定 5） |
| ある | ある | 持つ | `tail_after`: `{**今の tail_after, 元の行: [移した先の行]}`。`after` は書かない（分岐 3） |
| ある | ある | 持たない | `after`: `[*今の after, 移した先の行]`（これまでどおり。書いた後の検査が I21 で断る） |

`sprint_plan` を持たないレーン（`input`・`rows` で行を書いたレーン）では、前後に行があっても `tail_after` を書かず、これまでどおりレーンの `after` に移した先の行を足す。これまでと同じく、書いた後の検査が I21 で断るようにするためである（断りの文は、ほかの I21 と同じ `_cycle_text` の形になる）。前に終わっていない行があるので、`_cycle_graph` は「元のレーンの最初の終わっていない行 → 移した先の行 → 元のレーンの最初の終わっていない行」の輪を必ず見つける。

- 計算量の注意: 計画のレーンの数と各レーンの値の数に比例する（これまでと同じ）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_add_lane` | 書いた後の計画が決まりに当たる（I13・I19・I21・I34） | 移す作業が別のレーンと重なる、か輪になる | `_new_errors` と `checked_write`（今のまま） | 止める（`Refused`） | 当たった決まりの文。I21 なら `_cycle_text` の文。終了コード 1 | トランザクションごと戻り、元の行は未着手のまま、レーンは足されない（受け入れ条件 8）。直して再実行できる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_replace_afters` | 受け入れ条件 1 で `lb` の `after` が `la/r1`・`la/r2`、`la` の中身が `{"tail_after": {"r3": ["lb/r1"]}}` | 末尾の行では元のレーンの中身が無い。先頭の行（前がすべて終わっている）では `after` に足し、`tail_after` を書かない。隣り合う `a4` を `lc` へ移すと `lc` の `after` に `lb/r1` が入る。`lb/r1` をさらに `lc` へ移すと `la` の `tail_after` が `{"r3": ["lc/r1"]}` になる | `rows` で行を書いたレーンの中ほどの行は I21 で断る |
| `_add_lane` | 受け入れ条件 1 の後、`la/r3` が中止、`lb` に `a3` の行がある | 実行中・完了の行を指すと断られ、事象が増えない | I13・I19・I34 に当たる `--replace` が断られ、元の行が未着手のまま、レーンが足されない |

## 保存先の表の版

満たす決定: 設計書の「影響と危険」の「版の混ざり」、受け入れ条件 3

この設計では、表の版を 2 から 3 へ上げる（以下「移行」）のは、検査をすべて通った書き込みが後ろの行の after を必要とするときだけにする。移行と、その書き込みは、同じトランザクションで確定する。書き込みが断られれば移行も戻るので、保存先は版 2 のままである。保存先を開く処理（`open_store`・`ensure_schema`・`open_existing`）は、版 2 も版 3 も書き換えずに開く。移行の前は、旧版でも読める記録だけを書く。

移行を、保存先を開くたびや `--replace` を打つたびに行わない理由は次のとおりである。

- 移行後の形を要らない操作まで移行してしまう。`ndf lanes status` は `_where`・`_cmd_status`・`_ensure_keeper` で `open_store` を通る。旧版の見守りプロセスも、版の確認のためにこのコマンドを呼ぶ。開くたびに移行すると、その呼び出しで保存先が版 3 になり、見守りプロセス自身の次の DB の操作が失敗する
- 末尾・先頭の行の `--replace` や、検査で断られる `--replace` は、後ろの行の after を書かない。これらで版が上がると、同じ保存先を使う別の計画の旧版のワーカーが、`StoreFormatNewer` で作業を続けられなくなる
- PostgreSQL の移行は、表のロックを取って、ほかのトランザクションの終わりを待つ。要らない操作で移行すると、同じ表を使う別の計画の読み書きまで待たせる

### 移行の手順

移行で守る条件は、版を上げた後に、版 2 の検査を通った旧版の操作が書き込まないことである。旧版は、保存先を開くときに表の版を 1 回だけ確かめ、その後のトランザクションでは確かめ直さない。そのため、版の値を書き換えるだけでは足りない。例えば、旧版の `move` が版の検査を通った直後に移行と `--replace` が確定すると、`move` はその後で書き込み、I39 を知らずに後ろの行を移す。保存済みの後ろの行は、移した作業の完了を待たずに実装へ進める。

`lane add --replace` は、次の順に進む。

1. CLI の入口（`_dispatch`）は、保存先を開く前に、レーンの設定ファイルとスプリント実行計画のファイルを読んで確かめる（`_lane_add_input`）。ファイルの読み込みと形の検証は、この 1 回だけにする
2. いつもどおり保存先を開き、書き込みのトランザクションで `_add_lane` を最後まで走らせる。すべての検査（I13・I19・I21・I34・I18 など）を通った後、後ろの行の after を書いていて、`store.read_version` が 2 なら、`MigrationNeeded` を上げる。トランザクションは戻り、何も残らない。検査で断られたら、ここで `Refused` になり、移行は始まらない。後ろの行の after を書かない移動は、版 2 のまま確定する
3. `_dispatch` は `MigrationNeeded` を受けたら、保存先を閉じる。そのうえで `store.migrating` に、手順 1 で読んだ入力で `_add_lane` だけを走らせる関数を渡す。`migrating` は、旧版の操作を締め出したトランザクションを開いてその関数を呼ぶだけで、版の値はまだ書き換えない。排他の中では、ファイルを読み直さない
4. 2 回目の `_add_lane` は、排他の中で計画を読み直して書き込みを計算し直す。その結果が後ろの行の after を書くときだけ、同じトランザクションで `store.upgrade_version` を呼んで版の値を 3 へ書き換え、移動と一緒に確定する。1 回目と 2 回目の間に元の行より前の行が終わり、決定 5 のとおりレーンの `after` だけを書く移動に変わったときは、版を書き換えずに版 2 のまま移動を確定する。断られれば何も残らず、保存先は版 2 のままである。1 回目と 2 回目の間に別の書き込みが計画を変えていれば、2 回目の検査がそれを見て断る
5. 締め切りまでに締め出せなければ、何も書かずに断る。PostgreSQL では、排他を取った後の再検査と書き込みとコミットも、同じ締め切りまでに終わらなければ取り消す

| 保存先 | 旧版が版の検査から閉じるまで持つもの | `store.migrating` が取るもの | 1 回の試行の打ち切り |
| --- | --- | --- | --- |
| SQLite（既定の保存先） | `<実ファイル>.lock` の共有のロック。`open_store` も `open_existing` も、版を読む前に取り、保存先を閉じるまで持つ | 同じロックの排他。`db_lock(path, exclusive=True)` を待たずに試す。取れたら、そのまま DB の書き込みのトランザクションを始める | 待たずに試すので、試行は即座に終わる |
| PostgreSQL | 無い（版の検査とトランザクションは別の接続） | 1 つのトランザクションで、次の順に取る。(1) 表を作るときと同じキーの advisory lock を、待たない `pg_try_advisory_xact_lock` で取る。(2) 保存先のすべての表（`ndf_progress_*`）の `ACCESS EXCLUSIVE` のロックを、1 つの `LOCK TABLE ... IN ACCESS EXCLUSIVE MODE` の文で取る。(3) 移す計画のロック（`lane.lock_plan` と同じキー）を、待たない `pg_try_advisory_xact_lock` で取る | 待つのは (2) の表のロックだけで、その文の上限を 1 秒にする。(1) と (3) は待たずに試し、取れなければその試行を失敗にする。どの失敗でもトランザクションを戻し、取ったロックをまとめて放す。試行の外側の上限は下の「締め切りの守り方」にある |

PostgreSQL の締め切りの守り方は次のとおりである。`migrating` の全体（接続、試し直し、排他の取得、版の書き換え、`_add_lane` の走らせ直し、コミット）を、既存の `store_deadline.run` で 1 つの絶対の締め切りの中で動かす。接続には既存の `store_deadline.bounded_engine` を使う。これは、`open_existing` に締め切りを渡したときと同じ仕組みである。

| 区切る待ち | 区切り方 |
| --- | --- |
| 接続（複数のホストを並べた URL を含む） | 呼び出し元のスレッドが締め切りまでしか待たない（`store_deadline.run`）。`connect_timeout` はホストごとに効き、psycopg の下限は 2 秒なので、接続の引数だけでは全体の上限を守れないためである（[PostgreSQL の接続パラメーター](https://www.postgresql.org/docs/17/libpq-connect.html#LIBPQ-CONNECT-CONNECT-TIMEOUT) ） |
| 試行の前 | 接続を張った後と、各試行の前に、締め切りの残りを確かめる。残りが 1 回の試行の上限（1 秒）より短ければ、試さずに断る |
| 表のロックの文 | `statement_timeout` を 1 秒にして打つ |
| 排他を取った後の再検査・書き込み・コミット | `statement_timeout` を締め切りの残りに、`idle_in_transaction_session_timeout` を 1 秒に置き直す（同じ `SELECT` の中の `set_config`）。各文とコミットの前にも残り時間を確かめる（`store_deadline.guard_statements`）。この 2 つの上限が、呼び出し元が戻った後もサーバーが排他を持ち続けうる時間を決める（下の「締め切りに届いた後の扱い」） |

- SQLite: 排他が取れたなら、版の検査を通ってまだ閉じていない操作は無い。旧版も新しい版も、保存先を開いている間は共有のロックを持つためである
- PostgreSQL: すべての表をロックするのは、旧版の操作が最初に読む表が事象の表とは限らないためである。例えば、旧版の `move` は `read_machine` でステートマシンの表を読んでから `read_events` に進む。どれか 1 つの表に触れたトランザクションは、終わるまでその表のロックを持つ。そのため、すべての表のロックが取れたなら、SQL を 1 つでも打った旧版のトランザクションは残っていない
- PostgreSQL で `lock_timeout` ではなく `statement_timeout` を使うのは、`lock_timeout` が表ごとのロックの待ちに別々に効くためである（[PostgreSQL の lock_timeout](https://www.postgresql.org/docs/17/runtime-config-client.html#GUC-LOCK-TIMEOUT) ）。`lock_timeout` では、後の表を待つ間も、先に取った表の排他のロックが残り、別の計画の読み書きが表ごとに待たされる。`statement_timeout` はロックの文全体に 1 つの上限を置くので、1 回の試行で別の計画を待たせる時間は、上限の 1 秒までに収まる。`ACCESS EXCLUSIVE` のロックを待っている間は、後から来たほかのトランザクションもその表を待つので、上限は短くする
- PostgreSQL で advisory lock を待たない形で取るのは、待つ形だと `statement_timeout` を置いた表のロックの文まで進めないためである。表を作る処理（`_write_schema`）は同じキーを待つ形（`pg_advisory_xact_lock`）で取るが、移行で同じ形を使うと、ほかの `--replace` が移行のトランザクションを持っている間、後から来た `--replace` が待ち続ける
- PostgreSQL で移す計画のロックを表の排他の後に、待たずに取るのは、通常の書き込みとのデッドロックを避けるためである。通常の書き込み（例: 耐久ワークフローの `write_assign`）は、計画のロックを待ってから表を読む。移行が表の排他を持ったまま計画のロックを待つと、互いが持つロックを待つ形になる。この設計では、移行が待つのは表のロックだけで、待つ間は計画のロックを持たない。表の排他を取った後は、計画のロックを待たずに試すだけなので、互いを待つ形はできない。走らせ直す `_add_lane` の `lane.lock_plan` は、同じトランザクションが既に持つロックなので待たない
- PostgreSQL の `statement_timeout` の置き方は、`SET LOCAL` の値がトランザクションの終わりまで残ることに合わせる（[PostgreSQL の SET LOCAL](https://www.postgresql.org/docs/17/sql-set.html) ）。表のロックの文の前に 1 秒へ置き、ロックを取れたら締め切りの残りへ置き直す。1 秒のまま残すと、走らせ直す `_add_lane` の検査と書き込みで 1 秒を超える SQL が 1 つでもあると移行ごと取り消される。上限を外すと、全表の排他を締め切りの後も持ち続けうる。どちらの置き方も、advisory lock を試す `SELECT` の中で `set_config('statement_timeout', :limit, true)` として打ち、文を増やさない。`set_config` の第 2 引数は `text` なので、`:limit` には `'1000ms'` のように単位を付けた文字列をバインドする。ミリ秒の整数をそのまま渡すと、関数を解決できずに文が失敗する（[PostgreSQL の set_config](https://www.postgresql.org/docs/17/functions-admin.html#FUNCTIONS-ADMIN-SET) ）。`idle_in_transaction_session_timeout` も同じ形で渡す
- 試行が失敗したら、締め切りの残りがある間、1 秒空けて試し直す。試し直しの間は、ロックを何も持たない。接続は張ったまま保ち、トランザクションだけを開き直す
- 移行が要らない操作（末尾・先頭の行の `--replace`、`set`、`move`、行の起動、`status` など）は、移行を試さず、版 2 のまま続けられる
- PostgreSQL では、旧版の操作が版の検査を通ってから、トランザクションで最初の SQL を打つまでの間は締め出せない。旧版はこの間ロックを持たず、旧版のコードは変えられないためである。そこで PostgreSQL では、管理者が同じ保存先を使う旧版の停止を確認した後にだけ `--replace` で移行する（設計書の「未確認のまま残ること」の (B)）。版だけを上げる専用のコマンドは作らず、検査を通った移動と版上げを同じトランザクションで確定する。`migrating` は PostgreSQL で `PgTerms.old_stopped` と `PgTerms.old_settings_checked` の両方が真でなければ断る。この 2 つの値は、`migrating` を呼ぶ Task 7 で `--replace` の明示の引数として受け取る。省けば偽として断り、断りの文で確かめることと付ける引数を示す。NDF と AI は、人が確かめたと答えていないのに付けない

PostgreSQL の試し直しで接続をどう扱うかは、次の 2 つを比べて決めた。数は試行 1 回あたりで、`BEGIN` と `ROLLBACK`・`COMMIT` は数えない。

| 案 | 接続 | 表のロックで失敗した試行の SQL | 成功した試行の SQL | 採否 |
| --- | --- | --- | --- | --- |
| 試行ごとに接続を張り直す | 試行ごとに 1 本 | 2（表を作るときのキーを試して上限を 1 秒に置く `SELECT`、`LOCK TABLE`） | 3（上の 2 つ、計画のキーを試して上限を残りへ置き直す `SELECT`） | 採らない。取り合いが続くと、1 秒ごとに接続が 1 本増える |
| 接続を保ち、トランザクションだけ開き直す | 移行 1 回で 1 本 | 2（同上） | 3（同上） | 採る |

失敗した場所によって、試行の SQL の数は変わる。表を作るときのキーで失敗した試行は、最初の `SELECT` の 1 つだけである。計画のキーで失敗した試行は、表のロックを取った後に失敗するので、成功した試行と同じ 3 つを打つ。採る案では、advisory lock を待つ形で 1 回取っていたときと比べて、成功した試行の SQL は増えない。待つ形でも、advisory lock・上限の設定・表のロックの 3 つを打つためである。上限の読み取りと戻しのために SQL を別に打つことはしない。


#### 締め切りに届いた後の扱い

この設計では、呼び出し元が待つ上限と、サーバーが全表の排他を放す上限を分けて決める。締め切りに届いても、PostgreSQL のサーバーは、取り消しを受けるか上限に当たるまでトランザクションを続けるためである。また、コミットを送った後に締め切りに届いた場合は、確定したかどうかを呼び出し元はまだ知らない（[PostgreSQL の取り消しの要求](https://www.postgresql.org/docs/17/protocol-flow.html#PROTOCOL-FLOW-CANCELING-REQUESTS) ）。

| 上限 | 長さ | 決め方 |
| --- | --- | --- |
| 呼び出し元が待つ上限 | 締め切り ＋ 後始末の猶予（3 秒） | 締め切りに届いたら、下の後始末の確定結果の確認を別のスレッドで行い、呼び出し元はその絶対時刻まで結果を待つ。猶予を使い切ったら、結果を確かめられないまま戻る |
| サーバーが排他を放す上限（取り消しが届いたとき） | 取り消しが届いた時点 | 走っている文が取り消され、トランザクションが失敗する。接続を閉じるので、サーバーはその接続を終えて排他を放す |
| サーバーが排他を放す上限（取り消しが届かないとき） | 締め切り ＋ 排他を取った時点の締め切りの残り ＋ 1 秒 | 走っている文は、排他を取った後に置いた `statement_timeout`（その時点の残り）で止まる。その後の待ちは `idle_in_transaction_session_timeout`（1 秒）でサーバーが接続を切る。この上限は締め切りまでに収まると保証できない |

締め切りに届くか、コミットを送った後に通信が切れたら、次の順に後始末をする。取り消しとセッションの終了は既存の `store_deadline.run` だけが担当し、`migrating` は結果を読むだけにする。同じセッションへ取り消しを 2 回送らないためである。手順 2〜4 は使い捨てのスレッドで動かし、呼び出し元は 1 つの絶対時刻（締め切り ＋ 猶予。通信が先に切れたときは、その時点 ＋ 猶予）までしか待たない。

1. `store_deadline.run` が、置き去りにした接続へ取り消しを送り（`cancel_safe`）、終わらなければセッションを終わらせる
2. 元の接続が着いた先のサーバーへ短い接続を 1 本張り（URL のほかのホストは使わない）、置き去りにした接続のバックエンド（`backend_pid`）が `pg_stat_activity` から消えたかを、猶予の中で確かめる。消えていれば、そのトランザクションはもう確定も取り消しも終わっている
3. コミットを送る前に締め切りに届いていれば、手順 2 で消えたことを確かめた時点で「何も書いていない」と決まる
4. コミットを送った後に締め切りに届いていれば、手順 2 の接続で、今回の移動のトランザクションが書いたかを読む。移したレーンが計画にあるかだけでは判断しない。切断したトランザクションが戻った後に、別の操作が同じ名前のレーンを作りうるためである。照合には、移動と同じトランザクションで書く事象の `dedupe_key`（事象の表で一意。呼び手が移動ごとに新しく作る操作識別子）を使い、その値を持つ事象があるかを読む。あれば移行と移動は確定しているので、成功として返す。無ければ「何も書いていない」と返す。今回の確定を特定できる値が無い（呼び手が `PgTerms.confirm` を渡していない）ときは、手順 5 と同じく `MigrationUnknown` を返す
5. 猶予の中で手順 2 か 4 を確かめられなければ、「確定したか確かめられなかった」と返す（`MigrationUnknown`）。この文では「何も書いていない」と言わず、`ndf lanes status <計画>` で移したレーンの有無を確かめてから打ち直すよう案内する。サーバーが排他を放す上限（上の表の 3 行目）も添える

締め切りの前にコミットの応答を受け取れば、これまでどおりの成功か断りである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `SCHEMA_VERSION` | `plugins/ndf/src/ndf/progress/store.py` | 変更（定数） | `SCHEMA_VERSION = 3` | 自分が読み書きできる最も新しい表の版。旧版（2）は、版 3 の保存先を開くと `StoreFormatNewer` で止まる |
| `ensure_schema` | 同上 | 変更 | 変えない | 表の版が `IN_PLACE_FROM` か `SCHEMA_VERSION` なら、書き換えずに返す。表が無ければ版 2（`IN_PLACE_FROM`）で作る。版を書く前に、表を作るときの排他の中で版を読み直し、先に書かれていれば書き換えない。版 3 で作ると、旧版と同時に空の DB を開いたときに値が食い違い、旧版の `StoreFormatNewer` の文にクエリ引数の `password` が出る保存先が、移行の条件を確かめずにできるためである。版 1 はこれまでどおり作り直しの手順を示して止まる |
| `open_existing` | 同上 | 変更 | 変えない | 表の版が `IN_PLACE_FROM` か `SCHEMA_VERSION` なら、書き換えずに開いて返す |
| `migrating` | 同上 | 新設 | `migrating(url: str, root: Path, plan_key: int, deadline: float, body: Callable[[sa.Connection], T], pg: Optional[PgTerms] = None) -> T` | `PgTerms` は PostgreSQL だけが使う `old_stopped`・`old_settings_checked` と `confirm`（手順 4 の読み取り）を持つ。PostgreSQL では、次のどれかに当たれば、接続せずに `MigrationNotReady` で断る。(1) `old_stopped`（同じ保存先を使う旧版がすべて止まっていると人が確かめたこと）が偽。(2) `old_settings_checked`（同じ保存先を使う旧版の接続設定に、クエリ引数の `password`・`sslpassword` が無いと人が確かめたこと）が偽。別のホストや別の利用者の設定も含む。(3) 自分の接続 URL のクエリ引数に `password`・`sslpassword` がある。(2) を条件にするのは、この関数が見られるのは自分の URL だけで、移行の後に旧版がクエリ引数のパスワードを持つ設定で開くと、旧版の `StoreFormatNewer` の文にそのパスワードが出るためである。呼び手は推測で真を渡さない。`confirm` は、移動と同じトランザクションで書いた操作識別子（事象の `dedupe_key`）を持つ事象があれば `body` と同じ値を、無ければ None を返す。同じ名前のレーンがあるかでは判定しない（「締め切りに届いた後の扱い」の手順 4）。上の表の手順で旧版の操作を締め出したトランザクションを開き、締め出したことを接続の `info` に印として置いてから、`body(conn)` を呼ぶ。版の値は書き換えない（書き換えるのは `body` の中の `upgrade_version`）。`body` が例外なく返れば確定してその戻り値を返し、例外なら戻す。締め切りに届いたときは「締め切りに届いた後の扱い」の後始末をする。`plan_key` は、PostgreSQL で排他の後に試す計画のロックのキーに使う。PostgreSQL では、全体を上の「締め切りの守り方」のとおり `store_deadline.run` の中で動かす。締め出せなかった・接続できなかった・締め切りに届いたの区別と出す文は「異常系の処理」の表にある。SQLite の排他のロックはこの関数の中だけで取り、抜けるときに放す。呼び手は、この保存先を開いたまま呼ばない（自分の共有のロックと取り合って取れなくなるため） |
| `upgrade_version` | `plugins/ndf/src/ndf/progress/store.py` | 新設 | `upgrade_version(conn: sa.Connection) -> None` | 表の版が `IN_PLACE_FROM` なら `SCHEMA_VERSION` へ書き換える（`value = 2` の行だけを更新する）。接続に `migrating` の印が無ければ `MigrationNeeded` を上げ、旧版を締め出していない接続では版を上げない |
| `plan_lock_key` | `plugins/ndf/src/ndf/progress/lane/__init__.py` | 新設 | `plan_lock_key(plan_id: str) -> int` | 計画のロックの advisory lock のキーを返す。`lock_plan` と `migrating` の呼び手が同じキーを使うよう、今の `lock_plan` の中の計算を切り出す |
| `MigrationNeeded` | `plugins/ndf/src/ndf/progress/store.py` | 新設（例外） | `class MigrationNeeded(Exception)` | 検査を通った書き込みが版 3 を要し、保存先が版 2 であることを、呼び手へ知らせる。利用者には見せない |
| `MigrationBusy` | `plugins/ndf/src/ndf/progress/store.py` | 新設（例外） | `class MigrationBusy(durable.StoreStopped)` | 締め切りまでに保存先のロックを取れなかったこと |
| `MigrationUnknown` | `plugins/ndf/src/ndf/progress/store.py` | 新設（例外） | `class MigrationUnknown(durable.StoreStopped)` | コミットを送った後に締め切りに届き、後始末の猶予の中で確定したかを確かめられなかったこと |
| `read_version` | `plugins/ndf/src/ndf/progress/store.py` | 新設 | `read_version(conn: sa.Connection) -> Optional[int]` | 開いたトランザクションの中で、`ndf_progress_meta` の版の値を `SELECT` 1 つで読む。表の有無は問い合わせない。表が無ければ DB の誤り（SQLite の `no such table` など）がそのまま上がる。表があり版の行が無ければ None |
| `shown_target` | `plugins/ndf/src/ndf/progress/store.py` | 新設 | `shown_target(url: str) -> str` | 誤りの文に載せる接続先の表示を作る。backend の名前・ホスト・ポート・DB の名前だけを返し、利用者名・パスワード・クエリ引数を含めない（「異常系の処理」の資格情報を伏せる範囲の表） |
| `_translated` | 同上 | 変更 | 変えない | 接続の失敗の文に `shown_target` を載せ、取り合いの文にドライバーの原文を載せない。`except` の外で例外を上げ、元の例外を連鎖に残さない |
| `format_check` | `plugins/ndf/src/ndf/progress/lane/__init__.py` | 変更 | 変えない | `table_version` だけは `TABLE_VERSIONS` のどれかなら一致とみなし、ほかのキーはこれまでどおり完全一致で比べる |
| `plan_payload` | `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | 前: `(doc, source=None)`。後: `(doc: Mapping[str, Any], table_version: int, source: Optional[Mapping[str, Any]] = None)` | 計画の `created.formats` の `table_version` に、`lane.current_formats()` の値ではなく、渡された保存先の実際の表の版を記録する。呼び手は計画を書くトランザクションで `store.read_version` を読んで渡す |
| `_add_lane` | `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | 変えない | すべての検査を通った後、`_replace_afters` が `tail_after` を返していて、同じトランザクションの `store.read_version` が `SCHEMA_VERSION` でなければ、`store.upgrade_version` を呼ぶ。`migrating` の外では、`upgrade_version` が `MigrationNeeded` を上げる。`tail_after` を返さなければ、版を読まず、書き換えもしない |
| `_lane_add_input` | `plugins/ndf/src/ndf/progress/plan/cli.py` | 新設 | `_lane_add_input(a: argparse.Namespace) -> LaneAddInput` | 今の `_cmd_lane_add` の先頭にある、レーンの設定ファイルとスプリント実行計画のファイルの読み込みと検証を切り出す。`LaneAddInput` は読んだ設定・スプリント実行計画・`--replace` の値を持つ `NamedTuple` |
| `_cmd_lane_add` | 同上 | 変更 | 前: `(a, conn, repo)`。後: `(a: argparse.Namespace, conn: sa.Connection, repo: str, given: LaneAddInput)` | ファイルを読まず、渡された `given` で `add_lane` を呼ぶ |
| `_dispatch` | 同上 | 変更 | 変えない | `lane add` では、保存先を開く前に `_lane_add_input` を 1 回だけ呼ぶ。`MigrationNeeded` を受けたら、保存先を閉じてから、同じ `given` で `_cmd_lane_add` を呼ぶ関数を `store.migrating` に渡して 1 回だけ走らせ直す。走らせ直しでも `MigrationNeeded` なら（あり得ないが）断る |
| `_cmd_wait` | 同上 | 変更 | 変えない | SQLite では、通知を待つループの全体で保存先を開いたままにせず、読み取りのたびに `store.reading` で開いて閉じる。版の確認と通知の読み取りは、`reading` が渡す 1 本の接続の 1 つのトランザクションで行う。開くときに移行の排他に当たったら（`StoreInUse`・`StoreBusy`）、その回は読まず、最後に読んだ通知の番号を保ったまま次の読み取りまで待つ。PostgreSQL では、これまでどおりループの全体で 1 回だけ開く |
| `reading` | `plugins/ndf/src/ndf/progress/store.py` | 新設 | `reading(url: str, root: Path) -> ContextManager[sa.Connection]` | SQLite の保存先を、`open_existing(..., keep=False, read_only=True)` と同じ取り方の共有のロックで開き、接続を 1 本だけ張ってトランザクションを始める。そのトランザクションの中で `read_version` を打ち、`open_existing` と同じ判定（版 4 以上は `StoreFormatNewer`、表が無い・版 1 は `StoreNotReady`）をしてから接続を渡す。表が無いことは、`read_version` が上げる `no such table` の誤りで見分け、表の有無を別に問い合わせない。抜けるときに接続を閉じ、ロックを放す。`open_existing` は版の確認に別の接続を張るので、読み取りのたびに使うと接続が 1 本増えるためである |

- `migrating`
  - 事後条件: 確定したとき、表の版は `SCHEMA_VERSION` で、版を書き換えた時点で版 2 の検査を通った旧版の操作は残っていない（PostgreSQL では、人が旧版の停止を確かめていることが前提）。表の列は変わらない
- `_add_lane`
  - 事後条件: 後ろの行の after を持つ事象が確定するのは、同じトランザクションで表の版が 3 のときだけである
- `plan_payload`
  - 事後条件: 版 2 の保存先で作った計画は `table_version` 2 を記録する。旧版のワーカーがその計画の行を起動しても、`format_check` は通る

この設計では、通知を待つ間に保存先を開いたままにしないのを SQLite に限り、SQLite では版の確認と通知の読み取りを同じ短い接続で行う。締め出しの手段が SQLite と PostgreSQL で違い、開き直しの費用は接続の張り方で変わるためである。

これまでの `_cmd_wait` は、最初に 1 回だけ保存先を開き（`open_existing` 相当の版の確認で接続 1 本）、その後は読み取り 1 回ごとに通知を読むトランザクションの接続を 1 本張っていた（`NullPool` なので、トランザクションごとに接続を張り直す）。下の表の増分は、この 2 回目以降の読み取り 1 回あたりの、これまでとの差である。

| 案 | SQLite | PostgreSQL |
| --- | --- | --- |
| 読み取りのたびに `open_existing` で開いて閉じる | 共有のロックを読み取りの間だけ持つので、待機中に移行の排他が取れる。`open_existing` は版の確認（`_read_version`）に別の接続を張って閉じ、その後に通知の読み取りがもう 1 本張る。`_read_version` は表の有無の問い合わせ（`has_table`）と版の `SELECT` を打つ。増分は接続 1 本・SQL 2 回（5 秒ごとに上限まで待つ 1 回の実行で約 1,200 回）・ロックのファイルの取得と解放 | 開くたびに版を確かめる接続を別に張る。既定の上限まで待つと、5 秒ごとに 1 本、待機 1 回で約 600 本の接続が増える。締め出しは表のロックで行うので、増やしても移行の助けにならない |
| 読み取りのたびに `store.reading` で開いて閉じる（版の確認と通知の読み取りを同じ接続で行う） | 移行の排他が取れることは上と同じ。接続は読み取り 1 回に 1 本のままで増えない。`read_version` は表の有無を問い合わせず、版の `SELECT` 1 つだけを打つ（表が無いことは、その `SELECT` の誤りで見分ける）。増分は SQL 1 回（同じ実行で約 600 回）と、ロックのファイルの取得と解放 | — |
| ループの全体で 1 回だけ開く（これまで） | 待つ間ずっと共有のロックを持ち、移行の排他が取れない | 版の確認は最初の 1 回だけ。通知の読み取りは短いトランザクションなので、移行の表のロックは読み取りの合間に取れる |

そのため、SQLite は読み取りのたびに `store.reading` で開いて閉じ、PostgreSQL はこれまでどおり 1 回だけ開く。SQLite で読み取りごとに版を読み直すのは、移行の後に版の確認を飛ばすと、待っている間に別の版が保存先を書き換えても気付けないためでもある。

この設計で、版 2 の保存先へ新しい版が書く記録は、旧版でも読めるものに限る。旧版は `lane_changed` の知らないキーを読み飛ばすが、後ろの行の after は版 3 でしか確定しない。計画の作成は、上の `plan_payload` で実際の表の版を記録する。

保存先を開いたまま待つ経路は、`_cmd_wait` のほかにもありうる。実装の PR では、`open_store` と `open_existing` の呼び出しを 1 つずつ確かめ、待つ間に開いたままのものを同じ形に直して、確かめた結果を本文に書く。

### 処理の手順

| 関数 | 条件 | 結果 |
| --- | --- | --- |
| `ensure_schema` | 表が無い | `_write_schema` で版 2 の表を作る |
| `ensure_schema`・`open_existing` | 版 2 か 3 | 書き換えずに開く |
| `ensure_schema` | 版 1 | `StoreBroken`（作り直しの手順。これまでどおり） |
| `open_existing` | 表が無い・版 1 | `StoreNotReady`（これまでどおり） |
| `ensure_schema`・`open_existing` | 版 4 以上 | `StoreFormatNewer`（これまでどおり） |
| `_add_lane` | 検査で断られた | `Refused`。移行は始まらず、版は変わらない |
| `_add_lane` | 検査を通り、後ろの行の after を書かない（末尾・先頭の行の移動など） | 版によらず確定する。版は変わらない |
| `_add_lane` | 検査を通り、後ろの行の after を書き、版 3 | 確定する |
| `_add_lane` | 検査を通り、後ろの行の after を書き、版 2 | `MigrationNeeded`。何も残さない |
| `_dispatch` | `MigrationNeeded` を受けた | `store.migrating` の中で走らせ直す |
| `migrating` の中の走らせ直し | 検査を通り、後ろの行の after を書く | 版を 3 へ書き換え、移動と一緒に確定する |
| `migrating` の中の走らせ直し | 検査を通り、1 回目の後に前の行が終わったため、レーンの `after` だけを書く | 版 2 のまま移動を確定する |
| `migrating` の中の走らせ直し | 検査で断られた | 移行ごと戻す。版は 2 のまま |
| `migrating` | 締め切りまでにロックを取れない | `MigrationBusy`。何も書かない |
| `migrating`（PostgreSQL） | 接続が締め切りまでに終わらない・接続に失敗した | `StoreUnreachable`（URL とドライバーの原文を載せない）。何も書かない |
| `migrating`（PostgreSQL） | コミットを送る前に締め切りに届いた | 後始末で接続の終わりを確かめてから `StoreBusy`（何も書いていない） |
| `migrating`（PostgreSQL） | コミットを送った後に締め切りに届いた | 後始末で結果を読む。確定していれば成功、していなければ `StoreBusy`、確かめられなければ `MigrationUnknown` |
| 旧版の `ensure_schema` | 版 3 | `StoreFormatNewer` で止まる（旧版のコードのまま） |
| `format_check` | 計画の `table_version` が 2 か 3 | 一致とみなす |
| `format_check` | 計画の `table_version` がそれ以外 | `FormatMismatch`（これまでどおり） |

この設計でも、`ndf lanes status` と、その中で呼ばれる `_where`・`_cmd_status`・`_ensure_keeper` は、どれも保存先を開くだけで、表の版を書き換えない（これまでも、版 2 の保存先を開いて書き換えることは無かった）。旧版の見守りプロセスが新しい版の `status` を呼んでも、保存先は版 2 のままである。`status` の `metrics.formats` の `table_version` には、自分の最新の版ではなく保存先の実際の版を載せる。旧版の見守りプロセスは完全一致で比べるので、版 2 の保存先なら新しい版へ引き継がれる。`ndf lanes start --resume` も同じで、事前の確かめ（`_check_start` の `open_existing`）と、再開の書き込み（`open_store`）のどちらでも版 2 のまま進む。利用者が先に別のコマンドで保存先を移行する操作は要らない。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `IN_PLACE_FROM` | 定数（版の値だけを書き換えて使う、1 つ前の表の版） | `plugins/ndf/src/ndf/progress/store.py` | `2` |
| `TABLE_VERSIONS` | 定数（計画が記録した `table_version` として受ける値） | `plugins/ndf/src/ndf/progress/lane/__init__.py` | `(store.IN_PLACE_FROM, store.SCHEMA_VERSION)`。値を `store.py` の 2 つの定数から作り、同じ数を 2 か所に書かない |
| 移行の締め切り | `migrating` の `deadline` の長さ | `plugins/ndf/src/ndf/progress/store.py`（`limits` の既存の値を使う） | SQLite の `BUSY_TIMEOUT` と同じ長さ。新しい設定は足さない |
| 1 回の試行の上限と、試し直しの間隔 | PostgreSQL の表のロックの文に掛ける `statement_timeout` の値と、試行の間の待ち。接続と、排他を取った後の処理は移行の締め切りで区切り、advisory lock は待たない | 同上 | どちらも 1 秒 |
| 後始末の猶予 | PostgreSQL で締め切りに届いた後、置き去りにした接続の終わりと確定の有無を確かめる時間（「締め切りに届いた後の扱い」） | 同上 | 3 秒 |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 新しい版の複数の `--replace` が、同時に移行する | `ndf_progress_meta` の `schema_version` の行 | `migrating` の締め出し（SQLite の排他、PostgreSQL の advisory lock と表のロック） | 書き換えは `value = 2` の行だけを対象にする更新なので、2 回目は何も変えない。途中で止まってもトランザクションごと戻る |
| 旧版の操作が版の検査を通った後に、移行する | 保存先全体 | 上の「移行の手順」の表。締め出せなければ移行せず、`MigrationBusy` で断る | 断れば何も書かないので、旧版の操作が終わってから打ち直せる |
| PostgreSQL で、同じ計画への通常の書き込み（`write_assign` など）と移行が重なる | 計画のロックと保存先の表 | 通常の書き込みは計画のロックを待ってから表を読む。移行は表のロックだけを待ち、待つ間は計画のロックを持たない。表の排他を取った後は計画のロックを待たずに試し、取れなければ排他を放して試し直す。互いが持つロックを待つ形にならない | 移行の試行が戻るだけで、通常の書き込みは取り消されない。移行は締め切りの中で試し直す |
| PostgreSQL で、移行が全表の排他を持っている間の、別の計画の読み書き | 保存先の表 | 移行の締め切りまで待たされる。排他の中ではファイルを読まず、再検査と書き込みに締め切りの残りを上限として置く | 締め切りに届けば移行が取り消されて排他が放れ、待っていた読み書きは続く |
| SQLite で、新しい版の `ndf lanes wait` が通知を待っている間に、移行する | `<実ファイル>.lock` | `_cmd_wait` は、読み取りを終えて次の読み取りまで待機している間、共有のロックを持たないので、その間に移行の排他が取れる。読み取りの最中は共有のロックを持つので、移行はその読み取りが終わるまで取れない | 移行は締め切りの中で試し直す。移行中に読み取りが来たら、その回だけ読まずに待ちを続け、次の読み取りで通知を受け取る。利用者が打ち直す必要は無い |
| 移行の後に、旧版が保存先を開く | 保存先全体 | 取らない。旧版は版の検査で `StoreFormatNewer` で止まる | 旧版は止まった操作の記録を書かないので、元の行と待ちは残る。新しい版で開き直せば続く |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `migrating` | 移行の前と後の表の版と、結果（書き換えた・締め出せずに諦めた・走らせ直しが断られて戻した） | ログの INFO | 接続 URL（全体もその一部も出さない）。`render_as_string(hide_password=True)` は URL のパスワードの欄だけを伏せ、クエリ引数の `password` などはそのまま出すため（[SQLAlchemy の URL の出力](https://github.com/sqlalchemy/sqlalchemy/blob/main/lib/sqlalchemy/engine/url.py#L599-L635) 、[PostgreSQL の接続引数への変換](https://github.com/sqlalchemy/sqlalchemy/blob/main/lib/sqlalchemy/dialects/postgresql/_psycopg_common.py#L129-L144) ） |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `migrating` | 接続の失敗（認証の失敗・接続の拒否・コミットを送る前の切断） | DB の不調か接続の設定の誤り | SQLAlchemy の `OperationalError`。今の `_translated` は通さない（下の段落） | 止める（`StoreUnreachable`） | `ステートマシンの保存先へ繋げなかったので、中ほどの行を移せない（<例外の型の名前>）。DB へ繋がるかと接続の設定を確かめる`、終了コード 1。接続 URL もドライバーの原文も出さない | 何も書かない。原因を直せば打ち直しで通る |
| `migrating` | 接続が締め切りまでに終わらない | DB が応答しない、か複数のホストのどれにも繋がらない | PostgreSQL で、接続を張り終える前に `store_deadline.run` が締め切りに届いた | 止める（`StoreUnreachable`） | `ステートマシンの保存先への接続が締め切りまでに完了しなかったので、中ほどの行を移せない。DB へ繋がるかを確かめる`、終了コード 1 | 同上 |
| `migrating` | 締め切りまでにロックを取れない（取り合いを 1 回以上見た） | 締め切りの間ずっと、ほかのプロセス（旧版の NDF を含む）が保存先を使っていた | SQLite の `StoreInUse`、PostgreSQL の `pg_try_advisory_xact_lock` の偽・表のロックの文の `statement_timeout` | 止める（`MigrationBusy`） | `ステートマシンの保存先のロックを締め切りまでに取得できなかったので、中ほどの行を移せない。保存先を使い続けている NDF のプロセス（旧版を含む）がある`、終了コード 1 | 何も書かない。そのプロセスが終われば、打ち直しで通る |
| `migrating` | ロックを 1 回も試せなかった | 接続に時間を使い、接続を張り終えた時点で残りが 1 回の試行の上限（1 秒）より短かった | PostgreSQL の、接続の後の残りの確かめ | 止める（`MigrationBusy`） | `ステートマシンの保存先への接続に時間がかかり、保存先のロックを試す時間が残らなかったので、中ほどの行を移せない。DB の応答の速さを確かめる`、終了コード 1。ほかのプロセスが原因だとは書かない | 何も書かない。打ち直せる |
| `migrating` | 排他を取った後、コミットを送る前に締め切りに届いた | 再検査か書き込みが遅い、か DB が途中で応答しなくなった | PostgreSQL の `store_deadline.run` の締め切り・`statement_timeout`・`guard_statements` | 「締め切りに届いた後の扱い」の後始末で、置き去りにした接続が終わったことを確かめてから止める（`StoreBusy`） | `ステートマシンの保存先の版の移行と行の移動が締め切りまでに終わらなかったので、取り消した（何も書いていない）`、終了コード 1 | 何も残らない。打ち直せる |
| `migrating` | コミットを送った後、応答を受け取る前の締め切りまたは切断 | DB の応答が遅い、か途中で切れた | `store_deadline.run` の締め切りか、コミット中の SQLAlchemy の `OperationalError`（コミットを送ったことは `migrating` が覚えておく）。`StoreUnreachable` には分類しない | 後始末の手順 4 で、今回の移動の操作識別子を持つ事象があるかを読む | あれば成功と同じ出力（終了コード 0）。無ければ上の行の文（`StoreBusy`）。確かめられないか、今回の確定を特定できなければ `MigrationUnknown` で `ステートマシンの保存先の版の移行と行の移動が確定したかを確かめられなかった。ndf lanes status <計画> でレーン <レーン> があるかを確かめてから打ち直す`、終了コード 1 | 確定していれば打ち直さない。`MigrationUnknown` のときは、レーンが無いことを確かめてから打ち直す |

`migrating` の誤りの文は、固定の文と例外の型の名前だけで作り、接続 URL もドライバーの原文（`str(exc.orig)`）も載せない。今の `_translated` は、接続の失敗の文に `render_as_string(hide_password=True)` の結果を載せる。この結果は URL のパスワードの欄だけを伏せ、クエリ引数の `password` などはそのまま残す（「ログと記録の出力」の表）。そのため、`migrating` は `_translated` を通さず、SQLAlchemy の例外を自分で上の表の例外へ訳す。原文は、例外の連鎖にも残さない。`from None` は表示を抑えるだけで、`except` の中で上げた例外の `__context__` には元の例外が残る（[Python の例外の文脈](https://docs.python.org/3/library/exceptions.html#exception-context) ）。そこで、`except` の中では伏せた文と例外の型だけを変数へ取り出し、`except` を抜けた後で新しい例外を上げる。こうすると `__cause__` も `__context__` も None になり、結果 JSON を作る呼び手が連鎖をたどっても原文に届かない。
| 旧版の `ensure_schema` | 表の版が新しい | 新しい版が移行した | 旧版の `found > SCHEMA_VERSION` | 止める（`StoreFormatNewer`） | `ステートマシンの表のバージョン 3 が自分の 2 より新しい: …`。終了コードは旧版の扱いのまま。`…` には旧版の `render_as_string(hide_password=True)` の URL が入り、クエリ引数の `password` が残る（旧版のコードは変えられない） | 記録は消えない。NDF を新しい版へ上げて打ち直す |

資格情報を伏せる範囲は、`migrating` の失敗だけでなく、移行の前後に通る次の経路にも広げる。

| 経路 | これまで | この設計 |
| --- | --- | --- |
| 新しい版の `_translated`（`_where` の `open_store` など、CLI が最初に保存先を開く経路を含む） | 接続の失敗の文に `render_as_string(hide_password=True)` の URL を載せ、取り合いの文にドライバーの原文を載せていた | 接続先の表示を新設の `shown_target(url)` に替える。`shown_target` は、backend の名前・ホスト・ポート・DB の名前だけを返し、利用者名・パスワード・クエリ引数を含めない。取り合いの文にはドライバーの原文を載せず、例外の型の名前だけを載せる。連鎖の切り方は上の段落と同じにする |
| 新しい版の `open_existing`・`ensure_schema` の `StoreFormatNewer` | 同上の URL を載せていた | `shown_target(url)` を載せる |
| 旧版の `StoreFormatNewer`（移行の後に旧版が保存先を開いたとき） | 旧版のコードのまま、クエリ引数の `password` を残した URL を載せる | 旧版のコードは変えられないので、運用の条件で防ぐ。PostgreSQL のパスワードを接続 URL のクエリ引数に置かず、`PGPASSWORD`・`.pgpass` か URL のパスワードの欄で渡すことを、移行の前に満たす条件として変更履歴と `parallel.md` の入れ替えの手順に書く |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `migrating` | `_write_schema`（表を作り、版を書く） | `sed -n 308,316p plugins/ndf/src/ndf/progress/store.py` | 使えない。表の作成（`create_all`）と版の書き込みを 1 つにした関数で、版だけを書き換える形を持たない。advisory lock は同じキーを使い、取り方は待たない `pg_try_advisory_xact_lock` に変える（「移行の手順」） |
| `migrating` | `db_lock`（`<実ファイル>.lock`） | `sed -n 198,215p plugins/ndf/src/ndf/progress/store.py` | 使う。`migrating` の中だけで `exclusive=True` で呼ぶ。待たずに試し、取れなければ `StoreInUse` を上げるので、それを受けて試し直す。ほかの関数は移行のために排他を取らない |
| `migrating` | `_BEFORE`（保存先を開く前の前処理の表） | `sed -n 826,830p plugins/ndf/src/ndf/progress/plan/cli.py` | 使えない。保存先を開く前に走るので、書き込みが検査を通るか、後ろの行の after を要るかを知らない |
| `read_version` | `_read_version`（Engine から版を読む） | `sed -n 300,305p plugins/ndf/src/ndf/progress/store.py` | 使えない。自分で接続を開くので、書き込みのトランザクションの中で読めない。表の有無の問い合わせ（`has_table`）も打つ。`_read_version` は、保存先を開くときの 1 回だけなので表の有無の確かめを残し、版の値は `read_version` を呼んで読む形にする |
| `migrating` | `store_deadline.run`・`bounded_engine`・`guard_statements`（締め切りのある PostgreSQL の操作） | `sed -n 143,166p plugins/ndf/src/ndf/progress/store_deadline.py`、`sed -n 251,285p plugins/ndf/src/ndf/progress/store_deadline.py` | 使う。複数のホストへの接続を含めて、絶対の締め切りで区切り、締め切りの後はコミットを送らない |
| `migrating` | `_translated`（SQLAlchemy の例外を停止理由へ訳す） | `sed -n 276,298p plugins/ndf/src/ndf/progress/store.py` | 使えない。接続の失敗の文に `render_as_string(hide_password=True)` の結果を載せ、取り合いの文にドライバーの原文を載せる。どちらもクエリ引数の `password` を残しうる |
| `migrating` | `lock_plan` のキーの計算 | `sed -n 213,223p plugins/ndf/src/ndf/progress/lane/__init__.py` | 使う。`plan_lock_key` へ切り出し、`lock_plan` と `migrating` の呼び手が同じキーを使う |

### 単体テストの観点

締め切りと試し直しの間隔は、テストでは時計と待ちを差し替えて、本物の時間を待たない。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `ensure_schema`・`open_existing`・`ndf lanes status` | 版 2 の保存先を開いても、`status` を打っても、版は 2 のまま | 表が無い保存先は版 2 で作る | 版 1 はこれまでどおり止まる |
| `lane add --replace` と移行 | ほかに開いているプロセスが無い版 2 の保存先で、中ほどの行の `--replace` が移行して成功し、版が 3 になり、表の列と既存の事象は変わらない | 末尾の行と先頭の行の `--replace` は成功し、保存先は版 2 のまま。実行中の行を指して断られた `--replace` と、輪（I21）で断られた `--replace` の後も、保存先は版 2 のまま | 走らせ直しの検査で断られると、移行ごと戻り、版は 2 のまま |
| 版の検査を通った旧版の締め出し | `SCHEMA_VERSION` を 2 に差し替えて保存先を開いたままにする（旧版が版の検査を通った状態）。その間の中ほどの行の `--replace` は `MigrationBusy` で断られ、事象が増えない。旧版の側の `move` はそのまま通り、待ちは食い違わない。旧版が閉じた後の打ち直しは移行して通る | — | — |
| `migrating`（PostgreSQL の試行） | DB の応答を差し替え、ロックの文が上限で失敗する場合に、トランザクションを戻して先に取ったロックがすべて放され、試し直しの前にロックを何も持たないこと。ロックの文が通った後、走らせ直しの前に `statement_timeout` が締め切りの残りへ置き直されること。表のロックで 2 回失敗して 3 回目で取れる場合に、張った接続が 1 本で、打った SQL が、表のロックで失敗した試行の 2 つずつを 2 回と、成功した試行の 3 つで、合わせて 7 つであること（「移行の手順」の比べた表） | 締め切りの残りが 1 回の試行の上限より短いとき、それ以上試さずに `MigrationBusy`。接続を張り終えた時点で残りが足りないときも、試さずに `MigrationBusy` | 表のロックとは別に確かめる。(1) 表を作るときのキーの `pg_try_advisory_xact_lock` が締め切りまで偽を返し続けると、表のロックの文を打たずに `MigrationBusy`。(2) 計画のキーが偽なら、表の排他をすぐ放して試し直す |
| `migrating`（PostgreSQL の締め切り） | — | 接続を差し替え、複数のホストを並べた URL で、各ホストの接続が `connect_timeout` まで応答しない場合に、締め切りの時点で接続の締め切りの文（`StoreUnreachable`）で断ること。締め切りの残りが psycopg の下限の 2 秒より短いときも、締め切りを過ぎて待たないこと | 排他を取った後の走らせ直しが締め切りを過ぎると、コミットを送らず、置き去りにした接続のバックエンドが消えたことを確かめてから `StoreBusy` で断り、版も事象も変わらないこと。コミットを送った後に締め切りに届く場合を差し替えで 3 通り起こし、確定していれば成功、していなければ `StoreBusy`、後始末の猶予の中で確かめられなければ `MigrationUnknown` で「何も書いていない」と言わないこと。接続を張り終えた時点で残りが 1 秒より短いと、ロックを試さず、取り合いとは別の文で断ること |
| `migrating` と通常の書き込みの重なり（PostgreSQL） | 計画のロックを差し替えで「別の接続が持っている」状態にする（同じ計画で耐久ワークフローの `write_assign` が計画のロックを持ち、表を読もうとしている状態）。移行は表のロックを取れた後に計画のロックを試して偽を受け、表の排他を放して試し直す。計画のロックを待つ文は打たない | 移行が表のロックを待っている間、計画のロックを持っていないこと | — |
| 走らせ直しの間に前の行が終わる（SQLite と PostgreSQL） | 1 回目の `_add_lane` が `MigrationNeeded` を上げた後、走らせ直しの前に元の行より前の最後の終わっていない行を完了にする。走らせ直しはレーンの `after` だけを書いて成功し、保存先は版 2 のままであること | `migrating` の外で `upgrade_version` を呼ぶと `MigrationNeeded` になること | — |
| `_dispatch` と `_lane_add_input` | `MigrationNeeded` の後の走らせ直しで、レーンの設定ファイルとスプリント実行計画のファイルを読み直さないこと（読み込みの回数を数える差し替え） | — | 走らせ直しの前にファイルを消しても、走らせ直しは 1 回目に読んだ内容で通る |
| `migrating` の接続の失敗 | — | — | 接続 URL のクエリ引数に架空のパスワード（`?password=...`）を入れ、認証の失敗を差し替えて起こすと、`StoreUnreachable` の文・結果 JSON・ログのどれにも、その値も URL もドライバーの原文も出ない。上げた例外の `__cause__` と `__context__` がどちらも None であること |
| `_translated`・`shown_target` | `shown_target` が backend の名前・ホスト・ポート・DB の名前だけを返すこと | — | 同じ架空のパスワードを入れた URL で、CLI が最初に保存先を開く経路（`_where` の `open_store`）の接続の失敗と、`open_existing` の `StoreFormatNewer` を起こすと、結果 JSON にその値も利用者名もクエリ引数も出ないこと |
| `set_config` の SQL（既存の PostgreSQL の fixture `start_postgres`） | 移行の試行が打つ `SELECT pg_try_advisory_xact_lock(...), set_config('statement_timeout', :limit, true)` を、`:limit` に `'1000ms'` を渡して本物の PostgreSQL で打つと通り、同じトランザクションの `current_setting('statement_timeout')` が `1s` になること | — | — |
| `_cmd_wait`（SQLite）・`reading` | 読み取りを終えて次の読み取りまで待機している間に、`migrating` が排他を取れる。読み取り中は共有のロックを持ち、その間は `migrating` が排他を取れない。接続と SQL の数を数える差し替えで、読み取り 1 回に張る接続が 1 本で、打つ SQL がこれまでの読み取りより 1 つ（版の `SELECT`）だけ多いこと。`reading` は版 4 以上で `StoreFormatNewer`、表が無ければ `StoreNotReady` | 移行の排他に当たった読み取りを差し替えて起こすと、待ちは終わらず、最後に読んだ通知の番号を保ち、次の読み取りで通知を受け取る | — |
| `_cmd_wait`（PostgreSQL） | 待つ間に保存先を開くのは 1 回だけ | — | — |
| 移行のログ | 架空のパスワードを接続 URL のクエリ引数（`?password=...`）に入れて移行と諦めを起こしても、ログと断りの文にその値も URL も出ない | — | — |
| 旧版を止める | 版 3 の保存先を、`SCHEMA_VERSION` を 2 に差し替えて開くと `StoreFormatNewer` で止まり、`lane add --replace`・`move`・`begin_implementation` のどれも事象を書かない | — | — |
| `plan_payload` | 版 2 の保存先で `init` した計画は `table_version` 2 を記録し、`SCHEMA_VERSION` を 2 に差し替えた `format_check` を通る | 版 3 の保存先では 3 を記録する | — |
| `ndf lanes start --resume`（`_check_start` を通る CLI の入口） | 表の版 2 の保存先と `table_version` が 2 の計画で、`start --resume` が止まらずに計画を再開し、表の版は 2 のまま。続けて中ほどの行の `--replace` が移行して成功する | — | — |
| `format_check` | `table_version` が 2 の計画を新しい版で再開できる | `table_version` が 3 の計画も通る | `table_version` が 1 の計画は `FormatMismatch` |

PostgreSQL の SQL の書き方（`set_config` の引数の型など）は、既存の fixture `start_postgres`（`plugins/ndf/tests/support/postgres_server.py`。使い捨ての PostgreSQL を起動し、手元に無ければ飛ばし、CI では落とす）で本物の PostgreSQL に打って確かめる。足すのは上の表の 1 件だけで、新しい fixture は作らない。ロックの取り合いと締め切りの振る舞いは、時間に頼らず再現するために、上の差し替えのテストで確かめる。

## 手順書と用語集

満たす決定: 決定 1・決定 4・決定 5、受け入れ条件 11、設計書の「用語」

手順書と用語集には関数が無いので、変える内容だけを書く。文言を照合するテストは書かず、差分をレビューで読む。

| ファイル | 変える内容 |
| --- | --- |
| `plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md` | 「検査」に I21（行の単位のグラフ、輪の断りの文の読み方）・I18（後ろの行の after が指す行は後ろへ回せないが中止できる）・I38・I39 を足す。後ろの行の after がいつ書かれ、`set` では変えられず、取りやめは移した先の行の中止で行うことを書く |
| `plugins/ndf/skills/issue-plan-strategy/references/sprint-plan.md` | `--replace` で中ほどの未着手の作業を移せること、元のレーンへの書き方の 3 つの分岐（設計書の「解き方の全体像」）を書く |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 実装の待ちが、レーンの `after` に加えて、その行に効く後ろの行の after を待つことを書く。「この設計のバージョンへの入れ替え」の手順に、PostgreSQL のパスワードを接続 URL のクエリ引数に置かないこと（`PGPASSWORD`・`.pgpass` か URL のパスワードの欄で渡す）を、移行の前に満たす条件として書く。旧版が版 3 の保存先を開いたときの誤りの文に、クエリ引数の値がそのまま載るためである |
| `plugins/ndf/skills/development-workflow/references/parallel-checks.md` | I21 の断りの文で、`set --after` で直せる値、このコマンドに渡したファイル（追加するレーンの設定ファイルか計画のファイル）で直す値、直せない値（後ろの行の after）の見分け方を書く。作業の名前で指すレーンを行のキーで書いたときの断りの直し方を書く |
| `plugins/ndf/docs/contracts/commands.md` | `ndf lanes status` のレーンの要素の `tail_after`、`lane add --replace` が中ほどの行で成功すること、`move` の I39 の断りを、設計書の「入出力のコントラクト」の表のとおり書く |
| `docs/glossary/glossary.json` | 「後ろの行の after」を追加し、「実装の待ち」の意味を設計書の「用語」の表のとおり変える。`ndf records glossary render` で `docs/glossary/ndf-parallel.md`・`docs/glossary.md` を作り直し、`ndf records glossary meanings` が `ok` であることを確かめる |
