# cross-review: 指摘の重さを 3 つの軸から決め、直す価値のある指摘だけでマージを止めるための詳細設計（#5271）

元の設計書: [design.md](design.md)。この文書は、設計書の構成要素と処理の流れを、ファイルと関数の粒度へ下ろす。決定の中身と理由は設計書にあり、ここでは番号（決定 1〜13・受け入れ条件・不変条件 I1〜I4）で指す。詳細設計で新しく決めたことには理由を添える。パスの起点は `plugins/ndf/src/ndf/`（契約は `plugins/ndf/contracts/`）。

設計書に畳まず別ファイルに書くのは、新設する関数が 20 個を超え、シグネチャを変える既存の関数もあるためである。シグネチャを変える関数は `FindingJournal.enter`・`raised_decide.raised_of`・`verify_decide.select`・`drive_heavy.confirm_heavy`・`leftover.file_issues` などである。

この文書は、次の語を設計書と同じ意味で使う。

| 語 | 意味 |
| --- | --- |
| 相手役・判定役・修正担当 | 指摘を挙げる AI・止める指摘の事実を確かめる読むだけの AI・指摘を直す AI |
| 3 つの軸 | 指摘の `effect`（何が起きるか）・`where`（どこで起きるか）・`defenses`（すでにある防御の数） |
| 対象の種類 | 指摘が指すファイルの種類 `code`・`design`・`procedure`（決定 3） |
| 止める・止めない | 重さが `severities.json` の `blocking` に当たるか（critical・major が止める） |
| 表・表の行 | 重さの表 `contracts/data/review-severity.json` と、その決まりの行（設計書の「処理の流れ」の行 1〜11） |
| 論点 | 後へ回した指摘を寄せる分け方（決定 9） |

## モジュールマップ

```text
contracts/data/review-severity.json *     重さの表（軸の値・対象の種類のパスの形・決まりの行・論点）
contracts/data/review-criteria.json        相手役・判定役・修正担当への指示の文
contracts/limits/cross-review.max-rounds(.design).json   大きさから上限を決める値
contracts/limits/cross-review.topic-index-grace.json *   論点の Issue の検索の反映の猶予
contracts/schemas/limits.schema.json       上限のファイルのキー（step・threshold・above を足す）
contracts/schemas/ndf-settings/review.schema.json   procedure_paths（と threat_scope）
contracts/limits.py                        上限のファイルの読み取り（Policy の欄を足す）
adapters/git.py                            --numstat -z の起動と読み取り
domains/crossreview/
  severity_decide.py *     表の読み込み・対象の種類・重さの決定（純粋）
  raised_decide.py         相手役の 1 件を行の欄にする（重さは severity_decide に任せる）
  journal.py               ジャーナルへ入れる・判定役の回答を当てる（MVV の固定をやめる）
  verify_decide.py         判定役へ渡す指摘・回答の読み取り・軸の値への当て直し
  verify.py / drive_heavy.py   判定役の起動（否定の回答の確かめ・渡す指摘の選び方）
  criteria_decide.py       指示の文の取得・設定の値の検証・旧い重さの関数の削除
  reviewing.py             相手役への指示（返す形・2 ラウンド目以降の確かめ・脅威の範囲）
  fixer.py                 修正担当への指示（脅威の範囲）・修正の範囲 fix_range の記録
  settings.py / cli.py     設定の読み取り・表の読み込み・上限の決め方
  changes.py               変わったファイルと行数・差分の head の側の行
  drive.py                 上限の計算の位置・直しが生んだ止める指摘の数・減らない停止
  drive_ranges.py          前の head からの差分の MergedDiff を返す
  rounds_decide.py / finish_decide.py   減らない停止の判定と終わり方 stalled
  leftover_decide.py / leftover.py / cli_report.py   起票の候補・論点の Issue への寄せ方
  report_decide.py / prior_decide.py    記録のコメントの表・MVV の固定の印の削除
```

依存の向き: `severity_decide` は `contracts`（表の読み込み）と `criteria_decide`（重さの名前と `blocking`、パスと文字列の正規化）だけに依存する。ほかの `crossreview` のモジュールを知らない。パスの正規化 `plain_path`（今は `leftover_decide`）と文字列の正規化 `nonblank_text`（今は `raised_decide`）は、`severity_decide` を呼ぶ側のモジュールにある。そのまま参照すると循環 import になるので、どちらも `criteria_decide` へ移す。`criteria_decide` は `crossreview` のほかのモジュールを import しない最下位のモジュールで、`raised_decide`・`leftover_decide`・`journal`・`changes` はすでに直接か間接に依存している。移した後は元の名前を残さず、呼び手（`raised_decide`・`leftover_decide`・`journal`・`changes`）の import を `criteria_decide` に向ける。`raised_decide`・`journal`・`verify_decide`・`leftover_decide` が `severity_decide` を呼ぶ。`drive` と `cli` は上位で、`severity_decide.Context` を作って下へ渡す。下位から `drive`・`cli` へは依存しない。循環は無い。

分け方の理由: 重さを決める処理は、ジャーナルへ入れるとき（`raised_decide`）と判定役の回答を当てるとき（`journal.apply_checks`）の 2 か所から呼ぶ。決まりを 1 か所に置くため（決定 1・不変条件 I1）、どちらにも置かず新しい `severity_decide.py` にする。`criteria_decide.py`（461 行）は指示の文と設定の検証を持ち、ここへ足すと重さの決まりと文の取得が混ざる。直しが生んだ止める指摘の数え方と減らない停止の判定は、ラウンドの記録だけから決まる純粋な関数なので `rounds_decide.py` に置き、差分のファイルを読むところだけを `drive.py` に置く。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `contracts/data/review-severity.json` | 新設 | 重さの表 | — | — | — |
| `domains/crossreview/severity_decide.py` | 新設 | 表を読んで形を確かめ、1 件の重さを決める | `contracts`・`criteria_decide` | `severity_decide` | `Rule`・`Table`・`Context`・`Axes`・`Decided`・`TableInvalid`・`load_severity_table`・`finding_target_of`・`axes_of`・`decide`・`topic_of`・`rule_of`（すべて新設） |
| `domains/crossreview/raised_decide.py` | 変更 | 相手役の 1 件から行の欄を作る | `severity_decide`・`criteria_decide` | `raised_decide` | `raised_of`・`other_content`・`askable`・`unlower`・`inherit_protect`（変更）・`restore_lowered`・`nonblank_text`（削除。`nonblank_text` は `criteria_decide` へ移す） |
| `domains/crossreview/journal.py` | 変更 | 重さを表の結果で書き、MVV の固定をやめ、判定役の回答で表を引き直す | `severity_decide`・`verify_decide` | `FindingJournal` | `enter`・`apply_checks`・`_raised_again`・`_classify_by_mvv`（変更）・`_classify`・`_keep_heavier`・`_raise_severity`・`_mvv_warnings`（変更）・`_unpin`（削除）・`_axis_warnings`・`_enter_one`（新設） |
| `domains/crossreview/verify_decide.py` | 変更 | 渡す指摘を選び、回答を読み、軸の値へ当て直す | `severity_decide` | `verify_decide` | `Verdict`・`select`・`_verdict`・`_invalid`・`_repeated`・`unlowering`（変更）・`reaxed`（新設）・`lowers`・`_never_lowered`（削除） |
| `domains/crossreview/verify.py` | 変更 | 否定の回答の確かめを新しい回答の欄に合わせる | `verify_decide` | `verify` | `_vet_negative_answers` |
| `domains/crossreview/drive_heavy.py` | 変更 | 止める指摘を判定役へ渡し、表の引き直しの文脈を渡す | `verify_decide`・`journal` | `drive_heavy` | `confirm_heavy` |
| `domains/crossreview/criteria_decide.py` | 変更 | 指示の文の取得と設定の値の検証を足し、旧い重さの関数を消し、パスと文字列の正規化を受け入れる | — | `criteria_decide` | `axes_text`・`recheck_text`・`procedure_paths_of`（新設）・`plain_path`・`nonblank_text`（`leftover_decide`・`raised_decide` から移す。中身は変えない）・`effective_severity`・`_has_impact`・`downgraded`・`heavier_raised`・`RAISED_SEVERITY`（削除）。#5304 が先に入っていなければ `threat_scope_of`・`threat_lines` も新設 |
| `domains/crossreview/reviewing.py` | 変更 | 相手役の返す形と指示を変え、前の head からの差分の `MergedDiff` をラウンドの準備の結果に持つ | `criteria_decide` | `reviewing` | `FINDINGS_SHAPE`・`review_prompt`・`Prepared`（変更）・`write_merged`（新設。書いた本文の `MergedDiff` も返す。`write_diff` は戻り値の `Path` を変えず、`write_merged` を呼んで `Path` だけを返す） |
| `domains/crossreview/fixer.py` | 変更 | 修正担当の指示へ脅威の範囲を入れ、送った修正の範囲を記録する | `criteria_decide` | `fixer` | `_fix_prompt`・`send_fix`・`_record_fixes` |
| `domains/crossreview/settings.py` | 変更 | `procedure_paths`（と `threat_scope`）を読み、大きさから上限を計算する | `criteria_decide`・`contracts.limits` | `settings` | `ReviewSettings`・`RunConfig`・`read_settings`・`_with_defaults`・`default_max_rounds`（変更）・`sized_max_rounds`（新設） |
| `domains/crossreview/cli.py` | 変更 | 表を読み、上限を引数・設定・大きさのどれで決めるかを決める | `severity_decide`・`settings` | `cli` | `_run_config`・`_normal_rounds`・`_or_stop` |
| `adapters/git.py` | 変更 | `--numstat -z` を起動して読む | — | `Git` | `Numstat`・`parse_numstat_z`・`Git.numstat`（すべて新設） |
| `domains/crossreview/changes.py` | 変更 | 一覧と行数を同じ起動から返し、差分の head の側の行を返す | `adapters/git`・`criteria_decide` | `changes` | `Changed`・`changed`（変更）・`added_rows`（新設） |
| `domains/crossreview/drive.py` | 変更 | 上限を数え、直しが生んだ止める指摘を数え、減らない停止を判定する | `rounds_decide`・`changes`・`settings` | `drive` | `_Run`・`_drive_rounds`・`_rounds_from`・`_prepare_round`・`_enter_raised`・`_round`・`_judged`（変更）・`_size_rounds`・`_fix_lines`（新設）・`_wants_tracks`（削除） |
| `domains/crossreview/drive_ranges.py` | 変更 | 前の head からの差分のファイルに書いた本文の `MergedDiff` を返す | `reviewing`・`changes` | `drive_ranges` | `round_diffs`（変更） |
| `domains/crossreview/rounds_decide.py` | 変更 | 修正の範囲の照合・直しが生んだ数・減らない停止 | `finish_decide`・`leftover_decide` | `rounds_decide` | `_ENDED`（変更）・`BY_FIX`・`STALLED_KEY`・`fix_range_usable`・`by_fix_count`・`stalled`・`protect_left`（新設） |
| `domains/crossreview/finish_decide.py` | 変更 | 終わり方 `stalled` を足す | — | `finish_decide` | `STALLED`・`FIX_RANGE`（新設）・`FINALS`・`Review`・`as_review`・`_finish`（変更） |
| `domains/crossreview/leftover_decide.py` | 変更 | 起票の候補の種類と、論点の Issue の照合・本文 | `criteria_decide`・`severity_decide` | `leftover_decide` | `Listed`・`finding_kinds`・`files_issue`・`_entry`・`record_body`（変更）・`topic_mark`・`topic_target`・`matches_topic_creation`・`topic_issue_parts`・`append_body`（新設）・`plain_path`（削除。`criteria_decide` へ移す） |
| `domains/crossreview/leftover.py` | 変更 | 起票のポートに追記と注記の読み取りを足し、論点ごとに寄せる | `leftover_decide`・`filelock` | `leftover`・`GitHubIssues`・`RedmineFiling`・`_Filing` | `Port`・`ISSUE_FIELDS`・`_listed_of`・`_listed_node`・`_ticket_of`・`candidates`・`file_issues`・`_Filing.known`・`_Filing.sort`（変更）・`Port.append`・`Port.notes`・`topic_locks`・`_Filing.place`（新設）・`Port.search`（引数 `open_only` を足す） |
| `domains/crossreview/cli_report.py` | 変更 | 起票へロックの置き場を渡す | `leftover` | `cli_report` | `_file_leftovers` |
| `domains/crossreview/report_decide.py` | 変更 | 記録のコメントの表に表の行を出し、MVV の固定の印を消す | `severity_decide` | `report_decide` | `_finding_rows`・`MARKS`・`FINAL_LABEL`（変更）・`PINNED`・`UNPINNED`（削除） |
| `domains/crossreview/prior_decide.py` | 変更 | 引き継ぐ印から MVV の固定の欄を外す | `report_decide` | `prior_decide` | 引き継ぐ印を組む関数（173〜175 行目の 2 欄を消す） |
| `contracts/limits.py` | 変更 | `Policy` に `step`・`threshold`・`above` を足す | — | `limits` | `Policy` |
| 契約・設定・手順書・用語集 | 変更 | 値と文の本文を 1 か所に置く | — | — | 末尾の「契約・設定・手順書」の節 |

## 重さの表と決め方（`review-severity.json`・`severity_decide.py`）

満たす決定: 決定 1・2・3・7・12、受け入れ条件 1〜6・9〜11・14〜16・26、不変条件 I1・I2

