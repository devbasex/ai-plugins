# cross-review: 上限で止まった同じ head を、新しい材料が無ければ回し直さずに前回の止まった結果を返す詳細設計（#5108）

元の設計書: [issue-5108-design.md](design.md)

この文書は元の設計書と並べて読む。次の語と番号は、元の設計書で説明している。

| 語・番号 | 説明のある場所 |
| --- | --- |
| 区分（`--round-pool`）・止まる 3 つの経路 (a)〜(c)・延長枠・開き直し | 「今の姿」 |
| 足すべき内容・相手役 | 「今の姿」と「文脈と制約」 |
| 決定 1 の条件 (0)〜(5)・決定 2・決定 3 の表 | 「決定の記録」 |
| 受け入れ条件・不変条件 I1〜I3 | 「テスト設計」と「ドメインモデル」 |

## モジュールマップ

```text
plugins/ndf/src/ndf/
├── domains/crossreview/
│   ├── rounds_decide.py     # 止まった区分・止まったときの head・足すべき内容の判定（Git も状態の書き込みも持たない）
│   ├── scope_decide.py      # レビューの条件の比較を same_conditions に切り出す
│   ├── round_tests.py       # ラウンドテストの設定を 1 回の Git の起動で読む
│   ├── drive_tests.py       # 設定のハッシュの読み込みと、(b) の停止で書く値
│   └── drive.py             # 判定の順序・記録への書き込み・結果の組み立て
└── progress/
    ├── folding.py           # 変更要求の回数を数える
    ├── plan_runs.py         # 既定のレビューの起動へ --gate-rejections を渡す
    ├── run.py               # 変更要求の回数を工程の呼び出しへ渡す
    └── recover.py           # --gate-rejections の付いた既定の起動を見分ける
plugins/ndf/tests/
├── domains/crossreview/test_crossreview_exhausted_reuse.py *
└── progress/test_invoke.py, test_recover.py
```

依存の向きはどれも一方向である。

| 側 | 依存の向き |
| --- | --- |
| cross-review | `drive.py` → `drive_tests.py` → `round_tests.py`。`drive.py` → `rounds_decide.py`・`scope_decide.py`。`rounds_decide.py` と `scope_decide.py` は互いを読まない |
| 工程 | `run.py` → `folding.py`・`plan_runs.py`。`recover.py` → `plan_runs.py` |
| 両者の間 | 互いを読まない。値は起動の引数 `--gate-rejections` だけで渡る（決定 2） |

分け方の理由は次の 3 つである。

