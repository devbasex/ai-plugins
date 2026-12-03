# #5101 の詳細設計: レーンの中ほどにある未着手の作業を、1 回の `lane add --replace` で別のレーンへ移す

設計書 [issue-5101-design.md](./issue-5101-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。新設する関数が 7 つ、シグネチャを変える関数が 5 つあるため、設計書から分けた。新設するのは `tail_refs`・`_tail_walk`・`_tail_referenced`・`_cycle_graph`・`_cycle_text`・`_raise_version`・`read_version` である。シグネチャを変えるのは `_replace_afters`・`plan_errors`・`_after_errors`・`_plan_errors`・`_new_errors` で、後ろの 4 つは既定値のある引数を足すだけなので、今の呼び出しは変えなくてよい。読み手は実装する人とコードレビューをする人で、構成要素ごとに引いて読む。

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

依存の向き: `plan/*` → `lane/rules.py` → `lane/types.py` の一方向である。`lane/fold.py` は `lane/types.py` を読み、`lane/rules.py` を読まない。`lane/__init__.py` は `store.py` の `SCHEMA_VERSION` を読み、`store.py` は `lane` を読まない。この設計で足す関数も、この向きを変えない。`tail_refs` は `rules.py` に置く。`lane/__init__.py` は `rules.py` の関数を名前を挙げて取り込んで公開しているので、`from ndf.progress.lane.rules import (...)` の並びに `tail_refs as tail_refs` と `Fresh as Fresh` を足す。`plan/__init__.py` はこれらを `lane.tail_refs`・`lane.Fresh` として使う。輪は無い。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/progress/store.py` | 変更 | 表の版を 3 にし、更新の前の版が保存先を開いていないときだけ、版 2 の保存先を版の値だけ書き換える。読むだけの経路は版 2 の保存先も読む | `durable`・SQLAlchemy | モジュール `store` | `SCHEMA_VERSION`（変更）、`open_store`・`ensure_schema`・`open_existing`（変更）、`_raise_version`・`read_version`（新設） |
| `plugins/ndf/src/ndf/progress/lane/__init__.py` | 変更 | 計画が記録した表の版 2 と 3 のどちらも受ける。`tail_refs` と `Fresh` を公開する | `store`・`lane/rules.py` | モジュール `lane` | `TABLE_VERSIONS`（新設の定数）、`format_check`（変更）、`rules` からの取り込みの並び（`tail_refs`・`Fresh` を足す） |
| `plugins/ndf/src/ndf/progress/lane/types.py` | 変更 | レーンの設定に後ろの行の after を持たせる | 無し | `LaneSpec`・`ScopeChange` | フィールド `tail_after`（新設） |
| `plugins/ndf/src/ndf/progress/lane/fold.py` | 変更 | 後ろの行の after を初期値の空と `lane_changed` の置き換えで畳み込む | `lane/types.py` | モジュール `fold` | `_spec`・`_changed_spec`・`_scope_change`（変更） |
| `plugins/ndf/src/ndf/progress/lane/rules.py` | 変更 | 待ち・起動の順・輪の検査・I18・I38 で後ろの行の after を読む | `lane/types.py`・`model`・`graphlib` | モジュール `rules` | `tail_refs`・`_tail_walk`・`_tail_referenced`・`_cycle_graph`・`_cycle_text`（新設）、`implementation_wait`・`_order_graph`・`_after_errors`・`plan_errors`・`change_errors`・`_after_depth`・`wakeable_lanes`（変更） |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | `--replace` の書き分け、`move` の I39、作業の名前の案内、輪の断りの文に渡す「このコマンドで足すレーン」 | `lane`・`store` | モジュール `plan` | `_replace_afters`・`_add_lane`・`move_row`・`resolve_after`・`_plan_errors`・`_new_errors`（変更） |
| `plugins/ndf/src/ndf/progress/plan/status_view.py` | 変更 | レーンの要素に `tail_after` を載せる | `lane` | モジュール `status_view` | `_lane_items`（変更） |
| `plugins/ndf/src/ndf/progress/plan/touches.py` | 変更 | 後ろの行の after の変更も順序の変更として数える | `lane` | モジュール `touches` | `_compared_pairs`（変更） |
| `plugins/ndf/tests/progress/test_plan_lane_add.py` | 変更 | `--replace` の受け入れ条件 1〜8 と、隣り合う作業・移した先をもう一度移す場合 | `plan` | テスト | 中ほどの行で I21 を確かめる既存の場合を、輪になる別の入力へ書き換える |
| `plugins/ndf/tests/progress/test_plan.py` | 変更 | `move` の I39、入口ごとの輪の断りの文、`status` の表示、比べ直し、表の版 2 の保存先からの `start --resume` | `plan` | テスト | — |
| `plugins/ndf/tests/progress/test_lane.py` | 変更 | 輪の検査（辺の数・終わりの節点・終わった行の除外）、I18・I38、畳み込み | `lane` | テスト | — |
| `plugins/ndf/tests/progress/test_lane_order.py` | 変更 | 待ちの判定と起動の並び | `lane.rules` | テスト | — |
| `plugins/ndf/tests/progress/test_store.py` | 変更 | 表の版の書き換え、更新の前の版の締め出し、読むだけの経路での版 2 | `store` | テスト | — |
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
| `tail_refs` | 同上 | 新設 | `tail_refs(spec: LaneSpec, rows: list[LaneRow], key: str) -> list[str]` | 行 `key` に効く後ろの行の after の値（基準の行が `key` より前にある値）を、基準の行の並び順・値の書いた順で、重複を除いて返す。`_tail_walk` を `key` の行まで進めて得る。1 行だけを問う呼び手（`implementation_wait`・`move_row`・`_replace_afters`）が使う |
| `implementation_wait` | 同上 | 変更 | 変えない | 待つ先を `(*spec.after, *tail_refs(...))` の満たしていない値（重複を除く）にし、後ろに `touches_wait` を足す |
| `_order_graph` | 同上 | 変更 | 変えない | 行ごとの `after` の辺に、その行に効く後ろの行の after の値も加える。レーンの全行を扱うので、行ごとに `tail_refs` を呼ばず、`_tail_walk` でレーンを 1 回たどって得る |
| `_after_depth` | 同上 | 変更 | 変えない | レーンの深さの辺に、レーンの `after` に加えて `tail_after` のすべての値の指すレーンを使う |
| `wakeable_lanes` | 同上 | 変更 | 変えない | 空きが 2 未満のときの絞り込みで、返す行に効く `after` と後ろの行の after の値を合わせて見る。そのどれかの起点に未着手の行が残るかを見る。後ろの行の after の値は `_tail_walk` で得る |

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

計算量は、レーンの全行の待ちを求める処理（`_order_graph`・`wakeable_lanes`）で、基準の行をどう調べるかによって決まる。同じレーンの中ほどの行を繰り返し移せるので、基準の行は 1 つとは限らない。先頭と末尾を残して中ほどの行を順に移すと、元の行の数 N に対して基準の行は N−2 まで増える。そのため、次の 2 つの方式を比べ、後者を採る。

| 方式 | 基準の行を調べる回数（1 レーン） | 採否 |
| --- | --- | --- |
| 行ごとに `tail_refs` を呼び、すべての基準の行を調べる | 行の数 × 基準の行の数。最大で N×(N−2) | 採らない。未変更の計画に比べ、`_order_graph` を 1 回作るたびに、待ちの出力とは関係の無い確認が最大 N×(N−2) 回増える |
| `_tail_walk` で並びを 1 回たどり、基準の行を通ったときだけ効く値の並びを作り直す | 行の数 ＋ 基準の行の値の数 | 採る |

待ちの出力そのもの（行ごとに効く値を辺として張る数）は、どちらの方式でも同じで、「基準の行より後ろの行の数 × 効く値の数」の和である。これは待ちを表すのに必要な量なので減らせない。減らすのは、出力の外の走査（基準の行を調べる回数）である。実装の PR では、この 2 つを分けて数えて示す。数える計画は、N 行のレーンで中ほどの N−2 行を順に移したもので、N は 10 と 50 とする。数えるのは、`_order_graph` を 1 回作るときの、基準の行を調べた回数と張った辺の数である。数えた結果は PR の本文に書き、時間を測るテストや回数を固定するテストは足さない。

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
| `_after_depth`・`wakeable_lanes` | 中ほどの作業を移した計画で、空き 2 枠のとき `lb`・`ld` の行が `la`・`lc` の待つ行より前に並ぶ | 空き 1 枠で、起点に未着手の行が残る待つ行を外す | — |

## 輪の検査と断りの文

満たす決定: 決定 3・決定 4、受け入れ条件 5・8・9・10、不変条件 I21・I38

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_cycle_graph` | `plugins/ndf/src/ndf/progress/lane/rules.py` | 新設 | `_cycle_graph(view: PlanView, lanes: Lanes) -> _CycleGraph` | 決定 3 の表のとおり、終わっていない行とレーンの終わりを節点にした辺と、レーンをまたぐ辺ごとの出どころを作る |
| `_cycle_text` | 同上 | 新設 | `_cycle_text(view: PlanView, lanes: Lanes, cycle: Sequence[_Node], graph: _CycleGraph, fresh: Optional[Fresh]) -> str` | `graphlib` が返した輪の節点の並びから、設計書の「入出力のコントラクト」の形の断りの文を作る。レーンの `after` の値は、持つレーンが `fresh` にあるかで直し方の案内を分ける |
| `_after_errors` | 同上 | 変更 | 前: `(view, lanes) -> list[str]`。後: `(view: PlanView, lanes: Lanes, fresh: Optional[Fresh] = None) -> list[str]` | `after` と `tail_after` の値の先の確かめ、I38 の確かめ、`_cycle_graph` の輪の検査をまとめて返す。`fresh` を `_cycle_text` へ渡す |
| `plan_errors` | 同上 | 変更 | 前: `(view, lanes) -> list[str]`。後: `(view: PlanView, lanes: Lanes, fresh: Optional[Fresh] = None) -> list[str]` | `fresh` を `_after_errors` へ渡す。ほかの決まりの検査は変えない |
| `_plan_errors`・`_new_errors` | `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | 末尾に `fresh: Optional[lane.Fresh] = None` を足す | `fresh` を `lane.plan_errors` へ渡す。計画を作る経路（`init`・`start`）は計画のファイルの全レーンを、`lane add`（`--replace` を含む）は足すレーンを渡す。書く前の文（`before`・`_errors_now`）は `fresh` を渡さずに作る |
| `resolve_after` | `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | 変えない | 作業の名前で指すレーンを作業に無い名前で書いた断りに、作業の名前で書くことと指せる作業の名前を添える |

- `_after_errors`
  - 事後条件: レーンの `after` だけを持ち、どの行もまだ終わっていない計画では、これまでと同じ入力で輪を断る（文の形は変わる）
  - 事後条件: 同じ計画を同じ `fresh` で 2 回検査すると同じ文を返す。`checked_write` と `_new_errors` は、文の一致で「新しく当たった」かを決める。そのため、節点と辺は `view.lanes` と行の並びの順にたどり、集合の順に頼らない
  - 書く前の文を `fresh` 無しで作っても、「新しく当たった」かの判定はずれない。`fresh` のレーンは書く前の計画に無いので、書く前からある輪は `fresh` のレーンを通らず、同じ文になるためである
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
| 後ろの行の after の値 | レーンの `after` の 2 行と同じ | 同じ | 基準の行より後ろで最初の終わっていない行 |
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

`Fresh` は `NamedTuple`（`lanes: frozenset[str]`・`entry: Literal["lane_add", "create"]`）で、`lane/rules.py` に置き、`lane/__init__.py` が同じ名前で公開する。`fresh` が None なら、どのレーンも保存済みとして扱う（`set`・行の組み換え・`checked_write` の経路）。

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
| `_cycle_graph` | レーン 3 本（1 本は行なし）・行 5 行・`after` の値 2 件・後ろの行の after の値 1 件（どれも別の辺になる値）で、辺が「行の数＋値の数」 | 行がすべて終わったレーンを指す値・終わった行を指す値では辺を張らない。行を持たないレーンを参照する側と参照される側に置いた輪を見つける。基準の行より後ろの行がすべて終わったレーンの後ろの行の after では辺を張らない。最初の終わっていない行が基準の行より後ろにあるレーンで、レーンの `after` と後ろの行の after が同じ行を指すと、辺は 1 本で、その辺の `sources` に 2 件とも残る | — |
| `_after_errors` | 受け入れ条件 1 の後の計画で空。設計書の決定 3 の例（`a1`〜`a5`、2 回目の移動）で空。`la/r3` を `lb` へ移し、`la/r2` を未着手のまま最後の `la/r4` を中止した後、`lb` の `after` に `la` を書いても空 | レーンの `after` だけの既存の輪の入力（`test_lane.py`・`test_plan.py` の既存の場合）を今も断る。上の中止の後に `la` の末尾へ `row add` した行が輪を作るなら、`row add` を I21 で断る | I38 の基準の行が無いと知らせる。後ろの行の after の先が無いと知らせる |
| `_cycle_text` | 設計書の例の `set lb --after la/a1 la/a2 la/a4` の断りの文が、`la/a4（行 la/r4）`・`lb/a3（行 lb/r1。…set では変えられない）`・`set --after で直せる値` の `la/a4` を含む | 輪にレーンの `after` が無いとき、直せる値の代わりに「移す行か順序を見直す」を出す。同じ辺にまとまったレーンの `after` と後ろの行の after を、どちらも出どころに出す | `lane add --replace` で、足すレーンの設定の `after` が輪を作ると、`set --after` ではなく「追加するレーンの設定ファイルの after で直す値」を出す。`init` で計画のファイルの `after` が輪を作ると「計画のファイルの after で直す値」を出す |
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
| `_add_lane` | 同上 | 変更 | 変えない | `_replace_afters` が返した中身をそのまま `lane_changed` の `payload` にする。書いた後の検査（`_new_errors`）に、足すレーンを `Fresh(frozenset({足すレーン}), "lane_add")` として渡す。`tail_after` を書くときは、表の版を確かめてから書く（「保存先の表の版」の節） |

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

後ろの行の after を書いてよいのは、表の版が 3 で、版を 3 へ上げた時点で更新の前の版の操作が保存先を使っていなかった場合だけである。更新の前の版は、保存先を開くときに表の版を 1 回だけ確かめ、その後のトランザクションでは確かめ直さない。そのため、表の版を上げるだけでは足りない。例えば、更新の前の版の `move` が保存先を開いて版の検査を通った直後に、新しい版が版を上げて `--replace` を確定したとする。`move` はその後でトランザクションに入り、I39 を知らずに後ろの行を移す。保存済みの後ろの行は、移した作業の完了を待たずに実装へ進める。この節では、版を上げる前に更新の前の版の操作を締め出す手順と、締め出せないときに後ろの行の after を書かない手順を決める。

| 保存先 | 更新の前の版が版の検査から閉じるまで持つもの | 新しい版が版を上げる前に取るもの | 締め出せる範囲 |
| --- | --- | --- | --- |
| SQLite（既定の保存先） | `<実ファイル>.lock` の共有のロック。`open_store` も `open_existing` も、版を読む前に取り、保存先を閉じるまで持つ | 同じロックの排他。待たずに試す（`db_lock(path, exclusive=True)`）。取れなければ版を上げず、版 2 のまま開く | すべて。排他が取れたなら、版の検査を通ってまだ閉じていない操作は無い |
| PostgreSQL | 無い（版の検査とトランザクションは別の接続） | 表を作るときと同じ advisory lock に加え、`LOCK TABLE ndf_progress_events IN ACCESS EXCLUSIVE MODE`。事象の表を読み書きしているトランザクションが終わるまで待つ | 事象の表に触れたトランザクションまで。版の検査を通ってから最初の文を打つまでの操作は締め出せない |

SQLite で排他が取れないのは、ほかのプロセスが保存先を開いている間だけである。NDF のコマンドと見守りプロセス（`plan/keep.py`）は、操作ごとに保存先を開いて閉じるので、ロックを持ち続けるプロセスは無い。更新の前の版の操作が終われば、次に開いた新しい版のプロセスが版を上げる。

PostgreSQL に残る隙間は、更新の前の版のコードを変えずには閉じられない。更新の前の版の 1 つの操作の中で、`open_store` が返ってからトランザクションの最初の文を打つまでの間である。この隙間に入った操作だけが、版を上げた後に書き込みうる。設計書の「影響と危険」の「版の混ざり」の代償に、この隙間を書く。PostgreSQL を使う利用者には、変更履歴で「NDF を上げるときは、同じ保存先を使う更新の前の版の操作を止めてから上げる」と案内する。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `SCHEMA_VERSION` | `plugins/ndf/src/ndf/progress/store.py` | 変更（定数） | `SCHEMA_VERSION = 3` | 表の版。更新の前の版（2）は、版 3 の保存先を開くと `StoreFormatNewer` で止まる |
| `open_store` | 同上 | 変更 | 変えない | SQLite で表の版が `IN_PLACE_FROM` のとき、共有のロックを放してから排他を待たずに試す。取れたら `_raise_version` を呼んで排他を放し、共有を取り直して版を読み直す。取れなければ共有を取り直し、版 2 のまま開く |
| `ensure_schema` | 同上 | 変更 | 変えない | 表の版が `IN_PLACE_FROM` のとき、PostgreSQL なら `_raise_version` を呼んで続ける。SQLite では書き換えずに返し、`open_store` に任せる。それ以外の古い版は、これまでどおり作り直しの手順を示して止まる |
| `_raise_version` | 同上 | 新設 | `_raise_version(engine: sa.Engine) -> None` | 表の版が `IN_PLACE_FROM` のときだけ、値を `SCHEMA_VERSION` へ書き換える。PostgreSQL では、上の表の 2 つのロックを同じトランザクションで取ってから書き換える。SQLite では、呼び手が排他のロックを持っていることを前提にする |
| `open_existing` | 同上 | 変更 | 変えない | 表の版が `SCHEMA_VERSION` か `IN_PLACE_FROM` なら開いて返す。版 2 でも書き換えない。版 2 の保存先は後ろの行の after を持たない（下の `read_version` の確かめがあるため）ので、読むだけの呼び手はこれまでどおり読める |
| `read_version` | 同上 | 新設 | `read_version(conn: sa.Connection) -> Optional[int]` | 開いたトランザクションの中で表の版を読む。`_read_version` と同じ問い合わせを、渡された接続で打つ |
| `format_check` | `plugins/ndf/src/ndf/progress/lane/__init__.py` | 変更 | 変えない | `table_version` だけは `TABLE_VERSIONS` のどれかなら一致とみなし、ほかのキーはこれまでどおり完全一致で比べる |
| `_add_lane` | `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | 変えない | `_replace_afters` が `tail_after` を返したときは、事象を書く前に同じトランザクションで `store.read_version` を読む。`SCHEMA_VERSION` でなければ何も書かずに断る |

- `_raise_version`
  - 事後条件: 表の版は `SCHEMA_VERSION`。表の列と行は変わらない
  - 副作用: `ndf_progress_meta` の 1 行を書き換える
- `open_store`
  - 事後条件: 返したとき、表の版は 2 か 3。2 のまま返すのは、SQLite でほかのプロセスが保存先を開いていたときだけである
- `_add_lane`
  - 事後条件: 後ろの行の after を持つ事象を書くのは、同じトランザクションで表の版が 3 と読めたときだけである。そのため、後ろの行の after を持つ保存先の表の版はいつも 3 で、版を 3 へ上げた時点で更新の前の版の操作は締め出してある（PostgreSQL の隙間を除く）

### 処理の手順

| 関数 | 読んだ表の版 | 結果 |
| --- | --- | --- |
| `ensure_schema` | 無い（表が無い） | `_write_schema` で表を作る（これまでどおり） |
| `ensure_schema` | `SCHEMA_VERSION`（3） | 何もしない |
| `ensure_schema`（PostgreSQL） | `IN_PLACE_FROM`（2） | `_raise_version` で 3 へ書き換える。事象の表を使うトランザクションが終わるまで待つ |
| `ensure_schema`（SQLite） | `IN_PLACE_FROM`（2） | 書き換えずに返す |
| `open_store`（SQLite） | 2。排他のロックが取れた | `_raise_version` で 3 へ書き換え、共有を取り直す |
| `open_store`（SQLite） | 2。排他のロックが取れない（ほかのプロセスが開いている） | 版 2 のまま開く。次に開いたときにまた試す |
| `ensure_schema` | 1 | `StoreBroken`（作り直しの手順。これまでどおり） |
| `ensure_schema` | 4 以上 | `StoreFormatNewer`（これまでどおり） |
| `open_existing` | 2 か 3 | 書き換えずに開いて返す |
| `open_existing` | 表が無い・1 | `StoreNotReady`（これまでどおり） |
| `open_existing` | 4 以上 | `StoreFormatNewer`（これまでどおり） |
| 更新の前の版の `ensure_schema` | 3 | `StoreFormatNewer` で止まる（更新の前の版のコードのまま） |
| `_add_lane` | `tail_after` を書く書き込みで 2 | 断る。何も書かない |
| `_add_lane` | `tail_after` を書かない書き込み（末尾・先頭の行の移動など） | 版によらず、これまでどおり書く |
| `format_check` | 計画の `table_version` が 2 か 3 | 一致とみなす |
| `format_check` | 計画の `table_version` がそれ以外 | `FormatMismatch`（これまでどおり） |

利用者が使う `ndf lanes start --resume` は、移行を行う `open_store` より先に、計画があるかを `open_existing` で読む（`plan/cli.py` の `_check_start`）。`open_existing` が版 2 を受けるので、表の版 2 の保存先でも、更新後の最初の `start --resume` は止まらずに計画を見つける。その後の `open_store` が版を上げ、書き込みはそれからになる。利用者が先に別のコマンドで保存先を移行する操作は要らない。`status` などの読むだけのコマンドも、版 2 のまま読める。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `IN_PLACE_FROM` | 定数（版の値だけを書き換えて使う、1 つ前の表の版） | `plugins/ndf/src/ndf/progress/store.py` | `2` |
| `TABLE_VERSIONS` | 定数（計画が記録した `table_version` として受ける値） | `plugins/ndf/src/ndf/progress/lane/__init__.py` | `(store.IN_PLACE_FROM, store.SCHEMA_VERSION)`。値を `store.py` の 2 つの定数から作り、同じ数を 2 か所に書かない |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 新しい版の複数のプロセスが、同じ版 2 の保存先を同時に開く | `ndf_progress_meta` の `schema_version` の行 | SQLite: `<実ファイル>.lock` の排他を待たずに試す。取れなかったプロセスは版 2 のまま開く。PostgreSQL: `_write_schema` と同じ advisory lock | 書き換えは `value = 2` の行だけを対象にする更新なので、2 回目は何も変えない。途中で止まってもトランザクションごと戻り、次に開いたときにやり直す |
| 更新の前の版の操作が、版の検査を通った後で、新しい版が版を上げる | 保存先全体 | SQLite: 更新の前の版が共有のロックを持つ間は排他が取れないので、版は 2 のまま。新しい版の `--replace` は後ろの行の after を書かずに断る。PostgreSQL: `LOCK TABLE` が、事象の表を使っている更新の前の版のトランザクションの終わりを待つ（隙間は上の表のとおり） | 断れば何も書かないので、更新の前の版の操作が終わってから打ち直せる |
| 新しい版が版を上げた後に、更新の前の版が保存先を開く | 保存先全体 | 取らない。更新の前の版は版の検査で `StoreFormatNewer` で止まる | 更新の前の版は止まった操作の記録を書かないので、元の行と待ちは残る。新しい版で開き直せば続く |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_raise_version` | 表の版を 2 から 3 へ書き換えたこと（書き換えたときだけ） | ログの INFO | 接続 URL のパスワード（出すなら `render_as_string(hide_password=True)`） |
| `open_store` | SQLite でほかのプロセスが開いていて、版を上げなかったこと | ログの DEBUG | 同上 |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_raise_version` | 書き換えの取り合い・接続の失敗 | 同時に開いた別のプロセス、DB の不調 | `_translated` が SQLAlchemy の例外を訳す（今の `ensure_schema` と同じ） | 止める（`StoreBusy`・`StoreUnreachable` など） | 今の `open_store` の失敗と同じ出力 | トランザクションが戻るので、打ち直せる |
| `_add_lane` | 後ろの行の after を書く `--replace` で、表の版が 2 | SQLite でほかのプロセス（更新の前の版を含む）が保存先を開いていて、版を上げられなかった | 同じトランザクションの `store.read_version` | 止める（`model.Refused`） | `ステートマシンの保存先の版を 3 へ上げられていないので、中ほどの行を移せない。保存先を開いているほかのプロセス（更新の前の版の NDF を含む）が終わってから打ち直す`、終了コード 1 | 何も書かない。ほかのプロセスが閉じた後に打ち直すと、`open_store` が版を上げて通る |
| 更新の前の版の `ensure_schema` | 表の版が新しい | 保存先を新しい版が使った | 更新の前の版の `found > SCHEMA_VERSION` | 止める（`StoreFormatNewer`） | `ステートマシンの表のバージョン 3 が自分の 2 より新しい: …`。終了コードは更新の前の版の扱いのまま | 記録は消えない。NDF を新しい版へ上げて打ち直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_raise_version` | `_write_schema`（表を作り、版を書く） | `sed -n 308,316p plugins/ndf/src/ndf/progress/store.py` | 使えない。表の作成（`create_all`）と版の書き込みを 1 つにした関数で、版だけを書き換える形を持たない。advisory lock の取り方は同じものを使う |
| `_raise_version` | `db_lock`（`<実ファイル>.lock`） | `sed -n 198,215p plugins/ndf/src/ndf/progress/store.py` | 使う。排他は待たずに試し、取れなければ `StoreInUse` を上げるので、`open_store` はそれを受けて版 2 のまま開く |
| `read_version` | `_read_version`（Engine から版を読む） | `sed -n 300,305p plugins/ndf/src/ndf/progress/store.py` | 使えない。自分で接続を開くので、書き込みのトランザクションの中で読めない。問い合わせの文は同じものを使い、`_read_version` は `read_version` を呼ぶ形にする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `open_store`・`ensure_schema`・`_raise_version` | ほかに開いているプロセスが無い版 2 の保存先を開くと、版が 3 になり、表の列と事象は変わらない | 版 3 の保存先を開いても何も書かない。2 回続けて開いても版は 3 のまま。ほかのハンドルが `<実ファイル>.lock` を共有で持っている間は、版 2 のまま開く | 版 1 はこれまでどおり作り直しの手順で止まる |
| 版の検査を通った更新の前の版の締め出し | `SCHEMA_VERSION` を 2 に差し替えて保存先を開いたままにする（更新の前の版が版の検査を通った状態）。その間に新しい版で開くと版は 2 のままで、中ほどの行の `--replace` は断られ、事象が増えない。更新の前の版の側の `move` はそのまま通り、待ちは食い違わない。更新の前の版が閉じた後に打ち直すと、版が 3 になり `--replace` が通る | 末尾の行の `--replace`（後ろの行の after を書かない）は、版 2 のままでも通る | — |
| 更新の前の版を止める | 版 3 の保存先を、`SCHEMA_VERSION` を 2 に差し替えて開くと `StoreFormatNewer` で止まり、`lane add --replace`・`move`・`begin_implementation` のどれも事象を書かない | — | — |
| `open_existing` | 版 2 の保存先を開いて計画を読め、版は 2 のまま変わらない | 版 3 の保存先もこれまでどおり読める | 表が無い・版 1 は `StoreNotReady`、版 4 は `StoreFormatNewer` |
| `ndf lanes start --resume`（`_check_start` を通る CLI の入口） | 表の版 2 の保存先と `table_version` が 2 の計画で、`start --resume` が止まらずに計画を再開し、表の版が 3 になる。続けて中ほどの行の `--replace` が成功する | — | — |
| `format_check` | `table_version` が 2 の計画を新しい版で再開できる | `table_version` が 3 の計画も通る | `table_version` が 1 の計画は `FormatMismatch` |

PostgreSQL の経路（`LOCK TABLE` と advisory lock）は、手元のテストに PostgreSQL の環境が無いので、実装の PR のレビューで手順を読んで確かめる。

## 手順書と用語集

満たす決定: 決定 1・決定 4・決定 5、受け入れ条件 11、設計書の「用語」

手順書と用語集には関数が無いので、変える内容だけを書く。文言を照合するテストは書かず、差分をレビューで読む。

| ファイル | 変える内容 |
| --- | --- |
| `plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md` | 「検査」に I21（行の単位のグラフ、輪の断りの文の読み方）・I18（後ろの行の after が指す行は後ろへ回せないが中止できる）・I38・I39 を足す。後ろの行の after がいつ書かれ、`set` では変えられず、取りやめは移した先の行の中止で行うことを書く |
| `plugins/ndf/skills/issue-plan-strategy/references/sprint-plan.md` | `--replace` で中ほどの未着手の作業を移せること、元のレーンへの書き方の 3 つの分岐（設計書の「解き方の全体像」）を書く |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 実装の待ちが、レーンの `after` に加えて、その行に効く後ろの行の after を待つことを書く |
| `plugins/ndf/skills/development-workflow/references/parallel-checks.md` | I21 の断りの文で、`set --after` で直せる値、このコマンドに渡したファイル（追加するレーンの設定ファイルか計画のファイル）で直す値、直せない値（後ろの行の after）の見分け方を書く。作業の名前で指すレーンを行のキーで書いたときの断りの直し方を書く |
| `plugins/ndf/docs/contracts/commands.md` | `ndf lanes status` のレーンの要素の `tail_after`、`lane add --replace` が中ほどの行で成功すること、`move` の I39 の断りを、設計書の「入出力のコントラクト」の表のとおり書く |
| `docs/glossary/glossary.json` | 「後ろの行の after」を追加し、「実装の待ち」の意味を設計書の「用語」の表のとおり変える。`ndf records glossary render` で `docs/glossary/ndf-parallel.md`・`docs/glossary.md` を作り直し、`ndf records glossary meanings` が `ok` であることを確かめる |