分け方の理由: 表の形の検査（`load_severity_table`）、対象の種類の決定（`finding_target_of`）、軸の値の取り出し（`axes_of`）、行を当てる処理（`decide`）を別の関数にする。判定役の回答を当てるときは、行に保存した対象の種類と、当て直した軸の値で `decide` だけを呼ぶ。対象の種類を取り直すと、同じ指摘でもパスの設定が変わった再開で行の種類が変わるためである（詳細設計で決めた）。表を読む関数と対象の種類を決める関数は、`load_table`・`target_of` と呼ばない。本体の違う同じ名前の関数が `contracts` と `adapters/github_pulls` にあり、`ndf check` の `copy-dup` が同じ名前の組を数えるためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Rule` | `severity_decide.py` | 新設 | `class Rule(NamedTuple): name: str; when: Mapping[str, Any]; severity: str; warn: bool = False; closed: bool = False` | 表の 1 行 |
| `Table` | `severity_decide.py` | 新設 | `class Table(NamedTuple): effects: tuple[str, ...]; wheres: tuple[str, ...]; design_faults: tuple[str, ...]; targets: Mapping[str, tuple[str, ...]]; required: Mapping[str, int]; blocking: Mapping[str, str]; rules: tuple[Rule, ...]; topics: tuple[str, ...]` | 読んで確かめた表 |
| `Context` | `severity_decide.py` | 新設 | `@dataclass(frozen=True) class Context: table: Table; design_pr: bool; procedure_paths: tuple[str, ...] = ()` | 1 回の起動で変わらない、重さを決める材料 |
| `Axes` | `severity_decide.py` | 新設 | `class Axes(NamedTuple): target: str; effect: Optional[str]; where: Optional[str]; defenses: Optional[int]; protect: tuple[str, ...] = (); attacker: str = ""; route: str = ""; repro: str = ""; design_fault: str = ""; filled: tuple[str, ...] = ()` | 表を引く値。知らない値と欠けは `None`。`filled` は、最も重い側の値で補った軸の名前 |
| `Decided` | `severity_decide.py` | 新設 | `class Decided(NamedTuple): severity: str; rule: str; warn: bool; closed: bool` | 決めた重さと当たった行 |
| `TableInvalid` | `severity_decide.py` | 新設 | `class TableInvalid(Exception)` | 表を読めない・形が違う。`ValueError` を継がない（`cli._or_stop` が `invalid` へ変えないため） |
| `load_severity_table` | `severity_decide.py` | 新設 | `load_severity_table() -> Table` | 配布物の表を読み、形を確かめて返す |
| `finding_target_of` | `severity_decide.py` | 新設 | `finding_target_of(ctx: Context, path: Optional[str]) -> str` | 指摘のパスから対象の種類を決める |
| `axes_of` | `severity_decide.py` | 新設 | `axes_of(ctx: Context, item: Mapping[str, Any]) -> Axes` | 相手役の 1 件から表を引く値を取り出す |
| `decide` | `severity_decide.py` | 新設 | `decide(table: Table, axes: Axes) -> Decided` | 表の行を上から当て、最初に当たった行で重さを決める |
| `topic_of` | `severity_decide.py` | 新設 | `topic_of(table: Table, value: object) -> str` | 論点の値。一覧に無い・欠けは `other` |

- `load_severity_table`
  - 事前条件: 無し。`contracts.load_json` で配布物（実行中のパッケージの `contracts/`）から読む。レビューする作業場所のファイルは読まない（決定 12 の読み元）。
  - 事後条件: 次をすべて満たす表だけを返す。行の並びが空でない。行の名前が重ならない。最後の行の `when` が空（どの指摘もどこかの行に当たる）。`when` のキーが下の「分岐の条件と結果」の 9 種類のどれか。`severity` が `severities.json` の名前か `block`。表の `blocking`（止める行の重さ。`severities.json` の `blocking` とは別の値）が、`effect` の `loss`・`wrong` の両方に止める重さの名前を持つ。`required` が `loss` と `*`（ほか）を持つ。`topics` が `other` を含み、値が小文字の英字と `_` だけ（ロックファイルの名前に使う）。
  - 副作用: 配布物のファイルの読み取り。`contracts.cached_reader` で 1 プロセスに 1 回。
- `finding_target_of`
  - 事後条件: パスを `criteria_decide.plain_path` の形にする。`ctx.procedure_paths`、表の `targets["procedure"]`、表の `targets["design"]` の順に gitwildmatch の形で照らし、最初に当たった種類を返す。どれにも当たらない `.md` は `design`、ほかは `code`。パスが無ければ、`ctx.design_pr` なら `design`、ほかは `code`（決定 3）。
- `axes_of`
  - 事後条件: `effect`・`where` は表の集合にある文字列だけを残し、ほかは `None`。`defenses` は `bool` でない 0 以上の `int` だけを残す。`protect` は `criteria_decide.protect_of` の値。`attacker`・`route`・`repro` は前後の空白を除いた文字列。`design_fault` は表の `design_faults` にある値だけ。`target` は `finding_target_of(ctx, item.get("path"))`。`protect` が空でなく、`attacker` と `route` の両方が空でないときだけ、`None` の軸を最も重い側の値（`effect` は `loss`、`where` は `main`、`defenses` は 0）で補い、補った軸の名前を `filled` に入れる（設計書の表の行 1 の例外。受け入れ条件 6）。
- `decide`
  - 事後条件: 当たった行の `severity` が `block` なら `table.blocking[axes.effect]`、ほかは行の値。`warn` は行の値か、`axes.filled` が空でないとき真。`closed` は行の値。純粋な関数で、同じ `Axes` には同じ結果を返す（I2。MVV の欄は `Axes` に無い）。

詳細設計で決めたこと:

- 判定役の当て直しと、ジャーナルへ入れるときの決定を同じ `decide` にする。当て直しに別の関数を書くと、表の行 7（対象が手順書の行）と保護の種類の防御の必要数が、判定の後に効かなくなるためである（決定 5 の理由）。
- 対象の種類を行に `target` として保存し、当て直しではそれを使う。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `load_severity_table` | 表が無い・JSON として読めない・同じキーが 2 つある | 配布物の壊れ | `contracts.load_json` | `TableInvalid` を送る | `cli._run_config` が `precondition` で止める。相手役を起動しない（決定 12） | 何も書かない。配布物を直して再実行 |
| `load_severity_table` | 形が違う（上の事後条件のどれかに反する） | 表の書き誤り | `load_severity_table` | 同上 | 同上 | 同上 |
| `axes_of` | 軸の値が欠けた・知らない値 | 相手役の書き誤り | `axes_of` | 例外にせず `None` にする。`decide` が行 1 で minor・`warn` にする。ただし `attacker`・`route` を書いた保護の種類の指摘は、欠けた軸だけを最も重い側の値で補い、行 2 以降で決めて `warn` にする。判定役へ渡すのは、ほかの指摘と同じく止める重さになったときだけ（防御が必要数に達していれば行 5 の minor で渡さない） | 結果の `warnings` に指摘の番号（ジャーナル） | — |
| `topic_of` | 論点が一覧に無い | 相手役の書き誤り | `topic_of` | `other` にする。注意は出さない（重さに影響しない） | 無し | — |

### 分岐の条件と結果

`when` のキーは次の 9 種類で、1 つの行の中のキーはすべて満たすときに当たる（論理積）。

| `when` のキー | 値 | 当たる条件 |
| --- | --- | --- |
| `axes` | `"invalid"` | `effect`・`where`・`defenses` のどれかが `None` |
| `protect` | 真偽値 | `protect` が空でない（真）・空（偽） |
| `routed` | 真偽値 | `attacker` と `route` の両方が空でない |
| `effect` | 文字列の並び | `effect` が並びのどれか |
| `where` | 文字列の並び | `where` が並びのどれか |
| `target` | 文字列の並び | `target` が並びのどれか |
| `defended` | 真偽値 | `defenses` が `required[effect]`（無ければ `required["*"]`）以上 |
| `defenses_min` | 整数 | `defenses` がその値以上 |
| `evidence` | 真偽値 | `code` なら `repro` が空でない、`design` なら `design_fault` が空でない、`procedure` なら常に真 |

| 関数 | 条件の組み合わせ（表の行。上から当てる） | 結果 |
| --- | --- | --- |
| `decide` | 1 `axes: invalid` | minor・`warn` |
| `decide` | 2 `protect: true`・`routed: false` | nit・`closed` |
| `decide` | 3 `effect: [wording]` | nit |
| `decide` | 4 `protect: true`・`where: [never]` | minor |
| `decide` | 5 `protect: true`・`defended: true` | minor |
| `decide` | 6 `protect: true` | 止める |
| `decide` | 7 `target: [procedure]`・`effect: [wrong, loss]` | 止める |
| `decide` | 8 `where: [rare, never]` | minor |
| `decide` | 9 `defenses_min: 1` | minor |
| `decide` | 10 `evidence: false` | minor |
| `decide` | 11 `{}` | 止める |

- 繰り返しの終わる条件: 最後の行の `when` が空なので、必ずどこかで当たって終わる（`load_severity_table` が確かめる）。
- 計算量の注意: 行は 11 行で、1 件あたり行の数に比例する。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 軸の値の集合 | 設定値 | `review-severity.json` の `effects`・`wheres` | `["loss","wrong","wording"]`・`["main","rare","never"]` |
| 設計書の誤りの種類 | 設定値 | 同じファイルの `design_faults` | `["contradicts","misleads"]` |
| 対象の種類のパスの形 | 設定値 | 同じファイルの `targets` | `procedure`: `**/skills/**/*.md`・`**/agents/*.md`・`**/AGENTS.md`・`**/CLAUDE.md`・`**/contracts/**/*.json`。`design`: `issues/**/*.md` |
| 防御の必要数 | 設定値 | 同じファイルの `required` | `{"loss": 2, "*": 1}` |
| 止める行の重さ | 設定値 | 同じファイルの `blocking` | `{"loss": "critical", "wrong": "major"}` |
| 決まりの行 | 設定値 | 同じファイルの `rules` | 上の表の 11 行。名前は `invalid_axes`・`protect_unrouted`・`wording`・`protect_never`・`protect_defended`・`protect_open`・`procedure`・`not_main`・`defended`・`no_evidence`・`open` |
| 論点の一覧 | 設定値 | 同じファイルの `topics` | `recovery`（再開と中断からの回復）・`rare_env`（稀な環境）・`race`（競合）・`approval_scope`（人の承認の範囲）・`defense`（防御の追加）・`validation`（入力の検証）・`other` |

パスの形の照らし方は、依存に入っている `pathspec`（`domains/release/changes_decide.py` が使う）の gitwildmatch にする。`**/AGENTS.md` は根の `AGENTS.md` にも当たる。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `load_severity_table` | `criteria_decide._table`（`contracts.cached_reader`・`contracts.load_json`） | `grep -n "_table\|cached_reader" domains/crossreview/criteria_decide.py` | 使う。読み方と 1 回だけ読む仕組みを同じにする。形の確かめは表ごとに違うので自前で書く |
| `finding_target_of` | `pathspec.PathSpec`・`domains/release/record_decide.py` の `:(glob)` の照合 | `grep -rn "pathspec\|fnmatch" --include=*.py src` | `pathspec` を使う。`record_decide` の照合は git の pathspec の形で、利用者が書く `procedure_paths` の形（gitignore と同じ `**`）と違う |
| `axes_of` | `raised_decide.nonblank_text`・`leftover_decide.plain_path`・`criteria_decide.protect_of` | 同じファイルの関数の一覧と、各ファイルの import（`raised_decide`・`leftover_decide` は `severity_decide` を呼ぶ側になる） | 使う。`nonblank_text`・`plain_path` は、そのまま参照すると循環 import になるので `criteria_decide` へ移してから使う（モジュールマップの「依存の向き」） |
| `decide` | 規則のエンジン（設計書の LIB1・LIB2） | 設計書の「外部の調査」 | 使わない（決定 1） |
| `topic_of` | 無し | — | 1 行なので新設 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `load_severity_table` | 配布物の表が通る | 最後の行の `when` が空でなければ断る。`topics` に `other` が無ければ断る | 知らない `when` のキー・知らない重さ・重なる行の名前・読めない JSON が `TableInvalid`。作業場所に置いた同名のファイルを読まない（決定 12 の読み元） |
| `finding_target_of` | `issues/9/design.md` が `design`、`plugins/ndf/skills/x/SKILL.md` が `procedure`、`src/a.py` が `code` | 根の `AGENTS.md` が `procedure`。`procedure_paths` の形が既定の形より先に当たる。パスの無い指摘が `design_pr` で分かれる | — |
| `axes_of` | 3 つの値が取り出せる | `defenses` の `true`・`-1`・`1.0` が `None`。`attacker`・`route` を書いた保護の種類の指摘は、欠けた `where` が `main`、`defenses` が 0 になり `filled` に名前が入る。`route` が空なら補わない | 知らない `effect` が `None` |
| `decide` | 設計書の「処理の流れ」の条件が重なる例の 8 行が、表の結果どおり | 防御 1 の `loss` の保護の種類が止める、2 で止めない。`rare` の保護の種類が止める | `effect` の欠けが minor・`warn`。設計書の補い方の表の 4 行が、その行になり `warn` が真 |
| `topic_of` | 一覧の値はそのまま | 空白だけは `other` | 一覧に無い値が `other` |

## 指摘の取り込み（`raised_decide.py`・`journal.py`・`report_decide.py`・`prior_decide.py`）

満たす決定: 決定 2・4・5・12、受け入れ条件 1・6・8・25、不変条件 I1・I2

分け方の理由: 行の欄を作るのは今と同じ `raised_decide.raised_of` に残し、重さだけを `severity_decide` に任せる。MVV の固定（`_classify` の重さの書き換え・`_unpin`・固定の印）は消し、MVV の項目の記録（`mvv`・`judged_mvv`）だけを残す（決定 4）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `raised_of` | `raised_decide.py` | 変更 | `raised_of(item: Mapping[str, Any], ctx: severity_decide.Context) -> dict[str, Any]` | 位置・3 つの軸・対象の種類・表の行・`decided_severity`・`severity`・`impact`・`protect`・`attacker`・`route`・`repro`・`design_fault`・`tracks`・`topic` と、行 2 なら `closed: true` を返す。軸を補った指摘は、補った値と `filled` を残す。相手役の `severity` を読まない |
| `other_content` | `raised_decide.py` | 変更 | `other_content(row, item, ctx, *, line: bool = False) -> bool` | 出し直しが止める重さで内容が違うか（重さの判定を `raised_of(item, ctx)` にする） |
| `askable` | `raised_decide.py` | 変更 | `askable(row, reports, back, ctx) -> bool` | 判定役へ渡す候補にするか。保護の種類を挙げた報告の除外をやめ、内容の違う止める報告の除外だけを残す（決定 5） |
| `unlower` | `raised_decide.py` | 変更 | `unlower(by_key, raised, ctx) -> None`（引数 `items` を外す） | 下げた指摘が内容の違う止める報告で出し直されたときだけ下げた扱いを解き、`decided_severity` へ戻す。保護の種類と MVV の項目では解かない |
| `inherit_protect` | `raised_decide.py` | 変更 | シグネチャは同じ | 前の実行の保護の種類を足すだけにし、下げた扱いを解かない。表を引き直さず、`severity`・`rule`・`closed` を変えない |
| `restore_lowered` | `raised_decide.py` | 削除 | — | 保護の種類を下げない規則が無くなる（決定 5） |
| `FindingJournal.enter` | `journal.py` | 変更 | `enter(round_no, raised, items=(), mvv=None, ctx: Optional[severity_decide.Context] = None) -> frozenset[str]` | 相手役の指摘を `raised_of` で行にする。`ctx` が `None` なら `ValueError`（引数の順を変えずに足すため既定値を置くが、呼び忘れを黙って通さない） |
| `FindingJournal._raised_again` | `journal.py` | 変更 | 引数に `ctx` を足す | 出し直しの `decided_severity` が重ければ、軸の値・`target`・`rule`・`decided_severity` を出し直しのものに置き換える |
| `_raise_severity` | `journal.py` | 変更 | シグネチャは同じ | `raised_severity` と `unpinned_severity` の更新をやめ、`decided_severity` と `severity`（下げていなければ）の重い方を残す |
| `_classify` | `journal.py` | 変更 | シグネチャは同じ | `mvv`・`judged_mvv` だけを書き、重さを変えない（I2） |
| `_unpin` | `journal.py` | 削除 | — | 固定が無くなる |
| `_mvv_warnings` | `journal.py` | 変更 | `_mvv_warnings(round_no, unknown) -> list[str]` | 1 文の無い MVV の指摘の注意を消す（決定 4） |
| `_axis_warnings` | `journal.py` | 新設 | `_axis_warnings(round_no: int, ids: Sequence[str]) -> list[str]` | 行 1 に当たった指摘と、欠けた軸を最も重い側の値で補った指摘（`Decided.warn` が真）の番号の注意（受け入れ条件 6） |
| `_finding_rows` | `report_decide.py` | 変更 | シグネチャは同じ | 重要度の列に表の行の名前（`severity_decide.rule_of` で読む）を添え、下げた指摘は「確認の前は `decided_severity`」を出す（決定 2 の代償） |
| `MARKS`・`PINNED`・`UNPINNED` | `report_decide.py` | 変更・削除 | `MARKS = (MVV, JUDGED)` | 固定の印を引き継がない |
| 引き継ぐ印を組む関数 | `prior_decide.py` | 変更 | シグネチャは同じ | `PINNED`・`UNPINNED` の 2 欄を読まない |

- `raised_of`
  - 事後条件: `severity` と `decided_severity` は `severity_decide.decide` の結果だけから来る（I1）。`by` が NDF の名前の行はこの関数を通らない（NDF の指摘は `ingest_citations` が作る。設計書の「文脈と制約」）。
- `FindingJournal.enter`
  - 事後条件: `Decided.warn` が真の指摘（行 1 に当たったか、軸を補った指摘）の番号を `self.warnings` に `_axis_warnings` で足す。`self.fresh` の選び方（`askable`）は止める重さの行だけを候補にする今の形のまま。

詳細設計で決めたこと:

- `enter` の `ctx` は既定値を持つが、`None` のまま呼ばれたら止める。`enter` を呼ぶのは `drive._enter_raised` だけで、テストが表を渡さずに呼ぶと、重さの無い行ができて I1 を破るためである。
- 出し直しで重い方を残すとき、軸の値も重い報告のものに置き換える。軸の値と重さが別の報告から来ると、判定役の当て直しが別の報告の値で表を引き、重さが報告の順で変わるためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `enter` | `ctx` が `None` | 呼び手の誤り | `enter` の先頭 | `ValueError` を送る | テストで落ちる | — |
| `raised_of` | 3 つの軸の欠け・知らない値 | 相手役の書き誤り | `decide` の行 1 | minor にして続ける | `warnings` に番号 | — |
| 引き継いだ行 | `decided_severity` が無い | 前のバージョンの状態ファイル・PR から引き継いだ行 | 読む側 | 記録された `severity` のまま扱う（設計書の互換） | 無し | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_axis_warnings` | `journal._unknown_items` | `grep -n "def _unknown_items\|def _mvv_warnings" domains/crossreview/journal.py` | 文の組み立て（番号を `・` でつなぐ）を同じにする。注意の主題が違うので関数は分ける |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `raised_of` | 3 つの値の指摘が表の重さになり、行に `effect`・`where`・`defenses`・`target`・`rule`・`decided_severity` が残る（受け入れ条件 25） | 相手役が `severity: critical` だけを返した指摘は minor・`warn`（受け入れ条件 1・I1） | `text` の無い指摘は今と同じく除かれる |
| `enter` | MVV の項目だけが違う 2 件が同じ重さで、`mvv` は行に残る（受け入れ条件 8・I2） | 同じ指摘を軽い・重いの順と重い・軽いの順で出し直しても、重さと軸の値が同じになる | `ctx` の無い呼び出しが `ValueError` |
| `unlower` | 下げた指摘が内容の違う止める報告で出し直されると `decided_severity` に戻る | 保護の種類だけを足した出し直しでは解かない | — |
| `_finding_rows` | 重要度の列に表の行の名前が出る | 下げた行に「確認の前は」と `decided_severity` が出る | — |