- 判定のうち記録と数だけで決まる部分は、今の計画の関数と同じく `rounds_decide.py` に純粋な関数で置く。止まった区分か・上限を使い切ったか・止まったときの head・足すべき内容が当たる
- Git・GitHub・状態ファイルを読む部分は `drive.py` に置く。テストが記録の組み合わせを、起動の差し替え無しで縛れるためである
- レビューの条件の比較は、収束の結果を返す判定（`reusable_record`）と共通なので `scope_decide.py` に置く（決定 1 の (3)）

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/crossreview/rounds_decide.py` | 変更 | 上限で止まった区分を見つけ、今の上限でも次のラウンドが無いかと、止まったときの head・足すべき内容を決める | `finish_decide` | モジュール `rounds_decide` | `Unjudgeable`（新設）、`stopped_rows`（新設）、`spent_plan`（新設）、`stopped_head`（新設）、`handed_known`（新設）、`exhausted_detail`（新設）、定数 `STOPPED_TEST_SETTINGS`・`HANDED_GIVEN`・`EXHAUSTED_REUSED`（新設） |
| `plugins/ndf/src/ndf/domains/crossreview/scope_decide.py` | 変更 | レビューの条件とラウンドテストの設定のハッシュが記録と同じかを返す | `store`、`finish_decide` | モジュール `scope_decide` | `same_conditions`（新設）、`reusable_record`（比較を `same_conditions` に任せるだけ） |
| `plugins/ndf/src/ndf/domains/crossreview/round_tests.py` | 変更 | マージ先と HEAD の `.ndf/project.json` を 1 回で読み、採る設定を返す | `adapters.git` | モジュール `round_tests` | `Approved`（新設）、`approved_tests`（新設）、`approved_suites`・`approved_env_allow`（削除） |
| `plugins/ndf/src/ndf/domains/crossreview/drive_tests.py` | 変更 | 設定のハッシュを 1 回だけ読み、(b) の停止で書く値を返す | `round_tests` | モジュール `drive_tests` | `test_settings`（変更）、`stopped_settings`（新設） |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 変更 | 判定の順序を組み、記録へ 2 つのキーを書き、前回の止まった結果を返す | `rounds_decide`、`scope_decide`、`drive_tests` | モジュール `drive` | `_exhausted`（新設）、`_reserve_stop`（新設。`_no_reserve` の前半を切り出す）、`_drive_rounds`・`_plan`・`_round_record`・`_judged`・`_summary`・`_no_reserve`・`_keeping`（変更） |
| `plugins/ndf/src/ndf/progress/folding.py` | 変更 | 工程の承認ゲートで受けた変更要求の回数を数える | — | クラス `StepProgress` | 欄 `rejections`（新設）、`_answered`（変更） |
| `plugins/ndf/src/ndf/progress/plan_runs.py` | 変更 | 既定のレビューの起動の区分の引数に `--gate-rejections <回数>` を続ける | — | クラス `StageRun` | 欄 `rejections`（新設）、`pool_args`（変更）、定数 `REJECTIONS_FLAG`（新設） |
| `plugins/ndf/src/ndf/progress/run.py` | 変更 | 工程の呼び出しを組むときに、変更要求の回数を渡す | `folding`、`plan_runs` | モジュール `run` | `_prepare`・`_run_step`（`replace` に `rejections=prog.rejections` を足すだけ） |
| `plugins/ndf/src/ndf/progress/recover.py` | 変更 | `--gate-rejections` の付いた起動も既定の起動と見分ける | `plan_runs` | モジュール `recover` | `is_default_review`（変更） |
| `plugins/ndf/tests/domains/crossreview/test_crossreview_exhausted_reuse.py` | 新設 | テスト設計の cross-review の行を縛る | `drive`、`rounds_decide`、`scope_decide` | — | — |
| `plugins/ndf/tests/progress/test_invoke.py` | 変更 | 既定のレビューの起動に `--gate-rejections` が付くことを縛る | `progress` | — | — |
| `plugins/ndf/tests/progress/test_recover.py` | 変更 | 再実行の検査が新しい起動の並びを既定と見分けることを縛る | `progress.recover` | — | — |

元の設計書の「設計の結果」の表に無いファイルを 1 つ直す。対象は `plugins/ndf/tests/domains/crossreview/test_crossreview_round_tests.py` である。このファイルは `approved_suites` と `approved_env_allow` を呼んでいるので、呼ぶ先を `approved_tests` に変える。このファイルは、同じスプリントの #5121（前のラウンドから引き継いだ補助のファイルをラウンドテストから外す変更）も変える。

## 上限で止まった区分の判定（rounds_decide）

満たす決定: 決定 1、決定 3、受け入れ条件 1・2・5、不変条件 I1・I2

分け方の理由: 決定 1 の条件のうち、記録と今の数だけで決まるものを、条件ごとに 1 つの関数にする。`drive._exhausted` が安い条件から順に呼び、外れたところで止めるためである。関数と条件の対応は次のとおりである。

| 関数 | 確かめる条件 |
| --- | --- |
| `stopped_rows` | 判定の対象に当たるか |
| `spent_plan` | 決定 1 の (1) と (1') |
| `stopped_head` | 決定 1 の (2) で比べる、止まったときの head |
| `handed_known` | 決定 1 の (5) |

Git の起動が必要な決定 1 の (3) は、`scope_decide` の節の関数が受け持ち、最後に回す。決定 3 の表で「比べられない欠け」とした値は、関数ごとに戻り値で表さず、例外 `Unjudgeable` で送る。欠けの判定がどの関数でも同じ扱い（注意に載せて回し直す）で、呼び手が 1 か所で受けられるためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Unjudgeable` | `plugins/ndf/src/ndf/domains/crossreview/rounds_decide.py` | 新設 | `class Unjudgeable(Exception)`（引数は注意の文） | 決定 3 の表の「比べられない欠け」を呼び手へ送る |
| `stopped_rows` | 同上 | 新設 | `stopped_rows(rounds: Sequence[Mapping[str, Any]], pending: Optional[Mapping[str, Any]], pool: str) -> Optional[list[Mapping[str, Any]]]` | 決定 1 の判定の対象に当たるとき、止まった区分の記録を返す（当たらなければ None） |
| `spent_plan` | 同上 | 新設 | `spent_plan(rows: Sequence[Mapping[str, Any]], counts: Counts, pool: str) -> Optional[RoundPlan]` | 止まった区分の記録に今の上限で計画を当て直し、次のラウンドが無ければ（決定 1 の (1)）その計画を返す。(1')（今の `--max-rounds` が使った通常ラウンドの数以下）は、通常枠を使い切って止まる経路にだけ求める |
| `stopped_head` | 同上 | 新設 | `stopped_head(last: Mapping[str, Any]) -> str` | 決定 3 の表のとおり、止まったときの head を返す |
| `handed_known` | 同上 | 新設 | `handed_known(last: Mapping[str, Any], undecided: Sequence[fin.Handed]) -> bool` | まだ決めていない足すべき内容が、止まったラウンドの `handed_given` に id と本文の組ですべて含まれるかを返す（決定 1 の (5)） |
| `exhausted_detail` | 同上 | 新設 | `exhausted_detail(plan_: RoundPlan, pool: str, ignored: bool) -> str` | 前回の止まった結果を返したことと回し直す手段の文に、止まった区分の `no_reserve_detail` を続けた文を返す（受け入れ条件 2） |

- `stopped_rows`
  - 事後条件: 次のすべてに当たるときだけ、`in_pool(rounds, <最後の記録の pool>)` を返す
    - 今の区分 `pool` が空でない
    - `pending` が None（決定 1 の (0)）
    - `rounds` が空でない
    - 最後の記録が `pool` キーを持ち、その値が `pool` と違う
    - 最後の記録の判定が `changes_required` か `max_rounds`
- `spent_plan`
  - 事後条件: `plan(rows, None, counts, False, pool)` で計画を作り、次の 2 つの場合に分ける
    - `reserve_short` が真: (c) の延長枠不足の停止である。この停止は通常枠が残っていても起き、`--max-rounds` を上げても解けない（`drive._rounds_from` は `reserve_short` を通常枠より先に見て止まる）。そこで (1') を求めずに計画を返す。延長枠を上げた起動は `reserve_short` が偽になり、下の場合へ進む
    - `reserve_short` が偽: `next_slot(plan, rows, len(rows) + 1, first_extend(plan, rows[-1]))` が None で、かつ `counts.max_rounds <= plan.normal_used` のときだけ計画を返す。(b) の記録は `next_slot` が延長枠だけを見るので、通常枠の引き上げを (1') で拾う
- `stopped_head`
  - 事後条件: 最後の記録の `fix` の後に `test_fixes` を記録の順に並べ、後ろから見て最初の、`advanced` が偽でない修正の `pushed`。そのような修正が無ければ記録の `head`
- `handed_known`
  - 事後条件: `handed_given` が無い記録は空の並びとみなす（決定 3 の表）。`undecided` が空なら真

`spent_plan` が `reserve_short` を先に見るのは、`next_slot` が「critical を直したのに延長ラウンドが残らない」記録で `ValueError` を送るためである。この記録は (c) の停止そのもので、`reserve_short` が真になるので、先に見れば `next_slot` の誤りに当たらない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `stopped_rows` | 最後の記録の `pool` が文字列でない | 壊れた記録 | 値の型 | `Unjudgeable("最後のラウンドの区分を読めない")` | 呼び手が注意に載せて回し直す | 状態を書かない。回し直した後は記録が書き直される |
| `stopped_rows` | 最後の記録に `pool` キーが無い | 区分の名前の無い起動の記録 | キーの有無 | None（対象にしない。注意も載せない） | 無し（これまでどおり始まる） | 同上 |
| `spent_plan` | 止まった区分に `kind` の無い記録がある | 11.0.54 までの記録・壊れた記録 | キーの有無 | `Unjudgeable("止まった区分のラウンドの種類を読めない")` | 同上 | 同上 |
| `stopped_head` | `head` が無い・後ろから見て最初のコミットが進んだ修正に `pushed` が無い | 壊れた記録・送る前に止まった修正 | 値の型とキーの有無 | `Unjudgeable("止まったときの head を決められない")`（それより前の修正の `pushed` へは戻らない） | 同上 | 同上 |

`kind` の無い記録を `kind_of` のように通常ラウンドとして数えないのは、決定 3 の表が欠けとして回し直すと決めているためである。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `STOPPED_TEST_SETTINGS` | 定数（ラウンドの記録のキー） | `plugins/ndf/src/ndf/domains/crossreview/rounds_decide.py` | `"stopped_test_settings"` |
| `HANDED_GIVEN` | 定数（ラウンドの記録のキー） | 同上 | `"handed_given"`。値は `[{"id": <id>, "text": <本文>}, ...]` |
| `EXHAUSTED_REUSED` | 定数（文） | 同上 | `"前回の止まった結果を返した。回し直すには変更要求を出すか、文書を直して push する"` |

2 つのキーを `rounds_decide.py` に置くのは、読む側（この節の関数）と書く側（`drive.py`）の両方が今の `POOL`・`KIND` と同じ場所から引くためである。`handed_given` の要素を `[id, 本文]` の並びでなく辞書にするのは、状態ファイルを人が読んだときに、どちらが本文か分かるためである。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Unjudgeable` | `settings.DriveStopped`、`ValueError`（`plan`・`next_slot` が送る） | `grep -n 'class .*Exception\|raise ValueError' plugins/ndf/src/ndf/domains/crossreview/rounds_decide.py plugins/ndf/src/ndf/domains/crossreview/settings.py` | 使えない。`DriveStopped` は起動を止める例外で、回し直す扱いと混ざる。`ValueError` は計画の誤り（実装の誤り）にも使われていて、記録の欠けと見分けられない |
| `stopped_rows` | `in_pool`、`pool_of` | `rounds_decide.py` を読んだ | `in_pool` を使う。`pool_of` はキーの無い記録と文字列でない値を `""` にまとめるので、決定 3 の 2 つの扱いを分けられず使えない |
| `spent_plan` | `plan`、`first_extend`、`next_slot`、`reserve_short` | 同上 | すべて使う。止まる経路（「今の姿」の (a)〜(c)）と同じ計算にするため、新しい計算を書かない |
| `stopped_head` | `unreviewed_fix`、`_sha_keys` | 同上 | 使えない。どちらも「読まれていない修正があるか」を返し、どのコミットかを返さない。修正の並べ方（`fix` の後に `test_fixes`）だけそろえる |
| `handed_known` | `FindingJournal.pending` | `grep -n 'def pending' plugins/ndf/src/ndf/domains/crossreview/journal.py` | 呼び手が `pending` の 2 つ目を渡す。比べる部分は新しく書く |
| `exhausted_detail` | `no_reserve_detail` | `rounds_decide.py` を読んだ | 使う。前に `EXHAUSTED_REUSED` を置くだけにする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `stopped_rows` | 別の名前の区分の `max_rounds`・`changes_required` で記録を返す | 同じ区分・`errored`・判定待ちの記録あり・今の区分が空で None | `pool` が文字列でないと `Unjudgeable`。`pool` キーが無いと None |
| `spent_plan` | (a)・(b)・(c) の記録で計画を返す。通常枠を残したまま延長枠を下げて (c) で止まった記録（最後のラウンドに読まれていない critical の修正がある）でも、同じ上限なら計画を返す | 通常ラウンドの途中の記録で None。延長枠を上げると None。`--max-rounds` を上げると (b) でも None。通常枠を残した (c) は `--max-rounds` を上げても計画を返す | `kind` の無い記録で `Unjudgeable` |
| `stopped_head` | 送った修正の `pushed` | 全件を見送った修正（`advanced` が偽で `pushed` 無し）ならラウンドの `head` | `test_fixes` がコミットを進めたのに `pushed` が無いと、前の `fix` の `pushed` へ戻らずに `Unjudgeable` |
| `handed_known` | 同じ id と本文で真 | `handed_given` が無い・まだ決めていない内容が無いと真 | 同じ id で本文が違うと偽 |

## レビューの条件の比較（scope_decide）

満たす決定: 決定 1 の (3)、受け入れ条件 5・7

分け方の理由: 決定 1 の (3)。収束の結果を返す判定（`reusable_record`）とこの判定が、同じ比較を 1 つの関数で使う。収束を前提にした条件（判定・テストの成功・MVV の根拠の確かめ）は、`reusable_record` の側に残す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `same_conditions` | `plugins/ndf/src/ndf/domains/crossreview/scope_decide.py` | 新設 | `same_conditions(record: Mapping[str, Any], basis: Basis, digest: str, checked: bool = False) -> Optional[bool]` | 先に条件を比べ、記録が `basis` に合わなければ（`_matches(record, basis, checked)` が偽なら）偽を返す（注意は載せない。設計書の決定 3 の表の「レビューの条件」の行）。条件が合えば、記録のラウンドテストの設定のハッシュが `digest` と同じかを返す。条件が合い、ハッシュが記録に無いときだけ None を返す |
| `reusable_record` | 同上 | 変更 | `reusable_record(record, basis, head, digest) -> bool`（変えない） | 振る舞いは変えない。条件とハッシュの比較は `same_conditions(record, basis, digest, checked=True)` に任せる。それ以外の確かめ（読んだ head、テストの記録の head と状態）は `reusable_record` に残す |

- `same_conditions`
  - 事後条件: 記録のハッシュは `tests.settings` を先に、無ければ `stopped_test_settings` を読む（1 つの記録はどちらか一方だけを持つ）。どちらも無ければ None

`checked` の既定を偽にするのは、この判定が MVV の根拠の確かめ（`finish_decide.MVV_CHECKED`）を外すと決定 1 の (3) が決めているためである。`reusable_record` だけが真を渡す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `same_conditions` | ハッシュが記録に無い | 記録に `tests.settings` も `stopped_test_settings` も無い。次の 2 つのどちらかで起きる。(1) この設計の前の版が書いた記録（ラウンドテストの前に (b) の経路で止まった記録は、`stopped_test_settings` を書く仕組みが無かった）。(2) この設計の後に (b) の経路で止まったが、止まる時点のラウンドテストの設定を読めず、`stopped_test_settings` を書かなかった記録（下の `_judged` の行） | キーの有無 | None を返す。呼び手（`drive._exhausted`）が比べられない欠けとして注意に載せて回し直す | 注意 | 状態を書かない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `same_conditions` | `_matches`、`same_review`、`reusable_record` | `scope_decide.py` を読んだ | `_matches` を使う。`same_review` はハッシュを比べないので使えない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `same_conditions` | 条件とハッシュが同じで真 | `stopped_test_settings` だけを持つ記録で比べる。比較の起点・相手役・MVV のどれかが違うと偽（受け入れ条件 5） | ハッシュが無いと None |
| `reusable_record` | 今のテストがそのまま通る（受け入れ条件 7） | — | — |

## ラウンドテストの設定の読み込み（round_tests・drive_tests）

満たす決定: 決定 1 の (3)、受け入れ条件 5

分け方の理由: 決定 1 の (3)。マージ先と HEAD の `.ndf/project.json` を 1 回の `g.blobs` で読む。採る設定と、HEAD の `test.suites` がそれと違うかを 1 つの値で返す。採る設定はマージ先の `test.suites` と `test.env_allow` である。(b) の停止で書く値の読み込みは、読めないときの扱いが `test_settings` と違うので、別の関数にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Approved` | `plugins/ndf/src/ndf/domains/crossreview/round_tests.py` | 新設 | `NamedTuple(suites: Any, env_allow: tuple[str, ...], differs: bool)` | マージ先から採った設定と、HEAD の `test.suites` がそれと違うかを持つ |
| `approved_tests` | 同上 | 新設 | `approved_tests(g: git.Git, base: str) -> Approved` | `_base_test(g, base, with_head=True)` の 1 回の読み込みから、マージ先の `test.suites`・`test.env_allow`（文字列の要素だけ）と、HEAD の `test.suites` が違うかを返す |
| `test_settings` | `plugins/ndf/src/ndf/domains/crossreview/drive_tests.py` | 変更 | `test_settings(run: Any) -> str`（変えない） | 振る舞いは変えない。`approved_tests` を 1 回呼び、Git の起動を 2 回から 1 回にする |
| `stopped_settings` | 同上 | 新設 | `stopped_settings(run: Any) -> Optional[str]` | (b) の停止で書く設定のハッシュを返す。読めなければ注意に載せて None を返す |

- `approved_tests`
  - 副作用: Git の起動（`cat-file --batch` を 1 回）
- `stopped_settings`
  - 事後条件: 同じ起動で読み込み済み（`run.test_digest` が None でない）なら、その値を返して Git を起動しない
  - 副作用: 読み込み済みでなければ Git の起動を 1 回（`test_settings` を通す）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `approved_tests` | 設定を読めない・マージ先の設定が JSON でない | 取得できないコミット・壊れた設定 | `_base_test` | `DriveStopped("precondition")` を送る（今の `approved_suites` と同じ文）。HEAD の壊れた設定は今と同じく違う設定として数える | `precondition` | 状態を書かない。直せば打ち直せる |
| `stopped_settings` | 同上 | 同上 | `test_settings` が送る `DriveStopped` | 注意「止まる時点のラウンドテストの設定を読めないので、開き直したときに回し直す: <理由>」を足し、None を返す | 結果の `warnings`。結果は `max_rounds` のまま | `stopped_test_settings` を書かない記録になり、開き直しは比べられない欠けとして回し直す |

`stopped_settings` が読めないときに止めないのは、(b) の停止の時点で相手役の結果を既にラウンドの記録に入れているためである。`DriveStopped` をそのまま送ると、記録を保存する前に起動が終わり、相手役を起動した結果が残らない。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Approved` | `drive._Run` の欄 `suites`・`env_allow` | `drive.py` の `_Run` を読んだ | 使えない。`_Run` は起動全体の値で、`round_tests` から読めない（`round_tests` は `drive` を読まない）。`test_settings` が `Approved` の値を `_Run` の欄へ入れる |
| `approved_tests` | `approved_suites`、`approved_env_allow`、`_base_test` | `grep -rn 'approved_suites\|approved_env_allow' plugins/ndf` | `_base_test` を使い、2 つの関数を消してこの関数にまとめる |
| `stopped_settings` | `drive_tests.test_settings` | `drive_tests.py` を読んだ | 使う。読み込みと読み込み済みの値の扱いは `test_settings` に任せ、失敗の扱いだけを足す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `approved_tests` | マージ先と HEAD で `test.suites` と `test.env_allow` の両方が違う入力で、採る値はマージ先だけ、`differs` は真。`g.blobs` は 1 回 | 設定が無い・`env_allow` に文字列でない要素がある | マージ先の設定が JSON でないと `DriveStopped` |
| `stopped_settings` | 読み込み済みなら Git を起動しない（決定 1 の (3) の Git の起動の数） | 読み込んでいなければ 1 回 | 読めないと注意を 1 件足して None |

## 判定の順序と記録への書き込み（drive）

満たす決定: 決定 1、決定 2、決定 3、受け入れ条件 1・2・3・4・5・7、不変条件 I1・I2

分け方の理由: 判定の順序を `_exhausted` の 1 つに集める。`_drive_rounds` は、前回の結果を返す 2 つの経路（収束か責了・上限で止まった）を並べるだけにする。記録へ書く 2 つのキーは、記録を作る `_round_record` と、(b) の停止を書く `_judged` に置く。どちらもラウンドと同じ保存で確定させる（設計書の「文脈と制約」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_exhausted` | `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 新設 | `_exhausted(run: _Run, recorded: int) -> Optional[tuple[str, list[Mapping[str, Any]], rd.RoundPlan]]` | 決定 1 の (0)〜(5) がすべてそろえば、止まりの文・止まった区分の記録・`spent_plan` が返した計画を返す。`recorded` は `_plan` が書き換える前の `gate_rejections` |
| `_reserve_stop` | 同上 | 新設 | `_reserve_stop(run: _Run, plan: rd.RoundPlan, pool: str, rows: Sequence[Mapping[str, Any]]) -> str` | 延長枠不足の停止の状態を `run` に入れ、止まりの文を返す。`run.stop` を `("incomplete", <no_reserve_detail の文>)` に、`run.extension` を `fin.extension_record(rd.required_extension(plan), _unread_fix(rows[-1]))` にする。`_no_reserve` と、(c) の停止を返し直す経路の両方が呼ぶ |
| `_no_reserve` | 同上 | 変更 | `_no_reserve(run, plan, first, resumed) -> Outcome`（変えない） | 振る舞いは変えない。停止の状態を入れる部分を `_reserve_stop(run, plan, _run_pool(run), _pooled(run))` に任せる |
| `_keeping` | 同上 | 変更 | `_keeping(run, slot, prep, got, launch) -> Launcher`（変えない） | 判定待ちの記録を書く保存で、`run.data` の `gate_rejections` も写して書く（r6-7 の直し。下の `_plan` の項） |
| `_drive_rounds` | 同上 | 変更 | `_drive_rounds(run, launch, reader_for, sleep, clock)`（同じスプリントの #4754（push の直後に読んだ PR の head が古いとき、GitHub の反映を待って読み直す変更）が、待ちの関数 `sleep` と時計 `clock` を足した後の形。#4754 を先に実装し、この設計では引数を変えない） | `_plan` の前に状態の `gate_rejections` を読み、前回の結果を返す判定（`REUSE`）の後に `_exhausted` を呼ぶ。返れば、相手役を起動せずに `max_rounds` の結果を返す |
| `_plan` | 同上 | 変更 | `_plan(run: _Run) -> rd.RoundPlan`（変えない） | 名前のある区分でも、`--gate-rejections` と状態の記録の大きいほうを状態の `gate_rejections` に入れる（決定 2）。名前のある区分では、ここで保存せず、この起動の最初のラウンドを確定させる保存で一緒に書く |
| `_round_record` | 同上 | 変更 | `_round_record(run, slot, prep) -> dict[str, Any]`（変えない） | 記録に `handed_given` を書く（その時点のまだ決めていない足すべき内容の id と本文） |
| `_judged` | 同上 | 変更 | `_judged(run, slot, record, prep, launch) -> Optional[str]`（変えない） | `PreFix.STOP` のとき、`drive_tests.stopped_settings(run)` が値を返せば `stopped_test_settings` を書く |
| `_summary` | 同上 | 変更 | `_summary(run: _Run, final: str, ran: Sequence[Mapping[str, Any]], reused: bool = False, recheck: bool = False) -> Outcome` | `recheck` が真なら、前回の結果を返すときも最後の head の MVV の根拠を確かめ直す（効果指標の記録は書かない）。確かめ直しは、上限で止まる今の経路と同じ `drive_mvv._check_final_head` を呼ぶ。確かめを終えられなければ要約の `mvv_checked` を偽にし、見つけた誤りは今の経路と同じく次の起動の最初のラウンドの指摘として状態ファイルに残す。返す結果の status と reason は変えない |

- `_exhausted`
  - 事後条件: 次の順に確かめ、外れたところで None を返す
    1. `stopped_rows`（判定の対象か）
    2. `spent_plan`（決定 1 の (1)・(1')）
    3. `stopped_head` と今の HEAD の比較（決定 1 の (2)）
    4. `run.cfg.gate_rejections <= recorded`（決定 1 の (4)）
    5. `handed_known(rows[-1], run.journal.pending(run.cfg.handed)[1])`
    6. `same_conditions(rows[-1], _basis(run, head, run.cfg.may_fill), drive_tests.test_settings(run))`（決定 1 の (3)）。`test_settings` が `DriveStopped` を送ったら、比べられない欠けとして扱う（下の異常系の表）
  - 事後条件: すべて当たれば `(exhausted_detail(plan, <止まった区分>, run.cfg.settings.limits_ignored), rows, plan)` を返す（`plan` は `spent_plan` が返した計画）
  - 事後条件: `Unjudgeable` を受けたか、`same_conditions` が None なら、注意に載せて None を返す
  - 副作用: Git の起動（`rev-parse HEAD` を 1 回。手順 6 まで進めば設定の読み込みを 0 か 1 回）
- `_drive_rounds`
  - 事後条件: `_exhausted` が返したとき、次の 2 つを足し、`_summary(run, fin.MAX_ROUNDS, rows, reused=True, recheck=True)` を返す
    - `run.warnings` に止まりの文
    - `run.process` に「head・条件が変わらず新しい材料も無いので、区分 <名前> の止まった結果を返した」
  - 事後条件: 返された計画で `rd.reserve_short(plan, rows)` が真なら、止まった経路は (c) の延長枠不足である。このときは `_summary` の前に `_reserve_stop(run, plan, <止まった区分>, rows)` を呼び、元の停止と同じ `run.stop`（`incomplete`）と `run.extension`（必要な `limits.extension_rounds` と、最後の修正が読まれたか）を入れ直す。`finish_decide._finish` はこの 2 つから延長枠切れの未完了の項目（結果 JSON の `gaps`）を組み立てるので、結果 JSON の判定・`gaps`・延長枠の記録が元の停止と同じになる
  - 「今の姿」の (c)（ラウンドを足さずに止まる `drive._no_reserve`）には 2 つの場合がある。延長ラウンドが残らない場合（`reserve_short` が真。上の箇条と設計書の表の「(c) の延長枠不足」）と、次の枠が無いだけの場合（`reserve_short` が偽）である。後者は、同じ区分が先に (a) か (b) で止まった後に、その区分をもう一度起動したときにだけ起きる。このため後者は、その区分の最初の停止（(a) か (b)）と同じく `run.stop` を入れずに返し、status も設計書の表の (a)・(b) の行のとおりになる
- `_plan`
  - 副作用: 区分の名前の無い起動では、今と同じく状態ファイルを書く（`gate_rejections` が変わったときだけ）。名前のある区分では、`run.data` の `gate_rejections` を書き換えるだけで保存しない
  - 名前のある区分の回数は、次のどちらか早いほうの保存で確定する。どちらも、新しい区分のラウンドを状態に残す保存である
    - 判定役の起動の直前に判定待ちの記録を書く保存（`_keeping` の `judging`）。この保存はディスクから状態を読み直して書くので、`run.data` の `gate_rejections` も写して書く
    - ラウンドの記録を足した後の `_save`
  - このため、回数を書いたのに新しい区分のラウンドが残らない状態は起きない。保存の前に起動が中断すると、状態の回数は変更要求の前のままである。同じ操作で打ち直すと (4) が「増えた」と判定し、新しい区分で相手役を起動する。判定待ちの記録の保存の後に中断したときは、(0) により判定待ちのラウンドから続く
  - ラウンドを回さずに終わる起動（前回の結果を返す・(c) で止まる）は回数を書かない。次の起動も同じ回数の増加を見て、同じ判定をする
- `_round_record`
  - 事後条件: `handed_given` は、まだ決めていない足すべき内容が無ければ空の並びで書く

`_exhausted` が、Git を起動する決定 1 の (3)（手順 6）を最後にするのは、安い比較で外れる起動（head が変わった・変更要求があった）に設定の読み込みを増やさないためである。`recorded` を `_plan` の前に読むのは、`_plan` が名前のある区分でも `run.data` の `gate_rejections` を書き換えるようになるためである。書き換えた後の値と比べると、変更要求の増加が見えなくなる（決定 2 の「判定は更新の前の記録と比べ」）。

手順 6 でラウンドテストの設定を読めないときに止めず、回し直すのは、開き直しの比較に設定は必要でも、回し直す起動そのものには、ラウンドテストに入るまで設定が必要ないためである。(b) の停止で設定を読めずにハッシュを書かなかった記録は、決定 3 の表のとおり回し直す。ここで `precondition` を送ると、その回し直しにも入れず、相手役を起動する前に止まる。設定が実際に必要になるラウンドテストの前では、今の確かめがそのまま `precondition` で止める。

止まりの文を、結果の停止の理由（`run.stop`）でなく注意に載せるのは、前回の止まった結果と同じ判定（未解決の指摘があれば `incomplete`、無ければ `ok`）を返すためである。`run.stop` に入れると、未解決の指摘が 0 件で `ok` だった上限の停止まで、開き直しで `incomplete` の停止に変わる。ただし、元の停止が (c) の延長枠不足なら、元の結果も `run.stop` 由来の `incomplete` だったので、`_reserve_stop` で同じ `run.stop` と `run.extension` を入れ直す。入れ直さないと、延長枠切れの未完了の項目が結果 JSON の `gaps` から消え、ほかに未完了の項目が無い場合には `ok` と判定される（この節の「欠け」は、記録から値を読めない「比べられない欠け」だけを指し、結果の未完了の項目は `gaps` と書く）。止まりの文は結果の `warnings` と `process` に載るので、受け入れ条件 2 の「結果から分かる」を満たす。

`_summary` に `recheck` を足す理由は次のとおりである。収束の結果を返す経路（`reused=True`）は、「根拠の記述を確かめ終えた head だけを返す」前提で MVV を確かめ直さない。上限で止まった記録はその前提を満たさないことが多い（決定 1 の (3) で外す条件）。確かめ直しは NDF の検査で、相手役を起動しない。効果指標（`experiment.record`）は、相手役を起動しない起動には書かない（今の `reused` と同じ）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_exhausted` | 比べられない欠け | 決定 3 の表の欠け | `rounds_decide.Unjudgeable`・`same_conditions` の None | 注意「上限で止まった区分の記録を比べられないので回し直す: <文>」を足し、None を返す（これまでどおり始まる） | 結果の `warnings` | 状態を書かない。回し直した後は記録が書き直される |
| `_exhausted` | ラウンドテストの設定を読めない | マージ先の設定が JSON でない・取得できないコミット | `test_settings` の `DriveStopped` | 送らずに受け、注意「上限で止まった区分の記録を比べられないので回し直す: <理由>」を足して None を返す（これまでどおり始まる）。設定が実際に必要になる時点（ラウンドテストの前）で、今の前提条件の確かめ（`precondition`）がそのまま働く | 結果の `warnings`。ラウンドテストまで進めば、今と同じ `precondition` | 状態を書かない。直せば打ち直せる |
| `_plan` | 状態ファイルを書けない | ディスク・権限 | `_save` の `OSError` | 今と同じく送る | 今と同じ | 今と同じ |
| `_judged` | (b) の設定を読めない | `stopped_settings` が None | 戻り値 | `stopped_test_settings` を書かずに `max_rounds` で終える | 結果の `warnings` | 開き直しは比べられない欠けとして回し直す |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_drive_rounds` | 計画が `PENDING` | `_exhausted` を呼ばずに判定待ちのラウンドを再開する（決定 1 の (0)。`stopped_rows` も `pending` で None を返す） |
| `_drive_rounds` | 計画が `REUSE` | 今と同じく収束か責了の結果を返す（受け入れ条件 7） |
| `_exhausted` | 止まった区分が無い・次のラウンドがある・`--max-rounds` を上げた | None（これまでどおり始める） |
| `_exhausted` | 止まったときの head と今の HEAD が違う | None（受け入れ条件 4） |
| `_exhausted` | `--gate-rejections` が `recorded` より大きい | None（受け入れ条件 3） |
| `_exhausted` | まだ決めていない足すべき内容が `handed_given` に無い | None（止まったラウンドで修正担当へ渡していない修正依頼（`--findings`）が、この起動で新しく渡された。要求仕様書の「新しい材料」の 2 つ（変更要求・読み手役の修正）とは別に、設計で足した条件である。設計書の決定 1 の (5)） |
| `_exhausted` | 条件かハッシュが違う | None（注意を載せない。受け入れ条件 5） |
| `_exhausted` | 上のどれにも当たらない | 止まりの文と記録を返す（受け入れ条件 1・2） |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ PR の cross-review の起動 | 状態ファイル | 今の状態ファイルのロック（`store`）をそのまま使う | `_exhausted` は状態を書かないので、同じ入力で何度打っても同じ結果を返す。`handed_given` と `stopped_test_settings` はラウンドの記録と同じ `_save` で書くので、保存の直後に止まっても欠けない |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_drive_rounds` | 止まりの文（`exhausted_detail`）と、止まった区分の結果を返した 1 行 | 結果 JSON の `warnings` と `process` | — |
| `_exhausted` | 比べられない欠けの注意 | 結果 JSON の `warnings` | — |
| `_round_record` | まだ決めていない足すべき内容の id と本文 | 状態ファイルのラウンドの記録 `handed_given` | 結果 JSON と PR へは出さない（今の `--findings` の扱いと同じ） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_exhausted` | `_reusable`、`_basis`、`drive_tests.test_settings`、`rd.plan` の `REUSE` の判定 | `drive.py` と `rounds_decide.py` を読んだ | `_basis` と `test_settings` を使う。`_reusable` は収束を前提にした条件を持つので使えず、比較の部分だけを `same_conditions` で共有する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_drive_rounds` | (a)・(b)・(c) で止めた区分 A の後、同じ条件の区分 B の起動で相手役が起動されず、結果が `max_rounds` で、止まりの文が載る（受け入れ条件 1・2）。(c) の延長枠不足で止めた区分 A では、区分 B の結果 JSON の判定（`incomplete`）・`gaps`・延長枠の記録（必要な `limits.extension_rounds` と最後の修正が読まれたか）が、区分 A の停止の結果 JSON と同じ | 判定待ちの記録があると区分 B を再開する。`errored` の記録では区分 B の 1 回目から始まる | 比べられない欠け（決定 3 の表）で注意が載って回し直す |
| `_exhausted` | 同じ `--findings` を渡し直すと前回の停止を返す | 同じ id で本文だけ違う `--findings`・新しい `--findings`・`--gate-rejections` の増加・HEAD の変化・延長枠か `--max-rounds` の引き上げ・テストの設定の変更で None | `handed_given` の無い記録は空とみなし、注意を載せない |
| `_plan` | 名前のある区分でも、最初のラウンドの保存で `gate_rejections` を書く | 次のどれか 1 つでも当たれば書かない（「または」）。(1) 引数 `--gate-rejections` が状態の `gate_rejections` 以下（状態に値が無いときは 0 とみなすので、状態に値が無く引数が 0 のときも書かない）。(2) ラウンドを回さずに終わる起動。書くのは、引数が状態の値より大きく、かつ新しい区分のラウンドを状態に残す起動だけである | 変更要求の後の起動を、相手役の起動の後・判定待ちの記録の保存の前で中断させ、同じ引数で打ち直すと、新しい区分で相手役が起動される（前回の停止を返さない） |
| `_round_record` | まだ決めていない内容の id と本文を書く | 無ければ空の並び | — |
| `_judged` | (b) で `stopped_test_settings` を書き、ほかの経路では書かない | 先にラウンドテストを回した起動は Git を起動しない | 設定を読めないとキーを書かずに `max_rounds` |
| `_summary` | `recheck` で MVV の根拠を確かめ直す | — | — |

## 変更要求の回数の受け渡し（工程の側）

満たす決定: 決定 2、受け入れ条件 3・6、不変条件 I3

分け方の理由: 決定 2。回数は工程の進み（`StepProgress`）が事象から数え、工程の呼び出し（`StageRun`）が区分の引数と一緒に運ぶ。今の `run.py` の `replace` は、区分の名前（`<工程の id>.g<世代>.r<戻し回数>`）を組む値を工程の呼び出しへ運んでいる。世代は承認ゲートの変更要求と工程の開き直しのどちらでも 1 つ上がる数、戻し回数は読み手役が文書を直してレビューへ戻した回数である（元の設計書の「今の姿」）。この経路に変更要求の回数を 1 つ足すだけにし、新しい経路を作らない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `StepProgress._answered` | `plugins/ndf/src/ndf/progress/folding.py` | 変更 | `_answered(self, ev: model.Event, p: dict[str, Any]) -> None`（変えない） | 承認ゲートの変更要求（`REQUEST_CHANGES` で `kind` が `LISTEN`）のとき、世代に加えて `rejections` を 1 つ上げる |
| `StageRun.pool_args` | `plugins/ndf/src/ndf/progress/plan_runs.py` | 変更 | `pool_args(self) -> tuple[str, ...]`（プロパティ。変えない） | 区分の名前があれば `("--round-pool", <区分の名前>, "--gate-rejections", <回数>)` を返す。名前が無ければ空 |
| `is_default_review` | `plugins/ndf/src/ndf/progress/recover.py` | 変更 | `is_default_review(template: str, review: Any) -> bool`（変えない） | 既定の起動の後ろが、空・`--round-pool <名前>`・`--round-pool <名前> --gate-rejections <0 以上の整数>` のどれかなら既定の起動とみなす |

- `StepProgress._answered`
  - 事後条件: `rejections` は変更要求でだけ増え、開き直し（`_reopened`）でも 0 に戻らない（I3）
- `StageRun.pool_args`
  - 事後条件: 回数は 0 のときも渡す。既定のレビューの起動（`pool_values`）と単位の経路（`units_invoke`）の両方が同じプロパティを使うので、どちらにも付く

`is_default_review` が `--gate-rejections` の無い並びも受けるのは、この変更の前に保存された起動の値（`values.json`）を再実行が読むためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `is_default_review` | 回数が整数の文字列でない | 利用者が設定で差し替えた起動 | 文字列の確かめ（`str.isdigit`） | 偽を返す（差し替えた起動として扱う。今の形の違う並びと同じ） | 延長枠切れの続け方の選択肢を出さない（今と同じ） | 状態を書かない |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `StepProgress.rejections` | 欄 | `plugins/ndf/src/ndf/progress/folding.py` | 0 |
| `StageRun.rejections` | 欄 | `plugins/ndf/src/ndf/progress/plan_runs.py` | 0 |
| `REJECTIONS_FLAG` | 定数 | `plugins/ndf/src/ndf/progress/plan_runs.py` | `"--gate-rejections"` |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `StepProgress._answered` | 変更要求で 1 つ上がる | 開き直しで変わらない。待っていない工程への回答（`late`）では上がらない | — |
| `StageRun.pool_args` | 既定のレビューの起動に `--gate-rejections <回数>` が続く（受け入れ条件 3・I3） | 区分の名前が無ければ何も付かない | — |
| `is_default_review` | `--round-pool` と `--gate-rejections` の付いた並びを既定と見分ける（決定 2） | `--round-pool` だけの並びも既定 | 回数が整数でない並び・順序の違う並びは偽 |
