# #5101 の詳細設計: レーンの中ほどにある未着手の作業を、1 回の `lane add --replace` で別のレーンへ移す

設計書 [issue-5101-design.md](./issue-5101-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。新設する関数が 5 つ、シグネチャを変える関数が 1 つあるため、設計書から分けた。新設するのは `tail_refs`・`_tail_referenced`・`_cycle_graph`・`_cycle_text`・`_raise_version` で、シグネチャを変えるのは `_replace_afters` である。読み手は実装する人とコードレビューをする人で、構成要素ごとに引いて読む。

この文書の「後ろの行の after」は設計書の「用語」の表のとおりで、コード上の名前は `tail_after` である。レーンが持つ待ちの値のうち、そのレーンの行の 1 つ（基準の行）に結び付けたものである。基準の行より後ろに並ぶ行だけが、値の指す行が終わるのを待つ。値の例（`la`・`lb`・`a3` など）は設計書の例と同じ計画を指す。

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

依存の向き: `plan/*` → `lane/rules.py` → `lane/types.py` の一方向である。`lane/fold.py` は `lane/types.py` を読み、`lane/rules.py` を読まない。`lane/__init__.py` は `store.py` の `SCHEMA_VERSION` を読み、`store.py` は `lane` を読まない。この設計で足す関数も、この向きを変えない。`tail_refs` は `rules.py` に置き、`plan/__init__.py` から `lane.tail_refs` として呼ぶ。輪は無い。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/progress/store.py` | 変更 | 表の版を 3 にし、版 2 の保存先を版の値だけ書き換えて使う | `durable`・SQLAlchemy | モジュール `store` | `SCHEMA_VERSION`（変更）、`ensure_schema`（変更）、`_raise_version`（新設） |
| `plugins/ndf/src/ndf/progress/lane/__init__.py` | 変更 | 計画が記録した表の版 2 と 3 のどちらも受ける | `store` | モジュール `lane` | `TABLE_VERSIONS`（新設の定数）、`format_check`（変更） |
| `plugins/ndf/src/ndf/progress/lane/types.py` | 変更 | レーンの設定に後ろの行の after を持たせる | 無し | `LaneSpec`・`ScopeChange` | フィールド `tail_after`（新設） |
| `plugins/ndf/src/ndf/progress/lane/fold.py` | 変更 | 後ろの行の after を初期値の空と `lane_changed` の置き換えで畳み込む | `lane/types.py` | モジュール `fold` | `_spec`・`_changed_spec`・`_scope_change`（変更） |
| `plugins/ndf/src/ndf/progress/lane/rules.py` | 変更 | 待ち・起動の順・輪の検査・I18・I38 で後ろの行の after を読む | `lane/types.py`・`model`・`graphlib` | モジュール `rules` | `tail_refs`・`_tail_referenced`・`_cycle_graph`・`_cycle_text`（新設）、`implementation_wait`・`_order_graph`・`_after_errors`・`change_errors`・`_after_depth`・`wakeable_lanes`（変更） |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | `--replace` の書き分け、`move` の I39、作業の名前の案内 | `lane` | モジュール `plan` | `_replace_afters`・`_add_lane`・`move_row`・`resolve_after`（変更） |
| `plugins/ndf/src/ndf/progress/plan/status_view.py` | 変更 | レーンの要素に `tail_after` を載せる | `lane` | モジュール `status_view` | `_lane_items`（変更） |
| `plugins/ndf/src/ndf/progress/plan/touches.py` | 変更 | 後ろの行の after の変更も順序の変更として数える | `lane` | モジュール `touches` | `_compared_pairs`（変更） |
| `plugins/ndf/tests/progress/test_plan_lane_add.py` | 変更 | `--replace` の受け入れ条件 1〜8 と、隣り合う作業・移した先をもう一度移す場合 | `plan` | テスト | 中ほどの行で I21 を確かめる既存の場合を、輪になる別の入力へ書き換える |
| `plugins/ndf/tests/progress/test_plan.py` | 変更 | `move` の I39、`set` の断りの文、`status` の表示、比べ直し | `plan` | テスト | — |
| `plugins/ndf/tests/progress/test_lane.py` | 変更 | 輪の検査（辺の数・終わりの節点・終わった行の除外）、I18・I38、畳み込み | `lane` | テスト | — |
| `plugins/ndf/tests/progress/test_lane_order.py` | 変更 | 待ちの判定と起動の並び | `lane.rules` | テスト | — |
| `plugins/ndf/tests/progress/test_store.py` | 変更 | 表の版の書き換えと、更新の前の版の締め出し | `store` | テスト | — |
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
| `tail_refs` | `plugins/ndf/src/ndf/progress/lane/rules.py` | 新設 | `tail_refs(spec: LaneSpec, rows: list[LaneRow], key: str) -> list[str]` | 行 `key` に効く後ろの行の after の値（基準の行が `key` より前にある値）を、基準の行の並び順・値の書いた順で、重複を除いて返す |
| `implementation_wait` | 同上 | 変更 | 変えない | 待つ先を `(*spec.after, *tail_refs(...))` の満たしていない値（重複を除く）にし、後ろに `touches_wait` を足す |
| `_order_graph` | 同上 | 変更 | 変えない | 行ごとの `after` の辺に、その行に効く `tail_refs` の値も加える |
| `_after_depth` | 同上 | 変更 | 変えない | レーンの深さの辺に、レーンの `after` に加えて `tail_after` のすべての値の指すレーンを使う |
| `wakeable_lanes` | 同上 | 変更 | 変えない | 空きが 2 未満のときの絞り込みで、返す行に効く `after` と `tail_refs` の値を合わせて見る。そのどれかの起点に未着手の行が残るかを見る |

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
| `wakeable_lanes` | `free` が 2 未満で、返す行に効く値のどれかの起点に未着手の行が残る | その行を外す |

- 計算量の注意: `tail_refs` は行ごとに 1 回呼ぶので、`_order_graph` は「行の数 × 基準の行の数」になる。基準の行は `--replace` 1 回で 1 つ増えるだけなので、行の数に比べて小さい

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `tail_refs` | `_after_sources`・`_rows_matching`（`after` の起点を引く） | `grep -n "def _after_sources\|def _rows_matching" plugins/ndf/src/ndf/progress/lane/rules.py` | 使えない。どちらも「値が指す側」の行を引く関数で、「値が効く側」の行（待つ行）を選ぶ関数は無い |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `tail_refs` | `{r3: [lb/r1]}` で `r4` に `lb/r1` を返す | `r3` 自身・`r2` には返さない。末尾に足した `r5` にも返す。`key` が無ければ空 | 基準の行がレーンに無い値は返さない |
| `implementation_wait` | 受け入れ条件 1 の後、`(la, r4)` が `lb/r1` を含み、`lb/r1` の完了か中止で外れる | `(lb, r1)` は `la/r2` の完了まで空にならない | — |
| `_order_graph` | `la/r4` と `lb/r1` の間に辺があり、I13 が同時に動き得る組として扱わない | — | — |
| `_after_depth`・`wakeable_lanes` | 中ほどの作業を移した計画で、空き 2 枠のとき `lb`・`ld` の行が `la`・`lc` の待つ行より前に並ぶ | 空き 1 枠で、起点に未着手の行が残る待つ行を外す | — |

## 輪の検査と断りの文

満たす決定: 決定 3・決定 4、受け入れ条件 5・8・9・10、不変条件 I21・I38

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_cycle_graph` | `plugins/ndf/src/ndf/progress/lane/rules.py` | 新設 | `_cycle_graph(view: PlanView, lanes: Lanes) -> _CycleGraph` | 決定 3 の表のとおり、終わっていない行とレーンの終わりを節点にした辺と、レーンをまたぐ辺ごとの出どころを作る |
| `_cycle_text` | 同上 | 新設 | `_cycle_text(view: PlanView, lanes: Lanes, cycle: Sequence[_Node], graph: _CycleGraph) -> str` | `graphlib` が返した輪の節点の並びから、設計書の「入出力のコントラクト」の形の断りの文を作る |
| `_after_errors` | 同上 | 変更 | 変えない | `after` と `tail_after` の値の先の確かめ、I38 の確かめ、`_cycle_graph` の輪の検査をまとめて返す |
| `resolve_after` | `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | 変えない | 作業の名前で指すレーンを作業に無い名前で書いた断りに、作業の名前で書くことと指せる作業の名前を添える |

- `_after_errors`
  - 事後条件: レーンの `after` だけを持ち、どの行もまだ終わっていない計画では、これまでと同じ入力で輪を断る（文の形は変わる）
  - 事後条件: 同じ計画を 2 回検査すると同じ文を返す。`checked_write` と `_new_errors` は、文の一致で「新しく当たった」かを決める。そのため、節点と辺は `view.lanes` と行の並びの順にたどり、集合の順に頼らない
- `_cycle_graph`
  - 事後条件: 辺の数は「終わっていない行の数 ＋ 終わっていない先を指す値の数」になる（レーンの中の並びの辺は、終わっていない行 1 つにつき 1 本）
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
| 後ろの行の after の値 | レーンの `after` の 2 行と同じ | 同じ | 基準の行より後ろで最初の終わっていない行。無ければ待つレーンの終わり |
| 指す先が計画に無い・行が無い | — | 辺を張らない（`_after_errors` の先の確かめが知らせる） | — |

レーン全体を指す値で、指すレーンの行がすべて終わっているときに辺を張らないのは、決定 3 の「終わった行は順序を縛らない」をレーンの終わりにも当てるためである。行の値で終わった行へ辺を張らないのと同じ扱いで、これを外すと、行がすべて終わったレーンを経由する輪をこれまでどおり断ってしまう。行を持たないレーンは `after_met` が偽なので、終わりの節点から辺を張る（決定 3 の「行を持たないレーン」）。

`_cycle_text` は次の順に文を組む。

| 部分 | 作り方 |
| --- | --- |
| 先頭 | `after が輪になる（I21）: ` に、節点のレーンの名前を隣り合う同じ名前をまとめて ` → ` でつないだ並び（例: `la → lb → la`） |
| 辺の出どころ | 隣り合う節点の組のうち、`_CycleGraph.sources` に出どころがある組（レーンをまたぐ辺）を輪の順に、`、` でつないで括弧に入れる |
| レーンの `after` の出どころ | `レーン <持つレーン> の after: <表示の値>` |
| 後ろの行の after の出どころ | `レーン <持つレーン> の行 <基準の行>（作業 <作業の名前>、<状態の表示名>）より後ろの待ち: <表示の値>。lane add --replace が書いた値で、set では変えられない`。基準の行が作業を持たなければ `（<状態の表示名>）` だけにする |
| 表示の値 | 指す行が作業の名前を持ち、そのレーンが `sprint_plan` を持てば `<レーン>/<作業の名前>（行 <レーン>/<行>）`。ほかは保存した値のまま |
| 末尾 | 輪にレーンの `after` の出どころがあれば `。set --after で直せる値: ` に `レーン <持つレーン> の after の <作業の名前か保存した値>` を `、` でつなぐ。無ければ `。この書き込みは、移した作業の順序と食い違う。移す行か順序を見直す` |

`resolve_after` の文は、作業の名前で指すレーン（`works` にあるレーン）に作業に無い名前を書いたときだけ変える。

| 条件 | 文 |
| --- | --- |
| 指せる作業がある | `after の先 <値> がレーンの作業に無い（I21）。レーン <レーン> は作業の名前で指す（行のキーでは指せない）。指せる作業: <作業の名前の並び>`（作業の名前は行の並び順に、カンマと空白で区切る） |
| 指せる作業が無い（すべて中止） | `after の先 <値> がレーンの作業に無い（I21）。レーン <レーン> は作業の名前で指す（行のキーでは指せない）。指せる作業は無い` |
| 中止した行の作業の名前（`gone` に当たる） | 変えない（これまでの案内のまま） |

- 繰り返しの終わる条件: `graphlib.TopologicalSorter(...).prepare()` は輪を 1 つ見つけた時点で `CycleError` を上げる。1 回の検査で知らせる輪は 1 つで、これまでと同じである
- 計算量の注意: 節点は「終わっていない行の数 ＋ レーンの数」、辺は上の事後条件の数で、どちらも行と値の数に比例する。所要の測り方は設計書の決定 3 の代償のとおり実装の PR で示す

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `_Node` | 型（`tuple[str, Optional[str]]`。レーンと行のキー。行のキーが None ならレーンの終わり） | `plugins/ndf/src/ndf/progress/lane/rules.py` | — |
| `_EdgeSource` | 型（`NamedTuple`: `holder: str`・`base: Optional[str]`・`value: str`。`base` が None ならレーンの `after`、あれば後ろの行の after の基準の行） | 同上 | — |
| `_CycleGraph` | 型（`NamedTuple`: `edges: dict[_Node, set[_Node]]`・`sources: dict[tuple[_Node, _Node], list[_EdgeSource]]`） | 同上 | — |

`graphlib` には先に終わるものの集まり（predecessors）を渡すので、`edges` を待つ側から引ける形に裏返して渡す。`CycleError.args[1]` の並びは「各節点が次の節点の直前」なので、隣り合う組 `(u, v)` がそのまま `sources` のキーになる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_after_errors` | 輪がある | 書き込みが待ちの輪を作った | `graphlib.CycleError` | 呼び出し元へ返す（文の一覧に足す） | 呼び手の `Refused` が `_cycle_text` の文を出し、終了コード 1 | トランザクションごと戻る。値を直して再実行できる |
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
| `_cycle_graph` | レーン 3 本（1 本は行なし）・行 5 行・`after` の値 2 件・後ろの行の after の値 1 件で、辺が「行の数＋値の数」 | 行がすべて終わったレーンを指す値・終わった行を指す値では辺を張らない。行を持たないレーンを参照する側と参照される側に置いた輪を見つける | — |
| `_after_errors` | 受け入れ条件 1 の後の計画で空。設計書の決定 3 の例（`a1`〜`a5`、2 回目の移動）で空 | レーンの `after` だけの既存の輪の入力（`test_lane.py`・`test_plan.py` の既存の場合）を今も断る | I38 の基準の行が無いと知らせる。後ろの行の after の先が無いと知らせる |
| `_cycle_text` | 設計書の例の `set lb --after la/a1 la/a2 la/a4` の断りの文が、`la/a4（行 la/r4）`・`lb/a3（行 lb/r1。…set では変えられない）`・直せる値 `la/a4` を含む | 輪にレーンの `after` が無いとき、直せる値の代わりに「移す行か順序を見直す」を出す | — |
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
| `_add_lane` | 同上 | 変更 | 変えない | `_replace_afters` が返した中身をそのまま `lane_changed` の `payload` にする |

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

`sprint_plan` を持たないレーン（`input`・`rows` で行を書いたレーン）では、前後に行があっても、新しい断りの文を作らずにこれまでの書き方へ戻す。これまでの断り（I21）をそのまま保つためである。前に終わっていない行があるので、`_cycle_graph` は「元のレーンの最初の終わっていない行 → 移した先の行 → 元のレーンの最初の終わっていない行」の輪を必ず見つける。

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

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `SCHEMA_VERSION` | `plugins/ndf/src/ndf/progress/store.py` | 変更（定数） | `SCHEMA_VERSION = 3` | 表の版。更新の前の版（2）が保存先を開くと `StoreFormatNewer` で止まる |
| `_raise_version` | 同上 | 新設 | `_raise_version(engine: sa.Engine) -> None` | 表の作成と同じ排他を取り、表の版が `IN_PLACE_FROM` のときだけ値を `SCHEMA_VERSION` へ書き換える |
| `ensure_schema` | 同上 | 変更 | 変えない | 表の版が `IN_PLACE_FROM` なら `_raise_version` を呼んで続ける。それ以外の古い版はこれまでどおり作り直しの手順を示して止まる |
| `format_check` | `plugins/ndf/src/ndf/progress/lane/__init__.py` | 変更 | 変えない | `table_version` だけは `TABLE_VERSIONS` のどれかなら一致とみなし、ほかのキーはこれまでどおり完全一致で比べる |

- `_raise_version`
  - 事後条件: 表の版は `SCHEMA_VERSION`。表の列と行は変わらない
  - 副作用: `ndf_progress_meta` の 1 行を書き換える。PostgreSQL では `pg_advisory_xact_lock(PG_LOCK_SPACE, PG_SCHEMA_KEY)` を取る
- `ensure_schema`
  - 事後条件: 返ったとき、表の版は `SCHEMA_VERSION`。新しい版は後ろの行の after を書く前に必ず `open_store` を通るので、後ろの行の after を持つ保存先の表の版は 3 である

### 処理の手順

| 関数 | 読んだ表の版 | 結果 |
| --- | --- | --- |
| `ensure_schema` | 無い（表が無い） | `_write_schema` で表を作る（これまでどおり） |
| `ensure_schema` | `SCHEMA_VERSION`（3） | 何もしない |
| `ensure_schema` | `IN_PLACE_FROM`（2） | `_raise_version` で 3 へ書き換える |
| `ensure_schema` | 1 | `StoreBroken`（作り直しの手順。これまでどおり） |
| `ensure_schema` | 4 以上 | `StoreFormatNewer`（これまでどおり） |
| 更新の前の版の `ensure_schema` | 3 | `StoreFormatNewer` で止まる（更新の前の版のコードのまま） |
| `format_check` | 計画の `table_version` が 2 か 3 | 一致とみなす |
| `format_check` | 計画の `table_version` がそれ以外 | `FormatMismatch`（これまでどおり） |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `IN_PLACE_FROM` | 定数（版の値だけを書き換えて使う、1 つ前の表の版） | `plugins/ndf/src/ndf/progress/store.py` | `2` |
| `TABLE_VERSIONS` | 定数（計画が記録した `table_version` として受ける値） | `plugins/ndf/src/ndf/progress/lane/__init__.py` | `(store.IN_PLACE_FROM, store.SCHEMA_VERSION)`。値を `store.py` の 2 つの定数から作り、同じ数を 2 か所に書かない |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 新しい版の複数のプロセスが、同じ版 2 の保存先を同時に開く | `ndf_progress_meta` の `schema_version` の行 | PostgreSQL: `_write_schema` と同じ advisory lock。SQLite: `BEGIN IMMEDIATE`（`_sqlite_engine` の `begin`）で書き込みを 1 つにする | 書き換えは `value = 2` の行だけを対象にする更新なので、2 回目は何も変えない。途中で止まってもトランザクションごと戻り、次に開いたときにやり直す |
| 新しい版と更新の前の版が、同じ保存先を同時に使う | 保存先全体 | 取らない。更新の前の版は、次に保存先を開いた時点で `StoreFormatNewer` で止まる | 更新の前の版は止まった操作の記録を書かないので、元の行と待ちは残る。新しい版で開き直せば続く |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_raise_version` | 表の版を 2 から 3 へ書き換えたこと（書き換えたときだけ） | ログの INFO | 接続 URL のパスワード（出すなら `render_as_string(hide_password=True)`） |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_raise_version` | 書き換えの取り合い・接続の失敗 | 同時に開いた別のプロセス、DB の不調 | `_translated` が SQLAlchemy の例外を訳す（今の `ensure_schema` と同じ） | 止める（`StoreBusy`・`StoreUnreachable` など） | 今の `open_store` の失敗と同じ出力 | トランザクションが戻るので、打ち直せる |
| 更新の前の版の `ensure_schema` | 表の版が新しい | 保存先を新しい版が使った | 更新の前の版の `found > SCHEMA_VERSION` | 止める（`StoreFormatNewer`） | `ステートマシンの表のバージョン 3 が自分の 2 より新しい: …`。終了コードは更新の前の版の扱いのまま | 記録は消えない。NDF を新しい版へ上げて打ち直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_raise_version` | `_write_schema`（表を作り、版を書く） | `sed -n 308,316p plugins/ndf/src/ndf/progress/store.py` | 使えない。表の作成（`create_all`）と版の書き込みを 1 つにした関数で、版だけを書き換える形を持たない。排他の取り方は同じものを使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `ensure_schema`・`_raise_version` | 版 2 の保存先を開くと版が 3 になり、表の列と事象は変わらない | 版 3 の保存先を開いても何も書かない。2 回続けて開いても版は 3 のまま | 版 1 はこれまでどおり作り直しの手順で止まる |
| 更新の前の版を止める | 版 3 の保存先を、`SCHEMA_VERSION` を 2 に差し替えて開くと `StoreFormatNewer` で止まり、`lane add --replace`・`move`・`begin_implementation` のどれも事象を書かない | — | — |
| `format_check` | `table_version` が 2 の計画を新しい版で開いて再開でき、中ほどの行の `--replace` が成功する | `table_version` が 3 の計画も通る | `table_version` が 1 の計画は `FormatMismatch` |

## 手順書と用語集

満たす決定: 決定 1・決定 4・決定 5、受け入れ条件 11、設計書の「用語」

手順書と用語集には関数が無いので、変える内容だけを書く。文言を照合するテストは書かず、差分をレビューで読む。

| ファイル | 変える内容 |
| --- | --- |
| `plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md` | 「検査」に I21（行の単位のグラフ、輪の断りの文の読み方）・I18（後ろの行の after が指す行は後ろへ回せないが中止できる）・I38・I39 を足す。後ろの行の after がいつ書かれ、`set` では変えられず、取りやめは移した先の行の中止で行うことを書く |
| `plugins/ndf/skills/issue-plan-strategy/references/sprint-plan.md` | `--replace` で中ほどの未着手の作業を移せること、元のレーンへの書き方の 3 つの分岐（設計書の「解き方の全体像」）を書く |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 実装の待ちが、レーンの `after` に加えて、その行に効く後ろの行の after を待つことを書く |
| `plugins/ndf/skills/development-workflow/references/parallel-checks.md` | I21 の断りの文で、`set --after` で直せる値と直せない値（後ろの行の after）の見分け方を書く。作業の名前で指すレーンを行のキーで書いたときの断りの直し方を書く |
| `plugins/ndf/docs/contracts/commands.md` | `ndf lanes status` のレーンの要素の `tail_after`、`lane add --replace` が中ほどの行で成功すること、`move` の I39 の断りを、設計書の「入出力のコントラクト」の表のとおり書く |
| `docs/glossary/glossary.json` | 「後ろの行の after」を追加し、「実装の待ち」の意味を設計書の「用語」の表のとおり変える。`ndf records glossary render` で `docs/glossary/ndf-parallel.md`・`docs/glossary.md` を作り直し、`ndf records glossary meanings` が `ok` であることを確かめる |