## 判定役の確認（`verify_decide.py`・`verify.py`・`drive_heavy.py`・`journal.apply_checks`）

満たす決定: 決定 5・12、受け入れ条件 7・11・15、非機能の条件（判定役の起動は 1 ラウンドに 1 回まで）

分け方の理由: 回答の読み取りと検証は今と同じ `verify_decide` に置き、回答を軸の値へ当て直す処理（`reaxed`）も同じファイルの純粋な関数にする。表を引き直すのは行を書き換える `journal.apply_checks` で、`severity_decide.decide` を呼ぶ。MVV と保護の種類を「下げない指摘」とする規則（`_never_lowered`・`lowers`）は消す。すべての止める指摘が判定役の回答で下がりうるので、`select` の `use_tracks` と、それを決める `drive._wants_tracks` も不要になる。`use_tracks` は、下がらない指摘だけのときに判定役を起動するかの切り替えである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Verdict` | `verify_decide.py` | 変更 | `class Verdict(NamedTuple): id: str; main_flow: Optional[bool] = None; no_defense: Optional[bool] = None; defense_at: tuple[str, ...] = (); route_holds: Optional[bool] = None; causes: Optional[bool] = None; reason: str = ""; tracks: tuple[str, ...] = (); attacker: str = ""; route: str = ""; found: Optional[Mapping[str, Any]] = None; unknown: bool = False; invalid: bool = False` | 指摘 1 件への回答。`holds`・`condition`・`path`・`result` は消す |
| `select` | `verify_decide.py` | 変更 | `select(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]`（`use_tracks` を外す） | NDF の指摘を除いた止める指摘を返す。手順書の行 7 の指摘も渡す |
| `_SHOWN` | `verify_decide.py` | 変更 | 定数 | 一覧に `effect`・`where`・`defenses`・`target`・`rule`・`protect`・`attacker`・`route` を載せ、`severity` を外す。`attacker`・`route` は、`route_holds` で確かめる道筋として行に保存した値をそのまま載せる |
| `read` | `verify_decide.py` | 変更 | `read(found, ids, procedure: Collection[str] = frozenset(), protect: Collection[str] = frozenset()) -> Answers` | `procedure` は手順書の行 7（`rule` が `procedure`）に当たった指摘の番号、`protect` は保護の種類の指摘（行の `protect` が空でない）の番号。`confirm_heavy` が渡した行から作る |
| `_verdict` | `verify_decide.py` | 変更 | `_verdict(fid: str, item: Mapping[str, Any], procedure: bool, protect: bool) -> Optional[Verdict]` | 指摘の行を確かめてから、新しい欄の回答を検証する |
| `_invalid`・`_repeated` | `verify_decide.py` | 変更 | シグネチャは同じ | 不正な回答と重なる回答から、指摘の種類だけを残す（今の役割のまま、欄の名前を合わせる） |
| `unlowering` | `verify_decide.py` | 変更 | シグネチャは同じ | 否定の回答を採れない起動で、設計書の「回答の欄を問う条件と採る条件」の表の 4 つの欄の `False` を `None` にする |
| `reaxed` | `verify_decide.py` | 新設 | `reaxed(row: Mapping[str, Any], verdict: Verdict, protect: Sequence[str]) -> severity_decide.Axes` | 回答で確かめた事実を、行に保存した軸の値へ当て直す |
| `lowers`・`_never_lowered` | `verify_decide.py` | 削除 | — | 下げてよいかは引き直した表が決める |
| `_vet_negative_answers` | `verify.py` | 変更 | シグネチャは同じ | 判定役が資料のほかのファイルの読み取りを拒否されたときは、否定の回答（設計書の「回答の欄を問う条件と採る条件」の表の 4 つの欄のどれかが `False`）を採らない。欄の一覧は `unlowering` と同じ定数から得る |
| `confirm_heavy` | `drive_heavy.py` | 変更 | `confirm_heavy(run, round_no, diff, launch, ctx: severity_decide.Context, filled=None) -> Checked`（`use_tracks` を外し `ctx` を足す） | 新しく出たか戻った止める指摘を判定役へ渡し、回答を `apply_checks` へ当てる |
| `FindingJournal.apply_checks` | `journal.py` | 変更 | `apply_checks(asked, verdicts, ctx: severity_decide.Context) -> Checked` | 有効な回答で表を引き直して行の重さにし、`check` に回答・`tracks`・`rule`・`lowered` を残す |
| `rule_of` | `severity_decide.py` | 新設 | `rule_of(row: Mapping[str, Any]) -> str` | 今の表の行の名前を返す。`check.rule` があればそれを、無ければ行の `rule` を返す。`journal`・`report_decide._finding_rows`・`leftover_decide.files_issue` はこれを通して読む。`journal` は `leftover_decide`・`report_decide` を import しているので、`journal` に置くと依存の輪ができる |
| `Checked` | `journal.py` | 変更 | 欄 `fresh: frozenset[str] = frozenset()`・`returned: frozenset[str] = frozenset()` を足す | このラウンドで新しく出た指摘と戻った指摘のうち、判定役の確認の後も止める重さのまま残った行の id。前からある軽い指摘が `found` とまとまって初めて止める重さになったときは、その行の id も `fresh` に入れる。`apply_checks` が、`enter` と `found` の取り込みで新しく出たか戻った行の集計（`_Entry.arrived`）・初めて止める重さになった行の集計（`_Entry.stopped`）・`self.returned` から作る |
| `_enter_raised` | `drive.py` | 変更 | シグネチャは同じ | `confirm_heavy` の `Checked`（`fresh`・`returned` を含む）を返す。`_round` は、直しが生んだ止める指摘を、この 2 つの欄だけから数える |

- `_verdict`
  - 事前条件: 設計書の「回答の欄を問う条件と採る条件」の表に従う。`procedure` が偽（指摘が行 7 に当たっていない）なら `causes` の欄を、`protect` が偽（保護の種類の指摘でない）なら `route_holds` の欄を、検証の前に捨てて無かったものとして扱う。どちらも問う指摘が限られるので、ほかの指摘に適用外の欄が混ざっても、同じ回答の `main_flow`・`no_defense`・`defense_at` は捨てない。
  - 事後条件: 次のどれかに当たる回答は不正（`None`）。`main_flow`・`no_defense`・`route_holds`・`causes` のどれかが真偽値でも `null` でもない。どれかが `False` なのに `reason` が空。`no_defense` が `False` なのに `defense_at` が空か、`<パス>:<行>` の形の文字列の配列でない（パスは空でなく、行は 1 以上の整数）。`tracks` が配列でない（`False` の回答があるとき。今と同じ）。`attacker`・`route` は文字列でなければ空として読む。`found` は `procedure` が真の指摘への回答でだけ読む。オブジェクトで、`text` が空でない文字列のときだけ採り、ほかは `None` として読む（相手役の指摘の受信時の検査と同じ）。`found` の形の誤りでは、同じ回答のほかの欄を捨てない。
- `reaxed`
  - 事後条件: `main_flow` が `False` なら `where` を `rare`、`route_holds` が `False` なら `where` を `never`（`main_flow` より優先する）、`no_defense` が `False` なら `defenses` を `defense_at` の異なる位置の数にする。位置は、パスを `criteria_decide.plain_path` で正規化し、行を整数にした組で比べる。作業場所の下の絶対パスは、`read` が作業場所からの相対パスにそろえてから渡す。`./a.py:10` と `a.py:10` のように同じ位置を別の書き方で挙げた回答は 1 つと数える。次の 3 つがそろえば、その種類を `protect` に、2 つを `attacker`・`route` にする。行の `protect` が空である。回答の `tracks` に `protect` の種類がある。`attacker` と `route` が両方空でない。ほかの値は行の保存した値のまま（`target` も行の値）。`found` は読まない。
- `apply_checks`
  - 事後条件: 有効な回答（`invalid` でない）の指摘について、`reaxed` の値で `decide` を引き直す。行 7（`rule` が `procedure`）に当たった指摘で `causes` が `False` なら、引き直さず minor にし、`check.rule` を `procedure_unfounded` にする。このときは `reaxed` を呼ばず、元の行へ保護の種類を足さない。`check.tracks` は空にする（同じ回答の `tracks`・`attacker`・`route` は元の行に使わない）。回答に `found` があれば、`causes` の値（読み取りの拒否で `None` にされた場合を含む）によらず、`enter` と同じ照合（`_body_key`）で入れる。`enter` の 1 件ずつの入れ方は private な `_enter_one` に切り出し、`enter` と `apply_checks` の両方から呼ぶ。ラウンドの番号は、同じラウンドの `enter` が残した `self._round` を使う。同じ本文の行があればその行への出し直しとして重い方を残し、無いときだけ `<元の id>.found` の番号で新しい行を作る。元の行の欄は `found` で変えない。新しい行は同じラウンドで判定役へ送り直さない（判定役の起動は 1 ラウンドに 1 回）。`found` で新しく出たか戻った行と、`found` をまとめて初めて止める重さになった行には目印（`found_unasked`）を付ける。前からある行に付けるときは、判定役が前の報告の内容を確かめて下げないよう、行の `impact`・`path`・`line`・`section` も `found` の値に置き換える。同じ本文で内容か道筋の違う止める重さの `found` が 1 つの行に 2 件以上まとまったときは、片方への否定で行全体を下げないよう目印を外し、判定役へ渡さずに止める重さのまま残す。次の `enter` が、未解決のまま残る行を、相手役が出し直さなくても候補 `fresh` に 1 度だけ入れる。`found` の新しい行の重さが止める重さなら、相手役の新しい指摘と同じく `Checked.fresh` に入れる。`found` をまとめて初めて止める重さになった前からある行も、このラウンドで初めて収束を止めるので、`Checked.fresh` に入れる。どちらの行も、`by_fix_count` が `path`・`line` で直しが生んだ指摘かを判定する（設計書の「判定役の回答」の `found` の欄と、期待値の表の手順書の 3 行目）。行 7 以外の指摘の `causes` は、`_verdict` が検証の前に捨てている。引き直しが行 2（`protect_unrouted`）に当たったら、`protect` を空にした値で引き直した結果を使う。行 2 に当たるのは、前の実行から `inherit_protect` で保護の種類だけを引き継ぎ、保存済みの `attacker`・`route` が空の行である。引き直しは行の `closed` を変えない。`closed` を決めるのは、相手役の指摘を入れるときの `raised_of` だけである。表を引き直したら、止める重さのままでも、行の `severity` を引き直した重さにする（`decided_severity` は変えない）。止めない重さなら `lowered` を真にする。引き直しで当たった表の行の名前は `check.rule` だけに置き、行の `rule` は書き換えない（設計書の「状態ファイルの指摘の行」。同じ事実を 2 か所に持たない）。`reaxed` が保護の種類を足したときだけ、行の `protect`・`attacker`・`route` を書き換える（major から critical へ上がることもある）。回答の `tracks` は、`causes: false` を採った行 7 の指摘（上のとおり空にする）を除き、`check.tracks` に残す（起票の判定に使う）。4 つの真偽の欄がすべて `null` の回答は重さを変えない。ただし、`reaxed` が保護の種類を足したときは表を引き直す（設計書の「判定役の回答」の期待値の表の最後の行）。

詳細設計で決めたこと:

- 引き直しで行 2 に当たった行は閉じない。保護の種類を除いて重さを決め、止めない重さなら `lowered` を真にして未解決のまま後へ回す。保護の種類は行の `protect` と `check.tracks` に残るので、`files_issue` が真になり起票の候補に入る。引き直しで閉じると、判定役の回答で事実を確かめた指摘が、引き継ぎで道筋の欄が空だったというだけで、記録上は閉じて起票もされない。止める重さのまま残せば、保護の種類の指摘として扱う根拠（被害を起こすものと道筋）が無いのに修正担当へ渡る。どちらも避けるため、保護の種類でない指摘と同じ決まりで重さを決める。
- `defense_at` は位置（`<パス>:<行>`）で書かせ、同じ位置を 1 つと数える。受け入れ条件 15 の「独立した防御」を機械で数えるためである。同じ防御を別の位置で 2 回挙げた回答（同じ検査の定義と呼び出しなど）は機械では見分けられない。判定役への指示で「独立した防御ごとに、その検査が実行される位置を 1 つ書く」と求め、残りは判定役の判断に任せる。
- 判定役へは、保護の種類の指摘も含め、止める指摘をすべて渡す（NDF が機械で作った指摘だけを除く）。保護の種類を除く案と比べて決めた。
  - 全件に問う案で増える費用: 増えるのは、新しい止める指摘が保護の種類だけのラウンドの起動（0 回から 1 回）である。手元に残る cross-review の記録（PR 271 本、2026-12-12 に集計）では、止める指摘が出た 1,943 ラウンドのうち 185（約 10%）が当たる。判定役の起動 1 回は、中央値で 0.64 ドル・66 秒（1,575 回）である。ならすと、止める指摘が出たラウンド 1 回あたり約 0.06 ドル・6 秒の増加になる。ほかの指摘もあるラウンドでは、同じ 1 回の起動に入るので起動の回数は増えない。
  - 全件に問う案で追加で下げられる指摘: 独立した防御が必要数ある指摘と、道筋が成り立たない指摘（`route_holds: false`）である。保護の種類を除く案では、受け入れ条件が minor と定めるこの 2 つを下げられない。判定役が誤った指摘を下げ、そのラウンドでほかに修正が必要な指摘が残らなければ、修正担当の起動を省ける。修正担当へは複数の指摘をまとめて渡すので、省ける起動の回数は下げた指摘の件数とは一致しない。省ける起動の回数は未計測である。
  - 保護の種類の指摘は表で最も重く扱われ、誤った指摘が止め続ける費用も大きい。下げられる件数はまだ測れていないが、起動は 1 ラウンドに 1 回までのまま（要求の非機能の条件）なので、全件に問う。
- 判定役が足した保護の種類は、`attacker` と `route` がそろうときだけ行の `protect` に足す。今は回答の `tracks` の保護の種類を無条件に足している。そうすると行 2（被害を起こすものか道筋が空）に当たって nit で閉じ、根拠の無いまま指摘が消えるためである（設計書の判定役の回答の `attacker`・`route` の行）。`check.tracks` には残すので、起票と減らない停止の例外の判定には使われる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_verdict` | 回答の形が違う（上の事後条件） | 判定役の書き誤り | `_verdict` | その 1 件を採らない。種類だけを `_invalid` で残す | `warnings` に「判定役の有効な回答が無いので下げない」と番号（今と同じ） | — |
| `read` | 回答を読めない | 出力の壊れ | `read` | どの指摘も下げない | `warnings`（今と同じ） | — |
| `_vet_negative_answers` | 否定の回答の根拠を確かめられない | 読み取りの拒否 | `verify.py` | `unlowering` で否定を `None` にする | `warnings`（今と同じ） | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `reaxed` | `verify_decide.lowers`・`journal.apply_checks` の下げる処理 | `sed -n 197,202p domains/crossreview/verify_decide.py`・`sed -n 513,535p domains/crossreview/journal.py` | 使えない。今は一律に minor へ下げるだけで、軸の値へ戻す処理が無い。置き換える |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `apply_checks` | 設計書の「判定役の回答」の期待値の表の 12 行が、その結果になる（設計書のテスト設計の 7 の (a)〜(g)）。`causes: false` と `found` が同じ回答にある手順書の指摘は minor になり（同じ回答に `tracks` の保護の種類と `attacker`・`route` があっても元の行の `protect`・`severity` は変わらず、`check.tracks` は空）、`<元の id>.found` の新しい行が `found` の値だけで表を引く（`loss`・`main`・防御 0 なら行 6 で critical、防御 2 なら行 5 で minor）。読み取りの拒否で `causes` が `None` でも新しい行は作られる。`found` と同じ本文の指摘を同じラウンドに相手役が出していれば、新しい行を作らずその行にまとまる。修正担当のコミットが変えた行を指す止める重さの `found` の行は `Checked.fresh` に入る。保護の種類を足した行は、重さが同じでも `check.rule` が行 6 の名前になり、行の `rule` は変わらない | 4 つの真偽の欄がすべて `null` で、保護の種類を足さない回答で重さが変わらない。`inherit_protect` で保護の種類だけを引き継いだ `attacker`・`route` の空の行は、引き直しで閉じず、保護の種類を除いた重さになり起票の候補に入る | `attacker`・`route` の片方が空の判定役の保護の種類で、行 2 に当たらない |
| `_verdict` | `no_defense: false` と防御 1 件の回答が通る。行 7 の指摘への `found` が通り、行 7 以外の指摘への `found` は捨てられる。`text` の無い `found` は `None` になり、同じ回答のほかの欄は通る。保護の種類でない指摘への `route_holds: false` は捨てられ、ほかの欄は通る。`reason` の無い `route_holds: false` は不正。行 7 以外の指摘への、`reason` の無い `causes: false` を含む回答も、`no_defense`・`defense_at` が有効なら通り、`causes` は `None` になる | `defense_at` が空の配列・文字列・空の文字列を含む配列・`<パス>:<行>` の形でない要素を含む配列なら不正 | `main_flow` が文字列なら不正 |
| `rule_of` | `check.rule` がある行はそれを、無い行は行の `rule` を返す | `check` はあるが `rule` が無い行は行の `rule` | — |
| `reaxed` | 異なる 2 つの位置で `defenses` が 2。`found` は当て直しに使わない。保護の種類の指摘への `route_holds: false` で `where` が `never` | 同じ位置を 2 回、`./a.py:10` と `a.py:10` で挙げた回答は 1。`main_flow: false` と `route_holds: false` の両方で `never` | — |
| `select` | NDF の指摘を除いた止める指摘をすべて返す | 手順書の行 7 の指摘が入る | — |
| `confirm_heavy` | 判定役の起動が 1 ラウンドに 1 回 | 止める指摘が無ければ起動しない | — |

## 相手役と修正担当への指示（`review-criteria.json`・`criteria_decide.py`・`reviewing.py`・`fixer.py`）

満たす決定: 決定 2・3・5・6・7・8、受け入れ条件 1・12・17・18

分け方の理由: 文の本文は `review-criteria.json` に置き、取得は既存の `fixer_tests_by_run()` と同じ形（表のキーを引く 1 行の関数）にする。脅威の範囲は #5304 の形に合わせる（決定 6）。#5304 の `fix_brief.threat_lines` と `criteria_decide.threat_scope_of`・`settings.read_settings` の読み取りが、先に `main` に入っていることがある。そのときはそれを使い、ここに書く `criteria_decide.threat_scope_of`・`threat_lines` は作らない。入っていなければ、同じ名前・同じシグネチャ・同じ見出しで `criteria_decide.py` に足し、後に入る側が 1 か所へ寄せる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `axes_text` | `criteria_decide.py` | 新設 | `axes_text(topics: Sequence[str]) -> str` | 3 つの軸・攻撃者と道筋・再現・設計書の誤りの種類・`tracks`・論点の書き方の文（論点の一覧を埋める） |
| `recheck_text` | `criteria_decide.py` | 新設 | `recheck_text() -> str` | 2 ラウンド目以降の先頭に置く 2 つの確かめ（前の指摘が直ったか・直しが主な流れを壊していないか）と、新しい指摘は止める行に当たるものだけを書く文 |
| `procedure_paths_of` | `criteria_decide.py` | 新設 | `procedure_paths_of(raw: Mapping[str, Any], where: str) -> tuple[str, ...]` | `procedure_paths` を検証して返す。無ければ空 |
| `threat_scope_of`・`threat_lines` | `criteria_decide.py` | 新設（#5304 が無いときだけ） | `threat_scope_of(raw, where) -> str`・`threat_lines(threat: str) -> list[str]` | #5304 の詳細設計の同名の関数と同じ |
| `effective_severity`・`_has_impact`・`downgraded`・`heavier_raised`・`RAISED_SEVERITY` | `criteria_decide.py` | 削除 | — | 重さを相手役の値と 1 文から決める規則が無くなる |
| `FINDINGS_SHAPE` | `reviewing.py` | 変更 | 定数 | 返す形から `severity` を外し、`effect`・`where`・`defenses`・`attacker`・`route`・`repro`・`design_fault`・`tracks`・`topic` を足す |
| `review_prompt` | `reviewing.py` | 変更 | シグネチャは同じ | 2 ラウンド目以降（`round_no > 1`）だけ `recheck_text()` を先頭の 2 行の直後に置く。`axes_text` と脅威の範囲の行を足す |
| `_fix_prompt` | `fixer.py` | 変更 | シグネチャは同じ | 脅威の範囲の行（`threat_lines`）を足す。軸を補った（行の `filled` が空でない）指摘には、補った軸の名前と判定役の理由を「確かめられていない事実」として載せる。被害の有無を確かめられず直す根拠が無ければ、区分 `needs_user` で見送り、その事実と根拠を理由に書くよう求める（設計書の行 1 の例外の段落。Value 1）。判定役の `found` から作った行は、ほかの行と同じく自分の `text`・`impact` を載せる（特別な扱いは無い） |

- `procedure_paths_of`
  - 事後条件: キーが無ければ空。空でない文字列の並びなら、前後の空白を除いた値の並び。ほかの形（文字列 1 つ・空の文字列を含む・並びでない）は `ReviewDeclInvalid`（決定 3）。

詳細設計で決めたこと: 2 ラウンド目以降の判定はラウンドの番号だけで決め、区分（`pool`）は見ない。区分が変わって 1 ラウンド目から数え直す打ち直しでも、前の指摘の確かめは必要なためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `axes_text`・`recheck_text` | 表のキーが無い | 契約ファイルの壊れ | 取得関数 | `KeyError` をそのまま送る | テストで落ちる | 契約を直して再実行 |
| `procedure_paths_of` | 値の形が違う | 設定の書き誤り | `settings.read_settings` | `ReviewDeclInvalid`（今の設定の不正と同じ） | `invalid`（終了コード 2） | 設定を直して再実行 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `axes_text`・`recheck_text` | `fixer_tests_by_run`・`fixer_self_review`（同じファイル） | `grep -n "^def fixer_" domains/crossreview/criteria_decide.py` | 同じ形（表のキーを引く 1 行）で書く |
| `procedure_paths_of` | `focus_of`（同じファイル。空でない文字列の並びを検証する） | `sed -n 181,194p domains/crossreview/criteria_decide.py` | 検証の書き方を写す。`focus` は版ごとの必須の条件を持ち、`procedure_paths` は持たないので共通化しない |
| `threat_scope_of`・`threat_lines` | #5304 の詳細設計の同名の関数（ [../5304/design-detail.md](../5304/design-detail.md) ） | `git grep -n threat_scope -- '*.py'`（2026-12-11 の `main` で 0 件） | #5304 が先に入れば使い、ここでは作らない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `review_prompt` | 返す形に 3 つの軸があり `severity` が無い（受け入れ条件 1）。`threat_scope` があれば「脅威の範囲」の見出しが入る（受け入れ条件 12） | 1 ラウンド目に確かめの文が無く、2 ラウンド目にある（受け入れ条件 17） | — |
| `_fix_prompt` | `threat_scope` があれば「脅威の範囲」の見出しが入る。止めない重さの指摘が載らない（受け入れ条件 18・I3）。軸を補った指摘に、補った軸と判定役の理由が「確かめられていない事実」として載る（受け入れ条件 6）。`found` から作った行には、`found` の `text`・`impact` が載る | `threat_scope` が空なら見出しが出ない | — |
| `procedure_paths_of` | 並びが返る | キーが無ければ空 | 文字列 1 つ・空の文字列が `ReviewDeclInvalid` |

## 設定・表の読み込み・上限（`settings.py`・`cli.py`・`git.py`・`changes.py`・`drive.py`・上限のファイル）

満たす決定: 決定 3・6・10・12、受け入れ条件 11・12・21・22・24

分け方の理由: 信頼できる置き方の判定は、今の `limits`・`fixer_sessions` と同じ `settings.read_settings` に置く（決定 6）。上限の計算は、値の読み方（上限のファイル）と同じ `settings.py` に純粋な関数で置く。`--numstat -z` の読み取りは Git の出力の形の知識なので `adapters/git.py` に置き、`changes.changed` が一覧と行数を同じ起動から返す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ReviewSettings` | `settings.py` | 変更 | 欄 `procedure_paths: tuple[str, ...] = ()`・`procedure_ignored: bool = False` を足す（#5304 が無ければ `threat_scope: str = ""`・`threat_ignored: bool = False` も） | 読んだ値と、読まなかったことの印 |
| `read_settings` | `settings.py` | 変更 | シグネチャは同じ | `procedure_paths`（と `threat_scope`）を、信頼できる置き方のときだけ読む |
| `_with_defaults` | `settings.py` | 変更 | シグネチャは同じ | `design_rounds`・`code_rounds` を既定で埋めない（書かれていなければ `None` のまま）。延長・秒・費用は今のまま埋める |
| `default_max_rounds` | `settings.py` | 変更 | シグネチャは同じ | 上限のファイルの頭打ち（`count`）を返す。`RunConfig` の既定値と、大きさを数える前の仮の値に使う |
| `sized_max_rounds` | `settings.py` | 新設 | `sized_max_rounds(stats: Sequence[git.Numstat], every_section: bool) -> int` | PR の大きさから上限を計算する |
| `RunConfig` | `settings.py` | 変更 | 欄 `sized_rounds: bool = False`・`severity: Optional[severity_decide.Context] = None` を足す | 上限を大きさから決める起動か、重さを決める材料 |
| `_normal_rounds` | `cli.py` | 変更 | `_normal_rounds(given: ReviewSettings, every_section: bool) -> Optional[int]` | 設定に書いた上限。無ければ `None` |
| `_run_config` | `cli.py` | 変更 | シグネチャは同じ | 上限を引数・設定の順で決め、どちらも無ければ `sized_rounds` を真にし `max_rounds` を仮の値にする。`severity_decide.load_severity_table()` を呼んで `severity` を詰める |
| `_or_stop` | `cli.py` | 変更 | シグネチャは同じ | `severity_decide.TableInvalid` を `precondition` で止める |
| `Numstat` | `adapters/git.py` | 新設 | `class Numstat(NamedTuple): path: str; added: int; deleted: int` | 1 ファイルの行数（バイナリは 0） |
| `parse_numstat_z` | `adapters/git.py` | 新設 | `parse_numstat_z(raw: str) -> list[Numstat]` | `--numstat -z` の出力を読む |
| `Git.numstat` | `adapters/git.py` | 新設 | `numstat(self, base: str, head: str) -> list[Numstat]` | `git diff --numstat -z --end-of-options <base>...<head>` を 1 回起動する（`changed_files` と同じ引数の順） |
| `Changed` | `changes.py` | 変更 | 欄 `numstat: tuple[git.Numstat, ...] = ()` を足す | 行数を数えた起動だけが持つ |
| `changed` | `changes.py` | 変更 | `changed(g, base, root, sized: bool = False) -> Changed` | `sized` なら `g.numstat` の 1 回の起動から一覧と行数を、ほかは今の `changed_files` から一覧を返す |
| `_Run` | `drive.py` | 変更 | 欄 `first_changed: Optional[changes.Changed] = None` を足す | 上限を数えた起動の結果を、最初のラウンドの準備へ渡す |
| `_size_rounds` | `drive.py` | 新設 | `_size_rounds(run: _Run) -> None` | `run.cfg.sized_rounds` のときだけ、`changes.changed(..., sized=True)` を 1 回呼んで上限を決め、`run.cfg` の `max_rounds` を置き換え、結果を `first_changed` に置く |
| `_drive_rounds` | `drive.py` | 変更 | シグネチャは同じ | `run.plan = _plan(run)` の直前に `_size_rounds(run)` を呼ぶ |
| `_rounds_from` | `drive.py` | 変更 | シグネチャは同じ | 止まったラウンドテストを再開した（HEAD が変わりうる）ときは `first_changed` を捨てる。上限（`run.cfg.max_rounds`）と計画（`run.plan`）は数え直さない |
| `_prepare_round` | `drive.py` | 変更 | シグネチャは同じ | `first_changed` があればそれを使って捨て、無ければ今の `changes.changed` を呼ぶ |

- `read_settings`（変える前は `procedure_paths` を読まない）
  - 事後条件: `.ndf` か `review.json` がシンボリックリンクのときと、たどった先の実体が `worktree` の中にあるときは、`procedure_paths` を読まない。値も形も検証せず、`procedure_ignored` を真にして空を返す。そうでなければ `procedure_paths_of` の値を返す（決定 3 の読み方。`threat_scope` と同じ条件）。
- `sized_max_rounds`
  - 事後条件: 設計の PR（`every_section`）は、パスが `issues/**/*.md` に当たる行の `added + deleted` の和で決める。和が `threshold` 以下なら `start`、超えれば `above` にし、どちらも `count` で頭打ちにする。ほかの PR は、`added` の和を `n` として `min(count, start + ceil(n / step))` を返す。値は `cross-review.max-rounds.design`・`cross-review.max-rounds` の上限のファイルから読む。
- `parse_numstat_z`
  - 事後条件: 1 レコードは `<追加>\t<削除>\t<パス>\0`。パスの欄が空なら、続く 2 つの NUL 区切りの欄を旧パスと新パスとし、新パスだけを返す。`-` は 0 と読む。決定 10 の偽の出力例から `bin`・`issues/9/design.md`・`plain.md` と追加 2 を返す。
- `Git.numstat`
  - 事後条件: 範囲は `END_OF_OPTIONS`（`--end-of-options`）の後ろに置き、`--` の後ろには置かない。`--` の後ろはパスとして読まれ、範囲を渡しても出力が空になる（この作業ツリーで `git diff --numstat -z -- HEAD~1...HEAD` は 0 バイト、`git diff --numstat -z --end-of-options HEAD~1...HEAD` は 87 バイトだった）。
- `_size_rounds`
  - 事後条件: `run.cfg.sized_rounds` が偽なら何もしない（Git を起動しない）。真なら `run.cfg = replace(run.cfg, max_rounds=sized_max_rounds(...))`。
  - 副作用: `git diff --numstat -z` の 1 回の起動。

詳細設計で決めたこと:

- 大きさを数える位置は、設計書の「最初のラウンドの準備」ではなく、その手前の計画（`_plan`）の直前にする。計画の通常ラウンドの数（`RoundPlan.normal`）は、最初のラウンドを始める前に必要なためである。この数は、最初のラウンドを最後のラウンドとするか（`Slot.last`）と、上限で止まった区分の結果を返すか（`drive_reuse.exhausted`）を決める。Git の起動は増やさない。数えた起動の一覧を `first_changed` で最初のラウンドの準備へ渡し、そこでは `changed_files` を起動しない。
- 前回の結果を返す起動（ラウンドを回さない）でも、計画の前に 1 回数える。これは上限を数える 1 回で、ほかの起動は増えない（決定 10 の「上限を数える 1 回のほかには増えない」）。
- この起動の上限と計画の基準は、計画の直前に数えた時点の HEAD の大きさにする。止まったラウンドテストの再開で HEAD が変わっても、その起動の中では上限を数え直さない。計画は再開より前に使われる（`rd.reserve_short` が延長枠の残りを、`_tests_resume` が止まった区分を、どちらも `run.plan` で判定する）ので、再開の後に上限を変えると、同じ起動の中で 2 つの計画が混ざるためである。再開で足された修正の大きさは、次の起動が計画の前に数えるときに上限へ入る。
- `first_changed` を使えるのは、数えてから最初のラウンドの準備までに HEAD が変わらないときだけである。HEAD を変えうるのは止まったラウンドテストの再開（修正担当が送る）だけなので、その経路を通ったら捨てる。HEAD を読み直して比べると、Git の起動が 1 回増えるためである。
- 上限の値の名前は、既存の `count`（頭打ち）と `start`（始まりの値）を使う。足りない 3 つ（`step`・`threshold`・`above`）は、上限のファイルのスキーマと `contracts/limits.py` の `Policy` に足す。決定 10 が値を 2 つの上限のファイルに置くと決めており、意味の違う既存のキーを流用すると読み手を誤らせるためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_run_config` | 重さの表を読めない | 配布物の壊れ | `_or_stop` | `precondition` で止める。PR を同期しない | `precondition`（終了コード 1） | 配布物を直して再実行 |
| `read_settings` | `procedure_paths` の形が違う | 設定の書き誤り | `procedure_paths_of` | `ReviewDeclInvalid` | `invalid`（終了コード 2） | 設定を直して再実行 |
| `read_settings` | リンクか作業場所の中の実体 | PR が書き換えられる置き方 | `read_settings` | 値を読まず `procedure_ignored`。`drive._start` が `warnings` に載せる | 結果の `warnings` | 置き方を直す |
| `_size_rounds`・`Git.numstat` | `git diff` の失敗 | 基点が無い・Git の失敗 | `_size_rounds` | `git.GitError` をそのまま送る（今の `changed_files` の失敗と同じ扱い） | 今の `changes.changed` の失敗と同じ | 再実行できる |
| `parse_numstat_z` | レコードの形が違う | Git の出力の想定外 | `parse_numstat_z` | `git.GitError` を送る。黙って 0 行と数えない | 同上 | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 実装の PR の基本・刻み・頭打ち | 設定値 | `contracts/limits/cross-review.max-rounds.json` の `start`・`step`・`count` | 2・250・6 |
| 設計の PR の閾値・以下・超え・頭打ち | 設定値 | `contracts/limits/cross-review.max-rounds.design.json` の `threshold`・`start`・`above`・`count` | 300・3・4・5 |
| 設計書の形 | 定数 | 重さの表の `targets["design"]`（`severity_decide` から読む） | `issues/**/*.md` |
| `PROCEDURE_IGNORED` | 定数 | `settings.py` | 「メインディレクトリの .ndf か review.json がリンクか、実体が作業場所の中にあるので、procedure_paths は読まない」 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Git.numstat`・`parse_numstat_z` | `Git.changed_files`・`nul_paths`・`Git.changed_lines` | `sed -n 835,860p adapters/git.py` | `nul_paths` は 1 欄ずつの NUL 区切りで、改名のレコードの 2 つのパスを読み分けない。`changed_lines` はコミットごとの `git log` で、三点の範囲の差分ではない。どちらも使えない |
| `sized_max_rounds` | `settings.default_max_rounds`・`contracts.limits.value` | `sed -n 36,50p domains/crossreview/settings.py` | 値の読み方は `limits.value` を使う |
| `_size_rounds` | `changes.changed` | `sed -n 113,117p domains/crossreview/changes.py` | 使う（`sized` を足す） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `sized_max_rounds` | 実装の PR の追加 1 行で 3、500 行で 4、5,000 行で 6（受け入れ条件 21）。設計の PR の 300 行で 3、301 行で 4（受け入れ条件 22） | 追加 0 行で 2。上限のファイルの値を変えて設計の計算が 5 を超えると 5 | — |
| `parse_numstat_z` | 決定 10 の偽の出力例の一覧と行数 | 改名したバイナリ | 欄の足りないレコードが `GitError` |
| `Git.numstat` | 起動する引数が `diff`・`--numstat`・`-z`・`--end-of-options`・`<base>...<head>` の順で、範囲が `--` の後ろに無い（`Git.run` を差し替えて引数を確かめる。`changed_files` のアダプターのテストと同じ形） | — | — |
| `_run_config` | `--max-rounds` があればその値で `sized_rounds` は偽（受け入れ条件 24）。設定の `code_rounds` があればその値 | 設定がリンクで `limits` を読まないときは大きさで決める | 表を読めなければ `precondition` |
| `_size_rounds`・`_prepare_round` | 大きさで決める起動で、最初のラウンドまでの `git diff` の起動が 1 回 | 上限が決まっている起動と 2 ラウンド目以降は `--numstat` を使わない。テストの再開を通ると最初のラウンドの準備が一覧を取り直す。再開した修正で追加行が閾値をまたいでも（追加 250 行で上限 3 → 再開の修正で 251 行）、その起動の上限は 3 のままで、最初のラウンドは再開後の HEAD の一覧をレビューする | — |
| `read_settings` | `procedure_paths` が読まれる | ファイルが無ければ空で `procedure_ignored` は偽 | リンクと作業場所の中の実体で読まない（受け入れ条件 11・12） |

## 直しが生んだ止める指摘と減らない停止（`fixer.py`・`drive.py`・`rounds_decide.py`・`finish_decide.py`）

満たす決定: 決定 11、受け入れ条件 23、不変条件 I4

分け方の理由: 修正の範囲 `fix_range` は、送った head を知っている `fixer.send_fix` が書く。修正担当が変えた行は差分のファイルを読む `drive._fix_lines` が決め、件数の計算・照合・停止の判定はラウンドの記録だけから決まる `rounds_decide` の純粋な関数にする。終わり方の名前と結果 JSON の形は `finish_decide` が持つ（今の `OSCILLATING` と同じ置き方）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `FIX_RANGE` | `finish_decide.py` | 新設 | 定数 `"fix_range"` | ラウンドの記録の欄。`{"start": <SHA>, "tip": <SHA>, "rebased": <bool>}` |
| `STALLED` | `finish_decide.py` | 新設 | 定数 `"stalled"` | 終わり方。`FINALS` に足す |
| `Review` | `finish_decide.py` | 変更 | 欄 `stalled: tuple[tuple[int, int], ...] = ()` を足す | 比べた 3 ラウンドの番号と件数 |
| `as_review` | `finish_decide.py` | 変更 | シグネチャは同じ | 最後のラウンドの記録の `STALLED_KEY` から `stalled` を読む |
| `_finish` | `finish_decide.py` | 変更 | シグネチャは同じ | `final` が `stalled` なら、欠けを持つ `incomplete` で返し、`decisions` に比べた 3 ラウンドの番号と件数を足す |
| `send_fix` | `fixer.py` | 変更 | シグネチャは同じ | 送れたら前のラウンドの記録の `fix_range` を書く。`start` は最初の送信の起点だけを残し、`tip` は送るたびに `run.sent` にし、`rebased` は 1 度でも載せ直せば真のまま |
| `_record_fixes` | `fixer.py` | 変更 | シグネチャは同じ | `fixes` に加えて `fix_range` を書く（`send_fix` から呼ばれる今の位置を使う） |
| `BY_FIX`・`STALLED_KEY` | `rounds_decide.py` | 新設 | 定数 `"blocking_by_fix"`・`"stalled"` | ラウンドの記録の欄 |
| `_ENDED` | `rounds_decide.py` | 変更 | 定数 | `fin.STALLED` を足す（次の起動を `RERUN` にする。`OSCILLATING` と同じ） |
| `fix_range_usable` | `rounds_decide.py` | 新設 | `fix_range_usable(previous: Mapping[str, Any], head: str) -> bool` | 前のラウンドの `fix_range` の `tip` が `head` と同じで、`start` が前のラウンドの `head` と同じで、`rebased` が偽か |
| `by_fix_count` | `rounds_decide.py` | 新設 | `by_fix_count(rows: Sequence[Mapping[str, Any]], returned: Collection[str], fresh: Collection[str], fix_lines: Optional[Mapping[str, frozenset[int]]]) -> int` | 判定役の確認の後に止める重さのまま残った行のうち、戻った指摘と、修正担当が変えた行を指す新しい指摘の件数 |
| `stalled` | `rounds_decide.py` | 新設 | `stalled(rounds: Sequence[Mapping[str, Any]]) -> Optional[tuple[tuple[int, int], ...]]` | 同じ区分の最後の 3 ラウンドの件数がどれも 1 以上で、2 回続けて前より減らなければ、その 3 つの番号と件数を返す |
| `protect_left` | `rounds_decide.py` | 新設 | `protect_left(open_: Sequence[Mapping[str, Any]]) -> bool` | 修正担当へ渡す止める指摘に、保護の種類（行の `protect` か `check.tracks` の保護の種類）があるか |
| `_fix_lines` | `drive.py` | 新設 | `_fix_lines(run: _Run, prep: reviewing.Prepared) -> Optional[dict[str, frozenset[int]]]` | 3 つの条件を満たすときだけ、前の head からの差分のファイルから head の側の変えた行を返す |
| `write_merged` | `reviewing.py` | 新設 | `write_merged(run, round_no: int, suffix: str, base: str, head: str) -> tuple[Path, changes.MergedDiff]` | `merged_diff` の本文をラウンドのファイルへ書き、パスと `MergedDiff` を返す。今の `write_diff` はこれを呼んでパスだけを返す形に変え、戻り値（`Path`）は変えない。全差分を用意する今の呼び手（`reviewing._full_diff`・`drive._prepare_round`）は `write_diff` のまま変えない |
| `round_diffs` | `drive_ranges.py` | 変更 | 戻り値に `since_merged: Optional[changes.MergedDiff]` を足す。`-since.diff` は `write_merged` で書く | 前の head からの差分のファイルに書いた本文の `MergedDiff`（差分を前の head から作ったラウンドでは `merged` と同じもの、全差分を渡すラウンドでは `-since.diff` に書いたもの、前の head が無ければ `None`） |
| `Prepared` | `reviewing.py` | 変更 | 欄 `since_merged: Optional[changes.MergedDiff] = None` を足す | `round_diffs` の `since_merged` を `_fix_lines` へ渡す |
| `_prepare_round` | `drive.py` | 変更 | シグネチャは同じ | `round_diffs` の戻り値を 4 つで受け取り、`since_merged` を `Prepared` へ渡す。同じ関数を、上限の計算の変更（`first_changed` の使い方。「設定・表の読み込み・上限」の節）も変える。そのため、実装ではこの節の変更を先に入れ、上限の計算の変更を後に入れる |
| `added_rows` | `changes.py` | 新設 | `added_rows(text: str) -> dict[str, frozenset[int]]` | 行の差分の本文の、足した行と書き換えた行の head の側の番号（`_added_rows(_parsed_hunks(text))` を公開する） |
| `_round` | `drive.py` | 変更 | シグネチャは同じ | ジャーナルへ入れて判定役の確認を当てた後、記録に `BY_FIX` を書く |
| `_judged` | `drive.py` | 変更 | シグネチャは同じ | 振動の判定の後、修正の前の判定の前に、`stalled` が値を返し `protect_left` が偽なら、記録の `verdict` と `STALLED_KEY` を書いて `fin.STALLED` を返す |

- `_fix_lines`
  - 事後条件: 次をすべて満たすときだけ値を返し、ほかは `None`。(1) 前のラウンドの記録があり `fix_range_usable(前の記録, prep.head)` が真。(2) 前の head からの差分を保存済みである（`prep.since_merged` が `None` でなく、その `start` が前のラウンドの `head`、`head` が `prep.head` と同じ）。(3) その差分がマージ先の変更を差し引いていない（`prep.since_merged.tree` が `None`。`drive._touched` が差分の本文をそのまま使う条件と同じ）。使うファイルは、差分を前の head から作ったラウンド（`prep.scope.base` がある）なら `prep.diff`、全差分を渡すラウンド（詳細レビューが残る設計の PR など。`prep.scope.base` が `None`）なら `prep.previous.since`（`-since.diff`）である。値は `changes.added_rows(そのファイルの本文)`。照合は、ファイルの名前ではなく、書いた本文の `MergedDiff` の起点・先端・`tree` で行う。全差分を渡すラウンドでも、`drive_ranges.round_diffs` は前の head からの差分を `-since.diff` に作っている。このファイルを使わないと、詳細レビューが残る設計の PR では直しが生んだ指摘を数えられず、`stalled` で止めるべきラウンドが続く。
  - 副作用: 書き済みのラウンドの差分のファイルの読み取りだけ。Git を起動しない。
- `by_fix_count`
  - 事後条件: `rows` は今のラウンドの止める重さの行（判定役の確認の後）。`returned` と `fresh` は `_enter_raised` が返した `Checked.returned`・`Checked.fresh` で、ジャーナルを読み直して作らない。`returned` の行は数える。`fresh` の行は、`fix_lines` が `None` でなく、行の `path` と `line` が `fix_lines` に入るときだけ数える。

詳細設計で決めたこと:

- `fix_range` の `rebased` を、1 度でも載せ直したら真のまま残す。1 ラウンドの中で修正とテストの直しの 2 回送ることがあり（`drive_tests`）、後の送信だけが載せ直しのとき、`start` は前の head のままでも、人の変更が差分に入るためである。
- `fix_range` は送った時点で前のラウンドの記録へ書き、次のラウンドが読む。同じ記録に `fixes` を書く今の `_record_fixes` の位置を使い、保存の回数を増やさない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_fix_lines` | 差分のファイルを読めない・UTF-8 でない | 保存先の壊れ | `_fix_lines` | `None`（戻った指摘だけを数える）。`warnings` に 1 行 | 結果の `warnings` | 次のラウンドは読み直す |
| `stalled` | 記録に `BY_FIX` が無い（前のバージョン） | 移行前の状態ファイル | `stalled` | そのラウンドがあれば判定しない（I4） | 無し | — |
| `_judged` | 減らない停止 | 直しが止める指摘を生み続ける | `_judged` | 修正担当を起動せず `stalled` | `status: stopped`・`incomplete`・`gaps`・`decisions` に 3 ラウンドの番号と件数 | 打ち直しは `RERUN` で通常枠から回し直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_fix_lines`・`added_rows` | `changes._parsed_hunks`・`_added_rows`・`drive._touched` | `sed -n 404,414p domains/crossreview/changes.py`・`sed -n 597,600p domains/crossreview/changes.py` | 使う。差分の本文から head の側の行を出す処理が既にあるので、公開の名前を足すだけにする |
| `by_fix_count` | `drive_origins._kind`（`git blame` で行の出所が修正のコミットかを決める） | `sed -n 1,60p domains/crossreview/drive_origins.py` | 使えない。ファイルごとに `git blame` を起動し、修正の後の人のコミットや載せ直しを分けない。設計書が決めた 3 つの条件（テスト 23）と食い違う |
| `stalled` | `rounds_decide.in_pool`・`core/converge/oscillation.returned` | `grep -n "def in_pool" domains/crossreview/rounds_decide.py` | `in_pool` を使う。振動の判定はキーの集合の繰り返しを見るもので、件数の比べには使えない |
| `protect_left` | `leftover_decide.finding_kinds` | 同じファイルの関数の一覧 | 使う（行の `protect` と `check.tracks` の和） |
| `fix_range_usable` | `rounds_decide.unreviewed_fix`・`_sha_keys`（修正の記録の SHA を読む） | `sed -n 267,284p domains/crossreview/rounds_decide.py` | 使えない。最後の修正を相手役が読んだかを見るもので、起点と先端の 2 つを前の head と比べない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `stalled` | 3→3→4 で 3 つを返す（受け入れ条件 23） | 3→2→2・0→0→1・0→1→1 で `None`。区分の違う記録と比べない。同じ区分なら通常と延長をまたいで比べる | `BY_FIX` の無い記録を含めば `None` |
| `by_fix_count` | 戻った指摘と、修正の行の新しい指摘を数える | 変えた行の外の新しい指摘（1→1→1 の並び）を数えない | `fix_lines` が `None` なら戻った指摘だけ |
| `fix_range_usable` | 先端と head、起点と前の head が同じなら真 | 修正担当が 2 つ以上のコミットを送っても真（`fixes` の並びの末尾を使わない） | 人のコミットの後・載せ直し・`fix_range` の無い記録で偽 |
| `_judged` | 3→3→4 で修正担当を起動せず `stalled` | 渡す止める指摘に保護の種類があれば止めない。`decided_severity`・`rule` の無い `protect` つきの major の行（前のバージョン）でも止めない | — |
| `_fix_lines` | 3 つの条件を満たすとき差分の行を返し、Git を起動しない。全差分を渡すラウンド（`scope.base` が `None`）でも、`-since.diff` の `since_merged` が前の head からでマージ先を差し引いていなければ、そのファイルから行を返す | 前の head が無いラウンドで `None`。`since_merged.tree` があるラウンドで `None` | — |

## 起票の候補と論点の Issue（`leftover_decide.py`・`leftover.py`・`cli_report.py`）

満たす決定: 決定 9、受け入れ条件 19・20

分け方の理由: Issue の本文・目印・寄せ先の選び方は純粋な関数として `leftover_decide` に置き、ネットワークとロックは `leftover` の `_Filing` に置く（今の分け方）。寄せ先の決定・作成・追記は `_Filing.place` の 1 つのメソッドにまとめ、ロックの中で順に行う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Listed` | `leftover_decide.py` | 変更 | 欄 `open: bool = False` を末尾に足す | 開いている Issue か。読めないときは偽（寄せ先にしない） |
| `finding_kinds` | `leftover_decide.py` | 変更 | シグネチャは同じ | 行の `protect`・行の `tracks`・判定役の `check.tracks` の和 |
| `files_issue` | `leftover_decide.py` | 変更 | シグネチャは同じ | 起票の種類を持ち、表現だけ（`severity_decide.rule_of` が `wording`）でも閉じた指摘（`closed`）でもないか。重さの条件は `candidates` が持つ |
| `topic_mark` | `leftover_decide.py` | 新設 | `topic_mark(topic: str) -> str` | `<!-- ndf:cross-review-topic <論点> -->` |
| `topic_target` | `leftover_decide.py` | 新設 | `topic_target(listed: Sequence[Listed], topic: str, owners: Collection[int], belongs: Callable[[Listed], bool]) -> Optional[Listed]` | 4 つの条件を満たす Issue のうち番号が最も小さいもの |
| `matches_topic_creation` | `leftover_decide.py` | 新設 | `matches_topic_creation(listed: Listed, ident: str, origin_pr: int) -> bool` | 論点の Issue の本文が、この指摘を作成に使ったものか |
| `topic_issue_parts` | `leftover_decide.py` | 新設 | `topic_issue_parts(topic: str, entries: Sequence[tuple[str, str, str]], pr_urls: Sequence[str], idents: Sequence[str]) -> tuple[str, str]` | 論点の Issue の題と本文。本文の末尾は指摘の目印の行の並び、最後の行が論点のマーカー |
| `append_body` | `leftover_decide.py` | 新設 | `append_body(text: str, impact: str, place: str, pr_urls: Sequence[str], ident: str) -> str` | 追記のコメントの本文。最後の行が指摘の目印 |
| `_entry`・`record_body` | `leftover_decide.py` | 変更 | シグネチャは同じ | 起票の記録の項目に `topic`（寄せ先の URL）・`appending`（追記を始めた印）・`appended`（追記が成功した印）を持てるようにする。論点の Issue を作った指摘は今と同じ `url` に書き、追記した指摘の `topic` と区別する |
| `Port.search` | `leftover.py` | 変更 | `search(self, term: str, open_only: bool = False) -> list[Listed]` | `open_only` なら開いている Issue だけを作成の古い順にページの上限まで読む |
| `Port.append` | `leftover.py` | 新設 | `append(self, url: str, body: str, mark: str) -> None` | GitHub は Issue のコメント、Redmine は注記で追記する |
| `Port.notes` | `leftover.py` | 新設 | `notes(self, url: str) -> list[Listed]` | Issue のコメント（Redmine は注記）を読む。再開で追記済みかを確かめる |
| `ISSUE_FIELDS`・`_listed_of`・`_listed_node`・`_ticket_of` | `leftover.py` | 変更 | シグネチャは同じ | 開いているか（GitHub は `state`、Redmine は状態の `is_closed`）を `Listed.open` に入れる |
| `candidates` | `leftover.py` | 変更 | シグネチャは同じ | 未解決で起票していない行のうち、止めない重さか直さずに残した（`parked`）もので、`files_issue` が真のもの（と今の引き継ぎの URL の照合の行） |
| `topic_locks` | `leftover.py` | 新設 | `topic_locks(root: Path, target: str, topics: Sequence[str]) -> ContextManager[frozenset[str]]` | 「起票先と論点」ごとのロックを論点の名前の順に、待たずに取れるものだけ取り、取れた論点の集合を返す |
| `_Filing.place` | `leftover.py` | 新設 | `place(self, groups: Mapping[str, Sequence[str]]) -> None` | ロックの中で寄せ先を読み、論点ごとに追記か作成をする |
| `_Filing.sort` | `leftover.py` | 変更 | シグネチャは同じ | 作る候補を論点ごとにまとめて返す（`place` へ渡す）。前に作成を試みた記録だけを検索で確かめる今の処理は、`place` の照合に移す |
| `_Filing.known` | `leftover.py` | 変更 | シグネチャは同じ | 起票の記録の `url`・`topic` と、引き継いだ URL を確かめる。追記の項目（`appending`・`appended`）と論点の Issue を指す引き継いだ URL は、注記（`notes`）で確かめる |
| `_Filing._topic_named` | `leftover.py` | 新設 | `_topic_named(self, url: str, idents: Sequence[str], read: Mapping[str, Optional[Listed]]) -> frozenset[str]` | 論点の Issue `url` で済んだ識別値。起票先への所属と作者の ID を先に確かめ、本文、注記の順に照らす。`notes` は URL ごとに 1 回 |
| `file_issues` | `leftover.py` | 変更 | `file_issues(data, ref, port, save, manual=False, *, locks: Path, clock: Callable[[], datetime] = _utc_now) -> list[str]` | ロックの置き場と時刻を受け取る |
| `_file_leftovers` | `cli_report.py` | 変更 | シグネチャは同じ | `filer.locate()` のメインディレクトリから `.ndf/cross-review/locks/` を渡す |

- `topic_target`
  - 事後条件: 次の 4 つをすべて満たす Issue のうち、URL の番号（GitHub は `/issues/<n>`、Redmine は `redmine#<n>`）が最も小さいものを返す。`belongs(listed)` が真（起票先に属する）。`listed.open` が真。`listed.author_id` が `owners` にある（`leftover_decide.trusted` と同じ ID の一致。`ticket_trusted` は使わない）。本文の最後の行（`_final_line`）が `topic_mark(topic)`。無ければ `None`。
- `matches_topic_creation`
  - 事後条件: 最後の行が論点のマーカーで、その直前に続く `issue_mark` の行の中に `issue_mark(ident)` があり、引用とコードブロックの外に元の PR の URL があるとき真。
- `topic_locks`
  - 事後条件: `root / ".ndf/cross-review/locks/<起票先のキー>-<論点>.lock` の `FileLock` を、`topics` を名前の順に並べ直して 1 つずつ、待たずに（`timeout=0`）試す。取れなかった論点は飛ばし、例外で全体を打ち切らない。返すのは取れた論点の集合で、ブロックを出るときに取れたロックだけを外す。待ちながらロックを持ち続けることが無いので、2 つの処理が互いを待ち続けることは無い。締め切りまでの試し直しは `_Filing.place` が行う。起票先のキーは `port.issues_url()` の SHA-256 の先頭 12 字（URL をファイル名に入れない）。
  - 副作用: ロックファイルの作成。
- `_Filing.place`
  - 事前条件: `groups` は論点 → 作る識別値の並び（空の論点を含めない）。
  - 事後条件: 一覧の期間・読む時点・回数・上限で切れたときの扱いは、設計書の決定 9 の「一覧の読み方」の表に従う。ここでは処理の順番と、どの識別値をどの書き込みへ渡すかを決める。処理は次の 3 段で、段ごとに論点を分ける。
    - 第 1 段（初めて起票する識別値だけの論点）: 前に作成を試みた識別値を 1 つも含まない論点を、下の「まとまりの処理」で書く。作成済みの照合を待たない。
    - 第 2 段（作成済みの照合。ロックを持たない）: 前に作成を試みた識別値（記録に識別値と試行時刻 `at` がある）を、今の `_search` と `_listed` で確かめる。1 回の起票の処理で 1 回だけ、第 1 段の成否によらず必ず行う（第 1 段で寄せ先の一覧を読めなかった場合も行う）。どの論点のロックも持たずに行い、起票先の Issue を作成も追記もしない。照合の信頼確認は `_match` と同じ強さにする。指摘ごとの Issue は `matches_finding` と `port.ticket_trusted` の両方で照らす（今の `_match`）。論点の Issue は `matches_topic_creation` に加え、`belongs`（起票先に属する）と `leftover_decide.trusted`（作者が起票に使うアカウントの ID）の両方が真のときだけ当たりとする。識別値の検索で確認できた URL は、一覧を読む前に、状態ファイルの起票の記録（`data` の起票の項目。記録のコメントには、次に記録を書くときに載る）へ保存して `done` にする。一覧で確認できた URL も同じく保存する。結果は次の 3 つに分ける。
      - (i) 作成済みと確認した識別値: `done`
      - (ii) 検索も一覧も読み切って、該当なしと確認した識別値: 第 3 段へ渡す
      - (iii) 検索か一覧を読み切れず確認できなかった識別値（一覧が上限で切れた・上限に達した記録があって読み直さない・呼び出しの失敗）: `Filed.ERROR` で残し、第 3 段へ渡さない
      猶予を過ぎてから再開しても、作成した論点の Issue を閉じられてから再開しても、識別値の検索と作成済みの照合の一覧の両方が閉じた Issue を含むので、作り直さない。
    - 第 3 段（照合の後の論点）: 前に作成を試みた識別値を含む論点を、下の「まとまりの処理」で書く。書くのは、その論点の初めて起票する識別値と (ii) の識別値だけである。(iii) の識別値を 1 つでも含む論点は、ほかの識別値も書かずに `Filed.ERROR` で残す。確かめられなかった前の作成で論点の Issue ができていると、ほかの識別値の書き込みが 2 件目の論点の Issue を作るためである。
    - まとまりの処理: まず `topic_locks` で、その段の論点のうち待たずに取れるものをすべて取り、1 つのまとまりとして処理してからロックを外す。取れなかった論点は、`cross-review.state-lock` の秒を全体の締め切りとし、待たずに取れるかを `FileLock` の既定の間隔で試し直す。試すたびに取れた論点は、その場で 1 つのまとまりとして処理し、ほかの論点の待ちを待たない。締め切りまでに取れなかった論点の識別値は `Filed.ERROR` で残し、次の起票の処理が打ち直す。1 つのまとまりでは次を順に行う。
      1. 寄せ先の一覧を 1 回読み、論点ごとに `port.search(topic_mark(論点), open_only=True)` を 1 回呼ぶ。寄せ先の一覧が失敗するかページの上限で切れたら、そのまとまりの論点の識別値をすべて `Filed.ERROR` で残し、ロックを外す。
      2. 論点ごとに、その段で書く識別値を 1 回の書き込みにまとめる。`topic_target` で寄せ先を選ぶ。寄せ先があれば、項目に `topic` と `appending` を書いて記録を保存してから `append` し、成功したら `appending` を `appended` に替えて `done` にする。寄せ先が無ければ、識別値と試行時刻を記録へ書いて保存してから、論点の Issue を `topic_issue_parts` で 1 件作り、`url` に書いて `done` にする。本文に目印を載せる識別値、試行の記録を書く識別値、`done` にする識別値は、どれもこの書き込みに含めた識別値と同じにする。その論点のほかの識別値（別の段で書くものや (iii)）は含めない。記録の保存は、ロックを持ったまま、書き込みの前に行う。
      3. 作成か追記の応答を失い、成否を確かめられなかった論点では、この起票の処理の中で、その論点の識別値をこれ以上書かない。まだ書いていない識別値は `Filed.ERROR` で残し、次の起票の処理の作成済みの照合と寄せ先の検索に任せる。応答を失った作成で論点の Issue ができていると、同じ処理の中ではその URL を知らないため、2 件目を作るおそれがあるためである。段を分けたので、1 つの論点は 1 回の起票の処理で 1 つの段にしか入らず、同じ論点へ 2 回書くことはふだん起きない。
  - 副作用: 課題管理の読み書き・起票の記録のコメント・状態ファイル・ロックファイル。

詳細設計で決めたこと:

- 起票の候補の重さの条件（止めない重さか直さずに残した）は `candidates` に置き、`files_issue` は種類だけを見る。`files_issue` は `_Filing.sort` と `_finish` からも呼ばれ、そこでは候補に入った後の行の種類だけを見たいためである。
- `Port.notes` を足す。決定 9 の「再開での重複の防止」は論点の Issue のコメントを読むので、それを読むポートのメソッドが必要なためである。GitHub の PR のコメントを読む今の `comments(pr)` は、Redmine の実装では GitHub へ委ねるので、チケットの注記を読めない。
- `Port.search` は引数 `open_only` で 2 つの読み方を分ける。指摘の識別値の検索（今の 1 ページ・閉じた Issue を含む）は、作成済みの指摘の Issue を閉じた後も見つけるために今のまま残す。
- ロックは待たずに試し、取れた論点からすぐ処理する。取れなかった論点は、既存の `cross-review.state-lock` の秒を全体の締め切りとして試し直し、取れた時点で処理する。締め切りまでに取れなければ、その論点の候補だけを `Filed.ERROR` で残し、次の起票の処理が打ち直す（呼び出しの失敗と同じ扱い）。すべてのロックを取ってから処理を始めると、競合の無い論点まで別の論点の待ちを待つ。取れたロックを持ったまま残りを待っても、取れた論点の起票が締め切りまで遅れる。論点ごとに上限を数えると、待ちが競合する論点の数だけ積み上がる。どれも Value 5（並べられる作業は並べて進める）に反するためである。代償として、競合した論点を後から取れるたびに寄せ先の一覧を読み直す。回数と前の案との比較は、設計書の決定 9 の「一覧の読み方」にある。
- 作成済みの照合は起票先の Issue を作成も追記もせず、読めた分の一覧から「無い」とは決めない。照合は起票先へ書き込まず、今の `_search`・`_listed` の扱い（一覧が上限で切れたら、見つからない識別値だけを残す）がそのまま使えるためである。読めた分の一覧から不在を推定すると、境界と同じ作成時刻の行の扱いと、読めた分を渡さない Redmine の扱いを別に決める必要が生じる。
- 作成済みの照合と寄せ先の検索を分ける。寄せ先は開いている論点の Issue に限るが、作成済みの照合を開いている Issue と直近の猶予の分だけに狭めると、応答を失った作成を後から打ち直したときに、閉じられた Issue や猶予より前の Issue を見落として作り直すためである（Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」）。
- 照合の信頼確認は、寄せ先の選び方（`topic_target`）と作成済みの照合のどちらでも、起票先への所属と起票に使うアカウントの ID を見る。作成済みの判定は寄せ先の選び方より先に行うので、ここが弱いと、起票を書き込む権限のない投稿者が目印を置くだけで正規の起票を済んだ扱いにできる。
- 追記が成功した後も、記録の項目に `topic` と `appended` を残し、作成（`url`）と区別する。追記の目印は論点の Issue のコメント（Redmine は注記）にしか無く、Issue の本文だけを読む今の `_named` では見つからないためである。
- `_Filing.known` の確かめ方は次のとおりにする。
  - 読んだ Issue を、本文の最後の行が論点のマーカー（`topic_mark`）かどうかで先に振り分ける。論点のマーカーを持つ Issue は、記録の `url`・`topic` の項目でも引き継いだ URL（`prior_issue`・`CARRIED_URLS`）でも、今の `_named` に掛けず、論点の Issue の確かめ（`_topic_named`）だけで照らす。今の `_named` は本文の途中にある目印も認め（`names_finding`）、GitHub では起票に使うアカウント以外の信頼済みの投稿者も認める（`ticket_trusted`）。論点の Issue をそこへ先に通すと、下の 1 段目の確認を経ずに済んだと採るためである。論点のマーカーを持たない Issue は、今の `_named` のまま照らす。`_topic_named` は、下の 3 段を上から順に行い、どれかで当たれば済んだとする。
    1. 起票先への所属（`belongs`）と、Issue の作者が起票に使うアカウントの ID（`trusted`）を確かめる。どちらかが偽なら、本文も注記も照らさず当たらないとする。`matches_topic_creation` は本文だけを照らす関数なので、今の `_named` と単純に「または」でつなぐと、この確認を通らない分岐ができる。そのため、この段を必ず先に通す。
    2. 本文を `matches_topic_creation` で照らす。論点の Issue を作ったときに本文へ載せた指摘は、ここで当たる。引き継いだ URL でも、注記より先に本文を照らす。
    3. 本文で当たらなかった識別値だけを `port.notes(URL)` で照らす。起票に使うアカウントの ID（`trusted`）が書き、最後の行が `issue_mark(識別値)` のコメントがあれば追記済みとする。
  - Issue の本文は今と同じく `port.issues` でまとめて 1 回読む。`notes` は URL ごとに 1 回だけ読み、同じ論点の Issue に寄せた複数の指摘で読み直さない。
  - `appended` の項目で、読めた注記に目印が無ければ、今の「起票の記録と行の URL が違えば捨てる」と同じく記録を捨て、作る候補に戻す。注記を読めなければ、起票も採用もしない（今と同じ）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_Filing.place` | 寄せ先の `recent` の失敗 | ネットワーク | `place` | そのまとまりのすべての論点の候補を作成も追記もせず `Filed.ERROR` で残す | `warnings` に「論点の Issue を確かめられない」 |
| `_Filing.place` | 寄せ先の `recent` の `TooMany` | ページの上限 | `place` | そのまとまりのすべての論点の候補を残す | 同上 |
| `_Filing.place` | 作成済みの照合の `_listed` の `TooMany` | ページの上限 | `place` | 今と同じく、検索か読めた分で当たった識別値は確定して状態ファイルへ保存し、見つからなかった識別値だけを残す。上限に達した記録（`LIST_FULL`）を残し、以後の自動の起票では一覧を読み直さない（今の抑止を引き継ぐ）。寄せ先の決定には影響しない | 同上 | 識別値の検索で見つかる識別値は、次の自動の起票で確定する。一覧でしか見つからない識別値は、手動の起票（`file_issues` の `manual`）か、一覧のページの上限（`github.list-pages`）の引き上げで一覧を読み直すまで残る |
| `_Filing.place` | 論点の `search` の失敗・`TooMany`・`incomplete_results` | ネットワーク・上限・検索の打ち切り | `place` | その論点の候補だけを残す | 同上 | 同上 |
| `topic_locks`・`_Filing.place` | ロックを待ちきれない | 同じ論点の別の起票が長く持つ | `topic_locks` | その論点の候補だけを残し、ロックを取れたほかの論点は処理する | 同上 | 同上 |
| `_Filing.place` | 追記の失敗 | ネットワーク | `place` | `appending` を残したまま `Filed.ERROR` | 同上 | 再開で `notes` を読み、目印が無ければ追記し直す |
| `_Filing.place` | 作成の応答を失う | ネットワーク | `place` | 識別値と試行時刻の記録を残す（今の作成と同じ） | 同上 | 再開で、識別値の検索と試行時刻からの一覧（どちらも閉じた Issue を含む）を `matches_topic_creation` と信頼確認で照らし、作成済みを見つけて作り直さない。猶予を過ぎた後の再開でも、作成した Issue が閉じられた後の再開でも同じ |
| `GitHubIssues.search` | `incomplete_results` が真 | GitHub の検索の打ち切り | `search` | `FilingFailed` を送る | 同上 | 同上 |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ手元の、同じ論点の候補を持つ 2 つの起票の処理（別の PR の `run`・`report`） | 起票先の論点の Issue | 「起票先と論点」ごとの `FileLock` を名前の順に取る。読む前に取る | 同じ識別値の追記は、記録の `appending`・`appended` と `notes` の目印で 1 件だけになる |
| 同じ手元の、論点の重ならない 2 つの起票の処理 | 無し | 別のロックなので待たない | — |
| 別の手元からの同じ論点の初めての起票 | 起票先の論点の Issue | 共有しない（決定 9 の代償） | 2 件できたら、以後はどちらからも番号の小さい方へ寄る |

ロックの置き場は、メインディレクトリの `.ndf/cross-review/` の下にする。状態の保存先（置き場の表の `cross-review-state`）と同じ追跡しない場所で、同じ手元のどの worktree からも同じパスになるためである。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_Filing.place` | 確かめられなかった論点と候補の番号 | 結果 JSON の `warnings`・指摘の行の `Filed.ERROR` | 課題管理の応答の本文・Redmine の題と本文 |
| `_Filing.place` | 寄せた Issue の URL（Redmine は `redmine#<番号>`） | 起票の記録のコメント | 同上 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `topic_mark`・`matches_topic_creation` | `issue_mark`・`matches_finding`・`_final_line`・`_has_mark` | `grep -n "def " domains/crossreview/leftover_decide.py` | 目印の形と最後の行の読み方を使う |
| `topic_issue_parts`・`append_body` | `issue_parts`・`_fenced` | 同上 | 本文の組み立て（伏せ字の後の文・場所・PR の URL）を使う |
| `topic_target` | `trusted`・`Port.ticket_trusted` | 同上と `sed -n 331,337p domains/crossreview/leftover.py` | `trusted` を使う。`ticket_trusted` はリポジトリの権限でも通すので使わない（決定 9） |
| `topic_locks` | `filelock.FileLock`（`domains/release/record_share.py`） | `grep -rn "FileLock(" --include=*.py src` | 使う |
| `_Filing.place` | `_Filing.sort`・`_search`・`_listed`・`announce`・`create` | `sed -n 331,500p domains/crossreview/leftover.py` | `announce`（作る前に記録へ書く）と `create` の失敗の扱いを使う。`_search`・`_listed` は識別値ごとの照合で、論点の寄せ先の 4 つの条件を持たないので、照合の部分だけを `topic_target` に置き換える |
| `Port.append`（Redmine） | `tickets/write.write_note`（操作 `note`） | `sed -n 512,540p domains/tickets/write.py` | 使う。識別値つきの注記の書き込みと応答を失ったときの照合が既にある |
| `Port.notes`（Redmine） | `tickets/read.ticket` | `grep -n "^def ticket" domains/tickets/read.py` | 使う |
| `Port.search`（`open_only`） | `GitHubIssues._pages` | `sed -n 690,700p domains/crossreview/leftover.py` | 使えない。一覧の API のページ読みで、検索の API の `total_count`・`incomplete_results` を読まない。読み終わりの条件だけをそろえる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `candidates`・`files_issue` | 相手役が `tracks` に `delivered` を書いた minor の行が候補になる（受け入れ条件 20） | 線引きで残した行も `kinds.filed` に当たらなければ候補にならない。`wording` と `closed` の行は候補にならない | — |
| `topic_target` | 4 つの条件を満たす最小の番号を返す | 別の Redmine のプロジェクト・別の論点のマーカー・閉じた Issue・ID の違う作者（OWNER を含む）を返さない | 該当なしで `None` |
| `_Filing.place` | 受け入れ条件 19 のテスト設計の行の各場面（寄せる・作る・2 ページ目の寄せ先・反映前の `recent`・2 つの処理の交互の起動・応答を失った作成と追記の再開・2 つの手元の 2 件・Redmine の注記） | 寄せ先の `recent` は、競合が無ければ論点が 3 つでも 1 回、`search` は論点ごとに 1 回。応答を失った作成を、猶予の 600 秒を過ぎてから再開しても、作成した論点の Issue が閉じられてから再開しても、作り直さない。起票に使うアカウント以外の作者が、目印の並んだ論点の Issue を置いても作成済みにしない | 検索・一覧の失敗、`incomplete_results` で作らずに残し、次の処理で起票する。2 つの論点のうち一方だけのロックを別の処理が持つとき、もう一方は待たずに起票し、持たれた論点だけを試し直す。締め切りまでに取れなければ、その論点だけを残す。3 つの論点が競合しても、待つのは締め切りまでの 1 回分。競合した 2 つの論点のうち片方のロックだけが先に外れたとき、その論点はもう片方を待たずに起票する（ロックと時刻は偽物に差し替え、本物の時間を待たない）。作成済みの照合で一覧が `TooMany` になっても、検索で当たった識別値は確定し、寄せ先の決定はほかの論点を起票する |
| `_Filing.place`（3 段の処理） | 検索で確認できた URL を、一覧を読む前に状態ファイルへ保存する。作った論点の Issue の本文の目印・試行の記録・`done` が、その書き込みに含めた識別値だけになる | 一覧が上限に達した記録があると、次の自動の起票は一覧を読まず、検索で見つかった識別値だけを確定し、ほかは残す。手動の起票では一覧を読み直す。第 1 段で寄せ先の一覧が `TooMany` でも、作成済みの照合は行われ、第 3 段の論点は起票される。作成済みの照合の間、第 1 段で書いた論点のロックは外れている | 検索も一覧も読み切れなかった識別値は書き込みへ渡らず、作り直さない。初めて起票する識別値だけの論点は、作成済みの照合を待たずに書く。作成の応答を失った論点の残りの識別値は、同じ処理で書かずに残す |
| `_Filing.known` | 追記が成功した指摘を、次の `run` で注記の目印から追記済みとし、論点の Issue へ再投稿しない。本文の途中に目印を持つ論点の Issue を、OWNER など起票に使うアカウント以外の信頼済みの作者が作っていても、`_named` で済んだとしない。引き継いだ URL が論点の Issue を指し、作成のときに本文へ載せた指摘は、本文で済んだとし `notes` を読まない | 同じ論点の Issue に寄せた 3 件の指摘で、`notes` の読み取りは 1 回 | 起票に使うアカウント以外が書いた同じ目印のコメントでは追記済みにしない。記録の `url` の Issue の本文が目印を持っても、作者の ID が起票に使うアカウントでないか起票先に属さなければ、済んだとしない |
| `topic_issue_parts` | 本文の最後の行が論点のマーカーで、その前に指摘の目印が並ぶ | 指摘 1 件でも同じ形 | — |

## 契約・設定・手順書

| ファイル | 変えること |
| --- | --- |
| `contracts/data/review-severity.json`（新設） | 上の「内部のデータと定数」の値。`summary` と `read_by: ["ndf.domains.crossreview.severity_decide"]` を持つ |
| `contracts/data/review-criteria.json` | 基準 1〜6 のうち重さを相手役に付けさせる文を、3 つの軸を書かせる文に変える。`impact` の文を「重さに使わず、修正担当への指示と Issue の本文に載せる」にする。キー `axes`・`recheck` を足す。`verify` の `steps`・`answer`・`shape` を、`main_flow`・`no_defense`・`defense_at`・`route_holds`・`causes`・`attacker`・`route`・`found` の回答に変える。欄の意味は設計書の「判定役の回答」の表を正とし、`steps` はその表を参照させる。`steps` には次の使い分けを書く。上の階層の `attacker`・`route` は、問われた指摘と同じ経路に保護の種類が付いていないときに使う。手順書の指摘を確かめる中で同じ箇所に別の被害の経路を見つけたら、相手役の指摘と同じ欄で `found` に書く。`causes: false` の指摘には上の階層の `tracks`・`attacker`・`route` を書かない |
| `contracts/limits/cross-review.max-rounds.json`・`.design.json` | 上の「内部のデータと定数」の値。`summary` を大きさから決める説明にする |
| `contracts/limits/cross-review.topic-index-grace.json`（新設） | `seconds: 600`。`read_by: ["ndf.domains.crossreview.leftover"]` |
| `contracts/schemas/limits.schema.json`・`contracts/limits.py` | キー `step`・`threshold`・`above`（どれも 1 以上の整数）を足す |
| `contracts/schemas/ndf-settings/review.schema.json` | `procedure_paths`（空でない文字列の配列）を足す（#5304 が無ければ `threat_scope` も）。`limits` の説明の「省いたキーは既定を使う」のうち、`design_rounds`・`code_rounds` を「省けば PR の大きさから決める」にする |
| `.ndf/review.json`（このリポジトリ） | `threat_scope` に、うっかりした操作・権限の無い人の書き込み・外部の攻撃者が届く入力を含め、公開リポジトリの Issue・PR・コメントからの経路と承認者になりすます AI を含めない範囲を書く（決定 6。C7 に当たるので実装の PR の本文の「利用者向けの変化」に値を書く） |
| `skills/cross-review/docs/01-state-and-review.md`・`02-fix-and-rotation.md`・`03-rounds-and-tests.md` | 相手役の返す形・行の欄・判定役の回答・終わり方 `stalled`・上限の決め方・論点の Issue を書き直す |
| `docs/glossary/glossary.json`・`docs/glossary/ndf-cross-review.md` | 設計書の「用語」の 6 語を足し、判定役の意味を変える（決定 13）。`ndf records glossary render` で作り直す |
